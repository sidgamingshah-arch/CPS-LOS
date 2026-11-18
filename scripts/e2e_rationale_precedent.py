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

  C. THE MATCH DIRECTION -- the comparable deals ARE returned, with every criterion listed as
     matched, each quote byte-identical to the rationale that was submitted at decide time, and each
     citation path actually resolving to the row it cites. Provenance needs an assertion per branch:
     B proves nothing is over-admitted, C proves nothing is under-admitted.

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

Run against a live stack on the gateway (:8080). Additive -- it adds no master record and mutates
nothing that exists. Every fixture obligor carries a PER-RUN STAMP, and the fixture's SECTOR values
are per-run too, so the comparable set for each subject is exactly this run's rows and the matched
counts can be asserted exactly rather than as lower bounds.
"""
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


def decide(ref, rationale, conditions=None, outcome="APPROVE"):
    """Route, then record the decision. Returns the decided CreditDecision row."""
    must(*call("POST", f"/decision/api/decisions/{ref}/route", actor=ROUTER), f"route {ref}")
    body = {"outcome": outcome, "role": "CREDIT_OFFICER"}
    if rationale is not None:
        body["rationale"] = rationale
    if conditions:
        body["conditions"] = conditions
    st, d = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=DECIDER)
    return must(st, d, f"decide {ref}")


# ---- the subject under consideration (rated, NOT decided -- it is the deal being decided) -------
SUBJECT, SUBJECT_CP = make_deal("SUBJ", sector=SECTOR_MAIN)

# ---- four comparable precedents, each a DIFFERENT obligor -------------------------------------
SHARED_CONDITION = "Quarterly stock-and-book-debt statement within 30 days of quarter end"
RATIONALE = {}
MATCHES = []
for i, (tag, words, conds) in enumerate([
        ("M1", "Approved on the strength of 1.9x DSCR and unencumbered collateral cover of 1.5x.",
         [SHARED_CONDITION, "Net-worth covenant tested half-yearly"]),
        ("M2", "Leverage inside segment norms; promoter track record over three cycles supports the tenor.",
         [SHARED_CONDITION]),
        ("M3", "Cash conversion is the binding constraint; approved with a shorter review interval.", None),
        ("M4", "Capex is contracted and the offtake is tied; approved at the recommended rate.", None)]):
    r, _ = make_deal(tag, sector=SECTOR_MAIN)
    RATIONALE[tag] = words
    decide(r, words, conds)
    MATCHES.append(r)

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

print(f"  fixtures ready: subject {SUBJECT}, {len(MATCHES)} comparable, "
      f"{len(set(CONTROL.values()))} control deal(s), thin subject {THIN_SUBJECT}")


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

all_keys = set(_keys(s))
banned = sorted(k for k in all_keys
                if any(w in k for w in ("similarity", "relevance", "semantic", "embedding",
                                        "vector", "cosine", "score")) and k != "modelscore")
check("no field implies similarity / relevance scoring", not banned, f"found={banned}")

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

# The declared `ordering` is checked against the actual order, not merely read back: a declared sort
# nothing verifies is a literal the service pinned to itself.
order_keys = [(p["decidedAt"] or "", p["decisionId"]) for p in s["precedents"]]
check("the precedents are actually in the order the response declares",
      len(order_keys) >= 1 and order_keys == sorted(order_keys, reverse=True),
      str(order_keys))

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
