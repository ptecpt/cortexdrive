"""Checks for folder indexing and citations; no model needed."""

import tempfile
import zipfile
from pathlib import Path

from cortex import ingest
from cortex.engine import CortexEngine

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def write_docx(path: Path) -> None:
    def p(text, style=""):
        props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"

    table = f"<w:tbl><w:tr><w:tc>{p('Sala')}</w:tc><w:tc>{p('12')}</w:tc></w:tr></w:tbl>"
    # a localised style ID: only the stored name says it is a heading
    styles = f'<w:styles xmlns:w="{W}"><w:style w:styleId="Ttulo1"><w:name w:val="heading 1"/></w:style></w:styles>'
    body = p("Prazos", "Ttulo1") + p("Dura 18 meses.") + table
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
        z.writestr("word/styles.xml", styles)


# Every chunk stays within the budget, whatever the script, and nothing is lost
long_texts = ["palavra comum. " * 400, "项目的预算为四万二千欧元分两期支付" * 200, "| 4821 | 12,50 € |\n" * 300, "x" * 5000,
              "😀" * 900]
for text in long_texts:
    got = ingest.chunk("um nome de ficheiro " * 40, [(("Título",), "", [text])])
    assert len(got) > 1 and all(ingest.estimate(t) <= ingest.CHUNK_TOKENS for t, _ in got), text[:20]
    kept = "".join("".join(t.split("\n", 1)[1].split()) for t, _ in got)
    assert kept == "".join(text.split()), text[:20]

# Markdown: front matter out, headings in the context, a "#" inside a code fence is not a heading
md = "---\ntags: [a]\n---\n# Projeto\n\n## Orçamento\n\nSão 40 euros.\n\n```\n# comentário\n```\n\n# Outro\n\nFim."
sections = ingest.extract(".md", md.encode())
assert [s[0] for s in sections] == [("Projeto", "Orçamento"), ("Outro",)] and "# comentário" in sections[0][2][-1]
assert "tags" not in str(sections)

with tempfile.TemporaryDirectory() as tmp:
    docs = Path(tmp) / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / ".obsidian").mkdir()
    (docs / ".obsidian" / "hidden.md").write_text("segredo", encoding="utf-8")
    (docs / "sub" / "alvorada.md").write_text("# Projeto Alvorada\n\n## Orçamento\n\nSão 42000 euros.", encoding="utf-8")
    (docs / "duna.txt").write_text("O projeto Duna custa 9600 euros.", encoding="utf-8")
    (docs / "broken.pdf").write_bytes(b"not a pdf")
    write_docx(docs / "contrato.docx")

    engine = CortexEngine(Path(tmp) / "k.db")
    learned = engine.learn("Um facto aprendido à mão sobre o Corvo.")
    report = engine.index(docs)
    assert sorted(report.added) == ["contrato.docx", "duna.txt", "sub/alvorada.md"], report
    assert [n for n, _ in report.skipped] == ["broken.pdf"] and not report.updated and not report.removed

    def where(query):
        ids = [i for i, _ in engine.archive.search(query, 1)]
        return ids[0], ingest.citations(engine.archive.con, ids)[0]

    assert where("orçamento Alvorada")[1] == "sub/alvorada.md § Projeto Alvorada > Orçamento"
    assert where("contrato meses")[1] == "contrato.docx § Prazos" and where("Sala 12")[1] == "contrato.docx § Prazos"
    assert where("Corvo") == (learned, "")
    duna = where("Duna")[0]

    # Nothing changed: nothing is redone
    again = engine.index(docs)
    assert (again.added, again.updated, again.removed, again.unchanged) == ([], [], [], 3)

    # One changed, one deleted, one new: the rest keeps its IDs and the learned fact stays
    (docs / "sub" / "alvorada.md").write_text("# Projeto Alvorada\n\nAgora são 50000 euros.", encoding="utf-8")
    (docs / "contrato.docx").unlink()
    (docs / "novo.md").write_text("O projeto Farol começa em maio.", encoding="utf-8")
    report = engine.index(docs)
    assert (report.added, report.updated, report.removed) == (["novo.md"], ["sub/alvorada.md"], ["contrato.docx"])
    assert where("Duna")[0] == duna and where("Corvo") == (learned, "") and engine.count() == 4
    assert not engine.archive.search("meses", 5) and not engine.archive.search("42000", 5)

    # A file that can no longer be read keeps its previous version
    (docs / "duna.txt").write_bytes(b"\xff\xfe\x00broken")
    assert [n for n, _ in engine.index(docs).skipped] == ["broken.pdf", "duna.txt"] and where("Duna")[0] == duna

    # A fact that reuses the ID of a removed chunk does not inherit its citation
    (docs / "novo.md").unlink()
    (docs / "zz.md").write_text("Texto final sobre Zebra.", encoding="utf-8")
    engine.index(docs)
    last = where("Zebra")[0]
    (docs / "zz.md").unlink()
    engine.index(docs)
    reused = engine.learn("Facto novo sobre Girafa.")
    assert reused == last and where("Girafa") == (reused, "")

    # Another folder, a missing folder or an empty one never deletes anything
    before = engine.count()
    other = Path(tmp) / "other"
    other.mkdir()
    (other / "a.md").write_text("x", encoding="utf-8")
    empty = Path(tmp) / "empty"
    empty.mkdir()
    for folder in (other, empty, Path(tmp) / "missing"):
        try:
            engine.index(folder)
        except ValueError:
            pass
        else:
            raise AssertionError(f"indexed {folder}")
    for path in docs.rglob("*"):
        if path.is_file():
            path.unlink()
    try:
        engine.index(docs)
    except ValueError:
        pass
    else:
        raise AssertionError("an empty folder removed everything")
    assert engine.count() == before

    # excerpts: the context line is dropped, the one holding the answer comes first
    from cortex.engine import CortexResponse

    res = CortexResponse("q", "9600", ["a > b\nnada", "duna\ncusta 9600 euros", "solto"], 0.0, 0,
                         citations=["a.md § b", "duna.txt", ""])
    assert res.excerpts() == [("duna.txt", "custa 9600 euros"), ("a.md § b", "nada"), ("", "solto")]

    # build_knowledge forgets the files
    engine.build_knowledge(["Só este."])
    assert ingest.citations(engine.archive.con, [0]) == [""]
    engine.close()

print("test_ingest_unit: OK")
