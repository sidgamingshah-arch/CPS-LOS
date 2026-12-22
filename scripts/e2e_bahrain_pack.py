#!/usr/bin/env python3
"""
Theme U — the CBB / Bahrain jurisdiction pack (BH-CBB, BHD) and bureau facts as governed scorecard inputs.

Runs on the SHARED stack through the gateway (python3 scripts/run_regression.py starts it), plus the contract stub
scripts/external_data_stub.py on an OS-assigned port standing in for a Bahrain credit bureau. No real provider.

  1. the pack as delivered: the BH-CBB profile, one ILLUSTRATIVE v1 per pack type, every one INACTIVE and UNSIGNED
     (authored by 'seed'): nothing of Bahrain is in force on delivery;
  2. activation is the governed dual sign-off: BHD enters the FX table through a maker-checker proposal, then a policy
     signer and a DIFFERENT model-risk signer sign each pack (the PD map after its Calibration Impact Preview); the
     same person cannot sign both, an AI agent cannot sign; the PDPL data-protection content (config/jurisdiction-packs/
     BH-CBB/data-protection.json) passes the G3 gate and is left PENDING for the bank (rejected here, nothing active);
  3. a Bahrain deal from onboarding to routing on the pack, in BHD: counterparty, KYC, application, spread, rating
     (pinned to the BH packs), capital, pricing, routing on the BHD DoA matrix with its exposure norms;
  4. bureau facts of record as scorecard inputs: a BUREAU factor maps (SCORECARD_BUREAU_INPUT) onto a bureau fact; with
     no fact landed the rate is 409 INPUTS_MISSING (never 0); a NO_RECORD answer is also missing; once landed through
     the hub the rating pins the fact (value, record, provider, evidence hash); a later bureau answer never moves an
     existing rating — only a NEW rate reads it; a bureau record fetched on a CPR typed with the request is recorded
     MASKED (record, call, audit — the clear CPR nowhere), a different CPR is always a fresh call that lands as the
     new CURRENT record even under the SAME provider reference (an identical re-ask stays a DUPLICATE), such a record
     is never served from the record and never a scorecard input (409 BUREAU_SUBJECT_NOT_COUNTERPARTY), and a plain
     fetch on the counterparty's own identifier is a fresh call whose record then rates;
  5. the figures of record of an IN-RBI and an AE-CBUAE deal, and their active packs, are byte-identical throughout.
Cleanup restores the BH scorecard to the seeded payload (a signed new version), re-routes the bureau domain to its
unapproved stub and un-approves the suite's provider. Re-runnable: on a stack where the BH packs are already signed,
section 1 reports that and section 2 skips the signing.

Run:  python3 scripts/e2e_bahrain_pack.py        (needs the stack: bash scripts/run-all.sh)
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import call, check, must, msg, q, canon, SUF  # noqa: E402

BH = "BH-CBB"
POLICY, MRM = "policy.betty", "modelrisk.carol"
PACK_TYPES = ["CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "SCORECARD", "LGD_MAP", "PROVISIONING", "DOA_MATRIX",
              "GROUP_GRADE", "CDD_TIERS", "EXPOSURE_LIMITS", "CONCENTRATION_LIMITS", "PRICING", "WORKFLOW_DEFINITION",
              "ASSESSMENT_METHOD", "AUTO_DECISION_POLICY"]
OTHER_JURS = ("IN-RBI", "AE-CBUAE")
TODAY = datetime.date.today().isoformat()
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def history(jur, ptype):
    st, h = call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type={ptype}", actor=None)
    return h if st == 200 and isinstance(h, list) else []


def active(jur, ptype):
    st, p = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type={ptype}", actor=None)
    return p if st == 200 and isinstance(p, dict) else None


def active_snapshot():
    out = {}
    for jur in OTHER_JURS:
        for t in PACK_TYPES:
            p = active(jur, t)
            out[f"{jur}/{t}"] = canon({k: (p or {}).get(k) for k in ("id", "code", "version", "payload", "active")})
    return out


def sign(pack):
    pid = pack["id"]
    if not pack.get("policySignedOffBy"):
        st, b = call("POST", f"/config/api/rulepacks/{pid}/signoff?control=policy", actor=POLICY)
        if st != 200:
            return st, b
    if pack.get("type") == "RATING_PD_MAP":
        st, b = call("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=MRM)
        if st not in (200, 404, 405):
            return st, b
    return call("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MRM)


def master(mtype, key, payload, maker="config.admin", checker="config.checker", approve=True):
    st, rec = call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker)


def bh_periods():
    out = K.periods(scale=0.002)   # the same shape, restated small (BHD)
    for p in out:
        p["currency"] = "BHD"
        p["gaap"] = "IFRS"
    return out


def make_party(tag, jur, country, ccy, reg):
    body = {"legalName": f"{tag} {SUF} W.L.L.", "legalForm": "PRIVATE_LTD", "registrationNo": reg,
            "jurisdiction": jur, "segment": "MID_CORPORATE", "sector": "STEEL", "country": country,
            "presentationCurrency": ccy, "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": "rm.user"}
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")
    must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
               {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
               actor="rm.user"), f"profile {tag}")
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def make_app(cp, jur, ccy, amount, periods):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": jur, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": ccy, "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True}, actor="rm.user"), f"application {cp['reference']}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": periods}, actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    return ref


def price_through(ref):
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def clear_absent(value, clear):
    """True when the clear identifier appears nowhere in a response / record / trail (its JSON text)."""
    return clear not in json.dumps(value, default=str)


def rating_of(ref):
    _, rs = call("GET", f"/risk/api/risk/{ref}")
    return (rs or {}).get("rating") or {} if isinstance(rs, dict) else {}


def run(stub, state):
    print("\n-- 0. the other jurisdictions' figures of record and active packs, before --")
    in_cp = K.make_cp("BhCtlIn", "rm.user")
    in_ref = K.make_deal(in_cp)
    ae_cp = make_party("BhCtlAe", "AE-CBUAE", "AE", "AED", f"AE{SUF}")
    ae_ref = make_app(ae_cp, "AE-CBUAE", "AED", 20_000_000, [dict(p, currency="AED", gaap="IFRS") for p in K.periods(0.04)])
    price_through(ae_ref)
    before = {r: K.figures_of_record(r) for r in (in_ref, ae_ref)}
    packs_before = active_snapshot()
    check("baseline read: an IN-RBI and an AE-CBUAE deal priced; their jurisdictions' active packs read",
          all(before[r]["rating"] != canon({}) for r in before) and len(packs_before) == 2 * len(PACK_TYPES), "")

    print("\n-- 1. the pack as delivered: illustrative, inactive, unsigned --")
    st, prof = call("GET", f"/config/api/jurisdictions/{BH}", actor=None)
    check("the BH-CBB profile is seeded (SA, IFRS 9, its packs named, illustrative)",
          st == 200 and prof.get("capitalApproach") == "SA" and prof.get("provisioningFrameworks") == ["ifrs_9"]
          and "illustrative" in (prof.get("name") or "") and prof.get("exposureLimits") == "cbb_large_exposure_illustrative",
          f"{st} {msg(prof)[:300]}")
    lines = {t: history(BH, t) for t in PACK_TYPES}
    seeded = {t: next((p for p in lines[t] if p.get("version") == 1), None) for t in PACK_TYPES}
    check("every pack type has its ILLUSTRATIVE v1, authored by 'seed'",
          all(p and p.get("code", "").endswith("_illustrative") and p.get("createdBy") == "seed" for p in seeded.values()),
          json.dumps({t: (p or {}).get("code") for t, p in seeded.items()}))
    fresh = all(p and not p.get("active") and not p.get("policySignedOffBy") and not p.get("modelRiskSignedOffBy")
                and len(lines[t]) == 1 for t, p in seeded.items())
    state["fresh"] = fresh
    if fresh:
        check("...every one INACTIVE and UNSIGNED on delivery", True)
        st, _ = call("GET", f"/config/api/rulepacks?jurisdiction={BH}&type=DOA_MATRIX", actor=None)
        check("...so no BH-CBB pack is in force (the active DOA read is 404)", st == 404, str(st))
    else:
        check("...(a re-run: the packs were signed by an earlier run) each v1 signed by two different named people",
              all(p.get("policySignedOffBy") and p.get("modelRiskSignedOffBy")
                  and p.get("policySignedOffBy") != p.get("modelRiskSignedOffBy") for p in seeded.values()),
              json.dumps({t: (p.get("policySignedOffBy"), p.get("modelRiskSignedOffBy")) for t, p in seeded.items()}))
    dmx = (seeded["DOA_MATRIX"] or {}).get("payload") or {}
    ex = (seeded["EXPOSURE_LIMITS"] or {}).get("payload") or {}
    am = (seeded["ASSESSMENT_METHOD"] or {}).get("payload") or {}
    ad = (seeded["AUTO_DECISION_POLICY"] or {}).get("payload") or {}
    check("the BHD-denominated packs say so: DoA matrix, exposure norms (home country BH), assessment methods",
          dmx.get("currency") == "BHD" and ex.get("currency") == "BHD" and ex.get("home_country") == "BH"
          and am.get("currency") == "BHD" and am.get("illustrative") is True, json.dumps([dmx.get("currency"), ex.get("currency")]))
    check("the automated decision lane ships OFF", ad.get("mode") == "OFF", str(ad.get("mode")))

    print("\n-- 2. activation is the governed dual sign-off --")
    st, fx = call("GET", "/limits/api/limits/eod/fx", actor=None)
    rates = (fx or {}).get("rates") or {}
    if "BHD" not in rates and state["fresh"]:
        st, b = call("POST", f"/config/api/rulepacks/{seeded['DOA_MATRIX']['id']}/signoff?control=policy", actor=POLICY)
        check("the BHD DoA matrix cannot be signed while BHD is not on the governed FX table (409, nothing signed)",
              st == 409 and "BHD" in msg(b) and not history(BH, "DOA_MATRIX")[0].get("policySignedOffBy"),
              f"{st} {msg(b)[:300]}")
        usd = rates.get("USD")
        st, pr = call("POST", "/limits/api/limits/eod/fx/proposals",
                      {"currency": "BHD", "rate": round(usd * 2.6596, 4) if usd else 221.0,
                       "reason": "Theme U: BHD for the BH-CBB pack (illustrative rate)"}, actor="treasury.ops")
        st2, b2 = call("POST", f"/limits/api/limits/eod/fx/proposals/{(pr or {}).get('id')}/approve", {}, actor="treasury.ops")
        st3, b3 = call("POST", f"/limits/api/limits/eod/fx/proposals/{(pr or {}).get('id')}/approve",
                       {"note": "Theme U"}, actor="ops.checker")
        check("BHD enters the FX table maker-checker: proposed, the maker refused (403), a second person approves",
              st == 200 and st2 == 403 and st3 == 200, f"{st} {st2} {st3} {msg(b3)[:200]}")
    elif "BHD" in rates:
        check("BHD is already on the governed FX table (an earlier run approved it)", True)
    if state["fresh"]:
        cap = seeded["CAPITAL_SA"]
        st, b = call("POST", f"/config/api/rulepacks/{cap['id']}/signoff?control=policy", actor="ai.sign.agent")
        check("an AI agent cannot sign a pack (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = call("POST", f"/config/api/rulepacks/{cap['id']}/signoff?control=policy", actor=POLICY)
        st2, b2 = call("POST", f"/config/api/rulepacks/{cap['id']}/signoff?control=model-risk", actor=POLICY)
        check("the policy signer cannot also sign model risk (403) — the pack stays inactive",
              st == 200 and st2 == 403 and not (active(BH, "CAPITAL_SA") or {}).get("active"), f"{st} {st2} {msg(b2)[:200]}")
        failures = []
        for t in PACK_TYPES:
            p = history(BH, t)[0]
            if p.get("active"):
                continue
            s, b = sign(p)
            if s != 200 or not b.get("active"):
                failures.append(f"{t}: {s} {msg(b)[:200]}")
        check("every BH-CBB pack activates on a policy and a model-risk signature (the PD map after its preview)",
              not failures, "; ".join(failures))
    act = {t: active(BH, t) for t in PACK_TYPES}
    check("every BH-CBB pack type now resolves an ACTIVE pack, each the illustrative v1 or a signed successor",
          all(p and p.get("active") for p in act.values()), json.dumps({t: (p or {}).get("code") for t, p in act.items()}))
    with open(os.path.join(ROOT, "config", "jurisdiction-packs", "BH-CBB", "data-protection.json"), encoding="utf-8") as fh:
        dp = json.load(fh)
    results = []
    for rec in dp["records"]:
        st, pend = master(rec["masterType"], rec["recordKey"], rec["payload"], maker="dpo.officer", approve=False)
        rj = call("POST", f"/config/api/masters/records/{(pend or {}).get('id')}/reject",
                  {"reason": "e2e_bahrain_pack: content check only"}, actor="dpo.checker")[0] if st == 200 else None
        results.append((rec["masterType"], rec["recordKey"], st, rj))
    check("the PDPL data-protection content passes the G3 gate (each record accepted PENDING; rejected here, nothing active)",
          dp.get("illustrative") is True and all(r[2] == 200 and r[3] == 200 for r in results), str(results))

    print("\n-- 3. a Bahrain deal, onboarding to routing, in BHD --")
    bh_cp = make_party("BhSteel", BH, "BH", "BHD", f"{int(SUF[-5:]) % 99999 + 1}-1")
    check("a BH-CBB counterparty is onboarded (CDD on the BH pack)", bh_cp.get("jurisdiction") == BH, msg(bh_cp)[:200])
    ref = make_app(bh_cp, BH, "BHD", 1_500_000, bh_periods())
    state["bh_ref"] = ref
    price_through(ref)
    r = rating_of(ref)
    check("the rating is pinned to the BH-CBB PD / LGD / scorecard packs",
          r.get("pdPackCode") == act["RATING_PD_MAP"]["code"] and r.get("lgdPackCode") == act["LGD_MAP"]["code"]
          and r.get("scorecardPackCode") == act["SCORECARD"]["code"], msg(r)[:300])
    _, rs = call("GET", f"/risk/api/risk/{ref}")
    cap = (rs or {}).get("capital") or {}
    check("capital is computed on the BH-CBB capital pack", cap.get("capitalPackCode") == act["CAPITAL_SA"]["code"]
          and cap.get("rwa") is not None, msg(cap)[:300])
    check("pricing is computed (hurdle from the BH-CBB pricing pack)",
          ((rs or {}).get("pricing") or {}).get("hurdleRaroc") == act["PRICING"]["payload"]["hurdle_raroc"],
          msg((rs or {}).get("pricing"))[:300])
    st, d = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    basis = (d or {}).get("routingBasis") or {}
    check("routing runs on the BHD DoA matrix (pack code, routed exposure in BHD)",
          st == 200 and d.get("doaPackCode") == act["DOA_MATRIX"]["code"]
          and abs(float(d.get("routedExposure") or 0) - 1_500_000) < 1 and (basis.get("currency") in (None, "BHD")),
          f"{st} {msg(d)[:400]}")
    norms = basis.get("exposureNorms") or {}
    check("...with the exposure norms evaluated on the BH-CBB pack, in BHD",
          msg(norms).find(act["EXPOSURE_LIMITS"]["code"]) >= 0 and msg(norms).find("BHD") >= 0, msg(norms)[:400])

    print("\n-- 4. bureau facts of record as governed scorecard inputs --")
    prov = {"providerName": "Bahrain bureau (contract stub)", "domain": "BH_CREDIT_BUREAU",
            "baseUrl": f"{stub.base}/bhcb", "host": "127.0.0.1", "path": "/v1/bh_credit_bureau",
            "licenceReference": f"LIC-E2E-BHCB-{SUF}", "coverage": "Bahrain companies (test)",
            "quota": {"calls": 1000, "period": "MONTH"}, "unitCost": 2.0, "currency": "BHD", "refreshDays": 30,
            "approved": True, "timeoutMs": 3000, "contractVersion": "1"}
    state["provider"] = prov
    must(*master("EXTERNAL_DATA_PROVIDER", "BHCB_E2E", prov), "bureau provider")
    must(*master("EXTERNAL_DATA_ROUTING", "BH_CREDIT_BUREAU", {"order": ["BHCB_E2E"]}), "bureau routing")
    st, b = master("SCORECARD_BUREAU_INPUT", "BUREAU_SCORE", {"domain": "NEWS", "fact": "score"}, approve=False)
    check("a bureau-input mapping onto a domain that is not a credit bureau is refused (400)", st == 400, f"{st} {msg(b)[:200]}")
    st, b = master("SCORECARD_BUREAU_INPUT", "BUREAU_SCORE", {"domain": "BH_CREDIT_BUREAU", "fact": "scoreBand"}, approve=False)
    check("...and onto a fact that is not a NUMBER (400)", st == 400, f"{st} {msg(b)[:200]}")
    must(*master("SCORECARD_BUREAU_INPUT", "BUREAU_SCORE",
                 {"domain": "BH_CREDIT_BUREAU", "fact": "score", "label": "Bahrain bureau score", "illustrative": True}),
         "bureau input mapping")
    sc = act["SCORECARD"]
    state["scorecard_seed"] = seeded["SCORECARD"]["payload"]
    payload = json.loads(json.dumps(seeded["SCORECARD"]["payload"]))
    for f in payload["factors"]:
        if f["key"] == "NET_LEVERAGE":
            f["weight"] = round(f["weight"] - 0.10, 4)
    payload["factors"].append({"key": "BUREAU_SCORE", "weight": 0.10, "worst": 300, "best": 900, "inverse": False,
                               "source": "BUREAU"})
    dr = must(*call("POST", "/config/api/rulepacks", {"jurisdiction": BH, "type": "SCORECARD",
                                                       "code": f"cbb_scorecard_bureau_e2e_{SUF}", "payload": payload,
                                                       "effectiveFrom": TODAY, "rationale": "e2e_bahrain_pack: BUREAU factor"},
                    actor="config.admin"), "draft bureau scorecard")
    s, b = sign(dr)
    check("a BH scorecard with a BUREAU factor activates on the dual sign-off", s == 200 and b.get("active"), f"{s} {msg(b)[:200]}")
    r_before = canon(rating_of(ref))

    cp_b = make_party("BhBureau", BH, "BH", "BHD", f"{(int(SUF[-5:]) + 7) % 99999 + 1}-2")
    ref_b = make_app(cp_b, BH, "BHD", 800_000, bh_periods())
    n = len(stub.hits())
    st, b = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
    check("no bureau fact landed: the rate is 409 INPUTS_MISSING naming the factor (never a 0), nothing called",
          st == 409 and "INPUTS_MISSING" in msg(b) and "BUREAU_SCORE" in msg(b) and len(stub.hits()) == n, f"{st} {msg(b)[:300]}")
    # the bureau is asked on the counterparty's OWN registered identifier (its CR number on the master): only such a
    # record is a fact of the counterparty (a CPR typed with the request is not — the end of this section)
    xd = f"/counterparty/api/external-data/counterparties/{cp_b['id']}/BH_CREDIT_BUREAU/fetch"
    st, f1 = call("POST", xd, {}, actor="analyst.user")
    rec1 = (f1 or {}).get("record") or {}
    check("the bureau answer lands through the hub (FACTS: score 701, evidence stored)",
          st == 200 and f1.get("outcome") == "LANDED" and (rec1.get("summary") or {}).get("score") == 701
          and rec1.get("evidenceSha256"), f"{st} {msg(f1)[:300]}")
    sent = ((stub.hits("bhcb") or [{}])[-1].get("body") or {}).get("subject") or {}
    check("...asked on the counterparty master's CR number, with no request-entered identifier (no masked subject)",
          sent.get("crNumber") == cp_b.get("registrationNo") and "cpr" not in sent
          and "subjectIdentifierType" not in rec1 and "subjectMasked" not in rec1, json.dumps(sent))
    n = len(stub.hits("bhcb"))
    st, again = call("POST", xd, {}, actor="analyst.user")
    check("...a re-request on the counterparty's own identifier, inside the refresh window, is served from the record",
          st == 200 and again.get("outcome") == "SERVED_FROM_RECORD" and len(stub.hits("bhcb")) == n,
          f"{st} {(again or {}).get('outcome')}")
    st, b = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
    pin = ((b or {}).get("scoreBreakdown") or {}).get("bureauInputs") or {}
    pf = (pin.get("facts") or [{}])[0]
    check("a NEW rate reads the fact of record and pins it (value, record, provider, licence, evidence hash, mapping)",
          st == 200 and pin.get("basis") == "BUREAU_FACTS_OF_RECORD" and pf.get("factor") == "BUREAU_SCORE"
          and pf.get("value") == 701 and pf.get("recordId") and pf.get("providerCode") == "BHCB_E2E"
          and pf.get("evidenceSha256") == rec1.get("evidenceSha256") and pf.get("mappingKey") == "BUREAU_SCORE",
          f"{st} {msg(pin)[:400]}")
    qs = ((b or {}).get("scoreBreakdown") or {}).get("quantitativeSource") or {}
    check("...and its provenance names the BUREAU factor beside the spread ratios",
          qs.get("bureauFactors") == ["BUREAU_SCORE"] and "bureau facts of record" in (qs.get("note") or ""), msg(qs)[:300])
    rb1 = canon(rating_of(ref_b))
    stub.set("bhcb", mode="adverse", version=2)
    st, f2 = call("POST", xd, {"force": True}, actor="analyst.user")
    check("a later bureau answer lands (score 512)", st == 200 and ((f2.get("record") or {}).get("summary") or {}).get("score") == 512,
          f"{st} {msg(f2)[:300]}")
    check("...the existing rating does NOT move (byte-identical)", canon(rating_of(ref_b)) == rb1, "")
    st, b = call("POST", f"/risk/api/risk/{ref_b}/rate", actor="analyst.user")
    pf2 = ((((b or {}).get("scoreBreakdown") or {}).get("bureauInputs") or {}).get("facts") or [{}])[0]
    check("...only a NEW rate reads it, pinning the new record", st == 200 and pf2.get("value") == 512
          and pf2.get("recordId") != pf.get("recordId"), f"{st} {msg(pf2)[:300]}")
    cp_c = make_party("BhNoRec", BH, "BH", "BHD", f"{(int(SUF[-5:]) + 13) % 99999 + 1}-3")
    ref_c = make_app(cp_c, BH, "BHD", 600_000, bh_periods())
    stub.set("bhcb", mode="no_record", version=1)
    call("POST", f"/counterparty/api/external-data/counterparties/{cp_c['id']}/BH_CREDIT_BUREAU/fetch", {},
         actor="analyst.user")
    st, b = call("POST", f"/risk/api/risk/{ref_c}/rate", actor="analyst.user")
    check("a NO_RECORD bureau answer is a stated absence, not a score: the rate is 409 INPUTS_MISSING",
          st == 409 and "INPUTS_MISSING" in msg(b), f"{st} {msg(b)[:300]}")

    # ---- a CPR typed with the request (REQUEST-sourced identifier): recorded MASKED, never served from a stored
    # record, and never a scorecard input of the counterparty (the owner has not decided whose CPR may be used).
    # The bureau answers every ask on this party under ONE provider reference — CPR A, CPR B and the CR number alike —
    # as a real bureau may: the hub must tell the subjects apart itself, never by the reference.
    one_ref = f"BHCB-CASE-{SUF}"
    stub.set("bhcb", mode="ok", version=1, reference=one_ref)
    cpr_a, cpr_b = "870512345", "870599876"
    cp_d = make_party("BhCprPerson", BH, "BH", "BHD", f"{(int(SUF[-5:]) + 19) % 99999 + 1}-4")
    ref_d = make_app(cp_d, BH, "BHD", 700_000, bh_periods())
    xd_d = f"/counterparty/api/external-data/counterparties/{cp_d['id']}/BH_CREDIT_BUREAU/fetch"
    st, fa = call("POST", xd_d, {"identifiers": {"cpr": cpr_a}}, actor="analyst.user")
    rec_a = (fa or {}).get("record") or {}
    sent = ((stub.hits("bhcb") or [{}])[-1].get("body") or {}).get("subject") or {}
    check("a bureau fetch on a request-entered CPR lands, the record naming its subject MASKED (******345)",
          st == 200 and fa.get("outcome") == "LANDED" and rec_a.get("subjectIdentifierType") == "cpr"
          and rec_a.get("subjectMasked") == "******345" and rec_a.get("subjectSource") == "REQUEST"
          and sent.get("cpr") == cpr_a and rec_a.get("providerReference") == one_ref, f"{st} {msg(fa)[:300]}")
    check("...the clear CPR appears nowhere in the hub's answer", clear_absent(fa, cpr_a), "")
    _, cl = call("GET", f"/counterparty/api/external-data/calls?counterpartyRef={q(cp_d['reference'])}", actor=None)
    call_a = next((c for c in cl or [] if c.get("recordId") == rec_a.get("id")), {})
    check("...its call-log row names the same masked subject, and no call row holds the clear CPR",
          call_a.get("subjectIdentifierType") == "cpr" and call_a.get("subjectMasked") == "******345"
          and clear_absent(cl, cpr_a), json.dumps(call_a)[:300])
    st, rv = call("GET", f"/counterparty/api/external-data/records/{rec_a.get('id')}", actor=None)
    check("...the stored record reads the masked subject and not the clear CPR",
          st == 200 and rv.get("subjectMasked") == "******345" and clear_absent(rv, cpr_a), f"{st} {msg(rv)[:200]}")
    evs = K.audit("counterparty", "Counterparty", cp_d["reference"])
    fetched = [e for e in evs if e.get("eventType") == "EXTERNAL_DATA_FETCHED"]
    det = (fetched[0].get("detail") or {}) if fetched else {}
    check("...the EXTERNAL_DATA_FETCHED audit detail carries the masked subject; no audit event holds the clear CPR",
          det.get("subjectIdentifierType") == "cpr" and det.get("subjectMasked") == "******345" and clear_absent(evs, cpr_a),
          json.dumps(det)[:300])
    n = len(stub.hits("bhcb"))
    st, fb = call("POST", xd_d, {"identifiers": {"cpr": cpr_b}}, actor="analyst.user")
    rec_b = (fb or {}).get("record") or {}
    check("a re-request with a DIFFERENT CPR, inside the refresh window, is a FRESH governed call — never served from"
          " the earlier person's record", st == 200 and fb.get("outcome") != "SERVED_FROM_RECORD"
          and len(stub.hits("bhcb")) == n + 1, f"{st} {(fb or {}).get('outcome')} {len(stub.hits('bhcb')) - n}")
    check("...answered under the SAME provider reference, it LANDS as the new CURRENT record, masked ******876 — never a"
          " DUPLICATE quoting the earlier person's record",
          fb.get("outcome") == "LANDED" and rec_b.get("subjectMasked") == "******876" and rec_b.get("providerReference") == one_ref
          and rec_b.get("id") != rec_a.get("id") and rec_b.get("recordState") == "CURRENT" and clear_absent(fb, cpr_b),
          f"{(fb or {}).get('outcome')} {rec_b.get('id')} {rec_b.get('subjectMasked')} {rec_b.get('providerReference')}")
    n = len(stub.hits("bhcb"))
    st, fb2 = call("POST", xd_d, {"identifiers": {"cpr": cpr_b}}, actor="analyst.user")
    check("...an identical re-ask with the same CPR is a fresh call and a DUPLICATE of that CURRENT record (nothing new"
          " lands)", st == 200 and fb2.get("outcome") == "DUPLICATE" and len(stub.hits("bhcb")) == n + 1
          and ((fb2.get("record") or {}).get("id")) == rec_b.get("id") and clear_absent(fb2, cpr_b),
          f"{st} {(fb2 or {}).get('outcome')} {((fb2 or {}).get('record') or {}).get('id')}")
    st, fc = call("GET", f"/counterparty/api/external-data/facts?counterpartyRef={q(cp_d['reference'])}"
                         "&domain=BH_CREDIT_BUREAU", actor=None)
    check("...the facts of record state the masked subject and its governed label",
          st == 200 and ((fc or {}).get("record") or {}).get("subjectMasked") == "******876"
          and ((fc or {}).get("record") or {}).get("id") == rec_b.get("id")
          and "CPR" in str(((fc or {}).get("record") or {}).get("subjectIdentifierLabel")) and clear_absent(fc, cpr_b),
          f"{st} {msg(fc)[:300]}")
    st, b = call("POST", f"/risk/api/risk/{ref_d}/rate", actor="analyst.user")
    check("a bureau record landed on a request-entered CPR is NOT a scorecard input of the counterparty: the rate is 409"
          " BUREAU_SUBJECT_NOT_COUNTERPARTY naming the domain and the masked CPR (never the clear value)",
          st == 409 and "BUREAU_SUBJECT_NOT_COUNTERPARTY" in msg(b) and "BH_CREDIT_BUREAU" in msg(b)
          and "******876" in msg(b) and clear_absent(b, cpr_b) and not rating_of(ref_d), f"{st} {msg(b)[:400]}")
    # the remedy the refusal names: a PLAIN fetch (no force) on the counterparty's registered identifier
    n = len(stub.hits("bhcb"))
    st, fr = call("POST", xd_d, {}, actor="analyst.user")
    rec_r = (fr or {}).get("record") or {}
    sent = ((stub.hits("bhcb") or [{}])[-1].get("body") or {}).get("subject") or {}
    check("...the remedy, a plain fetch on the counterparty's registered identifier, is a FRESH call (a record asked on a"
          " request-entered CPR is never served in its place) and lands, under the same reference, with no subject",
          st == 200 and fr.get("outcome") == "LANDED" and len(stub.hits("bhcb")) == n + 1 and "cpr" not in sent
          and sent.get("crNumber") == cp_d.get("registrationNo") and "subjectMasked" not in rec_r
          and "subjectIdentifierType" not in rec_r and rec_r.get("providerReference") == one_ref
          and rec_r.get("id") not in (rec_a.get("id"), rec_b.get("id")) and rec_r.get("recordState") == "CURRENT",
          f"{st} {(fr or {}).get('outcome')} {len(stub.hits('bhcb')) - n} {json.dumps(sent)[:200]}")
    st2, b = call("POST", f"/risk/api/risk/{ref_d}/rate", actor="analyst.user")
    pin_d = ((((b or {}).get("scoreBreakdown") or {}).get("bureauInputs") or {}).get("facts") or [{}])[0]
    check("...and the deal then rates on it: the pinned bureau fact is that record",
          st2 == 200 and pin_d.get("recordId") == rec_r.get("id"), f"{st2} {msg(b)[:300]}")
    n = len(stub.hits("bhcb"))
    st, again = call("POST", xd_d, {}, actor="analyst.user")
    check("...a further fetch on the counterparty's own identifier, inside the refresh window, is served from that"
          " record (no call)", st == 200 and (again or {}).get("outcome") == "SERVED_FROM_RECORD"
          and ((again or {}).get("record") or {}).get("id") == rec_r.get("id") and len(stub.hits("bhcb")) == n,
          f"{st} {(again or {}).get('outcome')}")
    stub.set("bhcb", reference="")
    check("the deal rated before the BUREAU factor existed is unchanged (its rating never re-reads)",
          canon(rating_of(ref)) == r_before, "")

    print("\n-- 5. the other jurisdictions are untouched --")
    after = {r: K.figures_of_record(r) for r in (in_ref, ae_ref)}
    for r in (in_ref, ae_ref):
        check(f"{r}: rating, capital, pricing, status, decisions and limits byte-identical", after[r] == before[r],
              json.dumps({k: (before[r][k], after[r][k]) for k in before[r] if before[r][k] != after[r][k]})[:400])
    check("every IN-RBI and AE-CBUAE active pack byte-identical", active_snapshot() == packs_before, "")


def cleanup(state):
    if state.get("scorecard_seed") is not None:
        dr = call("POST", "/config/api/rulepacks", {"jurisdiction": BH, "type": "SCORECARD",
                                                     "code": f"cbb_scorecard_restore_e2e_{SUF}",
                                                     "payload": state["scorecard_seed"], "effectiveFrom": TODAY,
                                                     "rationale": "e2e_bahrain_pack cleanup: the seeded scorecard"},
                  actor="config.admin")
        ok = dr[0] == 200 and sign(dr[1])[0] == 200
        check("cleanup: the BH scorecard restored to the seeded payload (a signed new version)",
              ok and (active(BH, "SCORECARD") or {}).get("payload") == state["scorecard_seed"], str(dr[0]))
    if state.get("provider") is not None:
        s1 = master("EXTERNAL_DATA_ROUTING", "BH_CREDIT_BUREAU", {"order": ["STUB_BH_CREDIT_BUREAU"]})[0]
        s2 = master("EXTERNAL_DATA_PROVIDER", "BHCB_E2E", dict(state["provider"], approved=False))[0]
        check("cleanup: the bureau domain re-routed to its unapproved stub, the suite's provider un-approved",
              s1 == 200 and s2 == 200, f"{s1} {s2}")


def main():
    print(f"== e2e_bahrain_pack: Theme U — the BH-CBB pack in BHD and bureau scorecard inputs (gateway {K.GW}) ==")
    K.seed_actor("ai.sign.agent", "Signing agent (regression)", ["AI_AGENT", "POLICY_APPROVER"])
    K.invalidate_rbac()
    stub = XS.Stub()
    state = {}
    try:
        run(stub, state)
    except K.Abort as e:
        check("the suite ran to completion", False, str(e))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        try:
            cleanup(state)
        finally:
            stub.stop()
    sys.exit(K.summary("e2e_bahrain_pack"))


if __name__ == "__main__":
    main()
