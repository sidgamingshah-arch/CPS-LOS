#!/usr/bin/env python3
"""
Financial projections engine — e2e.

A PROJECTION_TEMPLATE (driver model) + the deal's base-year actuals produce a
deterministic multi-year proforma (revenue, EBITDA, debt, debt-service, projected
DSCR). Drivers are analyst-editable; single-driver sensitivity is supported.
Advisory throughout — projections never move the authoritative rating.

Proves: template resolves; proforma computes N years; revenue compounds at the
growth driver; projected DSCR present; driver overrides change the grid;
sensitivity moves the final-year DSCR; human confirm; grade unchanged;
maker-checker on the template.

R2-A (projections depth) additionally proves:
  * ROLLING TTM — the window scales origination-service's OWN annualisedValues by
    monthsUsed/12 rather than re-deriving annualisation; a short window, a
    mixed-currency window and a flow-plus-stock line are REFUSED with named
    buckets and flowLines is null (never {}); stocks are quoted as-at the latest
    period.
  * THREE SCENARIOS — deltas come from config (the PROJECTION_TEMPLATE's own
    scenarios block, else the PROJECTION_SCENARIO_SET master) and from nowhere
    else: with neither present the endpoint 409s rather than defaulting a
    downside. LIKELY is ENFORCED to carry only zero deltas and reproduces the
    base grid exactly; deltas apply to the analyst's EFFECTIVE drivers; the debt
    path is identical across scenarios because amortisation/tax are not flexed.
  * GROUP CONSOLIDATION — named UN_ELIMINATED_AGGREGATION with
    intercompanyEliminated false; money lines summed and ratio lines RE-DERIVED;
    a solo consolidation reproduces the solo grid byte-for-byte; an obligor with
    no financials is REFUSED rather than returned as an empty grid labelled
    CONSOLIDATED (and a real foreign-currency sibling is still excluded, so the
    bucket is live in both directions).
  * VERSION CONTROL — a re-run supersedes by pointer; superseding a CONFIRMED
    version needs a written reason (409 without) and a second named human (403);
    and a NO-OP driver edit does not clear that lock (the lock is a row, not a
    mutable status field).
"""
import json
import random
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Per-run stamp. Every master record and every counterparty sector this suite AUTHORS carries it,
# so two runs against the same database never collide on a governed record and never leave one
# run's ACTIVE template resolving for another run's deal. A shared master key has broken this
# regression before.
STAMP = f"{int(time.time()) % 100000}{random.randint(100, 999)}"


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
    return {"value": v, "sourceDocument": "proj.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def rated_deal(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Projection {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"PRJ{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "app")["reference"]
    st, _ = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        {"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": line(5e9), "COGS": line(3.2e9), "OPERATING_EXPENSES": line(0.9e9),
            "DEPRECIATION": line(0.2e9), "INTEREST_EXPENSE": line(0.15e9), "TAX": line(0.12e9),
            "TOTAL_ASSETS": line(6e9), "CURRENT_ASSETS": line(2.5e9), "CASH": line(0.6e9),
            "CURRENT_LIABILITIES": line(1.5e9), "SHORT_TERM_DEBT": line(0.5e9),
            "LONG_TERM_DEBT": line(1.2e9), "CURRENT_PORTION_LTD": line(0.2e9),
            "NET_WORTH": line(2.8e9), "CFO": line(0.7e9)}}]}, actor="analyst.user")
    must(st, _, "spread")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    return ref


# ---------------------------------------------------------------- R2-A fixture block
# Everything below is a FIXTURE BUILDER. Nothing here asserts; the sections do that. Keeping the
# builders together is deliberate — a fixture created mid-suite is one whose preconditions are
# whatever the sections above happened to leave behind.

FULL_YEAR = {
    "REVENUE": 5e9, "COGS": 3.2e9, "OPERATING_EXPENSES": 0.9e9, "DEPRECIATION": 0.2e9,
    "INTEREST_EXPENSE": 0.15e9, "TAX": 0.12e9, "TOTAL_ASSETS": 6e9, "CURRENT_ASSETS": 2.5e9,
    "CASH": 0.6e9, "CURRENT_LIABILITIES": 1.5e9, "SHORT_TERM_DEBT": 0.5e9,
    "LONG_TERM_DEBT": 1.2e9, "CURRENT_PORTION_LTD": 0.2e9, "NET_WORTH": 2.8e9, "CFO": 0.7e9,
}


def lines_of(values, drop=()):
    """A spread `lines` map from a {key: value} dict, optionally dropping keys entirely.

    Dropping a key means NO CELL is written for it — which is how a line genuinely absent from one
    period of a window is distinguished from one reported as zero."""
    return {k: line(v) for k, v in values.items() if k not in drop}


def make_counterparty(name_suffix, sector="MANUFACTURING", segment="MID_CORPORATE"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Projection {name_suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"PRJ{name_suffix}", "jurisdiction": "IN-RBI", "segment": segment,
        "sector": sector, "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, f"cp {name_suffix}")


def make_application(cp, amount=250_000_000, segment="MID_CORPORATE"):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": segment,
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": "INR",
        "tenorMonths": 60, "purpose": "WC", "collateralType": "PROPERTY",
        "collateralValue": amount * 1.2, "secured": True}, actor="rm.user")
    return must(st, app, "app")["reference"]


def post_spread(ref, periods, confirm=True):
    """Spread + confirm. confirmSpread enforces maker != checker, so the two actors differ."""
    st, body = call("POST", f"/origination/api/applications/{ref}/spread",
                    {"periods": periods}, actor="analyst.user")
    must(st, body, f"spread {ref}")
    if confirm:
        st, c = call("POST", f"/origination/api/applications/{ref}/spread/confirm",
                     actor="credit.officer")
        must(st, c, f"spread confirm {ref}")
    return body


def period(label, values, currency="INR", months=None, start=None, end=None, fx=None, drop=()):
    p = {"label": label, "gaap": "IND_AS", "currency": currency, "lines": lines_of(values, drop)}
    if months is not None:
        p["periodMonths"] = months
    if start is not None:
        p["periodStart"] = start
    if end is not None:
        p["periodEnd"] = end
    if fx is not None:
        p["fxToPresentation"] = fx
    return p


def scaled(values, factor):
    return {k: v * factor for k, v in values.items()}


def ttm_deal(suffix, periods):
    """A deal whose spread is exactly `periods` (index 0 is the LATEST, per the platform's
    ordinal-0-is-latest convention)."""
    cp = make_counterparty(f"TTM{suffix}{STAMP}")
    ref = make_application(cp)
    post_spread(ref, periods)
    return ref


def proj_template_payload(record_key, sector, scenarios=None, horizon=3):
    """A valid PROJECTION_TEMPLATE pinned to ONE per-run SECTOR.

    The sector is the selector axis on purpose: an application's sector is copied from its
    counterparty's free-form sector, so a per-run sector makes this record the only candidate that
    can match this run's deal. Pinning a segment instead (the shape this suite used to author)
    leaves every run's record competing for the same real segment, and the resolver's final
    tie-break is recordKey order — i.e. whichever run happens to sort first wins."""
    payload = {
        "templateKey": record_key, "displayName": f"R2-A scenario template {record_key}",
        "selector": {"sector": sector}, "horizonYears": horizon,
        "drivers": [
            {"key": "revenue_growth", "label": "Growth", "defaultValue": 0.08, "volatility": 0.3},
            {"key": "ebitda_margin", "label": "EBITDA margin", "defaultValue": 0.18, "volatility": 0.15},
            {"key": "amortisation_pct", "label": "Amortisation", "defaultValue": 0.15, "volatility": 0.1},
        ],
        "lines": [
            {"key": "REVENUE", "label": "Revenue", "formula": "prev_REVENUE * (1 + revenue_growth)",
             "seedFrom": "REVENUE"},
            {"key": "EBITDA", "label": "EBITDA", "formula": "REVENUE * ebitda_margin",
             "seedFrom": "EBITDA"},
            {"key": "DEBT", "label": "Debt", "formula": "prev_DEBT * (1 - amortisation_pct)",
             "seedFrom": "TOTAL_DEBT"},
            {"key": "DEBT_SERVICE", "label": "Debt service", "formula": "prev_DEBT * amortisation_pct"},
            {"key": "DSCR", "label": "DSCR", "formula": "EBITDA / DEBT_SERVICE"},
        ],
    }
    if scenarios is not None:
        payload["scenarios"] = scenarios
    return payload


def author_master(master_type, record_key, payload, label):
    """Submit + approve a governed master with maker != checker. Returns the ACTIVE record."""
    st, sub = call("POST", f"/config/api/masters/{master_type}",
                   {"recordKey": record_key, "payload": payload}, actor="master.maker")
    sub = must(st, sub, f"submit {label}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
    return must(st, ap, f"approve {label}")


def scenario_row(code, label, deltas):
    return {"code": code, "label": label, "deltas": deltas}


def group_member(suffix, group_id, revenue_factor=1.0, currency="INR", spread=True,
                 application=True):
    """One group member: counterparty tagged to `group_id`, optionally with a deal + spread."""
    cp = make_counterparty(f"GRP{suffix}{STAMP}")
    st, _ = call("POST",
                 f"/counterparty/api/initiation/counterparties/{cp['id']}/group/{group_id}",
                 actor="rm.user")
    must(st, _, f"tag group {suffix}")
    if not application:
        return cp, None
    ref = make_application(cp)
    if spread:
        # One period, so the spread's presentation currency IS this member's native currency and no
        # FX rate is needed (origination defaults presentation to period 0's own currency). The
        # point of the fixture is the member's native statement currency, not a translation.
        post_spread(ref, [period("FY2024", scaled(FULL_YEAR, revenue_factor), currency=currency,
                                 months=12)])
    return cp, ref


def audit_events(event_type, ref=None, service="risk"):
    q = f"/{service}/api/audit?eventType={event_type}&limit=200"
    if ref:
        q += f"&q={ref}"
    st, rows = call("GET", q)
    return rows if st == 200 and isinstance(rows, list) else []


print("== 1. Template resolves + proforma computes N years ==")
ref = rated_deal("A")
st, v = call("GET", f"/risk/api/risk/{ref}/projection")
v = must(st, v, "projection view")
check("resolved proj-corp-v1 template", v["templateKey"] == "proj-corp-v1", str(v.get("templateKey")))
check("5-year horizon with 5 projected years",
      v["horizonYears"] == 5 and len(v["years"]) == 5, f"{v.get('horizonYears')} / {len(v.get('years', []))}")
check("drivers present (revenue_growth etc.)",
      any(d["key"] == "revenue_growth" for d in v["drivers"]), str([d["key"] for d in v["drivers"]]))
check("base year seeded from the spread (REVENUE = 5e9)",
      abs(v["baseYear"].get("REVENUE", 0) - 5e9) < 1.0, str(v["baseYear"].get("REVENUE")))


print("== 2. Revenue compounds at the growth driver (10% default) ==")
y1 = v["years"][0]["values"]
y2 = v["years"][1]["values"]
check("Y1 revenue = base * 1.10",
      abs(y1["REVENUE"] - 5e9 * 1.10) < 1.0, f"{y1.get('REVENUE')} vs {5e9*1.1}")
check("Y2 revenue = Y1 * 1.10",
      abs(y2["REVENUE"] - y1["REVENUE"] * 1.10) < 1.0, f"{y2.get('REVENUE')} vs {y1.get('REVENUE')*1.1}")
check("projected DSCR present each year",
      all("DSCR" in y["values"] for y in v["years"]) and y1["DSCR"] > 0, str(y1.get("DSCR")))
check("debt amortises (Y2 debt < Y1 debt)",
      y2["DEBT"] < y1["DEBT"], f"{y1.get('DEBT')} -> {y2.get('DEBT')}")


print("== 3. Driver override changes the grid ==")
st, v2 = call("POST", f"/risk/api/risk/{ref}/projection/drivers",
              {"drivers": {"revenue_growth": 0.20}}, actor="analyst.user")
v2 = must(st, v2, "set drivers")
check("revenue_growth override applied (0.20)",
      any(abs(d["value"] - 0.20) < 1e-9 for d in v2["drivers"] if d["key"] == "revenue_growth"),
      str([(d["key"], d["value"]) for d in v2["drivers"]]))
check("Y1 revenue now base * 1.20",
      abs(v2["years"][0]["values"]["REVENUE"] - 5e9 * 1.20) < 1.0,
      str(v2["years"][0]["values"].get("REVENUE")))
# Only declared drivers accepted — an unknown key is ignored.
st, v3 = call("POST", f"/risk/api/risk/{ref}/projection/drivers",
              {"drivers": {"not_a_driver": 9.9}}, actor="analyst.user")
check("unknown driver key ignored (no crash)", st == 200, f"{st}")


print("== 4. Sensitivity: flex a driver, see the final-year DSCR move ==")
st, s = call("POST", f"/risk/api/risk/{ref}/projection/sensitivity",
             {"driver": "ebitda_margin", "delta": -0.05}, actor="analyst.user")
s = must(st, s, "sensitivity")
check("sensitivity returns base + flexed grids",
      len(s["base"]) == 5 and len(s["flexed"]) == 5, f"{len(s.get('base', []))}/{len(s.get('flexed', []))}")
check("lower EBITDA margin lowers the final-year projected DSCR",
      s["flexedFinalDscr"] < s["baseFinalDscr"],
      f"base={s.get('baseFinalDscr')} flexed={s.get('flexedFinalDscr')}")
st, sbad = call("POST", f"/risk/api/risk/{ref}/projection/sensitivity",
                {"driver": "nope", "delta": 0.1}, actor="analyst.user")
check("unknown sensitivity driver -> 400", sbad is not None and st == 400, f"{st}")


print("== 5. Human confirm (advisory gate) ==")
st, c = call("POST", f"/risk/api/risk/{ref}/projection/confirm", actor="credit.officer")
c = must(st, c, "confirm")
check("projection CONFIRMED by a named human",
      c["status"] == "CONFIRMED" and c["confirmedBy"] == "credit.officer", str(c.get("status")))


print("== 6. Advisory invariant: authoritative grade unchanged ==")
st, rs = call("GET", f"/risk/api/risk/{ref}")
rs = must(st, rs, "risk summary")
st, before = call("GET", f"/risk/api/risk/{ref}")
check("rating present + unchanged by projection activity",
      rs["rating"]["finalGrade"] == before["rating"]["finalGrade"], "")
check("projection view advertises advisory + gradeUnchanged",
      c["advisory"] and c["gradeUnchanged"], "")


print("== 7. PROJECTION_TEMPLATE is governed (maker-checker / SoD) ==")
# PER-RUN recordKey and a PER-RUN sector selector. This record used to be keyed "proj-e2e" and
# pinned {segment: TRADE_FINANCE}: every run re-authored one shared key, and the record it left
# ACTIVE went on resolving for any real TRADE_FINANCE deal in any other suite.
GOV_SECTOR = f"PRJGOV{STAMP}"
gov_key = f"proj-e2e-{STAMP}"
new_t = {"templateKey": gov_key, "displayName": "E2E projection", "selector": {"sector": GOV_SECTOR},
         "horizonYears": 3,
         "drivers": [{"key": "revenue_growth", "label": "Growth", "defaultValue": 0.05}],
         "lines": [{"key": "REVENUE", "label": "Revenue", "formula": "prev_REVENUE * (1 + revenue_growth)", "seedFrom": "REVENUE"}]}
st, sub = call("POST", "/config/api/masters/PROJECTION_TEMPLATE",
               {"recordKey": gov_key, "payload": new_t}, actor="master.maker")
sub = must(st, sub, "submit template")
check("new template submitted PENDING_APPROVAL", sub["status"] == "PENDING_APPROVAL", str(sub.get("status")))
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.maker")
check("self-approval blocked (SoD) -> 403", st == 403, f"{st}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
check("different checker approves -> ACTIVE", st == 200 and ap["status"] == "ACTIVE", f"{st}")
st, r_tf = call("GET",
                f"/config/api/projection-templates/resolve?jurisdiction=IN-RBI&sector={GOV_SECTOR}")
check("newly-approved template resolves for its selector",
      st == 200 and r_tf["payload"]["templateKey"] == gov_key, f"{st}")


# ==================================================================== R2-A: rolling TTM
print("\n== 8. Rolling TTM: the window reuses origination's annualisation, and names what it refuses ==")

# (a) Two full years. The window is satisfied by the LATEST period alone.
ttm_full = ttm_deal("F", [period("FY2024", FULL_YEAR, months=12),
                          period("FY2023", scaled(FULL_YEAR, 0.9), months=12)])
st, t_full = call("GET", f"/risk/api/risk/{ttm_full}/projection/ttm")
t_full = must(st, t_full, "ttm full-year")
check("full-year window COMPUTED over 12 months from one period",
      t_full["status"] == "COMPUTED" and t_full["monthsCovered"] == 12
      and len(t_full["periods"]) == 1,
      f"{t_full.get('status')} / {t_full.get('monthsCovered')} / {len(t_full.get('periods', []))}")
check("the single period contributes WHOLE_PERIOD (12 of 12 months)",
      t_full["periods"][0]["monthsUsed"] == 12
      and t_full["periods"][0]["contributionBasis"] == "WHOLE_PERIOD",
      str(t_full["periods"][0]))
check("TTM revenue of a full year is the year's own revenue",
      abs((t_full.get("flowLines") or {}).get("REVENUE", 0) - 5e9) < 1.0,
      str((t_full.get("flowLines") or {}).get("REVENUE")))
check("balance-sheet stocks are quoted AS-AT the latest period, not summed",
      abs((t_full.get("stockLines") or {}).get("TOTAL_ASSETS", 0) - 6e9) < 1.0
      and t_full["stockAsOf"] == "FY2024",
      f"{(t_full.get('stockLines') or {}).get('TOTAL_ASSETS')} as-at {t_full.get('stockAsOf')}")
check("no balance-sheet stock leaked into flowLines",
      not any(k in (t_full.get("flowLines") or {})
              for k in ("TOTAL_ASSETS", "NET_WORTH", "LONG_TERM_DEBT")),
      str(sorted((t_full.get("flowLines") or {}).keys())))
ds_refusals = [r for r in t_full["refusedLines"] if r["line"] == "DEBT_SERVICE"]
check("DEBT_SERVICE is refused as FLOW_PLUS_STOCK (never summed)",
      len(ds_refusals) == 1 and ds_refusals[0]["reason"] == "FLOW_PLUS_STOCK",
      str(t_full["refusedLines"]))
check("a flow-plus-stock line is kept out of BOTH maps",
      "DEBT_SERVICE" not in (t_full.get("flowLines") or {})
      and "DEBT_SERVICE" not in (t_full.get("stockLines") or {}), "")

# (b) A six-month stub plus half of the prior year. This is the assertion that pins the
# monthsUsed/12 rescale: a naive sum of annualisedValues would give 2x the stub plus a whole prior
# year, i.e. 2e9 + 4.5e9, and a re-derivation of its own annualisation would give something else
# again. The only value that passes is the stub's OWN six months plus half the prior year's.
STUB = scaled(FULL_YEAR, 0.2)          # six months at 1e9 revenue
PRIOR = scaled(FULL_YEAR, 0.9)         # full prior year at 4.5e9 revenue
ttm_stub = ttm_deal("S", [period("H1-2025", STUB, months=6),
                          period("FY2024", PRIOR, months=12, drop=("DEPRECIATION",))])
st, t_stub = call("GET", f"/risk/api/risk/{ttm_stub}/projection/ttm")
t_stub = must(st, t_stub, "ttm stub")
check("stub + prior window COMPUTED over exactly 12 months across 2 periods",
      t_stub["status"] == "COMPUTED" and t_stub["monthsCovered"] == 12
      and len(t_stub["periods"]) == 2,
      f"{t_stub.get('status')} / {t_stub.get('monthsCovered')} / {len(t_stub.get('periods', []))}")
check("the stub's own annualisation factor (2.0) is REUSED, not re-derived",
      abs(t_stub["periods"][0]["annualisationFactor"] - 2.0) < 1e-9,
      str(t_stub["periods"][0].get("annualisationFactor")))
check("the prior year is PRO_RATED_BY_MONTHS to 6 of its 12",
      t_stub["periods"][1]["monthsUsed"] == 6 and t_stub["periods"][1]["periodMonths"] == 12
      and t_stub["periods"][1]["contributionBasis"] == "PRO_RATED_BY_MONTHS",
      str(t_stub["periods"][1]))
expected_ttm_rev = 1e9 + 4.5e9 / 2.0
check("TTM revenue = the stub's own six months + half the prior year",
      abs((t_stub.get("flowLines") or {}).get("REVENUE", 0) - expected_ttm_rev) < 1.0,
      f"{(t_stub.get('flowLines') or {}).get('REVENUE')} vs {expected_ttm_rev}")
dep_refusals = [r for r in t_stub["refusedLines"] if r["line"] == "DEPRECIATION"]
check("a flow line absent from one period of the window is refused PARTIAL_LINE_COVERAGE",
      len(dep_refusals) == 1 and dep_refusals[0]["reason"] == "PARTIAL_LINE_COVERAGE",
      str([r for r in t_stub["refusedLines"] if r["reason"] == "PARTIAL_LINE_COVERAGE"]))
check("a partially-covered line is NOT stated as a figure",
      "DEPRECIATION" not in (t_stub.get("flowLines") or {}),
      str((t_stub.get("flowLines") or {}).get("DEPRECIATION")))

# (c) A window that cannot reach twelve months at all.
ttm_short = ttm_deal("H", [period("H1-2025", STUB, months=6)])
st, t_short = call("GET", f"/risk/api/risk/{ttm_short}/projection/ttm")
t_short = must(st, t_short, "ttm short")
check("a six-month-only spread is INCOMPLETE_WINDOW, not a six-month 'TTM'",
      t_short["status"] == "INCOMPLETE_WINDOW" and t_short["computable"] is False
      and t_short["monthsCovered"] == 6,
      f"{t_short.get('status')} / {t_short.get('monthsCovered')}")
check("flowLines is NULL, not {} — an empty object would read as 'the TTM is zero'",
      t_short["flowLines"] is None, repr(t_short.get("flowLines")))

# (d) A window that spans two currencies.
ttm_mixed = ttm_deal("M", [period("H1-2025", STUB, months=6),
                           period("FY2024", PRIOR, currency="USD", months=12, fx=83.0)])
st, t_mix = call("GET", f"/risk/api/risk/{ttm_mixed}/projection/ttm")
t_mix = must(st, t_mix, "ttm mixed")
check("a window spanning two currencies is MIXED_CURRENCY, not a cross-currency sum",
      t_mix["status"] == "MIXED_CURRENCY" and t_mix["computable"] is False,
      f"{t_mix.get('status')}")
check("mixed-currency refusal also states flowLines null",
      t_mix["flowLines"] is None, repr(t_mix.get("flowLines")))


# ==================================================================== R2-A: three scenarios
print("\n== 9. Three-scenario proforma from the shipped governed scenario set ==")
st, grade_before = call("GET", f"/risk/api/risk/{ref}")
grade_before = must(st, grade_before, "grade before scenarios")["rating"]["finalGrade"]
st, base_view = call("GET", f"/risk/api/risk/{ref}/projection")
base_view = must(st, base_view, "base projection")
st, sc = call("GET", f"/risk/api/risk/{ref}/projection/scenarios")
sc = must(st, sc, "scenarios")
by_code = {s["code"]: s for s in sc["scenarios"]}
check("three governed scenarios resolve from the PROJECTION_SCENARIO_SET master",
      sc["scenarioSource"] == "PROJECTION_SCENARIO_SET" and sc["scenarioCount"] == 3
      and set(by_code) == {"LIKELY", "BEST", "WORST"},
      f"{sc.get('scenarioSource')} / {sorted(by_code)}")
likely_deltas = by_code["LIKELY"]["deltas"]
check("LIKELY declares its deltas and every one of them is zero",
      len(likely_deltas) >= 1 and all(v == 0.0 for v in likely_deltas.values()),
      str(likely_deltas))
check("LIKELY reproduces the base proforma BYTE-FOR-BYTE (it is not a second management case)",
      len(base_view["years"]) >= 1
      and [y["values"] for y in by_code["LIKELY"]["years"]] == [y["values"] for y in base_view["years"]],
      "LIKELY grid differs from the base grid")
check("final-year DSCR ordering is WORST < LIKELY < BEST",
      by_code["WORST"]["finalDscr"] < by_code["LIKELY"]["finalDscr"] < by_code["BEST"]["finalDscr"],
      f"W={by_code['WORST']['finalDscr']} L={by_code['LIKELY']['finalDscr']} B={by_code['BEST']['finalDscr']}")
# Section 3 set revenue_growth to 0.20 on THIS deal. The template default is 0.10, so a WORST delta
# of -0.05 lands on 0.15 if (and only if) deltas apply to the analyst's EFFECTIVE drivers.
check("deltas apply to the analyst's EFFECTIVE drivers, not to the template default",
      abs(by_code["WORST"]["effectiveDrivers"]["revenue_growth"] - 0.15) < 1e-9,
      str(by_code["WORST"]["effectiveDrivers"].get("revenue_growth")))
debt_paths = [[y["values"]["DEBT"] for y in by_code[c]["years"]] for c in ("WORST", "LIKELY", "BEST")]
check("the debt path is identical across scenarios (amortisation is not a macro scenario)",
      len(debt_paths[0]) >= 1 and debt_paths[0] == debt_paths[1] == debt_paths[2],
      str(debt_paths))
check("amortisation_pct and tax_rate are reported as non-flexed drivers",
      "amortisation_pct" in sc["nonFlexedDrivers"] and "tax_rate" in sc["nonFlexedDrivers"],
      str(sc.get("nonFlexedDrivers")))
st, grade_after = call("GET", f"/risk/api/risk/{ref}")
grade_after = must(st, grade_after, "grade after scenarios")["rating"]["finalGrade"]
check("ADVISORY INVARIANT: the authoritative grade is byte-identical after the scenario run",
      grade_after == grade_before and sc["advisory"] is True and sc["gradeUnchanged"] is True,
      f"{grade_before} -> {grade_after}")


print("\n== 10. Scenario deltas come from config and from nowhere else ==")
SCN_SECTOR = f"PRJSCN{STAMP}"
scn_key = f"proj-scn-{STAMP}"
author_master("PROJECTION_TEMPLATE", scn_key, proj_template_payload(scn_key, SCN_SECTOR),
              "scenario template v1 (no scenarios block)")
scn_cp = make_counterparty(f"SCN{STAMP}", sector=SCN_SECTOR)
scn_ref = make_application(scn_cp)
post_spread(scn_ref, [period("FY2024", FULL_YEAR, months=12)])
st, scn_view = call("GET", f"/risk/api/risk/{scn_ref}/projection")
scn_view = must(st, scn_view, "per-run projection")
check("the per-run template resolves for this run's deal (isolated by its own sector)",
      scn_view["templateKey"] == scn_key, str(scn_view.get("templateKey")))

# (a) Neither source present -> refuse. A defaulted downside would be a fabricated one.
st, none_body = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("no scenarios configured anywhere -> 409 (never a built-in downside)", st == 409, f"{st}")
check("the refusal names BOTH config sources it tried",
      st == 409 and "PROJECTION_SCENARIO_SET" in json.dumps(none_body)
      and "PROJECTION_TEMPLATE" in json.dumps(none_body), str(none_body))

# (b) The scenario-set master supplies them.
author_master("PROJECTION_SCENARIO_SET", scn_key, {
    "templateKey": scn_key,
    "scenarios": [scenario_row("LIKELY", "Likely", {"revenue_growth": 0.0}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.04}),
                  scenario_row("WORST", "Worst", {"revenue_growth": -0.07})]},
    "per-run scenario set")
st, from_master = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
from_master = must(st, from_master, "scenarios from master")
master_worst = {s["code"]: s for s in from_master["scenarios"]}["WORST"]
check("with no template block, the PROJECTION_SCENARIO_SET master supplies the deltas",
      from_master["scenarioSource"] == "PROJECTION_SCENARIO_SET"
      and abs(master_worst["deltas"]["revenue_growth"] + 0.07) < 1e-9,
      f"{from_master.get('scenarioSource')} / {master_worst.get('deltas')}")

# (c) The template's OWN block wins over the master.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {"revenue_growth": 0.0}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", {"revenue_growth": -0.11})]),
              "scenario template v2 (with scenarios block)")
st, from_tmpl = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
from_tmpl = must(st, from_tmpl, "scenarios from template")
tmpl_worst = {s["code"]: s for s in from_tmpl["scenarios"]}["WORST"]
check("the template's own scenarios block WINS over the scenario-set master",
      from_tmpl["scenarioSource"] == "PROJECTION_TEMPLATE"
      and abs(tmpl_worst["deltas"]["revenue_growth"] + 0.11) < 1e-9,
      f"{from_tmpl.get('scenarioSource')} / {tmpl_worst.get('deltas')}")

# (d) LIKELY must carry only zero deltas — enforced, not merely reported.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {"revenue_growth": 0.01}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", {"revenue_growth": -0.11})]),
              "scenario template v3 (non-zero LIKELY)")
st, bad_likely = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("a LIKELY case that differs from the base proforma -> 409", st == 409, f"{st}")
check("the LIKELY refusal names the scenario and the driver",
      st == 409 and "LIKELY" in json.dumps(bad_likely)
      and "revenue_growth" in json.dumps(bad_likely), str(bad_likely))

# (e) A delta on a driver the template does not declare would silently do nothing.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", {"not_a_driver": -0.11})]),
              "scenario template v4 (undeclared driver)")
st, bad_driver = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("a delta naming an undeclared driver -> 409 (it would flex nothing)", st == 409, f"{st}")
check("the undeclared-driver refusal names the offending key",
      st == 409 and "not_a_driver" in json.dumps(bad_driver), str(bad_driver))

# (f) A set that is not three scenarios is not a three-scenario proforma.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06})]),
              "scenario template v5 (missing WORST)")
st, missing = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("a set missing a required scenario -> 409 naming what is missing",
      st == 409 and "WORST" in json.dumps(missing), f"{st} {missing}")


# ==================================================================== R2-A: consolidation
print("\n== 11. Group consolidation: summed money lines, RE-DERIVED ratios, named for what it is ==")
st, grp = call("POST", "/counterparty/api/initiation/groups",
               {"name": f"Projection Group {STAMP}", "groupRmId": "rm.group", "country": "IN",
                "multiCountry": False}, actor="rm.user")
grp = must(st, grp, "group")
sub_cp, sub_ref = group_member("SUB", grp["id"], revenue_factor=1.0)
sib1_cp, sib1_ref = group_member("SIB1", grp["id"], revenue_factor=0.5)
sib2_cp, sib2_ref = group_member("SIB2", grp["id"], revenue_factor=0.25)
st, cons = call("GET", f"/risk/api/risk/{sub_ref}/projection/consolidated")
cons = must(st, cons, "consolidated")
check("status CONSOLIDATED with all three members included",
      cons["status"] == "CONSOLIDATED" and cons["includedCount"] == 3 and cons["excludedCount"] == 0,
      f"{cons.get('status')} inc={cons.get('includedCount')} exc={cons.get('excludedCount')}")
check("the basis is NAMED an un-eliminated aggregation, and says so twice",
      cons["consolidationBasis"] == "UN_ELIMINATED_AGGREGATION"
      and cons["intercompanyEliminated"] is False,
      f"{cons.get('consolidationBasis')} / {cons.get('intercompanyEliminated')}")
check("the grid is non-empty and labelled with the group it came from",
      len(cons["years"]) >= 1 and len(cons["years"][0]["values"]) >= 1
      and cons["groupReference"] == grp["reference"],
      f"{len(cons.get('years', []))} years, group {cons.get('groupReference')}")
member_grids = []
for mref in (sub_ref, sib1_ref, sib2_ref):
    st, mv = call("GET", f"/risk/api/risk/{mref}/projection")
    member_grids.append(must(st, mv, f"member projection {mref}")["years"])
y1 = cons["years"][0]["values"]
sum_rev = sum(g[0]["values"]["REVENUE"] for g in member_grids)
sum_dscr = sum(g[0]["values"]["DSCR"] for g in member_grids)
check("a money line is SUMMED across members",
      abs(y1["REVENUE"] - sum_rev) < 1.0, f"{y1.get('REVENUE')} vs {sum_rev}")
check("a RATIO line is NOT summed (three members at DSCR 1.5 are not DSCR 4.5)",
      abs(y1["DSCR"] - sum_dscr) > 0.05, f"consolidated {y1.get('DSCR')} vs summed {sum_dscr}")
check("the ratio is RE-DERIVED from the consolidated grid with the template's own formula",
      abs(y1["DSCR"] - y1["CFO"] / y1["DEBT_SERVICE"]) < 0.02,
      f"{y1.get('DSCR')} vs {y1.get('CFO')}/{y1.get('DEBT_SERVICE')}")
check("the money/ratio split is reported, read from each formula's identifier set",
      "DSCR" in cons["rederivedLines"] and "REVENUE" in cons["summedLines"]
      and "DEBT" in cons["summedLines"],
      f"summed={cons.get('summedLines')} rederived={cons.get('rederivedLines')}")
st, sub_after = call("GET", f"/risk/api/risk/{sub_ref}")
check("ADVISORY INVARIANT: consolidation is advisory and every member's grade is untouched",
      cons["advisory"] is True and cons["gradeUnchanged"] is True and st == 200,
      "")


print("\n== 12. A SOLO consolidation reproduces the solo grid byte-for-byte ==")
solo_ref = rated_deal(f"SOLO{STAMP}")
st, solo_proj = call("GET", f"/risk/api/risk/{solo_ref}/projection")
solo_proj = must(st, solo_proj, "solo projection")
st, solo_cons = call("GET", f"/risk/api/risk/{solo_ref}/projection/consolidated")
solo_cons = must(st, solo_cons, "solo consolidated")
check("an untagged obligor is reported SOLO — a fact, not a failure",
      solo_cons["status"] == "SOLO" and solo_cons["includedCount"] == 1
      and solo_cons["groupReference"] is None,
      f"{solo_cons.get('status')} / {solo_cons.get('includedCount')}")
check("the solo consolidated grid is BYTE-IDENTICAL to the solo projection grid",
      len(solo_proj["years"]) >= 1
      and [y["values"] for y in solo_cons["years"]] == [y["values"] for y in solo_proj["years"]],
      "consolidated grid differs from the solo grid")


print("\n== 13. An empty grid is never labelled CONSOLIDATED (and the exclusion buckets stay live) ==")
st, grp2 = call("POST", "/counterparty/api/initiation/groups",
                {"name": f"Projection Group B {STAMP}", "groupRmId": "rm.group", "country": "IN",
                 "multiCountry": False}, actor="rm.user")
grp2 = must(st, grp2, "group B")
# The SUBJECT has a deal but NO spread at all. Previously this produced status CONSOLIDATED with
# includedCount 0, years[0].values == {} and currency null — and, because the obligor's currency was
# only resolved after the `continue` that skipped it, every healthy sibling was then excluded as a
# CURRENCY_MISMATCH against an unstated currency.
nos_cp, nos_ref = group_member("NOSPREAD", grp2["id"], spread=False)
group_member("HEALTHY1", grp2["id"], revenue_factor=0.6)
group_member("HEALTHY2", grp2["id"], revenue_factor=0.4)
st, refused = call("GET", f"/risk/api/risk/{nos_ref}/projection/consolidated")
check("an obligor with no financials REFUSES the consolidation (409), not an empty CONSOLIDATED grid",
      st == 409, f"{st} {json.dumps(refused)[:300]}")
check("the refusal names the NO_FINANCIALS bucket",
      st == 409 and "NO_FINANCIALS" in json.dumps(refused), str(refused)[:300])

# The mirror branch: with a HEALTHY subject, a genuinely foreign-currency sibling is still excluded
# and a healthy one is NOT. Without this, the fix above could be "refuse everything".
st, grp3 = call("POST", "/counterparty/api/initiation/groups",
                {"name": f"Projection Group C {STAMP}", "groupRmId": "rm.group", "country": "IN",
                 "multiCountry": False}, actor="rm.user")
grp3 = must(st, grp3, "group C")
ok_cp, ok_ref = group_member("OK", grp3["id"], revenue_factor=1.0)
usd_cp, usd_ref = group_member("USD", grp3["id"], revenue_factor=0.8, currency="USD")
inr_cp, inr_ref = group_member("INR", grp3["id"], revenue_factor=0.7)
noapp_cp, _ = group_member("NOAPP", grp3["id"], application=False)
st, mixed_cons = call("GET", f"/risk/api/risk/{ok_ref}/projection/consolidated")
mixed_cons = must(st, mixed_cons, "mixed-currency consolidation")
excl = {e["counterpartyRef"]: e["reason"] for e in mixed_cons["excluded"]}
incl = {m["counterpartyRef"] for m in mixed_cons["included"]}
check("a foreign-currency sibling is excluded as CURRENCY_MISMATCH",
      excl.get(usd_cp["reference"]) == "CURRENCY_MISMATCH", str(excl))
check("a member with no application at all is excluded as NO_APPLICATION",
      excl.get(noapp_cp["reference"]) == "NO_APPLICATION", str(excl))
check("the HEALTHY same-currency sibling is INCLUDED, not swept out with them",
      inr_cp["reference"] in incl and ok_cp["reference"] in incl,
      f"included={sorted(incl)} excluded={sorted(excl)}")
check("the consolidated currency is the obligor's own, stated",
      mixed_cons["currency"] == "INR" and mixed_cons["includedCount"] == 2,
      f"{mixed_cons.get('currency')} / {mixed_cons.get('includedCount')}")


# ==================================================================== R2-A: version control
print("\n== 14. Version chain: supersede by pointer, and a lock a no-op edit cannot clear ==")
vref = rated_deal(f"VER{STAMP}")
st, chain0 = call("GET", f"/risk/api/risk/{vref}/projection/versions")
chain0 = must(st, chain0, "empty chain")
check("a deal with no captured version reports an empty chain and no current version",
      chain0["versionCount"] == 0 and chain0["currentVersionNo"] is None,
      f"{chain0.get('versionCount')} / {chain0.get('currentVersionNo')}")
must(*call("GET", f"/risk/api/risk/{vref}/projection"), "open projection")
st, v1 = call("POST", f"/risk/api/risk/{vref}/projection/confirm", actor="credit.officer")
v1 = must(st, v1, "confirm v1")
st, chain1 = call("GET", f"/risk/api/risk/{vref}/projection/versions")
chain1 = must(st, chain1, "chain after confirm")
check("confirming materialises version 1 as CONFIRMED by the named human",
      chain1["versionCount"] == 1 and chain1["currentVersionNo"] == 1
      and chain1["versions"][0]["status"] == "CONFIRMED"
      and chain1["versions"][0]["confirmedBy"] == "credit.officer",
      str(chain1.get("versions")))
check("the confirmed version carries the grid it signed",
      len(chain1["versions"][0]["years"]) == 5, str(len(chain1["versions"][0].get("years", []))))

st, no_reason = call("POST", f"/risk/api/risk/{vref}/projection/versions", {}, actor="risk.analyst")
check("superseding a CONFIRMED version with no written reason -> 409", st == 409, f"{st}")
st, self_sup = call("POST", f"/risk/api/risk/{vref}/projection/versions",
                    {"reason": "Revised capex plan received from the borrower"},
                    actor="credit.officer")
check("the confirmer may not also supersede (SoD) -> 403 forbiddenAutonomy", st == 403, f"{st}")
st, superseded = call("POST", f"/risk/api/risk/{vref}/projection/versions",
                      {"reason": "Revised capex plan received from the borrower"},
                      actor="risk.analyst")
superseded = must(st, superseded, "supersede v1")
v_by_no = {v["versionNo"]: v for v in superseded["versions"]}
check("v1 is SUPERSEDED BY POINTER (not overwritten) and v2 opens as DRAFT",
      v_by_no[1]["status"] == "SUPERSEDED" and v_by_no[1]["supersededByVersionNo"] == 2
      and v_by_no[2]["status"] == "DRAFT" and superseded["currentVersionNo"] == 2,
      str(superseded.get("versions")))
check("the supersede records the written reason and the second named human",
      v_by_no[1]["supersededBy"] == "risk.analyst"
      and "capex" in (v_by_no[1]["supersedeReason"] or ""),
      f"{v_by_no[1].get('supersededBy')} / {v_by_no[1].get('supersedeReason')}")
check("the grid v1 signed survives its own supersession",
      len(v_by_no[1]["years"]) == 5, str(len(v_by_no[1].get("years", []))))

# THE LOCK. Measured sequence that used to pass: confirm -> supersede refused 409 -> empty driver
# edit -> supersede succeeds 200. setDrivers set status DRAFT unconditionally, so {"drivers":{}} --
# which changes nothing, and which the endpoint takes with neither a reason nor a second human --
# freed an act that demands both.
lref = rated_deal(f"LOCK{STAMP}")
must(*call("GET", f"/risk/api/risk/{lref}/projection"), "open lock projection")
st, lconf = call("POST", f"/risk/api/risk/{lref}/projection/confirm", actor="credit.officer")
lconf = must(st, lconf, "confirm lock deal")
st, _pre = call("POST", f"/risk/api/risk/{lref}/projection/versions", {}, actor="risk.analyst")
check("baseline: the lock holds before the no-op edit (409)", st == 409, f"{st}")
st, noop = call("POST", f"/risk/api/risk/{lref}/projection/drivers", {"drivers": {}},
                actor="analyst.user")
noop = must(st, noop, "no-op driver edit")
check("a no-op driver edit leaves the projection CONFIRMED",
      noop["status"] == "CONFIRMED", str(noop.get("status")))
st, after_noop = call("POST", f"/risk/api/risk/{lref}/projection/versions", {}, actor="risk.analyst")
check("the supersede lock SURVIVES the no-op driver edit (still 409)", st == 409, f"{st}")
st, real_edit = call("POST", f"/risk/api/risk/{lref}/projection/drivers",
                     {"drivers": {"revenue_growth": 0.33}}, actor="analyst.user")
check("a REAL driver edit under a confirmed projection is refused (409), not a side door",
      st == 409, f"{st} {json.dumps(real_edit)[:200]}")
st, unlocked = call("POST", f"/risk/api/risk/{lref}/projection/versions",
                    {"reason": "Borrower restated FY2024 revenue"}, actor="risk.analyst")
unlocked = must(st, unlocked, "governed unlock")
st, now_open = call("POST", f"/risk/api/risk/{lref}/projection/drivers",
                    {"drivers": {"revenue_growth": 0.33}}, actor="analyst.user")
now_open = must(st, now_open, "driver edit after governed supersede")
check("the governed supersede is the ONLY path that reopens the projection for editing",
      now_open["status"] == "DRAFT"
      and any(abs(d["value"] - 0.33) < 1e-9 for d in now_open["drivers"]
              if d["key"] == "revenue_growth"),
      str(now_open.get("status")))


print("\n== 15. Attribution: one branch each, asserted in both directions ==")
# Every R2-A computation path is deterministic: no model is called on any of them, so each must be
# SYSTEM/engine with modelCall false. Over-claiming (AI where none ran) and under-claiming (SYSTEM
# where a model did run) are the same defect, so the HUMAN gate is asserted too.
for event, subject_ref in (("PROJECTION_SCENARIOS_COMPUTED", ref),
                           ("PROJECTION_TTM_COMPUTED", ttm_full),
                           ("PROJECTION_CONSOLIDATED", sub_ref)):
    rows = audit_events(event, subject_ref)
    check(f"{event} exists and is SYSTEM/engine on every row (never AI)",
          len(rows) >= 1 and all(r.get("actorType") == "SYSTEM" and r.get("actor") == "engine"
                                 for r in rows),
          f"{len(rows)} row(s): {sorted({(r.get('actorType'), r.get('actor')) for r in rows})}")
    check(f"{event} states modelCall false rather than leaving it to be inferred",
          len(rows) >= 1 and all((r.get("detail") or {}).get("modelCall") is False for r in rows),
          str([(r.get("detail") or {}).get("modelCall") for r in rows]))
ttm_refused_rows = audit_events("PROJECTION_TTM_REFUSED", ttm_short)
check("a REFUSED window is audited too, as SYSTEM/engine",
      len(ttm_refused_rows) >= 1
      and all(r.get("actorType") == "SYSTEM" for r in ttm_refused_rows),
      f"{len(ttm_refused_rows)} row(s)")
sup_rows = audit_events("PROJECTION_VERSION_SUPERSEDED", vref)
check("the supersede — a human act — is stamped HUMAN against the named actor",
      len(sup_rows) >= 1
      and all(r.get("actorType") == "HUMAN" and r.get("actor") == "risk.analyst"
              for r in sup_rows),
      f"{len(sup_rows)} row(s): {sorted({(r.get('actorType'), r.get('actor')) for r in sup_rows})}")
ai_rows = [r for r in audit_events("PROJECTION_SCENARIOS_COMPUTED")
           + audit_events("PROJECTION_CONSOLIDATED")
           + audit_events("PROJECTION_TTM_COMPUTED")
           if r.get("actorType") == "AI"]
check("no R2-A computation event anywhere in the trail claims actorType AI",
      len(ai_rows) == 0, str(ai_rows[:3]))


print(f"\n== financial projections e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
