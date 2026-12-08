"""Text normalisation shared by the archive, the reasoning tools and the evaluation."""

from __future__ import annotations

import unicodedata

def normalize_text(text: str) -> str:
    """Lowercase and strip diacritics."""
    nfkd = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))
