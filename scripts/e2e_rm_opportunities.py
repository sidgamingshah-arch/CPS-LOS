#!/usr/bin/env python3
"""
F4 — book-level RM next-best-action (decision-service /api/opportunities).

Through the gateway (HELIX_GATEWAY, default the integrated stack; `--private` boots its own stack — see
scripts/_knowledge_harness.py). The suite gives one RM two obligors — P with an approved deal, a built limit tree
whose root expires in 45 days, a client planning template and a profile naming a key supplier and customer; Q with
nothing — and a second RM one obligor R.

What is asserted:
  1. The governed policy: OPPORTUNITY_SCORING / DEFAULT is read from config-service (MASTER vN, or BUILT_IN_DEFAULT
     labelled); the maker-checker gate refuses weights that do not sum to 100 and an unknown factor (400).
  2. Who reads whose book: X-Actor required (400); an RM reads their own book and not another RM's (403); an RM head
     reads any RM's; a credit officer holds no opportunity role (403).
  3. The score is deterministic and explained: every factor's weight is the policy's, contribution = weight × signal,
     score = Σ contributions (floored at 0), the band follows the policy's bands; the renewal fact is the limit
     tree's expiry, the headroom fact the root limit's available ÷ sanctioned in its own currency, the whitespace the
     client planning template's products; Q's factors are NOT_STATED with reasons and score 0; R is not in the book.
  4. Actions: X-Actor, reason and a known action are required (400); only the RM of record or an RM head records one
     (403); TAKEN / DISMISSED are recorded with the server's score snapshot and stamped HUMAN; nothing contacts anyone.
  5. Conversion: an application created before the action, or of another counterparty, is refused (409
     CONVERSION_NOT_VERIFIED); one created after it, for the same counterparty, converts; a second conversion is 409;
     the book's conversion summary counts taken / dismissed / converted.
  6. Value-chain leads: OFF by policy — a proposal is 409 VALUE_CHAIN_LEADS_DISABLED and no candidate is listed; once a
     maker-checker change turns them on, the names the profile states are candidates, a name it does not state is 409,
     a duplicate is 409, an RM cannot approve (403), the proposer cannot approve their own (403), an RM head approves;
     contacted stays false. The policy is restored to OFF.
  7. Safety contract: P's rating, pricing, capital, decisions, covenants, proposals, limits and status, and its client
     planning template versions are byte-identical after every score, action and lead.

Run:  python3 scripts/e2e_rm_opportunities.py [--private]
"""
import copy
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, check, must, q  # noqa: E402

OP = "/decision/api/opportunities"
SUF = K.SUF
RM1, RM2 = f"rm.opa{SUF}", f"rm.opb{SUF}"
SUPPLIER = f"Shakti Castings {SUF}"
CUSTOMER = f"Northwind Motors {SUF}"
MASTER = "/config/api/masters/OPPORTUNITY_SCORING"


def obligor(book, ref):
    return next((o for o in (book or {}).get("obligors", []) if o.get("counterpartyRef") == ref), None)


def factor(o, name):
    return next((f for f in (o or {}).get("factors", []) if f.get("factor") == name), {})


def submit_policy(payload, maker="config.admin", checker="config.checker", approve=True):
    st, rec = call("POST", MASTER, {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload,
                                    "comment": "e2e_rm_opportunities"}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)


def run(provider):  # noqa: ARG001 — deterministic: no model is called on this path
    today = dt.datetime.now(dt.timezone.utc).date()
    print("\n-- 0. identities and the book --")
    for key, name in ((RM1, "Opportunity RM A"), (RM2, "Opportunity RM B")):
        K.seed_actor(key, f"{name} (F4 suite)", ["RM"])
    K.invalidate_rbac()
    cpP = K.make_cp("OppP", RM1, profile={"keySuppliers": [SUPPLIER], "keyCustomers": [CUSTOMER]})
    cpQ = K.make_cp("OppQ", RM1)
    cpR = K.make_cp("OppR", RM2)
    refP = K.make_deal(cpP, rm=RM1)
    K.route_and_decide(refP, "APPROVE", f"Within appetite ({SUF}).")
    must(*call("POST", f"/limits/api/limits/build/{refP}", actor="credit.ops"), "build limits")
    _, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={q(refP)}")
    root = next((n for n in nodes or [] if n.get("level") == 0), None)
    expiry = (today + dt.timedelta(days=45)).isoformat()
    must(*call("POST", f"/limits/api/limits/{root['id']}/extend", {"expiryDate": expiry}, actor="credit.ops"), "set expiry")
    must(*call("POST", f"/decision/api/cpt/{cpP['reference']}/generate", {}, actor=RM1), "client planning template")
    before = K.figures_of_record(refP)
    _, cpt_before = call("GET", f"/decision/api/cpt/{cpP['reference']}/versions")

    print("\n-- 1. the governed policy --")
    st, pol = call("GET", f"{OP}/policy")
    check("the policy is the OPPORTUNITY_SCORING master's (or the labelled built-in default)", st == 200
          and (str(pol.get("source")).startswith("MASTER v") or pol.get("source") == "BUILT_IN_DEFAULT"), K.canon(pol)[:300])
    payload = pol.get("payload") or {}
    check("value-chain leads are OFF as shipped", (payload.get("valueChainLeads") or {}).get("enabled") is False, K.canon(payload.get("valueChainLeads")))
    bad = copy.deepcopy(payload)
    bad["factors"]["WALLET_SHARE"]["weight"] = 10
    st, b = submit_policy(bad, approve=False)
    check("weights that do not sum to 100 are refused 400 at submit", st == 400 and "sum to 100" in K.msg(b), f"{st} {b}")
    bad = copy.deepcopy(payload)
    bad["factors"]["SOCIAL_MEDIA_BUZZ"] = {"weight": 0}
    st, b = submit_policy(bad, approve=False)
    check("an unknown factor is refused 400", st == 400 and "not a known factor" in K.msg(b), f"{st} {b}")

    print("\n-- 2. who reads whose book --")
    st, b = call("GET", f"{OP}/book", actor=None)
    check("no X-Actor is refused 400", st == 400, f"{st} {b}")
    st, book = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    check("an RM reads their own book", st == 200 and book.get("rm") == RM1, f"{st} {K.msg(book)[:200]}")
    st, b = call("GET", f"{OP}/book?rm={q(RM2)}", actor=RM1)
    check("an RM cannot read another RM's book (403)", st == 403, f"{st} {b}")
    st, b = call("GET", f"{OP}/book?rm={q(RM1)}", actor="rm.head", timeout=300)
    check("an RM head reads any RM's book", st == 200 and b.get("rm") == RM1, f"{st} {K.msg(b)[:200]}")
    st, b = call("GET", f"{OP}/book", actor="credit.officer")
    check("a credit officer holds no opportunity role (403)", st == 403, f"{st} {b}")

    print("\n-- 3. the score is deterministic and explained --")
    oP, oQ = obligor(book, cpP["reference"]), obligor(book, cpQ["reference"])
    check("P and Q are in RM A's book; R is not", oP and oQ and obligor(book, cpR["reference"]) is None,
          [o.get("counterpartyRef") for o in book.get("obligors", [])])
    fw = {k: (v.get("penalty") if k == "CONDUCT_EWS" else v.get("weight")) for k, v in (book["policy"]["payload"]["factors"]).items()}
    ok_w = all(f.get("weight") == fw.get(f.get("factor")) for f in oP.get("factors", []))
    ok_c = all(abs(f["contribution"] - round((-1 if f["penalty"] else 1) * f["weight"] * f["signal"], 1)) < 0.11
               for f in oP.get("factors", []))
    check("every factor's weight is the policy's, and contribution = weight × signal", ok_w and ok_c, K.canon(oP.get("factors"))[:400])
    total = max(0, round(sum(f["contribution"] for f in oP["factors"]), 1))
    bands = book["policy"]["payload"]["bands"]
    band = "HIGH" if total >= bands["HIGH"] else "MEDIUM" if total >= bands["MEDIUM"] else "LOW"
    check("the score is the sum of the contributions and the band follows the policy's bands",
          abs(oP["score"] - total) < 0.11 and oP["band"] == band, f"{oP['score']} {oP['band']} vs {total} {band}")
    ren = factor(oP, "RENEWAL_DUE")
    check("the renewal fact is the limit tree's expiry (45 days) and the factor is on", ren.get("status") == "READ"
          and ren["facts"]["expiryDate"] == expiry and ren["facts"]["daysToExpiry"] == 45 and ren["signal"] == 1.0, K.canon(ren)[:300])
    _, view = call("GET", f"/limits/api/limits/view?cif={q(cpP['reference'])}")
    vroot = next((n for n in (view or {}).get("nodes", []) if n.get("level") == 0), {})
    hd = factor(oP, "UTILISATION_HEADROOM")
    check("the headroom fact is the root limit's available ÷ sanctioned, in its own currency",
          hd.get("status") == "READ" and hd["facts"]["available"] == vroot.get("available")
          and hd["facts"]["sanctioned"] == vroot.get("sanctioned") and hd["facts"]["currency"] == vroot.get("currency")
          and abs(hd["facts"]["headroomPct"] - round(100 * vroot["available"] / vroot["sanctioned"], 1)) < 0.06, K.canon(hd)[:300])
    _, cpt = call("GET", f"/decision/api/cpt/{cpP['reference']}")
    cs = factor(oP, "CROSS_SELL_WHITESPACE")
    check("the whitespace fact is the client planning template's products not held", cs.get("status") == "READ"
          and cs["facts"]["productsNotHeld"] == (cpt or {}).get("potentialCrossSell"), K.canon(cs)[:300])
    ws = factor(oP, "WALLET_SHARE")
    check("wallet share is stated in the wallet's currency, or NOT_STATED with the reason (never converted)",
          (ws.get("status") == "READ" and ws["facts"]["walletCurrency"] in (ws["facts"].get("exposureByCurrency") or {}))
          or (ws.get("status") == "NOT_STATED" and ws.get("reason")), K.canon(ws)[:300])
    check("Q's factors are NOT_STATED with reasons and it scores 0", oQ["score"] == 0 and all(
        f.get("status") == "NOT_STATED" and f.get("reason") for f in oQ["factors"] if f["factor"] != "CONDUCT_EWS"), K.canon(oQ)[:400])
    check("the book says it is advisory and contacts no one", book.get("advisory") is True and book.get("contactsAnyone") is False
          and "never contacts anyone" in book.get("statement", ""), "")

    print("\n-- 4. acting on an opportunity --")
    body = {"counterpartyRef": cpP["reference"], "opportunityType": "RENEWAL_DUE", "action": "TAKEN",
            "reason": "Renewal discussion booked with the CFO"}
    st, b = call("POST", f"{OP}/actions", body, actor=None)
    check("no X-Actor is refused 400", st == 400, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", dict(body, reason=" "), actor=RM1)
    check("no reason is refused 400", st == 400 and "reason" in K.msg(b), f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", dict(body, action="EMAILED"), actor=RM1)
    check("an unknown action is refused 400", st == 400, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", body, actor=RM2)
    check("an RM who is not the RM of record is refused 403 naming the owner", st == 403 and RM1 in K.msg(b), f"{st} {b}")
    st, b = call("POST", f"{OP}/actions", body, actor="credit.officer")
    check("an identity without an opportunity role is refused 403", st == 403, f"{st} {b}")
    st, taken = call("POST", f"{OP}/actions", body, actor=RM1, timeout=300)
    check("the RM of record records it TAKEN, with the server's score snapshot", st == 200 and taken.get("status") == "TAKEN"
          and abs((taken.get("scoreSnapshot") or {}).get("score", -1) - oP["score"]) < 0.11
          and taken.get("policySource") == book["policy"]["source"], K.canon(taken)[:300])
    check("...and is told the platform contacts no one", "contacts no one" in taken.get("statement", ""), "")
    st, dis = call("POST", f"{OP}/actions", {"counterpartyRef": cpQ["reference"], "opportunityType": "GENERAL",
                                             "action": "DISMISSED", "reason": "No borrowing need this year"}, actor=RM1, timeout=300)
    check("Q is dismissed with its reason", st == 200 and dis.get("status") == "DISMISSED", f"{st} {dis}")
    ev = K.audit("decision", "Opportunity", cpP["reference"])
    check("the action is a HUMAN audit event, stating contacted false",
          any(e.get("eventType") == "OPPORTUNITY_TAKEN" and e.get("actorType") == "HUMAN"
              and (e.get("detail") or {}).get("contacted") is False for e in ev), str(ev)[:300])

    print("\n-- 5. conversion --")
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refP}, actor=RM1)
    check("an application created before the action is refused 409", st == 409 and "CONVERSION_NOT_VERIFIED" in K.msg(b), f"{st} {b}")
    refR = K.make_deal(cpR, rated=False, rm=RM2)
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refR}, actor=RM1)
    check("another counterparty's application is refused 409", st == 409 and "CONVERSION_NOT_VERIFIED" in K.msg(b), f"{st} {b}")
    refNew = K.make_deal(cpP, rated=False, rm=RM1)
    st, conv = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refNew, "note": "renewal raised"}, actor=RM1)
    check("an application of P created after the action converts it", st == 200 and conv.get("status") == "CONVERTED"
          and conv.get("conversionRef") == refNew and conv.get("convertedBy") == RM1, f"{st} {conv}")
    st, b = call("POST", f"{OP}/actions/{taken['id']}/convert", {"applicationReference": refNew}, actor=RM1)
    check("a second conversion is 409", st == 409, f"{st} {b}")
    st, b = call("POST", f"{OP}/actions/{dis['id']}/convert", {"applicationReference": refNew}, actor=RM1)
    check("a dismissed opportunity does not convert (409)", st == 409, f"{st} {b}")
    st, book2 = call("GET", f"{OP}/book", actor=RM1, timeout=300)
    c = (book2 or {}).get("conversion", {})
    check("the book's conversion summary: 1 taken, 1 converted, 1 dismissed, 100 percent",
          c.get("taken") == 1 and c.get("converted") == 1 and c.get("dismissed") == 1 and c.get("conversionRatePct") == 100.0, K.canon(c))

    print("\n-- 6. value-chain leads --")
    lead = {"sourceCounterpartyRef": cpP["reference"], "leadName": SUPPLIER, "relation": "SUPPLIER", "note": "large supplier"}
    st, b = call("POST", f"{OP}/leads", lead, actor=RM1)
    check("leads OFF: a proposal is 409 VALUE_CHAIN_LEADS_DISABLED", st == 409 and "VALUE_CHAIN_LEADS_DISABLED" in K.msg(b), f"{st} {b}")
    st, ld = call("GET", f"{OP}/leads", actor=RM1, timeout=300)
    check("...and no candidate is listed", st == 200 and ld.get("enabled") is False and ld.get("candidates") == [], K.canon(ld)[:300])
    on = copy.deepcopy(payload)
    on["valueChainLeads"]["enabled"] = True
    st, b = submit_policy(on)
    check("a maker-checker change turns leads on", st == 200, f"{st} {b}")
    try:
        st, ld = call("GET", f"{OP}/leads", actor=RM1, timeout=300)
        names = {(c.get("leadName"), c.get("relation")) for c in ld.get("candidates", [])}
        check("the names P's profile states are candidates", ld.get("enabled") is True and (SUPPLIER, "SUPPLIER") in names
              and (CUSTOMER, "CUSTOMER") in names, str(names))
        st, b = call("POST", f"{OP}/leads", dict(lead, leadName=f"Unknown Foundry {SUF}"), actor=RM1)
        check("a name the value chain does not state is 409", st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b), f"{st} {b}")
        st, l1 = call("POST", f"{OP}/leads", lead, actor=RM1)
        check("the RM proposes a stated supplier: PROPOSED, contacted false", st == 200 and l1.get("status") == "PROPOSED"
              and l1.get("contacted") is False and SUPPLIER == l1.get("leadName"), f"{st} {l1}")
        st, b = call("POST", f"{OP}/leads", lead, actor=RM1)
        check("a duplicate proposal is 409", st == 409, f"{st} {b}")
        st, b = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": True}, actor=RM1)
        check("an RM cannot approve a lead (403)", st == 403, f"{st} {b}")
        st, l2 = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cpP["reference"], "leadName": CUSTOMER,
                                              "relation": "CUSTOMER"}, actor="rm.head")
        st, b = call("POST", f"{OP}/leads/{(l2 or {}).get('id')}/decision", {"approve": True}, actor="rm.head")
        check("the proposer cannot approve their own lead (403)", st == 403 and "proposer" in K.msg(b), f"{st} {b}")
        st, b = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": False}, actor="rm.head")
        check("a rejection needs a reason (400)", st == 400, f"{st} {b}")
        st, ap = call("POST", f"{OP}/leads/{l1['id']}/decision", {"approve": True, "note": "fine to approach"}, actor="rm.head")
        check("an RM head approves it; contacted stays false", st == 200 and ap.get("status") == "APPROVED"
              and ap.get("decidedBy") == "rm.head" and ap.get("contacted") is False, f"{st} {ap}")
    finally:
        off = copy.deepcopy(payload)
        off["valueChainLeads"]["enabled"] = False
        st, b = submit_policy(off)
        check("the policy is restored to leads OFF", st == 200, f"{st} {b}")

    print("\n-- 7. nothing of record moved --")
    after = K.figures_of_record(refP)
    _, cpt_after = call("GET", f"/decision/api/cpt/{cpP['reference']}/versions")
    moved = [k for k in before if before[k] != after[k]]
    check("P's rating, pricing, capital, decisions, covenants, proposals, limits and status are byte-identical", not moved, str(moved))
    check("P's client planning templates are unchanged", K.canon(cpt_before) == K.canon(cpt_after), "")


if __name__ == "__main__":
    K.main_with("e2e_rm_opportunities", run)
