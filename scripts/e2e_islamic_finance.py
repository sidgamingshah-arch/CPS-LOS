#!/usr/bin/env python3
"""
Theme T — Islamic finance: one Murabaha deal end to end on the BH-CBB pack, in BHD.

Runs on a PRIVATE stack (scripts/_ai_safety_harness.Stack: config, counterparty, origination, risk, decision,
workflow, limit, gateway on OS-assigned ports, one temp data dir), driven through its private gateway. Nothing of
the shared stack is read or written.

Setup, in order:
  * the BH-CBB packs are signed as e2e_bahrain_pack does (BHD enters the FX table maker-checker first);
  * a new WORKFLOW_DEFINITION version (T1, the SHARIA_REVIEW stage) and a new PRICING version (T2, the `islamic`
    block) are built from config/jurisdiction-packs/BH-CBB/islamic-finance.json, drafted and dual-signed;
  * the Sharia-board members are created through ACTOR_ROLE maker-checker — the shipped seed gives no one
    SHARIA_BOARD — and the RBAC caches of decision and workflow are invalidated;
  * only then are the deals created.

[T1] Sharia gate:
  - the FACILITY_MASTER validator: a NON_FUND_BASED MURABAHA is 400 at submit and again 400 at the checker's
    approve of a pending record; the masters-vs-vocabulary reconciliation stays clean;
  - a stage `approval` with minQuorum 1 or an unknown action is 400 at draft and 409 at sign-off;
  - SHARIA_REVIEW is materialised for a Murabaha deal and absent for a conventional one;
  - convening before the price of record is accepted is 409; votes refused 403 by the RM of record, the convener,
    a committee-only member (cro) and a SYSTEM principal; a Sharia-only scholar's vote on the credit committee 403;
  - one vote leaves routing 409 SHARIA_APPROVAL_REQUIRED; a dissent is SHARIA_REJECTED; a re-price + re-accept after
    approval is SHARIA_REVIEW_STALE; a manual advance of the stage does not satisfy routing; two approvals route
    with routingBasis.sharia; a conventional deal routes with no `sharia` key;
  - an amendment touching the Murabaha facility proposes and reads SHARIA_AMENDMENT_REVIEW_REQUIRED (the gate's own approval 409 is e2e_sharia_rereview's: this 12M deal's amendments are committee-class);
  - the rating, pricing and capital rows are byte-identical across every Sharia act; a second round is refused while
    the first stands, and the unique index refuses a duplicate (reference, round) row but not the next round;
  - the engine's own doors: its SHARIA_REVIEW gate refuses a quorum below the declared minimum (409) and a committee
    member (403 sharia-board-vote), its committee gate a Sharia-only scholar (403 committee-vote); votes cast on the
    engine directly (the RM of record, the convener after re-arming the round without the exclusion, a scholar) are
    listed and never counted, even when they meet the engine's own quorum;
  - a send-back voids the round: it reads NOT_CONVENED with voidedRound, routing stays 409, an opinion is 409
    SHARIA_ROUND_VOIDED before the engine write, and convening again opens round 2, which routes once approved; a
    dissent stands across a send-back (REJECTED, convene 409 SHARIA_REJECTED);
  - on a stage the workflow re-entered only its last convener may convene round 2: the engine refuses anyone else
    (403), the verdict names the convener (voidedRound.reconveneOnlyBy), decision refuses 403 naming them;
  - a STALE round is not re-convened while it stands; a send-back to before the stage voids it, round 2 is convened
    by another person on the re-accepted price, and only round 2's votes count (APPROVED, routes on round 2);
  - the race, on the REAL opinion path (decision's test-only pause, enabled on this private boot only, holds an
    opinion after its checks and before its engine write while a send-back re-enters the stage): the opinion is 200
    with recorded.roundVoidedWhileGiven and its note, its SHARIA_OPINION_RECORDED audit names both entry stamps; the
    approval counts in the round convened on that entry on the same pins, a dissent so recorded stands (REJECTED,
    standingDissents, convene and route 409 SHARIA_REJECTED) and an engine-only dissent there never counts;
  - an approval given on one round's pins never counts toward a round on other pins: after a re-price + re-accept the
    entry holding it takes no round (convene 409 SHARIA_ENTRY_HOLDS_OTHER_PINS) until a send-back to before the stage
    opens a fresh one, where the scholar gives it afresh and the deal routes on the new price; landing after round 2
    was convened on the new price, it is listed OTHER_PINS, so one more approval leaves round 2 at 1 of 2;
  - a voided round on a stage the workflow closed again on its current entry states it (stageClosed, the reason) and
    convening there is 409;
  - with the workflow engine down, a verdict states the failed READ, never "the action was NOT recorded".
[T2] profit-rate pricing:
  - a malformed `islamic` block is 400 at draft and 409 at sign-off;
  - before the block exists an Islamic deal is 409 ISLAMIC_PRICING_NOT_CONFIGURED; a conventional deal's
    recommendedRate / raroc / breakdown / capital are byte-identical across the version that adds it, with no
    detail.islamic;
  - a BHD Murabaha's profitRate == recommendedRate, with installment / profit / sale price recomputed here at 3
    decimals; an Ijara rental recomputed here; a Musharaka's profit-sharing ratio NOT_STATED; a mixed deal 409.

Run:  python3 scripts/e2e_islamic_finance.py        (needs the jars: mvn -DskipTests clean package)
"""
import datetime
import json
import os
import sqlite3
import sys
import threading
import time
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import (  # noqa: E402,F401
    BH, POLICY, MRM, TODAY, SUF, PACK_TYPES, SCHOLARS, CONVENER, RM_SCHOLAR, msg, g, must, history, active, sign,
    draft, config_db, set_pack_payload, set_master_payload, master, seed_actor, bh_periods, make_party, make_app,
    rate_and_capital, price, risk_summary, accept, price_accept, stages, verdict, convene, opine, route, send_back,
    PAUSE, opine_held, release_held, opinion_event, pricing_id, sharia_basis, engine_vote, stop_service, figures, dec,
    q3, annuity, murabaha, ijara, same_figures, setup)

R = H.Results()
STACK = None


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def t1_masters():
    print("\n-- [T1] the FACILITY_MASTER validator --")
    bad = {"classification": "NON_FUND_BASED", "nature": "NON_REVOLVING", "tenorClass": "SHORT_TERM"}
    st, b = master("FACILITY_MASTER", "MURABAHA", bad, approve=False)
    check("[T1] a NON_FUND_BASED MURABAHA is refused at submit (400)", st == 400 and "MURABAHA" in msg(b),
          f"{st} {msg(b)[:300]}")
    ok = {"classification": "FUND_BASED", "nature": "NON_REVOLVING", "tenorClass": "SHORT_TERM", "illustrative": True}
    st, rec = master("FACILITY_MASTER", "MURABAHA", ok, approve=False)
    if st == 200:
        set_pack = dict(ok, classification="NON_FUND_BASED")
        set_master_payload(rec["id"], set_pack)
        st2, b2 = g("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
        check("[T1] ...and again 400 at the checker's approve of a pending record (nothing becomes ACTIVE)",
              st2 == 400 and "MURABAHA" in msg(b2), f"{st2} {msg(b2)[:300]}")
        g("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "e2e_islamic_finance"},
          actor="config.checker")
    else:
        check("[T1] ...a pending FUND_BASED MURABAHA could be submitted for the approve check", False,
              f"{st} {msg(rec)[:300]}")
    st, mm = g("GET", "/config/api/masters/FACILITY_MASTER/MURABAHA", actor=None)
    st, recon = g("GET", "/config/api/facility-types/reconciliation", actor=None)
    check("[T1] the masters-vs-vocabulary reconciliation is clean (no issues)",
          st == 200 and recon.get("ok") is True and not (recon.get("issues") or []), msg(recon)[:400])


def islamic_content():
    with open(os.path.join(ROOT, "config", "jurisdiction-packs", "BH-CBB", "islamic-finance.json"), encoding="utf-8") as fh:
        content = json.load(fh)
    wf = next(p for p in content["packs"] if p["type"] == "WORKFLOW_DEFINITION")
    pr = next(p for p in content["packs"] if p["type"] == "PRICING")
    return content, wf, pr


def workflow_with(stage_block):
    base = active("WORKFLOW_DEFINITION")
    payload = json.loads(json.dumps(base["payload"]))
    st_list = [s for s in payload["stages"] if s.get("key") != "SHARIA_REVIEW"]
    at = next(i for i, s in enumerate(st_list) if s.get("key") == "APPROVAL")
    st_list.insert(at, stage_block)
    payload["stages"] = st_list
    return base, payload


def t1_workflow_pack(wf):
    print("\n-- [T1] the SHARIA_REVIEW stage: config validation, then the signed version --")
    base, good = workflow_with(wf["stage"])
    code = base["code"]
    for label, mutate in (("a minQuorum of 1", lambda a: a.update(minQuorum=1)),
                          ("an unknown approval action", lambda a: a.update(action="IMAM_VOTE"))):
        stage = json.loads(json.dumps(wf["stage"]))
        mutate(stage["approval"])
        _, bad = workflow_with(stage)
        st, b = draft("WORKFLOW_DEFINITION", code, bad, "e2e_islamic_finance: malformed approval")
        check(f"[T1] a stage approval with {label} is refused at draft (400)", st == 400 and "approval" in msg(b),
              f"{st} {msg(b)[:300]}")
    # the signed version
    d = must(*draft("WORKFLOW_DEFINITION", code, good, wf["rationale"]), "draft SHARIA_REVIEW workflow")
    st, b = sign(d)
    check("[T1] the WORKFLOW_DEFINITION with SHARIA_REVIEW activates on the dual sign-off",
          st == 200 and (b or {}).get("active"), f"{st} {msg(b)[:300]}")
    # the sign-off re-runs the rule: a draft whose stored payload was made malformed is 409 at sign-off
    for label, mutate in (("a minQuorum of 1", lambda a: a.update(minQuorum=1)),
                          ("an unknown approval action", lambda a: a.update(action="IMAM_VOTE"))):
        d2 = must(*draft("WORKFLOW_DEFINITION", code, good, "e2e_islamic_finance: sign-off probe"), "probe draft")
        stage = json.loads(json.dumps(wf["stage"]))
        mutate(stage["approval"])
        _, bad = workflow_with(stage)
        set_pack_payload(d2["id"], bad)
        st, b = g("POST", f"/config/api/rulepacks/{d2['id']}/signoff?control=policy", actor=POLICY)
        check(f"[T1] ...and {label} is refused at sign-off (409), nothing signed",
              st == 409 and not (next((p for p in history("WORKFLOW_DEFINITION") if p["id"] == d2["id"]), {})
                                 .get("policySignedOffBy")), f"{st} {msg(b)[:300]}")


def pricing_with(block):
    base = active("PRICING")
    payload = json.loads(json.dumps(base["payload"]))
    payload["islamic"] = block
    return base, payload


def t2_pricing_pack(pr):
    print("\n-- [T2] the PRICING `islamic` block: draft and sign-off validation, then the signed version --")
    base, good = pricing_with(pr["value"])
    code = base["code"]
    bad_block = json.loads(json.dumps(pr["value"]))
    bad_block["rateLabel"] = "INTEREST_RATE"
    bad_block["methods"]["IJARA"]["residualValueShare"] = 1.5
    _, bad = pricing_with(bad_block)
    st, b = draft("PRICING", code, bad, "e2e_islamic_finance: malformed islamic block")
    check("[T2] a malformed islamic block is refused at draft (400, naming its problems)",
          st == 400 and "islamic" in msg(b), f"{st} {msg(b)[:300]}")
    d = must(*draft("PRICING", code, good, pr["rationale"]), "draft islamic PRICING")
    st, b = sign(d)
    check("[T2] the PRICING version with the islamic block activates on the dual sign-off",
          st == 200 and (b or {}).get("active"), f"{st} {msg(b)[:300]}")
    d2 = must(*draft("PRICING", code, good, "e2e_islamic_finance: sign-off probe"), "probe draft")
    set_pack_payload(d2["id"], bad)
    st, b = g("POST", f"/config/api/rulepacks/{d2['id']}/signoff?control=policy", actor=POLICY)
    check("[T2] ...and a malformed islamic block is refused at sign-off (409), nothing signed",
          st == 409 and "islamic" in msg(b), f"{st} {msg(b)[:300]}")
    return active("PRICING")


def run():
    global STACK
    # decision's test-only opinion pause exists on this private boot only (default false; nothing shipped sets it)
    STACK = H.Stack(["config", "counterparty", "origination", "risk", "decision", "workflow", "limit", "gateway"],
                    {}, "islamic", per_service_env={"decision": {"HELIX_SHARIA_OPINION_TEST_PAUSE_ENABLED": "true"}}
                    ).start()
    F.bind(STACK, check)
    try:
        setup()
        t1_masters()
        content, wf, pr = islamic_content()
        check("the content file is the illustrative, not-loaded contract",
              content.get("contract") == "helix.jurisdiction-pack.islamic-finance/1" and content.get("illustrative")
              is True and content.get("loaded") is False, "")

        print("\n-- [T2] before the islamic block: an Islamic deal is unconfigured, a conventional one is priced --")
        conv_cp = make_party("Conventional")
        conv_ref = make_app(conv_cp, "TERM_LOAN", 3_000_000)
        rate_and_capital(conv_ref)
        must(*price(conv_ref), "conventional pricing v1")
        conv_before = risk_summary(conv_ref)
        early_cp = make_party("EarlyMurabaha")
        early_ref = make_app(early_cp, "MURABAHA", 3_000_000, tenor=12)
        rate_and_capital(early_ref)
        st, b = price(early_ref)
        check("[T2] an Islamic deal priced on a PRICING pack with no islamic block is 409 ISLAMIC_PRICING_NOT_CONFIGURED",
              st == 409 and "ISLAMIC_PRICING_NOT_CONFIGURED" in msg(b), f"{st} {msg(b)[:300]}")

        t1_workflow_pack(wf)
        pack = t2_pricing_pack(pr)

        print("\n-- [T2] the conventional deal across the PRICING version that adds islamic --")
        must(*price(conv_ref), "conventional pricing v2")
        conv_after = risk_summary(conv_ref)
        pb, pa = conv_before.get("pricing") or {}, conv_after.get("pricing") or {}
        def figures_only(bd):
            # breakdown.pricingPack is the pack's provenance ("code vN"); it names the new version by design
            return {k: v for k, v in (bd or {}).items() if k != "pricingPack"}
        check("[T2] ...the re-price names the new PRICING version as its provenance (breakdown.pricingPack)",
              (pa.get("breakdown") or {}).get("pricingPack") == f"{pack['code']} v{pack['version']}",
              str((pa.get("breakdown") or {}).get("pricingPack")))
        check("[T2] its recommendedRate, raroc, breakdown figures and capital are byte-identical, with no detail.islamic",
              all(H.canon(pb.get(k)) == H.canon(pa.get(k)) for k in ("recommendedRate", "raroc"))
              and H.canon(figures_only(pb.get("breakdown"))) == H.canon(figures_only(pa.get("breakdown")))
              and H.canon(conv_before.get("capital")) == H.canon(conv_after.get("capital"))
              and "islamic" not in (pa.get("detail") or {}),
              json.dumps({"moved": [k for k in ("recommendedRate", "raroc", "breakdown")
                                    if H.canon(pb.get(k)) != H.canon(pa.get(k))],
                          "breakdown": [{k: v for k, v in (pb.get("breakdown") or {}).items()
                                         if (pa.get("breakdown") or {}).get(k) != v},
                                        {k: v for k, v in (pa.get("breakdown") or {}).items()
                                         if (pb.get("breakdown") or {}).get(k) != v}],
                          "capital": H.canon(conv_before.get("capital")) == H.canon(conv_after.get("capital")),
                          "islamic": "islamic" in (pa.get("detail") or {})}, default=str)[:1500])

        print("\n-- [T1] the Murabaha deal: the stage is materialised, a conventional deal's flow is not --")
        main_cp = make_party("Murabaha", rm=RM_SCHOLAR)
        main_ref = make_app(main_cp, "MURABAHA", 12_000_000, tenor=12, scale=0.05)
        keys, _ = stages(main_ref)
        ckeys, _ = stages(make_app(make_party("ConvFlow"), "TERM_LOAN", 1_000_000))
        check("[T1] SHARIA_REVIEW is materialised for the Murabaha deal, after CREDIT_PROPOSAL and before APPROVAL",
              "SHARIA_REVIEW" in keys and keys.index("CREDIT_PROPOSAL") < keys.index("SHARIA_REVIEW")
              < keys.index("APPROVAL"), str(keys))
        check("[T1] ...and absent for a conventional deal", ckeys and "SHARIA_REVIEW" not in ckeys, str(ckeys))
        rate_and_capital(main_ref)
        must(*price(main_ref), "Murabaha pricing")

        print("\n-- [T2] the Murabaha's profit-rate workings --")
        pr_main = (risk_summary(main_ref).get("pricing") or {})
        isl = (pr_main.get("detail") or {}).get("islamic") or {}
        f0 = (isl.get("facilities") or [{}])[0]
        rate = pr_main.get("recommendedRate")
        exp = murabaha(12_000_000.0, rate, 12, 1) if rate is not None else {}
        diffs = same_figures(f0.get("figures") or {}, exp) if exp else ["no rate"]
        check("[T2] detail.islamic: MURABAHA, PROFIT_RATE, pinned to the signed pack, profitRate == recommendedRate",
              isl.get("contract") == "MURABAHA" and isl.get("rateLabel") == "PROFIT_RATE"
              and isl.get("packCode") == pack["code"] and isl.get("packVersion") == pack["version"]
              and isl.get("profitRate") == rate and isl.get("deterministic") is True, msg(isl)[:400])
        check("[T2] ...installment, total profit and deferred sale price recomputed here at 3 decimals (BHD)",
              f0.get("status") == "STATED" and f0.get("minorUnits") == 3 and not diffs, "; ".join(diffs))

        print("\n-- [T1] the Sharia board on the Murabaha deal --")
        before = figures(main_ref)
        st, b = convene(main_ref)
        check("[T1] convening before the price of record is accepted is 409 SHARIA_PRICING_NOT_ACCEPTED",
              st == 409 and "SHARIA_PRICING_NOT_ACCEPTED" in msg(b), f"{st} {msg(b)[:300]}")
        st, b = route(main_ref)
        check("[T1] routing before any review is 409 SHARIA_APPROVAL_REQUIRED (nothing routed)",
              st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b), f"{st} {msg(b)[:300]}")
        must(*accept(main_ref), "accept Murabaha pricing")
        before = figures(main_ref)
        st, b = convene(main_ref, actor="system.e2e")
        check("[T1] a SYSTEM principal cannot convene the board (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = convene(main_ref)
        v = verdict(main_ref)
        check("[T1] the board is convened (quorum 2, pricing id and fingerprint pinned): IN_REVIEW",
              st == 200 and v.get("status") == "IN_REVIEW" and v.get("quorum") == 2
              and v.get("pricingId") == (risk_summary(main_ref).get("pricing") or {}).get("id")
              and v.get("structureFingerprint"), f"{st} {msg(b)[:200]} {msg(v)[:300]}")
        st, b = convene(main_ref)
        check("[T1] a second round is refused while the first stands (409 SHARIA_ALREADY_CONVENED)",
              st == 409 and "SHARIA_ALREADY_CONVENED" in msg(b), f"{st} {msg(b)[:200]}")
        probe = ("INSERT INTO sharia_reviews (application_reference, round_no, stage_key, contract, quorum,"
                 " convened_by, pricing_id, pricing_accepted_by, structure_fingerprint, created_at)"
                 " VALUES (?, ?, 'SHARIA_REVIEW', 'MURABAHA', 2, 'probe', 1, 'probe', 'probe', '2026-01-01T00:00:00Z')")
        db = sqlite3.connect(os.path.join(STACK.data_dir, "decision.db"), timeout=30)
        try:
            try:
                # every NOT NULL column filled, so only the unique index can refuse it
                db.execute(probe, (main_ref, 1))
                dup = "inserted"
            except sqlite3.IntegrityError as e:
                dup = f"refused: {e}"
            try:
                # the control: the same row as the NEXT round is accepted (then rolled back, nothing kept)
                db.execute(probe, (main_ref, 2))
                ctrl = "accepted"
            except sqlite3.IntegrityError as e:
                ctrl = f"refused: {e}"
            db.rollback()
        finally:
            db.close()
        check("[T1] the unique index refuses a duplicate (reference, round) row (UNIQUE on the round columns, not a "
              "NOT NULL), and accepts the same row as the next round (rolled back)",
              dup.startswith("refused") and "UNIQUE" in dup.upper() and "round_no" in dup and ctrl == "accepted",
              f"duplicate {dup}; next round {ctrl}")
        refusals = {}
        for who in (RM_SCHOLAR, CONVENER, "cro", "system.e2e"):
            refusals[who] = opine(main_ref, who)[0]
        check("[T1] votes refused 403: the RM of record, the convener, a committee-only member (cro), a SYSTEM principal",
              all(s == 403 for s in refusals.values()), json.dumps(refusals))
        st, b = opine(main_ref, SCHOLARS[0], rationale="")
        check("[T1] a vote with no rationale is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = opine(main_ref, SCHOLARS[0], conditions=["Title passes to the bank before the sale"])
        check("[T1] the first scholar's approval is recorded", st == 200, f"{st} {msg(b)[:300]}")
        st, b = route(main_ref)
        check("[T1] one approval leaves routing at 409 SHARIA_APPROVAL_REQUIRED",
              st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b), f"{st} {msg(b)[:300]}")
        st, b = opine(main_ref, SCHOLARS[0])
        check("[T1] the same scholar cannot vote twice", st in (403, 409), f"{st} {msg(b)[:200]}")
        st, b = opine(main_ref, SCHOLARS[1])
        v = verdict(main_ref)
        check("[T1] the second approval meets the quorum: APPROVED, both opinions with rationale and conditions",
              st == 200 and v.get("status") == "APPROVED" and len(v.get("opinions") or []) == 2
              and any(o.get("conditions") for o in v.get("opinions") or []), f"{st} {msg(v)[:400]}")
        st, d = route(main_ref)
        basis = (d or {}).get("routingBasis") or {}
        if isinstance(basis, str):
            basis = json.loads(basis)
        sh = basis.get("sharia") or {}
        check("[T1] two approvals let the route through, with routingBasis.sharia (approvers, pinned pricing id)",
              st == 200 and sh.get("status") == "APPROVED" and sorted(sh.get("approvers") or []) == sorted(SCHOLARS[:2])
              and sh.get("pricingId") == v.get("pricingId"), f"{st} {msg(d)[:400]}")
        decision_mode = (d or {}).get("decisionMode")
        st, b = g("POST", f"/decision/api/decisions/{main_ref}/decide",
                  {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "scholar on the committee"},
                  actor=SCHOLARS[3])
        check("[T1] the Murabaha (sized into the committee tier) routes in COMMITTEE mode, and a Sharia-only scholar's "
              "vote on it through decision-service is 403", decision_mode == "COMMITTEE" and st == 403,
              f"mode {decision_mode}; {st} {msg(b)[:300]}")
        st_g, gate = g("GET", f"/workflow/api/workflow/instances/{main_ref}/approval-gates/APPROVAL", actor="credit.ops")
        st, b = g("POST", f"/workflow/api/workflow/instances/{main_ref}/approval-gates/APPROVAL/record",
                  {"outcome": "APPROVE", "rationale": "scholar straight on the engine"}, actor=SCHOLARS[3])
        check("[T1] ...and straight on the engine's armed credit-committee gate the scholar is 403 (the action "
              "committee-vote)", st_g == 200 and (gate or {}).get("armed") is True and st == 403
              and "committee-vote" in msg(b), f"gate {st_g} armed {(gate or {}).get('armed')}; {st} {msg(b)[:300]}")
        check("[T1] the rating, pricing and capital rows are byte-identical across every Sharia act",
              figures(main_ref) == before, "")
        fref = next((f.get("reference") for f in (g("GET", f"/origination/api/applications/{main_ref}/facilities")[1]
                                                    or []) if isinstance(f, dict)), None)
        st, b = g("POST", f"/decision/api/amendments/{main_ref}/propose",
                  {"facilityRef": fref, "newAmount": 13_000_000, "reason": "increase"}, actor="rm.user")
        st2, b2 = (0, None)
        for approver in ("credit.officer", "credit.head", "cro"):
            st2, b2 = g("POST", f"/decision/api/amendments/{(b or {}).get('id')}/approve", {"comment": "T3"},
                        actor=approver)
            if st2 != 403:
                break
        st3, av = g("GET", f"/decision/api/sharia/{main_ref}/amendments/{(b or {}).get('id')}", actor="credit.ops")
        # This deal is 12M, so ANY amendment of it is committee-class and refused first (COMMITTEE_CLASS_AMENDMENT):
        # that 409 is not the Sharia gate's. The gate's own approval 409 SHARIA_AMENDMENT_REVIEW_REQUIRED on an
        # approvable amendment is asserted by e2e_sharia_rereview; here only the proposal and the verdict are claimed.
        check("[T3] an amendment touching the Murabaha facility proposes (week 3 refused it), reads "
              "SHARIA_AMENDMENT_REVIEW_REQUIRED, and is not applied (its approval is refused, it stays PROPOSED)",
              st == 200 and st2 == 409 and st3 == 200 and (av or {}).get("refusal") == "SHARIA_AMENDMENT_REVIEW_REQUIRED"
              and (av or {}).get("amendmentStatus") == "PROPOSED",
              f"{st} {msg(b)[:200]}; {st2} {msg(b2)[:200]}; {st3} {msg(av)[:200]}")
        g("POST", f"/decision/api/amendments/{(b or {}).get('id')}/reject", {"reason": "e2e: not pursued"}, actor="cro")

        print("\n-- [T1] a dissent, a stale review, a manual advance --")
        rej_ref = make_app(make_party("MurabahaRej"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(rej_ref)
        price_accept(rej_ref)
        must(*convene(rej_ref), "convene dissent deal")
        opine(rej_ref, SCHOLARS[0])
        st, b = opine(rej_ref, SCHOLARS[2], outcome="REJECT", rationale="The promise to purchase is binding as drafted.")
        v = verdict(rej_ref)
        st2, b2 = route(rej_ref)
        check("[T1] a dissent is REJECTED and routing is 409 SHARIA_REJECTED",
              st == 200 and v.get("status") == "REJECTED" and st2 == 409 and "SHARIA_REJECTED" in msg(b2),
              f"{st} {v.get('status')} {st2} {msg(b2)[:300]}")
        st, b = opine(rej_ref, SCHOLARS[1])
        check("[T1] ...and the closed round takes no further vote (409 SHARIA_REVIEW_CLOSED)",
              st == 409 and "SHARIA_REVIEW_CLOSED" in msg(b), f"{st} {msg(b)[:200]}")
        st_sb, b_sb = send_back(rej_ref, "CREDIT_PROPOSAL")
        v = verdict(rej_ref)
        st2, b2 = route(rej_ref)
        st3, b3 = convene(rej_ref)
        check("[T1] a send-back voids the engine's round, but the dissent stands: REJECTED, routing 409 SHARIA_REJECTED, "
              "convening again 409 SHARIA_REJECTED",
              st_sb == 200 and v.get("roundVoided") is True and v.get("status") == "REJECTED"
              and st2 == 409 and "SHARIA_REJECTED" in msg(b2) and st3 == 409 and "SHARIA_REJECTED" in msg(b3),
              f"send-back {st_sb} {msg(b_sb)[:200]}; {v.get('status')} voided {v.get('roundVoided')}; route {st2} "
              f"{msg(b2)[:200]}; convene {st3} {msg(b3)[:200]}")

        stale_ref = make_app(make_party("MurabahaStale"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(stale_ref)
        price_accept(stale_ref)
        must(*convene(stale_ref), "convene stale deal")
        opine(stale_ref, SCHOLARS[0])
        opine(stale_ref, SCHOLARS[1])
        approved = verdict(stale_ref).get("status")
        price_accept(stale_ref)
        v = verdict(stale_ref)
        st, b = route(stale_ref)
        check("[T1] a re-price and re-accept after approval is STALE, and routing is 409 SHARIA_REVIEW_STALE",
              approved == "APPROVED" and v.get("status") == "STALE" and st == 409 and "SHARIA_REVIEW_STALE" in msg(b),
              f"{approved} {v.get('status')} {st} {msg(b)[:300]}")
        stale_pid = v.get("pricingId")
        st_c0, b_c0 = convene(stale_ref)
        check("[T1] ...a STALE round is not re-convened while it stands (409 SHARIA_ALREADY_CONVENED, naming the "
              "send-back as the way to the re-review)",
              st_c0 == 409 and "SHARIA_ALREADY_CONVENED" in msg(b_c0) and "STALE" in msg(b_c0), f"{st_c0} {msg(b_c0)[:300]}")
        st_sb, b_sb = send_back(stale_ref, "CREDIT_PROPOSAL")
        v = verdict(stale_ref)
        vr = v.get("voidedRound") or {}
        check("[T1] ...a send-back to before the stage voids the STALE round too: NOT_CONVENED (not STALE), voidedRound "
              "round 1 pinned to the old price, and on the PENDING stage no single convener is required",
              st_sb == 200 and v.get("status") == "NOT_CONVENED" and vr.get("roundNo") == 1
              and vr.get("pricingId") == stale_pid and vr.get("liveEntryStamp") is None
              and vr.get("reconveneOnlyBy") is None, f"send-back {st_sb} {msg(b_sb)[:200]}; {msg(v)[:500]}")
        st, b = convene(stale_ref, actor="credit.ops")
        v = verdict(stale_ref)
        cur_pid = (risk_summary(stale_ref).get("pricing") or {}).get("id")
        check("[T1] ...round 2 is convened by another WORKFLOW_ADVANCE holder on the re-accepted price (IN_REVIEW, "
              "0 of 2, pinned to the current price of record, not round 1's)",
              st == 200 and v.get("status") == "IN_REVIEW" and v.get("roundNo") == 2 and v.get("approvals") == 0
              and v.get("convenedBy") == "credit.ops" and v.get("pricingId") == cur_pid and cur_pid != stale_pid,
              f"{st} {msg(b)[:200]}; {msg(v)[:400]}; current #{cur_pid}, round 1 #{stale_pid}")
        st_a, b_a = opine(stale_ref, SCHOLARS[0])
        v1 = verdict(stale_ref)
        st_b, b_b = opine(stale_ref, SCHOLARS[1])
        v2 = verdict(stale_ref)
        st, d = route(stale_ref)
        basis = (d or {}).get("routingBasis") or {}
        if isinstance(basis, str):
            basis = json.loads(basis)
        sh = basis.get("sharia") or {}
        check("[T1] ...the votes count in round 2 only: one opinion is 1 of 2 (round 1's two approvals carry nothing), "
              "two are APPROVED on round 2, and the deal routes on round 2 and the re-accepted price",
              st_a == 200 and v1.get("approvals") == 1 and v1.get("approvers") == [SCHOLARS[0]]
              and v1.get("status") == "IN_REVIEW" and st_b == 200 and v2.get("status") == "APPROVED"
              and v2.get("roundNo") == 2 and st == 200 and sh.get("roundNo") == 2 and sh.get("pricingId") == cur_pid,
              f"{st_a} {msg(b_a)[:200]}; {msg(v1)[:300]}; {st_b} {msg(b_b)[:200]}; {v2.get('status')}; "
              f"route {st} {msg(d)[:300]}")

        man_ref = make_app(make_party("MurabahaManual"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(man_ref)
        price_accept(man_ref)
        keys, view = stages(man_ref)
        adv = []
        for s in view.get("stages") or []:
            if s.get("stageKey") == "SHARIA_REVIEW":
                break
            if s.get("status") not in ("COMPLETE", "SKIPPED") and s.get("humanGate"):
                adv.append((s["stageKey"], g("POST", f"/workflow/api/workflow/instances/{man_ref}/advance",
                                             {"stageKey": s["stageKey"], "note": "e2e"}, actor="credit.officer")[0]))
        st_adv, b_adv = g("POST", f"/workflow/api/workflow/instances/{man_ref}/advance",
                          {"stageKey": "SHARIA_REVIEW", "note": "manual advance"}, actor="credit.officer")
        st, b = route(man_ref)
        check("[T1] a manual advance of SHARIA_REVIEW does not satisfy routing (409 SHARIA_APPROVAL_REQUIRED)",
              st_adv == 200 and st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b),
              f"advance {st_adv} {msg(b_adv)[:200]} (earlier {adv}); route {st} {msg(b)[:200]}")

        print("\n-- [T1] the engine's own gate: the declared action, and votes that bypass decision-service --")
        dir_ref = make_app(make_party("MurabahaDirect", rm=RM_SCHOLAR), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(dir_ref)
        price_accept(dir_ref)
        must(*convene(dir_ref), "convene direct-vote deal")
        gates = f"/workflow/api/workflow/instances/{dir_ref}/approval-gates"
        rec = f"{gates}/SHARIA_REVIEW/record"
        st, b = g("POST", rec, {"outcome": "APPROVE", "rationale": "committee member on the Sharia stage"}, actor="cro")
        check("[T1] a committee-only member (cro) straight on the engine's SHARIA_REVIEW gate is 403 "
              "SHARIA_VOTE_THROUGH_DECISION_ONLY (week 4: the engine takes a Sharia vote only through decision-service)",
              st == 403 and "SHARIA_VOTE_THROUGH_DECISION_ONLY" in msg(b), f"{st} {msg(b)[:300]}")
        st, b = g("POST", rec, {"outcome": "APPROVE", "rationale": "committee member on the Sharia stage",
                                "onBehalfOf": "cro"}, actor=F.RECORDER)
        check("[T1] ...and recorded on behalf of cro by decision-service's principal it is 403 (the declared action "
              "sharia-board-vote, checked on the scholar)", st == 403 and "sharia-board-vote" in msg(b),
              f"{st} {msg(b)[:300]}")
        st, b = g("POST", gates, {"stageKey": "SHARIA_REVIEW", "quorum": 1, "excludedActor": None,
                                  "note": "e2e: below the declared minimum"}, actor=CONVENER)
        check("[T1] the engine refuses to open the SHARIA_REVIEW gate below its declared minimum quorum (409)",
              st == 409 and "minimum quorum" in msg(b), f"{st} {msg(b)[:300]}")
        st_r, b_r = g("POST", gates, {"stageKey": "SHARIA_REVIEW", "quorum": 4, "excludedActor": None,
                                      "note": "e2e: the convener re-arms the empty round without the exclusion"},
                      actor=CONVENER)
        st0, b0 = opine(dir_ref, SCHOLARS[0])
        refused = {}
        for who in (CONVENER, RM_SCHOLAR, SCHOLARS[3]):
            st_d, b_d = g("POST", rec, {"outcome": "APPROVE"}, actor=who)
            refused[who] = st_d if st_d != 403 or "SHARIA_VOTE_THROUGH_DECISION_ONLY" in msg(b_d) else -403
        st_g0, gate0 = g("GET", f"{gates}/SHARIA_REVIEW", actor="credit.ops")
        check("[T1] week 4: votes cast straight on the engine's SHARIA_REVIEW gate (the convener, the RM of record, a "
              "scholar) are each 403 SHARIA_VOTE_THROUGH_DECISION_ONLY and write nothing",
              all(v_ == 403 for v_ in refused.values())
              and [a.get("approver") for a in (gate0 or {}).get("recordedApprovals") or []] == [SCHOLARS[0]],
              f"{refused}; {msg(gate0)[:300]}")
        # Engine-only votes (no decision projection) planted the one way the engine takes them now: the recorder on
        # the person's behalf. They stand for a week-3 direct vote and for a raced engine write.
        direct = {}
        for who in (CONVENER, RM_SCHOLAR, SCHOLARS[3]):
            direct[who] = F.engine_vote(dir_ref, who, "APPROVE")[0]
        st_g, gate = g("GET", f"{gates}/SHARIA_REVIEW", actor="credit.ops")
        v = verdict(dir_ref)
        unc = [u.get("voter") for u in v.get("uncountedEngineVotes") or []]
        check("[T1] engine-only votes (the convener after re-arming the round without the exclusion, the RM of record, "
              "a scholar; no decision opinion) are listed, never counted, even when they meet the engine's own quorum",
              st_r == 200 and st0 == 200 and all(s_ == 200 for s_ in direct.values())
              and (gate or {}).get("stageStatus") == "COMPLETE" and v.get("status") == "IN_REVIEW"
              and v.get("approvals") == 1 and v.get("approvers") == [SCHOLARS[0]]
              and unc == [CONVENER, RM_SCHOLAR, SCHOLARS[3]] and "send-back" in str(v.get("reason")),
              f"re-arm {st_r} {msg(b_r)[:200]}; opinion {st0} {msg(b0)[:200]}; direct {direct}; "
              f"engine {(gate or {}).get('stageStatus')}; {msg(v)[:500]}")
        st, b = route(dir_ref)
        check("[T1] ...so routing stays 409 SHARIA_APPROVAL_REQUIRED", st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = opine(dir_ref, SCHOLARS[1])
        check("[T1] ...and the engine's completed round takes no further opinion (409), nothing projected",
              st == 409 and verdict(dir_ref).get("approvals") == 1, f"{st} {msg(b)[:300]}")

        print("\n-- [T1] a send-back voids the round; the board is convened again --")
        st_sb, b_sb = send_back(dir_ref, "SHARIA_REVIEW")
        v = verdict(dir_ref)
        vr = v.get("voidedRound") or {}
        st, b = route(dir_ref)
        check("[T1] after a send-back to the stage the round reads voided: NOT_CONVENED, voidedRound (round 1, its "
              "opinion listed), nothing counted, routing 409 SHARIA_APPROVAL_REQUIRED",
              st_sb == 200 and v.get("status") == "NOT_CONVENED" and v.get("roundVoided") is True
              and vr.get("roundNo") == 1 and vr.get("liveEntryStamp") is not None and vr.get("liveEntryStamp") != vr.get("entryStamp")
              and [o.get("voter") for o in vr.get("opinions") or []] == [SCHOLARS[0]]
              and v.get("approvals") == 0 and not v.get("opinions") and v.get("quorum") is None
              and "voided" in str(v.get("reason")) and st == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b),
              f"send-back {st_sb} {msg(b_sb)[:200]}; {msg(v)[:600]}; route {st} {msg(b)[:200]}")
        st, b = opine(dir_ref, SCHOLARS[1])
        st_g, gate = g("GET", f"{gates}/SHARIA_REVIEW", actor="credit.ops")
        check("[T1] ...an opinion on the voided round is 409 SHARIA_ROUND_VOIDED before the engine write",
              st == 409 and "SHARIA_ROUND_VOIDED" in msg(b) and st_g == 200
              and not (gate or {}).get("recordedApprovals"), f"{st} {msg(b)[:300]}; engine round {msg(gate)[:300]}")
        st_e, b_e = g("POST", gates, {"stageKey": "SHARIA_REVIEW", "quorum": 2, "excludedActor": "credit.ops",
                                      "note": "e2e: another convener on the re-entered stage"}, actor="credit.ops")
        st, b = convene(dir_ref, actor="credit.ops")
        v = verdict(dir_ref)
        vr = v.get("voidedRound") or {}
        st_g, gate = g("GET", f"{gates}/SHARIA_REVIEW", actor="credit.ops")
        check("[T1] ...on the re-entered stage only the workflow's last convener may convene round 2: the engine "
              "refuses another WORKFLOW_ADVANCE holder (403), the verdict names the convener before the click "
              "(voidedRound.reconveneOnlyBy, the reason), and decision refuses the convening 403 naming them, nothing "
              "convened",
              st_e == 403 and "only its convener" in msg(b_e) and (gate or {}).get("lastConvener") == CONVENER
              and vr.get("liveStageStatus") == "IN_PROGRESS" and vr.get("engineConvener") == CONVENER
              and vr.get("reconveneOnlyBy") == CONVENER and f"only by '{CONVENER}'" in str(v.get("reason"))
              and st == 403 and CONVENER in msg(b) and "nothing was convened" in msg(b)
              and v.get("status") == "NOT_CONVENED" and vr.get("roundNo") == 1,
              f"engine {st_e} {msg(b_e)[:200]}; gate lastConvener {(gate or {}).get('lastConvener')}; convene {st} "
              f"{msg(b)[:300]}; {msg(v)[:500]}")
        st, b = convene(dir_ref)
        v = verdict(dir_ref)
        st2, b2 = convene(dir_ref)
        check("[T1] ...convening again opens round 2 on the re-entered stage (IN_REVIEW, 0 of 2), and a third "
              "convening is refused while round 2 stands",
              st == 200 and v.get("status") == "IN_REVIEW" and v.get("roundNo") == 2 and v.get("quorum") == 2
              and v.get("approvals") == 0 and not v.get("uncountedEngineVotes") and "voidedRound" not in v
              and st2 == 409 and "SHARIA_ALREADY_CONVENED" in msg(b2),
              f"{st} {msg(b)[:200]}; {msg(v)[:400]}; again {st2} {msg(b2)[:200]}")
        st_a, b_a = opine(dir_ref, SCHOLARS[0])
        st_b, b_b = opine(dir_ref, SCHOLARS[1])
        v = verdict(dir_ref)
        st, d = route(dir_ref)
        basis = (d or {}).get("routingBasis") or {}
        if isinstance(basis, str):
            basis = json.loads(basis)
        sh = basis.get("sharia") or {}
        check("[T1] ...a scholar who opined in the voided round opines again in round 2; two approvals route on round 2",
              st_a == 200 and st_b == 200 and v.get("status") == "APPROVED" and v.get("roundNo") == 2
              and st == 200 and sh.get("roundNo") == 2 and sorted(sh.get("approvers") or []) == sorted(SCHOLARS[:2]),
              f"{st_a} {msg(b_a)[:200]}; {st_b} {msg(b_b)[:200]}; {v.get('status')}; route {st} {msg(d)[:400]}")
        print("\n-- [T1] the race on the real opinion path: a send-back re-enters the stage while an opinion is recorded --")
        race_ref = make_app(make_party("MurabahaRace"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(race_ref)
        price_accept(race_ref)
        must(*convene(race_ref), "convene race deal")
        must(*opine(race_ref, SCHOLARS[0]), "race deal: round 1, first approval")
        # SCHOLARS[2]'s opinion passes every check on round 1 (IN_REVIEW, 1 of 2) and is held before its engine write;
        # meanwhile round 1 is approved and the workflow is sent back to the stage, which enters it again.
        t, box = opine_held(race_ref, SCHOLARS[2])
        must(*opine(race_ref, SCHOLARS[1]), "race deal: round 1, second approval")
        st_sb, b_sb = send_back(race_ref, "SHARIA_REVIEW")
        st_x, b_x = release_held(race_ref, t, box)
        rec = (b_x or {}).get("recorded") or {}
        ev = opinion_event(race_ref, SCHOLARS[2])
        det = ev.get("detail") or {}
        v = verdict(race_ref)
        vr = v.get("voidedRound") or {}
        check("[T1] the race on the real path: an approval that passed round 1's check while a send-back re-entered the "
              "stage is 200, recorded by the workflow on the new entry (recorded.roundVoidedWhileGiven, the note: it "
              "counts only on that entry and those pins), its SHARIA_OPINION_RECORDED audit names both entry stamps, "
              "round 1 reads voided and the approval is held on the new entry on the same pins",
              st_sb == 200 and st_x == 200 and rec.get("roundVoidedWhileGiven") is True and rec.get("roundNo") == 1
              and rec.get("voter") == SCHOLARS[2] and "counts only in a round convened on that same entry" in str(rec.get("note"))
              and det.get("roundVoidedWhileGiven") is True and det.get("roundEntryStamp") is not None
              and det.get("roundEntryStamp") == vr.get("entryStamp") and det.get("engineEntryStamp") == vr.get("liveEntryStamp")
              and det.get("engineEntryStamp") != det.get("roundEntryStamp") and rec.get("engineEntryStamp") == vr.get("liveEntryStamp")
              and "voided as it was given" in str(ev.get("summary"))
              and v.get("status") == "NOT_CONVENED" and vr.get("roundNo") == 1
              and [(h.get("voter"), h.get("samePins")) for h in vr.get("heldOnEntry") or []] == [(SCHOLARS[2], True)]
              and "counts in the round convened on that entry" in str(v.get("reason")),
              f"send-back {st_sb} {msg(b_sb)[:200]}; opinion {st_x} {msg(rec)[:400]}; audit {msg(ev)[:400]}; {msg(v)[:600]}")
        st_c, b_c = convene(race_ref)
        v = verdict(race_ref)
        st_again, b_again = opine(race_ref, SCHOLARS[2])
        check("[T1] ...it counts in round 2, convened on that entry on the same pins (1 of 2, nothing uncounted); the "
              "scholar does not give it again",
              st_c == 200 and v.get("status") == "IN_REVIEW" and v.get("roundNo") == 2 and v.get("approvals") == 1
              and v.get("approvers") == [SCHOLARS[2]] and not v.get("uncountedEngineVotes") and st_again in (403, 409),
              f"convene {st_c} {msg(b_c)[:200]}; {msg(v)[:400]}; again {st_again} {msg(b_again)[:200]}")
        # The dissent race, on a round the real race can reach: round 2 IN_REVIEW (1 of 2) when the dissent is checked;
        # round 2 is then approved and the stage entered again before its engine write.
        t, box = opine_held(race_ref, SCHOLARS[1], outcome="REJECT", rationale="The promise to purchase is binding as drafted.")
        must(*opine(race_ref, SCHOLARS[0]), "race deal: round 2, second approval")
        v_appr = verdict(race_ref)
        st_sb, b_sb = send_back(race_ref, "SHARIA_REVIEW")
        st_v, eid = engine_vote(race_ref, SCHOLARS[3], "DECLINE")
        v_engine_only = verdict(race_ref)
        st_x, b_x = release_held(race_ref, t, box)
        rec = (b_x or {}).get("recorded") or {}
        det = (opinion_event(race_ref, SCHOLARS[1]).get("detail") or {})
        v = verdict(race_ref)
        st_c, b_c = convene(race_ref)
        st_r, b_r = route(race_ref)
        check("[T1] a dissent that passed round 2's check (1 of 2) while round 2 was approved and the stage re-entered is "
              "200 on the new entry (recorded.roundVoidedWhileGiven, the dissent-stands note, both entry stamps "
              "audited) and stands: REJECTED with standingDissents [the dissenter] only — an engine-only dissent on that "
              "entry never counts (the voided round read NOT_CONVENED with it) — convening round 3 and routing 409 "
              "SHARIA_REJECTED",
              v_appr.get("status") == "APPROVED" and st_sb == 200 and st_v == 200 and eid is not None
              and v_engine_only.get("status") == "NOT_CONVENED" and st_x == 200
              and rec.get("roundVoidedWhileGiven") is True and "The dissent stands all the same" in str(rec.get("note"))
              and det.get("roundVoidedWhileGiven") is True and det.get("engineEntryStamp") != det.get("roundEntryStamp")
              and v.get("status") == "REJECTED" and v.get("roundVoided") is True and v.get("dissents") == 1
              and [(x.get("voter"), x.get("rationale")) for x in v.get("standingDissents") or []]
              == [(SCHOLARS[1], "The promise to purchase is binding as drafted.")]
              and st_c == 409 and "SHARIA_REJECTED" in msg(b_c) and st_r == 409 and "SHARIA_REJECTED" in msg(b_r),
              f"approved {v_appr.get('status')}; send-back {st_sb} {msg(b_sb)[:200]}; engine vote {st_v} #{eid}; "
              f"engine-only {v_engine_only.get('status')}; opinion {st_x} {msg(rec)[:300]}; {msg(v)[:500]}; "
              f"convene {st_c} {msg(b_c)[:200]}; route {st_r} {msg(b_r)[:200]}")

        print("\n-- [T1] an approval given on one round's pins never counts toward a round on other pins --")
        pa_ref = make_app(make_party("MurabahaPinsA"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(pa_ref)
        price_accept(pa_ref)
        must(*convene(pa_ref), "convene pins deal A")
        must(*opine(pa_ref, SCHOLARS[0]), "pins deal A: round 1, first approval")
        p1 = pricing_id(pa_ref)
        t, box = opine_held(pa_ref, SCHOLARS[2])
        must(*opine(pa_ref, SCHOLARS[1]), "pins deal A: round 1, second approval")
        must(*send_back(pa_ref, "SHARIA_REVIEW"), "pins deal A: send back to the stage")
        st_x, b_x = release_held(pa_ref, t, box)
        price_accept(pa_ref)  # the RM re-prices and the price is re-accepted (not workflow-gated)
        p2 = pricing_id(pa_ref)
        v = verdict(pa_ref)
        vr = v.get("voidedRound") or {}
        st_c, b_c = convene(pa_ref)
        v_after = verdict(pa_ref)
        check("[T1] the race, then a re-price and re-accept: the approval held on the stage's entry was given on round "
              "1's price, so the verdict names it (heldOnEntry samePins false, the reason) and convening round 2 there "
              "on the new price is 409 SHARIA_ENTRY_HOLDS_OTHER_PINS naming the send-back to before the stage; nothing "
              "convened",
              st_x == 200 and p1 is not None and p2 is not None and p2 != p1 and v.get("status") == "NOT_CONVENED"
              and [(h.get("voter"), h.get("samePins")) for h in vr.get("heldOnEntry") or []] == [(SCHOLARS[2], False)]
              and f"#{p1}, not #{p2}" in str((vr.get("heldOnEntry") or [{}])[0].get("reason"))
              and "send-back of the workflow to before the SHARIA_REVIEW stage" in str(v.get("reason"))
              and st_c == 409 and "SHARIA_ENTRY_HOLDS_OTHER_PINS" in msg(b_c) and SCHOLARS[2] in msg(b_c)
              and "before the SHARIA_REVIEW stage" in msg(b_c) and "Nothing was convened" in msg(b_c)
              and (v_after.get("voidedRound") or {}).get("roundNo") == 1,
              f"opinion {st_x} {msg(b_x)[:200]}; #{p1} -> #{p2}; {msg(v)[:600]}; convene {st_c} {msg(b_c)[:300]}")
        st_sb, b_sb = send_back(pa_ref, "CREDIT_PROPOSAL")
        st_c, b_c = convene(pa_ref, actor="credit.ops")
        st_a, b_a = opine(pa_ref, SCHOLARS[2])
        st_b, b_b = opine(pa_ref, SCHOLARS[0])
        v = verdict(pa_ref)
        st_r, d = route(pa_ref)
        sh = sharia_basis(d)
        check("[T1] ...a send-back to before the stage opens a fresh entry: round 2 is convened there on the new price, "
              "the scholar whose approval was held on round 1's price gives it afresh, and two approvals route on round "
              "2 and the new price",
              st_sb == 200 and st_c == 200 and st_a == 200 and st_b == 200 and v.get("status") == "APPROVED"
              and v.get("roundNo") == 2 and v.get("pricingId") == p2
              and sorted(v.get("approvers") or []) == sorted([SCHOLARS[0], SCHOLARS[2]])
              and st_r == 200 and sh.get("roundNo") == 2 and sh.get("pricingId") == p2,
              f"send-back {st_sb} {msg(b_sb)[:200]}; convene {st_c} {msg(b_c)[:200]}; {st_a} {msg(b_a)[:200]}; "
              f"{st_b} {msg(b_b)[:200]}; {msg(v)[:400]}; route {st_r} {msg(d)[:300]}")

        pb_ref = make_app(make_party("MurabahaPinsB"), "MURABAHA", 2_000_000, tenor=12)
        rate_and_capital(pb_ref)
        price_accept(pb_ref)
        must(*convene(pb_ref), "convene pins deal B")
        must(*opine(pb_ref, SCHOLARS[0]), "pins deal B: round 1, first approval")
        p1 = pricing_id(pb_ref)
        t, box = opine_held(pb_ref, SCHOLARS[2])
        must(*opine(pb_ref, SCHOLARS[1]), "pins deal B: round 1, second approval")
        must(*send_back(pb_ref, "SHARIA_REVIEW"), "pins deal B: send back to the stage")
        price_accept(pb_ref)
        p2 = pricing_id(pb_ref)
        st_c, b_c = convene(pb_ref)  # the held approval has not landed yet, so the round opens on the new price
        st_x, b_x = release_held(pb_ref, t, box)
        v1 = verdict(pb_ref)
        unc = v1.get("uncountedEngineVotes") or []
        st_a, b_a = opine(pb_ref, SCHOLARS[0])
        v2 = verdict(pb_ref)
        st_r, b_r = route(pb_ref)
        st_again, b_again = opine(pb_ref, SCHOLARS[2])
        check("[T1] the race landing after round 2 was convened on the new price: the approval given on round 1's price "
              "is listed as not counted (OTHER_PINS, the reason naming both prices and the send-back), so one more "
              "approval leaves round 2 at 1 of 2 and routing 409 SHARIA_APPROVAL_REQUIRED",
              p2 != p1 and st_c == 200 and st_x == 200 and ((b_x or {}).get("recorded") or {}).get("roundVoidedWhileGiven") is True
              and v1.get("roundNo") == 2 and v1.get("pricingId") == p2 and v1.get("approvals") == 0
              and [(u.get("voter"), u.get("basis"), u.get("givenInRound")) for u in unc] == [(SCHOLARS[2], "OTHER_PINS", 1)]
              and f"#{p1}, not #{p2}" in str(unc[0].get("reason")) and "send-back of the workflow to before the stage"
              in str(unc[0].get("reason"))
              and st_a == 200 and v2.get("status") == "IN_REVIEW" and v2.get("approvals") == 1
              and v2.get("approvers") == [SCHOLARS[0]] and st_r == 409 and "SHARIA_APPROVAL_REQUIRED" in msg(b_r)
              and st_again in (403, 409),
              f"#{p1} -> #{p2}; convene {st_c} {msg(b_c)[:200]}; opinion {st_x} {msg(b_x)[:200]}; {msg(v1)[:500]}; "
              f"{st_a} {msg(b_a)[:200]}; {msg(v2)[:300]}; route {st_r} {msg(b_r)[:200]}; again {st_again}")
        # The stage closed again on its current entry: votes cast on the engine meet its quorum after the void.
        st_sb, b_sb = send_back(pb_ref, "SHARIA_REVIEW")
        direct = [engine_vote(pb_ref, who, "APPROVE")[0] for who in (SCHOLARS[1], SCHOLARS[3])]
        v = verdict(pb_ref)
        vr = v.get("voidedRound") or {}
        st_c, b_c = convene(pb_ref)
        check("[T1] a voided round on a stage the workflow closed again on its current entry: stageClosed, the reason "
              "names the send-back that re-opens it (never 'convened again' as if open), and convening there is 409",
              st_sb == 200 and direct == [200, 200] and v.get("status") == "NOT_CONVENED" and vr.get("roundNo") == 2
              and vr.get("stageClosed") is True and vr.get("liveStageStatus") == "COMPLETE"
              and "opens no new round there" in str(v.get("reason")) and vr.get("reconveneOnlyBy") is None
              and st_c == 409 and "closed stage" in msg(b_c),
              f"send-back {st_sb} {msg(b_sb)[:200]}; direct {direct}; {msg(v)[:500]}; convene {st_c} {msg(b_c)[:300]}")

        v_main = verdict(main_ref)
        check("[T1] the verdict states the RM of record (for the screen's reason before the click)",
              v_main.get("rmOfRecord") == RM_SCHOLAR, msg(v_main)[:300])

        print("\n-- [T1] a conventional sublimit under an Islamic line is a mixed deal --")
        sub_ref = make_app(make_party("MurabahaSub"), "MURABAHA", 2_000_000, tenor=12)
        facs = g("GET", f"/origination/api/applications/{sub_ref}/facilities")[1] or []
        fid = next((f.get("id") for f in facs if isinstance(f, dict)), None)
        st_s, b_s = g("POST", f"/origination/api/applications/facilities/{fid}/sublimits",
                      {"code": "OD", "productType": "OVERDRAFT", "amount": 200_000, "currency": "BHD", "tenorMonths": 12,
                       "purpose": "interest-bearing overdraft"}, actor="rm.user")
        rate_and_capital(sub_ref)  # a confirmed rating, so routing reaches the Sharia gate (a mixed deal cannot price)
        v = verdict(sub_ref)
        st, b = route(sub_ref)
        check("[T1] a Murabaha line with an OVERDRAFT sublimit reads ISLAMIC_DEAL_MIXED and routing is 409",
              st_s == 200 and v.get("refusal") == "ISLAMIC_DEAL_MIXED" and st == 409 and "ISLAMIC_DEAL_MIXED" in msg(b),
              f"sublimit {st_s} {msg(b_s)[:200]}; {msg(v)[:200]}; {st} {msg(b)[:200]}")

        print("\n-- [T1] a conventional deal routes with no sharia key --")
        rate_and_capital(conv_ref)  # a fresh rating (pricing above already ran)
        must(*price(conv_ref), "conventional pricing")
        must(*accept(conv_ref), "conventional accept")
        cv = verdict(conv_ref)
        st, d = route(conv_ref)
        basis = (d or {}).get("routingBasis") or {}
        if isinstance(basis, str):
            basis = json.loads(basis)
        check("[T1] the conventional deal's verdict is NOT_APPLICABLE and it routes with no `sharia` key",
              cv.get("status") == "NOT_APPLICABLE" and st == 200 and "sharia" not in basis,
              f"{cv.get('status')} {st} {msg(d)[:300]}")

        print("\n-- [T2] Ijara, Musharaka and a mixed deal --")
        ij_ref = make_app(make_party("Ijara"), "IJARA", 4_000_000, tenor=36)
        rate_and_capital(ij_ref)
        must(*price(ij_ref), "Ijara pricing")
        p = risk_summary(ij_ref).get("pricing") or {}
        f = (((p.get("detail") or {}).get("islamic") or {}).get("facilities") or [{}])[0]
        exp = ijara(4_000_000.0, p.get("recommendedRate"), 36, 3, 0.10)
        diffs = same_figures(f.get("figures") or {}, exp)
        check("[T2] an Ijara rental (quarterly, 10% residual balloon) is recomputed here at 3 decimals",
              f.get("contract") == "IJARA" and f.get("status") == "STATED" and not diffs, "; ".join(diffs) or msg(f)[:300])
        mu_ref = make_app(make_party("Musharaka"), "MUSHARAKA", 4_000_000, tenor=36)
        rate_and_capital(mu_ref)
        must(*price(mu_ref), "Musharaka pricing")
        p = risk_summary(mu_ref).get("pricing") or {}
        f = (((p.get("detail") or {}).get("islamic") or {}).get("facilities") or [{}])[0]
        check("[T2] a Musharaka's profit-sharing ratio is NOT_STATED (null, never 0), the profit rate the rate of record",
              f.get("status") == "NOT_STATED" and "profitSharingRatio" in (f.get("notStated") or [])
              and (f.get("figures") or {}).get("profitSharingRatio") is None
              and (f.get("inputs") or {}).get("expectedProfitRate") == p.get("recommendedRate"), msg(f)[:300])
        mx_ref = make_app(make_party("Mixed"), "MURABAHA", 2_000_000, tenor=12)
        must(*g("POST", f"/origination/api/applications/{mx_ref}/facilities",
                {"facilityType": "TERM_LOAN", "amount": 500_000, "currency": "BHD", "tenorMonths": 36,
                 "purpose": "Capex"}, actor="rm.user"), "add conventional facility")
        rate_and_capital(mx_ref)
        st, b = price(mx_ref)
        st2, b2 = route(mx_ref)
        check("[T2] a deal mixing Islamic and conventional facilities: pricing 409 ISLAMIC_DEAL_MIXED, routing 409 too",
              st == 409 and "ISLAMIC_DEAL_MIXED" in msg(b) and st2 == 409 and "ISLAMIC_DEAL_MIXED" in msg(b2),
              f"{st} {msg(b)[:200]} / {st2} {msg(b2)[:200]}")

        print("\n-- [T1] the workflow engine down (the last section): a failed read is stated as a read --")
        stop_service("workflow")
        st, b = g("GET", f"/decision/api/sharia/{main_ref}", actor="credit.ops")
        vm = verdict(man_ref)
        check("[T1] with the workflow engine down, a convened deal's verdict is 502 naming the failed READ, never 'the "
              "action was NOT recorded' (an act's read-back quotes it), and an unconvened deal states its stage unread "
              "with the same read failure",
              st == 502 and "could not read the approval gate" in msg(b) and "NOT recorded" not in msg(b)
              and vm.get("status") == "NOT_CONVENED" and vm.get("stageInFlow") is None
              and "could not read the approval gate" in str(vm.get("stageInFlowReason"))
              and "NOT recorded" not in str(vm.get("stageInFlowReason")),
              f"{st} {msg(b)[:300]}; {msg(vm)[:400]}")
    finally:
        STACK.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
