#!/usr/bin/env python3
"""
Rating model of record — e2e (P1 item 10).

By default the configurable scoring model is purely ADVISORY: its weighted
composite never moves the authoritative grade (proved by e2e_modelconfig.py).
This test exercises the OPT-IN path: when a MODEL_DEFINITION is flagged
`ratingModelOfRecord: true` AND a named human has CONFIRMED a model instance
for the deal, the model composite becomes the authoritative grade — mapped
through the SAME MasterScale score->grade ladder the deterministic scorecard
uses (0-100 composite -> AAA..D). The figure path stays deterministic and
reproducible; only its SOURCE moves from SCORECARD to MODEL_OF_RECORD.

Proves:
  1. A model-of-record deal with NO confirmed instance falls back to the
     deterministic scorecard (gradeSource=SCORECARD) — the feature is inert
     until a human confirms.
  2. Confirming the model instance flips the authoritative grade to the
     composite-derived grade (composite 40 -> MasterScale CCC),
     gradeSource=MODEL_OF_RECORD, modelScore=composite, with model provenance
     in the breakdown.
  3. CONTROL: an identical model NOT flagged model-of-record stays advisory —
     confirming its instance leaves the scorecard grade byte-identical
     (gradeSource=SCORECARD). The flag alone is the gate.
  4. (section 5, docs/KNOWN-DEFECTS.md D2) The advisory recommender reads a GENUINE ZERO ratio
     as the signal it is. StandaloneScorer's financial/liquidity branch guarded every ratio with
     `> 0` — a workaround for StandardRatios publishing the same 0.0 for a genuine zero and an
     undefined ratio — so a borrower whose CURRENT_RATIO is genuinely 0 escaped its penalty.
     undefinedKeys() now answers that question, so the guards are gone. Asserted on TWO deals
     that both publish CURRENT_RATIO = exactly 0.0 and mean opposite things (zero current assets
     vs zero current liabilities): the genuine zero takes the -15 and says so, the undefined one
     contributes nothing in either direction and says WHICH it is, and the two therefore recommend
     different scores — where pre-fix they were identical. Advisory only, and asserted so: the
     probe model is not ratingModelOfRecord, both composites are WITHHELD, and both authoritative
     grades are byte-identical after the run.

     This needs a STANDALONE question whose key reaches that branch (financial / liquidity /
     flexibility). No shipped definition has one — corporate-rating-v1's standalone keys are
     mgmt_quality / business_profile / succession / esg_band — so the branch is unreachable from
     shipped configuration and the suite authors `lq-rating-adv-v1` to reach it.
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
    return {"value": v, "sourceDocument": "rm.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def deal(suffix, segment, sector):
    """Create a rated-ready deal (cp -> app -> spread -> confirm) but do NOT rate it."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"RatingModel {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"RM{suffix}", "jurisdiction": "IN-RBI",
        "segment": segment, "sector": sector, "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "cp")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "app")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    return ref


def publish_model(record_key, segment, sector, model_of_record):
    """Publish a single-dropdown MODEL_DEFINITION via maker-checker and activate it.

    Both test models pin (segment, sector) so they resolve uniquely for THIS suite's
    deals and never collide with another suite's segment-only model definitions
    (e.g. e2e_modelconfig publishes an e2e-custom-v1 for TRADE_FINANCE)."""
    payload = {
        "modelKey": record_key,
        "displayName": f"{sector} Rating ({'of record' if model_of_record else 'advisory'})",
        "selector": {"segment": segment, "sector": sector},
        "constraints": {"minAnswered": 1, "mandatory": ["risk_view"]},
        "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 46},
                              {"band": "WEAK", "min": 0}]},
        "sections": [{"key": "OVERALL", "kind": "QUALITATIVE", "label": "Overall", "weight": 1.0,
                      "questions": [{"key": "risk_view", "type": "DROPDOWN", "label": "Credit view",
                                     "weight": 1.0, "required": True,
                                     "options": [{"label": "Strong", "score": 80},
                                                 {"label": "Weak", "score": 40}]}]}],
    }
    if model_of_record:
        payload["ratingModelOfRecord"] = True
    st, sub = call("POST", "/config/api/masters/MODEL_DEFINITION",
                   {"recordKey": record_key, "payload": payload}, actor="master.maker")
    sub = must(st, sub, f"submit {record_key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
    must(st, ap, f"approve {record_key}")
    return record_key


def source_of(rating):
    return (rating.get("scoreBreakdown") or {}).get("gradeSource")


print("== 1. Publish two single-dropdown models: one model-of-record, one advisory ==")
publish_model("pf-rating-mor-v1", "PROJECT_FINANCE", "INFRASTRUCTURE", model_of_record=True)
publish_model("pf-rating-adv-v1", "PROJECT_FINANCE", "RENEWABLES", model_of_record=False)

st, r_pf = call("GET", "/config/api/models/resolve?jurisdiction=IN-RBI&sector=INFRASTRUCTURE&segment=PROJECT_FINANCE")
r_pf = must(st, r_pf, "resolve PF/INFRASTRUCTURE")
check("PF/INFRASTRUCTURE resolves the model-of-record definition",
      r_pf["payload"]["modelKey"] == "pf-rating-mor-v1", str(r_pf["payload"].get("modelKey")))
check("its payload carries ratingModelOfRecord=true",
      r_pf["payload"].get("ratingModelOfRecord") is True, str(r_pf["payload"].get("ratingModelOfRecord")))
st, r_adv = call("GET", "/config/api/models/resolve?jurisdiction=IN-RBI&sector=RENEWABLES&segment=PROJECT_FINANCE")
r_adv = must(st, r_adv, "resolve PF/RENEWABLES")
check("PF/RENEWABLES resolves the advisory (non-of-record) definition",
      r_adv["payload"]["modelKey"] == "pf-rating-adv-v1"
      and not r_adv["payload"].get("ratingModelOfRecord"), str(r_adv["payload"].get("modelKey")))


print("\n== 2. Model-of-record deal: NO confirmed instance -> scorecard fallback ==")
ref = deal("PF", "PROJECT_FINANCE", "INFRASTRUCTURE")
st, r1 = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
r1 = must(st, r1, "rate #1 (no instance)")
scorecard_grade = r1["finalGrade"]
check("no confirmed model instance -> gradeSource=SCORECARD (feature inert)",
      source_of(r1) == "SCORECARD", str(source_of(r1)))
check("scorecard produced a healthy grade (not the model's CCC)",
      scorecard_grade not in (None, "CCC", "CC", "C", "D"), str(scorecard_grade))


print("\n== 3. Confirm the model instance (composite 40) -> flips grade to MODEL_OF_RECORD ==")
st, view = call("POST", f"/risk/api/risk/{ref}/model/resolve", actor="risk.analyst")
view = must(st, view, "resolve model on deal")
check("deal resolves its model-of-record definition",
      view["modelKey"] == "pf-rating-mor-v1", str(view.get("modelKey")))
st, ans = call("POST", f"/risk/api/risk/{ref}/model/answer",
               {"answers": [{"questionKey": "risk_view", "value": "Weak"}]}, actor="risk.analyst")
ans = must(st, ans, "answer risk_view=Weak")
check("single dropdown answer -> advisory composite 40",
      ans["compositeScore"] == 40, str(ans.get("compositeScore")))
st, conf = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor="credit.officer")
conf = must(st, conf, "confirm model instance")
check("model instance CONFIRMED by a named human", conf["status"] == "CONFIRMED", str(conf.get("status")))

st, r2 = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
r2 = must(st, r2, "rate #2 (confirmed instance)")
check("confirmed model-of-record -> gradeSource=MODEL_OF_RECORD",
      source_of(r2) == "MODEL_OF_RECORD", str(source_of(r2)))
check("authoritative grade now the composite ladder result (40 -> CCC)",
      r2["finalGrade"] == "CCC", str(r2.get("finalGrade")))
check("modelScore carries the composite (40.0)", r2["modelScore"] == 40.0, str(r2.get("modelScore")))
check("breakdown records the model provenance",
      isinstance((r2.get("scoreBreakdown") or {}).get("modelOfRecord"), dict),
      str((r2.get("scoreBreakdown") or {}).get("modelOfRecord")))
mor = (r2.get("scoreBreakdown") or {}).get("modelOfRecord") or {}
check("provenance names the confirming human + model key",
      mor.get("confirmedBy") == "credit.officer" and mor.get("modelKey") == "pf-rating-mor-v1",
      str(mor))

st, summary = call("GET", f"/risk/api/risk/{ref}")
summary = must(st, summary, "risk summary")
check("latest authoritative rating reads CCC (model of record)",
      summary["rating"]["finalGrade"] == "CCC", str(summary["rating"].get("finalGrade")))


print("\n== 4. CONTROL: identical model NOT flagged of-record stays advisory ==")
cref = deal("PFADV", "PROJECT_FINANCE", "RENEWABLES")
st, c1 = call("POST", f"/risk/api/risk/{cref}/rate", actor="analyst.user")
c1 = must(st, c1, "control rate #1")
control_grade = c1["finalGrade"]
check("control deal rated by scorecard", source_of(c1) == "SCORECARD", str(source_of(c1)))

call("POST", f"/risk/api/risk/{cref}/model/resolve", actor="risk.analyst")
call("POST", f"/risk/api/risk/{cref}/model/answer",
     {"answers": [{"questionKey": "risk_view", "value": "Weak"}]}, actor="risk.analyst")
st, cconf = call("POST", f"/risk/api/risk/{cref}/model/confirm", actor="credit.officer")
cconf = must(st, cconf, "control confirm")
check("control model instance CONFIRMED (composite 40, advisory)",
      cconf["status"] == "CONFIRMED" and cconf["compositeScore"] == 40,
      f"{cconf.get('status')} {cconf.get('compositeScore')}")

st, c2 = call("POST", f"/risk/api/risk/{cref}/rate", actor="analyst.user")
c2 = must(st, c2, "control rate #2")
check("confirmed advisory instance does NOT move the grade (still SCORECARD)",
      source_of(c2) == "SCORECARD", str(source_of(c2)))
check("control authoritative grade byte-identical after confirm",
      c2["finalGrade"] == control_grade, f"{control_grade} -> {c2.get('finalGrade')}")
check("control grade is NOT the model composite CCC (flag alone is the gate)",
      c2["finalGrade"] != "CCC", str(c2.get("finalGrade")))


# ============== 5. D2: the advisory recommender reads a GENUINE ZERO as the signal it is
# THE DEFECT (docs/KNOWN-DEFECTS.md D2). StandaloneScorer's financial/liquidity branch guarded
# every ratio with `> 0`, written as a workaround while StandardRatios published the same 0.0 for a
# genuinely-zero ratio and an undefined one. The cost was the absent-vs-zero inversion in miniature:
# a borrower whose CURRENT_RATIO is genuinely 0 ESCAPED its penalty. StandardRatios.undefinedKeys()
# now answers the real question, so the guards are gone and availability is tested where it belongs.
#
# The two deals below both publish CURRENT_RATIO = EXACTLY 0.0 and mean opposite things:
#   LQZERO  — CURRENT_ASSETS 0 against real liabilities: a genuine zero. Liquidity failure.
#   LQUNDEF — CURRENT_LIABILITIES 0: safeDiv's fallback. No figure at all.
# Pre-fix the recommender could not tell them apart and scored BOTH as "no figure", so both came
# out identical. The probe model is NOT ratingModelOfRecord, so this is advisory throughout — which
# section 5c asserts rather than assumes.
print("\n== 5. D2: a genuine zero ratio is read as a figure, an undefined one contributes nothing ==")
LQ_SECTOR = "D2_LIQUIDITY_PROBE"   # a sector no other suite books a deal in; see publish_model
LQ_KEY = "liquidity_flexibility"   # matches StandaloneScorer's financial/liquidity/flexibility branch


def publish_liquidity_model():
    """A STANDALONE liquidity question — the only shape that reaches the branch under test.

    None of the shipped definitions has one (corporate-rating-v1's standalone keys are
    mgmt_quality / business_profile / succession / esg_band), so the branch is unreachable
    without authoring this. FIXED recordKey with a pinned (segment, sector) selector, for the
    reason publish_model() states: approve() supersedes the prior ACTIVE record of the same
    (type, key, jurisdiction), so a second run leaves exactly ONE active record. A per-run
    STAMPED key would instead leave two active records tied on one selector, and the resolver
    would pick between them by recordKey order.

    Two options whose scores BRACKET the heuristic's output, so the fix is visible in the
    recommended value and not only in the rationale text.
    """
    payload = {
        "modelKey": "lq-rating-adv-v1",
        "displayName": "Liquidity-branch probe (advisory)",
        "selector": {"segment": "PROJECT_FINANCE", "sector": LQ_SECTOR},
        "constraints": {"minAnswered": 1, "mandatory": [LQ_KEY]},
        "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 46},
                              {"band": "WEAK", "min": 0}]},
        "sections": [{"key": "OVERALL", "kind": "QUALITATIVE", "label": "Overall", "weight": 1.0,
                      "questions": [{"key": LQ_KEY, "type": "DROPDOWN",
                                     "label": "Financial flexibility & liquidity",
                                     "weight": 1.0, "required": True,
                                     "source": {"kind": "STANDALONE",
                                                "prompt": "Assess liquidity headroom and financial flexibility."},
                                     "options": [{"label": "Weak", "score": 40},
                                                 {"label": "Strong", "score": 80}]}]}],
    }
    st_, sub_ = call("POST", "/config/api/masters/MODEL_DEFINITION",
                     {"recordKey": "lq-rating-adv-v1", "payload": payload}, actor="master.maker")
    sub_ = must(st_, sub_, "submit lq-rating-adv-v1")
    must(*call("POST", f"/config/api/masters/records/{sub_['id']}/approve", actor="master.checker"),
         "approve lq-rating-adv-v1")


def liquidity_deal(suffix, ca, cl):
    """A deal on the probe selector whose CURRENT_ASSETS / CURRENT_LIABILITIES are under test."""
    st_, cp_ = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"RatingModel {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"RM{suffix}", "jurisdiction": "IN-RBI",
        "segment": "PROJECT_FINANCE", "sector": LQ_SECTOR, "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp_ = must(st_, cp_, f"cp {suffix}")
    st_, app_ = call("POST", "/origination/api/applications", {
        "counterpartyId": cp_["id"], "counterpartyRef": cp_["reference"],
        "counterpartyName": cp_["legalName"],
        "jurisdiction": "IN-RBI", "segment": "PROJECT_FINANCE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    r_ = must(st_, app_, f"app {suffix}")["reference"]
    # Only ca / cl vary. Every other line is the suite's standard chart, so NET_LEVERAGE (1.222)
    # and DSCR (2.0) are identical on both deals and the current ratio is the sole difference.
    must(*call("POST", f"/origination/api/applications/{r_}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, ca, 0.6e9, cl, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
    ]}, actor="analyst.user"), f"spread {suffix}")
    # A SECOND human: confirmSpread enforces maker != checker, and the branch under test is gated
    # on spreadConfirmed — an unconfirmed spread would make every ratio read "not defined" and the
    # contrast below would pass for entirely the wrong reason.
    must(*call("POST", f"/origination/api/applications/{r_}/spread/confirm", actor="credit.head"),
         f"spread confirm {suffix}")
    return r_


def recommendation(view, key=LQ_KEY):
    for s_ in view.get("sections") or []:
        for qq in s_.get("questions") or []:
            if qq.get("key") == key:
                return qq
    return {}


publish_liquidity_model()
st, r_lq = call("GET",
                f"/config/api/models/resolve?jurisdiction=IN-RBI&sector={LQ_SECTOR}&segment=PROJECT_FINANCE")
r_lq = must(st, r_lq, "resolve the liquidity probe")
check("the liquidity probe definition resolves on its own pinned selector",
      r_lq["payload"]["modelKey"] == "lq-rating-adv-v1", str(r_lq["payload"].get("modelKey")))
check("and it is NOT a model of record (so this whole section is advisory by construction)",
      not r_lq["payload"].get("ratingModelOfRecord"), str(r_lq["payload"].get("ratingModelOfRecord")))

ref_zero = liquidity_deal("LQZERO", ca=0, cl=1.5e9)        # genuine zero
ref_undef = liquidity_deal("LQUNDEF", ca=2.5e9, cl=0)      # safeDiv fallback

# NON-VACUITY: both deals must publish the SAME 0.0, or the contrast below proves nothing.
pub = {}
for lbl, rr in (("zero", ref_zero), ("undef", ref_undef)):
    st, ci = call("GET", f"/origination/api/applications/{rr}/credit-inputs")
    ci = must(st, ci, f"credit-inputs {lbl}")
    pub[lbl] = (ci.get("ratios") or {}).get("CURRENT_RATIO")
    check(f"the {lbl} deal's spread is CONFIRMED (the branch's availability gate)",
          ci.get("spreadConfirmed") is True, str(ci.get("spreadConfirmed")))
check("BOTH deals publish CURRENT_RATIO = exactly 0.0 (indistinguishable by value)",
      pub["zero"] == 0.0 and pub["undef"] == 0.0, str(pub))

grade_zero = must(*call("POST", f"/risk/api/risk/{ref_zero}/rate", actor="analyst.user"),
                  "rate zero")["finalGrade"]
grade_undef = must(*call("POST", f"/risk/api/risk/{ref_undef}/rate", actor="analyst.user"),
                   "rate undef")["finalGrade"]

st, sg_zero = call("POST", f"/risk/api/risk/{ref_zero}/model/suggest", actor="risk.analyst")
sg_zero = must(st, sg_zero, "suggest on the genuine-zero deal")
st, sg_undef = call("POST", f"/risk/api/risk/{ref_undef}/model/suggest", actor="risk.analyst")
sg_undef = must(st, sg_undef, "suggest on the undefined deal")
qz, qu = recommendation(sg_zero), recommendation(sg_undef)
check("both deals got a machine recommendation on the liquidity question (non-vacuity)",
      qz.get("held") is True and qu.get("held") is True
      and qz.get("answerSource") == "HEURISTIC" and qu.get("answerSource") == "HEURISTIC",
      f"zero={qz.get('held')}/{qz.get('answerSource')} undef={qu.get('held')}/{qu.get('answerSource')}")

# ---- 5a. THE assertion. Pre-fix the `> 0` guard made `cr < 1.0` unreachable at cr == 0, so the
# genuine zero added NO driver at all and escaped the -15 the weakest liquidity position earns.
check("the GENUINE zero current ratio now takes its penalty, and the rationale says so",
      "current ratio 0.00 (-15)" in (qz.get("rationale") or ""), str(qz.get("rationale")))
# ---- 5b. ...and the undefined one is not scored in EITHER direction, which the old guards could
# not express: they suppressed the penalty but still printed the figure as though it were one.
check("the UNDEFINED current ratio contributes nothing, and the rationale says which it is",
      "current ratio not defined by the confirmed spread" in (qu.get("rationale") or ""),
      str(qu.get("rationale")))
check("the undefined deal is NOT penalised for a figure that does not exist",
      "current ratio 0.00 (-15)" not in (qu.get("rationale") or ""), str(qu.get("rationale")))
# The behavioural consequence, not just the prose: pre-fix both recommended the SAME option because
# both scored identically. Asserted as a DIRECTION so retuning a weight cannot make it brittle.
check("so the two deals now recommend DIFFERENT scores (pre-fix they were identical)",
      isinstance(qz.get("recommendedScore"), (int, float))
      and isinstance(qu.get("recommendedScore"), (int, float))
      and qz["recommendedScore"] < qu["recommendedScore"],
      f"zero={qz.get('recommendedScore')} undef={qu.get('recommendedScore')}")
# Attribution stays honest on this path: it is a Java heuristic and says so (D1's rule, held here).
check("the recommendation still states that no model was called",
      "no model was called" in (qz.get("rationale") or ""), str(qz.get("rationale"))[-120:])

# ---- 5c. ADVISORY ONLY: prove no authoritative figure moved, which is why D2 is low and not a
# correctness item. The recommendations are HELD out of the answer set, so the composite is
# withheld and the grade of record cannot have moved — asserted, not assumed.
check("both composites are WITHHELD pending a named human (nothing entered the answer set)",
      sg_zero.get("compositeHeld") is True and sg_undef.get("compositeHeld") is True,
      f"zero={sg_zero.get('compositeHeld')} undef={sg_undef.get('compositeHeld')}")
for lbl, rr, before in (("zero", ref_zero, grade_zero), ("undef", ref_undef, grade_undef)):
    after_ = must(*call("POST", f"/risk/api/risk/{rr}/rate", actor="analyst.user"), f"re-rate {lbl}")
    check(f"the {lbl} deal's authoritative grade is byte-identical after the advisory run",
          after_["finalGrade"] == before and source_of(after_) == "SCORECARD",
          f"{before} -> {after_.get('finalGrade')} ({source_of(after_)})")


print(f"\n== rating model of record e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
