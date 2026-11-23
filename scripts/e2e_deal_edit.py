#!/usr/bin/env python3
"""
Deal-CRUD editing + interchangeable-group cap — e2e (batch4/deal-crud).

Proves three things about editing a deal's STRUCTURE (facilities / collaterals / sublimits):

  1. EDIT AFTER INPUT — facilities, collaterals and sublimits can be edited in place (not only
     added), and a collateral can be deleted, while the deal is still pre-sanction. The
     auto-created PRIMARY facility is NOT editable. A collateral's MARKET VALUE is NOT editable
     via the descriptive PATCH (it must route through the collateral-intel revalue -> review
     apply gate), so a marketValue in the PATCH body is ignored and left unchanged.

  2. INTERCHANGEABLE-GROUP CAP — a fungible group's combined cap is its SHARED cap (max member),
     NOT the sum of members; and the facility-cap check counts a fungible group ONCE (its shared
     cap) rather than summing members, so two same-group members each near the facility cap both
     fit. Hard (non-fungible) sublimits still sum on top. (Runtime pooled-headroom enforcement in
     limit-service is unchanged — this suite only exercises the origination cap/display view.)

  3. POST-SANCTION FREEZE — once the deal is past structuring (APPROVED), the structure of record
     is frozen: facility / collateral / sublimit ADDS, edits and deletes are rejected 409 and must go
     through the amendment path (the adds used to be ungated, the sublimit add deliberately so).

  4. DECISION LOCK — the route DERIVES the deal's status (PENDING_APPROVAL, basis LIFECYCLE), so the
     status half of the lock also engages; the refusal must still come from the DECISION half (its
     text alone carries "routed exposure"), or a deal whose status sync failed would be unguarded.
     A deal ROUTED for approval (decision PENDING_APPROVAL) and the same
     deal DECIDED APPROVE refuse every structure write — facility add / amount edit / rate type /
     delete, sublimit add / edit / delete, collateral add / edit / delete — with 409 STRUCTURE_LOCKED
     naming the decision, and the envelope stays byte-identical, its total equal to the routed
     exposure. The other direction: a REFER (send-back) with nothing binding beneath it reopens the
     structure, and the re-route is evaluated on the reworked total.

Standalone against the gateway on :8080; registered in run_regression; binds no port.
"""
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
TOKEN = str(int(time.time() * 1000))[-8:]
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


def msg_of(b):
    return (b.get("message") if isinstance(b, dict) else str(b)) or ""


def near(a, b, tol=1.0):
    return a is not None and abs(a - b) < tol


# ---------------------------------------------------------------- setup: a pre-sanction deal
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Deal-CRUD Widgets Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": "DCRUD1",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 500_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
    "collateralType": "PROPERTY", "collateralValue": 750_000_000, "secured": True}, actor="rm.user")
app = must(st, app, "application")
ref = app["reference"]
check("new application starts in a pre-sanction structuring status (INTAKE)", app["status"] == "INTAKE", app["status"])

# ============================================================ 1. facilities: add (multi) + edit
print("\n== 1. Facilities — add (multi) + edit in place; PRIMARY not editable ==")
st, f1 = call("POST", f"/origination/api/applications/{ref}/facilities",
              {"facilityType": "WORKING_CAPITAL", "amount": 120_000_000, "currency": "INR",
               "tenorMonths": 12, "purpose": "WC line"}, actor="rm.user")
f1 = must(st, f1, "add facility F1")
st, f2 = call("POST", f"/origination/api/applications/{ref}/facilities",
              {"facilityType": "GUARANTEE", "amount": 60_000_000, "currency": "INR",
               "tenorMonths": 24, "purpose": "BG line"}, actor="rm.user")
f2 = must(st, f2, "add facility F2")
st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
facs = must(st, facs, "list facilities")
primary = next((f for f in facs if f["primary"]), None)
check("2 facilities added on top of the auto-created primary (3 total)", len(facs) == 3 and primary is not None, str(len(facs)))

st, edited = call("PATCH", f"/origination/api/applications/facilities/{f1['id']}",
                  {"amount": 150_000_000, "purpose": "Revised WC line"}, actor="rm.user")
edited = must(st, edited, "edit facility F1")
check("facility edited in place (amount 120m -> 150m, purpose updated)",
      near(edited["amount"], 150_000_000) and edited["purpose"] == "Revised WC line", str(edited.get("amount")))

st, r = call("PATCH", f"/origination/api/applications/facilities/{primary['id']}",
             {"amount": 999_000_000}, actor="rm.user")
check("editing the auto-created PRIMARY facility is rejected (400)", st == 400, f"{st} {r}")
check("...rejection cites the primary facility", "primary" in msg_of(r).lower(), msg_of(r))
st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
check("primary facility amount unchanged after the rejected edit",
      near(next(f["amount"] for f in facs if f["primary"]), 500_000_000), str(facs))

# audit trail: the edit stamped a HUMAN FACILITY_UPDATED event
st, aud = call("GET", f"/origination/api/audit/subject?type=ProposedFacility&id={f1['id']}")
aud = must(st, aud, "facility audit")
check("facility edit stamped a HUMAN FACILITY_UPDATED audit event",
      any(e.get("eventType") == "FACILITY_UPDATED" and e.get("actorType") == "HUMAN" for e in aud), str(aud[:1]))

# ============================================================ 2. collateral: edit + delete; MV protected
print("\n== 2. Collateral — edit descriptive fields + delete; market value stays on the revalue gate ==")
st, c2 = call("POST", f"/origination/api/applications/{ref}/collaterals",
              {"collateralType": "EQUITY_LISTED", "description": "Pledged shares",
               "marketValue": 50_000_000, "haircut": 0.25, "perfectionStatus": "IN_PROGRESS"}, actor="analyst.user")
c2 = must(st, c2, "add collateral C2")
st, cols = call("GET", f"/origination/api/applications/{ref}/collaterals")
check("collateral added on top of the auto-created primary (2 total)", len(cols) == 2, str(len(cols)))

# PATCH descriptive fields AND (deliberately) a marketValue that must be ignored.
st, ec = call("PATCH", f"/origination/api/applications/collaterals/{c2['id']}",
              {"description": "Updated pledge", "haircut": 0.30, "owner": "Promoter",
               "perfectionStatus": "PERFECTED", "marketValue": 999_000_000}, actor="analyst.user")
ec = must(st, ec, "edit collateral C2")
check("collateral descriptive fields edited (description/haircut/owner/perfection)",
      ec["description"] == "Updated pledge" and near(ec["haircut"], 0.30)
      and ec["owner"] == "Promoter" and ec["perfectionStatus"] == "PERFECTED", str(ec))
check("market value is NOT overwritten by the descriptive PATCH (stays 50m — revalue gate owns it)",
      near(ec["marketValue"], 50_000_000), str(ec.get("marketValue")))

st, aud = call("GET", f"/origination/api/audit/subject?type=Collateral&id={c2['id']}")
aud = must(st, aud, "collateral audit")
check("collateral edit stamped a HUMAN COLLATERAL_UPDATED audit event",
      any(e.get("eventType") == "COLLATERAL_UPDATED" and e.get("actorType") == "HUMAN" for e in aud), str(aud[:1]))

st, _ = call("DELETE", f"/origination/api/applications/collaterals/{c2['id']}", actor="analyst.user")
check("collateral deleted (parity with facility/sublimit delete)", st == 200, f"{st}")
st, cols = call("GET", f"/origination/api/applications/{ref}/collaterals")
check("deleted collateral is gone (back to 1)",
      len(cols) == 1 and all(c["id"] != c2["id"] for c in cols), str(len(cols)))

# ============================================================ 3. interchangeable-group cap (F1 = 150m)
print("\n== 3. Interchangeable group — shared cap (max), no double-count of fungible members ==")


def add_sub(code, ptype, amount, group=None):
    return call("POST", f"/origination/api/applications/facilities/{f1['id']}/sublimits",
                {"code": code, "productType": ptype, "amount": amount, "currency": "INR",
                 "tenorMonths": 12, "purpose": code, "interchangeableGroup": group}, actor="analyst.user")


st, cc = add_sub("CC", "CASH_CREDIT", 120_000_000, "WC_FUNDED")
cc = must(st, cc, "add CC")
st, od = add_sub("OD", "OVERDRAFT", 120_000_000, "WC_FUNDED")
check("2nd fungible member (OD 120m) fits a 150m facility next to CC 120m — group counted ONCE, not summed (240m would breach)",
      st == 200, f"{st} {od}")
od = must(st, od, "add OD")


def f1_view():
    st, fv = call("GET", f"/origination/api/applications/{ref}/facilities/view")
    fv = must(st, fv, "facility view")
    return next((f for f in fv if f["id"] == f1["id"]), {})


v = f1_view()
grp = next((g for g in v.get("interchangeabilityGroups", []) if g["groupKey"] == "WC_FUNDED"), None)
check("WC_FUNDED group has 2 members", grp is not None and grp["memberCount"] == 2, str(v.get("interchangeabilityGroups")))
check("group combined cap is the SHARED cap 120m (max member), NOT the 240m sum",
      grp is not None and near(grp["combinedCap"], 120_000_000), str(grp))
check("facility effective allocation counts the pool once (120m), headroom 30m",
      near(v.get("sublimitTotal"), 120_000_000) and near(v.get("sublimitHeadroom"), 30_000_000),
      f"total={v.get('sublimitTotal')} headroom={v.get('sublimitHeadroom')}")

st, r = add_sub("BG_BIG", "BANK_GUARANTEE", 40_000_000, None)   # hard, 120(pool)+40 = 160 > 150
check("a hard sublimit that overflows the pool+hard cap is rejected (400)", st == 400, f"{st} {r}")
st, bg = add_sub("BG", "BANK_GUARANTEE", 20_000_000, None)      # hard, 120(pool)+20 = 140 <= 150
bg = must(st, bg, "add BG hard")
v = f1_view()
check("hard sublimit sums on top of the pooled cap (effective 140m, headroom 10m)",
      near(v.get("sublimitTotal"), 140_000_000) and near(v.get("sublimitHeadroom"), 10_000_000),
      f"total={v.get('sublimitTotal')} headroom={v.get('sublimitHeadroom')}")

# ---- edit a sublimit in place: cap re-checked with the group counted once ----
st, r = call("PATCH", f"/origination/api/applications/sublimits/{od['id']}",
             {"amount": 135_000_000}, actor="analyst.user")   # pool max(120,135)=135 + hard 20 = 155 > 150
check("sublimit edit that would breach the facility cap is rejected (400)", st == 400, f"{st} {r}")
st, r = call("PATCH", f"/origination/api/applications/sublimits/{od['id']}",
             {"amount": 125_000_000}, actor="analyst.user")   # pool max(120,125)=125 + hard 20 = 145 <= 150
r = must(st, r, "edit sublimit OD")
check("sublimit edited in place (OD 120m -> 125m)", near(r["amount"], 125_000_000), str(r.get("amount")))
v = f1_view()
grp = next((g for g in v.get("interchangeabilityGroups", []) if g["groupKey"] == "WC_FUNDED"), None)
check("group shared cap tracks the new max member (125m), still not the sum",
      grp is not None and near(grp["combinedCap"], 125_000_000), str(grp))
check("effective allocation after edit is 145m (pool 125 + hard 20), headroom 5m",
      near(v.get("sublimitTotal"), 145_000_000) and near(v.get("sublimitHeadroom"), 5_000_000),
      f"total={v.get('sublimitTotal')} headroom={v.get('sublimitHeadroom')}")

st, aud = call("GET", f"/origination/api/audit/subject?type=Sublimit&id={od['id']}")
aud = must(st, aud, "sublimit audit")
check("sublimit edit stamped a HUMAN SUBLIMIT_UPDATED audit event",
      any(e.get("eventType") == "SUBLIMIT_UPDATED" and e.get("actorType") == "HUMAN" for e in aud), str(aud[:1]))

def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    def line(v):
        return {"value": v, "sourceDocument": "DealEdit_financials_FY24.pdf", "sourcePage": "P3",
                "coordinates": "t1", "confidence": 0.95}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex), "DEPRECIATION": line(dep),
        "INTEREST_EXPENSE": line(intexp), "TAX": line(tax), "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca),
        "CASH": line(cash), "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
    period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]}


# ---- real acts for the post-sanction fixture (P0-2c: no status is typed) ----------------------------
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank (ACTOR_ROLE), never the router."""
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + \
        ["cro", "credit.committee", "credit.officer.bot", "demo.user"]
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide_routed(r, body, single_actor):
    """Decide a routed deal the way its route requires: the route's own authority as the role; one named
    decider on a single-signatory tier, else one vote from each of quorumRequired distinct members."""
    st, d = call("GET", f"/decision/api/decisions/{r}")
    body = dict(body)
    if isinstance(d, dict) and d.get("requiredAuthority"):
        body["role"] = d["requiredAuthority"]
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{r}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{r}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out


# ============================================================ 4. post-sanction freeze -> 409
print("\n== 4. Post-sanction — structure frozen; edits/deletes rejected 409 (use amendment path) ==")
# The deal reaches APPROVED through the REAL acts (P0-2c, LIFECYCLE-PLAN §7.3): spread + confirm, rate +
# confirm, route on its whole structure, decide APPROVE as the route's required authority. The status is
# DERIVED from that decision of record — nothing types it.
must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"), "spread (§4)")
must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm (§4)")
must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate (§4)")
must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "rating confirm (§4)")
st, d4 = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
d4 = must(st, d4, "route the §4 deal")
st, a4 = decide_routed(ref, {"outcome": "APPROVE", "rationale": "Within delegation (deal-edit §4)."}, "credit.officer")
a4 = must(st, a4, "decide APPROVE (§4)")
check("§4 precondition: the route's decision is DECIDED APPROVE (decided as its required authority %s)"
      % d4.get("requiredAuthority"),
      a4.get("status") == "DECIDED" and a4.get("outcome") == "APPROVE" and a4.get("id") == d4.get("id"),
      str({k: a4.get(k) for k in ("id", "status", "outcome", "decidedBy")}))
st, moved = call("GET", f"/origination/api/applications/{ref}")
moved = must(st, moved, "read the §4 deal")
check("deal moved to a post-sanction status (APPROVED) — DERIVED from the decision of record (basis LIFECYCLE, "
      "statusDecisionId = the decided id), never typed",
      moved["status"] == "APPROVED" and moved.get("statusBasis") == "LIFECYCLE"
      and moved.get("statusDecisionId") == a4.get("id"),
      f"{moved['status']} {moved.get('statusBasis')} #{moved.get('statusDecisionId')} vs #{a4.get('id')}")

st, r = call("PATCH", f"/origination/api/applications/facilities/{f1['id']}", {"amount": 130_000_000}, actor="rm.user")
check("facility edit rejected post-sanction (409)", st == 409, f"{st} {r}")
check("...409 points to the amendment path", "amendment" in msg_of(r).lower(), msg_of(r))
st, r = call("PATCH", f"/origination/api/applications/sublimits/{cc['id']}", {"amount": 100_000_000}, actor="analyst.user")
check("sublimit edit rejected post-sanction (409)", st == 409, f"{st} {r}")
st, cols = call("GET", f"/origination/api/applications/{ref}/collaterals")
prim_col = cols[0]
st, r = call("PATCH", f"/origination/api/applications/collaterals/{prim_col['id']}", {"description": "x"}, actor="analyst.user")
check("collateral edit rejected post-sanction (409)", st == 409, f"{st} {r}")
st, r = call("DELETE", f"/origination/api/applications/collaterals/{prim_col['id']}", actor="analyst.user")
check("collateral delete rejected post-sanction (409)", st == 409, f"{st} {r}")
st, r = call("DELETE", f"/origination/api/applications/sublimits/{cc['id']}", actor="analyst.user")
check("sublimit delete rejected post-sanction (409)", st == 409, f"{st} {r}")
st, r = call("DELETE", f"/origination/api/applications/facilities/{f2['id']}", actor="rm.user")
check("facility delete rejected post-sanction (409)", st == 409, f"{st} {r}")
# The ADD paths are frozen too. addFacility had no gate at all, addCollateral none, and addSublimit was
# deliberately "permissive at any status" — so a post-sanction deal could still grow by a direct add.
st, env_frozen = call("GET", f"/origination/api/applications/{ref}/envelope")
env_frozen = must(st, env_frozen, "envelope (frozen)")
st, r = call("POST", f"/origination/api/applications/{ref}/facilities",
             {"facilityType": "WORKING_CAPITAL", "amount": 900_000_000, "currency": "INR",
              "tenorMonths": 12, "purpose": "post-sanction add"}, actor="rm.user")
check("facility ADD rejected post-sanction (409, the amendment path)", st == 409 and "amendment" in msg_of(r).lower(),
      f"{st} {msg_of(r)}")
st, r = call("POST", f"/origination/api/applications/{ref}/collaterals",
             {"collateralType": "RECEIVABLES", "description": "post-sanction add", "marketValue": 10_000_000,
              "haircut": 0.5, "perfectionStatus": "IN_PROGRESS"}, actor="analyst.user")
check("collateral ADD rejected post-sanction (409)", st == 409, f"{st} {msg_of(r)}")
st, r = add_sub("LATE", "OVERDRAFT", 1_000_000, None)
check("sublimit ADD rejected post-sanction (409) — no longer 'permissive at any status'", st == 409,
      f"{st} {msg_of(r)}")
st, env_after = call("GET", f"/origination/api/applications/{ref}/envelope")
check("INVARIANT: the frozen deal's envelope is byte-identical after the refused adds",
      st == 200 and json.dumps(env_after, sort_keys=True) == json.dumps(env_frozen, sort_keys=True),
      f"{(env_frozen or {}).get('totalProposedAmount')} -> {(env_after or {}).get('totalProposedAmount')}")


# ============================================================ 5. decision lock: routed / decided deal -> 409
print("\n== 5. Routed and decided deal — the CREDIT DECISION locks the structure (status DERIVED; the refusal "
      "is the decision half's) ==")
# Nothing in the product moves a deal's status past PRICING, so the status freeze above never engages on
# a real deal: one routed to a single signatory on 40M took a 900M facility while PENDING and 500M more
# after the APPROVE, and the limit tree was built on 1.44bn against a routed exposure of 40M. The
# structure is now locked on the same decision-service record the financials lock reads.


def structured_rated_deal(tag):
    """A 40M deal with a second facility, a sublimit and a second collateral, spread + rated + confirmed."""
    st, c = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Deal-Lock {tag} {TOKEN} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"DLOCK{tag}{TOKEN}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    c = must(st, c, f"counterparty {tag}")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": c["id"], "counterpartyRef": c["reference"], "counterpartyName": c["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 40_000_000, "currency": "INR", "tenorMonths": 36, "purpose": f"lock {tag}",
        "collateralType": "PROPERTY", "collateralValue": 60_000_000, "secured": True}, actor="rm.user")
    r = must(st, a, f"application {tag}")["reference"]
    wc = must(*call("POST", f"/origination/api/applications/{r}/facilities",
                    {"facilityType": "WORKING_CAPITAL", "amount": 5_000_000, "currency": "INR", "tenorMonths": 12,
                     "purpose": "WC"}, actor="rm.user"), f"WC facility {tag}")
    sub = must(*call("POST", f"/origination/api/applications/facilities/{wc['id']}/sublimits",
                     {"code": "CC", "productType": "CASH_CREDIT", "amount": 4_000_000, "currency": "INR",
                      "tenorMonths": 12, "purpose": "CC"}, actor="analyst.user"), f"sublimit {tag}")
    col = must(*call("POST", f"/origination/api/applications/{r}/collaterals",
                     {"collateralType": "RECEIVABLES", "description": "Receivables pool", "marketValue": 8_000_000,
                      "haircut": 0.5, "perfectionStatus": "IN_PROGRESS"}, actor="analyst.user"), f"collateral {tag}")
    must(*call("POST", f"/origination/api/applications/{r}/spread", SPREAD, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{r}/spread/confirm", actor="credit.officer"), f"confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{r}/rate", actor="analyst.user"), f"rate {tag}")
    must(*call("POST", f"/risk/api/risk/{r}/rating/confirm", actor="credit.officer"), f"rating confirm {tag}")
    return r, wc, sub, col


def structure_of(r):
    """Everything a structure write could move: the envelope (facilities, sublimits, collaterals, totals)."""
    st, env = call("GET", f"/origination/api/applications/{r}/envelope")
    return st, json.dumps(env, sort_keys=True), env


def refuse_every_structure_write(label, r, wc, sub, col, dec_id):
    """Every structure write on the deal is 409 STRUCTURE_LOCKED naming the decision — and worded by the DECISION
    half of the guard (finding 201): only the decision-read text carries ", routed exposure "; the status-half text
    (a LIFECYCLE-derived status) names the same "credit decision #N (" and would pass the needle alone even with the
    decision read deleted."""
    named = f"credit decision #{dec_id} ("
    decision_half = ", routed exposure "
    writes = [
        ("POST facility (900M)", "POST", f"/origination/api/applications/{r}/facilities",
         {"facilityType": "WORKING_CAPITAL", "amount": 900_000_000, "currency": "INR", "tenorMonths": 12,
          "purpose": "added under the decision"}, "rm.user"),
        ("PATCH facility amount (5M -> 800M)", "PATCH", f"/origination/api/applications/facilities/{wc['id']}",
         {"amount": 800_000_000}, "rm.user"),
        ("POST facility rate-type", "POST", f"/origination/api/applications/{r}/facilities/{wc['reference']}/rate-type",
         {"rateType": "FLOATING", "benchmarkCode": "EBLR", "spreadBps": 150}, "rm.user"),
        ("DELETE facility", "DELETE", f"/origination/api/applications/facilities/{wc['id']}", None, "rm.user"),
        ("POST sublimit", "POST", f"/origination/api/applications/facilities/{wc['id']}/sublimits",
         {"code": "BG", "productType": "BANK_GUARANTEE", "amount": 1_000_000, "currency": "INR", "tenorMonths": 12,
          "purpose": "BG"}, "analyst.user"),
        ("PATCH sublimit", "PATCH", f"/origination/api/applications/sublimits/{sub['id']}", {"amount": 4_500_000},
         "analyst.user"),
        ("DELETE sublimit", "DELETE", f"/origination/api/applications/sublimits/{sub['id']}", None, "analyst.user"),
        ("POST collateral", "POST", f"/origination/api/applications/{r}/collaterals",
         {"collateralType": "EQUITY_LISTED", "description": "added under the decision", "marketValue": 9_000_000,
          "haircut": 0.25, "perfectionStatus": "IN_PROGRESS"}, "analyst.user"),
        ("PATCH collateral", "PATCH", f"/origination/api/applications/collaterals/{col['id']}",
         {"description": "edited under the decision", "haircut": 0.9}, "analyst.user"),
        ("DELETE collateral", "DELETE", f"/origination/api/applications/collaterals/{col['id']}", None, "analyst.user"),
    ]
    for what, method, path, body, actor in writes:
        st, b = call(method, path, body, actor=actor)
        check(f"{label}: {what} is 409 STRUCTURE_LOCKED naming decision #{dec_id}, from the decision half "
              f"(\"routed exposure\")",
              st == 409 and "STRUCTURE_LOCKED" in msg_of(b) and named in msg_of(b) and decision_half in msg_of(b),
              f"{st} {msg_of(b)}")


# ---- 5a. ROUTED (PENDING_APPROVAL): the approver is deciding on THIS structure ----
lref, lwc, lsub, lcol = structured_rated_deal("A")
st, dec = call("POST", f"/decision/api/decisions/{lref}/route", actor="credit.ops")
dec = must(st, dec, "route the lock deal")
st, app_now = call("GET", f"/origination/api/applications/{lref}")
check("5a precondition: the deal is ROUTED (PENDING_APPROVAL, one signatory) and its status is DERIVED from that "
      "decision of record (PENDING_APPROVAL, basis LIFECYCLE, statusDecisionId = the routed id) — the route moved it, "
      "nobody typed it (LIFECYCLE-PLAN §2)",
      dec.get("status") == "PENDING_APPROVAL" and dec.get("committeeMode") is False
      and (app_now or {}).get("status") == "PENDING_APPROVAL"
      and (app_now or {}).get("statusBasis") == "LIFECYCLE"
      and (app_now or {}).get("statusDecisionId") == dec.get("id"),
      f"{dec.get('status')} {dec.get('committeeMode')} {(app_now or {}).get('status')} "
      f"{(app_now or {}).get('statusBasis')} #{(app_now or {}).get('statusDecisionId')}")
st, before, env_before = structure_of(lref)
check("5a non-vacuity: the routed structure is two facilities (40M + 5M), a sublimit and two collaterals, and "
      "its total IS the routed exposure",
      st == 200 and len(env_before.get("facilities") or []) == 2 and len(env_before.get("collaterals") or []) == 2
      and any(len(f.get("sublimits") or []) == 1 for f in env_before.get("facilities") or [])
      and abs(env_before.get("totalProposedAmount", 0) - 45_000_000) < 1
      and abs((dec.get("routedExposure") or 0) - env_before.get("totalProposedAmount", 0)) < 1,
      f"total={env_before.get('totalProposedAmount')} routed={dec.get('routedExposure')}")
refuse_every_structure_write("5a ROUTED", lref, lwc, lsub, lcol, dec["id"])
st, after, env_after = structure_of(lref)
check("5a INVARIANT: the envelope is byte-identical after every refused write", st == 200 and after == before,
      f"{env_before.get('totalProposedAmount')} -> {env_after.get('totalProposedAmount')}")

# ---- 5b. DECIDED APPROVE: the sanctioned structure is what gets booked ----
st, appr = call("POST", f"/decision/api/decisions/{lref}/decide",
                {"outcome": "APPROVE", "role": dec.get("requiredAuthority"), "rationale": "Within delegation."},
                actor="credit.officer")
appr = must(st, appr, "approve the lock deal")
check("5b precondition: the decision is DECIDED APPROVE", appr.get("status") == "DECIDED"
      and appr.get("outcome") == "APPROVE", str((appr.get("status"), appr.get("outcome"))))
refuse_every_structure_write("5b APPROVED", lref, lwc, lsub, lcol, dec["id"])
st, after, env_after = structure_of(lref)
check("5b INVARIANT: the sanctioned envelope is byte-identical, and its total is still the routed exposure",
      st == 200 and after == before
      and abs(env_after.get("totalProposedAmount", 0) - (appr.get("routedExposure") or 0)) < 1,
      f"total={env_after.get('totalProposedAmount')} routed={appr.get('routedExposure')}")

# ---- 5c. the other direction: a send-back (REFER) reopens the structure for rework ----
rref, rwc, rsub, rcol = structured_rated_deal("R")
rdec = must(*call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops"), "route the rework deal")
must(*call("POST", f"/decision/api/decisions/{rref}/decide",
           {"outcome": "REFER", "role": rdec.get("requiredAuthority"), "rationale": "Restructure and resubmit."},
           actor="credit.officer"), "refer the rework deal")
st, r = call("PATCH", f"/origination/api/applications/facilities/{rwc['id']}", {"amount": 6_000_000}, actor="rm.user")
check("5c: after a REFER (send-back) with nothing binding beneath it, the structure is editable again (200)",
      st == 200 and near((r or {}).get("amount"), 6_000_000), f"{st} {msg_of(r)}")
st, rr = call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops")
check("5c: ...and the re-route is evaluated on the REWORKED structure (routed exposure 46M = 40M + 6M)",
      st == 200 and near((rr or {}).get("routedExposure"), 46_000_000), f"{st} {(rr or {}).get('routedExposure')}")

# P0-2c: this suite never TYPES the application status — APPROVED (§4, §5) and PENDING_APPROVAL (§5) come from
# the real route / decide, and are asserted DERIVED (basis LIFECYCLE) where they are used.
import re as _re_p
with open(__file__, encoding="utf-8") as _fh:
    _src = _fh.read()
_hits = _re_p.findall(r'"PATCH",\s*f"/origination/api/applications/\{[^}]+\}/status"', _src)
check("P0-2c: the suite sends no application-status PATCH (the status is derived, never typed)",
      not _hits, f"{len(_hits)} status PATCH call(s)")

print(f"\n== Deal-CRUD edit e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
