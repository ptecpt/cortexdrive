"""Production path: the model reads the language, code checks structured contracts and does exact arithmetic.

Design: docs/design/2026-12-04-limpeza-regras-design.md. No word lists and no regexes over the question or the
answers. `reasoning.combined` stays as the measured evaluation path.
"""

from __future__ import annotations

import re

from cortex.reasoning import (
    _EXTRACT_TOKENS, _GROUNDED, _NUDGE, _PLAN_GUARDED, MAX_NUDGES, Context, _json, _prompt, _schema, _text, clean_answer,
)
from cortex.text import normalize_text

_RULES = (
    "Answer the question using only the paragraphs given, in as few words as possible, with no explanation. "
    "You may combine facts from several paragraphs. For yes/no questions answer yes or no. "
    "A paragraph may start with its document and headings: when these mark a document as revoked, replaced or "
    "out of date, answer from the current one. "
)
_SUB = _RULES + "found: true when the paragraphs give the answer, false when they do not state it."
_FINAL = _RULES + "found: false when the paragraphs do not give the answer; never guess."
# `answer` first: asked for `found` first, the model said false and then wrote the right answer anyway
_ANSWER = _schema({"answer": _text(200), "found": {"type": "boolean"}})
_TOOLS = (
    "Extract from the paragraphs the values needed to answer the question. A program, not you, will compare dates "
    "and do arithmetic.\n"
    "operation: none (the answer is read directly); earliest / latest (which item has the earlier / later date); "
    "largest / smallest (which item has the bigger / smaller quantity: one item for each, with its number); "
    "longest_span / shortest_span (who lived or lasted longer / shorter); same (yes/no: do the items have the same "
    "value); difference; sum.\n"
    "For each option the question compares add one item. label: the option's name as written in the question, never "
    "an intermediate entity (when comparing films by their director's birth, the labels are the films). "
    "date: the date being compared, as year, month, day, with null for the parts not stated and a negative year "
    "before Christ; for lifespans date is the start and end_date the end. When only the year is stated, date is still "
    "filled in: that year, with month null and day null. number: the quantity for largest, smallest, difference or sum, "
    "written without thousands separators (one thousand five hundred is 1500). value: the text being compared for "
    "same, in the same words for equal things. Use null for anything the paragraphs do not state. Never guess."
)
# The question's own search plus up to 4 more of 5 hits each; ingest.CHUNK_TOKENS counts on this many at most
MAX_PARAGRAPHS = 20
_PART = {"type": ["integer", "null"]}
_DATE = _schema({"year": _PART, "month": _PART, "day": _PART})
# The largest JSON allowed, all digits, is about 1,350 tokens (below _EXTRACT_TOKENS).
# shortcut: as in the evaluation, more than 6 options are cut to 6. Integers have no schema bound: a cut reply is
# unparsable and falls back to a direct answer.
# `number` before the text copy and dates never null: with more paragraphs the model wrote the value as text only and
# the computation silently did not run (docs/design/2026-12-05-escala-design.md)
_EXTRACTION = _schema(
    {
        "operation": {"type": "string", "enum": ["none", "earliest", "latest", "longest_span", "shortest_span",
                                                 "same", "difference", "sum", "largest", "smallest"]},
        "items": {
            "type": "array",
            "maxItems": 6,
            "items": _schema({"label": _text(80), "number": {"type": ["number", "null"]},
                              "value": {"anyOf": [_text(30), {"type": "null"}]}, "date": _DATE, "end_date": _DATE}),
        },
    }
)
_DIRECTION = (
    "A question asks to pick one of several things by comparing their dates. Say whether the thing it asks for is the "
    "one with the EARLIER date or the LATER date. Older, born first, died first, released first: earlier. Younger, born "
    "later, released more recently: later. Words inside names and titles do not count. "
    "asks:first, in a few words, what the question asks about the dates. wanted: then, earlier or later."
)
# `asks` first: choosing straight away, the model read "younger" and "died later" as earlier
_WANTED = _schema({"asks": _text(80), "wanted": {"type": "string", "enum": ["earlier", "later"]}})


def written(answer: str, paragraphs: list[tuple[int, str]]) -> bool:
    """The answer is literally in the paragraphs, whatever the language."""
    needle = normalize_text(answer).strip()
    text = normalize_text(" ".join(t for _, t in paragraphs))
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", text) is not None


def _found(ctx: Context, system: str, question: str, paragraphs: list[tuple[int, str]]) -> str | None:
    """The model's answer, or None when it says the paragraphs do not give one."""
    data = _json(ctx.llm(system, _prompt(question, paragraphs), schema=_ANSWER, num_predict=400))
    text = str(data.get("answer") or "").strip().rstrip(".")
    return text if data.get("found") is True and text else None


def _hops(question: str, ctx: Context, yes_no: bool = False, max_hops: int = 4) -> list[tuple[int, str]]:
    """Search for the question, then guarded search -> partial answer -> next search.

    Returns what the searches returned, the question's own first, MAX_PARAGRAPHS at most.
    """
    notes: list[str] = []
    asked: set[str] = set()
    seen: dict[int, str] = dict(ctx.find(question))
    last, nudge, nudges = None, "", 0
    while len(asked) < max_hops:
        noted = "\n".join(notes) or "(none)"
        plan = ctx.llm(_PLAN_GUARDED, f"Question: {question}\nNotes:\n{noted}{nudge}").strip()
        nudge = ""
        if notes and plan.upper().startswith("FINAL:"):  # the protocol the planner prompt defines
            final = (plan[6:].replace("*", "").strip().splitlines() or [""])[-1].strip().strip('"').rstrip(".")
            # A yes or no is never written in the paragraphs; FINAL only stops, the answer is worked out below
            unwritten = not yes_no and not written(final, list(seen.items()))
            if nudges < MAX_NUDGES and (last is None or unwritten):
                nudge, nudges = _NUDGE, nudges + 1
                continue
            break
        sub = plan[7:].strip() if plan.upper().startswith("SEARCH:") else question
        if sub.lower() in asked:
            if nudges < MAX_NUDGES:
                nudge, nudges = _NUDGE, nudges + 1
                continue
            break
        asked.add(sub.lower())
        hits = ctx.find(sub)
        seen.update(hits)
        last = _found(ctx, _SUB, sub, hits)
        notes.append(f"- {sub} -> {'not found' if last is None else last}")
    return list(seen.items())[:MAX_PARAGRAPHS]


def _date(value: object) -> tuple[int, int, int] | None:
    """(year, month, day), 0 for an unstated month or day; None without a year or with a part out of range."""
    if not isinstance(value, dict) or type(value.get("year")) is not int:
        return None
    parts = [value["year"]]
    for key, top in (("month", 12), ("day", 31)):
        part = value.get(key)
        if part is not None and (type(part) is not int or not 1 <= part <= top):
            return None
        parts.append(part or 0)
    return parts[0], parts[1], parts[2]


def _number(value: object) -> float | None:
    return value if type(value) in (int, float) else None


def _string(value: object) -> str | None:
    return normalize_text(value).strip() or None if isinstance(value, str) else None


# operation -> (field it needs, reader)
_NEEDS = {
    "earliest": [("date", _date)], "latest": [("date", _date)],
    "longest_span": [("date", _date), ("end_date", _date)], "shortest_span": [("date", _date), ("end_date", _date)],
    "difference": [("number", _number)], "sum": [("number", _number)], "same": [("value", _string)],
    "largest": [("number", _number)], "smallest": [("number", _number)],
}


def compute(operation: str, items: list[dict]) -> str | None:
    """Exact comparison or arithmetic; None unless at least two options have everything and one of them wins."""
    need = _NEEDS.get(operation)
    if not need or len(items) < 2:
        return None
    rows = [[read(i.get(key)) for key, read in need] for i in items]
    if any(v is None for row in rows for v in row):
        return None  # a comparison with a missing option is a guess
    labels = [str(i.get("label", "")) for i in items]
    if operation == "same":
        return "yes" if len({row[0] for row in rows}) == 1 else "no"
    if operation in ("difference", "sum"):
        total = abs(rows[0][0] - rows[1][0]) if operation == "difference" else sum(row[0] for row in rows)
        return f"{total:.12g}"
    if operation.endswith("_span"):
        keys = [(e[0] - s[0]) + (e[1] - s[1]) / 12 + (e[2] - s[2]) / 365 for s, e in rows]
    else:
        keys = [row[0] for row in rows]
    best = (min if operation in ("earliest", "shortest_span", "smallest") else max)(keys)
    winners = {label for key, label in zip(keys, labels) if key == best}
    return winners.pop() if len(winners) == 1 else None  # a tie is not decided by the labels' order


def _named(question: str, items: list[dict]) -> bool:
    """Every option is named in the question, as the extraction was asked: whole, or by a word of its own.

    Without this the model compared or added unrelated numbers it had read, and code obliged.
    """
    labels = [normalize_text(str(i.get("label", ""))) for i in items]
    shared = set.intersection(*(set(label.split()) for label in labels))
    asked = [(0, question)]
    return all(written(label, asked) or any(len(w) >= 4 and w not in shared and written(w, asked) for w in label.split())
               for label in labels)


def _compare(question: str, ctx: Context, paragraphs: list[tuple[int, str]]) -> tuple[str | None, bool]:
    """(computed answer, gap): gap is a comparison or sum of two or more options that code could not settle."""
    data = _json(ctx.llm(_TOOLS, _prompt(question, paragraphs), schema=_EXTRACTION, num_predict=_EXTRACT_TOKENS))
    operation = data.get("operation", "none")
    items = [i for i in data.get("items") or [] if isinstance(i, dict)]
    if operation in _NEEDS and len(items) >= 2 and not _named(question, items):
        return None, False  # not what the question compares: the final call answers
    # either end: a tie at one does not settle which the question wants
    if operation in ("earliest", "latest") and (compute("earliest", items) or compute("latest", items)):
        operation = wanted(question, ctx, operation)
    computed = compute(operation, items)
    return computed, computed is None and operation in _NEEDS and len(items) >= 2


def wanted(question: str, ctx: Context, operation: str) -> str:
    """A separate call for the direction: the extracting model kept picking `earliest` for "younger"."""
    # No presence penalty: it may push the model off words the question already used ("later")
    reply = _json(ctx.llm(_DIRECTION, f"Question: {question}", schema=_WANTED, num_predict=120,
                          presence_penalty=0.0)).get("wanted")
    return {"earlier": "earliest", "later": "latest"}.get(reply, operation)


def answer(question: str, ctx: Context, abstain: bool = True, yes_no: bool = False) -> str | None:
    """The answer, or None when the paragraphs found do not give one.

    abstain=False keeps the evaluation's final prompt, which forbids abstaining: for measuring the cleanup only.
    """
    paragraphs = _hops(question, ctx, yes_no)
    ctx.retrieved = {i for i, _ in paragraphs}
    if not paragraphs:  # nothing read: whatever the model wrote would not come from the archive
        return None
    computed, gap = _compare(question, ctx, paragraphs)
    if computed:
        return computed
    if abstain:  # asked anyway, the model picked one of the options it had no value for
        return None if gap else _found(ctx, _FINAL, question, paragraphs)
    return clean_answer(ctx.llm(_GROUNDED, _prompt(question, paragraphs)))
