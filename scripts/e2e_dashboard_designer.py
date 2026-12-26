#!/usr/bin/env python3
"""
Week U5 (lane e): the dashboard designer — governed dashboards of widgets over the report datasets, every widget run
as its READER.

Part A drives the shared stack through the gateway (HELIX_GATEWAY, default http://localhost:8080):
  0. identities: an author (PORTFOLIO_OPS: report-define, bank-wide), a checker, a second RM, an analyst (no
     report-run, no scope), a declared SERVICE principal holding RM, a personal-dashboard owner (RM) and a seeded
     identity whose key differs from the owner's only in letter case; a ZONE > REGION > BRANCH tree under the seeded
     head office, a unit reader (a suite role granted report-run and report-dataset-own-unit through ACTION_ROLE,
     orgUnit the REGION) and a reader holding own-unit AND own-book with no orgUnit — the shipped ACTION_ROLE payloads
     are restored in a finally, each a recorded check, the reader's unit cleared and the tree retired;
  1. fixtures: an INR 40,000,000 deal of rm.user (rated, decided) and an AED 3,000,000 application on the first
     counterparty, both booked at the BRANCH, an INR 25,000,000 deal of the second RM; the figures of record, the
     exposures list and the ECL histories;
  2. the gate (DASHBOARD_DEFINITION through config's master gate): every structural rule 400 at submit and in bulk,
     never queued; a jurisdiction 400 at submit and in bulk (one global record), nothing stored; maker = checker 403;
     a different person approves;
  3. the lint door (structure + references): unknown dataset / field, a measure on a dimension-only field, SUM on a
     string, GT on a string, NOT_IN on a number, a sort by a non-column, an unbound money measure, a BAR over the
     currency field, a TABLE over money with no binding — each 400 at lint, preview and personal save, nothing stored;
  4. read as the reader, over READERS (bank-wide, own book, own unit): each widget's result equals /reports/run by
     THAT reader with the widget's definition AND the widget evaluated over that reader's dataset rows, with the
     rows read's warnings; the unit reader's list, GET shared and widget answers name its unit (scopeUnit,
     scopeUnitName), no other reader's do; the KPI is 70,000,000 INR bank-wide (40m of rm.user, 25m of the second
     RM, 5m of the personal-dashboard owner), 25,000,000 INR for the second RM and 40,000,000 INR for the unit
     reader; accepted numeric filters (GT, BETWEEN) equal /reports/run and the rows per reader; REPORT_EXECUTED
     names the reader, and the unit for an OWN_UNIT run only; the own-unit + own-book reader with no unit reads
     OWN_BOOK with the scope note in the widget's warnings, as in /reports/run and the rows;
  5. never widens: an unscoped dataset answers only a bank-wide reader (NOT_STATED, nothing run, for an RM and for
     the unit reader); the analyst is 403 on every read; no X-Actor is 400; a declared SERVICE principal is 403 for
     its kind; the Power BI reader is 403 for its kind on a read and READ_ONLY_PRINCIPAL on every write;
  6. one currency: the PER_ROW table states INR and AED apart (bank-wide and for the unit reader);
  7. the version pin: an old version is 409 DASHBOARD_DEFINITION_MOVED;
  8. personal dashboards: the owner's alone (404 for anyone else's read, widget run, update or delete), a case variant
     of the owner is the same person, the owner's widget STATED at the owner's own 5,000,000, EXISTS / MOVED / LIMIT,
     a deleted-and-re-saved dashboard (v1 again) refused to a stale page by its sha256 on run, save and delete, a
     SQLite smoke check of two concurrent creates (it does not prove the lock), delete audited HUMAN;
  9. nothing of record moves.
Part B boots a private stack (config, counterparty, origination, decision, workflow, portfolio, gateway; provider
none):
 10. held at read: a PENDING record given a jurisdiction in the private config.db is 400 at approval and stays
     PENDING; a stored structural fault and a renamed field (planted in the private config.db), an ACTIVE line moved
     onto a jurisdiction and a second ACTIVE line of one key on a jurisdiction (both planted: config refuses a
     jurisdiction at submit and approval), a SERVICE-authored and a SERVICE-approved record, a checker that is
     the maker in another letter case (planted), and an unbound money aggregate config admits through the ordinary
     submit and approve, are each 409 with their code and HELD in the list, with nothing run; a pending record broken after submit is refused at approval;
 11. outages: origination down (the bank-wide author's PIPELINE widget NOT_STATED, a TASKS_SLA widget STATED; the RM's
     every widget NOT_STATED and the list 502; the unit reader's every widget NOT_STATED with UNIT_SCOPE_UNAVAILABLE
     naming origination-service, never a 5xx, GET shared's scope Not stated with that reason, the list 502, all STATED
     at its unit again after the restart), config down (the shared section NOT_STATED, GET 502), and the RBAC
     cache dropped with config down (every read refused).
With HELIX_DASHBOARD_UI=1 the browser suite runs too (stack-free, then --stack against Vite on :5173).
HELIX_DASHBOARD_SKIP_PRIVATE=1 skips Part B for a quick local loop; the run then FAILS (a recorded check), so a
skipped run is never green.
"""
import json
import os
import sqlite3
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg, q, SUF  # noqa: E402

AUTHOR = f"dash.author.{SUF}"
CHECKER = f"dash.checker.{SUF}"
RM2 = f"dash.rm2.{SUF}"
ANALYST = f"dash.analyst.{SUF}"
SVC = f"dash.svc.{SUF}"
OWNER = f"dash.owner.{SUF}"
OWNER_CASE = f"Dash.Owner.{SUF}"
BI = "powerbi.reader"
DT = "DASHBOARD_DEFINITION"
BASE = "/portfolio/api/dashboards"
# Batch 3 (B3-02): a unit reader (report-run + report-dataset-own-unit through a suite role, orgUnit a seeded REGION)
# and a reader holding own-unit AND own-book with no orgUnit (OWN_BOOK with the scope note), the e2e_unit_scoped_reads
# pattern. Every own-unit action ships with NO role, and e2e_unit_scoped_reads asserts it on the shared stack, so the
# two ACTION_ROLE grants are restored in a finally (unit_cleanup) before Part B.
UNIT_READER = f"dash.unit.{SUF}"
UNIT_FALLBACK = f"dash.unitfb.{SUF}"
UNIT_ROLE = "E2E_DASH_UNIT_READER"
UZ, UR, UB = f"DZ{SUF}", f"DR{SUF}", f"DB{SUF}"
UNIT_TREE = [(UZ, "ZONE", "HO"), (UR, "REGION", UZ), (UB, "BRANCH", UR)]
UNIT_NAME = f"Dashboard region {SUF}"
UNIT_GRANTS = ("report-run", "report-dataset-own-unit")
SHIPPED_ACTION_ROLE = {}


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


def seed_identities():
    H.seed_actor(AUTHOR, "Dashboard author", ["PORTFOLIO_OPS"])
    H.seed_actor(CHECKER, "Dashboard checker", ["PORTFOLIO_OPS"])
    H.seed_actor(RM2, "Second RM", ["RM"])
    H.seed_actor(ANALYST, "Analyst (no report-run)", ["ANALYST"])
    H.seed_actor(OWNER, "Personal dashboard owner", ["RM"])
    H.seed_actor(OWNER_CASE, "The owner, another letter case", ["RM"])
    rec = must(*call("POST", "/config/api/masters/ACTOR_ROLE", {
        "recordKey": SVC, "jurisdiction": None,
        "payload": {"displayName": "A service holding RM", "roles": ["RM"], "principalKind": "SERVICE"}},
        actor="config.admin"), f"submit ACTOR_ROLE {SVC}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), "approve svc")
    H.invalidate_rbac()


def put_master(mtype, key, payload):
    rec = must(*call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None,
                                                              "payload": payload}, actor="config.admin"),
               f"submit {mtype}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                f"approve {mtype}/{key}")


def active_master(mtype, key):
    st, r = call("GET", f"/config/api/masters/{mtype}/{q(key)}", actor="config.admin")
    return r if st == 200 and isinstance(r, dict) else None


def org_unit(code, level, parent, active=True):
    return {"code": code, "level": level, "parent": parent,
            "name": UNIT_NAME if code == UR else f"Dashboard {level.lower()} {SUF}", "active": active}


def seed_unit_readers(record_shipped):
    """The org tree under the seeded head office, the two unit readers and the two ACTION_ROLE grants (the shipped
    payloads are recorded first when `record_shipped`, so unit_cleanup can put them back)."""
    for code, level, parent in UNIT_TREE:
        put_master("ORG_UNIT", code, org_unit(code, level, parent))
    put_master("ACTOR_ROLE", UNIT_READER, {"displayName": "Unit reader", "roles": [UNIT_ROLE], "orgUnit": UR})
    put_master("ACTOR_ROLE", UNIT_FALLBACK, {"displayName": "Own-unit and own-book, no unit", "roles": ["RM", UNIT_ROLE]})
    for key in UNIT_GRANTS:
        rec = active_master("ACTION_ROLE", key)
        payload = (rec or {}).get("payload") or {}
        if record_shipped and rec is not None:
            SHIPPED_ACTION_ROLE[key] = payload
        put_master("ACTION_ROLE", key, dict(payload, roles=sorted(set(payload.get("roles") or []) | {UNIT_ROLE})))
    H.invalidate_rbac()


def unit_cleanup():
    """Puts the shared stack back: the shipped ACTION_ROLE payloads, no orgUnit and no suite role on the two readers,
    the suite's org units retired. Each restore is a recorded check."""
    print("== cleanup: the unit readers ==")
    for key, payload in SHIPPED_ACTION_ROLE.items():
        rec = active_master("ACTION_ROLE", key)
        if not (rec and canon(rec.get("payload")) == canon(payload)):
            st, r = call("POST", "/config/api/masters/ACTION_ROLE", {"recordKey": key, "jurisdiction": None,
                                                                     "payload": payload}, actor="config.admin")
            if st == 200:
                call("POST", f"/config/api/masters/records/{r['id']}/approve", actor="config.checker")
            rec = active_master("ACTION_ROLE", key)
        check(f"cleanup: ACTION_ROLE/{key} reads back its shipped payload",
              rec is not None and canon(rec.get("payload")) == canon(payload), (rec or {}).get("payload"))
    # The readers keep the suite role, which grants nothing once ACTION_ROLE is back; the unit reader drops its unit.
    rec = active_master("ACTOR_ROLE", UNIT_READER)
    p = (rec or {}).get("payload") or {}
    if rec and p.get("orgUnit"):
        st, r = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": UNIT_READER, "jurisdiction": None,
                                                                "payload": {"displayName": p.get("displayName"),
                                                                            "roles": [UNIT_ROLE]}},
                     actor="config.admin")
        if st == 200:
            call("POST", f"/config/api/masters/records/{r['id']}/approve", actor="config.checker")
    H.invalidate_rbac()
    for key in (UNIT_READER, UNIT_FALLBACK):
        p = (active_master("ACTOR_ROLE", key) or {}).get("payload") or {}
        check(f"cleanup: {key} names no org unit", not p.get("orgUnit"), p)
    for code, level, parent in reversed(UNIT_TREE):
        rec = active_master("ORG_UNIT", code)
        if rec and (rec.get("payload") or {}).get("active"):
            st, r = call("POST", "/config/api/masters/ORG_UNIT", {"recordKey": code, "jurisdiction": None,
                                                                  "payload": org_unit(code, level, parent, False)},
                         actor="config.admin")
            if st == 200:
                call("POST", f"/config/api/masters/records/{r['id']}/approve", actor="config.checker")
    for code, _, _ in UNIT_TREE:
        rec = active_master("ORG_UNIT", code)
        check(f"cleanup: ORG_UNIT/{code} reads inactive", rec is None or not (rec.get("payload") or {}).get("active"),
              (rec or {}).get("payload"))


def place(ref, branch):
    """The deal's branch of record (origination's branch reassignment, a person holding org-branch-reassign)."""
    must(*call("POST", f"/origination/api/applications/{q(ref)}/branch",
               {"branchCode": branch, "reason": f"dashboard suite {SUF}"}, actor="credit.head"), f"place {ref} at {branch}")


def dataset_rows(dataset, reader):
    return call("GET", f"/portfolio/api/reports/datasets/{q(dataset)}/rows", actor=reader)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def kept(w, rows):
    """The reader's dataset rows the widget's filters keep (EQ / IN / GT / BETWEEN)."""
    def keep(r):
        for f in w.get("filters") or []:
            v, op, want = r.get(f["field"]), f["op"], f["value"]
            if op == "EQ" and (None if v is None else str(v)) != str(want):
                return False
            if op == "IN" and (None if v is None else str(v)) not in [str(x) for x in want]:
                return False
            if op == "GT" and not (isinstance(v, (int, float)) and v > want):
                return False
            if op == "BETWEEN" and not (isinstance(v, (int, float)) and want[0] <= v <= want[1]):
                return False
        return True
    return [r for r in rows if keep(r)]


def evaluate(w, rows):
    """The widget evaluated independently over the reader's dataset rows (EQ / IN / GT / BETWEEN filters, SUM / COUNT),
    as a sorted list of canonical rows: what the widget's result must hold for that reader."""
    groups = {}
    for r in kept(w, rows):
        acc = groups.setdefault(tuple(r.get(d) for d in w.get("dimensions") or []), [0.0] * len(w["measures"]))
        for i, m in enumerate(w["measures"]):
            acc[i] += 1 if m["agg"] == "COUNT" else float(r.get(m["field"]) or 0)
    return sorted(canon(list(k) + acc) for k, acc in groups.items())


MIXED_CCY = "a cell or total holding more than one currency"


# PIPELINE's money fields and the field each declares as its currency (ThemeMDatasets.pipelineFields: FieldSpec.money).
PIPELINE_MONEY = {"requestedAmount": "currency"}


def ccy_of(row, field):
    """ReportEngine.currencyOf: a null, blank or '(unknown)' currency is UNSTATED."""
    c = row.get(field)
    s = "" if c is None else str(c).strip()
    return "UNSTATED" if s in ("", "(unknown)") else s


def money_warnings(w, rows):
    """The engine's own money warning for a PIPELINE widget over THESE rows (ReportEngine step 8), as its prefix. For a
    non-COUNT measure over a money field: `seen` is the currency of every kept row; a cell (or the total) is Not stated
    when the rows stating an amount hold two currencies or an UNSTATED one; the engine warns when a cell is, or when the
    total is and `seen` holds more than one currency, listing `seen` in order. Only an aggregate states it (never the
    dataset rows read)."""
    if w["dataset"] != "PIPELINE":
        return []
    rows = kept(w, rows)
    dims = w.get("dimensions") or []
    out = []
    for m in w["measures"]:
        cf = PIPELINE_MONEY.get(m.get("field"))
        if cf is None or str(m.get("agg") or "COUNT").upper() == "COUNT":
            continue
        seen = sorted({ccy_of(r, cf) for r in rows})
        cells = {}
        for r in rows:
            cell = cells.setdefault(tuple(r.get(d) for d in dims), set())
            if r.get(m["field"]) is not None:
                cell.add(ccy_of(r, cf))
        mixed_cell = any(len(c) > 1 or "UNSTATED" in c for c in cells.values())
        stated = {ccy_of(r, cf) for r in rows if r.get(m["field"]) is not None}
        total_null = not stated or len(stated) > 1 or "UNSTATED" in stated
        if mixed_cell or (total_null and len(seen) > 1):
            out.append(f"{m['as']}: {MIXED_CCY} ({', '.join(seen)})")
    return out


def warnings_match(res, w, rws):
    """A widget's warnings are the dataset read's (where a scope note goes) plus exactly the money warnings its own
    aggregate states over that reader's rows: never one more, never one fewer."""
    ws = res.get("warnings") or []
    money = [x for x in ws if MIXED_CCY in x]
    want = money_warnings(w, rws.get("rows") or [])
    return ([x for x in ws if MIXED_CCY not in x] == (rws.get("warnings") or [])
            and len(money) == len(want) and all(x.startswith(p) for x, p in zip(money, want)))


def result_rows(res):
    """A widget's / a report's rows in evaluate()'s form (dimensions verbatim, every measure a float)."""
    cols = (res or {}).get("columns") or []
    kinds = [c.get("role") or c.get("kind") for c in cols] if cols and isinstance(cols[0], dict) else []
    out = []
    for row in (res or {}).get("rows") or []:
        out.append(canon([(_num(v) if (i < len(kinds) and kinds[i] == "MEASURE") else v) for i, v in enumerate(row)]))
    return sorted(out)


# ------------------------------------------------------------------ payload builders

def pos(row, col, width=4, height=1):
    return {"row": row, "col": col, "width": width, "height": height}


def kpi(wid, dataset, field, agg, alias, filters=None, p=None, title=None):
    return {"id": wid, "kind": "KPI", "title": title or wid, "dataset": dataset,
            "measures": [{"field": field, "agg": agg, "as": alias}], "filters": filters or [],
            "position": p or pos(0, 0)}


def table(wid, dataset, dims, measures, filters=None, p=None, limit=None, sort=None):
    w = {"id": wid, "kind": "TABLE", "title": wid, "dataset": dataset, "dimensions": dims, "measures": measures,
         "filters": filters or [], "position": p or pos(0, 0)}
    if limit is not None:
        w["limit"] = limit
    if sort:
        w["sort"] = sort
    return w


def bar(wid, dataset, dim, measure, filters=None, p=None):
    return {"id": wid, "kind": "BAR", "title": wid, "dataset": dataset, "dimensions": [dim], "measures": [measure],
            "filters": filters or [], "position": p or pos(0, 0)}


def dash(title, widgets):
    return {"title": title, "widgets": widgets}


def report_def(dash_title, w):
    """The widget's definition as an independent reader would write it for /reports/run."""
    limit = {"TABLE": w.get("limit", 50), "BAR": w.get("limit", 30)}.get(w["kind"])
    # A DIFFERENT title from the widget run's, so the audit checks below see only the widget runs' own events.
    d = {"title": f"direct · {dash_title} · {w['title']}", "dataset": w["dataset"], "dimensions": w.get("dimensions") or [],
         "measures": w["measures"], "filters": w.get("filters") or [], "sort": w.get("sort") or []}
    if limit is not None:
        d["limit"] = limit
    return d


COMPARE = ("datasetKey", "columns", "rows", "totals", "scannedRows", "returnedRows", "currencies", "warnings",
           "sources", "scope")


def same_result(a, b, keys=COMPARE):
    return all(canon((a or {}).get(k)) == canon((b or {}).get(k)) for k in keys)


def submit(key, payload, actor=None, jurisdiction=None):
    return call("POST", f"/config/api/masters/{DT}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                      "payload": payload}, actor=actor or AUTHOR)


def approve(rec_id, actor=None):
    return call("POST", f"/config/api/masters/records/{rec_id}/approve", actor=actor or CHECKER)


def publish(key, payload, maker=None, checker=None, jurisdiction=None):
    rec = must(*submit(key, payload, actor=maker, jurisdiction=jurisdiction), f"submit {DT}/{key}")
    return must(*approve(rec["id"], actor=checker), f"approve {DT}/{key}")


def pending_ids():
    _, p = call("GET", "/config/api/masters/queue/pending", actor="config.admin")
    return sorted(r.get("id") for r in (p or []) if isinstance(r, dict) and r.get("masterType") == DT)


def dash_records():
    _, r = call("GET", f"/config/api/masters/{DT}", actor="config.admin")
    return canon(sorted(((x.get("recordKey"), x.get("jurisdiction"), x.get("version"), x.get("status"))
                         for x in (r or []) if isinstance(x, dict)), key=str))


def widget_events(dataset, title):
    """REPORT_EXECUTED events of WIDGET runs of the dashboard titled `title` (never the suite's direct runs)."""
    return [e for e in executed(dataset) if str(e[0] or "").startswith(title)]


def widget_run(key, wid, actor, version=None):
    v = f"?version={version}" if version is not None else ""
    return call("GET", f"{BASE}/shared/{q(key)}/widgets/{q(wid)}{v}", actor=actor)


def executed(dataset):
    """REPORT_EXECUTED events over a dataset (the engine's audit), as (title, actor, scope)."""
    _, arr = call("GET", f"/portfolio/api/audit/subject?type=Report&id={q(dataset)}", actor="config.admin")
    out = []
    for e in arr if isinstance(arr, list) else []:
        if e.get("eventType") == "REPORT_EXECUTED":
            d = e.get("detail") or {}
            out.append((d.get("title"), d.get("actor"), d.get("scope"), e.get("id"), d.get("scopeUnit")))
    return out


# ------------------------------------------------------------------ Part A

def part_a():
    print("== 0. identities ==")
    seed_identities()
    st, pk = call("GET", f"/portfolio/api/governance/rbac/principal?actor={q(SVC)}", actor="cro")
    check("the RM-holding service identity is declared SERVICE", st == 200 and "SERVICE" in canon(pk), pk)
    seed_unit_readers(record_shipped=True)
    st, b = dataset_rows("PIPELINE", UNIT_READER)
    check(f"0 the unit reader reads OWN_UNIT at {UR} (the dataset rows read; the grants took)",
          st == 200 and b.get("scope") == "OWN_UNIT" and b.get("scopeUnit") == UR, f"{st} {str(b)[:300]}")

    print("== 1. fixtures ==")
    cp1 = H.make_cp("DashOne", "rm.user")
    cp2 = H.make_cp("DashTwo", RM2)
    ref1 = H.make_deal(cp1, amount=40_000_000, rated=True)
    place(ref1, UB)   # the unit reader's region holds this branch: ref1 and the AED application are its unit's deals
    ref2 = H.make_deal(cp2, amount=25_000_000, rated=False, rm=RM2)
    # The personal dashboards' owner holds one deal of their own, so §8's owner runs are never two empty books.
    cp_own = H.make_cp("DashOwn", OWNER)
    ref_own = H.make_deal(cp_own, amount=5_000_000, rated=False, rm=OWNER)
    app_aed = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp1["id"], "counterpartyRef": cp1["reference"], "counterpartyName": cp1["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 3_000_000, "currency": "AED", "tenorMonths": 36, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": 2_000_000, "secured": True, "branchCode": UB},
        actor="rm.user"), "AED application")
    ref_aed = app_aed["reference"]
    H.route_and_decide(ref1, "APPROVE", "Dashboard suite approval")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{q(ref1)}/register", {"daysPastDue": 0},
               actor="credit.ops"), f"book {ref1}")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{q(ref1)}/ecl", actor="credit.ops"), f"ecl {ref1}")
    refs = (ref1, ref2, ref_aed, ref_own)
    before = {r: H.figures_of_record(r) for r in refs}
    _, exp_before = call("GET", "/portfolio/api/portfolio/exposures", actor="cro")
    booked = [e.get("applicationReference") or e.get("reference") for e in (exp_before or [])
              if isinstance(e, dict) and (e.get("applicationReference") or e.get("reference")) in refs]
    ecl_before = {r: canon(call("GET", f"/portfolio/api/portfolio/exposures/{q(r)}/ecl/history", actor="cro")[1])
                  for r in booked}
    check("1 the decided deal's exposure is booked with an ECL run (so §9 never compares two empty reads)",
          booked == [ref1] and ecl_before[ref1] not in ("[]", "null"), (booked, ecl_before))

    flt = {"field": "applicationReference", "op": "IN", "value": list(refs)}
    inr = {"field": "currency", "op": "EQ", "value": "INR"}
    title = f"Pipeline dashboard {SUF}"
    w_kpi = kpi("pipeline-inr", "PIPELINE", "requestedAmount", "SUM", "amount", [inr, flt], pos(0, 0))
    w_bar = bar("by-status", "PIPELINE", "status", {"field": "*", "agg": "COUNT", "as": "n"}, [flt], pos(0, 4))
    w_tab = table("by-currency", "PIPELINE", ["currency"], [{"field": "requestedAmount", "agg": "SUM", "as": "amount"}],
                  [flt], pos(0, 8))
    w_dec = table("decisions", "DECISIONS", ["outcome"], [{"field": "*", "agg": "COUNT", "as": "n"}], [flt],
                  pos(1, 0, 6))
    w_exp = kpi("book-count", "EXPOSURE_BOOK", "*", "COUNT", "n", [], pos(1, 6, 6))
    good = dash(title, [w_kpi, w_bar, w_tab, w_dec, w_exp])
    key = f"dash-{SUF}"

    print("== 2. the gate ==")
    big_desc = "x" * 400

    def widgets_n(n):
        return [kpi(f"w{i}", "PIPELINE", "*", "COUNT", "n", [], pos(i, 0)) for i in range(n)]

    two = {"field": "requestedAmount", "agg": "SUM", "as": "a"}, {"field": "tenorMonths", "agg": "SUM", "as": "b"}
    bads = [
        ("an unknown top-level key", dict(good, colour="red"), "'colour' is not a field here"),
        ("an unknown widget key", dash(title, [dict(w_kpi, colour="red")]), "'colour' is not a field here"),
        ("an unknown measure key", dash(title, [dict(w_kpi, measures=[{"field": "requestedAmount", "agg": "SUM",
                                                                       "as": "a", "x": 1}])]), "'x' is not a field"),
        ("an unknown filter key", dash(title, [dict(w_kpi, filters=[dict(inr, y=1)])]), "'y' is not a field"),
        ("an unknown position key", dash(title, [dict(w_kpi, position=dict(pos(0, 0), z=1))]), "'z' is not a field"),
        ("13 widgets", dash(title, widgets_n(13)), "1 to 12 widgets"),
        ("0 widgets", dash(title, []), "1 to 12 widgets"),
        ("a duplicate widget id", dash(title, [w_kpi, dict(w_bar, id="pipeline-inr")]), "is used twice"),
        ("a KPI with a dimension", dash(title, [dict(w_kpi, dimensions=["status"])]), "a KPI has no dimensions"),
        ("a BAR with two measures", dash(title, [dict(w_bar, measures=list(two))]), "a BAR has exactly one measure"),
        ("a TABLE with 7 measures", dash(title, [dict(w_tab, measures=[{"field": "*", "agg": "COUNT", "as": f"m{i}"}
                                                                       for i in range(7)])]), "1 to 6 measures"),
        ("agg MEDIAN", dash(title, [dict(w_kpi, measures=[{"field": "requestedAmount", "agg": "MEDIAN",
                                                           "as": "a"}])]), "agg must be one of"),
        ("op LIKE", dash(title, [dict(w_kpi, filters=[{"field": "status", "op": "LIKE", "value": "A"}])]),
         "op must be one of"),
        ("BETWEEN with one value", dash(title, [dict(w_kpi, filters=[{"field": "tenorMonths", "op": "BETWEEN",
                                                                      "value": [1]}])]), "BETWEEN takes exactly two"),
        ("IN with a map", dash(title, [dict(w_kpi, filters=[{"field": "status", "op": "IN",
                                                              "value": {"a": 1}}])]), "takes a list of 1 to 100"),
        ("a title with '<'", dash("Pipe <b>", [w_kpi]), "no '<' or '>'"),
        ("two overlapping positions", dash(title, [w_kpi, dict(w_bar, position=pos(0, 2))]), "overlaps"),
        ("col + width = 13", dash(title, [dict(w_kpi, position=pos(0, 9, 4))]), "past the grid's 12 columns"),
        ("a payload over 15000 characters", dict(dash(title, [dict(kpi(f"w{i}", "PIPELINE", "*", "COUNT", "n",
                                                                   [{"field": "status", "op": "IN",
                                                                     "value": ["S" * 110] * 100}], pos(i, 0)))
                                                              for i in range(2)]), description=big_desc),
         "at most 15000 are stored"),
        ("a LINE widget (not built in this release)", dash(title, [dict(w_bar, kind="LINE")]), "not built in this release"),
    ]
    q0 = pending_ids()
    for label, payload, rule in bads:
        st, b = submit(key, payload)
        check(f"2 submit refuses {label}: 400 DASHBOARD_DEFINITION_INVALID naming the rule",
              st == 400 and "DASHBOARD_DEFINITION_INVALID" in msg(b) and rule in msg(b), f"{st} {msg(b)[:300]}")
        st, b = call("POST", f"/config/api/masters/{DT}/bulk", [{"recordKey": key, "jurisdiction": None,
                                                                 "payload": payload}], actor=AUTHOR)
        check(f"2 bulk refuses {label}: 400", st == 400 and rule in msg(b), f"{st} {msg(b)[:200]}")
    # A shared dashboard is one global record: a jurisdiction is 400 at submit and in a bulk, before anything is stored
    # (the approval of a PENDING record given one beneath the API is §10's, on the private store).
    st, b = submit(key, good, jurisdiction="IN-RBI")
    check("2 submit with a jurisdiction is 400 naming it (a shared dashboard is one global record)",
          st == 400 and "IN-RBI" in msg(b) and "one global record" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = call("POST", f"/config/api/masters/{DT}/bulk", [{"recordKey": key, "jurisdiction": "IN-RBI",
                                                             "payload": good}], actor=AUTHOR)
    check("2 bulk with a jurisdiction is 400 naming it", st == 400 and "IN-RBI" in msg(b) and "one global record"
          in msg(b), f"{st} {msg(b)[:200]}")
    check("2 ...and nothing was stored for the key (no record of it, scoped or not)",
          not [r for r in json.loads(dash_records()) if r[0] == key], dash_records())
    st, b = submit("Bad_Key", good)
    check("2 a bad record key is 400", st == 400 and "record key" in msg(b), f"{st} {msg(b)[:200]}")
    check("2 nothing refused reached the maker-checker queue", pending_ids() == q0, (q0, pending_ids()))
    rec = must(*submit(key, good), "submit the good dashboard")
    st, b = approve(rec["id"], actor=AUTHOR)
    check("2 the maker cannot approve their own dashboard (403)", st == 403, f"{st} {msg(b)[:200]}")
    rec = must(*approve(rec["id"]), "approve the good dashboard")
    check("2 a different person approves it: ACTIVE", rec.get("status") == "ACTIVE", rec)
    v1 = rec.get("version")

    print("== 3. the lint door ==")
    lint_bads = [
        ("an unknown dataset", dict(w_kpi, dataset="NO_SUCH_DATASET"), "not in the catalogue"),
        ("an unknown field", dict(w_kpi, measures=[{"field": "nope", "agg": "SUM", "as": "a"}]), "not a field of"),
        ("a measure on a dimension-only field", dict(w_kpi, measures=[{"field": "status", "agg": "COUNT", "as": "a"}]),
         "cannot be a measure"),
        ("GT with a text value on a NUMBER field", dict(w_kpi, filters=[inr, {"field": "requestedAmount", "op": "GT",
                                                                               "value": "abc"}]), "must compare numbers"),
        ("BETWEEN with text values on a NUMBER field", dict(w_kpi, filters=[inr, {
            "field": "requestedAmount", "op": "BETWEEN", "value": ["a", "b"]}]), "must compare numbers"),
        ("GT on a STRING field", dict(w_kpi, filters=[inr, {"field": "status", "op": "GT", "value": "A"}]),
         "is not allowed on the STRING field"),
        ("NOT_IN on a NUMBER field", dict(w_kpi, filters=[inr, {"field": "requestedAmount", "op": "NOT_IN",
                                                                 "value": [1]}]), "is not allowed on the NUMBER field"),
        ("a sort by a non-column", dict(w_tab, sort=[{"by": "nope", "dir": "ASC"}]), "by must name a dimension"),
        ("a KPI SUM of money with no currency filter", dict(w_kpi, filters=[flt]), "DASHBOARD_WIDGET_CURRENCY_UNBOUND"),
        ("a BAR with currency as its dimension", bar("bc", "PIPELINE", "currency", {"field": "requestedAmount",
                                                                                   "agg": "SUM", "as": "a"}, [inr]),
         "DASHBOARD_WIDGET_CURRENCY_UNBOUND"),
        ("a TABLE over money with neither binding", table("tm", "PIPELINE", ["status"],
                                                          [{"field": "requestedAmount", "agg": "SUM", "as": "a"}]),
         "DASHBOARD_WIDGET_CURRENCY_UNBOUND"),
    ]
    # SUM on a STRING: a STRING field that is a measure exists nowhere, so the engine's own type rule is reached through
    # a dimension-only field above; the AVG of a STRING dimension is refused as not a measure too.
    lint_bads.append(("SUM on a STRING", dict(w_kpi, measures=[{"field": "counterpartyName", "agg": "SUM",
                                                                "as": "a"}]), "cannot be a measure"))
    _, mine_before = call("GET", f"{BASE}/personal", actor=AUTHOR)
    for label, w, rule in lint_bads:
        st, b = call("POST", f"{BASE}/definitions/validate", {"recordKey": "lint", "payload": dash(title, [w])},
                     actor=AUTHOR)
        check(f"3 lint refuses {label}: 400 naming it", st == 400 and rule in msg(b), f"{st} {msg(b)[:300]}")
        st, b = call("POST", f"{BASE}/widgets/preview", {"widget": w}, actor=AUTHOR)
        check(f"3 preview refuses {label}: 400", st == 400 and rule in msg(b), f"{st} {msg(b)[:200]}")
        st, b = call("PUT", f"{BASE}/personal/lint-probe", {"definition": dash(title, [w])}, actor=AUTHOR)
        check(f"3 personal save refuses {label}: 400", st == 400 and rule in msg(b), f"{st} {msg(b)[:200]}")
    _, mine_after = call("GET", f"{BASE}/personal", actor=AUTHOR)
    check("3 nothing was stored by a refused save", canon(mine_before) == canon(mine_after), mine_after)
    st, b = call("POST", f"{BASE}/definitions/validate", {"recordKey": key, "payload": good}, actor=AUTHOR)
    check("3 a valid definition is 200 {valid, widgets}", st == 200 and b.get("valid") is True and b.get("widgets") == 5,
          b)
    st, b = call("POST", f"{BASE}/definitions/validate", {"payload": good}, actor=None)
    check("3 lint with no X-Actor is 400", st == 400, b)
    st, b = call("POST", f"{BASE}/definitions/validate", {"payload": good}, actor=RM2)
    check("3 lint by an RM (no report-define) is 403", st == 403, f"{st} {msg(b)[:200]}")
    st, b = call("POST", f"{BASE}/definitions/validate", {"payload": good}, actor=SVC)
    check("3 lint by a declared SERVICE principal is 403 for its kind", st == 403 and "SERVICE" in msg(b),
          f"{st} {msg(b)[:200]}")

    print("== 4. read as the reader: bank-wide, own book, own unit ==")
    READERS = [(AUTHOR, "BANKWIDE"), (RM2, "OWN_BOOK"), (UNIT_READER, "OWN_UNIT")]

    def unit_keys_ok(answer, reader):
        """The unit reader's answer names its unit (code and name); every other reader's carries neither key."""
        if reader == UNIT_READER:
            return answer.get("scopeUnit") == UR and answer.get("scopeUnitName") == UNIT_NAME
        return "scopeUnit" not in answer and "scopeUnitName" not in answer
    ds_rows = {}
    for reader, kind in READERS:
        for dset in ("PIPELINE", "DECISIONS"):
            st, b = dataset_rows(dset, reader)
            ds_rows[(reader, dset)] = b if st == 200 else None
            check(f"4 {reader}: the {dset} dataset rows are read in scope {kind}"
                  + (f", scopeUnit {UR}" if reader == UNIT_READER else ", no scopeUnit"),
                  st == 200 and b.get("scope") == kind and (b.get("scopeUnit") == UR if reader == UNIT_READER
                                                            else "scopeUnit" not in b), f"{st} {str(b)[:300]}")
    records_before = dash_records()
    pending_before = pending_ids()
    for reader, kind in READERS:
        st, lst = call("GET", BASE, actor=reader)
        items = {i.get("key"): i for i in ((lst or {}).get("shared") or {}).get("items") or []}
        check(f"4 {reader}: the list states the scope {kind} (and the unit only for the unit reader) and the shared "
              f"dashboard ACTIVE at v{v1}",
              st == 200 and lst.get("scope") == kind and unit_keys_ok(lst, reader)
              and (items.get(key) or {}).get("state") == "ACTIVE" and (items.get(key) or {}).get("version") == v1,
              str(lst)[:300])
        st, g = call("GET", f"{BASE}/shared/{q(key)}", actor=reader)
        check(f"4 {reader}: GET shared states readAs and scope (and the unit only for the unit reader)",
              st == 200 and g.get("readAs") == reader and g.get("scope") == kind and unit_keys_ok(g, reader)
              and len(g.get("widgets") or []) == 5, str(g)[:300])
        for w in (w_kpi, w_bar, w_tab, w_dec):
            st, run = widget_run(key, w["id"], reader, v1)
            st2, direct = call("POST", "/portfolio/api/reports/run", report_def(title, w), actor=reader)
            check(f"4 {reader} {w['id']}: the widget equals /reports/run by the same reader (columns, rows, totals, "
                  f"currencies, warnings, scope)",
                  st == 200 and st2 == 200 and run.get("state") == "STATED" and run.get("readAs") == reader
                  and run.get("scope") == kind and unit_keys_ok(run, reader) and same_result(run.get("result"), direct),
                  f"{st} {st2} {canon(run)[:300]} || {canon(direct)[:300]}")
            rws = ds_rows.get((reader, w["dataset"])) or {}
            res = run.get("result") or {}
            check(f"4 {reader} {w['id']}: the widget's rows are the widget evaluated over THAT reader's {w['dataset']} "
                  f"dataset rows, and its warnings (where a scope note goes) are the dataset read's, plus only the "
                  f"money warning its own aggregate states when those rows hold two currencies",
                  bool(rws) and result_rows(res) == evaluate(w, rws.get("rows") or [])
                  and warnings_match(res, w, rws),
                  f"{result_rows(res)} || {evaluate(w, rws.get('rows') or [])} || {res.get('warnings')} || "
                  f"{rws.get('warnings')}")
    rows_of = {}
    for reader, _ in READERS:
        st, run = widget_run(key, "by-currency", reader, v1)
        rows_of[reader] = (run.get("result") or {}).get("rows") if st == 200 else None
    _, kpi_a = widget_run(key, "pipeline-inr", AUTHOR, v1)
    _, kpi_r = widget_run(key, "pipeline-inr", RM2, v1)
    _, kpi_u = widget_run(key, "pipeline-inr", UNIT_READER, v1)
    va = ((kpi_a.get("result") or {}).get("rows") or [[None]])[0][0]
    vr = ((kpi_r.get("result") or {}).get("rows") or [[None]])[0][0]
    vu = ((kpi_u.get("result") or {}).get("rows") or [[None]])[0][0]
    check("4 the KPI is 70,000,000 INR bank-wide (40m + 25m + the owner's 5m; the AED application filtered out)",
          va == 70_000_000 and (kpi_a.get("result") or {}).get("currencies", {}).get("amount") == "INR", kpi_a)
    check("4 the KPI is 25,000,000 INR for the second RM (their own book only)",
          vr == 25_000_000 and (kpi_r.get("result") or {}).get("currencies", {}).get("amount") == "INR", kpi_r)
    check(f"4 the KPI is 40,000,000 INR for the unit reader (the deal booked at {UB}, under {UR}; never the bank's 70m "
          f"nor the second RM's 25m)",
          vu == 40_000_000 and (kpi_u.get("result") or {}).get("currencies", {}).get("amount") == "INR"
          and kpi_u.get("scopeUnit") == UR, kpi_u)
    _, pipe_r = call("POST", "/portfolio/api/reports/run", {"dataset": "PIPELINE", "dimensions": ["applicationReference"],
                                                            "measures": [{"field": "*", "agg": "COUNT", "as": "n"}],
                                                            "filters": [flt]}, actor=RM2)
    seen_r = sorted(r[0] for r in (pipe_r or {}).get("rows") or [])
    check("4 the second RM's rows hold ref2 and neither ref1, the owner's deal nor the AED application",
          seen_r == [ref2], seen_r)
    seen_u = sorted(r.get("applicationReference") for r in (ds_rows.get((UNIT_READER, "PIPELINE")) or {}).get("rows")
                    or [] if r.get("applicationReference") in refs)
    check("4 the unit reader's PIPELINE rows hold ref1 and the AED application (both booked at the unit's branch) and "
          "neither ref2 nor the owner's deal", seen_u == sorted([ref1, ref_aed]), seen_u)
    # u5e-suites-ui-docs-2: an ACCEPTED numeric comparison, compared with /reports/run by each reader.
    for label, nf, want in [
            ("GT 30,000,000", {"field": "requestedAmount", "op": "GT", "value": 30_000_000},
             {AUTHOR: [[40_000_000]], RM2: [], UNIT_READER: [[40_000_000]]}),
            ("BETWEEN 20,000,000 and 30,000,000",
             {"field": "requestedAmount", "op": "BETWEEN", "value": [20_000_000, 30_000_000]},
             {AUTHOR: [[25_000_000]], RM2: [[25_000_000]], UNIT_READER: []})]:
        wn = kpi("num-band", "PIPELINE", "requestedAmount", "SUM", "amount", [inr, flt, nf], pos(2, 0))
        for reader, _ in READERS:
            st, run = call("POST", f"{BASE}/widgets/preview", {"widget": wn}, actor=reader)
            st2, direct = call("POST", "/portfolio/api/reports/run", report_def(title, wn), actor=reader)
            rows = (run.get("result") or {}).get("rows") if isinstance(run, dict) else None
            check(f"4 {reader}: a KPI filtered {label} is STATED, equal to /reports/run and to the widget evaluated over "
                  f"the reader's dataset rows, rows {want[reader]}" + (" (no row, never a 0)" if not want[reader] else ""),
                  st == 200 and st2 == 200 and run.get("state") == "STATED" and same_result(run.get("result"), direct)
                  and result_rows(run.get("result")) == evaluate(wn, (ds_rows.get((reader, "PIPELINE")) or {})
                                                                 .get("rows") or [])
                  and rows == want[reader], f"{st} {st2} {canon(run)[:300]} || {canon(direct)[:200]}")
    mine = widget_events("PIPELINE", title)
    by_scope = {sc: {e[1] for e in mine if e[2] == sc} for sc in ("OWN_BOOK", "BANKWIDE", "OWN_UNIT")}
    check("4 REPORT_EXECUTED names the reader for every widget run: OWN_BOOK runs name only the second RM, "
          "BANKWIDE runs only the author, OWN_UNIT runs only the unit reader, and each ran at least its four PIPELINE "
          "widgets",
          by_scope["OWN_BOOK"] == {RM2} and by_scope["BANKWIDE"] == {AUTHOR} and by_scope["OWN_UNIT"] == {UNIT_READER}
          and all(sum(1 for e in mine if e[1] == who) >= 4 for who in (RM2, AUTHOR, UNIT_READER)),
          (by_scope, len(mine)))
    check(f"4 ...every OWN_UNIT widget run's REPORT_EXECUTED names the unit ({UR}); no other run carries a scopeUnit",
          all(e[4] == UR for e in mine if e[2] == "OWN_UNIT") and all(e[4] is None for e in mine if e[2] != "OWN_UNIT"),
          [(e[1], e[2], e[4]) for e in mine][:12])

    # The scope note: a reader holding own-unit AND own-book whose ACTOR_ROLE names no unit reads OWN_BOOK, and the
    # note saying so travels in the widget's warnings exactly as in /reports/run and the dataset rows.
    st, run = widget_run(key, "pipeline-inr", UNIT_FALLBACK, v1)
    st2, direct = call("POST", "/portfolio/api/reports/run", report_def(title, w_kpi), actor=UNIT_FALLBACK)
    st3, rws = dataset_rows("PIPELINE", UNIT_FALLBACK)
    res = (run or {}).get("result") or {}
    notes = [x for x in res.get("warnings") or [] if "report-dataset-own-unit" in x and "names no org unit" in x]
    check("4 own-unit + own-book with no org unit: the widget reads OWN_BOOK, no scopeUnit, its warnings carry the "
          "scope note, equal to /reports/run and to the dataset rows' warnings, and it holds no row (an empty own "
          "book, never the unit's or the bank's)",
          st == 200 and st2 == 200 and st3 == 200 and run.get("state") == "STATED" and run.get("scope") == "OWN_BOOK"
          and "scopeUnit" not in run and len(notes) == 1 and same_result(res, direct)
          and (res.get("warnings") or []) == (rws.get("warnings") or []) and rws.get("scope") == "OWN_BOOK"
          and "scopeUnit" not in rws and res.get("rows") == [] and result_rows(res) == evaluate(w_kpi, rws.get("rows")
                                                                                              or []),
          f"{st} {st2} {st3} {canon(run)[:400]} || {canon(rws)[:200]}")

    print("== 5. never widens ==")
    ev_exp0 = widget_events("EXPOSURE_BOOK", title)
    st, run = widget_run(key, "book-count", AUTHOR, v1)
    ev_exp1 = widget_events("EXPOSURE_BOOK", title)
    st2, direct = call("POST", "/portfolio/api/reports/run", report_def(title, w_exp), actor=AUTHOR)
    check("5 the unscoped EXPOSURE_BOOK widget is STATED for the bank-wide author, equal to /reports/run but for scope",
          st == 200 and run.get("state") == "STATED" and run.get("scope") == "BANKWIDE"
          and same_result(run.get("result"), direct, keys=[k for k in COMPARE if k != "scope"])
          and (run.get("result") or {}).get("scope") == "BANKWIDE" and direct.get("scope") is None,
          f"{canon(run)[:300]} || {canon(direct)[:200]}")
    st, run = widget_run(key, "book-count", RM2, v1)
    check("5 for the second RM it is NOT_STATED naming report-dataset-bankwide, with no result",
          st == 200 and run.get("state") == "NOT_STATED" and "report-dataset-bankwide" in str(run.get("reason"))
          and "result" not in run and run.get("scope") == "OWN_BOOK", run)
    st, run = widget_run(key, "book-count", UNIT_READER, v1)
    check("5 for the unit reader it is NOT_STATED naming report-dataset-bankwide, with no result, its unit named",
          st == 200 and run.get("state") == "NOT_STATED" and "report-dataset-bankwide" in str(run.get("reason"))
          and "result" not in run and run.get("scope") == "OWN_UNIT" and run.get("scopeUnit") == UR, run)
    ev_exp2 = widget_events("EXPOSURE_BOOK", title)
    check("5 the author's widget run was audited once (as the author), and nothing was run for the second RM over "
          "EXPOSURE_BOOK (no widget REPORT_EXECUTED names them)",
          len(ev_exp1) == len(ev_exp0) + 1 and ev_exp1[-1][1] == AUTHOR if ev_exp1 else False,
          (len(ev_exp0), len(ev_exp1)))
    check("5 ...and the second RM's and the unit reader's refused widgets wrote no REPORT_EXECUTED at all",
          len(ev_exp2) == len(ev_exp1) and not any(e[1] in (RM2, UNIT_READER) for e in executed("EXPOSURE_BOOK")),
          (len(ev_exp0), len(ev_exp1), len(ev_exp2)))
    reads = [("GET", BASE, None), ("GET", f"{BASE}/shared/{q(key)}", None),
             ("GET", f"{BASE}/shared/{q(key)}/widgets/pipeline-inr", None), ("GET", f"{BASE}/personal", None),
             ("POST", f"{BASE}/widgets/preview", {"widget": w_kpi})]
    ev_p0 = executed("PIPELINE")
    for m, p, body in reads:
        st, b = call(m, p, body, actor=ANALYST)
        check(f"5 the analyst (no report-run) is 403 on {m} {p.replace(BASE, '…')}", st == 403, f"{st} {msg(b)[:160]}")
        st, b = call(m, p, body, actor=None)
        check(f"5 no X-Actor is 400 on {m} {p.replace(BASE, '…')}", st == 400, f"{st} {msg(b)[:160]}")
        st, b = call(m, p, body, actor=SVC)
        check(f"5 the declared SERVICE principal holding RM is 403 for its kind on {m} {p.replace(BASE, '…')}",
              st == 403 and "SERVICE" in msg(b), f"{st} {msg(b)[:160]}")
    st, b = call("GET", BASE, actor=BI)
    check("5 the Power BI reader (declared SERVICE) is 403 for its kind on a GET", st == 403 and "SERVICE" in msg(b),
          f"{st} {msg(b)[:160]}")
    for m, p, body in [("PUT", f"{BASE}/personal/bi", {"definition": good}), ("DELETE", f"{BASE}/personal/bi?version=1",
                                                                              None),
                       ("POST", f"{BASE}/widgets/preview", {"widget": w_kpi}),
                       ("POST", f"{BASE}/definitions/validate", {"payload": good})]:
        st, b = call(m, p, body, actor=BI)
        check(f"5 the Power BI reader is 403 READ_ONLY_PRINCIPAL on {m} {p.replace(BASE, '…')}",
              st == 403 and "READ_ONLY_PRINCIPAL" in msg(b), f"{st} {msg(b)[:160]}")
    ev_p1 = executed("PIPELINE")
    check("5 no REPORT_EXECUTED names the analyst or a refused principal",
          not any(e[1] in (ANALYST, SVC, BI) for e in ev_p1) and len(ev_p1) == len(ev_p0), len(ev_p1) - len(ev_p0))

    print("== 6. one currency ==")
    _, run = widget_run(key, "by-currency", AUTHOR, v1)
    res = run.get("result") or {}
    check("6 the PER_ROW table states INR 70,000,000 and AED 3,000,000 in separate cells for the author",
          sorted(map(tuple, res.get("rows") or [])) == [("AED", 3_000_000), ("INR", 70_000_000)]
          and (res.get("currencies") or {}).get("amount") == "PER_ROW", res)
    check("6 ...and INR 25,000,000 alone for the second RM", rows_of.get(RM2) == [["INR", 25_000_000]], rows_of)
    check("6 ...and INR 40,000,000 and AED 3,000,000 apart for the unit reader (its unit's two deals)",
          sorted(map(tuple, rows_of.get(UNIT_READER) or [])) == [("AED", 3_000_000), ("INR", 40_000_000)], rows_of)
    st, b = call("POST", f"{BASE}/widgets/preview", {"widget": dict(w_kpi, id="aed", filters=[
        {"field": "currency", "op": "EQ", "value": "AED"}, flt])}, actor=AUTHOR)
    r6 = (b or {}).get("result") or {}
    check("6 a KPI bound to AED states 3,000,000 AED alone (the INR deals never added in)",
          st == 200 and (r6.get("rows") or [[None]])[0][0] == 3_000_000
          and (r6.get("currencies") or {}).get("amount") == "AED", b)

    print("== 7. the version pin ==")
    check("7 every read, preview and widget run left the DASHBOARD_DEFINITION records unchanged",
          dash_records() == records_before, (records_before, dash_records()))
    check("7 ...and queued no DASHBOARD_DEFINITION for approval", pending_ids() == pending_before,
          (pending_before, pending_ids()))
    rec2 = publish(key, dict(good, title=title + " v2"))
    v2 = rec2.get("version")
    st, b = widget_run(key, "pipeline-inr", AUTHOR, v1)
    check("7 a widget run at the old version is 409 DASHBOARD_DEFINITION_MOVED",
          v2 != v1 and st == 409 and "DASHBOARD_DEFINITION_MOVED" in msg(b), f"{v1} {v2} {st} {msg(b)[:200]}")
    st, b = widget_run(key, "pipeline-inr", AUTHOR, v2)
    check("7 the current version is 200", st == 200 and b.get("dashboardVersion") == v2, b)
    _, lst = call("GET", BASE, actor=AUTHOR)
    _, g = call("GET", f"{BASE}/shared/{q(key)}", actor=AUTHOR)
    item = {i.get("key"): i for i in lst["shared"]["items"]}.get(key) or {}
    check("7 the list and GET state the new version", item.get("version") == v2 and g.get("version") == v2
          and g.get("title") == title + " v2", (item, g.get("version")))

    print("== 8. personal dashboards ==")
    mine_def = dash(f"Mine {SUF}", [kpi("mine-inr", "PIPELINE", "requestedAmount", "SUM", "amount", [inr, flt])])
    st, b = call("PUT", f"{BASE}/personal/mine-1", {"definition": mine_def}, actor=OWNER)
    check("8 create a personal dashboard (v1)", st == 200 and b.get("version") == 1, b)
    st, b = call("GET", f"{BASE}/personal/mine-1", actor=OWNER)
    check("8 the owner reads it", st == 200 and b.get("source") == "PERSONAL" and b.get("readAs") == OWNER, b)
    st, b = call("GET", f"{BASE}/personal/mine-1", actor=RM2)
    check("8 anyone else reads 404, never 403", st == 404, f"{st} {msg(b)[:160]}")
    _, own1 = call("GET", f"{BASE}/personal/mine-1", actor=OWNER)
    st, b = call("GET", f"{BASE}/personal/mine-1/widgets/mine-inr?version=1", actor=RM2)
    check("8 anyone else's widget run of it is 404 (the owner's layout, titles and filters are never disclosed)",
          st == 404, f"{st} {msg(b)[:160]}")
    st, b = call("PUT", f"{BASE}/personal/mine-1", {"definition": dash("Not yours", mine_def["widgets"]),
                                                    "baseVersion": 1}, actor=RM2)
    _, own2 = call("GET", f"{BASE}/personal/mine-1", actor=OWNER)
    check("8 anyone else's update of it is 404, and the owner's dashboard still states v1 with the same sha256",
          st == 404 and own2.get("version") == 1 and own2.get("definitionSha256") == own1.get("definitionSha256")
          and own1.get("definitionSha256"), f"{st} {msg(b)[:160]} {own2.get('version')}")
    st, b = call("GET", f"{BASE}/personal", actor=RM2)
    check("8 the second RM's list does not show it", st == 200 and all(i.get("key") != "mine-1" for i in b), b)
    st, b = call("GET", f"{BASE}/personal", actor=OWNER_CASE)
    check("8 the owner's case variant is the same person (ActorIdentity.same): it reads the owner's list",
          st == 200 and [i.get("key") for i in b] == ["mine-1"], b)
    st, b = call("PUT", f"{BASE}/personal/mine-1", {"definition": mine_def}, actor=OWNER_CASE)
    check("8 the case variant's create of the owner's key is 409 PERSONAL_DASHBOARD_EXISTS",
          st == 409 and "PERSONAL_DASHBOARD_EXISTS" in msg(b), f"{st} {msg(b)[:160]}")
    st, b = call("PUT", f"{BASE}/personal/mine-1", {"definition": mine_def, "baseVersion": 7}, actor=OWNER)
    check("8 a stale baseVersion is 409 PERSONAL_DASHBOARD_MOVED", st == 409 and "PERSONAL_DASHBOARD_MOVED" in msg(b),
          f"{st} {msg(b)[:160]}")
    st, b = call("PUT", f"{BASE}/personal/mine-1", {"definition": mine_def, "baseVersion": 1}, actor=OWNER)
    check("8 a current baseVersion updates it (v2)", st == 200 and b.get("version") == 2, b)
    st, run = call("GET", f"{BASE}/personal/mine-1/widgets/mine-inr?version=2", actor=OWNER)
    st_d, direct = call("POST", "/portfolio/api/reports/run", report_def(f"Mine {SUF}", mine_def["widgets"][0]),
                        actor=OWNER)
    check("8 a personal widget run is STATED and equals /reports/run as the owner (200): 5,000,000 INR, the owner's "
          "own deal alone", st == 200 and st_d == 200 and run.get("state") == "STATED" and run.get("readAs") == OWNER
          and same_result(run.get("result"), direct) and (run.get("result") or {}).get("rows") == [[5_000_000]]
          and (run.get("result") or {}).get("currencies", {}).get("amount") == "INR",
          f"{canon(run)[:200]} || {canon(direct)[:200]}")
    st, b = call("GET", f"{BASE}/personal/mine-1/widgets/mine-inr?version=1", actor=OWNER)
    check("8 a personal widget run at an old version is 409 DASHBOARD_DEFINITION_MOVED",
          st == 409 and "DASHBOARD_DEFINITION_MOVED" in msg(b), f"{st} {msg(b)[:160]}")
    st, b = call("PUT", f"{BASE}/personal/svc-1", {"definition": mine_def}, actor=SVC)
    check("8 the declared SERVICE principal's PUT is 403 for its kind", st == 403 and "SERVICE" in msg(b),
          f"{st} {msg(b)[:160]}")
    # u5e-backend-1: a delete and a fresh save restart the version at 1; the definition's sha256 tells them apart.
    def_a = dash(f"A {SUF}", [kpi("w1", "PIPELINE", "requestedAmount", "SUM", "amount", [inr, flt])])
    def_b = dash(f"B {SUF}", [kpi("w1", "DECISIONS", "*", "COUNT", "n", [flt])])
    st, xa = call("PUT", f"{BASE}/personal/mine-x", {"definition": def_a}, actor=OWNER)
    sha_a = (xa or {}).get("definitionSha256")
    st2, _ = call("DELETE", f"{BASE}/personal/mine-x?version=1&sha={q(sha_a or '')}", actor=OWNER)
    st3, xb = call("PUT", f"{BASE}/personal/mine-x", {"definition": def_b}, actor=OWNER)
    sha_b = (xb or {}).get("definitionSha256")
    check("8 replaced: A saved, deleted, and B saved again under the same key restarts at v1 with another sha256",
          st == 200 and st2 == 200 and st3 == 200 and xb.get("version") == 1 and sha_a and sha_b and sha_a != sha_b,
          (st, st2, st3, xa, xb))
    st, b = call("GET", f"{BASE}/personal/mine-x/widgets/w1?version=1&sha={q(sha_a or '')}", actor=OWNER)
    check("8 replaced: a stale page's widget run (v1, A's sha256) is 409 DASHBOARD_DEFINITION_MOVED, never B's widget",
          st == 409 and "DASHBOARD_DEFINITION_MOVED" in msg(b), f"{st} {msg(b)[:200]}")
    st, b = call("GET", f"{BASE}/personal/mine-x/widgets/w1?version=1&sha={q(sha_b or '')}", actor=OWNER)
    check("8 replaced: with B's sha256 it is 200 (B's widget)", st == 200 and b.get("state") == "STATED"
          and (b.get("definition") or {}).get("dataset") == "DECISIONS", f"{st} {canon(b)[:200]}")
    st, b = call("PUT", f"{BASE}/personal/mine-x", {"definition": dash(f"A2 {SUF}", def_a["widgets"]),
                                                    "baseVersion": 1, "baseSha256": sha_a}, actor=OWNER)
    _, g = call("GET", f"{BASE}/personal/mine-x", actor=OWNER)
    check("8 replaced: a stale page's save (v1, A's sha256) is 409 PERSONAL_DASHBOARD_MOVED and B stands at v1",
          st == 409 and "PERSONAL_DASHBOARD_MOVED" in msg(b) and g.get("version") == 1
          and g.get("definitionSha256") == sha_b, f"{st} {msg(b)[:200]} {g.get('version')}")
    st, b = call("DELETE", f"{BASE}/personal/mine-x?version=1&sha={q(sha_a or '')}", actor=OWNER)
    _, lst_x = call("GET", f"{BASE}/personal", actor=OWNER)
    check("8 replaced: a stale page's delete (v1, A's sha256) is 409 and B is still listed",
          st == 409 and "PERSONAL_DASHBOARD_MOVED" in msg(b) and any(i.get("key") == "mine-x" for i in lst_x or []),
          f"{st} {msg(b)[:200]}")
    must(*call("DELETE", f"{BASE}/personal/mine-x?version=1&sha={q(sha_b or '')}", actor=OWNER), "delete mine-x")
    for i in range(2, 21):
        must(*call("PUT", f"{BASE}/personal/probe-{i}", {"definition": mine_def}, actor=OWNER), f"probe {i}")
    st, b = call("PUT", f"{BASE}/personal/probe-21", {"definition": mine_def}, actor=OWNER)
    check("8 the 21st create is 409 PERSONAL_DASHBOARD_LIMIT", st == 409 and "PERSONAL_DASHBOARD_LIMIT" in msg(b),
          f"{st} {msg(b)[:160]}")
    for i in range(2, 21):
        call("DELETE", f"{BASE}/personal/probe-{i}?version=1", actor=OWNER)
    _, b = call("GET", f"{BASE}/personal", actor=OWNER)
    check("8 the probes are deleted again", [i.get("key") for i in b] == ["mine-1"], b)
    results = []

    def racer():
        results.append(call("PUT", f"{BASE}/personal/race-1", {"definition": mine_def}, actor=OWNER)[0])

    ts = [threading.Thread(target=racer) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    _, b = call("GET", f"{BASE}/personal", actor=OWNER)
    check("8 SQLite smoke check (it does NOT prove the KeyedLock: the single writer serialises it; the PostgreSQL "
          "case is a follow-up): two concurrent creates of one key give one 200, one 409, never a 500, one row",
          sorted(results) == [200, 409] and [i.get("key") for i in b].count("race-1") == 1, (results, b))
    st, b = call("DELETE", f"{BASE}/personal/mine-1?version=2", actor=RM2)
    check("8 a delete by another person is 404", st == 404, f"{st} {msg(b)[:160]}")
    st, b = call("DELETE", f"{BASE}/personal/mine-1?version=1", actor=OWNER)
    check("8 a delete at a stale version is 409", st == 409, f"{st} {msg(b)[:160]}")
    st, b = call("DELETE", f"{BASE}/personal/mine-1?version=2", actor=OWNER)
    trail = H.audit("portfolio", "PersonalDashboard", f"{OWNER}/mine-1")
    dels = [e for e in trail if e.get("eventType") == "PERSONAL_DASHBOARD_DELETED"]
    check("8 the owner's delete is 200, audited PERSONAL_DASHBOARD_DELETED (HUMAN) with the sha256, never the "
          "definition", st == 200 and len(dels) == 1 and dels[0].get("actorType") == "HUMAN"
          and (dels[0].get("detail") or {}).get("definitionSha256") and "widgets" not in canon(dels[0].get("detail")),
          dels)
    call("DELETE", f"{BASE}/personal/race-1?version=1", actor=OWNER)

    print("== 8b. a personal copy of a shared dashboard (Tier 3) ==")
    shared_before = dash_records()
    _, sv = call("GET", f"{BASE}/shared/{q(key)}", actor=OWNER)
    copy_def = {"title": sv.get("title"), "widgets": sv.get("widgets")}
    st, b = call("PUT", f"{BASE}/personal/{q(key)}-copy", {"definition": copy_def}, actor=OWNER)
    check("8b the owner saves the server's shared payload under a new key as their own (v1)",
          st == 200 and b.get("version") == 1, f"{st} {msg(b)[:200]}")
    st, run = call("GET", f"{BASE}/personal/{q(key)}-copy/widgets/pipeline-inr?version=1", actor=OWNER)
    st_d, direct = call("POST", "/portfolio/api/reports/run", report_def(sv.get("title"), w_kpi), actor=OWNER)
    check("8b the copy's widget runs as its owner, STATED and equal to /reports/run by the owner (200): 5,000,000 "
          "INR, the owner's deal alone", st == 200 and st_d == 200 and run.get("state") == "STATED"
          and run.get("readAs") == OWNER and run.get("scope") == "OWN_BOOK"
          and same_result(run.get("result"), direct) and (run.get("result") or {}).get("rows") == [[5_000_000]],
          f"{canon(run)[:200]} || {canon(direct)[:200]}")
    check("8b the shared record is unchanged by the copy", dash_records() == shared_before)
    call("DELETE", f"{BASE}/personal/{q(key)}-copy?version=1", actor=OWNER)

    print("== 9. nothing of record moves ==")
    for r in refs:
        after = H.figures_of_record(r)
        check(f"9 {r}: rating, pricing, capital, status, decisions, covenants, proposals and limits byte-identical",
              after == before[r], {k: (before[r][k], after[k]) for k in after if after[k] != before[r].get(k)})
    _, exp_after = call("GET", "/portfolio/api/portfolio/exposures", actor="cro")
    pick = lambda lst: canon([e for e in (lst or []) if isinstance(e, dict)  # noqa: E731
                              and (e.get("applicationReference") or e.get("reference")) in refs])
    check("9 the suite's exposures are byte-identical", pick(exp_before) == pick(exp_after))
    for r in booked:
        check(f"9 {r}: the ECL history is byte-identical",
              canon(call("GET", f"/portfolio/api/portfolio/exposures/{q(r)}/ecl/history", actor="cro")[1])
              == ecl_before[r])
    _, recs = call("GET", f"/config/api/masters/{DT}", actor="config.admin")
    _, queue = call("GET", "/config/api/masters/queue/pending", actor="config.admin")
    check("9 the suite's dashboard is ACTIVE at its second version, and no DASHBOARD_DEFINITION of it is pending",
          [x.get("version") for x in recs or [] if x.get("recordKey") == key] == [v2]
          and not any(r.get("masterType") == DT and r.get("recordKey") == key for r in queue or []),
          ([x.get("version") for x in recs or [] if x.get("recordKey") == key], v2))


# ------------------------------------------------------------------ Part B (private stack)

def part_b():
    import _ai_safety_harness as S
    print("== B. private stack ==")
    stack = S.Stack(["counterparty", "origination", "decision", "workflow", "portfolio", "gateway"],
                    {"HELIX_LLM_PROVIDER": "none"}, "dash")
    try:
        stack.start()
        H.set_gateway(stack.url("gateway"))
        seed_identities()
        seed_unit_readers(record_shipped=False)   # the private config.db is discarded with the stack
        cp1 = H.make_cp("DashBOne", "rm.user")
        cp2 = H.make_cp("DashBTwo", RM2)
        r1 = H.make_deal(cp1, amount=10_000_000, rated=False)
        place(r1, UB)
        r2 = H.make_deal(cp2, amount=7_000_000, rated=False, rm=RM2)
        flt = {"field": "applicationReference", "op": "IN", "value": [r1, r2]}
        inr = {"field": "currency", "op": "EQ", "value": "INR"}
        w_p = kpi("pipe", "PIPELINE", "requestedAmount", "SUM", "amount", [inr, flt], pos(0, 0))
        w_t = kpi("tasks", "TASKS_SLA", "*", "COUNT", "n", [], pos(0, 4))
        good = dash("Private dashboard", [w_p, w_t])
        cdb = os.path.join(stack.data_dir, "config.db")

        def plant(rec_id, payload):
            con = sqlite3.connect(cdb, timeout=30)
            try:
                con.execute("update master_records set payload = ? where id = ?", (json.dumps(payload), rec_id))
                con.commit()
            finally:
                con.close()

        def status_of(rec_id):
            con = sqlite3.connect(cdb, timeout=30)
            try:
                row = con.execute("select status from master_records where id = ?", (rec_id,)).fetchone()
                return row[0] if row else None
            finally:
                con.close()

        def set_jurisdiction(rec_id, jur, status, key=None):
            """Beneath the API: one DASHBOARD_DEFINITION row in `status` (by id, or the key's row) moved onto `jur`."""
            con = sqlite3.connect(cdb, timeout=30)
            try:
                if rec_id is not None:
                    n = con.execute("update master_records set jurisdiction = ? where id = ? and status = ?",
                                    (jur, rec_id, status)).rowcount
                else:
                    n = con.execute("update master_records set jurisdiction = ? where master_type = ? and "
                                    "record_key = ? and status = ?", (jur, DT, key, status)).rowcount
                con.commit()
                return n
            finally:
                con.close()

        print("== 10. held at read ==")
        ok = publish("ok-dash", good)
        check("10 a sound record is drawn (control)", widget_run("ok-dash", "pipe", AUTHOR)[1].get("state") == "STATED")
        bad1 = publish("struct-fault", good)
        plant(bad1["id"], dict(good, widgets=[dict(w_p, kind="PIE")]))
        bad2 = publish("ref-fault", good)
        plant(bad2["id"], dash("Private dashboard", [dict(w_p, measures=[{"field": "requestedAmt", "agg": "SUM",
                                                                          "as": "amount"}]), w_t]))
        bad3 = publish("text-number", good)
        plant(bad3["id"], dash("Private dashboard", [dict(w_p, filters=[inr, flt, {"field": "requestedAmount", "op": "GT",
                                                                                   "value": "abc"}]), w_t]))
        # A shared dashboard is one global record, so config refuses a jurisdiction at submit, in a bulk (§2) and at
        # approval: a PENDING record given one beneath the API is 400 at approval and stays PENDING_APPROVAL.
        pend = must(*submit("jur-pending", good), "submit jur-pending")
        n_pend = set_jurisdiction(pend["id"], "IN-RBI", "PENDING_APPROVAL")
        st, b = approve(pend["id"])
        check("10 a PENDING record given a jurisdiction beneath the API is 400 at approval, naming it, and stays "
              "PENDING_APPROVAL", n_pend == 1 and st == 400 and "IN-RBI" in msg(b) and "one global record" in msg(b)
              and status_of(pend["id"]) == "PENDING_APPROVAL", f"{n_pend} {st} {msg(b)[:200]} {status_of(pend['id'])}")
        set_jurisdiction(pend["id"], None, "PENDING_APPROVAL")
        call("POST", f"/config/api/masters/records/{pend['id']}/reject?comment=e2e%20scoped%20probe", actor=CHECKER)
        # The registry's own hold of a scoped line stays proven: the lines a deployment could hold from before the
        # guard are planted beneath the API (an ACTIVE line moved onto a jurisdiction; a superseded line brought back
        # ACTIVE on one beside the global line).
        publish("not-global", good)
        n_ng = set_jurisdiction(None, "IN-RBI", "ACTIVE", key="not-global")
        publish("two-lines", good)
        publish("two-lines", good)
        con = sqlite3.connect(cdb, timeout=30)
        try:
            n_two = con.execute("update master_records set status = 'ACTIVE', jurisdiction = 'IN-RBI' "
                                "where master_type = ? and record_key = 'two-lines' and version = 1 "
                                "and status = 'INACTIVE'", (DT,)).rowcount
            con.commit()
        finally:
            con.close()
        check("10 planted beneath the API: not-global's one ACTIVE line is on IN-RBI; two-lines holds a global and "
              "an IN-RBI ACTIVE line", n_ng == 1 and n_two == 1, (n_ng, n_two))
        publish("svc-made", good, maker=SVC)
        publish("svc-checked", good, checker=SVC)
        case_same = publish("case-same", good)
        con = sqlite3.connect(cdb, timeout=30)
        try:
            con.execute("update master_records set checker = upper(maker) where id = ?", (case_same["id"],))
            con.commit()
        finally:
            con.close()
        # The ordinary path admits an unbound money aggregate: config sees no dataset (the binding is portfolio's, Q2),
        # so the read-time hold is the only guard for a shared record.
        st, ub = submit("unbound-money", dash("Private dashboard", [dict(w_p, filters=[flt]), w_t]))
        check("10 config admits a KPI SUM(requestedAmount) with no currency filter at submit (200)", st == 200, ub)
        st, ub2 = approve(ub["id"]) if st == 200 else (None, None)
        check("10 ...and at approval (200), so only the read can hold it", st == 200, ub2)
        held = {"unbound-money": "DASHBOARD_DEFINITION_INVALID", "svc-checked": "DASHBOARD_NOT_PERSON_APPROVED",
                "case-same": "DASHBOARD_NOT_PERSON_APPROVED","struct-fault": "DASHBOARD_DEFINITION_INVALID", "ref-fault": "DASHBOARD_DEFINITION_INVALID",
                "text-number": "DASHBOARD_DEFINITION_INVALID",
                "not-global": "DASHBOARD_NOT_GLOBAL", "two-lines": "DASHBOARD_RECORD_AMBIGUOUS",
                "svc-made": "DASHBOARD_NOT_PERSON_APPROVED"}
        ev0 = len(executed("PIPELINE")) + len(executed("TASKS_SLA"))
        _, lst = call("GET", BASE, actor=AUTHOR)
        items = {i.get("key"): i for i in ((lst or {}).get("shared") or {}).get("items") or []}
        for k, code in held.items():
            st, b = call("GET", f"{BASE}/shared/{k}", actor=AUTHOR)
            check(f"10 {k}: GET is 409 {code}", st == 409 and code in msg(b), f"{st} {msg(b)[:200]}")
            for wid in ("pipe", "tasks"):
                st, b = widget_run(k, wid, AUTHOR)
                check(f"10 {k}: the widget {wid} is 409 {code}", st == 409 and code in msg(b), f"{st} {msg(b)[:160]}")
            check(f"10 {k}: the list shows it HELD with its reason",
                  (items.get(k) or {}).get("state") == "HELD" and code in str((items.get(k) or {}).get("reason")),
                  items.get(k))
        st, b = call("GET", f"{BASE}/shared/unbound-money", actor=AUTHOR)
        unb = [msg(b)] + [msg(widget_run("unbound-money", wid, AUTHOR)[1]) for wid in ("pipe", "tasks")]
        unb.append(str((items.get("unbound-money") or {}).get("reason")))
        check("10 unbound-money: GET, each widget run and the list's reason name DASHBOARD_WIDGET_CURRENCY_UNBOUND",
              all("DASHBOARD_WIDGET_CURRENCY_UNBOUND" in m for m in unb), [m[:160] for m in unb])
        check("10 ok-dash is ACTIVE in the same list", (items.get("ok-dash") or {}).get("state") == "ACTIVE", items)
        ev1 = len(executed("PIPELINE")) + len(executed("TASKS_SLA"))
        check("10 no REPORT_EXECUTED was written for a held record", ev1 == ev0, (ev0, ev1))
        late = must(*submit("late-broken", good), "submit late-broken")
        plant(late["id"], dict(good, widgets=[dict(w_p, kind="PIE")]))
        st, b = approve(late["id"])
        check("10 a pending record broken after submit is refused 400 at approval and stays PENDING_APPROVAL",
              st == 400 and "DASHBOARD_DEFINITION_INVALID" in msg(b) and status_of(late["id"]) == "PENDING_APPROVAL",
              f"{st} {msg(b)[:200]} {status_of(late['id'])}")

        print("== 11. outages ==")

        def stop(svc):
            for name, p in stack.procs:
                if name == svc and p.poll() is None:
                    p.terminate()
                    p.wait(timeout=30)

        def restart(svc):
            stack._spawn(svc)
            return S.wait_health(stack.ports[svc])

        for wid, want in (("pipe", [[10_000_000]]), ("tasks", None)):
            st, b = widget_run("ok-dash", wid, UNIT_READER)
            check(f"11 control: the unit reader's {wid} widget is STATED in OWN_UNIT at {UR}"
                  + (" (r1, booked at the unit's branch: 10,000,000 INR)" if want else ""),
                  st == 200 and b.get("state") == "STATED" and b.get("scope") == "OWN_UNIT" and b.get("scopeUnit") == UR
                  and (want is None or (b.get("result") or {}).get("rows") == want), b)
        stop("origination")
        st, b = widget_run("ok-dash", "pipe", AUTHOR)
        check("11 origination down: the bank-wide author's PIPELINE widget is NOT_STATED with the upstream's reason, "
              "never rows or 0", st == 200 and b.get("state") == "NOT_STATED" and "PIPELINE" in str(b.get("reason"))
              and "result" not in b, b)
        st, b = widget_run("ok-dash", "tasks", AUTHOR)
        check("11 ...and the TASKS_SLA widget on the same dashboard is still STATED",
              st == 200 and b.get("state") == "STATED", b)
        for wid in ("pipe", "tasks"):
            st, b = widget_run("ok-dash", wid, RM2)
            check(f"11 ...for the RM, the {wid} widget is NOT_STATED naming the own-book scope's read, nothing read",
                  st == 200 and b.get("state") == "NOT_STATED" and "Own-book scope" in str(b.get("reason"))
                  and "result" not in b, b)
        st, b = call("GET", BASE, actor=RM2)
        check("11 ...and the RM's list is 502 (never served without a scope)", st == 502, f"{st} {msg(b)[:160]}")
        # A unit-scope outage (the unit scope reads the application list strictly): every widget of the unit reader,
        # the TASKS_SLA one whose own source is up included, is NOT_STATED with UNIT_SCOPE_UNAVAILABLE naming the
        # service; never a 5xx, never the unit's rows, a 0 or the reader's own book.
        for wid in ("pipe", "tasks"):
            st, b = widget_run("ok-dash", wid, UNIT_READER)
            check(f"11 ...for the unit reader, the {wid} widget is NOT_STATED (200, not a 5xx) with "
                  f"UNIT_SCOPE_UNAVAILABLE naming origination-service, nothing read",
                  st == 200 and b.get("state") == "NOT_STATED" and "UNIT_SCOPE_UNAVAILABLE" in str(b.get("reason"))
                  and "origination-service" in str(b.get("reason")) and "result" not in b and b.get("scope") is None
                  and "scopeUnit" not in b, b)
        st, b = call("GET", f"{BASE}/shared/ok-dash", actor=UNIT_READER)
        check("11 ...GET shared states the unit reader's scope Not stated with UNIT_SCOPE_UNAVAILABLE as its reason",
              st == 200 and b.get("scope") is None and "UNIT_SCOPE_UNAVAILABLE" in str(b.get("scopeReason"))
              and "scopeUnit" not in b, str(b)[:300])
        st, b = call("GET", BASE, actor=UNIT_READER)
        check("11 ...and the unit reader's list is 502 UNIT_SCOPE_UNAVAILABLE (never served without a scope)",
              st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b), f"{st} {msg(b)[:160]}")
        check("11 origination restarts healthy", restart("origination"))
        st, b = widget_run("ok-dash", "pipe", RM2)
        check("11 ...and the RM's widget is STATED again", st == 200 and b.get("state") == "STATED", b)
        st, b = widget_run("ok-dash", "pipe", UNIT_READER)
        check("11 ...and the unit reader's widget is STATED again at its unit",
              st == 200 and b.get("state") == "STATED" and b.get("scopeUnit") == UR
              and (b.get("result") or {}).get("rows") == [[10_000_000]], b)

        stop("config")
        st, b = call("GET", BASE, actor=AUTHOR)
        check("11 config down: the list's shared section is NOT_STATED with its reason",
              st == 200 and b["shared"]["state"] == "NOT_STATED" and "DASHBOARD_REGISTRY_UNAVAILABLE"
              in str(b["shared"].get("reason")), str(b)[:300])
        st, b = call("GET", f"{BASE}/shared/ok-dash", actor=AUTHOR)
        check("11 ...and GET shared is 502 DASHBOARD_REGISTRY_UNAVAILABLE",
              st == 502 and "DASHBOARD_REGISTRY_UNAVAILABLE" in msg(b), f"{st} {msg(b)[:160]}")
        call("POST", "/portfolio/api/governance/rbac/cache/invalidate", actor="config.admin")
        for m, p in [("GET", BASE), ("GET", f"{BASE}/personal"), ("GET", f"{BASE}/shared/ok-dash/widgets/pipe")]:
            st, b = call(m, p, actor=AUTHOR)
            check(f"11 ...with the RBAC cache dropped every dashboard read is refused (fail closed): {p}",
                  st == 403, f"{st} {msg(b)[:160]}")
    finally:
        stack.stop()


def browser_suite():
    import subprocess
    fe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "frontend")
    for args, label in ((["node", "e2e/dashboard_designer_ui.mjs"], "stack-free"),
                        (["node", "e2e/dashboard_designer_ui.mjs", "--stack"], "live")):
        r = subprocess.run(args, cwd=fe, capture_output=True, text=True, timeout=600)
        tail = (r.stdout or "").strip().splitlines()[-1:] or [r.stderr[-300:]]
        check(f"browser suite ({label})", r.returncode == 0, tail)


def run(_provider):
    t0 = time.time()
    try:
        part_a()
    finally:
        unit_cleanup()   # on the shared gateway, before Part B moves H.GW to the private stack
    if os.environ.get("HELIX_DASHBOARD_UI") == "1":
        print("== 12. browser suite ==")
        browser_suite()
    if os.environ.get("HELIX_DASHBOARD_SKIP_PRIVATE") == "1":
        print("== B. SKIPPED (HELIX_DASHBOARD_SKIP_PRIVATE=1): §10-§11 NOT RUN ==")
        check("part B ran (§10 held at read, §11 outages)", False, "skipped by HELIX_DASHBOARD_SKIP_PRIVATE")
    else:
        gw = H.GW
        try:
            part_b()
        finally:
            H.set_gateway(gw)
    print(f"   (measured {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    H.main_with("e2e_dashboard_designer", run)
