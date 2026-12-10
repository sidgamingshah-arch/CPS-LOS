#!/usr/bin/env python3
"""
Post-sanction facility amendment via DoA — e2e.

  1. An increase routes to the DoA authority for the POST-amendment total
     exposure x current grade (DOA_MATRIX rule pack — regime data, not code).
  2. Approval needs role RANK >= required authority (RBAC) AND a different
     human than the proposer (SoD).
  3. On approval the origination facility of record AND the limit tree update;
     the freed/granted headroom is immediately drawable.
  4. Guards: decrease below committed drawdowns blocked; one PROPOSED
     amendment per facility; tenor extension applies to the limit node.
  5. (8b) An amendment whose stored authority is OFF the Authorities ladder (planted in the live
     decision.db, as e2e_decisioning 0k does — the router can no longer produce one) is refused
     409 UNKNOWN_AUTHORITY naming it, for the lowest ladder rung and a CRO alike, with nothing
     applied to the facility or the limit tree; reject stays the way out. (rank -1 used to let
     ANY role through.) SKIPPED, and said so, when decision.db is not reachable.
"""
import json
import sys
import urllib.error
import urllib.request

import off_ladder_plant as offl

GW = "http://localhost:8080"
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
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}"); sys.exit(1)
    return b




def spread_lines():
    def ln(v):
        return {"value": v, "sourceDocument": "m", "confidence": 1.0}
    return {"periods": [
        {"label": "FY2024", "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": ln(4e9), "COGS": ln(2.6e9), "OPERATING_EXPENSES": ln(0.6e9), "DEPRECIATION": ln(0.15e9),
            "INTEREST_EXPENSE": ln(0.12e9), "TAX": ln(0.1e9), "TOTAL_ASSETS": ln(5e9), "CURRENT_ASSETS": ln(2e9),
            "CASH": ln(0.5e9), "CURRENT_LIABILITIES": ln(1.3e9), "SHORT_TERM_DEBT": ln(0.4e9),
            "LONG_TERM_DEBT": ln(1.0e9), "CURRENT_PORTION_LTD": ln(0.15e9), "NET_WORTH": ln(2.3e9),
            "CFO": ln(0.55e9)}}]}


def rated_application(name, reg, amount, currency="INR"):
    st, c = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": reg,
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    c = must(st, c, "cp")
    st, a = call("POST", "/origination/api/applications", {
        "counterpartyId": c["id"], "counterpartyRef": c["reference"], "counterpartyName": c["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": currency, "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2, "secured": True}, actor="rm.user")
    r = must(st, a, "app")["reference"]
    call("POST", f"/origination/api/applications/{r}/spread", spread_lines(), actor="analyst.user")
    call("POST", f"/origination/api/applications/{r}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{r}/rate", actor="analyst.user")
    st, fs = call("GET", f"/origination/api/applications/{r}/facilities")
    return c, r, must(st, fs, "facilities")[0]["reference"]


# Sized inside the INDIVIDUAL tiers of the seeded IN-RBI DOA_MATRIX (RM_HEAD <= 50M < CREDIT_OFFICER <= 250M <
# CREDIT_COMMITTEE <= 1bn) so the APPLY path is exercised end to end by one signatory. A committee-class
# amendment (CREDIT_COMMITTEE / BOARD_COMMITTEE) cannot be approved by a single signature at all — §7.
BASE, INCREASED = 200_000_000, 240_000_000
print("== 0. Setup: rated deal, limit tree, 100M drawn ==")
cp, ref, fref = rated_application("Vega Auto Components Ltd", "AM-VA-1", BASE)
st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
cif = must(st, tree, "limit tree")["cif"]
call("POST", f"/decision/api/cps/{ref}/seed", actor="credit.ops")
st, reg = call("GET", f"/decision/api/cps/{ref}")
for c in reg:
    if c["mandatory"] and c["status"] == "OPEN":
        call("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + c["code"]}, actor="cad.maker")
st, d1 = call("POST", f"/decision/api/disbursement/{ref}/request",
              {"facilityRef": fref, "amount": 100_000_000, "currency": "INR",
               "purpose": "tranche 1"}, actor="credit.ops")
d1 = must(st, d1, "request d1")
call("POST", f"/decision/api/disbursement/{d1['id']}/authorize", {}, actor="credit.officer")
st, d1r = call("POST", f"/decision/api/disbursement/{d1['id']}/release", actor="treasury.ops")
must(st, d1r, "release d1")
print(f"    deal {ref}, facility {fref}, 200M sanctioned / 100M drawn")

print("\n== 1. Propose an increase 200M -> 240M — routed by the DoA matrix ==")
st, body = call("POST", f"/decision/api/amendments/{ref}/propose",
                {"facilityRef": fref, "newAmount": INCREASED, "reason": "intern tries"},
                actor="intern2.user")
check("unknown actor cannot propose (403 role)", st == 403, f"{st} {body}")
st, a1 = call("POST", f"/decision/api/amendments/{ref}/propose",
              {"facilityRef": fref, "newAmount": INCREASED,
               "reason": "expansion phase 2 working capital"}, actor="rm.user")
a1 = must(st, a1, "propose increase")
check("amendment PROPOSED with type INCREASE", a1["status"] == "PROPOSED" and a1["amendmentType"] == "INCREASE",
      str(a1))
check("routed exposure = post-amendment total (240M)", abs(a1["routedExposure"] - INCREASED) < 1,
      str(a1["routedExposure"]))
check("240M routes to CREDIT_OFFICER (50M < x <= 250M band)",
      a1["requiredAuthority"] == "CREDIT_OFFICER", str(a1["requiredAuthority"]))
check("a single-currency amendment converts nothing, so it pins NO FX snapshot (fxSnapshot null — unchanged)",
      "fxSnapshot" in a1 and a1["fxSnapshot"] is None, str(a1.get("fxSnapshot")))

print("\n== 2. Only one PROPOSED amendment per facility ==")
st, body = call("POST", f"/decision/api/amendments/{ref}/propose",
                {"facilityRef": fref, "newAmount": 245_000_000, "reason": "another"}, actor="rm.user")
check("second concurrent proposal blocked (409)", st == 409, f"{st} {body}")

print("\n== 3. Approval needs authority RANK + a different human ==")
st, body = call("POST", f"/decision/api/amendments/{a1['id']}/approve", {}, actor="rm.user")
check("proposer cannot self-approve (403 SoD)", st == 403, f"{st} {body}")
st, body = call("POST", f"/decision/api/amendments/{a1['id']}/approve", {}, actor="rm.head")
check("RM_HEAD (rank below CREDIT_OFFICER) blocked (403)",
      st == 403 and "CREDIT_OFFICER" in str(body), f"{st} {body}")
st, a1ok = call("POST", f"/decision/api/amendments/{a1['id']}/approve",
                {"comment": "credit minutes 2026-06-12"}, actor="credit.officer")
check("CREDIT_OFFICER approves", st == 200 and a1ok["status"] == "APPROVED", f"{st} {a1ok}")
check("appliedAt stamped", a1ok.get("appliedAt") is not None, str(a1ok.get("appliedAt")))

print("\n== 4. The amendment is APPLIED: facility of record + limit tree + headroom ==")
st, facs2 = call("GET", f"/origination/api/applications/{ref}/facilities")
fac2 = next(f for f in facs2 if f["reference"] == fref)
check("origination facility amount now 240M", abs(fac2["amount"] - INCREASED) < 1, str(fac2["amount"]))
st, node = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
check("limit node sanctioned now 240M", abs(node["sanctionedAmount"] - INCREASED) < 1,
      str(node["sanctionedAmount"]))
st, view = call("GET", f"/limits/api/limits/view?cif={cif}")
check("obligor root rolled up to 240M", abs(view["totalSanctionedBase"] - INCREASED) < 1,
      str(view.get("totalSanctionedBase")))
# 100M drawn; under the old 200M cap a 130M draw was impossible — now it fits.
st, d2 = call("POST", f"/decision/api/disbursement/{ref}/request",
              {"facilityRef": fref, "amount": 130_000_000, "currency": "INR",
               "purpose": "post-amendment draw"}, actor="credit.ops")
check("new headroom immediately drawable (100+130 <= 240)", st == 200 and d2["status"] == "DRAFT", f"{st} {d2}")
call("POST", f"/decision/api/disbursement/{d2['id']}/cancel", {"reason": "probe"}, actor="credit.ops")

print("\n== 5. Decrease below committed drawdowns is blocked ==")
st, body = call("POST", f"/decision/api/amendments/{ref}/propose",
                {"facilityRef": fref, "newAmount": 80_000_000,
                 "reason": "shrink below the 100M already drawn"}, actor="rm.user")
check("decrease below committed blocked (400)", st == 400 and "committed" in str(body), f"{st} {body}")

print("\n== 6. Tenor extension flows the same lane ==")
st, a2 = call("POST", f"/decision/api/amendments/{ref}/propose",
              {"facilityRef": fref, "newTenorMonths": 84,
               "reason": "repayment re-profiled to 7 years"}, actor="rm.user")
a2 = must(st, a2, "propose tenor extension")
check("type TENOR_EXTENSION, amount unchanged",
      a2["amendmentType"] == "TENOR_EXTENSION" and a2.get("proposedAmount") is None, str(a2))
st, a2ok = call("POST", f"/decision/api/amendments/{a2['id']}/approve",
                {"comment": "ok"}, actor="cro")
check("CRO (rank above CREDIT_OFFICER) approves the extension", st == 200 and a2ok["status"] == "APPROVED", f"{st}")
st, facs3 = call("GET", f"/origination/api/applications/{ref}/facilities")
fac3 = next(f for f in facs3 if f["reference"] == fref)
check("facility tenor now 84", fac3["tenorMonths"] == 84, str(fac3["tenorMonths"]))
st, node2 = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
check("limit node tenor now 84", node2["tenorMonths"] == 84, str(node2["tenorMonths"]))

print("\n== 7. A COMMITTEE-CLASS amendment cannot be approved by one signature ==")
st, a3 = call("POST", f"/decision/api/amendments/{ref}/propose",
              {"facilityRef": fref, "newAmount": 950_000_000, "reason": "speculative"}, actor="rm.user")
a3 = must(st, a3, "propose the committee-class increase")
check("950M routes to CREDIT_COMMITTEE on the post-amendment total",
      a3["requiredAuthority"] == "CREDIT_COMMITTEE" and abs(a3["routedExposure"] - 950_000_000) < 1, str(a3))
held = {}
st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
for r in (recs or []) if st == 200 else []:
    held[r.get("recordKey")] = (r.get("payload") or {}).get("roles") or []
check("non-vacuity: credit.committee and cro both HOLD CREDIT_COMMITTEE rank, so a refusal is not a rank refusal",
      "CREDIT_COMMITTEE" in held.get("credit.committee", []) and "CREDIT_COMMITTEE" in held.get("cro", []),
      str((held.get("credit.committee"), held.get("cro"))))
for member in ("credit.committee", "cro"):
    st, body = call("POST", f"/decision/api/amendments/{a3['id']}/approve", {"comment": "one signature"}, actor=member)
    check(f"{member} alone cannot approve the CREDIT_COMMITTEE amendment (409 COMMITTEE_CLASS_AMENDMENT)",
          st == 409 and "COMMITTEE_CLASS_AMENDMENT" in str(body), f"{st} {body}")
st, a3now = call("GET", f"/decision/api/amendments/{ref}")
a3row = next((x for x in (a3now or []) if x.get("id") == a3["id"]), {})
st, facs7 = call("GET", f"/origination/api/applications/{ref}/facilities")
st, node7 = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
check("...it stays PROPOSED, and neither the facility of record nor the limit node moved (still 240M)",
      a3row.get("status") == "PROPOSED" and a3row.get("decidedBy") is None
      and abs(next(f for f in facs7 if f["reference"] == fref)["amount"] - INCREASED) < 1
      and abs(node7["sanctionedAmount"] - INCREASED) < 1,
      str((a3row.get("status"), a3row.get("decidedBy"), node7.get("sanctionedAmount"))))

print("\n== 8. Reject lane + history ==")
st, body = call("POST", f"/decision/api/amendments/{a3['id']}/reject",
                {"reason": "no authority"}, actor="loan.ops")
check("actor with no DoA-ladder authority cannot reject (403)", st == 403, f"{st} {body}")
st, a3r = call("POST", f"/decision/api/amendments/{a3['id']}/reject",
               {"reason": "insufficient collateral cover for 950M"}, actor="credit.officer")
check("rejected by an authority holder", st == 200 and a3r["status"] == "REJECTED", f"{st}")
st, facs4 = call("GET", f"/origination/api/applications/{ref}/facilities")
check("rejected amendment did NOT touch the facility",
      abs(next(f for f in facs4 if f["reference"] == fref)["amount"] - INCREASED) < 1, str(facs4))
st, hist = call("GET", f"/decision/api/amendments/{ref}")
check("history lists all three amendments", st == 200 and len(hist) == 3, str(len(hist) if hist else 0))
st, audit_rows = call("GET", "/decision/api/audit")
check("FACILITY_AMENDMENT_APPROVED stamped HUMAN",
      any(a.get("eventType") == "FACILITY_AMENDMENT_APPROVED" and a.get("actorType") == "HUMAN"
          for a in audit_rows), "")

print("\n== 8b. An amendment whose stored authority is OFF the Authorities ladder is refused for everybody ==")
OFF = offl.OFF_LADDER
if not offl.available():
    offl.skip("8b", "a proposed amendment")
else:
    st, a4 = call("POST", f"/decision/api/amendments/{ref}/propose",
                  {"facilityRef": fref, "newAmount": 245_000_000, "reason": "8b off-ladder fixture"}, actor="rm.user")
    a4 = must(st, a4, "propose the 8b fixture (an individual-tier increase)")
    planted = offl.execute("UPDATE facility_amendments SET required_authority = ? WHERE id = ? AND status = 'PROPOSED'"
                           " AND required_authority = ?", (OFF, a4["id"], a4["requiredAuthority"]))
    held = offl.actor_roles(call)
    st, a4now = call("GET", f"/decision/api/amendments/{ref}")
    a4row = next((x for x in (a4now or []) if x.get("id") == a4["id"]), {})
    check(f"8b non-vacuity: the PROPOSED amendment (routed {a4['requiredAuthority']}) now requires '{OFF}'; rm.head"
          " holds only the lowest ladder rung and cro outranks every real tier, so no refusal below is a rank refusal",
          planted == 1 and a4row.get("requiredAuthority") == OFF and a4row.get("status") == "PROPOSED"
          and set(held.get("rm.head") or []) <= {"RM_HEAD", "RM"} and "BOARD_COMMITTEE" in (held.get("cro") or []),
          str((planted, a4row.get("requiredAuthority"), held.get("rm.head"), held.get("cro"))))
    for who in ("rm.head", "credit.officer", "cro"):
        st, body = call("POST", f"/decision/api/amendments/{a4['id']}/approve", {"comment": f"8b by {who}"}, actor=who)
        check(f"8b '{who}' cannot approve an amendment requiring '{OFF}' -> 409 UNKNOWN_AUTHORITY naming it"
              " (rank -1 used to let ANY role through)", offl.refused(st, body), f"{st} {body}")
    st, a4now = call("GET", f"/decision/api/amendments/{ref}")
    a4row = next((x for x in (a4now or []) if x.get("id") == a4["id"]), {})
    st, facs8 = call("GET", f"/origination/api/applications/{ref}/facilities")
    st, node8 = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={fref}")
    check("8b ...and nothing was applied: still PROPOSED, no decider, the facility of record and the limit node"
          " still at 240M",
          a4row.get("status") == "PROPOSED" and a4row.get("decidedBy") is None
          and abs(next(f for f in facs8 if f["reference"] == fref)["amount"] - INCREASED) < 1
          and abs(node8["sanctionedAmount"] - INCREASED) < 1,
          str((a4row.get("status"), a4row.get("decidedBy"), node8.get("sanctionedAmount"))))
    st, a4r = call("POST", f"/decision/api/amendments/{a4['id']}/reject",
                   {"reason": "8b: routed under a pack whose authority is off the ladder"}, actor="credit.officer")
    check("8b the way out stays open: a ladder-authority holder REJECTS it (reject is not ranked against it)",
          st == 200 and a4r["status"] == "REJECTED", f"{st} {a4r}")

print("\n== 9. A multi-currency deal's amendment routes on its FX-converted total (the same basis as its decision) ==")
st, fx = call("GET", "/limits/api/limits/eod/fx")
rates = {str(k).upper(): float(v) for k, v in ((fx or {}).get("rates") or {}).items()} if st == 200 else {}
usd_inr = rates.get("USD", 0.0) / (rates.get("INR") or 1.0)
_, fxref, fxfac = rated_application("Vega Auto Components FX Ltd", "AM-VA-FX", 30_000_000)
must(*call("POST", f"/origination/api/applications/{fxref}/facilities",
           {"facilityType": "WORKING_CAPITAL", "amount": 2_000_000, "currency": "USD", "tenorMonths": 12,
            "purpose": "USD working capital"}, actor="rm.user"), "add the USD facility")
want = 31_000_000 + round(2_000_000 * usd_inr, 2)
check("non-vacuity: USD trades away from INR in the FX table, and the converted total (31M + 2M x rate) lands in"
      " the CREDIT_OFFICER band while the raw sum (33M) would land in RM_HEAD's",
      usd_inr > 1 and 50_000_000 < want <= 250_000_000, str((usd_inr, want)))
st, afx = call("POST", f"/decision/api/amendments/{fxref}/propose",
               {"facilityRef": fxfac, "newAmount": 31_000_000, "reason": "small top-up"}, actor="rm.user")
afx = must(st, afx, "propose on the multi-currency deal")
check("routedExposure is the FX-converted post-amendment total (31M + 2M USD at limit-service's rate) — not 33M",
      abs(afx["routedExposure"] - want) < 0.01, f"{afx.get('routedExposure')} vs {want}")
check("...so it routes CREDIT_OFFICER, the deal's own tier — not RM_HEAD", afx["requiredAuthority"] == "CREDIT_OFFICER",
      str(afx.get("requiredAuthority")))
# THE FX SNAPSHOT IS PINNED ON THE AMENDMENT (the RoutingFxPin a credit decision records as
# routingBasis.fxSnapshot): which limit-service table version and which governed rate per leg converted the
# post-amendment total. The amendment used to record only the converted figure — nothing said WHICH rates.
st, fxv = call("GET", "/limits/api/limits/eod/fx")
fxv = must(st, fxv, "limit-service FX view after the amendment proposal")
apin = afx.get("fxSnapshot") or {}
alegs = apin.get("legs") or {}
aprov = fxv.get("provenance") or {}
check("the amendment pins limit-service's snapshotVersion, its base and BOTH conversion legs (USD and INR), each"
      " with the rate, method and version the FX view's provenance carries",
      apin.get("snapshotVersion") == fxv.get("snapshotVersion") and apin.get("base") == fxv.get("base")
      and apin.get("source") and set(alegs) == {"USD", "INR"}
      and all(alegs[c].get("rate") == float(fxv["rates"][c]) and alegs[c].get("method") == aprov[c]["method"]
              and alegs[c].get("version") == aprov[c]["version"] for c in ("USD", "INR")),
      str({"pin": apin, "snapshotVersion": fxv.get("snapshotVersion")}))
check("every pinned leg is a governed rate: SEED or an authorised write (IN_BAND_REFRESH / MAKER_CHECKER)",
      bool(alegs) and all(l.get("method") in ("SEED", "IN_BAND_REFRESH", "MAKER_CHECKER") for l in alegs.values()),
      str({c: l.get("method") for c, l in alegs.items()}))
st, fxhist = call("GET", f"/decision/api/amendments/{fxref}")
fxrow = next((x for x in (fxhist or []) if x.get("id") == afx["id"]), {})
check("the pin is STORED on the amendment row (the history read returns the same snapshot)",
      st == 200 and fxrow.get("fxSnapshot") == afx.get("fxSnapshot"), str(fxrow.get("fxSnapshot")))
st, fxaud = call("GET", f"/decision/api/audit/subject?type=FacilityAmendment&id={afx['id']}")
fxprop = [e for e in (fxaud or []) if st == 200 and e.get("eventType") == "FACILITY_AMENDMENT_PROPOSED"]
check("FACILITY_AMENDMENT_PROPOSED carries the same fxSnapshot on its detail",
      len(fxprop) == 1 and (fxprop[0].get("detail") or {}).get("fxSnapshot") == afx.get("fxSnapshot"),
      str([e.get("detail", {}).get("fxSnapshot") for e in fxprop]))
must(*call("POST", f"/decision/api/amendments/{afx['id']}/reject", {"reason": "probe only"}, actor="credit.officer"),
     "clean up the FX probe")

print(f"\n== Amendment e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
