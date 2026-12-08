"""CortexEngine: a SQLite FTS5 archive (knowledge) plus the multi-step path of cortex.production (small local model).

The path measured in docs/parte-c-resultados.md (`reasoning.combined`) is kept for the evaluation only.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import partial, wraps
from pathlib import Path
from typing import Callable

import ollama

from cortex import ingest, production, reasoning, router, websearch
from cortex.fts import FtsArchive

NOT_FOUND = "Information not found in the knowledge base."
# written by code in front of a factual answer taken from the web: the model called web pages "your documents"
FROM_WEB = "Not in your documents. From the internet:" + chr(10) * 2
TOO_LONG = "The text is too long for the model: nothing was answered."
# Context window for everyday use (the evaluation used 8192; its largest prompt was 4,443 tokens,
# and the longest reply allowed is 1,400).
# shortcut: a longer prompt is refused and the answer is TOO_LONG; raise this, or trim what is read, if stored paragraphs
# are much longer than a few hundred words.
NUM_CTX = 6144


@dataclass(slots=True)
class CortexResponse:
    question: str
    answer: str
    sources: list[str]  # the paragraphs the answer was synthesised from
    seconds: float
    llm_calls: int
    route: str = ""  # path taken by ask_routed; empty from ask
    citations: list[str] = field(default_factory=list)  # one per source; "" for a fact that came from no file

    @property
    def unread(self) -> bool:
        """An answer given with nothing read: it cannot come from the knowledge base. Creative answers too, because a
        request about the documents can be mistaken for a writing one."""
        return not self.sources and self.answer not in (NOT_FOUND, TOO_LONG)

    def excerpts(self) -> list[tuple[str, str]]:
        """(citation, excerpt) for every paragraph read, those that literally contain the answer first.

        Reading a paragraph does not prove the answer: the model can misread it or invent.
        """
        # a chunk from a file starts with its context line, which the citation already says
        pairs = [(c, s.partition(chr(10))[2] if c else s) for s, c in zip(self.sources, self.citations)]
        return sorted(pairs, key=lambda pair: not production.written(self.answer, [(0, pair[1])]))


def _refuse_oversize() -> None:
    """Make Ollama refuse a prompt over num_ctx. By default it cuts it without saying so for some models (seen with a
    text-only one: half the window kept, the start lost). The Python client has no `truncate` argument, so it is added
    to every chat request of its default client, whoever makes it.

    shortcut: relies on a private method of `ollama` (0.6.3); test_engine_unit fails if an upgrade drops it.
    """
    client = ollama.chat.__self__
    if getattr(client, "_refuses_oversize", False):
        return
    send = client._request

    def request(cls, method, path, **kwargs):
        if path == "/api/chat":
            kwargs["json"]["truncate"] = False
        return send(cls, method, path, **kwargs)

    client._request, client._refuses_oversize = request, True


def _answer_too_long(ask: Callable[..., CortexResponse]) -> Callable[..., CortexResponse]:
    """Answer TOO_LONG when Ollama refuses a prompt that does not fit the context; every other error is raised."""

    @wraps(ask)
    def wrapper(self: CortexEngine, question: str, *args, **kwargs) -> CortexResponse:
        t0 = time.perf_counter()
        try:
            return ask(self, question, *args, **kwargs)
        except ollama.ResponseError as error:
            # shortcut: recognised by Ollama's wording; an older or newer one that words it otherwise raises as before
            if error.status_code != 400 or not any(w in str(error.error) for w in ("context size", "context length")):
                raise
            return CortexResponse(question, TOO_LONG, [], time.perf_counter() - t0, self.llm.calls)

    return wrapper


class CortexEngine:
    def __init__(self, path: str | Path, model: str = reasoning.MODEL, num_ctx: int = NUM_CTX) -> None:
        _refuse_oversize()
        self.archive = FtsArchive(path, prefixes=True)
        self.llm = reasoning.LLM(model)
        self.num_ctx = num_ctx

    def build_knowledge(self, texts: list[str]) -> int:
        """Replace everything stored with `texts`. Returns how many were kept."""
        kept = [t.strip() for t in texts if t.strip()]
        ingest.clear(self.archive.con)  # first: a failure must never leave old citations on new IDs
        self.archive.build(kept)
        return len(kept)

    def index(self, folder: str | Path) -> ingest.Report:
        """Bring the archive up to date with a folder of documents."""
        return ingest.index(self.archive, folder)

    def learn(self, text: str) -> int:
        if not text.strip():
            raise ValueError("Cannot learn an empty fact.")
        return self.archive.add(text.strip())

    def count(self) -> int:
        return self.archive.count()

    def _searcher(self, question: str, found: dict[int, str]) -> Callable[[str, int], list[tuple[int, str]]]:
        """A search that keeps what it returned in `found`. A sub-search that finds nothing (the planner may write it
        in another language than the documents) is replaced by a search for the question itself."""

        def search(query: str, k: int) -> list[tuple[int, str]]:
            hits = self.archive.search(query, k) or self.archive.search(question, k)
            found.update(hits)
            return hits

        return search

    @_answer_too_long
    def ask(self, question: str) -> CortexResponse:
        """Answer from the archive, or "not found" when what was read does not give the answer."""
        t0 = time.perf_counter()
        self.llm.reset()
        found: dict[int, str] = {}
        answer, ids = None, []
        if self.count():
            ctx = reasoning.Context(partial(self.llm, num_ctx=self.num_ctx), self._searcher(question, found), [])
            answer = production.answer(question, ctx)
            if answer is not None:
                ids = sorted(ctx.retrieved)
        return CortexResponse(question, NOT_FOUND if answer is None else answer, [found[i] for i in ids],
                              time.perf_counter() - t0, self.llm.calls,
                              citations=ingest.citations(self.archive.con, ids))

    @_answer_too_long
    def ask_routed(self, question: str, on_text: Callable[[str], None] | None = None, documents: bool = True,
                   web: bool = False, think: bool = False) -> CortexResponse:
        """What the CLI and the server use by default: the model picks the path (docs/design/2026-12-04-router-design.md).

        documents: read the archive, for writing requests too. web: also search DuckDuckGo with the question, which
        leaves this computer. think: let the model reason first. A written answer reaches `on_text` as it comes.
        """
        t0 = time.perf_counter()
        self.llm.reset()
        llm = partial(self.llm, num_ctx=self.num_ctx)
        route, yes_no = router.classify(question, llm) if documents else ("creative", False)
        answer, ids, found, online = None, [], {}, []
        factual = route != "creative"
        if factual and not think and self.count():
            ctx = reasoning.Context(llm, self._searcher(question, found), [])
            answer, route = router.answer(question, ctx, route, yes_no)
            if answer is not None:
                ids = sorted(ctx.retrieved)
        # The model writes: writing requests, thinking, and the web, which a factual question only reaches when the
        # documents did not answer it
        # the web is not asked about the user's own matters: that stays "not found"
        if web and factual and documents and answer is None:
            web = router.public(question, llm)
        if answer is None and (web or think or not factual):
            if documents and self.count() and (think or not factual):
                ctx = reasoning.Context(llm, self._searcher(question, found), [])
                # a factual question still searches in steps; anything else reads what the request itself finds
                hits = production._hops(question, ctx, yes_no) if factual else ctx.find(question, 8)
                ids = sorted(i for i, _ in hits)
                headed = [i for i, c in zip(ids, ingest.citations(self.archive.con, ids)) if c]
                if headed:
                    heads = [found[i].partition("\n")[0] for i in headed]
                    old = {headed[n] for n in router.outdated(question, heads, llm)}
                    ids = [i for i in ids if i not in old]
            if web:
                online, route = websearch.search(question), "web"
            excerpts = [found[i] for i in ids] + [f"(web page) {text}" for _, text in online]
            # a factual question with nothing read stays "not found", never answered from memory
            if not factual or excerpts:
                prefix = FROM_WEB if factual and documents and online else ""
                if prefix and on_text:
                    on_text(prefix)
                answer = prefix + router.creative(question, self.llm.model, self.num_ctx, on_text, excerpts=excerpts,
                                         think=think)
                self.llm.calls += 1
        return CortexResponse(question, NOT_FOUND if answer is None else answer,
                              [found[i] for i in ids] + [text for _, text in online], time.perf_counter() - t0,
                              self.llm.calls, route,
                              ingest.citations(self.archive.con, ids) + [url for url, _ in online])

    def close(self) -> None:
        self.archive.close()
