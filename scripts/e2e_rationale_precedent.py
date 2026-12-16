#!/usr/bin/env python3
"""
Historical-rationale retrieval + advisory precedent synthesis — e2e (Round 2, unit C).

Precedent retrieval is DETERMINISTIC decision support over decision history: for a deal being
decided it returns the decided deals that are comparable on attributes the platform already holds,
quotes their recorded rationale VERBATIM with a citation a reader can follow, and publishes the
selection rule in the response itself. There is no semantic similarity anywhere in it -- the
platform holds no full-text index and no vector store -- and nothing in the code, the response or
this suite may imply one.

What this suite proves:

  A. FIXTURE + SUBJECT VIEW -- the subject's comparable attributes are echoed, and the subject's
     OWN obligor's other applications are listed as excluded. (Round-2 verifier finding 1: the own-
     obligor set was Set.of(reference) -- only the subject deal -- so the subject's borrower's other
     decided deals came back as independent precedent and drove the sufficiency verdict off that one
     borrower's own history.)

  B. A NEGATIVE CONTROL FOR EVERY PUBLISHED CRITERION. (Round-2 verifier finding 2: two of the nine
     published criteria had NO negative control -- deleting both filters left the suite 80/0, because
     every fixture row shared one currency and one grade band.) The fixture therefore contains, for
     EACH published criterion, a decided deal that criterion -- AND ONLY that criterion -- excludes,
     and the assertion is `failedCriteria == [criterion]`, an exact list equality.

     Exact equality is the point. `criterion in failedCriteria` would pass on the fixed code AND on
     code with the filter deleted whenever any other filter also happened to exclude the row, which
     is how an assertion comes to certify the defect it was written to catch. A single-criterion
     exclusion is the only shape that fails when the filter is removed.

  C. THE MATCH DIRECTION -- the comparable deals ARE returned, with every criterion the evaluation
     actually passed listed as matched, each quote byte-identical to the rationale that was
     submitted at decide time, and each citation path actually resolving to the row it cites.
     Provenance needs an assertion per branch: B proves nothing is over-admitted, C proves nothing is
     under-admitted. BOTH rationale columns are exercised -- the decision's own rationale AND a
     COMMITTEE VOTE's, including the combination the feature exists for: a decision with no recorded
     rationale of its own whose committee vote carries one is a citable precedent.

     The declared order is asserted against a fixture that DECIDES OUT OF CREATION ORDER. With the
     peers decided in id order, decidedAt-desc and id-desc are the same list and the order assertion
     passes with the sort deleted -- a declared sort nothing can falsify is a literal the service
     pinned to itself.

  C2. THE PUBLISHED RULE IS THE RULE APPLIED. FACILITY_TYPE_MISMATCH tells the reader that candidates
     are matched on the canonical facility-type vocabulary so an alias meets its canonical form.
     (Round-2 verifier BLOCKER: the comparison was a bare trim+uppercase string equality, so the
     response made a false claim about its own selection machinery AND silently refused a legitimate
     comparable -- an `LC` deal against a `LETTER_OF_CREDIT` subject. Both directions were wrong: the
     claim over-stated and the behaviour under-matched.) The fixture therefore carries an
     alias-authored subject, a canonical-authored peer that MUST be returned, and a DIFFERENT alias
     whose canonical form differs and which must still be excluded by exactly that criterion -- so
     neither the over-claim nor an over-collapse can pass. The assertion ties the claim to the
     behaviour: if the rule text names canonical matching, the alias peer must be in the set, and if
     it stops naming it, the alias peer must not be.

  D. HONEST THINNESS -- all four sufficiency buckets, driven by a second subject whose comparable
     set GROWS from 0 to 1 to 2 as peers are decided: NO_COMPARABLE_PRECEDENT (and a synthesis over
     nothing is refused 409), SINGLE_COMPARABLE, THIN, and ADEQUATE on the main subject. One
     comparable is reported as one; no criterion is relaxed to make a set look fuller.

  E. THE ADVISORY SYNTHESIS -- its own entity, advisory=true, DRAFT; the body QUOTES each precedent
     verbatim rather than summarising it into a new claim; the event is stamped by the branch that
     actually ran (SYSTEM/'engine', modelCall false, capability named -- on the shipped provider
     'none' no model is called, and an AI stamp would be evidence of a model decision that never
     happened); and a DIFFERENT named human confirms it (403 on self-review).

  F. THE AUTHORITATIVE FIGURES ARE UNTOUCHED -- the subject's rating / capital / pricing are
     byte-identical across retrieval, synthesis and confirmation, AND so is every field of the
     precedent decisions themselves. Retrieval reads history; it must not rewrite it. It also writes
     NO audit event at all, which is asserted by event count, not by inspection.

Run against a live stack on the gateway (:8080). Additive -- it adds no master record. Every fixture
obligor carries a PER-RUN STAMP, and the fixture's SECTOR values are per-run too, so the comparable
set for each subject is exactly this run's rows and the matched counts can be asserted exactly rather
than as lower bounds.

ONE shared-config change, for the committee-vote column: the shipped DOA_MATRIX flags no tier as a
committee tier. Since the committee-class invariant (P0-3a) a CREDIT_COMMITTEE / BOARD_COMMITTEE route
is a committee whatever the pack says, so the committee fixture would convene without it -- but the
fixture still authors a committee-flagged DOA_MATRIX (the same maker-checker path e2e_decisioning
uses), pinning quorum 2 explicitly, casts the votes, and restores the original payload in a `finally`
-- and asserts the restoration. The window is opened AFTER every other fixture deal is already decided
and closed before the first assertion, so no other deal in this suite is routed while it is live. A
control whose attributes land it on a committee-class tier (the distressed GRADE control, the
AE-CBUAE control) is decided by two distinct members (see record_decision).

MAJORS U5 additions: an ALIAS-authored candidate is retrieved for a CANONICAL-authored subject (the
candidate side of the vocabulary match), and a committee peer whose BOTH voters recorded rationale
quotes each vote with a citation naming ITS OWN workflow-service workflow_approvals#<id>.
"""
import copy

from doa_governed import COMMITTEE_CLASS, governed, routing_keys  # DoaMatrixValidator's form (P0-3a)
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Per-run stamp. The SECTOR is stamped as well as the obligor: sector is one of the published
# criteria, so a run-unique sector makes every other suite's decided deal a SECTOR_MISMATCH and the
# comparable set exactly this run's fixture -- which is what lets `matched` be asserted as an exact
# number instead of ">= n". A shared sector has broken count assertions in this regression before.
STAMP = str(int(time.time()))[-6:]
SECTOR_MAIN = f"PRCMAIN{STAMP}"      # the main subject and its comparable peers / controls
SECTOR_THIN = f"PRCTHIN{STAMP}"      # the second subject, used to walk the sufficiency buckets
SECTOR_OTHER = f"PRCOTHR{STAMP}"     # the SECTOR_MISMATCH control's own sector
SECTOR_ALIAS = f"PRCALIA{STAMP}"     # the alias-vs-canonical facility-type subject and its peers
SECTOR_CMTE = f"PRCCMTE{STAMP}"      # the committee-decided subject and its committee-voted peer
SECTOR_CMTE2 = f"PRCCMT2{STAMP}"     # a committee peer whose BOTH voters recorded rationale
SECTOR_ALIAS2 = f"PRCALI2{STAMP}"    # a canonical-authored subject and its ALIAS-authored candidate

BASE_AMOUNT = 120_000_000.0          # inside the CREDIT_OFFICER band of the seeded DOA_MATRIX
DECIDER = "credit.officer.bot"       # seeded with CREDIT_OFFICER + CREDIT_COMMITTEE + BOARD_COMMITTEE
ROUTER = "credit.ops"

# The eleven published selection criteria, in the order the service publishes them. Asserted as a
# set, so a criterion added or dropped without a negative control fails here first.
CRITERIA = [
    "NOT_DECIDED", "SUPERSEDED_DECISION", "SAME_OBLIGOR", "NO_RECORDED_RATIONALE",
    "JURISDICTION_MISMATCH", "SEGMENT_MISMATCH", "SECTOR_MISMATCH", "FACILITY_TYPE_MISMATCH",
    "CURRENCY_MISMATCH", "GRADE_BAND_MISMATCH", "EXPOSURE_BAND_MISMATCH",
]


def call(method, path, body=None, actor="rm.user"):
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


# ============================================================ 0. FIXTURES
# Every fixture deal is built HERE, before the first assertion, so nothing a later section
# snapshots is invalidated by a deal booked underneath it.
print(f"\n== 0. Fixtures (stamp {STAMP}) ==")


def cell(v):
    return {"value": v, "sourceDocument": "prec.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def period(label, ccy, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": ccy, "lines": {
        "REVENUE": cell(rev), "COGS": cell(cogs), "OPERATING_EXPENSES": cell(opex),
        "DEPRECIATION": cell(rev * 0.04), "INTEREST_EXPENSE": cell(intexp), "TAX": cell(rev * 0.025),
        "TOTAL_ASSETS": cell(ta), "CURRENT_ASSETS": cell(ca), "CASH": cell(cash),
        "CURRENT_LIABILITIES": cell(cl), "SHORT_TERM_DEBT": cell(std), "LONG_TERM_DEBT": cell(ltd),
        "CURRENT_PORTION_LTD": cell(std * 0.4), "NET_WORTH": cell(nw), "CFO": cell(cfo)}}


def healthy(ccy):
    """A solidly investment-grade manufacturer. Identical across every fixture row that is meant to
    share the subject's grade BAND -- bands are four notches wide (AAA-BBB), so a notch of drift
    from a sector- or jurisdiction-specific rating modifier stays inside the band and does not turn
    a single-criterion control into a double exclusion."""
    return [period("FY2024", ccy, 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9,
                   1.1e9, 3.0e9, 0.9e9),
            period("FY2023", ccy, 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9,
                   1.15e9, 2.7e9, 0.8e9)]


def distressed(ccy):
    """Heavily levered, cash-burning, near-zero net worth -- several notches below the healthy
    profile and comfortably out of the investment-grade band."""
    return [period("FY2024", ccy, 1.2e9, 1.25e9, 0.42e9, 0.46e9, 4.6e9, 0.52e9, 0.01e9, 2.4e9,
                   1.6e9, 2.5e9, 0.04e9, -0.35e9),
            period("FY2023", ccy, 1.5e9, 1.45e9, 0.40e9, 0.44e9, 4.8e9, 0.62e9, 0.02e9, 2.2e9,
                   1.5e9, 2.6e9, 0.18e9, -0.22e9)]


def make_deal(tag, *, sector, segment="MID_CORPORATE", facility="TERM_LOAN",
              jurisdiction="IN-RBI", country="IN", currency="INR", amount=BASE_AMOUNT,
              profile=None, counterparty=None):
    """counterparty -> application -> spread -> confirm -> rate -> confirm rating.

    confirmSpread enforces maker != checker, so the spread is authored by analyst.user and
    confirmed by credit.officer. Returns (application_reference, counterparty_reference)."""
    if counterparty is None:
        # presentationCurrency is pinned to the deal currency on purpose: it makes every fixture
        # spread single-currency and self-consistent, so no FX restatement sits between the
        # financials and the grade. A control that differs from the subject in one comparable
        # attribute must not also differ in how its figures were derived.
        st, cp = call("POST", "/counterparty/api/counterparties", {
            "legalName": f"Precedent {tag} {STAMP} Ltd", "legalForm": "PUBLIC_LTD",
            "registrationNo": f"PRC{tag}{STAMP}", "jurisdiction": jurisdiction, "segment": segment,
            "sector": sector, "country": country, "presentationCurrency": currency,
            "listedEntity": True, "regulatedFi": False,
            "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False}, actor="rm.user")
        cp = must(st, cp, f"counterparty {tag}")
    else:
        cp = counterparty
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": jurisdiction, "segment": segment,
        "facilityType": facility, "requestedAmount": amount, "currency": currency,
        "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, f"application {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": profile if profile is not None else healthy(currency)},
               actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.officer"), f"confirm spread {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    # `cro`, not `credit.officer`. This fixture deliberately VARIES requestedAmount across its
    # obligors so the EXPOSURE_BAND selection criterion has something to discriminate on, and the
    # scoring-approval policy routes the larger exposures to CREDIT_COMMITTEE authority or higher —
    # so a credit.officer confirm 403s on exactly the deals the suite needs most. The rating's
    # confirmer is immaterial to precedent retrieval (which reads CreditDecision.rationale and
    # CommitteeVote.rationale), and `cro` sits above every band this fixture can produce; the rater
    # is analyst.user, so the maker/checker split still holds.
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"),
         f"confirm rating {tag}")
    return ref, cp


def route(ref):
    """Route for approval. This is where the CreditDecision ROW (and so its id) is created."""
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor=ROUTER), f"route {ref}")


COMMITTEE_SECOND = "cro"   # the second distinct member when a control lands on a committee-class tier


def record_decision(ref, rationale, conditions=None, outcome="APPROVE", actor=DECIDER,
                    role="CREDIT_OFFICER", single_vote=False):
    """Record the decision on an ALREADY-ROUTED deal. This is where `decidedAt` is stamped.

    Split from `route` on purpose: the row id is assigned at route time and decidedAt at decide
    time, so routing a batch and then deciding it in a different order is the only way to make the
    declared decidedAt-desc ordering differ from decision-id-desc -- i.e. the only way the ordering
    assertion in section C can fail when the sort is deleted.

    COMMITTEE-AWARE (P0-3a). A control whose attributes land it on a committee-class tier (the
    distressed GRADE control routes BOARD_COMMITTEE; the AE-CBUAE control's 120M is above that pack's
    CREDIT_OFFICER band) is a COMMITTEE, so one /decide leaves it PENDING -- and an undecided row
    would fail NOT_DECIDED as well, turning a single-criterion control into a double exclusion. Such a
    deal is decided by `actor` and then a second distinct member, both casting the same body.
    `single_vote=True` casts exactly one vote (the committee sub-fixture drives its votes itself)."""
    body = {"outcome": outcome, "role": role}
    if rationale is not None:
        body["rationale"] = rationale
    if conditions:
        body["conditions"] = conditions
    if not single_vote:
        st, cur = call("GET", f"/decision/api/decisions/{ref}")
        cur = must(st, cur, f"decision {ref}")
        if cur.get("committeeMode"):
            body["role"] = cur.get("requiredAuthority")
            d = cur
            for member in [actor, COMMITTEE_SECOND]:
                if member == ROUTER:
                    continue
                st, d = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=member)
                d = must(st, d, f"committee vote {ref} ({member})")
                if d.get("status") == "DECIDED":
                    break
            return d
    st, d = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=actor)
    return must(st, d, f"decide {ref}")


def decide(ref, rationale, conditions=None, outcome="APPROVE"):
    """Route, then record the decision. Returns the decided CreditDecision row."""
    route(ref)
    return record_decision(ref, rationale, conditions, outcome)


# ---- the subject under consideration (rated, NOT decided -- it is the deal being decided) -------
SUBJECT, SUBJECT_CP = make_deal("SUBJ", sector=SECTOR_MAIN)

# ---- four comparable precedents, each a DIFFERENT obligor -------------------------------------
# Built AND ROUTED in tag order, then DECIDED OUT OF THAT ORDER. The candidate pool is assembled
# decision-id-descending (PrecedentRetrievalService sorts it that way to pick the newest row per
# application) and matched rows are appended in that iteration order, so when the rows are decided in
# ascending id order the declared DECIDED_AT_DESC_THEN_DECISION_ID_DESC sort produces the identical
# list whether or not it runs at all -- and the order assertion passes with the sort deleted. The row
# id is assigned at ROUTE time and decidedAt at DECIDE time, so routing M1..M4 in order and then
# deciding M1, M3, M4, M2 makes decidedAt-desc ([M2,M4,M3,M1]) differ from id-desc ([M4,M3,M2,M1]).
# Section C asserts that they really do differ before comparing the returned order against the
# independently known decide sequence.
SHARED_CONDITION = "Quarterly stock-and-book-debt statement within 30 days of quarter end"
RATIONALE = {}
MATCHES = []
MATCH_BY_TAG = {}
MATCH_ROW_ID = {}
MATCH_CONDITIONS = {}
for tag, words, conds in [
        ("M1", "Approved on the strength of 1.9x DSCR and unencumbered collateral cover of 1.5x.",
         [SHARED_CONDITION, "Net-worth covenant tested half-yearly"]),
        ("M2", "Leverage inside segment norms; promoter track record over three cycles supports the tenor.",
         [SHARED_CONDITION]),
        ("M3", "Cash conversion is the binding constraint; approved with a shorter review interval.", None),
        ("M4", "Capex is contracted and the offtake is tied; approved at the recommended rate.", None)]:
    r, _ = make_deal(tag, sector=SECTOR_MAIN)
    RATIONALE[tag] = words
    MATCH_CONDITIONS[tag] = conds
    MATCH_BY_TAG[tag] = r
    MATCHES.append(r)
    MATCH_ROW_ID[tag] = route(r)["id"]          # the row id is minted here, in tag order

DECIDE_ORDER = ["M1", "M3", "M4", "M2"]         # NOT route order -- see the comment above
for tag in DECIDE_ORDER:
    record_decision(MATCH_BY_TAG[tag], RATIONALE[tag], MATCH_CONDITIONS[tag])

# ---- one negative control per published criterion ------------------------------------------
CONTROL = {}

# SAME_OBLIGOR: a SECOND decided application for the SUBJECT'S OWN obligor. Verifier finding 1 --
# this is the row that came back as independent precedent.
sib, _ = make_deal("SIB", sector=SECTOR_MAIN, counterparty=SUBJECT_CP)
decide(sib, "Sibling facility approved for the same borrower on the same financials.")
CONTROL["SAME_OBLIGOR"] = sib

# NOT_DECIDED and SUPERSEDED_DECISION come from ONE application: decided, then re-routed. The newer
# row is the latest but carries no outcome (NOT_DECIDED only); the older row has an outcome but is no
# longer the decision of record (SUPERSEDED_DECISION only). One deal, two clean single-criterion
# controls, and the only way to produce a superseded row at all.
rerouted, _ = make_deal("RERT", sector=SECTOR_MAIN)
superseded_decision = decide(rerouted, "First pass approved; re-routed after the structure changed.")
reroute_row = must(*call("POST", f"/decision/api/decisions/{rerouted}/route", actor=ROUTER),
                   "re-route")
CONTROL["SUPERSEDED_DECISION"] = rerouted
CONTROL["NOT_DECIDED"] = rerouted

# NO_RECORDED_RATIONALE: decided with no rationale and no committee vote -- nothing to quote, so
# nothing to cite. APPROVE (not CONDITIONAL_APPROVE, which requires a condition).
norat, _ = make_deal("NORA", sector=SECTOR_MAIN)
decide(norat, None)
CONTROL["NO_RECORDED_RATIONALE"] = norat

# The attribute controls: each differs from the subject in EXACTLY ONE comparable attribute.
seg, _ = make_deal("SEGM", sector=SECTOR_MAIN, segment="LARGE_CORPORATE")
decide(seg, "Large-corporate facility approved on the same financial profile.")
CONTROL["SEGMENT_MISMATCH"] = seg

sec, _ = make_deal("SECT", sector=SECTOR_OTHER)
decide(sec, "Approved in a different sector on the same financial profile.")
CONTROL["SECTOR_MISMATCH"] = sec

fac, _ = make_deal("FACT", sector=SECTOR_MAIN, facility="REVOLVING_CREDIT")
decide(fac, "Revolving facility approved on the same financial profile.")
CONTROL["FACILITY_TYPE_MISMATCH"] = fac

# Same NUMERIC amount, so the size window still passes and currency is the only thing that excludes
# it -- which is also the reason the currency filter exists: amounts across currencies are not
# comparable, so the band derived from them is not either.
cur, _ = make_deal("CURR", sector=SECTOR_MAIN, currency="USD", profile=healthy("USD"))
decide(cur, "Dollar facility approved on the same financial profile.")
CONTROL["CURRENCY_MISMATCH"] = cur

jur, _ = make_deal("JURI", sector=SECTOR_MAIN, jurisdiction="AE-CBUAE", country="AE")
decide(jur, "Approved under a different jurisdiction's rule packs on the same financial profile.")
CONTROL["JURISDICTION_MISMATCH"] = jur

grd, _ = make_deal("GRAD", sector=SECTOR_MAIN, profile=distressed("INR"))
decide(grd, "Approved with tightened controls despite the weak financial profile.")
CONTROL["GRADE_BAND_MISMATCH"] = grd

exp, _ = make_deal("EXPO", sector=SECTOR_MAIN, amount=BASE_AMOUNT / 5.0)
decide(exp, "Small facility approved on the same financial profile.")
CONTROL["EXPOSURE_BAND_MISMATCH"] = exp

# ---- the second subject and its two peers, used to walk every sufficiency bucket ----------------
# All three are BUILT here. Only the DECISIONS are taken in section D, one at a time: a rated deal
# that has never been routed has no decision record at all, so it is not a retrieval candidate, and
# the comparable set growing 0 -> 1 -> 2 as each peer is decided is the assertion that section makes.
THIN_SUBJECT, _ = make_deal("THIN", sector=SECTOR_THIN)
THIN_PEER_1, _ = make_deal("TP1", sector=SECTOR_THIN)
THIN_PEER_2, _ = make_deal("TP2", sector=SECTOR_THIN)

# ---- an UNRATED application: no grade, so no grade band, so no comparison on one of the published
# criteria. Retrieval must refuse rather than quietly select on ten criteria instead of eleven.
st, _cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Precedent UNRATED {STAMP} Ltd", "legalForm": "PUBLIC_LTD",
    "registrationNo": f"PRCUNR{STAMP}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "sector": SECTOR_MAIN, "country": "IN", "presentationCurrency": "INR", "listedEntity": True,
    "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
    "complexOwnership": False}, actor="rm.user")
_cp = must(st, _cp, "counterparty UNRATED")
st, _app = call("POST", "/origination/api/applications", {
    "counterpartyId": _cp["id"], "counterpartyRef": _cp["reference"],
    "counterpartyName": _cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "facilityType": "TERM_LOAN", "requestedAmount": BASE_AMOUNT, "currency": "INR",
    "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
    "collateralValue": BASE_AMOUNT * 1.5, "secured": True}, actor="rm.user")
UNRATED = must(st, _app, "application UNRATED")["reference"]

# ---- the ALIAS / CANONICAL facility-type sub-fixture (round-2 verifier BLOCKER) ------------------
# The vocabulary is READ from config, never hardcoded here: the published rule names the canonical
# vocabulary as the thing the comparison is made on, so the assertion has to be made against whatever
# that vocabulary actually declares. Two alias pairs with DIFFERENT canonical targets are needed --
# one to prove an alias meets its canonical form, the other to prove that collapsing aliases did not
# turn into "everything matches".
st, _reg = call("GET", "/config/api/facility-types")
_reg = must(st, _reg, "published facility-type vocabulary")
VOCAB_CANONICAL = [e["code"] for e in (_reg.get("canonical") or [])]
VOCAB_ALIASES = {e["code"]: e["canonicalCode"] for e in (_reg.get("aliases") or [])}
ALIAS_PAIRS = [(a, c) for a, c in sorted(VOCAB_ALIASES.items()) if c in VOCAB_CANONICAL]
DISTINCT_PAIRS = []
for pair in ALIAS_PAIRS:
    if all(pair[1] != seen[1] for seen in DISTINCT_PAIRS):
        DISTINCT_PAIRS.append(pair)

ALIAS_SUBJECT = ALIAS_PEER = ALIAS_OTHER = None
ALIAS_TYPE = ALIAS_CANONICAL = OTHER_ALIAS_TYPE = OTHER_CANONICAL = None
if len(DISTINCT_PAIRS) >= 2:
    (ALIAS_TYPE, ALIAS_CANONICAL), (OTHER_ALIAS_TYPE, OTHER_CANONICAL) = DISTINCT_PAIRS[:2]
    # Subject authored with the ALIAS, peer authored with its CANONICAL form. That is the exact
    # failure the verifier described, and the direction that makes the subject view's
    # facilityTypeCanonical observable.
    ALIAS_SUBJECT, _ = make_deal("ALSB", sector=SECTOR_ALIAS, facility=ALIAS_TYPE)
    ALIAS_PEER, _ = make_deal("ALPR", sector=SECTOR_ALIAS, facility=ALIAS_CANONICAL)
    decide(ALIAS_PEER, "Alias-authored subject's canonical twin: approved on coverage.")
    # A DIFFERENT alias, whose canonical form differs. Canonicalisation must not join these.
    ALIAS_OTHER, _ = make_deal("ALOT", sector=SECTOR_ALIAS, facility=OTHER_ALIAS_TYPE)
    decide(ALIAS_OTHER, "Another product entirely: approved on the same financial profile.")
    print(f"    facility vocabulary: {ALIAS_TYPE}->{ALIAS_CANONICAL} (must match), "
          f"{OTHER_ALIAS_TYPE}->{OTHER_CANONICAL} (must not)")

# ---- the REVERSE direction (MAJORS U5): an ALIAS-authored CANDIDATE meets a CANONICAL subject -------
# The pair above proves the subject side is canonicalised. This proves the CANDIDATE side is too: the
# decided row is authored with the alias form, the subject with its canonical form. Its own sector, so
# the alias subject's matched == 1 above is unaffected.
ALIAS2_SUBJECT = ALIAS2_PEER = None
if ALIAS_TYPE is not None:
    ALIAS2_SUBJECT, _ = make_deal("AL2S", sector=SECTOR_ALIAS2, facility=ALIAS_CANONICAL)
    ALIAS2_PEER, _ = make_deal("AL2P", sector=SECTOR_ALIAS2, facility=ALIAS_TYPE)
    decide(ALIAS2_PEER, "Alias-authored candidate: approved on the same financial profile.")

# ---- the COMMITTEE-VOTE sub-fixture --------------------------------------------------------------
# The second rationale column. A CommitteeVote row exists only on a committee-flagged tier, and the
# shipped DOA_MATRIX flags none, so the pack is authored (maker-checker, dual sign-off) for the
# duration of this block and restored in the `finally`. Both the CREDIT_COMMITTEE and the
# BOARD_COMMITTEE tiers are flagged: a deviation (below-hurdle RAROC, a rating override) escalates one
# level, so the tier a large healthy deal lands in is not knowable from the amount alone, and a
# fixture that guessed wrong would silently produce a single-approver decision and a vacuously green
# committee section.
st, _doa = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
_doa = must(st, _doa, "current DOA_MATRIX")
DOA_CODE = _doa["code"]
DOA_ORIGINAL = copy.deepcopy(_doa["payload"])
_levels = {str(lv.get("authority")): lv for lv in DOA_ORIGINAL.get("levels") or []}
_co_max = (_levels.get("CREDIT_OFFICER") or {}).get("max_amount") or 250_000_000.0
_cc_max = (_levels.get("CREDIT_COMMITTEE") or {}).get("max_amount") or 1_000_000_000.0
COMMITTEE_AMOUNT = (float(_co_max) + float(_cc_max)) / 2.0      # inside the CREDIT_COMMITTEE band
COMMITTEE_RATIONALE = ("Committee concurred: the offtake is contracted and the promoter infusion is "
                       "escrowed; approved on that basis.")
VOTER_1 = "cro"                     # holds CREDIT_COMMITTEE + BOARD_COMMITTEE
VOTER_2 = "credit.officer.bot"      # ditto -- a DISTINCT named human, so quorum 2 is reachable


def author_doa(payload, label, fatal=True):
    """Author + dual-sign a DOA_MATRIX version (the same maker-checker path e2e_decisioning uses).

    `fatal=False` for the RESTORE: a hard exit there would leave a committee tier flagged for every
    suite after this one with nothing but a stack trace to say so. Non-fatal, the restoration check
    in section C3 reports it as a named failing assertion instead."""
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": DOA_CODE,
                      "payload": payload}, actor="pack.author.alice")
    if not fatal and st != 200:
        print(f"  ERROR {label}: HTTP {st} {draft}")
        return None
    draft = must(st, draft, label)
    call("POST", f"/config/api/rulepacks/{draft['id']}/signoff?control=policy", actor="policy.betty")
    st, signed = call("POST", f"/config/api/rulepacks/{draft['id']}/signoff?control=model-risk",
                      actor="modelrisk.carol")
    if not fatal and st != 200:
        print(f"  ERROR {label}: sign-off HTTP {st} {signed}")
        return None
    return must(st, signed, f"sign {label}")


CMTE_SUBJECT, _ = make_deal("CMTS", sector=SECTOR_CMTE, amount=COMMITTEE_AMOUNT)
CMTE_PEER, _ = make_deal("CMTP", sector=SECTOR_CMTE, amount=COMMITTEE_AMOUNT)
CMTE_ROUTED = None
CMTE_VOTE_ROW = None
# The both-voters-rationale committee pair, in its OWN sector so CMTE_SUBJECT's set stays exactly one.
CMTE2_SUBJECT, _ = make_deal("CM2S", sector=SECTOR_CMTE2, amount=COMMITTEE_AMOUNT)
CMTE2_PEER, _ = make_deal("CM2P", sector=SECTOR_CMTE2, amount=COMMITTEE_AMOUNT)
CMTE2_ROUTED = None
CMTE2_RATIONALE = {
    VOTER_1: "First member: the contracted offtake carries the debt service through the ramp-up.",
    VOTER_2: "Second member: the escrowed promoter infusion covers the construction overrun case.",
}
try:
    _committee_payload = governed(DOA_ORIGINAL)
    for _lv in _committee_payload.get("levels") or []:
        if str(_lv.get("authority")) in ("CREDIT_COMMITTEE", "BOARD_COMMITTEE"):
            _lv["committee"] = True
            _lv["quorum"] = 2
    author_doa(_committee_payload, "author committee DOA_MATRIX")
    CMTE_ROUTED = route(CMTE_PEER)
    # Vote 1 CARRIES the rationale; vote 2 meets quorum with NONE. On quorum the decision copies the
    # LAST voter's rationale, so the finalised decision row has no rationale of its own while a vote
    # does -- the one combination the feature exists for and the one nothing used to exercise.
    record_decision(CMTE_PEER, COMMITTEE_RATIONALE, actor=VOTER_1, role="CREDIT_COMMITTEE", single_vote=True)
    st, _votes_now = call("GET", f"/decision/api/decisions/{CMTE_PEER}/votes")
    _votes_now = _votes_now if isinstance(_votes_now, list) else []
    CMTE_VOTE_ROW = next((v for v in _votes_now if v.get("rationale") == COMMITTEE_RATIONALE), None)
    record_decision(CMTE_PEER, None, actor=VOTER_2, role="CREDIT_COMMITTEE", single_vote=True)
    # BOTH voters carry rationale (MAJORS U5): every vote is quoted, and each quote must cite ITS OWN
    # engine row -- a citation that named the first vote's row for the second vote's words would
    # point a reader at the wrong human's reasoning.
    CMTE2_ROUTED = route(CMTE2_PEER)
    record_decision(CMTE2_PEER, CMTE2_RATIONALE[VOTER_1], actor=VOTER_1, role="CREDIT_COMMITTEE",
                    single_vote=True)
    record_decision(CMTE2_PEER, CMTE2_RATIONALE[VOTER_2], actor=VOTER_2, role="CREDIT_COMMITTEE",
                    single_vote=True)
finally:
    # Since P0-3a a v1-shaped DOA_MATRIX cannot be authored (400), so the seeded pack is restored in the
    # validator's form: same tiers, the committee-class tiers declaring the quorum 2 the credit-decision
    # invariant already enforces, the jurisdiction-default currency routing already converts into.
    author_doa(governed(DOA_ORIGINAL), "restore seeded DOA_MATRIX", fatal=False)

print(f"  fixtures ready: subject {SUBJECT}, {len(MATCHES)} comparable, "
      f"{len(set(CONTROL.values()))} control deal(s), thin subject {THIN_SUBJECT}, "
      f"alias subject {ALIAS_SUBJECT}, committee subject {CMTE_SUBJECT}")


def retrieve(ref, actor="credit.officer"):
    st, s = call("GET", f"/decision/api/rationale/applications/{ref}/precedents", actor=actor)
    return must(st, s, f"retrieve {ref}")


def verdicts(subject_ref, candidate_ref):
    st, v = call("GET", f"/decision/api/rationale/applications/{subject_ref}"
                        f"/precedents/candidates/{candidate_ref}")
    return must(st, v, f"verdicts {candidate_ref}")


def risk_snapshot(ref):
    st, r = call("GET", f"/risk/api/risk/{ref}")
    r = must(st, r, f"risk {ref}")
    return json.dumps({"rating": r.get("rating"), "capital": r.get("capital"),
                       "pricing": r.get("pricing")}, sort_keys=True)


def decision_snapshot(ref):
    st, h = call("GET", f"/decision/api/decisions/{ref}/history")
    h = must(st, h, f"history {ref}")
    return json.dumps(h, sort_keys=True)


def audit_events(subject_id, subject_type="Application"):
    st, a = call("GET", f"/decision/api/audit/subject?type={subject_type}&id={subject_id}")
    return a if isinstance(a, list) else []


# ============================================================ A. subject view + published rule
print("\n== A. Subject view and the published selection rule ==")

risk_before = risk_snapshot(SUBJECT)
m1_before = decision_snapshot(MATCHES[0])
audit_events_at_start = audit_events(SUBJECT)

s = retrieve(SUBJECT)
subj = s["subject"]

check("subject echoes the comparable attributes the criteria were compared against",
      subj["segment"] == "MID_CORPORATE" and subj["sector"] == SECTOR_MAIN
      and subj["facilityType"] == "TERM_LOAN" and subj["jurisdiction"] == "IN-RBI"
      and subj["currency"] == "INR" and abs(subj["requestedAmount"] - BASE_AMOUNT) < 0.01,
      json.dumps({k: subj[k] for k in
                  ("segment", "sector", "facilityType", "jurisdiction", "currency")}))

# The facility-type criterion's own machinery, stated in the response. `facilityTypeMatchBasis` is
# the honest half of the published "matched on the canonical vocabulary" claim: the resolver reports
# the LITERAL_THEN_CANONICAL rule even when config-service could not be reached and resolution has
# degraded to literal-only, so the rule text alone cannot tell a reader which comparison ran.
check("the subject states which facility-type comparison actually ran, not just the rule's name",
      subj["facilityTypeMatchBasis"] == "CANONICAL_VOCABULARY",
      f"basis={subj.get('facilityTypeMatchBasis')} "
      f"(LITERAL_ONLY means decision-service could not read the published vocabulary)")
# Independent corroboration from the resolver itself, not from the payload that is under test: a
# consumer merely DEFAULTING to the rule reports loaded=false with zero counts.
st, vocab_cache = call("GET", "/decision/api/facility-types/cache")
vocab_cache = must(st, vocab_cache, "decision-service facility-type resolver status")
check("decision-service really holds the published vocabulary (not the literal-only default)",
      vocab_cache.get("loaded") is True and (vocab_cache.get("aliasCount") or 0) >= 1
      and (vocab_cache.get("canonicalCount") or 0) >= 1,
      json.dumps(vocab_cache))
check("TERM_LOAN is canonical, so no alias is claimed to have been resolved for this subject",
      subj["facilityTypeCanonical"] is None, str(subj.get("facilityTypeCanonical")))

check("subject's grade band is stated with the grade it was derived from",
      subj["finalGrade"] and subj["gradeBand"] in
      ("INVESTMENT_GRADE", "SUB_INVESTMENT_GRADE", "IMPAIRED"),
      f"{subj.get('finalGrade')} -> {subj.get('gradeBand')}")

check("exposure window is published, not left to be inferred",
      abs(subj["exposureFloor"] - BASE_AMOUNT / 2.0) < 0.01
      and abs(subj["exposureCeiling"] - BASE_AMOUNT * 2.0) < 0.01,
      f"{subj.get('exposureFloor')}..{subj.get('exposureCeiling')}")

# VERIFIER FINDING 1. The own-obligor set was Set.of(reference) -- the subject deal alone -- so the
# subject's borrower's OTHER decided deals were returned as independent precedent. The set must be
# every application of this client, which is what ClientPlanningTemplateService resolves.
own = [r.upper() for r in subj["ownApplicationReferences"]]
check("own-obligor set covers EVERY application of the subject's client, not just the subject deal",
      SUBJECT.upper() in own and sib.upper() in own and subj["ownApplicationCount"] >= 2,
      f"count={subj.get('ownApplicationCount')} own={own}")
check("own-obligor set does not reach beyond this client",
      all(r in (SUBJECT.upper(), sib.upper()) for r in own) and len(own) >= 1,
      f"own={own}")

rule = s["selectionRule"]
check("every published criterion appears in the response's own selection rule",
      [c["criterion"] for c in rule] == CRITERIA,
      str([c["criterion"] for c in rule]))
check("each published criterion states its rule and the subject value it compared against",
      len(rule) >= 1 and all(c["rule"] and len(c["rule"]) > 20 and c["subjectValue"] for c in rule),
      # The detail must be able to NAME every way the assertion above can fail, including the
      # length bar — it could only report a MISSING rule, so a rule that was present but too terse
      # failed with an empty detail and had to be hunted by hand. A failure message that cannot
      # name the failing item is a defect in the suite.
      str([(c["criterion"], len(c.get("rule") or ""), c.get("subjectValue")) for c in rule
           if not c.get("rule") or len(c.get("rule") or "") <= 20 or not c.get("subjectValue")]
          or f"selectionRule had {len(rule)} entries"))

check("selection is declared deterministic and as a sort, not a relevance rank",
      s["selectionMethod"] == "DETERMINISTIC_ATTRIBUTE_MATCH"
      and s["ordering"].startswith("DECIDED_AT_DESC")
      and isinstance(s["selectionBasis"], str) and len(s["selectionBasis"]) > 80,
      f"{s.get('selectionMethod')} / {s.get('ordering')}")
check("retrieval declares itself decision support, not a decision",
      s["decisionSupportOnly"] is True and isinstance(s["governanceNote"], str)
      and len(s["governanceNote"]) > 40, str(s.get("decisionSupportOnly")))

# No field anywhere in the payload may imply a similarity / relevance score: the platform has no
# full-text index and no vector store, so a score would be a claim the machinery cannot support.
# Asserted structurally (any such key fails) rather than by pinning the wording of the disclaimer.
# Scans the payload's FIELD NAMES, not its prose. The service's own selectionBasis and
# governanceNote say in words that "no semantic search, no embedding and no vector retrieval is
# performed" — a denial, and the strongest statement in the response — and a substring scan over
# serialised values flagged that denial as the violation. A field CALLED similarityScore is the
# defect; a sentence saying there is no embedding is the fix.
def _keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield str(k).lower()
            yield from _keys(v)
    elif isinstance(o, list):
        for v in o:
            yield from _keys(v)

BANNED_WORDS = ("similarity", "relevance", "semantic", "embedding", "vector", "cosine", "score")


def banned_keys(payload):
    return sorted(k for k in set(_keys(payload)) if any(w in k for w in BANNED_WORDS))


def check_no_scoring(label, payload):
    """Guarded, with a positive control, over EVERY surface this feature publishes.

    `not banned` is the `all([])` shape in set-comprehension clothing: break the traversal (drop the
    `yield from` recursion, hand it the wrong object) and the scan yields nothing, `banned` is empty,
    and the headline assertion of this whole feature passes for ever. So the key count is floored
    here AND the predicate is separately proved able to see a violation it is handed deliberately.

    The old `and k != "modelscore"` exemption is gone. Nothing in either payload carries that name --
    it occurs only in risk-service DTOs -- so the exemption pre-authorised one of the exact names the
    scan exists to forbid, in the one assertion that is the feature's headline claim."""
    found = banned_keys(payload)
    keys = set(_keys(payload))
    check(f"no field implies similarity / relevance scoring ({label})",
          len(keys) > 10 and not found, f"keys={len(keys)} found={found}")


check_no_scoring("precedent set", s)
# The positive control. A scanner that cannot see a planted key is not a scanner, and a scan that has
# never been shown one is indistinguishable from a scan over nothing.
_planted = {"criterion": "x", "nested": [{"similarityScore": 0.9}]}
check("the scan can see a forbidden field when one is planted, and flags nothing when none is",
      banned_keys(_planted) == ["similarityscore"] and banned_keys({"criterion": "x"}) == [],
      f"planted={banned_keys(_planted)} clean={banned_keys({'criterion': 'x'})}")

# An unrated subject has no grade band, so one of the eleven published criteria cannot be evaluated.
# Selecting on ten and reporting it as the published set would be the silent widening this feature
# exists to avoid, so retrieval refuses.
st, unrated = call("GET", f"/decision/api/rationale/applications/{UNRATED}/precedents")
check("an unrated subject is refused (409), not selected on a quietly narrower criteria set",
      st == 409, f"HTTP {st} {unrated}")
st, unknown = call("GET", "/decision/api/rationale/applications/APP-NO-SUCH-REF-0001/precedents")
check("an unknown subject application is a 404", st == 404, f"HTTP {st} {unknown}")
st, never = call("GET", f"/decision/api/rationale/applications/{SUBJECT}"
                        f"/precedents/candidates/{UNRATED}")
check("a candidate that was never routed is reported as having no decision record (404)",
      st == 404, f"HTTP {st} {never}")

# ============================================================ B. a negative control per criterion
print("\n== B. One negative control per published criterion (exact single-criterion exclusion) ==")


def single_criterion_control(criterion, candidate_ref, pick=None):
    """Assert that `candidate_ref` is excluded by EXACTLY `criterion` and nothing else.

    Exact list equality, not membership: a membership assertion passes on code with the filter
    deleted whenever some other filter also excludes the row, which is how an assertion comes to
    certify the defect it exists to catch. `pick` selects one of several decision rows for the
    application (used for the decided-then-re-routed deal)."""
    v = verdicts(SUBJECT, candidate_ref)
    rows = v["verdicts"]
    if pick is not None:
        rows = [r for r in rows if pick(r)]
    check(f"{criterion}: the fixture holds a row it excludes",
          len(rows) >= 1, f"no decision row matched for {candidate_ref}")
    if not rows:
        return
    row = rows[0]
    check(f"{criterion}: excluded by exactly [{criterion}] -- removing the filter would return it",
          row["failedCriteria"] == [criterion] and row["included"] is False,
          f"{candidate_ref} failed={row['failedCriteria']}")
    # The verdict must show BOTH sides of the comparison, or a reader cannot tell why.
    verdict = next((x for x in row["verdicts"] if x["criterion"] == criterion), None)
    check(f"{criterion}: the verdict names both sides of the comparison",
          verdict is not None and verdict["passed"] is False
          and verdict["subjectValue"] and verdict["candidateValue"],
          json.dumps(verdict))


# FIXTURE PRECONDITIONS, asserted before the controls so a surprise reads as a fixture problem and
# not as a filter problem. Each attribute control differs from the subject in exactly one comparable
# attribute -- but two of them (sector, jurisdiction) can in principle shift the GRADE as well, via a
# sector- or jurisdiction-specific rating modifier, and the grade-band control must shift it. The
# bands are four notches wide precisely so a notch of drift stays inside one; these checks say
# whether that held on this stack.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]


def band_of(grade):
    """Independent re-implementation of the service's band rule, so the fixture precondition is
    checked against the ladder and not against whatever the service happened to return."""
    i = LADDER.index(grade.upper()) if grade and grade.upper() in LADDER else -1
    if i < 0:
        return None
    return "INVESTMENT_GRADE" if i <= 3 else ("SUB_INVESTMENT_GRADE" if i <= 5 else "IMPAIRED")


def grade_of(ref):
    st, r = call("GET", f"/risk/api/risk/{ref}")
    r = must(st, r, f"risk {ref}")
    return (r.get("rating") or {}).get("finalGrade")


subject_band = band_of(grade_of(SUBJECT))
SAME_BAND_EXPECTED = {"sector": sec, "jurisdiction": jur, "segment": seg, "facility": fac,
                      "currency": cur, "exposure": exp, "rerouted": rerouted,
                      "no-rationale": norat, "same-obligor": sib,
                      **{f"match-{i}": r for i, r in enumerate(MATCHES, 1)}}
bands = {label: band_of(grade_of(ref)) for label, ref in SAME_BAND_EXPECTED.items()}
off_band = {label: b for label, b in bands.items() if b != subject_band}
check("precondition: the single-attribute controls share the subject's grade band",
      len(bands) >= 1 and not off_band,
      f"subject {subject_band}; off-band: {off_band}")
grd_band = band_of(grade_of(grd))
check("precondition: the distressed control really sits in a DIFFERENT grade band",
      grd_band is not None and grd_band != subject_band,
      f"distressed -> {grd_band} vs subject {subject_band}")

# The re-routed deal carries two rows: the latest one has no outcome, the older one has an outcome
# but is superseded. Each is a clean control for one criterion. The rows are selected by their own
# decision ids -- NOT by the criterion under test, which would make the selection circular and leave
# the assertion unable to fail when the filter is deleted.
single_criterion_control("NOT_DECIDED", CONTROL["NOT_DECIDED"],
                         pick=lambda r: r["decisionId"] == reroute_row["id"])
single_criterion_control("SUPERSEDED_DECISION", CONTROL["SUPERSEDED_DECISION"],
                         pick=lambda r: r["decisionId"] == superseded_decision["id"])
for crit in ("SAME_OBLIGOR", "NO_RECORDED_RATIONALE", "JURISDICTION_MISMATCH", "SEGMENT_MISMATCH",
             "SECTOR_MISMATCH", "FACILITY_TYPE_MISMATCH", "CURRENCY_MISMATCH",
             "GRADE_BAND_MISMATCH", "EXPOSURE_BAND_MISMATCH"):
    single_criterion_control(crit, CONTROL[crit])

# Each criterion must also be REPORTED as having excluded something -- a criterion published with a
# zero count on a fixture built to trip it is the "bucket asserted at count 0" pattern.
counts = {c["criterion"]: c["excludedCount"] for c in rule}
zero = [c for c in CRITERIA if counts.get(c, 0) < 1]
check("every published criterion reports at least one exclusion on this fixture",
      len(counts) >= 1 and not zero, f"criteria reporting 0 exclusions: {zero}")

# SAME_OBLIGOR's subjectValue used to render ownApplicationCount as "N own application(s) EXCLUDED",
# which is a different number from the excludedCount on the same object: the count is every
# application of the client INCLUDING the subject deal, which has no decision row in this fixture and
# so was never a candidate and never excluded. One object stating two numbers for one filter is the
# over-claim direction of this unit's own over-/under-claim pair. The discrepancy is pinned here --
# 2 applications in scope, 1 candidate row actually removed -- so a regression to the old wording,
# or a silent change of what either number means, fails.
same_obligor_view = next(c for c in rule if c["criterion"] == "SAME_OBLIGOR")
check("SAME_OBLIGOR reports applications IN SCOPE and exclusions separately, and does not conflate them",
      "in scope" in same_obligor_view["subjectValue"]
      and "excluded)" not in same_obligor_view["subjectValue"]
      and subj["ownApplicationCount"] == 2 and counts["SAME_OBLIGOR"] == 1,
      f"subjectValue={same_obligor_view['subjectValue']!r} "
      f"ownApplicationCount={subj.get('ownApplicationCount')} "
      f"excludedCount={counts.get('SAME_OBLIGOR')}")

check("the control deals are absent from the returned precedents",
      len(CONTROL) >= 1
      and all(r.upper() not in {p["applicationReference"].upper() for p in s["precedents"]}
              for r in CONTROL.values()),
      str([p["applicationReference"] for p in s["precedents"]]))
check("the exclusion report is bounded and states the true total",
      s["excludedShown"] == len(s["excluded"]) and s["excludedTotal"] >= s["excludedShown"],
      f"shown={s.get('excludedShown')} total={s.get('excludedTotal')} len={len(s['excluded'])}")

# ============================================================ C. the match direction
print("\n== C. The comparable deals ARE returned, quoted verbatim, with a followable citation ==")

returned = {p["applicationReference"].upper(): p for p in s["precedents"]}
check("every comparable fixture deal is returned",
      len(MATCHES) >= 1 and all(r.upper() in returned for r in MATCHES),
      f"returned={sorted(returned)} expected={MATCHES}")
check("the comparable set is EXACTLY this run's four peers (run-unique sector isolates it)",
      s["matched"] == len(MATCHES) and len(s["precedents"]) == len(MATCHES),
      f"matched={s.get('matched')}")
check("a returned precedent lists every criterion it satisfied",
      len(s["precedents"]) >= 1
      and all(p["matchedCriteria"] == CRITERIA for p in s["precedents"]),
      str(s["precedents"][0]["matchedCriteria"]) if s["precedents"] else "no precedents")

# ...and that list must be the EVALUATION's answer, not an echo of the enum. `matchedCriteria` used
# to be built by iterating Criterion.values() with no reference to the candidate's verdicts, so the
# assertion above compared two copies of the same constant: empty the body of evaluate() and every
# candidate becomes a precedent reporting all eleven as matched, and it still passed. Cross-checked
# here against an INDEPENDENT surface -- the per-candidate verdicts -- so the two can disagree.
for _ref in MATCHES:
    _v = verdicts(SUBJECT, _ref)
    _rows = _v["verdicts"]
    _passed = [[x["criterion"] for x in r["verdicts"] if x["passed"]] for r in _rows]
    _claimed = returned.get(_ref.upper(), {}).get("matchedCriteria")
    check(f"{_ref}: matchedCriteria is what the verdicts passed, not an echo of the enum",
          len(_rows) == 1 and _rows[0]["included"] is True and _rows[0]["failedCriteria"] == []
          and _passed[0] == CRITERIA and _claimed == _passed[0],
          f"claimed={_claimed} verdict-passed={_passed}")
    _each = _rows[0]["verdicts"] if _rows else []
    check(f"{_ref}: every verdict on a RETURNED precedent names both sides of its comparison",
          len(_each) == len(CRITERIA)
          and all(x["subjectValue"] and x["candidateValue"] for x in _each),
          str([(x["criterion"], x["subjectValue"], x["candidateValue"]) for x in _each
               if not x["subjectValue"] or not x["candidateValue"]]
              or f"{len(_each)} verdict(s)"))

# The declared `ordering` is checked against the actual order, not merely read back: a declared sort
# nothing verifies is a literal the service pinned to itself. The fixture ROUTED M1..M4 in order and
# DECIDED them M1, M3, M4, M2, so the two candidate orders genuinely differ -- asserted first, because
# an order assertion over a fixture in which they coincide passes with the sort deleted and is the
# "passes on both the fixed and the broken code" shape this programme has already paid for twice.
expected_order = [MATCH_BY_TAG[t] for t in reversed(DECIDE_ORDER)]
id_desc_order = [MATCH_BY_TAG[t] for t in
                 sorted(MATCH_BY_TAG, key=lambda t: MATCH_ROW_ID[t], reverse=True)]
check("precondition: decidedAt-desc and decision-id-desc are DIFFERENT lists on this fixture",
      expected_order != id_desc_order,
      f"decidedAt-desc={expected_order} id-desc={id_desc_order}")
check("the precedents are in the order the response declares, matched against the decide sequence",
      [p["applicationReference"] for p in s["precedents"]] == expected_order,
      f"returned={[p['applicationReference'] for p in s['precedents']]} expected={expected_order}")


def instant_key(text):
    """(whole-second prefix, nanoseconds). Instant.toString() ELIDES the fraction at a whole second
    and '.' (0x2E) sorts below 'Z' (0x5A), so a raw string sort puts `...:07Z` after `...:07.12Z`
    while chronologically it is earlier. Re-sorting the service's own strings validates the
    comparator against itself and cannot see that, so the instant is parsed on this side."""
    body = text[:-1] if text.endswith("Z") else text
    whole, _, frac = body.partition(".")
    return whole, int((frac + "000000000")[:9]) if frac else 0


order_keys = [instant_key(p["decidedAt"]) for p in s["precedents"] if p["decidedAt"]]
check("every returned precedent carries a decision timestamp, strictly descending as PARSED values",
      len(order_keys) == len(s["precedents"]) and len(order_keys) >= 2
      and all(a > b for a, b in zip(order_keys, order_keys[1:])),
      str([p["decidedAt"] for p in s["precedents"]]))

m1 = returned.get(MATCHES[0].upper(), {})
quotes = m1.get("quotes", [])
check("recorded rationale is quoted VERBATIM, byte-identical to what was submitted",
      len(quotes) >= 1 and quotes[0]["rationale"] == RATIONALE["M1"],
      f"quoted={quotes[0]['rationale'] if quotes else None!r}")
check("every quote carries a citation and the path that returns its row",
      len(quotes) >= 1 and all(q["citation"] and q["citationPath"] and q["rowId"]
                               for p in s["precedents"] for q in p["quotes"]),
      str([(q["source"], q["rowId"]) for q in quotes]))

# A citation a reader cannot follow is not a citation. Follow one.
if quotes:
    st, followed = call("GET", quotes[0]["citationPath"])
    followed = followed if isinstance(followed, list) else []
    hit = [row for row in followed if row.get("id") == quotes[0]["rowId"]]
    check("the citation path resolves to the exact row the quote came from",
          st == 200 and len(hit) >= 1 and hit[0].get("rationale") == quotes[0]["rationale"],
          f"HTTP {st}, {len(hit)} row(s) matched id={quotes[0]['rowId']}")

# ================================= C2. the published rule is the rule applied (facility vocabulary)
print("\n== C2. FACILITY_TYPE is matched on the canonical vocabulary, as the published rule says ==")

# ROUND-2 VERIFIER BLOCKER. The rule text told the reader that an alias meets its canonical form; the
# code did `trim().toUpperCase().equals(...)`. Both directions were wrong at once -- the claim
# over-stated, and a legitimate comparable (an alias-authored peer) was silently refused while the
# response reported `matched: 0 ... no criterion was relaxed` as a fact about the book. The suite
# could not catch it: its only assertion over rule text was `len(rule) > 20`, which counts a false
# sentence as covered, and its FACILITY_TYPE control was REVOLVING_CREDIT vs TERM_LOAN -- a pair no
# alias map would ever have joined.
facility_rule = next(c["rule"] for c in rule if c["criterion"] == "FACILITY_TYPE_MISMATCH")
claims_canonical = "canonical" in facility_rule.lower()
check("the published vocabulary declares at least two alias pairs with different canonical forms",
      len(DISTINCT_PAIRS) >= 2 and ALIAS_SUBJECT is not None,
      f"alias pairs={ALIAS_PAIRS}")
# The response publishes its comparison basis in TWO places. They used to disagree -- selectionBasis
# said "exact-match and band-match" while the criterion rule claimed canonical matching, so one of
# the two was false whichever way the code behaved. Asserted as agreement, not as a fixed wording.
check("the response's selection BASIS and the criterion's rule agree about canonical matching",
      ("canonical" in s["selectionBasis"].lower()) == claims_canonical,
      f"basis mentions canonical={'canonical' in s['selectionBasis'].lower()} "
      f"rule claims canonical={claims_canonical}")

if ALIAS_SUBJECT is not None:
    alias_set = retrieve(ALIAS_SUBJECT)
    a_subj = alias_set["subject"]
    a_returned = {p["applicationReference"].upper(): p for p in alias_set["precedents"]}
    alias_included = ALIAS_PEER.upper() in a_returned

    check("precondition: the alias subject and both peers share a grade band",
          len({band_of(grade_of(r)) for r in (ALIAS_SUBJECT, ALIAS_PEER, ALIAS_OTHER)}) == 1
          and band_of(grade_of(ALIAS_SUBJECT)) is not None,
          str({r: band_of(grade_of(r)) for r in (ALIAS_SUBJECT, ALIAS_PEER, ALIAS_OTHER)}))

    check("the subject publishes the canonical form its authored alias resolved to",
          a_subj["facilityType"] == ALIAS_TYPE
          and a_subj["facilityTypeCanonical"] == ALIAS_CANONICAL
          and a_subj["facilityTypeMatchBasis"] == "CANONICAL_VOCABULARY",
          f"{a_subj.get('facilityType')} -> {a_subj.get('facilityTypeCanonical')} "
          f"({a_subj.get('facilityTypeMatchBasis')})")

    # THE CLAIM AND THE BEHAVIOUR, TIED TOGETHER. This fails if the rule names canonical matching and
    # the alias peer is refused (the shipped defect), and it fails the other way too -- if the text
    # stops naming it while the code goes on collapsing aliases. Neither the over-claim nor an
    # undisclosed collapse can pass.
    check("the rule's canonical-vocabulary claim IS the behaviour: alias peer in the set iff claimed",
          claims_canonical == alias_included,
          f"rule claims canonical={claims_canonical} alias peer returned={alias_included} "
          f"(subject {ALIAS_TYPE}, peer {ALIAS_CANONICAL}); returned={sorted(a_returned)}")
    check(f"a {ALIAS_CANONICAL} peer IS comparable to a {ALIAS_TYPE} subject (the refused comparable)",
          alias_included and alias_set["matched"] == 1,
          f"matched={alias_set.get('matched')} returned={sorted(a_returned)}")

    av = verdicts(ALIAS_SUBJECT, ALIAS_PEER)["verdicts"]
    av_facility = next((x for x in av[0]["verdicts"]
                        if x["criterion"] == "FACILITY_TYPE_MISMATCH"), None) if av else None
    check("the verdict SHOWS the canonical resolution on both sides, not just the authored names",
          av_facility is not None and av_facility["passed"] is True
          and ALIAS_CANONICAL in av_facility["subjectValue"]
          and ALIAS_TYPE in av_facility["subjectValue"]
          and ALIAS_CANONICAL in av_facility["candidateValue"],
          json.dumps(av_facility))

    # THE OTHER DIRECTION. Collapsing aliases must not become "everything matches": a DIFFERENT alias
    # whose canonical form differs is still excluded, and by that criterion ALONE -- exact list
    # equality, so the filter cannot have been neutralised.
    ov = verdicts(ALIAS_SUBJECT, ALIAS_OTHER)["verdicts"]
    check(f"a {OTHER_ALIAS_TYPE} peer ({OTHER_CANONICAL}) is excluded by exactly FACILITY_TYPE_MISMATCH",
          len(ov) == 1 and ov[0]["included"] is False
          and ov[0]["failedCriteria"] == ["FACILITY_TYPE_MISMATCH"],
          f"failed={ov[0]['failedCriteria'] if ov else None}")
    check("two DIFFERENT aliases do not meet each other merely because both are aliases",
          ALIAS_OTHER.upper() not in a_returned and alias_set["matched"] == 1,
          f"returned={sorted(a_returned)}")

if ALIAS2_SUBJECT is not None:
    # THE CANDIDATE SIDE (MAJORS U5). Only the subject's alias was resolved above; an alias-authored
    # DECIDED row meeting a canonical subject proves the candidate's facility type is canonicalised too.
    alias2_set = retrieve(ALIAS2_SUBJECT)
    a2_subj = alias2_set["subject"]
    a2_returned = {p["applicationReference"].upper(): p for p in alias2_set["precedents"]}
    check("precondition: the canonical-authored subject and its alias-authored candidate share a grade band",
          band_of(grade_of(ALIAS2_SUBJECT)) is not None
          and band_of(grade_of(ALIAS2_SUBJECT)) == band_of(grade_of(ALIAS2_PEER)),
          str({r: band_of(grade_of(r)) for r in (ALIAS2_SUBJECT, ALIAS2_PEER)}))
    check("non-vacuity: the subject is authored in the CANONICAL form (no alias of its own to resolve)",
          a2_subj["facilityType"] == ALIAS_CANONICAL, str(a2_subj.get("facilityType")))
    check(f"an ALIAS-authored candidate ({ALIAS_TYPE}) IS retrieved for a canonical {ALIAS_CANONICAL} subject",
          ALIAS2_PEER.upper() in a2_returned and alias2_set["matched"] == 1,
          f"matched={alias2_set.get('matched')} returned={sorted(a2_returned)}")
    a2v = verdicts(ALIAS2_SUBJECT, ALIAS2_PEER)["verdicts"]
    a2_facility = next((x for x in a2v[0]["verdicts"]
                        if x["criterion"] == "FACILITY_TYPE_MISMATCH"), None) if a2v else None
    check("the candidate's verdict shows ITS alias resolved to the canonical form it matched on",
          a2_facility is not None and a2_facility["passed"] is True
          and ALIAS_TYPE in a2_facility["candidateValue"]
          and ALIAS_CANONICAL in a2_facility["candidateValue"],
          json.dumps(a2_facility))

# ============================= C3. the committee-vote rationale column (the other half of quoting)
print("\n== C3. A committee vote's rationale is quoted and cited, including with a blank decision ==")

# ROUND-2 VERIFIER MAJOR. `quotesFor` emits COMMITTEE_VOTE quotes with their own citation and a
# distinct citationPath, and the published NO_RECORDED_RATIONALE rule promises "a DECIDED record, OR
# ONE OF ITS COMMITTEE VOTES, must carry quotable rationale" -- and nothing exercised it. The fixture
# decided everything at CREDIT_OFFICER tier, where no CommitteeVote row is ever created, and the one
# citation the suite followed was quotes[0], which quotesFor always makes the decision's own.
check("precondition: the committee peer really routed to a COMMITTEE tier with a quorum above one",
      CMTE_ROUTED is not None and CMTE_ROUTED.get("committeeMode") is True
      and CMTE_ROUTED.get("quorumRequired", 0) >= 2
      and CMTE_ROUTED.get("requiredAuthority") in ("CREDIT_COMMITTEE", "BOARD_COMMITTEE"),
      json.dumps({k: (CMTE_ROUTED or {}).get(k) for k in
                  ("requiredAuthority", "committeeMode", "quorumRequired", "status")}))
st, doa_now = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
doa_now = must(st, doa_now, "DOA_MATRIX after restore")
# Guarded on the LEVEL COUNT, not written as a bare "nothing is flagged": a zero that would also be
# zero if the pack had no levels at all (or the key were renamed) proves nothing about the restore.
doa_levels = doa_now["payload"].get("levels") or []
check("precondition: the seeded DOA_MATRIX is restored -- same tiers, and no tier flagged beyond the"
      " committee-class ones the validator requires (quorum 2, what credit routing already enforces)",
      len(doa_levels) >= 4
      and not [lv for lv in doa_levels if lv.get("committee") and str(lv.get("authority")) not in COMMITTEE_CLASS]
      and all(lv.get("quorum") == 2 for lv in doa_levels if lv.get("committee"))
      and routing_keys(doa_now["payload"]) == routing_keys(DOA_ORIGINAL)
      and doa_now["payload"] == governed(DOA_ORIGINAL),
      f"levels={len(doa_levels)} flagged="
      f"{[(lv.get('authority'), lv.get('quorum')) for lv in doa_levels if lv.get('committee')]}")

st, cmte_row = call("GET", f"/decision/api/decisions/{CMTE_PEER}")
cmte_row = must(st, cmte_row, "committee decision row")
check("the committee decision finalised with NO rationale of its own, but a vote carries one",
      cmte_row["status"] == "DECIDED" and not (cmte_row.get("rationale") or "").strip()
      and CMTE_VOTE_ROW is not None
      and CMTE_VOTE_ROW.get("rationale") == COMMITTEE_RATIONALE,
      f"decision rationale={cmte_row.get('rationale')!r} vote={CMTE_VOTE_ROW is not None}")

cmte_band = {r: band_of(grade_of(r)) for r in (CMTE_SUBJECT, CMTE_PEER)}
check("precondition: the committee subject and its peer share a grade band",
      len(set(cmte_band.values())) == 1 and band_of(grade_of(CMTE_SUBJECT)) is not None,
      str(cmte_band))

cmte_set = retrieve(CMTE_SUBJECT)
c_returned = {p["applicationReference"].upper(): p for p in cmte_set["precedents"]}
check("a decision with no recorded rationale of its own IS a precedent when a vote carries one",
      CMTE_PEER.upper() in c_returned and cmte_set["matched"] == 1
      and cmte_set["sufficiency"] == "SINGLE_COMPARABLE",
      f"matched={cmte_set.get('matched')} returned={sorted(c_returned)}")

cmte_quotes = c_returned.get(CMTE_PEER.upper(), {}).get("quotes", [])
vote_quotes = [q for q in cmte_quotes if q["source"] == "COMMITTEE_VOTE"]
check("the quote comes from the COMMITTEE_VOTE column and is byte-identical to the cast vote",
      len(vote_quotes) == 1 and len(cmte_quotes) == 1
      and vote_quotes[0]["rationale"] == COMMITTEE_RATIONALE
      and vote_quotes[0]["author"] == VOTER_1,
      f"sources={[q['source'] for q in cmte_quotes]}")

cmte_verdict_rows = verdicts(CMTE_SUBJECT, CMTE_PEER)["verdicts"]
cmte_no_rationale = next((x for x in cmte_verdict_rows[0]["verdicts"]
                          if x["criterion"] == "NO_RECORDED_RATIONALE"), None) \
    if cmte_verdict_rows else None
check("NO_RECORDED_RATIONALE passes on the vote alone, as the published rule promises",
      len(cmte_verdict_rows) == 1 and cmte_verdict_rows[0]["failedCriteria"] == []
      and cmte_no_rationale is not None and cmte_no_rationale["passed"] is True
      and "committee votes" in cmte_no_rationale["rule"],
      json.dumps(cmte_no_rationale))

# The vote citation path is a DIFFERENT path from the decision-history one, and it is followed here.
if vote_quotes:
    vq = vote_quotes[0]
    check("the vote quote's citation path is the votes path, not the decision-history path",
          (vq["citationPath"] or "").endswith("/votes"), f"{vq['citationPath']} / {vq['citation']}")
    # The LABEL must name the store the rowId came from. A gated committee's /votes serves the
    # ENGINE's rows, so the label must say workflow_approvals#<that id> — the old label said
    # committee_votes#<engine id>, naming a row in a different database, and "committee_votes#" in
    # the label was all this check asked for.
    st, eg = call("GET", f"/workflow/api/workflow/instances/{vq['applicationReference']}"
                         "/approval-gates/APPROVAL/history")
    eng_ids = {a.get("id") for a in (eg if isinstance(eg, list) else [])
               if (a.get("approver") or "").lower() == (vq["author"] or "").lower()}
    check("the vote citation names the ENGINE table and the engine's own id for this voter",
          f"workflow_approvals#{vq['rowId']}" in vq["citation"] and vq["rowId"] in eng_ids
          and "committee_votes#" not in vq["citation"],
          f"{vq['citation']} rowId={vq['rowId']} engine ids for {vq['author']}={eng_ids}")
    st, followed = call("GET", vq["citationPath"])
    followed = followed if isinstance(followed, list) else []
    hit = [row for row in followed if row.get("id") == vq["rowId"]]
    check("the vote citation path resolves to the exact vote row the quote came from",
          st == 200 and len(hit) == 1 and hit[0].get("rationale") == vq["rationale"]
          and hit[0].get("voter") == vq["author"],
          f"HTTP {st}, {len(hit)} row(s) matched id={vq['rowId']}")

# BOTH VOTERS CARRY RATIONALE (MAJORS U5). With one rationale-bearing vote, a citation that always
# named the FIRST vote's row would still pass. Two votes with two different texts make the pairing
# observable: each quote must name workflow-service workflow_approvals#<ITS OWN engine id>.
check("precondition: the both-rationale peer routed to a committee tier and DECIDED by quorum",
      CMTE2_ROUTED is not None and CMTE2_ROUTED.get("committeeMode") is True
      and CMTE2_ROUTED.get("quorumRequired", 0) >= 2
      and must(*call("GET", f"/decision/api/decisions/{CMTE2_PEER}"), "cmte2 row").get("status") == "DECIDED",
      json.dumps({k: (CMTE2_ROUTED or {}).get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired")}))
cmte2_set = retrieve(CMTE2_SUBJECT)
c2_returned = {p["applicationReference"].upper(): p for p in cmte2_set["precedents"]}
c2_vote_quotes = [q for q in c2_returned.get(CMTE2_PEER.upper(), {}).get("quotes", [])
                  if q["source"] == "COMMITTEE_VOTE"]
st, eg2 = call("GET", f"/workflow/api/workflow/instances/{CMTE2_PEER}/approval-gates/APPROVAL/history")
eg2 = eg2 if isinstance(eg2, list) else []
engine_id_of = {}
for a in eg2:
    if a.get("approving"):
        engine_id_of.setdefault((a.get("approver") or "").lower(), set()).add(a.get("id"))
check("both voters' rationales are quoted, each byte-identical to what THAT voter cast",
      CMTE2_PEER.upper() in c2_returned and len(c2_vote_quotes) == 2
      and {q["author"]: q["rationale"] for q in c2_vote_quotes} == CMTE2_RATIONALE,
      str([(q.get("author"), q.get("rationale")) for q in c2_vote_quotes]))
check("each vote citation names workflow-service workflow_approvals#<its OWN engine id> (two distinct rows)",
      len(c2_vote_quotes) == 2
      and len({q["rowId"] for q in c2_vote_quotes}) == 2
      and all(f"workflow-service workflow_approvals#{q['rowId']}" in q["citation"]
              and q["rowId"] in engine_id_of.get((q["author"] or "").lower(), set())
              for q in c2_vote_quotes),
      str([(q.get("author"), q.get("rowId"), q.get("citation")) for q in c2_vote_quotes])
      + f" engine={ {k: sorted(v) for k, v in engine_id_of.items()} }")
_c2_followed = must(*call("GET", f"/decision/api/decisions/{CMTE2_PEER}/votes"), "cmte2 votes")
check("each vote citation resolves, on the votes path, to the row of the voter it quotes",
      len(c2_vote_quotes) == 2 and all(
          [(r.get("voter"), r.get("rationale")) for r in _c2_followed if r.get("id") == q["rowId"]]
          == [(q["author"], q["rationale"])] for q in c2_vote_quotes),
      str([(r.get("id"), r.get("voter")) for r in _c2_followed]))

# ============================================================ D. honest thinness
print("\n== D. Thinness reported honestly across all four sufficiency buckets ==")

t0 = retrieve(THIN_SUBJECT)
check("no comparable precedent is reported as none, not as an empty success",
      t0["matched"] == 0 and t0["sufficiency"] == "NO_COMPARABLE_PRECEDENT"
      and t0["precedents"] == [],
      f"matched={t0.get('matched')} sufficiency={t0.get('sufficiency')}")
check("the count of candidates CONSIDERED is stated even when none qualified",
      t0["candidatesConsidered"] >= len(MATCHES) and t0["criteriaRelaxed"] is False,
      f"considered={t0.get('candidatesConsidered')}")

st, refused = call("POST", f"/decision/api/rationale/applications/{THIN_SUBJECT}/synthesis",
                   {}, actor="analyst.user")
check("a synthesis over zero precedents is refused (409), not drafted over nothing",
      st == 409, f"HTTP {st} {refused}")

decide(THIN_PEER_1, "Single comparable: approved on coverage, with a shortened review interval.")
t1 = retrieve(THIN_SUBJECT)
check("one comparable is reported as ONE",
      t1["matched"] == 1 and t1["sufficiency"] == "SINGLE_COMPARABLE"
      and len(t1["precedents"]) == 1,
      f"matched={t1.get('matched')} sufficiency={t1.get('sufficiency')}")
check("the thinness note quotes the literal count and states no criterion was relaxed",
      str(t1["matched"]) in t1["sufficiencyNote"] and t1["criteriaRelaxed"] is False
      and "relax" in t1["sufficiencyNote"].lower(),
      t1.get("sufficiencyNote"))

decide(THIN_PEER_2, "Second comparable: approved at the recommended rate.")
t2 = retrieve(THIN_SUBJECT)
check("the set grows to exactly two and is reported as THIN",
      t2["matched"] == 2 and t2["sufficiency"] == "THIN", f"matched={t2.get('matched')}")
check("the main subject's four comparables are reported as ADEQUATE",
      s["sufficiency"] == "ADEQUATE", s.get("sufficiency"))

# ============================================================ E. the advisory synthesis
print("\n== E. Advisory synthesis: own entity, stamped by the branch that ran, human-gated ==")

st, syn = call("POST", f"/decision/api/rationale/applications/{SUBJECT}/synthesis",
               {"hint": "Lead with the coverage theme."}, actor="analyst.user")
syn = must(st, syn, "draft synthesis")

check("the synthesis is its own ADVISORY entity in DRAFT, never the decision record",
      syn["advisory"] is True and syn["status"] == "DRAFT" and syn["draftedBy"] == "analyst.user",
      f"advisory={syn.get('advisory')} status={syn.get('status')}")
check("the synthesis carries the evidence base it was drafted over",
      syn["precedentCount"] == len(MATCHES) and syn["sufficiency"] == "ADEQUATE"
      and sorted(r.upper() for r in syn["citedReferences"]) == sorted(r.upper() for r in MATCHES),
      f"count={syn.get('precedentCount')} cited={syn.get('citedReferences')}")

# QUOTE, NEVER SUMMARISE. Every cited precedent's rationale must appear verbatim in the body.
body = syn["synthesis"]
missing = [t for t, words in RATIONALE.items() if words not in body]
check("the body QUOTES each precedent's rationale verbatim rather than paraphrasing it",
      len(RATIONALE) >= 1 and not missing, f"not quoted verbatim: {missing}")
check("the counted observations are tallies, including the condition recorded on two precedents",
      len(syn["themes"]) >= 1
      and any(SHARED_CONDITION in t for t in syn["themes"])
      and any(t.startswith("sufficiency=") for t in syn["themes"]),
      str(syn["themes"]))
# The same structural scan over the ADVISORY payload. `sources` and `themes` are free-form maps on
# the advisory entity -- the surface where a relevance score would most plausibly appear -- and the
# section-A scan only ever ran over the deterministic precedent set.
check_no_scoring("advisory synthesis", syn)
check("the synthesis records the facility-type comparison its evidence base was selected under",
      syn["sources"]["subject"]["facilityTypeMatchBasis"] == "CANONICAL_VOCABULARY",
      json.dumps(syn["sources"].get("subject")))

check("the quote index lets a reviewer follow any sentence back to a row",
      len(syn["sources"].get("quoteIndex", [])) >= 1
      and all(q.get("rowId") and q.get("citationPath")
              for q in syn["sources"]["quoteIndex"]),
      str(syn["sources"].get("quoteIndex"))[:200])

# ATTRIBUTION, ASSERTED PER BRANCH. Under the shipped configuration (provider 'none') no model is
# called, so the event must be SYSTEM/'engine' with modelCall false and the capability still named --
# an AI stamp here would be manufactured evidence of a model decision that never happened. The
# opposite error is asserted too: no event of this type may be stamped AI on a run where nothing but
# deterministic Java ran, and llmDrafted on the row must agree with the stamp.
drafted = [e for e in audit_events(SUBJECT) if e["eventType"] == "PRECEDENT_SYNTHESIS_DRAFTED"]
check("the synthesis draft is audited",
      len(drafted) >= 1, "no PRECEDENT_SYNTHESIS_DRAFTED event")
if drafted:
    ev = drafted[0]
    check("no model ran, so the stamp is SYSTEM/'engine' -- not AI",
          ev["actorType"] == "SYSTEM" and ev["actor"] == "engine"
          and syn["llmDrafted"] is False,
          f"actorType={ev.get('actorType')} actor={ev.get('actor')} "
          f"llmDrafted={syn.get('llmDrafted')}")
    check("the governed capability and the model-call flag are recorded on the no-model branch too",
          ev["detail"].get("modelCall") is False and ev["detail"].get("capability")
          and ev["detail"].get("advisory") is True,
          json.dumps(ev.get("detail")))
    check("the row's own llmDrafted flag agrees with the stamp (no under- or over-claim)",
          (ev["actorType"] == "AI") == bool(syn["llmDrafted"]),
          f"actorType={ev.get('actorType')} llmDrafted={syn.get('llmDrafted')}")
    check("no synthesis event claims AI on a run in which no model answered",
          len(drafted) >= 1 and not [e for e in drafted if e["actorType"] == "AI"],
          str([e["actorType"] for e in drafted]))

# ---- the human gate -----------------------------------------------------------------------
st, self_review = call("POST", f"/decision/api/rationale/synthesis/{syn['id']}/review",
                       {"approve": True, "note": "self"}, actor="analyst.user")
check("the drafter cannot confirm their own synthesis (403 forbidden-autonomy, not a 400)",
      st == 403, f"HTTP {st} {self_review}")

st, confirmed = call("POST", f"/decision/api/rationale/synthesis/{syn['id']}/review",
                     {"approve": True, "note": "Reviewed against the cited rows."},
                     actor="credit.officer")
confirmed = must(st, confirmed, "confirm synthesis")
check("a DIFFERENT named human confirms, and the gate records who and when",
      confirmed["status"] == "CONFIRMED" and confirmed["reviewedBy"] == "credit.officer"
      and confirmed["reviewedAt"], json.dumps(
          {k: confirmed.get(k) for k in ("status", "reviewedBy")}))

gate = [e for e in audit_events(syn["id"], "RationaleSynthesis")
        if e.get("eventType") == "PRECEDENT_SYNTHESIS_CONFIRMED"]
check("the human gate is stamped HUMAN against the named reviewer",
      len(gate) >= 1 and all(e["actorType"] == "HUMAN" and e["actor"] == "credit.officer"
                             for e in gate),
      str([(e["actorType"], e["actor"]) for e in gate]))
check("the gate event is NOT stamped AI or SYSTEM -- the confirmation is a named human act",
      len(gate) >= 1 and not [e for e in gate if e["actorType"] in ("AI", "SYSTEM")],
      str([e["actorType"] for e in gate]))

st, again = call("POST", f"/decision/api/rationale/synthesis/{syn['id']}/review",
                 {"approve": False, "note": "second bite"}, actor="credit.committee")
check("a confirmed synthesis cannot be reviewed again (409)", st == 409, f"HTTP {st} {again}")

# ============================================================ F. nothing authoritative moved
print("\n== F. The authoritative figures -- and the precedent records -- are unchanged ==")

check("the subject's rating / capital / pricing are byte-identical after retrieval + synthesis",
      risk_snapshot(SUBJECT) == risk_before, "risk summary changed")
check("the precedent decision records are byte-identical -- retrieval reads history, never rewrites it",
      decision_snapshot(MATCHES[0]) == m1_before, "precedent decision row changed")

# Retrieval writes nothing at all. Asserted by event count around a fresh retrieval, so a future
# audit stamp added to the read path fails here rather than quietly joining the trail.
before_reads = len(audit_events(SUBJECT))
retrieve(SUBJECT)
retrieve(SUBJECT)
verdicts(SUBJECT, MATCHES[0])
after = audit_events(SUBJECT)
check("the deterministic retrieval path records no audit event (it changes no state)",
      len(after) == before_reads,
      f"{len(after) - before_reads} event(s) written by three reads")
new_types = {e["eventType"] for e in after} - {e["eventType"] for e in audit_events_at_start}
check("the only event type this feature added to the subject is the advisory synthesis draft",
      new_types == {"PRECEDENT_SYNTHESIS_DRAFTED"}, f"new event types: {sorted(new_types)}")

print(f"\n==== e2e_rationale_precedent: {PASS} passed, {FAIL} failed ====")
sys.exit(1 if FAIL else 0)
