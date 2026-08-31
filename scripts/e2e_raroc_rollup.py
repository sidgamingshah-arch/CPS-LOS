#!/usr/bin/env python3
"""
RAROC roll-up e2e — the deterministic FACILITY -> TRANSACTION -> CIF -> GROUP ladder
(portfolio-service GET /api/raroc-rollup).

The roll-up's whole claim is that it QUOTES deterministic figures and never recomputes them, so
this suite is a reconciliation, not a smoke test. It builds a fixture whose arithmetic is checkable
by hand — one borrower group, two obligors, one deal each, and TWO facilities on the first deal —
and then asserts:

  * every additive measure at a parent is the EXACT sum of its children, at all three joins
    (facility -> transaction, transaction -> CIF, CIF -> group), and the four LEVEL totals are
    therefore the same figure;
  * each parent's RAROC / rate is exactly the stated weighted mean of its children's quoted ratios
    (capital-charge weighted for RAROC + hurdle, EAD weighted for the rate) — a mean, never a
    re-derivation from PD/LGD/rule packs;
  * the SUMMARY output's level totals are byte-identical to the DETAILED output's, and the node
    counts match the DETAILED tree;
  * every quoted figure equals its authoritative source BYTE FOR BYTE — the deal's own
    GET /risk/api/risk/{ref} rating/capital/pricing, its published detail.perFacility rows, and this
    book's exposure row;
  * projected and existing are BOTH present at every level and are genuinely different numbers
    where the fixture makes them differ (drawn utilisation vs sanctioned, tracked actual RAROC vs
    the priced projection);
  * a node that cannot be placed is counted in a LABELLED bucket rather than dropped — no pricing
    result, no per-facility breakdown, no booked exposure, no limit node, no tracked actual, and a
    grade off the AAA..D ladder each have their own reason code, and the reconciliation identity
    scanned == rolled + excluded holds;
  * risk-service being UNREADABLE yields 502, not an empty roll-up — a zero must never be
    indistinguishable from a book that genuinely carries no RAROC;
  * and the CLOSING INVARIANTS: after every roll-up run, the underlying deals' rating grade/PD,
    capital RWA/capitalRequired and PricingResult are byte-identical. A report must not move a
    figure.

The risk-service outage section stops and RESTARTS risk-service via /tmp/helix-risk-service.pid.
Set HELIX_E2E_SKIP_OUTAGE=1 to skip it (it is skipped automatically when no pid file exists, e.g.
a docker-compose stack).
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The AAA..D master ladder, best->worst. Hardcoded on purpose: the suite asserts the SERVER bands
# on this ladder, so the expectation must not come from the server.
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]

# The ladder the roll-up publishes, leaf -> root.
LEVELS = ["FACILITY", "TRANSACTION", "CIF", "GROUP"]

# Additive measures: a parent must be the EXACT sum of its children.
ADDITIVE = ["nominalAmount", "ead", "rwa", "expectedLoss", "capitalCharge"]

# Every excluded-bucket reason the endpoint promises to publish (count 0 when unused), so a caller
# can assert the reconciliation identity without first discovering which buckets are populated.
BUCKETS = ["NO_BOOKED_EXPOSURE", "NO_RISK_RESULT", "NO_PRICING_RESULT", "NO_CAPITAL_RESULT",
           "NO_FACILITY_DETAIL", "NO_LIMIT_NODE", "NO_TRACKED_ACTUAL", "OFF_LADDER_GRADE"]

# The roll-up requires a NAMED actor holding a report-run role — the run is stamped into the
# append-only audit trail, so there is no default principal to fabricate.
REPORT_ACTOR = "credit.officer"

# Money is compared to the cent (both sides are already rounded to 2dp server-side); ratios to the
# 6th decimal (the emitted precision).
CENT = 0.005
RATIO = 5e-7


def call(method, path, body=None, actor=None, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except Exception as e:                       # connection refused / read timeout
        return 0, str(e)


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


def line(v):
    return {"value": v, "sourceDocument": "raroc.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def spread(ref):
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="analyst.user")


def counterparty(name, reg):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": reg,
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING",
        "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
        "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    return must(st, cp, f"counterparty {name}")


def application(cp, amount, tenor):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": "TERM_LOAN", "requestedAmount": amount, "currency": "INR",
        "tenorMonths": tenor, "purpose": "Working capital",
        "collateralType": "PROPERTY", "collateralValue": amount * 1.2, "secured": True},
        actor="rm.user")
    return must(st, app, "application")["reference"]


def add_facility(ref, ftype, amount, tenor):
    st, f = call("POST", f"/origination/api/applications/{ref}/facilities",
                 {"facilityType": ftype, "amount": amount, "currency": "INR",
                  "tenorMonths": tenor, "purpose": "roll-up fixture"}, actor="rm.user")
    return must(st, f, f"facility {ftype} on {ref}")


def rate_capital_price(ref, price=True):
    st, r = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    must(st, r, f"rate {ref}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro")
    st, c = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    must(st, c, f"capital {ref}")
    if price:
        st, p = call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
        must(st, p, f"pricing {ref}")


def book(ref):
    st, e = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                 {"daysPastDue": 0}, actor="credit.ops")
    return must(st, e, f"register {ref}")


def rollup(qs="", actor=REPORT_ACTOR, expect=200):
    st, v = call("GET", "/portfolio/api/raroc-rollup" + qs, actor=actor)
    if expect is None:
        return st, v
    return must(st, v, "raroc-rollup" + qs, expect)


def level(v, name):
    return next(l for l in v["levels"] if l["level"] == name)


def bucket(v, reason):
    return next((b for b in v["excluded"] if b["reason"] == reason), None)


def close(a, b, tol=CENT):
    return a is not None and b is not None and abs(a - b) <= tol


# ================================================================= 1. build the fixture

print("== 1. Fixture: one group, two obligors, deal A with TWO facilities, deal B with one ==")

st, grp = call("POST", "/counterparty/api/initiation/groups",
               {"name": "RAROC Rollup Group", "groupRmId": "rm.group", "country": "IN",
                "multiCountry": False}, actor="rm.alice")
grp = must(st, grp, "create group")
GROUP_REF = "GRP-%s" % grp["id"]

cp_a = counterparty("Raroc Rollup Alpha Ltd", "RRA-1")
cp_b = counterparty("Raroc Rollup Bravo Ltd", "RRB-1")
# Tag BEFORE booking: PortfolioService snapshots groupRef onto the exposure row at registration.
call("POST", f"/counterparty/api/initiation/counterparties/{cp_a['id']}/group/{grp['id']}", actor="rm.alice")
call("POST", f"/counterparty/api/initiation/counterparties/{cp_b['id']}/group/{grp['id']}", actor="rm.alice")

# Deal A: two facilities -> two facility leaves on the ladder.
deal_a = application(cp_a, 200_000_000, 60)
fa1 = add_facility(deal_a, "TERM_LOAN", 120_000_000, 60)
fa2 = add_facility(deal_a, "CASH_CREDIT", 80_000_000, 12)
spread(deal_a)
rate_capital_price(deal_a)
exp_a = book(deal_a)

# Deal B: one facility -> one facility leaf.
deal_b = application(cp_b, 100_000_000, 48)
fb1 = add_facility(deal_b, "TERM_LOAN", 100_000_000, 48)
spread(deal_b)
rate_capital_price(deal_b)
exp_b = book(deal_b)

check("both deals booked into the same group", exp_a["groupRef"] == GROUP_REF and exp_b["groupRef"] == GROUP_REF,
      f"{exp_a.get('groupRef')} / {exp_b.get('groupRef')} vs {GROUP_REF}")
check("deal A carries two proposed facilities, deal B one",
      len(must(*call("GET", f"/origination/api/applications/{deal_a}/facilities"), "facs A")) == 2
      and len(must(*call("GET", f"/origination/api/applications/{deal_b}/facilities"), "facs B")) == 1)

# EXISTING side: build the limit tree and DRAW on it, so utilised != sanctioned and the existing
# figures are genuinely different numbers from the projected ones.
st, tree_a = call("POST", f"/limits/api/limits/build/{deal_a}", actor="credit.ops")
must(st, tree_a, "limit tree A")
st, tree_b = call("POST", f"/limits/api/limits/build/{deal_b}", actor="credit.ops")
must(st, tree_b, "limit tree B")
st, nodes_a = call("GET", f"/limits/api/limits/by-application?applicationRef={deal_a}")
nodes_a = must(st, nodes_a, "limit nodes A")
fac_nodes_a = [n for n in nodes_a if n.get("facilityRef")]
check("limit tree A exposes a node per facility", len(fac_nodes_a) == 2, str(len(fac_nodes_a)))
drawn = 0.0
if fac_nodes_a:
    n0 = fac_nodes_a[0]
    amount = int(float(n0["baseAmount"] or n0["sanctionedAmount"]) * 0.30)
    st, ur = call("POST", "/limits/api/limits/utilise",
                  {"cif": cp_a["reference"], "productProcessor": "FINACLE",
                   "actions": [{"lineId": n0["reference"], "action": "UTILISE", "amount": amount,
                                "currency": "INR", "transactionRef": "RAROC-ROLLUP-1"}]},
                  actor="product.processor")
    ur = must(st, ur, "utilise on deal A facility 1")
    check("drawdown recorded on deal A facility 1", ur["results"][0]["success"], str(ur["results"][0]))
    drawn = amount

# EXISTING RAROC: compute a tracked ACTUAL for both deals so projected != existing.
for ref in (deal_a, deal_b):
    st, t = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/raroc/compute?period=Q1&realisedProvisionDelta=250000",
                 actor="portfolio.manager")
    must(st, t, f"actual RAROC {ref}")

# ------------------------------------------- deliberately unrollable deals, for the buckets
# Deal C: rated + capitalised + booked, never PRICED -> NO_PRICING_RESULT.
cp_c = counterparty("Raroc Rollup Charlie Ltd", "RRC-1")
deal_c = application(cp_c, 60_000_000, 36)
add_facility(deal_c, "TERM_LOAN", 60_000_000, 36)
spread(deal_c)
rate_capital_price(deal_c, price=False)
book(deal_c)

# Deal D: priced, but NO explicit facilities -> the deal was priced on its headline requested
# amount only, so it cannot be laddered from facility leaves -> NO_FACILITY_DETAIL.
cp_d = counterparty("Raroc Rollup Delta Ltd", "RRD-1")
deal_d = application(cp_d, 40_000_000, 24)
spread(deal_d)
rate_capital_price(deal_d)
book(deal_d)


# ============================================ 2. authoritative snapshot BEFORE any roll-up

print("== 2. Snapshot the authoritative figures BEFORE the roll-up runs ==")
st, risk_a_before = call("GET", f"/risk/api/risk/{deal_a}")
risk_a_before = must(st, risk_a_before, "risk summary A (before)")
st, risk_b_before = call("GET", f"/risk/api/risk/{deal_b}")
risk_b_before = must(st, risk_b_before, "risk summary B (before)")
st, comp_before = call("GET", "/portfolio/api/mis/composition")
comp_before = must(st, comp_before, "composition (before)")
per_fac_a = (risk_a_before["pricing"].get("detail") or {}).get("perFacility") or []
check("risk-service publishes a per-facility pricing breakdown for deal A",
      len(per_fac_a) == 2, str(len(per_fac_a)))


# ================================================== 3. shape of the DETAILED group roll-up

print("== 3. DETAILED roll-up: the four-level ladder, group-rooted ==")
v = rollup(f"?groupRef={GROUP_REF}&output=DETAILED")
check("basis declares quoted projected-vs-existing",
      v["basis"] == "QUOTED_PROJECTED_VS_EXISTING", str(v.get("basis")))
check("the endpoint asserts, machine-readably, that it quoted rather than recomputed",
      v["quotedNotRecomputed"] is True and v["deterministic"] is True,
      f"quoted={v.get('quotedNotRecomputed')} deterministic={v.get('deterministic')}")
check("ladder is FACILITY -> TRANSACTION -> CIF -> GROUP", v["ladder"] == LEVELS, str(v.get("ladder")))
check("all four levels are always reported", [l["level"] for l in v["levels"]] == LEVELS,
      str([l["level"] for l in v["levels"]]))
check("scope is echoed back from the response, not the request",
      v["groupRef"] == GROUP_REF and v["counterpartyRef"] is None and v["reference"] is None,
      f"{v.get('groupRef')} / {v.get('counterpartyRef')} / {v.get('reference')}")

check("exactly one group node in scope", len(v["tree"]) == 1, str(len(v["tree"])))
g = v["tree"][0]
check("the group node is the group of record", g["nodeRef"] == GROUP_REF and g["level"] == "GROUP",
      f"{g.get('nodeRef')} {g.get('level')}")
check("group has two CIF children", len(g["children"]) == 2, str(len(g["children"])))
cif_by_ref = {c["nodeRef"]: c for c in g["children"]}
check("both obligors appear as CIF nodes",
      cp_a["reference"] in cif_by_ref and cp_b["reference"] in cif_by_ref, str(list(cif_by_ref)))
cif_a, cif_b = cif_by_ref[cp_a["reference"]], cif_by_ref[cp_b["reference"]]
tx_a = cif_a["children"][0]
tx_b = cif_b["children"][0]
check("each CIF has exactly its one transaction",
      len(cif_a["children"]) == 1 and len(cif_b["children"]) == 1
      and tx_a["nodeRef"] == deal_a and tx_b["nodeRef"] == deal_b,
      f"{tx_a.get('nodeRef')} / {tx_b.get('nodeRef')}")
check("deal A has TWO facility leaves, deal B has ONE",
      len(tx_a["children"]) == 2 and len(tx_b["children"]) == 1,
      f"{len(tx_a['children'])} / {len(tx_b['children'])}")
check("every leaf is level FACILITY and carries no children",
      all(f["level"] == "FACILITY" and f["children"] == []
          for f in tx_a["children"] + tx_b["children"]))
check("group counts 2 transactions and 3 facilities",
      g["transactionCount"] == 2 and g["facilityCount"] == 3,
      f"{g.get('transactionCount')} / {g.get('facilityCount')}")


# ================================================ 4. EXACT summation at every join

print("== 4. Every parent is the EXACT sum of its children (all three joins) ==")


def sum_children(children, field):
    return sum(c["projected"][field] for c in children)


for name, parent, children in (
    ("transaction A <- its 2 facilities", tx_a, tx_a["children"]),
    ("transaction B <- its 1 facility", tx_b, tx_b["children"]),
    ("CIF A <- its transactions", cif_a, cif_a["children"]),
    ("CIF B <- its transactions", cif_b, cif_b["children"]),
    ("group <- its 2 CIFs", g, g["children"]),
):
    bad = []
    for f in ADDITIVE:
        want = sum_children(children, f)
        got = parent["projected"][f]
        if abs(got - want) > CENT:
            bad.append(f"{f}: parent={got} children sum={want}")
    check(f"projected additive measures sum exactly — {name}", not bad, "; ".join(bad))

# The two facilities of deal A were sized 120m and 80m; the projected EADs must reflect BOTH, so
# the parent is provably not just the primary facility carried up.
fa_eads = sorted(f["projected"]["ead"] for f in tx_a["children"])
check("both of deal A's facilities carry a non-zero projected EAD",
      len(fa_eads) == 2 and fa_eads[0] > 0, str(fa_eads))
check("deal A's projected EAD equals the sum of BOTH facility EADs (not just the primary)",
      close(tx_a["projected"]["ead"], fa_eads[0] + fa_eads[1])
      and tx_a["projected"]["ead"] > fa_eads[1],
      f"{tx_a['projected']['ead']} vs {fa_eads}")

print("== 4b. Parent ratios are the STATED weighted mean of the quoted child ratios ==")
for name, parent, children in (
    ("transaction A", tx_a, tx_a["children"]),
    ("CIF A", cif_a, cif_a["children"]),
    ("group", g, g["children"]),
):
    cap = sum_children(children, "capitalCharge")
    ead = sum_children(children, "ead")
    want_raroc = (sum(c["projected"]["raroc"] * c["projected"]["capitalCharge"] for c in children) / cap) if cap else 0.0
    want_rate = (sum(c["projected"]["recommendedRate"] * c["projected"]["ead"] for c in children) / ead) if ead else 0.0
    want_hurdle = (sum(c["projected"]["hurdleRaroc"] * c["projected"]["capitalCharge"] for c in children) / cap) if cap else 0.0
    check(f"{name}: RAROC is the capital-charge-weighted mean of its children",
          close(parent["projected"]["raroc"], want_raroc, RATIO),
          f"{parent['projected']['raroc']} vs {want_raroc}")
    check(f"{name}: recommended rate is the EAD-weighted mean of its children",
          close(parent["projected"]["recommendedRate"], want_rate, RATIO),
          f"{parent['projected']['recommendedRate']} vs {want_rate}")
    check(f"{name}: hurdle is the capital-charge-weighted mean of its children",
          close(parent["projected"]["hurdleRaroc"], want_hurdle, RATIO),
          f"{parent['projected']['hurdleRaroc']} vs {want_hurdle}")
    check(f"{name}: the weighting basis is NAMED (a mean, never a recompute)",
          parent["projected"]["rarocBasis"] == "CAPITAL_WEIGHTED_MEAN"
          and parent["projected"]["rateBasis"] == "EAD_WEIGHTED_MEAN",
          f"{parent['projected']['rarocBasis']} / {parent['projected']['rateBasis']}")

check("a FACILITY leaf declares its ratios QUOTED, not averaged",
      all(f["projected"]["rarocBasis"] == "QUOTED" and f["projected"]["rateBasis"] == "QUOTED"
          for f in tx_a["children"]),
      str([f["projected"]["rarocBasis"] for f in tx_a["children"]]))


# ================================================== 5. level totals reconcile across levels

print("== 5. The four LEVEL totals are the same figure — only the node count changes ==")
lv = {name: level(v, name) for name in LEVELS}
bad = []
for f in ADDITIVE:
    vals = {name: lv[name]["projected"][f] for name in LEVELS}
    if max(vals.values()) - min(vals.values()) > CENT:
        bad.append(f"{f}: {vals}")
check("every additive measure is identical at all four levels", not bad, "; ".join(bad))
check("level node counts describe the tree",
      lv["GROUP"]["nodeCount"] == 1 and lv["CIF"]["nodeCount"] == 2
      and lv["TRANSACTION"]["nodeCount"] == 2 and lv["FACILITY"]["nodeCount"] == 3,
      str({k: lv[k]["nodeCount"] for k in LEVELS}))
check("the GROUP level total equals the single group node",
      all(close(lv["GROUP"]["projected"][f], g["projected"][f]) for f in ADDITIVE),
      str({f: (lv['GROUP']['projected'][f], g['projected'][f]) for f in ADDITIVE}))
check("the FACILITY level total equals the sum of the three leaves",
      close(lv["FACILITY"]["projected"]["ead"],
            sum(f["projected"]["ead"] for f in tx_a["children"] + tx_b["children"])),
      str(lv["FACILITY"]["projected"]["ead"]))
check("the FACILITY level declares booked measures NOT held at its granularity (never imputed)",
      lv["FACILITY"]["existing"]["bookedEad"] is None
      and lv["FACILITY"]["existing"]["bookedRwa"] is None
      and lv["FACILITY"]["existing"]["actualRaroc"] is None,
      str(lv["FACILITY"]["existing"]))
check("a facility NODE likewise declares them not held, and says so in words",
      tx_a["children"][0]["existing"]["bookedEad"] is None
      and "per DEAL" in tx_a["children"][0]["existing"]["granularityNote"],
      str(tx_a["children"][0]["existing"])[:200])
check("TRANSACTION and above DO carry the booked measures",
      lv["TRANSACTION"]["existing"]["bookedEad"] is not None
      and lv["GROUP"]["existing"]["bookedEad"] is not None)
check("booked EAD sums up the ladder identically from TRANSACTION to GROUP",
      close(lv["TRANSACTION"]["existing"]["bookedEad"], lv["GROUP"]["existing"]["bookedEad"])
      and close(lv["CIF"]["existing"]["bookedEad"], lv["GROUP"]["existing"]["bookedEad"]),
      f"{lv['TRANSACTION']['existing']['bookedEad']} / {lv['CIF']['existing']['bookedEad']} / {lv['GROUP']['existing']['bookedEad']}")
check("utilisation sums up the ladder identically from FACILITY to GROUP",
      close(lv["FACILITY"]["existing"]["utilised"], lv["GROUP"]["existing"]["utilised"])
      and close(lv["FACILITY"]["existing"]["sanctioned"], lv["GROUP"]["existing"]["sanctioned"]),
      f"{lv['FACILITY']['existing']} vs {lv['GROUP']['existing']}")


# ============================================ 6. SUMMARY == DETAILED, aggregated

print("== 6. The SUMMARY output's figures are the DETAILED output's, aggregated ==")
s = rollup(f"?groupRef={GROUP_REF}&output=SUMMARY")
check("SUMMARY echoes its output shape", s["output"] == "SUMMARY", str(s.get("output")))
check("DETAILED echoes its output shape", v["output"] == "DETAILED", str(v.get("output")))
check("SUMMARY carries NO node tree (that is the whole difference)", s["tree"] == [], str(len(s["tree"])))
check("DETAILED carries the node tree", len(v["tree"]) == 1)
mismatch = []
for name in LEVELS:
    ls, ld = level(s, name), level(v, name)
    if ls["nodeCount"] != ld["nodeCount"]:
        mismatch.append(f"{name}.nodeCount {ls['nodeCount']} != {ld['nodeCount']}")
    for f in ADDITIVE + ["raroc", "recommendedRate", "hurdleRaroc"]:
        if ls["projected"][f] != ld["projected"][f]:
            mismatch.append(f"{name}.projected.{f} {ls['projected'][f]} != {ld['projected'][f]}")
    for f in ("sanctioned", "utilised", "bookedEad", "bookedRwa", "actualRaroc"):
        if ls["existing"][f] != ld["existing"][f]:
            mismatch.append(f"{name}.existing.{f} {ls['existing'][f]} != {ld['existing'][f]}")
check("every SUMMARY level figure is byte-identical to the DETAILED level figure",
      not mismatch, "; ".join(mismatch[:6]))
check("SUMMARY reports the same population and buckets as DETAILED",
      s["scannedTransactions"] == v["scannedTransactions"]
      and s["rolledTransactions"] == v["rolledTransactions"]
      and s["rolledFacilities"] == v["rolledFacilities"]
      and s["excluded"] == v["excluded"],
      f"{s['scannedTransactions']}/{s['rolledTransactions']} vs {v['scannedTransactions']}/{v['rolledTransactions']}")
st, bad_out = rollup(f"?groupRef={GROUP_REF}&output=WEEKLY", expect=None)
check("an unknown output shape is rejected (400), never silently defaulted", bad_out is not None and st == 400, f"{st}")


# ======================================= 7. every quoted figure equals its source, byte for byte

print("== 7. Quoted figures equal the authoritative source BYTE FOR BYTE ==")
q = tx_a["dealQuoted"]
check("a TRANSACTION node carries the deal's own authoritative aggregate", q is not None)
rating, capital, pricing = risk_a_before["rating"], risk_a_before["capital"], risk_a_before["pricing"]
check("quoted rating == risk-service rating of record (grade / PD / LGD / EAD)",
      q["grade"] == rating["finalGrade"] and q["pd"] == rating["pd"]
      and q["lgd"] == rating["lgd"] and q["ratingEad"] == rating["ead"],
      f"{q['grade']}/{q['pd']}/{q['lgd']}/{q['ratingEad']} vs "
      f"{rating['finalGrade']}/{rating['pd']}/{rating['lgd']}/{rating['ead']}")
check("quoted capital == risk-service CapitalResult of record (RWA / capitalRequired / EAD / class)",
      q["capitalRwa"] == capital["rwa"] and q["capitalRequired"] == capital["capitalRequired"]
      and q["capitalEad"] == capital["ead"] and q["exposureClass"] == capital["exposureClass"],
      f"{q['capitalRwa']}/{q['capitalRequired']} vs {capital['rwa']}/{capital['capitalRequired']}")
check("quoted pricing == risk-service PricingResult of record (rate / RAROC / hurdle / EL / capital charge / EAD)",
      q["recommendedRate"] == pricing["recommendedRate"] and q["raroc"] == pricing["raroc"]
      and q["hurdleRaroc"] == pricing["hurdleRaroc"] and q["expectedLoss"] == pricing["expectedLoss"]
      and q["capitalCharge"] == pricing["capitalCharge"] and q["pricingEad"] == pricing["ead"]
      and q["belowHurdle"] == pricing["belowHurdle"]
      and q["costOfFundsAmount"] == pricing["costOfFundsAmount"]
      and q["opexAmount"] == pricing["opexAmount"],
      f"{q['raroc']}/{q['recommendedRate']} vs {pricing['raroc']}/{pricing['recommendedRate']}")
check("quoted booked figures == this book's exposure row (EAD / RWA / capitalRequired)",
      q["bookedEad"] == exp_a["ead"] and q["bookedRwa"] == exp_a["rwa"]
      and q["bookedCapitalRequired"] == exp_a["capitalRequired"],
      f"{q['bookedEad']}/{q['bookedRwa']} vs {exp_a['ead']}/{exp_a['rwa']}")

# The facility leaves must be risk-service's OWN published rows, not a portfolio re-derivation.
src_by_ref = {f["facilityReference"]: f for f in per_fac_a}
leaf_by_ref = {f["nodeRef"]: f for f in tx_a["children"]}
check("the facility leaves ARE risk-service's published perFacility references",
      set(leaf_by_ref) == set(src_by_ref), f"{sorted(leaf_by_ref)} vs {sorted(src_by_ref)}")
check("...and those references are the proposed facilities origination actually created",
      set(leaf_by_ref) == {fa1["reference"], fa2["reference"]}
      and {f["nodeRef"] for f in tx_b["children"]} == {fb1["reference"]},
      f"{sorted(leaf_by_ref)} vs {sorted([fa1['reference'], fa2['reference']])}")
check("each leaf label names the facility TYPE it was booked as",
      {fa1["facilityType"], fa2["facilityType"]} == {"TERM_LOAN", "CASH_CREDIT"}
      and all(f["label"].startswith(f["nodeRef"]) for f in tx_a["children"]),
      str([f["label"] for f in tx_a["children"]]))
check("group sanctioned equals the three facility nominal amounts (120m + 80m + 100m)",
      close(g["existing"]["sanctioned"], 300_000_000.0),
      str(g["existing"]["sanctioned"]))
drift = []
for ref, leaf in leaf_by_ref.items():
    src = src_by_ref.get(ref, {})
    for lf, sf in (("ead", "ead"), ("rwa", "rwa"), ("expectedLoss", "expectedLoss"),
                   ("capitalCharge", "capitalCharge"), ("raroc", "raroc"),
                   ("recommendedRate", "recommendedRate"), ("hurdleRaroc", "hurdleRaroc"),
                   ("nominalAmount", "nominalAmount")):
        if leaf["projected"][lf] != src.get(sf):
            drift.append(f"{ref}.{lf}: rollup={leaf['projected'][lf]} risk-service={src.get(sf)}")
check("every facility leaf figure is byte-identical to risk-service's perFacility row",
      not drift, "; ".join(drift[:6]))
check("provenance names the owning system + artifact for each quoted figure set",
      {(x["system"], x["artifact"]) for x in tx_a["sources"]} >= {
          ("risk-service", "Rating"), ("risk-service", "CapitalResult"),
          ("risk-service", "PricingResult"), ("portfolio-service", "ExposureRecord")},
      str([(x["system"], x["artifact"]) for x in tx_a["sources"]]))
check("the CapitalResult provenance records the rule-pack code AND version",
      any(x["artifact"] == "CapitalResult" and x["version"] and " v" in x["version"]
          for x in tx_a["sources"]),
      str([x["version"] for x in tx_a["sources"]]))
check("the roll-up header lists limit-service as the utilisation source of record",
      any(x["system"] == "limit-service" for x in v["sources"]),
      str([x["system"] for x in v["sources"]]))
check("the facility leaf's provenance points at risk-service's perFacility detail",
      any(x["artifact"] == "PricingResult.detail.perFacility"
          for x in tx_a["children"][0]["sources"]),
      str([x["artifact"] for x in tx_a["children"][0]["sources"]]))


# ============================== 8. projected AND existing are both present, and differ

print("== 8. Projected and existing sit side by side — and are NOT the same number ==")
for name in LEVELS:
    l = lv[name]
    check(f"{name}: the projected side carries a figure", l["projected"]["ead"] > 0,
          str(l["projected"]["ead"]))
    check(f"{name}: the existing side carries a figure",
          l["existing"]["utilised"] > 0 or (l["existing"]["bookedEad"] or 0) > 0,
          str(l["existing"]))

ge = g["existing"]
check("group sanctioned and utilised are BOTH present and different (a real drawdown)",
      ge["sanctioned"] > 0 and ge["utilised"] > 0 and abs(ge["sanctioned"] - ge["utilised"]) > CENT,
      f"sanctioned={ge['sanctioned']} utilised={ge['utilised']}")
check("the drawn amount reconciles to the utilisation posted on the ledger",
      close(ge["utilised"], drawn), f"{ge['utilised']} vs {drawn}")
check("group utilisation coverage is reported explicitly (covered of total facilities)",
      ge["utilisationFacilities"] == 3 and ge["utilisationCoveredFacilities"] == 3,
      f"{ge['utilisationCoveredFacilities']}/{ge['utilisationFacilities']}")
check("group projected RAROC and tracked actual RAROC are both present",
      g["projected"]["raroc"] is not None and ge["actualRaroc"] is not None,
      f"projected={g['projected']['raroc']} actual={ge['actualRaroc']}")
check("projected and existing RAROC are DIFFERENT numbers (the fixture makes them differ)",
      ge["actualRaroc"] is not None and abs(ge["actualRaroc"] - g["projected"]["raroc"]) > RATIO,
      f"projected={g['projected']['raroc']} actual={ge['actualRaroc']}")
check("the RAROC variance equals actual - projected exactly",
      close(g["variance"]["rarocDelta"], ge["actualRaroc"] - g["projected"]["raroc"], RATIO),
      f"{g['variance']['rarocDelta']} vs {ge['actualRaroc'] - g['projected']['raroc']}")
check("booked EAD and projected EAD are both present, side by side",
      ge["bookedEad"] is not None and g["projected"]["ead"] > 0,
      f"booked={ge['bookedEad']} projected={g['projected']['ead']}")
check("the EAD variance equals booked - projected exactly",
      close(g["variance"]["eadDelta"], ge["bookedEad"] - g["projected"]["ead"]),
      f"{g['variance']['eadDelta']} vs {ge['bookedEad'] - g['projected']['ead']}")
check("utilisation rate is a guarded ratio of the two existing figures",
      close(g["variance"]["utilisationRate"], ge["utilised"] / ge["sanctioned"], RATIO),
      f"{g['variance']['utilisationRate']}")
check("the transaction node reconciles its facility roll-up against the deal's own aggregate",
      "rolledEadDelta" in q and close(q["rolledEadDelta"], tx_a["projected"]["ead"] - pricing["ead"]),
      f"{q.get('rolledEadDelta')} vs {tx_a['projected']['ead'] - pricing['ead']}")

print("== 8b. Rating-band breakdown carries both sides, ladder-ordered ==")
bands = v["gradeBands"]
check("grade bands are ordered on the AAA..D master ladder, not alphabetically",
      [b["grade"] for b in bands] == [gr for gr in LADDER if gr in {b["grade"] for b in bands}],
      str([b["grade"] for b in bands]))
check("every band grade is on the master ladder", all(b["grade"] in LADDER for b in bands),
      str([b["grade"] for b in bands]))
check("the bands account for every rolled transaction",
      sum(b["transactionCount"] for b in bands) == v["rolledTransactions"],
      f"{sum(b['transactionCount'] for b in bands)} vs {v['rolledTransactions']}")
check("band projected EAD reconciles to the group total",
      close(sum(b["projectedEad"] for b in bands), g["projected"]["ead"]),
      f"{sum(b['projectedEad'] for b in bands)} vs {g['projected']['ead']}")
check("bands carry the existing side too (booked EAD + actual RAROC)",
      all("bookedEad" in b and "actualRaroc" in b for b in bands))


# ================================= 9. what could not be placed is LABELLED, never dropped

print("== 9. Unplaceable nodes land in labelled buckets, and the identity reconciles ==")
check("every promised bucket reason is published (count 0 when unused)",
      [b["reason"] for b in v["excluded"]] == BUCKETS, str([b["reason"] for b in v["excluded"]]))
check("every bucket carries a human label, a scope and a level",
      all(b["label"] and b["scope"] and b["level"] for b in v["excluded"]))
check("group-scoped roll-up: nothing was excluded from the ladder",
      v["excludedCount"] == 0 and v["scannedTransactions"] == v["rolledTransactions"] == 2,
      f"excluded={v['excludedCount']} scanned={v['scannedTransactions']} rolled={v['rolledTransactions']}")
check("reconciliation identity holds: scanned == rolled + excluded (ROLLUP scope)",
      v["scannedTransactions"] == v["rolledTransactions"] + v["excludedCount"],
      f"{v['scannedTransactions']} != {v['rolledTransactions']} + {v['excludedCount']}")

vc = rollup(f"?reference={deal_c}")
b = bucket(vc, "NO_PRICING_RESULT")
check("a booked-but-unpriced deal is counted in NO_PRICING_RESULT, not dropped",
      b is not None and b["count"] == 1 and b["amount"] > 0, str(b))
check("...and it is NOT on the ladder (no fabricated RAROC)",
      vc["rolledTransactions"] == 0 and vc["tree"] == []
      and level(vc, "GROUP")["projected"]["ead"] == 0.0,
      f"rolled={vc['rolledTransactions']} ead={level(vc, 'GROUP')['projected']['ead']}")
check("...and the identity still reconciles",
      vc["scannedTransactions"] == vc["rolledTransactions"] + vc["excludedCount"] == 1,
      f"{vc['scannedTransactions']} / {vc['rolledTransactions']} / {vc['excludedCount']}")
check("an empty roll-up is still a well-formed four-level answer (not an error)",
      [l["level"] for l in vc["levels"]] == LEVELS
      and all(l["projected"]["rarocBasis"] == "NO_WEIGHT" for l in vc["levels"]),
      str([l["projected"]["rarocBasis"] for l in vc["levels"]]))
check("an empty roll-up divides by nothing (every ratio is a guarded zero)",
      all(l["projected"]["raroc"] == 0.0 and l["variance"]["utilisationRate"] == 0.0
          and l["variance"]["drawdownRate"] == 0.0 for l in vc["levels"]))

vd = rollup(f"?reference={deal_d}")
b = bucket(vd, "NO_FACILITY_DETAIL")
check("a priced deal with no per-facility breakdown is counted in NO_FACILITY_DETAIL",
      b is not None and b["count"] == 1, str(b))
check("...and contributes nothing to the ladder rather than distorting it",
      vd["rolledTransactions"] == 0 and vd["rolledFacilities"] == 0,
      f"{vd['rolledTransactions']} / {vd['rolledFacilities']}")

vx = rollup("?reference=APP-NO-SUCH-DEAL")
b = bucket(vx, "NO_BOOKED_EXPOSURE")
check("a named deal the book has not booked is a labelled bucket, not a 404",
      b is not None and b["count"] == 1, str(b))
check("...and the response is still a well-formed empty roll-up",
      vx["scannedTransactions"] == 0 and vx["rolledTransactions"] == 0
      and [l["level"] for l in vx["levels"]] == LEVELS,
      str(vx.get("scannedTransactions")))

print("== 9b. Whole-book roll-up sees the unrollable deals and still reconciles ==")
vb = rollup("?output=SUMMARY")
check("whole-book scope has no scope filters echoed",
      vb["groupRef"] is None and vb["counterpartyRef"] is None and vb["reference"] is None)
check("whole-book scope covers at least the four fixture deals",
      vb["scannedTransactions"] >= 4, str(vb["scannedTransactions"]))
check("whole-book: the unpriced and facility-less deals are both counted in their buckets",
      (bucket(vb, "NO_PRICING_RESULT") or {}).get("count", 0) >= 1
      and (bucket(vb, "NO_FACILITY_DETAIL") or {}).get("count", 0) >= 1,
      f"{bucket(vb, 'NO_PRICING_RESULT')} / {bucket(vb, 'NO_FACILITY_DETAIL')}")
check("whole-book: scanned == rolled + excluded (nothing silently vanished)",
      vb["scannedTransactions"] == vb["rolledTransactions"] + vb["excludedCount"],
      f"{vb['scannedTransactions']} != {vb['rolledTransactions']} + {vb['excludedCount']}")
check("whole-book: the fixture group's figures are contained in the book's",
      vb["levels"][0]["projected"]["ead"] >= g["projected"]["ead"] - CENT,
      f"{vb['levels'][0]['projected']['ead']} < {g['projected']['ead']}")


# ================================================== 10. governance: actor gate + audit stamp

print("== 10. Actor-gated and stamped as a deterministic SYSTEM engine event ==")
st, _ = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}")
check("blank X-Actor -> 403 (a named actor is required; no default principal)", st == 403, f"{st}")
st, _ = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor="treasury.user")
check("actor without a report-run role -> 403", st == 403, f"{st}")

st, recent = call("GET", "/portfolio/api/audit")
recent = must(st, recent, "audit list")
events = [e for e in recent if e.get("eventType") == "RAROC_ROLLUP_COMPUTED"]
check("RAROC_ROLLUP_COMPUTED audit stamped", len(events) >= 1, f"count={len(events)}")
check("the roll-up audit actorType is SYSTEM (engine — a deterministic report, never AI)",
      all(e["actorType"] == "SYSTEM" for e in events[:5]),
      str({e["actorType"] for e in events[:5]}))
check("no roll-up event is ever stamped as an AI capability",
      all(e.get("capability") != "ai" and e["actorType"] != "AI" for e in events[:5]),
      str([(e.get("capability"), e["actorType"]) for e in events[:5]]))
check("the audit detail records the REAL requesting actor (never a fabricated principal)",
      any((e.get("detail") or {}).get("actor") == REPORT_ACTOR for e in events),
      str([(e.get("detail") or {}).get("actor") for e in events[:5]]))
check("the audit detail records the reconciliation counts",
      any("rolledTransactions" in (e.get("detail") or {}) for e in events))


# ============================ 11. an unreadable risk-service is a 502, NEVER an empty roll-up

print("== 11. risk-service unreadable -> 502, never a zero roll-up ==")
PID_FILE = "/tmp/helix-risk-service.pid"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR = os.path.join(ROOT, "risk-service", "target", "risk-service.jar")


def risk_health():
    try:
        with urllib.request.urlopen("http://localhost:8084/actuator/health", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def restart_risk():
    """Relaunch risk-service exactly as scripts/run-all.sh does, and rewrite its pid file."""
    env = dict(os.environ)
    env.setdefault("HELIX_DATA_DIR", os.path.join(ROOT, "data"))
    env.setdefault("HELIX_LLM_CONFIG", os.path.join(ROOT, "config", "llm.yml"))
    env["SERVER_PORT"] = "8084"
    with open("/tmp/helix-risk-service.log", "ab") as log:
        p = subprocess.Popen(["java", "-jar", JAR], stdout=log, stderr=log, env=env)
    with open(PID_FILE, "w") as f:
        f.write(str(p.pid))
    for _ in range(120):
        if risk_health():
            return True
        time.sleep(1)
    return False


if os.environ.get("HELIX_E2E_SKIP_OUTAGE") == "1":
    print("  SKIP  risk-service outage section (HELIX_E2E_SKIP_OUTAGE=1)")
elif not (os.path.exists(PID_FILE) and os.path.exists(JAR)):
    print(f"  SKIP  risk-service outage section (no {PID_FILE} / {JAR} — not a run-all.sh stack)")
else:
    with open(PID_FILE) as f:
        pid = int(f.read().strip())
    subprocess.run(["kill", str(pid)], check=False)
    for _ in range(30):
        if not risk_health():
            break
        time.sleep(1)
    check("risk-service is down for the outage probe", not risk_health(), "still healthy")
    st, body = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor=REPORT_ACTOR)
    check("an unreadable risk-service yields 502 BAD_GATEWAY, not 200-with-zeros", st == 502, f"{st} {body}")
    check("...and the 502 body names risk-service so the outage is diagnosable",
          isinstance(body, dict) and "risk-service" in str(body.get("message", "")).lower(),
          str(body)[:200])
    st2, body2 = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}&output=SUMMARY",
                      actor=REPORT_ACTOR)
    check("the SUMMARY shape fails loud too (an empty summary would be the worst lie)",
          st2 == 502, f"{st2}")
    # A scope with NO booked exposure needs no upstream read at all, so it must still answer 200 —
    # this is what separates "empty answer" from "outage".
    st3, body3 = call("GET", "/portfolio/api/raroc-rollup?reference=APP-NO-SUCH-DEAL", actor=REPORT_ACTOR)
    check("a scope that needs no upstream read still answers 200 (empty answer != outage)",
          st3 == 200 and body3["scannedTransactions"] == 0, f"{st3}")
    if not restart_risk():
        print("  ERROR risk-service did not come back up after the outage probe — see "
              "/tmp/helix-risk-service.log. Aborting rather than reporting false results.")
        sys.exit(1)
    check("risk-service restored after the outage probe", risk_health())
    st, v_after = call("GET", f"/portfolio/api/raroc-rollup?groupRef={GROUP_REF}", actor=REPORT_ACTOR)
    v_after = must(st, v_after, "roll-up after restore")
    check("the roll-up reproduces the SAME figures once the source is readable again",
          all(close(level(v_after, n)["projected"][f], lv[n]["projected"][f])
              for n in LEVELS for f in ADDITIVE),
          "figures moved across an outage")


# ==================== 12. CLOSING INVARIANTS: a report must not move a figure

print("== 12. CLOSING INVARIANTS: the authoritative figures are byte-identical after the roll-up ==")
for _ in range(3):
    rollup(f"?groupRef={GROUP_REF}")
    rollup(f"?counterpartyRef={cp_a['reference']}&output=SUMMARY")
    rollup(f"?reference={deal_b}")

for label, ref, before in (("deal A", deal_a, risk_a_before), ("deal B", deal_b, risk_b_before)):
    st, after = call("GET", f"/risk/api/risk/{ref}")
    after = must(st, after, f"risk summary {label} (after)")
    check(f"{label}: rating grade / PD / LGD / EAD byte-identical after the roll-up ran",
          after["rating"]["finalGrade"] == before["rating"]["finalGrade"]
          and after["rating"]["pd"] == before["rating"]["pd"]
          and after["rating"]["lgd"] == before["rating"]["lgd"]
          and after["rating"]["ead"] == before["rating"]["ead"],
          f"{before['rating']['finalGrade']}/{before['rating']['pd']} -> "
          f"{after['rating']['finalGrade']}/{after['rating']['pd']}")
    check(f"{label}: capital RWA / capitalRequired byte-identical after the roll-up ran",
          after["capital"]["rwa"] == before["capital"]["rwa"]
          and after["capital"]["capitalRequired"] == before["capital"]["capitalRequired"],
          f"{before['capital']['rwa']}/{before['capital']['capitalRequired']} -> "
          f"{after['capital']['rwa']}/{after['capital']['capitalRequired']}")
    check(f"{label}: the PricingResult of record is byte-identical after the roll-up ran",
          after["pricing"]["recommendedRate"] == before["pricing"]["recommendedRate"]
          and after["pricing"]["raroc"] == before["pricing"]["raroc"]
          and after["pricing"]["hurdleRaroc"] == before["pricing"]["hurdleRaroc"]
          and after["pricing"]["expectedLoss"] == before["pricing"]["expectedLoss"]
          and after["pricing"]["capitalCharge"] == before["pricing"]["capitalCharge"]
          and after["pricing"]["ead"] == before["pricing"]["ead"]
          and after["pricing"]["belowHurdle"] == before["pricing"]["belowHurdle"],
          f"{before['pricing']['raroc']} -> {after['pricing']['raroc']}")
    check(f"{label}: risk-service's per-facility breakdown is byte-identical too",
          ((after["pricing"].get("detail") or {}).get("perFacility")
           == (before["pricing"].get("detail") or {}).get("perFacility")),
          "perFacility detail moved")

st, exp_a_after = call("GET", f"/portfolio/api/portfolio/exposures/{deal_a}")
exp_a_after = must(st, exp_a_after, "exposure A (after)")
check("the booked exposure row is byte-identical after the roll-up ran",
      exp_a_after["ead"] == exp_a["ead"] and exp_a_after["rwa"] == exp_a["rwa"]
      and exp_a_after["pd"] == exp_a["pd"] and exp_a_after["lgd"] == exp_a["lgd"]
      and exp_a_after["capitalRequired"] == exp_a["capitalRequired"]
      and exp_a_after["finalGrade"] == exp_a["finalGrade"]
      and exp_a_after["groupRef"] == exp_a["groupRef"],
      f"{exp_a['ead']}/{exp_a['rwa']} -> {exp_a_after['ead']}/{exp_a_after['rwa']}")

st, comp_after = call("GET", "/portfolio/api/mis/composition")
comp_after = must(st, comp_after, "composition (after)")
check("the certified MIS composition is byte-identical after the roll-up ran",
      comp_after["totalEad"] == comp_before["totalEad"]
      and comp_after["exposureCount"] == comp_before["exposureCount"]
      and comp_after.get("byGrade") == comp_before.get("byGrade"),
      f"{comp_before['totalEad']} -> {comp_after['totalEad']}")

st, tracking_after = call("GET", f"/portfolio/api/portfolio/exposures/{deal_a}/raroc")
tracking_after = must(st, tracking_after, "raroc tracking (after)")
check("the RAROC tracking register gained no rows from the read-only roll-up",
      len([t for t in tracking_after if t["periodLabel"] == "Q1"]) == 1,
      str([t["periodLabel"] for t in tracking_after]))

v2 = rollup(f"?groupRef={GROUP_REF}")
check("the roll-up itself is deterministic — a re-run reproduces every level total",
      [ (level(v2, n)["projected"], level(v2, n)["existing"]) for n in LEVELS ]
      == [ (lv[n]["projected"], lv[n]["existing"]) for n in LEVELS ],
      "a read-only roll-up moved between two runs")

print(f"\n== RAROC roll-up e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
