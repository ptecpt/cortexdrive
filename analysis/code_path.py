"""Where tools/combined/steps lose, from stored raw outputs of the held-out run. Read only."""
import json
import sys
from collections import Counter, defaultdict

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning as r

for name in ("musique", "2wiki"):
    rows = [json.loads(x) for x in e.results_path(name, "test").read_text(encoding="utf-8").splitlines()]
    by = defaultdict(dict)
    for row in rows:
        by[row["config"]][row["id"]] = row
    qs = {q["id"]: q for q in e.load(name)[1]}
    print("\n=====", name)
    for cfg in ("tools", "combined"):
        stats = Counter()
        em = Counter()
        for i, row in by[cfg].items():
            raw = next((x for x in row["raw"] if '"operation"' in x), None)
            if raw is None:
                key = "unparsed"
            else:
                data = r._json(raw)
                items = [x for x in data.get("items") or [] if isinstance(x, dict) and "label" in x]
                op = r.direction(qs[i]["question"], data.get("operation", "none"))
                key = "code" if r.exact(op, items) else "model"
            stats[key, row["type"][:6]] += 1
            em[key, row["type"][:6]] += row["em"]
        print(cfg, "path (code computed vs model answered):", {f"{k[0]}/{k[1]}": f"{em[k]}/{v}" for k, v in sorted(stats.items())})
    for cfg in ("base", "steps", "combined"):
        v = by[cfg].values()
        full = [x for x in v if x["recall"] == 1]
        print(f"{cfg}: all gold found {len(full)}/300, EM among them {sum(x['em'] for x in full)}; "
              f"abstain with all gold {sum(e.abstained(x['answer']) for x in full)}")
    if name == "2wiki":
        shown = 0
        for i, row in by["tools"].items():
            if row["type"] == "bridge_comparison" and by["base"][i]["em"] and not row["em"] and shown < 4:
                shown += 1
                raw = next((x for x in row["raw"] if '"operation"' in x), "")
                print("\nQ:", qs[i]["question"], "| gold", qs[i]["answers"][0], "| tools:", row["answer"], "| base:", by["base"][i]["answer"])
                print("  ", " ".join(raw.split())[:420])
