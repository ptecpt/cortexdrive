"""Checks for the search and the model client; no model needed."""

import tempfile
from pathlib import Path
from types import SimpleNamespace

import ollama

from cortex.fts import FtsArchive
from cortex.reasoning import LLM

# FTS5 archive: accented names stay whole and rank first, no word list
with tempfile.TemporaryDirectory() as tmp:
    archive = FtsArchive(Path(tmp) / "a.db")
    archive.build(["Małgorzata Braunek was an actress.", "Faro is a city.", "Porto is a city."])
    assert archive.count() == 3
    assert archive.search("Who is Małgorzata?", 3)[0][0] == 0
    archive.max_df = 1
    assert [i for i, _ in archive.search("city of Faro", 3)] == [1]
    assert archive.search("???") == []
    archive.close()

# A thinking call that runs out of budget is made to answer from its unfinished reasoning
sent = []


def chat(model, messages, think, format, options):
    sent.append((think, messages[1]["content"]))
    message = SimpleNamespace(content="" if think else "Porto", thinking="Ana... wait" if think else None)
    return SimpleNamespace(message=message, done_reason="length" if think else "stop",
                           prompt_eval_count=10, eval_count=5)


real_chat, ollama.chat = ollama.chat, chat
llm = LLM()
assert llm("s", "q", think=True, num_predict=5) == "Porto"
assert llm.raw == ["<think>Ana... wait</think>", "", "Porto"]
assert llm.budget_hits == 1 and llm.calls == 2 and llm.output_tokens == 10 and not llm.truncated
assert sent[1][0] is False and "Ana... wait" in sent[1][1]
ollama.chat = real_chat

print("test_reasoning_unit: OK")
