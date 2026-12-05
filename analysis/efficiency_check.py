"""Light check for the creative path (point 18): speed numbers and unlabelled outputs to be judged.

    python analysis/efficiency_check.py run OUT.json [--model M]
    python analysis/efficiency_check.py blind DIR A.json B.json ...

`run` sends examples/creative_cases.jsonl with two seeds through router.creative. `blind` mixes several runs under
random codes: DIR/blind.md is what gets judged, DIR/key.json is opened afterwards.
"""

import argparse
import json
import random
import secrets
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ollama

from cortex import reasoning, router
from cortex.engine import NUM_CTX

CASES = Path(__file__).resolve().parents[1] / "examples" / "creative_cases.jsonl"


def run(out: str, model: str) -> None:
    cases = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    last = {}

    def chat(**kw):
        kw["options"]["seed"] = last["seed"]
        for part in ollama.chat(**kw):
            last["part"] = part
            yield part

    ollama.chat(model=model, think=False, messages=[{"role": "user", "content": "ok"}],
                options={"num_ctx": NUM_CTX, "num_predict": 1})  # load before timing
    rows = []
    for case in cases:
        for seed in (1, 2):
            last["seed"], first = seed, []
            t0 = time.perf_counter()
            text = router.creative(case["text"], model, NUM_CTX,
                                   lambda _: first or first.append(time.perf_counter() - t0), chat)
            part = last["part"]
            rows.append({**case, "seed": seed, "output": text, "ttft": first[0], "total": time.perf_counter() - t0,
                         "tps": part.eval_count / (part.eval_duration / 1e9), "cut": part.done_reason == "length",
                         "load_ms": (part.load_duration or 0) / 1e6, "thinking": bool(part.message.thinking)})
            time.sleep(1.0)
    Path(out).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)} replies | median first text {statistics.median(r['ttft'] for r in rows):.2f} s | median total "
          f"{statistics.median(r['total'] for r in rows):.2f} s | median {statistics.median(r['tps'] for r in rows):.1f} "
          f"tokens/s | cut {sum(r['cut'] for r in rows)} | max load {max(r['load_ms'] for r in rows):.0f} ms")
    for r in rows:
        if r["quatrain"]:
            print(f"quatrain lines: {len([x for x in r['output'].splitlines() if x.strip()])}  {r['text']}")


def blind(folder: str, files: list[str]) -> None:
    rows = [{**r, "run": Path(f).stem} for f in files for r in json.loads(Path(f).read_text(encoding="utf-8"))]
    random.shuffle(rows)
    rows.sort(key=lambda r: r["lang"])
    key, text = {}, []
    for r in rows:
        code = secrets.token_hex(3)
        key[code] = {"run": r["run"], "lang": r["lang"], "words": len(r["output"].split())}
        text.append(f"### {code} [{r['lang']}] {r['text']}\n{r['output']}\n")
    Path(folder, "blind.md").write_text("\n".join(text), encoding="utf-8")
    Path(folder, "key.json").write_text(json.dumps(key), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("run")
    p.add_argument("out")
    p.add_argument("--model", default=reasoning.MODEL)
    p = sub.add_parser("blind")
    p.add_argument("folder")
    p.add_argument("files", nargs="+")
    args = parser.parse_args()
    if args.mode == "run":
        run(args.out, args.model)
    else:
        blind(args.folder, args.files)
