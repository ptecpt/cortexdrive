"""Guard and extraction fix on questions never used before, in resumable blocks of 100.

Design: docs/superpowers/specs/2026-12-04-planeador-design.md

    python analysis/planner_validation.py C:/cortexdrive/data          # run (or resume), then report
    python analysis/planner_validation.py C:/cortexdrive/data smoke DIR   # 2 tune questions per set, results in DIR
"""

import hashlib
import json
import math
import subprocess
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning

SIZES = {"musique": 600, "2wiki": 400}  # run order: the primary criterion first
ARMS = ["combined", "combined_guard"]
BLOCK = 100
OLD_COMMIT = "fe2b3c0"  # the extraction step before the fix
MARGIN = -3.0  # points
MAX_PROMPT = 4500
ordered = e.stratified_order  # the original: main() replaces the module's one to feed e.run the chosen questions


def old_reasoning() -> types.ModuleType:
    source = subprocess.run(["git", "show", f"{OLD_COMMIT}:cortex/reasoning.py"],
                            capture_output=True, encoding="utf-8", check=True).stdout
    module = sys.modules["old_reasoning"] = types.ModuleType("old_reasoning")
    exec(compile(source, "old_reasoning", "exec"), module.__dict__)
    return module


def sample(name: str, questions: list[dict], data: Path, out: Path) -> list[str]:
    """The IDs, written once: positions beyond `fresh` that no earlier result file mentions."""
    path = out / f"{name}_ids.json"
    if not path.exists():
        used = set()
        for f in (data / "results").rglob("*.jsonl"):
            if out in f.parents:
                continue
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    used.add(json.loads(line).get("id"))
                except json.JSONDecodeError:
                    pass
        ids = [q["id"] for q in ordered(questions)[e.SPLITS["fresh"][1]:] if q["id"] not in used][:SIZES[name]]
        assert len(ids) == SIZES[name]
        path.write_text(json.dumps(ids), encoding="utf-8")
    ids = json.loads(path.read_text(encoding="utf-8"))
    gold = {q["id"]: len(q["gold"]) for q in questions}
    mix = {g: sum(gold[i] == g for i in ids) for g in sorted({gold[i] for i in ids})}
    print(f"{name}: {len(ids)} questions, paragraphs per question {mix}, "
          f"ids sha256 {hashlib.sha256(path.read_bytes()).hexdigest()[:12]}")
    return ids


def old_rows(path: Path) -> dict[str, dict]:
    rows = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue  # half-written line from a crash
            if r["version"] == e.code_version():
                rows[r["id"]] = r
    return rows


def old_extraction(name: str, ids: list[str], corpus: list[str], questions: dict[str, dict]) -> None:
    """Rebuild the paragraphs `combined` retrieved (from its recorded outputs), then run only the old last step."""
    old = old_reasoning()
    rows = e.read_results(name, "new")
    path = e.RESULTS / f"{name}_old_extraction.jsonl"
    done = old_rows(path)
    archive = e.open_archive(name, corpus, e.MAX_DF[name])
    llm = reasoning.LLM()
    for n, qid in enumerate(ids):
        if qid in done:
            continue
        new, q = rows["combined", qid], questions[qid]
        queue = list(new["raw"])
        ctx = reasoning.Context(lambda s, u, **kw: queue.pop(0).strip(), archive.search, [])
        paragraphs = list(reasoning._hops(q["question"], ctx, keep=5)[2].items())
        same = {i for i, _ in paragraphs} == set(new["retrieved"])  # reported, not fatal: this runs unattended
        ctx.llm = llm
        llm.reset()
        answer = old._compute_or_answer(q["question"], ctx, paragraphs)
        row = {"id": qid, "version": e.code_version(), "answer": answer, "truncated": llm.truncated,
               "em": 0 if llm.truncated else e.score(answer, q["answers"])[0],
               "max_prompt_tokens": llm.max_prompt_tokens, "raw": llm.raw, "same_paragraphs": same}
        if n < 5:  # self-check: the current last step on the rebuilt paragraphs must give the run's answer
            llm.reset()
            row["replay_matches"] = reasoning._compute_or_answer(q["question"], ctx, paragraphs) == new["answer"]
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        time.sleep(1.0)
    archive.close()


def paired(new: list[int], old: list[int]) -> tuple[int, int, float, float]:
    """(wins, losses, difference in points, lower end of its 95% interval)."""
    n = len(new)
    wins, losses = sum(a > b for a, b in zip(new, old)), sum(a < b for a, b in zip(new, old))
    d = (wins - losses) / n
    se = math.sqrt(max(wins + losses - (wins - losses) ** 2 / n, 0)) / n
    return wins, losses, 100 * d, 100 * (d - 1.96 * se)


def report(name: str, ids: list[str], questions: dict[str, dict]) -> dict[int, bool]:
    rows = e.read_results(name, "new")
    arms = {a: [rows[a, i] for i in ids] for a in ARMS}
    old = old_rows(e.RESULTS / f"{name}_old_extraction.jsonl")
    arms = {"old extraction": [old[i] for i in ids], **arms}
    two = [k for k, i in enumerate(ids) if len(questions[i]["gold"]) == 2]
    print(f"\n{name} (n={len(ids)})")
    for arm, r in arms.items():
        line = (f"  {arm:15s} EM {sum(x['em'] for x in r)}  largest prompt {max(x['max_prompt_tokens'] for x in r)}  "
                f"cut {sum(x['truncated'] for x in r)}")
        if arm in ARMS:
            line += (f"  recall {100 * sum(x['recall'] for x in r) / len(r):.1f}%  "
                     f"calls {sum(x['calls'] for x in r) / len(r):.1f}  s {sum(x['seconds'] for x in r) / len(r):.1f}")
            for g in sorted({len(questions[i]['gold']) for i in ids}):
                sel = [x for x, i in zip(r, ids) if len(questions[i]["gold"]) == g]
                line += f"\n{'':18s}{g} paragraphs: all found {sum(x['recall'] == 1 for x in sel)}/{len(sel)}, EM {sum(x['em'] for x in sel)}"
        print(line)
        for x, i in zip(r, ids):
            if x["truncated"]:
                print(f"    cut: {i}, raw output lengths {[len(t) for t in x['raw']]}")
    checks = [x["replay_matches"] for x in old.values() if "replay_matches" in x]
    print(f"  replay self-check: {sum(checks)}/{len(checks)} answers equal the run's, "
          f"{sum(not x['same_paragraphs'] for x in old.values())} questions with different paragraphs")
    em = {a: [x["em"] for x in r] for a, r in arms.items()}
    found = {a: [arms[a][k]["recall"] == 1 for k in two] for a in ARMS}
    gw, gl, gd, glow = paired(em["combined_guard"], em["combined"])
    xw, xl, xd, xlow = paired(em["combined"], em["old extraction"])
    p = e.mcnemar_p(gw, gl)
    print(f"  guard vs combined, EM: +{gw}/-{gl}, {gd:+.1f} points (lower {glow:+.1f}), McNemar p={p:.4f}")
    print(f"  new vs old extraction, EM: +{xw}/-{xl}, {xd:+.1f} points (lower {xlow:+.1f})")
    print(f"  2 paragraphs, all found: {sum(found['combined'])} -> {sum(found['combined_guard'])} of {len(two)}")
    guarded = [x for a in ARMS for x in arms[a]]
    met = {3: xlow > MARGIN, 4: sum(found["combined_guard"]) >= sum(found["combined"]),
           5: not any(x["truncated"] for x in guarded), 6: max(x["max_prompt_tokens"] for x in guarded) <= MAX_PROMPT}
    if name == "musique":
        met[1] = gw > gl and p < 0.05
    else:
        met[2] = glow > MARGIN
    print("  criteria: " + ", ".join(f"{k} {'MET' if v else 'NOT MET'}" for k, v in sorted(met.items())))
    return met


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    data = Path(sys.argv[1]).resolve()
    smoke = sys.argv[2:3] == ["smoke"]
    e.FILES = {name: (data / path.relative_to(e.DATA), sha) for name, (path, sha) in e.FILES.items()}
    e.DATA = data
    e.RESULTS = Path(sys.argv[3]).resolve() if smoke else data / "results" / "validation"
    e.RESULTS.mkdir(parents=True, exist_ok=True)
    if smoke:
        e.COOLDOWN_S = 0
    print(f"version {e.code_version()}")
    sets = {}
    for name in SIZES:
        corpus, questions, _ = e.load(name)
        ids = [q["id"] for q in ordered(questions)[:2]] if smoke else sample(name, questions, data, e.RESULTS)
        sets[name] = corpus, {q["id"]: q for q in questions}, ids
    for name, (corpus, questions, ids) in sets.items():
        e.stratified_order = lambda _, chosen=[questions[i] for i in ids]: chosen
        for start in range(0, len(ids), BLOCK):
            e.SPLITS["new"] = (start, start + BLOCK)
            e.run(name, "new", ARMS, None)  # skips what is already done, so the same command resumes
            old_extraction(name, ids[start:start + BLOCK], corpus, questions)
            print(f"{name}: block {start // BLOCK + 1} of {math.ceil(len(ids) / BLOCK)} done")
    for name, (_, questions, ids) in sets.items():
        report(name, ids, questions)


if __name__ == "__main__":
    wins, losses, d, low = paired([1] * 10 + [0] * 90, [0] * 100)
    assert (wins, losses, round(d)) == (10, 0, 10) and 4 < low < 5, (wins, losses, d, low)
    main()
