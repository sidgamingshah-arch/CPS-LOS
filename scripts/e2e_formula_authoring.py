#!/usr/bin/env python3
"""
Governed formula authoring — e2e.

FINANCIAL_TEMPLATE and PROJECTION_TEMPLATE carry ANALYST-AUTHORED FORMULAS that are
evaluated on the DETERMINISTIC figure path (a template derived line becomes a real spread
cell; a template ratio flows into credit-inputs -> rating -> pricing). The evaluator
resolves an unknown identifier to 0 — right at runtime, catastrophic at authoring time:
"REVENEU / COGS" would compute 0 forever and nothing would complain.

This suite is the governance around those formulas:

  1. Authoring gate — a formula that would silently resolve to 0, or blow up at spread
     time, is REJECTED at maker-submit with a 400 that names the offending line key:
     unknown identifier, unbalanced parentheses, dependency cycle, key collision with the
     canonical chart / the standard ratio set, a projection forward reference. Rejected
     payloads never reach the maker-checker queue.
  2. Topological evaluation — a VALID template whose derived lines are declared in the
     WRONG order still computes the right figures (dependency order, not declaration
     order). Exact numbers asserted.
  3. Freshness — after an analyst overrides an input cell, the TEMPLATE-derived lines are
     recomputed (they used to go stale while the canonical derived lines were refreshed),
     so no stale deterministic figure reaches GET /analysis or GET /credit-inputs.
  4. Regression guard — the templates already seeded in the platform still resolve and
     still produce their documented figures (fin-mfg INVENTORY_DAYS = 91.25, the standard
     ratio set unchanged): the new validation and ordering are behaviour-preserving for
     valid input.
  5. Maker-checker / SoD on template submission is untouched.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# A segment used by NOTHING else in the platform, so the templates this suite approves
# can never out-rank another suite's template resolution.
SEG = "FORMULA_LAB"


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


def submit(mtype, key, payload, actor="master.maker"):
    return call("POST", f"/config/api/masters/{mtype}",
                {"recordKey": key, "payload": payload}, actor=actor)


def line(v):
    return {"value": v, "sourceDocument": "fa.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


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


def deal(suffix, segment, sector):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Formula {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"FA{suffix}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": sector, "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": 200_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 250_000_000, "secured": True}, actor="rm.user")
    return must(st, app, "application")["reference"]


def fline(key, label):
    return {"key": key, "label": label}


def ff(key, label, formula):
    return {"key": key, "label": label, "formula": formula}


def template(key, selector, inputs=(), derived=(), ratios=()):
    return {"templateKey": key, "displayName": f"Formula authoring — {key}",
            "selector": selector, "extraInputLines": list(inputs),
            "extraDerivedLines": list(derived), "extraRatios": list(ratios)}


# ============================================================ 1. the authoring gate
print("== 1. A formula that would silently resolve to 0 is REJECTED at submit ==")

# (a) A typo'd line key. Today this computes 0 forever and flows into rating/pricing.
st, b = submit("FINANCIAL_TEMPLATE", "fa-typo", template(
    "fa-typo", {"segment": "FA_NEVER"},
    derived=[ff("GROSS_MARGIN_ADJ", "Gross margin (adj)", "REVENEU - COGS")]))
check("unknown identifier rejected (400)", st == 400, f"HTTP {st} {b}")
check("...and the message names the offending line key + the bad identifier",
      "GROSS_MARGIN_ADJ" in msg(b) and "REVENEU" in msg(b), msg(b))

# (b) Unbalanced parentheses — used to be accepted at save time and throw at SPREAD time,
#     400-ing POST /spread AND GET /analysis for every deal matching the template.
st, b = submit("FINANCIAL_TEMPLATE", "fa-paren", template(
    "fa-paren", {"segment": "FA_NEVER"},
    ratios=[ff("BROKEN_COVER", "Broken cover", "(EBITDA - TAX / DEBT_SERVICE")]))
check("unbalanced parentheses rejected at SUBMIT time, not at spread time", st == 400, f"HTTP {st} {b}")
check("...naming the ratio key", "BROKEN_COVER" in msg(b), msg(b))

# (c) A dependency cycle can never be evaluated in any order.
st, b = submit("FINANCIAL_TEMPLATE", "fa-cycle", template(
    "fa-cycle", {"segment": "FA_NEVER"},
    derived=[ff("CYCLE_A", "A", "CYCLE_B + 1"), ff("CYCLE_B", "B", "CYCLE_A * 2")]))
check("dependency cycle rejected", st == 400, f"HTTP {st} {b}")
check("...naming both lines in the cycle",
      "CYCLE_A" in msg(b) and "CYCLE_B" in msg(b), msg(b))

# (d) A derived key that collides with a canonical chart key silently created a DUPLICATE cell.
st, b = submit("FINANCIAL_TEMPLATE", "fa-dupderived", template(
    "fa-dupderived", {"segment": "FA_NEVER"},
    derived=[ff("EBITDA", "My EBITDA", "REVENUE * 0.2")]))
check("derived key colliding with a canonical chart line rejected", st == 400, f"HTTP {st} {b}")
check("...explaining the duplicate-cell collision", "EBITDA" in msg(b), msg(b))

# (e) A ratio key that collides with the standard ratio set was SILENTLY DROPPED.
st, b = submit("FINANCIAL_TEMPLATE", "fa-dupratio", template(
    "fa-dupratio", {"segment": "FA_NEVER"},
    ratios=[ff("DSCR", "My DSCR", "CFO / DEBT_SERVICE")]))
check("ratio key colliding with a standard ratio rejected", st == 400, f"HTTP {st} {b}")
check("...explaining that the standard set wins (it used to be dropped in silence)",
      "DSCR" in msg(b), msg(b))

# (f) An extra INPUT line colliding with a canonical key would list the same cell twice.
st, b = submit("FINANCIAL_TEMPLATE", "fa-dupinput", template(
    "fa-dupinput", {"segment": "FA_NEVER"},
    inputs=[fline("REVENUE", "My revenue")]))
check("extra input line colliding with a canonical chart line rejected", st == 400, f"HTTP {st} {b}")

# (g) A declared derived line with no formula is listed in the chart but never computed.
st, b = submit("FINANCIAL_TEMPLATE", "fa-noformula", template(
    "fa-noformula", {"segment": "FA_NEVER"},
    derived=[fline("ORPHAN_LINE", "Orphan")]))
check("derived line declared without a formula rejected", st == 400, f"HTTP {st} {b}")
check("...naming the orphan line", "ORPHAN_LINE" in msg(b), msg(b))

# (h) PROJECTION_TEMPLATE: risk-service evaluates lines in DECLARATION order, so a forward
#     reference resolves to 0 for the whole horizon.
proj_fwd = {"templateKey": "fa-proj-fwd", "displayName": "Forward ref", "selector": {"segment": "FA_NEVER"},
            "horizonYears": 3,
            "drivers": [{"key": "revenue_growth", "label": "Growth", "defaultValue": 0.05},
                        {"key": "ebitda_margin", "label": "Margin", "defaultValue": 0.18}],
            "lines": [{"key": "EBITDA", "label": "EBITDA", "formula": "REVENUE * ebitda_margin"},
                      {"key": "REVENUE", "label": "Revenue",
                       "formula": "prev_REVENUE * (1 + revenue_growth)", "seedFrom": "REVENUE"}]}
st, b = submit("PROJECTION_TEMPLATE", "fa-proj-fwd", proj_fwd)
check("projection forward reference rejected (declaration-order engine)", st == 400, f"HTTP {st} {b}")
check("...naming the referencing line and the line declared below it",
      "EBITDA" in msg(b) and "REVENUE" in msg(b), msg(b))

proj_driver = {"templateKey": "fa-proj-drv", "displayName": "Bad driver", "selector": {"segment": "FA_NEVER"},
               "horizonYears": 3,
               "drivers": [{"key": "revenue_growth", "label": "Growth", "defaultValue": 0.05}],
               "lines": [{"key": "REVENUE", "label": "Revenue",
                          "formula": "prev_REVENUE * (1 + growth_rate)", "seedFrom": "REVENUE"}]}
st, b = submit("PROJECTION_TEMPLATE", "fa-proj-drv", proj_driver)
check("projection reference to a non-existent driver rejected", st == 400, f"HTTP {st} {b}")
check("...naming the unknown driver", "growth_rate" in msg(b), msg(b))

# (i) An empty / key-less payload would go ACTIVE and then resolve as the literal template
#     "(none)" — an approved master indistinguishable from "no template resolved".
st, b = submit("FINANCIAL_TEMPLATE", "fa-empty", {})
check("template payload with no templateKey rejected", st == 400, f"HTTP {st} {b}")
check("...saying why (it would resolve as \"(none)\")", "templateKey" in msg(b), msg(b))

# Nothing rejected above may sit in the maker-checker queue.
st, pending = call("GET", "/config/api/masters/queue/pending")
pending = must(st, pending, "pending queue")
bad_keys = {"fa-typo", "fa-paren", "fa-cycle", "fa-dupderived", "fa-dupratio",
            "fa-dupinput", "fa-noformula", "fa-proj-fwd", "fa-proj-drv", "fa-empty"}
queued = {r["recordKey"] for r in pending} & bad_keys
check("no rejected payload reached the maker-checker queue", not queued, str(sorted(queued)))


print("== 2. The legal namespace covers the WHOLE canonical chart (drift guard) ==")
# config-service holds its own copy of the canonical chart to validate against. If that copy
# ever drifts from origination-service's CanonicalTaxonomy, a legitimate formula starts being
# rejected — this assertion is what catches it. Submitted only (never approved), so it cannot
# affect any other suite's template resolution.
CANONICAL = ["REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE", "TAX",
             "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES", "SHORT_TERM_DEBT",
             "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO",
             "GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT", "WORKING_CAPITAL",
             "DEBT_SERVICE"]
st, b = submit("FINANCIAL_TEMPLATE", "fa-canonical", template(
    "fa-canonical", {"segment": "FA_NEVER"},
    derived=[ff("CANONICAL_SUM", "Every canonical line", " + ".join(CANONICAL))]))
check("every canonical input + derived key is a legal identifier", st == 200, f"HTTP {st} {msg(b)}")
check("...and it lands PENDING_APPROVAL (governed, inert until approved)",
      st == 200 and b.get("status") == "PENDING_APPROVAL", str(b if st != 200 else b.get("status")))

# A valid projection template (drivers + base_/prev_ prefixed forms) must pass too.
proj_ok = {"templateKey": "fa-proj-ok", "displayName": "Valid projection", "selector": {"segment": "FA_NEVER"},
           "horizonYears": 3,
           "drivers": [{"key": "revenue_growth", "label": "Growth", "defaultValue": 0.08},
                       {"key": "ebitda_margin", "label": "Margin", "defaultValue": 0.18}],
           "lines": [{"key": "REVENUE", "label": "Revenue",
                      "formula": "prev_REVENUE * (1 + revenue_growth)", "seedFrom": "REVENUE"},
                     {"key": "EBITDA", "label": "EBITDA", "formula": "REVENUE * ebitda_margin",
                      "seedFrom": "EBITDA"},
                     {"key": "GROWTH_VS_BASE", "label": "Growth vs base",
                      "formula": "REVENUE / base_REVENUE"}]}
st, pj = submit("PROJECTION_TEMPLATE", "fa-proj-ok", proj_ok)
check("valid projection formulas (driver, prev_<LINE>, base_<LINE>, earlier line) accepted",
      st == 200, f"HTTP {st} {msg(pj)}")

# Both drift-guard records exist only to prove the validator ACCEPTS them; withdraw them so the
# maker-checker queue is left as it was found (and neither can ever resolve for a real deal).
for rec, label in ((b, "fa-canonical"), (pj, "fa-proj-ok")):
    if isinstance(rec, dict) and rec.get("id"):
        st, _ = call("POST", f"/config/api/masters/records/{rec['id']}/reject?comment=drift-guard+probe",
                     actor="master.checker")
        check(f"{label} drift-guard probe withdrawn (queue left clean)", st == 200, f"HTTP {st}")


print("== 3. A valid template is still governed by maker-checker / SoD ==")
# Derived lines are declared in DELIBERATELY WRONG order (each references the line BELOW it).
# Declaration-order evaluation would yield WEEKS=0, DAYS=0, TURNS=4; dependency order yields
# TURNS=4, DAYS=91.25, WEEKS=13.0357.
lab = template("fa-lab", {"segment": SEG},
               inputs=[fline("INVENTORY", "Inventory")],
               derived=[ff("STOCK_COVER_WEEKS", "Stock cover (weeks)", "STOCK_COVER_DAYS / 7"),
                        ff("STOCK_COVER_DAYS", "Stock cover (days)", "365 / INVENTORY_TURNS"),
                        ff("INVENTORY_TURNS", "Inventory turns (x)", "COGS / INVENTORY")],
               ratios=[ff("STOCK_COVER_MONTHS", "Stock cover (months)", "STOCK_COVER_DAYS / 30")])
st, sub = submit("FINANCIAL_TEMPLATE", "fa-lab", lab)
sub = must(st, sub, "submit fa-lab")
check("out-of-order but VALID template accepted, PENDING_APPROVAL",
      sub["status"] == "PENDING_APPROVAL", str(sub.get("status")))
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.maker")
check("self-approval still blocked (SoD) -> 403", st == 403, f"HTTP {st}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
check("different checker approves -> ACTIVE", st == 200 and ap["status"] == "ACTIVE", f"HTTP {st} {ap}")
st, res = call("GET", f"/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment={SEG}")
check("the approved template resolves for its segment",
      st == 200 and res["payload"]["templateKey"] == "fa-lab",
      str(res.get("payload", {}).get("templateKey") if isinstance(res, dict) else res))


print("== 4. Topological evaluation: wrong declaration order still computes correctly ==")
ref = deal("LAB", SEG, "SERVICES")
st, a = call("POST", f"/origination/api/applications/{ref}/spread",
             {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                           "lines": base_lines({"INVENTORY": 0.8e9})}]}, actor="analyst.user")
a = must(st, a, "spread")
check("the deal resolved the out-of-order template", a.get("financialTemplate") == "fa-lab",
      str(a.get("financialTemplate")))
vals = {c["taxonomyKey"]: c["value"] for c in a["periods"][0]["lines"]}
# INVENTORY_TURNS = COGS / INVENTORY = 3.2e9 / 0.8e9 = 4.0
check("INVENTORY_TURNS (declared LAST, depends on nothing else) = 4.0",
      abs(vals.get("INVENTORY_TURNS", -1) - 4.0) < 1e-6, str(vals.get("INVENTORY_TURNS")))
# STOCK_COVER_DAYS = 365 / INVENTORY_TURNS = 91.25  (0 under declaration order)
check("STOCK_COVER_DAYS (declared ABOVE its dependency) = 91.25, not 0",
      abs(vals.get("STOCK_COVER_DAYS", -1) - 91.25) < 1e-6, str(vals.get("STOCK_COVER_DAYS")))
# STOCK_COVER_WEEKS = 91.25 / 7 = 13.0357…  (two levels of forward reference)
check("STOCK_COVER_WEEKS (two levels of forward reference) = 13.0357, not 0",
      abs(vals.get("STOCK_COVER_WEEKS", -1) - 13.035714) < 1e-4, str(vals.get("STOCK_COVER_WEEKS")))
r = a["periods"][0]["ratios"]
# STOCK_COVER_MONTHS = 91.25 / 30 = 3.0417 -> 3.042 (3dp ratio convention)
check("a template RATIO over a template-derived line = 3.042",
      abs(r.get("STOCK_COVER_MONTHS", -1) - 3.042) < 0.001, str(r.get("STOCK_COVER_MONTHS")))
check("the standard ratio set is unchanged alongside the extras (NET_LEVERAGE = 1.222)",
      abs(r.get("NET_LEVERAGE", -1) - 1.222) < 0.01, str(r.get("NET_LEVERAGE")))


print("== 5. Overriding an input recomputes the TEMPLATE-derived lines (no stale figure) ==")
cogs_cell = next((c for c in a["periods"][0]["lines"] if c["taxonomyKey"] == "COGS"), None)
check("the COGS input cell is addressable", cogs_cell is not None, "")
st, ov = call("PATCH", f"/origination/api/applications/spread/cells/{cogs_cell['id']}/override",
              {"value": 1.6e9, "reason": "Audited restatement of cost of sales"}, actor="analyst.user")
ov = must(st, ov, "override COGS")
check("COGS override accepted and flagged material", ov["overridden"] and ov["materialOverride"], str(ov))

st, a2 = call("GET", f"/origination/api/applications/{ref}/analysis")
a2 = must(st, a2, "analysis after override")
v2 = {c["taxonomyKey"]: c["value"] for c in a2["periods"][0]["lines"]}
# COGS 3.2e9 -> 1.6e9: TURNS = 2.0, DAYS = 182.5, WEEKS = 26.0714
check("template-derived INVENTORY_TURNS recomputed 4.0 -> 2.0 (was STALE before)",
      abs(v2.get("INVENTORY_TURNS", -1) - 2.0) < 1e-6, str(v2.get("INVENTORY_TURNS")))
check("dependent template line STOCK_COVER_DAYS recomputed 91.25 -> 182.5",
      abs(v2.get("STOCK_COVER_DAYS", -1) - 182.5) < 1e-6, str(v2.get("STOCK_COVER_DAYS")))
check("second-level STOCK_COVER_WEEKS recomputed 13.0357 -> 26.0714",
      abs(v2.get("STOCK_COVER_WEEKS", -1) - 26.071428) < 1e-4, str(v2.get("STOCK_COVER_WEEKS")))
# Canonical derived lines were always recomputed — prove that is still true.
check("canonical GROSS_PROFIT recomputed to 3.4e9 (unchanged behaviour)",
      abs(v2.get("GROSS_PROFIT", -1) - 3.4e9) < 1.0, str(v2.get("GROSS_PROFIT")))
check("canonical EBITDA recomputed to 2.5e9 (unchanged behaviour)",
      abs(v2.get("EBITDA", -1) - 2.5e9) < 1.0, str(v2.get("EBITDA")))
r2 = a2["periods"][0]["ratios"]
# 182.5 / 30 = 6.0833 -> 6.083
check("the template ratio over the recomputed line follows: 3.042 -> 6.083",
      abs(r2.get("STOCK_COVER_MONTHS", -1) - 6.083) < 0.001, str(r2.get("STOCK_COVER_MONTHS")))

# The figure path risk-service reads must carry the FRESH values, not the pre-override ones.
st, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
ci = must(st, ci, "credit inputs")
fin = ci.get("latestFinancials", {})
check("credit-inputs (the rating/pricing feed) carries the recomputed template line",
      abs(fin.get("STOCK_COVER_DAYS", -1) - 182.5) < 1e-6, str(fin.get("STOCK_COVER_DAYS")))
check("credit-inputs ratio set carries the recomputed template ratio",
      abs(ci.get("ratios", {}).get("STOCK_COVER_MONTHS", -1) - 6.083) < 0.001,
      str(ci.get("ratios", {}).get("STOCK_COVER_MONTHS")))


print("== 6. Regression guard: the seeded templates still resolve and still compute ==")
st, r_def = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment=MID_CORPORATE")
check("MID_CORPORATE still resolves fin-default",
      st == 200 and r_def["payload"]["templateKey"] == "fin-default",
      str(r_def.get("payload", {}).get("templateKey") if isinstance(r_def, dict) else r_def))
st, r_sme = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment=SME")
check("SME still resolves fin-sme",
      st == 200 and r_sme["payload"]["templateKey"] == "fin-sme",
      str(r_sme.get("payload", {}).get("templateKey") if isinstance(r_sme, dict) else r_sme))
st, r_mfg = call("GET", "/config/api/financial-templates/resolve"
                        "?jurisdiction=IN-RBI&sector=MANUFACTURING&segment=MID_CORPORATE")
check("MANUFACTURING still resolves fin-mfg (this suite's template never out-ranks it)",
      st == 200 and r_mfg["payload"]["templateKey"] == "fin-mfg",
      str(r_mfg.get("payload", {}).get("templateKey") if isinstance(r_mfg, dict) else r_mfg))

ref_mfg = deal("MFG", "MID_CORPORATE", "MANUFACTURING")
st, am = call("POST", f"/origination/api/applications/{ref_mfg}/spread",
              {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                            "lines": base_lines({"INVENTORY": 0.8e9, "CAPACITY_UTIL_PCT": 82})}]},
              actor="analyst.user")
am = must(st, am, "mfg spread")
vm = {c["taxonomyKey"]: c["value"] for c in am["periods"][0]["lines"]}
# The figure e2e_fintemplate documents: INVENTORY / COGS * 365 = 0.8/3.2*365 = 91.25.
check("seeded fin-mfg INVENTORY_DAYS still = 91.25 (behaviour-preserving)",
      abs(vm.get("INVENTORY_DAYS", -1) - 91.25) < 0.5, str(vm.get("INVENTORY_DAYS")))
rm_ = am["periods"][0]["ratios"]
check("seeded fin-mfg ASSET_TURNOVER still = 0.833",
      abs(rm_.get("ASSET_TURNOVER", -1) - 0.833) < 0.01, str(rm_.get("ASSET_TURNOVER")))
check("standard ratios on the seeded chart unchanged (NET_LEVERAGE = 1.222)",
      abs(rm_.get("NET_LEVERAGE", -1) - 1.222) < 0.01, str(rm_.get("NET_LEVERAGE")))
# A canonical-only override still behaves exactly as before (no template derived line involved).
mfg_cogs = next((c for c in am["periods"][0]["lines"] if c["taxonomyKey"] == "COGS"), None)
st, ovm = call("PATCH", f"/origination/api/applications/spread/cells/{mfg_cogs['id']}/override",
               {"value": 1.6e9, "reason": "Audited restatement"}, actor="analyst.user")
must(st, ovm, "mfg override")
st, am2 = call("GET", f"/origination/api/applications/{ref_mfg}/analysis")
am2 = must(st, am2, "mfg analysis")
vm2 = {c["taxonomyKey"]: c["value"] for c in am2["periods"][0]["lines"]}
# 0.8e9 / 1.6e9 * 365 = 182.5 — the seeded template's derived line is fresh too.
check("seeded fin-mfg INVENTORY_DAYS is recomputed after an override (91.25 -> 182.5)",
      abs(vm2.get("INVENTORY_DAYS", -1) - 182.5) < 0.5, str(vm2.get("INVENTORY_DAYS")))
check("seeded chart canonical EBITDA recomputed to 2.5e9",
      abs(vm2.get("EBITDA", -1) - 2.5e9) < 1.0, str(vm2.get("EBITDA")))


print(f"\n== governed formula authoring e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
