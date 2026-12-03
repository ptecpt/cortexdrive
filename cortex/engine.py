"""CortexEngine: unified pipeline combining MathCompass + HDD Storage + qwen3.5:4b.

Supports both fast single-hop `ask()` and iterative multi-hop `ask_iterative()`
where `qwen3.5:4b` actively drives the MathCompass across distant Morton cells.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from cortex.compass import normalize_text
from cortex.intelligence import IntelligenceEngine, IntelligenceResult
from cortex.storage import CortexStorage, RetrievalTrace, RetrievedFact


@dataclass(slots=True)
class CortexResponse:
    query: str
    answer: str
    trace: RetrievalTrace
    llm: IntelligenceResult

    @property
    def total_time_ms(self) -> float:
        return self.trace.math_time_ms + self.trace.hdd_io_time_ms + self.llm.llm_time_ms


@dataclass(slots=True)
class HopTrace:
    hop: int
    seek_query: str
    retrieval: RetrievalTrace
    llm_step_ms: float


@dataclass(slots=True)
class MultiHopResponse:
    query: str
    answer: str
    hops: list[HopTrace] = field(default_factory=list)
    facts_used: list[RetrievedFact] = field(default_factory=list)
    total_llm_ms: float = 0.0

    @property
    def total_seeks(self) -> int:
        return sum(h.retrieval.hdd_seeks for h in self.hops)

    @property
    def total_bytes_read(self) -> int:
        return sum(h.retrieval.bytes_read for h in self.hops)

    @property
    def total_math_io_ms(self) -> float:
        return sum(h.retrieval.math_time_ms + h.retrieval.hdd_io_time_ms for h in self.hops)


class CortexEngine:
    """High-level interface for CortexDrive."""

    def __init__(self, db_dir: str | Path, model: str = "qwen3.5:4b") -> None:
        self.storage = CortexStorage(db_dir)
        self.intelligence = IntelligenceEngine(model=model)

    def build_knowledge(
        self,
        facts: list[str],
        dim: int = 256,
        bits_per_axis: int = 7,
    ) -> dict[str, float | int]:
        return self.storage.build(facts, dim=dim, bits_per_axis=bits_per_axis)

    def load(self) -> None:
        self.storage.load()

    def learn(self, fact_text: str) -> dict[str, object]:
        """Append a new episodic fact to the Hippocampus (WAL + RAM) without touching cortex.bin."""
        return self.storage.append_hippocampus(fact_text)

    def sleep(self) -> dict[str, float | int]:
        """Consolidate all Hippocampus WAL facts sequentially into cortex.bin and cortex.idx."""
        return self.storage.consolidate_sleep()

    def ask(self, query: str, top_k: int = 3, max_probes: int = 10) -> CortexResponse:
        trace = self.storage.query(query, top_k=top_k, max_probes=max_probes)
        llm_res = self.intelligence.answer_grounded(query, trace.facts)
        return CortexResponse(
            query=query,
            answer=llm_res.answer,
            trace=trace,
            llm=llm_res,
        )

    def ask_iterative(
        self,
        query: str,
        max_hops: int = 4,
        top_k_per_hop: int = 2,
        max_probes: int = 10,
    ) -> MultiHopResponse:
        """Iterative cycle: Think -> Emit SEEK -> Purge visited anchors + IOR -> Read Micro-Cell -> Answer."""
        if self.storage.compass is None:
            self.storage.load()
        assert self.storage.compass is not None

        accumulated: dict[int, RetrievedFact] = {}
        previous_seeks: list[str] = []
        seen_seeks_norm: set[str] = set()
        visited_anchors: list[str] = []
        visited_anchors_set: set[str] = set()
        visited_cells: set[int] = set()
        hops: list[HopTrace] = []
        total_llm_ms = 0.0
        final_answer = ""

        def _purge_visited_anchors(raw_seek: str) -> str:
            if not visited_anchors_set:
                return raw_seek
            kept = [
                tok
                for tok in re.split(r"\s+", raw_seek.strip())
                if normalize_text(re.sub(r"^[^\w]+|[^\w]+$", "", tok)) not in visited_anchors_set
            ]
            cleaned = " ".join(kept).strip()
            return cleaned if cleaned else raw_seek

        for hop_idx in range(1, max_hops + 2):
            force = hop_idx > max_hops
            action, payload, llm_res = self.intelligence.decide_next_step(
                original_query=query,
                accumulated_facts=list(accumulated.values()),
                previous_seeks=previous_seeks,
                visited_anchors=visited_anchors,
                force_answer=force,
            )
            total_llm_ms += llm_res.llm_time_ms

            if action == "ANSWER" or force:
                final_answer = payload
                break

            effective_seek = _purge_visited_anchors(payload)
            seek_norm = normalize_text(effective_seek).strip()
            if seek_norm in seen_seeks_norm:
                _, final_answer, final_res = self.intelligence.decide_next_step(
                    original_query=query,
                    accumulated_facts=list(accumulated.values()),
                    previous_seeks=previous_seeks,
                    visited_anchors=visited_anchors,
                    force_answer=True,
                )
                total_llm_ms += final_res.llm_time_ms
                break

            seen_seeks_norm.add(seek_norm)
            previous_seeks.append(effective_seek)

            trace = self.storage.query(
                effective_seek,
                top_k=top_k_per_hop,
                max_probes=max_probes,
                inhibited_cells=visited_cells,
            )

            # Record newly explored anchors & Morton cells for blacklist + IOR
            for anchor in self.storage.compass.top_anchor_tokens(effective_seek, k=2):
                if anchor not in visited_anchors_set:
                    visited_anchors_set.add(anchor)
                    visited_anchors.append(anchor)

            visited_cells.add(trace.primary_cell)
            for f in trace.facts:
                visited_cells.add(f.cell_id)
                prev = accumulated.get(f.fact_id)
                if prev is None or f.score > prev.score:
                    accumulated[f.fact_id] = f

            hops.append(
                HopTrace(
                    hop=hop_idx,
                    seek_query=effective_seek,
                    retrieval=trace,
                    llm_step_ms=llm_res.llm_time_ms,
                )
            )

        return MultiHopResponse(
            query=query,
            answer=final_answer,
            hops=hops,
            facts_used=list(accumulated.values()),
            total_llm_ms=total_llm_ms,
        )

    def close(self) -> None:
        self.storage.close()
