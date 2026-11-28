#!/usr/bin/env python3
"""Lifecycle emitters are BOUNDED (review finding 25) and CONCURRENT (open item 305); a CAD case records the
credit decision it was opened for (open item 303, the decision half).

A hung origination-service or workflow-service must never leave a committed decide / route guard / CAD
completion / withdrawn callback without an answer. Each emitter client has a connect and a read bound; a
timeout is an ordinary failure: FAILED(502 ...) in X-Helix-Lifecycle plus LIFECYCLE_SYNC_FAILED on the trail,
and the committed act stands.

#305: after a decide commits, the origination lifecycle post and the workflow evidence post run CONCURRENTLY,
so with every upstream hung the decide waits for the LARGER of the two emitter bounds, not their sum. Proven
structurally (the two posts reach their stubs at the same moment, where the sequential code could not start
the evidence post until the origination post had timed out) and on the wall clock. The header order stays
application= then workflow=, though the evidence post (the shorter bound here) fails first.

#303: decision-service V99.7.48 adds a nullable cad_cases.decision_id. The suite boots the private jar TWICE
over one data dir: first at spring.flyway.target=99.7.47 (the floor), then the committed fixture rows and a set
of synthetic backfill cases are inserted, then at the head, so V99.7.48 applies over populated rows. It
asserts the derived-only backfill per case (the case's OWN application's newest decision created at or before
the case binds it only if that decision was DECIDED APPROVE / CONDITIONAL_APPROVE by then, else NULL), that no
other column of any case moved, that a case opened now records the application's LATEST decision when it is a
sanction (NULL when that row is a pending re-route, a REFER / DECLINE, or absent), that the id never moves on a
later write, and that `decisionId` is on EVERY CAD case JSON read and on the CAD_COMPLETED / CAD_LIMIT_RELEASE
(and CAD_INITIATED) audit detail as caseId + decisionId. The CAD side and workflow's id rule agree on the
cycle: a case opened DURING a re-route records NULL (workflow binds it by time) and its limits release under the
new sanction; a case opened for a sanction a re-route then SUPERSEDED (workflow: STALE) cannot release limits
(409 CAD_CASE_SUPERSEDED), and nothing is recorded.

#401: the emitters now deliver through decision-service's transactional OUTBOX (V99.7.49). The header keeps every
token and its order; what a failed post leaves pending is stated in a final '; outbox=<n> pending' segment (the
decide with both owners hung: 2; a CAD completion / limit release with workflow hung: 1).

#403: a CAD case whose decision a later round SUPERSEDED (case 911, opened for #920: a re-route #921 is pending, then
approved) refuses every state-moving write — completion, an item update, a deviation — with 409
CAD_CASE_SUPERSEDED naming the case's decision and the current one, before anything is written; its reads stay open;
a case tied to no decision (NULL) keeps today's behaviour (section 7a completes and releases one).

Boots a PRIVATE decision-service jar on an OS-assigned port (-Xmx384m, serial GC), with:
  * origination-service = a python stub whose GET /api/applications/{ref} either answers or hangs, whose
    GET /api/applications/{ref}/envelope always answers (one TERM_LOAN, no collateral), and whose
    POST /api/applications/{ref}/lifecycle always hangs (accepts, never answers); arrivals are timed;
  * workflow-service    = a python stub that accepts every request and never answers (mirror create / close,
    evidence); arrivals are timed;
  * config-service      = the shared stack's config-service (GET only: the ACTOR_ROLE directory and the
    CHECKLIST_MASTER);
  * counterparty / risk / limit = a closed port (a CAD limit release then records LIMIT_RELEASE_SKIPPED).

The emitter read bounds are tuned DOWN for speed (origination post 6 s, workflow evidence 5 s, route guard
2 s); the withdrawn callback runs on its DEFAULT bounds and must answer inside 8 s. The shared TaskClient
bean keeps its default 10 s read, so a decide's mirror close costs ~10 s before the emitters run.

Env: HELIX_EMIT_SEED_DATA (optional dir holding a seeded decision.db, used as is: no floor boot, no backfill
section; default: the committed fixture scripts/fixtures/lifecycle_emitters_seed.json inserted at the floor),
HELIX_DECISION_JAR, HELIX_EMIT_CONFIG_URL (default http://localhost:8081).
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
# committed fixture rows are inserted into the private service's own decision.db at the V99.7.47 floor instead.
SEED = os.environ.get("HELIX_EMIT_SEED_DATA")
FIXTURE = os.path.join(ROOT, "scripts", "fixtures", "lifecycle_emitters_seed.json")
FIXTURE_TABLES = ["credit_decisions", "cad_cases", "cad_checklist_items", "cad_deviations", "cad_doc_verifications"]
CONFIG_URL = os.environ.get("HELIX_EMIT_CONFIG_URL", "http://localhost:8081")
FLOOR = "99.7.47"          # decision-service's migration floor before V99.7.48
JVM = ["-Xmx384m", "-XX:+UseSerialGC"]

# Seeded rows (decision.db of the seed): single-signatory RM_HEAD PENDING_APPROVAL decisions and a COMPLETED CAD
# case (every item complied by cad.officer) whose checker is cad.maker. The fixture is shared with
# e2e_lifecycle_outbox, which releases that case's limits as COMPLETED; THIS suite completes it, and a case already
# COMPLETED / LIMIT_RELEASED is closed (409 CAD_CASE_CLOSED), so it re-opens case 4 (CHECKLIST) in its PRIVATE copy
# only (reopen_cad_case), on both the fixture and the seed path.
DECIDE_REF = "HLX-2026-GYBC6W"
ROUTE_REFS = ["HLX-2026-JBXU4Y", "HLX-2026-4JC3NG"]
WITHDRAWN_REF = "HLX-2026-KZNL54"     # decision 14 DECIDED APPROVE, then 15 PENDING_APPROVAL (a re-route)
REROUTE_DECISION = 15
# Synthetic (inserted at the floor): case 910 opened for sanction 920; decision 921 is a later re-route, PENDING
# until section 7 approves it, which supersedes the case's sanction.
SUP_REF, SUP_CASE, SUP_OLD, SUP_NEW = "HLX-SUP-1", 910, 920, 921
SUP_OPEN = 911   # #403: a CHECKLIST case for #920 too — superseded by #921 (pending, then approved)
SUP_DEV = 950    # #403: a PENDING_L1 deviation on case 911 (its approve / reject decide is refused)
CAD_CASE = 4
CAD_REF = "HLX-2026-KLDYFR"           # decision 10 DECIDED APPROVE, decided before case 4 was created
CAD_REF_DECISION = 10
APPROVE_REF, APPROVE_DECISION = "HLX-2026-JBXU4Y", 20   # PENDING until §7 approves it

# Emitter bounds (tuned down): the origination post's is the LONGER, so a sequential emitter would make the
# evidence post wait the whole of it.
ORIG_READ_MS = 6000
EVIDENCE_READ_MS = 5000
MIRROR_READ_S = 10.0       # the shared TaskClient bean's default read bound (not tuned)

OK = 0
BAD = 0


# Wall-clock bounds are the contract, but a heavily overloaded host (load > 2 x cpus) can stall a JVM for many
# seconds on its own. Then the bounds are widened, LOUDLY; the status / header / trail checks are never widened,
# and the pre-fix code still fails them.
def _load():
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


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
ORIG = {"get": "answer", "status": "PENDING_APPROVAL", "log": []}
WF = {"log": []}


def _json(handler, code, obj):
    body = json.dumps(obj).encode()
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def envelope(ref):
    """One TERM_LOAN, no collateral: the CAD checklist resolves from CAD_BASE (+ the *:NONE record)."""
    return {"reference": ref, "applicationReference": ref, "counterpartyRef": "CP-STUB",
            "counterpartyName": "Stub", "jurisdiction": "IN-RBI", "segment": "SME", "currency": "INR",
            "requestedAmount": 1000000, "status": ORIG["status"],
            "facilities": [{"id": 1, "reference": "FAC-STUB", "ordinal": 0, "primary": True,
                            "facilityType": "TERM_LOAN", "amount": 1000000, "currency": "INR"}],
            "collaterals": []}


class OrigHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _hang(self):
        time.sleep(120)

    def do_GET(self):
        ORIG["log"].append(("GET", self.path, time.time()))
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 4 and parts[0] == "api" and parts[1] == "applications" and parts[3] == "envelope":
            return _json(self, 200, envelope(parts[2]))
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "applications":
            if ORIG["get"] == "hang":
                return self._hang()
            return _json(self, 200, {"reference": parts[2], "counterpartyRef": "CP-STUB",
                                     "counterpartyName": "Stub", "status": ORIG["status"],
                                     "statusBasis": "ADMIN_PATCH", "statusAttributedTo": "rm.alice"})
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        ORIG["log"].append(("POST", self.path, time.time()))
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        return self._hang()   # the lifecycle post: accepted, never answered


class WfHandler(BaseHTTPRequestHandler):
    """workflow-service that accepts every request and never answers; each arrival is timed."""

    def log_message(self, *a):
        pass

    def _hang(self):
        WF["log"].append((self.command, self.path, time.time()))
        time.sleep(120)

    do_GET = _hang
    do_POST = _hang
    do_PUT = _hang
    do_PATCH = _hang


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def arrival(log, method, path_part, after):
    """The first arrival of `method` on a path containing `path_part` at or after `after` (epoch s), or None."""
    for m, p, t in list(log):
        if m == method and path_part in p and t >= after:
            return t
    return None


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


def detail_of(ev, case_id):
    """The audit detail of the line about CAD case `case_id` (detail.caseId), or None."""
    for e in ev:
        d = e.get("detail") or {}
        if d.get("caseId") == case_id:
            return d
    return None


def cad_rows(base, query=""):
    st, b, _, _ = call(base, "GET", "/api/cad/cases" + query, timeout=60)
    return {c.get("id"): c for c in b} if st == 200 and isinstance(b, list) else None


# ------------------------------------------------------------------ rows
def reopen_cad_case(db_path):
    """The private copy only: the suite completes case 4, so it must still be open (see the seeded rows)."""
    con = sqlite3.connect(db_path, timeout=30)
    try:
        con.execute("UPDATE cad_cases SET status = 'CHECKLIST' WHERE id = ? AND status = 'COMPLETED'", (CAD_CASE,))
        con.commit()
    finally:
        con.close()


def insert_rows(db_path, rows):
    """Insert rows {table: [row]} naming each column explicitly and only the columns the live schema has. Any
    conflict raises: the fixture never silently merges."""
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


T0 = 1795403000000   # epoch ms, stored as integers exactly as the service stores Instants


def backfill_rows(fixture):
    """Synthetic pre-V99.7.48 cases, each with the decision_id the derived-only backfill must give it."""
    proto = next(r for r in fixture["credit_decisions"] if r["id"] == CAD_REF_DECISION)
    pending = next(r for r in fixture["credit_decisions"] if r["id"] == APPROVE_DECISION)   # decidable by rm.head

    def dec(i, ref, status, outcome, decided, created=None):
        r = dict(proto)
        r.update(id=i, application_reference=ref, status=status, outcome=outcome, decided_at=decided,
                 created_at=created if created is not None else (decided if decided is not None else T0) - 50,
                 decided_by=None if decided is None else "rm.head", counterparty_name="Migration " + ref)
        return r

    def case(i, ref, created):
        return {"id": i, "application_ref": ref, "checklist_key": "CAD_BASE", "counterparty_name": "Migration " + ref,
                "cp_type": "NEW", "created_at": created, "created_by": "cad.officer", "status": "CHECKLIST",
                "updated_at": created}

    decisions = [
        dec(901, "HLX-MIG-A", "DECIDED", "APPROVE", T0),
        dec(902, "HLX-MIG-B", "DECIDED", "APPROVE", T0),
        dec(903, "HLX-MIG-B", "DECIDED", "CONDITIONAL_APPROVE", T0 + 50),
        dec(904, "HLX-MIG-B", "DECIDED", "REFER", T0 + 60),
        dec(905, "HLX-MIG-B", "DECIDED", "APPROVE", T0 + 200),          # after the case: not its decision
        dec(906, "HLX-MIG-B", "PENDING_APPROVAL", None, None, T0 + 70),  # a re-route PENDING at open: NULL
        dec(907, "HLX-MIG-C", "DECIDED", "DECLINE", T0),
        dec(908, "HLX-MIG-D", "DECIDED", "APPROVE", T0 + 500),          # decided after the case was opened
        dec(909, "HLX-MIG-G", "DECIDED", "APPROVE", T0),
        dec(910, "HLX-MIG-G", "DECIDED", "APPROVE", T0),                # a tie on decided_at: the higher id
        dec(911, "HLX-MIG-H", "DECIDED", "APPROVE", T0),
        dec(912, "HLX-MIG-I", "DECIDED", "APPROVE", T0 + 100),          # decided AT the case's created time
        dec(914, "HLX-MIG-K", "DECIDED", "APPROVE", T0),                # the older approval ...
        dec(913, "HLX-MIG-K", "DECIDED", "APPROVE", T0 + 300, T0 + 50),  # ... re-routed: PENDING at open, decided after
        dec(SUP_OLD, SUP_REF, "DECIDED", "APPROVE", T0),                 # case 910's sanction
    ]
    sup_new = dict(pending)
    sup_new.update(id=SUP_NEW, application_reference=SUP_REF, created_at=T0 + 200, counterparty_name="Migration " + SUP_REF)
    decisions.append(sup_new)                                             # the re-route, PENDING until section 7
    cases = [
        case(901, "HLX-MIG-A", T0 + 100),
        case(902, "HLX-MIG-B", T0 + 100),
        case(903, "HLX-MIG-C", T0 + 100),
        case(904, "HLX-MIG-D", T0 + 100),
        case(905, "HLX-MIG-E", T0 + 100),    # no decision of its own (HLX-MIG-A's is never borrowed)
        case(906, "HLX-MIG-G", T0 + 100),
        case(907, "HLX-MIG-H", None),        # no created time: nothing to bind by
        case(908, "HLX-MIG-I", T0 + 100),
        case(909, "HLX-MIG-K", T0 + 100),
        dict(case(SUP_CASE, SUP_REF, T0 + 100), checklist_key="TERM_LOAN:PROPERTY", status="COMPLETED"),
        # #403: a second case for the same sanction #920, still CHECKLIST (its items complied by cad.officer)
        dict(case(SUP_OPEN, SUP_REF, T0 + 100), checklist_key="TERM_LOAN:PROPERTY"),
    ]
    # case 910 is COMPLETED: its checklist copies case 4's (every item COMPLIED by cad.officer, not the checker)
    items = []
    for k, it in enumerate(r for r in fixture["cad_checklist_items"] if r["cad_case_id"] == CAD_CASE):
        items.append(dict(it, id=930 + k, cad_case_id=SUP_CASE))
        items.append(dict(it, id=940 + k, cad_case_id=SUP_OPEN))
    # 902: the newest decision at open is the PENDING re-route 906 (the pre-fix rule borrowed 903); 909: likewise
    # 913 was still pending (the pre-fix rule borrowed 914).
    expected = {901: 901, 902: None, 903: None, 904: None, 905: None, 906: 910, 907: None, 908: 912, 909: None,
                SUP_CASE: SUP_OLD, SUP_OPEN: SUP_OLD, CAD_CASE: CAD_REF_DECISION}
    # #403: a PENDING_L1 deviation on the superseded open case, raised by cad.officer — its decide must be refused too
    devs = [dict(id=SUP_DEV, cad_case_id=SUP_OPEN, checklist_item_id=940, created_at=T0 + 100, raised_by="cad.officer",
                 reason="superseded-case probe (fixture)", status="PENDING_L1", type="WAIVER", approverl1=None,
                 approverl2=None, decision_comment=None)]
    return {"credit_decisions": decisions, "cad_cases": cases, "cad_checklist_items": items,
            "cad_deviations": devs}, expected


def cad_snapshot(db_path, cols=None):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    try:
        if cols is None:
            cols = [c[1] for c in con.execute('pragma table_info("cad_cases")')]
        rows = con.execute(f'select {", ".join(chr(34) + c + chr(34) for c in cols)} from cad_cases order by id')
        return cols, {r[0]: tuple((type(v).__name__, v) for v in r) for r in rows}
    finally:
        con.close()


# ------------------------------------------------------------------ boot
class Service:
    def __init__(self, env, data, label, extra):
        self.base = f"http://127.0.0.1:{env['SERVER_PORT']}"
        self.logpath = os.path.join(data, f"decision-{label}.log")
        self.logf = open(self.logpath, "w")
        cmd = ["java"] + JVM + extra + ["-jar", JAR]
        self.proc = subprocess.Popen(cmd, env=env, stdout=self.logf, stderr=subprocess.STDOUT,
                                     start_new_session=True)

    def wait_up(self):
        for _ in range(300):
            if self.proc.poll() is not None:
                return False
            st, _, _, _ = call(self.base, "GET", "/api/audit?limit=1", timeout=3)
            if st == 200:
                return True
            time.sleep(1)
        return False

    def log_tail(self):
        try:
            return open(self.logpath).read()[-1500:]
        except OSError:
            return ""

    def stop(self):
        try:
            os.killpg(self.proc.pid, 9)
        except Exception:
            pass
        try:
            self.proc.wait(20)
        except Exception:
            pass
        self.logf.close()


def main():
    if not os.path.isfile(JAR):
        print("decision-service jar not found:", JAR)
        print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
        sys.exit(1)
    data = tempfile.mkdtemp(prefix="emit-bounds-")
    db = os.path.join(data, "decision.db")
    fixture = None
    if SEED:
        src_db = os.path.join(SEED, "decision.db")
        if not os.path.isfile(src_db):
            print("seed decision.db not found:", src_db)
            print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
            sys.exit(1)
        src = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
        dst = sqlite3.connect(db)
        src.backup(dst)
        dst.close()
        reopen_cad_case(db)
        src.close()
    elif not os.path.isfile(FIXTURE):
        print("fixture not found:", FIXTURE)
        print("== e2e_lifecycle_hardening_emitters: 0 passed, 1 failed ==")
        sys.exit(1)
    else:
        fixture = json.load(open(FIXTURE))

    wf = serve(WfHandler)
    orig = serve(OrigHandler)
    dead = free_port()   # nothing listens: a refused connection
    port = free_port()
    env = dict(os.environ)
    env.update({
        "SERVER_PORT": str(port),
        "HELIX_DATA_DIR": data,
        "CONFIG_SERVICE_URL": CONFIG_URL,
        "ORIGINATION_SERVICE_URL": f"http://127.0.0.1:{orig.server_address[1]}",
        "WORKFLOW_SERVICE_URL": f"http://127.0.0.1:{wf.server_address[1]}",
        "COUNTERPARTY_SERVICE_URL": f"http://127.0.0.1:{dead}",
        "RISK_SERVICE_URL": f"http://127.0.0.1:{dead}",
        "LIMIT_SERVICE_URL": f"http://127.0.0.1:{dead}",
    })
    tuned = [f"-Dhelix.decision.lifecycle-sync.origination-read-timeout-ms={ORIG_READ_MS}",
             f"-Dhelix.workflow-service.evidence-read-timeout-ms={EVIDENCE_READ_MS}",
             "-Dhelix.decision.lifecycle-sync.guard-read-timeout-ms=2000"]
    svc = None
    expected = {}
    try:
        # ---- 0. the floor, then the rows, then the head (V99.7.48 applies over POPULATED rows)
        if fixture is not None:
            floor = Service(env, data, "floor", tuned + [f"-Dspring.flyway.target={FLOOR}"])
            up = floor.wait_up()
            tail = floor.log_tail()
            floor.stop()
            check(f"private decision-service boots at the V{FLOOR} floor", up, tail)
            if not up:
                return
            synth, expected = backfill_rows(fixture)
            n = insert_rows(db, fixture) + insert_rows(db, synth)
            reopen_cad_case(db)
            check(f"fixture + synthetic backfill rows inserted at the floor ({n} rows)", n > 0, n)
            cols_before, cad_before = cad_snapshot(db)
            check("at the floor cad_cases has no decision_id column yet", "decision_id" not in cols_before,
                  cols_before)
        svc = Service(env, data, "head", tuned)
        up = svc.wait_up()
        check("private decision-service boots at its head", up, svc.log_tail())
        if not up:
            return
        base = svc.base

        # ---- M. #303: the derived-only backfill
        if fixture is None:
            print("   NOTE: HELIX_EMIT_SEED_DATA given: the backfill section is skipped (the seed is used as is)")
        else:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
            hist = con.execute("select version, success from flyway_schema_history where version = '99.7.48'"
                               ).fetchall()
            con.close()
            check("V99.7.48 applied over the populated rows (flyway history success)", hist == [("99.7.48", 1)],
                  hist)
            cols_after, cad_after = cad_snapshot(db)
            check("cad_cases gained a nullable decision_id", "decision_id" in cols_after, cols_after)
            _, cad_projected = cad_snapshot(db, cols_before)
            check("every other column of every pre-existing case is byte-identical (value and storage type)",
                  cad_projected == cad_before,
                  [i for i in cad_before if cad_before.get(i) != cad_projected.get(i)])
            book = cad_rows(base)
            check("GET /api/cad/cases (book-wide) answers", book is not None, book)
            got = {i: (book or {}).get(i, {}).get("decisionId", "<absent>") for i in expected}
            check("every case read carries decisionId", book and all("decisionId" in c for c in book.values()),
                  [i for i, c in (book or {}).items() if "decisionId" not in c])
            check("the backfill is the case's own application's newest decision created at or before the case, when"
                  " that decision was DECIDED APPROVE / CONDITIONAL_APPROVE by then; else null (never borrowed from"
                  " an older approval a pending re-route superseded, never invented)",
                  got == expected, {"got": got, "expected": expected})
            check("#303 the backfill gives a case opened while a re-route was PENDING null (cases 902, 909), not"
                  " the older approval",
                  got.get(902, "<absent>") is None and got.get(909, "<absent>") is None, got)
            for i, want in sorted(expected.items()):
                ref = next(c["application_ref"] for c in (fixture["cad_cases"] + backfill_rows(fixture)[0]["cad_cases"])
                           if c["id"] == i)
                one = cad_rows(base, f"?applicationRef={ref}") or {}
                check(f"GET /api/cad/cases?applicationRef={ref}: case #{i} decisionId = {want}",
                      one.get(i, {}).get("decisionId", "<absent>") == want, one.get(i))

        # ---- 1. decide: origination's lifecycle post and workflow's evidence both hang (#305: concurrently)
        ORIG.update(get="answer", status="PENDING_APPROVAL")
        t_start = time.time()
        st, b, h, dt = call(base, "POST", f"/api/decisions/{DECIDE_REF}/decide",
                            {"outcome": "DECLINE", "role": "RM_HEAD", "rationale": "bounded-emitter probe"},
                            "rm.head", timeout=ACT_TIMEOUT)
        t_end = t_start + dt
        hdr = h.get("X-Helix-Lifecycle", "")
        print(f"   decide -> {st} in {dt:.1f}s; X-Helix-Lifecycle: {hdr}")
        check("decide answers (not a hang) though origination and workflow never answer", st == 200, (st, b))
        check("decide header states application=FAILED(502 ...)", "application=FAILED(502" in hdr, hdr)
        check("decide header states workflow=FAILED(502 ...)", "workflow=FAILED(502" in hdr, hdr)
        check("the header says the upstreams did not answer in time (not 'not reachable')",
              f"application=FAILED(502 origination-service did not answer within {ORIG_READ_MS} ms)" in hdr
              and f"workflow=FAILED(502 workflow-service did not answer within {EVIDENCE_READ_MS} ms)" in hdr, hdr)
        check("#305 the header keeps its order: application= then workflow= (though workflow failed first)",
              hdr.count("application=") == 1 and hdr.count("workflow=") == 1
              and hdr.index("application=") < hdr.index("workflow="), hdr)
        check("#401 both failed posts stay in the outbox: the header ENDS '; outbox=2 pending' (after workflow=)",
              hdr.endswith("; outbox=2 pending") and hdr.count("outbox=") == 1
              and hdr.index("workflow=") < hdr.index("; outbox="), hdr)
        t_orig = arrival(ORIG["log"], "POST", f"/api/applications/{DECIDE_REF}/lifecycle", t_start)
        t_ev = arrival(WF["log"], "POST", f"/api/workflow/instances/{DECIDE_REF}/evidence", t_start)
        gap = None if t_orig is None or t_ev is None else abs(t_ev - t_orig)
        print(f"   origination post at +{(t_orig or 0) - t_start:.1f}s, evidence post at +{(t_ev or 0) - t_start:.1f}s"
              f" (gap {gap if gap is None else round(gap, 2)}s); answered at +{dt:.1f}s")
        check("both emitter posts reached their owners", t_orig is not None and t_ev is not None, (t_orig, t_ev))
        # Sequential code cannot start the evidence post before the origination post has timed out (>= 6 s).
        check(f"#305 the two posts run CONCURRENTLY: they arrive together (gap < 2.5s; sequential >= "
              f"{ORIG_READ_MS / 1000:.0f}s)",
              gap is not None and gap < 2.5 + min(slack(), 2.0), gap)
        first = None if t_orig is None or t_ev is None else min(t_orig, t_ev)
        window = None if first is None else t_end - first
        bound = max(ORIG_READ_MS, EVIDENCE_READ_MS) / 1000 + 2.5
        check(f"#305 the emitter wait is the MAX of the two bounds, not the sum (< {bound:.1f}s;"
              f" sequential >= {(ORIG_READ_MS + EVIDENCE_READ_MS) / 1000:.0f}s)",
              window is not None and window < bound + slack(), window)
        total = MIRROR_READ_S + max(ORIG_READ_MS, EVIDENCE_READ_MS) / 1000 + 2.5
        check(f"#305 decide answers inside mirror 10s + max(6s, 5s) + 2.5s = {total:.1f}s (sequential >= 21s)",
              st != 0 and dt < total + slack(), f"{dt:.1f}s")
        check("decide body is the committed DECIDED decision",
              isinstance(b, dict) and b.get("status") == "DECIDED" and b.get("outcome") == "DECLINE", b)
        st2, cur, _, _ = call(base, "GET", f"/api/decisions/{DECIDE_REF}", timeout=60)
        check("the decision of record is DECIDED / DECLINE (committed, not rolled back)",
              st2 == 200 and isinstance(cur, dict) and cur.get("status") == "DECIDED"
              and cur.get("outcome") == "DECLINE", (st2, cur))
        ev = audit(base, "LIFECYCLE_SYNC_FAILED", DECIDE_REF)
        mine = [e for e in ev if (e.get("detail") or {}).get("act") == "CREDIT_DECISION_DECIDED"]
        targets = sorted({(e.get("detail") or {}).get("target") for e in mine})
        check("LIFECYCLE_SYNC_FAILED stamped for origination-service AND workflow-service on decide",
              targets == ["origination-service", "workflow-service"], ev)
        by_id = sorted(mine, key=lambda e: e.get("id") or 0)
        check("the failures are stamped in the header's order (origination-service first)",
              [(e.get("detail") or {}).get("target") for e in by_id][:2] == ["origination-service",
                                                                             "workflow-service"], by_id)
        check("every LIFECYCLE_SYNC_FAILED is SYSTEM (never HUMAN) and says 502",
              ev and all(e.get("actorType") != "HUMAN" and (e.get("detail") or {}).get("httpStatus") == 502
                         for e in ev), ev)

        # ---- 2. CAD complete: workflow's evidence hangs; the audit line names the case and its decision
        st, b, h, dt = call(base, "POST", f"/api/cad/cases/{CAD_CASE}/complete", None, "cad.maker",
                            timeout=ACT_TIMEOUT)
        hdr = h.get("X-Helix-Lifecycle", "")
        print(f"   CAD complete -> {st} in {dt:.1f}s; X-Helix-Lifecycle: {hdr}")
        check("CAD complete answers (not a hang) though workflow never answers", st == 200, (st, b))
        check("CAD complete answers inside its bound (mirror 10s + evidence 5s + slack < 22s)",
              st != 0 and dt < 22 + slack(), f"{dt:.1f}s")
        check("CAD complete header states workflow=FAILED(502 ...) and no application= part",
              "workflow=FAILED(502" in hdr and "application=" not in hdr, hdr)
        check("#401 CAD complete: the failed evidence post stays in the outbox ('; outbox=1 pending')",
              hdr.endswith("; outbox=1 pending"), hdr)
        cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
        check("CAD case is COMPLETED", isinstance(cc, dict) and cc.get("status") == "COMPLETED", b)
        want4 = CAD_REF_DECISION if fixture is not None else (cc or {}).get("decisionId")
        check(f"#303 the complete response's cadCase carries decisionId = {want4}",
              isinstance(cc, dict) and "decisionId" in cc and cc.get("decisionId") == want4, cc)
        ev = audit(base, "LIFECYCLE_SYNC_FAILED", CAD_REF)
        check("LIFECYCLE_SYNC_FAILED stamped for the CAD_COMPLETED evidence",
              any((e.get("detail") or {}).get("act") == "CAD_COMPLETED"
                  and (e.get("detail") or {}).get("target") == "workflow-service" for e in ev), ev)
        d = detail_of(audit(base, "CAD_COMPLETED", CAD_REF), CAD_CASE)
        check(f"#303 CAD_COMPLETED detail states caseId {CAD_CASE} and decisionId {want4}",
              isinstance(d, dict) and "decisionId" in d and d.get("decisionId") == want4, d)

        # ---- 2b. CAD limit release (limit-service down: LIMIT_RELEASE_SKIPPED, the release stands)
        st, b, h, dt = call(base, "POST", f"/api/cad/cases/{CAD_CASE}/limit-release",
                            {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                             "comment": "emitter suite"}, "cad.maker", timeout=ACT_TIMEOUT)
        hdr = h.get("X-Helix-Lifecycle", "")
        cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
        print(f"   CAD limit release -> {st} in {dt:.1f}s; X-Helix-Lifecycle: {hdr}")
        check("CAD limit release answers LIMIT_RELEASED though workflow never answers",
              st == 200 and isinstance(cc, dict) and cc.get("status") == "LIMIT_RELEASED", (st, b))
        check("CAD limit release answers inside its bound (mirror 10s + evidence 5s + slack < 22s)",
              st != 0 and dt < 22 + slack(), f"{dt:.1f}s")
        check("#401 CAD limit release: workflow=FAILED(502 ...) and '; outbox=1 pending'",
              "workflow=FAILED(502" in hdr and hdr.endswith("; outbox=1 pending"), hdr)
        check(f"#303 the limit-release response's cadCase carries decisionId = {want4}",
              isinstance(cc, dict) and "decisionId" in cc and cc.get("decisionId") == want4, cc)
        d = detail_of(audit(base, "CAD_LIMIT_RELEASE", CAD_REF), CAD_CASE)
        check(f"#303 CAD_LIMIT_RELEASE detail states caseId {CAD_CASE} and decisionId {want4}",
              isinstance(d, dict) and "decisionId" in d and d.get("decisionId") == want4, d)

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

        # ---- 5. #303: a case opened NOW records the application's sanction of record, on every CAD read
        ORIG.update(get="answer", status="PENDING_APPROVAL")

        def open_case(ref):
            st, b, _, dt = call(base, "POST", "/api/cad/cases",
                                {"applicationRef": ref, "counterpartyName": "Stub", "cpType": "NEW"},
                                "cad.officer", timeout=ACT_TIMEOUT)
            cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
            print(f"   CAD open {ref} -> {st} in {dt:.1f}s; cadCase.decisionId = "
                  f"{(cc or {}).get('decisionId', '<absent>') if isinstance(cc, dict) else '-'}")
            return st, b, cc

        def every_read(cid, ref, want, label):
            """decisionId on every CAD case JSON read: by application, book-wide, by status, by id."""
            by_app = (cad_rows(base, f"?applicationRef={ref}") or {}).get(cid, {})
            book = (cad_rows(base) or {}).get(cid, {})
            st_, v, _, _ = call(base, "GET", f"/api/cad/cases/{cid}", timeout=60)
            one = (v or {}).get("cadCase") if isinstance(v, dict) else {}
            status = (one or {}).get("status") or "CHECKLIST"
            by_status = (cad_rows(base, f"?status={status}") or {}).get(cid, {})
            got = {"applicationRef": by_app.get("decisionId", "<absent>"),
                   "book": book.get("decisionId", "<absent>"),
                   "status": by_status.get("decisionId", "<absent>"),
                   "byId": (one or {}).get("decisionId", "<absent>") if isinstance(one, dict) else "<absent>"}
            check(f"#303 {label}: decisionId = {want} on GET /api/cad/cases?applicationRef=, /api/cad/cases,"
                  f" ?status= and /api/cad/cases/{{id}}", all(g == want for g in got.values()), got)

        st, b, cc = open_case(CAD_REF)
        new_kl = (cc or {}).get("id") if isinstance(cc, dict) else None
        check(f"CAD open on {CAD_REF} answers 200", st == 200 and new_kl is not None, (st, b))
        check(f"#303 the open response's cadCase carries decisionId = its sanction #{CAD_REF_DECISION}",
              isinstance(cc, dict) and cc.get("decisionId", "<absent>") == CAD_REF_DECISION, cc)
        if new_kl is not None:
            every_read(new_kl, CAD_REF, CAD_REF_DECISION, f"case #{new_kl} on {CAD_REF}")
            d = detail_of(audit(base, "CAD_INITIATED", CAD_REF), new_kl)
            check("#303 CAD_INITIATED detail states caseId and decisionId",
                  isinstance(d, dict) and d.get("decisionId", "<absent>") == CAD_REF_DECISION, d)

        st, b, cc = open_case(DECIDE_REF)   # its only decision is DECIDED / DECLINE (section 1): no sanction
        cid = (cc or {}).get("id") if isinstance(cc, dict) else None
        check(f"#303 a case opened on {DECIDE_REF} (only a DECLINE) records decisionId null, stated (not absent)",
              st == 200 and isinstance(cc, dict) and "decisionId" in cc and cc["decisionId"] is None, (st, b))
        if cid is not None:
            every_read(cid, DECIDE_REF, None, f"case #{cid} on {DECIDE_REF}")

        st, b, cc = open_case(WITHDRAWN_REF)   # 14 DECIDED APPROVE, then 15 PENDING (a re-route)
        kz_case = (cc or {}).get("id") if isinstance(cc, dict) else None
        check(f"#303 a case opened on {WITHDRAWN_REF} during a re-route (#15 PENDING) records decisionId null,"
              " stated — never the approval #14 the re-route is superseding",
              st == 200 and isinstance(cc, dict) and "decisionId" in cc and cc["decisionId"] is None, (st, b))

        # complete the new KLDYFR case: its CAD_COMPLETED line names it and its decision
        if new_kl is not None:
            st, v, _, _ = call(base, "GET", f"/api/cad/cases/{new_kl}", timeout=60)
            items = (v or {}).get("items") or [] if isinstance(v, dict) else []
            okc = all(call(base, "POST", f"/api/cad/items/{i['id']}", {"status": "COMPLIED", "docRef": "DMS-EMIT"},
                           "cad.officer", timeout=60)[0] == 200 for i in items)
            check(f"case #{new_kl}: every checklist item complied by the maker", items and okc, items)
            st, b, h, dt = call(base, "POST", f"/api/cad/cases/{new_kl}/complete", None, "cad.maker",
                                timeout=ACT_TIMEOUT)
            cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
            print(f"   CAD complete #{new_kl} -> {st} in {dt:.1f}s")
            check(f"case #{new_kl} COMPLETED and still decisionId {CAD_REF_DECISION} (a later write never moves it)",
                  st == 200 and isinstance(cc, dict) and cc.get("status") == "COMPLETED"
                  and cc.get("decisionId", "<absent>") == CAD_REF_DECISION, (st, b))
            d = detail_of(audit(base, "CAD_COMPLETED", CAD_REF), new_kl)
            check(f"#303 CAD_COMPLETED detail of case #{new_kl}: caseId {new_kl}, decisionId {CAD_REF_DECISION}",
                  isinstance(d, dict) and d.get("decisionId", "<absent>") == CAD_REF_DECISION, d)

        # ---- 6. #303: set at open, never moved — a case opened BEFORE an approval stays null after it
        st, b, cc = open_case(APPROVE_REF)
        early = (cc or {}).get("id") if isinstance(cc, dict) else None
        check(f"#303 a case opened on {APPROVE_REF} while its decision is PENDING records decisionId null",
              st == 200 and isinstance(cc, dict) and "decisionId" in cc and cc["decisionId"] is None, (st, b))
        st, b, h, dt = call(base, "POST", f"/api/decisions/{APPROVE_REF}/decide",
                            {"outcome": "APPROVE", "role": "RM_HEAD", "rationale": "emitter suite approval"},
                            "rm.head", timeout=ACT_TIMEOUT)
        print(f"   decide APPROVE {APPROVE_REF} -> {st} in {dt:.1f}s")
        check(f"{APPROVE_REF} is approved (decision #{APPROVE_DECISION} DECIDED APPROVE)",
              st == 200 and isinstance(b, dict) and b.get("status") == "DECIDED" and b.get("outcome") == "APPROVE"
              and b.get("id") == APPROVE_DECISION, (st, b))
        if early is not None:
            every_read(early, APPROVE_REF, None, f"case #{early}, opened before the approval")
        st, b, cc = open_case(APPROVE_REF)
        late = (cc or {}).get("id") if isinstance(cc, dict) else None
        check(f"#303 a case opened on {APPROVE_REF} after the approval records decisionId #{APPROVE_DECISION}",
              st == 200 and isinstance(cc, dict) and cc.get("decisionId", "<absent>") == APPROVE_DECISION, (st, b))
        if late is not None:
            every_read(late, APPROVE_REF, APPROVE_DECISION, f"case #{late}, opened after the approval")

        # ---- 7. #303: decision-service and workflow's id rule agree on which cycle a case belongs to
        def decide_approve(ref, want_id):
            st, b, _, dt = call(base, "POST", f"/api/decisions/{ref}/decide",
                                {"outcome": "APPROVE", "role": "RM_HEAD", "rationale": "emitter suite re-route"},
                                "rm.head", timeout=ACT_TIMEOUT)
            print(f"   decide APPROVE {ref} -> {st} in {dt:.1f}s")
            check(f"{ref}: the re-route #{want_id} is approved (DECIDED APPROVE)",
                  st == 200 and isinstance(b, dict) and b.get("status") == "DECIDED"
                  and b.get("outcome") == "APPROVE" and b.get("id") == want_id, (st, b))

        release_body = {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                        "comment": "emitter suite"}

        # 7a. the case opened DURING the re-route (null) is bound by time: its limits release under #15
        decide_approve(WITHDRAWN_REF, REROUTE_DECISION)
        if kz_case is not None:
            st, v, _, _ = call(base, "GET", f"/api/cad/cases/{kz_case}", timeout=60)
            items = (v or {}).get("items") or [] if isinstance(v, dict) else []
            okc = all(call(base, "POST", f"/api/cad/items/{i['id']}", {"status": "COMPLIED", "docRef": "DMS-EMIT"},
                           "cad.officer", timeout=60)[0] == 200 for i in items)
            check(f"case #{kz_case}: every checklist item complied by the maker", items and okc, items)
            st, b, _, dt = call(base, "POST", f"/api/cad/cases/{kz_case}/complete", None, "cad.maker",
                                timeout=ACT_TIMEOUT)
            cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
            check(f"case #{kz_case} (opened during the re-route) COMPLETED with decisionId still null",
                  st == 200 and isinstance(cc, dict) and cc.get("status") == "COMPLETED"
                  and "decisionId" in cc and cc["decisionId"] is None, (st, b))
            st, b, _, dt = call(base, "POST", f"/api/cad/cases/{kz_case}/limit-release", release_body, "cad.maker",
                                timeout=ACT_TIMEOUT)
            cc = (b or {}).get("cadCase") if isinstance(b, dict) else None
            print(f"   CAD limit release #{kz_case} -> {st} in {dt:.1f}s")
            check(f"#303 case #{kz_case} (null) releases its limits under the sanction of record #{REROUTE_DECISION}",
                  st == 200 and isinstance(cc, dict) and cc.get("status") == "LIMIT_RELEASED", (st, b))
            d = detail_of(audit(base, "CAD_LIMIT_RELEASE", WITHDRAWN_REF), kz_case)
            check(f"#303 CAD_LIMIT_RELEASE of case #{kz_case} names no superseded decision (decisionId null, not #14)",
                  isinstance(d, dict) and "decisionId" in d and d["decisionId"] is None, d)
        st, b, cc = open_case(WITHDRAWN_REF)
        check(f"#303 a case opened on {WITHDRAWN_REF} after #{REROUTE_DECISION} is approved records"
              f" decisionId #{REROUTE_DECISION}",
              st == 200 and isinstance(cc, dict) and cc.get("decisionId", "<absent>") == REROUTE_DECISION, (st, b))

        # 7b. a case opened for a sanction a later re-route SUPERSEDED cannot release limits under the new one
        if fixture is not None:
            def sup_open_state():
                st_, v_, _, _ = call(base, "GET", f"/api/cad/cases/{SUP_OPEN}", timeout=60)
                c_ = (v_ or {}).get("cadCase") if isinstance(v_, dict) else None
                its = sorted(((i.get("id"), i.get("status"), i.get("updatedBy"), i.get("docRef"))
                              for i in ((v_ or {}).get("items") or [])), key=lambda t: t[0]) if isinstance(v_, dict) else []
                devs = (v_ or {}).get("deviations") if isinstance(v_, dict) else None
                return st_, c_, its, devs

            def refused_superseded(st_, b_, current):
                m = json.dumps(b_)
                return (st_ == 409 and "CAD_CASE_SUPERSEDED" in m and f"#{SUP_OLD}" in m and f"#{current}" in m)

            # #403 (a): the re-route #921 is still PENDING — the case's sanction #920 is no longer the current decision
            st0, c0, items0, devs0 = sup_open_state()
            check(f"#403 setup: case #{SUP_OPEN} is CHECKLIST for decision #{SUP_OLD}, every item complied",
                  st0 == 200 and isinstance(c0, dict) and c0.get("status") == "CHECKLIST"
                  and c0.get("decisionId") == SUP_OLD and items0 and all(t[1] == "COMPLIED" for t in items0),
                  (st0, c0, items0))
            st, b, _, _ = call(base, "POST", f"/api/cad/cases/{SUP_OPEN}/complete", None, "cad.maker",
                               timeout=ACT_TIMEOUT)
            print(f"   CAD complete #{SUP_OPEN} (opened for #{SUP_OLD}; #{SUP_NEW} pending) -> {st}")
            check(f"#403 complete of case #{SUP_OPEN} while re-route #{SUP_NEW} is pending: 409 CAD_CASE_SUPERSEDED"
                  f" naming #{SUP_OLD} and #{SUP_NEW}", refused_superseded(st, b, SUP_NEW), (st, b))
            decide_approve(SUP_REF, SUP_NEW)
            # #403 (b): the re-route is now the sanction of record — every state-moving write on the case is refused
            st, b, _, _ = call(base, "POST", f"/api/cad/cases/{SUP_OPEN}/complete", None, "cad.maker",
                               timeout=ACT_TIMEOUT)
            check(f"#403 complete of case #{SUP_OPEN} after #{SUP_NEW} is approved: 409 CAD_CASE_SUPERSEDED naming both",
                  refused_superseded(st, b, SUP_NEW), (st, b))
            item0 = items0[0][0] if items0 else None
            st, b, _, _ = call(base, "POST", f"/api/cad/items/{item0}", {"status": "PENDING", "docRef": "DMS-SUP"},
                               "cad.officer", timeout=60)
            check(f"#403 an item update on case #{SUP_OPEN} is 409 CAD_CASE_SUPERSEDED", refused_superseded(st, b, SUP_NEW),
                  (st, b))
            st, b, _, _ = call(base, "POST", f"/api/cad/items/{item0}/deviation",
                               {"type": "WAIVER", "reason": "superseded-case probe"}, "cad.officer", timeout=60)
            check(f"#403 raising a deviation on case #{SUP_OPEN} is 409 CAD_CASE_SUPERSEDED",
                  refused_superseded(st, b, SUP_NEW), (st, b))
            for approve in (True, False):
                st, b, _, _ = call(base, "POST", f"/api/cad/deviations/{SUP_DEV}/decision",
                                   {"approve": approve, "comment": "superseded-case probe"}, "cad.checker", timeout=60)
                check(f"#403 {'approving' if approve else 'rejecting'} deviation #{SUP_DEV} on case #{SUP_OPEN} (by a"
                      f" different actor) is 409 CAD_CASE_SUPERSEDED naming #{SUP_OLD} and #{SUP_NEW}",
                      refused_superseded(st, b, SUP_NEW), (st, b))
            st1, c1, items1, devs1 = sup_open_state()
            check(f"#403 the refusals wrote nothing: case #{SUP_OPEN} still CHECKLIST for #{SUP_OLD}, its items and"
                  " deviations byte-identical — and its read stays open (200)",
                  st1 == 200 and isinstance(c1, dict) and c1.get("status") == "CHECKLIST"
                  and c1.get("decisionId") == SUP_OLD and items1 == items0 and devs1 == devs0
                  and c1.get("updatedAt") == (c0 or {}).get("updatedAt"), (c0, c1, items0, items1, devs1))
            check(f"#403 no CAD_COMPLETED line names case #{SUP_OPEN}",
                  detail_of(audit(base, "CAD_COMPLETED", SUP_REF), SUP_OPEN) is None, audit(base, "CAD_COMPLETED", SUP_REF))
            st, b, _, dt = call(base, "POST", f"/api/cad/cases/{SUP_CASE}/limit-release", release_body, "cad.maker",
                                timeout=ACT_TIMEOUT)
            msg = json.dumps(b)
            print(f"   CAD limit release #{SUP_CASE} (opened for #{SUP_OLD}, sanction now #{SUP_NEW}) -> {st}")
            check(f"#303 case #{SUP_CASE}, opened for #{SUP_OLD} and superseded by #{SUP_NEW}: limit release is a 409"
                  " CAD_CASE_SUPERSEDED naming both decisions",
                  st == 409 and "CAD_CASE_SUPERSEDED" in msg and f"#{SUP_OLD}" in msg and f"#{SUP_NEW}" in msg,
                  (st, b))
            st, v, _, _ = call(base, "GET", f"/api/cad/cases/{SUP_CASE}", timeout=60)
            one = (v or {}).get("cadCase") if isinstance(v, dict) else None
            check(f"#303 the refused release recorded nothing: case #{SUP_CASE} still COMPLETED, decisionId #{SUP_OLD}",
                  st == 200 and isinstance(one, dict) and one.get("status") == "COMPLETED"
                  and one.get("decisionId", "<absent>") == SUP_OLD, (st, v))
            check(f"#303 no CAD_LIMIT_RELEASE line names case #{SUP_CASE}",
                  detail_of(audit(base, "CAD_LIMIT_RELEASE", SUP_REF), SUP_CASE) is None,
                  audit(base, "CAD_LIMIT_RELEASE", SUP_REF))
            st, b, cc = open_case(SUP_REF)
            check(f"#303 a fresh case on {SUP_REF} records the sanction of record #{SUP_NEW}",
                  st == 200 and isinstance(cc, dict) and cc.get("decisionId", "<absent>") == SUP_NEW, (st, b))
    finally:
        if svc is not None:
            svc.stop()
        orig.shutdown()
        orig.server_close()
        wf.shutdown()
        wf.server_close()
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
