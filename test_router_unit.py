"""Checks for the router and the routed engine that need no model: replies are scripted."""

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from cortex import production, router
from cortex.engine import NOT_FOUND, CortexEngine
from cortex.reasoning import Context

# One letter in, (route, yes/no) out; anything else takes the deep path
for reply, expected in (("C", ("creative", False)), ("f", ("fact", False)), (" Y", ("fact", True)),
                        ("P", ("deep", False)), ("S", ("deep", True)), ("", ("deep", False)), ("?", ("deep", False))):
    seen = []
    assert router.classify("q", lambda *a, **kw: seen.append(kw) or reply) == expected, reply
    assert seen == [{"num_predict": 1, "presence_penalty": 0.0}]


def chat(**kw):
    # the sampling replaces the model's own: presence_penalty 1.5 at temperature 1 wrote invented words
    assert kw["stream"] and kw["options"] == {"num_ctx": 6144, "num_predict": router.CREATIVE_TOKENS,
                                              "temperature": 0.7, "top_p": 0.8, "top_k": 20, "presence_penalty": 0.0}
    return iter(SimpleNamespace(message=SimpleNamespace(content=c)) for c in ("O mar", "", " é azul.\n"))


pieces = []
assert router.creative("poema", "m", 6144, pieces.append, chat) == "O mar é azul." and pieces == ["O mar", " é azul.\n"]
assert router.creative("poema", "m", 6144, chat=chat) == "O mar é azul."


def found(ok, text=""):
    return json.dumps({"found": ok, "answer": text})


NOTHING = '{"operation": "none", "items": []}'


def run(route, yes_no, *replies):
    """((answer, path), searches)."""
    queue, asked = list(replies), []
    ctx = Context(lambda *a, **kw: queue.pop(0),
                  lambda q, k: asked.append(q) or [(1, "A Ana nasceu no Porto.")], [])
    got = router.answer("Onde nasceu a Ana?", ctx, route, yes_no)
    assert not queue, queue
    return got, len(asked)


# Fast path: one search, one call
assert run("fact", False, found(True, "Porto")) == (("Porto", "fact"), 1)
# A yes or no is accepted although it is not written in the paragraphs
assert run("fact", True, found(True, "yes")) == (("yes", "fact"), 1)
# Nothing found, or an open answer that is not written: the deep path takes over
deep = ("SEARCH: a", found(True, "Porto"), "FINAL: Porto", NOTHING, found(True, "Porto"))
for first in (found(False), found(True, "Lisboa")):
    assert run("fact", False, first, *deep) == (("Porto", "deep"), 3), first
assert run("deep", False, *deep) == (("Porto", "deep"), 2)
# Deep path, yes/no question: FINAL is taken at once; an open question gets the planner asked again
yes = ("SEARCH: a", found(True, "Porto"), "FINAL: yes", NOTHING, found(True, "yes"))
assert run("deep", True, *yes) == (("yes", "deep"), 2)
assert run("deep", False, "SEARCH: a", found(True, "Porto"), "FINAL: yes", "FINAL: yes", "FINAL: yes", NOTHING,
           found(False)) == ((None, "deep"), 2)
# ... but not right after a sub-question that found nothing
assert run("deep", True, "SEARCH: a", found(False), "FINAL: no", "SEARCH: b", found(True, "x"), "FINAL: no",
           NOTHING, found(True, "no")) == (("no", "deep"), 3)
assert production.answer.__defaults__ == (True, False)  # the router's flag is off unless given


class Fake:
    """Stands in for reasoning.LLM."""

    model = "m"

    def __init__(self, *replies):
        self.queue = list(replies)
        self.calls = 0

    def reset(self):
        self.calls = 0

    def __call__(self, system, user, **kw):
        assert kw["num_ctx"] == 6144  # a different context would reload the model
        self.calls += 1
        return self.queue.pop(0)


with tempfile.TemporaryDirectory() as tmp:
    engine = CortexEngine(Path(tmp) / "k.db")

    # Empty archive: a factual question is not found after the router alone, never answered from memory
    engine.llm = Fake("F")
    res = engine.ask_routed("Where was Ana born?")
    assert (res.answer, res.route, res.sources, res.llm_calls) == (NOT_FOUND, "fact", [], 1)

    # Creative: no search, even with an empty archive
    real, router.creative = router.creative, lambda q, model, num_ctx, on_text, **kw: on_text("la") or "la"
    engine.llm, pieces = Fake("C"), []
    res = engine.ask_routed("escreve um poema", pieces.append)
    assert (res.answer, res.route, res.llm_calls, pieces) == ("la", "creative", 2, ["la"])
    router.creative = real

    engine.learn("Ana was born in Porto.")
    engine.llm = Fake("F", found(True, "Porto"))
    res = engine.ask_routed("Where was Ana born?")
    assert (res.answer, res.route, res.sources, res.llm_calls) == ("Porto", "fact", ["Ana was born in Porto."], 2)
    # Abstention from the deep path: not found, no sources shown
    engine.llm = Fake("P", "SEARCH: Ana", found(False), "FINAL: x", "FINAL: x", "FINAL: x", NOTHING, found(False))
    res = engine.ask_routed("Where was Ana born?")
    assert (res.answer, res.sources, res.route) == (NOT_FOUND, [], "deep")
    # As in ask(): a sub-search that finds nothing is replaced by a search for the question
    engine.llm = Fake("P", "SEARCH: xyzzy", found(True, "Porto"), "FINAL: Porto", NOTHING, found(True, "Porto"))
    res = engine.ask_routed("Where was Ana born?")
    assert (res.answer, res.sources, res.route) == ("Porto", ["Ana was born in Porto."], "deep")
    # ask(): the same deep path, with no router call and no route
    engine.llm = Fake("SEARCH: Where was Ana born?", found(True, "Porto"), "FINAL: Porto", NOTHING,
                      found(True, "Porto"))
    res = engine.ask("Where was Ana born?")
    assert (res.answer, res.route, res.llm_calls) == ("Porto", "", 5)
    engine.close()

# The three options: what is searched and what reaches the writer
import io

from cortex import websearch
from cortex.engine import FROM_WEB

page = (b'<a rel="nofollow" href="https://duckduckgo.com/y.js?ad" class=\'result-link\'>ad</a>'
        b'<a rel="nofollow" href="https://a.pt/x" class=\'result-link\'>Ana  <b>Dias</b></a>'
        b'<td class=\'result-snippet\'> born in <b>Faro</b>\n </td>')
assert websearch.search("q", opener=lambda *a, **kw: io.BytesIO(page)) == [("https://a.pt/x", "Ana Dias\nborn in Faro")]
try:
    websearch.search("q", opener=lambda *a, **kw: io.BytesIO(b"<html>"))
except RuntimeError:
    pass
else:
    raise AssertionError("an empty or blocked page must not pass as an answer")

got = []
real_creative, router.creative = router.creative, lambda q, model, num_ctx, on_text, **kw: got.append(kw) or "texto"
real_search, websearch.search = websearch.search, lambda q: [("https://a.pt", "t\nweb")]
with tempfile.TemporaryDirectory() as tmp:
    engine = CortexEngine(Path(tmp) / "o.db")
    engine.learn("The Pardal router was installed by Rui.")
    engine.llm = Fake("C")
    res = engine.ask_routed("summarise the Pardal router")  # a writing request reads the documents
    assert res.sources and got[-1]["excerpts"] == res.sources and not res.unread, res
    res = engine.ask_routed("summarise the Pardal router", documents=False, think=True)
    assert res.unread and got[-1] == {"excerpts": [], "think": True}, res
    engine.llm = Fake("C")
    res = engine.ask_routed("Pardal router", web=True)
    assert res.route == "web" and res.citations[-1] == "https://a.pt" and "(web page) t\nweb" in got[-1]["excerpts"], res
    engine.llm = Fake("F", '{"answer": "Rui", "found": true}')  # the documents answer: nothing is sent to the web
    res = engine.ask_routed("Who installed the Pardal router?", web=True)
    assert (res.answer, res.route) == ("Rui", "fact") and not any(c.startswith("http") for c in res.citations), res
    engine.close()
# an excerpt marked as old is not given to the writer; the user's own matters are not searched on the web
assert router.outdated("q", ["a", "b"], lambda *a, **kw: '{"asks_old": false, "old": [2, 9]}') == {1}
for reply in ('{"asks_old": true, "old": [2]}', '{"asks_old": false, "old": [1, 2]}', "junk"):
    assert router.outdated("q", ["a", "b"], lambda *a, **kw: reply) == set(), reply
with tempfile.TemporaryDirectory() as tmp:
    engine = CortexEngine(Path(tmp) / "p.db")
    engine.llm = Fake("F", "O")
    res = engine.ask_routed("Does the company pay for a gym?", web=True)
    assert (res.answer, res.sources) == (NOT_FOUND, []), res
    engine.llm, pieces = Fake("F", "W"), []
    res = engine.ask_routed("What is the capital of Australia?", pieces.append, web=True)
    assert res.answer == FROM_WEB + "texto" and pieces == [FROM_WEB] and res.route == "web", res
    engine.close()
router.creative, websearch.search = real_creative, real_search

print("test_router_unit: OK")
