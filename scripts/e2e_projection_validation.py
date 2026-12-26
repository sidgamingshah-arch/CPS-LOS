#!/usr/bin/env python3
"""
Projection validation (week U1, lane c) — risk-service GET /risk/api/risk/{ref}/projection-validation.

A renewed deal's PRIOR deal's latest CONFIRMED projection, against this deal's confirmed spread of record, line by line,
under the governed PROJECTION_VALIDATION_POLICY master (helix-common ProjectionValidationPolicy: run by config's master
gate at submit / approval, and again by the read). Read-only: no row, no audit event, no model call.

Sections:
  0. the seeded policy as shipped: DEFAULT, ACTIVE, illustrative, payload active:false (not in force); the validator's
     400s (unknown key, non-boolean active, a lineClass with no tolerance, a duplicate line) and the seeded payload
     re-submitted unchanged, active:false included, accepted (then rejected, so nothing changes)
  1. the fixture: prior deal P (confirmed spread FY2025, a confirmed projection), renewal N copied from P (confirmed
     spread FY2026, FY2027 and a 6-month stub), and the edge deals
  2. no policy in force (the seed as shipped): NOT_EVALUATED naming the master; unknown reference 404
  3. a probe policy brought into force maker-checker (active:true): N is EVALUATED and every line equals the suite's
     own recomputation from the two sources (pairing by period-end year and 12 months; variance / variancePct HALF_UP)
  4. a probe version moving one tolerance flips exactly that line's flag; minimumPeriods above the evaluated count is
     NOT_EVALUATED with the count
  5. edges: not a renewal (no source; no structure) NOT_EVALUATED; a prior with no confirmed projection NOT_STATED;
     a SIMULATED spread NOT_STATED SIMULATED_SPREAD; an unconfirmed spread NOT_STATED SPREAD_NOT_CONFIRMED; a different
     currency NOT_COMPARABLE with null figures; two 12-month periods ending in one year "ambiguous"
  6. nothing is written: every fixture deal's audit events (risk, origination, decision) and the policy's (config),
     read per subject, and N's rating, pricing, capital, projection and status reads byte-identical across every
     validation read (N has no assessment or decision; those reads are compared as read, an empty list / a 404)
  5b. another borrower's deal copied from P is NOT_EVALUATED: only the same counterparty's prior deal is compared
  finally: the policy line is restored to the payload it held before the suite (a new maker-checker version)
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import ROUND_HALF_UP, Decimal, localcontext

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
JUR = "IN-RBI"
TYPE = "PROJECTION_VALIDATION_POLICY"
BASIS = "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD"
NAME = "e2e_projection_validation"


def call(method, path, body=None, actor="analyst.user", timeout=60, dec=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    load = (lambda t: json.loads(t, parse_float=Decimal)) if dec else json.loads
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (load(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, load(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:900]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:900]}")
        raise SystemExit(2)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or json.dumps(b, default=str))
    return str(b)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


# ------------------------------------------------------------------------------------------ fixtures

def line(v, src=None):
    return {"value": v, "sourceDocument": src or f"pv_{SUF}.pdf", "sourcePage": "P3", "coordinates": "t1",
            "confidence": 0.97}


def period(label, vals, end, months=None, currency="INR", src=None):
    p = {"label": label, "gaap": "IND_AS", "currency": currency, "periodEnd": end,
         "lines": {k: line(v, src) for k, v in vals.items()}}
    if months is not None:
        p["periodMonths"] = months
    return p


def fin(revenue, scale=1.0):
    """A complete statement around a revenue figure (every line the spread's ratios read)."""
    s = revenue / 800e6 * scale
    return {"REVENUE": revenue, "COGS": 560e6 * s, "OPERATING_EXPENSES": 120e6 * s, "DEPRECIATION": 20e6 * s,
            "INTEREST_EXPENSE": 30e6 * s, "TAX": 17.5e6 * s, "TOTAL_ASSETS": 900e6 * s, "CURRENT_ASSETS": 400e6 * s,
            "CASH": 40e6 * s, "CURRENT_LIABILITIES": 350e6 * s, "SHORT_TERM_DEBT": 200e6 * s,
            "LONG_TERM_DEBT": 150e6 * s, "CURRENT_PORTION_LTD": 25e6 * s, "NET_WORTH": 300e6 * s, "CFO": 70e6 * s}


DRIVERS = {"revenue_growth": 0.10, "ebitda_margin": 0.15, "interest_rate": 0.10, "amortisation_pct": 0.10,
           "tax_rate": 0.25, "capex_pct_revenue": 0.05}


CPS = {}   # application reference -> its counterparty (a renewal is the same obligor's next deal)


def new_deal(tag, facility_type="TERM_LOAN", amount=72_000_000, tenor=48, currency="INR", same_as=None):
    if same_as is not None:
        cp = CPS[same_as]
        st, a = call("POST", "/origination/api/applications", {
            "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": facility_type,
            "requestedAmount": amount, "currency": currency, "tenorMonths": tenor,
            "purpose": f"Projection validation {tag}", "collateralType": "PROPERTY",
            "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
        ref = must(st, a, f"application {tag}")["reference"]
        CPS[ref] = cp
        return ref
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"ProjVal {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"PV{tag}{SUF}",
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
         {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
         actor="rm.user")
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": facility_type,
        "requestedAmount": amount, "currency": currency, "tenorMonths": tenor, "purpose": f"Projection validation {tag}",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, a, f"application {tag}")["reference"]
    CPS[ref] = cp
    return ref


def spread(ref, periods, actor="analyst.user"):
    return must(*call("POST", f"/origination/api/applications/{q(ref)}/spread", {"periods": periods}, actor=actor),
                f"spread {ref}")


def confirm_spread(ref):
    return must(*call("POST", f"/origination/api/applications/{q(ref)}/spread/confirm", actor="credit.officer"),
                f"confirm spread {ref}")


def structure(ref):
    return must(*call("POST", f"/origination/api/applications/{q(ref)}/structure", {"structureType": "SINGLE"},
                      actor="rm.user"), f"structure {ref}")


def copy_from(ref, source):
    st, b = call("POST", f"/origination/api/applications/{q(ref)}/structure/copy-from/{q(source)}", {}, actor="rm.user")
    b = must(st, b, f"copy-from {ref} <- {source}")
    return b


def confirm_projection(ref):
    must(*call("GET", f"/risk/api/risk/{q(ref)}/projection"), f"projection view {ref}")
    must(*call("POST", f"/risk/api/risk/{q(ref)}/projection/drivers", {"drivers": DRIVERS}), f"drivers {ref}")
    must(*call("POST", f"/risk/api/risk/{q(ref)}/projection/confirm", actor="credit.officer"), f"confirm projection {ref}")


def validation(ref):
    return call("GET", f"/risk/api/risk/{q(ref)}/projection-validation", dec=True)


def policy_record():
    st, r = call("GET", f"/config/api/masters/{TYPE}/DEFAULT?jurisdiction={q(JUR)}")
    return r if st == 200 else None


def submit(payload, actor="config.admin"):
    return call("POST", f"/config/api/masters/{TYPE}",
                {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload}, actor=actor)


def put_in_force(payload, label):
    st, rec = submit(payload)
    rec = must(st, rec, f"submit {label}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                f"approve {label}")


def in_force(rec):
    """The read's one rule (ProjectionValidationPolicy.inForce): served ACTIVE and payload active not false."""
    return rec is not None and rec.get("status") == "ACTIVE" and (rec.get("payload") or {}).get("active") is not False


def probe_payload(rev_tol="0.10", min_periods=2, scale=4):
    return {"lines": [{"line": "REVENUE", "projectionKey": "REVENUE", "spreadLine": "REVENUE", "lineClass": "REV"},
                      {"line": "EBITDA", "projectionKey": "EBITDA", "spreadLine": "EBITDA", "lineClass": "EARN"},
                      {"line": "TOTAL_DEBT", "projectionKey": "DEBT", "spreadLine": "TOTAL_DEBT",
                       "lineClass": "BAL"}],
            "tolerancePct": {"REV": float(rev_tol), "EARN": 0.20, "BAL": 0.15},
            "minimumPeriods": min_periods, "scale": scale, "basis": BASIS, "illustrative": False, "active": True}


def audit_of(svc, subject_id):
    """The ids of the audit events this service holds on one subject id (any subject type). Scoped to the subject, so
    a background sweep on other subjects cannot add to it; a new event is the newest, so it is always inside the
    search's latest-1000 window and an added event cannot hide."""
    st, b = call("GET", f"/{svc}/api/audit?subjectId={q(subject_id)}&limit=1000")
    if st != 200 or not isinstance(b, list):
        return f"unreadable {st}"
    return sorted(e.get("id") for e in b)


def iso_year(s):
    try:
        return datetime.date.fromisoformat(str(s)[:10]).year
    except Exception:
        return None


def recompute(policy, chain_prior, sor_prior, sor_actual):
    """The suite's own computation of every line, from the two sources (the prior's version chain and spread of
    record, this deal's spread of record) and the policy payload."""
    confirmed = [v for v in chain_prior["versions"] if v["status"] == "CONFIRMED"]
    pv = max(confirmed, key=lambda v: v["versionNo"])
    base = [p for p in sor_prior["periods"] if p["ordinal"] == 0][0]
    base_year, ccy = iso_year(base["periodEnd"]), base["currency"]
    scale = int(policy["scale"])
    quant = Decimal(1).scaleb(-scale)
    out = []
    for y in sorted(pv["years"], key=lambda y: y["year"]):
        cal = base_year + y["year"]
        cands = [p for p in sor_actual["periods"] if p.get("periodMonths") == 12 and iso_year(p.get("periodEnd")) == cal]
        for ln in policy["lines"]:
            tol = Decimal(str(policy["tolerancePct"][ln["lineClass"]]))
            e = {"line": ln["line"], "period": str(cal), "tolerancePct": tol}
            proj = y["values"].get(ln["projectionKey"])
            proj = None if proj is None else Decimal(str(proj))
            if len(cands) != 1:
                e.update(status="NOT_STATED", projected=proj, actual=None)
            elif cands[0]["currency"] != ccy:
                e.update(status="NOT_COMPARABLE", projected=None, actual=None)
            else:
                act = cands[0]["values"].get(ln["spreadLine"])
                act = None if act is None else Decimal(str(act))
                e.update(projected=proj, actual=act)
                if proj is None or act is None:
                    e["status"] = "NOT_STATED"
                else:
                    raw = act - proj
                    e["variance"] = raw.quantize(quant, rounding=ROUND_HALF_UP)
                    if proj == 0:
                        e["status"] = "NOT_STATED"
                    else:
                        with localcontext() as c:
                            c.prec = 34
                            exact = raw / abs(proj)
                        e["variancePct"] = exact.quantize(quant, rounding=ROUND_HALF_UP)
                        # the flag compares the EXACT percentage, never the rounded figure shown
                        e["withinTolerance"] = abs(exact) <= tol
                        e["status"] = "WITHIN_TOLERANCE" if abs(exact) <= tol else "OUTSIDE_TOLERANCE"
            out.append(e)
    return pv, base_year, ccy, out


def same_line(mine, got):
    for k in ("line", "period", "status"):
        if mine.get(k) != got.get(k):
            return False, k
    for k in ("projected", "actual", "variance", "variancePct", "tolerancePct"):
        a, b = mine.get(k), got.get(k)
        if a is None and b is None:
            continue
        if a is None or b is None or Decimal(str(a)) != Decimal(str(b)):
            return False, k
    if mine.get("withinTolerance") != got.get("withinTolerance"):
        return False, "withinTolerance"
    return True, None


def safety(ref):
    """N's figures and decisions of record as read: rating, capital, pricing, assessment, projection, status."""
    st, s = call("GET", f"/risk/api/risk/{q(ref)}")
    st2, r = call("GET", f"/risk/api/risk/{q(ref)}/rating")
    st3, asv = call("GET", f"/risk/api/assessments/{q(ref)}")
    st4, pv = call("GET", f"/risk/api/risk/{q(ref)}/projection/versions")
    st5, app = call("GET", f"/origination/api/applications/{q(ref)}")
    st6, dec = call("GET", f"/decision/api/decisions/{q(ref)}")
    s = s if isinstance(s, dict) else {}
    return {"rating": s.get("rating"), "capital": s.get("capital"), "pricing": s.get("pricing"),
            "ratingRead": r if st2 == 200 else st2, "assessments": asv if st3 == 200 else st3,
            "projectionVersions": pv if st4 == 200 else st4,
            "status": (app or {}).get("status") if st5 == 200 else st5,
            "decisions": dec if st6 == 200 else st6}


# ------------------------------------------------------------------------------------------ the suite

def main():
    original = policy_record()
    print("== 0. The seeded policy, and the validator ==")
    check("the seeded PROJECTION_VALIDATION_POLICY/DEFAULT is served (global, ACTIVE)",
          original is not None and original.get("status") == "ACTIVE", original)
    if original is None:
        raise SystemExit(2)
    seeded = original["payload"]
    if in_force(original):
        print("  NOTE  the policy line is in force at start (a bank version, or a prior run's probe); "
              "the shipped-seed checks below read the history's first version")
    st, hist = call("GET", f"/config/api/masters/{TYPE}/DEFAULT/history")
    hist = hist if st == 200 and isinstance(hist, list) else []
    first = min(hist, key=lambda r: r["version"]) if hist else original
    ship = first["payload"]
    check("the shipped seed is illustrative and NOT in force (ACTIVE record, payload active:false)",
          first.get("version") == 1 and ship.get("illustrative") is True and ship.get("active") is False
          and ship.get("basis") == BASIS, first)
    check("the shipped seed names its lines explicitly (projectionKey -> spreadLine, every class with a tolerance)",
          all(set(l) == {"line", "projectionKey", "spreadLine", "lineClass"}
              and l["lineClass"] in ship["tolerancePct"] for l in ship.get("lines", [])) and ship.get("lines"), ship)

    bad_cases = [
        ("an unknown key", dict(ship, colour="red"), "colour"),
        ("a non-boolean active", dict(ship, active="yes"), "active must be true or false"),
        ("a lineClass with no tolerance",
         dict(ship, lines=ship["lines"] + [{"line": "CFO", "projectionKey": "CFO", "spreadLine": "CFO",
                                            "lineClass": "CASH"}]), "has no tolerance"),
        ("a duplicate line", dict(ship, lines=ship["lines"] + [dict(ship["lines"][0])]), "more than once"),
        ("an unknown line field", dict(ship, lines=[dict(ship["lines"][0], guess=True)]), "guess"),
        ("a scale above 8", dict(ship, scale=9), "scale"),
        ("a negative tolerance", dict(ship, tolerancePct=dict(ship["tolerancePct"],
                                                              **{ship["lines"][0]["lineClass"]: -0.1})),
         "at least 0"),
        ("a lineClass with surrounding spaces (read back, it would match no tolerance)",
         dict(ship, lines=[dict(ship["lines"][0], lineClass=" " + ship["lines"][0]["lineClass"] + " ")]
              + ship["lines"][1:]), "surrounding spaces"),
        ("a tolerance class with surrounding spaces",
         dict(ship, tolerancePct={(" " + k + " "): v for k, v in ship["tolerancePct"].items()}), "surrounding spaces"),
    ]
    def reject_if_accepted(st, b):
        # A refusal that did not happen must not leave a pending record behind on the shared stack.
        if st == 200 and isinstance(b, dict) and b.get("id"):
            call("POST", f"/config/api/masters/records/{b['id']}/reject?comment=e2e", actor="config.checker")

    for label, payload, needle in bad_cases:
        st, b = submit(payload)
        check(f"the validator refuses {label} (400 naming it)", st == 400 and needle in msg(b), f"{st} {msg(b)}")
        reject_if_accepted(st, b)
    st, b = call("POST", f"/config/api/masters/{TYPE}",
                 {"recordKey": "OTHER", "jurisdiction": None, "payload": ship}, actor="config.admin")
    check("a record key other than DEFAULT is refused (400)", st == 400 and "DEFAULT" in msg(b), f"{st} {msg(b)}")
    reject_if_accepted(st, b)
    st, b = submit(ship)
    check("the seeded payload re-submitted unchanged (active:false included) is accepted",
          st == 200 and b.get("status") == "PENDING_APPROVAL", f"{st} {msg(b)}")
    if st == 200:
        must(*call("POST", f"/config/api/masters/records/{b['id']}/reject?comment=e2e", actor="config.checker"),
             "reject the re-submitted seed")

    print("\n== 1. The fixture: prior deal P, renewal N, the edge deals ==")
    ref_p = new_deal("P")
    spread(ref_p, [period("FY2025", fin(800e6), "2025-03-31"), period("FY2024", fin(720e6), "2024-03-31")])
    confirm_spread(ref_p)
    structure(ref_p)
    confirm_projection(ref_p)
    st, chain_p = call("GET", f"/risk/api/risk/{q(ref_p)}/projection/versions", dec=True)
    chain_p = must(st, chain_p, "projection versions P")
    check("P holds a CONFIRMED projection version", any(v["status"] == "CONFIRMED" for v in chain_p["versions"]),
          chain_p)

    ref_n = new_deal("N", same_as=ref_p)
    cp = copy_from(ref_n, ref_p)
    check("N is a renewal of P (copy-from records copiedFromReference)",
          cp["structure"]["copiedFromReference"] == ref_p, cp.get("structure"))
    # FY2026 revenue +5% on year 1 (880m), FY2027 +25% on year 2 (968m); a 6-month stub ending 2027-09-30 is not a
    # 12-month period, so it never pairs (2027 has exactly one candidate).
    spread(ref_n, [period("H1FY2028", fin(605e6, 0.5), "2027-09-30", months=6),
                   period("FY2027", fin(1210e6), "2027-03-31", months=12),
                   period("FY2026", fin(924e6), "2026-03-31")])
    confirm_spread(ref_n)
    must(*call("POST", f"/risk/api/risk/{q(ref_n)}/rate", actor="analyst.user"), "rate N")
    st, sa = call("GET", f"/risk/api/risk/{q(ref_n)}/scoring-approval")
    who = {"RM_HEAD": "rm.head", "CREDIT_OFFICER": "credit.officer", "CREDIT_COMMITTEE": "credit.committee"}.get(
        str((sa or {}).get("requiredAuthority")), "cro")
    call("POST", f"/risk/api/risk/{q(ref_n)}/rating/confirm", actor=who)
    must(*call("POST", f"/risk/api/risk/{q(ref_n)}/capital", actor="analyst.user"), "capital N")
    must(*call("POST", f"/risk/api/risk/{q(ref_n)}/pricing", actor="rm.user"), "pricing N")

    ref_x = new_deal("X")                       # no structure at all
    ref_q = new_deal("Q")                       # a prior with a structure but no projection
    structure(ref_q)
    ref_w = new_deal("W", same_as=ref_q)
    copy_from(ref_w, ref_q)
    ref_s = new_deal("S", same_as=ref_p)                     # SIMULATED, then unconfirmed
    copy_from(ref_s, ref_p)
    spread(ref_s, [period("FY2026", fin(924e6), "2026-03-31", src="SIMULATED")])
    ref_u = new_deal("U", currency="USD", same_as=ref_p)       # a different currency
    copy_from(ref_u, ref_p)
    spread(ref_u, [period("FY2026", fin(11e6), "2026-03-31", currency="USD")])
    confirm_spread(ref_u)
    ref_a = new_deal("A", same_as=ref_p)                     # two 12-month periods ending in 2026
    copy_from(ref_a, ref_p)
    spread(ref_a, [period("CY2026", fin(950e6), "2026-12-31"), period("FY2026", fin(924e6), "2026-03-31")])
    confirm_spread(ref_a)
    ref_d = new_deal("D")                       # ANOTHER borrower's deal copied from P: never compared with P
    copy_from(ref_d, ref_p)
    spread(ref_d, [period("FY2026", fin(924e6), "2026-03-31")])
    confirm_spread(ref_d)

    restore_to = original["payload"]
    try:
        print("\n== 2. No policy in force (the seed as shipped) ==")
        if in_force(policy_record()):
            put_in_force(dict(ship), "the shipped seed, so the line is not in force")
        rec = policy_record()
        check("the record the read resolves is ACTIVE with payload active:false (not in force by the one rule)",
              rec and rec["status"] == "ACTIVE" and not in_force(rec), rec)
        before = safety(ref_n)
        st, v = validation(ref_n)
        check("no policy in force: 200 NOT_EVALUATED naming PROJECTION_VALIDATION_POLICY, no lines",
              st == 200 and v["status"] == "NOT_EVALUATED" and TYPE in v["reason"] and "active: false" in v["reason"]
              and v["lines"] == [], f"{st} {v}")
        check("  ... and the record it ran under is named (recordKey + version)",
              v["policy"] == {"recordKey": "DEFAULT", "version": rec["version"]}, v.get("policy"))
        st, v = validation(f"HLX-NO-SUCH-{SUF}")
        check("an unknown reference is 404", st == 404, f"{st} {v}")

        print("\n== 3. A probe policy in force: N is EVALUATED, every line recomputed ==")
        probe = put_in_force(probe_payload(), "probe policy v-A")
        check("the probe version is ACTIVE with active:true (in force)", in_force(probe), probe)
        st, v = validation(ref_n)
        v = must(st, v, "validation N")
        st, sor_p = call("GET", f"/origination/api/applications/{q(ref_p)}/spread-of-record", dec=True)
        st2, sor_n = call("GET", f"/origination/api/applications/{q(ref_n)}/spread-of-record", dec=True)
        must(st, sor_p, "spread of record P")
        must(st2, sor_n, "spread of record N")
        pv, base_year, ccy, mine = recompute(probe["payload"], chain_p, sor_p, sor_n)
        check("N is EVALUATED (2 periods: 2026 and 2027) in INR", v["status"] == "EVALUATED" and v["currency"] == "INR"
              and "2026" in v["reason"] and "2027" in v["reason"], v.get("reason"))
        check("the basis names P's confirmed projection version and N's confirmed spread version",
              v["basis"]["projection"] == {"reference": ref_p, "versionNo": pv["versionNo"],
                                           "confirmedBy": pv["confirmedBy"]}
              and v["basis"]["actual"] == {"reference": ref_n, "spreadVersionNo": sor_n["confirmedVersionNo"]},
              v.get("basis"))
        check("the policy block names the probe version", v["policy"] == {"recordKey": "DEFAULT",
                                                                          "version": probe["version"]}, v["policy"])
        check("year index 1 is P's base year (FY2025, periodEnd 2025) + 1", base_year == 2025
              and v["lines"][0]["period"] == "2026", (base_year, v["lines"][:1]))
        check("one line per projected year per policy line", len(v["lines"]) == len(mine), (len(v["lines"]), len(mine)))
        bad = []
        for m_, g in zip(mine, v["lines"]):
            ok, k = same_line(m_, g)
            if not ok:
                bad.append((k, m_, g))
        check("every line equals the suite's own recomputation from both sources", not bad and len(mine) > 0, bad[:3])
        by = {(l["line"], l["period"]): l for l in v["lines"]}
        rev26, rev27 = by[("REVENUE", "2026")], by[("REVENUE", "2027")]
        check("REVENUE 2026 is +5% (within 10%), REVENUE 2027 is +25% (outside)",
              rev26["variancePct"] == Decimal("0.0500") and rev26["withinTolerance"] is True
              and rev27["variancePct"] == Decimal("0.2500") and rev27["withinTolerance"] is False, (rev26, rev27))
        check("  ... variance = actual - projected (not the reverse)",
              Decimal(str(rev26["variance"])) == Decimal(str(rev26["actual"])) - Decimal(str(rev26["projected"]))
              and Decimal(str(rev26["variance"])) > 0, rev26)
        later = [l for l in v["lines"] if int(l["period"]) >= 2028]
        check("a projected year with no 12-month actual period is NOT_STATED 'no actual period for Y' (the 6-month "
              "stub never pairs)", later and all(l["status"] == "NOT_STATED" and l["reason"].startswith(
                  "no actual period for " + l["period"]) and l["variance"] is None for l in later), later[:2])

        print("\n== 4. One tolerance moved flips exactly that line; minimumPeriods ==")
        flags_a = {k: l["withinTolerance"] for k, l in by.items()}
        put_in_force(probe_payload(rev_tol="0.30"), "probe policy v-B (REV tolerance 0.30)")
        st, v2 = validation(ref_n)
        v2 = must(st, v2, "validation N v-B")
        flags_b = {(l["line"], l["period"]): l["withinTolerance"] for l in v2["lines"]}
        flipped = [k for k in flags_a if flags_a[k] != flags_b.get(k)]
        check("moving the REV tolerance to 0.30 flips exactly REVENUE 2027", flipped == [("REVENUE", "2027")], flipped)
        check("  ... and every figure is unchanged (only the flag and the tolerance moved)",
              all(canon({k2: l[k2] for k2 in ("projected", "actual", "variance", "variancePct")})
                  == canon({k2: by[(l["line"], l["period"])][k2] for k2 in ("projected", "actual", "variance",
                                                                            "variancePct")})
                  for l in v2["lines"]), "")
        put_in_force(probe_payload(min_periods=3), "probe policy v-C (minimumPeriods 3)")
        st, v3 = validation(ref_n)
        check("minimumPeriods 3 with 2 evaluated periods is NOT_EVALUATED with the count (lines still shown)",
              st == 200 and v3["status"] == "NOT_EVALUATED" and v3["reason"].startswith("2 period(s)")
              and len(v3["lines"]) == len(mine), f"{st} {v3.get('reason')}")
        put_in_force(probe_payload(scale=2), "probe policy v-D (scale 2)")
        st, v4 = validation(ref_n)
        r = {(l["line"], l["period"]): l for l in v4["lines"]}[("REVENUE", "2026")]
        check("scale 2 rounds variance and variancePct to 2 places HALF_UP",
              str(r["variancePct"]) == "0.05" and Decimal(str(r["variance"])).as_tuple().exponent == -2, r)
        # Exact, not rounded: REVENUE 2026 is exactly +5%. At scale 0 it is SHOWN as 0, which a 4.99% tolerance would
        # pass if the rounded figure were compared; the exact 0.05 is outside it.
        put_in_force(probe_payload(rev_tol="0.0499", scale=0), "probe policy v-E (REV 0.0499, scale 0)")
        st, v5 = validation(ref_n)
        r = {(l["line"], l["period"]): l for l in v5["lines"]}[("REVENUE", "2026")]
        check("the tolerance compares the EXACT percentage: +5% shown as 0 at scale 0 is OUTSIDE a 4.99% tolerance",
              st == 200 and Decimal(str(r["variancePct"])) == 0 and r["withinTolerance"] is False
              and r["status"] == "OUTSIDE_TOLERANCE", r)
        put_in_force(probe_payload(), "probe policy v-A again")

        print("\n== 5. Edges ==")
        st, v = validation(ref_p)
        check("P itself (a structure, no source): NOT_EVALUATED 'not a renewal'",
              st == 200 and v["status"] == "NOT_EVALUATED" and v["reason"].startswith("not a renewal"), f"{st} {v}")
        st, v = validation(ref_x)
        check("a deal with no structure: NOT_EVALUATED 'not a renewal'",
              st == 200 and v["status"] == "NOT_EVALUATED" and v["reason"].startswith("not a renewal"), f"{st} {v}")
        st, v = validation(ref_w)
        check("a prior with no confirmed projection: NOT_STATED 'the prior deal has no confirmed projection'",
              st == 200 and v["status"] == "NOT_STATED" and "the prior deal has no confirmed projection" in v["reason"]
              and v["basis"]["projection"]["reference"] == ref_q, f"{st} {v}")
        st, v = validation(ref_s)
        check("a SIMULATED spread: NOT_STATED SIMULATED_SPREAD, no lines",
              st == 200 and v["status"] == "NOT_STATED" and v["reason"].startswith("SIMULATED_SPREAD")
              and v["lines"] == [], f"{st} {v}")
        spread(ref_s, [period("FY2026", fin(924e6), "2026-03-31")])
        st, v = validation(ref_s)
        check("an unconfirmed spread: NOT_STATED SPREAD_NOT_CONFIRMED, spreadVersionNo null",
              st == 200 and v["status"] == "NOT_STATED" and v["reason"].startswith("SPREAD_NOT_CONFIRMED")
              and v["basis"]["actual"]["spreadVersionNo"] is None, f"{st} {v}")
        st, v = validation(ref_u)
        u26 = [l for l in (v.get("lines") or []) if l["period"] == "2026"]
        check("a period in another currency: NOT_COMPARABLE with null figures (nothing converted)",
              st == 200 and u26 and all(l["status"] == "NOT_COMPARABLE" and l["projected"] is None
                                        and l["actual"] is None and l["variance"] is None
                                        and l["variancePct"] is None and l["withinTolerance"] is None
                                        and "USD" in l["reason"] for l in u26), f"{st} {u26}")
        check("  ... and the deal is NOT_EVALUATED (0 periods evaluated)",
              v["status"] == "NOT_EVALUATED" and v["reason"].startswith("0 period(s)"), v.get("reason"))
        st, v = validation(ref_a)
        a26 = [l for l in (v.get("lines") or []) if l["period"] == "2026"]
        check("two 12-month periods ending in 2026: NOT_STATED 'ambiguous', never a guess",
              st == 200 and a26 and all(l["status"] == "NOT_STATED" and l["reason"].startswith("ambiguous")
                                        and l["actual"] is None for l in a26), f"{st} {a26}")

        st, v = validation(ref_d)
        check("another counterparty's deal copied from P: NOT_EVALUATED 'not a renewal of this counterparty', no lines",
              st == 200 and v["status"] == "NOT_EVALUATED"
              and v["reason"].startswith("not a renewal of this counterparty") and v["lines"] == []
              and (v.get("basis") or {}).get("projection") is None, f"{st} {v}")

        print("\n== 6. Nothing is written ==")
        for i in range(3):
            validation(ref_n)
        after = safety(ref_n)
        # The suite's own writes between the two safety snapshots are master versions (config) and the edge
        # fixtures' spreads, none of them on N; the audit comparison is across a pure burst of validation reads.
        refs = (ref_n, ref_p, ref_x, ref_q, ref_w, ref_s, ref_u, ref_a, ref_d)
        subjects = [(svc, r) for svc in ("risk", "origination", "decision") for r in refs]
        subjects += [("config", TYPE), ("config", f"{TYPE}/DEFAULT"), ("config", "DEFAULT")]
        audit_r0 = {f"{svc}:{r}": audit_of(svc, r) for svc, r in subjects}
        for ref in refs + (f"HLX-NO-SUCH-{SUF}",):
            validation(ref)
        audit_r1 = {f"{svc}:{r}": audit_of(svc, r) for svc, r in subjects}
        check("every fixture deal's audit events (risk, origination, decision) and the policy's (config) are "
              "identical across a burst of validation reads",
              audit_r0 == audit_r1 and not any(str(x).startswith("unreadable") for x in audit_r0.values()),
              {k: (audit_r0[k], audit_r1[k]) for k in audit_r0 if audit_r0[k] != audit_r1[k]})
        check("  ... and the comparison is not of empty reads (N's own trail on risk holds events)",
              isinstance(audit_r0[f"risk:{ref_n}"], list) and len(audit_r0[f"risk:{ref_n}"]) > 0,
              audit_r0[f"risk:{ref_n}"])
        # N has no assessment run and no credit decision, so those two reads are compared as read (an empty list, a
        # 404): stated here rather than claimed as evidence; the figures of record below are the evidence.
        for k in ("rating", "capital", "pricing", "ratingRead", "assessments", "projectionVersions", "status",
                  "decisions"):
            check(f"N's {k} of record is byte-identical across every validation read",
                  canon(before[k]) == canon(after[k]), (before[k], after[k]))
        check("N's rating, capital and pricing of record exist (the comparison is not of two empty reads)",
              before["rating"] is not None and before["capital"] is not None and before["pricing"] is not None,
              before)
    finally:
        try:
            cur = policy_record()
            if cur is not None and canon(cur["payload"]) != canon(restore_to):
                put_in_force(restore_to, "restore the policy line")
            print("  (policy line restored to its payload at start)")
        except SystemExit:
            check("the policy line is restored to its payload at start", False, "the restore was refused")


if __name__ == "__main__":
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    print(f"== {NAME}: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if (FAIL or code) else 0)
