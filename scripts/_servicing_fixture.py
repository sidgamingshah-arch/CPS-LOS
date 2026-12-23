#!/usr/bin/env python3
"""
Theme Q servicing (BDB week 4, lane a): the shared fixture of the servicing suites.

Builds its OWN released, drawn deal through the gateway (as e2e_postdisbursement.py §0 does: counterparty ->
application -> confirmed spread -> rating / capital / pricing -> limit tree -> CPs cleared -> one drawdown released),
with the price of record ACCEPTED (POST /risk/api/risk/{ref}/pricing/accept). It imports no other suite.

Also: the call / check helpers every servicing suite uses, the Python Decimal recompute of the schedule engine
(servicing-schedule/1), the figures-of-record snapshot each suite compares before and after, and the maker-checker
SERVICING_POLICY switch (always restored by the caller in `finally`).
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_HALF_UP, getcontext
from datetime import date

GW = "http://localhost:8080"
getcontext().prec = 34          # DECIMAL128's 34 digits, as the engine computes


class Suite:
    def __init__(self, name):
        self.name = name
        self.passed = 0
        self.failed = 0

    def check(self, label, cond, detail=""):
        if cond:
            self.passed += 1
            print(f"  PASS  {label}")
        else:
            self.failed += 1
            print(f"  FAIL  {label}  {str(detail)[:600]}")
        return cond

    def must(self, st, body, label, status=200):
        if st != status:
            print(f"  ERROR {label}: HTTP {st} {str(body)[:800]}")
            self.finish(force_fail=True)
        return body

    def finish(self, force_fail=False):
        print(f"\n{self.name}: {self.passed} passed, {self.failed} failed")
        sys.exit(1 if (self.failed or force_fail) else 0)


def call(method, path, body=None, actor="rm.user", raw=False, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            if raw:
                return r.status, txt
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        if raw:
            return e.code, txt
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt


def msg(body):
    """The refusal text of an error body (the ApiException message), else the body as text."""
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or body)
    return str(body)


def qs(params):
    return urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})


# ------------------------------------------------------------------ the deal

SPREAD = {"periods": [{"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": {
    k: {"value": v, "sourceDocument": "m", "confidence": 1.0} for k, v in {
        "REVENUE": 4e9, "COGS": 2.6e9, "OPERATING_EXPENSES": 0.6e9, "DEPRECIATION": 0.15e9,
        "INTEREST_EXPENSE": 0.12e9, "TAX": 0.1e9, "TOTAL_ASSETS": 5e9, "CURRENT_ASSETS": 2e9, "CASH": 0.5e9,
        "CURRENT_LIABILITIES": 1.3e9, "SHORT_TERM_DEBT": 0.4e9, "LONG_TERM_DEBT": 1.0e9,
        "CURRENT_PORTION_LTD": 0.15e9, "NET_WORTH": 2.3e9, "CFO": 0.55e9}.items()}}]}


def build_deal(suite, tag, amount=600_000_000, draw=300_000_000, tenor=60, accept_pricing=True, release=True,
               facility_type="TERM_LOAN", structure=None):
    """A deal of its own: returns {ref, fref, cif, drawdownId}. `release=False` stops before any drawdown.
    `structure(ref)`, when given, runs before the spread: more facilities / sublimits, so the limit tree has them."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Servicing {tag} Ltd {int(time.time() * 1000) % 10_000_000}", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"SV-{tag}-{int(time.time() * 1000)}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = suite.must(st, cp, f"{tag}: counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": facility_type,
        "requestedAmount": amount, "currency": "INR", "tenorMonths": tenor, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 0.9, "secured": True}, actor="rm.user")
    app = suite.must(st, app, f"{tag}: application")
    ref = app["reference"]
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    fref = suite.must(st, facs, f"{tag}: facilities")[0]["reference"]
    if structure:
        structure(ref)
    call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    suite.must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"{tag}: rate")
    suite.must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="analyst.user"), f"{tag}: capital")
    st, pr = call("POST", f"/risk/api/risk/{ref}/pricing", actor="analyst.user")
    pr = suite.must(st, pr, f"{tag}: pricing")
    if accept_pricing:
        suite.must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", {"pricingId": pr.get("id")},
                         actor="rm.user"), f"{tag}: accept pricing")
    st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
    cif = suite.must(st, tree, f"{tag}: limit tree")["cif"]
    out = {"ref": ref, "fref": fref, "cif": cif, "drawdownId": None, "pricingId": pr.get("id")}
    if not release:
        return out
    call("POST", f"/decision/api/cps/{ref}/seed", actor="credit.ops")
    st, reg = call("GET", f"/decision/api/cps/{ref}")
    for c in reg or []:
        if c["mandatory"] and c["status"] == "OPEN":
            call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
    if draw:
        out["drawdownId"] = drawdown(suite, ref, fref, draw, f"{tag}: drawdown")
    return out


def drawdown(suite, ref, fref, amount, label):
    st, d = call("POST", f"/decision/api/disbursement/{ref}/request",
                 {"facilityRef": fref, "amount": amount, "currency": "INR", "purpose": "tranche"}, actor="credit.ops")
    d = suite.must(st, d, label + " request")
    suite.must(*call("POST", f"/decision/api/disbursement/{d['id']}/authorize", {}, actor="credit.officer"),
               label + " authorize")
    suite.must(*call("POST", f"/decision/api/disbursement/{d['id']}/release", actor="treasury.ops"),
               label + " release")
    return d["id"]


def repay(suite, ref, fref, principal, interest=0, label="repayment"):
    """Record (loan.ops) and confirm (loan.checker) a manual repayment; returns its id."""
    amount = principal + interest
    st, r = call("POST", f"/decision/api/repayments/{ref}/record", {
        "facilityRef": fref, "amount": amount, "principalComponent": principal, "interestComponent": interest,
        "narrative": label}, actor="loan.ops")
    r = suite.must(st, r, label + " record")
    suite.must(*call("POST", f"/decision/api/repayments/{r['id']}/confirm", actor="loan.checker"),
               label + " confirm")
    return r["id"]


# ------------------------------------------------------------------ figures of record

def snapshot(ref, cif, keep_nodes=None):
    """The figures of record a servicing act must leave byte-identical: rating / capital / pricing (risk summary),
    the origination facilities, the portfolio exposure + ECL, and the limit nodes (all, or those in keep_nodes)."""
    out = {}
    for k, p in [("risk", f"/risk/api/risk/{ref}"),
                 ("facilities", f"/origination/api/applications/{ref}/facilities"),
                 ("exposure", f"/portfolio/api/portfolio/exposures/{ref}"),
                 ("ecl", f"/portfolio/api/portfolio/exposures/{ref}/ecl/latest")]:
        st, b = call("GET", p)
        if isinstance(b, dict) and st >= 400:
            b = {x: b.get(x) for x in ("status", "message")}     # an error body's timestamp is not a figure
        out[k] = (st, b)
    st, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={ref}")
    if isinstance(nodes, list):
        nodes = [{x: n.get(x) for x in ("reference", "status", "sanctionedAmount", "baseAmount", "outstanding",
                                        "cumulativeDrawn", "reserved", "tenorMonths", "currency")}
                 for n in nodes if keep_nodes is None or n.get("reference") in keep_nodes]
    out["limits"] = (st, nodes)
    return json.dumps(out, sort_keys=True, default=str)


# ------------------------------------------------------------------ the engine, recomputed

def minor_units(ccy):
    return {"INR": 2, "USD": 2, "BHD": 3, "JPY": 0, "KWD": 3, "EUR": 2, "AED": 2, "SAR": 2}[ccy]


def q(v, minor):
    return v.quantize(Decimal(1).scaleb(-minor), rounding=ROUND_HALF_UP)


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    import calendar
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def recompute(principal, ccy, rate, method, frequency, tenor, mor, first_due):
    """servicing-schedule/1 in Python Decimal (ROUND_HALF_UP to minor units): a list of row dicts."""
    minor = minor_units(ccy)
    period = {"MONTHLY": 1, "QUARTERLY": 3}[frequency]
    total, m = tenor // period, mor // period
    amort = total - m
    P = q(Decimal(str(principal)), minor)
    rate = Decimal(str(rate))
    r = rate * period / 12
    if method == "EMI":
        raw = P / amort if r == 0 else (P * r) / (1 - 1 / ((1 + r) ** amort))
        level = q(raw, minor)
    elif method == "EQUAL_PRINCIPAL":
        equal = q(P / amort, minor)
    rows, bal = [], P
    zero = q(Decimal(0), minor)
    for k in range(1, total + 1):
        interest = q(bal * rate * period / 12, minor)
        if k <= m:
            prin = zero
        elif k == total:
            prin = bal
        else:
            prin = level - interest if method == "EMI" else (equal if method == "EQUAL_PRINCIPAL" else zero)
            prin = max(prin, zero)
            prin = min(prin, bal)
        rows.append({"n": k, "dueDate": add_months(first_due, (k - 1) * period).isoformat(), "opening": bal,
                     "principal": prin, "interest": interest, "payment": prin + interest, "closing": bal - prin})
        bal = bal - prin
    return rows


def rows_equal(answer_rows, expected_rows):
    """True when every row's figures are numerically equal (and the dates identical); else the first difference."""
    if len(answer_rows) != len(expected_rows):
        return False, f"{len(answer_rows)} rows != {len(expected_rows)}"
    for a, e in zip(answer_rows, expected_rows):
        if a["n"] != e["n"] or a["dueDate"] != e["dueDate"]:
            return False, f"row {e['n']}: {a['n']} {a['dueDate']} != {e['dueDate']}"
        for k in ("opening", "principal", "interest", "payment", "closing"):
            if Decimal(str(a[k])) != e[k]:
                return False, f"row {e['n']} {k}: {a[k]} != {e[k]}"
    return True, ""


# ------------------------------------------------------------------ the servicing policy (maker-checker)

POLICY_PATH = "/config/api/masters/SERVICING_POLICY"


def policy():
    st, b = call("GET", POLICY_PATH + "/DEFAULT")
    return b if st == 200 else None


def set_policy(suite, payload, label):
    """Submit (credit.ops) and approve (policy.officer, else credit.head) a new SERVICING_POLICY/DEFAULT version."""
    st, rec = call("POST", POLICY_PATH, {"recordKey": "DEFAULT", "payload": payload, "comment": label},
                   actor="credit.ops")
    rec = suite.must(st, rec, label + " submit")
    for checker in ("credit.head", "policy.officer", "cro"):
        st, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", {}, actor=checker)
        if st == 200:
            return b
    suite.must(st, b, label + " approve")
