"""Reasoning configurations for the small model (Scale Plan 11 Part C).

Each configuration takes (question, Context) and returns the answer text.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

import ollama

from cortex.text import normalize_text

MODEL = "qwen3.5:4b"
OPTIONS = {"temperature": 0.0, "seed": 1, "presence_penalty": 1.5, "num_ctx": 8192}
# Thinking uses the model's own sampler
THINK_SAMPLING = {"temperature": 1.0, "top_k": 20, "top_p": 0.95}
# The model keeps second-guessing itself: past this many tokens it is made to answer
THINK_BUDGET = 1500

_GROUNDED = (
    "Answer the question using only the paragraphs given. Reply with the answer only, "
    "in as few words as possible, with no explanation. For yes/no questions reply yes or no. "
    "Every question has an answer: you may combine facts from several paragraphs and make the most "
    "reasonable inference, and you must never say that the information is missing. "
    "As soon as you have a likely answer, stop deliberating and give it."
)
_CLOSED = (
    "Answer the question from your own knowledge. Reply with the answer only, in as few words "
    "as possible, with no explanation. For yes/no questions reply yes or no. Always give your best guess."
)
_PLAN = (
    "You solve a question step by step with a search engine over encyclopedia paragraphs. "
    "You see the question and the notes (sub-questions already answered). Reply with exactly one line:\n"
    "SEARCH: <one simple sub-question naming the entity you need to look up next>\n"
    "or, only when the notes are enough:\n"
    "FINAL: <answer in as few words as possible, or yes/no>\n"
    "With no notes yet you must SEARCH. Never repeat a sub-question."
)
# Guarded planner (docs/superpowers/specs/2026-12-04-planeador-design.md): off by default
_PLAN_GUARDED = _PLAN + (
    " Each sub-question asks for exactly one relation of one entity. Use the exact name found in the notes. "
    "Never ask a yes/no sub-question. Do not reply FINAL while any part of the question has not been looked up."
)
_NUDGE = (
    "\nThat did not complete the question. Ask a different SEARCH: about one relation of an entity named in the "
    "notes or in the question."
)
MAX_NUDGES = 2
# shortcut: English and Portuguese only. A Portuguese yes/no question opening with a name or another verb is not
# recognised, which costs extra searches (MAX_NUDGES at most); add the words before guarding a third language.
_YES_NO_QUESTION = re.compile(
    r"^(is|are|was|were|am|do|does|did|has|have|had|can|could|will|would|should)\b"
    r"|^(é|são|foi|foram|era|eram|está|estão|estava|estavam|tem|têm|teve|tinha|tinham|há|houve|pode|podem|será|serão"
    r"|existe|existem|ambos|ambas)\b"
    # a Portuguese statement asked as a question: article first and no question word in either language
    r"|^(o|a|os|as)\b(?!.*\b(quem|qual|quais|onde|quando|quanto|quanta|quantos|quantas|como|que"
    r"|who|whom|whose|what|which|where|when|why|how)\b)",
    re.I,
)
_NO_FINDING = re.compile(
    r"^(none|no|nowhere|n/a)?\.?$|^unknown|\b(not (mentioned|stated|provided|specified|found|given)|missing)\b"
    r"|\bdo(es)? not (state|mention|say|specify|provide|contain)\b|\bno (information|mention)\b"
    r"|^(não|nenhum|nenhuma|nada|em lado nenhum)\.?$|^desconhecid[oa]\b"
    r"|\bnão (é |foi |está )?(explicitamente )?(mencionad[oa]|indicad[oa]|referid[oa]|fornecid[oa]|especificad[oa]"
    r"|encontrad[oa]|dad[oa]|disponível|consta)\b"
    r"|\bnão (menciona|indica|refere|diz|especifica|fornece|contém)\b"
    r"|\b(sem|não há|nenhuma) (informação|informações|menção)\b|\binformação em falta\b|\bnão se sabe\b",
    re.I,
)
_OPERATIONS = ["none", "earliest", "latest", "longest_span", "shortest_span", "same", "difference", "sum"]
_OPERATION_HELP = (
    "operation: none (the answer is read directly); earliest / latest (which item has the earlier / later date, "
    "e.g. 'older' person = earliest birth date); longest_span / shortest_span (who lived or lasted longer / shorter: "
    "value = start date, end = end date); same (yes/no: do the items have the same value); difference; sum. "
    "Mind the direction: younger / born later / released more recently = latest; older / born first / died first "
    "/ released first = earliest."
)
_TOOLS = (
    "Extract from the paragraphs the values needed to answer the question. A program, not you, will compare "
    "dates and do arithmetic. " + _OPERATION_HELP + "\n"
    "For each option the question compares add one item. label = the option's name as written in the question; "
    "value = the fact being compared, copied from the paragraphs. Example: for 'Which film has the director born "
    "later, X or Y?' the labels are the film titles X and Y (never the directors) and each value is that film's "
    "director's date of birth. With operation none, put the final short answer in 'answer'. "
    "If the paragraphs do not state a value, write UNKNOWN as that value. Never guess and never explain."
)
# What the model writes for a value it did not find: it does not always use the word asked for
_MISSING = re.compile(
    r"^unknown\b|^n/a$|\bnot (explicitly )?(mentioned|stated|provided|specified|found|given)\b", re.I
)
_GRAPH = (
    "Translate the question into a lookup in a knowledge graph. A program will follow the relations.\n"
    "entities: the names written in the question where each lookup starts.\n"
    "relations: the chain of relations to follow from every entity, in order, each step listed once.\n"
    "Examples: 'Where was the director of film X born?' = entities [X], relations [director, place of birth]. "
    "'Which film has the director born later, X or Y?' = entities [X, Y], relations [director, date of birth], "
    "latest. 'What nationality is the composer of film X?' = entities [X], relations [composer, country of "
    "citizenship] (a person has a country of citizenship; a film has a country of origin).\n"
    + _OPERATION_HELP + "\n"
    "For longest_span / shortest_span the relations end at the person and the program reads birth and death dates."
)


def _schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


# Above the largest JSON the schema allows (1,253 tokens, all digits): the bounds stop the model, not this cap
_EXTRACT_TOKENS = 1400


def _text(max_length: int) -> dict:
    return {"type": "string", "maxLength": max_length}


# Bounded so that a rambling model closes the JSON instead of running out of tokens (an unparsable answer)
# shortcut: a comparison of more than 6 options is cut to 6; raise maxItems and _EXTRACT_TOKENS together if needed
_TOOLS_SCHEMA = _schema(
    {
        "operation": {"type": "string", "enum": _OPERATIONS},
        "items": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {"label": _text(80), "value": _text(80), "end": _text(30)},
                "required": ["label", "value"],
            },
        },
        "answer": _text(60),
    }
)


class LLM:
    """Ollama call that records tokens, time, length cut-offs, exhausted thinking budgets and raw outputs."""

    def __init__(self, model: str = MODEL) -> None:
        self.model = model
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.max_prompt_tokens = 0
        self.output_tokens = 0
        self.truncated = False
        self.budget_hits = 0
        self.seconds = 0.0
        self.raw: list[str] = []

    def __call__(
        self, system: str, user: str, *, think: bool = False, num_predict: int = 200,
        schema: dict | None = None, **options: float,
    ) -> str:
        t0 = time.perf_counter()
        resp = ollama.chat(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            think=think,
            format=schema,
            options={**OPTIONS, **(THINK_SAMPLING if think else {}), "num_predict": num_predict, **options},
        )
        self.seconds += time.perf_counter() - t0
        self.calls += 1
        self.prompt_tokens += resp.prompt_eval_count or 0
        self.max_prompt_tokens = max(self.max_prompt_tokens, resp.prompt_eval_count or 0)
        self.output_tokens += resp.eval_count or 0
        if think and resp.message.thinking:
            self.raw.append(f"<think>{resp.message.thinking}</think>")
        self.raw.append(resp.message.content or "")
        if think and resp.done_reason == "length":
            self.budget_hits += 1
            notes = resp.message.thinking or ""
            return self(system, f"{user}\n\nYour reasoning so far:\n{notes}\n\n"
                                "The time to think is over. Give the most likely answer, and only the answer.")
        self.truncated |= resp.done_reason == "length"
        return (resp.message.content or "").strip()


@dataclass
class Context:
    llm: Callable[..., str]
    search: Callable[[str, int], list[tuple[int, str]]]
    gold: list[tuple[int, str]]
    graph: dict[tuple[str, str], str] = field(default_factory=dict)
    retrieved: set[int] = field(default_factory=set)

    def find(self, query: str, k: int = 5) -> list[tuple[int, str]]:
        hits = self.search(query, k)
        self.retrieved.update(i for i, _ in hits)
        return hits


def clean_answer(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ""
    last = re.sub(r"^(final answer|answer|final)\s*:\s*", "", lines[-1].replace("*", ""), flags=re.I)
    return last.strip().strip('"').rstrip(".")


def _prompt(question: str, paragraphs: list[tuple[int, str]], notes: str = "") -> str:
    block = "\n".join(f"[{n}] {text}" for n, (_, text) in enumerate(paragraphs, 1))
    return f"Paragraphs:\n{block}\n{notes}\nQuestion: {question}"


def _answer(ctx: Context, question: str, paragraphs: list[tuple[int, str]], **kw) -> str:
    return clean_answer(ctx.llm(_GROUNDED, _prompt(question, paragraphs), **kw))


def closed(question: str, ctx: Context) -> str:
    return clean_answer(ctx.llm(_CLOSED, f"Question: {question}"))


def base(question: str, ctx: Context) -> str:
    return _answer(ctx, question, ctx.find(question))


def base_k10(question: str, ctx: Context) -> str:
    return _answer(ctx, question, ctx.find(question, 10))


def think(question: str, ctx: Context) -> str:
    return _answer(ctx, question, ctx.find(question), think=True, num_predict=THINK_BUDGET)


def oracle(question: str, ctx: Context) -> str:
    ctx.retrieved.update(i for i, _ in ctx.gold)
    return _answer(ctx, question, ctx.gold)


def oracle_think(question: str, ctx: Context) -> str:
    ctx.retrieved.update(i for i, _ in ctx.gold)
    return _answer(ctx, question, ctx.gold, think=True, num_predict=THINK_BUDGET)


def premature(question: str, final: str, last_answer: str, paragraphs: list[tuple[int, str]]) -> bool:
    """A FINAL the planner should not have given yet."""
    yes_no = _YES_NO_QUESTION.match(question.strip())
    if normalize_text(final).strip() in ("yes", "no", "sim", "nao"):  # normalize_text drops the accent of "não"
        return not yes_no
    if not yes_no and _NO_FINDING.search(last_answer):
        return True
    return not supported(final, paragraphs)


def _hops(
    question: str, ctx: Context, keep: int, max_hops: int = 4, guard: bool = False
) -> tuple[str | None, list[str], dict[int, str]]:
    """Search -> partial answer -> next search. Returns (early final answer, notes, kept paragraphs).

    With `guard`, a premature FINAL or a repeated sub-question gets the planner asked again, MAX_NUDGES times at most.
    """
    notes: list[str] = []
    asked: set[str] = set()
    seen: dict[int, str] = {}
    last, nudge, nudges = "", "", 0
    while len(asked) < max_hops:
        noted = "\n".join(notes) or "(none)"
        system = _PLAN_GUARDED if guard else _PLAN
        plan = ctx.llm(system, f"Question: {question}\nNotes:\n{noted}{nudge}").strip()
        nudge = ""
        may_nudge = guard and nudges < MAX_NUDGES
        if notes and plan.upper().startswith("FINAL:"):
            final = clean_answer(plan)
            if may_nudge and premature(question, final, last, list(seen.items())):
                nudge, nudges = _NUDGE, nudges + 1
                continue
            return final, notes, seen
        sub = plan[7:].strip() if plan.upper().startswith("SEARCH:") else question
        if sub.lower() in asked:
            if may_nudge:
                nudge, nudges = _NUDGE, nudges + 1
                continue
            break
        asked.add(sub.lower())
        hits = ctx.find(sub)
        seen.update(hits[:keep])
        last = _answer(ctx, sub, hits)
        notes.append(f"- {sub} -> {last}")
    return None, notes, seen


def steps(question: str, ctx: Context) -> str:
    final, notes, seen = _hops(question, ctx, keep=2)
    if final is not None:
        return final
    return clean_answer(ctx.llm(_GROUNDED, _prompt(question, list(seen.items()), "\nNotes:\n" + "\n".join(notes))))


_MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), 1)}


def parse_date(text: str) -> tuple[int, int, int] | None:
    """(year, month, day) from '28 August 1921', 'August 28, 1921', '1921-08-28' or '1921'."""
    t = text.lower()
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if iso:
        return int(iso[1]), int(iso[2]), int(iso[3])
    year = re.search(r"\b(1\d{3}|20\d{2})\b", t) or re.search(r"\b(\d{3,4})\b", t)
    if not year:
        return None
    month = next((n for name, n in _MONTHS.items() if re.search(rf"\b{name}\b", t)), 0)
    day = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", t)
    sign = -1 if re.search(r"\bbc\b|\bbce\b", t) else 1
    return sign * int(year[1]), month, int(day[1]) if day and month else 0


def _number(text: str) -> float | None:
    found = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    return float(found[0]) if found else None


_RANGE = re.compile(r"\s*[–—]\s*|\s+-\s+|(?<=\d{4})-(?=\d{4})")


def _split_range(item: dict) -> dict:
    """{"value": "1959-2004"} -> value "1959", end "2004" (ISO dates are left alone)."""
    parts = _RANGE.split(str(item.get("value", "")))
    if len(parts) == 2 and not item.get("end") and all(parse_date(x) for x in parts):
        return {**item, "value": parts[0], "end": parts[1]}
    return item


def exact(operation: str, items: list[dict]) -> str | None:
    """Compare dates or do arithmetic on the values the model extracted; None when they do not suffice."""
    items = [_split_range(i) for i in items]
    values = [str(i.get("value", "")) for i in items]
    if any(_MISSING.search(v.strip()) for v in values):
        return None  # a comparison with a missing option is a guess
    if operation == "same" and len(values) >= 2:
        return "yes" if len({normalize_text(v).strip() for v in values}) == 1 else "no"
    if operation in ("earliest", "latest"):
        dated = [(d, i["label"]) for i in items if (d := parse_date(str(i.get("value", ""))))]
        if len(dated) >= 2:
            return (min if operation == "earliest" else max)(dated)[1]
    if operation in ("longest_span", "shortest_span"):
        spans = []
        for i in items:
            start, end = parse_date(str(i.get("value", ""))), parse_date(str(i.get("end", "")))
            if start and end:
                years = (end[0] - start[0]) + (end[1] - start[1]) / 12 + (end[2] - start[2]) / 365
                spans.append((years, i["label"]))
        if len(spans) >= 2:
            return (max if operation == "longest_span" else min)(spans)[1]
    if operation in ("difference", "sum"):
        numbers = [n for v in values if (n := _number(v)) is not None]
        if len(numbers) >= 2:
            result = abs(numbers[0] - numbers[1]) if operation == "difference" else sum(numbers)
            return f"{result:g}"
    return None


def compute(operation: str, items: list[dict], answer: str = "") -> str:
    last = str(items[-1].get("value", "")) if items else ""
    return exact(operation, items) or answer or last or "unknown"


def _json(text: str) -> dict:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def direction(question: str, operation: str) -> str:
    """Which date wins is read from the question: the model kept picking `earliest` for "younger"."""
    if operation not in ("earliest", "latest"):
        return operation
    # shortcut: these words inside a title would fool it; parse the question if that ever matters
    if re.search(r"\b(younger|youngest|later|latest|more recent(ly)?|newer)\b", question, re.I):
        return "latest"
    if re.search(r"\b(older|oldest|earlier|earliest|first)\b", question, re.I):
        return "earliest"
    return operation


def _extract(question: str, ctx: Context, paragraphs: list[tuple[int, str]]) -> tuple[str, list[dict], str]:
    data = _json(ctx.llm(_TOOLS, _prompt(question, paragraphs), schema=_TOOLS_SCHEMA, num_predict=_EXTRACT_TOKENS))
    items = [i for i in data.get("items") or [] if isinstance(i, dict) and "label" in i]
    return direction(question, data.get("operation", "none")), items, str(data.get("answer", ""))


def _compute_or_answer(question: str, ctx: Context, paragraphs: list[tuple[int, str]]) -> str:
    """Code comparison when the extracted values suffice, else a direct answer over the same paragraphs."""
    operation, items, _ = _extract(question, ctx, paragraphs)
    computed = exact(operation, items)
    return clean_answer(computed) if computed else _answer(ctx, question, paragraphs)


def tools(question: str, ctx: Context) -> str:
    return _compute_or_answer(question, ctx, ctx.find(question))


def combined(question: str, ctx: Context, guard: bool = False) -> str:
    """Multi-hop only to search; then a clean context, code comparison if it applies, else a direct answer."""
    paragraphs = list(_hops(question, ctx, keep=5, guard=guard)[2].items())  # everything the searches returned
    ctx.retrieved = {i for i, _ in paragraphs}  # recall counts only what the synthesis sees
    return _compute_or_answer(question, ctx, paragraphs)


def combined_guard(question: str, ctx: Context) -> str:
    """`combined` with the planner guard (see _hops)."""
    return combined(question, ctx, guard=True)


def entity_key(name: str) -> str:
    return " ".join(re.sub(r"\([^)]*\)", " ", normalize_text(name)).split())


def add_initial_aliases(graph: dict[tuple[str, str], str]) -> None:
    """Also find "Roberto F. Civita" as "Roberto Civita"; exact names keep priority."""
    for (subject, relation), value in list(graph.items()):
        short = " ".join(w for w in subject.split() if not (len(w) == 2 and w.endswith(".")))
        graph.setdefault((short, relation), value)


def graph(question: str, ctx: Context) -> str:
    """Relation traversal by code over annotated triples (2Wiki only; an optimistic upper bound)."""
    relations = sorted({rel for _, rel in ctx.graph})
    schema = _schema(
        {
            "entities": {"type": "array", "items": {"type": "string"}},
            "relations": {"type": "array", "items": {"type": "string", "enum": relations}},
            "operation": {"type": "string", "enum": _OPERATIONS},
        }
    )
    data = _json(ctx.llm(_GRAPH, f"Question: {question}", schema=schema, num_predict=400))
    operation = data.get("operation", "none")
    items = []
    for name in data.get("entities") or []:
        node = str(name)
        for rel in data.get("relations") or []:
            node = ctx.graph.get((entity_key(node), rel), "")
        if not node:
            continue
        if operation.endswith("_span"):
            born = ctx.graph.get((entity_key(node), "date of birth"), "")
            died = ctx.graph.get((entity_key(node), "date of death"), "")
            items.append({"label": str(name), "value": born, "end": died})
        else:
            items.append({"label": str(name), "value": node})
    if operation == "none":
        return items[0]["value"] if items else "unknown"
    return compute(operation, items, "unknown")


def supported(answer: str, paragraphs: list[tuple[int, str]]) -> bool:
    """Code check: the answer must be written in the paragraphs (yes/no cannot be checked this way)."""
    needle = normalize_text(answer).strip()
    if needle in ("yes", "no"):
        return True
    if not needle or needle == "unknown":
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", normalize_text(" ".join(t for _, t in paragraphs))) is not None


def verify(question: str, ctx: Context, attempts: int = 3) -> str:
    paragraphs = ctx.find(question)
    answers = [_answer(ctx, question, paragraphs, temperature=0.7, seed=s) for s in range(1, attempts + 1)]
    # With nothing supported, keep the majority: abstaining is always scored wrong
    votes = Counter([a.lower() for a in answers if supported(a, paragraphs)] or [a.lower() for a in answers])
    return votes.most_common(1)[0][0]


CONFIGS: dict[str, Callable[[str, Context], str]] = {
    f.__name__: f
    for f in (base, closed, oracle, oracle_think, base_k10, think, steps, tools, combined, combined_guard, graph, verify)
}
