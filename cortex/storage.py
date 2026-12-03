"""Anchor-addressed disk storage engine for CortexDrive.

Layout:
- `cortex.idx` (RAM): 32,768 macro-cell entries (offset, length, count) = 512 KB.
- `cortex.bin` (disk): each macro-cell starts with a compact Micro-TOC
  (`(num_micros + 1) * uint32` = 260 bytes) followed by contiguous micro-cells.
- `cortex.hot` (RAM): anchors too frequent to have a list of their own.

A fact is stored under the cells of its rarest salient anchors. Frequent anchors
are only addressed in pairs, so no single entity grows an unbounded list.
"""

from __future__ import annotations

import os
import shutil
import struct
import time
from array import array
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Iterable

import numpy as np
import xxhash

from cortex.compass import MathCompass, normalize_text, _TOKEN_RE, STOPWORDS

# Header: magic (8B), version (u32), dim (u32), bits_per_axis (u32), seed (u32), total_facts (u64)
_IDX_HEADER_FMT = "<8sIIIIQ"
_IDX_HEADER_SIZE = struct.calcsize(_IDX_HEADER_FMT)
_IDX_MAGIC = b"CTXIDX03"

# Macro-cell entry in RAM: offset (u64), byte_length (u32), fact_count (u32) -> 16 bytes/macro
_MACRO_ENTRY_DTYPE = np.dtype([
    ("offset", np.uint64),
    ("length", np.uint32),
    ("count", np.uint32),
])

# Record header inside cortex.bin: fact_id (u32), simhash64 (u64), text_len (u16)
_REC_HDR_FMT = "<IQH"
_REC_HDR_SIZE = struct.calcsize(_REC_HDR_FMT)

_MACRO_BITS_CAP = 15  # 32,768 macro-cells = 512 KB fixed in RAM
_SINGLE_SEEK_THRESHOLD = 65536  # 64 KB
_U32_MAX = 0xFFFFFFFF  # fact IDs, macro-cell lengths and micro-TOC offsets are uint32
_HOT_LIMIT = 256  # anchors found in more facts than this are only addressed in pairs
_PARTITIONS = 256  # build() sorts one partition of macro-cells at a time in RAM
_DF_SLOTS = 1 << 22  # fixed-size hashed anchor frequency counters (16 MB)


@dataclass(slots=True)
class RetrievedFact:
    fact_id: int
    text: str
    score: float
    cell_id: int


@dataclass(slots=True)
class RetrievalTrace:
    query: str
    primary_cell: int
    probes_used: int
    hdd_seeks: int
    bytes_read: int
    total_db_bytes: int
    math_time_ms: float
    hdd_io_time_ms: float
    facts: list[RetrievedFact]

    @property
    def scan_reduction(self) -> float:
        if self.bytes_read <= 0:
            return 0.0
        return self.total_db_bytes / self.bytes_read


def _content_tokens(text: str) -> set[str]:
    norm = normalize_text(text)
    return {t for t in _TOKEN_RE.findall(norm) if t not in STOPWORDS and len(t) > 1}


class CortexStorage:
    """Manages `cortex.bin` (HDD) and `cortex.idx` (512 KB RAM macro-directory)."""

    def __init__(self, db_dir: str | Path) -> None:
        self.db_dir = Path(db_dir)
        self.bin_path = self.db_dir / "cortex.bin"
        self.idx_path = self.db_dir / "cortex.idx"
        self.wal_path = self.db_dir / "hippocampus.wal"
        self.hot_path = self.db_dir / "cortex.hot"
        self.hot: frozenset[str] = frozenset()

        self.compass: MathCompass | None = None
        self.macros: np.ndarray | None = None
        self.macro_bits: int = _MACRO_BITS_CAP
        self.micro_bits: int = 6
        self.num_macros: int = 1 << _MACRO_BITS_CAP
        self.num_micros: int = 1 << 6
        self.micro_mask: int = self.num_micros - 1
        self.total_facts: int = 0
        self.total_db_bytes: int = 0
        self._bin_file = None

        # Hippocampus: RAM episodic index keyed by 21-bit Morton cell_id
        self._hippo_cells: dict[int, list[tuple[int, int, np.ndarray, str]]] = {}
        self._hippo_count: int = 0

    def close(self) -> None:
        if self._bin_file is not None:
            self._bin_file.close()
            self._bin_file = None

    def __enter__(self) -> "CortexStorage":
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def _configure_hierarchy(self, total_bits: int) -> None:
        self.macro_bits = min(_MACRO_BITS_CAP, total_bits)
        self.micro_bits = total_bits - self.macro_bits
        self.num_macros = 1 << self.macro_bits
        self.num_micros = 1 << self.micro_bits
        self.micro_mask = self.num_micros - 1

    def _cells(self, text: str, query: bool = False) -> list[int]:
        """Morton cells that address `text`: rare anchors first, then pairs of frequent ones."""
        assert self.compass is not None
        tokens = self.compass.top_anchor_tokens(text, k=len(text))
        rare = [t for t in tokens if t not in self.hot][: 4 if query else 3]
        # shortcut: only the 3 most salient frequent anchors of a fact are paired (4 of a query), and a pair can itself
        # grow large; go to triples if measured reads per query show it.
        hot = sorted([t for t in tokens if t in self.hot][: 4 if query else 3])
        keys = rare + [f"{a} {b}" for a, b in combinations(hot, 2)] or [text]
        cells = (self.compass.vector_to_cell(self.compass.encode_vector(k)) for k in keys)
        return list(dict.fromkeys(cells))

    def _pack_macro(self, micro_map: dict[int, list[bytes]]) -> bytes:
        """Serialize one macro-cell: Micro-TOC followed by its micro-cells."""
        rel_offsets = np.zeros(self.num_micros + 1, dtype=np.uint32)
        cursor = (self.num_micros + 1) * 4
        chunks: list[bytes] = []
        for m_id in range(self.num_micros):
            rel_offsets[m_id] = cursor
            for rec in micro_map.get(m_id, ()):
                chunks.append(rec)
                cursor += len(rec)
            if cursor > _U32_MAX:
                raise OverflowError("Macro-cell exceeds the 4 GB format limit")
        rel_offsets[self.num_micros] = cursor
        return rel_offsets.tobytes() + b"".join(chunks)

    def _split_macro(self, buf: bytes) -> dict[int, list[bytes]]:
        """Inverse of `_pack_macro`: micro_id -> raw records."""
        assert self.compass is not None
        dim = self.compass.dim
        rel = np.frombuffer(buf, dtype=np.uint32, count=self.num_micros + 1)
        micro_map: dict[int, list[bytes]] = {}
        for m_id in range(self.num_micros):
            p, end = int(rel[m_id]), int(rel[m_id + 1])
            while p < end:
                text_len = struct.unpack_from(_REC_HDR_FMT, buf, p)[2]
                rec_end = p + _REC_HDR_SIZE + dim + text_len
                micro_map.setdefault(m_id, []).append(buf[p:rec_end])
                p = rec_end
        return micro_map

    def _write_index(self, macros: np.ndarray, total_facts: int) -> None:
        """Atomically replace `cortex.idx`."""
        assert self.compass is not None
        tmp_idx = self.db_dir / "cortex.idx.tmp"
        with open(tmp_idx, "wb") as f_idx:
            f_idx.write(
                struct.pack(
                    _IDX_HEADER_FMT,
                    _IDX_MAGIC,
                    3,
                    self.compass.dim,
                    self.compass.bits_per_axis,
                    self.compass.seed,
                    total_facts,
                )
            )
            f_idx.write(macros.tobytes())
            f_idx.flush()
            os.fsync(f_idx.fileno())
        os.replace(tmp_idx, self.idx_path)

    def build(
        self,
        facts: Iterable[str],
        dim: int = 256,
        bits_per_axis: int = 7,
        seed: int = 20261203,
        hot_limit: int = _HOT_LIMIT,
    ) -> dict[str, float | int]:
        """Encode and pack facts with bounded RAM: count anchors, partition on disk, sort each part."""
        t0 = time.perf_counter()
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.close()

        compass = MathCompass(dim=dim, bits_per_axis=bits_per_axis, seed=seed)
        self._configure_hierarchy(compass.total_bits)
        self.compass = compass

        tmp_dir = self.db_dir / "build.tmp"
        shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir()
        spool = tmp_dir / "facts.bin"

        # Pass 1: spool the (possibly one-shot) input and find the frequent anchors
        counts = array("I", bytes(4 * _DF_SLOTS))
        candidates: set[str] = set()
        total = 0
        with open(spool, "wb") as f_spool:
            for raw_text in facts:
                text = raw_text.strip()
                if not text:
                    continue
                data = text.encode("utf-8")[:65535]
                f_spool.write(struct.pack("<H", len(data)) + data)
                for tok in compass.top_anchor_tokens(text, k=len(text)):
                    slot = xxhash.xxh64_intdigest(tok.encode("utf-8")) % _DF_SLOTS
                    counts[slot] += 1
                    if counts[slot] > hot_limit:
                        candidates.add(tok)
                total += 1
        if total > _U32_MAX:
            raise OverflowError("Fact IDs are uint32")
        # Hash collisions only overcount, so recount the candidates exactly
        exact = dict.fromkeys(candidates, 0)
        with open(spool, "rb") as f_spool:
            for _ in range(total):
                data = f_spool.read(struct.unpack("<H", f_spool.read(2))[0])
                for tok in compass.top_anchor_tokens(data.decode("utf-8", errors="replace"), k=len(data)):
                    if tok in exact:
                        exact[tok] += 1
        hot = {tok for tok, n in exact.items() if n > hot_limit}
        self.hot = frozenset(hot)

        # Pass 2: append (micro_id, record) to the partition file of each target macro-cell
        per_part = max(1, self.num_macros // _PARTITIONS)
        parts = [open(tmp_dir / f"part{i:03d}", "wb") for i in range(self.num_macros // per_part)]
        active_micro_cells: set[int] = set()
        try:
            with open(spool, "rb") as f_spool:
                for fact_id in range(total):
                    data = f_spool.read(struct.unpack("<H", f_spool.read(2))[0])
                    text = data.decode("utf-8", errors="replace")
                    vec = compass.encode_vector(text)
                    rec = (
                        struct.pack(_REC_HDR_FMT, fact_id, compass.simhash64(vec), len(data))
                        + compass.quantize_int8(vec).tobytes()
                        + data
                    )
                    for cid in self._cells(text):
                        active_micro_cells.add(cid)
                        macro_id = cid >> self.micro_bits
                        parts[macro_id // per_part].write(
                            struct.pack("<IBI", macro_id, cid & self.micro_mask, len(rec)) + rec
                        )
        finally:
            for part in parts:
                part.close()

        # Pass 3: group one partition at a time and write macro-cells in order
        macros = np.zeros(self.num_macros, dtype=_MACRO_ENTRY_DTYPE)
        offset = 0
        entry_size = struct.calcsize("<IBI")
        with open(self.bin_path, "wb", buffering=1024 * 1024) as f_bin:
            for part in parts:
                raw = Path(part.name).read_bytes()
                buckets: dict[int, dict[int, list[bytes]]] = {}
                pos = 0
                while pos < len(raw):
                    macro_id, micro_id, size = struct.unpack_from("<IBI", raw, pos)
                    pos += entry_size
                    buckets.setdefault(macro_id, {}).setdefault(micro_id, []).append(raw[pos : pos + size])
                    pos += size
                for macro_id in sorted(buckets):
                    block = self._pack_macro(buckets[macro_id])
                    f_bin.write(block)
                    macros[macro_id] = (offset, len(block), sum(map(len, buckets[macro_id].values())))
                    offset += len(block)
            f_bin.flush()
            os.fsync(f_bin.fileno())

        self.hot_path.write_text("\n".join(sorted(hot)), encoding="utf-8")
        self._write_index(macros, total)
        shutil.rmtree(tmp_dir)

        self.macros = macros
        self.total_facts = total
        self.total_db_bytes = offset
        self._hippo_cells = {}
        self._hippo_count = 0
        if self.wal_path.exists():
            self.wal_path.unlink()

        return {
            "total_facts": total,
            "num_cells": compass.num_cells,
            "non_empty_cells": len(active_micro_cells),
            "non_empty_macros": int(np.count_nonzero(macros["count"])),
            "avg_facts_per_non_empty_cell": round(total / max(1, len(active_micro_cells)), 2),
            "hot_anchors": len(hot),
            "hdd_bin_bytes": offset,
            "ram_idx_bytes": int(macros.nbytes),
            "build_seconds": round(time.perf_counter() - t0, 3),
        }

    def load(self) -> None:
        """Load the fixed-size RAM macro-directory (`cortex.idx`) and open `cortex.bin`."""
        if not self.idx_path.exists() or not self.bin_path.exists():
            raise FileNotFoundError(f"CortexDrive database not found in {self.db_dir}")

        with open(self.idx_path, "rb") as f_idx:
            hdr_bytes = f_idx.read(_IDX_HEADER_SIZE)
            magic, _ver, dim, bits_per_axis, seed, total_facts = struct.unpack(
                _IDX_HEADER_FMT, hdr_bytes
            )
            if magic != _IDX_MAGIC:
                raise ValueError("Invalid cortex.idx magic header (rebuild required for v3)")
            macros_bytes = f_idx.read()

        self.compass = MathCompass(dim=dim, bits_per_axis=bits_per_axis, seed=seed)
        self._configure_hierarchy(self.compass.total_bits)
        self.macros = np.frombuffer(macros_bytes, dtype=_MACRO_ENTRY_DTYPE).copy()
        self.total_facts = int(total_facts)
        self.hot = frozenset(self.hot_path.read_text(encoding="utf-8").split())
        self.total_db_bytes = self.bin_path.stat().st_size
        self._bin_file = open(self.bin_path, "rb", buffering=0)
        self._load_hippocampus()

    def _index_hippo_in_ram(self, fact_id: int, sig: int, vec: np.ndarray, text: str) -> list[int]:
        target_cells = self._cells(text)
        entry = (fact_id, sig, vec, text)
        for cid in target_cells:
            self._hippo_cells.setdefault(cid, []).append(entry)
        return target_cells

    def _load_hippocampus(self) -> None:
        """Replay `hippocampus.wal` into the RAM 21-bit Morton dictionary."""
        self._hippo_cells = {}
        self._hippo_count = 0
        if not self.wal_path.exists() or self.compass is None:
            return

        dim = self.compass.dim
        raw = self.wal_path.read_bytes()
        pos = 0
        raw_len = len(raw)
        while pos + _REC_HDR_SIZE + dim <= raw_len:
            fid, sig, text_len = struct.unpack_from(_REC_HDR_FMT, raw, pos)
            vec_start = pos + _REC_HDR_SIZE
            text_start = vec_start + dim
            text_end = text_start + text_len
            if text_end > raw_len:
                break
            vec = (
                np.frombuffer(raw, dtype=np.int8, count=dim, offset=vec_start).astype(np.float32)
                / 127.0
            )
            text = raw[text_start:text_end].decode("utf-8", errors="replace")
            self._index_hippo_in_ram(fid, sig, vec, text)
            self._hippo_count += 1
            pos = text_end

    def append_hippocampus(self, text: str) -> dict[str, object]:
        """Append a new episodic fact to `hippocampus.wal` + RAM without touching `cortex.bin`."""
        if self.compass is None or self.macros is None or self._bin_file is None:
            self.load()
        assert self.compass is not None

        clean = text.strip()
        if not clean:
            raise ValueError("Cannot learn an empty fact.")

        vec = self.compass.encode_vector(clean)
        sig = self.compass.simhash64(vec)
        q_vec_bytes = self.compass.quantize_int8(vec).tobytes()
        text_bytes = clean.encode("utf-8")[:65535]

        fact_id = self.total_facts + self._hippo_count  # the ID it keeps after sleep
        if fact_id > _U32_MAX:
            raise OverflowError("Fact IDs are uint32")
        hdr = struct.pack(_REC_HDR_FMT, fact_id, sig, len(text_bytes))

        with open(self.wal_path, "ab") as f_wal:
            f_wal.write(hdr)
            f_wal.write(q_vec_bytes)
            f_wal.write(text_bytes)
            f_wal.flush()
            os.fsync(f_wal.fileno())

        unit_vec = np.frombuffer(q_vec_bytes, dtype=np.int8).astype(np.float32) / 127.0
        cells = self._index_hippo_in_ram(fact_id, sig, unit_vec, clean)
        self._hippo_count += 1
        return {
            "fact_id": fact_id,
            "morton_cells": cells,
            "hippocampus_count": self._hippo_count,
            "wal_bytes": self.wal_path.stat().st_size,
        }

    def consolidate_sleep(self) -> dict[str, float | int]:
        """Sleep Cycle: linearly merge `hippocampus.wal` into `cortex.bin` in 1 sequential pass."""
        if self.compass is None or self.macros is None:
            self.load()
        assert self.compass is not None and self.macros is not None

        if self._hippo_count == 0 and (not self.wal_path.exists() or self.wal_path.stat().st_size == 0):
            return {
                "consolidated_facts": 0,
                "total_facts": self.total_facts,
                "hdd_bin_bytes": self.total_db_bytes,
                "ram_idx_bytes": int(self.macros.nbytes),
                "sleep_seconds": 0.0,
            }

        t0 = time.perf_counter()
        dim = self.compass.dim
        raw_wal = self.wal_path.read_bytes() if self.wal_path.exists() else b""

        # Parse WAL records and group by 21-bit Morton (macro_id, micro_id)
        # Value tuple: (simhash64, unit_vec, anchors_list, content_tokens, packed_rec_bytes)
        hippo_macro_buckets: dict[
            int, dict[int, list[tuple[int, np.ndarray, list[str], set[str], bytes]]]
        ] = {}
        pos = 0
        raw_len = len(raw_wal)
        new_facts_count = 0
        next_fid = self.total_facts

        while pos + _REC_HDR_SIZE + dim <= raw_len:
            _old_fid, sig, text_len = struct.unpack_from(_REC_HDR_FMT, raw_wal, pos)
            vec_start = pos + _REC_HDR_SIZE
            text_start = vec_start + dim
            text_end = text_start + text_len
            if text_end > raw_len:
                break

            q_vec_bytes = raw_wal[vec_start:text_start]
            text_bytes = raw_wal[text_start:text_end]
            text = text_bytes.decode("utf-8", errors="replace")
            unit_vec = np.frombuffer(q_vec_bytes, dtype=np.int8).astype(np.float32) / 127.0

            anchors = self.compass.top_anchor_tokens(text, k=3)
            tokens = _content_tokens(text)
            target_cells = self._cells(text)

            packed_rec = struct.pack(_REC_HDR_FMT, next_fid, sig, text_len) + q_vec_bytes + text_bytes
            item = (sig, unit_vec, anchors, tokens, packed_rec)
            for cid in target_cells:
                macro_id = cid >> self.micro_bits
                micro_id = cid & self.micro_mask
                hippo_macro_buckets.setdefault(macro_id, {}).setdefault(micro_id, []).append(item)

            next_fid += 1
            new_facts_count += 1
            pos = text_end

        # Pre-scan only the affected macro-cells (< 2 ms) to collect all superseded fact_ids globally
        superseded_ids: set[int] = set()
        stale_macros: set[int] = set()  # every macro-cell holding a copy of a superseded fact
        with open(self.bin_path, "rb") as f_scan:
            for macro_id, micro_map in hippo_macro_buckets.items():
                old_entry = self.macros[macro_id]
                old_cnt = int(old_entry["count"])
                old_len = int(old_entry["length"])
                if old_cnt == 0 or old_len == 0:
                    continue
                f_scan.seek(int(old_entry["offset"]))
                old_buf = f_scan.read(old_len)
                old_rel = np.frombuffer(old_buf, dtype=np.uint32, count=self.num_micros + 1)
                for m_id, extra_items in micro_map.items():
                    s_idx = int(old_rel[m_id])
                    e_idx = int(old_rel[m_id + 1])
                    p = s_idx
                    while p < e_idx:
                        old_fid, old_sig, tlen = struct.unpack_from(_REC_HDR_FMT, old_buf, p)
                        vec_start = p + _REC_HDR_SIZE
                        text_start = vec_start + dim
                        rec_end = text_start + tlen
                        hamming_hits = [
                            item for item in extra_items if (old_sig ^ item[0]).bit_count() <= 24
                        ]
                        if hamming_hits:
                            old_vec = (
                                np.frombuffer(old_buf, dtype=np.int8, count=dim, offset=vec_start).astype(
                                    np.float32
                                )
                                / 127.0
                            )
                            old_text = old_buf[text_start:rec_end].decode("utf-8", errors="replace")
                            old_anchors = self.compass.top_anchor_tokens(old_text, k=3)
                            old_tokens = _content_tokens(old_text)
                            if old_anchors:
                                for _nsig, new_vec, new_anchors, new_tokens, _ in hamming_hits:
                                    if not new_anchors or old_anchors[0] != new_anchors[0]:
                                        continue
                                    if float(old_vec @ new_vec) < 0.50:
                                        continue
                                    union_len = len(old_tokens | new_tokens)
                                    jaccard = (len(old_tokens & new_tokens) / union_len) if union_len else 0.0
                                    if jaccard >= 0.30:
                                        superseded_ids.add(old_fid)
                                        stale_macros.update(c >> self.micro_bits for c in self._cells(old_text))
                                        break
                        p = rec_end

        # Rewrite only the touched macro-cells, appending them to cortex.bin. The old index
        # stays valid until the new one atomically replaces it.
        self.close()
        new_macros = self.macros.copy()
        replaced_records = 0

        with open(self.bin_path, "r+b") as f_bin:
            end = f_bin.seek(0, os.SEEK_END)
            for macro_id in sorted(stale_macros | hippo_macro_buckets.keys()):
                entry = self.macros[macro_id]
                micro_map: dict[int, list[bytes]] = {}
                if int(entry["length"]):
                    f_bin.seek(int(entry["offset"]))
                    micro_map = self._split_macro(f_bin.read(int(entry["length"])))
                for m_id, recs in micro_map.items():
                    kept = [r for r in recs if struct.unpack_from("<I", r)[0] not in superseded_ids]
                    replaced_records += len(recs) - len(kept)
                    micro_map[m_id] = kept
                for m_id, items in hippo_macro_buckets.get(macro_id, {}).items():
                    micro_map.setdefault(m_id, []).extend(item[-1] for item in items)

                count = sum(map(len, micro_map.values()))
                block = self._pack_macro(micro_map) if count else b""
                f_bin.seek(end)
                f_bin.write(block)
                new_macros[macro_id] = (end if count else 0, len(block), count)
                end += len(block)
            f_bin.flush()
            os.fsync(f_bin.fileno())

        self._write_index(new_macros, next_fid)
        self.wal_path.unlink(missing_ok=True)
        self.macros = new_macros
        self.total_facts = next_fid
        if end > 2 * int(new_macros["length"].sum()):
            end = self._compact()

        self.total_db_bytes = end
        self._hippo_cells = {}
        self._hippo_count = 0
        self._bin_file = open(self.bin_path, "rb", buffering=0)

        elapsed = time.perf_counter() - t0
        return {
            "consolidated_facts": new_facts_count,
            "replaced_records": replaced_records,
            "total_facts": self.total_facts,
            "hdd_bin_bytes": self.total_db_bytes,
            "ram_idx_bytes": int(new_macros.nbytes),
            "sleep_seconds": round(elapsed, 3),
        }

    def _compact(self) -> int:
        """Drop the dead space left by sleep cycles. Returns the new file size."""
        assert self.macros is not None
        tmp_bin = self.db_dir / "cortex.bin.tmp"
        macros = self.macros.copy()
        offset = 0
        with open(self.bin_path, "rb") as f_old, open(tmp_bin, "wb", buffering=4 * 1024 * 1024) as f_new:
            for macro_id in np.flatnonzero(macros["length"]):
                f_old.seek(int(macros[macro_id]["offset"]))
                f_new.write(f_old.read(int(macros[macro_id]["length"])))
                macros[macro_id]["offset"] = offset
                offset += int(macros[macro_id]["length"])
            f_new.flush()
            os.fsync(f_new.fileno())
        # shortcut: a crash between these two replaces corrupts the database; name the
        # .bin by generation inside cortex.idx if databases must survive that.
        total = self.total_facts
        os.replace(tmp_bin, self.bin_path)
        self._write_index(macros, total)
        self.macros = macros
        return offset

    def _score_hippocampus_cell(
        self,
        cell_id: int,
        q_vec: np.ndarray,
        q_sig: int,
        q_tokens: set[str],
    ) -> list[RetrievedFact]:
        entries = self._hippo_cells.get(cell_id)
        if not entries:
            return []

        results: list[RetrievedFact] = []
        for fid, sig, vec, text in entries:
            hamming = (sig ^ q_sig).bit_count()
            simhash_sim = 1.0 - (hamming / 64.0)
            cos_sim = float(vec @ q_vec)
            t_tokens = _content_tokens(text)
            overlap = (len(q_tokens & t_tokens) / len(q_tokens)) if q_tokens else 0.0
            combined = 0.55 * cos_sim + 0.15 * simhash_sim + 0.30 * overlap
            results.append(
                RetrievedFact(
                    fact_id=fid,
                    text=text,
                    score=combined,
                    cell_id=cell_id,
                )
            )
        return results

    def _read_micro_cell_bytes(self, cell_id: int) -> tuple[bytes, int, int]:
        """Read only the target micro-cell bytes from HDD using 1 or 2 seeks."""
        assert self.macros is not None and self._bin_file is not None
        macro_id = cell_id >> self.micro_bits
        micro_id = cell_id & self.micro_mask

        entry = self.macros[macro_id]
        macro_len = int(entry["length"])
        macro_count = int(entry["count"])
        if macro_count == 0 or macro_len == 0:
            return b"", 0, 0

        macro_offset = int(entry["offset"])
        toc_size = (self.num_micros + 1) * 4

        if macro_len <= _SINGLE_SEEK_THRESHOLD:
            # 1 single HDD seek reads the whole small macro-cell; slice micro-cell in RAM
            self._bin_file.seek(macro_offset)
            buf = self._bin_file.read(macro_len)
            rel_offsets = np.frombuffer(buf, dtype=np.uint32, count=self.num_micros + 1)
            rel_start = int(rel_offsets[micro_id])
            rel_end = int(rel_offsets[micro_id + 1])
            return buf[rel_start:rel_end], 1, len(buf)

        # Large macro-cell (10M+ scale): Seek 1 reads 260B Micro-TOC, Seek 2 reads exact micro-cell
        self._bin_file.seek(macro_offset)
        toc_buf = self._bin_file.read(toc_size)
        rel_offsets = np.frombuffer(toc_buf, dtype=np.uint32, count=self.num_micros + 1)
        rel_start = int(rel_offsets[micro_id])
        rel_end = int(rel_offsets[micro_id + 1])
        micro_len = rel_end - rel_start
        if micro_len <= 0:
            return b"", 1, len(toc_buf)

        self._bin_file.seek(macro_offset + rel_start)
        micro_buf = self._bin_file.read(micro_len)
        return micro_buf, 2, len(toc_buf) + len(micro_buf)

    def _read_and_score_cell(
        self,
        cell_id: int,
        q_vec: np.ndarray,
        q_sig: int,
        q_tokens: set[str],
    ) -> tuple[list[RetrievedFact], int, int]:
        """Read a micro-cell from HDD and score its facts with SimHash64 + cosine + overlap."""
        assert self.compass is not None
        raw, seeks, bytes_read = self._read_micro_cell_bytes(cell_id)
        if not raw:
            return [], seeks, bytes_read

        dim = self.compass.dim
        pos = 0
        raw_len = len(raw)

        candidates: list[tuple[int, int, int, int]] = []  # (fid, hamming, vec_start, text_end)
        while pos < raw_len:
            fid, sig, text_len = struct.unpack_from(_REC_HDR_FMT, raw, pos)
            vec_start = pos + _REC_HDR_SIZE
            text_start = vec_start + dim
            text_end = text_start + text_len
            hamming = (sig ^ q_sig).bit_count()
            candidates.append((fid, hamming, vec_start, text_end))
            pos = text_end

        count = len(candidates)
        vecs = np.empty((count, dim), dtype=np.float32)
        texts: list[str] = []
        fact_ids: list[int] = []
        simhash_sims: list[float] = []

        for i, (fid, hamming, vec_start, text_end) in enumerate(candidates):
            vecs[i] = (
                np.frombuffer(raw, dtype=np.int8, count=dim, offset=vec_start).astype(np.float32)
                / 127.0
            )
            text_start = vec_start + dim
            texts.append(raw[text_start:text_end].decode("utf-8", errors="replace"))
            fact_ids.append(fid)
            simhash_sims.append(1.0 - (hamming / 64.0))

        cos_scores = vecs @ q_vec

        results: list[RetrievedFact] = []
        for i in range(count):
            t_tokens = _content_tokens(texts[i])
            overlap = (len(q_tokens & t_tokens) / len(q_tokens)) if q_tokens else 0.0
            combined = 0.55 * float(cos_scores[i]) + 0.15 * simhash_sims[i] + 0.30 * overlap
            results.append(
                RetrievedFact(
                    fact_id=fact_ids[i],
                    text=texts[i],
                    score=combined,
                    cell_id=cell_id,
                )
            )

        return results, seeks, bytes_read

    def query(
        self,
        query_text: str,
        top_k: int = 3,
        max_probes: int = 10,
        early_stop_score: float = 0.52,
        inhibited_cells: set[int] | None = None,
    ) -> RetrievalTrace:
        """Locate and retrieve top-k atomic facts using 2-level Math Compass + HDD seek."""
        if self.compass is None or self.macros is None or self._bin_file is None:
            self.load()
        assert self.compass is not None and self.macros is not None

        t_math0 = time.perf_counter()
        q_vec = self.compass.encode_vector(query_text)
        q_sig = self.compass.simhash64(q_vec)
        q_tokens = _content_tokens(query_text)

        candidate_cells = self._cells(query_text, query=True)

        # Inhibition of Return (IOR): avoid re-visiting Morton cells already explored in this session
        if inhibited_cells:
            unvisited = [c for c in candidate_cells if c not in inhibited_cells]
            if unvisited:
                candidate_cells = unvisited

        primary_cell = candidate_cells[0]
        math_time_ms = (time.perf_counter() - t_math0) * 1000.0

        t_io0 = time.perf_counter()
        best_by_id: dict[int, RetrievedFact] = {}
        hdd_seeks = 0
        bytes_read = 0
        probes_used = 0

        for cell_id in candidate_cells[:max_probes]:
            probes_used += 1
            facts, seeks, nbytes = self._read_and_score_cell(cell_id, q_vec, q_sig, q_tokens)
            hippo_facts = self._score_hippocampus_cell(cell_id, q_vec, q_sig, q_tokens)
            hdd_seeks += seeks
            bytes_read += nbytes

            merged = facts + hippo_facts
            if merged:
                for f in merged:
                    prev = best_by_id.get(f.fact_id)
                    if prev is None or f.score > prev.score:
                        best_by_id[f.fact_id] = f
                best_so_far = max(f.score for f in best_by_id.values())
                if best_so_far >= early_stop_score:
                    break

        all_facts = sorted(best_by_id.values(), key=lambda f: f.score, reverse=True)
        hdd_io_time_ms = (time.perf_counter() - t_io0) * 1000.0

        return RetrievalTrace(
            query=query_text,
            primary_cell=primary_cell,
            probes_used=probes_used,
            hdd_seeks=hdd_seeks,
            bytes_read=bytes_read,
            total_db_bytes=self.total_db_bytes,
            math_time_ms=math_time_ms,
            hdd_io_time_ms=hdd_io_time_ms,
            facts=all_facts[:top_k],
        )
