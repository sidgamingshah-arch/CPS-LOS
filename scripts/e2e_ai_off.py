#!/usr/bin/env python3
"""
AI-OFF lifecycle proof.

Drives a wholesale-credit deal from counterparty creation to a booked exposure
through the gateway, using ONLY deterministic / manual endpoints. The call()
helper enforces an AI denylist: if any AI-boundary endpoint is invoked the run
aborts. The point is to demonstrate that no AI surface sits on the critical
path — a regulator-cautious bank can run the entire LOS lifecycle with AI off.

Companion to scripts/e2e_smoke.py (which exercises the AI surfaces and asserts
the governance invariants). This one proves the *manual fallback* is complete.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Endpoints that involve an AI / advisory capability. The manual lifecycle must
# never touch these — the harness aborts if one is requested.
AI_DENYLIST = [
    "/doc-intel",            # GenAI document classification + extraction
    "/collateral-intel",     # AI collateral extraction
    "/api/risk/", "/rag",    # (refined below) statistical RAG overlay
    "/macro-impact",         # macro directional overlay
    "/pricing/optimise",     # goal-seek pricing optimiser
    "/pricing/exception",    # concession optimiser
    "/covenants/intel",      # covenant intelligence (extract/assess)
    "/commentary",           # AI narrative commentary
    "/api/cpt",              # client planning template (AI-drafted)
    "/group/suggest",        # AI group identification
    "/copilot",              # conversational copilot
    "/documents",            # document auto-classification (AI)
]
# The /api/risk path also hosts deterministic rate/capital/pricing, so we only
# forbid the explicit advisory sub-paths, not the whole risk service.
AI_DENY_EXACT = ["/rag", "/macro-impact", "/pricing/optimise", "/pricing/exception"]
AI_DENY_SUBSTR = ["/doc-intel", "/collateral-intel", "/covenants/intel",
                  "/commentary", "/api/cpt", "/group/suggest", "/copilot", "/documents"]


def _is_ai(path):
    if any(s in path for s in AI_DENY_SUBSTR):
        return True
    if any(path.endswith(x) or x + "?" in path or x + "/" in path for x in AI_DENY_EXACT):
        return True
    return False


def call(method, path, body=None, actor="test.user"):
    if _is_ai(path):
        print(f"  ABORT  AI endpoint requested on the manual path: {method} {path}")
        sys.exit(2)
    url = GW + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        return e.code, (json.loads(txt) if txt else None)


# ---- committee-aware decide (P0-3a) -------------------------------------------------------------
# A CREDIT_COMMITTEE / BOARD_COMMITTEE route is a COMMITTEE: it is decided by a quorum of distinct
# members, the router excluded (the engine's gate refuses the router's vote). A single-signatory tier
# (RM_HEAD / CREDIT_OFFICER) keeps its one named decider. Members are cro first (then credit.committee
# on a CREDIT_COMMITTEE tier); any further member is whichever seeded identity ACTOR_ROLE says holds
# the rank at run time, with demo.user only as the last resort (owner decision (h)7 is open).
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank, never the router."""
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


def decide_routed(ref, body, single_actor):
    """Decide a routed deal the way its routing requires: one named decider on a single-signatory
    tier, else one vote from each of `quorumRequired` distinct eligible members until DECIDED.
    Returns (status, last decision body) like call()."""
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out



def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def assert_status_never_typed():
    """P0-1e: this suite never TYPES the application status — past PRICING it is derived from the decision of
    record. A status PATCH reintroduced here would be a refused or same-value write that hides whether the
    lifecycle derived the status, so the suite's own source is checked for one."""
    import re as _re_p
    with open(__file__, encoding="utf-8") as fh:
        src = fh.read()
    hits = _re_p.findall(r'"PATCH",\s*f"/origination/api/applications/\{[^}]+\}/status"', src)
    check("P0-1e: the suite sends no application-status PATCH (the status is derived, never typed)",
          not hits, f"{len(hits)} status PATCH call(s) in {__file__}")


def fill_min_profile(cp_id, actor):
    # IN-RBI borrower-profile hard gate: the 3 mandatory profile tabs must be set
    # before CDD sign-off (kyc/verify), else verify -> 409. Full-object PUT; the
    # /profile path is deterministic (not on the AI denylist); not SoD-gated.
    call("PUT", f"/counterparty/api/counterparties/{cp_id}/profile",
         {"incorporationDate": "2015-06-01", "ownershipType": "PRIVATE",
          "customerRiskCategory": "MEDIUM"}, actor=actor)


def line(v):
    return {"value": v, "sourceDocument": "manually_keyed_by_analyst",
            "sourcePage": "n/a", "coordinates": "n/a", "confidence": 1.0}


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(dep), "INTEREST_EXPENSE": line(intexp), "TAX": line(tax),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


print("== AI-OFF lifecycle proof — manual / deterministic endpoints only ==\n")

print("-- 1. Counterparty (manual capture, no AI) --")
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Granite Cement Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": "L26900MH2001PLC900001",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
check("counterparty created", st == 200, f"{st} {cp}")
cp_id, cp_ref = cp["id"], cp["reference"]
fill_min_profile(cp_id, "rm.user")
st, _ = call("POST", f"/counterparty/api/counterparties/{cp_id}/kyc/verify", actor="compliance.officer")
check("KYC verified (human)", st == 200, f"{st}")

print("\n-- 2. Application (manual) --")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_id, "counterpartyRef": cp_ref, "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 700_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Kiln upgrade",
    "collateralType": "PROPERTY", "collateralValue": 550_000_000, "secured": True}, actor="rm.user")
check("application created", st == 200, f"{st} {app}")
ref = app["reference"]

print("\n-- 3. Financial spreading (analyst keys the figures by hand — no doc-intel) --")
st, analysis = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]},
    actor="analyst.user")
check("spread generated from keyed figures", st == 200 and len(analysis["periods"]) == 2, f"{st}")
check("ratios computed deterministically", "DSCR" in analysis["periods"][0]["ratios"], "")
st, app = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
check("spread confirmed (human gate)", st == 200 and app["spreadConfirmed"], f"{st}")

print("\n-- 4. Rating (deterministic scorecard) --")
st, rating = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
check("rating produced", st == 200, f"{st}")
check("model grade present", rating.get("modelGrade") in ("AAA", "AA", "A", "BBB", "BB", "B", "CCC"), rating.get("modelGrade"))
st, rating = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
check("rating confirmed (human)", st == 200 and rating["confirmed"], f"{st}")

print("\n-- 5. Capital (deterministic Standardised-Approach RWA) --")
st, cap = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
check("capital computed", st == 200 and cap["rwa"] > 0, f"{st}")

print("\n-- 6. Pricing (deterministic RAROC recommendation — NOT the optimiser) --")
st, pricing = call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
check("pricing recommendation produced", st == 200 and pricing["recommendedRate"] > 0, f"{st}")

print("\n-- 7. Covenants (analyst writes them by hand — no covenant-intel) --")
st, cov = call("POST", f"/decision/api/decisions/{ref}/covenants", {
    "covenantType": "FINANCIAL_MAINTENANCE", "metric": "DSCR", "operator": ">=", "threshold": 1.25,
    "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
    "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user")
check("covenant created manually", st == 200, f"{st}")

print("\n-- 8. Credit proposal (generated WITHOUT AI commentary) --")
st, prop = call("POST", f"/decision/api/decisions/{ref}/credit-proposal/generate", actor="rm.user")
check("credit proposal generated", st == 200, f"{st}")

print("\n-- 9. DoA routing + human decision --")
st, dec = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
check("routed to an authority tier", st == 200, f"{st}")
required = dec["requiredAuthority"]
routed_committee = bool(dec.get("committeeMode"))
st, dec = decide_routed(ref, {"outcome": "APPROVE", "role": required,
                              "rationale": "Within appetite; reviewed manually, AI off."}, "cro")
check("named human decision recorded", st == 200 and dec.get("status") == "DECIDED", f"{st} {dec}")
if routed_committee:
    # A committee-class tier is decided by a quorum of named members, each vote a HUMAN act.
    st, votes = call("GET", f"/decision/api/decisions/{ref}/votes")
    check("committee tier decided by a quorum of distinct named members (router excluded)",
          dec.get("decidedBy") == "COMMITTEE" and isinstance(votes, list)
          and len({v.get("voter") for v in votes if not v.get("dissent")}) >= dec.get("quorumRequired", 2) >= 2
          and "credit.ops" not in {v.get("voter") for v in votes},
          f"{dec.get('decidedBy')} {[(v.get('voter'), v.get('dissent')) for v in (votes or [])]}")
# The status past PRICING is DERIVED from the decision of record (LIFECYCLE-PLAN §3) — a human decides, nothing
# types the status. The PATCH to APPROVED this suite used to send here was a same-value no-op (P0-1e); instead
# assert the derived truth origination states: APPROVED on a LIFECYCLE basis naming this decision, in sync.
st, lv = call("GET", f"/origination/api/applications/{ref}/lifecycle", actor="rm.user")
lv = lv if isinstance(lv, dict) else {}
check("the application status is DERIVED from the human decision: APPROVED, statusBasis LIFECYCLE, inSync",
      st == 200 and lv.get("status") == "APPROVED" and lv.get("derivedStatus") == "APPROVED"
      and lv.get("statusBasis") == "LIFECYCLE" and lv.get("inSync") is True
      and dec.get("id") is not None and lv.get("statusDecisionId") == dec.get("id"),
      f"{st} " + str({k: lv.get(k) for k in ("status", "derivedStatus", "statusBasis", "inSync",
                                             "statusDecisionId", "derivation", "derivationReason")}))
assert_status_never_typed()

print("\n-- 10. Limit tree built from the approved deal --")
st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
check("limit tree built", st == 200, f"{st}")

print("\n-- 11. CAD documentation + limit release --")
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": ref, "counterpartyName": cp["legalName"], "cpType": "NEW"}, actor="cad.officer")
items = cad["items"] if cad else []
check("CAD case opened with checklist", st == 200 and len(items) >= 1, f"{st}")
case_id = cad["cadCase"]["id"]
for it in items:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-AIOFF"}, actor="cad.officer")
# Completion is the CAD CHECKER's act (CAD_OPS, never whoever complied an item): cad.maker holds CAD_OPS.
st, comp = call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.maker")
check("CAD case completed", st == 200 and comp["cadCase"]["status"] == "COMPLETED", f"{st}")

print("\n-- 12. Exposure booked to the portfolio --")
st, exp = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
check("exposure registered (booked)", st == 200, f"{st}")
st, ecl = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ecl", actor="credit.ops")
check("ECL computed deterministically", st == 200, f"{st}")

print("\n-- 13. Audit: the figure path is attributed to SYSTEM, never AI --")
# The deterministic figure path (rating / capital / pricing) must never be stamped
# AI in the examiner trail — that is the whole 'deterministic figures' claim.
figure_events = {"RATING_PROPOSED", "PRICING_RECOMMENDED", "CAPITAL_COMPUTED"}
risk_trail = []
for svc in ("risk", "decision", "portfolio"):
    st, t = call("GET", f"/{svc}/api/audit/subject?type=Application&id={ref}")
    if isinstance(t, list):
        risk_trail += t
fig = [e for e in risk_trail if e.get("eventType") in figure_events]
fig_ai = [e for e in fig if e.get("actorType") == "AI"]
check("figure-path events present (rating/pricing/capital)", len(fig) >= 2, f"found {len(fig)}")
check("NO figure-path event attributed to AI", len(fig_ai) == 0,
      f"AI-stamped figures: {[e['eventType'] for e in fig_ai]}")
# Informational: any remaining AI-actor events on the deal (e.g. CP narrative assembly).
ai_events = [e.get("eventType") for e in risk_trail if e.get("actorType") == "AI"]
print(f"  INFO  AI-actor events on this manual deal: {sorted(set(ai_events)) or 'none'}")

print(f"\n== AI-OFF proof: {PASS} passed, {FAIL} failed ==")
print("The full LOS lifecycle (intake -> spread -> rate -> capital -> price ->")
print("covenants -> proposal -> decision -> limits -> CAD -> booking) completed")
print("with every AI endpoint hard-blocked by the harness.")
sys.exit(1 if FAIL else 0)
