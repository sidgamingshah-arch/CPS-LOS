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
  #2  (partial, by scope) ADMIN: any move out of WITHDRAWN is 409 APPLICATION_WITHDRAWN, stamped
      APPLICATION_LIFECYCLE_REFUSED. The basis-only ADMIN gate is otherwise kept on purpose (plan §2.4 (2)): a
      lifecycle-owned status is still typed with decision-service unreadable (the §7.1(b) fixtures).
  #3  ADMIN: an unresolvable principal kind is never read as HUMAN (directory outage -> 403, nothing written).
  #4  Overlapping events: a DECIDED that loses the write race to a ROUTED is re-derived (bounded), not dropped.
  #5  The 'COMMITTEE' marker on a non-committee row is 409 DECIDER_NOT_HUMAN.
  #6  Reconcile reports a typed RETURNED with no decision of record as DRIFT_NO_DECISION.
  #7  APPLICATION_LIFECYCLE_REFUSED records the caller's directory-resolved kind.
  #27 The WITHDRAWN callback's read timeout outlasts the callee's bounded worst case (a 7 s answer is CLOSED).

Then (the first three stopped first: at most three private JVMs alive, each -Xmx384m -XX:+UseSerialGC), against
stub workflow / decision / counterparty services that script an HTTP code per post:

  #402 the WITHDRAWN emitters go through a transactional outbox (V106.6): (a) healthy delivery, rows DELIVERED,
       header tokens unchanged; (b) a 503 stays PENDING ('; outbox=2 pending'), sweep-now delivers it,
       LIFECYCLE_SYNC_DELIVERED, the re-delivery is the same post and a second sweep sends nothing; (c) a 409 is
       REFUSED and never retried; (d) 5xx past max-attempts is FAILED (LIFECYCLE_SYNC_FAILED once); (e) sweep-now
       is SERVICE-or-ops; (f) the CRASH case: immediate=false, SIGKILL, restart over the same dir, sweep delivers;
       (g) a burst of withdrawals: every row settles on attempt 1 exactly as the receiver answered.
       The stubs read the request body in full, CHUNKED included (read_body; a stub self-check runs first with no
       JVM): the JDK client streams small bodies chunked, and a stub that answered with the chunks unread made
       about one post in five fail 'Broken pipe' on origination's side, so single-attempt checks were lucky.
  #407 helix.origination.withdraw.owner-only — ON BY DEFAULT since the owner decision of 2026-12-02 (the flags boot
       sets nothing): only the owning RM withdraws; an RM_HEAD is refused too (no override role by default — a head
       REASSIGNS the counterparty instead); a counterparty outage 502, an unknown counterparty 404. Every other
       private boot sets it false explicitly, because its subject is not ownership and its counterparty stub does not
       answer owner reads. helix.origination.lifecycle.reconcile-roles (opt-in: a role-less caller 403; directory
       down 403) — each proved ON and OFF.

Minors (unit MINORS), each failing on the pre-fix jar:
  #502 the first-attempt guard at its DEFAULT covers the workflow evidence post's own bound (connect 3 s + read
       20 s) plus the decision callback's: on a boot with withdrawn-read-timeout-seconds=1 and a 1 s sweep, a
       workflow receiver that answers after 13 s (well inside its 20 s bound) gets exactly ONE evidence post for
       the withdrawal, and the fresh rows are held back 29 s (pre-fix: 10 s, so the sweep re-posted mid-flight).
  #503 sweep-now is recorded under the name that asked for it: LIFECYCLE_OUTBOX_SWEPT (subject LifecycleOutbox /
       sweep) — HUMAN for the credit.ops operator, SYSTEM with requestedBy for a declared SERVICE caller, nothing
       for a refused caller.
  #504 the post-commit delivery is FAIL-SOFT: with the private database locked (BEGIN EXCLUSIVE from this suite)
       while the workflow post is in flight, the outbox read / mark fails, yet the committed withdrawal answers 200
       WITHDRAWN with 'PENDING(outbox #<id>: ...)' tokens and '; outbox=2 pending' (pre-fix: a 500 for an act that
       happened); the rows stay PENDING and sweep-now delivers them.

Usage: python3 scripts/e2e_lifecycle_hardening_origination.py [path/to/origination-service.jar]
Env:   HELIX_ORIG_SEED_DB  an origination.db to COPY (read-only) for the fixture rows (optional).
       HELIX_ONLY_OUTBOX=1 run only the #402 / #407 sections (a narrowing aid).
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
REF_SEQ = [0]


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
    "rm.owner": {"roles": ["RM"]},
    "rm.head": {"roles": ["RM_HEAD"]},
}
JVM_FLAGS = ["-Xmx384m", "-XX:+UseSerialGC"]


def read_body(h):
    """The request body, honouring Transfer-Encoding: chunked. The JDK RestClient streams its small JSON bodies
    CHUNKED with no Content-Length; a stub that reads only Content-Length leaves the chunks unread, answers, and
    closes the HTTP/1.0 connection while the client is still writing — origination then sees 'Broken pipe' (a
    transport failure, so its outbox row stays PENDING) although the stub answered. Read every chunk first."""
    if "chunked" in (h.headers.get("Transfer-Encoding") or "").lower():
        out = b""
        while True:
            size = int(h.rfile.readline().split(b";")[0].strip() or b"0", 16)
            if size == 0:
                while h.rfile.readline() not in (b"\r\n", b"\n", b""):
                    pass   # the (empty) trailer section
                break
            out += h.rfile.read(size)
            h.rfile.readline()   # the CRLF after each chunk
        return out.decode()
    n = int(h.headers.get("Content-Length") or 0)
    return h.rfile.read(n).decode() if n else ""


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
                raw = read_body(self)
                parts = self.path.split("?")[0].strip("/").split("/")
                ref = urllib.parse.unquote(parts[2]) if len(parts) > 2 else ""
                with stub.lock:
                    stub.posts.append({"path": self.path, "actor": self.headers.get("X-Actor"), "body": raw})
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
               HELIX_ORIGINATION_STATUS_PATCH_MODE=mode, HELIX_SECURITY_MODE="none",
               # owner-only is ON by default; these boots are not about ownership and have no counterparty service
               HELIX_ORIGINATION_WITHDRAW_OWNER_ONLY="false")
    log = open(os.path.join(d, "boot.log"), "w")
    p = subprocess.Popen(["java", *JVM_FLAGS, "-jar", JAR], env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    return {"name": name, "base": f"http://127.0.0.1:{port}", "dir": d, "proc": p}


def boot2(name, config_url, decision_url, workflow_url, counterparty_url, props, data_dir=None):
    """A WITHDRAW_ONLY boot with -D properties; `data_dir` re-uses an earlier boot's private dir (a restart)."""
    d = data_dir
    if d is None:
        d = tempfile.mkdtemp(prefix=f"lc-harden-{name}-")
        DIRS.append(d)
        copy_db(d)
    port = free_port()
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=d, CONFIG_SERVICE_URL=config_url,
               DECISION_SERVICE_URL=decision_url, COUNTERPARTY_SERVICE_URL=counterparty_url,
               LIMIT_SERVICE_URL=released(), WORKFLOW_SERVICE_URL=workflow_url, FINEXTRACT_SERVICE_URL=released(),
               HELIX_ORIGINATION_STATUS_PATCH_MODE="WITHDRAW_ONLY", HELIX_SECURITY_MODE="none")
    log = open(os.path.join(d, f"boot-{name}-{port}.log"), "w")
    args = ["java", *JVM_FLAGS] + [f"-D{k}={v}" for k, v in props.items()] + ["-jar", JAR]
    p = subprocess.Popen(args, env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    return {"name": name, "base": f"http://127.0.0.1:{port}", "dir": d, "proc": p}


def stop(b, hard=False):
    p = b["proc"]
    if p.poll() is None:
        p.send_signal(signal.SIGKILL if hard else signal.SIGTERM)
    try:
        p.wait(timeout=30)
    except Exception:
        p.kill()
        p.wait(timeout=10)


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
    REF_SEQ[0] += 1   # two calls inside one second on one boot must not collide on the unique reference
    tag = f"LCH-{b['name'].upper()}-{int(time.time()) % 100000}-{REF_SEQ[0]}"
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
    _, _, A3, A4, A5, A6, A7, R1, H1 = R
    for r in (A5, A7):
        fixture(b, r, "SPREADING", None)
    fixture(b, A3, "WITHDRAWN", "ADMIN_PATCH")
    fixture(b, A4, "WITHDRAWN", None)
    fixture(b, A6, "SPREADING", "ORIGINATION")
    fixture(b, R1, "SPREADING", "ORIGINATION")
    fixture(b, H1, "INTAKE", "ORIGINATION")

    print("\n== #2  ADMIN: a WITHDRAWN deal is terminal (the basis-only gate is otherwise unchanged) ==")
    st, body, _ = patch(b, A3, "PRICING", "system")
    st2, body2, _ = patch(b, A3, "APPROVED", "system")
    st3, body3, _ = patch(b, A4, "APPROVED", "rm.user")
    check("#2: a WITHDRAWN deal (basis ADMIN_PATCH, or NULL) is terminal: PRICING / APPROVED are 409 "
          "APPLICATION_WITHDRAWN and it stays WITHDRAWN",
          st == 409 and "APPLICATION_WITHDRAWN" in msg(body) and st2 == 409 and "APPLICATION_WITHDRAWN" in msg(body2)
          and st3 == 409 and "APPLICATION_WITHDRAWN" in msg(body3)
          and app(b, A3).get("status") == "WITHDRAWN" and app(b, A4).get("status") == "WITHDRAWN",
          f"{st} {msg(body)} / {st2} {msg(body2)} / {st3} {msg(body3)}")
    refl = events(audit(b, A3), "APPLICATION_LIFECYCLE_REFUSED") + events(audit(b, A4), "APPLICATION_LIFECYCLE_REFUSED")
    det = [(e.get("detail") or {}) for e in refl]
    check("#2: each refused move out of WITHDRAWN is stamped APPLICATION_LIFECYCLE_REFUSED (SYSTEM, refusal "
          "APPLICATION_WITHDRAWN, the caller and its kind, the requested status), and no status change is audited",
          len(refl) == 3 and all(e.get("actorType") == "SYSTEM" for e in refl)
          and all(d.get("refusal") == "APPLICATION_WITHDRAWN" for d in det)
          and sorted(d.get("requested") for d in det) == ["APPROVED", "APPROVED", "PRICING"]
          and {(d.get("caller"), d.get("callerKind")) for d in det} == {("system", "SERVICE"), ("rm.user", "HUMAN")}
          and not events(audit(b, A3), "APPLICATION_STATUS_CHANGED")
          and not events(audit(b, A4), "APPLICATION_STATUS_CHANGED"), refl)
    # The basis-only ADMIN gate is kept ON PURPOSE (LIFECYCLE-PLAN §2.4 (2), §7.1(b)): the fixture types a
    # lifecycle-owned status even while decision-service is unreadable (e2e_case_view L), and never re-reads it.
    stub.history[A5] = {"fail": 500}
    calls0 = stub.calls.get(A5, 0)
    st, body, _ = patch(b, A5, "PENDING_APPROVAL", "rm.user")
    read_by_patch = stub.calls.get(A5, 0) - calls0   # taken before /locks, which reads the history itself
    sl, lk, _ = call(b["base"], "GET", f"/api/applications/{urllib.parse.quote(A5)}/locks")
    lk = lk if isinstance(lk, dict) else {}
    reasons = [str(x) for x in lk.get("reasons") or []]
    check("#2 guard: with decision-service unreadable the ADMIN fixture still types PENDING_APPROVAL (200, basis "
          "ADMIN_PATCH, no history read), and /locks answers 200 basis STATUS (the e2e_case_view L shape)",
          st == 200 and triple(app(b, A5))[:2] == ("PENDING_APPROVAL", "ADMIN_PATCH")
          and read_by_patch == 0 and sl == 200 and lk.get("basis") == "STATUS"
          and lk.get("structureLocked") is True and lk.get("financialsLocked") is True
          and lk.get("decisionRecordRead") is False and len(reasons) == 2, f"{st} {msg(body)} / {sl} {lk}")
    stub.history[A6] = []
    st, body, _ = patch(b, A6, "APPROVED", "system")
    check("#2 guard: an empty history takes the typed APPROVED (the §7.1(b) fixtures keep working), basis "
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


# ------------------------------------------------------------------------------------------------ #402 / #407
class PostStub:
    """One stub for decision-service (GET history -> [], POST /lifecycle/withdrawn), workflow-service (POST
    /api/workflow/instances/{ref}/evidence) and counterparty-service (GET /api/counterparties/{id} -> rmId).
    codes[ref]: a list of HTTP codes consumed one per POST (the last is sticky; default 200). delays[ref]: seconds
    to hold each POST before answering, consumed one per POST (then 0). owners[id]: the counterparty's rmId, or an
    int code to answer instead. Every POST is recorded (path, actor, body, the time it arrived)."""

    def __init__(self, ok_body):
        self.codes = {}
        self.delays = {}
        self.owners = {}
        self.posts = []
        self.cp_reads = []
        self.ok_body = ok_body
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
                    return self._send(200, [])
                if len(parts) == 3 and parts[:2] == ["api", "counterparties"]:
                    with stub.lock:
                        stub.cp_reads.append(parts[2])
                    o = stub.owners.get(parts[2])
                    if o is None:
                        return self._send(404, {"message": f"Counterparty not found: {parts[2]}"})
                    if isinstance(o, int):
                        return self._send(o, {"message": "counterparty-service stub: unavailable"})
                    return self._send(200, {"id": int(parts[2]), "rmId": o})
                return self._send(404, {"message": "not found"})

            def do_POST(self):
                raw = read_body(self)
                parts = self.path.split("?")[0].strip("/").split("/")
                ref = urllib.parse.unquote(parts[3] if parts[:3] == ["api", "workflow", "instances"] else
                                           (parts[2] if len(parts) > 2 else ""))
                with stub.lock:
                    seq = stub.codes.get(ref, [200])
                    k = sum(1 for p in stub.posts if p["ref"] == ref)
                    code = seq[min(k, len(seq) - 1)]
                    dl = stub.delays.get(ref, [])
                    delay = dl[k] if k < len(dl) else 0
                    stub.posts.append({"ref": ref, "path": self.path, "actor": self.headers.get("X-Actor"),
                                       "body": raw, "code": code, "at": time.time()})
                if delay:
                    time.sleep(delay)
                if code == 200:
                    return self._send(200, stub.ok_body)
                return self._send(code, {"message": f"stub answered {code}"})

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", free_port()), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        SERVERS.append(self.srv)

    def url(self):
        return f"http://127.0.0.1:{self.srv.server_address[1]}"

    def for_ref(self, ref):
        with self.lock:
            return [p for p in self.posts if p["ref"] == ref]


def section_stub_selfcheck():
    """No JVM: the stubs read a CHUNKED body (the JDK client's shape) as well as a Content-Length one, and the
    client gets the answer — the precondition for every single-attempt check in the #402 sections."""
    import http.client
    print("\n== stub self-check: a chunked request body is read in full before the answer ==")
    s = PostStub({"outcome": "CLOSED"})
    port = s.srv.server_address[1]
    sent = json.dumps({"act": "APPLICATION_WITHDRAWN", "evidenceRef": "application:STUB-SELF"})
    answers = []
    for chunked in (True, False):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        hdrs = {"Content-Type": "application/json", "X-Actor": "system.origination-service"}
        if chunked:
            hdrs["Transfer-Encoding"] = "chunked"
            c.request("POST", "/api/workflow/instances/STUB-SELF/evidence",
                      body=iter([sent[:7].encode(), sent[7:].encode()]), headers=hdrs, encode_chunked=True)
        else:
            c.request("POST", "/api/workflow/instances/STUB-SELF/evidence", body=sent.encode(), headers=hdrs)
        r = c.getresponse()
        answers.append((r.status, r.read().decode()))
        c.close()
    got = [p["body"] for p in s.for_ref("STUB-SELF")]
    check("stub self-check: a CHUNKED post (two chunks, no Content-Length) is recorded byte-for-byte and answered "
          "200", len(got) == 2 and got[0] == sent and answers[0][0] == 200, f"{got} {answers}")
    check("stub self-check: a Content-Length post is recorded byte-for-byte and answered 200",
          len(got) == 2 and got[1] == sent and answers[1][0] == 200, f"{got} {answers}")
    s.srv.shutdown()
    s.srv.server_close()
    SERVERS.remove(s.srv)


def parsed(body):
    try:
        return json.loads(body) if body else None
    except ValueError:
        return None


def outbox(b, ref):
    st, rows, _ = call(b["base"], "GET", f"/api/applications/lifecycle/outbox?ref={urllib.parse.quote(ref)}")
    return st, (rows if isinstance(rows, list) else [])


def sweep(b, actor="credit.ops"):
    st, body, _ = call(b["base"], "POST", "/api/applications/lifecycle/outbox/sweep", {}, actor=actor)
    return st, (body if isinstance(body, dict) else {"raw": body})


def by_target(rows):
    return {r.get("target"): r for r in rows}


def swept(b):
    """LIFECYCLE_OUTBOX_SWEPT lines on this boot's trail, OLDEST first (#503)."""
    st, rows, _ = call(b["base"], "GET", "/api/audit/subject?type=LifecycleOutbox&id=sweep")
    rows = rows if st == 200 and isinstance(rows, list) else []
    return sorted([e for e in rows if e.get("eventType") == "LIFECYCLE_OUTBOX_SWEPT"], key=lambda e: e.get("id") or 0)


def instant_ms(v):
    """An Instant as the API renders it (ISO-8601 text, or epoch seconds / millis) -> epoch millis."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) * (1000.0 if v < 1e11 else 1.0)
    from datetime import datetime
    t = str(v).replace("Z", "+00:00")
    if "." in t:   # trim the fraction to microseconds (Python's limit)
        head, tail = t.split(".", 1)
        frac = "".join(ch for ch in tail if ch.isdigit())
        zone = tail[len(frac):]
        t = f"{head}.{(frac + '000000')[:6]}{zone}"
    return datetime.fromisoformat(t).timestamp() * 1000.0


def patch_in_thread(b, ref, actor="rm.user", timeout=90):
    """PATCH WITHDRAWN on a thread; returns (thread, out) where out fills with status/body/headers/elapsed."""
    out = {}

    def run():
        t0 = time.time()
        st, body, h = call(b["base"], "PATCH", f"/api/applications/{urllib.parse.quote(ref)}/status",
                           {"status": "WITHDRAWN"}, actor=actor, timeout=timeout)
        out.update(status=st, body=body, headers=h, elapsed=time.time() - t0)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, out


def wait_posts(stub, ref, n, secs):
    t0 = time.time()
    while time.time() - t0 < secs:
        if len(stub.for_ref(ref)) >= n:
            return True
        time.sleep(0.1)
    return False


WF_SLOW_S = 13   # past the pre-fix guard (10 s here), well inside WorkflowClient's default 20 s evidence read bound
GUARD_PROPS = {"helix.origination.lifecycle.withdrawn-read-timeout-seconds": "1",
               "helix.origination.lifecycle-outbox.sweep-interval-ms": "1000",   # NO first-attempt-guard-ms
               "helix.origination.withdraw.owner-only": "false"}   # not this boot's subject (#407 is ON by default)
GUARD_DEFAULT_MS = (3000 + 20000) + (3000 + 1 * 1000) + 2000   # workflow bound + decision bound + 2 s
GUARD_PREFIX_MS = 2 * (1 + 3) * 1000 + 2000                       # the pre-fix formula: decision bound only, twice


def section_guard(b, dec, wf):
    """#502: the DEFAULT first-attempt guard covers the workflow evidence post's own bound."""
    print("\n== #502 the default first-attempt guard covers the workflow post's own bound (no mid-flight re-post) ==")
    (G1,) = refs_of(b, 1)
    fixture(b, G1, "SPREADING", "ORIGINATION")
    wf.delays[G1] = [WF_SLOW_S]
    th, out = patch_in_thread(b, G1)
    arrived = wait_posts(wf, G1, 1, 15)
    time.sleep(1.0)
    so, rows = outbox(b, G1)   # read while the first attempt is still in flight (no transaction is held)
    held = [instant_ms(r.get("nextAttemptAt")) - instant_ms(r.get("createdAt")) for r in rows
            if r.get("nextAttemptAt") is not None and r.get("createdAt") is not None]
    check(f"#502: mid-flight, both fresh rows are PENDING (attempt 0) and held back for the first attempt's whole "
          f"bounded worst case ({GUARD_DEFAULT_MS} ms = workflow 3 s + 20 s, decision 3 s + 1 s, + 2 s; pre-fix "
          f"{GUARD_PREFIX_MS} ms)", arrived and so == 200 and len(rows) == 2
          and all(r.get("status") == "PENDING" and r.get("attempts") == 0 for r in rows)
          and len(held) == 2 and all(abs(h - GUARD_DEFAULT_MS) < 1000 for h in held), f"{so} {held} {rows}")
    th.join(timeout=90)
    lh = hdr_of(out.get("headers") or {})
    print(f"  NOTE  #502 rows held back {held} ms; PATCH answered {out.get('status')} after "
          f"{round(out.get('elapsed') or 0, 1)} s; X-Helix-Lifecycle: {lh or '(none)'}")
    check(f"#502: the withdrawal answers 200 once the slow receiver has answered (~{WF_SLOW_S} s), its header "
          "carrying the FIRST attempt's own tokens (workflow=EVIDENCED, decision=CLOSED)",
          out.get("status") == 200 and (out.get("elapsed") or 0) >= WF_SLOW_S - 1 and "workflow=EVIDENCED" in lh
          and "decision=CLOSED" in lh and "outbox=" not in lh, f"{out.get('status')} {out.get('elapsed')} {lh}")
    time.sleep(2.5)   # the 1 s sweep has run several times since
    wp, dp = wf.for_ref(G1), dec.for_ref(G1)
    so, rows = outbox(b, G1)
    check("#502: exactly ONE workflow evidence post and ONE decision post for the one withdrawal — the 1 s sweep "
          "never re-posted a row whose first attempt was still in flight (pre-fix: a second evidence post at ~10 s)",
          len(wp) == 1 and len(dp) == 1, f"workflow posts at +{[round(p['at'] - wp[0]['at'], 1) for p in wp]} s; "
          f"decision posts {len(dp)}")
    check("#502: both rows DELIVERED on attempt 1, and no late-delivery stamp (nothing was delivered by the sweep)",
          len(rows) == 2 and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows)
          and not events(audit(b, G1), "LIFECYCLE_SYNC_DELIVERED"), rows)


def section_dbfail(b, dec, wf):
    """#504: a DB failure in the post-commit outbox read / mark never turns the committed act into a 500."""
    print("\n== #504 the post-commit delivery is fail-soft: the outbox read / mark fails, the PATCH is still 200 ==")
    (D1,) = refs_of(b, 1)
    fixture(b, D1, "SPREADING", "ORIGINATION")
    wf.delays[D1] = [4]
    th, out = patch_in_thread(b, D1)
    arrived = wait_posts(wf, D1, 1, 15)   # the withdrawal has COMMITTED: its first post is in flight
    lock = sqlite3.connect(os.path.join(b["dir"], "origination.db"), timeout=15, isolation_level=None)
    locked = False
    try:
        if arrived:
            lock.execute("BEGIN EXCLUSIVE")   # the service's one connection now cannot read or mark the outbox
            locked = True
            th.join(timeout=60)
    finally:
        if locked:
            lock.execute("ROLLBACK")
        lock.close()
    th.join(timeout=30)
    lh = hdr_of(out.get("headers") or {})
    print(f"  NOTE  #504 PATCH answered {out.get('status')} after {round(out.get('elapsed') or 0, 1)} s; "
          f"X-Helix-Lifecycle: {lh or '(none)'}")
    check("#504 precondition: the workflow post arrived (the withdrawal committed) and the suite held the database "
          "lock while the outbox mark ran", arrived and locked, f"{arrived} {locked}")
    check("#504: the committed withdrawal answers 200 WITHDRAWN (pre-fix: 500 for an act that happened)",
          out.get("status") == 200 and (out.get("body") or {}).get("status") == "WITHDRAWN",
          f"{out.get('status')} {msg(out.get('body'))}")
    check("#504: the header states it: workflow=PENDING(outbox #<id>: ...) and decision=PENDING(outbox #<id>: ...), "
          "'; outbox=2 pending'",
          "workflow=PENDING(outbox #" in lh and "decision=PENDING(outbox #" in lh and lh.endswith("; outbox=2 pending"),
          lh)
    so, rows = outbox(b, D1)
    check("#504: the status of record is WITHDRAWN and both rows are still PENDING (attempt 0) for the sweep",
          app(b, D1).get("status") == "WITHDRAWN" and so == 200 and len(rows) == 2
          and all(r.get("status") == "PENDING" and r.get("attempts") == 0 for r in rows), f"{so} {rows}")
    time.sleep(0.5)
    ss, sw = sweep(b)
    so, rows = outbox(b, D1)
    wp = wf.for_ref(D1)
    check("#504: sweep-now delivers both (DELIVERED, attempt 1); the workflow re-delivery is the SAME post (the "
          "receivers are idempotent), and the status moved exactly once",
          ss == 200 and len(rows) == 2 and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows)
          and len(wp) == 2 and wp[0]["body"] == wp[1]["body"] and dec.for_ref(D1)
          and len(events(audit(b, D1), "APPLICATION_STATUS_CHANGED")) == 1, f"{ss} {sw} {rows} {len(wp)}")


def hdr_of(h):
    return h.get("X-Helix-Lifecycle") or h.get("x-helix-lifecycle") or ""


OUTBOX_PROPS = {"helix.origination.lifecycle-outbox.backoff-base-ms": "300",
                "helix.origination.lifecycle-outbox.first-attempt-guard-ms": "300",
                "helix.origination.lifecycle-outbox.max-attempts": "3",
                "helix.origination.lifecycle-outbox.sweep-interval-ms": "3600000",
                # owner-only is ON by default; the outbox sections withdraw as rm.user against stubs that are not
                # counterparty-service, so this boot opts out explicitly (the flags boot proves the default)
                "helix.origination.withdraw.owner-only": "false"}


def section_outbox(b, dec, wf):
    R = refs_of(b, 5)
    H1, T1, P1, M1, G1 = R
    for r in R:
        fixture(b, r, "SPREADING", "ORIGINATION")

    print("\n== #402 (a) the WITHDRAWN posts go through the outbox: a healthy delivery ==")
    st, body, h = patch(b, H1, "WITHDRAWN", "rm.user")
    lh = hdr_of(h)
    so, rows = outbox(b, H1)
    t = by_target(rows)
    check("#402a: the withdrawal commits (200 WITHDRAWN) and the header keeps its tokens (workflow=EVIDENCED..., "
          "decision=CLOSED) with no outbox segment when nothing is left pending",
          st == 200 and (body or {}).get("status") == "WITHDRAWN" and "workflow=EVIDENCED" in lh
          and "decision=CLOSED" in lh and "outbox=" not in lh, f"{st} {msg(body)} {lh}")
    check("#402a: GET /lifecycle/outbox?ref= lists one WORKFLOW_EVIDENCE and one DECISION_WITHDRAWN row, both "
          "DELIVERED after one attempt (act APPLICATION_WITHDRAWN, evidenceRef application:<ref>)",
          so == 200 and len(rows) == 2 and set(t) == {"WORKFLOW_EVIDENCE", "DECISION_WITHDRAWN"}
          and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows)
          and all(r.get("act") == "APPLICATION_WITHDRAWN" for r in rows)
          and t["WORKFLOW_EVIDENCE"].get("evidenceRef") == f"application:{H1}", f"{so} {rows}")
    wp, dp = wf.for_ref(H1), dec.for_ref(H1)
    check("#402a: the stubs received the posted BODIES (read in full, chunked): workflow's is {act "
          "APPLICATION_WITHDRAWN, evidenceRef application:<ref>}, decision-service's is {} — each once, as "
          "system.origination-service",
          len(wp) == 1 and parsed(wp[0]["body"]) == {"act": "APPLICATION_WITHDRAWN", "evidenceRef": f"application:{H1}"}
          and len(dp) == 1 and parsed(dp[0]["body"]) == {}
          and all(p["actor"] == "system.origination-service" for p in wp + dp), f"{wp} {dp}")

    print("\n== #402 (b) a transient failure is retried by the sweep; a late success is stamped ==")
    wf.codes[T1] = [503, 200]
    dec.codes[T1] = [503, 200]
    st, body, h = patch(b, T1, "WITHDRAWN", "rm.user")
    lh = hdr_of(h)
    so, rows = outbox(b, T1)
    check("#402b: the act still commits (200 WITHDRAWN); the header reads the failures and '; outbox=2 pending'",
          st == 200 and app(b, T1).get("status") == "WITHDRAWN" and "workflow=FAILED" in lh
          and "decision=REFUSED(503" in lh and lh.endswith("; outbox=2 pending"), f"{st} {lh}")
    check("#402b: both rows are PENDING after attempt 1, with the receiver's own message as lastError",
          len(rows) == 2 and all(r.get("status") == "PENDING" and r.get("attempts") == 1 for r in rows)
          and all("503" in str(r.get("lastError")) or "stub answered" in str(r.get("lastError")) for r in rows),
          rows)
    sf = events(audit(b, T1), "LIFECYCLE_SYNC_FAILED")
    check("#402b: the first failure is loud as before: one LIFECYCLE_SYNC_FAILED per target (SYSTEM, outboxStatus "
          "PENDING)", len(sf) == 2 and all(e.get("actorType") == "SYSTEM" for e in sf)
          and {(e.get("detail") or {}).get("target") for e in sf} == {"workflow-service", "decision-service"}
          and all((e.get("detail") or {}).get("outboxStatus") == "PENDING" for e in sf), sf)
    time.sleep(0.8)   # past the 300 ms backoff step
    sw0 = len(swept(b))
    ss, sw = sweep(b)
    so, rows = outbox(b, T1)
    check("#402b: sweep-now (credit.ops) re-posts both and they are DELIVERED on attempt 2",
          ss == 200 and len(rows) == 2 and all(r.get("status") == "DELIVERED" and r.get("attempts") == 2 for r in rows),
          f"{ss} {sw} {rows}")
    mine = swept(b)[sw0:]
    d503 = (mine[0].get("detail") or {}) if mine else {}
    check("#503: the sweep-now is recorded under the name that asked for it — one LIFECYCLE_OUTBOX_SWEPT line, actor "
          "credit.ops, actorType HUMAN, requestedBy credit.ops (HUMAN), attempted 2 / DELIVERED 2 (pre-fix: no line "
          "names credit.ops)",
          len(mine) == 1 and mine[0].get("actor") == "credit.ops" and mine[0].get("actorType") == "HUMAN"
          and d503.get("requestedBy") == "credit.ops" and d503.get("requestedByKind") == "HUMAN"
          and d503.get("attempted") == 2 and d503.get("DELIVERED") == 2, mine)
    ld = events(audit(b, T1), "LIFECYCLE_SYNC_DELIVERED")
    check("#402b: LIFECYCLE_SYNC_DELIVERED is stamped once per target (SYSTEM, attempts 2)",
          len(ld) == 2 and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("attempts") == 2
                               for e in ld), ld)
    wp, dp = wf.for_ref(T1), dec.for_ref(T1)
    check("#402b: the re-delivery is the SAME post (same act / evidenceRef body, as system.origination-service), "
          "so the receivers' idempotency applies",
          len(wp) == 2 and parsed(wp[0]["body"]) == {"act": "APPLICATION_WITHDRAWN", "evidenceRef": f"application:{T1}"}
          and wp[0]["body"] == wp[1]["body"] and len(dp) == 2 and parsed(dp[0]["body"]) == {}
          and dp[0]["body"] == dp[1]["body"]
          and all(p["actor"] == "system.origination-service" for p in wp + dp), f"{wp} {dp}")
    ss2, sw2 = sweep(b)
    chg = events(audit(b, T1), "APPLICATION_STATUS_CHANGED")
    check("#402b: a second sweep re-sends nothing (attempted 0, no new post) and the status moved exactly once",
          ss2 == 200 and sw2.get("attempted") == 0 and len(wf.for_ref(T1)) == 2 and len(dec.for_ref(T1)) == 2
          and len(chg) == 1 and app(b, T1).get("status") == "WITHDRAWN", f"{sw2} {chg}")

    print("\n== #402 (c) a 4xx is PERMANENT: REFUSED, never retried ==")
    dec.codes[P1] = [409]
    st, body, h = patch(b, P1, "WITHDRAWN", "rm.user")
    so, rows = outbox(b, P1)
    t = by_target(rows)
    check("#402c: decision-service's 409 leaves its row REFUSED (attempts 1, lastHttpStatus 409); the header says "
          "REFUSED(409",
          st == 200 and t.get("DECISION_WITHDRAWN", {}).get("status") == "REFUSED"
          and t.get("DECISION_WITHDRAWN", {}).get("attempts") == 1
          and t.get("DECISION_WITHDRAWN", {}).get("lastHttpStatus") == 409 and "decision=REFUSED(409" in hdr_of(h),
          f"{st} {rows} {hdr_of(h)}")
    check("#402c: the workflow row beside it is DELIVERED on attempt 1, so nothing is pending and the header carries "
          "no outbox segment (a REFUSED row is never counted as pending)",
          t.get("WORKFLOW_EVIDENCE", {}).get("status") == "DELIVERED"
          and t.get("WORKFLOW_EVIDENCE", {}).get("attempts") == 1 and "workflow=EVIDENCED" in hdr_of(h)
          and "outbox=" not in hdr_of(h), f"{rows} {hdr_of(h)}")
    time.sleep(0.5)
    sweep(b)
    so, rows = outbox(b, P1)
    check("#402c: the sweep does not retry a REFUSED row (one post only, still REFUSED attempts 1)",
          len(dec.for_ref(P1)) == 1 and by_target(rows).get("DECISION_WITHDRAWN", {}).get("status") == "REFUSED"
          and by_target(rows).get("DECISION_WITHDRAWN", {}).get("attempts") == 1, f"{dec.for_ref(P1)} {rows}")

    print("\n== #402 (d) 5xx past the maximum attempts is FAILED (and still visible) ==")
    dec.codes[M1] = [503]
    st, body, h = patch(b, M1, "WITHDRAWN", "rm.user")
    for _ in range(4):
        time.sleep(1.4)   # backoff 300 / 600 ms
        sweep(b)
    so, rows = outbox(b, M1)
    d = by_target(rows).get("DECISION_WITHDRAWN", {})
    fl = [e for e in events(audit(b, M1), "LIFECYCLE_SYNC_FAILED")
          if (e.get("detail") or {}).get("outboxStatus") == "FAILED"]
    check("#402d: after max-attempts (3) the row is FAILED, no further post, and LIFECYCLE_SYNC_FAILED (outboxStatus "
          "FAILED) is stamped once", d.get("status") == "FAILED" and d.get("attempts") == 3
          and len(dec.for_ref(M1)) == 3 and len(fl) == 1, f"{d} {len(dec.for_ref(M1))} {fl}")
    so, frows = call(b["base"], "GET", "/api/applications/lifecycle/outbox?status=FAILED")[:2]
    check("#402d: GET /lifecycle/outbox?status=FAILED lists it", so == 200 and any(
        r.get("applicationRef") == M1 for r in (frows or [])), f"{so} {frows}")

    print("\n== #402 (e) sweep-now is SERVICE-or-ops; #407 flags OFF (defaults = today) ==")
    sw0 = len(swept(b))
    s1, b1 = sweep(b, "rm.user")
    s2, b2 = sweep(b, "svc.declared")
    s3, b3 = sweep(b, "ai.holder")
    s4, b4, _ = call(b["base"], "POST", "/api/applications/lifecycle/outbox/sweep", {})
    check("#402e: sweep-now refuses an RM (403), an AI_AGENT (403) and a missing X-Actor (400); a declared SERVICE "
          "runs it (200)", s1 == 403 and s3 == 403 and s4 == 400 and s2 == 200, f"{s1} {s3} {s4} {s2}")
    mine = swept(b)[sw0:]
    check("#503: the declared SERVICE's sweep-now is ONE LIFECYCLE_OUTBOX_SWEPT line stamped SYSTEM (actor engine, "
          "never HUMAN) naming requestedBy svc.declared (SERVICE); the refused callers stamp nothing",
          len(mine) == 1 and mine[0].get("actorType") == "SYSTEM" and mine[0].get("actor") == "engine"
          and (mine[0].get("detail") or {}).get("requestedBy") == "svc.declared"
          and (mine[0].get("detail") or {}).get("requestedByKind") == "SERVICE", mine)
    # owner-only OFF (explicitly false on this boot): a non-owner RM withdraws, and counterparty is never read
    dec_reads = len(dec.cp_reads)
    dec.owners["1"] = "rm.owner"
    st, body, h = patch(b, G1, "WITHDRAWN", "rm.user")
    check("#407a OFF: with helix.origination.withdraw.owner-only=false (an explicit opt-out; the default is ON), a "
          "non-owner RM withdraws (200), and no counterparty read is made", st == 200
          and len(dec.cp_reads) == dec_reads, f"{st} {msg(body)}")
    sr, rep, _ = call(b["base"], "POST", f"/api/applications/lifecycle/reconcile?ref={urllib.parse.quote(G1)}",
                      actor="rm.user")
    check("#407b OFF: with helix.origination.lifecycle.reconcile-roles unset, any named X-Actor reconciles (200)",
          sr == 200, f"{sr} {msg(rep)}")


def section_burst(b, dec, wf, n=15):
    """Many withdrawals in a row: every row settles on its FIRST attempt as the stub answered it. With a stub that
    leaves the chunked body unread, about one post in five failed 'Broken pipe' and stayed PENDING — so this is
    the check that the single-attempt assertions above are deterministic, not lucky."""
    print(f"\n== #402 (g) {n} withdrawals in a row: every row settles on attempt 1 as the receiver answered ==")
    R = refs_of(b, n)
    for r in R:
        fixture(b, r, "SPREADING", "ORIGINATION")
        dec.codes[r] = [409]
    statuses = [patch(b, r, "WITHDRAWN", "rm.user")[0] for r in R]
    rows = []
    for r in R:
        rows += outbox(b, r)[1]
    bad = [(r.get("applicationRef"), r.get("target"), r.get("status"), r.get("attempts"), r.get("lastHttpStatus"),
            r.get("lastError")) for r in rows
           if not ((r.get("target") == "WORKFLOW_EVIDENCE" and r.get("status") == "DELIVERED")
                   or (r.get("target") == "DECISION_WITHDRAWN" and r.get("status") == "REFUSED"
                       and r.get("lastHttpStatus") == 409)) or r.get("attempts") != 1]
    check(f"#402g: all {n} withdrawals commit (200) and all {2 * n} rows settle on attempt 1 (workflow DELIVERED, "
          "decision REFUSED 409) — no transport failure ('Broken pipe') against a receiver that answered",
          statuses == [200] * n and len(rows) == 2 * n and not bad, f"{statuses} {bad}")
    multi = [r for r in R if len(wf.for_ref(r)) != 1 or len(dec.for_ref(r)) != 1]
    check(f"#402g: each receiver got exactly one post per withdrawal ({n} + {n}), each carrying its body",
          not multi and all(parsed(wf.for_ref(r)[0]["body"]) == {"act": "APPLICATION_WITHDRAWN",
                                                                  "evidenceRef": f"application:{r}"} for r in R),
          f"{multi}")


def section_crash(cfg_up, dec, wf):
    print("\n== #402 (f) CRASH between commit and post: immediate=false, SIGKILL, restart, sweep delivers ==")
    props = dict(OUTBOX_PROPS)
    props["helix.origination.lifecycle-outbox.immediate"] = "false"
    b = boot2("crash", cfg_up, dec.url(), wf.url(), released(), props)
    if not wait_up(b):
        check("the private crash origination came up", False, b["base"])
        return
    (C1,) = refs_of(b, 1)
    fixture(b, C1, "SPREADING", "ORIGINATION")
    st, body, h = patch(b, C1, "WITHDRAWN", "rm.user")
    so, rows = outbox(b, C1)
    check("#402f: with immediate=false the withdrawal commits (200 WITHDRAWN), the header reads QUEUED with "
          "'; outbox=2 pending', and nothing has been posted", st == 200 and "QUEUED" in hdr_of(h)
          and hdr_of(h).endswith("; outbox=2 pending") and not wf.for_ref(C1) and not dec.for_ref(C1)
          and len(rows) == 2 and all(r.get("status") == "PENDING" and r.get("attempts") == 0 for r in rows),
          f"{st} {hdr_of(h)} {rows}")
    stop(b, hard=True)
    check("#402f: the JVM is KILLED (SIGKILL) before any post", b["proc"].returncode is not None
          and not wf.for_ref(C1) and not dec.for_ref(C1), b["proc"].returncode)
    b2 = boot2("crash2", cfg_up, dec.url(), wf.url(), released(), OUTBOX_PROPS, data_dir=b["dir"])
    if not wait_up(b2):
        check("the restarted crash origination came up over the same data dir", False, b2["base"])
        return
    so, rows = outbox(b2, C1)
    check("#402f: after the restart the rows survived the crash (2 PENDING)", so == 200 and len(rows) == 2
          and all(r.get("status") == "PENDING" for r in rows), f"{so} {rows}")
    ss, sw = sweep(b2, "svc.declared")
    so, rows = outbox(b2, C1)
    check("#402f: sweep-now delivers both (DELIVERED, attempts 1) to workflow and decision-service",
          ss == 200 and len(rows) == 2 and all(r.get("status") == "DELIVERED" and r.get("attempts") == 1 for r in rows)
          and len(wf.for_ref(C1)) == 1 and len(dec.for_ref(C1)) == 1, f"{ss} {sw} {rows}")
    ld = events(audit(b2, C1), "LIFECYCLE_SYNC_DELIVERED")
    check("#402f: each late delivery is stamped LIFECYCLE_SYNC_DELIVERED (SYSTEM), and the status is still "
          "WITHDRAWN (moved once)", len(ld) == 2 and all(e.get("actorType") == "SYSTEM" for e in ld)
          and app(b2, C1).get("status") == "WITHDRAWN"
          and len(events(audit(b2, C1), "APPLICATION_STATUS_CHANGED")) == 1, ld)
    stop(b2)


def section_flags(b, dec, cfg_down_url):
    R = refs_of(b, 5)
    O1, O2, O3, O4, O5 = R
    for i, r in enumerate(R):
        fixture(b, r, "SPREADING", "ORIGINATION")
        with db(b) as c:
            c.execute("update loan_applications set counterparty_id=? where reference=?", (100 + i, r))
    dec.owners.update({"100": "rm.owner", "101": "rm.owner", "102": "rm.owner", "103": 503})   # 104: unknown (404)

    print("\n== #407 (a) helix.origination.withdraw.owner-only UNSET — the shipped default, ON ==")
    st, body, _ = patch(b, O1, "WITHDRAWN", "rm.user")
    check("#407a ON: a non-owner RM is 403 forbiddenAutonomy naming the owner (rm.owner), status unchanged, "
          "nothing written", st == 403 and "rm.owner" in msg(body) and app(b, O1).get("status") == "SPREADING"
          and not events(audit(b, O1), "APPLICATION_STATUS_CHANGED"), f"{st} {msg(body)}")
    st, body, _ = patch(b, O2, "WITHDRAWN", "rm.owner")
    check("#407a ON: the owning RM withdraws (200 WITHDRAWN)", st == 200 and app(b, O2).get("status") == "WITHDRAWN",
          f"{st} {msg(body)}")
    st, body, _ = patch(b, O3, "WITHDRAWN", "rm.head")
    check("#407a ON: an RM_HEAD is refused too (403 naming the owner and the REASSIGN remedy) — the default grants no "
          "override role; a head reassigns the counterparty and the new owner withdraws", st == 403
          and "rm.owner" in msg(body) and "REASSIGN" in msg(body) and app(b, O3).get("status") == "SPREADING",
          f"{st} {msg(body)}")
    st, body, _ = patch(b, O4, "WITHDRAWN", "rm.user")
    check("#407a ON: counterparty-service unreadable (503) is 502 fail CLOSED, status unchanged",
          st == 502 and app(b, O4).get("status") == "SPREADING", f"{st} {msg(body)}")
    st, body, _ = patch(b, O5, "WITHDRAWN", "rm.user")
    check("#407a ON: a counterparty counterparty-service does not hold is a 404 naming it, status unchanged",
          st == 404 and "104" in msg(body) and app(b, O5).get("status") == "SPREADING", f"{st} {msg(body)}")

    print("\n== #407 (b) helix.origination.lifecycle.reconcile-roles=CREDIT_OPS ==")
    q = f"/api/applications/lifecycle/reconcile?ref={urllib.parse.quote(O2)}"
    s1, b1, _ = call(b["base"], "POST", q, actor="rm.user")
    s2, b2, _ = call(b["base"], "POST", q, actor="credit.ops")
    check("#407b ON: a caller without CREDIT_OPS is 403 (naming the required role); a CREDIT_OPS holder reconciles "
          "(200)", s1 == 403 and "CREDIT_OPS" in msg(b1) and s2 == 200, f"{s1} {msg(b1)} / {s2} {msg(b2)}")


def section_flags_down(b):
    (D1,) = refs_of(b, 1)
    s1, b1, _ = call(b["base"], "POST", f"/api/applications/lifecycle/reconcile?ref={urllib.parse.quote(D1)}",
                     actor="credit.ops")
    check("#407b ON + directory down: the reconcile role cannot be resolved -> 403 (fail CLOSED)", s1 == 403,
          f"{s1} {msg(b1)}")


def main_outbox_and_flags(cfg_up, cfg_down):
    dec = PostStub({"outcome": "CLOSED"})
    wf = PostStub({"outcome": "EVIDENCED", "stageKey": "APPLICATION"})
    ob = boot2("outbox", cfg_up, dec.url(), wf.url(), dec.url(), OUTBOX_PROPS)
    gd_dec = PostStub({"outcome": "CLOSED"})
    gd_wf = PostStub({"outcome": "EVIDENCED", "stageKey": "APPLICATION"})
    gd = boot2("guard", cfg_up, gd_dec.url(), gd_wf.url(), gd_dec.url(), GUARD_PROPS)   # #502: the DEFAULT guard
    fl_props = dict(OUTBOX_PROPS)
    fl_props.pop("helix.origination.withdraw.owner-only")   # UNSET: the flags boot proves the shipped default (ON)
    fl_props["helix.origination.lifecycle.reconcile-roles"] = "CREDIT_OPS"
    dec_fl = PostStub({"outcome": "CLOSED"})
    fl = boot2("flags", cfg_up, dec_fl.url(), released(), dec_fl.url(), fl_props)   # three private JVMs at most
    try:
        up_ob, up_gd, up_fl = wait_up(ob), wait_up(gd), wait_up(fl)
        check("the private outbox origination came up on an OS-assigned port", up_ob, ob["base"])
        check("the private guard origination (#502: the DEFAULT first-attempt guard) came up", up_gd, gd["base"])
        check("the private flags origination came up on an OS-assigned port", up_fl, fl["base"])
        if up_gd:
            section_guard(gd, gd_dec, gd_wf)
        stop(gd)
        if up_ob:
            section_outbox(ob, dec, wf)
            section_burst(ob, dec, wf)
            section_dbfail(ob, dec, wf)
        if up_fl:
            section_flags(fl, dec_fl, cfg_down)
    finally:
        stop(ob)
        stop(gd)
        stop(fl)
    dn = boot2("flagsdn", cfg_down, released(), released(), released(), fl_props)
    crash_dec = PostStub({"outcome": "CLOSED"})
    crash_wf = PostStub({"outcome": "EVIDENCED", "stageKey": "APPLICATION"})
    try:
        if wait_up(dn):
            section_flags_down(dn)
        else:
            check("the private flags (directory down) origination came up", False, dn["base"])
        section_crash(cfg_up, crash_dec, crash_wf)
    finally:
        stop(dn)


def main():
    if not os.path.exists(JAR):
        print(f"  FAIL  need {JAR} (mvn -pl origination-service -am package -DskipTests)")
        print(f"== {SUITE}: 0 passed, 1 failed ==")
        sys.exit(1)
    print(f"== {SUITE}: jar {JAR}; seed {SEED_DB or '(empty data dirs)'} ==")
    section_stub_selfcheck()
    cfg_up = start_config_stub(False)
    cfg_down = start_config_stub(True)
    stub_wo, stub_ad, stub_dn = DecisionStub(), DecisionStub(), DecisionStub()
    # HELIX_ONLY_OUTBOX=1 runs just the #402 / #407 sections (a narrowing aid; the registered run runs all).
    boots = [] if os.environ.get("HELIX_ONLY_OUTBOX") else [
        boot("wo", "WITHDRAW_ONLY", cfg_up, stub_wo.url()), boot("ad", "ADMIN", cfg_up, stub_ad.url()),
        boot("dn", "ADMIN", cfg_down, stub_dn.url())]
    try:
        ups = [wait_up(b) for b in boots]
        for b, up in zip(boots, ups):
            check(f"the private {b['name']} origination came up on an OS-assigned port", up, b["base"])
        if boots and all(ups):
            section_wo(boots[0], stub_wo)
            section_ad(boots[1], stub_ad)
            section_dn(boots[2])
        for b in boots:   # at most three private JVMs alive at once
            stop(b)
        main_outbox_and_flags(cfg_up, cfg_down)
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
