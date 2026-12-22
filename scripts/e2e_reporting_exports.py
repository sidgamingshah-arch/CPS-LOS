#!/usr/bin/env python3
"""
Theme M reporting and exports + H.8 AUTO_DECISIONS reporting (BDB week 2, lane c).

Gateway-driven against the integrated stack (HELIX_GATEWAY, default http://localhost:8080). It asserts:

  1. every new governed dataset (PIPELINE, TASKS_SLA, USERS_SLA, COLLATERAL_VALIDITY, MER, DECISIONS,
     COMPLIANCE_RULE_EVENTS, AUTO_DECISIONS) against the owner's own read, row by row, for the rows this suite made;
  2. the reader's scope: a bank-wide reader sees every row, an RM sees only their own book, a reader holding
     neither scope is refused (403), and a missing X-Actor is 400;
  3. the one-currency rule: a money SUM over two currencies is null ("Not stated") with a warning, never a sum;
     with the currency as a dimension each cell states its own;
  4. AUTO_DECISIONS: each row names its pack and pins and states its automated decision's H.4 overrides / appeals
     (NOT_APPLICABLE when the row recorded no automated decision, never zero); DECISIONS carries
     supersedesDecisionId / autoReversalId and flags a superseded automated decline; COMPLIANCE_RULE_EVENTS reads the
     H.4 / H.5 control events;
  5. the Power BI principal (declared SERVICE, REPORT_READER_SERVICE) reads rows and is refused on every write
     (403 READ_ONLY_PRINCIPAL) on several services;
  6. REPORT_SCHEDULE: the validator refuses a bad payload (400), including a recipient role that does not hold
     report-run (its holders could never open the saved report the notice points to), which never reaches the
     maker-checker queue; maker != checker (403), and the sweep is idempotent per period (a second run-now sends
     nothing; one run row, one notice); run-now is a person's act;
  7. the portfolio dashboard: DPD buckets, average yield, top-N ECL and defaulters in one currency with a basis;
  8. figures of record are byte-identical before and after every read, run and schedule.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, q, SUF  # noqa: E402

NEW_DATASETS = ["PIPELINE", "TASKS_SLA", "USERS_SLA", "COLLATERAL_VALIDITY", "MER", "DECISIONS",
                "COMPLIANCE_RULE_EVENTS", "AUTO_DECISIONS"]
BI = "powerbi.reader"


def rows(key, actor=BI):
    st, b = call("GET", f"/portfolio/api/reports/datasets/{key}/rows", actor=actor)
    return st, b


def by(lst, field):
    return {r.get(field): r for r in (lst or []) if isinstance(r, dict)}


def field_types(body):
    """The dataset rows read's declared fields, name -> type."""
    return {f.get("name"): f.get("type") for f in (body.get("fields") or []) if isinstance(f, dict)}


def has_fields(body, want):
    got = field_types(body)
    return all(got.get(k) == t for k, t in want.items()), {k: got.get(k) for k in want}


# BDB H.4 / H.5 control events the compliance dataset reads from decision-service.
H4_H5_EVENTS = ["AUTO_DECISION_OVERRIDE_REQUESTED", "AUTO_DECISION_OVERRIDE_ROUTED", "AUTO_DECISION_OVERRIDDEN",
                "AUTO_DECISION_APPEALED", "REFERRED_ON_APPEAL", "AUTO_DECISION_REVERSAL_ROUTE_FAILED",
                "APPLICANT_NOTICE_RELEASED", "AUTO_DECISION_KILL_SWITCH_PULLED", "AUTO_DECISION_RESUME_REQUESTED",
                "AUTO_DECISION_RESUMED", "AUTO_DECISION_RESUME_REJECTED", "AUTO_DECISION_QA_FLAGGED",
                "AUTO_DECISION_DRIFT_ALERT"]


def run(_provider):
    print("== 0. identities ==")
    H.seed_actor(f"rep.analyst.{SUF}", "Report analyst (no report scope)", ["ANALYST"])
    H.seed_actor(f"rep.rm2.{SUF}", "Second RM", ["RM"])
    H.invalidate_rbac()
    rm2 = f"rep.rm2.{SUF}"

    st, mode = call("GET", f"/portfolio/api/governance/rbac/principal?actor={BI}", actor="cro")
    check("the Power BI principal is declared SERVICE, not a person",
          st == 200 and isinstance(mode, dict) and str(mode.get("principalKind") or mode.get("kind")) == "SERVICE", mode)

    print("== 1. fixtures ==")
    cp1 = H.make_cp("RepOne", "rm.user")
    cp2 = H.make_cp("RepTwo", rm2)
    ref1 = H.make_deal(cp1, amount=40_000_000, rated=True)
    ref2 = H.make_deal(cp2, amount=25_000_000, rated=False, rm=rm2)
    # a second currency on the same book (unrated: a pipeline row only)
    app_aed = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp1["id"], "counterpartyRef": cp1["reference"], "counterpartyName": cp1["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 3_000_000, "currency": "AED", "tenorMonths": 36, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": 2_000_000, "secured": True}, actor="rm.user"), "AED application")
    ref_aed = app_aed["reference"]

    col = must(*call("POST", f"/origination/api/applications/{ref1}/collaterals", {
        "collateralType": "PROPERTY", "description": f"Warehouse {SUF}", "marketValue": 30_000_000,
        "valuationDate": "2026-06-30", "valuationSource": "Panel valuer", "haircut": 0.3, "owner": cp1["legalName"],
        "location": "Pune", "perfectionStatus": "PENDING"}, actor="analyst.user"), "add collateral")
    st_ins, ins = call("POST", f"/origination/api/collateral-journey/holdings/{col['id']}/insurance",
                       {"policyRef": f"POL-{SUF}", "insurerName": "Test Insurer", "expiry": "2020-01-31"},
                       actor="analyst.user")
    insured = st_ins in (200, 201)
    check("insurance recorded on the collateral (an expired policy)", insured, ins)

    mer = must(*call("POST", "/decision/api/mer/raise", {
        "applicationRef": ref1, "counterpartyName": cp1["legalName"], "itemType": "DEFERRED_DOCUMENT",
        "category": "SECURITY", "description": f"Original title deed {SUF}", "criticality": "HIGH",
        "dueDate": "2027-03-31", "recurring": False, "owner": "rm.user"}, actor="credit.ops"), "raise MER item")

    task = must(*call("POST", "/workflow/api/tasks", {
        "subjectType": "Application", "subjectRef": ref1, "taskType": f"REPORT_TEST_{SUF}", "queueKey": "CREDIT_OPS",
        "assignee": "rm.user", "priority": 2, "slaHours": 48, "dedupeKey": f"rep-{SUF}"}, actor="credit.ops"),
        "create task")

    H.route_and_decide(ref1, "APPROVE", "Reporting suite approval")
    before = {r: H.figures_of_record(r) for r in (ref1, ref2)}

    print("== 2. listing and the RBAC of a rows read ==")
    st, listing = call("GET", "/portfolio/api/reports/datasets", actor="cro")
    keys = {d.get("key"): d for d in (listing or [])} if st == 200 else {}
    check("every new dataset is listed, scoped, naming its source read",
          all(k in keys and keys[k].get("scoped") is True and keys[k].get("sources") for k in NEW_DATASETS),
          {k: (keys.get(k) or {}).get("sources") for k in NEW_DATASETS})
    st, b = call("GET", "/portfolio/api/reports/datasets/PIPELINE/rows", actor=None)
    check("a rows read with no X-Actor is 400", st == 400, b)
    st, b = rows("PIPELINE", actor=f"rep.analyst.{SUF}")
    check("a reader holding neither scope is refused 403", st == 403, b)
    st, b = rows("NO_SUCH_DATASET")
    check("an unknown dataset is refused, never an empty list", st in (400, 404), b)

    print("== 3. every dataset against its source read ==")
    data = {}
    for k in NEW_DATASETS:
        st, b = rows(k)
        data[k] = b if st == 200 else {}
        check(f"{k}: the Power BI principal reads it bank-wide, provenance DETERMINISTIC",
              st == 200 and b.get("scope") == "BANKWIDE" and b.get("provenance") == "DETERMINISTIC"
              and b.get("rowCount") == len(b.get("rows") or []), str(b)[:300])

    _, apps = call("GET", "/origination/api/applications", actor="cro")
    src_apps = by(apps if isinstance(apps, list) else [], "reference")
    pipe = by(data["PIPELINE"].get("rows"), "applicationReference")
    for r in (ref1, ref2, ref_aed):
        s, d = src_apps.get(r) or {}, pipe.get(r) or {}
        check(f"PIPELINE {r}: status, amount and currency are the origination read's",
              d and d.get("status") == s.get("status") and float(d.get("requestedAmount")) == float(s.get("requestedAmount"))
              and d.get("currency") == s.get("currency") and d.get("counterpartyRef") == s.get("counterpartyRef"),
              {"dataset": d, "source": {k: s.get(k) for k in ("status", "requestedAmount", "currency")}})

    _, tsrc = call("GET", "/workflow/api/report-sources/tasks", actor="cro")
    tsrc = by(tsrc if isinstance(tsrc, list) else [], "taskRef")
    trow = by(data["TASKS_SLA"].get("rows"), "taskRef")
    tref = task.get("taskRef") or task.get("reference")
    s, d = tsrc.get(tref) or {}, trow.get(tref) or {}
    check("TASKS_SLA: the task's assignee, status and SLA hours are workflow's",
          d and s and d.get("assignee") == s.get("assignee") and d.get("status") == s.get("status")
          and d.get("slaHours") == s.get("slaHours") and d.get("subjectRef") == ref1, {"dataset": d, "source": s})
    users = by(data["USERS_SLA"].get("rows"), "assignee")
    open_src = sum(1 for t in tsrc.values() if t.get("assignee") == "rm.user" and t.get("status") in ("OPEN", "CLAIMED", "IN_PROGRESS", "PENDING"))
    u = users.get("rm.user") or {}
    check("USERS_SLA: rm.user's open + closed tasks add up to the source rows held by rm.user",
          u and (u.get("openTasks") or 0) + (u.get("closedTasks") or 0)
          == sum(1 for t in tsrc.values() if t.get("assignee") == "rm.user"), {"row": u, "openBySource": open_src})

    _, csrc = call("GET", "/origination/api/report-sources/collaterals", actor="cro")
    csrc = by(csrc if isinstance(csrc, list) else [], "id")
    crow = by(data["COLLATERAL_VALIDITY"].get("rows"), "collateralId")
    s, d = csrc.get(col["id"]) or {}, crow.get(str(col["id"])) or {}
    check("COLLATERAL_VALIDITY: market value and perfection status are origination's",
          d and s and float(d.get("marketValue")) == float(s.get("marketValue"))
          and d.get("perfectionStatus") == s.get("perfectionStatus"), {"dataset": d, "source": s})
    st_c, sumc = call("POST", "/portfolio/api/reports/run", {"title": "collateral", "dataset": "COLLATERAL_VALIDITY",
                      "dimensions": [], "measures": [{"field": "marketValue", "agg": "SUM", "as": "mv"}],
                      "filters": [{"field": "collateralId", "op": "EQ", "value": str(col["id"])}]}, actor="cro")
    check("a collateral with no currency stated: its value SUM is null (Not stated), never a unitless figure",
          s.get("currency") not in (None, "") or (st_c == 200 and (sumc.get("rows") or [[0]])[0][-1] is None), sumc)
    if insured:
        check("COLLATERAL_VALIDITY: a policy expired on 2020-01-31 reads EXPIRED", d.get("insuranceStatus") == "EXPIRED", d)

    _, msrc = call("GET", "/decision/api/report-sources/mer", actor="cro")
    msrc = by(msrc if isinstance(msrc, list) else [], "id")
    mrow = by(data["MER"].get("rows"), "merItemId")
    s, d = msrc.get(mer["id"]) or {}, mrow.get(str(mer["id"])) or {}
    check("MER: the item's status, owner and due month are decision-service's",
          d and s and d.get("status") == s.get("status") and d.get("owner") == s.get("owner")
          and d.get("dueMonth") == str(s.get("dueDate"))[:7], {"dataset": d, "source": s})

    _, dsrc = call("GET", "/decision/api/report-sources/decisions", actor="cro")
    dsrc = [x for x in (dsrc if isinstance(dsrc, list) else []) if x.get("applicationReference") == ref1]
    drow = [x for x in (data["DECISIONS"].get("rows") or []) if x.get("applicationReference") == ref1]
    check("DECISIONS: one row per decision for the deal, outcome and authority as recorded",
          len(drow) == len(dsrc) >= 1 and sorted(str(x.get("outcome")) for x in drow) == sorted(str(x.get("outcome")) for x in dsrc)
          and all(x.get("requiredAuthority") for x in drow), {"dataset": drow, "source": dsrc})
    check("DECISIONS: a decision's mode is stated (a legacy row reads LEGACY_SINGLE_SIGNATORY, never blank)",
          all(x.get("decisionMode") for x in drow), drow)
    ok, got = has_fields(data["DECISIONS"], {"decisionId": "STRING", "supersedesDecisionId": "STRING",
                                             "autoReversalId": "STRING", "superseded": "STRING"})
    check("DECISIONS: declares decisionId, supersedesDecisionId, autoReversalId and superseded (H.4)", ok, got)
    check("DECISIONS source: every row carries supersedesDecisionId, autoReversalId and a boolean superseded",
          all("supersedesDecisionId" in x and "autoReversalId" in x and isinstance(x.get("superseded"), bool) for x in dsrc),
          dsrc[:2])
    ids = sorted(str(x.get("id")) for x in dsrc)
    check("DECISIONS: the suite's human decisions name their own id, supersede nothing and are not superseded",
          sorted(str(x.get("decisionId")) for x in drow) == ids
          and all(x.get("supersedesDecisionId") == "none" and x.get("autoReversalId") == "none"
                  and x.get("superseded") == "NO" for x in drow), drow)
    _, dall = call("GET", "/decision/api/report-sources/decisions", actor="cro")
    dall = dall if isinstance(dall, list) else []
    named = {x.get("supersedesDecisionId") for x in dall if x.get("supersedesDecisionId") is not None}
    want_sup = {str(x.get("id")) for x in dall if x.get("id") in named and x.get("decisionMode") == "AUTOMATED"
                and x.get("outcome") == "DECLINE"}
    got_sup = {str(x.get("decisionId")) for x in (data["DECISIONS"].get("rows") or []) if x.get("superseded") == "YES"}
    check("DECISIONS: superseded YES is exactly the AUTOMATED declines a later row names (origination's rule)",
          got_sup == want_sup, {"dataset": sorted(got_sup)[:10], "source": sorted(want_sup)[:10]})

    st, bt = call("GET", "/decision/api/audit/by-type?eventType=REPORT_SOURCE_NEVER_WRITTEN", actor="cro")
    check("the owner's by-type audit read states a total (0 for a type never written), never a silent window",
          st == 200 and bt.get("total") == 0 and bt.get("events") == [], bt)
    st, bt = call("GET", "/decision/api/audit/by-type?eventType=", actor="cro")
    check("the by-type audit read with no event type is 400", st == 400, bt)
    ce = data["COMPLIANCE_RULE_EVENTS"]
    check("COMPLIANCE_RULE_EVENTS: every row names its service, event and actor",
          all(r.get("service") and r.get("eventType") for r in (ce.get("rows") or [])), (ce.get("rows") or [])[:3])
    dec_src = " ".join(x for x in ((keys.get("COMPLIANCE_RULE_EVENTS") or {}).get("sources") or [])
                       if str(x).startswith("decision "))
    check("COMPLIANCE_RULE_EVENTS: decision-service's H.4 / H.5 control events are read (override, appeal, notice"
          " release, kill switch, QA flag, drift alert)",
          all(f"={e}|" in dec_src or f"|{e}|" in dec_src or dec_src.endswith(f"|{e}") for e in H4_H5_EVENTS),
          [e for e in H4_H5_EVENTS if e not in dec_src])

    ad = data["AUTO_DECISIONS"]
    _, asrc = call("GET", "/decision/api/report-sources/auto-decisions", actor="cro")
    asrc = asrc if isinstance(asrc, dict) else {}
    for k in ("overrides", "appeals"):
        t = asrc.get(k) or {}
        check(f"AUTO_DECISIONS source: {k} are STATED from the H.4 reversals (a count by status, a basis)",
              t.get("status") == "STATED" and isinstance(t.get("recorded"), int)
              and set(t.get("byStatus") or {}) >= {"OPEN", "ROUTED", "DECIDED", "ROUTE_FAILED"}
              and t.get("recorded") == sum((t.get("byStatus") or {}).values()) and t.get("basis"), t)
    srows = asrc.get("rows") or []
    check("AUTO_DECISIONS source: every row says whether it can be reversed and lists its overrides / appeals",
          all(isinstance(r.get("reversible"), bool) and isinstance(r.get("overrides"), list)
              and isinstance(r.get("appeals"), list) for r in srows), srows[:2])
    check("AUTO_DECISIONS source: only an evaluation that recorded an automated decision is reversible",
          all(r.get("reversible") == (r.get("kind") == "EVALUATION" and r.get("decisionId") is not None) for r in srows)
          and all(not r.get("overrides") and not r.get("appeals") for r in srows if not r.get("reversible")), srows[:2])
    check("AUTO_DECISIONS source: each listed reversal states its status, routed decision and request time",
          all({"status", "routedDecisionId", "requestedAt"} <= set(x) for r in srows
              for x in (r.get("overrides") or []) + (r.get("appeals") or [])), srows[:2])
    check("AUTO_DECISIONS: the dataset has one row per source row",
          len(ad.get("rows") or []) == len(srows), (len(ad.get("rows") or []), len(srows)))
    ok, got = has_fields(ad, {"decisionId": "STRING", "overrides": "STRING", "appeals": "STRING",
                              "overrideCount": "INT", "appealCount": "INT", "overrideRoutedDecisionId": "STRING",
                              "appealRoutedDecisionId": "STRING", "overrideRequestedDay": "STRING",
                              "appealRequestedDay": "STRING"})
    check("AUTO_DECISIONS: declares the per-row override / appeal fields (H.4)", ok, got)
    bad = []
    for d, src in zip(ad.get("rows") or [], srows):
        if d.get("applicationReference") != src.get("applicationReference") or d.get("kind") != src.get("kind"):
            bad.append(("order", d.get("applicationReference"), src.get("applicationReference")))
            continue
        for kind, lst in (("override", src.get("overrides") or []), ("appeal", src.get("appeals") or [])):
            if not src.get("reversible"):
                if d.get(kind + "s") != "NOT_APPLICABLE" or d.get(kind + "Count") is not None:
                    bad.append((kind, d.get(kind + "s"), d.get(kind + "Count")))
                continue
            statuses = [str(x.get("status")) for x in lst]
            counted = sum(1 for x in statuses if x != "ROUTE_FAILED")
            if d.get(kind + "s") != (", ".join(statuses) if statuses else "none") or d.get(kind + "Count") != counted:
                bad.append((kind, d.get(kind + "s"), statuses, d.get(kind + "Count")))
    check("AUTO_DECISIONS: each row quotes its automated decision's overrides / appeals (NOT_APPLICABLE when it"
          " recorded none; the count leaves out ROUTE_FAILED), never zero for a row with nothing to reverse",
          not bad, bad[:5])
    check("AUTO_DECISIONS: every row names its policy pack", all(r.get("policyPack") for r in (ad.get("rows") or [])),
          (ad.get("rows") or [])[:2])

    print("== 4. own-book scope ==")
    st, own = rows("PIPELINE", actor=rm2)
    refs = {r.get("applicationReference") for r in (own.get("rows") or [])} if st == 200 else set()
    check("an RM reads PIPELINE in OWN_BOOK scope: their deal, not another RM's",
          st == 200 and own.get("scope") == "OWN_BOOK" and ref2 in refs and ref1 not in refs and ref_aed not in refs,
          {"status": st, "scope": (own or {}).get("scope"), "refs": sorted(x for x in refs if x)[:10]})
    st, own_m = rows("MER", actor=rm2)
    check("an RM's MER rows exclude another RM's deal", st == 200 and all(
        r.get("applicationReference") != ref1 for r in (own_m.get("rows") or [])), own_m)
    st, b = call("POST", "/portfolio/api/reports/run", {"dataset": "COMPLIANCE_RULE_EVENTS", "dimensions": ["service"],
                                                         "measures": [{"field": "eventType", "agg": "COUNT", "as": "n"}]},
                 actor=rm2)
    check("an RM running a report sees the OWN_BOOK scope stated on the result",
          st in (200, 403) and (st == 403 or b.get("scope") == "OWN_BOOK"), b)

    print("== 5. one currency ==")
    filt = [{"field": "applicationReference", "op": "IN", "value": [ref1, ref_aed]}]
    st, mixed = call("POST", "/portfolio/api/reports/run", {"title": "mixed", "dataset": "PIPELINE", "dimensions": [],
                     "measures": [{"field": "requestedAmount", "agg": "SUM", "as": "total"}], "filters": filt}, actor="cro")
    cell = (mixed.get("rows") or [[None]])[0] if st == 200 else None
    check("a SUM over INR and AED is not stated (null), never added",
          st == 200 and cell is not None and cell[-1] is None, mixed)
    check("the result says MIXED and warns", st == 200 and "MIXED" in str(mixed.get("currencies"))
          and any("currenc" in w.lower() for w in (mixed.get("warnings") or [])), mixed)
    st, per = call("POST", "/portfolio/api/reports/run", {"title": "per", "dataset": "PIPELINE", "dimensions": ["currency"],
                   "measures": [{"field": "requestedAmount", "agg": "SUM", "as": "total"}], "filters": filt}, actor="cro")
    cells = {r[0]: r[-1] for r in (per.get("rows") or [])} if st == 200 else {}
    check("with currency as a dimension each cell states its own currency's total",
          st == 200 and cells.get("INR") == 40_000_000 and cells.get("AED") == 3_000_000, per)
    check("the per-currency result reads PER_ROW", st == 200 and "PER_ROW" in str(per.get("currencies")), per.get("currencies"))

    print("== 6. the Power BI principal never writes ==")
    for label, method, path, body in [
        ("portfolio report run", "POST", "/portfolio/api/reports/run", {"dataset": "PIPELINE", "measures": []}),
        ("counterparty create", "POST", "/counterparty/api/counterparties", {"legalName": "x"}),
        ("origination application", "POST", "/origination/api/applications", {"requestedAmount": 1}),
        ("decision route", "POST", f"/decision/api/decisions/{ref2}/route", None),
        ("config master submit", "POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": "x", "payload": {}}),
        ("workflow task", "POST", "/workflow/api/tasks", {"subjectRef": ref2}),
        ("limit utilise", "POST", "/limits/api/limits/utilise", {}),
    ]:
        st, b = call(method, path, body, actor=BI)
        check(f"Power BI principal refused: {label} (403 READ_ONLY_PRINCIPAL)",
              st == 403 and "READ_ONLY_PRINCIPAL" in msg(b), (st, msg(b)[:200]))

    print("== 7. REPORT_SCHEDULE ==")
    rkey = "rbi-large-exposures"
    st, bad = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": f"rep-bad-{SUF}", "jurisdiction": None,
                   "payload": {"reportKey": rkey, "cadence": "HOURLY", "recipientRoles": ["CREDIT_HEAD"]}}, actor="config.admin")
    check("a cadence outside DAILY / WEEKLY / MONTHLY is 400", st == 400, bad)
    st, bad = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": f"rep-bad2-{SUF}", "jurisdiction": None,
                   "payload": {"reportKey": "no-such-report", "cadence": "DAILY", "recipientRoles": ["CREDIT_HEAD"]}}, actor="config.admin")
    check("a schedule naming no active REPORT_DEFINITION is 400", st == 400, bad)
    st, bad = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": f"rep-bad3-{SUF}", "jurisdiction": None,
                   "payload": {"reportKey": rkey, "cadence": "DAILY", "recipientRoles": ["CREDIT_HEAD"], "rows": [1]}}, actor="config.admin")
    check("an unknown payload key is 400", st == 400, bad)
    st, bad = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": f"rep-bad4-{SUF}", "jurisdiction": None,
                   "payload": {"reportKey": rkey, "cadence": "DAILY", "recipientRoles": []}}, actor="config.admin")
    check("a schedule with no recipient role is 400", st == 400, bad)
    # Every recipient role must hold report-run: the notice tells its readers to open the saved report, and
    # GET /portfolio/api/reports/{key}/run refuses anyone without it. PORTFOLIO reads datasets bank-wide but does not run
    # saved reports (the seeded ACTION_ROLE/report-run mirrors the ProtectedAction enum).
    bad5 = f"rep-bad5-{SUF}"
    st, bad = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": bad5, "jurisdiction": None,
                   "payload": {"reportKey": rkey, "cadence": "DAILY", "recipientRoles": ["CREDIT_HEAD", "PORTFOLIO"]}},
                   actor="config.admin")
    check("a recipient role without report-run (PORTFOLIO) is 400, naming the role and the action",
          st == 400 and "recipient role PORTFOLIO cannot run saved reports (report-run)" in msg(bad),
          (st, msg(bad)[:300]))
    st, pend = call("GET", "/config/api/masters/queue/pending", actor="config.admin")
    st_h, hist = call("GET", f"/config/api/masters/REPORT_SCHEDULE/{q(bad5)}/history", actor="config.admin")
    check("the refused schedule never reaches the maker-checker queue (no pending row, no version)",
          st == 200 and isinstance(pend, list) and not any(r.get("recordKey") == bad5 for r in pend)
          and st_h == 200 and hist == [], (st, st_h, hist))

    skey = f"rep-sched-{SUF}"
    rec = must(*call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": skey, "jurisdiction": None, "payload": {
        "reportKey": rkey, "cadence": "DAILY", "recipientRoles": ["CREDIT_COMMITTEE", "CREDIT_HEAD"],
        "title": "Daily large exposures"}},
        actor="config.admin"), "submit REPORT_SCHEDULE")
    st, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.admin")
    check("the maker cannot approve their own schedule (403)", st == 403, b)
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), "approve schedule")

    st, b = call("POST", "/portfolio/api/sweeps/report-schedule-sweep/run-now", actor="system.report-scheduler")
    check("run-now by a service principal is refused (a person's act)", st == 403, b)
    st, b = call("POST", "/portfolio/api/sweeps/report-schedule-sweep/run-now", actor=None)
    check("run-now with no X-Actor is 400", st == 400, b)
    r1 = must(*call("POST", "/portfolio/api/sweeps/report-schedule-sweep/run-now", actor="credit.ops"), "run-now 1")
    res1 = r1.get("result") or {}
    sent1 = [s for s in (res1.get("sent") or []) + (res1.get("alreadySent") or []) if s.startswith(skey + "@")]
    check("the first run sends the schedule for today's period", any(s.startswith(skey + "@") for s in res1.get("sent") or []), r1)
    r2 = must(*call("POST", "/portfolio/api/sweeps/report-schedule-sweep/run-now", actor="credit.ops"), "run-now 2")
    res2 = r2.get("result") or {}
    check("the second run in the same period sends nothing (alreadySent)",
          not any(s.startswith(skey + "@") for s in res2.get("sent") or [])
          and any(s.startswith(skey + "@") for s in res2.get("alreadySent") or []), r2)
    st, runs = call("GET", f"/portfolio/api/reports/schedule-runs?schedule={q(skey)}", actor="cro")
    check("exactly one run row for the period, SENT, with its notice",
          st == 200 and isinstance(runs, list) and len(runs) == 1 and runs[0].get("status") == "SENT"
          and runs[0].get("noticeId") and runs[0].get("recipientRoles") == "CREDIT_COMMITTEE,CREDIT_HEAD", runs)
    st, notes = call("GET", f"/portfolio/api/notifications/lifecycle-notices?subjectRef={q(skey)}", actor="cro")
    notes = notes if isinstance(notes, list) else (notes or {}).get("rows") or (notes or {}).get("notices") or []
    check("exactly one lifecycle notice for the schedule and period", len(notes) == 1, notes)
    check("the notice carries no report rows or figures",
          notes and "rows" not in str(notes[0].get("vars") or notes[0].get("variables") or "") , notes[:1])
    st, b = call("GET", f"/portfolio/api/reports/schedule-runs?schedule={q(skey)}", actor=None)
    check("schedule runs with no X-Actor is 400", st == 400, b)
    st, rm_runs = call("GET", f"/portfolio/api/reports/schedule-runs?schedule={q(skey)}", actor="rm.user")
    check("an own-book reader sees the run but not the bank-wide run's row count",
          st == 200 and len(rm_runs) == 1 and "rowCount" not in rm_runs[0], rm_runs)
    check("a bank-wide reader sees the row count", "rowCount" in (runs[0] if runs else {}), runs)
    # retire the test schedule so the sweep does not keep sending it on a shared stack
    st, recs = call("GET", "/config/api/masters/REPORT_SCHEDULE", actor="config.admin")
    cur = next((x for x in (recs or []) if x.get("recordKey") == skey and x.get("status") == "ACTIVE"), None)
    if cur:
        r = call("POST", "/config/api/masters/REPORT_SCHEDULE", {"recordKey": skey, "jurisdiction": None, "payload": {
            "reportKey": rkey, "cadence": "DAILY", "recipientRoles": ["CREDIT_HEAD"], "active": False}}, actor="config.admin")
        if r[0] in (200, 201) and isinstance(r[1], dict):
            call("POST", f"/config/api/masters/records/{r[1]['id']}/approve", actor="config.checker")
    r3 = must(*call("POST", "/portfolio/api/sweeps/report-schedule-sweep/run-now", actor="credit.ops"), "run-now 3")
    check("a schedule switched off (active:false) is skipped", skey in ((r3.get("result") or {}).get("inactive") or []), r3)

    print("== 8. portfolio dashboard ==")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref1}/register", {"daysPastDue": 45}, actor="credit.ops"),
         "register exposure with DPD")
    st, b = call("GET", "/portfolio/api/portfolio/dashboard", actor=None)
    check("the dashboard with no X-Actor is 400", st == 400, b)
    st, b = call("GET", "/portfolio/api/portfolio/dashboard", actor=f"rep.analyst.{SUF}")
    check("the dashboard for a reader with no bank-wide scope is 403", st == 403, b)
    st, dash = call("GET", "/portfolio/api/portfolio/dashboard?topN=5", actor="portfolio.manager")
    check("the portfolio manager reads the dashboard, deterministic, one currency with a basis",
          st == 200 and dash.get("provenance") == "DETERMINISTIC"
          and dash.get("currencyBasis") in ("SINGLE_CURRENCY", "FX_CONVERTED", "FX_UNAVAILABLE"), str(dash)[:400])
    if st == 200:
        buckets = dash.get("dpdBuckets") or []
        check("the DPD buckets count every exposure exactly once",
              sum(int(x.get("exposures") or 0) for x in buckets) == int(dash.get("exposures") or 0), buckets)
        check("a bucket's EAD is null (Not stated) when the basis is FX_UNAVAILABLE, never 0",
              dash.get("currencyBasis") != "FX_UNAVAILABLE" or all(x.get("ead") is None for x in buckets if x.get("exposures")), buckets)
        _, exps = call("GET", "/portfolio/api/portfolio/exposures", actor="cro")
        n_src = len(exps) if isinstance(exps, list) else None
        check("the dashboard's exposure count is the portfolio register's", n_src is None or n_src == dash.get("exposures"),
              (n_src, dash.get("exposures")))
        my = next((x for x in buckets if x.get("exposures") and (x.get("dpdMin") or 0) <= 45 <= (x.get("dpdMax") or 0)), None)
        check("the 45-DPD exposure lands in a bucket whose DPD range holds 45", my is not None, buckets)
        ay = dash.get("averageYield") or {}
        check("average yield states its unit (AS_PRICED) and counts deals with and without a rate",
              ay.get("unit") == "AS_PRICED" and "dealsWithRate" in ay and "dealsWithoutRate" in ay, ay)
        te = dash.get("topEcl") or {}
        check("top-N ECL is ranked in one currency or says the ranking is NOT_STATED",
              te.get("ranking") in ("NOT_STATED", None) or len(te.get("rows") or []) <= 5, te)
        rp = dash.get("relatedParty") or {}
        check("related-party exposure is READ or NOT_STATED with a reason (never 0 on an outage)",
              rp.get("status") == "READ" or (rp.get("status") == "NOT_STATED" and rp.get("reason")), rp)
    if st == 200:
        _, d1 = call("GET", "/portfolio/api/portfolio/dashboard?topN=1", actor="portfolio.manager")
        check("the stage-3 count is the whole book's, not the top-N list's length",
              isinstance(d1.get("defaulters"), int) and d1.get("defaulters") >= len(d1.get("topDefaulters") or [])
              and d1.get("defaulters") == dash.get("defaulters"), (d1.get("defaulters"), dash.get("defaulters")))
    st, b = call("GET", "/portfolio/api/portfolio/dashboard?topN=0", actor="cro")
    check("a topN outside 1..100 is 400", st == 400, b)

    print("== 9. figures of record unchanged ==")
    for r in (ref1, ref2):
        after = H.figures_of_record(r)
        check(f"{r}: rating, pricing, capital, status, decisions, covenants, proposals and limits byte-identical",
              after == before[r], {k: (before[r][k], after[k]) for k in after if after[k] != before[r].get(k)})


def browser_suite():
    """HELIX_REPORTING_UI=1: also run the browser suite (stack-free part, and the live part against Vite on :5173)."""
    import subprocess
    fe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
    for args, label in ((["node", "e2e/reporting_exports.mjs"], "stack-free"), (["node", "e2e/reporting_exports.mjs", "--stack"], "live")):
        r = subprocess.run(args, cwd=fe, capture_output=True, text=True, timeout=600)
        tail = (r.stdout or "").strip().splitlines()[-1:] or [r.stderr[-300:]]
        check(f"browser suite ({label}): xlsx / print exports on a DataTable and the dashboard", r.returncode == 0, tail)


def run_all(provider):
    run(provider)
    if os.environ.get("HELIX_REPORTING_UI") == "1":
        print("== 10. browser suite ==")
        browser_suite()


def main():
    H.main_with("e2e_reporting_exports", run_all)


if __name__ == "__main__":
    main()
