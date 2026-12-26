#!/usr/bin/env python3
"""
A CONTRACT STUB of a UDIN verification relay (U2c, docs/INTEGRATIONS.md §2h). It is not the ICAI service, holds no real
member's record, and answers the relay's wire contract only so the http verifier can be driven end to end.

    POST /verify      {"udin", "membershipNumber"} -> by the current mode:
                        verified    200 {"status":"VERIFIED"}                (default)
                        not_found   200 {"status":"NOT_FOUND"}
                        error500    500 {"message":"..."}
                        nocontent   204, no body
                        unknown     200 {"status":"MAYBE"}
                        malformed   200 a body that is not JSON
                        trailing    200 {"status":"VERIFIED"} followed by more text (malformed)
                        duplicate   200 {"status":"NOT_FOUND","status":"VERIFIED"}  (a key named twice: unusable)
                        oversize    200 {"status":"VERIFIED", "pad": <6 KB>}  (over the 4 KB cap)
                        redirect    302 Location: /landing                    (never to be followed)
                        slow        sleeps `delay` s (default 6) BEFORE the headers, then verified
                        slowbody    sends the headers and the first byte at once, then stalls `delay` s (default 6)
    GET  /landing     the redirect target: counted, so a suite can assert it was never hit
    POST /__mode      {mode, delay?}
    GET  /__hits      every request received: {path, body (parsed JSON or raw text), headers}
    POST /__reset     forget the mode and the hits
    GET  /health

Binds 127.0.0.1 on an OS-assigned port (never 8080-8093 or 8101-8110). Standalone: `python3 scripts/udin_stub.py
--port 0`; or import it: `stub = udin_stub.Stub()` (a daemon thread; `stub.base`, `stub.set(mode, delay)`,
`stub.hits()`, `stub.stop()`).
"""
import argparse
import json
import socket
import threading
import time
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
        self.mode, self.delay = "verified", 6.0
        self._hits = []
        self._lock = threading.Lock()
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, code, body=b"", ctype="application/json", extra=None):
                self.send_response(code)
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                if code != 204:
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                if body and code != 204:
                    self.wfile.write(body)

            def _record(self, raw):
                try:
                    body = json.loads(raw.decode()) if raw else None
                except ValueError:
                    body = raw.decode(errors="replace")
                with stub._lock:
                    stub._hits.append({"path": self.path, "body": body, "headers": {k.lower(): v for k, v in self.headers.items()}})

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, b'{"status":"UP"}')
                if self.path == "/__hits":
                    with stub._lock:
                        return self._send(200, json.dumps(stub._hits).encode())
                if self.path == "/landing":
                    self._record(b"")
                    return self._send(200, b'{"status":"VERIFIED"}')
                self._send(404, b"{}")

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                raw = self.rfile.read(n) if n else b""
                if self.path == "/__mode":
                    m = json.loads(raw.decode() or "{}")
                    stub.mode = m.get("mode", stub.mode)
                    stub.delay = float(m.get("delay", stub.delay))
                    return self._send(200, b"{}")
                if self.path == "/__reset":
                    with stub._lock:
                        stub._hits = []
                    stub.mode, stub.delay = "verified", 6.0
                    return self._send(200, b"{}")
                self._record(raw)
                mode = stub.mode
                if mode == "not_found":
                    return self._send(200, b'{"status":"NOT_FOUND"}')
                if mode == "error500":
                    return self._send(500, b'{"message":"relay failure /internal/path?token=secret"}')
                if mode == "nocontent":
                    return self._send(204)
                if mode == "unknown":
                    return self._send(200, b'{"status":"MAYBE"}')
                if mode == "malformed":
                    return self._send(200, b"<html>not json</html>", ctype="text/html")
                if mode == "trailing":
                    return self._send(200, b'{"status":"VERIFIED"} <html>after the object</html>')
                if mode == "duplicate":
                    return self._send(200, b'{"status":"NOT_FOUND","status":"VERIFIED"}')
                if mode == "oversize":
                    return self._send(200, json.dumps({"status": "VERIFIED", "pad": "x" * 6000}).encode())
                if mode == "redirect":
                    return self._send(302, b"{}", extra={"Location": f"http://{stub.host}:{stub.port}/landing"})
                if mode == "slow":
                    time.sleep(stub.delay)
                    return self._send(200, b'{"status":"VERIFIED"}')
                if mode == "slowbody":
                    body = b'{"status":"VERIFIED"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body[:1])
                    self.wfile.flush()
                    time.sleep(stub.delay)
                    try:
                        self.wfile.write(body[1:])
                    except OSError:
                        pass
                    return None
                return self._send(200, b'{"status":"VERIFIED"}')

            def log_message(self, *a):
                pass

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass  # a client that timed out and closed (the slow modes) is expected, not an error

        self.srv = Quiet((host, self.port), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://{self.host}:{self.port}"

    def set(self, mode, delay=None):
        self.mode = mode
        if delay is not None:
            self.delay = float(delay)

    def hits(self, path=None):
        with self._lock:
            return [h for h in self._hits if path is None or h["path"] == path]

    def reset(self):
        with self._lock:
            self._hits = []
        self.mode, self.delay = "verified", 6.0

    def stop(self):
        try:
            self.srv.shutdown()
        except Exception:  # noqa: BLE001
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    s = Stub(a.host, a.port)
    print(f"udin_stub listening on {s.base}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()


if __name__ == "__main__":
    main()
