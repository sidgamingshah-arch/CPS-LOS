#!/usr/bin/env python3
"""
RATING MODIFIERS — deterministic, policy-bounded, HUMAN-CONFIRMED notch adjustments to the grade of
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
  C. SoD — the human who proposed a modifier cannot confirm it (403 forbiddenAutonomy), and the
     human who CONFIRMED the movement then cannot sign off the rating either (Rating.gradeMovedBy).
  D. ONLY THE CONFIRM MOVES THE GRADE — finalGrade becomes the computed grade, the PD is remapped
     through the RATING_PD_MAP pack (asserted against the pack's own value for the new grade), the
     confirmation gate re-opens, and modelGrade is BYTE-IDENTICAL before and after.
  E. THE POLICY CAP IS ENFORCED — a computed uplift larger than the policy's per-kind ceiling is
     granted only up to the ceiling, flagged capApplied with the reasons recorded in the row's
     deterministic inputs. An INDEPENDENT re-computation of the whole cap chain in this script
     (per-kind -> cumulative -> distance-from-model-grade -> investment-grade boundary -> ladder
     end) must agree exactly.
  F. THE PER-ACTOR NOTCH AUTHORITY CEILING STILL APPLIES — a 2-notch modifier cannot be confirmed by
     an ANALYST (notch limit 1 from the OVERRIDE_ROLE master) even though the policy allows the
     movement; a CREDIT_OFFICER (limit 2) can. A modifier is not a way around resolveNotchLimit, and
     the ceiling is asked in the SAME unit an override asks it in — the deviation of the grade of
     record FROM THE MODEL GRADE, not the size of one step.
  G. ONE ENHANCEMENT, ONE UPLIFT — a participant banked by a CONFIRMED modifier is excluded from
     every later one, ACROSS kinds: a single sovereign guarantee cannot pay for a government uplift
     and a commercial-guarantee uplift at the same time.
  H. AN OVERRIDE SUPERSEDES — an override sets the grade of record absolutely, so the modifiers it
     subsumes go SUPERSEDED (with the reason recorded) and the cumulative counter is cleared. No row
     is ever deleted.
  I. THE MOVEMENT IS RECOVERABLE — the append-only rating history (/rating/trail, backed by the
     rating_history table) carries the movement with its named human and signed notch, and the
     modifier's own PROPOSED / CONFIRMED events are on the audit trail as HUMAN actions.
  J. NOTHING ELSE MOVES — the deal's capital (RWA / capital required / risk weight / exposure class)
     and its pricing of record are byte-identical across the entire run, and every deal's model
     grade + model score are byte-identical from first scoring to the last assertion.

Counterparties / deals / financials POSTed here are illustrative inputs that drive the real engines;
the BEHAVIOUR asserted is real. Run standalone against the gateway (bash scripts/run-all.sh).
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The AAA..D master ladder, best -> worst. Mirrors risk-service MasterScale.GRADES.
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
    """Canonical signed distance: positive when `to` is WORSE. Mirrors MasterScale.downgradeNotches."""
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
check("the SME record really is tighter than the platform default (config, not code, decides)",
      (polSme["payload"].get("maxTotalUpliftNotches") or 0)
      <= (polAe["payload"].get("maxTotalUpliftNotches") or 0),
      f"SME {polSme['payload'].get('maxTotalUpliftNotches')} vs default {polAe['payload'].get('maxTotalUpliftNotches')}")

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


def pinned_pd_checks(tag, moved):
    """Step 3b (risk half): a movement remaps PD through the rating's PINNED RATING_PD_MAP. In this
    suite no pack is activated, so the pinned pack IS the active one -- the figures are unchanged; the
    check proves the pin is what the remap read. Skipped (NOTE) on a build without the pins."""
    if "pdPackId" not in moved:
        print(f"  NOTE  {tag}: the rating exposes no calibration pins (pre-3b risk-service)")
        return
    st_p, pinned = call("GET", f"/config/api/rulepacks/{moved.get('pdPackId')}")
    pinned = pinned if st_p == 200 and isinstance(pinned, dict) else {}
    check(f"{tag}: the moved rating keeps its PD pin, and the pinned pack is the active one in this suite",
          st_p == 200 and moved.get("pdPackId") == pdPack["id"] and moved.get("pdPackVersion") == pinned.get("version"),
          f"{st_p} pin {moved.get('pdPackId')} v{moved.get('pdPackVersion')} vs active {pdPack['id']}")
    check(f"{tag}: PD == the PINNED pack's PD for the new grade",
          st_p == 200 and moved["pd"] == (pinned.get("payload") or {}).get(moved["finalGrade"]),
          f"{moved.get('pd')} vs pinned {(pinned.get('payload') or {}).get(moved.get('finalGrade'))}")


def expected_granted(before, anchor, kind_cap, already_uplift, model_grade):
    """
    INDEPENDENT re-computation of the engine's cap chain for an UPLIFT, applied in the same order:
    per-kind cap -> cumulative-uplift cap -> distance-from-model-grade cap -> investment-grade
    boundary -> ladder-end saturation. Returns the canonical signed notch (negative = uplift).
    Written from the POLICY semantics, so it is a real second opinion on the engine's arithmetic.
    """
    requested = min(0, idx(anchor) - idx(before))
    g = min(-requested, max(0, kind_cap))
    if TOTAL_UPLIFT is not None:
        g = min(g, max(0, TOTAL_UPLIFT - abs(already_uplift)))
    if MODEL_DIST is not None:
        current = abs(downgrade_notches(model_grade, before))
        while g > 0:
            nxt = abs(downgrade_notches(model_grade, shift(before, -g)))
            # The engine only clamps a movement that BOTH breaches the cap AND worsens the
            # divergence — a move back toward the model grade is never blocked by a cap that
            # already stands breached.
            if nxt > MODEL_DIST and nxt > current:
                g -= 1
            else:
                break
    if not ALLOW_CROSS and not is_ig(before):
        floor_idx = idx(WORST_IG) + 1        # the best grade an uplift may reach without crossing IG
        g = min(g, max(0, idx(before) - floor_idx))
    return downgrade_notches(before, shift(before, -g))


def uplift_headroom(before, model_grade, kind_cap):
    """How many notches of uplift the policy would allow at all (0 = no lawful uplift)."""
    return abs(expected_granted(before, "AAA", kind_cap, 0, model_grade))


# ------------------------------------------------------------------ fixtures
# THE SPREAD PAYLOAD IS THE VERIFIED COOKBOOK SHAPE. Every figure is a provenanced CELL under a
# canonical taxonomy key, and `currency` is MANDATORY per period: origination refuses to mix
# currencies silently and 400s a period with no currency before spreading anything.
def _cell(v):
    return {"value": v, "sourceDocument": "audited_financials.pdf",
            "sourcePage": "P12", "coordinates": "tbl1", "confidence": 0.97}


def _period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _cell(rev), "COGS": _cell(cogs), "OPERATING_EXPENSES": _cell(opex),
        "DEPRECIATION": _cell(dep), "INTEREST_EXPENSE": _cell(intexp), "TAX": _cell(tax),
        "TOTAL_ASSETS": _cell(ta), "CURRENT_ASSETS": _cell(ca), "CASH": _cell(cash),
        "CURRENT_LIABILITIES": _cell(cl), "SHORT_TERM_DEBT": _cell(std),
        "LONG_TERM_DEBT": _cell(ltd), "CURRENT_PORTION_LTD": _cell(cpltd),
        "NET_WORTH": _cell(nw), "CFO": _cell(cfo)}}


SPREAD = {"periods": [
    _period("FY2025", 5.4e9, 3.4e9, 0.95e9, 0.21e9, 0.18e9, 0.13e9,
            6.4e9, 2.7e9, 0.5e9, 1.5e9, 0.5e9, 1.9e9, 0.2e9, 2.8e9, 0.95e9),
    _period("FY2024", 5.0e9, 3.2e9, 0.90e9, 0.20e9, 0.19e9, 0.11e9,
            6.0e9, 2.5e9, 0.42e9, 1.5e9, 0.5e9, 2.0e9, 0.2e9, 2.5e9, 0.88e9)]}


def rated_deal(suffix, amount=40_000_000, segment=SEGMENT):
    """counterparty -> application -> spread -> confirm -> rate. Returns (ref, rating)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"MOD {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"RMOD{suffix}",
        "jurisdiction": JUR, "segment": segment, "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount, "secured": True}, actor="rm.user")
    ref = must(st, app, f"app {suffix}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"),
         f"spread {suffix}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"spread confirm {suffix}")
    # Rating is BLOCKED (409) before the spread is analyst-confirmed — confirm first or rate fails.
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
        # DOWN one notch (canonical convention: positive = downgrade), so the support uplift below
        # moves the grade of record back TOWARDS the model rather than further away from it.
        target = shift(r["finalGrade"], 1)
        # overrideRating refuses a proposed grade equal to the model grade, and `shift` saturates at
        # D — either would make the override a 400 rather than a pre-position.
        if target == r["finalGrade"] or target == r["modelGrade"]:
            return r
        st, ov = call("POST", f"/risk/api/risk/{ref}/rating/override",
                      {"proposedGrade": target, "reasonCode": "SECTOR_OUTLOOK",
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
check("deal A: no human has moved the grade of record yet (gradeMovedBy unset)",
      not ratA0.get("gradeMovedBy"), str(ratA0.get("gradeMovedBy")))
ratA = make_room_for_uplift(refA, ratA0, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
group_structure(refA, "GRP-MOD-A")
eadA = ratA["ead"]
participant(refA, "PRIMARY_OBLIGOR", "MOD A Ltd", eadA, "JOINT_AND_SEVERAL", 100.0)
# A joint-and-several guarantee covering 95% of the exposure clears the top coverage threshold, so
# the POLICY CEILING (not the coverage) becomes the binding constraint — which is the point.
participant(refA, "GUARANTOR", "MOD A Holdings Ltd", eadA * 0.95, "JOINT_AND_SEVERAL", 0.0, "CP-GUAR-A")

# Capital + pricing of record, computed ONCE. Nothing on the modifier path may recompute or move
# them; the closing section re-reads both and demands byte-identical figures.
st, capA0 = call("POST", f"/risk/api/risk/{refA}/capital", actor="credit.ops")
capA0 = must(st, capA0, "capital A")
st, prcA0 = call("POST", f"/risk/api/risk/{refA}/pricing", actor="rm.user")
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
check("the row BANKS the guarantor it took credit for (one enhancement, one uplift)",
      "CP-GUAR-A" in (modA.get("creditedParties") or []), str(modA.get("creditedParties")))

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
check("inputs pin the policy record + version, so the movement is reproducible after the fact",
      (inputsA.get("policy") or {}).get("recordKey") == polRbi["recordKey"]
      and (inputsA.get("policy") or {}).get("version") == polRbi["version"],
      json.dumps(inputsA.get("policy"))[:200])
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
st, r = propose(refE, "GUARANTEE_SUPPORT", actor="analyst.user")
check("a deal with NO captured structure cannot claim a guarantee uplift -> 409", st == 409, f"{st} {r}")
group_structure(refE, "GRP-MOD-E")
st, r = propose(refE, "GOVERNMENT_SUPPORT", actor="analyst.user")
check("GOVERNMENT_SUPPORT with no sovereign guarantor and a non-public sector -> 409, nothing invented",
      st == 409, f"{st} {r}")

# A COMMERCIAL guarantor whose trading name merely CONTAINS a sovereign-ish word is not a sovereign.
# Sovereign recognition is a token-anchored match against the policy's multi-word phrases, so a
# private company can never earn a government uplift off its brand name.
decoy = participant(refE, "GUARANTOR", "Sovereign Steel Pvt Ltd", ratE["ead"] * 0.95,
                    "JOINT_AND_SEVERAL", 0.0, "CP-SOVSTEEL")
st, r = propose(refE, "GOVERNMENT_SUPPORT", actor="analyst.user")
check("a commercial guarantor named 'Sovereign Steel Pvt Ltd' earns NO government uplift -> 409",
      st == 409, f"{st} {r}")
st, decoyMod = propose(refE, "GUARANTEE_SUPPORT", actor="analyst.user")
check("...but it IS a perfectly good COMMERCIAL guarantee (the participant data is not the problem)",
      st == 200 and decoyMod["kind"] == "GUARANTEE_SUPPORT", f"{st} {decoyMod}")
if st == 200:
    must(*call("POST", f"/risk/api/rating-modifiers/{decoyMod['id']}/reject",
               {"note": "fixture: withdraw the decoy proposal"}, actor="credit.officer"), "reject decoy")
must(*call("DELETE", f"/origination/api/applications/structure/participants/{decoy['id']}",
           actor="rm.user"), "remove decoy guarantor")

participant(refE, "GUARANTOR", "Government of India", ratE["ead"] * 0.80,
            "JOINT_AND_SEVERAL", 0.0, "SOV-IN")
st, modE = propose(refE, "GOVERNMENT_SUPPORT", actor="analyst.user")
modE = must(st, modE, "propose government support E")
gov = (modE.get("inputs") or {}).get("governmentSupport") or {}
check("a sovereign guarantor matching the policy's patterns is recognised and scored on its cover",
      len(gov.get("sovereignGuarantors") or []) == 1 and gov.get("coverageRatio", 0) > 0.75,
      json.dumps(gov)[:300])
check("the row records WHICH policy pattern recognised the sovereign (evidence, not just a verdict)",
      (gov.get("matchedSovereignPatterns") or {}).get("SOV-IN") in (gov.get("sovereignPatterns") or []),
      json.dumps(gov.get("matchedSovereignPatterns"))[:200])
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
check("the 403 says WHY (the human who confirms must differ from the one who proposed)",
      "maker != checker" in json.dumps(r), json.dumps(r)[:220])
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
pinned_pd_checks("modifier confirm (A)", movedA)
check("PD actually moved (the uplift is a real figure change, not cosmetic)",
      movedA["pd"] != snapA[2], f"{snapA[2]} vs {movedA.get('pd')}")
check("the confirmation gate re-OPENED, exactly as an override re-opens it",
      movedA["confirmed"] is False, str(movedA.get("confirmed")))
check("the rating records the cumulative modifier notches applied",
      movedA.get("modifierNotches") == modA["notchAdjustment"],
      f"{movedA.get('modifierNotches')} vs {modA['notchAdjustment']}")
check("A MODIFIER IS NOT AN OVERRIDE: no override metadata was stamped by the movement",
      movedA["overridden"] == beforeA["overridden"]
      and movedA["overrideNotches"] == beforeA["overrideNotches"],
      f"{beforeA['overridden']}/{beforeA['overrideNotches']} vs {movedA['overridden']}/{movedA['overrideNotches']}")
check("the rating names the human who last moved the grade of record by ANY path",
      movedA.get("gradeMovedBy") == "credit.officer", str(movedA.get("gradeMovedBy")))
check("the confirmed row records the PD it produced",
      confA.get("pdAfter") == movedA["pd"], f"{confA.get('pdAfter')} vs {movedA['pd']}")
st, r = call("POST", f"/risk/api/rating-modifiers/{modA['id']}/confirm", {"note": "again"},
             actor="credit.committee")
check("a CONFIRMED modifier cannot be confirmed twice -> 409", st == 409, f"{st} {r}")

print("== 7b. SoD on the rating gate: the human who moved the grade cannot sign it off ==")
st, r = call("POST", f"/risk/api/risk/{refA}/rating/confirm", actor="credit.officer")
check("the human who CONFIRMED the modifier cannot then confirm the rating -> 403", st == 403, f"{st} {r}")
check("that 403 is a maker-checker refusal, not an authority-rank one",
      "maker must differ from checker" in json.dumps(r), json.dumps(r)[:250])
st, cfA = call("POST", f"/risk/api/risk/{refA}/rating/confirm", actor="credit.committee")
cfA = must(st, cfA, "rating confirm A by a third human")
check("a DIFFERENT authorised human can confirm the moved grade of record",
      cfA["confirmed"] is True and cfA["confirmedBy"] == "credit.committee", str(cfA.get("confirmedBy")))
check("the rating confirm moved no figure of its own",
      (cfA["modelGrade"], cfA["finalGrade"], cfA["pd"]) == (snapA[0], movedA["finalGrade"], movedA["pd"]),
      f"{(cfA['modelGrade'], cfA['finalGrade'], cfA['pd'])}")

print("== 8. ONE ENHANCEMENT, ONE UPLIFT — a banked guarantee cannot pay twice ==")
st, r = propose(refA, "GUARANTEE_SUPPORT", actor="analyst.user")
check("a second guarantee uplift on the SAME banked guarantor -> 409 (no double-count)",
      st == 409, f"{st} {r}")
check("the refusal names the banking rule rather than a generic validation failure",
      "un-banked" in json.dumps(r), json.dumps(r)[:250])
check("the refused re-propose moved nothing",
      snapshot(rating_of(refA)) == (snapA[0], movedA["finalGrade"], movedA["pd"],
                                    snapA[3], snapA[4], snapA[5]),
      str(snapshot(rating_of(refA))))
# ACROSS KINDS: confirm deal E's GOVERNMENT uplift, then a commercial-guarantee uplift on the very
# same sovereign guarantor must be refused — one guarantee, one uplift, whatever the kind.
st, confE = call("POST", f"/risk/api/rating-modifiers/{modE['id']}/confirm",
                 {"note": "sovereign guarantee verified"}, actor="credit.committee")
confE = must(st, confE, "confirm government support E")
check("the confirmed government modifier banked the sovereign guarantor",
      "SOV-IN" in (confE.get("creditedParties") or []), str(confE.get("creditedParties")))
st, r = propose(refE, "GUARANTEE_SUPPORT", actor="analyst.user")
check("the same guarantee cannot ALSO pay for a commercial-guarantee uplift -> 409",
      st == 409, f"{st} {r}")

print("== 9. Parent support anchors on the parent's grade of record, capped by policy ==")
refC, ratC0 = rated_deal("C-PARENT-CAP")
pcap = UPLIFT_CAPS.get("PARENT_SUPPORT", 0)
ratC = make_room_for_uplift(refC, ratC0, pcap, "parent support")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user", parent=refB)
check("PARENT_SUPPORT is refused while the policy's required group structure is absent -> 409",
      st == 409, f"{st} {r}")
group_structure(refC, "GRP-MOD-C")
participant(refC, "PRIMARY_OBLIGOR", "MOD C Ltd", ratC["ead"], "JOINT_AND_SEVERAL", 100.0)
participant(refC, "GROUP_MEMBER", "MOD B-PARENT Ltd", 0.0, "SEVERAL", 0.0, "CP-PARENT-B")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user")
check("PARENT_SUPPORT without a parent reference -> 400 (it must anchor on a real parent rating)",
      st == 400, f"{st} {r}")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user", parent=refC)
check("a deal cannot be its own parent -> 400", st == 400, f"{st} {r}")
st, r = propose(refC, "PARENT_SUPPORT", actor="analyst.user", parent="APP-NO-SUCH-DEAL")
check("an unrated parent cannot anchor an uplift -> 409", st == 409, f"{st} {r}")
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
check("a parent lends its own standing, not a bankable participant obligation (nothing credited)",
      not (modC.get("creditedParties") or []), str(modC.get("creditedParties")))
check("parent-support propose moved nothing on deal C",
      snapshot(rating_of(refC)) == snapshot(ratC), str(snapshot(rating_of(refC))))

print("== 10. The per-actor notch-authority ceiling still applies to a modifier ==")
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
      "notch" in json.dumps(r).lower(), json.dumps(r)[:250])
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
pinned_pd_checks("modifier confirm (F)", movedF)
check("the downgrade recorded its cumulative modifier notches (canonical: + = downgrade)",
      movedF.get("modifierNotches") == 2, str(movedF.get("modifierNotches")))

print("== 11. An override SUPERSEDES the modifiers it subsumes (nothing is deleted) ==")
supersedeTarget = shift(ratF0["modelGrade"], 1)
st, ovF = call("POST", f"/risk/api/risk/{refF}/rating/override",
               {"proposedGrade": supersedeTarget, "reasonCode": "MANAGEMENT_QUALITY",
                "note": "override sets the grade of record absolutely"}, actor="cro")
ovF = must(st, ovF, f"override F -> {supersedeTarget}")
check("the override set the grade of record absolutely",
      ovF["finalGrade"] == supersedeTarget and ovF["overridden"] is True, str(ovF.get("finalGrade")))
check("the override cleared the cumulative modifier counter (it no longer describes any figure)",
      not ovF.get("modifierNotches"), str(ovF.get("modifierNotches")))
boardF = board(refF)
rowF = next((m for m in boardF["modifiers"] if m["id"] == modF["id"]), None)
check("the confirmed modifier is now SUPERSEDED — retained, never deleted",
      bool(rowF) and rowF["status"] == "SUPERSEDED", str(rowF and rowF.get("status")))
check("the superseded row records WHEN and WHY it stopped mattering",
      bool(rowF and rowF.get("supersededAt")) and "grade of record" in str(rowF.get("supersededReason")),
      str(rowF and rowF.get("supersededReason")))
check("the override left modelGrade byte-identical (an override never touches the model's opinion)",
      ovF["modelGrade"] == ratF0["modelGrade"], f"{ratF0['modelGrade']} vs {ovF.get('modelGrade')}")

print("== 12. The movement is on the append-only rating history ==")
st, trail = call("GET", f"/risk/api/risk/{refA}/rating/trail")
trail = must(st, trail, "rating trail A")
entries = trail.get("entries") or []
check("the trail is backed by the append-only rating_history table, not the audit fallback",
      trail.get("basis") == "RATING_HISTORY" and (trail.get("historyRows") or 0) > 0,
      f"{trail.get('basis')} / {trail.get('historyRows')}")
moves = [e for e in entries if e.get("event") == "OVERRIDDEN"
         and e.get("fromGrade") == modA["gradeBefore"] and e.get("toGrade") == modA["gradeAfter"]]
check("RATING HISTORY: the trail carries the modifier-driven grade movement",
      bool(moves), json.dumps([(e.get("event"), e.get("fromGrade"), e.get("toGrade")) for e in entries]))
if moves:
    m = moves[-1]
    check("the history row names the accountable HUMAN who confirmed the movement",
          m.get("actor") == "credit.officer" and m.get("actorType") == "HUMAN",
          f"{m.get('actor')}/{m.get('actorType')}")
    check("the history row carries the signed notch movement in the canonical convention",
          m.get("notches") == modA["notchAdjustment"],
          f"{m.get('notches')} vs {modA['notchAdjustment']}")
    check("the history row's reason code is the modifier's, so the movement is attributable",
          m.get("reasonCode") in (modA.get("reasonCode"), modA["kind"]), str(m.get("reasonCode")))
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
      bool(((propEvt or {}).get("detail") or {}).get("appliesNothingYet")),
      json.dumps(((propEvt or {}).get("detail") or {}))[:250])
check("the confirm event asserts the model grade was left alone",
      bool(((confEvt or {}).get("detail") or {}).get("modelGradeUnchanged")),
      json.dumps(((confEvt or {}).get("detail") or {}))[:250])
check("the confirm event records the authority question that was asked, in its unit",
      isinstance(((confEvt or {}).get("detail") or {}).get("deviationFromModelGrade"), int)
      and isinstance(((confEvt or {}).get("detail") or {}).get("notchAuthorityLimit"), int),
      json.dumps(((confEvt or {}).get("detail") or {}))[:300])

print("== 13. Reject moves nothing; a stale proposal is refused ==")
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

print("== 13b. A RE-SCORE also supersedes the modifiers it subsumes ==")
# A re-score sets the grade of record from the model again, so a modifier CONFIRMED against the
# previous row no longer describes any figure — the row must stop reading CONFIRMED, exactly as it
# does after an override. Nothing is deleted.
ratD2 = make_room_for_uplift(refD, staleD, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
st, modD3 = propose(refD, "GUARANTEE_SUPPORT", actor="analyst.user")
modD3 = must(st, modD3, "propose guarantee D (post re-score)")
st, confD3 = call("POST", f"/risk/api/rating-modifiers/{modD3['id']}/confirm",
                  {"note": "cover verified"}, actor="credit.officer")
confD3 = must(st, confD3, "confirm guarantee D (post re-score)")
movedD = rating_of(refD)
check("the confirmed modifier moved deal D's grade of record and recorded its notches",
      movedD["finalGrade"] == modD3["gradeAfter"]
      and movedD.get("modifierNotches") == modD3["notchAdjustment"],
      f"{movedD.get('finalGrade')} / {movedD.get('modifierNotches')}")
st, reRated2 = call("POST", f"/risk/api/risk/{refD}/rate", actor="analyst.user")
reRated2 = must(st, reRated2, "re-rate D after the confirmed modifier")
rowD3 = next((m for m in board(refD)["modifiers"] if m["id"] == modD3["id"]), None)
check("a RE-SCORE supersedes a CONFIRMED modifier — the grade it moved no longer exists",
      bool(rowD3) and rowD3["status"] == "SUPERSEDED", str(rowD3 and rowD3.get("status")))
check("the superseded row records that a re-score subsumed it",
      "Re-score" in str(rowD3 and rowD3.get("supersededReason")),
      str(rowD3 and rowD3.get("supersededReason")))
check("the fresh scoring run carries no modifier notches and sits on the model grade",
      not reRated2.get("modifierNotches") and reRated2["finalGrade"] == reRated2["modelGrade"],
      f"{reRated2.get('modelGrade')} / {reRated2.get('finalGrade')} / {reRated2.get('modifierNotches')}")
check("the superseded movement is still on deal D's append-only rating history (nothing deleted)",
      any(e.get("event") == "OVERRIDDEN" and e.get("toGrade") == modD3["gradeAfter"]
          for e in (must(*call("GET", f"/risk/api/risk/{refD}/rating/trail"), "trail D")
                    .get("entries") or [])),
      "no OVERRIDDEN entry to " + str(modD3["gradeAfter"]))

print("== 13c. THE WITHDRAWAL IS VISIBLE — signed-off uplift is never set aside silently ==")
# WHAT THIS SECTION PINS. A re-score and an override both set the grade of record ABSOLUTELY, so
# both withdraw every CONFIRMED modifier on the row (sections 11 and 13b above). The rows are
# retained, which makes the withdrawal RECOVERABLE — but recoverable by querying `rating_modifiers`
# for SUPERSEDED rows is not an audit trail. A modifier is a MAKER-CHECKER'd credit decision (one
# named human proposed the uplift, a DIFFERENT named human confirmed it), and a re-score is the
# platform's own remediation instruction for a re-segmented deal: an analyst who follows the
# instruction must not be able to destroy a guarantee uplift without the count, the parties and the
# approver being visible BEFORE the movement, in the response that performs it, and in the trail
# afterwards. Every assertion below fails if the withdrawal goes back to being silent on any one of
# those three surfaces.
refG, ratG0 = rated_deal("G-WITHDRAWAL")
ratG = make_room_for_uplift(refG, ratG0, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
group_structure(refG, "GRP-MOD-G")
participant(refG, "GUARANTOR", "MOD G Holdings Ltd", ratG["ead"] * 0.95, "JOINT_AND_SEVERAL", 0.0,
            "CP-GUAR-G")
st, modG = propose(refG, "GUARANTEE_SUPPORT", actor="analyst.user", note="J&S guarantee, 95% cover")
modG = must(st, modG, "propose guarantee G")
st, confG = call("POST", f"/risk/api/rating-modifiers/{modG['id']}/confirm",
                 {"note": "cover verified"}, actor="credit.officer")
confG = must(st, confG, "confirm guarantee G")
movedG = rating_of(refG)
check("deal G carries CONFIRMED, maker-checker'd uplift before the re-score",
      confG["status"] == "CONFIRMED" and confG["proposedBy"] == "analyst.user"
      and confG["confirmedBy"] == "credit.officer" and modG["notchAdjustment"] < 0
      and movedG["finalGrade"] == modG["gradeAfter"],
      f"{confG.get('status')} / {movedG.get('finalGrade')} / {modG.get('notchAdjustment')}")

# ---- BEFORE: the board warns while the loss is still avoidable ----
boardG = board(refG)
atRisk = boardG.get("withdrawalAtRisk") or {}
check("BEFORE: the board states what a re-score / override would WITHDRAW (count)",
      atRisk.get("count") == 1, json.dumps(atRisk))
check("BEFORE: the at-risk notches are canonical, with the uplift portion called out separately",
      atRisk.get("notches") == modG["notchAdjustment"]
      and atRisk.get("upliftNotches") == modG["notchAdjustment"],
      f"{atRisk.get('notches')}/{atRisk.get('upliftNotches')} vs {modG['notchAdjustment']}")
check("BEFORE: the at-risk figure names the approver whose sign-off would be set aside",
      atRisk.get("confirmedBy") == ["credit.officer"], str(atRisk.get("confirmedBy")))
check("BEFORE: the at-risk parties are the banked enhancement, read off the rows themselves",
      bool(confG.get("creditedParties")) and atRisk.get("parties") == confG.get("creditedParties"),
      f"{atRisk.get('parties')} vs {confG.get('creditedParties')}")
check("BEFORE: the at-risk figure points at the modifier row a reader can open",
      atRisk.get("modifierIds") == [modG["id"]] and atRisk.get("kinds") == [modG["kind"]],
      json.dumps(atRisk))

# ---- the re-score: the platform's own remediation instruction ----
st, reG = call("POST", f"/risk/api/risk/{refG}/rate", actor="analyst.user")
reG = must(st, reG, "re-rate G")
wd = ((reG.get("scoreBreakdown") or {}).get("supersededModifiers")) or {}
check("AFTER: the re-rate RESPONSE itself reports the withdrawal (not only the schema)",
      wd.get("count") == 1 and wd.get("upliftNotches") == modG["notchAdjustment"], json.dumps(wd))
check("AFTER: the response's withdrawal names the parties and the approver set aside",
      wd.get("parties") == confG.get("creditedParties") and wd.get("confirmedBy") == ["credit.officer"],
      json.dumps(wd))
check("AFTER: the fresh rating sits back on the model grade carrying no modifier notches",
      reG["finalGrade"] == reG["modelGrade"] and not reG.get("modifierNotches"),
      f"{reG.get('modelGrade')} / {reG.get('finalGrade')} / {reG.get('modifierNotches')}")

# ---- AFTER: the trail a human actually reads ----
st, evG = call("GET", f"/risk/api/audit/subject?type=Application&id={refG}")
evG = must(st, evG, "audit subject G")
sup = [e for e in evG if e["eventType"] == "RATING_MODIFIER_SUPERSEDED"]
check("AUDIT: the withdrawal has its OWN event on the deal's append-only trail",
      len(sup) == 1, str(sorted({e["eventType"] for e in evG})))
supE = sup[0] if sup else {}
supD = supE.get("detail") or {}
check("AUDIT: the event names the COUNT of confirmed modifiers withdrawn",
      supD.get("count") == 1, json.dumps(supD)[:300])
check("AUDIT: the event names the signed notches and the uplift portion separately",
      supD.get("notches") == modG["notchAdjustment"]
      and supD.get("upliftNotches") == modG["notchAdjustment"], json.dumps(supD)[:300])
check("AUDIT: the event names the parties whose credit enhancement stops counting (and re-banks)",
      supD.get("parties") == confG.get("creditedParties")
      and supD.get("partiesReBankable") is True, json.dumps(supD)[:300])
check("AUDIT: the event names the approver whose sign-off was set aside",
      supD.get("confirmedBy") == ["credit.officer"], str(supD.get("confirmedBy")))
check("AUDIT: the event is attributed to the NAMED HUMAN who re-scored — never laundered as engine",
      supE.get("actor") == "analyst.user" and supE.get("actorType") == "HUMAN",
      f"{supE.get('actor')}/{supE.get('actorType')}")
check("AUDIT: the summary is readable without opening the detail map (count + approver in words)",
      "withdrawn" in str(supE.get("summary")) and "credit.officer" in str(supE.get("summary")),
      str(supE.get("summary"))[:250])
check("AUDIT: the event records that the rows were RETAINED and which ones they were",
      supD.get("rowsRetained") is True and supD.get("modifierIds") == [modG["id"]],
      json.dumps(supD)[:300])

# The event that ALWAYS fires on a scoring run must stop being silent about the withdrawal. The key
# is a FLAT scalar (`supersededModifierCount`) — deliberately not the same name as the nested block
# on scoreBreakdown, so no reader meets one name holding two shapes.
props = [e for e in evG if e["eventType"] == "RATING_PROPOSED"]
counts = [(e.get("detail") or {}).get("supersededModifierCount") for e in props]
check("deal G has exactly two scoring events (the original score and the re-score)",
      len(props) == 2, str(len(props)))
check("PROPOSED EVENT: the flat count key never collides with the nested breakdown block",
      all(not isinstance(c, dict) for c in counts)
      and all((e.get("detail") or {}).get("supersededModifiers") is None for e in props),
      json.dumps(counts))
withCount = [e for e in props if ((e.get("detail") or {}).get("supersededModifierCount")) == 1]
check("PROPOSED EVENT: exactly one scoring run reports 1 confirmed modifier superseded",
      len(withCount) == 1, json.dumps(counts))
check("PROPOSED EVENT: the count is ALWAYS stamped — a withdrawal-free run says 0, never nothing",
      counts.count(0) == len(props) - 1, json.dumps(counts))
withD = (withCount[0].get("detail") or {}) if withCount else {}
check("PROPOSED EVENT: the withdrawing run also carries the uplift and the parties it withdrew",
      withD.get("supersededModifierUpliftNotches") == modG["notchAdjustment"]
      and withD.get("supersededModifierParties") == confG.get("creditedParties"),
      json.dumps(withD)[:300])
check("PROPOSED EVENT: its summary says so in words, so the trail is not silent about the loss",
      bool(withCount) and "withdrawn" in str(withCount[0].get("summary")),
      str(withCount[0].get("summary") if withCount else "")[:250])

# ---- AFTER: the board tracks the CURRENT row, and the old row is retained with its reason ----
boardG2 = board(refG)
rowG = next((m for m in boardG2["modifiers"] if m["id"] == modG["id"]), None)
check("AFTER: the row is retained SUPERSEDED with its reason — nothing is deleted",
      bool(rowG) and rowG["status"] == "SUPERSEDED" and "Re-score" in str(rowG.get("supersededReason")),
      str(rowG and (rowG.get("status"), rowG.get("supersededReason"))))
atRisk2 = boardG2.get("withdrawalAtRisk") or {}
check("AFTER: the at-risk figure is an explicit ZERO on the fresh row (absent != nothing at stake)",
      atRisk2.get("count") == 0 and atRisk2.get("parties") == [] and atRisk2.get("upliftNotches") == 0,
      json.dumps(atRisk2))

# ---- the OTHER caller: an override withdraws uplift too, and stamps the SAME event ----
# The guarantee is bankable again because the banked-party set is read off the CONFIRMED rows of the
# CURRENT rating row — which is exactly why the withdrawal has to be visible rather than inferred.
make_room_for_uplift(refG, reG, UPLIFT_CAPS.get("GUARANTEE_SUPPORT", 0), "guarantee support")
st, modG2 = propose(refG, "GUARANTEE_SUPPORT", actor="analyst.user")
modG2 = must(st, modG2, "re-propose guarantee G")
st, confG2 = call("POST", f"/risk/api/rating-modifiers/{modG2['id']}/confirm",
                  {"note": "cover re-verified"}, actor="credit.officer")
confG2 = must(st, confG2, "re-confirm guarantee G")
ovTarget = shift(reG["modelGrade"], 1)
if ovTarget == reG["modelGrade"]:
    ovTarget = shift(reG["modelGrade"], -1)
st, ovG = call("POST", f"/risk/api/risk/{refG}/rating/override",
               {"proposedGrade": ovTarget, "reasonCode": "MANAGEMENT_QUALITY",
                "note": "override sets the grade of record absolutely"}, actor="cro")
ovG = must(st, ovG, f"override G -> {ovTarget}")
st, evG2 = call("GET", f"/risk/api/audit/subject?type=Application&id={refG}")
evG2 = must(st, evG2, "audit subject G (post override)")
sup2 = [e for e in evG2 if e["eventType"] == "RATING_MODIFIER_SUPERSEDED"]
check("AUDIT: the OVERRIDE path stamps the withdrawal too — both callers, one event type",
      len(sup2) == 2, json.dumps([(e.get("actor"), (e.get("detail") or {}).get("count")) for e in sup2]))
byOverrider = [e for e in sup2 if e.get("actor") == "cro"]
check("AUDIT: the override's withdrawal is attributed to the OVERRIDING human, with its count",
      len(byOverrider) == 1 and byOverrider[0].get("actorType") == "HUMAN"
      and (byOverrider[0].get("detail") or {}).get("count") == 1
      and (byOverrider[0].get("detail") or {}).get("confirmedBy") == ["credit.officer"],
      json.dumps([(e.get("actor"), (e.get("detail") or {}).get("count")) for e in sup2]))
check("AUDIT: the override's withdrawal event records the override as the reason it happened",
      bool(byOverrider) and "Override" in str((byOverrider[0].get("detail") or {}).get("reason")),
      str(byOverrider[0].get("detail", {}).get("reason") if byOverrider else "")[:200])

# ---- the override's OWN ANSWER carries the receipt, not just the trail ----
# An independent reviewer found the visibility one-sided: the re-score path returned the withdrawal
# under scoreBreakdown.supersededModifiers and its button rendered a receipt, while the override —
# the path a CRO uses, and the one the whole rationale is written about — returned nothing a screen
# could read, so both of its call sites stayed silent. An audit event is something you find later if
# you think to look; the response is what the screen that issued the call actually renders.
ovSup = (ovG.get("scoreBreakdown") or {}).get("supersededModifiers") or {}
check("the OVERRIDE RESPONSE carries the withdrawal under the SAME key the re-score uses — one "
      "shape, so one frontend helper renders both",
      ovSup.get("count") == 1 and ovSup.get("confirmedBy") == ["credit.officer"],
      json.dumps(ovSup)[:240])
check("...and it names the uplift actually lost, which is what the receipt quotes back to the human",
      isinstance(ovSup.get("upliftNotches"), int) and ovSup.get("modifierIds"),
      json.dumps(ovSup)[:240])
# Falsifiability: this fails the moment the override stops threading the withdrawal into its own
# response — which is exactly the state the reviewer found, so it is a regression guard, not decor.
ovBoard = must(*call("GET", f"/risk/api/rating-modifiers/{refG}"), "board G after override")
check("BEFORE/AFTER agree: nothing is left at risk once the override has withdrawn it",
      (ovBoard.get("withdrawalAtRisk") or {}).get("count") == 0,
      json.dumps(ovBoard.get("withdrawalAtRisk"))[:200])
check("the whole withdrawal path never touched the model's own opinion",
      rating_of(refG)["modelGrade"] == reG["modelGrade"] == ratG0["modelGrade"],
      f"{ratG0['modelGrade']} / {reG['modelGrade']} / {rating_of(refG).get('modelGrade')}")

# THE SPLIT IS NOT COSMETIC. Deal F's withdrawal (section 11) took away a 2-notch credit-policy
# DOWNGRADE — a movement whose removal makes the grade of record BETTER. It is reported with its
# signed notches and a ZERO uplift, because calling it "uplift withdrawn" would overstate what the
# override cost, and the screen's red loss banner keys off exactly that number.
st, evF = call("GET", f"/risk/api/audit/subject?type=Application&id={refF}")
evF = must(st, evF, "audit subject F")
supF = [e for e in evF if e["eventType"] == "RATING_MODIFIER_SUPERSEDED"]
check("AUDIT: deal F's override-driven withdrawal is on the trail, attributed to the overrider",
      len(supF) == 1 and supF[0].get("actor") == "cro" and supF[0].get("actorType") == "HUMAN",
      json.dumps([(e.get("actor"), e.get("actorType")) for e in supF]))
supFD = (supF[0].get("detail") or {}) if supF else {}
check("withdrawing a DOWNGRADE reports its signed notches and ZERO uplift — never overstated as loss",
      supFD.get("notches") == modF["notchAdjustment"] and modF["notchAdjustment"] > 0
      and supFD.get("upliftNotches") == 0, json.dumps(supFD)[:300])
check("a credit-policy withdrawal banks nobody, so nothing becomes re-bankable",
      supFD.get("parties") == [] and supFD.get("partiesReBankable") is False, json.dumps(supFD)[:300])

print("== 14. An unknown kind / an uncatalogued reason code is rejected outright ==")
st, r = propose(refA, "VIBES_SUPPORT", actor="analyst.user")
check("an unknown modifier kind -> 400", st == 400, f"{st} {r}")
st, r = propose(refA, "CREDIT_POLICY", actor="analyst.user", reason="MADE_UP_REASON")
check("a reason code outside the policy catalogue -> 400 naming the offending code",
      st == 400 and "MADE_UP_REASON" in json.dumps(r), f"{st} {r}")
st, r = propose(refA, "CREDIT_POLICY", actor="analyst.user")
check("CREDIT_POLICY with no reason code at all -> 400 (the caller may not dial in a movement)",
      st == 400, f"{st} {r}")

print("== 15. CLOSING INVARIANTS — nothing else in the deal moved ==")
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
check("pricing expected loss / capital charge byte-identical",
      prcA1["expectedLoss"] == prcA0["expectedLoss"] and prcA1["capitalCharge"] == prcA0["capitalCharge"],
      f"{prcA0['expectedLoss']}/{prcA0['capitalCharge']}")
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
check("every modifier row on the board is terminal or awaiting a human — never silently applied",
      all(m["status"] in ("PROPOSED", "CONFIRMED", "REJECTED", "SUPERSEDED")
          for m in boardA["modifiers"]), str([m["status"] for m in boardA["modifiers"]]))

print(f"\n== rating-modifiers e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
