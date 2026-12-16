#!/usr/bin/env python3
"""
Peer-cohort benchmarking engine — e2e (round-4 Wave 4A).

A cross-cutting, DETERMINISTIC peer engine: for a subject deal it builds a cohort of comparable
booked exposures (segment, then sector where the sample allows) and reports, per metric (PD, LGD,
RWA-density, EAD, RAROC, priced rate), the cohort P25/median/P75 + mean + count and the subject's
value + percentile position, plus the cohort's grade mix. One engine, surfaced on many screens
(Risk Lab / Pricing Lab / Credit Proposal). Advisory — never an authoritative figure.

Proves:
  1. A booked subject (GET /api/peers/{ref}) yields a cohort (basis + size), the six metrics with
     well-ordered P25<=median<=P75, a grade mix, and the subject positioned (percentile in [0,100]).
  2. A pre-booking subject (GET /api/peers?segment=…&pd=…) is benchmarked from supplied metrics
     (Risk/Pricing Lab call this before the deal is booked).
  3. It is advisory + SYSTEM-audited (PEER_COHORT_COMPUTED); it books/moves nothing.

Self-contained: books its own MID_CORPORATE cohort first. Against the gateway on :8080.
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
        with urllib.request.urlopen(req, timeout=40) as r:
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


def fin(v):
    return {"value": v, "sourceDocument": "peer.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def booked_deal(i, revenue, debt, amount):
    """cp -> app -> spread -> confirm -> rate -> confirm -> price -> register. Returns the ref."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Peer Cohort {i} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"PEER{i}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp{i}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.4, "secured": True}, actor="rm.user")
    ref = must(st, app, f"app{i}")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        {"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": fin(revenue), "COGS": fin(revenue * 0.62), "OPERATING_EXPENSES": fin(revenue * 0.18),
            "DEPRECIATION": fin(revenue * 0.04), "INTEREST_EXPENSE": fin(debt * 0.09), "TAX": fin(revenue * 0.02),
            "TOTAL_ASSETS": fin(revenue * 1.2), "CURRENT_ASSETS": fin(revenue * 0.5), "CASH": fin(revenue * 0.1),
            "CURRENT_LIABILITIES": fin(revenue * 0.3), "SHORT_TERM_DEBT": fin(debt * 0.3),
            "LONG_TERM_DEBT": fin(debt * 0.7), "CURRENT_PORTION_LTD": fin(debt * 0.1),
            "NET_WORTH": fin(revenue * 0.55), "CFO": fin(revenue * 0.14)}}]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/pricing", actor="pricing.analyst")
    st, exp = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
    must(st, exp, f"register{i}")
    return ref


print("== 0. Book a comparable MID_CORPORATE cohort (varying leverage/size) ==")
refs = []
for i, (rev, debt, amt) in enumerate([
        (5.0e9, 1.2e9, 2.0e9), (4.0e9, 1.6e9, 2.4e9), (6.0e9, 1.0e9, 1.8e9),
        (3.5e9, 2.0e9, 2.6e9), (7.0e9, 1.4e9, 2.2e9), (4.5e9, 1.8e9, 2.8e9)]):
    refs.append(booked_deal(i, rev, debt, amt))
check("booked a 6-deal MID_CORPORATE cohort", len(refs) == 6, str(refs))

print("== 1. Booked subject: GET /api/peers/{ref} ==")
subj = refs[0]
st, pb = call("GET", f"/portfolio/api/peers/{subj}", actor="portfolio.manager")
pb = must(st, pb, "peers booked")
check("cohort basis resolved", pb.get("basis") in ("SEGMENT+SECTOR", "SEGMENT", "ALL_BOOKED"), pb.get("basis"))
check("cohort excludes the subject (>=5 comparable peers)", pb.get("cohortSize", 0) >= 5, str(pb.get("cohortSize")))
check("advisory flagged", pb.get("advisory") is True, str(pb.get("advisory")))
metrics = {m["metric"]: m for m in (pb.get("metrics") or [])}
for k in ("pd", "lgd", "rwaDensity", "ead", "raroc", "rate"):
    check(f"metric '{k}' present + well-ordered P25<=median<=P75", k in metrics
          and metrics[k]["p25"] <= metrics[k]["p50"] <= metrics[k]["p75"],
          str(metrics.get(k)))
pdm = metrics.get("pd", {})
check("subject positioned on PD (value + percentile in [0,100])",
      pdm.get("subjectValue") is not None and pdm.get("subjectPercentile") is not None
      and 0.0 <= pdm["subjectPercentile"] <= 100.0, str(pdm))
check("cohort grade mix reported", isinstance(pb.get("gradeMix"), list) and len(pb["gradeMix"]) >= 1,
      str(pb.get("gradeMix")))

print("== 2. Pre-booking subject: GET /api/peers?segment=… (Risk/Pricing Lab path) ==")
st, ad = call("GET",
              "/portfolio/api/peers?segment=MID_CORPORATE&sector=MANUFACTURING&grade=BBB"
              "&pd=0.03&lgd=0.4&ead=2000000000&rwa=1600000000&raroc=0.14&rate=0.11&excludeRef=" + subj,
              actor="pricing.analyst")
ad = must(st, ad, "peers adhoc")
adm = {m["metric"]: m for m in (ad.get("metrics") or [])}
check("ad-hoc benchmark positions the supplied PD", adm.get("pd", {}).get("subjectPercentile") is not None,
      str(adm.get("pd")))
check("ad-hoc benchmark positions the supplied RAROC", "raroc" in adm and adm["raroc"].get("subjectValue") is not None,
      str(adm.get("raroc")))

print("== 3. Advisory + SYSTEM-audited (books/moves nothing) ==")
st, aud = call("GET", f"/portfolio/api/audit/subject?type=Application&id={subj}")
aud = aud or []
pev = [e for e in aud if e.get("eventType") == "PEER_COHORT_COMPUTED"]
check("PEER_COHORT_COMPUTED audit event stamped (SYSTEM)",
      len(pev) >= 1 and pev[0].get("actorType") == "SYSTEM",
      str([(e.get("eventType"), e.get("actorType")) for e in aud[:4]]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
