#!/usr/bin/env python3
"""
Week U2, lane a: the report-builder rollups by org unit (portfolio reports/ OrgRollupDatasets).

  PIPELINE_BY_ORG / DECISIONS_BY_ORG / TASKS_BY_ORG are NEW datasets beside PIPELINE / DECISIONS / TASKS_SLA: the base
  rows, built by the base's own row code, plus branchCode, orgPlacement, orgPath and orgUnitAtLevel1..9, under the
  base's own scope rule. The org masters and the application list are read strictly (502, never zero rows); money keeps
  the one-currency rule.

Sections:
  0. the suite's org tree (two zones, a region each, branches) and deals: two in zone A, one in zone B, one with no
     branch (its counterparty's home branch IS in zone A — never used), one in a second currency, one at a branch then
     retired; a routed decision and two tasks (one on an application, one on a subject that is not one)
  1. the listing: the existing twelve datasets' keys, labels, fields, scope flags and sources are unchanged (pinned) and
     in their order, and the list grows by exactly the three
  2. rows: every org row equals its base row on every base field, and states its placement (PLACED with the chain,
     NOT_STATED:NO_BRANCH, NOT_STATED:BRANCH_NOT_ACTIVE with the stated code, NOT_APPLICABLE for a non-application task)
  3. runs: SUM(requestedAmount) by orgUnitAtLevel1 equals each zone's deals; a total over two currencies is null
     (MIXED) with a warning; with currency as a dimension each cell states its own (PER_ROW)
  4. scope: an RM reads their own book only (OWN_BOOK, the same rows the base dataset gives them), a reader with
     neither scope is 403, no X-Actor is 400, the Power BI principal reads the rows and is refused a write (403)
  5. outage: a private portfolio-service whose org read is dead: the three org datasets are 502 naming the read, the
     base datasets 200
  6. figures of record unchanged
"""
import datetime
import hashlib
import json
from collections import Counter
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_org_hierarchy as H  # noqa: E402  (fixtures only: its counters are not used)

SUITE = "e2e_org_rollups"
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:9]
PASS, FAIL = 0, 0
BI = "powerbi.reader"
call = H.call
canon = H.canon
msg = H.msg

ORG_FIELDS = ["branchCode", "orgPlacement", "orgPath"] + [f"orgUnitAtLevel{i}" for i in range(1, 10)]
NEW = ["PIPELINE_BY_ORG", "DECISIONS_BY_ORG", "TASKS_BY_ORG"]
BASE_OF = {"PIPELINE_BY_ORG": ("PIPELINE", "applicationReference"),
           "DECISIONS_BY_ORG": ("DECISIONS", "decisionId"),   # a deal can hold several decision rows
           "TASKS_BY_ORG": ("TASKS_SLA", "taskRef")}
# The twelve datasets of the cut, in their order, and the sha256 of their listing entries (canonical JSON of key,
# label, fields, scoped, aggregations, stringOps, numberOps, sources) read from portfolio-service built at the cut.
CUT_KEYS = ["EXPOSURE_BOOK", "RAROC_TRACKING", "RATING_BOOK", "EWS_SIGNALS", "PIPELINE", "TASKS_SLA", "USERS_SLA",
            "COLLATERAL_VALIDITY", "MER", "DECISIONS", "COMPLIANCE_RULE_EVENTS", "AUTO_DECISIONS"]
CUT_LISTING_SHA = "8037c8a33841877faa18775001371b2d6e30e2f14d6e806f4335bdd984da5b74"
ORG_SOURCES = ["config GET /api/masters/ORG_STRUCTURE", "config GET /api/masters/ORG_UNIT"]


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}")
    return bool(cond)


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        print(f"== {SUITE}: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def put(mtype, key, payload):
    st, rec = H.submit(mtype, key, payload)
    rec = must(st, rec, f"submit {mtype}/{key}")
    return must(*H.approve(rec["id"]), f"approve {mtype}/{key}")


def listing_sha(entries):
    return hashlib.sha256(canon(entries).encode()).hexdigest()


# ------------------------------------------------------------------ the suite's org tree
ZA, ZB = f"ZA{SUF}", f"ZB{SUF}"
RA, RB = f"RA{SUF}", f"RB{SUF}"
BA1, BA2, BB1, BX = f"BA1{SUF}", f"BA2{SUF}", f"BB1{SUF}", f"BX{SUF}"
TREE = [(ZA, "ZONE", "HO"), (ZB, "ZONE", "HO"), (RA, "REGION", ZA), (RB, "REGION", ZB),
        (BA1, "BRANCH", RA), (BA2, "BRANCH", RA), (BB1, "BRANCH", RB), (BX, "BRANCH", RA)]
N = [0]


def cp_body(tag, rm, home=None):
    N[0] += 1
    b = {"legalName": f"OrgRollup {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD",
         "registrationNo": f"ORR{tag}{SUF}{N[0]}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
         "sector": f"E2E_ORR_{SUF}", "country": "IN", "listedEntity": True, "regulatedFi": False, "pep": False,
         "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": rm}
    if home:
        b["homeBranchCode"] = home
    return b


def deal(tag, amount, branch=None, home=None, currency="INR", rm="rm.user"):
    cp = must(*call("POST", "/counterparty/api/counterparties", cp_body(tag, rm, home), actor=rm), f"cp {tag}")
    body = H.app_body(cp, amount, branch=branch)
    body["currency"] = currency
    app = must(*call("POST", "/origination/api/applications", body, actor=rm), f"deal {tag}")
    return app["reference"]


def rows(key, actor=BI, base=None):
    path = (f"/portfolio/api/reports/datasets/{key}/rows" if base is None else f"/api/reports/datasets/{key}/rows")
    return call("GET", path, actor=actor, base=base)


def by(lst, field):
    return {r.get(field): r for r in (lst or []) if isinstance(r, dict)}


def run_report(dataset, dims, filters, actor="cro", measure="requestedAmount"):
    return call("POST", "/portfolio/api/reports/run", {
        "title": f"org rollup {SUF}", "dataset": dataset, "dimensions": dims,
        "measures": [{"field": measure, "agg": "SUM", "as": "total"}], "filters": filters}, actor=actor)


def strip_org(r):
    return {f: v for f, v in r.items() if f not in ORG_FIELDS}


def cleanup():
    for code, level, parent in reversed(TREE):
        rec = H.active_record("ORG_UNIT", code)
        if not rec or not (rec.get("payload") or {}).get("active"):
            continue
        st, r = H.submit("ORG_UNIT", code, H.unit(code, level, parent, active=False))
        if st == 200:
            H.approve(r["id"])


def main():
    scratch = tempfile.mkdtemp(prefix="e2e_org_rollups_")
    try:
        run(scratch)
    finally:
        cleanup()
        shutil.rmtree(scratch, ignore_errors=True)
    print(f"\n== {SUITE}: {PASS} passed, {FAIL} failed ==")
    sys.exit(0 if FAIL == 0 else 1)


def run(scratch):
    # ---------------------------------------------------------------- 0
    print("== 0. The suite's org tree, deals, a decision and tasks ==")
    for code, level, parent in TREE:
        put("ORG_UNIT", code, H.unit(code, level, parent))
    rm2 = f"orr.rm2.{SUF}"
    analyst = f"orr.analyst.{SUF}"
    H.seed_actor(rm2, ["RM"])
    H.seed_actor(analyst, ["ANALYST"])
    for svc in ("counterparty", "origination", "risk", "decision", "limit", "workflow", "portfolio"):
        call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")

    a1 = deal("A1", 4.0e7, branch=BA1)
    a2 = deal("A2", 6.0e7, branch=BA2, rm=rm2)
    b1 = deal("B1", 3.0e7, branch=BB1)
    nb = deal("NB", 2.0e7, home=BA1)          # no branch on the deal; the counterparty's home branch is in zone A
    fx = deal("FX", 5.0e6, branch=BA1, currency="AED")
    rx = deal("RX", 1.0e7, branch=BX)
    put("ORG_UNIT", BX, H.unit(BX, "BRANCH", RA, active=False))
    H.rate(a1)
    H.rate(a2)
    before = {r: H.figures_of_record(r) for r in (a1, a2)}
    d1 = str(must(*call("POST", f"/decision/api/decisions/{a1}/route", actor="credit.ops"), f"route {a1}").get("id"))
    d2 = str(must(*call("POST", f"/decision/api/decisions/{a2}/route", actor="credit.ops"), f"route {a2}").get("id"))
    t_app = must(*call("POST", "/workflow/api/tasks", {
        "subjectType": "Application", "subjectRef": a1, "taskType": f"ORG_ROLLUP_{SUF}", "queueKey": "CREDIT_OPS",
        "assignee": "rm.user", "priority": 2, "slaHours": 48, "dedupeKey": f"orr-a-{SUF}"}, actor="credit.ops"),
        "task on an application")
    t_other = must(*call("POST", "/workflow/api/tasks", {
        "subjectType": "Counterparty", "subjectRef": f"NOTANAPP-{SUF}", "taskType": f"ORG_ROLLUP_{SUF}",
        "queueKey": "CREDIT_OPS", "assignee": "rm.user", "priority": 2, "slaHours": 48,
        "dedupeKey": f"orr-o-{SUF}"}, actor="credit.ops"), "task on another subject")
    t_rm2 = must(*call("POST", "/workflow/api/tasks", {
        "subjectType": "Application", "subjectRef": a2, "taskType": f"ORG_ROLLUP_{SUF}", "queueKey": "CREDIT_OPS",
        "assignee": rm2, "priority": 2, "slaHours": 48, "dedupeKey": f"orr-b-{SUF}"}, actor="credit.ops"),
        "task on the second RM's application")
    tref_rm2 = t_rm2.get("taskRef") or t_rm2.get("reference")
    tref_app = t_app.get("taskRef") or t_app.get("reference")
    tref_other = t_other.get("taskRef") or t_other.get("reference")
    refs = [a1, a2, b1, nb, fx, rx]

    # ---------------------------------------------------------------- 1
    print("\n== 1. The listing ==")
    st, listing = call("GET", "/portfolio/api/reports/datasets", actor="cro")
    listing = must(st, listing, "dataset listing")
    keys = [d.get("key") for d in listing]
    old = [d for d in listing if d.get("key") not in NEW]
    check("the existing twelve datasets are listed in the cut's order, and nothing else is new but the three",
          [d.get("key") for d in old] == CUT_KEYS and sorted(set(keys) - set(CUT_KEYS)) == sorted(NEW)
          and len(keys) == len(CUT_KEYS) + 3, keys)
    check("the existing twelve datasets' listing entries (fields, labels, scope flags, sources) are the cut's, byte "
          "for byte", listing_sha(old) == CUT_LISTING_SHA, listing_sha(old))
    ent = {d.get("key"): d for d in listing}
    for k in NEW:
        base, _ = BASE_OF[k]
        bf = [f.get("name") for f in ent[base].get("fields") or []]
        nf = [f.get("name") for f in ent[k].get("fields") or []]
        check(f"{k} sits right after {base}, scoped, its fields the base's then the org dimensions, its sources the "
              f"base's then the org reads",
              keys.index(k) == keys.index(base) + 1 and ent[k].get("scoped") is True and nf == bf + ORG_FIELDS
              and ent[k].get("sources")[:len(ent[base]["sources"])] == ent[base]["sources"]
              and ent[k].get("sources")[-2:] == ORG_SOURCES, {"fields": nf[len(bf):], "sources": ent[k].get("sources")})
        check(f"... and {base} carries no org field", not set(bf) & set(ORG_FIELDS), bf)

    # ---------------------------------------------------------------- 2
    print("\n== 2. Rows ==")
    data, raw = {}, {}
    for k in NEW:
        base, idf = BASE_OF[k]
        for key in (k, base):
            st, b = rows(key)
            raw[key] = must(st, b, f"rows {key}").get("rows") or []
            data[key] = by(raw[key], idf)
    for k in NEW:
        base, _ = BASE_OF[k]
        check(f"{k}: as many rows as {base} (each base row exactly once)", len(raw[k]) == len(raw[base]),
              (len(raw[k]), len(raw[base])))
        check(f"... and, as a multiset, its rows less the org dimensions are {base}'s rows",
              Counter(canon(strip_org(r)) for r in raw[k]) == Counter(canon(r) for r in raw[base]))
    for k in NEW:
        base, idf = BASE_OF[k]
        mine = [d1, d2] if k == "DECISIONS_BY_ORG" else ([tref_app, tref_other, tref_rm2] if k == "TASKS_BY_ORG"
                                                          else refs)
        diffs = []
        for r in mine:
            o, b = data[k].get(r), data[base].get(r)
            if o is None or b is None or {f: v for f, v in o.items() if f not in ORG_FIELDS} != b:
                diffs.append((r, o, b))
        check(f"{k}: each of the suite's rows equals its {base} row on every base field", not diffs, diffs[:2])
        allk = set(data[k]) == set(data[base])
        check(f"{k}: the same row set as {base} (every reference)", allk,
              sorted(set(data[k]) ^ set(data[base]))[:6])

    p = data["PIPELINE_BY_ORG"]

    def org(ref):
        return {f: p.get(ref, {}).get(f) for f in ORG_FIELDS}

    na = {f"orgUnitAtLevel{i}": "NOT_APPLICABLE" for i in range(4, 10)}
    check("a zone A deal is PLACED: branch, region, zone at levels 3, 2, 1, the path from HO down, deeper levels "
          "NOT_APPLICABLE",
          org(a1) == {"branchCode": BA1, "orgPlacement": "PLACED", "orgPath": f"HO / {ZA} / {RA} / {BA1}",
                      "orgUnitAtLevel1": ZA, "orgUnitAtLevel2": RA, "orgUnitAtLevel3": BA1, **na}, org(a1))
    check("a zone B deal is PLACED under zone B",
          org(b1).get("orgUnitAtLevel1") == ZB and org(b1).get("orgPath") == f"HO / {ZB} / {RB} / {BB1}", org(b1))
    ns = {f"orgUnitAtLevel{i}": "NOT_STATED" for i in range(1, 10)}
    check("the deal with no branch is NOT_STATED:NO_BRANCH throughout (its counterparty's home branch is never used)",
          org(nb) == {"branchCode": "NOT_STATED", "orgPlacement": "NOT_STATED:NO_BRANCH", "orgPath": "NOT_STATED",
                      **ns}, org(nb))
    check("the deal at a retired branch is NOT_STATED:BRANCH_NOT_ACTIVE throughout, its branchCode included",
          org(rx) == {"branchCode": "NOT_STATED", "orgPlacement": "NOT_STATED:BRANCH_NOT_ACTIVE", "orgPath": "NOT_STATED",
                      **ns}, org(rx))
    d = data["DECISIONS_BY_ORG"].get(d1, {})
    check("DECISIONS_BY_ORG places the routed decision by its application's branch",
          d.get("orgPlacement") == "PLACED" and d.get("orgUnitAtLevel1") == ZA and d.get("branchCode") == BA1, d)
    t = data["TASKS_BY_ORG"]
    check("TASKS_BY_ORG places a task on an application by the application's branch",
          t.get(tref_app, {}).get("orgUnitAtLevel1") == ZA and t.get(tref_app, {}).get("orgPlacement") == "PLACED",
          t.get(tref_app))
    check("... and a task whose subject is not an application reads NOT_APPLICABLE throughout",
          all(t.get(tref_other, {}).get(f) == "NOT_APPLICABLE" for f in ORG_FIELDS), t.get(tref_other))

    # ---------------------------------------------------------------- 3
    print("\n== 3. Runs ==")
    inr = [{"field": "applicationReference", "op": "IN", "value": [a1, a2, b1, nb, rx]}]
    st, r = run_report("PIPELINE_BY_ORG", ["orgUnitAtLevel1"], inr)
    cells = {row[0]: row[-1] for row in (r or {}).get("rows") or []} if st == 200 else {}
    check("SUM(requestedAmount) by orgUnitAtLevel1: zone A is its two deals, zone B its one, the unplaced two under "
          "NOT_STATED",
          st == 200 and cells == {ZA: 1.0e8, ZB: 3.0e7, "NOT_STATED": 3.0e7}, (st, cells, msg(r)[:300]))
    check("... in one currency: the total states INR", st == 200 and r.get("currencies") == {"total": "INR"},
          (r or {}).get("currencies"))
    st, r = run_report("PIPELINE_BY_ORG", [], [{"field": "applicationReference", "op": "IN", "value": [a1, fx]}])
    cell = ((r or {}).get("rows") or [[None]])[0] if st == 200 else None
    check("a total over INR and AED is null, never added", st == 200 and cell is not None and cell[-1] is None, r)
    check("... the result says MIXED and warns", st == 200 and "MIXED" in str(r.get("currencies"))
          and any("currenc" in w.lower() for w in (r.get("warnings") or [])), r)
    st, r = run_report("PIPELINE_BY_ORG", ["orgUnitAtLevel1", "currency"],
                       [{"field": "applicationReference", "op": "IN", "value": [a1, a2, fx]}])
    cells = {(row[0], row[1]): row[-1] for row in (r or {}).get("rows") or []} if st == 200 else {}
    check("with currency as a dimension each zone cell states its own currency's total (PER_ROW)",
          st == 200 and cells == {(ZA, "INR"): 1.0e8, (ZA, "AED"): 5.0e6} and "PER_ROW" in str(r.get("currencies")),
          (st, cells, (r or {}).get("currencies")))
    st, r = run_report("PIPELINE_BY_ORG", ["branchCode"],
                       [{"field": "applicationReference", "op": "IN", "value": [rx, nb]}])
    cells = {row[0]: row[-1] for row in (r or {}).get("rows") or []} if st == 200 else {}
    check("grouped by branchCode, the retired-branch and no-branch deals are ONE NOT_STATED cell",
          st == 200 and cells == {"NOT_STATED": 3.0e7}, (st, cells, msg(r)[:300]))
    st, r = run_report("DECISIONS_BY_ORG", ["orgUnitAtLevel1"],
                       [{"field": "applicationReference", "op": "IN", "value": [a1, a2]}], measure="amount")
    cells = {row[0]: row[-1] for row in (r or {}).get("rows") or []} if st == 200 else {}
    check("DECISIONS_BY_ORG SUM(amount) by orgUnitAtLevel1: zone A is the two routed decisions, 4e7 + 6e7, in INR",
          st == 200 and cells == {ZA: 1.0e8} and r.get("currencies") == {"total": "INR"},
          (st, cells, (r or {}).get("currencies"), msg(r)[:300]))

    # ---------------------------------------------------------------- 4
    print("\n== 4. Scope ==")
    for k in NEW:
        base, idf = BASE_OF[k]
        st, own = rows(k, actor=rm2)
        st_b, own_b = rows(base, actor=rm2)
        got = {x.get(idf) for x in (own or {}).get("rows") or []} if st == 200 else None
        got_b = {x.get(idf) for x in (own_b or {}).get("rows") or []} if st_b == 200 else None
        theirs = {"PIPELINE_BY_ORG": a2, "DECISIONS_BY_ORG": d2, "TASKS_BY_ORG": tref_rm2}[k]
        others = {"PIPELINE_BY_ORG": a1, "DECISIONS_BY_ORG": d1, "TASKS_BY_ORG": tref_app}[k]
        check(f"an RM reads {k} OWN_BOOK: the same references as {base} gives them, their own row in, another RM's out",
              st == 200 and own.get("scope") == "OWN_BOOK" and got == got_b and theirs in got and others not in got,
              (st, (own or {}).get("scope"), theirs in (got or set()), others in (got or set())))
    st, own = rows("PIPELINE_BY_ORG", actor=rm2)
    got = {x.get("applicationReference") for x in (own or {}).get("rows") or []}
    check("... their own deal, not another RM's in the same zone", a2 in got and a1 not in got and b1 not in got,
          sorted(x for x in got if x)[:8])
    st, b = rows("PIPELINE_BY_ORG", actor=analyst)
    check("a reader holding neither report scope is 403", st == 403, (st, msg(b)[:200]))
    st, b = rows("PIPELINE_BY_ORG", actor=None)
    check("a rows read with no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    st, b = rows("DECISIONS_BY_ORG", actor=BI)
    check("the Power BI principal reads the org rows (bank-wide)", st == 200 and b.get("scope") != "OWN_BOOK",
          (st, (b or {}).get("scope")))
    st, b = call("POST", "/workflow/api/tasks", {"subjectRef": a1}, actor=BI)
    check("... and is refused a write (403 READ_ONLY_PRINCIPAL)", st == 403 and "READ_ONLY_PRINCIPAL" in msg(b),
          (st, msg(b)[:200]))

    # ---------------------------------------------------------------- 5
    print("\n== 5. Outage: a private portfolio-service whose org read is dead ==")
    priv = H.Private("portfolio-service", os.path.join(scratch, "pf"), scratch)
    os.makedirs(priv.datadir, exist_ok=True)
    shared = ["--helix.config-service.base-url=http://127.0.0.1:8081",
              "--helix.counterparty-service.base-url=http://127.0.0.1:8082",
              "--helix.origination-service.base-url=http://127.0.0.1:8083",
              "--helix.risk-service.base-url=http://127.0.0.1:8084",
              "--helix.decision-service.base-url=http://127.0.0.1:8085",
              "--helix.limit-service.base-url=http://127.0.0.1:8088",
              "--helix.workflow-service.base-url=http://127.0.0.1:8089",
              f"--helix.org-units.base-url=http://127.0.0.1:{priv.dead}"]
    try:
        up = priv.boot("org-dead", extra=shared)
        check("the private portfolio-service boots with its org read pointed at a dead port", up, priv.log)
        if up:
            for k in NEW:
                st, b = rows(k, base=priv.base())
                check(f"{k} on the outage boot is 502 naming the config read, never zero rows",
                      st == 502 and k in msg(b) and "could not be read from config-service" in msg(b)
                      and "ORG_UNITS_UNAVAILABLE" not in msg(b), (st, msg(b)[:300]))
                base, _ = BASE_OF[k]
                st, b = rows(base, base=priv.base())
                check(f"... while {base} reads 200 there", st == 200 and isinstance((b or {}).get("rows"), list),
                      (st, msg(b)[:200]))
            st, b = call("POST", "/api/reports/run", {"title": "x", "dataset": "PIPELINE_BY_ORG",
                                                      "dimensions": ["orgUnitAtLevel1"],
                                                      "measures": [{"field": "requestedAmount", "agg": "SUM",
                                                                    "as": "t"}]}, actor="cro", base=priv.base())
            check("... and a run over PIPELINE_BY_ORG is 502 too", st == 502, (st, msg(b)[:200]))
    finally:
        priv.stop()

    # ---------------------------------------------------------------- 6
    print("\n== 6. Figures of record ==")
    for ref in (a1, a2):
        check(f"{ref}: rating, pricing and capital are byte-identical after every read and run",
              H.figures_of_record(ref) == before[ref])


if __name__ == "__main__":
    main()
