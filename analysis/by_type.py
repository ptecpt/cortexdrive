"""Integrity, per-type breakdown and tune/test gap for the held-out run. Read only."""
import json
import statistics
import sys
from collections import Counter, defaultdict

sys.path.insert(0, ".")
import eval_reasoning as e

version = "4a3d890a53"  # code at commit ea24f62
print("version", version)
total = 0.0
for name in ("musique", "2wiki"):
    lines = e.results_path(name, "test").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(x) for x in lines]
    keys = Counter((r["config"], r["id"]) for r in rows)
    print(f"\n{name}: lines={len(rows)} duplicates={sum(v > 1 for v in keys.values())} "
          f"other_version={sum(r['version'] != version for r in rows)}")
    corpus, qs, _ = e.load(name)
    order = e.stratified_order(qs)
    tune_ids, test_ids = {q["id"] for q in order[:100]}, {q["id"] for q in order[100:400]}
    print("overlap tune/test", len(tune_ids & test_ids), "ids match", {r["id"] for r in rows} == test_ids)
    print("type counts tune", sorted(Counter(q["type"] for q in order[:100]).items()))
    print("type counts test", sorted(Counter(q["type"] for q in order[100:400]).items()))
    by = defaultdict(dict)
    for r in rows:
        by[r["config"]][r["id"]] = r
    types = sorted({r["type"] for r in rows})
    print("EM% by type (test):", types)
    for c, v in by.items():
        secs = sum(r["seconds"] for r in v.values())
        total += secs
        cells = [f"{100 * statistics.mean(r['em'] for r in v.values() if r['type'] == t):.0f}" for t in types]
        near = sum(not r["em"] and r["f1"] >= 0.5 for r in v.values())
        wrong = sum(not r["em"] for r in v.values())
        print(f"  {c:9s} {cells} model_s={secs:.0f} mean_s={secs / len(v):.2f} near={near}/{wrong} calls={statistics.mean(r['calls'] for r in v.values()):.1f}")
    old = [json.loads(x) for x in e.results_path(name, "tune").read_text(encoding="utf-8").splitlines()]
    print("phase-1 tune EM% / recall by config and type:")
    for c in ("base", "oracle", "steps"):
        v = [r for r in old if r["config"] == c and r["version"] == "2a65927eb3"]
        t = by[c].values()
        rec = lambda rs: 100 * statistics.mean(r["recall"] for r in rs)
        print(f"  {c}: tune EM={100 * statistics.mean(r['em'] for r in v):.1f} F1={100 * statistics.mean(r['f1'] for r in v):.1f} rec={rec(v):.1f} | "
              f"test EM={100 * statistics.mean(r['em'] for r in t):.1f} F1={100 * statistics.mean(r['f1'] for r in t):.1f} rec={rec(t):.1f}")
        print("     tune by type", [f"{100 * statistics.mean(r['em'] for r in v if r['type'] == k):.0f}" for k in types if any(r['type'] == k for r in v)])
    print("steps vs base_k10", e.versus(list(by["steps"].values()), by.get("base_k10", {}), "base_k10" in by))
    print("combined vs base_k10", e.versus(list(by["combined"].values()), by.get("base_k10", {}), "base_k10" in by))
    # paired reasoning-only comparison on the common fully-retrieved set
    common = e.all_found(by)
    for c in by:
        if c not in ("base", "closed"):
            sub = [by[c][i] for i in common]
            print(f"  common-set {c} vs base {e.versus(sub, by['base'], True)}")
print(f"\ntotal model seconds {total:.0f} = {total / 3600:.2f} h")
