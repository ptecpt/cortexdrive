"""New tools/combined (current code) against phase-1 base/steps rows (unchanged logic), by question."""
import json
import sys

sys.path.insert(0, ".")
import eval_reasoning as e

version = "4a3d890a53"  # code at commit ea24f62
print("current version", version)
for name in ("musique", "2wiki"):
    rows = [json.loads(x) for x in e.results_path(name, "tune").read_text(encoding="utf-8").splitlines()]
    new = {c: {r["id"]: r for r in rows if r["config"] == c and r["version"] == version} for c in ("tools", "combined")}
    old = {c: {r["id"]: r for r in rows if r["config"] == c and r["version"] == "2a65927eb3"}
           for c in ("base", "steps", "tools")}
    table = {"base(old)": old["base"], "steps(old)": old["steps"], "tools(old)": old["tools"], **new}
    print(name)
    for label, v in table.items():
        n = len(v)
        recalls = [r["recall"] for r in v.values()]
        print(f"  {label:11s} n={n} EM={100 * sum(r['em'] for r in v.values()) / n:.0f} F1={100 * sum(r['f1'] for r in v.values()) / n:.1f} "
              f"recall={100 * sum(recalls) / n:.1f} abstain={sum(e.abstained(r['answer']) for r in v.values())} "
              f"s={sum(r['seconds'] for r in v.values()) / n:.1f} cut={sum(r['truncated'] for r in v.values())} "
              f"vs_base={e.versus(list(v.values()), old['base'], label != 'base(old)')} "
              f"vs_steps={e.versus(list(v.values()), old['steps'], label != 'steps(old)')}")
    print("  largest combined prompt", max(r["max_prompt_tokens"] for r in new["combined"].values()))
