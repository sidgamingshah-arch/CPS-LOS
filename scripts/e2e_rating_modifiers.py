#!/usr/bin/env python3
"""
Rating MODIFIERS — deterministic, policy-bounded, human-confirmed notch adjustments to the grade of
record (R10-A): parent / government / guarantee support uplift and the credit-policy notch up/down.

This is the sharpest governance surface in the platform: it is the only path besides a rating
override that may move the grade of record. The suite therefore asserts the whole safety argument,
not just the happy path:

  A. POLICY IS CONFIG, NOT CODE — the RATING_MODIFIER_POLICY master resolves per jurisdiction and
     per segment (the IN-RBI overlay beats the default line; a segment record applies on the default
     line), and every cap/threshold/notch the engine used is echoed back with its record key +
     version. No figure is defaulted in Java.
  B. A PROPOSED MODIFIER MOVES NOTHING — modelGrade, finalGrade, PD, LGD, EAD, modelScore and the
     confirmation flag are byte-identical after a propose.
  C. SoD — the human who proposed a modifier cannot confirm it (403 forbiddenAutonomy).
  D. ONLY THE CONFIRM MOVES THE GRADE — finalGrade becomes the computed grade, the PD is remapped
     through the RATING_PD_MAP pack (asserted against the pack's own value for the new grade), the
     confirmation gate re-opens, and modelGrade is BYTE-IDENTICAL before and after.
  E. THE POLICY CAP IS ENFORCED — a computed uplift larger than the policy's per-kind ceiling is
     granted only up to the ceiling, flagged capApplied with the reasons recorded in the row's
     deterministic inputs. An independent re-computation of the whole cap chain in this script
     (per-kind → cumulative → distance-from-model-grade → investment-grade boundary → ladder end)
     must agree exactly.
  F. THE PER-ACTOR NOTCH AUTHORITY CEILING STILL APPLIES — a 2-notch modifier cannot be confirmed by
     an ANALYST (notch limit 1 from the OVERRIDE_ROLE master) even though the policy allows the
     movement; a CREDIT_OFFICER (limit 2) can. A modifier is not a way around resolveNotchLimit.
  G. THE MOVEMENT IS RECOVERABLE — the append-only rating history (/rating/trail, which merges the
     ratings rows with the RATING_PROPOSED / RATING_OVERRIDDEN / RATING_CONFIRMED audit events)
     carries the movement with its named human and signed notch, and the modifier's own
     PROPOSED / CONFIRMED events are on the audit trail as HUMAN actions.
  H. NOTHING ELSE MOVES — the deal's capital (RWA / capital required / risk weight) and its pricing
     of record are byte-identical across the entire run, and every deal's model grade + model score
     are byte-identical from first scoring to the last assertion.

Counterparties / deals / financials POSTed here are illustrative inputs that drive the real engines;
the BEHAVIOUR asserted is real. Run standalone against the gateway.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The AAA..D master ladder, best → worst. Mirrors risk-service MasterScale.GRADES.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
# The worst grade that still counts as investment grade (MasterScale.isInvestmentGrade).
WORST_IG = "BBB"

JUR = "IN-RBI"
SEGMENT = "MID_CORPORATE"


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


# ------------------------------------------------------------ ladder helpers (canonical convention)
def idx(grade):
    return LADDER.index(grade)


def shift(grade, notches):
    """The grade `notches` away in the CANONICAL convention (positive = downgrade), clamped."""
    return LADDER[max(0, min(len(LADDER) - 1, idx(grade) + notches))]


def downgrade_notches(frm, to):
    """Canonical signed distance: positive when `to` is WORSE. Mirrors RatingModifierScale."""
    return idx(to) - idx(frm)


def is_ig(grade):
    return idx(grade) <= idx(WORST_IG)


# ------------------------------------------------------------------ 1. the policy in force
print("== 1. The RATING_MODIFIER_POLICY in force — config, not code ==")
st, polRbi = call("GET", f"/risk/api/rating-modifiers/policy/resolve?jurisdiction={JUR}&segment={SEGMENT}")
polRbi = must(st, polRbi, "policy IN-RBI")
check("policy resolves for IN-RBI / MID_CORPORATE with its master provenance",
      polRbi["masterType"] == "RATING_MODIFIER_POLICY" and polRbi["version"] >= 1,
      str({k: polRbi.get(k) for k in ("masterType", "recordKey", "jurisdiction", "version")}))
check("the IN-RBI regime OVERLAY wins over the default line",
      polRbi["jurisdiction"] == JUR and polRbi["recordKey"] == "default",
      str(polRbi.get("jurisdiction")))

st, polAe = call("GET", "/risk/api/rating-modifiers/policy/resolve?jurisdiction=AE-CBUAE&segment=" + SEGMENT)
polAe = must(st, polAe, "policy AE-CBUAE")
check("a jurisdiction with no overlay falls back to the default line (never another regime's overlay)",
      not polAe.get("jurisdiction") and polAe["recordKey"] == "default", str(polAe.get("jurisdiction")))

st, polSme = call("GET", "/risk/api/rating-modifiers/policy/resolve?segment=SME")
polSme = must(st, polSme, "policy SME")
check("a SEGMENT record applies on the default line (SME support is tighter than the platform default)",
      polSme["recordKey"] == "SME", str(polSme.get("recordKey")))

P = polRbi["payload"]
UPLIFT_CAPS = P.get("maxUpliftNotches", {})
DOWN_CAPS = P.get("maxDowngradeNotches", {})
TOTAL_UPLIFT = P.get("maxTotalUpliftNotches")
MODEL_DIST = P.get("maxTotalNotchesFromModelGrade")
ALLOW_CROSS = bool(P.get("allowCrossInvestmentGrade"))
check("policy carries a per-kind uplift ceiling for all four modifier kinds",
      all(k in UPLIFT_CAPS for k in
          ("PARENT_SUPPORT", "GOVERNMENT_SUPPORT", "GUARANTEE_SUPPORT", "CREDIT_POLICY")),
      str(UPLIFT_CAPS))
check("policy carries the coverage ladders + the credit-policy reason catalogue",
      bool(P.get("guaranteeSupport", {}).get("coverageThresholds"))
      and bool(P.get("governmentSupport", {}).get("coverageThresholds"))
      and bool(P.get("creditPolicy", {}).get("reasons")), json.dumps(P)[:400])

st, pdPack = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=RATING_PD_MAP")
pdPack = must(st, pdPack, "RATING_PD_MAP pack")
PD_BY_GRADE = pdPack["payload"]


def expected_granted(before, anchor, kind_cap, already_uplift, model_grade):
    """
    INDEPENDENT re-computation of the engine's cap chain for an UPLIFT, applied in the same order:
    per-kind cap → cumulative-uplift cap → distance-from-model-grade cap → investment-grade
    boundary → ladder-end saturation. Returns the canonical signed notch (negative = uplift).
    Written from the POLICY semantics, so it is a real second opinion on the engine's arithmetic.
    """
    requested = min(0, idx(anchor) - idx(before))
    g = min(-requested, max(0, kind_cap))
    if TOTAL_UPLIFT is not None:
        g = min(g, max(0, TOTAL_UPLIFT - abs(already_uplift)))
    if MODEL_DIST is not None:
        while g > 0 and abs(downgrade_notches(model_grade, shift(before, -g))) > MODEL_DIST:
            g -= 1
    if not ALLOW_CROSS and not is_ig(before):
        floor_idx = idx(WORST_IG) + 1        # the best grade an uplift may reach without crossing IG
        g = min(g, max(0, idx(before) - floor_idx))
    return downgrade_notches(before, shift(before, -g))


def uplift_headroom(before, model_grade, kind_cap):
    """How many notches of uplift the policy would allow at all (0 = no lawful uplift)."""
    return abs(expected_granted(before, "AAA", kind_cap, 0, model_grade))


# ------------------------------------------------------------------ fixtures
def line(v):
    return {"value": v, "sourceDocument": "mod.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def rated_deal(suffix, amount=40_000_000, segment=SEGMENT):
    """counterparty -> application -> spread -> confirm -> rate. Returns (ref, rating)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"MOD {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"MOD{suffix}",
        "jurisdiction": JUR, "segment": segment, "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.5, "secured": True}, actor="rm.user")
    ref = must(st, app, f"app {suffix}")["reference"]
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="analyst.user")
    st, rating = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    return ref, must(st, rating, f"rate {suffix}")


def group_structure(ref, group_ref):
    st, v = call("POST", f"/origination/api/applications/{ref}/structure", {
        "structureType": "GROUP", "groupReference": group_ref,
        "notes": "R10-A rating-modifier fixture"}, actor="rm.user")
    return must(st, v, f"structure {ref}")


def participant(ref, role, name, obligation, liability="JOINT_AND_SEVERAL", share=0.0, ext=None):
    st, p = call("POST", f"/origination/api/applications/{ref}/structure/participants", {
        "role": role, "name": name, "externalRef": ext, "sharePct": share,
        "obligationAmount": obligation, "liabilityType": liability}, actor="rm.user")
    return must(st, p, f"participant {role} on {ref}")


def rating_of(ref):
    st, r = call("GET", f"/risk/api/risk/{ref}/rating")
    return must(st, r, f"rating {ref}")


def board(ref):
    st, b = call("GET", f"/risk/api/rating-modifiers/{ref}")
    return must(st, b, f"modifier board {ref}")


def propose(ref, kind, actor, reason=None, parent=None, note=None):
    body = {"kind": kind}
    if reason:
        body["reasonCode"] = reason
    if parent:
        body["parentApplicationReference"] = parent
    if note:
        body["note"] = note
    return call("POST", f"/risk/api/rating-modifiers/{ref}/propose", body, actor=actor)


def snapshot(r):
    """The authoritative fields a modifier must not touch except through a confirm."""
    return (r["modelGrade"], r["finalGrade"], r["pd"], r["lgd"], r["ead"], r["modelScore"])


def make_room_for_uplift(ref, rating, kind_cap, label):
    """
    The policy forbids an uplift crossing investment grade, so a deal sitting exactly ON the boundary
    has no lawful uplift at all (and a deal already at AAA has nowhere to go). Where the scorecard
    left no room, move the GRADE OF RECORD one notch with a CRO override (notch authority 99) until
    the policy does leave room — a real, audited path — so these assertions exercise the uplift
    ladder itself rather than the boundary clamp. An override never touches modelGrade, which is
    exactly what the invariants below measure.
    """
    r = rating
    for _ in range(4):
        if uplift_headroom(r["finalGrade"], r["modelGrade"], kind_cap) > 0:
            return r
        target = "AA" if r["finalGrade"] == "AAA" else shift(r["finalGrade"], -1)
        if target == r["finalGrade"] or target == r["modelGrade"]:
            return r
        st, ov = call("POST", f"/risk/api/risk/{ref}/rating/override",
                      {"proposedGrade": target, "reasonCode": "GROUP_SUPPORT",
                       "note": "pre-position the grade of record for " + label}, actor="cro")
        r = must(st, ov, f"pre-position {ref} -> {target}")
    return r


print("== 2. Fixtures: rated deals, a group structure, guarantors and the parent anchor ==")
refA, ratA0 = rated_deal("A")
check("deal A rated with a model grade on the master ladder", ratA0["modelGrade"] in LADDER, str(ratA0))
check("deal A: finalGrade starts equal to modelGrade (nothing has moved it yet)",
      ratA0["finalGrade"] == ratA0["modelGrade"], f"{ratA0['modelGrade']} / {ratA0['finalGrade']}")
check("deal A: no modifier notches recorded on a fresh rating",
      not ratA0.get("modifierNotches"), str(ratA0.get("modifierNotches")))
ratA = make_room_for_uplift(refA, ratA0, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
group_structure(refA, "GRP-MOD-A")
eadA = ratA["ead"]
participant(refA, "PRIMARY_OBLIGOR", "MOD A Ltd", eadA, "JOINT_AND_SEVERAL", 100.0)
# A joint-and-several guarantee covering 95% of the exposure clears the top coverage threshold, so
# the POLICY CEILING (not the coverage) becomes the binding constraint — which is the point.
participant(refA, "GUARANTOR", "MOD A Holdings Ltd", eadA * 0.95, "JOINT_AND_SEVERAL", 0.0, "CP-GUAR-A")

# Capital + pricing of record, computed ONCE. Nothing on the modifier path may recompute or move
# them; the closing section re-reads both and demands byte-identical figures.
st, capA0 = call("POST", f"/risk/api/risk/{refA}/capital", actor="analyst.user")
capA0 = must(st, capA0, "capital A")
st, prcA0 = call("POST", f"/risk/api/risk/{refA}/pricing", actor="analyst.user")
prcA0 = must(st, prcA0, "pricing A")
check("deal A: capital + pricing of record computed (the closing-invariant baseline)",
      capA0["rwa"] > 0 and prcA0["recommendedRate"] > 0,
      f"rwa {capA0.get('rwa')} rate {prcA0.get('recommendedRate')}")

# The PARENT anchor: rated, lifted to the top of the ladder by the CRO (notch authority 99) and
# CONFIRMED by a different human — the policy demands a confirmed, at-least-BBB parent.
refB, ratB0 = rated_deal("B-PARENT")
if ratB0["finalGrade"] != "AAA":
    st, ovB = call("POST", f"/risk/api/risk/{refB}/rating/override",
                   {"proposedGrade": "AAA", "reasonCode": "GROUP_SUPPORT", "note": "parent anchor"},
                   actor="cro")
    must(st, ovB, "parent override")
# A deep override routes to CRO authority; credit.committee ranks alongside CRO and is not the maker.
st, cfB = call("POST", f"/risk/api/risk/{refB}/rating/confirm", actor="credit.committee")
cfB = must(st, cfB, "parent rating confirm")
check("parent deal B is AAA and CONFIRMED (the policy's minParentGrade + confirmed-parent gates)",
      cfB["finalGrade"] == "AAA" and cfB["confirmed"] is True, str(cfB))

print("== 3. A PROPOSED modifier moves NOTHING ==")
beforeA = rating_of(refA)
snapA = snapshot(beforeA)
st, modA = propose(refA, "GUARANTEE_SUPPORT", actor="analyst.user", note="J&S guarantee, 95% cover")
modA = must(st, modA, "propose guarantee A")
check("guarantee modifier persisted as PROPOSED", modA["status"] == "PROPOSED", str(modA.get("status")))
check("the proposed adjustment is an UPLIFT in the canonical convention (negative = upgrade)",
      modA["notchAdjustment"] < 0 and modA["direction"] == "UPGRADE",
      f"{modA.get('notchAdjustment')} {modA.get('direction')}")
check("the proposed row pins the policy record + version every figure came from",
      modA["policyMasterType"] == "RATING_MODIFIER_POLICY"
      and modA["policyRecordKey"] == polRbi["recordKey"]
      and modA["policyVersion"] == polRbi["version"], str(modA.get("policyVersion")))
check("gradeAfter is exactly gradeBefore shifted by the granted notch",
      modA["gradeAfter"] == shift(modA["gradeBefore"], modA["notchAdjustment"]),
      f"{modA.get('gradeBefore')} {modA.get('notchAdjustment')} -> {modA.get('gradeAfter')}")
check("the row records the model grade at propose time (the value the invariant is measured against)",
      modA["modelGradeAtPropose"] == snapA[0], f"{modA.get('modelGradeAtPropose')} vs {snapA[0]}")

afterProposeA = rating_of(refA)
check("PROPOSE MOVES NOTHING: modelGrade/finalGrade/PD/LGD/EAD/score byte-identical",
      snapshot(afterProposeA) == snapA, f"{snapA} vs {snapshot(afterProposeA)}")
check("PROPOSE MOVES NOTHING: the rating's confirmation state is untouched",
      afterProposeA["confirmed"] == beforeA["confirmed"], str(afterProposeA.get("confirmed")))
check("PROPOSE MOVES NOTHING: no modifier notches are recorded on the rating yet",
      not afterProposeA.get("modifierNotches"), str(afterProposeA.get("modifierNotches")))

st, queue = call("GET", "/risk/api/rating-modifiers/queue/pending")
queue = must(st, queue, "pending queue")
check("the proposed modifier is on the pending confirm queue",
      any(m["id"] == modA["id"] for m in queue), f"{len(queue)} pending")

print("== 4. The deterministic inputs and the policy cap are both recorded ==")
inputsA = modA.get("inputs") or {}
gs = inputsA.get("guaranteeSupport") or {}
check("inputs record the real guarantor participants read from origination-service",
      any(g.get("role") == "GUARANTOR" for g in (gs.get("guarantors") or [])), json.dumps(gs)[:300])
check("inputs record the weighted coverage ratio the notch was derived from",
      isinstance(gs.get("coverageRatio"), (int, float)) and gs["coverageRatio"] > 0.9,
      str(gs.get("coverageRatio")))
check("inputs record the liability-type weights the policy applied",
      bool(gs.get("liabilityWeights")), str(gs.get("liabilityWeights")))
capsA = inputsA.get("caps") or {}
gcap = UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0)
check("POLICY CAP ENFORCED: the granted uplift never exceeds the per-kind ceiling",
      abs(modA["notchAdjustment"]) <= gcap, f"granted {modA['notchAdjustment']} cap {gcap}")
check("capApplied flags exactly the case where the granted notch differs from the computed one",
      modA["capApplied"] == (modA["notchAdjustment"] != modA["requestedNotches"]),
      f"{modA.get('capApplied')} requested {modA.get('requestedNotches')} granted {modA.get('notchAdjustment')}")
if modA["capApplied"]:
    check("a capped modifier records WHY it was capped",
          bool(capsA.get("capReasons")), str(capsA.get("capReasons")))
check("the granted uplift equals an INDEPENDENT recomputation of the whole cap chain",
      modA["notchAdjustment"] == expected_granted(
          modA["gradeBefore"], shift(modA["gradeBefore"], modA["requestedNotches"]),
          gcap, 0, snapA[0]),
      f"granted {modA['notchAdjustment']} requested {modA['requestedNotches']} before {modA['gradeBefore']}")
check("the caps section echoes the policy ceilings that were evaluated",
      "maxUpliftNotches" in capsA and "allowCrossInvestmentGrade" in capsA, json.dumps(capsA)[:250])

print("== 5. A kind with no evidence is refused, never invented ==")
refE, ratE0 = rated_deal("E-GOVT")
ratE = make_room_for_uplift(refE, ratE0, UPLIFT_CAPS.get("GOVERNMENT_SUPPORT", 0), "government support")
group_structure(refE, "GRP-MOD-E")
st, r = propose(refE, "GOVERNMENT_SUPPORT", actor="analyst.user")
check("GOVERNMENT_SUPPORT with no sovereign guarantor and a non-public sector -> 409, nothing invented",
      st == 409, f"{st} {r}")
participant(refE, "GUARANTOR", "Government of India", ratE["ead"] * 0.80,
            "JOINT_AND_SEVERAL", 0.0, "SOV-IN")
st, modE = propose(refE, "GOVERNMENT_SUPPORT", actor="analyst.user")
modE = must(st, modE, "propose government support E")
gov = (modE.get("inputs") or {}).get("governmentSupport") or {}
check("a sovereign guarantor matching the policy's patterns is recognised and scored on its cover",
      len(gov.get("sovereignGuarantors") or []) == 1 and gov.get("coverageRatio", 0) > 0.75,
      json.dumps(gov)[:300])
check("the government uplift equals the independent recomputation of the cap chain",
      modE["notchAdjustment"] == expected_granted(
          modE["gradeBefore"], shift(modE["gradeBefore"], modE["requestedNotches"]),
          UPLIFT_CAPS.get("GOVERNMENT_SUPPORT", 0), 0, ratE0["modelGrade"]),
      f"granted {modE['notchAdjustment']} requested {modE['requestedNotches']}")
check("the government-support propose moved nothing on deal E",
      snapshot(rating_of(refE)) == snapshot(ratE), str(snapshot(rating_of(refE))))

print("== 6. SoD: the proposer cannot confirm their own modifier ==")
st, r = call("POST", f"/risk/api/rating-modifiers/{modA['id']}/confirm", {"note": "self"},
             actor="analyst.user")
check("self-confirm by the proposer -> 403 forbiddenAutonomy (maker != checker)", st == 403, f"{st} {r}")
stillA = rating_of(refA)
check("the blocked self-confirm moved nothing", snapshot(stillA) == snapA, str(snapshot(stillA)))

print("== 7. The confirm moves finalGrade + PD; modelGrade is byte-identical ==")
st, confA = call("POST", f"/risk/api/rating-modifiers/{modA['id']}/confirm",
                 {"note": "guarantee verified"}, actor="credit.officer")
confA = must(st, confA, "confirm guarantee A")
check("the modifier is CONFIRMED and carries BOTH named humans",
      confA["status"] == "CONFIRMED" and confA["proposedBy"] == "analyst.user"
      and confA["confirmedBy"] == "credit.officer", str(confA.get("status")))
movedA = rating_of(refA)
check("CONFIRM MOVES THE GRADE OF RECORD: finalGrade is the computed grade",
      movedA["finalGrade"] == modA["gradeAfter"], f"{movedA.get('finalGrade')} vs {modA['gradeAfter']}")
check("MODEL GRADE BYTE-IDENTICAL before and after the confirm",
      movedA["modelGrade"] == snapA[0], f"{snapA[0]} vs {movedA.get('modelGrade')}")
check("model score / LGD / EAD byte-identical after the confirm",
      (movedA["modelScore"], movedA["lgd"], movedA["ead"]) == (snapA[5], snapA[3], snapA[4]),
      f"{(snapA[5], snapA[3], snapA[4])} vs {(movedA['modelScore'], movedA['lgd'], movedA['ead'])}")
check("PD is remapped through the RATING_PD_MAP pack for the NEW grade (not recomputed ad hoc)",
      movedA["pd"] == PD_BY_GRADE.get(movedA["finalGrade"]),
      f"{movedA.get('pd')} vs pack {PD_BY_GRADE.get(movedA.get('finalGrade'))}")
check("PD actually moved (the uplift is a real figure change, not cosmetic)",
      movedA["pd"] != snapA[2], f"{snapA[2]} vs {movedA.get('pd')}")
check("the confirmation gate re-OPENED, exactly as an override re-opens it",
      movedA["confirmed"] is False, str(movedA.get("confirmed")))
check("the rating records the cumulative modifier notches applied",
      movedA.get("modifierNotches") == modA["notchAdjustment"],
      f"{movedA.get('modifierNotches')} vs {modA['notchAdjustment']}")
check("the confirmed row records the PD it produced",
      confA.get("pdAfter") == movedA["pd"], f"{confA.get('pdAfter')} vs {movedA['pd']}")
st, r = call("POST", f"/risk/api/rating-modifiers/{modA['id']}/confirm", {"note": "again"},
             actor="credit.committee")
check("a CONFIRMED modifier cannot be confirmed twice -> 409", st == 409, f"{st} {r}")

print("== 8. Parent support anchors on the parent's grade of record, capped by policy ==")
refC, ratC0 = rated_deal("C-PARENT-CAP")
pcap = UPLIFT_CAPS.get("PARENT_SUPPORT", 0)
ratC = make_room_for_uplift(refC, ratC0, pcap, "parent support")
group_structure(refC, "GRP-MOD-C")
participant(refC, "PRIMARY_OBLIGOR", "MOD C Ltd", ratC["ead"], "JOINT_AND_SEVERAL", 100.0)
participant(refC, "GROUP_MEMBER", "MOD B-PARENT Ltd", 0.0, "SEVERAL", 0.0, "CP-PARENT-B")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user")
check("PARENT_SUPPORT without a parent reference -> 400 (it must anchor on a real parent rating)",
      st == 400, f"{st} {r}")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user", parent=refC)
check("a deal cannot be its own parent -> 400", st == 400, f"{st} {r}")
st, modC = propose(refC, "PARENT_SUPPORT", actor="analyst.user", parent=refB, note="AAA parent")
modC = must(st, modC, "propose parent support C")
pin = (modC.get("inputs") or {}).get("parent") or {}
psec = (modC.get("inputs") or {}).get("parentSupport") or {}
check("inputs record the parent's authoritative grade + confirmation state (read, never recomputed)",
      pin.get("finalGrade") == "AAA" and pin.get("ratingConfirmed") is True, json.dumps(pin)[:250])
check("inputs record the GROUP_GRADE-vocabulary method the anchor was derived with",
      psec.get("method") in ("PARENT_ANCHORED", "WORST_OF", "EXPOSURE_WEIGHTED_NOTCH"),
      str(psec.get("method")))
check("inputs record the group structure the policy required",
      psec.get("structureType") == "GROUP" and psec.get("groupReference") == "GRP-MOD-C",
      json.dumps(psec)[:250])
check("POLICY CAP ENFORCED on parent support: granted <= the per-kind ceiling",
      abs(modC["notchAdjustment"]) <= pcap, f"granted {modC['notchAdjustment']} cap {pcap}")
check("parent-support uplift equals the independent recomputation of the cap chain",
      modC["notchAdjustment"] == expected_granted(
          ratC["finalGrade"], psec.get("anchorGrade", "AAA"), pcap, 0, ratC0["modelGrade"]),
      f"granted {modC['notchAdjustment']} anchor {psec.get('anchorGrade')} before {ratC['finalGrade']}")
check("the computed (uncapped) uplift was at least as large as the granted one",
      abs(modC["requestedNotches"]) >= abs(modC["notchAdjustment"]),
      f"requested {modC['requestedNotches']} granted {modC['notchAdjustment']}")
check("parent-support propose moved nothing on deal C",
      snapshot(rating_of(refC)) == snapshot(ratC), str(snapshot(rating_of(refC))))

print("== 9. The per-actor notch-authority ceiling still applies to a modifier ==")
# A 2-notch CREDIT_POLICY downgrade: its magnitude comes from the policy catalogue, so it is
# independent of whatever grade the deal scored. ANALYST notch authority is 1 (OVERRIDE_ROLE master).
refF, ratF0 = rated_deal("F-AUTHORITY")
two_notch = [x for x in P["creditPolicy"]["reasons"]
             if x.get("direction") == "DOWNGRADE" and int(x.get("notches", 0)) == 2]
check("the policy catalogue offers a 2-notch credit-policy downgrade to test the ceiling with",
      bool(two_notch), str(P["creditPolicy"]["reasons"]))
check("deal F scored far enough from the bottom of the ladder for a 2-notch downgrade to be real",
      idx(ratF0["finalGrade"]) <= len(LADDER) - 3, ratF0["finalGrade"])
check("a 2-notch downgrade is within the policy's own downgrade ceiling",
      DOWN_CAPS.get("CREDIT_POLICY", 0) >= 2, str(DOWN_CAPS))
reason2 = two_notch[0]["code"] if two_notch else "GROUP_CONTAGION"
st, modF = propose(refF, "CREDIT_POLICY", actor="rm.user", reason=reason2, note="policy overlay")
modF = must(st, modF, "propose credit-policy downgrade F")
check("the credit-policy notch is a DOWNGRADE of the POLICY's magnitude (never the caller's)",
      modF["notchAdjustment"] == 2 and modF["direction"] == "DOWNGRADE",
      f"{modF.get('notchAdjustment')} {modF.get('direction')}")
check("the credit-policy row records the catalogued reason code",
      modF.get("reasonCode") == reason2, str(modF.get("reasonCode")))
st, r = call("POST", f"/risk/api/rating-modifiers/{modF['id']}/confirm", {"note": "analyst"},
             actor="analyst.user")
check("NO AUTHORITY BYPASS: an ANALYST (notch limit 1) cannot confirm a 2-notch modifier -> 403",
      st == 403, f"{st} {r}")
check("the 403 names the notch-authority ceiling, not a generic validation failure",
      "notch" in json.dumps(r).lower(), json.dumps(r)[:220])
blockedF = rating_of(refF)
check("the blocked confirm moved nothing", snapshot(blockedF) == snapshot(ratF0), str(snapshot(blockedF)))
st, confF = call("POST", f"/risk/api/rating-modifiers/{modF['id']}/confirm", {"note": "credit officer"},
                 actor="credit.officer")
confF = must(st, confF, "confirm credit-policy downgrade F")
movedF = rating_of(refF)
check("a CREDIT_OFFICER (notch limit 2) can confirm the same 2-notch modifier",
      confF["status"] == "CONFIRMED" and movedF["finalGrade"] == shift(ratF0["finalGrade"], 2),
      f"{movedF.get('finalGrade')} expected {shift(ratF0['finalGrade'], 2)}")
check("the downgrade left modelGrade byte-identical",
      movedF["modelGrade"] == ratF0["modelGrade"], f"{ratF0['modelGrade']} vs {movedF.get('modelGrade')}")
check("the downgrade remapped PD through the pack for the worse grade",
      movedF["pd"] == PD_BY_GRADE.get(movedF["finalGrade"]) and movedF["pd"] > ratF0["pd"],
      f"{movedF.get('pd')} vs pack {PD_BY_GRADE.get(movedF.get('finalGrade'))}")

print("== 10. The movement is on the append-only rating history ==")
st, trail = call("GET", f"/risk/api/risk/{refA}/rating/trail")
trail = must(st, trail, "rating trail A")
entries = trail.get("entries") or []
moves = [e for e in entries if e.get("event") == "OVERRIDDEN" and e.get("toGrade") == movedA["finalGrade"]]
check("RATING HISTORY: the trail carries the modifier-driven grade movement",
      bool(moves), json.dumps([e.get("event") for e in entries]))
if moves:
    m = moves[-1]
    check("the history row names the accountable HUMAN who confirmed the movement",
          m.get("actor") == "credit.officer" and m.get("actorType") == "HUMAN",
          f"{m.get('actor')}/{m.get('actorType')}")
    check("the history row carries a non-zero signed notch movement",
          isinstance(m.get("notches"), int) and m["notches"] != 0, str(m.get("notches")))
    check("the history row's fromGrade is the untouched model grade",
          m.get("fromGrade") == snapA[0], f"{m.get('fromGrade')} vs {snapA[0]}")
check("the trail snapshot shows the moved grade of record beside the unchanged model grade",
      trail.get("finalGrade") == movedA["finalGrade"] and trail.get("modelGrade") == snapA[0],
      f"{trail.get('modelGrade')} / {trail.get('finalGrade')}")

st, events = call("GET", f"/risk/api/audit/subject?type=Application&id={refA}")
events = must(st, events, "audit subject A")
types = [e["eventType"] for e in events]
check("the audit trail carries RATING_MODIFIER_PROPOSED and RATING_MODIFIER_CONFIRMED",
      "RATING_MODIFIER_PROPOSED" in types and "RATING_MODIFIER_CONFIRMED" in types,
      str(sorted(set(types))))
propEvt = next((e for e in events if e["eventType"] == "RATING_MODIFIER_PROPOSED"), None)
confEvt = next((e for e in events if e["eventType"] == "RATING_MODIFIER_CONFIRMED"), None)
check("both modifier events are stamped to NAMED HUMANS (never AI, never SYSTEM)",
      bool(propEvt) and bool(confEvt)
      and propEvt["actorType"] == "HUMAN" and confEvt["actorType"] == "HUMAN"
      and propEvt["actor"] == "analyst.user" and confEvt["actor"] == "credit.officer",
      f"{propEvt and propEvt['actor']}/{confEvt and confEvt['actor']}")
check("the propose event says on the record that it applied nothing",
      bool((propEvt or {}).get("detail", {}).get("appliesNothingYet")),
      json.dumps((propEvt or {}).get("detail", {}))[:250])
check("the confirm event asserts the model grade was left alone",
      bool((confEvt or {}).get("detail", {}).get("modelGradeUnchanged")),
      json.dumps((confEvt or {}).get("detail", {}))[:250])

print("== 11. Reject moves nothing; a stale proposal is refused ==")
refD, ratD0 = rated_deal("D-REJECT")
ratD = make_room_for_uplift(refD, ratD0, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
group_structure(refD, "GRP-MOD-D")
participant(refD, "GUARANTOR", "MOD D Holdings Ltd", ratD["ead"] * 0.95, "JOINT_AND_SEVERAL", 0.0)
st, modD = propose(refD, "GUARANTEE_SUPPORT", actor="analyst.user")
modD = must(st, modD, "propose guarantee D")
st, rejD = call("POST", f"/risk/api/rating-modifiers/{modD['id']}/reject", {"note": "cover unverified"},
                actor="credit.officer")
rejD = must(st, rejD, "reject D")
check("a rejected modifier records the rejecting human",
      rejD["status"] == "REJECTED" and rejD["rejectedBy"] == "credit.officer", str(rejD.get("status")))
check("REJECT MOVES NOTHING: the whole authoritative snapshot is byte-identical",
      snapshot(rating_of(refD)) == snapshot(ratD), str(snapshot(rating_of(refD))))
st, r = call("POST", f"/risk/api/rating-modifiers/{modD['id']}/confirm", None, actor="credit.committee")
check("a REJECTED modifier cannot be confirmed -> 409", st == 409, f"{st} {r}")

st, modD2 = propose(refD, "GUARANTEE_SUPPORT", actor="analyst.user")
modD2 = must(st, modD2, "re-propose guarantee D")
st, reRated = call("POST", f"/risk/api/risk/{refD}/rate", actor="analyst.user")
must(st, reRated, "re-rate D")
st, r = call("POST", f"/risk/api/rating-modifiers/{modD2['id']}/confirm", None, actor="credit.officer")
check("a modifier proposed against a SUPERSEDED rating row is refused -> 409 (re-propose)",
      st == 409, f"{st} {r}")
staleD = rating_of(refD)
check("the refused stale confirm left the freshly scored rating untouched",
      staleD["finalGrade"] == staleD["modelGrade"] and not staleD.get("modifierNotches"),
      f"{staleD.get('modelGrade')} / {staleD.get('finalGrade')}")

print("== 12. An unknown kind / an uncatalogued reason code is rejected outright ==")
st, r = propose(refA, "VIBES_SUPPORT", actor="analyst.user")
check("an unknown modifier kind -> 400", st == 400, f"{st} {r}")
st, r = propose(refA, "CREDIT_POLICY", actor="analyst.user", reason="MADE_UP_REASON")
check("a reason code outside the policy catalogue -> 400 naming the offending code",
      st == 400 and "MADE_UP_REASON" in json.dumps(r), f"{st} {r}")

print("== 13. CLOSING INVARIANTS — nothing else in the deal moved ==")
st, sumA = call("GET", f"/risk/api/risk/{refA}")
sumA = must(st, sumA, "risk summary A")
capA1, prcA1 = sumA["capital"], sumA["pricing"]
check("capital RWA byte-identical across the whole modifier run",
      capA1["rwa"] == capA0["rwa"], f"{capA0['rwa']} vs {capA1.get('rwa')}")
check("capital required byte-identical across the whole modifier run",
      capA1["capitalRequired"] == capA0["capitalRequired"],
      f"{capA0['capitalRequired']} vs {capA1.get('capitalRequired')}")
check("applied risk weight + exposure class byte-identical",
      capA1["appliedRiskWeight"] == capA0["appliedRiskWeight"]
      and capA1["exposureClass"] == capA0["exposureClass"],
      f"{capA0['appliedRiskWeight']}/{capA0['exposureClass']}")
check("pricing of record byte-identical (recommended rate)",
      prcA1["recommendedRate"] == prcA0["recommendedRate"],
      f"{prcA0['recommendedRate']} vs {prcA1.get('recommendedRate')}")
check("pricing of record byte-identical (RAROC vs hurdle)",
      prcA1["raroc"] == prcA0["raroc"] and prcA1["hurdleRaroc"] == prcA0["hurdleRaroc"],
      f"{prcA0['raroc']}/{prcA0['hurdleRaroc']} vs {prcA1.get('raroc')}/{prcA1.get('hurdleRaroc')}")
for ref, base in ((refA, ratA0), (refC, ratC0), (refE, ratE0), (refF, ratF0)):
    now = rating_of(ref)
    check(f"model grade for {ref} byte-identical from first scoring to the end of the run",
          now["modelGrade"] == base["modelGrade"], f"{base['modelGrade']} vs {now.get('modelGrade')}")
    check(f"model score for {ref} byte-identical from first scoring to the end of the run",
          now["modelScore"] == base["modelScore"], f"{base['modelScore']} vs {now.get('modelScore')}")

boardA = board(refA)
check("the board reports the moved grade of record beside the untouched model grade",
      boardA["rating"]["finalGrade"] == movedA["finalGrade"]
      and boardA["rating"]["modelGrade"] == snapA[0], json.dumps(boardA["rating"]))
check("the board echoes the policy provenance the screen shows",
      boardA["policy"]["recordKey"] == polRbi["recordKey"]
      and boardA["policy"]["version"] == polRbi["version"], json.dumps(boardA["policy"])[:200])

print(f"\n== rating-modifiers e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
