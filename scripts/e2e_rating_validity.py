#!/usr/bin/env python3
"""
Rating validity period / auto review trigger on expiry / exception handling (PRD §5) — e2e.

A confirmed rating is only valid for as long as the RATING_VALIDITY_POLICY config master says
(annual for a performing corporate, shorter for a watchlist grade or a high PD). When that period
expires, risk-service raises a rating-review WORK ITEM and ages it DUE -> OVERDUE -> ESCALATED
through the configured grace/escalation windows. A named human may defer the review once with a
reasoned, time-boxed exception (segregation of duties: never the rating's own confirmer), and the
next sweep after the deferral lapses returns the item to OVERDUE.

Proves:
  * the validity period is CONFIGURATION — resolved per policy record / jurisdiction / segment /
    grade — and an UNCONFIGURED policy makes the check SKIPPED, never defaulted to a hardcoded
    month count;
  * a rating whose period has expired raises EXACTLY ONE item, and a re-sweep REFRESHES that row
    (same id, higher sweepCount) instead of duplicating it;
  * the grace window moves the item to OVERDUE and the escalation window to ESCALATED;
  * the exception path demands a reason (400), refuses the rating's own confirmer (403), honours
    the policy cap on the deferral (400), defers the review while live, and returns the item to
    OVERDUE once it expires;
  * a re-rating auto-closes the review the expiry opened (the review demonstrably happened);
  * every transition is a named human (audit.human) or the deterministic sweep (audit.engine) —
    never AI;
  * THE INVARIANT: none of this moves a figure. The rating's modelGrade / finalGrade / PD, its
    capital RWA / capitalRequired and its pricing are byte-identical across the whole run, and the
    rating stays confirmed by the same human. Expiry raises visibility, not a re-rating.

Read-only against `Rating`: the review workflow never writes one.
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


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


def plus(iso_date, days):
    """ISO date string + n days, as an ISO date string."""
    return (datetime.date.fromisoformat(iso_date) + datetime.timedelta(days=days)).isoformat()


# The REAL spread payload shape, copied from scripts/e2e_smoke.py's `period()` helper. The unit
# originally invented a flat shape ({"revenue": ..., "ebitda": ...}) which the API rejects: every
# figure is a provenanced cell under a canonical taxonomy key, and `currency` is MANDATORY per
# period — origination refuses to mix currencies silently, so a period with no currency 400s before
# anything is spread. A worker cannot catch this, because workers are barred from running the stack.
def _cell(v):
    return {"value": v, "sourceDocument": "Validity_audited_financials.pdf",
            "sourcePage": "P12", "coordinates": "tbl1", "confidence": 0.97}


def _period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _cell(rev), "COGS": _cell(cogs), "OPERATING_EXPENSES": _cell(opex),
        "DEPRECIATION": _cell(dep), "INTEREST_EXPENSE": _cell(intexp), "TAX": _cell(tax),
        "TOTAL_ASSETS": _cell(ta), "CURRENT_ASSETS": _cell(ca), "CASH": _cell(cash),
        "CURRENT_LIABILITIES": _cell(cl), "SHORT_TERM_DEBT": _cell(std),
        "LONG_TERM_DEBT": _cell(ltd), "CURRENT_PORTION_LTD": _cell(cpltd),
        "NET_WORTH": _cell(nw), "CFO": _cell(cfo)}}


SPREAD = {"periods": [
    _period("FY2025", 5.4e9, 3.4e9, 0.95e9, 0.21e9, 0.18e9, 0.13e9,
            6.4e9, 2.7e9, 0.5e9, 1.5e9, 0.5e9, 1.9e9, 0.2e9, 2.8e9, 0.95e9),
    _period("FY2024", 5.0e9, 3.2e9, 0.90e9, 0.20e9, 0.19e9, 0.11e9,
            6.0e9, 2.5e9, 0.42e9, 1.5e9, 0.5e9, 2.0e9, 0.2e9, 2.5e9, 0.88e9),
]}

CONFIRMER = "credit.officer"     # the human who confirms the rating -> the SoD counterparty
GRANTER = "credit.head"          # a different named human, may grant the review exception


def rated_deal(suffix, amount=48_000_000):
    """counterparty -> application -> spread -> rate -> CONFIRM. Returns the application ref."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Validity {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"RVAL{suffix}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount, "secured": True}, actor="rm.user")
    app = must(st, app, f"application {suffix}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"),
         f"spread {suffix}")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {suffix}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=CONFIRMER), f"confirm rating {suffix}")
    return ref


def items_for(ref):
    st, rows = call("GET", f"/risk/api/rating-review?reference={ref}")
    return must(st, rows, f"review items for {ref}")


def sweep(as_of=None, policy_key=None, jurisdiction=None, actor="credit.ops"):
    q = []
    if as_of:
        q.append("asOf=" + as_of)
    if policy_key:
        q.append("policyKey=" + policy_key)
    if jurisdiction:
        q.append("jurisdiction=" + jurisdiction)
    path = "/risk/api/rating-review/sweep" + ("?" + "&".join(q) if q else "")
    st, res = call("POST", path, actor=actor)
    return must(st, res, "sweep " + path)


# ============================================================ 1. fixture
print("== 1. Fixture: a rated + CONFIRMED deal, with capital and pricing of record ==")
REF = rated_deal("A")
must(*call("POST", f"/risk/api/risk/{REF}/capital", actor="credit.ops"), "capital")
must(*call("POST", f"/risk/api/risk/{REF}/pricing", actor="rm.user"), "pricing")
st, base = call("GET", f"/risk/api/risk/{REF}")
base = must(st, base, "risk summary (baseline)")
BASELINE = json.dumps(base, sort_keys=True)
st, hist0 = call("GET", f"/risk/api/risk/ratings/history?application={REF}")
HIST_BEFORE = len(hist0) if st == 200 and isinstance(hist0, list) else -1
check("baseline rating is confirmed by the named human",
      base["rating"]["confirmed"] is True and base["rating"]["confirmedBy"] == CONFIRMER,
      str(base["rating"].get("confirmedBy")))
check("baseline carries the deterministic figures (grade, PD, RWA, price)",
      base["rating"]["finalGrade"] and base["rating"]["pd"] > 0
      and base["capital"]["rwa"] > 0 and base["pricing"]["recommendedRate"] > 0,
      BASELINE[:200])

# ============================================================ 2. the period is configuration
print("\n== 2. The validity period is CONFIG (jurisdiction / segment / grade), not code ==")
st, pol = call("GET", "/risk/api/rating-review/policy")
pol = must(st, pol, "policy view")
check("RATING_VALIDITY_POLICY master resolves (configured)", pol["configured"] is True, str(pol))
check("policy view names the master type + record and its version",
      pol["masterType"] == "RATING_VALIDITY_POLICY" and pol["policyKey"] == "default"
      and pol["version"] is not None, str(pol))
check("the period lives in the master's rules, not in Java",
      isinstance(pol["rules"], list) and len(pol["rules"]) > 0
      and any(r.get("validityMonths") for r in pol["rules"]), str(pol.get("rules"))[:200])
check("the master caps a deferral in BOTH dimensions (length and count)",
      isinstance(pol.get("maxExceptionDays"), int) and pol["maxExceptionDays"] > 0
      and isinstance(pol.get("maxExceptions"), int) and pol["maxExceptions"] >= 1,
      f"days={pol.get('maxExceptionDays')} count={pol.get('maxExceptions')}")

st, jpol = call("GET", "/risk/api/rating-review/policy?jurisdiction=IN-RBI")
jpol = must(st, jpol, "policy view (IN-RBI)")
check("a jurisdiction-specific policy record wins over the default line",
      jpol["configured"] is True and jpol["jurisdiction"] == "IN-RBI", str(jpol.get("jurisdiction")))
check("the default line is jurisdiction-agnostic", not pol.get("jurisdiction"), str(pol.get("jurisdiction")))

st, val = call("GET", f"/risk/api/rating-review/validity?reference={REF}")
val = must(st, val, "validity view")
DUE = val["dueDate"]
GRACE = val["graceDays"]
ESCAL = val["escalationDays"]
CAP = val["maxExceptionDays"]
check("the rating has a validity period derived from its own confirmation timestamp",
      val["configured"] is True and val["validityMonths"] > 0 and DUE and val["anchorAt"],
      str(val))
check("the policy rule that set the period is named on the view",
      bool(val.get("policyRuleId")), str(val.get("policyRuleId")))
check("the rating is INSIDE its validity period today (not expired, no rung)",
      val["expired"] is False and val["rung"] is None and val["daysToExpiry"] > 0,
      f"due={DUE} days={val.get('daysToExpiry')}")
check("no review item exists while the rating is valid",
      val.get("reviewItemId") is None and len(items_for(REF)) == 0, str(val.get("reviewItemId")))
check("escalation window is configured, so the ladder can reach ESCALATED",
      isinstance(ESCAL, int) and ESCAL > 0, str(ESCAL))

# ============================================================ 3. unconfigured => SKIPPED
print("\n== 3. An UNCONFIGURED policy SKIPS the check — nothing is defaulted ==")
st, nopol = call("GET", "/risk/api/rating-review/policy?policyKey=NO_SUCH_VALIDITY_POLICY")
nopol = must(st, nopol, "policy view (absent key)")
check("an absent policy record reports configured=false", nopol["configured"] is False, str(nopol))
check("the absent-policy note says SKIPPED, not defaulted",
      "SKIP" in (nopol.get("note") or "").upper(), str(nopol.get("note")))

st, noval = call("GET", f"/risk/api/rating-review/validity?reference={REF}&policyKey=NO_SUCH_VALIDITY_POLICY")
noval = must(st, noval, "validity view (absent key)")
check("with no policy there is NO due date — no month count is invented",
      noval["configured"] is False and noval["dueDate"] is None and noval["validityMonths"] is None,
      str(noval))

res = sweep(as_of=plus(DUE, 400), policy_key="NO_SUCH_VALIDITY_POLICY")
check("a sweep with no policy is SKIPPED and reports why",
      res["skipped"] is True and "No ACTIVE" in (res.get("reason") or ""), str(res))
check("the skipped sweep scanned nothing and raised nothing",
      res["scanned"] == 0 and res["raised"] == 0 and res["refreshed"] == 0, str(res))
check("no work item was raised for the deal by the skipped sweep", len(items_for(REF)) == 0,
      str(items_for(REF)))

# ============================================================ 4. before expiry: nothing raised
print("\n== 4. Inside the validity period the sweep raises nothing ==")
res = sweep()
check("today's sweep is not skipped and scanned the confirmed book",
      res["skipped"] is False and res["scanned"] >= 1, str(res))
check("the still-valid rating is counted as notDue, not raised",
      res["notDue"] >= 1 and REF not in (res.get("raisedRefs") or []), str(res))
check("still no review item for the deal", len(items_for(REF)) == 0, str(items_for(REF)))

# ============================================================ 5. expiry raises ONE item
print("\n== 5. On expiry the sweep raises EXACTLY ONE advisory DUE work item ==")
res = sweep(as_of=DUE)
check("the sweep reports the deal among the references it raised",
      REF in (res.get("raisedRefs") or []) and res["raised"] >= 1, str(res)[:300])
rows = items_for(REF)
check("exactly one review item exists for the deal", len(rows) == 1, str(len(rows)))
item = rows[0]
ITEM_ID = item["id"]
check("the item is DUE on the expiry date", item["status"] == "DUE", str(item.get("status")))
check("the item is an ADVISORY work item", item["advisory"] is True, str(item.get("advisory")))
check("the item records the derived due date and the rating it reviews",
      item["dueDate"] == DUE and item["ratingId"] == base["rating"]["id"]
      and item["applicationReference"] == REF, str(item))
check("the item records WHICH policy master + version + rule set the period",
      item["policyMasterType"] == "RATING_VALIDITY_POLICY" and item["policyMasterKey"] == "default"
      and item["policyMasterVersion"] == pol["version"] and item["policyRuleId"],
      f"{item.get('policyMasterKey')} v{item.get('policyMasterVersion')} rule={item.get('policyRuleId')}")
check("the item carries the policy's grace / escalation windows and deferral cap",
      item["graceDays"] == GRACE and item["escalationDays"] == ESCAL
      and item["exceptionCapDays"] == CAP, str(item))
check("the item is keyed to the obligor as well as the deal (obligor review queue)",
      item["counterpartyRef"] == base["rating"]["counterpartyRef"],
      f"{item.get('counterpartyRef')} vs {base['rating'].get('counterpartyRef')}")
check("the grade/PD on the item are read-only snapshots of the confirmed rating",
      item["gradeSnapshot"] == base["rating"]["finalGrade"]
      and abs(item["pdSnapshot"] - base["rating"]["pd"]) < 1e-12, str(item))
st, val2 = call("GET", f"/risk/api/rating-review/validity?reference={REF}&asOf={DUE}")
val2 = must(st, val2, "validity view (at expiry)")
check("the validity view now reports the rating expired and links the work item",
      val2["expired"] is True and val2["rung"] == "DUE" and val2["reviewItemId"] == ITEM_ID,
      str(val2))

# ============================================================ 6. idempotency
print("\n== 6. The sweep is IDEMPOTENT — a re-run refreshes the same row ==")
res2 = sweep(as_of=DUE)
rows2 = items_for(REF)
check("a re-sweep raised NO second item for the deal",
      len(rows2) == 1 and rows2[0]["id"] == ITEM_ID and REF not in (res2.get("raisedRefs") or []),
      f"{len(rows2)} rows, raisedRefs={res2.get('raisedRefs')}")
check("the re-sweep REFRESHED the existing row (counted, sweepCount advanced)",
      res2["refreshed"] >= 1 and rows2[0]["sweepCount"] > item["sweepCount"],
      f"refreshed={res2.get('refreshed')} sweepCount {item.get('sweepCount')} -> {rows2[0].get('sweepCount')}")
check("the refreshed row is still DUE with the same due date",
      rows2[0]["status"] == "DUE" and rows2[0]["dueDate"] == DUE, str(rows2[0]))

# ============================================================ 7. ageing ladder
print("\n== 7. Past the grace window the item goes OVERDUE; past escalation it ESCALATES ==")
OVERDUE_ON = plus(DUE, GRACE + 1)
res = sweep(as_of=OVERDUE_ON)
row = items_for(REF)[0]
check("past the configured grace window the item is OVERDUE",
      row["status"] == "OVERDUE" and row["overdueAt"], f"{row.get('status')} at {OVERDUE_ON}")
check("the overdue transition was reported by the sweep", res["markedOverdue"] >= 1, str(res))

ESCALATED_ON = plus(DUE, GRACE + ESCAL + 1)
res = sweep(as_of=ESCALATED_ON)
row = items_for(REF)[0]
check("past the configured escalation window the item is ESCALATED",
      row["status"] == "ESCALATED" and row["escalatedAt"], f"{row.get('status')} at {ESCALATED_ON}")
check("the escalation was reported by the sweep",
      res["escalated"] >= 1 and REF in (res.get("escalatedRefs") or []), str(res)[:300])
check("still exactly one row for the deal after four sweeps", len(items_for(REF)) == 1,
      str(len(items_for(REF))))

# ============================================================ 8. exception path
print("\n== 8. Exception handling: mandatory reason, SoD, policy-capped, time-boxed ==")
st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
             {"deferDays": 30, "asOf": ESCALATED_ON}, actor=GRANTER)
check("a deferral with no reason is refused 400", st == 400, f"HTTP {st} {b}")

st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
             {"reason": "Auditor site visit slipped", "deferDays": 30, "asOf": ESCALATED_ON},
             actor=CONFIRMER)
check("the rating's OWN confirmer may not grant the exception (403, SoD)", st == 403, f"HTTP {st} {b}")
check("the SoD refusal names segregation of duties",
      st == 403 and "segregation" in json.dumps(b).lower(), str(b))

st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
             {"reason": "Deferring for a year", "deferUntil": plus(ESCALATED_ON, CAP + 10),
              "asOf": ESCALATED_ON}, actor=GRANTER)
check("a deferral longer than the policy cap is refused 400", st == 400, f"HTTP {st} {b}")
check("the cap refusal quotes the policy master, not a hardcoded number",
      st == 400 and "RATING_VALIDITY_POLICY" in json.dumps(b), str(b))

DEFER_UNTIL = plus(ESCALATED_ON, 30)
REASON = "Board-approved review calendar shifted; deferred pending FY audit sign-off"
st, exc = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
               {"reason": REASON, "deferUntil": DEFER_UNTIL, "asOf": ESCALATED_ON}, actor=GRANTER)
exc = must(st, exc, "grant exception")
check("a named human defers the review, time-boxed, with the reason recorded",
      exc["status"] == "EXCEPTION_GRANTED" and exc["exceptionUntil"] == DEFER_UNTIL
      and exc["exceptionGrantedBy"] == GRANTER and exc["exceptionReason"] == REASON,
      str({k: exc.get(k) for k in ("status", "exceptionUntil", "exceptionGrantedBy")}))
check("the deferral is counted on the item", exc["exceptionCount"] == 1, str(exc.get("exceptionCount")))
check("the deferral did NOT touch the rating under review",
      exc["gradeSnapshot"] == base["rating"]["finalGrade"] and exc["dueDate"] == DUE, str(exc))

st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
             {"reason": "second bite", "deferDays": 10, "asOf": ESCALATED_ON}, actor=GRANTER)
check("a second exception while one is live is refused 409", st == 409, f"HTTP {st} {b}")

# ============================================================ 9. a live exception defers
print("\n== 9. While the exception is live the sweep leaves the item deferred ==")
before = items_for(REF)[0]
res = sweep(as_of=plus(ESCALATED_ON, 5))
row = items_for(REF)[0]
check("the item stays EXCEPTION_GRANTED inside the deferral window",
      row["status"] == "EXCEPTION_GRANTED", str(row.get("status")))
check("the sweep counted it as deferred", res["deferred"] >= 1,
      str({k: res.get(k) for k in ("deferred", "escalated")}))
check("the deferred item was not aged further (no new escalation, deferral end untouched)",
      row["escalatedAt"] == before["escalatedAt"] and row["exceptionUntil"] == before["exceptionUntil"]
      and row["exceptionExpiredOn"] is None,
      f"{before.get('escalatedAt')}/{before.get('exceptionUntil')} -> "
      f"{row.get('escalatedAt')}/{row.get('exceptionUntil')}")

# ============================================================ 10. expiry returns to OVERDUE
print("\n== 10. When the exception EXPIRES the item returns to OVERDUE ==")
res = sweep(as_of=plus(DEFER_UNTIL, 1))
row = items_for(REF)[0]
check("the lapsed deferral put the item back to OVERDUE", row["status"] == "OVERDUE",
      str(row.get("status")))
check("the expiry date of the deferral is recorded on the item",
      row["exceptionExpiredOn"] == plus(DEFER_UNTIL, 1) and row["exceptionUntil"] == DEFER_UNTIL,
      str({k: row.get(k) for k in ("exceptionExpiredOn", "exceptionUntil")}))
check("the sweep reported the expired exception", res["exceptionsExpired"] >= 1, str(res)[:300])
check("still exactly one row for the deal", len(items_for(REF)) == 1, str(len(items_for(REF))))

LIMIT = row["exceptionLimit"]
st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/exception",
             {"reason": "One more slip", "deferDays": 20, "asOf": plus(DEFER_UNTIL, 1)}, actor=GRANTER)
check("a review may not be deferred more often than the policy allows (409)",
      LIMIT is None or (st == 409 and "deferral" in json.dumps(b).lower()),
      f"limit={LIMIT} HTTP {st} {b}")
check("the deferral cap is policy, not a constant — the refusal cites the master",
      LIMIT is None or "RATING_VALIDITY_POLICY" in json.dumps(b), str(b))

# ============================================================ 11. human completion is terminal
print("\n== 11. A named human completes the review; the row is terminal ==")
st, done = call("POST", f"/risk/api/rating-review/{ITEM_ID}/complete",
                {"note": "Annual review performed; grade reaffirmed"}, actor=CONFIRMER)
done = must(st, done, "complete review")
check("the review is COMPLETED by the named human",
      done["status"] == "COMPLETED" and done["completedBy"] == CONFIRMER and done["completedAt"],
      str({k: done.get(k) for k in ("status", "completedBy")}))
st, b = call("POST", f"/risk/api/rating-review/{ITEM_ID}/complete", {"note": "again"}, actor=CONFIRMER)
check("completing twice is refused 409", st == 409, f"HTTP {st} {b}")
sweep(as_of=plus(DEFER_UNTIL, 60))
rows = items_for(REF)
check("a later sweep neither re-raises nor re-opens the completed review",
      len(rows) == 1 and rows[0]["status"] == "COMPLETED", str(rows))

# ============================================================ 12. auto-close on re-rating
print("\n== 12. A re-rating auto-closes the review the expiry opened ==")
REF_B = rated_deal("B")
st, valb = call("GET", f"/risk/api/rating-review/validity?reference={REF_B}")
valb = must(st, valb, "validity view B")
DUE_B = valb["dueDate"]
sweep(as_of=DUE_B)
rows_b = items_for(REF_B)
check("deal B's expired rating raised one item", len(rows_b) == 1 and rows_b[0]["status"] == "DUE",
      str(rows_b))
old_item_b = rows_b[0]["id"]
old_rating_b = rows_b[0]["ratingId"]
must(*call("POST", f"/risk/api/risk/{REF_B}/rate", actor="analyst.user"), "re-rate B")
must(*call("POST", f"/risk/api/risk/{REF_B}/rating/confirm", actor=CONFIRMER), "re-confirm B")
res = sweep(as_of=DUE_B)
rows_b = items_for(REF_B)
closed = next((r for r in rows_b if r["id"] == old_item_b), None)
check("the sweep auto-completed the superseded review", closed is not None
      and closed["status"] == "COMPLETED" and closed["completedBy"] == "engine",
      str(closed))
check("the auto-close was reported and cites the newer rating",
      res["autoCompleted"] >= 1 and "Superseded" in ((closed or {}).get("completionNote") or ""),
      f"autoCompleted={res.get('autoCompleted')} note={(closed or {}).get('completionNote')}")
check("the review item's ratingId is untouched by the closure",
      closed is not None and closed["ratingId"] == old_rating_b, str((closed or {}).get("ratingId")))

# ============================================================ 13. governance trail
print("\n== 13. Audit trail: SYSTEM sweep + named human on each transition, never AI ==")
st, trail = call("GET", f"/risk/api/audit/subject?type=RatingReview&id={REF}")
trail = must(st, trail, "rating-review audit trail")
kinds = {e["eventType"]: e for e in trail}
for ev in ("RATING_REVIEW_RAISED", "RATING_REVIEW_OVERDUE", "RATING_REVIEW_ESCALATED",
           "RATING_REVIEW_EXCEPTION_GRANTED", "RATING_REVIEW_EXCEPTION_EXPIRED",
           "RATING_REVIEW_COMPLETED"):
    check(f"trail carries {ev}", ev in kinds, str(sorted(kinds)))
check("the sweep transitions are SYSTEM-stamped",
      kinds.get("RATING_REVIEW_RAISED", {}).get("actorType") == "SYSTEM"
      and kinds.get("RATING_REVIEW_ESCALATED", {}).get("actorType") == "SYSTEM"
      and kinds.get("RATING_REVIEW_EXCEPTION_EXPIRED", {}).get("actorType") == "SYSTEM",
      str([(k, v.get("actorType")) for k, v in kinds.items()]))
check("the exception and the completion are HUMAN-stamped with the acting identity",
      kinds.get("RATING_REVIEW_EXCEPTION_GRANTED", {}).get("actorType") == "HUMAN"
      and kinds["RATING_REVIEW_EXCEPTION_GRANTED"]["actor"] == GRANTER
      and kinds.get("RATING_REVIEW_COMPLETED", {}).get("actorType") == "HUMAN"
      and kinds["RATING_REVIEW_COMPLETED"]["actor"] == CONFIRMER,
      str([(k, v.get("actor")) for k, v in kinds.items()]))
check("NO event on this trail is AI — rating validity is deterministic + human",
      all(e.get("actorType") != "AI" for e in trail),
      str([e.get("actorType") for e in trail]))
check("the raised event states the grade/PD are unchanged",
      "UNCHANGED" in kinds.get("RATING_REVIEW_RAISED", {}).get("summary", ""),
      str(kinds.get("RATING_REVIEW_RAISED", {}).get("summary")))

# ============================================================ CLOSING INVARIANTS
print("\n== CLOSING INVARIANTS — expiry, escalation and deferral moved NO figure ==")
st, after = call("GET", f"/risk/api/risk/{REF}")
after = must(st, after, "risk summary (after)")
check("the whole risk summary (rating + capital + pricing) is byte-identical",
      json.dumps(after, sort_keys=True) == BASELINE,
      f"{BASELINE}\n  ->\n{json.dumps(after, sort_keys=True)}")
r_before, r_after = base["rating"], after["rating"]
check("modelGrade / finalGrade / PD unchanged after the whole review lifecycle",
      r_after["modelGrade"] == r_before["modelGrade"] and r_after["finalGrade"] == r_before["finalGrade"]
      and r_after["pd"] == r_before["pd"] and r_after["lgd"] == r_before["lgd"]
      and r_after["ead"] == r_before["ead"],
      f"{r_before['modelGrade']}/{r_before['finalGrade']}/{r_before['pd']} -> "
      f"{r_after['modelGrade']}/{r_after['finalGrade']}/{r_after['pd']}")
check("the rating is still CONFIRMED by the same human (overdue never un-confirms)",
      r_after["confirmed"] is True and r_after["confirmedBy"] == r_before["confirmedBy"]
      and r_after["confirmedAt"] == r_before["confirmedAt"], str(r_after.get("confirmedBy")))
check("capital RWA / capitalRequired unchanged",
      after["capital"]["rwa"] == base["capital"]["rwa"]
      and after["capital"]["capitalRequired"] == base["capital"]["capitalRequired"],
      f"{base['capital']['rwa']} -> {after['capital']['rwa']}")
check("pricing of record unchanged (rate + RAROC)",
      after["pricing"]["recommendedRate"] == base["pricing"]["recommendedRate"]
      and after["pricing"]["raroc"] == base["pricing"]["raroc"],
      f"{base['pricing']['recommendedRate']} -> {after['pricing']['recommendedRate']}")
st, hist = call("GET", f"/risk/api/risk/ratings/history?application={REF}")
if st == 200 and isinstance(hist, list):
    check("no rating-history row was appended by the review workflow (no grade moved)",
          all(h.get("event") in ("PROPOSED", "OVERRIDDEN", "CONFIRMED") for h in hist)
          and len(hist) == HIST_BEFORE,
          f"{HIST_BEFORE} -> {len(hist)}: {[h.get('event') for h in hist]}")
else:
    check("rating history readable for the invariant check", False, f"HTTP {st} {hist}")

st, trail_app = call("GET", f"/risk/api/audit/subject?type=Application&id={REF}")
trail_app = must(st, trail_app, "application audit trail")
check("no review event was written onto the rating's own Application trail (no figure event)",
      all(not (e.get("eventType") or "").startswith("RATING_REVIEW") for e in trail_app),
      str([e.get("eventType") for e in trail_app]))

print(f"\n== rating validity / auto review / exception e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
