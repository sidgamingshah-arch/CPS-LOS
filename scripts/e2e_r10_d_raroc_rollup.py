#!/usr/bin/env python3
"""
RAROC roll-up e2e — the deterministic FACILITY -> TRANSACTION -> CIF -> GROUP ladder
(portfolio-service GET /api/raroc-rollup).

The roll-up's whole claim is that it QUOTES deterministic figures and never recomputes them, so
this suite is a reconciliation, not a smoke test. It builds two borrower groups whose arithmetic is
checkable by hand — a CLEAN group (two obligors, one deal each, TWO facilities on the first) and a
MIXED group (one unpriced deal, one priced deal with no limit ledger and no tracked actual) — and
then asserts:

  * the THREE figure families are kept apart and correctly labelled: `ofRecord` is the
    AUTHORITATIVE deal aggregate (PricingResult + CapitalResult quoted verbatim, summed from
    TRANSACTION upward), `projected` is risk-service's GRANULAR additive per-facility detail
    (authoritative=false, reconciled via the *DeltaVsGranular fields), `existing` is the booked /
    drawn position. The of-record family is ABSENT at FACILITY level — nothing is pro-rated down;
  * every additive measure at a parent is the EXACT sum of its children, at all three joins
    (facility -> transaction, transaction -> CIF, CIF -> group), so the four LEVEL totals are the
    same figure;
  * each parent's RAROC / rate is exactly the stated weighted mean of its children's quoted ratios
    (capital-charge weighted for RAROC + hurdle, EAD weighted for the rate) — a mean, never a
    re-derivation from PD/LGD/rule packs;
  * the SUMMARY output's level totals are byte-identical to the DETAILED output's, and the node
    counts match the DETAILED tree;
  * every quoted figure equals its authoritative source BYTE FOR BYTE — the deal's own
    GET /risk/api/risk/{ref} rating/capital/pricing, its published detail.perFacility rows, and this
    book's exposure row;
  * of-record and existing sit side by side and are genuinely different numbers where the fixture
    makes them differ (drawn utilisation vs sanctioned, tracked actual RAROC vs the priced RAROC of
    record);
  * a node that cannot be placed is counted in a LABELLED bucket rather than dropped — no pricing
    result, no booked exposure, no limit node and no tracked actual each have their own reason code
    with its own SCOPE, and the reconciliation identity scanned == rolled + excluded(ROLLUP) holds;
  * a NON-BASE-CURRENCY deal does not get a cross-currency ratio published as a figure: the limit
    ledger holds its balances in the platform base currency while risk-service quotes each
    facility's EAD in the facility's own currency, so `drawdownRate` is withheld as NULL and the
    facility is named in the MIXED_CURRENCY_LEDGER bucket, while `utilisationRate` (base over base)
    and every quoted figure stay exactly as they are. The suite proves the withheld ratio WOULD have
    been wrong by precisely the FX rate, and that the base-currency group still publishes its own;
  * the UTILISATION BASIS is stated, never assumed. The limit ledger keeps two drawn balances — the
    CURRENT `outstanding` and the GROSS LIFETIME `cumulativeDrawn` — and a node's revolving flag
    chooses between them. Section 10g draws on a revolving line and then RELEASES part of it, so the
    two balances are genuinely different numbers, and asserts that each leaf quotes the right one,
    names it in `existing.utilisationBasis`, and that a parent over both kinds says MIXED rather
    than presenting one label for two measures. It also asserts the roll-up publishes an explicit
    LEDGER_UTILISATION_BASIS_UNKNOWN bucket, so a limit node that carries NO revolving flag has a
    labelled home instead of being silently folded into "non-revolving" — which, because
    `cumulativeDrawn` is the larger balance, would inflate utilisation all the way up the ladder.
    NOTE ON COVERAGE: an actually-absent flag cannot be produced through the HTTP API — limit-service
    serialises `revolving` from a primitive boolean, so it is always present in the payload — and
    this driver cannot host a stub upstream. The suite therefore asserts the published not-computable
    bucket and the per-node basis, which is the consumer-side contract; the absent-flag branch itself
    is exercised by the client's presence test, not by a live fixture;
  * and the CLOSING INVARIANTS: after every roll-up run, the underlying deals' rating
    grade/PD/LGD/EAD, capital RWA/capitalRequired and PricingResult (including its per-facility
    detail) are byte-identical, the exposure row is untouched, the MIS composition has not moved and
    the RAROC tracking register gained no rows. A report must not move a figure.

DELIBERATELY NOT EXERCISED HERE: a whole-book (unscoped) roll-up. This suite shares a stack with
every other suite, so the booked book size is unbounded at the point it runs — an unscoped roll-up
would fan out two upstream reads per booked deal and could legitimately exceed the published
`maxTransactions` cap, which would make this suite fail for a reason that has nothing to do with the
roll-up. Both multi-deal reconciliations are therefore done over the fixture's own groups, and the
cap is asserted from the payload instead.

The risk-service outage probe (an unreadable source MUST be 502, never a zero roll-up) stops and
restarts risk-service, so it is OPT-IN: set HELIX_E2E_RAROC_OUTAGE=1 to run it. It is skipped by
default precisely because a shared-stack regression must never have a service pulled out from under
the suites that follow it.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The AAA..D master ladder, best->worst. Hardcoded on purpose: the suite asserts the SERVER bands
# on this ladder, so the expectation must not come from the server.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]

# The ladder the roll-up publishes, leaf -> root.
LEVELS = ["FACILITY", "TRANSACTION", "CIF", "GROUP"]

# Granular (per-facility) additive measures: a parent must be the EXACT sum of its children.
ADDITIVE = ["nominalAmount", "ead", "rwa", "expectedLoss", "capitalCharge"]

# Of-record (deal aggregate) additive measures — held from TRANSACTION level upward only.
OF_RECORD_ADDITIVE = ["ead", "rwa", "capitalRequired", "expectedLoss", "capitalCharge",
                      "costOfFundsAmount", "opexAmount"]

# Every excluded-bucket reason the endpoint promises to publish, IN THE ORDER it publishes them
# (count 0 when unused), so a caller can assert the reconciliation identity without first
# discovering which buckets happen to be populated.
BUCKETS = ["NO_BOOKED_EXPOSURE", "NO_RISK_RESULT", "NO_PRICING_RESULT", "NO_CAPITAL_RESULT",
           "NO_FACILITY_DETAIL", "NO_LIMIT_NODE", "LEDGER_NOT_IN_BASE_CURRENCY",
           "LEDGER_UTILISATION_BASIS_UNKNOWN", "MIXED_CURRENCY_LEDGER",
           "LEDGER_NODE_NOT_ACTIVE", "NO_TRACKED_ACTUAL", "ACTUAL_RAROC_NO_WEIGHT",
           "OFF_LADDER_GRADE"]

# The roll-up requires a NAMED actor holding a report-run role — the run is stamped into the
# append-only audit trail, so there is no default principal to fabricate.
REPORT_ACTOR = "credit.officer"

# Money is compared to the cent (both sides are already rounded to 2dp server-side); ratios at the
# emitted 6dp precision.
#
# Why the tolerances are not tighter: wherever this suite recomputes a DERIVED figure (a delta, a
# weighted mean) it necessarily works from the values the server already ROUNDED for emission, while
# the server derived it from the unrounded accumulators. One round6 can move a ratio by 5e-7 and one
# round2 can move a money figure by 0.005, so a derived comparison carries up to two of those. RATIO
# and CENT2 are sized for that; a tighter bound would fail against a perfectly correct server.
CENT = 0.005          # a figure compared DIRECTLY against its 2dp source
CENT2 = 0.02          # a money figure compared against a difference of two 2dp figures
RATIO = 2e-6          # any ratio comparison (all of them are derived on at least one side)


def call(method, path, body=None, actor=None, timeout=120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except Exception as e:                       # connection refused / read timeout
        return 0, str(e)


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


# --------------------------------------------------------------------- fixture helpers
# Every payload below is the shape already proven against the live stack by
# scripts/e2e_capital_facilities.py (spread / application / add-facility / rate-capital-price),
# scripts/e2e_concentration.py (exposure register), scripts/e2e_collections.py (limit tree build)
# and scripts/e2e_smoke.py (utilise). Nothing here is invented.

def line(v):
    return {"value": v, "sourceDocument": "raroc.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def spread(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user"), f"spread {ref}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"confirm spread {ref}")


def counterparty(name, reg):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": reg,
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING",
        "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    return must(st, cp, f"counterparty {name}")


def application(cp, amount, tenor, currency="INR"):
    """A new deal. NOTE: origination auto-creates the PRIMARY proposed facility from the headline
    request (OriginationService.create), so a plain application already has ONE facility leaf.

    `currency` is the DEAL currency and it propagates all the way down: origination stamps it on the
    auto-created proposed facility, portfolio stamps it on the exposure row at registration,
    LimitService.buildFromApplication copies it onto the facility's limit node (converting that
    node's baseAmount through FxService), and risk-service prices the facility on its NATIVE amount
    without converting anything. That divergence is what section 10f exercises."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": currency,
        "tenorMonths": tenor, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2, "secured": True},
        actor="rm.user")
    return must(st, app, "application")["reference"]


def add_facility(ref, ftype, amount, tenor, currency="INR"):
    st, f = call("POST", f"/origination/api/applications/{ref}/facilities",
                 {"facilityType": ftype, "amount": amount, "currency": currency,
                  "tenorMonths": tenor, "purpose": "roll-up fixture"}, actor="rm.user")
    return must(st, f, f"facility {ftype} on {ref}")


def facilities_of(ref):
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    return must(st, facs, f"facilities {ref}")


def rate_capital_price(ref, price=True):
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), f"confirm {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
    if price:
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def book(ref):
    st, e = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                 {"daysPastDue": 0}, actor="credit.ops")
    return must(st, e, f"register {ref}")


def group(name):
    st, g = call("POST", "/counterparty/api/initiation/groups",
                 {"name": name, "groupRmId": "rm.group", "country": "IN", "multiCountry": False},
                 actor="rm.alice")
    g = must(st, g, f"create group {name}")
    # PortfolioUpstreamClient.groupRefFor stamps "GRP-" + groupId onto the exposure row at
    # registration, so THAT — not the group's own reference — is the roll-up's group key.
    return g, "GRP-%s" % g["id"]


def tag(cp, g):
    must(*call("POST", f"/counterparty/api/initiation/counterparties/{cp['id']}/group/{g['id']}",
               actor="rm.alice"), f"tag {cp['reference']}")


def rollup(qs="", actor=REPORT_ACTOR, expect=200):
    st, v = call("GET", "/portfolio/api/raroc-rollup" + qs, actor=actor)
    if expect is None:
        return st, v
    return must(st, v, "raroc-rollup" + qs, expect)


def level(v, name):
    return next(l for l in v["levels"] if l["level"] == name)


def bucket(v, reason):
    return next((b for b in v["excluded"] if b["reason"] == reason), None)


def close(a, b, tol=CENT):
    return a is not None and b is not None and abs(a - b) <= tol


# ================================================================= 1. build the fixture

print("== 1. Fixture: a CLEAN group (2 obligors, 3 facility leaves) and a MIXED group ==")

grp, GROUP_REF = group("RAROC Rollup Clean Group")
cp_a = counterparty("Raroc Rollup Alpha Ltd", "RRA-1")
cp_b = counterparty("Raroc Rollup Bravo Ltd", "RRB-1")
# Tag BEFORE booking: PortfolioService snapshots groupRef onto the exposure row at registration.
tag(cp_a, grp)
tag(cp_b, grp)

# Deal A: the auto-created primary TERM_LOAN (200m) PLUS one added CASH_CREDIT (80m) -> 2 leaves.
deal_a = application(cp_a, 200_000_000, 60)
add_facility(deal_a, "CASH_CREDIT", 80_000_000, 12)
spread(deal_a)
rate_capital_price(deal_a)
exp_a = book(deal_a)

# Deal B: the auto-created primary TERM_LOAN only (100m) -> 1 leaf.
deal_b = application(cp_b, 100_000_000, 48)
spread(deal_b)
rate_capital_price(deal_b)
exp_b = book(deal_b)

facs_a = facilities_of(deal_a)
facs_b = facilities_of(deal_b)
check("deal A carries two proposed facilities, deal B one (the primary is auto-created)",
      len(facs_a) == 2 and len(facs_b) == 1, f"{len(facs_a)} / {len(facs_b)}")
check("both deals booked into the same group",
      exp_a["groupRef"] == GROUP_REF and exp_b["groupRef"] == GROUP_REF,
      f"{exp_a.get('groupRef')} / {exp_b.get('groupRef')} vs {GROUP_REF}")
FAC_REFS_A = {f["reference"] for f in facs_a}
FAC_REFS_B = {f["reference"] for f in facs_b}
FAC_TYPES_A = {f["facilityType"] for f in facs_a}
# Sanctioned nominal across the clean group: 200m + 80m (deal A) + 100m (deal B).
CLEAN_NOMINAL = 380_000_000.0

# EXISTING side: build the limit tree and DRAW on it, so utilised != sanctioned and the existing
# figures are genuinely different numbers from the of-record ones.
must(*call("POST", f"/limits/api/limits/build/{deal_a}", actor="credit.ops"), "limit tree A")
must(*call("POST", f"/limits/api/limits/build/{deal_b}", actor="credit.ops"), "limit tree B")
st, nodes_a = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_a}")
nodes_a = must(st, nodes_a, "limit nodes A")
fac_nodes_a = [n for n in nodes_a if n.get("facilityRef")]
check("limit tree A exposes a node per facility", len(fac_nodes_a) == 2, str(len(fac_nodes_a)))
drawn = 0.0
if fac_nodes_a:
    n0 = fac_nodes_a[0]
    amount = int(float(n0["baseAmount"] or n0["sanctionedAmount"]) * 0.30)
    st, ur = call("POST", "/limits/api/limits/utilise",
                  {"cif": cp_a["reference"], "productProcessor": "FINACLE",
                   "actions": [{"lineId": n0["reference"], "action": "UTILISE", "amount": amount,
                                "currency": "INR", "transactionRef": "RAROC-ROLLUP-1"}]},
                  actor="product.processor")
    ur = must(st, ur, "utilise on deal A facility 1")
    check("drawdown recorded on deal A facility 1", ur["results"][0]["success"], str(ur["results"][0]))
    # Read the drawn figure back from the LEDGER rather than assuming the request went through, so a
    # rejected utilisation fails exactly one assertion (above) instead of cascading into every
    # existing-side check with a bogus expectation.
    drawn = float(amount) if ur["results"][0]["success"] else 0.0

# EXISTING RAROC: compute a tracked ACTUAL for both clean-group deals so of-record != existing.
for ref in (deal_a, deal_b):
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/raroc/compute"
                       f"?period=Q1&realisedProvisionDelta=250000", actor="portfolio.manager"),
         f"actual RAROC {ref}")

# ---- the MIXED group: two deals that each exercise a different labelled bucket ----
grp_x, GROUP_X = group("RAROC Rollup Mixed Group")
# Deal C: rated + capitalised + booked, never PRICED -> NO_PRICING_RESULT (out of the ladder).
cp_c = counterparty("Raroc Rollup Charlie Ltd", "RRC-1")
tag(cp_c, grp_x)
deal_c = application(cp_c, 60_000_000, 36)
spread(deal_c)
rate_capital_price(deal_c, price=False)
exp_c = book(deal_c)
# Deal D: fully priced and booked, but NO limit tree and NO tracked actual -> IN the ladder with
# its existing side missing: NO_LIMIT_NODE (utilisation scope) + NO_TRACKED_ACTUAL (actual scope).
cp_d = counterparty("Raroc Rollup Delta Ltd", "RRD-1")
tag(cp_d, grp_x)
deal_d = application(cp_d, 40_000_000, 24)
spread(deal_d)
rate_capital_price(deal_d)
exp_d = book(deal_d)
check("the mixed group booked both of its deals",
      exp_c["groupRef"] == GROUP_X and exp_d["groupRef"] == GROUP_X,
      f"{exp_c.get('groupRef')} / {exp_d.get('groupRef')} vs {GROUP_X}")


# ---- the FX group: ONE deal in a NON-BASE currency, drawn on ----------------------------------
# Built HERE, before section 2's MIS snapshot, because section 13 asserts the certified MIS
# composition is byte-identical across the suite — a deal booked later would move totalEad and fail
# that invariant for a reason that has nothing to do with the roll-up. Same for the revolving probe
# below.
#
# USD on purpose. limit-service holds its ledger in the platform BASE currency: LimitService.child()
# stores baseAmount = fx.toBase(amount, currency) and UtilisationService posts the CONVERTED amount
# onto outstanding / cumulativeDrawn. risk-service does NOT convert — CapitalEngine prices each
# facility on its native amount times a CCF. So on a non-base-currency deal the ledger side of
# `existing` and the granular EAD are in different units, and any ratio across them is wrong by the
# FX rate. Section 10f proves the roll-up refuses that ratio instead of publishing it.
st, fxv = call("GET", "/limits/api/limits/eod/fx")
fxv = must(st, fxv, "limit-service FX view")
BASE_CCY = fxv["base"]
FX_CCY = "USD"
# Base currency and rate are QUOTED from the service that owns them, never hardcoded here: FxService
# is the only implementation of these numbers and a second copy in the suite would be the very defect
# the platform's one-owner rule exists to prevent.
FX_RATE = float(fxv["rates"][FX_CCY])
check("limit-service publishes a base currency and a non-unit rate for the FX probe currency",
      BASE_CCY != FX_CCY and FX_RATE > 1.0, f"base={BASE_CCY} {FX_CCY}={FX_RATE}")

grp_u, GROUP_U = group("RAROC Rollup FX Group")
cp_u = counterparty("Raroc Rollup Uniform Ltd", "RRU-1")
tag(cp_u, grp_u)
# Native USD 600k -> base ~49.8m at the seeded rate: the same order of magnitude in BASE as the INR
# deals above, so the drawdown clears the same obligor / exposure-norm / country checks they do.
FX_NATIVE = 600_000.0
deal_u = application(cp_u, FX_NATIVE, 60, currency=FX_CCY)
# The spread stays in the proven INR shape: it exists only to satisfy spreadConfirmed (the
# due-diligence gate on the capital path) and nothing in the roll-up reads its currency. Changing it
# would add an FX dependency to this fixture for no assertion in return.
spread(deal_u)
rate_capital_price(deal_u)
exp_u = book(deal_u)
check("the FX deal is booked in its own non-base currency",
      exp_u["groupRef"] == GROUP_U and exp_u["currency"] == FX_CCY,
      f"{exp_u.get('groupRef')} / {exp_u.get('currency')}")

must(*call("POST", f"/limits/api/limits/build/{deal_u}", actor="credit.ops"), "limit tree U")
st, nodes_u = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_u}")
nodes_u = must(st, nodes_u, "limit nodes U")
fac_nodes_u = [n for n in nodes_u if n.get("facilityRef")]
check("the FX deal's limit node carries the DEAL currency, not the base currency",
      len(fac_nodes_u) == 1 and fac_nodes_u[0]["currency"] == FX_CCY,
      f"{len(fac_nodes_u)} node(s), currency={fac_nodes_u[0]['currency'] if fac_nodes_u else None}")
FX_DRAWN_NATIVE = 0.0
node_u = fac_nodes_u[0] if fac_nodes_u else None
if node_u:
    check("...and limit-service DID convert it: baseAmount is the sanctioned amount at the FX rate",
          close(float(node_u["baseAmount"]), float(node_u["sanctionedAmount"]) * FX_RATE, CENT2)
          and abs(float(node_u["baseAmount"]) - float(node_u["sanctionedAmount"])) > CENT,
          f"base={node_u['baseAmount']} native={node_u['sanctionedAmount']} rate={FX_RATE}")
    # Draw 30% of the NATIVE limit, posted in the DEAL currency exactly as a product processor would.
    # UtilisationService converts it to base before it touches the balances.
    draw_native = round(float(node_u["sanctionedAmount"]) * 0.30, 2)
    st, ur = call("POST", "/limits/api/limits/utilise",
                  {"cif": cp_u["reference"], "productProcessor": "FINACLE",
                   "actions": [{"lineId": node_u["reference"], "action": "UTILISE",
                                "amount": draw_native, "currency": FX_CCY,
                                "transactionRef": "RAROC-ROLLUP-FX-1"}]},
                  actor="product.processor")
    ur = must(st, ur, "utilise on the FX deal's facility")
    check("a drawdown is recorded on the FX deal, in the deal currency",
          ur["results"][0]["success"], str(ur["results"][0]))
    FX_DRAWN_NATIVE = draw_native if ur["results"][0]["success"] else 0.0

# ---- the REVOLVING group: one INR deal whose two facilities read DIFFERENT ledger balances ----
# A revolving line's utilisation is its CURRENT outstanding; a non-revolving line's is its GROSS
# LIFETIME cumulativeDrawn. UtilisationService bumps both on a UTILISE and reduces only `outstanding`
# on a RELEASE, so drawing and then releasing on the revolving leg makes the two balances genuinely
# different numbers — which is the only way to prove the roll-up reads the right one rather than
# defaulting to the larger. Section 10g does that.
grp_r, GROUP_R = group("RAROC Rollup Revolving Group")
cp_r = counterparty("Raroc Rollup Romeo Ltd", "RRR-1")
tag(cp_r, grp_r)
deal_r = application(cp_r, 50_000_000, 60)                      # primary TERM_LOAN (non-revolving)
add_facility(deal_r, "CASH_CREDIT", 40_000_000, 12)             # CASH_CREDIT (revolving)
spread(deal_r)
rate_capital_price(deal_r)
exp_r = book(deal_r)
facs_r = facilities_of(deal_r)
FAC_TERM_R = next((f["reference"] for f in facs_r if f["facilityType"] == "TERM_LOAN"), None)
FAC_CC_R = next((f["reference"] for f in facs_r if f["facilityType"] == "CASH_CREDIT"), None)
check("the revolving-probe deal carries one TERM_LOAN and one CASH_CREDIT facility",
      len(facs_r) == 2 and FAC_TERM_R and FAC_CC_R,
      str([(f["reference"], f["facilityType"]) for f in facs_r]))
must(*call("POST", f"/limits/api/limits/build/{deal_r}", actor="credit.ops"), "limit tree R")
st, nodes_r = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_r}")
nodes_r = must(st, nodes_r, "limit nodes R")
NODE_R = {n["facilityRef"]: n for n in nodes_r if n.get("facilityRef")}
check("limit-service resolved the two legs to OPPOSITE revolving flags (the fixture's premise)",
      NODE_R.get(FAC_CC_R, {}).get("revolving") is True
      and NODE_R.get(FAC_TERM_R, {}).get("revolving") is False,
      f"CC={NODE_R.get(FAC_CC_R, {}).get('revolving')} "
      f"TERM={NODE_R.get(FAC_TERM_R, {}).get('revolving')}")


def utilise_r(line, action, amount, txn):
    st_, r_ = call("POST", "/limits/api/limits/utilise",
                   {"cif": cp_r["reference"], "productProcessor": "FINACLE",
                    "actions": [{"lineId": line, "action": action, "amount": amount,
                                 "currency": "INR", "transactionRef": txn}]},
                   actor="product.processor")
    r_ = must(st_, r_, f"{action} {amount} on {line}")
    check(f"revolving probe: {action} {amount:.0f} booked on the ledger",
          r_["results"][0]["success"], str(r_["results"][0]))
    return r_["results"][0]["success"]


R_TERM_DRAW, R_CC_DRAW, R_CC_RELEASE = 10_000_000.0, 12_000_000.0, 7_000_000.0
if FAC_TERM_R in NODE_R and FAC_CC_R in NODE_R:
    utilise_r(NODE_R[FAC_TERM_R]["reference"], "UTILISE", R_TERM_DRAW, "RAROC-ROLLUP-REV-T1")
    utilise_r(NODE_R[FAC_CC_R]["reference"], "UTILISE", R_CC_DRAW, "RAROC-ROLLUP-REV-C1")
    # The release is what separates the two balances: outstanding falls, cumulativeDrawn does not.
    utilise_r(NODE_R[FAC_CC_R]["reference"], "RELEASE", R_CC_RELEASE, "RAROC-ROLLUP-REV-C2")
    st, nodes_r = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_r}")
    nodes_r = must(st, nodes_r, "limit nodes R (after postings)")
    NODE_R = {n["facilityRef"]: n for n in nodes_r if n.get("facilityRef")}
    _cc, _tl = NODE_R.get(FAC_CC_R) or {}, NODE_R.get(FAC_TERM_R) or {}
    check("the ledger now holds TWO DIFFERENT drawn balances on the revolving leg "
          "(release cut outstanding, not lifetime draws)",
          float(_cc.get("outstanding") or 0) < float(_cc.get("cumulativeDrawn") or 0) - CENT
          and close(float(_tl.get("outstanding") or 0), float(_tl.get("cumulativeDrawn") or 0)),
          f"CC out={_cc.get('outstanding')} drawn={_cc.get('cumulativeDrawn')} / "
          f"TERM out={_tl.get('outstanding')} drawn={_tl.get('cumulativeDrawn')}")


# ---- the MIXED group: one NON-BASE deal and one BASE deal, both drawn on -----------------------
# Built HERE for the reason the FX fixture above states, and which cost a regression cycle to
# relearn: section 13 asserts the certified MIS composition is byte-identical across the suite, so a
# deal booked LATER moves totalEad and fails that invariant for a reason that has nothing to do with
# the roll-up. The assertions that use this fixture live in section 12b; only the CREATION belongs
# up here.
grp_mx, GROUP_MX = group("RAROC Rollup Mixed Group")
cp_mx_u = counterparty("Raroc Mixed FX Ltd", "RRMX-U")
cp_mx_i = counterparty("Raroc Mixed Base Ltd", "RRMX-I")
tag(cp_mx_u, grp_mx)
tag(cp_mx_i, grp_mx)

deal_mx_u = application(cp_mx_u, FX_NATIVE, 60, currency=FX_CCY)   # unprovable basis
deal_mx_i = application(cp_mx_i, 30_000_000.0, 60)                 # INR: wholly provable
for r in (deal_mx_u, deal_mx_i):
    spread(r)
    rate_capital_price(r)
    book(r)
    must(*call("POST", f"/limits/api/limits/build/{r}", actor="credit.ops"), f"limit tree {r}")

# Draw on BOTH so each side has a real numerator — a withheld ratio must be distinguishable from
# "nothing drawn", which is the whole point of the null-versus-zero split in variance().
for ref, cp in ((deal_mx_u, cp_mx_u), (deal_mx_i, cp_mx_i)):
    st, nds = call("GET", f"/limits/api/limits/by-application?applicationRef={ref}")
    nds = must(st, nds, f"nodes {ref}")
    leaf = next(n for n in nds if n.get("facilityRef"))
    amt = int(float(leaf["baseAmount"] or leaf["sanctionedAmount"]) * 0.25)
    st, ur = call("POST", "/limits/api/limits/utilise",
                  {"cif": cp["reference"], "productProcessor": "FINACLE",
                   "actions": [{"lineId": leaf["reference"], "action": "UTILISE", "amount": amt,
                                "currency": "INR", "transactionRef": f"RAROC-MIX-{cp['reference']}"}]},
                  actor="product.processor")
    ur = must(st, ur, f"utilise {ref}")
    check(f"drawdown recorded on the mixed group's {ref} leaf", ur["results"][0]["success"],
          str(ur["results"][0]))


# ============================================ 2. authoritative snapshot BEFORE any roll-up

print("\n== 2. Snapshot the authoritative figures BEFORE the roll-up runs ==")
st, risk_a_before = call("GET", f"/risk/api/risk/{deal_a}")
risk_a_before = must(st, risk_a_before, "risk summary A (before)")
st, risk_b_before = call("GET", f"/risk/api/risk/{deal_b}")
risk_b_before = must(st, risk_b_before, "risk summary B (before)")
st, comp_before = call("GET", "/portfolio/api/mis/composition")
comp_before = must(st, comp_before, "composition (before)")
per_fac_a = (risk_a_before["pricing"].get("detail") or {}).get("perFacility") or []
check("risk-service publishes a per-facility pricing breakdown for deal A",
      len(per_fac_a) == 2, str(len(per_fac_a)))
check("...and its references are exactly the proposed facilities origination created",
      {f["facilityReference"] for f in per_fac_a} == FAC_REFS_A,
      f"{[f['facilityReference'] for f in per_fac_a]} vs {sorted(FAC_REFS_A)}")


# ================================================== 3. shape of the DETAILED group roll-up

print("\n== 3. DETAILED roll-up: the four-level ladder, group-rooted ==")
v = rollup(f"?groupRef={GROUP_REF}&output=DETAILED")
check("basis declares the quoted of-record / granular / existing semantics",
      v["basis"] == "QUOTED_GRANULAR_OF_RECORD_VS_EXISTING", str(v.get("basis")))
check("the endpoint asserts, machine-readably, that it quoted rather than recomputed",
      v["quotedNotRecomputed"] is True and v["deterministic"] is True,
      f"quoted={v.get('quotedNotRecomputed')} deterministic={v.get('deterministic')}")
check("the payload NAMES which family is the figure of record",
      v["authoritativeFamily"] == "ofRecord", str(v.get("authoritativeFamily")))
check("ladder is FACILITY -> TRANSACTION -> CIF -> GROUP", v["ladder"] == LEVELS, str(v.get("ladder")))
check("all four levels are always reported", [l["level"] for l in v["levels"]] == LEVELS,
      str([l["level"] for l in v["levels"]]))
check("scope is echoed back from the response, not the request",
      v["groupRef"] == GROUP_REF and v["counterpartyRef"] is None and v["reference"] is None,
      f"{v.get('groupRef')} / {v.get('counterpartyRef')} / {v.get('reference')}")
check("the fan-out cap is published so a refusal is predictable, not a surprise",
      isinstance(v["maxTransactions"], int) and v["maxTransactions"] > 0, str(v.get("maxTransactions")))

check("exactly one group node in scope", len(v["tree"]) == 1, str(len(v["tree"])))
g = v["tree"][0]
check("the group node is the group of record", g["nodeRef"] == GROUP_REF and g["level"] == "GROUP",
      f"{g.get('nodeRef')} {g.get('level')}")
check("group has two CIF children", len(g["children"]) == 2, str(len(g["children"])))
cif_by_ref = {c["nodeRef"]: c for c in g["children"]}
check("both obligors appear as CIF nodes",
      cp_a["reference"] in cif_by_ref and cp_b["reference"] in cif_by_ref, str(list(cif_by_ref)))
cif_a, cif_b = cif_by_ref[cp_a["reference"]], cif_by_ref[cp_b["reference"]]
tx_a = cif_a["children"][0]
tx_b = cif_b["children"][0]
check("each CIF has exactly its one transaction",
      len(cif_a["children"]) == 1 and len(cif_b["children"]) == 1
      and tx_a["nodeRef"] == deal_a and tx_b["nodeRef"] == deal_b,
      f"{tx_a.get('nodeRef')} / {tx_b.get('nodeRef')}")
check("deal A has TWO facility leaves, deal B has ONE",
      len(tx_a["children"]) == 2 and len(tx_b["children"]) == 1,
      f"{len(tx_a['children'])} / {len(tx_b['children'])}")
check("every leaf is level FACILITY and carries no children",
      all(f["level"] == "FACILITY" and f["children"] == []
          for f in tx_a["children"] + tx_b["children"]))
check("group counts 2 transactions and 3 facilities",
      g["transactionCount"] == 2 and g["facilityCount"] == 3,
      f"{g.get('transactionCount')} / {g.get('facilityCount')}")
check("each node names its parent on the ladder (the tree is navigable both ways)",
      g["parentRef"] is None and cif_a["parentRef"] == GROUP_REF
      and tx_a["parentRef"] == cp_a["reference"]
      and all(f["parentRef"] == deal_a for f in tx_a["children"]),
      f"{cif_a.get('parentRef')} / {tx_a.get('parentRef')}")


# ================================ 4. the three families are kept apart and labelled

print("\n== 4. THREE families: of-record is authoritative, granular is not, existing is the book ==")
check("the of-record family is flagged AUTHORITATIVE at every level that holds it",
      all(level(v, n)["ofRecord"]["authoritative"] is True for n in ("TRANSACTION", "CIF", "GROUP")),
      str([level(v, n)["ofRecord"]["authoritative"] for n in ("TRANSACTION", "CIF", "GROUP")]))
check("the granular per-facility family is flagged authoritative=FALSE everywhere",
      all(level(v, n)["projected"]["authoritative"] is False for n in LEVELS)
      and all(f["projected"]["authoritative"] is False for f in tx_a["children"]),
      str([level(v, n)["projected"]["authoritative"] for n in LEVELS]))
check("the of-record aggregate is ABSENT at FACILITY level — never pro-rated down",
      level(v, "FACILITY")["ofRecord"] is None
      and all(f["ofRecord"] is None for f in tx_a["children"] + tx_b["children"]),
      str(level(v, "FACILITY")["ofRecord"]))
check("TRANSACTION and above DO carry the of-record aggregate",
      all(level(v, n)["ofRecord"] is not None for n in ("TRANSACTION", "CIF", "GROUP"))
      and tx_a["ofRecord"] is not None and cif_a["ofRecord"] is not None and g["ofRecord"] is not None)
check("both deterministic families carry a note that says which one to quote",
      "AUTHORITATIVE" in g["ofRecord"]["note"] and "NOT the aggregate of record" in g["projected"]["note"],
      f"{g['ofRecord']['note'][:60]} | {g['projected']['note'][:60]}")
check("a FACILITY node says IN WORDS that the deal-granular measures are not held there",
      "per DEAL" in tx_a["children"][0]["existing"]["granularityNote"],
      tx_a["children"][0]["existing"]["granularityNote"][:120])


# ================================================ 5. EXACT summation at every join

print("\n== 5. Every parent is the EXACT sum of its children (all three joins) ==")


def sum_children(children, field, family="projected"):
    return sum(c[family][field] for c in children)


for name, parent, children in (
    ("transaction A <- its 2 facilities", tx_a, tx_a["children"]),
    ("transaction B <- its 1 facility", tx_b, tx_b["children"]),
    ("CIF A <- its transactions", cif_a, cif_a["children"]),
    ("CIF B <- its transactions", cif_b, cif_b["children"]),
    ("group <- its 2 CIFs", g, g["children"]),
):
    bad = []
    for f in ADDITIVE:
        want = sum_children(children, f)
        got = parent["projected"][f]
        if abs(got - want) > CENT:
            bad.append(f"{f}: parent={got} children sum={want}")
    check(f"granular additive measures sum exactly — {name}", not bad, "; ".join(bad))

for name, parent, children in (
    ("CIF A <- its transactions", cif_a, cif_a["children"]),
    ("group <- its 2 CIFs", g, g["children"]),
):
    bad = []
    for f in OF_RECORD_ADDITIVE:
        want = sum_children(children, f, "ofRecord")
        got = parent["ofRecord"][f]
        if abs(got - want) > CENT:
            bad.append(f"{f}: parent={got} children sum={want}")
    check(f"OF-RECORD additive measures sum exactly — {name}", not bad, "; ".join(bad))

# The two facilities of deal A were sized 200m and 80m; the granular EADs must reflect BOTH, so the
# parent is provably not just the primary facility carried up.
fa_eads = sorted(f["projected"]["ead"] for f in tx_a["children"])
check("both of deal A's facilities carry a non-zero granular EAD",
      len(fa_eads) == 2 and fa_eads[0] > 0, str(fa_eads))
check("deal A's granular EAD equals the sum of BOTH facility EADs (not just the primary)",
      close(tx_a["projected"]["ead"], fa_eads[0] + fa_eads[1])
      and tx_a["projected"]["ead"] > fa_eads[1],
      f"{tx_a['projected']['ead']} vs {fa_eads}")
check("granular nominal across the group is the three facility amounts (200m + 80m + 100m)",
      close(g["projected"]["nominalAmount"], CLEAN_NOMINAL), str(g["projected"]["nominalAmount"]))

print("\n== 5b. Parent ratios are the STATED weighted mean of the quoted child ratios ==")
for name, parent, children in (
    ("transaction A", tx_a, tx_a["children"]),
    ("CIF A", cif_a, cif_a["children"]),
    ("group", g, g["children"]),
):
    cap = sum_children(children, "capitalCharge")
    ead = sum_children(children, "ead")
    want_raroc = (sum(c["projected"]["raroc"] * c["projected"]["capitalCharge"] for c in children) / cap) if cap else 0.0
    want_rate = (sum(c["projected"]["recommendedRate"] * c["projected"]["ead"] for c in children) / ead) if ead else 0.0
    want_hurdle = (sum(c["projected"]["hurdleRaroc"] * c["projected"]["capitalCharge"] for c in children) / cap) if cap else 0.0
    check(f"{name}: granular RAROC is the capital-charge-weighted mean of its children",
          close(parent["projected"]["raroc"], want_raroc, RATIO),
          f"{parent['projected']['raroc']} vs {want_raroc}")
    check(f"{name}: granular rate is the EAD-weighted mean of its children",
          close(parent["projected"]["recommendedRate"], want_rate, RATIO),
          f"{parent['projected']['recommendedRate']} vs {want_rate}")
    check(f"{name}: granular hurdle is the capital-charge-weighted mean of its children",
          close(parent["projected"]["hurdleRaroc"], want_hurdle, RATIO),
          f"{parent['projected']['hurdleRaroc']} vs {want_hurdle}")
    check(f"{name}: the weighting basis is NAMED (a mean, never a recompute)",
          parent["projected"]["rarocBasis"] == "CAPITAL_WEIGHTED_MEAN"
          and parent["projected"]["rateBasis"] == "EAD_WEIGHTED_MEAN",
          f"{parent['projected']['rarocBasis']} / {parent['projected']['rateBasis']}")

# The of-record family's leaf is the TRANSACTION, so the CIF/group means are taken over deals.
for name, parent, children in (
    ("CIF A", cif_a, cif_a["children"]),
    ("group", g, g["children"]),
):
    cap = sum_children(children, "capitalCharge", "ofRecord")
    ead = sum_children(children, "ead", "ofRecord")
    want_raroc = (sum(c["ofRecord"]["raroc"] * c["ofRecord"]["capitalCharge"] for c in children) / cap) if cap else 0.0
    want_rate = (sum(c["ofRecord"]["recommendedRate"] * c["ofRecord"]["ead"] for c in children) / ead) if ead else 0.0
    check(f"{name}: OF-RECORD RAROC is the capital-charge-weighted mean of its deals",
          close(parent["ofRecord"]["raroc"], want_raroc, RATIO),
          f"{parent['ofRecord']['raroc']} vs {want_raroc}")
    check(f"{name}: OF-RECORD rate is the EAD-weighted mean of its deals",
          close(parent["ofRecord"]["recommendedRate"], want_rate, RATIO),
          f"{parent['ofRecord']['recommendedRate']} vs {want_rate}")

check("a FACILITY leaf declares its granular ratios QUOTED, not averaged",
      all(f["projected"]["rarocBasis"] == "QUOTED" and f["projected"]["rateBasis"] == "QUOTED"
          for f in tx_a["children"]),
      str([f["projected"]["rarocBasis"] for f in tx_a["children"]]))
check("a TRANSACTION node declares its OF-RECORD ratios QUOTED (it is that family's leaf)",
      tx_a["ofRecord"]["rarocBasis"] == "QUOTED" and tx_a["ofRecord"]["rateBasis"] == "QUOTED",
      f"{tx_a['ofRecord']['rarocBasis']} / {tx_a['ofRecord']['rateBasis']}")


# ================================================== 6. level totals reconcile across levels

print("\n== 6. The four LEVEL totals are the same figure — only the node count changes ==")
lv = {name: level(v, name) for name in LEVELS}
bad = []
for f in ADDITIVE:
    vals = {name: lv[name]["projected"][f] for name in LEVELS}
    if max(vals.values()) - min(vals.values()) > CENT:
        bad.append(f"{f}: {vals}")
check("every granular additive measure is identical at all four levels", not bad, "; ".join(bad))
bad = []
for f in OF_RECORD_ADDITIVE:
    vals = {n: lv[n]["ofRecord"][f] for n in ("TRANSACTION", "CIF", "GROUP")}
    if max(vals.values()) - min(vals.values()) > CENT:
        bad.append(f"{f}: {vals}")
check("every of-record additive measure is identical from TRANSACTION to GROUP", not bad, "; ".join(bad))
check("level node counts describe the tree",
      lv["GROUP"]["nodeCount"] == 1 and lv["CIF"]["nodeCount"] == 2
      and lv["TRANSACTION"]["nodeCount"] == 2 and lv["FACILITY"]["nodeCount"] == 3,
      str({k: lv[k]["nodeCount"] for k in LEVELS}))
check("the GROUP level total equals the single group node",
      all(close(lv["GROUP"]["projected"][f], g["projected"][f]) for f in ADDITIVE)
      and all(close(lv["GROUP"]["ofRecord"][f], g["ofRecord"][f]) for f in OF_RECORD_ADDITIVE),
      str({f: (lv['GROUP']['projected'][f], g['projected'][f]) for f in ADDITIVE}))
check("the FACILITY level total equals the sum of the three leaves",
      close(lv["FACILITY"]["projected"]["ead"],
            sum(f["projected"]["ead"] for f in tx_a["children"] + tx_b["children"])),
      str(lv["FACILITY"]["projected"]["ead"]))
check("the FACILITY level declares booked measures NOT held at its granularity (never imputed)",
      lv["FACILITY"]["existing"]["bookedEad"] is None
      and lv["FACILITY"]["existing"]["bookedRwa"] is None
      and lv["FACILITY"]["existing"]["actualRaroc"] is None,
      str(lv["FACILITY"]["existing"]))
check("TRANSACTION and above DO carry the booked measures",
      lv["TRANSACTION"]["existing"]["bookedEad"] is not None
      and lv["GROUP"]["existing"]["bookedEad"] is not None)
check("booked EAD sums up the ladder identically from TRANSACTION to GROUP",
      close(lv["TRANSACTION"]["existing"]["bookedEad"], lv["GROUP"]["existing"]["bookedEad"])
      and close(lv["CIF"]["existing"]["bookedEad"], lv["GROUP"]["existing"]["bookedEad"]),
      f"{lv['TRANSACTION']['existing']['bookedEad']} / {lv['CIF']['existing']['bookedEad']}"
      f" / {lv['GROUP']['existing']['bookedEad']}")
check("utilisation sums up the ladder identically from FACILITY to GROUP",
      close(lv["FACILITY"]["existing"]["utilised"], lv["GROUP"]["existing"]["utilised"])
      and close(lv["FACILITY"]["existing"]["sanctioned"], lv["GROUP"]["existing"]["sanctioned"]),
      f"{lv['FACILITY']['existing']} vs {lv['GROUP']['existing']}")


# ============================================ 7. SUMMARY == DETAILED, aggregated

print("\n== 7. The SUMMARY output's figures are the DETAILED output's, aggregated ==")
s = rollup(f"?groupRef={GROUP_REF}&output=SUMMARY")
check("SUMMARY echoes its output shape", s["output"] == "SUMMARY", str(s.get("output")))
check("DETAILED echoes its output shape", v["output"] == "DETAILED", str(v.get("output")))
check("SUMMARY carries NO node tree (that is the whole difference)", s["tree"] == [], str(len(s["tree"])))
check("DETAILED carries the node tree", len(v["tree"]) == 1)
mismatch = []
for name in LEVELS:
    ls, ld = level(s, name), level(v, name)
    if ls["nodeCount"] != ld["nodeCount"]:
        mismatch.append(f"{name}.nodeCount {ls['nodeCount']} != {ld['nodeCount']}")
    for f in ADDITIVE + ["raroc", "recommendedRate", "hurdleRaroc", "rarocBasis"]:
        if ls["projected"][f] != ld["projected"][f]:
            mismatch.append(f"{name}.projected.{f} {ls['projected'][f]} != {ld['projected'][f]}")
    if (ls["ofRecord"] is None) != (ld["ofRecord"] is None):
        mismatch.append(f"{name}.ofRecord presence differs")
    elif ls["ofRecord"] is not None:
        for f in OF_RECORD_ADDITIVE + ["raroc", "recommendedRate", "rarocDeltaVsGranular"]:
            if ls["ofRecord"][f] != ld["ofRecord"][f]:
                mismatch.append(f"{name}.ofRecord.{f} {ls['ofRecord'][f]} != {ld['ofRecord'][f]}")
    for f in ("sanctioned", "utilised", "bookedEad", "bookedRwa", "actualRaroc"):
        if ls["existing"][f] != ld["existing"][f]:
            mismatch.append(f"{name}.existing.{f} {ls['existing'][f]} != {ld['existing'][f]}")
check("every SUMMARY level figure is byte-identical to the DETAILED level figure",
      not mismatch, "; ".join(mismatch[:6]))
check("SUMMARY reports the same population and buckets as DETAILED",
      s["scannedTransactions"] == v["scannedTransactions"]
      and s["rolledTransactions"] == v["rolledTransactions"]
      and s["rolledFacilities"] == v["rolledFacilities"]
      and s["excluded"] == v["excluded"],
      f"{s['scannedTransactions']}/{s['rolledTransactions']} vs "
      f"{v['scannedTransactions']}/{v['rolledTransactions']}")
st, bad_out = rollup(f"?groupRef={GROUP_REF}&output=WEEKLY", expect=None)
check("an unknown output shape is rejected (400), never silently defaulted",
      st == 400, f"{st} {bad_out}")


# ======================================= 8. every quoted figure equals its source, byte for byte

print("\n== 8. Quoted figures equal the authoritative source BYTE FOR BYTE ==")
q = tx_a["dealQuoted"]
check("a TRANSACTION node carries the deal's own authoritative aggregate", q is not None)
check("a CIF / GROUP / FACILITY node carries no dealQuoted (it belongs to one deal only)",
      cif_a["dealQuoted"] is None and g["dealQuoted"] is None
      and all(f["dealQuoted"] is None for f in tx_a["children"]))
rating, capital, pricing = risk_a_before["rating"], risk_a_before["capital"], risk_a_before["pricing"]
check("quoted rating == risk-service rating of record (grade / PD / LGD / EAD)",
      q["grade"] == rating["finalGrade"] and q["pd"] == rating["pd"]
      and q["lgd"] == rating["lgd"] and q["ratingEad"] == rating["ead"],
      f"{q['grade']}/{q['pd']}/{q['lgd']}/{q['ratingEad']} vs "
      f"{rating['finalGrade']}/{rating['pd']}/{rating['lgd']}/{rating['ead']}")
check("quoted capital == risk-service CapitalResult of record (RWA / capitalRequired / EAD / class)",
      q["capitalRwa"] == capital["rwa"] and q["capitalRequired"] == capital["capitalRequired"]
      and q["capitalEad"] == capital["ead"] and q["exposureClass"] == capital["exposureClass"],
      f"{q['capitalRwa']}/{q['capitalRequired']} vs {capital['rwa']}/{capital['capitalRequired']}")
check("quoted pricing == risk-service PricingResult of record "
      "(rate / RAROC / hurdle / EL / capital charge / EAD / CoF / opex)",
      q["recommendedRate"] == pricing["recommendedRate"] and q["raroc"] == pricing["raroc"]
      and q["hurdleRaroc"] == pricing["hurdleRaroc"] and q["expectedLoss"] == pricing["expectedLoss"]
      and q["capitalCharge"] == pricing["capitalCharge"] and q["pricingEad"] == pricing["ead"]
      and q["belowHurdle"] == pricing["belowHurdle"]
      and q["costOfFundsAmount"] == pricing["costOfFundsAmount"]
      and q["opexAmount"] == pricing["opexAmount"],
      f"{q['raroc']}/{q['recommendedRate']} vs {pricing['raroc']}/{pricing['recommendedRate']}")
check("quoted booked figures == this book's exposure row (EAD / RWA / capitalRequired)",
      q["bookedEad"] == exp_a["ead"] and q["bookedRwa"] == exp_a["rwa"]
      and q["bookedCapitalRequired"] == exp_a["capitalRequired"],
      f"{q['bookedEad']}/{q['bookedRwa']} vs {exp_a['ead']}/{exp_a['rwa']}")
st, track_a = call("GET", f"/portfolio/api/portfolio/exposures/{deal_a}/raroc/latest")
track_a = must(st, track_a, "raroc tracking latest A")
check("the tracked actual RAROC on a transaction node == the RarocTracking row, byte for byte",
      tx_a["existing"]["actualRaroc"] == track_a["actualRaroc"]
      and track_a["periodLabel"] == "Q1",
      f"{tx_a['existing']['actualRaroc']} vs {track_a['actualRaroc']}")

# The TRANSACTION node's OF-RECORD block is the same authoritative rows, quoted again — the two
# must agree with each other and with risk-service, or the surface contradicts itself.
orr = tx_a["ofRecord"]
check("the transaction's of-record block IS the deal's PricingResult + CapitalResult, verbatim",
      orr["ead"] == pricing["ead"] and orr["expectedLoss"] == pricing["expectedLoss"]
      and orr["capitalCharge"] == pricing["capitalCharge"]
      and orr["costOfFundsAmount"] == pricing["costOfFundsAmount"]
      and orr["opexAmount"] == pricing["opexAmount"]
      and orr["raroc"] == pricing["raroc"] and orr["recommendedRate"] == pricing["recommendedRate"]
      and orr["hurdleRaroc"] == pricing["hurdleRaroc"]
      and orr["rwa"] == capital["rwa"] and orr["capitalRequired"] == capital["capitalRequired"],
      f"{orr['ead']}/{orr['raroc']}/{orr['rwa']} vs "
      f"{pricing['ead']}/{pricing['raroc']}/{capital['rwa']}")
check("belowHurdle is counted, not recomputed, at transaction level",
      orr["belowHurdleTransactions"] == (1 if pricing["belowHurdle"] else 0)
      and orr["transactionCount"] == 1,
      f"{orr['belowHurdleTransactions']} vs {pricing['belowHurdle']}")
check("of-record is reconciled against the granular build-up, and the gap is PUBLISHED",
      close(orr["eadDeltaVsGranular"], orr["ead"] - tx_a["projected"]["ead"])
      and close(orr["rwaDeltaVsGranular"], orr["rwa"] - tx_a["projected"]["rwa"]),
      f"{orr['eadDeltaVsGranular']} vs {orr['ead'] - tx_a['projected']['ead']}")
check("the dealQuoted granular deltas are the same reconciliation, from the granular side",
      close(q["granularEadDelta"], tx_a["projected"]["ead"] - pricing["ead"])
      and close(q["granularRwaDelta"], tx_a["projected"]["rwa"] - capital["rwa"]),
      f"{q['granularEadDelta']} vs {tx_a['projected']['ead'] - pricing['ead']}")

# The facility leaves must be risk-service's OWN published rows, not a portfolio re-derivation.
src_by_ref = {f["facilityReference"]: f for f in per_fac_a}
leaf_by_ref = {f["nodeRef"]: f for f in tx_a["children"]}
check("the facility leaves ARE risk-service's published perFacility references",
      set(leaf_by_ref) == set(src_by_ref), f"{sorted(leaf_by_ref)} vs {sorted(src_by_ref)}")
check("...and those references are the proposed facilities origination actually created",
      set(leaf_by_ref) == FAC_REFS_A
      and {f["nodeRef"] for f in tx_b["children"]} == FAC_REFS_B,
      f"{sorted(leaf_by_ref)} vs {sorted(FAC_REFS_A)}")
check("each leaf label names the facility TYPE it was booked as",
      FAC_TYPES_A == {"TERM_LOAN", "CASH_CREDIT"}
      and all(f["label"].startswith(f["nodeRef"]) for f in tx_a["children"]),
      str([f["label"] for f in tx_a["children"]]))
drift = []
for ref, leaf in leaf_by_ref.items():
    src = src_by_ref.get(ref, {})
    # BYTE-exact on every field, hurdleRaroc included: the roll-up emits a QUOTED ratio verbatim
    # (round6 is applied only to a computed weighted mean), so a leaf IS its source row.
    for f in ("ead", "rwa", "expectedLoss", "capitalCharge", "raroc", "recommendedRate",
              "hurdleRaroc", "nominalAmount"):
        if leaf["projected"][f] != src.get(f):
            drift.append(f"{ref}.{f}: rollup={leaf['projected'][f]} risk-service={src.get(f)}")
check("every facility leaf figure is byte-identical to risk-service's perFacility row",
      not drift, "; ".join(drift[:6]))
check("the group's sanctioned ledger total equals the facility nominal amounts",
      close(g["existing"]["sanctioned"], CLEAN_NOMINAL), str(g["existing"]["sanctioned"]))
check("provenance names the owning system + artifact for each quoted figure set",
      {(x["system"], x["artifact"]) for x in tx_a["sources"]} >= {
          ("risk-service", "Rating"), ("risk-service", "CapitalResult"),
          ("risk-service", "PricingResult"), ("portfolio-service", "ExposureRecord"),
          ("portfolio-service", "RarocTracking")},
      str([(x["system"], x["artifact"]) for x in tx_a["sources"]]))
check("the CapitalResult provenance records the rule-pack code AND version",
      any(x["artifact"] == "CapitalResult" and x["version"] and " v" in x["version"]
          for x in tx_a["sources"]),
      str([x["version"] for x in tx_a["sources"]]))
check("every quoted source names the row identity it came from",
      all(x["recordId"] for x in tx_a["sources"]),
      str([(x["artifact"], x["recordId"]) for x in tx_a["sources"]]))
check("the roll-up header lists limit-service as the utilisation source of record",
      any(x["system"] == "limit-service" for x in v["sources"]),
      str([x["system"] for x in v["sources"]]))
check("the facility leaf's provenance points at risk-service's perFacility detail AND its limit node",
      {x["artifact"] for x in tx_a["children"][0]["sources"]}
      >= {"PricingResult.detail.perFacility", "LimitNode"},
      str([x["artifact"] for x in tx_a["children"][0]["sources"]]))


# ============================== 9. of-record AND existing are both present, and differ

print("\n== 9. Of record and existing sit side by side — and are NOT the same number ==")
for name in LEVELS:
    l = lv[name]
    check(f"{name}: the granular side carries a figure", l["projected"]["ead"] > 0,
          str(l["projected"]["ead"]))
    check(f"{name}: the existing side carries a figure",
          l["existing"]["utilised"] > 0 or (l["existing"]["bookedEad"] or 0) > 0,
          str(l["existing"]))

ge = g["existing"]
check("group sanctioned and utilised are BOTH present and different (a real drawdown)",
      ge["sanctioned"] > 0 and ge["utilised"] > 0 and abs(ge["sanctioned"] - ge["utilised"]) > CENT,
      f"sanctioned={ge['sanctioned']} utilised={ge['utilised']}")
check("the drawn amount reconciles to the utilisation posted on the ledger",
      close(ge["utilised"], drawn), f"{ge['utilised']} vs {drawn}")
check("group utilisation coverage is reported explicitly (covered of total facilities)",
      ge["utilisationFacilities"] == 3 and ge["utilisationCoveredFacilities"] == 3,
      f"{ge['utilisationCoveredFacilities']}/{ge['utilisationFacilities']}")
check("group of-record RAROC and tracked actual RAROC are both present",
      g["ofRecord"]["raroc"] is not None and ge["actualRaroc"] is not None,
      f"ofRecord={g['ofRecord']['raroc']} actual={ge['actualRaroc']}")
check("the tracked actual names how many transactions are INSIDE the figure it reports",
      ge["actualRarocCoveredTransactions"] == 2 and ge["transactionCount"] == 2
      and ge["actualRarocBasis"] == "CAPITAL_WEIGHTED_MEAN",
      f"{ge['actualRarocCoveredTransactions']}/{ge['transactionCount']} {ge['actualRarocBasis']}")
check("a TRANSACTION node QUOTES its own tracked actual (only a parent is a weighted mean)",
      tx_a["existing"]["actualRarocBasis"] == "QUOTED"
      and tx_a["existing"]["actualRaroc"] is not None,
      str(tx_a["existing"]["actualRarocBasis"]))
check("of-record and existing RAROC are DIFFERENT numbers (the fixture makes them differ)",
      abs(ge["actualRaroc"] - g["ofRecord"]["raroc"]) > RATIO,
      f"ofRecord={g['ofRecord']['raroc']} actual={ge['actualRaroc']}")
check("the RAROC variance is taken against the AUTHORITATIVE of-record figure, exactly",
      close(g["variance"]["rarocDelta"], ge["actualRaroc"] - g["ofRecord"]["raroc"], RATIO),
      f"{g['variance']['rarocDelta']} vs {ge['actualRaroc'] - g['ofRecord']['raroc']}")
check("the EAD variance is booked minus OF-RECORD, exactly",
      close(g["variance"]["eadDelta"], ge["bookedEad"] - g["ofRecord"]["ead"], CENT2),
      f"{g['variance']['eadDelta']} vs {ge['bookedEad'] - g['ofRecord']['ead']}")
check("the capital variance compares like with like (booked vs of-record capitalRequired)",
      close(g["variance"]["capitalDelta"],
            ge["bookedCapitalRequired"] - g["ofRecord"]["capitalRequired"], CENT2),
      f"{g['variance']['capitalDelta']}")
check("utilisation rate is a guarded ratio of the two existing figures",
      close(g["variance"]["utilisationRate"], ge["utilised"] / ge["sanctioned"], RATIO),
      f"{g['variance']['utilisationRate']}")
check("drawdown rate is utilised over the granular EAD (the only EAD held per facility)",
      close(g["variance"]["drawdownRate"], ge["utilised"] / g["projected"]["ead"], RATIO),
      f"{g['variance']['drawdownRate']}")
check("a FACILITY node has no of-record side, so every delta there is null",
      all(f["variance"]["eadDelta"] is None and f["variance"]["rwaDelta"] is None
          and f["variance"]["capitalDelta"] is None and f["variance"]["rarocDelta"] is None
          for f in tx_a["children"]),
      str(tx_a["children"][0]["variance"]))

print("\n== 9b. Rating-band breakdown carries both sides, ladder-ordered ==")
bands = v["gradeBands"]
check("grade bands are ordered on the AAA..D master ladder, not alphabetically",
      [b["grade"] for b in bands] == [gr for gr in LADDER if gr in {b["grade"] for b in bands}],
      str([b["grade"] for b in bands]))
check("every band grade is on the master ladder", all(b["grade"] in LADDER for b in bands),
      str([b["grade"] for b in bands]))
check("the bands account for every rolled transaction",
      sum(b["transactionCount"] for b in bands) == v["rolledTransactions"],
      f"{sum(b['transactionCount'] for b in bands)} vs {v['rolledTransactions']}")
check("band granular EAD reconciles to the group granular total",
      close(sum(b["granularEad"] for b in bands), g["projected"]["ead"]),
      f"{sum(b['granularEad'] for b in bands)} vs {g['projected']['ead']}")
check("band of-record EAD reconciles to the group of-record total",
      close(sum(b["ofRecordEad"] for b in bands), g["ofRecord"]["ead"]),
      f"{sum(b['ofRecordEad'] for b in bands)} vs {g['ofRecord']['ead']}")
check("bands carry the existing side too (booked EAD + actual RAROC) and name the of-record basis",
      all("bookedEad" in b and "actualRaroc" in b and b["ofRecordRarocBasis"] for b in bands))


# ================================= 10. what could not be placed is LABELLED, never dropped

print("\n== 10. Unplaceable nodes land in labelled buckets, and the identity reconciles ==")
# LABELLING CHECK, NOT COVERAGE — and worth naming as such, because a bucket asserted at count 0
# is satisfied by the reason merely being REGISTERED in bucketDefs(); no node has to have landed in
# it. What this pins is the published VOCABULARY and its order (a caller can rely on every reason
# being present so the reconciliation identity is assertable without discovering reasons at
# runtime). Proof that a bucket actually FIRES lives in the sections that drive a node into one.
check("every promised bucket reason is published, in order (count 0 when unused)",
      [b["reason"] for b in v["excluded"]] == BUCKETS, str([b["reason"] for b in v["excluded"]]))
check("every bucket carries a human label, a scope and a level",
      all(b["label"] and b["scope"] and b["level"] for b in v["excluded"]))
check("clean group: nothing was excluded from the ladder at all",
      v["excludedCount"] == 0 and all(b["count"] == 0 for b in v["excluded"])
      and v["scannedTransactions"] == v["rolledTransactions"] == 2,
      f"excluded={v['excludedCount']} scanned={v['scannedTransactions']} rolled={v['rolledTransactions']}")
check("reconciliation identity holds: scanned == rolled + excluded (ROLLUP scope)",
      v["scannedTransactions"] == v["rolledTransactions"] + v["excludedCount"],
      f"{v['scannedTransactions']} != {v['rolledTransactions']} + {v['excludedCount']}")
check("scanned booked EAD accounts for the whole in-scope population",
      close(v["scannedBookedEad"], exp_a["ead"] + exp_b["ead"], CENT2),
      f"{v['scannedBookedEad']} vs {exp_a['ead'] + exp_b['ead']}")

print("\n== 10b. The MIXED group: one deal out of the ladder, one in it with a missing side ==")
vx = rollup(f"?groupRef={GROUP_X}&output=DETAILED")
b_price = bucket(vx, "NO_PRICING_RESULT")
check("a booked-but-unpriced deal is counted in NO_PRICING_RESULT, not dropped",
      b_price is not None and b_price["count"] == 1 and close(b_price["amount"], exp_c["ead"]),
      str(b_price))
check("...and its bucket is ROLLUP-scope at TRANSACTION level (out of the ladder entirely)",
      b_price["scope"] == "ROLLUP" and b_price["level"] == "TRANSACTION", str(b_price))
check("the mixed group rolled up only the priced deal",
      vx["scannedTransactions"] == 2 and vx["rolledTransactions"] == 1
      and vx["rolledFacilities"] == 1,
      f"{vx['scannedTransactions']} / {vx['rolledTransactions']} / {vx['rolledFacilities']}")
check("...and the identity still reconciles over a populated bucket",
      vx["scannedTransactions"] == vx["rolledTransactions"] + vx["excludedCount"]
      and vx["excludedCount"] == 1,
      f"{vx['scannedTransactions']} / {vx['rolledTransactions']} / {vx['excludedCount']}")
gx = vx["tree"][0]
tx_d = gx["children"][0]["children"][0]
check("the unpriced deal contributes NO figure to the ladder (no fabricated RAROC)",
      tx_d["nodeRef"] == deal_d and len(gx["children"]) == 1, str(tx_d.get("nodeRef")))
b_node = bucket(vx, "NO_LIMIT_NODE")
check("a facility with no limit node is counted in NO_LIMIT_NODE at UTILISATION scope",
      b_node is not None and b_node["count"] == 1
      and b_node["scope"] == "EXISTING_UTILISATION" and b_node["level"] == "FACILITY",
      str(b_node))
check("...and the deal is STILL on the ladder, with its ledger side reported as absent",
      tx_d["ofRecord"] is not None and tx_d["existing"]["utilisationFacilities"] == 1
      and tx_d["existing"]["utilisationCoveredFacilities"] == 0
      and tx_d["existing"]["sanctioned"] == 0.0 and tx_d["existing"]["utilised"] == 0.0,
      str(tx_d["existing"]))
b_actual = bucket(vx, "NO_TRACKED_ACTUAL")
check("a deal with no tracked actual is counted in NO_TRACKED_ACTUAL at ACTUAL scope",
      b_actual is not None and b_actual["count"] == 1
      and b_actual["scope"] == "EXISTING_ACTUAL_RAROC", str(b_actual))
check("...and its existing RAROC is null rather than a fabricated zero",
      tx_d["existing"]["actualRaroc"] is None and tx_d["variance"]["rarocDelta"] is None
      and tx_d["existing"]["actualRarocCoveredTransactions"] == 0,
      str(tx_d["existing"]["actualRaroc"]))
check("a narrower-scope bucket does NOT inflate the ladder's excluded count",
      vx["excludedCount"] == 1, str(vx["excludedCount"]))
check("the facility node of a ledger-less deal is not 'comparable'",
      tx_d["children"][0]["variance"]["comparable"] is False,
      str(tx_d["children"][0]["variance"]["comparable"]))
check("...and both ledger ratios are a guarded zero, not a division by an uncovered EAD",
      tx_d["variance"]["utilisationRate"] == 0.0 and tx_d["variance"]["drawdownRate"] == 0.0,
      str(tx_d["variance"]))

print("\n== 10c. An empty and a not-booked scope are still well-formed answers, not errors ==")
vc = rollup(f"?reference={deal_c}")
check("scoping to the unpriced deal alone yields an empty ladder",
      vc["rolledTransactions"] == 0 and vc["tree"] == []
      and level(vc, "GROUP")["projected"]["ead"] == 0.0,
      f"rolled={vc['rolledTransactions']} ead={level(vc, 'GROUP')['projected']['ead']}")
check("an empty roll-up is still a well-formed four-level answer (not an error)",
      [l["level"] for l in vc["levels"]] == LEVELS
      and all(l["projected"]["rarocBasis"] == "NO_WEIGHT" for l in vc["levels"]),
      str([l["projected"]["rarocBasis"] for l in vc["levels"]]))
check("an empty roll-up still declares the of-record family at the levels that hold it",
      level(vc, "FACILITY")["ofRecord"] is None
      and level(vc, "GROUP")["ofRecord"] is not None
      and level(vc, "GROUP")["ofRecord"]["ead"] == 0.0
      and level(vc, "GROUP")["ofRecord"]["rarocBasis"] == "NO_WEIGHT",
      str(level(vc, "GROUP")["ofRecord"]))
check("an empty roll-up divides by nothing (every ratio is a guarded zero)",
      all(l["projected"]["raroc"] == 0.0 and l["variance"]["utilisationRate"] == 0.0
          and l["variance"]["drawdownRate"] == 0.0 for l in vc["levels"]))

vn = rollup("?reference=APP-NO-SUCH-DEAL")
b_book = bucket(vn, "NO_BOOKED_EXPOSURE")
check("a named deal the book has not booked is a labelled bucket, not a 404",
      b_book is not None and b_book["count"] == 1, str(b_book))
check("...and it is COUNTED as scanned, so the identity the response promises still holds",
      vn["scannedTransactions"] == 1 and vn["rolledTransactions"] == 0
      and vn["excludedCount"] == 1
      and vn["scannedTransactions"] == vn["rolledTransactions"] + vn["excludedCount"],
      f"scanned={vn['scannedTransactions']} rolled={vn['rolledTransactions']} "
      f"excluded={vn['excludedCount']}")
check("...and the response is still a well-formed four-level roll-up",
      [l["level"] for l in vn["levels"]] == LEVELS and vn["tree"] == [],
      str([l["level"] for l in vn["levels"]]))

print("\n== 10d. Scope filters narrow CUMULATIVELY, never widen ==")
vcif = rollup(f"?groupRef={GROUP_REF}&counterpartyRef={cp_b['reference']}")
check("group + CIF together select only that obligor's deal",
      vcif["rolledTransactions"] == 1 and vcif["rolledFacilities"] == 1
      and vcif["tree"][0]["children"][0]["nodeRef"] == cp_b["reference"],
      f"{vcif['rolledTransactions']} / {vcif['rolledFacilities']}")
check("...and its figures are exactly CIF B's figures from the group roll-up",
      all(close(level(vcif, "GROUP")["projected"][f], cif_b["projected"][f]) for f in ADDITIVE)
      and all(close(level(vcif, "GROUP")["ofRecord"][f], cif_b["ofRecord"][f])
              for f in OF_RECORD_ADDITIVE),
      str(level(vcif, "GROUP")["projected"]))
vmis = rollup(f"?groupRef={GROUP_REF}&counterpartyRef={cp_c['reference']}")
check("a group + CIF pair that does not intersect yields an empty, well-formed answer",
      vmis["scannedTransactions"] == 0 and vmis["rolledTransactions"] == 0
      and vmis["excludedCount"] == 0 and vmis["tree"] == [],
      f"{vmis['scannedTransactions']} / {vmis['rolledTransactions']}")
# A BOOKED deal named alongside a filter it does not satisfy must NOT be reported as unbooked: the
# scope is the intersection of the filters, and "no rows match" is not "this deal is not in the
# book". Reporting NO_BOOKED_EXPOSURE here would be a false statement about the exposure book.
vboth = rollup(f"?reference={deal_a}&counterpartyRef={cp_c['reference']}")
check("a BOOKED deal excluded by another filter is not slandered as NO_BOOKED_EXPOSURE",
      (bucket(vboth, "NO_BOOKED_EXPOSURE") or {}).get("count") == 0
      and vboth["scannedTransactions"] == 0 and vboth["excludedCount"] == 0,
      f"{bucket(vboth, 'NO_BOOKED_EXPOSURE')} scanned={vboth['scannedTransactions']}")


print("\n== 10e. A FROZEN limit node keeps its quoted position but advertises no headroom ==")
st, nodes_b = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_b}")
nodes_b = must(st, nodes_b, "limit nodes B")
fac_b = next((n for n in nodes_b if n.get("facilityRef")), None)
check("deal B's facility has a limit node to freeze", fac_b is not None, str(len(nodes_b)))
if fac_b:
    before_b = level(rollup(f"?reference={deal_b}"), "GROUP")["existing"]
    check("...and it advertises drawable headroom while ACTIVE", before_b["available"] > 0,
          str(before_b["available"]))
    must(*call("POST", f"/limits/api/limits/{fac_b['id']}/freeze", {"reason": "roll-up probe"},
               actor="credit.ops"), "freeze B facility")
    vfz = rollup(f"?reference={deal_b}")
    fz = level(vfz, "GROUP")["existing"]
    b_frozen = bucket(vfz, "LEDGER_NODE_NOT_ACTIVE")
    check("a frozen line reports ZERO available (limit-service would refuse to lend against it)",
          fz["available"] == 0.0, str(fz["available"]))
    check("...while its sanctioned limit and drawn balance are STILL quoted, not dropped",
          close(fz["sanctioned"], before_b["sanctioned"])
          and close(fz["utilised"], before_b["utilised"])
          and fz["utilisationCoveredFacilities"] == before_b["utilisationCoveredFacilities"],
          f"{fz['sanctioned']}/{fz['utilised']} vs "
          f"{before_b['sanctioned']}/{before_b['utilised']}")
    check("...and the node is COUNTED, so the zero reads as a status and not as an absence",
          b_frozen is not None and b_frozen["count"] == 1
          and b_frozen["scope"] == "EXISTING_UTILISATION", str(b_frozen))
    check("...and freezing a limit line moved no figure on the ladder itself",
          close(level(vfz, "GROUP")["ofRecord"]["ead"], tx_b["ofRecord"]["ead"])
          and close(level(vfz, "GROUP")["projected"]["ead"], tx_b["projected"]["ead"])
          and vfz["rolledTransactions"] == 1,
          f"{level(vfz, 'GROUP')['ofRecord']['ead']} vs {tx_b['ofRecord']['ead']}")
    must(*call("POST", f"/limits/api/limits/{fac_b['id']}/unfreeze", actor="credit.ops"),
         "unfreeze B facility")
    after_b = level(rollup(f"?reference={deal_b}"), "GROUP")["existing"]
    check("unfreezing restores the headroom exactly (the roll-up never held state of its own)",
          after_b["available"] == before_b["available"]
          and (bucket(rollup(f"?reference={deal_b}"), "LEDGER_NODE_NOT_ACTIVE") or {}).get("count") == 0,
          f"{after_b['available']} vs {before_b['available']}")


print("\n== 10f. A NON-BASE-CURRENCY deal: the drawdown rate is REFUSED, not misstated ==")
# The defect this section exists for: `existing.utilised` is the limit ledger's balance, which
# limit-service holds in the platform BASE currency, while `projected.ead` is risk-service's
# per-facility EAD in the FACILITY's own currency. On an INR deal those are the same number and the
# quotient is a drawdown rate. On this USD deal the quotient is the drawdown rate multiplied by the
# FX rate — a 30% drawdown published as ~2,490%. The roll-up now withholds it.
vu = rollup(f"?reference={deal_u}&output=DETAILED")
tx_u = vu["tree"][0]["children"][0]["children"][0] if vu["tree"] else None
check("the FX deal rolled up normally — the ladder itself is unaffected by the currency",
      tx_u is not None and vu["rolledTransactions"] == 1 and vu["rolledFacilities"] == 1
      and tx_u["nodeRef"] == deal_u,
      f"rolled={vu['rolledTransactions']}/{vu['rolledFacilities']}")
if tx_u and node_u:
    eu = tx_u["existing"]
    fu = tx_u["children"][0]
    check("the node declares the DEAL currency, so a reader can see it is not the base currency",
          tx_u["currency"] == FX_CCY and tx_u["currency"] != BASE_CCY, str(tx_u["currency"]))

    # --- the two sides, and the proof that they are in different units ---
    check("the ledger side is quoted in BASE currency (it IS the node's converted baseAmount)",
          close(eu["sanctioned"], float(node_u["baseAmount"]), CENT2)
          and not close(eu["sanctioned"], float(node_u["sanctionedAmount"]), CENT2),
          f"sanctioned={eu['sanctioned']} base={node_u['baseAmount']} "
          f"native={node_u['sanctionedAmount']}")
    check("...and so is the drawn balance: it is the native drawdown converted at the FX rate",
          close(eu["utilised"], FX_DRAWN_NATIVE * FX_RATE, CENT2),
          f"utilised={eu['utilised']} vs {FX_DRAWN_NATIVE} x {FX_RATE}")
    check("the granular EAD side is quoted in the FACILITY's own currency, unconverted",
          close(fu["projected"]["ead"], tx_u["projected"]["ead"])
          and fu["projected"]["ead"] < float(node_u["baseAmount"]) / 2.0,
          f"ead={fu['projected']['ead']} vs base sanctioned {node_u['baseAmount']}")

    # --- the error the old code published, made explicit ---
    naive = eu["utilised"] / tx_u["projected"]["ead"] if tx_u["projected"]["ead"] else 0.0
    check("the naive base-over-native ratio really is absurd (a 30% drawdown as >1000%)",
          naive > 10.0, f"naive drawdownRate would be {naive:.2f} ({naive * 100:.0f}%)")
    check("...and the absurdity is EXACTLY the FX rate — dividing it out lands back in a real band",
          0.0 < naive / FX_RATE <= 3.0, f"{naive:.4f} / {FX_RATE} = {naive / FX_RATE:.4f}")

    # --- the fix: refuse the one ratio that cannot be stated, keep everything else ---
    check("drawdownRate is NULL on the FX transaction node — refused, not misstated",
          tx_u["variance"]["drawdownRate"] is None, str(tx_u["variance"]["drawdownRate"]))
    check("...and on its facility leaf, and on every level total above it",
          fu["variance"]["drawdownRate"] is None
          and all(l["variance"]["drawdownRate"] is None for l in vu["levels"]),
          str([l["variance"]["drawdownRate"] for l in vu["levels"]]))
    check("utilisationRate is STILL published — base over base is currency-free and computable",
          tx_u["variance"]["utilisationRate"] is not None
          and close(tx_u["variance"]["utilisationRate"], eu["utilised"] / eu["sanctioned"], RATIO),
          f"{tx_u['variance']['utilisationRate']} vs {eu['utilised'] / eu['sanctioned']}")

    # --- the null is LABELLED, and the position is still covered ---
    b_ccy = bucket(vu, "MIXED_CURRENCY_LEDGER")
    check("the withheld ratio is named in MIXED_CURRENCY_LEDGER at UTILISATION scope",
          b_ccy is not None and b_ccy["count"] == 1
          and b_ccy["scope"] == "EXISTING_UTILISATION" and b_ccy["level"] == "FACILITY"
          and close(b_ccy["amount"], fu["projected"]["ead"]),
          str(b_ccy))
    check("...and it is NOT the no-base-amount bucket: this node HAS a base figure, in base currency",
          (bucket(vu, "LEDGER_NOT_IN_BASE_CURRENCY") or {}).get("count") == 0,
          str(bucket(vu, "LEDGER_NOT_IN_BASE_CURRENCY")))
    check("the ledger position is still COVERED — only a derived ratio was withheld, not the money",
          eu["utilisationCoveredFacilities"] == 1 and eu["utilisationFacilities"] == 1
          and eu["sanctioned"] > 0 and eu["utilised"] > 0 and eu["available"] > 0,
          str(eu))
    check("...and a UTILISATION-scope bucket leaves the ladder's own identity untouched",
          vu["excludedCount"] == 0
          and vu["scannedTransactions"] == vu["rolledTransactions"] + vu["excludedCount"],
          f"excluded={vu['excludedCount']} scanned={vu['scannedTransactions']}")

    # --- the basis of the mixed block is now STATED rather than inferred ---
    # LABELLING CHECK, NOT COVERAGE. An adversarial reviewer flagged this one honestly: the service
    # passes LEDGER_BASE_CURRENCY_BOOKED_NODE_CURRENCY as an unconditional constant at every
    # construction site, so this compares a field to the only value it can ever hold — the "literal
    # true at every construction site" pattern. It is worth keeping (it pins the WIRE CONTRACT: the
    # field exists, is spelled this way, and is identical at facility, level and rollup) but it is
    # NOT evidence that the currency fix works. The assertions that prove that are the non-INR
    # drawdownRate ones, which a reviewer confirmed fail against the pre-fix service (24.9 vs null).
    check("existing NAMES its mixed currency basis instead of letting a reader assume one",
          eu["currencyBasis"] == "LEDGER_BASE_CURRENCY_BOOKED_NODE_CURRENCY"
          and fu["existing"]["currencyBasis"] == eu["currencyBasis"]
          and all(l["existing"]["currencyBasis"] == eu["currencyBasis"] for l in vu["levels"]),
          str(eu.get("currencyBasis")))
    check("...and the booked figures really are the node-currency side of that basis",
          close(eu["bookedEad"], exp_u["ead"]) and eu["bookedEad"] < float(node_u["baseAmount"]),
          f"bookedEad={eu['bookedEad']} exposure={exp_u['ead']}")

    # --- and the authoritative figures are still quoted byte-for-byte ---
    st, risk_u = call("GET", f"/risk/api/risk/{deal_u}")
    risk_u = must(st, risk_u, "risk summary U")
    check("a non-base-currency deal's of-record aggregate is STILL quoted verbatim",
          tx_u["ofRecord"]["ead"] == risk_u["pricing"]["ead"]
          and tx_u["ofRecord"]["raroc"] == risk_u["pricing"]["raroc"]
          and tx_u["ofRecord"]["rwa"] == risk_u["capital"]["rwa"],
          f"{tx_u['ofRecord']['ead']}/{tx_u['ofRecord']['raroc']} vs "
          f"{risk_u['pricing']['ead']}/{risk_u['pricing']['raroc']}")

# The INR side keeps its ratio: the fix withholds the number ONLY where the two sides disagree on
# currency, and blanket-nulling would have been a regression of its own.
vinr = rollup(f"?groupRef={GROUP_REF}")
check("an INR (base-currency) group still publishes drawdownRate, and no currency bucket",
      level(vinr, "GROUP")["variance"]["drawdownRate"] is not None
      and (bucket(vinr, "MIXED_CURRENCY_LEDGER") or {}).get("count") == 0,
      f"{level(vinr, 'GROUP')['variance']['drawdownRate']} / "
      f"{(bucket(vinr, 'MIXED_CURRENCY_LEDGER') or {}).get('count')}")


print("\n== 10g. WHICH drawn balance is the utilisation is STATED, never defaulted ==")
# The hazard: the limit ledger keeps the CURRENT `outstanding` and the GROSS LIFETIME
# `cumulativeDrawn`, and the node's revolving flag chooses between them. Upstream that flag is
# resolved ONCE, at tree-build time, through a fail-soft master read with a hardcoded fallback set —
# so a flag can be persisted `false` without ever having been resolved. A consumer that reads it with
# a VALUE test cannot tell that from a real `false`, and the default it lands on
# (`cumulativeDrawn`) is the LARGER balance: a working-capital line drawn and repaid ten times would
# report gross lifetime draws as utilised, inflating utilisation all the way to GROUP.
vr = rollup(f"?reference={deal_r}&output=DETAILED")
tx_r = vr["tree"][0]["children"][0]["children"][0] if vr["tree"] else None
check("the revolving-probe deal rolled up with both of its facility leaves",
      tx_r is not None and vr["rolledTransactions"] == 1 and vr["rolledFacilities"] == 2,
      f"rolled={vr['rolledTransactions']}/{vr['rolledFacilities']}")
leaf_r = {f["nodeRef"]: f for f in tx_r["children"]} if tx_r else {}
if tx_r and FAC_CC_R in NODE_R and FAC_TERM_R in NODE_R:
    n_cc, n_term = NODE_R[FAC_CC_R], NODE_R[FAC_TERM_R]
    check("both facility leaves are present under the transaction node",
          FAC_CC_R in leaf_r and FAC_TERM_R in leaf_r, str(list(leaf_r)))

if tx_r and FAC_CC_R in leaf_r and FAC_TERM_R in leaf_r:
    e_cc = leaf_r[FAC_CC_R]["existing"]
    e_term = leaf_r[FAC_TERM_R]["existing"]
    e_tx = tx_r["existing"]

    check("the REVOLVING leaf quotes the CURRENT outstanding and NAMES that basis",
          e_cc["utilisationBasis"] == "OUTSTANDING"
          and close(e_cc["utilised"], float(n_cc["outstanding"]), CENT2),
          f"basis={e_cc['utilisationBasis']} utilised={e_cc['utilised']} "
          f"outstanding={n_cc['outstanding']}")
    check("...and NOT its gross lifetime draws — the two are different numbers here",
          not close(e_cc["utilised"], float(n_cc["cumulativeDrawn"]), CENT2),
          f"utilised={e_cc['utilised']} cumulativeDrawn={n_cc['cumulativeDrawn']}")
    check("the NON-REVOLVING leaf quotes gross lifetime draws and NAMES that basis",
          e_term["utilisationBasis"] == "CUMULATIVE_DRAWN"
          and close(e_term["utilised"], float(n_term["cumulativeDrawn"]), CENT2),
          f"basis={e_term['utilisationBasis']} utilised={e_term['utilised']} "
          f"cumulativeDrawn={n_term['cumulativeDrawn']}")
    check("a parent over BOTH kinds says MIXED — one label is not stretched over two measures",
          e_tx["utilisationBasis"] == "MIXED"
          and all(l["existing"]["utilisationBasis"] == "MIXED" for l in vr["levels"]),
          f"{e_tx['utilisationBasis']} / "
          f"{[l['existing']['utilisationBasis'] for l in vr['levels']]}")
    check("...and the parent total is the EXACT sum of the two leaves it names",
          close(e_tx["utilised"], e_cc["utilised"] + e_term["utilised"], CENT2)
          and e_tx["utilisationCoveredFacilities"] == 2,
          f"{e_tx['utilised']} vs {e_cc['utilised']} + {e_term['utilised']}")
    # The number the "absent means non-revolving" default would have produced, side by side with the
    # number the roll-up publishes. They differ by the released amount — which is exactly the error
    # a silently-defaulted flag introduces, at every level of the ladder.
    lifetime_total = float(n_cc["cumulativeDrawn"]) + float(n_term["cumulativeDrawn"])
    check("reading both legs as non-revolving would OVERSTATE the deal's utilisation",
          lifetime_total > e_tx["utilised"] + CENT
          and close(lifetime_total - e_tx["utilised"], R_CC_RELEASE, CENT2),
          f"gross-lifetime reading {lifetime_total} vs published {e_tx['utilised']}")
    check("...and the utilisation RATE moves with it, so the overstatement is not cosmetic",
          e_tx["sanctioned"] > 0
          and lifetime_total / e_tx["sanctioned"]
          > tx_r["variance"]["utilisationRate"] + RATIO,
          f"{lifetime_total / e_tx['sanctioned']} vs {tx_r['variance']['utilisationRate']}")

    # An ABSENT flag has a LABELLED home rather than being folded into "non-revolving". It cannot be
    # provoked through the API (limit-service serialises `revolving` from a primitive boolean, so the
    # field is always present) and this driver cannot host a stub upstream — so what is asserted is
    # the published contract: the reason code exists, at utilisation scope, and is genuinely EMPTY on
    # a healthy ledger, which is what makes a non-zero count meaningful when it happens.
    b_basis = bucket(vr, "LEDGER_UTILISATION_BASIS_UNKNOWN")
    check("an unknown utilisation basis has its OWN published reason code, at UTILISATION scope",
          b_basis is not None and b_basis["scope"] == "EXISTING_UTILISATION"
          and b_basis["level"] == "FACILITY" and b_basis["count"] == 0
          and b_basis["amount"] == 0.0,
          str(b_basis))
    check("...and it is a UTILISATION-scope bucket, so it never disturbs the ladder identity",
          vr["excludedCount"] == 0
          and vr["scannedTransactions"] == vr["rolledTransactions"] + vr["excludedCount"],
          f"excluded={vr['excludedCount']} scanned={vr['scannedTransactions']}")
    check("both leaves are COVERED, so neither basis was resolved by exclusion",
          e_cc["utilisationCoveredFacilities"] == 1 and e_term["utilisationCoveredFacilities"] == 1,
          f"{e_cc['utilisationCoveredFacilities']} / {e_term['utilisationCoveredFacilities']}")

# A deal with NO limit ledger at all reports NONE — distinguishable from a known basis that happens
# to carry nothing drawn, which is the same "absent is not zero" rule one level down.
vd = rollup(f"?reference={deal_d}")
check("a deal with no limit ledger reports utilisationBasis NONE, not a fabricated basis",
      level(vd, "GROUP")["existing"]["utilisationBasis"] == "NONE"
      and level(vd, "GROUP")["existing"]["utilisationCoveredFacilities"] == 0
      and (bucket(vd, "NO_LIMIT_NODE") or {}).get("count") == 1,
      str(level(vd, "GROUP")["existing"]["utilisationBasis"]))


# ================================================== 11. governance: actor gate + audit stamp

print("\n== 11. Actor-gated and stamped as a deterministic SYSTEM engine event ==")
st, _ = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor=None)
check("blank X-Actor -> 403 (a named actor is required; no default principal)", st == 403, f"{st}")
st, _ = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor="treasury.user")
check("actor without a report-run role -> 403", st == 403, f"{st}")

st, recent = call("GET", "/portfolio/api/audit?eventType=RAROC_ROLLUP_COMPUTED&limit=25")
recent = must(st, recent, "audit list")
events = [e for e in recent if e.get("eventType") == "RAROC_ROLLUP_COMPUTED"]
check("RAROC_ROLLUP_COMPUTED audit stamped", len(events) >= 1, f"count={len(events)}")
check("the roll-up audit actorType is SYSTEM (engine — a deterministic report, never AI)",
      events and all(e["actorType"] == "SYSTEM" for e in events[:5]),
      str({e["actorType"] for e in events[:5]}))
check("no roll-up event is ever stamped as an AI capability",
      all(e.get("capability") != "ai" and e["actorType"] != "AI" for e in events[:5]),
      str([(e.get("capability"), e["actorType"]) for e in events[:5]]))
check("the audit detail records the REAL requesting actor (never a fabricated principal)",
      any((e.get("detail") or {}).get("actor") == REPORT_ACTOR for e in events),
      str([(e.get("detail") or {}).get("actor") for e in events[:5]]))
check("the audit detail records the reconciliation counts and the of-record headline",
      any("rolledTransactions" in (e.get("detail") or {})
          and "ofRecordRaroc" in (e.get("detail") or {}) for e in events),
      str(list((events[0].get("detail") or {}).keys()) if events else []))


# ============================ 12. an unreadable risk-service is a 502, NEVER an empty roll-up

print("\n== 12. risk-service unreadable -> 502, never a zero roll-up ==")
# ALWAYS-ON half: a scope that needs no upstream read at all still answers 200. This is what
# separates "empty answer" (legitimate) from "outage" (a 502) and needs no service to be stopped.
st, empty_ok = call("GET", "/portfolio/api/raroc-rollup?reference=APP-NO-SUCH-DEAL",
                    actor=REPORT_ACTOR)
check("a scope needing no upstream read answers 200 (an empty ANSWER is not an outage)",
      st == 200 and empty_ok["scannedTransactions"] == 1
      and empty_ok["rolledTransactions"] == 0, f"{st}")

PID_FILE = "/tmp/helix-risk-service.pid"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR = os.path.join(ROOT, "risk-service", "target", "risk-service.jar")


def risk_health():
    try:
        with urllib.request.urlopen("http://localhost:8084/actuator/health", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def restart_risk():
    """Relaunch risk-service exactly as scripts/run-all.sh does, and rewrite its pid file."""
    env = dict(os.environ)
    env.setdefault("HELIX_DATA_DIR", os.path.join(ROOT, "data"))
    env.setdefault("HELIX_LLM_CONFIG", os.path.join(ROOT, "config", "llm.yml"))
    env["SERVER_PORT"] = "8084"
    with open("/tmp/helix-risk-service.log", "ab") as log:
        p = subprocess.Popen(["java", "-jar", JAR], stdout=log, stderr=log, env=env)
    with open(PID_FILE, "w") as f:
        f.write(str(p.pid))
    for _ in range(120):
        if risk_health():
            return True
        time.sleep(1)
    return False


# OPT-IN. Stopping a service mid-run would break every suite that follows this one in a shared
# regression, so the destructive half only runs when explicitly asked for.
if os.environ.get("HELIX_E2E_RAROC_OUTAGE") != "1":
    print("  SKIP  destructive risk-service outage probe "
          "(set HELIX_E2E_RAROC_OUTAGE=1 to run it; it stops and restarts risk-service)")
elif not (os.path.exists(PID_FILE) and os.path.exists(JAR)):
    print(f"  SKIP  risk-service outage probe (no {PID_FILE} / {JAR} — not a run-all.sh stack)")
else:
    with open(PID_FILE) as f:
        pid = int(f.read().strip())
    subprocess.run(["kill", str(pid)], check=False)
    for _ in range(30):
        if not risk_health():
            break
        time.sleep(1)
    check("risk-service is down for the outage probe", not risk_health(), "still healthy")
    st, body = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor=REPORT_ACTOR)
    check("an unreadable risk-service yields 502 BAD_GATEWAY, not 200-with-zeros", st == 502,
          f"{st} {body}")
    check("...and the 502 body names risk-service so the outage is diagnosable",
          isinstance(body, dict) and "risk-service" in str(body.get("message", "")).lower(),
          str(body)[:200])
    st2, _ = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}&output=SUMMARY",
                  actor=REPORT_ACTOR)
    check("the SUMMARY shape fails loud too (an empty summary would be the worst lie)",
          st2 == 502, f"{st2}")
    st3, body3 = call("GET", "/portfolio/api/raroc-rollup?reference=APP-NO-SUCH-DEAL",
                      actor=REPORT_ACTOR)
    check("a scope that needs no upstream read still answers 200 during the outage",
          st3 == 200 and body3["scannedTransactions"] == 1, f"{st3}")
    if not restart_risk():
        print("  ERROR risk-service did not come back up after the outage probe — see "
              "/tmp/helix-risk-service.log. Aborting rather than reporting false results.")
        sys.exit(1)
    check("risk-service restored after the outage probe", risk_health())
    st, v_after = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor=REPORT_ACTOR)
    v_after = must(st, v_after, "roll-up after restore")
    check("the roll-up reproduces the SAME figures once the source is readable again",
          all(close(level(v_after, n)["projected"][f], lv[n]["projected"][f])
              for n in LEVELS for f in ADDITIVE),
          "figures moved across an outage")


# ========= 12b. the withholding PROPAGATES, and every level says why it went quiet
#
# An adversarial reviewer found this behaviour real but UNPINNED: `drawdownCurrencyUnproven` is
# summed up the ladder by Acc.absorb and variance() nulls the ratio wherever the count is > 0 at ANY
# level, so ONE unprovable facility withholds drawdownRate for a whole mixed group — including its
# wholly-INR members. Nothing asserted it, because every other fixture in this suite puts the USD
# deal in a group of its own. This section builds the shape the suite was missing: a group holding
# one USD deal and one INR deal.
#
# THE PROPAGATION IS DELIBERATE and the reason is worth stating, because the obvious alternative is
# wrong. Dropping the unprovable facility and computing the group ratio over the rest means removing
# its EAD from the denominator as well as its balance from the numerator — which silently changes
# the POPULATION the published ratio describes. That is the same defect class as comparing a
# full-population of-record mean against a covered-only actual mean, which this very service was
# found guilty of elsewhere. A ratio over a quietly narrowed population is a plausible wrong number.
#
# What WAS wrong is the reporting: the MIXED_CURRENCY_LEDGER bucket counts FACILITIES, so it says
# "1" while four levels went quiet. `drawdownUnprovableFacilities` is now published at every level,
# and the last two assertions here are what make that distinction falsifiable.
print("\n== 12b. one unprovable facility withholds the ratio up the whole mixed group ==")

# The INR member ON ITS OWN is fully provable — establishes that the null below is the MIXING, not
# a property of this fixture's INR deal.
v_i_alone = rollup(f"?reference={deal_mx_i}&output=DETAILED")
check("the INR member ALONE publishes a drawdown rate (so the null below is the mixing, not this "
      "deal)",
      level(v_i_alone, "GROUP")["variance"]["drawdownRate"] is not None
      and level(v_i_alone, "GROUP")["variance"]["drawdownUnprovableFacilities"] == 0,
      str(level(v_i_alone, "GROUP")["variance"]))

vmx = rollup(f"?groupRef={GROUP_MX}&output=DETAILED")
withheld = [n for n in LEVELS if level(vmx, n)["variance"]["drawdownRate"] is None]
check("the mixed group withholds drawdownRate at EVERY level, not only the offending facility's — "
      "one unprovable basis is not divisible by level",
      withheld == LEVELS, f"withheld at {withheld}")
check("...and the INR member's own utilised figure is still PUBLISHED at group level (the position "
      "is excluded from the RATIO, never dropped from the totals)",
      level(vmx, "GROUP")["existing"]["utilised"] > 0,
      str(level(vmx, "GROUP")["existing"].get("utilised")))
check("utilisationRate (base over base) is UNAFFECTED — only the quotient that crosses currencies "
      "is withheld",
      level(vmx, "GROUP")["variance"]["utilisationRate"] > 0,
      str(level(vmx, "GROUP")["variance"]["utilisationRate"]))

# The distinction the reviewer named, now asserted from both sides.
b_mx = bucket(vmx, "MIXED_CURRENCY_LEDGER")
check("the MIXED_CURRENCY_LEDGER bucket counts ONE FACILITY — it is a facility census, and on its "
      "own it understates how far the withholding reached",
      b_mx is not None and b_mx["count"] == 1, str(b_mx))
check("...while EVERY withheld level publishes its own drawdownUnprovableFacilities, so a reader at "
      "GROUP can tell that one facility is why four levels went quiet",
      all(level(vmx, n)["variance"]["drawdownUnprovableFacilities"] == 1 for n in LEVELS),
      str({n: level(vmx, n)["variance"]["drawdownUnprovableFacilities"] for n in LEVELS}))


# ==================== 13. CLOSING INVARIANTS: a report must not move a figure

print("\n== 13. CLOSING INVARIANTS: the authoritative figures are byte-identical after the roll-up ==")
for _ in range(3):
    rollup(f"?groupRef={GROUP_REF}")
    rollup(f"?counterpartyRef={cp_a['reference']}&output=SUMMARY")
    rollup(f"?reference={deal_b}")
    rollup(f"?groupRef={GROUP_X}")

for label, ref, before in (("deal A", deal_a, risk_a_before), ("deal B", deal_b, risk_b_before)):
    st, after = call("GET", f"/risk/api/risk/{ref}")
    after = must(st, after, f"risk summary {label} (after)")
    check(f"{label}: rating grade / PD / LGD / EAD byte-identical after the roll-up ran",
          after["rating"]["finalGrade"] == before["rating"]["finalGrade"]
          and after["rating"]["modelGrade"] == before["rating"]["modelGrade"]
          and after["rating"]["pd"] == before["rating"]["pd"]
          and after["rating"]["lgd"] == before["rating"]["lgd"]
          and after["rating"]["ead"] == before["rating"]["ead"],
          f"{before['rating']['finalGrade']}/{before['rating']['pd']} -> "
          f"{after['rating']['finalGrade']}/{after['rating']['pd']}")
    check(f"{label}: capital RWA / capitalRequired byte-identical after the roll-up ran",
          after["capital"]["rwa"] == before["capital"]["rwa"]
          and after["capital"]["capitalRequired"] == before["capital"]["capitalRequired"],
          f"{before['capital']['rwa']}/{before['capital']['capitalRequired']} -> "
          f"{after['capital']['rwa']}/{after['capital']['capitalRequired']}")
    check(f"{label}: the PricingResult of record is byte-identical after the roll-up ran",
          after["pricing"]["recommendedRate"] == before["pricing"]["recommendedRate"]
          and after["pricing"]["raroc"] == before["pricing"]["raroc"]
          and after["pricing"]["hurdleRaroc"] == before["pricing"]["hurdleRaroc"]
          and after["pricing"]["expectedLoss"] == before["pricing"]["expectedLoss"]
          and after["pricing"]["capitalCharge"] == before["pricing"]["capitalCharge"]
          and after["pricing"]["ead"] == before["pricing"]["ead"]
          and after["pricing"]["belowHurdle"] == before["pricing"]["belowHurdle"],
          f"{before['pricing']['raroc']} -> {after['pricing']['raroc']}")
    check(f"{label}: risk-service's per-facility breakdown is byte-identical too",
          ((after["pricing"].get("detail") or {}).get("perFacility")
           == (before["pricing"].get("detail") or {}).get("perFacility")),
          "perFacility detail moved")

st, exp_a_after = call("GET", f"/portfolio/api/portfolio/exposures/{deal_a}")
exp_a_after = must(st, exp_a_after, "exposure A (after)")
check("the booked exposure row is byte-identical after the roll-up ran",
      exp_a_after["ead"] == exp_a["ead"] and exp_a_after["rwa"] == exp_a["rwa"]
      and exp_a_after["pd"] == exp_a["pd"] and exp_a_after["lgd"] == exp_a["lgd"]
      and exp_a_after["capitalRequired"] == exp_a["capitalRequired"]
      and exp_a_after["finalGrade"] == exp_a["finalGrade"]
      and exp_a_after["groupRef"] == exp_a["groupRef"],
      f"{exp_a['ead']}/{exp_a['rwa']} -> {exp_a_after['ead']}/{exp_a_after['rwa']}")

st, comp_after = call("GET", "/portfolio/api/mis/composition")
comp_after = must(st, comp_after, "composition (after)")
check("the certified MIS composition is byte-identical after the roll-up ran",
      comp_after["totalEad"] == comp_before["totalEad"]
      and comp_after["exposureCount"] == comp_before["exposureCount"]
      and comp_after.get("byGrade") == comp_before.get("byGrade"),
      f"{comp_before['totalEad']} -> {comp_after['totalEad']}")

st, tracking_after = call("GET", f"/portfolio/api/portfolio/exposures/{deal_a}/raroc")
tracking_after = must(st, tracking_after, "raroc tracking (after)")
check("the RAROC tracking register gained no rows from the read-only roll-up",
      len([t for t in tracking_after if t["periodLabel"] == "Q1"]) == 1,
      str([t["periodLabel"] for t in tracking_after]))

st, tracking_d = call("GET", f"/portfolio/api/portfolio/exposures/{deal_d}/raroc")
tracking_d = must(st, tracking_d, "raroc tracking D (after)")
check("the roll-up did NOT compute a tracked actual for the deal that had none",
      all(t["periodLabel"] == "ORIGINATION" for t in tracking_d),
      str([t["periodLabel"] for t in tracking_d]))

v2 = rollup(f"?groupRef={GROUP_REF}")
check("the roll-up itself is deterministic — a re-run reproduces every level total",
      [(level(v2, n)["projected"], level(v2, n)["ofRecord"], level(v2, n)["existing"])
       for n in LEVELS]
      == [(lv[n]["projected"], lv[n]["ofRecord"], lv[n]["existing"]) for n in LEVELS],
      "a read-only roll-up moved between two runs")

print(f"\n== RAROC roll-up e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
