#!/usr/bin/env python3
"""
Queue truth — a queue row closes when the domain act happens (queue-closes-on-domain-act).

THE LIVE DEFECT. For credit.officer 81 items were open, 49 of them CREDIT_DECISION_APPROVAL rows for deals
already DECIDED. decision-service closed its approval.queue mirror by dedupe key AS THE DECIDER; approval.queue
is ROUND_ROBIN, so the row was usually assigned to somebody else; workflow-service (rightly) refused a person
completing another person's task with 403; TaskClient swallowed the 403. The row stayed ASSIGNED for ever.
The same for CAD_DOCUMENTATION after LIMIT_RELEASED (the CAD checker is never the cad.queue maker), for the
engine's STAGE_* rows of a decided deal, and for mirrors nothing closed at all (CAD deviations, rejected /
CAD-authorised / withdrawn notings, decided concessions).

THE FIX. A domain service closes ITS OWN mirror on workflow-service's system-mirror path
(POST /workflow/api/tasks/mirror/close) as its SERVICE principal (system.<service>), naming the human in
onBehalfOf. This suite proves, every assertion failing on the old code unless marked as a preserved guard:

  1. the system-mirror path admits ONLY a service principal: a HUMAN, an AI_AGENT and a blank actor are 403;
     an identity with no row is 200 NO_TASK; onBehalfOf is mandatory; and the person-facing complete's
     dedupe-key arm (an UNASSIGNED row named by its key) no longer closes for a person who is neither
     assignee nor supervisor;
  2. a single-signatory decision decided by a NON-ASSIGNEE closes its CREDIT_DECISION_APPROVAL row
     COMPLETED, completedBy system.decision-service, onBehalfOf the decider — while a person still gets 403
     completing someone else's row on the normal path (preserved), a person gets 403 on the mirror path, and
     another service cannot close this service's mirror (mirroredBy);
     the rating's RATING_APPROVAL row is closed the same way by system.risk-service;
  3. a committee decision closes its DEC row on behalf of the member whose vote closed the round; the
     engine's STAGE_INTAKE row is closed AT ROUTE by the engine itself (ENGINE_STAGE_CLOSED, completedBy
     system.workflow-service, on behalf of the router: the route is evidence, LIFECYCLE-PLAN §5.5), and
     the STAGE_APPROVAL rows are closed on the decision by EITHER path (the engine's gate close or the
     decision's mirror) on behalf of the closing member, leaving STAGE_DOCUMENTATION open;
  4. CAD: a decided deviation closes its CAD_DEVIATION_APPROVAL row; CAD complete by a non-assignee checker
     closes CAD_DOCUMENTATION and (by either path) the STAGE_DOCUMENTATION row; limit release is an
     idempotent re-close;
  5. notings: reject, CAD-authorise and withdraw (WITHDRAWN, not COMPLETED) close the NOTING_APPROVAL row;
     concessions: L1 reject and L2 approve close PRICING_EXCEPTION_APPROVAL (an L1-approved two-level one
     stays open), pricing of record byte-identical; IP notes: approve closes, withdraw is WITHDRAWN;
  6. a refusal is never silent: a row pre-squatted under a foreign mirroredBy is refused 403 and risk-service
     stamps QUEUE_MIRROR_CLOSE_FAILED on its own trail — the rating confirm itself is unaffected;
  7. reconcile (decision-service and risk-service) closes rows whose domain act already happened (stale rework
     rows here, the live stale rows on a shared book), reports a refused close instead of skipping it, and
     touches no decision / rating / price; afterwards no open approval-queue row of an approval-queue member
     belongs to a DECIDED decision. origination-service has the same reconcile for IP notes
     (POST /origination/api/queue-mirror/reconcile, named X-Actor, close only): stale rows of an APPROVED and a
     WITHDRAWN note close on behalf of the approver / raiser (WITHDRAWN as WITHDRAWN), a PENDING note's row
     stays open, every IP note is byte-identical, the run is SYSTEM-audited and idempotent.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = str(int(time.time() * 1000))[-7:]
DECISION_SVC = "system.decision-service"
RISK_SVC = "system.risk-service"
ORIGINATION_SVC = "system.origination-service"
OPEN = ("OPEN", "ASSIGNED")
MIRROR_PATH = "SYSTEM_MIRROR"
# LIFECYCLE-PLAN §5.5: whenever the ENGINE closes a stage (evidence, gate, carry, sweep), it closes that
# stage's own STAGE_<key> rows itself, as system.workflow-service on behalf of the domain human.
WORKFLOW_SVC = "system.workflow-service"
ENGINE_PATH = "ENGINE_STAGE_CLOSED"


def call(method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def canon(o):
    return json.dumps(o, sort_keys=True)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def tasks_for(subject_type, ref):
    st, t = call("GET", f"/workflow/api/tasks/subject?type={q(subject_type)}&ref={q(ref)}")
    return t if st == 200 and isinstance(t, list) else []


def task(tref):
    st, t = call("GET", f"/workflow/api/tasks/{q(tref)}")
    return t if st == 200 and isinstance(t, dict) else {}


def timeline(tref):
    st, t = call("GET", f"/workflow/api/tasks/{q(tref)}/timeline")
    return t if st == 200 and isinstance(t, list) else []


def subject_audit(svc, subject_type, subject_id):
    st, ev = call("GET", f"/{svc}/api/audit/subject?type={q(subject_type)}&id={q(subject_id)}")
    return ev if st == 200 and isinstance(ev, list) else []


def pl(t):
    return (t or {}).get("payload") or {}


def mirror_closed(t, service, on_behalf, status="COMPLETED"):
    p = pl(t)
    return ((t or {}).get("status") == status and p.get("completedBy") == service
            and p.get("onBehalfOf") == on_behalf and p.get("completionPath") == MIRROR_PATH)


def engine_closed(t, on_behalf, status="COMPLETED"):
    """A STAGE_<key> row the workflow engine closed itself when it closed the stage (LIFECYCLE-PLAN §5.5)."""
    p = pl(t)
    return ((t or {}).get("status") == status and p.get("completedBy") == WORKFLOW_SVC
            and p.get("onBehalfOf") == on_behalf and p.get("completionPath") == ENGINE_PATH)


def either_path(t, on_behalf, status="COMPLETED"):
    """A STAGE row closed on the domain act by EITHER the engine (its own stage close, on the evidence or the
    gate) or the domain service's mirror — whichever ran first; both name the same human."""
    return mirror_closed(t, DECISION_SVC, on_behalf, status) or engine_closed(t, on_behalf, status)


def brief(t):
    return {k: (t or {}).get(k) for k in ("taskRef", "taskType", "status", "assignee", "dedupeKey")} | {
        k: pl(t).get(k) for k in ("completedBy", "onBehalfOf", "domainAct", "completionPath", "mirroredBy")}


def _instant(s):
    """ISO-8601 instant (Z, up to nanoseconds) -> aware datetime; None when absent or unparseable."""
    if not s:
        return None
    s = str(s).replace("Z", "+00:00")
    if "." in s:
        head, rest = s.split(".", 1)
        n = 0
        while n < len(rest) and rest[n].isdigit():
            n += 1
        frac, tz = rest[:n], rest[n:]
        s = f"{head}.{(frac + '000000')[:6]}{tz}"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def opened_after(created_at, decided_at):
    c, d = _instant(created_at), _instant(decided_at)
    return c is not None and d is not None and c > d


def one(rows, task_type, dedupe=None):
    return [t for t in rows if t.get("taskType") == task_type and (dedupe is None or t.get("dedupeKey") == dedupe)]


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    def line(v):
        return {"value": v, "sourceDocument": f"queue_truth_{SUF}.pdf", "sourcePage": "P12",
                "coordinates": "tbl1", "confidence": 0.97}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def new_deal(tag, amount):
    """counterparty -> application -> spread -> confirm (the smoke's healthy financials)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Queue Truth {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"QT{tag}{SUF}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 36, "purpose": f"Queue truth {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    app = must(st, app, f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9,
               0.2e9, 2.8e9, 0.7e9),
        period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9,
               1.25e9, 0.2e9, 2.5e9, 0.6e9)]}, actor="analyst.user")[:2], f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")[:2],
         f"spread confirm {tag}")
    return cp, ref


CONFIRMER = {"CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee", "CRO": "cro"}


def rate_and_confirm(ref, tag):
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")[:2], f"rate {tag}")
    st, sa = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
    sa = must(st, sa, f"scoring approval {tag}")
    who = CONFIRMER.get(str(sa.get("requiredAuthority")), "cro")
    st, conf = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=who)
    return who, sa, st, conf


# ---- committee members (as e2e_smoke): distinct seeded holders of the routed rank, the router excluded ----
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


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


print("== 1. The system-mirror path admits only a SERVICE principal ==")
PROBE = {"subjectType": "CreditDecision", "subjectRef": f"QT-NONE-{SUF}", "taskType": "CREDIT_DECISION_APPROVAL",
         "dedupeKey": f"DEC:qt{SUF}", "onBehalfOf": "credit.officer", "domainAct": "PROBE"}
st, b = call("POST", "/workflow/api/tasks/mirror/close", PROBE, actor="credit.officer")
check("a HUMAN principal on the system-mirror path is refused 403 (a person can never close a task through it)",
      st == 403 and "HUMAN" in json.dumps(b), f"{st} {b}")
st, b = call("POST", "/workflow/api/tasks/mirror/close", PROBE)
check("a blank X-Actor on the system-mirror path is 403", st == 403, f"{st} {b}")
AI_AGENT = f"ai.agent.queue{SUF}"
st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
               {"recordKey": AI_AGENT, "payload": {"displayName": f"Queue AI agent {SUF}", "roles": ["AI_AGENT"]}},
               actor="config.admin")
rec = must(st, rec, "submit the AI_AGENT ACTOR_ROLE record")
must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")[:2],
     "approve the AI_AGENT ACTOR_ROLE record")
time.sleep(6)   # workflow-service's ActorDirectory cache TTL (5s default)
st, b = call("POST", "/workflow/api/tasks/mirror/close", PROBE, actor=AI_AGENT)
check("an AI_AGENT principal on the system-mirror path is 403", st == 403 and "AI_AGENT" in json.dumps(b),
      f"{st} {b}")
st, b = call("POST", "/workflow/api/tasks/mirror/close", PROBE, actor=DECISION_SVC)
check("a SERVICE principal is admitted; an identity with no row is 200 NO_TASK and closes nothing",
      st == 200 and isinstance(b, dict) and b.get("outcome") == "NO_TASK" and b.get("closed") == []
      and b.get("completedBy") == DECISION_SVC and b.get("onBehalfOf") == "credit.officer", f"{st} {b}")
st, b = call("POST", "/workflow/api/tasks/mirror/close", {**PROBE, "onBehalfOf": " "}, actor=DECISION_SVC)
check("onBehalfOf (who performed the domain act) is mandatory (400)", st == 400, f"{st} {b}")
st, b = call("POST", "/workflow/api/tasks/mirror/close", {**PROBE, "closeAs": "APPROVED"}, actor=DECISION_SVC)
check("closeAs outside COMPLETED / WITHDRAWN is 400 (the mirror never approves anything)", st == 400, f"{st} {b}")
# The person-facing complete's dedupe-key arm IS a system-mirror path too: an UNASSIGNED row named by its
# dedupe key used to close for anybody who asked.
UKEY = f"QT-UNASSIGNED:{SUF}"
st, urow = call("POST", "/workflow/api/tasks", {"subjectType": "QueueTruth", "subjectRef": f"QT-{SUF}",
                                                "taskType": "QT_PROBE", "queueKey": f"QT_NOPOOL_{SUF}",
                                                "dedupeKey": UKEY}, actor="rm.user")
urow = must(st, urow, "an unassigned probe row")
check("non-vacuity: the probe row is OPEN with no assignee", urow.get("status") == "OPEN" and not urow.get("assignee"),
      str(brief(urow)))
st, b = call("POST", f"/workflow/api/tasks/{q(UKEY)}/complete", {"note": "not my queue"}, actor="credit.officer")
check("a HUMAN who is neither assignee nor supervisor cannot close an unassigned row by its dedupe key (403; "
      "was 200)", st == 403 and task(urow["taskRef"]).get("status") == "OPEN", f"{st} {b}")
st, b = call("POST", f"/workflow/api/tasks/{q(UKEY)}/complete", {"note": "no actor at all"})
check("…nor can a request that simply omits X-Actor (an absent name is not a service principal here)",
      st == 403 and task(urow["taskRef"]).get("status") == "OPEN", f"{st} {b}")
st, b = call("POST", f"/workflow/api/tasks/{q(UKEY)}/complete", {"note": "system close"}, actor="system")
check("PRESERVED: a system principal still closes it by its dedupe key",
      st == 200 and ((b or {}).get("task") or {}).get("status") == "COMPLETED", f"{st} {b}")


print("== 2. Single-signatory decision decided by a NON-ASSIGNEE closes its approval row ==")
cpA, refA = new_deal("A", 40_000_000)
whoA, saA, st, confA = rate_and_confirm(refA, "A")
check("deal A's rating confirmed by the authority the scoring policy requires (approval was required)",
      st == 200 and (confA or {}).get("confirmed") is True and saA.get("approvalRequired") is True,
      f"{st} {confA} {saA}")
ratA = one(tasks_for("Rating", refA), "RATING_APPROVAL", f"RATING:{refA}")
check("the RATING_APPROVAL row closed as system.risk-service on behalf of the confirmer",
      len(ratA) == 1 and mirror_closed(ratA[0], RISK_SVC, whoA)
      and pl(ratA[0]).get("domainAct") == "RATING_CONFIRMED"
      and pl(ratA[0]).get("mirroredBy") == RISK_SVC, str([brief(t) for t in ratA]))

st, decA = call("POST", f"/decision/api/decisions/{refA}/route", actor="credit.ops")
decA = must(st, decA, "route deal A")
check("deal A routes to an INDIVIDUAL tier (single signatory)",
      decA.get("committeeMode") is False and decA.get("requiredAuthority") in ("RM_HEAD", "CREDIT_OFFICER"),
      str({k: decA.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired")}))
dkeyA = f"DEC:{decA['id']}"
rowsA = one(tasks_for("CreditDecision", refA), "CREDIT_DECISION_APPROVAL", dkeyA)
check("routing opened ONE approval-queue row, stamped mirroredBy system.decision-service",
      len(rowsA) == 1 and rowsA[0].get("status") in OPEN and rowsA[0].get("queueKey") == "approval.queue"
      and pl(rowsA[0]).get("mirroredBy") == DECISION_SVC, str([brief(t) for t in rowsA]))
trefA = rowsA[0]["taskRef"]
# Make the assignee deterministic and NOT the decider: the pool supervisor reassigns it to credit.committee.
st, ass = call("POST", f"/workflow/api/tasks/{trefA}/assign",
               {"assignee": "credit.committee", "reason": "queue-truth: the decider is not the assignee"}, actor="cro")
check("the approval.queue supervisor reassigns the row to credit.committee (fixture)",
      st == 200 and (ass or {}).get("assignee") == "credit.committee" and ass.get("status") == "ASSIGNED", f"{st} {ass}")
# PRESERVED (passes on old and new code): a person still cannot complete another person's task.
st, b = call("POST", f"/workflow/api/tasks/{trefA}/complete", {"note": "not mine"}, actor="credit.officer")
check("PRESERVED: a human non-assignee completing the row by its TSK- ref is 403", st == 403, f"{st} {b}")
st, b = call("POST", f"/workflow/api/tasks/{q(dkeyA)}/complete", {"note": "not mine"}, actor="credit.officer")
check("PRESERVED: a human non-assignee completing it by its dedupe key is 403", st == 403, f"{st} {b}")
CLOSE_A = {"subjectType": "CreditDecision", "subjectRef": refA, "taskType": "CREDIT_DECISION_APPROVAL",
           "dedupeKey": dkeyA, "onBehalfOf": "credit.officer", "domainAct": "CREDIT_DECISION_DECIDED"}
st, b = call("POST", "/workflow/api/tasks/mirror/close", CLOSE_A, actor="credit.officer")
check("a human naming the row on the system-mirror path is 403", st == 403, f"{st} {b}")
st, b = call("POST", "/workflow/api/tasks/mirror/close", CLOSE_A, actor=RISK_SVC)
check("ANOTHER service cannot close decision-service's mirror (mirroredBy) — 403", st == 403, f"{st} {b}")
check("…and neither refusal moved the row (still ASSIGNED to credit.committee)",
      task(trefA).get("status") == "ASSIGNED" and task(trefA).get("assignee") == "credit.committee",
      str(brief(task(trefA))))

st, finA = call("POST", f"/decision/api/decisions/{refA}/decide",
                {"outcome": "APPROVE", "role": decA.get("requiredAuthority"), "rationale": "Within delegation."},
                actor="credit.officer")
finA = must(st, finA, "decide deal A")
check("credit.officer (NOT the assignee) decides deal A",
      finA.get("status") == "DECIDED" and finA.get("decidedBy") == "credit.officer", str(finA))
rowA = task(trefA)
check("THE DEFECT: the CREDIT_DECISION_APPROVAL row is COMPLETED — completedBy system.decision-service, "
      "onBehalfOf the decider (was: ASSIGNED for ever behind a swallowed 403)",
      mirror_closed(rowA, DECISION_SVC, "credit.officer")
      and pl(rowA).get("domainAct") == "CREDIT_DECISION_DECIDED", str(brief(rowA)))
check("the row still names who it was assigned to — the closer is not dressed up as the assignee",
      rowA.get("assignee") == "credit.committee", str(brief(rowA)))
tlA = [e for e in timeline(trefA) if e.get("event") == "COMPLETED"]
check("its timeline has ONE COMPLETED event, by the service principal, typed SYSTEM, naming the decider",
      len(tlA) == 1 and tlA[0].get("actor") == DECISION_SVC and tlA[0].get("actorType") == "SYSTEM"
      and "credit.officer" in (tlA[0].get("note") or ""), str(tlA))
auA = [e for e in subject_audit("workflow", "WorkItem", trefA) if e.get("eventType") == "TASK_COMPLETED"]
check("workflow's TASK_COMPLETED is SYSTEM and its detail records completedBy / onBehalfOf / prior assignee",
      len(auA) == 1 and auA[0].get("actorType") == "SYSTEM"
      and (auA[0].get("detail") or {}).get("completedBy") == DECISION_SVC
      and (auA[0].get("detail") or {}).get("onBehalfOf") == "credit.officer"
      and (auA[0].get("detail") or {}).get("priorAssignee") == "credit.committee"
      and (auA[0].get("detail") or {}).get("completionPath") == MIRROR_PATH,
      str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in auA]))
check("decision-service recorded no mirror-close failure for this decision",
      not [e for e in subject_audit("decision", "QueueMirror", dkeyA)
           if e.get("eventType") == "QUEUE_MIRROR_CLOSE_FAILED"], "")
st, inbox = call("GET", "/workflow/api/tasks/inbox?assignee=credit.committee", actor="credit.committee")
check("the decided deal has left credit.committee's inbox",
      st == 200 and not any(t.get("taskRef") == trefA for t in (inbox or [])), f"{st}")
st, again = call("POST", "/workflow/api/tasks/mirror/close", CLOSE_A, actor=DECISION_SVC)
check("a second close is idempotent: 200 ALREADY_CLOSED, nothing closed, one COMPLETED event",
      st == 200 and (again or {}).get("outcome") == "ALREADY_CLOSED" and again.get("closed") == []
      and len([e for e in timeline(trefA) if e.get("event") == "COMPLETED"]) == 1, f"{st} {again}")


print("== 3. Committee decision closes its row and retires the deal's STAGE_* rows through APPROVAL ==")
cpB, refB = new_deal("B", 400_000_000)
whoB, saB, st, confB = rate_and_confirm(refB, "B")
check("deal B's rating confirmed", st == 200 and (confB or {}).get("confirmed") is True, f"{st} {confB}")
# Before the route: the engine's entry row for INTAKE is open (the instance has sat at INTAKE).
intakeRows = [t for t in one(tasks_for("WorkflowInstance", refB), "STAGE_INTAKE") if t.get("status") in OPEN]
st, decB = call("POST", f"/decision/api/decisions/{refB}/route", actor="credit.ops")
decB = must(st, decB, "route deal B")
check("deal B routes to a committee-class authority (committee mode, quorum >= 2, gate on APPROVAL)",
      decB.get("committeeMode") is True and decB.get("quorumRequired", 0) >= 2
      and decB.get("approvalGateStageKey") == "APPROVAL",
      str({k: decB.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired", "approvalGateStageKey")}))
dkeyB = f"DEC:{decB['id']}"
rowsB = one(tasks_for("CreditDecision", refB), "CREDIT_DECISION_APPROVAL", dkeyB)
check("routing opened ONE approval-queue row for the committee decision",
      len(rowsB) == 1 and rowsB[0].get("status") in OPEN, str([brief(t) for t in rowsB]))
trefB = rowsB[0]["taskRef"]
st, ass = call("POST", f"/workflow/api/tasks/{trefB}/assign",
               {"assignee": "credit.officer", "reason": "queue-truth: no voter is the assignee"}, actor="cro")
check("the committee row is reassigned to credit.officer, who does not vote (fixture)",
      st == 200 and (ass or {}).get("assignee") == "credit.officer", f"{st} {ass}")
stagesB = tasks_for("WorkflowInstance", refB)
stagesB_by = {t["taskRef"]: t for t in stagesB}
approvalRows = [t for t in one(stagesB, "STAGE_APPROVAL") if t.get("status") in OPEN]
check("non-vacuity: before the route the deal had an open STAGE_INTAKE entry row, and convening the committee "
      "left an open STAGE_APPROVAL entry row",
      len(approvalRows) >= 1 and len(intakeRows) >= 1
      and all(pl(t).get("source") == "WORKFLOW_STAGE_ENTRY" for t in approvalRows + intakeRows),
      str([brief(t) for t in stagesB]))
_, wfB = call("GET", f"/workflow/api/workflow/instances/{refB}")
intakeAttr = next((s.get("attributedTo") for s in (wfB or {}).get("stages") or []
                   if s.get("stageKey") == "INTAKE"), None)
check("THE ROUTE IS EVIDENCE: every STAGE_INTAKE row open before the route is COMPLETED by the ENGINE "
      "(ENGINE_STAGE_CLOSED, system.workflow-service) on behalf of INTAKE's own attributed human (the spread's "
      "maker, LIFECYCLE-PLAN §5.5), never the router — it closed its own stage's row when the routed decision's "
      "re-fetched evidence closed INTAKE",
      intakeAttr is not None
      and all(engine_closed(stagesB_by.get(t["taskRef"]), intakeAttr) for t in intakeRows),
      f"{intakeAttr} " + str([brief(stagesB_by.get(t["taskRef"])) for t in intakeRows]))
st, b = call("POST", "/workflow/api/tasks/mirror/close", {
    "subjectType": "QueueTruth", "subjectRef": refB, "taskType": "QT_MADE_UP", "dedupeKey": f"QT-FAKE:{SUF}",
    "onBehalfOf": "nobody", "domainAct": "PROBE", "stagesThrough": "APPROVAL"}, actor=DECISION_SVC)
stillOpen = {t["taskRef"]: t for t in tasks_for("WorkflowInstance", refB)}
check("a service naming a MADE-UP identity sweeps no stage row (NO_TASK, stageRowsClosed empty, the "
      "STAGE_APPROVAL row still open)",
      st == 200 and (b or {}).get("outcome") == "NO_TASK" and b.get("stageRowsClosed") == []
      and all(stillOpen.get(t["taskRef"], {}).get("status") in OPEN for t in approvalRows),
      f"{st} {b}")
members = committee_members(decB.get("requiredAuthority"), ["credit.ops", "credit.officer"],
                            decB.get("quorumRequired"))
check("distinct eligible members resolved (router and assignee excluded)",
      len(members) >= 2 and "credit.ops" not in members and "credit.officer" not in members, str(members))
vote = {"outcome": "APPROVE", "role": decB.get("requiredAuthority"), "rationale": "Strong coverage."}
finB, closer = None, None
for m in members:
    st, finB = call("POST", f"/decision/api/decisions/{refB}/decide", vote, actor=m)
    if st != 200:
        break
    closer = m
    if (finB or {}).get("status") == "DECIDED":
        break
check("the committee decides deal B (DECIDED by COMMITTEE)",
      (finB or {}).get("status") == "DECIDED" and finB.get("decidedBy") == "COMMITTEE", f"{st} {finB}")
rowB = task(trefB)
check("the committee's approval row is COMPLETED as system.decision-service on behalf of the member whose "
      "vote closed the round",
      mirror_closed(rowB, DECISION_SVC, closer) and rowB.get("assignee") == "credit.officer", str(brief(rowB)))
stagesB2 = {t["taskRef"]: t for t in tasks_for("WorkflowInstance", refB)}
check("THE STAGE ROWS: every STAGE_APPROVAL row open before the decision is now COMPLETED on behalf of the "
      "closing member — by the engine's gate close (ENGINE_STAGE_CLOSED) or the decision's mirror (SYSTEM_MIRROR), "
      "whichever ran first (was: open beside a DECIDED decision); the STAGE_INTAKE rows stay closed by the route",
      all(either_path(stagesB2.get(t["taskRef"]), closer) for t in approvalRows)
      and all(engine_closed(stagesB2.get(t["taskRef"]), intakeAttr) for t in intakeRows),
      str([brief(stagesB2.get(t["taskRef"])) for t in approvalRows + intakeRows]))
docRows = [t for t in stagesB2.values() if t.get("taskType") == "STAGE_DOCUMENTATION"]
check("STAGE_DOCUMENTATION (documentation still owed) is minted by the engine and left OPEN by the decision",
      len(docRows) >= 1 and all(t.get("status") in OPEN for t in docRows), str([brief(t) for t in docRows]))


print("== 4. CAD: deviation, completion by a non-assignee checker, limit release ==")
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": refB, "counterpartyName": cpB["legalName"], "cpType": "NEW"}, actor="cad.officer")
cad = must(st, cad, "CAD initiate (deal B)")
case_id = cad["cadCase"]["id"]
items = cad["items"]
check("non-vacuity: the CAD case opened with a checklist", len(items) >= 1, str(len(items)))
cadRows = one(tasks_for("CadCase", refB), "CAD_DOCUMENTATION", f"CAD:{case_id}")
check("opening the case created ONE cad.queue row (mirroredBy decision-service)",
      len(cadRows) == 1 and cadRows[0].get("status") in OPEN and pl(cadRows[0]).get("mirroredBy") == DECISION_SVC,
      str([brief(t) for t in cadRows]))
cadRef = cadRows[0]["taskRef"]
st, ass = call("POST", f"/workflow/api/tasks/{cadRef}/assign",
               {"assignee": "cad.ops", "reason": "queue-truth: the checker is not the assignee"}, actor="credit.ops")
check("the cad.queue supervisor reassigns the row to cad.ops (fixture)",
      st == 200 and (ass or {}).get("assignee") == "cad.ops", f"{st} {ass}")
for it in items[:-1]:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-QT"}, actor="cad.officer")
last = items[-1]
st, dev = call("POST", f"/decision/api/cad/items/{last['id']}/deviation",
               {"type": "WAIVER", "reason": "queue-truth waiver"}, actor="cad.officer")
dev = must(st, dev, "raise deviation")
devRows = one(tasks_for("CadCase", refB), "CAD_DEVIATION_APPROVAL", f"DEV:{dev['id']}")
check("the deviation opened ONE approval row", len(devRows) == 1 and devRows[0].get("status") in OPEN,
      str([brief(t) for t in devRows]))
must(*call("POST", f"/decision/api/cad/deviations/{dev['id']}/decision", {"approve": True, "comment": "L1"},
           actor="cad.l1")[:2], "deviation L1")
check("an L1-approved deviation (L2 still owed) keeps its row open",
      task(devRows[0]["taskRef"]).get("status") in OPEN, str(brief(task(devRows[0]["taskRef"]))))
must(*call("POST", f"/decision/api/cad/deviations/{dev['id']}/decision", {"approve": True, "comment": "L2"},
           actor="cad.l2")[:2], "deviation L2")
devRow = task(devRows[0]["taskRef"])
check("the L2-approved deviation's row is COMPLETED on behalf of the L2 approver (nothing ever closed it before)",
      mirror_closed(devRow, DECISION_SVC, "cad.l2") and pl(devRow).get("domainAct") == "CAD_DEVIATION_APPROVED",
      str(brief(devRow)))
st, comp = call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.maker")
comp = must(st, comp, "CAD complete")
check("cad.maker (a checker who complied nothing, NOT the assignee) completes the case",
      comp["cadCase"]["status"] == "COMPLETED", str(comp.get("cadCase")))
cadRow = task(cadRef)
check("THE DEFECT: the CAD_DOCUMENTATION row is COMPLETED — system.decision-service on behalf of the checker",
      mirror_closed(cadRow, DECISION_SVC, "cad.maker") and pl(cadRow).get("domainAct") == "CAD_COMPLETED"
      and cadRow.get("assignee") == "cad.ops", str(brief(cadRow)))
stagesB3 = {t["taskRef"]: t for t in tasks_for("WorkflowInstance", refB)}
check("the deal's STAGE_DOCUMENTATION row is COMPLETED on the same act, on behalf of the checker, by either path "
      "(the decision's mirror or the engine closing DOCUMENTATION on the re-fetched CAD_COMPLETED evidence)",
      all(either_path(stagesB3.get(t["taskRef"]), "cad.maker") for t in docRows),
      str([brief(stagesB3.get(t["taskRef"])) for t in docRows]))
st, rel = call("POST", f"/decision/api/cad/cases/{case_id}/limit-release",
               {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True, "comment": "ok"},
               actor="cad.maker")
check("limit release succeeds (LIMIT_RELEASED)", st == 200 and rel["cadCase"]["status"] == "LIMIT_RELEASED",
      f"{st} {rel and rel.get('cadCase')}")
check("limit release re-closes idempotently: still COMPLETED, exactly one COMPLETED event",
      task(cadRef).get("status") == "COMPLETED"
      and len([e for e in timeline(cadRef) if e.get("event") == "COMPLETED"]) == 1,
      str([e.get("event") for e in timeline(cadRef)]))


print("== 5. Notings: reject, CAD authorise and withdraw close the approval row ==")
st, nts = call("GET", "/config/api/masters/NOTING_TYPE", actor="rm.user")
have = {r.get("recordKey") for r in (nts or []) if r.get("status", "ACTIVE") == "ACTIVE"} if st == 200 else set()
for key, payload in (("CAM_NOTE", {"routing": "FIXED_ROLE", "approverRole": "CREDIT_OFFICER", "cadRequired": False,
                                   "fields": ["reviewPeriod", "summary"]}),
                     ("DEFERRAL_WAIVER", {"routing": "FIXED_ROLE", "approverRole": "CREDIT_OFFICER",
                                          "cadRequired": True, "fields": ["docRef", "reason"]})):
    if key not in have:
        st, rec = call("POST", "/config/api/masters/NOTING_TYPE", {"recordKey": key, "payload": payload},
                       actor="master.maker")
        rec = must(st, rec, f"seed NOTING_TYPE {key}")
        must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="master.checker")[:2],
             f"approve NOTING_TYPE {key}")


def noting(ntype, title):
    st, n = call("POST", "/decision/api/notings", {"notingType": ntype, "subjectType": "Application",
                                                   "subjectRef": refA, "title": title}, actor="rm.user")
    n = must(st, n, f"create {ntype}")
    must(*call("POST", f"/decision/api/notings/{n['notingRef']}/submit", actor="rm.user")[:2], f"submit {ntype}")
    rows = one(tasks_for("Noting", n["notingRef"]), "NOTING_APPROVAL", f"NTG:{n['notingRef']}")
    check(f"{ntype}: submitting opened ONE NOTING_APPROVAL row", len(rows) == 1 and rows[0].get("status") in OPEN,
          str([brief(t) for t in rows]))
    return n["notingRef"], rows[0]["taskRef"] if rows else None


nRej, tRej = noting("CAM_NOTE", "queue-truth reject")
st, b = call("POST", f"/decision/api/notings/{nRej}/reject", {"reason": "queue-truth: not now"}, actor="credit.officer")
check("noting rejected", st == 200 and (b or {}).get("status") == "REJECTED", f"{st} {b}")
check("a REJECTED noting's row is COMPLETED on behalf of the rejecter (was: open for ever)",
      mirror_closed(task(tRej), DECISION_SVC, "credit.officer")
      and pl(task(tRej)).get("domainAct") == "NOTING_REJECTED", str(brief(task(tRej))))
nCad, tCad = noting("DEFERRAL_WAIVER", "queue-truth CAD authorise")
st, b = call("POST", f"/decision/api/notings/{nCad}/approve", {"note": "credit ok"}, actor="credit.officer")
check("a CAD-required noting approves to PENDING_CAD", st == 200 and (b or {}).get("status") == "PENDING_CAD",
      f"{st} {b}")
check("PENDING_CAD keeps the row open (CAD authorisation still owed)", task(tCad).get("status") in OPEN,
      str(brief(task(tCad))))
st, b = call("POST", f"/decision/api/notings/{nCad}/cad-authorize", {"note": "docs perfected"}, actor="cad.maker")
check("CAD authorises the noting", st == 200 and (b or {}).get("status") == "AUTHORIZED", f"{st} {b}")
check("the AUTHORIZED noting's row is COMPLETED on behalf of the CAD authoriser (was: open for ever)",
      mirror_closed(task(tCad), DECISION_SVC, "cad.maker"), str(brief(task(tCad))))
nWd, tWd = noting("CAM_NOTE", "queue-truth withdraw")
st, b = call("POST", f"/decision/api/notings/{nWd}/withdraw", actor="rm.user")
check("the raiser withdraws the noting", st == 200 and (b or {}).get("status") == "WITHDRAWN", f"{st} {b}")
check("a WITHDRAWN noting's row is WITHDRAWN (not COMPLETED) on behalf of the raiser",
      mirror_closed(task(tWd), DECISION_SVC, "rm.user", status="WITHDRAWN"), str(brief(task(tWd))))


print("== 5b. Concessions: a decided pricing exception closes its row; pricing of record PRESERVED ==")
cpD, refD = new_deal("D", 60_000_000)
whoD, saD, st, confD = rate_and_confirm(refD, "D")
must(st, confD, "rating confirm (deal D)")
call("POST", f"/risk/api/risk/{refD}/capital", actor="risk.officer")
must(*call("POST", f"/risk/api/risk/{refD}/pricing", actor="rm.user")[:2], "pricing (deal D)")
st, rsD0 = call("GET", f"/risk/api/risk/{refD}")
rsD0 = must(st, rsD0, "risk snapshot (deal D)")
rateD = rsD0["pricing"]["recommendedRate"]


def pe_row(pe_id):
    rows = one(tasks_for("PricingException", refD), "PRICING_EXCEPTION_APPROVAL", f"PE:{pe_id}")
    return rows[0] if len(rows) == 1 else {}


st, pe1 = call("POST", f"/risk/api/risk/{refD}/pricing/exception",
               {"proposedRate": round(rateD - 0.003, 6), "reason": "queue-truth relationship pricing"}, actor="rm.user")
pe1 = must(st, pe1, "propose single-level concession")
check("non-vacuity: a modest concession queues single-level and mirrors one open row",
      pe1.get("status") == "PENDING_L1" and pe_row(pe1["id"]).get("status") in OPEN, f"{pe1} {brief(pe_row(pe1['id']))}")
st, b = call("POST", f"/risk/api/risk/pricing/exception/{pe1['id']}/decision",
             {"approve": False, "comment": "queue-truth: no"}, actor="credit.officer")
check("the concession is REJECTED at L1", st == 200 and (b or {}).get("status") == "REJECTED", f"{st} {b}")
check("a REJECTED concession's row is COMPLETED as system.risk-service on behalf of the decider "
      "(nothing closed a PE row before)",
      mirror_closed(pe_row(pe1["id"]), RISK_SVC, "credit.officer")
      and pl(pe_row(pe1["id"])).get("domainAct") == "PRICING_EXCEPTION_REJECTED", str(brief(pe_row(pe1["id"]))))
st, pe2 = call("POST", f"/risk/api/risk/{refD}/pricing/exception",
               {"proposedRate": round(rateD * 0.4, 6), "reason": "queue-truth must-win"}, actor="rm.user")
pe2 = must(st, pe2, "propose deep concession")
check("non-vacuity: a deep concession needs two levels", pe2.get("requiredLevels") == 2
      and pe2.get("status") == "PENDING_L1", str(pe2))
must(*call("POST", f"/risk/api/risk/pricing/exception/{pe2['id']}/decision", {"approve": True, "comment": "L1"},
           actor="cro")[:2], "deep concession L1")
check("an L1-approved two-level concession keeps its row open (L2 still owed)",
      pe_row(pe2["id"]).get("status") in OPEN, str(brief(pe_row(pe2["id"]))))
st, b = call("POST", f"/risk/api/risk/pricing/exception/{pe2['id']}/decision", {"approve": True, "comment": "L2"},
             actor="credit.committee")
check("the deep concession is APPROVED at L2", st == 200 and (b or {}).get("status") == "APPROVED", f"{st} {b}")
check("the APPROVED concession's row is COMPLETED on behalf of the L2 approver",
      mirror_closed(pe_row(pe2["id"]), RISK_SVC, "credit.committee"), str(brief(pe_row(pe2["id"]))))
st, rsD1 = call("GET", f"/risk/api/risk/{refD}")
check("INVARIANT: the rating and the authoritative pricing of record are byte-identical across the concession "
      "workflow and its queue closes",
      st == 200 and canon(rsD1.get("rating")) == canon(rsD0.get("rating"))
      and canon(rsD1.get("pricing")) == canon(rsD0.get("pricing")), f"{rsD0.get('pricing')} -> {rsD1.get('pricing')}")


print("== 5c. IP notes: approve and withdraw close the approval row ==")


def ip_note(tag):
    st, n = call("POST", "/origination/api/ip-notes", {
        "counterpartyId": cpD["id"], "counterpartyRef": cpD["reference"], "counterpartyName": cpD["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "proposedAmount": 100_000_000, "currency": "INR", "tenorMonths": 60, "purpose": f"queue-truth {tag}",
        "prospectSummary": "Queue-truth fixture.",
        "payload": {"collateralType": "PROPERTY", "collateralValue": 150_000_000, "secured": True}}, actor="rm.user")
    n = must(st, n, f"create IP note {tag}")
    must(*call("POST", f"/origination/api/ip-notes/{n['ipNoteRef']}/submit", actor="rm.user")[:2],
         f"submit IP note {tag}")
    rows = one(tasks_for("IpNote", n["ipNoteRef"]), "IP_NOTE_APPROVAL", f"IPN:{n['ipNoteRef']}")
    check(f"IP note {tag}: submitting opened ONE approval row", len(rows) == 1 and rows[0].get("status") in OPEN,
          str([brief(t) for t in rows]))
    return n["ipNoteRef"], (rows[0]["taskRef"] if rows else None)


ipA, tIpA = ip_note("approve")
st, b = call("POST", f"/origination/api/ip-notes/{ipA}/approve", {"note": "proceed"}, actor="credit.officer")
check("IP note approved", st == 200 and (b or {}).get("status") == "APPROVED", f"{st} {b}")
check("the APPROVED IP note's row is COMPLETED as system.origination-service on behalf of the approver",
      mirror_closed(task(tIpA), "system.origination-service", "credit.officer"), str(brief(task(tIpA))))
ipW, tIpW = ip_note("withdraw")
st, b = call("POST", f"/origination/api/ip-notes/{ipW}/withdraw", {}, actor="rm.user")
check("IP note withdrawn by its raiser", st == 200 and (b or {}).get("status") == "WITHDRAWN", f"{st} {b}")
check("a WITHDRAWN IP note's row is WITHDRAWN on behalf of the raiser (was: COMPLETED, as if approved)",
      mirror_closed(task(tIpW), "system.origination-service", "rm.user", status="WITHDRAWN"), str(brief(task(tIpW))))


print("== 6. A refusal is never silent ==")
cpC, refC = new_deal("C", 30_000_000)
# A row pre-squatted under the mirror's identity by somebody else, claiming another service as its owner.
st, squat = call("POST", "/workflow/api/tasks", {
    "subjectType": "Rating", "subjectRef": refC, "taskType": "RATING_APPROVAL", "queueKey": f"QT_SQUAT_{SUF}",
    "dedupeKey": f"RATING:{refC}", "payload": {"mirroredBy": "system.origination-service"}}, actor="rm.user")
squat = must(st, squat, "pre-squat the rating mirror identity")
whoC, saC, st, confC = rate_and_confirm(refC, "C")
check("the rating confirm itself succeeds — a queue refusal never touches the domain act",
      st == 200 and (confC or {}).get("confirmed") is True, f"{st} {confC}")
check("risk-service did NOT close a row another service owns (it stays open)",
      task(squat["taskRef"]).get("status") in OPEN, str(brief(task(squat["taskRef"]))))
fails = []
for _ in range(20):
    # The close runs after the confirm commits; its failure line is written on a separate thread in its own
    # transaction (the committed one can take no more writes), so it lands a moment after the response.
    fails = [e for e in subject_audit("risk", "QueueMirror", f"RATING:{refC}")
             if e.get("eventType") == "QUEUE_MIRROR_CLOSE_FAILED"]
    if fails:
        break
    time.sleep(0.25)
check("THE SWALLOW: risk-service stamped QUEUE_MIRROR_CLOSE_FAILED on its own trail (REFUSED, 403, on behalf "
      "of the confirmer)",
      len(fails) == 1 and (fails[0].get("detail") or {}).get("outcome") == "REFUSED"
      and (fails[0].get("detail") or {}).get("httpStatus") == 403
      and (fails[0].get("detail") or {}).get("onBehalfOf") == whoC
      and (fails[0].get("detail") or {}).get("principal") == RISK_SVC,
      str([(e.get("eventType"), e.get("detail")) for e in fails]))


print("== 7. Reconcile closes rows whose domain act already happened; touches no decision ==")
# A stale rework row of deal A's decided approval (what a send-back leaves): legacy-shaped, no mirroredBy.
st, stale = call("POST", "/workflow/api/tasks", {
    "subjectType": "CreditDecision", "subjectRef": refA, "taskType": "CREDIT_DECISION_APPROVAL",
    "queueKey": "approval.queue", "dedupeKey": f"{dkeyA}:rework:1", "payload": {"decisionId": decA["id"]}},
    actor="credit.ops")
stale = must(st, stale, "a stale rework row on a DECIDED decision")
check("non-vacuity: the stale row is open beside a DECIDED decision", stale.get("status") in OPEN, str(brief(stale)))
st, decA_before = call("GET", f"/decision/api/decisions/{refA}/history")
st2, decB_before = call("GET", f"/decision/api/decisions/{refB}/history")
st, b = call("POST", "/decision/api/queue-mirror/reconcile")
check("reconcile needs a named actor (403)", st == 403, f"{st} {b}")
st, rep = call("POST", "/decision/api/queue-mirror/reconcile", actor="credit.ops")
check("reconcile runs (200) with no failures", st == 200 and isinstance(rep, dict) and rep.get("failures") == []
      and rep.get("examined", 0) >= 4, f"{st} {rep}")
staleRow = task(stale["taskRef"])
check("reconcile closed the stale rework row on behalf of the recorded decider",
      mirror_closed(staleRow, DECISION_SVC, "credit.officer"), str(brief(staleRow)))
st, decA_after = call("GET", f"/decision/api/decisions/{refA}/history")
st2, decB_after = call("GET", f"/decision/api/decisions/{refB}/history")
check("INVARIANT: every decision record of both deals is byte-identical across reconcile",
      canon(decA_before) == canon(decA_after) and canon(decB_before) == canon(decB_after), "")
au = subject_audit("decision", "QueueMirror", "decision-service")
check("reconcile is SYSTEM-audited with its requester",
      any(e.get("eventType") == "QUEUE_MIRROR_RECONCILED" and e.get("actorType") == "SYSTEM"
          and (e.get("detail") or {}).get("requestedBy") == "credit.ops" for e in au), str(au[-1:] if au else au))
st, rep2 = call("POST", "/decision/api/queue-mirror/reconcile", actor="credit.ops")
check("a second reconcile closes nothing new (idempotent)",
      st == 200 and rep2.get("rowsClosed") == 0 and rep2.get("stageRowsClosed") == 0, f"{st} {rep2}")

# risk-service's reconcile: a stale rework row of deal D's L2-approved concession closes on behalf of the L2
# approver; deal C's pre-squatted rating row (§6) is REFUSED again and reported, never silently skipped.
st, staleP = call("POST", "/workflow/api/tasks", {
    "subjectType": "PricingException", "subjectRef": refD, "taskType": "PRICING_EXCEPTION_APPROVAL",
    "queueKey": f"QT_PE_{SUF}", "dedupeKey": f"PE:{pe2['id']}:rework:1"}, actor="rm.user")
staleP = must(st, staleP, "a stale rework row on an APPROVED concession")
st, rsD2 = call("GET", f"/risk/api/risk/{refD}")
st, b = call("POST", "/risk/api/queue-mirror/reconcile")
check("risk reconcile needs a named actor (403)", st == 403, f"{st} {b}")
st, rrep = call("POST", "/risk/api/queue-mirror/reconcile", actor="credit.ops")
rfails = (rrep or {}).get("failures") or []
check("risk reconcile runs (200) and REPORTS the pre-squatted rating row as REFUSED 403 (every failure is a "
      "refusal of a foreign-owned row, none an outage)",
      st == 200 and any(f.get("dedupeKey") == f"RATING:{refC}" and f.get("outcome") == "REFUSED"
                        and f.get("httpStatus") == 403 for f in rfails)
      and all(f.get("outcome") == "REFUSED" and str(f.get("dedupeKey", "")).startswith("RATING:") for f in rfails),
      f"{st} {rrep}")
check("risk reconcile closed the stale concession row on behalf of the L2 approver",
      mirror_closed(task(staleP["taskRef"]), RISK_SVC, "credit.committee"), str(brief(task(staleP["taskRef"]))))
st, rsD3 = call("GET", f"/risk/api/risk/{refD}")
check("INVARIANT: deal D's rating and pricing of record are byte-identical across the risk reconcile",
      canon(rsD2) == canon(rsD3), "")

# origination-service's reconcile (IP notes): stale rework rows of §5c's APPROVED note and WITHDRAWN note close
# on behalf of the approver / the raiser (the WITHDRAWN one as WITHDRAWN, never COMPLETED); a PENDING note's
# row is live work and stays open; no IP note moves. There was no origination reconcile at all before (404).
ipP, tIpP = ip_note("pending")
st, staleIA = call("POST", "/workflow/api/tasks", {
    "subjectType": "IpNote", "subjectRef": ipA, "taskType": "IP_NOTE_APPROVAL", "queueKey": f"QT_IPN_{SUF}",
    "dedupeKey": f"IPN:{ipA}:rework:1"}, actor="rm.user")
staleIA = must(st, staleIA, "a stale rework row on an APPROVED IP note")
st, staleIW = call("POST", "/workflow/api/tasks", {
    "subjectType": "IpNote", "subjectRef": ipW, "taskType": "IP_NOTE_APPROVAL", "queueKey": f"QT_IPN_{SUF}",
    "dedupeKey": f"IPN:{ipW}:rework:1"}, actor="rm.user")
staleIW = must(st, staleIW, "a stale rework row on a WITHDRAWN IP note")
check("non-vacuity: both stale IP-note rows are open beside disposed-of notes, the pending note's row is open",
      staleIA.get("status") in OPEN and staleIW.get("status") in OPEN and tIpP and task(tIpP).get("status") in OPEN,
      str([brief(staleIA), brief(staleIW), brief(task(tIpP))]))


def ip_notes_of_record():
    return {r: call("GET", f"/origination/api/ip-notes/{q(r)}") for r in (ipA, ipW, ipP)}


notes_before = ip_notes_of_record()
st, b = call("POST", "/origination/api/queue-mirror/reconcile")
check("origination reconcile needs a named actor (403; the endpoint did not exist before)", st == 403, f"{st} {b}")
st, orep = call("POST", "/origination/api/queue-mirror/reconcile", actor="credit.ops")
ofails = (orep or {}).get("failures") or [] if isinstance(orep, dict) else []
check("origination reconcile runs (200), examines the disposed-of notes, and no failure is an outage or names "
      "this suite's notes", st == 200 and isinstance(orep, dict) and orep.get("examined", 0) >= 2
      and orep.get("rowsClosed", 0) >= 2
      and not any(f.get("outcome") == "UNREACHABLE" or f.get("subjectRef") in (ipA, ipW, ipP) for f in ofails),
      f"{st} {orep}")
check("origination reconcile closed the APPROVED note's stale row on behalf of the approver",
      mirror_closed(task(staleIA["taskRef"]), ORIGINATION_SVC, "credit.officer")
      and pl(task(staleIA["taskRef"])).get("domainAct") == "IP_NOTE_APPROVED", str(brief(task(staleIA["taskRef"]))))
check("...and the WITHDRAWN note's stale row as WITHDRAWN on behalf of the raiser (never COMPLETED)",
      mirror_closed(task(staleIW["taskRef"]), ORIGINATION_SVC, "rm.user", status="WITHDRAWN")
      and pl(task(staleIW["taskRef"])).get("domainAct") == "IP_NOTE_WITHDRAWN", str(brief(task(staleIW["taskRef"]))))
check("...and left the PENDING note's approval row open (it is live work, close-only never guesses)",
      task(tIpP).get("status") in OPEN, str(brief(task(tIpP))))
check("INVARIANT: every IP note of record is byte-identical across the origination reconcile",
      canon(notes_before) == canon(ip_notes_of_record()), "")
oau = subject_audit("origination", "QueueMirror", "origination-service")
check("origination reconcile is SYSTEM-audited with its requester",
      any(e.get("eventType") == "QUEUE_MIRROR_RECONCILED" and e.get("actorType") == "SYSTEM"
          and (e.get("detail") or {}).get("requestedBy") == "credit.ops" for e in oau), str(oau[-1:] if oau else oau))
st, orep2 = call("POST", "/origination/api/queue-mirror/reconcile", actor="credit.ops")
check("a second origination reconcile closes nothing new (idempotent)",
      st == 200 and (orep2 or {}).get("rowsClosed") == 0, f"{st} {orep2}")
# Hygiene: the pending fixture note is withdrawn by its raiser, so no open IP-note row outlives the suite.
call("POST", f"/origination/api/ip-notes/{q(ipP)}/withdraw", {}, actor="rm.user")

# THE HEADLINE, on whatever book this runs against: no approval-queue member holds an open approval row
# for a decision that is already DECIDED, and no open STAGE_APPROVAL row belongs to a deal whose latest
# decision is DECIDED.
stale_dec, stale_stage = [], []
for member in ("credit.officer", "credit.committee"):
    st, ib = call("GET", f"/workflow/api/tasks/inbox?assignee={member}", actor=member)
    for t in (ib or []) if st == 200 else []:
        if t.get("taskType") == "CREDIT_DECISION_APPROVAL":
            did = pl(t).get("decisionId")
            st3, hist = call("GET", f"/decision/api/decisions/{q(t.get('subjectRef'))}/history")
            d = next((x for x in (hist or []) if st3 == 200 and x.get("id") == did), None)
            if d is not None and d.get("status") == "DECIDED":
                stale_dec.append((member, t.get("taskRef"), t.get("dedupeKey")))
        elif t.get("taskType") == "STAGE_APPROVAL":
            st3, latest = call("GET", f"/decision/api/decisions/{q(t.get('subjectRef'))}")
            # A row the engine opened AFTER the decision (a send-back re-entry) is live work, not stale.
            if st3 == 200 and (latest or {}).get("status") == "DECIDED" \
                    and not opened_after(t.get("createdAt"), latest.get("decidedAt")):
                stale_stage.append((member, t.get("taskRef"), t.get("subjectRef")))
check("QUEUE TRUTH: no approval-queue member holds an open CREDIT_DECISION_APPROVAL row for a DECIDED decision",
      not stale_dec, str(stale_dec[:10]))
check("QUEUE TRUTH: no open STAGE_APPROVAL row belongs to a deal whose latest decision is DECIDED",
      not stale_stage, str(stale_stage[:10]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
