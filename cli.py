"""Interactive CLI for CortexDrive: ask questions over a local SQLite FTS5 knowledge base."""

from __future__ import annotations

import argparse
from pathlib import Path

from rich.console import Console
from rich.markup import escape

from cortex import ingest
from cortex.engine import CortexEngine
from cortex.reasoning import MODEL

console = Console()


def warn_long(texts: list[str]) -> None:
    """Facts are stored whole, and a prompt that does not fit the context gets no answer."""
    long = sum(ingest.estimate(t.strip()) > ingest.CHUNK_TOKENS for t in texts)
    if long:
        console.print(f"[yellow]{long} fact(s) longer than about {ingest.CHUNK_TOKENS} tokens: when several are read "
                      "for one question, they may not fit the model and nothing is answered. Split them, or use "
                      "--index.[/]")


def load_file(engine: CortexEngine, path: Path, replace: bool) -> int:
    """Fill the archive with one fact per line. Never overwrites facts without `replace`."""
    if engine.count() and not replace:
        raise SystemExit(f"The database already holds {engine.count():,} facts. Add --replace to overwrite them.")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    kept = engine.build_knowledge(lines)
    warn_long(lines)
    return kept


def index_folder(engine: CortexEngine, folder: Path) -> None:
    try:
        report = engine.index(folder)
    except ValueError as error:
        raise SystemExit(str(error))
    console.print(f"Indexed: {len(report.added)} new, {len(report.updated)} changed, {len(report.removed)} removed, "
                  f"{report.unchanged} unchanged, {len(report.skipped)} skipped.")
    for name, why in report.skipped:
        console.print(f"[yellow]  skipped {escape(name)}: {escape(why)}[/]")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(__file__).resolve().parent / "data" / "cortex.db")
    parser.add_argument("--load", type=Path, help="text file with one fact per line")
    parser.add_argument("--replace", action="store_true", help="let --load overwrite a database that has facts")
    parser.add_argument("--index", type=Path, help="folder of .md, .txt, .docx and .pdf files to keep up to date")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--router", action=argparse.BooleanOptionalAction, default=True,
                        help="the model picks a creative, fast or multi-step path (default); "
                             "--no-router always answers from the documents")
    args = parser.parse_args()

    engine = CortexEngine(args.db, model=args.model)
    try:
        if args.load:
            console.print(f"Loaded {load_file(engine, args.load, args.replace):,} facts.")
        if args.index:
            index_folder(engine, args.index)
        console.print(f"[bold cyan]CortexDrive[/] | {engine.count():,} facts | model {escape(args.model)}")
        console.print("Commands: /learn <fact> | exit\n")
        while True:
            line = console.input("[bold cyan]Question>[/] ").strip()
            if not line or line.lower() in {"exit", "quit"}:
                break
            if line.lower().split()[0] == "/learn":
                fact = line[len("/learn"):].strip()
                if fact:
                    console.print(f"Stored with ID {engine.learn(fact)}.\n")
                    warn_long([fact])
                else:
                    console.print("Usage: /learn <fact>\n")
                continue
            streamed = False

            def show(text: str) -> None:
                nonlocal streamed
                if not streamed:
                    console.print("\n[bold green]Answer:[/] ", end="")
                    streamed = True
                console.out(text, end="", highlight=False)  # not parsed as markup, even split across pieces

            res = engine.ask_routed(line, show) if args.router else engine.ask(line)
            # Facts and answers are data: escape them so brackets are not read as markup
            if streamed:
                console.print()
            else:
                console.print(f"\n[bold green]Answer:[/] {escape(res.answer)}")
            if res.unread:
                console.print("[yellow]No excerpts read: this answer does not come from your documents.[/]")
            if res.sources:
                console.print("[dim]Excerpts read (not proof of the answer):[/]")
            for citation, excerpt in res.excerpts():
                label = f"[{citation}] " if citation else ""
                console.print(f"[dim]  - {escape(label + ' '.join(excerpt.split())[:160])}[/]")
            path = f"{res.route} path | " if res.route else ""
            console.print(f"[dim]{path}{len(res.sources)} source(s) | {res.llm_calls} model calls | {res.seconds:.1f} s[/]\n")
    except (EOFError, KeyboardInterrupt):
        console.print()
    finally:
        engine.close()


if __name__ == "__main__":
    main()
