# CortexDrive

**A small local model that reasons over knowledge kept on disk.**

CortexDrive separates **intelligence** (a small local LLM, `qwen3.5:4b` by default) from **knowledge** (facts or paragraphs in a SQLite FTS5 database). The model searches in steps, reads what it finds, and code does the date comparisons and arithmetic.

> **Status: research prototype.** Read [Limitations](#limitations) before using it for anything that matters.

## Quick start

You need [Python](https://www.python.org) 3.10 or newer (with SQLite built with FTS5, as the python.org builds are), [Git](https://git-scm.com) and [Ollama](https://ollama.com) running locally. Get the code:

```bash
git clone https://github.com/ptecpt/cortexdrive
cd cortexdrive
```

Then three commands.

**1. Install** the dependencies:

```bash
pip install -r requirements.txt
```

**2. Download the model** (once):

```bash
ollama pull qwen3.5:4b
```

**3. Load documents and ask questions:**

```bash
python cli.py --load examples/facts.txt
```

This stores the example facts and opens a prompt. Type a question, for instance `In which region was the husband of Ana Silva born?`. The answer comes with the sources it was read from.

### Your own documents

`--load` takes a plain UTF-8 text file with **one fact or paragraph per line**. PDF and other formats are not read directly.

```bash
python cli.py --load my_notes.txt --replace   # replace what is stored
python cli.py                                 # later sessions: just ask
python cli.py --db other.db --model <ollama-model>
python cli.py --router                         # experimental, see below
```

The database is `data/cortex.db` unless you pass `--db`. `--load` refuses to overwrite a database that already has facts unless you add `--replace`. At the prompt, `/learn <fact>` stores a new fact at once and `exit` quits.

With `--router` the model first picks a path: writing, translating and chat are answered directly (streamed, without the knowledge base); a one-fact question takes one search and one call; anything else takes an experimental multi-step path that can answer "not found". It is off by default and measured only on small hand-written sets ([design and results, in Portuguese](docs/design/2026-12-04-router-design.md)). From Python: `engine.ask_routed(question)`.

### Use it from Python

```python
from cortex.engine import CortexEngine

engine = CortexEngine("knowledge.db")
engine.build_knowledge(["Ana was born in Porto.", "Porto is a city in Portugal."])  # replaces the content
engine.learn("Rui was born in Faro.")
response = engine.ask("In which country was Ana born?")
print(response.answer, response.sources)
engine.close()
```

## How it works

```
question ─► search ─► partial answer ─► next search ... ─► all paragraphs found
                                                              │
                              code compares dates / does sums │ otherwise the model answers
                                                              ▼
                                                            answer + sources
```

| File | Role |
| --- | --- |
| `cortex/fts.py` | The archive: SQLite FTS5 with BM25 ranking. |
| `cortex/reasoning.py` | The reasoning configurations; the engine uses `combined` with the planner guard. |
| `cortex/engine.py` | `CortexEngine`: load knowledge, learn, ask. |
| `cortex/production.py` | Experimental path without language rules, able to abstain. Used only by the router. |
| `cortex/router.py` | Experimental: picks a creative, one-search or multi-step path (`--router`). |

An earlier version had its own on-disk format (cell addressing by salient words). It was not clearly better than SQLite and used about eleven times more disk, so it was removed; it remains in the git history.

## Tests

No Ollama needed:

```bash
python test_engine_unit.py
python test_reasoning_unit.py
python test_production_unit.py
python test_router_unit.py
```

Developed on Windows 11 with Python 3.13. Linux and macOS have not been tested.

## Limitations

- **It can invent.** "Not found" is returned only when the search finds nothing at all for the question. Otherwise the prompts make the model answer, so a question your knowledge does not cover still gets a confident-looking reply. Check the sources.
- **Context window of 6,144 tokens** (`CortexEngine(..., num_ctx=...)`). Ollama silently cuts a longer prompt, which matters if your paragraphs are much longer than a few hundred words.
- **Lexical search, not semantic.** Synonyms, paraphrases and translations are not understood. This is the main limit in the evaluation.
- **Prompts and measurements are in English.** The planner guard also recognises some Portuguese phrases, but no language other than English has been measured.
- **Answers are short** (a name, a date, yes or no), not explanations.
- **No updates or forgetting.** `/learn` only adds; contradicting facts are all kept.
- Even with the right paragraphs, the 4B model misses a large share of multi-step questions.

## Benchmarks

This section is the evidence behind the design; you do not need it to use CortexDrive.

### Configurations

300 held-out questions per dataset, `qwen3.5:4b`, exact match. Full report (in Portuguese): [docs/parte-c-resultados.md](docs/parte-c-resultados.md).

| Configuration | MuSiQue | 2WikiMultihopQA | Median s/question |
| --- | --- | --- | --- |
| One search, one answer | 14.0% | 36.3% | 0.7 – 0.8 |
| `combined` (the engine before 2026-12-04) | 17.0% | 52.7% | 6.7 – 6.8 |
| Same model given the right paragraphs | 55.3% | 63.0% | 0.5 |

On MuSiQue the difference between one search and `combined` could be chance (p = 0.26). To rerun the evaluation, download the two datasets named in the report into `data/` and use `eval_reasoning.py`. The numbers above are reproduced at commit `ea24f62`; the code has changed since.

### Planner guard (used by the engine)

The engine runs `combined` with a guard that stops the model from answering before it has looked everything up. Validated on 1,000 questions not used before, with the success criteria fixed in advance (`num_ctx` 8192, exact match):

| | MuSiQue (600) | 2WikiMultihopQA (400) |
| --- | --- | --- |
| `combined` | 109 | 221 |
| With the guard | 138 | 221 |
| Median s/question, without → with | 6.7 → 8.8 | 6.5 → 7.2 |

The gain on MuSiQue is significant (McNemar p = 0.0003); on 2WikiMultihopQA there is none. These are different questions from the table above, so the two tables cannot be compared. Details, in Portuguese: [design and results](docs/design/2026-12-04-planeador-design.md).

## License

[Apache License 2.0](LICENSE). Dependencies and the language model you run with Ollama have their own licenses.
