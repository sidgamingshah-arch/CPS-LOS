#!/usr/bin/env python3
"""Lifecycle emitters are BOUNDED (review finding 25).

A hung origination-service or workflow-service must never leave a committed decide / route guard / CAD
completion / withdrawn callback without an answer. Each emitter client now has a connect and a read bound;
a timeout is an ordinary failure: FAILED(502 ...) in X-Helix-Lifecycle plus LIFECYCLE_SYNC_FAILED on the
trail, and the committed act stands.

Boots a PRIVATE decision-service jar on an OS-assigned port, over a COPY (sqlite backup) of a seeded
decision.db, with:
  * origination-service = a python stub whose GET /api/applications/{ref} either answers or hangs, and whose
    POST /api/applications/{ref}/lifecycle always hangs (accepts, never answers);
  * workflow-service    = a socket that accepts and never answers (mirror close, evidence);
  * config-service      = the shared stack's config-service (GET only: the ACTOR_ROLE directory);
  * counterparty / risk / limit = a closed port (nothing here may need them).

The emitter read bounds are tuned DOWN for speed (origination post 2 s, workflow evidence 3 s, route guard
2 s); the withdrawn callback runs on its DEFAULT bounds and must answer inside 8 s. The shared TaskClient
bean keeps its default 10 s read, so a decide's mirror close costs ~10 s before the emitters run.

Env: HELIX_EMIT_SEED_DATA (optional dir holding a seeded decision.db; default: scripts/fixtures/lifecycle_emitters_seed.json inserted after Flyway), HELIX_DECISION_JAR,
HELIX_EMIT_CONFIG_URL (default http://localhost:8081).
"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR = os.environ.get("HELIX_DECISION_JAR", os.path.join(ROOT, "decision-service", "target", "decision-service.jar"))
# Optional: a data dir holding a seeded decision.db (copied with sqlite backup, never written). By default the
# committed fixture rows are inserted into the private service's own freshly migrated decision.db instead.
SEED = os.environ.get("HELIX_EMIT_SEED_DATA")
FIXTURE = os.path.join(ROOT, "scripts", "fixtures", "lifecycle_emitters_seed.json")
FIXTURE_TABLES = ["credit_decisions", "cad_cases", "cad_checklist_items", "cad_deviations", "cad_doc_verifications"]
CONFIG_URL = os.environ.get("HELIX_EMIT_CONFIG_URL", "http://localhost:8081")

# Seeded rows (decision.db of the seed): single-signatory RM_HEAD PENDING_APPROVAL decisions and a COMPLETED
# CAD case whose checker is cad.maker.
DECIDE_REF = "HLX-2026-GYBC6W"
ROUTE_REFS = ["HLX-2026-JBXU4Y", "HLX-2026-4JC3NG"]
WITHDRAWN_REF = "HLX-2026-KZNL54"
CAD_CASE = 4
CAD_REF = "HLX-2026-KLDYFR"

OK = 0
BAD = 0

# Wall-clock bounds are the contract, but a heavily overloaded host (load > 2 x cpus) can stall a JVM for many
# seconds on its own. Then the bounds are widened, LOUDLY; the status / header / trail checks are never widened,
# and the pre-fix code still fails them (it never answers at all).
def _load():
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


_LOAD = _load()
_FIXED_SLACK = os.environ.get("HELIX_EMIT_SLACK_S")


def slack():
    """Re-read at each check: the host's load can spike mid-run. 60 s when overloaded, else 0 (or the env)."""
    if _FIXED_SLACK is not None:
        return float(_FIXED_SLACK)
    load = _load()
    if load > 2 * (os.cpu_count() or 1):
        print(f"   NOTE: host load {load:.1f} on {os.cpu_count()} cpus: this wall-clock bound is widened by 60s")
        return 60.0
    return 0.0


# An act's own call waits long enough to outlast any widened bound: the pre-fix code never answers at all.
ACT_TIMEOUT = 150


def check(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("PASS", name)
    else:
        BAD += 1
        print("FAIL", name, "::", str(detail)[:700])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ------------------------------------------------------------------ stubs
class Hole:
    """Accepts every connection and never answers."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(128)
        self.port = self.sock.getsockname()[1]
        self.conns = []
        self.hits = 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            self.conns.append(c)

    def close(self):
        for c in self.conns:
            try:
                c.close()
            except OSError:
                pass
        self.sock.close()


ORIG = {"get": "answer", "status": "PENDING_APPROVAL", "log": []}


class OrigHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _hang(self):
        time.sleep(120)

    def do_GET(self):
        ORIG["log"].append(("GET", self.path))
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "applications":
            if ORIG["get"] == "hang":
                return self._hang()
            body = json.dumps({"reference": parts[2], "counterpartyRef": "CP-STUB", "counterpartyName": "Stub",
                               "status": ORIG["status"], "statusBasis": "ADMIN_PATCH",
                               "statusAttributedTo": "rm.alice"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        ORIG["log"].append(("POST", self.path))
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        return self._hang()   # the lifecycle post: accepted, never answered


# ------------------------------------------------------------------ http
def call(base, method, path, body=None, actor=None, timeout=45):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None), dict(r.headers), time.time() - t0
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            b = json.loads(raw)
        except Exception:
            b = raw
        return e.code, b, dict(e.headers), time.time() - t0
    except Exception as e:   # timeout / reset: nothing answered
        return 0, str(e), {}, time.time() - t0


def audit(base, event, subject_id):
    for _ in range(3):   # an overloaded host can stall one read; the stamp is committed before the act answers
        st, b, _, _ = call(base, "GET", f"/api/audit?eventType={event}&subjectId={subject_id}&limit=50", timeout=60)
        if st == 200 and isinstance(b, list):
            return b
    return []


def insert_fixture(db_path):
    """Insert the committed fixture rows (the single-signatory RM_HEAD PENDING decisions, the decided rows beneath
    them and CAD case 4 with its checklist) into the private service's migrated decision.db, naming each column
    explicitly and only the columns the live schema has. Any conflict raises: the fixture never silently merges."""
    rows = json.load(open(FIXTURE))
    con = sqlite3.connect(db_path, timeout=30)
    n = 0
    try:
        for t in FIXTURE_TABLES:
            live = [c[1] for c in con.execute(f'pragma table_info("{t}")')]
            for r in rows.get(t, []):
                cols = [c for c in r if c in live]
                con.execute(f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
                            f'VALUES ({", ".join("?" for _ in cols)})', [r[c] for c in cols])
                n += 1
        con.commit()
    finally:
        con.close()
    return n


def main():
    if not os.path.isfile(JAR):
        print("decision-service jar not found:", JAR)
        print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
        sys.exit(1)
    data = tempfile.mkdtemp(prefix="emit-bounds-")
    if SEED:
        src_db = os.path.join(SEED, "decision.db")
        if not os.path.isfile(src_db):
            print("seed decision.db not found:", src_db)
            print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
            sys.exit(1)
        src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
        dst = sqlite3.connect(os.path.join(data, "decision.db"))
        src.backup(dst)
        dst.close()
        src.close()
    elif not os.path.isfile(FIXTURE):
        print("fixture not found:", FIXTURE)
        print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
        sys.exit(1)

    hole = Hole()
    orig = ThreadingHTTPServer(("127.0.0.1", 0), OrigHandler)
    orig.daemon_threads = True
    threading.Thread(target=orig.serve_forever, daemon=True).start()
    dead = free_port()   # nothing listens: a refused connection
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.update({
        "SERVER_PORT": str(port),
        "HELIX_DATA_DIR": data,
        "CONFIG_SERVICE_URL": CONFIG_URL,
        "ORIGINATION_SERVICE_URL": f"http://127.0.0.1:{orig.server_address[1]}",
        "WORKFLOW_SERVICE_URL": f"http://127.0.0.1:{hole.port}",
        "COUNTERPARTY_SERVICE_URL": f"http://127.0.0.1:{dead}",
        "RISK_SERVICE_URL": f"http://127.0.0.1:{dead}",
        "LIMIT_SERVICE_URL": f"http://127.0.0.1:{dead}",
    })
    cmd = ["java",
           "-Dhelix.decision.lifecycle-sync.origination-read-timeout-ms=2000",
           "-Dhelix.workflow-service.evidence-read-timeout-ms=3000",
           "-Dhelix.decision.lifecycle-sync.guard-read-timeout-ms=2000",
           "-jar", JAR]
    logf = open(os.path.join(data, "decision.log"), "w")
    proc = subprocess.Popen(cmd, env=env, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        up = False
        for _ in range(300):
            if proc.poll() is not None:
                break
            st, _, _, _ = call(base, "GET", "/api/audit?limit=1", timeout=3)
            if st == 200:
                up = True
                break
            time.sleep(1)
        check("private decision-service boots", up, open(os.path.join(data, "decision.log")).read()[-1500:])
        if not up:
            return
        if not SEED:
            n = insert_fixture(os.path.join(data, "decision.db"))
            check(f"fixture rows inserted into the private decision.db after Flyway ({n} rows)", n > 0, n)

        # ---- 1. decide: origination's lifecycle post and workflow's evidence both hang
        ORIG.update(get="answer", status="PENDING_APPROVAL")
        st, b, h, dt = call(base, "POST", f"/api/decisions/{DECIDE_REF}/decide",
                            {"outcome": "DECLINE", "role": "RM_HEAD", "rationale": "bounded-emitter probe"},
                            "rm.head", timeout=ACT_TIMEOUT)
        hdr = h.get("X-Helix-Lifecycle", "")
        print(f"   decide -> {st} in {dt:.1f}s; X-Helix-Lifecycle: {hdr}")
        check("decide answers (not a hang) though origination and workflow never answer", st == 200, (st, b))
        check("decide answers inside its bound (mirror 10s + origination 2s + evidence 3s + slack < 25s)",
              st != 0 and dt < 25 + slack(), f"{dt:.1f}s")
        check("decide header states application=FAILED(502 ...)", "application=FAILED(502" in hdr, hdr)
        check("decide header states workflow=FAILED(502 ...)", "workflow=FAILED(502" in hdr, hdr)
        check("the header says the upstreams did not answer in time (not 'not reachable')",
              "application=FAILED(502 origination-service did not answer within 2000 ms)" in hdr
              and "workflow=FAILED(502 workflow-service did not answer within 3000 ms)" in hdr, hdr)
        check("decide body is the committed DECIDED decision",
              isinstance(b, dict) and b.get("status") == "DECIDED" and b.get("outcome") == "DECLINE", b)
        st2, cur, _, _ = call(base, "GET", f"/api/decisions/{DECIDE_REF}", timeout=60)
        check("the decision of record is DECIDED / DECLINE (committed, not rolled back)",
              st2 == 200 and isinstance(cur, dict) and cur.get("status") == "DECIDED"
              and cur.get("outcome") == "DECLINE", (st2, cur))
        ev = audit(base, "LIFECYCLE_SYNC_FAILED", DECIDE_REF)
        targets = sorted({(e.get("detail") or {}).get("target") for e in ev
                          if (e.get("detail") or {}).get("act") == "CREDIT_DECISION_DECIDED"})
        check("LIFECYCLE_SYNC_FAILED stamped for origination-service AND workflow-service on decide",
              targets == ["origination-service", "workflow-service"], ev)
        check("every LIFECYCLE_SYNC_FAILED is SYSTEM (never HUMAN) and says 502",
              ev and all(e.get("actorType") != "HUMAN" and (e.get("detail") or {}).get("httpStatus") == 502
                         for e in ev), ev)

        # ---- 2. CAD complete: workflow's evidence hangs
        st, b, h, dt = call(base, "POST", f"/api/cad/cases/{CAD_CASE}/complete", None, "cad.maker",
                            timeout=ACT_TIMEOUT)
        hdr = h.get("X-Helix-Lifecycle", "")
        print(f"   CAD complete -> {st} in {dt:.1f}s; X-Helix-Lifecycle: {hdr}")
        check("CAD complete answers (not a hang) though workflow never answers", st == 200, (st, b))
        check("CAD complete answers inside its bound (mirror 10s + evidence 3s + slack < 22s)",
              st != 0 and dt < 22 + slack(), f"{dt:.1f}s")
        check("CAD complete header states workflow=FAILED(502 ...)", "workflow=FAILED(502" in hdr, hdr)
        check("CAD case is COMPLETED", isinstance(b, dict) and (b.get("status") == "COMPLETED"
                                                                or (b.get("cadCase") or {}).get("status")
                                                                == "COMPLETED"), b)
        ev = audit(base, "LIFECYCLE_SYNC_FAILED", CAD_REF)
        check("LIFECYCLE_SYNC_FAILED stamped for the CAD_COMPLETED evidence",
              any((e.get("detail") or {}).get("act") == "CAD_COMPLETED"
                  and (e.get("detail") or {}).get("target") == "workflow-service" for e in ev), ev)

        # ---- 3. route guard: origination's application read hangs (and the route lock must not stall)
        ORIG.update(get="hang")
        results = {}

        def route(ref):
            results[ref] = call(base, "POST", f"/api/decisions/{ref}/route", None, "credit.ops",
                               timeout=ACT_TIMEOUT)

        before = {r: call(base, "GET", f"/api/decisions/{r}/history", timeout=60)[1] for r in ROUTE_REFS}
        threads = [threading.Thread(target=route, args=(r,)) for r in ROUTE_REFS]
        for t in threads:
            t.start()
            time.sleep(0.2)
        for t in threads:
            t.join(ACT_TIMEOUT + 10)
        for r in ROUTE_REFS:
            st, b, _, dt = results.get(r, (0, "no result", {}, 99))
            print(f"   route {r} -> {st} in {dt:.1f}s")
            check(f"route {r} is a 502 naming origination-service, not a hang",
                  st == 502 and "origination-service" in json.dumps(b), (st, b))
            check(f"route {r} 502 says origination did not answer within the 2000 ms guard bound",
                  "did not answer within 2000 ms" in json.dumps(b), b)
        slowest = max(results.get(r, (0, None, {}, 99))[3] for r in ROUTE_REFS)
        check("both routes (serialised by the route lock) answer inside 2 x guard bound + slack (< 12s)",
              slowest < 12 + slack(), f"{slowest:.1f}s")
        after = {r: call(base, "GET", f"/api/decisions/{r}/history", timeout=60)[1] for r in ROUTE_REFS}
        check("a refused route wrote nothing (history unchanged)",
              json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True), (before, after))

        # ---- 4. the withdrawn callback, on its DEFAULT bounds, answers inside origination's wait (8s)
        st, b, _, dt = call(base, "POST", f"/api/decisions/{WITHDRAWN_REF}/lifecycle/withdrawn", {},
                            "system.origination-service", timeout=ACT_TIMEOUT)
        print(f"   withdrawn (origination re-read hangs) -> {st} in {dt:.1f}s")
        check("withdrawn callback with a hung origination re-read is a 502", st == 502, (st, b))
        check("... inside 8s", st != 0 and dt < 8 + slack(), f"{dt:.1f}s")
        check("... saying the re-read did not answer within its 3000 ms default bound",
              "did not answer within 3000 ms" in json.dumps(b), b)

        ORIG.update(get="answer", status="WITHDRAWN")
        st, b, _, dt = call(base, "POST", f"/api/decisions/{WITHDRAWN_REF}/lifecycle/withdrawn", {},
                            "system.origination-service", timeout=ACT_TIMEOUT)
        print(f"   withdrawn (approval-row close hangs) -> {st} in {dt:.1f}s")
        check("withdrawn callback with a hung workflow close is a 502 naming workflow-service",
              st == 502 and "workflow-service" in json.dumps(b), (st, b))
        check("... inside 8s (the shared TaskClient bean's 10s read is not used here)",
              st != 0 and dt < 8 + slack(), f"{dt:.1f}s")
        st3, cur, _, _ = call(base, "GET", f"/api/decisions/{WITHDRAWN_REF}", timeout=60)
        check("the withdrawn callback leaves the decision row untouched (PENDING_APPROVAL)",
              st3 == 200 and isinstance(cur, dict) and cur.get("status") == "PENDING_APPROVAL", (st3, cur))
    finally:
        try:
            os.killpg(proc.pid, 9)
        except Exception:
            pass
        proc.wait(10)
        logf.close()
        orig.shutdown()
        orig.server_close()
        hole.close()
        if BAD:
            print("   private data dir kept for inspection:", data)
        else:
            shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    finally:
        print(f"== e2e_lifecycle_hardening_emitters: {OK} passed, {BAD} failed ==")
    sys.exit(1 if BAD else 0)
