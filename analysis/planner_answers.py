"""`combined` against `combined_guard` with the final answer, tune split, both datasets, paired by question.

Design: docs/superpowers/specs/2026-12-04-planeador-design.md

    python analysis/planner_answers.py C:/cortexdrive/data
"""

import statistics
import sys
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e

ARMS = ["combined", "combined_guard"]
MAX_PROMPT = 4500  # safety bar: the engine's context is 6,144 tokens


def report(name: str) -> bool:
    rows = e.read_results(name, "tune")
    old, new = ({qid: r for (c, qid), r in rows.items() if c == arm} for arm in ARMS)
    assert len(old) == len(new) == 100 and old.keys() == new.keys(), (len(old), len(new))
    gold = {q["id"]: len(q["gold"]) for q in e.load(name)[1] if q["id"] in old}
    print(f"\n{name}")
    for arm, v in zip(ARMS, (old, new)):
        r = list(v.values())
        by_hops = "  ".join(
            f"{g} paragraphs {sum(x['recall'] == 1 for x in r if gold[x['id']] == g)}/{sum(n == g for n in gold.values())}"
            f" (EM {sum(x['em'] for x in r if gold[x['id']] == g)})"
            for g in sorted(set(gold.values())))
        print(f"  {arm:15s} EM {sum(x['em'] for x in r)}  F1 {100 * statistics.mean(x['f1'] for x in r):.1f}  "
              f"recall {100 * statistics.mean(x['recall'] for x in r):.1f}%  calls {statistics.mean(x['calls'] for x in r):.1f}  "
              f"median s {statistics.median(x['seconds'] for x in r):.1f}  "
              f"largest prompt {max(x['max_prompt_tokens'] for x in r)}  cut {sum(x['truncated'] for x in r)}")
        print(f"    all found: {by_hops}")

    def paired(label: str, ok, ids) -> None:
        wins = sum(ok(new[i]) and not ok(old[i]) for i in ids)
        losses = sum(ok(old[i]) and not ok(new[i]) for i in ids)
        print(f"  {label}: +{wins}/-{losses}, p={e.mcnemar_p(wins, losses):.3f}")

    two = [i for i in old if gold[i] == 2]
    paired("EM", lambda r: r["em"] == 1, old)
    paired("all found", lambda r: r["recall"] == 1, old)
    paired("all found, 2 paragraphs", lambda r: r["recall"] == 1, two)
    bars = {
        "EM not below combined": sum(r["em"] for r in new.values()) >= sum(r["em"] for r in old.values()),
        "2-paragraph all-found count not below combined":
            sum(new[i]["recall"] == 1 for i in two) >= sum(old[i]["recall"] == 1 for i in two),
        "no cut answer": not any(r["truncated"] for r in new.values()),
        f"largest prompt <= {MAX_PROMPT}": max(r["max_prompt_tokens"] for r in new.values()) <= MAX_PROMPT,
    }
    for bar, met in bars.items():
        print(f"  bar: {bar}: {'MET' if met else 'NOT MET'}")
    return all(bars.values())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    data = Path(sys.argv[1])
    e.FILES = {name: (data / path.relative_to(e.DATA), sha) for name, (path, sha) in e.FILES.items()}
    e.DATA, e.RESULTS = data, data / "results" / "guard"  # its own folder: the earlier result files stay untouched
    print(f"version {e.code_version()}")
    for name in ("2wiki", "musique"):  # 2Wiki first: it is where a regression would matter most
        e.run(name, "tune", ARMS, None)
    met = [report(name) for name in ("2wiki", "musique")]
    print(f"\nall safety bars: {'MET' if all(met) else 'NOT MET'}")


if __name__ == "__main__":
    main()
