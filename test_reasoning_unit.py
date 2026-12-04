"""Checks for the Part C evaluation that need neither the model nor the datasets."""

import tempfile
from pathlib import Path
from types import SimpleNamespace

import ollama

from cortex.fts import FtsArchive
from cortex.reasoning import LLM, Context, add_initial_aliases, clean_answer, combined, compute, direction, exact, graph, parse_date, steps, supported, verify
from eval_reasoning import abstained, all_found, versus, mcnemar_p, score, stratified_order
from cortex.reasoning import tools
from cortex.reasoning import CONFIGS, _hops, premature

# FTS5 archive: accented names stay whole, frequent words are skipped
with tempfile.TemporaryDirectory() as tmp:
    archive = FtsArchive(Path(tmp) / "a.db")
    archive.build(["Małgorzata Braunek was an actress.", "Faro is a city.", "Porto is a city."])
    assert archive.count() == 3
    assert [i for i, _ in archive.search("Who is Małgorzata?", 3)] == [0]
    archive.max_df = 1
    assert [i for i, _ in archive.search("city of Faro", 3)] == [1]
    assert archive.search("???") == []
    archive.close()

# Exact tools
assert parse_date("28 August 1921") == (1921, 8, 28)
assert parse_date("April 8, 1904") == (1904, 4, 8)
assert parse_date("1932") == (1932, 0, 0)
assert parse_date("unknown") is None
films = [{"label": "A", "value": "2003"}, {"label": "B", "value": "1932"}]
assert compute("earliest", films) == "B"
assert compute("latest", films) == "A"
assert compute("difference", films) == "71"
assert compute("same", [{"label": "x", "value": "Polish"}, {"label": "y", "value": "polish "}]) == "yes"
lives = [{"label": "A", "value": "1900", "end": "1990"}, {"label": "B", "value": "1950", "end": "1960"}]
assert compute("longest_span", lives) == "A"
assert compute("none", [], "Faro") == "Faro"
assert compute("earliest", films[:1], "fallback") == "fallback"
assert exact("earliest", films[:1]) is None
assert direction("Who is younger, A or B?", "earliest") == "latest"
assert direction("Which film came out first, A or B?", "latest") == "earliest"
assert direction("Who is older?", "same") == "same" and direction("Which?", "latest") == "latest"
ranged = [{"label": "Csaba", "value": "1959-2004"}, {"label": "Henry", "value": "1907 – 1977"}]
assert compute("longest_span", ranged) == "Henry" and compute("earliest", ranged) == "Henry"
iso = [{"label": "A", "value": "1921-08-28"}, {"label": "B", "value": "1920-01-01"}]
assert compute("earliest", iso) == "B"

assert clean_answer("Reasoning...\n**Answer:** Miquette Giraudy.") == "Miquette Giraudy"

# Verification against the paragraphs
paragraphs = [(0, "Ana was born in Porto.")]
assert supported("Porto", paragraphs) and supported("yes", paragraphs)
assert not supported("Port", paragraphs) and not supported("unknown", paragraphs)


def fake(*replies):
    queue = list(replies)
    return lambda system, user, **kw: queue.pop(0)


assert abstained("unknown") and abstained("The provided text does not state who wrote the show")
assert abstained("Not mentioned in the text") and not abstained("Porto")
assert abstained("Information missing") and abstained("Information is not provided")


def search(query, k):
    return [(7, "Ana was born in Porto.")]


ctx = Context(fake("Lisbon", "Porto", "Porto"), search, [])
assert verify("Where was Ana born?", ctx) == "porto" and ctx.retrieved == {7}

# Nothing supported: the majority answer is kept
assert verify("Where was Ana born?", Context(fake("Faro", "Braga", "Braga"), search, [])) == "braga"

ctx = Context(fake("SEARCH: Where was Ana born?", "Porto", "FINAL: Porto"), search, [])
assert steps("Where was Ana born?", ctx) == "Porto"

# Planner guard: which FINALs are premature
assert premature("Where was Ana born?", "Porto", "None", paragraphs)  # empty last note
assert premature("Where was Ana born?", "Porto", "No information provided", paragraphs)
assert premature("Where was Ana born?", "Yes", "Porto", paragraphs)  # yes/no to a wh-question
assert premature("Where was Ana born?", "Lisbon", "Porto", paragraphs)  # not in the paragraphs
assert not premature("Where was Ana born?", "Porto", "Porto", paragraphs)
assert not premature("Was Ana born in Faro?", "no", "No", paragraphs)  # "No" answers a yes/no question


# Portuguese: yes/no questions and "not found" notes; the planner prompt asks for "yes/no", so both languages answer
casa = [(0, "A Ana nasceu no Porto.")]
for q in ("A Ana nasceu em Faro?", "É a Ana do Porto?", "Foi a Ana que nasceu em Faro?", "Os dois nasceram no Porto?"):
    for final in ("sim", "Não", "no", "yes"):
        assert not premature(q, final, "Não", casa), (q, final)
for q in ("Onde nasceu a Ana?", "Em que cidade nasceu a Ana?", "O realizador do filme nasceu em que país?"):
    assert premature(q, "sim", "Porto", casa) and premature(q, "não", "Porto", casa), q
    assert not premature(q, "Porto", "Porto", casa), q
    for note in ("Não", "Nenhum.", "Não encontrado", "Informação não encontrada", "Não é mencionado no texto",
                 "O texto não indica a cidade", "Não há informação", "Sem informação", "Desconhecido", "Não consta",
                 "Não se sabe"):
        assert premature(q, "Porto", note, casa), (q, note)
    assert not premature(q, "Porto", "Porto, não Faro", casa)
assert premature("As of 2010, where did Ana live?", "yes", "Porto", casa)  # English behaves as before

def hops(*replies, guard=True, question="Where was Ana born?"):
    """(final, number of searches, planner prompts seen)."""
    queue, asked, prompts = list(replies), [], []

    def llm(system, user, **kw):
        prompts.append((system, user))
        return queue.pop(0)

    final = _hops(question, Context(llm, lambda q, k: asked.append(q) or search(q, k), []), keep=5, guard=guard)[0]
    assert not queue, queue
    return final, len(asked), [u for sys_, u in prompts if "search engine" in sys_]


# Off: unchanged, the FINAL after an empty note is accepted
assert hops("SEARCH: a", "None", "FINAL: Faro", guard=False)[:2] == ("Faro", 1)
# On: rejected, the planner is nudged once, and the nudge does not stick to later calls
final, searches, plans = hops("SEARCH: a", "None", "FINAL: Faro", "SEARCH: b", "Porto", "FINAL: Porto")
assert (final, searches) == ("Porto", 2)
assert ["did not complete" in u for u in plans] == [False, False, True, False]
# At most 2 nudges: the third premature FINAL is accepted
assert hops("SEARCH: a", "None", "FINAL: x", "FINAL: x", "FINAL: x")[:2] == ("x", 1)
# A repeated sub-question is nudged instead of ending the loop; without the guard it ends it
assert hops("SEARCH: a", "Porto", "SEARCH: a", "SEARCH: b", "Porto", "FINAL: Porto")[:2] == ("Porto", 2)
assert hops("SEARCH: a", "Porto", "SEARCH: a", guard=False)[:2] == (None, 1)
assert hops("SEARCH: a", "Porto", "SEARCH: a", "SEARCH: a", "SEARCH: a")[:2] == (None, 1)
# Never more than 4 searches, and a nudge does not use one up
assert hops("SEARCH: a", "None", "FINAL: x", "SEARCH: b", "None", "SEARCH: c", "None", "SEARCH: d", "None")[:2] == (None, 4)

# combined: search in steps, then code comparison over a clean context
extraction = ('{"operation": "latest", "items": [{"label": "Ana", "value": "1950"},'
              ' {"label": "Rui", "value": "1980"}], "answer": "Ana"}')
ctx = Context(fake("SEARCH: When was Ana born?", "1950", "FINAL: x", extraction), search, [])
assert combined("Who is younger, Ana or Rui?", ctx) == "Rui" and ctx.retrieved == {7}
# ... and a direct answer when there is nothing to compute
nothing = '{"operation": "none", "items": [], "answer": ""}'
ctx = Context(fake("SEARCH: Where was Ana born?", "Porto", "FINAL: x", nothing, "Porto"), search, [])
assert combined("Where was Ana born?", ctx) == "Porto"
# combined_guard: the FINAL after an empty note is rejected, so it searches once more
asked = []
ctx = Context(fake("SEARCH: a", "None", "FINAL: x", "SEARCH: b", "Porto", "FINAL: Porto", nothing, "Porto"),
              lambda q, k: asked.append(q) or search(q, k), [])
assert CONFIGS["combined_guard"]("Where was Ana born?", ctx) == "Porto" and asked == ["a", "b"]

# tools: with nothing computable it answers directly, never with the last extracted value (a director)
directors = ('{"operation": "earliest", "items": [{"label": "Film A", "value": "George Sherman"},'
             ' {"label": "Film B", "value": "B. S. Ranga"}], "answer": ""}')
ctx = Context(fake(directors, "Film A"), search, [])
assert tools("Which film has the director who was born first, Film A or Film B?", ctx) == "Film A"

# Extraction with a value the paragraphs do not state: nothing is computed from it
for missing in ("UNKNOWN", "unknown", "N/A", "George C. Scott (date of death not stated in text)",
                "country not mentioned in paragraphs", "not explicitly stated"):
    pair = [{"label": "A", "value": "1980"}, {"label": "B", "value": missing}]
    for operation in ("same", "earliest", "latest"):
        assert exact(operation, pair) is None, (operation, missing)
assert exact("same", [{"label": "A", "value": "UNKNOWN"}, {"label": "B", "value": "UNKNOWN"}]) is None
assert exact("same", [{"label": "A", "value": "no"}, {"label": "B", "value": "No"}]) == "yes"  # "no" is a value

# ... so combined falls back to a direct answer, also when the extraction was cut into invalid JSON
unstated = ('{"operation": "same", "items": [{"label": "Ana", "value": "UNKNOWN"},'
            ' {"label": "Rui", "value": "UNKNOWN"}], "answer": ""}')
for reply in (unstated, '{"operation": "same", "items": [{"label": "Ana", "value": "George'):
    ctx = Context(fake("SEARCH: a", "None", "FINAL: x", reply, "Porto"), search, [])
    assert combined("Were Ana and Rui born in the same city?", ctx) == "Porto"

# The extraction call asks for UNKNOWN and bounds every string and the item list
seen = {}


def spy(system, user, **kw):
    seen.update(kw, system=system)
    return nothing


tools("Where was Ana born?", Context(lambda s, u, **kw: spy(s, u, **kw) if kw.get("schema") else "Porto", search, []))
props = seen["schema"]["properties"]
assert "UNKNOWN" in seen["system"] and seen["num_predict"] >= 1300
assert props["items"]["maxItems"] and props["answer"]["maxLength"]
assert all(p["maxLength"] for p in props["items"]["items"]["properties"].values())

# Report: reasoning compared only where every searching configuration found everything
rows = {"base": {"a": {"id": "a", "recall": 1, "em": 0}, "b": {"id": "b", "recall": 0.5, "em": 0}},
        "steps": {"a": {"id": "a", "recall": 1, "em": 1}, "b": {"id": "b", "recall": 1, "em": 1}},
        "closed": {"a": {"id": "a", "recall": None, "em": 0}}}
assert all_found(rows) == {"a"}
assert versus(list(rows["steps"].values()), rows["base"], True) == "+2/-0 (0.500)"

triples = {("film x", "director"): "Rui", ("rui", "date of birth"): "1950", ("film y", "director"): "Eva",
           ("eva", "date of birth"): "1960"}
reply = '{"entities": ["Film X", "Film Y"], "relations": ["director", "date of birth"], "operation": "latest"}'
assert graph("Which film has the younger director?", Context(fake(reply), search, [], triples)) == "Film Y"

aliased = {("roberto f. civita", "father"): "Victor"}
add_initial_aliases(aliased)
assert aliased[("roberto civita", "father")] == "Victor"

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

# Metrics
assert score("The Mask of Fu Manchu", ["Mask Of Fu Manchu"]) == (1, 1.0)
assert score("Fu Manchu", ["The Mask of Fu Manchu"])[0] == 0
assert score("Malgorzata", ["Małgorzata", "Malgorzata"])[0] == 1
assert score("", ["x"]) == (0, 0.0)
assert mcnemar_p(0, 0) == 1.0 and mcnemar_p(10, 0) < 0.01 and mcnemar_p(5, 5) == 1.0

# Splits: fixed, and every prefix keeps the type proportions
qs = [{"id": f"{i:03d}", "type": "a" if i % 4 else "b"} for i in range(400)]
order = stratified_order(qs)
assert order == stratified_order(list(reversed(qs)))
assert sum(q["type"] == "b" for q in order[:100]) == 25

print("test_reasoning_unit: OK")
