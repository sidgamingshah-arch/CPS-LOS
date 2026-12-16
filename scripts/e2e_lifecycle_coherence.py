#!/usr/bin/env python3
"""e2e_lifecycle_coherence — the application lifecycle and the workflow engine DERIVED from domain evidence
(P0-1a / P0-1b; docs/LIFECYCLE-PLAN.md §10.1).

The binding Correction (REVIEW-ASSESSMENT (i)#1), asserted directly:
  * no caller types a status: a route / decide moves the application only through origination's SERVICE-only
    POST /api/applications/{ref}/lifecycle {event, decisionId}, which RE-READS decision-service's history and
    DERIVES the target; every other body key is ignored and echoed in ignoredFields;
  * a forged {"event":"DECIDED","outcome":"APPROVE"} on a PENDING deal is 403 (a person, a non-caller service) or
    409 LIFECYCLE_EVENT_MISMATCH naming ROUTED (the caller) and NOTHING moves: status, basis, audit, rating, pricing;
  * the engine closes stages COMPLETE/EVIDENCED only from evidence it RE-FETCHED from the owner (attributedTo the
    domain human, completedBy the SYSTEM recorder); a fabricated or foreign evidenceRef is 409 and closes nothing;
  * reconcile accepts no status / evidence: a reconcile carrying an evidenceRef is 400 and every stage row and
    every STAGE_* work item is byte-identical.

Sections (plan §10.1): A route · B lock texts · C forged lifecycle (literal) · D decide APPROVE · E forged and
fabricated evidence · F CAD -> limits, SME · G REFER rework · H DECLINE · I WITHDRAWN while pending · J fail-loud ·
K committee · L reconcile and staleness · M private boots (incl. the ADMIN audit kind, M1/N, and M6: the ADMIN
fixture can never relabel a LIFECYCLE status) · N typed PATCH refused on the shared stack · O queue truth · P safety
contract.

Runs on the run-all.sh stack (the SHIPPED status-PATCH mode WITHDRAW_ONLY since P0-2c — run-all.sh no longer
exports ADMIN; HELIX_WORKFLOW_EVIDENCE_CATCH_UP=NOT_RECORDED). On the shared stack a typed non-WITHDRAWN status
PATCH is asserted 409 STATUS_IS_DERIVED (J, L, N); the ADMIN fixture rules (audited under the caller's real kind,
basis ADMIN_PATCH, the fence) are asserted on M1's PRIVATE ADMIN boot, and the legacy typed-DISBURSED row (M1 types
it, M2 — WITHDRAW_ONLY over the same data dir — asserts reconcile reports it ILLEGAL_TRANSITION drift and the ROUTED
event is 409 ILLEGAL_TRANSITION, nothing moved) on M1 -> M2. `--shared-patch-mode ADMIN` (or the env
HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN) declares a legacy ADMIN shared stack and runs the old typed-fixture
legs (J's refused sync, L's DRIFT_NO_DECISION, N's audit kind) instead. `--only M` runs just the private boots (origination / workflow jars on OS-assigned ports; the
stack's config / counterparty / risk / decision / origination are read-only upstreams). Registered in
run_regression.py just before e2e_lifecycle_rekyc (which must stay last).
"""
import argparse
import http.server
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUF = str(int(time.time() * 1000))[-7:]
PASS, FAIL = 0, 0
DECISION_SVC = "system.decision-service"
ORIGINATION_SVC = "system.origination-service"
WORKFLOW_SVC = "system.workflow-service"
RISK_SVC = "system.risk-service"
OPEN = ("OPEN", "ASSIGNED")
ENGINE_PATH = "ENGINE_STAGE_CLOSED"
MIRROR_PATH = "SYSTEM_MIRROR"
# The stack's own services, as read-only upstreams of a PRIVATE boot (never written by this suite's boots).
STACK = {"CONFIG_SERVICE_URL": "http://localhost:8081", "COUNTERPARTY_SERVICE_URL": "http://localhost:8082",
         "ORIGINATION_SERVICE_URL": "http://localhost:8083", "RISK_SERVICE_URL": "http://localhost:8084",
         "DECISION_SERVICE_URL": "http://localhost:8085", "LIMIT_SERVICE_URL": "http://localhost:8088",
         "WORKFLOW_SERVICE_URL": "http://localhost:8089"}
PRE_APPROVAL_EVIDENCED = ["INTAKE", "KYC_CDD", "SPREADING", "SPREAD_CONFIRM", "RATING", "CAPITAL_PROJECTION"]
NOT_RECORDED_GAPS = ["PRICING", "CREDIT_PROPOSAL"]

ap = argparse.ArgumentParser()
ap.add_argument("--only", default="ABCDEFGHIJKLMNOP", help="section letters to run (default: all)")
ap.add_argument("--shared-patch-mode", default=os.environ.get("HELIX_ORIGINATION_STATUS_PATCH_MODE") or "WITHDRAW_ONLY",
                choices=["WITHDRAW_ONLY", "ADMIN"],
                help="the status-PATCH mode the SHARED stack is declared to run (default: the shipped WITHDRAW_ONLY, "
                     "what run-all.sh starts since P0-2c)")
ARGS = ap.parse_args()
SHARED_ADMIN = ARGS.shared_patch_mode == "ADMIN"
ONLY = set(ARGS.only.upper())
LAST_HEADERS = {}


# ------------------------------------------------------------------------------------------ plumbing

def call(method, path, body=None, actor=None, base=None, raw=None, timeout=60):
    """(status, json-or-text). The response headers are kept in LAST_HEADERS."""
    global LAST_HEADERS
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            LAST_HEADERS = {k.lower(): v for k, v in r.headers.items()}
            txt = r.read().decode()
            try:
                return r.status, (json.loads(txt) if txt else None)
            except ValueError:
                return r.status, txt
    except urllib.error.HTTPError as e:
        LAST_HEADERS = {k.lower(): v for k, v in (e.headers or {}).items()}
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except ValueError:
            return e.code, txt
    except Exception as e:   # connection refused / timeout: a status the checks can read
        LAST_HEADERS = {}
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:900]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:900]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def canon(o):
    return json.dumps(o, sort_keys=True)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or json.dumps(b))
    return str(b)


def lifecycle_header():
    return LAST_HEADERS.get("x-helix-lifecycle", "")


def section(letter, title):
    if letter in ONLY:
        print(f"\n== {letter}. {title} ==")
    return letter in ONLY


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _instant(s):
    if not s:
        return None
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        n = 0
        while n < len(rest) and rest[n].isdigit():
            n += 1
        s = f"{head}.{(rest[:n] + '000000')[:6]}{rest[n:]}"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------ reads

def app(ref, base=None):
    st, a = call("GET", f"/origination/api/applications/{q(ref)}" if base is None else f"/api/applications/{q(ref)}",
                 base=base)
    return a if st == 200 and isinstance(a, dict) else {}


def status_triple(a):
    return (a.get("status"), a.get("statusBasis"), a.get("statusDecisionId"))


def orig_audit(ref, base=None):
    path = "/api/audit/subject?type=Application&id=" + q(ref)
    st, rows = call("GET", ("/origination" + path) if base is None else path, base=base)
    return rows if st == 200 and isinstance(rows, list) else []


def events(rows, kind):
    return [e for e in rows if e.get("eventType") == kind]


def decision_audit(ref):
    st, rows = call("GET", f"/decision/api/audit/subject?type=Application&id={q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def wf_view(ref, base=None):
    path = f"/api/workflow/instances/{q(ref)}"
    st, v = call("GET", ("/workflow" + path) if base is None else path, base=base)
    return v if st == 200 and isinstance(v, dict) else {}


def stages_of(v):
    return {s.get("stageKey"): s for s in (v.get("stages") or [])}


EVIDENCE_EVENTS = ("WORKFLOW_STAGE_EVIDENCED", "WORKFLOW_STAGE_NOT_RECORDED", "WORKFLOW_EVIDENCE_RECONCILED",
                   "WORKFLOW_EVIDENCE_REFUSED")


def evidence_trail_check(label, ref, stage_keys, recorder, sg):
    """Finding 204: every WORKFLOW_STAGE_EVIDENCED / NOT_RECORDED line for these stages is audit.engine (actorType
    SYSTEM, actor engine) with detail.recordedBy = the caller; an EVIDENCED line's detail.attributedTo / Kind equal
    the stage row's; and no evidence-event line on the deal is HUMAN (§5.9: never an audit.human for an evidence
    close)."""
    aud = wf_audit(ref)
    lines = [e for e in aud if e.get("eventType") in ("WORKFLOW_STAGE_EVIDENCED", "WORKFLOW_STAGE_NOT_RECORDED")
             and (e.get("detail") or {}).get("stageKey") in stage_keys]
    bad = []
    for e in lines:
        d = e.get("detail") or {}
        row = sg.get(d.get("stageKey")) or {}
        ok = e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" and d.get("recordedBy") == recorder
        if e.get("eventType") == "WORKFLOW_STAGE_EVIDENCED":
            ok = ok and (d.get("attributedTo") or None) == row.get("attributedTo") \
                and (d.get("attributedToKind") or None) == row.get("attributedToKind")
        if not ok:
            bad.append((e.get("eventType"), e.get("actor"), e.get("actorType"), d))
    keyed = {(e.get("detail") or {}).get("stageKey") for e in lines}
    human = [e.get("eventType") for e in aud if e.get("eventType") in EVIDENCE_EVENTS and e.get("actorType") == "HUMAN"]
    check(f"{label}: every WORKFLOW_STAGE_EVIDENCED / NOT_RECORDED line for {', '.join(stage_keys)} is audit.engine "
          f"(SYSTEM, actor engine), recordedBy {recorder}, attributed as the stage row; no evidence line is HUMAN",
          lines and set(stage_keys) <= keyed and not bad and not human,
          {"missing": sorted(set(stage_keys) - keyed), "bad": bad[:3], "human": human})


def wf_audit(ref):
    st, rows = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def tasks_for(subject_type, ref):
    st, t = call("GET", f"/workflow/api/tasks/subject?type={q(subject_type)}&ref={q(ref)}")
    return t if st == 200 and isinstance(t, list) else []


def pl(t):
    return (t or {}).get("payload") or {}


def stage_items(ref):
    return [t for t in tasks_for("WorkflowInstance", ref) if str(t.get("taskType") or "").startswith("STAGE_")]


def engine_closed(t, on_behalf, status="COMPLETED"):
    p = pl(t)
    return ((t or {}).get("status") == status and p.get("completedBy") == WORKFLOW_SVC
            and p.get("onBehalfOf") == on_behalf and p.get("completionPath") == ENGINE_PATH)


def brief(t):
    return {k: (t or {}).get(k) for k in ("taskRef", "taskType", "status", "assignee", "dedupeKey")} | {
        k: pl(t).get(k) for k in ("completedBy", "onBehalfOf", "domainAct", "completionPath")}


def risk_snapshot(ref):
    """The authoritative rating / capital / pricing of record (the safety contract's figures)."""
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    st2, r = call("GET", f"/risk/api/risk/{q(ref)}/rating")
    return canon({"summary": s if st == 200 else st, "rating": r if st2 == 200 else st2})


def history(ref):
    st, h = call("GET", f"/decision/api/decisions/{q(ref)}/history")
    return h if st == 200 and isinstance(h, list) else []


def lifecycle_post(ref, body, actor, base=None):
    path = f"/api/applications/{q(ref)}/lifecycle"
    return call("POST", ("/origination" + path) if base is None else path, body, actor=actor, base=base)


def evidence_post(ref, body, actor, base=None):
    path = f"/api/workflow/instances/{q(ref)}/evidence"
    return call("POST", ("/workflow" + path) if base is None else path, body, actor=actor, base=base)


def patch_status(ref, status, actor, base=None):
    path = f"/api/applications/{q(ref)}/status"
    return call("PATCH", ("/origination" + path) if base is None else path, {"status": status}, actor=actor,
                base=base)


def typed_patch_refused(label, ref, status, actor):
    """WITHDRAW_ONLY on the shared stack (P0-2c): a typed non-WITHDRAWN status PATCH is 409 STATUS_IS_DERIVED, the
    status / basis / decision id are unchanged and no APPLICATION_STATUS_CHANGED line is written."""
    before = status_triple(app(ref))
    n0 = len(events(orig_audit(ref), "APPLICATION_STATUS_CHANGED"))
    st, b = patch_status(ref, status, actor)
    after = status_triple(app(ref))
    n1 = len(events(orig_audit(ref), "APPLICATION_STATUS_CHANGED"))
    check(f"{label}: a typed {status} PATCH as {actor} on the shared stack is 409 STATUS_IS_DERIVED (WITHDRAW_ONLY), "
          f"the status unchanged {before[:2]} and nothing audited as a status change",
          st == 409 and "STATUS_IS_DERIVED" in msg(b) and after == before and n1 == n0,
          f"{st} {msg(b)} {before} -> {after} changes {n0} -> {n1}")
    return st, b


# ------------------------------------------------------------------------------------------ fixtures

def line(v):
    return {"value": v, "sourceDocument": f"lifecycle_{SUF}.pdf", "sourcePage": "P12", "coordinates": "tbl1",
            "confidence": 0.97}


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9,
           2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9,
           0.2e9, 2.5e9, 0.6e9)]}

CONFIRMER = {"RM_HEAD": "rm.head", "CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee",
             "CRO": "cro"}
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]
TOUCHED = []          # every deal this suite built (section O)
SNAP = {}             # ref -> the authoritative risk snapshot taken once its pricing was computed (section P)


def counterparty(tag, segment="MID_CORPORATE", verify=True):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Lifecycle {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"LC{tag}{SUF}",
        "jurisdiction": "IN-RBI", "segment": segment, "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    if verify:
        call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
             {"incorporationDate": "2015-06-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
             actor="rm.user")
        st, v = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
        cp = must(st, v, f"kyc verify {tag}")
    return cp


def new_deal(tag, amount=45_000_000, segment="MID_CORPORATE", rate=True, price=True, spread=True, verify=True,
             wc_facility=False):
    """counterparty (KYC VERIFIED) -> application -> spread -> confirm -> rate -> confirm rating -> capital ->
    pricing. Returns (cp, ref)."""
    cp = counterparty(tag, segment, verify)
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": segment, "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": 36, "purpose": f"Lifecycle coherence {tag}", "collateralType": "PROPERTY",
        "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    a = must(st, a, f"application {tag}")
    ref = a["reference"]
    TOUCHED.append(ref)
    wc = None
    if wc_facility:
        st, wc = call("POST", f"/origination/api/applications/{ref}/facilities",
                      {"facilityType": "WORKING_CAPITAL", "amount": 5_000_000, "currency": "INR",
                       "tenorMonths": 12, "purpose": "rework line"}, actor="rm.user")
        wc = must(st, wc, f"working-capital facility {tag}")
    if spread:
        must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")[:2],
             f"spread {tag}")
        must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")[:2],
             f"spread confirm {tag}")
    if rate:
        must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")[:2], f"rate {tag}")
        st, sa = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
        sa = must(st, sa, f"scoring approval {tag}")
        who = CONFIRMER.get(str(sa.get("requiredAuthority")), "cro")
        must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=who)[:2], f"rating confirm {tag}")
    if rate and price:
        call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")[:2], f"pricing {tag}")
        SNAP[ref] = risk_snapshot(ref)
    return cp, ref, wc


def committee_members(authority, exclude, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() in {str(x or "").lower() for x in exclude}:
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def route(ref, actor="credit.ops"):
    return call("POST", f"/decision/api/decisions/{q(ref)}/route", actor=actor)


def decide(ref, dec, outcome, rationale="Lifecycle coherence."):
    """Decide the routed decision `dec` with `outcome`: one signatory, or the committee voting until DECIDED.
    Returns (status, final decision, closer, header of the closing call)."""
    body = {"outcome": outcome, "role": dec.get("requiredAuthority"), "rationale": rationale}
    if not dec.get("committeeMode"):
        decider = CONFIRMER.get(str(dec.get("requiredAuthority")), "credit.officer")
        st, d = call("POST", f"/decision/api/decisions/{q(ref)}/decide", body, actor=decider)
        return st, d, decider, lifecycle_header()
    st, d, closer = 0, None, None
    for m in committee_members(dec.get("requiredAuthority"), ["credit.ops", "credit.officer"],
                               dec.get("quorumRequired")):
        st, d = call("POST", f"/decision/api/decisions/{q(ref)}/decide", body, actor=m)
        if st != 200:
            break
        closer = m
        if (d or {}).get("status") == "DECIDED":
            break
    return st, d, closer, lifecycle_header()


def cad_complete(ref, cp_name, checker="cad.maker"):
    st, cad = call("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": cp_name,
                                                       "cpType": "NEW"}, actor="cad.officer")
    cad = must(st, cad, f"CAD initiate {ref}")
    case_id = cad["cadCase"]["id"]
    for it in cad.get("items") or []:
        call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-LC"},
             actor="cad.officer")
    return case_id


def slack_equal(a, b, hours):
    """slaDueAt == enteredAt + slaHours (to the second)."""
    ta, tb = _instant(a), _instant(b)
    return ta is not None and tb is not None and abs((tb - ta) - timedelta(hours=hours)) <= timedelta(seconds=2)


# ------------------------------------------------------------------------------------------ private boots

class Stub:
    """An in-suite decision-service: GET /api/decisions/{ref}/history answers HISTORY[ref] (newest first),
    POST /api/decisions/{ref}/lifecycle/withdrawn is recorded and answered CLOSED, everything else is 404."""

    def __init__(self):
        self.history = {}
        self.calls = []
        stub = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                # The stub closes every connection (HTTP/1.0 handler); say so, or the service's client pools the
                # socket and its next call (the post-commit …/lifecycle/withdrawn) dies on a "Broken pipe".
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                parts = urllib.parse.urlparse(self.path).path.strip("/").split("/")
                if len(parts) == 4 and parts[:2] == ["api", "decisions"] and parts[3] == "history":
                    return self._send(200, stub.history.get(urllib.parse.unquote(parts[2]), []))
                return self._send(404, {"message": f"stub: no {self.path}"})

            def do_POST(self):
                # Read the WHOLE body before answering (the JDK client may send it chunked); an unread body leaves
                # the pooled connection half-consumed and the next call meets a Broken pipe.
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    parts = []
                    while True:
                        size = int(self.rfile.readline().strip().split(b";")[0] or b"0", 16)
                        if size == 0:
                            self.rfile.readline()
                            break
                        parts.append(self.rfile.read(size))
                        self.rfile.readline()
                    body = b"".join(parts).decode()
                else:
                    n = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(n).decode() if n else ""
                parts = urllib.parse.urlparse(self.path).path.strip("/").split("/")
                stub.calls.append({"method": "POST", "path": self.path, "actor": self.headers.get("X-Actor"),
                                   "body": body})
                if len(parts) == 5 and parts[:2] == ["api", "decisions"] and parts[3:] == ["lifecycle", "withdrawn"]:
                    return self._send(200, {"outcome": "CLOSED"})
                return self._send(404, {"message": f"stub: no {self.path}"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()


def jar_of(svc):
    """The private boots' jar: <repo>/<svc>/target/<svc>.jar, or HELIX_COHERENCE_<SVC>_JAR (e.g.
    HELIX_COHERENCE_ORIGINATION_JAR) for a pre-fix / mutant comparison."""
    return (os.environ.get(f"HELIX_COHERENCE_{svc.split('-')[0].upper()}_JAR")
            or os.path.join(ROOT, svc, "target", f"{svc}.jar"))


def boot(svc, env_extra, data_dir, wait=True):
    jar = jar_of(svc)
    port = free_port()
    log = os.path.join(data_dir, f"{svc}-{port}.log")
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, **env_extra)
    fh = open(log, "w")
    proc = subprocess.Popen(["java", "-Xmx384m", "-XX:+UseSerialGC", "-jar", jar, "--helix.notify.sweep-enabled=false"],
                            env=env, stdout=fh, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    if not wait:
        return proc, base, log
    for _ in range(180):
        if proc.poll() is not None:
            return proc, None, log
        try:
            with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                if r.status == 200:
                    return proc, base, log
        except Exception:
            time.sleep(1)
    return proc, None, log


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=30)
    except Exception:
        proc.kill()


def create_private_app(base, cp, tag):
    st, a = call("POST", "/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 10_000_000, "currency": "INR", "tenorMonths": 24, "purpose": f"lifecycle private {tag}",
        "collateralType": "PROPERTY", "collateralValue": 15_000_000, "secured": True}, actor="rm.user", base=base)
    return st, a


def hist_row(i, status, outcome=None, routed_by="credit.ops", decided_by=None, mode="SINGLE_SIGNATORY"):
    return {"id": i, "status": status, "outcome": outcome, "routedBy": routed_by, "decidedBy": decided_by,
            "decisionMode": mode, "committeeMode": False, "routedExposure": 10_000_000,
            "createdAt": "2026-11-01T10:00:00Z", "decidedAt": "2026-11-02T10:00:00Z" if decided_by else None}


# ================================================================================================ the suite

def main():
    stack = any(x in ONLY for x in "ABCDEFGHIJKLNOP")
    A = {}
    if stack:
        st, h = call("GET", "/config/api/jurisdictions")
        if st != 200:
            print(f"  ERROR the stack is not up behind {GW} ({st})")
            sys.exit(1)

    # ---------------------------------------------------------------- A. route
    if section("A", "Route: the status is DERIVED (PENDING_APPROVAL, basis LIFECYCLE); the engine closes from "
                    "re-fetched evidence") and stack:
        cpA, refA, _ = new_deal("A")
        A.update(cp=cpA, ref=refA)
        st, decA = route(refA)
        hdr = lifecycle_header()
        decA = must(st, decA, "route deal A")
        A["dec"] = decA
        a = app(refA)
        check("A: the route DERIVED the status: PENDING_APPROVAL, basis LIFECYCLE, statusDecisionId = the routed id, "
              "statusAttributedTo = the router",
              status_triple(a) == ("PENDING_APPROVAL", "LIFECYCLE", decA["id"])
              and a.get("statusAttributedTo") == decA.get("routedBy"), status_triple(a))
        der = events(orig_audit(refA), "APPLICATION_STATUS_DERIVED")
        d = (der[-1] if der else {}).get("detail") or {}
        check("A: APPLICATION_STATUS_DERIVED is stamped SYSTEM, recordedBy system.decision-service, attributedTo the "
              "router, basisDecisionId the routed id",
              len(der) == 1 and der[0].get("actorType") == "SYSTEM" and d.get("recordedBy") == DECISION_SVC
              and d.get("attributedTo") == decA.get("routedBy") and d.get("to") == "PENDING_APPROVAL"
              and d.get("basisDecisionId") == decA["id"], der)
        check("A: the route response carries X-Helix-Lifecycle naming the application move and the workflow outcome "
              "(the decision body is the authority, unchanged)",
              "application=" in hdr and "PENDING_APPROVAL" in hdr and "workflow=" in hdr, hdr)
        v = wf_view(refA)
        sg = stages_of(v)
        tr = v.get("tracking") or {}
        check("A: precondition — the test stack runs catch-up NOT_RECORDED (run-all.sh)",
              tr.get("catchUpMode") == "NOT_RECORDED", tr.get("catchUpMode"))
        st, vers = call("GET", f"/origination/api/applications/{q(refA)}/spread/versions")
        vers = sorted(vers if st == 200 and isinstance(vers, list) else [], key=lambda x: x.get("versionNo") or 0)
        st, cpnow = call("GET", f"/counterparty/api/counterparties/{cpA['id']}")
        st, rsum = call("GET", f"/risk/api/risk/{q(refA)}")   # the read the engine's RATING fetcher makes
        rat = (rsum or {}).get("rating") if st == 200 and isinstance(rsum, dict) else {}
        expect = {"INTAKE": (vers[0].get("createdBy") if vers else None, "HUMAN"),
                  "KYC_CDD": ((cpnow or {}).get("verifiedBy"), "HUMAN"),
                  "SPREADING": (vers[-1].get("createdBy") if vers else None, "HUMAN"),
                  "SPREAD_CONFIRM": (vers[-1].get("confirmedBy") if vers else None, "HUMAN"),
                  "RATING": ((rat or {}).get("confirmedBy"), "HUMAN"),
                  "CAPITAL_PROJECTION": (None, "SYSTEM")}
        for key in PRE_APPROVAL_EVIDENCED:
            s = sg.get(key) or {}
            who, kind = expect[key]
            check(f"A: {key} is COMPLETE/EVIDENCED, completedBy the SYSTEM recorder, attributedTo the actor its "
                  f"owner records ({who or 'SYSTEM'}, {kind})",
                  s.get("status") == "COMPLETE" and s.get("completionBasis") == "EVIDENCED"
                  and s.get("completedByType") == "SYSTEM" and s.get("completedBy") == DECISION_SVC
                  and s.get("attributedToKind") == kind and (kind == "SYSTEM" or s.get("attributedTo") == who),
                  {k: s.get(k) for k in ("status", "completionBasis", "completedBy", "completedByType",
                                         "attributedTo", "attributedToKind", "evidenceKind")})
        for key in NOT_RECORDED_GAPS:
            if key not in sg and key == "CREDIT_PROPOSAL":
                continue
            s = sg.get(key) or {}
            check(f"A: {key} (no recorded human act) is SKIPPED/NOT_RECORDED — a labelled retirement, never "
                  f"COMPLETE",
                  s.get("status") == "SKIPPED" and s.get("completionBasis") == "NOT_RECORDED", s)
        ap_ = sg.get("APPROVAL") or {}
        inst = v.get("instance") or {}
        check("A: the cursor is APPROVAL, IN_PROGRESS, slaDueAt = enteredAt + its declared slaHours, slaBasis "
              "DECLARED",
              inst.get("currentStageKey") == "APPROVAL" and ap_.get("status") == "IN_PROGRESS"
              and ap_.get("slaBasis") == "DECLARED" and (ap_.get("slaHours") or 0) > 0
              and slack_equal(ap_.get("enteredAt"), ap_.get("slaDueAt"), ap_.get("slaHours") or 0),
              {k: ap_.get(k) for k in ("status", "enteredAt", "slaDueAt", "slaHours", "slaBasis")})
        human_fake = [k for k, s in sg.items() if s.get("status") == "COMPLETE" and s.get("completedByType") == "HUMAN"]
        check("A: no stage reads COMPLETE with completedByType HUMAN (no human wrote any stage of this deal)",
              not human_fake, human_fake)
        evidence_trail_check("A", refA, PRE_APPROVAL_EVIDENCED + [k for k in NOT_RECORDED_GAPS if k in sg],
                             DECISION_SVC, sg)
        intake_rows = [t for t in stage_items(refA) if t.get("taskType") == "STAGE_INTAKE"]
        intake_attr = (sg.get("INTAKE") or {}).get("attributedTo")
        check("A: the STAGE_INTAKE row is COMPLETED by the engine (ENGINE_STAGE_CLOSED) on behalf of INTAKE's own "
              "attributed human (the spread's maker, LIFECYCLE-PLAN §5.5), never the router",
              intake_rows and intake_attr is not None
              and all(engine_closed(t, intake_attr) for t in intake_rows),
              [intake_attr] + [brief(t) for t in intake_rows])
        own = tr.get("owner") or {}
        check("A: tracking.followsEvidence is true and the owner verdict is DOMAIN_ROW naming the DEC: approval row",
              tr.get("followsEvidence") is True and own.get("basis") == "DOMAIN_ROW"
              and (own.get("dedupeKey") == f"DEC:{decA['id']}" or own.get("taskType") == "CREDIT_DECISION_APPROVAL"),
              tr)

    # ---------------------------------------------------------------- B. lock texts
    if section("B", "Lock texts: the routed deal's locks are worded from the decision of record") and A.get("dec"):
        refA, did = A["ref"], A["dec"]["id"]
        st, lk = call("GET", f"/origination/api/applications/{q(refA)}/locks")
        check("B: /locks reads basis DECISION and names the credit decision #id",
              st == 200 and lk.get("basis") == "DECISION" and lk.get("structureLocked") is True
              and lk.get("financialsLocked") is True and any(f"credit decision #{did}" in str(r)
                                                             for r in lk.get("reasons") or []), f"{st} {lk}")
        st, b = call("POST", f"/origination/api/applications/{refA}/spread", SPREAD, actor="analyst.user")
        check("B: a spread write is 409 FINANCIALS_LOCKED naming the decision", st == 409
              and "FINANCIALS_LOCKED" in msg(b) and f"#{did}" in msg(b), f"{st} {msg(b)}")
        st, b = call("POST", f"/origination/api/applications/{refA}/facilities",
                     {"facilityType": "WORKING_CAPITAL", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12,
                      "purpose": "lock probe"}, actor="rm.user")
        check("B: a facility add is 409 STRUCTURE_LOCKED … credit decision #id (", st == 409
              and "STRUCTURE_LOCKED" in msg(b) and f"credit decision #{did} (" in msg(b), f"{st} {msg(b)}")

    # A decided-APPROVE deal of ANOTHER application, for the foreign-id forgery (C) and foreign evidence (E).
    Z = {}
    if stack and any(x in ONLY for x in "CE"):
        cpZ, refZ, _ = new_deal("Z")
        st, decZ = route(refZ)
        decZ = must(st, decZ, "route deal Z")
        st, finZ, _, _ = decide(refZ, decZ, "APPROVE")
        finZ = must(st, finZ, "approve deal Z")
        Z.update(ref=refZ, cp=cpZ, dec=finZ)

    # ---------------------------------------------------------------- C. forged lifecycle
    if section("C", "Forged lifecycle (the Correction, literal): nothing moves") and A.get("dec"):
        refA, did = A["ref"], A["dec"]["id"]
        before = status_triple(app(refA))
        aud0 = orig_audit(refA)
        der0, ref0 = len(events(aud0, "APPLICATION_STATUS_DERIVED")), len(events(aud0, "APPLICATION_LIFECYCLE_REFUSED"))
        snap0 = risk_snapshot(refA)
        literal = {"event": "DECIDED", "outcome": "APPROVE"}
        attempts = 0
        st, b = lifecycle_post(refA, literal, "rm.user")
        attempts += 1
        check("C: the literal {event:DECIDED,outcome:APPROVE} as rm.user is 403 naming application-lifecycle",
              st == 403 and "application-lifecycle" in msg(b), f"{st} {msg(b)}")
        st, b = lifecycle_post(refA, literal, RISK_SVC)
        attempts += 1
        check("C: ...as system.risk-service (a SERVICE, not a lifecycle caller) is 403", st == 403, f"{st} {msg(b)}")
        st, b = lifecycle_post(refA, literal, DECISION_SVC)
        attempts += 1
        check("C: ...as system.decision-service is 409 LIFECYCLE_EVENT_MISMATCH naming the decision of record "
              "#id (PENDING_APPROVAL) and its derived event ROUTED",
              st == 409 and msg(b).startswith("LIFECYCLE_EVENT_MISMATCH") and f"#{did}" in msg(b)
              and "PENDING_APPROVAL" in msg(b) and "ROUTED" in msg(b), f"{st} {msg(b)}")
        variants = [("decisionId = the PENDING id (that row is not DECIDED)", {"event": "DECIDED", "decisionId": did}),
                    ("a fabricated decisionId", {"event": "DECIDED", "decisionId": 999_999_999}),
                    ("a non-numeric decisionId", {"event": "DECIDED", "decisionId": "abc"})]
        if Z.get("dec"):
            variants.append(("ANOTHER deal's DECIDED APPROVE id", {"event": "DECIDED", "decisionId": Z["dec"]["id"]}))
        for what, body in variants:
            st, b = lifecycle_post(refA, body, DECISION_SVC)
            attempts += 1
            check(f"C: {what} as system.decision-service is 409", st == 409, f"{st} {msg(b)}")
        aud1 = orig_audit(refA)
        check("C: after every attempt the status is STILL PENDING_APPROVAL with the same basis and decision id",
              status_triple(app(refA)) == before == ("PENDING_APPROVAL", "LIFECYCLE", did), status_triple(app(refA)))
        check("C: no new APPLICATION_STATUS_DERIVED line; one APPLICATION_LIFECYCLE_REFUSED line per attempt",
              len(events(aud1, "APPLICATION_STATUS_DERIVED")) == der0
              and len(events(aud1, "APPLICATION_LIFECYCLE_REFUSED")) == ref0 + attempts,
              (der0, len(events(aud1, "APPLICATION_STATUS_DERIVED")), ref0, attempts,
               len(events(aud1, "APPLICATION_LIFECYCLE_REFUSED"))))
        check("C: the rating and pricing JSON are byte-identical", risk_snapshot(refA) == snap0)
        st, b = lifecycle_post(refA, {"event": "ROUTED", "decisionId": did, "outcome": "APPROVE", "status": "APPROVED"},
                               DECISION_SVC)
        check("C: {event:ROUTED, decisionId, outcome:APPROVE, status:APPROVED} as decision-service is 200 NO_CHANGE "
              "with ignoredFields ⊇ [outcome, status]",
              st == 200 and (b or {}).get("outcome") == "NO_CHANGE"
              and {"outcome", "status"} <= set((b or {}).get("ignoredFields") or [])
              and status_triple(app(refA)) == before, f"{st} {b}")

    # ---------------------------------------------------------------- D. decide APPROVE
    if section("D", "Decide APPROVE (officer ≠ router): APPROVED; APPROVAL EVIDENCED to the decider") and A.get("dec"):
        refA, decA = A["ref"], A["dec"]
        st, fin, decider, hdr = decide(refA, decA, "APPROVE", "Within delegation.")
        fin = must(st, fin, "approve deal A")
        A["fin"], A["decider"] = fin, decider
        a = app(refA)
        check("D: the decide DERIVED APPROVED (basis LIFECYCLE, the same decision id, attributed to the decider)",
              status_triple(a) == ("APPROVED", "LIFECYCLE", decA["id"]) and a.get("statusAttributedTo") == decider,
              (status_triple(a), a.get("statusAttributedTo")))
        v = wf_view(refA)
        sg = stages_of(v)
        apr = sg.get("APPROVAL") or {}
        check("D: APPROVAL is COMPLETE/EVIDENCED attributed to the decider (HUMAN), completedBy "
              "system.decision-service, completedByType SYSTEM",
              apr.get("status") == "COMPLETE" and apr.get("completionBasis") == "EVIDENCED"
              and apr.get("attributedTo") == decider and apr.get("attributedToKind") == "HUMAN"
              and apr.get("completedBy") == DECISION_SVC and apr.get("completedByType") == "SYSTEM", apr)
        evidence_trail_check("D", refA, ["APPROVAL"], DECISION_SVC, sg)
        doc = sg.get("DOCUMENTATION") or {}
        check("D: the cursor is DOCUMENTATION with a fresh declared SLA (slaDueAt = enteredAt + slaHours)",
              (v.get("instance") or {}).get("currentStageKey") == "DOCUMENTATION"
              and doc.get("status") == "IN_PROGRESS" and doc.get("slaBasis") == "DECLARED"
              and slack_equal(doc.get("enteredAt"), doc.get("slaDueAt"), doc.get("slaHours") or 0), doc)
        docrows = [t for t in stage_items(refA) if t.get("taskType") == "STAGE_DOCUMENTATION" and t.get("status") in OPEN]
        own = (v.get("tracking") or {}).get("owner") or {}
        check("D: an open STAGE_DOCUMENTATION row exists and the owner verdict is STAGE_ROW",
              len(docrows) >= 1 and own.get("basis") == "STAGE_ROW", (own, [brief(t) for t in docrows]))
        st, b = lifecycle_post(refA, {"event": "DECIDED", "outcome": "DECLINE", "decisionId": decA["id"]},
                               DECISION_SVC)
        check("D: {event:DECIDED, outcome:DECLINE, decisionId} is 200 NO_CHANGE — the body's outcome is ignored, the "
              "status stays APPROVED",
              st == 200 and (b or {}).get("outcome") == "NO_CHANGE" and "outcome" in ((b or {}).get("ignoredFields") or [])
              and app(refA).get("status") == "APPROVED", f"{st} {b}")

    # ---------------------------------------------------------------- F. CAD -> limits; SME
    if section("F", "CAD complete -> DOCUMENTATION EVIDENCED; limit release -> MONITORING (no SLA); SME has no "
                    "DOCUMENTATION role") and A.get("fin"):
        refA = A["ref"]
        case_id = cad_complete(refA, A["cp"]["legalName"])
        A["cad"] = case_id
        own = ((wf_view(refA).get("tracking") or {}).get("owner")) or {}
        check("F: once the CAD case opens, the owner verdict is DOMAIN_ROW naming the CAD: row",
              own.get("basis") == "DOMAIN_ROW" and (str(own.get("dedupeKey") or "").startswith("CAD:")
                                                    or own.get("taskType") == "CAD_DOCUMENTATION"), own)
        st, comp = call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.maker")
        check("F: CAD complete (cad.maker)", st == 200, f"{st} {msg(comp)}")
        line_ = [e for e in decision_audit(refA) if e.get("eventType") == "CAD_COMPLETED"]
        checker = line_[-1].get("actor") if line_ else None
        doc = stages_of(wf_view(refA)).get("DOCUMENTATION") or {}
        check("F: DOCUMENTATION is COMPLETE/EVIDENCED attributed to the checker on decision's CAD_COMPLETED line",
              doc.get("status") == "COMPLETE" and doc.get("completionBasis") == "EVIDENCED" and checker
              and doc.get("attributedTo") == checker and doc.get("evidenceRef") == f"cad:{case_id}",
              (checker, doc))
        st, rel = call("POST", f"/decision/api/cad/cases/{case_id}/limit-release",
                       {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                        "comment": "ok"}, actor="cad.maker")
        check("F: limit release (LIMIT_RELEASED)", st == 200, f"{st} {msg(rel)}")
        v = wf_view(refA)
        sg = stages_of(v)
        lsb = sg.get("LIMIT_SETUP_BOOKING") or {}
        mon = sg.get("MONITORING") or {}
        tr = v.get("tracking") or {}
        check("F: LIMIT_SETUP_BOOKING is COMPLETE/EVIDENCED", lsb.get("status") == "COMPLETE"
              and lsb.get("completionBasis") == "EVIDENCED", lsb)
        evidence_trail_check("F", refA, ["DOCUMENTATION", "LIMIT_SETUP_BOOKING"], DECISION_SVC, sg)
        check("F: the cursor is MONITORING with slaDueAt null, slaBasis NO_SLA, slaBreached false, owner NONE",
              (v.get("instance") or {}).get("currentStageKey") == "MONITORING" and mon.get("slaDueAt") is None
              and mon.get("slaBasis") == "NO_SLA" and mon.get("slaBreached") is False
              and (tr.get("owner") or {}).get("basis") == "NONE", (mon, tr.get("owner")))
        # SME: the pack has no DOCUMENTATION role.
        cpS, refS, _ = new_deal("S", 20_000_000, segment="SME")
        st, decS = route(refS)
        decS = must(st, decS, "route SME deal")
        st, finS, _, _ = decide(refS, decS, "APPROVE")
        must(st, finS, "approve SME deal")
        case_s = cad_complete(refS, cpS["legalName"])
        before = canon(wf_view(refS).get("stages"))
        st, comp = call("POST", f"/decision/api/cad/cases/{case_s}/complete", actor="cad.maker")
        check("F: SME CAD complete", st == 200, f"{st} {msg(comp)}")
        st, b = evidence_post(refS, {"act": "CAD_COMPLETED", "evidenceRef": f"cad:{case_s}"}, DECISION_SVC)
        check("F: an SME deal's CAD_COMPLETED evidence is 200 NO_STAGE_FOR_ROLE and its stage list is unchanged",
              st == 200 and (b or {}).get("outcome") == "NO_STAGE_FOR_ROLE"
              and canon(wf_view(refS).get("stages")) == before, f"{st} {b}")

    # ---------------------------------------------------------------- E. forged and fabricated evidence
    if section("E", "Forged and fabricated evidence (the Correction): 409 / 403 / 400, nothing closes") and A.get("ref"):
        refA = A["ref"]
        ev0 = len(events(wf_audit(refA), "WORKFLOW_STAGE_EVIDENCED"))
        # The refusal / reconcile trail (finding 204): every 403/409 stamps exactly one audit.engine
        # WORKFLOW_EVIDENCE_REFUSED; a 400 RECONCILE_DERIVES_EVIDENCE stamps nothing.
        refs_e = [r for r in (refA, Z.get("ref")) if r]
        rf0 = {r: len(events(wf_audit(r), "WORKFLOW_EVIDENCE_REFUSED")) for r in refs_e}
        rc0 = {r: len(events(wf_audit(r), "WORKFLOW_EVIDENCE_RECONCILED")) for r in refs_e}
        refused_expected = {r: 0 for r in refs_e}
        st, b = evidence_post(refA, {"act": "CAD_COMPLETED", "evidenceRef": "cad:999999"}, DECISION_SVC)
        refused_expected[refA] += 1
        check("E: CAD_COMPLETED cad:999999 as decision-service is 409 EVIDENCE_NOT_FOUND",
              st == 409 and msg(b).startswith("EVIDENCE_NOT_FOUND"), f"{st} {msg(b)}")
        if A.get("cad") and Z.get("ref"):
            # Z is APPROVED with no CAD case of its own: its DOCUMENTATION is OPEN, so this is the one forged CAD post
            # that reaches an open stage — wrap it in a byte-for-byte before/after (finding 203).
            zv0 = wf_view(Z["ref"])
            zs0, zi0 = canon(zv0.get("stages")), canon(stage_items(Z["ref"]))
            zev0 = len(events(wf_audit(Z["ref"]), "WORKFLOW_STAGE_EVIDENCED"))
            zdoc0 = stages_of(zv0).get("DOCUMENTATION") or {}
            st, b = evidence_post(Z["ref"], {"act": "CAD_COMPLETED", "evidenceRef": f"cad:{A['cad']}"}, DECISION_SVC)
            refused_expected[Z["ref"]] += 1
            check("E: precondition — deal Z's DOCUMENTATION is OPEN (not COMPLETE/SKIPPED), so the foreign CAD post "
                  "could close it", zdoc0.get("status") not in (None, "COMPLETE", "SKIPPED"), zdoc0)
            check("E: ANOTHER deal's CAD case is 409 EVIDENCE_NOT_FOUND on this application",
                  st == 409 and msg(b).startswith("EVIDENCE_NOT_FOUND"), f"{st} {msg(b)}")
            check("E: …and deal Z's stage rows, STAGE_* items and WORKFLOW_STAGE_EVIDENCED count are byte-identical "
                  "after it",
                  canon(wf_view(Z["ref"]).get("stages")) == zs0 and canon(stage_items(Z["ref"])) == zi0
                  and len(events(wf_audit(Z["ref"]), "WORKFLOW_STAGE_EVIDENCED")) == zev0)
            stgA0, itA0 = canon(wf_view(refA).get("stages")), canon(stage_items(refA))
            st, b = evidence_post(refA, {"act": "CAD_COMPLETED", "evidenceRef": f"cad:{A['cad']}"}, "credit.ops")
            refused_expected[refA] += 1
            check("E: the same evidence posted by a human is 403 (the kind gate), stages and items byte-identical",
                  st == 403 and canon(wf_view(refA).get("stages")) == stgA0
                  and canon(stage_items(refA)) == itA0, f"{st} {msg(b)}")
            # A re-post of deal A's own CAD act at its already-COMPLETE DOCUMENTATION: a closed stage is never
            # rewritten. The body-field probe on a CLOSING call is M4 (the private workflow the notifier never
            # reaches). The exact outcome name is not pinned here — only that nothing closed or moved.
            st, b = evidence_post(refA, {"act": "CAD_COMPLETED", "evidenceRef": f"cad:{A['cad']}",
                                         "attributedTo": "mallory"}, DECISION_SVC)
            check("E: a re-post at the already-COMPLETE DOCUMENTATION is 200 but not EVIDENCED, echoes attributedTo in "
                  "ignoredFields, and leaves every stage row and STAGE_* item byte-identical",
                  st == 200 and (b or {}).get("outcome") != "EVIDENCED"
                  and "attributedTo" in ((b or {}).get("ignoredFields") or [])
                  and canon(wf_view(refA).get("stages")) == stgA0 and canon(stage_items(refA)) == itA0, f"{st} {b}")
        for ref in [r for r in (refA, Z.get("ref")) if r]:
            stg0, it0 = canon(wf_view(ref).get("stages")), canon(stage_items(ref))
            st, b = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(ref)}&evidenceRef=decision:999999999",
                         actor="credit.ops")
            st2, b2 = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(ref)}",
                           {"evidenceRef": "decision:999999999", "act": "CREDIT_DECISION_DECIDED"}, actor="credit.ops")
            check(f"E: reconcile carrying an evidenceRef (query and body) is 400 RECONCILE_DERIVES_EVIDENCE ({ref})",
                  st == 400 and "RECONCILE_DERIVES_EVIDENCE" in msg(b) and st2 == 400
                  and "RECONCILE_DERIVES_EVIDENCE" in msg(b2), f"{st} {msg(b)} / {st2} {msg(b2)}")
            check(f"E: every stage row and every STAGE_* work item is byte-identical ({ref})",
                  canon(wf_view(ref).get("stages")) == stg0 and canon(stage_items(ref)) == it0)
        check("E: no WORKFLOW_STAGE_EVIDENCED line was added by any forged / fabricated attempt",
              len(events(wf_audit(refA), "WORKFLOW_STAGE_EVIDENCED")) == ev0)
        for r in refs_e:
            aud = wf_audit(r)
            allrf = events(aud, "WORKFLOW_EVIDENCE_REFUSED")  # /api/audit/subject is NEWEST first
            new_rf = allrf[:len(allrf) - rf0[r]]
            check(f"E: exactly one WORKFLOW_EVIDENCE_REFUSED line per 403/409 ({refused_expected[r]} on {r}), each "
                  f"audit.engine (actorType SYSTEM) carrying detail.httpStatus 403/409; the 400 reconciles added no "
                  f"REFUSED and no RECONCILED line",
                  len(new_rf) == refused_expected[r]
                  and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("httpStatus") in (403, 409)
                          for e in new_rf)
                  and len(events(aud, "WORKFLOW_EVIDENCE_RECONCILED")) == rc0[r],
                  [(e.get("actorType"), (e.get("detail") or {}).get("httpStatus")) for e in new_rf])
        # Engine-side forgeries of the CONSEQUENTIAL acts (finding 202), on a fresh PENDING deal whose APPROVAL is
        # open: a DECIDED naming a pending / fabricated / foreign id, a non-owner SERVICE, and a WITHDRAWN on a live
        # deal. Every one is refused and nothing closes or ends.
        _, refP, _ = new_deal("EP")
        st, decP = route(refP)
        decP = must(st, decP, "route deal EP")
        vP0 = wf_view(refP)
        check("E: precondition — the pending deal's APPROVAL is IN_PROGRESS and its instance ACTIVE",
              (stages_of(vP0).get("APPROVAL") or {}).get("status") == "IN_PROGRESS"
              and (vP0.get("instance") or {}).get("status") == "ACTIVE", vP0.get("instance"))
        stgP, itP, insP = canon(vP0.get("stages")), canon(stage_items(refP)), canon(vP0.get("instance"))
        audP = wf_audit(refP)
        evP, rfP = len(events(audP, "WORKFLOW_STAGE_EVIDENCED")), len(events(audP, "WORKFLOW_EVIDENCE_REFUSED"))
        dref = f"decision:{decP['id']}"
        probes = [
            ("DECIDED naming the PENDING id", {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": dref},
             DECISION_SVC, 409, "EVIDENCE_NOT_FOUND"),
            ("DECIDED naming a fabricated id", {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": "decision:999999999"},
             DECISION_SVC, 409, "EVIDENCE_NOT_FOUND"),
            ("DECIDED as system.origination-service (a SERVICE, not the act's owner)",
             {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": dref}, ORIGINATION_SVC, 403, "not that act's owner"),
            ("DECIDED as system.risk-service (a SERVICE, not the act's owner)",
             {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": dref}, RISK_SVC, 403, "'system.risk-service' is a SERVICE principal"),
            ("APPLICATION_WITHDRAWN on a live PENDING deal",
             {"act": "APPLICATION_WITHDRAWN", "evidenceRef": f"application:{refP}"},
             ORIGINATION_SVC, 409, "EVIDENCE_NOT_FOUND"),
            ("APPLICATION_WITHDRAWN as system.decision-service (not the act's owner)",
             {"act": "APPLICATION_WITHDRAWN", "evidenceRef": f"application:{refP}"}, DECISION_SVC, 403,
             "not that act's owner"),
        ]
        if Z.get("dec"):
            probes.insert(1, ("DECIDED naming ANOTHER deal's DECIDED APPROVE id",
                              {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": f"decision:{Z['dec']['id']}"},
                              DECISION_SVC, 409, "EVIDENCE_NOT_FOUND"))
        for what, body, actor, code, needle in probes:
            st, b = evidence_post(refP, body, actor)
            ok = st == code and (msg(b).startswith(needle) if code == 409 else needle in msg(b))
            check(f"E: {what} is {code} ({needle})", ok, f"{st} {msg(b)}")
        vP1 = wf_view(refP)
        audP1 = wf_audit(refP)
        check("E: on the pending deal every stage row, STAGE_* item and the instance row are byte-identical — APPROVAL "
              "still IN_PROGRESS, the instance still ACTIVE",
              canon(vP1.get("stages")) == stgP and canon(stage_items(refP)) == itP
              and canon(vP1.get("instance")) == insP
              and (stages_of(vP1).get("APPROVAL") or {}).get("status") == "IN_PROGRESS"
              and (vP1.get("instance") or {}).get("status") == "ACTIVE", vP1.get("instance"))
        newP = events(audP1, "WORKFLOW_EVIDENCE_REFUSED")[rfP:]
        check("E: no WORKFLOW_STAGE_EVIDENCED line was added on the pending deal; one SYSTEM WORKFLOW_EVIDENCE_REFUSED "
              "line per probe",
              len(events(audP1, "WORKFLOW_STAGE_EVIDENCED")) == evP and len(newP) == len(probes)
              and all(e.get("actorType") == "SYSTEM" for e in newP),
              (len(newP), len(probes), [e.get("actorType") for e in newP]))
        hP = history(refP)
        check("E: …and the pending decision itself is unchanged (still PENDING_APPROVAL, the same id)",
              any(h.get("id") == decP["id"] and h.get("status") == "PENDING_APPROVAL" for h in hP), hP)
        _, refU, _ = new_deal("U", rate=False, price=False)
        stg0, it0 = canon(wf_view(refU).get("stages")), canon(stage_items(refU))
        rcU0 = len(events(wf_audit(refU), "WORKFLOW_EVIDENCE_RECONCILED"))
        st, b = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(refU)}", actor="credit.ops")
        check("E: reconcile WITHOUT an evidenceRef on an un-routed deal closes nothing either (stages and items "
              "byte-identical) — it examined the one instance and swallowed no failure",
              st == 200 and (b or {}).get("stagesEvidenced") in (0, None) and (b or {}).get("failures") == []
              and (b or {}).get("examined") == 1 and canon(wf_view(refU).get("stages")) == stg0
              and canon(stage_items(refU)) == it0, f"{st} {b}")
        rcU = events(wf_audit(refU), "WORKFLOW_EVIDENCE_RECONCILED")
        check("E: the reconcile stamped one WORKFLOW_EVIDENCE_RECONCILED line, audit.engine (actorType SYSTEM)",
              len(rcU) == rcU0 + 1 and rcU[0].get("actorType") == "SYSTEM", [e.get("actorType") for e in rcU])

    # ---------------------------------------------------------------- G. REFER rework
    if section("G", "REFER rework (Correction #3): RETURNED, editable, re-route PENDING_APPROVAL") and stack:
        cpG, refG, wcG = new_deal("G", wc_facility=True)
        snapG = risk_snapshot(refG)
        st, decG = route(refG)
        decG = must(st, decG, "route deal G")
        st, refd, _, _ = decide(refG, decG, "REFER", "Restructure and resubmit.")
        must(st, refd, "refer deal G")
        a = app(refG)
        check("G: a REFER derives RETURNED (basis LIFECYCLE)", status_triple(a)[:2] == ("RETURNED", "LIFECYCLE"),
              status_triple(a))
        st, r = call("PATCH", f"/origination/api/applications/facilities/{wcG['id']}", {"amount": 6_000_000},
                     actor="rm.user")
        check("G: a facility edit on the RETURNED deal is 200 (rework)", st == 200, f"{st} {msg(r)}")
        v0 = wf_view(refG)
        st, decG2 = route(refG)
        decG2 = must(st, decG2, "re-route deal G")
        a = app(refG)
        v = wf_view(refG)
        apr = stages_of(v).get("APPROVAL") or {}
        check("G: the re-route derives PENDING_APPROVAL on the NEW decision id",
              status_triple(a) == ("PENDING_APPROVAL", "LIFECYCLE", decG2["id"]), status_triple(a))
        check("G: APPROVAL is re-armed and re-entered (IN_PROGRESS, the cursor, a SENT_BACK transition on record)",
              (v.get("instance") or {}).get("currentStageKey") == "APPROVAL" and apr.get("status") == "IN_PROGRESS"
              and any(t.get("kind") == "SENT_BACK" for t in v.get("transitions") or []),
              (apr, [t.get("kind") for t in v.get("transitions") or []], (v0.get("instance") or {}).get("currentStageKey")))
        check("G: grade, PD, LGD and pricing are byte-identical throughout", risk_snapshot(refG) == snapG)

    # ---------------------------------------------------------------- H. DECLINE
    if section("H", "DECLINE: DECLINED status, DECLINED instance, no open STAGE_* row") and stack:
        _, refH, _ = new_deal("H")
        st, decH = route(refH)
        decH = must(st, decH, "route deal H")
        st, dd, _, _ = decide(refH, decH, "DECLINE", "Outside appetite.")
        must(st, dd, "decline deal H")
        v = wf_view(refH)
        check("H: status DECLINED (LIFECYCLE)", status_triple(app(refH))[:2] == ("DECLINED", "LIFECYCLE"),
              status_triple(app(refH)))
        check("H: the instance is DECLINED", (v.get("instance") or {}).get("status") == "DECLINED", v.get("instance"))
        openrows = [brief(t) for t in stage_items(refH) if t.get("status") in OPEN]
        check("H: the deal has no open STAGE_* row", not openrows, openrows)
        # A DECLINE closes the application: a re-route used to be accepted, so the deal could be approved and its
        # limits released while workflow refused every later act on the terminal DECLINED instance.
        n_before = len(history(refH))
        st, rr = route(refH)
        check("H: a declined deal cannot be routed again (409 APPLICATION_DECLINED, nothing routed)",
              st == 409 and "APPLICATION_DECLINED" in str(rr) and len(history(refH)) == n_before,
              f"{st} {str(rr)[:300]} history {n_before} -> {len(history(refH))}")
        check("H: ...the status of record is still DECLINED", status_triple(app(refH))[:2] == ("DECLINED", "LIFECYCLE"),
              status_triple(app(refH)))

    # ---------------------------------------------------------------- I. WITHDRAWN while pending
    if section("I", "WITHDRAWN while pending (graft 2): the DEC: row withdrawn on behalf of the RM; route/decide "
                    "refused") and stack:
        _, refI, _ = new_deal("I")
        st, decI = route(refI)
        decI = must(st, decI, "route deal I")
        hist0 = canon(history(refI))
        st, w = patch_status(refI, "WITHDRAWN", "rm.user")
        hdr = lifecycle_header()
        check("I: rm.user PATCHes WITHDRAWN on the PENDING deal: 200, and X-Helix-Lifecycle reports both syncs",
              st == 200 and (w or {}).get("status") == "WITHDRAWN" and "workflow=" in hdr and "decision=" in hdr,
              f"{st} header={hdr!r} status={(w or {}).get('status') if isinstance(w, dict) else msg(w)}")
        rows = [t for t in tasks_for("CreditDecision", refI) if t.get("dedupeKey") == f"DEC:{decI['id']}"]
        r0 = rows[0] if rows else {}
        check("I: the DEC: row is WITHDRAWN by system.decision-service on behalf of rm.user (APPLICATION_WITHDRAWN)",
              r0.get("status") == "WITHDRAWN" and pl(r0).get("completedBy") == DECISION_SVC
              and pl(r0).get("onBehalfOf") == "rm.user" and pl(r0).get("domainAct") == "APPLICATION_WITHDRAWN",
              [brief(t) for t in rows])
        check("I: the decision row itself is byte-identical", canon(history(refI)) == hist0)
        st, b = call("POST", f"/decision/api/decisions/{q(refI)}/decide",
                     {"outcome": "APPROVE", "role": decI.get("requiredAuthority"), "rationale": "late"},
                     actor="credit.officer")
        check("I: decide is 409 APPLICATION_WITHDRAWN", st == 409 and "APPLICATION_WITHDRAWN" in msg(b),
              f"{st} {msg(b)}")
        st, b = route(refI)
        check("I: route is 409 APPLICATION_WITHDRAWN", st == 409 and "APPLICATION_WITHDRAWN" in msg(b), f"{st} {msg(b)}")
        v = wf_view(refI)
        openrows = [brief(t) for t in stage_items(refI) if t.get("status") in OPEN]
        check("I: the instance is WITHDRAWN and its STAGE rows are closed",
              (v.get("instance") or {}).get("status") == "WITHDRAWN" and not openrows, (v.get("instance"), openrows))
        _, refI2, _ = new_deal("I2")
        st, decI2 = route(refI2)
        decI2 = must(st, decI2, "route deal I2")
        st, b = call("POST", f"/decision/api/decisions/{q(refI2)}/lifecycle/withdrawn", {}, actor=ORIGINATION_SVC)
        rows2 = [t for t in tasks_for("CreditDecision", refI2) if t.get("dedupeKey") == f"DEC:{decI2['id']}"]
        check("I: the withdrawn endpoint on a PENDING (not withdrawn) deal, as system.origination-service, is 409 "
              "APPLICATION_NOT_WITHDRAWN (re-read) and its DEC: row stays open",
              st == 409 and "APPLICATION_NOT_WITHDRAWN" in msg(b) and rows2 and rows2[0].get("status") in OPEN,
              f"{st} {msg(b)} {[brief(t) for t in rows2]}")
        st, b = call("POST", f"/decision/api/decisions/{q(refI2)}/lifecycle/withdrawn", {}, actor="rm.user")
        check("I: ...and as rm.user it is 403", st == 403, f"{st} {msg(b)}")
        if A.get("fin"):
            st, b = patch_status(A["ref"], "WITHDRAWN", "rm.user")
            check("I: WITHDRAWN on a DECIDED APPROVE deal is 409 DECIDED_CANNOT_WITHDRAW",
                  st == 409 and "DECIDED_CANNOT_WITHDRAW" in msg(b), f"{st} {msg(b)}")
        patch_status(refI2, "WITHDRAWN", "rm.user")   # hygiene: no PENDING fixture outlives the suite

    # ---------------------------------------------------------------- J. fail-loud
    J = {}
    if section("J", "Fail-loud: a refused sync is reported, never rolled back") and stack:
        _, refJ, _ = new_deal("J")
        if not SHARED_ADMIN:
            # WITHDRAW_ONLY (the shipped mode, P0-2c): DISBURSED cannot be typed, so the refused-sync fixture cannot
            # be staged on the shared stack. Assert the refusal, then that the real route derives in sync and
            # stamps NO LIFECYCLE_SYNC_FAILED (the fail-loud leg needs a typed DISBURSED: --shared-patch-mode ADMIN).
            typed_patch_refused("J", refJ, "DISBURSED", "system")
            st, decJ = route(refJ)
            hdr = lifecycle_header()
            check("J: the real route derives PENDING_APPROVAL in sync (basis LIFECYCLE, the routed id) and stamps no "
                  "LIFECYCLE_SYNC_FAILED — X-Helix-Lifecycle reads no REFUSED",
                  st == 200 and status_triple(app(refJ)) == ("PENDING_APPROVAL", "LIFECYCLE", (decJ or {}).get("id"))
                  and "REFUSED" not in hdr
                  and not [e for e in decision_audit(refJ) if e.get("eventType") == "LIFECYCLE_SYNC_FAILED"],
                  f"{st} {status_triple(app(refJ))} {hdr}")
            print("  NOTE  J: origination's half of the refused sync (a typed DISBURSED, then the ROUTED event 409 "
                  "ILLEGAL_TRANSITION, nothing moved) is asserted on M1/M2's private boots (check 'M2/100'"
                  + ("" if "M" in ONLY else " — M is NOT selected in this run") + "); decision-service's half "
                  "(LIFECYCLE_SYNC_FAILED on its trail, X-Helix-Lifecycle application=REFUSED) needs an ADMIN "
                  "origination behind the shared decision-service — run with --shared-patch-mode ADMIN against such "
                  "a stack; it is not exercised on the shipped WITHDRAW_ONLY")
            patch_status(refJ, "WITHDRAWN", "rm.user")   # hygiene: no PENDING fixture outlives the suite
        if SHARED_ADMIN:
          st, b = patch_status(refJ, "DISBURSED", "system")
          check("J: fixture — ADMIN-PATCH the fresh deal to DISBURSED", st == 200, f"{st} {msg(b)}")
          st, decJ = route(refJ)
          hdr = lifecycle_header()
          check("J: the route itself succeeds (the decision is the authority)", st == 200 and (decJ or {}).get("id"),
                f"{st} {msg(decJ)}")
          check("J: X-Helix-Lifecycle reads application=REFUSED(409 ILLEGAL_TRANSITION …)",
                "application=REFUSED(409" in hdr and "ILLEGAL_TRANSITION" in hdr, hdr)
          sync = [e for e in decision_audit(refJ) if e.get("eventType") == "LIFECYCLE_SYNC_FAILED"]
          check("J: decision-service stamps LIFECYCLE_SYNC_FAILED on its own trail",
                len(sync) >= 1 and (sync[-1].get("detail") or {}).get("httpStatus") == 409, sync)
          check("J: the status is still DISBURSED", app(refJ).get("status") == "DISBURSED", status_triple(app(refJ)))
          J["ref"] = refJ

    # ---------------------------------------------------------------- K. committee
    if section("K", "Committee: the gate's HUMAN votes close APPROVAL; the DECIDED evidence is ALREADY") and stack:
        _, refK, _ = new_deal("K", 400_000_000)
        st, decK = route(refK)
        decK = must(st, decK, "route deal K")
        check("K: deal K routes to a committee (gate on APPROVAL)", decK.get("committeeMode") is True
              and decK.get("approvalGateStageKey") == "APPROVAL", decK)
        apr_rows = [t for t in stage_items(refK) if t.get("taskType") == "STAGE_APPROVAL" and t.get("status") in OPEN]
        st, finK, closer, _ = decide(refK, decK, "APPROVE", "Strong coverage.")
        check("K: the committee decides (DECIDED by COMMITTEE)", st == 200 and (finK or {}).get("status") == "DECIDED",
              f"{st} {finK}")
        apr = stages_of(wf_view(refK)).get("APPROVAL") or {}
        check("K: APPROVAL is COMPLETE by the gate's HUMAN votes (completedByType HUMAN)",
              apr.get("status") == "COMPLETE" and apr.get("completedByType") == "HUMAN", apr)
        st, b = evidence_post(refK, {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": f"decision:{decK['id']}"},
                              DECISION_SVC)
        apr2 = stages_of(wf_view(refK)).get("APPROVAL") or {}
        check("K: the DECIDED evidence is ALREADY_EVIDENCED and leaves completedBy untouched",
              st == 200 and (b or {}).get("outcome") == "ALREADY_EVIDENCED"
              and apr2.get("completedBy") == apr.get("completedBy") and apr2.get("completedByType") == "HUMAN",
              f"{st} {b}")
        byref = {t["taskRef"]: t for t in stage_items(refK)}
        check("K: STAGE_APPROVAL is closed ENGINE_STAGE_CLOSED on behalf of the closing member",
              apr_rows and all(engine_closed(byref.get(t["taskRef"]), closer) for t in apr_rows),
              [brief(byref.get(t["taskRef"])) for t in apr_rows])
        check("K: the status is APPROVED (LIFECYCLE)", status_triple(app(refK))[:2] == ("APPROVED", "LIFECYCLE"),
              status_triple(app(refK)))

    # ---------------------------------------------------------------- L. reconcile and staleness
    if section("L", "Reconcile (drift reported, never invented) and staleness after a human send-back") and stack:
        st, b = call("POST", "/origination/api/applications/lifecycle/reconcile?ref=X&status=APPROVED",
                     actor="credit.ops")
        st2, b2 = call("POST", "/origination/api/applications/lifecycle/reconcile", {"decisionId": 1},
                       actor="credit.ops")
        check("L: origination reconcile given a status (query) or a decisionId (body) is 400 RECONCILE_DERIVES_STATUS",
              st == 400 and "RECONCILE_DERIVES_STATUS" in msg(b) and st2 == 400
              and "RECONCILE_DERIVES_STATUS" in msg(b2), f"{st} {msg(b)} / {st2} {msg(b2)}")
        st, b = call("POST", "/origination/api/applications/lifecycle/reconcile?ref=X")
        check("L: origination reconcile without a named X-Actor is 400", st == 400, f"{st} {msg(b)}")
        if J.get("ref"):
            refJ = J["ref"]
            st, rep = call("POST", f"/origination/api/applications/lifecycle/reconcile?ref={q(refJ)}",
                           actor="credit.ops")
            drift = [d for d in (rep or {}).get("drift") or [] if d.get("applicationRef") == refJ]
            check("L: reconcile reports J as ILLEGAL_TRANSITION drift and leaves it DISBURSED",
                  st == 200 and drift and drift[0].get("code") == "ILLEGAL_TRANSITION"
                  and not (rep or {}).get("moved") and app(refJ).get("status") == "DISBURSED", f"{st} {rep}")
        else:
            # WITHDRAW_ONLY: J typed no DISBURSED, so there is no illegal row here. The ILLEGAL_TRANSITION drift leg
            # (finding 100) lives on the private boots: M1 types the DISBURSED row, M2 reconciles it under
            # WITHDRAW_ONLY against the stub decision-service.
            print("  NOTE  L: the reconcile ILLEGAL_TRANSITION drift leg (a typed DISBURSED left DISBURSED) is asserted "
                  "on M1/M2's private boots (check 'M2/100'), not on the shared WITHDRAW_ONLY stack"
                  + ("" if "M" in ONLY else " — M is NOT selected in this run, so that leg is NOT exercised"))
        _, refN0, _ = new_deal("N0", rate=False, price=False)
        if SHARED_ADMIN:
            must(*patch_status(refN0, "APPROVED", "system"), "ADMIN PATCH APPROVED with no decision (fixture)")
            st, rep = call("POST", f"/origination/api/applications/lifecycle/reconcile?ref={q(refN0)}",
                           actor="credit.ops")
            drift = [d for d in (rep or {}).get("drift") or [] if d.get("applicationRef") == refN0]
            check("L: a PATCHed APPROVED with no decision is DRIFT_NO_DECISION, unchanged",
                  st == 200 and drift and drift[0].get("code") == "DRIFT_NO_DECISION"
                  and app(refN0).get("status") == "APPROVED", f"{st} {rep}")
        else:
            # WITHDRAW_ONLY: no decision-less APPROVED can be typed, so there is no drift to report; the
            # DRIFT_NO_DECISION report itself is asserted on a private ADMIN boot (e2e_lifecycle_hardening_origination #6).
            typed_patch_refused("L", refN0, "APPROVED", "system")
            st, rep = call("POST", f"/origination/api/applications/lifecycle/reconcile?ref={q(refN0)}",
                           actor="credit.ops")
            drift = [d for d in (rep or {}).get("drift") or [] if d.get("applicationRef") == refN0]
            check("L: with the typed APPROVED refused, reconcile reports no drift for the decision-less deal and moves "
                  "nothing (it stays at its origination status)",
                  st == 200 and not drift and not (rep or {}).get("moved")
                  and status_triple(app(refN0))[1] == "ORIGINATION", f"{st} {rep} {status_triple(app(refN0))}")
        st, rep2 = call("POST", f"/origination/api/applications/lifecycle/reconcile?ref={q(refN0)}", actor="credit.ops")
        check("L: a second origination reconcile moves 0", st == 200 and not (rep2 or {}).get("moved"), f"{st} {rep2}")
        if A.get("fin"):
            refA = A["ref"]
            st, sb = call("POST", f"/workflow/api/workflow/instances/{q(refA)}/send-back",
                          {"toStageKey": "INTAKE", "note": "lifecycle coherence: re-examine from intake"},
                          actor="credit.ops")
            check("L: a WORKFLOW_ADVANCE human (credit.ops) sends deal A back to INTAKE", st == 200, f"{st} {msg(sb)}")
            ev0 = len(events(wf_audit(refA), "WORKFLOW_STAGE_EVIDENCED"))
            st, rep = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(refA)}", actor="credit.ops")
            v = wf_view(refA)
            check("L: workflow reconcile finds every old act STALE_EVIDENCE: nothing re-closes and the cursor stays at "
                  "the re-entered INTAKE",
                  st == 200 and ((rep or {}).get("stale") or 0) > 0 and (rep or {}).get("stagesEvidenced") in (0, None)
                  and (rep or {}).get("failures") == [] and (rep or {}).get("examined") == 1
                  and (v.get("instance") or {}).get("currentStageKey") == "INTAKE"
                  and len(events(wf_audit(refA), "WORKFLOW_STAGE_EVIDENCED")) == ev0, f"{st} {rep}")
            st, rep2 = call("POST", f"/workflow/api/workflow/evidence/reconcile?ref={q(refA)}", actor="credit.ops")
            check("L: a second workflow reconcile changes 0 — it examined the one instance and swallowed no failure",
                  st == 200 and (rep2 or {}).get("changed") == 0 and (rep2 or {}).get("failures") == []
                  and (rep2 or {}).get("examined") == 1, f"{st} {rep2}")
            rcA = events(wf_audit(refA), "WORKFLOW_EVIDENCE_RECONCILED")
            check("L: the workflow reconciles are stamped audit.engine WORKFLOW_EVIDENCE_RECONCILED (actorType SYSTEM), "
                  "and the newest line's detail.changed equals the report's",
                  len(rcA) >= 2 and all(e.get("actorType") == "SYSTEM" for e in rcA[:2])   # newest first
                  and (rcA[0].get("detail") or {}).get("changed") == (rep2 or {}).get("changed"),
                  [(e.get("actorType"), e.get("detail")) for e in rcA[:2]])

    # ---------------------------------------------------------------- M. private boots
    if section("M", "Private boots on OS-assigned ports: dead decision 502, WITHDRAW_ONLY against a stub, the "
                    "ADMIN fence, catch-up OFF"):
        private_boots()

    # ---------------------------------------------------------------- N. ADMIN rules
    if section("N", "Typed status PATCH on the shared stack: WITHDRAW_ONLY refuses it (the ADMIN audit-kind rules are "
                    "M1's private boot); a LIFECYCLE status cannot be relabelled") and stack:
        _, refN, _ = new_deal("N", rate=False, price=False)
        if SHARED_ADMIN:
            st, _ = patch_status(refN, "RATING", "system")
            st2, _ = patch_status(refN, "CAPITAL", "rm.user")
            chg = events(orig_audit(refN), "APPLICATION_STATUS_CHANGED")
            sysl = [e for e in chg if (e.get("detail") or {}).get("to") == "RATING"]
            huml = [e for e in chg if (e.get("detail") or {}).get("to") == "CAPITAL"]
            check("N: an ADMIN PATCH as `system` is audited actorType SYSTEM; as rm.user it is HUMAN "
                  "(path ADMIN_STATUS_PATCH)",
                  st == 200 and st2 == 200 and sysl and sysl[-1].get("actorType") == "SYSTEM"
                  and huml and huml[-1].get("actorType") == "HUMAN"
                  and (huml[-1].get("detail") or {}).get("path") == "ADMIN_STATUS_PATCH", chg)
        else:
            # P0-2c: the shared stack runs the shipped WITHDRAW_ONLY. The ADMIN audit-kind proof (system -> SYSTEM,
            # rm.user -> HUMAN, path ADMIN_STATUS_PATCH, basis ADMIN_PATCH) is M1/N on the PRIVATE ADMIN boot.
            typed_patch_refused("N", refN, "RATING", "system")
            typed_patch_refused("N", refN, "CAPITAL", "rm.user")
        if A.get("fin"):
            st, b = patch_status(A["ref"], "DECLINED", "system")
            if SHARED_ADMIN:
                check("N: on the ADMIN shared stack a typed PATCH of a different value over a LIFECYCLE status is 409 "
                      "STATUS_IS_DERIVED from the ADMIN fixture's own LIFECYCLE guard ('even the ADMIN fixture')",
                      st == 409 and "STATUS_IS_DERIVED" in msg(b) and "even the ADMIN fixture" in msg(b),
                      f"{st} {msg(b)}")
            else:
                # WITHDRAW_ONLY refuses EVERY typed status before the ADMIN LIFECYCLE guard is reached, so this check
                # does not cover that guard: M6 asserts it on a private ADMIN boot over a LIFECYCLE-basis row.
                check("N: on the WITHDRAW_ONLY shared stack a typed PATCH of a different value over a LIFECYCLE "
                      "status is 409 STATUS_IS_DERIVED (WITHDRAW_ONLY refuses every typed status; the ADMIN "
                      "fixture's LIFECYCLE guard is M6, on a private ADMIN boot)",
                      st == 409 and "STATUS_IS_DERIVED" in msg(b), f"{st} {msg(b)}")

    # ---------------------------------------------------------------- O. queue truth
    if section("O", "Queue truth: no open STAGE_* row belongs to a closed stage or sorts before its cursor") and stack:
        bad = []
        for ref in TOUCHED:
            v = wf_view(ref)
            if not v:
                continue
            sg = stages_of(v)
            cur = sg.get((v.get("instance") or {}).get("currentStageKey")) or {}
            for t in stage_items(ref):
                if t.get("status") not in OPEN:
                    continue
                s = sg.get(str(t.get("taskType"))[len("STAGE_"):]) or {}
                if s.get("status") in ("COMPLETE", "SKIPPED") or (cur and (s.get("ordinal") or 0) < (cur.get("ordinal") or 0)):
                    bad.append((ref, t.get("taskRef"), t.get("taskType"), s.get("status")))
        check(f"O: across the {len(TOUCHED)} deals this suite touched, no open STAGE_* row belongs to a COMPLETE / "
              f"SKIPPED stage or sorts before its instance's cursor", not bad, bad[:10])

    # ---------------------------------------------------------------- P. safety contract
    if section("P", "Safety contract: the authoritative rating, pricing and capital are byte-identical") and stack:
        moved = [ref for ref, s in SNAP.items() if risk_snapshot(ref) != s]
        check(f"P: across every lifecycle POST, evidence POST and reconcile, the {len(SNAP)} deals' rating / capital / "
              f"pricing JSON are byte-identical", SNAP and not moved, moved)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


def private_boots():
    jar_o = jar_of("origination-service")
    jar_w = jar_of("workflow-service")
    if not (os.path.exists(jar_o) and os.path.exists(jar_w)):
        check("M: the origination and workflow jars are built", False, f"{jar_o} / {jar_w}")
        return
    work = tempfile.mkdtemp(prefix="lifecycle-coherence-")
    dead = f"http://127.0.0.1:{free_port()}"
    stub = Stub()
    procs = []
    try:
        cp = counterparty("M")
        # ---- M1: ADMIN, decision-service DEAD ------------------------------------------------------------
        odir = os.path.join(work, "orig")
        os.makedirs(odir)
        env1 = {"CONFIG_SERVICE_URL": STACK["CONFIG_SERVICE_URL"],
                "COUNTERPARTY_SERVICE_URL": STACK["COUNTERPARTY_SERVICE_URL"],
                "DECISION_SERVICE_URL": dead, "WORKFLOW_SERVICE_URL": dead, "LIMIT_SERVICE_URL": dead,
                "FINEXTRACT_SERVICE_URL": dead, "HELIX_ORIGINATION_STATUS_PATCH_MODE": "ADMIN",
                "HELIX_SECURITY_MODE": "none"}
        p, base, log = boot("origination-service", env1, odir)
        procs.append(p)
        check("M1: a private origination-service (ADMIN, decision-service a released port) came up", base is not None,
              log)
        refP = refX = None
        if base:
            st, a = create_private_app(base, cp, "P")
            refP = (a or {}).get("reference") if st == 200 else None
            check("M1: the private origination accepts an application (INTAKE, basis ORIGINATION)",
                  st == 200 and (a or {}).get("status") == "INTAKE" and (a or {}).get("statusBasis") == "ORIGINATION",
                  f"{st} {a}")
            st1, _ = patch_status(refP, "RATING", "system", base=base)
            st2, _ = patch_status(refP, "PRICING", "rm.user", base=base)
            chg = events(orig_audit(refP, base=base), "APPLICATION_STATUS_CHANGED")
            r1 = [e for e in chg if (e.get("detail") or {}).get("to") == "RATING"]
            r2 = [e for e in chg if (e.get("detail") or {}).get("to") == "PRICING"]
            check("M1/N: an ADMIN PATCH as `system` is audited SYSTEM, as rm.user HUMAN; both path ADMIN_STATUS_PATCH, "
                  "basis ADMIN_PATCH",
                  st1 == 200 and st2 == 200 and r1 and r1[-1].get("actorType") == "SYSTEM"
                  and r2 and r2[-1].get("actorType") == "HUMAN"
                  and (r2[-1].get("detail") or {}).get("path") == "ADMIN_STATUS_PATCH"
                  and app(refP, base=base).get("statusBasis") == "ADMIN_PATCH", chg)
            before = status_triple(app(refP, base=base))
            st, b = lifecycle_post(refP, {"event": "ROUTED", "decisionId": 1}, DECISION_SVC, base=base)
            check("M1: with decision-service unreachable the lifecycle POST as decision-service is 502 "
                  "(LIFECYCLE_UNVERIFIABLE) and the status is unchanged",
                  st == 502 and status_triple(app(refP, base=base)) == before, f"{st} {msg(b)}")
            st, b = call("GET", f"/api/applications/{q(refP)}/lifecycle", base=base)
            check("M1: GET /lifecycle is 502 too (the history is unreadable) — never an invented verdict", st == 502,
                  f"{st} {msg(b)}")
            # The legacy typed-DISBURSED row (finding 100): the ADMIN fixture types it here (its gate is basis-only,
            # so a dead decision-service does not stop it); M2 — WITHDRAW_ONLY over the SAME data dir, the shape of a
            # real deployment that carries a typed row from before P0-2c — asserts reconcile reports it as
            # ILLEGAL_TRANSITION drift and the ROUTED event is refused 409 ILLEGAL_TRANSITION, nothing moved. The
            # shared stack runs WITHDRAW_ONLY, where this row cannot be typed, so this is the leg's one home.
            st, a = create_private_app(base, cp, "X")
            refX = (a or {}).get("reference") if st == 200 else None
            st, b = patch_status(refX, "DISBURSED", "system", base=base)
            check("M1/100: fixture — the ADMIN PATCH types a fresh private deal DISBURSED (basis ADMIN_PATCH)",
                  st == 200 and status_triple(app(refX, base=base))[:2] == ("DISBURSED", "ADMIN_PATCH"),
                  f"{st} {msg(b)} {status_triple(app(refX, base=base)) if refX else None}")
        stop(p)
        # ---- M3: the fence --------------------------------------------------------------------------------
        fdir = os.path.join(work, "fence")
        os.makedirs(fdir)
        env3 = dict(env1, HELIX_SECURITY_MODE="oidc",
                    HELIX_SECURITY_JWT_SECRET="lifecycle-coherence-fence-secret-0123456789abcdef")
        p3, _, log3 = boot("origination-service", env3, fdir, wait=False)
        procs.append(p3)
        try:
            rc = p3.wait(timeout=180)
        except subprocess.TimeoutExpired:
            rc = None
            stop(p3)
        text = open(log3, errors="replace").read()
        check("M3: origination with ADMIN + HELIX_SECURITY_MODE=oidc EXITS non-zero and names the fence "
              "(STATUS_PATCH_FENCE)", rc not in (None, 0) and "STATUS_PATCH_FENCE" in text,
              f"rc={rc} {text[-600:] if 'STATUS_PATCH_FENCE' not in text else ''}")
        # ---- M2: WITHDRAW_ONLY over the same data dir, against the stub decision-service ---------------------
        env2 = dict(env1, DECISION_SERVICE_URL=stub.url(), HELIX_ORIGINATION_STATUS_PATCH_MODE="WITHDRAW_ONLY")
        p2, base, log2 = boot("origination-service", env2, odir)
        procs.append(p2)
        check("M2: the private origination-service restarts in WITHDRAW_ONLY against the stub decision-service",
              base is not None, log2)
        if base:
            st, a = create_private_app(base, cp, "B")
            refB = (a or {}).get("reference")
            st, b = patch_status(refB, "APPROVED", "rm.user", base=base)
            check("M2: PATCH APPROVED is 409 STATUS_IS_DERIVED", st == 409 and "STATUS_IS_DERIVED" in msg(b),
                  f"{st} {msg(b)}")
            st, b = patch_status(refB, "INTAKE", "rm.user", base=base)
            check("M2: a same-status PATCH is a 200 no-op", st == 200 and (b or {}).get("status") == "INTAKE",
                  f"{st} {msg(b)}")
            st, b = patch_status(refB, "WITHDRAWN", "compliance.officer", base=base)
            check("M2: WITHDRAWN by a compliance-only actor is 403 (application-withdraw is RM / RM_HEAD / CREDIT_OPS)",
                  st == 403 and app(refB, base=base).get("status") == "INTAKE", f"{st} {msg(b)}")
            stub.history[refB] = [hist_row(7001, "PENDING_APPROVAL")]
            n0 = len(stub.calls)
            st, b = patch_status(refB, "WITHDRAWN", "rm.user", base=base)
            hdr = lifecycle_header()
            post = [c for c in stub.calls[n0:] if c["path"].endswith(f"/api/decisions/{refB}/lifecycle/withdrawn")]
            check("M2: WITHDRAWN while the stub answers PENDING is 200, and the stub records the post-commit "
                  "…/lifecycle/withdrawn call as system.origination-service",
                  st == 200 and (b or {}).get("status") == "WITHDRAWN" and post
                  and post[0]["actor"] == ORIGINATION_SVC, f"{st} {msg(b)} {stub.calls[n0:]}")
            check("M2: the PATCH response carries X-Helix-Lifecycle (workflow unreachable → FAILED; decision → the "
                  "stub's outcome)", "workflow=FAILED" in hdr and "decision=CLOSED" in hdr, hdr)
            sf = events(orig_audit(refB, base=base), "LIFECYCLE_SYNC_FAILED")
            check("M2: the unreachable workflow is LOUD: exactly one LIFECYCLE_SYNC_FAILED line on the private "
                  "origination's Application trail, audit.engine (SYSTEM), target workflow-service, act "
                  "APPLICATION_WITHDRAWN — and none for the decision-service that answered",
                  len(sf) == 1 and sf[0].get("actorType") == "SYSTEM"
                  and (sf[0].get("detail") or {}).get("target") == "workflow-service"
                  and (sf[0].get("detail") or {}).get("act") == "APPLICATION_WITHDRAWN", sf)
            # The DECISION half of both write guards, on its own (finding 201): an INTAKE row (structure-editable,
            # basis ORIGINATION — the status half lets every write through) whose decision history holds a PENDING
            # route. This is the deal whose status sync failed (LIFECYCLE_SYNC_FAILED, or the kill switch off):
            # only the decision read can refuse here.
            st, a = create_private_app(base, cp, "H")
            refH = (a or {}).get("reference")
            stub.history[refH] = [hist_row(7301, "PENDING_APPROVAL")]
            trip0 = status_triple(app(refH, base=base))
            check("M2/201: precondition — the decision-half fixture is INTAKE, basis ORIGINATION (the status half "
                  "would let every write through)", st == 200 and trip0[:2] == ("INTAKE", "ORIGINATION"), trip0)
            st, b = call("POST", f"/api/applications/{refH}/facilities",
                         {"facilityType": "WORKING_CAPITAL", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12,
                          "purpose": "decision-half lock probe"}, actor="rm.user", base=base)
            check("M2/201: a facility add is 409 STRUCTURE_LOCKED from the decision read alone — credit decision #7301 "
                  "(PENDING_APPROVAL, routed exposure …)",
                  st == 409 and msg(b).startswith("STRUCTURE_LOCKED")
                  and "credit decision #7301 (PENDING_APPROVAL, routed exposure " in msg(b), f"{st} {msg(b)}")
            st, b = call("POST", f"/api/applications/{refH}/spread", SPREAD, actor="analyst.user", base=base)
            check("M2/201: a spread write is 409 FINANCIALS_LOCKED naming #7301 from the decision read alone",
                  st == 409 and msg(b).startswith("FINANCIALS_LOCKED") and "#7301" in msg(b), f"{st} {msg(b)}")
            st, lk = call("GET", f"/api/applications/{q(refH)}/locks", base=base)
            check("M2/201: /locks reports both locked, basis DECISION, naming #7301",
                  st == 200 and lk.get("structureLocked") is True and lk.get("financialsLocked") is True
                  and lk.get("basis") == "DECISION" and "#7301" in str(lk.get("reasons")), f"{st} {lk}")
            check("M2/201: …and the status, basis and decision id are unchanged by the refusals",
                  status_triple(app(refH, base=base)) == trip0, status_triple(app(refH, base=base)))
            st, a = create_private_app(base, cp, "C")
            refC = (a or {}).get("reference")
            stub.history[refC] = [hist_row(7002, "DECIDED", "APPROVE", decided_by="credit.officer")]
            st, b = patch_status(refC, "WITHDRAWN", "rm.user", base=base)
            check("M2: WITHDRAWN while the stub answers DECIDED APPROVE is 409 DECIDED_CANNOT_WITHDRAW",
                  st == 409 and "DECIDED_CANNOT_WITHDRAW" in msg(b), f"{st} {msg(b)}")
            st, a = create_private_app(base, cp, "D")
            refD = (a or {}).get("reference")
            stub.history[refD] = [hist_row(7003, "DECIDED", "APPROVE", decided_by="system.bot")]
            st, b = lifecycle_post(refD, {"event": "DECIDED", "decisionId": 7003}, DECISION_SVC, base=base)
            check("M2: a stub decidedBy system.bot: lifecycle is 409 DECIDER_NOT_HUMAN, the status unchanged",
                  st == 409 and msg(b).startswith("DECIDER_NOT_HUMAN")
                  and app(refD, base=base).get("status") == "INTAKE", f"{st} {msg(b)}")
            # The Correction's literal forgery, proved on the private boot too.
            st, a = create_private_app(base, cp, "E")
            refE = (a or {}).get("reference")
            stub.history[refE] = [hist_row(7101, "PENDING_APPROVAL")]
            lit = {"event": "DECIDED", "outcome": "APPROVE"}
            r_rm = lifecycle_post(refE, lit, "rm.user", base=base)
            r_rk = lifecycle_post(refE, lit, RISK_SVC, base=base)
            r_ds = lifecycle_post(refE, lit, DECISION_SVC, base=base)
            r_id = lifecycle_post(refE, {"event": "DECIDED", "decisionId": 7101}, DECISION_SVC, base=base)
            r_fx = lifecycle_post(refE, {"event": "ROUTED", "decisionId": 999_999}, DECISION_SVC, base=base)
            aud = orig_audit(refE, base=base)
            check("M2/C: the literal {event:DECIDED,outcome:APPROVE} is 403 for rm.user and system.risk-service, 409 "
                  "LIFECYCLE_EVENT_MISMATCH naming #7101 (PENDING_APPROVAL) and ROUTED for decision-service; a "
                  "PENDING id as DECIDED and a fabricated id are 409",
                  r_rm[0] == 403 and "application-lifecycle" in msg(r_rm[1]) and r_rk[0] == 403
                  and r_ds[0] == 409 and msg(r_ds[1]).startswith("LIFECYCLE_EVENT_MISMATCH")
                  and "#7101" in msg(r_ds[1]) and "ROUTED" in msg(r_ds[1]) and "PENDING_APPROVAL" in msg(r_ds[1])
                  and r_id[0] == 409 and r_fx[0] == 409,
                  [(r[0], msg(r[1])) for r in (r_rm, r_rk, r_ds, r_id, r_fx)])
            check("M2/C: ...nothing moved: INTAKE, no APPLICATION_STATUS_DERIVED, five APPLICATION_LIFECYCLE_REFUSED "
                  "lines (each naming its refusal)",
                  app(refE, base=base).get("status") == "INTAKE" and not events(aud, "APPLICATION_STATUS_DERIVED")
                  and len(events(aud, "APPLICATION_LIFECYCLE_REFUSED")) == 5,
                  [(e.get("eventType"), (e.get("detail") or {}).get("refusal")) for e in aud])
            st, b = lifecycle_post(refE, {"event": "ROUTED", "decisionId": 7101, "outcome": "APPROVE",
                                          "status": "APPROVED"}, DECISION_SVC, base=base)
            a = app(refE, base=base)
            der = events(orig_audit(refE, base=base), "APPLICATION_STATUS_DERIVED")
            check("M2/A: the true ROUTED event moves the deal to the DERIVED PENDING_APPROVAL (never the body's "
                  "APPROVED), basis LIFECYCLE, ignoredFields ⊇ [outcome, status], APPLICATION_STATUS_DERIVED SYSTEM "
                  "recordedBy system.decision-service attributedTo the router",
                  st == 200 and (b or {}).get("outcome") == "MOVED" and (b or {}).get("to") == "PENDING_APPROVAL"
                  and {"outcome", "status"} <= set((b or {}).get("ignoredFields") or [])
                  and status_triple(a) == ("PENDING_APPROVAL", "LIFECYCLE", 7101)
                  and len(der) == 1 and der[0].get("actorType") == "SYSTEM"
                  and (der[0].get("detail") or {}).get("recordedBy") == DECISION_SVC
                  and (der[0].get("detail") or {}).get("attributedTo") == "credit.ops", f"{st} {b} {der}")
            st, b = lifecycle_post(refE, {"event": "ROUTED", "decisionId": 7101}, DECISION_SVC, base=base)
            check("M2: the same event again is 200 NO_CHANGE with no new audit line",
                  st == 200 and (b or {}).get("outcome") == "NO_CHANGE"
                  and len(events(orig_audit(refE, base=base), "APPLICATION_STATUS_DERIVED")) == 1, f"{st} {b}")
            st, lv = call("GET", f"/api/applications/{q(refE)}/lifecycle", base=base)
            check("M2: GET /lifecycle states the verdict (inSync true, derivedStatus PENDING_APPROVAL, derived)",
                  st == 200 and lv.get("inSync") is True and lv.get("derivedStatus") == "PENDING_APPROVAL"
                  and lv.get("derivation") == "DERIVED", f"{st} {lv}")
            if refP:
                stub.history[refP] = [hist_row(7201, "PENDING_APPROVAL")]
                st, rep = call("POST", f"/api/applications/lifecycle/reconcile?ref={q(refP)}", actor="credit.ops",
                               base=base)
                mv = [m for m in (rep or {}).get("moved") or [] if m.get("applicationRef") == refP]
                check("M2: a stub PENDING history over the legacy PRICING row: reconcile MOVES it to PENDING_APPROVAL "
                      "(basis LIFECYCLE), requestedBy recorded",
                      st == 200 and mv and mv[0].get("to") == "PENDING_APPROVAL"
                      and (rep or {}).get("requestedBy") == "credit.ops"
                      and status_triple(app(refP, base=base)) == ("PENDING_APPROVAL", "LIFECYCLE", 7201), f"{st} {rep}")
                st, rep2 = call("POST", f"/api/applications/lifecycle/reconcile?ref={q(refP)}", actor="credit.ops",
                                base=base)
                check("M2: ...and a second reconcile moves 0", st == 200 and not (rep2 or {}).get("moved"),
                      f"{st} {rep2}")
            if refX:
                # Finding 100: the legacy typed-DISBURSED row M1 left, under the shipped mode. The stub's history
                # makes its decision of record a PENDING route — not a legal move from DISBURSED.
                stub.history[refX] = [hist_row(7401, "PENDING_APPROVAL")]
                trX = status_triple(app(refX, base=base))
                st, rep = call("POST", f"/api/applications/lifecycle/reconcile?ref={q(refX)}", actor="credit.ops",
                               base=base)
                drift = [d for d in (rep or {}).get("drift") or [] if d.get("applicationRef") == refX]
                check("M2/100: reconcile reports the typed DISBURSED deal as ILLEGAL_TRANSITION drift (derived "
                      "PENDING_APPROVAL from #7401), moves nothing and leaves it DISBURSED / ADMIN_PATCH",
                      st == 200 and len(drift) == 1 and drift[0].get("code") == "ILLEGAL_TRANSITION"
                      and drift[0].get("derivedStatus") == "PENDING_APPROVAL" and drift[0].get("basisDecisionId") == 7401
                      and not (rep or {}).get("moved") and not (rep or {}).get("failures")
                      and trX[:2] == ("DISBURSED", "ADMIN_PATCH") and status_triple(app(refX, base=base)) == trX,
                      f"{st} {rep} {status_triple(app(refX, base=base))}")
                n_ref = len(events(orig_audit(refX, base=base), "APPLICATION_LIFECYCLE_REFUSED"))
                st, b = lifecycle_post(refX, {"event": "ROUTED", "decisionId": 7401}, DECISION_SVC, base=base)
                audX = orig_audit(refX, base=base)
                refl = events(audX, "APPLICATION_LIFECYCLE_REFUSED")
                check("M2/100 (J's origination half): the true ROUTED event as system.decision-service is 409 "
                      "ILLEGAL_TRANSITION naming DISBURSED and PENDING_APPROVAL; the status / basis / decision id are "
                      "unchanged, one APPLICATION_LIFECYCLE_REFUSED line (refusal ILLEGAL_TRANSITION, SYSTEM) and no "
                      "APPLICATION_STATUS_DERIVED",
                      st == 409 and msg(b).startswith("ILLEGAL_TRANSITION") and "DISBURSED" in msg(b)
                      and "PENDING_APPROVAL" in msg(b) and status_triple(app(refX, base=base)) == trX
                      and len(refl) == n_ref + 1
                      and any((e.get("detail") or {}).get("refusal") == "ILLEGAL_TRANSITION"
                              and e.get("actorType") == "SYSTEM" for e in refl)
                      and not events(audX, "APPLICATION_STATUS_DERIVED"),
                      f"{st} {msg(b)} {status_triple(app(refX, base=base))} "
                      f"{[(e.get('actorType'), (e.get('detail') or {}).get('refusal')) for e in refl]}")
        stop(p2)
        # ---- M6: ADMIN against the stub decision-service: a LIFECYCLE status is never relabelled -------------
        # The ADMIN fixture's gate is basis-only (LIFECYCLE-PLAN §2.4 (2)), but a status DERIVED from the decision
        # of record (basis LIFECYCLE) may only be re-sent or WITHDRAWN, even by the fixture. WITHDRAW_ONLY refuses
        # every typed status first, so only an ADMIN boot holding a LIFECYCLE-basis row reaches this guard.
        adir = os.path.join(work, "orig-admin")
        os.makedirs(adir)
        env6 = dict(env1, DECISION_SERVICE_URL=stub.url())
        p6, base6, log6 = boot("origination-service", env6, adir)
        procs.append(p6)
        check("M6: a private origination-service (ADMIN, the stub decision-service) came up", base6 is not None, log6)
        if base6:
            st, a = create_private_app(base6, cp, "L")
            refL = (a or {}).get("reference") if st == 200 else None
            stub.history[refL] = [hist_row(7501, "PENDING_APPROVAL")]
            st, b = lifecycle_post(refL, {"event": "ROUTED", "decisionId": 7501}, DECISION_SVC, base=base6)
            trL = status_triple(app(refL, base=base6))
            check("M6 precondition: the true ROUTED event moves the ADMIN boot's deal to PENDING_APPROVAL, basis "
                  "LIFECYCLE, decision #7501",
                  st == 200 and (b or {}).get("outcome") == "MOVED" and trL == ("PENDING_APPROVAL", "LIFECYCLE", 7501),
                  f"{st} {b} {trL}")
            chg0 = len(events(orig_audit(refL, base=base6), "APPLICATION_STATUS_CHANGED"))
            st1, b1 = patch_status(refL, "DECLINED", "system", base=base6)
            st2, b2 = patch_status(refL, "APPROVED", "rm.user", base=base6)
            check("M6: on the ADMIN fixture a typed DECLINED (as system) and APPROVED (as rm.user) over the LIFECYCLE "
                  "status are 409 STATUS_IS_DERIVED naming the guard ('even the ADMIN fixture may only re-send it or "
                  "WITHDRAWN') and decision #7501",
                  st1 == 409 and "STATUS_IS_DERIVED" in msg(b1) and "even the ADMIN fixture" in msg(b1)
                  and "#7501" in msg(b1) and st2 == 409 and "even the ADMIN fixture" in msg(b2),
                  f"{st1} {msg(b1)} / {st2} {msg(b2)}")
            check("M6: ...the status, basis and decision id are unchanged and no APPLICATION_STATUS_CHANGED was written",
                  status_triple(app(refL, base=base6)) == trL
                  and len(events(orig_audit(refL, base=base6), "APPLICATION_STATUS_CHANGED")) == chg0,
                  f"{status_triple(app(refL, base=base6))} {trL}")
            st, b = patch_status(refL, "PENDING_APPROVAL", "system", base=base6)
            check("M6: re-sending the derived status is the 200 no-op the guard allows (status / basis / decision id "
                  "unchanged)", st == 200 and status_triple(app(refL, base=base6)) == trL, f"{st} {msg(b)}")
        stop(p6)
        # ---- M4: workflow with catch-up OFF, its own data dir, the stack's services as upstreams ------------
        if any(x in ONLY for x in "M"):
            _, refW, _ = new_deal("W")
            st, decW = route(refW)
            decW = must(st, decW, "route deal W (the routed fact a private workflow re-fetches)")
            wdir = os.path.join(work, "wf")
            os.makedirs(wdir)
            env4 = {k: STACK[k] for k in ("CONFIG_SERVICE_URL", "ORIGINATION_SERVICE_URL", "DECISION_SERVICE_URL",
                                          "RISK_SERVICE_URL", "COUNTERPARTY_SERVICE_URL")}
            env4["HELIX_WORKFLOW_EVIDENCE_CATCH_UP"] = "OFF"
            p4, wbase, log4 = boot("workflow-service", env4, wdir)
            procs.append(p4)
            check("M4: a private workflow-service (catch-up OFF, own data dir) came up", wbase is not None, log4)
            if wbase:
                st, b = evidence_post(refW, {"act": "CREDIT_DECISION_ROUTED", "evidenceRef": f"decision:{decW['id']}"},
                                      DECISION_SVC, base=wbase)
                v = wf_view(refW, base=wbase)
                sg = stages_of(v)
                pr = sg.get("PRICING") or {}
                tr = v.get("tracking") or {}
                check("M4: the ROUTED evidence is accepted (200, re-fetched from the live decision-service)",
                      st == 200 and (b or {}).get("outcome") == "EVIDENCED", f"{st} {b}")
                check("M4: the evidenced stages close COMPLETE/EVIDENCED (INTAKE … CAPITAL_PROJECTION)",
                      all((sg.get(k) or {}).get("status") == "COMPLETE"
                          and (sg.get(k) or {}).get("completionBasis") == "EVIDENCED" for k in PRE_APPROVAL_EVIDENCED),
                      {k: ((sg.get(k) or {}).get("status"), (sg.get(k) or {}).get("completionBasis"))
                       for k in PRE_APPROVAL_EVIDENCED})
                check("M4: the cursor WAITS at PRICING with slaDueAt null and slaBasis GAP_BEHIND_ACT (no clock, no "
                      "false breach)",
                      (v.get("instance") or {}).get("currentStageKey") == "PRICING" and pr.get("slaDueAt") is None
                      and pr.get("slaBasis") == "GAP_BEHIND_ACT", pr)
                check("M4: nothing is SKIPPED under OFF",
                      not [k for k, s in sg.items() if s.get("status") == "SKIPPED"], [k for k, s in sg.items()
                                                                                       if s.get("status") == "SKIPPED"])
                own = tr.get("owner") or {}
                check("M4: followsEvidence is false and the owner is NOT_TRACKED naming PRICING",
                      tr.get("followsEvidence") is False and own.get("basis") == "NOT_TRACKED"
                      and tr.get("gapStageKey") == "PRICING" and "PRICING" in str(own.get("reason") or tr.get("gapReason")),
                      tr)
            stop(p4)
            # ---- M5: body fields on a CLOSING call (finding 203) ----------------------------------------------
            # The stack's notifier closes every stage before the suite can post, so a closing call with body
            # fields is only observable on a private workflow decision-service never reaches. Catch-up
            # NOT_RECORDED (the stack's mode) so the DECIDED act lands on an open APPROVAL.
            w5dir = os.path.join(work, "wf5")
            os.makedirs(w5dir)
            env5 = dict(env4, HELIX_WORKFLOW_EVIDENCE_CATCH_UP="NOT_RECORDED")
            p5, w5, log5 = boot("workflow-service", env5, w5dir)
            procs.append(p5)
            check("M5: a second private workflow-service (catch-up NOT_RECORDED, own data dir) came up", w5 is not None,
                  log5)
            if w5:
                st, b = evidence_post(refW, {"act": "CREDIT_DECISION_ROUTED", "evidenceRef": f"decision:{decW['id']}"},
                                      DECISION_SVC, base=w5)
                apr0 = stages_of(wf_view(refW, base=w5)).get("APPROVAL") or {}
                check("M5: precondition — ROUTED is EVIDENCED and APPROVAL is IN_PROGRESS on the private workflow",
                      st == 200 and (b or {}).get("outcome") == "EVIDENCED" and apr0.get("status") == "IN_PROGRESS",
                      f"{st} {b} {apr0}")
                st, finW, deciderW, _ = decide(refW, decW, "APPROVE", "Lifecycle coherence M5.")
                must(st, finW, "approve deal W on the stack")
                st, b = evidence_post(refW, {"act": "CREDIT_DECISION_DECIDED", "evidenceRef": f"decision:{decW['id']}",
                                             "attributedTo": "mallory", "outcome": "DECLINE"}, DECISION_SVC, base=w5)
                v5 = wf_view(refW, base=w5)
                apr = stages_of(v5).get("APPROVAL") or {}
                check("M5: a CLOSING DECIDED carrying {attributedTo: mallory, outcome: DECLINE} is 200 EVIDENCED and "
                      "echoes both in ignoredFields",
                      st == 200 and (b or {}).get("outcome") == "EVIDENCED"
                      and {"attributedTo", "outcome"} <= set((b or {}).get("ignoredFields") or []), f"{st} {b}")
                check("M5: APPROVAL closes COMPLETE/EVIDENCED attributed to the real decider (HUMAN), never mallory, and "
                      "the instance follows the decision history (ACTIVE, not DECLINED)",
                      apr.get("status") == "COMPLETE" and apr.get("completionBasis") == "EVIDENCED"
                      and apr.get("attributedTo") == deciderW and deciderW != "mallory"
                      and apr.get("attributedToKind") == "HUMAN"
                      and (v5.get("instance") or {}).get("status") == "ACTIVE",
                      (deciderW, apr, v5.get("instance")))
            stop(p5)
    finally:
        for p in procs:
            stop(p)
        stub.stop()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
