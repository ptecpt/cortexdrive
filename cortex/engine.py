"""CortexEngine: a SQLite FTS5 archive (knowledge) plus the guarded `combined` reasoning loop (small local model).

`combined` is the configuration measured in docs/parte-c-resultados.md; the engine runs it with the planner guard
(docs/design/2026-12-04-planeador-design.md).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Callable

from cortex import reasoning, router
from cortex.fts import FtsArchive

NOT_FOUND = "Information not found in the knowledge base."
# Context window for everyday use (the evaluation used 8192; its largest prompt was 4,443 tokens,
# and the longest reply allowed is 1,400).
# shortcut: Ollama silently cuts a longer prompt; raise this if stored paragraphs are much longer than a few hundred words.
NUM_CTX = 6144


@dataclass(slots=True)
class CortexResponse:
    question: str
    answer: str
    sources: list[str]  # the paragraphs the answer was synthesised from
    seconds: float
    llm_calls: int
    route: str = ""  # path taken by ask_routed; empty from ask


class CortexEngine:
    def __init__(self, path: str | Path, model: str = reasoning.MODEL, num_ctx: int = NUM_CTX) -> None:
        self.archive = FtsArchive(path)
        self.llm = reasoning.LLM(model)
        self.num_ctx = num_ctx

    def build_knowledge(self, texts: list[str]) -> int:
        """Replace everything stored with `texts`. Returns how many were kept."""
        kept = [t.strip() for t in texts if t.strip()]
        self.archive.build(kept)
        return len(kept)

    def learn(self, text: str) -> int:
        if not text.strip():
            raise ValueError("Cannot learn an empty fact.")
        return self.archive.add(text.strip())

    def count(self) -> int:
        return self.archive.count()

    def ask(self, question: str) -> CortexResponse:
        """Answer from the archive.

        "Not found" only when the search has nothing for the question. Otherwise the measured prompts apply, which
        forbid abstaining: the model can invent an answer to a question the archive does not cover.
        """
        t0 = time.perf_counter()
        self.llm.reset()
        found: dict[int, str] = {}

        def search(query: str, k: int) -> list[tuple[int, str]]:
            hits = self.archive.search(query, k)
            found.update(hits)
            return hits

        answer, sources = NOT_FOUND, []
        if self.count() and self.archive.search(question, 1):
            ctx = reasoning.Context(partial(self.llm, num_ctx=self.num_ctx), search, [])
            answer = reasoning.combined(question, ctx, guard=True)
            sources = [found[i] for i in sorted(ctx.retrieved)]
        return CortexResponse(question, answer, sources, time.perf_counter() - t0, self.llm.calls)

    def ask_routed(self, question: str, on_text: Callable[[str], None] | None = None) -> CortexResponse:
        """Opt-in: the model picks the path (docs/design/2026-12-04-router-design.md).

        Creative requests skip the archive and reach `on_text` as they are written. Factual ones can abstain.
        """
        t0 = time.perf_counter()
        self.llm.reset()
        llm = partial(self.llm, num_ctx=self.num_ctx)
        route, yes_no = router.classify(question, llm)
        answer, sources = None, []
        if route == "creative":
            answer = router.creative(question, self.llm.model, self.num_ctx, on_text)
            self.llm.calls += 1
        elif self.count() and self.archive.search(question, 1):
            found: dict[int, str] = {}

            def search(query: str, k: int) -> list[tuple[int, str]]:
                hits = self.archive.search(query, k)
                found.update(hits)
                return hits

            ctx = reasoning.Context(llm, search, [])
            answer, route = router.answer(question, ctx, route, yes_no)
            if answer is not None:
                sources = [found[i] for i in sorted(ctx.retrieved)]
        return CortexResponse(question, NOT_FOUND if answer is None else answer, sources,
                              time.perf_counter() - t0, self.llm.calls, route)

    def close(self) -> None:
        self.archive.close()
