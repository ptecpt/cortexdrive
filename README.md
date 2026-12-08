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

**3. Index your documents and ask:**

```bash
python cli.py --index path/to/your/notes
```

This reads every `.md`, `.txt`, `.docx` and `.pdf` file in the folder (an Obsidian vault works) and opens a prompt. Under each answer come the excerpts the model read, with the file and the section or page:

```text
Question> What is the budget of project Heron?
Answer: 55000 euros
Excerpts read (not proof of the answer):
  - [projects/heron.md § Project Heron > Budget] The approved amount is 55000 euros ...
```

Questions can be asked in other languages too, for instance `Qual é o orçamento do projeto Alvorada?`, but the search matches words: ask in the language your documents are written in. Only English and Portuguese have been tried.

### Memory: turn off Ollama's prompt cache (recommended)

By default the model server inside Ollama keeps a cache of past prompts that can grow to 8 GB of RAM. CortexDrive gains nothing from it: in one measurement (Windows, Ollama 0.40.21, `qwen3.5:4b` without its image encoder, 229 calls) the server's private memory ended at 11.9 GB with the cache and 3.7 GB without it, with identical outputs and no slowdown. To turn it off, set the environment variable `LLAMA_ARG_CACHE_RAM=0` for Ollama and restart Ollama. On Windows (PowerShell), then quit Ollama from the tray icon and open it again:

```powershell
[Environment]::SetEnvironmentVariable('LLAMA_ARG_CACHE_RAM','0','User')
```

It applies to every model you run with Ollama (and to other `llama.cpp` programs of your user).

### Browser and OpenAI-compatible API

```bash
python server.py
```

Open <http://127.0.0.1:8710> for a page that shows the answer, the path taken, the time and the excerpts read. Programs that speak the OpenAI API can use `http://127.0.0.1:8710/v1` with any API key:

| Model | What it does |
| --- | --- |
| `cortexdrive` | The router, as `cli.py` does ([see below](#the-router)). Only this one streams, and only for writing requests. |
| `cortexdrive-documents` | Always answers from your documents, as `cli.py --no-router` does. |

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8710/v1", api_key="unused")
reply = client.chat.completions.create(model="cortexdrive", messages=[{"role": "user", "content": "Who leads project Heron?"}])
print(reply.choices[0].message.content)
```

The full API reference is served at <http://127.0.0.1:8710/docs> ([source](cortex/docs.html)).

Only the last user message is used: there is no conversation memory. The server listens on this computer only, has no password, and refuses requests from other web pages; clients that run inside a page of another origin, or in a container, are therefore refused too.

### Keeping documents up to date

```bash
python cli.py --index path/to/your/notes   # again, after editing: only what changed is redone
python cli.py                              # later sessions: just ask
python cli.py --db other.db --model <ollama-model>
python cli.py --no-router                  # always answer from the documents, see below
python cli.py --load facts.txt             # one fact per line, instead of a folder
```

Running `--index` again redoes only the files whose content changed and removes the deleted ones. A file that cannot be read keeps its previous version and is listed. If the folder is missing or has no documents, nothing is removed. One database indexes one folder. Hidden files and folders, and files over 20 MB, are not read.

The database is `data/cortex.db` unless you pass `--db`. `--load` refuses to overwrite a database that already has facts unless you add `--replace`, which also forgets the indexed folder. At the prompt, `/learn <fact>` stores a new fact at once and `exit` quits.

#### The router

By default the model first picks a path: writing, translating and chat are written from what your documents give for the request (streamed); a one-fact question takes one search and one call; anything else takes the multi-step path. `--no-router` skips the choice and always takes the multi-step path ([design and results, in Portuguese](docs/design/2026-12-04-router-design.md)). From Python: `engine.ask_routed(question)` uses the router, `engine.ask(question)` does not.

The web page has three checkboxes, also accepted by the `cortexdrive` model as boolean fields of the request:

| Field | Default | What it does |
| --- | --- | --- |
| `documents` | on | Read your documents. Off: the model answers from its own memory. |
| `web` | off | Also search DuckDuckGo. **Your question is sent to it**; nothing from your documents is. No account or key. A factual question goes there only when your documents did not answer it and the model judges that a public page could know it (not for your own company, colleagues or projects). |
| `think` | off | The model reasons before answering. Slower; the answer is written text rather than a short fact. |

### Use it from Python

```python
from cortex.engine import CortexEngine

engine = CortexEngine("knowledge.db")
engine.build_knowledge(["Ana was born in Porto.", "Porto is a city in Portugal."])  # replaces the content
engine.learn("Rui was born in Faro.")
response = engine.ask("In which country was Ana born?")
print(response.answer, response.sources)
# a folder of documents: engine.index("path/to/notes"), then response.excerpts() gives (citation, excerpt) pairs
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
| `cortex/ingest.py` | Reads a folder of documents into short chunks and remembers where each came from. |
| `server.py`, `cortex/web.html` | The local API and its web page. |
| `cortex/reasoning.py` | The model client and the planner prompts. |
| `cortex/engine.py` | `CortexEngine`: load knowledge, learn, ask. |
| `cortex/production.py` | The engine's multi-step path: no language rules, able to answer "not found". |
| `cortex/router.py` | Picks a creative, one-search or multi-step path. |
| `cortex/websearch.py` | The optional DuckDuckGo search. |

An earlier version had its own on-disk format (cell addressing by salient words). It was not clearly better than SQLite and used about eleven times more disk, so it was removed; it remains in the git history.

## Tests

No Ollama needed:

```bash
python test_engine_unit.py
python test_reasoning_unit.py
python test_production_unit.py
python test_router_unit.py
python test_ingest_unit.py
python test_server_unit.py
```

Developed on Windows 11 with Python 3.13. Linux and macOS have not been tested.

## Limitations

- **It can still be wrong.** The model is asked to answer "not found" when what it read does not give the answer, but it can misread, invent, or answer with a step on the way (a job title where a name was wanted). Check the sources.
- **Written answers are less reliable than short ones.** Requests such as "summarise the notes" read only the few excerpts the words of the request find, not whole files, and the model can still add things of its own or use an outdated document (documents whose title or headings say they are revoked or replaced are left out, when the model notices it). Web results are worse: only short snippets are read, and what some other company's page says can be given as if it were about yours.
- **Context window of 6,144 tokens** (`CortexEngine(..., num_ctx=...)`). When what has to be read does not fit, the answer is "The text is too long for the model" instead of a guess from a cut text. This matters if your paragraphs are much longer than a few hundred words; `cli.py` warns about such lines in `--load` and `/learn`.
- **The size of document chunks is estimated**, and the estimate is too low for emoji-heavy text, mathematical symbols and some scripts (Ethiopic and Tibetan were measured): such documents can give the "too long" answer or a cut reply.
- **Lexical search, not semantic.** Words of five letters or more also match without their last two letters (plurals, verb endings), but synonyms, paraphrases and translations are not understood. This was the main limit in the evaluation.
- **No word lists.** The search treats every word of every language alike, so it slows down on large archives: on synthetic text, about 1 ms per search with 1,000 excerpts and 124 ms with 100,000.
- **Documents are cut into short chunks** (about 80 words) so that they fit the context window; a fact can be separated from what it is about. Lines from `--load` and `/learn` are not cut.
- **The model rewrites the searches, sometimes into English.** Your own question is always searched too, a search that finds nothing is replaced by it, and the answer is "not found" if nothing was read at all.
- **Scanned PDFs are not read** (no OCR), and columns and tables in PDFs often come out badly.
- **Prompts and measurements are in English.** No language other than English has been measured on a benchmark.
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

On MuSiQue the difference between one search and `combined` could be chance (p = 0.26). The evaluation code is no longer in the repository: its rules used fixed English and Portuguese words. The numbers above are reproduced at commit `ea24f62`; the last commit with the evaluation code is `6b18744`.

### Planner guard (used by the engine)

The engine runs `combined` with a guard that stops the model from answering before it has looked everything up. Validated on 1,000 questions not used before, with the success criteria fixed in advance (`num_ctx` 8192, exact match):

| | MuSiQue (600) | 2WikiMultihopQA (400) |
| --- | --- | --- |
| `combined` | 109 | 221 |
| With the guard | 138 | 221 |
| Median s/question, without → with | 6.7 → 8.8 | 6.5 → 7.2 |

The gain on MuSiQue is significant (McNemar p = 0.0003); on 2WikiMultihopQA there is none. These are different questions from the table above, so the two tables cannot be compared. Details, in Portuguese: [design and results](docs/design/2026-12-04-planeador-design.md).

### Final validation

**These numbers are from version 1.0**, whose multi-step mode (then the default) was forced to answer and whose search matched exact words only. Both modes now take the path that can answer "not found", and the benchmark has not been run again: expect fewer exact matches there, where "not found" always counts as wrong. The router became the default after short checks only, not after a new benchmark.

**Run with `qwen3.5:4b-text` (the same model without its image encoder), not with the default `qwen3.5:4b`,** so these numbers do not directly validate the default. Ollama 0.40.21, `num_ctx` 6144, prompt cache off (`LLAMA_ARG_CACHE_RAM=0`, [see above](#memory-turn-off-ollamas-prompt-cache-recommended)), criteria fixed in advance.

| 600 MuSiQue questions not used before | Multi-step (default then) | Router (default now) |
| --- | --- | --- |
| Right (exact match) | 165 | 121 |
| Median s/question | 8.3 | 11.8 |
| Questions where a model reply hit its output limit | 1 | 2 |

- The router path failed its criteria for accuracy, time and routing (12 of 40 simple queries took the multi-step path). It abstained in 30 of 30 invented cases where the entity is there but the fact is not; the default did in 11.
- The default failed the "no cut replies" criterion with that 1 question.
- Not run: the 2WikiMultihopQA half. The run was stopped after MuSiQue, a choice made after seeing partial results.
- A clean install from a local clone, with the default `qwen3.5:4b` already downloaded, worked in 41 s (Windows).
- The document test (right excerpt read in 14 of 15 questions) used generated documents with simple layouts, not real ones.

Everything measured, and the other departures from the plan, in Portuguese: [design and results](docs/design/2026-12-05-fecho-design.md).

## License

[Apache License 2.0](LICENSE). The PTec name and logo and the embedded Oxanium font are not covered by it: see [NOTICE](NOTICE). Dependencies and the language model you run with Ollama have their own licenses.
