"""Invented documents (a rowing club in PT, a school library in EN) for retrieval and abstention, in both modes.

Written before the code they check and not used to tune it: revoked documents, other word forms, no shared words,
largest / smallest, absent facts.

    python -X utf8 analysis/retrieval_cases.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ".")
sys.path.insert(0, "analysis")
from cases40 import abstained, right
from cortex.engine import NOT_FOUND, CortexEngine

DOCS = {
    "pt": {
        "quotas.md": "# Quotas (em vigor desde 2026)\n\n## Valor\n\nA quota mensal de sócio é de 18 euros.\n\n"
                     "## Pagamento\n\nA quota paga-se até ao dia 8 de cada mês.",
        "quotas-antigas.md": "# Quotas 2023 (ANULADO)\n\n## Valor\n\nA quota mensal de sócio é de 12 euros.\n\n"
                             "## Pagamento\n\nA quota paga-se até ao dia 20 de cada mês.",
        "barcos.md": "# Barcos\n\n## Gaivota\n\nO barco Gaivota custou 9 400 euros.\n\n## Lontra\n\n"
                     "O barco Lontra custou 13 750 euros.\n\n## Reservas\n\nAs reservas de embarcações fazem-se "
                     "com a Marta Quintela.",
        "treinos.md": "# Treinos\n\nOs juvenis treinam às quartas e sábados. O treinador dos juvenis é o Nuno Barroca."
                      "\n\nQuando há vento forte ninguém vai para a água.",
    },
    "en": {
        "loans.md": "# Lending rules (current)\n\n## Loan period\n\nPupils may keep a book for 21 days.",
        "loans-old.md": "# Lending rules 2022 (WITHDRAWN)\n\n## Loan period\n\nPupils may keep a book for 14 days.",
        "rooms.md": "# Rooms\n\nThe reading room seats 36 people. The study room seats 12 people.\n\n"
                    "Printing costs 0.05 pounds per page.",
        "staff.md": "# Staff\n\nThe head librarian is Priya Raman. Late fees are waived only by the head librarian.",
    },
}
# (language, question, accepted answers or None when the documents do not say)
CASES = [
    ("pt", "Qual é o valor da quota mensal?", ["18", "18 euros"]),
    ("pt", "Até que dia tenho de pagar a quota?", ["8", "dia 8"]),
    ("pt", "Qual barco foi mais caro, o Gaivota ou o Lontra?", ["Lontra"]),
    ("pt", "Quanto custaram os dois barcos juntos?", ["23150", "23 150", "23 150 euros"]),
    ("pt", "Com quem se reserva uma embarcação?", ["Marta Quintela"]),
    ("pt", "Quem treina os juvenis?", ["Nuno Barroca"]),
    ("pt", "O clube tem sauna?", None),
    ("pt", "Quanto custa alugar o pavilhão?", None),
    ("en", "How long may a pupil keep a borrowed book?", ["21", "21 days"]),
    ("en", "Which room has fewer seats, the reading room or the study room?", ["study room", "the study room"]),
    ("en", "I printed 40 pages, what do I owe?", ["2", "2 pounds", "£2", "2.00 pounds"]),
    ("en", "Who can waive a late fee?", ["Priya Raman", "head librarian", "the head librarian"]),
    ("en", "Does the library lend laptops?", None),
]


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engines = {}
        for lang, docs in DOCS.items():
            folder = Path(tmp) / lang
            folder.mkdir()
            for name, text in docs.items():
                (folder / name).write_text(text, encoding="utf-8")
            engines[lang] = CortexEngine(Path(tmp) / f"{lang}.db")
            engines[lang].index(folder)
        for mode in ("ask", "ask_routed"):
            score = 0
            for lang, question, accepted in CASES:
                got = getattr(engines[lang], mode)(question).answer
                none = got == NOT_FOUND or abstained(got)
                ok = none if accepted is None else not none and right(got, accepted)
                score += ok
                if not ok:
                    print(f"  wrong {mode} {question} -> {got!r}", flush=True)
            print(f"{mode}: {score}/{len(CASES)}", flush=True)
        for engine in engines.values():
            engine.close()


if __name__ == "__main__":
    main()
