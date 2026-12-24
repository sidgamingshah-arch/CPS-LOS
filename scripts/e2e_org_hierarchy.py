#!/usr/bin/env python3
"""
Org hierarchy I (week U1, lane f): org levels and org units, a branch on the deal and a home branch on the
counterparty, and the person-only branch reassignment.

  ORG_STRUCTURE/DEFAULT   the ordered levels (shipped HO / ZONE / REGION / BRANCH, illustrative, labels renamed through
                          NOMENCLATURE); a level in use keeps its position
  ORG_UNIT/<code>         {code, level, parent, name, active}: one root at the first level, an ACTIVE parent exactly one
                          level up, no cycle, a unit with active children cannot be retired, code == record key
  branchCode              on POST /origination/api/applications, homeBranchCode on POST /counterparty/api/counterparties:
                          optional; when stated an ACTIVE BRANCH-level unit (else 400), read strictly (502 when config
                          cannot be read); governed by FIELD_POLICY, whose shipped lists name no rule for them
  reassign                POST /origination/api/applications/{ref}/branch and /counterparty/api/counterparties/{id}/
                          home-branch {branchCode, reason}: a PERSON holding org-branch-reassign (CREDIT_HEAD, RM_HEAD),
                          with a reason; audited HUMAN with both codes; the RM of record unaffected
  ACTOR_ROLE orgUnit      optional; when present it names an ACTIVE unit

Nothing reads a branch for routing, pools, lists or scope this week, and the suite proves it: two deals that differ
only in their branch route to the same authority, rule, mode, exposure and pools, with identical figures of record;
the deal's exposure-norm preview and the deal / counterparty lists are byte-identical before and after a reassignment.
(The DoA ladder is read before and after too, as a control that no DoA pack was written: it takes no deal input, so it
is not evidence that routing ignores a branch.)

Sections:
  1. the seeded records and their payloads re-submitted (accepted); ORG_STRUCTURE refusals
  2. ORG_UNIT: a tree built through maker-checker, every refusal, the approval-time gate, ACTOR_ROLE orgUnit
  3. the create fields: accepted, null accepted, 400 for unknown / retired / non-BRANCH, nothing written on a refusal;
     3b. a REQUIRED FIELD_POLICY rule on each field, approved through maker-checker, is enforced (400 naming it,
     nothing written; an ACTIVE BRANCH passes), and the shipped records are restored and read back
  4. the reassign gate: 400 / 403 refusals (no actor, no reason, role-less person, RM, declared SERVICE, name-rule
     system principal, AI agent), the person's reassignment, its audit, 409 when unchanged, RM of record unchanged
  5. routing, routingBasis, DoA, pools, figures and lists byte-identical with and without a branch
  6. private boots (OS-assigned ports, every *_SERVICE_URL pinned): the rows-present migration proof for both new
     columns, and the 502 when config-service cannot be read
"""
import datetime
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GW = "http://localhost:8080"
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
MAKER, CHECKER = "config.admin", "config.checker"
SUITE = "e2e_org_hierarchy"


def call(method, path, body=None, actor="rm.user", timeout=90, base=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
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
    except Exception as e:  # connection refused / timeout on a private boot
        return 0, str(e)


def check(name, cond, detail=""):
    """Count and print one assertion; returns whether it held (so a case can stop on a failed precondition)."""
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")
    return bool(cond)


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        print(f"== {SUITE}: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def hint(a, b):
    """Where two canonical texts first differ (for a failure's detail line)."""
    a, b = str(a), str(b)
    i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
    return f"@{i}: ...{a[max(0, i - 120):i + 120]}... | ...{b[max(0, i - 120):i + 120]}..."


# ------------------------------------------------------------------ masters

def submit(mtype, key, payload, actor=MAKER):
    return call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor=actor)


def approve(rec_id, actor=CHECKER):
    return call("POST", f"/config/api/masters/records/{rec_id}/approve", actor=actor)


def reject(rec_id, actor=CHECKER):
    return call("POST", f"/config/api/masters/records/{rec_id}/reject", actor=actor)


def put(mtype, key, payload):
    st, rec = submit(mtype, key, payload)
    rec = must(st, rec, f"submit {mtype}/{key}")
    return must(*approve(rec["id"]), f"approve {mtype}/{key}")


def refused(label, st, b, status=400, needle=None):
    ok = st == status and (needle is None or needle.lower() in msg(b).lower())
    check(label, ok, f"HTTP {st} {msg(b)[:300]}")


def unit(code, level, parent, name=None, active=True):
    return {"code": code, "level": level, "parent": parent, "name": name or f"E2E {level.title()} {code}",
            "active": active}


def active_record(mtype, key):
    st, r = call("GET", f"/config/api/masters/{mtype}/{key}", actor=None)
    return r if st == 200 else None


SEED_STRUCTURE = {
    "levels": [{"code": "HO", "label": "Head office"}, {"code": "ZONE", "label": "Zone"},
               {"code": "REGION", "label": "Region"}, {"code": "BRANCH", "label": "Branch"}],
    "illustrative": True,
    "description": "Illustrative org levels: rename them through NOMENCLATURE, or author the bank's own levels as a "
                   "new version"}
SEED_ROOT = {"code": "HO", "level": "HO", "parent": None, "name": "Head office", "active": True, "illustrative": True}


def seed_actor(key, roles, kind=None, org_unit=None):
    payload = {"displayName": key, "roles": roles}
    if kind:
        payload["principalKind"] = kind
    if org_unit is not None:
        payload["orgUnit"] = org_unit
    return put("ACTOR_ROLE", key, payload)


# ------------------------------------------------------------------ deal fixtures (the exposure-norm suite's shape)

def line(v):
    return {"value": v, "sourceDocument": "org.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    per("FY2024", 4.0e9, 2.4e9, 0.65e9, 0.10e9, 5.0e9, 2.2e9, 0.6e9, 1.2e9, 0.40e9, 0.9e9, 2.5e9, 0.75e9),
    per("FY2023", 3.6e9, 2.2e9, 0.62e9, 0.11e9, 4.6e9, 2.0e9, 0.5e9, 1.2e9, 0.42e9, 0.95e9, 2.2e9, 0.68e9)]}
N = [0]


def cp_body(tag, home=None):
    N[0] += 1
    body = {"legalName": f"Org {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"ORG{tag}{SUF}{N[0]}",
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": f"E2E_ORG_{SUF}", "country": "IN",
            "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False}
    if home is not None:
        body["homeBranchCode"] = home
    return body


def app_body(cp, amount, branch=None):
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
            "requestedAmount": amount, "currency": "INR", "tenorMonths": 48, "purpose": "capex",
            "collateralType": "CASH", "collateralValue": amount, "secured": True}
    if branch is not None:
        body["branchCode"] = branch
    return body


def rate(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"), f"spread {ref}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"spread confirm {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def figures_of_record(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}", actor=None)
    s = s if st == 200 and isinstance(s, dict) else {}
    return canon({"rating": s.get("rating"), "pricing": s.get("pricing"), "capital": s.get("capital")})


def scrub(o, subs):
    """Canonical JSON with each deal-specific spelling replaced by a placeholder, and ids / instants blanked."""
    t = canon(o)
    for a, b in subs:
        t = re.sub(r"(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9])", b, t)
    t = re.sub(r'"(id|decisionId|counterpartyId|applicationId|ratingId|pricingId|createdAt|updatedAt|decidedAt|routedAt|occurredAt|at|dueAt|slaDueAt|startedAt|'
               r'completedAt|assignedAt|enteredAt|version)": ("[^"]*"|-?[0-9.]+|null)', r'"\1": "_"', t)
    t = re.sub(r"\b(FAC|COLLATERAL|SUB|LIM|TSK)-[A-Z0-9]+\b", r"\1-_", t)   # child references minted per deal
    t = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z?", "_T_", t)
    return t


def audit_of(svc, subject_type, subject_id, event):
    st, ev = call("GET", f"/{svc}/api/audit?subjectType={subject_type}&subjectId={subject_id}&eventType={event}",
                  actor=None)
    return ev if st == 200 and isinstance(ev, list) else []


# ------------------------------------------------------------------ private boots

def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


SERVICE_URLS = ["CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL", "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL",
                "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL", "COPILOT_SERVICE_URL", "LIMIT_SERVICE_URL",
                "WORKFLOW_SERVICE_URL", "AICAM_SERVICE_URL", "FINEXTRACT_SERVICE_URL", "AUTOSCORING_SERVICE_URL"]


class Private:
    """One service jar on an OS-assigned port, its own data dir, every *_SERVICE_URL pinned to a released port."""

    def __init__(self, svc, datadir, scratch):
        self.svc, self.datadir, self.scratch = svc, datadir, scratch
        self.port, self.dead = free_port(), free_port()
        self.p = None

    def boot(self, label, target=None, extra=None):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
        env.update({"SERVER_PORT": str(self.port), "HELIX_DATA_DIR": self.datadir, "HELIX_LLM_PROVIDER": "none",
                    **{k: f"http://127.0.0.1:{self.dead}" for k in SERVICE_URLS}})
        args = ["java", "-Xmx384m", "-XX:+UseSerialGC", "-jar", f"{ROOT}/{self.svc}/target/{self.svc}.jar"]
        if target:
            args.append(f"--spring.flyway.target={target}")
        args += extra or []
        self.log = f"{self.scratch}/{self.svc}-{label}.log"
        self.lf = open(self.log, "w")
        self.p = subprocess.Popen(args, stdout=self.lf, stderr=subprocess.STDOUT, cwd=self.scratch, env=env)
        deadline = time.time() + 240
        while time.time() < deadline and self.p.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/actuator/health", timeout=3) as r:
                    if r.status == 200:
                        return True
            except Exception:
                time.sleep(1.5)
        return False

    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        if self.p is None:
            return
        self.p.terminate()
        try:
            self.p.wait(timeout=60)
        except Exception:
            self.p.kill()
        self.lf.close()
        self.p = None


def columns(db, table):
    con = sqlite3.connect(db)
    try:
        return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    finally:
        con.close()


def flyway_ok(db, version):
    con = sqlite3.connect(db)
    try:
        return [r[0] for r in con.execute(
            "SELECT success FROM flyway_schema_history WHERE version = ?", (version,))] == [1]
    finally:
        con.close()


def flyway_head(db):
    con = sqlite3.connect(db)
    try:
        vs = [r[0] for r in con.execute("SELECT version FROM flyway_schema_history WHERE success = 1") if r[0]]
        return max(vs, key=lambda v: tuple(int(x) for x in v.split("."))) if vs else None
    finally:
        con.close()


def rows(db, table, cols):
    con = sqlite3.connect(db)
    try:
        q = ", ".join(f'"{c}"' for c in cols)
        return con.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
    finally:
        con.close()


def migration_proof(svc, dbname, table, column, floor, version, live_dir, get_path):
    """Build a store at the floor, populate it with the shared stack's rows, boot at the head: the column is added,
    every pre-existing column of every row is unchanged, and the new column is NULL on every row."""
    print(f"\n-- {svc}: V{version} over populated rows (floor V{floor}) --")
    jar = f"{ROOT}/{svc}/target/{svc}.jar"
    live_db = os.path.join(live_dir, dbname)
    if not os.path.exists(jar) or not os.path.exists(live_db):
        check(f"{svc}: the jar and the shared stack's {dbname} are present", False, f"{jar} / {live_db}")
        return
    scratch = tempfile.mkdtemp(prefix=f"helix-org-{svc}-")
    datadir = f"{scratch}/data"
    os.makedirs(datadir)
    db = os.path.join(datadir, dbname)
    priv = Private(svc, datadir, scratch)
    try:
        priv.boot("floor", target=floor)   # this jar's entities name the new column, so a startup read may exit:
        priv.stop()                          # the store's Flyway history is what decides the floor was built
        built = os.path.exists(db) and flyway_head(db) == floor
        check(f"{svc}: a private store is built with its schema held at V{floor}", built,
              f"head {flyway_head(db) if os.path.exists(db) else None}; see {priv.log}")
        if not built:
            return
        floor_cols = columns(db, table)
        check(f"{svc}: at V{floor} {table} has no {column} column", column not in floor_cols, str(floor_cols))
        con = sqlite3.connect(db)
        try:
            src = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
            live_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            common = [c for c in floor_cols if c in live_cols]
            q = ", ".join(f'"{c}"' for c in common)
            data = src.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
            src.close()
            con.executemany(f"INSERT INTO {table} ({q}) VALUES ({', '.join('?' for _ in common)})", data)
            con.commit()
        finally:
            con.close()
        before = rows(db, table, floor_cols)
        check(f"{svc}: the floor store is POPULATED ({len(before)} {table} row(s) copied from the shared stack)",
              len(before) > 0, str(len(before)))
        up = priv.boot("head")
        try:
            check(f"{svc}: the populated store boots at the head", up, f"see {priv.log}")
            if not up:
                return
            check(f"{svc}: V{version} is in the Flyway history, applied successfully", flyway_ok(db, version))
            head_cols = columns(db, table)
            check(f"{svc}: {table}.{column} exists after V{version}", column in head_cols, str(head_cols))
            after = rows(db, table, floor_cols)
            check(f"{svc}: every row keeps every pre-existing column byte-identical ({len(after)} rows)",
                  before == after, f"{len(before)} vs {len(after)}")
            nulls = rows(db, table, [column])
            check(f"{svc}: {column} is NULL on every pre-existing row", all(r[0] is None for r in nulls),
                  str(nulls[:5]))
            ref = get_path(db)
            st, b = call("GET", ref, actor=None, base=priv.base())
            key = "branchCode" if column == "branch_code" else "homeBranchCode"
            check(f"{svc}: a pre-existing row reads through the API with no {key} key (null is left out)",
                  st == 200 and isinstance(b, dict) and key not in b, f"HTTP {st} {str(b)[:200]}")
        finally:
            priv.stop()
    finally:
        priv.stop()
        shutil.rmtree(scratch, ignore_errors=True)


def config_down_proof(svc, path, body, field):
    """A private service whose config-service is unreachable (the RBAC posture set fail-open on this boot only, so the
    create reaches the branch read): a stated branch is 502, never accepted unchecked."""
    scratch = tempfile.mkdtemp(prefix=f"helix-org-502-{svc}-")
    datadir = f"{scratch}/data"
    os.makedirs(datadir)
    priv = Private(svc, datadir, scratch)
    try:
        up = priv.boot("config-down", extra=["--helix.rbac.fail-closed-default=false"])
        check(f"{svc}: a private service boots with config-service unreachable", up, f"see {priv.log}")
        if not up:
            return
        st, b = call("POST", path, body, actor="rm.user", base=priv.base())
        check(f"{svc}: {field} stated while config-service cannot be read is 502 (never accepted unchecked)",
              st == 502, f"HTTP {st} {msg(b)[:200]}")
        # The control: the same create with no branch on the same boot is not 502, so the 502 is the branch read's.
        st0, b0 = call("POST", path, {k: v for k, v in body.items() if k != field}, actor="rm.user", base=priv.base())
        check(f"{svc}: ... and the same create with no {field} on that boot is not 502 (the 502 is the branch read)",
              st0 != 502, f"HTTP {st0} {msg(b0)[:200]}")
    finally:
        priv.stop()
        shutil.rmtree(scratch, ignore_errors=True)


# ================================================================== main

FP_TTL_WAIT = 6.5   # the services cache FIELD_POLICY for 5 s (helix.fieldpolicy.cache-ttl-seconds)


def field_policy_rule_case(branch, cp_for_deal):
    """A FIELD_POLICY rule on branchCode / homeBranchCode is ENFORCED by the create endpoints, not merely absent from the
    shipped lists: a REQUIRED rule is approved on each form through maker-checker, a create without the field is 400
    naming the rule's label and writes nothing, a create with an ACTIVE BRANCH passes. The shipped records are
    restored in finally (their previous payload approved again, maker != checker) and read back byte-identical, so
    later suites see the shipped posture."""
    print("\n== 3b. A FIELD_POLICY rule on the branch fields is enforced by the create endpoints ==")
    cases = (("ORIGINATION_APPLICATION", "branchCode", f"E2E branch {SUF}"),
             ("COUNTERPARTY_ONBOARDING", "homeBranchCode", f"E2E home branch {SUF}"))
    shipped = {}
    for form, _, _ in cases:
        payload = (active_record("FIELD_POLICY", form) or {}).get("payload")
        ok = isinstance(payload, dict) and isinstance(payload.get("fields"), list) and len(payload["fields"]) > 0
        shipped[form] = payload if ok else None
    if not check("both forms' shipped FIELD_POLICY records are read (non-empty field lists), so they can be restored",
                 all(v is not None for v in shipped.values()), {k: v is not None for k, v in shipped.items()}):
        return
    changed = []
    try:
        for form, field, label in cases:
            payload = json.loads(json.dumps(shipped[form]))
            payload["fields"] = [f for f in payload["fields"] if f.get("field") != field] + [
                {"field": field, "label": label, "required": True}]
            st, sub = submit("FIELD_POLICY", form, payload)
            if not check(f"{form}: a REQUIRED rule on {field} is submitted (maker {MAKER})", st == 200,
                         f"HTTP {st} {msg(sub)[:200]}"):
                return
            st, ap = approve(sub["id"])
            if st != 200:
                reject(sub["id"])
            else:
                changed.append(form)
            if not check(f"{form}: and approved by a different person (checker {CHECKER}), ACTIVE",
                         st == 200 and (ap or {}).get("status") == "ACTIVE" and (ap or {}).get("maker") == MAKER
                         and (ap or {}).get("checker") == CHECKER, f"HTTP {st} {msg(ap)[:200]}"):
                return
        time.sleep(FP_TTL_WAIT)

        # The application form: branchCode required.
        st, apps0 = call("GET", "/origination/api/applications", actor=None)
        n0 = len(apps0 or [])
        st, b = call("POST", "/origination/api/applications", app_body(cp_for_deal, 2.0e7))
        check("ORIGINATION_APPLICATION: a create without branchCode is 400 naming the rule "
              f"('{cases[0][2]} is required')",
              st == 400 and "Field policy [ORIGINATION_APPLICATION]" in msg(b) and f"{cases[0][2]} is required" in msg(b),
              f"HTTP {st} {msg(b)[:300]}")
        st, b = call("POST", "/origination/api/applications", {**app_body(cp_for_deal, 2.0e7), "branchCode": None})
        check("ORIGINATION_APPLICATION: an explicit null branchCode is refused the same way (400)",
              st == 400 and f"{cases[0][2]} is required" in msg(b), f"HTTP {st} {msg(b)[:300]}")
        st, apps1 = call("GET", "/origination/api/applications", actor=None)
        check("ORIGINATION_APPLICATION: the refused creates wrote nothing", st == 200 and len(apps1 or []) == n0,
              f"{n0} -> {len(apps1 or [])}")
        st, ok_app = call("POST", "/origination/api/applications", app_body(cp_for_deal, 2.0e7, branch=branch))
        check("ORIGINATION_APPLICATION: a create with an ACTIVE BRANCH passes the rule and records it",
              st == 200 and (ok_app or {}).get("branchCode") == branch, f"HTTP {st} {msg(ok_app)[:300]}")

        # The onboarding form: homeBranchCode required.
        st, cps0 = call("GET", "/counterparty/api/counterparties", actor=None)
        c0 = len(cps0 or [])
        st, b = call("POST", "/counterparty/api/counterparties", cp_body("FP"))
        check("COUNTERPARTY_ONBOARDING: a create without homeBranchCode is 400 naming the rule "
              f"('{cases[1][2]} is required')",
              st == 400 and "Field policy [COUNTERPARTY_ONBOARDING]" in msg(b) and f"{cases[1][2]} is required" in msg(b),
              f"HTTP {st} {msg(b)[:300]}")
        st, cps1 = call("GET", "/counterparty/api/counterparties", actor=None)
        check("COUNTERPARTY_ONBOARDING: the refused create wrote nothing", st == 200 and len(cps1 or []) == c0,
              f"{c0} -> {len(cps1 or [])}")
        st, ok_cp = call("POST", "/counterparty/api/counterparties", cp_body("FP", home=branch))
        check("COUNTERPARTY_ONBOARDING: a create with an ACTIVE BRANCH passes the rule and records it",
              st == 200 and (ok_cp or {}).get("homeBranchCode") == branch, f"HTTP {st} {msg(ok_cp)[:300]}")
    finally:
        for form in changed:
            st, sub = submit("FIELD_POLICY", form, shipped[form])
            st2, ap = approve(sub["id"]) if st == 200 else (st, sub)
            check(f"{form}: the shipped FIELD_POLICY payload is approved again (maker {MAKER}, checker {CHECKER})",
                  st == 200 and st2 == 200, f"HTTP {st} / {st2} {msg(ap)[:200]}")
        if changed:
            time.sleep(FP_TTL_WAIT)
            for form in changed:
                now = (active_record("FIELD_POLICY", form) or {}).get("payload")
                check(f"{form}: the ACTIVE FIELD_POLICY reads back byte-identical to the shipped payload",
                      now is not None and canon(now) == canon(shipped[form]), hint(canon(now), canon(shipped[form])))
            if "ORIGINATION_APPLICATION" in changed:
                st, b = call("POST", "/origination/api/applications", app_body(cp_for_deal, 2.0e7))
                check("restored: a create without branchCode passes the policy again (200, no key)",
                      st == 200 and "branchCode" not in (b or {}), f"HTTP {st} {msg(b)[:200]}")
            if "COUNTERPARTY_ONBOARDING" in changed:
                st, b = call("POST", "/counterparty/api/counterparties", cp_body("FPR"))
                check("restored: a create without homeBranchCode passes the policy again (200, no key)",
                      st == 200 and "homeBranchCode" not in (b or {}), f"HTTP {st} {msg(b)[:200]}")


def main():
    print(f"== {SUITE} ({SUF}) ==")

    # ---------------------------------------------------------------- 1
    print("\n== 1. The seeded records, re-submitted, and the ORG_STRUCTURE refusals ==")
    s = active_record("ORG_STRUCTURE", "DEFAULT")
    check("ORG_STRUCTURE/DEFAULT is ACTIVE", s is not None)
    s_payload = (s or {}).get("payload") or {}
    check("its levels are HO / ZONE / REGION / BRANCH with the shipped English labels",
          [(l.get("code"), l.get("label")) for l in s_payload.get("levels", [])]
          == [("HO", "Head office"), ("ZONE", "Zone"), ("REGION", "Region"), ("BRANCH", "Branch")],
          str(s_payload.get("levels")))
    check("ORG_STRUCTURE/DEFAULT is marked illustrative", s_payload.get("illustrative") is True)
    ho = active_record("ORG_UNIT", "HO")
    check("ORG_UNIT/HO is ACTIVE, the root at level HO, illustrative",
          ho is not None and (ho.get("payload") or {}).get("level") == "HO"
          and (ho.get("payload") or {}).get("parent") is None and (ho.get("payload") or {}).get("illustrative") is True,
          str(ho))
    # The seeder does not validate: re-submit the seeded payloads verbatim through the gate and approve them (the
    # approval runs the gate again). Each run therefore adds an identical ACTIVE version of each seeded record.
    for mtype, key, payload in (("ORG_STRUCTURE", "DEFAULT", s_payload), ("ORG_UNIT", "HO", (ho or {}).get("payload"))):
        st, rec = submit(mtype, key, payload)
        check(f"the seeded {mtype}/{key} payload, re-submitted through the API, is accepted", st == 200,
              f"HTTP {st} {msg(rec)[:200]}")
        if st == 200:
            st2, rec2 = approve(rec["id"])
            check(f"... and passes the checker's gate too (approved as v{(rec2 or {}).get('version')})", st2 == 200,
                  f"HTTP {st2} {msg(rec2)[:200]}")
    check("the shipped payloads equal the suite's copy of the seed",
          canon(s_payload) == canon(SEED_STRUCTURE) and canon((ho or {}).get("payload")) == canon(SEED_ROOT),
          f"{canon(s_payload)} / {canon((ho or {}).get('payload'))}")

    good = SEED_STRUCTURE["levels"]
    refused("ORG_STRUCTURE under another record key is 400", *submit("ORG_STRUCTURE", "OTHER", SEED_STRUCTURE),
            needle="keyed DEFAULT")
    refused("ORG_STRUCTURE without levels is 400", *submit("ORG_STRUCTURE", "DEFAULT", {}), needle="levels is required")
    refused("ORG_STRUCTURE with one level is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": [{"code": "BRANCH", "label": "Branch"}]}), needle="2 to 10")
    refused("ORG_STRUCTURE with a level listed twice is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": good + [{"code": "ZONE", "label": "Zone again"}]}),
            needle="listed twice")
    refused("ORG_STRUCTURE without BRANCH is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": good[:3]}), needle="must include BRANCH")
    refused("ORG_STRUCTURE with BRANCH first is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": [good[3]] + good[:3]}), needle="cannot be the first")
    refused("ORG_STRUCTURE with an unknown field is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": good, "routing": True}), needle="'routing' is not a field")
    refused("ORG_STRUCTURE with a markup label is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": [{"code": "HO", "label": "<b>HO</b>"}] + good[1:]}),
            needle="plain text")

    # ---------------------------------------------------------------- 2
    print("\n== 2. ORG_UNIT: a tree through maker-checker, every refusal, the approval-time gate, ACTOR_ROLE orgUnit ==")
    Z, R, R2, B, B2, B3 = (f"E2EZ{SUF}", f"E2ER{SUF}", f"E2ES{SUF}", f"E2EB{SUF}", f"E2EC{SUF}", f"E2ED{SUF}")
    put("ORG_UNIT", Z, unit(Z, "ZONE", "HO"))
    put("ORG_UNIT", R, unit(R, "REGION", Z))
    put("ORG_UNIT", R2, unit(R2, "REGION", Z))
    put("ORG_UNIT", B, unit(B, "BRANCH", R))
    put("ORG_UNIT", B2, unit(B2, "BRANCH", R))
    tree = {k: (active_record("ORG_UNIT", k) or {}).get("payload") or {} for k in (Z, R, R2, B, B2)}
    check("a ZONE under HO, two REGIONs under it and two BRANCHes under one REGION read back ACTIVE as approved",
          [(tree[k].get("level"), tree[k].get("parent"), tree[k].get("active")) for k in (Z, R, R2, B, B2)]
          == [("ZONE", "HO", True), ("REGION", Z, True), ("REGION", Z, True), ("BRANCH", R, True), ("BRANCH", R, True)],
          str(tree))

    refused("ORG_UNIT whose code differs from its record key is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EY{SUF}", "BRANCH", R)), needle="must equal the record key")
    refused("ORG_UNIT with a lower-case record key is 400",
            *submit("ORG_UNIT", f"e2ex{SUF}", unit(f"e2ex{SUF}", "BRANCH", R)), needle="unit code")
    refused("a second root (a unit at the first level) is 400",
            *submit("ORG_UNIT", f"E2EH{SUF}", unit(f"E2EH{SUF}", "HO", None)), needle="one root")
    refused("a root with a parent is 400",
            *submit("ORG_UNIT", f"E2EH{SUF}", unit(f"E2EH{SUF}", "HO", Z)), needle="has no parent")
    refused("a non-root unit without a parent is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "BRANCH", None)), needle="needs a parent")
    refused("a parent that is not an ACTIVE unit is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "BRANCH", f"E2ENONE{SUF}")),
            needle="not an ACTIVE org unit")
    refused("a parent two levels up (a BRANCH under a ZONE) is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "BRANCH", Z)), needle="exactly one level up")
    refused("a parent at the same level (a REGION under a REGION) is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "REGION", R)), needle="exactly one level up")
    refused("an unknown level is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "DESK", R)), needle="not a level")
    refused("a unit that is its own parent is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", unit(f"E2EX{SUF}", "BRANCH", f"E2EX{SUF}")), needle="own parent")
    # A parent must sit exactly one level up, so levels strictly deepen and no cycle can pass that rule; the cycle walk
    # in the validator is a second net. This proves the attempt is refused, by the level rule.
    refused("a cycle attempt (the ZONE re-parented under its own BRANCH descendant) is 400, by the level rule",
            *submit("ORG_UNIT", Z, unit(Z, "ZONE", B)), needle="exactly one level up")
    refused("a unit with an unknown field is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", {**unit(f"E2EX{SUF}", "BRANCH", R), "pool": "X"}), needle="not a field")
    refused("a unit without active is 400",
            *submit("ORG_UNIT", f"E2EX{SUF}", {k: v for k, v in unit(f"E2EX{SUF}", "BRANCH", R).items() if k != "active"}),
            needle="active is required")
    refused("retiring a unit with ACTIVE children is 400", *submit("ORG_UNIT", R, unit(R, "REGION", Z, active=False)),
            needle="ACTIVE child")
    refused("moving a unit with ACTIVE children to another level is 400",
            *submit("ORG_UNIT", R, unit(R, "ZONE", "HO")), needle="no longer be exactly one level below")
    refused("ORG_STRUCTURE that removes ZONE while units use it is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": [good[0], good[2], good[3]]}), needle="in use")
    refused("ORG_STRUCTURE that moves a level in use is 400",
            *submit("ORG_STRUCTURE", "DEFAULT", {"levels": [good[0], good[2], good[1], good[3]]}), needle="in use")
    st, rec = submit("ORG_STRUCTURE", "DEFAULT", {"levels": good + [{"code": "DESK", "label": "Desk"}]})
    check("ORG_STRUCTURE adding a level below the ones in use is accepted (then rejected: the shipped levels stand)",
          st == 200, f"HTTP {st} {msg(rec)[:200]}")
    if st == 200:
        reject(rec["id"])
    # Retire a leaf branch: accepted (no children). It is then refused as a branch on create (section 3).
    put("ORG_UNIT", B2, unit(B2, "BRANCH", R, active=False))
    st, b2 = call("GET", "/config/api/masters/ORG_UNIT", actor=None)
    b2_lines = [r for r in (b2 or []) if r.get("recordKey") == B2]
    check("a BRANCH with no children is retired through maker-checker (its ACTIVE line reads active false)",
          len(b2_lines) == 1 and (b2_lines[0].get("payload") or {}).get("active") is False, str(b2_lines)[:300])
    # The approval-time gate: a unit whose parent was retired while it sat in the queue cannot go ACTIVE.
    st, pend = submit("ORG_UNIT", B3, unit(B3, "BRANCH", R2))
    pend = must(st, pend, "submit a branch under the second region")
    put("ORG_UNIT", R2, unit(R2, "REGION", Z, active=False))
    st, b = approve(pend["id"])
    refused("a pending unit whose parent was retired meanwhile is refused at approval (400)", st, b,
            needle="not an ACTIVE org unit")
    reject(pend["id"])

    refused("ACTOR_ROLE naming an unknown orgUnit is 400",
            *submit("ACTOR_ROLE", f"e2e.orgunit.{SUF}", {"displayName": "x", "roles": ["RM"], "orgUnit": f"E2ENONE{SUF}"}),
            needle="not an ACTIVE org unit")
    refused("ACTOR_ROLE naming a retired orgUnit is 400",
            *submit("ACTOR_ROLE", f"e2e.orgunit.{SUF}", {"displayName": "x", "roles": ["RM"], "orgUnit": B2}),
            needle="not an ACTIVE org unit")
    refused("ACTOR_ROLE with a non-code orgUnit is 400",
            *submit("ACTOR_ROLE", f"e2e.orgunit.{SUF}", {"displayName": "x", "roles": ["RM"], "orgUnit": 7}),
            needle="org unit code")
    rec = seed_actor(f"e2e.orgunit.{SUF}", ["RM"], org_unit=B)
    check("ACTOR_ROLE naming an ACTIVE orgUnit is approved, the key kept",
          (rec.get("payload") or {}).get("orgUnit") == B, str(rec.get("payload")))
    refused("retiring a unit that an ACTIVE ACTOR_ROLE names as its orgUnit is 400",
            *submit("ORG_UNIT", B, unit(B, "BRANCH", R, active=False)), needle="ACTOR_ROLE")

    # ---------------------------------------------------------------- 3
    print("\n== 3. The create fields: branchCode / homeBranchCode ==")
    for form, field in (("ORIGINATION_APPLICATION", "branchCode"), ("COUNTERPARTY_ONBOARDING", "homeBranchCode")):
        fp = active_record("FIELD_POLICY", form)
        fields = [f.get("field") for f in ((fp or {}).get("payload") or {}).get("fields", [])] if fp else []
        check(f"the shipped FIELD_POLICY {form} names no rule for {field} (an unlisted field carries no rule)",
              field not in fields, str(fields))
    st, cps_before = call("GET", "/counterparty/api/counterparties", actor=None)
    n_cp = len(cps_before or [])
    for label, code, needle in (("an unknown code", f"E2ENONE{SUF}", "not an org unit"),
                                ("a retired branch", B2, "retired"), ("a REGION", R, "not BRANCH"),
                                ("the head office", "HO", "not BRANCH"), ("a malformed code", "a b", "not a unit code")):
        st, b = call("POST", "/counterparty/api/counterparties", cp_body("bad", home=code))
        refused(f"homeBranchCode {label} is 400", st, b, needle=needle)
    st, cps_mid = call("GET", "/counterparty/api/counterparties", actor=None)
    check("nothing was written by a refused counterparty create", len(cps_mid or []) == n_cp,
          f"{n_cp} -> {len(cps_mid or [])}")
    st, cp_a = call("POST", "/counterparty/api/counterparties", cp_body("A", home=" " + B.lower() + " "))
    cp_a = must(st, cp_a, "counterparty with a home branch")
    check("homeBranchCode naming an ACTIVE BRANCH is accepted, normalised", cp_a.get("homeBranchCode") == B,
          str(cp_a.get("homeBranchCode")))
    st, cp_b = call("POST", "/counterparty/api/counterparties", cp_body("B"))
    cp_b = must(st, cp_b, "counterparty without a home branch")
    check("a counterparty with no homeBranchCode is accepted, and its JSON carries no homeBranchCode key",
          "homeBranchCode" not in cp_b, str(sorted(cp_b)[:5]))
    st, cp_n = call("POST", "/counterparty/api/counterparties", {**cp_body("N"), "homeBranchCode": None})
    check("an explicit null homeBranchCode is accepted", st == 200 and "homeBranchCode" not in (cp_n or {}),
          f"HTTP {st} {msg(cp_n)[:200]}")

    st, apps_before = call("GET", "/origination/api/applications", actor=None)
    n_app = len(apps_before or [])
    for label, code, needle in (("an unknown code", f"E2ENONE{SUF}", "not an org unit"),
                                ("a retired branch", B2, "retired"), ("a ZONE", Z, "not BRANCH"),
                                ("the head office", "HO", "not BRANCH")):
        st, b = call("POST", "/origination/api/applications", app_body(cp_a, 5.0e7, branch=code))
        refused(f"branchCode {label} is 400", st, b, needle=needle)
    st, apps_mid = call("GET", "/origination/api/applications", actor=None)
    check("nothing was written by a refused application create", len(apps_mid or []) == n_app,
          f"{n_app} -> {len(apps_mid or [])}")
    st, app_a = call("POST", "/origination/api/applications", app_body(cp_a, 5.0e7, branch=B))
    app_a = must(st, app_a, "application with a branch")
    check("branchCode naming an ACTIVE BRANCH is accepted and recorded", app_a.get("branchCode") == B,
          str(app_a.get("branchCode")))
    st, app_b = call("POST", "/origination/api/applications", app_body(cp_b, 5.0e7))
    app_b = must(st, app_b, "application without a branch")
    check("an application with no branchCode is accepted, and its JSON carries no branchCode key",
          "branchCode" not in app_b, str(sorted(app_b)[:5]))
    st, app_n = call("POST", "/origination/api/applications", {**app_body(cp_n, 1.0e6), "branchCode": None})
    check("an explicit null branchCode is accepted", st == 200 and "branchCode" not in (app_n or {}),
          f"HTTP {st} {msg(app_n)[:200]}")
    ref_a, ref_b = app_a["reference"], app_b["reference"]
    field_policy_rule_case(B, cp_a)

    # ---------------------------------------------------------------- 4
    print("\n== 4. The reassign gate ==")
    head = f"e2e.orghead.{SUF}"
    rmhead = f"e2e.orgrmhead.{SUF}"
    svc_p = f"e2e.orgsvc.{SUF}"
    ai_p = f"e2e.orgai.{SUF}"
    seed_actor(head, ["CREDIT_HEAD"])
    seed_actor(rmhead, ["RM_HEAD"])
    seed_actor(svc_p, ["CREDIT_HEAD"], kind="SERVICE")
    seed_actor(ai_p, ["CREDIT_HEAD", "AI_AGENT"])
    time.sleep(6)   # the services' ACTOR_ROLE directory cache (5 s)
    st, mid_cp = call("GET", f"/counterparty/api/counterparties/{cp_b['id']}", actor=None)
    rm_before = (mid_cp or {}).get("rmId")
    st, app_before_json = call("GET", f"/origination/api/applications/{ref_b}", actor=None)
    status_before = (app_before_json or {}).get("status")
    for svc_label, path in (("deal", f"/origination/api/applications/{ref_b}/branch"),
                            ("counterparty", f"/counterparty/api/counterparties/{cp_b['id']}/home-branch")):
        body = {"branchCode": B, "reason": "Relationship moved to the branch"}
        refused(f"{svc_label}: no X-Actor is 400", *call("POST", path, body, actor=None), needle="X-Actor")
        refused(f"{svc_label}: no reason is 400", *call("POST", path, {"branchCode": B}, actor=head),
                needle="reason is required")
        refused(f"{svc_label}: a blank reason is 400", *call("POST", path, {"branchCode": B, "reason": "  "}, actor=head),
                needle="reason is required")
        refused(f"{svc_label}: no branchCode is 400", *call("POST", path, {"reason": "x"}, actor=head),
                needle="branchCode is required")
        refused(f"{svc_label}: a person with no role is 403", *call("POST", path, body, actor=f"e2e.nobody.{SUF}"),
                status=403, needle="org-branch-reassign")
        refused(f"{svc_label}: an RM is 403", *call("POST", path, body, actor="rm.user"), status=403,
                needle="org-branch-reassign")
        refused(f"{svc_label}: a declared SERVICE principal holding CREDIT_HEAD is 403", *call("POST", path, body, actor=svc_p),
                status=403, needle="person's act")
        refused(f"{svc_label}: a system.* principal is 403", *call("POST", path, body, actor="system.decision-service"),
                status=403, needle="person's act")
        refused(f"{svc_label}: an AI agent holding CREDIT_HEAD is 403", *call("POST", path, body, actor=ai_p),
                status=403, needle="person's act")
        refused(f"{svc_label}: a REGION as the target is 400", *call("POST", path, {"branchCode": R, "reason": "x"},
                                                                      actor=head), needle="not BRANCH")
        refused(f"{svc_label}: a retired branch as the target is 400",
                *call("POST", path, {"branchCode": B2, "reason": "x"}, actor=head), needle="retired")
    st, ev = call("GET", f"/origination/api/applications/{ref_b}", actor=None)
    check("no refusal wrote the deal's branch", "branchCode" not in (ev or {}), str((ev or {}).get("branchCode")))

    # Section 5's "before" reads are taken here, before the deal gains its branch.
    st, norms_before = call("GET", f"/decision/api/decisions/{ref_b}/exposure-norms", actor=None)
    st_lb, ladder_before = call("GET", "/decision/api/decisions/doa/ladder?jurisdiction=IN-RBI", actor=None)
    st, apps_list_before = call("GET", "/origination/api/applications", actor=None)
    st, cps_list_before = call("GET", "/counterparty/api/counterparties", actor=None)

    st, r1 = call("POST", f"/origination/api/applications/{ref_b}/branch",
                  {"branchCode": B.lower(), "reason": "Relationship moved to the branch"}, actor=head)
    check("a CREDIT_HEAD person reassigns the deal's branch (none stated -> the branch)",
          st == 200 and r1.get("branchCode") == B and r1.get("previousBranchCode") is None
          and r1.get("reassignedBy") == head, f"HTTP {st} {msg(r1)[:200]}")
    st, after = call("GET", f"/origination/api/applications/{ref_b}", actor=None)
    check("the deal now records the branch", (after or {}).get("branchCode") == B, str((after or {}).get("branchCode")))
    check("the deal's status is unchanged by the reassignment", (after or {}).get("status") == status_before,
          f"{status_before} -> {(after or {}).get('status')}")
    ev = audit_of("origination", "Application", ref_b, "APPLICATION_BRANCH_REASSIGNED")
    check("the reassignment is audited HUMAN, by the person, with both codes and the reason",
          len(ev) == 1 and ev[0].get("actorType") == "HUMAN" and ev[0].get("actor") == head
          and (ev[0].get("detail") or {}).get("branchCode") == B
          and (ev[0].get("detail") or {}).get("previousBranchCode") == ""
          and (ev[0].get("detail") or {}).get("reason") == "Relationship moved to the branch", str(ev)[:400])
    refused("the same branch again is 409 BRANCH_UNCHANGED",
            *call("POST", f"/origination/api/applications/{ref_b}/branch", {"branchCode": B, "reason": "again"},
                  actor=head), status=409, needle="BRANCH_UNCHANGED")
    st, r2 = call("POST", f"/counterparty/api/counterparties/{cp_b['id']}/home-branch",
                  {"branchCode": B, "reason": "Account opened at the branch"}, actor=rmhead)
    check("an RM_HEAD person reassigns the counterparty's home branch",
          st == 200 and r2.get("branchCode") == B and r2.get("previousBranchCode") is None, f"HTTP {st} {msg(r2)[:200]}")
    st, cpx = call("GET", f"/counterparty/api/counterparties/{cp_b['id']}", actor=None)
    check("the counterparty records the home branch, and its RM of record is unchanged",
          (cpx or {}).get("homeBranchCode") == B and (cpx or {}).get("rmId") == rm_before,
          f"{(cpx or {}).get('homeBranchCode')} / {rm_before} -> {(cpx or {}).get('rmId')}")
    ev = audit_of("counterparty", "Counterparty", cp_b["reference"], "COUNTERPARTY_HOME_BRANCH_REASSIGNED")
    check("the home-branch reassignment is audited HUMAN with both codes",
          len(ev) == 1 and ev[0].get("actorType") == "HUMAN" and ev[0].get("actor") == rmhead
          and (ev[0].get("detail") or {}).get("branchCode") == B, str(ev)[:400])
    refused("the same home branch again is 409 BRANCH_UNCHANGED",
            *call("POST", f"/counterparty/api/counterparties/{cp_b['id']}/home-branch",
                  {"branchCode": B, "reason": "again"}, actor=rmhead), status=409, needle="BRANCH_UNCHANGED")
    refused("an unknown counterparty is 404",
            *call("POST", "/counterparty/api/counterparties/999999999/home-branch", {"branchCode": B, "reason": "x"},
                  actor=head), status=404)
    refused("an unknown application is 404",
            *call("POST", f"/origination/api/applications/APP-NONE-{SUF}/branch", {"branchCode": B, "reason": "x"},
                  actor=head), status=404)

    # ---------------------------------------------------------------- 5
    print("\n== 5. Routing, routingBasis, DoA, pools, figures and lists are byte-identical with and without a branch ==")
    st, norms_after = call("GET", f"/decision/api/decisions/{ref_b}/exposure-norms", actor=None)
    check("the exposure-norm routing preview of the deal is byte-identical before and after its branch",
          st == 200 and canon(norms_before) == canon(norms_after), f"HTTP {st}")
    # A CONTROL, not evidence about routing: the ladder takes a jurisdiction and no deal, so it cannot see a branch. It
    # shows only that the reassignments wrote no DOA_MATRIX pack. That a branch does not move routing is proved by the
    # per-deal reads: the exposure-norm preview above and the fresh-pair route comparison below.
    st, ladder_after = call("GET", "/decision/api/decisions/doa/ladder?jurisdiction=IN-RBI", actor=None)
    check("control: the reassignments wrote no DoA pack (the jurisdiction's ladder, which takes no deal input, reads "
          "200 both times and byte-identical)",
          st_lb == 200 and st == 200 and canon(ladder_before) == canon(ladder_after), f"HTTP {st_lb} / {st}")
    st, apps_list_after = call("GET", "/origination/api/applications", actor=None)
    # The reassigned row itself differs only by its new branch and the write's own updatedAt stamp.
    strip_b = lambda rows_, key: [{k: v for k, v in r.items()
                                   if not (r.get("reference") == ref_b and k in (key, "updatedAt"))} for r in rows_ or []]
    pre_b = lambda rows_: [{k: v for k, v in r.items() if not (r.get("reference") == ref_b and k == "updatedAt")}
                           for r in rows_ or []]
    check("the deal list is byte-identical apart from the reassigned deal's own branchCode and updatedAt "
          "(same rows, same order, every other deal untouched)",
          canon(pre_b(apps_list_before)) == canon(strip_b(apps_list_after, "branchCode")),
          hint(canon(pre_b(apps_list_before)), canon(strip_b(apps_list_after, "branchCode"))))
    st, cps_list_after = call("GET", "/counterparty/api/counterparties", actor=None)
    strip_c = [{k: v for k, v in r.items() if not (r.get("id") == cp_b["id"] and k in ("homeBranchCode", "updatedAt"))}
               for r in cps_list_after or []]
    pre_c = [{k: v for k, v in r.items() if not (r.get("id") == cp_b["id"] and k == "updatedAt")}
             for r in cps_list_before or []]
    check("the counterparty list is byte-identical apart from the reassigned counterparty's own homeBranchCode and "
          "updatedAt", canon(pre_c) == canon(strip_c), hint(canon(pre_c), canon(strip_c)))
    # Two fresh deals that differ only in their branch (one stated on deal AND counterparty, one on neither) rate, price
    # and route identically. Fresh counterparties, so neither has another live deal of this suite in its aggregate.
    st, cp_c = call("POST", "/counterparty/api/counterparties", cp_body("C", home=B))
    cp_c = must(st, cp_c, "counterparty C with a home branch")
    st, cp_d = call("POST", "/counterparty/api/counterparties", cp_body("D0"))
    cp_d = must(st, cp_d, "counterparty D with none")
    st, app_c = call("POST", "/origination/api/applications", app_body(cp_c, 5.0e7, branch=B))
    app_c = must(st, app_c, "deal C with a branch")
    st, app_d = call("POST", "/origination/api/applications", app_body(cp_d, 5.0e7))
    app_d = must(st, app_d, "deal D with none")
    cp_a, cp_b, ref_a, ref_b = cp_c, cp_d, app_c["reference"], app_d["reference"]
    st, ga = call("GET", f"/origination/api/applications/{ref_a}", actor=None)
    st, gb = call("GET", f"/origination/api/applications/{ref_b}", actor=None)
    check("the pair differs in its branch: deal + counterparty C carry the branch, deal + counterparty D carry none",
          (ga or {}).get("branchCode") == B and cp_c.get("homeBranchCode") == B
          and "branchCode" not in (gb or {}) and "homeBranchCode" not in cp_d,
          f"{(ga or {}).get('branchCode')} {cp_c.get('homeBranchCode')} / {(gb or {}).get('branchCode')} {cp_d.get('homeBranchCode')}")
    rate(ref_a)
    rate(ref_b)
    fig_a, fig_b = figures_of_record(ref_a), figures_of_record(ref_b)
    sa = [(ref_a, "REF"), (cp_a["reference"], "CP"), (cp_a["legalName"], "NAME")]
    sb = [(ref_b, "REF"), (cp_b["reference"], "CP"), (cp_b["legalName"], "NAME")]
    check("the figures of record (rating, pricing, capital) of the two deals are identical",
          scrub(json.loads(fig_a), sa) == scrub(json.loads(fig_b), sb),
          hint(scrub(json.loads(fig_a), sa), scrub(json.loads(fig_b), sb)))
    st_a, da = call("POST", f"/decision/api/decisions/{ref_a}/route", actor="credit.ops")
    st_b, db_ = call("POST", f"/decision/api/decisions/{ref_b}/route", actor="credit.ops")
    check("both deals route (one with a branch on deal and counterparty, one with none on either)",
          st_a == 200 and st_b == 200, f"{st_a} {msg(da)[:150]} / {st_b} {msg(db_)[:150]}")
    if st_a == 200 and st_b == 200:
        keys = ("requiredAuthority", "ruleApplied", "decisionMode", "routedExposure", "doaPackCode", "doaPackVersion",
                "committeeLabel", "committeeComposition", "deviations", "belowHurdle", "ratingEscalated", "finalGrade",
                "raroc", "status")
        pick = lambda d: {k: d.get(k) for k in keys}
        check("authority, rule, mode, routed exposure, DoA pack, committee, grade and RAROC are identical",
              canon(pick(da)) == canon(pick(db_)), f"{pick(da)} / {pick(db_)}")
        check("routingBasis is identical (deal-specific references aside)",
              scrub(da.get("routingBasis"), sa) == scrub(db_.get("routingBasis"), sb),
              hint(scrub(da.get("routingBasis"), sa), scrub(db_.get("routingBasis"), sb)))
        check("neither decision nor its routingBasis names a branch",
              B not in canon(da) and B not in canon(db_) and "branch" not in canon(db_.get("routingBasis")).lower())
        time.sleep(2)
        st, ta = call("GET", f"/workflow/api/tasks/subject?ref={ref_a}", actor=None)
        st, tb = call("GET", f"/workflow/api/tasks/subject?ref={ref_b}", actor=None)
        # The assignee is the pool's own allocation (least-loaded member), which follows the queue's load, not the deal.
        pools = lambda ts: sorted((t.get("taskType"), t.get("queueKey"), t.get("status"), t.get("slaHours"))
                                  for t in ts or [])
        check("the two deals' work items sit in the same pools (task type, queue, status, SLA)",
              pools(ta) == pools(tb), f"{pools(ta)} / {pools(tb)}")

    # ---------------------------------------------------------------- 6
    print("\n== 6. Private boots: the rows-present migration proof and the 502 ==")
    live_dir = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")

    def first_app(db):
        con = sqlite3.connect(db)
        try:
            return "/api/applications/" + con.execute("SELECT reference FROM loan_applications LIMIT 1").fetchone()[0]
        finally:
            con.close()

    def first_cp(db):
        con = sqlite3.connect(db)
        try:
            return f"/api/counterparties/{con.execute('SELECT id FROM counterparties LIMIT 1').fetchone()[0]}"
        finally:
            con.close()

    migration_proof("origination-service", "origination.db", "loan_applications", "branch_code", "106.310", "106.390",
                    live_dir, first_app)
    migration_proof("counterparty-service", "counterparty.db", "counterparties", "home_branch_code", "109.301",
                    "109.390", live_dir, first_cp)
    config_down_proof("origination-service", "/api/applications", app_body(cp_a, 5.0e7, branch=B), "branchCode")
    config_down_proof("counterparty-service", "/api/counterparties", cp_body("D", home=B), "homeBranchCode")

    print(f"\n== {SUITE}: {PASS} passed, {FAIL} failed ==")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
