"""Point 19: abstention and exact computation over a ~9M token archive, a baseline commit against the working copy.

Design: docs/design/2026-12-05-escala-design.md. The large archive is built in a temporary folder from the paragraphs
of the local MuSiQue and 2WikiMultihopQA archives (opened read-only; see eval_reasoning.py for how to make them)
plus the invented facts of examples/scale_cases.jsonl. Only already used (tune) questions are asked of the datasets.

    python -X utf8 analysis/scale_check.py [search] [cases] [wiki] [--data DIR] [--baseline REV]    # all by default
"""

import argparse
import hashlib
import json
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

import psutil

sys.path.insert(0, ".")
sys.path.insert(0, "analysis")
import eval_reasoning as e
from cases40 import right
from cortex import production, router
from cortex.engine import NOT_FOUND, CortexEngine
from cortex.fts import FtsArchive

CASES = Path("examples/scale_cases.jsonl")
PAUSE_S, COOLDOWN_S = 1.0, 180

parser = argparse.ArgumentParser()
parser.add_argument("blocks", nargs="*", default=["search", "cases", "wiki"])
parser.add_argument("--data", type=Path, default=e.DATA)
parser.add_argument("--baseline", default="c1908e6", help="commit whose production.py is the 'before' arm")
args = parser.parse_args()


def paragraphs(name: str) -> list[str]:
    con = sqlite3.connect(f"{(args.data / 'fts' / f'{name}.db').resolve().as_uri()}?mode=ro", uri=True)
    try:
        return [row[0] for row in con.execute("SELECT text FROM facts_fts ORDER BY rowid")]
    finally:
        con.close()


def load_arms() -> dict:
    """name -> production module, each one recording whether its last compute() gave a result."""
    before = types.ModuleType("production_before")
    source = subprocess.run(["git", "show", f"{args.baseline}:cortex/production.py"], capture_output=True,
                            check=True).stdout.decode("utf-8")
    exec(compile(source, "production_before", "exec"), before.__dict__)
    arms = {"before": before, "after": production}
    for module in arms.values():
        def recorded(operation, items, module=module, real=module.compute):
            module.computed = real(operation, items)
            return module.computed

        module.compute = recorded
    return arms


def ask(engine: CortexEngine, module, question: str):
    router.production, module.computed = module, None
    res = engine.ask_routed(question)
    time.sleep(PAUSE_S)
    return res, module.computed is not None and res.answer == module.computed


def in_turn(arms: dict, i: int) -> list:
    """The arm that runs second reuses the model's prompt cache, so they take turns going first."""
    return list(arms.items())[:: -1 if i % 2 else 1]


def summary(label: str, rows: list[dict]) -> None:
    for arm in ("before", "after"):
        mine = [r for r in rows if r["arm"] == arm]
        by_tag = "  ".join(
            f"{tag} {sum(r['ok'] for r in mine if r['tag'] == tag)}/{sum(r['tag'] == tag for r in mine)}"
            f" (computed {sum(r['computed'] for r in mine if r['tag'] == tag)})"
            for tag in dict.fromkeys(r["tag"] for r in mine))
        print(f"{label} {arm}: {by_tag} | calls {sum(r['calls'] for r in mine)} | "
              f"median {statistics.median(r['seconds'] for r in mine):.1f} s")


cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
print("cases sha256 (LF)", hashlib.sha256(CASES.read_text(encoding="utf-8").encode()).hexdigest()[:12])
wiki, musique = paragraphs("2wiki"), paragraphs("musique")
facts = [f for c in cases for f in c["facts"]]
small, chars = [], 0
for text in wiki:
    if chars >= 4_000_000:  # about 1M tokens
        break
    small.append(text)
    chars += len(text)

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "large.db"
    engine = CortexEngine(path)
    engine.build_knowledge(wiki + musique + facts)

    if "search" in args.blocks:
        for label, corpus in (("1M", small + facts), ("9M", None)):
            archive = engine.archive if corpus is None else FtsArchive(Path(tmp) / "small.db")
            if corpus is not None:
                archive.build(corpus)
            size = (path if corpus is None else Path(tmp) / "small.db").stat().st_size / 1e6
            ms = []
            for case in cases * 4:
                t0 = time.perf_counter()
                archive.search(case["question"])
                ms.append((time.perf_counter() - t0) * 1000)
            ms.sort()
            found = [f in [t for _, t in archive.search(c["question"])] for c in cases for f in c["facts"]]
            print(f"search {label}: {archive.count():,} paragraphs, {size:.0f} MB, median {statistics.median(ms):.2f} ms, "
                  f"p95 {ms[int(0.95 * len(ms))]:.2f} ms, case facts in the top 5: {sum(found)}/{len(found)}")
            if corpus is not None:
                archive.close()
        # shortcut: the whole script's working set, corpus lists included; measure a bare process if it ever matters
        print(f"process working set {psutil.Process().memory_info().rss / 1e6:.0f} MB")

    if "cases" in args.blocks or "wiki" in args.blocks:
        arms = load_arms()
        engine.llm("Reply: ok", "ok", num_ctx=engine.num_ctx)

    if "cases" in args.blocks:
        rows = []
        for i, case in enumerate(cases):
            for arm, module in in_turn(arms, i):
                res, computed = ask(engine, module, case["question"])
                none = res.answer == NOT_FOUND
                ok = none if case["answers"] is None else not none and right(res.answer, case["answers"])
                rows.append({"arm": arm, "tag": case["tag"], "ok": ok, "computed": computed,
                             "calls": res.llm_calls, "seconds": res.seconds})
                print(f"  {case['id']} {arm:6s} {'ok   ' if ok else 'WRONG'} {'[calc] ' if computed else ''}"
                      f"{res.answer[:60]!r} {res.route} {res.llm_calls} calls", flush=True)
        summary("cases", rows)

    if "wiki" in args.blocks:
        if "cases" in args.blocks:
            time.sleep(COOLDOWN_S)
        e.FILES["2wiki"] = (args.data / "2wiki" / "dev.parquet", e.FILES["2wiki"][1])
        _, questions, _ = e.load("2wiki")
        start, stop = e.SPLITS["tune"]
        picked = [q for q in e.stratified_order(questions)[start:stop]
                  if q["type"] in ("comparison", "bridge_comparison")][:12]
        rows = []
        for i, q in enumerate(picked):
            for arm, module in in_turn(arms, i):
                res, computed = ask(engine, module, q["question"])
                ok = bool(e.score(res.answer, q["answers"])[0])
                rows.append({"arm": arm, "tag": "comparison", "ok": ok, "computed": computed,
                             "calls": res.llm_calls, "seconds": res.seconds})
                print(f"  {arm:6s} {'ok   ' if ok else 'WRONG'} {'[calc] ' if computed else ''}{res.answer[:50]!r} "
                      f"gold {q['answers'][0][:30]!r}", flush=True)
        summary("wiki", rows)
    engine.close()
