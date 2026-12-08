"""The model client, the planner prompts and the small helpers the engine's path (cortex.production) is built on."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable

import ollama

MODEL = "qwen3.5:4b"
OPTIONS = {"temperature": 0.0, "seed": 1, "presence_penalty": 1.5, "num_ctx": 8192}
# Thinking uses the model's own sampler
THINK_SAMPLING = {"temperature": 1.0, "top_k": 20, "top_p": 0.95}
_PLAN = (
    "You solve a question step by step with a search engine over encyclopedia paragraphs. "
    "You see the question and the notes (sub-questions already answered). Reply with exactly one line:\n"
    "SEARCH: <one simple sub-question naming the entity you need to look up next>\n"
    "or, only when the notes are enough:\n"
    "FINAL: <answer in as few words as possible, or yes/no>\n"
    "With no notes yet you must SEARCH. Never repeat a sub-question."
)
# Guarded planner (docs/design/2026-12-04-planeador-design.md)
_PLAN_GUARDED = _PLAN + (
    " Each sub-question asks for exactly one relation of one entity. Use the exact name found in the notes. "
    "Never ask a yes/no sub-question. Do not reply FINAL while any part of the question has not been looked up."
)
_NUDGE = (
    "\nThat did not complete the question. Ask a different SEARCH: about one relation of an entity named in the "
    "notes or in the question."
)
MAX_NUDGES = 2


def _schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


# Above the largest JSON the schema allows (1,253 tokens, all digits): the bounds stop the model, not this cap
_EXTRACT_TOKENS = 1400


def _text(max_length: int) -> dict:
    return {"type": "string", "maxLength": max_length}


class LLM:
    """Ollama call that records tokens, time, length cut-offs, exhausted thinking budgets and raw outputs."""

    def __init__(self, model: str = MODEL) -> None:
        self.model = model
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.max_prompt_tokens = 0
        self.output_tokens = 0
        self.truncated = False
        self.budget_hits = 0
        self.seconds = 0.0
        self.raw: list[str] = []

    def __call__(
        self, system: str, user: str, *, think: bool = False, num_predict: int = 200,
        schema: dict | None = None, **options: float,
    ) -> str:
        t0 = time.perf_counter()
        resp = ollama.chat(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            think=think,
            format=schema,
            options={**OPTIONS, **(THINK_SAMPLING if think else {}), "num_predict": num_predict, **options},
        )
        self.seconds += time.perf_counter() - t0
        self.calls += 1
        self.prompt_tokens += resp.prompt_eval_count or 0
        self.max_prompt_tokens = max(self.max_prompt_tokens, resp.prompt_eval_count or 0)
        self.output_tokens += resp.eval_count or 0
        if think and resp.message.thinking:
            self.raw.append(f"<think>{resp.message.thinking}</think>")
        self.raw.append(resp.message.content or "")
        if think and resp.done_reason == "length":
            self.budget_hits += 1
            notes = resp.message.thinking or ""
            return self(system, f"{user}\n\nYour reasoning so far:\n{notes}\n\n"
                                "The time to think is over. Give the most likely answer, and only the answer.")
        self.truncated |= resp.done_reason == "length"
        return (resp.message.content or "").strip()


@dataclass
class Context:
    llm: Callable[..., str]
    search: Callable[[str, int], list[tuple[int, str]]]
    gold: list[tuple[int, str]]
    graph: dict[tuple[str, str], str] = field(default_factory=dict)
    retrieved: set[int] = field(default_factory=set)

    def find(self, query: str, k: int = 5) -> list[tuple[int, str]]:
        hits = self.search(query, k)
        self.retrieved.update(i for i, _ in hits)
        return hits


def _prompt(question: str, paragraphs: list[tuple[int, str]], notes: str = "") -> str:
    block = "\n".join(f"[{n}] {text}" for n, (_, text) in enumerate(paragraphs, 1))
    return f"Paragraphs:\n{block}\n{notes}\nQuestion: {question}"


def _json(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
