#!/usr/bin/env python3
"""
The AI boundary on the path that sets the GRADE OF RECORD — e2e (unit 1).

A MODEL_DEFINITION flagged `ratingModelOfRecord: true` promotes a CONFIRMED model
instance's composite to the AUTHORITATIVE grade (risk-service RiskService.rate ->
modelOfRecordInstance). That makes the scoring model's composite credit-consequential, and
CLAUDE.md states flatly that AI "never produces credit-consequential figures or decisions".

THE DEFECT THIS SUITE EXISTS TO CATCH. `/model/suggest` wrote its AI answers straight onto
real `model_answers` rows; the scorer was handed only a `questionKey -> value` map and never
the per-answer `source`, so an AI answer and a human answer scored identically; and
`/model/confirm` validated completeness without requiring a single human-sourced answer.
A pure `suggest -> confirm -> rate` therefore set the authoritative grade with no human
having answered anything. NOTHING covered that sequence.

WHAT IS ASSERTED, and what would have to break for each to fail:
  1. The probe definition really is `ratingModelOfRecord` — asserted on the resolved payload
     AND on the rendered model view. Without this the rest of the suite could pass against a
     merely-advisory model and prove nothing; if the flag stops being honoured the check fails.
  2. `/suggest` really does produce a machine recommendation on the scored question (source
     HEURISTIC — StandaloneScorer calls no model, and the trail says so,
     a recommended value, a grounded rationale). This is the non-vacuity guard: if the
     recommender ever stopped firing, sections 4-5 would be trivially true, so they are
     fenced by this.
  3. A recommendation is NOT an answer: its `score` is null, the question is `held`, and the
     COMPOSITE IS WITHHELD (0 / band "HELD" / compositeHeld true) rather than computed from a
     partial answer set. Fails the moment an AI value is let back into the scored set.
  4. `/model/confirm` on a pure-AI instance is refused with 403 (forbiddenAutonomy) — not 400.
     Section 9 confirms the SAME endpoint answers 400 for an ordinary unmet constraint, so the
     403 is specifically the autonomy boundary and not a blanket refusal.
  5. THE MISSING SAFETY ASSERTION: re-rating after the pure-AI run leaves the grade of record
     BYTE-IDENTICAL (finalGrade, pd and modelScore all equal to the pre-suggest snapshot,
     gradeSource still SCORECARD, no modelOfRecord provenance). This is the assertion that
     fails on the pre-fix code, where the AI composite became the grade.
  6. A named human ADOPTING the recommendation DOES let it through: the row becomes HUMAN with
     `adoptedBy` stamped, the composite computes to the option's own score, and after a second
     human confirms, the rating flips to MODEL_OF_RECORD with the composite's grade. Section 5
     would otherwise be unfalsifiable "unchanged because the feature is dead" — section 8 proves
     the feature is alive, so section 5's unchanged is a governed unchanged.
  7. SoD: the human who adopted may not also confirm (403). Section 10 proves this is scoped to
     ADOPTION — a purely human-answered model is still confirmable by the analyst who answered it.
  8. `/suggest` never overwrites a named human's answer (section 10).
  9. NO CALL ORDER SILENTLY MOVES THE GRADE OF RECORD (section 8b, docs/KNOWN-DEFECTS.md D4).
     Every mutating path set status = "DRAFT" unconditionally, so running Auto-score on the
     CONFIRMED instance section 8 just made the grade of record set it back to DRAFT and the next
     `/rate` dropped the authoritative grade to the scorecard — silently, with the old confirmedBy
     still reported. Now `/suggest` and `/resolve` REFUSE 409 on a CONFIRMED instance (an
     engine-stamped refresh cannot carry accountability for destroying a sign-off, and `/resolve`
     carries no `X-Actor` at all), while a named human's own `/answer` / `/adopt` / `/discard`
     clears the sign-off and stamps `MODEL_CONFIRMATION_WITHDRAWN` against them. Asserted in both
     directions: the refusals leave grade/pd/modelScore byte-identical, and the audited withdrawal
     really does drop the grade to the scorecard — so the refusals are load-bearing, not decorative,
     and no deal is trapped (Auto-score works again once the confirmation is withdrawn).

REPEATABILITY (this suite must pass twice against one database):
  * The MODEL_DEFINITION is authored under a FIXED recordKey with a FIXED selector. Master
    records cannot be deleted, but approve() supersedes the prior ACTIVE record of the same
    (type, key, jurisdiction), so a second run leaves exactly ONE active record — v2 of the same
    key, with the identical payload. No assertion is pinned to a version number. A per-run
    STAMPED key would be wrong here: it would leave two active records tied on one selector and
    the resolver would pick between them by recordKey order.
  * The selector pins (segment=PROJECT_FINANCE, sector=METALS_MINING), a pair no other suite
    authors a model for, so this suite cannot change which scorecard any other deal resolves —
    and two pinned fields out-rank every shipped wildcard/single-field definition.
  * Counterparties/applications are created fresh per run and every figure asserted is derived
    from the deal under test, never from a count or a global.
  * The composite is made deterministic by giving the probe question a SINGLE option: whatever
    score the advisory recommender returns, `closestOption` can only choose that one, so the
    adopted composite is exactly 40 -> MasterScale CCC on every run and the suite does not
    depend on StandaloneScorer's internals.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

MODEL_KEY = "u1-mor-gate-v1"
SEGMENT = "PROJECT_FINANCE"
SECTOR = "METALS_MINING"
QKEY = "ai_view"
# The probe question's single option. One option makes the recommended value — and therefore the
# adopted composite — independent of the advisory recommender's arithmetic.
OPTION_LABEL = "Weak"
OPTION_SCORE = 40
# MasterScale.fromScore(40) — the grade the adopted composite must map to.
OPTION_GRADE = "CCC"

ANALYST = "risk.analyst"       # runs /suggest and ADOPTS
OFFICER = "credit.officer"     # the second human who may CONFIRM
MAKER = "master.maker"
CHECKER = "master.checker"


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


def line(v):
    return {"value": v, "sourceDocument": "mor.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def deal(suffix):
    """A rated-ready deal on the probe selector (cp -> app -> spread -> confirm). NOT rated."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"MorGate {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"MORG{suffix}", "jurisdiction": "IN-RBI",
        "segment": SEGMENT, "sector": SECTOR, "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": SEGMENT, "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True},
        actor="rm.user")
    ref = must(st, app, f"app {suffix}")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    # A SECOND human: confirmSpread enforces maker != checker. This call was unchecked and
    # analyst.user authored the spread above, so it was silently 403-ing and leaving every
    # fixture unconfirmed -- invisible here only because this probe model has no
    # spread-derived parameter. must() so a future one cannot inherit the same blind spot.
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.head"), f"spread confirm {suffix}")
    return ref


def publish_model():
    """Author the model-of-record probe definition through maker-checker and activate it."""
    payload = {
        "modelKey": MODEL_KEY,
        "displayName": "Model-of-record AI-boundary probe",
        "selector": {"segment": SEGMENT, "sector": SECTOR},
        "ratingModelOfRecord": True,
        "constraints": {"minAnswered": 1, "mandatory": [QKEY]},
        "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 46},
                              {"band": "WEAK", "min": 0}]},
        "sections": [{"key": "OVERALL", "kind": "QUALITATIVE", "label": "Overall", "weight": 1.0,
                      "questions": [{"key": QKEY, "type": "DROPDOWN", "label": "Credit view",
                                     "weight": 1.0, "required": True,
                                     "options": [{"label": OPTION_LABEL, "score": OPTION_SCORE}]}]}],
    }
    st, sub = call("POST", "/config/api/masters/MODEL_DEFINITION",
                   {"recordKey": MODEL_KEY, "payload": payload}, actor=MAKER)
    sub = must(st, sub, "submit " + MODEL_KEY)
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    must(st, ap, "approve " + MODEL_KEY)


def question(view, key=QKEY):
    for s in view.get("sections") or []:
        for qq in s.get("questions") or []:
            if qq.get("key") == key:
                return qq
    return {}


def source_of(rating):
    return (rating.get("scoreBreakdown") or {}).get("gradeSource")


def events(ref):
    st, evs = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
    return evs if st == 200 and isinstance(evs, list) else []


# ============================================================ 0. fixtures
print("== 0. Fixtures: the model-of-record probe definition + two deals on its selector ==")
publish_model()
ref_a = deal("A")
ref_b = deal("B")
# A deal no /suggest ever touches, for section 10: "a slot a machine never spoke to".
ref_c = deal("C")


# ============================================================ 1. the definition really is of-record
print("\n== 1. The probe definition resolves AND is flagged rating-model-of-record ==")
st, resolved = call(
    "GET", f"/config/api/models/resolve?jurisdiction=IN-RBI&sector={SECTOR}&segment={SEGMENT}")
resolved = must(st, resolved, "resolve probe selector")
check("the probe selector resolves the probe definition",
      resolved["payload"]["modelKey"] == MODEL_KEY, str(resolved["payload"].get("modelKey")))
check("its payload carries ratingModelOfRecord=true (this IS the grade-setting path)",
      resolved["payload"].get("ratingModelOfRecord") is True,
      str(resolved["payload"].get("ratingModelOfRecord")))


PIN_SOURCES = ("RULE_PACK", "AUTOSCORING", "PARTIAL_PACK", "BUILT_IN")


def scorecard_pin_checks(tag, r):
    """Step 3b (risk half): a SCORECARD rating pins its PD pack and carries no model-of-record pin."""
    if "pdPackId" not in r:
        print(f"  NOTE  {tag}: the rating exposes no calibration pins (pre-3b risk-service)")
        return
    check(f"{tag}: no model-of-record pin on a SCORECARD rating",
          r.get("modelKey") is None and r.get("modelVersion") is None, f"{r.get('modelKey')} {r.get('modelVersion')}")
    check(f"{tag}: the PD pack is pinned with a known calibration source",
          bool(r.get("pdPackId")) and r.get("calibrationSource") in PIN_SOURCES,
          f"{r.get('pdPackId')} {r.get('calibrationSource')}")


# ============================================================ 2. deterministic baseline
print("\n== 2. Baseline: the deterministic scorecard owns the grade ==")
st, r0 = call("POST", f"/risk/api/risk/{ref_a}/rate", actor="analyst.user")
r0 = must(st, r0, "rate A (baseline)")
grade0, pd0, score0 = r0["finalGrade"], r0["pd"], r0["modelScore"]
check("no confirmed model instance -> gradeSource=SCORECARD",
      source_of(r0) == "SCORECARD", str(source_of(r0)))
check("the scorecard grade is NOT the probe model's grade (so a leak would be visible)",
      grade0 is not None and grade0 != OPTION_GRADE, f"{grade0} vs {OPTION_GRADE}")
check("baseline carries a real PD", isinstance(pd0, (int, float)) and pd0 > 0, str(pd0))
scorecard_pin_checks("baseline", r0)


# ============================================================ 3. the machine recommendation
print("\n== 3. /suggest produces an AI RECOMMENDATION — not an answer, and no composite ==")
st, view = call("POST", f"/risk/api/risk/{ref_a}/model/resolve", actor=ANALYST)
view = must(st, view, "resolve model on A")
check("the deal resolves the model-of-record definition",
      view["modelKey"] == MODEL_KEY, str(view.get("modelKey")))
check("the rendered view states this model IS the rating model of record",
      view.get("ratingModelOfRecord") is True, str(view.get("ratingModelOfRecord")))

st, sg = call("POST", f"/risk/api/risk/{ref_a}/model/suggest", actor=ANALYST)
sg = must(st, sg, "suggest on A")
qa = question(sg)
# NON-VACUITY: the recommender really did fire on the scored question.
check("the scored question carries a machine-sourced recommendation",
      qa.get("answerSource") == "HEURISTIC" and qa.get("recommendedValue") == OPTION_LABEL
      and bool(qa.get("rationale")),
      f"src={qa.get('answerSource')} rec={qa.get('recommendedValue')} "
      f"rationale={str(qa.get('rationale'))[:60]}")
check("the recommendation is HELD and carries NO score (a recommendation is not an answer)",
      qa.get("held") is True and qa.get("score") is None, f"held={qa.get('held')} score={qa.get('score')}")
check("it still previews the score adopting it WOULD produce",
      qa.get("recommendedScore") == OPTION_SCORE, str(qa.get("recommendedScore")))
check("nobody is recorded as having adopted it", qa.get("adoptedBy") is None, str(qa.get("adoptedBy")))
check("the COMPOSITE IS WITHHELD, not computed from a partial answer set",
      sg["compositeHeld"] is True and sg["compositeScore"] == 0 and sg["compositeBand"] == "HELD",
      f"{sg.get('compositeScore')} {sg.get('compositeBand')} held={sg.get('compositeHeld')}")
check("the withheld composite NAMES the question holding it (absent, not zero)",
      sg.get("heldQuestions") == [QKEY], str(sg.get("heldQuestions")))
check("and the same question is listed as awaiting a named human",
      sg.get("outstandingRecommendations") == [QKEY], str(sg.get("outstandingRecommendations")))
check("the model is not valid for confirmation (a recommendation satisfies no mandatory question)",
      sg.get("valid") is False and any("Credit view" in e for e in sg.get("errors") or []),
      f"valid={sg.get('valid')} errors={sg.get('errors')}")
# ATTRIBUTION, asserted here so this suite cannot be satisfied by mislabelling the trail. The
# recommender is StandaloneScorer, a deterministic Java function that calls no model, so
# MODEL_SUGGESTED is SYSTEM/engine with modelCall false. The HOLD above is what governs the
# figure; this check governs what the trail is allowed to claim happened. Both, not either.
sug_events = [e for e in events(ref_a) if e.get("eventType") == "MODEL_SUGGESTED"]
check("the suggest run is on the trail, attributed to the deterministic engine and NOT to AI",
      len(sug_events) >= 1
      and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in sug_events)
      and all((e.get("detail") or {}).get("modelCall") is False for e in sug_events),
      str([(e.get("actor"), e.get("actorType")) for e in sug_events]))
check("the trail states the composite is HELD pending a named human",
      all((e.get("detail") or {}).get("compositeHeld") is True for e in sug_events),
      str([(e.get("detail") or {}).get("compositeHeld") for e in sug_events]))


# ============================================================ 4. the autonomy boundary at confirm
print("\n== 4. /model/confirm refuses the un-adopted instance with 403 (autonomy, not 400) ==")
st, blocked = call("POST", f"/risk/api/risk/{ref_a}/model/confirm", actor=OFFICER)
check("confirm on an un-adopted instance -> 403 forbiddenAutonomy", st == 403, f"HTTP {st} {blocked}")
check("the refusal names the unadopted recommendation",
      QKEY in json.dumps(blocked, default=str), str(blocked)[:200])
st, after = call("GET", f"/risk/api/risk/{ref_a}/model")
after = must(st, after, "render A after refused confirm")
check("the instance is still DRAFT with no confirming human",
      after["status"] == "DRAFT" and after.get("confirmedBy") is None,
      f"{after.get('status')} {after.get('confirmedBy')}")


# ============================================================ 5. THE SAFETY ASSERTION
print("\n== 5. The grade of record is BYTE-IDENTICAL after the pure-AI run ==")
st, r1 = call("POST", f"/risk/api/risk/{ref_a}/rate", actor="analyst.user")
r1 = must(st, r1, "rate A after suggest")
scorecard_pin_checks("after suggest", r1)
check("gradeSource is still SCORECARD (the AI composite did not become the grade)",
      source_of(r1) == "SCORECARD", str(source_of(r1)))
check("finalGrade byte-identical to the pre-suggest snapshot",
      r1["finalGrade"] == grade0, f"{grade0} -> {r1.get('finalGrade')}")
check("PD byte-identical to the pre-suggest snapshot (PD flows from the grade)",
      r1["pd"] == pd0, f"{pd0} -> {r1.get('pd')}")
check("modelScore byte-identical to the pre-suggest snapshot",
      r1["modelScore"] == score0, f"{score0} -> {r1.get('modelScore')}")
check("no model-of-record provenance was stamped on the rating",
      (r1.get("scoreBreakdown") or {}).get("modelOfRecord") is None,
      str((r1.get("scoreBreakdown") or {}).get("modelOfRecord")))
check("and the grade is NOT the composite's grade",
      r1["finalGrade"] != OPTION_GRADE, str(r1.get("finalGrade")))


# ============================================================ 6. the named-human adoption
print("\n== 6. A named human ADOPTS the recommendation -> it becomes a HUMAN answer ==")
st, ad = call("POST", f"/risk/api/risk/{ref_a}/model/adopt", {"questionKeys": [QKEY]}, actor=ANALYST)
ad = must(st, ad, "adopt on A")
qb = question(ad)
check("the row is now HUMAN-sourced and scored",
      qb.get("answerSource") == "HUMAN" and qb.get("held") is False
      and qb.get("score") == OPTION_SCORE,
      f"src={qb.get('answerSource')} held={qb.get('held')} score={qb.get('score')}")
check("the adopting human is recorded on the answer",
      qb.get("adoptedBy") == ANALYST, str(qb.get("adoptedBy")))
check("the recommendation's own rationale is kept as adoption provenance",
      isinstance(qb.get("rationale"), str) and qb["rationale"].startswith("ADOPTED by " + ANALYST),
      str(qb.get("rationale"))[:80])
check("nothing is left awaiting a human once the recommendation is adopted",
      ad.get("outstandingRecommendations") == [], str(ad.get("outstandingRecommendations")))
check("the composite now COMPUTES to the adopted option's score",
      ad["compositeHeld"] is False and ad["compositeScore"] == OPTION_SCORE
      and ad["compositeBand"] == "WEAK",
      f"{ad.get('compositeScore')} {ad.get('compositeBand')} held={ad.get('compositeHeld')}")
ad_events = [e for e in events(ref_a) if e.get("eventType") == "MODEL_RECOMMENDATION_ADOPTED"]
check("the adoption is stamped on the trail as a named HUMAN act",
      any(e.get("actorType") == "HUMAN" and e.get("actor") == ANALYST for e in ad_events),
      str([(e.get("actorType"), e.get("actor")) for e in ad_events]))


# ============================================================ 7. SoD on the adoption
print("\n== 7. SoD: the human who adopted may not confirm the composite they fed ==")
st, sod = call("POST", f"/risk/api/risk/{ref_a}/model/confirm", actor=ANALYST)
check("the adopter confirming their own composite -> 403", st == 403, f"HTTP {st} {sod}")
# THE ROUND TRIP. The stamp lives on the row, so deleting the row would delete the SoD with it:
# adopt -> blank the slot -> type the same value back would otherwise hand ONE actor both halves of
# the maker-checker pair, with nothing on the trail to say the AI value had been laundered. Blanking
# is allowed (the questionnaire legitimately blanks a retired dependent) but the stamp SURVIVES it.
st, cleared = call("POST", f"/risk/api/risk/{ref_a}/model/answer",
                   {"answers": [{"questionKey": QKEY, "value": ""}]}, actor=ANALYST)
cleared = must(st, cleared, "blank the adopted slot")
qc = question(cleared)
check("blanking the adopted slot leaves it UNANSWERED and unscored",
      qc.get("answer") is None and qc.get("score") is None and cleared["compositeScore"] == 0,
      f"answer={qc.get('answer')} score={qc.get('score')} composite={cleared.get('compositeScore')}")
check("but the adoption stamp SURVIVES the blanking",
      qc.get("adoptedBy") == ANALYST, str(qc.get("adoptedBy")))
st, relaunder = call("POST", f"/risk/api/risk/{ref_a}/model/answer",
                     {"answers": [{"questionKey": QKEY, "value": OPTION_LABEL}]}, actor=ANALYST)
relaunder = must(st, relaunder, "re-type the adopted value")
check("re-typing the value does not launder the adoption away",
      question(relaunder).get("adoptedBy") == ANALYST,
      str(question(relaunder).get("adoptedBy")))
st, sod2 = call("POST", f"/risk/api/risk/{ref_a}/model/confirm", actor=ANALYST)
check("so the adopter STILL cannot confirm after the round trip -> 403", st == 403, f"HTTP {st} {sod2}")
st, conf = call("POST", f"/risk/api/risk/{ref_a}/model/confirm", actor=OFFICER)
conf = must(st, conf, "confirm A by a second human")
check("a DIFFERENT named human confirms -> CONFIRMED",
      conf["status"] == "CONFIRMED" and conf.get("confirmedBy") == OFFICER,
      f"{conf.get('status')} {conf.get('confirmedBy')}")


# ============================================================ 8. the feature still works
print("\n== 8. The human-owned composite DOES become the grade of record ==")
st, r2 = call("POST", f"/risk/api/risk/{ref_a}/rate", actor="analyst.user")
r2 = must(st, r2, "rate A after confirm")
check("gradeSource flips to MODEL_OF_RECORD", source_of(r2) == "MODEL_OF_RECORD", str(source_of(r2)))
check("the authoritative grade is the composite's ladder result",
      r2["finalGrade"] == OPTION_GRADE, str(r2.get("finalGrade")))
check("modelScore carries the composite", r2["modelScore"] == float(OPTION_SCORE), str(r2.get("modelScore")))
mor = (r2.get("scoreBreakdown") or {}).get("modelOfRecord") or {}
check("the provenance names the confirming human and the model",
      mor.get("confirmedBy") == OFFICER and mor.get("modelKey") == MODEL_KEY, str(mor))
check("the grade actually MOVED (so section 5's 'unchanged' was a governed unchanged)",
      r2["finalGrade"] != grade0, f"{grade0} -> {r2.get('finalGrade')}")
if "pdPackId" in r2:
    # modelVersion is the instance's resolved MODEL_DEFINITION version at rating time (owner decision 17:
    # versions float). Asserted against config's own resolution, not against the same instance field.
    mpin = (r2.get("scoreBreakdown") or {}).get("modelOfRecordPin") or {}
    check("the rating pins the model of record (key)", r2.get("modelKey") == MODEL_KEY, str(r2.get("modelKey")))
    check("the pinned model version is the resolved MODEL_DEFINITION version",
          r2.get("modelVersion") == resolved.get("version") and mpin.get("resolvedDefinitionVersion") == resolved.get("version"),
          f"{r2.get('modelVersion')} / {mpin.get('resolvedDefinitionVersion')} vs resolved {resolved.get('version')}")
    check("the model-of-record rating still pins its PD pack", bool(r2.get("pdPackId"))
          and r2.get("calibrationSource") in PIN_SOURCES, f"{r2.get('pdPackId')} {r2.get('calibrationSource')}")


# ================================= 8b. D4: no call order silently unwinds the grade of record
# THE DEFECT (docs/KNOWN-DEFECTS.md D4): every mutating path in ModelEngine set status = "DRAFT"
# UNCONDITIONALLY. Running Auto-score on the CONFIRMED instance section 8 just proved is the grade
# of record therefore set it back to DRAFT, RiskService.modelOfRecordInstance stopped promoting the
# composite (it promotes only while the instance reads CONFIRMED), and the next /rate dropped the
# authoritative grade back to the scorecard. No warning, no refusal, and the screen that triggered
# it reported "auto-scored". The instance even kept reporting its old confirmedBy, so the API showed
# a DRAFT model signed by a human who had signed something else.
#
# ref_a is CONFIRMED and MODEL_OF_RECORD at exactly this point, which is the state the defect needs
# and no earlier section leaves behind — so this runs here rather than in the fixture block, and it
# books no deal (nothing a later section snapshots moves underneath it).
print("\n== 8b. D4: /suggest and /resolve cannot silently unwind a CONFIRMED model of record ==")
signed_grade, signed_pd, signed_score = r2["finalGrade"], r2["pd"], r2["modelScore"]

st, unwind = call("POST", f"/risk/api/risk/{ref_a}/model/suggest", actor=ANALYST)
# 409, not 403: the caller is not exceeding an autonomy boundary, the TARGET is in a state this
# call may not act on. Pre-fix this was 200 and the grade of record moved.
check("Auto-score on a CONFIRMED model-of-record instance is REFUSED 409",
      st == 409, f"HTTP {st} {unwind}")
check("the refusal names the human whose sign-off it would have destroyed",
      st == 409 and OFFICER in json.dumps(unwind, default=str), str(unwind)[:300])
check("and names the route out (a named human's own act on the instance)",
      st == 409 and "model/answer" in json.dumps(unwind, default=str), str(unwind)[:300])

st, after_refusal = call("GET", f"/risk/api/risk/{ref_a}/model")
after_refusal = must(st, after_refusal, "read A after the refused auto-score")
check("the refused call left the instance CONFIRMED by the same human",
      after_refusal.get("status") == "CONFIRMED" and after_refusal.get("confirmedBy") == OFFICER,
      f"{after_refusal.get('status')} {after_refusal.get('confirmedBy')}")

# THE assertion the defect would fail: re-rating after the refused call must still read the model
# of record, byte-identical. Pre-fix this read SCORECARD with a different grade and PD.
st, r3 = call("POST", f"/risk/api/risk/{ref_a}/rate", actor="analyst.user")
r3 = must(st, r3, "rate A after the refused auto-score")
if "pdPackId" in r3:
    check("8b: the re-rating still pins the model of record", r3.get("modelKey") == MODEL_KEY, str(r3.get("modelKey")))
check("the grade of record is STILL the model of record (it did not fall back to the scorecard)",
      source_of(r3) == "MODEL_OF_RECORD", str(source_of(r3)))
check("finalGrade / pd / modelScore byte-identical to the signed composite",
      r3["finalGrade"] == signed_grade and r3["pd"] == signed_pd and r3["modelScore"] == signed_score,
      f"{signed_grade}/{signed_pd}/{signed_score} -> {r3['finalGrade']}/{r3['pd']}/{r3['modelScore']}")

# /resolve is refused for a STRONGER reason: it deletes every answer the confirmation was given
# against AND takes no X-Actor at all, so there is no name an unwind could be recorded against.
st, rr = call("POST", f"/risk/api/risk/{ref_a}/model/resolve", actor=ANALYST)
check("re-resolving a CONFIRMED instance is REFUSED 409 too", st == 409, f"HTTP {st} {rr}")
st, still_conf = call("GET", f"/risk/api/risk/{ref_a}/model")
check("re-resolve left the answers and the confirmation standing",
      st == 200 and still_conf.get("status") == "CONFIRMED"
      and question(still_conf).get("answer") == OPTION_LABEL,
      f"{still_conf.get('status')} answer={question(still_conf).get('answer')}")

# ---- the route out: a NAMED HUMAN may unwind it, and that is an audited, governed act.
# This is the design choice the fix makes and justifies in code: /suggest and /resolve REFUSE
# (an engine-stamped refresh cannot carry accountability for destroying a sign-off, and /resolve
# has no actor at all), while answer/adopt/discard — which are already named-human acts — RECORD
# the unwind instead of performing it silently. The platform's own precedent is
# OriginationService.overrideCell clearing spreadConfirmed, one notch louder because what moves
# here is the grade of record itself.
st, withdrawn = call("POST", f"/risk/api/risk/{ref_a}/model/answer",
                     {"answers": [{"questionKey": QKEY, "value": OPTION_LABEL}]}, actor=ANALYST)
withdrawn = must(st, withdrawn, "named human re-answers the confirmed instance")
check("a named human's own answer DOES take the instance back to DRAFT (no deal is trapped)",
      withdrawn.get("status") == "DRAFT", str(withdrawn.get("status")))
check("and the stale sign-off is CLEARED, not left standing on a DRAFT instance",
      withdrawn.get("confirmedBy") is None, str(withdrawn.get("confirmedBy")))

st, wev = call("GET", "/risk/api/audit?eventType=MODEL_CONFIRMATION_WITHDRAWN&limit=200")
wev = [e for e in (wev if isinstance(wev, list) else [])
       if (e.get("detail") or {}).get("applicationReference") == ref_a]
check("the unwind is on the append-only trail as its own event type",
      len(wev) >= 1, f"{len(wev)} MODEL_CONFIRMATION_WITHDRAWN events for {ref_a}")
check("it is a named-HUMAN act, attributed to the human who caused it",
      len(wev) >= 1 and all(e.get("actorType") == "HUMAN" and e.get("actor") == ANALYST for e in wev),
      str([(e.get("actor"), e.get("actorType")) for e in wev]))
check("it records WHOSE sign-off was withdrawn and the composite that was signed",
      len(wev) >= 1 and all((e.get("detail") or {}).get("previousConfirmedBy") == OFFICER
                            and (e.get("detail") or {}).get("confirmationCleared") is True
                            and (e.get("detail") or {}).get("signedComposite") == float(OPTION_SCORE)
                            for e in wev),
      str([e.get("detail") for e in wev][:1]))
check("it states the consequence an examiner needs: the grade falls back to the scorecard",
      len(wev) >= 1
      and all((e.get("detail") or {}).get("gradeOfRecordFallsBackToScorecard") is True for e in wev),
      str([(e.get("detail") or {}).get("gradeOfRecordFallsBackToScorecard") for e in wev]))

# The consequence is REAL, not just narrated — which is also what proves the refusals above were
# load-bearing rather than decorative: this is exactly what /suggest used to do silently.
st, r4 = call("POST", f"/risk/api/risk/{ref_a}/rate", actor="analyst.user")
r4 = must(st, r4, "rate A after the audited withdrawal")
check("after the AUDITED withdrawal the grade of record does fall back to the scorecard",
      source_of(r4) == "SCORECARD" and r4["finalGrade"] != signed_grade,
      f"{source_of(r4)} {r4.get('finalGrade')} (was {signed_grade})")

# ...and the door is not one-way: with the confirmation cleared, Auto-score works again.
st, resug_a = call("POST", f"/risk/api/risk/{ref_a}/model/suggest", actor=ANALYST)
check("with the confirmation withdrawn, Auto-score is allowed again (409 was state, not a ban)",
      st == 200, f"HTTP {st} {resug_a}")


# ============================================================ 9. discard: no answer, no movement
print("\n== 9. CONTROL: a DISCARDED recommendation leaves no answer and no movement ==")
st, b0 = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
b0 = must(st, b0, "rate B (baseline)")
b_grade, b_pd = b0["finalGrade"], b0["pd"]
check("deal B starts on the scorecard", source_of(b0) == "SCORECARD", str(source_of(b0)))

call("POST", f"/risk/api/risk/{ref_b}/model/resolve", actor=ANALYST)
st, bsg = call("POST", f"/risk/api/risk/{ref_b}/model/suggest", actor=ANALYST)
bsg = must(st, bsg, "suggest on B")
check("B also holds its composite after the AI run",
      bsg["compositeHeld"] is True and question(bsg).get("answerSource") == "HEURISTIC",
      f"held={bsg.get('compositeHeld')} src={question(bsg).get('answerSource')}")
# A BLANK may not empty a slot holding a live recommendation. This used to DELETE the row
# outright, silently and with no audit event -- which destroyed the only evidence that a
# machine had proposed a value here and opened the three-call bypass section 9b walks. The
# exit is /discard, which demands a reason and stamps the rejecter.
st, blanked = call("POST", f"/risk/api/risk/{ref_b}/model/answer",
                   {"answers": [{"questionKey": QKEY, "value": ""}]}, actor=OFFICER)
check("blanking a live recommendation is REFUSED (403), not silently deleted",
      st == 403, f"HTTP {st} {blanked}")
check("the refusal names the call that CAN clear it",
      "discard" in json.dumps(blanked, default=str).lower(), str(blanked)[:200])
st, still = call("GET", f"/risk/api/risk/{ref_b}/model")
still = must(st, still, "render B after the refused blank")
check("the recommendation survived the refused blank, still held",
      still.get("outstandingRecommendations") == [QKEY] and still["compositeHeld"] is True,
      f"{still.get('outstandingRecommendations')} held={still.get('compositeHeld')}")
st, noreason = call("POST", f"/risk/api/risk/{ref_b}/model/discard",
                    {"questionKeys": [QKEY], "reason": ""}, actor=OFFICER)
check("discarding without a reason -> 400", st == 400, f"HTTP {st} {noreason}")
st, disc = call("POST", f"/risk/api/risk/{ref_b}/model/discard",
                {"questionKeys": [QKEY], "reason": "Recommendation not supported by the file"},
                actor=OFFICER)
disc = must(st, disc, "discard on B")
qd = question(disc)
check("the discarded recommendation leaves NO value behind",
      qd.get("answer") is None and qd.get("held") is False,
      f"answer={qd.get('answer')} src={qd.get('answerSource')} held={qd.get('held')}")
check("nothing is left awaiting a human once the recommendation is discarded",
      disc.get("outstandingRecommendations") == [], str(disc.get("outstandingRecommendations")))
check("an unscored composite reads N/A, NOT the withheld HELD (absent != held != zero)",
      disc["compositeHeld"] is False and disc["compositeBand"] == "N/A"
      and disc["compositeScore"] == 0,
      f"{disc.get('compositeScore')} {disc.get('compositeBand')} held={disc.get('compositeHeld')}")
# Asked as a THIRD actor who has disposed of nothing on this deal. OFFICER discarded the
# recommendation above, so they would be refused 403 by the disposal SoD -- a correct answer
# to a different question, and one that would hide the thing this check exists to show: that
# with no recommendation outstanding, the refusal reverts to the ORDINARY unmet-constraint
# 400, which is what makes section 4's 403 specifically the autonomy boundary.
st, b_blocked = call("POST", f"/risk/api/risk/{ref_b}/model/confirm", actor="credit.head")
check("confirm now fails 400 on the ordinary unmet constraint (so §4's 403 was the AI boundary)",
      st == 400, f"HTTP {st} {b_blocked}")
st, b1 = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
b1 = must(st, b1, "rate B after discard")
check("B's grade of record byte-identical after suggest+discard",
      source_of(b1) == "SCORECARD" and b1["finalGrade"] == b_grade and b1["pd"] == b_pd,
      f"{b_grade}/{b_pd} -> {b1.get('finalGrade')}/{b1.get('pd')}")


# ================================ 9b. the laundering route, walked end to end
print("\n== 9b. THE BYPASS: dispose of a recommendation, re-type its value, confirm alone ==")
# The three-call route that defeated the first version of this gate. One actor could:
#   (1) run /suggest,
#   (2) EMPTY the slot -- which deleted the row and its provenance, silently and unaudited,
#   (3) re-type the machine's own recommended value as their own answer, then confirm alone
# ...moving the grade of record onto a machine's figure with no second human anywhere on the
# trail and nothing left to show a machine had ever been involved. Step (2) is now refused
# outright (section 9) and its only sanctioned replacement, /discard, KEEPS the row -- so the
# accountability survives into step (3) and the confirm in step (4) is refused.
#
# OFFICER discarded the recommendation on QKEY in section 9. Everything below is that same
# actor trying to finish the job.
st, retyped = call("POST", f"/risk/api/risk/{ref_b}/model/answer",
                   {"answers": [{"questionKey": QKEY, "value": OPTION_LABEL}]}, actor=OFFICER)
retyped = must(st, retyped, "re-type the discarded recommendation's own value")
qr = question(retyped)
# Re-typing is ALLOWED: a human may answer any question with any value, including the one a
# machine suggested. The gate is not on the value, it is on who may then sign for it.
check("re-typing the recommended value is allowed and scores as a HUMAN answer",
      qr.get("answerSource") == "HUMAN" and qr.get("score") == OPTION_SCORE
      and retyped["compositeHeld"] is False,
      f"src={qr.get('answerSource')} score={qr.get('score')} held={retyped.get('compositeHeld')}")
# THE ASSERTION. Pre-fix this confirmed cleanly and the grade moved.
st, laundered = call("POST", f"/risk/api/risk/{ref_b}/model/confirm", actor=OFFICER)
check("the actor who DISPOSED of the recommendation may not confirm the composite (403)",
      st == 403, f"HTTP {st} {laundered}")
check("the refusal names the question whose recommendation they disposed of",
      QKEY in json.dumps(laundered, default=str), str(laundered)[:240])
st, mid = call("GET", f"/risk/api/risk/{ref_b}/model")
mid = must(st, mid, "render B after the refused confirm")
check("the instance is still DRAFT with no confirming human",
      mid["status"] == "DRAFT" and mid.get("confirmedBy") is None,
      f"{mid.get('status')} {mid.get('confirmedBy')}")
# And the authoritative grade has not moved on any of it.
st, b_mid = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
b_mid = must(st, b_mid, "rate B after the refused confirm")
check("B's grade of record is STILL byte-identical after the whole bypass attempt",
      source_of(b_mid) == "SCORECARD" and b_mid["finalGrade"] == b_grade
      and b_mid["pd"] == b_pd,
      f"{b_grade}/{b_pd} -> {b_mid.get('finalGrade')}/{b_mid.get('pd')}")
# THE ROUTE OUT stays open: a second human confirms the very same composite. Without this the
# gate would be a lockout rather than a maker-checker pair, and section 9b could pass by the
# model having become unconfirmable.
st, second = call("POST", f"/risk/api/risk/{ref_b}/model/confirm", actor="credit.head")
check("a DIFFERENT named human confirms the same composite (200 -> CONFIRMED)",
      st == 200 and (second or {}).get("status") == "CONFIRMED"
      and (second or {}).get("confirmedBy") == "credit.head",
      f"HTTP {st} {(second or {}).get('status')} {(second or {}).get('confirmedBy')}")
st, b_after = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
b_after = must(st, b_after, "rate B after the second human's confirm")
check("and ONLY then does the composite become the grade of record",
      source_of(b_after) == "MODEL_OF_RECORD" and b_after["finalGrade"] == OPTION_GRADE,
      f"{source_of(b_after)} {b_after.get('finalGrade')}")


# ============================================================ 10. the human answer is protected
print("\n== 10. A human answer is never overwritten by /suggest, and needs no second signer ==")
# ON ref_c, which NO /suggest has touched. The scope of 9b's rule is "a slot a machine spoke
# to"; this section is the other side of that scope and must be read on a slot where it never
# did. Running it on ref_b would assert the bypass 9b closes.
call("POST", f"/risk/api/risk/{ref_c}/model/resolve", actor=ANALYST)
st, c0 = call("POST", f"/risk/api/risk/{ref_c}/rate", actor="analyst.user")
c0 = must(st, c0, "rate C (baseline)")
c_grade = c0["finalGrade"]
st, ans = call("POST", f"/risk/api/risk/{ref_c}/model/answer",
               {"answers": [{"questionKey": QKEY, "value": OPTION_LABEL}]}, actor=OFFICER)
ans = must(st, ans, "human answer on C")
check("the human answer scores immediately",
      question(ans).get("answerSource") == "HUMAN" and ans["compositeScore"] == OPTION_SCORE,
      f"src={question(ans).get('answerSource')} composite={ans.get('compositeScore')}")
st, resug = call("POST", f"/risk/api/risk/{ref_c}/model/suggest", actor=ANALYST)
resug = must(st, resug, "re-suggest over a human answer")
qh = question(resug)
check("a re-run of /suggest does NOT overwrite the named human's answer",
      qh.get("answerSource") == "HUMAN" and qh.get("held") is False
      and qh.get("score") == OPTION_SCORE and resug["compositeHeld"] is False,
      f"src={qh.get('answerSource')} held={qh.get('held')} score={qh.get('score')}")
check("no adoption was recorded (the value was never AI-sourced in this slot)",
      qh.get("adoptedBy") is None, str(qh.get("adoptedBy")))
st, bconf = call("POST", f"/risk/api/risk/{ref_c}/model/confirm", actor=OFFICER)
bconf = must(st, bconf, "confirm C by its own answerer")
check("with no adoption, the human who answered may confirm (SoD is scoped to adoption)",
      bconf["status"] == "CONFIRMED" and bconf.get("confirmedBy") == OFFICER,
      f"{bconf.get('status')} {bconf.get('confirmedBy')}")
st, b2 = call("POST", f"/risk/api/risk/{ref_c}/rate", actor="analyst.user")
b2 = must(st, b2, "rate C after confirm")
check("the purely human composite becomes the grade of record",
      source_of(b2) == "MODEL_OF_RECORD" and b2["finalGrade"] == OPTION_GRADE,
      f"{source_of(b2)} {b2.get('finalGrade')}")


print(f"\n== model-of-record AI boundary e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
