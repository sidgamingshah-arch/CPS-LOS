#!/usr/bin/env python3
"""
ICR country review (multi-FI tagged, simultaneous renewal) — e2e through the gateway.

A country ICR review is the institutional-credit-risk review of ONE country across EVERY
financial institution tagged to it, and the single governed vehicle through which those FI
lines are renewed SIMULTANEOUSLY rather than one deal at a time.

MULTI-FI TAGGING uses signals that ALREADY EXIST — no parallel tag is invented:
    (1) the deal carries the specialised FI_ICR structure tag (origination DealStructure), AND
    (2) the FI counterparty's `country` in counterparty-service (the system of record).
The suite proves BOTH halves are load-bearing: an FI in another country is excluded, and an
SG deal that is NOT FI_ICR-tagged is excluded too.

PARTIAL-FAILURE SEMANTICS (documented, and asserted below): per-FI outcomes, the rest proceed.
    · Caller-level gates — maker-checker and the COMBINED authority band — refuse the WHOLE
      action (403) and apply nothing.
    · A single FI that fails its OWN gate (rating of record not approver-confirmed, line
      unreadable / FROZEN / CLOSED, deal terminal, unquotable size, or its apply fails) is
      recorded BLOCKED with its reason and is NOT renewed; its siblings are decided and
      applied. The review then lands PARTIAL, never COMPLETED.

Two independent countries are used so the clean run and the partial run cannot interfere:
    SG — three FI_ICR-tagged FIs with confirmed ratings   -> clean simultaneous renewal
    AE — one FI_ICR-tagged FI                             -> the other-country exclusion witness
    HK — two renewable FIs, one declined, one whose rating is NOT approver-confirmed and one
         whose line of record is FROZEN -> the PARTIAL run (two independent gate reasons)

Asserts:
  0. setup — country limits; the FI populations above; built limit trees; a booked utilisation;
     a line expiry on every FI; and an SG deal deliberately left without the FI_ICR tag.
  1. the tagged-country roster counts the FI_ICR population per country of record.
  2. the SG review gathers EXACTLY the FIs satisfying both tag signals — every gathered line is
     verified against counterparty-service's country AND origination's FI_ICR structure tag —
     and excludes both the AE FI and the untagged SG deal.
  3. every quoted figure RECONCILES to its source of record (limit-service line / utilisation /
     expiry / node reference, risk-service grade + PD) — quoted, never recomputed.
  4. the country-level assessment is quoted verbatim from limit-service's country limit.
  5. THE INVARIANT — running a review (and drafting + confirming its advisory narrative) moves
     NO authoritative figure: every FI's rating, limit tree and exposure are byte-identical.
  6. the narrative is system-assembled (actorType SYSTEM / actor 'engine', modelCall false, with
     the governed capability named on the detail — NOT actorType AI: nothing on this path calls a
     model), advisory, and human-confirmed.
  7. a proposal must state an outcome for EVERY reviewed FI (an omission or a stranger is
     refused) and each FI carries its OWN authority band.
  8. ESCALATION — the COMBINED exposure crosses a higher DoA band than any single FI's band.
  9. maker-checker — neither the proposer nor the raiser of the review can sanction it (403).
 10. the authority gate bites — an actor holding only the per-FI band is refused the combined
     band (403), and nothing is half-applied. This is the anti-bypass guarantee.
 10b. a COMBINED band OFF the Authorities ladder (planted in the live decision.db on the proposed
     review, as e2e_decisioning 0k does — the router can no longer produce one) is refused 409
     UNKNOWN_AUTHORITY naming it, for the lowest role and a CRO alike, with nothing applied; the
     routed band is then restored and §11 sanctions normally. (rank -1 used to let ANY role
     through.) SKIPPED, and said so, when decision.db is not reachable.
 11. one governed sanction — a named human decision PER FI, and the renewed lines' expiry
     actually moves on the line of record.
 12. PARTIAL — the HK review blocks the FI whose rating is not approver-confirmed AND the FI
     whose line of record is FROZEN (two independent gate reasons, each named on its own line),
     renews / re-prices / declines the rest, leaves every blocked and declined line of record
     untouched, and lands PARTIAL (never COMPLETED). A REPRICE states explicitly what it did
     NOT apply, so `applied` can never overstate what moved.
 12b. ONE FI's own band OFF the Authorities ladder (planted on its review line in the live
     decision.db) blocks THAT FI only — BLOCKED on its own line naming UNKNOWN_AUTHORITY, not
     applied, its line of record untouched — while its sibling renews and the review lands PARTIAL.
     (rank -1 used to let the CRO renew it.) SKIPPED, and said so, when decision.db is unreachable.
 13. the audit trail is unambiguous PER FI (one ICR_FI_RENEWAL_<status> event per institution)
     and every ICR_* write is stamped HUMAN or AI — never an anonymous SYSTEM.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta

import off_ladder_plant as offl

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0

# Mirrors com.helix.decision.service.Authorities.RANK — lets ESCALATION be asserted RELATIONALLY
# rather than by pinning a literal tier name (the DOA_MATRIX pack, not this script, owns tiers).
RANK = {"ANALYST": 0, "RM": 0, "RM_HEAD": 1, "CREDIT_OFFICER": 2,
        "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def call(method, path, body=None, actor="credit.ops"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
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


def rank(authority):
    return RANK.get((authority or "").upper(), -1)


TODAY = date.today()
NEAR_EXPIRY = (TODAY + timedelta(days=90)).isoformat()
RENEWAL_EXPIRY = (TODAY + timedelta(days=365)).isoformat()
LINE_AMOUNT = 120_000_000
UTILISED = 30_000_000


# --------------------------------------------------------------------------- deal recipe

def _cell(v):
    return {"value": v, "sourceDocument": "fi_audited_financials.pdf",
            "sourcePage": "P12", "coordinates": "tbl1", "confidence": 0.97}


def period(label):
    """One spread period with healthy, investment-grade ratios (values from e2e_smoke)."""
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _cell(5e9), "COGS": _cell(3.2e9), "OPERATING_EXPENSES": _cell(0.9e9),
        "DEPRECIATION": _cell(0.2e9), "INTEREST_EXPENSE": _cell(0.15e9), "TAX": _cell(0.12e9),
        "TOTAL_ASSETS": _cell(6e9), "CURRENT_ASSETS": _cell(2.5e9), "CASH": _cell(0.6e9),
        "CURRENT_LIABILITIES": _cell(1.5e9), "SHORT_TERM_DEBT": _cell(0.5e9),
        "LONG_TERM_DEBT": _cell(1.2e9), "CURRENT_PORTION_LTD": _cell(0.2e9),
        "NET_WORTH": _cell(2.8e9), "CFO": _cell(0.7e9)}}


def nodes_for(app_ref):
    st, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={app_ref}")
    return must(st, nodes, f"limit nodes for {app_ref}")


def root_of(app_ref):
    return next(n for n in nodes_for(app_ref) if n["level"] == 0)


def rating_of(app_ref):
    st, rs = call("GET", f"/risk/api/risk/{app_ref}")
    return must(st, rs, f"risk summary for {app_ref}")


def make_fi(name, regno, country, confirm_rating=True, tag_fi_icr=True):
    """Counterparty -> FI_ICR-tagged deal -> spread -> rating -> limit tree -> line expiry."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": regno,
        "jurisdiction": "IN-RBI", "segment": "FINANCIAL_INSTITUTION", "sector": "BANKING",
        "country": country, "listedEntity": True, "regulatedFi": True, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, f"counterparty {name}")

    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": name,
        "jurisdiction": "IN-RBI", "segment": "FINANCIAL_INSTITUTION", "facilityType": "TERM_LOAN",
        "requestedAmount": LINE_AMOUNT, "currency": "INR", "tenorMonths": 12,
        "purpose": "FI interbank line", "collateralType": None, "collateralValue": 0,
        "secured": False}, actor="rm.user")
    app = must(st, app, f"application for {name}")
    ref = app["reference"]

    if tag_fi_icr:
        st, _ = call("POST", f"/origination/api/applications/{ref}/structure",
                     {"structureType": "FI_ICR", "notes": "Institutional credit review line"},
                     actor="rm.user")
        must(st, _, f"FI_ICR structure on {ref}")
        st, _ = call("POST", f"/origination/api/applications/{ref}/structure/participants",
                     {"role": "PRIMARY_OBLIGOR", "name": name, "externalRef": regno,
                      "sharePct": 100.0}, actor="rm.user")
        must(st, _, f"FI obligor participant on {ref}")

    st, _ = call("POST", f"/origination/api/applications/{ref}/spread",
                 {"periods": [period("FY2024"), period("FY2023")]}, actor="analyst.user")
    must(st, _, f"spread for {ref}")
    st, _ = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    must(st, _, f"spread confirm for {ref}")

    st, rating = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    must(st, rating, f"rate {ref}")
    if confirm_rating:
        st, rating = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
        must(st, rating, f"confirm rating {ref}")

    st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
    must(st, tree, f"limit tree for {ref}")

    root = root_of(ref)
    st, _ = call("POST", f"/limits/api/limits/{root['id']}/extend",
                 {"expiryDate": NEAR_EXPIRY}, actor="credit.ops")
    must(st, _, f"set line expiry for {ref}")

    return {"name": name, "cpRef": cp["reference"], "appRef": ref, "rootRef": root["reference"]}


def snapshot(fis):
    """Authoritative figures per FI, serialised for a byte-identical comparison."""
    snap = {}
    for f in fis:
        st, exposure = call("GET", f"/limits/api/limits/{f['cpRef']}/exposure")
        snap[f["cpRef"]] = {
            "rating": rating_of(f["appRef"]),
            "limits": nodes_for(f["appRef"]),
            "exposure": must(st, exposure, f"exposure for {f['cpRef']}"),
        }
    return json.dumps(snap, sort_keys=True)


def line_for(view, cp_ref):
    return next((l for l in view["lines"] if l["counterpartyRef"] == cp_ref), None)


def audit_for(review_ref):
    st, ev = call("GET", f"/decision/api/audit/subject?type=IcrCountryReview&id={review_ref}")
    return must(st, ev, f"audit for {review_ref}")


def outcomes_for(view, wanted):
    """A complete proposal payload: the intended outcome per known FI, DECLINE for anything else.

    Keyed on applicationReference — the unambiguous line key, because one FI may hold more than
    one FI_ICR-tagged deal and each line takes its own outcome.
    """
    out = []
    for l in view["lines"]:
        spec = wanted.get(l["counterpartyRef"])
        if spec is None:
            spec = {"outcome": "DECLINE", "note": "not part of this scenario"}
        out.append({"counterpartyRef": l["counterpartyRef"],
                    "applicationReference": l["applicationReference"], **spec})
    return out


# =========================================================================== 0. setup

print("== 0. Setup: country limits + FI_ICR-tagged institutions in three countries ==")
for country, limit, ext in [("SG", 40_000_000_000, "AA"),
                            ("AE", 25_000_000_000, "A"),
                            ("HK", 30_000_000_000, "AA")]:
    st, cl = call("POST", "/limits/api/limits/country",
                  {"country": country, "overallLimit": limit, "currency": "INR",
                   "externalRating": ext}, actor="credit.ops")
    must(st, cl, f"country limit {country}")
print("    country limits SG / AE / HK configured")

FI_A = make_fi("Straits Merchant Bank Ltd", "ICR-SG-A01", "SG")
FI_B = make_fi("Lion City Commercial Bank", "ICR-SG-B02", "SG")
FI_C = make_fi("Marina Union Bank Berhad", "ICR-SG-C03", "SG")
SG_FIS = [FI_A, FI_B, FI_C]
FI_AE = make_fi("Gulf Emirates Trade Bank", "ICR-AE-D04", "AE")
# Same country as the SG book, deliberately WITHOUT the FI_ICR tag — proves the tag is
# load-bearing, not just the country.
FI_UNTAGGED = make_fi("Sentosa Capital Finance Ltd", "ICR-SG-X05", "SG", tag_fi_icr=False)
print(f"    SG: {FI_A['appRef']} {FI_B['appRef']} {FI_C['appRef']}"
      f"   AE: {FI_AE['appRef']}   SG-untagged: {FI_UNTAGGED['appRef']}")

# A real booked draw on FI_A's facility leg, so its quoted utilisation is a NON-ZERO figure the
# review must QUOTE rather than derive.
a_facility = next(n for n in nodes_for(FI_A["appRef"]) if n["level"] == 1)
st, ur = call("POST", "/limits/api/limits/utilise", {
    "cif": FI_A["cpRef"],
    "actions": [{"lineId": a_facility["reference"], "action": "UTILISE", "amount": UTILISED,
                 "currency": "INR", "transactionRef": "ICR-DRAW-1"}],
    "productProcessor": "e2e", "overrideFlag": False}, actor="credit.ops")
ur = must(st, ur, "utilise FI_A leg")
check("a utilisation is booked on FI_A's line of record", ur["success"] is True, str(ur))


# =========================================================================== 1. roster

print("\n== 1. Tagged-country roster (the FI_ICR population per country of record) ==")
st, roster = call("GET", "/decision/api/icr/countries")
roster = must(st, roster, "tagged countries")
by_country = {r["country"]: r for r in roster}
sg_refs = by_country.get("SG", {}).get("counterpartyRefs", [])
check("SG appears in the FI_ICR roster", "SG" in by_country, str(list(by_country)))
check("every FI_ICR-tagged SG institution is on the SG roster",
      all(f["cpRef"] in sg_refs for f in SG_FIS), str(sg_refs))
check("the SG roster count matches its listed institutions",
      by_country.get("SG", {}).get("fiCount") == len(sg_refs), str(by_country.get("SG")))
check("the AE institution is on the AE roster, not the SG one",
      FI_AE["cpRef"] in by_country.get("AE", {}).get("counterpartyRefs", [])
      and FI_AE["cpRef"] not in sg_refs, str(by_country.get("AE")))
check("the untagged SG deal is NOT on any roster (the FI_ICR tag is required, not just country)",
      all(FI_UNTAGGED["cpRef"] not in r.get("counterpartyRefs", []) for r in roster), str(roster))


# =========================================================================== 2. gather

print("\n== 2. Run the SG country ICR review — gathers the tagged FIs, excludes the rest ==")
before = snapshot(SG_FIS + [FI_AE, FI_UNTAGGED])

st, v1 = call("POST", "/decision/api/icr/reviews", {"country": "SG"}, actor="credit.ops")
v1 = must(st, v1, "create SG review")
R1 = v1["review"]["reviewRef"]
gathered = sorted(l["counterpartyRef"] for l in v1["lines"])
check("the SG review gathered exactly the three FI_ICR-tagged SG institutions",
      gathered == sorted(f["cpRef"] for f in SG_FIS), str(gathered))
check("the AE institution is EXCLUDED from the SG review", FI_AE["cpRef"] not in gathered,
      str(gathered))
check("the untagged SG deal is EXCLUDED from the SG review",
      FI_UNTAGGED["cpRef"] not in gathered, str(gathered))
distinct_fis = len({l["counterpartyRef"] for l in v1["lines"]})
check("review fiCount counts DISTINCT institutions",
      v1["review"]["fiCount"] == distinct_fis,
      f"{v1['review']['fiCount']} vs {distinct_fis}")
check("review dealCount counts the tagged DEALS (one line per deal)",
      v1["review"]["dealCount"] == len(v1["lines"]),
      f"{v1['review']['dealCount']} vs {len(v1['lines'])}")
check("the review opens in DRAFT", v1["review"]["status"] == "DRAFT", v1["review"]["status"])
check("no read degraded — every source of record answered",
      v1["review"]["degraded"] is False, str(v1["review"].get("degradationNote")))

# Soundness of the tag predicate: every gathered line really does satisfy BOTH signals.
for l in v1["lines"]:
    st, cp = call("GET", f"/counterparty/api/counterparties/by-reference/{l['counterpartyRef']}")
    cp = must(st, cp, f"counterparty {l['counterpartyRef']}")
    st, structure = call("GET", f"/origination/api/applications/{l['applicationReference']}/structure")
    structure = must(st, structure, f"structure {l['applicationReference']}")
    check(f"{l['counterpartyRef']}: gathered because its country of record IS SG",
          cp["country"] == "SG", str(cp.get("country")))
    check(f"{l['counterpartyRef']}: gathered because its deal carries the FI_ICR structure tag",
          structure["structure"]["structureType"] == "FI_ICR",
          str(structure["structure"]["structureType"]))
    check(f"{l['counterpartyRef']}: the line records both tagging signals verbatim",
          "FI_ICR" in (l.get("tagSource") or "") and "SG" in (l.get("tagSource") or ""),
          str(l.get("tagSource")))


# =========================================================================== 3. reconciliation

print("\n== 3. Quoted figures RECONCILE to their sources of record (quoted, not recomputed) ==")
combined_line = 0.0
for f in SG_FIS:
    l = line_for(v1, f["cpRef"])
    root = root_of(f["appRef"])
    rs = rating_of(f["appRef"])
    combined_line += root["sanctionedAmount"]
    check(f"{f['name']}: quoted line == limit-service root sanctioned amount",
          abs(l["sanctionedAmount"] - root["sanctionedAmount"]) < 0.01,
          f"{l['sanctionedAmount']} vs {root['sanctionedAmount']}")
    check(f"{f['name']}: quoted utilisation == limit-service root outstanding",
          abs(l["outstanding"] - root["outstanding"]) < 0.01,
          f"{l['outstanding']} vs {root['outstanding']}")
    check(f"{f['name']}: quoted grade == risk-service rating of record",
          l["grade"] == rs["rating"]["finalGrade"],
          f"{l['grade']} vs {rs['rating']['finalGrade']}")
    check(f"{f['name']}: quoted PD == risk-service PD of record",
          abs(l["pd"] - rs["rating"]["pd"]) < 1e-12, f"{l['pd']} vs {rs['rating']['pd']}")
    check(f"{f['name']}: quoted expiry == the obligor line expiry of record",
          l["expiryDate"] == NEAR_EXPIRY, f"{l['expiryDate']} vs {NEAR_EXPIRY}")
    check(f"{f['name']}: the quoted node IS the obligor root of record",
          l["limitNodeRef"] == root["reference"], f"{l['limitNodeRef']} vs {root['reference']}")
    check(f"{f['name']}: rating of record is approver-confirmed",
          l["ratingConfirmed"] is True, str(l["ratingConfirmed"]))

a_line = line_for(v1, FI_A["cpRef"])
check("FI_A's quoted utilisation IS the booked draw (a quoted figure, never a stand-in zero)",
      abs(a_line["outstanding"] - UTILISED) < 0.01, str(a_line["outstanding"]))
check("combined line == the sum of the quoted per-FI lines",
      abs(v1["review"]["combinedLineAmount"] - combined_line) < 0.01,
      f"{v1['review']['combinedLineAmount']} vs {combined_line}")
check("combined utilisation == the single booked draw",
      abs(v1["review"]["combinedUtilisation"] - UTILISED) < 0.01,
      str(v1["review"]["combinedUtilisation"]))


# =========================================================================== 4. country figures

print("\n== 4. Country-level assessment quoted verbatim from limit-service ==")
st, cv = call("GET", "/limits/api/limits/country/SG")
cv = must(st, cv, "SG country view")
assessment = v1["review"]["countryAssessment"]
check("country limit quoted verbatim",
      abs(assessment["overallLimit"] - cv["overallLimit"]) < 0.01,
      f"{assessment['overallLimit']} vs {cv['overallLimit']}")
check("country outstanding quoted verbatim",
      abs(assessment["outstanding"] - cv["outstanding"]) < 0.01,
      f"{assessment['outstanding']} vs {cv['outstanding']}")
check("country external rating quoted verbatim",
      assessment["externalRating"] == cv["externalRating"],
      f"{assessment['externalRating']} vs {cv['externalRating']}")
check("the assessment names its own source of record",
      "limit-service" in str(assessment.get("source")), str(assessment.get("source")))


# =========================================================================== 5-6. invariant

print("\n== 5. Advisory narrative: AI-drafted, human-confirmed — and NO figure moves ==")
st, v1 = call("POST", f"/decision/api/icr/reviews/{R1}/commentary", actor="credit.ops")
v1 = must(st, v1, "draft commentary")
check("the narrative is drafted and marked advisory",
      v1["review"]["commentaryStatus"] == "DRAFT" and v1["review"]["commentaryAdvisory"] is True,
      str(v1["review"]["commentaryStatus"]))
check("the narrative quotes the country and the tagged FI count",
      "SG" in (v1["review"]["commentary"] or "")
      and "3 financial institution" in (v1["review"]["commentary"] or ""),
      (v1["review"]["commentary"] or "")[:200])
# No model is called anywhere on this path (the service imports no LlmClient), so the narrative
# must not advertise itself as AI-generated either — the header claimed exactly that while the
# closing line of the same narrative said no figure was produced by a model.
check("the narrative makes NO AI-generated claim about itself (it is system-assembled)",
      "AI-generated" not in (v1["review"]["commentary"] or "")
      and "no model call" in (v1["review"]["commentary"] or ""),
      (v1["review"]["commentary"] or "")[:160])
st, v1 = call("POST", f"/decision/api/icr/reviews/{R1}/commentary/confirm", actor="credit.officer")
v1 = must(st, v1, "confirm commentary")
check("the narrative is human-confirmed",
      v1["review"]["commentaryStatus"] == "CONFIRMED"
      and v1["review"]["commentaryConfirmedBy"] == "credit.officer", str(v1["review"]))

after_review = snapshot(SG_FIS + [FI_AE, FI_UNTAGGED])
check("THE INVARIANT — running the review and drafting/confirming its narrative moved NO "
      "authoritative figure (rating, limit tree and exposure byte-identical)",
      before == after_review, "an authoritative figure changed across a read-only review")


# =========================================================================== 7. propose

print("\n== 7. A simultaneous renewal must state an outcome for EVERY reviewed FI ==")
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose",
               {"lines": [{"counterpartyRef": FI_A["cpRef"], "outcome": "RENEW"}]},
               actor="rm.head")
check("a proposal that omits a reviewed FI is refused (400)", st == 400, f"{st} {err}")
check("the refusal names the omitted institutions",
      FI_B["cpRef"] in str(err) and FI_C["cpRef"] in str(err), str(err))

st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose",
               {"lines": [{"counterpartyRef": r, "outcome": "RENEW"} for r in gathered]
                         + [{"counterpartyRef": FI_AE["cpRef"], "outcome": "RENEW"}]},
               actor="rm.head")
check("a proposal naming an FI that is NOT in the review is refused (400)", st == 400, f"{st} {err}")
check("the refusal names the stranger", FI_AE["cpRef"] in str(err), str(err))

st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose",
               {"lines": [{"counterpartyRef": r, "outcome": "MAYBE"} for r in gathered]},
               actor="rm.head")
check("an unknown outcome is refused (400)", st == 400, f"{st} {err}")

# A "renewal" at zero would route the whole action at the lowest DoA band while the line of
# record is still rolled forward at its full sanctioned amount. Exiting a line is DECLINE.
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose",
               {"lines": [{"counterpartyRef": r, "outcome": "RENEW", "proposedAmount": 0}
                          for r in gathered]}, actor="rm.head")
check("a RENEW at a zero amount is refused (400) — it would route at the lowest band",
      st == 400, f"{st} {err}")
check("the refusal points at DECLINE as the way to exit a line", "DECLINE" in str(err), str(err))
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose",
               {"lines": [{"counterpartyRef": r, "outcome": "RENEW", "proposedAmount": -1}
                          for r in gathered]}, actor="rm.head")
check("a negative proposed amount is refused (400)", st == 400, f"{st} {err}")

st, v1 = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/propose", {
    "lines": outcomes_for(v1, {f["cpRef"]: {"outcome": "RENEW", "proposedTenorMonths": 12,
                                            "proposedExpiryDate": RENEWAL_EXPIRY,
                                            "note": "annual ICR renewal"} for f in SG_FIS}),
    "note": "SG FI book — simultaneous annual renewal"}, actor="rm.head")
v1 = must(st, v1, "propose renewal")
check("the review moves to RENEWAL_PROPOSED", v1["review"]["status"] == "RENEWAL_PROPOSED",
      v1["review"]["status"])
check("every reviewed FI carries its own proposed outcome",
      all(l["proposedOutcome"] == "RENEW" for l in v1["lines"]),
      str([l["proposedOutcome"] for l in v1["lines"]]))
check("every reviewed FI carries its OWN authority band",
      all(l["requiredAuthority"] for l in v1["lines"]),
      str([l["requiredAuthority"] for l in v1["lines"]]))
check("a RENEW with no explicit amount keeps the quoted line of record",
      all(abs(l["proposedAmount"] - l["sanctionedAmount"]) < 0.01 for l in v1["lines"]),
      str([(l["proposedAmount"], l["sanctionedAmount"]) for l in v1["lines"]]))
check("combined proposed exposure == the sum of the per-FI proposals",
      abs(v1["review"]["combinedProposedAmount"]
          - sum(l["proposedAmount"] for l in v1["lines"])) < 0.01,
      str(v1["review"]["combinedProposedAmount"]))


# =========================================================================== 8. escalation

print("\n== 8. ESCALATION — the combined exposure crosses a higher DoA band ==")
per_fi = [l["requiredAuthority"] for l in v1["lines"]]
combined_authority = v1["review"]["requiredAuthority"]
check("the combined band is at least the highest single-FI band (no bulk bypass)",
      rank(combined_authority) >= max(rank(a) for a in per_fi),
      f"combined {combined_authority} vs per-FI {per_fi}")
check("the combined band ESCALATES above every single-FI band (the total crosses a tier)",
      rank(combined_authority) > max(rank(a) for a in per_fi),
      f"combined {combined_authority} vs per-FI {per_fi}")
check("the routing rule comes from the DOA_MATRIX pack, not a code branch",
      "amount <=" in (v1["review"]["ruleApplied"] or ""), str(v1["review"]["ruleApplied"]))


# =========================================================================== 9-10. gates

print("\n== 9. Maker-checker — neither the proposer nor the raiser can sanction ==")
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide", {"note": "self-approve"},
               actor="rm.head")
check("the PROPOSER cannot sanction the renewal (403)", st == 403, f"{st} {err}")
check("the refusal is a maker-checker refusal", "aker-checker" in str(err), str(err))
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide", {"note": "self-approve"},
               actor="credit.ops")
check("the RAISER of the review cannot sanction it either (403)", st == 403, f"{st} {err}")

print("\n== 10. Authority gate — the per-FI band does NOT unlock the combined band ==")
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide", {"note": "under-authority"},
               actor="credit.officer")
check("an actor holding only the per-FI band is refused the combined band (403)",
      st == 403, f"{st} {err}")
check("the refusal names the required combined authority", combined_authority in str(err), str(err))
st, reread = call("GET", f"/decision/api/icr/reviews/{R1}")
reread = must(st, reread, "re-read review after refusals")
check("the review is still RENEWAL_PROPOSED after the refusals (nothing half-applied)",
      reread["review"]["status"] == "RENEWAL_PROPOSED", reread["review"]["status"])
check("no FI line was touched by the refused attempts",
      all(l["outcomeStatus"] == "PENDING" and l["applied"] is False for l in reread["lines"]),
      str([(l["counterpartyRef"], l["outcomeStatus"]) for l in reread["lines"]]))
for f in SG_FIS:
    check(f"{f['name']}: its line of record still carries the ORIGINAL expiry",
          root_of(f["appRef"])["expiryDate"] == NEAR_EXPIRY, str(root_of(f["appRef"])["expiryDate"]))

print("\n== 10b. A combined band OFF the Authorities ladder is refused for everybody (planted) ==")
OFF = offl.OFF_LADDER
if not offl.available():
    offl.skip("10b", "a proposed country renewal")
else:
    planted = offl.execute("UPDATE icr_country_reviews SET required_authority = ? WHERE review_ref = ?"
                           " AND status = 'RENEWAL_PROPOSED' AND required_authority = ?",
                           (OFF, R1, combined_authority))
    try:
        held = offl.actor_roles(call)
        st, pv = call("GET", f"/decision/api/icr/reviews/{R1}")
        check(f"10b non-vacuity: the proposed review's combined band is now '{OFF}' (RENEWAL_PROPOSED); analyst.user"
              " holds only a rank-0 role and cro outranks every real tier, so neither refusal is a rank refusal",
              planted == 1 and st == 200 and pv["review"]["requiredAuthority"] == OFF
              and pv["review"]["status"] == "RENEWAL_PROPOSED"
              and set(held.get("analyst.user") or []) <= {"ANALYST", "RM"}
              and "BOARD_COMMITTEE" in (held.get("cro") or []),
              str((planted, (pv or {}).get("review", {}).get("requiredAuthority"), held.get("analyst.user"))))
        for who in ("analyst.user", "cro"):
            st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide",
                           {"note": f"10b sanction by {who}"}, actor=who)
            check(f"10b '{who}' cannot sanction a combined band of '{OFF}' -> 409 UNKNOWN_AUTHORITY naming it"
                  " (rank -1 used to let ANY role through)", offl.refused(st, err), f"{st} {err}")
        st, pv = call("GET", f"/decision/api/icr/reviews/{R1}")
        check("10b ...and nothing was applied: still RENEWAL_PROPOSED, no decider, every FI line PENDING and unapplied",
              st == 200 and pv["review"]["status"] == "RENEWAL_PROPOSED" and pv["review"].get("decidedBy") is None
              and all(l["outcomeStatus"] == "PENDING" and l["applied"] is False for l in pv["lines"]),
              str((pv["review"].get("status"), [(l["counterpartyRef"], l["outcomeStatus"]) for l in pv["lines"]])))
        for f in SG_FIS:
            check(f"10b {f['name']}: its line of record still carries the ORIGINAL expiry",
                  root_of(f["appRef"])["expiryDate"] == NEAR_EXPIRY, str(root_of(f["appRef"])["expiryDate"]))
    finally:
        offl.execute("UPDATE icr_country_reviews SET required_authority = ? WHERE review_ref = ?"
                     " AND required_authority = ?", (combined_authority, R1, OFF))
    st, pv = call("GET", f"/decision/api/icr/reviews/{R1}")
    check(f"10b the routed combined band '{combined_authority}' is restored before §11 sanctions it",
          st == 200 and pv["review"]["requiredAuthority"] == combined_authority, str(pv.get("review", {})))


# =========================================================================== 11. sanction

print("\n== 11. One governed sanction — a named human decision PER FI, applied to the lines ==")
st, v1 = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide",
              {"note": "SG FI book renewed for 12 months"}, actor="cro")
v1 = must(st, v1, "decide renewal")
check("every FI renewed and the review COMPLETED",
      v1["review"]["status"] == "COMPLETED" and v1["blockedCount"] == 0
      and v1["renewedCount"] == len(v1["lines"]),
      f"{v1['review']['status']} renewed={v1['renewedCount']} blocked={v1['blockedCount']}")
check("no FI line was left PENDING (a per-FI outcome for every FI)",
      v1["pendingCount"] == 0, str(v1["pendingCount"]))
check("every FI carries its own named-human decision",
      all(l["decidedBy"] == "cro" and l["deciderRole"] and l["outcomeStatus"] == "APPROVED"
          for l in v1["lines"]),
      str([(l["counterpartyRef"], l["outcomeStatus"], l["decidedBy"]) for l in v1["lines"]]))
check("every renewed FI records that its line of record was applied",
      all(l["applied"] is True and l["applyNote"] for l in v1["lines"]),
      str([(l["counterpartyRef"], l["applied"]) for l in v1["lines"]]))
check("the review records the sanctioning human and the authority exercised",
      v1["review"]["decidedBy"] == "cro" and rank(v1["review"]["deciderRole"]) >= rank(combined_authority),
      f"{v1['review']['decidedBy']} / {v1['review']['deciderRole']}")
for f in SG_FIS:
    root = root_of(f["appRef"])
    check(f"{f['name']}: the line of record now expires on the renewal date",
          root["expiryDate"] == RENEWAL_EXPIRY, f"{root['expiryDate']} vs {RENEWAL_EXPIRY}")
    check(f"{f['name']}: the renewal changed the EXPIRY only — the sanctioned line is unchanged",
          abs(root["sanctionedAmount"] - LINE_AMOUNT) < 0.01, str(root["sanctionedAmount"]))
st, err = call("POST", f"/decision/api/icr/reviews/{R1}/renewal/decide", {"note": "again"},
               actor="cro")
check("a decided review cannot be sanctioned twice (409)", st == 409, f"{st} {err}")


# =========================================================================== 12. PARTIAL

print("\n== 12. PARTIAL — one FI fails its OWN gate; every other FI proceeds ==")
FI_P = make_fi("Kowloon Mercantile Bank", "ICR-HK-P01", "HK")
FI_Q = make_fi("Victoria Harbour Bank Ltd", "ICR-HK-Q02", "HK")
FI_S = make_fi("Peak Union Trade Bank", "ICR-HK-S03", "HK")
# Rated, but the rating of record was never approver-confirmed. It IS gathered (the human's
# FI_ICR tag decides membership) — but a line is never renewed on an unconfirmed rating.
FI_R = make_fi("Lantau Trade Finance Bank", "ICR-HK-R04", "HK", confirm_rating=False)
# A SECOND, independent gate reason: a FROZEN line of record. Confirmed rating, readable
# figures — but a frozen line is never rolled forward, so this FI blocks for its own reason.
FI_F = make_fi("Repulse Bay Merchant Bank", "ICR-HK-F05", "HK")
st, _frozen = call("POST", f"/limits/api/limits/{root_of(FI_F['appRef'])['id']}/freeze",
                   {"reason": "sanctions review pending"}, actor="credit.ops")
must(st, _frozen, "freeze FI_F obligor line")
check("FI_F's obligor line of record is FROZEN before the review",
      root_of(FI_F["appRef"])["status"] == "FROZEN", str(root_of(FI_F["appRef"])["status"]))
HK_FIS = [FI_P, FI_Q, FI_S, FI_R, FI_F]

before_hk = snapshot(HK_FIS)
st, v2 = call("POST", "/decision/api/icr/reviews", {"country": "HK"}, actor="credit.ops")
v2 = must(st, v2, "create HK review")
R2 = v2["review"]["reviewRef"]
check("the HK review gathers every FI_ICR-tagged HK institution",
      sorted(l["counterpartyRef"] for l in v2["lines"]) == sorted(f["cpRef"] for f in HK_FIS),
      str([l["counterpartyRef"] for l in v2["lines"]]))
r_line = line_for(v2, FI_R["cpRef"])
check("the unconfirmed FI is INCLUDED (the FI_ICR tag decides membership, not its rating state)",
      r_line is not None)
check("its rating of record is quoted as NOT approver-confirmed",
      r_line["ratingConfirmed"] is False, str(r_line["ratingConfirmed"]))
check("THE INVARIANT holds on the HK review too — no authoritative figure moved",
      before_hk == snapshot(HK_FIS),
      "an authoritative figure changed across a read-only review")

st, v2 = call("POST", f"/decision/api/icr/reviews/{R2}/renewal/propose", {
    "lines": outcomes_for(v2, {
        FI_P["cpRef"]: {"outcome": "RENEW", "proposedExpiryDate": RENEWAL_EXPIRY},
        FI_Q["cpRef"]: {"outcome": "REPRICE", "proposedRate": 0.092,
                        "proposedAmount": 130_000_000, "proposedExpiryDate": RENEWAL_EXPIRY,
                        "note": "spread widened 25bps"},
        FI_S["cpRef"]: {"outcome": "DECLINE", "note": "country appetite cut"},
        FI_R["cpRef"]: {"outcome": "RENEW", "proposedExpiryDate": RENEWAL_EXPIRY},
        FI_F["cpRef"]: {"outcome": "RENEW", "proposedExpiryDate": RENEWAL_EXPIRY},
    }), "note": "HK FI book — mixed outcomes"}, actor="rm.head")
v2 = must(st, v2, "propose HK renewal")
check("a DECLINE contributes nothing to the combined proposed exposure",
      line_for(v2, FI_S["cpRef"])["proposedAmount"] == 0,
      str(line_for(v2, FI_S["cpRef"])["proposedAmount"]))
check("the combined proposed exposure is exactly the sum of the RENEWING lines",
      abs(v2["review"]["combinedProposedAmount"]
          - sum(l["proposedAmount"] for l in v2["lines"]
                if l["proposedOutcome"] != "DECLINE")) < 0.01,
      str(v2["review"]["combinedProposedAmount"]))
check("the unconfirmed FI's own band is escalated for the deviation it carries",
      rank(line_for(v2, FI_R["cpRef"])["requiredAuthority"])
      > rank(line_for(v2, FI_P["cpRef"])["requiredAuthority"]),
      f"{line_for(v2, FI_R['cpRef'])['requiredAuthority']} vs "
      f"{line_for(v2, FI_P['cpRef'])['requiredAuthority']}")

s_expiry_before = root_of(FI_S["appRef"])["expiryDate"]
r_expiry_before = root_of(FI_R["appRef"])["expiryDate"]
f_expiry_before = root_of(FI_F["appRef"])["expiryDate"]

st, v2 = call("POST", f"/decision/api/icr/reviews/{R2}/renewal/decide",
              {"note": "renew P, reprice Q, decline S; R blocked pending rating confirmation"},
              actor="cro")
v2 = must(st, v2, "decide HK renewal")
check("the review lands PARTIAL, never COMPLETED, when an FI is blocked",
      v2["review"]["status"] == "PARTIAL", v2["review"]["status"])
check("exactly two FIs are BLOCKED — each for its OWN reason", v2["blockedCount"] == 2,
      str(v2["blockedCount"]))
check("the other FIs proceeded — 2 renewed, 1 declined",
      v2["renewedCount"] == 2 and v2["declinedCount"] == 1,
      f"renewed={v2['renewedCount']} declined={v2['declinedCount']}")
check("no FI line was left PENDING (a per-FI outcome for every FI, even on a partial run)",
      v2["pendingCount"] == 0, str(v2["pendingCount"]))
r_line = line_for(v2, FI_R["cpRef"])
check("the FI whose rating was not approver-confirmed is BLOCKED",
      r_line["outcomeStatus"] == "BLOCKED", str(r_line["outcomeStatus"]))
check("its reason is recorded on its OWN line",
      "not approver-confirmed" in (r_line["decisionNote"] or ""), str(r_line["decisionNote"]))
check("it was NOT applied", r_line["applied"] is False, str(r_line["applied"]))
check("its line of record is untouched",
      root_of(FI_R["appRef"])["expiryDate"] == r_expiry_before, "a blocked FI's expiry moved")
f_line = line_for(v2, FI_F["cpRef"])
check("the FI whose line of record is FROZEN is BLOCKED for a DIFFERENT, independent reason",
      f_line["outcomeStatus"] == "BLOCKED", str(f_line["outcomeStatus"]))
check("the frozen-line block names the line status, not the rating",
      "FROZEN" in (f_line["decisionNote"] or ""), str(f_line["decisionNote"]))
check("a frozen line was NOT rolled forward",
      f_line["applied"] is False
      and root_of(FI_F["appRef"])["expiryDate"] == f_expiry_before,
      "a frozen FI's expiry moved")
check("the declined FI's line of record is untouched (it lapses at its own expiry)",
      root_of(FI_S["appRef"])["expiryDate"] == s_expiry_before, "a declined FI's expiry moved")
check("the declined FI records a deliberate DECLINED outcome, not a block",
      line_for(v2, FI_S["cpRef"])["outcomeStatus"] == "DECLINED",
      str(line_for(v2, FI_S["cpRef"])["outcomeStatus"]))
for f in (FI_P, FI_Q):
    check(f"{f['name']}: proceeded and its line of record was extended",
          root_of(f["appRef"])["expiryDate"] == RENEWAL_EXPIRY,
          str(root_of(f["appRef"])["expiryDate"]))
q_line = line_for(v2, FI_Q["cpRef"])
check("the re-priced FI records its sanctioned rate as the decision of record",
      abs((q_line["proposedRate"] or 0) - 0.092) < 1e-9, str(q_line["proposedRate"]))
# The trail must never OVERSTATE what moved: a REPRICE rolls the expiry forward, but the
# sanctioned amount/rate is executed through the facility-amendment path, so what is still
# outstanding is stated explicitly rather than implied by a bare "applied".
check("the re-priced FI states what this renewal did NOT apply to the line of record",
      "facility-amendment" in (q_line["outstandingInstruction"] or ""),
      str(q_line["outstandingInstruction"]))
check("the re-priced FI's sanctioned amount is NOT silently written to the line of record",
      abs(root_of(FI_Q["appRef"])["sanctionedAmount"] - LINE_AMOUNT) < 0.01,
      f"{root_of(FI_Q['appRef'])['sanctionedAmount']} vs {LINE_AMOUNT}")
check("a plain RENEW carries no outstanding instruction (the renewal is complete)",
      line_for(v2, FI_P["cpRef"])["outstandingInstruction"] in (None, ""),
      str(line_for(v2, FI_P["cpRef"])["outstandingInstruction"]))
check("every FI's rating of record is STILL untouched after the renewal (a renewal never rates)",
      all(rating_of(f["appRef"])["rating"]["finalGrade"]
          == json.loads(before_hk)[f["cpRef"]]["rating"]["rating"]["finalGrade"] for f in HK_FIS),
      "a rating of record moved during a renewal")


# =========================================================================== 12b. one FI's band off the ladder

print("\n== 12b. ONE FI's own band OFF the Authorities ladder blocks THAT FI only — its sibling proceeds (planted) ==")
if not offl.available():
    offl.skip("12b", "one FI line of a proposed country renewal")
else:
    OFF = offl.OFF_LADDER
    st, cl = call("POST", "/limits/api/limits/country",
                  {"country": "MY", "overallLimit": 20_000_000_000, "currency": "INR", "externalRating": "A"},
                  actor="credit.ops")
    must(st, cl, "country limit MY")
    FI_M1 = make_fi("Klang Valley Commercial Bank", "ICR-MY-M01", "MY")
    FI_M2 = make_fi("Penang Straits Trade Bank", "ICR-MY-M02", "MY")
    st, v3 = call("POST", "/decision/api/icr/reviews", {"country": "MY"}, actor="credit.ops")
    v3 = must(st, v3, "create MY review")
    R3 = v3["review"]["reviewRef"]
    st, v3 = call("POST", f"/decision/api/icr/reviews/{R3}/renewal/propose", {
        "lines": outcomes_for(v3, {
            FI_M1["cpRef"]: {"outcome": "RENEW", "proposedExpiryDate": RENEWAL_EXPIRY},
            FI_M2["cpRef"]: {"outcome": "RENEW", "proposedExpiryDate": RENEWAL_EXPIRY},
        }), "note": "MY FI book — 12b"}, actor="rm.head")
    v3 = must(st, v3, "propose MY renewal")
    m2 = line_for(v3, FI_M2["cpRef"])
    planted = offl.execute("UPDATE icr_review_lines SET required_authority = ? WHERE review_ref = ?"
                           " AND counterparty_ref = ? AND application_reference = ? AND outcome_status = 'PENDING'"
                           " AND required_authority = ?",
                           (OFF, R3, FI_M2["cpRef"], FI_M2["appRef"], m2["requiredAuthority"]))
    st, pv = call("GET", f"/decision/api/icr/reviews/{R3}")
    pv = must(st, pv, "re-read the MY review after the plant")
    check(f"12b non-vacuity: {FI_M2['name']}'s OWN band now reads '{OFF}' while the combined band"
          f" ({pv['review']['requiredAuthority']}) and its sibling's band stay on the ladder",
          planted == 1 and line_for(pv, FI_M2["cpRef"])["requiredAuthority"] == OFF
          and rank(pv["review"]["requiredAuthority"]) >= 0
          and rank(line_for(pv, FI_M1["cpRef"])["requiredAuthority"]) >= 0,
          str((planted, line_for(pv, FI_M2["cpRef"])["requiredAuthority"], pv["review"]["requiredAuthority"])))
    m2_expiry_before = root_of(FI_M2["appRef"])["expiryDate"]
    st, v3 = call("POST", f"/decision/api/icr/reviews/{R3}/renewal/decide",
                  {"note": "MY FI book renewed — 12b"}, actor="cro")
    v3 = must(st, v3, "decide MY renewal")
    l1, l2 = line_for(v3, FI_M1["cpRef"]), line_for(v3, FI_M2["cpRef"])
    check(f"12b the FI whose own band is '{OFF}' is BLOCKED on its own line, naming UNKNOWN_AUTHORITY and the"
          " authority, and not applied (rank -1 used to let the CRO renew it)",
          l2["outcomeStatus"] == "BLOCKED" and "UNKNOWN_AUTHORITY" in (l2["decisionNote"] or "")
          and OFF in (l2["decisionNote"] or "") and l2["applied"] is False,
          str((l2["outcomeStatus"], l2["decisionNote"], l2["applied"])))
    check("12b ...and its line of record is untouched",
          root_of(FI_M2["appRef"])["expiryDate"] == m2_expiry_before, str(root_of(FI_M2["appRef"])["expiryDate"]))
    check("12b its sibling proceeds: APPROVED, applied, its line of record rolled to the renewal date",
          l1["outcomeStatus"] == "APPROVED" and l1["applied"] is True
          and root_of(FI_M1["appRef"])["expiryDate"] == RENEWAL_EXPIRY,
          str((l1["outcomeStatus"], l1["applied"], root_of(FI_M1["appRef"])["expiryDate"])))
    check("12b the review lands PARTIAL, never COMPLETED", v3["review"]["status"] == "PARTIAL",
          v3["review"]["status"])


# =========================================================================== 13. audit

print("\n== 13. The audit trail is unambiguous PER FI ==")
ev1 = audit_for(R1)
types1 = [e["eventType"] for e in ev1]
check("the review run is stamped HUMAN",
      any(e["eventType"] == "ICR_COUNTRY_REVIEW_RUN" and e["actorType"] == "HUMAN" for e in ev1),
      str(types1))
# The advisory narrative is assembled by a StringBuilder in IcrCountryReviewService.draftCommentary;
# that service imports no LlmClient at all, so NO model is called on this path under ANY
# configuration — the narrative's own closing line already says so. It is therefore stamped
# SYSTEM/'engine', not AI: stamping AI manufactured evidence of a model decision that cannot occur.
# What the stamp must still carry is the governed capability, so this SYSTEM event is not anonymous
# and remains joinable to the AI_GOVERNANCE record; that is asserted by NAME.
drafted_ev = [e for e in ev1 if e["eventType"] == "ICR_COMMENTARY_DRAFTED"]
check("the advisory narrative draft is on the trail at all", len(drafted_ev) >= 1, str(types1))
check("the advisory narrative is stamped SYSTEM/'engine' — never AI, because no model is called",
      all(e["actorType"] == "SYSTEM" and e.get("actor") == "engine" for e in drafted_ev),
      str([(e.get("actor"), e["actorType"]) for e in drafted_ev]))
check("the narrative draft names its governed capability 'icr-country-commentary', modelCall false",
      all((e.get("detail") or {}).get("capability") == "icr-country-commentary"
          and (e.get("detail") or {}).get("modelCall") is False for e in drafted_ev),
      str([(e.get("detail") or {}) for e in drafted_ev][:1]))
check("the narrative confirmation is stamped HUMAN",
      any(e["eventType"] == "ICR_COMMENTARY_CONFIRMED" and e["actorType"] == "HUMAN" for e in ev1),
      str(types1))
check("the proposal and the sanction are both stamped HUMAN",
      all(any(e["eventType"] == t and e["actorType"] == "HUMAN" for e in ev1)
          for t in ("ICR_RENEWAL_PROPOSED", "ICR_RENEWAL_DECIDED")), str(types1))
check("one ICR_FI_RENEWAL_APPROVED event per renewed FI on the clean review",
      types1.count("ICR_FI_RENEWAL_APPROVED") == len(SG_FIS), str(types1))

ev2 = audit_for(R2)
types2 = [e["eventType"] for e in ev2]
check("the partial run's trail names each FI outcome exactly once",
      types2.count("ICR_FI_RENEWAL_APPROVED") == 2
      and types2.count("ICR_FI_RENEWAL_DECLINED") == 1
      and types2.count("ICR_FI_RENEWAL_BLOCKED") == 2, str(types2))
blocked_events = [e for e in ev2 if e["eventType"] == "ICR_FI_RENEWAL_BLOCKED"]
rating_block = next((e for e in blocked_events if FI_R["cpRef"] in e["summary"]), None)
frozen_block = next((e for e in blocked_events if FI_F["cpRef"] in e["summary"]), None)
check("the rating BLOCKED event names its institution and its reason",
      rating_block is not None and "confirm" in rating_block["summary"],
      str(rating_block and rating_block["summary"]))
check("the frozen-line BLOCKED event names its institution and its own distinct reason",
      frozen_block is not None and "FROZEN" in frozen_block["summary"],
      str(frozen_block and frozen_block["summary"]))
decided_event = next(e for e in ev2 if e["eventType"] == "ICR_RENEWAL_DECIDED")
check("the sanction event states the PARTIAL outcome and the per-FI counts",
      "BLOCKED" in decided_event["summary"] and "PARTIAL" in decided_event["summary"],
      decided_event["summary"])
# The point of this check is that no ICR_* event is an ANONYMOUS act — every one of them is either
# a named human or a machine act whose governed capability is on the record. Correcting the
# narrative draft from AI to SYSTEM does not weaken that: a SYSTEM event is allowed here ONLY if it
# names the capability it ran under, which is strictly more than "actorType in (HUMAN, AI)" asked of
# an AI-stamped event before. An anonymous SYSTEM event — no capability on its detail — still fails.
icr_ev = [e for e in ev1 + ev2 if e["eventType"].startswith("ICR_")]
check("every ICR_* audit event is a named human, or a machine act that names its capability",
      len(icr_ev) >= 1
      and all((e["actorType"] == "HUMAN" and bool(e.get("actor")))
              or (e["actorType"] == "SYSTEM" and bool((e.get("detail") or {}).get("capability")))
              for e in icr_ev),
      str({e["eventType"]: (e["actorType"], (e.get("detail") or {}).get("capability"))
           for e in icr_ev}))
check("no ICR_* audit event claims AI — nothing on this path calls a model",
      not any(e["actorType"] == "AI" for e in icr_ev),
      str({e["eventType"]: e["actorType"] for e in icr_ev if e["actorType"] == "AI"}))


print(f"\n== ICR country review: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
