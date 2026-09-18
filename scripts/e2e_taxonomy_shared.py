#!/usr/bin/env python3
"""
Shared canonical chart of accounts — e2e (R9-C).

The canonical chart (15 INPUT lines + 8 DERIVED lines) and the 9-ratio standard set used to be
defined TWICE: authoritatively in origination-service (CanonicalTaxonomy / Ratios, which spread a
period and compute the figures) and as a VERBATIM COPY in config-service's TemplateFormulaValidator,
which needs the same key lists as the legal identifier namespace for an analyst-authored
FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE formula. config-service sits UPSTREAM of every consumer, so
it could not import the downstream module — hence the copy, and hence a documented drift hazard:

  * a key ADDED to the chart but not to the copy  -> a legitimate formula is REJECTED (loud);
  * a key REMOVED from the chart but left in the copy -> a DEAD reference is ACCEPTED, the
    evaluator resolves it to 0, and a silently wrong DETERMINISTIC figure feeds rating and pricing.

Both definitions have now been promoted to helix-common (com.helix.common.taxonomy.CanonicalChart /
StandardRatios), which every service already depends on; origination-service's CanonicalTaxonomy /
Ratios are thin delegates and config-service's local copies are gone. There is exactly one chart.

This suite asserts the properties that make the duplication genuinely gone, from outside the JVM:

  1. The authoring gate's namespace matches the chart EXACTLY — every one of the 23 canonical keys
     is a legal identifier (superset direction), every one of the 23 is recognised as a canonical
     chart line by the collision check (membership direction), and a battery of plausible-but-
     nonexistent keys is rejected by name (no-padding direction: nothing beyond the chart is legal).
  2. The standard ratio set is EXACTLY thirteen keys (the original nine plus the four cash-flow
     coverage ratios added with the indirect-method cash-flow statement) — each collides and is
     named, a plausible non-standard key does not.
  3. NO COMPUTED FIGURE MOVED. Every canonical derived line and all thirteen standard ratios are
     asserted to their documented values on the default chart, and the seeded templates still
     produce the figures the other suites document (fin-mfg INVENTORY_DAYS = 91.25, standard
     NET_LEVERAGE = 1.222, fin-sme PROMOTER_COVERAGE = 1.765).
  4. The coverage()/safeDiv() ASYMMETRY is preserved verbatim (a ~0 denominator yields 99.0 for
     coverage but the 0 fallback for safeDiv). That inconsistency predates the promotion and was
     deliberately NOT changed here — changing it would move real figures. This assertion pins it so
     any future correction has to be a deliberate, visible decision.
  5. The whole thing is a read-only refactor: repeating the analysis read returns byte-identical
     figures, and the rating/pricing feed (/credit-inputs) carries the same numbers as the grid.
"""
import json
import re
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# A segment used by NOTHING else in the platform. Every template this suite submits is either
# rejected outright or withdrawn, so none of them can ever resolve for a real deal.
NEVER = "TAXONOMY_NEVER"

# The canonical chart, in chart order — the contract this suite polices. Kept as literals on
# purpose: a Python restatement of the Java constant is exactly what an end-to-end assertion
# needs (if the shared definition ever changes, this suite is the thing that says so).
CANONICAL_INPUTS = ["REVENUE", "COGS", "OPERATING_EXPENSES", "DEPRECIATION", "INTEREST_EXPENSE",
                    "TAX", "TOTAL_ASSETS", "CURRENT_ASSETS", "CASH", "CURRENT_LIABILITIES",
                    "SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD", "NET_WORTH", "CFO"]
CANONICAL_DERIVED = ["GROSS_PROFIT", "EBITDA", "EBIT", "PBT", "PAT", "TOTAL_DEBT",
                     "WORKING_CAPITAL", "DEBT_SERVICE"]
CANONICAL = CANONICAL_INPUTS + CANONICAL_DERIVED
STANDARD_RATIOS = ["EBITDA_MARGIN", "NET_MARGIN", "GROSS_LEVERAGE", "NET_LEVERAGE",
                   "INTEREST_COVERAGE", "DSCR", "CURRENT_RATIO", "GEARING", "RETURN_ON_EQUITY"]
# The four CASH-FLOW coverage ratios added with the indirect-method cash-flow statement (R10-C).
# They are ADDITIVE: the nine above keep their arithmetic verbatim (DSCR still uses reported CFO
# when positive, else EBITDA), which is why section 3's documented figures below are unmoved. They
# are part of the same non-overridable standard set, so the gate must name them too.
CASHFLOW_RATIOS = ["CFO_DSCR", "CFO_TO_DEBT", "CASH_CONVERSION", "FCF_TO_DEBT"]
ALL_STANDARD_RATIOS = STANDARD_RATIOS + CASHFLOW_RATIOS

# Plausible-but-nonexistent keys. Each is the kind of thing an analyst (or a stale copy of the
# chart) would plausibly believe is canonical: a typo, a synonym, a line the chart does not carry,
# and a standard RATIO key (ratios are not in the values map, so they are not legal identifiers).
# CAPEX earns a note: since R10-C the chart DOES compute a CAPEX line, as part of the
# indirect-method cash-flow statement. It is deliberately NOT in the authorable namespace, because
# a cash-flow line exists only on a period that HAS a prior period to difference against — and the
# evaluator resolves an absent reference to 0, so admitting a CONDITIONALLY PRESENT line would let
# a valid-looking formula silently evaluate against 0 on the oldest period of every spread. So it
# stays rejected here, and this entry is what pins that decision.
NOT_IN_CHART = ["REVENEU", "NET_DEBT", "TOTAL_LIABILITIES", "CAPEX", "GROSS_MARGIN",
                "EBITDA_MARGIN", "INVENTORY"]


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


def problems(m):
    """
    The EXACT number of problems the validator reported. This is the load-bearing assertion of
    sections 1 and 2: a key the gate fails to recognise as canonical (or as a standard ratio) is
    silently ACCEPTED rather than reported, so the rejection simply carries one problem fewer.
    """
    hit = re.search(r"(\d+) formula problem\(s\)", m)
    return int(hit.group(1)) if hit else -1


def names(m, keys):
    """
    The subset of `keys` the validator NAMED in its message. Matching is on the QUOTED key the
    validator emits ("...the canonical chart line 'EBIT'"), never on a bare substring: a bare
    "EBIT" would be satisfied by an "EBITDA" occurrence, so an unrecognised EBIT would look named.
    """
    return {k for k in keys if f"'{k}'" in m}


def submit(mtype, key, payload, actor="master.maker"):
    return call("POST", f"/config/api/masters/{mtype}",
                {"recordKey": key, "payload": payload}, actor=actor)


def withdraw(rec, label):
    """A probe submitted only to prove the validator ACCEPTS it must not linger in the queue."""
    if isinstance(rec, dict) and rec.get("id"):
        st, _ = call("POST", f"/config/api/masters/records/{rec['id']}/reject?comment=taxonomy+probe",
                     actor="master.checker")
        check(f"{label} probe withdrawn (maker-checker queue left as found)", st == 200, f"HTTP {st}")


def ff(key, formula, label=None):
    return {"key": key, "label": label or key, "formula": formula}


def template(key, inputs=(), derived=(), ratios=()):
    return {"templateKey": key, "displayName": f"Shared-taxonomy probe — {key}",
            "selector": {"segment": NEVER}, "extraInputLines": list(inputs),
            "extraDerivedLines": list(derived), "extraRatios": list(ratios)}


def line(v):
    return {"value": v, "sourceDocument": "tx.pdf", "sourcePage": "P1", "coordinates": "x",
            "confidence": 0.95}


def base_lines(extra=None, override=None):
    """The base spread every financial-template suite documents its figures against."""
    d = {"REVENUE": 5e9, "COGS": 3.2e9, "OPERATING_EXPENSES": 0.9e9, "DEPRECIATION": 0.2e9,
         "INTEREST_EXPENSE": 0.15e9, "TAX": 0.12e9, "TOTAL_ASSETS": 6e9, "CURRENT_ASSETS": 2.5e9,
         "CASH": 0.6e9, "CURRENT_LIABILITIES": 1.5e9, "SHORT_TERM_DEBT": 0.5e9,
         "LONG_TERM_DEBT": 1.2e9, "CURRENT_PORTION_LTD": 0.2e9, "NET_WORTH": 2.8e9, "CFO": 0.7e9}
    if override:
        d.update(override)
    if extra:
        d.update(extra)
    return {k: line(v) for k, v in d.items()}


def deal(suffix, segment, sector):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Taxonomy {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"TXS{suffix}", "jurisdiction": "IN-RBI", "segment": segment,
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


def spread(ref, extra=None, override=None):
    st, a = call("POST", f"/origination/api/applications/{ref}/spread",
                 {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR",
                               "lines": base_lines(extra, override)}]}, actor="analyst.user")
    return must(st, a, "spread")


def grid(analysis):
    return {c["taxonomyKey"]: c["value"] for c in analysis["periods"][0]["lines"]}


# ============================================================ 1. one chart, one namespace
print("== 1. The authoring gate's namespace matches the canonical chart EXACTLY ==")

# (a) Superset direction — every canonical key is a legal identifier. With the chart duplicated,
#     this is the assertion that caught an ADDED key; with one shared definition it can no longer
#     fail for a drift reason, which is precisely the point being proved.
st, allkeys = submit("FINANCIAL_TEMPLATE", "tx-all-canonical", template(
    "tx-all-canonical", derived=[ff("CANONICAL_SUM", " + ".join(CANONICAL))]))
check("a formula referencing ALL 23 canonical keys is ACCEPTED",
      st == 200, f"HTTP {st} {msg(allkeys)}")
check("...and lands PENDING_APPROVAL (governed, inert until approved)",
      st == 200 and isinstance(allkeys, dict) and allkeys.get("status") == "PENDING_APPROVAL",
      str(allkeys if st != 200 else allkeys.get("status")))
check("the shared chart is exactly 15 input + 8 derived = 23 keys",
      len(CANONICAL_INPUTS) == 15 and len(CANONICAL_DERIVED) == 8 and len(set(CANONICAL)) == 23,
      f"{len(CANONICAL_INPUTS)}/{len(CANONICAL_DERIVED)}")
withdraw(allkeys, "tx-all-canonical")

# (b) Membership direction — the collision check must recognise every one of the 23 as a canonical
#     chart line (a derived key equal to a canonical key would create a DUPLICATE spread cell).
#     Batched in 8s because only the first 8 problems are reported per rejection.
batches = [CANONICAL[0:8], CANONICAL[8:16], CANONICAL[16:23]]
seen = set()
for i, batch in enumerate(batches, start=1):
    st, b = submit("FINANCIAL_TEMPLATE", f"tx-collide-{i}", template(
        f"tx-collide-{i}", derived=[ff(k, "REVENUE * 0") for k in batch]))
    m = msg(b)
    check(f"batch {i}: {len(batch)} canonical keys re-declared as derived lines -> 400",
          st == 400, f"HTTP {st} {m}")
    check(f"batch {i}: exactly {len(batch)} problem(s) reported (one per canonical key)",
          problems(m) == len(batch), f"{problems(m)} :: {m}")
    named = names(m, batch)
    check(f"batch {i}: every key is NAMED as colliding with the canonical chart",
          named == set(batch) and "canonical chart line" in m,
          f"unnamed {sorted(set(batch) - named)} :: {m}")
    seen.update(named)
check("all 23 canonical keys are recognised as canonical chart lines by the gate",
      seen == set(CANONICAL), str(sorted(set(CANONICAL) - seen)))

# (c) No-padding direction — nothing BEYOND the chart is legal. This is the direction the verbatim
#     copy could never police: a key deleted from the chart but left in the copy stayed authorable
#     and evaluated to 0 forever. One legal key is mixed in to prove the mixture is handled.
st, b = submit("FINANCIAL_TEMPLATE", "tx-not-in-chart", template(
    "tx-not-in-chart", derived=[ff("BOGUS_SUM", " + ".join(NOT_IN_CHART + ["REVENUE"]))]))
m = msg(b)
check("a formula referencing plausible-but-nonexistent keys is REJECTED (400)", st == 400,
      f"HTTP {st} {m}")
check(f"exactly {len(NOT_IN_CHART)} problem(s) — the one legal key is not one of them",
      problems(m) == len(NOT_IN_CHART), f"{problems(m)} :: {m}")
check("...and each bad key is NAMED as an unknown identifier",
      names(m, NOT_IN_CHART) == set(NOT_IN_CHART) and "unknown identifier" in m,
      f"unnamed {sorted(set(NOT_IN_CHART) - names(m, NOT_IN_CHART))} :: {m}")
check("REVENEU (the documented typo) is named and the offending line key with it",
      names(m, ["REVENEU", "BOGUS_SUM"]) == {"REVENEU", "BOGUS_SUM"}, m)
check("a standard RATIO key is not a legal line identifier either (ratios are not spread cells)",
      names(m, ["EBITDA_MARGIN"]) == {"EBITDA_MARGIN"}, m)

st, pending = call("GET", "/config/api/masters/queue/pending")
pending = must(st, pending, "pending queue")
queued = {r["recordKey"] for r in pending} & {
    "tx-collide-1", "tx-collide-2", "tx-collide-3", "tx-not-in-chart", "tx-all-canonical"}
check("no rejected or withdrawn probe sits in the maker-checker queue", not queued,
      str(sorted(queued)))


# ============================================================ 2. one standard ratio set
print("== 2. The standard ratio set is EXACTLY thirteen keys (one shared definition) ==")
check("nine original + four cash-flow standard ratio keys, none duplicated",
      len(STANDARD_RATIOS) == 9 and len(CASHFLOW_RATIOS) == 4
      and len(set(ALL_STANDARD_RATIOS)) == 13, str(ALL_STANDARD_RATIOS))
named_ratios = set()
for i, batch in enumerate((ALL_STANDARD_RATIOS[0:5], ALL_STANDARD_RATIOS[5:9],
                           ALL_STANDARD_RATIOS[9:13]), start=1):
    st, b = submit("FINANCIAL_TEMPLATE", f"tx-ratio-{i}", template(
        f"tx-ratio-{i}", ratios=[ff(k, "REVENUE / TOTAL_ASSETS") for k in batch]))
    m = msg(b)
    check(f"ratio batch {i}: re-declaring {len(batch)} standard ratio(s) -> 400", st == 400,
          f"HTTP {st} {m}")
    check(f"ratio batch {i}: exactly {len(batch)} problem(s), each naming the standard ratio",
          problems(m) == len(batch) and "standard ratio" in m
          and names(m, batch) == set(batch), f"{problems(m)} :: {m}")
    named_ratios.update(names(m, batch))
check("all thirteen standard ratios are recognised as non-overridable by the gate",
      named_ratios == set(ALL_STANDARD_RATIOS),
      str(sorted(set(ALL_STANDARD_RATIOS) - named_ratios)))

# The standard set is not PADDED either: a plausible ratio key that is not one of the nine is
# accepted (the seeded fin-sme / fin-mfg charts rely on exactly this).
st, ok_ratios = submit("FINANCIAL_TEMPLATE", "tx-ratio-ok", template(
    "tx-ratio-ok", ratios=[ff("ASSET_TURNOVER", "REVENUE / TOTAL_ASSETS"),
                           ff("DEBT_TO_REVENUE", "TOTAL_DEBT / REVENUE"),
                           ff("NET_LEVERAGE_ADJ", "(TOTAL_DEBT - CASH) / EBITDA")]))
check("a non-standard ratio key (incl. the suggested '<STANDARD>_ADJ' form) is ACCEPTED",
      st == 200, f"HTTP {st} {msg(ok_ratios)}")
withdraw(ok_ratios, "tx-ratio-ok")


# ============================================================ 3. no computed figure moved
print("== 3. Promoting the chart moved NO computed figure (default chart, every line + ratio) ==")
ref_def = deal("DEF", "MID_CORPORATE", "SERVICES")
a = spread(ref_def)
check("the default chart is in force (fin-default adds nothing)",
      a.get("financialTemplate") == "fin-default", str(a.get("financialTemplate")))
g = grid(a)
check("every one of the 23 canonical keys is a spread cell",
      all(k in g for k in CANONICAL), str([k for k in CANONICAL if k not in g]))

# CanonicalChart.deriveAll over the base spread — the deterministic arithmetic that was promoted.
expected_derived = {"GROSS_PROFIT": 1.8e9,       # REVENUE - COGS
                    "EBITDA": 0.9e9,             # GROSS_PROFIT - OPERATING_EXPENSES
                    "EBIT": 0.7e9,               # EBITDA - DEPRECIATION
                    "PBT": 0.55e9,               # EBIT - INTEREST_EXPENSE
                    "PAT": 0.43e9,               # PBT - TAX
                    "TOTAL_DEBT": 1.7e9,         # SHORT_TERM_DEBT + LONG_TERM_DEBT
                    "WORKING_CAPITAL": 1.0e9,    # CURRENT_ASSETS - CURRENT_LIABILITIES
                    "DEBT_SERVICE": 0.35e9}      # INTEREST_EXPENSE + CURRENT_PORTION_LTD
for k, want in expected_derived.items():
    check(f"derived line {k} = {want:.4g} (unchanged)", abs(g.get(k, -1) - want) < 1.0,
          str(g.get(k)))

r = a["periods"][0]["ratios"]
check("the ratio map on the default chart is EXACTLY the thirteen standard ratios",
      set(r.keys()) == set(ALL_STANDARD_RATIOS), str(sorted(r.keys())))
# StandardRatios.compute over the same spread, at the platform's 3-dp convention.
expected_ratios = {"EBITDA_MARGIN": 0.18,        # 0.9 / 5
                   "NET_MARGIN": 0.086,          # 0.43 / 5
                   "GROSS_LEVERAGE": 1.889,      # 1.7 / 0.9
                   "NET_LEVERAGE": 1.222,        # (1.7 - 0.6) / 0.9
                   "INTEREST_COVERAGE": 4.667,   # 0.7 / 0.15
                   "DSCR": 2.0,                  # CFO 0.7 / DEBT_SERVICE 0.35
                   "CURRENT_RATIO": 1.667,       # 2.5 / 1.5
                   "GEARING": 0.607,             # 1.7 / 2.8
                   "RETURN_ON_EQUITY": 0.154,    # 0.43 / 2.8
                   # The four cash-flow coverage ratios. This is a SINGLE-period spread, so there
                   # is no prior balance sheet and hence no indirect-method cash-flow statement —
                   # the three that read the REPORTED CFO line still compute, and FCF_TO_DEBT is 0
                   # by the platform's safeDiv convention rather than a fabricated figure.
                   "CFO_DSCR": 2.0,              # reported CFO 0.7 / DEBT_SERVICE 0.35
                   "CFO_TO_DEBT": 0.412,         # 0.7 / 1.7
                   "CASH_CONVERSION": 0.778,     # 0.7 / EBITDA 0.9
                   "FCF_TO_DEBT": 0.0}           # no cash-flow statement on one period
for k, want in expected_ratios.items():
    check(f"standard ratio {k} = {want} (unchanged)", abs(r.get(k, -99) - want) < 1e-9, str(r.get(k)))

# The figures the rating/pricing path actually reads must be the same numbers.
st, ci = call("GET", f"/origination/api/applications/{ref_def}/credit-inputs")
ci = must(st, ci, "credit-inputs")
fin = ci.get("latestFinancials", {})
check("the rating/pricing feed carries the same canonical EBITDA (0.9e9)",
      abs(fin.get("EBITDA", -1) - 0.9e9) < 1.0, str(fin.get("EBITDA")))
check("the rating/pricing feed carries the same DEBT_SERVICE (0.35e9)",
      abs(fin.get("DEBT_SERVICE", -1) - 0.35e9) < 1.0, str(fin.get("DEBT_SERVICE")))
check("the rating/pricing feed carries the same NET_LEVERAGE (1.222)",
      abs(ci.get("ratios", {}).get("NET_LEVERAGE", -99) - 1.222) < 1e-9,
      str(ci.get("ratios", {}).get("NET_LEVERAGE")))

# A pure refactor is a read-only one: the same read twice yields byte-identical figures.
st, a_again = call("GET", f"/origination/api/applications/{ref_def}/analysis")
a_again = must(st, a_again, "analysis re-read")
check("re-reading the analysis returns byte-identical derived lines",
      grid(a_again) == g, "")
check("re-reading the analysis returns byte-identical ratios",
      a_again["periods"][0]["ratios"] == r, "")


# ============================================================ 4. seeded templates unchanged
print("== 4. The seeded charts still produce their documented figures ==")
ref_mfg = deal("MFG", "MID_CORPORATE", "MANUFACTURING")
am = spread(ref_mfg, extra={"INVENTORY": 0.8e9, "CAPACITY_UTIL_PCT": 82})
check("a MANUFACTURING borrower still resolves fin-mfg",
      am.get("financialTemplate") == "fin-mfg", str(am.get("financialTemplate")))
gm = grid(am)
# The figure e2e_fintemplate / e2e_formula_authoring both document: 0.8/3.2*365 = 91.25.
check("fin-mfg INVENTORY_DAYS still = 91.25 (template formula over canonical COGS)",
      abs(gm.get("INVENTORY_DAYS", -1) - 91.25) < 0.5, str(gm.get("INVENTORY_DAYS")))
rm_ = am["periods"][0]["ratios"]
check("fin-mfg ASSET_TURNOVER still = 0.833", abs(rm_.get("ASSET_TURNOVER", -1) - 0.833) < 0.01,
      str(rm_.get("ASSET_TURNOVER")))
check("the thirteen standard ratios sit unchanged alongside the template extras",
      all(abs(rm_.get(k, -99) - v) < 1e-9 for k, v in expected_ratios.items()),
      str({k: rm_.get(k) for k in STANDARD_RATIOS}))
check("...and the canonical derived lines are unchanged on the templated chart too",
      all(abs(gm.get(k, -1) - v) < 1.0 for k, v in expected_derived.items()),
      str({k: gm.get(k) for k in CANONICAL_DERIVED}))

ref_sme = deal("SME", "SME", "SERVICES")
asme = spread(ref_sme, extra={"PROMOTER_NET_WORTH": 3.0e9})
check("an SME borrower still resolves fin-sme", asme.get("financialTemplate") == "fin-sme",
      str(asme.get("financialTemplate")))
rs = asme["periods"][0]["ratios"]
# PROMOTER_NET_WORTH / TOTAL_DEBT = 3.0 / 1.7 = 1.765 — a template ratio over a CANONICAL derived
# line, i.e. the shared chart feeding a configured formula.
check("fin-sme PROMOTER_COVERAGE still = 1.765 (template ratio over canonical TOTAL_DEBT)",
      abs(rs.get("PROMOTER_COVERAGE", -1) - 1.765) < 0.01, str(rs.get("PROMOTER_COVERAGE")))
check("fin-sme standard NET_LEVERAGE still = 1.222",
      abs(rs.get("NET_LEVERAGE", -99) - 1.222) < 1e-9, str(rs.get("NET_LEVERAGE")))


# ============================================================ 5. the preserved asymmetry
print("== 5. The coverage()/safeDiv() asymmetry is PRESERVED, not quietly fixed ==")
# coverage() returns 99.0 for a ~0 denominator with a positive numerator ("no interest / no debt
# service => effectively uncapped"); safeDiv() returns its 0 fallback for the same shape. The two
# conventions disagree. That predates the promotion to helix-common and was deliberately left
# alone — INTEREST_COVERAGE and DSCR feed rating and pricing, so "fixing" it would MOVE real
# deterministic figures. This section is the tripwire that makes any future change deliberate.
ref_zero = deal("ZERO", "MID_CORPORATE", "SERVICES")
az = spread(ref_zero, override={"INTEREST_EXPENSE": 0.0, "CURRENT_PORTION_LTD": 0.0,
                                "NET_WORTH": 0.0})
check("the zero-denominator deal uses the default chart",
      az.get("financialTemplate") == "fin-default", str(az.get("financialTemplate")))
gz = grid(az)
check("DEBT_SERVICE derives to exactly 0 (0 interest + 0 current portion)",
      abs(gz.get("DEBT_SERVICE", -1)) < 1.0, str(gz.get("DEBT_SERVICE")))
check("EBIT is still positive (0.7e9), so the numerator side of coverage() is exercised",
      abs(gz.get("EBIT", -1) - 0.7e9) < 1.0, str(gz.get("EBIT")))
rz = az["periods"][0]["ratios"]
check("coverage(): INTEREST_COVERAGE = 99.0 on zero interest (uncapped convention preserved)",
      abs(rz.get("INTEREST_COVERAGE", -99) - 99.0) < 1e-9, str(rz.get("INTEREST_COVERAGE")))
check("coverage(): DSCR = 99.0 on zero debt service (same convention)",
      abs(rz.get("DSCR", -99) - 99.0) < 1e-9, str(rz.get("DSCR")))
check("safeDiv(): GEARING = 0.0 on zero net worth (the DIFFERENT convention, preserved)",
      abs(rz.get("GEARING", -99)) < 1e-9, str(rz.get("GEARING")))
check("safeDiv(): RETURN_ON_EQUITY = 0.0 on zero net worth (preserved)",
      abs(rz.get("RETURN_ON_EQUITY", -99)) < 1e-9, str(rz.get("RETURN_ON_EQUITY")))
check("the unaffected ratios are untouched by the zero denominators (EBITDA_MARGIN = 0.18)",
      abs(rz.get("EBITDA_MARGIN", -99) - 0.18) < 1e-9, str(rz.get("EBITDA_MARGIN")))


print(f"\n== shared canonical taxonomy e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
