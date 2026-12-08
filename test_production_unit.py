"""Checks for the production path that need neither the model nor the datasets."""

import inspect
import json

from cortex import production
from cortex.production import answer, compute, written
from cortex.reasoning import Context


def d(year, month=None, day=None):
    return {"year": year, "month": month, "day": day}


def item(label, value=None, date=None, end_date=None, number=None):
    return {"label": label, "value": value, "date": date, "end_date": end_date, "number": number}


# Dates: structured parts only, partial dates and BC years work
films = [item("A", date=d(2003)), item("B", date=d(1932, 5))]
assert compute("earliest", films) == "B" and compute("latest", films) == "A"
assert compute("earliest", [item("A", date=d(-100, 7)), item("B", date=d(14))]) == "A"
lives = [item("A", date=d(1900), end_date=d(1990)), item("B", date=d(1950), end_date=d(1960))]
assert compute("longest_span", lives) == "A" and compute("shortest_span", lives) == "B"
# Missing, malformed or out of range: nothing is computed
for bad in (None, "1990", d(None, 3, 1), d(1990, 13), d(1990, 1, 32), d("1990"), d(True)):
    assert compute("earliest", [item("A", date=d(2000)), item("B", date=bad)]) is None, bad
assert compute("longest_span", [lives[0], item("B", date=d(1950))]) is None
assert compute("earliest", films[:1]) is None and compute("earliest", []) is None
assert compute("none", films) is None

# A tie at the end asked for is not decided by the labels' order
tied = [item("A", date=d(1973)), item("B", date=d(1973))]
assert compute("earliest", tied) is None and compute("latest", tied) is None
half = [item("A", date=d(1950)), item("B", date=d(1973)), item("C", date=d(1973))]
assert compute("earliest", half) == "A" and compute("latest", half) is None
assert compute("longest_span", [item("A", date=d(1900), end_date=d(1950)), item("B", date=d(1920), end_date=d(1970))]) is None
# ... but the same option listed twice is not a tie
assert compute("latest", [item("A", date=d(1973)), item("A", date=d(1973)), item("B", date=d(1900))]) == "A"

# Numbers are JSON numbers: no text is parsed
assert compute("difference", [item("a", number=7.5), item("b", number=6)]) == "1.5"
assert compute("sum", [item("a", number=1234567), item("b", number=1)]) == "1234568"
assert compute("difference", [item("a", number=0.3), item("b", number=0.1)]) == "0.2"
for bad in (None, "6", True):
    assert compute("sum", [item("a", number=1), item("b", number=bad)]) is None, bad

# same: normalised equality, any language; null or blank is missing
assert compute("same", [item("x", "Évora"), item("y", "evora ")]) == "yes"
assert compute("same", [item("x", "não"), item("y", "sim")]) == "no"
for bad in (None, "  "):
    assert compute("same", [item("x", "a"), item("y", bad)]) is None

# Literal check, no yes/no shortcut
paragraphs = [(0, "A Ana nasceu no Porto.")]
assert written("porto", paragraphs) and not written("Port", paragraphs)
assert not written("yes", paragraphs) and not written("sim", paragraphs) and not written("", paragraphs)


def search(query, k):
    return [(7, "A Ana nasceu no Porto.")]


def run(*replies, abstain=True, question="A, B, C, a, b, The Younger Son, Harbour?"):
    """(answer, number of searches, calls as (system, user, schema))."""
    queue, asked, calls = list(replies), [], []

    def llm(system, user, **kw):
        calls.append((system, user, kw.get("schema")))
        return queue.pop(0)

    ctx = Context(llm, lambda q, k: asked.append(q) or search(q, k), [])
    got = answer(question, ctx, abstain)
    assert not queue, queue
    return got, len(asked), calls


def sub(found, text=""):
    return json.dumps({"found": found, "answer": text})


def extraction(operation, *items):
    return json.dumps({"operation": operation, "items": list(items)})


nothing = extraction("none")

# found=false in a sub-answer: noted as "not found" and the FINAL after it is rejected once
got, searches, calls = run("SEARCH: a", sub(False, "?"), "FINAL: Porto", "SEARCH: b", sub(True, "Porto"),
                           "FINAL: Porto", nothing, sub(True, "Porto"))
assert (got, searches) == ("Porto", 3)
plans = [u for s, u, _ in calls if "search engine" in s]
assert "- a -> not found" in plans[1] and ["did not complete" in u for u in plans] == [False, False, True, False]
# The sub-answer prompt allows found=false (it must not be the prompt that forbids abstaining)
assert "never say" not in calls[1][0] and calls[1][2]["properties"]["answer"]["maxLength"]
assert list(calls[1][2]["properties"]) == ["answer", "found"]  # the order the model generates them in
# A FINAL that is not written in the paragraphs is rejected, yes/no included; at most 2 nudges
assert run("SEARCH: a", sub(True, "x"), "FINAL: yes", "FINAL: yes", "FINAL: yes", nothing, sub(True, "yes"))[:2] == ("yes", 2)
# A repeated sub-question is nudged too; never more than 4 searches
assert run("SEARCH: a", sub(True, "x"), "SEARCH: a", "SEARCH: a", "SEARCH: a", nothing, sub(True, "x"))[:2] == ("x", 2)
assert run(*[r for s in "abcd" for r in (f"SEARCH: {s}", sub(False))], nothing, sub(False))[:2] == (None, 5)

# Abstention: found=false, a blank answer or unparsable JSON give None
head = ("SEARCH: a", sub(True, "Porto"), "FINAL: Porto", nothing)
for reply in (sub(False, "Porto"), sub(True, "  "), '{"found": tr'):
    assert run(*head, reply)[0] is None, reply
# abstain=False (measurement only): the old grounded prompt and plain text
got, _, calls = run(*head, "Answer: Porto.", abstain=False)
assert got == "Porto" and "never say" in calls[-1][0] and calls[-1][2] is None

# earliest/latest: one short call decides the direction, whatever the extraction said and whatever the title says
two = extraction("earliest", item("The Younger Son", date=d(2008)), item("Harbour", date=d(1993)))
for wanted, expected in (("earlier", "Harbour"), ("later", "The Younger Son")):
    got, _, calls = run("SEARCH: a", sub(True, "x"), "FINAL: x", "FINAL: x", "FINAL: x", two, json.dumps({"wanted": wanted}))
    assert got == expected and calls[-1][1] == "Question: A, B, C, a, b, The Younger Son, Harbour?"
    assert list(calls[-1][2]["properties"]) == ["asks", "wanted"]  # explained before chosen
# A value missing from a comparison or a sum: not found, with no direction call and no final call
head = ("SEARCH: a", sub(True, "Porto"), "FINAL: Porto")
one = extraction("latest", item("A", date=d(2008)), item("B"))
assert run(*head, one)[0] is None
assert run(*head, extraction("sum", item("a", number=1), item("b")))[0] is None
assert run(*head, extraction("same", item("a", "x"), item("b")))[0] is None
# ... abstain=False (measurement only) still makes the final call
assert run(*head, one, "Porto", abstain=False)[0] == "Porto"
# ... with fewer than two options there is nothing to compare: the final call answers
assert run(*head, extraction("latest", item("A", date=d(2008))), sub(True, "Porto"))[0] == "Porto"
# A tie on the extracted end is not a gap yet when the question wants the other end
three = extraction("latest", item("A", date=d(1950)), item("B", date=d(1973)), item("C", date=d(1973)))
assert run(*head, three, json.dumps({"wanted": "earlier"}))[0] == "A"
assert run(*head, three, json.dumps({"wanted": "later"}))[0] is None
# An unreadable direction reply keeps the extraction's operation
assert run("SEARCH: a", sub(True, "Porto"), "FINAL: Porto", two, "")[0] == "Harbour"
# Cut or broken extraction: direct answer
assert run("SEARCH: a", sub(True, "Porto"), "FINAL: Porto", '{"operation": "sum", "ite', sub(True, "Porto"))[0] == "Porto"

# largest / smallest: numbers compared by code
boats = [item("Farol", number=186000), item("Ponte", number=74500)]
assert compute("largest", boats) == "Farol" and compute("smallest", boats) == "Ponte"
assert compute("largest", [boats[0], item("Ponte")]) is None and compute("largest", boats[:1]) is None
assert compute("smallest", [item("a", number=1), item("b", number=1)]) is None
assert {"largest", "smallest"} <= set(production._EXTRACTION["properties"]["operation"]["enum"])

# The question's own paragraphs are always read, first, and never more than MAX_PARAGRAPHS in all
queue = [r for s in "abcd" for r in (f"SEARCH: {s}", sub(False))] + [nothing, sub(True, "x")]
hits = {q: [(n * 10 + i, f"t{n}{i}") for i in range(6)] for n, q in enumerate(["Q?", "a", "b", "c", "d"])}
ctx = Context(lambda *a, **kw: queue.pop(0), lambda q, k: hits[q], [])
assert answer("Q?", ctx) == "x"
assert len(ctx.retrieved) == production.MAX_PARAGRAPHS == 20 and {0, 1, 2, 3, 4, 5} <= ctx.retrieved
# Nothing read at all: None, with no extraction and no final call
queue = ["SEARCH: a", sub(True, "yes"), "FINAL: yes", "FINAL: yes", "FINAL: yes"]
ctx = Context(lambda *a, **kw: queue.pop(0), lambda q, k: [], [])
assert answer("Q?", ctx) is None and not queue

# Code computes only between options the question names; otherwise the final call answers
named = production._named
assert named("os orçamentos do Farol e do Ponte?", [item("Projeto Farol"), item("Projeto Ponte")])
assert named("Who is older, Ana or Rui?", [item("Ana"), item("Rui")])
assert not named("em quanto tempo tenho de avisar o roubo do portátil?",
                 [item("portátil"), item("cópias de segurança do servidor")])
assert not named("Quanto recebo por 200 km?", [item("almoço"), item("jantar")])
odd = extraction("sum", item("almoço", number=14), item("jantar", number=19))
assert run("SEARCH: a", sub(True, "Porto"), "FINAL: Porto", odd, sub(True, "Porto"))[0] == "Porto"

# Bounds: every string and the item list; dates are {year, month, day}
items = production._EXTRACTION["properties"]["items"]
props = items["items"]["properties"]
assert items["maxItems"] and props["label"]["maxLength"] and props["value"]["anyOf"][0]["maxLength"]
# number before the text copy, and dates always objects: with more paragraphs the model left them null
assert list(props) == items["items"]["required"] == ["label", "number", "value", "date", "end_date"]
for key in ("date", "end_date"):
    assert props[key]["type"] == "object" and list(props[key]["properties"]) == ["year", "month", "day"]

# No linguistic rule: the only regex left is the literal search built from the answer itself
source = inspect.getsource(production)
assert source.count("re.search") == 1 and not any(f"re.{f}(" in source for f in ("compile", "match", "sub", "findall", "split"))
for name in ("_YES_NO_QUESTION", "_NO_FINDING", "_MISSING", "direction(", "_MONTHS", "parse_date", "supported(", "reasoning.exact"):
    assert name not in source, name

print("test_production_unit: OK")
