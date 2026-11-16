#!/usr/bin/env python3
"""
Guided dynamic questionnaire · ETB AI auto-fill · rating explainability · manual reference — e2e.

Closes the FEATURE-COVERAGE row "Guided dynamic questionnaire, AI auto-fill (ETB), AI
rationale & explainability, risk-entity manual reference".

The model DEFINITION side already existed (MODEL_DEFINITION masters with sections, typed
questions, weights, bands, visibility rules, master-driven options, iterative groups and
min/max/mandatory constraints — see e2e_modelconfig). What this suite proves is the three
things that were missing:

  1. GUIDED ANSWERING. A stepped flow whose steps/questions/options/rules come ENTIRELY from
     the resolved master — re-authoring the definition changes the questions asked on the very
     next read, a rule-hidden question cannot be answered (400, not a silent drop), mandatory
     constraints are enforced server-side at the confirm gate, and answers persist per step so
     the flow resumes exactly where it was left.

  2. ETB AUTO-FILL, GOVERNED. For a borrower already on file, advisory suggestions carrying a
     confidence and the PROVENANCE of the record each came from (prior confirmed questionnaire /
     confirmed spread / prior rating). THE NON-NEGOTIABLE: an unconfirmed suggestion NEVER feeds
     the score — the authoritative grade / PD / model score and the deterministic composite are
     byte-identical before and after a run; only a named human's confirmation (audit.human) turns
     one into an answer. With the AI capability DISABLED, auto-fill is 403 while the questionnaire
     stays fully answerable by hand (turning AI off must remove AI, never human capability).

  3. EXPLAINABILITY, DETERMINISTIC. Per-factor contributions recomputed from the persisted
     scoreBreakdown and RECONCILING to it, the factors that carry the grade across a band edge
     (a counterfactual re-grade, not a narration), and the points to the next grade up/down.
     The optional AI narrative sits on top and moves nothing.

  4. RISK-ENTITY MANUAL REFERENCE. An external rating / committee note recorded against the
     rating as first-class audited data (typed, justified, withdrawable) — never a figure.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

SECTOR = "E2E_QSTN"          # bespoke sector so this suite's model resolves for its deals only
SEGMENT = "MID_CORPORATE"
MODEL_KEY = "e2e-qstn-v1"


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


def line(v):
    return {"value": v, "sourceDocument": "qstn.pdf", "sourcePage": "P1", "coordinates": "x",
            "confidence": 0.95}


# ---------------------------------------------------------------- the bespoke model definition

def model_payload(with_esg):
    """
    The MODEL_DEFINITION this suite drives the questionnaire from. A TWO-field selector
    (segment + sector) so it beats every shipped single-field / catch-all selector on field
    count — the resolver's documented precedence — and so it can only ever resolve for this
    suite's own deals.
    """
    mgmt_questions = [
        {"key": "qq_mgmt_depth", "type": "DROPDOWN", "label": "Management depth", "weight": 1.0,
         "required": True,
         "options": [{"label": "Deep", "score": 90}, {"label": "Adequate", "score": 60},
                     {"label": "Thin", "score": 25}]},
        # The conditional: hidden entirely when management is Thin.
        {"key": "qq_succession", "type": "DROPDOWN", "label": "Succession plan", "weight": 1.0,
         "visibleWhen": "qq_mgmt_depth != 'Thin'",
         "options": [{"label": "Documented", "score": 85}, {"label": "Absent", "score": 35}]},
        {"key": "qq_governance", "type": "DROPDOWN", "label": "Governance quality", "weight": 1.0,
         "options": [{"label": "Strong", "score": 88}, {"label": "Fair", "score": 55},
                     {"label": "Weak", "score": 20}]},
    ]
    if with_esg:
        # The RE-AUTHORED question: proves the flow is master-driven, not hard-coded.
        mgmt_questions.append(
            {"key": "qq_esg", "type": "DROPDOWN", "label": "ESG stance", "weight": 1.0,
             "options": [{"label": "Leading", "score": 90}, {"label": "Lagging", "score": 30}]})
    return {
        "modelKey": MODEL_KEY,
        "displayName": "E2E Guided Questionnaire",
        "selector": {"segment": SEGMENT, "sector": SECTOR},
        "constraints": {"minAnswered": 3,
                        "mandatory": ["qq_mgmt_depth", "qq_governance", "qq_leverage"]},
        "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 45},
                              {"band": "WEAK", "min": 0}]},
        "sections": [
            {"key": "MANAGEMENT", "kind": "QUALITATIVE", "label": "Management & governance",
             "weight": 0.5, "questions": mgmt_questions},
            {"key": "FINANCIAL", "kind": "QUANTITATIVE", "label": "Financial profile",
             "weight": 0.5, "questions": [
                 {"key": "qq_leverage", "type": "NUMBER", "label": "Net leverage (x)", "weight": 1.0,
                  "source": {"kind": "MODULE", "ref": "RATIO:NET_LEVERAGE"},
                  "scoreBands": [{"max": 2, "score": 90}, {"max": 3.5, "score": 60},
                                 {"max": 99, "score": 30}]},
                 {"key": "qq_related", "type": "ITERATIVE", "label": "Related-party exposures",
                  "weight": 0, "min": 1, "max": 3,
                  "itemFields": [{"key": "name", "type": "INPUT", "label": "Name"},
                                 {"key": "amount", "type": "NUMBER", "label": "Amount"}]},
             ]},
        ],
    }


def author_model(with_esg, label):
    st, sub = call("POST", "/config/api/masters/MODEL_DEFINITION",
                   {"recordKey": MODEL_KEY, "payload": model_payload(with_esg)}, actor="master.maker")
    sub = must(st, sub, f"submit model ({label})")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
    return must(st, ap, f"approve model ({label})")


# ---------------------------------------------------------------- deal fixtures

def counterparty(suffix):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Questionnaire {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"QSTN{suffix}", "jurisdiction": "IN-RBI",
        "segment": SEGMENT, "sector": SECTOR, "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty")


def rated_deal(cp):
    """One application for an existing counterparty, spread-confirmed, rated and confirmed."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": SEGMENT,
        "facilityType": "TERM_LOAN", "requestedAmount": 250_000_000, "currency": "INR",
        "tenorMonths": 60, "purpose": "WC", "collateralType": "PROPERTY",
        "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]

    def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
        return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
            "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp),
            "TAX": line(rev * 0.025), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
            "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
            "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(std * 0.4),
            "NET_WORTH": line(nw), "CFO": line(cfo)}}

    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    return ref


def q(view, key):
    for s in view["steps"]:
        for qq in s["questions"]:
            if qq["key"] == key:
                return qq
    return None


def step(view, key):
    for s in view["steps"]:
        if s["key"] == key:
            return s
    return None


def answer(ref, section, answers, actor="analyst.user"):
    return call("POST", f"/risk/api/risk/{ref}/questionnaire/steps/{section}",
                {"answers": answers}, actor=actor)


def rating_of(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}")
    s = must(st, s, "risk summary")
    r = s["rating"]
    return (r["finalGrade"], r["pd"], r["modelScore"])


# ================================================================ 1. master-driven definition

print("== 1. Author the questionnaire's MODEL_DEFINITION (maker-checker) ==")
ap = author_model(False, "v1")
check("bespoke model approved ACTIVE", ap["status"] == "ACTIVE", str(ap.get("status")))
st, resolved = call("GET",
                    f"/config/api/models/resolve?jurisdiction=IN-RBI&sector={SECTOR}&segment={SEGMENT}")
resolved = must(st, resolved, "resolve")
check("two-field selector wins the resolution for this suite's deals",
      resolved["payload"]["modelKey"] == MODEL_KEY, str(resolved["payload"].get("modelKey")))


print("== 2. A prior deal for the borrower, answered and CONFIRMED (the ETB evidence) ==")
cp = counterparty("A")
prior_ref = rated_deal(cp)
st, pv = call("GET", f"/risk/api/risk/{prior_ref}/questionnaire")
pv = must(st, pv, "prior questionnaire")
check("prior deal resolves the same bespoke model", pv["modelKey"] == MODEL_KEY, str(pv.get("modelKey")))
st, _ = answer(prior_ref, "MANAGEMENT", [
    {"questionKey": "qq_mgmt_depth", "value": "Adequate"},
    {"questionKey": "qq_succession", "value": "Documented"},
    {"questionKey": "qq_governance", "value": "Strong"}])
must(st, _, "prior management step")
st, _ = answer(prior_ref, "FINANCIAL", [
    {"questionKey": "qq_leverage", "value": "1.4"},
    {"questionKey": "qq_related", "itemIndex": 0, "itemFieldKey": "name", "value": "Parent Co"},
    {"questionKey": "qq_related", "itemIndex": 0, "itemFieldKey": "amount", "value": "120"}])
must(st, _, "prior financial step")
st, pconf = call("POST", f"/risk/api/risk/{prior_ref}/questionnaire/confirm", actor="credit.officer")
pconf = must(st, pconf, "prior confirm")
check("prior questionnaire CONFIRMED by a named human",
      pconf["status"] == "CONFIRMED" and pconf["confirmedBy"] == "credit.officer",
      f"{pconf.get('status')} {pconf.get('confirmedBy')}")


# ================================================================ 3. the guided flow

print("== 3. The guided flow is driven by the master (steps + questions + rules) ==")
ref = rated_deal(cp)
grade0, pd0, score0 = rating_of(ref)
st, v = call("GET", f"/risk/api/risk/{ref}/questionnaire")
v = must(st, v, "questionnaire")
check("steps ARE the definition's sections (order preserved)",
      [s["key"] for s in v["steps"]] == ["MANAGEMENT", "FINANCIAL"],
      str([s["key"] for s in v["steps"]]))
check("questions come from the master (no hard-coded set)",
      q(v, "qq_mgmt_depth") is not None and q(v, "qq_leverage") is not None
      and q(v, "qq_related") is not None, str(sorted(x["key"] for s in v["steps"] for x in s["questions"])))
check("the re-authored question is NOT present yet", q(v, "qq_esg") is None)
check("DROPDOWN options are resolved from the definition",
      sorted(o["label"] for o in q(v, "qq_mgmt_depth")["options"]) == ["Adequate", "Deep", "Thin"],
      str(q(v, "qq_mgmt_depth")["options"]))
check("MODULE-sourced parameter carries its source ref",
      q(v, "qq_leverage")["source"] == "RATIO:NET_LEVERAGE", str(q(v, "qq_leverage")["source"]))
check("mandatory questions flagged from the constraints block",
      q(v, "qq_governance")["mandatory"] is True and q(v, "qq_succession")["mandatory"] is False,
      f"{q(v, 'qq_governance')['mandatory']} {q(v, 'qq_succession')['mandatory']}")
check("progress starts at zero with the resume point on the first step",
      v["totalAnswered"] == 0 and v["progressPct"] == 0 and v["resumeStepKey"] == "MANAGEMENT",
      f"{v.get('totalAnswered')} {v.get('progressPct')} {v.get('resumeStepKey')}")
check("advisory throughout; the authoritative grade is echoed read-only",
      v["advisory"] is True and v["authoritativeGrade"] == grade0 and v["authoritativePd"] == pd0,
      f"{v.get('advisory')} {v.get('authoritativeGrade')} vs {grade0}")
# The view deliberately carries NO gradeUnchanged flag: a single read has no before/after to
# compare, so such a field could only ever be a hard-coded true — an assertion that proves
# nothing. The genuinely-computed one lives on the auto-fill result (asserted in section 10).
check("the read view does NOT publish a self-certifying 'gradeUnchanged' flag",
      "gradeUnchanged" not in v, str(sorted(v.keys())))


print("== 4. Visibility rules have teeth (a hidden question cannot be answered) ==")
st, v1 = answer(ref, "MANAGEMENT", [{"questionKey": "qq_mgmt_depth", "value": "Thin"}])
v1 = must(st, v1, "answer thin")
check("succession becomes un-askable when management is Thin",
      q(v1, "qq_succession")["askable"] is False, str(q(v1, "qq_succession")["askable"]))
st, blocked = answer(ref, "MANAGEMENT", [{"questionKey": "qq_succession", "value": "Documented"}])
check("answering a rule-hidden question is REFUSED (400, not silently dropped)", st == 400, f"{st}")
check("the refusal names the rule that hides it",
      isinstance(blocked, dict) and "qq_mgmt_depth != 'Thin'" in str(blocked.get("message", "")),
      str(blocked))
# The gate and its dependent may be answered together: visibility is judged on the state
# the batch will produce, not the state before it.
st, v2 = answer(ref, "MANAGEMENT", [{"questionKey": "qq_mgmt_depth", "value": "Deep"},
                                    {"questionKey": "qq_succession", "value": "Documented"}])
v2 = must(st, v2, "answer deep + succession")
check("the gate and its dependent can be answered in one step",
      q(v2, "qq_succession")["askable"] is True and q(v2, "qq_succession")["answer"] == "Documented",
      str(q(v2, "qq_succession")))
check("the dropdown answer is deterministically scored from the option table",
      q(v2, "qq_mgmt_depth")["score"] == 90, str(q(v2, "qq_mgmt_depth")["score"]))

# The shipped UI saves a WHOLE step: it re-submits every askable question with its current
# value. Switching a gate off therefore always arrives as "new gate value + the dependent's
# old value" in one batch. That must succeed and CLEAR the dependent — refusing it would make
# the gate impossible to turn off and dead-end the analyst.
st, v2b = answer(ref, "MANAGEMENT", [{"questionKey": "qq_mgmt_depth", "value": "Thin"},
                                     {"questionKey": "qq_succession", "value": "Documented"}])
v2b = must(st, v2b, "whole-step save that switches the gate off")
check("a whole-step save can switch a visibility gate OFF (not a dead-end 400)",
      q(v2b, "qq_mgmt_depth")["answer"] == "Thin", str(q(v2b, "qq_mgmt_depth")["answer"]))
check("the dependent answer is CLEARED by the rule, never left scoring while hidden",
      q(v2b, "qq_succession")["answer"] is None and q(v2b, "qq_succession")["askable"] is False
      and q(v2b, "qq_succession")["score"] is None, str(q(v2b, "qq_succession")))
# ...and back, so the rest of the flow runs against a visible succession question.
st, v2c = answer(ref, "MANAGEMENT", [{"questionKey": "qq_mgmt_depth", "value": "Deep"},
                                     {"questionKey": "qq_succession", "value": "Documented"}])
v2c = must(st, v2c, "restore the gate")
check("re-opening the gate lets the dependent be answered again",
      q(v2c, "qq_succession")["answer"] == "Documented", str(q(v2c, "qq_succession")["answer"]))

print("== 5. Step integrity: unknown question / wrong step are refused ==")
st, _ = answer(ref, "MANAGEMENT", [{"questionKey": "not_a_question", "value": "x"}])
check("unknown question refused (400)", st == 400, f"{st}")
st, _ = answer(ref, "MANAGEMENT", [{"questionKey": "qq_leverage", "value": "1.1"}])
check("a question from another step refused (400)", st == 400, f"{st}")
st, _ = call("POST", f"/risk/api/risk/{ref}/questionnaire/steps/NOT_A_STEP",
             {"answers": [{"questionKey": "qq_mgmt_depth", "value": "Deep"}]}, actor="analyst.user")
check("an unknown step is a 404", st == 404, f"{st}")


print("== 6. Mandatory constraints are enforced SERVER-SIDE at the confirm gate ==")
st, refused = call("POST", f"/risk/api/risk/{ref}/questionnaire/confirm", actor="credit.officer")
check("confirm refused while mandatory questions are unanswered (400)", st == 400, f"{st}")
st, mid = call("GET", f"/risk/api/risk/{ref}/questionnaire")
mid = must(st, mid, "mid view")
check("the outstanding constraints are reported, not just refused",
      mid["valid"] is False and len(mid["errors"]) > 0
      and any("qq_governance" in e or "Governance" in e for e in mid["errors"]),
      str(mid.get("errors")))
check("the step reports its own mandatory backlog",
      step(mid, "MANAGEMENT")["outstandingMandatory"] >= 1
      and step(mid, "FINANCIAL")["outstandingMandatory"] >= 1,
      f"{step(mid, 'MANAGEMENT')['outstandingMandatory']} {step(mid, 'FINANCIAL')['outstandingMandatory']}")


print("== 7. Answers persist per step; the flow resumes where it was left ==")
check("answers captured earlier survive a fresh read",
      q(mid, "qq_mgmt_depth")["answer"] == "Deep" and q(mid, "qq_succession")["answer"] == "Documented",
      f"{q(mid, 'qq_mgmt_depth')['answer']} {q(mid, 'qq_succession')['answer']}")
check("answers are attributed to the human who gave them",
      q(mid, "qq_mgmt_depth")["answerSource"] == "HUMAN", str(q(mid, "qq_mgmt_depth")["answerSource"]))
check("progress reflects the persisted answers",
      mid["totalAnswered"] == 2 and mid["progressPct"] > 0,
      f"{mid.get('totalAnswered')}/{mid.get('totalAskable')} {mid.get('progressPct')}")
check("resume lands on the first step that still blocks confirmation",
      mid["resumeStepKey"] == "MANAGEMENT", str(mid.get("resumeStepKey")))
st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
aud = must(st, aud, "audit")
step_events = [e for e in aud if e["eventType"] == "QUESTIONNAIRE_STEP_ANSWERED"]
check("each step submission is a HUMAN audit event",
      len(step_events) >= 2 and all(e["actorType"] == "HUMAN" for e in step_events),
      f"{len(step_events)} {[e['actorType'] for e in step_events][:3]}")


print("== 8. Re-authoring the model changes the questions asked (no code change) ==")
author_model(True, "v2")
st, v3 = call("GET", f"/risk/api/risk/{ref}/questionnaire")
v3 = must(st, v3, "questionnaire after re-authoring")
check("the newly-authored question is now asked", q(v3, "qq_esg") is not None,
      str(sorted(x["key"] for s in v3["steps"] for x in s["questions"])))
check("the pinned model version moved with the master",
      v3["modelVersion"] > v["modelVersion"], f"{v.get('modelVersion')} -> {v3.get('modelVersion')}")
check("previously captured answers are NOT lost by a definition change",
      q(v3, "qq_mgmt_depth")["answer"] == "Deep", str(q(v3, "qq_mgmt_depth")["answer"]))


# ================================================================ 9. ETB auto-fill

print("== 9. ETB auto-fill produces ADVISORY suggestions with provenance ==")
composite_before = v3["compositeScore"]
st, af = call("POST", f"/risk/api/risk/{ref}/questionnaire/autofill", actor="risk.analyst")
af = must(st, af, "autofill")
check("the borrower is recognised as Existing-To-Bank",
      af["existingToBank"] is True and af["priorApplications"] >= 1,
      f"{af.get('existingToBank')} {af.get('priorApplications')}")
check("suggestions were produced", af["suggested"] >= 3, str(af.get("suggested")))
check("every suggestion is advisory and carries provenance",
      all(s["advisory"] is True and s["status"] == "SUGGESTED" and s["provenanceKind"]
          and s["provenanceRef"] and s["provenanceDetail"] for s in af["suggestions"]),
      str(af["suggestions"][:2]))
check("every suggestion carries a confidence in (0,1]",
      all(0 < s["confidence"] <= 1 for s in af["suggestions"]),
      str([s["confidence"] for s in af["suggestions"]]))
kinds = {s["provenanceKind"] for s in af["suggestions"]}
check("evidence spans the prior questionnaire, the confirmed spread and the prior rating",
      {"PRIOR_QUESTIONNAIRE", "SPREAD", "PRIOR_RATING"} <= kinds, str(sorted(kinds)))
gov_sug = next((s for s in af["suggestions"] if s["questionKey"] == "qq_governance"), None)
check("the prior CONFIRMED answer is proposed verbatim, citing the prior application",
      gov_sug is not None and gov_sug["suggestedValue"] == "Strong"
      and prior_ref in str(gov_sug["provenanceRef"]),
      str(gov_sug))
lev_sug = next((s for s in af["suggestions"] if s["questionKey"] == "qq_leverage"), None)
check("the module-sourced parameter is evidenced from the confirmed spread",
      lev_sug is not None and lev_sug["provenanceKind"] == "SPREAD"
      and "RATIO:NET_LEVERAGE" in str(lev_sug["provenanceRef"]), str(lev_sug))
check("the repeating group is copied row-by-row with its field keys",
      any(s["questionKey"] == "qq_related" and s["itemIndex"] == 0 and s["itemFieldKey"] == "name"
          for s in af["suggestions"]),
      str([s for s in af["suggestions"] if s["questionKey"] == "qq_related"]))
check("the weak grade inference is labelled an inference and priced lower",
      all(s["confidence"] <= 0.6 and "INFERRED" in str(s["provenanceDetail"])
          for s in af["suggestions"] if s["questionKey"] == "qq_esg"),
      str([s for s in af["suggestions"] if s["questionKey"] == "qq_esg"]))


print("== 10. THE INVARIANT: an unconfirmed suggestion never reaches a figure ==")
check("the run's own before/after composite is identical",
      af["compositeScoreBefore"] == af["compositeScoreAfter"],
      f"{af.get('compositeScoreBefore')} -> {af.get('compositeScoreAfter')}")
st, v4 = call("GET", f"/risk/api/risk/{ref}/questionnaire")
v4 = must(st, v4, "view after autofill")
check("the deterministic composite is byte-identical after the run",
      v4["compositeScore"] == composite_before, f"{composite_before} -> {v4['compositeScore']}")
check("suggested questions are STILL unanswered (suggestions are not answers)",
      q(v4, "qq_governance")["answer"] is None and q(v4, "qq_leverage")["answer"] is None,
      f"{q(v4, 'qq_governance')['answer']} {q(v4, 'qq_leverage')['answer']}")
check("the suggestion is surfaced against its question, awaiting a human",
      len(q(v4, "qq_governance")["suggestions"]) == 1 and v4["pendingSuggestions"] >= 3,
      f"{len(q(v4, 'qq_governance')['suggestions'])} {v4.get('pendingSuggestions')}")
g1, p1, s1 = rating_of(ref)
check("authoritative grade / PD / model score byte-identical after auto-fill",
      (g1, p1, s1) == (grade0, pd0, score0), f"{(grade0, pd0, score0)} -> {(g1, p1, s1)}")
st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
aud = must(st, aud, "audit after autofill")
sug_ev = [e for e in aud if e["eventType"] == "QUESTIONNAIRE_SUGGESTED"]
run_ev = [e for e in aud if e["eventType"] == "QUESTIONNAIRE_AUTOFILLED"]
# ATTRIBUTION. Auto-fill is ADVISORY but it is NOT AI: the evidence ladder copies the
# borrower's prior CONFIRMED answers, reads live datapoints the owning modules published
# and derives a labelled inference from a prior grade — all deterministic Java over
# records on file, with no LlmClient anywhere on the path. These were stamped audit.ai,
# which recorded actorType=AI for a records lookup. "Advisory" and "AI-generated" are
# different claims and the trail must only make the one that is true; the human gate
# below is what matters for governance, and it is unchanged.
check("every suggestion is on the trail", len(sug_ev) >= 3, f"{len(sug_ev)}")
check("no suggestion is attributed to AI (nothing here calls a model)",
      not any(e["actorType"] == "AI" for e in sug_ev),
      f"{[e['actorType'] for e in sug_ev][:3]}")
check("every suggestion is stamped as a deterministic engine event",
      len(sug_ev) >= 3 and all(e["actorType"] == "SYSTEM" for e in sug_ev),
      f"{len(sug_ev)} {[e['actorType'] for e in sug_ev][:3]}")
check("the run itself is a deterministic event naming the capability in its detail",
      len(run_ev) == 1 and run_ev[0]["actorType"] == "SYSTEM"
      and (run_ev[0].get("detail") or {}).get("engine") == "questionnaire-autofill"
      and (run_ev[0].get("detail") or {}).get("modelCall") is False,
      str(run_ev[:1]))


print("== 11. The human gate: confirm / reject a suggestion ==")
st, conf = call("POST", f"/risk/api/risk/{ref}/questionnaire/suggestions/{gov_sug['id']}/confirm",
                actor="credit.officer")
conf = must(st, conf, "confirm suggestion")
check("a confirmed suggestion becomes the human's own answer",
      q(conf, "qq_governance")["answer"] == "Strong"
      and q(conf, "qq_governance")["answerSource"] == "HUMAN",
      str(q(conf, "qq_governance")))
check("the confirmed answer now scores (only after the human acted)",
      q(conf, "qq_governance")["score"] == 88 and conf["compositeScore"] != composite_before,
      f"{q(conf, 'qq_governance')['score']} {conf['compositeScore']} vs {composite_before}")
st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
aud = must(st, aud, "audit after confirm")
human_conf = [e for e in aud if e["eventType"] == "QUESTIONNAIRE_SUGGESTION_CONFIRMED"]
check("the confirmation is a HUMAN audit event naming the actor",
      len(human_conf) == 1 and human_conf[0]["actorType"] == "HUMAN"
      and human_conf[0]["actor"] == "credit.officer", str(human_conf[:1]))
st, again = call("POST", f"/risk/api/risk/{ref}/questionnaire/suggestions/{gov_sug['id']}/confirm",
                 actor="credit.officer")
check("a suggestion cannot be confirmed twice (409)", st == 409, f"{st}")

esg_sug = next((s for s in af["suggestions"] if s["questionKey"] == "qq_esg"), None)
if esg_sug:
    st, _ = call("POST", f"/risk/api/risk/{ref}/questionnaire/suggestions/{esg_sug['id']}/reject",
                 {"reason": ""}, actor="credit.officer")
    check("rejecting without a reason is refused (400)", st == 400, f"{st}")
    st, rej = call("POST", f"/risk/api/risk/{ref}/questionnaire/suggestions/{esg_sug['id']}/reject",
                   {"reason": "Inference from a stale grade — not evidence"}, actor="credit.officer")
    rej = must(st, rej, "reject suggestion")
    check("a rejected suggestion writes NO answer",
          q(rej, "qq_esg")["answer"] is None, str(q(rej, "qq_esg")["answer"]))
    st, sugs = call("GET", f"/risk/api/risk/{ref}/questionnaire/suggestions")
    sugs = must(st, sugs, "suggestion history")
    check("reject is retained as history with its reason and decider",
          any(s["id"] == esg_sug["id"] and s["status"] == "REJECTED"
              and s["decidedBy"] == "credit.officer" and s["decisionNote"] for s in sugs),
          str([s for s in sugs if s["id"] == esg_sug["id"]]))


print("== 12. AI OFF removes AI, never the human capability ==")
st, gov = call("POST", "/config/api/masters/AI_GOVERNANCE",
               {"recordKey": "model-scoring", "payload": {"enabled": False}}, actor="master.maker")
gov = must(st, gov, "disable model-scoring")
call("POST", f"/config/api/masters/records/{gov['id']}/approve", actor="master.checker")
call("POST", "/risk/api/governance/ai/cache/invalidate")
st, off = call("POST", f"/risk/api/risk/{ref}/questionnaire/autofill", actor="risk.analyst")
check("auto-fill is refused when the capability is disabled (403)", st == 403, f"{st}")
st, still = call("GET", f"/risk/api/risk/{ref}/questionnaire")
check("the questionnaire still renders with AI off", st == 200 and still["modelKey"] == MODEL_KEY, f"{st}")
st, manual = answer(ref, "MANAGEMENT", [{"questionKey": "qq_esg", "value": "Leading"}])
check("a human can still ANSWER with AI off", st == 200, f"{st} {manual}")
check("the manual answer scored normally with AI off",
      st == 200 and q(manual, "qq_esg")["answer"] == "Leading"
      and q(manual, "qq_esg")["answerSource"] == "HUMAN", str(q(manual, "qq_esg") if st == 200 else manual))
st, gov2 = call("POST", "/config/api/masters/AI_GOVERNANCE",
                {"recordKey": "model-scoring", "payload": {"enabled": True}}, actor="master.maker")
gov2 = must(st, gov2, "re-enable model-scoring")
call("POST", f"/config/api/masters/records/{gov2['id']}/approve", actor="master.checker")
call("POST", "/risk/api/governance/ai/cache/invalidate")
st, back = call("POST", f"/risk/api/risk/{ref}/questionnaire/autofill", actor="risk.analyst")
check("auto-fill works again once re-enabled", st == 200, f"{st}")


print("== 13. Finish the flow: confirm the remaining suggestions, then the human gate ==")
st, allc = call("POST", f"/risk/api/risk/{ref}/questionnaire/suggestions/confirm", {"ids": []},
                actor="credit.officer")
allc = must(st, allc, "confirm all")
check("the repeating group materialised from the confirmed suggestions",
      len(q(allc, "qq_related")["items"]) >= 1, str(q(allc, "qq_related")["items"]))
check("every mandatory constraint is now met",
      allc["valid"] is True and allc["errors"] == [], str(allc.get("errors")))
st, done = call("POST", f"/risk/api/risk/{ref}/questionnaire/confirm", actor="credit.officer")
done = must(st, done, "confirm questionnaire")
check("the questionnaire is CONFIRMED by a named human",
      done["status"] == "CONFIRMED" and done["confirmedBy"] == "credit.officer",
      f"{done.get('status')} {done.get('confirmedBy')}")
st, rerate = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
rerate = must(st, rerate, "re-rate")
check("a CONFIRMED advisory questionnaire still does not move the grade (not model-of-record)",
      rerate["finalGrade"] == grade0 and rerate["modelScore"] == score0,
      f"{(grade0, score0)} -> {(rerate['finalGrade'], rerate['modelScore'])}")


# ================================================================ 14. explainability

print("== 14. Rating explainability is DETERMINISTIC and reconciles to the breakdown ==")
st, ex = call("GET", f"/risk/api/risk/{ref}/rating/explain")
ex = must(st, ex, "explain")
check("the explanation declares itself deterministic and explains the grade of record",
      ex["deterministic"] is True and ex["explainsAuthoritativeScore"] is True
      and ex["gradeSource"] == "SCORECARD",
      f"{ex.get('deterministic')} {ex.get('explainsAuthoritativeScore')} {ex.get('gradeSource')}")
check("per-factor contributions are present and ranked by size",
      len(ex["factors"]) >= 3
      and [f["rank"] for f in ex["factors"]] == list(range(1, len(ex["factors"]) + 1))
      and all(ex["factors"][i]["contribution"] >= ex["factors"][i + 1]["contribution"]
              for i in range(len(ex["factors"]) - 1)),
      str([(f["key"], f["rank"], f["contribution"]) for f in ex["factors"]]))
check("each contribution IS score x weight (recomputed, not quoted)",
      all(abs(f["contribution"] - f["score"] * f["weight"]) <= 0.01 for f in ex["factors"]),
      str([(f["key"], f["score"], f["weight"], f["contribution"]) for f in ex["factors"]]))
check("the recomputed total reconciles to the persisted scoreBreakdown total",
      ex["reconciles"] is True and abs(ex["reconciliationDelta"]) <= ex["reconciliationTolerance"],
      f"recomputed={ex['recomputedScore']} persisted={ex['explainedScore']} "
      f"delta={ex['reconciliationDelta']} tol={ex['reconciliationTolerance']}")
check("the recomputed total equals the authoritative model score",
      abs(ex["recomputedScore"] - ex["authoritativeScore"]) <= ex["reconciliationTolerance"],
      f"{ex['recomputedScore']} vs {ex['authoritativeScore']}")
check("contribution shares sum to 100%",
      abs(sum(f["contributionPct"] for f in ex["factors"]) - 100.0) <= 0.5,
      str(sum(f["contributionPct"] for f in ex["factors"])))
check("the ladder is provably the one that graded the rating (not merely the active pack)",
      ex["ladderMatchesRating"] is True and ex["ladderSource"] == ex["scorecardSource"],
      f"ladderSource={ex.get('ladderSource')} scorecardSource={ex.get('scorecardSource')}")
check("the band analysis is therefore published rather than withheld",
      ex["bandAnalysisAvailable"] is True, str(ex.get("bandAnalysisAvailable")))
check("the grade ladder is the resolved one, ordered best-first",
      len(ex["ladder"]) >= 2
      and all(ex["ladder"][i]["minScore"] > ex["ladder"][i + 1]["minScore"]
              for i in range(len(ex["ladder"]) - 1)),
      str(ex["ladder"]))

print("== 15. Distance to the next grade, and the band-boundary drivers ==")
up = ex["distanceToUpgrade"]
down = ex["distanceToDowngrade"]
check("the distances are populated (the band analysis was not withheld)",
      up is not None or down is not None, f"{up} {down}")
check("distance to the next grade UP is the cut-point less the score",
      up is None or abs((ex["authoritativeScore"] + up["points"]) - up["cutoff"]) <= 0.02,
      str(up))
check("headroom before a downgrade is the score less the current floor",
      down is None or abs((ex["authoritativeScore"] - down["points"]) - down["cutoff"]) <= 0.02,
      str(down))
check("the score really does sit inside the reported band",
      up is None or ex["authoritativeScore"] < up["cutoff"], f"{ex['authoritativeScore']} {up}")
check("every boundary driver genuinely re-grades to a DIFFERENT grade",
      all(d["gradeWithoutFactor"] != ex["modelGrade"]
          and abs((ex["authoritativeScore"] - d["contribution"]) - d["scoreWithoutFactor"]) <= 0.02
          for d in ex["boundaryDrivers"]),
      str(ex["boundaryDrivers"]))
check("per-factor swing brackets the actual score",
      all(s["worstCaseScore"] <= ex["authoritativeScore"] + 0.02
          and s["bestCaseScore"] >= ex["authoritativeScore"] - 0.02 for s in ex["swings"]),
      str(ex["swings"][:3]))
check("the deterministic summary quotes the grade and the score",
      ex["modelGrade"] in ex["summary"] and "deterministic score" in ex["summary"], str(ex["summary"])[:200])
st, aud_ro = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
aud_ro = must(st, aud_ro, "audit after explain")
check("the explain READ stamps no audit event at all",
      not any(e["eventType"].startswith("RATING_EXPLANATION") for e in aud_ro),
      str([e["eventType"] for e in aud_ro if "EXPLAN" in e["eventType"]]))

print("== 16. The AI narrative sits ON TOP and moves nothing ==")
st, nar = call("POST", f"/risk/api/risk/{ref}/rating/explain/narrative", actor="risk.analyst")
nar = must(st, nar, "narrative")
check("the narrative is advisory and echoes the unchanged grade",
      nar["advisory"] is True and nar["gradeUnchanged"] is True
      and nar["authoritativeGrade"] == grade0, str({k: nar.get(k) for k in
                                                    ("advisory", "gradeUnchanged", "authoritativeGrade")}))
check("the narrative carries the deterministic basis it is grounded on",
      nar["deterministicBasis"]["recomputedScore"] == ex["recomputedScore"]
      and nar["deterministicBasis"]["deterministic"] is True,
      str(nar["deterministicBasis"].get("recomputedScore")))
check("with no external model configured the deterministic summary stands verbatim "
      "(and nothing is claimed as AI)",
      nar["aiDrafted"] is True or nar["narrative"] == ex["summary"],
      f"aiDrafted={nar.get('aiDrafted')}")
g2, p2, s2 = rating_of(ref)
check("authoritative grade / PD / model score byte-identical after explain + narrative",
      (g2, p2, s2) == (grade0, pd0, score0), f"{(grade0, pd0, score0)} -> {(g2, p2, s2)}")


# ================================================================ 17. manual reference

print("== 17. Risk-entity manual reference is first-class, typed and audited ==")
st, types = call("GET", "/risk/api/risk/rating/references/types")
types = must(st, types, "reference types")
check("the reference taxonomy is served for the UI",
      "EXTERNAL_RATING" in types and "COMMITTEE_NOTE" in types, str(types))
st, bad = call("POST", f"/risk/api/risk/{ref}/rating/references",
               {"referenceType": "NOT_A_TYPE", "referenceValue": "X",
                "justification": "j"}, actor="credit.officer")
check("an unknown reference type is refused (400)", st == 400, f"{st}")
st, nojust = call("POST", f"/risk/api/risk/{ref}/rating/references",
                  {"referenceType": "EXTERNAL_RATING", "referenceValue": "AA-",
                   "justification": "   "}, actor="credit.officer")
check("a reference without a justification is refused (400)", st == 400, f"{st}")
st, rec = call("POST", f"/risk/api/risk/{ref}/rating/references",
               {"referenceType": "external_rating", "referenceLabel": "Agency AA-/Stable",
                "referenceValue": "AA-", "referenceSource": "Domestic agency",
                "referenceAsOf": "2026-06-30",
                "justification": "External opinion one notch above the internal grade; "
                                 "committee asked for it on file."},
               actor="credit.officer")
rec = must(st, rec, "record reference")
check("the reference is stored typed, normalised and advisory",
      rec["referenceType"] == "EXTERNAL_RATING" and rec["status"] == "RECORDED"
      and rec["advisory"] is True and rec["recordedBy"] == "credit.officer",
      str({k: rec.get(k) for k in ("referenceType", "status", "advisory", "recordedBy")}))
check("it quotes a READ-ONLY snapshot of the rating it was recorded against",
      rec["gradeSnapshot"] == grade0 and rec["pdSnapshot"] == pd0 and rec["ratingId"] is not None,
      str({k: rec.get(k) for k in ("gradeSnapshot", "pdSnapshot", "ratingId")}))
st, listed = call("GET", f"/risk/api/risk/{ref}/rating/references")
listed = must(st, listed, "list references")
check("the reference is queryable against the deal (not buried in a note)",
      any(r["id"] == rec["id"] and r["referenceAsOf"] == "2026-06-30" for r in listed), str(listed))
st, aud = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
aud = must(st, aud, "audit after reference")
recorded = [e for e in aud if e["eventType"] == "RATING_REFERENCE_RECORDED"]
check("recording a reference is a HUMAN audit event",
      len(recorded) == 1 and recorded[0]["actorType"] == "HUMAN"
      and recorded[0]["actor"] == "credit.officer", str(recorded[:1]))
st, _ = call("POST", f"/risk/api/risk/rating/references/{rec['id']}/withdraw", {"reason": ""},
             actor="credit.officer")
check("withdrawal without a reason is refused (400)", st == 400, f"{st}")
st, wd = call("POST", f"/risk/api/risk/rating/references/{rec['id']}/withdraw",
              {"reason": "Superseded by a fresh agency opinion"}, actor="credit.officer")
wd = must(st, wd, "withdraw reference")
check("withdrawal is a state change with a reason, never a deletion",
      wd["status"] == "WITHDRAWN" and wd["withdrawnBy"] == "credit.officer"
      and wd["withdrawalReason"], str({k: wd.get(k) for k in ("status", "withdrawnBy")}))
st, again = call("POST", f"/risk/api/risk/rating/references/{rec['id']}/withdraw",
                 {"reason": "again"}, actor="credit.officer")
check("a withdrawn reference cannot be withdrawn twice (409)", st == 409, f"{st}")


print("== 18. Confirm-all SKIPS what a prior confirmation just hid (no batch roll-back) ==")
# A borrower whose last confirmed questionnaire said management is Thin. Auto-fill proposes
# BOTH mgmt_depth="Thin" (from that answer) and a succession value (succession is visible while
# mgmt_depth is unanswered). Confirming in id order sets Thin FIRST, which retires succession —
# so its suggestion is no longer confirmable. It must be skipped and reported, never allowed to
# abort the batch and roll back the valid confirmation alongside it.
cp_thin = counterparty("B")
prior_thin = rated_deal(cp_thin)
call("GET", f"/risk/api/risk/{prior_thin}/questionnaire")
st, _ = answer(prior_thin, "MANAGEMENT", [{"questionKey": "qq_mgmt_depth", "value": "Thin"},
                                          {"questionKey": "qq_governance", "value": "Fair"}])
must(st, _, "thin prior management step")
st, _ = answer(prior_thin, "FINANCIAL", [
    {"questionKey": "qq_leverage", "value": "2.2"},
    {"questionKey": "qq_related", "itemIndex": 0, "itemFieldKey": "name", "value": "Affiliate"},
    {"questionKey": "qq_related", "itemIndex": 0, "itemFieldKey": "amount", "value": "40"}])
must(st, _, "thin prior financial step")
st, pc = call("POST", f"/risk/api/risk/{prior_thin}/questionnaire/confirm", actor="credit.officer")
pc = must(st, pc, "thin prior confirm")

thin_ref = rated_deal(cp_thin)
st, taf = call("POST", f"/risk/api/risk/{thin_ref}/questionnaire/autofill", actor="risk.analyst")
taf = must(st, taf, "thin autofill")
sug_keys = {s["questionKey"] for s in taf["suggestions"]}
check("auto-fill proposes both the gate and the question it will retire",
      {"qq_mgmt_depth", "qq_succession"} <= sug_keys, str(sorted(sug_keys)))
st, batch = call("POST", f"/risk/api/risk/{thin_ref}/questionnaire/suggestions/confirm", {"ids": []},
                 actor="credit.officer")
batch = must(st, batch, "confirm all with a self-hiding batch")
check("the valid confirmation survives (no roll-back of the whole batch)",
      q(batch, "qq_mgmt_depth")["answer"] == "Thin", str(q(batch, "qq_mgmt_depth")["answer"]))
check("the retired question is left unanswered and un-askable",
      q(batch, "qq_succession")["answer"] is None and q(batch, "qq_succession")["askable"] is False,
      str(q(batch, "qq_succession")))
st, tsugs = call("GET", f"/risk/api/risk/{thin_ref}/questionnaire/suggestions")
tsugs = must(st, tsugs, "thin suggestions")
check("the skipped suggestion stays SUGGESTED (reported, not silently consumed)",
      any(s["questionKey"] == "qq_succession" and s["status"] == "SUGGESTED" for s in tsugs),
      str([(s["questionKey"], s["status"]) for s in tsugs]))
st, taud = call("GET", f"/risk/api/audit/subject?type=Application&id={thin_ref}")
taud = must(st, taud, "thin audit")
skips = [e for e in taud if e["eventType"] == "QUESTIONNAIRE_SUGGESTIONS_SKIPPED"]
check("the skip is an auditable HUMAN event naming what was left outstanding",
      len(skips) == 1 and skips[0]["actorType"] == "HUMAN"
      and "qq_succession" in skips[0]["summary"], str(skips[:1]))


print("== 19. THE CLOSING INVARIANT: the rating of record never moved ==")
g3, p3, s3 = rating_of(ref)
check("grade / PD / model score byte-identical across the whole suite",
      (g3, p3, s3) == (grade0, pd0, score0), f"{(grade0, pd0, score0)} -> {(g3, p3, s3)}")
st, prior_sum = call("GET", f"/risk/api/risk/{prior_ref}")
prior_sum = must(st, prior_sum, "prior summary")
check("the prior deal read for evidence was not mutated by being read",
      prior_sum["rating"]["finalGrade"] is not None
      and prior_sum["rating"]["confirmed"] is True,
      str(prior_sum["rating"].get("finalGrade")))


print(f"\n== guided questionnaire / auto-fill / explainability e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
