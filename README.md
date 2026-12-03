# CortexDrive

**Mathematical knowledge addressing for small local AI models.**

CortexDrive separates **intelligence** (a small local LLM, `qwen3.5:4b` by default) from **knowledge** (an external encyclopedia of atomic facts stored on disk).

Instead of memorizing facts in billions of parameters, or loading large indexes and long text chunks as classic RAG does, CortexDrive *computes* where a fact should live, reads a few kilobytes from that spot, and hands the model only one to three facts.

> **Status: research prototype.** The ideas are tested on small synthetic benchmarks. Read [Limitations](#limitations) before using it for anything that matters.

## How it works

```
question ──► salient anchors ──► cells ──► disk seek + read ──► 1–3 facts ──► small LLM ──► answer
                                   ▲
                        Hippocampus (new facts: append-only log + RAM)
```

### 1. Math Compass (`cortex/compass.py`)

No vocabulary and no embedding model.

- Text is lowercased, stripped of accents and turned into weighted words, bigrams and character trigrams.
- Features are hashed with `xxhash` (CountSketch) into a 256-dimension unit vector, with a 64-bit **SimHash** signature, used to score facts.
- **Salient anchors** (IDs such as `Kepler-992b`, proper nouns) are the address: each anchor maps to one of 2,097,152 cells.
- Facts are **not** placed by the meaning of the whole sentence. An earlier 3D projection of it found 0% of the facts on its own in the ablation (commit `337cb41`), so that copy was removed.

### 2. Disk storage (`cortex/storage.py`)

| File | Role |
| --- | --- |
| `cortex.idx` | 32,768 macro-cell entries (offset, length, count): **512 KB in RAM**, whatever the number of facts. |
| `cortex.bin` | Macro-cells, each with a 260-byte micro-table of contents followed by its micro-cells. |
| `cortex.hot` | Anchors found in more than 256 facts at build time. |
| `hippocampus.wal` | Append-only log of newly learned facts, not yet consolidated. |

A record is `fact_id (u32) | simhash64 (u64) | text_len (u16) | int8 vector (256 B) | UTF-8 text`.

- A fact is stored under up to 3 of its rarest anchors.
- A frequent anchor never gets a list of its own: it is only addressed **in pairs** (`capital` + `portugal`), up to 3 pairs per fact.
- A query probes up to 10 cells, rare anchors first, and stops as soon as a fact scores at least `0.52`. The score is `0.55 · cosine + 0.15 · SimHash similarity + 0.30 · token overlap`.
- The build counts anchors, partitions records into temporary files and sorts one partition at a time, so it does not hold the database in RAM.

### 3. Intelligence (`cortex/intelligence.py`, `cortex/engine.py`)

The LLM runs locally through [Ollama](https://ollama.com) and is only used to reason and phrase answers.

- **Direct (1-hop):** retrieve facts, answer from those facts only.
- **Iterative (multi-hop):** the model replies `SEEK: <entity>` or `ANSWER: <answer>`. Each `SEEK` jumps to another disk cell. Already visited cells and anchors are blocked so the loop does not circle.

### 4. Learning, sleeping and forgetting

- **Hippocampus:** `learn()` appends a fact to `hippocampus.wal` and indexes it in RAM. `cortex.bin` is not touched.
- **Sleep cycle:** `sleep()` rewrites only the macro-cells it touches, appending them to `cortex.bin`, then replaces `cortex.idx`. When dead space outweighs live data, the file is compacted.
- **Forgetting:** during sleep, an older fact is deleted when a new one shares its first anchor, their SimHash signatures differ in 24 bits or fewer, their cosine is at least 0.50 and their words overlap (Jaccard) at least 0.30.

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

Checks that do not need Ollama:

```bash
python test_forgetting_unit.py   # updates replace, different facts survive
python test_scale_unit.py        # frequent anchors, streaming build, IDs, incremental sleep
python eval_part_a.py            # 400 questions against SQLite FTS5
python eval_scale.py --facts 1000000 --work-dir <dir>   # Windows; needs psutil and several GB
```

End-to-end scripts that need Ollama, use `data_multihop/`, and must run **in this order**:

```bash
python test_multihop.py      # builds data_multihop/, compares 1-hop and multi-hop
python test_hippocampus.py   # append-only learning and WAL reload
python test_sleep.py         # consolidation into cortex.bin
python test_forgetting.py    # replacement of an outdated fact
```

## Results

Measured on 2026-12-03 on an NVMe SSD with `qwen3.5:4b`.

| 400 questions, synthetic facts | Recall@1 | Recall@3 | Avg ms | p95 ms | Disk |
| --- | --- | --- | --- | --- | --- |
| CortexDrive, 100k | 95.0% | 96.5% | 0.75 | 1.78 | 222 MB |
| SQLite FTS5 plain `OR`, 100k | 95.0% | 95.5% | 8.9 | 21 | 19 MB |
| SQLite FTS5 skipping frequent terms, 100k | 95.0% | 95.5% | 0.34 | 0.51 | 19 MB |
| CortexDrive, 1M | 95.0% | 96.5% | 0.88 | 1.98 | 1978 MB |
| SQLite FTS5 plain `OR`, 1M | 95.0% | 96.0% | 100 | 267 | 182 MB |
| SQLite FTS5 skipping frequent terms, 1M | 95.0% | 96.0% | 0.62 | 1.43 | 182 MB |

**CortexDrive is not clearly better than SQLite.** A plain FTS5 query that only drops terms found in more than 1,000 facts has the same Recall@1, is faster and is about eleven times smaller. CortexDrive's only edge here is Recall@3 (half a point).

| At 1M facts | Value |
| --- | --- |
| Build | 419 s, 597 MB peak RAM |
| Data read per question | 62.8 KB on average, 165 KB at most |
| Reads bypassing the Windows file cache | 1.77 ms average, 4.10 ms p95 |
| Sleep cycle, 100 new facts | 0.82 s, 93 MB appended |

| 100k demo, answer accuracy | Model alone | Model + CortexDrive |
| --- | --- | --- |
| 8 questions about invented facts | 0/8 | 8/8 |
| 3 two-hop questions | n/a | 1/3 direct, 3/3 iterative |

How to read these numbers:

- The facts are **invented on purpose** and follow a few templates. This measures retrieval and grounding, not general knowledge.
- The 8 and 3 question sets were used while tuning. Answers are checked by substring match, and LLM output varies between runs.
- The database is smaller than the machine's RAM, and a mechanical HDD was not measured.

## Limitations

- **Lexical, not semantic.** Anchors and hashing match words and names. Synonyms, paraphrases and translations are not understood: ask in the language the facts are written in.
- **No clear advantage in accuracy over SQLite FTS5.** On the synthetic evaluation CortexDrive matches its recall and answers faster, is slower than a tuned FTS5 query and uses about eleven times more disk.
- **A question with a single, very frequent entity finds nothing** (for example just `Portugal`). It needs a second word to form a pair.
- **Frequent anchors are fixed at build time.** Entities that only become frequent through `learn()` keep a growing list until the next build.
- **Forgetting is heuristic.** It can delete a valid fact or keep an outdated one. Deletion is permanent, so keep your source facts.
- **New facts are not checked against each other.** Two contradicting facts consolidated in the same sleep cycle are both kept.
- **Not concurrent, and only partly crash-safe.** A crash during compaction can corrupt a database, and only a single process should use one.
- **Format limits.** Fact IDs are 32-bit and a macro-cell is limited to 4 GB. Facts longer than 65,535 UTF-8 bytes are truncated.
- **Multi-hop depends on the model.** A small model can pick a poor `SEEK` query and answer "not found" even when the facts exist.
- Not tested on real encyclopedic data.
- Each sleep cycle appends whole macro-cells: at 1M facts, 100 new facts wrote 93 MB.

## Troubleshooting

- `UnicodeEncodeError` on Windows when output is redirected or in a legacy console: set UTF-8 mode first with `$env:PYTHONUTF8 = "1"` (PowerShell).
- `CortexDrive database not found`: run `python benchmark.py --no-llm` first.
- `Invalid cortex.idx magic header`: the database comes from an older format; rebuild it.

## Roadmap

- Load a real encyclopedia (for example Wikidata atomic facts) and handle synonyms
- Reduce disk usage (compression per cell)
- Cold-cache benchmark on a database larger than RAM, and later on a mechanical HDD

## License

[Apache License 2.0](LICENSE). Dependencies and the language model you run with Ollama have their own licenses.
