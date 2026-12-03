"""Evaluation of the 4B model's reasoning on real multi-hop questions over SQLite FTS5.

Design: docs/superpowers/specs/2026-12-03-parte-c-raciocinio-design.md

    python eval_reasoning.py retrieval                       # recall per max_df, tune split, no model
    python eval_reasoning.py run --split tune --limit 10     # timing sample
    python eval_reasoning.py report --split tune
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import statistics
import string
import sys
import time
from collections import Counter
from pathlib import Path

from rich.console import Console
from rich.table import Table

from cortex import reasoning
from cortex.text import normalize_text
from cortex.fts import FtsArchive

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RESULTS = DATA / "results"
SPLIT_SEED = 20261203
COOLDOWN_S = 180  # rest the GPU between configuration blocks
SPLITS = {"tune": (0, 100), "test": (100, 400), "fresh": (400, 700)}
FILES = {
    "musique": (DATA / "musique" / "musique_ans_v1.0_dev.jsonl",
                "15fa63794d18a94ce12411aca6e2327e65b6e83b0b1490efab3f1962e48abf3b"),
    "2wiki": (DATA / "2wiki" / "dev.parquet",
              "c0d8b60b9026b728fb07ad74c5252a0f188f6942e8ba5c02df4dfa369502ea8d"),
}
# Chosen with `retrieval` on the tune split only
MAX_DF: dict[str, int | None] = {"musique": None, "2wiki": None}

console = Console()


def load(name: str) -> tuple[list[str], list[dict], dict[tuple[str, str], str]]:
    """(corpus texts, questions with gold paragraph IDs, annotated triples)."""
    path, sha = FILES[name]
    if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        sys.exit(f"{path} does not match the expected SHA-256")
    corpus: dict[str, int] = {}
    questions: list[dict] = []
    graph: dict[tuple[str, str], str] = {}

    def add(title: str, text: str) -> int:
        return corpus.setdefault(f"{title}: {text}", len(corpus))

    if name == "musique":
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                row = json.loads(line)
                gold = []
                for p in row["paragraphs"]:
                    pid = add(p["title"], p["paragraph_text"])
                    if p["is_supporting"]:
                        gold.append(pid)
                questions.append({"id": row["id"], "type": row["id"].split("__")[0], "question": row["question"],
                                  "answers": [row["answer"], *row["answer_aliases"]], "gold": gold})
    else:
        import pyarrow.parquet as pq

        for row in pq.read_table(path).to_pylist():
            titles = {title: add(title, " ".join(sents)) for title, sents in json.loads(row["context"])}
            gold = list(dict.fromkeys(titles[t] for t, _ in json.loads(row["supporting_facts"]) if t in titles))
            questions.append({"id": row["_id"], "type": row["type"], "question": row["question"],
                              "answers": [row["answer"]], "gold": gold})
            for subject, relation, value in json.loads(row["evidences"]):
                # shortcut: namesakes keep the first value seen; entity IDs would be needed to separate them
                graph.setdefault((reasoning.entity_key(subject), relation), value)
        reasoning.add_initial_aliases(graph)
    return list(corpus), questions, graph


def stratified_order(questions: list[dict], seed: int = SPLIT_SEED) -> list[dict]:
    """Fixed random order in which every prefix keeps the proportion of each question type."""
    groups: dict[str, list[dict]] = {}
    for q in sorted(questions, key=lambda q: q["id"]):
        groups.setdefault(q["type"], []).append(q)
    rng = random.Random(seed)
    ranked = []
    for kind in sorted(groups):
        rng.shuffle(groups[kind])
        ranked += [((i + 0.5) / len(groups[kind]), kind, q) for i, q in enumerate(groups[kind])]
    return [q for _, _, q in sorted(ranked, key=lambda r: r[:2])]


def _words(text: str) -> list[str]:
    text = "".join(c for c in normalize_text(text) if c not in string.punctuation)
    return re.sub(r"\b(a|an|the)\b", " ", text).split()


def score(answer: str, golds: list[str]) -> tuple[int, float]:
    """Exact match and word F1 (SQuAD normalisation), best over the accepted answers."""
    got = _words(answer)
    em, f1 = 0, 0.0
    for gold in golds:
        want = _words(gold)
        common = sum((Counter(got) & Counter(want)).values())
        em |= int(got == want)
        if common:
            p, r = common / len(got), common / len(want)
            f1 = max(f1, 2 * p * r / (p + r))
    return em, f1


_ABSTAIN = re.compile(
    r"^unknown|\b(not (mentioned|stated|provided|specified|found|given)|missing)\b"
    r"|\bdo(es)? not (state|mention|say|specify|provide|contain)\b|\bno (information|mention)\b",
    re.I,
)


def abstained(answer: str) -> bool:
    return _ABSTAIN.search(answer) is not None


def mcnemar_p(wins: int, losses: int) -> float:
    """Exact two-sided McNemar test on the discordant pairs."""
    n = wins + losses
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n)


def code_version() -> str:
    """Results are only reused while the code that produced them is unchanged."""
    src = "".join((ROOT / "cortex" / f).read_text(encoding="utf-8") for f in ("reasoning.py", "fts.py"))
    return hashlib.sha256(src.encode()).hexdigest()[:10]


def open_archive(name: str, corpus: list[str], max_df: int | None) -> FtsArchive:
    archive = FtsArchive(DATA / "fts" / f"{name}.db", max_df)
    if archive.count() != len(corpus):
        archive.build(corpus)
    return archive


def results_path(name: str, split: str) -> Path:
    return RESULTS / f"{name}_{split}.jsonl"


def read_results(name: str, split: str) -> dict[tuple[str, str], dict]:
    path = results_path(name, split)
    if not path.exists():
        return {}
    version = code_version()
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass  # half-written line from a crash: that question is run again
    return {(r["config"], r["id"]): r for r in rows if r["version"] == version and r["max_df"] == MAX_DF[name]}


def run(name: str, split: str, configs: list[str], limit: int | None) -> None:
    corpus, questions, graph = load(name)
    start, stop = SPLITS[split]
    picked = stratified_order(questions)[start:stop][:limit]
    archive = open_archive(name, corpus, MAX_DF[name])
    llm = reasoning.LLM()
    llm("Reply: ok", "ok")  # load the model before timing
    done = read_results(name, split)
    RESULTS.mkdir(parents=True, exist_ok=True)
    version = code_version()
    for config in configs:
        if config == "graph" and not graph:
            continue
        pending = [q for q in picked if (config, q["id"]) not in done]
        if not pending:
            continue
        time.sleep(COOLDOWN_S)
        t0 = time.perf_counter()
        for q in pending:
            ctx = reasoning.Context(llm, archive.search, [(i, corpus[i]) for i in q["gold"]], graph)
            llm.reset()
            q0 = time.perf_counter()
            answer = reasoning.CONFIGS[config](q["question"], ctx)
            seconds = time.perf_counter() - q0
            em, f1 = (0, 0.0) if llm.truncated else score(answer, q["answers"])
            recall = None
            if config not in ("closed", "graph"):
                recall = len(ctx.retrieved & set(q["gold"])) / len(q["gold"])
            row = {"config": config, "id": q["id"], "type": q["type"], "version": version, "max_df": MAX_DF[name],
                   "answer": answer, "gold": q["answers"], "em": em, "f1": f1, "recall": recall, "seconds": seconds,
                   "calls": llm.calls, "prompt_tokens": llm.prompt_tokens, "max_prompt_tokens": llm.max_prompt_tokens,
                   "output_tokens": llm.output_tokens, "truncated": llm.truncated, "budget_hits": llm.budget_hits,
                   "retrieved": sorted(ctx.retrieved), "raw": llm.raw}
            with results_path(name, split).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            # Rest the GPU: the PC shut down during a long run. Outside the timed section.
            time.sleep(1.0)
        print(f"{name}/{split} {config}: {len(pending)} questions, {time.perf_counter() - t0:.0f} s", flush=True)
    archive.close()


def all_found(by_config: dict[str, dict[str, dict]]) -> set[str]:
    """Questions where every searching configuration got every gold paragraph: reasoning apart from search."""
    sets = [{i for i, r in v.items() if r["recall"] == 1}
            for v in by_config.values() if any(r["recall"] is not None for r in v.values())]
    return set.intersection(*sets) if sets else set()


def versus(mine: list[dict], other: dict[str, dict], wanted: bool) -> str:
    pairs = [(r["em"], other[r["id"]]["em"]) for r in mine if r["id"] in other]
    if not wanted or not pairs:
        return "-"
    wins, losses = sum(a > b for a, b in pairs), sum(a < b for a, b in pairs)
    return f"+{wins}/-{losses} ({mcnemar_p(wins, losses):.3f})"


def report(name: str, split: str) -> None:
    rows = read_results(name, split)
    if not rows:
        console.print(f"{name}/{split}: no results for the current code")
        return
    table = Table(title=f"{name} / {split}", padding=0)
    for col in ("config", "n", "EM %", "F1 %", "recall %", "all found EM % (n)", "abstain", "median s", "p95 s",
                "out tok", "cut", "budget", "vs base +/- (p)", "vs steps +/- (p)"):
        table.add_column(col)
    by_config: dict[str, dict[str, dict]] = {}
    for (config, qid), r in rows.items():
        by_config.setdefault(config, {})[qid] = r
    common = all_found(by_config)
    for config in reasoning.CONFIGS:
        mine = [r for (c, _), r in rows.items() if c == config]
        if not mine:
            continue
        n = len(mine)
        secs = sorted(r["seconds"] for r in mine)
        recalls = [r["recall"] for r in mine if r["recall"] is not None]
        found = [r["em"] for r in mine if r["id"] in common]
        table.add_row(
            config, str(n),
            f"{100 * sum(r['em'] for r in mine) / n:.1f}",
            f"{100 * sum(r['f1'] for r in mine) / n:.1f}",
            f"{100 * statistics.mean(recalls):.1f}" if recalls else "-",
            f"{100 * statistics.mean(found):.1f} ({len(found)})" if found else "-",
            str(sum(abstained(r["answer"]) for r in mine)),
            f"{statistics.median(secs):.1f}",
            f"{secs[math.ceil(0.95 * n) - 1]:.1f}",
            f"{statistics.mean(r['output_tokens'] for r in mine):.0f}",
            str(sum(r["truncated"] for r in mine)),
            str(sum(r.get("budget_hits", 0) > 0 for r in mine)),
            versus(mine, by_config.get("base", {}), config != "base"),
            versus(mine, by_config.get("steps", {}), config != "steps"),
        )
    console.print(table)
    console.print(f"largest prompt: {max(r['max_prompt_tokens'] for r in rows.values())} tokens "
                  f"(num_ctx {reasoning.OPTIONS['num_ctx']})")


def retrieval(name: str) -> None:
    """Share of gold paragraphs found, per max_df, on the tune split only."""
    corpus, questions, _ = load(name)
    picked = stratified_order(questions)[slice(*SPLITS["tune"])]
    archive = open_archive(name, corpus, None)
    console.print(f"{name}: {len(corpus):,} paragraphs")
    for max_df in (None, len(corpus) // 4, len(corpus) // 10, len(corpus) // 20, 1000, 300):
        archive.max_df = max_df
        found = {k: [] for k in (5, 10)}
        t0 = time.perf_counter()
        for q in picked:
            ids = [i for i, _ in archive.search(q["question"], 10)]
            for k in found:
                found[k].append(len(set(ids[:k]) & set(q["gold"])) / len(q["gold"]))
        ms = 1000 * (time.perf_counter() - t0) / len(picked)
        console.print(f"  max_df={max_df}: recall@5 {100 * statistics.mean(found[5]):.1f}%  "
                      f"recall@10 {100 * statistics.mean(found[10]):.1f}%  {ms:.1f} ms")
    archive.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["run", "report", "retrieval"])
    parser.add_argument("--dataset", choices=list(FILES), nargs="+", default=list(FILES))
    parser.add_argument("--split", choices=list(SPLITS), default="tune")
    parser.add_argument("--configs", choices=list(reasoning.CONFIGS), nargs="+", default=list(reasoning.CONFIGS))
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    for name in args.dataset:
        if args.command == "run":
            run(name, args.split, args.configs, args.limit)
        elif args.command == "report":
            report(name, args.split)
        else:
            retrieval(name)


if __name__ == "__main__":
    main()
