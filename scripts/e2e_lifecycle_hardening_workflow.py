#!/usr/bin/env python3
"""e2e_lifecycle_hardening_workflow — the workflow engine's evidence path, hardened (lifecycle review, unit WF).

Standalone: boots a PRIVATE config-service and two PRIVATE workflow-services (catch-up NOT_RECORDED and OFF) on
OS-assigned free ports, each on a fresh data dir, with one in-process python stub standing in for every owner the
evidence path re-reads (origination, decision, risk, counterparty) and proxying config-service's reads (so the
assignment masters can be made slow). Nothing on the shared stack is touched.

What it pins (each assertion fails on the pre-fix engine):
  #8   a superseded cycle's CAD completion is STALE_EVIDENCE and closes nothing; APPROVAL is never retired
       NOT_RECORDED (it closes only through DECIDED evidence or the gate) — both catch-up modes;
  #108 a human send-back to DOCUMENTATION is rework inside the SAME approval: its CAD case stays current, so
       the case's later limit release is EVIDENCED (only an APPROVAL re-arm supersedes the decision cycle);
  #9   a BLOCKED target, or a BLOCKED stage a REFER / re-route would re-arm, refuses the act 409 STAGE_BLOCKED
       (stamped WORKFLOW_EVIDENCE_REFUSED) and the hold and its reason survive;
  #10  NOT_RECORDED retires only a gap with NO record; a refused (self-confirmed) spread leaves the stage open
       and the catch-up stops there;
  #11  a non-attributable act on its own stage reports EVIDENCE_NOT_ATTRIBUTABLE (not ALREADY_EVIDENCED) and
       stamps WORKFLOW_EVIDENCE_NOT_APPLIED once;
  #12/#26 no HTTP call while the evidence write transaction is open: a slow ASSIGNMENT_POOL master neither
       blocks another deal's read nor stretches the act past the master client's bounded timeouts;
  #13  an owner outage (502) writes nothing, not even the instance;
  #14  a catch-up stage row closes on behalf of the stage's own attributed human; enteredAt <= completedAt;
  #15  decidedBy COMMITTEE on a SINGLE_SIGNATORY row is not a person (fetchAct and catch-up);
  #16  the kind gate runs first (a human posting an unknown act is 403); a non-object body is 400, not 500;
  #17  a human send-back withdraws the open STAGE_ rows of every stage it re-arms;
  #18  a live gate is LIVE_GATE with its tally even with no DEC: row; a reconcile re-run reports stale 0;
  #21  an ended lifecycle's stage SLA is CLOSED (no due date, never breached) and the SLA sweep skips it;
  #22  tracking.owner.gate carries approvals and dissents beside votesCast.

Open items 302-305 (unit WF):
  #302 no HTTP call inside ANY engine / task transaction: with ASSIGNMENT_POOL hanging, every write path that
       reads the masters (advance, record, send-back, gate open, gate vote, the auto-movement sweep, task create /
       fan-out / claim / assign / complete / send-back / withdraw, queue and another's inbox) answers within the
       master client's bound while ANOTHER deal's read is served sub-second; unblock and the SLA sweep read no
       master at all; with a healthy config the pinned snapshot is what assigns (the rows are routed, not empty);
  #303 a CAD act binds to its case's decisionId: a case opened (late) for a superseded decision is STALE however
       its createdAt falls, a case for the decision of record is current (also when this very act's catch-up closes
       APPROVAL, and when the committee gate closed APPROVAL), and a case's act reads its OWN audit line;
  #304 the system-mirror close with stagesThrough closes an engine-minted STAGE row (evidence switched off, so
       nothing else can), on behalf of the named human, leaving the stage itself untouched; a person is 403;
  #305 the evidence request has a total deadline (helix.workflow.evidence.deadline-ms): a slow-but-answering owner
       that pushes it past the deadline is 502 EVIDENCE_DEADLINE with NOTHING written; under it the act applies.

Owner decision 2026-12-03 (WD): the Workflow Tracker's process-level Withdraw case follows the deal withdrawal's
owner rule. On the NR engine (defaults: helix.workflow.withdraw.owner-only ON, no override role) a SYSTEM principal is
refused by kind; a WORKFLOW_ADVANCE holder who is not the stub counterparty's RM of record, and an RM head, are 403
naming the owner and the REASSIGN remedy; counterparty-service or origination unreadable is 502 (fail closed); no deal
of record, or an unknown counterparty, is 404; no RM of record is 403 ("an RM head assigns an owner first"); every
refusal writes nothing; the owner's withdrawal lands while its counterparty read is SLOW without another deal's read
waiting (the owner is read before the write transaction); the rule follows rmId as it stands at each withdrawal (old
owner refused after a reassignment, new owner admitted). On the OFF engine (override-roles=RM_HEAD) a holder withdraws
a deal it does not own without the owner being read (trail: OVERRIDE_ROLE). The #302r withdraw probe's stub deal names
its withdrawer as the RM of record.

Open items 406-407 (unit COMMON), on two more private engines with a long directory TTL (600 s) so that only an
invalidate can make the directory re-read; the stub can take config-service's RBAC reads (ACTOR_ROLE, ACTION_ROLE,
GOVERNANCE_POSTURE) DOWN after they were read once:
  #406 helix.rbac.invalidate-keeps-stale (opt-in, default false). An unknown actor on the requireRole path makes the
       engine re-read the directory once; that re-read EXPIRES the snapshot and never drops it, at either setting
       (code review: one unknown name used to DROP the directory at the default, so during an outage every later
       actor, legitimate ones included, was refused by the fail-closed posture). During the outage the failed
       refresh serves the stale copy: the unknown actor is refused by its missing role (not by the posture) and a
       later KNOWN actor is still served (200). The flag governs the operator's explicit cache invalidate: at the
       DEFAULT it drops the directory (the known actor is then 403 FAIL-CLOSED); ON, it only expires it. The
       posture view reports the setting, and with config-service back an invalidate still forces the refresh (a
       revoked role is refused at once);
  #407 helix.workflow.evidence.reconcile-roles (opt-in, default empty = any named X-Actor). Unset: an actor with no
       role reconciles (200). Set: a caller without one of the roles is 403 RECONCILE_ROLE_REQUIRED naming them, a
       holder reconciles (200), and a directory outage fails CLOSED (403) for the holder too.

Minor 501 (unit MINORS), on one more private engine at the DEFAULTS with a SHORT directory TTL (3 s), the #406 pair
retired first: the posture view's directoryServedStale is true while a lapsed TTL serves the stale snapshot during
an outage — still true after an unknown actor's re-read, which expires the snapshot and never drops it — and FALSE
once an explicit cache invalidate has DROPPED the snapshot at the default and the re-read failed (no directory is
served then; every actor is decided by the fail-closed posture alone). Pre-fix it stayed true.

Jars: WF_JAR (default <repo>/workflow-service/target/workflow-service.jar) and CONFIG_JAR (default
<repo>/config-service/target/config-service.jar).
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF_JAR = os.environ.get("WF_JAR", os.path.join(ROOT, "workflow-service", "target", "workflow-service.jar"))
CONFIG_JAR = os.environ.get("CONFIG_JAR", os.path.join(ROOT, "config-service", "target", "config-service.jar"))
SUITE = "e2e_lifecycle_hardening_workflow"
ONLY = os.environ.get("WF_HARDENING_ONLY", "")   # "302dir": run that section alone (pre-fix comparison)
SUF = str(int(time.time()))[-6:]

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS", name)
    else:
        FAIL += 1
        print("  FAIL", name, "::", str(detail)[:900])


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ------------------------------------------------------------------ the owners' stub (in-process)
STATE = {"apps": {}, "versions": {}, "history": {}, "cad": {}, "audit": {}, "risk": {}, "cp": {},
         "fail": [], "slowPool": 0, "slowRole": 0, "delay": [], "packs": {},
         "rbacDown": False, "actorRoles": {}, "rbacHits": 0}
# #406 / #407: config-service's RBAC reads the stub can take DOWN (503), and an ACTOR_ROLE overlay it serves on top of
# the private config-service's seeded directory (recordKey -> roles).
RBAC_READS = ("/api/masters/ACTOR_ROLE", "/api/masters/ACTION_ROLE", "/api/masters/GOVERNANCE_POSTURE")
LOCK = threading.Lock()
CONFIG_BASE = None


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj=None, raw=None):
        b = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        q = parse_qs(u.query)
        with LOCK:
            fails = list(STATE["fail"])
            slow = STATE["slowPool"]
            slow_role = STATE["slowRole"]
            delays = list(STATE["delay"])
            packs = dict(STATE["packs"])
            rbac_down = STATE["rbacDown"]
            overlay = dict(STATE["actorRoles"])
            if p in RBAC_READS:
                STATE["rbacHits"] += 1
        if p in RBAC_READS and rbac_down:                  # config-service down for the directory (#406 / #407)
            return self.send(503, {"message": "stub: config-service unreachable for " + p})
        for f in fails:
            if re.search(f, p):
                return self.send(500, {"message": "stub outage on " + p})
        for rx, secs in delays:          # a slow but ANSWERING owner (#305)
            if re.search(rx, p):
                time.sleep(secs)
        jur = q.get("jurisdiction", [""])[0]
        if p == "/api/rulepacks" and jur in packs:          # a probe lifecycle (#302 / #304)
            return self.send(200, packs[jur])
        if p == "/api/rulepacks/history" and jur in packs:
            return self.send(200, [])
        if p.startswith("/api/masters/") or p.startswith("/api/rulepacks") or p.startswith("/api/governance") \
                or p.startswith("/api/users") or p.startswith("/api/jurisdictions"):
            if "ASSIGNMENT_POOL" in p and slow:
                time.sleep(slow)
            if "ACTOR_ROLE" in p and slow_role:       # the RBAC directory hangs (#302 residue)
                time.sleep(slow_role)
            try:
                with urllib.request.urlopen(CONFIG_BASE + self.path, timeout=30) as r:
                    body = r.read()
                    if p == "/api/masters/ACTOR_ROLE" and overlay and r.status == 200:
                        recs = [x for x in json.loads(body) if x.get("recordKey") not in overlay]
                        recs += [{"recordKey": k, "payload": {"roles": v}, "status": "ACTIVE"}
                                 for k, v in overlay.items()]
                        body = json.dumps(recs).encode()
                    return self.send(r.status, raw=body)
            except urllib.error.HTTPError as e:
                return self.send(e.code, raw=e.read())
            except Exception as e:  # broken pipe after a client timeout, etc.
                try:
                    return self.send(502, {"message": str(e)})
                except Exception:
                    return None
        with LOCK:
            m = re.fullmatch(r"/api/applications/([^/]+)", p)
            if m:
                a = STATE["apps"].get(m.group(1))
                return self.send(200, a) if a else self.send(404, {"message": "no application " + m.group(1)})
            m = re.fullmatch(r"/api/applications/([^/]+)/analysis", p)
            if m:
                return self.send(200, {"periods": []}) if m.group(1) in STATE["apps"] \
                    else self.send(404, {"message": "no app"})
            m = re.fullmatch(r"/api/applications/([^/]+)/spread/versions", p)
            if m:
                if m.group(1) not in STATE["apps"]:
                    return self.send(404, {"message": "no app"})
                return self.send(200, STATE["versions"].get(m.group(1), []))
            m = re.fullmatch(r"/api/decisions/([^/]+)/history", p)
            if m:
                return self.send(200, STATE["history"].get(m.group(1), []))
            if p == "/api/cad/cases":
                return self.send(200, STATE["cad"].get(q.get("applicationRef", [""])[0], []))
            if p == "/api/audit/subject":
                return self.send(200, STATE["audit"].get(q.get("id", [""])[0], []))
            m = re.fullmatch(r"/api/risk/([^/]+)", p)
            if m:
                r = STATE["risk"].get(m.group(1))
                return self.send(200, r) if r else self.send(404, {"message": "no risk"})
            m = re.fullmatch(r"/api/counterparties/(\d+)", p)
            if m:
                c = STATE["cp"].get(m.group(1))
                return self.send(200, c) if c else self.send(404, {"message": "no cp"})
        return self.send(404, {"message": "stub: no GET " + p})


def stub(**kw):
    with LOCK:
        for k, v in kw.items():
            if k in ("fail", "slowPool", "slowRole", "delay", "rbacDown"):
                STATE[k] = v
            else:
                STATE[k].update(v)


# ------------------------------------------------------------------ HTTP helpers
def call(base, method, path, body=None, actor=None, raw=None, timeout=60):
    data = raw.encode() if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            t = r.read().decode()
            return r.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try:
            return e.code, json.loads(t)
        except Exception:
            return e.code, t


DEC = "system.decision-service"
ORIG = "system.origination-service"


def ev(base, ref, act, eref, actor=DEC):
    return call(base, "POST", f"/api/workflow/instances/{ref}/evidence", {"act": act, "evidenceRef": eref}, actor)


def view(base, ref):
    st, v = call(base, "GET", f"/api/workflow/instances/{ref}")
    return v if st == 200 else None


def by_role(v, role):
    for s in v["stages"]:
        if s.get("lifecycleRole") == role:
            return s
    return None


def audit_of(base, ref):
    st, a = call(base, "GET", f"/api/audit/subject?type=WorkflowInstance&id={ref}")
    return a if st == 200 and isinstance(a, list) else []


def count_events(base, ref, et):
    return sum(1 for e in audit_of(base, ref) if e.get("eventType") == et)


def tasks_of(base, ref):
    st, t = call(base, "GET", f"/api/tasks/subject?type=WorkflowInstance&ref={ref}", actor="engine.workflow")
    return t if st == 200 and isinstance(t, list) else []


def msg(b):
    return b.get("message", "") if isinstance(b, dict) else str(b)


def app(ref, status="PENDING_APPROVAL", **kw):
    a = {"reference": ref, "applicationReference": ref, "status": status, "jurisdiction": "IN-RBI",
         "segment": "MID_CORPORATE", "counterpartyId": 7}
    a.update(kw)
    return a


def dec(i, status, outcome=None, routed_by="credit.ops", decided_by=None, created="2026-11-06T09:00:00Z",
        decided=None, mode="SINGLE_SIGNATORY", committee=False):
    return {"id": i, "status": status, "outcome": outcome, "routedBy": routed_by, "decidedBy": decided_by,
            "createdAt": created, "decidedAt": decided, "decisionMode": mode, "committeeMode": committee}


def good(ref, confirmer="credit.officer"):
    stub(apps={ref: app(ref)},
         cp={"7": {"id": 7, "kycStatus": "VERIFIED", "verifiedBy": "compliance.officer",
                   "verifiedAt": "2026-11-01T09:00:00Z"}},
         versions={ref: [{"versionNo": 1, "createdBy": "analyst.user", "createdAt": "2026-11-02T09:00:00Z",
                          "confirmedBy": confirmer, "confirmedAt": "2026-11-03T09:00:00Z"}]},
         risk={ref: {"rating": {"id": 5, "confirmed": True, "confirmedBy": "credit.officer",
                                "confirmedAt": "2026-11-04T09:00:00Z"},
                     "capital": {"id": 9, "createdAt": "2026-11-05T09:00:00Z"}}},
         history={ref: [dec(1, "PENDING_APPROVAL")]})


APPROVED_1 = dec(1, "DECIDED", "APPROVE", decided_by="credit.officer", decided="2026-11-07T08:00:00Z")


# ------------------------------------------------------------------ boot
PROCS = []


def boot(name, jar, port, data, env_extra, args=()):
    env = dict(os.environ)
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": data})
    env.update(env_extra)
    log = open(os.path.join(data, name + ".log"), "w")
    p = subprocess.Popen(["java", "-Xmx384m", "-XX:+UseSerialGC", "-jar", jar, *args], env=env, stdout=log,
                         stderr=subprocess.STDOUT)
    PROCS.append(p)
    return p


def retire(p):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=30)
        except Exception:
            p.kill()


def wait_health(port, secs=180):
    t0 = time.time()
    while time.time() - t0 < secs:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/actuator/health", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


# ------------------------------------------------------------------ open items 406-407 (unit COMMON)
K406 = f"wf406.known.{SUF}"      # holds CREDIT_OFFICER (a WORKFLOW_ADVANCE role) through the stub's overlay
G406 = f"wf406.ghost.{SUF}"      # the directory holds no record for it: requireRole expires the snapshot and re-reads
H407 = f"wf407.head.{SUF}"       # holds CREDIT_HEAD: the reconcile role the gated engine is configured with
O407 = f"wf407.officer.{SUF}"    # a named actor holding CREDIT_OFFICER only
RECONCILE_ROLE = "CREDIT_HEAD"
LONG_TTL = ["--helix.rbac.cache-ttl-seconds=600"]   # only an invalidate makes the directory re-read


def blk(base, ref, actor, stage="S5"):
    return call(base, "POST", f"/api/workflow/instances/{ref}/stages/{stage}/block",
                {"reason": "#406 directory probe"}, actor)


def unblk(base, ref, actor, stage="S5"):
    return call(base, "POST", f"/api/workflow/instances/{ref}/stages/{stage}/unblock", None, actor)


def posture(base):
    st, p = call(base, "GET", "/api/governance/rbac/posture")
    return p if st == 200 and isinstance(p, dict) else {}


def reconcile(base, ref, actor):
    return call(base, "POST", f"/api/workflow/evidence/reconcile?ref={ref}", {}, actor)


def fail_closed_posture(st, b):
    return st == 403 and "FAIL-CLOSED" in msg(b).upper()


def role_refusal(st, b):
    return st == 403 and "does not hold a role" in msg(b) and "FAIL-CLOSED" not in msg(b).upper()


def must_invalidate(base):
    st, b = call(base, "POST", "/api/governance/rbac/cache/invalidate", None, "config.admin")
    check(f"cache invalidate on {base}", st == 200 and (b or {}).get("invalidated") is True, f"{st} {b}")


def run406(DEF, KS):
    """DEF: shipped defaults (+ reconcile-roles set, #407); KS: helix.rbac.invalidate-keeps-stale=true."""
    print("== #406 an unknown actor's re-read during a config outage: the directory across the invalidate ==")
    stub(actorRoles={K406: ["CREDIT_OFFICER"], H407: [RECONCILE_ROLE], O407: ["CREDIT_OFFICER"]}, rbacDown=False)
    refs = {}
    for name, base in (("default", DEF), ("keeps-stale", KS)):
        r = f"HX406{name[0].upper()}-{SUF}"
        refs[name] = r
        st, b = materialise(base, r)
        check(f"#406 setup ({name}): the probe deal's lifecycle materialises", st == 200, f"{st} {b}")
        st, b = blk(base, r, K406)
        check(f"#406 setup ({name}): {K406} blocks S5 with config-service healthy (the directory's one read)",
              st == 200 and (b or {}).get("status") == "BLOCKED", f"{st} {str(b)[:300]}")
    pd, pk = posture(DEF), posture(KS)
    check("#406 the posture view reports the owner's setting: invalidateKeepsStale false at the default",
          pd.get("invalidateKeepsStale") is False, str(pd))
    check("#406 ...and true where helix.rbac.invalidate-keeps-stale=true", pk.get("invalidateKeepsStale") is True,
          str(pk))
    check("#406 both engines read the governed FAIL-CLOSED posture with the directory (source MASTER)",
          pd.get("failClosed") is True and pk.get("failClosed") is True and pd.get("source") == "MASTER"
          and pk.get("source") == "MASTER", f"{pd} {pk}")

    stub(rbacDown=True)               # config-service goes DOWN for the directory after that first read
    for name, base in (("default", DEF), ("keeps-stale", KS)):
        st, b = unblk(base, refs[name], K406)
        check(f"#406 control ({name}): during the outage, before any invalidate, {K406} is served from the cached"
              " snapshot (the TTL is long) -> unblock 200", st == 200 and (b or {}).get("status") != "BLOCKED",
              f"{st} {str(b)[:300]}")

    with LOCK:
        h0 = STATE["rbacHits"]
    st, b = blk(DEF, refs["default"], G406)
    with LOCK:
        h1 = STATE["rbacHits"]
    check("#406 default: the unknown actor's re-read finds config-service down; it EXPIRED the snapshot (never"
          " dropped it), so the actor is refused by its missing role in the stale directory (403 'does not hold a"
          " role'), not by the posture", role_refusal(st, b), f"{st} {str(b)[:300]}")
    check("#406 default: ...the re-read was attempted (the stub saw it)", h1 > h0, f"{h0} -> {h1}")
    st, b = blk(DEF, refs["default"], K406)
    check("#406 default: one unknown name no longer empties the directory - the LATER known actor is still served"
          " from the stale snapshot -> block 200 (pre-fix: 403 FAIL-CLOSED for every later actor)",
          st == 200 and (b or {}).get("status") == "BLOCKED", f"{st} {str(b)[:300]}")
    must_invalidate(DEF)              # the operator's explicit invalidate, during the outage
    st, b = blk(DEF, refs["default"], K406)
    check("#406 default: an explicit cache invalidate during the outage still DROPS the directory (the owner's"
          " flag at its default), so the known actor is left to the posture -> 403 FAIL-CLOSED",
          fail_closed_posture(st, b), f"{st} {str(b)[:300]}")

    with LOCK:
        h0 = STATE["rbacHits"]
    st, b = blk(KS, refs["keeps-stale"], G406)
    with LOCK:
        h1 = STATE["rbacHits"]
    check("#406 keeps-stale: the unknown actor is STILL refused, by its missing role in the stale directory"
          " (403 'does not hold a role'), not waved through", role_refusal(st, b), f"{st} {str(b)[:300]}")
    check("#406 keeps-stale: ...the invalidate EXPIRED the snapshot, so it still forced a refresh (the stub saw"
          " the attempt)", h1 > h0, f"{h0} -> {h1}")
    st, b = blk(KS, refs["keeps-stale"], K406)
    check("#406 keeps-stale: the failed refresh keeps serving the stale snapshot, so the LATER known actor is"
          " still served -> block 200", st == 200 and (b or {}).get("status") == "BLOCKED", f"{st} {str(b)[:300]}")
    pk = posture(KS)
    check("#406 keeps-stale: the posture view shows the directory is being served STALE (refresh failed)",
          pk.get("directoryServedStale") is True and pk.get("invalidateKeepsStale") is True, str(pk))
    st, b = blk(KS, refs["keeps-stale"], G406, stage="S4")
    check("#406 keeps-stale: the unknown actor stays refused on a second try (403 by role)", role_refusal(st, b),
          f"{st} {str(b)[:300]}")
    return refs


def run407(DEF, KS, refs):
    """DEF carries helix.workflow.evidence.reconcile-roles=CREDIT_HEAD; KS leaves it unset (the default)."""
    print("== #407 helix.workflow.evidence.reconcile-roles: the reconcile caller's role (opt-in) ==")
    stub(rbacDown=False)
    st, b = reconcile(KS, refs["keeps-stale"], G406)
    check("#407 OFF (default): an actor the directory holds no record for runs the reconcile (200), as today",
          st == 200 and (b or {}).get("requestedBy") == G406, f"{st} {str(b)[:300]}")
    st, b = reconcile(KS, refs["keeps-stale"], O407)
    check("#407 OFF: ...and so does a named officer (200)", st == 200, f"{st} {str(b)[:300]}")
    st, b = reconcile(KS, refs["keeps-stale"], None)
    check("#407 OFF: an unnamed caller is still 400", st == 400, f"{st} {str(b)[:300]}")

    must_invalidate(DEF)
    st, b = reconcile(DEF, refs["default"], O407)
    check(f"#407 ON: a named actor without {RECONCILE_ROLE} is 403 RECONCILE_ROLE_REQUIRED naming the role",
          st == 403 and "RECONCILE_ROLE_REQUIRED" in msg(b) and RECONCILE_ROLE in msg(b), f"{st} {str(b)[:300]}")
    st, b = reconcile(DEF, refs["default"], G406)
    check("#407 ON: an actor the directory holds no record for is 403 too", st == 403
          and "RECONCILE_ROLE_REQUIRED" in msg(b), f"{st} {str(b)[:300]}")
    st, b = reconcile(DEF, refs["default"], H407)
    check(f"#407 ON: a {RECONCILE_ROLE} holder runs the reconcile (200)",
          st == 200 and (b or {}).get("requestedBy") == H407, f"{st} {str(b)[:300]}")
    st, b = reconcile(DEF, refs["default"], None)
    check("#407 ON: an unnamed caller is 400 (named X-Actor first)", st == 400, f"{st} {str(b)[:300]}")

    stub(rbacDown=True)
    must_invalidate(DEF)
    st, b = reconcile(DEF, refs["default"], H407)
    check(f"#407 ON + directory outage: the gate fails CLOSED even for the {RECONCILE_ROLE} holder (403 by the"
          " FAIL-CLOSED posture)", fail_closed_posture(st, b), f"{st} {str(b)[:300]}")
    stub(rbacDown=False)
    st, b = reconcile(DEF, refs["default"], H407)
    check("#407 ON: config-service back -> the holder reconciles again (200)", st == 200, f"{st} {str(b)[:300]}")


def run406_recovery(DEF, KS, refs):
    print("== #406 config-service back: an invalidate still forces the refresh under keeps-stale ==")
    stub(rbacDown=False, actorRoles={K406: []})        # K406's role REVOKED in the directory
    must_invalidate(KS)
    st, b = unblk(KS, refs["keeps-stale"], K406)
    check("#406 keeps-stale: with config-service reachable an invalidate re-reads at once, so the REVOKED role is"
          " refused despite the 600 s TTL (403 by role)", role_refusal(st, b), f"{st} {str(b)[:300]}")
    pk = posture(KS)
    check("#406 keeps-stale: ...and the directory is no longer served stale", pk.get("directoryServedStale") is False,
          str(pk))
    stub(actorRoles={K406: ["CREDIT_OFFICER"]})
    must_invalidate(KS)
    st, b = unblk(KS, refs["keeps-stale"], K406)
    check("#406 keeps-stale: role restored + invalidate -> the known actor unblocks (200)", st == 200,
          f"{st} {str(b)[:300]}")
    st, b = blk(DEF, refs["default"], K406)
    check("#406 default: config-service back -> the known actor is served again (200)",
          st == 200 and (b or {}).get("status") == "BLOCKED", f"{st} {str(b)[:300]}")


def boot406(work, up, quiet):
    """Boot the #406 / #407 pair. Returns (DEF, KS) bases."""
    d, k = free_port(), free_port()
    for n in ("wf-def406", "wf-ks406"):
        os.makedirs(os.path.join(work, n), exist_ok=True)
    boot("wf-def406", WF_JAR, d, os.path.join(work, "wf-def406"), dict(up),
         quiet + LONG_TTL + [f"--helix.workflow.evidence.reconcile-roles={RECONCILE_ROLE}"])
    boot("wf-ks406", WF_JAR, k, os.path.join(work, "wf-ks406"), dict(up),
         quiet + LONG_TTL + ["--helix.rbac.invalidate-keeps-stale=true"])
    if not (wait_health(d) and wait_health(k)):
        print(f"== {SUITE}: a #406 workflow-service did not start (logs under {work}) ==")
        sys.exit(1)
    return f"http://127.0.0.1:{d}", f"http://127.0.0.1:{k}"


def run406_all(DEF, KS):
    refs = run406(DEF, KS)
    run407(DEF, KS, refs)
    run406_recovery(DEF, KS, refs)


# ------------------------------------------------------------------ minor 501 (unit MINORS)
K501 = f"wf501.known.{SUF}"      # holds CREDIT_OFFICER through the stub's overlay
G501 = f"wf501.ghost.{SUF}"      # no record: its requireRole EXPIRES the snapshot (never drops it) + re-reads
SHORT_TTL = ["--helix.rbac.cache-ttl-seconds=3"]   # the TTL lapses inside the outage


def boot501(work, up, quiet):
    port = free_port()
    os.makedirs(os.path.join(work, "wf-ttl501"), exist_ok=True)
    boot("wf-ttl501", WF_JAR, port, os.path.join(work, "wf-ttl501"), dict(up), quiet + SHORT_TTL)
    if not wait_health(port):
        print(f"== {SUITE}: the #501 workflow-service did not start (logs under {work}) ==")
        sys.exit(1)
    return f"http://127.0.0.1:{port}"


def run501(B):
    print("== #501 directoryServedStale says what is served: true for a stale snapshot, false once none is left ==")
    stub(actorRoles={K501: ["CREDIT_OFFICER"]}, rbacDown=False)
    ref = f"HX501-{SUF}"
    st, b = materialise(B, ref)
    check("#501 setup: the probe deal's lifecycle materialises", st == 200, f"{st} {b}")
    st, b = blk(B, ref, K501)
    check(f"#501 setup: {K501} blocks S5 with config-service healthy (the directory's first read)",
          st == 200 and (b or {}).get("status") == "BLOCKED", f"{st} {str(b)[:300]}")
    p = posture(B)
    check("#501 healthy: the engine runs the DEFAULT (invalidateKeepsStale false) and serves a fresh directory "
          "(directoryServedStale false)", p.get("invalidateKeepsStale") is False
          and p.get("directoryServedStale") is False, str(p))

    stub(rbacDown=True)
    time.sleep(4.5)                    # the 3 s directory TTL lapses during the outage
    st, b = unblk(B, ref, K501)
    check(f"#501 lapsed TTL in the outage: the failed refresh serves the stale snapshot, so {K501} unblocks (200)",
          st == 200 and (b or {}).get("status") != "BLOCKED", f"{st} {str(b)[:300]}")
    p = posture(B)
    check("#501 ...and the posture view says so: directoryServedStale true (a stale directory IS being served)",
          p.get("directoryServedStale") is True, str(p))

    st, b = blk(B, ref, G501)
    check("#501 the unknown actor's re-read EXPIRES the snapshot (never drops it); the refresh fails and the stale "
          "directory refuses it by its missing role -> 403 by role, not FAIL-CLOSED", role_refusal(st, b),
          f"{st} {str(b)[:300]}")
    p = posture(B)
    check("#501 ...and the stale directory is still served: directoryServedStale true", p.get("directoryServedStale")
          is True, str(p))
    must_invalidate(B)                 # an explicit invalidate at the default DROPS the snapshot
    st, b = blk(B, ref, K501)
    check(f"#501 a later {K501}: 403 FAIL-CLOSED too - no directory is served any more (the posture alone decides)",
          fail_closed_posture(st, b), f"{st} {str(b)[:300]}")
    p = posture(B)
    check("#501 the posture view no longer claims a stale directory is served: directoryServedStale false once the "
          "snapshot is dropped and the re-read failed (pre-fix: still true)",
          p.get("directoryServedStale") is False and p.get("failClosed") is True, str(p))

    stub(rbacDown=False)
    st, b = blk(B, ref, K501)
    p = posture(B)
    check(f"#501 config-service back: a fresh read serves {K501} again (block 200) and directoryServedStale stays "
          "false", st == 200 and (b or {}).get("status") == "BLOCKED" and p.get("directoryServedStale") is False,
          f"{st} {str(b)[:300]} {p}")


class SectionDone(Exception):
    """WF_HARDENING_ONLY ran its one section."""


def main():
    global CONFIG_BASE
    for j in (WF_JAR, CONFIG_JAR):
        if not os.path.exists(j):
            print(f"== {SUITE}: missing jar {j} ==")
            sys.exit(1)
    work = tempfile.mkdtemp(prefix="lc-hardening-wf-")
    cp, sp, wn, wo, wd = free_port(), free_port(), free_port(), free_port(), free_port()
    for d in ("config", "wf-nr", "wf-off", "wf-dis"):
        os.makedirs(os.path.join(work, d))
    CONFIG_BASE = f"http://127.0.0.1:{cp}"
    srv = ThreadingHTTPServer(("127.0.0.1", sp), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    S = f"http://127.0.0.1:{sp}"
    try:
        boot("config", CONFIG_JAR, cp, os.path.join(work, "config"), {})
        if not wait_health(cp):
            print(f"== {SUITE}: config-service did not start ==")
            sys.exit(1)
        up = {"CONFIG_SERVICE_URL": S, "ORIGINATION_SERVICE_URL": S, "DECISION_SERVICE_URL": S,
              "RISK_SERVICE_URL": S, "COUNTERPARTY_SERVICE_URL": S}
        quiet = ["--helix.workflow.sla-sweep-cron=0 0 0 1 1 *",
                 "--helix.workflow.auto-movement.sweep-cron=0 0 0 1 1 *"]
        if ONLY == "406":             # the #406 / #407 sections alone (pre-fix comparison)
            stub(packs={PROBE_JUR: probe_pack(PROBE_JUR)})
            run406_all(*boot406(work, up, quiet))
            raise SectionDone()
        if ONLY == "501":             # the #501 section alone (pre-fix comparison)
            stub(packs={PROBE_JUR: probe_pack(PROBE_JUR)})
            run501(boot501(work, up, quiet))
            raise SectionDone()
        boot("wf-nr", WF_JAR, wn, os.path.join(work, "wf-nr"),
             dict(up, HELIX_WORKFLOW_EVIDENCE_CATCH_UP="NOT_RECORDED"), quiet)
        # The OFF engine carries a short evidence deadline (#305); its other acts answer well inside it. It also
        # carries an owner-only withdraw override role (WD); no other section withdraws on it.
        off = boot("wf-off", WF_JAR, wo, os.path.join(work, "wf-off"),
                   dict(up, HELIX_WORKFLOW_EVIDENCE_CATCH_UP="OFF"),
                   quiet + [f"--helix.workflow.evidence.deadline-ms={DEADLINE_MS}",
                            f"--helix.workflow.withdraw.override-roles={WD_OVERRIDE_ROLE}"])
        if not (wait_health(wn) and wait_health(wo)):
            print(f"== {SUITE}: a private workflow-service did not start (logs under {work}) ==")
            sys.exit(1)
        stub(packs={PROBE_JUR: probe_pack(PROBE_JUR), AUTO_JUR: probe_pack(AUTO_JUR, auto=True),
                    SPREAD_JUR: spread_pack(SPREAD_JUR)})
        NRB, OFFB = f"http://127.0.0.1:{wn}", f"http://127.0.0.1:{wo}"
        if ONLY == "302dir":          # a pre-fix comparison of the directory section alone
            run302dir(NRB)
            raise SectionDone()
        if ONLY == "wd":              # the owner-only workflow withdraw alone (pre-fix comparison)
            runwd(NRB, OFFB)
            raise SectionDone()
        run(NRB, OFFB)
        run302(NRB)
        run302dir(NRB)
        runwd(NRB, OFFB)
        run303(NRB, OFFB)
        run305(OFFB)
        # #304 needs an engine whose evidence path is switched OFF: the OFF engine is retired first (at most
        # three private JVMs at once).
        off.terminate()
        try:
            off.wait(timeout=30)
        except Exception:
            off.kill()
        boot("wf-dis", WF_JAR, wd, os.path.join(work, "wf-dis"),
             dict(up, HELIX_WORKFLOW_EVIDENCE_ENABLED="false"), quiet)
        if not wait_health(wd):
            print(f"== {SUITE}: the evidence-disabled workflow-service did not start (logs under {work}) ==")
            sys.exit(1)
        run304(f"http://127.0.0.1:{wd}")
        # #406 / #407 need two more engines: the NOT_RECORDED and evidence-disabled engines are retired first (at
        # most three private JVMs at once: config-service and the pair).
        for p in PROCS[1:]:
            retire(p)
        run406_all(*boot406(work, up, quiet))
        # #501 needs an engine at the defaults with a SHORT directory TTL: the #406 pair is retired first.
        for p in PROCS[1:]:
            retire(p)
        run501(boot501(work, up, quiet))
    except SectionDone:
        pass
    finally:
        for p in PROCS:
            p.terminate()
        for p in PROCS:
            try:
                p.wait(timeout=20)
            except Exception:
                p.kill()
        srv.shutdown()
        if FAIL == 0:
            shutil.rmtree(work, ignore_errors=True)
        else:
            print(f"  (logs kept under {work})")
    print(f"== {SUITE}: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


def superseded_cycle(base, ref):
    """APPROVE #1 -> CAD case 41 opened -> re-route #2 (re-arms APPROVAL + DOCUMENTATION) -> case 41 completed."""
    good(ref)
    ev(base, ref, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={ref: [APPROVED_1]})
    ev(base, ref, "CREDIT_DECISION_DECIDED", "decision:1")
    stub(cad={ref: [{"id": 41, "status": "IN_PROGRESS", "createdAt": "2026-11-07T10:00:00Z"}]})
    stub(history={ref: [APPROVED_1, dec(2, "PENDING_APPROVAL", created="2026-11-08T09:00:00Z")]})
    st_r, b_r = ev(base, ref, "CREDIT_DECISION_ROUTED", "decision:2")
    stub(cad={ref: [{"id": 41, "status": "COMPLETED", "createdAt": "2026-11-07T10:00:00Z"}]},
         audit={ref: [{"eventType": "CAD_COMPLETED", "occurredAt": "2026-11-09T09:00:00Z", "actor": "cad.checker"}]})
    return st_r, b_r, ev(base, ref, "CAD_COMPLETED", "cad:41")


def rework_same_approval(base, ref, release_at):
    """APPROVE #1 -> CAD case 41 completed (DOCUMENTATION closes) -> human send-back to DOCUMENTATION (rework
    inside the SAME approval: APPROVAL is not re-armed) -> case 41 releases limits with a line at release_at."""
    good(ref)
    ev(base, ref, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={ref: [APPROVED_1]})
    ev(base, ref, "CREDIT_DECISION_DECIDED", "decision:1")
    stub(cad={ref: [{"id": 41, "status": "COMPLETED", "createdAt": "2026-11-07T10:00:00Z"}]},
         audit={ref: [{"eventType": "CAD_COMPLETED", "occurredAt": "2026-11-08T09:00:00Z", "actor": "cad.checker"}]})
    st_c, b_c = ev(base, ref, "CAD_COMPLETED", "cad:41")
    dk = by_role(view(base, ref), "DOCUMENTATION")["stageKey"]
    st_s, b_s = call(base, "POST", f"/api/workflow/instances/{ref}/send-back",
                     {"toStageKey": dk, "note": "documentation deficiency found at booking"}, actor="credit.officer")
    stub(cad={ref: [{"id": 41, "status": "LIMIT_RELEASED", "createdAt": "2026-11-07T10:00:00Z"}]},
         audit={ref: [{"eventType": "CAD_COMPLETED", "occurredAt": "2026-11-08T09:00:00Z", "actor": "cad.checker"},
                      {"eventType": "CAD_LIMIT_RELEASE", "occurredAt": release_at, "actor": "cad.checker"}]})
    return (st_c, b_c), (st_s, b_s), ev(base, ref, "CAD_LIMIT_RELEASED", "cad:41")


def run(NR, OFF):
    print("== #8 a superseded cycle's CAD completion closes nothing; APPROVAL is never retired NOT_RECORDED ==")
    r = f"HX8N-{SUF}"
    st_r, b_r, (st, b) = superseded_cycle(NR, r)
    v = view(NR, r)
    appr, docs = by_role(v, "APPROVAL"), by_role(v, "DOCUMENTATION")
    check("#8 NR: the re-route itself is recorded", st_r == 200, f"{st_r} {b_r}")
    check("#8 NR: the old case's CAD_COMPLETED is STALE_EVIDENCE", st == 200 and b.get("outcome") == "STALE_EVIDENCE",
          f"{st} {b}")
    check("#8 NR: DOCUMENTATION is not closed by the superseded case", docs["status"] != "COMPLETE",
          f"{docs['status']} {docs.get('completionBasis')} {docs.get('evidenceRef')}")
    check("#8 NR: APPROVAL is not retired NOT_RECORDED while decision #2 is pending",
          appr["status"] not in ("SKIPPED", "COMPLETE") and appr.get("completionBasis") != "NOT_RECORDED",
          f"{appr['status']} {appr.get('completionBasis')}")
    check("#8 NR: the stale act is on the trail (WORKFLOW_EVIDENCE_STALE)",
          count_events(NR, r, "WORKFLOW_EVIDENCE_STALE") >= 1, "")
    r = f"HX8O-{SUF}"
    _, _, (st, b) = superseded_cycle(OFF, r)
    docs = by_role(view(OFF, r), "DOCUMENTATION")
    check("#8 OFF: the old case's CAD_COMPLETED is STALE_EVIDENCE", st == 200 and b.get("outcome") == "STALE_EVIDENCE",
          f"{st} {b}")
    check("#8 OFF: DOCUMENTATION is not closed by the superseded case", docs["status"] != "COMPLETE",
          f"{docs['status']} {docs.get('completionBasis')}")
    # APPROVAL never retired, catch-up path: decided by COMMITTEE on a single-signatory row, first act is the CAD one.
    r = f"HX15C-{SUF}"
    good(r)
    stub(history={r: [dec(1, "DECIDED", "APPROVE", decided_by="COMMITTEE", decided="2026-11-07T08:00:00Z")]},
         cad={r: [{"id": 3, "status": "COMPLETED", "createdAt": "2026-11-07T10:00:00Z"}]},
         audit={r: [{"eventType": "CAD_COMPLETED", "occurredAt": "2026-11-08T09:00:00Z", "actor": "cad.checker"}]})
    st, b = ev(NR, r, "CAD_COMPLETED", "cad:3")
    appr = by_role(view(NR, r), "APPROVAL") if st == 200 else {"status": "?"}
    check("#8/#15 NR: an APPROVAL behind a CAD act whose decider is not a person is neither closed nor retired",
          appr["status"] not in ("SKIPPED", "COMPLETE"), f"{st} {b} {appr.get('status')} {appr.get('completionBasis')}")

    print("== #108 a send-back to DOCUMENTATION is rework inside the same approval: its CAD case stays current ==")
    # The release line is stamped after the send-back (the send-back's re-arm is wall-clock now).
    # NOT_RECORDED only: with catch-up OFF the cursor waits at the first gap (PRICING), so DOCUMENTATION is
    # ahead of it and a send-back to it is (rightly) refused; the scenario cannot arise there.
    after = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
    for base, tag in ((NR, "NR"),):
        r = f"HX108{tag[0]}-{SUF}"
        (st_c, b_c), (st_s, b_s), (st, b) = rework_same_approval(base, r, after)
        v = view(base, r)
        lim = by_role(v, "LIMIT_SETUP_BOOKING")
        check(f"#108 {tag} setup: CAD_COMPLETED is EVIDENCED and the human send-back to DOCUMENTATION is accepted",
              st_c == 200 and b_c.get("outcome") == "EVIDENCED" and st_s == 200, f"{st_c} {b_c} / {st_s} {b_s}")
        check(f"#108 {tag}: the same approval's case releasing limits after the send-back is EVIDENCED",
              st == 200 and b.get("outcome") == "EVIDENCED", f"{st} {b}")
        check(f"#108 {tag}: LIMIT_SETUP_BOOKING closes COMPLETE on that evidence",
              lim is not None and lim["status"] == "COMPLETE" and lim.get("completionBasis") == "EVIDENCED",
              lim and f"{lim['status']} {lim.get('completionBasis')}")
        check(f"#108 {tag}: the trail does not call the current approval's case a superseded cycle",
              not any("superseded" in json.dumps(e) for e in audit_of(base, r)
                      if e.get("eventType") == "WORKFLOW_EVIDENCE_STALE"), "")
    # The act's own staleness still holds: a release line from BEFORE the send-back closes nothing.
    r = f"HX108S-{SUF}"
    _, (st_s, _), (st, b) = rework_same_approval(NR, r, "2026-11-10T09:00:00Z")
    lim = by_role(view(NR, r), "LIMIT_SETUP_BOOKING")
    check("#108 NR: a limit-release line from before the send-back is STALE_EVIDENCE and closes nothing",
          st_s == 200 and st == 200 and b.get("outcome") == "STALE_EVIDENCE" and lim["status"] != "COMPLETE",
          f"{st_s} {st} {b} {lim and lim['status']}")

    print("== #9 evidence never overrides a human hold ==")
    r = f"HX9A-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    ak = by_role(view(NR, r), "APPROVAL")["stageKey"]
    st, blk = call(NR, "POST", f"/api/workflow/instances/{r}/stages/{ak}/block", {"reason": "legal hold: sanctions"},
                   actor="cad.maker")
    check("#9 setup: APPROVAL is BLOCKED by a human", st == 200 and blk.get("status") == "BLOCKED", f"{st} {blk}")
    refused0 = count_events(NR, r, "WORKFLOW_EVIDENCE_REFUSED")
    stub(history={r: [APPROVED_1]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    appr = by_role(view(NR, r), "APPROVAL")
    check("#9 DECIDED on a BLOCKED APPROVAL is 409 STAGE_BLOCKED", st == 409 and "STAGE_BLOCKED" in msg(b), f"{st} {b}")
    check("#9 the hold and its reason survive", appr["status"] == "BLOCKED"
          and appr.get("blockedReason") == "legal hold: sanctions", f"{appr['status']} {appr.get('blockedReason')}")
    check("#9 the refusal is stamped WORKFLOW_EVIDENCE_REFUSED",
          count_events(NR, r, "WORKFLOW_EVIDENCE_REFUSED") == refused0 + 1, "")
    r = f"HX9R-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    call(NR, "POST", f"/api/workflow/instances/{r}/stages/{ak}/block", {"reason": "hold R4"}, actor="cad.maker")
    stub(history={r: [dec(1, "DECIDED", "REFER", decided_by="credit.officer", decided="2026-11-07T08:00:00Z")]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    appr = by_role(view(NR, r), "APPROVAL")
    check("#9 REFER onto a BLOCKED APPROVAL is 409 STAGE_BLOCKED and the hold survives",
          st == 409 and appr["status"] == "BLOCKED" and appr.get("blockedReason") == "hold R4",
          f"{st} {b} {appr['status']} {appr.get('blockedReason')}")
    r = f"HX9D-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [APPROVED_1]})
    ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    dk = by_role(view(NR, r), "DOCUMENTATION")["stageKey"]
    st, blk = call(NR, "POST", f"/api/workflow/instances/{r}/stages/{dk}/block", {"reason": "CAD hold R5"},
                   actor="cad.maker")
    check("#9 setup: DOCUMENTATION is BLOCKED by a human", st == 200 and blk.get("status") == "BLOCKED", f"{st} {blk}")
    stub(history={r: [APPROVED_1, dec(2, "PENDING_APPROVAL", created="2026-11-08T09:00:00Z")]})
    st, b = ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:2")
    v = view(NR, r)
    docs, appr = by_role(v, "DOCUMENTATION"), by_role(v, "APPROVAL")
    check("#9 a re-route that would re-arm a BLOCKED DOCUMENTATION is 409 STAGE_BLOCKED",
          st == 409 and "STAGE_BLOCKED" in msg(b), f"{st} {b}")
    check("#9 nothing moved: DOCUMENTATION keeps its hold, APPROVAL stays COMPLETE",
          docs["status"] == "BLOCKED" and docs.get("blockedReason") == "CAD hold R5" and appr["status"] == "COMPLETE",
          f"{docs['status']} {docs.get('blockedReason')} {appr['status']}")

    print("== #10 NOT_RECORDED retires only a gap with no record ==")
    r = f"HX10-{SUF}"
    good(r, confirmer="analyst.user")   # the spread's maker confirmed it: a refused record, not "no record"
    st, b = ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    v = view(NR, r)
    sc = by_role(v, "SPREAD_CONFIRM")
    pricing = by_role(v, "PRICING")
    check("#10 the routed act is recorded", st == 200, f"{st} {b}")
    check("#10 a self-confirmed spread is not retired NOT_RECORDED",
          sc["status"] != "SKIPPED" and sc["stageKey"] not in (b.get("stagesNotRecorded") or []),
          f"{sc['status']} {b.get('stagesNotRecorded')}")
    check("#10 its gap names the refused record (EVIDENCE_NOT_ATTRIBUTABLE)",
          any(g.get("stageKey") == sc["stageKey"] and g.get("reason") == "EVIDENCE_NOT_ATTRIBUTABLE"
              for g in b.get("gaps") or []), b.get("gaps"))
    check("#10 the catch-up stops at the refused record (PRICING behind it is not retired)",
          pricing["status"] != "SKIPPED", f"{pricing['status']} {b.get('stagesNotRecorded')}")
    check("#10 the cursor waits at the refused stage", v["instance"]["currentStageKey"] == sc["stageKey"],
          v["instance"]["currentStageKey"])
    nr_notes = [s.get("note") or "" for s in v["stages"] if s.get("completionBasis") == "NOT_RECORDED"]
    check("#10 every NOT_RECORDED note names its gap reason", all("NO_RECORDED_ACT" in n or "NOT_EVIDENCE_DRIVEN" in n
                                                                  for n in nr_notes), nr_notes)

    print("== #11 a non-attributable act on its own stage is not 'already evidenced' ==")
    r = f"HX11-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [dec(1, "DECIDED", "APPROVE", decided_by="engine.decider", decided="2026-11-07T08:00:00Z")]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    check("#11 first delivery reports EVIDENCE_NOT_ATTRIBUTABLE",
          st == 200 and b.get("outcome") == "EVIDENCE_NOT_ATTRIBUTABLE", f"{st} {b}")
    check("#11 an engine line records why the stage was not closed",
          count_events(NR, r, "WORKFLOW_EVIDENCE_NOT_APPLIED") == 1, count_events(NR, r, "WORKFLOW_EVIDENCE_NOT_APPLIED"))
    st, b2 = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    check("#11 a re-delivery keeps the outcome and stamps no second line",
          b2.get("outcome") == "EVIDENCE_NOT_ATTRIBUTABLE" and count_events(NR, r, "WORKFLOW_EVIDENCE_NOT_APPLIED") == 1,
          f"{b2}")
    check("#11 APPROVAL stays open", by_role(view(NR, r), "APPROVAL")["status"] in ("IN_PROGRESS", "PENDING"), "")

    print("== #12/#26 no HTTP call while the evidence write transaction is open ==")
    other = f"HX12B-{SUF}"
    good(other)
    ev(NR, other, "CREDIT_DECISION_ROUTED", "decision:1")
    r = f"HX12-{SUF}"
    good(r)
    stub(slowPool=8)
    res = {}

    def post():
        t0 = time.time()
        res["post"] = ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
        res["postSecs"] = time.time() - t0

    th = threading.Thread(target=post)
    th.start()
    time.sleep(1.0)
    t0 = time.time()
    st_g, _ = call(NR, "GET", f"/api/workflow/instances/{other}")
    get_secs = time.time() - t0
    th.join(90)
    stub(slowPool=0)
    check("#12 another deal's read is not blocked behind the act's transaction",
          st_g == 200 and get_secs < 2.0, f"{st_g} {get_secs:.2f}s")
    check("#12 the act itself is bounded by the master client's timeouts",
          res.get("post", (0,))[0] == 200 and res.get("postSecs", 99) < 7.5,
          f"{res.get('post', ('?',))[0]} {res.get('postSecs', 99):.2f}s")

    print("== #13 an owner outage writes nothing ==")
    r = f"HX13-{SUF}"
    good(r)
    stub(fail=[r"^/api/risk/"])
    st, b = ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(fail=[])
    check("#13 a risk-service outage is 502", st == 502, f"{st} {b}")
    st_v, _ = call(NR, "GET", f"/api/workflow/instances/{r}")
    check("#13 no instance was materialised", st_v == 404, st_v)
    check("#13 no stage row was minted", tasks_of(NR, r) == [], tasks_of(NR, r))
    check("#13 no WORKFLOW_MATERIALISED on the trail", count_events(NR, r, "WORKFLOW_MATERIALISED") == 0, "")

    print("== #14 catch-up rows close on behalf of the stage's own human ==")
    r = f"HX8N-{SUF}"
    v = view(NR, r)
    intake = by_role(v, "INTAKE")
    rows = [t for t in tasks_of(NR, r) if t.get("taskType") == "STAGE_" + intake["stageKey"]]
    check("#14 the INTAKE stage row exists and is closed", rows and all(t.get("status") == "COMPLETED" for t in rows),
          [(t.get("status")) for t in rows])
    check("#14 it closed on behalf of the spread's maker (analyst.user), not the router",
          rows and all((t.get("payload") or {}).get("onBehalfOf") == "analyst.user" for t in rows),
          [(t.get("payload") or {}).get("onBehalfOf") for t in rows])
    check("#14 INTAKE was entered no later than it completed",
          intake.get("enteredAt") and intake.get("completedAt") and intake["enteredAt"] <= intake["completedAt"],
          f"{intake.get('enteredAt')} {intake.get('completedAt')}")

    print("== #15 COMMITTEE is a person only on a committee-mode decision ==")
    r = f"HX15-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [dec(1, "DECIDED", "APPROVE", decided_by="COMMITTEE", decided="2026-11-07T08:00:00Z")]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    appr = by_role(view(NR, r), "APPROVAL")
    check("#15 COMMITTEE on a SINGLE_SIGNATORY row does not close APPROVAL",
          appr["status"] != "COMPLETE" and b.get("attributedToKind") != "HUMAN", f"{st} {b} {appr['status']}")
    r = f"HX15M-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [dec(1, "DECIDED", "APPROVE", decided_by="COMMITTEE", decided="2026-11-07T08:00:00Z",
                          mode="COMMITTEE", committee=True)]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    check("#15 COMMITTEE on a committee-mode row still closes APPROVAL (HUMAN)",
          st == 200 and by_role(view(NR, r), "APPROVAL")["status"] == "COMPLETE" and b.get("attributedToKind") == "HUMAN",
          f"{st} {b}")

    print("== #16 the kind gate runs first; a non-object body is 400 ==")
    st, b = call(NR, "POST", f"/api/workflow/instances/HX16-{SUF}/evidence", {"act": "FOO"}, actor="alice")
    check("#16 a human posting an unknown act is 403 (the kind gate first)", st == 403, f"{st} {b}")
    st, b = call(NR, "POST", f"/api/workflow/instances/HX16-{SUF}/evidence", raw='"just a string"', actor=DEC)
    check("#16 a JSON string body is 400, not 500", st == 400, f"{st} {b}")
    st, b = call(NR, "POST", f"/api/workflow/instances/HX16-{SUF}/evidence",
                 {"act": "CREDIT_DECISION_ROUTED", "evidenceRef": "decision:1"})
    check("#16 no X-Actor is 403 and the message does not call 'null' a principal",
          st == 403 and "'null'" not in msg(b), f"{st} {b}")

    print("== #17 a human send-back withdraws the re-armed stages' open rows ==")
    r = f"HX17-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [APPROVED_1]})
    ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    v = view(NR, r)
    dk, rk = by_role(v, "DOCUMENTATION")["stageKey"], by_role(v, "RATING")["stageKey"]
    open_before = [t for t in tasks_of(NR, r) if t.get("taskType") == "STAGE_" + dk
                   and t.get("status") in ("OPEN", "ASSIGNED")]
    st, b = call(NR, "POST", f"/api/workflow/instances/{r}/send-back", {"toStageKey": rk, "note": "rework"},
                 actor="credit.officer")
    open_after = [t for t in tasks_of(NR, r) if t.get("taskType") == "STAGE_" + dk
                  and t.get("status") in ("OPEN", "ASSIGNED")]
    check("#17 setup: DOCUMENTATION had an open stage row, and the send-back is accepted",
          len(open_before) >= 1 and st == 200, f"{len(open_before)} {st} {b if st != 200 else ''}")
    check("#17 no open STAGE_DOCUMENTATION row is left behind", open_after == [],
          [(t.get("taskRef"), t.get("status")) for t in open_after])

    print("== #18/#22 a live gate is LIVE_GATE with its tally; a reconcile re-run is 0 ==")
    r = f"HX18-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    ak = by_role(view(NR, r), "APPROVAL")["stageKey"]
    st, g = call(NR, "POST", f"/api/workflow/instances/{r}/approval-gates",
                 {"stageKey": ak, "quorum": 2, "excludedActor": "credit.ops", "note": "convened"},
                 actor="credit.officer")
    check("#18 setup: the committee gate is convened", st == 200, f"{st} {g}")
    st, g = call(NR, "POST", f"/api/workflow/instances/{r}/approval-gates/{ak}/record",
                 {"outcome": "DECLINE", "rationale": "dissent"}, actor="cro")
    check("#22 setup: one dissent is recorded", st == 200, f"{st} {g}")
    owner = (view(NR, r).get("tracking") or {}).get("owner") or {}
    gate = owner.get("gate") or {}
    check("#18 a live gate with no DEC: row is still LIVE_GATE, with the gate", owner.get("basis") == "LIVE_GATE"
          and gate.get("quorum") == 2, owner)
    check("#22 the gate carries approvals and dissents beside votesCast",
          gate.get("votesCast") == 1 and gate.get("approvals") == 0 and gate.get("dissents") == 1, gate)
    r = f"HX18R-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(history={r: [APPROVED_1]})
    ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    stub(cad={r: [{"id": 41, "status": "COMPLETED", "createdAt": "2026-11-07T10:00:00Z"}]},
         audit={r: [{"eventType": "CAD_COMPLETED", "occurredAt": "2026-11-09T09:00:00Z", "actor": "cad.checker"}]})
    ev(NR, r, "CAD_COMPLETED", "cad:41")
    stub(history={r: [APPROVED_1, dec(2, "PENDING_APPROVAL", created="2026-11-10T09:00:00Z")]})
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:2")
    st1, rec1 = call(NR, "POST", f"/api/workflow/evidence/reconcile?ref={r}", {}, actor="ops.reconciler")
    st2, rec2 = call(NR, "POST", f"/api/workflow/evidence/reconcile?ref={r}", {}, actor="ops.reconciler")
    check("#18 a reconcile re-run reports nothing new (stale 0, changed 0)",
          st2 == 200 and rec2.get("stale") == 0 and rec2.get("changed") == 0,
          f"run1 {st1} {({k: rec1.get(k) for k in ('stale', 'changed')}) if isinstance(rec1, dict) else rec1}"
          f" run2 {st2} {({k: rec2.get(k) for k in ('stale', 'changed')}) if isinstance(rec2, dict) else rec2}")

    print("== #21 an ended lifecycle has no live stage SLA ==")
    r = f"HX21-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(apps={r: app(r, status="WITHDRAWN", statusAttributedTo="rm.user", statusChangedAt="2026-11-07T09:00:00Z")})
    st, b = ev(NR, r, "APPLICATION_WITHDRAWN", "application:" + r, actor=ORIG)
    check("#21 setup: the lifecycle is WITHDRAWN", st == 200 and b.get("instanceStatus") == "WITHDRAWN", f"{st} {b}")
    sla = (view(NR, r).get("tracking") or {}).get("stageSla") or {}
    check("#21 stageSla is CLOSED with no due date and no breach",
          sla.get("slaBasis") == "CLOSED" and sla.get("slaDueAt") is None and sla.get("slaBreached") is False
          and sla.get("dueAt") is None and sla.get("breached") is False and "WITHDRAWN" in (sla.get("reason") or ""),
          sla)
    call(NR, "POST", "/api/workflow/sla-sweep", None, actor="engine.workflow")
    v = view(NR, r)
    appr = by_role(v, "APPROVAL")
    check("#21 the SLA sweep skips a withdrawn lifecycle's overdue stage",
          appr.get("slaBreached") is False and v["instance"].get("slaBreached") is not True,
          f"{appr.get('slaDueAt')} {appr.get('slaBreached')} {v['instance'].get('slaBreached')}")


# ------------------------------------------------------------------ open items 302-305 (unit WF)
DEADLINE_MS = 4000          # the OFF engine's evidence deadline (#305); the shipped default is 15 000
PROBE_JUR = "ZZ-WF302"      # a probe lifecycle: six ordinary stages, every one routed to analyst.queue
AUTO_JUR = "ZZ-AUTO302"     # the same, with S0 auto-advancing at once (the auto-movement sweep)
PROBE_SEG = "PROBE"
SLOW = 8                    # seconds the stub holds an ASSIGNMENT_POOL read (the master client gives up at 3 s)
WRITE_BOUND = 6.0           # a path waiting on one bounded master read answers well inside this
READ_BOUND = 1.0            # another deal's read is never queued behind the one connection


def probe_pack(jur, auto=False):
    stages = []
    for i in range(6):
        st = {"key": f"S{i}", "label": f"Probe stage {i}", "autonomy": "C", "ai": False, "humanGate": False,
              "slaHours": 8, "queueKey": "analyst.queue"}
        if auto and i == 0:
            st["autoAdvanceAfterHours"] = 0
        stages.append(st)
    return {"id": 9300 + len(jur), "code": "wf302_probe_" + jur.lower().replace("-", "_"), "version": 1,
            "type": "WORKFLOW_DEFINITION", "jurisdiction": jur, "payload": {"segment": PROBE_SEG, "stages": stages}}


def materialise(base, ref, jur=PROBE_JUR):
    return call(base, "POST", "/api/workflow/instances",
                {"applicationReference": ref, "jurisdiction": jur, "segment": PROBE_SEG}, actor="credit.officer")


def stage_of(v, key):
    for s in (v or {}).get("stages") or []:
        if s["stageKey"] == key:
            return s
    return {}


def stage_rows(base, ref, key):
    return [t for t in tasks_of(base, ref) if t.get("taskType") == "STAGE_" + key]


def open_rows(base, ref, key):
    return [t for t in stage_rows(base, ref, key) if t.get("status") in ("OPEN", "ASSIGNED")]


def under_slow_pool(base, label, fn, other_ref, expect=None):
    """Run fn() while ASSIGNMENT_POOL hangs, and meanwhile read ANOTHER deal. Returns fn's (status, body)."""
    res = {}

    def work():
        t0 = time.time()
        try:
            res["r"] = fn()
        except Exception as e:  # a client-side timeout: the bound was not kept
            res["r"] = ("EXC", str(e))
        res["secs"] = time.time() - t0

    stub(slowPool=SLOW)
    try:
        th = threading.Thread(target=work)
        th.start()
        time.sleep(0.5)
        t0 = time.time()
        st_g, _ = call(base, "GET", f"/api/workflow/instances/{other_ref}", timeout=30)
        g = time.time() - t0
        th.join(60)
    finally:
        stub(slowPool=0)
    st_w, body = res.get("r", ("?", None))
    secs = res.get("secs", 99.0)
    check(f"#302 {label}: another deal's read is served while it runs (sub-second)",
          st_g == 200 and g < READ_BOUND, f"read {st_g} {g:.2f}s; the path {st_w} {secs:.2f}s")
    ok = isinstance(st_w, int) and st_w < 500 and (expect is None or st_w == expect)
    check(f"#302 {label}: it answers within the master client's bound", ok and secs < WRITE_BOUND,
          f"{st_w} {secs:.2f}s {str(body)[:300]}")
    return st_w, body


def run302(NR):
    print("== #302 no HTTP call inside any engine or task transaction (ASSIGNMENT_POOL hangs) ==")
    other = f"HX302O-{SUF}"
    st, b = materialise(NR, other)
    check("#302 setup: a probe lifecycle (every stage routed to a queue) materialises", st == 200, f"{st} {b}")
    a = f"HX302A-{SUF}"
    materialise(NR, a)
    under_slow_pool(NR, "advance", lambda: call(NR, "POST", f"/api/workflow/instances/{a}/advance",
                                               {"stageKey": "S0", "note": "probe"}, actor="credit.officer"),
                    other, expect=200)
    under_slow_pool(NR, "record", lambda: call(NR, "POST", f"/api/workflow/instances/{a}/stages/S1/record",
                                              {"note": "probe"}, actor="credit.officer"), other, expect=200)
    under_slow_pool(NR, "send-back", lambda: call(NR, "POST", f"/api/workflow/instances/{a}/send-back",
                                                 {"toStageKey": "S0", "note": "probe rework"}, actor="credit.officer"),
                    other, expect=200)
    g = f"HX302G-{SUF}"
    materialise(NR, g)
    under_slow_pool(NR, "approval gate open", lambda: call(
        NR, "POST", f"/api/workflow/instances/{g}/approval-gates",
        {"stageKey": "S2", "quorum": 1, "excludedActor": "credit.ops", "note": "probe"}, actor="credit.officer"),
        other, expect=200)
    under_slow_pool(NR, "approval vote meeting the quorum", lambda: call(
        NR, "POST", f"/api/workflow/instances/{g}/approval-gates/S2/record",
        {"outcome": "APPROVE", "rationale": "probe"}, actor="cro"), other, expect=200)
    c = f"HX302C-{SUF}"
    materialise(NR, c)
    st, b = call(NR, "POST", f"/api/workflow/instances/{c}/stages/S0/block", {"reason": "probe hold"},
                 actor="credit.officer")
    check("#302 setup: S0 is BLOCKED by a human", st == 200 and isinstance(b, dict) and b.get("status") == "BLOCKED",
          f"{st} {b}")
    under_slow_pool(NR, "unblock (reads no master)", lambda: call(
        NR, "POST", f"/api/workflow/instances/{c}/stages/S0/unblock", None, actor="credit.officer"), other, expect=200)
    under_slow_pool(NR, "SLA sweep (reads no master)", lambda: call(
        NR, "POST", "/api/workflow/sla-sweep", None, actor="engine.workflow"), other, expect=200)
    d = f"HX302D-{SUF}"
    st, b = materialise(NR, d, AUTO_JUR)
    check("#302 setup: an auto-advancing probe lifecycle materialises", st == 200, f"{st} {b}")
    time.sleep(0.05)
    under_slow_pool(NR, "auto-movement sweep", lambda: call(
        NR, "POST", "/api/workflow/auto-movement/sweep", None, actor="engine.workflow"), other, expect=200)
    v = view(NR, d)
    check("#302 the sweep auto-advanced S0 and entered S1",
          stage_of(v, "S0").get("status") == "COMPLETE" and stage_of(v, "S1").get("status") == "IN_PROGRESS",
          [(s["stageKey"], s["status"]) for s in (v or {}).get("stages", [])][:3])

    # The routed-owner door reads the stage's pool too: analyst.user holds no workflow-advance role and is
    # admitted on a probe stage only as its queue's member.
    ro = f"HX302R-{SUF}"
    materialise(NR, ro)
    st, b = call(NR, "POST", f"/api/workflow/instances/{ro}/advance", {"stageKey": "S0"}, actor="analyst.user")
    routed = [e for e in audit_of(NR, ro) if e.get("eventType") == "WORKFLOW_STAGE_ADVANCED"
              and (e.get("detail") or {}).get("routedOwnerQueue") == "analyst.queue"]
    check("#302 healthy: the stage's routed owner is admitted through the pinned pool (routedOwnerQueue on the trail)",
          st == 200 and len(routed) == 1, f"{st} {msg(b) if st != 200 else ''} {len(routed)}")
    under_slow_pool(NR, "routed-owner door (pool unreadable: refused, never waited on in the transaction)",
                    lambda: call(NR, "POST", f"/api/workflow/instances/{ro}/advance", {"stageKey": "S1"},
                                 actor="analyst.user"), other, expect=403)

    tk = f"P302-{SUF}"

    def mk(dedupe, queue="probe.queue", assignee=None, task_type="PROBE"):
        return call(NR, "POST", "/api/tasks", {"subjectType": "Probe302", "subjectRef": tk, "taskType": task_type,
                                               "queueKey": queue, "assignee": assignee, "dedupeKey": dedupe},
                    actor="credit.ops")

    under_slow_pool(NR, "task create", lambda: mk("c1", queue="analyst.queue"), other, expect=200)
    under_slow_pool(NR, "task fan-out", lambda: call(
        NR, "POST", "/api/tasks/fanout",
        {"subjectType": "Probe302", "subjectRef": tk, "taskType": "PROBE_FAN", "joinPolicy": "ALL",
         "members": [{"queueKey": "analyst.queue"}, {"queueKey": "cad.queue"}]}, actor="credit.ops"),
        other, expect=200)
    st, t1 = mk("open1")   # probe.queue has no pool: the task sits OPEN, unassigned
    ref1 = t1.get("taskRef") if isinstance(t1, dict) else None
    check("#302 setup: an OPEN task on a pool-less queue", st == 200 and t1.get("status") == "OPEN", f"{st} {t1}")
    under_slow_pool(NR, "task claim", lambda: call(NR, "POST", f"/api/tasks/{ref1}/claim", None,
                                                  actor="analyst.user"), other)
    under_slow_pool(NR, "task assign", lambda: call(NR, "POST", f"/api/tasks/{ref1}/assign",
                                                   {"assignee": "analyst.user", "reason": "probe"},
                                                   actor="credit.ops"), other)
    under_slow_pool(NR, "task complete", lambda: call(NR, "POST", f"/api/tasks/{ref1}/complete", {"note": "probe"},
                                                     actor="analyst.user"), other)
    under_slow_pool(NR, "task send-back", lambda: call(NR, "POST", f"/api/tasks/{ref1}/send-back",
                                                      {"note": "probe"}, actor="analyst.user"), other)
    st, t2 = mk("w1", assignee="probe.assignee")
    ref2 = t2.get("taskRef") if isinstance(t2, dict) else None
    under_slow_pool(NR, "another's inbox", lambda: call(NR, "GET", "/api/tasks/inbox?assignee=probe.assignee",
                                                       actor="credit.ops"), other)
    under_slow_pool(NR, "queue read", lambda: call(NR, "GET", "/api/tasks/queue/probe.queue", actor="credit.ops"),
                    other)
    under_slow_pool(NR, "task withdraw", lambda: call(NR, "POST", f"/api/tasks/{ref2}/withdraw", {"note": "probe"},
                                                     actor="credit.ops"), other, expect=200)

    print("== #302 with a healthy config the pinned snapshot is what routes (never an empty read) ==")
    h = f"HX302H-{SUF}"
    materialise(NR, h)
    st, b = call(NR, "POST", f"/api/workflow/instances/{h}/advance", {"stageKey": "S0"}, actor="credit.officer")
    rows = open_rows(NR, h, "S1")
    check("#302 advance: the entered stage's row is assigned from its pool (analyst.queue -> analyst.user)",
          st == 200 and len(rows) == 1 and rows[0].get("assignee") == "analyst.user",
          f"{st} {[(t.get('status'), t.get('assignee')) for t in rows]}")
    st, b = call(NR, "POST", f"/api/workflow/instances/{h}/stages/S1/record", {}, actor="credit.officer")
    rows = open_rows(NR, h, "S2")
    check("#302 record: the next stage's row is assigned from its pool",
          st == 200 and len(rows) == 1 and rows[0].get("assignee") == "analyst.user",
          f"{st} {[(t.get('status'), t.get('assignee')) for t in rows]}")
    st, b = call(NR, "POST", f"/api/workflow/instances/{h}/send-back", {"toStageKey": "S1", "note": "rework"},
                 actor="credit.officer")
    rows = open_rows(NR, h, "S1")
    check("#302 send-back: the re-entered stage's fresh row is assigned from its pool",
          st == 200 and len(rows) == 1 and rows[0].get("assignee") == "analyst.user",
          f"{st} {[(t.get('status'), t.get('assignee')) for t in rows]}")
    st, tA = mk("h1", queue="analyst.queue", task_type="PROBE_H")
    check("#302 task create: auto-assigned from the pool", st == 200 and tA.get("assignee") == "analyst.user", tA)
    refA = tA.get("taskRef") if isinstance(tA, dict) else None
    st, b = call(NR, "POST", f"/api/tasks/{refA}/assign", {"assignee": "", "reason": "back to the queue"},
                 actor="credit.ops")
    check("#302 task assign: the pool's supervisor may release it", st == 200 and b.get("status") == "OPEN",
          f"{st} {b}")
    st, b = call(NR, "POST", f"/api/tasks/{refA}/claim", None, actor="analyst.user")
    check("#302 task claim: the pool's member may claim it",
          st == 200 and b.get("status") == "ASSIGNED" and b.get("assignee") == "analyst.user", f"{st} {b}")
    st, b = call(NR, "GET", "/api/tasks/inbox?assignee=analyst.user", actor="credit.ops")
    check("#302 inbox: the pool's supervisor may read its member's inbox",
          st == 200 and any(t.get("taskRef") == refA for t in b), f"{st} {str(b)[:200]}")
    st, b = call(NR, "GET", "/api/tasks/queue/analyst.queue", actor="credit.ops")
    check("#302 queue: the pool's supervisor may read the queue", st == 200 and isinstance(b, list), f"{st} {b}")
    st, b = call(NR, "POST", f"/api/tasks/{refA}/complete", {"note": "done"}, actor="analyst.user")
    st_t, t = call(NR, "GET", f"/api/tasks/{refA}")
    check("#302 complete: the assignee completes it", st == 200 and t.get("status") == "COMPLETED", f"{st} {b} {t}")


SPREAD_JUR = "ZZ-SPR302"    # a probe lifecycle opening on a human-gated SPREAD_CONFIRM routed to analyst.queue
SLOW_ROLE = 2               # seconds the stub holds an ACTOR_ROLE read: UNDER the directory client's 3 s read bound
                            # (helix.rbac.read-timeout-ms), so the write waits it out and succeeds
HUNG_ROLE = 8               # a hang PAST that bound: the read gives up, and the fail-closed posture decides
SLOW_SPREAD = 3             # seconds origination's spread-version read takes (the reader gives up at 5 s)
DIR_TTL = 5                 # helix.rbac.cache-ttl-seconds (default): past it the next lookup re-reads ACTOR_ROLE


def spread_pack(jur):
    p = probe_pack(jur)
    p["payload"]["stages"][0].update({"key": "SPREAD_CONFIRM", "label": "Spread confirmation", "humanGate": True})
    p["id"] = 9400 + len(jur)
    return p


def under_slow_upstream(base, label, fn, other_ref, expect, slow_role=0, delay=None, lapse=True):
    """Run fn() while an upstream the WRITE reads is slow, and meanwhile read ANOTHER deal (#302 residue).

    lapse: wait out the directory's TTL first, so the write's first ACTOR_ROLE lookup is a re-read."""
    if lapse:
        time.sleep(DIR_TTL + 0.7)
    res = {}

    def work():
        t0 = time.time()
        try:
            res["r"] = fn()
        except Exception as e:
            res["r"] = ("EXC", str(e))
        res["secs"] = time.time() - t0

    stub(slowRole=slow_role, delay=delay or [])
    try:
        th = threading.Thread(target=work)
        th.start()
        time.sleep(0.5)
        t0 = time.time()
        st_g, _ = call(base, "GET", f"/api/workflow/instances/{other_ref}", timeout=30)
        g = time.time() - t0
        th.join(60)
    finally:
        stub(slowRole=0, delay=[])
    st_w, body = res.get("r", ("?", None))
    secs = res.get("secs", 99.0)
    check(f"#302 {label}: another deal's read is served while it waits (sub-second)",
          st_g == 200 and g < READ_BOUND, f"read {st_g} {g:.2f}s; the write {st_w} {secs:.2f}s")
    check(f"#302 {label}: the write itself answers {expect}", st_w == expect,
          f"{st_w} {secs:.2f}s {str(body)[:300]}")
    return st_w, body


def run302dir(NR):
    print("== #302 residue: the ACTOR_ROLE directory and the spread-maker read happen before the transaction ==")
    other = f"HX302Q-{SUF}"
    st, b = materialise(NR, other)
    check("#302r setup: another probe deal materialises", st == 200, f"{st} {b}")
    a = f"HX302K-{SUF}"
    materialise(NR, a)
    adv = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/advance", {"stageKey": "S0", "note": "probe"},
                       actor="credit.officer")
    under_slow_upstream(NR, "advance (ACTOR_ROLE hangs)", adv, other, 200, slow_role=SLOW_ROLE)
    rec = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/stages/S1/record", {"note": "probe"},
                       actor="credit.officer")
    under_slow_upstream(NR, "record (ACTOR_ROLE hangs)", rec, other, 200, slow_role=SLOW_ROLE)
    blk = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/stages/S3/block", {"reason": "probe hold"},
                       actor="credit.officer")
    under_slow_upstream(NR, "block (ACTOR_ROLE hangs)", blk, other, 200, slow_role=SLOW_ROLE)
    ubl = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/stages/S3/unblock", None, actor="credit.officer")
    under_slow_upstream(NR, "unblock (ACTOR_ROLE hangs)", ubl, other, 200, slow_role=SLOW_ROLE)
    # requireRole re-reads the directory once for a name it holds no record for - even on a WARM snapshot.
    call(NR, "POST", f"/api/workflow/instances/{a}/advance", {"stageKey": "NO_SUCH"}, actor="credit.officer")
    unk = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/advance", {"stageKey": "S2"},
                       actor="nobody.302")
    st, b = under_slow_upstream(NR, "an unknown name's one re-read (ACTOR_ROLE hangs, snapshot warm)", unk, other,
                                403, slow_role=SLOW_ROLE, lapse=False)
    check("#302r the unknown name is refused naming workflow-advance (the re-read answer, not a posture deny)",
          st == 403 and "workflow-advance" in msg(b), f"{st} {msg(b)[:200]}")
    # A hang PAST the directory client's read bound: the re-read gives up (bounded), the fail-closed posture refuses
    # the unknown name, and no other deal's read waits on it — the connection is never held by a hung directory.
    t0 = time.time()
    st, b = under_slow_upstream(NR, "an unknown name's re-read while ACTOR_ROLE hangs PAST the client bound", unk, other,
                                403, slow_role=HUNG_ROLE, lapse=False)
    secs = time.time() - t0
    check("#302r a directory hang past the bound is a BOUNDED refusal (fail-closed), never an indefinite wait",
          st == 403 and secs < HUNG_ROLE and ("unavailable" in msg(b) or "workflow-advance" in msg(b)),
          f"{st} {secs:.2f}s {msg(b)[:200]}")
    # The withdrawal is the deal's owning RM's act (owner decision 2026-12-03): the stub's application names a
    # counterparty whose RM of record is the withdrawer, so this probe stays about the directory read.
    stub(apps={a: app(a, counterpartyId=7302)}, cp={"7302": {"id": 7302, "rmId": "credit.officer"}})
    wd = lambda: call(NR, "POST", f"/api/workflow/instances/{a}/withdraw", {"note": "probe"}, actor="credit.officer")
    under_slow_upstream(NR, "withdraw (ACTOR_ROLE hangs)", wd, other, 200, slow_role=SLOW_ROLE)
    v = view(NR, a)
    inst = (v or {}).get("instance") or {}
    check("#302r the withdrawn instance reads WITHDRAWN", inst.get("status") == "WITHDRAWN", inst.get("status"))

    # The routed owner closing SPREAD_CONFIRM: origination is asked who made the spread before the transaction.
    sp = f"HX302S-{SUF}"
    stub(apps={sp: app(sp)},
         versions={sp: [{"versionNo": 1, "createdBy": "maker.302", "createdAt": "2026-11-02T09:00:00Z"}]})
    st, b = materialise(NR, sp, SPREAD_JUR)
    check("#302r setup: a lifecycle opening on a routed, human-gated SPREAD_CONFIRM materialises",
          st == 200, f"{st} {b}")
    door = lambda: call(NR, "POST", f"/api/workflow/instances/{sp}/advance", {"stageKey": "SPREAD_CONFIRM"},
                        actor="analyst.user")
    st, b = under_slow_upstream(NR, "routed owner confirms the spread (origination slow)", door, other, 200,
                                delay=[(rf"/api/applications/{sp}/spread/versions", SLOW_SPREAD)], lapse=False)
    routed = [e for e in audit_of(NR, sp) if e.get("eventType") == "WORKFLOW_STAGE_ADVANCED"
              and (e.get("detail") or {}).get("routedOwnerQueue") == "analyst.queue"]
    check("#302r the routed owner was admitted through the pre-read makers (routedOwnerQueue on the trail)",
          st == 200 and len(routed) == 1, f"{st} {len(routed)}")
    mk = f"HX302M-{SUF}"
    stub(apps={mk: app(mk)},
         versions={mk: [{"versionNo": 1, "createdBy": "analyst.user", "createdAt": "2026-11-02T09:00:00Z"}]})
    materialise(NR, mk, SPREAD_JUR)
    st, b = call(NR, "POST", f"/api/workflow/instances/{mk}/advance", {"stageKey": "SPREAD_CONFIRM"},
                 actor="analyst.user")
    check("#302r the pre-read makers still refuse the spread's own maker (403, maker must differ from checker)",
          st == 403 and "maker must differ" in msg(b), f"{st} {msg(b)[:200]}")
    stub(fail=[rf"/api/applications/{mk}/spread/versions"])
    try:
        st, b = call(NR, "POST", f"/api/workflow/instances/{mk}/advance", {"stageKey": "SPREAD_CONFIRM"},
                     actor="analyst.user")
    finally:
        stub(fail=[])
    check("#302r origination unreadable: the routed owner is refused 502 (fail closed), nothing advanced",
          st == 502 and stage_of(view(NR, mk), "SPREAD_CONFIRM").get("status") != "COMPLETE", f"{st} {msg(b)[:200]}")


# ------------------------------------------------------------------ owner-only workflow withdraw (2026-12-03)
SLOW_OWNER = 3              # seconds the stub holds the owner's counterparty read (the reader gives up at 5 s)
WD_OVERRIDE_ROLE = "RM_HEAD"  # the OFF engine boots with helix.workflow.withdraw.override-roles=RM_HEAD


def wd_call(base, ref, actor):
    return call(base, "POST", f"/api/workflow/instances/{ref}/withdraw", {"note": "wd probe"}, actor=actor)


def wd_untouched(base, ref):
    """Nothing was written: ACTIVE, no WITHDRAWN transition row, no WORKFLOW_WITHDRAWN line."""
    v = view(base, ref) or {}
    return ((v.get("instance") or {}).get("status") == "ACTIVE"
            and not [t for t in v.get("transitions") or [] if t.get("kind") == "WITHDRAWN"]
            and count_events(base, ref, "WORKFLOW_WITHDRAWN") == 0)


def wd_deal(base, ref, cp_id, rm="rm.user", hold_cp=True):
    """A probe deal: the stub's application names counterparty `cp_id`, whose RM of record is `rm`."""
    stub(apps={ref: app(ref, counterpartyId=cp_id)})
    if hold_cp:
        stub(cp={str(cp_id): {"id": cp_id, "rmId": rm, "kycStatus": "PENDING"}})
    st, b = materialise(base, ref)
    check(f"WD setup: {ref} materialises", st == 200, f"{st} {b}")


def runwd(NR, OFF):
    """The Workflow Tracker's process-level Withdraw case follows the deal withdrawal's owner rule (owner decision
    2026-12-03): only the counterparty's RM of record, read from origination + counterparty-service OUTSIDE the
    write transaction, fail closed. NR runs the defaults (owner-only ON, no override role); OFF boots with
    helix.workflow.withdraw.override-roles=RM_HEAD."""
    print("== WD the owner-only workflow withdraw: owner read before the transaction, fail closed ==")
    other = f"HXWDO-{SUF}"
    st, b = materialise(NR, other)
    check("WD setup: another probe deal materialises", st == 200, f"{st} {b}")
    d1 = f"HXWD1-{SUF}"
    wd_deal(NR, d1, 7201)
    st, b = wd_call(NR, d1, "system.ops-sweep")
    check("WD a system principal is refused by kind (403 naming SYSTEM, a named person's act)",
          st == 403 and "SYSTEM" in msg(b) and "named person" in msg(b), f"{st} {msg(b)[:240]}")
    for who, why in (("credit.officer", "a WORKFLOW_ADVANCE holder who is not the owner"),
                     ("rm.head", "an RM head (no override role at the default; it reassigns instead)")):
        st, b = wd_call(NR, d1, who)
        check(f"WD {why} is 403 naming the owner rm.user and the REASSIGN remedy",
              st == 403 and "'rm.user'" in msg(b) and "REASSIGN" in msg(b), f"{st} {msg(b)[:240]}")
    stub(fail=[r"^/api/counterparties/7201$"])
    try:
        st, b = wd_call(NR, d1, "rm.user")
    finally:
        stub(fail=[])
    check("WD counterparty-service unreadable: the owner's own withdrawal is 502 naming it (fail closed)",
          st == 502 and "counterparty-service" in msg(b) and "owner-only" in msg(b), f"{st} {msg(b)[:240]}")
    stub(fail=[rf"^/api/applications/{d1}$"])
    try:
        st, b = wd_call(NR, d1, "rm.user")
    finally:
        stub(fail=[])
    check("WD origination unreadable: 502 naming origination-service (fail closed)",
          st == 502 and "origination-service" in msg(b) and "owner-only" in msg(b), f"{st} {msg(b)[:240]}")
    check("WD every refusal so far wrote nothing (ACTIVE, no WITHDRAWN row, no WORKFLOW_WITHDRAWN line)",
          wd_untouched(NR, d1), str((view(NR, d1) or {}).get("instance")))

    d0 = f"HXWD0-{SUF}"                      # an instance whose deal origination does not hold
    st, b = materialise(NR, d0)
    check("WD setup: an instance with no deal of record materialises", st == 200, f"{st} {b}")
    st, b = wd_call(NR, d0, "rm.user")
    check("WD no deal of record: 404 naming the missing application (no owner can be named)",
          st == 404 and "holds no application" in msg(b) and wd_untouched(NR, d0), f"{st} {msg(b)[:240]}")
    d2 = f"HXWD2-{SUF}"
    wd_deal(NR, d2, 7202, hold_cp=False)
    st, b = wd_call(NR, d2, "rm.user")
    check("WD a counterparty counterparty-service does not hold: 404 naming it",
          st == 404 and "#7202" in msg(b) and wd_untouched(NR, d2), f"{st} {msg(b)[:240]}")
    d3 = f"HXWD3-{SUF}"
    wd_deal(NR, d3, 7203, rm=None)
    st, b = wd_call(NR, d3, "rm.user")
    check("WD a counterparty with no RM of record: 403 saying an RM head assigns an owner first",
          st == 403 and "records no owning RM" in msg(b) and "RM head assigns" in msg(b) and wd_untouched(NR, d3),
          f"{st} {msg(b)[:240]}")

    # The owner's withdrawal while its counterparty read is SLOW (under the reader's bound): the read happens before
    # the write transaction opens, so another deal's read is served meanwhile; the withdrawal then lands.
    under_slow_upstream(NR, "owner withdraw (the owner's counterparty read slow)", lambda: wd_call(NR, d1, "rm.user"),
                        other, 200, delay=[(r"^/api/counterparties/7201$", SLOW_OWNER)], lapse=False)
    ev1 = [e for e in audit_of(NR, d1) if e.get("eventType") == "WORKFLOW_WITHDRAWN"]
    check("WD the owner's withdrawal: one line, HUMAN rm.user, withdrawAuthority OWNER, owningRm rm.user",
          len(ev1) == 1 and ev1[0].get("actorType") == "HUMAN" and ev1[0].get("actor") == "rm.user"
          and (ev1[0].get("detail") or {}).get("withdrawAuthority") == "OWNER"
          and (ev1[0].get("detail") or {}).get("owningRm") == "rm.user", str(ev1)[:400])
    st, b = wd_call(NR, d1, "rm.user")
    check("WD a second withdrawal is 409 (terminal), decided before any owner read", st == 409, f"{st} {msg(b)[:200]}")

    # The rule follows the RM of record as it stands at each withdrawal (an accepted REASSIGN moves rmId), never a
    # cached owner: the stub moves the counterparty to credit.officer, as counterparty-service does on acceptance.
    d4 = f"HXWD4-{SUF}"
    wd_deal(NR, d4, 7204)
    st, b = wd_call(NR, d4, "credit.officer")
    check("WD before the reassignment the receiving RM is refused, naming the old owner",
          st == 403 and "'rm.user'" in msg(b), f"{st} {msg(b)[:200]}")
    stub(cp={"7204": {"id": 7204, "rmId": "credit.officer", "kycStatus": "PENDING"}})
    st, b = wd_call(NR, d4, "rm.user")
    check("WD after the reassignment the OLD owner is refused, naming the new one",
          st == 403 and "'credit.officer'" in msg(b) and wd_untouched(NR, d4), f"{st} {msg(b)[:200]}")
    st, b = wd_call(NR, d4, "credit.officer")
    check("WD ...and the NEW owner withdraws (200 WITHDRAWN)",
          st == 200 and (b or {}).get("status") == "WITHDRAWN", f"{st} {msg(b)[:200]}")

    # OFF boots with override-roles=RM_HEAD: a holder withdraws a deal it does not own WITHOUT the owner being read
    # (the counterparty read is failing and the withdrawal still lands); a non-holder's refusal names the role.
    d5 = f"HXWD5-{SUF}"
    wd_deal(OFF, d5, 7205)
    st, b = wd_call(OFF, d5, "credit.officer")
    check(f"WD override engine: a non-owner without {WD_OVERRIDE_ROLE} is 403 naming the owner and the override role",
          st == 403 and "'rm.user'" in msg(b) and WD_OVERRIDE_ROLE in msg(b), f"{st} {msg(b)[:240]}")
    stub(fail=[r"^/api/counterparties/7205$"])
    try:
        st, b = wd_call(OFF, d5, "rm.head")
    finally:
        stub(fail=[])
    ev5 = [e for e in audit_of(OFF, d5) if e.get("eventType") == "WORKFLOW_WITHDRAWN"]
    check(f"WD override engine: an {WD_OVERRIDE_ROLE} holder withdraws a deal it does not own (200), admitted by the"
          " role alone — the owner is not read (its counterparty read is failing) and the trail says OVERRIDE_ROLE",
          st == 200 and len(ev5) == 1 and (ev5[0].get("detail") or {}).get("withdrawAuthority") == "OVERRIDE_ROLE"
          and "owningRm" not in (ev5[0].get("detail") or {}), f"{st} {msg(b)[:200]} {ev5}"[:500])


def cad_case(i, status, created, decision_id=None):
    c = {"id": i, "status": status, "createdAt": created}
    if decision_id is not None:
        c["decisionId"] = decision_id
    return c


def cad_line(et, at, case_id=None, decision_id=None, actor="cad.checker"):
    e = {"eventType": et, "occurredAt": at, "actor": actor}
    if case_id is not None:
        e["detail"] = {"caseId": case_id, "decisionId": decision_id}
    return e


def run303(NR, OFF):
    print("== #303 a CAD act binds to its case's decisionId ==")
    for base, tag in ((NR, "NR"), (OFF, "OFF")):
        r = f"HX303A{tag[0]}-{SUF}"
        good(r)
        ev(base, r, "CREDIT_DECISION_ROUTED", "decision:1")
        stub(history={r: [APPROVED_1]})
        ev(base, r, "CREDIT_DECISION_DECIDED", "decision:1")
        stub(history={r: [APPROVED_1, dec(2, "PENDING_APPROVAL", created="2026-11-08T09:00:00Z")]})
        st_r, b_r = ev(base, r, "CREDIT_DECISION_ROUTED", "decision:2")
        # The case for decision #1 was opened LATE — after the re-route — so its createdAt does not predate the
        # re-arm: the time rule cannot see that it belongs to the superseded decision.
        stub(cad={r: [cad_case(61, "COMPLETED", "2026-11-09T10:00:00Z", 1)]},
             audit={r: [cad_line("CAD_COMPLETED", "2026-11-10T09:00:00Z", 61, 1)]})
        st, b = ev(base, r, "CAD_COMPLETED", "cad:61")
        docs = by_role(view(base, r), "DOCUMENTATION")
        check(f"#303 {tag} setup: the re-route to decision #2 is recorded", st_r == 200, f"{st_r} {b_r}")
        check(f"#303 {tag}: a case opened after the re-route FOR superseded decision #1 is STALE_EVIDENCE",
              st == 200 and b.get("outcome") == "STALE_EVIDENCE", f"{st} {b}")
        check(f"#303 {tag}: DOCUMENTATION is not closed by it", docs["status"] != "COMPLETE",
              f"{docs['status']} {docs.get('evidenceRef')}")
        lines = [e for e in audit_of(base, r) if e.get("eventType") == "WORKFLOW_EVIDENCE_STALE"
                 and (e.get("detail") or {}).get("evidenceRef") == "cad:61"]
        check(f"#303 {tag}: the stale line records the case's decision binding",
              lines and lines[-1]["detail"].get("cycleDecisionId") == "1", [e.get("detail") for e in lines])

    r = f"HX303AN-{SUF}"
    d2 = dec(2, "DECIDED", "APPROVE", decided_by="credit.officer", created="2026-11-08T09:00:00Z",
             decided="2026-11-09T08:00:00Z")
    stub(history={r: [APPROVED_1, d2]})
    st, b = ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:2")
    appr = by_role(view(NR, r), "APPROVAL")
    check("#303 setup: decision #2 closes APPROVAL (its decision of record is decision:2)",
          st == 200 and appr["status"] == "COMPLETE" and appr.get("evidenceRef") == "decision:2",
          f"{st} {b} {appr['status']} {appr.get('evidenceRef')}")
    stub(cad={r: [cad_case(61, "COMPLETED", "2026-11-09T10:00:00Z", 1),
                  cad_case(63, "COMPLETED", "2026-11-09T12:00:00Z", 2)]},
         audit={r: [cad_line("CAD_COMPLETED", "2026-11-10T09:00:00Z", 61, 1),
                    cad_line("CAD_COMPLETED", "2026-11-11T09:00:00Z", 63, 2),
                    cad_line("CAD_COMPLETED", "2026-11-12T09:00:00Z", 66, 2)]})
    st, b = ev(NR, r, "CAD_COMPLETED", "cad:61")
    docs = by_role(view(NR, r), "DOCUMENTATION")
    check("#303: the superseded decision's case stays STALE once decision #2 is of record",
          st == 200 and b.get("outcome") == "STALE_EVIDENCE" and docs["status"] != "COMPLETE",
          f"{st} {b} {docs['status']}")
    st, b = ev(NR, r, "CAD_COMPLETED", "cad:63")
    docs = by_role(view(NR, r), "DOCUMENTATION")
    check("#303: the case of the decision of record (#2) is EVIDENCED and closes DOCUMENTATION",
          st == 200 and b.get("outcome") == "EVIDENCED" and docs["status"] == "COMPLETE"
          and docs.get("evidenceRef") == "cad:63", f"{st} {b} {docs['status']} {docs.get('evidenceRef')}")
    check("#303: the case's act reads its OWN audit line (case 63's, not a later line of case 66)",
          isinstance(b, dict) and str(b.get("occurredAt", "")).startswith("2026-11-11"), b.get("occurredAt")
          if isinstance(b, dict) else b)

    r = f"HX303D-{SUF}"
    good(r)
    stub(history={r: [APPROVED_1]}, cad={r: [cad_case(64, "COMPLETED", "2026-11-07T10:00:00Z", 1)]},
         audit={r: [cad_line("CAD_COMPLETED", "2026-11-08T09:00:00Z", 64, 1)]})
    st, b = ev(NR, r, "CAD_COMPLETED", "cad:64")
    v = view(NR, r) if st == 200 else None
    appr, docs = (by_role(v, "APPROVAL"), by_role(v, "DOCUMENTATION")) if v else ({}, {})
    check("#303: as the FIRST act, its own catch-up closes APPROVAL with decision #1, so the case bound to #1 is"
          " current", st == 200 and b.get("outcome") == "EVIDENCED" and appr.get("evidenceRef") == "decision:1"
          and docs.get("status") == "COMPLETE", f"{st} {b} {appr.get('evidenceRef')} {docs.get('status')}")

    r = f"HX303E-{SUF}"
    good(r)
    ev(NR, r, "CREDIT_DECISION_ROUTED", "decision:1")
    ak = by_role(view(NR, r), "APPROVAL")["stageKey"]
    st1, _ = call(NR, "POST", f"/api/workflow/instances/{r}/approval-gates",
                  {"stageKey": ak, "quorum": 1, "excludedActor": "credit.ops", "note": "convened"},
                  actor="credit.officer")
    st2, _ = call(NR, "POST", f"/api/workflow/instances/{r}/approval-gates/{ak}/record",
                  {"outcome": "APPROVE", "rationale": "sanctioned"}, actor="cro")
    appr = by_role(view(NR, r), "APPROVAL")
    check("#303 setup: the committee gate's vote closes APPROVAL (basis GATE, no decision reference)",
          st1 == 200 and st2 == 200 and appr["status"] == "COMPLETE" and appr.get("completionBasis") == "GATE",
          f"{st1} {st2} {appr['status']} {appr.get('completionBasis')}")
    stub(history={r: [APPROVED_1]})
    ev(NR, r, "CREDIT_DECISION_DECIDED", "decision:1")
    stub(cad={r: [cad_case(65, "COMPLETED", "2026-11-07T10:00:00Z", 1)]},
         audit={r: [cad_line("CAD_COMPLETED", "2026-11-08T09:00:00Z", 65, 1)]})
    st, b = ev(NR, r, "CAD_COMPLETED", "cad:65")
    docs = by_role(view(NR, r), "DOCUMENTATION")
    check("#303: APPROVAL closed by the gate (no decision ref) keeps the time rule: the case is current",
          st == 200 and b.get("outcome") == "EVIDENCED" and docs["status"] == "COMPLETE", f"{st} {b} {docs['status']}")


def run305(OFF):
    print("== #305 the evidence request's total deadline: past it, 502 with nothing written ==")
    r = f"HX305-{SUF}"
    good(r)
    stub(delay=[(r"^/api/risk/", 2.6), (r"^/api/counterparties/", 2.6)])
    t0 = time.time()
    st, b = ev(OFF, r, "CREDIT_DECISION_ROUTED", "decision:1")
    secs = time.time() - t0
    stub(delay=[])
    check(f"#305 a slow-but-answering owner past the {DEADLINE_MS} ms deadline is 502 EVIDENCE_DEADLINE",
          st == 502 and "EVIDENCE_DEADLINE" in msg(b), f"{st} {b} {secs:.1f}s")
    st_v, _ = call(OFF, "GET", f"/api/workflow/instances/{r}")
    check("#305 nothing was written: no instance", st_v == 404, st_v)
    check("#305 nothing was written: no stage row", tasks_of(OFF, r) == [], tasks_of(OFF, r))
    check("#305 nothing was written: no audit line for the deal", audit_of(OFF, r) == [],
          [e.get("eventType") for e in audit_of(OFF, r)])
    stub(delay=[(r"^/api/risk/", 1.0)])
    st, b = ev(OFF, r, "CREDIT_DECISION_ROUTED", "decision:1")
    stub(delay=[])
    check("#305 a slow owner inside the deadline still has the act applied",
          st == 200 and b.get("outcome") == "EVIDENCED", f"{st} {b}")


def run304(DIS):
    print("== #304 the system-mirror close with stagesThrough closes an engine-minted STAGE row ==")
    r = f"HX304-{SUF}"
    st, b = materialise(DIS, r)
    rows = open_rows(DIS, r, "S0")
    check("#304 setup: materialising mints one open engine STAGE_S0 row",
          st == 200 and len(rows) == 1 and (rows[0].get("payload") or {}).get("source") == "WORKFLOW_STAGE_ENTRY",
          f"{st} {[(t.get('status'), (t.get('payload') or {}).get('source')) for t in rows]}")
    row = rows[0]["taskRef"] if rows else None
    st, b = ev(DIS, r, "CREDIT_DECISION_ROUTED", "decision:1")
    check("#304 setup: the evidence path is switched off here, so nothing else can close the row",
          st == 409 and "EVIDENCE_DISABLED" in msg(b), f"{st} {b}")
    st, m = call(DIS, "POST", "/api/tasks",
                 {"subjectType": "CreditDecision", "subjectRef": r, "taskType": "CREDIT_DECISION_APPROVAL",
                  "queueKey": "approval.queue", "dedupeKey": "DEC:1",
                  "payload": {"decisionId": 1, "mirroredBy": DEC}}, actor=DEC)
    check("#304 setup: decision-service's own approval mirror exists (as TaskClient opens it)",
          st == 200 and isinstance(m, dict) and m.get("taskRef"), f"{st} {m}")
    close = {"subjectType": "CreditDecision", "subjectRef": r, "taskType": "CREDIT_DECISION_APPROVAL",
             "dedupeKey": "DEC:1", "onBehalfOf": "credit.officer", "domainAct": "CREDIT_DECISION_DECIDED",
             "note": "decision #1 APPROVE", "stagesThrough": "S0"}
    st, b = call(DIS, "POST", "/api/tasks/mirror/close", close, actor="credit.officer")
    still = [t for t in stage_rows(DIS, r, "S0") if t.get("taskRef") == row]
    check("#304 a person posting the system-mirror close is 403 and the row stays open",
          st == 403 and still and still[0].get("status") in ("OPEN", "ASSIGNED"),
          f"{st} {[t.get('status') for t in still]}")
    st, b = call(DIS, "POST", "/api/tasks/mirror/close", close, actor=DEC)
    swept = [t.get("taskRef") for t in (b.get("stageRowsClosed") or [])] if isinstance(b, dict) else []
    check("#304 the SERVICE close with stagesThrough names the engine row in stageRowsClosed",
          st == 200 and row is not None and row in swept, f"{st} {str(b)[:400]}")
    check("#304 the decision's own mirror closed with it", isinstance(b, dict) and b.get("outcome") == "COMPLETED",
          b.get("outcome") if isinstance(b, dict) else b)
    t = next((x for x in stage_rows(DIS, r, "S0") if x.get("taskRef") == row), {})
    p = t.get("payload") or {}
    check("#304 the row reads COMPLETED on behalf of the named human, closed by the service on the mirror path",
          t.get("status") == "COMPLETED" and p.get("onBehalfOf") == "credit.officer" and p.get("completedBy") == DEC
          and p.get("completionPath") == "SYSTEM_MIRROR", f"{t.get('status')} {p}")
    check("#304 the engine's stage itself is untouched (the row is the queue's view of it)",
          stage_of(view(DIS, r), "S0").get("status") == "IN_PROGRESS", stage_of(view(DIS, r), "S0").get("status"))


if __name__ == "__main__":
    main()
