#!/usr/bin/env python3
"""
Spreading DEPTH e2e — the four things a financial spread needs beyond ratios:
a cash-flow statement, annualisation of part-year periods, FX translation with the
flow/stock rate split, and a download.

Why this suite exists (and why it is a FIGURE-PATH suite, not a feature demo):
the spread's ratios flow through /credit-inputs into rating and pricing. A 6-month
stub period whose ratios are computed on the RAW figures reports a business with
half a year of earnings against a full balance sheet — leverage comes out roughly
twice as bad and coverage roughly half as good as reality. That is a WRONG
DETERMINISTIC figure reaching the grade, with nothing anywhere saying so. The fix
is to annualise flow lines BEFORE the ratios, never to annualise balance-sheet
stocks, and to record on the spread that it happened.

Headline assertions:
  1. The indirect-method cash-flow statement TIES: CFO + CFI + CFF equals the net
     change in cash, on a real spread, exactly.
  1b. A statement that does NOT balance surfaces the gap as CF_UNEXPLAINED instead
     of plugging it into one of the three activity totals.
  1c. A period with no prior period gets NO cash-flow statement (nothing to
     difference) rather than a fabricated one.
  2. A 6-month stub's leverage/coverage ratios are computed on ANNUALISED flows and
     differ from the raw-figure result IN THE PREDICTED DIRECTION: annualising a
     stub LOWERS debt/EBITDA (raw overstates leverage) and RAISES DSCR (raw
     understates coverage). A stub whose flows are exactly half a full year's is
     economically identical to that full year, and its ratios come out identical.
  3. Balance-sheet STOCKS are not annualised, and DEBT_SERVICE (interest, a flow, +
     current portion of LTD, a stock) is RE-DERIVED rather than scaled.
  4. The annualisation factor and BOTH FX rates (closing for stocks, average for
     flows) are recorded and readable — on the analysis API, in the CSV, and on the
     audit trail.
  5. An ABSENT FX rate fails loudly (400) instead of defaulting to 1.0.
  6. The CSV download returns text/csv with an attachment disposition, and every
     figure in it matches the API's figure.
  7b. FIGURE HONESTY. (a) confirmSpread — the gate that releases the figures to rating,
     capital and pricing — now refuses the analyst who ENTERED the spread (403
     forbiddenAutonomy), keyed off the LATEST spread version's author, so re-spreading
     swaps maker and checker. (b) A cell confidence is MEASURED or ABSENT and never
     invented: an omitted one stays absent instead of becoming 0.9, a stated 0.0 stays a
     zero rather than reading as absence, and no derived line claims a confidence at all
     (a deterministic computation is not a measurement) — in the API and in the CSV.
     (c) The annualisation footing survives the origination -> risk boundary: the
     credit-inputs document risk-service consumes states the stub's 6 months / factor 2.0
     and a full year's 12 / 1.0, and the figures risk actually scored are the annualised
     ones.
  7. CLOSING INVARIANTS: rating modelGrade/finalGrade/PD, capital RWA/capitalRequired
     and the whole pricing block are byte-identical across the run for a deal whose
     spread was never touched.

Run: python3 scripts/e2e_r10_c_spreading_depth.py   (needs the full stack on :8080)
"""
import csv as csvmod
import io
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

MAKER = "config.maker"
CHECKER = "config.checker"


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


def raw_get(path, actor="rm.user"):
    """GET returning (status, headers-dict, body-text) — for the CSV download."""
    req = urllib.request.Request(GW + path, method="GET")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read().decode()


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


def approx(a, b, tol=0.05):
    return a is not None and b is not None and abs(a - b) <= tol


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1",
            "coordinates": "r1c1", "confidence": 0.95}


# ---------------------------------------------------------------- statement builder
#
# The balance sheet BALANCES by construction: TOTAL_ASSETS = CURRENT_LIABILITIES +
# LONG_TERM_DEBT + NET_WORTH. That is what makes the indirect-method cash-flow
# statement tie exactly (CF_UNEXPLAINED == 0) — the tie IS the balance-sheet identity
# rearranged, so a statement that does not balance cannot produce one that ties, and
# the suite proves both halves of that below.

def statement(flow_scale=1.0, **over):
    """A balancing statement. flow_scale halves/doubles only the P&L + CFO lines."""
    f = {
        "REVENUE": 5.0e9, "COGS": 3.2e9, "OPERATING_EXPENSES": 0.9e9,
        "DEPRECIATION": 0.2e9, "INTEREST_EXPENSE": 0.15e9, "TAX": 0.12e9,
        "CFO": 0.7e9,
    }
    s = {
        "TOTAL_ASSETS": 6.0e9, "CURRENT_ASSETS": 2.5e9, "CASH": 0.6e9,
        "CURRENT_LIABILITIES": 1.5e9, "SHORT_TERM_DEBT": 0.5e9,
        "LONG_TERM_DEBT": 1.2e9, "CURRENT_PORTION_LTD": 0.2e9, "NET_WORTH": 3.3e9,
    }
    v = {k: val * flow_scale for k, val in f.items()}
    v.update(s)
    v.update(over)
    return v


PRIOR = statement(
    REVENUE=4.5e9, COGS=2.95e9, OPERATING_EXPENSES=0.85e9, DEPRECIATION=0.18e9,
    INTEREST_EXPENSE=0.16e9, TAX=0.1e9, CFO=0.6e9,
    # prior balance sheet, also balancing: 5.6 = 1.45 + 1.25 + 2.9
    TOTAL_ASSETS=5.6e9, CURRENT_ASSETS=2.3e9, CASH=0.5e9, CURRENT_LIABILITIES=1.45e9,
    SHORT_TERM_DEBT=0.55e9, LONG_TERM_DEBT=1.25e9, CURRENT_PORTION_LTD=0.2e9,
    NET_WORTH=2.9e9)


def period(label, values, currency="INR", **extra):
    p = {"label": label, "gaap": "IND_AS", "currency": currency,
         "lines": {k: line(v) for k, v in values.items()}}
    p.update(extra)
    return p


def new_deal(suffix, jurisdiction="IN-RBI", currency="INR"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Spread Depth {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"SPD{suffix}", "jurisdiction": jurisdiction,
        # SERVICES on purpose: it resolves fin-default, the chart with NO extra input lines, NO
        # extra derived lines and NO extra ratios. Every figure this suite asserts is then a
        # CANONICAL figure, and the CSV-vs-API comparison below covers the whole grid rather than a
        # grid whose shape depends on which FINANCIAL_TEMPLATE another suite last seeded.
        "segment": "MID_CORPORATE", "sector": "SERVICES",
        "country": "IN" if jurisdiction == "IN-RBI" else "AE",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": jurisdiction,
        "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": currency, "tenorMonths": 60,
        "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 400_000_000, "secured": True}, actor="rm.user")
    return must(st, app, f"application {suffix}")["reference"]


def analysis(ref):
    st, a = call("GET", f"/origination/api/applications/{ref}/analysis")
    return must(st, a, f"analysis {ref}")


def credit_inputs(ref):
    st, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
    return must(st, ci, f"credit-inputs {ref}")


def per_label(a, label):
    return next(p for p in a["periods"] if p["label"] == label)


def cell(p, key):
    return next((c for c in p["lines"] if c["taxonomyKey"] == key), None)


def val(p, key):
    c = cell(p, key)
    return None if c is None else c["value"]


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital + pricing."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"),
            "pd": r.get("pd"), "rwa": cap.get("rwa"),
            "capitalRequired": cap.get("capitalRequired"),
            "pricing": json.dumps(s.get("pricing"), sort_keys=True)}


def rate_and_price(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")


# ================================================================ 1. cash-flow statement
print("== 1. Indirect-method cash-flow statement — derived, itemised, and it TIES ==")
ref_a = new_deal("A")
st, a = call("POST", f"/origination/api/applications/{ref_a}/spread", {
    "periods": [
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PRIOR, periodStart="2022-04-01", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
a = must(st, a, "full-year spread")
p24 = per_label(a, "FY2024")
p23 = per_label(a, "FY2023")

for key in ("WC_CHANGE", "CFO_INDIRECT", "CAPEX", "CFI", "CFF", "FREE_CASH_FLOW",
            "NET_CHANGE_IN_CASH", "CF_UNEXPLAINED"):
    check(f"cash-flow line {key} is present on the latest period and marked derived",
          cell(p24, key) is not None and cell(p24, key)["derived"] is True,
          str(cell(p24, key)))

cfo_i, cfi, cff = val(p24, "CFO_INDIRECT"), val(p24, "CFI"), val(p24, "CFF")
net_change = val(p24, "NET_CHANGE_IN_CASH")
check("THE TIE: CFO + CFI + CFF == net change in cash",
      approx((cfo_i or 0) + (cfi or 0) + (cff or 0), net_change, 0.05),
      f"{cfo_i} + {cfi} + {cff} = {(cfo_i or 0)+(cfi or 0)+(cff or 0)} vs {net_change}")
check("CF_UNEXPLAINED is exactly zero on a statement that balances",
      approx(val(p24, "CF_UNEXPLAINED"), 0.0, 0.05), str(val(p24, "CF_UNEXPLAINED")))
check("net change in cash == the balance-sheet cash movement (0.6bn - 0.5bn)",
      approx(net_change, 0.1e9, 1.0), str(net_change))
# Hand-computable: PAT = 5.0-3.2-0.9-0.2-0.15-0.12 = 0.43bn; D&A = 0.2bn.
# non-cash CA: 1.9 vs 1.8 -> +0.1; operating CL: 0.8 vs 0.7 -> +0.1; WC change = 0.0
check("WC_CHANGE is the working-capital movement, hand-computable as 0.0",
      approx(val(p24, "WC_CHANGE"), 0.0, 1.0), str(val(p24, "WC_CHANGE")))
check("CFO_INDIRECT = PAT + D&A - WC change = 0.63bn",
      approx(cfo_i, 0.63e9, 1.0), str(cfo_i))
# net fixed assets 3.5 vs 3.3 -> +0.2; capex = 0.2 + D&A 0.2 = 0.4 -> CFI = -0.4bn
check("CAPEX = movement in net fixed assets + D&A = 0.4bn", approx(val(p24, "CAPEX"), 0.4e9, 1.0),
      str(val(p24, "CAPEX")))
check("CFI = -CAPEX = -0.4bn", approx(cfi, -0.4e9, 1.0), str(cfi))
check("FREE_CASH_FLOW = CFO + CFI = 0.23bn", approx(val(p24, "FREE_CASH_FLOW"), 0.23e9, 1.0),
      str(val(p24, "FREE_CASH_FLOW")))

print("\n== 1b. The OLDEST period gets no cash-flow statement (nothing to difference) ==")
check("no CFO_INDIRECT on the oldest period — a movement needs two balance sheets",
      cell(p23, "CFO_INDIRECT") is None, str([c["taxonomyKey"] for c in p23["lines"]]))
check("the oldest period still carries the single-period derivations (EBITDA, TOTAL_DEBT)",
      cell(p23, "EBITDA") is not None and cell(p23, "TOTAL_DEBT") is not None)

# Two BALANCE SHEETS, not merely two periods. A comparative that quotes last year's P&L but no
# balance sheet is common in a filing, and the chart's absent-reads-as-0 convention — right for a
# single-period ratio — would difference this year's balance sheet against ZEROS: the borrower's
# whole fixed-asset base reported as this year's capex and its whole debt stack as this year's
# borrowing. Worse, that statement TIES (a comparison against an all-zero balance sheet is
# internally consistent), so nothing downstream would flag it. No statement is derived at all.
ref_pnl = new_deal("PNL")
PNL_ONLY = {"REVENUE": 4.5e9, "COGS": 2.95e9, "OPERATING_EXPENSES": 0.85e9,
            "DEPRECIATION": 0.18e9, "INTEREST_EXPENSE": 0.16e9, "TAX": 0.1e9}
st, apnl = call("POST", f"/origination/api/applications/{ref_pnl}/spread", {
    "periods": [
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PNL_ONLY, periodStart="2022-04-01", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
apnl = must(st, apnl, "p&l-only-comparative spread")
ppnl = per_label(apnl, "FY2024")
check("a P&L-ONLY comparative yields NO cash-flow statement — a movement against an absent "
      "balance sheet would report the whole asset base as this year's capex",
      all(cell(ppnl, k) is None for k in ("CFO_INDIRECT", "CAPEX", "CFI", "CFF",
                                          "NET_CHANGE_IN_CASH", "CF_UNEXPLAINED", "WC_CHANGE")),
      str([c["taxonomyKey"] for c in ppnl["lines"]]))
check("...and the cash-flow coverage ratios fall back to the REPORTED CFO rather than a "
      "fabricated one (CFO_DSCR still 2.0, FCF_TO_DEBT 0 — unknown, not equal to CFO)",
      approx(ppnl["ratios"].get("CFO_DSCR"), 2.0, 0.002)
      and approx(ppnl["ratios"].get("FCF_TO_DEBT"), 0.0, 1e-9),
      f"{ppnl['ratios'].get('CFO_DSCR')} {ppnl['ratios'].get('FCF_TO_DEBT')}")
check("the P&L-only period itself still spreads and derives its own single-period lines",
      approx(val(per_label(apnl, "FY2023"), "EBITDA"), 0.7e9, 1.0),
      str(val(per_label(apnl, "FY2023"), "EBITDA")))

st, dup = call("POST", f"/origination/api/applications/{ref_pnl}/spread", {
    "periods": [
        period("FY2024", statement(), periodEnd="2024-03-31"),
        period("FY2024", PRIOR, periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
check("two periods with the SAME label are rejected — the label keys the annualisation record, "
      "the CSV export and the audit trail, so a duplicate has no correct reading",
      st == 400 and "labelled" in json.dumps(dup or {}), f"{st} {dup}")

print("\n== 1c. Cash-flow coverage ratios read the cash-flow statement ==")
r24 = p24["ratios"]
for k in ("CFO_DSCR", "CFO_TO_DEBT", "CASH_CONVERSION", "FCF_TO_DEBT"):
    check(f"ratio {k} computed", k in r24, str(sorted(r24.keys())))
# DEBT_SERVICE = interest 0.15 + CPLTD 0.2 = 0.35bn; reported CFO 0.7bn -> CFO_DSCR = 2.0
check("CFO_DSCR = reported CFO / debt service = 0.7 / 0.35 = 2.0",
      approx(r24.get("CFO_DSCR"), 2.0, 0.002), str(r24.get("CFO_DSCR")))
check("CFO_TO_DEBT = 0.7 / 1.7 = 0.412", approx(r24.get("CFO_TO_DEBT"), 0.412, 0.002),
      str(r24.get("CFO_TO_DEBT")))
check("the standard ratio set is untouched alongside the new ones",
      all(k in r24 for k in ("EBITDA_MARGIN", "NET_LEVERAGE", "DSCR", "CURRENT_RATIO",
                             "GEARING", "RETURN_ON_EQUITY", "INTEREST_COVERAGE")),
      str(sorted(r24.keys())))
# fin-default adds nothing, so the map is EXACTLY the standard set — nine historical keys plus the
# four cash-flow ones. Pinning the whole set (not just membership) is what would catch a fifth
# ratio appearing, or a template quietly resolving for this fixture and changing the grid shape.
check("on the default chart the ratio map is EXACTLY the 13 standard ratios",
      set(r24.keys()) == {"EBITDA_MARGIN", "NET_MARGIN", "GROSS_LEVERAGE", "NET_LEVERAGE",
                          "INTEREST_COVERAGE", "DSCR", "CURRENT_RATIO", "GEARING",
                          "RETURN_ON_EQUITY", "CFO_DSCR", "CFO_TO_DEBT", "CASH_CONVERSION",
                          "FCF_TO_DEBT"},
      str(sorted(r24.keys())))
check("the default chart resolved (no FINANCIAL_TEMPLATE extras in this fixture)",
      a.get("financialTemplate") == "fin-default", str(a.get("financialTemplate")))
# FCF_TO_DEBT reads the cash-flow statement, so it is 0 on the OLDEST period (no statement) and
# non-zero on the latest — the observable proof that the coverage ratios really are cash-flow-fed.
# FCF_TO_DEBT is measured on the SAME cash-flow basis as the three ratios above it: the REPORTED
# CFO line (0.7bn) plus investing cash flow (CFI -0.4bn) = 0.3bn, over total debt 1.7bn = 0.176.
# Deliberately NOT the FREE_CASH_FLOW statement LINE (0.23bn, which is the DERIVED indirect CFO
# 0.63bn + CFI): mixing bases would let FCF/debt exceed CFO/debt on a borrower with real capex,
# which is arithmetically impossible and reads as a data error in a credit paper.
check("FCF_TO_DEBT = (reported CFO 0.7 + CFI -0.4) / TOTAL_DEBT 1.7 = 0.176",
      approx(r24.get("FCF_TO_DEBT"), 0.176, 0.002), str(r24.get("FCF_TO_DEBT")))
check("...and it is never ABOVE CFO_TO_DEBT — same numerator basis, less capex",
      r24.get("FCF_TO_DEBT") <= r24.get("CFO_TO_DEBT"),
      f"{r24.get('FCF_TO_DEBT')} vs {r24.get('CFO_TO_DEBT')}")
check("the FREE_CASH_FLOW statement LINE is still the statement's own (CFO 0.63 + CFI -0.4 = 0.23)",
      approx(val(p24, "FREE_CASH_FLOW"), 0.23e9, 1.0), str(val(p24, "FREE_CASH_FLOW")))
check("...and 0 on the oldest period, which has no cash-flow statement to read",
      approx(p23["ratios"].get("FCF_TO_DEBT"), 0.0, 1e-9),
      str(p23["ratios"].get("FCF_TO_DEBT")))
check("CASH_CONVERSION = reported CFO 0.7 / EBITDA 0.9 = 0.778",
      approx(r24.get("CASH_CONVERSION"), 0.778, 0.002), str(r24.get("CASH_CONVERSION")))

# The deal that is rated and priced and whose spread is NEVER touched again — the
# closing-invariants subject.
rate_and_price(ref_a)
DET0 = det_snapshot(ref_a)
check("baseline deterministic figures captured for the closing invariant",
      DET0 is not None and DET0.get("finalGrade") and DET0.get("rwa") is not None, str(DET0))
check("full-year periods are NOT annualised (factor 1.0, no deal-level annualisation)",
      (a.get("annualisation") or {}) == {} and p24.get("annualisationFactor") == 1.0
      and p24.get("stub") is False,
      f"{a.get('annualisation')} {p24.get('annualisationFactor')} {p24.get('stub')}")
check("period length DERIVED from the start/end dates (12 months, basis DERIVED_FROM_DATES)",
      p24.get("periodMonths") == 12 and p24.get("annualisationBasis") == "DERIVED_FROM_DATES",
      f"{p24.get('periodMonths')} {p24.get('annualisationBasis')}")


# ================================================================ 2. non-balancing statement
print("\n== 2. A statement that does NOT balance surfaces the gap, never plugs it ==")
ref_u = new_deal("U")
# NET_WORTH 0.25bn light => TOTAL_ASSETS != CL + LTD + NW by 0.25bn in the latest year only.
st, au = call("POST", f"/origination/api/applications/{ref_u}/spread", {
    "periods": [
        period("FY2024", statement(NET_WORTH=3.05e9), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PRIOR, periodStart="2022-04-01", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
au = must(st, au, "unbalanced spread")
pu = per_label(au, "FY2024")
unexp = val(pu, "CF_UNEXPLAINED")
check("CF_UNEXPLAINED is NON-zero and equals the balance-sheet residual movement (0.25bn)",
      approx(unexp, 0.25e9, 1.0), str(unexp))
check("the three activity totals were NOT silently plugged — they still sum short of dCASH by "
      "exactly CF_UNEXPLAINED",
      approx((val(pu, "CFO_INDIRECT") or 0) + (val(pu, "CFI") or 0) + (val(pu, "CFF") or 0)
             + (unexp or 0), val(pu, "NET_CHANGE_IN_CASH"), 0.05),
      f"{val(pu,'CFO_INDIRECT')} {val(pu,'CFI')} {val(pu,'CFF')} {unexp} "
      f"vs {val(pu,'NET_CHANGE_IN_CASH')}")


# ================================================================ 3. annualisation
print("\n== 3. Annualisation — a 6-month stub's ratios are computed on ANNUALISED flows ==")
# The stub's flows are EXACTLY half a full year's and its balance sheet is identical to
# deal A's, so annualised it is the same business as deal A and its ratios must match.
ref_s = new_deal("S")
st, asx = call("POST", f"/origination/api/applications/{ref_s}/spread", {
    "periods": [
        period("H1FY2025", statement(flow_scale=0.5),
               periodStart="2024-04-01", periodEnd="2024-09-30"),
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
    ]}, actor="analyst.user")
asx = must(st, asx, "stub spread")
ps = per_label(asx, "H1FY2025")

check("period length DERIVED from the dates as 6 months and flagged as a stub",
      ps.get("periodMonths") == 6 and ps.get("stub") is True
      and ps.get("annualisationBasis") == "DERIVED_FROM_DATES",
      f"{ps.get('periodMonths')} {ps.get('stub')} {ps.get('annualisationBasis')}")
check("annualisation factor recorded on the period as 12/6 = 2.0",
      approx(ps.get("annualisationFactor"), 2.0, 1e-9), str(ps.get("annualisationFactor")))
check("annualisation recorded at DEAL level too, keyed by period label",
      approx((asx.get("annualisation") or {}).get("H1FY2025"), 2.0, 1e-9),
      str(asx.get("annualisation")))

ann = ps["annualisedValues"]
check("REPORTED lines are the statement's own figures (REVENUE 2.5bn, not doubled)",
      approx(val(ps, "REVENUE"), 2.5e9, 1.0), str(val(ps, "REVENUE")))
check("FLOW line annualised: REVENUE 2.5bn -> 5.0bn", approx(ann.get("REVENUE"), 5.0e9, 1.0),
      str(ann.get("REVENUE")))
check("FLOW derivation annualised: EBITDA 0.45bn -> 0.9bn", approx(ann.get("EBITDA"), 0.9e9, 1.0),
      f"reported={val(ps,'EBITDA')} annualised={ann.get('EBITDA')}")

print("\n== 3b. Balance-sheet STOCKS are NOT annualised ==")
for key, expect in (("TOTAL_DEBT", 1.7e9), ("CASH", 0.6e9), ("NET_WORTH", 3.3e9),
                    ("CURRENT_ASSETS", 2.5e9), ("CURRENT_LIABILITIES", 1.5e9),
                    ("CURRENT_PORTION_LTD", 0.2e9), ("WORKING_CAPITAL", 1.0e9),
                    ("TOTAL_ASSETS", 6.0e9)):
    check(f"stock {key} identical in the reported and annualised maps ({expect/1e9:.2f}bn)",
          approx(val(ps, key), expect, 1.0) and approx(ann.get(key), expect, 1.0),
          f"reported={val(ps, key)} annualised={ann.get(key)}")

print("\n== 3c. DEBT_SERVICE mixes a flow and a stock — it is RE-DERIVED, not scaled ==")
# reported: interest 0.075 + CPLTD 0.2 = 0.275bn.  Scaling the LINE would give 0.55bn
# and understate DSCR.  Re-deriving from annualised inputs gives 0.15 + 0.2 = 0.35bn.
check("reported DEBT_SERVICE = 0.075 + 0.2 = 0.275bn", approx(val(ps, "DEBT_SERVICE"), 0.275e9, 1.0),
      str(val(ps, "DEBT_SERVICE")))
check("annualised DEBT_SERVICE = annualised interest 0.15 + UNSCALED CPLTD 0.2 = 0.35bn "
      "(NOT 2 x 0.275 = 0.55bn)",
      approx(ann.get("DEBT_SERVICE"), 0.35e9, 1.0), str(ann.get("DEBT_SERVICE")))

print("\n== 3d. The ratio direction annualising fixes ==")
rs = ps["ratios"]
raw_leverage = round(val(ps, "TOTAL_DEBT") / val(ps, "EBITDA"), 3)          # on raw figures
raw_dscr = round(val(ps, "CFO") / val(ps, "DEBT_SERVICE"), 3)               # on raw figures
check("GROSS_LEVERAGE is computed on ANNUALISED EBITDA and is LOWER than the raw-figure "
      f"result (raw {raw_leverage} overstates leverage)",
      approx(rs.get("GROSS_LEVERAGE"), 1.7e9 / 0.9e9, 0.002)
      and rs.get("GROSS_LEVERAGE") < raw_leverage - 0.5,
      f"annualised={rs.get('GROSS_LEVERAGE')} raw={raw_leverage}")
check("DSCR is computed on ANNUALISED flows and is HIGHER than the raw-figure result "
      f"(raw {raw_dscr} understates coverage)",
      approx(rs.get("DSCR"), 2.0, 0.002) and rs.get("DSCR") > raw_dscr + 0.5,
      f"annualised={rs.get('DSCR')} raw={raw_dscr}")
check("INTEREST_COVERAGE is flow/flow so annualising cannot move it",
      approx(rs.get("INTEREST_COVERAGE"), r24.get("INTEREST_COVERAGE"), 0.002),
      f"{rs.get('INTEREST_COVERAGE')} vs {r24.get('INTEREST_COVERAGE')}")
check("CURRENT_RATIO is stock/stock so annualising cannot move it",
      approx(rs.get("CURRENT_RATIO"), r24.get("CURRENT_RATIO"), 0.002),
      f"{rs.get('CURRENT_RATIO')} vs {r24.get('CURRENT_RATIO')}")

print("\n== 3e. A half-year stub is economically the full year — the ratios agree ==")
for k in ("EBITDA_MARGIN", "NET_MARGIN", "GROSS_LEVERAGE", "NET_LEVERAGE", "DSCR",
          "CFO_DSCR", "CFO_TO_DEBT", "CASH_CONVERSION", "INTEREST_COVERAGE",
          "CURRENT_RATIO", "GEARING", "RETURN_ON_EQUITY"):
    check(f"annualised stub ratio {k} equals the equivalent full-year deal's",
          approx(rs.get(k), r24.get(k), 0.002), f"stub={rs.get(k)} fullyear={r24.get(k)}")

print("\n== 3f. The annualised figures are what reach rating and pricing ==")
ci = credit_inputs(ref_s)
lf = ci["latestFinancials"]
check("credit-inputs latestFinancials carries the ANNUALISED revenue (5.0bn, not 2.5bn)",
      approx(lf.get("REVENUE"), 5.0e9, 1.0), str(lf.get("REVENUE")))
check("credit-inputs latestFinancials carries the UNSCALED total debt (1.7bn)",
      approx(lf.get("TOTAL_DEBT"), 1.7e9, 1.0), str(lf.get("TOTAL_DEBT")))
check("credit-inputs ratios are the annualised ratios",
      approx(ci["ratios"].get("GROSS_LEVERAGE"), 1.7e9 / 0.9e9, 0.002),
      str(ci["ratios"].get("GROSS_LEVERAGE")))
check("credit-inputs states the period length and the factor applied (6 months, 2.0) so a "
      "downstream reader knows the flows are a restated run-rate",
      ci.get("latestPeriodMonths") == 6 and approx(ci.get("latestAnnualisationFactor"), 2.0, 1e-9),
      f"{ci.get('latestPeriodMonths')} {ci.get('latestAnnualisationFactor')}")
check("the stub's cash-flow statement still TIES after annualisation is applied to it",
      approx((ann.get("CFO_INDIRECT") or 0) + (ann.get("CFI") or 0) + (ann.get("CFF") or 0),
             ann.get("NET_CHANGE_IN_CASH"), 0.05),
      f"{ann.get('CFO_INDIRECT')} {ann.get('CFI')} {ann.get('CFF')} "
      f"{ann.get('NET_CHANGE_IN_CASH')}")

print("\n== 3g. An explicit month count wins over the dates; a full year is the identity ==")
ref_m = new_deal("M")
st, am = call("POST", f"/origination/api/applications/{ref_m}/spread", {
    "periods": [
        period("9MFY2025", statement(flow_scale=0.75), periodMonths=9,
               periodStart="2024-04-01", periodEnd="2025-03-31"),
        period("FY2024", statement(), periodMonths=12),
    ]}, actor="analyst.user")
am = must(st, am, "9-month spread")
pm = per_label(am, "9MFY2025")
check("supplied periodMonths=9 wins over the 12-month date span (basis SUPPLIED_MONTHS)",
      pm.get("periodMonths") == 9 and pm.get("annualisationBasis") == "SUPPLIED_MONTHS",
      f"{pm.get('periodMonths')} {pm.get('annualisationBasis')}")
check("factor 12/9 = 1.333333 recorded (6 dp, so it is stable and printable)",
      approx(pm.get("annualisationFactor"), 1.333333, 1e-9),
      str(pm.get("annualisationFactor")))
# The RECORDED factor is applied verbatim — 3.75bn x 1.333333 = 4,999,998,750.00, not a
# re-derived 5,000,000,000. A reader multiplying the printed factor by the printed figure
# gets exactly the printed annualised figure, which is the point of recording it.
check("9-month revenue 3.75bn annualises by the RECORDED factor, to the paise",
      approx(pm["annualisedValues"].get("REVENUE"), round(3.75e9 * 1.333333, 2), 0.011),
      f"{pm['annualisedValues'].get('REVENUE')} vs {round(3.75e9 * 1.333333, 2)}")
pm12 = per_label(am, "FY2024")
check("a 12-month period annualises to itself, line for line (the identity)",
      all(approx(pm12["annualisedValues"].get(c["taxonomyKey"]), c["value"], 1e-6)
          for c in pm12["lines"]),
      str(pm12["annualisedValues"]))
st, bad = call("POST", f"/origination/api/applications/{ref_m}/spread", {
    "periods": [period("BADSPAN", statement(), periodMonths=48)]}, actor="analyst.user")
check("an implausible period length (48 months) is rejected, not annualised by 0.25",
      st == 400 and "month" in json.dumps(bad or {}), f"{st} {bad}")

# A 52/53-WEEK financial year does not land on a month boundary: 2023-04-01..2024-03-30 spans 11
# months and 30 days. Truncating that to 11 annualises every flow line by 12/11 = 1.0909 — a ~9%
# inflation of revenue, EBITDA and cash flow going into the grade, on a period that is a full year
# by any reading. The span rounds to the NEAREST whole month instead.
ref_w = new_deal("W")
st, aw = call("POST", f"/origination/api/applications/{ref_w}/spread", {
    "periods": [period("FY53W", statement(), periodStart="2023-04-01", periodEnd="2024-03-30")]},
    actor="analyst.user")
aw = must(st, aw, "52/53-week-year spread")
pw = per_label(aw, "FY53W")
check("a 52/53-week year (11 months + 30 days) derives 12 months, not 11",
      pw.get("periodMonths") == 12 and pw.get("stub") is False, f"{pw.get('periodMonths')} {pw.get('stub')}")
check("...so its factor is exactly 1.0 and its flows are NOT inflated by 12/11",
      approx(pw.get("annualisationFactor"), 1.0, 1e-9)
      and approx(pw["annualisedValues"].get("REVENUE"), 5.0e9, 1.0),
      f"{pw.get('annualisationFactor')} {pw['annualisedValues'].get('REVENUE')}")
check("and the deal records no annualisation at all",
      (aw.get("annualisation") or {}) == {}, str(aw.get("annualisation")))

print("\n== 3h. An UPLOADED line may not claim a key the engine COMPUTES ==")
# The write path persists a cell per entered key and then a cell per derived key, so an entered
# "EBITDA" would leave TWO cells on one taxonomy key and the read paths would each take whichever
# the repository returned first. The cash-flow statement widens that surface by eight keys
# (CFO_INDIRECT / CAPEX / CFI / CFF / …), so the collision is refused rather than documented.
for bad_key in ("EBITDA", "DEBT_SERVICE", "CFO_INDIRECT", "CAPEX"):
    vals = statement()
    vals[bad_key] = 1.0e9
    st, err3 = call("POST", f"/origination/api/applications/{ref_m}/spread",
                    {"periods": [period("DUP", vals, periodEnd="2024-03-31")]}, actor="analyst.user")
    check(f"an entered '{bad_key}' is rejected — the engine computes it",
          st == 400 and bad_key in json.dumps(err3 or {}), f"{st} {err3}")
# CFO is an INPUT line (the REPORTED cash-flow-from-operations figure), not a computed one, so it
# must still be accepted — the guard keys off what the engine computes, not off what sounds derived.
st, ok_cfo = call("POST", f"/origination/api/applications/{ref_m}/spread",
                  {"periods": [period("CFOOK", statement(), periodEnd="2024-03-31")]},
                  actor="analyst.user")
check("the reported CFO input line is still accepted (it is entered, not computed)",
      st == 200 and any(c["taxonomyKey"] == "CFO" and c["derived"] is False
                        for c in per_label(ok_cfo, "CFOOK")["lines"]), f"{st}")


# ================================================================ 4. FX translation
print("\n== 4. FX translation — closing rate for stocks, average rate for flows ==")
st, fxv = call("GET", "/limits/api/limits/eod/fx")
fxv = must(st, fxv, "fx view")
usd = (fxv.get("rates") or {}).get("USD")
check("USD is in the shared platform FX table", usd is not None and usd > 50, str(usd))

# 4a. Analyst-supplied rates: closing 83.4 for stocks, average 82.0 for flows.
ref_fx = new_deal("FX")
CLOSE, AVG = 83.4, 82.0
st, afx = call("POST", f"/origination/api/applications/{ref_fx}/spread", {
    "presentationCurrency": "INR",
    "periods": [
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PRIOR, currency="USD", periodStart="2022-04-01", periodEnd="2023-03-31",
               fxToPresentation=CLOSE, fxAverageRate=AVG),
    ]}, actor="analyst.user")
afx = must(st, afx, "fx spread")
pfx = per_label(afx, "FY2023")
check("closing rate recorded with its provenance (SUPPLIED)",
      approx(pfx.get("fxToPresentation"), CLOSE, 1e-9) and pfx.get("fxRateSource") == "SUPPLIED",
      f"{pfx.get('fxToPresentation')} {pfx.get('fxRateSource')}")
check("flow (average) rate recorded SEPARATELY with its own provenance (SUPPLIED)",
      approx(pfx.get("fxFlowRate"), AVG, 1e-9) and pfx.get("fxFlowRateSource") == "SUPPLIED",
      f"{pfx.get('fxFlowRate')} {pfx.get('fxFlowRateSource')}")
pv = pfx["presentationValues"]
check("a FLOW line is translated at the AVERAGE rate (REVENUE 4.5bn x 82.0)",
      approx(pv.get("REVENUE"), 4.5e9 * AVG, 1.0), str(pv.get("REVENUE")))
check("a STOCK line is translated at the CLOSING rate (NET_WORTH 2.9bn x 83.4)",
      approx(pv.get("NET_WORTH"), 2.9e9 * CLOSE, 1.0), str(pv.get("NET_WORTH")))
check("the two rates really are different in the output (the split is not cosmetic)",
      abs(pv.get("REVENUE") / 4.5e9 - pv.get("NET_WORTH") / 2.9e9) > 1.0,
      f"{pv.get('REVENUE')/4.5e9} vs {pv.get('NET_WORTH')/2.9e9}")
check("ratios are unit-free, so the FX period's ratios are unaffected by translation",
      approx(pfx["ratios"].get("CURRENT_RATIO"), 2.3e9 / 1.45e9, 0.002),
      str(pfx["ratios"].get("CURRENT_RATIO")))
# DEBT_SERVICE is interest (a FLOW, average rate) + current portion of LTD (a STOCK, closing rate),
# so no single rate makes it equal the sum of the two rows above it on the presentation grid. It is
# RE-DERIVED from the translated components — the same treatment annualisation gives it — so the
# coverage denominator a reader can see actually adds up. Translating the native total at the
# closing rate would print 0.36 x 83.4 = 30.024bn against components summing to 29.8bn.
check("DEBT_SERVICE on the presentation grid ADDS UP: translated interest (0.16 x 82.0) + "
      "translated CPLTD (0.2 x 83.4) = 29.8bn, not the native total at the closing rate",
      approx(pv.get("DEBT_SERVICE"),
             pv.get("INTEREST_EXPENSE") + pv.get("CURRENT_PORTION_LTD"), 0.02)
      and approx(pv.get("DEBT_SERVICE"), 0.16e9 * AVG + 0.2e9 * CLOSE, 1.0),
      f"{pv.get('DEBT_SERVICE')} vs {pv.get('INTEREST_EXPENSE')} + {pv.get('CURRENT_PORTION_LTD')}")
# The two rates are resolved in the SAME priority order, supplied-first. A period whose currency
# already IS the presentation currency but that carries an analyst-supplied rate must translate
# BOTH legs at that rate: checking same-currency first would leave the P&L at 1.0 while the balance
# sheet moved — one statement on two bases, from a caller who supplied one rate.
ref_sup = new_deal("SUP")
st, asup = call("POST", f"/origination/api/applications/{ref_sup}/spread", {
    "presentationCurrency": "INR",
    "periods": [period("FY2024", statement(), periodEnd="2024-03-31", fxToPresentation=1.05)]},
    actor="analyst.user")
asup = must(st, asup, "same-currency supplied-rate spread")
psup = per_label(asup, "FY2024")
check("a supplied rate wins for BOTH legs even when the currencies match",
      approx(psup.get("fxToPresentation"), 1.05, 1e-9)
      and approx(psup.get("fxFlowRate"), 1.05, 1e-9),
      f"{psup.get('fxToPresentation')} {psup.get('fxFlowRate')} {psup.get('fxFlowRateSource')}")
check("...and the provenance names the rate actually APPLIED to the flows, not 'untranslated'",
      psup.get("fxRateSource") == "SUPPLIED"
      and psup.get("fxFlowRateSource") == "CLOSING_FALLBACK",
      f"{psup.get('fxRateSource')} {psup.get('fxFlowRateSource')}")
check("so a P&L line and a balance-sheet line are on ONE basis (both x 1.05)",
      approx(psup["presentationValues"].get("REVENUE"), 5.0e9 * 1.05, 1.0)
      and approx(psup["presentationValues"].get("NET_WORTH"), 3.3e9 * 1.05, 1.0),
      f"{psup['presentationValues'].get('REVENUE')} "
      f"{psup['presentationValues'].get('NET_WORTH')}")
check("no cash-flow statement across a currency change — a movement in mixed units is "
      "meaningless, so none is fabricated",
      cell(per_label(afx, "FY2024"), "CFO_INDIRECT") is None,
      str([c["taxonomyKey"] for c in per_label(afx, "FY2024")["lines"]]))

# 4b. The FX_RATE master's own average rate, when it states one.
print("\n== 4b. The FX_RATE master's stated period-average rate is used for flows ==")
# asOf is BEFORE the FY2023 period-end below, because a dated point is only picked up when
# it prevails on/before the period-end (that is what "as at the period-end" means).
MK = "SGD@2022-12-31"
st, sub = call("POST", "/config/api/masters/FX_RATE", {
    "recordKey": MK, "rationale": "spread-depth e2e: a point stating both rates",
    "payload": {"currency": "SGD", "asOf": "2022-12-31", "base": "INR",
                "rateToInr": 62.5, "averageRateToInr": 61.0}}, actor=MAKER)
seeded = False
if st == 200 and isinstance(sub, dict) and sub.get("id"):
    st2, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    seeded = st2 == 200 and (ap or {}).get("status") == "ACTIVE"
if not seeded:
    # Tolerate a stack where the point is already ACTIVE from an earlier run of this suite.
    st3, existing = call("GET", f"/config/api/masters/FX_RATE/{MK}")
    seeded = st3 == 200 and (existing or {}).get("status") == "ACTIVE" \
        and (existing or {}).get("payload", {}).get("averageRateToInr") == 61.0
check("an FX_RATE master point stating BOTH a closing and an average rate is ACTIVE "
      "(maker submits, a different checker approves)", seeded, f"{st} {sub}")
if seeded:
    ref_avg = new_deal("AVG")
    st, aavg = call("POST", f"/origination/api/applications/{ref_avg}/spread", {
        "presentationCurrency": "INR",
        "periods": [
            period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
            period("FY2023", PRIOR, currency="SGD", periodStart="2022-04-01",
                   periodEnd="2023-03-31"),
        ]}, actor="analyst.user")
    aavg = must(st, aavg, "master-rate spread")
    pavg = per_label(aavg, "FY2023")
    check("closing rate resolved from the dated FX_RATE master (DATED_MASTER, 62.5)",
          pavg.get("fxRateSource") == "DATED_MASTER" and approx(pavg.get("fxToPresentation"), 62.5, 1e-6),
          f"{pavg.get('fxRateSource')} {pavg.get('fxToPresentation')}")
    check("flow rate resolved from the master's stated average (AVERAGE_MASTER, 61.0)",
          pavg.get("fxFlowRateSource") == "AVERAGE_MASTER"
          and approx(pavg.get("fxFlowRate"), 61.0, 1e-6),
          f"{pavg.get('fxFlowRateSource')} {pavg.get('fxFlowRate')}")
    check("flows translated at 61.0, stocks at 62.5 — straight from the master",
          approx(pavg["presentationValues"].get("REVENUE"), 4.5e9 * 61.0, 1.0)
          and approx(pavg["presentationValues"].get("NET_WORTH"), 2.9e9 * 62.5, 1.0),
          f"{pavg['presentationValues'].get('REVENUE')} "
          f"{pavg['presentationValues'].get('NET_WORTH')}")

print("\n== 4c. A master point with NO stated average falls back to the closing rate — and "
      "SAYS SO rather than presenting it as an average ==")
ref_cf = new_deal("CF")
st, acf = call("POST", f"/origination/api/applications/{ref_cf}/spread", {
    "presentationCurrency": "INR",
    "periods": [
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PRIOR, currency="USD", periodStart="2022-04-01", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
acf = must(st, acf, "closing-fallback spread")
pcf = per_label(acf, "FY2023")
check("the seeded USD point states only a closing rate, so the flow rate is recorded as "
      "CLOSING_FALLBACK",
      pcf.get("fxFlowRateSource") == "CLOSING_FALLBACK", str(pcf.get("fxFlowRateSource")))
check("and the flow rate EQUALS the closing rate (nothing was invented)",
      approx(pcf.get("fxFlowRate"), pcf.get("fxToPresentation"), 1e-9),
      f"{pcf.get('fxFlowRate')} vs {pcf.get('fxToPresentation')}")
check("a same-currency period records SAME_CURRENCY on both rates at 1.0",
      per_label(acf, "FY2024").get("fxRateSource") == "SAME_CURRENCY"
      and per_label(acf, "FY2024").get("fxFlowRateSource") == "SAME_CURRENCY"
      and approx(per_label(acf, "FY2024").get("fxFlowRate"), 1.0, 1e-9),
      str(per_label(acf, "FY2024")))

print("\n== 4d. An ABSENT FX rate FAILS LOUDLY — it never defaults to 1.0 ==")
ref_bad = new_deal("BAD")
st, ok_first = call("POST", f"/origination/api/applications/{ref_bad}/spread", {
    "periods": [period("FY2024", statement(), periodEnd="2024-03-31")]}, actor="analyst.user")
must(st, ok_first, "baseline INR spread on the reject-probe deal")
# JPY is in neither the dated FX_RATE master nor the spot table, and no rate is supplied.
st, err = call("POST", f"/origination/api/applications/{ref_bad}/spread", {
    "presentationCurrency": "INR",
    "periods": [
        period("FY2024", statement(), periodEnd="2024-03-31"),
        period("FY2023", PRIOR, currency="JPY", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
check("a foreign period with no resolvable rate is REJECTED with 400", st == 400, f"{st} {err}")
msg = err.get("message", "") if isinstance(err, dict) else str(err)
check("the refusal names the missing FX rate and says it refuses to mix currencies silently",
      "FX rate" in msg and "silently" in msg, msg)
check("no partial spread was written by the rejected call — the prior spread stands intact",
      len(analysis(ref_bad)["periods"]) == 1
      and analysis(ref_bad)["periods"][0]["label"] == "FY2024",
      str([p["label"] for p in analysis(ref_bad)["periods"]]))
st, err2 = call("POST", f"/origination/api/applications/{ref_bad}/spread", {
    "presentationCurrency": "INR",
    "periods": [period("FY2024", statement(), currency="USD", periodEnd="2024-03-31",
                       fxAverageRate=-3.0, fxToPresentation=83.0)]}, actor="analyst.user")
check("a non-positive supplied average rate is rejected (no silent absolute value)",
      st == 400 and "fxAverageRate" in json.dumps(err2 or {}), f"{st} {err2}")


# ================================================================ 5. audit trail
print("\n== 5. Annualisation and the rates applied are on the AUDIT TRAIL ==")
st, aud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref_s}")
aud = must(st, aud, "audit trail")
gen = [e for e in aud if e.get("eventType") == "SPREAD_GENERATED"]
check("SPREAD_GENERATED stamped for the stub deal", len(gen) >= 1, str(len(gen)))
det = (gen[-1].get("detail") or {}) if gen else {}
check("the audit detail records how many periods were annualised and by what factor",
      det.get("annualisedPeriods") == 1
      and approx((det.get("annualisation") or {}).get("H1FY2025"), 2.0, 1e-9),
      str(det))
check("the audit detail records how many periods got a cash-flow statement",
      det.get("cashFlowPeriods") == 1, str(det.get("cashFlowPeriods")))
check("the audit summary itself says the period was annualised (readable without the detail map)",
      "annualised" in (gen[-1].get("summary") or ""), str(gen[-1].get("summary")))


# ================================================================ 6. CSV download
print("\n== 6. Download — CSV, right content type and disposition, figures matching the API ==")
st, hdrs, csv_text = raw_get(f"/origination/api/applications/{ref_s}/spread/export")
check("spread export returns 200", st == 200, f"{st} {csv_text[:200]}")
check("content type is text/csv", "text/csv" in (hdrs.get("content-type") or ""),
      str(hdrs.get("content-type")))
check("content disposition is an attachment naming the deal",
      "attachment" in (hdrs.get("content-disposition") or "")
      and f"spread-{ref_s}.csv" in (hdrs.get("content-disposition") or ""),
      str(hdrs.get("content-disposition")))

rows = list(csvmod.DictReader(io.StringIO(csv_text)))
check("the CSV parses as one table with a header and rows", len(rows) > 30, str(len(rows)))
check("every row declares its section (LINE / RATIO / TREND)",
      all(r.get("Section") in ("LINE", "RATIO", "TREND") for r in rows),
      str({r.get("Section") for r in rows}))

a_s = analysis(ref_s)   # re-read, so the comparison is API-vs-CSV and not against a stale copy
mismatch = []
for p in a_s["periods"]:
    lines_csv = {r["Key"]: r for r in rows
                 if r["Section"] == "LINE" and r["Period"] == p["label"]}
    check(f"[{p['label']}] every API line appears in the CSV",
          all(c["taxonomyKey"] in lines_csv for c in p["lines"]),
          str(sorted(set(c["taxonomyKey"] for c in p["lines"]) - set(lines_csv))))
    for c in p["lines"]:
        r = lines_csv.get(c["taxonomyKey"])
        if r is None:
            continue
        want = [("Value", c["value"]),
                ("Annualised Value", (p.get("annualisedValues") or {}).get(c["taxonomyKey"])),
                ("Presentation Value", (p.get("presentationValues") or {}).get(c["taxonomyKey"]))]
        for col, api_v in want:
            if api_v is None:
                continue
            if r[col] == "" or float(r[col]) != round(api_v, 2):
                mismatch.append(f"{p['label']}/{c['taxonomyKey']}/{col}: csv={r[col]} api={api_v}")
    ratios_csv = {r["Key"]: r for r in rows
                  if r["Section"] == "RATIO" and r["Period"] == p["label"]}
    for k, v in (p.get("ratios") or {}).items():
        r = ratios_csv.get(k)
        if r is None or float(r["Value"]) != round(v, 3):
            mismatch.append(f"{p['label']}/ratio {k}: csv={None if r is None else r['Value']} api={v}")
check("EVERY CSV figure matches the API's figure (value / annualised / presentation / ratios)",
      not mismatch, "; ".join(mismatch[:6]))

stub_rows = [r for r in rows if r["Section"] == "LINE" and r["Period"] == "H1FY2025"]
check("the CSV carries the annualisation factor and basis on every stub row",
      stub_rows and all(r["Annualisation Factor"] == "2.000000"
                        and r["Annualisation Basis"] == "DERIVED_FROM_DATES"
                        and r["Months"] == "6" and r["Stub"] == "true" for r in stub_rows),
      str(stub_rows[0] if stub_rows else None))
rev = next(r for r in stub_rows if r["Key"] == "REVENUE")
check("the CSV shows the reported AND the annualised revenue side by side (2.5bn / 5.0bn)",
      float(rev["Value"]) == 2500000000.00 and float(rev["Annualised Value"]) == 5000000000.00,
      f"{rev['Value']} / {rev['Annualised Value']}")
cfi_row = next((r for r in stub_rows if r["Key"] == "CFI"), None)
check("a NEGATIVE figure round-trips as a number (no formula-defang apostrophe on CFI)",
      cfi_row is not None and cfi_row["Value"].startswith("-")
      and float(cfi_row["Value"]) < 0, str(cfi_row and cfi_row["Value"]))
check("the CSV carries the provenance columns for an entered line",
      rev["Source Document"] == "fs.pdf" and rev["Source Page"] == "P1"
      and rev["Derived"] == "false" and rev["Confidence"] == "0.95",
      str(rev))

# The FX deal's export must show BOTH rates with their sources.
st, hdrs2, csv_fx = raw_get(f"/origination/api/applications/{ref_fx}/spread/export")
must(st, csv_fx if st == 200 else None, "fx csv export")
fx_rows = [r for r in csvmod.DictReader(io.StringIO(csv_fx))
           if r["Section"] == "LINE" and r["Period"] == "FY2023"]
check("the CSV records BOTH FX rates and BOTH provenances on the translated period",
      fx_rows and all(r["FX Closing Rate"] == "83.400000" and r["FX Closing Source"] == "SUPPLIED"
                      and r["FX Flow Rate"] == "82.000000" and r["FX Flow Source"] == "SUPPLIED"
                      for r in fx_rows),
      str(fx_rows[0] if fx_rows else None))

# The failure path of a text/csv endpoint is its own hazard. Spring leaves the mapping's
# `produces` on the request when the exception handler declares none, so a download endpoint that
# produces ONLY text/csv cannot render the platform's JSON ApiError and answers a bare 406 instead
# of the status and the message telling the caller what to fix. These two assertions are what pin
# that: they check the STATUS and that the message came through, not merely that it was not 200.
st, hdrs3, body3 = raw_get("/origination/api/applications/APP-NOPE-999/spread/export")
check("exporting an unknown deal is a clean 404 with a readable message, not a bare 406",
      st == 404 and "APP-NOPE-999" in body3, f"{st} {body3[:200]}")
check("...and the 404 body is JSON, not a CSV header row",
      "text/csv" not in (hdrs3.get("content-type") or ""), str(hdrs3.get("content-type")))
ref_empty = new_deal("E")
st, hdrs4, body4 = raw_get(f"/origination/api/applications/{ref_empty}/spread/export")
check("exporting a deal with NO spread is refused rather than shipping a header-only file",
      st == 400 and "no financial spread" in body4.lower(), f"{st} {body4[:200]}")

st, aud2 = call("GET", f"/origination/api/audit/subject?type=Application&id={ref_s}")
check("the download is stamped on the audit trail by the deterministic engine",
      any(e.get("eventType") == "SPREAD_EXPORT_GENERATED" and e.get("actorType") == "SYSTEM"
          for e in (aud2 or [])),
      str([e.get("eventType") for e in (aud2 or [])]))


# ================================================================ 7. override keeps it honest
print("\n== 7. Overriding an input re-derives the cash-flow statement, including the period "
      "ABOVE it whose movement changed ==")
ref_o = new_deal("O")
st, ao = call("POST", f"/origination/api/applications/{ref_o}/spread", {
    "periods": [
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
        period("FY2023", PRIOR, periodStart="2022-04-01", periodEnd="2023-03-31"),
    ]}, actor="analyst.user")
ao = must(st, ao, "override-probe spread")
must(*call("POST", f"/origination/api/applications/{ref_o}/spread/confirm", actor="credit.officer"),
     "confirm the override-probe spread")
check("the spread is confirmed before the override", analysis(ref_o).get("spreadConfirmed") is True)
p23o = per_label(ao, "FY2023")
check("baseline net change in cash is 0.1bn (0.6 - 0.5)",
      approx(val(per_label(ao, "FY2024"), "NET_CHANGE_IN_CASH"), 0.1e9, 1.0),
      str(val(per_label(ao, "FY2024"), "NET_CHANGE_IN_CASH")))

# Restate PRIOR-year cash 0.5 -> 0.4. The overridden cell is on the OLDER period, so nothing on
# that period's own grid changes much — but the LATER period's whole cash-flow statement is a
# movement against it, and every line of it moves. That is the stale-figure trap: before the
# succeeding-period refresh, FY2024's CFO/CFI/CFF/net-change went on differencing the pre-override
# balance sheet while looking perfectly plausible.
must(*call("PATCH", f"/origination/api/applications/spread/cells/{cell(p23o, 'CASH')['id']}/override",
           {"value": 0.4e9, "reason": "restated prior-year cash per audited accounts"},
           actor="analyst.user"), "override prior cash")
p24o = per_label(analysis(ref_o), "FY2024")
check("the LATER period's net change in cash re-derived against the corrected prior balance "
      "(0.6 - 0.4 = 0.2bn) — the succeeding period is refreshed, not left stale",
      approx(val(p24o, "NET_CHANGE_IN_CASH"), 0.2e9, 1.0), str(val(p24o, "NET_CHANGE_IN_CASH")))
check("the working-capital movement re-derived too (-0.1bn: working capital RELEASED cash)",
      approx(val(p24o, "WC_CHANGE"), -0.1e9, 1.0), str(val(p24o, "WC_CHANGE")))
check("CFO_INDIRECT re-derived to PAT 0.43 + D&A 0.2 + WC release 0.1 = 0.73bn",
      approx(val(p24o, "CFO_INDIRECT"), 0.73e9, 1.0), str(val(p24o, "CFO_INDIRECT")))
check("and the statement still TIES at the corrected net change in cash",
      approx((val(p24o, "CFO_INDIRECT") or 0) + (val(p24o, "CFI") or 0) + (val(p24o, "CFF") or 0),
             val(p24o, "NET_CHANGE_IN_CASH"), 0.05)
      and approx(val(p24o, "CF_UNEXPLAINED"), 0.0, 0.05),
      f"{val(p24o,'CFO_INDIRECT')} {val(p24o,'CFI')} {val(p24o,'CFF')} "
      f"{val(p24o,'NET_CHANGE_IN_CASH')} unexp={val(p24o,'CF_UNEXPLAINED')}")
check("the material override cleared the spread confirmation (a human must re-confirm before "
      "these figures can reach rating)",
      analysis(ref_o).get("spreadConfirmed") is False)




# ============ 7c. a SUB-THRESHOLD override after confirmation is still a change
print("\n== 7c. ANY override of a confirmed spread clears the confirmation, material or not ==")
# THE BYPASS this closes: the gate in confirmSpread asks "is this confirmer also a maker?" at
# confirm time, which one call order walks straight past -- confirm FIRST, then override. The
# overriding analyst is by definition a maker, and the confirmation on file was given against
# different numbers, so leaving the flag set hands one actor both halves of the pair that gate
# exists to keep apart. Materiality cannot decide it either: it is measured PER CELL against
# that cell's ORIGINAL extracted value, so it is blind to compounding -- several individually
# sub-threshold overrides of the INPUTS to a derived line move the derived figure, and the
# ratios and grade computed from it, without any single edit reading as material. A threshold
# on the input is not a threshold on the output.
ref_sub = new_deal("SUBTH")
st, asub = call("POST", f"/origination/api/applications/{ref_sub}/spread", {"periods": [
    period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
    period("FY2023", PRIOR, periodStart="2022-04-01", periodEnd="2023-03-31"),
]}, actor="analyst.user")
asub = must(st, asub, "sub-threshold-probe spread")
must(*call("POST", f"/origination/api/applications/{ref_sub}/spread/confirm", actor="credit.officer"),
     "confirm the sub-threshold-probe spread")
check("the spread is confirmed before the override",
      analysis(ref_sub).get("spreadConfirmed") is True,
      str(analysis(ref_sub).get("spreadConfirmed")))

p24s = per_label(asub, "FY2024")
rev_s = cell(p24s, "REVENUE")
base_rev = rev_s["extractedValue"] if "extractedValue" in rev_s else rev_s.get("value")
# 4% -- comfortably under the 10% materiality threshold, and deliberately posted with NO
# reason, which the service only demands of a material change. If this were material the
# request would be refused 400 and the section would prove nothing.
st, ovr = call("PATCH", f"/origination/api/applications/spread/cells/{rev_s['id']}/override",
               {"value": base_rev * 1.04}, actor="analyst.user")
ovr = must(st, ovr, "sub-threshold override with no reason")
# NON-VACUITY: the service itself must agree this edit was NOT material, or the assertion
# below would be re-proving the material path section 7 already covers.
check("the override really is SUB-THRESHOLD (the service recorded material=false)",
      (ovr or {}).get("materialOverride") is False or (ovr or {}).get("material") is False,
      f"material={(ovr or {}).get('materialOverride', (ovr or {}).get('material'))!r}")
# THE ASSERTION. Pre-fix this read True: a 4% edit by the spread's own author left the
# figures released to rating, capital and pricing still carrying someone else's confirmation.
check("a SUB-THRESHOLD override of a CONFIRMED spread still clears the confirmation",
      analysis(ref_sub).get("spreadConfirmed") is False,
      str(analysis(ref_sub).get("spreadConfirmed")))
# ...and the consequence: the figures are not quotable until a second human releases them
# again, with the override's author now inside the maker set that confirmSpread refuses.
st, self_conf = call("POST", f"/origination/api/applications/{ref_sub}/spread/confirm",
                     actor="analyst.user")
check("the overriding analyst cannot re-confirm their own change (403)",
      st == 403, f"HTTP {st} {self_conf}")
st, reconf = call("POST", f"/origination/api/applications/{ref_sub}/spread/confirm",
                  actor="credit.officer")
check("a second human re-confirms the corrected figures (200)",
      st == 200 and (reconf or {}).get("spreadConfirmed") is True, f"HTTP {st} {reconf}")
# The audit trail must SAY the confirmation was cleared, not merely clear it: a reader of the
# trail has to be able to see why a confirmed spread stopped being confirmed.
st, oaud = call("GET", f"/origination/api/audit/subject?type=Application&id={ref_sub}")
oaud = oaud if isinstance(oaud, list) else []
ovr_evts = [e for e in oaud if e.get("eventType") == "SPREAD_CELL_OVERRIDDEN"]
st, caud = call("GET", "/origination/api/audit")
caud = caud if isinstance(caud, list) else []
cell_evts = [e for e in caud if e.get("eventType") == "SPREAD_CELL_OVERRIDDEN"
             and (e.get("detail") or {}).get("confirmationCleared") is True]
check("the override event records that it CLEARED a confirmation",
      bool(ovr_evts) or bool(cell_evts),
      f"subject={len(ovr_evts)} global-with-flag={len(cell_evts)}")


# ================================================================ 7b. figure honesty
print("\n== 7b. FIGURE HONESTY — the confirm gate is SEGREGATED, and a confidence is never "
      "fabricated ==")
#
# Three places where the figure path asserted something nobody had established:
#   A. confirmSpread — the gate that RELEASES figures to rating, capital and pricing — checked
#      only that a period existed. The analyst who typed the revenue could make it the figure the
#      grade is computed from, in the very next request. DocGenService.confirm has always refused
#      maker == checker for a GENERATED DOCUMENT, so the platform guarded a document more strictly
#      than the inputs to the grade.
#   B. an omitted cell confidence was stored as 0.9, and EVERY derived line as 1.0 — so an EBITDA
#      computed out of a 0.31-confidence revenue exported as CERTAIN in the same CSV column as
#      genuinely measured cells. Nothing gates on confidence, so no figure moves either way; what
#      changes is that the platform stops claiming a measurement it does not have.
#   C. origination publishes latestPeriodMonths / latestAnnualisationFactor on /credit-inputs, but
#      risk-service's CreditInputsDto declared NEITHER and carries
#      @JsonIgnoreProperties(ignoreUnknown = true) — so the rating path silently dropped both and
#      could not tell a restated run-rate from the statement's own figures.
#
# FIXTURES: this section creates its OWN deals and never re-spreads ref_a, which is the
# closing-invariant subject in section 8 — it only READS ref_a's credit-inputs. REPEATABILITY:
# every deal comes from new_deal(), which mints a fresh counterparty and a fresh application
# reference per call (registration_no is not unique in the schema, which is why the suite's
# existing fixed suffixes already survive a second run), and this section writes no master record,
# so nothing it does is visible to the next run.

MAKER_SOD = "analyst.maker.sod"
CHECKER_SOD = "credit.officer"

# ---- A. the gate that releases the figures refuses the person who entered them --------------
ref_sod = new_deal("SOD")
must(*call("POST", f"/origination/api/applications/{ref_sod}/spread",
           {"periods": [period("FY2024", statement(), periodStart="2023-04-01",
                               periodEnd="2024-03-31")]},
           actor=MAKER_SOD), "spread for the SoD probe")

st, body = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm", actor=MAKER_SOD)
check("the analyst who ENTERED the spread cannot confirm it — 403 forbiddenAutonomy, not a "
      "generic 400", st == 403, f"{st} {body}")
check("...and the refusal states the maker/checker rule rather than failing anonymously",
      "maker" in json.dumps(body or {}).lower(), str(body))
gate_after_refusal = analysis(ref_sod).get("spreadConfirmed")
check("the authoritative gate stayed SHUT after the refusal (spreadConfirmed still false)",
      gate_after_refusal is False, str(gate_after_refusal))
st, rsod = call("POST", f"/risk/api/risk/{ref_sod}/rate", actor="analyst.user")
check("...so the figures genuinely did NOT reach rating (409: spread must be confirmed first)",
      st == 409, f"{st} {rsod}")

st, appc = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm",
                actor=CHECKER_SOD)
check("a SECOND named human confirms it (200) and the gate opens",
      st == 200 and (appc or {}).get("spreadConfirmed") is True, f"{st} {appc}")
st, vs = call("GET", f"/origination/api/applications/{ref_sod}/spread/versions")
vs = must(st, vs, "spread versions after confirm")
check("the timeline names BOTH humans — entered by the maker, confirmed by the checker",
      len(vs) >= 1 and vs[-1]["createdBy"] == MAKER_SOD
      and vs[-1]["confirmedBy"] == CHECKER_SOD, str(vs[-1] if vs else None))

# The rule keys off the LATEST VERSION'S AUTHOR, not a role allow-list: when the checker
# re-spreads the deal, the two swap places. That is also why e2e_spread_versions.py — v1 by
# analyst.one, v2 by analyst.two, confirmed by analyst.one — still passes untouched.
must(*call("POST", f"/origination/api/applications/{ref_sod}/spread",
           {"periods": [period("FY2024", statement(REVENUE=5.1e9), periodStart="2023-04-01",
                               periodEnd="2024-03-31")]},
           actor=CHECKER_SOD), "resubmitted spread")
gate_after_resubmit = analysis(ref_sod).get("spreadConfirmed")
check("the resubmission re-shut the gate (a new version must be checked afresh)",
      gate_after_resubmit is False, str(gate_after_resubmit))
st, body2 = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm",
                 actor=CHECKER_SOD)
check("the checker who RE-SPREAD it has become the maker, and is refused in turn (403)",
      st == 403, f"{st} {body2}")
st, appc2 = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm",
                 actor=MAKER_SOD)
check("...while the original analyst, who did not enter version 2, may now check it (200)",
      st == 200 and (appc2 or {}).get("spreadConfirmed") is True, f"{st} {appc2}")

# An OVERRIDE authors a figure just as much as typing it does — it rewrites the effective value
# every ratio is computed from — and overrideCell records no spread version. Keying the gate on
# the version alone would therefore have left the override path wide open: the overrider could
# release their own change. MAKER_SOD is not the author of version 2, so only the override rule
# can refuse them here, which is what makes this check load-bearing rather than a repeat of the
# version check above.
rev_cell = cell(per_label(analysis(ref_sod), "FY2024"), "REVENUE")
check("the REVENUE cell is addressable for the override probe",
      rev_cell is not None and rev_cell.get("id") is not None, str(rev_cell))
must(*call("PATCH", f"/origination/api/applications/spread/cells/{rev_cell['id']}/override",
           {"value": 6.5e9, "reason": "restated per audited accounts"}, actor=MAKER_SOD),
     "material override by the maker")
gate_after_override = analysis(ref_sod).get("spreadConfirmed")
check("the material override re-shut the gate", gate_after_override is False,
      str(gate_after_override))
st, body3 = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm", actor=MAKER_SOD)
check("the human who OVERRODE a standing cell cannot release it either (403), even though they "
      "did not enter this version", st == 403, f"{st} {body3}")
check("...and the refusal names the override, not the version — the two makers are distinguished",
      "overrode" in json.dumps(body3 or {}).lower(), str(body3))
st, appc3 = call("POST", f"/origination/api/applications/{ref_sod}/spread/confirm",
                 actor="credit.head")
check("a human who neither entered nor overrode the figures may release them (200)",
      st == 200 and (appc3 or {}).get("spreadConfirmed") is True, f"{st} {appc3}")


# ---- B. a confidence is either MEASURED or ABSENT — never invented ---------------------------
def cell_conf(v, conf="OMIT"):
    """One spread line. conf='OMIT' leaves the confidence key OUT of the payload entirely, which
    is how a caller declines to state one (LineInput.confidence is a boxed Double precisely so
    that absence is expressible). Any other value is sent verbatim — INCLUDING 0.0, which is a
    STATED confidence of zero and a different claim from absence."""
    c = {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "r1c1"}
    if conf != "OMIT":
        c["confidence"] = conf
    return c


CONF = {"REVENUE": "OMIT", "COGS": 0.31, "CASH": 0.0}
ref_conf = new_deal("CONF")
st, aconf = call("POST", f"/origination/api/applications/{ref_conf}/spread", {
    "periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                 "periodStart": "2023-04-01", "periodEnd": "2024-03-31",
                 "lines": {k: cell_conf(v, CONF.get(k, 0.95))
                           for k, v in statement().items()}}]}, actor="analyst.user")
aconf = must(st, aconf, "confidence-probe spread")
pconf = per_label(aconf, "FY2024")

c_rev = cell(pconf, "REVENUE")
check("the omitted-confidence line EXISTS and carries its figure (so the next check cannot be "
      "satisfied by a missing cell)",
      c_rev is not None and approx(c_rev["value"], 5.0e9, 1.0), str(c_rev))
check("an OMITTED confidence stays ABSENT — it is not back-filled with 0.9",
      c_rev is not None and c_rev.get("confidence") is None,
      str(None if c_rev is None else c_rev.get("confidence")))
c_cash = cell(pconf, "CASH")
check("a STATED 0.0 still reads as 0.0 — a zero is a measurement, and absence is not a zero",
      c_cash is not None and c_cash.get("confidence") == 0.0,
      str(None if c_cash is None else c_cash.get("confidence")))
c_cogs = cell(pconf, "COGS")
check("a stated LOW confidence round-trips verbatim (0.31): it is neither rounded nor raised",
      c_cogs is not None and c_cogs.get("confidence") == 0.31,
      str(None if c_cogs is None else c_cogs.get("confidence")))
c_nw = cell(pconf, "NET_WORTH")
check("an ordinary stated confidence still reports (0.95) — absence has not swallowed the "
      "measured ones",
      c_nw is not None and c_nw.get("confidence") == 0.95,
      str(None if c_nw is None else c_nw.get("confidence")))

deriveds = [c for c in pconf["lines"] if c["derived"]]
dkeys = {c["taxonomyKey"] for c in deriveds}
check("the period really does carry the 8 canonical derived lines, so the next check is not "
      "vacuously true over an empty list",
      len(deriveds) >= 8
      and {"GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL",
           "DEBT_SERVICE"} <= dkeys,
      str(sorted(dkeys)))
check("NO derived line claims a confidence — a deterministic computation is not a measurement, "
      "and an EBITDA built from a 0.31-confidence revenue must not export as CERTAIN",
      all(c.get("confidence") is None for c in deriveds),
      str({c["taxonomyKey"]: c.get("confidence") for c in deriveds
           if c.get("confidence") is not None}))
c_ebitda = cell(pconf, "EBITDA")
check("EBITDA is flagged derived, is silent on confidence, and its own FIGURE is unchanged "
      "(0.9bn) — this change touches the claim, never the number",
      c_ebitda is not None and c_ebitda["derived"] is True
      and c_ebitda.get("confidence") is None and approx(c_ebitda["value"], 0.9e9, 1.0),
      str(c_ebitda))

# The same honesty in the DOWNLOADED file, which is the artefact a credit committee marks up.
st, _hdr_cf, csv_cf = raw_get(f"/origination/api/applications/{ref_conf}/spread/export")
must(st, csv_cf, "confidence-probe export")
rows_cf = {r["Key"]: r for r in csvmod.DictReader(io.StringIO(csv_cf)) if r["Section"] == "LINE"}
check("CSV: the omitted-confidence row prints an EMPTY Confidence cell, not 0.90",
      "REVENUE" in rows_cf and rows_cf["REVENUE"]["Confidence"] == "",
      str(rows_cf.get("REVENUE", {}).get("Confidence")))
csv_dkeys = ("GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL",
             "DEBT_SERVICE")
check("CSV: every derived row prints an EMPTY Confidence cell, not 1.00",
      all(k in rows_cf and rows_cf[k]["Confidence"] == "" for k in csv_dkeys),
      str({k: rows_cf.get(k, {}).get("Confidence") for k in csv_dkeys}))
check("CSV: a STATED 0.0 prints as 0.00 — visibly different from the empty absent cell",
      "CASH" in rows_cf and rows_cf["CASH"]["Confidence"] == "0.00",
      str(rows_cf.get("CASH", {}).get("Confidence")))
check("CSV: a stated 0.31 prints as 0.31, so the measured ones are still readable",
      "COGS" in rows_cf and rows_cf["COGS"]["Confidence"] == "0.31",
      str(rows_cf.get("COGS", {}).get("Confidence")))


# ---- C. the annualisation footing survives the service boundary -----------------------------
# WHAT THIS DOES NOT CLAIM: no risk-service RESPONSE echoes the factor itself today, so these
# checks assert the wire document risk-service consumes plus the observable consequence of risk
# having rated on the ANNUALISED footing. Putting the factor on the rating breakdown's
# quantitativeSource block is the natural next step and is deliberately NOT asserted here,
# because it is not implemented — RatingEngine is outside this change.
ref_ann = new_deal("ANN")
must(*call("POST", f"/origination/api/applications/{ref_ann}/spread", {
    "periods": [
        period("H1FY2025", statement(flow_scale=0.5),
               periodStart="2024-04-01", periodEnd="2024-09-30"),
        period("FY2024", statement(), periodStart="2023-04-01", periodEnd="2024-03-31"),
    ]}, actor="analyst.user"), "stub spread for the boundary probe")

ci_ann = credit_inputs(ref_ann)
check("the document risk-service FETCHES states the stub's own footing (6 months, factor 2.0)",
      ci_ann.get("latestPeriodMonths") == 6
      and approx(ci_ann.get("latestAnnualisationFactor"), 2.0, 1e-9),
      f"{ci_ann.get('latestPeriodMonths')} {ci_ann.get('latestAnnualisationFactor')}")
ci_full = credit_inputs(ref_a)
check("...and a FULL-YEAR deal's document says 12 / 1.0, so the two footings are "
      "DISTINGUISHABLE instead of both reading as 'a year'",
      ci_full.get("latestPeriodMonths") == 12
      and approx(ci_full.get("latestAnnualisationFactor"), 1.0, 1e-9),
      f"{ci_full.get('latestPeriodMonths')} {ci_full.get('latestAnnualisationFactor')}")
p_ann = per_label(analysis(ref_ann), "H1FY2025")
check("the stub's own spread still REPORTS the statement's figure (2.5bn) — the footing is "
      "recorded beside the reported line, never substituted for it",
      approx(val(p_ann, "REVENUE"), 2.5e9, 1.0), str(val(p_ann, "REVENUE")))

must(*call("POST", f"/origination/api/applications/{ref_ann}/spread/confirm",
           actor="credit.officer"), "confirm the stub spread")
st, rating_ann = call("POST", f"/risk/api/risk/{ref_ann}/rate", actor="analyst.user")
rating_ann = must(st, rating_ann, "rate the stub deal")
# RatingEngine records the financials it scored under scoreBreakdown.quantitativeSource. For this
# stub it must be the ANNUALISED 5.0bn, not the reported 2.5bn: had the raw flows reached the
# scorecard, leverage would be ~2x worse and coverage ~half, on a deal nothing flagged as a stub.
qs = ((rating_ann.get("scoreBreakdown") or {}).get("quantitativeSource") or {})
fin_used = qs.get("financialsUsed") or {}
check("risk-service scored the ANNUALISED revenue (5.0bn), not the reported 2.5bn — the "
      "annualisation really does reach the grade",
      approx(fin_used.get("REVENUE"), 5.0e9, 1.0),
      f"{fin_used.get('REVENUE')} (keys={sorted(fin_used)[:6]})")
check("...and the unscaled balance-sheet stock went in unscaled (TOTAL_DEBT 1.7bn)",
      approx(fin_used.get("TOTAL_DEBT"), 1.7e9, 1.0), str(fin_used.get("TOTAL_DEBT")))
check("the rating names its figures' provenance as the confirmed spread",
      qs.get("template") == "FINANCIAL_SPREAD" and qs.get("spreadConfirmed") is True, str(qs))


# ================================================================ 8. closing invariants
print("\n== 8. CLOSING INVARIANTS — the deterministic figures of an UNTOUCHED spread are "
      "byte-identical across the whole run ==")
DET1 = det_snapshot(ref_a)
check("authoritative rating (modelGrade / finalGrade / PD) byte-identical",
      DET0 is not None and DET1 is not None
      and (DET1["modelGrade"], DET1["finalGrade"], DET1["pd"])
      == (DET0["modelGrade"], DET0["finalGrade"], DET0["pd"]),
      f"{DET0} -> {DET1}")
check("booked capital (RWA / capital required) byte-identical",
      DET0 is not None and DET1 is not None
      and (DET1["rwa"], DET1["capitalRequired"]) == (DET0["rwa"], DET0["capitalRequired"]),
      f"{DET0} -> {DET1}")
check("the whole pricing block byte-identical",
      DET0 is not None and DET1 is not None and DET1["pricing"] == DET0["pricing"],
      f"{(DET0 or {}).get('pricing')} -> {(DET1 or {}).get('pricing')}")
a_final = analysis(ref_a)
check("the untouched deal's spread is still a full-year spread with no annualisation applied",
      (a_final.get("annualisation") or {}) == {}
      and per_label(a_final, "FY2024").get("annualisationFactor") == 1.0,
      str(a_final.get("annualisation")))
check("and its reported figures still equal its annualised figures, line for line",
      all(approx(per_label(a_final, "FY2024")["annualisedValues"].get(c["taxonomyKey"]),
                 c["value"], 1e-6)
          for c in per_label(a_final, "FY2024")["lines"]),
      str(per_label(a_final, "FY2024")["annualisedValues"]))
check("its ratio set is unchanged from the pre-run reading",
      per_label(a_final, "FY2024")["ratios"] == r24,
      f"{r24} -> {per_label(a_final, 'FY2024')['ratios']}")

print(f"\n== spread depth: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
