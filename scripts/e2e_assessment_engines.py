#!/usr/bin/env python3
"""
Facility assessment engines (roadmap Theme B1-B3) — risk-service /api/assessments.

One deterministic engine, driven by the governed ASSESSMENT_METHOD rule pack (config-service: validated by helix-common
AssessmentMethodSchema at draft (400) and again at sign-off (409); dual-signed like every pack). The pack selects one
method per facility (first rule whose facility types / segment / sector / amount band match):

  B1 working capital  TURNOVER (Nayak) · MPBF_I · MPBF_II (Tandon) · CASH_BUDGET · BANK_CASH_FLOW (the bank's formula hook)
  B2 trade / non-fund PACKING_CREDIT · BILL_DISCOUNTING · VENDOR_DEALER · LC · BG · SBLC
  B3 term / project   TERM_LOAN: DSCR per year (min / average), moratorium, DCCO / SCOD, balloon detection, schedule
                      options (equal / step-up / structured), product caps, stress side by side

Every run is a new version PINNED to the pack code + version it ran under; a re-run "of" a version resolves that pin,
never the active pack. A person other than the runner, holding assessment-confirm, confirms the assessment of record.

Sections:
  0. the route exists; the seeded packs are illustrative (IN-RBI and AE-CBUAE)
  1. the pack gate: an invalid ASSESSMENT_METHOD draft is 400 naming each problem; the suite's pack A is drafted and
     dual-signed (ACTIVE)
  2. refusals (deal R): unknown deal 404, no X-Actor 400, SIMULATED spread 409, unconfirmed spread 409, no confirmed
     projection 409 PROJECTIONS_REQUIRED — and nothing persisted
  3. deal M (rated + priced, then 13 facilities, a confirmed projection): v1 with the BG contracts left out is
     INPUTS_MISSING for that facility and cannot be confirmed (409 ASSESSMENT_INCOMPLETE)
  4. v2: every method against hand-verified figures (the arithmetic is written out below), selection by rule with the
     reason, the pin, the sources, audit.engine ASSESSMENT_RUN
  5. confirm: X-Actor 400, a SERVICE / an AI agent 403 by kind, no role 403, the runner 403 (maker != checker), the credit
     officer 200 (audit.human ASSESSMENT_CONFIRMED), twice 409, an earlier version 409; the case view quotes it
  6. pack change: pack B activated; v3 = re-run of v2 is PINNED to pack A and reproduces v2's figures exactly; v4 is
     fresh under pack B (WORKING_CAPITAL moves to MPBF_I, the turnover requirement moves); v2 is byte-identical; v4
     confirmed supersedes v2
  7. inputs moved (deal R): a re-posted / re-confirmed spread makes a version unconfirmable (409 ASSESSMENT_INPUTS_MOVED)
  8. the safety contract: deal M's rating, capital, pricing, spread and projection are byte-identical to before
  9. the IN-RBI line is put back on the seeded illustrative payload (a new dual-signed version)
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
TYPE = "ASSESSMENT_METHOD"
JUR = "IN-RBI"


def call(method, path, body=None, actor="analyst.user", timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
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
        print(f"== e2e_assessment_engines: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or json.dumps(b))
    return str(b)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def canon(o):
    return json.dumps(o, sort_keys=True)


def r2(x):
    return float(Decimal(repr(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def floor2(x):
    return float(Decimal(repr(x)).quantize(Decimal("0.01"), rounding=ROUND_DOWN)) if x > 0 else 0.0


def near(a, b, tol=0.005):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tol


# ------------------------------------------------------------------------------------------ fixtures

def seed_actor(key, display, roles, kind=None):
    payload = {"displayName": display, "roles": roles}
    if kind:
        payload["principalKind"] = kind
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": payload}, actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ACTOR_ROLE {key}")


def line(v, src=None):
    return {"value": v, "sourceDocument": src or f"assess_{SUF}.pdf", "sourcePage": "P7", "coordinates": "t1",
            "confidence": 0.97}


def period(label, vals, src=None):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {k: line(v, src) for k, v in vals.items()}}


# The latest period of deal M's spread (INR). Definitions of pack A over it:
#   TCA = CURRENT_ASSETS                        = 400,000,000
#   OCL = CURRENT_LIABILITIES - SHORT_TERM_DEBT = 350,000,000 - 200,000,000 = 150,000,000
#   NWC = CURRENT_ASSETS - CURRENT_LIABILITIES  = 400,000,000 - 350,000,000 =  50,000,000
#   TURNOVER = REVENUE                          = 800,000,000
FY25 = {"REVENUE": 800e6, "COGS": 560e6, "OPERATING_EXPENSES": 120e6, "DEPRECIATION": 20e6, "INTEREST_EXPENSE": 30e6,
        "TAX": 17.5e6, "TOTAL_ASSETS": 900e6, "CURRENT_ASSETS": 400e6, "CASH": 40e6, "CURRENT_LIABILITIES": 350e6,
        "SHORT_TERM_DEBT": 200e6, "LONG_TERM_DEBT": 150e6, "CURRENT_PORTION_LTD": 25e6, "NET_WORTH": 300e6, "CFO": 70e6}
FY24 = {"REVENUE": 720e6, "COGS": 510e6, "OPERATING_EXPENSES": 110e6, "DEPRECIATION": 18e6, "INTEREST_EXPENSE": 28e6,
        "TAX": 14e6, "TOTAL_ASSETS": 840e6, "CURRENT_ASSETS": 370e6, "CASH": 35e6, "CURRENT_LIABILITIES": 330e6,
        "SHORT_TERM_DEBT": 190e6, "LONG_TERM_DEBT": 160e6, "CURRENT_PORTION_LTD": 25e6, "NET_WORTH": 270e6, "CFO": 60e6}
SPREAD_M = {"periods": [period("FY2025", FY25), period("FY2024", FY24)]}

# Projection drivers (template proj-corp-v1): the projected lines are read BACK from the confirmed version, so the
# expected figures below hold whatever template resolves; with proj-corp-v1 year 1 is REVENUE 880,000,000, CFO
# 107,750,000, DEBT_SERVICE 70,000,000 (checked as a sanity line).
DRIVERS = {"revenue_growth": 0.10, "ebitda_margin": 0.15, "interest_rate": 0.10, "amortisation_pct": 0.10,
           "tax_rate": 0.25, "capex_pct_revenue": 0.05}


def pack_payload(tag, turnover_req=0.25, wc_mpbf_i=False):
    """The suite's own ASSESSMENT_METHOD payload (not the seed), so every figure below is known."""
    wc = ["CASH_CREDIT", "WORKING_CAPITAL", "OVERDRAFT", "REVOLVING_CREDIT"]
    sel = [
        {"id": "OD_CASH_BUDGET", "facilityTypes": ["OVERDRAFT"], "method": "CASH_BUDGET", "policyRef": f"{tag} OD-1"},
        {"id": "RC_BANK_FORMULA", "facilityTypes": ["REVOLVING_CREDIT"], "method": "BANK_CASH_FLOW",
         "policyRef": f"{tag} RC-1"},
        {"id": "WC_SEASONAL", "facilityTypes": wc, "sectors": ["SUGAR", "TEA"], "method": "CASH_BUDGET",
         "policyRef": f"{tag} M07-02 seasonal"},
        {"id": "WC_UP_TO_BAND", "facilityTypes": wc, "maxAmount": 50_000_000, "amountBasis": "FACILITY",
         "method": "TURNOVER", "policyRef": f"{tag} M07-01"},
        {"id": "WC_FROM_BAND", "facilityTypes": wc, "minAmount": 50_000_000, "amountBasis": "FACILITY",
         "method": "MPBF_II", "policyRef": f"{tag} M07-02"},
        {"id": "PC", "facilityTypes": ["PACKING_CREDIT"], "method": "PACKING_CREDIT", "policyRef": f"{tag} TR-1"},
        {"id": "BD", "facilityTypes": ["BILL_DISCOUNTING"], "method": "BILL_DISCOUNTING", "policyRef": f"{tag} TR-2"},
        {"id": "VD", "facilityTypes": ["VENDOR_FINANCE", "DEALER_FINANCE"], "method": "VENDOR_DEALER",
         "policyRef": f"{tag} SCF-1"},
        {"id": "LC", "facilityTypes": ["LETTER_OF_CREDIT", "LC"], "method": "LC", "policyRef": f"{tag} NF-1"},
        {"id": "BG", "facilityTypes": ["BANK_GUARANTEE", "BG"], "method": "BG", "policyRef": f"{tag} NF-2"},
        {"id": "SBLC", "facilityTypes": ["STANDBY_LC"], "method": "SBLC", "policyRef": f"{tag} NF-3"},
        {"id": "TERM", "facilityTypes": ["TERM_LOAN", "PROJECT_LOAN"], "method": "TERM_LOAN", "policyRef": f"{tag} TL-1"},
    ]
    if wc_mpbf_i:
        sel.insert(2, {"id": "WC_MPBF_I", "facilityTypes": ["WORKING_CAPITAL"], "method": "MPBF_I",
                       "policyRef": f"{tag} M07-03"})
    return {
        "illustrative": False, "currency": "INR", "policyRef": f"{tag} assessment policy (e2e)",
        "extraLines": ["INVENTORY", "BOOK_DEBTORS"], "absentMeansZero": ["SHORT_TERM_DEBT", "CURRENT_PORTION_LTD"],
        "definitions": {"TCA": "CURRENT_ASSETS", "OCL": "CURRENT_LIABILITIES - SHORT_TERM_DEBT",
                        "NWC": "CURRENT_ASSETS - CURRENT_LIABILITIES", "TURNOVER": "REVENUE"},
        "selection": sel,
        "methods": {
            "TURNOVER": {"turnoverBasis": "PROJECTION_Y1", "requirementOfTurnover": turnover_req,
                         "marginOfTurnover": 0.05, "deductActualNwc": True, "policyRef": f"{tag} Nayak"},
            "MPBF_I": {"basis": "LATEST_ACTUAL", "marginOnWcg": 0.25, "capAtActualNwc": True, "policyRef": f"{tag} Tandon I"},
            "MPBF_II": {"basis": "LATEST_ACTUAL", "marginOnCurrentAssets": 0.25, "capAtActualNwc": True,
                        "policyRef": f"{tag} Tandon II"},
            "CASH_BUDGET": {"margin": 0.10, "minimumPeriods": 4, "policyRef": f"{tag} cash budget"},
            "BANK_CASH_FLOW": {"variables": {"CYCLE_DAYS": 90},
                               "steps": [{"key": "CASH_COSTS", "label": "Cash operating costs",
                                          "formula": "COGS + OPERATING_EXPENSES"},
                                         {"key": "CYCLE_NEED", "label": "Operating-cycle need",
                                          "formula": "CASH_COSTS * CYCLE_DAYS / 365"}],
                               "limitFormula": "MAX(0, CYCLE_NEED - NWC)", "policyRef": f"{tag} bank formula"},
            "PACKING_CREDIT": {"margin": 0.10, "maxCycleDays": 180, "policyRef": f"{tag} PCFC"},
            "BILL_DISCOUNTING": {"margin": 0.10, "maxUsanceDays": 90, "policyRef": f"{tag} BD"},
            "VENDOR_DEALER": {"margin": 0.0, "maxCreditDays": 90, "perCounterpartyCap": 10_000_000,
                              "programmeCapOfAnchorTurnover": 0.25, "policyRef": f"{tag} SCF"},
            "LC": {"cashMargin": 0.15, "maxUsanceDays": 180, "policyRef": f"{tag} LC"},
            "BG": {"bgPctByType": {"PERFORMANCE": 0.10, "FINANCIAL": 1.0, "ADVANCE_PAYMENT": 1.0, "BID": 0.02},
                   "cashMarginByType": {"PERFORMANCE": 0.10, "FINANCIAL": 0.25, "ADVANCE_PAYMENT": 0.10, "BID": 0.0},
                   "policyRef": f"{tag} BG"},
            "SBLC": {"interestCover": 0.10, "cashMargin": 0.10, "policyRef": f"{tag} SBLC"},
            "TERM_LOAN": {"cfadsFormula": "CFO", "existingDebtServiceFormula": "DEBT_SERVICE", "revenueLine": "REVENUE",
                          "ebitdaLine": "EBITDA", "minDscr": 1.20, "minAverageDscr": 1.30,
                          "interestDuringMoratorium": "SERVICED", "balloonDetectionMultiple": 1.5,
                          "maxDebtShareOfProjectCost": 0.75, "maxMoratoriumAfterDccoMonths": 6,
                          "maxDccoDeferralMonths": 24,
                          "productCaps": {"TERM_LOAN": {"maxTenorMonths": 120, "maxMoratoriumMonths": 24,
                                                        "maxStepUp": 0.15, "maxBalloonShare": 0.25},
                                          "PROJECT_LOAN": {"maxTenorMonths": 240, "maxMoratoriumMonths": 36,
                                                           "maxStepUp": 0.20, "maxBalloonShare": 0.30}},
                          "stressScenarios": [
                              {"code": "REVENUE_MINUS_10", "label": "Revenue -10%", "revenueShock": -0.10},
                              {"code": "RATE_PLUS_100BP", "label": "Rate +100 bp", "rateShock": 0.01}],
                          "policyRef": f"{tag} DSCR"},
        },
    }


def draft_and_activate(payload, code, author="policy.officer"):
    st, p = call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": TYPE, "code": code,
                                                   "payload": payload, "rationale": "e2e assessment engines"},
                 actor=author)
    p = must(st, p, f"draft {code}")
    must(*call("POST", f"/config/api/rulepacks/{p['id']}/signoff?control=policy", actor="policy.betty"),
         f"policy sign-off {code}")
    st, p2 = call("POST", f"/config/api/rulepacks/{p['id']}/signoff?control=model-risk", actor="modelrisk.carol")
    p2 = must(st, p2, f"model-risk sign-off {code}")
    return p2


def new_deal(tag, facility_type, amount, tenor, rate_and_price=False, kyc=True):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Assess {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"AS{tag}{SUF}",
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    if kyc:
        call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
             {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
             actor="rm.user")
        call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": facility_type,
        "requestedAmount": amount, "currency": "INR", "tenorMonths": tenor, "purpose": f"Assessment {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    return must(st, a, f"application {tag}")["reference"]


def spread(ref, body, actor="analyst.user"):
    return call("POST", f"/origination/api/applications/{q(ref)}/spread", body, actor=actor)


def confirm_spread(ref, actor="credit.officer"):
    return call("POST", f"/origination/api/applications/{q(ref)}/spread/confirm", actor=actor)


def run(ref, body=None, actor="analyst.user"):
    return call("POST", f"/risk/api/assessments/{q(ref)}/run", body if body is not None else {}, actor=actor)


def confirm(ref, version, actor):
    return call("POST", f"/risk/api/assessments/{q(ref)}/versions/{version}/confirm", actor=actor)


def history(ref):
    st, rows = call("GET", f"/risk/api/assessments/{q(ref)}")
    return rows if st == 200 and isinstance(rows, list) else []


def fac(a, ref):
    for f in (a.get("result") or {}).get("facilities") or []:
        if f.get("facilityRef") == ref:
            return f
    return {}


def step(f, key):
    for s in f.get("workings") or []:
        if s.get("key") == key:
            return s.get("value")
    return None


def audit(svc, ref, event):
    st, rows = call("GET", f"/{svc}/api/audit/subject?type=Application&id={q(ref)}")
    rows = rows if st == 200 and isinstance(rows, list) else []
    return [e for e in rows if e.get("eventType") == event]


def safety_snapshot(ref):
    """The authoritative rating / capital / pricing, the spread of record and the projection chain, as read."""
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    st2, r = call("GET", f"/risk/api/risk/{q(ref)}/rating")
    st3, an = call("GET", f"/origination/api/applications/{q(ref)}/analysis")
    st4, sv = call("GET", f"/origination/api/applications/{q(ref)}/spread/versions")
    st5, pv = call("GET", f"/risk/api/risk/{q(ref)}/projection/versions")
    s = s if isinstance(s, dict) else {}
    return {"rating": s.get("rating"), "capital": s.get("capital"), "pricing": s.get("pricing"),
            "ratingRead": r if st2 == 200 else st2, "analysis": an if st3 == 200 else st3,
            "spreadVersions": sv if st4 == 200 else st4, "projectionVersions": pv if st5 == 200 else st5}


def equal_schedule(p, tenor, moratorium, rate):
    """The engine's EQUAL schedule re-derived by hand: monthly interest on the opening balance, principal p / R per
    repayment month, interest serviced during the moratorium. Returns per loan year (principal, interest)."""
    r = tenor - moratorium
    years = (tenor + 11) // 12
    principal, interest = [0.0] * years, [0.0] * years
    bal = p
    for m in range(1, tenor + 1):
        y = (m - 1) // 12
        interest[y] += bal * rate / 12
        if m > moratorium:
            principal[y] += p / r
            bal -= p / r
    return [r2(x) for x in principal], [r2(x) for x in interest]


def main():
    print("== 0. The route, and the seeded packs ==")
    st, rows = call("GET", f"/risk/api/assessments/HLX-ASSESS-NONE-{SUF}")
    check("GET /risk/api/assessments/{ref} is a route (200, an empty chain for an unknown ref)",
          st == 200 and rows == [], f"{st} {rows}")
    for jur, code, ccy in ((JUR, "rbi_assessment_methods_illustrative", "INR"),
                           ("AE-CBUAE", "cbuae_assessment_methods_illustrative", "AED")):
        st, hist = call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type={TYPE}")
        seeded = [p for p in (hist if isinstance(hist, list) else []) if p.get("code") == code]
        check(f"{jur}: the seeded {code} is marked illustrative: true, in {ccy}, dual-signed",
              len(seeded) == 1 and seeded[0]["payload"].get("illustrative") is True
              and seeded[0]["payload"].get("currency") == ccy and seeded[0].get("policySignedOffBy")
              and seeded[0].get("modelRiskSignedOffBy"), seeded)
    seed_payload = next((p["payload"] for p in (call("GET", f"/config/api/rulepacks/history?jurisdiction={JUR}"
                                                              f"&type={TYPE}")[1] or [])
                         if p.get("code") == "rbi_assessment_methods_illustrative"), None)

    print("\n== 1. The pack gate (draft 400, listing every problem) and pack A ==")
    bad = pack_payload("BAD")
    bad["methods"]["TURNOVER"]["marginOfTurnover"] = 0.30
    bad["methods"]["MAGIC"] = {"policyRef": "x"}
    bad["definitions"]["TCA"] = "CURRENT_ASSETZ"
    del bad["selection"][0]["policyRef"]
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": TYPE, "code": f"e2e_assess_bad_{SUF}",
                                                   "payload": bad}, actor="policy.officer")
    m = msg(b)
    check("an invalid ASSESSMENT_METHOD draft is 400 'ASSESSMENT_METHOD draft refused'", st == 400
          and "ASSESSMENT_METHOD draft refused" in m, f"{st} {m}")
    for needle in ("marginOfTurnover must be below requirementOfTurnover", "methods.MAGIC is not a known method",
                   "definitions.TCA names 'CURRENT_ASSETZ'", "selection[0].policyRef is required"):
        check(f"  ... naming: {needle}", needle in m, m)
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": TYPE, "payload": pack_payload("X")},
                 actor=None)
    check("a draft without X-Actor is 400", st == 400, f"{st} {b}")
    pack_a = draft_and_activate(pack_payload("PACK-A"), f"e2e_assess_a_{SUF}")
    check("pack A is ACTIVE after policy + model-risk sign-off", pack_a.get("active") is True, pack_a)

    seed_actor(f"assess.dual.{SUF}", "Analyst + credit officer (e2e)", ["ANALYST", "CREDIT_OFFICER"])
    seed_actor(f"assess.agent.{SUF}", "Assessment agent (e2e)", ["AI_AGENT", "CREDIT_OFFICER"])
    seed_actor(f"assess.svc.{SUF}", "Assessment integration (e2e)", ["CREDIT_OFFICER"], kind="SERVICE")
    DUAL, AGENT, SVC = f"assess.dual.{SUF}", f"assess.agent.{SUF}", f"assess.svc.{SUF}"

    print("\n== 2. Refusals (deal R) — nothing is persisted ==")
    ref_r = new_deal("R", "CASH_CREDIT", 10_000_000, 12, kyc=False)
    st, b = run(f"HLX-NO-SUCH-{SUF}")
    check("an unknown deal is 404 (origination's own answer)", st == 404, f"{st} {b}")
    st, b = run(ref_r, actor=None)
    check("a run without X-Actor is 400", st == 400 and "X-Actor" in msg(b), f"{st} {b}")
    must(*spread(ref_r, {"periods": [period("FY2025", FY25, src="SIMULATED")]}), "simulated spread R")
    st, b = run(ref_r)
    check("a spread with SIMULATED cells is 409 SIMULATED_SPREAD", st == 409 and "SIMULATED_SPREAD" in msg(b), f"{st} {b}")
    must(*spread(ref_r, {"periods": [period("FY2025", FY25)]}), "real spread R")
    st, b = run(ref_r)
    check("an unconfirmed spread is 409 SPREAD_NOT_CONFIRMED", st == 409 and "SPREAD_NOT_CONFIRMED" in msg(b), f"{st} {b}")
    must(*confirm_spread(ref_r), "confirm spread R")
    st, b = run(ref_r)
    check("a facility whose method reads a projection, with none confirmed, is 409 PROJECTIONS_REQUIRED naming it",
          st == 409 and "PROJECTIONS_REQUIRED" in msg(b) and "TURNOVER" in msg(b), f"{st} {b}")
    check("no refused run persisted a version", history(ref_r) == [], history(ref_r))
    st, pvw = call("GET", f"/risk/api/assessments/{q(ref_r)}/preview")
    check("the preview states the refusal before the click (selection only, no figure)",
          st == 200 and any("PROJECTIONS_REQUIRED" in x for x in pvw.get("refusals", []))
          and pvw["facilities"][0]["method"] == "TURNOVER", pvw)

    print("\n== 3. Deal M: rated, priced, 13 facilities, a confirmed projection; v1 is INPUTS_MISSING ==")
    ref = new_deal("M", "TERM_LOAN", 72_000_000, 48)
    must(*spread(ref, SPREAD_M), "spread M")
    must(*confirm_spread(ref), "confirm spread M")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate M")
    st, sa = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
    who = {"RM_HEAD": "rm.head", "CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee"}.get(
        str((sa or {}).get("requiredAuthority")), "cro")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=who), "rating confirm M")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing M")
    adds = [("CASH_CREDIT", 40e6, 12), ("WORKING_CAPITAL", 180e6, 12), ("OVERDRAFT", 15e6, 12),
            ("REVOLVING_CREDIT", 20e6, 12), ("PACKING_CREDIT", 30e6, 12), ("BILL_DISCOUNTING", 25e6, 12),
            ("DEALER_FINANCE", 30e6, 12), ("LETTER_OF_CREDIT", 50e6, 12), ("BANK_GUARANTEE", 40e6, 24),
            ("STANDBY_LC", 20e6, 12), ("PROJECT_LOAN", 50e6, 84), ("DERIVATIVE_LINE", 10e6, 12)]
    for t, amt, ten in adds:
        must(*call("POST", f"/origination/api/applications/{ref}/facilities",
                   {"facilityType": t, "amount": amt, "currency": "INR", "tenorMonths": ten}, actor="rm.user"),
             f"add facility {t}")
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities M")
    F = {}
    for f in facs:
        F.setdefault(f["facilityType"], f["reference"])
    check("deal M carries 13 facilities (the primary TERM_LOAN + 12 added)", len(facs) == 13, len(facs))
    st, view = call("GET", f"/risk/api/risk/{ref}/projection")
    view = must(st, view, "projection view M")
    known = {d.get("key") for d in (view.get("drivers") or []) if isinstance(d, dict)}
    drivers = {k: v for k, v in DRIVERS.items() if k in known}   # only the resolved template's own drivers
    must(*call("POST", f"/risk/api/risk/{ref}/projection/drivers", {"drivers": drivers}, actor="analyst.user"),
         "projection drivers M")
    must(*call("POST", f"/risk/api/risk/{ref}/projection/confirm", actor="credit.officer"), "projection confirm M")
    st, chain = call("GET", f"/risk/api/risk/{ref}/projection/versions")
    chain = must(st, chain, "projection versions M")
    pver = next(v for v in chain["versions"] if v["versionNo"] == chain["currentVersionNo"])
    check("the projection is CONFIRMED (a version of the chain)", pver["status"] == "CONFIRMED", pver)
    Y = [y["values"] for y in sorted(pver["years"], key=lambda y: y["year"])]
    if pver.get("templateKey") == "proj-corp-v1":
        check("sanity: proj-corp-v1 year 1 is REVENUE 880,000,000 · CFO 107,750,000 · DEBT_SERVICE 70,000,000",
              near(Y[0]["REVENUE"], 880e6) and near(Y[0]["CFO"], 107.75e6) and near(Y[0]["DEBT_SERVICE"], 70e6), Y[0])
    SNAP = safety_snapshot(ref)
    check("deal M has a rating, a capital row and a pricing of record to protect (the safety contract is not vacuous)",
          (SNAP["rating"] or {}).get("finalGrade") and (SNAP["pricing"] or {}).get("recommendedRate") is not None
          and SNAP["capital"] is not None, {k: bool(SNAP[k]) for k in ("rating", "capital", "pricing")})

    params = {
        F["TERM_LOAN"]: {"moratoriumMonths": 12, "repaymentOption": "EQUAL", "interestRate": 0.12, "stepUp": 0.10,
                         "structuredSchedule": [0.2, 0.3, 0.5], "projectCost": 120e6, "loanStartDate": "2026-12-01",
                         "dcco": "2027-06-30", "scod": "2027-03-31"},
        F["OVERDRAFT"]: {"openingCash": 2e6, "cashBudget": [
            {"period": "Q1", "receipts": 30e6, "payments": 40e6}, {"period": "Q2", "receipts": 25e6, "payments": 35e6},
            {"period": "Q3", "receipts": 50e6, "payments": 30e6}, {"period": "Q4", "receipts": 40e6, "payments": 38e6}]},
        F["PACKING_CREDIT"]: {"annualExportTurnover": 146e6, "cycleDays": 90, "exportOrderBook": 40e6},
        F["BILL_DISCOUNTING"]: {"annualCreditSales": 109.5e6, "receivableDays": 120},
        F["DEALER_FINANCE"]: {"programme": [{"name": "D1", "annualOfftake": 73e6, "creditDays": 60},
                                            {"name": "D2", "annualOfftake": 36.5e6, "creditDays": 120},
                                            {"name": "D3", "annualOfftake": 18.25e6, "creditDays": 30}]},
        F["LETTER_OF_CREDIT"]: {"annualPurchases": 182.5e6, "leadTimeDays": 30, "usanceDays": 60},
        F["STANDBY_LC"]: {"obligations": [{"reference": "O1", "amount": 15e6}, {"reference": "O2", "amount": 3e6}]},
        F["PROJECT_LOAN"]: {"moratoriumMonths": 40, "repaymentOption": "BALLOON", "balloonShare": 0.40,
                            "interestRate": 0.11, "loanStartDate": "2026-12-01", "dcco": "2027-12-31",
                            "revisedDcco": "2030-06-30"},
    }
    bg_contracts = {"contracts": [
        {"reference": "C1", "contractValue": 200e6, "bgType": "PERFORMANCE"},
        {"reference": "C2", "contractValue": 15e6, "bgType": "ADVANCE_PAYMENT"},
        {"reference": "C3", "contractValue": 50e6, "bgType": "BID"},
        {"reference": "C4", "contractValue": 4e6, "bgType": "FINANCIAL", "bgPct": 0.5}]}
    st, v1 = run(ref, {"facilities": params, "note": "v1 without the BG contracts"}, actor=DUAL)
    v1 = must(st, v1, "run v1")
    bgv1 = fac(v1, F["BANK_GUARANTEE"])
    check("v1: the BG facility is INPUTS_MISSING naming 'contracts' — never assessed at 0",
          bgv1.get("status") == "INPUTS_MISSING" and bgv1.get("assessedLimit") is None
          and any("contracts" in x for x in bgv1.get("missingInputs") or []), bgv1)
    check("v1 is DRAFT, version 1, complete: false", v1["versionNo"] == 1 and v1["status"] == "DRAFT"
          and v1["complete"] is False, {k: v1.get(k) for k in ("versionNo", "status", "complete")})
    st, b = confirm(ref, 1, "credit.officer")
    check("confirming an incomplete version is 409 ASSESSMENT_INCOMPLETE naming the facility",
          st == 409 and "ASSESSMENT_INCOMPLETE" in msg(b) and F["BANK_GUARANTEE"] in msg(b), f"{st} {b}")

    print("\n== 4. v2: every method against hand-verified figures ==")
    params[F["BANK_GUARANTEE"]] = bg_contracts
    st, v2 = run(ref, {"facilities": params, "note": "v2 complete"}, actor=DUAL)
    v2 = must(st, v2, "run v2")
    check("v2: version 2, DRAFT, complete, pinned to pack A (code + version), resolution ACTIVE",
          v2["versionNo"] == 2 and v2["status"] == "DRAFT" and v2["complete"] is True
          and v2["packCode"] == pack_a["code"] and v2["packVersion"] == pack_a["version"]
          and v2["packResolution"] == "ACTIVE" and v2["packIllustrative"] is False,
          {k: v2.get(k) for k in ("versionNo", "status", "complete", "packCode", "packVersion", "packResolution")})
    check("v2 reads spread version (the confirmed one) and the confirmed projection version; money SINGLE_CURRENCY INR",
          v2["spreadVersionNo"] >= 1 and v2["projectionVersionNo"] == pver["versionNo"] and v2["currency"] == "INR"
          and v2["moneyBasis"] == "SINGLE_CURRENCY" and v2["inputs"]["spread"]["values"]["REVENUE"] == 800e6,
          {k: v2.get(k) for k in ("spreadVersionNo", "projectionVersionNo", "currency", "moneyBasis")})
    check("v2's inputs name every facility by id with its source, and the pack payload pinned",
          len(v2["inputs"]["facilities"]) == 13 and all(f.get("id") and f.get("source") for f in v2["inputs"]["facilities"])
          and v2["inputs"]["pack"]["code"] == pack_a["code"] and v2["inputs"]["pack"]["payload"]["currency"] == "INR",
          v2["inputs"]["pack"].get("code"))
    T = Y[0]["REVENUE"]

    # ---- TURNOVER (CASH_CREDIT 40,000,000: below the 50,000,000 band -> rule WC_UP_TO_BAND)
    #   A = T x 0.25 ; B = T x 0.05 ; C = MAX(B, NWC 50,000,000) ; limit = A - C
    #   with T = 880,000,000: A 220,000,000, B 44,000,000, C 50,000,000 -> 170,000,000
    cc = fac(v2, F["CASH_CREDIT"])
    a_, b_ = r2(T * 0.25), r2(T * 0.05)
    exp_cc = r2(max(0, a_ - max(b_, 50e6)))
    check(f"TURNOVER: CASH_CREDIT selected by rule WC_UP_TO_BAND; limit = 0.25T - max(0.05T, NWC) = {exp_cc:,.2f}",
          cc.get("method") == "TURNOVER" and cc["selection"]["ruleId"] == "WC_UP_TO_BAND"
          and near(cc.get("assessedLimit"), exp_cc) and near(step(cc, "A"), a_) and near(step(cc, "C"), max(b_, 50e6)),
          cc.get("workings"))
    check("  ... T is the projection's year-1 REVENUE, sourced 'PROJECTION v<n> · year 1'; NWC from the spread",
          any(i["key"] == "TURNOVER" and "PROJECTION v" in i["source"] for i in cc["inputs"])
          and any(i["key"] == "NWC" and "SPREAD v" in i["source"] and near(i["value"], 50e6) for i in cc["inputs"]),
          cc["inputs"])
    check("  ... variance = assessed - requested", near(cc.get("variance"), exp_cc - 40e6), cc.get("variance"))

    # ---- MPBF_II (WORKING_CAPITAL 180,000,000: from the band up -> WC_FROM_BAND)
    #   WCG = 400 - 150 = 250 ; margin = 0.25 x TCA 400 = 100 ; item7 = 150 ; item8 = WCG - NWC = 200 ; MPBF = 150 (M)
    wc = fac(v2, F["WORKING_CAPITAL"])
    check("MPBF_II: WORKING_CAPITAL by WC_FROM_BAND; WCG 250M, margin 100M, item7 150M, item8 200M -> 150,000,000",
          wc.get("method") == "MPBF_II" and wc["selection"]["ruleId"] == "WC_FROM_BAND"
          and near(step(wc, "WCG"), 250e6) and near(step(wc, "MARGIN"), 100e6) and near(step(wc, "ITEM_7"), 150e6)
          and near(step(wc, "ITEM_8"), 200e6) and near(wc.get("assessedLimit"), 150e6), wc.get("workings"))
    check("  ... the reason names the band, and the rule it skipped says why",
          "at or above 50,000,000.00 INR" in wc["selection"]["reason"]
          and any("WC_UP_TO_BAND" in x and "is not below" in x for x in wc["selection"]["rulesNotMatched"]), wc["selection"])

    # ---- CASH_BUDGET (OVERDRAFT): opening 2M; net -10, -10, +20, +2 -> cum -8, -18, +2, +4 ; peak deficit 18M (Q2)
    #   limit = 18,000,000 x (1 - 0.10) = 16,200,000
    od = fac(v2, F["OVERDRAFT"])
    check("CASH_BUDGET: OVERDRAFT; cumulative -8M, -18M, +2M, +4M; peak deficit 18M; limit 18M x 0.9 = 16,200,000",
          od.get("method") == "CASH_BUDGET" and near(step(od, "CUM_1"), -8e6) and near(step(od, "CUM_2"), -18e6)
          and near(step(od, "CUM_4"), 4e6) and near(step(od, "PEAK_DEFICIT"), 18e6) and near(od.get("assessedLimit"), 16.2e6),
          od.get("workings"))

    # ---- BANK_CASH_FLOW (REVOLVING_CREDIT): CASH_COSTS = 560 + 120 = 680M ; CYCLE_NEED = r2(680M x 90 / 365)
    #   = 167,671,232.88 ; limit = MAX(0, CYCLE_NEED - NWC 50M) = 117,671,232.88
    rc = fac(v2, F["REVOLVING_CREDIT"])
    need = r2(680e6 * 90 / 365)
    check(f"BANK_CASH_FLOW: the pack's own steps; CASH_COSTS 680M, CYCLE_NEED {need:,.2f}, limit {need - 50e6:,.2f}",
          rc.get("method") == "BANK_CASH_FLOW" and near(step(rc, "CASH_COSTS"), 680e6) and near(step(rc, "CYCLE_NEED"), need)
          and near(rc.get("assessedLimit"), r2(need - 50e6)), rc.get("workings"))

    # ---- PACKING_CREDIT: requirement = 146M x 90 / 365 = 36M ; x 0.9 = 32.4M ; order cap 40M x 0.9 = 36M -> 32.4M
    pc = fac(v2, F["PACKING_CREDIT"])
    check("PACKING_CREDIT: 146M x 90/365 = 36M, less 10% = 32.4M, order cap 36M -> 32,400,000",
          pc.get("method") == "PACKING_CREDIT" and near(step(pc, "REQUIREMENT"), 36e6) and near(step(pc, "ORDER_CAP"), 36e6)
          and near(pc.get("assessedLimit"), 32.4e6), pc.get("workings"))

    # ---- BILL_DISCOUNTING: 120 days capped at 90 ; 109.5M x 90 / 365 = 27M ; x 0.9 = 24.3M
    bd = fac(v2, F["BILL_DISCOUNTING"])
    check("BILL_DISCOUNTING: 120 days capped at 90 (warned); 109.5M x 90/365 = 27M; less 10% = 24,300,000",
          bd.get("method") == "BILL_DISCOUNTING" and step(bd, "USANCE") == 90 and near(step(bd, "REQUIREMENT"), 27e6)
          and near(bd.get("assessedLimit"), 24.3e6) and any(w["code"] == "CYCLE_CAPPED" for w in bd.get("warnings") or []),
          bd.get("workings"))

    # ---- VENDOR_DEALER (DEALER_FINANCE): D1 73M x 60/365 = 12M -> cap 10M ; D2 36.5M x 90/365 (120 capped) = 9M ;
    #   D3 18.25M x 30/365 = 1.5M ; programme 20.5M ; anchor cap 0.25 x 800M = 200M -> 20,500,000
    df = fac(v2, F["DEALER_FINANCE"])
    check("VENDOR_DEALER: D1 12M capped at 10M, D2 9M (days capped), D3 1.5M; programme 20.5M; anchor cap 200M",
          df.get("method") == "VENDOR_DEALER" and near(step(df, "NEED_1"), 12e6) and near(step(df, "LIMIT_1"), 10e6)
          and near(step(df, "LIMIT_2"), 9e6) and near(step(df, "LIMIT_3"), 1.5e6) and near(step(df, "ANCHOR_CAP"), 200e6)
          and near(df.get("assessedLimit"), 20.5e6), df.get("workings"))

    # ---- LC: cycle 30 + 60 = 90 days ; 182.5M x 90 / 365 = 45M ; cash margin 15% = 6.75M (reported, not deducted)
    lc = fac(v2, F["LETTER_OF_CREDIT"])
    check("LC: cycle 90 days; 182.5M x 90/365 = 45,000,000; cash margin 6,750,000 reported, not deducted",
          lc.get("method") == "LC" and step(lc, "CYCLE") == 90 and near(lc.get("assessedLimit"), 45e6)
          and near(lc.get("cashMargin"), 6.75e6), lc.get("workings"))

    # ---- BG: C1 200M x 10% = 20M (margin 2M) ; C2 15M x 100% = 15M (1.5M) ; C3 50M x 2% = 1M (0) ;
    #   C4 4M x the contract's stated 50% = 2M (25% -> 0.5M) ; limit 38M ; cash margin 4M
    bg = fac(v2, F["BANK_GUARANTEE"])
    check("BG: 20M + 15M + 1M + 2M (C4 at its stated 50%) = 38,000,000; cash margin 2 + 1.5 + 0 + 0.5 = 4,000,000",
          bg.get("method") == "BG" and near(step(bg, "BG_1"), 20e6) and near(step(bg, "BG_4"), 2e6)
          and near(bg.get("assessedLimit"), 38e6) and near(bg.get("cashMargin"), 4e6)
          and any("RUN_REQUEST" in i["source"] for i in bg["inputs"] if i["key"] == "contracts.C4.bgPct"), bg.get("workings"))

    # ---- SBLC: (15M + 3M) x 1.10 = 19.8M ; cash margin 10% = 1.98M
    sb = fac(v2, F["STANDBY_LC"])
    check("SBLC: 15M x 1.10 + 3M x 1.10 = 19,800,000; cash margin 1,980,000",
          sb.get("method") == "SBLC" and near(sb.get("assessedLimit"), 19.8e6) and near(sb.get("cashMargin"), 1.98e6),
          sb.get("workings"))

    # ---- TERM_LOAN (primary, 72M, 48 months, moratorium 12, EQUAL, 12% p.a.): R = 36, principal 2M a month.
    #   Year 1 (moratorium): interest 72M x 1% x 12 = 8.64M. Year 2: balances 72, 70, ... 50 (sum 732M) -> 7.32M +
    #   principal 24M = 31.32M. Year 3: 48 ... 26 (sum 444M) -> 4.44M + 24M. Year 4: 24 ... 2 (sum 156M) -> 1.56M + 24M.
    #   DSCR_k = CFO_k / (DEBT_SERVICE_k + DS_k) ; capacity = MIN_k (CFO_k / 1.20 - DEBT_SERVICE_k) / (DS_k / 72M).
    tl = fac(v2, F["TERM_LOAN"])
    pr, it = equal_schedule(72e6, 48, 12, 0.12)
    check("TERM_LOAN schedule: interest 8.64M / 7.32M / 4.44M / 1.56M, principal 0 / 24M / 24M / 24M (by hand)",
          it == [8.64e6, 7.32e6, 4.44e6, 1.56e6] and pr == [0.0, 24e6, 24e6, 24e6]
          and [y["interest"] for y in tl.get("schedule", [])] == it and [y["principal"] for y in tl.get("schedule", [])] == pr,
          tl.get("schedule"))
    ds = [r2(p + i) for p, i in zip(pr, it)]
    dscr = [Y[k]["CFO"] / (Y[k]["DEBT_SERVICE"] + ds[k]) for k in range(4)]
    cap = floor2(min((Y[k]["CFO"] / 1.20 - Y[k]["DEBT_SERVICE"]) / (ds[k] / 72e6) for k in range(4)))
    cap = min(cap, 120e6 * 0.75)
    check("TERM_LOAN DSCR per year = CFO / (existing + new debt service), min and average (4 dp)",
          all(near(tl["schedule"][k]["dscr"], dscr[k], 1e-4) for k in range(4))
          and near(tl["dscr"]["min"], min(dscr), 1e-4) and near(tl["dscr"]["average"], sum(dscr) / 4, 1e-4), tl.get("dscr"))
    if pver.get("templateKey") == "proj-corp-v1":
        check("  ... with proj-corp-v1: DSCR 1.3702 / 1.2381 / 1.4902 / 1.8037, min 1.2381 (year 2)",
              [round(d, 4) for d in dscr] == [1.3702, 1.2381, 1.4902, 1.8037] and tl["dscr"]["minYear"] == 2, dscr)
    check(f"TERM_LOAN assessed limit = debt capacity {cap:,.2f} (rounded down; project-cost cap 90M not binding)",
          near(tl.get("assessedLimit"), cap, 0.011) and near(step(tl, "COST_CAP"), 90e6), tl.get("assessedLimit"))
    rev = next((s for s in tl.get("stress", []) if s["code"] == "REVENUE_MINUS_10"), {})
    rev_y2 = (Y[1]["CFO"] - 0.10 * Y[1]["EBITDA"]) / (Y[1]["DEBT_SERVICE"] + ds[1])
    check("stress REVENUE_MINUS_10 side by side: CFADS' = CFO - 10% x EBITDA; year-2 DSCR by hand",
          rev.get("state") == "STATED" and near(rev["dscrByYear"][1], rev_y2, 1e-4)
          and tl["stress"][0]["code"] == "BASE", rev)
    rate = next((s for s in tl.get("stress", []) if s["code"] == "RATE_PLUS_100BP"), {})
    check("stress RATE_PLUS_100BP: year-1 DSCR = CFO / (DEBT_SERVICE + 72M x 13%)",
          near(rate.get("dscrByYear", [None])[0], Y[0]["CFO"] / (Y[0]["DEBT_SERVICE"] + 72e6 * 0.13), 1e-4), rate)
    opts = {o["option"]: o for o in tl.get("scheduleOptions", [])}
    check("schedule options side by side: EQUAL (selected), STEP_UP, STRUCTURED; STRUCTURED's 50% final year is a balloon",
          opts.get("EQUAL", {}).get("selected") is True and "STEP_UP" in opts
          and opts.get("STRUCTURED", {}).get("balloon") is True and near(opts["STRUCTURED"]["finalYearShare"], 0.5, 1e-4),
          list(opts))
    check("TERM_LOAN: no breach on the primary (DCCO 2027-06-30 covered; repayment starts 2027-12-01)",
          tl.get("breaches") == [] and step(tl, "REPAYMENT_START") == "2027-12-01", tl.get("breaches"))

    # ---- PROJECT_LOAN (84 months, moratorium 40 > cap 36, balloon 40% > cap 30%, DCCO deferred 29 months > 24,
    #   repayment from 2030-04-01 before the revised DCCO 2030-06-30, the projection covers 5 of 7 years).
    #   Final repayment year share: R = 44 months -> blocks 12, 12, 12, 8 ; 0.6 x 8/44 + 0.40 = 0.5091
    pl = fac(v2, F["PROJECT_LOAN"])
    codes = {b["code"] for b in pl.get("breaches") or []}
    check("PROJECT_LOAN breaches: MORATORIUM_ABOVE_CAP, BALLOON_ABOVE_CAP, DCCO_DEFERRAL_ABOVE_CAP, REPAYMENT_BEFORE_DCCO, "
          "PROJECTION_HORIZON_SHORT", {"MORATORIUM_ABOVE_CAP", "BALLOON_ABOVE_CAP", "DCCO_DEFERRAL_ABOVE_CAP",
                                      "REPAYMENT_BEFORE_DCCO", "PROJECTION_HORIZON_SHORT"} <= codes, codes)
    check("  ... balloon detected, final-year share 0.6 x 8/44 + 0.40 = 0.5091; DCCO deferral 29 months",
          pl.get("balloon", {}).get("detected") is True and near(pl["balloon"]["finalYearShare"], 0.5091, 1e-4)
          and step(pl, "DCCO_DEFERRAL") == 29, pl.get("balloon"))

    dl = fac(v2, F["DERIVATIVE_LINE"])
    check("DERIVATIVE_LINE: NO_METHOD (no rule), no limit, left out of the totals — never 0",
          dl.get("status") == "NO_METHOD" and dl.get("assessedLimit") is None, dl)
    assessed = [f for f in v2["result"]["facilities"] if f["status"] == "ASSESSED"]
    tot = r2(sum(f["assessedLimit"] for f in assessed))
    check(f"totals: 12 assessed, total assessed = Σ assessed limits ({tot:,.2f}), basis SINGLE_CURRENCY",
          len(assessed) == 12 and near(v2["totalAssessed"], tot, 0.02) and v2["result"]["totals"]["basis"] == "SINGLE_CURRENCY",
          v2["result"]["totals"])
    check("every working step declares its unit; the result says deterministic, no model call",
          all(s.get("unit") for f in assessed for s in f["workings"]) and v2["result"]["deterministic"] is True
          and v2["result"]["modelCall"] is False, "units")
    runs = audit("risk", ref, "ASSESSMENT_RUN")
    check("audit.engine ASSESSMENT_RUN (SYSTEM) per run, naming the runner and the pinned pack",
          len(runs) >= 2 and all(e.get("actorType") == "SYSTEM" for e in runs)
          and any((e.get("detail") or {}).get("versionNo") == 2 and (e.get("detail") or {}).get("runBy") == DUAL
                  and (e.get("detail") or {}).get("packCode") == pack_a["code"] for e in runs), runs[:2])

    print("\n== 5. Confirm: a second person holding assessment-confirm ==")
    st, b = confirm(ref, 2, None)
    check("confirm without X-Actor is 400", st == 400, f"{st} {b}")
    st, b = confirm(ref, 2, "system.assessment")
    check("a SERVICE principal (name rule) is 403 forbiddenAutonomy", st == 403 and "SERVICE" in msg(b), f"{st} {b}")
    st, b = confirm(ref, 2, SVC)
    check("an identity DECLARED SERVICE holding CREDIT_OFFICER is 403 by kind", st == 403 and "SERVICE" in msg(b), f"{st} {b}")
    st, b = confirm(ref, 2, AGENT)
    check("an AI agent holding CREDIT_OFFICER is 403 by kind", st == 403 and "AI_AGENT" in msg(b), f"{st} {b}")
    st, b = confirm(ref, 2, "rm.user")
    check("an RM (no assessment-confirm role) is 403", st == 403, f"{st} {b}")
    st, b = confirm(ref, 2, DUAL)
    check("the runner (who also holds CREDIT_OFFICER) is 403: maker must differ from checker",
          st == 403 and "maker must differ from checker" in msg(b), f"{st} {b}")
    st, c2 = confirm(ref, 2, "credit.officer")
    c2 = must(st, c2, "confirm v2")
    check("the credit officer confirms v2: CONFIRMED, confirmedBy credit.officer, figures unchanged",
          c2["status"] == "CONFIRMED" and c2["confirmedBy"] == "credit.officer"
          and canon(c2["result"]) == canon(v2["result"]) and c2["resultSha256"] == v2["resultSha256"], c2.get("status"))
    st, b = confirm(ref, 2, "credit.officer")
    check("confirming it again is 409 ASSESSMENT_NOT_DRAFT", st == 409 and "ASSESSMENT_NOT_DRAFT" in msg(b), f"{st} {b}")
    st, b = confirm(ref, 1, "credit.officer")
    check("confirming the earlier v1 is 409 ASSESSMENT_NOT_LATEST", st == 409 and "ASSESSMENT_NOT_LATEST" in msg(b),
          f"{st} {b}")
    st, rec = call("GET", f"/risk/api/assessments/{q(ref)}/of-record")
    check("the assessment of record is v2", st == 200 and rec["versionNo"] == 2, f"{st} {rec and rec.get('versionNo')}")
    hum = audit("risk", ref, "ASSESSMENT_CONFIRMED")
    check("audit.human ASSESSMENT_CONFIRMED by credit.officer naming maker and checker",
          any(e.get("actorType") == "HUMAN" and e.get("actor") == "credit.officer"
              and (e.get("detail") or {}).get("maker") == DUAL for e in hum), hum)
    st, cv = call("GET", f"/decision/api/case/{q(ref)}")
    sec = (cv or {}).get("assessment") or {}
    check("the case view quotes the assessment of record through risk's own read (versionNo 2, confirmedBy, totals)",
          st == 200 and sec.get("state") == "OK" and sec.get("sources") == [f"GET /risk/api/assessments/{ref}/of-record"]
          and sec["facts"]["versionNo"] == 2 and sec["facts"]["confirmedBy"] == "credit.officer"
          and near(sec["facts"]["totalAssessed"], rec["totalAssessed"]), sec)
    st, cvr = call("GET", f"/decision/api/case/{q(ref_r)}")
    check("a deal with no confirmed assessment reads NONE (risk's 404), never a 0",
          st == 200 and ((cvr or {}).get("assessment") or {}).get("state") == "NONE"
          and ((cvr or {}).get("assessment") or {}).get("facts") is None, (cvr or {}).get("assessment"))

    print("\n== 6. A pack change: the re-run is PINNED, a fresh run takes the new pack ==")
    pack_b = draft_and_activate(pack_payload("PACK-B", turnover_req=0.22, wc_mpbf_i=True), f"e2e_assess_b_{SUF}")
    check("pack B is ACTIVE (a later version of the line)", pack_b.get("active") is True
          and pack_b["version"] > pack_a["version"], pack_b.get("version"))
    st, v3 = run(ref, {"facilities": params, "rerunOf": 2}, actor="analyst.user")
    v3 = must(st, v3, "re-run of v2")
    check("v3 = re-run of v2: PINNED_RERUN to pack A's code + version, not the active pack B",
          v3["versionNo"] == 3 and v3["packResolution"] == "PINNED_RERUN" and v3["rerunOfVersionNo"] == 2
          and v3["packCode"] == pack_a["code"] and v3["packVersion"] == pack_a["version"],
          {k: v3.get(k) for k in ("versionNo", "packResolution", "packCode", "packVersion")})
    same = all(canon(fac(v3, r).get("workings")) == canon(fac(v2, r).get("workings"))
               and fac(v3, r).get("assessedLimit") == fac(v2, r).get("assessedLimit") for r in F.values())
    check("  ... every facility's method, workings and assessed limit reproduce v2 exactly (deterministic)",
          same and v3["totalAssessed"] == v2["totalAssessed"], "differs")
    st, v4 = run(ref, {"facilities": params}, actor="analyst.user")
    v4 = must(st, v4, "fresh run v4")
    wc4, cc4 = fac(v4, F["WORKING_CAPITAL"]), fac(v4, F["CASH_CREDIT"])
    # MPBF_I under pack B: WCG 250M ; margin 25% x WCG = 62.5M ; item7 187.5M ; item8 200M -> 187,500,000
    # TURNOVER under pack B: 0.22T - max(0.05T, 50M) = 193.6M - 50M = 143.6M (T = 880M)
    exp_cc4 = r2(max(0, r2(T * 0.22) - max(r2(T * 0.05), 50e6)))
    check("v4 is fresh under pack B: WORKING_CAPITAL now selected by WC_MPBF_I -> MPBF_I 250M - 62.5M = 187,500,000",
          v4["packCode"] == pack_b["code"] and v4["packResolution"] == "ACTIVE" and wc4.get("method") == "MPBF_I"
          and wc4["selection"]["ruleId"] == "WC_MPBF_I" and near(step(wc4, "MARGIN"), 62.5e6)
          and near(wc4.get("assessedLimit"), 187.5e6), wc4.get("workings"))
    check(f"  ... and the moved turnover requirement: 0.22T - max(0.05T, NWC) = {exp_cc4:,.2f}",
          cc4.get("method") == "TURNOVER" and near(cc4.get("assessedLimit"), exp_cc4), cc4.get("assessedLimit"))
    st, v2again = call("GET", f"/risk/api/assessments/{q(ref)}/versions/2")
    check("v2 re-read is byte-identical (result, inputs and sha256) — nothing was overwritten",
          st == 200 and canon(v2again["result"]) == canon(v2["result"]) and canon(v2again["inputs"]) == canon(v2["inputs"])
          and v2again["resultSha256"] == v2["resultSha256"] and v2again["packVersion"] == pack_a["version"], st)
    st, rec = call("GET", f"/risk/api/assessments/{q(ref)}/of-record")
    check("the assessment of record is still v2 (v3 / v4 are drafts)", st == 200 and rec["versionNo"] == 2, rec and rec.get("versionNo"))
    st, b = confirm(ref, 3, "credit.officer")
    check("v3 (not the latest) cannot be confirmed: 409 ASSESSMENT_NOT_LATEST", st == 409 and "ASSESSMENT_NOT_LATEST" in msg(b),
          f"{st} {b}")
    st, c4 = confirm(ref, 4, "credit.officer")
    must(st, c4, "confirm v4")
    st, rec = call("GET", f"/risk/api/assessments/{q(ref)}/of-record")
    st2, old = call("GET", f"/risk/api/assessments/{q(ref)}/versions/2")
    check("v4 is the assessment of record; v2 is SUPERSEDED by v4 with its figures unchanged",
          rec["versionNo"] == 4 and old["status"] == "SUPERSEDED" and old["supersededByVersionNo"] == 4
          and canon(old["result"]) == canon(v2["result"]), {"ofRecord": rec.get("versionNo"), "v2": old.get("status")})

    print("\n== 7. Inputs moved (deal R): a version is confirmed only on the inputs it read ==")
    must(*call("GET", f"/risk/api/risk/{ref_r}/projection"), "projection view R")
    must(*call("POST", f"/risk/api/risk/{ref_r}/projection/confirm", actor="credit.officer"), "projection confirm R")
    st, r1 = run(ref_r, {}, actor="analyst.user")
    r1 = must(st, r1, "run R v1")
    check("deal R v1 runs once the projection is confirmed (TURNOVER, complete)",
          r1["versionNo"] == 1 and r1["complete"] is True and r1["result"]["facilities"][0]["method"] == "TURNOVER", r1.get("versionNo"))
    must(*spread(ref_r, {"periods": [period("FY2025", dict(FY25, REVENUE=820e6))]}), "re-post spread R")
    st, b = confirm(ref_r, 1, "credit.officer")
    check("a re-posted (unconfirmed) spread: 409 ASSESSMENT_INPUTS_MOVED 'no longer confirmed'",
          st == 409 and "ASSESSMENT_INPUTS_MOVED" in msg(b) and "no longer confirmed" in msg(b), f"{st} {b}")
    must(*confirm_spread(ref_r), "re-confirm spread R")
    st, b = confirm(ref_r, 1, "credit.officer")
    check("a newer confirmed spread version: 409 ASSESSMENT_INPUTS_MOVED naming the versions",
          st == 409 and "ASSESSMENT_INPUTS_MOVED" in msg(b) and "spread of record is now version" in msg(b), f"{st} {b}")

    print("\n== 8. The safety contract: rating, capital, pricing, spread and projection untouched ==")
    after = safety_snapshot(ref)
    for k in ("rating", "capital", "pricing", "ratingRead", "analysis", "spreadVersions", "projectionVersions"):
        check(f"deal M {k} is byte-identical after 4 runs and 2 confirms", canon(after[k]) == canon(SNAP[k]),
              f"{canon(SNAP[k])[:300]} != {canon(after[k])[:300]}")

    print("\n== 9. The IN-RBI line goes back to the seeded illustrative payload ==")
    if seed_payload:
        restored = draft_and_activate(seed_payload, f"rbi_assessment_methods_restored_{SUF}")
        check("the seeded illustrative payload is ACTIVE again (as a new dual-signed version)",
              restored.get("active") is True and restored["payload"].get("illustrative") is True, restored.get("version"))
    else:
        check("the seeded payload was read for the restore", False, "no seeded pack")

    print(f"\n== e2e_assessment_engines: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
