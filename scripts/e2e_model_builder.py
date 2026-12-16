#!/usr/bin/env python3
"""
MODEL REPOSITORY + MODEL BUILDER — e2e (R10-J).

A scoring model was authorable only as raw JSON through the generic Master-Data admin page, so a
maker-checker CHECKER approving a credit-consequential scorecard saw a JSON diff and nothing else
— and NOTHING checked the payload. That matters because every consumer of a MODEL_DEFINITION is
deliberately TOLERANT: risk-service's ModelDefs ignores an unknown field, Scorer skips a parameter
it cannot score, ConstraintValidator skips a mandatory key it cannot find, ModuleSourceResolver
returns null for a ref it cannot resolve, and VisibilityEvaluator fails OPEN on a guard it cannot
parse. Each is right at RUNTIME (a rating render must not explode because one master row is
half-authored) and catastrophic at AUTHORING time: the silent outcome is a scorecard that computes
its composite from FEWER parameters than the author declared, and when the model is the rating
model of record that composite becomes the grade, the PD and the price.

This suite is the safety contract for the authoring gate that closes that, and for the derived
repository read surface that answers "which scorecard actually applies".

WHAT IS ASSERTED
================

 1. ONE NEGATIVE CASE PER VALIDATION RULE — a malformed model is REFUSED at maker-submit with a
    400 whose message NAMES the offending key, and nothing is persisted (a rejection never
    silently repairs the payload and never leaves a pending record behind):
      * unknown or duplicate component keys — a parameter key declared twice (the engine resolves
        a key to the FIRST match and stores one answer row per key, so the twins would SHARE an
        answer), a duplicate section key, a typo'd selector field (an ignored pin promotes the
        model to the wildcard default for every deal), a missing modelKey;
      * weights that do not sum to what the payload DECLARES (weightTotal at model and section
        level) — declaration-driven on purpose, because the scorer takes a weighted MEAN and the
        platform's own shipped models deliberately do not normalise to 1;
      * a parameter or guard referencing an identifier the engine cannot resolve — a MODULE ref
        naming an unknown RATING datapoint or an unknown namespace, a visibleWhen guard naming a
        parameter the model does not declare, a constraints.mandatory key that does not exist;
      * a band table that is NON-MONOTONIC (a later band unreachable under first-match-wins) or
        OVERLAPPING (two bands on one threshold), and a composite ladder with an overlapping
        cut-point or a GAP (no floor band — a composite below the lowest cut-point falls through
        to the engine's hard-coded literal "WEAK", a band the model never declared);
      * a model-level PD or a scale GRADE off the master ladder, and a PD ladder that inverts as
        the grade worsens;
      * a standardised-scale or external-agency-scale mapping that is CLAIMED but incomplete — a
        declared band left unmapped, an agency named with no mapping, a mapping with no agency, an
        agency with no master record, an agency grade off that agency's own published scale, and a
        standardised grade the agency mapping does not cover. (These messages describe the
        DECLARATION: the scale block is authored, gated and rendered, and no engine reads it — the
        grade comes from the composite band ladder and the PD from the RATING_PD_MAP rule pack —
        so the gate must not tell an author it takes effect);
      * a WEIGHTED master-driven DROPDOWN whose option master carries no numeric score, because
        risk-service's OptionResolver awards 0.0 for anything that is not a number, so every option
        would score 0 while the model reads as scoring the parameter.

 2. THE GATE IS A DRY-RUN SURFACE TOO — `POST /api/models/validate` returns the same findings the
    submit would refuse on, writes nothing, and is TWO-TIER: a defect config-service can PROVE is
    an error, while one that depends on state it cannot see (an unrecognised RATIO ref, which
    whichever FINANCIAL_TEMPLATE resolves for the borrower may well supply) is a WARNING and the
    model genuinely submits. Every RATING / DEAL key risk-service's resolver knows is accepted, so
    the closed key sets the validator copies from it cannot silently drift. And the two-tier line
    is drawn where it is provable, not where it is convenient: the SAME unscored option master at
    weight 0 is a WARNING and genuinely submits (a capture-only parameter is a real shape), and the
    scoreBands direction heuristic fires on exactly one shape — a legally-ordered ladder whose
    CATCH-ALL band out-scores its tightest one — and is silent otherwise, including on every
    higher-is-better 'min' table, which it used to warn on (so the platform reported findings
    against its own shipped dscr / current_ratio / capacity_utilisation parameters).

 3. A VALID MODEL IS GOVERNED EXACTLY LIKE ANY OTHER MASTER — including a model-level PD, a
    standardised scale and an external-agency scale mapped against the governed
    EXTERNAL_RATING_AGENCY master: it submits PENDING_APPROVAL, CANNOT be self-approved (403,
    SoD), is approved by a DIFFERENT named checker, then resolves for its selector with its scale
    block byte-identical through the round trip.

 4. THE MODEL REPOSITORY answers what the generic master list cannot — each model's selector,
    version, status, maker/checker pair, component counts, scale claims and WHERE IT ACTUALLY
    RESOLVES. An ACTIVE model another record shadows is reported as authored-but-inert rather than
    looking live, and a deliberately-authored PENDING row is PRESENT (not omitted by a
    status-filtered query) and reported as not resolvable with the STATUS as the stated reason.
    Every SHIPPED platform scorecard carries ZERO findings from the platform's own gate — a
    governance product that cries wolf at its own correct models teaches an author to ignore it.

 5. AN AMBIGUOUS SELECTOR IS SURFACED, NOT RESOLVED SILENTLY — ModelResolveService deliberately
    never throws on an unresolvable tie (a resolver that threw would take the rating path down
    over a configuration smell); it logs a WARN no author reads. So a selector identical to a live
    model previews as a TIE BEFORE the submit, naming the incumbent and the resolver's own
    separation rule; a more specific selector previews as a clean win; and after the tie is
    authored the repository carries the WARN as a note with exactly one of the pair live.
    Re-publishing a record on its OWN selector is neither a tie with itself nor SHADOWED by
    itself — the resolver's winner for a self-edit IS the record being edited, so the verdict
    tests self-identity on (recordKey, jurisdiction) and then says which of the two self-edits it
    is: coverage PRESERVED on the same or a wider selector, or coverage LOST for the deals the
    live version matched when the new selector pins more (the master engine supersedes the prior
    ACTIVE version on that line).

 6. RESOLUTION SEMANTICS ARE UNTOUCHED — every pre-existing selector resolves to the
    byte-identical record (key, version AND full payload) after all of the above. The resolver's
    documented precedence (field COUNT dominates, then segment > sector > jurisdiction, then
    highest version, then a WARN) is read by this suite and changed by none of it.

 7. CLOSING INVARIANTS — an existing deal's authoritative rating (modelGrade / finalGrade / PD),
    booked capital (RWA / capital required) and pricing of record (recommended rate) are
    byte-identical across the whole run, the deal still resolves the model it always did, and the
    model engine is still advisory with the grade unchanged. Authoring a scorecard must not
    re-grade the book.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"

# Every authored record key and probe selector carries a per-run stamp. Without it a SECOND run on
# the same database re-submits the same MODEL_DEFINITION keys, so the master engine versions them
# (v1 -> v2 -> v3) and every assertion pinned to "version 1" or to a virgin selector fails — the
# suite passed once and then reported phantom defects. Suites here must be repeat- and
# order-independent, because the regression driver runs them in one shared stack.
STAMP = datetime.datetime.now().strftime("%H%M%S%f")[:10]
PASS, FAIL = 0, 0

MAKER = "master.maker"
CHECKER = "master.checker"

# Probe selectors nothing else in the platform uses, so this suite can author, tie and shadow
# models without changing which scorecard any other suite's deal resolves.
SEG_OK = "R10J_PROBE_SEG_" + STAMP
SEG_TIE = "R10J_TIE_SEG_" + STAMP
SEG_PEND = "R10J_PEND_SEG_" + STAMP
SEG_BAD = "R10J_BAD_SEG"


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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


def msg(body):
    """The error message out of an ApiException body, whatever shape it arrives in."""
    if isinstance(body, dict):
        return str(body.get("message") or body.get("raw") or body)
    return str(body)


# ============================================================ payload builders

def opt(label, score):
    return {"label": label, "score": score}


def dropdown(key, label, weight, required=True, options=None, **extra):
    q = {"key": key, "type": "DROPDOWN", "label": label, "weight": weight, "required": required}
    if options is not None:
        q["options"] = options
    q.update(extra)
    return q


def number(key, label, weight, bands, required=True, **extra):
    q = {"key": key, "type": "NUMBER", "label": label, "weight": weight,
         "required": required, "scoreBands": bands}
    q.update(extra)
    return q


LADDER_BANDS = [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 45},
                {"band": "WEAK", "min": 0}]


def model(model_key, selector, sections, constraints=None, bands=None, **extra):
    """A minimal well-formed MODEL_DEFINITION payload; kwargs inject the defect under test."""
    p = {
        "modelKey": model_key,
        "displayName": f"R10-J {model_key}",
        "selector": selector,
        "constraints": constraints if constraints is not None else {"minAnswered": 1, "maxAnswered": 20,
                                                                    "mandatory": ["qual_view"]},
        "scoring": {"bands": LADDER_BANDS if bands is None else bands},
        "sections": sections,
    }
    p.update(extra)
    return p


def one_section(questions, key="OVERALL", weight=1.0, **extra):
    s = {"key": key, "kind": "QUALITATIVE", "label": "Overall", "weight": weight,
         "questions": questions}
    s.update(extra)
    return s


def base_question(key="qual_view"):
    return dropdown(key, "Credit view", 1.0, options=[opt("Strong", 80), opt("Weak", 40)])


def good_model(model_key, selector, **extra):
    return model(model_key, selector, [one_section([base_question()])], **extra)


def submit(record_key, payload, actor=MAKER, jurisdiction=None, comment=None):
    body = {"recordKey": record_key, "payload": payload}
    if jurisdiction:
        body["jurisdiction"] = jurisdiction
    if comment:
        body["comment"] = comment
    return call("POST", "/config/api/masters/MODEL_DEFINITION", body, actor=actor)


def publish(record_key, payload, maker=MAKER, checker=CHECKER):
    st, sub = submit(record_key, payload, actor=maker)
    sub = must(st, sub, f"submit {record_key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=checker)
    return must(st, ap, f"approve {record_key}")


def publish_master(mtype, record_key, payload):
    """Maker-submit + a DIFFERENT checker approves, for any master type (option masters below)."""
    st, sub = call("POST", f"/config/api/masters/{mtype}",
                   {"recordKey": record_key, "payload": payload}, actor=MAKER)
    sub = must(st, sub, f"submit {mtype}/{record_key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    return must(st, ap, f"approve {mtype}/{record_key}")


def resolve(jurisdiction=None, sector=None, segment=None):
    q = []
    if jurisdiction:
        q.append(f"jurisdiction={jurisdiction}")
    if sector:
        q.append(f"sector={sector}")
    if segment:
        q.append(f"segment={segment}")
    return call("GET", "/config/api/models/resolve?" + "&".join(q))


def repository():
    st, rows = call("GET", "/config/api/models/repository")
    return must(st, rows, "model repository")


def repo_row(rows, record_key, status="ACTIVE"):
    for r in rows:
        if r["recordKey"] == record_key and r["status"] == status:
            return r
    return None


def history_len(record_key):
    st, rows = call("GET", f"/config/api/masters/MODEL_DEFINITION/{record_key}/history")
    return len(rows) if st == 200 and isinstance(rows, list) else -1


def line(v):
    return {"value": v, "sourceDocument": "fs.pdf", "sourcePage": "P1", "coordinates": "x",
            "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def rated_deal(suffix):
    """cp -> app -> spread -> confirm -> rate -> confirm -> capital -> pricing; returns the ref."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"ModelBuilder {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"R10J{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 80_000_000, "secured": True}, actor="rm.user")
    reference = must(st, app, "application")["reference"]
    call("POST", f"/origination/api/applications/{reference}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{reference}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{reference}/rating/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{reference}/capital", actor="credit.ops")
    call("POST", f"/risk/api/risk/{reference}/pricing", actor="rm.user")
    return reference


def det_snapshot(reference):
    """The authoritative deterministic figures: rating + booked capital + pricing of record."""
    st, s = call("GET", f"/risk/api/risk/{reference}")
    if st != 200 or not isinstance(s, dict):
        return None
    r = s.get("rating") or {}
    cap = s.get("capital") or {}
    pr = s.get("pricing") or {}
    return {"modelGrade": r.get("modelGrade"), "finalGrade": r.get("finalGrade"), "pd": r.get("pd"),
            "rwa": cap.get("rwa"), "capitalRequired": cap.get("capitalRequired"),
            "recommendedRate": pr.get("recommendedRate")}


# ============================================================ 0. baseline
print("== 0. Baseline — the resolver's answers and a deal's deterministic figures ==")

BASELINE_SELECTORS = [
    ("IN-RBI", None, "MID_CORPORATE"),
    ("IN-RBI", "MANUFACTURING", "MID_CORPORATE"),
    ("IN-RBI", None, "SME"),
    ("AE-CBUAE", None, "MID_CORPORATE"),
]
baseline = {}
for jur, sec, seg in BASELINE_SELECTORS:
    st, r = resolve(jur, sec, seg)
    r = must(st, r, f"baseline resolve {jur}/{sec}/{seg}")
    # The FULL record, not just the key: "byte-identical" has to mean the payload too, since a
    # re-published model would resolve under the same key with different scoring.
    baseline[(jur, sec, seg)] = json.dumps(
        {"recordKey": r["recordKey"], "version": r["version"], "payload": r["payload"]},
        sort_keys=True)
check("every pre-existing selector resolves a model (baseline captured)",
      len(baseline) == len(BASELINE_SELECTORS), str(sorted(k[2] for k in baseline)))

ref = rated_deal("A")
det0 = det_snapshot(ref)
check("baseline deal rated / capitalised / priced",
      det0 is not None and det0["finalGrade"] and det0["rwa"] is not None
      and det0["recommendedRate"] is not None, str(det0))

st, scales = call("GET", "/config/api/models/scales")
scales = must(st, scales, "scale ladders")
master_scale = scales.get("masterScale") or []
agencies = {a["key"]: a for a in (scales.get("agencies") or [])}
# Assert the INVARIANT, not a snapshot of the list. This pinned `master_scale[-1] == "D"`, which
# held until the external-rating work put a non-credit NR sentinel after D — so the suite passed
# alone and failed inside the regression, where that seeder had run. What the grade picker actually
# needs is that the CREDIT ladder is present, in descending order, and that nothing credit-bearing
# sits below D; a trailing NR is legitimate scale data, not a defect.
CREDIT_LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
ladder_pos = [master_scale.index(g) for g in CREDIT_LADDER if g in master_scale]
check("the governed master rating scale exposes the AAA..D credit ladder in descending order for "
      "the builder's grade picker (a trailing non-credit sentinel such as NR is allowed)",
      all(g in master_scale for g in CREDIT_LADDER)
      and ladder_pos == sorted(ladder_pos)
      and all(x not in CREDIT_LADDER for x in master_scale[master_scale.index("D") + 1:]),
      str(master_scale))
check("every ACTIVE external rating agency is exposed with its published scale",
      "SP" in agencies and "AAA" in agencies["SP"]["scale"], str(list(agencies)))
SP_SCALE = agencies.get("SP", {}).get("scale", [])

# ---- option-master fixtures for the master-driven DROPDOWN checks (sections 1 and 2).
# A DROPDOWN may take its options from ANY master type at render time, and risk-service's
# OptionResolver builds the list as one option per ACTIVE record: label = payload.label defaulting
# to the record key, score = payload.score — awarding 0.0 for ANYTHING that is not a number. So an
# option master whose records carry no numeric score renders a dropdown on which every choice
# scores 0: the model reads as scoring that parameter and never does. The gate's fromMaster branch
# used to check only that SOME ACTIVE record existed, which proves the list is non-empty and
# nothing about whether it can score.
OPT_NOSCORE = "R10J_OPT_NOSCORE_" + STAMP      # ACTIVE records carrying no numeric score at all
OPT_DUPLABEL = "R10J_OPT_DUPLABEL_" + STAMP    # two records rendering the SAME option label
publish_master(OPT_NOSCORE, "ALPHA", {"label": "Alpha"})
publish_master(OPT_NOSCORE, "BETA", {"label": "Beta"})
publish_master(OPT_DUPLABEL, "ONE", {"label": "Same view", "score": 70})
publish_master(OPT_DUPLABEL, "TWO", {"label": "Same view", "score": 40})


# ============================================================ 1. one negative case per rule
print("\n== 1. A malformed model is REFUSED at submit (400), naming the offending key ==")

# Each case: (assertion name, record key, payload, a fragment the message MUST name).
CASES = []

# ---- unknown / duplicate component keys
CASES.append((
    "duplicate parameter key across sections is refused (the two would SHARE one answer row)",
    "r10j-bad-dup-param",
    model("r10j-bad-dup-param", {"segment": SEG_BAD}, [
        one_section([base_question("shared_key")], key="A"),
        one_section([dropdown("shared_key", "Second use", 1.0,
                              options=[opt("Yes", 90), opt("No", 30)])], key="B"),
    ], constraints={"minAnswered": 1, "mandatory": ["shared_key"]}),
    "shared_key"))
CASES.append((
    "duplicate section key is refused (the later section overwrites the earlier score)",
    "r10j-bad-dup-section",
    model("r10j-bad-dup-section", {"segment": SEG_BAD}, [
        one_section([base_question("q_a")], key="SAME"),
        one_section([base_question("q_b")], key="SAME"),
    ], constraints={"minAnswered": 1, "mandatory": ["q_a"]}),
    "SAME"))
CASES.append((
    "a typo'd selector field is refused (an ignored pin makes the model the wildcard default)",
    "r10j-bad-selector",
    good_model("r10j-bad-selector", {"segments": SEG_BAD}),
    "segments"))
CASES.append((
    "a payload with no modelKey is refused (an unnameable scorecard of record)",
    "r10j-bad-nokey",
    {k: v for k, v in good_model("x", {"segment": SEG_BAD}).items() if k != "modelKey"},
    "modelKey"))

# ---- weights that do not sum to what the payload declares
CASES.append((
    "section weights that do not sum to the payload's declared weightTotal are refused",
    "r10j-bad-weighttotal",
    model("r10j-bad-weighttotal", {"segment": SEG_BAD},
          [one_section([base_question()], key="A", weight=0.4),
           one_section([base_question("q_b")], key="B", weight=0.4)],
          weightTotal=1.0),
    "weightTotal"))
CASES.append((
    "parameter weights that do not sum to a section's declared weightTotal are refused",
    "r10j-bad-section-weighttotal",
    model("r10j-bad-section-weighttotal", {"segment": SEG_BAD}, [
        one_section([dropdown("qual_view", "A", 0.3, options=[opt("Strong", 80), opt("Weak", 40)]),
                     dropdown("qual_two", "B", 0.3, required=False,
                              options=[opt("Strong", 80), opt("Weak", 40)])],
                    weightTotal=1.0),
    ]),
    "SECTION_TOTAL_MARKER"))   # replaced below — the message names the section key

# ---- an identifier the engine cannot resolve
CASES.append((
    "a MODULE parameter source naming an unknown RATING datapoint is refused (closed key set)",
    "r10j-bad-module-rating",
    model("r10j-bad-module-rating", {"segment": SEG_BAD}, [one_section([
        number("qual_view", "Score", 1.0, [{"max": 2, "score": 90}, {"max": 99, "score": 30}],
               source={"kind": "MODULE", "ref": "RATING:CREDIT_SCORE"}),
    ])]),
    "RATING:CREDIT_SCORE"))
CASES.append((
    "a MODULE parameter source in an unknown NAMESPACE is refused",
    "r10j-bad-module-ns",
    model("r10j-bad-module-ns", {"segment": SEG_BAD}, [one_section([
        number("qual_view", "Score", 1.0, [{"max": 2, "score": 90}, {"max": 99, "score": 30}],
               source={"kind": "MODULE", "ref": "SPREAD:REVENUE"}),
    ])]),
    "SPREAD:REVENUE"))
CASES.append((
    "a visibleWhen guard referencing a parameter the model does not declare is refused",
    "r10j-bad-visiblewhen",
    model("r10j-bad-visiblewhen", {"segment": SEG_BAD}, [one_section([
        base_question(),
        dropdown("qual_two", "Conditional", 1.0, required=False,
                 options=[opt("Strong", 80), opt("Weak", 40)],
                 visibleWhen="mgmt_quality != 'Weak'"),
    ])]),
    "mgmt_quality"))
CASES.append((
    "a constraints.mandatory key the model does not declare is refused (never enforced)",
    "r10j-bad-mandatory",
    model("r10j-bad-mandatory", {"segment": SEG_BAD}, [one_section([base_question()])],
          constraints={"minAnswered": 1, "mandatory": ["not_a_parameter"]}),
    "not_a_parameter"))

# ---- band tables: non-monotonic / overlap / gap
CASES.append((
    "a non-monotonic scoreBands table is refused (the later band is unreachable)",
    "r10j-bad-band-order",
    model("r10j-bad-band-order", {"segment": SEG_BAD}, [one_section([
        number("qual_view", "Net leverage", 1.0,
               [{"max": 3.5, "score": 60}, {"max": 2.0, "score": 90}, {"max": 99, "score": 30}]),
    ])]),
    "qual_view"))
CASES.append((
    "an overlapping scoreBands table is refused (two bands on the same threshold)",
    "r10j-bad-band-overlap",
    model("r10j-bad-band-overlap", {"segment": SEG_BAD}, [one_section([
        number("qual_view", "Net leverage", 1.0,
               [{"max": 2.0, "score": 90}, {"max": 2.0, "score": 60}, {"max": 99, "score": 30}]),
    ])]),
    "qual_view"))
CASES.append((
    "a composite ladder with two bands on one cut-point is refused (OVERLAP)",
    "r10j-bad-ladder-overlap",
    good_model("r10j-bad-ladder-overlap", {"segment": SEG_BAD},
               scoring={"bands": [{"band": "STRONG", "min": 67}, {"band": "GOOD", "min": 67},
                                  {"band": "WEAK", "min": 0}]}),
    "GOOD"))
CASES.append((
    "a composite ladder with no floor band is refused (GAP -> the engine's literal \"WEAK\")",
    "r10j-bad-ladder-gap",
    good_model("r10j-bad-ladder-gap", {"segment": SEG_BAD},
               scoring={"bands": [{"band": "EXCELLENT", "min": 67}, {"band": "GOOD", "min": 45}]}),
    "GAP"))

# ---- a parameter that is weighted but can never score
CASES.append((
    "a weighted DROPDOWN with no options is refused (weighted, never scored)",
    "r10j-bad-nooptions",
    model("r10j-bad-nooptions", {"segment": SEG_BAD},
          [one_section([dropdown("qual_view", "Credit view", 1.0)])]),
    "qual_view"))
CASES.append((
    "optionsFromMaster naming a master type with no ACTIVE record is refused (zero options)",
    "r10j-bad-optionsmaster",
    model("r10j-bad-optionsmaster", {"segment": SEG_BAD}, [one_section([
        dropdown("qual_view", "Credit view", 1.0, optionsFromMaster="R10J_NO_SUCH_MASTER"),
    ])]),
    "R10J_NO_SUCH_MASTER"))
CASES.append((
    "a WEIGHTED master-driven dropdown whose option master carries no numeric score is refused "
    "(the renderer awards 0 for a non-numeric score, so every option scores 0 and the weighted "
    "parameter can only ever contribute a constant 0)",
    "r10j-bad-optionmaster-noscore",
    model("r10j-bad-optionmaster-noscore", {"segment": SEG_BAD}, [one_section([
        base_question(),
        dropdown("master_view", "Master-driven view", 1.0, required=False,
                 optionsFromMaster=OPT_NOSCORE),
    ])]),
    OPT_NOSCORE))
CASES.append((
    "constraints.minAnswered above the parameter count is refused (unconfirmable model)",
    "r10j-bad-minanswered",
    model("r10j-bad-minanswered", {"segment": SEG_BAD}, [one_section([base_question()])],
          constraints={"minAnswered": 9, "mandatory": ["qual_view"]}),
    "minAnswered"))

# ---- scale: off-ladder PD / grade, inverted PD, claimed-but-missing mapping
CASES.append((
    "a model-level PD off the probability scale is refused",
    "r10j-bad-modelpd",
    good_model("r10j-bad-modelpd", {"segment": SEG_BAD}, scale={"modelPd": 1.4}),
    "modelPd"))
CASES.append((
    "a standardised-scale grade off the master ladder is refused",
    "r10j-bad-grade",
    good_model("r10j-bad-grade", {"segment": SEG_BAD}, scale={"standardised": [
        {"band": "STRONG", "grade": "AA+"}, {"band": "ADEQUATE", "grade": "BBB"},
        {"band": "WEAK", "grade": "B"}]}),
    "AA+"))
CASES.append((
    "a standardised-scale PD ladder that INVERTS as the grade worsens is refused",
    "r10j-bad-pdladder",
    good_model("r10j-bad-pdladder", {"segment": SEG_BAD}, scale={"standardised": [
        {"band": "STRONG", "grade": "A", "pd": 0.0400},
        {"band": "ADEQUATE", "grade": "BBB", "pd": 0.0030},
        {"band": "WEAK", "grade": "B", "pd": 0.0350}]}),
    "PD ladder"))
CASES.append((
    "a standardised scale that CLAIMS a mapping but leaves a declared band unmapped is refused",
    "r10j-bad-scale-partial",
    good_model("r10j-bad-scale-partial", {"segment": SEG_BAD}, scale={"standardised": [
        {"band": "STRONG", "grade": "A"}, {"band": "ADEQUATE", "grade": "BBB"}]}),
    "WEAK"))
CASES.append((
    "an external-agency scale that names an agency but supplies no mapping is refused",
    "r10j-bad-agency-nomapping",
    good_model("r10j-bad-agency-nomapping", {"segment": SEG_BAD},
               scale={"externalAgency": {"agency": "SP"}}),
    "mapping"))
CASES.append((
    "an external-agency scale that names no agency at all is refused",
    "r10j-bad-agency-noname",
    good_model("r10j-bad-agency-noname", {"segment": SEG_BAD},
               scale={"externalAgency": {"mapping": [{"grade": "A", "agencyGrade": "A"}]}}),
    "agency"))
CASES.append((
    "an external-agency scale naming an agency with no master record is refused",
    "r10j-bad-agency-unknown",
    good_model("r10j-bad-agency-unknown", {"segment": SEG_BAD}, scale={
        "standardised": [{"band": "STRONG", "grade": "A"}, {"band": "ADEQUATE", "grade": "BBB"},
                         {"band": "WEAK", "grade": "B"}],
        "externalAgency": {"agency": "R10J_NO_SUCH_AGENCY",
                           "mapping": [{"grade": "A", "agencyGrade": "A"}]}}),
    "R10J_NO_SUCH_AGENCY"))
CASES.append((
    "an agency grade that is not on that agency's published scale is refused",
    "r10j-bad-agency-grade",
    good_model("r10j-bad-agency-grade", {"segment": SEG_BAD}, scale={
        "standardised": [{"band": "STRONG", "grade": "A"}, {"band": "ADEQUATE", "grade": "BBB"},
                         {"band": "WEAK", "grade": "B"}],
        "externalAgency": {"agency": "SP", "mapping": [
            {"grade": "A", "agencyGrade": "R10J-NOT-A-GRADE"},
            {"grade": "BBB", "agencyGrade": "BBB"}, {"grade": "B", "agencyGrade": "B"}]}}),
    "R10J-NOT-A-GRADE"))
CASES.append((
    "an external-agency scale that leaves a standardised grade unmapped is refused",
    "r10j-bad-agency-partial",
    good_model("r10j-bad-agency-partial", {"segment": SEG_BAD}, scale={
        "standardised": [{"band": "STRONG", "grade": "A"}, {"band": "ADEQUATE", "grade": "BBB"},
                         {"band": "WEAK", "grade": "B"}],
        "externalAgency": {"agency": "SP", "mapping": [
            {"grade": "A", "agencyGrade": "A"}, {"grade": "BBB", "agencyGrade": "BBB"}]}}),
    "'B'"))

for name, key, payload, fragment in CASES:
    # The section-level weightTotal message names the section key rather than a literal.
    if fragment == "SECTION_TOTAL_MARKER":
        fragment = "OVERALL"
    before = history_len(key)
    st, body = submit(key, payload)
    text = msg(body)
    check(name, st == 400 and fragment in text, f"HTTP {st} {text[:400]}")
    check(f"  … and nothing was persisted for {key} (no silent repair, no pending record)",
          history_len(key) == before, f"{before} -> {history_len(key)}")


# ============================================================ 2. the dry-run gate
print("\n== 2. The builder's pre-submit gate is the SAME validator, and writes nothing ==")
probe_key, probe_payload, probe_fragment = CASES[0][1], CASES[0][2], CASES[0][3]
st, rep = call("POST", "/config/api/models/validate",
               {"recordKey": probe_key, "payload": probe_payload})
rep = must(st, rep, "dry-run validate (malformed)")
check("the dry run reports NOT ok with the same finding the submit refused on",
      rep.get("ok") is False and any(probe_fragment in e for e in rep.get("errors") or []),
      str(rep)[:400])
check("the dry run wrote nothing (no record on that key)", history_len(probe_key) == 0,
      str(history_len(probe_key)))

st, rep_ok = call("POST", "/config/api/models/validate",
                  {"recordKey": "r10j-dryrun-ok", "payload": good_model("r10j-dryrun-ok",
                                                                       {"segment": SEG_OK})})
rep_ok = must(st, rep_ok, "dry-run validate (well-formed)")
check("a well-formed model dry-runs clean (ok, no errors)",
      rep_ok.get("ok") is True and not rep_ok.get("errors"), str(rep_ok)[:300])

# A finding that config-service CANNOT prove is a WARNING, never a refusal: a RATIO ref may be
# supplied by whichever FINANCIAL_TEMPLATE resolves for the borrower, which config cannot see.
tmpl_ratio = model("r10j-warn-ratio", {"segment": SEG_OK}, [one_section([
    number("qual_view", "Segment ratio", 1.0, [{"max": 2, "score": 90}, {"max": 99, "score": 30}],
           source={"kind": "MODULE", "ref": "RATIO:R10J_TEMPLATE_RATIO"}),
])])
st, rep_warn = call("POST", "/config/api/models/validate",
                    {"recordKey": "r10j-warn-ratio", "payload": tmpl_ratio})
rep_warn = must(st, rep_warn, "dry-run validate (template ratio)")
check("an unrecognised RATIO ref is a WARNING, not a refusal (a template may supply it)",
      rep_warn.get("ok") is True
      and any("R10J_TEMPLATE_RATIO" in w for w in rep_warn.get("warnings") or []),
      str(rep_warn)[:400])
st, accepted = submit("r10j-warn-ratio", tmpl_ratio)
check("  … and it genuinely submits (the CAM-format packs source ratios exactly this way)",
      st == 200 and accepted.get("status") == "PENDING_APPROVAL", f"HTTP {st} {msg(accepted)[:200]}")
if st == 200:
    call("POST", f"/config/api/masters/records/{accepted['id']}/reject", actor=CHECKER)

# The closed key sets the validator copies from risk-service's ModuleSourceResolver must accept
# every key that resolver actually knows — otherwise the copy has drifted and a legitimate
# model is being refused.
closed = model("r10j-closed-keys", {"segment": SEG_OK}, [one_section([
    base_question(),
] + [dropdown(f"rating_{k.lower()}", f"Rating {k}", 0.0, required=False,
              options=[opt("Strong", 80), opt("Weak", 40)],
              source={"kind": "MODULE", "ref": f"RATING:{k}"})
     for k in ("GRADE", "MODEL_GRADE", "PD", "LGD", "EAD")]
  + [dropdown(f"deal_{k.lower()}", f"Deal {k}", 0.0, required=False,
              options=[opt("Strong", 80), opt("Weak", 40)],
              source={"kind": "MODULE", "ref": f"DEAL:{k}"})
     for k in ("SEGMENT", "JURISDICTION", "FACILITY_TYPE", "AMOUNT", "TENOR", "SECURED",
               "COLLATERAL_VALUE", "COLLATERAL_COVERAGE")])],
                constraints={"minAnswered": 1, "maxAnswered": 40, "mandatory": ["qual_view"]})
st, rep_closed = call("POST", "/config/api/models/validate",
                      {"recordKey": "r10j-closed-keys", "payload": closed})
rep_closed = must(st, rep_closed, "dry-run validate (closed key sets)")
check("every RATING / DEAL datapoint the engine's resolver knows is accepted (no copy drift)",
      rep_closed.get("ok") is True, str(rep_closed.get("errors"))[:400])


# ---- master-driven option lists: the RENDERED list, not just "some ACTIVE record exists".
def opt_master_model(key, weight, master_type):
    return model(key, {"segment": SEG_OK}, [one_section([
        base_question(),
        dropdown("master_view", "Master-driven view", weight, required=False,
                 optionsFromMaster=master_type),
    ])])


def dry_run(key, payload, label):
    st_, rep_ = call("POST", "/config/api/models/validate", {"recordKey": key, "payload": payload})
    return must(st_, rep_, label)


rep_ms = dry_run("r10j-optmaster-weighted", opt_master_model("r10j-optmaster-weighted", 1.0,
                                                             OPT_NOSCORE),
                 "dry-run validate (weighted dropdown over an unscored option master)")
check("a WEIGHTED master-driven dropdown over an option master that scores NOTHING is an ERROR — "
      "an ACTIVE record proves the list renders, not that it can score",
      rep_ms.get("ok") is False
      and any(OPT_NOSCORE in e and "weight" in e for e in rep_ms.get("errors") or []),
      str(rep_ms)[:500])

# The SAME unscored option master at weight 0 is a legitimate CAPTURE-only parameter — the answer
# is recorded and never scored — so it must be REPORTED, never refused. Erroring on "no ACTIVE
# record carries a score" alone would reject that real shape.
rep_cap = dry_run("r10j-optmaster-capture", opt_master_model("r10j-optmaster-capture", 0.0,
                                                             OPT_NOSCORE),
                  "dry-run validate (capture-only dropdown over an unscored option master)")
check("  … while the SAME unscored option master at weight 0 is a WARNING and genuinely submits "
      "(a capture-only parameter is a real shape, not a defect)",
      rep_cap.get("ok") is True
      and any(OPT_NOSCORE in w for w in rep_cap.get("warnings") or []),
      str(rep_cap)[:500])
st, cap_sub = submit("r10j-optmaster-capture-" + STAMP,
                     opt_master_model("r10j-optmaster-capture-" + STAMP, 0.0, OPT_NOSCORE))
check("  … proven by the submit itself, not just the dry run",
      st == 200 and cap_sub.get("status") == "PENDING_APPROVAL", f"HTTP {st} {msg(cap_sub)[:200]}")
if st == 200:
    call("POST", f"/config/api/masters/records/{cap_sub['id']}/reject", actor=CHECKER)

# Two ACTIVE records rendering ONE option label: the scorer takes the FIRST label match, so the
# later record's score is unreachable. A WARNING rather than an error — a label collision needs
# two records carrying the same free-text payload label, since a label defaults to the record key,
# which is unique per type.
rep_dup = dry_run("r10j-optmaster-dup", opt_master_model("r10j-optmaster-dup", 1.0, OPT_DUPLABEL),
                  "dry-run validate (two option-master records, one label)")
check("two ACTIVE option-master records rendering ONE option label are reported (the later "
      "record's score is unreachable under first-match-wins)",
      rep_dup.get("ok") is True
      and any("Same view" in w for w in rep_dup.get("warnings") or []),
      str(rep_dup)[:500])

# The positive control: the shipped ESG_BAND option master DOES score every record, so the
# platform's own master-driven dropdown raises nothing at all.
rep_esg = dry_run("r10j-optmaster-esg", opt_master_model("r10j-optmaster-esg", 0.15, "ESG_BAND"),
                  "dry-run validate (shipped ESG_BAND option master)")
check("the shipped ESG_BAND option master (whose records DO carry scores) raises nothing",
      rep_esg.get("ok") is True
      and not any("ESG_BAND" in f for f in
                  (rep_esg.get("errors") or []) + (rep_esg.get("warnings") or [])),
      str(rep_esg)[:400])


# ---- the scoreBands DIRECTION heuristic: silent on a normal ladder, loud on an inverted one.
# The threshold-order errors have already forced 'max' tables ASCENDING and 'min' tables
# DESCENDING, which makes the FIRST band the tightest under either edge and the LAST the
# catch-all. So the suspicious shape is uniform in declaration order — the catch-all out-scoring
# the tightest band — and it must NOT be "the score rises with the metric value", which is every
# higher-is-better metric and describes the platform's own dscr / current_ratio /
# capacity_utilisation parameters.
DIRECTION_CASES = [
    ("a 'max' table scoring the tightest ceiling best is SILENT (lower-is-better, e.g. leverage)",
     [{"max": 2.0, "score": 90}, {"max": 3.5, "score": 60}, {"max": 99, "score": 30}], False),
    ("a 'min' table scoring the highest floor best is SILENT (higher-is-better, e.g. DSCR) — this "
     "is the shape the heuristic used to warn on, i.e. on every correct min table it ships",
     [{"min": 1.5, "score": 90}, {"min": 1.25, "score": 60}, {"min": 0, "score": 30}], False),
    ("a 'max' table whose CATCH-ALL band out-scores its tightest one WARNS",
     [{"max": 2.0, "score": 30}, {"max": 3.5, "score": 60}, {"max": 99, "score": 90}], True),
    ("a 'min' table whose CATCH-ALL band out-scores its tightest one WARNS",
     [{"min": 1.5, "score": 30}, {"min": 1.25, "score": 60}, {"min": 0, "score": 90}], True),
]
for di, (dname, dbands, want_warn) in enumerate(DIRECTION_CASES):
    dkey = f"r10j-direction-{di}"
    rep_d = dry_run(dkey, model(dkey, {"segment": SEG_OK}, [one_section([
        base_question(),
        number("ratio_probe", "Ratio", 1.0, dbands, required=False),
    ])]), f"dry-run validate (band direction {di})")
    warned = any("ratio_probe" in w and "scoreBands" in w for w in rep_d.get("warnings") or [])
    check(dname, rep_d.get("ok") is True and warned is want_warn,
          f"errors={rep_d.get('errors')} warnings={rep_d.get('warnings')}")

# A MIS-ORDERED table is already an ERROR, and the direction heuristic's whole premise (first band
# tightest, last band catch-all) is false once the order is illegal — so it must stay quiet rather
# than stack inverted advice on top of the refusal the author has to fix first. That suppression is
# a real line of code (`if (!orderOk) return;`) and this fixture has to be able to BREAK it.
#
# THE SCORES MUST ASCEND across the mis-ordered table, and that is the whole point of the shape
# below. This assertion was first written with scores 60 / 90 / 30, and an adversarial reviewer
# showed it COULD NOT FAIL: the heuristic fires on `scoreUp = last.score > first.score`, which for
# 60 -> 30 is false, so no direction warning would be emitted whether the guard existed or not. The
# assertion passed while testing nothing. With 30 / 60 / 90, `scoreUp` is TRUE, so the guard is the
# only thing standing between this table and a spurious direction warning — delete the guard and
# this assertion goes red, which is what an assertion is for.
rep_mis = dry_run("r10j-direction-misordered", model(
    "r10j-direction-misordered", {"segment": SEG_OK}, [one_section([
        base_question(),
        number("ratio_probe", "Ratio", 1.0,
               [{"max": 3.5, "score": 30}, {"max": 2.0, "score": 60}, {"max": 99, "score": 90}],
               required=False),
    ])]), "dry-run validate (mis-ordered band table, ascending scores)")
check("a MIS-ORDERED band table is refused on the ORDER alone, with no direction advice stacked "
      "on top of it (the heuristic assumes the legal order, so it would invert)",
      rep_mis.get("ok") is False
      and any("ratio_probe" in e for e in rep_mis.get("errors") or [])
      and not any("ratio_probe" in w and "scoreBands" in w for w in rep_mis.get("warnings") or []),
      f"errors={rep_mis.get('errors')} warnings={rep_mis.get('warnings')}")
# The positive control for the same guard: identical ASCENDING scores on a LEGALLY ordered table DO
# earn the direction warning. Without this pair, "no warning" above is indistinguishable from "this
# validator never warns".
rep_asc = dry_run("r10j-direction-ascending", model(
    "r10j-direction-ascending", {"segment": SEG_OK}, [one_section([
        base_question(),
        number("ratio_probe", "Ratio", 1.0,
               [{"max": 2.0, "score": 30}, {"max": 3.5, "score": 60}, {"max": 99, "score": 90}],
               required=False),
    ])]), "dry-run validate (legal order, ascending scores)")
check("...while the SAME ascending scores on a LEGALLY ordered table DO earn the direction warning "
      "— so the silence above is the guard, not a validator that never warns",
      not any("ratio_probe" in e for e in rep_asc.get("errors") or [])
      and any("ratio_probe" in w and "scoreBands" in w for w in rep_asc.get("warnings") or []),
      f"errors={rep_asc.get('errors')} warnings={rep_asc.get('warnings')}")


# ============================================================ 3. a valid model, governed
print("\n== 3. A valid model — with a full rating scale — submits, needs a DIFFERENT checker ==")
GOOD_KEY = "r10j-good-" + STAMP
good = good_model(GOOD_KEY, {"segment": SEG_OK}, scale={
    "modelPd": 0.012,
    "standardised": [{"band": "STRONG", "grade": "A", "pd": 0.0010},
                     {"band": "ADEQUATE", "grade": "BBB", "pd": 0.0030},
                     {"band": "WEAK", "grade": "B", "pd": 0.0350}],
    "externalAgency": {"agency": "SP", "mapping": [
        {"grade": "A", "agencyGrade": "A"}, {"grade": "BBB", "agencyGrade": "BBB"},
        {"grade": "B", "agencyGrade": "B"}]}})
check("the shipped SP scale really carries the grades this model maps to (governed, not free text)",
      all(g in SP_SCALE for g in ("A", "BBB", "B")), str(SP_SCALE))
st, sub = submit(GOOD_KEY, good, comment="R10-J: author the probe scorecard")
sub = must(st, sub, "submit the valid model")
check("a valid model with model-level PD + standardised + agency scale submits PENDING_APPROVAL",
      sub.get("status") == "PENDING_APPROVAL", str(sub.get("status")))
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MAKER)
check("self-approval is blocked (SoD) -> 403", st == 403, f"HTTP {st} {msg(self_ap)[:200]}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
check("a DIFFERENT named checker approves -> ACTIVE",
      st == 200 and ap.get("status") == "ACTIVE" and ap.get("checker") == CHECKER,
      f"HTTP {st} {msg(ap)[:200]}")
st, r_ok = resolve("IN-RBI", None, SEG_OK)
check("the newly-approved model now RESOLVES for its selector",
      st == 200 and r_ok["payload"]["modelKey"] == GOOD_KEY, f"HTTP {st} {r_ok}")
check("  … and its scale mapping survived the round trip byte-for-byte",
      st == 200 and r_ok["payload"].get("scale") == good["scale"],
      str((r_ok or {}).get("payload", {}).get("scale")))


# ============================================================ 4. the repository read surface
print("\n== 4. The model repository — selector · version · status · WHERE each model resolves ==")
rows = repository()
row = repo_row(rows, GOOD_KEY)
check("the authored model appears in the repository with its selector and version",
      row is not None and row["version"] == 1 and f"segment={SEG_OK}" in row["targets"],
      str(row)[:400] if row else "missing")
check("the repository says WHERE it resolves — live for its own profile",
      row is not None and row["live"] is True and f"segment={SEG_OK}" in row["resolvesFor"],
      str((row or {}).get("resolvesFor")))
check("the repository counts its components (scored parameters / sections)",
      row is not None and row["scoredParameterCount"] == 1 and row["sectionCount"] == 1,
      str(row)[:200] if row else "missing")
check("the repository shows the scale claims it carries",
      row is not None and row["standardisedScale"] is True and row["externalAgency"] == "SP",
      str(row)[:200] if row else "missing")
check("the repository carries the maker-checker pair (governance is visible, not implied)",
      row is not None and row["maker"] == MAKER and row["checker"] == CHECKER,
      str((row or {}).get("maker")) + " -> " + str((row or {}).get("checker")))
check("the shipped platform models are in the repository and marked live",
      any(r["recordKey"] == "corporate-rating-v1" and r["live"] for r in rows),
      str([r["recordKey"] for r in rows if r["status"] == "ACTIVE"])[:300])

# THE REAL GUARD ON THE GATE'S OWN HEURISTICS: a governance product must not report findings
# against its OWN correct shipped scorecards. The scoreBands direction warning was inverted for
# every 'min' table, so dscr / current_ratio / capacity_utilisation each warned spuriously and this
# very table showed "2 finding(s)" against corporate-rating-v1 and "3 finding(s)" against
# corporate-rating-mfg-v1 — a gate crying wolf at the platform teaches an author to ignore it.
SHIPPED_MODELS = ["corporate-rating-v1", "corporate-rating-mfg-v1", "sme-rating-v1"]
for shipped in SHIPPED_MODELS:
    srow = repo_row(rows, shipped)
    check(f"the shipped model {shipped} carries ZERO findings from the platform's own authoring "
          f"gate (errors AND warnings)",
          srow is not None and len(srow["findings"] or []) == 0,
          str((srow or {}).get("findings"))[:400] if srow else "missing")

# A PENDING definition. The old assertion here was `all(live is False for non-ACTIVE rows)`, which
# is vacuous twice over: under the exact regression it guards (the listing switching to a
# status-filtered ACTIVE query) the generator is EMPTY so all() is True, and `live` cannot be true
# for a non-ACTIVE row by construction (row() computes live only when the status is ACTIVE). So
# author a PENDING row on purpose and assert its PRESENCE, plus the rendering that is genuinely
# derived — resolvesFor naming the STATUS as the reason rather than a selector.
PENDING_KEY = "r10j-pending-" + STAMP
st, pend = submit(PENDING_KEY, good_model(PENDING_KEY, {"segment": SEG_PEND}))
pend = must(st, pend, "submit the PENDING probe (deliberately left unapproved)")
check("the PENDING probe really is PENDING_APPROVAL (the fixture the next three checks need)",
      pend.get("status") == "PENDING_APPROVAL", str(pend.get("status")))
rows_p = repository()
prow = repo_row(rows_p, PENDING_KEY, status="PENDING_APPROVAL")
non_active = [r for r in rows_p if r["status"] != "ACTIVE"]
check("a PENDING definition is PRESENT in the repository, not silently omitted (the listing is "
      "over ALL statuses, not a status-filtered ACTIVE query)",
      prow is not None,
      str([(r["recordKey"], r["status"]) for r in non_active])[:300])
check("  … and it is reported as not resolvable, with resolvesFor naming the STATUS as the reason "
      "rather than a selector or a shadowing record",
      prow is not None and prow["live"] is False
      and "PENDING_APPROVAL" in (prow["resolvesFor"] or "")
      and not prow["shadowedBy"],
      str((prow or {}).get("resolvesFor")))
check("  … and no non-ACTIVE definition claims to be live — asserted over a NON-EMPTY set, so the "
      "check cannot pass by having nothing to check",
      len(non_active) > 0 and all(r["live"] is False for r in non_active),
      f"{len(non_active)} non-ACTIVE row(s): "
      + str([(r["recordKey"], r["status"], r["live"]) for r in non_active])[:300])


# ============================================================ 5. an ambiguous selector is surfaced
print("\n== 5. A selector that would TIE with a live model is surfaced, not resolved silently ==")
TIE_A, TIE_B = "r10j-tie-a-" + STAMP, "r10j-tie-b-" + STAMP
publish(TIE_A, good_model(TIE_A, {"segment": SEG_TIE}))
# Preview the selector TIE_B will ACTUALLY be published with — segment only. Supplying
# jurisdiction as well made the prospective selector two fields against TIE_A's one, so the
# resolver correctly answered WINS_MORE_SPECIFIC and the "tie" this section exists to prove could
# never appear. An equal-specificity tie needs the same field COUNT, which is exactly the case
# ModelResolveService breaks with its documented segment > sector > jurisdiction precedence.
st, pre = call("GET", f"/config/api/models/selector-preview?segment={SEG_TIE}"
                      f"&recordKey={TIE_B}")
pre = must(st, pre, "selector preview (tie)")
check("BEFORE the submit, the preview reports the selector as a TIE",
      pre.get("outcome") == "TIE" and pre.get("ambiguous") is True, str(pre)[:400])
check("  … naming the model it would tie with, and the resolver's own separation rule",
      any(TIE_A in t for t in pre.get("tiedWith") or [])
      and "record-key order" in (pre.get("message") or ""), str(pre)[:500])
check("  … and naming what resolves for that profile today",
      pre.get("resolvesTodayModelKey") == TIE_A, str(pre.get("resolvesTodayModelKey")))

st, pre_specific = call("GET", f"/config/api/models/selector-preview?jurisdiction=IN-RBI"
                               f"&segment={SEG_TIE}&sector=R10J_TIE_SECTOR&recordKey={TIE_B}")
pre_specific = must(st, pre_specific, "selector preview (more specific)")
check("a MORE SPECIFIC selector previews as a clean win, not a tie",
      pre_specific.get("outcome") == "WINS_MORE_SPECIFIC" and pre_specific.get("ambiguous") is False,
      str(pre_specific)[:400])

# The tie is a configuration smell, not an error: authoring it is allowed and the resolver still
# answers. What must NOT happen is that nobody is told.
publish(TIE_B, good_model(TIE_B, {"segment": SEG_TIE}))
st, r_tie = resolve("IN-RBI", None, SEG_TIE)
check("the resolver still answers 200 for the ambiguous profile (it never throws on a smell)",
      st == 200 and r_tie["payload"]["modelKey"] in (TIE_A, TIE_B), f"HTTP {st} {r_tie}")
rows = repository()
row_a, row_b = repo_row(rows, TIE_A), repo_row(rows, TIE_B)
check("the repository flags BOTH tied models as sharing one selector",
      row_a is not None and row_b is not None
      and any(TIE_B in t for t in row_a["tiedWith"]) and any(TIE_A in t for t in row_b["tiedWith"]),
      f"{(row_a or {}).get('tiedWith')} / {(row_b or {}).get('tiedWith')}")
check("  … with the resolver's WARN rendered as a note naming the ambiguity",
      row_a is not None and any("Ambiguous" in n for n in row_a["notes"]),
      str((row_a or {}).get("notes"))[:300])
check("  … and exactly ONE of them is live; the other is reported as shadowed, not silently inert",
      row_a is not None and row_b is not None
      and (row_a["live"] != row_b["live"])
      and (row_a["shadowedBy"] or row_b["shadowedBy"]),
      f"live={(row_a or {}).get('live')}/{(row_b or {}).get('live')} "
      f"shadowedBy={(row_a or {}).get('shadowedBy')}/{(row_b or {}).get('shadowedBy')}")

# Editing the model that is ALREADY live for its own profile is the most common action on this
# screen, and the resolver answers it with the record being edited: it filters on ACTIVE +
# selector match and knows nothing about a prospective version. So the verdict has to test the
# winner for SELF-IDENTITY — on (recordKey, jurisdiction), the master engine's own line identity,
# because a prospective record has no id yet — or re-publishing the live scorecard is reported as
# shadowed BY ITSELF, "authored but inert for that profile", on the one surface whose entire
# purpose is stopping a mis-authored selector. That is not cosmetic: an author "fixing" the false
# warning by pinning extra selector fields would change which scorecard resolves.
st, pre_same = call("GET", f"/config/api/models/selector-preview?segment={SEG_OK}"
                           f"&recordKey={GOOD_KEY}")
pre_same = must(st, pre_same, "selector preview (own record, own selector)")
check("re-publishing a record on its EXACT live selector is REPUBLISHES_SELF — never SHADOWED, "
      "because the incumbent it would be 'shadowed by' IS itself",
      pre_same.get("outcome") == "REPUBLISHES_SELF", str(pre_same)[:500])
check("  … and it names itself as what resolves today, with the message saying the coverage is "
      "kept when the new version supersedes it",
      pre_same.get("resolvesToday") == GOOD_KEY
      and "supersedes" in (pre_same.get("message") or "")
      and "keeps resolving" in (pre_same.get("message") or ""),
      str(pre_same)[:500])
check("  … with no tie and no ambiguity against itself",
      pre_same.get("ambiguous") is False and not pre_same.get("tiedWith"),
      str(pre_same.get("tiedWith")))

# The other half, and the reason "preserved" is not a safe blanket answer for a self-edit: the
# master engine supersedes the prior ACTIVE version on the same (key, jurisdiction) line, so a
# NARROWING selector LOSES the deals the live version matched and the new one does not. Saying
# coverage is preserved there would be the mirror-image wrong answer.
st, pre_self = call("GET", f"/config/api/models/selector-preview?jurisdiction=IN-RBI"
                           f"&segment={SEG_OK}&recordKey={GOOD_KEY}")
pre_self = must(st, pre_self, "selector preview (own record, narrowed selector)")
check("a self-edit is never reported as tying with ITSELF, whatever selector is being authored",
      pre_self.get("ambiguous") is False and not any(GOOD_KEY in t for t in pre_self.get("tiedWith") or []),
      str(pre_self)[:400])
check("  … and the preview knows which version the next submit would be",
      pre_self.get("prospectiveVersion") == 2, str(pre_self.get("prospectiveVersion")))
check("a self-edit that PINS MORE fields than the live version is NARROWS_OWN_COVERAGE — not a "
      "clean win, and not SHADOWED",
      pre_self.get("outcome") == "NARROWS_OWN_COVERAGE", str(pre_self)[:500])
check("  … and the message says the coverage is LOST for the deals the live version matched, "
      "naming the profile it targets today",
      "SUPERSEDES" in (pre_self.get("message") or "").upper()
      and "lose this model" in (pre_self.get("message") or "")
      and f"segment={SEG_OK}" in (pre_self.get("message") or ""),
      str(pre_self)[:600])


# ============================================================ 6. resolution semantics untouched
print("\n== 6. Resolution semantics are UNCHANGED — every pre-existing selector is byte-identical ==")
for (jur, sec, seg), before in baseline.items():
    st, r = resolve(jur, sec, seg)
    after = json.dumps({"recordKey": r["recordKey"], "version": r["version"],
                        "payload": r["payload"]}, sort_keys=True) if st == 200 else f"HTTP {st}"
    check(f"resolve(jurisdiction={jur}, sector={sec}, segment={seg}) byte-identical to baseline",
          after == before,
          f"{before[:160]} -> {after[:160]}")


# ============================================================ 7. closing invariants
print("\n== 7. CLOSING INVARIANTS — authoring a scoring model does not re-grade the book ==")
det1 = det_snapshot(ref)
check("authoritative rating (modelGrade / finalGrade / PD) byte-identical across the whole run",
      det1 is not None and det0 is not None
      and (det1["modelGrade"], det1["finalGrade"], det1["pd"])
      == (det0["modelGrade"], det0["finalGrade"], det0["pd"]),
      f"{det0} -> {det1}")
check("booked capital (RWA / capital required) byte-identical",
      det1 is not None and det0 is not None
      and (det1["rwa"], det1["capitalRequired"]) == (det0["rwa"], det0["capitalRequired"]),
      f"{det0} -> {det1}")
check("pricing of record (recommended rate) byte-identical",
      det1 is not None and det0 is not None
      and det1["recommendedRate"] == det0["recommendedRate"],
      f"{det0} -> {det1}")

st, view = call("GET", f"/risk/api/risk/{ref}/model")
check("the deal still resolves the model it always did (a probe-segment model never touches it)",
      st == 200 and view.get("modelKey") == "corporate-rating-mfg-v1",
      f"HTTP {st} {(view or {}).get('modelKey')}")
check("  … and the model engine stays advisory with the grade unchanged",
      st == 200 and view.get("advisory") is True and view.get("gradeUnchanged") is True,
      str({k: view.get(k) for k in ("advisory", "gradeUnchanged")} if st == 200 else st))

print(f"\n== model repository / builder e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
