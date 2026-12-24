#!/usr/bin/env python3
"""
A small AI CAM answer stub for the CPS guardrail suites (U1 lane d: scripts/e2e_cam_guardrails.py; U4f reuses it).

It answers the module endpoints decision-service's AiCamClient calls for one memo (health, template selection and
resolution, case, document upload and tag, run start with its cps_input acknowledgement, run and memo reads, a manual
section edit, cancel) and drafts each narrative section with the text a suite PLANTED for it — so a suite can make
"the model" return an override directive, a figure directive, an exfiltration line or approval language, which the
real module's offline mock never writes. Everything is SYNTHETIC; nothing here is a model.

Control (not part of the module's API):
  POST /_stub/next  {"sections": {"<section_code>": "<text>", ...}}  the drafts of every run started after it
  GET  /_stub/log                                                     every request the stub answered, in order

Binds an OS-assigned port on loopback (never 8080-8093 or 8101-8110). Importing this module starts nothing; the
suite starts it with `AiCamStub().start()`, or run it alone: `python3 scripts/aicam_answer_stub.py` prints its URL.
"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

RESERVED = set(range(8080, 8094)) | set(range(8101, 8111))

# The narrative sections the stub's template carries (codes from decision-service's built-in AI CAM section map).
NARRATIVE_SECTIONS = [
    ("p1_proposal_request", "Proposal request", "part1", 1),
    ("p1_credit_summary", "Credit summary", "part1", 2),
    ("p2_business_assessment", "Business assessment", "part2", 3),
    ("p2_ownership_management", "Ownership and management", "part2", 4),
    ("p2_financial_analysis", "Financial analysis", "part2", 5),
    ("p2_credit_structure", "Credit structure", "part2", 6),
    ("p2_security_collateral", "Security and collateral", "part2", 7),
    ("p2_key_risks_mitigants", "Key risks and mitigants", "part2", 8),
]
# A figure section CPS renders itself: the stub must see it in cps_input.skip and acknowledge it.
FIGURE_SECTIONS = [("p2_risk_rating", "Risk rating", "part2", 9)]


def free_port():
    for _ in range(50):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            p = s.getsockname()[1]
        if p not in RESERVED:
            return p
    raise RuntimeError("no free port outside the reserved ranges")


def _read_body(h):
    length = int(h.headers.get("Content-Length", 0) or 0)
    if length:
        return h.rfile.read(length)
    if "chunked" not in (h.headers.get("Transfer-Encoding") or "").lower():
        return b""
    buf = bytearray()
    while True:
        line = h.rfile.readline()
        if not line:
            break
        try:
            size = int(line.strip().split(b";", 1)[0], 16)
        except ValueError:
            break
        if size == 0:
            h.rfile.readline()
            break
        buf.extend(h.rfile.read(size))
        h.rfile.readline()
    return bytes(buf)


class AiCamStub:
    def __init__(self):
        self.lock = threading.Lock()
        self.next_sections = {}
        self.runs = {}
        self.cams = {}
        self.documents = {}
        self.log = []
        self.seq = 0
        self.port = free_port()
        stub = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method):
                raw = _read_body(self) if method in ("POST", "PUT") else b""
                path = urlsplit(self.path).path
                with stub.lock:
                    stub.log.append({"method": method, "path": path, "at": time.time()})
                try:
                    status, body = stub.answer(method, path, raw, self.headers.get("Content-Type") or "")
                except Exception as e:  # a stub bug is a 500 the suite sees, never a hang
                    status, body = 500, {"error": {"message": f"stub failure: {e}"}}
                self._send(status, body)

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), H)

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.srv.shutdown()

    def _id(self, prefix):
        self.seq += 1
        return f"{prefix}-{self.seq}"

    def template(self):
        secs = []
        for code, name, part, order in NARRATIVE_SECTIONS + FIGURE_SECTIONS:
            secs.append({"section_code": code, "part": part, "order": order,
                         "prompt": {"payload": {"section_name": name}}})
        return {"key": "ca-full-review", "template_version": 1, "sections": secs}

    def answer(self, method, path, raw, ctype):
        parts = [p for p in path.split("/") if p]
        with self.lock:
            if method == "GET" and path == "/health":
                return 200, {"status": "ok", "service": "aicam-answer-stub"}
            if method == "POST" and path == "/_stub/next":
                self.next_sections = dict((json.loads(raw.decode() or "{}") or {}).get("sections") or {})
                return 200, {"sections": sorted(self.next_sections)}
            if method == "GET" and path == "/_stub/log":
                return 200, {"log": list(self.log), "documents": list(self.documents.values())}
            if method == "GET" and path == "/api/masters/resolve/template-select":
                return 200, {"key": "ca-full-review", "basis": "GENERAL", "version": 1}
            if method == "GET" and path.startswith("/api/masters/resolve/template/"):
                return 200, self.template()
            if method == "POST" and path == "/api/cases":
                return 200, {"id": self._id("case")}
            if method == "POST" and len(parts) == 4 and parts[:2] == ["api", "cases"] and parts[3] == "documents":
                did = self._id("doc")
                self.documents[did] = {"id": did, "case": parts[2], "bytes": len(raw), "contentType": ctype[:60]}
                return 200, {"id": did, "status": "ready"}
            if method == "POST" and len(parts) == 4 and parts[:2] == ["api", "documents"] and parts[3] == "tags":
                return 200, {"id": parts[2], "tagged": True}
            if method == "POST" and path == "/api/runs":
                body = json.loads(raw.decode() or "{}")
                ci = body.get("cps_input") or {}
                skipped = sorted({s.get("section_code") for s in ci.get("skip") or []})
                rid, cam = self._id("run"), self._id("cam")
                secs = []
                for code, name, part, order in NARRATIVE_SECTIONS + FIGURE_SECTIONS:
                    sid = self._id("sec")
                    text = "" if code in skipped else self.next_sections.get(code, "")
                    secs.append({"id": sid, "section_code": code, "content": text, "head_source": "generated",
                                 "head_by": "model", "current_version_no": 1,
                                 "status": "skipped" if code in skipped else ("complete" if text else "absent")})
                self.runs[rid] = {"cam": cam, "secs": secs}
                self.cams[cam] = secs
                return 200, {"id": rid, "status": "queued",
                             "cps_input": {"package_sha256": ci.get("package_sha256"),
                                           "text_sha256": ci.get("text_sha256"), "skipped": skipped}}
            if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "runs"] and parts[2] in self.runs:
                r = self.runs[parts[2]]
                return 200, {"id": parts[2], "status": "completed", "cam_id": r["cam"],
                             "model_identity": "aicam-answer-stub (synthetic)",
                             "sections": [{"section_code": s["section_code"], "status": s["status"],
                                           "checks": {"consistency": {"passed": True}, "materiality": {"passed": True},
                                                      "structure": {"passed": True}},
                                           "untraceable": [], "citation_summary": {"cited": 0},
                                           "cps": {"drafted_offline": False}} for s in r["secs"]]}
            if method == "POST" and len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "cancel":
                return 200, {"id": parts[2], "status": "cancelled"}
            if method == "GET" and len(parts) == 3 and parts[:2] == ["api", "cams"] and parts[2] in self.cams:
                return 200, {"id": parts[2], "sections": [
                    {k: s[k] for k in ("id", "section_code", "content", "head_source", "head_by", "current_version_no")}
                    for s in self.cams[parts[2]]]}
            if method == "PUT" and len(parts) == 5 and parts[:2] == ["api", "cams"] and parts[3] == "sections":
                body = json.loads(raw.decode() or "{}")
                for s in self.cams.get(parts[2], []):
                    if s["id"] == parts[4]:
                        if body.get("base_version_no") != s["current_version_no"]:
                            return 409, {"error": {"message": "stale base version"}}
                        s["current_version_no"] += 1
                        s["content"] = body.get("content", "")
                        return 200, {"version_no": s["current_version_no"]}
                return 404, {"error": {"message": "no such section"}}
        return 404, {"error": {"message": f"the stub does not answer {method} {path}"}}


if __name__ == "__main__":
    s = AiCamStub().start()
    print(s.base, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
