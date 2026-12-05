"""Point 20: folder indexing and citations on an invented corpus, and the API's overhead and memory.

Design: docs/design/2026-12-05-produto-design.md. The corpus (examples/docs_corpus.json) is written out as .md, .txt,
.docx and .pdf files in a temporary folder.

    python -X utf8 analysis/docs_check.py [search] [prompt] [scale] [model] [api]    # all by default

`prompt`, `model` and `api` need Ollama.
"""

import argparse
import hashlib
import io
import json
import random
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import ollama
import psutil

sys.path.insert(0, ".")
from cortex import ingest, production
from cortex.engine import CortexEngine
from cortex.reasoning import LLM, _prompt
from cortex.text import normalize_text

CORPUS, CASES = Path("examples/docs_corpus.json"), Path("examples/docs_cases.jsonl")
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(spec: dict, path: Path) -> None:
    def p(text, style=""):
        props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{props}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"

    rows = "".join("<w:tr>" + "".join(f"<w:tc>{p(c)}</w:tc>" for c in row) + "</w:tr>" for row in spec["table"])
    styles = "".join(f'<w:style w:styleId="H{n}"><w:name w:val="heading {n}"/></w:style>' for n in (1, 2))
    body = (p(spec["title"], "H1") + p(spec["heading"], "H2") + "".join(map(p, spec["body"]))
            + f"<w:tbl>{rows}</w:tbl>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
        z.writestr("word/styles.xml", f'<w:styles xmlns:w="{W}">{styles}</w:styles>')


def pdf(pages: list[list[str]], path: Path) -> None:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    for lines in pages:
        page = writer.add_blank_page(612, 792)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        text = "".join(f"0 -14 Td ({line}) Tj " for line in lines)
        stream.set_data(f"BT /F1 9 Tf 30 760 Td {text}ET".encode("cp1252"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with open(path, "wb") as out:
        writer.write(out)


def write_corpus(folder: Path) -> None:
    for spec in json.loads(CORPUS.read_text(encoding="utf-8")):
        path = folder / spec["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if spec["format"] == "docx":
            docx(spec, path)
        elif spec["format"] == "pdf":
            pdf(spec["pages"], path)
        else:
            path.write_text(spec["text"], encoding="utf-8")


def cases() -> list[dict]:
    return [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]


def label(case: dict) -> str:
    return f"{case['file']} {case['place']}".strip()


def holds(case: dict, citation: str, text: str) -> bool:
    return citation == label(case) and normalize_text(case["key"]) in normalize_text(text)


def build(tmp: Path) -> CortexEngine:
    write_corpus(tmp / "docs")
    engine = CortexEngine(tmp / "k.db")
    report = engine.index(tmp / "docs")
    print(f"indexed {len(report.added)} files, {engine.count()} chunks, skipped {report.skipped}")
    return engine


def search(engine: CortexEngine) -> None:
    hits, wrong = 0, []
    for case in cases():
        found = engine.archive.search(case["question"], 5)
        labels = ingest.citations(engine.archive.con, [i for i, _ in found])
        if any(holds(case, c, t) for c, (_, t) in zip(labels, found)):
            hits += 1
        else:
            wrong.append((case["id"], [c for c, (_, t) in zip(labels, found) if normalize_text(case["key"]) in
                                       normalize_text(t)]))
    print(f"[3] gold chunk with the right citation in the top 5: {hits}/{len(cases())}; misses {wrong}")


def prompt() -> None:
    """The worst request: 20 chunks cut by the real code, in the extraction prompt."""
    random.seed(1)
    table = "\n".join(f"| {random.randint(1000, 9999)} | {random.randint(10, 99)},{random.randint(10, 99)} € | "
                      f"2027-0{random.randint(1, 9)}-1{random.randint(0, 9)} |" for _ in range(1500))
    texts = {
        "PT prose": Path("docs/design/2026-12-05-escala-design.md").read_text(encoding="utf-8"),
        "EN prose": Path("README.md").read_text(encoding="utf-8"),
        "Chinese": "项目的预算为四万二千欧元，分两期支付。团队由两名工程师组成，计划于明年三月交付。" * 400,
        "number table": table,
        # point 21: what the estimate was not measured on
        "emoji": "Estado 🚀✅ ok 👨‍👩‍👧‍👦 🇵🇹 👍🏽 🔥🔥🔥 📈 " * 400,
        "Thai": "โครงการมีงบประมาณสี่หมื่นสองพันยูโรและจะส่งมอบในเดือนมีนาคมปีหน้า " * 200,
        "Burmese": "စီမံကိန်း၏ ဘတ်ဂျက်မှာ ယူရို လေးသောင်းနှစ်ထောင်ဖြစ်ပြီး မတ်လတွင် ပေးအပ်မည်။ " * 200,
        "Tibetan": "ལས་འཆར་གྱི་འགྲོ་གྲོན་ལ་ཡུ་རོ་ཁྲི་བཞི་དང་ཉིས་སྟོང་ཡོད། " * 200,
        "Ethiopic": "የፕሮጀክቱ በጀት አርባ ሁለት ሺህ ዩሮ ሲሆን በመጋቢት ወር ይረከባል። " * 200,
        "math symbols": "𝔸 ⊕ 𝔹 ≝ ∮ ⟨ψ|𝓗|φ⟩ ⇝ ℵ₀ ⊄ ∯ ⌬ " * 400,
    }
    question = "Qual dos projetos é entregue primeiro, o Duna ou o Corvo, e com que orçamento?"
    llm = LLM()
    for name, text in texts.items():
        chunks = ingest.chunk("ficheiro", [((), "", ingest._paragraphs(text * 3))])
        worst = sorted(chunks, key=lambda c: -ingest.estimate(c[0]))[:20]
        assert len(worst) == 20, (name, len(worst))
        llm.reset()
        try:
            llm(production._TOOLS, _prompt(question, [(i, c[0]) for i, c in enumerate(worst)]), num_predict=1,
                num_ctx=6144)
            print(f"[5] {name}: {llm.max_prompt_tokens} prompt tokens (limit 4744)")
        except ollama.ResponseError as error:  # Ollama refuses a prompt over num_ctx
            print(f"[5] {name}: REFUSED, over 6144 tokens ({error.status_code})")
        time.sleep(1)


def scale(tmp: Path) -> None:
    """500 Markdown files plus one PDF, in a fresh process so that its memory can be read."""
    folder = tmp / "many"
    folder.mkdir()
    for i in range(500):
        (folder / f"nota{i:03d}.md").write_text(
            f"# Nota {i}\n\n## Estado\n\n" + f"O item {i} está em curso e custa {i * 37} euros. " * 30,
            encoding="utf-8")
    pdf([["Pagina de ensaio."] * 20] * 50, folder / "anexo.pdf")
    code = ("import sys, time, psutil; sys.path.insert(0, '.')\n"
            "from cortex.engine import CortexEngine\n"
            "e = CortexEngine(sys.argv[2])\n"
            "for _ in range(2):\n"
            "    t = time.perf_counter(); r = e.index(sys.argv[1])\n"
            "    print(len(r.added), r.unchanged, len(r.skipped), round(time.perf_counter() - t, 2))\n"
            "m = psutil.Process().memory_info()\n"
            "print(round(m.private / 2**20), round(m.peak_wset / 2**20), 'pypdf' in sys.modules)\n")
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(folder), str(tmp / "many.db")],
                         capture_output=True, text=True, check=True).stdout.split("\n")
    print(f"[6] first run: added unchanged skipped seconds = {out[0]}; second: {out[1]}")
    print(f"[6] private MB, peak working set MB, pypdf loaded = {out[2]}")


def model(engine: CortexEngine) -> None:
    """Every second case through `ask`: 20 questions."""
    right, rows = 0, []
    chosen = cases()[::2]
    for case in chosen:
        res = engine.ask(case["question"])
        got = normalize_text(res.answer)
        correct = any(normalize_text(a) in got for a in case["answers"])
        cited = any(holds(case, c, s) for c, s in zip(res.citations, res.sources))
        right += correct and cited
        rows.append(res.seconds)
        print(f"{case['id']} {res.seconds:5.1f}s calls={res.llm_calls} src={len(res.sources)} correct={correct} "
              f"cited={cited} | {case['question']} -> {res.answer[:70]}")
        time.sleep(1)
    print(f"[4] correct with the right excerpt cited: {right}/{len(chosen)}; median "
          f"{sorted(rows)[len(rows) // 2]:.1f} s; largest prompt {engine.llm.max_prompt_tokens}")


def api(tmp: Path, engine: CortexEngine) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-X", "utf8", "server.py", "--db", str(tmp / "k.db"), "--port",
                                str(port)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        process.stdout.readline()
        server = psutil.Process(process.pid)

        def post(question, name="cortexdrive", stream=False):
            body = {"model": name, "stream": stream, "messages": [{"role": "user", "content": question}]}
            request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", json.dumps(body).encode(),
                                             {"Content-Type": "application/json"})
            return urllib.request.urlopen(request, timeout=300)

        overhead = []
        for case in cases()[1:20:2]:
            start = time.perf_counter()
            reply = json.load(post(case["question"]))
            overhead.append((time.perf_counter() - start) * 1000 - reply["cortex"]["seconds"] * 1000)
            time.sleep(1)
        print(f"[7] HTTP overhead over the engine's own time, 10 requests: median {sorted(overhead)[5]:.0f} ms, "
              f"max {max(overhead):.0f} ms (the engine's time is rounded to 10 ms)")
        for question in ("Escreve uma quadra sobre o mar.", "Write a four-line poem about rain.",
                         "Escreve uma frase sobre o outono."):
            start, first = time.perf_counter(), None
            with post(question, "cortexdrive-router", True) as response:
                for line in response:
                    if first is None and line.startswith(b"data: {") and json.loads(line[6:])["choices"][0][
                            "delta"].get("content"):
                        first = time.perf_counter() - start
            print(f"[7] creative: first text {first:.2f} s, total {time.perf_counter() - start:.2f} s")
            time.sleep(1)
        maps = [m.path.lower() for m in server.memory_maps()]
        print(f"[8] server private {server.memory_info().private / 2**20:.0f} MB; pypdf or numpy loaded: "
              f"{any('numpy' in m or 'pypdf' in m for m in maps)}")
        listening = {c.laddr.ip for c in server.net_connections() if c.status == psutil.CONN_LISTEN}
        print(f"[9] listening on {listening}")
    finally:
        process.terminate()
        process.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("blocks", nargs="*")
    blocks = parser.parse_args().blocks or ["search", "prompt", "scale", "model", "api"]
    for path in (CORPUS, CASES):
        print(path, hashlib.sha256(path.read_bytes()).hexdigest()[:12])
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        engine = build(tmp)
        try:
            for block in blocks:
                {"search": lambda: search(engine), "prompt": prompt, "scale": lambda: scale(tmp),
                 "model": lambda: model(engine), "api": lambda: api(tmp, engine)}[block]()
                sys.stdout.flush()
        finally:
            engine.close()


if __name__ == "__main__":
    main()
