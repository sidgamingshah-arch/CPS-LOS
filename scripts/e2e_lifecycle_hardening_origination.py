#!/usr/bin/env python3
"""Lifecycle hardening (origination): the review findings on the derived application status, each proved
against PRIVATE origination-service boots — never the shared stack.

Three private boots on OS-assigned free ports (never 8080-8093 / 8101-8110 / 5173), each over its own COPY of
an origination database (HELIX_ORIG_SEED_DB, copied with the sqlite3 backup API — never written in place) or,
when none is given, over an empty data dir with applications created through the API:

  WO  HELIX_ORIGINATION_STATUS_PATCH_MODE=WITHDRAW_ONLY, a healthy stub actor directory
  AD  ADMIN, a healthy stub actor directory
  DN  ADMIN, an actor directory that answers 503 from cold start (the governed fail-closed outage)

decision-service is an in-process stub (GET /api/decisions/{ref}/history scripted per deal, POST
/lifecycle/withdrawn answered after a scripted delay); counterparty / limit / workflow / FinExtract are released
ports. Fixture statuses are set on the private COPY only.

  #1  WITHDRAW_ONLY withdraw uses StatusOfRecord.derive over the whole history: an unverifiable history is a
      502, an unrecognised row a 409, a binding row (after normalisation) 409 DECIDED_CANNOT_WITHDRAW; a
      WITHDRAWN deal over a binding derivation reads inSync=false and reconcile reports WITHDRAWN_OVER_BINDING.
  #2  ADMIN: a lifecycle-owned target over a NON-empty history is 409 STATUS_IS_DERIVED (502 when unreadable);
      an empty history still types it (the §7.1(b) fixtures); any move out of WITHDRAWN is 409
      APPLICATION_WITHDRAWN.
  #3  ADMIN: an unresolvable principal kind is never read as HUMAN (directory outage -> 403, nothing written).
  #4  Overlapping events: a DECIDED that loses the write race to a ROUTED is re-derived (bounded), not dropped.
  #5  The 'COMMITTEE' marker on a non-committee row is 409 DECIDER_NOT_HUMAN.
  #6  Reconcile reports a typed RETURNED with no decision of record as DRIFT_NO_DECISION.
  #7  APPLICATION_LIFECYCLE_REFUSED records the caller's directory-resolved kind.
  #27 The WITHDRAWN callback's read timeout outlasts the callee's bounded worst case (a 7 s answer is CLOSED).

Usage: python3 scripts/e2e_lifecycle_hardening_origination.py [path/to/origination-service.jar]
Env:   HELIX_ORIG_SEED_DB  an origination.db to COPY (read-only) for the fixture rows (optional).
"""
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "origination-service", "target",
                                                          "origination-service.jar")
SEED_DB = os.environ.get("HELIX_ORIG_SEED_DB")
SUITE = "e2e_lifecycle_hardening_origination"
DECISION_SVC = "system.decision-service"
PASS = 0
FAIL = 0
PROCS = []
SERVERS = []
DIRS = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} :: {str(detail)[:900]}")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(base, method, path, body=None, actor=None, timeout=40):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)
    except Exception as e:   # a timeout / reset is reported, never raised
        return 0, str(e), {}


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


# ------------------------------------------------------------------------------------------------ stubs
ACTORS = {
    "rm.user": {"roles": ["RM"]},
    "credit.ops": {"roles": ["CREDIT_OPS"]},
    "credit.officer": {"roles": ["CREDIT_OFFICER"]},
    "ai.holder": {"roles": ["AI_AGENT", "RM"]},
    "decl.ai": {"roles": ["RM"], "principalKind": "AI_AGENT"},
    "svc.declared": {"roles": ["RM"], "principalKind": "SERVICE"},
}


def start_config_stub(down):
    """GET /api/masters/{ACTOR_ROLE|ACTION_ROLE|GOVERNANCE_POSTURE}; `down` answers 503 to every read."""
    records = [{"id": i + 1, "masterType": "ACTOR_ROLE", "recordKey": k, "payload": v, "status": "ACTIVE",
                "version": 1} for i, (k, v) in enumerate(ACTORS.items())]

    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            path = self.path.split("?")[0]
            if down:
                return self._send(503, {"message": "config-service stub: unavailable"})
            if path == "/api/masters/ACTOR_ROLE":
                return self._send(200, records)
            if path.startswith("/api/masters/"):
                return self._send(200, [])
            return self._send(404, {"message": "not found"})

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", free_port()), H)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SERVERS.append(srv)
    return f"http://127.0.0.1:{srv.server_address[1]}"


class DecisionStub:
    """history[ref]: a list (static), {"fail": code}, or {"script": [{"delay": s, "rows": [...]}, ...]} consumed one
    entry per read (the last entry is sticky). withdrawn_delay[ref]: seconds before POST /lifecycle/withdrawn answers."""

    def __init__(self):
        self.history = {}
        self.calls = {}
        self.withdrawn_delay = {}
        self.posts = []
        self.lock = threading.Lock()
        stub = self

        class H(BaseHTTPRequestHandler):
            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                parts = self.path.split("?")[0].strip("/").split("/")
                if len(parts) == 4 and parts[:2] == ["api", "decisions"] and parts[3] == "history":
                    ref = urllib.parse.unquote(parts[2])
                    with stub.lock:
                        h = stub.history.get(ref, [])
                        n = stub.calls.get(ref, 0)
                        stub.calls[ref] = n + 1
                    if isinstance(h, dict) and "fail" in h:
                        return self._send(h["fail"], {"message": "decision-service stub: history unavailable"})
                    if isinstance(h, dict) and "script" in h:
                        step = h["script"][min(n, len(h["script"]) - 1)]
                        if step.get("delay"):
                            time.sleep(step["delay"])
                        return self._send(200, step["rows"])
                    return self._send(200, h)
                return self._send(404, {"message": "not found"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                parts = self.path.split("?")[0].strip("/").split("/")
                ref = urllib.parse.unquote(parts[2]) if len(parts) > 2 else ""
                with stub.lock:
                    stub.posts.append({"path": self.path, "actor": self.headers.get("X-Actor")})
                    delay = stub.withdrawn_delay.get(ref, 0)
                if delay:
                    time.sleep(delay)
                return self._send(200, {"outcome": "CLOSED"})

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", free_port()), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        SERVERS.append(self.srv)

    def url(self):
        return f"http://127.0.0.1:{self.srv.server_address[1]}"


def released():
    return f"http://127.0.0.1:{free_port()}"


# ------------------------------------------------------------------------------------------------ boots
def copy_db(dst_dir):
    if not SEED_DB:
        return
    src = sqlite3.connect(f"file:{SEED_DB}?mode=ro", uri=True)
    dst = sqlite3.connect(os.path.join(dst_dir, "origination.db"))
    with dst:
        src.backup(dst)
    src.close()
    dst.close()


def boot(name, mode, config_url, decision_url):
    d = tempfile.mkdtemp(prefix=f"lc-harden-{name}-")
    DIRS.append(d)
    copy_db(d)
    port = free_port()
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=d, CONFIG_SERVICE_URL=config_url,
               DECISION_SERVICE_URL=decision_url, COUNTERPARTY_SERVICE_URL=released(),
               LIMIT_SERVICE_URL=released(), WORKFLOW_SERVICE_URL=released(), FINEXTRACT_SERVICE_URL=released(),
               HELIX_ORIGINATION_STATUS_PATCH_MODE=mode, HELIX_SECURITY_MODE="none")
    log = open(os.path.join(d, "boot.log"), "w")
    p = subprocess.Popen(["java", "-jar", JAR], env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    return {"name": name, "base": f"http://127.0.0.1:{port}", "dir": d, "proc": p}


def wait_up(b):
    for _ in range(180):
        if b["proc"].poll() is not None:
            return False
        try:
            with urllib.request.urlopen(b["base"] + "/actuator/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(1)
    return False


def db(b):
    return sqlite3.connect(os.path.join(b["dir"], "origination.db"), timeout=15)


def refs_of(b, n):
    """n NEW fixture applications on this boot's private database (inserted after Flyway built the schema, so the
    suite needs no counterparty / directory upstream to create them; a copied seed's own rows are never touched)."""
    tag = f"LCH-{b['name'].upper()}-{int(time.time()) % 100000}"
    now = int(time.time() * 1000)   # epoch millis, as the service stores its timestamps
    out = []
    with db(b) as c:
        for i in range(n):
            ref = f"{tag}-{i:02d}"
            c.execute("insert into loan_applications (collateral_type, collateral_value, counterparty_id, "
                      "counterparty_name, counterparty_ref, created_at, currency, facility_type, jurisdiction, "
                      "purpose, reference, requested_amount, secured, segment, spread_confirmed, status, "
                      "tenor_months, updated_at) values ('PROPERTY', 15000000, 1, 'Hardening Probe Ltd', "
                      "'CP-HARDEN', ?, 'INR', 'TERM_LOAN', 'IN-RBI', 'lifecycle hardening', ?, "
                      "10000000, 1, 'MID_CORPORATE', 0, 'INTAKE', 24, ?)", (now, ref, now))
            out.append(ref)
    return out


def fixture(b, ref, status, basis=None, decision_id=None):
    """Set a fixture status on THIS boot's private copy (the service is idle; no transaction is open)."""
    with db(b) as c:
        c.execute("update loan_applications set status=?, status_basis=?, status_decision_id=? where reference=?",
                  (status, basis, decision_id, ref))


def app(b, ref):
    st, a, _ = call(b["base"], "GET", f"/api/applications/{urllib.parse.quote(ref)}")
    return a if st == 200 and isinstance(a, dict) else {}


def triple(a):
    return a.get("status"), a.get("statusBasis"), a.get("statusDecisionId")


def audit(b, ref):
    st, rows, _ = call(b["base"], "GET", f"/api/audit/subject?type=Application&id={urllib.parse.quote(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def events(rows, et):
    return [e for e in rows if e.get("eventType") == et]


def patch(b, ref, status, actor):
    return call(b["base"], "PATCH", f"/api/applications/{urllib.parse.quote(ref)}/status", {"status": status},
                actor=actor)


def post_event(b, ref, body, actor=DECISION_SVC):
    return call(b["base"], "POST", f"/api/applications/{urllib.parse.quote(ref)}/lifecycle", body, actor=actor)


def verdict(b, ref):
    st, v, _ = call(b["base"], "GET", f"/api/applications/{urllib.parse.quote(ref)}/lifecycle")
    return st, (v if isinstance(v, dict) else {})


def reconcile(b, ref):
    st, rep, _ = call(b["base"], "POST", f"/api/applications/lifecycle/reconcile?ref={urllib.parse.quote(ref)}",
                      actor="credit.ops")
    return st, (rep if isinstance(rep, dict) else {})


def decided(i, outcome, by="credit.officer", **kw):
    r = {"id": i, "status": "DECIDED", "outcome": outcome, "decidedBy": by, "routedBy": "credit.ops"}
    r.update(kw)
    return r


def pending(i, by="credit.ops"):
    return {"id": i, "status": "PENDING_APPROVAL", "outcome": None, "routedBy": by}


# ------------------------------------------------------------------------------------------------ sections
def section_wo(b, stub):
    R = refs_of(b, 11)
    W1, W2, W3, W4, W5, S1, C1, C2, C3, K1, T1 = R
    for r in (W1, W2, W3, T1):
        fixture(b, r, "SPREADING", "ORIGINATION")
    fixture(b, W4, "WITHDRAWN", "ORIGINATION")
    fixture(b, W5, "WITHDRAWN", "ORIGINATION")
    for r in (S1, C1, C2, C3, K1):
        fixture(b, r, "SPREADING", None)

    print("\n== #1  WITHDRAW_ONLY withdraw derives over the whole history (fail closed) ==")
    stub.history[W1] = ["junk"]
    st, body, _ = patch(b, W1, "WITHDRAWN", "rm.user")
    check("#1: a history row that is not an object: the withdrawal is 502 LIFECYCLE_UNVERIFIABLE, status unchanged",
          st == 502 and "LIFECYCLE_UNVERIFIABLE" in msg(body) and app(b, W1).get("status") == "SPREADING",
          f"{st} {msg(body)} {triple(app(b, W1))}")
    stub.history[W2] = [{"id": 301, "status": "Decided", "outcome": "APPROVE", "decidedBy": "credit.officer"}]
    st, body, _ = patch(b, W2, "WITHDRAWN", "rm.user")
    check("#1: an unrecognised row (status 'Decided'): 409 UNRECOGNISED_DECISION, status unchanged",
          st == 409 and "UNRECOGNISED_DECISION" in msg(body) and app(b, W2).get("status") == "SPREADING",
          f"{st} {msg(body)} {triple(app(b, W2))}")
    stub.history[W3] = [{"id": 311, "status": "DECIDED", "outcome": " approve ", "decidedBy": "credit.officer"}]
    st, body, _ = patch(b, W3, "WITHDRAWN", "rm.user")
    sv, v = verdict(b, W3)
    check("#1: a binding row the derivation normalises (' approve '): 409 DECIDED_CANNOT_WITHDRAW naming #311, "
          "while GET /lifecycle derives APPROVED from the same history",
          st == 409 and "DECIDED_CANNOT_WITHDRAW" in msg(body) and "#311" in msg(body)
          and app(b, W3).get("status") == "SPREADING" and v.get("derivedStatus") == "APPROVED",
          f"{st} {msg(body)} {triple(app(b, W3))} {sv} {v}")
    wd = events(audit(b, W3), "APPLICATION_STATUS_CHANGED")
    check("#1: ...and nothing was written to the trail for the refused withdrawals", not wd
          and not events(audit(b, W1), "APPLICATION_STATUS_CHANGED")
          and not events(audit(b, W2), "APPLICATION_STATUS_CHANGED"), wd)

    stub.history[W4] = [decided(991, "APPROVE")]
    sv, v = verdict(b, W4)
    check("#1: a WITHDRAWN deal over a binding decision of record reads inSync=false (derivedStatus APPROVED)",
          sv == 200 and v.get("inSync") is False and v.get("derivedStatus") == "APPROVED", f"{sv} {v}")
    sr, rep = reconcile(b, W4)
    drift = [d for d in rep.get("drift") or [] if d.get("applicationRef") == W4]
    check("#1: reconcile reports it as WITHDRAWN_OVER_BINDING drift (not 'unchanged'), and moves nothing",
          sr == 200 and drift and drift[0].get("code") == "WITHDRAWN_OVER_BINDING" and rep.get("unchanged") == 0
          and not rep.get("moved") and app(b, W4).get("status") == "WITHDRAWN", f"{sr} {rep}")
    stub.history[W5] = [pending(995)]
    sv, v = verdict(b, W5)
    sr, rep = reconcile(b, W5)
    check("#1 guard: a WITHDRAWN deal over a pending route stays in sync and reconcile counts it unchanged",
          sv == 200 and v.get("inSync") is True and sr == 200 and rep.get("unchanged") == 1 and not rep.get("drift"),
          f"{sv} {v} / {sr} {rep}")

    print("\n== #4  Overlapping events: the newer DECIDED is re-derived, never dropped ==")
    stub.history[S1] = {"script": [{"delay": 3, "rows": [decided(981, "APPROVE")]},
                                   {"delay": 0, "rows": [pending(981)]},
                                   {"delay": 0, "rows": [decided(981, "APPROVE")]}]}
    out = {}

    def send_decided():
        out["decided"] = post_event(b, S1, {"event": "DECIDED", "decisionId": 981})

    t = threading.Thread(target=send_decided)
    t.start()
    time.sleep(0.8)
    out["routed"] = post_event(b, S1, {"event": "ROUTED", "decisionId": 981})
    t.join(30)
    rs, rb, _ = out.get("routed", (0, None, {}))
    ds, db_, _ = out.get("decided", (0, None, {}))
    check("#4 precondition: the ROUTED event applied first (200 MOVED -> PENDING_APPROVAL)",
          rs == 200 and (rb or {}).get("to") == "PENDING_APPROVAL", f"{rs} {rb}")
    check("#4: the overlapping DECIDED is re-derived and applies (200 MOVED -> APPROVED), not 409 STATUS_MOVED",
          ds == 200 and (db_ or {}).get("outcome") == "MOVED" and (db_ or {}).get("to") == "APPROVED", f"{ds} {db_}")
    sv, v = verdict(b, S1)
    check("#4: the deal ends APPROVED (LIFECYCLE, #981) and in sync",
          triple(app(b, S1)) == ("APPROVED", "LIFECYCLE", 981) and v.get("inSync") is True, f"{triple(app(b, S1))} {v}")

    print("\n== #5  The 'COMMITTEE' marker is a person only on a committee row ==")
    stub.history[C1] = [decided(31, "APPROVE", "COMMITTEE", decisionMode="SINGLE_SIGNATORY", committeeMode=False)]
    st, body, _ = post_event(b, C1, {"event": "DECIDED", "decisionId": 31})
    check("#5: decidedBy COMMITTEE on a SINGLE_SIGNATORY row: 409 DECIDER_NOT_HUMAN, status unchanged",
          st == 409 and "DECIDER_NOT_HUMAN" in msg(body) and app(b, C1).get("status") == "SPREADING",
          f"{st} {msg(body)} {triple(app(b, C1))}")
    stub.history[C2] = [decided(32, "APPROVE", "COMMITTEE", decisionMode=None, committeeMode=False)]
    st, body, _ = post_event(b, C2, {"event": "DECIDED", "decisionId": 32})
    sv, v = verdict(b, C2)
    check("#5: decidedBy COMMITTEE with no decisionMode and committeeMode false: 409 DECIDER_NOT_HUMAN; GET "
          "/lifecycle states the refusal as the derivation",
          st == 409 and "DECIDER_NOT_HUMAN" in msg(body) and v.get("derivation") == "DECIDER_NOT_HUMAN"
          and v.get("inSync") is False, f"{st} {msg(body)} {v}")
    stub.history[C3] = [decided(33, "APPROVE", "COMMITTEE", decisionMode="COMMITTEE", committeeMode=True)]
    st, body, _ = post_event(b, C3, {"event": "DECIDED", "decisionId": 33})
    check("#5 guard: the marker on a COMMITTEE row still derives APPROVED (200 MOVED)",
          st == 200 and (body or {}).get("to") == "APPROVED", f"{st} {body}")

    print("\n== #7  APPLICATION_LIFECYCLE_REFUSED records the caller's resolved kind ==")
    expect = {"rm.user": "HUMAN", "ai.holder": "AI_AGENT", "decl.ai": "AI_AGENT", "svc.declared": "SERVICE"}
    for who in expect:
        st, body, _ = post_event(b, K1, {"event": "ROUTED", "decisionId": 1}, actor=who)
        check(f"#7: {who} posting a lifecycle event is 403", st == 403, f"{st} {msg(body)}")
    ref_rows = events(audit(b, K1), "APPLICATION_LIFECYCLE_REFUSED")
    got = {(e.get("detail") or {}).get("caller"): (e.get("detail") or {}).get("callerKind") for e in ref_rows}
    check("#7: the REFUSED lines read callerKind HUMAN / AI_AGENT / AI_AGENT / SERVICE (never UNRESOLVED for a "
          "caller the directory resolves)", all(got.get(k) == v for k, v in expect.items()), got)

    print("\n== #27 The WITHDRAWN callback waits out the callee's bounded worst case ==")
    stub.history[T1] = []
    stub.withdrawn_delay[T1] = 7
    t0 = time.time()
    st, body, hdr = patch(b, T1, "WITHDRAWN", "rm.user")
    took = time.time() - t0
    lh = hdr.get("X-Helix-Lifecycle") or hdr.get("x-helix-lifecycle") or ""
    check("#27: the withdrawal commits (200 WITHDRAWN)", st == 200 and (body or {}).get("status") == "WITHDRAWN",
          f"{st} {body}")
    check("#27: a 7 s answer from decision-service is delivered: X-Helix-Lifecycle reads decision=CLOSED",
          "decision=CLOSED" in lh, f"{lh} (took {took:.1f}s)")
    sync = [e for e in events(audit(b, T1), "LIFECYCLE_SYNC_FAILED")
            if (e.get("detail") or {}).get("target") == "decision-service"]
    check("#27: ...and no LIFECYCLE_SYNC_FAILED for decision-service is stamped (the trails agree)", not sync, sync)


def section_ad(b, stub):
    R = refs_of(b, 9)
    A1, A2, A3, A4, A5, A6, A7, R1, H1 = R
    for r in (A1, A2, A5, A7):
        fixture(b, r, "SPREADING", None)
    fixture(b, A3, "WITHDRAWN", "ADMIN_PATCH")
    fixture(b, A4, "WITHDRAWN", None)
    fixture(b, A6, "SPREADING", "ORIGINATION")
    fixture(b, R1, "SPREADING", "ORIGINATION")
    fixture(b, H1, "INTAKE", "ORIGINATION")

    print("\n== #2  ADMIN never types a lifecycle-owned status over a recorded decision ==")
    stub.history[A1] = [pending(401)]
    st, body, _ = patch(b, A1, "APPROVED", "rm.user")
    check("#2: APPROVED over a recorded PENDING_APPROVAL #401: 409 STATUS_IS_DERIVED, status unchanged",
          st == 409 and "STATUS_IS_DERIVED" in msg(body) and app(b, A1).get("status") == "SPREADING",
          f"{st} {msg(body)} {triple(app(b, A1))}")
    stub.history[A2] = [decided(411, "DECLINE")]
    st, body, _ = patch(b, A2, "APPROVED", "system")
    check("#2: APPROVED as system over a person's DECIDED DECLINE #411: 409 STATUS_IS_DERIVED",
          st == 409 and "STATUS_IS_DERIVED" in msg(body) and app(b, A2).get("status") == "SPREADING",
          f"{st} {msg(body)} {triple(app(b, A2))}")
    for target in ("RETURNED", "PENDING_APPROVAL", "DECLINED"):
        st, body, _ = patch(b, A1, target, "system")
        check(f"#2: {target} over the recorded history is 409 STATUS_IS_DERIVED", st == 409
              and "STATUS_IS_DERIVED" in msg(body), f"{st} {msg(body)}")
    stub.history[A5] = {"fail": 500}
    st, body, _ = patch(b, A5, "PENDING_APPROVAL", "system")
    check("#2: a lifecycle-owned target with the history unreadable is 502 (fail closed), status unchanged",
          st == 502 and app(b, A5).get("status") == "SPREADING", f"{st} {msg(body)} {triple(app(b, A5))}")
    # The status-lock fixture that needs no decision-service (e2e_case_view L): DISBURSED is not lifecycle-owned,
    # so it is typed with the history unreadable, and the lock verdict stands on the STATUS alone.
    st, body, _ = patch(b, A5, "DISBURSED", "system")
    sl, lk, _ = call(b["base"], "GET", f"/api/applications/{urllib.parse.quote(A5)}/locks")
    lk = lk if isinstance(lk, dict) else {}
    reasons = [str(x) for x in lk.get("reasons") or []]
    check("#2 guard: with the history unreadable a non-owned past-PRICING status (DISBURSED) is still typed, and "
          "/locks answers 200 basis STATUS (both locked, decision record not read)",
          st == 200 and sl == 200 and lk.get("basis") == "STATUS" and lk.get("structureLocked") is True
          and lk.get("financialsLocked") is True and lk.get("decisionRecordRead") is False
          and any(r.startswith("FINANCIALS_LOCKED") for r in reasons)
          and any("structure is frozen" in r for r in reasons), f"{st} {msg(body)} / {sl} {lk}")
    st, body, _ = patch(b, A3, "PRICING", "system")
    st2, body2, _ = patch(b, A3, "APPROVED", "system")
    st3, body3, _ = patch(b, A4, "APPROVED", "rm.user")
    check("#2: a WITHDRAWN deal (basis ADMIN_PATCH, or NULL) is terminal: PRICING / APPROVED are 409 "
          "APPLICATION_WITHDRAWN and it stays WITHDRAWN",
          st == 409 and "APPLICATION_WITHDRAWN" in msg(body) and st2 == 409 and "APPLICATION_WITHDRAWN" in msg(body2)
          and st3 == 409 and "APPLICATION_WITHDRAWN" in msg(body3)
          and app(b, A3).get("status") == "WITHDRAWN" and app(b, A4).get("status") == "WITHDRAWN",
          f"{st} {msg(body)} / {st2} {msg(body2)} / {st3} {msg(body3)}")
    stub.history[A6] = []
    st, body, _ = patch(b, A6, "APPROVED", "system")
    check("#2 guard: an EMPTY history still takes the typed APPROVED (the §7.1(b) fixtures keep working), basis "
          "ADMIN_PATCH", st == 200 and triple(app(b, A6))[:2] == ("APPROVED", "ADMIN_PATCH"),
          f"{st} {msg(body)} {triple(app(b, A6))}")
    stub.history[A7] = [pending(402)]
    st, body, _ = patch(b, A7, "RATING", "system")
    check("#2 guard: a status the lifecycle does not own (RATING) is still typed over a history",
          st == 200 and app(b, A7).get("status") == "RATING", f"{st} {msg(body)}")

    print("\n== #6  Reconcile reports a typed RETURNED with no decision of record ==")
    stub.history[R1] = []
    st, body, _ = patch(b, R1, "RETURNED", "system")
    sv, v = verdict(b, R1)
    sr, rep = reconcile(b, R1)
    drift = [d for d in rep.get("drift") or [] if d.get("applicationRef") == R1]
    check("#6 precondition: RETURNED typed over an empty history reads inSync=false",
          st == 200 and v.get("inSync") is False, f"{st} {msg(body)} {v}")
    check("#6: reconcile reports it DRIFT_NO_DECISION (agreeing with GET /lifecycle), unchanged 0, moved none",
          sr == 200 and drift and drift[0].get("code") == "DRIFT_NO_DECISION" and rep.get("unchanged") == 0
          and not rep.get("moved") and app(b, R1).get("status") == "RETURNED", f"{sr} {rep}")

    print("\n== #3 baseline (healthy directory): kinds resolve ==")
    st, body, _ = patch(b, H1, "RATING", "ai.holder")
    st2, body2, _ = patch(b, H1, "CAPITAL", "svc.declared")
    chg = [e for e in events(audit(b, H1), "APPLICATION_STATUS_CHANGED") if (e.get("detail") or {}).get("to") == "CAPITAL"]
    check("#3 baseline: an AI_AGENT role holder is 403; a declared SERVICE is audited SYSTEM",
          st == 403 and st2 == 200 and chg and chg[-1].get("actorType") == "SYSTEM", f"{st} {msg(body)} / {st2} {chg}")


def section_dn(b):
    R = refs_of(b, 4)
    D1, D2, D3, D4 = R
    for r in R:
        fixture(b, r, "INTAKE", "ORIGINATION")
    print("\n== #3  ADMIN with the actor directory down from cold start: no kind is read as HUMAN ==")
    for ref, who in ((D1, "ai.holder"), (D2, "decl.ai"), (D3, "svc.declared")):
        st, body, _ = patch(b, ref, "RATING", who)
        chg = events(audit(b, ref), "APPLICATION_STATUS_CHANGED")
        check(f"#3: {who} with the directory unavailable: refused 403 (fail closed), nothing written, no HUMAN line",
              st == 403 and app(b, ref).get("status") == "INTAKE" and not chg,
              f"{st} {msg(body)} {triple(app(b, ref))} {chg}")
    st, body, _ = patch(b, D4, "RATING", "system")
    chg = events(audit(b, D4), "APPLICATION_STATUS_CHANGED")
    check("#3 guard: `system` (the name rule, no directory read) still types RATING, audited SYSTEM",
          st == 200 and chg and chg[-1].get("actorType") == "SYSTEM", f"{st} {msg(body)} {chg}")


def main():
    if not os.path.exists(JAR):
        print(f"  FAIL  need {JAR} (mvn -pl origination-service -am package -DskipTests)")
        print(f"== {SUITE}: 0 passed, 1 failed ==")
        sys.exit(1)
    print(f"== {SUITE}: jar {JAR}; seed {SEED_DB or '(empty data dirs)'} ==")
    cfg_up = start_config_stub(False)
    cfg_down = start_config_stub(True)
    stub_wo, stub_ad, stub_dn = DecisionStub(), DecisionStub(), DecisionStub()
    boots = [boot("wo", "WITHDRAW_ONLY", cfg_up, stub_wo.url()), boot("ad", "ADMIN", cfg_up, stub_ad.url()),
             boot("dn", "ADMIN", cfg_down, stub_dn.url())]
    try:
        ups = [wait_up(b) for b in boots]
        for b, up in zip(boots, ups):
            check(f"the private {b['name']} origination came up on an OS-assigned port", up, b["base"])
        if all(ups):
            section_wo(boots[0], stub_wo)
            section_ad(boots[1], stub_ad)
            section_dn(boots[2])
    finally:
        for p in PROCS:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in PROCS:
            try:
                p.wait(timeout=30)
            except Exception:
                p.kill()
        for s in SERVERS:
            s.shutdown()
        for d in DIRS:
            if os.environ.get("HELIX_KEEP_DIRS"):
                print(f"  kept {d}")
            else:
                shutil.rmtree(d, ignore_errors=True)
    print(f"\n== {SUITE}: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
