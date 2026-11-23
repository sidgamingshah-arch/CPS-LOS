#!/usr/bin/env python3
"""decision-service's lifecycle emitters through a transactional OUTBOX (lifecycle item 401, LIFECYCLE-PLAN §12.2).

A route / decide / CAD completion / limit release used to commit and THEN post origination's lifecycle event and
workflow's evidence: a crash or a failed post between the two left the status / tracker lagging until a reconcile.
Now the act writes one lifecycle_outbox row per downstream post IN ITS OWN TRANSACTION (decision V99.7.49); after
the commit the rows are delivered at once with the same X-Helix-Lifecycle tokens (a final '; outbox=<n> pending'
segment only when something is left pending), and a sweep retries what is left.

What it pins (each FAILS on the pre-fix jar: no outbox table / endpoints, no retry, nothing re-delivered):
  (a) origination answering 5xx: the decide commits, the origination row is PENDING, the header ends
      '; outbox=1 pending', LIFECYCLE_SYNC_FAILED is stamped once; origination back + a sweep -> DELIVERED, the
      (stub) status moves, LIFECYCLE_SYNC_DELIVERED (SYSTEM, attempts 2); workflow DOWN (connection refused) is the
      same, healed by a sweep once it is back on its port — and a sweep while it is still down posts to it ONCE,
      deferring its other rows to the next sweep (a hung / dead receiver costs a sweep one bounded post);
  (b) a CRASH between commit and post: booted with helix.decision.lifecycle-outbox.immediate=false (the test
      switch), a decide and a CAD limit release commit with every row QUEUED (no post made), the JVM is KILLED
      (-9) and restarted over the same data dir, and a sweep delivers every row (exactly one post each);
  (c) a 4xx refusal is REFUSED and never retried (first attempt: LIFECYCLE_SYNC_FAILED, the emitters' contract;
      a sweep's refusal after a 5xx: LIFECYCLE_SYNC_REFUSED); a 5xx past max-attempts is FAILED and still listed;
  (d) re-delivery is idempotent: a DELIVERED row is never posted again by a later sweep, and a row whose mark was
      lost in the crash is re-posted with the SAME body and the receiver answers NO_CHANGE / ALREADY_EVIDENCED —
      the (stub) status, the decision of record and the trail of the act are unchanged;
  (e) no HTTP call inside a transaction: every receiver RE-READS decision-service (its history / CAD case) while
      the post is in flight and gets 200 inside 3 s (the single SQLite connection is not held across the post),
      and while a sweep's post hangs, decision-service still answers its reads at once;
  (f) the sweep-now gate: no X-Actor 400; a HUMAN without CREDIT_OPS 403 forbiddenAutonomy; an AI_AGENT 403; a
      SERVICE principal and a CREDIT_OPS operator 200, each stamped LIFECYCLE_OUTBOX_SWEPT under its own name
      (HUMAN for the operator, SYSTEM for the service).

Boots a PRIVATE decision-service jar (OS-assigned port, -Xmx384m, serial GC, a fresh data dir seeded with the
committed fixture scripts/fixtures/lifecycle_emitters_seed.json plus synthetic PENDING decisions), with:
  * origination-service = a python stub (GET application / envelope; POST /lifecycle answers per mode and, when
    it answers 200, re-reads decision-service's history first and DERIVES the status, idempotently);
  * workflow-service    = a python stub (mirror calls answered at once; POST /evidence per mode, re-reading the
    act from decision-service first; ALREADY_EVIDENCED on a repeat); it can be taken DOWN (port closed) and back;
  * config-service      = the shared stack's (GET only: ACTOR_ROLE, CHECKLIST_MASTER);
  * counterparty / risk / limit = a closed port.

Optional (d-real), opt-in with HELIX_OUTBOX_REAL_DATA=<a populated data dir> (decision.db + origination.db are COPIED
with sqlite backup, the source never written): a REAL private origination-service (HELIX_ORIGINATION_JAR, default the
repo's jar) receives the re-delivery of a DECIDED event whose status it already derived, answers NO_CHANGE, and the
status of record is byte-identical.

Env: HELIX_DECISION_JAR, HELIX_OUTBOX_CONFIG_URL (default http://localhost:8081), HELIX_OUTBOX_REAL_DATA,
HELIX_ORIGINATION_JAR.
"""
import json
import os
import re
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
FIXTURE = os.path.join(ROOT, "scripts", "fixtures", "lifecycle_emitters_seed.json")
TABLES = ["credit_decisions", "cad_cases", "cad_checklist_items"]
CONFIG_URL = os.environ.get("HELIX_OUTBOX_CONFIG_URL", "http://localhost:8081")
JVM = ["-Xmx384m", "-XX:+UseSerialGC"]
SUITE = "e2e_lifecycle_outbox"
SVC = "system.outbox-suite"          # a SERVICE principal by the system.* name rule
CAD_CASE, CAD_REF = 4, "HLX-2026-KLDYFR"   # fixture: COMPLETED, its sanction #10, items complied by cad.officer
T0 = 1795405000000
OK = 0
BAD = 0


def check(name, cond, detail=""):
    global OK, BAD
    if cond:
        OK += 1
        print("PASS", name)
    else:
        BAD += 1
        print("FAIL", name, "::", str(detail)[:900])


_HANDED = set()


def free_port():
    """An OS-assigned free port, never one this run already handed out (the OS may return a just-closed port)."""
    while True:
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        if p not in _HANDED:
            _HANDED.add(p)
            return p


def call(base, method, path, body=None, actor=None, timeout=60):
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
    except Exception as e:
        return 0, str(e), {}, time.time() - t0


# ------------------------------------------------------------------ stubs
DEC = {"base": None}
ORIG = {"mode": "ok", "status": {}, "posts": []}       # posts: (ref, body, reread_status, reread_s, answered)
WF = {"mode": "ok", "seen": set(), "posts": []}


def reread(path):
    """The receiver's re-read of decision-service, bounded at 3 s (a held connection would block it)."""
    t0 = time.time()
    try:
        with urllib.request.urlopen(DEC["base"] + path, timeout=3) as r:
            body = json.loads(r.read().decode() or "null")
            return r.status, body, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, None, time.time() - t0
    except Exception:
        return 0, None, time.time() - t0


def _json(h, code, obj):
    b = json.dumps(obj).encode()
    h.send_response(code)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(b)))
    h.end_headers()
    h.wfile.write(b)


def _body(h):
    n = int(h.headers.get("Content-Length") or 0)
    if n:
        return json.loads(h.rfile.read(n).decode() or "{}")
    if (h.headers.get("Transfer-Encoding") or "").lower() == "chunked":
        raw = b""
        while True:
            size = int(h.rfile.readline().strip() or b"0", 16)
            if size == 0:
                h.rfile.readline()
                break
            raw += h.rfile.read(size)
            h.rfile.readline()
        return json.loads(raw.decode() or "{}")
    return {}


DERIVE = {"APPROVE": "APPROVED", "CONDITIONAL_APPROVE": "CONDITIONALLY_APPROVED", "DECLINE": "DECLINED",
          "REFER": "RETURNED"}


class OrigHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "applications"] and parts[3] == "envelope":
            ref = parts[2]
            return _json(self, 200, {"reference": ref, "applicationReference": ref, "counterpartyRef": "CP-STUB",
                                     "counterpartyName": "Stub", "jurisdiction": "IN-RBI", "segment": "SME",
                                     "currency": "INR", "requestedAmount": 1000000,
                                     "status": ORIG["status"].get(ref, "APPROVED"),
                                     "facilities": [{"id": 1, "reference": "FAC-STUB", "ordinal": 0, "primary": True,
                                                     "facilityType": "TERM_LOAN", "amount": 1000000,
                                                     "currency": "INR"}],
                                     "collaterals": []})
        if len(parts) == 3 and parts[:2] == ["api", "applications"]:
            ref = parts[2]
            return _json(self, 200, {"reference": ref, "counterpartyRef": "CP-STUB", "counterpartyName": "Stub",
                                     "status": ORIG["status"].get(ref, "PENDING_APPROVAL"),
                                     "statusBasis": "LIFECYCLE", "statusAttributedTo": "rm.head"})
        _json(self, 404, {"message": "no such path on the origination stub"})

    def do_POST(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        body = _body(self)
        if not (len(parts) == 4 and parts[:2] == ["api", "applications"] and parts[3] == "lifecycle"):
            return _json(self, 404, {"message": "no such path on the origination stub"})
        ref = parts[2]
        mode = ORIG["mode"]
        rec = {"ref": ref, "body": body, "at": time.time(), "mode": mode, "reread": None, "reread_s": None,
               "outcome": None}
        ORIG["posts"].append(rec)
        if mode == "hang":
            time.sleep(120)
            return
        if mode == "503":
            return _json(self, 503, {"message": "origination-service is restarting (stub)"})
        if mode == "409":
            return _json(self, 409, {"message": "ILLEGAL_TRANSITION: the stub refuses this event"})
        st, hist, dt = reread(f"/api/decisions/{ref}/history")
        rec["reread"], rec["reread_s"] = st, dt
        if st != 200 or not isinstance(hist, list):
            return _json(self, 502, {"message": f"decision-service history unreadable ({st})"})
        latest = max(hist, key=lambda d: (d.get("createdAt") or "", d.get("id") or 0)) if hist else None
        if latest is None or latest.get("id") != body.get("decisionId"):
            return _json(self, 409, {"message": "LIFECYCLE_EVENT_MISMATCH (stub)"})
        to = "PENDING_APPROVAL" if latest.get("status") == "PENDING_APPROVAL" else DERIVE.get(latest.get("outcome"))
        frm = ORIG["status"].get(ref, "PENDING_APPROVAL")
        outcome = "NO_CHANGE" if frm == to else "MOVED"
        ORIG["status"][ref] = to
        rec["outcome"] = outcome
        return _json(self, 200, {"outcome": outcome, "from": frm, "to": to})


class WfHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        _json(self, 200, {})

    def do_POST(self):
        parts = self.path.split("?")[0].strip("/").split("/")
        body = _body(self)
        if len(parts) == 5 and parts[:3] == ["api", "workflow", "instances"] and parts[4] == "evidence":
            ref = parts[3]
            mode = WF["mode"]
            rec = {"ref": ref, "body": body, "at": time.time(), "mode": mode, "reread": None, "reread_s": None,
                   "outcome": None}
            WF["posts"].append(rec)
            if mode == "hang":
                time.sleep(120)
                return
            if mode == "503":
                return _json(self, 503, {"message": "workflow-service is restarting (stub)"})
            if mode == "409":
                return _json(self, 409, {"message": "STAGE_BLOCKED: the stage is on hold by ops.lead (stub)"})
            ev = str(body.get("evidenceRef") or "")
            path = (f"/api/cad/cases/{ev[4:]}" if ev.startswith("cad:")
                    else f"/api/decisions/{ref}/history")
            st, _, dt = reread(path)
            rec["reread"], rec["reread_s"] = st, dt
            if st != 200:
                return _json(self, 502, {"message": f"the act's owner could not be re-read ({st})"})
            key = (ref, body.get("act"), ev)
            outcome = "ALREADY_EVIDENCED" if key in WF["seen"] else "EVIDENCED"
            WF["seen"].add(key)
            rec["outcome"] = outcome
            return _json(self, 200, {"outcome": outcome, "stageKey": "S", "currentStageKey": "NEXT_STAGE"})
        # the queue mirror (create / close): answered at once
        return _json(self, 200, {"outcome": "CLOSED", "closed": [], "id": 1})

    do_PUT = do_POST
    do_PATCH = do_POST


class Stub:
    """A python http.server on a FIXED port that can be taken down (port closed: connection refused) and back."""

    def __init__(self, handler, port=0):
        self.handler = handler
        self.srv = None
        self.port = port
        self.up()

    def up(self):
        if self.srv is not None:
            return
        for _ in range(50):
            try:
                self.srv = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler)
                break
            except OSError:
                time.sleep(0.2)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def down(self):
        if self.srv is None:
            return
        self.srv.shutdown()
        self.srv.server_close()
        self.srv = None


# ------------------------------------------------------------------ service
class Service:
    def __init__(self, env, data, label, extra, jar=None):
        self.base = f"http://127.0.0.1:{env['SERVER_PORT']}"
        self.logpath = os.path.join(data, f"service-{label}.log")
        self.logf = open(self.logpath, "w")
        self.proc = subprocess.Popen(["java"] + JVM + extra + ["-jar", jar or JAR], env=env, stdout=self.logf,
                                     stderr=subprocess.STDOUT, start_new_session=True)

    def wait_up(self):
        for _ in range(300):
            if self.proc.poll() is not None:
                return False
            st, _, _, _ = call(self.base, "GET", "/api/audit?limit=1", timeout=3)
            if st == 200:
                return True
            time.sleep(1)
        return False

    def tail(self):
        try:
            return open(self.logpath).read()[-1500:]
        except OSError:
            return ""

    def kill(self):
        """SIGKILL: no shutdown hook, no flush — a crash."""
        try:
            os.killpg(self.proc.pid, 9)
        except Exception:
            pass
        try:
            self.proc.wait(20)
        except Exception:
            pass
        self.logf.close()


def insert_rows(db, rows):
    con = sqlite3.connect(db, timeout=30)
    n = 0
    try:
        for t in TABLES:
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


def synthetic(fixture, refs):
    """PENDING single-signatory RM_HEAD decisions (copies of fixture #20), one per ref."""
    proto = next(r for r in fixture["credit_decisions"] if r["id"] == 20)
    out = []
    for i, ref in enumerate(refs):
        r = dict(proto)
        r.update(id=960 + i, application_reference=ref, created_at=T0 + i, counterparty_name="Outbox " + ref)
        out.append(r)
    return {"credit_decisions": out}


# ------------------------------------------------------------------ helpers over the private service
def outbox(base, ref=None, status=None):
    q = []
    if ref:
        q.append("ref=" + ref)
    if status:
        q.append("status=" + status)
    st, b, _, _ = call(base, "GET", "/api/decisions/lifecycle/outbox" + ("?" + "&".join(q) if q else ""))
    return b if st == 200 and isinstance(b, list) else None


def rows_by_target(base, ref):
    rows = outbox(base, ref) or []
    return {r.get("target"): r for r in rows}


def audit(base, event, subject):
    st, b, _, _ = call(base, "GET", f"/api/audit?eventType={event}&subjectId={subject}&limit=100")
    return b if st == 200 and isinstance(b, list) else []


def decide(base, ref):
    return call(base, "POST", f"/api/decisions/{ref}/decide",
                {"outcome": "DECLINE", "role": "RM_HEAD", "rationale": "outbox suite"}, "rm.head", timeout=90)


def sweep(base, actor=SVC):
    return call(base, "POST", "/api/decisions/lifecycle/outbox/sweep", None, actor, timeout=90)


def posts(log, ref, after=0.0):
    return [p for p in log if p["ref"] == ref and p["at"] >= after]


HDR = "X-Helix-Lifecycle"


def main():
    if not os.path.isfile(JAR):
        print("decision-service jar not found:", JAR)
        return
    fixture = json.load(open(FIXTURE))
    refs = {k: f"HLX-OBX-{k}" for k in ["A", "B", "C", "D", "E", "H", "F", "G", "I"]}
    data = tempfile.mkdtemp(prefix="outbox-")
    db = os.path.join(data, "decision.db")
    orig = Stub(OrigHandler)
    wf = Stub(WfHandler)
    dead = free_port()
    port = free_port()
    DEC["base"] = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": data, "CONFIG_SERVICE_URL": CONFIG_URL,
                "ORIGINATION_SERVICE_URL": f"http://127.0.0.1:{orig.port}",
                "WORKFLOW_SERVICE_URL": f"http://127.0.0.1:{wf.port}",
                "COUNTERPARTY_SERVICE_URL": f"http://127.0.0.1:{dead}",
                "RISK_SERVICE_URL": f"http://127.0.0.1:{dead}", "LIMIT_SERVICE_URL": f"http://127.0.0.1:{dead}"})
    tuned = ["-Dhelix.decision.lifecycle-sync.origination-read-timeout-ms=4000",
             "-Dhelix.workflow-service.evidence-read-timeout-ms=4000",
             "-Dhelix.workflow-service.read-timeout-ms=4000",
             "-Dhelix.decision.lifecycle-sync.guard-read-timeout-ms=3000",
             # only sweep-now sweeps (the scheduled sweep would race the assertions)
             "-Dhelix.decision.lifecycle-outbox.sweep-interval-ms=3600000",
             "-Dhelix.decision.lifecycle-outbox.backoff-base-ms=1000",
             "-Dhelix.decision.lifecycle-outbox.backoff-max-ms=4000",
             "-Dhelix.decision.lifecycle-outbox.max-attempts=3"]
    svc = None
    try:
        # ---- 0. the schema at the head, then the rows (a fresh dir: V1 .. V99.7.49)
        first = Service(env, data, "schema", tuned)
        up = first.wait_up()
        tail = first.tail()
        first.kill()
        check("private decision-service boots at its head (schema)", up, tail)
        if not up:
            return
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        hist = con.execute("select version, success from flyway_schema_history where version = '99.7.49'").fetchall()
        cols = [c[1] for c in con.execute('pragma table_info("lifecycle_outbox")')]
        con.close()
        check("V99.7.49 applied: lifecycle_outbox exists with its columns", hist == [("99.7.49", 1)] and {
            "application_ref", "target", "act", "event", "decision_id", "evidence_ref", "status", "attempts",
            "next_attempt_at", "last_error", "created_at", "delivered_at"} <= set(cols), (hist, cols))
        n = insert_rows(db, fixture) + insert_rows(db, synthetic(fixture, list(refs.values())))
        check(f"fixture + synthetic PENDING decisions inserted ({n} rows)", n > 0, n)

        svc = Service(env, data, "immediate", tuned)
        up = svc.wait_up()
        check("private decision-service boots (immediate delivery)", up, svc.tail())
        if not up:
            return
        base = svc.base

        # ---- clean: both owners answer -> the header is exactly as before (no outbox segment)
        ref = refs["H"]
        ORIG["mode"], WF["mode"] = "ok", "ok"
        st, b, h, dt = decide(base, ref)
        hdr = h.get(HDR, "")
        print(f"   decide {ref} -> {st} in {dt:.1f}s; {HDR}: {hdr}")
        check("clean decide: 200 DECIDED", st == 200 and isinstance(b, dict) and b.get("status") == "DECIDED", (st, b))
        check("clean decide: the header is exactly 'application=MOVED:DECLINED; workflow=EVIDENCED:NEXT_STAGE' (no"
              " outbox segment when nothing is pending)",
              hdr == "application=MOVED:DECLINED; workflow=EVIDENCED:NEXT_STAGE", hdr)
        rows = rows_by_target(base, ref)
        check("clean decide: the act wrote one row per post, both DELIVERED after one attempt",
              set(rows) == {"ORIGINATION_LIFECYCLE", "WORKFLOW_EVIDENCE"}
              and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows.values())
              and rows["ORIGINATION_LIFECYCLE"].get("event") == "DECIDED"
              and rows["ORIGINATION_LIFECYCLE"].get("decisionId") == (b or {}).get("id")
              and rows["WORKFLOW_EVIDENCE"].get("act") == "CREDIT_DECISION_DECIDED"
              and rows["WORKFLOW_EVIDENCE"].get("evidenceRef") == f"decision:{(b or {}).get('id')}", rows)
        check("clean decide: no LIFECYCLE_SYNC_FAILED / DELIVERED stamp (a first-attempt success adds nothing)",
              not audit(base, "LIFECYCLE_SYNC_FAILED", ref) and not audit(base, "LIFECYCLE_SYNC_DELIVERED", ref))

        # ---- (a) origination answers 5xx: committed, PENDING, loud; back + sweep -> DELIVERED
        ref = refs["A"]
        ORIG["mode"], WF["mode"] = "503", "ok"
        st, b, h, dt = decide(base, ref)
        hdr = h.get(HDR, "")
        dec_a = (b or {}).get("id") if isinstance(b, dict) else None
        print(f"   decide {ref} (origination 503) -> {st} in {dt:.1f}s; {HDR}: {hdr}")
        check("(a) the decide commits though origination answers 503", st == 200 and (b or {}).get("status") == "DECIDED",
              (st, b))
        check("(a) the header keeps its tokens and order and ENDS '; outbox=1 pending'",
              re.fullmatch(r"application=FAILED\(503 [^;]*\); workflow=EVIDENCED:NEXT_STAGE; outbox=1 pending", hdr)
              is not None, hdr)
        rows = rows_by_target(base, ref)
        o = rows.get("ORIGINATION_LIFECYCLE") or {}
        check("(a) the origination row is PENDING after 1 attempt (lastHttpStatus 503, lastError the receiver's own"
              " message); the workflow row DELIVERED",
              o.get("status") == "PENDING" and o.get("attempts") == 1 and o.get("lastHttpStatus") == 503
              and "restarting" in str(o.get("lastError")) and o.get("nextAttemptAt") is not None
              and (rows.get("WORKFLOW_EVIDENCE") or {}).get("status") == "DELIVERED", rows)
        sf = audit(base, "LIFECYCLE_SYNC_FAILED", ref)
        check("(a) LIFECYCLE_SYNC_FAILED stamped once, for origination-service, SYSTEM, httpStatus 503, outbox PENDING",
              len(sf) == 1 and (sf[0].get("detail") or {}).get("target") == "origination-service"
              and sf[0].get("actorType") == "SYSTEM" and (sf[0].get("detail") or {}).get("httpStatus") == 503
              and (sf[0].get("detail") or {}).get("outboxStatus") == "PENDING", sf)
        check("(a) the stub's status has not moved yet", ORIG["status"].get(ref) is None, ORIG["status"].get(ref))
        ORIG["mode"] = "ok"
        time.sleep(1.3)   # past the 1 s backoff
        before = len(posts(ORIG["posts"], ref))
        st, sw, _, _ = sweep(base)
        print(f"   sweep -> {st} {sw}")
        rows = rows_by_target(base, ref)
        o = rows.get("ORIGINATION_LIFECYCLE") or {}
        check("(a) origination back + a sweep: the row is DELIVERED after 2 attempts, outcome MOVED:DECLINED",
              st == 200 and o.get("status") == "DELIVERED" and o.get("attempts") == 2
              and o.get("outcome") == "MOVED:DECLINED" and o.get("deliveredAt") is not None, (st, sw, o))
        check("(a) ...and the status moved (the receiver derived DECLINED from decision-service's history)",
              ORIG["status"].get(ref) == "DECLINED", ORIG["status"].get(ref))
        ld = audit(base, "LIFECYCLE_SYNC_DELIVERED", ref)
        check("(a) LIFECYCLE_SYNC_DELIVERED stamped once: SYSTEM, origination-service, attempts 2",
              len(ld) == 1 and ld[0].get("actorType") == "SYSTEM"
              and (ld[0].get("detail") or {}).get("target") == "origination-service"
              and (ld[0].get("detail") or {}).get("attempts") == 2
              and (ld[0].get("detail") or {}).get("decisionId") == dec_a, ld)
        new = posts(ORIG["posts"], ref)[before:]
        check("(e) the late post re-read decision-service's history inside it (200 in < 3 s: no connection held)",
              len(new) == 1 and new[0]["reread"] == 200 and new[0]["reread_s"] < 3, new)
        # (d) a DELIVERED row is never posted again
        n_o, n_w = len(posts(ORIG["posts"], ref)), len(posts(WF["posts"], ref))
        st, sw, _, _ = sweep(base)
        check("(d) a second sweep posts nothing for the delivered act (no new origination / workflow post)",
              st == 200 and len(posts(ORIG["posts"], ref)) == n_o and len(posts(WF["posts"], ref)) == n_w, (sw,))
        sws = audit(base, "LIFECYCLE_OUTBOX_SWEPT", "sweep")
        check("(f) each sweep-now is stamped LIFECYCLE_OUTBOX_SWEPT naming the SERVICE principal (SYSTEM)",
              len(sws) >= 2 and all((e.get("detail") or {}).get("requestedBy") == SVC and e.get("actorType") == "SYSTEM"
                                    and (e.get("detail") or {}).get("requestedByKind") == "SERVICE" for e in sws), sws)

        # ---- (a') workflow DOWN (connection refused), then back on its port
        ref = refs["B"]
        ORIG["mode"] = "ok"
        wf.down()
        st, b, h, dt = decide(base, ref)
        hdr = h.get(HDR, "")
        print(f"   decide {ref} (workflow down) -> {st} in {dt:.1f}s; {HDR}: {hdr}")
        check("(a') with workflow-service DOWN the decide commits; the header says FAILED(502 ...) and outbox=1 pending",
              st == 200 and re.fullmatch(r"application=MOVED:DECLINED; workflow=FAILED\(502 [^;]*\); outbox=1 pending",
                                         hdr) is not None, (st, hdr))
        w = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        check("(a') the workflow row is PENDING (connection refused is retried, not refused)",
              w.get("status") == "PENDING" and w.get("attempts") == 1, w)
        ref2 = refs["I"]
        st, b, h, dt = decide(base, ref2)
        check(f"(a') a second decide ({ref2}) with workflow still down: committed, outbox=1 pending",
              st == 200 and h.get(HDR, "").endswith("; outbox=1 pending"), (st, h.get(HDR)))
        time.sleep(1.3)
        st, sw, _, _ = sweep(base)
        w1 = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        w2 = rows_by_target(base, ref2).get("WORKFLOW_EVIDENCE") or {}
        print(f"   sweep with workflow down -> {st} {sw}")
        check("(a') a sweep with workflow still DOWN posts to it ONCE: the first row is retried (attempts 2, PENDING),"
              " the second is deferred to the next sweep (not attempted), the sweep says deferred 1",
              st == 200 and (sw or {}).get("attempted") == 1 and (sw or {}).get("deferred") == 1
              and w1.get("status") == "PENDING" and w1.get("attempts") == 2
              and w2.get("status") == "PENDING" and w2.get("attempts") == 1, (sw, w1, w2))
        wf.up()
        time.sleep(2.3)   # past backoff(2) = 2 s
        st, sw, _, _ = sweep(base)
        w = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        w2 = rows_by_target(base, ref2).get("WORKFLOW_EVIDENCE") or {}
        check("(a') workflow back on its port + a sweep: both DELIVERED (EVIDENCED), LIFECYCLE_SYNC_DELIVERED stamped",
              st == 200 and w.get("status") == "DELIVERED" and w.get("outcome") == "EVIDENCED:NEXT_STAGE"
              and w2.get("status") == "DELIVERED" and len(audit(base, "LIFECYCLE_SYNC_DELIVERED", ref)) == 1
              and len(audit(base, "LIFECYCLE_SYNC_DELIVERED", ref2)) == 1, (sw, w, w2))
        wp = posts(WF["posts"], ref)
        check("(e) the late evidence post re-read the act from decision-service inside it (200 in < 3 s)",
              wp and wp[-1]["reread"] == 200 and wp[-1]["reread_s"] < 3, wp)

        # ---- (c) a 409 is REFUSED, never retried
        ref = refs["C"]
        WF["mode"] = "409"
        st, b, h, dt = decide(base, ref)
        hdr = h.get(HDR, "")
        print(f"   decide {ref} (workflow 409) -> {st}; {HDR}: {hdr}")
        check("(c) a refused evidence post: the decide commits; workflow=REFUSED(409 ...) and NO outbox segment"
              " (a refusal is not pending)",
              st == 200 and re.fullmatch(r"application=MOVED:DECLINED; workflow=REFUSED\(409 [^;]*STAGE_BLOCKED[^;]*\)",
                                         hdr) is not None, (st, hdr))
        w = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        check("(c) the row is REFUSED for good: attempts 1, lastHttpStatus 409, lastError the receiver's own message",
              w.get("status") == "REFUSED" and w.get("attempts") == 1 and w.get("lastHttpStatus") == 409
              and "STAGE_BLOCKED" in str(w.get("lastError")) and w.get("nextAttemptAt") is None, w)
        sf = [e for e in audit(base, "LIFECYCLE_SYNC_FAILED", ref) if (e.get("detail") or {}).get("target") == "workflow-service"]
        check("(c) the first-attempt refusal keeps the emitters' contract: LIFECYCLE_SYNC_FAILED, httpStatus 409,"
              " outboxStatus REFUSED",
              len(sf) == 1 and (sf[0].get("detail") or {}).get("httpStatus") == 409
              and (sf[0].get("detail") or {}).get("outboxStatus") == "REFUSED", sf)
        sr0 = [e for e in audit(base, "LIFECYCLE_SYNC_REFUSED", ref) if (e.get("detail") or {}).get("target") == "workflow-service"]
        check("(c) ...and states the outbox outcome too: one LIFECYCLE_SYNC_REFUSED (SYSTEM, 409, attempts 1)",
              len(sr0) == 1 and sr0[0].get("actorType") == "SYSTEM"
              and (sr0[0].get("detail") or {}).get("httpStatus") == 409
              and (sr0[0].get("detail") or {}).get("attempts") == 1, sr0)
        WF["mode"] = "ok"
        n_w = len(posts(WF["posts"], ref))
        time.sleep(1.3)
        st, sw, _, _ = sweep(base)
        w2 = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        check("(c) a later sweep never retries the REFUSED row (no new post; attempts still 1)",
              st == 200 and len(posts(WF["posts"], ref)) == n_w and w2.get("status") == "REFUSED"
              and w2.get("attempts") == 1, (sw, w2))
        # a sweep's refusal (after a 5xx first attempt) is LIFECYCLE_SYNC_REFUSED
        ref = refs["D"]
        WF["mode"] = "503"
        st, b, h, dt = decide(base, ref)
        check("(c) a 5xx first attempt leaves the workflow row PENDING (outbox=1 pending)",
              st == 200 and h.get(HDR, "").endswith("; outbox=1 pending"), h.get(HDR))
        WF["mode"] = "409"
        time.sleep(1.3)
        sweep(base)
        w = rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}
        sr = audit(base, "LIFECYCLE_SYNC_REFUSED", ref)
        check("(c) the sweep's 409 makes it REFUSED and stamps LIFECYCLE_SYNC_REFUSED (SYSTEM, 409, attempts 2)",
              w.get("status") == "REFUSED" and w.get("attempts") == 2 and len(sr) == 1
              and sr[0].get("actorType") == "SYSTEM" and (sr[0].get("detail") or {}).get("httpStatus") == 409
              and (sr[0].get("detail") or {}).get("attempts") == 2, (w, sr))
        WF["mode"] = "ok"
        n_w = len(posts(WF["posts"], ref))
        time.sleep(1.3)
        sweep(base)
        check("(c) ...and is never retried after", len(posts(WF["posts"], ref)) == n_w
              and (rows_by_target(base, ref).get("WORKFLOW_EVIDENCE") or {}).get("attempts") == 2)

        # ---- 5xx to the maximum (3 attempts) -> FAILED, still listed
        ref = refs["E"]
        ORIG["mode"] = "503"
        st, b, h, dt = decide(base, ref)
        time.sleep(1.3)
        sweep(base)          # attempt 2 (silent)
        o2 = rows_by_target(base, ref).get("ORIGINATION_LIFECYCLE") or {}
        n_sf2 = len(audit(base, "LIFECYCLE_SYNC_FAILED", ref))
        time.sleep(2.3)      # backoff(2) = 2 s
        sweep(base)          # attempt 3 = max -> FAILED
        o3 = rows_by_target(base, ref).get("ORIGINATION_LIFECYCLE") or {}
        sf = audit(base, "LIFECYCLE_SYNC_FAILED", ref)
        check("(c) a retry that fails again is silent until the maximum (attempt 2: PENDING, still one stamp)",
              o2.get("status") == "PENDING" and o2.get("attempts") == 2 and n_sf2 == 1, (o2, n_sf2))
        check("(c) past max-attempts (3) the row is FAILED and a second LIFECYCLE_SYNC_FAILED says so",
              o3.get("status") == "FAILED" and o3.get("attempts") == 3 and len(sf) == 2
              and any((e.get("detail") or {}).get("outboxStatus") == "FAILED" for e in sf), (o3, sf))
        failed = outbox(base, status="FAILED") or []
        check("(c) the FAILED row stays visible: GET /lifecycle/outbox?status=FAILED lists it",
              any(r.get("id") == o3.get("id") for r in failed), failed)
        ORIG["mode"] = "ok"
        n_o = len(posts(ORIG["posts"], ref))
        sweep(base)
        check("(c) a FAILED row is not retried", len(posts(ORIG["posts"], ref)) == n_o)

        # ---- (e) while a sweep's post HANGS, decision-service still answers its reads at once
        ref = refs["G"]
        ORIG["mode"] = "hang"
        st, b, h, dt = decide(base, ref)
        print(f"   decide {ref} (origination hangs) -> {st} in {dt:.1f}s; {HDR}: {h.get(HDR)}")
        check("(e) a hung origination: the decide answers inside its bound, FAILED(502 ... did not answer within"
              " 4000 ms), outbox=1 pending",
              st == 200 and "did not answer within 4000 ms" in h.get(HDR, "")
              and h.get(HDR, "").endswith("; outbox=1 pending") and dt < 25, (st, dt, h.get(HDR)))
        time.sleep(1.3)
        res = {}
        th = threading.Thread(target=lambda: res.update(sw=sweep(base)))
        th.start()
        time.sleep(1.0)       # the sweep is now inside its (hung) post
        st1, _, _, d1 = call(base, "GET", f"/api/decisions/{ref}/history", timeout=10)
        st2, _, _, d2 = call(base, "GET", f"/api/decisions/lifecycle/outbox?ref={ref}", timeout=10)
        th.join(30)
        print(f"   reads during the hung sweep post: history {st1} in {d1:.2f}s, outbox {st2} in {d2:.2f}s")
        check("(e) during a hung sweep post the service's DB reads answer at once (< 2 s): no connection is held",
              st1 == 200 and st2 == 200 and d1 < 2 and d2 < 2, (st1, d1, st2, d2))
        check("(e) the hung sweep itself answers within the post's bound", "sw" in res and res["sw"][0] == 200,
              res.get("sw"))
        ORIG["mode"] = "ok"

        # ---- (f) the sweep-now gate
        st, b, _, _ = sweep(base, actor=None)
        check("(f) sweep-now with no X-Actor is 400", st == 400, (st, b))
        st, b, _, _ = sweep(base, actor="rm.head")
        check("(f) a HUMAN without CREDIT_OPS is 403 forbiddenAutonomy naming the role", st == 403
              and "CREDIT_OPS" in json.dumps(b), (st, b))
        ai = None
        stc, recs, _, _ = call(CONFIG_URL, "GET", "/api/masters/ACTOR_ROLE", timeout=20)
        for r in (recs if isinstance(recs, list) else []):
            p = r.get("payload") or {}
            if "AI_AGENT" in (p.get("roles") or []) and not p.get("principalKind") and r.get("status") == "ACTIVE":
                ai = r.get("recordKey")
                break
        if ai:
            st, b, _, _ = sweep(base, actor=ai)
            check(f"(f) an AI_AGENT ({ai}) is 403 forbiddenAutonomy", st == 403 and "AI_AGENT" in json.dumps(b), (st, b))
        else:
            check("(f) an AI_AGENT actor exists in the directory to probe with", False, "none found")
        st, b, _, _ = sweep(base, actor="credit.ops")
        sws = [e for e in audit(base, "LIFECYCLE_OUTBOX_SWEPT", "sweep") if e.get("actor") == "credit.ops"]
        check("(f) a CREDIT_OPS operator is 200 and stamped LIFECYCLE_OUTBOX_SWEPT as HUMAN under its own name",
              st == 200 and (b or {}).get("requestedBy") == "credit.ops" and len(sws) == 1
              and sws[0].get("actorType") == "HUMAN", (st, b, sws))

        # ---- #404: the case view's cad section quotes each case's decisionId verbatim from the CAD read
        st, b, _, _ = call(base, "POST", "/api/cad/cases",
                           {"applicationRef": CAD_REF, "counterpartyName": "Stub", "cpType": "NEW"}, "cad.officer",
                           timeout=90)
        new_case = ((b or {}).get("cadCase") or {}).get("id") if isinstance(b, dict) else None
        check(f"#404 setup: a CAD case opened on {CAD_REF} records its sanction #10",
              st == 200 and ((b or {}).get("cadCase") or {}).get("decisionId") == 10, (st, b))
        st, cv, _, _ = call(base, "GET", f"/api/case/{CAD_REF}", timeout=90)
        cad = (cv or {}).get("cad") if isinstance(cv, dict) else None
        facts = (cad or {}).get("facts") or {}
        st2, listed, _, _ = call(base, "GET", f"/api/cad/cases?applicationRef={CAD_REF}")
        want = {c.get("id"): c.get("decisionId", "<absent>") for c in (listed if isinstance(listed, list) else [])}
        got = {c.get("id"): c.get("decisionId", "<absent>") for c in (facts.get("cases") or [])}
        st3, one, _, _ = call(base, "GET", f"/api/cad/cases/{new_case}")
        latest = facts.get("latest") or {}
        check("#404 the case view answers and its cad section is OK", st == 200 and (cad or {}).get("state") == "OK",
              (st, cad))
        check("#404 cad.cases[] quotes decisionId verbatim from GET /api/cad/cases?applicationRef= (the legacy case"
              " #4 null, stated; the new case #10)",
              st2 == 200 and got == want and got.get(CAD_CASE, "<absent>") is None and got.get(new_case) == 10,
              {"view": got, "read": want})
        check("#404 cad.latest quotes the latest case's decisionId verbatim from GET /api/cad/cases/{id}",
              st3 == 200 and latest.get("id") == new_case and "decisionId" in latest
              and latest.get("decisionId") == ((one or {}).get("cadCase") or {}).get("decisionId") == 10, latest)
        check("#404 decisionId is not listed as not stated (the read returned it)",
              not [n for n in ((cad or {}).get("notStated") or []) if "decisionId" in n], (cad or {}).get("notStated"))

        # ---- (b) CRASH between commit and post
        svc.kill()
        svc = Service(env, data, "queued", tuned + ["-Dhelix.decision.lifecycle-outbox.immediate=false"])
        up = svc.wait_up()
        check("(b) private decision-service re-boots with immediate=false (the crash switch)", up, svc.tail())
        if not up:
            return
        base = svc.base
        ref = refs["F"]
        t_act = time.time()
        st, b, h, dt = decide(base, ref)
        hdr = h.get(HDR, "")
        dec_f = (b or {}).get("id") if isinstance(b, dict) else None
        print(f"   decide {ref} (immediate off) -> {st}; {HDR}: {hdr}")
        check("(b) the decide commits; every row QUEUED, the header ends '; outbox=2 pending'",
              st == 200 and re.fullmatch(r"application=QUEUED\(outbox #\d+\); workflow=QUEUED\(outbox #\d+\); "
                                         r"outbox=2 pending", hdr) is not None, (st, hdr))
        st, b, h, dt = call(base, "POST", f"/api/cad/cases/{CAD_CASE}/limit-release",
                            {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                             "comment": "outbox suite"}, "cad.maker", timeout=90)
        hdr = h.get(HDR, "")
        print(f"   CAD limit release #{CAD_CASE} (immediate off) -> {st}; {HDR}: {hdr}")
        check("(b) a CAD limit release commits; its one evidence row QUEUED, no application= part",
              st == 200 and ((b or {}).get("cadCase") or {}).get("status") == "LIMIT_RELEASED"
              and re.fullmatch(r"workflow=QUEUED\(outbox #\d+\); outbox=1 pending", hdr) is not None, (st, hdr))
        check("(b) nothing was posted before the crash",
              not posts(ORIG["posts"], ref, t_act) and not posts(WF["posts"], ref, t_act)
              and not posts(WF["posts"], CAD_REF, t_act))
        svc.kill()           # the crash: the rows are committed, the posts never made
        # a delivered-but-unmarked row as the crash would leave it: H's DELIVERED origination row, back to PENDING
        con = sqlite3.connect(db, timeout=30)
        try:
            h_row = con.execute("select id from lifecycle_outbox where application_ref = ? and target ="
                                " 'ORIGINATION_LIFECYCLE'", (refs["H"],)).fetchone()
            con.execute("update lifecycle_outbox set status = 'PENDING', next_attempt_at = 0, delivered_at = NULL"
                        " where id = ?", (h_row[0],))
            con.commit()
            lost = True
        except (sqlite3.Error, TypeError) as e:
            lost = False
            lost_err = str(e)
        finally:
            con.close()
        check("(d) setup: the delivered origination row of the clean decide is put back to PENDING (a mark lost in"
              " the crash)", lost, None if lost else lost_err)
        status_h = ORIG["status"].get(refs["H"])
        # The kill switch stops EVERY lifecycle post, the sweep's too: booted with helix.decision.lifecycle-sync
        # .enabled=false over the same rows, sweep-now posts nothing and every row stays PENDING.
        ks = Service(env, data, "killswitch", tuned + ["-Dhelix.decision.lifecycle-sync.enabled=false"])
        ks_up = ks.wait_up()
        check("(k) a kill-switch boot over the crashed rows comes up", ks_up, ks.tail())
        if ks_up:
            n_o, n_wf = len(ORIG["posts"]), len(WF["posts"])
            st_k, sw_k, _, _ = sweep(ks.base)
            rows_k = rows_by_target(ks.base, ref)
            check("(k) with the kill switch off, sweep-now posts NOTHING (attempted 0, no post) and the rows stay PENDING",
                  st_k == 200 and isinstance(sw_k, dict) and sw_k.get("attempted") == 0
                  and len(ORIG["posts"]) == n_o and len(WF["posts"]) == n_wf
                  and all(r.get("status") == "PENDING" and r.get("attempts") == 0 for r in rows_k.values())
                  and len(rows_k) == 2, (st_k, sw_k, rows_k))
        ks.kill()
        svc = Service(env, data, "restart", tuned)
        up = svc.wait_up()
        check("(b) the KILLED service restarts over the same data dir", up, svc.tail())
        if not up:
            return
        base = svc.base
        st_d, cur, _, _ = call(base, "GET", f"/api/decisions/{ref}")
        rows = rows_by_target(base, ref)
        check("(b) after the crash the decision of record is DECIDED and both rows are still PENDING, 0 attempts",
              st_d == 200 and (cur or {}).get("status") == "DECIDED"
              and all(r.get("status") == "PENDING" and r.get("attempts") == 0 for r in rows.values())
              and len(rows) == 2, (cur, rows))
        n_h_o = len(posts(ORIG["posts"], refs["H"]))
        st, sw, _, _ = sweep(base)
        print(f"   sweep after restart -> {st} {sw}")
        rows = rows_by_target(base, ref)
        check("(b) the sweep delivers both rows of the crashed decide (DELIVERED, attempts 1)",
              st == 200 and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows.values())
              and len(rows) == 2, (sw, rows))
        check("(b) ...exactly one post each, and the status moved to DECLINED",
              len(posts(ORIG["posts"], ref, t_act)) == 1 and len(posts(WF["posts"], ref, t_act)) == 1
              and ORIG["status"].get(ref) == "DECLINED", (posts(ORIG["posts"], ref, t_act), ORIG["status"].get(ref)))
        ld = audit(base, "LIFECYCLE_SYNC_DELIVERED", ref)
        check("(b) LIFECYCLE_SYNC_DELIVERED stamped for both targets (SYSTEM, attempts 1, decisionId)",
              sorted((e.get("detail") or {}).get("target") for e in ld) == ["origination-service", "workflow-service"]
              and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("attempts") == 1
                      and (e.get("detail") or {}).get("decisionId") == dec_f for e in ld), ld)
        cad_rows = [r for r in (outbox(base, CAD_REF) or []) if r.get("act") == "CAD_LIMIT_RELEASED"]
        cp = posts(WF["posts"], CAD_REF, t_act)
        check("(b) the crashed CAD limit release's evidence is delivered too (cad:4, one post, re-read the case)",
              len(cad_rows) == 1 and cad_rows[0].get("status") == "DELIVERED"
              and cad_rows[0].get("evidenceRef") == f"cad:{CAD_CASE}" and len(cp) == 1 and cp[0]["reread"] == 200,
              (cad_rows, cp))
        # (d) the re-delivered (unmarked) row: same body, the receiver says NO_CHANGE, nothing moves
        hp = posts(ORIG["posts"], refs["H"])
        r_h = [r for r in (outbox(base, refs["H"]) or []) if r.get("target") == "ORIGINATION_LIFECYCLE"]
        check("(d) the row whose mark was lost is re-delivered once with the SAME body as its first delivery",
              len(hp) == n_h_o + 1 and hp[-1]["body"] == hp[0]["body"], [p["body"] for p in hp])
        check("(d) the receiver answers NO_CHANGE: the row is DELIVERED NO_CHANGE and the status is unchanged",
              len(r_h) == 1 and r_h[0].get("status") == "DELIVERED" and str(r_h[0].get("outcome")).startswith("NO_CHANGE")
              and ORIG["status"].get(refs["H"]) == status_h == "DECLINED", (r_h, ORIG["status"].get(refs["H"])))
        st_h, dh, _, _ = call(base, "GET", f"/api/decisions/{refs['H']}")
        check("(d) the decision of record of the re-delivered act is unchanged (DECIDED DECLINE)",
              st_h == 200 and (dh or {}).get("status") == "DECIDED" and (dh or {}).get("outcome") == "DECLINE", dh)
        n_o, n_w = len(ORIG["posts"]), len(WF["posts"])
        sweep(base)
        check("(d) a sweep after everything is delivered posts nothing at all",
              len(ORIG["posts"]) == n_o and len(WF["posts"]) == n_w, (len(ORIG["posts"]), len(WF["posts"])))
    finally:
        if svc is not None:
            svc.kill()
        orig.down()
        wf.down()
        if BAD:
            print("   private data dir kept for inspection:", data)
        else:
            shutil.rmtree(data, ignore_errors=True)


def real_receiver():
    """(d) against a REAL origination-service (opt-in: HELIX_OUTBOX_REAL_DATA = a populated data dir to COPY from,
    HELIX_ORIGINATION_JAR = the origination jar, default the repo's). Both decision.db and origination.db are copied
    with sqlite backup (the source is never written). A deal whose status is already derived from its DECIDED
    decision gets a PENDING outbox row for that very DECIDED event — a delivery whose mark a crash lost — and the
    sweep re-delivers it: the real receiver re-reads the private decision-service's history and answers NO_CHANGE,
    and the status of record (status, basis, decision id, changed-at, attributed-to) is byte-identical."""
    src = os.environ.get("HELIX_OUTBOX_REAL_DATA")
    if not src:
        print("   NOTE: HELIX_OUTBOX_REAL_DATA not set: the real-origination re-delivery section is skipped")
        return
    ojar = os.environ.get("HELIX_ORIGINATION_JAR",
                          os.path.join(ROOT, "origination-service", "target", "origination-service.jar"))
    if not os.path.isfile(ojar):
        check("(d-real) the origination jar exists", False, ojar)
        return
    data = tempfile.mkdtemp(prefix="outbox-real-")
    try:
        for name in ("decision.db", "origination.db"):
            s_ = sqlite3.connect(f"file:{os.path.join(src, name)}?mode=ro", uri=True)
            d_ = sqlite3.connect(os.path.join(data, name))
            try:
                s_.backup(d_)
            finally:
                d_.close()
                s_.close()
    except sqlite3.Error as e:
        check("(d-real) decision.db and origination.db are copied from HELIX_OUTBOX_REAL_DATA", False, str(e))
        shutil.rmtree(data, ignore_errors=True)
        return
    o = sqlite3.connect(os.path.join(data, "origination.db"))
    d = sqlite3.connect(os.path.join(data, "decision.db"))
    pick = None
    for ref, status, basis, sdid in o.execute(
            "select reference, status, status_basis, status_decision_id from loan_applications where status_basis ="
            " 'LIFECYCLE' and status in ('APPROVED', 'DECLINED', 'CONDITIONALLY_APPROVED') order by id desc"):
        lat = d.execute("select id, status from credit_decisions where application_reference = ? order by"
                        " created_at desc, id desc limit 1", (ref,)).fetchone()
        if lat and lat[0] == sdid and lat[1] == "DECIDED":
            pick = (ref, sdid)
            break
    o.close()
    d.close()
    check("(d-real) the copy holds a deal whose status is derived from its latest, DECIDED decision", pick, pick)
    if not pick:
        return
    ref, did = pick
    wf = Stub(WfHandler)
    dead = free_port()
    dport, oport = free_port(), free_port()
    DEC["base"] = f"http://127.0.0.1:{dport}"
    common = {"HELIX_DATA_DIR": data, "CONFIG_SERVICE_URL": CONFIG_URL,
              "WORKFLOW_SERVICE_URL": f"http://127.0.0.1:{wf.port}",
              "COUNTERPARTY_SERVICE_URL": f"http://127.0.0.1:{dead}", "RISK_SERVICE_URL": f"http://127.0.0.1:{dead}",
              "LIMIT_SERVICE_URL": f"http://127.0.0.1:{dead}", "FINEXTRACT_SERVICE_URL": f"http://127.0.0.1:{dead}"}
    denv = dict(os.environ, SERVER_PORT=str(dport), ORIGINATION_SERVICE_URL=f"http://127.0.0.1:{oport}", **common)
    oenv = dict(os.environ, SERVER_PORT=str(oport), DECISION_SERVICE_URL=f"http://127.0.0.1:{dport}", **common)
    quiet = ["-Dhelix.decision.lifecycle-outbox.sweep-interval-ms=3600000"]
    dsvc = osvc = None
    try:
        dsvc = Service(denv, data, "real-schema", quiet)
        up = dsvc.wait_up()
        dsvc.kill()
        check("(d-real) decision-service applies V99.7.49 over the copied, populated decision.db", up, dsvc.tail())
        if not up:
            return
        con = sqlite3.connect(os.path.join(data, "decision.db"), timeout=30)
        now = int(time.time() * 1000)
        cur = con.execute("insert into lifecycle_outbox (application_ref, target, act, event, decision_id, evidence_ref,"
                          " status, attempts, next_attempt_at, last_attempt_at, created_at) values (?, ?, ?, ?, ?, ?,"
                          " 'PENDING', 1, 0, ?, ?)", (ref, "ORIGINATION_LIFECYCLE", "CREDIT_DECISION_DECIDED",
                                                      "DECIDED", did, f"decision:{did}", now - 60000, now - 60000))
        row_id = cur.lastrowid
        con.commit()
        con.close()
        osvc = Service(oenv, data, "real-origination", [], jar=ojar)
        dsvc = Service(denv, data, "real", quiet)
        up_o, up_d = osvc.wait_up(), dsvc.wait_up()
        check("(d-real) a private origination-service and decision-service boot over the copy", up_o and up_d,
              (osvc.tail() if not up_o else "") + (dsvc.tail() if not up_d else ""))
        if not (up_o and up_d):
            return
        keys = ["status", "statusBasis", "statusDecisionId", "statusChangedAt", "statusAttributedTo"]
        st0, a0, _, _ = call(osvc.base, "GET", f"/api/applications/{ref}")
        st, sw, _, _ = sweep(dsvc.base)
        st1, a1, _, _ = call(osvc.base, "GET", f"/api/applications/{ref}")
        row = next((r for r in (outbox(dsvc.base, ref) or []) if r.get("id") == row_id), {})
        print(f"   real origination re-delivery {ref} #{did}: sweep {st} {sw}; row {row.get('status')} {row.get('outcome')}")
        check("(d-real) the sweep re-delivers the row to the REAL origination-service: DELIVERED, outcome NO_CHANGE",
              st == 200 and row.get("status") == "DELIVERED" and str(row.get("outcome")).startswith("NO_CHANGE"),
              (sw, row))
        check("(d-real) the status of record is byte-identical before and after the re-delivery",
              st0 == st1 == 200 and {k: (a0 or {}).get(k) for k in keys} == {k: (a1 or {}).get(k) for k in keys},
              ({k: (a0 or {}).get(k) for k in keys}, {k: (a1 or {}).get(k) for k in keys}))
    finally:
        for s_ in (dsvc, osvc):
            if s_ is not None:
                s_.kill()
        wf.down()
        if not BAD:
            shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
        real_receiver()
    finally:
        print(f"== {SUITE}: {OK} passed, {BAD} failed ==")
    sys.exit(1 if BAD or OK == 0 else 0)
