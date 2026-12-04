"""Planner with and without the guard on 3-hop questions, retrieval only (no final synthesis).

Design: docs/superpowers/specs/2026-12-04-planeador-design.md

    python analysis/planner_retrieval.py C:/cortexdrive/data tune   # the 31 of the tune split
    python analysis/planner_retrieval.py C:/cortexdrive/data new    # 93 outside every split
"""

import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning
from cortex.fts import FtsArchive

LOGGED = "4a3d890a53"  # code of the logged `combined` runs
ARMS = {"current": False, "guard": True}
PAUSE_S = 1.0  # rest the GPU between questions


def hops(question: str, llm, archive: FtsArchive, guard: bool) -> dict:
    asked: list[str] = []

    def search(query: str, k: int) -> list[tuple[int, str]]:
        asked.append(query)
        return archive.search(query, k)

    ctx = reasoning.Context(llm, search, [])
    final, _, seen = reasoning._hops(question, ctx, keep=5, guard=guard)
    return {"final": final, "queries": asked, "retrieved": sorted(seen)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    data, sample = Path(sys.argv[1]), sys.argv[2]
    e.FILES["musique"] = (data / e.FILES["musique"][0].relative_to(e.DATA), e.FILES["musique"][1])
    corpus, questions, _ = e.load("musique")
    tune = e.stratified_order(questions)[slice(*e.SPLITS["tune"])]
    used = max(stop for _, stop in e.SPLITS.values())  # tune, test and fresh all lie before it
    pool = {"tune": tune, "new": e.stratified_order(questions)[used:]}[sample]
    picked = [q for q in pool if len(q["gold"]) == 3][:{"tune": 31, "new": 93}[sample]]
    print(f"{sample}: {len(picked)} questions of 3 paragraphs")
    archive = FtsArchive(":memory:")
    archive.build(corpus)

    # Guard off must be the old loop: replaying the logged model outputs gives the logged retrieval
    logged = {r["id"]: r for line in (data / "results" / "musique_tune.jsonl").read_text(encoding="utf-8").splitlines()
              if (r := json.loads(line))["config"] == "combined" and r["version"] == LOGGED}
    for q in tune:
        outputs = iter(logged[q["id"]]["raw"])
        got = hops(q["question"], lambda *a, **kw: next(outputs), archive, guard=False)
        assert got["retrieved"] == logged[q["id"]]["retrieved"], f"replay differs for {q['id']}"
    print(f"self-check: guard off replays the logged retrieval on all {len(tune)} tune questions")

    path = data / "results" / f"planner_{sample}3.jsonl"
    version = e.code_version()
    done = {}
    if path.exists():  # resume after a crash
        done = {(r["arm"], r["id"]): r for line in path.read_text(encoding="utf-8").splitlines()
                if (r := json.loads(line))["version"] == version}
    llm = reasoning.LLM()
    llm("Reply: ok", "ok")  # load the model before timing
    start = time.perf_counter()
    for n, q in enumerate(picked, 1):
        for arm, guard in ARMS.items():  # both arms question by question, so any drift hits both
            if (arm, q["id"]) in done:
                continue
            llm.reset()
            t0 = time.perf_counter()
            row = hops(q["question"], llm, archive, guard)
            row |= {"arm": arm, "id": q["id"], "version": version, "gold": q["gold"],
                    "seconds": time.perf_counter() - t0, "calls": llm.calls,
                    "max_prompt_tokens": llm.max_prompt_tokens, "truncated": llm.truncated, "raw": llm.raw}
            done[arm, q["id"]] = row
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
            time.sleep(PAUSE_S)
        print(f"  {n}/{len(picked)}")
    print(f"version {version}, {time.perf_counter() - start:.0f} s")

    full = {}
    for arm in ARMS:
        rows = [done[arm, q["id"]] for q in picked]
        full[arm] = {r["id"]: set(r["gold"]) <= set(r["retrieved"]) for r in rows}
        print(f"{arm:8s} all found {sum(full[arm].values())}/{len(rows)}  "
              f"recall {100 * statistics.mean(len(set(r['gold']) & set(r['retrieved'])) / 3 for r in rows):.1f}%  "
              f"searches {statistics.mean(len(r['queries']) for r in rows):.1f}  "
              f"paragraphs {statistics.mean(len(r['retrieved']) for r in rows):.1f}  "
              f"calls {statistics.mean(r['calls'] for r in rows):.1f}  "
              f"seconds {statistics.mean(r['seconds'] for r in rows):.1f}  "
              f"largest prompt {max(r['max_prompt_tokens'] for r in rows)}  "
              f"cut {sum(r['truncated'] for r in rows)}")
    new, old = full["guard"], full["current"]
    wins = sum(new[i] and not old[i] for i in old)
    losses = sum(old[i] and not new[i] for i in old)
    p = e.mcnemar_p(wins, losses)
    print(f"McNemar guard vs current: +{wins}/-{losses}, p={p:.3f}")
    floor = 10 if sample == "tune" else 0  # the tune run also had a minimum count
    met = sum(new.values()) >= floor and p < 0.05 and wins > losses
    rule = "guard >= 10/31 and p < 0.05" if sample == "tune" else "guard ahead and p < 0.05"
    print(f"criterion ({rule}): {'MET' if met else 'NOT MET'}")


if __name__ == "__main__":
    main()
