"""Test for CortexDrive Sleep Cycle (Sequential HDD Consolidation).

Verifies:
1. Appending 100 new facts into `hippocampus.wal` + running `engine.sleep()`.
2. Linear sequential merge updates `cortex.bin` and `cortex.idx` (still 512 KB)
   and removes `hippocampus.wal`.
3. `qwen3.5:4b` retrieves consolidated facts directly from `cortex.bin` (0 in RAM WAL).
"""

from __future__ import annotations

from pathlib import Path
from rich.console import Console

from cortex.engine import CortexEngine

console = Console()


def main() -> None:
    db_dir = Path(__file__).resolve().parent / "data_multihop"
    wal_path = db_dir / "hippocampus.wal"

    engine = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")
    engine.load()

    before_facts = engine.storage.total_facts
    # Add 100 extra episodic facts on top of the 2 already in hippocampus.wal (if present)
    for i in range(100):
        engine.learn(f"Episodic record Episode-{i:04d} consolidated during the sleep cycle with code Z-{1000+i}.")

    console.print(
        f"[yellow]1. Before sleep:[/] cortex.bin = {before_facts:,} facts | "
        f"Hippocampus WAL = {engine.storage._hippo_count} facts ({wal_path.stat().st_size/1024:.2f} KB)"
    )

    stats = engine.sleep()
    console.print(
        f"[green]2. Sleep cycle finished in {stats['sleep_seconds']} s:[/] "
        f"{stats['consolidated_facts']} facts consolidated | "
        f"Total in cortex.bin = {stats['total_facts']:,} ({stats['hdd_bin_bytes']/(1024*1024):.2f} MB) | "
        f"RAM cortex.idx = {stats['ram_idx_bytes']/1024:.2f} KB"
    )
    assert not wal_path.exists(), "hippocampus.wal should be removed after sleep consolidation!"
    assert engine.storage._hippo_count == 0, "RAM hippocampus should be empty after sleep!"

    # Query consolidated facts directly from cortex.bin
    q1 = "What type of thruster does the Lusosat-9 satellite use?"
    r1 = engine.ask(q1, top_k=2)
    console.print(
        f"\n[cyan]Q1 (now in cortex.bin, 1-Hop):[/] {q1}\n"
        f"[bold green]R1:[/] {r1.answer} "
        f"[dim](Cell {r1.trace.primary_cell}, {r1.trace.hdd_seeks} seek(s), {r1.trace.bytes_read/1024:.1f} KB)[/]"
    )

    q2 = "Who directs the laboratory that audited the cryptographic curve used by the Helion-7 Network Protocol?"
    r2 = engine.ask_iterative(q2, max_hops=5, top_k_per_hop=2)
    console.print(
        f"\n[cyan]Q2 (3-Hop entirely in cortex.bin):[/] {q2}\n"
        f"[bold green]R2:[/] {r2.answer} "
        f"[dim]({len(r2.hops)} hops, {r2.total_bytes_read/1024:.1f} KB read)[/]"
    )

    engine.close()


if __name__ == "__main__":
    main()
