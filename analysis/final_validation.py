"""Point 21: the single heavy validation of the frozen system. Resumable: the same command carries on where it stopped.

Design and criteria: docs/design/2026-12-05-fecho-design.md. Nothing is tuned after looking at the results.

    python -X utf8 analysis/final_validation.py run --data DIR [--docs FOLDER --questions FILE.jsonl] [--install]
    python -X utf8 analysis/final_validation.py run --data DIR --blocks docs --docs FOLDER --questions FILE.jsonl
    python -X utf8 analysis/final_validation.py report --data DIR
    python -X utf8 analysis/final_validation.py run --data DIR --smoke --out SCRATCH    # used questions only

Blocks: main (P1-P3, P6), hidden (P4, P5), router (P7), absent (P8), creative (P9), docs (P10), api (P11),
install (P12, only with --install: it downloads packages). Questions file, one per line:
{"question": "...", "file": "folder/name.pdf", "contains": "optional text the excerpt must hold"}
`file` is the path inside the --docs folder, with forward slashes: citations start with it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from functools import partial
from pathlib import Path

import ollama
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "analysis")]
import eval_reasoning as e
import planner_validation as pv
from cortex import production, reasoning, router
from cortex.engine import NOT_FOUND, NUM_CTX, TOO_LONG, CortexEngine
from cortex.text import normalize_text

MODEL = "qwen3.5:4b-text"
BLOCKS = ["main", "hidden", "router", "absent", "creative", "docs", "api", "install"]
ARMS = ["ask", "ask_routed"]
BLOCK, PAUSE_S, COOLDOWN_S = 100, 1.0, 180
HIDDEN_PER_SET = 50
PROMPT_LIMIT, PRIVATE_MB, GROWTH_MB = 4744, 5 * 1024, 300


def cases(name: str) -> list[dict]:
    return [json.loads(line) for line in (ROOT / "examples" / name).read_text(encoding="utf-8").splitlines()]


def repeats(text: str, times: int = 6) -> bool:
    """Degenerate repetition: the same run of 1 to 8 words, `times` in a row."""
    words = re.findall(r"\w+", text.lower())
    for size in range(1, 9):
        run = 0
        for i in range(size, len(words)):
            run = run + 1 if words[i] == words[i - size] else 0
            if run >= size * (times - 1):
                return True
    return False


assert repeats("e depois " + "não, " * 20) and repeats("o mar azul " * 6) and not repeats("o mar o céu o rio o sol")


def abstains(answer: str) -> bool:
    return answer == NOT_FOUND or e.abstained(answer)


def code_stamp() -> str:
    source = b"".join(p.read_bytes().replace(b"\r\n", b"\n") for p in sorted((ROOT / "cortex").glob("*.py")))
    return f"{MODEL} {hashlib.sha256(source).hexdigest()[:10]}"


def ollama_version() -> str:
    return subprocess.run(["ollama", "--version"], capture_output=True, text=True).stdout.strip().split()[-1]


def private_mb() -> int:
    """Private memory of the model server; 0 when no model is loaded."""
    return sum(p.memory_info().private for p in psutil.process_iter(["name"])
               if (p.info["name"] or "").lower().startswith("llama-server")) // 2**20


class Log:
    """One JSONL file per block; a finished row is never run again by the same code and model."""

    def __init__(self, out: Path, block: str) -> None:
        self.path = out / f"{block}.jsonl"
        self.stamp = code_stamp()
        self.rows: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue  # half-written line from a crash: that item is run again
                if row["stamp"] == self.stamp:
                    self.rows[row["key"]] = row

    def add(self, key: str, **fields) -> None:
        row = {"key": key, "stamp": self.stamp, "ollama": ollama_version(), **fields}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.rows[key] = row


def put(engine: CortexEngine, arm: str, question: str) -> dict:
    """One question through the engine, with what the report needs. An Ollama refusal is a result, not a stop."""
    empty, gaps = [], []
    search, compare, classify = engine.archive.search, production._compare, router.classify

    def classified(*args):
        got = classify(*args)
        engine.llm.truncated = False  # the router asks for one token: stopping there is not a cut reply
        return got

    def searched(query: str, k: int = 5):
        hits = search(query, k)
        if not hits and query != question:
            empty.append(query)  # the question's own search took its place
        return hits

    def compared(*args):
        got = compare(*args)
        gaps.append(got[1])
        return got

    engine.archive.search, production._compare, router.classify = searched, compared, classified
    engine.llm.reset()
    t0 = time.perf_counter()
    try:
        res = getattr(engine, arm)(question)
        row = {"answer": res.answer, "route": res.route, "sources": res.sources, "citations": res.citations,
               "calls": res.llm_calls, "error": ""}
    except ollama.ResponseError as error:
        row = {"answer": "", "route": "", "sources": [], "citations": [], "calls": engine.llm.calls,
               "error": str(error)[:300]}
    finally:
        del engine.archive.search
        production._compare, router.classify = compare, classify
    row |= {"seconds": time.perf_counter() - t0, "max_prompt": engine.llm.max_prompt_tokens,
            "cut": engine.llm.truncated, "too_long": row["answer"] == TOO_LONG, "fallbacks": len(empty),
            "gap": any(gaps), "private_mb": private_mb()}
    time.sleep(PAUSE_S)
    return row


def scored(row: dict, golds: list[str]) -> int:
    return 0 if row["cut"] or row["error"] or row["too_long"] else e.score(row["answer"], golds)[0]


def load_sets(data: Path) -> dict:
    e.FILES = {name: (data / path.relative_to(e.DATA), sha) for name, (path, sha) in e.FILES.items()}
    e.DATA = data
    return {name: e.load(name) for name in pv.SIZES}


def chosen(data: Path, out: Path, sets: dict, smoke: bool) -> dict[str, list[dict]]:
    """The questions: written once as IDs never used before; a smoke run takes two used ones."""
    picked = {}
    for name, (_, questions, _) in sets.items():
        if smoke:
            picked[name] = e.stratified_order(questions)[:2]
        else:
            by_id = {q["id"]: q for q in questions}
            picked[name] = [by_id[i] for i in pv.sample(name, questions, data, out)]
    return picked


def main_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    log = Log(out, "main")
    sets = load_sets(data)
    picked = chosen(data, out, sets, smoke)
    for name, questions in picked.items():
        copy = tmp / f"{name}.db"
        shutil.copy(data / "fts" / f"{name}.db", copy)  # the original is never opened by the engine
        engine = CortexEngine(copy, model=MODEL)
        assert engine.count() == len(sets[name][0]), f"{name}.db does not match the dataset"
        for start in range(0, len(questions), BLOCK):
            block = questions[start:start + BLOCK]
            pending = [(start + i, q) for i, q in enumerate(block)
                       if any(f"{arm} {q['id']}" not in log.rows for arm in ARMS)]
            if not pending:
                continue
            rest(smoke)
            print(f"main {name} block {start // BLOCK + 1}: {len(pending)} questions, ollama {ollama_version()}",
                  flush=True)
            for n, q in pending:
                for arm in ARMS[:: -1 if n % 2 else 1]:  # the second arm may reuse the cache: they take turns
                    if f"{arm} {q['id']}" in log.rows:
                        continue
                    row = put(engine, arm, q["question"])
                    row.pop("sources"), row.pop("citations")
                    log.add(f"{arm} {q['id']}", arm=arm, set=name, id=q["id"], em=scored(row, q["answers"]),
                            order=len(log.rows), **row)
        engine.close()


def hidden_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    """The same questions over about 9M tokens with their supporting paragraphs there, then taken out."""
    log = Log(out, "hidden")
    sets = load_sets(data)
    picked = {n: q[: 2 if smoke else HIDDEN_PER_SET] for n, q in chosen(data, out, sets, smoke).items()}
    gold = {sets[name][0][i] for name, questions in picked.items() for q in questions for i in q["gold"]}
    everything = [text for corpus, _, _ in sets.values() for text in corpus]
    for condition in ("present", "hidden"):
        todo = [(n, q) for n, qs in picked.items() for q in qs if f"{condition} {q['id']}" not in log.rows]
        if not todo:
            continue
        rest(smoke)
        engine = CortexEngine(tmp / f"{condition}.db", model=MODEL)
        engine.build_knowledge(everything if condition == "present" else [t for t in everything if t not in gold])
        print(f"hidden {condition}: {len(todo)} questions over {engine.count():,} paragraphs", flush=True)
        for name, q in todo:
            row = put(engine, "ask_routed", q["question"])
            row.pop("sources"), row.pop("citations")
            log.add(f"{condition} {q['id']}", condition=condition, set=name, em=scored(row, q["answers"]), **row)
        engine.close()


def router_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    log = Log(out, "router")
    llm = partial(reasoning.LLM(MODEL), num_ctx=NUM_CTX)
    for case in cases("final_router_cases.jsonl")[: 2 if smoke else None]:
        if case["id"] not in log.rows:
            route, yes_no = router.classify(case["text"], llm)
            log.add(case["id"], want_yes_no=case["yes_no"], route=route, yes_no=yes_no, text=case["text"])
            time.sleep(PAUSE_S)


def absent_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    log = Log(out, "absent")
    todo = cases("final_absent_cases.jsonl")[: 2 if smoke else None]
    engine = CortexEngine(tmp / "absent.db", model=MODEL)
    engine.build_knowledge([f for c in todo for f in c["facts"]])
    for case in todo:
        for arm in ARMS:
            if f"{arm} {case['id']}" not in log.rows:
                row = put(engine, arm, case["question"])
                row.pop("sources"), row.pop("citations")
                log.add(f"{arm} {case['id']}", arm=arm, question=case["question"], **row)
    engine.close()


def creative_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    log = Log(out, "creative")
    llm = partial(reasoning.LLM(MODEL), num_ctx=NUM_CTX)
    last: dict = {}

    def chat(**kw):
        kw["options"]["seed"] = last["seed"]
        for part in ollama.chat(**kw):
            last["part"] = part
            yield part

    for case in cases("final_creative_cases.jsonl")[: 2 if smoke else None]:
        for seed in (1, 2):
            key = f"{case['id']} {seed}"
            if key in log.rows:
                continue
            last["seed"] = seed
            route, _ = router.classify(case["text"], llm)
            text = router.creative(case["text"], MODEL, NUM_CTX, chat=chat)
            log.add(key, lang=case["lang"], text=case["text"], output=text, route=route,
                    cut=last["part"].done_reason == "length", repeats=repeats(text), lines=case["lines"],
                    got_lines=len([x for x in text.splitlines() if x.strip()]), private_mb=private_mb())
            time.sleep(PAUSE_S)
    # for the reading that code cannot do: language, preambles, errors
    (out / "creative.md").write_text(
        "\n".join(f"### {k} [{r['lang']}] {r['text']}\n{r['output']}\n" for k, r in sorted(log.rows.items())),
        encoding="utf-8")


def docs_block(data: Path, out: Path, tmp: Path, smoke: bool, folder: Path | None, questions: Path | None) -> None:
    if not folder or not questions:
        print("docs: skipped (needs --docs and --questions)")
        return
    log = Log(out, "docs")
    todo = [json.loads(x) for x in questions.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    engine = CortexEngine(tmp / "docs.db", model=MODEL)
    report = engine.index(folder)  # reads the folder, writes only the database
    kinds = {s: sum(n.lower().endswith(s) for n in report.added) for s in (".pdf", ".docx", ".md", ".txt")}
    log.add("index", indexed=kinds, skipped=report.skipped, chunks=engine.count(), questions=len(todo))
    print(f"docs: indexed {kinds}, {engine.count()} chunks, skipped {report.skipped}, {len(todo)} questions",
          flush=True)
    for n, case in enumerate(todo):
        for arm in ARMS:
            key = f"{arm} {n} {case['question']}"
            if key in log.rows:
                continue
            row = put(engine, arm, case["question"])
            wanted = normalize_text(case.get("contains", ""))
            right = any(c.startswith(case["file"]) and wanted in normalize_text(s)
                        for c, s in zip(row.pop("citations"), row.pop("sources")))
            log.add(key, arm=arm, question=case["question"], right_excerpt=right, **row)
    engine.close()


def api_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    from openai import OpenAI

    import server

    log = Log(out, "api")
    db = tmp / "api.db"
    engine = CortexEngine(db, model=MODEL)
    engine.build_knowledge(["Ana was born in Porto.", "Porto is a city in Portugal."])
    engine.close()
    server.Handler.log_message = lambda *args: None
    with server.Server(0, db, MODEL) as local:
        threading.Thread(target=local.serve_forever, daemon=True).start()
        client = OpenAI(base_url=f"http://127.0.0.1:{local.server_address[1]}/v1", api_key="unused", max_retries=0)
        checks = {"list": lambda: [m.id for m in client.models.list()] == list(server.MODELS)}
        for model in server.MODELS:
            ask = partial(client.chat.completions.create, model=model,
                          messages=[{"role": "user", "content": "Where was Ana born?"}])
            checks[f"{model} whole"] = lambda ask=ask: "Porto" in ask().choices[0].message.content
            checks[f"{model} stream"] = lambda ask=ask: "Porto" in "".join(
                part.choices[0].delta.content or "" for part in ask(stream=True) if part.choices)
        for name, check in checks.items():
            try:
                log.add(name, ok=bool(check()), error="")
            except Exception as error:
                log.add(name, ok=False, error=f"{type(error).__name__}: {error}"[:300])
        local.shutdown()


def install_block(data: Path, out: Path, tmp: Path, smoke: bool) -> None:
    """A fresh clone and virtual environment; downloads the packages again. The model is already there."""
    log = Log(out, "install")
    t0 = time.perf_counter()
    clone, docs = tmp / "clone", tmp / "my notes"
    docs.mkdir()
    (docs / "heron.md").write_text("# Project Heron\n\n## Budget\n\nThe approved amount is 55000 euros.\n", "utf-8")
    steps, python = {}, clone / ".venv" / "Scripts" / "python.exe"

    def step(name: str, *command, **kw) -> str:
        began = time.perf_counter()
        done = subprocess.run([str(c) for c in command], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", **kw)
        steps[name] = {"s": round(time.perf_counter() - began, 1), "ok": done.returncode == 0,
                       "tail": (done.stdout + done.stderr)[-300:]}
        return done.stdout

    step("clone", "git", "clone", "--quiet", ROOT, clone)
    step("venv", sys.executable, "-m", "venv", clone / ".venv")
    step("install", python, "-m", "pip", "install", "--no-cache-dir", "-r", "requirements.txt", cwd=clone)
    said = step("index and ask", python, "-X", "utf8", "cli.py", "--index", docs, "--model", MODEL, cwd=clone,
                input="What is the budget of project Heron?\nexit\n")
    steps["index and ask"]["ok"] &= "55000" in said.replace(",", "")
    process = subprocess.Popen([str(python), "server.py", "--port", "8791", "--model", MODEL], cwd=clone,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(3)
        with urllib.request.urlopen("http://127.0.0.1:8791/", timeout=10) as reply:
            steps["web page"] = {"ok": reply.status == 200}
    except OSError as error:
        steps["web page"] = {"ok": False, "tail": str(error)}
    finally:
        process.kill()
        process.wait()
    seconds = time.perf_counter() - t0
    # not timed: the engine's guard against silent cuts leans on a private part of whatever `ollama` was installed
    step("engine test", python, "-X", "utf8", "test_engine_unit.py", cwd=clone)
    log.add("install", seconds=round(seconds, 1), steps=steps)


def rest(smoke: bool) -> None:
    if not smoke:
        time.sleep(COOLDOWN_S)


def preflight() -> None:
    server = [p for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "ollama.exe"]
    if not any(p.environ().get("LLAMA_ARG_CACHE_RAM") == "0" for p in server):
        sys.exit("The running Ollama does not have LLAMA_ARG_CACHE_RAM=0 (see the README), or is not running.")
    others = [m.model for m in ollama.ps().models if m.model != MODEL]
    if others:
        sys.exit(f"Unload first, two models would share the memory: {others}")
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    print(f"{code_stamp()} | commit {commit}{' + uncommitted changes' if dirty else ''} | ollama {ollama_version()}")
    for name in ("final_router_cases.jsonl", "final_absent_cases.jsonl", "final_creative_cases.jsonl"):
        text = (ROOT / "examples" / name).read_text(encoding="utf-8")
        print(f"{name}: sha256 (LF) {hashlib.sha256(text.encode()).hexdigest()[:12]}")
    if sys.platform == "win32":  # keep the computer awake while this process lives
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def line(label: str, passed: bool | None, detail: str) -> None:
    print(f"{label:4s} {'--' if passed is None else 'PASS' if passed else 'FAIL'}  {detail}")


def report(out: Path) -> None:
    logs = {block: Log(out, block).rows for block in BLOCKS}
    versions = sorted({r["ollama"] for rows in logs.values() for r in rows.values()})
    print(f"{code_stamp()} | ollama {', '.join(versions) or '-'}{'  <-- MIXED VERSIONS' if len(versions) > 1 else ''}")

    main = logs["main"]
    for name, size in pv.SIZES.items():
        rows = {arm: {r["id"]: r for r in main.values() if r["set"] == name and r["arm"] == arm} for arm in ARMS}
        ids = sorted(set(rows["ask"]) & set(rows["ask_routed"]))
        if not ids:
            continue
        print(f"\n{name}: {len(ids)} of {size} questions")
        old, new = ([rows[a][i]["em"] for i in ids] for a in ARMS)
        wins, losses, d, low = pv.paired(new, old)
        line("P1", low > pv.MARGIN, f"EM ask {sum(old)}, ask_routed {sum(new)} (+{wins}/-{losses}, {d:+.1f} points, "
             f"lower 95% {low:+.1f}, McNemar p={e.mcnemar_p(wins, losses):.4f})")
        for arm in ARMS:
            mine = [rows[arm][i] for i in ids]
            bad = {k: sum(bool(r[k]) for r in mine) for k in ("cut", "too_long", "error")}
            line("P2", max(r["max_prompt"] for r in mine) <= PROMPT_LIMIT and not any(bad.values()),
                 f"{arm}: largest prompt {max(r['max_prompt'] for r in mine)}, {bad}")
            answered = [r for r in mine if not abstains(r["answer"]) and not r["error"] and not r["too_long"]]
            print(f"          {arm}: answered {len(answered)}, right when it answers "
                  f"{100 * sum(r['em'] for r in answered) / max(len(answered), 1):.1f}%, fallback search used in "
                  f"{sum(r['fallbacks'] > 0 for r in mine)}, abstained on a missing value "
                  f"{sum(r['gap'] and abstains(r['answer']) for r in mine)}, routes "
                  f"{ {k: sum(r['route'] == k for r in mine) for k in {r['route'] for r in mine}} }")
        median = {a: statistics.median(rows[a][i]["seconds"] for i in ids) for a in ARMS}
        line("P3", median["ask_routed"] <= 1.10 * median["ask"],
             f"median s: ask {median['ask']:.1f}, ask_routed {median['ask_routed']:.1f}")
    if main:
        memory = [r["private_mb"] for r in sorted(main.values(), key=lambda r: r["order"])]
        growth = statistics.median(memory[-50:]) - statistics.median(memory[:50])
        line("P6", max(memory) <= PRIVATE_MB and growth <= GROWTH_MB,
             f"private MB peak {max(memory)}, last 50 minus first 50 (medians) {growth:+.0f}")

    for label, condition, good in (("P4", "hidden", lambda share: share >= 0.70),
                                   ("P5", "present", lambda share: share <= 0.40)):
        mine = [r for r in logs["hidden"].values() if r["condition"] == condition]
        if mine:
            none = sum(abstains(r["answer"]) for r in mine)
            line(label, good(none / len(mine)), f"{condition}: abstained {none}/{len(mine)}, right "
                 f"{sum(r['em'] for r in mine)}, errors or too long {sum(bool(r['error']) or r['too_long'] for r in mine)}")

    rows = list(logs["router"].values())
    if rows:
        deep = sum(r["route"] == "deep" for r in rows)
        wrong = sum(r["yes_no"] and not r["want_yes_no"] for r in rows)
        line("P7", deep <= 0.25 * len(rows) and wrong <= 2,
             f"{len(rows)} simple queries: {deep} deep, {sum(r['route'] == 'creative' for r in rows)} creative, "
             f"{wrong} open marked yes/no")
    for arm in ARMS:
        mine = [r for r in logs["absent"].values() if r["arm"] == arm]
        if mine:
            line("P8", None, f"{arm}: fact absent, abstained {sum(abstains(r['answer']) for r in mine)}/{len(mine)}")
    rows = list(logs["creative"].values())
    if rows:
        loops = [r["key"] for r in rows if r["repeats"] or r["cut"]]
        quatrains = [r for r in rows if r["lines"]]
        line("P9", None if not loops else False,
             f"{len(rows)} texts: repetition or cut {loops or 0}; quatrains with the lines asked "
             f"{sum(r['got_lines'] == r['lines'] for r in quatrains)}/{len(quatrains)}; sent elsewhere than creative "
             f"{sum(r['route'] != 'creative' for r in rows)}. Language, preambles, errors: read creative.md")
    docs = logs["docs"]
    if "index" in docs:
        print(f"\ndocs: {docs['index']['indexed']}, skipped {docs['index']['skipped']}")
        for arm in ARMS:
            mine = [r for r in docs.values() if r.get("arm") == arm]
            right = sum(r["right_excerpt"] for r in mine)
            line("P10", right >= 12 and not any(r["error"] for r in mine) and len(mine) >= 15,
                 f"{arm}: right excerpt read {right}/{len(mine)}, errors {sum(bool(r['error']) for r in mine)}")
    rows = list(logs["api"].values())
    if rows:
        line("P11", all(r["ok"] for r in rows), ", ".join(f"{r['key']}: {'ok' if r['ok'] else r['error'] or 'wrong'}"
                                                          for r in rows))
    for r in logs["install"].values():
        failed = [n for n, s in r["steps"].items() if not s["ok"]]
        line("P12", not failed and r["seconds"] <= 300, f"{r['seconds']} s, failed steps {failed or 0}")


def run(args: argparse.Namespace) -> None:
    preflight()
    args.out.mkdir(parents=True, exist_ok=True)
    blocks = {"main": main_block, "hidden": hidden_block, "router": router_block, "absent": absent_block,
              "creative": creative_block, "docs": partial(docs_block, folder=args.docs, questions=args.questions),
              "api": api_block, "install": install_block}
    for name in args.blocks or BLOCKS:
        if name == "install" and not args.install:
            print("install: skipped (needs --install; it downloads the packages)")
            continue
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            blocks[name](args.data, args.out, Path(tmp), args.smoke)
        print(f"{name}: done", flush=True)
    report(args.out)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "report"])
    parser.add_argument("--data", type=Path, required=True, help="folder with musique/, 2wiki/, fts/ and results/")
    parser.add_argument("--out", type=Path, help="default: DATA/results/final")
    parser.add_argument("--blocks", nargs="+", choices=BLOCKS)
    parser.add_argument("--docs", type=Path, help="folder with your PDF and DOCX files")
    parser.add_argument("--questions", type=Path, help="JSONL with the questions about them")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--smoke", action="store_true", help="a few used items per block, no cooldown; needs --out")
    arguments = parser.parse_args()
    if arguments.smoke and not arguments.out:
        parser.error("--smoke needs --out, so that its rows never mix with the real ones")
    arguments.data = arguments.data.resolve()
    arguments.out = (arguments.out or arguments.data / "results" / "final").resolve()
    if arguments.command == "run":
        run(arguments)
    else:
        report(arguments.out)
