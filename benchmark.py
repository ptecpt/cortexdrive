"""Extreme HDD stress-test & accuracy benchmark for CortexDrive.

Generates N atomic facts (default: 100,000) into `data/cortex.bin`,
measures RAM footprint, HDD seek/read efficiency, mathematical recall, and compares
`qwen3.5:4b` ALONE vs `qwen3.5:4b` + CortexDrive on unseen facts.
"""

from __future__ import annotations

import argparse
import random
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from cortex.engine import CortexEngine

console = Console()

# Curated unseen/synthetic ground-truth facts + questions that qwen3.5:4b cannot memorize
TEST_CASES: list[tuple[str, str, str]] = [
    (
        "The exoplanet Kepler-992b has a mass of 4.18 Earth masses, orbits the dwarf star Gliese-992 in 19.4 days and has a neon-rich atmosphere.",
        "What is the mass of the exoplanet Kepler-992b and how many days does its orbit take?",
        "4.18",
    ),
    (
        "The experimental compound Zirconium-V94 reaches superconductivity at a critical temperature of 187 Kelvin under a pressure of 14.2 gigapascals.",
        "At what critical temperature does the compound Zirconium-V94 reach superconductivity?",
        "187",
    ),
    (
        "The Helion-7 Network Protocol uses packets with a maximum size of 4096 bytes and asymmetric encryption based on Montgomery X448 curves.",
        "What is the maximum packet size of the Helion-7 Network Protocol?",
        "4096",
    ),
    (
        "The submerged city of Thalassia-IV was founded in the year 312 BC by the naval architect Miron of Rhodes near the Carpathos trench.",
        "Who founded the submerged city of Thalassia-IV and in what year?",
        "Miron of Rhodes",
    ),
    (
        "The experimental microprocessor Lusitania-Q12 runs at 6.4 GHz with 48 photonic cores and consumes only 19 watts at full load.",
        "How many watts does the microprocessor Lusitania-Q12 consume at full load?",
        "19",
    ),
    (
        "The synthetic enzyme Catalase-Delta9 reduces the degradation time of marine polyethylene from 400 years to just 11 days at 28 degrees Celsius.",
        "To how many days does the enzyme Catalase-Delta9 reduce the degradation of marine polyethylene?",
        "11",
    ),
    (
        "The New-Dawn Treaty was signed on October 14, 2031 to regulate autonomous mining in the Shackleton crater on the Moon.",
        "On what date was the New-Dawn Treaty signed?",
        "October 14, 2031",
    ),
    (
        "The Sodium-Graphene K7 solid-state battery has an energy density of 680 Wh/kg and withstands 12500 charge cycles without degradation.",
        "What is the energy density of the Sodium-Graphene K7 battery?",
        "680",
    ),
]


def generate_encyclopedia(total_facts: int, seed: int = 42) -> list[str]:
    """Generate `total_facts` realistic background facts + ground-truth test needles."""
    rng = random.Random(seed)
    facts: list[str] = [fact for fact, _, _ in TEST_CASES]

    domains = [
        ("Planet", "orbits star", "with a period of", "days and a radius of", "km"),
        ("Compound", "has a melting point of", "degrees Celsius and a density of", "g/cm3 under", "atm"),
        ("Algorithm", "reaches a time complexity of", "operations and uses", "MB of memory on", "nodes"),
        ("Treaty", "was ratified in the year", "in city number", "involving", "delegates"),
        ("Enzyme", "catalyzes reaction", "at an optimal pH of", "and a temperature of", "Kelvin"),
        ("Battery", "delivers a nominal voltage of", "volts with a capacity of", "mAh and a lifetime of", "cycles"),
    ]
    prefixes = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Sigma", "Omega", "Nova", "Vega", "Krypton", "Orion"]
    cities = ["Lisbon", "Porto", "Coimbra", "Braga", "Vienna", "Zurich", "Kyoto", "Oslo", "Prague", "Seville"]

    remaining = max(0, total_facts - len(facts))
    for i in range(remaining):
        d_name, v1, v2, v3, unit = domains[i % len(domains)]
        p = prefixes[i % len(prefixes)]
        c = cities[(i // len(prefixes)) % len(cities)]
        num1 = rng.randint(10, 9999)
        num2 = round(rng.uniform(1.1, 850.9), 2)
        num3 = rng.randint(2, 5000)
        facts.append(
            f"The record {d_name}-{p}-{i:06d} {v1} {num1} {v2} {num2} {v3} {num3} {unit} (archive {c})."
        )

    rng.shuffle(facts)
    return facts


def run_benchmark(num_facts: int, db_dir: Path, run_llm: bool) -> None:
    console.rule(f"[bold cyan]CortexDrive Extreme HDD Benchmark ({num_facts:,} facts)")

    engine = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")

    console.print(f"[yellow]1. Generating and indexing {num_facts:,} atomic facts on the HDD ({db_dir})...[/]")
    facts = generate_encyclopedia(num_facts)
    stats = engine.build_knowledge(facts, dim=256, bits_per_axis=7)

    stats_table = Table(title="HDD vs RAM Storage Metrics (21-bit Hierarchical)")
    stats_table.add_column("Metric", style="cyan")
    stats_table.add_column("Value", style="green")
    stats_table.add_row("Total atomic facts", f"{stats['total_facts']:,}")
    stats_table.add_row("Morton micro-cells (21-bit)", f"{stats['num_cells']:,} ({stats['non_empty_cells']:,} active)")
    stats_table.add_row("RAM macro-cells (15-bit)", f"32,768 ({stats['non_empty_macros']:,} active)")
    stats_table.add_row("Average facts per active micro-cell", f"{stats['avg_facts_per_non_empty_cell']}")
    stats_table.add_row("Encyclopedia size on HDD (cortex.bin)", f"{stats['hdd_bin_bytes'] / (1024*1024):.2f} MB")
    stats_table.add_row("Index size in RAM (cortex.idx)", f"{stats['ram_idx_bytes'] / 1024:.2f} KB")
    stats_table.add_row("Build time", f"{stats['build_seconds']} s")
    console.print(stats_table)

    # Pure Mathematical Retrieval Benchmark
    console.print("\n[yellow]2. Mathematical Addressing + HDD Seek test (no LLM)...[/]")
    engine.load()

    hits_top1 = 0
    hits_top3 = 0
    total_math_ms = 0.0
    total_io_ms = 0.0
    total_bytes_read = 0
    total_seeks = 0

    for gt_fact, question, expected_substr in TEST_CASES:
        trace = engine.storage.query(question, top_k=3, max_probes=7)
        total_math_ms += trace.math_time_ms
        total_io_ms += trace.hdd_io_time_ms
        total_bytes_read += trace.bytes_read
        total_seeks += trace.hdd_seeks

        top1_ok = bool(trace.facts and expected_substr.lower() in trace.facts[0].text.lower())
        top3_ok = any(expected_substr.lower() in f.text.lower() for f in trace.facts)
        if top1_ok:
            hits_top1 += 1
        if top3_ok:
            hits_top3 += 1

    n = len(TEST_CASES)
    avg_read_kb = (total_bytes_read / n) / 1024.0
    total_mb = stats["hdd_bin_bytes"] / (1024 * 1024)
    avg_reduction = stats["hdd_bin_bytes"] / max(1, total_bytes_read / n)

    ret_table = Table(title="Mathematical Addressing Performance on HDD")
    ret_table.add_column("Metric", style="cyan")
    ret_table.add_column("Result", style="green")
    ret_table.add_row("Recall@1 (exact fact ranked first)", f"{hits_top1}/{n} ({100*hits_top1/n:.1f}%)")
    ret_table.add_row("Recall@3", f"{hits_top3}/{n} ({100*hits_top3/n:.1f}%)")
    ret_table.add_row("Average Math Compass latency", f"{total_math_ms/n:.3f} ms")
    ret_table.add_row("Average HDD seek+read latency", f"{total_io_ms/n:.3f} ms")
    ret_table.add_row("Average HDD seeks per question", f"{total_seeks/n:.2f}")
    ret_table.add_row("Bytes read from HDD per question", f"{avg_read_kb:.2f} KB (of {total_mb:.2f} MB)")
    ret_table.add_row("Read reduction (vs reading everything)", f"{avg_reduction:,.0f}x less data read")
    console.print(ret_table)

    if run_llm:
        console.print("\n[yellow]3. Real comparison: qwen3.5:4b ALONE vs qwen3.5:4b + CortexDrive (HDD)...[/]")
        cmp_table = Table(title="Intelligence vs Knowledge Separation (qwen3.5:4b)")
        cmp_table.add_column("Question", style="white", max_width=32)
        cmp_table.add_column("qwen3.5:4b ALONE", style="red", max_width=34)
        cmp_table.add_column("qwen3.5:4b + CortexDrive", style="green", max_width=38)
        cmp_table.add_column("HDD Read / Time", style="cyan")

        raw_ok = 0
        ctx_ok = 0
        for _gt_fact, question, expected in TEST_CASES:
            raw_res = engine.intelligence.answer_raw(question)
            ctx_res = engine.ask(question, top_k=3)

            if expected.lower() in raw_res.answer.lower():
                raw_ok += 1
            if expected.lower() in ctx_res.answer.lower():
                ctx_ok += 1

            io_info = (
                f"{ctx_res.trace.bytes_read/1024:.1f} KB\n"
                f"{ctx_res.trace.hdd_seeks} seek(s)\n"
                f"math+io: {ctx_res.trace.math_time_ms + ctx_res.trace.hdd_io_time_ms:.1f}ms\n"
                f"llm: {ctx_res.llm.llm_time_ms:.0f}ms"
            )
            cmp_table.add_row(question, raw_res.answer, ctx_res.answer, io_info)

        console.print(cmp_table)
        console.print(
            f"\n[bold]Final summary:[/] "
            f"[red]qwen3.5:4b alone: {raw_ok}/{n}[/]  vs  "
            f"[green]qwen3.5:4b + CortexDrive: {ctx_ok}/{n}[/]"
        )

    engine.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="CortexDrive Extreme HDD Benchmark")
    parser.add_argument("--facts", type=int, default=100_000, help="Number of facts in the HDD encyclopedia")
    parser.add_argument("--db-dir", type=Path, default=Path(__file__).resolve().parent / "data", help="Database directory on the HDD")
    parser.add_argument("--no-llm", action="store_true", help="Test only the mathematical addressing + HDD")
    args = parser.parse_args()

    run_benchmark(num_facts=args.facts, db_dir=args.db_dir, run_llm=not args.no_llm)


if __name__ == "__main__":
    main()
