"""Checks for the engine that need no model: the archive is real, the model replies are scripted."""

import json
import tempfile
from pathlib import Path

import httpx
import ollama

from cortex.engine import NOT_FOUND, TOO_LONG, CortexEngine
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

    nothing = '{"operation": "none", "items": []}'

    def found(ok, text=""):
        return json.dumps({"found": ok, "answer": text})

    # The planner guard is on: a FINAL that is not in the paragraphs gets the planner asked again
    engine.llm = Fake("SEARCH: Where was Ana born?", found(True, "Porto"), "FINAL: x", "FINAL: Porto", nothing,
                      found(True, "Porto"))
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.sources, res.llm_calls) == ("Porto", ["Ana was born in Porto."], 6)

    # The paragraphs do not give it: not found, no sources
    engine.llm = Fake("SEARCH: Ana", found(False), "FINAL: x", "FINAL: x", "FINAL: x", nothing, found(False))
    res = engine.ask("Does Ana have a gym?")
    assert (res.answer, res.sources, res.citations) == (NOT_FOUND, [], []), res

    # No word of the question in the archive: the planner may still find it with other words
    engine.llm = Fake("SEARCH: Ana born", found(True, "Porto"), "FINAL: Porto", nothing, found(True, "Porto"))
    res = engine.ask("Qual é a terra natal dela?")
    assert (res.answer, res.sources) == ("Porto", ["Ana was born in Porto."]), res

    # Nothing read by any search: not found, whatever the model wrote
    engine.llm = Fake("SEARCH: x", found(True, "12"), "FINAL: 12", "FINAL: 12", "FINAL: 12")
    res = engine.ask("Zebra quantum?")
    assert (res.answer, res.sources, res.unread) == (NOT_FOUND, [], False), res

    # build_knowledge replaces everything and skips blank lines; learn appends after it
    assert engine.build_knowledge(["Rui lives in Faro.", "  ", "Eva lives in Braga."]) == 2
    engine.learn("Ivo lives in Beja.")
    assert engine.count() == 3
    engine.close()

    # The engine's archive also matches other forms of a word; the evaluation's does not
    forms = FtsArchive(Path(tmp) / "forms.db", prefixes=True)
    forms.build(["Descontos especiais.", "A equipa é chefiada por Rita.", "Casa azul."])
    assert [i for i, _ in forms.search("desconto")] == [0] and [i for i, _ in forms.search("chefia")] == [1]
    assert [i for i, _ in forms.search("orçamentos casas")] == [2]
    forms.close()
    plain = FtsArchive(Path(tmp) / "forms.db")
    assert plain.search("desconto") == []
    plain.close()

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

    # A line that may not fit beside others is announced; it is still stored whole
    with cli.console.capture() as said:
        cli.warn_long(["short fact"])
    assert said.get() == ""
    with cli.console.capture() as said:
        cli.warn_long(["palavra " * 200, "short fact"])
    assert said.get().startswith("1 fact(s)")

class Refuses(Fake):
    """Ollama refusing a call."""

    def __init__(self, status, message):
        super().__init__()
        self.error = ollama.ResponseError(message, status)

    def __call__(self, system, user, **kw):
        raise self.error


with tempfile.TemporaryDirectory() as tmp:
    engine = CortexEngine(Path(tmp) / "long.db")
    engine.learn("Ana was born in Porto.")
    # A prompt over num_ctx is answered, not raised, by both ways of asking
    for ask in (engine.ask, engine.ask_routed):
        engine.llm = Refuses(400, '{"error":"the prompt is longer than the context length currently available"}')
        res = ask("Where was Ana born?")
        assert (res.answer, res.sources, res.citations, res.unread) == (TOO_LONG, [], [], False), res
    engine.llm = Refuses(400, '{"error":"request (7012 tokens) exceeds the available context size (6144 tokens)"}')
    assert engine.ask("Where was Ana born?").answer == TOO_LONG
    # Any other refusal still raises
    for status, message in ((404, "model not found"), (400, "invalid format")):
        engine.llm = Refuses(status, message)
        try:
            engine.ask("Where was Ana born?")
        except ollama.ResponseError:
            pass
        else:
            raise AssertionError(message)
    engine.close()

# Every chat request, streamed or not, asks Ollama to refuse an oversized prompt rather than cut it
client, sent = ollama.chat.__self__, []
reply = {"model": "m", "message": {"role": "assistant", "content": "ok"}, "done": True}
real, client._client = client._client, httpx.Client(
    base_url="http://test", transport=httpx.MockTransport(
        lambda request: sent.append(json.loads(request.content)) or httpx.Response(200, json=reply)))
try:
    ollama.chat(model="m", messages=[])
    list(ollama.chat(model="m", messages=[], stream=True))
finally:
    client._client = real
assert [body["truncate"] for body in sent] == [False, False], sent

print("test_engine_unit: OK")
