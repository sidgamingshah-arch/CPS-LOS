#!/usr/bin/env python3
"""
RM reassignment and owner-only withdrawal (owner decision, 2026-12-02).

  "The deal's own RM can withdraw, but there has to be a reassign feature in case the RM is unavailable or has
   left the organisation."

The deal's own RM is counterparty-service's RM of record for the deal's counterparty (`rmId`). It moves only on an
ACCEPTED ownership transfer, and no transfer is decided by the person who asked for it:

  ASSIGN    the owning RM hands it over          -> the receiving RM accepts
  CLAIM     an RM asks to take it over           -> the owning RM or an RM head accepts, never the claimer
  REASSIGN  an RM head moves it (owner absent)   -> the receiving RM accepts; reason required; never to themself
  BOOK      REASSIGN for every counterparty an RM owns, one batch the receiving RM accepts at once

and origination's withdrawal follows the RM of record (helix.origination.withdraw.owner-only, ON by default, no
override role by default): the owner withdraws, nobody else does — not even an RM head, who reassigns instead.

Sections:
  1. identities: four RMs and an AI agent holding RM, governed through ACTOR_ROLE (maker-checker)
  2. ASSIGN: only the owner may hand over; the receiving RM accepts; one pending transfer at a time
  3. CLAIM: the claimer cannot approve their own claim; the owner (or an RM head) decides
  4. REASSIGN: RM-head only, reason required, never to themself, the receiver must hold an RM role and be a person;
     a pending transfer is SUPERSEDED; the receiving RM accepts
  5. owner-only withdrawal: a non-owner RM and an RM head are 403 naming the owner and the REASSIGN remedy; after the
     head's reassignment is accepted the OLD owner is refused and the NEW owner withdraws
  6. book reassignment: every counterparty of a departing RM moves as one batch, transfers waiting on the departing
     RM are superseded, the receiving RM accepts the batch in one act, the audit trail names each step
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
INIT = "/counterparty/api/initiation"


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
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
        print(f"== e2e_rm_reassignment: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def seed_actor(key, display, roles):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ACTOR_ROLE {key}")


def make_cp(tag, rm):
    body = {"legalName": f"Reassign {tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD",
            "registrationNo": f"RA{tag}{SUF}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
            "sector": "MANUFACTURING", "country": "IN", "listedEntity": False, "regulatedFi": False,
            "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False,
            "rmId": rm}
    st, cp = call("POST", "/counterparty/api/counterparties", body, actor="rm.user")
    cp = must(st, cp, f"create counterparty {tag}")
    return cp


def make_app(cp):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": cp["segment"], "facilityType": "TERM_LOAN",
        "requestedAmount": 50_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": 50_000_000, "secured": True}, actor="rm.user")
    return must(st, app, f"create application for {cp['reference']}")


def rm_of(cp_id):
    st, cp = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    return must(st, cp, f"read counterparty {cp_id}").get("rmId")


def request(cp_id, body, actor):
    return call("POST", f"{INIT}/counterparties/{cp_id}/ownership/request", body, actor=actor)


def decide(aid, accept, actor):
    return call("POST", f"{INIT}/ownership/{aid}/decision?accept={'true' if accept else 'false'}", actor=actor)


def history(cp_id):
    st, rows = call("GET", f"{INIT}/counterparties/{cp_id}/ownership")
    return rows if st == 200 and isinstance(rows, list) else []


def trail(cp_ref):
    st, rows = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp_ref}")
    return rows if st == 200 and isinstance(rows, list) else []


def withdraw(ref, actor):
    return call("PATCH", f"/origination/api/applications/{ref}/status", {"status": "WITHDRAWN"}, actor=actor)


def status_of(ref):
    st, a = call("GET", f"/origination/api/applications/{ref}")
    return must(st, a, f"read application {ref}").get("status")


R1, R2, R3, R4 = f"rm.a{SUF}", f"rm.b{SUF}", f"rm.c{SUF}", f"rm.d{SUF}"
AI_RM = f"ai.rm{SUF}"
HEAD = "rm.head"

print("== 1. identities (governed ACTOR_ROLE, maker-checker) ==")
for key, name in ((R1, "Departing RM"), (R2, "Receiving RM"), (R3, "Claiming RM"), (R4, "Bystander RM")):
    seed_actor(key, f"{name} (reassignment suite)", ["RM"])
seed_actor(AI_RM, "AI agent holding RM (reassignment suite)", ["AI_AGENT", "RM"])
for svc in ("counterparty", "origination"):
    call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")
st, pol = call("GET", f"{INIT}/ownership/policy")
check("the ownership policy states the reassign role (RM_HEAD by default), the three reasons and the three modes",
      st == 200 and pol.get("reassignRoles") == ["RM_HEAD"]
      and pol.get("reasons") == ["RM_UNAVAILABLE", "RM_LEFT_ORGANISATION", "PORTFOLIO_REBALANCE"]
      and pol.get("modes") == ["ASSIGN", "CLAIM", "REASSIGN"], f"{st} {pol}")

print("\n== 2. ASSIGN — only the owner hands over; the receiving RM accepts ==")
cpA = make_cp("A", R1)
check("the counterparty records its RM of record", cpA.get("rmId") == R1, str(cpA.get("rmId")))
st, b = request(cpA["id"], {"toRm": R2, "mode": "ASSIGN"}, R4)
check("a non-owner RM cannot hand it over (403 naming the owner and the CLAIM / REASSIGN alternatives)",
      st == 403 and R1 in msg(b) and "CLAIM" in msg(b) and "REASSIGN" in msg(b), f"{st} {msg(b)}")
st, b = request(cpA["id"], {"toRm": R1, "mode": "ASSIGN"}, R1)
check("a hand-over to the current owner is 409 ALREADY_OWNER", st == 409 and "ALREADY_OWNER" in msg(b), f"{st} {msg(b)}")
st, b = request(cpA["id"], {"toRm": "system", "mode": "ASSIGN"}, R1)
check("a system principal cannot receive ownership (403)", st == 403, f"{st} {msg(b)}")
st, b = request(cpA["id"], {"toRm": AI_RM, "mode": "ASSIGN"}, R1)
check("an AI agent cannot receive ownership even holding RM (403 naming AI_AGENT)",
      st == 403 and "AI_AGENT" in msg(b), f"{st} {msg(b)}")
st, b = request(cpA["id"], {"toRm": R2, "mode": "ASSIGN"}, None)
check("a transfer with no X-Actor is 400, never a defaulted person", st == 400, f"{st} {msg(b)}")
st, a1 = request(cpA["id"], {"toRm": R2, "mode": "ASSIGN", "note": "coverage change"}, R1)
a1 = must(st, a1, "owner hands over")
check("the owner's hand-over is PENDING from the owner to the receiving RM",
      a1["status"] == "PENDING" and a1["fromRm"] == R1 and a1["toRm"] == R2 and a1["mode"] == "ASSIGN", str(a1))
st, b = request(cpA["id"], {"toRm": R3, "mode": "ASSIGN"}, R1)
check("a second transfer while one is pending is 409 OWNERSHIP_TRANSFER_PENDING naming it",
      st == 409 and "OWNERSHIP_TRANSFER_PENDING" in msg(b) and f"#{a1['id']}" in msg(b), f"{st} {msg(b)}")
st, b = decide(a1["id"], True, R1)
check("the requesting owner cannot accept their own hand-over (403)", st == 403, f"{st} {msg(b)}")
st, b = decide(a1["id"], True, R4)
check("a bystander RM cannot accept it (403 naming the receiving RM)", st == 403 and R2 in msg(b), f"{st} {msg(b)}")
check("nothing moved before the acceptance", rm_of(cpA["id"]) == R1)
st, acc = decide(a1["id"], True, R2)
acc = must(st, acc, "receiving RM accepts")
check("the receiving RM accepts: ACCEPTED, decidedBy recorded, the RM of record moves",
      acc["status"] == "ACCEPTED" and acc.get("decidedBy") == R2 and rm_of(cpA["id"]) == R2, str(acc))
st, b = decide(a1["id"], True, R2)
check("a decided transfer cannot be decided again (409)", st == 409, f"{st} {msg(b)}")

print("\n== 3. CLAIM — the claimer never approves their own claim ==")
cpC = make_cp("C", R1)
st, b = request(cpC["id"], {"toRm": R2, "mode": "CLAIM"}, R3)
check("a claim must name its claimer as the receiving RM (400)", st == 400, f"{st} {msg(b)}")
st, c1 = request(cpC["id"], {"toRm": R3, "mode": "CLAIM", "note": "I cover this sector now"}, R3)
c1 = must(st, c1, "RM claims")
check("the claim is PENDING from the owner to the claimer", c1["status"] == "PENDING" and c1["fromRm"] == R1
      and c1["toRm"] == R3 and c1["mode"] == "CLAIM", str(c1))
st, b = decide(c1["id"], True, R3)
check("the claimer cannot accept their own claim (403 forbiddenAutonomy) — the hole a toRm-decides rule left open",
      st == 403 and "own claim" in msg(b), f"{st} {msg(b)}")
st, b = decide(c1["id"], True, R4)
check("a bystander RM cannot decide it (403 naming the owner or an RM head)", st == 403 and R1 in msg(b), f"{st} {msg(b)}")
st, pend = call("GET", f"{INIT}/ownership/pending?rm={R1}")
mine = [p for p in (pend or []) if p.get("id") == c1["id"]]
check("the owner's inbox lists the claim, naming who decides and who may not",
      st == 200 and len(mine) == 1 and mine[0]["deciderActors"] == [R1] and mine[0]["deciderRoles"] == ["RM_HEAD"]
      and mine[0]["barredActors"] == [R3], str(mine))
st, pend3 = call("GET", f"{INIT}/ownership/pending?rm={R3}")
check("the claimer's inbox does not list their own claim", st == 200
      and not [p for p in pend3 if p.get("id") == c1["id"]], str(pend3))
st, ok = decide(c1["id"], True, R1)
ok = must(st, ok, "owner releases the claim")
check("the owner accepts the claim and ownership moves to the claimer", ok["status"] == "ACCEPTED"
      and ok.get("decidedBy") == R1 and rm_of(cpC["id"]) == R3, str(ok))
cpC2 = make_cp("C2", R1)
st, c2 = request(cpC2["id"], {"toRm": R3, "mode": "CLAIM"}, R3)
c2 = must(st, c2, "second claim")
st, okh = decide(c2["id"], True, HEAD)
check("an RM head may decide a claim in place of the owner", st == 200 and okh["status"] == "ACCEPTED"
      and rm_of(cpC2["id"]) == R3, f"{st} {okh}")

print("\n== 4. REASSIGN — an RM head moves a counterparty whose owner is absent ==")
cpR = make_cp("R", R1)
appR = make_app(cpR)
st, pend_a = request(cpR["id"], {"toRm": R4, "mode": "ASSIGN"}, R1)
pend_a = must(st, pend_a, "an earlier hand-over is pending when the RM goes absent")
st, b = request(cpR["id"], {"toRm": R2, "mode": "REASSIGN", "reason": "RM_LEFT_ORGANISATION"}, R4)
check("an RM without the reassign role cannot reassign (403 naming RM_HEAD)", st == 403 and "RM_HEAD" in msg(b),
      f"{st} {msg(b)}")
st, b = request(cpR["id"], {"toRm": R2, "mode": "REASSIGN"}, HEAD)
check("a reassignment with no reason is 400 listing the reasons", st == 400 and "RM_LEFT_ORGANISATION" in msg(b),
      f"{st} {msg(b)}")
st, b = request(cpR["id"], {"toRm": HEAD, "mode": "REASSIGN", "reason": "RM_UNAVAILABLE"}, HEAD)
check("an RM head cannot reassign to themself (403: requester and acceptor would be one person)",
      st == 403 and "themself" in msg(b), f"{st} {msg(b)}")
st, b = request(cpR["id"], {"toRm": "credit.officer", "mode": "REASSIGN", "reason": "RM_UNAVAILABLE"}, HEAD)
check("the receiving actor must hold an RM role (400 naming the roles it holds)",
      st == 400 and "RM role" in msg(b) and "CREDIT_OFFICER" in msg(b), f"{st} {msg(b)}")
st, b = request(cpR["id"], {"toRm": AI_RM, "mode": "REASSIGN", "reason": "RM_UNAVAILABLE"}, HEAD)
check("an AI agent holding RM cannot receive a reassignment (403)", st == 403 and "AI_AGENT" in msg(b), f"{st} {msg(b)}")
st, re1 = request(cpR["id"], {"toRm": R2, "mode": "REASSIGN", "reason": "RM_LEFT_ORGANISATION",
                              "note": "left on 1 Dec"}, HEAD)
re1 = must(st, re1, "RM head reassigns")
check("the reassignment is PENDING with its reason, from the absent owner to the receiving RM",
      re1["status"] == "PENDING" and re1["mode"] == "REASSIGN" and re1["reason"] == "RM_LEFT_ORGANISATION"
      and re1["fromRm"] == R1 and re1["toRm"] == R2 and re1["requestedBy"] == HEAD, str(re1))
old = [h for h in history(cpR["id"]) if h.get("id") == pend_a["id"]]
check("the earlier pending hand-over is SUPERSEDED by the head's reassignment (decidedBy the head)",
      len(old) == 1 and old[0]["status"] == "SUPERSEDED" and old[0].get("decidedBy") == HEAD, str(old))
st, b = decide(pend_a["id"], True, R4)
check("a superseded transfer can no longer be accepted (409)", st == 409, f"{st} {msg(b)}")
st, b = decide(re1["id"], True, HEAD)
check("the head cannot accept their own reassignment (403)", st == 403, f"{st} {msg(b)}")

print("\n== 5. owner-only withdrawal follows the RM of record ==")
st, b = withdraw(appR["reference"], R4)
check("a non-owner RM cannot withdraw the deal (403 naming the owner and the REASSIGN remedy), status unchanged",
      st == 403 and R1 in msg(b) and "REASSIGN" in msg(b) and status_of(appR["reference"]) != "WITHDRAWN",
      f"{st} {msg(b)}")
st, b = withdraw(appR["reference"], HEAD)
check("an RM head cannot withdraw it either (403) — the default grants no override; the head reassigns instead",
      st == 403 and R1 in msg(b) and status_of(appR["reference"]) != "WITHDRAWN", f"{st} {msg(b)}")
check("while the reassignment is pending the absent RM is still the owner", rm_of(cpR["id"]) == R1)
st, acc = decide(re1["id"], True, R2)
acc = must(st, acc, "receiving RM accepts the reassignment")
check("the receiving RM accepts: the RM of record moves to them", acc["status"] == "ACCEPTED"
      and rm_of(cpR["id"]) == R2, str(acc))
st, b = withdraw(appR["reference"], R1)
check("the OLD owner can no longer withdraw (403 naming the new owner)", st == 403 and R2 in msg(b), f"{st} {msg(b)}")
st, w = withdraw(appR["reference"], R2)
check("the NEW owner withdraws the deal (200 WITHDRAWN)", st == 200 and status_of(appR["reference"]) == "WITHDRAWN",
      f"{st} {msg(w)}")
ev = [e.get("eventType") for e in trail(cpR["reference"])]
check("the counterparty's trail names every step: requested, superseded, accepted",
      "OWNERSHIP_REQUESTED" in ev and "OWNERSHIP_SUPERSEDED" in ev and "OWNERSHIP_ACCEPTED" in ev, str(ev))
acc_ev = [e for e in trail(cpR["reference"]) if e.get("eventType") == "OWNERSHIP_ACCEPTED"]
check("the acceptance line is a HUMAN act by the receiving RM, carrying the mode and the reason",
      acc_ev and acc_ev[0].get("actor") == R2 and acc_ev[0].get("actorType") == "HUMAN"
      and (acc_ev[0].get("detail") or {}).get("reason") == "RM_LEFT_ORGANISATION"
      and (acc_ev[0].get("detail") or {}).get("mode") == "REASSIGN", str(acc_ev[:1]))

print("\n== 6. book reassignment — every counterparty of a departing RM, as one batch ==")
DEP = f"rm.dep{SUF}"
seed_actor(DEP, "Departing RM with a book (reassignment suite)", ["RM"])
call("POST", "/counterparty/api/governance/rbac/cache/invalidate", actor="config.admin")
book = [make_cp(f"B{i}", DEP) for i in range(3)]
other = make_cp("O", R4)
st, inbound = request(other["id"], {"toRm": DEP, "mode": "ASSIGN"}, R4)
inbound = must(st, inbound, "a hand-over waiting on the departing RM")
st, b = call("POST", f"{INIT}/ownership/reassign-book",
             {"fromRm": DEP, "toRm": R2, "reason": "RM_LEFT_ORGANISATION"}, actor=R4)
check("an RM cannot reassign a book (403 naming RM_HEAD)", st == 403 and "RM_HEAD" in msg(b), f"{st} {msg(b)}")
st, b = call("POST", f"{INIT}/ownership/reassign-book",
             {"fromRm": DEP, "toRm": R2, "reason": "BECAUSE"}, actor=HEAD)
check("a book reassignment with an unknown reason is 400", st == 400, f"{st} {msg(b)}")
st, b = call("POST", f"{INIT}/ownership/reassign-book",
             {"fromRm": DEP, "toRm": HEAD, "reason": "RM_LEFT_ORGANISATION"}, actor=HEAD)
check("the head cannot reassign a book to themself (403)", st == 403, f"{st} {msg(b)}")
st, b = call("POST", f"{INIT}/ownership/reassign-book",
             {"fromRm": DEP, "toRm": R2, "reason": "RM_LEFT_ORGANISATION", "counterpartyIds": [other["id"]]}, actor=HEAD)
check("a listed counterparty the departing RM does not own is 409 NOT_IN_BOOK", st == 409
      and "NOT_IN_BOOK" in msg(b), f"{st} {msg(b)}")
st, b = call("POST", f"{INIT}/ownership/reassign-book",
             {"fromRm": f"rm.nobody{SUF}", "toRm": R2, "reason": "RM_UNAVAILABLE"}, actor=HEAD)
check("an RM who owns nothing has no book to reassign (404)", st == 404, f"{st} {msg(b)}")
st, res = call("POST", f"{INIT}/ownership/reassign-book",
               {"fromRm": DEP, "toRm": R2, "reason": "RM_LEFT_ORGANISATION", "note": "leaver"}, actor=HEAD)
res = must(st, res, "RM head reassigns the departing RM's book")
ids = sorted(c["id"] for c in book)
check("the batch covers exactly the departing RM's three counterparties, each a PENDING REASSIGN with the reason",
      res["count"] == 3 and sorted(a["counterpartyId"] for a in res["assignments"]) == ids
      and all(a["status"] == "PENDING" and a["mode"] == "REASSIGN" and a["batchRef"] == res["batchRef"]
              and a["reason"] == "RM_LEFT_ORGANISATION" for a in res["assignments"]), str(res)[:400])
check("the hand-over waiting on the departing RM is superseded (an absent RM cannot accept it)",
      inbound["id"] in res["superseded"], str(res["superseded"]))
inb = [h for h in history(other["id"]) if h.get("id") == inbound["id"]]
check("...and that counterparty stays with its owner", inb and inb[0]["status"] == "SUPERSEDED"
      and rm_of(other["id"]) == R4, str(inb))
check("nothing moved before the receiving RM accepts", all(rm_of(c["id"]) == DEP for c in book))
st, pend2 = call("GET", f"{INIT}/ownership/pending?rm={R2}")
in_batch = [p for p in (pend2 or []) if p.get("batchRef") == res["batchRef"]]
check("the receiving RM's inbox lists the batch's three transfers", st == 200 and len(in_batch) == 3, str(in_batch)[:300])
st, b = call("POST", f"{INIT}/ownership/batch/{res['batchRef']}/decision?accept=true", actor=HEAD)
check("the head cannot accept the batch (403)", st == 403, f"{st} {msg(b)}")
st, dec = call("POST", f"{INIT}/ownership/batch/{res['batchRef']}/decision?accept=true", actor=R2)
dec = must(st, dec, "receiving RM accepts the batch")
check("the receiving RM accepts the whole batch in one act: all three move to them",
      dec["count"] == 3 and all(a["status"] == "ACCEPTED" and a.get("decidedBy") == R2 for a in dec["assignments"])
      and all(rm_of(c["id"]) == R2 for c in book), str(dec)[:300])
st, b = call("POST", f"{INIT}/ownership/batch/{res['batchRef']}/decision?accept=true", actor=R2)
check("a decided batch holds no pending transfer (404)", st == 404, f"{st} {msg(b)}")
st, bk = call("GET", f"/counterparty/api/audit/subject?type=RmBook&id={DEP}")
names = [e.get("eventType") for e in (bk or [])]
check("the RM's book carries the batch lines: requested (by the head) and accepted (by the receiving RM)",
      st == 200 and "OWNERSHIP_BOOK_REASSIGN_REQUESTED" in names and "OWNERSHIP_BOOK_ACCEPTED" in names, str(names))

print(f"\n== e2e_rm_reassignment: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
