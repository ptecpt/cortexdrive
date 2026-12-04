"""Old against new `tools` fallback, paired, on one split (default: fresh).

Both versions make the same first call (the extraction), so the old answer is rebuilt from the stored raw reply.
Expected before running: bridge comparisons return to `base` level, not above it; no gain on MuSiQue; some loss on
2Wiki compositional.

    python -X utf8 -P analysis/tools_fix.py [fresh|test]

With `test`, the stored answers are the old ones, so the rebuild is checked against them.
"""
import json
import sys
from collections import defaultdict

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning as r

split = sys.argv[1] if len(sys.argv) > 1 else "fresh"
version = "4a3d890a53" if split == "test" else "e9456cf13d"  # code at commit 241a8ed


def old_answer(question: str, raw: str) -> tuple[str, bool]:
    """(answer the old `tools` would give, whether the code computed it)."""
    data = r._json(raw)
    items = [i for i in data.get("items") or [] if isinstance(i, dict) and "label" in i]
    computed = r.exact(r.direction(question, data.get("operation", "none")), items)
    last = str(items[-1].get("value", "")) if items else ""
    return r.clean_answer(computed or str(data.get("answer", "")) or last or "unknown"), computed is not None


def pct(values: list[int]) -> str:
    return f"{100 * sum(values) / len(values):.1f}" if values else "-"


for name in ("musique", "2wiki"):
    by = defaultdict(dict)
    for line in e.results_path(name, split).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["version"] == version:
            by[row["config"]][row["id"]] = row
    qs = {q["id"]: q for q in e.load(name)[1]}
    tools, base = by["tools"], by["base"]
    old, computed, same = {}, set(), 0
    for i, row in tools.items():
        answer, by_code = old_answer(qs[i]["question"], row["raw"][0])
        old[i] = {"id": i, "em": 0 if row["truncated"] else e.score(answer, qs[i]["answers"])[0]}
        same += answer == row["answer"]
        if by_code:
            computed.add(i)
    print(f"\n{name}/{split}: n={len(tools)} version={version}")
    if split == "test":
        print(f"  rebuild check: {same}/{len(tools)} rebuilt answers equal the stored ones")
        continue
    groups = {"total": list(tools)}
    if name == "2wiki":
        for t in sorted({row["type"] for row in tools.values()}):
            groups[t] = [i for i, row in tools.items() if row["type"] == t]
    for label, ids in groups.items():
        new_em, old_em, base_em = ([d[i]["em"] for i in ids] for d in (tools, old, base))
        print(f"  {label:18s} n={len(ids):3d} base={pct(base_em)} old={pct(old_em)} new={pct(new_em)} "
              f"new vs old {e.versus([tools[i] for i in ids], old, True)} "
              f"new vs base {e.versus([tools[i] for i in ids], base, True)}")
    ids = [i for i in tools if i in computed]
    print(f"  code computed: n={len(ids)} tools={sum(tools[i]['em'] for i in ids)} base={sum(base[i]['em'] for i in ids)} "
          f"{e.versus([tools[i] for i in ids], base, True)}")
