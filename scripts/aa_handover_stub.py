#!/usr/bin/env python3
"""
A FAKE external data hub for origination-service's Account Aggregator re-check (U3 lane d, round 2). It is not the hub,
holds no consent and calls no provider: it answers origination's one call to the hub, `POST /api/external-data/retrieve`,
with whatever handover the suite set, so the suite can hand origination an answer the real hub would never hand over
(no `aaConsent` block, or a statement period outside the consent's) and prove origination refuses to land it.

    POST /api/external-data/retrieve   -> 200 with the JSON body set by /__answer (404 {"message"} when none is set)
    POST /__answer    {answer}         the handover to give (verbatim)
    GET  /__hits      every retrieve received: {body (parsed JSON), headers}
    POST /__reset     forget the answer and the hits
    GET  /health

Binds 127.0.0.1 on an OS-assigned port (never 8080-8093 or 8101-8110). Import it: `stub = aa_handover_stub.Stub()`
(a daemon thread; `stub.base`, `stub.answer(obj)`, `stub.hits()`, `stub.stop()`); or `python3
scripts/aa_handover_stub.py --port 0`.
"""
import argparse
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))


def _free_port(host="127.0.0.1"):
    for _ in range(50):
        with socket.socket() as s:
            s.bind((host, 0))
            p = s.getsockname()[1]
        if p not in RESERVED:
            return p
    raise RuntimeError("no free port")


class Stub:
    def __init__(self, host="127.0.0.1", port=0):
        self.host = host
        self.port = port or _free_port(host)
        self._answer = None
        self._hits = []
        self._lock = threading.Lock()
        stub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")   # one request per connection: no stale keep-alive reuse
                self.close_connection = True
                self.end_headers()
                self.wfile.write(data)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    return json.loads(raw.decode() or "null")
                except ValueError:
                    return raw.decode(errors="replace")

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, {"status": "UP"})
                if self.path == "/__hits":
                    with stub._lock:
                        return self._send(200, list(stub._hits))
                return self._send(404, {"message": "not found"})

            def do_POST(self):
                body = self._body()
                if self.path == "/__answer":
                    with stub._lock:
                        stub._answer = body
                    return self._send(200, {"ok": True})
                if self.path == "/__reset":
                    with stub._lock:
                        stub._answer, stub._hits = None, []
                    return self._send(200, {"ok": True})
                if self.path == "/api/external-data/retrieve":
                    with stub._lock:
                        stub._hits.append({"body": body, "headers": dict(self.headers)})
                        ans = stub._answer
                    if ans is None:
                        return self._send(404, {"message": "the fake hub holds no handover"})
                    return self._send(200, ans)
                return self._send(404, {"message": "not found"})

        self._server = ThreadingHTTPServer((host, self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.base = f"http://{host}:{self.port}"

    def answer(self, obj):
        with self._lock:
            self._answer = obj

    def hits(self):
        with self._lock:
            return list(self._hits)

    def stop(self):
        self._server.shutdown()
        self._server.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    s = Stub(port=a.port)
    print(f"aa_handover_stub on {s.base}", flush=True)
    threading.Event().wait()
