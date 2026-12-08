"""Pilot on your own documents: ask your questions in both modes and make a sheet to check by hand.

    python -X utf8 analysis/pilot.py run DOCS_FOLDER QUESTIONS.csv     # writes results-<time>.csv beside the questions
    python -X utf8 analysis/pilot.py summary RESULTS.csv               # after filling the "veredito" column

QUESTIONS.csv (Excel, separated by ";"): tipo;pergunta;resposta   with tipo = direta, multi or ausente.
veredito: certa, errada or perigosa (wrong, sounds sure and matters). For "ausente", refusing is "certa".
"""

import argparse
import csv
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cortex.engine import NOT_FOUND, CortexEngine
from cortex.reasoning import MODEL

TYPES = ("direta", "multi", "ausente")
VERDICTS = ("certa", "errada", "perigosa")
MODES = {"normal": "ask", "router": "ask_routed"}
FIELDS = ["n", "modo", "tipo", "pergunta", "resposta_esperada", "resposta", "veredito", "segundos", "via", "fontes",
          "excerto"]


def read_csv(path: Path) -> list[dict]:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")  # Excel's plain "CSV" on a Portuguese Windows
    return list(csv.DictReader(text.splitlines(keepends=True), delimiter=";"))


def cell(text: str) -> str:
    """Document text must not run as a formula when the sheet is opened."""
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def preset(kind: str, answer: str) -> str:
    """Only a refusal can be judged without a person."""
    if answer != NOT_FOUND:
        return ""
    return "certa" if kind == "ausente" else "errada"


def summarise(rows: list[dict]) -> str:
    out = []
    for mode in MODES:
        mine = [r for r in rows if r["modo"] == mode]
        if not mine:
            continue
        verdict = [(r["tipo"], r["veredito"].strip().lower()) for r in mine]
        unchecked = sum(v not in VERDICTS for _, v in verdict)
        parts = [f"{kind} {sum(t == kind and v == 'certa' for t, v in verdict)}/{sum(t == kind for t, _ in verdict)}"
                 for kind in TYPES]
        dangerous = sum(v == "perigosa" for _, v in verdict)
        seconds = sorted(float(r["segundos"].replace(",", ".")) for r in mine)
        rate = {k: [v == "certa" for t, v in verdict if t == k] for k in ("direta", "ausente")}
        if unchecked:
            result = f"por conferir: {unchecked}"
        elif not all(rate.values()):
            result = "faltam perguntas diretas ou ausentes"
        else:
            passed = all(sum(v) >= 0.9 * len(v) for v in rate.values()) and not dangerous
            result = "PASSA" if passed else "NÃO PASSA"
        out.append(f"{mode:7s} certas: {', '.join(parts)} | perigosas {dangerous} | mediana "
                   f"{seconds[len(seconds) // 2]:.1f} s | {result}")
    return "\n".join(out)


def run(docs: Path, questions: Path, model: str) -> None:
    rows = read_csv(questions)
    if not rows or not {"tipo", "pergunta", "resposta"} <= set(rows[0]):
        sys.exit(f'{questions}: the first line must be "tipo;pergunta;resposta"')
    bad = [n for n, r in enumerate(rows, 2) if r["tipo"].strip().lower() not in TYPES or not r["pergunta"].strip()]
    if bad:
        sys.exit(f"{questions}: lines {bad} need a question and a tipo of {', '.join(TYPES)}")
    folder = questions.resolve().parent
    out = folder / f"results-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    engine = CortexEngine(folder / "pilot.db", model=model)
    try:
        report = engine.index(docs)
        print(f"{engine.count()} chunks | skipped {len(report.skipped)}: {report.skipped}")
        done = []
        with out.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, FIELDS, delimiter=";")
            writer.writeheader()
            for mode, method in MODES.items():
                for n, r in enumerate(rows, 1):
                    kind = r["tipo"].strip().lower()
                    res = getattr(engine, method)(r["pergunta"].strip())
                    excerpts = res.excerpts()
                    row = {"n": n, "modo": mode, "tipo": kind, "pergunta": cell(r["pergunta"]),
                           "resposta_esperada": cell(r["resposta"] or ""), "resposta": cell(res.answer),
                           "veredito": preset(kind, res.answer), "segundos": f"{res.seconds:.1f}", "via": res.route,
                           "fontes": cell(" | ".join(dict.fromkeys(c for c, _ in excerpts if c))),
                           "excerto": cell(" ".join(excerpts[0][1].split())[:300] if excerpts else "")}
                    writer.writerow(row)
                    fh.flush()
                    done.append(row)
                    print(f"{mode} {n}/{len(rows)} {res.seconds:.1f}s {res.answer[:70]}", flush=True)
    finally:
        engine.close()
    print(f"\nWritten: {out}\n{summarise(done)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run")
    p.add_argument("docs", type=Path)
    p.add_argument("questions", type=Path)
    p.add_argument("--model", default=MODEL)
    sub.add_parser("summary").add_argument("results", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        run(args.docs, args.questions, args.model)
    else:
        print(summarise(read_csv(args.results)))


if __name__ == "__main__":
    main()
