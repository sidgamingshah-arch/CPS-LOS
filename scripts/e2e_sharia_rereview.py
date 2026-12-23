#!/usr/bin/env python3
"""
Theme T, week 4 (T3): a Sharia re-review after the credit decision is a decision-local round N+1, on a PRIVATE stack
(scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports), driven through its private gateway.

  - a decided deal's verdict keeps the week-3 shape (no standingRound / localRounds key) until a local round exists;
  - an amendment touching an Islamic facility is PROPOSED, and its approval is 409 SHARIA_AMENDMENT_REVIEW_REQUIRED
    until its own AMENDMENT round is APPROVED on unmoved pins; then it applies and that round is the deal's standing
    round; a conventional amendment is unchanged (NOT_APPLICABLE, approved as before);
  - convening: X-Actor 400, WORKFLOW_ADVANCE (403 without), one open round per deal (409 SHARIA_ROUND_OPEN), an
    amendment that is not PROPOSED (409 SHARIA_AMENDMENT_CLOSED), a Murabaha with a live commodity trade (409
    MURABAHA_TRADE_EXISTS, at the proposal and at the convene; a REJECTED trade does not block);
  - opinions: the round number must be the latest (409 SHARIA_ROUND_MOVED), never the convener, the RM of record or
    the amendment's proposer (403), closed at quorum or at the first dissent (409 SHARIA_REVIEW_CLOSED);
  - concessions are pinned: an approved concession makes the review STALE (an amendment round, the standing round, a
    week-3 row that pinned none); the amendment's approval is then 409 SHARIA_REVIEW_STALE;
  - the re-review: only after a DECIDED decision (409 SHARIA_REREVIEW_BEFORE_DECISION), only on a STALE verdict (409
    SHARIA_REREVIEW_NOT_NEEDED); its dissent rejects the deal (and a further re-review is 409 SHARIA_REJECTED);
  - an amendment round, too, only after a DECIDED decision (409 SHARIA_REREVIEW_BEFORE_DECISION, nothing recorded);
    and before the decision a local round (planted) never blocks the workflow's convene: a send-back voids the
    lifecycle round and the board re-convened there reaches APPROVED;
  - SHARIA_REVIEW_POLICY is refused at submit for a bad shape; absent it reads BUILT_IN_DEFAULT; with
    rereviewScholarsMustDiffer true a scholar of the standing round is 403;
  - with risk-service down the verdict and the amendment's verdict are 502 (never read as unmoved);
  - the rating, pricing and capital rows are byte-identical across every Sharia act.

Run:  python3 scripts/e2e_sharia_rereview.py        (needs the jars: mvn -DskipTests clean package)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import msg, g, must, figures  # noqa: E402

R = H.Results()
S = "/decision/api/sharia"
A1, A2, A3, A4 = F.SCHOLARS
CONV = F.CONVENER
PROPOSER = F.RM_SCHOLAR     # RM + SHARIA_BOARD: proposes the amendments, so is refused an opinion on them
APPROVERS = ["credit.officer", "credit.head", "cro"]


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def propose(ref, fref, tenor, actor=PROPOSER):
    return g("POST", f"/decision/api/amendments/{ref}/propose",
             {"facilityRef": fref, "newTenorMonths": tenor, "reason": "Theme T3 e2e: tenor"}, actor=actor)


def approve_amendment(aid):
    """Approve as the first approver the authority admits (a 403 is the authority's, tried with the next)."""
    st, b = 0, None
    for who in APPROVERS:
        st, b = g("POST", f"/decision/api/amendments/{aid}/approve", {"comment": "Theme T3 e2e"}, actor=who)
        if st != 403:
            return st, b
    return st, b


def amendment_status(ref, aid):
    st, rows = g("GET", f"/decision/api/amendments/{ref}")
    return next((r.get("status") for r in (rows or []) if isinstance(r, dict) and r.get("id") == aid), None)


def convene_amendment(ref, aid, actor=CONV):
    return g("POST", f"{S}/{ref}/amendments/{aid}/convene", {"note": "e2e"}, actor=actor)


def rereview(ref, actor=CONV):
    return g("POST", f"{S}/{ref}/rereview", {"note": "e2e"}, actor=actor)


def opine(ref, actor, outcome="APPROVE", round_no=None, rationale="The amended structure is permissible."):
    body = {"outcome": outcome, "rationale": rationale, "conditions": []}
    if round_no is not None:
        body["roundNo"] = round_no
    return g("POST", f"{S}/{ref}/opinions", body, actor=actor)


def amendment_verdict(ref, aid):
    st, v = g("GET", f"{S}/{ref}/amendments/{aid}", actor="credit.ops")
    return st, (v if isinstance(v, dict) else {})


def concession(ref):
    """A concession ABOVE the recommended rate: no concession, so risk-service APPROVES it at once."""
    rate = (F.risk_summary(ref).get("pricing") or {}).get("recommendedRate")
    return must(*g("POST", f"/risk/api/risk/{ref}/pricing/exception",
                   {"proposedRate": round(float(rate) + 0.01, 6), "reason": "Theme T3 e2e: a premium"},
                   actor="rm.user"), f"concession {ref}")


def decided_deal(tag, ftype="MURABAHA", rm="rm.user"):
    cp = F.make_party(tag, rm=rm)
    ref = F.make_app(cp, ftype, 2_000_000, tenor=12)
    F.rate_and_capital(ref)
    F.price_accept(ref)
    v = F.approve_board(ref)
    check(f"fixture: the board APPROVED {tag}", v.get("status") == "APPROVED", msg(v)[:300])
    F.decide(ref)
    F.build_tree(ref)
    return ref


def plant_trade(ref, fref, status, tag):
    """TEST-ONLY plant: a commodity trade row for the facility (the T2 suite proves how a real one is made)."""
    with F.db("decision") as db:
        db.execute("INSERT INTO commodity_trades (application_reference, facility_ref, trade_no, broker_code, "
                   "broker_order_ref, client_order_id, commodity, amount, currency, status, created_by, note, "
                   "created_at, updated_at) VALUES (?, ?, ?, 'PLANT', ?, ?, 'COPPER', 2000000, 'BHD', ?, "
                   "'treasury.ops', 'e2e plant', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                   (ref, fref, 90 + len(tag), "PLANT-" + tag, f"COMMODITY/PLANT/{ref}/{fref}/{tag}", status))


def rounds_of(ref):
    with F.db("decision") as db:
        return db.execute("SELECT count(*) FROM sharia_reviews WHERE application_reference = ?", (ref,)).fetchone()[0]


def remove_planted_trades(ref):
    with F.db("decision") as db:
        db.execute("DELETE FROM commodity_trades WHERE application_reference = ? AND broker_code = 'PLANT'", (ref,))


def run():
    stack = F.boot("sharia-rereview")
    F.bind(stack, check)
    try:
        F.setup()
        F.sign_islamic_packs()

        print("\n-- [T3] SHARIA_REVIEW_POLICY: the record's shape --")
        for label, key, payload in (("a string switch", F.BH, {"rereviewScholarsMustDiffer": "yes"}),
                                    ("no switch", F.BH, {"illustrative": True}),
                                    ("an unknown key", F.BH, {"rereviewScholarsMustDiffer": True, "scholars": 3}),
                                    ("an unknown jurisdiction", "XX-NOPE", {"rereviewScholarsMustDiffer": False})):
            st, b = F.master("SHARIA_REVIEW_POLICY", key, payload, approve=False)
            check(f"[T3] SHARIA_REVIEW_POLICY with {label} is 400 at submit",
                  st == 400 and "SHARIA_REVIEW_POLICY" in msg(b), f"{st} {msg(b)[:240]}")

        print("\n-- [T3] the deals --")
        main = decided_deal("RereviewMain")
        side = decided_deal("RereviewSide", ftype="IJARA", rm=PROPOSER)
        trade = decided_deal("RereviewTrade")
        undecided = F.islamic_deal("RereviewOpen")
        v0 = F.approve_board(undecided)
        conv = F.islamic_deal("RereviewConv", ftype="TERM_LOAN")
        F.decide(conv)
        F.build_tree(conv)
        fm, fs, ft, fc = (F.facility_refs(r)[0] for r in (main, side, trade, conv))
        before = {r: figures(r) for r in (main, side, trade, undecided, conv)}

        print("\n-- [T3] a decided deal keeps the week-3 shape --")
        v = F.verdict(main)
        check("[T3] a decided deal's verdict is APPROVED with no standingRound / localRounds / reviewPolicy key",
              v.get("status") == "APPROVED" and not ({"standingRound", "localRounds", "reviewPolicy"} & set(v)),
              msg(v)[:300])
        with F.db("decision") as db:
            pin = db.execute("SELECT concession_fingerprint, kind FROM sharia_reviews WHERE application_reference = ?",
                             (main,)).fetchone()
        check("[T3] the week-4 engine convene pinned the concessions (a LIFECYCLE round: kind NULL)",
              pin is not None and pin[0] and pin[1] is None, str(pin))
        st, b = rereview(main)
        check("[T3] a re-review of an APPROVED review is 409 SHARIA_REREVIEW_NOT_NEEDED",
              st == 409 and "SHARIA_REREVIEW_NOT_NEEDED" in msg(b), f"{st} {msg(b)[:300]}")

        print("\n-- [T3] before the decision week 3 stands; concessions are pinned --")
        concession(undecided)
        v = F.verdict(undecided)
        check("[T3] an approved concession after the board convened makes the review STALE (before the decision)",
              v0.get("status") == "APPROVED" and v.get("status") == "STALE" and "concession" in msg(v),
              msg(v)[:300])
        st, b = rereview(undecided)
        check("[T3] ...and its re-review before a DECIDED decision is 409 SHARIA_REREVIEW_BEFORE_DECISION naming the "
              "send-back", st == 409 and "SHARIA_REREVIEW_BEFORE_DECISION" in msg(b) and "send-back" in msg(b),
              f"{st} {msg(b)[:300]}")
        with F.db("decision") as db:
            pin1 = db.execute("SELECT concession_fingerprint FROM sharia_reviews WHERE application_reference = ? "
                              "ORDER BY round_no DESC LIMIT 1", (undecided,)).fetchone()
        st_sb, b_sb = F.send_back(undecided, "CREDIT_PROPOSAL")
        v_sb = F.verdict(undecided)
        check("[T3] ...the send-back it names, to before the stage, voids the STALE round (NOT_CONVENED, voidedRound)",
              st_sb == 200 and v_sb.get("status") == "NOT_CONVENED" and (v_sb.get("voidedRound") or {}).get("roundNo"),
              f"send-back {st_sb} {msg(b_sb)[:200]}; {msg(v_sb)[:300]}")
        v_re = F.approve_board(undecided)
        with F.db("decision") as db:
            pin2 = db.execute("SELECT concession_fingerprint, round_no FROM sharia_reviews WHERE application_reference = ? "
                              "ORDER BY round_no DESC LIMIT 1", (undecided,)).fetchone()
        check("[T3] ...and the board re-convened on the workflow reaches APPROVED on fresh pins: the new round's "
              "concession pin covers the approved concession (it differs from the voided round's)",
              v_re.get("status") == "APPROVED" and pin2 is not None and pin2[0] and pin1 is not None
              and pin2[0] != pin1[0], f"{msg(v_re)[:300]}; {pin1} -> {pin2}")

        print("\n-- [T3] before the decision an amendment round is not convened (review e-correctness-1) --")
        fu = F.facility_refs(undecided)[0]
        st, au = propose(undecided, fu, 18)
        aidu = (au or {}).get("id") if st == 200 else None
        check("[T3] an amendment of the undecided deal's Murabaha facility is PROPOSED (it waits for the decision)",
              st == 200 and (au or {}).get("status") == "PROPOSED", f"{st} {msg(au)[:240]}")
        rounds_before = rounds_of(undecided)
        st, b = convene_amendment(undecided, aidu)
        check("[T3] its round before a DECIDED credit decision is 409 SHARIA_REREVIEW_BEFORE_DECISION naming the "
              "amendment, and no round is recorded",
              st == 409 and "SHARIA_REREVIEW_BEFORE_DECISION" in msg(b) and f"amendment #{aidu}" in msg(b)
              and rounds_of(undecided) == rounds_before, f"{st} {msg(b)[:300]}; rounds {rounds_before} -> "
              f"{rounds_of(undecided)}")
        # TEST-ONLY plant: a local AMENDMENT round left by a deployment from before the fix (the code path above is
        # closed), pinned as the standing lifecycle round. The workflow's own path must stay open over it.
        with F.db("decision") as db:
            db.execute("INSERT INTO sharia_reviews (application_reference, round_no, stage_key, contract, "
                       "facility_types, quorum, convened_by, pricing_id, pricing_accepted_by, structure_fingerprint, "
                       "entry_stamp, kind, amendment_id, concession_fingerprint, note, created_at) "
                       "SELECT application_reference, round_no + 1, stage_key, contract, facility_types, quorum, "
                       "'e2e.plant', pricing_id, pricing_accepted_by, structure_fingerprint, NULL, 'AMENDMENT', ?, "
                       "concession_fingerprint, 'TEST-ONLY plant (review e-correctness-1)', created_at "
                       "FROM sharia_reviews WHERE application_reference = ? ORDER BY round_no DESC LIMIT 1",
                       (aidu, undecided))
        st_sb, b_sb = F.send_back(undecided, "CREDIT_PROPOSAL")
        v_sb = F.verdict(undecided)
        check("[T3] with a local round newest (planted), a send-back before the decision still voids the lifecycle "
              "round (NOT_CONVENED)", st_sb == 200 and v_sb.get("status") == "NOT_CONVENED",
              f"send-back {st_sb} {msg(b_sb)[:200]}; {msg(v_sb)[:300]}")
        st, b = F.convene(undecided)
        check("[T3] ...and the board is convened on the workflow again (200, not SHARIA_ALREADY_CONVENED): before the "
              "decision a local round never blocks the lifecycle path", st == 200, f"{st} {msg(b)[:300]}")
        if st == 200:
            for sch in (A1, A2):
                must(*F.opine(undecided, sch), f"opinion {sch} on the re-convened round")
        check("[T3] ...so the deal reaches APPROVED again and can route", F.verdict(undecided).get("status") == "APPROVED",
              msg(F.verdict(undecided))[:300])
        if aidu is not None:
            g("POST", f"/decision/api/amendments/{aidu}/reject", {"reason": "e2e: not pursued"}, actor="cro")

        print("\n-- [T3] an amendment of a Murabaha facility --")
        st, a1 = propose(main, fm, 18)
        check("[T3] an amendment touching the Murabaha facility is PROPOSED (week 3 refused it)",
              st == 200 and (a1 or {}).get("status") == "PROPOSED", f"{st} {msg(a1)[:300]}")
        aid1 = (a1 or {}).get("id")
        st, av = amendment_verdict(main, aid1)
        check("[T3] the amendment's verdict is NOT_CONVENED / SHARIA_AMENDMENT_REVIEW_REQUIRED",
              st == 200 and av.get("status") == "NOT_CONVENED"
              and av.get("refusal") == "SHARIA_AMENDMENT_REVIEW_REQUIRED", f"{st} {msg(av)[:300]}")
        st, b = approve_amendment(aid1)
        check("[T3] approving it before its round is 409 SHARIA_AMENDMENT_REVIEW_REQUIRED, and it stays PROPOSED",
              st == 409 and "SHARIA_AMENDMENT_REVIEW_REQUIRED" in msg(b) and amendment_status(main, aid1) == "PROPOSED",
              f"{st} {msg(b)[:300]}")
        st, b = g("POST", f"{S}/{main}/amendments/{aid1}/convene", {"note": "e2e"}, actor=None)
        check("[T3] an amendment convene with no X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = convene_amendment(main, aid1, actor=A1)
        check("[T3] a scholar without WORKFLOW_ADVANCE cannot convene (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = convene_amendment(main, 999999)
        check("[T3] an amendment that is not the deal's is 404", st == 404, f"{st} {msg(b)[:200]}")
        st, b = convene_amendment(main, aid1)
        local = next((r for r in (b or {}).get("localRounds") or [] if r.get("amendmentId") == aid1), {})
        check("[T3] the convene opens round 2 (AMENDMENT, IN_REVIEW) and the deal's verdict still reads its standing "
              "LIFECYCLE round (APPROVED)",
              st == 200 and local.get("roundNo") == 2 and local.get("status") == "IN_REVIEW"
              and (b or {}).get("status") == "APPROVED" and ((b or {}).get("standingRound") or {}).get("kind") == "LIFECYCLE",
              f"{st} {msg(b)[:400]}")
        check("[T3] ...and with no SHARIA_REVIEW_POLICY the verdict states BUILT_IN_DEFAULT",
              ((b or {}).get("reviewPolicy") or {}).get("basis") == "BUILT_IN_DEFAULT", msg((b or {}).get("reviewPolicy")))
        check("[T3] ...with a quorum of at least two", local.get("quorum", 0) >= 2, str(local.get("quorum")))
        st, b = convene_amendment(main, aid1)
        check("[T3] a second convene while the round is open is 409 SHARIA_ROUND_OPEN",
              st == 409 and "SHARIA_ROUND_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rereview(main)
        check("[T3] ...and so is a re-review (one open round per deal)",
              st == 409 and "SHARIA_ROUND_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = opine(main, A1, round_no=1)
        check("[T3] an opinion naming round 1 while round 2 is the latest is 409 SHARIA_ROUND_MOVED",
              st == 409 and "SHARIA_ROUND_MOVED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = opine(main, CONV, round_no=2)
        check("[T3] the convener is refused an opinion (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = opine(main, PROPOSER, round_no=2)
        check("[T3] the amendment's proposer is refused an opinion (403)",
              st == 403 and "proposed" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = approve_amendment(aid1)
        check("[T3] with the round IN_REVIEW the approval is still 409 SHARIA_AMENDMENT_REVIEW_REQUIRED",
              st == 409 and "SHARIA_AMENDMENT_REVIEW_REQUIRED" in msg(b), f"{st} {msg(b)[:200]}")
        must(*opine(main, A1, round_no=2), "opinion A1 round 2")
        st, b = opine(main, A1, round_no=2)
        check("[T3] a second opinion by the same scholar is 403", st == 403, f"{st} {msg(b)[:200]}")
        must(*opine(main, A2, round_no=2), "opinion A2 round 2")
        st, av = amendment_verdict(main, aid1)
        check("[T3] at quorum the amendment's round is APPROVED", st == 200 and av.get("status") == "APPROVED",
              f"{st} {msg(av)[:300]}")
        st, b = opine(main, A3, round_no=2)
        check("[T3] an opinion on a round closed at quorum is 409 SHARIA_REVIEW_CLOSED",
              st == 409 and "SHARIA_REVIEW_CLOSED" in msg(b), f"{st} {msg(b)[:200]}")
        with F.db("decision") as db:
            n = db.execute("SELECT count(*) FROM sharia_opinions o JOIN sharia_reviews r ON r.id = o.review_id "
                           "WHERE r.application_reference = ? AND r.round_no = 2 AND o.engine_outcome = 'LOCAL' "
                           "AND o.engine_approval_id IS NULL", (main,)).fetchone()[0]
        check("[T3] the round's two opinions are recorded locally (no engine vote)", n == 2, str(n))
        st, b = approve_amendment(aid1)
        check("[T3] the amendment approves once its round is APPROVED", st == 200 and (b or {}).get("status") == "APPROVED",
              f"{st} {msg(b)[:300]}")
        v = F.verdict(main)
        check("[T3] the applied amendment's round is the deal's standing round, APPROVED on the amended facilities",
              v.get("status") == "APPROVED" and (v.get("standingRound") or {}).get("kind") == "AMENDMENT"
              and v.get("roundNo") == 2, msg(v)[:400])
        st, b = convene_amendment(main, aid1)
        check("[T3] a convene on an amendment that is no longer PROPOSED is 409 SHARIA_AMENDMENT_CLOSED",
              st == 409 and "SHARIA_AMENDMENT_CLOSED" in msg(b), f"{st} {msg(b)[:200]}")

        print("\n-- [T3] a moved concession makes the amendment and the deal STALE; the re-review --")
        st, a2 = propose(main, fm, 24)
        aid2 = must(st, a2, "amendment 2")["id"]
        must(*convene_amendment(main, aid2), "convene amendment 2 (round 3)")
        concession(main)
        st, av = amendment_verdict(main, aid2)
        check("[T3] an approved concession after its round convened makes the amendment's round STALE",
              st == 200 and av.get("status") == "STALE" and "concession" in msg(av), f"{st} {msg(av)[:300]}")
        st, b = approve_amendment(aid2)
        check("[T3] ...so its approval is 409 SHARIA_REVIEW_STALE and it stays PROPOSED",
              st == 409 and "SHARIA_REVIEW_STALE" in msg(b) and amendment_status(main, aid2) == "PROPOSED",
              f"{st} {msg(b)[:300]}")
        st, b = opine(main, A3, round_no=3)
        check("[T3] ...and an opinion on the stale round is 409 SHARIA_REVIEW_STALE",
              st == 409 and "SHARIA_REVIEW_STALE" in msg(b), f"{st} {msg(b)[:200]}")
        v = F.verdict(main)
        check("[T3] the deal's verdict is STALE too (its standing round pinned the concessions)",
              v.get("status") == "STALE", msg(v)[:300])
        st, b = convene_amendment(main, aid2)
        check("[T3] an amendment round on a STALE deal is refused with the verdict's code",
              st == 409 and "SHARIA_REVIEW_STALE" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = g("POST", f"{S}/{main}/rereview", {"note": "e2e"}, actor=None)
        check("[T3] a re-review with no X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = rereview(main)
        rr = next((r for r in (b or {}).get("localRounds") or [] if r.get("kind") == "REREVIEW"), {})
        check("[T3] the re-review of the STALE deal opens round 4 (REREVIEW), and the deal reads IN_REVIEW on it",
              st == 200 and rr.get("roundNo") == 4 and (b or {}).get("status") == "IN_REVIEW"
              and ((b or {}).get("standingRound") or {}).get("kind") == "REREVIEW", f"{st} {msg(b)[:400]}")
        must(*opine(main, A2, round_no=4), "opinion A2 round 4")
        must(*opine(main, A3, round_no=4), "opinion A3 round 4")
        v = F.verdict(main)
        check("[T3] at quorum the re-review is the standing round and the deal is APPROVED again",
              v.get("status") == "APPROVED" and v.get("roundNo") == 4, msg(v)[:300])
        st, b = convene_amendment(main, aid2)
        check("[T3] a STALE amendment round is followed by a fresh one (round 5)",
              st == 200 and any(r.get("roundNo") == 5 and r.get("amendmentId") == aid2
                                for r in (b or {}).get("localRounds") or []), f"{st} {msg(b)[:300]}")
        must(*opine(main, A1, round_no=5), "opinion A1 round 5")
        must(*opine(main, A2, round_no=5), "opinion A2 round 5")
        st, b = approve_amendment(aid2)
        check("[T3] ...and the amendment approves on it", st == 200 and (b or {}).get("status") == "APPROVED",
              f"{st} {msg(b)[:300]}")

        print("\n-- [T3] SHARIA_REVIEW_POLICY: scholars of the standing round must differ --")
        st, b = F.master("SHARIA_REVIEW_POLICY", F.BH, {"rereviewScholarsMustDiffer": True, "illustrative": True})
        check("[T3] SHARIA_REVIEW_POLICY/BH-CBB with the switch on is approved (maker-checker)", st == 200,
              f"{st} {msg(b)[:240]}")
        st, a3 = propose(main, fm, 30)
        aid3 = must(st, a3, "amendment 3")["id"]
        st, b = convene_amendment(main, aid3)
        check("[T3] round 6 is convened and the verdict states the policy from its record (MASTER)",
              st == 200 and ((b or {}).get("reviewPolicy") or {}).get("basis") == "MASTER", f"{st} {msg(b)[:300]}")
        st, b = opine(main, A1, round_no=6)
        check("[T3] a scholar of the standing round (round 5) is refused under the policy (403)",
              st == 403 and "standing round" in msg(b), f"{st} {msg(b)[:240]}")
        must(*opine(main, A3, round_no=6), "opinion A3 round 6")
        st, b = opine(main, A4, round_no=6, outcome="REJECT",
                      rationale="The extended tenor changes the deferred price after the sale.")
        st2, av = amendment_verdict(main, aid3)
        v = F.verdict(main)
        check("[T3] a dissent on an amendment round rejects that amendment only: the deal stays APPROVED",
              st == 200 and av.get("status") == "REJECTED" and v.get("status") == "APPROVED", f"{msg(av)[:200]} / "
              f"{msg(v)[:200]}")
        st, b = approve_amendment(aid3)
        check("[T3] ...and the rejected amendment's approval is 409 SHARIA_REJECTED",
              st == 409 and "SHARIA_REJECTED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = convene_amendment(main, aid3)
        check("[T3] ...and the board is not convened on it again: a dissent stands (409 SHARIA_REJECTED, nothing "
              "convened)", st == 409 and "SHARIA_REJECTED" in msg(b)
              and amendment_verdict(main, aid3)[1].get("status") == "REJECTED", f"{st} {msg(b)[:240]}")
        last = ((av or {}).get("rounds") or [{}])[-1]
        check("[T3] the amendment's round states the standing round's scholars and the policy (shown before the click)",
              last.get("standingRoundBefore") == 5 and A1 in (last.get("standingRoundScholars") or [])
              and ((av or {}).get("reviewPolicy") or {}).get("rereviewScholarsMustDiffer") is True,
              f"{last.get('standingRoundBefore')} {last.get('standingRoundScholars')} {(av or {}).get('reviewPolicy')}")
        g("POST", f"/decision/api/amendments/{aid3}/reject", {"reason": "the Sharia board rejected it"}, actor="cro")

        print("\n-- [T3] a re-review's dissent rejects the deal; the RM of record --")
        st, b = F.master("SHARIA_REVIEW_POLICY", F.BH, {"rereviewScholarsMustDiffer": False, "illustrative": True})
        check("[T3] the policy's switch is turned off again by a new maker-checker version", st == 200,
              f"{st} {msg(b)[:240]}")
        concession(side)
        check("[T3] the Ijara deal reads STALE after a concession", F.verdict(side).get("status") == "STALE", "")
        must(*rereview(side), "re-review the Ijara deal")
        st, b = opine(side, PROPOSER)
        check("[T3] the deal's RM of record is refused an opinion on a local round (403)",
              st == 403 and "RM of record" in msg(b), f"{st} {msg(b)[:200]}")
        must(*opine(side, A1), "opinion A1 on the Ijara re-review")
        st, b = opine(side, A4, outcome="REJECT", rationale="The lease transfers the asset's risk to the lessee.")
        v = F.verdict(side)
        check("[T3] a dissent on the re-review rejects the deal (REJECTED)", v.get("status") == "REJECTED"
              and v.get("refusal") == "SHARIA_REJECTED", msg(v)[:300])
        st, b = opine(side, A2)
        check("[T3] ...the round is closed at the first dissent (409 SHARIA_REVIEW_CLOSED)",
              st == 409 and "SHARIA_REVIEW_CLOSED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = rereview(side)
        check("[T3] ...and a further re-review is 409 SHARIA_REJECTED", st == 409 and "SHARIA_REJECTED" in msg(b),
              f"{st} {msg(b)[:200]}")

        print("\n-- [T3] a Murabaha with a commodity trade is not amended --")
        plant_trade(trade, ft, "REJECTED", "R")
        st, a4 = propose(trade, ft, 18)
        check("[T3] a REJECTED commodity trade does not block the proposal", st == 200, f"{st} {msg(a4)[:200]}")
        aid4 = (a4 or {}).get("id")
        plant_trade(trade, ft, "OWNED", "OWN")
        st, b = convene_amendment(trade, aid4)
        check("[T3] with a live trade (planted OWNED) the convene is 409 MURABAHA_TRADE_EXISTS",
              st == 409 and "MURABAHA_TRADE_EXISTS" in msg(b), f"{st} {msg(b)[:240]}")
        g("POST", f"/decision/api/amendments/{aid4}/reject", {"reason": "e2e"}, actor="cro")
        st, b = propose(trade, ft, 24)
        check("[T3] ...and a new proposal on that facility is 409 MURABAHA_TRADE_EXISTS",
              st == 409 and "MURABAHA_TRADE_EXISTS" in msg(b), f"{st} {msg(b)[:240]}")
        remove_planted_trades(trade)
        st, a5 = propose(trade, ft, 18)
        aid5 = must(st, a5, "amendment 5")["id"]
        st, av5 = amendment_verdict(trade, aid5)
        check("[T3] a PROPOSED amendment's verdict states the deal's review (APPROVED) and no live trade, for the "
              "screen", st == 200 and av5.get("dealStatus") == "APPROVED" and not av5.get("liveMurabahaTrade"),
              msg(av5)[:300])
        must(*convene_amendment(trade, aid5), "convene amendment 5")
        must(*opine(trade, A1), "opinion A1 on amendment 5")
        must(*opine(trade, A2), "opinion A2 on amendment 5")
        check("[T3] amendment 5's round is APPROVED", amendment_verdict(trade, aid5)[1].get("status") == "APPROVED", "")
        plant_trade(trade, ft, "OWNED", "LATE")
        st, b = approve_amendment(aid5)
        check("[T3] a commodity trade made after the round convened (planted OWNED) still blocks the approval: 409 "
              "MURABAHA_TRADE_EXISTS, the amendment stays PROPOSED", st == 409 and "MURABAHA_TRADE_EXISTS" in msg(b)
              and amendment_status(trade, aid5) == "PROPOSED", f"{st} {msg(b)[:240]}")
        check("[T3] ...and the amendment's verdict names the live trade before the click",
              "commodity trade #" in str(amendment_verdict(trade, aid5)[1].get("liveMurabahaTrade")), "")
        remove_planted_trades(trade)
        g("POST", f"/decision/api/amendments/{aid5}/reject", {"reason": "e2e"}, actor="cro")

        print("\n-- [T3] a conventional amendment is unchanged --")
        st, ac = propose(conv, fc, 72, actor="rm.user")
        aidc = must(st, ac, "conventional amendment")["id"]
        st, av = amendment_verdict(conv, aidc)
        check("[T3] a conventional amendment's Sharia verdict is NOT_APPLICABLE", st == 200
              and av.get("status") == "NOT_APPLICABLE", f"{st} {msg(av)[:200]}")
        st, b = approve_amendment(aidc)
        check("[T3] ...and it approves as before", st == 200 and (b or {}).get("status") == "APPROVED",
              f"{st} {msg(b)[:300]}")
        st, v = g("GET", f"{S}/{conv}", actor="credit.ops")
        check("[T3] the conventional deal's verdict is NOT_APPLICABLE with no T3 key",
              st == 200 and v.get("status") == "NOT_APPLICABLE" and "standingRound" not in v, msg(v)[:200])

        print("\n-- [T3] a week-3 row that pinned no concessions --")
        w3 = decided_deal("RereviewWeek3")
        before[w3] = figures(w3)   # before every Sharia act on it: the planted NULL pin and the concession
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET concession_fingerprint = NULL WHERE application_reference = ?", (w3,))
        check("[T3] a week-3 row (no concession pin, planted) reads APPROVED while no concession is approved after it",
              F.verdict(w3).get("status") == "APPROVED", "")
        concession(w3)
        v = F.verdict(w3)
        check("[T3] ...and STALE once one is approved after it was convened",
              v.get("status") == "STALE" and "pinned no concessions" in msg(v), msg(v)[:300])

        print("\n-- [T3] the figures of record --")
        check("[T3] the rating, pricing and capital rows of every deal are byte-identical across every Sharia act",
              all(figures(r) == before[r] for r in before), "")

        print("\n-- [T3] risk-service down: never read as unmoved --")
        F.stop_service("risk")
        st, b = g("GET", f"{S}/{main}", actor="credit.ops")
        check("[T3] the verdict of a deal with a round is 502 with risk-service down", st == 502, f"{st} {msg(b)[:200]}")
        st, b = amendment_verdict(main, aid2)
        check("[T3] ...and so is the amendment's verdict", st == 502, f"{st} {msg(b)[:200]}")
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
