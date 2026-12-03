"""2-Level Hierarchical Morton HDD storage engine for CortexDrive.

Scales to 21-bit+ Morton curves (2,097,152+ micro-cells) while keeping the RAM
directory (`cortex.idx`) fixed at 512 KB (32,768 macro-cells).

Layout:
- `cortex.idx` (RAM): 32,768 macro-cell entries (offset, length, count) = 512 KB.
- `cortex.bin` (HDD): each macro-cell starts with a compact Micro-TOC
  (`(num_micros + 1) * uint32` = 260 bytes for 21-bit Morton) followed by
  contiguous micro-cells. Records include a 64-bit SimHash filter + int8 vector.
"""

from __future__ import annotations

import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from cortex.compass import MathCompass, normalize_text, _TOKEN_RE, STOPWORDS

# Header: magic (8B), version (u32), dim (u32), bits_per_axis (u32), seed (u32), total_facts (u64)
_IDX_HEADER_FMT = "<8sIIIIQ"
_IDX_HEADER_SIZE = struct.calcsize(_IDX_HEADER_FMT)
_IDX_MAGIC = b"CTXIDX02"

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
_HIPPO_ID_BASE = 1_000_000_000  # Episodic fact IDs start at 1B to avoid colliding with cortex.bin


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

    def build(
        self,
        facts: Iterable[str],
        dim: int = 256,
        bits_per_axis: int = 7,
        seed: int = 20261203,
        use_anchors: bool = True,
        use_morton_3d: bool = True,
    ) -> dict[str, float | int]:
        """Encode, 2-level Morton-sort, and pack all atomic facts onto the HDD."""
        t0 = time.perf_counter()
        self.db_dir.mkdir(parents=True, exist_ok=True)
        self.close()

        compass = MathCompass(dim=dim, bits_per_axis=bits_per_axis, seed=seed)
        self._configure_hierarchy(compass.total_bits)

        # macro_id -> micro_id -> list of (fact_id, simhash64, q_vec_bytes, text_bytes)
        macro_buckets: dict[int, dict[int, list[tuple[int, int, bytes, bytes]]]] = {}
        active_micro_cells: set[int] = set()

        fact_id = 0
        for raw_text in facts:
            text = raw_text.strip()
            if not text:
                continue
            vec = compass.encode_vector(text)
            sig = compass.simhash64(vec)
            q_vec = compass.quantize_int8(vec).tobytes()
            text_bytes = text.encode("utf-8")
            if len(text_bytes) > 65535:
                text_bytes = text_bytes[:65535]

            target_cells: list[int] = []
            if use_morton_3d:
                target_cells.append(compass.vector_to_cell(vec))
            if use_anchors:
                for anchor in compass.top_anchor_tokens(text, k=3):
                    a_cell = compass.vector_to_cell(compass.encode_vector(anchor))
                    if a_cell not in target_cells:
                        target_cells.append(a_cell)
            if not target_cells:
                target_cells.append(compass.vector_to_cell(vec))

            rec = (fact_id, sig, q_vec, text_bytes)
            for cid in target_cells:
                active_micro_cells.add(cid)
                macro_id = cid >> self.micro_bits
                micro_id = cid & self.micro_mask
                macro_buckets.setdefault(macro_id, {}).setdefault(micro_id, []).append(rec)

            fact_id += 1

        macros = np.zeros(self.num_macros, dtype=_MACRO_ENTRY_DTYPE)
        current_offset = 0
        toc_size = (self.num_micros + 1) * 4

        with open(self.bin_path, "wb", buffering=1024 * 1024) as f_bin:
            for macro_id in sorted(macro_buckets.keys()):
                micro_map = macro_buckets[macro_id]
                macro_start = current_offset

                # Build Micro-TOC relative offsets
                rel_offsets = np.zeros(self.num_micros + 1, dtype=np.uint32)
                cursor = toc_size
                macro_count = 0

                packed_micros: list[bytes] = []
                for m_id in range(self.num_micros):
                    rel_offsets[m_id] = cursor
                    recs = micro_map.get(m_id)
                    if recs:
                        macro_count += len(recs)
                        for fid, sig, q_vec_bytes, text_bytes in recs:
                            hdr = struct.pack(_REC_HDR_FMT, fid, sig, len(text_bytes))
                            chunk = hdr + q_vec_bytes + text_bytes
                            packed_micros.append(chunk)
                            cursor += len(chunk)
                rel_offsets[self.num_micros] = cursor

                f_bin.write(rel_offsets.tobytes())
                for chunk in packed_micros:
                    f_bin.write(chunk)

                current_offset += cursor
                macros[macro_id]["offset"] = macro_start
                macros[macro_id]["length"] = cursor
                macros[macro_id]["count"] = macro_count

            f_bin.flush()
            os.fsync(f_bin.fileno())

        with open(self.idx_path, "wb") as f_idx:
            header = struct.pack(
                _IDX_HEADER_FMT,
                _IDX_MAGIC,
                2,
                dim,
                bits_per_axis,
                seed,
                fact_id,
            )
            f_idx.write(header)
            f_idx.write(macros.tobytes())
            f_idx.flush()

        self.compass = compass
        self.macros = macros
        self.total_facts = fact_id
        self.total_db_bytes = current_offset
        self._hippo_cells = {}
        self._hippo_count = 0
        if self.wal_path.exists():
            self.wal_path.unlink()

        elapsed = time.perf_counter() - t0
        non_empty_macros = int(np.count_nonzero(macros["count"]))
        non_empty_micros = len(active_micro_cells)
        return {
            "total_facts": fact_id,
            "num_cells": compass.num_cells,
            "non_empty_cells": non_empty_micros,
            "non_empty_macros": non_empty_macros,
            "avg_facts_per_non_empty_cell": round(fact_id / max(1, non_empty_micros), 2),
            "hdd_bin_bytes": current_offset,
            "ram_idx_bytes": int(macros.nbytes),
            "build_seconds": round(elapsed, 3),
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
                raise ValueError("Invalid cortex.idx magic header (rebuild required for v2)")
            macros_bytes = f_idx.read()

        self.compass = MathCompass(dim=dim, bits_per_axis=bits_per_axis, seed=seed)
        self._configure_hierarchy(self.compass.total_bits)
        self.macros = np.frombuffer(macros_bytes, dtype=_MACRO_ENTRY_DTYPE).copy()
        self.total_facts = int(total_facts)
        self.total_db_bytes = self.bin_path.stat().st_size
        self._bin_file = open(self.bin_path, "rb", buffering=0)
        self._load_hippocampus()

    def _index_hippo_in_ram(self, fact_id: int, sig: int, vec: np.ndarray, text: str) -> list[int]:
        assert self.compass is not None
        target_cells: list[int] = [self.compass.vector_to_cell(vec)]
        for anchor in self.compass.top_anchor_tokens(text, k=3):
            a_cell = self.compass.vector_to_cell(self.compass.encode_vector(anchor))
            if a_cell not in target_cells:
                target_cells.append(a_cell)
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

        fact_id = _HIPPO_ID_BASE + self._hippo_count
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
            target_cells: list[int] = [self.compass.vector_to_cell(unit_vec)]
            for anchor in anchors:
                a_cell = self.compass.vector_to_cell(self.compass.encode_vector(anchor))
                if a_cell not in target_cells:
                    target_cells.append(a_cell)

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
                                        break
                        p = rec_end

        # Close open read handle before atomic replace on Windows
        self.close()

        tmp_bin = self.db_dir / "cortex.bin.tmp"
        tmp_idx = self.db_dir / "cortex.idx.tmp"
        new_macros = np.zeros(self.num_macros, dtype=_MACRO_ENTRY_DTYPE)
        toc_size = (self.num_micros + 1) * 4
        new_offset = 0
        replaced_records = 0

        with (
            open(self.bin_path, "rb", buffering=4 * 1024 * 1024) as f_old,
            open(tmp_bin, "wb", buffering=4 * 1024 * 1024) as f_new,
        ):
            for macro_id in range(self.num_macros):
                old_entry = self.macros[macro_id]
                old_len = int(old_entry["length"])
                old_cnt = int(old_entry["count"])
                old_off = int(old_entry["offset"])
                new_micro_map = hippo_macro_buckets.get(macro_id)

                if old_cnt == 0 and not new_micro_map:
                    continue

                if old_cnt > 0 and not new_micro_map and not superseded_ids:
                    # Fast raw sequential copy without decoding existing facts
                    f_old.seek(old_off)
                    raw_macro = f_old.read(old_len)
                    f_new.write(raw_macro)
                    new_macros[macro_id]["offset"] = new_offset
                    new_macros[macro_id]["length"] = old_len
                    new_macros[macro_id]["count"] = old_cnt
                    new_offset += old_len
                    continue

                # Merge existing macro-cell with newly learned Hippocampus records (and purge superseded_ids)
                old_buf = b""
                old_rel = None
                if old_cnt > 0:
                    f_old.seek(old_off)
                    old_buf = f_old.read(old_len)
                    old_rel = np.frombuffer(old_buf, dtype=np.uint32, count=self.num_micros + 1)

                new_rel = np.zeros(self.num_micros + 1, dtype=np.uint32)
                cursor = toc_size
                merged_chunks: list[bytes] = []
                kept_or_added_cnt = 0

                for m_id in range(self.num_micros):
                    new_rel[m_id] = cursor
                    extra_items = new_micro_map.get(m_id) if new_micro_map else None

                    if old_rel is not None:
                        s_idx = int(old_rel[m_id])
                        e_idx = int(old_rel[m_id + 1])
                        if e_idx > s_idx:
                            if not extra_items and not superseded_ids:
                                slice_bytes = old_buf[s_idx:e_idx]
                                merged_chunks.append(slice_bytes)
                                cursor += len(slice_bytes)
                                p = s_idx
                                while p < e_idx:
                                    _fid, _sig, tlen = struct.unpack_from(_REC_HDR_FMT, old_buf, p)
                                    p += _REC_HDR_SIZE + dim + tlen
                                    kept_or_added_cnt += 1
                            else:
                                p = s_idx
                                while p < e_idx:
                                    old_fid, _old_sig, tlen = struct.unpack_from(_REC_HDR_FMT, old_buf, p)
                                    rec_end = p + _REC_HDR_SIZE + dim + tlen
                                    if old_fid in superseded_ids:
                                        replaced_records += 1
                                    else:
                                        rec_bytes = old_buf[p:rec_end]
                                        merged_chunks.append(rec_bytes)
                                        cursor += len(rec_bytes)
                                        kept_or_added_cnt += 1
                                    p = rec_end

                    if extra_items:
                        kept_or_added_cnt += len(extra_items)
                        for _sig, _vec, _anchors, _tokens, rec_bytes in extra_items:
                            merged_chunks.append(rec_bytes)
                            cursor += len(rec_bytes)

                new_rel[self.num_micros] = cursor
                f_new.write(new_rel.tobytes())
                for chunk in merged_chunks:
                    f_new.write(chunk)

                new_macros[macro_id]["offset"] = new_offset
                new_macros[macro_id]["length"] = cursor
                new_macros[macro_id]["count"] = kept_or_added_cnt
                new_offset += cursor

            f_new.flush()
            os.fsync(f_new.fileno())

        with open(tmp_idx, "wb") as f_idx:
            header = struct.pack(
                _IDX_HEADER_FMT,
                _IDX_MAGIC,
                2,
                dim,
                self.compass.bits_per_axis,
                self.compass.seed,
                next_fid,
            )
            f_idx.write(header)
            f_idx.write(new_macros.tobytes())
            f_idx.flush()

        os.replace(tmp_bin, self.bin_path)
        os.replace(tmp_idx, self.idx_path)
        if self.wal_path.exists():
            self.wal_path.unlink()

        self.macros = new_macros
        self.total_facts = next_fid
        self.total_db_bytes = new_offset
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

        # If micro-cell is crowded, pre-filter by SimHash64 Hamming distance
        if len(candidates) > 12:
            filtered = [c for c in candidates if c[1] <= 28]
            if filtered:
                candidates = filtered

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
        neighbor_radius: int = 1,
        max_probes: int = 7,
        early_stop_score: float = 0.52,
        inhibited_cells: set[int] | None = None,
        use_anchors: bool = True,
        use_morton_3d: bool = True,
    ) -> RetrievalTrace:
        """Locate and retrieve top-k atomic facts using 2-level Math Compass + HDD seek."""
        if self.compass is None or self.macros is None or self._bin_file is None:
            self.load()
        assert self.compass is not None and self.macros is not None

        t_math0 = time.perf_counter()
        q_vec = self.compass.encode_vector(query_text)
        q_sig = self.compass.simhash64(q_vec)
        q_tokens = _content_tokens(query_text)

        candidate_cells: list[int] = []
        if use_anchors:
            for anchor in self.compass.top_anchor_tokens(query_text, k=3):
                a_cell = self.compass.vector_to_cell(self.compass.encode_vector(anchor))
                if a_cell not in candidate_cells:
                    candidate_cells.append(a_cell)

        if use_morton_3d:
            semantic_cells = self.compass.neighbor_cells(q_vec, radius=neighbor_radius)
            for c in semantic_cells:
                if c not in candidate_cells:
                    candidate_cells.append(c)

        # Inhibition of Return (IOR): avoid re-visiting Morton cells already explored in this session
        if inhibited_cells:
            unvisited = [c for c in candidate_cells if c not in inhibited_cells]
            if unvisited:
                candidate_cells = unvisited

        primary_cell = candidate_cells[0] if candidate_cells else 0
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
