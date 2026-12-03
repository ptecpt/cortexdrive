"""Text normalisation shared by the archive, the reasoning tools and the evaluation."""

from __future__ import annotations

import unicodedata

# Common Portuguese & English function words, left out of searches
STOPWORDS = frozenset({
    "a", "o", "os", "as", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "por", "para", "com", "sem", "sob", "sobre",
    "e", "ou", "mas", "que", "qual", "quais", "quem", "onde", "quando", "como",
    "porque", "porquê", "é", "são", "era", "foi", "ser", "estar", "está", "estão",
    "ter", "tem", "têm", "há", "the", "an", "and", "or", "of", "in", "on", "at",
    "to", "for", "with", "by", "from", "is", "are", "was", "were", "be", "been",
    "what", "which", "who", "where", "when", "how", "why", "does", "do", "did",
    "this", "that", "these", "those", "it", "its", "their", "his", "her",
})


def normalize_text(text: str) -> str:
    """Lowercase and strip diacritics."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))
