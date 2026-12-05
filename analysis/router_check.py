"""Router checks for point 17 (docs/design/2026-12-04-router-design.md). Prints only; writes no results.

    python -X utf8 analysis/router_check.py dev data      # tuning set + used multi-step questions (criterion 9)
    python -X utf8 analysis/router_check.py cases         # the 47 cases: only with the prompt frozen (2 to 6)
    python -X utf8 analysis/router_check.py creative      # criterion 7
"""

import json
import statistics
import sys
import time
from collections import Counter
from functools import partial
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning, router
from cortex.engine import NUM_CTX

# The tuning set: (route, yes/no, request). Separate from examples/router_cases.jsonl.
DEV = [
    ("creative", False, "escreve um soneto sobre a chuva"), ("creative", False, "tell me a joke"),
    ("creative", False, "traduz 'bom dia' para espanhol"), ("creative", False, "boa noite!"),
    ("creative", False, "write a limerick abot a cat"),
    ("fact", False, "Quem pintou o quadro As Três Barcas?"), ("fact", False, "when was the Orrin Library built?"),
    ("fact", False, "qual é a altura do monte Azibo?"), ("fact", False, "Who directed the movie Paper Moon River?"),
    ("fact", True, "A biblioteca de Orrin tem parque?"), ("fact", True, "is Mount Azibo a volcano?"),
    ("fact", True, "o Rui Matos era médico?"),
    ("deep", False, "Em que país nasceu o pintor de As Três Barcas?"), ("deep", False, "Who is older, Ana Dias or Rui Matos?"),
    ("deep", False, "What is the population of the city where the Orrin Library architect died?"),
    ("deep", False, "qual das duas pontes é mais comprida, a de Aral ou a de Sines?"),
    ("deep", True, "As duas pontes foram construídas no mesmo século?"),
    ("deep", True, "Were Ana Dias and Rui Matos born in the same country?"),
    ("deep", True, "Is the Orrin Library older than the Azibo Museum?"),
    ("deep", True, "o marido da Ana Dias é do mesmo país que ela?"),
]
POEMS = ["Escreve uma quadra sobre o mar.", "faz uma quadra sobre o inverno", "Escreve uma quadra sobre Lisboa.",
         "Write a four-line poem about the sea.", "write a quatrain about winter", "Write a four-line poem about bread."]

llm = reasoning.LLM()
bound = partial(llm, num_ctx=NUM_CTX)


def classify(text: str) -> tuple[str, bool, float]:
    t0 = time.perf_counter()
    route, yes_no = router.classify(text, bound)
    return route, yes_no, time.perf_counter() - t0


def score(cases: list[tuple[str, bool, str]]) -> None:
    rows = []
    for want, yes_no, text in cases:
        got, got_yes_no, seconds = classify(text)
        rows.append((want, yes_no, got, got_yes_no, seconds))
        if (got, got_yes_no) != (want, yes_no):
            print(f"  want {want}/{yes_no} got {got}/{got_yes_no}: {text}")
        time.sleep(1.0)
    factual = [r for r in rows if r[0] != "creative"]
    deep = [r for r in rows if r[0] == "deep"]
    print(f"route {sum(r[0] == r[2] for r in rows)}/{len(rows)}  yes_no {sum(r[1] == r[3] for r in rows)}/{len(rows)}  "
          f"factual to creative {sum(r[2] == 'creative' for r in factual)}/{len(factual)}  "
          f"deep to fast {sum(r[2] == 'fact' for r in deep)}/{len(deep)}  "
          f"median {1000 * statistics.median(r[4] for r in rows):.0f} ms")


bound("Reply: ok", "ok")  # load at this context before timing
mode = sys.argv[1]
if mode == "dev":
    score(DEV)
    data = Path(sys.argv[2]).resolve()
    e.FILES = {name: (data / path.relative_to(e.DATA), sha) for name, (path, sha) in e.FILES.items()}
    for name in e.FILES:
        got = Counter()
        for q in e.stratified_order(e.load(name)[1])[:20]:
            got[classify(q["question"])[0]] += 1
            time.sleep(1.0)
        print(f"{name} used, all multi-step: {dict(got)}")
elif mode == "cases":
    lines = Path("examples/router_cases.jsonl").read_text(encoding="utf-8").splitlines()
    score([(c["route"], c["yes_no"], c["text"]) for c in map(json.loads, lines)])
elif mode == "creative":
    firsts, totals = [], []
    for poem in POEMS:
        first = []
        t0 = time.perf_counter()
        route, _, _ = classify(poem)
        text = router.creative(poem, llm.model, NUM_CTX,
                               lambda _: first or first.append(time.perf_counter() - t0))
        totals.append(time.perf_counter() - t0)
        firsts.append(first[0])
        print(f"{route:8s} first {firsts[-1]:.2f} s  total {totals[-1]:.2f} s  {poem}\n    {text!r}")
        time.sleep(1.0)
    print(f"median first text {statistics.median(firsts):.2f} s  median total {statistics.median(totals):.2f} s")
else:
    sys.exit(__doc__)
