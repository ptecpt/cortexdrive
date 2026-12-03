import json, sys
from collections import defaultdict
sys.path.insert(0, ".")
import eval_reasoning as e
for name in ("musique", "2wiki"):
    by = defaultdict(dict)
    for line in e.results_path(name, "test").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        by[r["config"]][r["id"]] = r
    s, c = by["steps"], by["combined"]
    same = [i for i in s if s[i]["retrieved"] == c[i]["retrieved"]]
    full = [i for i in same if s[i]["recall"] == 1]
    print(name, "identical retrieved", len(same), "/", len(s), "| all gold found", len(full),
          "steps", sum(s[i]["em"] for i in full), "combined", sum(c[i]["em"] for i in full),
          "combined vs steps", e.versus([c[i] for i in full], s, True))
    # Holm over every p-value in the report (vs base and vs steps)
    tests = []
    for cfg in by:
        if cfg != "base":
            tests.append((f"{cfg} vs base", by[cfg], by["base"]))
        if cfg not in ("steps", "base"):
            tests.append((f"{cfg} vs steps", by[cfg], by["steps"]))
    ps = []
    for label, a, b in tests:
        w = sum(a[i]["em"] > b[i]["em"] for i in a); l = sum(a[i]["em"] < b[i]["em"] for i in a)
        ps.append((e.mcnemar_p(w, l), label, w, l))
    ps.sort()
    running, m = 0.0, len(ps)
    for k, (p, label, w, l) in enumerate(ps):
        running = max(running, min(1.0, (m - k) * p))
        print(f"   {label:20s} +{w}/-{l} p={p:.2g} holm={running:.2g}")
    if name == "musique":
        q = {x["id"]: x for x in e.load(name)[1]}
        i = next(i for i in by["base"] if by["base"][i]["type"] == "3hop1" and by["base"][i]["em"] and not s[i]["em"])
        print("   example", q[i]["question"], "| gold", q[i]["answers"][0], "| steps:", s[i]["answer"][:120])
        print("   steps raw:", [" ".join(x.split())[:110] for x in s[i]["raw"]])
