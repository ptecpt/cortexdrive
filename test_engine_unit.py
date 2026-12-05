"""Checks for the engine that need no model: the archive is real, the model replies are scripted."""

import tempfile
from pathlib import Path

from cortex.engine import NOT_FOUND, CortexEngine
from cortex.fts import FtsArchive


class Fake:
    """Stands in for reasoning.LLM."""

    def __init__(self, *replies):
        self.queue = list(replies)
        self.calls = 0

    def reset(self):
        self.calls = 0

    def __call__(self, system, user, **kw):
        assert kw["num_ctx"] == 6144  # the engine's lighter context reaches every call
        self.calls += 1
        return self.queue.pop(0)


with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "sub" / "k.db"
    engine = CortexEngine(path)

    # Empty archive, no table yet: not found, the model is not called
    engine.llm = Fake()
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.sources, res.llm_calls, engine.count()) == (NOT_FOUND, [], 0, 0)

    # learn works on a new archive and is searchable at once; empty text is refused
    engine.learn("Ana was born in Porto.")
    assert engine.count() == 1
    try:
        engine.learn("   ")
    except ValueError:
        pass
    else:
        raise AssertionError("empty fact accepted")

    nothing = '{"operation": "none", "items": [], "answer": ""}'
    # The planner guard is on: a FINAL that is not in the paragraphs gets the planner asked again
    engine.llm = Fake("SEARCH: Where was Ana born?", "Porto", "FINAL: x", "FINAL: Porto", nothing, "Porto")
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.sources, res.llm_calls) == ("Porto", ["Ana was born in Porto."], 6)

    # A sub-search with no hits (here in another language) reads what the question itself finds
    engine.llm = Fake("SEARCH: Onde nasceu?", "Porto", "FINAL: Porto", nothing, "Porto")
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.sources) == ("Porto", ["Ana was born in Porto."]), res

    # Still nothing read: not found, whatever the model wrote
    real = engine.archive.search
    engine.archive.search = lambda query, k=5: real(query, k) if k == 1 else []
    engine.llm = Fake("SEARCH: x", "12", "FINAL: 12", "FINAL: 12", "FINAL: 12", nothing, "12")
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.sources, res.unread) == (NOT_FOUND, [], False), res
    engine.archive.search = real

    # No word of the question in the archive, or no words at all: not found without the model
    engine.llm = Fake()
    assert engine.ask("Zebra quantum?").answer == NOT_FOUND and engine.ask("???").answer == NOT_FOUND

    # build_knowledge replaces everything and skips blank lines; learn appends after it
    assert engine.build_knowledge(["Rui lives in Faro.", "  ", "Eva lives in Braga."]) == 2
    engine.learn("Ivo lives in Beja.")
    assert engine.count() == 3
    engine.close()

    # A build that fails half way keeps the previous content
    archive = FtsArchive(path)
    try:
        archive.build(["new text", object()])
    except Exception:
        pass
    else:
        raise AssertionError("bad row accepted")
    assert archive.count() == 3
    archive.close()

    # --load refuses to replace a non-empty archive without --replace
    import cli

    facts = Path(tmp) / "facts.txt"
    facts.write_text("Só um facto.\n", encoding="utf-8")
    engine = CortexEngine(path)
    try:
        cli.load_file(engine, facts, replace=False)
    except SystemExit:
        pass
    else:
        raise AssertionError("archive replaced without --replace")
    assert engine.count() == 3 and cli.load_file(engine, facts, replace=True) == 1
    engine.close()

print("test_engine_unit: OK")
