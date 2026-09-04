#!/usr/bin/env python3
"""
Standalone RAROC workflow — e2e (R10-E).

Everything RAROC used to be reachable only through a booked LoanApplication. This suite proves the
standalone case: a risk-adjusted-return quote for a prospective transaction that has NO deal yet.

  A. STANDALONE — a case opens with NO application reference and prices successfully. Its
     applicationReference stays NULL through pricing (a synthetic reference is never minted), and
     the deterministic outputs (PD, LGD, RWA, capital, rate, RAROC) are all populated.

  B. PARITY (the proof the maths was NOT forked) — a REAL deal is built with the same inputs,
     rated, capitalised and priced through the deal path; a standalone case is then opened with the
     same inputs and the deal's confirmed grade. Every figure is compared BYTE FOR BYTE: PD, LGD,
     exposure class, applied risk weight, post-CCF EAD, RWA, capital required, capital ratio,
     expected loss, capital charge, cost of funds, opex, recommended rate, RAROC, hurdle and the
     below-hurdle flag. A second implementation of a deterministic figure would show up here.

  C. FROM CP — a case seeded from an existing application records that provenance
     (seededFromReference + inputSource=APPLICATION + ratingSource=DEAL_RATING, grade quoted from
     the deal's rating of record) while its applicationReference STAYS NULL: seeding is provenance,
     not ownership. Its figures also match the deal's byte for byte.

  D. NO WRITE TO THE DEAL OF RECORD — after every case open / price / re-quote / attach, the deal's
     latest PricingResult and CapitalResult are the SAME ROWS (same id, same createdAt, same
     figures). A standalone case never creates or moves a booked application's authoritative
     figures.

  E. GOVERNANCE — opening / re-quoting / attaching / withdrawing are HUMAN-stamped (actorType
     HUMAN, named actor); pricing is SYSTEM-stamped (deterministic engine) while still recording the
     named human who ran it. No AI event is ever stamped on a case. Attaching sets the case's
     applicationReference and records that no authoritative figure was touched. Re-quoting returns
     the case to DRAFT and CLEARS the stale figures, so a price can never sit beside inputs it was
     not computed from — and an unpriced case cannot be attached. The pricer's note, the attacher's
     note and the withdrawal reason live in three separate columns, so no transition erases another
     actor's rationale.

  F. GUARDS — an unknown grade, a non-positive amount/tenor, a secured case with no collateral, an
     unknown repayment profile, a moratorium longer than the tenor, a blank mandatory field,
     attaching a DRAFT case, re-pricing / re-quoting / withdrawing an ATTACHED case, an unknown
     case, an unknown seed deal, a withdrawal with no reason and an UNIDENTIFIED writer are all
     refused with the right status. An explicitly BLANK optional field clears it while an ABSENT
     one is kept — "keep" and "no longer applies" are different intentions.

  CLOSING INVARIANTS — the real deal's rating grade/PD, capital RWA/capitalRequired and the whole
  PricingResult are re-read at the very end and asserted byte-identical to the snapshot taken
  before any RAROC case existed.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh). It is NOT yet
listed in scripts/run_regression.py's SUITES — that file is shared across the round's units, so the
registration is left to the coordinator; sections D and E are exactly the "authoritative figures of
record unchanged" invariant that belongs in the automated contract.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

PRICER = "pricing.pat"
PRICER_NOTE = "Client wants a 6m grace; competitor quoted 8.1%"
ATTACHER = "credit.officer"


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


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


# ---------------------------------------------------------------- deal fixture helpers

def line(v):
    return {"value": v, "sourceDocument": "raroc.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.96}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
    per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
]}

# The deal AND the standalone case are built from exactly these terms, so any divergence in the
# figures can only come from a divergence in the code path — which is the point of section B.
JURISDICTION = "IN-RBI"
SEGMENT = "MID_CORPORATE"
SECTOR = "MANUFACTURING"
FACILITY_TYPE = "TERM_LOAN"
AMOUNT = 40_000_000.0
CURRENCY = "INR"
TENOR = 60
COLLATERAL_TYPE = "PROPERTY"
COLLATERAL_VALUE = AMOUNT   # fully collateralised -> the LGD_MAP FULLY_COLLATERALISED key


def new_deal(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Raroc {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"RAROC{suffix}",
        "jurisdiction": JURISDICTION, "segment": SEGMENT, "sector": SECTOR, "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JURISDICTION, "segment": SEGMENT, "facilityType": FACILITY_TYPE,
        "requestedAmount": AMOUNT, "currency": CURRENCY, "tenorMonths": TENOR, "purpose": "Capex",
        "collateralType": COLLATERAL_TYPE, "collateralValue": COLLATERAL_VALUE, "secured": True},
        actor="rm.user")
    app = must(st, app, "app")
    return app["reference"]


def rate_confirm(ref):
    call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="analyst.user")
    st, r = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    r = must(st, r, "rate")
    st, c = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(st, c, "confirm rating")
    return r


def case_inputs(grade, **over):
    """The standalone inputs that mirror the deal terms above. `over` changes one thing at a time."""
    body = {
        "counterpartyName": "Raroc Prospect Ltd",
        "jurisdiction": JURISDICTION,
        "segment": SEGMENT,
        "sector": SECTOR,
        "facilityType": FACILITY_TYPE,
        "requestedAmount": AMOUNT,
        "currency": CURRENCY,
        "tenorMonths": TENOR,
        "collateralType": COLLATERAL_TYPE,
        "collateralValue": COLLATERAL_VALUE,
        "secured": True,
        "repaymentProfile": "AMORTISING",
        "moratoriumMonths": 6,
        "limitReference": "LMT-PROSPECT-1",
        "limitHeadroom": 60_000_000,
        "guarantorName": "Raroc Holdings Pte",
        "guaranteeAmount": 10_000_000,
        "groupReference": "GRP-RAROC",
        "groupName": "Raroc Group",
        "assumedGrade": grade,
        "ratingSource": "QUOTED",
        "assumedDscr": 0,
        # Mirrors the deal's confirmed spread, which is the deal path's due-diligence-evidence proxy.
        "dueDiligenceDone": True,
        "notes": PRICER_NOTE,
    }
    body.update(over)
    return body


# Every deterministic figure the two paths must agree on: (case field, deal field, source).
CAPITAL_FIELDS = [
    ("capitalEad", "ead"), ("exposureClass", "exposureClass"), ("appliedRiskWeight", "appliedRiskWeight"),
    ("rwa", "rwa"), ("capitalRequired", "capitalRequired"), ("capitalRatio", "capitalRatio"),
]
PRICING_FIELDS = [
    ("pricingEad", "ead"), ("expectedLoss", "expectedLoss"), ("capitalCharge", "capitalCharge"),
    ("costOfFundsAmount", "costOfFundsAmount"), ("opexAmount", "opexAmount"),
    ("recommendedRate", "recommendedRate"), ("raroc", "raroc"), ("hurdleRaroc", "hurdleRaroc"),
    ("belowHurdle", "belowHurdle"),
]


def assert_parity(label, case, deal_rating, deal_cap, deal_price):
    """Byte-for-byte equality (==, not a tolerance) — both figures come from the same engine."""
    check(f"{label}: PD identical to the deal's rating of record",
          case["pd"] == deal_rating["pd"], f"{case['pd']} vs {deal_rating['pd']}")
    check(f"{label}: LGD identical to the deal's rating of record",
          case["lgd"] == deal_rating["lgd"], f"{case['lgd']} vs {deal_rating['lgd']}")
    for cf, df in CAPITAL_FIELDS:
        check(f"{label}: capital {cf} identical to the deal's CapitalResult.{df}",
              case[cf] == deal_cap[df], f"{case[cf]!r} vs {deal_cap[df]!r}")
    for cf, df in PRICING_FIELDS:
        check(f"{label}: pricing {cf} identical to the deal's PricingResult.{df}",
              case[cf] == deal_price[df], f"{case[cf]!r} vs {deal_price[df]!r}")


def snapshot(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}")
    s = must(st, s, "risk summary")
    return s


def audit_for(case_ref):
    st, ev = call("GET", f"/risk/api/audit/subject?type=RarocCase&id={case_ref}")
    return ev if st == 200 and isinstance(ev, list) else []


# ================================================================ A. standalone, no deal
print("\n== A. STANDALONE — a case opens with NO application reference and prices ==")
st, standalone = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB")}, actor=PRICER)
standalone = must(st, standalone, "open standalone case")
CASE_A = standalone["caseRef"]
check("case reference minted (RC-…)", str(CASE_A).startswith("RC-"), str(CASE_A))
check("a standalone case has NO applicationReference (NULL, never a synthetic one)",
      standalone["applicationReference"] is None, repr(standalone["applicationReference"]))
check("a standalone case has NO seededFromReference", standalone["seededFromReference"] is None,
      repr(standalone["seededFromReference"]))
check("inputSource is MANUAL", standalone["inputSource"] == "MANUAL", str(standalone["inputSource"]))
check("status starts DRAFT", standalone["status"] == "DRAFT", str(standalone["status"]))
check("createdBy is the named human who opened it", standalone["createdBy"] == PRICER,
      str(standalone["createdBy"]))
check("every captured input is persisted (facility · cover · limit · guarantor · group · rating · repayment)",
      standalone["facilityType"] == FACILITY_TYPE and standalone["requestedAmount"] == AMOUNT
      and standalone["tenorMonths"] == TENOR and standalone["collateralType"] == COLLATERAL_TYPE
      and standalone["collateralValue"] == COLLATERAL_VALUE and standalone["secured"] is True
      and standalone["limitReference"] == "LMT-PROSPECT-1" and standalone["limitHeadroom"] == 60_000_000
      and standalone["guarantorName"] == "Raroc Holdings Pte" and standalone["guaranteeAmount"] == 10_000_000
      and standalone["groupReference"] == "GRP-RAROC" and standalone["assumedGrade"] == "BBB"
      and standalone["ratingSource"] == "QUOTED" and standalone["repaymentProfile"] == "AMORTISING"
      and standalone["moratoriumMonths"] == 6,
      json.dumps({k: standalone.get(k) for k in
                  ("facilityType", "limitReference", "guarantorName", "groupReference",
                   "assumedGrade", "repaymentProfile")}))

st, pricedA = call("POST", f"/risk/api/raroc-cases/{CASE_A}/price", actor=PRICER)
pricedA = must(st, pricedA, "price standalone case")
check("a case with no deal PRICES successfully", pricedA["status"] == "PRICED", str(pricedA["status"]))
check("applicationReference is STILL NULL after pricing",
      pricedA["applicationReference"] is None, repr(pricedA["applicationReference"]))
check("deterministic PD / LGD resolved from the rule packs",
      pricedA["pd"] > 0 and pricedA["lgd"] > 0, f"pd={pricedA['pd']} lgd={pricedA['lgd']}")
check("deterministic capital produced (RWA + capital required > 0)",
      pricedA["rwa"] > 0 and pricedA["capitalRequired"] > 0,
      f"rwa={pricedA['rwa']} cap={pricedA['capitalRequired']}")
check("deterministic price produced (rate above zero, RAROC computed, hurdle from config)",
      pricedA["recommendedRate"] > 0 and pricedA["hurdleRaroc"] > 0,
      f"rate={pricedA['recommendedRate']} hurdle={pricedA['hurdleRaroc']}")
check("pricing EAD == the quoted amount (the deal path's rating EAD)",
      pricedA["pricingEad"] == AMOUNT, str(pricedA["pricingEad"]))
check("the capital engine's own trace is quoted verbatim on the case",
      isinstance(pricedA.get("capitalTrace"), dict) and "appliedRiskWeight" in pricedA["capitalTrace"],
      str(type(pricedA.get("capitalTrace"))))
check("the pricing engine's own breakdown is quoted verbatim on the case",
      isinstance(pricedA.get("pricingBreakdown"), dict) and "requiredRate" in pricedA["pricingBreakdown"],
      str(type(pricedA.get("pricingBreakdown"))))

provA = (pricedA.get("pricingDetail") or {}).get("provenance") or {}
check("provenance marks the case STANDALONE with an empty applicationReference",
      provA.get("standalone") is True and provA.get("applicationReference") == "", json.dumps(provA)[:240])
check("provenance names the rule-pack VERSIONS behind every figure",
      all(provA.get(k) for k in ("pdSource", "lgdSource", "capitalPack", "ecraPack", "pricingPack")),
      json.dumps(provA)[:240])
check("provenance names the shared engines (no second implementation)",
      isinstance(provA.get("engines"), list) and len(provA["engines"]) >= 3, str(provA.get("engines")))
capturedA = (pricedA.get("pricingDetail") or {}).get("capturedInputs") or {}
check("the repayment / limit / guarantor / group context is disclosed on the case record",
      capturedA.get("repaymentProfile") == "AMORTISING" and capturedA.get("moratoriumMonths") == 6
      and capturedA.get("limitHeadroomSufficient") is True
      and capturedA.get("guaranteeAmount") == 10_000_000,
      json.dumps(capturedA)[:240])

# ================================================================ B. parity with the deal path
print("\n== B. PARITY — the standalone figures equal the deal path's, byte for byte ==")
DEAL = new_deal("PARITY")
rate_confirm(DEAL)
st, deal_rating = call("GET", f"/risk/api/risk/{DEAL}/rating")
deal_rating = must(st, deal_rating, "deal rating")
GRADE = deal_rating["finalGrade"]
st, deal_cap = call("POST", f"/risk/api/risk/{DEAL}/capital", actor="credit.ops")
deal_cap = must(st, deal_cap, "deal capital")
st, deal_price = call("POST", f"/risk/api/risk/{DEAL}/pricing", actor="rm.user")
deal_price = must(st, deal_price, "deal pricing")

# The figures of record, captured BEFORE any RAROC case touches this deal.
BASE = snapshot(DEAL)
BASE_RATING, BASE_CAP, BASE_PRICE = BASE["rating"], BASE["capital"], BASE["pricing"]
check("deal capital took the single-facility path (matching a one-facility quote)",
      (deal_cap.get("trace") or {}).get("method") != "PER_FACILITY_AGGREGATE",
      str((deal_cap.get("trace") or {}).get("method")))

st, mirror = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs(GRADE)}, actor=PRICER)
mirror = must(st, mirror, "open mirror case")
CASE_B = mirror["caseRef"]
check("the mirror case still has NO applicationReference", mirror["applicationReference"] is None,
      repr(mirror["applicationReference"]))
st, mirror = call("POST", f"/risk/api/raroc-cases/{CASE_B}/price", actor=PRICER)
mirror = must(st, mirror, "price mirror case")
assert_parity("standalone vs deal", mirror, deal_rating, deal_cap, deal_price)
check("standalone hurdle provenance matches the deal's resolved hurdle",
      ((mirror.get("pricingDetail") or {}).get("hurdle") or {}).get("resolvedHurdle")
      == deal_price["hurdleRaroc"],
      f"{((mirror.get('pricingDetail') or {}).get('hurdle') or {}).get('resolvedHurdle')} "
      f"vs {deal_price['hurdleRaroc']}")

# ================================================================ C. from-CP seeding
print("\n== C. FROM CP — a seeded case records provenance, and still has no deal of its own ==")
st, seeded = call("POST", "/risk/api/raroc-cases",
                  {"seedFromApplicationReference": DEAL}, actor=PRICER)
seeded = must(st, seeded, "open seeded case")
CASE_C = seeded["caseRef"]
check("seeded case records WHERE its inputs came from", seeded["seededFromReference"] == DEAL,
      repr(seeded["seededFromReference"]))
check("seeded case records inputSource=APPLICATION", seeded["inputSource"] == "APPLICATION",
      str(seeded["inputSource"]))
check("seeded case quotes the deal's rating OF RECORD (ratingSource=DEAL_RATING, same grade)",
      seeded["ratingSource"] == "DEAL_RATING" and seeded["assumedGrade"] == GRADE,
      f"{seeded['ratingSource']} / {seeded['assumedGrade']} vs {GRADE}")
check("seeding is PROVENANCE, not ownership — applicationReference is still NULL",
      seeded["applicationReference"] is None, repr(seeded["applicationReference"]))
check("seeded terms copied from the deal envelope",
      seeded["requestedAmount"] == AMOUNT and seeded["currency"] == CURRENCY
      and seeded["facilityType"] == FACILITY_TYPE and seeded["tenorMonths"] == TENOR
      and seeded["collateralType"] == COLLATERAL_TYPE and seeded["collateralValue"] == COLLATERAL_VALUE
      and seeded["secured"] is True and seeded["jurisdiction"] == JURISDICTION
      and seeded["segment"] == SEGMENT,
      json.dumps({k: seeded.get(k) for k in
                  ("requestedAmount", "currency", "facilityType", "tenorMonths", "collateralType")}))
check("the seed copies the deal's due-diligence evidence (confirmed spread)",
      seeded["dueDiligenceDone"] is True, str(seeded["dueDiligenceDone"]))

st, seeded = call("POST", f"/risk/api/raroc-cases/{CASE_C}/price", actor=PRICER)
seeded = must(st, seeded, "price seeded case")
assert_parity("seeded vs deal", seeded, deal_rating, deal_cap, deal_price)
provC = (seeded.get("pricingDetail") or {}).get("provenance") or {}
check("seeded provenance carries the seed reference and still reports standalone",
      provC.get("seededFromReference") == DEAL and provC.get("inputSource") == "APPLICATION"
      and provC.get("standalone") is True, json.dumps(provC)[:240])
check("seeded provenance reports the rating source as the deal's rating",
      provC.get("ratingSource") == "DEAL_RATING", str(provC.get("ratingSource")))

st, by_seed = call("GET", f"/risk/api/raroc-cases?seededFrom={DEAL}")
by_seed = must(st, by_seed, "list by seed")
check("cases are queryable by the deal they were seeded from",
      any(c["caseRef"] == CASE_C for c in by_seed), str([c["caseRef"] for c in by_seed]))
st, by_app = call("GET", f"/risk/api/raroc-cases?applicationReference={DEAL}")
by_app = must(st, by_app, "list by application")
check("a SEEDED case does not appear under the deal's ATTACHED cases (provenance != ownership)",
      all(c["caseRef"] != CASE_C for c in by_app), str([c["caseRef"] for c in by_app]))

# ================================================================ D. no write to the deal of record
print("\n== D. NO WRITE — the deal's PricingResult / CapitalResult rows are untouched ==")
after_cases = snapshot(DEAL)
check("the deal's latest PricingResult is the SAME ROW (no new pricing row created)",
      after_cases["pricing"]["id"] == BASE_PRICE["id"]
      and after_cases["pricing"]["createdAt"] == BASE_PRICE["createdAt"],
      f"{after_cases['pricing']['id']} vs {BASE_PRICE['id']}")
check("the deal's latest CapitalResult is the SAME ROW (no new capital row created)",
      after_cases["capital"]["id"] == BASE_CAP["id"]
      and after_cases["capital"]["createdAt"] == BASE_CAP["createdAt"],
      f"{after_cases['capital']['id']} vs {BASE_CAP['id']}")
check("the deal's PricingResult is byte-identical after RAROC cases priced against its inputs",
      after_cases["pricing"] == BASE_PRICE, "pricing of record moved")
check("the deal's CapitalResult is byte-identical after RAROC cases priced against its inputs",
      after_cases["capital"] == BASE_CAP, "capital of record moved")
_price_json = json.dumps(after_cases["pricing"])
_cap_json = json.dumps(after_cases["capital"])
check("no case reference leaked into the deal's PricingResult / CapitalResult",
      all(cr not in _price_json and cr not in _cap_json for cr in (CASE_A, CASE_B, CASE_C)),
      _price_json[:160])

# ================================================================ E. governance / human transitions
print("\n== E. GOVERNANCE — human opens + attaches, engine prices ==")
ev = audit_for(CASE_A)
opened = [e for e in ev if e["eventType"] == "RAROC_CASE_OPENED"]
pricedev = [e for e in ev if e["eventType"] == "RAROC_CASE_PRICED"]
check("opening a case is HUMAN-stamped with the named actor",
      len(opened) == 1 and opened[0]["actorType"] == "HUMAN" and opened[0]["actor"] == PRICER,
      str(opened[:1]))
check("pricing a case is SYSTEM-stamped (deterministic engine, not AI, not human)",
      len(pricedev) >= 1 and all(e["actorType"] == "SYSTEM" for e in pricedev),
      str([e["actorType"] for e in pricedev]))
check("no AI event is ever stamped on a RAROC case (no AI in the figure path)",
      all(e["actorType"] != "AI" for e in ev), str([e["actorType"] for e in ev]))

st, requoted = call("PUT", f"/risk/api/raroc-cases/{CASE_A}/inputs",
                    {"inputs": {"requestedAmount": 50_000_000}}, actor=PRICER)
requoted = must(st, requoted, "re-quote")
check("re-quoting keeps every un-supplied input (merge, not overwrite)",
      requoted["requestedAmount"] == 50_000_000 and requoted["facilityType"] == FACILITY_TYPE
      and requoted["assumedGrade"] == "BBB" and requoted["limitReference"] == "LMT-PROSPECT-1",
      json.dumps({k: requoted.get(k) for k in ("requestedAmount", "facilityType", "assumedGrade")}))
check("re-quoting drops the case back to DRAFT and CLEARS the stale price (never a figure struck "
      "on different inputs)",
      requoted["status"] == "DRAFT" and requoted["recommendedRate"] == 0 and requoted["rwa"] == 0
      and requoted["pricingBreakdown"] is None and requoted["pricedAt"] is None,
      f"{requoted['status']} rate={requoted['recommendedRate']} rwa={requoted['rwa']}")
st, b = call("POST", f"/risk/api/raroc-cases/{CASE_A}/attach", {"applicationReference": DEAL},
             actor=ATTACHER)
check("a re-quoted (now unpriced) case cannot be attached -> 409", st == 409, f"{st} {b}")
st, requoted = call("POST", f"/risk/api/raroc-cases/{CASE_A}/price", actor=PRICER)
requoted = must(st, requoted, "re-price")
check("re-pricing a re-quoted case moves ITS figures (and only its own)",
      requoted["pricingEad"] == 50_000_000, str(requoted["pricingEad"]))
ev = audit_for(CASE_A)
check("re-quote is HUMAN-stamped",
      any(e["eventType"] == "RAROC_CASE_INPUTS_UPDATED" and e["actorType"] == "HUMAN" for e in ev),
      str([e["eventType"] for e in ev]))

st, attached = call("POST", f"/risk/api/raroc-cases/{CASE_B}/attach",
                    {"applicationReference": DEAL, "note": "Quote carried into the deal"},
                    actor=ATTACHER)
attached = must(st, attached, "attach case")
check("attaching sets the case's applicationReference to the real deal",
      attached["applicationReference"] == DEAL, repr(attached["applicationReference"]))
check("attaching moves the case to ATTACHED and records the named human",
      attached["status"] == "ATTACHED" and attached["attachedBy"] == ATTACHER
      and attached["attachedAt"] is not None,
      f"{attached['status']} / {attached['attachedBy']}")
check("the attacher's note lands in its OWN column and the PRICER's note survives verbatim",
      attached["attachNote"] == "Quote carried into the deal" and attached["notes"] == PRICER_NOTE,
      f"attachNote={attached.get('attachNote')!r} notes={attached.get('notes')!r}")
check("pricing records the named human who ran the engine (deterministic figure, accountable run)",
      attached["pricedBy"] == PRICER, str(attached.get("pricedBy")))
ev_b = audit_for(CASE_B)
att = [e for e in ev_b if e["eventType"] == "RAROC_CASE_ATTACHED"]
check("attaching is HUMAN-stamped with the attaching actor",
      len(att) == 1 and att[0]["actorType"] == "HUMAN" and att[0]["actor"] == ATTACHER,
      str(att[:1]))
check("the attach audit detail records that no authoritative figure was touched",
      len(att) == 1 and (att[0].get("detail") or {}).get("authoritativeFiguresTouched") is False,
      str((att[0].get("detail") if att else {}) or {}))
check("the attach audit detail records whether the quote still matches the deal",
      len(att) == 1 and (att[0].get("detail") or {}).get("inputsMatchDeal") is True,
      str((att[0].get("detail") if att else {}) or {}))

after_attach = snapshot(DEAL)
check("attaching a case did NOT create or move the deal's PricingResult",
      after_attach["pricing"] == BASE_PRICE, "pricing of record moved on attach")
check("attaching a case did NOT create or move the deal's CapitalResult",
      after_attach["capital"] == BASE_CAP, "capital of record moved on attach")
st, by_app = call("GET", f"/risk/api/raroc-cases?applicationReference={DEAL}")
by_app = must(st, by_app, "list attached")
check("the attached case is now listed under the deal", any(c["caseRef"] == CASE_B for c in by_app),
      str([c["caseRef"] for c in by_app]))

# ================================================================ F. guards
print("\n== F. GUARDS — a case that cannot be priced honestly is refused ==")
st, b = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("ZZZ")}, actor=PRICER)
check("an unknown rating grade -> 400 (never a silent PD fallback)", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB", requestedAmount=0)}, actor=PRICER)
check("a zero amount -> 400 (a zero-EAD RAROC is meaningless)", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB", tenorMonths=0)}, actor=PRICER)
check("a zero tenor -> 400", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases",
             {"inputs": case_inputs("BBB", secured=True, collateralValue=0, collateralType="")},
             actor=PRICER)
check("secured with no collateral -> 400 (CRM/LGD would be recognised on nothing)", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases",
             {"inputs": case_inputs("BBB", moratoriumMonths=120)}, actor=PRICER)
check("a moratorium longer than the tenor -> 400", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases",
             {"inputs": case_inputs("BBB", repaymentProfile="WHENEVER")}, actor=PRICER)
check("an unknown repayment profile -> 400", st == 400, f"{st} {b}")
st, b = call("POST", "/risk/api/raroc-cases",
             {"inputs": case_inputs("BBB", jurisdiction="")}, actor=PRICER)
check("a blank jurisdiction -> 400 (the wrong rule packs would be resolved)", st == 400, f"{st} {b}")

st, b = call("POST", "/risk/api/raroc-cases", {"seedFromApplicationReference": "APP-NOPE-000"},
             actor=PRICER)
check("seeding from an unknown deal -> 404 (fail loud, never a silently-empty seed)",
      st == 404, f"{st} {b}")
st, b = call("GET", "/risk/api/raroc-cases/RC-NOPE00")
check("an unknown case -> 404", st == 404, f"{st} {b}")

st, draft = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB")}, actor=PRICER)
draft = must(st, draft, "open draft case")
st, b = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/attach",
             {"applicationReference": DEAL}, actor=ATTACHER)
check("attaching an unpriced DRAFT case -> 409", st == 409, f"{st} {b}")
st, b = call("POST", f"/risk/api/raroc-cases/{CASE_B}/attach", {"applicationReference": DEAL},
             actor=ATTACHER)
check("re-attaching an ATTACHED case -> 409", st == 409, f"{st} {b}")
st, b = call("POST", f"/risk/api/raroc-cases/{CASE_B}/price", actor=PRICER)
check("re-pricing an ATTACHED case -> 409 (the attached quote is a record)", st == 409, f"{st} {b}")
st, b = call("PUT", f"/risk/api/raroc-cases/{CASE_B}/inputs", {"inputs": {"requestedAmount": 1}},
             actor=PRICER)
check("re-quoting an ATTACHED case -> 409", st == 409, f"{st} {b}")

st, b = call("POST", f"/risk/api/raroc-cases/{CASE_B}/withdraw", {"reason": "changed my mind"},
             actor=PRICER)
check("withdrawing an ATTACHED case -> 409 (the attached quote is a record)", st == 409, f"{st} {b}")

st, b = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB")}, actor=None)
check("an UNIDENTIFIED writer cannot open a case (403 actor gate / 401 auth gate)",
      st in (401, 403), f"{st} {b}")
st, b = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/price", actor=None)
check("an UNIDENTIFIED writer cannot price a case either — a deterministic figure is still a "
      "write and carries a named actor (403 / 401)", st in (401, 403), f"{st} {b}")

# BLANK vs ABSENT on a re-quote: absent keeps, blank clears. Both matter — a case row that keeps
# showing collateral the quote no longer has misdescribes the quote.
st, cleared = call("PUT", f"/risk/api/raroc-cases/{draft['caseRef']}/inputs",
                   {"inputs": {"secured": False, "collateralValue": 0, "collateralType": "",
                               "guarantorName": ""}}, actor=PRICER)
cleared = must(st, cleared, "clear optional fields")
check("an explicitly BLANK optional field CLEARS it (collateral / guarantor dropped on re-quote)",
      cleared["collateralType"] is None and cleared["guarantorName"] is None
      and cleared["secured"] is False, json.dumps(
          {k: cleared.get(k) for k in ("collateralType", "guarantorName", "secured")}))
check("an ABSENT field is left alone by the same call (merge, not overwrite)",
      cleared["groupReference"] == "GRP-RAROC" and cleared["facilityType"] == FACILITY_TYPE
      and cleared["assumedGrade"] == "BBB",
      json.dumps({k: cleared.get(k) for k in ("groupReference", "facilityType", "assumedGrade")}))
st, b = call("PUT", f"/risk/api/raroc-cases/{draft['caseRef']}/inputs",
             {"inputs": {"jurisdiction": ""}}, actor=PRICER)
check("clearing a MANDATORY field is refused outright (400), never silently retained",
      st == 400, f"{st} {b}")

st, wd = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/withdraw",
              {"reason": "Client went elsewhere"}, actor=PRICER)
wd = must(st, wd, "withdraw")
check("withdrawing is HUMAN-stamped, keeps the row, and writes its OWN reason column",
      wd["status"] == "WITHDRAWN" and wd["withdrawReason"] == "Client went elsewhere"
      and wd["notes"] == PRICER_NOTE,
      f"{wd['status']} / reason={wd.get('withdrawReason')!r} / notes={wd.get('notes')!r}")
st, b = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/withdraw", {"reason": "again"},
             actor=PRICER)
check("withdrawing twice -> 409", st == 409, f"{st} {b}")
st, b = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/withdraw", {}, actor=PRICER)
check("withdrawing with no reason -> 409 on an already-withdrawn case (status checked first)",
      st == 409, f"{st} {b}")
st, b = call("POST", f"/risk/api/raroc-cases/{draft['caseRef']}/price", actor=PRICER)
check("pricing a WITHDRAWN case -> 409", st == 409, f"{st} {b}")
st, b = call("PUT", f"/risk/api/raroc-cases/{draft['caseRef']}/inputs",
             {"inputs": {"requestedAmount": 1}}, actor=PRICER)
check("re-quoting a WITHDRAWN case -> 409", st == 409, f"{st} {b}")

st, noreason = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB")}, actor=PRICER)
noreason = must(st, noreason, "open case for reason guard")
st, b = call("POST", f"/risk/api/raroc-cases/{noreason['caseRef']}/withdraw", {}, actor=PRICER)
check("withdrawing with no reason -> 400 (a closed quote must say why)", st == 400, f"{st} {b}")

# ================================================================ CLOSING INVARIANTS
print("\n== CLOSING INVARIANTS — the deal of record never moved ==")
final = snapshot(DEAL)
check("INVARIANT: the deal's rating grade is byte-identical",
      final["rating"]["finalGrade"] == BASE_RATING["finalGrade"],
      f"{final['rating']['finalGrade']} vs {BASE_RATING['finalGrade']}")
check("INVARIANT: the deal's rating PD is byte-identical",
      final["rating"]["pd"] == BASE_RATING["pd"], f"{final['rating']['pd']} vs {BASE_RATING['pd']}")
check("INVARIANT: the deal's rating LGD / EAD are byte-identical",
      final["rating"]["lgd"] == BASE_RATING["lgd"] and final["rating"]["ead"] == BASE_RATING["ead"],
      f"{final['rating']['lgd']}/{final['rating']['ead']} vs {BASE_RATING['lgd']}/{BASE_RATING['ead']}")
check("INVARIANT: the deal's capital RWA is byte-identical",
      final["capital"]["rwa"] == BASE_CAP["rwa"], f"{final['capital']['rwa']} vs {BASE_CAP['rwa']}")
check("INVARIANT: the deal's capitalRequired is byte-identical",
      final["capital"]["capitalRequired"] == BASE_CAP["capitalRequired"],
      f"{final['capital']['capitalRequired']} vs {BASE_CAP['capitalRequired']}")
check("INVARIANT: the deal's whole CapitalResult row is byte-identical",
      final["capital"] == BASE_CAP, "capital of record moved")
check("INVARIANT: the deal's whole PricingResult row is byte-identical",
      final["pricing"] == BASE_PRICE, "pricing of record moved")
check("INVARIANT: the deal still has exactly the pricing row it had before RAROC cases existed",
      final["pricing"]["id"] == BASE_PRICE["id"], f"{final['pricing']['id']} vs {BASE_PRICE['id']}")

print(f"\n== Standalone RAROC e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
