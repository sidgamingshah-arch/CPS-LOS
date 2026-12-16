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
     (seededFromReference + inputSource=APPLICATION + ratingSource=DEAL_RATING, which it may claim
     only because the grade IS the deal's rating of record — see G) while its applicationReference
     STAYS NULL: seeding is provenance, not ownership. Its figures also match the deal's byte for
     byte.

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

  G. RATING PROVENANCE EARNS ITSELF — ratingSource=DEAL_RATING is a factual claim ("copied from the
     seed application's rating of record"), so the suite proves the code holds it to that. First,
     the label is shown to be OUTSIDE the figure path: two cases identical but for the label price
     byte-identically, which is why correcting one can never move a number. Then both unearned
     shapes are covered — a case with NO seed at all (no grade could make the claim true: refused
     with a 400 that names the missing seed, and a seed deal with no rating of record is refused the
     same way, with the caller's existing quote left intact) and the audit's worst shape, a case
     seeded from a REAL deal, inputSource=APPLICATION, whose grade is NOT that deal's rating of
     record. The from-CP seed-and-override flow is not broken by the rule: the grade change is
     accepted, the LABEL is corrected to ASSUMED, and the correction is SYSTEM-stamped with the
     claim, the correction, the deal's actual grade and the human who triggered it. A later grade
     change RE-OPENS the question; a grade that merely happens to match is NOT auto-promoted; an
     honest claim survives untouched and is never stamped twice. Attach records the quote's rating
     provenance and whether the deal being linked to agrees, without rewriting the label. Finally
     the invariant is swept across EVERY case in the store: no DEAL_RATING without a seed, every
     DEAL_RATING grade IS its seed deal's rating of record (re-read from the deal), and no priced
     provenance block is self-contradictory.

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
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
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


# The RAROC case store is GLOBAL and this suite runs mid-regression against one shared stack, so
# every row here was not necessarily put here by us. Snapshot what already exists BEFORE we open
# anything: the difference is exactly the set of rows this suite is responsible for. G6's sweep uses
# it. Without this, G6 asserts an invariant over other suites' rows and its result depends on suite
# ORDER — it passes today only because no earlier suite happens to leave a live DEAL_RATING case.
st, _pre = call("GET", "/risk/api/raroc-cases")
PRE_EXISTING = {c["caseRef"] for c in _pre} if st == 200 and isinstance(_pre, list) else set()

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

# ================================================================ G. rating-source provenance
print("\n== G. RATING PROVENANCE — DEAL_RATING has to earn itself, on every write and at pricing ==")
# A legal grade the deal's rating of record does NOT say: a TRUE grade with a FALSE provenance
# claim is the shape the audit named, so the grade itself must never be the thing that is refused.
CONTRA = "AAA" if GRADE != "AAA" else "D"


def grade_of_record(ref):
    """The deal's grade OF RECORD, through the same canonical tie-broken accessor the service uses."""
    st, r = call("GET", f"/risk/api/risk/{ref}/rating")
    return r.get("finalGrade") if st == 200 and isinstance(r, dict) else None


def corrections(case_ref):
    return [e for e in audit_for(case_ref)
            if e["eventType"] == "RAROC_CASE_RATING_SOURCE_CORRECTED"]


# ---- G0. the label is OUTSIDE the figure path, which is why correcting it is safe. Two cases with
# byte-identical inputs differing ONLY in ratingSource must price identically; if the label were
# ever read by an engine, this is where it would show.
st, lblA = call("POST", "/risk/api/raroc-cases",
                {"inputs": case_inputs(CONTRA, ratingSource="ASSUMED")}, actor=PRICER)
lblA = must(st, lblA, "open label-control case A")
st, lblA = call("POST", f"/risk/api/raroc-cases/{lblA['caseRef']}/price", actor=PRICER)
lblA = must(st, lblA, "price label-control case A")
st, lblQ = call("POST", "/risk/api/raroc-cases",
                {"inputs": case_inputs(CONTRA, ratingSource="QUOTED")}, actor=PRICER)
lblQ = must(st, lblQ, "open label-control case Q")
st, lblQ = call("POST", f"/risk/api/raroc-cases/{lblQ['caseRef']}/price", actor=PRICER)
lblQ = must(st, lblQ, "price label-control case Q")
check("the contradicting grade is a LEGAL grade — both control cases priced on it",
      lblA["assumedGrade"] == CONTRA and lblA["recommendedRate"] > 0,
      f"{lblA['assumedGrade']} rate={lblA['recommendedRate']}")
_FIG = [f for f, _ in CAPITAL_FIELDS] + [f for f, _ in PRICING_FIELDS] + ["pd", "lgd"]
check("ratingSource is NOT in the figure path: two cases identical but for the LABEL produce "
      "byte-identical PD / LGD / capital / pricing (so correcting a label can never move a number)",
      all(lblA[f] == lblQ[f] for f in _FIG),
      str([(f, lblA[f], lblQ[f]) for f in _FIG if lblA[f] != lblQ[f]]))

# ---- G1. the standalone variant: no seed at all, so NO grade could make DEAL_RATING true.
st, b = call("POST", "/risk/api/raroc-cases",
             {"inputs": case_inputs("BBB", ratingSource="DEAL_RATING")}, actor=PRICER)
check("opening a case with NO seed and ratingSource=DEAL_RATING -> 400 (there is no deal rating "
      "to have been copied)", st == 400, f"{st} {b}")
check("the refusal NAMES the missing seed, so the pricer can fix it rather than guess",
      st == 400 and "seed" in json.dumps(b).lower(), json.dumps(b)[:220])
st, every_after_refusal = call("GET", "/risk/api/raroc-cases")
every_after_refusal = must(st, every_after_refusal, "list after refusal")
check("a refused claim persists NOTHING — no half-built case row is left behind",
      all(c["ratingSource"] != "DEAL_RATING" or c.get("seededFromReference")
          for c in every_after_refusal),
      str([c["caseRef"] for c in every_after_refusal
           if c["ratingSource"] == "DEAL_RATING" and not c.get("seededFromReference")]))

st, g1 = call("POST", "/risk/api/raroc-cases", {"inputs": case_inputs("BBB")}, actor=PRICER)
g1 = must(st, g1, "open standalone provenance case")
G1 = g1["caseRef"]
st, g1 = call("POST", f"/risk/api/raroc-cases/{G1}/price", actor=PRICER)
g1 = must(st, g1, "price standalone provenance case")
prov1 = (g1.get("pricingDetail") or {}).get("provenance") or {}
check("a standalone case's provenance reports NO deal rating of record — an explicit blank, never "
      "a plausible-looking grade", prov1.get("dealRatingOfRecord") == "", json.dumps(prov1)[:240])
check("a standalone case's provenance reports dealRatingAgrees=false",
      prov1.get("dealRatingAgrees") is False, str(prov1.get("dealRatingAgrees")))
check("a standalone case's provenance spells out what the grade DOES rest on",
      isinstance(prov1.get("ratingSourceBasis"), str)
      and "no seed application" in prov1["ratingSourceBasis"].lower(),
      str(prov1.get("ratingSourceBasis"))[:200])
st, b = call("PUT", f"/risk/api/raroc-cases/{G1}/inputs",
             {"inputs": {"ratingSource": "DEAL_RATING"}}, actor=PRICER)
check("re-quoting a standalone case to DEAL_RATING -> 400 (the claim is impossible, not stale)",
      st == 400, f"{st} {b}")
st, g1_after = call("GET", f"/risk/api/raroc-cases/{G1}")
g1_after = must(st, g1_after, "re-read standalone case")
check("the refused claim never landed on the row — label, status and price all survive intact "
      "(a refusal must not cost the caller its existing quote)",
      g1_after["ratingSource"] == "QUOTED" and g1_after["status"] == "PRICED"
      and g1_after["recommendedRate"] == g1["recommendedRate"],
      f"{g1_after['ratingSource']} / {g1_after['status']} / {g1_after['recommendedRate']}")
check("a refusal stamps no correction either (nothing was corrected — it was rejected)",
      not corrections(G1), str([e["eventType"] for e in audit_for(G1)]))

# ---- G2. the from-application variant, the exact shape the audit named: seeded from a REAL deal,
# inputSource=APPLICATION, but the grade is NOT that deal's rating of record. The label must not
# survive it — and the correction has to be VISIBLE, not silent.
st, g2 = call("POST", "/risk/api/raroc-cases",
              {"seedFromApplicationReference": DEAL, "inputs": {"assumedGrade": CONTRA}},
              actor=PRICER)
g2 = must(st, g2, "open seeded case with a contradicting grade")
G2 = g2["caseRef"]
check("a seeded case whose grade is NOT the deal's rating of record CANNOT claim DEAL_RATING",
      g2["ratingSource"] != "DEAL_RATING", str(g2["ratingSource"]))
check("the label is corrected to ASSUMED — which is what an overridden grade actually is",
      g2["ratingSource"] == "ASSUMED", str(g2["ratingSource"]))
check("the grade the pricer asked for is UNCHANGED (the label moved, never the figure input)",
      g2["assumedGrade"] == CONTRA, f"{g2['assumedGrade']} vs {CONTRA}")
check("the REAL provenance is still recorded — seededFromReference and inputSource are untouched",
      g2["seededFromReference"] == DEAL and g2["inputSource"] == "APPLICATION",
      f"{g2['seededFromReference']} / {g2['inputSource']}")
check("the case row is no longer self-contradictory: it does not say DEAL_RATING while carrying a "
      "grade the deal's rating of record does not say",
      not (g2["ratingSource"] == "DEAL_RATING" and g2["assumedGrade"] != GRADE),
      f"{g2['ratingSource']} / {g2['assumedGrade']} vs deal {GRADE}")

corr = corrections(G2)
check("the correction is STAMPED — a downgrade is visible in the trail, never silent",
      len(corr) == 1, str([e["eventType"] for e in audit_for(G2)]))
d2 = (corr[0].get("detail") if corr else {}) or {}
check("the stamp records BOTH the claim and the correction (a reviewer sees what was asserted)",
      d2.get("claimedRatingSource") == "DEAL_RATING" and d2.get("correctedRatingSource") == "ASSUMED",
      json.dumps(d2)[:240])
check("the stamp quotes the deal's ACTUAL rating of record beside the case's grade, and names the "
      "seed", d2.get("dealRatingOfRecord") == GRADE and d2.get("assumedGrade") == CONTRA
      and d2.get("seededFromReference") == DEAL, json.dumps(d2)[:240])
check("the stamp says WHY the claim failed", isinstance(d2.get("reason"), str) and bool(d2["reason"]),
      str(d2.get("reason")))
check("the stamp records that NO figure was touched by the correction",
      d2.get("figuresTouched") is False, str(d2.get("figuresTouched")))
check("the correction is SYSTEM-stamped (the PLATFORM corrected it, not the human) and still names "
      "the human whose write triggered it",
      len(corr) == 1 and corr[0]["actorType"] == "SYSTEM" and d2.get("triggeredBy") == PRICER,
      f"{corr[0]['actorType'] if corr else '?'} / {d2.get('triggeredBy')}")
check("a provenance correction is never AI-stamped (no AI anywhere on a RAROC case)",
      all(e["actorType"] != "AI" for e in audit_for(G2)),
      str([e["actorType"] for e in audit_for(G2)]))
opened2 = [e for e in audit_for(G2) if e["eventType"] == "RAROC_CASE_OPENED"]
check("the OPENED event quotes the CORRECTED label, not the refused claim, and carries the deal's "
      "actual grade",
      len(opened2) == 1 and (opened2[0].get("detail") or {}).get("ratingSource") == "ASSUMED"
      and (opened2[0].get("detail") or {}).get("dealRatingOfRecord") == GRADE,
      str((opened2[0].get("detail") if opened2 else {}) or {})[:240])

st, g2 = call("POST", f"/risk/api/raroc-cases/{G2}/price", actor=PRICER)
g2 = must(st, g2, "price the corrected case")
prov2 = (g2.get("pricingDetail") or {}).get("provenance") or {}
check("the priced provenance block is self-consistent: ASSUMED beside a grade the deal disagrees with",
      prov2.get("ratingSource") == "ASSUMED" and prov2.get("dealRatingOfRecord") == GRADE
      and prov2.get("dealRatingAgrees") is False and prov2.get("assumedGrade") == CONTRA,
      json.dumps(prov2)[:280])
check("the priced provenance names the deal whose rating of record it is quoting",
      prov2.get("seededFromReference") == DEAL, str(prov2.get("seededFromReference")))
check("the basis sentence states outright that the deal's rating is NOT this grade",
      isinstance(prov2.get("ratingSourceBasis"), str)
      and "not this grade" in prov2["ratingSourceBasis"].lower(),
      str(prov2.get("ratingSourceBasis"))[:220])
check("pricing an already-corrected case does not stamp the correction a SECOND time",
      len(corrections(G2)) == 1, str([e["eventType"] for e in audit_for(G2)]))

# ---- G3. the EARNED claim still works, and a later grade change re-opens the question.
st, g3 = call("POST", "/risk/api/raroc-cases", {"seedFromApplicationReference": DEAL}, actor=PRICER)
g3 = must(st, g3, "open earned seeded case")
G3 = g3["caseRef"]
check("a seeded case whose grade IS the deal's rating of record KEEPS DEAL_RATING (the honest "
      "claim is not collateral damage)",
      g3["ratingSource"] == "DEAL_RATING" and g3["assumedGrade"] == GRADE,
      f"{g3['ratingSource']} / {g3['assumedGrade']}")
check("an earned claim stamps NO correction", not corrections(G3),
      str([e["eventType"] for e in audit_for(G3)]))
st, g3p = call("POST", f"/risk/api/raroc-cases/{G3}/price", actor=PRICER)
g3p = must(st, g3p, "price earned seeded case")
prov3 = (g3p.get("pricingDetail") or {}).get("provenance") or {}
check("an EARNED DEAL_RATING provenance block proves itself: same grade, named seed, agrees=true",
      prov3.get("ratingSource") == "DEAL_RATING" and prov3.get("dealRatingOfRecord") == GRADE
      and prov3.get("dealRatingAgrees") is True and prov3.get("seededFromReference") == DEAL,
      json.dumps(prov3)[:280])
check("pricing does not silently strip an earned claim", not corrections(G3),
      str([e["eventType"] for e in audit_for(G3)]))

# The primary caller's shape: the UI loads the seeded row into the form and echoes ratingSource
# back on the re-quote. Changing the grade must NOT 400 there — it must correct the label.
st, g3r = call("PUT", f"/risk/api/raroc-cases/{G3}/inputs",
               {"inputs": {"assumedGrade": CONTRA, "ratingSource": "DEAL_RATING"}}, actor=PRICER)
check("re-quoting the grade away from the deal's rating of record is ACCEPTED, not refused (the "
      "from-CP seed-and-override flow is the primary caller and must not break)", st == 200,
      f"{st} {g3r}")
g3r = must(st, g3r, "re-quote the earned case onto a contradicting grade")
check("...but the DEAL_RATING label does NOT survive the grade change",
      g3r["ratingSource"] == "ASSUMED" and g3r["assumedGrade"] == CONTRA,
      f"{g3r['ratingSource']} / {g3r['assumedGrade']}")
corr3 = corrections(G3)
check("the re-quote correction is stamped too — a later grade change RE-OPENS the question",
      len(corr3) == 1 and corr3[0]["actorType"] == "SYSTEM",
      str([(e["eventType"], e["actorType"]) for e in audit_for(G3)]))
upd3 = [e for e in audit_for(G3) if e["eventType"] == "RAROC_CASE_INPUTS_UPDATED"]
check("the re-quote event itself quotes the corrected label and the deal's actual grade",
      len(upd3) == 1 and (upd3[0].get("detail") or {}).get("ratingSource") == "ASSUMED"
      and (upd3[0].get("detail") or {}).get("dealRatingOfRecord") == GRADE,
      str((upd3[0].get("detail") if upd3 else {}) or {})[:240])

# No silent PROMOTION either: putting the grade back does not re-award the claim by itself.
st, g3b = call("PUT", f"/risk/api/raroc-cases/{G3}/inputs", {"inputs": {"assumedGrade": GRADE}},
               actor=PRICER)
g3b = must(st, g3b, "re-quote back onto the deal's grade")
check("a grade that merely HAPPENS to equal the deal's does not auto-promote back to DEAL_RATING "
      "(claiming a deal rating stays a deliberate act)",
      g3b["ratingSource"] == "ASSUMED" and g3b["assumedGrade"] == GRADE,
      f"{g3b['ratingSource']} / {g3b['assumedGrade']}")
st, g3c = call("PUT", f"/risk/api/raroc-cases/{G3}/inputs",
               {"inputs": {"ratingSource": "DEAL_RATING"}}, actor=PRICER)
g3c = must(st, g3c, "re-assert DEAL_RATING once it is true again")
check("re-asserting DEAL_RATING is accepted once it is TRUE again — the rule gates the claim, it "
      "does not ban it", g3c["ratingSource"] == "DEAL_RATING" and g3c["assumedGrade"] == GRADE,
      f"{g3c['ratingSource']} / {g3c['assumedGrade']}")
check("re-earning the claim adds no new correction stamp", len(corrections(G3)) == 1,
      str([e["eventType"] for e in audit_for(G3)]))

# ---- G3b. THE SEED DEAL'S OWN RATING MOVES, and PRICING catches it.
#
# This section exists because an adversarial reviewer deleted the pricing-time re-check
# (RarocCaseService's `holdDealRatingClaim(c, false)` on the price path) and the suite still
# reported 175 passed / 0 failed. The behaviour was correct and completely unasserted: G3 only ever
# re-opens the question through a WRITE to the case (PUT /inputs), so no fixture moved the DEAL
# underneath a case that was left alone. That is the gap, and it is the load-bearing half of the
# unit's own governance claim — holdDealRatingClaim's javadoc promises "pricing re-checks too, so a
# seed deal whose own rating moved after the case was opened cannot leave a stale claim standing on
# the figure". Deleting the line must now turn this section red.
SHIFT = new_deal("SHIFT")
rate_confirm(SHIFT)
SHIFT_G0 = grade_of_record(SHIFT)
check("the shift fixture deal has a rating of record to move", SHIFT_G0 is not None, str(SHIFT_G0))

st, g3b = call("POST", "/risk/api/raroc-cases", {"seedFromApplicationReference": SHIFT}, actor=PRICER)
g3b = must(st, g3b, "open a case seeded from the shift deal")
G3B = g3b["caseRef"]
check("the seeded case EARNS DEAL_RATING at the deal's rating of record",
      g3b["ratingSource"] == "DEAL_RATING" and g3b["assumedGrade"] == SHIFT_G0,
      f"{g3b['ratingSource']} / {g3b['assumedGrade']} vs {SHIFT_G0}")
check("an earned claim stamps no correction yet", not corrections(G3B),
      str([e["eventType"] for e in audit_for(G3B)]))

# Move the DEAL, not the case. One notch down, through the ordinary authorised override path — the
# same call the reviewer used to reach this state with two API calls.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
SHIFT_G1 = LADDER[min(LADDER.index(SHIFT_G0) + 1, len(LADDER) - 1)]
st, ov = call("POST", f"/risk/api/risk/{SHIFT}/rating/override",
              {"proposedGrade": SHIFT_G1, "reasonCode": "MANAGEMENT_QUALITY",
               "role": "CREDIT_OFFICER", "note": "one notch down, moving the seed under the case"},
              actor="credit.officer")
ov = must(st, ov, "override the seed deal one notch")
check("the seed deal's rating of record really moved", grade_of_record(SHIFT) == SHIFT_G1,
      f"{grade_of_record(SHIFT)} (expected {SHIFT_G1}, was {SHIFT_G0})")

# The stale claim genuinely exists in the window before anything re-checks. Asserting this is what
# makes the next assertion meaningful rather than circular: the correction is not magic, it happens
# at a named moment, and until that moment the row really does claim something untrue.
st, stale = call("GET", f"/risk/api/raroc-cases/{G3B}")
stale = must(st, stale, "read the case after the deal moved")
check("BEFORE any re-check the case still carries the now-stale claim — the window is real, which "
      "is exactly why pricing has to re-check",
      stale["ratingSource"] == "DEAL_RATING" and stale["assumedGrade"] == SHIFT_G0,
      f"{stale['ratingSource']} / {stale['assumedGrade']}")
check("and nothing has been stamped in that window", not corrections(G3B),
      str([e["eventType"] for e in audit_for(G3B)]))

# PRICE it. No write to the case's inputs — the only thing that has changed is the deal.
st, priced3b = call("POST", f"/risk/api/raroc-cases/{G3B}/price", actor=PRICER)
priced3b = must(st, priced3b, "price the case whose seed deal moved")
check("PRICING re-checks the claim: the label is corrected to ASSUMED although the case's own "
      "inputs were never touched",
      priced3b["ratingSource"] == "ASSUMED", str(priced3b["ratingSource"]))
check("the grade itself is NOT rewritten — the pricer's assumption stands, only the CLAIM about "
      "where it came from is corrected (the label is outside the figure path)",
      priced3b["assumedGrade"] == SHIFT_G0, f"{priced3b['assumedGrade']} (expected {SHIFT_G0})")
corr3b = corrections(G3B)
check("the price-time correction is stamped exactly once and SYSTEM-attributed (a deterministic "
      "engine corrected it, not a human)",
      len(corr3b) == 1 and corr3b[0]["actorType"] == "SYSTEM",
      str([(e["eventType"], e["actorType"]) for e in audit_for(G3B)]))
check("the correction names the deal's NEW rating of record, so the trail says what it disagreed "
      "with", SHIFT_G1 in json.dumps(corr3b[0]), json.dumps(corr3b[0])[:300])
prov3b = (priced3b.get("pricingDetail") or {}).get("provenance") or {}
check("the priced provenance block is self-consistent: ASSUMED, and it does not claim the deal's "
      "rating agrees", prov3b.get("ratingSource") == "ASSUMED"
      and prov3b.get("dealRatingAgrees") is not True, json.dumps(prov3b)[:280])
check("re-pricing does not stamp a second correction (the claim is already honest)",
      (call("POST", f"/risk/api/raroc-cases/{G3B}/price", actor=PRICER)[0] == 200)
      and len(corrections(G3B)) == 1,
      str([e["eventType"] for e in audit_for(G3B)]))

# ---- G4. a seed deal that has NO rating of record at all — the other impossible shape.
UNRATED = new_deal("UNRATED")
check("the unrated fixture deal genuinely has no rating of record",
      grade_of_record(UNRATED) is None, str(grade_of_record(UNRATED)))
st, g4 = call("POST", "/risk/api/raroc-cases",
              {"seedFromApplicationReference": UNRATED, "inputs": {"assumedGrade": "BBB"}},
              actor=PRICER)
g4 = must(st, g4, "open a case seeded from an unrated deal")
G4 = g4["caseRef"]
check("seeding from an UNRATED deal records the seed but claims NO deal rating",
      g4["seededFromReference"] == UNRATED and g4["ratingSource"] == "ASSUMED",
      f"{g4['seededFromReference']} / {g4['ratingSource']}")
st, b = call("PUT", f"/risk/api/raroc-cases/{G4}/inputs",
             {"inputs": {"ratingSource": "DEAL_RATING"}}, actor=PRICER)
check("asserting DEAL_RATING against a seed deal with no rating of record -> 400", st == 400,
      f"{st} {b}")
check("the refusal names the SEED and its missing rating — not a generic validation message",
      st == 400 and UNRATED in json.dumps(b) and "rating of record" in json.dumps(b).lower(),
      json.dumps(b)[:240])
st, g4p = call("POST", f"/risk/api/raroc-cases/{G4}/price", actor=PRICER)
g4p = must(st, g4p, "price the unrated-seed case")
prov4 = (g4p.get("pricingDetail") or {}).get("provenance") or {}
check("its provenance reports an explicit blank rating of record, not a guessed grade, and says so "
      "in words",
      prov4.get("dealRatingOfRecord") == "" and prov4.get("dealRatingAgrees") is False
      and "no rating of record" in str(prov4.get("ratingSourceBasis", "")).lower(),
      json.dumps(prov4)[:280])

# ---- G5. attach records the rating comparison against the deal it is being linked to.
st, g2a = call("POST", f"/risk/api/raroc-cases/{G2}/attach",
               {"applicationReference": DEAL, "note": "Quote carried on an overridden grade"},
               actor=ATTACHER)
g2a = must(st, g2a, "attach the corrected case")
att2 = [e for e in audit_for(G2) if e["eventType"] == "RAROC_CASE_ATTACHED"]
da = (att2[0].get("detail") if att2 else {}) or {}
check("attaching records the quote's rating provenance, not just its amount and shape",
      da.get("ratingSource") == "ASSUMED" and da.get("assumedGrade") == CONTRA
      and da.get("seededFromReference") == DEAL, json.dumps(da)[:280])
check("attaching records that the quote's grade is NOT the attach target's rating of record",
      da.get("attachTargetRatingOfRecord") == GRADE
      and da.get("gradeMatchesAttachTargetRating") is False, json.dumps(da)[:280])
check("attaching still records that no authoritative figure was touched",
      da.get("authoritativeFiguresTouched") is False, json.dumps(da)[:280])
check("attaching does NOT rewrite the quote's provenance label (the priced block is a snapshot "
      "as of its price)", g2a["ratingSource"] == "ASSUMED", str(g2a["ratingSource"]))
attB = [e for e in audit_for(CASE_B) if e["eventType"] == "RAROC_CASE_ATTACHED"]
dB = (attB[0].get("detail") if attB else {}) or {}
check("a quote struck on the deal's own grade records the AGREEMENT — the flag is real, not always "
      "false", dB.get("gradeMatchesAttachTargetRating") is True
      and dB.get("attachTargetRatingOfRecord") == GRADE, json.dumps(dB)[:280])

# ---- G6. the invariant itself, swept across every case THIS SUITE created.
#
# Two scopings, both load-bearing, both corrections to how this sweep was first written.
#
# OURS ONLY. The store is global (see PRE_EXISTING above). Sweeping it whole made this assertion's
# outcome a function of suite ORDER, not of the system.
#
# LIVE ONLY. The claim on a frozen row is an as-of-price SNAPSHOT and the code says so deliberately
# (RarocCase's ratingSource javadoc; holdDealRatingClaim's "What the claim is true AS OF"). price()
# and updateInputs() both REFUSE an ATTACHED case, so nothing can ever correct a frozen row — an
# override of the seed deal after attach leaves it standing, permanently and correctly. Asserting
# the invariant over frozen rows asserted something the platform intentionally does not promise,
# and it was reachable with two ordinary API calls: open → earn DEAL_RATING → price → attach →
# override the seed deal's rating, and the row is a "liar" by that definition for ever.
LIVE_STATUSES = ("DRAFT", "PRICED")
st, every_row = call("GET", "/risk/api/raroc-cases")
every_row = must(st, every_row, "list every case")
every = [c for c in every_row if c["caseRef"] not in PRE_EXISTING]
check("the sweep actually has cases to sweep (a vacuous invariant proves nothing)",
      len(every) >= 8, f"{len(every)} ours of {len(every_row)} in store")
live = [c for c in every if c.get("status") in LIVE_STATUSES]
check("and it has LIVE cases to sweep — the scoping must not empty the set it asserts over",
      len(live) >= 2, f"{len(live)} live of {len(every)} ours")
# This half holds for FROZEN rows too: a seed reference is never removed, so "DEAL_RATING with no
# seed at all" is impossible regardless of status. Swept over every row of ours, deliberately.
noseed = [c["caseRef"] for c in every
          if c["ratingSource"] == "DEAL_RATING" and not c.get("seededFromReference")]
check("INVARIANT: no case in the store claims DEAL_RATING without a seed application", not noseed,
      str(noseed))
liars = []
for c in live:
    if c["ratingSource"] != "DEAL_RATING" or not c.get("seededFromReference"):
        continue
    if grade_of_record(c["seededFromReference"]) != c["assumedGrade"]:
        liars.append((c["caseRef"], c["assumedGrade"], c["seededFromReference"]))
check("INVARIANT: every LIVE DEAL_RATING case's grade IS its seed deal's rating of record — the "
      "claim the enum makes is the claim the row can prove", not liars, str(liars))
bad_prov = []
for c in every:
    p = (c.get("pricingDetail") or {}).get("provenance") or {}
    if not p:
        continue
    if p.get("ratingSource") == "DEAL_RATING" and not (
            p.get("seededFromReference") and p.get("dealRatingAgrees") is True
            and p.get("dealRatingOfRecord") == p.get("assumedGrade")):
        bad_prov.append(c["caseRef"])
check("INVARIANT: no priced provenance block is self-contradictory — DEAL_RATING implies a named "
      "seed whose rating of record IS the case's grade", not bad_prov, str(bad_prov))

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
