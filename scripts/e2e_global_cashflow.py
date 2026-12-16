#!/usr/bin/env python3
"""
Global / combined cash-flow (relationship consolidated debt-service) — e2e.

portfolio-service gained a DETERMINISTIC relationship consolidation: for a borrower group it
pulls each member's latest CONFIRMED spread figures (revenue, an EBITDA proxy, CFO, and total
debt service = interest expense + current-portion LTD) via best-effort upstream reads and
consolidates them into a combined coverage view with a per-member contribution breakdown:

    combinedRevenue     = Σ member REVENUE
    combinedEbitda      = Σ member (REVENUE − COGS − OPERATING_EXPENSES)
    combinedCfo         = Σ member CFO
    combinedDebtService = Σ member (INTEREST_EXPENSE + CURRENT_PORTION_LTD)
    combinedDscr        = combinedCfo ÷ combinedDebtService

It is a read-side consolidation: it NEVER writes to any member's spread / rating / exposure.

Fixture — a group of 2 members with KNOWN latest-period spreads:
  member A  REVENUE 5.0e9  COGS 3.0e9  OPEX 0.8e9  INT 0.12e9  CPLTD 0.18e9  CFO 0.9e9
            -> EBITDA 1.2e9 · debt service 0.30e9 · DSCR 3.00
  member B  REVENUE 3.0e9  COGS 1.8e9  OPEX 0.5e9  INT 0.08e9  CPLTD 0.12e9  CFO 0.5e9
            -> EBITDA 0.7e9 · debt service 0.20e9 · DSCR 2.50
  combined  REVENUE 8.0e9 · EBITDA 1.9e9 · CFO 1.4e9 · debt service 0.50e9 · DSCR 2.80

Proves: combined DSCR = combined CFO ÷ combined debt service (hand-computed 2.80); combined
revenue = sum of members; per-member contributions are the exact confirmed-spread figures;
GLOBAL_CASHFLOW_CONSOLIDATED stamped SYSTEM (deterministic, never AI); GET-by-ref + list; and
the INVARIANT — each member's authoritative spread is BYTE-IDENTICAL after the consolidation.
Section 5b: a group with an INR and an AED member is combined in ONE currency (the book reporting
currency, INR) at limit-service's governed FX, the rate recorded; it used to add them as one unit.
"""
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


def approx(a, b, tol=1.0):
    return a is not None and b is not None and abs(a - b) < tol


def line(v):
    return {"value": v, "sourceDocument": "gcf.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, intexp, cpltd, cfo, currency="INR"):
    """Latest-period spread with explicit lines so the hand-computation is exact."""
    return {"label": label, "gaap": "IND_AS", "currency": currency, "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.02),
        "TOTAL_ASSETS": line(rev * 1.2), "CURRENT_ASSETS": line(rev * 0.5), "CASH": line(rev * 0.1),
        "CURRENT_LIABILITIES": line(rev * 0.25), "SHORT_TERM_DEBT": line(cpltd * 2.0),
        "LONG_TERM_DEBT": line(rev * 0.2), "CURRENT_PORTION_LTD": line(cpltd),
        "NET_WORTH": line(rev * 0.5), "CFO": line(cfo)}}


def member(suffix, rev, cogs, opex, intexp, cpltd, cfo, currency="INR"):
    """cp -> app -> spread (latest = the KNOWN period) -> confirm. Returns (id, ref)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"GCF {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"GCF{suffix}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.alice")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 1_000_000_000, "currency": currency, "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 1_500_000_000, "secured": True}, actor="rm.alice")
    ref = must(st, app, "app")["reference"]
    # FY2024 (ordinal 0) is the latest, KNOWN period; FY2023 is filler and does not affect `latest`.
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", rev, cogs, opex, intexp, cpltd, cfo, currency),
        period("FY2023", rev * 0.9, cogs * 0.9, opex * 0.9, intexp * 1.1, cpltd * 1.1, cfo * 0.9, currency),
    ]}, actor="analyst.user")[:2], "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")[:2], "confirm")
    return cp["id"], ref


def latest_fin(ref):
    st, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
    ci = must(st, ci, "credit-inputs")
    return ci.get("latestFinancials", {})


# ============================================================ 0. build a 2-member group with KNOWN spreads
print("== 0. Build a 2-member borrower group with KNOWN confirmed spreads ==")
a_id, a_ref = member("A", 5.0e9, 3.0e9, 0.8e9, 0.12e9, 0.18e9, 0.9e9)   # EBITDA 1.2e9 · DS 0.30e9 · CFO 0.9e9
b_id, b_ref = member("B", 3.0e9, 1.8e9, 0.5e9, 0.08e9, 0.12e9, 0.5e9)   # EBITDA 0.7e9 · DS 0.20e9 · CFO 0.5e9

st, grp = call("POST", "/counterparty/api/initiation/groups",
               {"name": "GlobalCashflow Test Group", "groupRmId": "rm.group", "country": "IN",
                "multiCountry": False}, actor="rm.alice")
grp = must(st, grp, "group")
gref = grp["reference"]
for cid in (a_id, b_id):
    must(*call("POST", f"/counterparty/api/initiation/counterparties/{cid}/group/{grp['id']}", actor="rm.alice")[:2], "tag")

# INVARIANT baseline: each member's authoritative spread BEFORE the consolidation.
fin_before = {a_ref: json.dumps(latest_fin(a_ref), sort_keys=True),
              b_ref: json.dumps(latest_fin(b_ref), sort_keys=True)}

# ============================================================ 1. consolidate
print("\n== 1. Consolidate group cash-flow (deterministic) ==")
st, gcf = call("POST", "/portfolio/api/portfolio/global-cashflow", {"groupReference": gref}, actor="portfolio.manager")
gcf = must(st, gcf, "consolidate")
check("gcfRef generated GCF-XXXXXX + advisory",
      gcf["gcfRef"].startswith("GCF-") and len(gcf["gcfRef"]) == 10 and gcf["advisory"] is True, str(gcf.get("gcfRef")))
check("both members considered and included",
      gcf["membersConsidered"] == 2 and gcf["membersIncluded"] == 2, str(gcf)[:160])
check("no fail-soft skips (both members readable + confirmed)",
      (gcf.get("warnings") or []) == [], str(gcf.get("warnings")))

# ============================================================ 2. deterministic combined figures
print("\n== 2. Combined figures = deterministic sums; combined DSCR = combined CFO / combined debt service ==")
check("combinedRevenue = Σ members = 8.0e9", approx(gcf["combinedRevenue"], 8.0e9), gcf["combinedRevenue"])
check("combinedEbitda = Σ EBITDA proxy = 1.9e9", approx(gcf["combinedEbitda"], 1.9e9), gcf["combinedEbitda"])
check("combinedCfo = Σ CFO = 1.4e9", approx(gcf["combinedCfo"], 1.4e9), gcf["combinedCfo"])
check("combinedDebtService = Σ (INT + CPLTD) = 0.5e9", approx(gcf["combinedDebtService"], 0.5e9), gcf["combinedDebtService"])
# combined DSCR: equals the returned CFO / debt service AND the hand-computed 2.80.
expected_dscr = gcf["combinedCfo"] / gcf["combinedDebtService"]
check("combinedDscr = combinedCfo ÷ combinedDebtService (self-consistent)",
      approx(gcf["combinedDscr"], expected_dscr, 1e-6), f"{gcf['combinedDscr']} vs {expected_dscr}")
check("combinedDscr = hand-computed 2.80", approx(gcf["combinedDscr"], 2.80, 1e-6), gcf["combinedDscr"])

# per-member contributions carry the exact confirmed-spread figures. Each member is keyed by its
# counterparty `ref`; the app reference we tracked above is exposed as `applicationRef`, so key on that.
by_ref = {m["applicationRef"]: m for m in gcf["members"]}
ma, mb = by_ref.get(a_ref), by_ref.get(b_ref)
check("member A contribution = its exact spread (rev 5.0e9, EBITDA 1.2e9, CFO 0.9e9, DS 0.30e9, DSCR 3.00)",
      ma and approx(ma["revenue"], 5.0e9) and approx(ma["ebitda"], 1.2e9) and approx(ma["cfo"], 0.9e9)
      and approx(ma["debtService"], 0.30e9) and approx(ma["dscr"], 3.00, 1e-6), str(ma))
check("member B contribution = its exact spread (rev 3.0e9, EBITDA 0.7e9, CFO 0.5e9, DS 0.20e9, DSCR 2.50)",
      mb and approx(mb["revenue"], 3.0e9) and approx(mb["ebitda"], 0.7e9) and approx(mb["cfo"], 0.5e9)
      and approx(mb["debtService"], 0.20e9) and approx(mb["dscr"], 2.50, 1e-6), str(mb))
check("per-member revenue sums to combinedRevenue",
      approx(ma["revenue"] + mb["revenue"], gcf["combinedRevenue"]), "member revenues do not sum")

# ============================================================ 3. GET by ref + list
print("\n== 3. GET by ref + list ==")
st, got = call("GET", f"/portfolio/api/portfolio/global-cashflow/{gcf['gcfRef']}")
got = must(st, got, "get by ref")
check("fetchable by gcfRef with identical combined figures",
      got["gcfRef"] == gcf["gcfRef"] and approx(got["combinedDscr"], gcf["combinedDscr"], 1e-9), str(got.get("gcfRef")))
st, lst = call("GET", f"/portfolio/api/portfolio/global-cashflow?groupReference={gref}")
lst = must(st, lst, "list by group")
check("listed for the group", any(a["gcfRef"] == gcf["gcfRef"] for a in lst), str([a["gcfRef"] for a in lst]))

# ============================================================ 4. audit — SYSTEM (deterministic, never AI)
print("\n== 4. GLOBAL_CASHFLOW_CONSOLIDATED stamped SYSTEM (deterministic) ==")
st, trail = call("GET", f"/portfolio/api/audit/subject?type=GlobalCashflow&id={gcf['gcfRef']}")
trail = trail if isinstance(trail, list) else []
cons = [e for e in trail if e.get("eventType") == "GLOBAL_CASHFLOW_CONSOLIDATED"]
check("GLOBAL_CASHFLOW_CONSOLIDATED present + SYSTEM (engine), never AI",
      any(e.get("actorType") == "SYSTEM" for e in cons) and not any(e.get("actorType") == "AI" for e in cons),
      str([e.get("actorType") for e in cons]))

# ============================================================ 5. INVARIANT: member spreads byte-identical
print("\n== 5. INVARIANT: each member's authoritative spread is byte-identical after the consolidation ==")
check("member A spread unchanged", json.dumps(latest_fin(a_ref), sort_keys=True) == fin_before[a_ref], "member A spread moved")
check("member B spread unchanged", json.dumps(latest_fin(b_ref), sort_keys=True) == fin_before[b_ref], "member B spread moved")

# ============================================================ 5b. a two-currency group
print("\n== 5b. A group whose members report in INR and AED is combined in ONE currency at governed FX ==")
# The combined figures used to add the AED member's spread to the INR member's as if both were rupees,
# under a MIXED label. Now each member is converted into the book reporting currency (INR) at
# limit-service's governed rate before it is added, the rate is recorded, and nothing is assumed.
x_id, x_ref = member("FXA", 5.0e9, 3.0e9, 0.8e9, 0.12e9, 0.18e9, 0.9e9)                   # INR
y_id, y_ref = member("FXY", 2.0e8, 1.2e8, 0.3e8, 0.05e8, 0.05e8, 0.4e8, currency="AED")   # AED
st, grp2 = call("POST", "/counterparty/api/initiation/groups",
                {"name": "GlobalCashflow Two-Currency Group", "groupRmId": "rm.group", "country": "IN",
                 "multiCountry": True}, actor="rm.alice")
grp2 = must(st, grp2, "group (two currencies)")
for cid in (x_id, y_id):
    must(*call("POST", f"/counterparty/api/initiation/counterparties/{cid}/group/{grp2['id']}", actor="rm.alice")[:2], "tag")
y_fin_before = json.dumps(latest_fin(y_ref), sort_keys=True)
st, fxt = call("GET", "/limits/api/limits/eod/fx")
fxt = must(st, fxt, "limit-service FX table")
aed_inr = float(fxt["rates"]["AED"]) / float(fxt["rates"]["INR"])
st, g2 = call("POST", "/portfolio/api/portfolio/global-cashflow", {"groupReference": grp2["reference"]},
              actor="portfolio.manager")
g2 = must(st, g2, "consolidate (two currencies)")
by2 = {m["applicationRef"]: m for m in g2.get("members") or []}
check("the two-currency group is stated in INR (the reporting currency), never 'MIXED'",
      g2.get("currency") == "INR" and g2.get("membersIncluded") == 2, f"{g2.get('currency')} {g2.get('membersIncluded')}")
check("combinedRevenue = INR member + AED member × the governed AED→INR rate (not the raw sum)",
      approx(g2["combinedRevenue"], 5.0e9 + 2.0e8 * aed_inr, 5.0) and not approx(g2["combinedRevenue"], 5.2e9, 5.0),
      f"{g2['combinedRevenue']} vs {5.0e9 + 2.0e8 * aed_inr:.2f}")
check("combinedCfo and combinedDebtService convert the AED member the same way; DSCR is their ratio",
      approx(g2["combinedCfo"], 0.9e9 + 0.4e8 * aed_inr, 5.0)
      and approx(g2["combinedDebtService"], 0.30e9 + 0.10e8 * aed_inr, 5.0)
      and approx(g2["combinedDscr"], g2["combinedCfo"] / g2["combinedDebtService"], 1e-6),
      f"{g2['combinedCfo']} / {g2['combinedDebtService']} = {g2['combinedDscr']}")
my = by2.get(y_ref) or {}
check("the AED member keeps its own-currency figures and records the rate and its INR contribution",
      my.get("currency") == "AED" and approx(my.get("revenue"), 2.0e8) and approx(my.get("fxRate"), aed_inr, 1e-9)
      and my.get("combinedCurrency") == "INR" and approx(my.get("revenueCombined"), 2.0e8 * aed_inr, 1.0), str(my))
check("the conversion is stated in the warnings (source, snapshot, rate)",
      any("Combined in INR at limit-service's governed FX" in w and "1 AED = " in w for w in g2.get("warnings") or []),
      str(g2.get("warnings")))
check("INVARIANT: the AED member's authoritative spread is byte-identical after the consolidation",
      json.dumps(latest_fin(y_ref), sort_keys=True) == y_fin_before, "member spread moved")

# ============================================================ 6. guardrails
print("\n== 6. Guardrails ==")
st, _ = call("POST", "/portfolio/api/portfolio/global-cashflow", {"groupReference": "GRP-NOPE-999"}, actor="portfolio.manager")
check("unknown group -> 404", st == 404, st)
st, _ = call("POST", "/portfolio/api/portfolio/global-cashflow", {"groupReference": ""}, actor="portfolio.manager")
check("blank groupReference -> 400", st == 400, st)
st, _ = call("GET", "/portfolio/api/portfolio/global-cashflow/GCF-NOPE99")
check("unknown gcfRef -> 404", st == 404, st)

print(f"\nglobal cash-flow e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
