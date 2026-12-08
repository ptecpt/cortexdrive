"""Checks for the local API over real sockets with a scripted engine; no model needed."""

import http.client
import json
import socket
import threading
from pathlib import Path

import server
from cortex.engine import NOT_FOUND, CortexResponse


class FakeEngine:
    open_engines = 0

    def __init__(self, path, model):
        assert model == "m"
        FakeEngine.open_engines += 1

    def ask(self, question):
        if question == "boom":
            raise ConnectionError("Ollama is not running")
        return CortexResponse(question, "9600 euros", ["duna\ncusta 9600 euros", "solto"], 1.234, 5,
                              citations=["duna.txt", ""])

    def ask_routed(self, question, on_text=None, **options):
        FakeEngine.options = options
        for piece in ("Uma ", "quadra."):
            if on_text:
                on_text(piece)
        return CortexResponse(question, "Uma quadra.", [], 0.5, 2, "creative")

    def close(self):
        FakeEngine.open_engines -= 1


api = server.Server(0, Path("unused.db"), "m", engine=FakeEngine)
port = api.server_address[1]
assert api.server_address[0] == "127.0.0.1"
threading.Thread(target=api.serve_forever, daemon=True).start()


def call(method, path, body=None, **headers):
    con = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {k.replace("_", "-"): v for k, v in headers.items()}
    if body is not None:
        headers.setdefault("Content-Type", "application/json")
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
    con.request(method, path, body, headers)
    res = con.getresponse()
    data = res.read().decode()
    con.close()
    return res.status, data, res


def ask(question, model="cortexdrive-documents", **more):
    return {"model": model, "messages": [{"role": "user", "content": "antes"}, {"role": "assistant", "content": "x"},
                                         {"role": "user", "content": question}], **more}


status, page, res = call("GET", "/")
assert status == 200 and "created with love by PTec" in page
assert "default-src 'none'" in res.getheader("Content-Security-Policy") and "innerHTML" not in page
status, docs, res = call("GET", "/docs")
assert status == 200 and "<script" not in docs and "default-src 'none'" in res.getheader("Content-Security-Policy")
assert all(name in docs for name in server.MODELS) and NOT_FOUND in docs
status, data, _ = call("GET", "/v1/models")
assert [m["id"] for m in json.loads(data)["data"]] == ["cortexdrive", "cortexdrive-documents"]

status, data, _ = call("POST", "/v1/chat/completions", ask("Quanto custa o Duna?", temperature=2))
reply = json.loads(data)
content = reply["choices"][0]["message"]["content"]
assert status == 200 and content == "9600 euros\n\nExcerpts read / Excertos lidos:\n[1] duna.txt", content
assert reply["cortex"]["answer"] == "9600 euros" and reply["cortex"]["seconds"] == 1.23
assert reply["cortex"]["sources"][0] == {"citation": "duna.txt", "excerpt": "custa 9600 euros"}
# the "parts" form of a message
parts = {"model": "cortexdrive-documents", "messages": [{"role": "user", "content": [{"type": "text", "text": "Olá"}]}]}
assert call("POST", "/v1/chat/completions", parts)[0] == 200


def events(data):
    return [json.loads(line[6:]) for line in data.splitlines() if line.startswith("data: {")]


note = server._citation_block(CortexResponse("q", "x", [], 0, 0, "creative"))
for model, want in (("cortexdrive", ["", "Uma ", "quadra.", note]),
                    ("cortexdrive-router", ["", "Uma ", "quadra.", note]),  # the old name still works
                    ("cortexdrive-documents", ["", "9600 euros\n\nExcerpts read / Excertos lidos:\n[1] duna.txt"])):
    status, data, _ = call("POST", "/v1/chat/completions", ask("faz", model, stream=True))
    got = events(data)
    assert status == 200 and data.rstrip().endswith("data: [DONE]")
    assert [e["choices"][0]["delta"].get("content") for e in got[:-1]] == want
    assert got[-1]["choices"][0]["finish_reason"] == "stop" and got[-1]["cortex"]["answer"]

# The page's checkboxes reach the router; anything but a real boolean keeps the default
for sent, want in (({}, (True, False, False)), ({"documents": False, "web": True, "think": True}, (False, True, True)),
                   ({"documents": "no", "web": "yes", "think": 1}, (True, False, False))):
    assert call("POST", "/v1/chat/completions", ask("q", "cortexdrive", **sent))[0] == 200
    assert tuple(FakeEngine.options[k] for k in ("documents", "web", "think")) == want, sent

# An answer given with nothing read says so, creative ones included
assert "No excerpts read" in server._citation_block(CortexResponse("q", "12", [], 0.1, 4))
assert "No excerpts read" in server._citation_block(CortexResponse("q", "Uma quadra.", [], 0.1, 2, "creative"))
fine = CortexResponse("q", NOT_FOUND, [], 0.1, 0)
assert not fine.unread and server._citation_block(fine) == ""

# Engine failures are reported and leave the server usable
status, data, _ = call("POST", "/v1/chat/completions", ask("boom"))
assert status == 502 and "Ollama" in data
status, data, _ = call("POST", "/v1/chat/completions", ask("boom", stream=True))
assert events(data)[-1]["error"]["message"].startswith("ConnectionError")
assert FakeEngine.open_engines == 0 and not api.lock.locked()

# Only local requests
good = ask("q")
for headers in ({"Host": "evil.example"}, {"Host": f"evil.example:{port}"}, {"Origin": "http://evil.example"},
                {"Origin": "null"}, {"Origin": f"https://localhost:{port}"}):
    assert call("POST", "/v1/chat/completions", good, **headers)[0] == 403, headers
    assert call("GET", "/v1/models", **headers)[0] == 403, headers
for origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
    assert call("POST", "/v1/chat/completions", good, Origin=origin)[0] == 200
assert call("POST", "/v1/chat/completions", good, Content_Type="text/plain")[0] == 415
assert call("POST", "/v1/chat/completions", b"[1]")[0] == 400
assert call("POST", "/v1/chat/completions", b"not json")[0] == 400
assert call("POST", "/v1/chat/completions", ask("q", "other"))[0] == 404
assert call("POST", "/v1/chat/completions", {"model": "cortexdrive", "messages": []})[0] == 400
assert call("GET", "/../server.py")[0] == 404

# A body announced as too large is refused without being read
with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
    raw.sendall(f"POST /v1/chat/completions HTTP/1.0\r\nHost: localhost:{port}\r\n"
                "Content-Type: application/json\r\nContent-Length: 5000000\r\n\r\n".encode())
    assert b" 413 " in raw.recv(200)

try:
    server.Server(port, Path("unused.db"), "m")
except OSError:
    pass
else:
    raise AssertionError("two servers on the same port")

# The real OpenAI client, when it happens to be installed
try:
    from openai import OpenAI
except ImportError:
    print("openai client not installed: skipped")
else:
    client = OpenAI(base_url=f"http://127.0.0.1:{port}/v1", api_key="unused", max_retries=0)
    assert [m.id for m in client.models.list()] == list(server.MODELS)
    done = client.chat.completions.create(model="cortexdrive-documents", messages=good["messages"])
    assert done.choices[0].message.content.startswith("9600 euros")
    pieces = client.chat.completions.create(model="cortexdrive", messages=good["messages"], stream=True)
    assert "".join(c.choices[0].delta.content or "" for c in pieces) == "Uma quadra." + note

api.shutdown()
api.server_close()
print("test_server_unit: OK")
