"""Multi-Hop Cross-Cell Test for CortexDrive.

Tests complex questions that require crossing two distant facts in the
21-bit Morton curve (Fact A -> intermediate entity -> Fact B) using `qwen3.5:4b`.
"""

from __future__ import annotations

from pathlib import Path
from rich.console import Console
from rich.table import Table

from benchmark import generate_encyclopedia
from cortex.engine import CortexEngine

console = Console()

LINKED_FACTS = [
    "The dwarf star Gliese-992 has a surface temperature of 3450 Kelvin and lies in the Lyra-Minor constellation.",
    "The Montgomery X448 specification was audited by the Boreal-9 cryptographic laboratory in Zurich in 2029.",
    "The naval architect Miron of Rhodes was born on the island of Astypalaia and also designed the Kynos Lighthouse.",
]

MULTIHOP_QUESTIONS = [
    (
        "What is the surface temperature of the star orbited by the exoplanet Kepler-992b?",
        "3450",
    ),
    (
        "Which laboratory audited the cryptographic curve used by the Helion-7 Network Protocol?",
        "Boreal-9",
    ),
    (
        "On which island was the founder of the submerged city of Thalassia-IV born?",
        "Astypalaia",
    ),
]


def main() -> None:
    db_dir = Path(__file__).resolve().parent / "data_multihop"
    engine = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")

    console.print("[yellow]1. Building a 100,000-fact encyclopedia on the HDD (with chained facts)...[/]")
    facts = generate_encyclopedia(100_000) + LINKED_FACTS
    stats = engine.build_knowledge(facts, dim=256, bits_per_axis=7)
    console.print(
        f"   Built: {stats['total_facts']:,} facts | "
        f"HDD: {stats['hdd_bin_bytes']/(1024*1024):.2f} MB | "
        f"RAM: {stats['ram_idx_bytes']/1024:.2f} KB\n"
    )
    engine.load()

    table = Table(title="Multi-Hop Test (1-Hop vs qwen3.5:4b Iterative Loop)")
    table.add_column("Complex Question", style="white", max_width=34)
    table.add_column("Direct 1-Hop (misses the link)", style="red", max_width=30)
    table.add_column("Iterative Multi-Hop (Morton cells)", style="green", max_width=44)

    one_hop_ok = 0
    multi_hop_ok = 0

    for question, expected in MULTIHOP_QUESTIONS:
        single = engine.ask(question, top_k=2)
        multi = engine.ask_iterative(question, max_hops=4, top_k_per_hop=2)

        if expected.lower() in single.answer.lower():
            one_hop_ok += 1
        if expected.lower() in multi.answer.lower():
            multi_hop_ok += 1

        hops_trace = "\n".join(
            f"Hop {h.hop}: SEEK='{h.seek_query}' -> Cell {h.retrieval.primary_cell} ({h.retrieval.bytes_read/1024:.1f} KB)"
            for h in multi.hops
        )
        multi_col = f"{multi.answer}\n[dim]{hops_trace}[/]"
        table.add_row(question, single.answer, multi_col)

    console.print(table)
    console.print(
        f"\n[bold]Multi-Hop result:[/] "
        f"[red]Direct 1-Hop: {one_hop_ok}/{len(MULTIHOP_QUESTIONS)}[/]  vs  "
        f"[green]Iterative loop: {multi_hop_ok}/{len(MULTIHOP_QUESTIONS)}[/]"
    )
    engine.close()


if __name__ == "__main__":
    main()
