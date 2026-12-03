"""Intelligence Layer: uses a small local LLM (qwen3.5:4b) strictly for
reasoning and concise synthesis, completely decoupled from factual storage.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import ollama

from cortex.storage import RetrievedFact

_NOT_FOUND = "Information not found in the knowledge base."

_GROUNDED_SYSTEM_PROMPT = (
    "You are a concise reasoning engine. Do NOT use prior memory and do NOT invent facts. "
    "Answer the user's question using EXCLUSIVELY the atomic facts provided. "
    "Give a direct, exact and concise answer (1 to 2 sentences), in the same language as the question. "
    f"If the facts do not contain the answer, say only: '{_NOT_FOUND}'"
)

_RAW_SYSTEM_PROMPT = (
    "Answer the user's question concisely (1 to 2 sentences), in the same language as the question. "
    "If you are not absolutely sure of the exact fact, say 'I don't know'."
)

_ITERATIVE_SYSTEM_PROMPT = (
    "You are an iterative reasoning engine connected to an on-disk encyclopedia (CortexDrive). "
    "Do NOT use prior memory, do NOT infer implicit facts and do NOT invent answers.\n"
    "At each step you receive the question and the facts retrieved so far.\n"
    "Golden rule: if a retrieved fact mentions an intermediate entity (e.g. a star, "
    "person, protocol or code) but you still lack the detail the question asks for, "
    "do NOT give up and do NOT answer yet — emit a new SEEK with the exact name of that entity!\n"
    "Example: if the fact says 'Kepler-992b orbits the star Gliese-992' and the question asks for the star's temperature, "
    "write: SEEK: Gliese-992 temperature\n\n"
    "Reply in EXACTLY one of these two forms (no extra text):\n"
    "1) To look up a missing fact or entity (use only 1 to 3 exact keywords):\n"
    "SEEK: <exact entity>\n"
    "2) Only when the retrieved facts explicitly contain the final answer:\n"
    "ANSWER: <concise, direct final answer in 1 to 2 sentences, in the same language as the question>\n"
    "If you already searched for the specific entity and it does not exist:\n"
    f"ANSWER: {_NOT_FOUND}"
)


@dataclass(slots=True)
class IntelligenceResult:
    answer: str
    llm_time_ms: float
    prompt_tokens: int
    eval_tokens: int


class IntelligenceEngine:
    """Thin wrapper around Ollama local small model (`qwen3.5:4b`)."""

    def __init__(self, model: str = "qwen3.5:4b") -> None:
        self.model = model

    def _call_ollama(self, system: str, user: str, max_tokens: int = 160) -> IntelligenceResult:
        t0 = time.perf_counter()
        kwargs = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {
                "temperature": 0.1,
                "num_predict": max_tokens,
            },
            "think": False,
        }
        try:
            resp = ollama.chat(**kwargs)
        except TypeError:
            kwargs.pop("think", None)
            resp = ollama.chat(**kwargs)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        content = resp["message"]["content"].strip()
        return IntelligenceResult(
            answer=content,
            llm_time_ms=elapsed_ms,
            prompt_tokens=int(resp.get("prompt_eval_count") or 0),
            eval_tokens=int(resp.get("eval_count") or 0),
        )

    def answer_grounded(self, query: str, facts: list[RetrievedFact]) -> IntelligenceResult:
        """Synthesize a concise answer from mathematically addressed atomic facts."""
        if not facts:
            return IntelligenceResult(
                answer=_NOT_FOUND,
                llm_time_ms=0.0,
                prompt_tokens=0,
                eval_tokens=0,
            )

        facts_block = "\n".join(f"- {f.text}" for f in facts)
        user_msg = f"Retrieved facts:\n{facts_block}\n\nQuestion: {query}"
        return self._call_ollama(_GROUNDED_SYSTEM_PROMPT, user_msg)

    def answer_raw(self, query: str) -> IntelligenceResult:
        """Baseline: ask the small model directly without external knowledge."""
        return self._call_ollama(_RAW_SYSTEM_PROMPT, query)

    def decide_next_step(
        self,
        original_query: str,
        accumulated_facts: list[RetrievedFact],
        previous_seeks: list[str],
        visited_anchors: list[str] | None = None,
        force_answer: bool = False,
    ) -> tuple[str, str, IntelligenceResult]:
        """Iterative reasoning step: returns (action='SEEK'|'ANSWER', payload, result)."""
        facts_str = (
            "\n".join(f"- [cell {f.cell_id}] {f.text}" for f in accumulated_facts)
            if accumulated_facts
            else "(no facts retrieved yet)"
        )
        seeks_str = ", ".join(previous_seeks) if previous_seeks else "(none)"
        prohibition_note = (
            f"\nSTRICTLY FORBIDDEN: you already searched [{', '.join(visited_anchors)}]. "
            "Do NOT repeat any term from this list in the next SEEK. "
            "Write only the name of the NEW entity discovered in the previous fact."
            if visited_anchors and not force_answer
            else ""
        )
        force_note = (
            "\nWARNING: you have reached the hop limit. You must reply with ANSWER: now."
            if force_answer
            else ""
        )
        user_msg = (
            f"Original question: {original_query}\n"
            f"Searches already done: {seeks_str}\n"
            f"Facts retrieved so far:\n{facts_str}{prohibition_note}{force_note}"
        )
        res = self._call_ollama(_ITERATIVE_SYSTEM_PROMPT, user_msg, max_tokens=180)
        raw = res.answer.strip()

        upper = raw.upper()
        if not force_answer and upper.startswith("SEEK:"):
            payload = raw[5:].strip().strip('"').strip("'")
            if payload:
                return "SEEK", payload, res

        if upper.startswith("ANSWER:"):
            return "ANSWER", raw[7:].strip(), res

        # Fallback: if model forgot prefix, treat as final answer unless no facts exist yet
        if not accumulated_facts and not force_answer:
            return "SEEK", original_query, res
        return "ANSWER", raw, res
