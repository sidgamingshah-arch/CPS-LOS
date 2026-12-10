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
    mixed-currency window, a flow-plus-stock line and a stock not reported as-at
    the latest period are REFUSED with named buckets; BOTH flowLines and
    stockLines are null (never {}) on a refusal; stocks are quoted as-at the
    latest period; an unconfirmed spread is STATED on the window, not refused.
  * THREE SCENARIOS — deltas come from config (the PROJECTION_TEMPLATE's own
    scenarios block, else the PROJECTION_SCENARIO_SET master) and from nowhere
    else: with neither present the endpoint 409s rather than defaulting a
    downside. LIKELY is ENFORCED to carry only zero deltas and reproduces the
    base grid exactly; deltas apply to the analyst's EFFECTIVE drivers; the debt
    path is identical across scenarios because amortisation/tax are not flexed.
  * GROUP CONSOLIDATION — named UN_ELIMINATED_AGGREGATION with
    intercompanyEliminated false; a line is SUMMED iff its declared seed
    (seedFrom, else its key) is a canonical-chart money line, whatever its
    formula — a MAX-floored interest line is the members' own interest added up
    (11e, the discriminating fixture where member sum != re-derived-on-
    aggregate); every other line is RE-DERIVED once on the consolidated grid
    and NAMED in methodologyNotes, and every line carries its basis in lineBasis
    (11e: the undeclared floored fee is REDERIVED_ON_AGGREGATE, reading prev_DEBT,
    with the members' own fee added up beside it and flagged as departing from
    it; the floored interest is SUMMED) — a ratio in any of the grammar's three
    reference forms (<LINE>, prev_<LINE>, base_<LINE>) is never summed; the
    FULL partition is pinned, not a membership test; a solo consolidation
    reproduces the solo grid
    byte-for-byte; an obligor with no financials, or with an UNCONFIRMED spread,
    is REFUSED rather than returned as an empty or draft-built grid labelled
    CONSOLIDATED (and a real foreign-currency sibling is still excluded, so every
    bucket is live in both directions); the ONE driver set applied to all members
    is named, and every member's discarded overrides with it.
  * VERSION CONTROL — a re-run supersedes by pointer; superseding a CONFIRMED
    version needs a written reason (409 without) and a second named human (403);
    a NO-OP driver edit does not clear that lock (the lock is a row, not a
    mutable status field) and writes no event claiming an update that did not
    happen; a RE-CONFIRM is refused too; and a superseded version keeps the
    VALUES and drivers it signed, not a live recompute.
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


def proj_template_payload(record_key, sector, scenarios=None, horizon=3, lead_lines=()):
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
        "lines": list(lead_lines) + [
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
                 application=True, sector="MANUFACTURING", confirm_spread=True, rate=False,
                 drivers=None):
    """One group member: counterparty tagged to `group_id`, optionally with a deal + spread.

    `confirm_spread=False` leaves the spread posted but UNCONFIRMED, which is the state the
    consolidation's NO_CONFIRMED_SPREAD bucket is about — and which it must answer the same way
    whichever seat the member sits in (sibling or subject).

    `rate=True` rates the deal and confirms the rating, so the consolidation has an authoritative
    grade to be byte-identical against. Without it `authoritativeGrade` is null for every member and
    an "unchanged grade" assertion compares None to None.

    `drivers` posts a driver override on this member's OWN projection, so the consolidation's
    driverOverridesNotApplied disclosure has something to disclose."""
    cp = make_counterparty(f"GRP{suffix}{STAMP}", sector=sector)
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
                                 months=12)], confirm=confirm_spread)
    if rate:
        call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
        call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    if drivers:
        st, dv = call("POST", f"/risk/api/risk/{ref}/projection/drivers", {"drivers": drivers},
                      actor="analyst.user")
        must(st, dv, f"drivers {suffix}")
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
# THE CLASS TWIN. The same return statement passed Map.of() for the stocks one argument along, so
# every refusal reported "the balances are zero" (an empty object) beside a null stockAsOf. The rule
# was written for flowLines and applied only to flowLines.
check("stockLines is NULL on the same refusal, not {} — the rule is not flowLines-only",
      t_short["stockLines"] is None and t_short["stockAsOf"] is None,
      f"{t_short.get('stockLines')!r} as-at {t_short.get('stockAsOf')!r}")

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
check("mixed-currency refusal states stockLines null as well",
      t_mix["stockLines"] is None and t_mix["stockAsOf"] is None,
      f"{t_mix.get('stockLines')!r} as-at {t_mix.get('stockAsOf')!r}")

# (e) A STOCK reported in the window but not in its LATEST period. The flow twin of this (a flow
# missing from one period) has always produced a PARTIAL_LINE_COVERAGE row; the stock branch used to
# drop the key from both maps with NO refusal at all, so a reader could not tell a line that was
# considered and declined from one that was never reported. Ten lines apart in the same loop.
ttm_stock = ttm_deal("K", [period("H1-2025", STUB, months=6, drop=("TOTAL_ASSETS",)),
                           period("FY2024", PRIOR, months=12)])
st, t_stk = call("GET", f"/risk/api/risk/{ttm_stock}/projection/ttm")
t_stk = must(st, t_stk, "ttm stock-dropped")
stk_refusals = [r for r in t_stk["refusedLines"] if r["line"] == "TOTAL_ASSETS"]
check("a stock absent from the window's LATEST period is refused NOT_REPORTED_AS_AT_LATEST, not dropped",
      len(stk_refusals) == 1 and stk_refusals[0]["reason"] == "NOT_REPORTED_AS_AT_LATEST",
      str([r for r in t_stk["refusedLines"]]))
check("the refused stock is in NEITHER map (it is named, not silently zeroed)",
      "TOTAL_ASSETS" not in (t_stk.get("stockLines") or {})
      and "TOTAL_ASSETS" not in (t_stk.get("flowLines") or {}),
      f"{(t_stk.get('stockLines') or {}).get('TOTAL_ASSETS')}")
# The OTHER direction: a stock that IS reported as-at the latest period is still stated. Without
# this, "refuse the stock" could be satisfied by refusing every stock.
check("a stock reported as-at the latest period is still STATED on the same response",
      abs((t_stk.get("stockLines") or {}).get("NET_WORTH", 0) - 2.8e9 * 0.2) < 1.0
      and t_stk["stockAsOf"] == "H1-2025",
      f"{(t_stk.get('stockLines') or {}).get('NET_WORTH')} as-at {t_stk.get('stockAsOf')}")

# ADVISORY INVARIANT for the TTM window. Section 8 asserted the flag on nothing: TtmView carries
# `advisory` and no fixture here was rated, so there was no authoritative grade to be unchanged.
ttm_rated_cp = make_counterparty(f"TTMR{STAMP}")
ttm_rated = make_application(ttm_rated_cp)
post_spread(ttm_rated, [period("FY2024", FULL_YEAR, months=12)])
call("POST", f"/risk/api/risk/{ttm_rated}/rate", actor="analyst.user")
call("POST", f"/risk/api/risk/{ttm_rated}/rating/confirm", actor="credit.officer")
st, g_before = call("GET", f"/risk/api/risk/{ttm_rated}")
g_before = (must(st, g_before, "risk view before ttm").get("rating") or {}).get("finalGrade")
st, t_rated = call("GET", f"/risk/api/risk/{ttm_rated}/projection/ttm")
t_rated = must(st, t_rated, "ttm on a rated deal")
st, g_after = call("GET", f"/risk/api/risk/{ttm_rated}")
g_after = (must(st, g_after, "risk view after ttm").get("rating") or {}).get("finalGrade")
check("ADVISORY INVARIANT: the authoritative grade is byte-identical after the TTM window",
      g_before is not None and g_after == g_before and t_rated["advisory"] is True,
      f"{g_before} -> {g_after} (advisory={t_rated.get('advisory')})")
check("the TTM window states whether the spread it was assembled from is confirmed",
      t_rated["spreadConfirmed"] is True, str(t_rated.get("spreadConfirmed")))
# ... and the other direction: an UNCONFIRMED spread is stated as such and still computed, because
# the window restates one deal's own periods and aggregates nothing across entities.
ttm_unconf_cp = make_counterparty(f"TTMU{STAMP}")
ttm_unconf = make_application(ttm_unconf_cp)
post_spread(ttm_unconf, [period("FY2024", FULL_YEAR, months=12)], confirm=False)
st, t_unconf = call("GET", f"/risk/api/risk/{ttm_unconf}/projection/ttm")
t_unconf = must(st, t_unconf, "ttm on an unconfirmed spread")
check("an unconfirmed spread is NAMED on the window rather than refused or left to be inferred",
      t_unconf["spreadConfirmed"] is False and t_unconf["status"] == "COMPUTED"
      and any("NOT confirmed" in n for n in t_unconf["methodologyNotes"]),
      f"{t_unconf.get('spreadConfirmed')} / {t_unconf.get('status')}")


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

# (g) A delta authored as a QUOTED number. The parser does not coerce it (coercing a word to a
# number would be worse) but it used to DROP the key, leaving WORST with an empty deltas map that
# trips none of the gates above — they all iterate only the deltas that parsed. The measured result
# was HTTP 200 with a WORST grid and finalDscr equal to the base: a downside that flexes nothing,
# published under a downside label. Same defect class as (e), arriving by a mis-TYPED value rather
# than a wrong NAME, and it must get the same answer.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", {"revenue_growth": "-0.05"})]),
              "scenario template v6 (string-valued WORST delta)")
st, typed = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("a delta authored as a STRING -> 409 (not a WORST column identical to the base)",
      st == 409, f"{st} {json.dumps(typed)[:300]}")
check("the mis-typed-delta refusal names the offending key and the scenario",
      st == 409 and "revenue_growth" in json.dumps(typed) and "WORST" in json.dumps(typed),
      str(typed)[:300])

# (i) The CONTAINER mis-typed: a spreadsheet-bridge shape (an array of {driver, delta} rows) left the
# deltas map empty with nothing in unparsedDeltas, so it passed every gate exactly as (g) used to.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", [{"driver": "revenue_growth", "delta": -0.05}])]),
              "scenario template v6b (array-valued WORST deltas)")
st, arr = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
check("a deltas CONTAINER authored as an array -> 409 naming the scenario (not a base-identical WORST)",
      st == 409 and "WORST" in json.dumps(arr) and "deltas" in json.dumps(arr),
      f"{st} {json.dumps(arr)[:300]}")

# (h) THE OTHER DIRECTION, and the reason (g) is not just "refuse everything": the SAME delta
# authored as a JSON number is accepted and genuinely moves the grid. Without this pair, (g) would
# also pass if the endpoint simply 409'd every scenario set.
author_master("PROJECTION_TEMPLATE", scn_key,
              proj_template_payload(scn_key, SCN_SECTOR, scenarios=[
                  scenario_row("LIKELY", "Likely", {}),
                  scenario_row("BEST", "Best", {"revenue_growth": 0.06}),
                  scenario_row("WORST", "Worst", {"revenue_growth": -0.05})]),
              "scenario template v7 (same delta, authored as a number)")
st, numeric_ok = call("GET", f"/risk/api/risk/{scn_ref}/projection/scenarios")
numeric_ok = must(st, numeric_ok, "numeric WORST delta accepted")
n_by_code = {sc_row["code"]: sc_row for sc_row in numeric_ok["scenarios"]}
check("the SAME delta authored as a number is accepted, and lands in the deltas map",
      abs(n_by_code["WORST"]["deltas"]["revenue_growth"] + 0.05) < 1e-9,
      str(n_by_code["WORST"].get("deltas")))
check("the accepted WORST actually MOVES the grid away from LIKELY (the flex is not a no-op)",
      len(n_by_code["WORST"]["years"]) >= 1
      and n_by_code["WORST"]["finalDscr"] < n_by_code["LIKELY"]["finalDscr"]
      and n_by_code["WORST"]["years"][-1]["values"]["REVENUE"]
      < n_by_code["LIKELY"]["years"][-1]["values"]["REVENUE"],
      f"W={n_by_code['WORST'].get('finalDscr')} L={n_by_code['LIKELY'].get('finalDscr')}")


# ==================================================================== R2-A: consolidation
print("\n== 11. Group consolidation: summed money lines, RE-DERIVED ratios, named for what it is ==")
st, grp = call("POST", "/counterparty/api/initiation/groups",
               {"name": f"Projection Group {STAMP}", "groupRmId": "rm.group", "country": "IN",
                "multiCountry": False}, actor="rm.user")
grp = must(st, grp, "group")
# The SUBJECT is RATED. Without a rating `authoritativeGrade` is null for every member and the
# advisory assertion at the end of this section compares None to None. (Rating writes no projection
# figure, so every numeric assertion below is unaffected — this group stays uniform on purpose; the
# driver-override case needs its own group, section 11b, because it deliberately makes "sum of
# member grids" and "sum of subject-driver grids" different numbers.)
sub_cp, sub_ref = group_member("SUB", grp["id"], revenue_factor=1.0, rate=True)
sib1_cp, sib1_ref = group_member("SIB1", grp["id"], revenue_factor=0.5)
sib2_cp, sib2_ref = group_member("SIB2", grp["id"], revenue_factor=0.25)
st, sub_before = call("GET", f"/risk/api/risk/{sub_ref}")
grade_before_cons = (must(st, sub_before,
                          "subject risk view before consolidation").get("rating") or {}).get("finalGrade")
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
# THE WHOLE PARTITION, not a membership test. `"DSCR" in rederivedLines and "REVENUE" in
# summedLines` passed identically on a hardcoded `Set.of("DSCR")` — and on every numeric assertion
# in this section too, because the shipped template's lines are linear in the summed inputs and all
# three fixture members are uniform scalings of one base. Pinning the full partition of proj-corp-v1
# is what a hand-maintained ratio list cannot reproduce.
#
# REBASED for the seed rule (MAJORS U4). A line is summed iff its declared seed — seedFrom, else its
# key — is a canonical-chart money line. proj-corp-v1's EBITDA/TAX/PAT/CAPEX/CFO/DEBT_SERVICE all
# key or seed onto canonical lines, so they are now SUMMED (each entity's own tax, its own debt
# service — no group relief). INTEREST declares no seed and its key is not canonical, so it is
# re-derived; its formula is linear in DEBT, so that equals the member sum (asserted below). DSCR is
# a ratio and stays re-derived. Section 11e is the fixture where the two rules give different numbers.
check("the money/ratio split is the FULL partition of the template's lines, read from the seeds",
      set(cons["summedLines"]) == {"REVENUE", "EBITDA", "DEBT", "TAX", "PAT", "CAPEX", "CFO",
                                   "DEBT_SERVICE"}
      and set(cons["rederivedLines"]) == {"INTEREST", "DSCR"},
      f"summed={sorted(cons.get('summedLines') or [])} "
      f"rederived={sorted(cons.get('rederivedLines') or [])}")
sum_int = sum(g[0]["values"]["INTEREST"] for g in member_grids)
check("the undeclared INTEREST line is re-derived, and being linear in DEBT it equals the member sum",
      sum_int > 0 and abs(y1["INTEREST"] - sum_int) < 1.0,
      f"consolidated {y1.get('INTEREST')} vs member sum {sum_int}")
rederived_note = [n for n in cons["methodologyNotes"] if n.startswith("Evaluated ONCE")]
check("every re-derived line is NAMED in methodologyNotes with the one-field remedy (seedFrom)",
      len(rederived_note) == 1 and "INTEREST" in rederived_note[0] and "DSCR" in rederived_note[0]
      and "seedFrom" in rederived_note[0],
      str(rederived_note))
check("every template line is classified exactly once (no line falls through either list)",
      len(cons["summedLines"]) + len(cons["rederivedLines"]) == 10
      and not (set(cons["summedLines"]) & set(cons["rederivedLines"])),
      f"{len(cons.get('summedLines') or [])} + {len(cons.get('rederivedLines') or [])}")
check("the consolidation NAMES the one driver set it applied, and returns it in full",
      cons["driverBasis"] == "OBLIGOR_EFFECTIVE_DRIVERS"
      and abs(cons["appliedDrivers"]["revenue_growth"] - 0.10) < 1e-9,
      f"{cons.get('driverBasis')} / {cons.get('appliedDrivers', {}).get('revenue_growth')}")

# ADVISORY INVARIANT, read rather than asserted of itself. `advisory` and `gradeUnchanged` are
# hardcoded `true` arguments in the service's own constructor — asserting those alone is asking the
# service to vouch for its own innocence. The subject is rated, so there is a real grade to compare,
# and `authoritativeGrade` must BE that grade rather than the null an unrated fixture reported.
st, sub_after = call("GET", f"/risk/api/risk/{sub_ref}")
sub_after = must(st, sub_after, "subject risk view after consolidation")
grade_after_cons = (sub_after.get("rating") or {}).get("finalGrade")
check("ADVISORY INVARIANT: the subject's authoritative grade is byte-identical after consolidation",
      grade_before_cons is not None
      and grade_after_cons == grade_before_cons
      and cons["authoritativeGrade"] == grade_before_cons,
      f"{grade_before_cons} -> {grade_after_cons} "
      f"(reported {cons.get('authoritativeGrade')})")
check("consolidation declares itself advisory and the grade preserved",
      cons["advisory"] is True and cons["gradeUnchanged"] is True,
      f"{cons.get('advisory')} / {cons.get('gradeUnchanged')}")


print("\n== 11b. A ratio authored over prev_ lines is RE-DERIVED, not summed ==")
# THE BLOCKER THIS SECTION EXISTS FOR. The projection grammar defines THREE inter-line reference
# forms — <LINE>, prev_<LINE> and base_<LINE> (ProjectionTemplateClient's javadoc; config's
# TemplateFormulaValidator admits all three into the legal namespace). The consolidation's
# money/ratio split intersected the formula's RAW identifiers with the BARE line keys, so it read
# only ONE of them: `prev_CFO / prev_DEBT_SERVICE` matched no line, was classified a money line, and
# was SUMMED across members — three members at DSCR 2.57 consolidating to 7.71, the precise
# arithmetic the split exists to forbid.
#
# It is worse than an oversight: config-service's authoring gate STEERS authors into the blind form.
# A line that references a same-year line declared after it is told to "move it above, or reference
# 'prev_<ref>' for the prior year". This fixture authors exactly what that advice produces — the
# ratio declared FIRST, referencing prev_ of lines declared after it — which also round-trips the
# shape through config's maker-checker. Neither the shipped template nor section 11's fixture uses
# it, which is why a green 7663-assertion gate could not see this.
LAG_SECTOR = f"PRJLAG{STAMP}"
lag_key = f"proj-lag-{STAMP}"
# Four ratio shapes, one template — one per branch of the split:
#   LAGGED_DSCR    prev_<LINE>  (the blocker; the form config's error message recommends)
#   BASE_MARGIN    base_<LINE>  (the second form the raw-identifier intersection missed)
#   MARGIN_ASSUMED no line reference at all — a line whose value IS a driver, which summed to three
#                  times the margin because "references no line" read as "is a money line"
#   DSCR           <LINE>       (the one form that already worked — the control)
# All three are declared ABOVE the lines they reference, which is legal for prev_/base_ and is
# exactly the shape config's authoring gate tells an author to reach for.
LAG_LINES = (
    {"key": "LAGGED_DSCR", "label": "Lagged DSCR (prior year)",
     "formula": "prev_EBITDA / prev_DEBT_SERVICE"},
    {"key": "BASE_MARGIN", "label": "Base-year EBITDA margin",
     "formula": "base_EBITDA / base_REVENUE"},
    {"key": "MARGIN_ASSUMED", "label": "Assumed margin (driver only)",
     "formula": "ebitda_margin"},
)
author_master("PROJECTION_TEMPLATE", lag_key,
              proj_template_payload(lag_key, LAG_SECTOR, lead_lines=LAG_LINES),
              "prev_/base_/driver-only ratio template")
st, lag_grp = call("POST", "/counterparty/api/initiation/groups",
                   {"name": f"Projection Group LAG {STAMP}", "groupRmId": "rm.group",
                    "country": "IN", "multiCountry": False}, actor="rm.user")
lag_grp = must(st, lag_grp, "group LAG")
lag_sub_cp, lag_sub = group_member("LAGS", lag_grp["id"], revenue_factor=1.0, sector=LAG_SECTOR)
lag_s1_cp, lag_s1 = group_member("LAGA", lag_grp["id"], revenue_factor=0.5, sector=LAG_SECTOR)
lag_s2_cp, lag_s2 = group_member("LAGB", lag_grp["id"], revenue_factor=0.25, sector=LAG_SECTOR)
st, lag_cons = call("GET", f"/risk/api/risk/{lag_sub}/projection/consolidated")
lag_cons = must(st, lag_cons, "consolidated over the prev_-ratio template")
check("the per-run prev_-ratio template is the one that resolved",
      lag_cons["templateKey"] == lag_key and lag_cons["includedCount"] == 3,
      f"{lag_cons.get('templateKey')} inc={lag_cons.get('includedCount')}")
check("a ratio authored over prev_ lines is classified RE-DERIVED",
      "LAGGED_DSCR" in lag_cons["rederivedLines"]
      and "LAGGED_DSCR" not in lag_cons["summedLines"],
      f"summed={sorted(lag_cons.get('summedLines') or [])} "
      f"rederived={sorted(lag_cons.get('rederivedLines') or [])}")
# REBASED for the seed rule: EBITDA (seedFrom EBITDA) and DEBT_SERVICE (a canonical key) are money
# and SUM; the three ratio shapes and DSCR declare no canonical seed, whatever reference form they
# are written in, and are re-derived.
check("the whole partition is read from the seeds, and no ratio form sums",
      set(lag_cons["summedLines"]) == {"REVENUE", "EBITDA", "DEBT", "DEBT_SERVICE"}
      and set(lag_cons["rederivedLines"]) == {"LAGGED_DSCR", "BASE_MARGIN", "MARGIN_ASSUMED",
                                              "DSCR"},
      f"summed={sorted(lag_cons.get('summedLines') or [])} "
      f"rederived={sorted(lag_cons.get('rederivedLines') or [])}")

lag_member_grids = []
for mref in (lag_sub, lag_s1, lag_s2):
    st, mv = call("GET", f"/risk/api/risk/{mref}/projection")
    lag_member_grids.append(must(st, mv, f"member projection {mref}")["years"])
lag_y1 = lag_cons["years"][0]["values"]
lag_member_ratio = lag_member_grids[0][0]["values"]["LAGGED_DSCR"]
lag_summed = sum(g[0]["values"]["LAGGED_DSCR"] for g in lag_member_grids)
# All three members are uniform scalings of one base, so the prior-year ratio is the SAME number for
# each of them — which makes the summed answer exactly 3x the right one and the two impossible to
# confuse. Guarded on a non-zero member ratio: a zero would make both comparisons trivial.
check("the fixture's prior-year ratio is a real non-zero figure in each member's own grid",
      lag_member_ratio > 0.5 and len(lag_member_grids) == 3,
      f"member LAGGED_DSCR={lag_member_ratio}")
check("THE BLOCKER: the prev_ ratio is NOT summed across members (2.57 x 3 is not 2.57)",
      abs(lag_y1["LAGGED_DSCR"] - lag_summed) > 0.5,
      f"consolidated {lag_y1.get('LAGGED_DSCR')} vs summed {lag_summed}")
check("the prev_ ratio is RE-DERIVED from the consolidated base (same value as each member's)",
      abs(lag_y1["LAGGED_DSCR"] - lag_member_ratio) < 0.02,
      f"consolidated {lag_y1.get('LAGGED_DSCR')} vs member {lag_member_ratio}")
# Guarded against a zero denominator so a bad fixture reports a FAIL rather than a traceback that
# takes the rest of the suite with it.
lag_base_ds = lag_cons["baseYear"].get("DEBT_SERVICE") or 0.0
check("re-deriving it reproduces the template's own formula on the consolidated base",
      lag_base_ds > 0
      and abs(lag_y1["LAGGED_DSCR"] - lag_cons["baseYear"]["EBITDA"] / lag_base_ds) < 0.02,
      f"{lag_y1.get('LAGGED_DSCR')} vs {lag_cons['baseYear'].get('EBITDA')}/{lag_base_ds}")
# The base_ form and the driver-only line, each with its own 3x discriminator. Both ratios are
# identical across the three uniformly-scaled members, so summing them is unmistakable.
lag_base_margin = lag_member_grids[0][0]["values"]["BASE_MARGIN"]
lag_assumed = lag_member_grids[0][0]["values"]["MARGIN_ASSUMED"]
check("a ratio authored over base_ lines is RE-DERIVED, not summed",
      lag_base_margin > 0.01
      and abs(lag_y1["BASE_MARGIN"] - lag_base_margin) < 0.01
      and abs(lag_y1["BASE_MARGIN"]
              - sum(g[0]["values"]["BASE_MARGIN"] for g in lag_member_grids)) > 0.1,
      f"consolidated {lag_y1.get('BASE_MARGIN')} vs member {lag_base_margin} vs summed "
      f"{sum(g[0]['values']['BASE_MARGIN'] for g in lag_member_grids)}")
check("a line whose value IS a driver is RE-DERIVED, not summed to three times the margin",
      lag_assumed > 0.01
      and abs(lag_y1["MARGIN_ASSUMED"] - lag_assumed) < 0.01
      and abs(lag_y1["MARGIN_ASSUMED"]
              - sum(g[0]["values"]["MARGIN_ASSUMED"] for g in lag_member_grids)) > 0.1,
      f"consolidated {lag_y1.get('MARGIN_ASSUMED')} vs member {lag_assumed}")

# THE OTHER DIRECTION. Re-deriving every ratio form must not turn every line into a re-derived one:
# the money lines still SUM, and a bare same-year ratio is still re-derived as it always was.
lag_rev_summed = sum(g[0]["values"]["REVENUE"] for g in lag_member_grids)
check("money lines still SUM beside the re-derived ratios (it is not 're-derive everything')",
      abs(lag_y1["REVENUE"] - lag_rev_summed) < 1.0,
      f"{lag_y1.get('REVENUE')} vs {lag_rev_summed}")
lag_y1_ds = lag_y1.get("DEBT_SERVICE") or 0.0
check("a bare same-year ratio on the same template is still re-derived, not summed",
      lag_y1_ds > 0
      and abs(lag_y1["DSCR"] - sum(g[0]["values"]["DSCR"] for g in lag_member_grids)) > 0.5
      and abs(lag_y1["DSCR"] - lag_y1["EBITDA"] / lag_y1_ds) < 0.02,
      f"{lag_y1.get('DSCR')} vs {lag_y1.get('EBITDA')}/{lag_y1_ds}")


print("\n== 11d. An intensive BASE is never summed across members ==")
# The year loop sums only money lines, but the base year used to sum EVERY line's base actual. A line
# seeded from a spread cell outside the canonical money chart (a utilisation %, inventory days) was
# then published — and read through prev_/base_ — at N times its value. Two shapes, two answers:
# consumed by a formula -> refuse and name the line; not consumed -> left out of the base year.
def intensive_group(tag, sector, lines):
    key = f"proj-int{tag.lower()}-{STAMP}"
    author_master("PROJECTION_TEMPLATE", key, proj_template_payload(key, sector, lead_lines=lines),
                  f"intensive-seed template {tag}")
    st, grp = call("POST", "/counterparty/api/initiation/groups",
                   {"name": f"Projection Group INT{tag} {STAMP}", "groupRmId": "rm.group",
                    "country": "IN", "multiCountry": False}, actor="rm.user")
    grp = must(st, grp, f"group INT{tag}")
    refs = []
    for i, factor in enumerate((1.0, 0.5)):
        cp = make_counterparty(f"INT{tag}{i}{STAMP}", sector=sector)
        must(*call("POST", f"/counterparty/api/initiation/counterparties/{cp['id']}/group/{grp['id']}",
                   actor="rm.user"), f"tag INT{tag}{i}")
        ref = make_application(cp)
        vals = dict(scaled(FULL_YEAR, factor))
        vals["UTIL_PCT"] = 0.8           # the same intensive figure for every member
        post_spread(ref, [period("FY2024", vals, months=12)])
        refs.append(ref)
    return refs


ic_refs = intensive_group("C", f"PRJINTC{STAMP}",
                          ({"key": "UTIL", "label": "Utilisation", "formula": "prev_UTIL",
                            "seedFrom": "UTIL_PCT"},))
st, ci = call("GET", f"/origination/api/applications/{ic_refs[0]}/credit-inputs")
ci = must(st, ci, "credit inputs of an intensive-seed member")
check("non-vacuity: the member's spread really carries the intensive cell the template seeds from",
      abs((ci.get("latestFinancials") or {}).get("UTIL_PCT", 0) - 0.8) < 1e-9,
      str((ci.get("latestFinancials") or {}).get("UTIL_PCT")))
st, solo_ic = call("GET", f"/risk/api/risk/{ic_refs[0]}/projection")
solo_ic = must(st, solo_ic, "the member's own solo projection")
check("...and the member's own projection reads it at its value (0.8, not summed)",
      abs(solo_ic["baseYear"].get("UTIL", 0) - 0.8) < 1e-9, str(solo_ic["baseYear"].get("UTIL")))
st, r = call("GET", f"/risk/api/risk/{ic_refs[0]}/projection/consolidated")
check("a consumed intensive base across 2 members -> 409 UNCLASSIFIED_LINE naming the line",
      st == 409 and "UNCLASSIFIED_LINE" in str(r) and "'UTIL'" in str(r) and "UTIL_PCT" in str(r),
      f"{st} {str(r)[:300]}")

iu_refs = intensive_group("U", f"PRJINTU{STAMP}",
                          ({"key": "UTIL", "label": "Utilisation", "formula": "0.8",
                            "seedFrom": "UTIL_PCT"},))
st, iu = call("GET", f"/risk/api/risk/{iu_refs[0]}/projection/consolidated")
iu = must(st, iu, "consolidation where the intensive base is NOT consumed")
check("BOTH DIRECTIONS: an unconsumed intensive base consolidates (200) — it is left OUT of the base"
      " year rather than published at 2x",
      "UTIL" not in iu["baseYear"] and abs(iu["baseYear"].get("REVENUE", 0) - 7.5e9) < 1.0,
      f"UTIL={iu['baseYear'].get('UTIL')} REVENUE={iu['baseYear'].get('REVENUE')}")
check("...the omission is said out loud in the methodology notes",
      any("UTIL" in n and "NOT published" in n for n in iu.get("methodologyNotes") or []),
      str([n for n in iu.get("methodologyNotes") or [] if "UTIL" in n]))
check("...and the line is RE-DERIVED in every year (0.8), never summed (1.6)",
      all(abs(y["values"].get("UTIL", 0) - 0.8) < 1e-9 for y in iu["years"])
      and "UTIL" in iu.get("rederivedLines", []),
      str([y["values"].get("UTIL") for y in iu["years"]]))


print("\n== 11c. Whose driver assumptions the consolidated years use, said out loud ==")
# One driver set is applied to every member, because a re-derived ratio cannot be evaluated against
# three different sets. That is defensible; the silence was not. A sibling whose analyst overrode a
# driver had their case discarded with no field on the response that would let a reader notice, and
# the consolidated grid then disagreed with that member's own projection screen.
DRV_SECTOR = f"PRJDRV{STAMP}"
drv_key = f"proj-drv-{STAMP}"
author_master("PROJECTION_TEMPLATE", drv_key, proj_template_payload(drv_key, DRV_SECTOR),
              "driver-disclosure template")
st, drv_grp = call("POST", "/counterparty/api/initiation/groups",
                   {"name": f"Projection Group DRV {STAMP}", "groupRmId": "rm.group",
                    "country": "IN", "multiCountry": False}, actor="rm.user")
drv_grp = must(st, drv_grp, "group DRV")
drv_sub_cp, drv_sub = group_member("DRVS", drv_grp["id"], revenue_factor=1.0, sector=DRV_SECTOR)
drv_s1_cp, drv_s1 = group_member("DRVA", drv_grp["id"], revenue_factor=0.5, sector=DRV_SECTOR,
                                 drivers={"revenue_growth": 0.22})
drv_s2_cp, drv_s2 = group_member("DRVB", drv_grp["id"], revenue_factor=0.25, sector=DRV_SECTOR)
st, drv_cons = call("GET", f"/risk/api/risk/{drv_sub}/projection/consolidated")
drv_cons = must(st, drv_cons, "consolidated with a sibling override")
drv_by_ref = {m["counterpartyRef"]: m for m in drv_cons["included"]}
check("all three members are included, so the disclosure is about included members",
      drv_cons["includedCount"] == 3 and len(drv_by_ref) == 3,
      f"inc={drv_cons.get('includedCount')}")
check("a sibling whose analyst assumed something else has it DISCLOSED, not silently replaced",
      "revenue_growth" in (drv_by_ref[drv_s1_cp["reference"]]["driverOverridesNotApplied"] or []),
      str(drv_by_ref.get(drv_s1_cp["reference"], {}).get("driverOverridesNotApplied")))
check("a member whose assumptions ARE the applied set discloses nothing (it reads the member, "
      "not a constant)",
      drv_by_ref[drv_sub_cp["reference"]]["driverOverridesNotApplied"] == []
      and drv_by_ref[drv_s2_cp["reference"]]["driverOverridesNotApplied"] == [],
      f"subject={drv_by_ref.get(drv_sub_cp['reference'], {}).get('driverOverridesNotApplied')} "
      f"sib2={drv_by_ref.get(drv_s2_cp['reference'], {}).get('driverOverridesNotApplied')}")
check("the applied driver set is the OBLIGOR's, named and returned",
      drv_cons["driverBasis"] == "OBLIGOR_EFFECTIVE_DRIVERS"
      and abs(drv_cons["appliedDrivers"]["revenue_growth"] - 0.08) < 1e-9,
      f"{drv_cons.get('driverBasis')} / {drv_cons.get('appliedDrivers', {}).get('revenue_growth')}")
check("a methodologyNote states that ONE driver set was applied and where the difference is named",
      any("driverBasis" in n for n in drv_cons["methodologyNotes"])
      and any("driverOverridesNotApplied" in n for n in drv_cons["methodologyNotes"]),
      str(drv_cons.get("methodologyNotes")))
# WHICH DEFINITION IS LIVE, pinned numerically. With a sibling override the two candidate meanings
# of "consolidated revenue" are different numbers, so this is the assertion a uniform-member fixture
# could not make.
drv_own_sum = 0.0
for mref in (drv_sub, drv_s1, drv_s2):
    st, mv = call("GET", f"/risk/api/risk/{mref}/projection")
    drv_own_sum += must(st, mv, f"member projection {mref}")["years"][0]["values"]["REVENUE"]
drv_y1 = drv_cons["years"][0]["values"]
drv_applied = (drv_cons["baseYear"]["REVENUE"]
               * (1 + drv_cons["appliedDrivers"]["revenue_growth"]))
check("the consolidated money line is the members' bases projected on the APPLIED drivers",
      abs(drv_y1["REVENUE"] - drv_applied) < 1.0,
      f"{drv_y1.get('REVENUE')} vs {drv_applied}")
check("and it is NOT the sum of the members' own grids — the difference the disclosure is about",
      drv_own_sum > 0 and abs(drv_y1["REVENUE"] - drv_own_sum) > 1.0,
      f"consolidated {drv_y1.get('REVENUE')} vs sum of member grids {drv_own_sum}")


print("\n== 11e. MAJORS U4: a money line SUMS by its declared seed, whatever its formula ==")
# THE DISCRIMINATING FIXTURE THE SUMMING BRANCH NEVER HAD. Every fixture above is a uniform scaling
# of one base with formulas linear in what they read, so "sum the members" and "re-derive on the
# aggregate" are the same number and no assertion could tell the rules apart. Here they differ:
#
#   INTEREST        = MAX(prev_DEBT * interest_rate, min_interest), seedFrom INTEREST_EXPENSE
#                     member debt 1.7e9 / 0.85e9 / 0.425e9, rate 0.09, floor 1.0e8
#                     -> members pay 153e6 + 100e6 + 100e6 = 353e6 (the floor binds for two)
#                     -> re-derived on the aggregate: MAX(2.975e9 * 0.09, 1e8) = 267.75e6
#                     The old shape rule re-derived it (it references another line): interest
#                     understated by 85e6, debt service understated, DSCR OVERSTATED.
#   ARRANGEMENT_FEE = MAX(prev_DEBT * fee_rate, fee_floor), NO seedFrom, non-canonical key
#                     -> undeclared, so re-derived (29.75e6, not the member sum 37e6) and NAMED in
#                     methodologyNotes with the remedy — the disclosed limit of the grammar.
#   DEBT_SERVICE    = INTEREST + prev_DEBT * amortisation_pct (canonical key) -> summed
#   DSCR            = EBITDA / DEBT_SERVICE -> a ratio, re-derived, never summed.
FLR_SECTOR = f"PRJFLR{STAMP}"
flr_key = f"proj-flr-{STAMP}"
FLR_RATE, FLR_FLOOR, FEE_RATE, FEE_FLOOR, AMORT = 0.09, 1.0e8, 0.01, 1.0e7, 0.15
author_master("PROJECTION_TEMPLATE", flr_key, {
    "templateKey": flr_key, "displayName": f"11e floored-interest template {flr_key}",
    "selector": {"sector": FLR_SECTOR}, "horizonYears": 3,
    "drivers": [
        {"key": "revenue_growth", "label": "Growth", "defaultValue": 0.08},
        {"key": "ebitda_margin", "label": "EBITDA margin", "defaultValue": 0.18},
        {"key": "amortisation_pct", "label": "Amortisation", "defaultValue": AMORT},
        {"key": "interest_rate", "label": "Interest rate", "defaultValue": FLR_RATE},
        {"key": "min_interest", "label": "Minimum interest (floor)", "defaultValue": FLR_FLOOR},
        {"key": "fee_rate", "label": "Arrangement fee rate", "defaultValue": FEE_RATE},
        {"key": "fee_floor", "label": "Arrangement fee floor", "defaultValue": FEE_FLOOR},
    ],
    "lines": [
        {"key": "REVENUE", "label": "Revenue", "formula": "prev_REVENUE * (1 + revenue_growth)",
         "seedFrom": "REVENUE"},
        {"key": "EBITDA", "label": "EBITDA", "formula": "REVENUE * ebitda_margin",
         "seedFrom": "EBITDA"},
        {"key": "DEBT", "label": "Debt", "formula": "prev_DEBT * (1 - amortisation_pct)",
         "seedFrom": "TOTAL_DEBT"},
        {"key": "INTEREST", "label": "Interest (floored)",
         "formula": "MAX(prev_DEBT * interest_rate, min_interest)", "seedFrom": "INTEREST_EXPENSE"},
        {"key": "ARRANGEMENT_FEE", "label": "Arrangement fee (floored, undeclared)",
         "formula": "MAX(prev_DEBT * fee_rate, fee_floor)"},
        {"key": "DEBT_SERVICE", "label": "Debt service",
         "formula": "INTEREST + prev_DEBT * amortisation_pct"},
        {"key": "DSCR", "label": "DSCR", "formula": "EBITDA / DEBT_SERVICE"},
    ],
}, "floored-interest template")
st, flr_grp = call("POST", "/counterparty/api/initiation/groups",
                   {"name": f"Projection Group FLR {STAMP}", "groupRmId": "rm.group",
                    "country": "IN", "multiCountry": False}, actor="rm.user")
flr_grp = must(st, flr_grp, "group FLR")
flr_sub_cp, flr_sub = group_member("FLRS", flr_grp["id"], revenue_factor=1.0, sector=FLR_SECTOR,
                                   rate=True)
flr_s1_cp, flr_s1 = group_member("FLRA", flr_grp["id"], revenue_factor=0.5, sector=FLR_SECTOR)
flr_s2_cp, flr_s2 = group_member("FLRB", flr_grp["id"], revenue_factor=0.25, sector=FLR_SECTOR)
# The subject is rated (group_member rate=True), then capital and pricing are run, so the invariant
# below compares a real grade, PD, LGD, rate and RAROC — not two nulls.
# Not must(): a failure here is reported by the non-vacuity check below rather than aborting the
# sections after this one.
st_cap, _ = call("POST", f"/risk/api/risk/{flr_sub}/capital", actor="credit.ops")
st_prc, _ = call("POST", f"/risk/api/risk/{flr_sub}/pricing", actor="rm.user")


def risk_of_record(ref):
    """The authoritative rating and pricing of record, read from GET /risk/api/risk/{ref} (the
    summary endpoint — there is no /summary sub-path). Returns (status, rating, pricing)."""
    st_, body = call("GET", f"/risk/api/risk/{ref}")
    body = body if isinstance(body, dict) else {}
    return st_, body.get("rating"), body.get("pricing")


st_b, rat_b, pr_b = risk_of_record(flr_sub)
check("non-vacuity: the subject has a rating AND a pricing of record before the consolidation",
      st_b == 200 and rat_b is not None and pr_b is not None
      and rat_b.get("finalGrade") is not None and pr_b.get("recommendedRate") is not None,
      f"HTTP {st_b} rating={bool(rat_b)} pricing={bool(pr_b)} (capital {st_cap}, pricing {st_prc})")
st, flr = call("GET", f"/risk/api/risk/{flr_sub}/projection/consolidated")
flr = must(st, flr, "consolidated over the floored-interest template")
check("the per-run floored template resolved and all three members are included",
      flr["templateKey"] == flr_key and flr["includedCount"] == 3,
      f"{flr.get('templateKey')} inc={flr.get('includedCount')}")
check("the partition: canonical-seeded lines SUM (INTEREST included); the undeclared fee and the "
      "ratio are re-derived",
      set(flr["summedLines"]) == {"REVENUE", "EBITDA", "DEBT", "INTEREST", "DEBT_SERVICE"}
      and set(flr["rederivedLines"]) == {"ARRANGEMENT_FEE", "DSCR"},
      f"summed={sorted(flr.get('summedLines') or [])} "
      f"rederived={sorted(flr.get('rederivedLines') or [])}")

flr_grids = []
for mref in (flr_sub, flr_s1, flr_s2):
    st, mv = call("GET", f"/risk/api/risk/{mref}/projection")
    flr_grids.append(must(st, mv, f"member projection {mref}")["years"])
fy1 = flr["years"][0]["values"]
cons_base_debt = flr["baseYear"].get("DEBT") or 0.0
int_member_sum = sum(g[0]["values"]["INTEREST"] for g in flr_grids)
int_rederived = max(cons_base_debt * FLR_RATE, FLR_FLOOR)
# Non-vacuity: the floor really binds for some members and not others, so the two candidate answers
# are far apart. Without this the assertion below could pass on a fixture where they coincide.
floored = [g[0]["values"]["INTEREST"] for g in flr_grids]
check("non-vacuity: the floor binds for two members and not the third, so member sum != re-derived",
      cons_base_debt > 0
      and floored[0] > FLR_FLOOR + 1.0
      and sum(1 for v in floored if abs(v - FLR_FLOOR) < 1.0) == 2
      and abs(int_member_sum - int_rederived) > 1e7,
      f"members={floored} sum={int_member_sum} re-derived-on-aggregate={int_rederived}")
check("THE FIX: the floored money line is the SUM of the members' own interest",
      abs(fy1["INTEREST"] - int_member_sum) < 1.0,
      f"consolidated {fy1.get('INTEREST')} vs member sum {int_member_sum}")
check("...and NOT the aggregate re-derivation the shape rule produced (understated interest)",
      abs(fy1["INTEREST"] - int_rederived) > 1e7,
      f"consolidated {fy1.get('INTEREST')} vs re-derived {int_rederived}")
ds_member_sum = sum(g[0]["values"]["DEBT_SERVICE"] for g in flr_grids)
check("debt service is the members' own debt service added up (it carries the floored interest)",
      abs(fy1["DEBT_SERVICE"] - ds_member_sum) < 1.0,
      f"consolidated {fy1.get('DEBT_SERVICE')} vs member sum {ds_member_sum}")
# Every projected year, not only year 1: the summed branch must hold through the recurrence.
check("the floored line is the member sum in EVERY projected year",
      all(abs(flr["years"][i]["values"]["INTEREST"]
              - sum(g[i]["values"]["INTEREST"] for g in flr_grids)) < 1.0
          for i in range(len(flr["years"]))),
      str([y["values"].get("INTEREST") for y in flr["years"]]))

fee_member_sum = sum(g[0]["values"]["ARRANGEMENT_FEE"] for g in flr_grids)
fee_rederived = max(cons_base_debt * FEE_RATE, FEE_FLOOR)
check("an UNDECLARED money line is re-derived on the aggregate (the disclosed limit), not summed",
      abs(fy1["ARRANGEMENT_FEE"] - fee_rederived) < 1.0
      and abs(fy1["ARRANGEMENT_FEE"] - fee_member_sum) > 1e6,
      f"consolidated {fy1.get('ARRANGEMENT_FEE')} vs re-derived {fee_rederived} "
      f"vs member sum {fee_member_sum}")
flr_note = [n for n in flr["methodologyNotes"] if n.startswith("Evaluated ONCE")]
check("...and it is NAMED in methodologyNotes, with the remedy (declare seedFrom), the summed "
      "INTEREST is not",
      len(flr_note) == 1 and "ARRANGEMENT_FEE" in flr_note[0] and "seedFrom" in flr_note[0]
      and "INTEREST" not in flr_note[0],
      str(flr_note))
# The prev_ money-line major: the undeclared floored fee is still evaluated once on the aggregate (the
# grammar cannot tell it from a ratio), but the figure now carries its basis ON THE LINE — re-derived, the
# prev_ input it read, and the members' own values added up beside it, flagged where they differ. On the
# old code there was no lineBasis at all, only the collective note.
lb = flr.get("lineBasis") or {}
fee_lb = lb.get("ARRANGEMENT_FEE") or {}
check("lineBasis marks the undeclared fee REDERIVED_ON_AGGREGATE, reading prev_DEBT, with its own formula",
      fee_lb.get("basis") == "REDERIVED_ON_AGGREGATE" and "prev_DEBT" in (fee_lb.get("reads") or [])
      and fee_lb.get("formula") == "MAX(prev_DEBT * fee_rate, fee_floor)" and fee_lb.get("seed") == "ARRANGEMENT_FEE",
      str(fee_lb))
fee_sums = fee_lb.get("memberSumIfMoney") or []
check("...and quotes the members' own fee added up, every year (year 1 = the member sum), flagged as departing",
      len(fee_sums) == len(flr["years"]) and abs(fee_sums[0] - fee_member_sum) < 1.0
      and all(abs(fee_sums[i] - sum(g[i]["values"]["ARRANGEMENT_FEE"] for g in flr_grids)) < 1.0
              for i in range(len(flr["years"])))
      and fee_lb.get("differsFromMemberSum") is True,
      f"{fee_sums} vs member sum {fee_member_sum} differs={fee_lb.get('differsFromMemberSum')}")
check("lineBasis marks the floored INTEREST SUMMED (seed INTEREST_EXPENSE), with no member-sum column",
      (lb.get("INTEREST") or {}).get("basis") == "SUMMED" and (lb.get("INTEREST") or {}).get("seed") == "INTEREST_EXPENSE"
      and (lb.get("INTEREST") or {}).get("memberSumIfMoney") is None,
      str(lb.get("INTEREST")))
check("lineBasis covers every line exactly once, in the published partition",
      set(lb) == set(flr["summedLines"]) | set(flr["rederivedLines"])
      and all((lb[k] or {}).get("basis") == "SUMMED" for k in flr["summedLines"])
      and all((lb[k] or {}).get("basis") == "REDERIVED_ON_AGGREGATE" for k in flr["rederivedLines"]),
      str({k: (v or {}).get("basis") for k, v in lb.items()}))
dep_note = [n for n in flr["methodologyNotes"] if n.startswith("Re-derived on the aggregate and NOT equal")]
check("...and a note names the re-derived lines whose figure departs from the members' own sum (the fee)",
      len(dep_note) == 1 and "ARRANGEMENT_FEE" in dep_note[0] and "INTEREST" not in dep_note[0]
      and "memberSumIfMoney" in dep_note[0], str(dep_note))

flr_dscr_sum = sum(g[0]["values"]["DSCR"] for g in flr_grids)
fy1_ds = fy1.get("DEBT_SERVICE") or 0.0
check("a RATIO is still re-derived (DSCR not summed): EBITDA / DEBT_SERVICE on the consolidated grid",
      fy1_ds > 0
      and abs(fy1["DSCR"] - fy1["EBITDA"] / fy1_ds) < 0.02
      and abs(fy1["DSCR"] - flr_dscr_sum) > 0.5,
      f"DSCR {fy1.get('DSCR')} vs {fy1.get('EBITDA')}/{fy1_ds} vs summed {flr_dscr_sum}")

# ADVISORY INVARIANT: the consolidation writes no authoritative figure. Read from the summary of
# record, compared whole (rating and pricing JSON) and field by field.
st_a, rat_a, pr_a = risk_of_record(flr_sub)
check("ADVISORY INVARIANT: the subject's rating of record is byte-identical after the consolidation",
      st_a == 200 and rat_a is not None
      and json.dumps(rat_a, sort_keys=True) == json.dumps(rat_b, sort_keys=True)
      and all(rat_a.get(k) == rat_b.get(k) for k in ("finalGrade", "pd", "lgd")),
      f"{(rat_b or {}).get('finalGrade')}/{(rat_b or {}).get('pd')} -> "
      f"{(rat_a or {}).get('finalGrade')}/{(rat_a or {}).get('pd')}")
check("ADVISORY INVARIANT: the subject's pricing of record is byte-identical after the consolidation",
      st_a == 200 and pr_a is not None
      and json.dumps(pr_a, sort_keys=True) == json.dumps(pr_b, sort_keys=True)
      and all(pr_a.get(k) == pr_b.get(k) for k in ("recommendedRate", "raroc")),
      f"{(pr_b or {}).get('recommendedRate')}/{(pr_b or {}).get('raroc')} -> "
      f"{(pr_a or {}).get('recommendedRate')}/{(pr_a or {}).get('raroc')}")
check("the consolidation reports the subject's grade of record as its authoritativeGrade",
      flr["authoritativeGrade"] == (rat_b or {}).get("finalGrade") and flr["advisory"] is True,
      f"{flr.get('authoritativeGrade')} vs {(rat_b or {}).get('finalGrade')}")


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

# ONE SPREAD STANDARD, BOTH SEATS. A sibling whose deal has no CONFIRMED spread has always been
# excluded as NO_CONFIRMED_SPREAD; the SUBJECT entered the same grid on an unconfirmed draft,
# because nothing on that path read the flag and origination's /credit-inputs assembles
# latestFinancials from whatever periods exist, confirmed or not. Over-refusing the sibling and
# under-refusing the obligor are the same defect in opposite directions — and `post_spread` defaults
# to confirm=True, so NEITHER direction had a fixture.
st, grp4 = call("POST", "/counterparty/api/initiation/groups",
                {"name": f"Projection Group D {STAMP}", "groupRmId": "rm.group", "country": "IN",
                 "multiCountry": False}, actor="rm.user")
grp4 = must(st, grp4, "group D")
conf_cp, conf_ref = group_member("CONF", grp4["id"], revenue_factor=1.0)
unconf_cp, unconf_ref = group_member("UNCONF", grp4["id"], revenue_factor=0.5,
                                     confirm_spread=False)
st, conf_cons = call("GET", f"/risk/api/risk/{conf_ref}/projection/consolidated")
conf_cons = must(st, conf_cons, "consolidation with an unconfirmed sibling")
conf_excl = {e["counterpartyRef"]: e["reason"] for e in conf_cons["excluded"]}
check("a sibling with a posted-but-UNCONFIRMED spread is excluded as NO_CONFIRMED_SPREAD",
      conf_excl.get(unconf_cp["reference"]) == "NO_CONFIRMED_SPREAD", str(conf_excl))
check("the confirmed obligor is still consolidated beside it (not 'refuse everything')",
      conf_cons["includedCount"] == 1
      and conf_cp["reference"] in {m["counterpartyRef"] for m in conf_cons["included"]},
      f"inc={conf_cons.get('includedCount')}")
# THE MIRROR SEAT: the same member, now the subject of its own consolidation, must get the same
# answer rather than being admitted on the figures a sibling is excluded for.
st, unconf_body = call("GET", f"/risk/api/risk/{unconf_ref}/projection/consolidated")
check("an obligor with an UNCONFIRMED spread refuses its own consolidation (409), not a group grid "
      "built on a draft",
      st == 409, f"{st} {json.dumps(unconf_body)[:300]}")
check("the subject's refusal names the SAME bucket its siblings are excluded under",
      st == 409 and "NO_CONFIRMED_SPREAD" in json.dumps(unconf_body),
      str(unconf_body)[:300])
# ... and once that spread IS confirmed, the same obligor consolidates. Without this the refusal
# above could be "refuse any obligor", and NO_FINANCIALS at line 13 would be doing all the work.
st, late_confirm = call("POST", f"/origination/api/applications/{unconf_ref}/spread/confirm",
                        actor="credit.officer")
must(st, late_confirm, "late spread confirm")
st, now_cons = call("GET", f"/risk/api/risk/{unconf_ref}/projection/consolidated")
now_cons = must(st, now_cons, "consolidation after the spread is confirmed")
check("confirming the obligor's spread is what unblocks it — the refusal was about the state, "
      "not the deal",
      now_cons["status"] == "CONSOLIDATED" and now_cons["includedCount"] == 2,
      f"{now_cons.get('status')} inc={now_cons.get('includedCount')}")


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
v1_signed_values = dict(chain1["versions"][0]["years"][0]["values"])
v1_signed_drivers = dict(chain1["versions"][0]["drivers"])

# THE OTHER HALF OF THE SAME LOCK. The rebuild closed two no-op paths into the supersede gate and
# this suite asserted one: a second POST /projection/confirm by a different actor used to rewrite
# confirmedBy/confirmedAt on the working set AND overwrite the CONFIRMED version row's confirmedBy
# and snapshot — with neither a written reason nor the second-human check that superseding demands.
st, reconfirm = call("POST", f"/risk/api/risk/{vref}/projection/confirm", actor="risk.analyst")
check("a SECOND confirm of an already-confirmed projection -> 409 (not a silent re-signature)",
      st == 409, f"{st} {json.dumps(reconfirm)[:200]}")
st, chain_after_reconfirm = call("GET", f"/risk/api/risk/{vref}/projection/versions")
chain_after_reconfirm = must(st, chain_after_reconfirm, "chain after the refused re-confirm")
check("the refused re-confirm left v1's named human and signed grid exactly as they were",
      chain_after_reconfirm["versionCount"] == 1
      and chain_after_reconfirm["versions"][0]["confirmedBy"] == "credit.officer"
      and chain_after_reconfirm["versions"][0]["years"][0]["values"] == v1_signed_values,
      str(chain_after_reconfirm["versions"][0].get("confirmedBy")))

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
# A LENGTH CHECK IS NOT A SNAPSHOT CHECK. `len(years) == 5` survives making toView recompute the
# grid live from the current drivers, and survives captureVersion overwriting the predecessor's
# snapshot with the new one — i.e. it survives deleting the one property the version chain exists
# for. The VALUES are what has to still be there.
check("v1 still reports the VALUES it signed, not a live recompute",
      len(v1_signed_values) >= 1
      and v_by_no[1]["years"][0]["values"] == v1_signed_values
      and v_by_no[1]["drivers"] == v1_signed_drivers,
      f"{v_by_no[1]['years'][0].get('values')} vs signed {v1_signed_values}")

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
lock_events_before = len(audit_events("PROJECTION_DRIVERS_SET", lref))
st, noop = call("POST", f"/risk/api/risk/{lref}/projection/drivers", {"drivers": {}},
                actor="analyst.user")
noop = must(st, noop, "no-op driver edit")
check("a no-op driver edit leaves the projection CONFIRMED",
      noop["status"] == "CONFIRMED", str(noop.get("status")))
# The service's own javadoc calls this out as part of the defect: a no-op edit must write no
# PROJECTION_DRIVERS_SET event, because an event claiming an update that did not happen is a false
# entry in an append-only trail. No suite read that event type at all.
check("a no-op driver edit writes NO PROJECTION_DRIVERS_SET event",
      len(audit_events("PROJECTION_DRIVERS_SET", lref)) == lock_events_before,
      f"{lock_events_before} -> {len(audit_events('PROJECTION_DRIVERS_SET', lref))}")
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
# ... and the REAL edit that followed DOES write the event, which is the direction that proves the
# no-op assertion above is not satisfied by never writing one at all.
check("a REAL driver edit DOES write a PROJECTION_DRIVERS_SET event",
      len(audit_events("PROJECTION_DRIVERS_SET", lref)) == lock_events_before + 1,
      f"{lock_events_before} -> {len(audit_events('PROJECTION_DRIVERS_SET', lref))}")
# The discriminating state this suite used to generate and throw away: revenue_growth is now 0.33 on
# the working set. The version v1 signed must still say 0.10 and still carry its own grid.
st, lock_chain = call("GET", f"/risk/api/risk/{lref}/projection/versions")
lock_chain = must(st, lock_chain, "lock-deal chain after the driver edit")
lock_v1 = {v["versionNo"]: v for v in lock_chain["versions"]}[1]
check("the superseded version's DRIVERS are the ones it signed, not the ones now on the deal",
      abs(lock_v1["drivers"]["revenue_growth"] - 0.10) < 1e-9,
      str(lock_v1.get("drivers")))
check("and its grid still reports the figures those drivers produced",
      len(lock_v1["years"]) == 5
      and abs(lock_v1["years"][0]["values"]["REVENUE"] - 5e9 * 1.10) < 1.0,
      f"{lock_v1['years'][0]['values'].get('REVENUE')} vs {5e9 * 1.10}")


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
