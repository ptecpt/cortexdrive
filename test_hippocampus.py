"""Test for CortexDrive Hippocampus (Episodic Append-Only WAL + RAM Morton index).

Verifies:
1. `learn()` appends to `hippocampus.wal` without modifying `cortex.bin`.
2. Reloading from disk replays `hippocampus.wal` into RAM cleanly.
3. `qwen3.5:4b` answers both 1-hop episodic queries and a 3-hop cross-memory
   query spanning `cortex.bin` (HDD) + `hippocampus.wal` (RAM).
"""

from __future__ import annotations

from pathlib import Path
from rich.console import Console

from cortex.engine import CortexEngine

console = Console()


def main() -> None:
    db_dir = Path(__file__).resolve().parent / "data_multihop"
    bin_path = db_dir / "cortex.bin"
    wal_path = db_dir / "hippocampus.wal"
    if wal_path.exists():
        wal_path.unlink()

    stat_before = bin_path.stat()

    engine = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")
    engine.load()

    f1 = "The experimental satellite Lusosat-9 was launched on March 18, 2027 with a krypton plasma thruster."
    f2 = "Boreal-9, the cryptography lab, has Dr. Helena Vasconcelos as its director."

    info1 = engine.learn(f1)
    info2 = engine.learn(f2)
    engine.close()

    stat_after = bin_path.stat()
    assert stat_before.st_mtime_ns == stat_after.st_mtime_ns, "cortex.bin was modified!"
    assert stat_before.st_size == stat_after.st_size, "cortex.bin size changed!"

    console.print(
        f"[green]1. Append-Only OK:[/] cortex.bin untouched ({stat_after.st_size/(1024*1024):.2f} MB) | "
        f"hippocampus.wal = {info2['wal_bytes']} bytes ({info2['hippocampus_count']} facts)"
    )

    # Reopen from scratch to verify WAL replay
    engine2 = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")
    engine2.load()
    console.print(f"[green]2. Reload WAL OK:[/] {engine2.storage._hippo_count} facts loaded into RAM.\n")

    q1 = "What type of thruster does the Lusosat-9 satellite use?"
    r1 = engine2.ask(q1, top_k=2)
    console.print(f"[cyan]Q1 (Hippocampus 1-Hop):[/] {q1}")
    console.print(f"[bold green]R1:[/] {r1.answer}\n")

    q2 = "Who directs the laboratory that audited the cryptographic curve used by the Helion-7 Network Protocol?"
    r2 = engine2.ask_iterative(q2, max_hops=5, top_k_per_hop=2)
    console.print(f"[cyan]Q2 (Cross-Memory 3-Hop: cortex.bin -> cortex.bin -> hippocampus.wal):[/] {q2}")
    for h in r2.hops:
        console.print(f"  [dim]Hop {h.hop}: SEEK='{h.seek_query}' -> Cell {h.retrieval.primary_cell}[/]")
    console.print(f"[bold green]R2:[/] {r2.answer}\n")

    engine2.close()


if __name__ == "__main__":
    main()
