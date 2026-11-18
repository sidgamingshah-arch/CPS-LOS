#!/usr/bin/env python3
"""
The ADVANCED COLLATERAL JOURNEY — e2e (R9-H).

`Collateral.applicationId` used to be NOT NULL: a collateral could exist ONLY inside a
LoanApplication. That is precisely what blocked (a) an obligor-level asset held before, and
independently of, any single deal, and (b) one asset standing behind several borrowers. The V2
migration relaxes it by rebuilding the table (SQLite has no ALTER COLUMN), and this suite is the
safety contract for everything that hangs off that change.

WHAT IS ASSERTED
================

 1. INDEPENDENT JOURNEY — an obligor-level holding is created with NO application (applicationId
    null, obligorLevel true), is readable through the obligor's 360, and is later LINKED to a deal
    through the allocation register. Creating it needs no deal, no facility and no CP reference on
    an application.

 2. MULTI-BORROWER / MULTI-DEAL ALLOCATION + THE OVER-ALLOCATION GUARD — one asset allocated
    across TWO different deals for TWO different borrowers; the sum of the live slices is capped
    server-side at the asset's EFFECTIVE value (market value net of haircut). An allocation that
    would breach the cap is REJECTED (400) with the arithmetic named, the register is unchanged by
    the refusal, and re-allocating an existing slice re-checks the cap and is separately audited
    (COLLATERAL_REALLOCATED, HUMAN). Releasing a slice returns its amount to the free cover.
    A DEAL-SCOPED collateral is refused for allocation (it is wholly assigned to its deal), which
    is what keeps the deal's authoritative cover figure out of this register.

 3. DEAL-SCOPED BEHAVIOUR IS BYTE-IDENTICAL — the full legacy path still works exactly as before:
    create -> AI extract -> human confirm -> revalue -> PENDING -> human apply. Market value is
    unchanged while PENDING and moves only on the apply.

 4. THE INVARIANTS —
      * marketValue moves ONLY through the revalue -> human-apply gate. The descriptive PATCH does
        not move it, and NONE of the new journey endpoints (allocate / re-allocate / release /
        climate / insurance / margin mark / lien) move it either. Proven by snapshotting the value
        before and after driving every one of them.
      * the apply-gate SoD still rejects the capturer (403).
      * the deterministic figures (authoritative rating grade / model grade / PD and the booked
        capital RWA / capital-required / applied risk weight) are byte-identical across the whole
        run, including the obligor-level work.

 5. CONFIG-DRIVEN MONITORING TRIGGERS — the valuation-staleness threshold lives in the
    COLLATERAL_MASTER, not in code. With no threshold authored the check is SKIPPED (and says so,
    naming the config key that would enable it). Authoring `valuationMaxAgeDays` makes the trigger
    FIRE; re-authoring it to a value the asset satisfies makes the SAME trigger RESOLVE. The item
    is advisory, SYSTEM-stamped, idempotent across re-scans (refreshed, not duplicated), and a
    human can acknowledge / close it. Nothing about it moves a figure.

 6. CLIMATE RISK — physical / transition bands persist WITH provenance (source, band set, as-of,
    who captured it and when). They are ADVISORY until a SECOND named human confirms; the capturer
    is refused (403 SoD). Bands are validated against the governed CODE_VALUE band set when one is
    authored — an off-band value is refused (400) — and a re-capture invalidates the confirmation.

 7. CASH MARGIN FOR DERIVATIVES — lodged as its own collateral shape (CASH_MARGIN) carrying the
    derivative, product, CSA, the MARK as its cover test and its own lien state; not shoehorned
    into a property record. Marking the derivative exposure past the lodged cash produces a
    deterministic shortfall and a MARGIN_SHORTFALL trigger; the lodged cash itself never moves.
    The lien marking is SoD-guarded against the lodger.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import copy
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

MASTER_MAKER = "master.maker"
MASTER_CHECKER = "master.checker"

TODAY = datetime.date.today()
# A valuation deliberately old enough to be stale under a 90-day policy and fresh under a
# 3650-day one, so re-authoring the threshold moves the trigger in BOTH directions.
STALE_VALUATION = (TODAY - datetime.timedelta(days=400)).isoformat()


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


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


DEAL_AMOUNT = 40_000_000


def counterparty(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Coljourney {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"COLJ{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty " + suffix)


def rated_deal(cp, suffix):
    """cp -> app -> spread -> confirm -> rate -> confirm -> capital -> pricing; returns the ref."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": DEAL_AMOUNT, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": DEAL_AMOUNT * 2, "secured": True},
        actor="rm.user")
    reference = must(st, app, "application " + suffix)["reference"]
    call("POST", f"/origination/api/applications/{reference}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "rwa": cap.get("rwa"), "capitalRequired": cap.get("capitalRequired"),
            "appliedRiskWeight": cap.get("appliedRiskWeight")}


def holding_mv(collateral_id):
    """The LIVE market value of a holding, read back through the journey view."""
    st, h = call("GET", f"/origination/api/collateral-journey/holdings/{collateral_id}")
    return h.get("marketValue") if st == 200 and isinstance(h, dict) else None


def holding_view(collateral_id):
    st, h = call("GET", f"/origination/api/collateral-journey/holdings/{collateral_id}")
    return h if st == 200 and isinstance(h, dict) else None


def deal_collateral_mv(reference, collateral_id):
    """Market value straight off the DEAL-SCOPED read, so the legacy path is what is measured."""
    st, cols = call("GET", f"/origination/api/applications/{reference}/collaterals")
    if st != 200 or not isinstance(cols, list):
        return None
    for c in cols:
        if c.get("id") == collateral_id:
            return c.get("marketValue")
    return None


def envelope_totals(reference):
    st, env = call("GET", f"/origination/api/applications/{reference}/envelope")
    if st != 200 or not isinstance(env, dict):
        return None
    return (len(env.get("collaterals") or []), env.get("totalCollateralCover"))


def refresh_config():
    """Drop origination's TTL-cached master listings so a re-authored threshold applies now."""
    call("POST", "/origination/api/collateral-journey/config/refresh", actor="credit.ops")


def author_master(master_type, record_key, payload, label, jurisdiction=None):
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    st, sub = call("POST", f"/config/api/masters/{master_type}", body, actor=MASTER_MAKER)
    sub = must(st, sub, label + " submit")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MASTER_CHECKER)
    out = must(st, ap, label + " approve")
    refresh_config()
    return out


def triggers_for(collateral_id, trigger_type=None, open_only=True):
    st, rows = call("GET", f"/origination/api/collateral-journey/holdings/{collateral_id}/monitoring")
    if st != 200 or not isinstance(rows, list):
        return []
    out = [r for r in rows if not open_only or r.get("status") != "CLOSED"]
    if trigger_type:
        out = [r for r in out if r.get("triggerType") == trigger_type]
    return out


def audit_for(subject_type, subject_id):
    st, rows = call("GET",
                    f"/origination/api/audit/subject?type={subject_type}&id={subject_id}")
    return rows if st == 200 and isinstance(rows, list) else []


STAMP = datetime.datetime.now().strftime("%H%M%S")

# ============================================================ 0. fixtures
print("== 0. Fixtures — two borrowers, two rated deals, one deal-scoped collateral ==")
cp_a = counterparty("A" + STAMP)
cp_b = counterparty("B" + STAMP)
ref_a = rated_deal(cp_a, "A")
ref_b = rated_deal(cp_b, "B")
det0_a = det_snapshot(ref_a)
det0_b = det_snapshot(ref_b)
check("two rated deals with booked capital in place",
      det0_a is not None and det0_a.get("rwa") is not None
      and det0_b is not None and det0_b.get("rwa") is not None, f"{det0_a} / {det0_b}")

env0_a = envelope_totals(ref_a)
check("deal A envelope readable before any journey work", env0_a is not None, str(env0_a))

# ============================================================ 1. the independent journey
print("\n== 1. Independent journey — a holding with NO application, later linked to a deal ==")
HOLDING_MV = 100_000_000
HOLDING_HAIRCUT = 0.40
HOLDING_EFFECTIVE = HOLDING_MV * (1 - HOLDING_HAIRCUT)      # 60,000,000

st, holding = call("POST", "/origination/api/collateral-journey/holdings", {
    "counterpartyRef": cp_a["reference"], "counterpartyName": cp_a["legalName"],
    "jurisdiction": "IN-RBI", "collateralType": "PROPERTY",
    "description": "Industrial estate, Plot 14 Pune (obligor-level)",
    "marketValue": HOLDING_MV, "haircut": HOLDING_HAIRCUT, "currency": "INR",
    "valuationDate": STALE_VALUATION, "valuationSource": "Knight & Co Surveyors",
    "owner": "Promoter", "location": "Pune", "perfectionStatus": "IN_PROGRESS",
}, actor="collateral.analyst")
holding = must(st, holding, "create obligor-level holding")
hid = holding["id"]
check("obligor-level holding created with NO application (applicationId null)",
      holding.get("applicationId") is None, str(holding.get("applicationId")))
check("holding anchored to the obligor, not a deal",
      holding.get("counterpartyRef") == cp_a["reference"], str(holding.get("counterpartyRef")))
check("holding creation stamped a HUMAN COLLATERAL_HOLDING_CREATED audit event",
      any(e.get("eventType") == "COLLATERAL_HOLDING_CREATED" and e.get("actorType") == "HUMAN"
          for e in audit_for("Counterparty", cp_a["reference"])), "")

hv = holding_view(hid)
check("journey view reports the holding as obligor-level with the effective value net of haircut",
      hv is not None and hv.get("obligorLevel") is True
      and abs((hv.get("effectiveValue") or 0) - HOLDING_EFFECTIVE) < 1, str(hv and hv.get("effectiveValue")))

# The independent holding must be INVISIBLE to the deal-scoped reads until a human allocates it —
# that is what keeps the deal envelope / capital projection untouched by this register.
env1_a = envelope_totals(ref_a)
check("an unallocated obligor-level holding does NOT appear in any deal envelope (count + cover identical)",
      env1_a == env0_a, f"{env0_a} -> {env1_a}")

st, obligor_holdings = call("GET",
    f"/origination/api/collateral-journey/obligors/{cp_a['reference']}/holdings")
obligor_holdings = must(st, obligor_holdings, "obligor holdings")
check("the holding is readable from the obligor's holdings list",
      any(x.get("id") == hid for x in obligor_holdings), str([x.get("id") for x in obligor_holdings]))

# ============================================================ 2. multi-borrower allocation + guard
print("\n== 2. Multi-borrower / multi-deal allocation — capped at the asset's effective value ==")
st, alloc_a = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_a, "allocatedAmount": 35_000_000,
    "counterpartyRef": cp_a["reference"], "counterpartyName": cp_a["legalName"],
    "note": "primary cover for deal A"}, actor="collateral.analyst")
alloc_a = must(st, alloc_a, "allocate to deal A")
check("slice 1 allocated to deal A (borrower A)",
      alloc_a.get("status") == "ACTIVE" and abs(alloc_a["allocatedAmount"] - 35_000_000) < 1
      and alloc_a.get("applicationReference") == ref_a, str(alloc_a))

st, alloc_b = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_b, "allocatedAmount": 20_000_000,
    "counterpartyRef": cp_b["reference"], "counterpartyName": cp_b["legalName"],
    "note": "shared cover for deal B"}, actor="collateral.analyst")
alloc_b = must(st, alloc_b, "allocate to deal B")
check("slice 2 allocated to a DIFFERENT deal for a DIFFERENT borrower (one asset, two borrowers)",
      alloc_b.get("applicationReference") == ref_b
      and alloc_b.get("counterpartyRef") == cp_b["reference"], str(alloc_b))

hv = holding_view(hid)
check("allocated total + headroom are deterministic (55,000,000 of 60,000,000; 5,000,000 free)",
      hv is not None and abs(hv["allocatedTotal"] - 55_000_000) < 1
      and abs(hv["allocationHeadroom"] - 5_000_000) < 1,
      f"allocated={hv and hv.get('allocatedTotal')} headroom={hv and hv.get('allocationHeadroom')}")

# THE GUARD. 5,000,000 of headroom remains; ask for 6,000,000.
# Use a tuple that is NOT already allocated. There is a separate, earlier guard — one live slice
# per (holding, deal, facility) — and (deal B, pooled) already holds slice 2, so re-using it here
# would 409 on the duplicate rule before the value cap is ever evaluated. (deal B, its facility)
# is free, and a REJECTED allocation does not consume it, so the zero-headroom check below can
# reuse the same tuple.
st, facs_b = call("GET", f"/origination/api/applications/{ref_b}/facilities")
facs_b = must(st, facs_b, "deal B facilities")
fac_b_id = facs_b[0]["id"]
st, over = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_b, "facilityId": fac_b_id, "allocatedAmount": 6_000_000,
}, actor="collateral.analyst")
check("OVER-ALLOCATION REJECTED — a third slice past the effective value is refused (400)",
      st == 400, f"{st} {over}")
check("the refusal names the arithmetic (effective value / already allocated / what remains)",
      st == 400 and isinstance(over, dict)
      and "Over-allocation refused" in str(over.get("message", ""))
      and "60000000" in str(over.get("message", "")).replace(",", "").replace(".00", ""),
      str(over))

hv = holding_view(hid)
check("the register is UNCHANGED by the refused allocation (still 2 live slices, 55,000,000)",
      hv is not None and len([a for a in hv["allocations"] if a["status"] == "ACTIVE"]) == 2
      and abs(hv["allocatedTotal"] - 55_000_000) < 1, str(hv and hv.get("allocatedTotal")))

# The cap is <=, not <: an allocation that EXACTLY fills the remaining headroom is allowed. It is
# also a chance to prove a FACILITY-level slice — a different tuple from the pooled one, so it is
# not caught by the duplicate guard.
st, facs = call("GET", f"/origination/api/applications/{ref_a}/facilities")
facs = must(st, facs, "deal A facilities")
fac_id = facs[0]["id"]
st, exact = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_a, "facilityId": fac_id, "allocatedAmount": 5_000_000,
    "note": "earmarked to the primary facility"}, actor="collateral.analyst")
exact = must(st, exact, "allocate the exact headroom to a facility")
check("an allocation that EXACTLY fills the headroom is allowed (the cap is <=) and can be "
      "earmarked to one facility",
      exact["facilityId"] == fac_id and abs(exact["allocatedAmount"] - 5_000_000) < 1, str(exact))
check("the holding is now fully allocated — 60,000,000 of 60,000,000, zero headroom",
      abs((holding_view(hid) or {}).get("allocationHeadroom", 1) ) < 1,
      str((holding_view(hid) or {}).get("allocationHeadroom")))

# Same reasoning as above: (deal B, its facility) is still free because the 6,000,000 attempt was
# refused, so this exercises the value cap rather than the duplicate-slice guard.
st, one_more = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_b, "facilityId": fac_b_id, "allocatedAmount": 1},
    actor="collateral.analyst")
check("with ZERO headroom even a 1-unit allocation is refused (400) — the cap is exact",
      st == 400, f"{st} {one_more}")

st, dup = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_a, "facilityId": fac_id, "allocatedAmount": 1},
    actor="collateral.analyst")
check("a duplicate live slice on the same (holding, deal, facility) is refused (409) — re-allocate instead",
      st == 409, f"{st} {dup}")

# Release the facility slice so the headroom is back to 5,000,000 for the re-allocation tests.
must(*call("POST", f"/origination/api/collateral-journey/allocations/{exact['id']}/release",
           {"note": "facility earmark withdrawn"}, actor="collateral.analyst"),
     "release the facility slice")

# Re-allocation re-checks the cap...
st, bad_realloc = call("PATCH", f"/origination/api/collateral-journey/allocations/{alloc_b['id']}", {
    "allocatedAmount": 30_000_000, "note": "attempt to grow past the cover"}, actor="collateral.analyst")
check("RE-ALLOCATION past the cap is refused too (400) — the guard is not only on create",
      st == 400, f"{st} {bad_realloc}")

# ...and a legitimate re-allocation is audited.
st, realloc = call("PATCH", f"/origination/api/collateral-journey/allocations/{alloc_b['id']}", {
    "allocatedAmount": 25_000_000, "note": "deal B upsized within cover"}, actor="collateral.analyst")
realloc = must(st, realloc, "re-allocate slice 2")
check("re-allocation within cover succeeds and bumps the revision counter",
      abs(realloc["allocatedAmount"] - 25_000_000) < 1 and realloc["revisions"] == 1, str(realloc))
check("re-allocation stamped a HUMAN COLLATERAL_REALLOCATED audit event",
      any(e.get("eventType") == "COLLATERAL_REALLOCATED" and e.get("actorType") == "HUMAN"
          for e in audit_for("Collateral", hid)), "")

hv = holding_view(hid)
check("after the re-allocation the holding is fully allocated again (35m + 25m = 60m, zero headroom)",
      hv is not None and abs(hv["allocatedTotal"] - 60_000_000) < 1
      and abs(hv["allocationHeadroom"]) < 1, str(hv and hv.get("allocatedTotal")))

# Releasing returns the amount to the free cover.
st, released = call("POST",
    f"/origination/api/collateral-journey/allocations/{alloc_b['id']}/release",
    {"note": "deal B declined"}, actor="collateral.analyst")
released = must(st, released, "release slice 2")
check("released slice is RELEASED and its cover returns to the holding's headroom",
      released["status"] == "RELEASED"
      and abs((holding_view(hid) or {}).get("allocationHeadroom", 0) - 25_000_000) < 1,
      str((holding_view(hid) or {}).get("allocationHeadroom")))

# Re-allocate deal B so later sections have a live multi-deal picture again.
st, alloc_b2 = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/allocations", {
    "applicationReference": ref_b, "allocatedAmount": 20_000_000,
    "counterpartyRef": cp_b["reference"]}, actor="collateral.analyst")
alloc_b2 = must(st, alloc_b2, "re-allocate deal B")

# Allocation must NEVER touch the deal-scoped authoritative cover.
env2_a = envelope_totals(ref_a)
check("ALLOCATING an obligor-level asset leaves the deal envelope (count + cover) BYTE-IDENTICAL",
      env2_a == env0_a, f"{env0_a} -> {env2_a}")

# ============================================================ 3. deal-scoped path unchanged
print("\n== 3. Deal-scoped collateral — create -> extract -> confirm -> revalue -> human apply ==")
VAL_TEXT = (
    "VALUATION REPORT\n"
    "Property type: Industrial warehouse\n"
    "Address: Plot 22, Phase 3, Pune Industrial Area\n"
    "Market value: INR 4,80,00,000\n"
    "Valuation date: 2026-03-15\n"
    "Valuer: Knight & Co Surveyors\n"
)
st, col_ex = call("POST", f"/origination/api/collateral-intel/{ref_a}/extract",
                  {"documentKind": "VALUATION_REPORT", "text": VAL_TEXT}, actor="analyst.user")
col_ex = must(st, col_ex, "collateral extraction")
check("extraction still lands SUGGESTED + advisory (deal-scoped path unchanged)",
      col_ex["status"] == "SUGGESTED" and col_ex["advisory"] is True, str(col_ex.get("status")))
# The screen's INPUT, pinned. The Collateral-intelligence table no longer makes a card-level AI
# claim; each ROW reads this persisted extractedBy and badges AI-EXTRACTED only for
# "ai:collateral-extraction". CollateralIntelligenceService writes it from its own llmDrafted
# observation (llmDrafted ? "ai:..." : "engine:..."), so on the shipped provider=none default it
# MUST be the engine value — asserted as an equality, so a missing or renamed field fails rather
# than passing for the wrong reason, and never loosened to "starts with either prefix".
check("extractedBy records the engine branch on a no-model run (what each row badges from)",
      col_ex.get("extractedBy") == "engine:collateral-extraction", str(col_ex.get("extractedBy")))

st, deal_col = call("POST", f"/origination/api/collateral-intel/extractions/{col_ex['id']}/confirm",
                    {"marketValue": 48_000_000, "perfectionStatus": "PERFECTED"}, actor="analyst.user")
deal_col = must(st, deal_col, "confirm extraction")
dcid = deal_col["id"]
check("human confirm still materialises a DEAL-SCOPED collateral (applicationId set)",
      deal_col.get("applicationId") is not None
      and abs(deal_col["marketValue"] - 48_000_000) < 1, str(deal_col.get("applicationId")))

st, reval = call("POST", f"/origination/api/collateral-intel/collaterals/{dcid}/revalue",
                 {"newMarketValue": 20_000_000, "drawnExposure": 24_000_000,
                  "trigger": "VALUATION_UPDATE", "ltvThreshold": 0.80,
                  "note": "market correction"}, actor="risk.officer")
reval = must(st, reval, "revalue deal collateral")
check("revaluation lands PENDING with the LTV breach ladder intact (1.20 > 0.80 -> BREACH)",
      reval["confirmStatus"] == "PENDING" and reval["ltvBreached"] is True
      and reval["alertSeverity"] == "BREACH" and abs(reval["ltvAfter"] - 1.20) < 1e-6, str(reval))
check("the deal-scoped revaluation still stamps its applicationReference",
      reval.get("applicationReference") == ref_a, str(reval.get("applicationReference")))
check("live market value UNCHANGED while the revaluation is PENDING",
      abs((deal_collateral_mv(ref_a, dcid) or 0) - 48_000_000) < 1,
      str(deal_collateral_mv(ref_a, dcid)))

# THE SoD ON THE APPLY GATE — still rejects the capturer.
st, self_apply = call("POST", f"/origination/api/collateral-intel/revaluations/{reval['id']}/review",
                      {"apply": True}, actor="risk.officer")
check("APPLY-GATE SoD still rejects the capturer (403 forbiddenAutonomy)",
      st == 403, f"{st} {self_apply}")
check("market value STILL unchanged after the refused self-apply",
      abs((deal_collateral_mv(ref_a, dcid) or 0) - 48_000_000) < 1,
      str(deal_collateral_mv(ref_a, dcid)))

st, applied = call("POST", f"/origination/api/collateral-intel/revaluations/{reval['id']}/review",
                   {"apply": True, "note": "valuer confirmed"}, actor="analyst.user")
applied = must(st, applied, "apply revaluation")
check("market value moves ONLY on the human apply (48,000,000 -> 20,000,000)",
      applied["confirmStatus"] == "APPLIED"
      and abs((deal_collateral_mv(ref_a, dcid) or 0) - 20_000_000) < 1,
      str(deal_collateral_mv(ref_a, dcid)))

# The descriptive PATCH still refuses to carry a market value (e2e_deal_edit's contract).
st, patched = call("PATCH", f"/origination/api/applications/collaterals/{dcid}",
                   {"description": "renamed via PATCH", "marketValue": 999_999_999,
                    "owner": "Borrower"}, actor="analyst.user")
patched = must(st, patched, "descriptive PATCH")
check("descriptive PATCH edits the description but CANNOT move the market value",
      patched["description"] == "renamed via PATCH"
      and abs(patched["marketValue"] - 20_000_000) < 1, str(patched.get("marketValue")))

# A deal-scoped collateral is NOT allocatable — the register is for obligor-level assets only.
st, no_alloc = call("POST", f"/origination/api/collateral-journey/holdings/{dcid}/allocations",
                    {"applicationReference": ref_b, "allocatedAmount": 1_000_000},
                    actor="collateral.analyst")
check("a DEAL-SCOPED collateral is refused for allocation (400) — it is wholly assigned to its deal",
      st == 400 and "DEAL-SCOPED" in str((no_alloc or {}).get("message", "")), f"{st} {no_alloc}")

# ============================================================ 4. revaluing an obligor-level holding
print("\n== 4. An obligor-level holding revalues through the SAME gate (no application to stamp) ==")
mv_before = holding_mv(hid)
st, hreval = call("POST", f"/origination/api/collateral-intel/collaterals/{hid}/revalue",
                  {"newMarketValue": 90_000_000, "drawnExposure": 55_000_000,
                   "trigger": "PERIODIC", "note": "periodic revaluation"}, actor="risk.officer")
hreval = must(st, hreval, "revalue obligor-level holding")
check("an obligor-level revaluation lands PENDING with a NULL applicationReference (nothing invented)",
      hreval["confirmStatus"] == "PENDING" and hreval.get("applicationReference") is None,
      str(hreval.get("applicationReference")))
check("obligor-level exposure comes from the LIVE ALLOCATIONS (35m + 20m = 55m), not a deal",
      abs(hreval["drawnExposure"] - 55_000_000) < 1, str(hreval.get("drawnExposure")))
check("the holding's market value is UNCHANGED while that revaluation is PENDING",
      abs((holding_mv(hid) or 0) - (mv_before or 0)) < 1, f"{mv_before} -> {holding_mv(hid)}")

st, hself = call("POST", f"/origination/api/collateral-intel/revaluations/{hreval['id']}/review",
                 {"apply": True}, actor="risk.officer")
check("apply-gate SoD holds for an obligor-level holding too (403)", st == 403, f"{st} {hself}")

st, happlied = call("POST", f"/origination/api/collateral-intel/revaluations/{hreval['id']}/review",
                    {"apply": True, "note": "second human"}, actor="analyst.user")
happlied = must(st, happlied, "apply obligor-level revaluation")
check("obligor-level market value moves only on the human apply (100m -> 90m)",
      abs((holding_mv(hid) or 0) - 90_000_000) < 1, str(holding_mv(hid)))
check("the apply is audited against the HOLDING when there is no deal to file it under",
      any(e.get("eventType") == "COLLATERAL_REVALUATION_APPLIED" and e.get("actorType") == "HUMAN"
          for e in audit_for("Collateral", hid)), "")

# The revaluation eroded the cover behind live allocations: 90m * 0.6 = 54m < 55m allocated.
hv = holding_view(hid)
check("the down-revaluation left the holding OVER-allocated (54,000,000 cover vs 55,000,000 allocated)",
      hv is not None and hv["allocationHeadroom"] < 0, str(hv and hv.get("allocationHeadroom")))

# An obligor-level holding has no application reference, so the application-scoped revaluation
# listing cannot show its rows. They must be enumerable per holding, or a PENDING movement sitting
# in front of the apply-gate would be invisible to everyone but whoever kept the POST's id.
st, hrevals = call("GET", f"/origination/api/collateral-journey/holdings/{hid}/revaluations")
hrevals = must(st, hrevals, "holding revaluations")
check("an obligor-level holding's revaluations are enumerable per holding (the apply-gate is reachable)",
      any(r["id"] == hreval["id"] and r["confirmStatus"] == "APPLIED" for r in hrevals), str(hrevals))
st, app_scoped = call("GET", f"/origination/api/collateral-intel/{ref_a}/revaluations")
check("...and they are correctly ABSENT from the application-scoped listing (no deal to file under)",
      st == 200 and not any(r["id"] == hreval["id"] for r in (app_scoped or [])), "")

# ============================================================ 5. config-driven monitoring triggers
print("\n== 5. Monitoring triggers come from CONFIG — unconfigured = skipped; re-authoring moves them ==")
refresh_config()

# Staleness needs a holding whose valuation is ACTUALLY stale, and `hid` no longer is: section 4
# applied a revaluation to it, and review(apply=True) correctly refreshes valuationDate to the
# revaluation's effective date. That product behaviour is right — a holding that was just revalued
# is not stale — so asserting VALUATION_STALE on `hid` would be asserting a bug. The staleness
# assertions therefore run on a SECOND obligor-level holding that has never been revalued, and
# `hid` is used instead to prove the converse: the check runs and correctly stays silent.
#
# It carries no allocations and no insurance, so ALLOCATION_OVER_COVER / LTV_DRIFT / INSURANCE_EXPIRY
# cannot fire on it and the VALUATION_STALE assertions are not reading another trigger's side effects.
st, stale_holding = call("POST", "/origination/api/collateral-journey/holdings", {
    "counterpartyRef": cp_a["reference"], "counterpartyName": cp_a["legalName"],
    "jurisdiction": "IN-RBI", "collateralType": "PROPERTY",
    "description": "Warehouse, Plot 9 Bhiwandi (obligor-level, never revalued)",
    "marketValue": HOLDING_MV, "haircut": HOLDING_HAIRCUT, "currency": "INR",
    "valuationDate": STALE_VALUATION, "valuationSource": "Knight & Co Surveyors",
    "owner": "Promoter", "location": "Bhiwandi", "perfectionStatus": "IN_PROGRESS",
}, actor="collateral.analyst")
stale_holding = must(st, stale_holding, "create never-revalued obligor-level holding")
sid = stale_holding["id"]
check("a second obligor-level holding is created with a 400-day-old valuation and no revaluation",
      stale_holding.get("applicationId") is None and stale_holding["valuationDate"] == STALE_VALUATION,
      str(stale_holding.get("valuationDate")))

st, scan0 = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/monitoring/scan",
                 actor="credit.ops")
scan0 = must(st, scan0, "scan with no age threshold authored")
skipped_types = {s["triggerType"] for s in (scan0.get("checksSkipped") or [])}
check("with NO valuationMaxAgeDays authored, VALUATION_STALE is SKIPPED, not fired on a built-in default",
      "VALUATION_STALE" in skipped_types, str(scan0.get("checksSkipped")))
check("the skip names the config key that would enable the check",
      any(s["triggerType"] == "VALUATION_STALE" and s["configKey"] == "valuationMaxAgeDays"
          for s in (scan0.get("checksSkipped") or [])), str(scan0.get("checksSkipped")))
check("the scan is advisory and reports its scope deterministically",
      scan0.get("advisory") is True and scan0.get("holdingsScanned") == 1, str(scan0))
check("no VALUATION_STALE item exists while the threshold is unauthored",
      not triggers_for(hid, "VALUATION_STALE"), str(triggers_for(hid, "VALUATION_STALE")))

# The same holds for the genuinely-stale holding: a 400-day-old valuation raises NOTHING while the
# threshold is unauthored. Staleness is a config question, not an inherent property of the asset.
st, scan0s = call("POST", f"/origination/api/collateral-journey/holdings/{sid}/monitoring/scan",
                  actor="credit.ops")
scan0s = must(st, scan0s, "scan the stale holding with no age threshold authored")
check("a 400-day-old valuation raises NOTHING while valuationMaxAgeDays is unauthored",
      "VALUATION_STALE" in {s["triggerType"] for s in (scan0s.get("checksSkipped") or [])}
      and not triggers_for(sid, "VALUATION_STALE"),
      f"skipped={scan0s.get('checksSkipped')} items={triggers_for(sid, 'VALUATION_STALE')}")

# The ALLOCATION_OVER_COVER trigger needs no threshold — it is definitional — so it must already
# have fired off the down-revaluation above.
over_items = triggers_for(hid, "ALLOCATION_OVER_COVER")
check("ALLOCATION_OVER_COVER fired from the down-revaluation (definitional, no config needed)",
      len(over_items) == 1 and over_items[0]["severity"] == "BREACH"
      and over_items[0]["advisory"] is True, str(over_items))
check("...and it did NOT fire on the unallocated holding (no allocations, nothing to over-cover)",
      not triggers_for(sid, "ALLOCATION_OVER_COVER"), str(triggers_for(sid, "ALLOCATION_OVER_COVER")))

# --- author the threshold: the trigger must now FIRE ---
st, existing_master = call("GET", "/config/api/masters/COLLATERAL_MASTER")
existing_master = must(st, existing_master, "COLLATERAL_MASTER listing")
prop = next((r for r in existing_master
             if r.get("recordKey") == "PROPERTY" and r.get("status") == "ACTIVE"
             and not r.get("jurisdiction")), None)
if prop is None:
    print("  ERROR COLLATERAL_MASTER/PROPERTY not seeded"); sys.exit(1)
base_payload = copy.deepcopy(prop["payload"])

strict = copy.deepcopy(base_payload)
strict["valuationMaxAgeDays"] = 90
author_master("COLLATERAL_MASTER", "PROPERTY", strict, "strict valuation age (90d)")

st, scan1 = call("POST", f"/origination/api/collateral-journey/holdings/{sid}/monitoring/scan",
                 actor="credit.ops")
scan1 = must(st, scan1, "scan with a 90-day threshold")
check("authoring valuationMaxAgeDays=90 makes the check RUN (no longer skipped)",
      "VALUATION_STALE" in (scan1.get("checksRun") or [])
      and "VALUATION_STALE" not in {s["triggerType"] for s in (scan1.get("checksSkipped") or [])},
      f"run={scan1.get('checksRun')} skipped={scan1.get('checksSkipped')}")
stale = triggers_for(sid, "VALUATION_STALE")
check("VALUATION_STALE trigger FIRED from the configured threshold (400-day-old valuation vs 90)",
      len(stale) == 1 and stale[0]["status"] == "OPEN", str(stale))
check("the item records WHICH config raised it (threshold source + value), so it traces to the master",
      len(stale) == 1 and stale[0]["thresholdSource"] == "COLLATERAL_MASTER.valuationMaxAgeDays"
      and abs((stale[0]["thresholdValue"] or 0) - 90) < 1, str(stale and stale[0]))
check("the trigger is ADVISORY",
      len(stale) == 1 and stale[0]["advisory"] is True, str(stale and stale[0]))
check("the trigger raise is stamped SYSTEM on the append-only trail, never AI",
      any(e.get("eventType") == "COLLATERAL_TRIGGER_RAISED" and e.get("actorType") == "SYSTEM"
          for e in audit_for("Collateral", sid)), "")
check("no AI actor appears on any collateral-monitoring event for either holding",
      not any(e.get("eventType") in ("COLLATERAL_TRIGGER_RAISED", "COLLATERAL_MONITORING_SCANNED")
              and e.get("actorType") == "AI"
              for e in audit_for("Collateral", sid) + audit_for("Collateral", hid)), "")

# THE CONVERSE, and the reason this section needed a second holding: the SAME authored threshold,
# scanned against `hid`, must run and raise NOTHING — applying a revaluation legitimately refreshed
# that holding's valuationDate, so it is not stale. A suite that asserted staleness here would be
# asserting a defect.
st, scan1h = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/monitoring/scan",
                  actor="credit.ops")
scan1h = must(st, scan1h, "scan the revalued holding with a 90-day threshold")
hv_fresh = holding_view(hid)
check("the check RUNS on the revalued holding but raises nothing — an applied revaluation refreshes "
      "the valuation date, so the holding is genuinely not stale",
      "VALUATION_STALE" in (scan1h.get("checksRun") or [])
      and not triggers_for(hid, "VALUATION_STALE"),
      f"run={scan1h.get('checksRun')} items={triggers_for(hid, 'VALUATION_STALE')}")
check("...and that is because the apply moved the valuation date forward, not because the check is inert",
      hv_fresh is not None and hv_fresh.get("valuationDate") != STALE_VALUATION,
      str(hv_fresh and hv_fresh.get("valuationDate")))

# THE ADVISORY INVARIANT for a trigger: it raised an item and moved nothing.
check("firing a trigger moved NO figure — market value, haircut and perfection status unchanged",
      abs((holding_mv(sid) or 0) - HOLDING_MV) < 1
      and abs((holding_view(sid) or {}).get("haircut", 0) - HOLDING_HAIRCUT) < 1e-9
      and (holding_view(sid) or {}).get("perfectionStatus") == "IN_PROGRESS",
      str(holding_view(sid)))

# --- idempotency: a re-scan refreshes the SAME item, it does not duplicate it ---
st, scan2 = call("POST", f"/origination/api/collateral-journey/holdings/{sid}/monitoring/scan",
                 actor="credit.ops")
scan2 = must(st, scan2, "re-scan")
again = triggers_for(sid, "VALUATION_STALE")
check("a re-scan REFRESHES the open item rather than duplicating it (same id, occurrences up)",
      len(again) == 1 and again[0]["id"] == stale[0]["id"] and again[0]["occurrences"] >= 2,
      str(again))
check("the re-scan reports the item as refreshed, and raises nothing new",
      scan2.get("refreshed", 0) >= 1 and scan2.get("raised", 0) == 0, str(scan2))

# --- a human can acknowledge the advisory item ---
st, acked = call("POST",
    f"/origination/api/collateral-journey/monitoring/{stale[0]['id']}/acknowledge",
    {"note": "revaluation instructed"}, actor="credit.officer")
acked = must(st, acked, "acknowledge trigger")
check("a named human can ACKNOWLEDGE the advisory item (HUMAN-stamped)",
      acked["status"] == "ACKNOWLEDGED" and acked["acknowledgedBy"] == "credit.officer"
      and any(e.get("eventType") == "COLLATERAL_TRIGGER_ACKNOWLEDGED" and e.get("actorType") == "HUMAN"
              for e in audit_for("Collateral", sid)), str(acked))
hv_ack = holding_view(sid)
check("acknowledging VISIBLY moves the counters — out of open, into acknowledged (not a no-op)",
      hv_ack is not None and hv_ack["acknowledgedTriggers"] >= 1
      and hv_ack["openTriggers"] == len([t for t in hv_ack["triggers"] if t["status"] == "OPEN"]),
      f"open={hv_ack and hv_ack.get('openTriggers')} ack={hv_ack and hv_ack.get('acknowledgedTriggers')}")
check("the acknowledged item is still LISTED on the holding (acknowledged != hidden)",
      hv_ack is not None
      and any(t["id"] == stale[0]["id"] and t["status"] == "ACKNOWLEDGED" for t in hv_ack["triggers"]),
      str(hv_ack and [(t["id"], t["status"]) for t in hv_ack["triggers"]]))

# --- RE-AUTHOR the threshold: the SAME trigger must RESOLVE ---
lenient = copy.deepcopy(base_payload)
lenient["valuationMaxAgeDays"] = 3650
author_master("COLLATERAL_MASTER", "PROPERTY", lenient, "lenient valuation age (3650d)")

st, scan3 = call("POST", f"/origination/api/collateral-journey/holdings/{sid}/monitoring/scan",
                 actor="credit.ops")
scan3 = must(st, scan3, "scan after re-authoring the threshold")
check("RE-AUTHORING the threshold (90 -> 3650 days) RESOLVES the trigger — config moves it both ways",
      scan3.get("resolved", 0) >= 1 and not triggers_for(sid, "VALUATION_STALE"),
      f"resolved={scan3.get('resolved')} open={triggers_for(sid, 'VALUATION_STALE')}")
st, all_items = call("GET", f"/origination/api/collateral-journey/holdings/{sid}/monitoring")
closed = [r for r in (all_items or []) if r["triggerType"] == "VALUATION_STALE"
          and r["status"] == "CLOSED"]
check("the resolved item is CLOSED by the system (history kept, not deleted)",
      len(closed) == 1 and closed[0]["closedBy"] == "system", str(closed))

# Restore the seeded PROPERTY payload so the suite leaves the master as it found it.
author_master("COLLATERAL_MASTER", "PROPERTY", base_payload, "restore seeded PROPERTY payload")

# --- insurance expiry: the same config-driven pattern, on a different attribute ---
print("\n-- insurance expiry: captured cover + configured warning window --")
expiring = (TODAY + datetime.timedelta(days=10)).isoformat()
st, insured = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/insurance", {
    "policyRef": "AXAIN-778899", "insurerName": "AXA Insurance", "expiry": expiring},
    actor="collateral.analyst")
insured = must(st, insured, "capture insurance")
check("insurance cover persists on the holding (policy / insurer / expiry)",
      insured["insurancePolicyRef"] == "AXAIN-778899" and insured["insuranceExpiry"] == expiring,
      str(insured.get("insuranceExpiry")))

with_ins = copy.deepcopy(base_payload)
with_ins["insuranceExpiryWarnDays"] = 30
author_master("COLLATERAL_MASTER", "PROPERTY", with_ins, "insurance warning window (30d)")
st, scan4 = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/monitoring/scan",
                 actor="credit.ops")
scan4 = must(st, scan4, "scan with an insurance window")
ins_items = triggers_for(hid, "INSURANCE_EXPIRY")
check("INSURANCE_EXPIRY fires from the configured window (expiry in 10 days vs a 30-day window)",
      len(ins_items) == 1 and ins_items[0]["severity"] == "WARN"
      and ins_items[0]["thresholdSource"] == "COLLATERAL_MASTER.insuranceExpiryWarnDays",
      str(ins_items))
author_master("COLLATERAL_MASTER", "PROPERTY", base_payload, "restore seeded PROPERTY payload (2)")

# --- LTV_DRIFT is config-driven as well, and reports WHERE its threshold came from ---
print("\n-- LTV drift: the authored threshold, with truthful provenance on the raised item --")
# Exposure 55,000,000 against a 90,000,000 market value = LTV 0.611 — under the shipped 0.80
# default, so nothing fires; authoring 0.50 must make it fire.
check("no LTV_DRIFT item while the LTV (0.611) sits under the effective threshold",
      not triggers_for(hid, "LTV_DRIFT"), str(triggers_for(hid, "LTV_DRIFT")))
tight_ltv = copy.deepcopy(base_payload)
tight_ltv["ltvThreshold"] = 0.50
author_master("COLLATERAL_MASTER", "PROPERTY", tight_ltv, "tight LTV threshold (0.50)")
must(*call("POST", f"/origination/api/collateral-journey/holdings/{hid}/monitoring/scan",
           actor="credit.ops"), "scan with a tight LTV threshold")
ltv_items = triggers_for(hid, "LTV_DRIFT")
check("authoring ltvThreshold=0.50 makes LTV_DRIFT fire (0.611 > 0.50)",
      len(ltv_items) == 1 and abs((ltv_items[0]["thresholdValue"] or 0) - 0.50) < 1e-9, str(ltv_items))
check("the item claims COLLATERAL_MASTER provenance ONLY because the master really carries it",
      len(ltv_items) == 1 and ltv_items[0]["thresholdSource"] == "COLLATERAL_MASTER.ltvThreshold",
      str(ltv_items and ltv_items[0].get("thresholdSource")))
check("the LTV trigger moved no figure either (market value still 90,000,000)",
      abs((holding_mv(hid) or 0) - 90_000_000) < 1, str(holding_mv(hid)))
author_master("COLLATERAL_MASTER", "PROPERTY", base_payload, "restore seeded PROPERTY payload (3)")
must(*call("POST", f"/origination/api/collateral-journey/holdings/{hid}/monitoring/scan",
           actor="credit.ops"), "scan after restoring the LTV threshold")
check("removing the authored ltvThreshold resolves the LTV item (back under the shipped default)",
      not triggers_for(hid, "LTV_DRIFT"), str(triggers_for(hid, "LTV_DRIFT")))

# ============================================================ 6. climate risk
print("\n== 6. Climate risk — persists with provenance, advisory until a SECOND human confirms ==")
author_master("CODE_VALUE", "CLIMATE_PHYSICAL_RISK_BAND", {
    "domain": "CLIMATE_PHYSICAL_RISK_BAND", "label": "Climate physical-risk bands",
    "values": [{"code": "LOW", "label": "Low", "sortOrder": 0},
               {"code": "MEDIUM", "label": "Medium", "sortOrder": 1},
               {"code": "HIGH", "label": "High", "sortOrder": 2}]},
    "climate physical band set")

st, off_band = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/climate", {
    "physicalBand": "APOCALYPTIC", "source": "vendor model v3"}, actor="esg.analyst")
check("a band OUTSIDE the governed CODE_VALUE band set is refused (400) — bands are config, not code",
      st == 400 and "governed" in str((off_band or {}).get("message", "")), f"{st} {off_band}")

st, no_src = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/climate", {
    "physicalBand": "HIGH"}, actor="esg.analyst")
check("a climate assessment with NO provenance is refused (source is mandatory)",
      st in (400, 422), f"{st} {no_src}")

st, climate = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/climate", {
    "physicalBand": "HIGH", "transitionBand": "ELEVATED", "hazard": "FLOOD",
    "source": "Munich Re physical-risk report MR-2026-114", "asOf": TODAY.isoformat()},
    actor="esg.analyst")
climate = must(st, climate, "capture climate")
check("climate attributes persist WITH provenance (band, hazard, source, band set, as-of, capturer)",
      climate["climatePhysicalBand"] == "HIGH" and climate["climateTransitionBand"] == "ELEVATED"
      and climate["climateHazard"] == "FLOOD"
      and climate["climateSource"] == "Munich Re physical-risk report MR-2026-114"
      and climate["climateBandDomain"] == "CLIMATE_PHYSICAL_RISK_BAND"
      and climate["climateAsOf"] == TODAY.isoformat()
      and climate["climateCapturedBy"] == "esg.analyst", str(climate))
hv = holding_view(hid)
check("the assessment reads back ADVISORY (non-authoritative) until confirmed",
      hv is not None and hv["climate"]["advisory"] is True
      and hv["climate"]["confirmedBy"] is None, str(hv and hv.get("climate")))

st, self_confirm = call("POST",
    f"/origination/api/collateral-journey/holdings/{hid}/climate/confirm",
    {"note": "self"}, actor="esg.analyst")
check("SoD — the capturer may not confirm their own climate assessment (403)",
      st == 403, f"{st} {self_confirm}")

st, confirmed = call("POST",
    f"/origination/api/collateral-journey/holdings/{hid}/climate/confirm",
    {"note": "reviewed against the flood-zone map"}, actor="credit.officer")
confirmed = must(st, confirmed, "confirm climate")
check("a SECOND named human confirms, and the assessment stops being advisory",
      confirmed["climateConfirmedBy"] == "credit.officer"
      and (holding_view(hid) or {})["climate"]["advisory"] is False, str(confirmed))
check("the confirm is HUMAN-stamped on the trail",
      any(e.get("eventType") == "COLLATERAL_CLIMATE_CONFIRMED" and e.get("actorType") == "HUMAN"
          for e in audit_for("Collateral", hid)), "")

st, recapture = call("POST", f"/origination/api/collateral-journey/holdings/{hid}/climate", {
    "physicalBand": "MEDIUM", "source": "Munich Re physical-risk report MR-2026-220"},
    actor="esg.analyst")
recapture = must(st, recapture, "re-capture climate")
check("a RE-CAPTURE invalidates the old confirmation (a sign-off cannot be inherited by new figures)",
      recapture["climateConfirmedBy"] is None
      and (holding_view(hid) or {})["climate"]["advisory"] is True, str(recapture))
check("a PARTIAL re-capture (physical only) does NOT wipe the transition band a human had confirmed",
      recapture["climatePhysicalBand"] == "MEDIUM"
      and recapture["climateTransitionBand"] == "ELEVATED",
      f"physical={recapture.get('climatePhysicalBand')} transition={recapture.get('climateTransitionBand')}")

check("climate work moved NO figure — the holding's market value is untouched",
      abs((holding_mv(hid) or 0) - 90_000_000) < 1, str(holding_mv(hid)))

# A TRANSITION-ONLY assessment is a valid capture, and must read as advisory too — testing only the
# physical band once reported such a holding as authoritative while nobody had confirmed anything.
st, trans_only = call("POST", f"/origination/api/collateral-journey/holdings/{dcid}/climate", {
    "transitionBand": "HIGH_CARBON", "source": "internal transition-risk screen TR-9"},
    actor="esg.analyst")
trans_only = must(st, trans_only, "transition-only climate capture")
dc_climate = (holding_view(dcid) or {}).get("climate") or {}
check("a TRANSITION-ONLY assessment persists and reads ADVISORY (not silently authoritative)",
      trans_only["climatePhysicalBand"] is None
      and trans_only["climateTransitionBand"] == "HIGH_CARBON"
      and dc_climate.get("advisory") is True, str(dc_climate))
check("its band set records UNCONFIGURED — no CLIMATE_TRANSITION_RISK_BAND set is authored, so "
      "nothing validated it",
      dc_climate.get("bandDomain") == "UNCONFIGURED", str(dc_climate.get("bandDomain")))

# ============================================================ 7. cash margin for derivatives
print("\n== 7. Cash margin for derivatives — its own shape, its own lien/mark treatment ==")
st, margin = call("POST", "/origination/api/collateral-journey/cash-margins", {
    "counterpartyRef": cp_a["reference"], "counterpartyName": cp_a["legalName"],
    "jurisdiction": "IN-RBI", "currency": "INR", "marginType": "INITIAL",
    "derivativeRef": "DRV-IRS-90210", "derivativeProduct": "IRS", "csaReference": "CSA-2026-04",
    "lodgedAmount": 12_000_000, "markToMarketExposure": 4_000_000, "asOf": TODAY.isoformat(),
    "note": "initial margin under the CSA"}, actor="treasury.ops")
margin = must(st, margin, "lodge cash margin")
mid = margin["id"]
mcid = margin["collateralId"]
check("cash margin is modelled DISTINCTLY — derivative / product / CSA / margin type on its own row",
      margin["derivativeRef"] == "DRV-IRS-90210" and margin["derivativeProduct"] == "IRS"
      and margin["csaReference"] == "CSA-2026-04" and margin["marginType"] == "INITIAL",
      str(margin))
mv = must(*call("GET", f"/origination/api/collateral-journey/cash-margins/{mid}"), "margin view")
check("the holding is a CASH_MARGIN shape held at face (no haircut) with the MARK as its cover test",
      abs(mv["lodgedAmount"] - 12_000_000) < 1 and abs(mv["markToMarketExposure"] - 4_000_000) < 1
      and abs(mv["coverage"] - 8_000_000) < 1 and mv["covered"] is True, str(mv))
hvm = holding_view(mcid)
check("its parent holding is typed CASH_MARGIN, obligor-level, with a zero haircut",
      hvm is not None and hvm["collateralType"] == "CASH_MARGIN" and hvm["obligorLevel"] is True
      and abs(hvm["haircut"]) < 1e-9, str(hvm and hvm.get("collateralType")))
check("lien starts UNMARKED and the holding is therefore NOT perfected",
      mv["lienStatus"] == "UNMARKED" and hvm["perfectionStatus"] == "NOT_PERFECTED",
      f"{mv.get('lienStatus')} / {hvm.get('perfectionStatus')}")

st, self_lien = call("POST", f"/origination/api/collateral-journey/cash-margins/{mid}/lien",
                     {"lienReference": "LIEN-1"}, actor="treasury.ops")
check("SoD — the actor who lodged the margin may not also mark the lien (403)",
      st == 403, f"{st} {self_lien}")

st, lien = call("POST", f"/origination/api/collateral-journey/cash-margins/{mid}/lien",
                {"lienReference": "LIEN-DRV-90210"}, actor="loan.ops")
lien = must(st, lien, "mark lien")
check("a second named human marks the lien, which perfects the cash",
      lien["lienStatus"] == "LIEN_MARKED" and lien["lienMarkedBy"] == "loan.ops"
      and (holding_view(mcid) or {})["perfectionStatus"] == "PERFECTED", str(lien))

# Marking the derivative past the lodged cash: a deterministic shortfall, and a trigger.
st, marked = call("POST", f"/origination/api/collateral-journey/cash-margins/{mid}/mark",
                  {"markToMarketExposure": 15_000_000, "asOf": TODAY.isoformat(),
                   "note": "rates moved"}, actor="treasury.ops")
marked = must(st, marked, "re-mark margin")
mv2 = must(*call("GET", f"/origination/api/collateral-journey/cash-margins/{mid}"), "margin view 2")
check("re-marking the derivative produces a deterministic shortfall (15m mark vs 12m lodged = 3m)",
      abs(mv2["shortfall"] - 3_000_000) < 1 and mv2["covered"] is False, str(mv2))
check("re-marking the derivative did NOT move the lodged cash (the market value is untouched)",
      abs((holding_mv(mcid) or 0) - 12_000_000) < 1, str(holding_mv(mcid)))

st, mscan = call("POST", f"/origination/api/collateral-journey/holdings/{mcid}/monitoring/scan",
                 actor="credit.ops")
mscan = must(st, mscan, "scan the margin holding")
mitems = triggers_for(mcid, "MARGIN_SHORTFALL")
check("MARGIN_SHORTFALL trigger fires on the uncovered margin (advisory, BREACH)",
      len(mitems) == 1 and mitems[0]["severity"] == "BREACH" and mitems[0]["advisory"] is True,
      str(mitems))
check("that trigger moved no figure either — the lodged cash is still 12,000,000",
      abs((holding_mv(mcid) or 0) - 12_000_000) < 1, str(holding_mv(mcid)))

# ============================================================ 8. collateral 360
print("\n== 8. Collateral 360 — every holding, its cover, its climate and its open triggers ==")
st, three60 = call("GET",
    f"/origination/api/collateral-journey/obligors/{cp_a['reference']}/360")
three60 = must(st, three60, "obligor 360")
ids = {x["id"] for x in three60["holdingsDetail"]}
check("the 360 covers the obligor-level property, the cash margin AND the deal-scoped collateral",
      hid in ids and mcid in ids and dcid in ids, str(sorted(ids)))
check("deal-scoped holdings are counted as such (the obligor anchor really reaches deal collateral)",
      three60["dealScopedHoldings"] >= 1 and three60["obligorLevelHoldings"] >= 2
      and three60["holdings"] == three60["dealScopedHoldings"] + three60["obligorLevelHoldings"],
      f"deal={three60.get('dealScopedHoldings')} obligor={three60.get('obligorLevelHoldings')}")
check("360 totals are deterministic (market value / effective value / allocated / headroom)",
      abs(three60["totalMarketValue"]
          - sum(x["marketValue"] for x in three60["holdingsDetail"])) < 1
      and abs(three60["allocationHeadroom"]
              - (three60["totalEffectiveValue"] - three60["totalAllocated"])) < 1, str(three60))
check("360 reports the climate profile (assessed vs confirmed) and the cash-margin shortfall",
      three60["climateAssessed"] >= 1 and three60["cashMarginHoldings"] == 1
      and abs(three60["cashMarginShortfall"] - 3_000_000) < 1, str(three60))
check("360 counts the open advisory triggers and groups them by type + severity",
      three60["openTriggers"] >= 2 and isinstance(three60["triggersByType"], dict)
      and isinstance(three60["triggersBySeverity"], dict), str(three60.get("triggersByType")))

# ============================================================ 9. lifecycle guards
print("\n== 9. Lifecycle guards on the independent holding ==")
st, del_allocated = call("DELETE", f"/origination/api/collateral-journey/holdings/{hid}",
                         actor="collateral.analyst")
check("an allocated holding cannot be deleted (409) — releasing the slices is a separate human act",
      st == 409, f"{st} {del_allocated}")
st, legacy_delete = call("DELETE", f"/origination/api/applications/collaterals/{hid}",
                         actor="analyst.user")
check("the deal-structure DELETE refuses an obligor-level holding and names the journey route (400)",
      st == 400 and "collateral-journey" in str((legacy_delete or {}).get("message", "")),
      f"{st} {legacy_delete}")
check("the holding survived both refused deletes",
      holding_view(hid) is not None, "")

# (6) The haircut IS the allocation cap, so the descriptive PATCH must not be able to move it.
st, hc_patch = call("PATCH", f"/origination/api/applications/collaterals/{hid}",
                    {"haircut": 0.60}, actor="analyst.user")
check("the descriptive PATCH refuses a HAIRCUT change on an obligor-level holding (400) — that "
      "field sets the allocation cap",
      st == 400 and "allocation cap" in str((hc_patch or {}).get("message", "")), f"{st} {hc_patch}")
st, fac_patch = call("PATCH", f"/origination/api/applications/collaterals/{hid}",
                     {"facilityId": fac_id}, actor="analyst.user")
check("the descriptive PATCH refuses a facilityId on a holding that belongs to no deal (400)",
      st == 400, f"{st} {fac_patch}")
check("neither refusal changed the holding (haircut still 40%, still obligor-level)",
      abs((holding_view(hid) or {}).get("haircut", 0) - HOLDING_HAIRCUT) < 1e-9
      and (holding_view(hid) or {}).get("facilityId") is None, str(holding_view(hid)))

# The governed haircut path re-checks the live allocations: 55,000,000 is allocated, and a 60%
# haircut would leave only 36,000,000 of cover.
st, bad_hc = call("PATCH", f"/origination/api/collateral-journey/holdings/{hid}/haircut",
                  {"haircut": 0.60, "note": "attempt"}, actor="collateral.analyst")
check("the GOVERNED haircut change is refused while the live allocations would no longer fit (400)",
      st == 400 and "Haircut change refused" in str((bad_hc or {}).get("message", "")), f"{st} {bad_hc}")
st, good_hc = call("PATCH", f"/origination/api/collateral-journey/holdings/{hid}/haircut",
                   {"haircut": 0.35, "note": "revised supervisory haircut"}, actor="collateral.analyst")
good_hc = must(st, good_hc, "governed haircut change")
check("a haircut change that still covers the live allocations is applied and HUMAN-audited",
      abs(good_hc["haircut"] - 0.35) < 1e-9
      and any(e.get("eventType") == "COLLATERAL_HAIRCUT_CHANGED" and e.get("actorType") == "HUMAN"
              for e in audit_for("Collateral", hid)), str(good_hc))
check("the haircut change did NOT move the market value (it is not a valuation)",
      abs((holding_mv(hid) or 0) - 90_000_000) < 1, str(holding_mv(hid)))

# (8) A cash-margin holding must not be permanently undeletable.
st, del_marked = call("DELETE", f"/origination/api/collateral-journey/cash-margins/{mid}",
                      actor="treasury.ops")
check("a margin whose lien is still MARKED cannot be deleted (409)", st == 409, f"{st} {del_marked}")

# Releasing the lien withdraws enforceable cover, un-perfects the holding, AND is the precondition
# for deleting the record. Without SoD here one actor could mark a lien, release it and delete the
# evidence the bank ever held cover — so the marker does not get to reverse their own sign-off.
st, self_release = call("POST", f"/origination/api/collateral-journey/cash-margins/{mid}/lien/release",
                        {"note": "same actor"}, actor="loan.ops")
check("SoD — the actor who MARKED the lien may not also release it (403)",
      st == 403, f"{st} {self_release}")
mv_still = must(*call("GET", f"/origination/api/collateral-journey/cash-margins/{mid}"),
                "margin view after the refused release")
check("the refused release left the lien MARKED and the holding still PERFECTED",
      mv_still["lienStatus"] == "LIEN_MARKED"
      and (holding_view(mcid) or {})["perfectionStatus"] == "PERFECTED",
      f"{mv_still.get('lienStatus')} / {(holding_view(mcid) or {}).get('perfectionStatus')}")

released = must(*call("POST", f"/origination/api/collateral-journey/cash-margins/{mid}/lien/release",
                      {"note": "derivative closed out"}, actor="treasury.ops"),
                "release the lien")
check("a THIRD named human releases the lien, which un-perfects the holding (HUMAN-stamped)",
      released["lienStatus"] == "RELEASED" and released["lienReleasedBy"] == "treasury.ops"
      and (holding_view(mcid) or {})["perfectionStatus"] == "NOT_PERFECTED"
      and any(e.get("eventType") == "CASH_MARGIN_LIEN_RELEASED" and e.get("actorType") == "HUMAN"
              for e in audit_for("Collateral", mcid)), str(released))
check("releasing the lien moved NO figure — the lodged cash is still 12,000,000",
      abs((holding_mv(mcid) or 0) - 12_000_000) < 1, str(holding_mv(mcid)))
st, del_margin = call("DELETE", f"/origination/api/collateral-journey/cash-margins/{mid}",
                      actor="treasury.ops")
check("with the lien released the margin detail deletes", st == 200, f"{st} {del_margin}")
st, del_holding = call("DELETE", f"/origination/api/collateral-journey/holdings/{mcid}",
                       actor="treasury.ops")
check("and the parent CASH_MARGIN holding is then deletable (not permanently stuck)",
      st == 200, f"{st} {del_holding}")
st, gone = call("GET", f"/origination/api/collateral-journey/holdings/{mcid}")
check("the deleted holding is gone (404)", st == 404, f"{st}")
st, orphans = call("GET", f"/origination/api/collateral-journey/obligors/{cp_a['reference']}/monitoring")
check("its live monitoring items were CLOSED, not left as un-actionable open work on a dead holding",
      st == 200 and all(r["status"] == "CLOSED"
                        for r in (orphans or []) if r["collateralId"] == mcid),
      str([(r["id"], r["status"]) for r in (orphans or []) if r["collateralId"] == mcid]))

# ============================================================ 10. closing invariants
print("\n== 10. CLOSING INVARIANTS — deterministic figures byte-identical across the whole run ==")
det1_a = det_snapshot(ref_a)
det1_b = det_snapshot(ref_b)
check("deal A authoritative rating (modelGrade / finalGrade / PD) UNCHANGED by the whole journey",
      det1_a is not None and det0_a is not None
      and (det1_a["modelGrade"], det1_a["finalGrade"], det1_a["pd"])
      == (det0_a["modelGrade"], det0_a["finalGrade"], det0_a["pd"]), f"{det0_a} -> {det1_a}")
check("deal A booked capital (RWA / capital required / applied risk weight) UNCHANGED",
      det1_a is not None and det0_a is not None
      and (det1_a["rwa"], det1_a["capitalRequired"], det1_a["appliedRiskWeight"])
      == (det0_a["rwa"], det0_a["capitalRequired"], det0_a["appliedRiskWeight"]),
      f"{det0_a} -> {det1_a}")
check("deal B rating + capital UNCHANGED although its cover was allocated, re-allocated and released",
      det1_b is not None and det0_b is not None and det1_b == det0_b, f"{det0_b} -> {det1_b}")

# The deal envelope may only have moved by the ONE deal-scoped collateral this suite confirmed
# plus that collateral's applied revaluation — never by any obligor-level or allocation work.
env3_a = envelope_totals(ref_a)
check("deal A envelope gained exactly the ONE human-confirmed deal-scoped collateral",
      env3_a is not None and env0_a is not None and env3_a[0] == env0_a[0] + 1,
      f"{env0_a} -> {env3_a}")

# marketValue still has exactly one write path: prove every journey endpoint left it alone.
mv_deal = deal_collateral_mv(ref_a, dcid)
mv_hold = holding_mv(hid)
check("FINAL: every surviving market value equals exactly what its human apply-gate set — "
      "no journey endpoint became a second write path",
      abs((mv_deal or 0) - 20_000_000) < 1 and abs((mv_hold or 0) - 90_000_000) < 1,
      f"deal={mv_deal} holding={mv_hold}")

st, revals = call("GET", f"/origination/api/collateral-intel/{ref_a}/revaluations")
applied_rows = [r for r in (revals or []) if r.get("confirmStatus") == "APPLIED"]
check("every market-value movement in this run has an APPLIED revaluation row behind it",
      len(applied_rows) >= 1
      and all(r.get("reviewedBy") and r.get("reviewedBy") != r.get("triggeredBy")
              for r in applied_rows), str([(r.get("triggeredBy"), r.get("reviewedBy")) for r in applied_rows]))

print(f"\n== collateral journey: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
