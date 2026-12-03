"""Interactive CLI for CortexDrive: query the HDD encyclopedia via MathCompass + qwen3.5:4b."""

from __future__ import annotations

import argparse
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

from cortex.engine import CortexEngine

console = Console()


def main() -> None:
    parser = argparse.ArgumentParser(description="CortexDrive Interactive CLI")
    parser.add_argument("--db-dir", type=Path, default=Path(__file__).resolve().parent / "data")
    parser.add_argument("--model", type=str, default="qwen3.5:4b")
    parser.add_argument("--iterative", action="store_true", help="Enable the iterative multi-hop loop")
    args = parser.parse_args()

    engine = CortexEngine(db_dir=args.db_dir, model=args.model)
    engine.load()

    mode_label = "Iterative (Multi-Hop)" if args.iterative else "Direct (1-Hop)"
    console.print(
        Panel.fit(
            f"[bold cyan]CortexDrive[/] ready | Mode: [magenta]{mode_label}[/] | Model: [green]{args.model}[/] | "
            f"Facts on HDD: [yellow]{engine.storage.total_facts:,}[/] "
            f"({engine.storage.total_db_bytes / (1024*1024):.2f} MB)",
            title="Intelligence Separated from Knowledge",
        )
    )
    console.print(
        "Commands: [cyan]/learn <fact>[/] (writes to the Hippocampus) | "
        "[yellow]/sleep[/] (consolidates to HDD) | [magenta]/multi[/] (toggles 1-Hop/Iterative) | [red]exit[/]\n"
    )

    iterative = args.iterative
    try:
        while True:
            query = console.input("[bold cyan]Question>[/] ").strip()
            if not query or query.lower() in {"exit", "quit"}:
                break
            if query.lower() == "/multi":
                iterative = not iterative
                console.print(f"[magenta]Mode changed to: {'Iterative (Multi-Hop)' if iterative else 'Direct (1-Hop)'}[/]\n")
                continue
            if query.lower() == "/sleep":
                res = engine.sleep()
                console.print(
                    f"[bold yellow]Sleep cycle complete![/] "
                    f"Consolidated: {res['consolidated_facts']} | "
                    f"Replaced/Forgotten: {res.get('replaced_records', 0)} | "
                    f"Total on HDD: {res['total_facts']:,} ({res['hdd_bin_bytes']/(1024*1024):.2f} MB) | "
                    f"RAM: {res['ram_idx_bytes']/1024:.2f} KB | Time: {res['sleep_seconds']}s\n"
                )
                continue
            if query.lower().startswith("/learn "):
                new_fact = query[len("/learn "):].strip()
                info = engine.learn(new_fact)
                console.print(
                    f"[bold yellow]Hippocampus updated![/] ID={info['fact_id']} | "
                    f"Morton cells={info['morton_cells']} | WAL={info['wal_bytes']} bytes "
                    f"(cortex.bin untouched)\n"
                )
                continue

            if iterative:
                res = engine.ask_iterative(query)
                for h in res.hops:
                    console.print(
                        f"  [dim]Hop {h.hop}: SEEK='{h.seek_query}' -> "
                        f"Morton cell {h.retrieval.primary_cell} "
                        f"({h.retrieval.hdd_seeks} seek(s), {h.retrieval.bytes_read/1024:.1f} KB)[/]"
                    )
                console.print(f"\n[bold green]Answer:[/] {res.answer}")
                console.print(
                    f"[dim]Hops: {len(res.hops)} | Total HDD seeks: {res.total_seeks} | "
                    f"Read: {res.total_bytes_read/1024:.2f} KB | "
                    f"Math+HDD: {res.total_math_io_ms:.2f}ms | LLM: {res.total_llm_ms:.0f}ms[/]\n"
                )
            else:
                res = engine.ask(query)
                t = res.trace
                console.print(f"\n[bold green]Answer:[/] {res.answer}")
                console.print(
                    f"[dim]Morton cell: {t.primary_cell} | HDD seeks: {t.hdd_seeks} | "
                    f"Read: {t.bytes_read/1024:.2f} KB ({t.scan_reduction:,.0f}x less) | "
                    f"Math: {t.math_time_ms:.2f}ms | HDD IO: {t.hdd_io_time_ms:.2f}ms | "
                    f"LLM: {res.llm.llm_time_ms:.0f}ms[/]\n"
                )
    finally:
        engine.close()


if __name__ == "__main__":
    main()
