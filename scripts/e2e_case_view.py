#!/usr/bin/env python3
"""
The case view — GET /decision/api/case/{ref}: ONE read of the facts the case-led navigator's case state
needs (docs/CASE-NAV-PLAN.md §5.2 "Reads" and §13 "backend follow-ups"), replacing its ~24-read client
fan-out. Plus the CAD-cases-by-application read it needed (GET /decision/api/cad/cases?applicationRef=).

THE CONTRACT this suite pins, each assertion failing on the old code (the endpoint is absent: 404 —
section 0 stops the run there, before any fixture is written):

  1. SHAPE: twenty-eight sections (deal, proposal, spread, rating, pricing, decision, cad, limits, disbursement,
     covenants, mer, workItems — and the rest of CASE-NAV-PLAN §5.2's reads: documents, analysis, proposals,
     commentary, pricingExceptions, schedules, collections, ratingReviews, structure, validity,
     scoringApproval, perfection, cpGates, round, counterparty — and capital, appended last), each
     {state OK|NONE|NOT_STATED, sources, reason, facts, notStated}; readOnly true; notStatedSections names
     exactly the NOT_STATED ones.
  1a. COMPLETE AGAINST THE PER-ENDPOINT READS (case-view-completeness): the facts the navigator's fan-out had
     and the view lacked are quoted too, each equal to a fresh re-read of its endpoint and each failing on
     the code before it (the field / section was absent): the risk summary's CAPITAL row (section capital —
     RWA, capital required, capital ratio, exposure class, EAD, risk weights, packs; currency null and listed
     in notStated because the row states none; NONE for an unpriced deal) and the pricing row's capitalCharge;
     the decision's conditions[] / deviations[] / requireCoiAttestation (latest) and conditions
     (approvingOfRecord), and its routingBasis obligorAggregate / fxSnapshot / note / matrixCurrencySource /
     dealExposureInDealCurrency (deal D routes a USD facility, so its FX snapshot of record is non-empty);
     every CP gate's blockers[] (code, title, description) beside blockerCount; the rating's overriddenBy and
     its score breakdown's gradeSource (the grade rows' 'model of record' / 'scorecard' label); and the latest
     drawdown's authorizedBy / authorizedAt / milestoneSequence (section 6b: deal A drawn, after section 5).
  2. A PURE AGGREGATION: for every section of every deal below, the facts EQUAL what the existing endpoint
     named in its sources answers when re-read now (canonical JSON, so a quoted figure is byte-for-byte —
     a 4.0E7 that came back 40000000 would differ), and every source path is a real, readable GET.
  3. NEVER INVENTS: a NOT_STATED or NONE section carries facts = null and a reason, never a 0 / false; an
     absent upstream field is null and listed, never defaulted.
  3a. THE LOCKS ARE ORIGINATION'S OWN VERDICT: deal.structureLock / financialsLock / lockReasons / lockBasis
     equal GET /origination/api/applications/{ref}/locks (the rule the write guards enforce, evaluated by the
     same code — one owner of the rule); a routed deal reads locked (basis DECISION, the guards' own
     STRUCTURE_LOCKED / FINANCIALS_LOCKED texts naming the decision) and the structure write the verdict
     forbids is in fact 409 STRUCTURE_LOCKED; an un-routed deal reads unlocked (basis OPEN, no reasons); an
     unknown ref's lock read is origination's 404. It FAILS CLOSED as the guards do (section 8b, a private
     origination-service whose decision-service is a released port): an INTAKE deal's lock read is 502 naming
     decision-service, never 'unlocked', and the facility add is the same 502; once the status alone locks,
     the verdict is 200, basis STATUS, decisionRecordRead false. On the old code there was no lock read
     (404) and the view stated structureLock as a null gap.
  4. FAIL-SOFT, PER SECTION: an unknown ref is a 200 whose origination sections (deal / proposal / spread /
     documents / analysis / cpGates / counterparty) read NOT_STATED quoting origination's own 404 reason, while risk / limits / work
     items / the local reads still answer; a
     PRIVATE decision-service (OS-assigned port, empty data dir) whose limit-service and workflow-service
     are a released port (connection refused) answers 200 with exactly limits + workItems NOT_STATED, each
     reason naming its service, and the origination / risk sections still equal to their live endpoints.
  5. READ-ONLY: no X-Actor needed; reading the view writes no audit event about the deal in decision-,
     origination- or risk-service, and the grade / PD / pricing / decision of record are byte-identical
     before and after.
  6. CAD BY APPLICATION: ?applicationRef= answers exactly the deal's cases (equal to the book-wide inbox
     filtered by applicationRef, oldest first) and the book-wide read without it is unchanged.

Fixtures (fresh, suffixed): deal A rated + confirmed + priced, routed, DECIDED APPROVE, a covenant before
and one after the sanction, limit tree built, CAD opened / complied / COMPLETED (asserted) and then
LIMIT_RELEASED (asserted); deal B rated, routed, PENDING_APPROVAL (its open approval row's ownerRole is the
decision's requiredAuthority); deal C whose every spread line is SIMULATED (origination refuses its confirm
409 SIMULATED_SPREAD; the view counts every line as simulated); deal D (INR plus a USD facility, rated, routed —
its routing basis pins an FX snapshot); an unknown ref; and a sweep of up to six live book deals (pending decisions,
released CAD cases, MER items), so MER open items and drawdowns are compared where the book has them.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUF = str(int(time.time() * 1000))[-7:]
PASS, FAIL = 0, 0
SECTIONS = ["deal", "proposal", "spread", "rating", "pricing", "decision", "cad", "limits", "disbursement",
            "covenants", "mer", "workItems", "documents", "analysis", "proposals", "commentary",
            "pricingExceptions", "schedules", "collections", "ratingReviews", "structure", "validity",
            "scoringApproval", "perfection", "cpGates", "round", "counterparty", "capital",
            # LIFECYCLE-PLAN §6.1: appended at the end of the view's `all` map, so the order is stable.
            "lifecycle", "tracker"]
# The sections origination answers: an unknown ref is origination's own 404 in each of them.
ORIGINATION_SECTIONS = ["deal", "proposal", "spread", "documents", "analysis", "cpGates", "counterparty",
                        "lifecycle"]
CONCESSION_PENDING = {"PENDING_L1", "PENDING_L2"}
COLLECTIONS_OPEN = {"OPEN", "RESTRUCTURED", "LEGAL"}
STATES = {"OK", "NONE", "NOT_STATED"}
APPROVING = {"APPROVE", "CONDITIONAL_APPROVE"}
CAD_DONE = {"COMPLETED", "LIMIT_RELEASED"}
MER_OPEN = {"OPEN", "SUBMITTED", "OVERDUE", "ESCALATED"}
TASK_OPEN = {"OPEN", "ASSIGNED"}
# Description strings the view states beside a counted / selected fact (its basis). They are asserted to be
# present and non-empty, then set aside before the facts are compared with the oracle.
BASIS_KEYS = {"proposal": ["mainLineFacilityCountBasis"], "spread": ["basis"],
              "decision": ["approvingOfRecordBasis"], "covenants": ["afterSanctionBasis"],
              "mer": ["openBasis"], "workItems": ["openBasis"], "analysis": ["simulatedBasis"],
              "pricingExceptions": ["pendingBasis"], "collections": ["openBasis"]}
CAD_LATEST_BASIS = ["completedBasis", "checklistBasis"]


# ------------------------------------------------------------------------------------------ plumbing

def call(method, path, body=None, actor=None, base=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except Exception as e:  # connection refused / timeout: a status the checks can read
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:1500]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:800]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def canon(o):
    return json.dumps(o, sort_keys=True)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def free_port():
    """An OS-assigned free port (never one of the stack's or the built-in modules' fixed ports)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def instant(s):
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


def case_view(ref, base=None, actor=None):
    return call("GET", f"/decision/api/case/{q(ref)}", base=base, actor=actor)


# ------------------------------------------------------------------------------------------ the oracle
# Each function re-reads the EXISTING endpoint(s) a section quotes and builds what the section must say.
# Returns (state, facts, reasonNeedle, absentFieldNotes). facts is None unless state is OK.

def pick(src, fields, prefix, notes):
    out = {}
    for f in fields:
        if isinstance(src, dict) and f in src:
            out[f] = src[f]
        else:
            out[f] = None
            notes.append(f"{prefix}{f}: not returned by the source read")
    return out


def gap_from(st, body, svc):
    """What a section reads when its upstream read did not answer 200."""
    msg = body.get("message") if isinstance(body, dict) else None
    return "NOT_STATED", None, (msg or svc), []


DEAL_FIELDS = ["reference", "status", "requestedAmount", "currency", "facilityType", "tenorMonths",
               "counterpartyRef", "counterpartyName", "jurisdiction", "segment", "spreadConfirmed",
               "createdAt", "updatedAt"]


LOCK_FACTS = {"structureLock": "structureLocked", "financialsLock": "financialsLocked", "lockReasons": "reasons",
              "lockBasis": "basis"}


def exp_deal(ref):
    st, app = call("GET", f"/origination/api/applications/{q(ref)}")
    if st != 200:
        return gap_from(st, app, "origination-service")
    notes = []
    facts = pick(app, DEAL_FIELDS, "", notes)
    # The locks are origination's own verdict, quoted (a failed lock read leaves them null, the gap stated).
    st, lk = call("GET", f"/origination/api/applications/{q(ref)}/locks")
    for fact, field in LOCK_FACTS.items():
        facts[fact] = lk.get(field) if st == 200 and isinstance(lk, dict) else None
    return "OK", facts, None, notes


def exp_proposal(ref):
    st, env = call("GET", f"/origination/api/applications/{q(ref)}/envelope")
    if st != 200:
        return gap_from(st, env, "origination-service")
    notes = []
    facts = pick(env, ["totalProposedAmount", "totalProposedBasis", "totalProposedReason", "currency",
                       "proposedByCurrency", "tenorMonths"], "", notes)
    fac = env.get("facilities")
    if isinstance(fac, list):
        facts["mainLineFacilityCount"] = len(fac)
        facts["facilities"] = [pick(f, ["reference", "ordinal", "primary", "facilityType", "amount", "currency"],
                                    "facilities[].", notes) for f in fac]
    else:
        facts["mainLineFacilityCount"] = None
        facts["facilities"] = None
    return "OK", facts, None, notes


def exp_spread(ref):
    st, rows = call("GET", f"/origination/api/applications/{q(ref)}/spread/versions")
    if st != 200:
        return gap_from(st, rows, "origination-service")
    if not rows:
        return "NONE", None, "No spread version", []
    latest = None
    for v in rows:
        if latest is None or (v.get("versionNo") or 0) >= (latest.get("versionNo") or 0):
            latest = v
    notes = []
    facts = pick(latest, ["versionNo", "createdBy", "createdAt", "source", "confirmed", "confirmedBy",
                          "confirmedAt", "note"], "", notes)
    facts["versionCount"] = len(rows)
    return "OK", facts, None, notes


RATING_FIELDS = ["id", "finalGrade", "modelGrade", "pd", "lgd", "overridden", "escalated", "confirmed",
                 "confirmedBy", "confirmedAt", "approvalRequired", "requiredAuthority", "approvalStatus",
                 "createdAt"]
PIN_FIELDS = ["pdPackId", "pdPackCode", "pdPackVersion", "lgdPackCode", "lgdPackVersion", "scorecardPackCode",
              "scorecardPackVersion", "modelKey", "modelVersion", "calibrationSource", "calibrationRef", "pinBasis"]
PRICING_FIELDS = ["id", "recommendedRate", "raroc", "hurdleRaroc", "belowHurdle", "capitalCharge", "createdAt"]
# The risk summary's capital row as the capital section quotes it. currency is named because the navigator
# would show it if the row stated one; the row states none, so it is null and listed in notStated.
CAPITAL_FIELDS = ["id", "exposureClass", "jurisdiction", "ead", "baseRiskWeight", "appliedRiskWeight", "rwa",
                  "capitalRequired", "capitalRatio", "capitalPackCode", "capitalPackVersion", "ecraPackCode",
                  "ecraPackVersion", "createdAt", "currency"]


def exp_rating(ref):
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    if st != 200:
        return gap_from(st, s, "risk-service")
    r = s.get("rating")
    if r is None:
        return "NONE", None, "No rating computed", []
    notes = []
    facts = pick(r, RATING_FIELDS, "", notes)
    facts["pins"] = pick(r, PIN_FIELDS, "pins.", notes)
    facts.update(pick(r, ["overriddenBy"], "", notes))
    facts["scoreBreakdown"] = pick(r.get("scoreBreakdown"), ["gradeSource"], "scoreBreakdown.", notes)
    # Roadmap D1: the lane / flag of the rating of record, quoted from the same summary read.
    facts["ratingOfRecord"] = pick(s.get("ratingOfRecord"), ["mode", "modeBasis", "lane", "flag", "systemCode"],
                                   "ratingOfRecord.", notes)
    return "OK", facts, None, notes


def exp_pricing(ref):
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    if st != 200:
        return gap_from(st, s, "risk-service")
    p = s.get("pricing")
    if p is None:
        return "NONE", None, "No pricing of record", []
    notes = []
    return "OK", pick(p, PRICING_FIELDS, "", notes), None, notes


def exp_capital(ref):
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    if st != 200:
        return gap_from(st, s, "risk-service")
    c = s.get("capital")
    if c is None:
        return "NONE", None, "No capital projection", []
    notes = []
    return "OK", pick(c, CAPITAL_FIELDS, "", notes), None, notes


LATEST_FIELDS = ["id", "status", "outcome", "requiredAuthority", "decisionMode", "committeeMode", "quorumRequired",
                 "committeeLabel", "approvalGateStageKey", "routedBy", "routedExposure", "amount", "currency",
                 "finalGrade", "decidedBy", "deciderRole", "decidedAt", "doaPackCode", "doaPackVersion",
                 "ruleApplied", "createdAt", "requireCoiAttestation", "deviations", "conditions"]
# Every key of the routing basis except its per-facility rows (quoted only where the basis states the key).
BASIS_SUMMARY = ["basis", "routedOn", "currency", "matrixCurrency", "dealCurrency", "requestedAmount",
                 "facilityCount", "fxSource", "dealExposure", "routedExposure", "matrixCurrencySource", "note",
                 "dealExposureInDealCurrency", "obligorAggregate", "fxSnapshot", "exposureNorms"]
SANCTION_FIELDS = ["id", "status", "outcome", "requiredAuthority", "decisionMode", "finalGrade", "routedExposure",
                   "currency", "decidedBy", "decidedAt", "conditions"]


def sanction_of(history):
    rows = [d for d in (history or []) if d.get("status") == "DECIDED"
            and str(d.get("outcome") or "").upper() in APPROVING and instant(d.get("decidedAt"))]
    return max(rows, key=lambda d: instant(d.get("decidedAt"))) if rows else None


def exp_decision(ref):
    st, latest = call("GET", f"/decision/api/decisions/{q(ref)}")
    st2, history = call("GET", f"/decision/api/decisions/{q(ref)}/history")
    if st == 404:
        return "NONE", None, (latest or {}).get("message") if isinstance(latest, dict) else "No decision", []
    if st != 200 or st2 != 200:
        return "NOT_STATED", None, "decision", []
    notes = []
    l = pick(latest, LATEST_FIELDS, "latest.", notes)
    rb = latest.get("routingBasis")
    l["routingBasis"] = None if rb is None else {k: rb[k] for k in BASIS_SUMMARY if k in rb}
    sanction = sanction_of(history)
    facts = {"latest": l, "historyCount": len(history),
             "approvingOfRecord": None if sanction is None else pick(sanction, SANCTION_FIELDS,
                                                                     "approvingOfRecord.", notes)}
    return "OK", facts, None, notes


# decisionId: the credit decision the case was opened for (decision V99.7.48), quoted verbatim (item 404).
CAD_CASE_FIELDS = ["id", "status", "cpType", "checklistKey", "createdBy", "createdAt", "updatedAt", "decisionId"]
CAD_LATEST_FIELDS = ["id", "status", "checklistKey", "createdBy", "createdAt", "updatedAt", "decisionId"]


def cad_cases_of(ref):
    """The deal's CAD cases as TODAY's navigator finds them: the book-wide inbox filtered client-side."""
    st, book = call("GET", "/decision/api/cad/cases")
    if st != 200 or not isinstance(book, list):
        return None
    return sorted([c for c in book if c.get("applicationRef") == ref], key=lambda c: c["id"])


def exp_cad(ref):
    cases = cad_cases_of(ref)
    if cases is None:
        return "NOT_STATED", None, "cad", []
    notes = []
    facts = {"total": len(cases), "cases": [pick(c, CAD_CASE_FIELDS, "cases[].", notes) for c in cases]}
    if not cases:
        facts["latest"] = None
        return "OK", facts, None, notes
    latest = max(cases, key=lambda c: c["id"])
    st, view = call("GET", f"/decision/api/cad/cases/{latest['id']}")
    if st != 200:
        return "NOT_STATED", None, "cad", []
    c = view["cadCase"]
    l = pick(c, CAD_LATEST_FIELDS, "latest.", notes)
    status = c.get("status")
    l["completed"] = None if status is None else status in CAD_DONE
    l["limitReleased"] = None if status is None else status == "LIMIT_RELEASED"
    items = view.get("items") or []
    mandatory = [i for i in items if i.get("mandatory")]
    l["itemCount"] = len(items)
    l["mandatoryTotal"] = len(mandatory)
    l["mandatoryResolved"] = len([i for i in mandatory if i.get("status") in ("COMPLIED", "WAIVED")])
    l["pendingDeviations"] = len([d for d in (view.get("deviations") or [])
                                  if d.get("status") in ("PENDING_L1", "PENDING_L2")])
    facts["latest"] = l
    return "OK", facts, None, notes


def exp_limits(ref):
    st, rs = call("GET", f"/limits/api/limits/by-application/{q(ref)}/release-status")
    if st != 200:
        return gap_from(st, rs, "limit-service")
    notes = []
    return "OK", pick(rs, ["totalNodes", "releaseRequiredNodes", "awaitingRelease", "released", "byStatus",
                           "releasedBy", "releasedAt"], "", notes), None, notes


def exp_disbursement(ref):
    st, rows = call("GET", f"/decision/api/disbursement/{q(ref)}")
    if st != 200:
        return "NOT_STATED", None, "disbursement", []
    by = count_by(rows, "status")
    latest = None
    if rows:
        latest = {k: rows[0].get(k) for k in ["id", "facilityRef", "drawdownNo", "status", "amount", "currency",
                                              "requestedBy", "requestedAt", "releasedAt", "authorizedBy",
                                              "authorizedAt", "milestoneSequence"]}
    return "OK", {"total": len(rows), "byStatus": by, "latest": latest}, None, []


def exp_covenants(ref):
    st, covs = call("GET", f"/decision/api/decisions/{q(ref)}/covenants")
    st2, history = call("GET", f"/decision/api/decisions/{q(ref)}/history")
    if st != 200 or st2 != 200:
        return "NOT_STATED", None, "covenants", []
    facts = {"total": len(covs), "active": len([c for c in covs if c.get("active")])}
    sanction = sanction_of(history)
    if sanction is None:
        facts["addedAfterSanction"] = None
        facts["changedAfterSanction"] = None
    else:
        decided = instant(sanction["decidedAt"])
        added, changed = [], []
        for c in covs:
            created, updated = instant(c.get("createdAt")), instant(c.get("updatedAt"))
            if created is None:
                continue
            if created > decided:
                added.append(c["id"])
            elif updated is not None and updated > decided:
                changed.append(c["id"])
        facts["sanctionDecisionId"] = sanction["id"]
        facts["sanctionDecidedAt"] = sanction["decidedAt"]
        facts["addedAfterSanction"] = sorted(added)
        facts["changedAfterSanction"] = sorted(changed)
    return "OK", facts, None, []


MER_ITEM_FIELDS = ["id", "itemType", "category", "description", "criticality", "owner", "dueDate", "status"]


def exp_mer(ref):
    st, summary = call("GET", f"/decision/api/mer/summary?reference={q(ref)}")
    st2, items = call("GET", f"/decision/api/mer/{q(ref)}")
    if st != 200 or st2 != 200:
        return "NOT_STATED", None, "mer", []
    notes = []
    open_items = [pick(m, MER_ITEM_FIELDS, "openItems[].", notes) for m in items if m.get("status") in MER_OPEN]
    return "OK", {"summary": summary, "openCount": len(open_items), "openItems": open_items}, None, notes


TASK_FIELDS = ["taskRef", "subjectType", "taskType", "queueKey", "assignee", "status", "priority", "dueAt",
               "slaHours", "slaBreached", "reworkCycle", "createdBy", "createdAt"]


def exp_work_items(ref):
    st, rows = call("GET", f"/workflow/api/tasks/subject?ref={q(ref)}")
    if st != 200:
        return gap_from(st, rows, "workflow-service")
    notes = []
    open_rows = []
    for t in rows:
        if t.get("status") not in TASK_OPEN:
            continue
        row = pick(t, TASK_FIELDS, "openItems[].", notes)
        p = t.get("payload") or {}
        key = "requiredAuthority" if p.get("requiredAuthority") is not None else (
            "authority" if p.get("authority") is not None else None)
        row["ownerRole"] = p.get(key) if key else None
        row["ownerRoleKey"] = f"payload.{key}" if key else None
        open_rows.append(row)
    return "OK", {"total": len(rows), "openCount": len(open_rows), "openItems": open_rows}, None, notes


def count_by(rows, field):
    out = {}
    for r in rows:
        v = r.get(field) if isinstance(r, dict) else None
        k = "NOT_STATED" if v is None else (v if isinstance(v, str) else json.dumps(v))
        out[k] = out.get(k, 0) + 1
    return out


def count_true(rows, field, notes):
    yes = len([r for r in rows if r.get(field) is True])
    unstated = len([r for r in rows if not isinstance(r.get(field), bool)])
    if unstated:
        notes.append(f"{field}: {unstated} row(s) of the source read do not state it")
    return yes


def exp_documents(ref):
    st, rows = call("GET", f"/origination/api/applications/{q(ref)}/documents")
    if st != 200:
        return gap_from(st, rows, "origination-service")
    notes = []
    facts = {"total": len(rows), "verified": count_true(rows, "verified", notes),
             "needsReview": count_true(rows, "needsReview", notes), "byClassifiedType": count_by(rows, "classifiedType")}
    return "OK", facts, None, notes


def exp_analysis(ref):
    st, a = call("GET", f"/origination/api/applications/{q(ref)}/analysis")
    if st != 200:
        return gap_from(st, a, "origination-service")
    periods = a.get("periods")
    if not isinstance(periods, list):
        return "NOT_STATED", None, "no periods list", []
    lines = [l for p in periods for l in (p.get("lines") or [])]
    simulated = [l for l in lines if isinstance(l.get("sourceDocument"), str)
                 and l["sourceDocument"].strip().upper() == "SIMULATED"]
    notes = []
    facts = pick(a, ["spreadConfirmed"], "", notes)
    facts.update({"periodCount": len(periods), "lineCount": len(lines), "simulatedLineCount": len(simulated)})
    return "OK", facts, None, notes


def exp_proposals(ref):
    st, rows = call("GET", f"/decision/api/decisions/{q(ref)}/credit-proposal/versions")
    if st != 200:
        return "NOT_STATED", None, "proposals", []
    latest = max(rows, key=lambda p: p.get("version") or 0) if rows else None
    return "OK", {"versionCount": len(rows), "latest": None if latest is None else {
        k: latest.get(k) for k in ["id", "version", "format", "llmDrafted", "generatedBy", "generatedAt"]}}, None, []


def exp_commentary(ref):
    st, rows = call("GET", f"/decision/api/commentary/applications/{q(ref)}")
    if st != 200:
        return "NOT_STATED", None, "commentary", []
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status")}, None, []


CONCESSION_FIELDS = ["id", "status", "requiredAuthority", "requiredLevels", "proposedBy", "approverL1", "createdAt"]


def exp_pricing_exceptions(ref):
    st, rows = call("GET", f"/risk/api/risk/{q(ref)}/pricing/exception")
    if st != 200:
        return gap_from(st, rows, "risk-service")
    notes = []
    pending = [pick(p, CONCESSION_FIELDS, "pending[].", notes) for p in rows if p.get("status") in CONCESSION_PENDING]
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status"), "pendingCount": len(pending),
                  "pending": pending}, None, notes


def exp_schedules(ref):
    st, rows = call("GET", f"/decision/api/covenants/tracking/{q(ref)}")
    if st != 200:
        return "NOT_STATED", None, "schedules", []
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status")}, None, []


def exp_collections(ref):
    st, rows = call("GET", f"/decision/api/collections?reference={q(ref)}")
    if st != 200:
        return "NOT_STATED", None, "collections", []
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status"),
                  "openCount": len([c for c in rows if c.get("status") in COLLECTIONS_OPEN])}, None, []


def exp_rating_reviews(ref):
    st, rows = call("GET", f"/risk/api/rating-review?reference={q(ref)}")
    if st != 200:
        return gap_from(st, rows, "risk-service")
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status")}, None, []


def exp_structure(ref):
    st, v = call("GET", f"/origination/api/applications/{q(ref)}/structure")
    if st == 404:
        return "NONE", None, (v.get("message") if isinstance(v, dict) else None) or "structure", []
    if st != 200:
        return gap_from(st, v, "origination-service")
    notes = []
    facts = pick(v.get("structure") if isinstance(v.get("structure"), dict) else {}, ["structureType", "islamic"],
                 "structure.", notes)
    facts.update(pick(v, ["valid"], "", notes))
    facts["findingCount"] = len(v["findings"]) if isinstance(v.get("findings"), list) else None
    facts["participantCount"] = len(v["participants"]) if isinstance(v.get("participants"), list) else None
    return "OK", facts, None, notes


VALIDITY_FIELDS = ["configured", "ratingId", "confirmed", "grade", "dueDate", "daysToExpiry", "expired", "rung",
                   "reviewItemId", "reviewStatus", "policyKey", "policyVersion", "note"]


def exp_validity(ref):
    st, v = call("GET", f"/risk/api/rating-review/validity?reference={q(ref)}")
    if st != 200:
        return gap_from(st, v, "risk-service")
    notes = []
    return "OK", pick(v, VALIDITY_FIELDS, "", notes), None, notes


def exp_scoring_approval(ref):
    st, v = call("GET", f"/risk/api/risk/{q(ref)}/scoring-approval")
    if st == 404:
        return "NONE", None, (v.get("message") if isinstance(v, dict) else None) or "scoring", []
    if st != 200:
        return gap_from(st, v, "risk-service")
    notes = []
    return "OK", pick(v, ["finalGrade", "approvalRequired", "requiredAuthority", "approvalStatus", "confirmed"], "",
                      notes), None, notes


def exp_perfection(ref):
    st, rows = call("GET", f"/decision/api/perfection/cases?subjectRef={q(ref)}")
    if st != 200:
        return "NOT_STATED", None, "perfection", []
    return "OK", {"total": len(rows), "byStatus": count_by(rows, "status")}, None, []


def exp_cp_gates(ref):
    st, env = call("GET", f"/origination/api/applications/{q(ref)}/envelope")
    if st != 200:
        return gap_from(st, env, "origination-service")
    fac = env.get("facilities")
    if not isinstance(fac, list):
        return "NOT_STATED", None, "no facilities list", []
    gates = []
    notes = []
    for f in fac:
        fr = f.get("reference")
        if not fr:
            continue
        st, g = call("GET", f"/decision/api/cps/gate/{q(ref)}/{q(fr)}")
        if st != 200:
            return "NOT_STATED", None, "cps gate", []
        bl = g.get("blockers")
        gates.append({"facilityRef": g.get("facilityRef"), "canDrawdown": g.get("canDrawdown"),
                      "mandatoryOpen": g.get("mandatoryOpen"), "mandatoryTotal": g.get("mandatoryTotal"),
                      "blockerCount": len(bl or []),
                      "blockers": [pick(b, CP_BLOCKER_FIELDS, "gates[].blockers[].", notes) for b in bl]
                      if isinstance(bl, list) else None})
    return "OK", {"facilityCount": len(fac), "gates": gates}, None, notes


CP_BLOCKER_FIELDS = ["code", "title", "description"]


GATE_FIELDS = ["stageKey", "stageStatus", "armed", "quorum", "approvals", "dissents", "satisfied", "excludedActor",
               "slaDueAt", "slaBreached", "blockedReason"]
VOTE_FIELDS = ["approver", "approverRole", "outcome", "approving", "castAt"]


def exp_round(ref):
    st, latest = call("GET", f"/decision/api/decisions/{q(ref)}")
    if st == 404:
        return "NONE", None, "No decision routed", []
    if st != 200:
        return "NOT_STATED", None, "decision", []
    key = latest.get("approvalGateStageKey")
    if not key:
        return "NONE", None, "names no approval gate", []
    st, g = call("GET", f"/workflow/api/workflow/instances/{q(ref)}/approval-gates/{q(key)}")
    if st != 200:
        return gap_from(st, g, "workflow-service")
    notes = []
    facts = pick(g, GATE_FIELDS, "", notes)
    facts["decisionId"] = latest["id"]
    votes = g.get("recordedApprovals")
    facts["recordedApprovals"] = [pick(v, VOTE_FIELDS, "recordedApprovals[].", notes) for v in votes] \
        if isinstance(votes, list) else None
    return "OK", facts, None, notes


CP_FIELDS = ["reference", "legalName", "kycStatus", "cddTier", "customerRiskCategory", "groupId", "verifiedAt",
             "verifiedBy", "lifecycleStatus", "reKycDueDate"]


def exp_counterparty(ref):
    st, app = call("GET", f"/origination/api/applications/{q(ref)}")
    if st != 200:
        return gap_from(st, app, "origination-service")
    cp_ref = app.get("counterpartyRef")
    if not cp_ref:
        return "NOT_STATED", None, "no counterpartyRef", []
    st, cp = call("GET", f"/counterparty/api/counterparties/by-reference/{q(cp_ref)}")
    if st != 200:
        return gap_from(st, cp, "counterparty-service")
    notes = []
    return "OK", pick(cp, CP_FIELDS, "", notes), None, notes


def exp_lifecycle(ref):
    """LIFECYCLE-PLAN §6.1: origination's own lifecycle verdict (GET /lifecycle, the twin of /locks), quoted
    verbatim. An unknown ref is origination's 404, so the section is NOT_STATED like every origination one."""
    st, v = call("GET", f"/origination/api/applications/{q(ref)}/lifecycle")
    if st != 200:
        return gap_from(st, v, "origination-service")
    if not isinstance(v, dict):
        return "NOT_STATED", None, "origination-service", []
    notes = []
    return "OK", pick(v, LIFECYCLE_FIELDS, "", notes), None, notes


# The verdict fields the lifecycle section quotes, each verbatim (applicationRef is the section's own key).
LIFECYCLE_FIELDS = ["status", "statusBasis", "statusDecisionId", "statusChangedAt", "statusAttributedTo",
                    "derivedStatus", "derivedBasisDecisionId", "expectedEvent", "derivation", "derivationReason",
                    "inSync", "rule"]


TRACKER_INSTANCE_FIELDS = ["status", "currentStageKey", "definitionCode", "definitionVersion", "lastEvidenceAct",
                           "lastEvidenceAt"]
TRACKER_TRACKING_FIELDS = ["followsEvidence", "gapStageKey", "gapReason", "lastEvidenceAct", "lastEvidenceAt",
                           "catchUpMode", "stageSla", "owner"]
TRACKER_STAGE_FIELDS = ["stageKey", "lifecycleRole", "status", "completionBasis", "completedBy", "completedByType",
                        "attributedTo", "attributedToKind", "evidenceKind", "evidenceRef", "enteredAt", "slaDueAt",
                        "slaBreached", "slaBasis"]


def exp_tracker(ref):
    """LIFECYCLE-PLAN §6.1: the workflow instance, quoted — instance.{status, currentStageKey, definitionCode,
    definitionVersion}, tracking.* (followsEvidence, the stage SLA and the owner verdict, workflow-service's
    one rule) and stages[] with the evidence fields. A workflow 404 is NONE; any other failure NOT_STATED."""
    st, v = call("GET", f"/workflow/api/workflow/instances/{q(ref)}")
    if st == 404:
        return "NONE", None, f"No workflow instance for {ref}", []
    if st != 200:
        return gap_from(st, v, "workflow-service")
    notes = []
    inst = v.get("instance") if isinstance(v, dict) else None
    facts = {"instance": pick(inst, TRACKER_INSTANCE_FIELDS, "instance.", notes)}
    tracking = v.get("tracking") if isinstance(v, dict) else None
    if not isinstance(tracking, dict):
        notes.append("tracking: the instance read returned no tracking verdict")
    facts["tracking"] = pick(tracking, TRACKER_TRACKING_FIELDS, "tracking.", notes) \
        if isinstance(tracking, dict) else None
    stages = v.get("stages") if isinstance(v, dict) else None
    if not isinstance(stages, list):
        notes.append("stages: the instance read returned no stages list")
    facts["stages"] = [pick(x, TRACKER_STAGE_FIELDS, "stages[].", notes) for x in stages] \
        if isinstance(stages, list) else None
    return "OK", facts, None, list(dict.fromkeys(notes))


ORACLE = {"deal": exp_deal, "proposal": exp_proposal, "spread": exp_spread, "rating": exp_rating,
          "pricing": exp_pricing, "decision": exp_decision, "cad": exp_cad, "limits": exp_limits,
          "disbursement": exp_disbursement, "covenants": exp_covenants, "mer": exp_mer,
          "workItems": exp_work_items, "documents": exp_documents, "analysis": exp_analysis,
          "proposals": exp_proposals, "commentary": exp_commentary, "pricingExceptions": exp_pricing_exceptions,
          "schedules": exp_schedules, "collections": exp_collections, "ratingReviews": exp_rating_reviews,
          "structure": exp_structure, "validity": exp_validity, "scoringApproval": exp_scoring_approval,
          "perfection": exp_perfection, "cpGates": exp_cp_gates, "round": exp_round,
          "counterparty": exp_counterparty, "capital": exp_capital,
          "lifecycle": exp_lifecycle, "tracker": exp_tracker}


def comparable(name, facts):
    """The section's facts with its stated-basis strings set aside (they are checked separately), and the
    covenant id lists order-normalised (ids are not figures; the read's own order is not part of the contract)."""
    if not isinstance(facts, dict):
        return facts
    f = json.loads(json.dumps(facts))
    for k in BASIS_KEYS.get(name, []):
        f.pop(k, None)
    if name == "cad" and isinstance(f.get("latest"), dict):
        for k in CAD_LATEST_BASIS:
            f["latest"].pop(k, None)
    if name == "covenants":
        for k in ("addedAfterSanction", "changedAfterSanction"):
            if isinstance(f.get(k), list):
                f[k] = sorted(f[k])
    return f


def bases_stated(name, facts):
    """Every counted / selected fact states its basis as a non-empty sentence. The proposal's facility-count
    basis exists only when the envelope returned a facilities list to count."""
    if not isinstance(facts, dict):
        return True

    def said(d, k):
        return isinstance(d.get(k), str) and bool(d[k].strip())

    for k in BASIS_KEYS.get(name, []):
        if name == "proposal" and facts.get("mainLineFacilityCount") is None:
            continue
        if not said(facts, k):
            return False
    if name == "cad" and isinstance(facts.get("latest"), dict):
        return all(said(facts["latest"], k) for k in CAD_LATEST_BASIS)
    return True


def section_matches(name, got, ref):
    """(ok, detail): the case view's section `got` against a fresh re-read of its endpoint(s)."""
    state, facts, needle, notes = ORACLE[name](ref)
    if got.get("state") != state:
        return False, f"state {got.get('state')} != {state} (reason {got.get('reason')})"
    if state == "OK":
        if canon(comparable(name, got.get("facts"))) != canon(comparable(name, facts)):
            return False, f"facts differ:\n      view  {canon(comparable(name, got.get('facts')))[:700]}" \
                          f"\n      read  {canon(comparable(name, facts))[:700]}"
        if not bases_stated(name, got.get("facts")):
            return False, f"a stated basis is missing: {got.get('facts')}"
        missing = [n for n in notes if n not in (got.get("notStated") or [])]
        if missing:
            return False, f"absent upstream fields not listed in notStated: {missing}"
        return True, ""
    if got.get("facts") is not None:
        return False, f"a {state} section carries facts: {got.get('facts')}"
    if not (got.get("reason") or "").strip():
        return False, f"a {state} section states no reason"
    if needle and needle not in (got.get("reason") or ""):
        return False, f"reason {got.get('reason')!r} does not quote {needle!r}"
    return True, ""


def compare_all(ref, label, base=None):
    """Every section of the view equals its endpoint; one re-read of both on a mismatch (a book row may have
    moved between the two reads). Returns the view."""
    st, cv = case_view(ref, base=base)
    check(f"{label}: GET /decision/api/case/{{ref}} answers 200 with no X-Actor", st == 200, f"{st} {cv}")
    if st != 200:
        return None
    for name in SECTIONS:
        ok, detail = section_matches(name, cv.get(name) or {}, ref)
        if not ok:
            st, cv2 = case_view(ref, base=base)
            if st == 200:
                cv = cv2
                ok, detail = section_matches(name, cv.get(name) or {}, ref)
        check(f"{label}: section {name} ({(cv.get(name) or {}).get('state')}) equals its endpoint's answer",
              ok, detail)
    return cv


def shape_ok(cv):
    problems = []
    if not isinstance(cv, dict):
        return ["not an object"]
    if cv.get("readOnly") is not True:
        problems.append("readOnly is not true")
    for name in SECTIONS:
        s = cv.get(name)
        if not isinstance(s, dict):
            problems.append(f"{name}: missing")
            continue
        if s.get("state") not in STATES:
            problems.append(f"{name}: state {s.get('state')}")
        src = s.get("sources")
        if not (isinstance(src, list) and src and all(isinstance(x, str) and x.startswith("GET /") for x in src)):
            problems.append(f"{name}: sources {src}")
        if not isinstance(s.get("notStated"), list):
            problems.append(f"{name}: notStated {s.get('notStated')}")
        if s.get("state") == "OK" and not isinstance(s.get("facts"), dict):
            problems.append(f"{name}: OK without facts")
    named = [n for n in SECTIONS if (cv.get(n) or {}).get("state") == "NOT_STATED"]
    if cv.get("notStatedSections") != named:
        problems.append(f"notStatedSections {cv.get('notStatedSections')} != {named}")
    return problems


# Sections whose endpoint answers 404 to mean "none yet" (the view reads them NONE): a standard deal has no
# structure, an unrated deal no scoring approval, a never-routed deal no latest decision, a deal with no workflow
# instance no tracker (LIFECYCLE-PLAN §6.1).
NONE_BY_404 = {"structure", "scoringApproval", "decision", "tracker"}


def sources_readable(cv):
    """Every source of every OK / NONE section is a real GET that answers now: 200, or — for a NONE section whose
    endpoint uses 404 for 'none yet' — exactly that 404."""
    bad = []
    for name in SECTIONS:
        s = cv.get(name) or {}
        if s.get("state") == "NOT_STATED":
            continue
        for src in s.get("sources") or []:
            st, _ = call("GET", src[len("GET "):])
            if st != 200 and not (st == 404 and s.get("state") == "NONE" and name in NONE_BY_404):
                bad.append(f"{name}: {src} -> {st}")
    return bad


# ------------------------------------------------------------------------------------------ fixtures

def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo, src=None):
    def line(v):
        return {"value": v, "sourceDocument": src or f"case_view_{SUF}.pdf", "sourcePage": "P12",
                "coordinates": "tbl1", "confidence": 0.97}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def new_deal(tag, amount, src=None, confirm=True, extra_facilities=()):
    """counterparty -> application -> spread -> confirm (the smoke's healthy financials). With src, every
    spread line names that sourceDocument; confirm=False leaves the spread unconfirmed; extra_facilities
    ((type, amount, currency), ...) adds main-line facilities beside the primary before the spread."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Case View {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"CV{tag}{SUF}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 36, "purpose": f"Case view {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    app = must(st, app, f"application {tag}")
    ref = app["reference"]
    for ftype, famt, fccy in extra_facilities:
        must(*call("POST", f"/origination/api/applications/{ref}/facilities",
                   {"facilityType": ftype, "amount": famt, "currency": fccy, "tenorMonths": 12,
                    "purpose": f"Case view {tag} additional facility"}, actor="rm.user")[:2],
             f"add a {fccy} {ftype} facility ({tag})")
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9,
               0.2e9, 2.8e9, 0.7e9, src=src),
        period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9,
               1.25e9, 0.2e9, 2.5e9, 0.6e9, src=src)]}, actor="analyst.user")[:2], f"spread {tag}")
    if confirm:
        must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")[:2],
             f"spread confirm {tag}")
    return cp, ref


CONFIRMER = {"CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee", "CRO": "cro"}


def rate_confirm_price(ref, tag, price=True):
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")[:2], f"rate {tag}")
    st, sa = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
    sa = must(st, sa, f"scoring approval {tag}")
    who = CONFIRMER.get(str(sa.get("requiredAuthority")), "cro")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=who)[:2], f"rating confirm {tag}")
    if price:
        must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")[:2], f"capital {tag}")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")[:2], f"pricing {tag}")


_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide(ref, routed, outcome="APPROVE", conditions=None):
    body = {"outcome": outcome, "role": routed.get("requiredAuthority"), "rationale": "Case view fixture."}
    if conditions:
        # Free-text conditions of sanction: recorded on the decision verbatim (they create no CP register item).
        body["conditions"] = list(conditions)
    if not routed.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="credit.officer")
    st, out = 0, None
    for m in committee_members(routed.get("requiredAuthority"), routed.get("routedBy"), routed.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out


COVENANT = {"covenantType": "FINANCIAL_MAINTENANCE", "metric": "DSCR", "operator": ">=", "threshold": 1.25,
            "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
            "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}


def figures_of_record(ref):
    """The authoritative rating / pricing / decision — byte-identical before and after reading the view."""
    _, s = call("GET", f"/risk/api/risk/{q(ref)}")
    _, d = call("GET", f"/decision/api/decisions/{q(ref)}/history")
    return canon({"risk": s, "decisions": d})


def audit_about(ref):
    """The audit ids about the deal in each service the view reads from. Notification sweeps (a background
    job that may remind about the deal at any moment) are set aside: they are not written by a read."""
    out = {}
    for svc in ("decision", "origination", "risk"):
        st, ev = call("GET", f"/{svc}/api/audit?q={q(ref)}&limit=500")
        out[svc] = sorted(e.get("id") for e in ev if not str(e.get("eventType") or "").startswith(("NOTIF", "REMIND"))
                          ) if st == 200 and isinstance(ev, list) else f"HTTP {st}"
    return out


# ------------------------------------------------------------------------------------------ the run

def main():
    print("== 0. The case view exists (absent on the old code: 404) ==")
    st, probe = case_view(f"HLX-CASEVIEW-NONE-{SUF}")
    check("GET /decision/api/case/{ref} is a route (200 for an unknown ref — its gaps are stated, not a 404)",
          st == 200 and isinstance(probe, dict) and probe.get("applicationRef") == f"HLX-CASEVIEW-NONE-{SUF}",
          f"{st} {probe}")
    if st != 200:
        print(f"\n{PASS} passed, {FAIL} failed")
        sys.exit(1)

    print("\n== 1. An UNKNOWN ref: 200, every gap stated, nothing invented ==")
    uref = f"HLX-CASEVIEW-NONE-{SUF}"
    problems = shape_ok(probe)
    check(f"U: the view has all {len(SECTIONS)} sections with a valid state, sources and notStated; readOnly",
          not problems, problems)
    for name in ORIGINATION_SECTIONS:
        s = probe.get(name) or {}
        check(f"U: {name} is NOT_STATED, facts null, the reason quoting origination's own 404 "
              f"('No application: {uref}') and naming origination-service",
              s.get("state") == "NOT_STATED" and s.get("facts") is None
              and f"No application: {uref}" in (s.get("reason") or "")
              and "origination-service" in (s.get("reason") or ""), s)
    for name, needle in (("rating", "No rating computed"), ("pricing", "No pricing of record"),
                         ("decision", f"No decision routed for {uref}"),
                         ("scoringApproval", f"No rating for {uref}"), ("structure", f"No structure for {uref}"),
                         ("round", "No decision routed"), ("capital", "No capital projection")):
        s = probe.get(name) or {}
        check(f"U: {name} is NONE (the read answered, nothing recorded) with facts null — never a 0 / false",
              s.get("state") == "NONE" and s.get("facts") is None and needle in (s.get("reason") or ""), s)
    s = probe.get("tracker") or {}
    check("U: tracker is NONE (workflow-service's own 404: no instance for the ref) with facts null",
          s.get("state") == "NONE" and s.get("facts") is None
          and f"No workflow instance for {uref}" in (s.get("reason") or ""), s)
    check("U: notStatedSections names exactly the origination sections (deal, proposal, spread, documents, "
          "analysis, cpGates, counterparty, lifecycle) — every other read answered for the unknown ref (the "
          "tracker's workflow 404 is NONE, not a gap)",
          probe.get("notStatedSections") == [n for n in SECTIONS if n in ORIGINATION_SECTIONS],
          probe.get("notStatedSections"))
    for name in ("pricingExceptions", "ratingReviews", "proposals", "commentary", "schedules", "collections",
                 "perfection"):
        s = probe.get(name) or {}
        check(f"U: {name} answered (OK) with total 0 — an empty list from its read, quoted as such",
              s.get("state") == "OK" and (s.get("facts") or {}).get("total", (s.get("facts") or {}).get(
                  "versionCount")) == 0, s)
    compare_all(uref, "U")

    print("\n== 2. Fixtures: deal A (sanctioned, CAD complete then released) and deal B (routed, undecided) ==")
    cpA, refA = new_deal("A", 40_000_000)
    rate_confirm_price(refA, "A")
    covBefore = must(*call("POST", f"/decision/api/decisions/{refA}/covenants", COVENANT, actor="analyst.user")[:2],
                     "covenant before sanction (A)")
    st, routedA = call("POST", f"/decision/api/decisions/{refA}/route", actor="credit.ops")
    routedA = must(st, routedA, "route A")
    conditionsA = [f"Maintain DSCR >= 1.25x ({SUF})", f"Charge over plant & machinery ({SUF})"]
    st, decA = decide(refA, routedA, conditions=conditionsA)
    decA = must(st, decA, "decide A")
    check("A: the fixture is DECIDED APPROVE", decA.get("status") == "DECIDED" and decA.get("outcome") == "APPROVE",
          decA)
    time.sleep(0.05)
    st, covAfter = call("POST", f"/decision/api/decisions/{refA}/covenants", {**COVENANT, "threshold": 1.4},
                        actor="analyst.user")
    covAfter = must(st, covAfter, "covenant after sanction (A)")
    st, tree = call("POST", f"/limits/api/limits/build/{refA}", actor="credit.ops")
    check("A: the limit tree builds for the APPROVED deal (fixture)", st == 200, f"{st} {tree}")

    cpB_ref, refB = new_deal("B", 30_000_000)
    rate_confirm_price(refB, "B", price=False)
    st, routedB = call("POST", f"/decision/api/decisions/{refB}/route", actor="credit.ops")
    routedB = must(st, routedB, "route B")
    check("B: the fixture is routed and PENDING_APPROVAL", routedB.get("status") == "PENDING_APPROVAL", routedB)

    # Deal C: a spread whose every line is demo data (sourceDocument SIMULATED) — origination refuses to confirm it.
    _, refC = new_deal("C", 25_000_000, src="SIMULATED", confirm=False)
    st, refusedC = call("POST", f"/origination/api/applications/{refC}/spread/confirm", actor="credit.officer")
    check("C: origination refuses to confirm the SIMULATED spread (409 SIMULATED_SPREAD) — the fact the view states",
          st == 409 and "SIMULATED_SPREAD" in json.dumps(refusedC), f"{st} {refusedC}")

    # Deal D: an INR deal plus a USD facility, routed — decision routing converts at limit-service FX and pins
    # the FX snapshot of record on its routing basis (the routingBasis.fxSnapshot the view must quote).
    _, refD = new_deal("D", 20_000_000, extra_facilities=[("WORKING_CAPITAL", 100_000, "USD")])
    rate_confirm_price(refD, "D", price=False)
    st, routedD = call("POST", f"/decision/api/decisions/{refD}/route", actor="credit.ops")
    routedD = must(st, routedD, "route D (a USD facility on an INR deal)")
    check("D: the cross-currency route pins an FX snapshot of record on its routing basis (fixture non-vacuity)",
          isinstance((routedD.get("routingBasis") or {}).get("fxSnapshot"), dict)
          and (routedD["routingBasis"]["fxSnapshot"].get("snapshotVersion") is not None), routedD.get("routingBasis"))

    print("\n== 3. Deal B (routed, undecided): every section equals its endpoint ==")
    cvB = compare_all(refB, "B") or {}
    check("B: shape", not shape_ok(cvB), shape_ok(cvB))
    check("B: every source of an answered section is a real, readable GET", not sources_readable(cvB),
          sources_readable(cvB))
    latestB = ((cvB.get("decision") or {}).get("facts") or {}).get("latest") or {}
    check("B: decision.latest quotes the routed decision (PENDING_APPROVAL, outcome null, the router, authority, "
          "mode, quorum, routing basis summary)",
          latestB.get("id") == routedB["id"] and latestB.get("status") == "PENDING_APPROVAL"
          and latestB.get("outcome") is None and latestB.get("routedBy") == "credit.ops"
          and latestB.get("requiredAuthority") == routedB.get("requiredAuthority")
          and latestB.get("decisionMode") == routedB.get("decisionMode")
          and latestB.get("quorumRequired") == routedB.get("quorumRequired")
          and isinstance(latestB.get("routingBasis"), dict)
          and latestB["routingBasis"].get("basis") == (routedB.get("routingBasis") or {}).get("basis"), latestB)
    saB = (cvB.get("scoringApproval") or {}).get("facts") or {}
    ratB = (cvB.get("rating") or {}).get("facts") or {}
    check("B: scoringApproval quotes risk's approval routing for the rating (authority = the rating's own)",
          (cvB.get("scoringApproval") or {}).get("state") == "OK" and saB.get("requiredAuthority")
          == ratB.get("requiredAuthority") and saB.get("confirmed") is True, (saB, ratB))
    check("B: a deal with no specialised structure reads structure NONE, quoting origination's own 404",
          (cvB.get("structure") or {}).get("state") == "NONE" and "No structure" in
          ((cvB.get("structure") or {}).get("reason") or ""), cvB.get("structure"))
    valB = (cvB.get("validity") or {}).get("facts") or {}
    check("B: validity quotes the confirmed rating's validity (ratingId = the rating's id)",
          (cvB.get("validity") or {}).get("state") == "OK" and valB.get("ratingId") == ratB.get("id"), (valB, ratB))
    cpartyB = (cvB.get("counterparty") or {}).get("facts") or {}
    check("B: counterparty quotes the borrower the application names (reference, legal name, KYC status)",
          (cvB.get("counterparty") or {}).get("state") == "OK" and cpartyB.get("reference") == cpB_ref["reference"]
          and cpartyB.get("legalName") == cpB_ref["legalName"] and "kycStatus" in cpartyB, cpartyB)
    rdB = cvB.get("round") or {}
    if routedB.get("approvalGateStageKey"):
        check("B: the committee decision's round is read at the gate it names (stageKey, decision id, quorum)",
              rdB.get("state") == "OK" and (rdB.get("facts") or {}).get("stageKey") == routedB["approvalGateStageKey"]
              and (rdB.get("facts") or {}).get("decisionId") == routedB["id"], rdB)
    else:
        check("B: a decision that names no approval gate (single signatory) has no committee round: round NONE, "
              "saying so", rdB.get("state") == "NONE" and "names no approval gate" in (rdB.get("reason") or ""),
              (rdB, routedB.get("committeeMode")))
    cpB = (cvB.get("cpGates") or {}).get("facts") or {}
    check("B: cpGates reads the CP gate of every main-line facility of the envelope (the gate's own canDrawdown)",
          (cvB.get("cpGates") or {}).get("state") == "OK"
          and len(cpB.get("gates") or []) == ((cvB.get("proposal") or {}).get("facts") or {}).get(
              "mainLineFacilityCount"), cpB)
    check("B: no approving decision of record (null — never a fabricated sanction)",
          ((cvB.get("decision") or {}).get("facts") or {}).get("approvingOfRecord", "absent") is None,
          (cvB.get("decision") or {}).get("facts"))
    check("B: pricing is NONE (never priced) and the CAD section holds no case",
          (cvB.get("pricing") or {}).get("state") == "NONE"
          and ((cvB.get("cad") or {}).get("facts") or {}).get("total") == 0, (cvB.get("pricing"), cvB.get("cad")))
    openB = ((cvB.get("workItems") or {}).get("facts") or {}).get("openItems") or []
    appr = [t for t in openB if t.get("taskType") == "CREDIT_DECISION_APPROVAL"]
    check("B: the open approval row is listed with ownerRole = the decision's requiredAuthority "
          "(from payload.requiredAuthority) and its queue",
          len(appr) >= 1 and all(t.get("ownerRole") == routedB.get("requiredAuthority")
                                 and t.get("ownerRoleKey") == "payload.requiredAuthority"
                                 and t.get("queueKey") == "approval.queue" for t in appr), openB)
    deal_b = cvB.get("deal") or {}
    dfB = deal_b.get("facts") or {}
    st, lkB = call("GET", f"/origination/api/applications/{q(refB)}/locks")
    lkB = lkB if isinstance(lkB, dict) else {}
    check("B: origination answers its own lock verdict for the routed deal (GET .../locks, 200; the old code: 404)",
          st == 200 and lkB.get("applicationRef") == refB, f"{st} {lkB}")
    check("B (routed, PENDING_APPROVAL): origination's verdict is LOCKED — structureLocked and financialsLocked "
          "true, basis DECISION, the locking decision is the routed one",
          lkB.get("structureLocked") is True and lkB.get("financialsLocked") is True and lkB.get("basis") == "DECISION"
          and lkB.get("lockingDecisionId") == routedB["id"] and lkB.get("lockingDecisionStatus") == "PENDING_APPROVAL",
          lkB)
    check("B: ...its reasons are the write guards' own texts (STRUCTURE_LOCKED and FINANCIALS_LOCKED, naming the "
          "decision)",
          any(str(x).startswith("STRUCTURE_LOCKED") and f"#{routedB['id']}" in str(x) for x in lkB.get("reasons") or [])
          and any(str(x).startswith("FINANCIALS_LOCKED") for x in lkB.get("reasons") or []), lkB.get("reasons"))
    check("B: the case view's deal.structureLock / financialsLock / lockReasons / lockBasis EQUAL that read "
          "(was a null gap), and the read is one of the section's sources",
          dfB.get("structureLock") is True and dfB.get("financialsLock") is True
          and canon(dfB.get("lockReasons")) == canon(lkB.get("reasons")) and dfB.get("lockBasis") == "DECISION"
          and f"GET /origination/api/applications/{refB}/locks" in (deal_b.get("sources") or [])
          and not any(n.startswith(("structureLock:", "financialsLock:")) for n in deal_b.get("notStated") or []),
          deal_b)
    # ONE owner of the rule: the structure write the verdict forbids is in fact refused by the write guard.
    st, addB = call("POST", f"/origination/api/applications/{refB}/facilities",
                    {"facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12,
                     "purpose": "lock probe"}, actor="rm.user")
    check("B: ...and the guard agrees with the verdict: a facility add on the routed deal is 409 STRUCTURE_LOCKED",
          st == 409 and "STRUCTURE_LOCKED" in json.dumps(addB), f"{st} {addB}")
    covB = (cvB.get("covenants") or {})
    check("B: with no sanction of record, added/changed-after-sanction are null and the gap is stated",
          (covB.get("facts") or {}).get("addedAfterSanction", "absent") is None
          and any("no approving decision of record" in n for n in covB.get("notStated") or []), covB)

    # ---- completeness (1a): each check FAILS on the code before it — the field / section was absent there ----
    st, readB = call("GET", f"/decision/api/decisions/{q(refB)}")
    readB = readB if st == 200 and isinstance(readB, dict) else {}
    carried = ("conditions", "deviations", "requireCoiAttestation")
    check("B: decision.latest quotes conditions / deviations / requireCoiAttestation VERBATIM from GET "
          "/decision/api/decisions/{ref} (keys present; the COI flag a boolean, deviations a list — the old view "
          "carried none of them, so the COI tab and the brief's conditions read NOT STATED)",
          readB.get("id") == routedB["id"] and all(k in latestB for k in carried)
          and canon({k: latestB.get(k) for k in carried}) == canon({k: readB.get(k) for k in carried})
          and isinstance(latestB.get("requireCoiAttestation"), bool) and isinstance(latestB.get("deviations"), list),
          ({k: latestB.get(k, "absent") for k in carried}, {k: readB.get(k) for k in carried}))
    rbB, rbReadB = latestB.get("routingBasis") or {}, readB.get("routingBasis") or {}
    check("B: routingBasis.obligorAggregate is quoted, equal to the decision read's (the EXISTING exposure the "
          "case header and the Review brief state; the old view's summary dropped it, so EXISTING read 'a legacy row')",
          isinstance(rbB.get("obligorAggregate"), dict)
          and canon(rbB.get("obligorAggregate")) == canon(rbReadB.get("obligorAggregate")), (rbB, rbReadB))
    check("B: ...and note / matrixCurrencySource / dealExposureInDealCurrency equal the read's (the routed "
          "figure's stated basis); a single-currency route pins no fxSnapshot, and the view states none either",
          bool(rbB.get("note")) and all(k in rbB and canon(rbB.get(k)) == canon(rbReadB.get(k))
                                        for k in ("note", "matrixCurrencySource", "dealExposureInDealCurrency"))
          and ("fxSnapshot" in rbB) == ("fxSnapshot" in rbReadB) and "facilities" not in rbB, (rbB, rbReadB))
    capB = cvB.get("capital") or {}
    _, riskB = call("GET", f"/risk/api/risk/{q(refB)}")
    check("B (rated, never projected or priced): capital is NONE, facts null, quoting the risk summary's null "
          "capital — never a 0 RWA (old code: no capital section at all)",
          capB.get("state") == "NONE" and capB.get("facts") is None
          and "No capital projection" in (capB.get("reason") or "") and isinstance(riskB, dict)
          and "capital" in riskB and riskB.get("capital") is None
          and f"GET /risk/api/risk/{refB}" in (capB.get("sources") or []), capB)
    gatesB = cpB.get("gates") or []
    gate_reads = {}
    for g in gatesB:
        st, gr = call("GET", f"/decision/api/cps/gate/{q(refB)}/{q(g.get('facilityRef'))}")
        gate_reads[g.get("facilityRef")] = gr if st == 200 and isinstance(gr, dict) else {}
    check("B: every CP gate LISTS its blockers (code, title, description), equal to GET /decision/api/cps/gate "
          "and as many as blockerCount; at least one code is stated (no CP register is seeded pre-sanction) — the "
          "old view counted them only, so the release hub read 'codes not listed'",
          bool(gatesB) and all(isinstance(g.get("blockers"), list) and len(g["blockers"]) == g.get("blockerCount")
                               and canon(g["blockers"]) == canon([{k: b.get(k) for k in CP_BLOCKER_FIELDS}
                                                                  for b in gate_reads[g.get("facilityRef")]
                                                                 .get("blockers") or []]) for g in gatesB)
          and any(b.get("code") for g in gatesB for b in g.get("blockers") or []), (gatesB, gate_reads))

    print("\n== 3b. Deal C (a SIMULATED spread, unconfirmed): the analysis section states the demo lines ==")
    cvC = compare_all(refC, "C") or {}
    anaC = (cvC.get("analysis") or {}).get("facts") or {}
    # Every EXTRACTED line of C is SIMULATED; derived lines (computed from them) carry no source document, so the
    # count equals the analysis read's own extracted lines marked SIMULATED — re-read here, never assumed.
    _st, _anaRead = call("GET", f"/origination/api/applications/{q(refC)}/analysis")
    _simRead = sum(1 for p in ((_anaRead or {}).get("periods") or []) for ln in ((p.get("lines") or {}).values() if isinstance(p.get("lines"), dict) else (p.get("lines") or []))
                   if isinstance(ln, dict) and str(ln.get("sourceDocument") or "").strip().upper() == "SIMULATED")
    check("C: analysis counts the SIMULATED lines (2 periods; simulatedLineCount = the analysis read's SIMULATED "
          "lines > 0, every extracted line) and quotes spreadConfirmed false",
          anaC.get("periodCount") == 2 and (anaC.get("lineCount") or 0) > 0 and _simRead > 0
          and anaC.get("simulatedLineCount") == _simRead and anaC.get("spreadConfirmed") is False, (anaC, _simRead))
    sprC = (cvC.get("spread") or {}).get("facts") or {}
    check("C: the latest spread version reads unconfirmed (confirmed false, confirmedBy null)",
          sprC.get("confirmed") is False and sprC.get("confirmedBy") is None, sprC)
    st, lkC = call("GET", f"/origination/api/applications/{q(refC)}/locks")
    lkC = lkC if isinstance(lkC, dict) else {}
    dfC = (cvC.get("deal") or {}).get("facts") or {}
    check("C (never routed, still in the structuring phase): origination's verdict is UNLOCKED — both false, basis OPEN, no "
          "reasons, no locking decision",
          st == 200 and lkC.get("structureLocked") is False and lkC.get("financialsLocked") is False
          and lkC.get("basis") == "OPEN" and lkC.get("reasons") == [] and lkC.get("lockingDecisionId") is None,
          f"{st} {lkC}")
    check("C: ...and the case view's deal section reads it unlocked (structureLock false — a stated verdict, "
          "not a null gap)",
          dfC.get("structureLock") is False and dfC.get("financialsLock") is False and dfC.get("lockBasis") == "OPEN",
          dfC)
    st, lkU = call("GET", f"/origination/api/applications/{q(uref)}/locks")
    check("U: the lock read of an unknown ref is origination's own 404 ('No application')",
          st == 404 and "No application" in json.dumps(lkU), f"{st} {lkU}")
    anaB = (cvB.get("analysis") or {}).get("facts") or {}
    check("B: a real spread states simulatedLineCount 0 beside its own lineCount (not a missing value)",
          anaB.get("simulatedLineCount") == 0 and (anaB.get("lineCount") or 0) > 0, anaB)

    print("\n== 3c. Deal D (a USD facility on an INR deal, routed): the FX snapshot of record is quoted ==")
    cvD = compare_all(refD, "D") or {}
    latD = ((cvD.get("decision") or {}).get("facts") or {}).get("latest") or {}
    rbD = latD.get("routingBasis") or {}
    st, readD = call("GET", f"/decision/api/decisions/{q(refD)}")
    rbReadD = (readD or {}).get("routingBasis") or {} if st == 200 and isinstance(readD, dict) else {}
    check("D: decision.latest.routingBasis.fxSnapshot equals the decision read's FX snapshot of record "
          "(snapshotVersion, base, every leg) and pins the version the route pinned — the old view dropped it, so "
          "the routed figure lost its snapshot",
          isinstance(rbD.get("fxSnapshot"), dict) and rbD["fxSnapshot"].get("snapshotVersion") is not None
          and canon(rbD.get("fxSnapshot")) == canon(rbReadD.get("fxSnapshot"))
          and rbD["fxSnapshot"].get("snapshotVersion")
          == ((routedD.get("routingBasis") or {}).get("fxSnapshot") or {}).get("snapshotVersion"),
          (rbD.get("fxSnapshot", "absent"), rbReadD.get("fxSnapshot")))
    check("D: ...and the deal-currency figure beside it (dealExposureInDealCurrency) and the FX source equal the "
          "routing basis (one quote, no re-conversion)",
          "dealExposureInDealCurrency" in rbD
          and canon(rbD.get("dealExposureInDealCurrency")) == canon(rbReadD.get("dealExposureInDealCurrency"))
          and rbD.get("fxSource") == rbReadD.get("fxSource") and rbD.get("fxSource") is not None, (rbD, rbReadD))

    print("\n== 4. Deal A (decided APPROVE): every section equals its endpoint; CAD complete, then released ==")
    st, cad = call("POST", "/decision/api/cad/cases",
                   {"applicationRef": refA, "counterpartyName": cpA["legalName"], "cpType": "NEW"}, actor="cad.officer")
    cad = must(st, cad, "CAD initiate (A)")
    case_id = cad["cadCase"]["id"]
    for it in cad["items"]:
        must(*call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-CV"},
                   actor="cad.officer")[:2], "comply item (A)")
    st, comp = call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.maker")
    comp = must(st, comp, "CAD complete (A)")
    cvA = compare_all(refA, "A/complete") or {}
    cadA = ((cvA.get("cad") or {}).get("facts") or {}).get("latest") or {}
    check("A/complete: cad.latest is the case, COMPLETED, completed true, limitReleased false, every mandatory "
          "item resolved",
          cadA.get("id") == case_id and cadA.get("status") == "COMPLETED" and cadA.get("completed") is True
          and cadA.get("limitReleased") is False and cadA.get("mandatoryResolved") == cadA.get("mandatoryTotal"),
          cadA)
    casesA = ((cvA.get("cad") or {}).get("facts") or {}).get("cases") or []
    check("#404 A/complete: cad.latest and cad.cases[] quote the case's decisionId verbatim — the APPROVE decision it "
          "was opened for, equal to the CAD read's own (old code: not quoted)",
          "decisionId" in cadA and cadA.get("decisionId") == decA.get("id")
          == (comp.get("cadCase") or {}).get("decisionId")
          and any(c.get("id") == case_id and c.get("decisionId") == decA.get("id") for c in casesA),
          {"latest": cadA, "cases": casesA, "complete": (comp.get("cadCase") or {}).get("decisionId")})
    st, rel = call("POST", f"/decision/api/cad/cases/{case_id}/limit-release",
                   {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                    "comment": "case view fixture"}, actor="cad.maker")
    check("A: limit release succeeds (fixture)", st == 200 and (rel or {}).get("cadCase", {}).get("status")
          == "LIMIT_RELEASED", f"{st} {rel}")
    before = figures_of_record(refA)
    audit_before = audit_about(refA)
    cvA = compare_all(refA, "A/released") or {}
    check("A/released: shape", not shape_ok(cvA), shape_ok(cvA))
    check("A/released: every section answered (notStatedSections empty)", cvA.get("notStatedSections") == [],
          cvA.get("notStatedSections"))
    check("A/released: every source of every section is a real, readable GET", not sources_readable(cvA),
          sources_readable(cvA))
    dec = (cvA.get("decision") or {}).get("facts") or {}
    # Compare with a fresh read of the decision of record (the decide response states decidedAt at a finer precision
    # than the stored value the view quotes).
    _st, _decRead = call("GET", f"/decision/api/decisions/{q(refA)}")
    if _st == 200 and isinstance(_decRead, dict) and _decRead.get("id") == decA.get("id"):
        decA = _decRead
    check("A/released: decision.latest and approvingOfRecord are the APPROVE decision (decidedBy, decidedAt, "
          "finalGrade quoted from it)",
          (dec.get("latest") or {}).get("id") == decA["id"] and (dec.get("approvingOfRecord") or {}).get("id")
          == decA["id"] and (dec.get("approvingOfRecord") or {}).get("decidedAt") == decA.get("decidedAt")
          and (dec.get("latest") or {}).get("finalGrade") == decA.get("finalGrade")
          and (dec.get("latest") or {}).get("decidedBy") == decA.get("decidedBy"), dec)
    cadA = ((cvA.get("cad") or {}).get("facts") or {}).get("latest") or {}
    check("A/released: cad.latest LIMIT_RELEASED, completed true, limitReleased true",
          cadA.get("status") == "LIMIT_RELEASED" and cadA.get("completed") is True
          and cadA.get("limitReleased") is True, cadA)
    lim = (cvA.get("limits") or {}).get("facts") or {}
    check("A/released: limits quotes the built tree (totalNodes > 0, byStatus as limit-service states it)",
          isinstance(lim.get("totalNodes"), int) and lim["totalNodes"] > 0 and isinstance(lim.get("byStatus"), dict),
          lim)
    pr = (cvA.get("pricing") or {})
    _, risk_now = call("GET", f"/risk/api/risk/{q(refA)}")
    check("A/released: pricing of record OK and its rate / RAROC / hurdle / belowHurdle byte-identical to risk's",
          pr.get("state") == "OK" and canon({k: pr["facts"].get(k) for k in PRICING_FIELDS})
          == canon({k: (risk_now.get("pricing") or {}).get(k) for k in PRICING_FIELDS}), pr)
    # ---- completeness (1a) on the sanctioned deal: each check FAILS on the code before it ----
    check("A/released: pricing quotes the pricing row's capitalCharge, byte-identical to risk's (the Evidence hub's "
          "'Capital charge (pricing)'; old code: not quoted)",
          "capitalCharge" in (pr.get("facts") or {}) and isinstance(pr["facts"].get("capitalCharge"), (int, float))
          and canon(pr["facts"].get("capitalCharge")) == canon((risk_now.get("pricing") or {}).get("capitalCharge")),
          pr.get("facts"))
    capA = cvA.get("capital") or {}
    capRow = (risk_now or {}).get("capital") or {}
    figs = [k for k in CAPITAL_FIELDS if k != "currency"]
    check("A/released (capital projected): capital is OK and its RWA / capital required / capital ratio / exposure "
          "class / EAD / risk weights / packs are byte-identical to the risk summary's capital row (old code: no "
          "capital section, so 'Project capital' and the Evidence hub read NOT STATED)",
          capA.get("state") == "OK" and isinstance((capA.get("facts") or {}).get("rwa"), (int, float))
          and isinstance(capA["facts"].get("capitalRequired"), (int, float))
          and canon({k: capA["facts"].get(k) for k in figs}) == canon({k: capRow.get(k) for k in figs})
          and capA["facts"].get("id") == capRow.get("id") and capA["facts"].get("exposureClass"), (capA, capRow))
    check("A/released: the capital row states no currency of its own, so capital.currency is null and listed in "
          "notStated — never the deal currency filled in (or, if risk ever states one, quoted as stated)",
          (("currency" in capRow) and (capA.get("facts") or {}).get("currency") == capRow.get("currency"))
          or ("currency" not in capRow and (capA.get("facts") or {}).get("currency", "absent") is None
              and "currency: not returned by the source read" in (capA.get("notStated") or [])), capA)
    st, decReadA = call("GET", f"/decision/api/decisions/{q(refA)}")
    decReadA = decReadA if st == 200 and isinstance(decReadA, dict) else {}
    latA, aorA = dec.get("latest") or {}, dec.get("approvingOfRecord") or {}
    check("A/released: decision.latest.conditions are the conditions of sanction recorded at decide, verbatim and "
          "in order (= the decision read); approvingOfRecord quotes the same list (old code: not carried, so the "
          "Review brief's Conditions read NOT STATED)",
          latA.get("conditions") == conditionsA and decReadA.get("conditions") == conditionsA
          and aorA.get("conditions") == conditionsA, (latA.get("conditions", "absent"), decReadA.get("conditions"),
                                                      aorA.get("conditions", "absent")))
    check("A/released: deviations[] and requireCoiAttestation equal the decision read (a list and a boolean)",
          canon([latA.get("deviations"), latA.get("requireCoiAttestation")])
          == canon([decReadA.get("deviations"), decReadA.get("requireCoiAttestation")])
          and isinstance(latA.get("deviations"), list) and isinstance(latA.get("requireCoiAttestation"), bool),
          (latA.get("deviations", "absent"), latA.get("requireCoiAttestation", "absent")))
    cov = (cvA.get("covenants") or {}).get("facts") or {}
    check("A/released: the covenant added after the sanction is listed as addedAfterSanction and the one added "
          "before it is not (against the sanction of record, decision A)",
          covAfter["id"] in (cov.get("addedAfterSanction") or []) and covBefore["id"] not in
          (cov.get("addedAfterSanction") or []) + (cov.get("changedAfterSanction") or [])
          and (cov.get("total") or 0) >= 2 and cov.get("sanctionDecisionId") == decA["id"], cov)
    rat = (cvA.get("rating") or {}).get("facts") or {}
    check("A/released: the rating's calibration pins are quoted (pdPackCode + version)",
          (rat.get("pins") or {}).get("pdPackCode") is not None
          and (rat.get("pins") or {}).get("pdPackVersion") is not None, rat)
    rRow = (risk_now or {}).get("rating") or {}
    check("A/released: the rating quotes overriddenBy and the score breakdown's gradeSource exactly as the risk "
          "summary states them (the grade rows' 'model of record' / 'scorecard' label; old code: not quoted, so the "
          "case-view path labelled every model result 'scorecard')",
          "overriddenBy" in rat and rat.get("overriddenBy") == rRow.get("overriddenBy")
          and isinstance(rat.get("scoreBreakdown"), dict)
          and rat["scoreBreakdown"].get("gradeSource") == (rRow.get("scoreBreakdown") or {}).get("gradeSource")
          and rat["scoreBreakdown"].get("gradeSource") is not None, (rat.get("scoreBreakdown", "absent"), rRow.get(
              "scoreBreakdown", {}).get("gradeSource") if isinstance(rRow.get("scoreBreakdown"), dict) else None))
    prop = (cvA.get("proposal") or {}).get("facts") or {}
    check("A/released: proposal quotes the envelope's total, its basis and the main-line facility count",
          prop.get("totalProposedBasis") is not None and isinstance(prop.get("mainLineFacilityCount"), int), prop)
    dfA = (cvA.get("deal") or {}).get("facts") or {}
    st, lkA = call("GET", f"/origination/api/applications/{q(refA)}/locks")
    lkA = lkA if isinstance(lkA, dict) else {}
    check("A/released (DECIDED APPROVE): locked on the sanction of record — the view's deal locks equal "
          "origination's verdict (structure + financials locked, the locking decision is the APPROVE)",
          st == 200 and lkA.get("structureLocked") is True and lkA.get("financialsLocked") is True
          and lkA.get("lockingDecisionId") == decA["id"] and lkA.get("lockingDecisionOutcome") == "APPROVE"
          and dfA.get("structureLock") is True and dfA.get("financialsLock") is True
          and canon(dfA.get("lockReasons")) == canon(lkA.get("reasons")) and dfA.get("lockBasis") == lkA.get("basis"),
          f"{st} {lkA} {dfA}")

    print("\n== 5. Read-only: the view writes nothing and moves no figure of record ==")
    for _ in range(3):
        case_view(refA)
        case_view(refB)
    check("reading the view three more times wrote no audit event about the deal (decision, origination, risk)",
          audit_about(refA) == audit_before, f"{audit_before} -> {audit_about(refA)}")
    check("the rating / pricing / decision history of record are byte-identical across the reads",
          figures_of_record(refA) == before, "")
    st, with_actor = case_view(refA, actor="rm.user")
    st2, without = case_view(refA)
    strip = lambda v: canon({k: x for k, x in (v or {}).items() if k != "asOf"})
    check("an X-Actor changes nothing: the view with and without one is the same (asOf aside)",
          st == 200 and st2 == 200 and strip(with_actor) == strip(without), f"{st} {st2}")

    print("\n== 6. CAD cases by application ==")
    st, mine = call("GET", f"/decision/api/cad/cases?applicationRef={q(refA)}")
    st2, book = call("GET", "/decision/api/cad/cases")
    expect = sorted([c for c in (book or []) if c.get("applicationRef") == refA], key=lambda c: c["id"])
    check("?applicationRef= answers exactly the deal's cases, oldest first (= the book filtered client-side)",
          st == 200 and canon(mine) == canon(expect) and len(mine) == 1 and mine[0]["id"] == case_id,
          f"{st} {mine}")
    others = [c for c in (book or []) if c.get("applicationRef") != refA]
    check("…and it is a real filter: the book holds other deals' cases, none of which it returned",
          len(others) >= 1 and not any(c.get("applicationRef") != refA for c in mine), f"{len(others)}")
    st, none = call("GET", f"/decision/api/cad/cases?applicationRef={q(refB)}")
    check("a deal with no CAD case answers an empty list (none opened yet, not a 404)", st == 200 and none == [],
          f"{st} {none}")
    st, released = call("GET", f"/decision/api/cad/cases?applicationRef={q(refA)}&status=LIMIT_RELEASED")
    st2, checklist = call("GET", f"/decision/api/cad/cases?applicationRef={q(refA)}&status=checklist")
    check("applicationRef combines with status", st == 200 and [c["id"] for c in released] == [case_id]
          and st2 == 200 and checklist == [], f"{released} {checklist}")
    st, again = call("GET", "/decision/api/cad/cases")
    check("the book-wide read without applicationRef is unchanged", st == 200 and len(again) == len(book),
          f"{len(again or [])} vs {len(book or [])}")

    print("\n== 6b. Deal A drawn: the latest drawdown names its authoriser; the CP gate opens with no blocker ==")
    # After section 5 (its audit / figure comparison must not see these writes). The CP register is seeded and its
    # mandatory conditions cleared, so the gate opens; a drawdown is requested and authorised by a second person.
    st, envA = call("GET", f"/origination/api/applications/{q(refA)}/envelope")
    facA = [f.get("reference") for f in ((envA or {}).get("facilities") or [])] if st == 200 else []
    call("POST", f"/decision/api/cps/{refA}/seed", actor="credit.ops")
    st, regA = call("GET", f"/decision/api/cps/{q(refA)}")
    for c in (regA if st == 200 and isinstance(regA, list) else []):
        if c.get("mandatory") and c.get("status") == "OPEN":
            call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + str(c.get("code"))},
                 actor="cad.maker")
    st, ddA = call("POST", f"/decision/api/disbursement/{refA}/request",
                   {"facilityRef": facA[0] if facA else None, "amount": 1_000_000, "currency": "INR",
                    "purpose": "case view tranche"}, actor="credit.ops")
    check("A: a drawdown is requested on the released deal (fixture)", st == 200 and isinstance(ddA, dict)
          and ddA.get("id") is not None, f"{st} {ddA}")
    if st == 200 and isinstance(ddA, dict) and ddA.get("id") is not None:
        st, authA = call("POST", f"/decision/api/disbursement/{ddA['id']}/authorize", {}, actor="credit.officer")
        check("A: ...and authorised by a second person (fixture)", st == 200 and (authA or {}).get("status")
              == "AUTHORIZED" and (authA or {}).get("authorizedBy") == "credit.officer", f"{st} {authA}")
        cvA2 = compare_all(refA, "A/drawn") or {}
        ddv = ((cvA2.get("disbursement") or {}).get("facts") or {}).get("latest") or {}
        _, ddRows = call("GET", f"/decision/api/disbursement/{q(refA)}")
        newest = (ddRows or [{}])[0] if isinstance(ddRows, list) else {}
        check("A/drawn: disbursement.latest names the authoriser, authorisedAt and the PF milestone exactly as GET "
              "/decision/api/disbursement/{ref} does (old code: not quoted, so the release step could not name the "
              "person it excludes)",
              ddv.get("id") == ddA["id"] and ddv.get("status") == "AUTHORIZED" and ddv.get("authorizedBy") == "credit.officer"
              and all(k in ddv and canon(ddv.get(k)) == canon(newest.get(k))
                      for k in ("authorizedBy", "authorizedAt", "milestoneSequence")), (ddv, newest))
        gA = [g for g in (((cvA2.get("cpGates") or {}).get("facts") or {}).get("gates") or [])
              if g.get("facilityRef") == (facA[0] if facA else None)]
        check("A/drawn: the drawn facility's CP gate reads open with an empty blocker LIST (a stated empty list, "
              "blockerCount 0 — not an absent one)",
              len(gA) == 1 and gA[0].get("canDrawdown") is True and gA[0].get("blockers") == []
              and gA[0].get("blockerCount") == 0, gA)

    print("\n== 7. A sweep of live book deals: every section equals its endpoint ==")
    refs = []
    _, pending = call("GET", "/decision/api/decisions/pending")
    refs += [d.get("applicationReference") for d in (pending or [])[:2]]
    _, rel_cases = call("GET", "/decision/api/cad/cases?status=LIMIT_RELEASED")
    refs += [c.get("applicationRef") for c in (rel_cases or [])[-2:]]
    _, mer_items = call("GET", "/decision/api/mer/inbox")
    refs += [m.get("applicationReference") for m in (mer_items or [])[:2]]
    refs = [r for i, r in enumerate(refs) if r and r not in refs[:i] and r not in (refA, refB)][:6]
    print(f"  (book deals swept: {refs})")
    for r in refs:
        compare_all(r, f"book {r}")

    print("\n== 8. An upstream DOWN: a private decision-service whose limit- and workflow-service are gone ==")
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if not os.path.exists(jar):
        print(f"  SKIP  need {jar}; the upstream-down section is skipped (build the stack to enable)")
    else:
        iso_port, dead_port = free_port(), free_port()
        while dead_port == iso_port:
            dead_port = free_port()
        iso_dir = tempfile.mkdtemp(prefix="case-view-iso-")
        env = dict(os.environ, SERVER_PORT=str(iso_port), HELIX_DATA_DIR=iso_dir,
                   LIMIT_SERVICE_URL=f"http://127.0.0.1:{dead_port}",
                   WORKFLOW_SERVICE_URL=f"http://127.0.0.1:{dead_port}")
        proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base, up = f"http://127.0.0.1:{iso_port}", False
            for _ in range(150):
                try:
                    with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                        if r.status == 200:
                            up = True
                            break
                except Exception:
                    time.sleep(1)
            check("E: the private decision-service came up (empty data dir; limit- and workflow-service a "
                  "released port)", up)
            if up:
                st, cvE = call("GET", f"/api/case/{q(refA)}", base=base)
                check("E: the view is still 200 — one missing upstream is never a 5xx", st == 200, f"{st} {cvE}")
                cvE = cvE if isinstance(cvE, dict) else {}
                check("E: shape", not shape_ok(cvE), shape_ok(cvE))
                check("E: exactly limits, workItems and tracker are NOT_STATED (workflow-service is dead, so "
                      "the tracker is a gap, never NONE)",
                      cvE.get("notStatedSections") == ["limits", "workItems", "tracker"],
                      cvE.get("notStatedSections"))
                for name, svc in (("limits", "limit-service"), ("workItems", "workflow-service"),
                                  ("tracker", "workflow-service")):
                    s = cvE.get(name) or {}
                    check(f"E: {name} is NOT_STATED with facts null and a reason naming {svc} as not reachable "
                          f"(never 0 nodes / 0 items)",
                          s.get("state") == "NOT_STATED" and s.get("facts") is None
                          and svc in (s.get("reason") or "") and "not reachable" in (s.get("reason") or ""), s)
                for name in ("deal", "proposal", "spread", "rating", "pricing", "capital", "lifecycle"):
                    ok, detail = section_matches(name, cvE.get(name) or {}, refA)
                    check(f"E: {name} still reads and equals the live endpoint's answer", ok, detail)
                d = cvE.get("decision") or {}
                check("E: decision reads this service's OWN (empty) record honestly: NONE, facts null",
                      d.get("state") == "NONE" and d.get("facts") is None, d)
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except Exception:
                proc.kill()
            shutil.rmtree(iso_dir, ignore_errors=True)

    print("\n== 8b. The lock read FAILS CLOSED: a private origination-service whose decision-service is gone ==")
    # origination's lock verdict is the write guards' own rule, so it must fail the way they do: with the status
    # in the structuring set and decision-service's history unreadable, the verdict cannot be stated (502, never
    # 'unlocked'); once the STATUS alone locks, the verdict stands without the history (decisionRecordRead false).
    # A PRIVATE origination-service on an OS-assigned port over an EMPTY data dir; decision-, workflow-, limit-
    # and FinExtract-service a released port, so the private deal never reaches a shared book. config and
    # counterparty stay real (the directory gates the create; the sector lookup is a read).
    jar_o = os.path.join(ROOT, "origination-service", "target", "origination-service.jar")
    if not os.path.exists(jar_o):
        print(f"  SKIP  need {jar_o}; the fail-closed lock section is skipped (build the stack to enable)")
    else:
        o_port, o_dead = free_port(), free_port()
        while o_dead == o_port:
            o_dead = free_port()
        o_dir = tempfile.mkdtemp(prefix="case-view-locks-iso-")
        dead = f"http://127.0.0.1:{o_dead}"
        # HELIX_ORIGINATION_STATUS_PATCH_MODE=ADMIN: the PATCH PENDING_APPROVAL below is a no-decision fixture
        # (decision-service is gone, so there is no real flow); a private boot does not inherit run-all.sh's
        # exports, and the ADMIN fence permits it here because HELIX_SECURITY_MODE is none (LIFECYCLE-PLAN §7.3).
        env = dict(os.environ, SERVER_PORT=str(o_port), HELIX_DATA_DIR=o_dir, DECISION_SERVICE_URL=dead,
                   WORKFLOW_SERVICE_URL=dead, LIMIT_SERVICE_URL=dead, FINEXTRACT_SERVICE_URL=dead,
                   HELIX_ORIGINATION_STATUS_PATCH_MODE="ADMIN")
        proc = subprocess.Popen(["java", "-jar", jar_o], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            base, up = f"http://127.0.0.1:{o_port}", False
            for _ in range(150):
                try:
                    with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                        if r.status == 200:
                            up = True
                            break
                except Exception:
                    time.sleep(1)
            check("L: the private origination-service came up (empty data dir; decision-service a released port)",
                  up)
            if up:
                st, papp = call("POST", "/api/applications", {
                    "counterpartyId": cpA["id"], "counterpartyRef": cpA["reference"],
                    "counterpartyName": cpA["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
                    "facilityType": "TERM_LOAN", "requestedAmount": 10_000_000, "currency": "INR",
                    "tenorMonths": 24, "purpose": "Case view lock probe", "collateralType": "PROPERTY",
                    "collateralValue": 15_000_000, "secured": True}, actor="rm.user", base=base)
                check("L: the private origination accepts an application (fixture, INTAKE)",
                      st == 200 and isinstance(papp, dict) and papp.get("status") == "INTAKE", f"{st} {papp}")
                pref = (papp or {}).get("reference") if isinstance(papp, dict) else None
                if st == 200 and pref:
                    st, lk = call("GET", f"/api/applications/{q(pref)}/locks", base=base)
                    check("L: status in the structuring set + decision-service unreachable: the lock read is the "
                          "guards' own 502 naming decision-service — never an 'unlocked' verdict (old code: 404)",
                          st == 502 and "decision-service" in json.dumps(lk)
                          and "structureLocked" not in json.dumps(lk), f"{st} {lk}")
                    st, add = call("POST", f"/api/applications/{pref}/facilities",
                                   {"facilityType": "WORKING_CAPITAL", "amount": 1_000_000, "currency": "INR",
                                    "tenorMonths": 12, "purpose": "lock probe"}, actor="rm.user", base=base)
                    check("L: ...and the write guard agrees: the facility add is the same fail-closed 502",
                          st == 502 and "decision-service" in json.dumps(add), f"{st} {add}")
                    st, pat = call("PATCH", f"/api/applications/{pref}/status", {"status": "PENDING_APPROVAL"},
                                   actor="rm.user", base=base)
                    check("L: the private deal's status moves past PRICING (fixture)", st == 200, f"{st} {pat}")
                    st, lk2 = call("GET", f"/api/applications/{q(pref)}/locks", base=base)
                    lk2 = lk2 if isinstance(lk2, dict) else {}
                    reasons2 = [str(x) for x in lk2.get("reasons") or []]
                    check("L: once the STATUS alone locks, the verdict stands without the decision record: 200, "
                          "both locked, basis STATUS, decisionRecordRead false, the reasons the guards' status "
                          "texts (FINANCIALS_LOCKED + the structure freeze), no locking decision",
                          st == 200 and lk2.get("structureLocked") is True and lk2.get("financialsLocked") is True
                          and lk2.get("basis") == "STATUS" and lk2.get("decisionRecordRead") is False
                          and lk2.get("lockingDecisionId") is None and len(reasons2) == 2
                          and any(r.startswith("FINANCIALS_LOCKED") for r in reasons2)
                          and any("structure is frozen" in r for r in reasons2), f"{st} {lk2}")
        finally:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except Exception:
                proc.kill()
            shutil.rmtree(o_dir, ignore_errors=True)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
