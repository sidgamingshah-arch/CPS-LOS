#!/usr/bin/env python3
"""
Theme T, week 4 (T2): the commodity-broker adapter for a Murabaha, on the contract stub (scripts/commodity_broker_stub.py)
and a PRIVATE stack (scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports), driven through its
private gateway. decision-service boots with the BROKER egress list = 127.0.0.1 only.

  - COMMODITY_BROKER is refused at submit (400) for each bad shape and again at approve (a planted payload);
  - every refusal before a byte leaves (no broker, unapproved, out of scope, the host off the BROKER channel: a
    loopback name not listed and an outside host) is a 409 naming it, audited, with the stub's call count unchanged;
  - the purchase is refused to no X-Actor (400), a role without the trade action and the RM of record (403), on a
    conventional facility, before the decision, before the CAD checklist, while a trade is open; a rejected order
    closes, the next one is trade no. 2;
  - a slow broker is SEND_FAILED (502, recorded) and the re-send with the same clientOrderId is accepted; a re-send
    re-runs the purchase preconditions (a verdict gone STALE: 409, audited, nothing sent); a redirect is never
    followed; an EICAR answer (to the order or to the fetch) is stored, quarantined, and lands nothing; each order
    answer is evidence on its step; an answer arriving after a cancel is recorded, never applied; a replay is
    idempotent (also a copy in one answer); ownership with no purchase confirmation does not land, and listed first it
    lands after the purchase; a differing re-delivery, a confirmation at the wrong amount, an ownership for another
    owner than the buyerId or of part of the quantity freeze the trade (recorded, not applied); the buyerId is the one
    the order named, recorded with it: a re-send names it and an ownership to it lands after the broker record's buyerId
    was edited;
  - a facility with a PROPOSED amendment is not bought on, and an amendment approved while a purchase is between its
    reads and its write (the test-only purchase pause) makes the purchase 409 MURABAHA_AMOUNT_MOVED;
  - the sale is refused before ownership, while the broker states ownership in the future, on a frozen trade, at a
    price of record with no deferred sale price or a cost that is not the purchase price, on an acceptance that is not
    the deal's, is quarantined, or was stored before ownership; to the purchase's initiator and the RM of record (403);
    cancel only before ownership;
  - limit release and a drawdown release are 409 MURABAHA_SALE_NOT_COMPLETED before the sale and go through after it;
    an Ijara release waits for an APPROVED verdict (a moved pin reads STALE); a conventional release is unchanged;
  - the rating, pricing and capital rows are byte-identical across every step.

Run:  python3 scripts/e2e_commodity_murabaha.py        (needs the jars: mvn -DskipTests clean package)
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
import commodity_broker_stub as B  # noqa: E402
from _islamic_fixture import msg, g, must, figures  # noqa: E402

R = H.Results()
BASE = "/decision/api/commodity-murabaha"
OPS = "ops.dual"          # TREASURY_OPS + CREDIT_OPS: may order and may sell (never both on one trade)
RM_OPS = "rm.ops"         # RM + TREASURY_OPS + CREDIT_OPS: the RM of record of the main deal
SELLER = "credit.ops"


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def broker(code, payload, approve=True):
    return F.master("COMMODITY_BROKER", code, payload, approve=approve)


def good_broker(base, **kw):
    host = base.split("://", 1)[1].split(":")[0].split("/")[0]
    p = {"name": "Illustrative commodity broker (stub)", "approved": True, "baseUrl": base, "host": host,
         "buyerId": "BANK-ILLUSTRATIVE-1", "jurisdictions": [F.BH], "commodities": ["COPPER", "ALUMINIUM"],
         "currencies": ["BHD"], "contract": "helix.commodity-broker/1", "licence": "illustrative — no licence",
         "illustrative": True}
    p.update(kw)
    return p


def purchase(ref, fref, actor=OPS, broker_code="STUB", commodity="COPPER"):
    return g("POST", f"{BASE}/{ref}/facilities/{fref}/purchase",
             {"brokerCode": broker_code, "commodity": commodity, "note": "e2e"}, actor=actor)


def fetch(tid, actor=OPS):
    return g("POST", f"{BASE}/trades/{tid}/confirmations/fetch", actor=actor)


def sale(tid, doc, actor=SELLER):
    return g("POST", f"{BASE}/trades/{tid}/sale", {"acceptanceDocumentId": doc, "note": "e2e"}, actor=actor)


def cancel(tid, reason="e2e: cancelled before ownership", actor=OPS):
    return g("POST", f"{BASE}/trades/{tid}/cancel", {"reason": reason}, actor=actor)


def trade(tid):
    st, t = g("GET", f"{BASE}/trades/{tid}", actor=SELLER)
    return t if st == 200 and isinstance(t, dict) else {}


def stub_buyer():
    """The buyerId the ACTIVE STUB broker record names now (config-service's read, the one decision-service makes)."""
    st, recs = g("GET", "/config/api/masters/COMMODITY_BROKER", actor=None)
    return next(((r.get("payload") or {}).get("buyerId") for r in (recs if isinstance(recs, list) else [])
                 if r.get("recordKey") == "STUB"), None)


def resend(tid, actor=OPS):
    return g("POST", f"{BASE}/trades/{tid}/resend", actor=actor)


def step_of(tid, name):
    return next((s for s in trade(tid).get("steps") or [] if s.get("step") == name), {})


def trade_events(tid, event):
    st, ev = g("GET", f"/decision/api/audit/subject?type=CommodityTrade&id={tid}", actor=None)
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == event]


def num(x):
    try:
        return F.dec(x)
    except (TypeError, ValueError):
        return None


def outcomes(b, kind=None):
    return [x.get("outcome") for x in (b or {}).get("landed") or [] if kind is None or x.get("type") == kind]


def view(ref):
    st, v = g("GET", f"{BASE}/{ref}", actor=SELLER)
    return v if st == 200 and isinstance(v, dict) else {}


def steps(tid):
    return [s.get("step") for s in trade(tid).get("steps") or []]


def acceptance(ref, text="The customer accepts the Murabaha sale at the deferred sale price."):
    return must(*F.upload("decision", "LoanApplication", ref, text + " " + str(time.time())), "acceptance")["id"]


def propose_amount(ref, fref, amount, actor="rm.user"):
    return g("POST", f"/decision/api/amendments/{ref}/propose",
             {"facilityRef": fref, "newAmount": amount, "reason": "Theme T2 e2e: the facility amount"}, actor=actor)


def approve_amendment(aid):
    """Approve as the first approver the authority admits (a 403 is the authority's, tried with the next)."""
    st, b = 0, None
    for who in ("credit.officer", "credit.head", "cro"):
        st, b = g("POST", f"/decision/api/amendments/{aid}/approve", {"comment": "Theme T2 e2e"}, actor=who)
        if st != 403:
            return st, b
    return st, b


PAUSE = "/api/commodity-murabaha/_test/purchase-pause"


def purchase_held(stack, ref, fref):
    """Start a REAL purchase that decision's test-only pause (helix.commodity.purchase-test-pause-enabled, set on this
    private boot only) holds after every read and before its transaction. Returns once it is held."""
    must(*H.call(stack.url("decision"), "POST", f"{PAUSE}?reference={ref}", actor="config.admin"), "arm the pause")
    box = {}
    t = threading.Thread(target=lambda: box.update(res=purchase(ref, fref)), daemon=True)
    t.start()
    deadline = time.time() + 30
    while time.time() < deadline:
        st, b = H.call(stack.url("decision"), "GET", f"{PAUSE}?reference={ref}", actor=None)
        if st == 200 and (b or {}).get("holding") is True:
            return t, box
        if not t.is_alive():
            raise RuntimeError(f"the purchase on {ref} returned before it was held: {box.get('res')}")
        time.sleep(0.2)
    raise RuntimeError(f"the purchase on {ref} was not held within 30 s")


def release_held(stack, ref, t, box):
    must(*H.call(stack.url("decision"), "POST", f"{PAUSE}/release?reference={ref}", actor="config.admin"),
         "release the pause")
    t.join(timeout=90)
    return box.get("res") or (0, {"error": "the held purchase did not return"})


def audit_events(ref, event):
    st, ev = g("GET", f"/decision/api/audit/subject?type=LoanApplication&id={ref}", actor=None)
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == event]


def islamic_ready(tag, ftype="MURABAHA", rm="rm.user", extra=None):
    """A deal on `ftype` (plus any extra facility), priced, accepted, the board approved, decided, CAD completed."""
    cp = F.make_party(tag, rm=rm)
    ref = F.make_app(cp, ftype, 2_000_000, tenor=12)
    if extra:
        must(*g("POST", f"/origination/api/applications/{ref}/facilities", extra, actor="rm.user"), f"extra {tag}")
    F.rate_and_capital(ref)
    F.price_accept(ref)
    v = F.approve_board(ref)
    check(f"fixture: the board APPROVED {tag}", v.get("status") == "APPROVED", msg(v)[:300])
    return ref


def run():
    stub = B.Stub()
    stack = F.boot("commodity-murabaha", per_service_env={"decision": {
        "HELIX_BROKER_EGRESS_ALLOWED_HOSTS": "127.0.0.1",
        # TEST-ONLY, this private boot only: holds an armed deal's purchase between its reads and its transaction.
        "HELIX_COMMODITY_PURCHASE_TEST_PAUSE_ENABLED": "true"}})
    F.bind(stack, check)
    try:
        F.setup()
        F.seed_actor(OPS, "Treasury and credit operations (e2e)", ["TREASURY_OPS", "CREDIT_OPS"])
        F.seed_actor(RM_OPS, "An RM who also holds operations roles (e2e)", ["RM", "TREASURY_OPS", "CREDIT_OPS"])
        for svc in ("decision", "workflow", "origination", "counterparty"):
            H.call(stack.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
        F.sign_islamic_packs()

        print("\n-- [T2] COMMODITY_BROKER: the record's shape, at submit and at approve --")
        bad = [("an outside http host", {"baseUrl": "http://broker.example.com", "host": "broker.example.com"}),
               ("a host that is not baseUrl's", {"host": "other.example"}),
               ("a credential in baseUrl", {"baseUrl": stub.base.replace("http://", "http://u:p@")}),
               ("an empty commodity list", {"commodities": []}),
               ("a secret-shaped key", {"apiKey": "abc"}),
               ("an unknown jurisdiction", {"jurisdictions": ["XX-NOPE"]}),
               ("another contract", {"contract": "helix.commodity-broker/2"})]
        for label, change in bad:
            st, b = broker("BADBRK", good_broker(stub.base, **change), approve=False)
            check(f"[T2] COMMODITY_BROKER with {label} is 400 at submit", st == 400 and "COMMODITY_BROKER" in msg(b),
                  f"{st} {msg(b)[:240]}")
        st, pend = broker("PLANTED", good_broker(stub.base), approve=False)
        must(st, pend, "a good broker submitted")
        F.set_master_payload(pend["id"], good_broker(stub.base, password="hunter2"))
        st, b = g("POST", f"/config/api/masters/records/{pend['id']}/approve", actor="config.checker")
        check("[T2] ...and a payload planted with a secret is 400 again at approve", st == 400 and "secret" in msg(b),
              f"{st} {msg(b)[:240]}")
        for code, p in (("STUB", good_broker(stub.base)),
                        ("UNAPPROVED", good_broker(stub.base, approved=False)),
                        ("GOLDONLY", good_broker(stub.base, commodities=["GOLD"])),
                        ("LOCALNAME", good_broker(stub.base.replace("127.0.0.1", "localhost"))),
                        ("OFFSITE", good_broker("https://broker.example.com", host="broker.example.com"))):
            must(*broker(code, p), f"broker {code}")

        print("\n-- [T2] the deals --")
        main = islamic_ready("CommodityMain", rm=RM_OPS)
        side = islamic_ready("CommoditySide")
        ijara = islamic_ready("CommodityIjara", ftype="IJARA")
        conv = F.islamic_deal("CommodityConv", ftype="TERM_LOAN", amount=12_000_000, scale=0.05)
        dual = islamic_ready("CommodityDual", extra={"facilityType": "MURABAHA", "amount": 1_000_000, "currency": "BHD",
                                                     "tenorMonths": 12, "purpose": "A second Murabaha (e2e)"})
        fd1, fd2 = F.facility_refs(dual)[:2]
        fm = F.facility_refs(main)[0]
        fs = F.facility_refs(side)[0]
        fj = F.facility_refs(ijara)[0]
        fc = F.facility_refs(conv)[0]
        before = {r: figures(r) for r in (main, side, ijara, conv, dual)}

        print("\n-- [T2] the purchase: who, and in what order --")
        st, b = g("POST", f"{BASE}/{main}/facilities/{fm}/purchase", {"brokerCode": "STUB", "commodity": "COPPER"},
                  actor=None)
        check("[T2] a purchase with no X-Actor is 400", st == 400, f"{st} {msg(b)[:200]}")
        hits_pre = len(stub.hits())
        st, b = purchase(main, fm, actor="rm.user")
        check("[T2] a person without the trade action (an RM) is 403", st == 403, f"{st} {msg(b)[:200]}")
        st, b = purchase(main, fm, actor=RM_OPS)
        check("[T2] the deal's RM of record is 403 even holding the trade action", st == 403 and "RM of record" in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = purchase(main, fm)
        check("[T2] before the credit decision: 409 MURABAHA_NOT_SANCTIONED",
              st == 409 and "MURABAHA_NOT_SANCTIONED" in msg(b), f"{st} {msg(b)[:200]}")
        for r in (main, side, ijara, conv, dual):
            F.decide(r)
        st, b = purchase(conv, fc)
        check("[T2] a conventional facility: 409 MURABAHA_FACILITY_REQUIRED",
              st == 409 and "MURABAHA_FACILITY_REQUIRED" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = purchase(main, fm)
        check("[T2] after the decision, before the CAD checklist: 409 MURABAHA_CAD_NOT_COMPLETE",
              st == 409 and "MURABAHA_CAD_NOT_COMPLETE" in msg(b), f"{st} {msg(b)[:200]}")
        check("[T2] ...not one of the role / RM / sanction / contract / CAD refusals reached the broker (the stub's "
              "call count is unchanged)", len(stub.hits()) == hits_pre, f"{hits_pre} -> {len(stub.hits())}")
        cases = {r: F.cad_completed(r) for r in (main, side, ijara, conv, dual)}
        for r in (main, side, ijara, conv, dual):
            F.build_tree(r)
        hits_pre = len(stub.hits())
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id + 1000000 WHERE application_reference = ?",
                       (main,))
        st, b = purchase(main, fm)
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id - 1000000 WHERE application_reference = ?",
                       (main,))
        check("[T2] a purchase on a review that is not APPROVED (a pin moved, planted): 409 SHARIA_REVIEW_STALE, and "
              "nothing reached the broker", st == 409 and "SHARIA_REVIEW_STALE" in msg(b)
              and len(stub.hits()) == hits_pre, f"{st} {msg(b)[:240]}; hits {hits_pre} -> {len(stub.hits())}")

        print("\n-- [T2] the money waits for the sale --")
        st, b = F.limit_release(cases[main])
        check("[T2] limit release of the Murabaha deal before the sale: 409 MURABAHA_SALE_NOT_COMPLETED naming the "
              "facility", st == 409 and "MURABAHA_SALE_NOT_COMPLETED" in msg(b) and fm in msg(b), f"{st} {msg(b)[:300]}")
        st, b = F.limit_release(cases[conv])
        check("[T2] a conventional deal's limit release goes through as before", st == 200, f"{st} {msg(b)[:300]}")
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id + 1000000 WHERE application_reference = ?",
                       (ijara,))
        st, b = F.limit_release(cases[ijara])
        check("[T2] an Ijara deal's release waits for an APPROVED verdict: with a pin moved (planted) it is 409 "
              "SHARIA_REVIEW_STALE", st == 409 and "SHARIA_REVIEW_STALE" in msg(b), f"{st} {msg(b)[:300]}")
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id - 1000000 WHERE application_reference = ?",
                       (ijara,))
        st, b = F.limit_release(cases[ijara])
        check("[T2] ...and with the verdict APPROVED again the Ijara release goes through (no sale applies to it)",
              st == 200, f"{st} {msg(b)[:300]}")

        print("\n-- [T2] two keys before a byte leaves --")
        hits0 = len(stub.hits())
        for code, expect in ((None, "COMMODITY_BROKER_NOT_APPROVED"), ("NOSUCH", "COMMODITY_BROKER_NOT_APPROVED"),
                             ("UNAPPROVED", "COMMODITY_BROKER_NOT_APPROVED"), ("GOLDONLY", "COMMODITY_BROKER_OUT_OF_SCOPE"),
                             ("LOCALNAME", "COMMODITY_BROKER_EGRESS_REFUSED"),
                             ("OFFSITE", "COMMODITY_BROKER_EGRESS_REFUSED")):
            st, b = purchase(main, fm, broker_code=code)
            check(f"[T2] broker {code}: 409 {expect}", st == 409 and expect in msg(b), f"{st} {msg(b)[:240]}")
        check("[T2] ...and not one of them reached the broker (the stub's call count is unchanged)",
              len(stub.hits()) == hits0, f"{hits0} -> {len(stub.hits())}")
        check("[T2] each refusal is audited: BROKER_EGRESS_REFUSED twice and COMMODITY_BROKER_REFUSED four times",
              len(audit_events(main, "BROKER_EGRESS_REFUSED")) == 2
              and len(audit_events(main, "COMMODITY_BROKER_REFUSED")) == 4,
              f"{len(audit_events(main, 'BROKER_EGRESS_REFUSED'))} / {len(audit_events(main, 'COMMODITY_BROKER_REFUSED'))}")
        st, b = purchase(main, fm, commodity=None)
        check("[T2] no commodity: 400", st == 400, f"{st} {msg(b)[:200]}")

        print("\n-- [T2] the order: rejected, then accepted --")
        stub.set("reject")
        st, t1 = purchase(main, fm)
        check("[T2] a rejected order is recorded (ORDER_REJECTED) and closes the trade",
              st == 200 and t1.get("status") == "REJECTED" and "ORDER_REJECTED" in steps(t1.get("tradeId")),
              f"{st} {msg(t1)[:300]}")
        stub.set("normal")
        early = acceptance(main, "Stored before ownership.")
        st, t2 = purchase(main, fm)
        tid = (t2 or {}).get("tradeId")
        check("[T2] the next order is trade no. 2, ACCEPTED with the broker's order reference, its clientOrderId the "
              "idempotency key", st == 200 and t2.get("status") == "ACCEPTED" and t2.get("tradeNo") == 2
              and t2.get("brokerOrderRef") and t2.get("clientOrderId") == f"COMMODITY/STUB/{main}/{fm}/2",
              f"{st} {msg(t2)[:300]}")
        order = next((h for h in reversed(stub.hits()) if h["method"] == "POST"), {}).get("body") or {}
        fac = next((f for f in (g("GET", f"/origination/api/applications/{main}/facilities")[1] or [])
                    if f.get("reference") == fm), {})
        check("[T2] the order sent the facility amount of record, its currency and the contract",
              order.get("contract") == "helix.commodity-broker/1" and float(order.get("amount")) == float(fac.get("amount"))
              and order.get("currency") == "BHD" and order.get("buyerId") == "BANK-ILLUSTRATIVE-1", str(order))
        rej = step_of((t1 or {}).get("tradeId"), "ORDER_REJECTED")
        acc = step_of(tid, "ORDER_ACCEPTED")
        check("[T2] the broker's answers to the orders are evidence, stored before they were read: ORDER_REJECTED and "
              "ORDER_ACCEPTED each carry their own stored answer's document and sha256 (review e-governance-3)",
              rej.get("evidenceDocumentId") and len(rej.get("evidenceSha256") or "") == 64
              and acc.get("evidenceDocumentId") and len(acc.get("evidenceSha256") or "") == 64
              and acc.get("evidenceDocumentId") != rej.get("evidenceDocumentId"), f"{rej} / {acc}")
        st, b = purchase(main, fm)
        check("[T2] a second purchase while trade no. 2 is open: 409 MURABAHA_TRADE_OPEN",
              st == 409 and "MURABAHA_TRADE_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = sale(tid, early)
        check("[T2] the sale before ownership: 409 MURABAHA_OWNERSHIP_NOT_CONFIRMED",
              st == 409 and "MURABAHA_OWNERSHIP_NOT_CONFIRMED" in msg(b), f"{st} {msg(b)[:200]}")

        print("\n-- [T2] confirmations --")
        stub.set("no_ownership")
        st, b = fetch(tid)
        check("[T2] the purchase confirmation alone lands: PURCHASED, evidence stored first",
              st == 200 and b.get("status") == "PURCHASED" and b.get("evidenceDocumentId")
              and "PURCHASE_CONFIRMED" in steps(tid) and "OWNERSHIP_TRANSFERRED" not in steps(tid), f"{st} {msg(b)[:300]}")
        st, b = sale(tid, early)
        check("[T2] ...still no sale without ownership", st == 409 and "MURABAHA_OWNERSHIP_NOT_CONFIRMED" in msg(b),
              f"{st} {msg(b)[:200]}")
        # Review e-r2-2: the broker record's buyerId is edited (re-approved) while trade no. 2 is open. The broker confirms
        # ownership to the buyer the ORDER named, and that is what Helix compares with: the confirmation still lands.
        must(*broker("STUB", good_broker(stub.base, buyerId="BANK-ILLUSTRATIVE-2")), "STUB re-approved, another buyerId")
        check("[T2] the STUB record now names buyerId BANK-ILLUSTRATIVE-2, edited while trade no. 2 is open",
              stub_buyer() == "BANK-ILLUSTRATIVE-2", str(stub_buyer()))
        stub.set("normal")
        st, b = fetch(tid)
        must(*broker("STUB", good_broker(stub.base)), "STUB buyerId restored")
        check("[T2] an ownership naming the buyer the ORDER named lands although the record names another since "
              "(review e-r2-2): LANDED, no CONFIRMATION_DIFFERS, the trade not frozen",
              st == 200 and outcomes(b, "OWNERSHIP_TRANSFERRED") == ["LANDED"]
              and "CONFIRMATION_DIFFERS" not in steps(tid) and b.get("status") == "OWNED", f"{st} {msg(b)[:400]}")
        own = next((s for s in trade(tid).get("steps") or [] if s.get("step") == "OWNERSHIP_TRANSFERRED"), {})
        check("[T2] ownership lands: OWNED, the step with the broker's stated time, the evidence document and its "
              "sha256, the ingestion key", st == 200 and b.get("status") == "OWNED" and own.get("brokerStatedAt")
              and own.get("evidenceDocumentId") and len(own.get("evidenceSha256") or "") == 64
              and own.get("ingestionKey", "").startswith("COMMODITY/STUB/"), f"{st} {msg(b)[:300]}")
        check("[T2] ...its owner is the bank's buyer the order named (buyerId), of the confirmed purchase's quantity",
              own.get("owner") == "BANK-ILLUSTRATIVE-1"
              and num(own.get("quantity")) is not None
              and num(own.get("quantity")) == num(step_of(tid, "PURCHASE_CONFIRMED").get("quantity")), str(own))
        n_steps = len(steps(tid))
        st, b = fetch(tid)
        check("[T2] an identical re-delivery is a replay: nothing new lands",
              st == 200 and len(steps(tid)) == n_steps
              and all(x.get("outcome") == "REPLAY" for x in b.get("landed") or []), f"{st} {msg(b)[:300]}")
        stub.set("fine")
        st, b = fetch(tid)
        stub.set("normal")
        check("[T2] a re-delivery of the same content at a finer precision than the step keeps (sub-millisecond time, "
              "a seventh decimal) is a replay too, never a difference made by storage",
              st == 200 and b.get("status") == "OWNED" and len(steps(tid)) == n_steps and (b.get("landed") or [])
              and all(x.get("outcome") == "REPLAY" for x in b.get("landed") or []), f"{st} {msg(b)[:300]}")

        print("\n-- [T2] the sale --")
        st, b = sale(tid, early, actor=OPS)
        check("[T2] the purchase's initiator cannot record the sale (403)", st == 403 and "ordered" in msg(b),
              f"{st} {msg(b)[:200]}")
        st, b = sale(tid, early, actor=RM_OPS)
        check("[T2] the RM of record cannot record the sale (403)", st == 403, f"{st} {msg(b)[:200]}")
        st, b = sale(tid, early)
        check("[T2] an acceptance stored before ownership: 409 MURABAHA_ACCEPTANCE_PRECEDES_OWNERSHIP",
              st == 409 and "MURABAHA_ACCEPTANCE_PRECEDES_OWNERSHIP" in msg(b), f"{st} {msg(b)[:200]}")
        other = acceptance(side, "Another deal's acceptance.")
        st, b = sale(tid, other)
        check("[T2] another deal's document: 409 MURABAHA_ACCEPTANCE_NOT_SERVED",
              st == 409 and "MURABAHA_ACCEPTANCE_NOT_SERVED" in msg(b), f"{st} {msg(b)[:200]}")
        infected = acceptance(main, B.EICAR)
        st, b = sale(tid, infected)
        check("[T2] a quarantined acceptance: 409 MURABAHA_ACCEPTANCE_NOT_SERVED",
              st == 409 and "MURABAHA_ACCEPTANCE_NOT_SERVED" in msg(b), f"{st} {msg(b)[:200]}")
        good = acceptance(main)
        with F.db("decision") as db:
            db.execute("UPDATE commodity_trade_steps SET price = price + 1 WHERE trade_id = ? AND step = "
                       "'PURCHASE_CONFIRMED'", (tid,))
        st, b = sale(tid, good)
        check("[T2] a cost that is not the confirmed purchase price (planted): 409 MURABAHA_COST_MISMATCH",
              st == 409 and "MURABAHA_COST_MISMATCH" in msg(b), f"{st} {msg(b)[:200]}")
        with F.db("decision") as db:
            db.execute("UPDATE commodity_trade_steps SET price = price - 1 WHERE trade_id = ? AND step = "
                       "'PURCHASE_CONFIRMED'", (tid,))
        pid = F.pricing_id(main)
        with F.db("risk") as db:
            (orig,) = db.execute("SELECT detail FROM pricing_results WHERE id = ?", (pid,)).fetchone()
            d = json.loads(orig)
            for f in d["islamic"]["facilities"]:
                f["figures"]["deferredSalePrice"] = None
            db.execute("UPDATE pricing_results SET detail = ? WHERE id = ?", (json.dumps(d), pid))
        st, b = sale(tid, good)
        check("[T2] a price of record with no deferred sale price (planted): 409 MURABAHA_SALE_PRICE_NOT_STATED",
              st == 409 and "MURABAHA_SALE_PRICE_NOT_STATED" in msg(b), f"{st} {msg(b)[:200]}")
        with F.db("risk") as db:
            db.execute("UPDATE pricing_results SET detail = ? WHERE id = ?", (orig, pid))
        did = F.drawdown(main, fm, 100_000)
        st, b = F.release_drawdown(did)
        check("[T2] a drawdown release before the sale: 409 MURABAHA_SALE_NOT_COMPLETED",
              st == 409 and "MURABAHA_SALE_NOT_COMPLETED" in msg(b), f"{st} {msg(b)[:300]}")
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id + 1000000 WHERE application_reference = ?",
                       (main,))
        st, b = sale(tid, good)
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id - 1000000 WHERE application_reference = ?",
                       (main,))
        check("[T2] a sale on a review that is not APPROVED (a pin moved, planted): 409 SHARIA_REVIEW_STALE",
              st == 409 and "SHARIA_REVIEW_STALE" in msg(b), f"{st} {msg(b)[:240]}")
        priced = next(f for f in (F.risk_summary(main).get("pricing") or {}).get("detail", {}).get("islamic", {})
                      .get("facilities", []) if f.get("reference") == fm)
        st, b = sale(tid, good)
        sold = next((s for s in (b or {}).get("steps") or [] if s.get("step") == "SOLD_TO_CUSTOMER"), {})
        check("[T2] the sale: SOLD at the accepted price of record's deferred sale price, the acceptance as evidence, "
              "the server's time", st == 200 and b.get("status") == "SOLD"
              and F.dec(sold.get("price")) == F.dec(priced["figures"]["deferredSalePrice"])
              and sold.get("evidenceDocumentId") == good and sold.get("actor") == SELLER and sold.get("recordedAt"),
              f"{st} {msg(b)[:300]}")
        st, b = sale(tid, good)
        check("[T2] a second sale: 409", st == 409 and "MURABAHA_ALREADY_SOLD" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = cancel(tid)
        check("[T2] a sold trade is not cancelled (409)", st == 409, f"{st} {msg(b)[:200]}")
        st, b = F.limit_release(cases[main])
        check("[T2] after the sale the Murabaha deal's limit release goes through", st == 200, f"{st} {msg(b)[:300]}")
        st, b = F.release_drawdown(did)
        check("[T2] ...and so does the drawdown release", st == 200 and (b or {}).get("status") == "RELEASED",
              f"{st} {msg(b)[:300]}")
        v = view(main)
        fv = (v.get("facilities") or [{}])[0]
        check("[T2] the deal's read: the facility, both trades, the next step DONE, each precondition met with its source",
              v.get("status") == "APPLICABLE" and len(fv.get("trades") or []) == 2
              and (fv.get("nextStep") or {}).get("step") == "DONE"
              and all(p.get("met") is True and p.get("source") for p in fv.get("preconditions") or []), msg(v)[:400])
        check("[T2] a conventional deal's read is NOT_APPLICABLE", view(conv).get("status") == "NOT_APPLICABLE",
              msg(view(conv))[:200])
        stub.set("differ")
        st, b = fetch(tid)
        stub.set("normal")
        check("[T2] a differing re-delivery after the sale is recorded (CONFIRMATION_DIFFERS) and the trade stays SOLD",
              st == 200 and b.get("status") == "SOLD" and trade(tid).get("status") == "SOLD"
              and "CONFIRMATION_DIFFERS" in steps(tid)
              and any(x.get("outcome") == "DIFFERS" for x in b.get("landed") or []), f"{st} {msg(b)[:300]}")

        print("\n-- [T2] the broker misbehaves --")
        stub.set("slow")
        st, b = purchase(side, fs)
        tside = trade_id_of(side, fs)
        check("[T2] a broker slower than the exchange: 502 COMMODITY_BROKER_UNAVAILABLE, the order recorded SEND_FAILED",
              st == 502 and "COMMODITY_BROKER_UNAVAILABLE" in msg(b) and trade(tside).get("status") == "SEND_FAILED",
              f"{st} {msg(b)[:300]}")
        stub.set("normal")
        # Review e-governance-1: nothing was bought, so the re-send IS the purchase and re-runs its preconditions.
        hits_pre = len(stub.hits())
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id + 1000000 WHERE application_reference = ?",
                       (side,))
        st, b = resend(tside)
        with F.db("decision") as db:
            db.execute("UPDATE sharia_reviews SET pricing_id = pricing_id - 1000000 WHERE application_reference = ?",
                       (side,))
        check("[T2] a re-send while the review is not APPROVED (a pin moved, planted between the SEND_FAILED and the "
              "re-send): 409 SHARIA_REVIEW_STALE, no second order reached the broker, the trade stays SEND_FAILED",
              st == 409 and "SHARIA_REVIEW_STALE" in msg(b) and len(stub.hits()) == hits_pre
              and trade(tside).get("status") == "SEND_FAILED", f"{st} {msg(b)[:300]}; hits {hits_pre} -> "
              f"{len(stub.hits())}")
        check("[T2] ...the refusal is audited (COMMODITY_RESEND_REFUSED, naming the trade and the cancel)",
              any(f"Trade #{tside} was not re-sent" in (e.get("summary") or "")
                  for e in audit_events(side, "COMMODITY_RESEND_REFUSED")), "")
        st, b = resend(tside)
        posted = [h["body"].get("clientOrderId") for h in stub.hits() if h["method"] == "POST" and h.get("body")]
        check("[T2] the re-send carries the same clientOrderId and is ACCEPTED",
              st == 200 and b.get("status") == "ACCEPTED" and posted.count(f"COMMODITY/STUB/{side}/{fs}/1") >= 2,
              f"{st} {msg(b)[:300]}")
        n0 = len(steps(tside))
        stub.set("redirect")
        st, b = fetch(tside)
        check("[T2] a redirect is never followed: 502, nothing landed", st == 502 and "redirect" in msg(b)
              and len(steps(tside)) == n0, f"{st} {msg(b)[:300]}")
        stub.set("eicar")
        st, b = fetch(tside)
        check("[T2] an EICAR answer is stored, quarantined and lands nothing: 409 COMMODITY_EVIDENCE_QUARANTINED",
              st == 409 and "COMMODITY_EVIDENCE_QUARANTINED" in msg(b) and len(steps(tside)) == n0,
              f"{st} {msg(b)[:300]}")
        stub.set("wrong_amount")
        st, b = fetch(tside)
        check("[T2] a confirmation at the wrong amount is CONFIRMATION_DIFFERS: recorded, not applied, the trade FROZEN",
              st == 200 and b.get("status") == "FROZEN" and "CONFIRMATION_DIFFERS" in steps(tside)
              and "PURCHASE_CONFIRMED" not in steps(tside), f"{st} {msg(b)[:300]}")
        st, b = sale(tside, acceptance(side))
        check("[T2] a frozen trade cannot be sold: 409 MURABAHA_CONFIRMATION_DIFFERS",
              st == 409 and "MURABAHA_CONFIRMATION_DIFFERS" in msg(b), f"{st} {msg(b)[:200]}")
        st, b = g("POST", f"{BASE}/trades/{tside}/cancel", {}, actor=OPS)
        check("[T2] a cancel with no reason is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = cancel(tside)
        check("[T2] before ownership the frozen trade is cancelled with a reason", st == 200 and b.get("status") == "CANCELLED",
              f"{st} {msg(b)[:200]}")
        stub.set("future_ownership")
        st, b = purchase(side, fs)
        t3 = (b or {}).get("tradeId")
        st, b = fetch(t3)
        st2, b2 = sale(t3, acceptance(side))
        check("[T2] ownership the broker states for tomorrow: the sale is 409 MURABAHA_OWNERSHIP_NOT_CONFIRMED",
              st == 200 and b.get("status") == "OWNED" and st2 == 409
              and "MURABAHA_OWNERSHIP_NOT_CONFIRMED" in msg(b2), f"{st} {msg(b)[:200]}; {st2} {msg(b2)[:200]}")
        stub.set("differ")
        st, b = fetch(t3)
        check("[T2] a differing re-delivery of the purchase confirmation freezes the trade, the difference named",
              st == 200 and b.get("status") == "FROZEN"
              and any(x.get("outcome") == "DIFFERS" and "time" in str(x.get("reason")) for x in b.get("landed") or []),
              f"{st} {msg(b)[:300]}")
        st, b = cancel(t3)
        check("[T2] after ownership a trade is not cancelled: 409 MURABAHA_CANCEL_AFTER_OWNERSHIP",
              st == 409 and "MURABAHA_CANCEL_AFTER_OWNERSHIP" in msg(b), f"{st} {msg(b)[:200]}")
        stub.set("normal")

        print("\n-- [T2] an order answer the integrity check quarantines (review e-governance-3) --")
        stub.set("eicar_order")
        st, b = purchase(dual, fd1)
        td1 = trade_id_of(dual, fd1)
        sf = step_of(td1, "SEND_FAILED")
        check("[T2] an order answer carrying EICAR is stored and quarantined, never read: 409 "
              "COMMODITY_EVIDENCE_QUARANTINED, the trade SEND_FAILED with the stored answer as evidence, no broker "
              "reference taken from it", st == 409 and "COMMODITY_EVIDENCE_QUARANTINED" in msg(b)
              and trade(td1).get("status") == "SEND_FAILED" and not trade(td1).get("brokerOrderRef")
              and sf.get("evidenceDocumentId") and "ORDER_ACCEPTED" not in steps(td1), f"{st} {msg(b)[:300]}")
        check("[T2] ...audited COMMODITY_EVIDENCE_QUARANTINED on the trade",
              len(trade_events(td1, "COMMODITY_EVIDENCE_QUARANTINED")) == 1, "")
        stub.set("normal")
        # Review e-r2-2: a re-send is the same order, so it names the buyer the order named, not the record edited since.
        must(*broker("STUB", good_broker(stub.base, buyerId="BANK-ILLUSTRATIVE-2")), "STUB re-approved, another buyerId")
        st, b = resend(td1)
        resent = next((h for h in reversed(stub.hits()) if h["method"] == "POST"), {}).get("body") or {}
        must(*broker("STUB", good_broker(stub.base)), "STUB buyerId restored")
        check("[T2] ...the re-send (same clientOrderId) is ACCEPTED on a clean answer, stored as evidence",
              st == 200 and b.get("status") == "ACCEPTED" and step_of(td1, "ORDER_ACCEPTED").get("evidenceDocumentId"),
              f"{st} {msg(b)[:300]}")
        check("[T2] ...and it names the buyer the order named (BANK-ILLUSTRATIVE-1), not the record's buyerId edited "
              "since the order (review e-r2-2)", resent.get("buyerId") == "BANK-ILLUSTRATIVE-1"
              and resent.get("clientOrderId") == trade(td1).get("clientOrderId"), str(resent))

        print("\n-- [T2] confirmations out of order, partial or for another owner (review e-testhonesty-1, "
              "e-correctness-3) --")
        stub.set("ownership_only")
        st, b = fetch(td1)
        own_row = next((x for x in (b or {}).get("landed") or [] if x.get("type") == "OWNERSHIP_TRANSFERRED"), {})
        check("[T2] ownership with no purchase confirmation does not land: NOT_LANDED ('lands on a later fetch'), the "
              "trade stays ACCEPTED, no OWNERSHIP_TRANSFERRED step", st == 200 and own_row.get("outcome") == "NOT_LANDED"
              and "later fetch" in str(own_row.get("reason")) and trade(td1).get("status") == "ACCEPTED"
              and "OWNERSHIP_TRANSFERRED" not in steps(td1), f"{st} {msg(b)[:300]}")
        st, b = sale(td1, acceptance(dual))
        check("[T2] ...and the sale is refused: 409 MURABAHA_OWNERSHIP_NOT_CONFIRMED",
              st == 409 and "MURABAHA_OWNERSHIP_NOT_CONFIRMED" in msg(b), f"{st} {msg(b)[:200]}")
        stub.set("wrong_owner")
        st, b = fetch(td1)
        check("[T2] an ownership naming another owner than the order's buyerId is CONFIRMATION_DIFFERS: recorded, not "
              "applied, the trade FROZEN, the owner named", st == 200 and b.get("status") == "FROZEN"
              and outcomes(b, "OWNERSHIP_TRANSFERRED") == ["DIFFERS"] and "OWNERSHIP_TRANSFERRED" not in steps(td1)
              and any("ANOTHER CLIENT" in str(x.get("reason")) and "BANK-ILLUSTRATIVE-1" in str(x.get("reason"))
                      for x in b.get("landed") or []), f"{st} {msg(b)[:400]}")
        must(*cancel(td1), "cancel the frozen trade")
        stub.set("normal")
        st, b = purchase(dual, fd1)
        td2 = (b or {}).get("tradeId")
        stub.set("partial_ownership")
        st, b = fetch(td2)
        check("[T2] an ownership of part of the confirmed purchase (50 of 100 TONNE) is CONFIRMATION_DIFFERS, the trade "
              "FROZEN, the quantity named", st == 200 and b.get("status") == "FROZEN"
              and outcomes(b) == ["LANDED", "DIFFERS"] and "OWNERSHIP_TRANSFERRED" not in steps(td2)
              and any("quantity 50" in str(x.get("reason")) for x in b.get("landed") or []), f"{st} {msg(b)[:400]}")
        must(*cancel(td2), "cancel the frozen trade")

        print("\n-- [T2] an answer that arrives after a cancel (review e-governance-2) --")
        stub.set("delay")
        box = {}
        th = threading.Thread(target=lambda: box.update(res=purchase(dual, fd1)), daemon=True)
        th.start()
        td3, deadline = None, time.time() + 20
        while time.time() < deadline:
            cand = trade_id_of(dual, fd1)
            if cand not in (None, td1, td2) and trade(cand).get("status") == "ORDERED":
                td3 = cand
                break
            time.sleep(0.1)
        st_c, b_c = cancel(td3, reason="e2e: cancelled while the order was in flight") if td3 else (0, None)
        th.join(timeout=30)
        st, b = box.get("res") or (0, None)
        na = step_of(td3, "ORDER_ANSWER_NOT_APPLIED") if td3 else {}
        check("[T2] the broker's ACCEPTED answer to an order cancelled while in flight is recorded, never applied: an "
              "ORDER_ANSWER_NOT_APPLIED step with the broker's reference and the stored answer, the trade stays "
              "CANCELLED", st_c == 200 and st == 200 and trade(td3).get("status") == "CANCELLED"
              and "ACCEPTED as BRK-" in str(na.get("detail")) and na.get("evidenceDocumentId")
              and "ORDER_ACCEPTED" not in steps(td3), f"cancel {st_c} {msg(b_c)[:200]}; {st} {msg(b)[:300]}; {na}")
        check("[T2] ...and audited COMMODITY_ORDER_ANSWER_NOT_APPLIED", td3 is not None
              and len(trade_events(td3, "COMMODITY_ORDER_ANSWER_NOT_APPLIED")) == 1, "")

        def in_flight(mode, seen):
            """Purchase on fd1 while the stub answers after 3 s as <mode>; cancel the trade while its order is in flight.
            Returns (trade id, cancel status, cancel body, purchase status, purchase body)."""
            stub.set(mode)
            res = {}
            worker = threading.Thread(target=lambda: res.update(res=purchase(dual, fd1)), daemon=True)
            worker.start()
            tid, until = None, time.time() + 20
            while time.time() < until:
                cand = trade_id_of(dual, fd1)
                if cand is not None and cand not in seen and trade(cand).get("status") == "ORDERED":
                    tid = cand
                    break
                time.sleep(0.1)
            sc, bc = cancel(tid, reason=f"e2e: cancelled while the order was in flight ({mode})") if tid else (0, None)
            worker.join(timeout=30)
            stub.set("normal")
            return (tid, sc, bc) + (res.get("res") or (0, None))

        def no_resend_hint(m):
            return "/resend" not in m and "re-send it" not in m

        # Review e-r2-4: the caller of an order whose trade was cancelled in flight is never told to re-send it.
        seen = {td1, td2, td3}
        tdu, st_c, b_c, st, b = in_flight("delay+unstated", seen)
        seen.add(tdu)
        na = step_of(tdu, "ORDER_ANSWER_NOT_APPLIED") if tdu else {}
        check("[T2] an answer Helix cannot use, arriving after a cancel, is recorded beside the trade and answered 409 "
              "COMMODITY_ORDER_ANSWER_NOT_APPLIED naming the status the trade keeps (CANCELLED), never 'Nothing was "
              "bought; re-send it' (review e-r2-4)", st_c == 200 and st == 409
              and "COMMODITY_ORDER_ANSWER_NOT_APPLIED" in msg(b) and "stays CANCELLED" in msg(b)
              and no_resend_hint(msg(b)) and trade(tdu).get("status") == "CANCELLED"
              and "could not use" in str(na.get("detail")) and na.get("evidenceDocumentId")
              and "SEND_FAILED" not in steps(tdu), f"cancel {st_c} {msg(b_c)[:200]}; {st} {msg(b)[:400]}; {na}")
        tdq, st_c, b_c, st, b = in_flight("delay+eicar_order", seen)
        seen.add(tdq)
        na = step_of(tdq, "ORDER_ANSWER_NOT_APPLIED") if tdq else {}
        check("[T2] ...a quarantined answer after a cancel likewise: 409 COMMODITY_ORDER_ANSWER_NOT_APPLIED naming the "
              "quarantine and CANCELLED, not the generic quarantine refusal; the trade stays CANCELLED, nothing read",
              st_c == 200 and st == 409 and "COMMODITY_ORDER_ANSWER_NOT_APPLIED" in msg(b)
              and "quarantined" in msg(b) and "stays CANCELLED" in msg(b) and no_resend_hint(msg(b))
              and trade(tdq).get("status") == "CANCELLED" and not trade(tdq).get("brokerOrderRef")
              and na.get("evidenceDocumentId") and "SEND_FAILED" not in steps(tdq),
              f"cancel {st_c} {msg(b_c)[:200]}; {st} {msg(b)[:400]}; {na}")
        tdn, st_c, b_c, st, b = in_flight("delay+down", seen)
        seen.add(tdn)
        check("[T2] ...and no answer at all after a cancel is still the broker's 502, saying the trade became "
              "CANCELLED and is not re-sent, with no re-send hint; nothing is recorded beside it", st_c == 200
              and st == 502 and "COMMODITY_BROKER_UNAVAILABLE" in msg(b) and "became CANCELLED" in msg(b)
              and no_resend_hint(msg(b)) and trade(tdn).get("status") == "CANCELLED"
              and "ORDER_ANSWER_NOT_APPLIED" not in steps(tdn) and "SEND_FAILED" not in steps(tdn),
              f"cancel {st_c} {msg(b_c)[:200]}; {st} {msg(b)[:400]}")
        stub.set("normal")
        st, b = purchase(dual, fd1)
        td4 = (b or {}).get("tradeId")
        stub.set("duplicate")
        st, b = fetch(td4)
        check("[T2] the purchase confirmation listed twice in one answer lands once, its copy a REPLAY; ownership "
              "follows (OWNED)", st == 200 and b.get("status") == "OWNED"
              and outcomes(b) == ["LANDED", "REPLAY", "LANDED"] and steps(td4).count("PURCHASE_CONFIRMED") == 1,
              f"{st} {msg(b)[:400]}")
        stub.set("normal")

        print("\n-- [T2] a pending or approved amendment and the purchase (review e-correctness-2) --")
        st, am = propose_amount(dual, fd2, 800_000)
        aid = (am or {}).get("id") if st == 200 else None
        check("[T2] an amendment of the second Murabaha's amount is PROPOSED", st == 200 and (am or {}).get("status")
              == "PROPOSED", f"{st} {msg(am)[:240]}")
        hits_pre = len(stub.hits())
        st, b = purchase(dual, fd2)
        check("[T2] a purchase on a facility with a PROPOSED amendment: 409 MURABAHA_AMENDMENT_PENDING naming it, no "
              "trade recorded and nothing sent", st == 409 and "MURABAHA_AMENDMENT_PENDING" in msg(b)
              and f"#{aid}" in msg(b) and trade_id_of(dual, fd2) is None and len(stub.hits()) == hits_pre,
              f"{st} {msg(b)[:300]}; hits {hits_pre} -> {len(stub.hits())}")
        if st == 200:
            cancel((b or {}).get("tradeId"), reason="e2e: a mutant run's trade, cancelled to go on")
        must(*g("POST", f"/decision/api/sharia/{dual}/amendments/{aid}/convene", {"note": "e2e"}, actor=F.CONVENER),
             "convene the amendment's round")
        for sch in F.SCHOLARS[:2]:
            must(*F.opine(dual, sch), f"opinion {sch} on the amendment")
        t, box = purchase_held(stack, dual, fd2)
        st_a, b_a = approve_amendment(aid)
        st, b = release_held(stack, dual, t, box)
        fac2 = next((f for f in (g("GET", f"/origination/api/applications/{dual}/facilities")[1] or [])
                     if f.get("reference") == fd2), {})
        check("[T2] an amendment approved while a purchase was between its reads and its write: the approval commits "
              "(the amount of record moves) and the purchase is 409 MURABAHA_AMOUNT_MOVED — no trade at the old "
              "amount, nothing sent", st_a == 200 and float(fac2.get("amount") or 0) == 800_000
              and st == 409 and "MURABAHA_AMOUNT_MOVED" in msg(b) and trade_id_of(dual, fd2) is None
              and len(stub.hits()) == hits_pre, f"approve {st_a} {msg(b_a)[:200]}; {st} {msg(b)[:300]}; "
              f"hits {hits_pre} -> {len(stub.hits())}")
        if st == 200:
            cancel((b or {}).get("tradeId"), reason="e2e: a mutant run's trade, cancelled to go on")
        st, b = purchase(dual, fd2)
        td5 = (b or {}).get("tradeId")
        order = next((h for h in reversed(stub.hits()) if h["method"] == "POST"), {}).get("body") or {}
        check("[T2] ...a purchase ordered again goes out at the amended amount of record",
              st == 200 and b.get("status") == "ACCEPTED" and num(b.get("amount")) == num(800_000)
              and float(order.get("amount") or 0) == 800_000, f"{st} {msg(b)[:300]}; {order}")
        stub.set("ownership_first")
        st, b = fetch(td5)
        stub.set("normal")
        order_of_steps = [x for x in steps(td5) if x in ("PURCHASE_CONFIRMED", "OWNERSHIP_TRANSFERRED")]
        check("[T2] ownership listed before the purchase confirmation lands after it: PURCHASE_CONFIRMED then "
              "OWNERSHIP_TRANSFERRED, the trade OWNED", st == 200 and b.get("status") == "OWNED"
              and order_of_steps == ["PURCHASE_CONFIRMED", "OWNERSHIP_TRANSFERRED"], f"{st} {msg(b)[:300]}; "
              f"{steps(td5)}")

        print("\n-- [T2] the figures of record --")
        check("[T2] the rating, pricing and capital rows of every deal are byte-identical across every step",
              all(figures(r) == before[r] for r in before), "")
    finally:
        stack.stop()
        stub.stop()


def trade_id_of(ref, fref):
    for f in view(ref).get("facilities") or []:
        if f.get("facilityRef") == fref and f.get("trades"):
            return f["trades"][-1]["tradeId"]
    return None


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
