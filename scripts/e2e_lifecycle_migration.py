#!/usr/bin/env python3
"""e2e_lifecycle_migration — the lifecycle round's two migrations, proved over POPULATED rows
(docs/LIFECYCLE-PLAN.md §8; a fresh-stack regression applies migrations to empty tables and cannot see this).

  workflow-service    V1.20__lifecycle_evidence.sql       nullable ADD COLUMNs + a DERIVED lifecycle_role backfill
  origination-service V106.5__application_status_basis.sql nullable ADD COLUMNs, no backfill

For each service:
  1. a PRIVATE boot (OS-assigned port, scratch data dir, every upstream a released port) with
     --spring.flyway.target=1.10 / 106 builds the PRE-round schema, then stops;
  2. sqlite3 POPULATES it (workflow: seeded-pack and fallback_workflow instances with CAD / BOOKING keys, a
     non-vocabulary key, BLOCKED / COMPLETE / open stages and open STAGE_* work items; origination: an
     application in every legacy status);
  3. the NEW jar boots with no target (V1.20 / V106.5 apply over the rows);
  4. asserts: every pre-existing column of every row byte-identical with its id; the backfill is exactly the
     derived set (CAD / BOOKING mapped only on fallback instances, unknown keys NULL); the new columns otherwise
     NULL; /api/schema/health ok; and the round's endpoints work ON the migrated rows, against in-harness stub
     owners: workflow APPLICATION_WITHDRAWN evidence and the workflow reconcile (closes a legacy STAGE row of a
     COMPLETE stage, then 0); origination POST /lifecycle (MOVED) and reconcile (a legacy PRICING row with a stub
     PENDING history -> PENDING_APPROVAL / LIFECYCLE, a legacy APPROVED with no decision DRIFT_NO_DECISION, then 0).

`--from <data dir>` additionally copies that directory's workflow.db / origination.db (a real populated stack,
pre-round schema) into scratch and proves byte-identity, the derived backfill and schema health over THOSE rows.
Standalone: needs only the built jars (and, for the directory, config-service on :8081 when it is up).
"""
import argparse
import http.server
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0
VOCAB = ["INTAKE", "KYC_CDD", "SPREADING", "SPREAD_CONFIRM", "RATING", "CAPITAL_PROJECTION", "PRICING",
         "CREDIT_PROPOSAL", "APPROVAL", "DOCUMENTATION", "LIMIT_SETUP_BOOKING", "MONITORING", "ECL_PROVISIONING",
         "RAROC_TRACKING"]
WF_NEW_STAGE = ["lifecycle_role", "completion_basis", "attributed_to", "attributed_to_kind", "evidence_kind",
                "evidence_ref", "evidenced_at", "rearmed_at", "sla_basis"]
WF_NEW_INST = ["last_evidence_act", "last_evidence_at"]
ORIG_NEW = ["status_basis", "status_decision_id", "status_changed_at", "status_attributed_to"]
LEGACY_STATUSES = ["DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING", "PENDING_APPROVAL", "APPROVED",
                   "CONDITIONALLY_APPROVED", "DECLINED", "DISBURSED", "WITHDRAWN"]
T0 = 1795396721000
# A due date the SLA sweep can never reach while this harness runs (finding 206): T0 + 1 day went overdue on
# 2026-11-24 and the */5 sweep then flipped sla_breached between the two snapshots.
FAR_DUE = 4102444800000   # 2100-01-01T00:00Z

ap = argparse.ArgumentParser()
ap.add_argument("--from", dest="from_dir", default=None, help="a populated data dir to also prove over (copied)")
ap.add_argument("--config", default=os.environ.get("CONFIG_SERVICE_URL", "http://localhost:8081"),
                help="config-service for the private boots' directory (read-only); a dead URL is tolerated")
ARGS = ap.parse_args()


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:900]}")


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(base, method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except Exception as e:
        return 0, str(e)


def msg(b):
    return str(b.get("message")) if isinstance(b, dict) else str(b)


class Stub:
    """An in-harness owner: GET routes answer from `get(path) -> (code, obj)`; POSTs are recorded and 404."""

    def __init__(self, get):
        self.calls = []
        stub = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.send_header("Connection", "close")  # HTTP/1.0 stub: say so, or a pooled client hits a Broken pipe
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                code, obj = get(urllib.parse.urlparse(self.path))
                self._send(code, obj)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                stub.calls.append((self.path, self.headers.get("X-Actor"), self.rfile.read(n).decode() if n else ""))
                self._send(200, {"outcome": "CLOSED"})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self):
        self.server.shutdown()


def boot(svc, data_dir, env_extra, args=(), label="boot"):
    jar = os.path.join(ROOT, svc, "target", f"{svc}.jar")
    port = free_port()
    log = os.path.join(data_dir, f"..", f"{svc}-{label}.log")
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_PROVIDER="none", **env_extra)
    fh = open(log, "w")
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false", *args], env=env,
                            stdout=fh, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(180):
        if proc.poll() is not None:
            return proc, None, log
        try:
            with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                if r.status == 200:
                    return proc, base, log
        except Exception:
            time.sleep(1)
    return proc, None, log


def stop(proc):
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=30)
    except Exception:
        proc.kill()


def cols(con, table):
    return [(r[1], r[2].lower(), r[3], r[4]) for r in con.execute(f"PRAGMA table_info({table})")]


# Columns whose entity field is a Java PRIMITIVE (nullable in the DDL, but a NULL cannot be loaded): every real
# row carries a value, so the fixture does too.
PRIMITIVE_DEFAULTS = {
    "work_items": {"priority": 5, "sla_breached": 0, "rework_cycle": 0},
    "workflow_stage_states": {"ai_allowed": 0, "human_gate": 0, "sla_breached": 0},
    "workflow_instances": {"sla_breached": 0},
    "loan_applications": {"collateral_value": 0, "secured": 0, "spread_confirmed": 0},
}


def insert(con, table, values):
    """Insert `values`, filling every NOT NULL column without a default that the row does not name with a
    type-shaped placeholder (the pre-round entity's own required columns)."""
    row = {**PRIMITIVE_DEFAULTS.get(table, {}), **values}
    present = {c[0] for c in cols(con, table)}
    row = {k: v for k, v in row.items() if k in present}
    for name, typ, notnull, dflt in cols(con, table):
        if name in row or name == "id" or not notnull or dflt is not None:
            continue
        if any(t in typ for t in ("int", "bool", "float", "double", "numeric", "real", "decimal")):
            row[name] = 0
        elif "timestamp" in typ or "date" in typ:
            row[name] = T0
        else:
            row[name] = f"x-{name}"
    keys = list(row)
    con.execute(f"INSERT INTO {table} ({', '.join(chr(34) + k + chr(34) for k in keys)}) VALUES "
                f"({', '.join('?' for _ in keys)})", [row[k] for k in keys])


def snapshot(db, table, colnames):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        sel = ", ".join(chr(34) + c + chr(34) for c in colnames)
        return con.execute(f"SELECT {sel} FROM {table} ORDER BY id").fetchall()
    finally:
        con.close()


def colnames(db, table):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [c[0] for c in cols(con, table)]
    finally:
        con.close()


def history_versions(db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute("select version from flyway_schema_history where success = 1 "
                                          "order by installed_rank")]
    finally:
        con.close()


def expected_role(stage_key, definition_code):
    if stage_key in VOCAB:
        return stage_key
    if definition_code == "fallback_workflow" and stage_key == "CAD":
        return "DOCUMENTATION"
    if definition_code == "fallback_workflow" and stage_key == "BOOKING":
        return "LIMIT_SETUP_BOOKING"
    return None


# =================================================================================== workflow-service V1.20

def populate_workflow(db):
    con = sqlite3.connect(db)
    plan = [  # (id, ref, definition_code, status, current, [(key, status)])
        (101, "HLX-MIG-WF-FB", "fallback_workflow", "ACTIVE", "CAD",
         [("INTAKE", "COMPLETE"), ("CAD", "IN_PROGRESS"), ("BOOKING", "PENDING"), ("CUSTOM_REVIEW", "PENDING")]),
        (102, "HLX-MIG-WF-PACK", "workflow_mid_corp_rbi_v1", "ACTIVE", "KYC_CDD",
         [("INTAKE", "COMPLETE"), ("KYC_CDD", "IN_PROGRESS"), ("SPREADING", "BLOCKED"), ("APPROVAL", "PENDING"),
          ("CAD", "PENDING"), ("BOOKING", "PENDING"), ("ODD_KEY", "PENDING"), ("MONITORING", "PENDING")]),
        (103, "HLX-MIG-WF-DONE", "workflow_sme_rbi_v1", "COMPLETED", None,
         [("INTAKE", "COMPLETE"), ("PRICING", "SKIPPED"), ("APPROVAL", "COMPLETE")]),
    ]
    sid = 1001
    for iid, ref, code, status, cur, stages in plan:
        insert(con, "workflow_instances", {"id": iid, "application_reference": ref, "definition_code": code,
                                           "definition_version": 1, "jurisdiction": "IN-RBI",
                                           "segment": "MID_CORPORATE", "current_stage_key": cur, "status": status,
                                           "started_at": T0, "created_at": T0, "updated_at": T0 + 5})
        for i, (key, st) in enumerate(stages):
            insert(con, "workflow_stage_states", {
                "id": sid, "instance_id": iid, "ordinal": i, "stage_key": key, "label": key.title(),
                "autonomy": "C", "status": st, "sla_hours": 24,
                "entered_at": T0 + i if st != "PENDING" else None,
                "completed_at": T0 + 100 + i if st in ("COMPLETE", "SKIPPED") else None,
                "completed_by": "legacy.user" if st == "COMPLETE" else None,
                "completed_by_type": "HUMAN" if st == "COMPLETE" else None,
                "sla_due_at": FAR_DUE if st == "IN_PROGRESS" else None,
                "blocked_reason": "legacy hold" if st == "BLOCKED" else None})
            sid += 1
    wid = 5001
    for ref, key, status in (("HLX-MIG-WF-PACK", "INTAKE", "OPEN"), ("HLX-MIG-WF-PACK", "KYC_CDD", "ASSIGNED"),
                             ("HLX-MIG-WF-FB", "CAD", "OPEN")):
        insert(con, "work_items", {
            "id": wid, "task_ref": f"TSK-MIG{wid}", "task_type": f"STAGE_{key}", "subject_type": "WorkflowInstance",
            "subject_ref": ref, "status": status, "dedupe_key": f"STAGE:{ref}:{key}:{T0}",
            "payload": json.dumps({"stageKey": key, "source": "WORKFLOW_STAGE_ENTRY"}),
            "created_at": T0, "updated_at": T0})
        wid += 1
    con.commit()
    con.close()


def prove_workflow(scratch, copy_from=None):
    label = "copy" if copy_from else "synthetic"
    print(f"\n== workflow-service V1.20 over populated rows ({label}) ==")
    ddir = os.path.join(scratch, f"wf-{label}")
    os.makedirs(ddir)
    db = os.path.join(ddir, "workflow.db")
    dead = f"http://127.0.0.1:{free_port()}"
    deadenv = {k: dead for k in ("CONFIG_SERVICE_URL", "ORIGINATION_SERVICE_URL", "DECISION_SERVICE_URL",
                                 "RISK_SERVICE_URL", "COUNTERPARTY_SERVICE_URL")}
    if copy_from:
        shutil.copy(os.path.join(copy_from, "workflow.db"), db)
        check(f"wf/{label}: the copied database is at the pre-round floor (V1.10, no V1.20)",
              history_versions(db)[-1] == "1.10", history_versions(db)[-3:])
    else:
        p, base, log = boot("workflow-service", ddir, deadenv, ["--spring.flyway.target=1.10"], "target")
        check("wf: a private workflow-service migrates an empty DB to EXACTLY V1.10 (flyway.target)",
              base is not None and history_versions(db)[-1] == "1.10" if os.path.exists(db) else False, log)
        stop(p)
        populate_workflow(db)
    old = {t: colnames(db, t) for t in ("workflow_instances", "workflow_stage_states", "work_items")}
    before = {t: snapshot(db, t, old[t]) for t in old}
    check(f"wf/{label}: non-vacuity — the DB holds instances, stage rows and STAGE_* items before the upgrade",
          before["workflow_instances"] and before["workflow_stage_states"], {t: len(v) for t, v in before.items()})
    # The NEW jar, with stub owners: origination answers WITHDRAWN for the fallback deal; decision has no history.
    def orig_get(u):
        parts = u.path.strip("/").split("/")
        if len(parts) == 3 and parts[:2] == ["api", "applications"]:
            ref = urllib.parse.unquote(parts[2])
            return 200, {"reference": ref, "status": "WITHDRAWN" if ref == "HLX-MIG-WF-FB" else "INTAKE",
                         "statusBasis": "ORIGINATION", "statusAttributedTo": "rm.user",
                         "statusChangedAt": "2026-11-20T10:00:00Z", "updatedAt": "2026-11-20T10:00:00Z",
                         "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "counterpartyId": 1}
        if len(parts) == 5 and parts[3:] == ["spread", "versions"]:
            return 200, []
        return 404, {"message": f"stub origination: no {u.path}"}

    def dec_get(u):
        parts = u.path.strip("/").split("/")
        if u.path.endswith("/history") or u.path.startswith("/api/cad/cases") or u.path.startswith("/api/audit"):
            return 200, []
        if len(parts) == 3 and parts[:2] == ["api", "decisions"]:
            return 404, {"message": "No decision routed"}
        return 404, {"message": f"stub decision: no {u.path}"}

    so, sd = Stub(orig_get), Stub(dec_get)
    env = dict(deadenv, CONFIG_SERVICE_URL=ARGS.config, ORIGINATION_SERVICE_URL=so.url, DECISION_SERVICE_URL=sd.url,
               HELIX_WORKFLOW_EVIDENCE_CATCH_UP="OFF")
    # The SLA sweep is switched off for the upgrade boot: the "every pre-existing column byte-identical" check must not
    # depend on whether a */5 tick lands between boot and the after-snapshot (--from copies real, possibly overdue rows).
    p, base, log = boot("workflow-service", ddir, env, ["--helix.workflow.sla-sweep-cron=-"], f"new-{label}")
    try:
        check(f"wf/{label}: the NEW workflow-service boots over the populated DB (V1.20 applied)",
              base is not None and "1.20" in history_versions(db), log)
        if base is None:
            print(open(log, errors="replace").read()[-2000:])
            return
        after = {t: snapshot(db, t, old[t]) for t in old}
        for t in old:
            check(f"wf/{label}: every pre-existing column of every {t} row is byte-identical, ids preserved "
                  f"({len(before[t])} rows)", after[t] == before[t],
                  [(a, b) for a, b in zip(before[t], after[t]) if a != b][:3])
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        defs = dict(con.execute("select id, definition_code from workflow_instances"))
        rows = con.execute(f"select id, instance_id, stage_key, {', '.join(WF_NEW_STAGE)} from workflow_stage_states "
                           "order by id").fetchall()
        inst_new = con.execute(f"select id, {', '.join(WF_NEW_INST)} from workflow_instances").fetchall()
        con.close()
        wrong = [(r[0], r[2], defs.get(r[1]), r[3]) for r in rows if r[3] != expected_role(r[2], defs.get(r[1]))]
        check(f"wf/{label}: lifecycle_role is EXACTLY the derived set (vocabulary keys; CAD / BOOKING only on "
              f"fallback_workflow instances; unknown keys NULL)", not wrong, wrong[:10])
        if not copy_from:
            m = {(r[1], r[2]): r[3] for r in rows}
            check("wf: the fallback CAD -> DOCUMENTATION, BOOKING -> LIMIT_SETUP_BOOKING; the pack's CAD / BOOKING / "
                  "ODD_KEY and the fallback's CUSTOM_REVIEW stay NULL",
                  m.get((101, "CAD")) == "DOCUMENTATION" and m.get((101, "BOOKING")) == "LIMIT_SETUP_BOOKING"
                  and m.get((102, "CAD")) is None and m.get((102, "BOOKING")) is None
                  and m.get((102, "ODD_KEY")) is None and m.get((101, "CUSTOM_REVIEW")) is None, m)
        others = [r for r in rows if any(v is not None for v in r[4:])] + [r for r in inst_new if any(r[1:])]
        check(f"wf/{label}: every other new column is NULL on every legacy row (completion_basis unknown, honestly)",
              not others, others[:5])
        st, h = call(base, "GET", "/api/schema/health")
        check(f"wf/{label}: /api/schema/health is ok", st == 200 and (h or {}).get("ok") is True, h)
        if copy_from:
            return
        # The round's endpoints on the migrated rows.
        st, b = call(base, "POST", "/api/workflow/evidence/reconcile?ref=HLX-MIG-WF-PACK", actor="ops.migration")
        items = {r[0]: r for r in snapshot(db, "work_items", ["id", "status", "payload"])}
        intake = json.loads(items[5001][2] or "{}")
        check("wf: the reconcile closes the legacy STAGE_INTAKE row of the COMPLETE INTAKE stage (ENGINE_STAGE_CLOSED, "
              "LEGACY_RECONCILE) and leaves the live KYC_CDD row open",
              st == 200 and items[5001][1] == "COMPLETED" and intake.get("completionPath") == "ENGINE_STAGE_CLOSED"
              and intake.get("stageCompletionBasis") == "LEGACY_RECONCILE" and items[5002][1] == "ASSIGNED",
              f"{st} {b} {items[5001]}")
        st, b2 = call(base, "POST", "/api/workflow/evidence/reconcile?ref=HLX-MIG-WF-PACK", actor="ops.migration")
        check("wf: a second reconcile changes 0 — and it examined the one instance and swallowed no failure (a "
              "reconcile that threw per instance also reports changed 0)",
              st == 200 and (b2 or {}).get("changed") == 0 and (b2 or {}).get("failures") == []
              and (b2 or {}).get("examined") == 1, f"{st} {b2}")
        st, b = call(base, "POST", "/api/workflow/instances/HLX-MIG-WF-FB/evidence",
                     {"act": "APPLICATION_WITHDRAWN", "evidenceRef": "application:HLX-MIG-WF-FB"},
                     actor="system.origination-service")
        st2, v = call(base, "GET", "/api/workflow/instances/HLX-MIG-WF-FB")
        items = {r[0]: r for r in snapshot(db, "work_items", ["id", "status", "payload"])}
        check("wf: APPLICATION_WITHDRAWN evidence (re-fetched from the stub origination) on the migrated fallback "
              "instance: 200, the instance WITHDRAWN, its open STAGE_CAD row closed WITHDRAWN",
              st == 200 and (v or {}).get("instance", {}).get("status") == "WITHDRAWN"
              and items[5003][1] == "WITHDRAWN", f"{st} {b} {(v or {}).get('instance')} {items[5003]}")
    finally:
        stop(p)
        so.stop()
        sd.stop()


# =================================================================================== origination-service V106.5

def populate_origination(db):
    con = sqlite3.connect(db)
    for i, status in enumerate(LEGACY_STATUSES):
        insert(con, "loan_applications", {
            "id": 201 + i, "reference": f"HLX-MIG-OR-{status}", "counterparty_id": 1, "counterparty_ref": "CP-MIG",
            "counterparty_name": "Migration Ltd", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
            "facility_type": "TERM_LOAN", "requested_amount": 10_000_000 + i, "currency": "INR", "tenor_months": 24,
            "purpose": f"legacy {status}", "status": status, "created_at": T0 + i, "updated_at": T0 + 10 + i})
    con.commit()
    con.close()


def prove_origination(scratch, copy_from=None):
    label = "copy" if copy_from else "synthetic"
    print(f"\n== origination-service V106.5 over populated rows ({label}) ==")
    ddir = os.path.join(scratch, f"or-{label}")
    os.makedirs(ddir)
    db = os.path.join(ddir, "origination.db")
    dead = f"http://127.0.0.1:{free_port()}"
    deadenv = {k: dead for k in ("CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL", "DECISION_SERVICE_URL",
                                 "WORKFLOW_SERVICE_URL", "LIMIT_SERVICE_URL", "FINEXTRACT_SERVICE_URL")}
    if copy_from:
        shutil.copy(os.path.join(copy_from, "origination.db"), db)
        check(f"or/{label}: the copied database is at the pre-round floor (V106, no V106.5)",
              history_versions(db)[-1] == "106", history_versions(db)[-3:])
    else:
        p, base, log = boot("origination-service", ddir, deadenv, ["--spring.flyway.target=106"], "target")
        check("or: a private origination-service migrates an empty DB to EXACTLY V106 (flyway.target)",
              base is not None and os.path.exists(db) and history_versions(db)[-1] == "106", log)
        stop(p)
        populate_origination(db)
    old = colnames(db, "loan_applications")
    before = snapshot(db, "loan_applications", old)
    check(f"or/{label}: non-vacuity — {len(before)} applications before the upgrade", len(before) >= 1)
    hist = {"HLX-MIG-OR-PRICING": [{"id": 9101, "status": "PENDING_APPROVAL", "outcome": None, "routedBy": "credit.ops",
                                    "decidedBy": None, "decisionMode": "SINGLE_SIGNATORY", "committeeMode": False,
                                    "routedExposure": 10_000_005, "createdAt": "2026-11-20T10:00:00Z"}],
            "HLX-MIG-OR-INTAKE": [{"id": 9102, "status": "PENDING_APPROVAL", "outcome": None, "routedBy": "credit.ops",
                                   "decidedBy": None, "decisionMode": "SINGLE_SIGNATORY", "committeeMode": False,
                                   "routedExposure": 10_000_001, "createdAt": "2026-11-20T10:00:00Z"}]}

    def dec_get(u):
        parts = u.path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["api", "decisions"] and parts[3] == "history":
            return 200, hist.get(urllib.parse.unquote(parts[2]), [])
        return 404, {"message": f"stub decision: no {u.path}"}

    sd = Stub(dec_get)
    env = dict(deadenv, CONFIG_SERVICE_URL=ARGS.config, DECISION_SERVICE_URL=sd.url,
               HELIX_ORIGINATION_STATUS_PATCH_MODE="WITHDRAW_ONLY")
    p, base, log = boot("origination-service", ddir, env, (), f"new-{label}")
    try:
        check(f"or/{label}: the NEW origination-service boots over the populated DB (V106.5 applied)",
              base is not None and "106.5" in history_versions(db), log)
        if base is None:
            print(open(log, errors="replace").read()[-2000:])
            return
        after = snapshot(db, "loan_applications", old)
        check(f"or/{label}: every pre-existing column of every loan_applications row is byte-identical, ids preserved "
              f"({len(before)} rows)", after == before, [(a, b) for a, b in zip(before, after) if a != b][:3])
        newv = snapshot(db, "loan_applications", ["id"] + ORIG_NEW)
        check(f"or/{label}: the four new columns are NULL on every legacy row (no backfill: the basis is unknown)",
              all(all(v is None for v in r[1:]) for r in newv), [r for r in newv if any(r[1:])][:5])
        st, h = call(base, "GET", "/api/schema/health")
        check(f"or/{label}: /api/schema/health is ok", st == 200 and (h or {}).get("ok") is True, h)
        if copy_from:
            st, a = call(base, "GET", f"/api/applications/{q_first(db)}")
            check(f"or/{label}: a migrated application reads with statusBasis null (stated unknown, not invented)",
                  st == 200 and "statusBasis" in (a or {}) and a.get("statusBasis") is None, f"{st} {a}")
            return
        st, b = call(base, "POST", "/api/applications/HLX-MIG-OR-INTAKE/lifecycle",
                     {"event": "ROUTED", "decisionId": 9102}, actor="system.decision-service")
        st2, a = call(base, "GET", "/api/applications/HLX-MIG-OR-INTAKE")
        check("or: POST /lifecycle on a migrated legacy INTAKE row (stub PENDING history) MOVES it to the derived "
              "PENDING_APPROVAL, basis LIFECYCLE, decision #9102",
              st == 200 and (b or {}).get("outcome") == "MOVED" and (a or {}).get("status") == "PENDING_APPROVAL"
              and a.get("statusBasis") == "LIFECYCLE" and a.get("statusDecisionId") == 9102, f"{st} {b} {a}")
        st, rep = call(base, "POST", "/api/applications/lifecycle/reconcile?ref=HLX-MIG-OR-PRICING",
                       actor="ops.migration")
        st2, a = call(base, "GET", "/api/applications/HLX-MIG-OR-PRICING")
        check("or: reconcile moves the legacy PRICING row (NULL basis, stub PENDING history) to PENDING_APPROVAL / "
              "LIFECYCLE",
              st == 200 and [m for m in (rep or {}).get("moved") or [] if m.get("applicationRef") == "HLX-MIG-OR-PRICING"]
              and (a or {}).get("status") == "PENDING_APPROVAL" and a.get("statusBasis") == "LIFECYCLE", f"{st} {rep}")
        st, rep2 = call(base, "POST", "/api/applications/lifecycle/reconcile?ref=HLX-MIG-OR-PRICING",
                        actor="ops.migration")
        check("or: ...and a second run moves 0", st == 200 and not (rep2 or {}).get("moved"), f"{st} {rep2}")
        st, rep = call(base, "POST", "/api/applications/lifecycle/reconcile?ref=HLX-MIG-OR-APPROVED",
                       actor="ops.migration")
        drift = [d for d in (rep or {}).get("drift") or [] if d.get("applicationRef") == "HLX-MIG-OR-APPROVED"]
        st2, a = call(base, "GET", "/api/applications/HLX-MIG-OR-APPROVED")
        check("or: a legacy APPROVED row with no decision of record is reported DRIFT_NO_DECISION and left as it is",
              st == 200 and drift and drift[0].get("code") == "DRIFT_NO_DECISION" and (a or {}).get("status") == "APPROVED"
              and a.get("statusBasis") is None, f"{st} {rep}")
        untouched = [r for r in snapshot(db, "loan_applications", ["id", "reference", "status"] + ORIG_NEW)
                     if r[1] not in ("HLX-MIG-OR-INTAKE", "HLX-MIG-OR-PRICING")]
        i_id, i_st = old.index("id"), old.index("status")
        status0 = {r[i_id]: r[i_st] for r in before}
        moved = [(r[1], status0.get(r[0]), r[2]) for r in untouched if status0.get(r[0]) != r[2]]
        check("or: every other migrated row is still unchanged (status as before the calls, new columns NULL)",
              untouched and not moved and all(all(v is None for v in r[3:]) for r in untouched),
              moved or untouched[:4])
    finally:
        stop(p)
        sd.stop()


def q_first(db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        r = con.execute("select reference from loan_applications order by id limit 1").fetchone()
        return urllib.parse.quote(r[0], safe="") if r else "NONE"
    finally:
        con.close()


def main():
    for svc in ("workflow-service", "origination-service"):
        jar = os.path.join(ROOT, svc, "target", f"{svc}.jar")
        if not os.path.exists(jar):
            print(f"  ERROR {jar} not built — mvn -DskipTests clean package")
            sys.exit(1)
    scratch = tempfile.mkdtemp(prefix="lifecycle-migration-")
    try:
        prove_workflow(scratch)
        prove_origination(scratch)
        if ARGS.from_dir:
            prove_workflow(scratch, ARGS.from_dir)
            prove_origination(scratch, ARGS.from_dir)
    finally:
        if FAIL == 0:
            shutil.rmtree(scratch, ignore_errors=True)
        else:
            print(f"  (scratch kept for inspection: {scratch})")
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
