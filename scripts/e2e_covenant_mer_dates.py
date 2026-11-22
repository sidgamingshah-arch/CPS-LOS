#!/usr/bin/env python3
"""
Covenant and MER date arithmetic — e2e (REVIEW-ASSESSMENT (i)#15).

Each assertion here FAILS on the code before the fix:

  A. Covenant run-due tests only a period that is DUE (currentDueDate <= today), once, and advances
     that schedule by exactly one period. A schedule not yet due is not tested and its due date does
     not move; re-running the sweep is idempotent until the next period falls due. (Old code: every
     schedule was tested on every call and its due date pushed one period further each time.)
  B. A covenant whose metric is absent from the deal's latest ratios is NOT_TESTABLE — never a test
     row with observed 0.0 (which reads as COMPLIANT for every '<=' covenant) — and its due date is
     held. The same rule holds for the one-shot /covenants/test.
  C. Deactivating a covenant is audited (HUMAN, COVENANT_DEACTIVATED) and stops its monitoring:
     run-due no longer tests its schedule. It also STAMPS the covenant read (decision V99.6.7):
     updatedAt / updatedBy are NULL on a covenant never changed since creation, the deactivation sets
     them (the deactivating actor, an instant not before createdAt) and changes no other field, and a
     repeat deactivation is an idempotent no-op that keeps the first stamp.
  D. The MER register's INSURANCE renewal falls due on the collateral's captured insurance expiry
     (Collateral.insuranceExpiry), not on "now + 1 year"; a collateral with no captured insurance
     gets no invented insurance date (an audited gap instead); the annual facility review is anchored
     on a recorded date, never on the moment the register happened to be built.

Dates are relative to today, so the suite is clock-independent. Read/write through the gateway only.
"""
import datetime
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
TODAY = datetime.date.today()
SUF = str(int(time.time() * 1000))[-7:]


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


def add_months(d, n):
    """Calendar month addition with end-of-month clamping — java.time's LocalDate.plusMonths."""
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
    return datetime.date(y, m, min(d.day, last))


def line(v):
    return {"value": v, "sourceDocument": "n.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def deal(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Datefix {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"DTF{tag}{SUF}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 400_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "date fixes",
        "collateralType": "PROPERTY", "collateralValue": 560_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        period("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user"), "spread")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    return ref, cp["legalName"]


def schedules(ref):
    return {s["covenantId"]: s for s in must(*call("GET", f"/decision/api/covenants/tracking/{ref}"), "schedules")}


def tests_for(ref, cov_id):
    rows = must(*call("GET", f"/decision/api/decisions/{ref}/covenants/tests"), "covenant tests")
    return [t for t in rows if t.get("covenantId") == cov_id]


def covenant(ref, metric, op, threshold):
    st, c = call("POST", f"/decision/api/decisions/{ref}/covenants",
                 {"covenantType": "FINANCIAL_MAINTENANCE", "metric": metric, "operator": op, "threshold": threshold,
                  "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
                  "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user")
    return must(st, c, f"covenant {metric}")


ref, cp_name = deal("COV")
st, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
ratios = must(st, ci, "credit-inputs").get("ratios") or {}
MISSING = "TANGIBLE_NET_WORTH_COVER"
check("fixture: DSCR is on the latest spread and the NOT_TESTABLE probe metric is not",
      "DSCR" in ratios and MISSING not in ratios, str(sorted(ratios)))

# ===================================================================== A + B. run-due date rules
print("\n== A/B. run-due tests only DUE periods, once; a missing ratio is NOT_TESTABLE ==")
START_PAST = TODAY - datetime.timedelta(days=120)          # first quarterly period due ~1 month ago
END = add_months(TODAY, 36)
due_cov = covenant(ref, "DSCR", ">=", 0.5)                 # observed metric, period due
nt_cov = covenant(ref, MISSING, "<=", 5.0)                 # '<=' — the old 0.0 read as COMPLIANT
must(*call("POST", "/decision/api/covenants/tracking/init",
           {"applicationRef": ref, "startDate": START_PAST.isoformat(), "endDate": END.isoformat()},
           actor="analyst.user"), "init (past start)")
future_cov = covenant(ref, "DSCR", ">=", 0.5)              # added later, schedule starts today
must(*call("POST", "/decision/api/covenants/tracking/init",
           {"applicationRef": ref, "startDate": TODAY.isoformat(), "endDate": END.isoformat()},
           actor="analyst.user"), "init (start today)")
s0 = schedules(ref)
first_due = add_months(START_PAST, 3)
future_due = add_months(TODAY, 3)
check("schedules open at start + one quarter (past start: due; today's start: not yet due)",
      s0[due_cov["id"]]["currentDueDate"] == first_due.isoformat()
      and s0[nt_cov["id"]]["currentDueDate"] == first_due.isoformat()
      and s0[future_cov["id"]]["currentDueDate"] == future_due.isoformat(),
      str({k: v["currentDueDate"] for k, v in s0.items()}))

st, run1 = call("POST", f"/decision/api/covenants/tracking/{ref}/run-due", actor="portfolio.manager")
run1 = must(st, run1, "run-due #1")
s1 = schedules(ref)
run1_ids = {r["covenantId"] for r in run1}
check("the not-yet-due schedule is NOT tested by run-due (absent from the evaluated list)",
      future_cov["id"] not in run1_ids, str(sorted(run1_ids)))
check("the not-yet-due schedule's due date did not move and it is still SCHEDULED",
      s1[future_cov["id"]]["currentDueDate"] == future_due.isoformat()
      and s1[future_cov["id"]]["status"] == "SCHEDULED", str(s1[future_cov["id"]]))
check("no covenant test row exists for the not-yet-due covenant", tests_for(ref, future_cov["id"]) == [],
      str(tests_for(ref, future_cov["id"])))
check("the DUE schedule was tested and advanced by exactly ONE period (first due + 3 months)",
      due_cov["id"] in run1_ids and s1[due_cov["id"]]["status"] in ("COMPLIANT", "BREACHED", "OVERDUE")
      and s1[due_cov["id"]]["currentDueDate"] == add_months(first_due, 3).isoformat(),
      str(s1[due_cov["id"]]))
check("the DUE schedule has exactly one test row, with the real observed DSCR",
      len(tests_for(ref, due_cov["id"])) == 1
      and abs(tests_for(ref, due_cov["id"])[0]["observed"] - ratios["DSCR"]) < 1e-6,
      str(tests_for(ref, due_cov["id"])))
check("missing metric -> schedule NOT_TESTABLE (never COMPLIANT off an invented 0.0)",
      s1[nt_cov["id"]]["status"] == "NOT_TESTABLE", str(s1[nt_cov["id"]]))
check("NOT_TESTABLE holds the due date (the period is still owed)",
      s1[nt_cov["id"]]["currentDueDate"] == first_due.isoformat(), str(s1[nt_cov["id"]]))
check("NOT_TESTABLE writes no test row (there is no observed figure to record)",
      tests_for(ref, nt_cov["id"]) == [], str(tests_for(ref, nt_cov["id"])))
st, trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
trail = trail if isinstance(trail, list) else []
check("NOT_TESTABLE is on the trail as a SYSTEM COVENANT_NOT_TESTABLE event naming the metric",
      any(e.get("eventType") == "COVENANT_NOT_TESTABLE" and e.get("actorType") == "SYSTEM"
          and (e.get("detail") or {}).get("metric") == MISSING for e in trail),
      str([e.get("eventType") for e in trail][:20]))

st, run2 = call("POST", f"/decision/api/covenants/tracking/{ref}/run-due", actor="portfolio.manager")
run2 = must(st, run2, "run-due #2")
s2 = schedules(ref)
check("re-running run-due is idempotent for a schedule whose next period is not yet due "
      "(due date unchanged, still one test row)",
      s2[due_cov["id"]]["currentDueDate"] == s1[due_cov["id"]]["currentDueDate"]
      and len(tests_for(ref, due_cov["id"])) == 1 and due_cov["id"] not in {r["covenantId"] for r in run2},
      f"{s1[due_cov['id']]['currentDueDate']} -> {s2[due_cov['id']]['currentDueDate']}")
check("the not-yet-due schedule is still untouched after a second sweep",
      s2[future_cov["id"]]["currentDueDate"] == future_due.isoformat()
      and tests_for(ref, future_cov["id"]) == [], str(s2[future_cov["id"]]))
check("NOT_TESTABLE still holds its due date on the second sweep",
      s2[nt_cov["id"]]["currentDueDate"] == first_due.isoformat()
      and s2[nt_cov["id"]]["status"] == "NOT_TESTABLE", str(s2[nt_cov["id"]]))
check("a NOT_TESTABLE schedule records no 'last tested' date (nothing was tested)",
      s2[nt_cov["id"]].get("lastTestedAt") is None, str(s2[nt_cov["id"]].get("lastTestedAt")))
st, trail2 = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
trail2 = trail2 if isinstance(trail2, list) else []
check("COVENANT_NOT_TESTABLE is written once per owed period, not on every sweep",
      sum(1 for e in trail2 if e.get("eventType") == "COVENANT_NOT_TESTABLE"
          and (e.get("detail") or {}).get("metric") == MISSING) == 1,
      str(sum(1 for e in trail2 if e.get("eventType") == "COVENANT_NOT_TESTABLE")))

print("\n== B2. The one-shot /covenants/test never invents a 0.0 observation either ==")
st, one = call("POST", f"/decision/api/decisions/{ref}/covenants/test", actor="analyst.user")
one = must(st, one, "covenants/test")
check("/covenants/test writes no row for the missing metric (no observed 0.0)",
      not any(t.get("metric") == MISSING for t in one), str([(t.get("metric"), t.get("observed")) for t in one]))
check("/covenants/test still tests the observed metrics",
      any(t.get("metric") == "DSCR" and abs(t.get("observed") - ratios["DSCR"]) < 1e-6 for t in one),
      str([(t.get("metric"), t.get("observed")) for t in one]))

# ===================================================================== C. deactivate is audited
print("\n== C. Deactivate is audited and stops monitoring ==")


def _epoch(v):
    """An instant as epoch seconds, whether Jackson wrote it as an ISO string or a number (-1 when absent)."""
    if v is None:
        return -1.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return -1.0


def covenant_row(cov_id):
    st, rows = call("GET", f"/decision/api/decisions/{ref}/covenants")
    return next((c for c in (rows if st == 200 and isinstance(rows, list) else []) if c.get("id") == cov_id), {})


pre = covenant_row(nt_cov["id"])
check("C: a covenant never changed since creation reads updatedAt / updatedBy NULL (the creation is "
      "createdAt / createdBy)", pre.get("id") == nt_cov["id"] and pre.get("updatedAt") is None
      and pre.get("updatedBy") is None and pre.get("createdAt"), str(pre))
st, _ = call("DELETE", f"/decision/api/decisions/covenants/{nt_cov['id']}", actor="credit.officer")
check("deactivate succeeds", st in (200, 204), f"{st}")
post = covenant_row(nt_cov["id"])
check("C: the deactivation stamps the covenant read: updatedBy = the deactivating actor, updatedAt set and "
      "not before createdAt (the old entity carried neither field)",
      post.get("active") is False and post.get("updatedBy") == "credit.officer" and post.get("updatedAt")
      and _epoch(post.get("updatedAt")) >= _epoch(post.get("createdAt")), str(post))
check("C: every other covenant field is unchanged by the deactivation",
      {k: v for k, v in post.items() if k not in ("active", "updatedAt", "updatedBy")}
      == {k: v for k, v in pre.items() if k not in ("active", "updatedAt", "updatedBy")},
      f"{pre} -> {post}")
check("C: the untouched covenants still read updatedAt NULL", covenant_row(due_cov["id"]).get("updatedAt") is None,
      str(covenant_row(due_cov["id"])))
st, _ = call("DELETE", f"/decision/api/decisions/covenants/{nt_cov['id']}", actor="analyst.user")
again = covenant_row(nt_cov["id"])
check("C: a repeat deactivation is an idempotent no-op — the stamp still names the first deactivation",
      st in (200, 204) and again.get("updatedBy") == "credit.officer" and again.get("updatedAt") == post.get("updatedAt"),
      f"{st} {again}")
st, trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
trail = trail if isinstance(trail, list) else []
check("deactivation writes a HUMAN COVENANT_DEACTIVATED event with the actor and the covenant",
      any(e.get("eventType") == "COVENANT_DEACTIVATED" and e.get("actorType") == "HUMAN"
          and e.get("actor") == "credit.officer" and (e.get("detail") or {}).get("covenantId") == nt_cov["id"]
          for e in trail), str([e.get("eventType") for e in trail][:20]))
st, run3 = call("POST", f"/decision/api/covenants/tracking/{ref}/run-due", actor="portfolio.manager")
run3 = must(st, run3, "run-due #3")
check("run-due no longer evaluates the deactivated covenant's schedule",
      nt_cov["id"] not in {r["covenantId"] for r in run3}, str([r["covenantId"] for r in run3]))

# ===================================================================== D. MER dates
print("\n== D. MER: insurance falls due on the captured expiry; no invented dates ==")
env = must(*call("GET", f"/origination/api/applications/{ref}/envelope"), "envelope")
cols = env.get("collaterals") or []
check("fixture: the deal carries a collateral", len(cols) >= 1, str(cols))
insured = cols[0]
EXPIRY = (TODAY + datetime.timedelta(days=211)).isoformat()
must(*call("POST", f"/origination/api/collateral-journey/holdings/{insured['id']}/insurance",
           {"policyRef": f"POL-{SUF}", "insurerName": "Probe Assurance", "expiry": EXPIRY},
           actor="analyst.user"), "capture insurance")
bare = must(*call("POST", f"/origination/api/applications/{ref}/collaterals",
                  {"collateralType": "PROPERTY", "description": "uninsured probe", "marketValue": 10_000_000,
                   "haircut": 0.3, "perfectionStatus": "IN_PROGRESS",
                   "facilityId": insured.get("facilityId")}, actor="rm.user"), "add uninsured collateral")
bare_id = bare["id"]
opened = must(*call("POST", "/decision/api/cad/cases",
                    {"applicationRef": ref, "counterpartyName": cp_name, "cpType": "NEW"}, actor="cad.officer"),
              "open CAD case")
case_id = opened["cadCase"]["id"]
st, built = call("POST", f"/decision/api/mer/generate/from-cad/{case_id}", actor="cad.officer")
built = must(st, built, "generate MER from CAD")
reg = must(*call("GET", f"/decision/api/mer/{ref}"), "MER register")
ins = next((m for m in reg if m.get("sourceRef") == f"COL:{insured['id']}:INSURANCE"), None)
check("the INSURANCE renewal falls due on the captured insurance expiry (not now + 1 year)",
      ins is not None and ins["dueDate"] == EXPIRY,
      f"{ins.get('dueDate') if ins else None} vs expiry {EXPIRY} (now+1y = {add_months(TODAY, 12)})")
check("a collateral with NO captured insurance gets no invented insurance due date",
      not any(m.get("sourceRef") == f"COL:{bare_id}:INSURANCE" for m in reg),
      str([(m.get("sourceRef"), m.get("dueDate")) for m in reg]))
check("the uninsured collateral still gets its revaluation obligation (only the insurance date is withheld)",
      any(m.get("sourceRef") == f"COL:{bare_id}:VALUATION" for m in reg),
      str([m.get("sourceRef") for m in reg]))
st, trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
trail = trail if isinstance(trail, list) else []
check("the uninsured collateral is an audited gap (MER_INSURANCE_NOT_CAPTURED), not a silent skip",
      any(e.get("eventType") == "MER_INSURANCE_NOT_CAPTURED"
          and (e.get("detail") or {}).get("collateralId") == bare_id
          and (e.get("detail") or {}).get("outcome") == "NOT_CAPTURED" for e in trail),
      str([e.get("eventType") for e in trail][:25]))
review = next((m for m in reg if m.get("sourceRef") == "REVIEW:ANNUAL"), None)
cad_opened = opened["cadCase"]["createdAt"][:10]
check("the annual review is anchored on a RECORDED date (no sanction yet -> CAD case opening + 1 year)",
      review is not None
      and review["dueDate"] == add_months(datetime.date.fromisoformat(cad_opened), 12).isoformat(),
      f"{review.get('dueDate') if review else None} (CAD opened {cad_opened})")
st, trail = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
trail = trail if isinstance(trail, list) else []
built_ev = next((e for e in trail if e.get("eventType") == "MER_REGISTER_BUILT"), None)
check("MER_REGISTER_BUILT records the anchor each recurring date was computed from",
      built_ev is not None and (built_ev.get("detail") or {}).get("reviewAnchor") == "CAD_CASE_OPENED",
      str(built_ev.get("detail") if built_ev else None))

print(f"\n== Covenant + MER date fixes e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
