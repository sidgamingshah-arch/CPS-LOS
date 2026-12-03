#!/usr/bin/env python3
"""
A CONTRACT STUB of a bank's own internal rating system (roadmap D1, docs/INTEGRATIONS.md "Internal rating system
adapter"). No real bank system is reachable from here; this server speaks the generic contract CPS's adapter uses so
the adapter can be exercised end to end. It is not a rating model: every grade it returns is either one a test asked
for (POST /control/answer) or a fixed default.

    POST /ratings/requests     the OUTBOUND half: CPS's mapped request. Answers per the plan for the deal:
                               RATED (grade, pd, rationale, approvalStatus, approvedBy, ratedAt, externalRef,
                               idempotencyKey) · PENDING · INSUFFICIENT_DATA (missingFields) · REJECTED ·
                               an HTTP status (e.g. 503) · or, while /control/down is on, 503.
                               Every answer echoes receivedSha256 — the sha256 of the exact bytes received — so a
                               caller can prove the logged payload hash is the hash of what arrived.
    POST /control/answer       {applicationReference, answer:{status, grade, pd, ...}} — the plan for that deal
                               (sticky until replaced; {"answer": null} clears it)
    POST /control/down         {down: true|false} — answer 503 to every rating request while on
    GET  /requests             every request received: {requestId, applicationReference, sha256, body}
    GET  /health

It binds 127.0.0.1 only. Run it standalone on an OS-assigned port (it prints the port):

    python3 scripts/internal_rating_stub.py --port 0

or import it: `server, port = internal_rating_stub.serve(0)` (a daemon thread; `server.shutdown()` to stop).
Never on 8080-8093 or 8101-8110 (the shared stack and the built-in modules).
"""
import argparse
import hashlib
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))

STATE = {"down": False, "plans": {}, "requests": [], "counter": 0}
LOCK = threading.Lock()
DEFAULT_ANSWER = {"status": "RATED", "grade": "IRS4", "pd": 0.0042, "approvalStatus": "APPROVED",
                  "approvedBy": "irs.approver", "rationale": "Default stub grade: the contract stub was given no plan "
                                                             "for this deal."}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Handler(BaseHTTPRequestHandler):
    server_version = "InternalRatingStub/1"

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"status": "UP"})
        if self.path == "/requests":
            with LOCK:
                return self._send(200, list(STATE["requests"]))
        return self._send(404, {"message": "no such path"})

    def do_POST(self):
        raw = self._body()
        if self.path == "/control/down":
            body = json.loads(raw or b"{}")
            with LOCK:
                STATE["down"] = bool(body.get("down"))
            return self._send(200, {"down": STATE["down"]})
        if self.path == "/control/answer":
            body = json.loads(raw or b"{}")
            ref = body.get("applicationReference")
            with LOCK:
                if body.get("answer") is None:
                    STATE["plans"].pop(ref, None)
                else:
                    STATE["plans"][ref] = body["answer"]
            return self._send(200, {"applicationReference": ref, "answer": STATE["plans"].get(ref)})
        if self.path != "/ratings/requests":
            return self._send(404, {"message": "no such path"})
        sha = hashlib.sha256(raw).hexdigest()
        try:
            req = json.loads(raw)
        except Exception:
            return self._send(400, {"status": "REJECTED", "message": "the request is not JSON",
                                    "receivedSha256": sha})
        ref = req.get("applicationReference")
        with LOCK:
            STATE["requests"].append({"requestId": req.get("requestId"), "applicationReference": ref,
                                      "sha256": sha, "body": req, "receivedAt": _now()})
            down = STATE["down"]
            plan = dict(STATE["plans"].get(ref) or DEFAULT_ANSWER)
            STATE["counter"] += 1
            n = STATE["counter"]
        if down:
            return self._send(503, {"message": "rating system unavailable (stub /control/down)"})
        if plan.get("httpStatus"):
            return self._send(int(plan["httpStatus"]), {"message": plan.get("message", "stub answer")})
        status = plan.get("status", "RATED")
        out = {"requestId": req.get("requestId"), "applicationReference": ref, "status": status,
               "receivedSha256": sha}
        if status == "RATED":
            ext = plan.get("externalRef") or f"IRS-{n:06d}"
            out.update({"externalRef": ext,
                        "idempotencyKey": plan.get("idempotencyKey") or f"{req.get('systemCode')}:{ext}",
                        "grade": plan.get("grade"), "rationale": plan.get("rationale"),
                        "approvalStatus": plan.get("approvalStatus", "APPROVED"),
                        "approvedBy": plan.get("approvedBy", "irs.approver"),
                        "ratedAt": plan.get("ratedAt") or _now(),
                        "modelVersion": plan.get("modelVersion", "IRS-CORP-STUB-1")})
            if plan.get("pd") is not None:
                out["pd"] = plan["pd"]
            if plan.get("lgd") is not None:
                out["lgd"] = plan["lgd"]
        elif status == "INSUFFICIENT_DATA":
            out["missingFields"] = plan.get("missingFields") or ["audited financial statements (two years)"]
            out["message"] = plan.get("message", "the system cannot rate the obligor on the data supplied")
        else:
            out["message"] = plan.get("message", "stub answer " + status)
        return self._send(200, out)


def reset():
    with LOCK:
        STATE.update({"down": False, "plans": {}, "requests": [], "counter": 0})


def serve(port=0):
    """Start on 127.0.0.1:<port> (0 = OS-assigned) in a daemon thread; returns (server, port)."""
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual = srv.server_address[1]
    if actual in RESERVED:
        srv.server_close()
        raise SystemExit(f"port {actual} belongs to the shared stack or the built-in modules; pick another")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, actual


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=0)
    a = ap.parse_args()
    if a.port in RESERVED:
        raise SystemExit(f"port {a.port} belongs to the shared stack or the built-in modules; pick another")
    srv, port = serve(a.port)
    print(f"internal rating system contract stub on http://127.0.0.1:{port} — POST /ratings/requests", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
