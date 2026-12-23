#!/usr/bin/env python3
"""
Theme Q A2 (BDB week 4, lane a): limit cancellation — e2e through the gateway.

  1. The person path's gates: X-Actor 400, a reason 400, no role 403, a SERVICE / AI principal 403 naming its kind.
  2. A utilised line is refused 409 LIMIT_UTILISED naming the line, the outstanding amount and its currency; nothing
     is written.
  3. Request -> one REQUESTED per line (409 LIMIT_CANCEL_PENDING) -> the requester cannot approve (403) -> a different
     person approves: every reservation released through the ledger (RELEASE_RESERVE LCN-<id>/<line>), the line CLOSED
     with who / when / which, the facility's amount off the root (sanctioned and base), audit LIMIT_CANCELLED.
  4. The CLOSED guards (409 LIMIT_CLOSED): utilise / reserve / release, freeze / unfreeze, extend, resync, a second
     cancellation, a sub-limit added under the line (nothing written); a replay of an earlier booking still answers.
     The deal's servicing status reads LIMIT_CANCELLED with the cancellation's reference.
  5. Reject: a reason required, the requester cannot reject, the line stays ACTIVE and can be requested again.
  6. The SERVICE door: a person 403, another service 403, missing fields 400; executes once, idempotent on the
     closure reference; a line already closed by a person answers that row alreadyClosed.
  7. The figures of record outside the limit tree are byte-identical.
  8. A facility with a sublimit beside a sibling facility: a person holding both roles cannot approve or reject their
     own request (403 segregation of duties); a declared SERVICE and an AI principal are refused 403 naming their kind;
     a line utilised after the request is refused at approval (409 LIMIT_UTILISED, still REQUESTED); on approval the
     sublimit's reservation is released ONCE (the root keeps the sibling's), and the sibling line is byte-identical.
"""
import threading
import time
import uuid

from _servicing_fixture import Suite, build_deal, call, msg, snapshot

S = Suite("e2e_limit_cancel")
C = "/limits/api/limits/cancellations"
DOOR = C + "/facility-closure"


def node(ref, fref):
    st, n = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
    return S.must(st, n, f"node of {fref}")


def root_of(ref):
    st, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={ref}")
    nodes = S.must(st, nodes, "nodes")
    return min(nodes, key=lambda n: n["level"]), nodes


print("== 0. Three deals of their own: A (undrawn), B (drawn), C (undrawn)")
A = build_deal(S, "LCA", draw=None)
B = build_deal(S, "LCB", draw=50_000_000)
Cd = build_deal(S, "LCC", draw=None)
for d in (A, B, Cd):
    d["node"] = node(d["ref"], d["fref"])
S.check("each facility has its own limit line", all(d["node"].get("reference") for d in (A, B, Cd)))
outside_before = {d["ref"]: snapshot(d["ref"], d["cif"], keep_nodes=set()) for d in (A, B, Cd)}

print("\n== 1. The person path's gates")
body = {"applicationRef": A["ref"], "facilityRef": A["fref"], "reason": "facility no longer required"}
st, b = call("POST", C, body, actor=None)
S.check("no X-Actor -> 400", st == 400, (st, b))
st, b = call("POST", C, {**body, "reason": " "}, actor="credit.ops")
S.check("no reason -> 400", st == 400, (st, b))
st, b = call("POST", C, body, actor="rm.user")
S.check("an RM (no limit-cancel-request role) -> 403", st == 403, (st, b))
st, b = call("POST", C, body, actor="system.engine")
S.check("a system principal -> 403 naming its kind", st == 403 and "principal" in msg(b), (st, b))
st, b = call("POST", C, {"applicationRef": A["ref"], "facilityRef": "NO-SUCH", "reason": "x"}, actor="credit.ops")
S.check("an unknown facility -> 404", st == 404, (st, b))

print("\n== 2. A utilised line is refused, nothing written")
st, b = call("POST", C, {"applicationRef": B["ref"], "facilityRef": B["fref"], "reason": "x"}, actor="credit.ops")
S.check("drawn facility -> 409 LIMIT_UTILISED naming the line, the outstanding 50000000 and INR", st == 409
        and "LIMIT_UTILISED" in msg(b) and B["node"]["reference"] in msg(b) and "50000000" in msg(b)
        and "INR" in msg(b), (st, b))
st, lst = call("GET", f"{C}?applicationRef={B['ref']}")
S.check("no cancellation row was written for B", st == 200 and lst == [], (st, lst))

print("\n== 3. Request -> approve, with a reservation released through the ledger")
line = A["node"]["reference"]
txn_res = f"RES-LC-{int(time.time() * 1000)}"
st, r = call("POST", "/limits/api/limits/utilise", {"cif": A["cif"], "productProcessor": "LOAN_SYS",
             "actions": [{"lineId": line, "action": "RESERVE", "amount": 1_000_000, "currency": "INR",
                          "transactionRef": txn_res}]}, actor="credit.ops")
S.check("a reservation on A's line", st == 200 and r.get("success"), (st, r))
reserved_before = float(node(A["ref"], A["fref"])["reserved"] or 0)
S.check("the line holds the reservation", reserved_before >= 1_000_000, reserved_before)
root_before, _ = root_of(A["ref"])
probe = {"applicationRef": f"LCN-PROBE-{int(time.time())}", "counterpartyRef": A["cif"], "jurisdiction": "IN-RBI",
         "facilities": [{"reference": "F1", "facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR"}],
         "collaterals": [], "pipeline": []}
st, ev_before = call("POST", "/limits/api/limits/norms/evaluate", probe, actor=None)
ev_before = S.must(st, ev_before, "norms evaluate before")

st, req = call("POST", C, body, actor="credit.ops")
req = S.must(st, req, "request A")
S.check("REQUESTED with its LCN reference", req["status"] == "REQUESTED" and req["ref"] == f"LCN-{req['id']}", req)
st, b = call("POST", C, body, actor="cad.maker")
S.check("a second request on the line -> 409 LIMIT_CANCEL_PENDING", st == 409 and "LIMIT_CANCEL_PENDING" in msg(b),
        (st, b))
st, b = call("POST", f"{C}/{req['id']}/approve", {}, actor=None)
S.check("approve without X-Actor -> 400", st == 400, (st, b))
st, b = call("POST", f"{C}/{req['id']}/approve", {}, actor="credit.ops")
S.check("the requester (no approve role) cannot approve -> 403", st == 403, (st, b))
st, b = call("POST", f"{C}/{req['id']}/approve", {}, actor="rm.user")
S.check("an RM cannot approve -> 403", st == 403, (st, b))
st, ok = call("POST", f"{C}/{req['id']}/approve", {"reason": "confirmed with the client"}, actor="credit.head")
ok = S.must(st, ok, "approve A")
S.check("CANCELLED, decided by the approver", ok["status"] == "CANCELLED" and ok["decidedBy"] == "credit.head", ok)
S.check("the released reservation is stated", float(ok["releasedReserved"] or 0) == reserved_before, ok)
S.check("the closed lines are listed", line in ok["closedNodes"], ok)
n = node(A["ref"], A["fref"])
S.check("the line is CLOSED with who / when / which", n["status"] == "CLOSED" and n["closedBy"] == "credit.head"
        and n["closedAt"] and n["closureRef"] == ok["ref"], n)
S.check("its reservation is released", float(n["reserved"] or 0) == 0.0, n)
st, led = call("GET", f"/limits/api/limits/{A['cif']}/ledger")
rel = [u for u in led or [] if u.get("transactionRef") == f"{ok['ref']}/{line}"]
S.check("the release is a RELEASE_RESERVE ledger row keyed LCN-<id>/<line>",
        len(rel) == 1 and rel[0]["action"] == "RELEASE_RESERVE" and rel[0]["status"] == "CONFIRMED", rel)
root_after, _ = root_of(A["ref"])
S.check("the facility's sanctioned amount is off the root",
        round(float(root_before["sanctionedAmount"]) - float(root_after["sanctionedAmount"]), 2)
        == round(float(A["node"]["sanctionedAmount"]), 2), (root_before["sanctionedAmount"], root_after["sanctionedAmount"]))
S.check("the facility's base amount is off the root",
        round(float(root_before["baseAmount"]) - float(root_after["baseAmount"]), 2)
        == round(float(A["node"]["baseAmount"]), 2), (root_before["baseAmount"], root_after["baseAmount"]))
st, ev = call("GET", f"/limits/api/audit?subjectType=Limit&subjectId={line}")
evs = [e.get("eventType") for e in (ev or [])] if isinstance(ev, list) else []
S.check("LIMIT_CANCELLED on the line's trail, by a person", "LIMIT_CANCELLED" in evs and any(
    e.get("eventType") == "LIMIT_CANCELLED" and e.get("actorType") == "HUMAN" for e in ev), evs)
st, ev_after = call("POST", "/limits/api/limits/norms/evaluate", probe, actor=None)
ev_after = S.must(st, ev_after, "norms evaluate after")
S.check("the exposure-norm book (evaluated as another application) counted the facility before and not after",
        round(ev_before["book"]["exposure"] - ev_after["book"]["exposure"], 2)
        == round(float(A["node"]["baseAmount"]), 2) and ev_after["book"]["ownTreeExcluded"] is False,
        (ev_before["book"], ev_after["book"]))
st, b = call("POST", f"{C}/{req['id']}/approve", {}, actor="credit.head")
S.check("a decided cancellation cannot be approved again -> 409", st == 409 and "LIMIT_CANCEL_DECIDED" in msg(b), (st, b))

print("\n== 4. The CLOSED guards")
for action in ("UTILISE", "RESERVE", "RELEASE"):
    st, b = call("POST", "/limits/api/limits/utilise", {"cif": A["cif"], "productProcessor": "LOAN_SYS",
                 "actions": [{"lineId": line, "action": action, "amount": 1000, "currency": "INR",
                              "transactionRef": f"X-{action}-{time.time()}"}]}, actor="credit.ops")
    S.check(f"{action} on a CLOSED line -> 409 LIMIT_CLOSED", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, b = call("POST", "/limits/api/limits/utilise", {"cif": A["cif"], "productProcessor": "LOAN_SYS",
             "actions": [{"lineId": line, "action": "RESERVE", "amount": 1_000_000, "currency": "INR",
                          "transactionRef": txn_res}]}, actor="credit.ops")
S.check("a replay of the earlier reservation still answers (idempotent)", st == 200 and b.get("success"), (st, b))
nid = n["id"]
st, b = call("POST", f"/limits/api/limits/{nid}/freeze", {"reason": "x"}, actor="credit.ops")
S.check("freeze a CLOSED line -> 409 LIMIT_CLOSED", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, b = call("POST", f"/limits/api/limits/{nid}/unfreeze", actor="credit.ops")
S.check("unfreeze a CLOSED line -> 409 LIMIT_CLOSED (it is never re-opened)", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, b = call("POST", f"/limits/api/limits/{nid}/extend", {"expiryDate": "2040-01-01"}, actor="credit.ops")
S.check("extend a CLOSED line -> 409 LIMIT_CLOSED", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, b = call("POST", "/limits/api/limits/resync-facility", {"applicationRef": A["ref"], "facilityRef": A["fref"],
             "newAmount": 1.0, "amendmentRef": "AMD-X"}, actor="system.decision-service")
S.check("resync a CLOSED facility -> 409 LIMIT_CLOSED", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, b = call("POST", C, body, actor="credit.ops")
S.check("a cancellation of a CLOSED line -> 409 LIMIT_CLOSED", st == 409 and "LIMIT_CLOSED" in msg(b), (st, b))
st, fz = call("POST", f"/limits/api/limits/by-application/{A['ref']}/freeze", {"reason": "suite"}, actor="credit.ops")
S.check("the application-level freeze answers", st == 200, (st, fz))
S.check("the application-level freeze skips the CLOSED line", node(A["ref"], A["fref"])["status"] == "CLOSED")
call("POST", f"/limits/api/limits/by-application/{A['ref']}/unfreeze", {"reason": "suite"}, actor="credit.ops")
kids_before = [x["reference"] for x in root_of(A["ref"])[1] if x.get("parentId") == nid]
st, b = call("POST", f"/limits/api/limits/{nid}/child", {"code": "BG", "productType": "BANK_GUARANTEE",
             "sanctionedAmount": 1_000_000, "currency": "INR", "tenorMonths": 12, "fungible": False}, actor="credit.ops")
S.check("a sub-limit under a CLOSED line -> 409 LIMIT_CLOSED naming the line and its cancellation", st == 409
        and "LIMIT_CLOSED" in msg(b) and line in msg(b) and ok["ref"] in msg(b), (st, b))
S.check("... and no sub-limit was written", [x["reference"] for x in root_of(A["ref"])[1]
                                              if x.get("parentId") == nid] == kids_before)
S.check("the CLOSED line is unchanged by the refusals", node(A["ref"], A["fref"])["status"] == "CLOSED")
st, sv = call("GET", f"/decision/api/servicing/{A['ref']}")
sf = next((f for f in (sv or {}).get("facilities", []) if f.get("facilityRef") == A["fref"]), {})
S.check("the servicing status reads LIMIT_CANCELLED with the cancellation's reference (no facility closure)",
        st == 200 and sf.get("servicingStatus") == "LIMIT_CANCELLED" and sf.get("limitCancellationRef") == ok["ref"]
        and sf.get("limitStatus") == "CLOSED" and sf.get("closureRef") is None, sf)
sb = next((f for f in (sv and call("GET", f"/decision/api/servicing/{B['ref']}")[1] or {}).get("facilities", [])
           if f.get("facilityRef") == B["fref"]), {})
S.check("... while a drawn, uncancelled facility reads OPEN with its line ACTIVE",
        sb.get("servicingStatus") == "OPEN" and sb.get("limitStatus") == "ACTIVE", sb)

print("\n== 5. Reject")
cbody = {"applicationRef": Cd["ref"], "facilityRef": Cd["fref"], "reason": "client asked"}
results = []
def _req(actor):
    results.append(call("POST", C, cbody, actor=actor))
ts = [threading.Thread(target=_req, args=(a,)) for a in ("cad.maker", "credit.ops")]
for t in ts:
    t.start()
for t in ts:
    t.join()
oks = [b for st, b in results if st == 200]
S.check("two concurrent requests on one line: exactly one REQUESTED, the other 409",
        len(oks) == 1 and sorted(st for st, _ in results) == [200, 409], [st for st, _ in results])
rq = oks[0] if oks else S.must(*results[0], "request C")
st, lst = call("GET", f"{C}?applicationRef={Cd['ref']}")
S.check("one REQUESTED row on C", [x["status"] for x in lst or []] == ["REQUESTED"], lst)
st, b = call("POST", f"{C}/{rq['id']}/reject", {"reason": " "}, actor="credit.head")
S.check("reject without a reason -> 400", st == 400, (st, b))
st, rj = call("POST", f"{C}/{rq['id']}/reject", {"reason": "the client withdrew the request"}, actor="credit.head")
rj = S.must(st, rj, "reject C")
S.check("REJECTED with the reason", rj["status"] == "REJECTED" and rj["decisionNote"].startswith("the client"), rj)
S.check("the line stays ACTIVE after a rejection", node(Cd["ref"], Cd["fref"])["status"] != "CLOSED")

print("\n== 6. The SERVICE door")
door = {"applicationRef": Cd["ref"], "facilityRef": Cd["fref"], "closureRef": f"FCL-T{int(time.time())}",
        "requestedBy": "loan.ops", "approvedBy": "credit.head", "reason": "REPAID"}
st, b = call("POST", DOOR, door, actor="credit.head")
S.check("a person on the SERVICE door -> 403", st == 403, (st, b))
st, b = call("POST", DOOR, door, actor="system.portfolio-service")
S.check("another service on the door -> 403", st == 403, (st, b))
st, b = call("POST", DOOR, {**door, "approvedBy": ""}, actor="system.decision-service")
S.check("a missing person -> 400", st == 400, (st, b))
st, d1 = call("POST", DOOR, door, actor="system.decision-service")
d1 = S.must(st, d1, "door C")
S.check("the door cancels: CANCELLED, source FACILITY_CLOSURE, keyed by the closure",
        d1["status"] == "CANCELLED" and d1["source"] == "FACILITY_CLOSURE" and d1["sourceRef"] == door["closureRef"]
        and d1["requestedBy"] == "loan.ops" and d1["decidedBy"] == "credit.head", d1)
S.check("C's line is CLOSED", node(Cd["ref"], Cd["fref"])["status"] == "CLOSED")
st, d2 = call("POST", DOOR, door, actor="system.decision-service")
S.check("a replay answers the same row (idempotent on the closure ref)", st == 200 and d2["id"] == d1["id"], (st, d2))
st, d3 = call("POST", DOOR, {**door, "closureRef": door["closureRef"] + "-2", "applicationRef": A["ref"],
                             "facilityRef": A["fref"]}, actor="system.decision-service")
S.check("a line already closed by a person answers that row with alreadyClosed",
        st == 200 and d3.get("alreadyClosed") is True and d3["id"] == ok["id"], (st, d3))
st, b = call("POST", DOOR, {**door, "closureRef": "FCL-B" + str(time.time()), "applicationRef": B["ref"],
                            "facilityRef": B["fref"]}, actor="system.decision-service")
S.check("the door refuses a utilised line the same way (409 LIMIT_UTILISED naming the line, 50000000 and INR)",
        st == 409 and "LIMIT_UTILISED" in msg(b) and B["node"]["reference"] in msg(b) and "50000000" in msg(b)
        and "INR" in msg(b), (st, b))
st, lst = call("GET", f"{C}?applicationRef={Cd['ref']}")
S.check("C lists its rejected request and its closure", st == 200 and [x["status"] for x in lst] == ["CANCELLED", "REJECTED"],
        lst)

print("\n== 7. The figures of record outside the limit tree are byte-identical")
for d in (A, B, Cd):
    S.check(f"{d['ref']}: rating / capital / pricing / facilities / exposure / ECL unchanged",
            snapshot(d["ref"], d["cif"], keep_nodes=set()) == outside_before[d["ref"]])

print("\n== 8. A facility with a sublimit beside a sibling: SoD, principal kinds, the approval re-check, one release")
WC = {}


def _structure(ref):
    st, f = call("POST", f"/origination/api/applications/{ref}/facilities",
                 {"facilityType": "WORKING_CAPITAL", "amount": 150_000_000, "currency": "INR", "tenorMonths": 12,
                  "purpose": "Working capital line", "indicativeRate": 0.105}, actor="rm.user")
    WC["fac"] = S.must(st, f, "M: working-capital facility")
    st, sl = call("POST", f"/origination/api/applications/facilities/{WC['fac']['id']}/sublimits",
                  {"code": "BG", "productType": "BANK_GUARANTEE", "amount": 50_000_000, "currency": "INR",
                   "tenorMonths": 12, "purpose": "BG", "interchangeableGroup": None}, actor="analyst.user")
    S.must(st, sl, "M: BG sublimit")


M = build_deal(S, "LCM", draw=None, structure=_structure)
wc_ref = WC["fac"]["reference"]
wc_node = node(M["ref"], wc_ref)
_, m_nodes = root_of(M["ref"])
bg_nodes = [x for x in m_nodes if x.get("parentId") == wc_node["id"]]
S.check("M's tree: the WC line has its BG sublimit line", len(bg_nodes) == 1, [x.get("reference") for x in m_nodes])
bg = bg_nodes[0]
tl_ref = M["node_ref"] = node(M["ref"], M["fref"])["reference"]


def utilise(line_ref, action, amount, tag):
    return call("POST", "/limits/api/limits/utilise", {"cif": M["cif"], "productProcessor": "LOAN_SYS",
                "actions": [{"lineId": line_ref, "action": action, "amount": amount, "currency": "INR",
                             "transactionRef": f"LCM-{tag}-{uuid.uuid4().hex[:8]}"}]}, actor="credit.ops")


st, r = utilise(bg["reference"], "RESERVE", 1_000_000, "bg")
S.check("a reservation of 1,000,000 on the BG sublimit", st == 200 and r.get("success"), (st, r))
st, r = utilise(tl_ref, "RESERVE", 2_000_000, "tl")
S.check("a reservation of 2,000,000 on the sibling term-loan line", st == 200 and r.get("success"), (st, r))
m_root_before, _ = root_of(M["ref"])
S.check("the root holds both reservations", round(float(m_root_before["reserved"] or 0), 2) == 3_000_000.0,
        m_root_before["reserved"])
sibling_before = snapshot(M["ref"], M["cif"], keep_nodes={tl_ref})


def register(key, payload):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "payload": payload},
                   actor="config.admin")
    if st == 200:
        call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    return st


DUAL = "limitcancel.dual." + uuid.uuid4().hex[:6]
SVC = "limitcancel.svc." + uuid.uuid4().hex[:6]
AIA = "limitcancel.ai." + uuid.uuid4().hex[:6]
register(DUAL, {"displayName": "Limit cancel maker and checker", "roles": ["CREDIT_OPS", "CREDIT_HEAD"]})
register(SVC, {"displayName": "Declared service", "roles": ["CREDIT_OPS", "CREDIT_HEAD"], "principalKind": "SERVICE"})
register(AIA, {"displayName": "An AI agent", "roles": ["AI_AGENT", "CREDIT_OPS", "CREDIT_HEAD"]})
mbody = {"applicationRef": M["ref"], "facilityRef": wc_ref, "reason": "working-capital line not required"}
for who, kind in ((SVC, "SERVICE"), (AIA, "AI_AGENT")):
    st, b = None, None
    for _ in range(25):              # limit-service caches the directory; the new identity arrives within its refresh
        st, b = call("POST", C, mbody, actor=who)
        if st == 403 and kind in msg(b):
            break
        time.sleep(3)
    S.check(f"a request by a declared {kind} principal -> 403 naming its kind", st == 403 and kind in msg(b), (st, b))
mreq = None
for _ in range(25):
    st, mreq = call("POST", C, mbody, actor=DUAL)
    if st == 200:
        break
    time.sleep(3)
mreq = S.must(st, mreq, "M: request by the dual-role person")
st, b = call("POST", f"{C}/{mreq['id']}/approve", {}, actor=DUAL)
S.check("the requester holding the approve role too cannot approve -> 403 segregation of duties",
        st == 403 and "Segregation" in msg(b), (st, b))
st, b = call("POST", f"{C}/{mreq['id']}/reject", {"reason": "self"}, actor=DUAL)
S.check("... nor reject -> 403 segregation of duties", st == 403 and "Segregation" in msg(b), (st, b))
for who, kind in ((SVC, "SERVICE"), (AIA, "AI_AGENT")):
    st, b = call("POST", f"{C}/{mreq['id']}/approve", {}, actor=who)
    S.check(f"approve by a {kind} principal -> 403 naming its kind", st == 403 and kind in msg(b), (st, b))
    st, b = call("POST", f"{C}/{mreq['id']}/reject", {"reason": "x"}, actor=who)
    S.check(f"reject by a {kind} principal -> 403 naming its kind", st == 403 and kind in msg(b), (st, b))

st, r = utilise(bg["reference"], "UTILISE", 500_000, "draw")
S.check("the BG line is utilised AFTER the request", st == 200 and r.get("success"), (st, r))
st, b = call("POST", f"{C}/{mreq['id']}/approve", {}, actor="credit.head")
S.check("approval re-checks: 409 LIMIT_UTILISED naming the line", st == 409 and "LIMIT_UTILISED" in msg(b)
        and bg["reference"] in msg(b), (st, b))
st, cur = call("GET", f"{C}/{mreq['id']}")
S.check("... the cancellation stays REQUESTED and the WC line ACTIVE", st == 200 and cur["status"] == "REQUESTED"
        and node(M["ref"], wc_ref)["status"] != "CLOSED", (st, cur))
st, r = utilise(bg["reference"], "RELEASE", 500_000, "repay")
S.check("the utilisation is released", st == 200 and r.get("success"), (st, r))

st, mok = call("POST", f"{C}/{mreq['id']}/approve", {"reason": "agreed"}, actor="credit.head")
mok = S.must(st, mok, "M: approve")
S.check("CANCELLED; the released reservation is the sublimit's 1,000,000, counted once",
        mok["status"] == "CANCELLED" and round(float(mok["releasedReserved"] or 0), 2) == 1_000_000.0, mok)
S.check("both the WC line and its BG sublimit are CLOSED", set(mok["closedNodes"])
        == {wc_node["reference"], bg["reference"]}, mok["closedNodes"])
m_root_after, m_after = root_of(M["ref"])
S.check("the root keeps the sibling's 2,000,000 reservation (the sublimit's is not taken off twice)",
        round(float(m_root_after["reserved"] or 0), 2) == 2_000_000.0, m_root_after["reserved"])
S.check("the root's sanctioned amount loses exactly the WC line's",
        round(float(m_root_before["sanctionedAmount"]) - float(m_root_after["sanctionedAmount"]), 2)
        == round(float(wc_node["sanctionedAmount"]), 2), (m_root_before["sanctionedAmount"], m_root_after["sanctionedAmount"]))
rel = [u for u in (call("GET", f"/limits/api/limits/{M['cif']}/ledger")[1] or [])
       if str(u.get("transactionRef", "")).startswith(mok["ref"] + "/")]
S.check("one RELEASE_RESERVE row, on the sublimit, for its own 1,000,000",
        len(rel) == 1 and rel[0]["action"] == "RELEASE_RESERVE" and rel[0]["transactionRef"].endswith("/" + bg["reference"])
        and round(float(rel[0]["amount"]), 2) == 1_000_000.0, rel)
S.check("the sibling term-loan line and every figure outside the tree are byte-identical",
        snapshot(M["ref"], M["cif"], keep_nodes={tl_ref}) == sibling_before)

S.finish()
