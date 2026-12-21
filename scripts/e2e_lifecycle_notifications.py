#!/usr/bin/env python3
"""
Theme J — lifecycle events and SLAs notify the right people, once, and never move a figure or a status.

A lifecycle act (route, decide, withdraw, disburse, close, write off) records a NOTICE row in its own transaction
(`lifecycle_notices`, every service's own table); the notice is enqueued into the notification outbox AFTER the act
commits, routed by NOTIFICATION_ROUTE and worded by EMAIL_TEMPLATE, plus one customer-facing message per applicant
channel the governed APPLICANT_CHANNEL_PREFERENCE names. A failed enqueue is recorded on the row and retried by the
sweep, never swallowed, and never rolls the act back.

Sections
  0.  preflight — the seeded templates / routes / SLA_NOTICE_POLICY exist; the notice read and the sweeps answer
  1.  ROUTED + APPROVED — right template, right roles, the RM of record named; applicant on EMAIL and SMS per the
      governed preference; decisionMode carried; each notice exactly once (a re-sweep adds nothing)
  2.  DECLINED — the applicant notice carries the customer reason placeholder; a counterparty with NO preference
      records the applicant leg NOT_STATED (never invented)
  3.  CONDITIONALLY_APPROVED (conditions in the notice) and RETURNED (REFER)
  4.  WITHDRAWN (origination) and CLOSED (counterparty relationship closure)
  5.  DISBURSED and WRITTEN_OFF (decision-service post-sanction acts)
  6.  A failed enqueue: the act stands, the row is PENDING with the error, LIFECYCLE_NOTICE_FAILED is stamped,
      the sweep delivers it once (LIFECYCLE_NOTICE_DELIVERED_LATE)
  7.  SLA: ON_TRACK -> ABOUT_TO_BREACH (assignee) -> BREACHED (assignee + pool supervisor + USER_HIERARCHY manager)
      -> escalating reminder (one level further up); each state notified once
  8.  Scheduled sweeps under the cluster lock: registered in decision / risk / origination; two concurrent run-nows
      -> one RAN, one SKIPPED_LOCK_HELD; a MER renewal becomes ONE WorkItem for its owner, closed on waiver
  9.  INVARIANT: no notification path moved an application status, a decision, a rating or a price
"""
import datetime
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
TOKEN = datetime.datetime.now().strftime("%H%M%S")


def call(method, path, body=None, actor="rm.user", timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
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
        sys.exit(1)
    return b


def q(s):
    return urllib.parse.quote(str(s), safe="")


def notices(svc, subject_ref):
    st, rows = call("GET", f"/{svc}/api/notifications/lifecycle-notices?subjectRef={q(subject_ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def wait_notice(svc, subject_ref, event, status="ENQUEUED", timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = [r for r in notices(svc, subject_ref) if r.get("eventType") == event]
        if rows and all(r.get("status") == status for r in rows):
            return rows
        time.sleep(0.5)
    return [r for r in notices(svc, subject_ref) if r.get("eventType") == event]


def outbox(svc, subject_ref, event=None):
    path = f"/{svc}/api/notifications?subjectRef={q(subject_ref)}"
    if event:
        path += f"&eventType={q(event)}"
    st, rows = call("GET", path)
    return rows if st == 200 and isinstance(rows, list) else []


def audit(svc, typ, sid):
    st, rows = call("GET", f"/{svc}/api/audit/subject?type={q(typ)}&id={q(sid)}")
    return rows if st == 200 and isinstance(rows, list) else []


def master_author(type_, key, payload):
    st, rec = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                   actor="ln.maker.cfg")
    rec = must(st, rec, f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="ln.checker.cfg"),
                f"approve {type_}/{key}")


# ---------------------------------------------------------------- deal fixtures (real acts, nothing typed)
def line(v):
    return {"value": v, "sourceDocument": "LN_financials_FY24.pdf", "sourcePage": "P3", "confidence": 0.95}


def period(label, k=1.0):
    vals = {"REVENUE": 5e9, "COGS": 3.2e9, "OPERATING_EXPENSES": 0.9e9, "DEPRECIATION": 0.2e9,
            "INTEREST_EXPENSE": 0.15e9, "TAX": 0.12e9, "TOTAL_ASSETS": 6e9, "CURRENT_ASSETS": 2.5e9, "CASH": 0.6e9,
            "CURRENT_LIABILITIES": 1.5e9, "SHORT_TERM_DEBT": 0.5e9, "LONG_TERM_DEBT": 1.2e9,
            "CURRENT_PORTION_LTD": 0.2e9, "NET_WORTH": 2.8e9, "CFO": 0.7e9}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {n: line(v * k) for n, v in vals.items()}}


SPREAD = {"periods": [period("FY2024"), period("FY2023", 0.9)]}


def counterparty(tag):
    st, c = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"LifecycleNotice {tag} {TOKEN} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"LN{tag}{TOKEN}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    return must(st, c, f"counterparty {tag}")


def application(c, tag, amount=40_000_000):
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": c["id"], "counterpartyRef": c["reference"], "counterpartyName": c["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 36, "purpose": f"LN {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    return must(st, a, f"application {tag}")


def rated_deal(tag, c=None):
    c = c or counterparty(tag)
    a = application(c, tag)
    r = a["reference"]
    must(*call("POST", f"/origination/api/applications/{r}/spread", SPREAD, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{r}/spread/confirm", actor="credit.officer"), f"confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{r}/rate", actor="analyst.user"), f"rate {tag}")
    must(*call("POST", f"/risk/api/risk/{r}/rating/confirm", actor="credit.officer"), f"rating confirm {tag}")
    return c, r


_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def committee_members(authority, router, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    out = []
    for a in ["cro", "credit.committee", "credit.officer.bot", "demo.user"]:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(x, -1) >= need for x in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide(r, body):
    st, d = call("GET", f"/decision/api/decisions/{r}")
    body = dict(body)
    if isinstance(d, dict) and d.get("requiredAuthority"):
        body["role"] = d["requiredAuthority"]
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{r}/decide", body, actor="credit.officer")
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{r}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out


def of_record(r):
    """The figures and statuses a notification path must never move."""
    _, app = call("GET", f"/origination/api/applications/{r}")
    _, dec = call("GET", f"/decision/api/decisions/{r}")
    _, risk = call("GET", f"/risk/api/risk/{r}")
    app = app if isinstance(app, dict) else {}
    dec = dec if isinstance(dec, dict) else {}
    risk = risk if isinstance(risk, dict) else {}
    return {"status": app.get("status"), "statusBasis": app.get("statusBasis"),
            "decision": (dec.get("id"), dec.get("status"), dec.get("outcome"), dec.get("decidedBy"),
                         dec.get("routedExposure"), dec.get("requiredAuthority")),
            "rating": (risk.get("finalGrade"), risk.get("pd"), risk.get("id"))}


def internal(rows):
    return [n for n in rows if "APPLICANT" not in (n.get("recipientRoles") or [])]


def applicant(rows):
    return [n for n in rows if "APPLICANT" in (n.get("recipientRoles") or [])]


# ============================================================================== 0. preflight
print("== 0. Preflight: seeded templates / routes / policy, notice reads and sweeps answer ==")
EVENTS = ["LIFECYCLE_ROUTED", "LIFECYCLE_RETURNED", "LIFECYCLE_APPROVED", "LIFECYCLE_CONDITIONALLY_APPROVED",
          "LIFECYCLE_DECLINED", "LIFECYCLE_WITHDRAWN", "LIFECYCLE_DISBURSED", "LIFECYCLE_CLOSED",
          "LIFECYCLE_WRITTEN_OFF", "LIFECYCLE_SETTLED"]
st, tpls = call("GET", "/config/api/masters/EMAIL_TEMPLATE")
tkeys = {t.get("recordKey") for t in (tpls or [])} if st == 200 else set()
st, routes = call("GET", "/config/api/masters/NOTIFICATION_ROUTE")
rkeys = {t.get("recordKey") for t in (routes or [])} if st == 200 else set()
check("an EMAIL_TEMPLATE and a NOTIFICATION_ROUTE are seeded for every lifecycle event",
      all(e in tkeys and e in rkeys for e in EVENTS), str([e for e in EVENTS if e not in tkeys or e not in rkeys]))
check("the decline notice to the applicant is seeded with the customer-facing reason placeholder",
      any(t.get("recordKey") == "LIFECYCLE_DECLINED_APPLICANT"
          and "{{customerReasonText}}" in str((t.get("payload") or {}).get("body")) for t in (tpls or [])))
check("SLA templates are seeded (about-to-breach, breach, reminder)",
      {"SLA_ABOUT_TO_BREACH", "SLA_BREACHED", "SLA_BREACH_REMINDER"} <= tkeys)
st, pol = call("GET", "/config/api/masters/SLA_NOTICE_POLICY/DEFAULT")
share = ((pol or {}).get("payload") or {}).get("aboutToBreachShare") if st == 200 else None
check("SLA_NOTICE_POLICY/DEFAULT is governed config with aboutToBreachShare 0.8", share == 0.8, f"{st} {pol}")
st, bad = call("POST", "/config/api/masters/SLA_NOTICE_POLICY",
               {"recordKey": f"LN-BAD-{TOKEN}", "payload": {"aboutToBreachShare": 1.4}}, actor="ln.maker.cfg")
check("a share outside (0, 1) is refused at submit (400), nothing versioned", st == 400, f"{st} {bad}")
st, bad = call("POST", "/config/api/masters/APPLICANT_CHANNEL_PREFERENCE",
               {"recordKey": f"LN-BAD-{TOKEN}", "payload": {"channels": ["FAX"]}}, actor="ln.maker.cfg")
check("an applicant preference naming an ungoverned channel is refused (400)", st == 400, f"{st} {bad}")
for svc in ("decision", "origination", "counterparty", "workflow"):
    st, _ = call("GET", f"/{svc}/api/notifications/lifecycle-notices?subjectRef=none-{TOKEN}")
    check(f"{svc}: the lifecycle-notice read answers", st == 200, str(st))
st, b = call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor=None)
check("a notice sweep with no X-Actor is refused (400)", st == 400, f"{st} {b}")

# ============================================================================== 1. routed + approved
print("\n== 1. ROUTED + APPROVED: right template, right people, applicant on both channels, once ==")
cpA = counterparty("A")
master_author("APPLICANT_CHANNEL_PREFERENCE", cpA["reference"],
              {"channels": ["EMAIL", "SMS"], "email": f"treasury.{TOKEN}@applicant.invalid",
               "phone": "+97317000000", "active": True})
time.sleep(11)   # the notice reader's master cache (10 s) sees the new preference
_, refA = rated_deal("A", cpA)
decA = must(*call("POST", f"/decision/api/decisions/{refA}/route", actor="credit.ops"), "route A")
rowsR = wait_notice("decision", refA, "LIFECYCLE_ROUTED")
check("1a the route recorded ONE LIFECYCLE_ROUTED notice, ENQUEUED", len(rowsR) == 1
      and rowsR[0].get("status") == "ENQUEUED", str(rowsR))
nR = internal(outbox("decision", refA, "LIFECYCLE_ROUTED"))
check("1b one internal routed notification, worded by the EMAIL_TEMPLATE (not the engine fallback)",
      len(nR) == 1 and nR[0].get("templateKey") == "LIFECYCLE_ROUTED"
      and refA in str(nR[0].get("renderedSubject")) and "routed to" in str(nR[0].get("renderedBody")), str(nR))
if nR:
    roles = nR[0].get("recipientRoles") or []
    people = nR[0].get("recipients") or []
    check("1c addressed to the route's roles AND the routed authority",
          {"CREDIT_OFFICER", "RM"} <= set(roles) and decA.get("requiredAuthority") in roles, str(roles))
    check("1d names the router and the counterparty's RM of record", "credit.ops" in people
          and "rm.user" in people, str(people))
    check("1e carries the decision mode", (nR[0].get("vars") or {}).get("decisionMode") not in (None, ""),
          str(nR[0].get("vars")))
check("1f a routed notice does not address the applicant (route says no)",
      not applicant(outbox("decision", refA, "LIFECYCLE_ROUTED"))
      and rowsR and rowsR[0].get("applicantOutcome") == "NOT_ROUTED", str(rowsR))

before_A = of_record(refA)
st, dA = decide(refA, {"outcome": "APPROVE", "rationale": "Within appetite."})
must(st, dA, "approve A")
rowsAp = wait_notice("decision", refA, "LIFECYCLE_APPROVED")
check("1g the decision recorded ONE LIFECYCLE_APPROVED notice, ENQUEUED", len(rowsAp) == 1
      and rowsAp[0].get("status") == "ENQUEUED", str(rowsAp))
nAp = outbox("decision", refA, "LIFECYCLE_APPROVED")
check("1h one internal approved notification to RM + CAD ops", len(internal(nAp)) == 1
      and {"RM", "CAD_OPS"} <= set(internal(nAp)[0].get("recipientRoles") or []), str(internal(nAp)))
chans = sorted(n.get("channel") for n in applicant(nAp))
check("1i the applicant is told on EMAIL and SMS, as the governed preference says", chans == ["EMAIL", "SMS"],
      str(chans))
sms = [n for n in applicant(nAp) if n.get("channel") == "SMS"]
check("1j the SMS leg goes to the preference's phone, the e-mail leg to its address",
      sms and sms[0].get("recipients") == ["+97317000000"]
      and any(n.get("recipients") == [f"treasury.{TOKEN}@applicant.invalid"] for n in applicant(nAp)
              if n.get("channel") == "EMAIL"), str([(n.get("channel"), n.get("recipients")) for n in applicant(nAp)]))
check("1k the applicant wording is the customer-facing template", all(
    n.get("templateKey") == "LIFECYCLE_APPROVED_APPLICANT" for n in applicant(nAp)), str(applicant(nAp)))
check("1l the notice states the decision mode (generic: whatever the decision of record says)",
      (rowsAp[0].get("vars") or {}).get("decisionMode") == (dA.get("decisionMode") or "LEGACY_SINGLE_SIGNATORY")
      if rowsAp else False, str(rowsAp[:1]))
# Once: a re-sweep, and a second sweep, change nothing.
call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
check("1m ONCE: after two sweeps there is still exactly one notice row per event and one notification per leg",
      len([r for r in notices("decision", refA) if r.get("eventType") == "LIFECYCLE_APPROVED"]) == 1
      and len(outbox("decision", refA, "LIFECYCLE_APPROVED")) == 3
      and len(outbox("decision", refA, "LIFECYCLE_ROUTED")) == 1)
after_A = of_record(refA)
check("1n the decision of record and the application status are what the ACT made them (APPROVED)",
      after_A["decision"][2] == "APPROVE" and after_A["decision"][1] == "DECIDED", str(after_A))

# ============================================================================== 2. declined
print("\n== 2. DECLINED: customer reason placeholder; no preference = NOT_STATED, never invented ==")
cpD = counterparty("D")
master_author("APPLICANT_CHANNEL_PREFERENCE", cpD["reference"],
              {"channels": ["EMAIL"], "email": f"cfo.{TOKEN}@applicant.invalid", "active": True})
time.sleep(11)
_, refD = rated_deal("D", cpD)
must(*call("POST", f"/decision/api/decisions/{refD}/route", actor="credit.ops"), "route D")
st, dD = decide(refD, {"outcome": "DECLINE", "rationale": "Leverage outside appetite."})
must(st, dD, "decline D")
rowsDe = wait_notice("decision", refD, "LIFECYCLE_DECLINED")
check("2a ONE LIFECYCLE_DECLINED notice, ENQUEUED", len(rowsDe) == 1 and rowsDe[0].get("status") == "ENQUEUED",
      str(rowsDe))
nDe = outbox("decision", refD, "LIFECYCLE_DECLINED")
check("2b one internal decline notice to RM + credit officer", len(internal(nDe)) == 1
      and {"RM", "CREDIT_OFFICER"} <= set(internal(nDe)[0].get("recipientRoles") or []), str(internal(nDe)))
ap = applicant(nDe)
check("2c the applicant decline notice is on EMAIL only and says the reason text is not stated (no code given)",
      len(ap) == 1 and ap[0].get("channel") == "EMAIL" and "[reason text not stated]" in str(ap[0].get("renderedBody")),
      str([(n.get("channel"), n.get("renderedBody")) for n in ap]))
check("2d the decline notice states reason codes generically (none here: 'none stated'), and the decision mode",
      rowsDe and (rowsDe[0].get("vars") or {}).get("reasonCodes") in ([], None)
      and (rowsDe[0].get("vars") or {}).get("decisionMode"), str(rowsDe[:1]))

_, refN = rated_deal("N")   # no APPLICANT_CHANNEL_PREFERENCE for this counterparty
must(*call("POST", f"/decision/api/decisions/{refN}/route", actor="credit.ops"), "route N")
must(*decide(refN, {"outcome": "DECLINE", "rationale": "Outside appetite."}), "decline N")
rowsN = wait_notice("decision", refN, "LIFECYCLE_DECLINED")
check("2e no governed preference: the internal notice goes, the applicant leg is recorded NOT_STATED",
      rowsN and rowsN[0].get("status") == "ENQUEUED" and str(rowsN[0].get("applicantOutcome")).startswith("NOT_STATED")
      and not applicant(outbox("decision", refN, "LIFECYCLE_DECLINED"))
      and len(internal(outbox("decision", refN, "LIFECYCLE_DECLINED"))) == 1, str(rowsN))

# ============================================================================== 3. conditional + returned
print("\n== 3. CONDITIONALLY_APPROVED (conditions carried) and RETURNED (REFER) ==")
_, refC = rated_deal("C")
must(*call("POST", f"/decision/api/decisions/{refC}/route", actor="credit.ops"), "route C")
must(*decide(refC, {"outcome": "CONDITIONAL_APPROVE", "rationale": "Approve with covenants.",
                    "conditions": ["Maintain DSCR >= 1.25x"]}), "conditional C")
rowsC = wait_notice("decision", refC, "LIFECYCLE_CONDITIONALLY_APPROVED")
nC = internal(outbox("decision", refC, "LIFECYCLE_CONDITIONALLY_APPROVED"))
check("3a ONE conditional-approval notice, the condition in its wording", len(rowsC) == 1 and len(nC) == 1
      and "DSCR" in str(nC[0].get("renderedBody")), str(nC))
_, refF = rated_deal("F")
must(*call("POST", f"/decision/api/decisions/{refF}/route", actor="credit.ops"), "route F")
must(*decide(refF, {"outcome": "REFER", "rationale": "Restructure and resubmit."}), "refer F")
rowsF = wait_notice("decision", refF, "LIFECYCLE_RETURNED")
nF = internal(outbox("decision", refF, "LIFECYCLE_RETURNED"))
check("3b a REFER is a RETURNED notice to the RM, once", len(rowsF) == 1 and len(nF) == 1
      and "RM" in (nF[0].get("recipientRoles") or []), str(nF))

# ============================================================================== 4. withdrawn + closed
print("\n== 4. WITHDRAWN (origination) and CLOSED (counterparty relationship) ==")
cpW = counterparty("W")
appW = application(cpW, "W")
refW = appW["reference"]
st, wd = call("PATCH", f"/origination/api/applications/{refW}/status", {"status": "WITHDRAWN"}, actor="rm.user")
must(st, wd, "withdraw W")
rowsW = wait_notice("origination", refW, "LIFECYCLE_WITHDRAWN")
nW = outbox("origination", refW, "LIFECYCLE_WITHDRAWN")
check("4a ONE withdrawn notice in origination, ENQUEUED, naming the withdrawer", len(rowsW) == 1
      and rowsW[0].get("status") == "ENQUEUED" and len(internal(nW)) == 1
      and "rm.user" in (internal(nW)[0].get("recipients") or []), str(rowsW))
st, appW2 = call("GET", f"/origination/api/applications/{refW}")
check("4b the withdrawal is the act's: WITHDRAWN, attributed to rm.user", (appW2 or {}).get("status") == "WITHDRAWN"
      and (appW2 or {}).get("statusAttributedTo") == "rm.user", str(appW2))
cpX = counterparty("X")
st, closed = call("POST", f"/counterparty/api/counterparties/{cpX['id']}/close", {"reason": "relationship exited"},
                  actor="rm.user")
must(st, closed, "close X")
rowsX = wait_notice("counterparty", cpX["reference"], "LIFECYCLE_CLOSED")
nX = internal(outbox("counterparty", cpX["reference"], "LIFECYCLE_CLOSED"))
check("4c ONE closed notice in counterparty-service with the closure reason", len(rowsX) == 1 and len(nX) == 1
      and "relationship exited" in str(nX[0].get("renderedBody")), str(nX))

# ============================================================================== 5. disbursed + written off
print("\n== 5. DISBURSED and WRITTEN_OFF ==")
_, refP = rated_deal("P")
st, facs = call("GET", f"/origination/api/applications/{refP}/facilities")
fref = must(st, facs, "facilities P")[0]["reference"]
must(*call("POST", f"/limits/api/limits/build/{refP}", actor="credit.ops"), "limit tree P")
call("POST", f"/decision/api/cps/{refP}/seed", actor="credit.ops")
st, reg = call("GET", f"/decision/api/cps/{refP}")
for c in (reg or []):
    if c.get("mandatory") and c.get("status") == "OPEN":
        call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
st, d1 = call("POST", f"/decision/api/disbursement/{refP}/request",
              {"facilityRef": fref, "amount": 20_000_000, "currency": "INR", "purpose": "tranche 1"},
              actor="credit.ops")
d1 = must(st, d1, "request disbursement")
call("POST", f"/decision/api/disbursement/{d1['id']}/authorize", {}, actor="credit.officer")
st, rel = call("POST", f"/decision/api/disbursement/{d1['id']}/release", actor="treasury.ops")
must(st, rel, "release disbursement")
rowsDb = wait_notice("decision", refP, "LIFECYCLE_DISBURSED")
check("5a ONE disbursed notice per released tranche, ENQUEUED", len(rowsDb) == 1
      and rowsDb[0].get("status") == "ENQUEUED" and len(internal(outbox("decision", refP, "LIFECYCLE_DISBURSED"))) == 1,
      str(rowsDb))
st, case = call("POST", f"/decision/api/collections/{refP}/open",
                {"facilityRef": fref, "daysPastDue": 200, "overdueAmount": 5_000_000}, actor="collections.ops")
case = must(st, case, "open collections")
must(*call("POST", f"/decision/api/collections/{case['id']}/write-off/propose",
           {"amount": 5_000_000, "reason": "balance unrecoverable"}, actor="collections.head"), "propose write-off")
st, wo = call("POST", f"/decision/api/collections/{case['id']}/write-off/approve", {"comment": "final"}, actor="cro")
check("5b precondition: the CRO approves the write-off", st == 200 and (wo or {}).get("status") == "WRITTEN_OFF",
      f"{st} {wo}")
rowsWo = wait_notice("decision", refP, "LIFECYCLE_WRITTEN_OFF")
check("5c ONE written-off notice to RM / credit officer / collections", len(rowsWo) == 1
      and rowsWo[0].get("status") == "ENQUEUED"
      and {"COLLECTIONS"} <= set((internal(outbox("decision", refP, "LIFECYCLE_WRITTEN_OFF")) or [{}])[0]
                                 .get("recipientRoles") or []), str(rowsWo))

# ============================================================================== 6. failed enqueue -> retried
print("\n== 6. A failed enqueue never rolls the act back; it is recorded and retried once ==")
_, refR = rated_deal("R")
st, arm = call("POST", "/decision/api/notifications/_simulate-lifecycle-enqueue-failure",
               {"subjectRef": refR, "times": 1}, actor="ln.ops")
check("6a precondition: the test-only fault arm is available on this stack", st == 200, f"{st} {arm}")
st, decR = call("POST", f"/decision/api/decisions/{refR}/route", actor="credit.ops")
check("6b the ROUTE stands although its notice could not be enqueued", st == 200
      and (decR or {}).get("status") in ("PENDING", "ROUTED", "IN_REVIEW", "IN_COMMITTEE") or st == 200, f"{st}")
time.sleep(2)
rr = [r for r in notices("decision", refR) if r.get("eventType") == "LIFECYCLE_ROUTED"]
check("6c the notice row is PENDING with the error and one attempt (never swallowed)", len(rr) == 1
      and rr[0].get("status") == "PENDING" and rr[0].get("attempts") == 1 and rr[0].get("lastError"), str(rr))
check("6d nothing was enqueued yet", not outbox("decision", refR, "LIFECYCLE_ROUTED"))
nid = rr[0]["id"] if rr else None
check("6e LIFECYCLE_NOTICE_FAILED is on the deal's own trail, naming the notice", nid is not None and any(
    e.get("eventType") == "LIFECYCLE_NOTICE_FAILED" and str((e.get("detail") or {}).get("noticeId")) == str(nid)
    for e in audit("decision", "Application", refR)), str([e.get("eventType") for e in audit("decision", "Application", refR)][-6:]))
time.sleep(6)   # past the backoff
call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
rr2 = wait_notice("decision", refR, "LIFECYCLE_ROUTED", timeout=40)
check("6f the sweep delivers it: ENQUEUED after 2 attempts, exactly one notification",
      len(rr2) == 1 and rr2[0].get("status") == "ENQUEUED" and rr2[0].get("attempts") == 2
      and len(outbox("decision", refR, "LIFECYCLE_ROUTED")) == 1, str(rr2))
check("6g LIFECYCLE_NOTICE_DELIVERED_LATE is on the deal's trail", any(
    e.get("eventType") == "LIFECYCLE_NOTICE_DELIVERED_LATE" for e in audit("decision", "Application", refR)))

# ============================================================================== 7. SLA
print("\n== 7. SLA: about-to-breach, breach, escalating reminder — each once ==")
subj = f"LN-SLA-{TOKEN}"
st, wi = call("POST", "/workflow/api/tasks", {"subjectType": "LnSla", "subjectRef": subj, "taskType": "LN_REVIEW",
                                              "queueKey": "origination.queue", "assignee": "rm.user",
                                              "slaHours": 10, "dedupeKey": subj}, actor="rm.head")
wi = must(st, wi, "create SLA task")
check("7a a fresh task's SLA state is ON_TRACK", wi.get("slaState") == "ON_TRACK", str(wi.get("slaState")))
due = datetime.datetime.fromisoformat(str(wi["dueAt"]).replace("Z", "+00:00"))


def sla(at):
    iso = at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    st, b = call("POST", f"/workflow/api/workflow/sla-sweep?asOf={q(iso)}&subjectRef={q(subj)}", actor="ln.ops")
    return st, (b or {}).get("notices") or {}


st, n1 = sla(due - datetime.timedelta(hours=1.5))   # 85 % elapsed
check("7b at 85 % of slaHours: one ABOUT_TO_BREACH notice", st == 200 and n1.get("aboutToBreachNotices") == 1
      and n1.get("breachNotices") == 0, f"{st} {n1}")
ab = outbox("workflow", subj, "SLA_ABOUT_TO_BREACH")
check("7c the about-to-breach notice goes to the assignee", len(ab) == 1 and "rm.user" in (ab[0].get("recipients") or []),
      str(ab))
st, n1b = sla(due - datetime.timedelta(hours=1))
check("7d once per state: a second about-to-breach sweep sends nothing new", n1b.get("aboutToBreachNotices") == 0
      and n1b.get("alreadySent") == 1, str(n1b))
st, n2 = sla(due + datetime.timedelta(hours=1))
br = outbox("workflow", subj, "SLA_BREACHED")
check("7e on breach: one SLA_BREACHED notice", n2.get("breachNotices") == 1 and len(br) == 1, str(n2))
people = set((br[0].get("recipients") or []) if br else [])
check("7f breach addresses the assignee, the pool supervisor and the USER_HIERARCHY manager",
      {"rm.user", "rm.head", "credit.head"} <= people, str(people))
st, n3 = sla(due + datetime.timedelta(hours=25))
rem = outbox("workflow", subj, "SLA_BREACH_REMINDER")
check("7g 24 h past due: reminder #1, escalated one level above the manager (cro)",
      n3.get("reminderNotices") == 1 and len(rem) == 1 and "cro" in (rem[0].get("recipients") or []), str(rem))
st, n3b = sla(due + datetime.timedelta(hours=26))
check("7h the reminder and the breach are each sent once", n3b.get("reminderNotices") == 0
      and n3b.get("breachNotices") == 0 and len(outbox("workflow", subj, "SLA_BREACHED")) == 1
      and len(outbox("workflow", subj, "SLA_BREACH_REMINDER")) == 1, str(n3b))
st, wi2 = call("GET", f"/workflow/api/tasks/{wi['taskRef']}")
def _ms(ts):
    return int(datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() * 1000)


check("7i the notice pass moved nothing on the task (status, assignee, dueAt, slaBreached)",
      st == 200 and (wi2.get("status"), wi2.get("assignee"), _ms(wi2.get("dueAt")), wi2.get("slaBreached"))
      == (wi.get("status"), wi.get("assignee"), _ms(wi.get("dueAt")), wi.get("slaBreached")),
      str(((wi2.get("status"), wi2.get("dueAt"), wi2.get("slaBreached")), (wi.get("status"), wi.get("dueAt"), wi.get("slaBreached")))))
st, b = call("POST", f"/workflow/api/workflow/sla-sweep?asOf={q('2030-01-01T00:00:00Z')}", actor="ln.ops")
check("7j a what-if asOf without a subjectRef is refused (400)", st == 400, f"{st}")

# ============================================================================== 8. scheduled sweeps
print("\n== 8. Scheduled sweeps under the cluster lock; MER renewals become owner WorkItems ==")
for svc, name in (("decision", "mer-sweep"), ("risk", "rating-review-sweep"),
                  ("origination", "collateral-monitoring-sweep")):
    st, s = call("GET", f"/{svc}/api/sweeps")
    check(f"8a {svc}: '{name}' is registered", st == 200 and name in (s or {}).get("registered", []), f"{st} {s}")
    res = {}

    def first():
        res["a"] = call("POST", f"/{svc}/api/sweeps/{name}/run-now?holdMs=3000", actor="ln.ops", timeout=120)

    t = threading.Thread(target=first)
    t.start()
    time.sleep(1.0)
    res["b"] = call("POST", f"/{svc}/api/sweeps/{name}/run-now", actor="ln.ops", timeout=120)
    t.join()
    outs = sorted([(res["a"][1] or {}).get("outcome"), (res["b"][1] or {}).get("outcome")], key=str)
    check(f"8b {svc}: two concurrent runs -> one RAN, one SKIPPED_LOCK_HELD (runIfFree)",
          outs == ["RAN", "SKIPPED_LOCK_HELD"], str(outs))
st, b = call("POST", "/decision/api/sweeps/mer-sweep/run-now", actor=None)
check("8c a run-now with no X-Actor is refused (400)", st == 400, f"{st}")
st, b = call("POST", "/decision/api/sweeps/mer-sweep/run-now", actor="system.decision-service")
check("8c' a system principal may not pull the sweep lever (403 forbiddenAutonomy)", st == 403, f"{st} {b}")
st, b = call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="system.decision-service")
check("8c'' nor run a notice sweep (403)", st == 403, f"{st} {b}")

due_soon = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
st, mer = call("POST", "/decision/api/mer/raise", {
    "applicationRef": refA, "counterpartyName": cpA["legalName"], "itemType": "INSURANCE_RENEWAL",
    "category": "RENEWAL", "description": f"Insurance renewal {TOKEN}", "criticality": "HIGH", "dueDate": due_soon,
    "recurring": True, "renewalFrequency": "ANNUAL", "reminderDaysBefore": 30, "owner": "rm.user"}, actor="credit.ops")
mer = must(st, mer, "raise MER renewal")
must(*call("POST", "/decision/api/sweeps/mer-sweep/run-now", actor="ln.ops", timeout=120), "MER run 1")
must(*call("POST", "/decision/api/sweeps/mer-sweep/run-now", actor="ln.ops", timeout=120), "MER run 2")
st, tasks = call("GET", f"/workflow/api/tasks/subject?type=MerItem&ref={mer['id']}")
rt = [t for t in (tasks or []) if t.get("taskType") == "MER_RENEWAL"]
check("8d the renewal in its window is ONE MER_RENEWAL WorkItem assigned to its owner (two sweeps)",
      len(rt) == 1 and rt[0].get("assignee") == "rm.user" and rt[0].get("status") in ("ASSIGNED", "OPEN"), str(rt))
must(*call("POST", f"/decision/api/mer/{mer['id']}/waive", {"reason": "cover confirmed by broker"},
           actor="credit.ops"), "waive MER")
time.sleep(1)
st, tasks = call("GET", f"/workflow/api/tasks/subject?type=MerItem&ref={mer['id']}")
rt = [t for t in (tasks or []) if t.get("taskType") == "MER_RENEWAL"]
check("8e the waiver closes the owner's renewal WorkItem (system mirror, on behalf of the waiver)",
      len(rt) == 1 and rt[0].get("status") == "COMPLETED", str(rt))

# ============================================================================== 9. invariant
print("\n== 9. INVARIANT: no notification path moved a status, a decision or a rating ==")
snap = {r: of_record(r) for r in (refA, refD, refN, refC, refF, refR)}
call("POST", "/decision/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
call("POST", "/origination/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
call("POST", "/counterparty/api/notifications/lifecycle-notices/sweep", actor="ln.ops")
call("POST", "/decision/api/notifications/sweep", actor="ln.ops")
for r in (refA, refD, refN, refC, refF, refR):
    call("POST", f"/workflow/api/workflow/sla-sweep?asOf={q('2031-01-01T00:00:00Z')}&subjectRef={q(r)}", actor="ln.ops")
after = {r: of_record(r) for r in snap}
check("9a every deal's application status, decision of record and rating are byte-identical after every "
      "notice / SLA sweep", after == snap, str({k: (snap[k], after[k]) for k in snap if snap[k] != after[k]}))
check("9b the approve deal's figures were untouched by its notices (before the decision vs after, rating)",
      before_A["rating"] == after_A["rating"], str((before_A["rating"], after_A["rating"])))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
