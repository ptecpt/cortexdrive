"""Local OpenAI-compatible API and web page for CortexDrive. Listens on 127.0.0.1 only.

    python server.py [--db data/cortex.db] [--port 8710]

Design: docs/design/2026-12-05-produto-design.md.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
import uuid
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from cortex.engine import CortexEngine, CortexResponse
from cortex.reasoning import MODEL

ROOT = Path(__file__).resolve().parent
# model name -> engine method
MODELS = {"cortexdrive": "ask_routed", "cortexdrive-documents": "ask"}
ALIASES = {"cortexdrive-router": "cortexdrive"}  # the router's name while it was opt-in
PAGES = {"/": "web.html", "/docs": "docs.html"}
MAX_BODY = 1 << 20


def _citation_block(res: CortexResponse) -> str:
    """Appended to the answer so that any client shows where it was read."""
    if res.unread:
        return "\n\nNo excerpts read: not from your documents. / Nenhum excerto lido: não vem dos teus documentos."
    labels = list(dict.fromkeys(c for c, _ in res.excerpts() if c))
    if not labels:
        return ""
    web = "\n\nUses the internet, check the links. / Usa a internet, confirma nas ligações." if res.route == "web" else ""
    return web + "\n\nExcerpts read / Excertos lidos:\n" +"\n".join(f"[{n}] {c}" for n, c in enumerate(labels, 1))


def _details(res: CortexResponse) -> dict:
    return {"answer": res.answer, "route": res.route, "seconds": round(res.seconds, 2), "llm_calls": res.llm_calls,
            "unread": res.unread, "sources": [{"citation": c, "excerpt": e} for c, e in res.excerpts()]}


def _question(messages: object) -> str:
    """The text of the last user message; the rest of the conversation is ignored."""
    for message in reversed(messages if isinstance(messages, list) else []):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):  # the "parts" form
                content = " ".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
            return content.strip() if isinstance(content, str) else ""
    return ""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows reuse lets a second server take the same port without any error
    allow_reuse_address = False

    def __init__(self, port: int, db: Path, model: str, engine=CortexEngine) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.db, self.model, self.engine = db, model, engine
        self.lock = threading.Lock()  # one question at a time: one GPU, one SQLite writer
        port = self.server_address[1]
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}


class Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 30  # seconds for any socket read or write, so a stalled client cannot hold the engine

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if content_type.startswith("text/html"):
            # no request can leave the page for another server, whatever a document contains
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "font-src data:; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"error": {"message": message, "type": "invalid_request_error"}})

    def _local(self) -> bool:
        """Refuses other sites open in the browser, including ones that rebind their name to 127.0.0.1."""
        origin = self.headers.get("Origin")
        if self.headers.get("Host") in self.server.hosts and (
                origin is None or origin.removeprefix("http://") in self.server.hosts):
            return True
        self._error(403, "Only local requests are accepted.")
        return False

    def do_GET(self) -> None:
        if not self._local():
            return
        if self.path in PAGES:
            self._send(200, (ROOT / "cortex" / PAGES[self.path]).read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/v1/models":
            self._json(200, {"object": "list", "data": [
                {"id": name, "object": "model", "created": 0, "owned_by": "cortexdrive"} for name in MODELS]})
        else:
            self._error(404, "Not found.")

    def do_POST(self) -> None:
        if not self._local():
            return
        if self.path != "/v1/chat/completions":
            return self._error(404, "Not found.")
        # a web page can send other types to another origin without asking first
        if self.headers.get_content_type() != "application/json":
            return self._error(415, "The body must be application/json.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if length < 0:
            return self._error(411, "Content-Length is required.")
        if length > MAX_BODY:
            return self._error(413, "The body is too large.")
        try:
            request = json.loads(self.rfile.read(length))
            name, question = request.get("model"), _question(request.get("messages"))
        except (ValueError, AttributeError, RecursionError):
            return self._error(400, "The body is not a JSON object.")
        if isinstance(name, str):
            name = ALIASES.get(name, name)
        if not isinstance(name, str) or name not in MODELS:
            return self._error(404, f"Unknown model. Use one of: {', '.join(MODELS)}.")
        if not question:
            return self._error(400, "No user message.")
        head = {"id": f"chatcmpl-{uuid.uuid4().hex}", "created": int(time.time()), "model": name}
        # the page's checkboxes; only the router has them
        options = {} if MODELS[name] == "ask" else {"documents": request.get("documents") is not False,
                                                    "web": request.get("web") is True,
                                                    "think": request.get("think") is True}
        (self._stream if request.get("stream") else self._complete)(head, partial(self._ask, MODELS[name], question,
                                                                                 **options))

    def _ask(self, method: str, question: str, on_text=None, **options: bool) -> CortexResponse:
        with self.server.lock:
            engine = self.server.engine(self.server.db, model=self.server.model)  # SQLite: one thread per connection
            try:
                if method == "ask":
                    return engine.ask(question)
                return engine.ask_routed(question, on_text, **options)
            finally:
                engine.close()

    def _complete(self, head: dict, ask: Callable[..., CortexResponse]) -> None:
        try:
            res = ask()
        except Exception as error:  # Ollama not running, model missing, damaged database
            return self._error(502, f"{type(error).__name__}: {error}")
        message = {"role": "assistant", "content": res.answer + _citation_block(res)}
        self._json(200, {**head, "object": "chat.completion", "cortex": _details(res),
                         "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]})

    def _stream(self, head: dict, ask: Callable[..., CortexResponse]) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def event(data: dict) -> None:
            self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
            self.wfile.flush()

        def delta(content: dict, finish: str | None = None, **extra) -> None:
            event({**head, "object": "chat.completion.chunk", **extra,
                   "choices": [{"index": 0, "delta": content, "finish_reason": finish}]})

        streamed = False

        def on_text(text: str) -> None:  # only written answers call this
            nonlocal streamed
            streamed = True
            delta({"content": text})

        try:
            delta({"role": "assistant", "content": ""})
            try:
                res = ask(on_text=on_text)
            except Exception as error:  # includes ConnectionError from a stopped Ollama, which is also an OSError
                event({"error": {"message": f"{type(error).__name__}: {error}", "type": "server_error"}})
                return
            tail = ("" if streamed else res.answer) + _citation_block(res)
            if tail:
                delta({"content": tail})
            delta({}, "stop", cortex=_details(res))
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:  # the client went away or stopped reading
            self.close_connection = True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "cortex.db")
    parser.add_argument("--port", type=int, default=8710)
    parser.add_argument("--model", default=MODEL, help="Ollama model")
    args = parser.parse_args()
    with Server(args.port, args.db, args.model) as server:
        print(f"CortexDrive on http://127.0.0.1:{server.server_address[1]}  (Ctrl+C stops it)", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
