#!/usr/bin/env python3
"""
Week U3, lane b: the OWN-UNIT read scope (helix-common org/UnitScope).

  Beside -bankwide and -own-book, a holder of a surface's -own-unit action reads the deals booked in their ACTOR_ROLE
  orgUnit or below it (each APPLICATION's branchCode, placed through OrgPlacement; never the counterparty's home
  branch), counterparty-level rows by the counterparty's homeBranchCode, their own book when they hold it too, and the
  rows naming them. Every own-unit action ships with NO role: a bank grants one through ACTION_ROLE maker-checker.

Sections:
  0. fixture: a tree under HO (Z1 > R1 > B1, B2; Z1 > R2 > B3; Z2 > R3 > B4), probe persons (one at the root HO, one
     holding RM_HEAD's bank-wide scopes AND own-unit), deals at B1, B3 and B4 and one with no branch, a B1-homed
     counterparty whose deal is at B4 and a B4-homed one whose deal is at B1, unit.none's own deal at B4, six decided
     deals, two relationship closures (B1-homed, B4-homed), tasks, the decision-memory index refreshed
  A. shipped posture: the four ACTION_ROLE records hold no role; every probe reads as before (403 / OWN_BOOK); the
     in-unit deal list and the unit book are 403 for everyone with the role gate's own sentence; the shipped answers
     carry no own-unit key or warning
  B. grants: report-run widened first (the scope refusal now names report-dataset-own-unit), then one ACTION_ROLE
     override per own-unit action
  C. report datasets: OWN_UNIT rows exactly the unit's (each byte-equal to its bank-wide row), deal rows by their deal,
     the union with the own book, the fallback note, the refusals, unscoped datasets refused, the scope moving live
  D. decision memory: OWN_UNIT search / entries / status / related / precedents / analytics / ask, the fallback, refusals
  E. outage, two waves of private services: the org read, the application list or the counterparty list a released
     port: 502 UNIT_SCOPE_UNAVAILABLE naming the service, never zero rows and never the own book; bank-wide (and the
     fail-soft own-book memory) still 200
  F. figures of record and the deals' audit trails unchanged by every read
  G. (Tier 2) GET /origination/api/applications/in-unit
  H. (Tier 2) GET /decision/api/opportunities/unit-book

Run:  python3 scripts/e2e_unit_scoped_reads.py      (against the running stack; boots private services itself)
"""
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_org_hierarchy as H  # noqa: E402  (fixtures and private boots only; its counters are not used)
import _knowledge_harness as K  # noqa: E402  (fixtures only)

SUITE = "e2e_unit_scoped_reads"
SUF = H.SUF[-8:]
PASS, FAIL = [0], [0]
call = H.call
msg = H.msg
canon = K.canon
DM = "/decision/api/decision-memory"
READER_ROLE = "E2E_UNIT_READER"
UNIT_ACTIONS = ["report-dataset-own-unit", "decision-memory-own-unit", "deal-list-own-unit", "opportunity-own-unit"]

Z1, Z2 = f"UZ1{SUF}", f"UZ2{SUF}"
R1, R2, R3 = f"UR1{SUF}", f"UR2{SUF}", f"UR3{SUF}"
B1, B2, B3, B4 = f"UB1{SUF}", f"UB2{SUF}", f"UB3{SUF}", f"UB4{SUF}"
TREE = [(Z1, "ZONE", "HO"), (Z2, "ZONE", "HO"), (R1, "REGION", Z1), (R2, "REGION", Z1), (R3, "REGION", Z2),
        (B1, "BRANCH", R1), (B2, "BRANCH", R1), (B3, "BRANCH", R2), (B4, "BRANCH", R3)]

P_Z1 = f"unit.z1.{SUF}"
P_R1RM = f"unit.r1rm.{SUF}"
P_NONE = f"unit.none.{SUF}"
P_ONLY = f"unit.only.{SUF}"
P_SVC = f"unit.svc.{SUF}"
P_HO = f"unit.ho.{SUF}"       # at the seeded root unit: even the root admits no unplaced deal (D6)
P_WIDE = f"unit.wide.{SUF}"   # RM_HEAD (both bank-wide scopes) AND own-unit: bank-wide wins (precedence)
PROBES = {P_Z1: ([READER_ROLE], None, Z1), P_R1RM: (["RM", READER_ROLE], None, R1),
          P_NONE: (["RM", READER_ROLE], None, None), P_ONLY: ([READER_ROLE], None, None),
          P_SVC: ([READER_ROLE], "SERVICE", Z1), P_HO: ([READER_ROLE], None, "HO"),
          P_WIDE: (["RM_HEAD", READER_ROLE], None, Z1)}
# what cleanup leaves each probe holding: P_WIDE gives RM_HEAD back, so the shared stack keeps no extra RM head
CLEAN_ROLES = {P_WIDE: [READER_ROLE]}

# Each scoped dataset's scope rule (portfolio ThemeMDatasets / OrgRollupDatasets): deal fields, counterparty fields,
# actor fields. The suite computes the rows a unit reader must see from the bank-wide rows with the documented rule.
RULES = {
    "PIPELINE": (["applicationReference"], ["counterpartyRef"], []),
    "PIPELINE_BY_ORG": (["applicationReference"], ["counterpartyRef"], []),
    "DECISIONS": (["applicationReference"], [], ["routedBy", "decidedBy"]),
    "DECISIONS_BY_ORG": (["applicationReference"], [], ["routedBy", "decidedBy"]),
    "TASKS_SLA": (["subjectRef"], [], ["assignee"]),
    "TASKS_BY_ORG": (["subjectRef"], [], ["assignee"]),
    "USERS_SLA": ([], [], ["assignee"]),
    "MER": (["applicationReference"], [], ["owner"]),
    "COMPLIANCE_RULE_EVENTS": (["applicationReference"], ["counterpartyRef"], ["actor"]),
    "AUTO_DECISIONS": (["applicationReference"], [], []),
    "COLLATERAL_VALIDITY": (["applicationReference"], ["counterpartyRef"], []),
}
MUST_EXERCISE = {"PIPELINE", "PIPELINE_BY_ORG", "DECISIONS", "DECISIONS_BY_ORG"}
VOLATILE = ("ageHours", "slaState", "slaBreached", "hoursToDue", "hoursOverdue")


def check(name, cond, detail=""):
    if cond:
        PASS[0] += 1
        print(f"  PASS  {name}", flush=True)
    else:
        FAIL[0] += 1
        print(f"  FAIL  {name}  {str(detail)[:700]}", flush=True)
    return bool(cond)


def note(text):
    print(f"  NOTE  {text}", flush=True)


class Abort(Exception):
    pass


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}", flush=True)
        raise Abort(label)
    return b


def put(mtype, key, payload):
    st, rec = H.submit(mtype, key, payload)
    rec = must(st, rec, f"submit {mtype}/{key}")
    return must(*H.approve(rec["id"]), f"approve {mtype}/{key}")


def actor_payload(key, roles, kind, org_unit):
    p = {"displayName": key, "roles": roles}
    if kind:
        p["principalKind"] = kind
    if org_unit:
        p["orgUnit"] = org_unit
    return p


def set_actor_unit(key, org_unit):
    roles, kind, _ = PROBES[key]
    put("ACTOR_ROLE", key, actor_payload(key, roles, kind, org_unit))
    K.invalidate_rbac()


# ------------------------------------------------------------------ fixture helpers (K's bodies + a branch)
N = [0]


def cp_at(tag, rm, home=None):
    """K.make_cp's request body verbatim plus homeBranchCode, then K's profile and KYC steps."""
    N[0] += 1
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD",
            "registrationNo": f"KU{tag[:5].upper()}{SUF}{N[0]}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
            "sector": "STEEL", "country": "IN", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": rm}
    if home:
        body["homeBranchCode"] = home
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")
    must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
               {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"},
               actor=rm), f"profile {tag}")
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def deal_at(cp, branch=None, rm="rm.user", rated=True, amount=50_000_000):
    """K.make_deal's request body verbatim plus branchCode, on K's rated path."""
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": "IN-RBI", "segment": cp.get("segment", "MID_CORPORATE"), "facilityType": "TERM_LOAN",
            "requestedAmount": amount, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
            "collateralType": "PROPERTY", "collateralValue": int(amount * 0.8), "secured": True}
    if branch:
        body["branchCode"] = branch
    ref = must(*call("POST", "/origination/api/applications", body, actor=rm), "create application")["reference"]
    if rated:
        must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": K.periods()},
                   actor="analyst.user"), f"spread {ref}")
        must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
             f"confirm spread {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")
    return ref


def rows(key, actor, base=None):
    path = f"/api/reports/datasets/{key}/rows" if base else f"/portfolio/api/reports/datasets/{key}/rows"
    return call("GET", path, actor=actor, base=base)


def run_report(key, actor, base=None):
    path = "/api/reports/run" if base else "/portfolio/api/reports/run"
    return call("POST", path, {"title": f"unit scope {SUF}", "dataset": key, "dimensions": [],
                               "measures": [{"field": RULES[key][0][0], "agg": "COUNT", "as": "n"}]},
                actor=actor, base=base)


def newest_executed(dataset, actor):
    """The newest REPORT_EXECUTED detail for this dataset and actor (max occurredAt, then id)."""
    st, ev = call("GET", f"/portfolio/api/audit?subjectType=Report&subjectId={dataset}&eventType=REPORT_EXECUTED",
                  actor=None)
    mine = [e for e in (ev if isinstance(ev, list) else []) if (e.get("detail") or {}).get("actor") == actor]
    if not mine:
        return {}
    return max(mine, key=lambda e: (str(e.get("occurredAt")), e.get("id") or 0)).get("detail") or {}


def scrub_row(r):
    return {k: v for k, v in r.items() if k not in VOLATILE}


def present(v):
    """A stated value: a dataset writes an absent reference as "(unknown)" (ThemeMDatasets.UNSPECIFIED), which names
    nothing, exactly as the server's ScopeRule reads it."""
    return v is not None and str(v).strip() != "" and str(v) != "(unknown)"


def admits(row, key, unit_apps, unit_cps, book_apps=(), book_cps=(), actor=None):
    """The documented OWN_UNIT rule (docs/UNIT-SCOPED-READS.md), applied to a bank-wide row."""
    app_f, cp_f, act_f = RULES[key]
    names_deal = False
    for f in app_f:
        v = row.get(f)
        if not present(v):
            continue
        names_deal = True
        if str(v) in unit_apps:
            return True
    if not names_deal:
        for f in cp_f:
            if present(row.get(f)) and str(row.get(f)) in unit_cps:
                return True
    for f in app_f:
        if present(row.get(f)) and str(row.get(f)) in book_apps:
            return True
    for f in cp_f:
        if present(row.get(f)) and str(row.get(f)) in book_cps:
            return True
    for f in act_f:
        if actor and present(row.get(f)) and str(row.get(f)).lower() == actor.lower():
            return True
    return False


def deal_refs_of(lst, key):
    f = RULES[key][0][0]
    return {str(r.get(f)) for r in (lst or []) if isinstance(r, dict) and present(r.get(f))}


def audit_counts(refs):
    out = {}
    for ref in refs:
        for svc in ("origination", "risk", "decision"):
            out[(svc, ref)] = len(K.audit(svc, "Application", ref))
    return out


def full_list():
    st, b = call("GET", "/origination/api/applications", actor=None)
    return canon(b) if st == 200 else f"HTTP {st}"


def search(actor, **params):
    qs = "&".join(f"{k}={K.q(str(v))}" for k, v in params.items())
    return call("GET", f"{DM}/search{'?' + qs if qs else ''}", actor=actor)


def result_keys(b):
    return {r.get("entryKey") for r in (b or {}).get("results", [])} if isinstance(b, dict) else set()


def decision_id(ref):
    st, hist = call("GET", f"/decision/api/decisions/{ref}/history", actor=None)
    for d in hist if isinstance(hist, list) else []:
        if d.get("status") == "DECIDED":
            return d.get("id")
    return None


# ------------------------------------------------------------------ cleanup
SHIPPED_ACTION_ROLE = {}


def restore_action_roles():
    ok = True
    for key, payload in SHIPPED_ACTION_ROLE.items():
        rec = H.active_record("ACTION_ROLE", key)
        if rec and canon(rec.get("payload")) == canon(payload):
            continue
        st, r = H.submit("ACTION_ROLE", key, payload)
        if st == 200:
            st, _ = H.approve(r["id"])
        rec = H.active_record("ACTION_ROLE", key)
        ok = check(f"cleanup: ACTION_ROLE/{key} reads back its shipped payload",
                   rec is not None and canon(rec.get("payload")) == canon(payload),
                   (st, (rec or {}).get("payload"))) and ok
    K.invalidate_rbac()
    return ok


def cleanup():
    print("\n== cleanup ==", flush=True)
    restore_action_roles()
    for key in PROBES:
        rec = H.active_record("ACTOR_ROLE", key)
        roles, kind, _ = PROBES[key]
        roles = CLEAN_ROLES.get(key, roles)
        p = (rec or {}).get("payload") or {}
        if rec and (p.get("orgUnit") or p.get("roles") != roles):
            st, r = H.submit("ACTOR_ROLE", key, actor_payload(key, roles, kind, None))
            if st == 200:
                H.approve(r["id"])
    K.invalidate_rbac()
    for key in PROBES:
        rec = H.active_record("ACTOR_ROLE", key)
        p = (rec or {}).get("payload") or {}
        check(f"cleanup: {key} reads no org unit", rec is None or not p.get("orgUnit"), p)
        if key in CLEAN_ROLES:
            check(f"cleanup: {key} holds {CLEAN_ROLES[key]} again", rec is None or p.get("roles") == CLEAN_ROLES[key], p)
    for code, level, parent in reversed(TREE):
        rec = H.active_record("ORG_UNIT", code)
        if not rec or not (rec.get("payload") or {}).get("active"):
            continue
        st, r = H.submit("ORG_UNIT", code, H.unit(code, level, parent, active=False))
        if st == 200:
            st, r = H.approve(r["id"])
        if st != 200:
            check(f"cleanup: ORG_UNIT/{code} retires", False, (st, msg(r)[:300]))
    for code, _, _ in TREE:
        rec = H.active_record("ORG_UNIT", code)
        check(f"cleanup: ORG_UNIT/{code} reads inactive", rec is None or not (rec.get("payload") or {}).get("active"),
              (rec or {}).get("payload"))


# ------------------------------------------------------------------ private boots
SHARED = {"config": 8081, "counterparty": 8082, "origination": 8083, "risk": 8084, "decision": 8085,
          "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089}


def shared_args(dead_port, dead=()):
    args = []
    for svc, port in SHARED.items():
        p = dead_port if svc in dead else port
        args.append(f"--helix.{svc}-service.base-url=http://127.0.0.1:{p}")
    return args


def boot_all(privs):
    results = {}

    def one(name, priv, extra):
        os.makedirs(priv.datadir, exist_ok=True)
        results[name] = priv.boot(name, extra=extra)
    threads = [threading.Thread(target=one, args=(n, p, e)) for n, (p, e) in privs.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


# ------------------------------------------------------------------ the suite
def main():
    scratch = tempfile.mkdtemp(prefix="e2e_unit_scoped_reads_")
    try:
        run(scratch)
    except (Abort, K.Abort) as e:
        FAIL[0] += 1
        print(f"  ABORT {e}", flush=True)
    finally:
        try:
            cleanup()
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    print(f"\n== {SUITE}: {PASS[0]} passed, {FAIL[0]} failed ==", flush=True)
    sys.exit(0 if FAIL[0] == 0 else 1)


def run(scratch):
    print("== 0. Fixture: the org tree, probe persons, deals, decisions, closures, tasks ==", flush=True)
    for key in UNIT_ACTIONS + ["report-run"]:
        rec = H.active_record("ACTION_ROLE", key)
        if rec:
            SHIPPED_ACTION_ROLE[key] = rec.get("payload")
    for code, level, parent in TREE:
        put("ORG_UNIT", code, H.unit(code, level, parent))
    for key, (roles, kind, unit) in PROBES.items():
        put("ACTOR_ROLE", key, actor_payload(key, roles, kind, unit))
    K.invalidate_rbac()

    cp_b1 = cp_at("UnitB1", "rm.user", home=B1)       # home B1, deal at B1
    cp_b3 = cp_at("UnitB3", "rm.user", home=B3)       # home B3, deal at B3
    cp_x = cp_at("UnitX", "rm.user", home=B1)         # home B1, its deal is booked at B4
    cp_y = cp_at("UnitY", "rm.user", home=B4)         # home B4, its deal is booked at B1
    cp_r = cp_at("UnitR", P_R1RM)                     # unit.r1rm's own book, no home, deal at B4
    cp_n = cp_at("UnitN", "rm.user")                  # no home, a deal with no branch
    cp_c1 = cp_at("UnitC1", "rm.user", home=B1)       # closed, no deal
    cp_c4 = cp_at("UnitC4", "rm.user", home=B4)       # closed, no deal
    cp_none = cp_at("UnitNone", P_NONE)               # unit.none's own book, no home, deal at B4 (outside Z1 / R1)
    d1 = deal_at(cp_b1, B1)
    d3 = deal_at(cp_b3, B3)
    d4 = deal_at(cp_x, B4)
    d5 = deal_at(cp_y, B1)
    d6 = deal_at(cp_r, B4, rm=P_R1RM)
    dn = deal_at(cp_n, None, rated=False)
    dnone = deal_at(cp_none, B4, rm=P_NONE)
    refs = [d1, d3, d4, d5, d6, dn, dnone]
    for ref in (d1, d3, d4, d5, d6, dnone):
        K.route_and_decide(ref, "APPROVE", f"Within appetite ({SUF}).")
    for c in (cp_c1, cp_c4):
        must(*call("POST", f"/counterparty/api/counterparties/{c['id']}/close",
                   {"reason": f"relationship exit ({SUF})"}, actor="relationship.manager"), f"close {c['reference']}")
    # the last task is on a B4 deal and assigned to unit.z1: a row outside the unit that names the reader
    for i, (ref, who) in enumerate(((d1, "rm.user"), (d4, "rm.user"), (d4, P_Z1))):
        must(*call("POST", "/workflow/api/tasks", {
            "subjectType": "Application", "subjectRef": ref, "taskType": f"UNIT_SCOPE_{SUF}", "queueKey": "CREDIT_OPS",
            "assignee": who, "priority": 2, "slaHours": 48, "dedupeKey": f"usr-{i}-{SUF}"}, actor="credit.ops"),
            f"task on {ref}")
    st, ix = call("POST", f"{DM}/index", actor="credit.officer", timeout=600)
    must(st, ix, "decision-memory index refresh")
    id1, id3, id4 = decision_id(d1), decision_id(d3), decision_id(d4)
    e1, e3, e4 = f"decision:{id1}", f"decision:{id3}", f"decision:{id4}"
    e5, e6 = f"decision:{decision_id(d5)}", f"decision:{decision_id(d6)}"
    enone = f"decision:{decision_id(dnone)}"
    ec1, ec4 = f"closure:{cp_c1['reference']}", f"closure:{cp_c4['reference']}"
    IN, OUT = {e1, e3, e5, ec1}, {e4, e6, ec4, enone}   # unit.z1's memory entries / the fixture's others
    for ek in (e1, e3, e4, e5, e6, enone, ec1, ec4):
        st, b = call("GET", f"{DM}/entries/{K.q(ek)}", actor="credit.officer")
        must(st, b, f"bank-wide entry {ek} is indexed")
    in_z1 = {d1, d3, d5}
    unit_cps_z1 = {cp_b1["reference"], cp_b3["reference"], cp_x["reference"], cp_c1["reference"]}
    before = {r: K.figures_of_record(r) for r in refs}

    # ---------------------------------------------------------------- A
    print("\n== A. Shipped posture ==", flush=True)
    trail0 = audit_counts(refs)
    list0 = full_list()
    for key in UNIT_ACTIONS:
        rec = H.active_record("ACTION_ROLE", key)
        check(f"ACTION_ROLE/{key} is seeded with no role", rec is not None and (rec.get("payload") or {}).get("roles") == [],
              (rec or {}).get("payload"))
    st, b = rows("PIPELINE", P_Z1)
    check("unit.z1's report read is 403 on report-run (it holds no reporting role; the scope is never reached)",
          st == 403 and "report-run" in msg(b), (st, msg(b)[:300]))
    st, b = call("GET", f"{DM}/status", actor=P_Z1)
    check("unit.z1's decision-memory read is the scope refusal (403 naming the own-unit action)",
          st == 403 and "decision-memory-own-unit" in msg(b), (st, msg(b)[:300]))
    st, b = call("GET", f"{DM}/status", actor=P_R1RM)
    check("unit.r1rm reads the memory OWN_BOOK as before", st == 200 and b["scope"]["level"] == "OWN_BOOK",
          (st, msg(b)[:300]))
    for who in (P_Z1, "credit.officer", "rm.user", "cro"):
        # the role gate's own sentence, which says "(held by …)" once any role holds the action: a role shipped
        # holding it over an already-seeded store (whose ACTION_ROLE still reads roles []) is caught here
        st, b = call("GET", "/origination/api/applications/in-unit", actor=who)
        check(f"the in-unit deal list is 403 for {who}: may not list the deals of a unit, no role holds it as shipped",
              st == 403 and "deal-list-own-unit" in msg(b) and "may not list the deals of a unit" in msg(b)
              and "no role holds it as shipped" in msg(b) and "UNIT_NOT_STATED" not in msg(b), (st, msg(b)[:200]))
        st, b = call("GET", "/decision/api/opportunities/unit-book", actor=who)
        check(f"the unit book is 403 for {who}: may not read a unit book, no role holds it as shipped",
              st == 403 and "opportunity-own-unit" in msg(b) and "may not read a unit book" in msg(b)
              and "no role holds it as shipped" in msg(b), (st, msg(b)[:200]))

    def snapshot_answers():
        """The WHOLE shipped answers (warnings, scope, fields, sources, the memory's scope view…), with the rows /
        results filtered to the fixture and the volatile SLA fields scrubbed, plus the bodies for the absence checks."""
        out, bodies = {}, {}
        for who in ("rm.user", "credit.officer"):
            st, b = rows("PIPELINE", who)
            body = dict(b) if isinstance(b, dict) else {"_": b}
            body["rows"] = sorted(canon(scrub_row(r)) for r in (b or {}).get("rows", []) if r.get("applicationReference") in refs)
            body.pop("rowCount", None)   # the whole book's count (the shared stack's), not the fixture's
            out[f"rows {who}"] = (st, canon(body))
            bodies[f"rows {who}"] = b if isinstance(b, dict) else {}
            st, b = search(who, limit=500)
            body = dict(b) if isinstance(b, dict) else {"_": b}
            body["results"] = sorted(canon(r) for r in (b or {}).get("results", []) if r.get("entryKey") in IN | OUT)
            for k in ("matched", "shown"):
                body.pop(k, None)        # the search's whole-scope counts (the shared stack's), not the fixture's
            out[f"memory {who}"] = (st, canon(body))
            bodies[f"memory {who}"] = b if isinstance(b, dict) else {}
        return out, bodies

    def no_unit_leak(bodies, when):
        for who in ("rm.user", "credit.officer"):
            rb, mb = bodies[f"rows {who}"], bodies[f"memory {who}"]
            check(f"{when}: {who}'s /rows carries no scopeUnit and no own-unit warning, its memory scope no unitNote",
                  "scopeUnit" not in rb and not any("own-unit" in str(w) for w in rb.get("warnings") or [])
                  and "unitNote" not in (mb.get("scope") or {}),
                  (sorted(rb), rb.get("warnings"), mb.get("scope")))
    shipped, shipped_bodies = snapshot_answers()
    check("the shipped answers are read (rm.user OWN_BOOK, credit.officer BANKWIDE)",
          shipped_bodies["rows rm.user"].get("scope") == "OWN_BOOK"
          and shipped_bodies["rows credit.officer"].get("scope") == "BANKWIDE"
          and (shipped_bodies["memory credit.officer"].get("scope") or {}).get("level") == "BANK_WIDE",
          {k: (v.get("scope") if isinstance(v, dict) else v) for k, v in shipped_bodies.items()})
    no_unit_leak(shipped_bodies, "shipped")
    check("GET /origination/api/applications is byte-identical around block A", full_list() == list0)
    check("no read in block A wrote an audit event on a deal", audit_counts(refs) == trail0)

    # ---------------------------------------------------------------- B
    print("\n== B. Grants ==", flush=True)
    run_roles = sorted(set((SHIPPED_ACTION_ROLE["report-run"] or {}).get("roles") or []) | {READER_ROLE})
    put("ACTION_ROLE", "report-run", dict(SHIPPED_ACTION_ROLE["report-run"], roles=run_roles))
    K.invalidate_rbac()
    st, b = rows("PIPELINE", P_Z1)
    check("with report-run, unit.z1 meets the scope refusal, naming all three scopes (D9)",
          st == 403 and "report-dataset-own-unit" in msg(b) and "report-dataset-bankwide" in msg(b)
          and "report-dataset-own-book" in msg(b), (st, msg(b)[:300]))
    for key in UNIT_ACTIONS:
        put("ACTION_ROLE", key, dict(SHIPPED_ACTION_ROLE[key], roles=[READER_ROLE]))
    K.invalidate_rbac()

    # ---------------------------------------------------------------- C
    print("\n== C. Report datasets ==", flush=True)
    trail_c = audit_counts(refs)
    list_c = full_list()
    book_r1rm_cps = {cp_r["reference"]}
    book_r1rm_apps = {d6}
    for key in RULES:
        if not RULES[key][0]:
            continue   # USERS_SLA (no deal field) is checked on its own below
        st, bank = rows(key, "credit.officer")
        if st != 200:
            check(f"{key}: the bank-wide read answers", False, (st, msg(bank)[:200]))
            continue
        bank_rows = bank.get("rows") or []
        mine = deal_refs_of(bank_rows, key) & set(refs)
        exercised = bool(mine & in_z1) and bool(mine & {d4, d6, dn, dnone})
        if not exercised:
            if key in MUST_EXERCISE:
                check(f"{key}: the fixture yields an in-unit and an out-of-unit row bank-wide", False, sorted(mine))
            else:
                note(f"{key} NOT EXERCISED: the fixture yields no in-unit and out-of-unit row pair there "
                     f"(fixture refs present: {sorted(mine)})")
            continue
        check(f"{key}: bank-wide holds an in-unit and an out-of-unit fixture row (non-vacuous)", True)
        st, z = rows(key, P_Z1)
        if not check(f"{key}: unit.z1 reads rows 200", st == 200, (st, msg(z)[:300])):
            continue
        check(f"{key}: the answer states scope OWN_UNIT and scopeUnit {Z1}",
              z.get("scope") == "OWN_UNIT" and z.get("scopeUnit") == Z1, (z.get("scope"), z.get("scopeUnit")))
        got = sorted(canon(scrub_row(r)) for r in z.get("rows") or [])
        want = sorted(canon(scrub_row(r)) for r in bank_rows if admits(r, key, in_z1, unit_cps_z1, actor=P_Z1))
        check(f"{key}: exactly the unit's rows, each byte-equal to its bank-wide row", got == want,
              f"got {len(got)} want {len(want)} {H.hint(got, want)}")
        act_f = RULES[key][2]
        names_reader = [r for r in z.get("rows") or [] if any(str(r.get(f) or "").lower() == P_Z1.lower() for f in act_f)]
        zrefs = deal_refs_of([r for r in z.get("rows") or [] if r not in names_reader], key)
        if act_f == ["assignee"]:
            check(f"{key}: the task on the B4 deal assigned to unit.z1 is admitted (a row naming the reader), "
                  f"and the bank-wide read holds it",
                  d4 in deal_refs_of(names_reader, key)
                  and any(r.get("assignee") == P_Z1 and r.get(RULES[key][0][0]) == d4 for r in bank_rows),
                  sorted(deal_refs_of(names_reader, key)))
        check(f"{key}: no B4 row, no unplaced row (other than rows naming the reader); no unplaced row; the B4-homed counterparty's B1 deal is in, the B1-homed "
              f"counterparty's B4 deal is out (judged by the deal)",
              not (zrefs & {d4, d6, dn, dnone}) and (d5 in zrefs or d5 not in mine), sorted(zrefs & set(refs)))
        check(f"{key}: rowCount counts only those rows", z.get("rowCount") == len(z.get("rows") or []), z.get("rowCount"))
        # /run over the same dataset narrows the same way, and REPORT_EXECUTED records it
        st, res = run_report(key, P_Z1)
        check(f"{key}: /run for unit.z1 states scope OWN_UNIT", st == 200 and res.get("scope") == "OWN_UNIT",
              (st, msg(res)[:300]))
        ev_last = newest_executed(key, P_Z1)
        check(f"{key}: its REPORT_EXECUTED records scopeUnit {Z1} and scannedRows of the unit's rows only",
              ev_last.get("scope") == "OWN_UNIT" and ev_last.get("scopeUnit") == Z1
              and ev_last.get("scannedRows") == len(want), (ev_last, len(want)))
        st, rr = rows(key, P_R1RM)
        want_r = sorted(canon(scrub_row(r)) for r in bank_rows
                        if admits(r, key, {d1, d5}, {cp_b1["reference"], cp_x["reference"], cp_c1["reference"]},
                                  book_r1rm_apps, book_r1rm_cps, actor=P_R1RM))
        got_r = sorted(canon(scrub_row(r)) for r in (rr or {}).get("rows") or [])
        if d6 in mine:
            check(f"{key}: unit.r1rm's own-book deal at B4 is read beside R1's deals (the union)",
                  d6 in deal_refs_of((rr or {}).get("rows"), key) and d1 in deal_refs_of((rr or {}).get("rows"), key),
                  sorted(deal_refs_of((rr or {}).get("rows"), key) & set(refs)))
        check(f"{key}: unit.r1rm reads R1's rows plus its own book, told OWN_UNIT",
              st == 200 and rr.get("scope") == "OWN_UNIT" and rr.get("scopeUnit") == R1 and got_r == want_r,
              (st, (rr or {}).get("scope"), len(got_r), len(want_r), sorted(deal_refs_of((rr or {}).get("rows"), key) & set(refs))))
    # the root unit (HO): every placed fixture deal, never the unplaced one (D6: the root is not bank-wide)
    cp_home = {c.get("reference"): c.get("homeBranchCode") for c in
               (call("GET", "/counterparty/api/counterparties", actor=None)[1] or []) if isinstance(c, dict)}
    placed_pipeline = {d1, d3, d4, d5, d6, dnone}
    for key in ("PIPELINE", "PIPELINE_BY_ORG", "DECISIONS"):
        st, bank = rows(key, "credit.officer")
        mine = deal_refs_of((bank or {}).get("rows"), key) & set(refs)
        st, b = rows(key, P_HO)
        if not check(f"{key}: unit.ho (the root) reads 200 OWN_UNIT at HO",
                     st == 200 and b.get("scope") == "OWN_UNIT" and b.get("scopeUnit") == "HO", (st, msg(b)[:300])):
            continue
        hrefs = deal_refs_of(b.get("rows"), key)
        want_in = (placed_pipeline & mine)
        check(f"{key}: unit.ho holds every placed fixture deal the bank-wide read holds ({len(want_in)}), and the "
              f"bank-wide read holds some (non-vacuous)", bool(want_in) and want_in <= hrefs, sorted(want_in - hrefs))
        check(f"{key}: unit.ho never holds the unplaced deal", dn not in hrefs, sorted(hrefs & set(refs)))
        act_f, cp_f = RULES[key][2], RULES[key][1]
        stray = [r for r in b.get("rows") or [] if not deal_refs_of([r], key)
                 and not any(str(r.get(f) or "").lower() == P_HO.lower() for f in act_f)
                 and not any(present(r.get(f)) and present(cp_home.get(str(r.get(f)))) for f in cp_f)]
        check(f"{key}: every unit.ho row naming no deal names the reader or a counterparty with a home branch",
              not stray, stray[:3])
    # precedence: RM_HEAD (bank-wide) also holding own-unit reads BANKWIDE, never narrowed to its unit
    st, w = rows("PIPELINE", P_WIDE)
    st_c, co_rows = rows("PIPELINE", "credit.officer")
    fx = lambda b: sorted(canon(scrub_row(r)) for r in (b or {}).get("rows") or [] if r.get("applicationReference") in refs)
    check("unit.wide (RM_HEAD + own-unit at Z1) reads PIPELINE BANKWIDE, no scopeUnit, the fixture rows equal to "
          "credit.officer's", st == 200 and w.get("scope") == "BANKWIDE" and "scopeUnit" not in w
          and fx(w) == fx(co_rows) and bool(fx(w)), (st, (w or {}).get("scope"), len(fx(w)), len(fx(co_rows))))
    # the fallback reads the reader's own book exactly as before: unit.none's own deal at B4, byte-equal
    st, b = rows("PIPELINE", P_NONE)
    nrows = [r for r in (b or {}).get("rows") or [] if r.get("applicationReference") in refs]
    co_by = {r.get("applicationReference"): canon(scrub_row(r)) for r in (co_rows or {}).get("rows") or []}
    check("unit.none's fallback OWN_BOOK holds its own deal (and no other fixture deal), each row byte-equal to its "
          "bank-wide row", st == 200 and deal_refs_of(nrows, "PIPELINE") == {dnone}
          and all(canon(scrub_row(r)) == co_by.get(r.get("applicationReference")) for r in nrows),
          (st, sorted(deal_refs_of(nrows, "PIPELINE"))))
    # /run and its REPORT_EXECUTED detail
    st, res = run_report("PIPELINE", P_Z1)
    check("/run over PIPELINE for unit.z1 states scope OWN_UNIT", st == 200 and res.get("scope") == "OWN_UNIT",
          (st, msg(res)[:300]))
    st, ev = call("GET", "/portfolio/api/audit?subjectType=Report&subjectId=PIPELINE&eventType=REPORT_EXECUTED",
                  actor=None)
    mine_ev = [e for e in (ev if isinstance(ev, list) else []) if (e.get("detail") or {}).get("actor") == P_Z1]
    newest = lambda evs: max(evs, key=lambda e: (str(e.get("occurredAt")), e.get("id") or 0)) if evs else {}
    last = newest(mine_ev).get("detail") or {} if mine_ev else {}
    st_b, bankrows = rows("PIPELINE", "credit.officer")
    want_n = len([r for r in (bankrows or {}).get("rows", []) if admits(r, "PIPELINE", in_z1, unit_cps_z1, actor=P_Z1)])
    check("REPORT_EXECUTED records scope OWN_UNIT, scopeUnit and scannedRows of the unit's rows only",
          last.get("scope") == "OWN_UNIT" and last.get("scopeUnit") == Z1 and last.get("scannedRows") == want_n,
          (last, want_n))
    st, res = run_report("PIPELINE", "credit.officer")
    st, ev = call("GET", "/portfolio/api/audit?subjectType=Report&subjectId=PIPELINE&eventType=REPORT_EXECUTED",
                  actor=None)
    co = [e for e in (ev if isinstance(ev, list) else []) if (e.get("detail") or {}).get("actor") == "credit.officer"]
    check("a bank-wide run's REPORT_EXECUTED detail carries no scopeUnit (unchanged shape)",
          co and "scopeUnit" not in (newest(co).get("detail") or {})
          and (newest(co).get("detail") or {}).get("scope") == "BANKWIDE", newest(co).get("detail") if co else None)
    # USERS_SLA: a per-person rollup names no deal; an OWN_UNIT reader reads only their own row
    st, bank = rows("USERS_SLA", "credit.officer")
    st_z, z = rows("USERS_SLA", P_Z1)
    persons = {r.get("assignee") for r in (bank or {}).get("rows") or []}
    if check("USERS_SLA: bank-wide holds unit.z1's row and another person's (non-vacuous)",
             st == 200 and P_Z1 in persons and len(persons) > 1, (st, len(persons))):
        check("USERS_SLA: unit.z1 reads exactly its own row, byte-equal to the bank-wide one",
              st_z == 200 and [canon(scrub_row(r)) for r in z.get("rows") or []]
              == [canon(scrub_row(r)) for r in bank["rows"] if r.get("assignee") == P_Z1], (st_z, msg(z)[:300]))
    # fallback, refusals
    st, b = rows("PIPELINE", P_NONE)
    check("unit.none (own-unit + own-book, no orgUnit) falls back to OWN_BOOK with the unit note on /rows",
          st == 200 and b.get("scope") == "OWN_BOOK" and any("report-dataset-own-unit" in w and "names no org unit" in w
                                                             for w in b.get("warnings") or []),
          (st, (b or {}).get("scope"), (b or {}).get("warnings")))
    st, res = run_report("PIPELINE", P_NONE)
    check("... and on /run", st == 200 and res.get("scope") == "OWN_BOOK"
          and any("names no org unit" in w for w in res.get("warnings") or []), (st, msg(res)[:300]))
    st, b = rows("PIPELINE", P_ONLY)
    check("unit.only (own-unit only, no orgUnit) is 403 UNIT_NOT_STATED", st == 403 and "UNIT_NOT_STATED" in msg(b),
          (st, msg(b)[:300]))
    st, b = rows("PIPELINE", P_SVC)
    check("unit.svc (declared SERVICE) is 403 UNIT_SCOPE_PERSON_ONLY", st == 403 and "UNIT_SCOPE_PERSON_ONLY" in msg(b),
          (st, msg(b)[:300]))
    st, b = rows("EXPOSURE_BOOK", P_Z1)
    check("an unscoped dataset's rows are refused to an OWN_UNIT reader (403)", st == 403, (st, msg(b)[:200]))
    check("GET /origination/api/applications is byte-identical around block C's reads", full_list() == list_c)
    check("no read in block C wrote an audit event on a deal", audit_counts(refs) == trail_c)

    # ---------------------------------------------------------------- D
    print("\n== D. Decision memory ==", flush=True)
    trail_d = audit_counts(refs)
    list_d = full_list()
    st, s = call("GET", f"{DM}/status", actor=P_Z1)
    sc = (s or {}).get("scope") or {}
    check("unit.z1 reads level OWN_UNIT, its unit and unitDeals stated",
          st == 200 and sc.get("level") == "OWN_UNIT" and (sc.get("unit") or {}).get("unit") == Z1
          and sc.get("unitDeals") == len(in_z1) and "Your unit only" in str(sc.get("statement")), (st, sc))
    check("status.entriesInScope counts exactly the unit's entries (three decisions, one closure)",
          st == 200 and s.get("entriesInScope") == 4, (s or {}).get("entriesInScope"))
    st, b = search(P_Z1, limit=500)
    keys = result_keys(b)
    check("search returns the B1 and B3 decisions, the B4-homed counterparty's B1 decision and the B1-homed closure",
          st == 200 and IN <= keys, (st, sorted(keys)))
    check("... never the B4-homed closure, nor the B4 decision whose counterparty is homed at B1 (judged by its deal)",
          not ({e4, ec4} & keys), sorted(keys))
    check("... and nothing else (the unit holds only the fixture's entries)", keys == IN, sorted(keys))
    st, b = call("GET", f"{DM}/entries/{K.q(e5)}", actor=P_Z1)
    check("entries/{key} of the B4-homed counterparty's B1 decision is 200 (judged by its deal)", st == 200,
          (st, msg(b)[:200]))
    for ek in (e1, e3, e4, e5, e6, enone, ec1, ec4):
        st, b = call("GET", f"{DM}/entries/{K.q(ek)}", actor=P_HO)
        check(f"unit.ho (the root) reads the placed fixture entry {ek.split(':')[0]} {ek[-6:]} (200)", st == 200,
              (st, msg(b)[:200]))
    st, sw = call("GET", f"{DM}/status", actor=P_WIDE)
    st_c, sco = call("GET", f"{DM}/status", actor="credit.officer")
    check("unit.wide (RM_HEAD + own-unit) reads the memory BANK_WIDE with credit.officer's entriesInScope",
          st == 200 and ((sw or {}).get("scope") or {}).get("level") == "BANK_WIDE"
          and sw.get("entriesInScope") == (sco or {}).get("entriesInScope"),
          (st, (sw or {}).get("scope"), (sw or {}).get("entriesInScope"), (sco or {}).get("entriesInScope")))
    st, b = search(P_NONE, limit=500)
    nk = result_keys(b)
    check("unit.none's fallback memory holds its own decision and none of the unit's or the others",
          st == 200 and enone in nk and not (nk & {e1, e3, e4, e5, e6}), (st, sorted(nk & (IN | OUT))))
    st, b = call("GET", f"{DM}/entries/{K.q(e4)}", actor=P_Z1)
    check("entries/{key} of the B4 decision is 404 'within your scope'", st == 404 and "within your scope" in msg(b),
          (st, msg(b)[:200]))
    st, b = call("GET", f"{DM}/entries/{K.q(e1)}", actor=P_Z1)
    check("entries/{key} of the B1 decision is 200", st == 200, (st, msg(b)[:200]))
    st, b = call("GET", f"{DM}/related?counterpartyRef={K.q(cp_c4['reference'])}", actor=P_Z1)
    check("related from the B4-only counterparty is 403", st == 403, (st, msg(b)[:200]))
    st, b = call("GET", f"{DM}/related?counterpartyRef={K.q(cp_y['reference'])}", actor=P_Z1)
    rel_keys = {r.get("entryKey") for r in (b or {}).get("related", []) if isinstance(r, dict)} if isinstance(b, dict) else set()
    check("related from the B4-homed counterparty with a B1 deal is 200, its results filtered to the unit",
          st == 200 and not (rel_keys - IN), (st, sorted(rel_keys), msg(b)[:200]))
    st_w, bw = call("GET", f"{DM}/related?counterpartyRef={K.q(cp_y['reference'])}", actor="credit.officer")
    bw_keys = {r.get("entryKey") for r in (bw or {}).get("related", []) if isinstance(r, dict)} if isinstance(bw, dict) else set()
    if not (bw_keys - IN):
        note("related NOT EXERCISED for narrowing: the bank-wide answer from that counterparty holds no out-of-unit "
             f"entry (the fixture counterparties share no group, promoter, guarantor or collateral; {sorted(bw_keys)})")
    else:
        check("related: the bank-wide answer holds an out-of-unit entry the unit's does not; where it holds an "
              "in-unit one, the unit's is not empty",
              (not (bw_keys & IN) or bool(rel_keys & IN)) and not (rel_keys - IN), (sorted(rel_keys), sorted(bw_keys)))

    def precedent_refs(b):
        return {x["precedent"]["applicationReference"] for k in ("approved", "declined", "referred")
                for x in (b or {}).get(k, []) if isinstance(x, dict) and x.get("precedent")}
    st, pr = call("GET", f"{DM}/precedents/{d5}", actor=P_Z1, timeout=300)
    seen = precedent_refs(pr)
    st_w, prw = call("GET", f"{DM}/precedents/{d5}", actor="credit.officer", timeout=300)
    seen_w = precedent_refs(prw)
    check("precedents show only in-unit precedents", st == 200 and seen <= {d1, d3, d5}, (st, sorted(seen), msg(pr)[:200]))
    if seen_w & {d4, d6, dnone}:
        check("... the bank-wide precedents of the same deal hold an out-of-unit fixture deal the unit's do not, and "
              "the unit's are not empty", bool(seen) and not (seen & {d4, d6, dnone}), (sorted(seen), sorted(seen_w)))
    else:
        note(f"precedents NOT EXERCISED for narrowing: the bank-wide answer names no out-of-unit fixture deal "
             f"({sorted(seen_w & set(refs))})")
    st, an = call("GET", f"{DM}/analytics", actor=P_Z1)
    check("analytics count the unit's decisions only (three)", st == 200 and an.get("decisions") == 3,
          (st, (an or {}).get("decisions")))
    st, a = call("POST", f"{DM}/ask", {"question": f"Why was the steel deal approved within appetite ({SUF})?"},
                 actor=P_Z1)
    cited = {p.get("entryKey") for p in (a or {}).get("passages") or []}
    check("ask abstains or cites only in-unit entries", st == 200 and cited <= IN, (st, sorted(cited)))
    st_w, aw = call("POST", f"{DM}/ask", {"question": f"Why was the steel deal approved within appetite ({SUF})?"},
                    actor="credit.officer")
    cited_w = {p.get("entryKey") for p in (aw or {}).get("passages") or []}
    if not (cited_w & OUT):
        note(f"ask NOT EXERCISED for narrowing: the bank-wide answer retrieves no out-of-unit fixture entry "
             f"({sorted(cited_w & (IN | OUT))})")
    else:
        check("ask: the bank-wide answer cites an out-of-unit entry the unit's never does; where it cites an in-unit "
              "one, the unit's cites something", st == 200 and (not (cited_w & IN) or bool(cited)) and not (cited & OUT),
              (sorted(cited), sorted(cited_w & (IN | OUT))))
    # the union in the memory: R1's decision and closure, plus unit.r1rm's own-book decision at B4
    st, b = search(P_R1RM, limit=500)
    rk = result_keys(b) & (IN | OUT)
    check("unit.r1rm's memory is R1's entries (the B1 decisions, B1-homed closure) plus its own-book B4 decision, "
          "never R2's or the other B4 entries", st == 200 and rk == {e1, e5, ec1, e6}
          and (b.get("scope") or {}).get("level") == "OWN_UNIT", (st, sorted(rk), (b or {}).get("scope")))
    st, s = call("GET", f"{DM}/status", actor=P_NONE)
    sc = (s or {}).get("scope") or {}
    check("unit.none falls back to OWN_BOOK with a unitNote", st == 200 and sc.get("level") == "OWN_BOOK"
          and "names no org unit" in str(sc.get("unitNote")), (st, sc))
    st, b = call("GET", f"{DM}/status", actor=P_ONLY)
    check("unit.only is 403 UNIT_NOT_STATED", st == 403 and "UNIT_NOT_STATED" in msg(b), (st, msg(b)[:200]))
    st, b = call("GET", f"{DM}/status", actor=P_SVC)
    check("unit.svc is 403 UNIT_SCOPE_PERSON_ONLY", st == 403 and "UNIT_SCOPE_PERSON_ONLY" in msg(b), (st, msg(b)[:200]))
    check("GET /origination/api/applications is byte-identical around block D", full_list() == list_d)
    check("no read in block D wrote an audit event on a deal", audit_counts(refs) == trail_d)

    # ---------------------------------------------------------------- G
    print("\n== G. The deal list in the unit ==", flush=True)
    trail_g = audit_counts(refs)
    list_g = full_list()
    st, full = call("GET", "/origination/api/applications", actor=None)
    full_by = {a["reference"]: a for a in full}
    st, g = call("GET", "/origination/api/applications/in-unit", actor=P_Z1)
    lst = (g or {}).get("applications") or []
    got_refs = [a.get("reference") for a in lst]
    check("unit.z1 lists exactly the B1 / B3 deals (the B4-homed counterparty's B1 deal included)",
          st == 200 and set(got_refs) == in_z1, (st, got_refs, msg(g)[:200]))
    check("... in the full list's order, each byte-equal to its row there, count stated",
          got_refs == [r for r in (a["reference"] for a in full) if r in in_z1]
          and all(canon(a) == canon(full_by.get(a.get("reference"))) for a in lst) and g.get("count") == len(lst),
          (got_refs, g.get("count")))
    check("... and the scope it states is OWN_UNIT at Z1", (g.get("scope") or {}).get("level") == "OWN_UNIT"
          and (g.get("scope") or {}).get("unit") == Z1, g.get("scope"))
    st, g = call("GET", "/origination/api/applications/in-unit", actor=P_HO)
    hl = {a.get("reference") for a in (g or {}).get("applications") or []}
    check("unit.ho (the root) lists every placed fixture deal and never the unplaced one",
          st == 200 and placed_pipeline <= hl and dn not in hl, (st, sorted(placed_pipeline - hl), dn in hl))
    st, b = call("GET", "/origination/api/applications/in-unit", actor=P_SVC)
    check("unit.svc is 403 UNIT_SCOPE_PERSON_ONLY", st == 403 and "UNIT_SCOPE_PERSON_ONLY" in msg(b), (st, msg(b)[:200]))
    st, b = call("GET", "/origination/api/applications/in-unit", actor=P_ONLY)
    check("unit.only is 403 UNIT_NOT_STATED (no own-book fallback on a deal list)",
          st == 403 and "UNIT_NOT_STATED" in msg(b), (st, msg(b)[:200]))
    st, b = call("GET", "/origination/api/applications/in-unit", actor=None)
    check("no X-Actor is 400", st == 400, (st, msg(b)[:200]))
    check("GET /origination/api/applications is byte-identical around block G", full_list() == list_g)
    check("no read in block G wrote an audit event on a deal", audit_counts(refs) == trail_g)

    # ---------------------------------------------------------------- H
    print("\n== H. The unit book ==", flush=True)
    # an action by the RM of record, recorded BEFORE the snapshots (an RM's /book states latestAction)
    st, ub0 = call("GET", "/decision/api/opportunities/unit-book", actor=P_Z1)
    prior = next((o.get("actionCount") for o in (ub0 or {}).get("obligors") or []
                  if o.get("counterpartyRef") == cp_b1["reference"]), None)
    must(*call("POST", "/decision/api/opportunities/actions", {
        "counterpartyRef": cp_b1["reference"], "opportunityType": "GENERAL", "action": "TAKEN",
        "reason": f"RM of record takes it up ({SUF})"}, actor="rm.user"), "rm.user records TAKEN on the B1 obligor")
    trail_h = audit_counts(refs)
    list_h = full_list()
    st, rmbook0 = call("GET", "/decision/api/opportunities/book", actor="rm.user")
    st_h, headbook0 = call("GET", "/decision/api/opportunities/book?rm=rm.user", actor="rm.head")
    st, ub = call("GET", "/decision/api/opportunities/unit-book", actor=P_Z1)
    obl = {o.get("counterpartyRef"): o for o in (ub or {}).get("obligors") or []}
    want_book = {cp_b1["reference"], cp_b3["reference"], cp_x["reference"]}   # ACTIVE obligors homed at B1 / B3
    check("unit.z1's unit book is exactly the ACTIVE obligors homed at B1 / B3 (the closed one excluded)",
          st == 200 and set(obl) == want_book, (st, sorted(obl), msg(ub)[:300]))
    rm_by = {o.get("counterpartyRef"): o for o in (rmbook0 or {}).get("obligors") or []}
    same = all(canon({k: obl[c].get(k) for k in ("score", "factors", "band")})
               == canon({k: rm_by.get(c, {}).get(k) for k in ("score", "factors", "band")}) for c in obl)
    check("each obligor's score, factors and band equal the same counterparty's entry in its RM's /book", same and obl)
    check("rmId stated, advisory true, contactsAnyone false, scope OWN_UNIT",
          all(o.get("rmId") == "rm.user" for o in obl.values()) and ub.get("advisory") is True
          and ub.get("contactsAnyone") is False and (ub.get("scope") or {}).get("level") == "OWN_UNIT", ub.get("scope"))
    stmt = str((ub.get("scope") or {}).get("statement"))
    check("the unit book's scope sentence states its rule (obligors by home branch), not the deal rule",
          "home branch" in stmt and "deals booked" not in stmt, stmt)
    la = (obl.get(cp_b1["reference"]) or {}).get("latestAction") or {}
    check("the B1 obligor's latestAction is the RM of record's TAKEN, its actionCount one more than before",
          la.get("action") == "TAKEN" and la.get("actedBy") == "rm.user" and prior is not None
          and (obl.get(cp_b1["reference"]) or {}).get("actionCount") == prior + 1,
          (la.get("action"), la.get("actedBy"), prior, (obl.get(cp_b1["reference"]) or {}).get("actionCount")))
    ex = (ub or {}).get("excludedFromBook") or {}
    check("excludedFromBook counts the closed B1-homed obligor",
          any("CLOSED" in k and v >= 1 for k, v in ex.items()), ex)
    st, b = call("POST", "/decision/api/opportunities/actions", {
        "counterpartyRef": cp_b1["reference"], "opportunityType": "GENERAL", "action": "TAKEN",
        "reason": "unit reader trying to act"}, actor=P_Z1)
    check("POST /actions by unit.z1 is still 403 (holds no opportunity-act)", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", "/decision/api/opportunities/actions", {
        "counterpartyRef": cp_b1["reference"], "opportunityType": "GENERAL", "action": "TAKEN",
        "reason": f"an RM in the unit, not the obligor's ({SUF})"}, actor=P_R1RM)
    check("POST /actions by unit.r1rm (an RM holding own-unit) on another RM's obligor is 403 'not the RM of record'",
          st == 403 and "not the RM of record" in msg(b), (st, msg(b)[:300]))
    st, ub2 = call("GET", "/decision/api/opportunities/unit-book", actor=P_Z1)
    n2 = next((o.get("actionCount") for o in (ub2 or {}).get("obligors") or []
               if o.get("counterpartyRef") == cp_b1["reference"]), None)
    check("... and the obligor's actionCount is unchanged by the refusal", prior is not None and n2 == prior + 1,
          (prior, n2))
    st, b = call("GET", "/decision/api/opportunities/unit-book", actor=P_SVC)
    check("unit.svc is 403 UNIT_SCOPE_PERSON_ONLY", st == 403 and "UNIT_SCOPE_PERSON_ONLY" in msg(b), (st, msg(b)[:200]))
    st, rmbook1 = call("GET", "/decision/api/opportunities/book", actor="rm.user")
    st_h1, headbook1 = call("GET", "/decision/api/opportunities/book?rm=rm.user", actor="rm.head")
    check("an RM's /book and the RM head's /book?rm= are byte-identical before and after",
          canon(rmbook0) == canon(rmbook1) and st_h == st_h1 and canon(headbook0) == canon(headbook1))
    check("no read in block H wrote an audit event on a deal", audit_counts(refs) == trail_h)
    check("GET /origination/api/applications is byte-identical around block H", full_list() == list_h)

    # ---------------------------------------------------------------- C (live scope)
    print("\n== C2. The scope moves live ==", flush=True)
    must(*call("POST", f"/origination/api/applications/{d1}/branch", {"branchCode": B4, "reason": f"unit suite {SUF}"},
               actor="credit.head"), f"reassign {d1} to B4")
    st, z = rows("PIPELINE", P_Z1)
    check("the B1 deal reassigned to B4 leaves unit.z1's rows at once", st == 200
          and d1 not in deal_refs_of(z.get("rows"), "PIPELINE") and d3 in deal_refs_of(z.get("rows"), "PIPELINE"),
          sorted(deal_refs_of((z or {}).get("rows"), "PIPELINE") & set(refs)))
    st, g = call("GET", "/origination/api/applications/in-unit", actor=P_Z1)
    check("... and the in-unit deal list at once", st == 200
          and d1 not in {a.get("reference") for a in g.get("applications") or []}, msg(g)[:200])
    st, b = search(P_Z1, limit=500)
    check("... and the decision memory at once", st == 200 and e1 not in result_keys(b) and e3 in result_keys(b),
          sorted(result_keys(b)))
    set_actor_unit(P_Z1, Z2)
    st, z = rows("PIPELINE", P_Z1)
    zr = deal_refs_of((z or {}).get("rows"), "PIPELINE") & set(refs)
    check("unit.z1's orgUnit moved to Z2 swaps its rows (B4 deals in, B3 out)",
          st == 200 and z.get("scopeUnit") == Z2 and {d1, d4, d6} <= zr and d3 not in zr and d5 not in zr, sorted(zr))
    set_actor_unit(P_Z1, Z1)
    must(*call("POST", f"/origination/api/applications/{d1}/branch", {"branchCode": B1, "reason": f"unit suite {SUF}"},
               actor="credit.head"), f"reassign {d1} back to B1")

    # ---------------------------------------------------------------- E
    print("\n== E. Outage ==", flush=True)
    trail_e = audit_counts(refs)
    list_e = full_list()
    pf = H.Private("portfolio-service", os.path.join(scratch, "pf"), scratch)
    dm_org = H.Private("decision-service", os.path.join(scratch, "dm-org"), scratch)
    dm_orig = H.Private("decision-service", os.path.join(scratch, "dm-orig"), scratch)
    og = H.Private("origination-service", os.path.join(scratch, "og"), scratch)
    privs = {
        "pf-org-dead": (pf, shared_args(pf.dead) + [f"--helix.org-units.base-url=http://127.0.0.1:{pf.dead}"]),
        "dm-org-dead": (dm_org, shared_args(dm_org.dead)
                        + [f"--helix.org-units.base-url=http://127.0.0.1:{dm_org.dead}"]),
        "dm-orig-dead": (dm_orig, shared_args(dm_orig.dead, dead=("origination",))
                         + ["--helix.opportunities.unit-book.max-obligors=1"]),
        "og-org-dead": (og, shared_args(og.dead) + [f"--helix.org-units.base-url=http://127.0.0.1:{og.dead}"]),
    }
    try:
        up = boot_all(privs)
        for name, ok in up.items():
            check(f"private {name} boots", ok, privs[name][0].log)
        if up.get("pf-org-dead"):
            st, b = rows("PIPELINE", P_Z1, base=pf.base())
            check("portfolio, org read dead: unit.z1 is 502 UNIT_SCOPE_UNAVAILABLE naming config-service, never zero rows",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b) and "config-service" in msg(b), (st, msg(b)[:300]))
            st, b = rows("PIPELINE", P_R1RM, base=pf.base())
            check("... unit.r1rm (own-unit AND own-book) is 502 too: an outage never falls back to the own book",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b), (st, msg(b)[:300]))
            st, b = rows("PIPELINE", "credit.officer", base=pf.base())
            check("... credit.officer BANKWIDE still 200", st == 200 and b.get("scope") == "BANKWIDE", (st, msg(b)[:200]))
            st, b = rows("PIPELINE", "rm.user", base=pf.base())
            check("... rm.user OWN_BOOK still 200", st == 200 and b.get("scope") == "OWN_BOOK", (st, msg(b)[:200]))
        if up.get("dm-org-dead"):
            st, b = call("GET", "/api/decision-memory/status", actor=P_Z1, base=dm_org.base())
            check("decision, org read dead: unit.z1 is 502 UNIT_SCOPE_UNAVAILABLE naming config-service",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b) and "config-service" in msg(b), (st, msg(b)[:300]))
            st, b = call("GET", "/api/decision-memory/status", actor=P_R1RM, base=dm_org.base())
            check("... unit.r1rm (own-unit AND own-book) is 502 too, never OWN_BOOK",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b), (st, msg(b)[:300]))
            st, b = call("GET", "/api/decision-memory/status", actor="credit.officer", base=dm_org.base())
            check("... credit.officer BANK_WIDE still 200", st == 200 and b["scope"]["level"] == "BANK_WIDE",
                  (st, msg(b)[:200]))
            st, b = call("GET", "/api/decision-memory/status", actor="rm.user", base=dm_org.base())
            check("... rm.user OWN_BOOK still 200", st == 200 and b["scope"]["level"] == "OWN_BOOK", (st, msg(b)[:200]))
            st, b = call("GET", "/api/opportunities/unit-book", actor=P_Z1, base=dm_org.base())
            check("... the unit book is 502 UNIT_SCOPE_UNAVAILABLE", st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b),
                  (st, msg(b)[:300]))
        if up.get("dm-orig-dead"):
            st, b = call("GET", "/api/decision-memory/status", actor=P_Z1, base=dm_orig.base())
            check("decision, origination read dead: unit.z1 is 502 UNIT_SCOPE_UNAVAILABLE naming origination-service",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b) and "origination-service" in msg(b),
                  (st, msg(b)[:300]))
            st, b = call("GET", "/api/decision-memory/status", actor="credit.officer", base=dm_orig.base())
            check("... while its BANK_WIDE read is 200", st == 200 and b["scope"]["level"] == "BANK_WIDE",
                  (st, msg(b)[:200]))
            st, b = call("GET", "/api/auto-decision/preview?packCode=UNIT_SCOPE_PROBE&version=1", actor=P_Z1,
                         base=dm_orig.base())
            check("the bank-wide impact preview refuses an own-unit reader 403 naming decision-memory-bankwide, "
                  "without the unit reads (origination down is not a 502 there)",
                  st == 403 and "decision-memory-bankwide" in msg(b), (st, msg(b)[:300]))
            st, b = call("GET", "/api/opportunities/unit-book", actor=P_Z1, base=dm_orig.base())
            check("the unit book over the cap (1) is 409 UNIT_BOOK_TOO_LARGE naming 1, never truncated",
                  st == 409 and "UNIT_BOOK_TOO_LARGE" in msg(b) and "cap of 1 " in msg(b), (st, msg(b)[:300]))
        if up.get("og-org-dead"):
            st, b = call("GET", "/api/applications/in-unit", actor=P_Z1, base=og.base())
            check("origination, org read dead: the in-unit list is 502 UNIT_SCOPE_UNAVAILABLE naming config-service",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b) and "config-service" in msg(b), (st, msg(b)[:300]))
    finally:
        for p, _ in privs.values():
            p.stop()

    # second wave (no more than four private JVMs at once): the org read live, the application / counterparty list dead
    pf_og = H.Private("portfolio-service", os.path.join(scratch, "pf-og"), scratch)
    pf_cp = H.Private("portfolio-service", os.path.join(scratch, "pf-cp"), scratch)
    dm_cp = H.Private("decision-service", os.path.join(scratch, "dm-cp"), scratch)
    privs2 = {
        "pf-orig-dead": (pf_og, shared_args(pf_og.dead, dead=("origination",))),
        "pf-cp-dead": (pf_cp, shared_args(pf_cp.dead, dead=("counterparty",))),
        "dm-cp-dead": (dm_cp, shared_args(dm_cp.dead, dead=("counterparty",))),
    }
    try:
        up = boot_all(privs2)
        for name, ok in up.items():
            check(f"private {name} boots", ok, privs2[name][0].log)
        if up.get("pf-orig-dead"):
            for who in (P_Z1, P_R1RM):
                for key in ("PIPELINE", "DECISIONS"):
                    st, b = rows(key, who, base=pf_og.base())
                    check(f"portfolio, application list dead: {who} {key} /rows is 502 UNIT_SCOPE_UNAVAILABLE naming "
                          f"origination-service", st == 502 and msg(b).startswith("UNIT_SCOPE_UNAVAILABLE")
                          and "origination-service" in msg(b), (st, msg(b)[:300]))
                st, b = run_report("DECISIONS", who, base=pf_og.base())
                check(f"... {who} DECISIONS /run is 502 UNIT_SCOPE_UNAVAILABLE naming origination-service",
                      st == 502 and msg(b).startswith("UNIT_SCOPE_UNAVAILABLE") and "origination-service" in msg(b),
                      (st, msg(b)[:300]))
            st, b = rows("DECISIONS", "credit.officer", base=pf_og.base())
            check("... credit.officer DECISIONS still 200 BANKWIDE (the control: DECISIONS reads decision-service)",
                  st == 200 and b.get("scope") == "BANKWIDE", (st, msg(b)[:200]))
        if up.get("pf-cp-dead"):
            for who in (P_Z1, P_R1RM):
                st, b = rows("PIPELINE", who, base=pf_cp.base())
                check(f"portfolio, counterparty list dead: {who} PIPELINE /rows is 502 UNIT_SCOPE_UNAVAILABLE naming "
                      f"counterparty-service", st == 502 and msg(b).startswith("UNIT_SCOPE_UNAVAILABLE")
                      and "counterparty-service" in msg(b), (st, msg(b)[:300]))
                st, b = run_report("PIPELINE", who, base=pf_cp.base())
                check(f"... {who} PIPELINE /run is 502 UNIT_SCOPE_UNAVAILABLE naming counterparty-service",
                      st == 502 and msg(b).startswith("UNIT_SCOPE_UNAVAILABLE") and "counterparty-service" in msg(b),
                      (st, msg(b)[:300]))
            st, b = rows("PIPELINE", "credit.officer", base=pf_cp.base())
            check("... credit.officer PIPELINE still 200 BANKWIDE", st == 200 and b.get("scope") == "BANKWIDE",
                  (st, msg(b)[:200]))
        if up.get("dm-cp-dead"):
            for who in (P_Z1, P_R1RM):
                st, b = call("GET", "/api/decision-memory/status", actor=who, base=dm_cp.base())
                check(f"decision, counterparty list dead: {who}'s memory is 502 UNIT_SCOPE_UNAVAILABLE naming "
                      f"counterparty-service", st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b)
                      and "counterparty-service" in msg(b), (st, msg(b)[:300]))
            st, b = call("GET", "/api/decision-memory/status", actor="credit.officer", base=dm_cp.base())
            check("... credit.officer BANK_WIDE still 200", st == 200 and b["scope"]["level"] == "BANK_WIDE",
                  (st, msg(b)[:200]))
            st, b = call("GET", "/api/decision-memory/status", actor="rm.user", base=dm_cp.base())
            check("... rm.user OWN_BOOK still 200 (the own-book memory read is fail-soft by design)",
                  st == 200 and b["scope"]["level"] == "OWN_BOOK", (st, msg(b)[:200]))
            st, b = call("GET", "/api/opportunities/unit-book", actor=P_Z1, base=dm_cp.base())
            check("... the unit book is 502 UNIT_SCOPE_UNAVAILABLE naming counterparty-service",
                  st == 502 and "UNIT_SCOPE_UNAVAILABLE" in msg(b) and "counterparty-service" in msg(b),
                  (st, msg(b)[:300]))
    finally:
        for p, _ in privs2.values():
            p.stop()
    check("no read in block E wrote an audit event on a deal", audit_counts(refs) == trail_e)
    check("GET /origination/api/applications is byte-identical around block E", full_list() == list_e)

    # ---------------------------------------------------------------- F
    print("\n== F. Figures of record ==", flush=True)
    for ref in refs:
        check(f"{ref}: rating, pricing, capital, decisions, covenants, proposals, limits and application status are "
              f"byte-identical (the status, not the branchCode, which the suite itself moved and restored)",
              K.figures_of_record(ref) == before[ref], H.hint(canon(K.figures_of_record(ref)), canon(before[ref])))

    print("\n== A2. Shipped answers once the grants are restored ==", flush=True)
    restore_action_roles()
    after, after_bodies = snapshot_answers()
    check("rm.user OWN_BOOK and credit.officer BANKWIDE answers (whole answers, rows filtered to the fixture, the "
          "volatile fields scrubbed) are identical before and after the grants",
          after == shipped, H.hint(canon(after), canon(shipped)))
    no_unit_leak(after_bodies, "after the grants")


if __name__ == "__main__":
    main()
