#!/usr/bin/env python3
"""
The renewal pack (U1 lane b) — e2e.

A renewal is a deal whose structure was copied from a prior deal (origination's
`structure.copiedFromReference`). CPS adds three CPS-only figure sections to the AI CAM figures package and three
sections to the RENEWAL_CAM proposal format, every value quoted from its owner's read, never recomputed:

  cps.assessment            risk-service GET /api/assessments/{ref}/of-record (the confirmed facility assessment)
  cps.prior_conditions      the PRIOR deal's conditions precedent, covenants (tracking state) and CAD deviations,
                            each row with its register state and the pack's reading MET / BREACHED / WAIVED / OPEN /
                            NOT_STATED; "not a renewal" when the deal was not copied from another
  cps.projection_validation risk-service GET /api/risk/{ref}/projection-validation; a 404 there reads "projection
                            validation is not installed", any other failure NOT_STATED with the upstream's reason

  A copy-from source is a renewal's prior deal only when it is the SAME counterparty's deal (integration fix B1, lane
  c's rule): a deal of another counterparty copied from P is "not a renewal of this counterparty: ..." naming both deals
  and both counterparties, for the prior conditions, the projection validation and Theme A5's renewed limits.

  A. setup: a prior deal P (FY2025, ISO period end) with a confirmed projection, CPs (one cleared, one waived, one
     open), covenants with tracking and a CAD deviation; a renewal R copied from P (FY2026, ISO period end) with a
     confirmed facility assessment; a non-renewal N with no assessment; a deal X of ANOTHER counterparty copied from P.
     Then a probe PROJECTION_VALIDATION_POLICY version is brought into force maker-checker (two people), so R's
     projection validation is EVALUATED with lines; the policy line is restored in `finally`.
  B. figures package: each new section's table equals its source, re-read; the projection-validation lines equal the
     live read field by field (at least one line, at least one evaluated); NOT_STATED for N; X is NOT_STATED with the
     B1 reason and quotes none of P's rows. The 404 NOT_INSTALLED mapping stays in code but cannot be reached for a
     known reference on the merged stack; the suite prints which path ran and does not claim the 404 path live.
  C. proposals: RENEWAL_CAM renders the three sections (variance / tolerance as percentages of risk's fractions); for
     N, RENEWAL_CAM with the three sections removed is byte-identical to FULL_CAM; FULL_CAM never carries them;
     account conduct states the core-banking read; X's RENEWAL_CAM shows none of P's rows.
  D. byte-identical figures of record (rating, pricing, capital, the assessment of record, routing, case view).
  E. the seeded RENEWAL_CAM payload re-submitted through the master API is accepted (then rejected, so the
     seeded record stays the one of record).

Against the gateway on :8080; binds no ports.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from decimal import ROUND_HALF_UP, Decimal

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]
NOT_INSTALLED = "projection validation is not installed"
NOT_A_RENEWAL = "not a renewal"
NOT_THIS_COUNTERPARTY = "not a renewal of this counterparty"
PV_TYPE = "PROJECTION_VALIDATION_POLICY"
PV_PROBE = {"lines": [{"line": "REVENUE", "projectionKey": "REVENUE", "spreadLine": "REVENUE",
                       "lineClass": "PROFIT_AND_LOSS"},
                      {"line": "EBITDA", "projectionKey": "EBITDA", "spreadLine": "EBITDA",
                       "lineClass": "PROFIT_AND_LOSS"},
                      {"line": "TOTAL_DEBT", "projectionKey": "DEBT", "spreadLine": "TOTAL_DEBT",
                       "lineClass": "BALANCE_SHEET"}],
            "tolerancePct": {"PROFIT_AND_LOSS": 0.10, "BALANCE_SHEET": 0.15}, "minimumPeriods": 1, "scale": 4,
            "basis": "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD", "illustrative": False, "active": True}
DRIVERS = {"revenue_growth": 0.10, "ebitda_margin": 0.15, "interest_rate": 0.10, "amortisation_pct": 0.10,
           "tax_rate": 0.25, "capex_pct_revenue": 0.05}
LINE_FIELDS = {"line", "period", "projected", "actual", "variance", "variancePct", "tolerancePct", "withinTolerance",
               "status", "reason"}
FRACTION_NOTE = ("variancePct and tolerancePct are quoted verbatim as risk-service states them: variancePct a "
                 "FRACTION of the projected figure, tolerancePct the policy's tolerance as a FRACTION; neither is a "
                 "percentage (fraction: 0.10 = 10%)")
PV_HEADER = "| Line | Period | Projected | Actual | Variance | Variance % | Tolerance % | Within tolerance | Status |"
RENEWAL_KEYS = ("assessment", "prior_condition_compliance", "projection_validation")
RENEWAL_HEADINGS = ("## Facility assessment of record", "## Prior deal — condition and covenant compliance",
                    "## Projection validation")


def _send(req, timeout=120):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw) if raw else None
        except Exception:
            return e.code, raw


def call(method, path, body=None, actor="rm.user"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}")


def must(st, body, what):
    if st not in (200, 201, 202):
        print(f"  HARD ERROR {what}: {st} {str(body)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def dumps(x):
    return json.dumps(x, sort_keys=True)


def pointer(doc, ptr):
    cur = doc
    for part in [p for p in ptr.split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


def jplain(x):
    """A JSON value as decision-service renders it (CreditProposalService.jt / FiguresPackageService.plain): a number
    without exponent or trailing zeros, a boolean as true / false, '' for null."""
    if x is None:
        return ""
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, (int, float)):
        d = Decimal(repr(x)).normalize()
        return format(Decimal(0) if d == 0 else d, "f")
    return str(x)


def fraction_text(x):
    """FiguresPackageService.display(v, FRACTION): the verbatim fraction, then its exact percentage."""
    if x is None:
        return "not stated"
    d = Decimal(repr(x)).normalize()
    p = (d * 100).normalize()
    return f"{jplain(x)} ({format(Decimal(0) if p == 0 else p, 'f')}%)"


def cam_percent(x):
    """CreditProposalService.percentOfFraction: the fraction x 100, HALF_UP to two places, with %."""
    if x is None:
        return "Not stated"
    q = (Decimal(repr(x)) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{abs(q) if q == 0 else q}%"


def cam_ns(x):
    t = jplain(x)
    return t if t else "Not stated"


def cam_nv(x):
    t = jplain(x)
    return t if t else "—"


def text_ns(x):
    t = jplain(x)
    return t if t else "not stated"


def pv_policy():
    st, r = call("GET", f"/config/api/masters/{PV_TYPE}/DEFAULT?jurisdiction=IN-RBI")
    return r if st == 200 else None


def pv_in_force(rec):
    """ProjectionValidationPolicy.inForce: served ACTIVE and payload active not false."""
    return rec is not None and rec.get("status") == "ACTIVE" and (rec.get("payload") or {}).get("active") is not False


def pv_put_in_force(payload, label):
    """A maker-checker version: config.admin submits, config.checker (another person) approves. (status, record)."""
    st, rec = call("POST", f"/config/api/masters/{PV_TYPE}",
                   {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload}, actor="config.admin")
    if st != 200 or not isinstance(rec, dict) or not rec.get("id"):
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def pv_section_rows(live):
    """RENEWAL_CAM's projection-validation table as CreditProposalService.secProjectionValidation renders it from the
    live read: the header and one row per line, or nothing when the read holds no line."""
    lines = live.get("lines") or []
    if not lines:
        return []
    return [PV_HEADER] + ["| " + " | ".join([
        cam_nv(l.get("line")), cam_nv(l.get("period")), cam_ns(l.get("projected")), cam_ns(l.get("actual")),
        cam_ns(l.get("variance")), cam_percent(l.get("variancePct")), cam_percent(l.get("tolerancePct")),
        cam_ns(l.get("withinTolerance")), cam_ns(l.get("status"))]) + " |" for l in lines]


def pv_kv_lines(live):
    """The section's Status / Reason / Policy / Currency lines, from the live read."""
    out = [f"- **Status:** {live.get('status') or 'Not stated'}"]
    if live.get("reason"):
        out.append(f"- **Reason:** {live['reason']}")
    pol = live.get("policy") or {}
    if pol.get("recordKey"):
        out.append(f"- **Policy:** {pol['recordKey']} v{jplain(pol.get('version'))}")
    if live.get("currency"):
        out.append(f"- **Currency:** {live['currency']}")
    return out


EXPECTED = {
    "REVENUE": 6_840_000_000, "COGS": 4_380_000_000, "OPERATING_EXPENSES": 1_120_000_000,
    "DEPRECIATION": 290_000_000, "INTEREST_EXPENSE": 210_000_000, "TAX": 230_000_000,
    "TOTAL_ASSETS": 7_950_000_000, "CURRENT_ASSETS": 3_260_000_000, "CASH": 540_000_000,
    "CURRENT_LIABILITIES": 1_980_000_000, "SHORT_TERM_DEBT": 760_000_000, "LONG_TERM_DEBT": 1_420_000_000,
    "NET_WORTH": 3_610_000_000, "CFO": 960_000_000,
}


def new_counterparty(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Renewal Pack {tag} Forgings {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U29300MH2013PTCR{tag}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty")


def new_deal(cp, copy_from=None, route=True, structure=None, period=("FY2025", None), project=False):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "WORKING_CAPITAL",
        "requestedAmount": 100_000_000, "currency": "INR", "tenorMonths": 12, "purpose": "e2e renewal pack",
        "collateralType": "PROPERTY", "collateralValue": 150_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    if structure:
        must(*call("POST", f"/origination/api/applications/{ref}/structure", {"structureType": structure},
                   actor="rm.user"), "structure")
    if copy_from:
        must(*call("POST", f"/origination/api/applications/{ref}/structure/copy-from/{copy_from}", {},
                   actor="rm.user"), "copy the prior deal's structure")
    lines = {k: {"value": float(v), "sourceDocument": "manual", "sourcePage": "1", "coordinates": "manual",
                 "confidence": None} for k, v in EXPECTED.items()}
    label, period_end = period
    p = {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": lines}
    if period_end:
        # projection validation dates a projection only from an ISO, 12-month base period (lane c)
        p.update(periodEnd=period_end, periodMonths=12)
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [p]}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    if project:
        # a SOLO projection confirmed AFTER the spread it is built on (lane c dates it only then)
        must(*call("GET", f"/risk/api/risk/{ref}/projection", actor="analyst.user"), "projection view")
        must(*call("POST", f"/risk/api/risk/{ref}/projection/drivers", {"drivers": DRIVERS}, actor="analyst.user"),
             "projection drivers")
        must(*call("POST", f"/risk/api/risk/{ref}/projection/confirm", actor="credit.officer"), "confirm projection")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    for metric, op, thr in (("DSCR", ">=", 1.3), ("NET_LEVERAGE", "<=", 3.0)):
        must(*call("POST", f"/decision/api/decisions/{ref}/covenants", {
            "covenantType": "FINANCIAL_MAINTENANCE", "metric": metric, "operator": op, "threshold": thr,
            "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
            "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user"), f"covenant {metric}")
    if route:
        must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
    return ref


def package(ref):
    return must(*call("GET", f"/decision/api/aicam/applications/{ref}/figures-package"), f"figures package {ref}")


def section(pk, key):
    return next((s for s in pk["figureSections"] if s["key"] == key), None)


# risk's summary carries the rating, capital and pricing of record; the decision read carries the routing.
SNAP = ["/risk/api/risk/{ref}", "/risk/api/risk/{ref}/rating",
        "/risk/api/assessments/{ref}/of-record", "/decision/api/decisions/{ref}",
        "/decision/api/decisions/{ref}/covenants", "/decision/api/case/{ref}",
        "/origination/api/applications/{ref}/envelope"]
VOLATILE = re.compile(r'"(timestamp|asOf|generatedAt|readAt|now|fetchedAt|computedAt|ageSeconds|age)"\s*:\s*"?[^,"}]*"?')


def snapshot(ref):
    out = {}
    for p in SNAP:
        st, b = call("GET", p.format(ref=ref))
        out[p] = (st, VOLATILE.sub("", dumps(b)))
    return out


# ================================================================== A. setup
print("== A. setup: a prior deal, its renewal (copied from it) and a non-renewal ==")
cp = new_counterparty("A")
prior = new_deal(cp, structure="SINGLE", period=("FY2025", "2025-03-31"), project=True)
print(f"  prior deal {prior}")
st, chain = call("GET", f"/risk/api/risk/{prior}/projection/versions")
check("the prior deal holds a CONFIRMED projection version", st == 200
      and any(v.get("status") == "CONFIRMED" for v in (chain or {}).get("versions") or []), (st, chain))
# conditions precedent: seed from the master, clear one, waive one, leave the rest open
must(*call("POST", f"/decision/api/cps/{prior}/seed", actor="credit.ops"), "seed CPs")
cps = must(*call("GET", f"/decision/api/cps/{prior}"), "read CPs")
check("the prior deal holds at least three conditions precedent to work with", len(cps) >= 3, len(cps))
st, b = call("POST", f"/decision/api/cps/{cps[0]['id']}/clear", {"evidenceRef": "DOC-" + str(cps[0]["code"])},
             actor="cad.maker")
check("a prior CP is cleared", st == 200, (st, b))
st, b = call("POST", f"/decision/api/cps/{cps[1]['id']}/waive", {"reason": "e2e renewal pack: waived at sanction"},
             actor="credit.committee")
check("a prior CP is waived", st == 200, (st, b))
# covenant tracking for the prior deal
st, b = call("POST", "/decision/api/covenants/tracking/init",
             {"applicationRef": prior, "startDate": "2026-01-01", "endDate": "2026-12-31"}, actor="credit.ops")
check("covenant tracking initialised for the prior deal", st == 200, (st, b))
# a CAD case with a deviation
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": prior, "counterpartyName": cp["legalName"], "cpType": "NEW"}, actor="cad.officer")
cad = must(st, cad, "CAD case")
st, dev = call("POST", f"/decision/api/cad/items/{cad['items'][0]['id']}/deviation",
               {"type": "WAIVER", "reason": "e2e renewal pack: valuation report pending"}, actor="cad.officer")
check("a CAD deviation is raised on the prior deal", st == 200, (st, dev))

renewal = new_deal(cp, copy_from=prior, period=("FY2026", "2026-03-31"))
print(f"  renewal {renewal} (copied from {prior})")
st, run = call("POST", f"/risk/api/assessments/{renewal}/run", {}, actor="analyst.user")
run = must(st, run, "assessment run")
vno = run.get("versionNo")
must(*call("POST", f"/risk/api/assessments/{renewal}/versions/{vno}/confirm", {}, actor="credit.officer"),
     "assessment confirm")
cp_n = new_counterparty("N")
plain_deal = new_deal(cp_n)
print(f"  non-renewal {plain_deal}")
# B1: ANOTHER counterparty's deal whose structure was copied from the prior deal (origination copies from any deal)
cp_x = new_counterparty("X")
other = new_deal(cp_x, copy_from=prior)
st, other_st = call("GET", f"/origination/api/applications/{other}/structure")
check("a deal of another counterparty copied from the prior deal records it as its copy-from source",
      st == 200 and (other_st or {}).get("structure", {}).get("copiedFromReference") == prior
      and cp_x["reference"] != cp["reference"], (st, (other_st or {}).get("structure")))
print(f"  another counterparty's deal {other} (copied from {prior})")
B1_PREFIX = (f"{NOT_THIS_COUNTERPARTY}: {other} ({cp_x['reference']}) is copied from {prior}, "
             f"a deal of {cp['reference']}")

# Bring a PROJECTION_VALIDATION_POLICY version into force, maker-checker, so the renewal's read has lines. The line's
# payload at start is restored in `finally` (a new maker-checker version), so later suites see the posture they found.
pv_original = pv_policy()
check("the PROJECTION_VALIDATION_POLICY/DEFAULT line is served (lane c's master)", pv_original is not None, pv_original)
if pv_original is None:
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1)
PV_RESTORE_TO = pv_original["payload"]
if pv_in_force(pv_original):
    print("  NOTE  the policy line was already in force at start; the probe version replaces it until `finally`")


def restore_policy():
    cur = pv_policy()
    if cur is not None and dumps(cur.get("payload")) == dumps(PV_RESTORE_TO):
        print("  (policy line already holds its payload at start)")
        return
    st_r, rec_r = pv_put_in_force(PV_RESTORE_TO, "restore the policy line")
    now = pv_policy()
    check("finally: the PROJECTION_VALIDATION_POLICY line is restored to its payload at start (maker-checker)",
          st_r == 200 and now is not None and dumps(now.get("payload")) == dumps(PV_RESTORE_TO),
          (st_r, rec_r, (now or {}).get("payload")))


# ---- everything from here runs inside try / finally: the policy line is restored whatever happens
try:
    st, probe = pv_put_in_force(PV_PROBE, "probe policy")
    check("a probe policy version is in force (submitted by config.admin, approved by config.checker)",
          st == 200 and pv_in_force(probe) and (probe or {}).get("payload", {}).get("active") is True, (st, probe))
    if st != 200:
        print(f"\n{PASS} passed, {FAIL} failed")
        sys.exit(1)

    before = {r: snapshot(r) for r in (prior, renewal, plain_deal, other)}

    # ================================================================== B. figures package
    print("== B. figures package: each renewal-pack section equals its source, re-read ==")
    pk = package(renewal)
    pk2 = package(renewal)
    check("two reads of the renewal's package are byte-identical", dumps(pk) == dumps(pk2))
    keys = [s["key"] for s in pk["figureSections"]]
    check("the three renewal-pack sections are present, CPS-only, at orders 995-997",
          all(section(pk, k) and section(pk, k)["replacesModuleSection"] is None
              for k in ("cps.assessment", "cps.prior_conditions", "cps.projection_validation"))
          and [section(pk, k)["order"] for k in ("cps.assessment", "cps.prior_conditions", "cps.projection_validation")]
          == [995, 996, 997], keys)

    # cps.assessment == risk's of-record read
    st, of_record = call("GET", f"/risk/api/assessments/{renewal}/of-record")
    of_record = must(st, of_record, "assessment of record")
    a = section(pk, "cps.assessment")
    facts = pk["pkg"]["tables"]["assessmentFacts"]
    check("cps.assessment is stated (no notStated.assessment) for the renewal", "assessment" not in pk["pkg"]["notStated"],
          pk["pkg"]["notStated"].get("assessment"))
    bad = [(r["cells"]["fact"], r["cells"]["value"], of_record.get(r["cells"]["fact"])) for r in facts
           if dumps(r["cells"]["value"]) != dumps(of_record.get(r["cells"]["fact"]))
           or r["endpoint"] != f"/risk/api/assessments/{renewal}/of-record" or r["pointer"] != "/" + r["cells"]["fact"]]
    check("every assessment fact equals the of-record read at its pointer (versionNo, status, totals, pack, confirmer ...)",
          facts and not bad and {"versionNo", "status", "totalAssessed", "confirmedBy", "resultSha256"}
          <= {r["cells"]["fact"] for r in facts}, bad[:5])
    lines = pk["pkg"]["tables"]["assessmentFacilities"]
    bad = []
    for r in lines:
        src = pointer(of_record, r["pointer"])
        for k, v in r["cells"].items():
            if dumps(src.get(k)) != dumps(v):
                bad.append((r["pointer"], k, src.get(k), v))
    check("every assessed-limit line equals result.facilities[i] of the of-record read",
          lines and len(lines) == len(of_record["result"]["facilities"]) and not bad, (len(lines), bad[:5]))
    check("the assessment section's table is the facts table and its markdown names the source",
          a["table"] == facts and "risk-service" in a["markdown"], a["markdown"][:300])

    # cps.prior_conditions == the prior deal's registers
    pc = section(pk, "cps.prior_conditions")
    rows = pk["pkg"]["tables"]["priorConditions"]
    check("cps.prior_conditions is stated and names the prior deal",
          "priorConditions" not in pk["pkg"]["notStated"] and prior in pc["markdown"], pk["pkg"]["notStated"])
    cp_rows = [r for r in rows if r["cells"]["kind"] == "CONDITION_PRECEDENT"]
    cov_rows = [r for r in rows if r["cells"]["kind"] == "COVENANT"]
    dev_rows = [r for r in rows if r["cells"]["kind"].startswith("CAD_")]
    cps_now = must(*call("GET", f"/decision/api/cps/{prior}"), "re-read CPs")
    check("one CP row per prior CP, in the register's order", [r["cells"]["reference"] for r in cp_rows]
          == [c["code"] for c in cps_now], ([r["cells"]["reference"] for r in cp_rows], [c["code"] for c in cps_now]))
    bad = []
    for r in cp_rows:
        src = pointer(cps_now, r["pointer"])
        if (r["endpoint"] != f"/decision/api/cps/{prior}" or src["code"] != r["cells"]["reference"]
                or src.get("title") != r["cells"]["text"] or src.get("status") != r["cells"]["registerStatus"]
                or src.get("facilityRef") != r["cells"]["facilityRef"]):
            bad.append((r["pointer"], r["cells"], {k: src.get(k) for k in ("code", "title", "status", "facilityRef")}))
    check("every CP row equals the CP register at its pointer (code, title, status, facility), re-read", not bad, bad[:3])
    CP_MAP = {"CLEARED": "MET", "WAIVED": "WAIVED", "OPEN": "OPEN"}
    check("CP status reads MET / WAIVED / OPEN from CLEARED / WAIVED / OPEN (anything else NOT_STATED)",
          all(r["cells"]["status"] == CP_MAP.get(r["cells"]["registerStatus"], "NOT_STATED") for r in cp_rows)
          and {"MET", "WAIVED", "OPEN"} <= {r["cells"]["status"] for r in cp_rows},
          [(r["cells"]["registerStatus"], r["cells"]["status"]) for r in cp_rows])
    covs_now = must(*call("GET", f"/decision/api/decisions/{prior}/covenants"), "re-read covenants")
    st, tracking = call("GET", f"/decision/api/covenants/tracking/{prior}")
    check("one covenant row per prior covenant", len(cov_rows) == len(covs_now) == 2, (len(cov_rows), len(covs_now)))
    bad = []
    COV_MAP = {"COMPLIANT": "MET", "BREACHED": "BREACHED", "WAIVED": "WAIVED", "SCHEDULED": "OPEN", "EXTENDED": "OPEN",
               "OVERDUE": "OPEN"}
    for r in cov_rows:
        cov = next((c for c in covs_now if str(c["id"]) == r["cells"]["reference"]), None)
        if cov is None:
            bad.append(("no covenant", r["cells"]["reference"]))
            continue
        thr = format(__import__("decimal").Decimal(repr(cov["threshold"])).normalize(), "f")
        if r["cells"]["text"] != f"{cov['metric']} {cov['operator']} {thr}, tested {cov['testFrequency']}":
            bad.append(("text", r["cells"]["text"]))
        if r["endpoint"] == f"/decision/api/covenants/tracking/{prior}":
            src = pointer(tracking, r["pointer"])
            if str(src.get("covenantId")) != r["cells"]["reference"] or src.get("status") != r["cells"]["registerStatus"]:
                bad.append(("tracking", r["pointer"], src.get("covenantId"), src.get("status"), r["cells"]))
            # the latest schedule of that covenant (highest id)
            latest = max((s for s in tracking if str(s.get("covenantId")) == r["cells"]["reference"]), key=lambda s: s["id"])
            if latest["id"] != src["id"]:
                bad.append(("not the latest schedule", latest["id"], src["id"]))
        elif r["cells"]["registerStatus"] is not None or r["cells"]["status"] != "NOT_STATED":
            bad.append(("untracked covenant must be NOT_STATED", r["cells"]))
        if r["cells"]["registerStatus"] is not None and r["cells"]["status"] != COV_MAP.get(r["cells"]["registerStatus"],
                                                                                           "NOT_STATED"):
            bad.append(("status mapping", r["cells"]))
    check("every covenant row equals its covenant and its latest tracking schedule, re-read; status mapped",
          st == 200 and not bad and all(r["endpoint"].endswith(f"/covenants/tracking/{prior}") for r in cov_rows),
          (st, bad[:3]))
    cad_now = must(*call("GET", f"/decision/api/cad/cases/{cad['cadCase']['id']}"), "re-read CAD case")
    bad = []
    for r in dev_rows:
        src = pointer(cad_now, r["pointer"])
        if (str(src.get("id")) != r["cells"]["reference"] or src.get("reason") != r["cells"]["text"]
                or src.get("status") != r["cells"]["registerStatus"] or r["cells"]["kind"] != "CAD_" + str(src.get("type"))):
            bad.append((r["pointer"], r["cells"], {k: src.get(k) for k in ("id", "reason", "status", "type")}))
    check("the CAD deviation row equals the CAD case's deviation at its pointer, re-read; a pending one reads OPEN",
          len(dev_rows) == 1 and not bad and dev_rows[0]["cells"]["status"] == "OPEN", (len(dev_rows), bad[:3]))
    check("the prior-conditions section's table is the rows table",
          pc["table"] == rows, (len(pc["table"] or []), len(rows)))

    # Theme A5's renewed limits still follow a same-counterparty copy (the B1 rule only refuses another obligor's deal)
    check("the renewal (same counterparty) still renews the prior deal: renewedFrom is the prior, its facilities "
          "listed",
          pk["pkg"].get("renewedFrom") == prior and len(pk["pkg"]["tables"]["renewedFacilities"]) > 0
          and "renewal" not in pk["pkg"]["notStated"], (pk["pkg"].get("renewedFrom"), pk["pkg"]["notStated"].get("renewal")))

    # cps.projection_validation: the READ path, with the probe policy in force
    pv = section(pk, "cps.projection_validation")
    st, pv_live = call("GET", f"/risk/api/risk/{renewal}/projection-validation")
    print("  NOTE  the 404 mapping ('" + NOT_INSTALLED + "') is kept in RenewalPackReads, but on this stack lane c's read "
          "answers 200 for every known reference, so this run does NOT exercise it live")
    check("risk-service answers the renewal's projection-validation read 200 (the READ path is the path under test)",
          st == 200, (st, pv_live))
    if st == 404:
        print("  PATH  projection validation: NOT_INSTALLED (risk-service answered 404 — lane c's read is absent here)")
        check("a 404 from projection-validation is NOT_STATED 'projection validation is not installed'",
              pk["pkg"]["notStated"].get("projectionValidation") == NOT_INSTALLED
              and pk["pkg"]["tables"]["projectionValidationLines"] == []
              and f"_Not stated: {NOT_INSTALLED}._" in pv["markdown"]
              and f"Projection validation: not stated — {NOT_INSTALLED}." in pk["text"], pk["pkg"]["notStated"])
    elif st == 200:
        print("  PATH  projection validation: READ (risk-service answered 200)")
        live_lines = pv_live.get("lines") or []
        tbl = pk["pkg"]["tables"]["projectionValidationLines"]
        check("the renewal's read is EVALUATED under the probe policy with at least one line (so the comparisons below "
              "are not of two empty lists)", pv_live.get("status") == "EVALUATED" and len(live_lines) > 0
              and (pv_live.get("policy") or {}).get("version") == (probe or {}).get("version"),
              (pv_live.get("status"), pv_live.get("reason"), pv_live.get("policy"), len(live_lines)))
        evaluated = [l for l in live_lines if l.get("status") in ("WITHIN_TOLERANCE", "OUTSIDE_TOLERANCE")]
        check("at least one line is evaluated (WITHIN / OUTSIDE tolerance) with a stated variancePct and tolerancePct",
              len(evaluated) > 0 and all(l.get("variancePct") is not None and l.get("tolerancePct") is not None
                                         for l in evaluated), [(l.get("line"), l.get("status")) for l in live_lines])
        check("the read's basis is the PRIOR deal's projection against the renewal's spread",
              ((pv_live.get("basis") or {}).get("projection") or {}).get("reference") == prior
              and ((pv_live.get("basis") or {}).get("actual") or {}).get("reference") == renewal, pv_live.get("basis"))
        check("the package states projection validation and carries the live read verbatim (body.projectionValidation)",
              "projectionValidation" not in pk["pkg"]["notStated"]
              and dumps(pk["pkg"].get("projectionValidation")) == dumps(pv_live), pk["pkg"]["notStated"])
        bad = []
        if len(tbl) != len(live_lines):
            bad.append(("line count", len(tbl), len(live_lines)))
        for i, r in enumerate(tbl):
            if r["pointer"] != f"/lines/{i}" or r["endpoint"] != f"/risk/api/risk/{renewal}/projection-validation":
                bad.append(("pointer / endpoint", i, r["pointer"], r["endpoint"]))
                continue
            src = pointer(pv_live, r["pointer"])
            # both sides carry exactly lane c's ten LineView fields, so a renamed field cannot pass as two nulls
            if set(r["cells"]) != LINE_FIELDS or set(src) != LINE_FIELDS:
                bad.append(("fields", i, sorted(set(r["cells"]) ^ LINE_FIELDS), sorted(set(src) ^ LINE_FIELDS)))
            bad += [(r["pointer"], k, src.get(k), r["cells"].get(k)) for k in sorted(LINE_FIELDS)
                    if dumps(src.get(k)) != dumps(r["cells"].get(k))]
        check("every projection-validation line equals the live read at /lines/i, field by field (lane c's ten LineView "
              "fields on both sides), re-read", len(live_lines) > 0 and not bad, bad[:5])
        check("the projection-validation section's table is the lines table, and its markdown states the unit (the "
              "fractions are fractions, not percentages)",
              pv["table"] == tbl and f"_{FRACTION_NOTE}._" in pv["markdown"], pv["markdown"][:600])
        want_text = [f"Projection line {l.get('line')} {l.get('period')}: projected {text_ns(l.get('projected'))}, "
                     f"actual {text_ns(l.get('actual'))}, variance {text_ns(l.get('variance'))}, variance as a fraction "
                     f"of projected {fraction_text(l.get('variancePct'))}, tolerance as a fraction "
                     f"{fraction_text(l.get('tolerancePct'))}, status {text_ns(l.get('status'))}." for l in live_lines]
        text_lines = pk["text"].split("\n")
        check("the package text has one line per projection-validation line, each fraction with its percentage beside it "
              "(e.g. '0.1 (10%)')", len(want_text) > 0 and all(w in text_lines for w in want_text),
              [w for w in want_text if w not in text_lines][:3])
    else:
        print(f"  PATH  projection validation: NOT_STATED (risk-service answered {st})")
        check("any other non-200 is NOT_STATED with the upstream's reason (never 'not installed')",
              pk["pkg"]["notStated"].get("projectionValidation", "").startswith(
                  "risk-service's projection-validation read could not be read: "), pk["pkg"]["notStated"])

    # the non-renewal and no assessment
    pn = package(plain_deal)
    check("a non-renewal: cps.prior_conditions is NOT_STATED 'not a renewal', no rows",
          pn["pkg"]["notStated"].get("priorConditions") == NOT_A_RENEWAL and pn["pkg"]["tables"]["priorConditions"] == []
          and f"_Not stated: {NOT_A_RENEWAL}._" in section(pn, "cps.prior_conditions")["markdown"]
          and f"Prior-deal conditions: not stated — {NOT_A_RENEWAL}." in pn["text"], pn["pkg"]["notStated"])
    st, none_ar = call("GET", f"/risk/api/assessments/{plain_deal}/of-record")
    check("no assessment of record (risk answers 404) -> cps.assessment NOT_STATED with that reason, no facts",
          st == 404 and pn["pkg"]["notStated"].get("assessment", "").startswith(
              f"risk-service holds no confirmed facility assessment of record for {plain_deal}")
          and pn["pkg"]["tables"]["assessmentFacts"] == [] and pn["pkg"]["tables"]["assessmentFacilities"] == []
          and section(pn, "cps.assessment")["table"] is None, (st, pn["pkg"]["notStated"].get("assessment")))
    check("the prior deal itself (not copied from anything) is not a renewal",
          package(prior)["pkg"]["notStated"].get("priorConditions") == NOT_A_RENEWAL)

    # B1: another counterparty's deal copied from the prior deal is not a renewal of this counterparty
    po = package(other)
    ns_o = po["pkg"]["notStated"]
    b1 = ns_o.get("priorConditions") or ""
    check("another counterparty's copy: cps.prior_conditions is NOT_STATED 'not a renewal of this counterparty', naming "
          "both deals and both counterparties, with no rows", b1.startswith(B1_PREFIX)
          and po["pkg"]["tables"]["priorConditions"] == [] and section(po, "cps.prior_conditions")["table"] is None
          and f"_Not stated: {b1}._" in section(po, "cps.prior_conditions")["markdown"]
          and f"Prior-deal conditions: not stated — {b1}." in po["text"], ns_o)
    check("  ... cps.projection_validation is NOT_STATED with the same reason (risk's read of another obligor's "
          "projection is never presented), no lines, no body",
          b1 and ns_o.get("projectionValidation") == b1 and po["pkg"]["tables"]["projectionValidationLines"] == []
          and po["pkg"].get("projectionValidation") is None
          and f"_Not stated: {b1}._" in section(po, "cps.projection_validation")["markdown"]
          and f"Projection validation: not stated — {b1}." in po["text"], ns_o.get("projectionValidation"))
    check("  ... and Theme A5's renewed limits too: no renewedFrom, no renewed facilities, notStated.renewal the same "
          "reason, no 'This deal renews proposal' line",
          b1 and po["pkg"].get("renewedFrom") is None and po["pkg"]["tables"]["renewedFacilities"] == []
          and ns_o.get("renewal") == b1 and f"This deal renews proposal {prior}" not in po["text"],
          (po["pkg"].get("renewedFrom"), ns_o.get("renewal")))
    # U1 integration: the AI CAM memo's request type (renewal / renewal with enhancement) is derived from the package's
    # renewedFrom, never from the raw copy-from reference. Both deals' structures name the prior deal as their copy
    # source; only the same-counterparty renewal's package names it as renewedFrom, so another counterparty's copy is
    # derived as a deal with no prior (its memo's derivation states the copy and this reason as renewalSource).
    st_r, ren_st = call("GET", f"/origination/api/applications/{renewal}/structure")
    check("  ... the memo's request type reads the package's renewedFrom, not the copy: both structures copy the prior "
          "deal, but only the renewal's package names it (another counterparty's copy is never a renewal)",
          st_r == 200 and (ren_st or {}).get("structure", {}).get("copiedFromReference") == prior
          and (other_st or {}).get("structure", {}).get("copiedFromReference") == prior
          and pk["pkg"].get("renewedFrom") == prior and po["pkg"].get("renewedFrom") is None
          and (ns_o.get("renewal") or "").startswith(NOT_THIS_COUNTERPARTY),
          (st_r, (ren_st or {}).get("structure", {}).get("copiedFromReference"), pk["pkg"].get("renewedFrom"),
           po["pkg"].get("renewedFrom"), ns_o.get("renewal")))
    st, pv_other = call("GET", f"/risk/api/risk/{other}/projection-validation")
    check("  ... the same rule as lane c's read, in the same words: risk answers NOT_EVALUATED 'not a renewal of this "
          "counterparty' naming the same deals and counterparties",
          st == 200 and pv_other.get("status") == "NOT_EVALUATED" and pv_other.get("reason", "").startswith(B1_PREFIX)
          and pv_other.get("lines") == [], (st, pv_other))
    st, ar_other = call("GET", f"/risk/api/assessments/{other}/of-record")
    check("  ... cps.assessment is the deal's OWN (its assessment of record is never the prior deal's): NOT_STATED with "
          "its own 404 reason, no facts", st == 404
          and (ns_o.get("assessment") or "").startswith(
              f"risk-service holds no confirmed facility assessment of record for {other}")
          and po["pkg"]["tables"]["assessmentFacts"] == [], (st, ns_o.get("assessment")))
    prior_marks = [f"{r['endpoint']}{r['pointer']}" for r in rows] + [r["cells"]["text"] for r in rows
                                                                        if r["cells"]["kind"].startswith("CAD_")]
    check("the prior deal's rows are quoted in the renewal's package (so the absence check below can fail)",
          len(prior_marks) > len(rows) and all(m in dumps(pk) for m in prior_marks), prior_marks[:4])
    check("  ... and none of them in the other counterparty's package (tables, sections or text)",
          not [m for m in prior_marks if m in dumps(po)], [m for m in prior_marks if m in dumps(po)][:4])

    # ================================================================== C. proposals
    print("== C. proposals: RENEWAL_CAM renders the renewal pack; FULL_CAM is unchanged by it ==")


    def preview(ref, fmt):
        return must(*call("GET", f"/decision/api/decisions/{ref}/credit-proposal/preview?format={fmt}",
                          actor="credit.ops"), f"preview {fmt} {ref}")


    def drop_sections(md, headings):
        """The markdown with each named `## ` section removed (heading up to the next `## ` heading)."""
        out, skip = [], False
        for ln in md.split("\n"):
            if ln.startswith("## "):
                skip = ln in headings
            if not skip:
                out.append(ln)
        return "\n".join(out)


    rr = preview(renewal, "RENEWAL_CAM")
    check("RENEWAL_CAM resolves (format code) and lists the three renewal sections",
          rr["format"] == "RENEWAL_CAM" and all(h in rr["markdown"] for h in RENEWAL_HEADINGS), rr.get("format"))
    def md_section(md, heading):
        """The `## heading` section of a markdown document (up to the next `## `), or None when it is absent."""
        i = md.find(heading + "\n")
        if i < 0:
            return None
        j = md.find("\n## ", i + len(heading))
        return md[i:] if j < 0 else md[i:j]


    sa = md_section(rr["markdown"], RENEWAL_HEADINGS[0]) or ""
    want_lines = [f"- **versionNo:** {of_record['versionNo']}", f"- **status:** {of_record['status']}",
                  f"- **confirmedBy:** {of_record['confirmedBy']}", f"- **runBy:** {of_record['runBy']}",
                  f"- **resultSha256:** {of_record['resultSha256']}"]
    check("RENEWAL_CAM's assessment section quotes the of-record read's own facts (version, status, runner, confirmer, "
          "result hash), inside that section",
          sa and all(w in sa.split("\n") for w in want_lines), [w for w in want_lines if w not in sa.split("\n")] or sa[:400])
    check("RENEWAL_CAM's assessment section has one table row per assessed facility, each naming its facility and status",
          sa and all(any(ln.startswith(f"| {f['facilityRef']} | ") and f" | {f['status']} | " in ln for ln in sa.split("\n"))
                     for f in of_record["result"]["facilities"]), sa[:600])
    seg = md_section(rr["markdown"], RENEWAL_HEADINGS[1]) or ""
    table_lines = [ln for ln in seg.split("\n") if ln.startswith("| ")]
    missing = [r["cells"] for r in rows
               if not any(ln.startswith(f"| {r['cells']['kind']} | {r['cells']['reference']} | ")
                          and f" | {r['cells']['status']} | " in ln
                          and ln.rstrip().endswith(f" | {r['endpoint']}{r['pointer']} |") for ln in table_lines)]
    check("RENEWAL_CAM's prior-deal section names the prior deal and has one table row per package row (kind, reference, "
          "status and source pointer on the same line)",
          f"**Prior deal:** {prior}" in seg and len(table_lines) == len(rows) + 1 and not missing,
          (len(table_lines), len(rows), missing[:3]))
    def check_pv_section(label, md, pkg, live):
        """RENEWAL_CAM's projection-validation section against the package's verdict and the live read: the same reason
        when not stated; else the read's Status / Reason / Policy / Currency lines and, only when the read holds lines, the
        header plus one row per line, each cell the live read's (variance / tolerance as percentages of its fractions)."""
        seg = md_section(md, RENEWAL_HEADINGS[2])
        if pkg["pkg"]["notStated"].get("projectionValidation"):
            check(f"{label}: RENEWAL_CAM's projection-validation section states the same reason as the package",
                  seg is not None and f"_Not stated — {pkg['pkg']['notStated']['projectionValidation']}._" in seg, seg)
            return seg
        seg_lines = (seg or "").split("\n")
        n = len(live.get("lines") or [])
        table_lines = [ln for ln in seg_lines if ln.startswith("| ")]
        kv = pv_kv_lines(live)
        check(f"{label}: RENEWAL_CAM's projection-validation section quotes the read's Status / Reason / Policy / Currency "
              f"and has {'a header and one row per line' if n else 'no table (the read holds no line)'}",
              seg is not None and all(k in seg_lines for k in kv) and len(table_lines) == (n + 1 if n else 0),
              ([k for k in kv if k not in seg_lines], len(table_lines), n, (seg or "")[:500]))
        if n:
            want = pv_section_rows(live)
            check(f"{label}: every RENEWAL_CAM projection-validation row equals the live read's line, cell by cell",
                  table_lines == want, [(g, w) for g, w in zip(table_lines, want) if g != w][:3] or (len(table_lines), len(want)))
            ev = [(i, l) for i, l in enumerate(live["lines"]) if l.get("variancePct") is not None]
            cells = [table_lines[i + 1].split(" | ") for i, _ in ev] if len(table_lines) == n + 1 else []
            check(f"{label}: Variance % and Tolerance % are percentages of risk's fractions (x 100, HALF_UP, two places), "
                  "never the raw fraction under a % header",
                  len(ev) > 0 and len(cells) == len(ev) and all(len(c) == 9 for c in cells)
                  and all(c[5] == cam_percent(l["variancePct"]) and c[5].endswith("%")
                                      and c[5] != jplain(l["variancePct"]) and c[6] == cam_percent(l["tolerancePct"])
                                      and c[6] != jplain(l["tolerancePct"]) for c, (_, l) in zip(cells, ev)),
                  [(c[5], c[6], l.get("variancePct"), l.get("tolerancePct")) for c, (_, l) in zip(cells, ev)][:3])
            check(f"{label}: the section's source line says how the fractions are shown",
                  "multiplied by 100 and rounded HALF_UP to two places (0.10 = 10.00%)" in (seg or ""), (seg or "")[-400:])
        return seg


    check_pv_section("the renewal", rr["markdown"], pk, pv_live if isinstance(pv_live, dict) else {})

    nr = preview(plain_deal, "RENEWAL_CAM")
    nf = preview(plain_deal, "FULL_CAM")
    st, pv_plain = call("GET", f"/risk/api/risk/{plain_deal}/projection-validation")
    pn_lines = (pv_plain or {}).get("lines") if isinstance(pv_plain, dict) else None
    check("the non-renewal's projection-validation read is 200 with no line (NOT_EVALUATED 'not a renewal')",
          st == 200 and pn_lines == [] and pv_plain.get("status") == "NOT_EVALUATED"
          and str(pv_plain.get("reason", "")).startswith(NOT_A_RENEWAL), (st, pv_plain))
    check_pv_section("the non-renewal (a read with no line)", nr["markdown"], pn,
                     pv_plain if isinstance(pv_plain, dict) else {})
    check("for a non-renewal, RENEWAL_CAM reads 'Not stated — not a renewal.' for the prior deal",
          f"_Not stated — {NOT_A_RENEWAL}._" in nr["markdown"], nr["markdown"][nr["markdown"].find(RENEWAL_HEADINGS[1]):][:200])
    check("for a non-renewal, RENEWAL_CAM minus its three renewal sections is byte-identical to FULL_CAM",
          drop_sections(nr["markdown"], RENEWAL_HEADINGS) == nf["markdown"],
          [ln for ln in set(drop_sections(nr["markdown"], RENEWAL_HEADINGS).split("\n")) ^ set(nf["markdown"].split("\n"))][:6])
    check("FULL_CAM carries none of the renewal sections, and its section list equals RENEWAL_CAM's without them",
          not any(h in nf["markdown"] for h in RENEWAL_HEADINGS)
          and nf["sections"] == [s for s in nr["sections"] if s not in ("Facility Assessment of Record",
                                                                          "Prior Deal — Condition & Covenant Compliance",
                                                                          "Projection Validation")], (nf["sections"], nr["sections"]))
    st, conduct = call("GET", f"/portfolio/api/portfolio/conduct/obligors/{cp_n['reference']}")
    ac = md_section(nf["markdown"], "## Account conduct (banking summary)") or ""
    if st == 200 and conduct.get("stated"):
        check("FULL_CAM account conduct quotes the core-banking read", "**Core-banking account conduct**" in ac, ac[:300])
    else:
        note = (conduct or {}).get("notStated") if isinstance(conduct, dict) else None
        check("FULL_CAM account conduct states the core-banking read as not stated, with portfolio's own note for this "
              "deal's counterparty", st == 200 and note and f"_Core-banking account conduct: not stated — {note}._" in ac,
              (st, note, ac[:400]))
    check("the old 'conduct feed is not wired' sentence is gone", "not wired" not in ac, ac[:300])

    # B1: another counterparty's copy shows none of the prior deal's rows in its RENEWAL_CAM
    xr = preview(other, "RENEWAL_CAM")
    xseg = md_section(xr["markdown"], RENEWAL_HEADINGS[1]) or ""
    check("another counterparty's RENEWAL_CAM: the prior-deal section reads 'Not stated — not a renewal of this "
          "counterparty ...', names no prior deal and has no table",
          b1 and f"_Not stated — {b1}._" in xseg and "**Prior deal:**" not in xseg
          and not [ln for ln in xseg.split("\n") if ln.startswith("| ")], xseg[:500])
    check("  ... its projection-validation section reads the same reason",
          b1 and f"_Not stated — {b1}._" in (md_section(xr["markdown"], RENEWAL_HEADINGS[2]) or ""),
          (md_section(xr["markdown"], RENEWAL_HEADINGS[2]) or "")[:400])
    check("the prior deal's rows are in the renewal's RENEWAL_CAM (so the absence check below can fail)",
          all(m in rr["markdown"] for m in prior_marks), [m for m in prior_marks if m not in rr["markdown"]][:3])
    check("  ... and none of them anywhere in the other counterparty's RENEWAL_CAM",
          not [m for m in prior_marks if m in xr["markdown"]], [m for m in prior_marks if m in xr["markdown"]][:3])

    # ================================================================== D. byte-identical figures of record
    print("== D. rating, pricing, capital, the assessment of record, routing and the case view are byte-identical ==")
    for r in (prior, renewal, plain_deal, other):
        now = snapshot(r)
        moved = [p for p in SNAP if before[r][p] != now[p]]
        want = {p: (404 if p.endswith("/of-record") and r != renewal else 200) for p in SNAP}
        check(f"every snapshot read answered as expected (200; of-record 404 only where none is confirmed) ({r})",
              all(before[r][p][0] == want[p] for p in SNAP), [(p, before[r][p][0]) for p in SNAP if before[r][p][0] != want[p]])
        check(f"figures of record byte-identical after the packages and previews ({r})", not moved,
              [(p, before[r][p][1][:200], now[p][1][:200]) for p in moved][:2])

    # ================================================================== E. the seeded payload through the API
    print("== E. the seeded RENEWAL_CAM payload re-submitted through the master API is accepted ==")
    st, seeded = call("GET", "/config/api/masters/PROPOSAL_FORMAT/RENEWAL_CAM", actor=None)
    seeded = must(st, seeded, "seeded RENEWAL_CAM")
    check("RENEWAL_CAM is seeded ACTIVE, explicit-pick (no segment), illustrative, and lists the three sections after "
          "account_conduct",
          seeded.get("status") == "ACTIVE" and not seeded["payload"].get("segment")
          and seeded["payload"].get("illustrative") is True
          and [s["key"] for s in seeded["payload"]["sections"]][
              [s["key"] for s in seeded["payload"]["sections"]].index("account_conduct") + 1:][:3] == list(RENEWAL_KEYS),
          seeded.get("payload"))
    st, rec = call("POST", "/config/api/masters/PROPOSAL_FORMAT",
                   {"recordKey": "RENEWAL_CAM", "jurisdiction": None, "payload": seeded["payload"]}, actor="config.maker")
    check("re-submitting the seeded payload is accepted (200, pending approval)", st == 200
          and (rec or {}).get("status") == "PENDING_APPROVAL", (st, rec))
    if st == 200 and rec and rec.get("id"):
        st2, rj = call("POST", f"/config/api/masters/records/{rec['id']}/reject?comment=e2e+renewal+pack+probe",
                       {"reason": "e2e renewal pack probe"}, actor="config.checker")
        check("the probe is rejected, leaving the seeded record of record", st2 == 200, (st2, rj))
    st, again = call("GET", "/config/api/masters/PROPOSAL_FORMAT/RENEWAL_CAM", actor=None)
    check("RENEWAL_CAM of record is unchanged by the probe", st == 200 and dumps(again) == dumps(seeded),
          (st, (again or {}).get("version"), seeded.get("version")))
finally:
    restore_policy()

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
