#!/usr/bin/env python3
"""
Configurable financial templates (FINANCIAL_TEMPLATE) — e2e.

A template AUGMENTS the canonical chart of accounts with sector/segment-specific
extra input lines, derived lines, and ratios (formula-driven). The canonical 15
input / 8 derived lines + standard ratios are always computed and unchanged
(zero regression); a default template matches everything and adds nothing.

Proves: resolution by sector/segment; the default leaves the standard chart
untouched; an SME template adds an extra input line + formula-computed ratios
that flow through the spread; a manufacturing (sector) template resolves; and
the template is governed by maker-checker.

Plus (section 3b, docs/KNOWN-DEFECTS.md D3) the AUTHORED-RATIO undefined-vs-zero story.
StandardRatios.undefinedKeys() gave the standard set a way to tell safeDiv's fallback from a
figure; an authored template ratio had none, so fin-sme's "PROMOTER_NET_WORTH / TOTAL_DEBT"
published the same 0.0 for a borrower with NO DEBT (infinite cover) as for one with no promoter
net worth (no cover) — the same conflation, in the same direction, one layer over. An undefined
authored ratio is now OMITTED rather than published, which lands on the presence test every
consumer already applies. Asserted as a PAIR on the same ratio key: the ~0-denominator deal's
key is absent, the genuine-zero deal's key is present and exactly 0.0 — so the fix cannot pass
by being over-applied to a zero RESULT, and the standard set's own ~0-denominator keys are
asserted still present (its key list is an enforced invariant; an authored set has none).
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


def line(v):
    return {"value": v, "sourceDocument": "ft.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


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


def deal(suffix, segment, sector="MANUFACTURING"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"FinTmpl {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"FT{suffix}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": sector, "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": 200_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 250_000_000, "secured": True}, actor="rm.user")
    return must(st, app, "app")["reference"]


print("== 1. Templates seeded + resolution by sector/segment ==")
st, all_t = call("GET", "/config/api/masters/FINANCIAL_TEMPLATE")
all_t = must(st, all_t, "templates")
keys = sorted(t["recordKey"] for t in all_t if t.get("status") == "ACTIVE")
check("default + SME + manufacturing templates seeded",
      "fin-default" in keys and "fin-sme" in keys and "fin-mfg" in keys, str(keys))

st, r_def = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment=MID_CORPORATE")
check("MID_CORPORATE resolves the default chart",
      st == 200 and r_def["payload"]["templateKey"] == "fin-default", str(r_def.get("payload", {}).get("templateKey")))
st, r_sme = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment=SME")
check("SME segment resolves the SME chart",
      st == 200 and r_sme["payload"]["templateKey"] == "fin-sme", str(r_sme.get("payload", {}).get("templateKey")))
st, r_mfg = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&sector=MANUFACTURING&segment=MID_CORPORATE")
check("MANUFACTURING sector resolves the manufacturing chart (most specific)",
      st == 200 and r_mfg["payload"]["templateKey"] == "fin-mfg", str(r_mfg.get("payload", {}).get("templateKey")))


print("== 2. Default template leaves the standard chart untouched (zero regression) ==")
ref = deal("DEF", "MID_CORPORATE", "SERVICES")
st, a = call("POST", f"/origination/api/applications/{ref}/spread",
             {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": base_lines()}]},
             actor="analyst.user")
a = must(st, a, "default spread")
check("default chart in force", a.get("financialTemplate") == "fin-default", str(a.get("financialTemplate")))
ratios = a["periods"][0]["ratios"]
check("standard ratios present (NET_LEVERAGE, DSCR, CURRENT_RATIO)",
      all(k in ratios for k in ("NET_LEVERAGE", "DSCR", "CURRENT_RATIO")), str(sorted(ratios.keys())))
check("no template-specific ratio leaks into the default chart",
      "ASSET_TURNOVER" not in ratios and "PROMOTER_COVERAGE" not in ratios, str(sorted(ratios.keys())))
# Standard NET_LEVERAGE = (TOTAL_DEBT - CASH)/EBITDA = (1.7 - 0.6)/0.9 = 1.222
check("standard NET_LEVERAGE computed exactly as before",
      abs(ratios.get("NET_LEVERAGE", 0) - 1.222) < 0.01, str(ratios.get("NET_LEVERAGE")))


print("== 3. SME template adds an input line + formula-computed ratios (through the spread) ==")
ref2 = deal("SME", "SME", "SERVICES")
st, a2 = call("POST", f"/origination/api/applications/{ref2}/spread",
              {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                            "lines": base_lines({"PROMOTER_NET_WORTH": 3.0e9})}]}, actor="analyst.user")
a2 = must(st, a2, "sme spread")
check("SME chart in force", a2.get("financialTemplate") == "fin-sme", str(a2.get("financialTemplate")))
r2 = a2["periods"][0]["ratios"]
# ASSET_TURNOVER = REVENUE / TOTAL_ASSETS = 5e9 / 6e9 = 0.833
check("extra ratio ASSET_TURNOVER computed by formula",
      abs(r2.get("ASSET_TURNOVER", 0) - 0.833) < 0.01, str(r2.get("ASSET_TURNOVER")))
# PROMOTER_COVERAGE = PROMOTER_NET_WORTH / TOTAL_DEBT = 3.0e9 / 1.7e9 = 1.765
check("extra ratio PROMOTER_COVERAGE uses the extra input line via formula",
      abs(r2.get("PROMOTER_COVERAGE", 0) - 1.765) < 0.01, str(r2.get("PROMOTER_COVERAGE")))
# Standard ratios still present & unchanged alongside the extras.
check("standard ratios still present alongside the extras",
      all(k in r2 for k in ("NET_LEVERAGE", "DSCR")) and abs(r2.get("NET_LEVERAGE", 0) - 1.222) < 0.01,
      str(sorted(r2.keys())))
# The extra input line shows in the period's line items.
line_keys = [c["taxonomyKey"] for c in a2["periods"][0]["lines"]]
check("extra input line PROMOTER_NET_WORTH appears in the spread grid",
      "PROMOTER_NET_WORTH" in line_keys, str(line_keys))


print("== 3b. An authored ratio whose denominator is ~0 is ABSENT, not a published 0.0 ==")
# THE DEFECT (docs/KNOWN-DEFECTS.md D3). StandardRatios.undefinedKeys() gave the STANDARD set an
# undefined-vs-zero story. An AUTHORED template ratio had none: FormulaEvaluator applies the same
# safeDiv convention INSIDE the formula, so fin-sme's "PROMOTER_NET_WORTH / TOTAL_DEBT" published
# exactly 0.0 both for a borrower with NO DEBT (cover is infinite — the strongest case there is)
# and for one whose promoter net worth is genuinely nil (no cover at all — the weakest). The two
# were indistinguishable, in the same direction that made the standard-set defect consequential.
#
# The pair below is the whole assertion: the SAME ratio key, the SAME published 0.0 before the fix,
# now telling the two cases apart. Both deals are SME so both resolve fin-sme; both are created
# here, which is this suite's own convention (every section books its own deal) and snapshots
# nothing a later section reads.

# (a) UNDEFINED: TOTAL_DEBT = SHORT_TERM_DEBT + LONG_TERM_DEBT = 0, so the denominator is ~0.
ref_u = deal("D3U", "SME", "SERVICES")
st, a_u = call("POST", f"/origination/api/applications/{ref_u}/spread",
               {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                             "lines": base_lines({"PROMOTER_NET_WORTH": 3.0e9,
                                                  "SHORT_TERM_DEBT": 0, "LONG_TERM_DEBT": 0,
                                                  "CURRENT_PORTION_LTD": 0})}]}, actor="analyst.user")
a_u = must(st, a_u, "debt-free SME spread")
check("the debt-free SME deal is on the SME chart (so the authored ratio is in play)",
      a_u.get("financialTemplate") == "fin-sme", str(a_u.get("financialTemplate")))
l_u = {c["taxonomyKey"]: c["value"] for c in a_u["periods"][0]["lines"]}
# Non-vacuity: pin the denominator at exactly 0 so the next check cannot pass for another reason.
check("its derived TOTAL_DEBT really is 0 (the denominator under test)",
      abs(l_u.get("TOTAL_DEBT", -1)) < 1e-6, str(l_u.get("TOTAL_DEBT")))
r_u = a_u["periods"][0]["ratios"]
# THE assertion. Pre-fix this key was present and read 0.0 — a borrower with no debt at all
# reported the same promoter cover as one with none.
check("PROMOTER_COVERAGE is OMITTED rather than published as safeDiv's 0.0",
      "PROMOTER_COVERAGE" not in r_u, f"PROMOTER_COVERAGE={r_u.get('PROMOTER_COVERAGE')}")
# Scoped: only the undefined one drops. ASSET_TURNOVER's denominator (TOTAL_ASSETS) is untouched.
check("the template's OTHER authored ratio is unaffected (ASSET_TURNOVER = 0.833)",
      abs(r_u.get("ASSET_TURNOVER", -1) - 0.833) < 0.01, str(r_u.get("ASSET_TURNOVER")))
# And the STANDARD set still publishes every key even where IT is undefined — the asymmetry is
# deliberate: StandardRatios.KEYS is an enforced invariant, so there the answer had to be a
# separate method (undefinedKeys) rather than an omission. An authored set has no such invariant.
check("the standard set still publishes its own ~0-denominator keys (its key set is an invariant)",
      "CFO_TO_DEBT" in r_u and "FCF_TO_DEBT" in r_u, str(sorted(r_u.keys())))

# (b) GENUINE ZERO: the denominator is real, the numerator is nil. This must still PUBLISH 0.0 —
# it is a figure, and the worst one. If the fix were over-applied (e.g. suppressing on a zero
# RESULT rather than a zero denominator) this check fails instead of (a).
ref_z = deal("D3Z", "SME", "SERVICES")
st, a_z = call("POST", f"/origination/api/applications/{ref_z}/spread",
               {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                             "lines": base_lines({"PROMOTER_NET_WORTH": 0})}]}, actor="analyst.user")
a_z = must(st, a_z, "no-promoter-worth SME spread")
r_z = a_z["periods"][0]["ratios"]
check("a GENUINE zero authored ratio is still PUBLISHED, as the figure it is",
      "PROMOTER_COVERAGE" in r_z and abs(r_z["PROMOTER_COVERAGE"]) < 1e-9,
      f"PROMOTER_COVERAGE={r_z.get('PROMOTER_COVERAGE')} keys={sorted(r_z.keys())}")
check("so the two cases that both read 0.0 before are now DISTINGUISHABLE (absent != zero)",
      ("PROMOTER_COVERAGE" in r_z) and ("PROMOTER_COVERAGE" not in r_u),
      f"undefined-deal={r_u.get('PROMOTER_COVERAGE')} zero-deal={r_z.get('PROMOTER_COVERAGE')}")


print("== 4. Manufacturing template: extra input + derived line via formula ==")
# Resolve the mfg template directly (sector isn't passed through origination today) and
# verify its derived-line formula is well-formed by checking the definition payload.
mfg = r_mfg["payload"]
derived_keys = [d["key"] for d in mfg.get("extraDerivedLines", [])]
check("manufacturing template declares an INVENTORY_DAYS derived line",
      "INVENTORY_DAYS" in derived_keys, str(derived_keys))
inv = next((d for d in mfg["extraDerivedLines"] if d["key"] == "INVENTORY_DAYS"), {})
check("its formula references INVENTORY and COGS",
      "INVENTORY" in inv.get("formula", "") and "COGS" in inv.get("formula", ""), str(inv.get("formula")))


print("== 4b. MANUFACTURING borrower auto-resolves fin-mfg THROUGH origination (sector wired) ==")
ref3 = deal("MFG", "MID_CORPORATE", "MANUFACTURING")
st, a3 = call("POST", f"/origination/api/applications/{ref3}/spread",
              {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                            "lines": base_lines({"INVENTORY": 0.8e9, "CAPACITY_UTIL_PCT": 82})}]}, actor="analyst.user")
a3 = must(st, a3, "mfg spread")
check("manufacturing borrower's spread auto-uses fin-mfg (sector from counterparty)",
      a3.get("financialTemplate") == "fin-mfg", str(a3.get("financialTemplate")))
r3 = a3["periods"][0]["ratios"]
check("manufacturing extra ratio ASSET_TURNOVER present", "ASSET_TURNOVER" in r3, str(sorted(r3.keys())))
l3 = {c["taxonomyKey"]: c["value"] for c in a3["periods"][0]["lines"]}
# INVENTORY_DAYS = INVENTORY / COGS * 365 = 0.8e9 / 3.2e9 * 365 = 91.25
check("INVENTORY_DAYS derived line computed by formula (0.8/3.2*365 = 91.25)",
      "INVENTORY_DAYS" in l3 and abs(l3["INVENTORY_DAYS"] - 91.25) < 0.5, str(l3.get("INVENTORY_DAYS")))


print("== 5. FINANCIAL_TEMPLATE is governed (maker-checker / SoD) ==")
new_t = {"templateKey": "fin-e2e", "displayName": "E2E template", "selector": {"segment": "TRADE_FINANCE"},
         "extraInputLines": [], "extraDerivedLines": [],
         "extraRatios": [{"key": "DEBT_TO_REVENUE", "label": "Debt / revenue", "formula": "TOTAL_DEBT / REVENUE"}]}
st, sub = call("POST", "/config/api/masters/FINANCIAL_TEMPLATE",
               {"recordKey": "fin-e2e", "payload": new_t}, actor="master.maker")
sub = must(st, sub, "submit template")
check("new template submitted PENDING_APPROVAL", sub["status"] == "PENDING_APPROVAL", str(sub.get("status")))
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.maker")
check("self-approval blocked (SoD) -> 403", st == 403, f"{st}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
check("different checker approves -> ACTIVE", st == 200 and ap["status"] == "ACTIVE", f"{st}")
st, r_tf = call("GET", "/config/api/financial-templates/resolve?jurisdiction=IN-RBI&segment=TRADE_FINANCE")
check("newly-approved template resolves for its segment",
      st == 200 and r_tf["payload"]["templateKey"] == "fin-e2e", f"{st}")


print(f"\n== financial templates e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
