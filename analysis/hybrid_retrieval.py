"""Retrieval only, tune split: FTS5 against FTS5 + local embeddings. No generation model is called.

Design: docs/superpowers/specs/2026-12-04-pesquisa-hibrida-design.md

    python analysis/hybrid_retrieval.py C:/cortexdrive/data <vector cache folder>
"""

import json
import re
import sqlite3
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import ollama

sys.path.insert(0, ".")
import eval_reasoning as e
from cortex import reasoning
from cortex.fts import _WORD_RE, FtsArchive
from cortex.text import STOPWORDS

EMBED = "nomic-embed-text"
VERSION = "4a3d890a53"  # code of the logged `combined` runs
POOL, RRF_K, BATCH = 50, 60, 256


def rrf(rankings: list[list[int]], k: int) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, i in enumerate(ranking, 1):
            scores[i] = scores.get(i, 0.0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda i: (-scores[i], i))[:k]


assert rrf([[1, 2, 3], [3, 4]], 2) == [3, 1]  # in both lists beats first in one


def embed(texts: list[str], prefix: str) -> np.ndarray:
    # truncate=False: a text longer than the model's window must be seen, not silently cut
    inputs = [prefix + t for t in texts]
    try:
        out = ollama.embed(model=EMBED, input=inputs, truncate=False).embeddings
    except ollama.ResponseError:
        if len(texts) > 1:
            return np.vstack([embed([t], prefix) for t in texts])
        print(f"  cut to the model's window: {len(texts[0].split())} words, {texts[0][:60]!r}")
        out = ollama.embed(model=EMBED, input=inputs).embeddings
    m = np.asarray(out, dtype=np.float32)
    return m / np.linalg.norm(m, axis=1, keepdims=True)


def corpus_vectors(name: str, corpus: list[str], cache: Path) -> np.ndarray:
    path = cache / f"{name}_{EMBED}.npy"
    if path.exists() and len(m := np.load(path)) == len(corpus):
        return m
    ollama.embed(model=EMBED, input="warm up")
    parts, busy = [], 0.0
    for start in range(0, len(corpus), BATCH):
        t0 = time.perf_counter()
        parts.append(embed(corpus[start:start + BATCH], "search_document: "))
        busy += time.perf_counter() - t0
        if len(parts) % 20 == 0:
            time.sleep(0.2)  # brief rest: this PC once shut down during a long run
    m = np.vstack(parts)
    np.save(path, m)
    print(f"  indexed {len(m):,} paragraphs in {busy:.0f} s of embedding (pauses not counted)")
    for model in ollama.ps().models:
        print(f"  loaded: {model.model}, {model.size_vram / 2**30:.2f} GiB VRAM of {model.size / 2**30:.2f}")
    return m


def logged_queries(row: dict, question: str) -> list[str]:
    """The searches `combined` made: its own loop, fed the model outputs recorded in the run."""
    outputs, asked = iter(row["raw"]), []
    ctx = reasoning.Context(lambda *a, **kw: next(outputs), lambda q, k: asked.append(q) or [], [])
    reasoning._hops(question, ctx, keep=5)
    return asked


def oracle_queries(path: Path, ids: set[str]) -> dict[str, list[str]]:
    """MuSiQue's annotated sub-questions with the true intermediate answers filled in."""
    out = {}
    for line in path.open(encoding="utf-8"):
        row = json.loads(line)
        if row["id"] not in ids:
            continue
        answers, out[row["id"]] = [], []
        for step in row["question_decomposition"]:
            out[row["id"]].append(re.sub(r"#(\d+)", lambda m: answers[int(m[1]) - 1], step["question"]))
            answers.append(step["answer"])
    return out


def run(name: str, data: Path, cache: Path, out) -> None:
    e.FILES[name] = (data / e.FILES[name][0].relative_to(e.DATA), e.FILES[name][1])
    corpus, questions, _ = e.load(name)
    picked = e.stratified_order(questions)[slice(*e.SPLITS["tune"])]
    rows = {r["id"]: r for line in (data / "results" / f"{name}_tune.jsonl").read_text(encoding="utf-8").splitlines()
            if (r := json.loads(line))["config"] == "combined" and r["version"] == VERSION}
    print(f"\n{name}: {len(corpus):,} paragraphs, {len(picked)} tune questions")

    current = FtsArchive(":memory:")
    current.build(corpus)
    porter = sqlite3.connect(":memory:")
    porter.execute("CREATE VIRTUAL TABLE f USING fts5(title, body, tokenize='porter unicode61 remove_diacritics 2')")
    porter.executemany("INSERT INTO f(rowid, title, body) VALUES (?, ?, ?)",
                       ((i, *t.partition(": ")[::2]) for i, t in enumerate(corpus)))

    def lexical_a(query: str, k: int) -> list[int]:
        return [i for i, _ in current.search(query, k)]

    def lexical_b(query: str, k: int) -> list[int]:
        words = _WORD_RE.findall(query.lower())
        words = list(dict.fromkeys([w for w in words if w not in STOPWORDS and len(w) > 1] or words))
        return [i for i, in porter.execute("SELECT rowid FROM f WHERE f MATCH ? ORDER BY bm25(f, 3.0, 1.0) LIMIT ?",
                                           (" OR ".join(f'"{w}"' for w in words), k))] if words else []

    sets = {"logged": {q["id"]: logged_queries(rows[q["id"]], q["question"]) for q in picked},
            "question": {q["id"]: [q["question"]] for q in picked}}
    if name == "musique":
        sets["oracle-sub"] = oracle_queries(e.FILES[name][0], {q["id"] for q in picked})

    # Replay of arm A must give back exactly what the original run retrieved
    for q in picked:
        got = {i for s in sets["logged"][q["id"]] for i in lexical_a(s, 5)}
        assert got == set(rows[q["id"]]["retrieved"]), f"replay differs for {q['id']}"
    print("  self-check: replay of A matches the logged retrieval on every question")

    vectors = corpus_vectors(name, corpus, cache)
    print(f"  vector matrix {vectors.nbytes / 1e6:.0f} MB, {vectors.shape[1]} dimensions")
    texts = list(dict.fromkeys(s for v in sets.values() for subs in v.values() for s in subs))
    encoded = dict(zip(texts, np.vstack([embed([t], "search_query: ") for t in texts])))
    sample = texts[:20]
    t0 = time.perf_counter()
    for t in sample:
        embed([t], "search_query: ")
    embed_ms = 1000 * (time.perf_counter() - t0) / len(sample)
    t0 = time.perf_counter()
    for t in sample:
        np.argsort(-(vectors @ encoded[t]))[:POOL]
    print(f"  per query: embed {embed_ms:.0f} ms + cosine {1000 * (time.perf_counter() - t0) / len(sample):.0f} ms")

    def dense(query: str, k: int) -> list[int]:
        return np.argsort(-(vectors @ encoded[query]), kind="stable")[:k].tolist()

    arms = {
        "A current": lexical_a,
        "B porter+title": lexical_b,
        "C B+vectors": lambda q, k: rrf([lexical_b(q, POOL), dense(q, POOL)], k),
        "x vectors only": dense,
        "x A+vectors": lambda q, k: rrf([lexical_a(q, POOL), dense(q, POOL)], k),
    }
    found: dict[tuple[str, str, int], dict[str, bool]] = {}
    for label, queries in sets.items():
        for k in (5, 10):
            print(f"  {label} top {k}")
            for arm, search in arms.items():
                recall, full = [], {}
                for q in picked:
                    got = {i for s in queries[q["id"]] for i in search(s, k)}
                    recall.append(len(got & set(q["gold"])) / len(q["gold"]))
                    full[q["id"]] = set(q["gold"]) <= got
                    out.write(json.dumps({"dataset": name, "queries": label, "k": k, "arm": arm, "id": q["id"],
                                          "recall": recall[-1], "retrieved": sorted(got)}) + "\n")
                found[label, arm, k] = full
                by_gold = {}
                for q in picked:
                    hit, n = by_gold.get(len(q["gold"]), (0, 0))
                    by_gold[len(q["gold"])] = hit + full[q["id"]], n + 1
                split = ", ".join(f"{g} paragraphs {h}/{n}" for g, (h, n) in sorted(by_gold.items()))
                print(f"    {arm:15s} recall {100 * statistics.mean(recall):5.1f}%  all found {sum(full.values()):3d}"
                      f"   ({split})")

    control = max(("A current", "B porter+title"), key=lambda a: sum(found["logged", a, 5].values()))
    print(f"  criterion control (best of A and B): {control}")
    for arm, against in (("C B+vectors", "A current"), ("C B+vectors", "B porter+title"), ("x A+vectors", "A current")):
        new, old = found["logged", arm, 5], found["logged", against, 5]
        wins = sum(new[i] and not old[i] for i in old)
        losses = sum(old[i] and not new[i] for i in old)
        print(f"  McNemar logged top 5, {arm} vs {against}: +{wins}/-{losses}, p={e.mcnemar_p(wins, losses):.3f}")


def main() -> None:
    data, cache = Path(sys.argv[1]), Path(sys.argv[2])
    cache.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    with (data / "results" / "hybrid_tune.jsonl").open("w", encoding="utf-8") as out:
        for name in ("musique", "2wiki"):
            run(name, data, cache, out)


if __name__ == "__main__":
    main()
