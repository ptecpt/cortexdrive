"""Test for Conflict Management & Forgetting during the Sleep Cycle."""

from __future__ import annotations

from pathlib import Path
from rich.console import Console

from cortex.engine import CortexEngine

console = Console()


def main() -> None:
    db_dir = Path(__file__).resolve().parent / "data_multihop"
    engine = CortexEngine(db_dir=db_dir, model="qwen3.5:4b")
    engine.load()

    q = "What type of thruster does the Lusosat-10 satellite use?"
    engine.learn("The experimental satellite Lusosat-10 was launched in 2027 with a krypton plasma thruster.")
    engine.sleep()

    before = engine.ask(q, top_k=3)
    console.print(f"[yellow]1. Before the update:[/] {before.answer}")

    updated_fact = "The experimental satellite Lusosat-10 was upgraded in 2028 with a xenon ion thruster."
    engine.learn(updated_fact)
    sleep_stats = engine.sleep()

    console.print(
        f"[green]2. Sleep cycle (conflict management):[/] "
        f"Consolidated={sleep_stats['consolidated_facts']} | "
        f"Obsolete records replaced={sleep_stats['replaced_records']} | "
        f"Time={sleep_stats['sleep_seconds']}s"
    )
    assert sleep_stats["replaced_records"] >= 1, "Expected at least 1 obsolete record to be replaced!"

    trace = engine.storage.query("Lusosat-10 thruster", top_k=5)
    for f in trace.facts:
        assert "krypton" not in f.text.lower(), f"Obsolete fact still present: {f.text}"

    after = engine.ask(q, top_k=3)
    console.print(f"[bold green]3. After sleep (no contradictions):[/] {after.answer}")
    assert "krypton" not in after.answer.lower(), f"LLM still mentioned obsolete fact: {after.answer}"

    engine.close()


if __name__ == "__main__":
    main()
