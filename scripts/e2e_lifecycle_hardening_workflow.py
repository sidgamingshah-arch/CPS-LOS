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
         "fail": [], "slowPool": 0}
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
        for f in fails:
            if re.search(f, p):
                return self.send(500, {"message": "stub outage on " + p})
        if p.startswith("/api/masters/") or p.startswith("/api/rulepacks") or p.startswith("/api/governance") \
                or p.startswith("/api/users") or p.startswith("/api/jurisdictions"):
            if "ASSIGNMENT_POOL" in p and slow:
                time.sleep(slow)
            try:
                with urllib.request.urlopen(CONFIG_BASE + self.path, timeout=30) as r:
                    return self.send(r.status, raw=r.read())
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
            if k in ("fail", "slowPool"):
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
    p = subprocess.Popen(["java", "-jar", jar, *args], env=env, stdout=log, stderr=subprocess.STDOUT)
    PROCS.append(p)
    return p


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


def main():
    global CONFIG_BASE
    for j in (WF_JAR, CONFIG_JAR):
        if not os.path.exists(j):
            print(f"== {SUITE}: missing jar {j} ==")
            sys.exit(1)
    work = tempfile.mkdtemp(prefix="lc-hardening-wf-")
    cp, sp, wn, wo = free_port(), free_port(), free_port(), free_port()
    for d in ("config", "wf-nr", "wf-off"):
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
        boot("wf-nr", WF_JAR, wn, os.path.join(work, "wf-nr"),
             dict(up, HELIX_WORKFLOW_EVIDENCE_CATCH_UP="NOT_RECORDED"), quiet)
        boot("wf-off", WF_JAR, wo, os.path.join(work, "wf-off"),
             dict(up, HELIX_WORKFLOW_EVIDENCE_CATCH_UP="OFF"), quiet)
        if not (wait_health(wn) and wait_health(wo)):
            print(f"== {SUITE}: a private workflow-service did not start (logs under {work}) ==")
            sys.exit(1)
        run(f"http://127.0.0.1:{wn}", f"http://127.0.0.1:{wo}")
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


if __name__ == "__main__":
    main()
