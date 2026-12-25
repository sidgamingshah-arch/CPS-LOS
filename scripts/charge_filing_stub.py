#!/usr/bin/env python3
"""
A standard-library stand-in for a charge registry (or the bank's filing relay) that receives Helix's charge filings
(U4 lane a, decision-service's charge filing outbox). Test-only: it binds an OS-assigned port on the host it is given
and never reaches anything else. It names no real registry.

It answers the `helix.charge-filing/1` post per Idempotency-Key with a `helix.charge-filing.ack/1` body, by MODE:

  REGISTERED   {status REGISTERED, registryReference derived from the Idempotency-Key, registeredOn today}
  REJECTED     {status REJECTED, errors[{code, message}]}
  RECEIVED     {status RECEIVED}                                    (a SYNC endpoint must not answer this)
  ECHO         {status REGISTERED, ...} echoing a WRONG filing key
  NOREF        {status REGISTERED} with no registry reference
  FAIL500:<n>  500 for the first n posts of that (endpoint, key), then REGISTERED
  E400         400 with a plain error body
  E302         302 to another address (a redirect Helix must never follow)
  SLOW:<ms>    sleeps before answering REGISTERED (longer than the endpoint's timeout)
  EICAR        200 whose body is the EICAR test string (the DMS integrity scan quarantines it)
  OVERSIZED    200 whose body is larger than the outbox's answer bound
  GARBLED      200 whose body is not JSON at all (an HTML error page)
  BADSTATUS    200 {status MAYBE} echoing the key (a status outside the vocabulary)

The registry reference is derived from the Idempotency-Key, so a re-post answers the same reference. The request is
recorded BEFORE any sleep, so a caller can see a post that is still waiting for its answer.

Control (JSON):
  POST /_mode      {"default": "<MODE>", "byKey": {"<idempotency key>": "<MODE>"},
                    "byEndpoint": {"<X-Helix-Endpoint>": "<MODE>"}}   (endpoint first, then key, then default)
  POST /_reset     forget every recorded request and counter
  GET  /_requests  every post received: path, headers, the body's sha256, the body (text), the time

Used by scripts/e2e_charge_filing.py (imported: `FilingStub(host).start()`); runnable alone for manual checks:
  python3 scripts/charge_filing_stub.py [--host 127.0.0.1]
"""
import argparse
import datetime
import hashlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EICAR = r"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))


def _free_port(host):
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((host, 0))
            p = s.getsockname()[1]
        if p not in RESERVED:
            return p
    raise RuntimeError("no free port outside the reserved ranges")


class FilingStub:
    def __init__(self, host="127.0.0.1", url_host=None, port=None):
        self.host = host
        self.url_host = url_host or host
        self.port = port or _free_port(host)
        self.lock = threading.Lock()
        self.requests = []
        self.counts = {}
        self.default = "REGISTERED"
        self.by_key = {}
        self.by_endpoint = {}
        self.server = None

    @property
    def base(self):
        return f"http://{self.url_host}:{self.port}"

    def mode_for(self, key, endpoint=None):
        with self.lock:
            if endpoint in self.by_endpoint:
                return self.by_endpoint[endpoint]
            if key in self.by_key:
                return self.by_key[key]
            return self.default

    def set_mode(self, default=None, by_key=None, by_endpoint=None):
        with self.lock:
            if by_endpoint is not None:
                self.by_endpoint.update(by_endpoint)
            if default is not None:
                self.default = default
            if by_key is not None:
                self.by_key.update(by_key)

    def reset(self):
        with self.lock:
            self.requests = []
            self.counts = {}

    def received(self, key=None, endpoint=None):
        with self.lock:
            return [r for r in self.requests if (key is None or r["headers"].get("idempotency-key") == key)
                    and (endpoint is None or r["headers"].get("x-helix-endpoint") == endpoint)]

    def start(self):
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, status, body=b"", ctype="application/json", extra=None):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                # one request per connection: a stopped stub never answers again over a kept-alive connection
                self.send_header("Connection", "close")
                self.close_connection = True
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def _json(self, status, obj):
                self._send(status, json.dumps(obj).encode())

            def do_GET(self):
                if self.path.startswith("/_requests"):
                    self._json(200, stub.received())
                else:
                    self._json(404, {"error": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                if self.path == "/_mode":
                    m = json.loads(raw or b"{}")
                    stub.set_mode(m.get("default"), m.get("byKey"), m.get("byEndpoint"))
                    return self._json(200, {"ok": True})
                if self.path == "/_reset":
                    stub.reset()
                    return self._json(200, {"ok": True})
                headers = {k.lower(): v for k, v in self.headers.items()}
                key = headers.get("idempotency-key")
                endpoint = headers.get("x-helix-endpoint")
                with stub.lock:
                    ck = (endpoint, key)
                    stub.counts[ck] = stub.counts.get(ck, 0) + 1
                    nth = stub.counts[ck]
                    stub.requests.append({"path": self.path, "headers": headers, "sha256": hashlib.sha256(raw).hexdigest(),
                                          "body": raw.decode("utf-8", "replace"), "at": time.time(), "nth": nth})
                mode = stub.mode_for(key, endpoint)
                ref = "REG-" + hashlib.sha256(str(key).encode()).hexdigest()[:12].upper()
                today = datetime.date.today().isoformat()

                def registered(echo=key, reference=ref):
                    out = {"contract": "helix.charge-filing.ack/1", "filingKey": echo, "status": "REGISTERED",
                           "registeredOn": today, "errors": []}
                    if reference is not None:
                        out["registryReference"] = reference
                    return out

                if mode == "REGISTERED":
                    return self._json(200, registered())
                if mode == "REJECTED":
                    return self._json(200, {"contract": "helix.charge-filing.ack/1", "filingKey": key,
                                            "status": "REJECTED",
                                            "errors": [{"code": "E_ASSET_DESCRIPTION",
                                                        "message": "the stub refuses this asset description"},
                                                       {"code": "not a code", "message": "free text"}]})
                if mode == "RECEIVED":
                    return self._json(200, {"contract": "helix.charge-filing.ack/1", "filingKey": key,
                                            "status": "RECEIVED"})
                if mode == "ECHO":
                    return self._json(200, registered(echo="WRONG-" + str(key)))
                if mode == "NOREF":
                    return self._json(200, registered(reference=None))
                if mode.startswith("FAIL500:"):
                    if nth <= int(mode.split(":", 1)[1]):
                        return self._send(500, b'{"error":"stub outage"}')
                    return self._json(200, registered())
                if mode == "E400":
                    return self._send(400, b'{"error":"stub refuses this filing"}')
                if mode == "E302":
                    return self._send(302, b"", extra={"Location": "http://127.0.0.2:9/elsewhere"})
                if mode.startswith("SLOW:"):
                    time.sleep(int(mode.split(":", 1)[1]) / 1000.0)
                    try:
                        return self._json(200, registered())
                    except Exception:
                        return None
                if mode == "EICAR":
                    # a well-formed REGISTERED ack (right key, reference, today's date), then a newline and the raw
                    # signature: the outbox's parser would read the ack (trailing bytes are ignored), so only the
                    # quarantine check BEFORE the parse keeps it from landing REGISTERED
                    return self._send(200, json.dumps(registered()).encode() + b"\n" + EICAR.encode())
                if mode == "GARBLED":
                    return self._send(200, b"<html><body>502 Bad Gateway (upstream)</body></html>", ctype="text/html")
                if mode == "BADSTATUS":
                    return self._json(200, {"contract": "helix.charge-filing.ack/1", "filingKey": key,
                                            "status": "MAYBE"})
                if mode == "OVERSIZED":
                    big = json.dumps(dict(registered(), padding="x" * 400_000)).encode()
                    return self._send(200, big)
                return self._send(500, b'{"error":"unknown stub mode"}')

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer((self.host, self.port), H)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Test-only charge registry stub for the charge filing outbox.")
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    s = FilingStub(a.host).start()
    print(f"charge filing stub listening on {s.base}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
