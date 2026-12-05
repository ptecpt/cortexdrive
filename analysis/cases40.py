"""The 40 invented PT-PT / EN cases: current engine, production path with abstention and, if asked, the router.

Design: docs/design/2026-12-04-limpeza-regras-design.md. The cases were written before the code and are not used to
tune prompts.

    python -X utf8 analysis/cases40.py [engine] [A2] [routed]    # engine and A2 by default
"""

import hashlib
import json
import re
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import production, reasoning
from cortex.engine import NOT_FOUND, NUM_CTX, CortexEngine
from cortex.text import normalize_text

CASES = Path("examples/cases40.jsonl")


def clean(text: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d)", ".", normalize_text(text).strip().strip('."'))
    return re.sub(r"^(o|a|os|as|the)\s+", "", text)


def right(answer: str, accepted: list[str]) -> bool:
    got = clean(answer)
    words = got.replace(",", " ").split()
    for want in map(clean, accepted):
        if want in ("yes", "sim", "no", "nao"):
            if words[:1] == [want]:
                return True
        elif got == want or (len(words) <= 8 and re.search(rf"(?<![\w.]){re.escape(want)}(?!\w|\.\d)", got)):
            return True
    return False


def abstained(answer: str) -> bool:
    """Scorer only: the current engine abstains in words."""
    if answer == NOT_FOUND:
        return True
    said = (reasoning._NO_FINDING.search(answer) or e.abstained(answer)
            or normalize_text(answer).startswith("nao e possivel"))  # seen in the first run
    return bool(said) and clean(answer) not in ("no", "nao")


assert right("1,5 km.", ["1.5"]) and not right("11.5", ["1.5"]) and not right("15", ["1,5"])
assert right("Não, não tem", ["não"]) and not right("sim", ["não"]) and right("O Primeiro Inverno", ["Primeiro Inverno"])

def main() -> None:
    ARMS = sys.argv[1:] or ["engine", "A2"]
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    print("cases sha256 (LF)", hashlib.sha256(CASES.read_text(encoding="utf-8").encode()).hexdigest()[:12])
    llm = reasoning.LLM()
    llm("Reply: ok", "ok")
    totals, results = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        engines = {}
        for lang in ("pt", "en"):
            engines[lang] = CortexEngine(Path(tmp) / f"{lang}.db")
            engines[lang].build_knowledge([f for c in cases if c["lang"] == lang for f in c["facts"]])
        for case in cases:
            engine = engines[case["lang"]]
            for arm in ARMS:
                if arm == "engine":
                    got = engine.ask(case["question"]).answer
                    none = abstained(got)
                elif arm == "routed":
                    res = engine.ask_routed(case["question"])
                    got = res.answer
                    none = got == NOT_FOUND
                    if res.route == "creative":
                        print(f"  creative: {case['id']} {case['question']}")
                else:
                    llm.reset()
                    ctx = reasoning.Context(partial(llm, num_ctx=NUM_CTX), engine.archive.search, [])
                    got = production.answer(case["question"], ctx)
                    none = got is None
                ok = none if case["answers"] is None else not none and right(got, case["answers"])
                totals.setdefault((arm, case["lang"], case["tag"]), []).append(ok)
                results.setdefault(arm, []).append(ok)
                if not ok:
                    print(f"  wrong {arm:6s} {case['id']} {case['question']} -> {got!r}", flush=True)
                time.sleep(1.0)
        for engine in engines.values():
            engine.close()
    for arm in ARMS:
        mine = {k: v for k, v in totals.items() if k[0] == arm}
        parts = "  ".join(f"{lang}/{tag} {sum(v)}/{len(v)}" for (_, lang, tag), v in mine.items())
        print(f"{arm}: {sum(map(sum, mine.values()))}/{len(cases)}  {parts}")
        none_right = [ok for c, ok in zip(cases, results[arm]) if c["answers"] is None]
        print(f"{arm}: abstained right {sum(none_right)}/{len(none_right)}")


if __name__ == "__main__":
    main()
