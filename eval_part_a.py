"""Independent evaluation of CortexDrive against SQLite FTS5 (BM25).

Scale Plan 11 Part A, item 2 (the item 3 ablation that removed the 3D copy is in commit 337cb41):
- 400 independent queries across 4 regimes over 100,000 facts
- Fair comparison against SQLite FTS5 (BM25)
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from rich.console import Console
from rich.table import Table

from cortex.compass import STOPWORDS, _TOKEN_RE, normalize_text
from cortex.storage import CortexStorage

console = Console()


@dataclass(slots=True)
class EvalCase:
    regime: str
    fact_text: str
    query_text: str
    needle: str


def build_independent_dataset(total_facts: int = 100_000, seed: int = 20260401) -> tuple[list[str], list[EvalCase]]:
    """Generate 100k background facts + 400 independent test cases across 4 regimes."""
    import random

    rng = random.Random(seed)
    cases: list[EvalCase] = []
    facts: list[str] = []

    materials = ["graphene", "aerogel", "nitride", "telluride", "silicate", "boride", "carbide", "perovskite"]
    phenomena = ["superconductivity", "luminescence", "piezoelectricity", "magnetoresistance", "catalysis"]
    cities = ["Reykjavik", "Tallinn", "Valparaiso", "Ghent", "Aarhus", "Sendai", "Bergen", "Trieste"]
    verbs_morph = [
        ("superconducting", "superconductivity"),
        ("crystallizes", "crystallization"),
        ("navigational", "navigation"),
        ("bioluminescent", "bioluminescence"),
        ("photovoltaic", "photovoltaics"),
        ("ferromagnetic", "ferromagnetism"),
        ("thermoelectric", "thermoelectricity"),
        ("electrochemical", "electrochemistry"),
    ]

    # Regime 1: 100 Entity-ID + Attribute queries
    for i in range(100):
        eid = f"Kestrel-{1000 + i}X"
        mat = materials[i % len(materials)]
        val = round(rng.uniform(12.5, 980.4), 2)
        city = cities[i % len(cities)]
        fact = f"The experimental probe {eid} uses a {mat} shield rated at {val} gigapascals, assembled in {city}."
        query = f"What pressure rating in gigapascals does {eid} have?"
        facts.append(fact)
        cases.append(EvalCase("1_entity_id", fact, query, f"{val}"))

    # Regime 2: 100 Paraphrased / Morphological variants
    for i in range(100):
        eid = f"Vortex-{2000 + i}M"
        adj, noun = verbs_morph[i % len(verbs_morph)]
        temp = rng.randint(45, 890)
        fact = f"Alloy {eid} exhibits {adj} behavior below {temp} Kelvin in vacuum chambers."
        query = f"Below which Kelvin temperature does {eid} show {noun}?"
        facts.append(fact)
        cases.append(EvalCase("2_morphological", fact, query, f"{temp} Kelvin"))

    # Regime 3: 100 Multi-fact entities (20 entities x 5 facts each, querying 100 distinct facts)
    attrs = [
        ("orbital altitude", "orbits at an altitude of", "kilometers"),
        ("dry mass", "has a dry mass of", "kilograms"),
        ("solar output", "generates solar power of", "watts"),
        ("telemetry frequency", "transmits telemetry at", "megahertz"),
        ("mission duration", "is scheduled to operate for", "months"),
    ]
    for e_idx in range(20):
        eid = f"Halcyon-{300 + e_idx}"
        for a_idx, (q_attr, f_phrase, unit) in enumerate(attrs):
            val = rng.randint(100, 9999) + e_idx * 7 + a_idx
            fact = f"Spacecraft {eid} {f_phrase} {val} {unit} during nominal operations."
            query = f"What is the {q_attr} of spacecraft {eid}?"
            facts.append(fact)
            cases.append(EvalCase("3_multi_fact_entity", fact, query, f"{val} {unit}"))

    # Regime 4: 100 No-Entity-ID descriptive queries
    for i in range(100):
        eid = f"Observatory-{4000 + i}Q"
        flux = round(rng.uniform(1.01, 99.99), 3)
        band = f"band-{10 + (i % 40)}"
        city = cities[(i + 3) % len(cities)]
        fact = f"Station {eid} in {city} detected an anomalous {band} emission of {flux} jansky."
        query = f"Which station in {city} detected a {band} emission of {flux} jansky?"
        facts.append(fact)
        cases.append(EvalCase("4_no_entity_id", fact, query, eid))

    # Fill remaining background distractors up to total_facts
    domains = [
        ("Sector", "recorded flux of", "jansky at", "gigahertz in", "minutes"),
        ("Alloy", "exhibits hardness of", "vickers at", "Kelvin under", "bar"),
        ("Node", "routes packets at", "gbps with", "ms latency on", "threads"),
        ("Archive", "cataloged specimen", "dating from", "BCE near", "meters"),
    ]
    prefixes = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Sigma", "Omega", "Nova", "Vega"]
    remaining = max(0, total_facts - len(facts))
    for i in range(remaining):
        d_name, v1, v2, v3, unit = domains[i % len(domains)]
        p = prefixes[i % len(prefixes)]
        c = cities[(i // len(prefixes)) % len(cities)]
        n1 = rng.randint(10, 9999)
        n2 = round(rng.uniform(1.1, 850.9), 2)
        n3 = rng.randint(2, 5000)
        facts.append(f"Background {d_name}-{p}-{i:06d} {v1} {n1} {v2} {n2} {v3} {n3} {unit} ({c}).")

    rng.shuffle(facts)
    return facts, cases


def _fts5_query_expr(query_text: str) -> str:
    norm = normalize_text(query_text)
    toks = [t for t in _TOKEN_RE.findall(norm) if t not in STOPWORDS and len(t) > 1]
    if not toks:
        toks = _TOKEN_RE.findall(norm)
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(toks))


def eval_fts5(
    facts: list[str], cases: list[EvalCase], db_path: Path, max_df: int | None = None
) -> dict[str, object]:
    """BM25 with an OR of the query words; `max_df` skips words found in more facts than that."""
    t0 = time.perf_counter()
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE VIRTUAL TABLE facts_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2')")
    con.executemany("INSERT INTO facts_fts(text) VALUES (?)", ((f,) for f in facts))
    con.commit()
    build_s = time.perf_counter() - t0
    db_mb = db_path.stat().st_size / (1024 * 1024)

    df: dict[str, int] = {}
    if max_df is not None:
        con.execute("CREATE VIRTUAL TABLE temp.vocab USING fts5vocab(main, facts_fts, row)")
        df = dict(con.execute("SELECT term, doc FROM temp.vocab"))

    latencies_ms: list[float] = []
    by_regime: dict[str, list[tuple[bool, bool]]] = {}

    for c in cases:
        expr = _fts5_query_expr(c.query_text)
        if max_df is not None:
            # A hyphenated ID is a phrase, absent from the vocabulary, so it is always kept
            rare = [t for t in expr.split(" OR ") if df.get(t.strip('"'), 0) <= max_df]
            expr = " OR ".join(rare) or expr
        qt0 = time.perf_counter()
        rows = con.execute(
            "SELECT text FROM facts_fts WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT 3",
            (expr,),
        ).fetchall()
        latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
        texts = [r[0] for r in rows]
        r1 = bool(texts and c.needle.lower() in texts[0].lower())
        r3 = any(c.needle.lower() in t.lower() for t in texts)
        by_regime.setdefault(c.regime, []).append((r1, r3))

    con.close()
    return {
        "name": "SQLite FTS5 (BM25)" if max_df is None else f"FTS5, skipping terms in > {max_df} facts",
        "build_s": build_s,
        "disk_mb": db_mb,
        "ram_kb": 0.0,  # managed by SQLite page cache
        "avg_ms": float(np.mean(latencies_ms)),
        "p95_ms": float(np.percentile(latencies_ms, 95)),
        "avg_kb_read": 0.0,
        "avg_seeks": 0.0,
        "by_regime": by_regime,
    }


def eval_cortex(
    facts: list[str],
    cases: list[EvalCase],
    db_dir: Path,
) -> dict[str, object]:
    storage = CortexStorage(db_dir)
    stats = storage.build(facts)
    storage.load()

    latencies_ms: list[float] = []
    bytes_read: list[int] = []
    seeks: list[int] = []
    by_regime: dict[str, list[tuple[bool, bool]]] = {}

    for c in cases:
        qt0 = time.perf_counter()
        trace = storage.query(c.query_text, top_k=3)
        latencies_ms.append((time.perf_counter() - qt0) * 1000.0)
        bytes_read.append(trace.bytes_read)
        seeks.append(trace.hdd_seeks)

        r1 = bool(trace.facts and c.needle.lower() in trace.facts[0].text.lower())
        r3 = any(c.needle.lower() in f.text.lower() for f in trace.facts)
        by_regime.setdefault(c.regime, []).append((r1, r3))

    storage.close()
    return {
        "name": "CortexDrive",
        "build_s": float(stats["build_seconds"]),
        "disk_mb": float(stats["hdd_bin_bytes"]) / (1024 * 1024),
        "ram_kb": float(stats["ram_idx_bytes"]) / 1024,
        "avg_ms": float(np.mean(latencies_ms)),
        "p95_ms": float(np.percentile(latencies_ms, 95)),
        "avg_kb_read": float(np.mean(bytes_read)) / 1024.0,
        "avg_seeks": float(np.mean(seeks)),
        "by_regime": by_regime,
    }


def print_summary(results: list[dict[str, object]]) -> None:
    regimes = ["1_entity_id", "2_morphological", "3_multi_fact_entity", "4_no_entity_id"]

    t_overall = Table(title="Independent Evaluation (100,000 facts, 400 queries)")
    t_overall.add_column("System / Config", style="cyan")
    t_overall.add_column("Recall@1", style="green")
    t_overall.add_column("Recall@3", style="green")
    t_overall.add_column("Avg ms", style="yellow")
    t_overall.add_column("p95 ms", style="yellow")
    t_overall.add_column("Disk MB", style="magenta")
    t_overall.add_column("KB read/q", style="magenta")

    for res in results:
        all_pairs = [p for r in regimes for p in res["by_regime"][r]]
        r1 = 100.0 * sum(1 for a, _ in all_pairs if a) / len(all_pairs)
        r3 = 100.0 * sum(1 for _, b in all_pairs if b) / len(all_pairs)
        t_overall.add_row(
            str(res["name"]),
            f"{r1:.1f}%",
            f"{r3:.1f}%",
            f"{res['avg_ms']:.2f}",
            f"{res['p95_ms']:.2f}",
            f"{res['disk_mb']:.1f}",
            f"{res['avg_kb_read']:.2f}" if res["avg_kb_read"] > 0 else "n/a",
        )
    console.print(t_overall)

    t_reg = Table(title="Recall@1 / Recall@3 Breakdown by Query Regime (100 queries each)")
    t_reg.add_column("System / Config", style="cyan")
    for r in regimes:
        t_reg.add_column(r, style="green")

    for res in results:
        cols = [str(res["name"])]
        for r in regimes:
            pairs = res["by_regime"][r]
            r1 = 100.0 * sum(1 for a, _ in pairs if a) / len(pairs)
            r3 = 100.0 * sum(1 for _, b in pairs if b) / len(pairs)
            cols.append(f"{r1:.0f}% / {r3:.0f}%")
        t_reg.add_row(*cols)
    console.print(t_reg)


def main() -> None:
    console.print("[yellow]Generating 100,000 facts and 400 independent queries...[/]")
    facts, cases = build_independent_dataset(total_facts=100_000)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        results = [
            eval_fts5(facts, cases, tmp_dir / "fts5.db"),
            eval_fts5(facts, cases, tmp_dir / "fts5_rare.db", max_df=1000),
            eval_cortex(facts, cases, tmp_dir / "cortex"),
        ]
    print_summary(results)


if __name__ == "__main__":
    main()
