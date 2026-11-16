#!/usr/bin/env python3
"""
Formula grammar + saved-report runner — e2e.

Two things are proved here.

1. THE FORMULA GRAMMAR (helix-common FormulaEvaluator, authored through
   FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE masters and evaluated on the DETERMINISTIC
   figure path).  The evaluator gained a bounded function set — MIN / MAX / ABS / ROUND /
   IF — plus exponentiation and comparison operators.  Every one of them is exercised
   THROUGH A REAL SPREAD with hand-derived expected numbers, because a formula's output is
   a real spread cell and a real credit ratio: it flows into credit-inputs -> rating ->
   pricing.  The additions are bounded on purpose: there are no cell/range references, no
   cross-sheet references, no array formulas, no lookup/indirection and no Excel error
   values (safeDiv -> 0 is the platform convention and contradicts #DIV/0!).  A malformed
   call — unknown function, wrong arity, missing comma, chained comparison, a function name
   used as a line — is REJECTED AT MAKER-SUBMIT naming the offending line key, not at spread
   time.

   REGRESSION GUARD is the load-bearing half: a grammar change that moves an existing
   computed figure is a failure even if it compiles.  The seeded templates must still
   resolve and still produce their documented figures (fin-mfg INVENTORY_DAYS = 91.25, the
   standard NET_LEVERAGE = 1.222, cma-schedule3's Tandon MPBF formulas still accepted), and
   the seeded PROJECTION_TEMPLATE (base_ / prev_ / driver namespace) must still validate and
   still project the same year-1 grid.

2. THE SAVED-REPORT RUNNER.  A REPORT_DEFINITION master is executed BY KEY
   (GET /portfolio/api/reports/{key}/run), which loads the governed definition server-side.
   Running the seeded RBI return by key must return exactly the figures the equivalent
   inline run returns — same engine, same deterministic aggregation, no second code path.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# A segment used by NOTHING else in the platform, so the template this suite approves can
# never out-rank another suite's (or the seeded packs') template resolution.
SEG = "FORMULA_GRAMMAR"
# A segment nothing resolves — the rejection probes are submitted against it, so even if one
# were (wrongly) accepted it could not affect a real deal.
NEVER = "FG_NEVER"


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


def msg(body):
    """The API error message, whatever shape the error body arrived in."""
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or body)
    return str(body)


def near(got, want, tol=1e-6):
    try:
        return abs(float(got) - float(want)) <= tol
    except (TypeError, ValueError):
        return False


def line(v):
    return {"value": v, "sourceDocument": "fb.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


# The standard fixture every formula e2e in the repo uses. Canonical derived lines follow
# from it deterministically:
#   GROSS_PROFIT   = REVENUE - COGS                        = 1.8e9
#   EBITDA         = GROSS_PROFIT - OPERATING_EXPENSES     = 0.9e9
#   EBIT           = EBITDA - DEPRECIATION                 = 0.7e9
#   TOTAL_DEBT     = SHORT_TERM_DEBT + LONG_TERM_DEBT      = 1.7e9
#   WORKING_CAPITAL= CURRENT_ASSETS - CURRENT_LIABILITIES  = 1.0e9
#   DEBT_SERVICE   = INTEREST_EXPENSE + CURRENT_PORTION_LTD= 0.35e9
def base_lines(extra=None):
    d = {"REVENUE": line(5e9), "COGS": line(3.2e9), "OPERATING_EXPENSES": line(0.9e9),
         "DEPRECIATION": line(0.2e9), "INTEREST_EXPENSE": line(0.15e9), "TAX": line(0.12e9),
         "TOTAL_ASSETS": line(6e9), "CURRENT_ASSETS": line(2.5e9), "CASH": line(0.6e9),
         "CURRENT_LIABILITIES": line(1.5e9), "SHORT_TERM_DEBT": line(0.5e9),
         "LONG_TERM_DEBT": line(1.2e9), "CURRENT_PORTION_LTD": line(0.2e9),
         "NET_WORTH": line(2.8e9), "CFO": line(0.7e9)}
    if extra:
        d.update({k: line(v) for k, v in extra.items()})
    return d


def deal(suffix, segment, sector="SERVICES"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Grammar {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"FB{suffix}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": sector, "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": segment,
        "facilityType": "TERM_LOAN", "requestedAmount": 200_000_000, "currency": "INR",
        "tenorMonths": 60, "purpose": "WC", "collateralType": "PROPERTY",
        "collateralValue": 250_000_000, "secured": True}, actor="rm.user")
    return must(st, app, "application")["reference"]


def submit(mtype, key, payload, actor="master.maker"):
    return call("POST", f"/config/api/masters/{mtype}",
                {"recordKey": key, "payload": payload}, actor=actor)


def fline(key, label):
    return {"key": key, "label": label}


def ff(key, label, formula):
    return {"key": key, "label": label, "formula": formula}


def template(key, selector, inputs=(), derived=(), ratios=()):
    return {"templateKey": key, "displayName": f"Formula grammar — {key}",
            "selector": selector, "extraInputLines": list(inputs),
            "extraDerivedLines": list(derived), "extraRatios": list(ratios)}


# ==================================================== 1. the grammar template
print("== 1. A template using the whole new grammar is accepted and governed ==")

# Extra inputs: INVENTORY (for the ROUND cases) and WC_OTHER_CL (for a real Tandon MPBF).
# Derived lines are declared with MPBF_BINDING ABOVE its two dependencies, so this also
# re-proves that dependency-order evaluation still holds now that formulas contain calls.
GRAMMAR = template(
    "fg-grammar", {"segment": SEG},
    inputs=[fline("INVENTORY", "Inventory"),
            fline("WC_OTHER_CL", "Other current liabilities (excl. bank borrowing)")],
    derived=[
        # ---- MIN: the binding Tandon method (declared BEFORE the two it depends on)
        ff("MPBF_BINDING", "MPBF (binding method)", "MIN(MPBF_METHOD_I_X, MPBF_METHOD_II_X)"),
        ff("MPBF_METHOD_I_X", "MPBF Method I", "0.75 * (CURRENT_ASSETS - WC_OTHER_CL)"),
        ff("MPBF_METHOD_II_X", "MPBF Method II", "0.75 * CURRENT_ASSETS - WC_OTHER_CL"),
        # ---- MAX: a floor at zero, exercised on both sides
        ff("DS_HEADROOM", "Debt-service headroom", "MAX(EBITDA - DEBT_SERVICE, 0)"),
        ff("DS_DEFICIT", "Debt-service deficit", "MAX(DEBT_SERVICE - EBITDA, 0)"),
        # ---- ABS: sign-independent working-capital swing
        ff("WC_SWING", "Working-capital swing", "ABS(CURRENT_LIABILITIES - CURRENT_ASSETS)"),
        # ---- ROUND: 1 dp (half-up) and the default 0 dp
        ff("INV_DAYS_1DP", "Inventory days (1 dp)", "ROUND(INVENTORY / COGS * 365, 1)"),
        ff("INV_DAYS_0DP", "Inventory days (whole)", "ROUND(INVENTORY / COGS * 365)"),
        # ---- IF + comparisons
        ff("SAFE_DSCR_LINE", "Guarded DSCR", "IF(DEBT_SERVICE > 0, CFO / DEBT_SERVICE, 0)"),
        ff("COVENANT_FLAG", "Net-worth covenant flag", "IF(NET_WORTH < TOTAL_DEBT, 1, 0)"),
        ff("LEVERAGE_TIER", "Leverage tier", "IF(TOTAL_DEBT / EBITDA > 1.5, 2, 1)"),
        # ---- ^ precedence / associativity / unary interaction
        ff("POW_PRECEDENCE", "Power precedence", "2 + 3 ^ 2 * 2"),
        ff("POW_RIGHT_ASSOC", "Power right-assoc", "2 ^ 3 ^ 2"),
        ff("POW_UNARY_SIGN", "Power vs sign", "0 - 2 ^ 2"),
        ff("POW_NEG_EXPONENT", "Negative exponent", "2 ^ -1"),
        ff("POW_FRACTIONAL", "Fractional exponent", "6.25 ^ 0.5"),
    ],
    ratios=[
        ff("MPBF_UTIL", "Debt / binding MPBF", "TOTAL_DEBT / MPBF_BINDING"),
        ff("SAFE_DSCR_RATIO", "Guarded DSCR (x)", "IF(DEBT_SERVICE > 0, CFO / DEBT_SERVICE, 0)"),
        ff("CAPPED_LEVERAGE", "Leverage capped at 3x", "MIN(TOTAL_DEBT / EBITDA, 3)"),
    ])

st, sub = submit("FINANCIAL_TEMPLATE", "fg-grammar", GRAMMAR)
sub = must(st, sub, "submit fg-grammar")
check("template using MIN/MAX/ABS/ROUND/IF/^ accepted, PENDING_APPROVAL",
      sub["status"] == "PENDING_APPROVAL", str(sub.get("status")))
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.maker")
check("self-approval still blocked (SoD) -> 403", st == 403, f"HTTP {st}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
check("different checker approves -> ACTIVE", st == 200 and ap["status"] == "ACTIVE", f"HTTP {st} {ap}")
st, res = call("GET", f"/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment={SEG}")
check("the approved grammar template resolves for its own segment",
      st == 200 and res["payload"]["templateKey"] == "fg-grammar",
      str(res.get("payload", {}).get("templateKey") if isinstance(res, dict) else res))


# ============================================ 2. every function through a real spread
print("== 2. Every new function computes exactly, through a real spread ==")
ref = deal("GRM", SEG)
st, a = call("POST", f"/origination/api/applications/{ref}/spread",
             {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                           "lines": base_lines({"INVENTORY": 0.8e9, "WC_OTHER_CL": 0.4e9})}]},
             actor="analyst.user")
a = must(st, a, "spread")
check("the deal resolved the grammar template",
      a.get("financialTemplate") == "fg-grammar", str(a.get("financialTemplate")))
v = {c["taxonomyKey"]: c["value"] for c in a["periods"][0]["lines"]}
r = a["periods"][0]["ratios"]

# --- MIN. Method I = 0.75 * (2.5e9 - 0.4e9) = 1.575e9; Method II = 0.75*2.5e9 - 0.4e9 = 1.475e9.
check("MPBF Method I = 1.575e9", near(v.get("MPBF_METHOD_I_X"), 1.575e9, 1.0), str(v.get("MPBF_METHOD_I_X")))
check("MPBF Method II = 1.475e9", near(v.get("MPBF_METHOD_II_X"), 1.475e9, 1.0), str(v.get("MPBF_METHOD_II_X")))
check("MIN(...) picks the binding method = 1.475e9 (and resolved its deps declared BELOW it)",
      near(v.get("MPBF_BINDING"), 1.475e9, 1.0), str(v.get("MPBF_BINDING")))

# --- MAX. EBITDA 0.9e9 - DEBT_SERVICE 0.35e9 = 0.55e9; the mirror image floors at 0.
check("MAX(EBITDA - DEBT_SERVICE, 0) = 0.55e9", near(v.get("DS_HEADROOM"), 0.55e9, 1.0), str(v.get("DS_HEADROOM")))
check("MAX(DEBT_SERVICE - EBITDA, 0) floors a negative at exactly 0",
      near(v.get("DS_DEFICIT"), 0.0, 1e-9), str(v.get("DS_DEFICIT")))

# --- ABS. CURRENT_LIABILITIES 1.5e9 - CURRENT_ASSETS 2.5e9 = -1.0e9 -> 1.0e9.
check("ABS(-1.0e9) = 1.0e9", near(v.get("WC_SWING"), 1.0e9, 1.0), str(v.get("WC_SWING")))

# --- ROUND. INVENTORY / COGS * 365 = 0.8/3.2*365 = 91.25 exactly.
check("ROUND(91.25, 1) = 91.3 (half-up)", near(v.get("INV_DAYS_1DP"), 91.3), str(v.get("INV_DAYS_1DP")))
check("ROUND(91.25) = 91 (default 0 dp)", near(v.get("INV_DAYS_0DP"), 91.0), str(v.get("INV_DAYS_0DP")))

# --- IF + comparisons. CFO 0.7e9 / DEBT_SERVICE 0.35e9 = 2.0; NET_WORTH 2.8e9 !< TOTAL_DEBT 1.7e9;
#     TOTAL_DEBT / EBITDA = 1.7/0.9 = 1.888... > 1.5.
check("IF(DEBT_SERVICE > 0, CFO / DEBT_SERVICE, 0) = 2.0 (true branch)",
      near(v.get("SAFE_DSCR_LINE"), 2.0), str(v.get("SAFE_DSCR_LINE")))
check("IF(NET_WORTH < TOTAL_DEBT, 1, 0) = 0 (false branch)",
      near(v.get("COVENANT_FLAG"), 0.0), str(v.get("COVENANT_FLAG")))
check("IF over a computed comparison (1.888 > 1.5) = 2",
      near(v.get("LEVERAGE_TIER"), 2.0), str(v.get("LEVERAGE_TIER")))

# --- ^ precedence: 2 + 3^2 * 2 = 2 + (9 * 2) = 20 (^ binds tighter than *, * than +).
check("'^' binds tighter than '*' and '*' than '+': 2 + 3 ^ 2 * 2 = 20",
      near(v.get("POW_PRECEDENCE"), 20.0), str(v.get("POW_PRECEDENCE")))
check("'^' is right-associative: 2 ^ 3 ^ 2 = 512, not 64",
      near(v.get("POW_RIGHT_ASSOC"), 512.0), str(v.get("POW_RIGHT_ASSOC")))
check("a sign binds LOOSER than '^': 0 - 2 ^ 2 = -4, not 4",
      near(v.get("POW_UNARY_SIGN"), -4.0), str(v.get("POW_UNARY_SIGN")))
check("a negative exponent parses: 2 ^ -1 = 0.5",
      near(v.get("POW_NEG_EXPONENT"), 0.5), str(v.get("POW_NEG_EXPONENT")))
check("a fractional exponent parses: 6.25 ^ 0.5 = 2.5",
      near(v.get("POW_FRACTIONAL"), 2.5), str(v.get("POW_FRACTIONAL")))

# --- ratios (3 dp platform convention) over the function-derived lines.
# TOTAL_DEBT 1.7e9 / MPBF_BINDING 1.475e9 = 1.15254... -> 1.153
check("ratio over a MIN-derived line = 1.153 (3 dp)", near(r.get("MPBF_UTIL"), 1.153, 1e-9), str(r.get("MPBF_UTIL")))
check("IF ratio = 2.0", near(r.get("SAFE_DSCR_RATIO"), 2.0, 1e-9), str(r.get("SAFE_DSCR_RATIO")))
# MIN(1.7/0.9, 3) = 1.8888... -> 1.889
check("MIN ratio caps nothing here and rounds to 1.889",
      near(r.get("CAPPED_LEVERAGE"), 1.889, 1e-9), str(r.get("CAPPED_LEVERAGE")))
check("the standard ratio set is untouched alongside the new grammar (NET_LEVERAGE = 1.222)",
      near(r.get("NET_LEVERAGE"), 1.222, 0.001), str(r.get("NET_LEVERAGE")))

# The rating/pricing feed must carry the function-computed figures, not just the grid.
st, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
ci = must(st, ci, "credit inputs")
fin = ci.get("latestFinancials", {})
check("credit-inputs (the rating/pricing feed) carries the MIN-derived MPBF line",
      near(fin.get("MPBF_BINDING"), 1.475e9, 1.0), str(fin.get("MPBF_BINDING")))
check("credit-inputs ratio set carries the IF-computed ratio",
      near(ci.get("ratios", {}).get("SAFE_DSCR_RATIO"), 2.0, 1e-9),
      str(ci.get("ratios", {}).get("SAFE_DSCR_RATIO")))

# An override still recomputes a function-derived line (freshness, now through a call).
cogs = next((c for c in a["periods"][0]["lines"] if c["taxonomyKey"] == "COGS"), None)
check("the COGS input cell is addressable", cogs is not None, "")
st, ov = call("PATCH", f"/origination/api/applications/spread/cells/{cogs['id']}/override",
              {"value": 1.6e9, "reason": "Audited restatement of cost of sales"}, actor="analyst.user")
must(st, ov, "override COGS")
st, a2 = call("GET", f"/origination/api/applications/{ref}/analysis")
a2 = must(st, a2, "analysis after override")
v2 = {c["taxonomyKey"]: c["value"] for c in a2["periods"][0]["lines"]}
# COGS 3.2e9 -> 1.6e9 => INVENTORY/COGS*365 = 182.5 exactly; ROUND(182.5, 1) = 182.5, ROUND(...) = 183.
check("ROUND(...,1) recomputed after an override: 91.3 -> 182.5",
      near(v2.get("INV_DAYS_1DP"), 182.5), str(v2.get("INV_DAYS_1DP")))
check("ROUND(...) recomputed after an override: 91 -> 183 (half-up on .5)",
      near(v2.get("INV_DAYS_0DP"), 183.0), str(v2.get("INV_DAYS_0DP")))
# EBITDA 0.9e9 -> 2.5e9 => MAX(EBITDA - DEBT_SERVICE, 0) = 2.15e9; the mirror image stays 0.
check("MAX-derived headroom recomputed: 0.55e9 -> 2.15e9",
      near(v2.get("DS_HEADROOM"), 2.15e9, 1.0), str(v2.get("DS_HEADROOM")))
check("MAX-derived deficit is still floored at 0", near(v2.get("DS_DEFICIT"), 0.0, 1e-9), str(v2.get("DS_DEFICIT")))
# TOTAL_DEBT / EBITDA falls 1.888 -> 0.68, so the IF's comparison flips branch.
check("IF-derived tier flips branch as its comparison flips: 2 -> 1",
      near(v2.get("LEVERAGE_TIER"), 1.0), str(v2.get("LEVERAGE_TIER")))
r2 = a2["periods"][0]["ratios"]
check("the MIN ratio follows the recomputed leverage: 1.889 -> 0.68",
      near(r2.get("CAPPED_LEVERAGE"), 0.68, 1e-9), str(r2.get("CAPPED_LEVERAGE")))


# ================================================ 3. malformed calls rejected at SUBMIT
print("== 3. A malformed function call is REJECTED at maker-submit, naming the line key ==")

BAD = [
    ("fg-unknown-fn", "extraDerivedLines", "SQRT_LINE", "SQRT(REVENUE)",
     ["SQRT_LINE", "SQRT"], "an unknown function"),
    ("fg-excel-range", "extraDerivedLines", "RANGE_LINE", "SUM(A1:A10)",
     ["RANGE_LINE", "SUM"], "an Excel range call (no cell/range references exist)"),
    ("fg-lookup", "extraRatios", "LOOKUP_RATIO", "VLOOKUP(REVENUE, COGS, 1)",
     ["LOOKUP_RATIO", "VLOOKUP"], "a lookup function (indirection is not in the grammar)"),
    ("fg-arity-few", "extraDerivedLines", "MIN_ONE_ARG", "MIN(REVENUE)",
     ["MIN_ONE_ARG", "2 to 8"], "MIN with one argument"),
    ("fg-arity-many", "extraDerivedLines", "ABS_TWO_ARGS", "ABS(REVENUE, COGS)",
     ["ABS_TWO_ARGS", "exactly 1 argument"], "ABS with two arguments"),
    ("fg-arity-if", "extraDerivedLines", "IF_TWO_ARGS", "IF(REVENUE > COGS, 1)",
     ["IF_TWO_ARGS", "exactly 3 arguments"], "IF with two arguments"),
    ("fg-arity-cap", "extraDerivedLines", "MIN_NINE_ARGS", "MIN(1, 2, 3, 4, 5, 6, 7, 8, 9)",
     ["MIN_NINE_ARGS", "2 to 8"], "MIN beyond the argument cap"),
    ("fg-missing-comma", "extraDerivedLines", "NO_COMMA", "MIN(REVENUE COGS)",
     ["NO_COMMA"], "a missing argument separator"),
    ("fg-unclosed-call", "extraRatios", "UNCLOSED_CALL", "MIN(REVENUE, COGS",
     ["UNCLOSED_CALL"], "an unclosed argument list"),
    ("fg-chained-cmp", "extraDerivedLines", "CHAINED_CMP", "IF(REVENUE > COGS > 0, 1, 0)",
     ["CHAINED_CMP"], "a chained comparison (silently wrong in most languages)"),
    ("fg-fn-as-line", "extraDerivedLines", "FN_AS_LINE", "MIN + 1",
     ["FN_AS_LINE", "MIN"], "a function name used as a line reference"),
]
for key, where, line_key, formula, must_contain, why in BAD:
    payload = template(key, {"segment": NEVER},
                       derived=[ff(line_key, line_key.title(), formula)] if where == "extraDerivedLines" else (),
                       ratios=[ff(line_key, line_key.title(), formula)] if where == "extraRatios" else ())
    st, b = submit("FINANCIAL_TEMPLATE", key, payload)
    check(f"{why} rejected 400", st == 400, f"HTTP {st} {msg(b)}")
    m = msg(b)
    check(f"...and the message names {' + '.join(must_contain)}",
          all(token in m for token in must_contain), m)

# Nothing rejected above may sit in the maker-checker queue.
st, pending = call("GET", "/config/api/masters/queue/pending")
pending = must(st, pending, "pending queue")
bad_keys = {k for k, *_ in BAD}
queued = {rec["recordKey"] for rec in pending} & bad_keys
check("no rejected payload reached the maker-checker queue", not queued, str(sorted(queued)))

# The rejections are AUTHORING-time: a legal use of every one of those functions is accepted.
st, ok = submit("FINANCIAL_TEMPLATE", "fg-legal-probe", template(
    "fg-legal-probe", {"segment": NEVER},
    derived=[ff("EVERY_FUNCTION", "Every function at once",
                "MIN(MAX(ABS(REVENUE - COGS), 0), ROUND(TOTAL_ASSETS, 2), "
                "IF(CFO > 0, CFO ^ 1, 0))")],
    ratios=[ff("EVERY_FUNCTION_RATIO", "Every function (ratio)",
               "IF(EBITDA >= 0, MIN(TOTAL_DEBT / EBITDA, 3), 0 - 1)")]))
check("a LEGAL use of every new function is accepted (the gate rejects malformed, not new)",
      st == 200, f"HTTP {st} {msg(ok)}")
if isinstance(ok, dict) and ok.get("id"):
    st, _ = call("POST", f"/config/api/masters/records/{ok['id']}/reject?comment=grammar+probe",
                 actor="master.checker")
    check("legal-use probe withdrawn (queue left clean)", st == 200, f"HTTP {st}")


# ====================================== 4. REGRESSION GUARD — seeded FINANCIAL_TEMPLATEs
print("== 4. REGRESSION GUARD: every seeded template still resolves and still computes ==")
for seg, want in (("MID_CORPORATE", "fin-default"), ("SME", "fin-sme")):
    st, rec = call("GET", f"/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment={seg}")
    check(f"{seg} still resolves {want}",
          st == 200 and rec["payload"]["templateKey"] == want,
          str(rec.get("payload", {}).get("templateKey") if isinstance(rec, dict) else rec))
st, r_mfg = call("GET", "/config/api/financial-templates/resolve"
                        "?jurisdiction=IN-RBI&sector=MANUFACTURING&segment=MID_CORPORATE")
check("MANUFACTURING still resolves fin-mfg (this suite's template never out-ranks it)",
      st == 200 and r_mfg["payload"]["templateKey"] == "fin-mfg",
      str(r_mfg.get("payload", {}).get("templateKey") if isinstance(r_mfg, dict) else r_mfg))

# Every ACTIVE seeded template's formulas must still ANALYSE cleanly. Re-submitting each
# payload verbatim under a never-resolving selector is the cheapest way to run the whole
# corpus (31-odd templates across MasterSeeder + the three CAM-pack seeders) back through
# the authoring gate: an accepted payload proves the new grammar still parses every seeded
# formula. Each probe is withdrawn immediately, so no resolution is affected.
st, all_ft = call("GET", "/config/api/masters/FINANCIAL_TEMPLATE")
all_ft = must(st, all_ft, "financial templates")
seeded = [t for t in all_ft if t.get("status") == "ACTIVE" and t["recordKey"] != "fg-grammar"]
check("the seeded FINANCIAL_TEMPLATE corpus is present (>= 25 active charts)",
      len(seeded) >= 25, f"{len(seeded)} active")
reparsed, reparse_failures = 0, []
for t in seeded:
    payload = dict(t.get("payload") or {})
    probe_key = f"fg-reparse-{t['recordKey']}"
    payload["templateKey"] = probe_key
    payload["selector"] = {"segment": NEVER}          # can never win a real resolution
    st, b = submit("FINANCIAL_TEMPLATE", probe_key, payload)
    if st == 200:
        reparsed += 1
        if isinstance(b, dict) and b.get("id"):
            call("POST", f"/config/api/masters/records/{b['id']}/reject?comment=reparse+probe",
                 actor="master.checker")
    else:
        reparse_failures.append(f"{t['recordKey']}: {msg(b)}")
check("EVERY seeded template's formulas still pass the authoring gate under the new grammar",
      not reparse_failures, "; ".join(reparse_failures[:3]))
check(f"...{reparsed} seeded charts re-validated", reparsed == len(seeded), f"{reparsed}/{len(seeded)}")
st, pending2 = call("GET", "/config/api/masters/queue/pending")
pending2 = must(st, pending2, "pending queue after reparse")
left = [rec["recordKey"] for rec in pending2 if str(rec.get("recordKey", "")).startswith("fg-reparse-")]
check("every re-parse probe was withdrawn (queue left as found)", not left, str(left[:5]))

# ...and the seeded figures themselves are byte-identical.
ref_mfg = deal("MFG", "MID_CORPORATE", "MANUFACTURING")
st, am = call("POST", f"/origination/api/applications/{ref_mfg}/spread",
              {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                            "lines": base_lines({"INVENTORY": 0.8e9, "CAPACITY_UTIL_PCT": 82})}]},
              actor="analyst.user")
am = must(st, am, "mfg spread")
vm = {c["taxonomyKey"]: c["value"] for c in am["periods"][0]["lines"]}
rm_ = am["periods"][0]["ratios"]
check("seeded fin-mfg INVENTORY_DAYS is still exactly 91.25",
      near(vm.get("INVENTORY_DAYS"), 91.25), str(vm.get("INVENTORY_DAYS")))
check("seeded fin-mfg ASSET_TURNOVER is still 0.833",
      near(rm_.get("ASSET_TURNOVER"), 0.833, 1e-9), str(rm_.get("ASSET_TURNOVER")))
check("standard NET_LEVERAGE is still 1.222", near(rm_.get("NET_LEVERAGE"), 1.222, 0.001),
      str(rm_.get("NET_LEVERAGE")))
check("standard DSCR is still computed", rm_.get("DSCR") is not None, str(sorted(rm_.keys())))
# Canonical derived lines are the arithmetic the grammar change must not have moved.
for key, want in (("GROSS_PROFIT", 1.8e9), ("EBITDA", 0.9e9), ("EBIT", 0.7e9),
                  ("TOTAL_DEBT", 1.7e9), ("WORKING_CAPITAL", 1.0e9), ("DEBT_SERVICE", 0.35e9)):
    check(f"canonical {key} still = {want:g}", near(vm.get(key), want, 1.0), str(vm.get(key)))


# ============================== 5. REGRESSION GUARD — PROJECTION_TEMPLATE (base_/prev_)
print("== 5. REGRESSION GUARD: a base_/prev_ PROJECTION_TEMPLATE still validates + projects ==")
proj = {"templateKey": "fg-proj-probe", "displayName": "Grammar probe projection",
        "selector": {"segment": NEVER}, "horizonYears": 3,
        "drivers": [{"key": "revenue_growth", "label": "Growth", "defaultValue": 0.08},
                    {"key": "ebitda_margin", "label": "Margin", "defaultValue": 0.18}],
        "lines": [{"key": "REVENUE", "label": "Revenue",
                   "formula": "prev_REVENUE * (1 + revenue_growth)", "seedFrom": "REVENUE"},
                  {"key": "EBITDA", "label": "EBITDA", "formula": "REVENUE * ebitda_margin",
                   "seedFrom": "EBITDA"},
                  {"key": "GROWTH_VS_BASE", "label": "Growth vs base",
                   "formula": "REVENUE / base_REVENUE"},
                  # the new grammar is legal here too, over the same namespace
                  {"key": "GUARDED_MARGIN", "label": "Guarded margin",
                   "formula": "IF(REVENUE > 0, ROUND(EBITDA / REVENUE, 4), 0)"}]}
st, pj = submit("PROJECTION_TEMPLATE", "fg-proj-probe", proj)
check("a projection template over drivers + base_<LINE> + prev_<LINE> still validates",
      st == 200, f"HTTP {st} {msg(pj)}")
if isinstance(pj, dict) and pj.get("id"):
    st, _ = call("POST", f"/config/api/masters/records/{pj['id']}/reject?comment=grammar+probe",
                 actor="master.checker")
    check("projection probe withdrawn (queue left clean)", st == 200, f"HTTP {st}")

# The seeded proj-corp-v1 must still project the SAME year-1 grid. Hand-derived from the
# fixture (base REVENUE 5e9, EBITDA 0.9e9, TOTAL_DEBT 1.7e9, CFO 0.7e9) and the seeded
# driver defaults (growth .10, margin .18, rate .09, amortisation .15, tax .25, capex .05):
#   REVENUE      = 5e9 * 1.10                       = 5.5e9
#   EBITDA       = 5.5e9 * 0.18                     = 0.99e9
#   DEBT         = 1.7e9 * 0.85                     = 1.445e9
#   INTEREST     = 1.7e9 * 0.09                     = 0.153e9
#   TAX          = (0.99e9 - 0.153e9) * 0.25        = 0.20925e9
#   PAT          = 0.99e9 - 0.153e9 - 0.20925e9     = 0.62775e9
#   CFO          = 0.99e9 - 0.20925e9               = 0.78075e9
#   DEBT_SERVICE = 0.153e9 + 1.7e9 * 0.15           = 0.408e9
#   DSCR         = 0.78075e9 / 0.408e9 -> round2     = 1.91
ref_prj = deal("PRJ", "MID_CORPORATE", "SERVICES")
st, _sp = call("POST", f"/origination/api/applications/{ref_prj}/spread",
               {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                             "lines": base_lines()}]}, actor="analyst.user")
must(st, _sp, "projection deal spread")
call("POST", f"/origination/api/applications/{ref_prj}/spread/confirm", actor="credit.officer")
call("POST", f"/risk/api/risk/{ref_prj}/rate", actor="analyst.user")
call("POST", f"/risk/api/risk/{ref_prj}/rating/confirm", actor="credit.officer")
st, pv = call("GET", f"/risk/api/risk/{ref_prj}/projection")
pv = must(st, pv, "projection view")
check("the seeded proj-corp-v1 still resolves", pv.get("templateKey") == "proj-corp-v1",
      str(pv.get("templateKey")))
y1 = (pv.get("years") or [{}])[0].get("values", {})
for key, want in (("REVENUE", 5.5e9), ("EBITDA", 0.99e9), ("DEBT", 1.445e9),
                  ("INTEREST", 0.153e9), ("TAX", 0.20925e9), ("PAT", 0.62775e9),
                  ("CFO", 0.78075e9), ("CAPEX", 0.275e9), ("DEBT_SERVICE", 0.408e9)):
    check(f"projection Y1 {key} still = {want:g}", near(y1.get(key), want, 1.0), str(y1.get(key)))
check("projection Y1 DSCR still = 1.91 (2 dp convention)", near(y1.get("DSCR"), 1.91, 1e-9),
      str(y1.get("DSCR")))


# ==================================== 6. saved REPORT_DEFINITION runs by key, same figures
print("== 6. A saved REPORT_DEFINITION runs BY KEY and returns the inline run's figures ==")
st, defs = call("GET", "/config/api/masters/REPORT_DEFINITION")
defs = must(st, defs, "report definitions")
active_defs = [d for d in defs if d.get("status") == "ACTIVE"]
check("the seeded RBI regulatory returns are ACTIVE saved definitions",
      any(d["recordKey"] == "rbi-rating-distribution" for d in active_defs),
      str(sorted(d["recordKey"] for d in active_defs)[:8]))
saved_def = next((d for d in active_defs if d["recordKey"] == "rbi-rating-distribution"), None)
check("the saved definition is readable through the master engine", saved_def is not None, "")

if saved_def:
    key = saved_def["recordKey"]
    # The UI's saved-report runner: GET .../{key}/run — the definition is loaded SERVER-SIDE.
    st, by_key = call("GET", f"/portfolio/api/reports/{key}/run", actor="credit.officer")
    by_key = must(st, by_key, "saved run")
    check("the saved definition executes by key", by_key.get("datasetKey") == "EXPOSURE_BOOK",
          str(by_key.get("datasetKey")))
    # The same definition posted inline must produce byte-identical output.
    st, inline = call("POST", "/portfolio/api/reports/run", saved_def["payload"], actor="credit.officer")
    inline = must(st, inline, "inline run")
    check("saved-by-key and inline runs return the SAME columns",
          [c.get("key") for c in by_key.get("columns", [])] == [c.get("key") for c in inline.get("columns", [])],
          f"{[c.get('key') for c in by_key.get('columns', [])]} vs {[c.get('key') for c in inline.get('columns', [])]}")
    check("saved-by-key and inline runs return the SAME rows",
          by_key.get("rows") == inline.get("rows"),
          f"{len(by_key.get('rows', []))} vs {len(inline.get('rows', []))} rows")
    check("saved-by-key and inline runs return the SAME totals",
          by_key.get("totals") == inline.get("totals"),
          f"{by_key.get('totals')} vs {inline.get('totals')}")
    check("saved-by-key and inline runs scanned the same book",
          by_key.get("scannedRows") == inline.get("scannedRows"),
          f"{by_key.get('scannedRows')} vs {inline.get('scannedRows')}")

    # Governance on the runner: it needs a named actor holding the report-run role.
    st, anon = call("GET", f"/portfolio/api/reports/{key}/run", actor="")
    check("a blank X-Actor cannot run a saved report -> 403 (named actor required, as on /run)",
          st == 403, f"HTTP {st} {msg(anon)}")
    st, missing = call("GET", "/portfolio/api/reports/fg-no-such-report/run", actor="credit.officer")
    check("an unknown report key -> 404, not a silent empty result", st == 404, f"HTTP {st} {msg(missing)}")

    # And a definition still PENDING_APPROVAL is not runnable — approval is the gate.
    st, draft = call("POST", "/config/api/masters/REPORT_DEFINITION",
                     {"recordKey": "fg-pending-report",
                      "payload": {"title": "Pending draft", "dataset": "EXPOSURE_BOOK",
                                  "dimensions": ["segment"],
                                  "measures": [{"field": "ead", "agg": "SUM", "as": "totalEad"}]}},
                     actor="master.maker")
    draft = must(st, draft, "pending report definition")
    check("the draft is PENDING_APPROVAL", draft.get("status") == "PENDING_APPROVAL", str(draft.get("status")))
    st, denied = call("GET", "/portfolio/api/reports/fg-pending-report/run", actor="credit.officer")
    check("an unapproved definition cannot be run by key -> 404", st == 404, f"HTTP {st} {msg(denied)}")
    st, _ = call("POST", f"/config/api/masters/records/{draft['id']}/reject?comment=runner+probe",
                 actor="master.checker")
    check("runner probe withdrawn (queue left clean)", st == 200, f"HTTP {st}")


print(f"\n== formula grammar + saved-report runner e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
