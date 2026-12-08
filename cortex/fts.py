"""SQLite FTS5 (BM25) archive."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from cortex.text import STOPWORDS, normalize_text

# Unicode words: the compass tokenizer is ASCII-only and would split names like "Małgorzata".
_WORD_RE = re.compile(r"\w+(?:[._-]\w+)*")
_CREATE = "CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(text, tokenize='unicode61 remove_diacritics 2')"


class FtsArchive:
    def __init__(self, path: str | Path, max_df: int | None = None, prefixes: bool = False) -> None:
        """With `prefixes` a longer word is also searched without its last two letters (plurals, conjugations)."""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path))
        self.max_df = max_df
        self.prefixes = prefixes
        self._df: dict[str, int] | None = None

    def build(self, texts: list[str]) -> None:
        """Replace the archive; each text gets its list position as ID."""
        with self.con:
            self.con.execute("BEGIN")  # sqlite3 does not open one for DROP: a failed build must keep the old data
            self.con.execute("DROP TABLE IF EXISTS facts_fts")
            self.con.execute(_CREATE)
            self.con.executemany("INSERT INTO facts_fts(rowid, text) VALUES (?, ?)", enumerate(texts))
        self._df = None

    def add(self, text: str) -> int:
        """Append one text, searchable at once. Returns its ID."""
        with self.con:
            self.con.execute(_CREATE)
            rowid = self.con.execute("SELECT coalesce(max(rowid) + 1, 0) FROM facts_fts").fetchone()[0]
            self.con.execute("INSERT INTO facts_fts(rowid, text) VALUES (?, ?)", (rowid, text))
        self._df = None
        return rowid

    def count(self) -> int:
        try:
            return self.con.execute("SELECT count(*) FROM facts_fts").fetchone()[0]
        except sqlite3.OperationalError:
            return 0

    def _doc_freq(self) -> dict[str, int]:
        if self._df is None:
            self.con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main, facts_fts, row)")
            self._df = dict(self.con.execute("SELECT term, doc FROM temp.vocab"))
        return self._df

    def search(self, query: str, k: int = 5) -> list[tuple[int, str]]:
        """BM25 over an OR of the query words, skipping words found in more than `max_df` texts."""
        words = _WORD_RE.findall(query.lower())
        words = list(dict.fromkeys([w for w in words if w not in STOPWORDS and len(w) > 1] or words))
        if self.max_df is not None:
            df = self._doc_freq()
            words = [w for w in words if df.get(normalize_text(w), 0) <= self.max_df] or words
        if not words:
            return []
        terms = [f'"{w}"' for w in words]
        if self.prefixes:
            # shortcut: suits languages that change word endings; others only gain nothing
            terms += [f'"{w[:max(4, len(w) - 2)]}"*' for w in words if len(w) >= 5 and w.isalpha()]
        return self.con.execute(
            "SELECT rowid, text FROM facts_fts WHERE facts_fts MATCH ? ORDER BY bm25(facts_fts) LIMIT ?",
            (" OR ".join(terms), k),
        ).fetchall()

    def close(self) -> None:
        self.con.close()
