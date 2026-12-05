"""Index a folder of documents into the archive, with a citation for every chunk.

Design: docs/design/2026-12-05-produto-design.md. The chunk text goes into the same FTS5 table as every other fact;
which file and section or page it came from is kept in side tables.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import sqlite3
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from cortex.fts import _CREATE, FtsArchive

# Estimated tokens per chunk, context line included: the deep path puts up to 20 chunks plus a 1,400 token reply in
# a 6,144 token window (measurements in the design).
CHUNK_TOKENS = 190
CONTEXT_TOKENS = 50
MAX_BYTES = 20 * 1024 * 1024
SUFFIXES = {".md", ".txt", ".docx", ".pdf"}

_TABLES = (
    "CREATE TABLE IF NOT EXISTS doc_root(path TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS doc_files(path TEXT PRIMARY KEY, hash TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS doc_chunks(id INTEGER PRIMARY KEY, path TEXT NOT NULL, place TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS doc_chunks_path ON doc_chunks(path)",
)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# (headings above the text, "p. 3" or "", paragraphs)
Section = tuple[tuple[str, ...], str, list[str]]


@dataclass
class Report:
    added: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (file, why)


def estimate(text: str) -> int:
    """Tokens without calling the model, in any language: letters and spaces by UTF-8 bytes / 3, the rest 1 each.

    Digits and symbols are about one token each for this model; counting bytes alone let a table of numbers overflow.
    """
    words = symbols = 0
    for ch in text:
        if ch.isalpha() or ch.isspace():
            words += len(ch.encode("utf-8", "replace"))
        else:
            symbols += 1
    return (words + 2) // 3 + symbols


def _split(text: str, limit: int) -> list[str]:
    """Cut at a sentence end, else at a space, else anywhere (some scripts use no spaces)."""
    pieces = []
    while estimate(text) > limit:
        low, high = 1, len(text)  # the longest prefix within the limit
        while low < high:
            mid = (low + high + 1) // 2
            low, high = (mid, high) if estimate(text[:mid]) <= limit else (low, mid - 1)
        head = text[:low]
        cut = 0
        for pattern in (r"[.!?](?=\s)|[。！？]", r"\s"):
            ends = [m.end() for m in re.finditer(pattern, head)]
            if ends and ends[-1] > low // 2:
                cut = ends[-1]
                break
        cut = cut or low
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    return [p for p in [*pieces, text] if p]


def chunk(stem: str, sections: list[Section]) -> list[tuple[str, str]]:
    """(text to index, place) pairs. The text starts with a context line: file name and headings."""
    out = []
    for headings, page, paragraphs in sections:
        context = " > ".join([stem, *headings])
        if estimate(context) > CONTEXT_TOKENS:
            context = _split(context, CONTEXT_TOKENS)[0]
        place = page or ("§ " + " > ".join(headings) if headings else "")
        room = CHUNK_TOKENS - estimate(context) - 1
        body = ""
        for piece in (p for paragraph in paragraphs for p in _split(paragraph.strip(), room)):
            joined = f"{body}\n{piece}" if body else piece
            if estimate(joined) > room:
                out.append((f"{context}\n{body}", place))
                joined = piece
            body = joined
        if body:
            out.append((f"{context}\n{body}", place))
    return out


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def _markdown(text: str) -> list[Section]:
    text = re.sub(r"\A---\r?\n.*?\r?\n---\r?\n", "", text, flags=re.S)
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []
    fence = ""

    def flush() -> None:
        if paragraphs := _paragraphs("\n".join(lines)):
            sections.append((tuple(t for _, t in stack), "", paragraphs))
        lines.clear()

    for line in text.splitlines():
        mark = re.match(r"\s*(```|~~~)", line)
        if mark and (not fence or mark[1] == fence):
            fence = "" if fence else mark[1]
        heading = None if fence else re.match(r"(#{1,6})\s+(.*)", line)
        if heading:
            flush()
            level = len(heading[1])
            stack[:] = [h for h in stack if h[0] < level] + [(level, heading[2].strip().rstrip("#").strip())]
        else:
            lines.append(line)
    flush()
    return sections


def _xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if archive.getinfo(name).file_size > MAX_BYTES:
        raise ValueError("too large once unpacked")
    return ElementTree.fromstring(archive.read(name))


def _docx(data: bytes) -> list[Section]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        body = _xml(archive, "word/document.xml").find(f"{_W}body")
        styles = _xml(archive, "word/styles.xml") if "word/styles.xml" in archive.namelist() else None
    levels: dict[str, int] = {}
    for style in [] if styles is None else styles.iter(f"{_W}style"):
        # the stored name of a built-in style is English ("heading 1") whatever the language of Word
        name = style.find(f"{_W}name")
        named = re.fullmatch(r"heading ([1-9])", "" if name is None else name.get(f"{_W}val", ""), re.I)
        outline = style.find(f"{_W}pPr/{_W}outlineLvl")
        if named:
            levels[style.get(f"{_W}styleId", "")] = int(named[1])
        elif outline is not None and outline.get(f"{_W}val", "9") != "9":
            levels[style.get(f"{_W}styleId", "")] = int(outline.get(f"{_W}val")) + 1

    def text(node: ElementTree.Element) -> str:
        parts = {f"{_W}tab": " ", f"{_W}br": "\n"}
        return "".join(e.text or "" if e.tag == f"{_W}t" else parts.get(e.tag, "") for e in node.iter()).strip()

    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    paragraphs: list[str] = []

    def flush() -> None:
        if paragraphs:
            sections.append((tuple(t for _, t in stack), "", list(paragraphs)))
        paragraphs.clear()

    def walk(node: ElementTree.Element) -> None:
        for child in node:
            if child.tag == f"{_W}p":
                style = child.find(f"{_W}pPr/{_W}pStyle")
                level = None if style is None else levels.get(style.get(f"{_W}val", ""))
                line = text(child)
                if level and line:
                    flush()
                    stack[:] = [h for h in stack if h[0] < level] + [(level, line)]
                elif line:
                    paragraphs.append(line)
            elif child.tag == f"{_W}tbl":
                rows = [" | ".join(text(c) for c in row.findall(f"{_W}tc")) for row in child.iter(f"{_W}tr")]
                if rows:
                    paragraphs.append("\n".join(rows))
            else:  # content controls and the like wrap paragraphs and tables
                walk(child)

    if body is not None:
        walk(body)
    flush()
    return sections


def _pdf(data: bytes) -> list[Section]:
    # pypdf loads numpy through optional imports; one math thread keeps ~480 MB from being reserved
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # a damaged file is reported once, as skipped

    sections: list[Section] = []
    for number, page in enumerate(PdfReader(io.BytesIO(data)).pages, 1):
        if paragraphs := _paragraphs(page.extract_text() or ""):
            sections.append(((), f"p. {number}", paragraphs))
    return sections


def extract(suffix: str, data: bytes) -> list[Section]:
    if suffix == ".docx":
        return _docx(data)
    if suffix == ".pdf":
        return _pdf(data)
    text = data.decode("utf-8-sig")
    return _markdown(text) if suffix == ".md" else [((), "", _paragraphs(text))]


def _scan(root: Path) -> list[Path]:
    """Documents under `root`, without hidden entries or links that lead outside it."""

    def fail(error: OSError) -> None:
        # a folder that cannot be listed would look like deleted files
        raise ValueError(f"Cannot read {error.filename}: nothing was changed.")

    found = []
    for folder, folders, names in os.walk(root, onerror=fail):
        folders[:] = [d for d in folders if not d.startswith(".")]
        for name in names:
            path = Path(folder) / name
            # "~$" is the lock file Word leaves beside an open document
            if (path.suffix.lower() in SUFFIXES and not name.startswith((".", "~$"))
                    and path.resolve().is_relative_to(root)):
                found.append(path)
    return sorted(found)


def _remove(con: sqlite3.Connection, name: str) -> None:
    con.execute("DELETE FROM facts_fts WHERE rowid IN (SELECT id FROM doc_chunks WHERE path = ?)", (name,))
    con.execute("DELETE FROM doc_chunks WHERE path = ?", (name,))
    con.execute("DELETE FROM doc_files WHERE path = ?", (name,))


def index(archive: FtsArchive, folder: str | Path) -> Report:
    """Bring the archive up to date with `folder`. Facts that did not come from a file are never touched.

    shortcut: a file is redone only when its content changes, not when this chunking code changes.
    """
    root = Path(folder).resolve()
    if not root.is_dir():
        raise ValueError(f"Not a folder: {folder}")
    files = _scan(root)
    con = archive.con
    with con:
        for statement in (_CREATE, *_TABLES):
            con.execute(statement)
    stored = con.execute("SELECT path FROM doc_root").fetchone()
    if stored and Path(stored[0]) != root:
        raise ValueError(f"This database indexes {stored[0]}. Use another --db for {root}.")
    known = dict(con.execute("SELECT path, hash FROM doc_files"))
    if known and not files:
        raise ValueError(f"No documents found in {root}: nothing was removed.")

    report = Report()
    present = set()
    for path in files:
        name = path.relative_to(root).as_posix()
        present.add(name)
        try:
            if path.stat().st_size > MAX_BYTES:
                raise ValueError(f"larger than {MAX_BYTES // 2**20} MB")
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if known.get(name) == digest:
                report.unchanged += 1
                continue
            chunks = chunk(path.stem, extract(path.suffix.lower(), data))
            if not chunks:
                raise ValueError("no text found (a scanned document?)")
        except Exception as error:  # one broken file must not stop the rest; its old version stays
            report.skipped.append((name, f"{type(error).__name__}: {error}"))
            continue
        with con:  # text and citation rows change together: IDs are reused after a delete
            con.execute("BEGIN IMMEDIATE")
            _remove(con, name)
            first = con.execute("SELECT coalesce(max(rowid) + 1, 0) FROM facts_fts").fetchone()[0]
            for rowid, (text, place) in enumerate(chunks, first):
                # replace: a surrogate from a broken PDF cannot be stored
                text = text.encode("utf-8", "replace").decode()
                con.execute("INSERT INTO facts_fts(rowid, text) VALUES (?, ?)", (rowid, text))
                con.execute("INSERT OR REPLACE INTO doc_chunks VALUES (?, ?, ?)", (rowid, name, place))
            con.execute("INSERT INTO doc_files VALUES (?, ?)", (name, digest))
        (report.updated if name in known else report.added).append(name)

    with con:
        con.execute("BEGIN IMMEDIATE")
        for name in sorted(set(known) - present):
            _remove(con, name)
            report.removed.append(name)
        if not stored and present:
            con.execute("INSERT INTO doc_root VALUES (?)", (str(root),))
    archive._df = None
    return report


def clear(con: sqlite3.Connection) -> None:
    """Forget where chunks came from (the archive is about to be rebuilt)."""
    with con:
        for table in ("doc_root", "doc_files", "doc_chunks"):
            con.execute(f"DROP TABLE IF EXISTS {table}")


def citations(con: sqlite3.Connection, ids: list[int]) -> list[str]:
    """One label per ID, such as "notes/a.md § Budget"; empty for a fact that did not come from a file."""
    if not ids or not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'doc_chunks'").fetchone():
        return [""] * len(ids)
    marks = ",".join("?" * len(ids))
    rows = {i: f"{path} {place}".strip()
            for i, path, place in con.execute(f"SELECT id, path, place FROM doc_chunks WHERE id IN ({marks})", ids)}
    return [rows.get(i, "") for i in ids]
