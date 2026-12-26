#!/usr/bin/env python3
"""
User administration (joiner / mover / leaver) — e2e (U4 lane d).

Needs the shared stack (gateway :8080) and the jars built from this tree (sections E, H, J and L boot a private
config-service on an OS-assigned port and their own data directory, every *_SERVICE_URL pinned). Every person it
creates is named ua<run>.* and ends as a LEAVER; config.admin / config.checker's ACTOR_ROLE records and login rows are
byte-identical at the end.

Proves:
  A. the gates: reads need access-report-read (no X-Actor 400, an RM 403); a proposal needs user-admin-propose (no
     X-Actor 400, an RM 403, a service / AI principal 403, the person the change is about 403); batch 3: the lane's
     own reader system.user-admin is refused every write by name (READ_ONLY_PRINCIPAL), on config-service too,
     which has no role directory;
  B. the joiner: every refusal (key shape, a service key, powerbi.reader / system.report-reader NOT_A_PERSON_KEY, a
     principalKind field, unknown fields, no / unknown / non-person roles, an unknown org unit, an unknown or circular
     supervisor, PERSON_EXISTS, USERNAME_TAKEN, a short reason); one PENDING change per person; the proposer cannot
     approve; the approval writes ACTOR_ROLE (maker = proposer, checker = approver) and the login row, answers the
     initial credential ONCE with no-store, and no read ever carries it; withdraw and reject write no record;
  C. the first sign-in: the session is at most 15 minutes and says passwordChangeRequired; a wrong current password is
     401 and counted; a weak new password 400; the change succeeds, the initial token is refused at the gateway, the
     initial password is refused, and a seeded sign-in's answer has exactly its old keys;
  D. the mover: a change of roles / hierarchy; USER_CHANGE_EMPTY; USER_CHANGE_STALE when the record moves;
     USER_CHANGE_PENDING_RECORDS for a Master Data edit awaiting approval; the proposer cannot approve;
  E. the ACCESS_ADMIN minimum (private config-service, minimum = the shared holders + 2): refused at proposal, and at approval when another
     change took the count down meanwhile;
  F. the leaver's blockers: RM of record, an open task, a report, an API client owned — LEAVER_BLOCKED naming them;
     each cleared by its own act; then the leaver is applied and the counterparty and task rows are byte-identical
     across the approval;
  G. the leaver's sessions: the person's token is refused at the gateway within 15 s, another person's is not, the
     auth_sessions rows are ended LEAVER, and every token minted by a sign-in racing the approval is refused too;
  H. fail closed (private config-service, workflow + counterparty on a closed port): the readiness is NOT_STATED and
     the approval 502 with nothing written;
  I. concurrency: two simultaneous proposals for one person (one 200, one 409) and two simultaneous approvals (one
     200, one 409);
  J. rows present: the lane's config-service over a copy of a store populated by the cut's jar applies V2.550 and
     V2.551, keeps every login row's old columns identical, defaults the new ones, and reports no schema problem;
  K. no secret anywhere: no initial or chosen password in the config store, its log, the audit trail or any read;
  L. an unused initial credential expires (private config-service): refused, reason INITIAL_CREDENTIAL_EXPIRED;
  N. the role-cache push (private config-service, a private risk-service and origination-service whose role caches
     live 600 s): a removed role is pushed and read at once, each failed push is stated and stamped; a MOVER that only
     narrows the org unit (roles unchanged) is pushed too, and origination's unit-scoped deal list reads the narrowed
     unit at once (U4 lane d ND3); a display-name-only mover pushes nothing; a mover re-stating the unit a stored
     payload holds padded (planted) is no move and pushes nothing (both sides read trimmed, blank = none).
"""
import atexit
import json
import traceback
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080").rstrip("/")
DATA = os.environ.get("HELIX_DATA_DIR", os.path.join(ROOT, "data"))
CONFIG_DB = os.path.join(DATA, "config.db")
CONFIG_LOG = "/tmp/helix-config-service.log"
CJAR = os.path.join(ROOT, "config-service", "target", "config-service.jar")
RJAR = os.path.join(ROOT, "risk-service", "target", "risk-service.jar")
OJAR = os.path.join(ROOT, "origination-service", "target", "origination-service.jar")
CUT_DB = os.environ.get("UA_CUT_POPULATED_DB")   # a config.db populated by the cut's jar (section J)
ADMIN, CHECKER = "config.admin", "config.checker"
RM, RM2, HEAD = "rm.user", "rm.user2", "rm.head"
RUN = str(int(time.time()))[-6:]
P = f"ua{RUN}"
PASS, FAIL = 0, 0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SECRETS = []   # every password this run used, to prove none was stored


def call(method, path, body=None, actor=None, token=None, base=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            txt = r.read().decode()
            try:
                return r.status, (json.loads(txt) if txt else None), dict(r.headers)
            except Exception:
                return r.status, txt, dict(r.headers)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None), dict(e.headers)
        except Exception:
            return e.code, txt, dict(e.headers)
    except Exception as e:  # connection refused etc.
        return 0, str(e), {}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:800]}")
        finish(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def refused(st, b, status, code=None):
    return st == status and (code is None or code in msg(b))


# ------------------------------------------------------------------ the act's helpers

U = "/config/api/users"


def propose(body, actor=ADMIN, base=None):
    st, b, _ = call("POST", (U if base is None else "/api/users") + "/changes", body, actor=actor, base=base)
    return st, b


def approve(ref, actor=CHECKER, base=None, comment=None):
    body = {"comment": comment} if comment else {}
    st, b, h = call("POST", (U if base is None else "/api/users") + f"/changes/{ref}/approve", body, actor=actor, base=base)
    if st == 200 and isinstance(b, dict) and isinstance(b.get("credential"), dict):
        SECRETS.append(b["credential"].get("initialPassword"))
    return st, b, h


def joiner(key, roles, login=False, hierarchy=None, display=None, username=None, base=None, org_unit=None,
           actor=ADMIN):
    body = {"kind": "JOINER", "actorKey": key, "displayName": display or f"UA person {key}", "roles": roles,
            "login": login, "reason": f"e2e user administration joiner {key}"}
    if hierarchy is not None:
        body["hierarchy"] = hierarchy
    if username is not None:
        body["username"] = username
    if org_unit is not None:
        body["orgUnit"] = org_unit
    return propose(body, base=base, actor=actor)


def apply_joiner(key, roles, login=False, hierarchy=None, base=None, proposer=ADMIN, approver=CHECKER):
    st, ch = joiner(key, roles, login=login, hierarchy=hierarchy, base=base, actor=proposer)
    ch = must(st, ch, f"propose joiner {key}")
    st, ap, _ = approve(ch["changeRef"], base=base, actor=approver)
    return must(st, ap, f"approve joiner {key}")


def leaver(key, base=None, actor=ADMIN):
    return propose({"kind": "LEAVER", "actorKey": key, "reason": f"e2e user administration leaver {key}"}, actor=actor,
                   base=base)


def apply_leaver(key, base=None):
    st, ch = leaver(key, base=base)
    ch = must(st, ch, f"propose leaver {key}")
    st, ap, _ = approve(ch["changeRef"], base=base)
    return must(st, ap, f"approve leaver {key}")


def mover(key, base=None, actor=ADMIN, **fields):
    body = {"kind": "MOVER", "actorKey": key, "reason": f"e2e user administration mover {key}"}
    body.update(fields)
    return propose(body, actor=actor, base=base)


def login(user, pw, base=None):
    SECRETS.append(pw)
    st, b, _ = call("POST", "/config/api/auth/login" if base is None else "/api/auth/login",
                    {"username": user, "password": pw}, base=base)
    return st, b


def history(key, mtype="ACTOR_ROLE"):
    st, b, _ = call("GET", f"/config/api/masters/{mtype}/{key}/history", actor=ADMIN)
    return b if st == 200 and isinstance(b, list) else []


def db_rows(sql, args=(), db=None):
    con = sqlite3.connect(f"file:{db or CONFIG_DB}?mode=ro", uri=True, timeout=30)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def gateway_refused_once(token):
    """Round 2 (u4d-backend-2): a token is refused by the GATEWAY itself, not by config-service. The probe is a route
    config-service never sees (workflow's task read, bearer only, no X-Actor): the gateway's own 401, body exactly
    {status, error, message} with "Token revoked". /config/api/auth/me must refuse it too."""
    st, b, _ = call("GET", f"/workflow/api/tasks/subject?type=UserAdminProbe&ref=UA-{RUN}", token=token)
    st2, b2, _ = call("GET", "/config/api/auth/me", token=token)
    ok = (st == 401 and isinstance(b, dict) and set(b) == {"status", "error", "message"}
          and "Token revoked" in str(b.get("message")) and st2 == 401)
    return ok, (st, b if isinstance(b, dict) else msg(b), st2, msg(b2))


def gateway_refuses(token, seconds=15):
    """Polls gateway_refused_once until it holds, at most `seconds`."""
    end = time.time() + seconds
    last = None
    while time.time() < end:
        ok, last = gateway_refused_once(token)
        if ok:
            return True, last
        time.sleep(1)
    return False, last


def seeded_snapshot():
    out = {}
    for key in (ADMIN, CHECKER):
        st, b, _ = call("GET", f"/config/api/masters/ACTOR_ROLE/{key}/history", actor=ADMIN)
        out[key] = [(r.get("id"), r.get("version"), r.get("status"), json.dumps(r.get("payload"), sort_keys=True))
                    for r in (b or [])]
        out["login:" + key] = db_rows("SELECT id, username, actor_key, password_hash, active, password_change_required,"
                                      " credential_expires_at, disabled_at, disabled_by FROM app_users"
                                      " WHERE lower(actor_key) = ?", (key,))
    return out


# ------------------------------------------------------------------ private config-service boots

PROCS = []
# Round 2 (docs-10): a private JVM never outlives the suite, however it ends (a must() exit, a crash, Ctrl-C).
atexit.register(lambda: [stop(p) for p in PROCS])


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def shared_urls():
    return {k: os.environ.get(k, v) for k, v in {
        "COUNTERPARTY_SERVICE_URL": "http://localhost:8082", "ORIGINATION_SERVICE_URL": "http://localhost:8083",
        "RISK_SERVICE_URL": "http://localhost:8084", "DECISION_SERVICE_URL": "http://localhost:8085",
        "PORTFOLIO_SERVICE_URL": "http://localhost:8086", "COPILOT_SERVICE_URL": "http://localhost:8087",
        "LIMIT_SERVICE_URL": "http://localhost:8088", "WORKFLOW_SERVICE_URL": "http://localhost:8089"}.items()}


def boot_service(jar, data_dir, port, env, ready, log_name, jvm=()):
    """Boots `jar` on `port` with `env`; up once /actuator/health answers 200 and then `ready(base)` is true (at most 60 s)."""
    log = open(os.path.join(data_dir, log_name), "a")
    proc = subprocess.Popen(["java", "-Xmx384m", *jvm, "-jar", jar], env=env, stdout=log, stderr=subprocess.STDOUT,
                            cwd=ROOT)
    PROCS.append(proc)
    base = f"http://127.0.0.1:{port}"
    for _ in range(240):
        if proc.poll() is not None:
            return proc, base, False
        if call("GET", "/actuator/health", base=base, timeout=5)[0] == 200:
            for _ in range(60):
                if ready(base):
                    break
                time.sleep(1)
            return proc, base, True
        time.sleep(1)
    return proc, base, False


def boot_config(data_dir, extra_env=None, jvm=(), port=None):
    port = port or free_port()
    dead = f"http://127.0.0.1:{free_port()}"
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, **shared_urls(), AICAM_SERVICE_URL=dead,
               FINEXTRACT_SERVICE_URL=dead, AUTOSCORING_SERVICE_URL=dead, CONFIG_SERVICE_URL=f"http://127.0.0.1:{port}")
    env.update(extra_env or {})
    # the seeders run after the context is up: wait for the last one this lane adds
    return boot_service(CJAR, data_dir, port, env, lambda base: call(
        "GET", "/api/masters/ACTOR_ROLE/system.user-admin", actor=ADMIN, base=base, timeout=5)[0] == 200, "config.log", jvm)


def boot_risk(data_dir, config_url):
    """A private risk-service (round 2, Q-c): its role cache lives 600 s, so only the approval's push can refresh it."""
    port = free_port()
    dead = f"http://127.0.0.1:{free_port()}"
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, **shared_urls(), AICAM_SERVICE_URL=dead,
               FINEXTRACT_SERVICE_URL=dead, AUTOSCORING_SERVICE_URL=dead, CONFIG_SERVICE_URL=config_url)
    env["RISK_SERVICE_URL"] = f"http://127.0.0.1:{port}"
    return boot_service(RJAR, data_dir, port, env, lambda base: call(
        "GET", "/api/governance/rbac/posture", base=base, timeout=5)[0] == 200, "risk.log",
        ("-Dhelix.rbac.cache-ttl-seconds=600",))


def boot_origination(data_dir, config_url):
    """A private origination-service (ND3): its role cache lives 600 s, so only the approval's push can refresh the
    reader's org unit there. Decision, workflow, limit and FinExtract are a released port: nothing reaches a shared book."""
    port = free_port()
    dead = f"http://127.0.0.1:{free_port()}"
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, **shared_urls(), AICAM_SERVICE_URL=dead,
               FINEXTRACT_SERVICE_URL=dead, AUTOSCORING_SERVICE_URL=dead, CONFIG_SERVICE_URL=config_url)
    env.update({"ORIGINATION_SERVICE_URL": f"http://127.0.0.1:{port}", "DECISION_SERVICE_URL": dead,
                "WORKFLOW_SERVICE_URL": dead, "LIMIT_SERVICE_URL": dead})
    return boot_service(OJAR, data_dir, port, env, lambda base: call(
        "GET", "/api/governance/rbac/posture", base=base, timeout=5)[0] == 200, "origination.log",
        ("-Dhelix.rbac.cache-ttl-seconds=600",))


def put_master(mtype, key, payload, base):
    """Maker-checker on a private config-service: ADMIN submits, CHECKER approves (the fixture's records)."""
    st, rec, _ = call("POST", f"/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                      actor=ADMIN, base=base)
    rec = must(st, rec, f"submit {mtype}/{key} on the private config-service")
    st, ap, _ = call("POST", f"/api/masters/records/{rec['id']}/approve", actor=CHECKER, base=base)
    return must(st, ap, f"approve {mtype}/{key} on the private config-service")


def stop(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()


def secret_list():
    return [x for x in SECRETS if x and x not in ("Helix@2026",) and len(x) >= 12]


def scan_private(data_dir, label):
    """Round 2 (docs-12): before a private dir is removed, no password this run used is in its logs or its store."""
    found = []
    for name in sorted(os.listdir(data_dir)):
        path = os.path.join(data_dir, name)
        if name.endswith(".log"):
            with open(path, errors="replace") as f:
                txt = f.read()
        elif name.endswith(".db"):
            c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
            try:
                txt = "\n".join(c.iterdump())
            finally:
                c.close()
        else:
            continue
        found += [name for x in secret_list() if x in txt]
    check(f"{label} no password this run used is in the private dir's logs or store", not found, sorted(set(found)))


def store_access_admins(db):
    """The persons holding ACCESS_ADMIN on ACTIVE ACTOR_ROLE rows of store `db` (UserAdminService.accessAdminHolders'
    rule: not a service by name, not declared SERVICE / AI_AGENT, not an AI_AGENT holder)."""
    roles, declared = {}, {}
    for key, payload in db_rows("SELECT record_key, payload FROM master_records WHERE master_type = 'ACTOR_ROLE' "
                                "AND status = 'ACTIVE'", db=db):
        k = key.strip().lower()
        p = json.loads(payload or "{}")
        roles.setdefault(k, set()).update(p.get("roles") or [])
        if p.get("principalKind"):
            declared[k] = str(p["principalKind"]).strip().upper()
    out = set()
    for k, rs in roles.items():
        if k in ("system", "engine") or k.startswith(("system.", "engine.", "apiclient.")):
            continue
        if declared.get(k) in ("SERVICE", "AI_AGENT") or "AI_AGENT" in rs:
            continue
        if "ACCESS_ADMIN" in rs:
            out.add(k)
    return out


def copy_live_store(prefix):
    tmp = tempfile.mkdtemp(prefix=prefix)
    src = sqlite3.connect(f"file:{CONFIG_DB}?mode=ro", uri=True)
    dst = sqlite3.connect(os.path.join(tmp, "config.db"))
    src.backup(dst)
    src.close()
    dst.close()
    return tmp


def finish(code=None):
    for p in PROCS:
        stop(p)
    print(f"\n== e2e_user_admin: {PASS} passed, {FAIL} failed ==")
    sys.exit(code if code is not None else (1 if FAIL else 0))


# ================================================================== the run

def _crash(kind, value, tb):
    """An uncaught error is a stated FAIL with its traceback and exit 1, never a silent pass of what ran before it."""
    global FAIL
    FAIL += 1
    print(f"  FAIL  ABORT the suite stopped on an uncaught {kind.__name__}: {value}")
    traceback.print_tb(tb)
    finish(1)


sys.excepthook = _crash

if not os.path.exists(CONFIG_DB):
    print(f"  ERROR config-service's store {CONFIG_DB} is not here (set HELIX_DATA_DIR)")
    sys.exit(2)

BEFORE = seeded_snapshot()
LEAVE = []   # every ua person to end as a leaver

# ------------------------------------------------------------------ A
print("== A. the gates ==")
st, b, _ = call("GET", U)
check("A1 the people read with no X-Actor is 400", st == 400, (st, msg(b)))
st, b, _ = call("GET", U, actor=RM)
check("A2 an RM cannot read the people (403)", st == 403, (st, msg(b)))
st, people, h = call("GET", U, actor=ADMIN)
check("A3 an access administrator reads the people, no-store", st == 200 and "no-store" in h.get("Cache-Control", ""),
      (st, h.get("Cache-Control")))
keys = {p["actorKey"] for p in (people or {}).get("people", [])}
check("A4 the people are persons: no service or AI principal is listed",
      ADMIN in keys and "system.user-admin" not in keys and "powerbi.reader" not in keys
      and not any(k.startswith("system.") for k in keys), sorted(k for k in keys if k.startswith("system")))
body = {"kind": "JOINER", "actorKey": f"{P}.gate", "displayName": "gate", "roles": ["ANALYST"], "login": False,
        "reason": "e2e gate probe reason"}
st, b = propose(body, actor=None)
check("A5 a proposal with no X-Actor is 400", st == 400, (st, msg(b)))
st, b = propose(body, actor=RM)
check("A6 an RM cannot propose (403)", st == 403, (st, msg(b)))
st, b = propose(body, actor="system.batch")
check("A7 a service principal cannot propose (403)", st == 403, (st, msg(b)))
st, b = propose(body, actor="powerbi.reader")
check("A7b powerbi.reader (declared SERVICE) cannot propose (403)", st == 403, (st, msg(b)))
st, b = propose(body, actor=f"apiclient.{P}")
check("A7b' an apiclient.* name is refused before the act (the gateway 401s a client name in a header; 403 direct)",
      st in (401, 403), (st, msg(b)))
st, b = propose(body, actor=f"apiclient.{P}", base=os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081"))
check("A7b'' sent to config-service directly, an apiclient.* name is 403", st == 403, (st, msg(b)))
# Batch 3: system.user-admin is on ReadOnlyPrincipalGuard's default name list. config-service has no role directory, so
# the name list is the only read-only check there: before batch 3 this write reached the user-admin gate (a different
# 403), now the guard refuses it before any controller runs, through the gateway and sent directly alike.
st, b = propose(body, actor="system.user-admin")
check("A7e system.user-admin cannot write: READ_ONLY_PRINCIPAL by name, before the user-admin gate",
      refused(st, b, 403, "READ_ONLY_PRINCIPAL"), (st, msg(b)))
st, b = propose(body, actor="system.user-admin", base=os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081"))
check("A7e' sent to config-service directly, system.user-admin is READ_ONLY_PRINCIPAL too",
      refused(st, b, 403, "READ_ONLY_PRINCIPAL"), (st, msg(b)))
# Batch 5: "not refused" alone would pass on a 404 or a 500, so the read must answer, with its own record.
st, b, _ = call("GET", "/config/api/masters/ACTOR_ROLE/system.user-admin", actor="system.user-admin")
check("A7e'' its reads are not touched by the guard: the GET answers 200 with its own ACTIVE ACTOR_ROLE record, "
      "declared SERVICE (never READ_ONLY_PRINCIPAL)",
      st == 200 and isinstance(b, dict) and b.get("masterType") == "ACTOR_ROLE"
      and b.get("recordKey") == "system.user-admin" and b.get("status") == "ACTIVE"
      and (b.get("payload") or {}).get("principalKind") == "SERVICE"
      and not refused(st, b, 403, "READ_ONLY_PRINCIPAL"), (st, msg(b)))
st, b, _ = call("GET", U, actor="compliance.officer")
check("A7c compliance reads the people", st == 200, (st, msg(b)))
st, b = propose(body, actor="compliance.officer")
check("A7d compliance cannot propose (403)", st == 403, (st, msg(b)))
st, b = propose({"kind": "MOVER", "actorKey": ADMIN, "displayName": "Config Admin moved",
                 "reason": "e2e self-change probe"}, actor=ADMIN)
check("A8 the person the change is about cannot propose it (403)", st == 403, (st, msg(b)))
st, voc, _ = call("GET", U + "/vocabulary", actor=ADMIN)
check("A9 the vocabulary never offers AI_AGENT or REPORT_READER_SERVICE",
      st == 200 and "AI_AGENT" not in voc["roles"] and "REPORT_READER_SERVICE" not in voc["roles"]
      and "ANALYST" in voc["roles"], (st, voc))

# ------------------------------------------------------------------ B
print("== B. the joiner ==")
J1 = f"{P}.j1"
base = {"kind": "JOINER", "actorKey": J1, "displayName": "UA Joiner One", "roles": ["ANALYST"], "login": True,
        "reason": "e2e joiner for user administration"}
for label, override, status, code in [
    ("B1 a key with capitals or spaces", {"actorKey": "UA Bad"}, 400, None),
    ("B2 a key too short", {"actorKey": "ua"}, 400, None),
    ("B3 a service key by its name", {"actorKey": f"system.{P}"}, 400, "NOT_A_PERSON_KEY"),
    ("B4 an API client key by its name", {"actorKey": f"apiclient.{P}"}, 400, "NOT_A_PERSON_KEY"),
    ("B5 powerbi.reader (declared SERVICE)", {"actorKey": "powerbi.reader"}, 400, "NOT_A_PERSON_KEY"),
    ("B6 system.report-reader", {"actorKey": "system.report-reader"}, 400, "NOT_A_PERSON_KEY"),
    ("B7 a principalKind field", {"principalKind": "HUMAN"}, 400, "principalKind"),
    ("B8 an unknown field", {"password": "x"}, 400, None),
    ("B9 no roles", {"roles": []}, 400, None),
    ("B10 an unknown role", {"roles": ["NO_SUCH_ROLE"]}, 400, "ROLE_UNKNOWN"),
    ("B11 AI_AGENT", {"roles": ["ANALYST", "AI_AGENT"]}, 400, "ROLE_NOT_FOR_PERSONS"),
    ("B12 REPORT_READER_SERVICE", {"roles": ["REPORT_READER_SERVICE"]}, 400, "ROLE_NOT_FOR_PERSONS"),
    ("B13 an unknown org unit", {"orgUnit": "NO-SUCH-UNIT"}, 400, None),
    ("B14 an unknown supervisor", {"hierarchy": {"supervisor": f"{P}.nobody"}}, 400, "SUPERVISOR_UNKNOWN"),
    ("B15 the person as their own supervisor", {"hierarchy": {"supervisor": J1}}, 400, "SUPERVISOR_CYCLE"),
    ("B16 a service principal as supervisor", {"hierarchy": {"supervisor": "powerbi.reader"}}, 400, "SUPERVISOR_UNKNOWN"),
    ("B17 an existing person (PERSON_EXISTS)", {"actorKey": RM}, 409, "PERSON_EXISTS"),
    ("B18 a username another person holds", {"username": RM}, 409, "USERNAME_TAKEN"),
    ("B19 a short reason", {"reason": "short"}, 400, None),
    ("B20 no login flag", {"login": None}, 400, None),
]:
    req = {**base, **override}
    if override.get("login", 1) is None:
        req.pop("login")
    st, b = propose(req)
    check(f"{label} is refused {status}{' ' + code if code else ''}", refused(st, b, status, code), (st, msg(b)))
for svc in ("powerbi.reader", "system.report-reader"):
    v_before = [r.get("version") for r in history(svc)]
    st, b = mover(svc, displayName="not a person")
    st2, b2 = leaver(svc)
    check(f"B20b a MOVER and a LEAVER of {svc} are 400 NOT_A_PERSON_KEY, its versions unchanged",
          refused(st, b, 400, "NOT_A_PERSON_KEY") and refused(st2, b2, 400, "NOT_A_PERSON_KEY")
          and [r.get("version") for r in history(svc)] == v_before, (st, msg(b), st2, msg(b2)))
check("B21 no refused joiner wrote a change or a record",
      not history(J1) and not db_rows("SELECT id FROM user_admin_changes WHERE actor_key = ?", (J1,)))

HO = ((voc or {}).get("orgUnits") or [{}])[0].get("code")   # round 2 (docs-9): the vocabulary's first unit
# Round 3 (ND1): J1's joiner is proposed by CHECKER and approved by ADMIN, so ADMIN holds J1's credential and the
# later changes about J1 (ADMIN proposes, CHECKER approves) stay clear of the custody link.
st, ch = propose({**base, "orgUnit": HO, "hierarchy": {"supervisor": ADMIN, "department": "Credit", "role": "Analyst"}},
                 actor=CHECKER)
ch = must(st, ch, "propose joiner J1")
LEAVE.append(J1)
check("B22 the joiner is PENDING with its end state and no record yet",
      ch["status"] == "PENDING" and ch["proposed"]["roles"] == ["ANALYST"] and not history(J1), ch)
st, b = propose({**base, "displayName": "again"})
check("B23 a second proposal for the person is 409 USER_CHANGE_PENDING", refused(st, b, 409, "USER_CHANGE_PENDING"),
      (st, msg(b)))
st, b, _ = approve(ch["changeRef"], actor=CHECKER)
check("B24 the proposer cannot approve (403)", st == 403, (st, msg(b)))
st, b, _ = approve(ch["changeRef"], actor=RM)
check("B25 an RM cannot approve (403)", st == 403, (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{ch['changeRef']}/approve", {}, actor=None)
check("B26 an approval with no X-Actor is 400", st == 400, (st, msg(b)))
st, ap, h = approve(ch["changeRef"], actor=ADMIN)
ap = must(st, ap, "approve joiner J1")
cred = ap.get("credential") or {}
J1_INITIAL = cred.get("initialPassword") or ""
check("B27 the approval applies the change and answers the credential once, no-store",
      ap["status"] == "APPLIED" and cred.get("shownOnce") is True and cred.get("username") == J1
      and len(J1_INITIAL) >= 16 and "no-store" in h.get("Cache-Control", ""), (ap.get("status"), h.get("Cache-Control")))
hist = history(J1)
check("B28 ACTOR_ROLE v1 is ACTIVE, maker = proposer, checker = approver, roles as proposed",
      len(hist) == 1 and hist[0]["status"] == "ACTIVE" and hist[0]["maker"] == CHECKER and hist[0]["checker"] == ADMIN
      and hist[0]["payload"]["roles"] == ["ANALYST"] and HO and hist[0]["payload"].get("orgUnit") == HO, hist)
hh = history(J1, "USER_HIERARCHY")
check("B29 USER_HIERARCHY v1 names the supervisor, maker = proposer, checker = approver",
      len(hh) == 1 and hh[0]["payload"].get("supervisor") == ADMIN and hh[0]["maker"] == CHECKER
      and hh[0]["checker"] == ADMIN, hh)
row = db_rows("SELECT username, active, password_change_required, credential_expires_at FROM app_users"
              " WHERE actor_key = ?", (J1,))
check("B30 the login row is active, change required, with an expiry", len(row) == 1 and row[0][1] == 1
      and row[0][2] == 1 and row[0][3] is not None, row)
st, view, _ = call("GET", f"{U}/changes/{ch['changeRef']}", actor=ADMIN)
st2, lst, _ = call("GET", f"{U}/changes", actor=ADMIN)
st3, ppl, _ = call("GET", U, actor=ADMIN)
blob = json.dumps([view, lst, ppl])
check("B31 no read carries the credential (the change, the list, the people)",
      st == st2 == st3 == 200 and J1_INITIAL not in blob and "initialPassword" not in blob, (st, st2, st3))
st, b, _ = approve(ch["changeRef"], actor=ADMIN)
check("B32 a second approval is 409 USER_CHANGE_NOT_PENDING", refused(st, b, 409, "USER_CHANGE_NOT_PENDING"), (st, msg(b)))

J2 = f"{P}.j2"
st, c2 = joiner(J2, ["ANALYST"])
c2 = must(st, c2, "propose joiner J2")
st, b, _ = call("POST", f"{U}/changes/{c2['changeRef']}/withdraw", {"reason": "e2e withdraw by the checker"}, actor=CHECKER)
check("B33 only the proposer withdraws (403 for another person)", st == 403, (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{c2['changeRef']}/withdraw", {"reason": "no"}, actor=ADMIN)
check("B34 a withdrawal needs a reason (400)", st == 400, (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{c2['changeRef']}/withdraw", {"reason": "e2e withdrawn by its proposer"}, actor=ADMIN)
check("B35 the proposer withdraws it: WITHDRAWN, no record", st == 200 and b["status"] == "WITHDRAWN" and not history(J2),
      (st, msg(b)))
st, c3 = joiner(J2, ["ANALYST"])
c3 = must(st, c3, "propose joiner J2 again")
st, b, _ = call("POST", f"{U}/changes/{c3['changeRef']}/reject", {"comment": "short"}, actor=CHECKER)
check("B36 a rejection needs a comment of 10 characters (400)", st == 400, (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{c3['changeRef']}/reject", {"comment": "e2e rejection comment"}, actor=ADMIN)
check("B37 the proposer cannot reject (403)", st == 403, (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{c3['changeRef']}/reject", {"comment": "e2e rejection comment"}, actor=CHECKER)
check("B38 another access administrator rejects it: REJECTED, no record, no login",
      st == 200 and b["status"] == "REJECTED" and not history(J2)
      and not db_rows("SELECT id FROM app_users WHERE actor_key = ?", (J2,)), (st, msg(b)))
st, b = leaver(f"{P}.nobody")
check("B39 a leaver for nobody is 404", st == 404, (st, msg(b)))

# ------------------------------------------------------------------ C
print("== C. the first sign-in and the password change ==")
st, s1 = login(J1, J1_INITIAL)
check("C1 the initial credential signs in: at most 15 minutes, passwordChangeRequired",
      st == 200 and s1.get("passwordChangeRequired") is True and s1.get("expiresInSeconds", 9999) <= 900, (st, s1))
T_INITIAL = (s1 or {}).get("token")
st, s1b = login(J1, J1_INITIAL)
T_OTHER = (s1b or {}).get("token")
check("C1b a second sign-in on the initial credential is a second session", st == 200 and T_OTHER and T_OTHER != T_INITIAL,
      (st, msg(s1b)))
NEWPW = f"Ua-{RUN}-Chosen-Passphrase"
SECRETS.append(NEWPW)
st, b, _ = call("POST", "/config/api/auth/password", {"currentPassword": J1_INITIAL, "newPassword": NEWPW})
check("C2 a change with no bearer is 401", st == 401, (st, msg(b)))
fails_before = len(db_rows("SELECT id FROM login_events WHERE username = ? AND event_type LIKE '%FAILED'", (J1,)))
st, b, _ = call("POST", "/config/api/auth/password", {"currentPassword": "Wrong-current-pw-1", "newPassword": NEWPW},
                token=T_INITIAL)
fails_after = len(db_rows("SELECT id FROM login_events WHERE username = ? AND event_type LIKE '%FAILED'", (J1,)))
check("C3 a wrong current password is 401 and counted as a failed attempt", st == 401 and fails_after == fails_before + 1,
      (st, msg(b), fails_before, fails_after))
for label, pw in [("too short", "Short-1"), ("the same as the current", J1_INITIAL), ("containing the key", f"{J1}-x-12345"),
                  ("the shipped demo password", "Helix@2026")]:
    st, b, _ = call("POST", "/config/api/auth/password", {"currentPassword": J1_INITIAL, "newPassword": pw}, token=T_INITIAL)
    check(f"C4 a new password {label} is 400", st == 400, (st, msg(b)))
st, s2, h = call("POST", "/config/api/auth/password", {"currentPassword": J1_INITIAL, "newPassword": NEWPW}, token=T_INITIAL)
check("C5 the change succeeds with a fresh session and no change flag, no-store",
      st == 200 and s2.get("token") and "passwordChangeRequired" not in s2 and "no-store" in h.get("Cache-Control", ""),
      (st, msg(s2)))
ok, last = gateway_refuses(T_INITIAL)
check("C6 the initial session's token is refused at the gateway within 15 s", ok, last)
ok, last = gateway_refuses(T_OTHER)
check("C6b the person's OTHER session is ended by the change and refused at the gateway within 15 s", ok, last)
other_ended = db_rows("SELECT ended_reason FROM auth_sessions WHERE subject = ? AND ended_at IS NOT NULL AND ended_reason = "
                      "'PASSWORD_CHANGED'", (J1,))
check("C6c the other session's registry row is ended PASSWORD_CHANGED", len(other_ended) >= 1, other_ended)
st, b = login(J1, J1_INITIAL)
check("C7 the initial password no longer signs in", st == 401, (st, msg(b)))
BAD_PASSWORD_SENTENCE = msg(b)
st, s3 = login(J1, NEWPW)
check("C8 the chosen password signs in with an ordinary session", st == 200 and "passwordChangeRequired" not in s3
      and s3["expiresInSeconds"] > 900, (st, s3))
row = db_rows("SELECT password_change_required, credential_expires_at FROM app_users WHERE actor_key = ?", (J1,))
check("C9 the login row no longer requires a change nor expires", row == [(0, None)], row)
st, sr = login(RM, "Helix@2026")
check("C10 a seeded sign-in's answer has exactly its old keys",
      st == 200 and set(sr) == {"actor", "displayName", "expiresInSeconds", "roles", "token"}, (st, sorted(sr or {})))
T_RM = (sr or {}).get("token")

# ------------------------------------------------------------------ D
print("== D. the mover ==")
st, b = mover(J1, roles=["ANALYST", "CREDIT_OFFICER"])
mv = must(st, b, "propose mover J1")
st, b, _ = approve(mv["changeRef"], actor=ADMIN)
check("D1 the proposer cannot approve a mover (403)", st == 403, (st, msg(b)))
st, b, _ = approve(mv["changeRef"])
check("D2 the mover is applied: ACTOR_ROLE v2 with the new roles",
      st == 200 and history(J1)[0]["version"] == 2 and history(J1)[0]["payload"]["roles"] == ["ANALYST", "CREDIT_OFFICER"]
      and history(J1)[0]["maker"] == ADMIN and history(J1)[0]["checker"] == CHECKER
      and history(J1)[0]["payload"].get("orgUnit") == HO and "credential" not in b, (st, msg(b)))
# Round 2 (docs-9): a person joined with no unit is moved to one; the unit is on the record the mover writes.
OU = f"{P}.ou"
apply_joiner(OU, ["ANALYST"])
LEAVE.append(OU)
st, mo = mover(OU, orgUnit=HO)
st2, b2, _ = approve(mo["changeRef"]) if st == 200 else (st, mo, {})
check("D2b a mover gives a person with no org unit one: payload.orgUnit on the new ACTOR_ROLE version",
      st2 == 200 and history(OU)[0]["payload"].get("orgUnit") == HO and history(OU)[0]["version"] == 2, (st, st2, msg(b2)))
st, b = mover(J1, roles=["CREDIT_OFFICER", "ANALYST"])
check("D3 a mover that changes nothing is 409 USER_CHANGE_EMPTY", refused(st, b, 409, "USER_CHANGE_EMPTY"), (st, msg(b)))
st, b = mover(J1, roles=[])
check("D4 a mover to no roles is 400 (that is a leaver)", st == 400, (st, msg(b)))
st, stale = mover(J1, displayName="UA Joiner One (renamed)")
stale = must(st, stale, "propose mover for the stale probe")
# a Master Data edit of the same record, approved, moves the version the change pinned
cur = history(J1)[0]
st, rec, _ = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": J1, "jurisdiction": None,
                  "payload": {**cur["payload"], "displayName": "UA Joiner One (master edit)"}}, actor=ADMIN)
rec = must(st, rec, "submit the master edit")
must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)[:2], "approve the master edit")
st, b, _ = approve(stale["changeRef"])
check("D5 the pinned record moved: 409 USER_CHANGE_STALE, nothing changed",
      refused(st, b, 409, "USER_CHANGE_STALE") and history(J1)[0]["payload"]["displayName"] == "UA Joiner One (master edit)",
      (st, msg(b)))
must(*call("POST", f"{U}/changes/{stale['changeRef']}/withdraw", {"reason": "e2e stale change withdrawn"}, actor=ADMIN)[:2],
     "withdraw the stale change")
st, pend = mover(J1, hierarchy={"supervisor": CHECKER})
pend = must(st, pend, "propose mover for the pending-records probe")
cur = history(J1)[0]
st, rec, _ = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": J1, "jurisdiction": None,
                  "payload": {**cur["payload"], "displayName": "UA pending edit"}}, actor=ADMIN)
rec = must(st, rec, "submit a pending master edit")
st, b, _ = approve(pend["changeRef"])
check("D6 a Master Data edit awaiting approval: 409 USER_CHANGE_PENDING_RECORDS",
      refused(st, b, 409, "USER_CHANGE_PENDING_RECORDS"), (st, msg(b)))
must(*call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"comment": "e2e reject the pending edit"},
           actor=CHECKER)[:2], "reject the pending master edit")
st, b, _ = approve(pend["changeRef"])
check("D7 once it is decided the mover applies: USER_HIERARCHY v2 names the new supervisor",
      st == 200 and history(J1, "USER_HIERARCHY")[0]["payload"]["supervisor"] == CHECKER
      and history(J1, "USER_HIERARCHY")[0]["payload"].get("department") == "Credit"
      and history(J1, "USER_HIERARCHY")[0]["maker"] == ADMIN
      and history(J1, "USER_HIERARCHY")[0]["checker"] == CHECKER, (st, msg(b)))
st, b = mover(J1, orgUnit="NO-SUCH-UNIT")
check("D8 a mover to an unknown org unit is 400", st == 400, (st, msg(b)))
st, b = mover("RM.USER", roles=["RM"])
check("D9 a mover names the key exactly as stored (404 otherwise)", st == 404, (st, msg(b)))
hh_before = history(J1, "USER_HIERARCHY")
pending_before = db_rows("SELECT count(*) FROM user_admin_changes WHERE actor_key = ? AND status = 'PENDING'", (J1,))
st, b = mover(J1, hierarchy=None)
check("D9b a mover with hierarchy: null is 400 (a mover cannot clear a supervisor), nothing stored",
      st == 400 and "cannot clear a supervisor" in msg(b)
      and db_rows("SELECT count(*) FROM user_admin_changes WHERE actor_key = ? AND status = 'PENDING'", (J1,)) == pending_before
      and history(J1, "USER_HIERARCHY") == hh_before, (st, msg(b)))

# Credential custody (round 2): the approver of a joiner answered an initial credential and that joiner never check
# each other's proposals, in either direction, and the link survives the joiner's own password change.
A2 = f"{P}.admin2"
st, ch = joiner(A2, ["ACCESS_ADMIN"], login=True)
ch = must(st, ch, "propose the custody joiner")
st, ap, _ = approve(ch["changeRef"])
ap = must(st, ap, "approve the custody joiner")
A2_INITIAL = (ap.get("credential") or {}).get("initialPassword")
check("D10 a joiner with ACCESS_ADMIN and a login is answered its credential to CHECKER", bool(A2_INITIAL), msg(ap))
ou_before = history(OU)  # round 3: a subject outside every custody link
st, m1 = mover(OU, actor=CHECKER, displayName="UA OU (custody probe 1)")
m1 = must(st, m1, "CHECKER proposes a mover")
st, b, _ = approve(m1["changeRef"], actor=A2)
check("D11 direction 1: the joiner approving its credential holder's proposal is 403 credential custody",
      st == 403 and "credential custody" in msg(b), (st, msg(b)))
st, b, _ = call("POST", f"{U}/changes/{m1['changeRef']}/reject", {"comment": "e2e custody probe rejection"}, actor=A2)
check("D12 direction 1: and so is its rejection", st == 403 and "credential custody" in msg(b), (st, msg(b)))
check("D13 the subject's ACTOR_ROLE history is unchanged by the refusals", history(OU) == ou_before)
st, b, _ = approve(m1["changeRef"], actor=ADMIN)
check("D14 control: another access administrator approves it (200)", st == 200, (st, msg(b)))
st, m2 = mover(OU, actor=A2, displayName="UA OU (custody probe 2)")
m2 = must(st, m2, "the custody joiner proposes a mover")
st, b, _ = approve(m2["changeRef"], actor=CHECKER)
check("D15 direction 2: the credential holder approving the joiner's proposal is 403 credential custody",
      st == 403 and "credential custody" in msg(b), (st, msg(b)))
st, b, _ = approve(m2["changeRef"], actor=ADMIN)
check("D16 control: another access administrator approves it (200)", st == 200, (st, msg(b)))
st, s_a2 = login(A2, A2_INITIAL)
A2_PW = f"Ua-{RUN}-Admin2-Passphrase"
SECRETS.append(A2_PW)
st2, _, _ = call("POST", "/config/api/auth/password", {"currentPassword": A2_INITIAL, "newPassword": A2_PW},
                 token=(s_a2 or {}).get("token"))
check("D17 the custody joiner sets its own password", st == 200 and st2 == 200, (st, st2))
st, m3 = mover(OU, actor=CHECKER, displayName="UA OU (custody probe 3)")
m3 = must(st, m3, "CHECKER proposes another mover")
st, b, _ = approve(m3["changeRef"], actor=A2)
check("D18 permanence: after the password change the link still refuses (403 credential custody)",
      st == 403 and "credential custody" in msg(b), (st, msg(b)))
must(*call("POST", f"{U}/changes/{m3['changeRef']}/withdraw", {"reason": "e2e custody probe withdrawn"},
           actor=CHECKER)[:2], "withdraw the custody probe")
# Round 3 (ND1): the link also stands between the checker and the change's SUBJECT, both directions.
cp_before, a2_before = history(CHECKER), history(A2)
st, m4 = mover(CHECKER, actor=ADMIN, displayName=f"UA checker (custody probe 4, {RUN})")
m4 = must(st, m4, "ADMIN proposes a mover about the credential holder")
st, b, _ = approve(m4["changeRef"], actor=A2)
check("D20a subject side: the joiner approving a change about its credential holder is 403 credential custody",
      st == 403 and "credential custody" in msg(b) and m4["changeRef"] in msg(b) and "segregation of duties" in msg(b)
      and history(CHECKER) == cp_before, (st, msg(b)))
call("POST", f"{U}/changes/{m4['changeRef']}/withdraw", {"reason": "e2e custody probe withdrawn"},
     actor=ADMIN)  # not must(): under a broken gate the probe was applied, and D20b must still run
st, m5 = mover(A2, actor=ADMIN, displayName=f"UA admin2 (custody probe 5, {RUN})")
m5 = must(st, m5, "ADMIN proposes a mover about the joiner")
st, b, _ = approve(m5["changeRef"], actor=CHECKER)
check("D20b subject side: the credential holder approving a change about the joiner is 403 credential custody",
      st == 403 and "credential custody" in msg(b) and m5["changeRef"] in msg(b) and "segregation of duties" in msg(b)
      and history(A2) == a2_before, (st, msg(b)))
call("POST", f"{U}/changes/{m5['changeRef']}/withdraw", {"reason": "e2e custody probe withdrawn"},
     actor=ADMIN)  # not must(): under a broken gate the probe was applied, and D20b must still run
st, lv = leaver(A2, actor=CHECKER)
lv = must(st, lv, "the credential holder proposes the custody joiner's leaver")
must(*approve(lv["changeRef"], actor=ADMIN)[:2], "a third person approves it (the holder may not, D20b)")
check("D19 the custody joiner has left before section E (no ACCESS_ADMIN)", history(A2)[0]["payload"].get("roles") == [],
      history(A2)[0]["payload"])

# ------------------------------------------------------------------ F
print("== F. the leaver's blockers ==")
FR, FA = f"{P}.rm", f"{P}.an"
fr_ap = apply_joiner(FR, ["RM"], login=True, proposer=CHECKER, approver=ADMIN)  # ADMIN holds FR's credential (ND1)
LEAVE.append(FR)
FR_PW = (fr_ap.get("credential") or {}).get("initialPassword")
st, fr_s = login(FR, FR_PW) if FR_PW else (0, None)
check("F0a the leaver was joined with a login and signs in once", st == 200 and (fr_s or {}).get("token"), (st, msg(fr_s)))
apply_joiner(FA, ["ANALYST"], hierarchy={"supervisor": FR})
LEAVE.append(FA)
st, cp, _ = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"UA leaver {RUN} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"UA{RUN}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
    "complexOwnership": False, "rmId": FR}, actor=RM)
cp = must(st, cp, "create the leaver's counterparty")
# Round 2 (docs-4): a pool the leaver is a member of, a task taken from its queue, an ownership transfer the leaver
# asked for and a master record the leaver submitted — each must block, each cleared by its own act.
POOL = f"UA_POOL_{RUN}"
st, pr, _ = call("POST", "/config/api/masters/ASSIGNMENT_POOL",
                 {"recordKey": POOL, "payload": {"members": [FR], "strategy": "MANUAL"}}, actor=ADMIN)
pr = must(st, pr, "propose the leaver's pool")
must(*call("POST", f"/config/api/masters/records/{pr['id']}/approve", actor=CHECKER)[:2], "approve the leaver's pool")
st, task, _ = call("POST", "/workflow/api/tasks", {"subjectType": "UserAdminProbe", "subjectRef": f"UA-{RUN}",
                   "taskType": "UA_PROBE", "queueKey": POOL}, actor=RM)
task = must(st, task, "post the leaver's task on the pool's queue")
claimed = None
for _ in range(15):   # workflow reads the new pool on its next directory refresh
    st, claimed, _ = call("POST", f"/workflow/api/tasks/{task['taskRef']}/claim", actor=FR)
    if st == 200:
        break
    time.sleep(1)
check("F0b the leaver claims the task from the pool's queue", st == 200 and (claimed or {}).get("assignee") == FR,
      (st, msg(claimed)))
st, tr, _ = call("POST", f"/counterparty/api/initiation/counterparties/{cp['id']}/ownership/request",
                 {"toRm": RM2, "mode": "ASSIGN"}, actor=FR)
tr = must(st, tr, "the leaver asks to hand the counterparty to rm.user2")
TR_REF = str(tr.get("transferId") or tr.get("id"))
st, mrec, _ = call("POST", "/config/api/masters/CODE_VALUE",
                   {"recordKey": f"UA_PENDING_{RUN}", "payload": {"label": "e2e user administration pending probe"}},
                   actor=FR)
mrec = must(st, mrec, "the leaver submits an ordinary master record")
CID = f"ua-{RUN}-client"
payload = {"name": f"UA client {RUN}", "owner": FR, "scopes": ["GET /portfolio/api/reports/**"], "rateTier": "STANDARD",
           "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 30 * 86400)),
           "purpose": "e2e user administration leaver probe"}
st, rec, _ = call("POST", "/config/api/masters/API_CLIENT", {"recordKey": CID, "payload": payload}, actor=ADMIN)
rec = must(st, rec, "propose the API client")
api_ok = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)[0] == 200
check("F0 an API client owned by the leaver is registered", api_ok)
F_SECTIONS = ("rmOfRecord", "tasks", "reports", "pools", "ownershipTransfers", "pendingApprovals", "apiClients")


def has(secs, key, ref):
    return any(ref in str(i.get("ref")) for i in secs[key]["items"] if i.get("blocking"))


st, rd, _ = call("GET", f"{U}/{FR}/leaver-readiness", actor=ADMIN)
secs = {s["key"]: s for s in (rd or {}).get("sections", [])}
for _k in F_SECTIONS:
    secs.setdefault(_k, {"key": _k, "source": None, "items": []})  # a missing section fails F1, never a crash
check("F1 the readiness names every blocker with its source",
      st == 200 and rd["ready"] is False
      and has(secs, "rmOfRecord", cp["reference"]) and has(secs, "tasks", task["taskRef"]) and has(secs, "reports", FA)
      and has(secs, "pools", POOL) and has(secs, "ownershipTransfers", TR_REF)
      and has(secs, "pendingApprovals", f"master {mrec['id']}")
      and (not api_ok or has(secs, "apiClients", CID))
      and all(s["source"] for s in secs.values()), (st, rd))
st, lv = leaver(FR)
lv = must(st, lv, "propose the leaver")


def fr_state():
    return (json.dumps(history(FR), sort_keys=True),
            db_rows("SELECT id, username, actor_key, password_hash, active, password_change_required, credential_expires_at,"
                    " disabled_at, disabled_by FROM app_users WHERE lower(actor_key) = ?", (FR,)),
            db_rows("SELECT jti, subject, issued_at, expires_at, ended_at, ended_reason, ended_by FROM auth_sessions"
                    " WHERE lower(subject) = ? ORDER BY id", (FR,)))


fr_before = fr_state()
st, b, _ = approve(lv["changeRef"])
m = msg(b)
check("F2 the approval is 409 LEAVER_BLOCKED naming each section and reference",
      refused(st, b, 409, "LEAVER_BLOCKED") and all(k in m for k in F_SECTIONS if k != "apiClients" or api_ok)
      and cp["reference"] in m and task["taskRef"] in m and FA in m and POOL in m and f"ownershipTransfers: 1 ({TR_REF};" in m
      and f"master {mrec['id']}" in m and (not api_ok or CID in m), (st, m))
check("F3 nothing changed: FR's history, login row and session rows are byte-identical across the refusal",
      fr_state() == fr_before and history(FR)[0]["payload"]["roles"] == ["RM"] and fr_before[2], fr_before[1:])
# clear each with its own act
must(*call("POST", f"/counterparty/api/initiation/ownership/{TR_REF}/decision?accept=false", actor=RM2)[:2],
     "rm.user2 declines the transfer")
must(*call("POST", f"/config/api/masters/records/{mrec['id']}/reject", {"reason": "e2e leaver probe rejected"},
           actor=CHECKER)[:2], "a checker rejects the leaver's pending record")
st, res, _ = call("POST", "/counterparty/api/initiation/ownership/reassign-book",
                  {"fromRm": FR, "toRm": RM, "reason": "RM_LEFT_ORGANISATION", "note": "e2e leaver"}, actor=HEAD)
res = must(st, res, "reassign the leaver's book")
must(*call("POST", f"/counterparty/api/initiation/ownership/batch/{res['batchRef']}/decision?accept=true", actor=RM)[:2],
     "the receiving RM accepts")
st, b, _ = call("POST", f"/workflow/api/tasks/{task['taskRef']}/complete", {"note": "e2e"}, actor=FR)
check("F4 the leaver's task is completed by them", st == 200, (st, msg(b)))
st, pr2, _ = call("POST", "/config/api/masters/ASSIGNMENT_POOL",
                  {"recordKey": POOL, "payload": {"members": [RM], "strategy": "MANUAL"}}, actor=ADMIN)
pr2 = must(st, pr2, "propose the pool without the leaver")
must(*call("POST", f"/config/api/masters/records/{pr2['id']}/approve", actor=CHECKER)[:2], "approve the pool without the leaver")
st, mvA = mover(FA, hierarchy={"supervisor": ADMIN})
mvA = must(st, mvA, "propose the report's mover")
must(*approve(mvA["changeRef"])[:2], "approve the report's mover")
if api_ok:
    cur = call("GET", f"/config/api/masters/API_CLIENT/{CID}", actor=ADMIN)[1]
    st, rec, _ = call("POST", "/config/api/masters/API_CLIENT", {"recordKey": CID, "payload": {**cur["payload"], "owner": ADMIN}},
                      actor=CHECKER)
    rec = must(st, rec, "move the API client's owner")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=ADMIN)[:2], "approve the owner move")
st, rd, _ = call("GET", f"{U}/{FR}/leaver-readiness", actor=ADMIN)
check("F5 the readiness is ready once each blocker is moved by its own act", st == 200 and rd["ready"] is True, rd)
cp_before = call("GET", f"/counterparty/api/counterparties/{cp['id']}")[1]
st_tb, task_before, _ = call("GET", f"/workflow/api/tasks/{task['taskRef']}", actor=ADMIN)
st, b, _ = approve(lv["changeRef"])
live = db_rows("SELECT count(*) FROM auth_sessions WHERE lower(subject) = ? AND ended_at IS NULL", (FR,))
check("F6 the leaver is applied: roles [], no org unit, leftAt / leftBy, login DISABLED, the session ended",
      st == 200 and history(FR)[0]["payload"]["roles"] == [] and history(FR)[0]["payload"].get("leftBy") == CHECKER
      and "orgUnit" not in history(FR)[0]["payload"] and (b.get("outcome") or {}).get("login") == "DISABLED"
      and (b.get("outcome") or {}).get("sessionsEnded", 0) >= 1 and live == [(0,)], (st, msg(b), live))
check("F7 its decision stored the readiness it was decided on", isinstance(b.get("decidedOn"), dict)
      and b["decidedOn"].get("ready") is True, b.get("decidedOn"))
cp_after = call("GET", f"/counterparty/api/counterparties/{cp['id']}")[1]
st_ta, task_after, _ = call("GET", f"/workflow/api/tasks/{task['taskRef']}", actor=ADMIN)
check("F8 the counterparty and the task (read by its own GET, 200) are byte-identical across the approval",
      st_tb == 200 and st_ta == 200
      and json.dumps(cp_before, sort_keys=True) == json.dumps(cp_after, sort_keys=True)
      and json.dumps(task_before, sort_keys=True) == json.dumps(task_after, sort_keys=True), (st_tb, st_ta))
check("F8b the counterparty's RM of record is rm.user, set by the ownership handshake", (cp_after or {}).get("rmId") == RM,
      (cp_after or {}).get("rmId"))
LEAVE.remove(FR)
st, b = leaver(FR)
check("F9 a leaver of a person who left is 409 PERSON_LEFT", refused(st, b, 409, "PERSON_LEFT"), (st, msg(b)))
st, b = mover(FR, roles=["RM"])
check("F10 a mover of a person who left is 409 (their return is a joiner)", refused(st, b, 409, "PERSON_LEFT"), (st, msg(b)))
st, rj = joiner(FR, ["ANALYST"])
check("F11 their return is a JOINER of the same key", st == 200, (st, msg(rj)))
if st == 200:
    must(*approve(rj["changeRef"])[:2], "approve the return")
    LEAVE.append(FR)
# Round 2 (u4d-backend-5): a MOVER that removes RM is refused under its own code while the person is an RM of record.
FR2 = f"{P}.rm2"
apply_joiner(FR2, ["RM"])
LEAVE.append(FR2)
st, cp2, _ = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"UA mover {RUN} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"UAM{RUN}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
    "complexOwnership": False, "rmId": FR2}, actor=RM)
cp2 = must(st, cp2, "create the mover's counterparty")
st, mv2 = mover(FR2, roles=["ANALYST"])
check("F2b' a mover removing RM from an RM of record is proposed (the check is at approval)", st == 200, (st, msg(mv2)))
if st == 200:
    st, b, _ = approve(mv2["changeRef"])
    check("F2b the approval is 409 ROLE_STILL_EXERCISED naming the counterparty, ACTOR_ROLE unchanged",
          refused(st, b, 409, "ROLE_STILL_EXERCISED") and cp2["reference"] in msg(b)
          and "LEAVER_BLOCKED" not in msg(b) and history(FR2)[0]["payload"]["roles"] == ["RM"], (st, msg(b)))
    st, res2, _ = call("POST", "/counterparty/api/initiation/ownership/reassign-book",
                       {"fromRm": FR2, "toRm": RM, "reason": "RM_LEFT_ORGANISATION", "note": "e2e mover"}, actor=HEAD)
    res2 = must(st, res2, "reassign the mover's book")
    must(*call("POST", f"/counterparty/api/initiation/ownership/batch/{res2['batchRef']}/decision?accept=true",
               actor=RM)[:2], "the receiving RM accepts the mover's book")
    st, b, _ = approve(mv2["changeRef"])
    check("F2c once the book is reassigned the mover applies (roles [ANALYST])",
          st == 200 and history(FR2)[0]["payload"]["roles"] == ["ANALYST"], (st, msg(b)))

# ------------------------------------------------------------------ G
print("== G. the leaver's sessions ==")
st, s4 = login(J1, NEWPW)
T_J1 = must(st, s4, "sign in J1")["token"]
st, me, _ = call("GET", "/config/api/auth/me", token=T_J1)
check("G0 J1's token is accepted before the leaver", st == 200, (st, msg(me)))
st, lvj = leaver(J1)
lvj = must(st, lvj, "propose J1's leaver")
minted, stop_flag = [], threading.Event()


def racer():
    while not stop_flag.is_set():
        s, b, _ = call("POST", "/config/api/auth/login", {"username": J1, "password": NEWPW})
        if s == 200 and isinstance(b, dict) and b.get("token"):
            minted.append(b["token"])


th = threading.Thread(target=racer)
th.start()
time.sleep(1.0)
st, b, _ = approve(lvj["changeRef"])
time.sleep(1.0)
stop_flag.set()
th.join()
check("G1 the leaver is applied while sign-ins race it", st == 200 and b["outcome"]["login"] == "DISABLED", (st, msg(b)))
LEAVE.remove(J1)
ok, last = gateway_refuses(T_J1)
check("G2 the leaver's token is refused at the gateway within 15 s (Token revoked)", ok, last)
raced = [t for t in minted]
still = [t for t in raced if not gateway_refused_once(t)[0]]
check(f"G3 every token minted by a racing sign-in ({len(raced)}) is refused", raced and not still, (len(raced), len(still)))
st, b, _ = call("GET", "/config/api/auth/me", token=T_RM)
check("G4 another person's session is unaffected", st == 200, (st, msg(b)))
rows = db_rows("SELECT ended_reason, ended_by FROM auth_sessions WHERE lower(subject) = ? AND ended_at IS NULL"
               " AND expires_at > ?", (J1, int(time.time() * 1000)))
ended = db_rows("SELECT ended_reason, ended_by FROM auth_sessions WHERE lower(subject) = ? AND ended_reason LIKE 'LEAVER%'",
                (J1,))
check("G5 no registered session of the leaver is live; the swept ones are ended LEAVER by the approver",
      not rows and ended and all(e[1] == CHECKER and lvj["changeRef"] in e[0] for e in ended), (rows, ended[:3]))
st, b = login(J1, NEWPW)
check("G6 the leaver cannot sign in", st == 401, (st, msg(b)))
row = db_rows("SELECT active, disabled_by, disabled_at IS NOT NULL, password_hash IS NOT NULL FROM app_users WHERE actor_key = ?", (J1,))
check("G7 the login row is disabled by the approver, its hash kept", row == [(0, CHECKER, 1, 1)], row)

# ------------------------------------------------------------------ I
print("== I. concurrency ==")
CI = f"{P}.ci"
results = []


def prop():
    results.append(joiner(CI, ["ANALYST"]))


ts = [threading.Thread(target=prop) for _ in range(2)]
[t.start() for t in ts]
[t.join() for t in ts]
codes = sorted(r[0] for r in results)
check("I1 two simultaneous proposals: one 200, one 409 USER_CHANGE_PENDING",
      codes == [200, 409] and any(refused(r[0], r[1], 409, "USER_CHANGE_PENDING") for r in results), codes)
ref = next((r[1]["changeRef"] for r in results if r[0] == 200), None)
apps = []


def appr():
    apps.append(approve(ref))


ts = [threading.Thread(target=appr) for _ in range(2)]
[t.start() for t in ts]
[t.join() for t in ts]
codes = sorted(a[0] for a in apps)
check("I2 two simultaneous approvals: one 200, one 409 USER_CHANGE_NOT_PENDING", codes == [200, 409], codes)
check("I3 exactly one ACTOR_ROLE version was written", len(history(CI)) == 1, history(CI))
LEAVE.append(CI)

# ------------------------------------------------------------------ E, L, H: a private config-service
print("== E. the ACCESS_ADMIN minimum (private config-service, minimum = the holders + 2) ==")
holders = {p["actorKey"] for p in call("GET", U, actor=ADMIN)[1]["people"] if "ACCESS_ADMIN" in p["roles"]}
check("E0 the shared stack's ACCESS_ADMIN holders are measured", len(holders) >= 2, holders)
st, b = mover(CHECKER, roles=[r for r in history(CHECKER)[0]["payload"]["roles"] if r != "ACCESS_ADMIN"] or ["COMPLIANCE"])
if len(holders) <= 2:
    check("E1 on the shared stack (minimum 2), removing ACCESS_ADMIN from one of two is 409 ACCESS_ADMIN_MINIMUM",
          refused(st, b, 409, "ACCESS_ADMIN_MINIMUM"), (st, msg(b)))
else:
    check("E1 (shared stack holds more than two holders: proposal allowed)", st in (200, 409), (st, msg(b)))
    if st == 200:
        call("POST", f"{U}/changes/{b['changeRef']}/withdraw", {"reason": "e2e minimum probe withdrawn"}, actor=ADMIN)
# Round 2 (docs-11), round 3: the private minimum is derived from the holders IN THE COPY the private service counts,
# so a holder left behind by another run (or planted in the copy) moves the numbers, not the verdict. The server
# clamps the minimum to 10.
ptmp = copy_live_store("ua-config-")
if os.environ.get("UA_PLANT_COPY_ADMIN"):  # proof hook: a holder present only in the copy
    with sqlite3.connect(os.path.join(ptmp, "config.db"), timeout=30) as con:
        con.execute("INSERT INTO master_records (id, master_type, record_key, payload, status, version, maker, created_at) "
                    "SELECT max(id) + 1, 'ACTOR_ROLE', ?, ?, 'ACTIVE', 1, 'e2e.plant', created_at FROM master_records",
                    (f"{P}.plant", json.dumps({"displayName": "UA planted holder", "roles": ["ACCESS_ADMIN"]})))
copy_holders = store_access_admins(os.path.join(ptmp, "config.db"))
MIN = len(copy_holders) + 2
proc, PB, up = None, None, False
if MIN > 10:
    check(f"E2 the copy holds {len(copy_holders)} ACCESS_ADMIN holders: a minimum of {MIN} is above the clamp (10), "
          "so E2-E5 cannot run", False, sorted(copy_holders))
else:
    proc, PB, up = boot_config(ptmp, {"HELIX_USER_ADMIN_MIN_ACCESS_ADMINS": str(MIN)})
    vc0 = call("GET", "/api/users", actor=ADMIN, base=PB)[1] if up else {}
    check(f"E2 a private config-service came up over a copy of the live store, minimum {MIN} ({len(copy_holders)} "
          "holders in the copy + 2), and it counts the same holders", up and (vc0 or {}).get("accessAdmins") == len(copy_holders),
          (up, (vc0 or {}).get("accessAdmins"), sorted(copy_holders)))
if up:
    A1, A2, A3 = f"{P}.adm1", f"{P}.adm2", f"{P}.adm3"
    for k in (A1, A2):
        apply_joiner(k, ["ACCESS_ADMIN"], base=PB)
    st, b = leaver(A1, base=PB)
    check(f"E3 with {MIN} holders (the minimum), a leaver of one is refused at proposal (409 ACCESS_ADMIN_MINIMUM)",
          refused(st, b, 409, "ACCESS_ADMIN_MINIMUM"), (st, msg(b)))
    apply_joiner(A3, ["ACCESS_ADMIN"], base=PB)
    st, l1 = leaver(A1, base=PB)
    l1 = must(st, l1, f"propose A1's leaver with {MIN + 1} holders")
    st, l2 = leaver(A2, base=PB)
    l2 = must(st, l2, f"propose A2's leaver with {MIN + 1} holders")
    must(*approve(l2["changeRef"], base=PB)[:2], "approve A2's leaver")
    st, b, _ = approve(l1["changeRef"], base=PB)
    check("E4 the count moved meanwhile: the approval is 409 ACCESS_ADMIN_MINIMUM, nothing written",
          refused(st, b, 409, "ACCESS_ADMIN_MINIMUM")
          and call("GET", f"/api/masters/ACTOR_ROLE/{A1}", actor=ADMIN, base=PB)[1]["payload"]["roles"] == ["ACCESS_ADMIN"],
          (st, msg(b)))
    st, sm = mover(A3, base=PB, displayName="UA admin three (renamed)")
    sm = must(st, sm, "propose a mover about an access administrator")
    st, b, _ = approve(sm["changeRef"], actor=A3, base=PB)
    check("E4b an access administrator cannot approve a change about themselves (403)", st == 403, (st, msg(b)))
    call("POST", f"/api/users/changes/{sm['changeRef']}/withdraw", {"reason": "e2e self-approval probe withdrawn"},
         actor=ADMIN, base=PB)
    st, vc, _ = call("GET", "/api/users/vocabulary", actor=ADMIN, base=PB)
    check("E5 the vocabulary states the minimum in force", st == 200 and vc.get("minAccessAdmins") == MIN, vc)

    print("== L. an unused initial credential expires (private config-service) ==")
    LJ = f"{P}.exp"
    ap = apply_joiner(LJ, ["ANALYST"], login=True, base=PB)
    LPW = ap["credential"]["initialPassword"]
    stop(proc)
    pdb = os.path.join(ptmp, "config.db")
    with sqlite3.connect(pdb, timeout=30) as con:
        con.execute("UPDATE app_users SET credential_expires_at = created_at WHERE actor_key = ?", (LJ,))
    dead = f"http://127.0.0.1:{free_port()}"
    # Round 2 (Q-c): a private risk-service whose role cache lives 600 s reads this private config-service, which
    # names it as risk; workflow and counterparty stay on a closed port (their pushes fail and are stated).
    # Round 3 (ND5): cport is unbound while risk boots, so another process can take it; when config then fails on
    # a port in use, both are stopped and booted again on a new port (at most three tries).
    rtmp = tempfile.mkdtemp(prefix="ua-risk-")
    otmp = tempfile.mkdtemp(prefix="ua-orig-")   # ND3: the private origination-service's own store
    clog = os.path.join(ptmp, "config.log")
    held = None
    for attempt in range(3):
        cport = free_port()
        if attempt == 0 and os.environ.get("UA_HOLD_CPORT"):  # proof hook: someone else takes the port meanwhile
            held = socket.socket()
            held.bind(("127.0.0.1", cport))
            held.listen(1)
        mark = os.path.getsize(clog) if os.path.exists(clog) else 0
        rproc, RB, rup = boot_risk(rtmp, f"http://127.0.0.1:{cport}")
        oproc, OB, oup = boot_origination(otmp, f"http://127.0.0.1:{cport}")
        proc, PB, up = boot_config(ptmp, {"HELIX_USER_ADMIN_MIN_ACCESS_ADMINS": str(MIN), "WORKFLOW_SERVICE_URL": dead,
                                          "COUNTERPARTY_SERVICE_URL": dead, "RISK_SERVICE_URL": RB,
                                          "ORIGINATION_SERVICE_URL": OB}, port=cport)
        if up:
            break
        with open(clog, errors="replace") as fh:
            fh.seek(mark)
            port_taken = "already in use" in fh.read()
        stop(proc)
        stop(rproc)
        stop(oproc)
        if held:
            held.close()
            held = None
        if not port_taken:
            break
        print(f"NOTE  the private config-service's port {cport} was taken; booting both again (try {attempt + 2})")
    check("L0 the private config-service came back up (workflow and counterparty on a closed port)", up)
    if up:
        st, b = login(LJ, LPW, base=PB)
        reason = db_rows("SELECT reason FROM login_events WHERE username = ? ORDER BY id DESC LIMIT 1", (LJ,), db=pdb)
        check("L1 the expired initial credential is refused with the uniform words, reason INITIAL_CREDENTIAL_EXPIRED",
              st == 401 and reason == [("INITIAL_CREDENTIAL_EXPIRED",)] and msg(b) == BAD_PASSWORD_SENTENCE,
              (st, msg(b), BAD_PASSWORD_SENTENCE, reason))

        print("== H. fail closed when an owner cannot be read ==")
        HL = f"{P}.hl"
        apply_joiner(HL, ["ANALYST"], base=PB)
        st, rd, _ = call("GET", f"/api/users/{HL}/leaver-readiness", actor=ADMIN, base=PB)
        ns = {s["key"]: s for s in (rd or {}).get("sections", [])}
        check("H1 the readiness states the owners NOT_STATED with a reason, never an empty clean list",
              st == 200 and rd["ready"] is False and ns["tasks"]["status"] == "NOT_STATED" and ns["tasks"].get("reason")
              and ns["rmOfRecord"]["status"] == "NOT_STATED" and ns["ownershipTransfers"]["status"] == "NOT_STATED"
              and ns["reports"]["status"] == "READ", (st, rd))
        st, hl = leaver(HL, base=PB)
        hl = must(st, hl, "propose the fail-closed leaver")
        st, b, _ = approve(hl["changeRef"], base=PB)
        check("H2 the approval is 502 LEAVER_READINESS_UNREADABLE and nothing is written",
              refused(st, b, 502, "LEAVER_READINESS_UNREADABLE")
              and call("GET", f"/api/masters/ACTOR_ROLE/{HL}", actor=ADMIN, base=PB)[1]["payload"]["roles"] == ["ANALYST"]
              and call("GET", f"/api/users/changes/{hl['changeRef']}", actor=ADMIN, base=PB)[1]["status"] == "PENDING",
              (st, msg(b)))
        call("POST", f"/api/users/changes/{hl['changeRef']}/withdraw", {"reason": "e2e fail-closed leaver withdrawn"},
             actor=ADMIN, base=PB)
        st, mv2 = mover(HL, base=PB, roles=["ANALYST", "CREDIT_OFFICER"])
        st2, b2, _ = approve(mv2["changeRef"], base=PB) if st == 200 else (st, mv2, {})
        check("H3 a mover that removes no RM needs no owner read and applies", st == 200 and st2 == 200, (st, st2, msg(b2)))
        print("== N. a removed role is pushed to every service's role cache after the commit (owner Q-c) ==")
        check("N0 the private risk-service (role cache 600 s) is up", rup)
        if rup:
            call("POST", "/api/governance/rbac/cache/invalidate", base=RB)   # fixture: risk reads the roles as they are now
            st, pr, _ = call("GET", f"/api/governance/rbac/principal?actor={HL}", base=RB)
            check("N1 before the mover risk-service reads CREDIT_OFFICER for the person",
                  st == 200 and "CREDIT_OFFICER" in (pr or {}).get("roles", []), (st, pr))
            st, mvq = mover(HL, base=PB, roles=["ANALYST"])
            stq, bq, _ = approve(mvq["changeRef"], base=PB) if st == 200 else (st, mvq, {})
            push = (bq or {}).get("rbacCachePush") or {}
            by = {x.get("service"): x for x in push.get("services", [])}
            check("N2 a mover removing a non-RM role needs no owner read and applies (200)", stq == 200, (st, stq, msg(bq)))
            check("N3 the answer states each service's push: risk PUSHED, workflow and counterparty FAILED with a reason",
                  push.get("removedRoles") == ["CREDIT_OFFICER"] and len(by) == 8
                  and by.get("risk-service", {}).get("status") == "PUSHED"
                  and by.get("workflow-service", {}).get("status") == "FAILED" and by["workflow-service"].get("reason")
                  and by.get("counterparty-service", {}).get("status") == "FAILED"
                  and sorted(push.get("failed", [])) == sorted(k for k, v in by.items() if v.get("status") != "PUSHED"),
                  push)
            st, pr, _ = call("GET", f"/api/governance/rbac/principal?actor={HL}", base=RB)
            check("N4 risk-service no longer reads the removed role at once (well inside its 600 s cache life)",
                  st == 200 and (pr or {}).get("roles") == ["ANALYST"], (st, pr))
            st, ev, _ = call("GET", f"/api/audit/subject?type=UserChange&id={mvq.get('changeRef')}",
                             actor=ADMIN, base=PB)
            failed_ev = [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == "USER_CHANGE_RBAC_PUSH_FAILED"]
            check("N5 each failed push is stamped on config's trail with the service and the reason",
                  {(e.get("detail") or {}).get("service") for e in failed_ev} >= {"workflow-service", "counterparty-service"}
                  and all((e.get("detail") or {}).get("reason") for e in failed_ev), (st, [e.get("summary") for e in failed_ev]))
            check("N6 the change is APPLIED despite the failed pushes",
                  call("GET", f"/api/users/changes/{mvq.get('changeRef')}", actor=ADMIN, base=PB)[1].get("status") == "APPLIED")
        print("== N (ND3). a MOVER that only narrows the org unit is pushed too; a unit-scoped read sees it at once ==")
        check("N7 the private origination-service (role cache 600 s) is up", oup)
        if oup:
            # Fixture, on the private store only: a zone under the root and a region under the zone, and the
            # deal-list-own-unit action (shipped with no role) granted to ANALYST.
            st, os_rec, _ = call("GET", "/api/masters/ORG_STRUCTURE/DEFAULT", actor=ADMIN, base=PB)
            lv = [x.get("code") for x in ((os_rec or {}).get("payload") or {}).get("levels") or []]
            st, voc_p, _ = call("GET", "/api/users/vocabulary", actor=ADMIN, base=PB)
            roots = [u.get("code") for u in (voc_p or {}).get("orgUnits", []) if lv and u.get("level") == lv[0]]
            if len(lv) < 3 or not roots:
                check("N8 the private store holds an org structure of three levels or more and an active root unit",
                      False, (lv, roots))
            else:
                NZ, NR = f"UAZ{RUN}", f"UAR{RUN}"
                put_master("ORG_UNIT", NZ, {"code": NZ, "level": lv[1], "parent": roots[0], "name": f"UA zone {RUN}",
                                            "active": True}, PB)
                put_master("ORG_UNIT", NR, {"code": NR, "level": lv[2], "parent": NZ, "name": f"UA region {RUN}",
                                            "active": True}, PB)
                st, ar, _ = call("GET", "/api/masters/ACTION_ROLE/deal-list-own-unit", actor=ADMIN, base=PB)
                ar_p = dict((ar or {}).get("payload") or {})
                ar_p["roles"] = sorted(set(ar_p.get("roles") or []) | {"ANALYST"})
                put_master("ACTION_ROLE", "deal-list-own-unit", ar_p, PB)
                NU = f"{P}.nu"
                st, ch = joiner(NU, ["ANALYST"], base=PB, org_unit=NZ)
                ch = must(st, ch, "propose the unit reader's joiner")
                must(*approve(ch["changeRef"], base=PB)[:2], "approve the unit reader's joiner")
                call("POST", "/api/governance/rbac/cache/invalidate", base=OB)   # fixture: origination reads them as now

                def unit_read():
                    st_, b_, _ = call("GET", "/api/applications/in-unit", actor=NU, base=OB)
                    return st_, ((b_ or {}).get("scope") or {}) if isinstance(b_, dict) else {}, b_

                st, sc, b = unit_read()
                check("N8 before the mover origination's unit-scoped deal list reads the zone",
                      st == 200 and sc.get("unit") == NZ and sc.get("unitLevel") == lv[1], (st, b))
                st, mvn = mover(NU, base=PB, orgUnit=NR)
                stn, bn, _ = approve(mvn["changeRef"], base=PB) if st == 200 else (st, mvn, {})
                pushn = (bn or {}).get("rbacCachePush") or {}
                byn = {x.get("service"): x for x in pushn.get("services", [])}
                rec = call("GET", f"/api/masters/ACTOR_ROLE/{NU}", actor=ADMIN, base=PB)[1] or {}
                check("N9 a MOVER that only narrows the org unit (roles unchanged) applies and is pushed: no role "
                      "removed, the unit before and after stated, origination PUSHED",
                      stn == 200 and (rec.get("payload") or {}).get("roles") == ["ANALYST"]
                      and (rec.get("payload") or {}).get("orgUnit") == NR and pushn.get("removedRoles") == []
                      and pushn.get("orgUnit") == {"before": NZ, "after": NR}
                      and byn.get("origination-service", {}).get("status") == "PUSHED", (st, stn, msg(bn), pushn))
                st, sc, b = unit_read()
                check("N10 origination's unit-scoped deal list reads the narrowed region at once (well inside its "
                      "600 s cache life)", st == 200 and sc.get("unit") == NR and sc.get("unitLevel") == lv[2], (st, b))
                st, mvd = mover(NU, base=PB, displayName=f"UA unit reader {RUN} (renamed)")
                std, bd, _ = approve(mvd["changeRef"], base=PB) if st == 200 else (st, mvd, {})
                check("N11 a display-name-only mover (roles and unit unchanged) applies and pushes nothing",
                      std == 200 and isinstance(bd, dict) and "rbacCachePush" not in bd, (st, std, msg(bd)))
                st, mvw = mover(NU, base=PB, orgUnit=NZ)
                stw, bw, _ = approve(mvw["changeRef"], base=PB) if st == 200 else (st, mvw, {})
                pushw = (bw or {}).get("rbacCachePush") or {}
                st, sc, b = unit_read()
                check("N12 a widening move is pushed too, and the deal list reads the zone again at once",
                      stw == 200 and pushw.get("orgUnit") == {"before": NR, "after": NZ} and st == 200
                      and sc.get("unit") == NZ, (stw, msg(bw), pushw, st, b))
                # Batch 3 (B3-04): the stored unit is read the way a proposed one is (trimmed, blank = none). A
                # payload holding the zone padded (planted beneath the API on the private store) and a mover
                # re-stating the same zone: the record is rewritten in normal form, but it is not a move, so nothing
                # is pushed (before the fix ' Z ' vs 'Z' read as a move and was pushed).
                with sqlite3.connect(os.path.join(ptmp, "config.db"), timeout=30) as con:
                    row = con.execute("SELECT id, payload FROM master_records WHERE master_type = 'ACTOR_ROLE' "
                                      "AND record_key = ? AND status = 'ACTIVE'", (NU,)).fetchone()
                    planted = 0
                    if row:
                        pp = json.loads(row[1])
                        pp["orgUnit"] = f" {NZ} "
                        planted = con.execute("UPDATE master_records SET payload = ? WHERE id = ?",
                                              (json.dumps(pp), row[0])).rowcount
                st, mvp = mover(NU, base=PB, orgUnit=NZ)
                stp, bp, _ = approve(mvp["changeRef"], base=PB) if st == 200 else (st, mvp, {})
                rec = call("GET", f"/api/masters/ACTOR_ROLE/{NU}", actor=ADMIN, base=PB)[1] or {}
                check("N13 a mover re-stating the zone a stored payload holds padded applies, writes it in normal "
                      "form, and is no org-unit move: nothing pushed",
                      planted == 1 and stp == 200 and isinstance(bp, dict) and "rbacCachePush" not in bp
                      and (rec.get("payload") or {}).get("orgUnit") == NZ, (planted, st, stp, msg(bp)))
        HR = f"{P}.hr"
        apply_joiner(HR, ["RM"], base=PB)
        st, mv3 = mover(HR, base=PB, roles=["ANALYST"])
        st3, b3, _ = approve(mv3["changeRef"], base=PB) if st == 200 else (st, mv3, {})
        check("H4 a mover removing RM with the owners unreadable is 502 ROLE_STILL_EXERCISED_UNREADABLE, nothing written",
              refused(st3, b3, 502, "ROLE_STILL_EXERCISED_UNREADABLE")
              and call("GET", f"/api/masters/ACTOR_ROLE/{HR}", actor=ADMIN, base=PB)[1]["payload"]["roles"] == ["RM"],
              (st, st3, msg(b3)))
    stop(proc)
    stop(rproc)
    stop(oproc)
    scan_private(rtmp, "K2b'")
    scan_private(otmp, "K2b''")
    shutil.rmtree(rtmp, ignore_errors=True)
    shutil.rmtree(otmp, ignore_errors=True)
stop(proc)
scan_private(ptmp, "K2b")
shutil.rmtree(ptmp, ignore_errors=True)

# ------------------------------------------------------------------ J
print("== J. rows present: the lane's migrations over a store populated by the cut ==")
if True:
    jtmp = tempfile.mkdtemp(prefix="ua-cut-")
    jdb = os.path.join(jtmp, "config.db")
    j_jvm, j_path = (), "a store populated by the cut's jar"
    if CUT_DB and os.path.exists(CUT_DB):
        shutil.copy(CUT_DB, jdb)
        print(f"  NOTE  the store is one populated by the cut's jar ({CUT_DB})")
    else:
        # No cut store supplied: take the live store back to its pre-lane shape (the lane's two migrations undone,
        # their history rows removed), keeping every login row — the same rows-present starting point.
        src = sqlite3.connect(f"file:{CONFIG_DB}?mode=ro", uri=True)
        dst = sqlite3.connect(jdb)
        src.backup(dst)
        src.close()
        for stmt in ("DROP TABLE IF EXISTS user_admin_changes", "DROP TABLE IF EXISTS auth_sessions",
                     "ALTER TABLE app_users DROP COLUMN password_change_required",
                     "ALTER TABLE app_users DROP COLUMN credential_expires_at",
                     "ALTER TABLE app_users DROP COLUMN disabled_at", "ALTER TABLE app_users DROP COLUMN disabled_by",
                     "DELETE FROM flyway_schema_history WHERE version IN ('2.550', '2.551')"):
            dst.execute(stmt)
        dst.commit()
        dst.close()
        print("  NOTE  no cut store supplied (UA_CUT_POPULATED_DB): the live store taken back to its pre-lane shape")
        j_path = "the live store taken back to its pre-lane shape"

        def vkey(v):
            return tuple(int(x) for x in str(v).split("."))

        above = [v for (v,) in db_rows("SELECT version FROM flyway_schema_history WHERE success = 1 AND version IS NOT NULL",
                                       db=jdb) if vkey(v) > (2, 551)]
        if above:
            # Round 2 (docs-5): a later lane's migration is already applied, so V2.550 / V2.551 now sort below the
            # store's tip and validate-on-migrate would refuse them. This path only: out-of-order for this boot.
            j_jvm = ("-Dspring.flyway.out-of-order=true",)
            j_path += f", booted out-of-order (applied above 2.551: {', '.join(sorted(above, key=vkey))})"
            print(f"  NOTE  the copy already holds {', '.join(sorted(above, key=vkey))} above V2.551: this boot runs with "
                  "spring.flyway.out-of-order=true (this fallback path only)")
    old_cols = "id, username, actor_key, display_name, password_hash, active"
    before = db_rows(f"SELECT {old_cols} FROM app_users ORDER BY id", db=jdb)
    tip_before = db_rows("SELECT max(installed_rank) FROM flyway_schema_history", db=jdb)
    proc, JB, up = boot_config(jtmp, jvm=j_jvm)
    check(f"J1 the lane's config-service boots over {j_path}", up)
    if up:
        mig = db_rows("SELECT version, success FROM flyway_schema_history WHERE version IN ('2.550', '2.551') ORDER BY version",
                      db=jdb)
        check("J2 V2.550 and V2.551 applied successfully", mig == [("2.550", 1), ("2.551", 1)], mig)
        after = db_rows(f"SELECT {old_cols} FROM app_users ORDER BY id", db=jdb)
        check(f"J3 every login row ({len(before)}) keeps its old columns byte-identical", before and after[:len(before)] == before,
              (len(before), len(after)))
        new = db_rows("SELECT count(*) FROM app_users WHERE password_change_required <> 0 OR credential_expires_at IS NOT NULL"
                      " OR disabled_at IS NOT NULL OR disabled_by IS NOT NULL", db=jdb)
        check("J4 the new columns default (flag false, timestamps NULL)", new == [(0,)], new)
        empty = (db_rows("SELECT count(*) FROM user_admin_changes", db=jdb), db_rows("SELECT count(*) FROM auth_sessions", db=jdb))
        check("J5 the new tables start empty", empty == ([(0,)], [(0,)]), empty)
        st, sh, _ = call("GET", "/api/schema/health", base=JB)
        check("J6 the schema self-check on the migrated store is OK (GET /api/schema/health)",
              st == 200 and (sh or {}).get("ok") is True and (sh or {}).get("status") == "OK", (st, sh))
        st, sl = login(RM, "Helix@2026", base=JB)
        check("J7 a seeded sign-in on the migrated store answers its old keys only",
              st == 200 and set(sl) == {"actor", "displayName", "expiresInSeconds", "roles", "token"}, (st, sorted(sl or {})))
    print("  NOTE  the lane's jar cannot boot below V2.551 (its entities name the new columns), so "
          "e2e_flyway_migration's phase 1 cannot run it; this section is its rows-present proof")
    stop(proc)
    scan_private(jtmp, "K2c")
    shutil.rmtree(jtmp, ignore_errors=True)

# ------------------------------------------------------------------ cleanup: every ua person ends as a leaver
print("== cleanup: every ua person leaves ==")
for k in list(LEAVE):
    try:
        if history(k) and history(k)[0]["payload"].get("roles"):
            apply_leaver(k)
    except SystemExit:
        raise
left = [k for k in LEAVE if history(k) and history(k)[0]["payload"].get("roles")]
check("Z1 every ua person of this run has left", not left, left)
if api_ok:
    call("POST", f"/config/api/api-clients/{CID}/revoke", {"reason": "e2e user administration cleanup"}, actor=ADMIN)

# ------------------------------------------------------------------ K
print("== K. no secret anywhere ==")
secrets = [s for s in SECRETS if s and s not in ("Helix@2026",) and len(s) >= 12]
con = sqlite3.connect(f"file:{CONFIG_DB}?mode=ro", uri=True, timeout=30)
dump = "\n".join(con.iterdump())
con.close()
check("K1 no password this run used is in the config store", not any(s in dump for s in secrets), len(secrets))
try:
    with open(CONFIG_LOG, errors="replace") as f:
        logtxt = f.read()
    check("K2 no password this run used is in config-service's log", not any(s in logtxt for s in secrets))
except OSError:
    check("K2 config-service's log is readable", False, CONFIG_LOG)
trail = []
for q in ("limit=500", "subjectType=UserChange&limit=1000", "subjectType=Login&limit=1000"):
    st, au, _ = call("GET", f"/config/api/audit?{q}", actor=ADMIN)
    trail.append((q, st, au))
check("K3 the audit reads answer 200 with events, and no password this run used is in them",
      all(st == 200 and isinstance(au, list) and au for _, st, au in trail)
      and not any(x in json.dumps(au) for _, _, au in trail for x in secrets),
      [(q, st, len(au) if isinstance(au, list) else au) for q, st, au in trail])

AFTER = seeded_snapshot()
check("Z2 config.admin / config.checker's ACTOR_ROLE records and login rows are byte-identical", BEFORE == AFTER,
      {k: (BEFORE[k], AFTER.get(k)) for k in BEFORE if BEFORE[k] != AFTER.get(k)})
finish()
