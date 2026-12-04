"""Short check of the production path on questions already used (tune, and recorded 2Wiki extractions).

Design: docs/design/2026-12-04-limpeza-regras-design.md. Prints only; writes no results.

    python -X utf8 analysis/limpeza_smoke.py data
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import production, reasoning

PER_SET = 5

data = Path(sys.argv[1]).resolve()
e.FILES = {name: (data / path.relative_to(e.DATA), sha) for name, (path, sha) in e.FILES.items()}
e.DATA = data
llm = reasoning.LLM()
ARMS = {
    "combined_guard": reasoning.combined_guard,
    "A1": lambda q, ctx: production.answer(q, ctx, abstain=False),
    "A2": production.answer,
}

sets = {name: e.load(name) for name in e.FILES}
for name, (corpus, questions, _) in sets.items():
    archive = e.open_archive(name, corpus, e.MAX_DF[name])
    picked = e.stratified_order(questions)[: PER_SET]
    for arm, run in ARMS.items():
        rows = []
        for q in picked:
            llm.reset()
            ctx = reasoning.Context(llm, archive.search, [])
            t0 = time.perf_counter()
            got = run(q["question"], ctx)
            rows.append((e.score(got or "", q["answers"])[0], got is None, time.perf_counter() - t0,
                         llm.calls, llm.max_prompt_tokens, llm.truncated))
            time.sleep(1.0)
        em, none, seconds, calls, prompt, cut = zip(*rows)
        print(f"{name} {arm:14s} right {sum(em)}/{len(rows)}  abstained {sum(none)}  s {sum(seconds) / len(rows):.1f}  "
              f"calls {sum(calls) / len(rows):.1f}  largest prompt {max(prompt)}  cut {sum(cut)}", flush=True)
    archive.close()

# Direction gate: used 2Wiki questions where direction() saw a keyword and the recorded extraction compared dates
by_id = {q["id"]: q for q in sets["2wiki"][1]}
seen = {}
for line in (data / "results" / "validation" / "2wiki_new.jsonl").read_text(encoding="utf-8").splitlines():
    row = json.loads(line)
    question = by_id[row["id"]]["question"]
    if reasoning.direction(question, "earliest") != reasoning.direction(question, "latest"):
        continue  # no keyword: direction() leaves the model's choice
    for raw in row["raw"]:
        found = reasoning._json(raw)
        dated = [i for i in found.get("items") or [] if reasoning.parse_date(str(i.get("value", "")))]
        if found.get("operation") in ("earliest", "latest") and len(dated) >= 2:
            seen[row["id"]] = question, found["operation"]
agree, differ = 0, []
for question, operation in seen.values():
    expected = reasoning.direction(question, operation)
    got = production.wanted(question, reasoning.Context(llm, None, []), "unreadable")
    agree += got == expected
    if got != expected:
        differ.append((question, expected, got))
    time.sleep(0.2)
print(f"direction gate: {agree}/{len(seen)} = {100 * agree / len(seen):.1f}% (needs 98%)")
for question, expected, got in differ:
    print(f"  direction() {expected}, call {got}: {question}")
