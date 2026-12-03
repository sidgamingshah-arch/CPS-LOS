"""
Stack-free check of the recorded-provider lane RUNNER's guards (scripts/_llm_lane.py and
run_regression.py --lane), against an in-process fake gateway on an OS-assigned port — no real
service and no shared-stack port is touched. Run by scripts/e2e_llm_cassette.py:

    python3 scripts/llm_cassette/lane_runner_check.py <repo root>

Probe-and-refuse names the service that is off the lane and exits 2 before ANY suite runs (also on
an empty cassette directory); the ledger verdict fails a service with no new model calls, a miss
(calls up more than configured calls) and a declared capability never replayed, and ignores rows
older than its snapshot; a miss appended during the run is found; a MOCK set is MECHANISM ONLY.
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = sys.argv[1]
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import _llm_lane as lane  # noqa: E402
import run_regression as rr  # noqa: E402

STATE = {"lane": {s: "REPLAY" for s in lane.LLM_SERVICES}, "dir": None, "rows": {}, "summary": {}}
PASS = FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    PASS += ok
    FAIL += not ok
    print(("  PASS  " if ok else "  FAIL  ") + name + ("" if ok else f"  {detail}"))


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        svc, rest = parts[0], "/" + "/".join(parts[1:])
        if rest == "/api/governance/llm/effective":
            body = {"service": svc, "lane": STATE["lane"][svc],
                    "provider": "recorded" if STATE["lane"][svc].startswith("REPLAY") else "none",
                    "cassette": {"dir": STATE["dir"]}, "fence": None}
        elif rest == "/api/llm/usage/summary":
            body = STATE["summary"].get(svc, {"calls": 0, "configuredCalls": 0})
        elif rest == "/api/llm/usage":
            cap = self.path.split("capability=")[1]
            body = STATE["rows"].get((svc, cap), [])
        else:
            self.send_response(404)
            self.end_headers()
            return
        b = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
gw = f"http://127.0.0.1:{srv.server_address[1]}"
d = tempfile.mkdtemp()
STATE["dir"] = d

check("all six on REPLAY on the lane's dir -> no refusal", lane.refusals(lane.probe(gw), "REPLAY", d) == [],
      lane.refusals(lane.probe(gw), "REPLAY", d))
STATE["lane"]["risk"] = "NONE"
r = lane.refusals(lane.probe(gw), "REPLAY", d)
check("one service on NONE -> refused, naming it", len(r) == 1 and r[0].startswith("risk:"), r)
STATE["lane"]["risk"] = "REPLAY_FENCED"
check("a closed fence -> refused", any("REPLAY_FENCED" in x for x in lane.refusals(lane.probe(gw), "REPLAY", d)), "")
STATE["lane"]["risk"] = "REPLAY"
check("another cassette dir -> refused", lane.refusals(lane.probe(gw), "REPLAY", "/elsewhere") != [], "")

# run_regression refuses before running ANY suite (GW pointed at the fake; a refusal exits 2)
rr.GW = gw
ran = []
rr.run_suite = lambda name, env=None: ran.append(name) or {}
STATE["lane"]["copilot"] = "NONE"
try:
    rr.run_lane("recorded", d)
    code = None
except SystemExit as e:
    code = e.code
check("run_regression --lane recorded exits 2 on a refusal and runs no suite", code == 2 and not ran, (code, ran))
STATE["lane"]["copilot"] = "REPLAY"
try:
    rr.run_lane("recorded", d)
    code = None
except SystemExit as e:
    code = e.code
check("...and exits 2 on an EMPTY cassette directory, running no suite", code == 2 and not ran, (code, ran))

# the ledger verdict: liveness + coverage over rows newer than the snapshot
caps = {"origination": ["translation"], "risk": ["rag-narrative"]}
STATE["summary"] = {"origination": {"calls": 5, "configuredCalls": 5}, "risk": {"calls": 2, "configuredCalls": 2}}
STATE["rows"] = {("origination", "translation"): [{"id": 3, "provider": "none", "success": False}],
                 ("risk", "rag-narrative"): []}
before = lane.ledger_snapshot(gw, caps)
STATE["summary"] = {"origination": {"calls": 7, "configuredCalls": 7}, "risk": {"calls": 2, "configuredCalls": 2}}
STATE["rows"][("origination", "translation")] = [
    {"id": 5, "provider": "recorded", "success": True, "model": "recorded:x"},
    {"id": 4, "provider": "recorded", "success": True, "model": "recorded:x"},
    {"id": 3, "provider": "none", "success": False}]
v = {n: ok for n, ok, _ in lane.ledger_verdict(gw, before, caps)}
check("origination: +2 calls, +2 hits -> live", any(ok for n, ok in v.items() if n.startswith("origination: made")), v)
check("origination/translation: new rows all recorded hits (the older none row is ignored)",
      v.get("origination/translation: replayed at least once, every new row provider=recorded") is True, v)
check("risk: no new calls -> NOT live (a lane that made no model call fails)",
      any(not ok for n, ok in v.items() if n.startswith("risk: made")), v)
check("risk/rag-narrative: declared but never replayed -> NOT COVERED",
      v.get("risk/rag-narrative: replayed at least once, every new row provider=recorded") is False, v)
STATE["summary"]["origination"] = {"calls": 8, "configuredCalls": 7}
check("a miss (calls +3, configured +2) -> NOT live",
      any(not ok for n, ok, _ in lane.ledger_verdict(gw, before, caps) if n.startswith("origination: made")), "")

# side logs and provenance
offs = lane.side_log_offsets(d)
open(os.path.join(d, "_misses.jsonl"), "a").write(json.dumps({"capability": "translation", "key": "abc"}) + "\n")
check("a miss appended during the lane is found from the offset", len(lane.new_misses(d, offs)) == 1, "")
json.dump({"schema": 1, "capability": "translation", "source": {"origin": "MOCK"}, "entries": [{}]},
          open(os.path.join(d, "translation.json"), "w"))
p = lane.provenance(d)
check("provenance of a MOCK set says MECHANISM ONLY and does not close D5a",
      p["closesD5a"] is False and "MECHANISM ONLY" in p["label"] and p["files"] == 1, p)
print(f"\n== lane_runner_check: {PASS} passed, {FAIL} failed ==")
srv.shutdown()
sys.exit(1 if FAIL else 0)
