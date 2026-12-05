"""Point 21 tunings: RAM and speed of one llama-server configuration over a fixed sequence of real calls.

Design: docs/design/2026-12-05-fecho-design.md. Starts its own `ollama serve` on another port with the given variables
in that process only, so system settings and the user's Ollama are not touched. Uses already used (tune) questions,
on temporary copies of the archives. Windows only (VRAM comes from the performance counters).

    python -X utf8 analysis/tuning_check.py run NAME OUT_DIR --data DIR [VAR=VALUE ...]
    python -X utf8 analysis/tuning_check.py report OUT_DIR BASE NAME [NAME ...]
"""

import argparse
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import psutil

sys.path.insert(0, ".")
MODEL = "qwen3.5:4b-text"
HOST = "127.0.0.1:11500"
PER_SET = 12
CREATIVE = [
    "Escreve uma quadra sobre o mar.", "Write a short story about a lighthouse keeper.",
    "Escreve um email curto a pedir o adiamento de uma reunião.", "Write a four-line poem about bread.",
    "Dá-me cinco ideias de nomes para um café.", "Explain to a child why the sky is blue, in one paragraph.",
]


def vram_mb(pid: int) -> int:
    command = (f"(Get-Counter '\\GPU Process Memory(pid_{pid}_*)\\Dedicated Usage').CounterSamples | "
               "Measure-Object CookedValue -Sum | ForEach-Object Sum")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, text=True).stdout
    return int(float(out.strip().replace(",", ".") or 0) / 2**20)


def run(name: str, out: Path, data: Path, variables: list[str], per_set: int) -> None:
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", int(HOST.split(":")[1]))) == 0:
            sys.exit(f"{HOST} is already in use")
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "OLLAMA_HOST": HOST, **dict(v.split("=", 1) for v in variables)}
    os.environ["OLLAMA_HOST"] = HOST  # before ollama is imported: its default client reads it then
    log = (out / f"{name}.log").open("wb")
    server = subprocess.Popen(["ollama", "serve"], env=env, stdout=log, stderr=log)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://{HOST}/api/version", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        measure(name, out, data, variables, server.pid, per_set)
    finally:
        family = [*psutil.Process(server.pid).children(recursive=True), psutil.Process(server.pid)]
        for process in family:
            process.kill()
        psutil.wait_procs(family, timeout=20)
        log.close()


def measure(name: str, out: Path, data: Path, variables: list[str], server_pid: int, per_set: int) -> None:
    import ollama

    import eval_reasoning as e
    from cortex import router
    from cortex.engine import NUM_CTX, CortexEngine

    real = ollama.chat
    calls: list[dict] = []
    current = {"question": ""}

    def runner() -> psutil.Process:
        return next(p for p in psutil.Process(server_pid).children(recursive=True) if p.name().startswith("llama"))

    def record(part, text: str, schema: bool) -> None:
        memory = runner().memory_info()
        calls.append({"question": current["question"], "schema": schema, "text": text,
                      "prompt_tokens": part.prompt_eval_count or 0, "read_s": (part.prompt_eval_duration or 0) / 1e9,
                      "output_tokens": part.eval_count or 0, "write_s": (part.eval_duration or 0) / 1e9,
                      "total_s": (part.total_duration or 0) / 1e9,
                      "private_mb": memory.private // 2**20, "working_mb": memory.rss // 2**20})

    def chat(**kw):
        reply = real(**kw)
        record(reply, reply.message.content or "", kw.get("format") is not None)
        return reply

    def stream(**kw):
        kw["options"]["seed"] = 1
        pieces, part = [], None
        for part in real(**kw):
            pieces.append(part.message.content or "")
            yield part
        record(part, "".join(pieces), False)

    ollama.chat = chat
    real(model=MODEL, think=False, messages=[{"role": "user", "content": "ok"}],
         options={"num_ctx": NUM_CTX, "num_predict": 1})  # load before timing
    questions = []
    sets = {}
    for dataset in e.FILES:
        e.FILES[dataset] = (data / e.FILES[dataset][0].relative_to(e.DATA), e.FILES[dataset][1])
        sets[dataset] = e.stratified_order(e.load(dataset)[1])[:per_set]
    with tempfile.TemporaryDirectory() as tmp:
        engines = {}
        for dataset in sets:
            shutil.copy(data / "fts" / f"{dataset}.db", Path(tmp) / f"{dataset}.db")
            engines[dataset] = CortexEngine(Path(tmp) / f"{dataset}.db", model=MODEL)
        for i in range(per_set):
            for dataset, picked in sets.items():
                q = picked[i]
                current["question"] = q["id"]
                engine = engines[dataset]
                t0 = time.perf_counter()
                res = (engine.ask_routed if i % 2 else engine.ask)(q["question"])
                questions.append({"id": q["id"], "answer": res.answer, "route": res.route,
                                  "seconds": time.perf_counter() - t0, "ok": e.score(res.answer, q["answers"])[0]})
                time.sleep(1.0)
        for engine in engines.values():
            engine.close()
    for text in CREATIVE:
        current["question"] = "creative"
        t0 = time.perf_counter()
        answer = router.creative(text, MODEL, NUM_CTX, chat=stream)
        questions.append({"id": "creative", "answer": answer, "route": "creative", "seconds": time.perf_counter() - t0,
                          "ok": None})
        time.sleep(1.0)
    result = {"variables": variables, "vram_mb": vram_mb(runner().pid), "questions": questions, "calls": calls}
    (out / f"{name}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(f"{name}: {len(calls)} calls, private {calls[-1]['private_mb']} MB, VRAM {result['vram_mb']} MB", flush=True)


def report(out: Path, names: list[str]) -> None:
    runs = {n: json.loads((out / f"{n}.json").read_text(encoding="utf-8")) for n in names}
    base = runs[names[0]]
    for name, r in runs.items():
        calls, questions = r["calls"], r["questions"]
        private = [c["private_mb"] for c in calls]
        factual = [q for q in questions if q["route"] != "creative"]
        creative = [q for q in questions if q["route"] == "creative"]
        print(f"\n{name} {r['variables']}\n  calls {len(calls)} ({sum(c['schema'] for c in calls)} with schema)  "
              f"private MB: first {private[0]}, call 50 {private[min(49, len(private) - 1)]}, "
              f"call 150 {private[min(149, len(private) - 1)]}, last {private[-1]}, peak {max(private)}  "
              f"working MB peak {max(c['working_mb'] for c in calls)}  VRAM {r['vram_mb']} MB")
        for label, group in (("factual", factual), ("creative", creative)):
            ids = {q["id"] for q in group}
            mine = [c for c in calls if c["question"] in ids]
            print(f"  {label}: median {statistics.median(q['seconds'] for q in group):.2f} s, total "
                  f"{sum(q['seconds'] for q in group):.1f} s | read {sum(c['read_s'] for c in mine):.1f} s "
                  f"({sum(c['prompt_tokens'] for c in mine)} tok)  write {sum(c['write_s'] for c in mine):.1f} s "
                  f"({sum(c['output_tokens'] for c in mine)} tok)")
        print(f"  right {sum(q['ok'] or 0 for q in factual)}/{len(factual)}")
        if r is not base:
            same_calls = sum(a["text"] == b["text"] for a, b in zip(calls, base["calls"]))
            same = sum(a["answer"] == b["answer"] for a, b in zip(questions, base["questions"]))
            print(f"  against {names[0]}: identical outputs {same_calls}/{len(base['calls'])} calls "
                  f"(this run made {len(calls)}), {same}/{len(base['questions'])} answers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    p = sub.add_parser("run")
    p.add_argument("name")
    p.add_argument("out", type=Path)
    p.add_argument("variables", nargs="*")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--per-set", type=int, default=PER_SET, help="questions per set; small for a smoke run")
    p = sub.add_parser("report")
    p.add_argument("out", type=Path)
    p.add_argument("names", nargs="+")
    args = parser.parse_args()
    if args.mode == "run":
        run(args.name, args.out, args.data.resolve(), args.variables, args.per_set)
    else:
        report(args.out, args.names)
