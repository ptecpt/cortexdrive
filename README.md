# CortexDrive

**Mathematical knowledge addressing for small local AI models.**

CortexDrive separates **intelligence** (a small local LLM, `qwen3.5:4b` by default) from **knowledge** (an external encyclopedia of atomic facts stored on disk).

Instead of memorizing facts in billions of parameters, or loading large indexes and long text chunks as classic RAG does, CortexDrive *computes* where a fact should live, reads a few kilobytes from that spot, and hands the model only one to three facts.

> **Status: research prototype.** The ideas are tested on small synthetic benchmarks. Read [Limitations](#limitations) before using it for anything that matters.

## How it works

```
question ──► MathCompass ──► Morton cell ──► disk seek + read ──► 1–3 facts ──► small LLM ──► answer
                                  ▲
                       Hippocampus (new facts: append-only log + RAM)
```

### 1. Math Compass (`cortex/compass.py`)

No vocabulary and no embedding model.

- Text is lowercased, stripped of accents and turned into weighted words, bigrams and character trigrams.
- Features are hashed with `xxhash` (CountSketch) into a 256-dimension unit vector.
- A fixed orthonormal projection maps the vector to 3 axes, interleaved into a **21-bit Morton (Z-order) code**: 2,097,152 cells.
- A 64-bit **SimHash** signature gives a cheap similarity filter.
- **Salient anchors** (IDs such as `Kepler-992b`, proper nouns) get their own cell, so a fact can be found directly by the entities it mentions.

### 2. Disk storage (`cortex/storage.py`)

| File | Role |
| --- | --- |
| `cortex.idx` | 32,768 macro-cell entries (offset, length, count): **512 KB in RAM**, whatever the number of facts. |
| `cortex.bin` | Facts sorted by Morton code. Each macro-cell starts with a 260-byte micro-table of contents followed by its micro-cells. |
| `hippocampus.wal` | Append-only log of newly learned facts, not yet consolidated. |

A record is `fact_id (u32) | simhash64 (u64) | text_len (u16) | int8 vector (256 B) | UTF-8 text`. Each fact is written to its own cell and to the cells of up to 3 anchors, which trades disk space for direct lookups.

A query probes up to 7 cells (anchor cells first, then spatial neighbors) and stops as soon as a fact scores at least `0.52`. The score is `0.55 · cosine + 0.15 · SimHash similarity + 0.30 · token overlap`.

### 3. Intelligence (`cortex/intelligence.py`, `cortex/engine.py`)

The LLM runs locally through [Ollama](https://ollama.com) and is only used to reason and phrase answers.

- **Direct (1-hop):** retrieve facts, answer from those facts only.
- **Iterative (multi-hop):** the model replies `SEEK: <entity>` or `ANSWER: <answer>`. Each `SEEK` jumps to another disk cell. Already visited cells and anchors are blocked so the loop does not circle.

### 4. Learning, sleeping and forgetting

- **Hippocampus:** `learn()` appends a fact to `hippocampus.wal` and indexes it in RAM. `cortex.bin` is not touched.
- **Sleep cycle:** `sleep()` merges the log into `cortex.bin` in one sequential pass and replaces the files.
- **Forgetting:** during sleep, an older fact is deleted if it shares a salient anchor with a new fact, their SimHash signatures differ in 25 bits or fewer, and it sits in a cell the new fact is written to.

## Requirements

- Python 3.10 or newer
- [Ollama](https://ollama.com) running locally, with the model pulled (not needed for `--no-llm`)
- About 200 MB of free disk space for the 100,000-fact demo

Developed on Windows 11 with Python 3.13. Linux and macOS have not been tested.

## Install

```bash
git clone <repository-url> cortexdrive
cd cortexdrive
pip install -r requirements.txt
ollama pull qwen3.5:4b
```

## Quick start

Build the demo database first. This writes `data/` and **overwrites any database already there**.

```bash
python benchmark.py                 # 100,000 facts + retrieval test + LLM comparison
python benchmark.py --no-llm        # same, without the LLM
python benchmark.py --facts 200000 --db-dir /path/on/another/disk
```

Then ask questions:

```bash
python cli.py                       # direct mode
python cli.py --iterative           # multi-hop mode
python cli.py --db-dir <dir> --model <ollama-model>
```

| CLI command | Effect |
| --- | --- |
| `/learn <fact>` | Store a new fact in the Hippocampus |
| `/sleep` | Consolidate the Hippocampus into `cortex.bin` |
| `/multi` | Toggle direct / iterative mode |
| `exit` | Quit |

### Use it from Python

```python
from cortex.engine import CortexEngine

engine = CortexEngine("my_db")
engine.build_knowledge(["The Boreal-9 laboratory is located in Zurich."])  # overwrites my_db
engine.load()
print(engine.ask("Where is the Boreal-9 laboratory?").answer)

engine.learn("The Lusosat-9 satellite uses a krypton plasma thruster.")
engine.sleep()
engine.close()
```

## Tests

These are end-to-end scripts, not `pytest` tests. They need Ollama, use `data_multihop/`, and must run **in this order**:

```bash
python test_multihop.py      # builds data_multihop/, compares 1-hop and multi-hop
python test_hippocampus.py   # append-only learning and WAL reload
python test_sleep.py         # consolidation into cortex.bin
python test_forgetting.py    # replacement of an outdated fact
```

## Results

One run on 100,000 synthetic facts with `qwen3.5:4b`.

| Retrieval | Value |
| --- | --- |
| Recall@1 / Recall@3 | 8/8 / 8/8 |
| Seeks per question | 1.00 |
| Data read per question | 3.60 KB of 161 MB |
| Math Compass latency | about 0.4 ms |
| Seek + read latency | below 0.2 ms (SSD, warm OS cache) |
| RAM index | 512 KB |

| Answer accuracy | Model alone | Model + CortexDrive |
| --- | --- | --- |
| 8 questions about invented facts | 0/8 | 8/8 |
| 3 two-hop questions | n/a | 0/3 direct, 3/3 iterative |

How to read these numbers:

- The facts are **invented on purpose**, so the model alone cannot know them. This measures retrieval and grounding, not general knowledge.
- The question sets are tiny and were used while tuning the system.
- Answers are checked by substring match, and LLM output can vary between runs and model versions.
- Timings come from an **NVMe SSD with a warm cache**. Cold-seek performance on a mechanical HDD, the design target, has not been measured yet.

## Limitations

- **Lexical, not semantic.** Hashing matches words, subwords and names. It does not know synonyms, paraphrases or translations: ask in the language the facts are written in.
- **Forgetting can delete valid facts.** The replacement rule cannot tell an update from a different fact about the same entity, or from a similarly worded fact about a different one. In the test sequence, learning about `Lusosat-10` also removes the `Lusosat-9` fact. Deletion is permanent, so keep your source facts.
- **New facts are not checked against each other.** Two contradicting facts consolidated in the same sleep cycle are both kept.
- **Not crash-safe or concurrent.** `cortex.bin` and `cortex.idx` are replaced one after the other, and only a single process should use a database.
- **Disk usage.** Anchor copies make `cortex.bin` several times larger than the raw text (about 1.6 KB per fact in the demo).
- **Multi-hop depends on the model.** A small model can pick a poor `SEEK` query and answer "not found" even when the facts exist.
- Facts longer than 65,535 UTF-8 bytes are truncated.

## Troubleshooting

- `UnicodeEncodeError` on Windows when output is redirected or in a legacy console: set UTF-8 mode first with `$env:PYTHONUTF8 = "1"` (PowerShell).
- `CortexDrive database not found`: run `python benchmark.py --no-llm` first.
- `Invalid cortex.idx magic header`: the database comes from an older format; rebuild it.

## Roadmap

- Benchmark 1,000,000+ facts on a physical HDD with a cold cache
- Load a real encyclopedia (for example Wikipedia or Wikidata atomic facts)
- Evaluate Zstandard compression per Morton cell
- Safer conflict detection for the sleep cycle

## License

[Apache License 2.0](LICENSE). Dependencies and the language model you run with Ollama have their own licenses.
