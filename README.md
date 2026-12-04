# CortexDrive

**A small local model that reasons over knowledge kept on disk.**

CortexDrive separates **intelligence** (a small local LLM, `qwen3.5:4b` by default) from **knowledge** (facts or paragraphs in a SQLite FTS5 database). The model searches in steps, reads what it finds, and code does the date comparisons and arithmetic.

> **Status: research prototype.** Read [Limitations](#limitations) before using it for anything that matters.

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
| `cortex/reasoning.py` | The reasoning configurations; the engine uses `combined`. |
| `cortex/engine.py` | `CortexEngine`: load knowledge, learn, ask. |

An earlier version had its own on-disk format (cell addressing by salient words). It was not clearly better than SQLite and used about eleven times more disk, so it was removed; it remains in the git history.

## Requirements

- Python 3.10 or newer, with SQLite built with FTS5 (the python.org builds are)
- [Ollama](https://ollama.com) running locally, with the model pulled

Developed on Windows 11 with Python 3.13. Linux and macOS have not been tested.

## Install

```bash
git clone <repository-url> cortexdrive
cd cortexdrive
pip install -r requirements.txt
ollama pull qwen3.5:4b
```

## Quick start

Put one fact or paragraph per line in a text file, then:

```bash
python cli.py --load facts.txt      # stores them in data/cortex.db and starts asking
python cli.py                       # later sessions
python cli.py --db <file> --model <ollama-model>
```

`--load` refuses to overwrite a database that already has facts unless you add `--replace`. At the prompt, `/learn <fact>` stores a new fact at once and `exit` quits.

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

## Tests

No Ollama needed:

```bash
python test_engine_unit.py
python test_reasoning_unit.py
```

## Results

300 held-out questions per dataset, `qwen3.5:4b`, exact match. Full report (in Portuguese): [docs/parte-c-resultados.md](docs/parte-c-resultados.md).

| Configuration | MuSiQue | 2WikiMultihopQA | Median s/question |
| --- | --- | --- | --- |
| One search, one answer | 14.0% | 36.3% | 0.7 – 0.8 |
| `combined` (the engine before 2026-12-04) | 17.0% | 52.7% | 6.7 – 6.8 |
| Same model given the right paragraphs | 55.3% | 63.0% | 0.5 |

The engine now runs `combined` with a planner guard, validated on other questions (in Portuguese: [design and results](docs/superpowers/specs/2026-12-04-planeador-design.md)).

On MuSiQue the difference between one search and `combined` could be chance (p = 0.26). To rerun the evaluation, download the two datasets named in the report into `data/` and use `eval_reasoning.py`. The numbers above are reproduced at commit `ea24f62`; the code has changed since.

## Limitations

- **It can invent.** "Not found" is returned only when the search finds nothing at all for the question. Otherwise the prompts make the model answer, so a question your knowledge does not cover still gets a confident-looking reply. Check the sources.
- **Context window of 6,144 tokens** (`CortexEngine(..., num_ctx=...)`). Ollama silently cuts a longer prompt, which matters if your paragraphs are much longer than a few hundred words.
- **Lexical search, not semantic.** Synonyms, paraphrases and translations are not understood. This is the main limit in the evaluation.
- **Prompts and measurements are in English.** Other languages have not been tested.
- **Answers are short** (a name, a date, yes or no), not explanations.
- **No updates or forgetting.** `/learn` only adds; contradicting facts are all kept.
- Even with the right paragraphs, the 4B model misses a large share of multi-step questions.

## License

[Apache License 2.0](LICENSE). Dependencies and the language model you run with Ollama have their own licenses.
