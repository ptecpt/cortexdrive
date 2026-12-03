"""Scale Plan 11 Part B measurements (Windows): python eval_scale.py --facts 1000000 --work-dir <dir>

Reports build time and peak RAM, recall / latency / bytes read against SQLite FTS5,
reads that bypass the Windows file cache, and the cost of one sleep cycle.
The build runs in a child process fed from disk, so its peak RAM is its own.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import mmap
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np

from cortex.storage import CortexStorage
from eval_part_a import build_independent_dataset, eval_fts5


class UncachedFile:
    """seek()/read() with FILE_FLAG_NO_BUFFERING, so every read reaches the device."""

    _ALIGN = 4096

    def __init__(self, path: Path) -> None:
        self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32.CreateFileW.restype = wintypes.HANDLE
        self._handle = wintypes.HANDLE(
            self._k32.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x20000000, None)
        )
        if self._handle.value == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self._pos = 0

    def seek(self, pos: int) -> None:
        self._pos = pos

    def read(self, size: int) -> bytes:
        start = self._pos - self._pos % self._ALIGN
        span = -(-(self._pos + size - start) // self._ALIGN) * self._ALIGN
        buf = mmap.mmap(-1, span)  # page-aligned, as unbuffered I/O requires
        got = wintypes.DWORD()
        ref = (ctypes.c_char * span).from_buffer(buf)
        ok = self._k32.SetFilePointerEx(self._handle, ctypes.c_longlong(start), None, 0) and (
            self._k32.ReadFile(self._handle, ref, span, ctypes.byref(got), None)
        )
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        del ref
        data = buf[self._pos - start : self._pos - start + size]
        buf.close()
        self._pos += size
        return data

    def close(self) -> None:
        self._k32.CloseHandle(self._handle)


def build_child(facts_file: Path, db_dir: Path) -> None:
    import psutil

    with open(facts_file, encoding="utf-8") as f:
        stats = CortexStorage(db_dir).build(f)
    stats["peak_ram_mb"] = psutil.Process().memory_info().peak_wset / 2**20
    print(json.dumps(stats))


def run_queries(storage: CortexStorage, cases: list) -> str:
    ms, kb, r1, r3 = [], [], 0, 0
    for c in cases:
        t0 = time.perf_counter()
        trace = storage.query(c.query_text, top_k=3)
        ms.append((time.perf_counter() - t0) * 1000.0)
        kb.append(trace.bytes_read / 1024)
        r1 += bool(trace.facts and c.needle.lower() in trace.facts[0].text.lower())
        r3 += any(c.needle.lower() in f.text.lower() for f in trace.facts)
    n = len(cases)
    return (
        f"R@1 {100 * r1 / n:.1f}%  R@3 {100 * r3 / n:.1f}%  ms avg {np.mean(ms):.2f} "
        f"p95 {np.percentile(ms, 95):.2f}  KB/q avg {np.mean(kb):.1f} max {max(kb):.0f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facts", type=int, default=1_000_000)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--build-child", action="store_true")
    args = parser.parse_args()
    facts_file, db_dir = args.work_dir / "facts.txt", args.work_dir / "db"
    if args.build_child:
        build_child(facts_file, db_dir)
        return

    args.work_dir.mkdir(parents=True, exist_ok=True)
    facts, cases = build_independent_dataset(total_facts=args.facts)
    facts_file.write_text("\n".join(facts), encoding="utf-8")

    child = [sys.executable, __file__, "--work-dir", str(args.work_dir), "--build-child"]
    print("build:", subprocess.run(child, capture_output=True, text=True, check=True).stdout.strip(), flush=True)

    for max_df in (None, 1000):
        fts = eval_fts5(facts, cases, args.work_dir / "fts5.db", max_df=max_df)
        pairs = [p for v in fts["by_regime"].values() for p in v]
        print(
            f"{fts['name']}: R@1 {100 * sum(a for a, _ in pairs) / len(pairs):.1f}%  "
            f"R@3 {100 * sum(b for _, b in pairs) / len(pairs):.1f}%  ms avg {fts['avg_ms']:.2f} "
            f"p95 {fts['p95_ms']:.2f}  disk {fts['disk_mb']:.0f} MB",
            flush=True,
        )
    del facts

    storage = CortexStorage(db_dir)
    storage.load()
    print("warm:  ", run_queries(storage, cases))
    storage._bin_file.close()
    storage._bin_file = UncachedFile(storage.bin_path)
    print("uncached:", run_queries(storage, cases))
    for c in cases:  # Recall@1 failures outside the multi-fact regime, where FTS5 fails too
        top = storage.query(c.query_text, top_k=1).facts
        if c.regime != "3_multi_fact_entity" and not (top and c.needle.lower() in top[0].text.lower()):
            hot = [t for t in storage.compass.top_anchor_tokens(c.query_text, k=99) if t in storage.hot]
            print(f"miss {c.regime}: {c.query_text} | hot={hot} | got={top[0].text if top else None}")

    size = storage.total_db_bytes
    for i in range(100):
        storage.append_hippocampus(f"Probe Kestrel-{1000 + i}X was retired after {i + 3} orbits.")
    stats = storage.consolidate_sleep()
    print(
        f"sleep:  100 facts in {stats['sleep_seconds']} s, file grew "
        f"{(stats['hdd_bin_bytes'] - size) / 2**20:.1f} MB of {size / 2**20:.0f} MB"
    )
    storage.close()


if __name__ == "__main__":
    main()
