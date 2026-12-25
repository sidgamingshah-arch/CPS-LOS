#!/usr/bin/env python3
"""
G1 — the PostgreSQL profile: every data service on PostgreSQL 16 with the behaviour it has on SQLite, the concurrency
invariants SQLite's single writer used to serialise held by the database, and the two Flyway lines in parity.

SELF-CONTAINED. It initdb's a PRIVATE PostgreSQL cluster in a temp dir on an OS-assigned port (C collation, so string
order is SQLite's byte order), boots the nine data services + a gateway on HELIX_DB=postgres on OS-assigned ports with
every *_SERVICE_URL pinned (scripts/_ai_safety_harness.Stack), and tears everything down. It never touches the shared
stack (8080-8093 / 8101-8110) or a system PostgreSQL. Without PostgreSQL binaries it runs the static parity check and
SKIPS the rest with a NOTE (exit 0).

  0  static twin rule: scripts/check_migration_parity.py (each SQLite migration above the Postgres baseline has a twin
     of the same version + description; the committed baseline equals a fresh render of SQLite V1..b) — and a planted
     one-line-only migration in a copy of the tree is named by it
  1  the profile: each service reports vendor POSTGRES, its OWN schema, the db/migration-postgres line, a pool > 1, the
     twin lines in parity; SchemaSelfCheck probed every entity (OK); the idempotency index is ENFORCED from pg_catalog;
     each schema's Flyway history is the baseline + the G1 twin; no service table lives outside its schema
  2  schema equivalence, table by table AND entity by entity: the live PostgreSQL schema against the SQLite line's end
     state (same tables, columns, type families, NOT NULL, defaults, primary / unique keys, index names), and every
     column each entity maps (GET /api/schema/entity-columns) present on both stores in the family it is read as
  3  the full e2e_smoke lifecycle (every assertion) through the private gateway, on PostgreSQL (HELIX_G1_SMOKE=0 skips)
  4  a representative lifecycle: onboard -> deal -> spread -> rate -> capital -> price -> route -> decide -> limit tree
     -> CAD (checklist, complete, limit release) -> utilisation -> booking -> ECL, the figures of record unchanged
  5  concurrency stress (what SQLite serialised, now held by the database):
       20 parallel ownership claims -> exactly ONE PENDING transfer, the others the SQLite-identical 409
       20 parallel ingests of one key -> one ingestion row, one set of hits, 19 duplicate replays
       20 parallel ERM exports + 10 RATING exports -> one batch per key, every caller the same batch
       20 parallel utilisations of a line (2x its headroom) -> outstanding = the confirmed ledger, never above the line;
          10 parallel replays of ONE transaction ref -> one booking
       10 parallel master submits of one record -> 10 DISTINCT versions
       10 parallel workflow materialisations / exposure bookings of one deal -> one row each
       10 parallel enqueues of one notification key -> one row
       parallel routes split across TWO decision-service instances on one schema -> no interleaving
       a lock held OUTSIDE the JVMs (psql) blocks a route, an ownership claim and the outbox sweep until released;
          a held export key past its bound is a 409 BUSY with nothing written
       Theme T on one BH-CBB Islamic deal across both decision instances: 8 parallel Sharia convenes -> one round;
          6 parallel opinions of one scholar -> one row; 6 parallel commodity purchases -> one trade; 6 parallel
          re-review convenes -> one local round (the BH-CBB workflow and pricing lines restored after)
       two approvals, then an approval and a reject, of ONE amendment queued on its facility's commodity-trade key
          held from psql, one per decision instance -> each waits; released, one decision, the other 409 naming it
       U4 lane c across TWO origination instances: 10 parallel guarantee-cover proposals on one facility -> one
          PROPOSED row, nine 409 GUARANTEE_COVER_PENDING (8 rounds); with the report-request key held from psql,
          one per instance and each WAITING until released: two requests of different kinds for one collateral at
          maxConsecutive - 1, and one request on each of two applications of one counterparty rotating per
          COUNTERPARTY -> one 200 and one 409 AGENCY_ROTATION_REQUIRED; a cancel and an analyse naming one REQUESTED
          request -> exactly one wins (CANCELLED with no report, or RECEIVED naming it)
  6  the database-level backstop: a duplicate PENDING transfer / a duplicate notification key / a duplicate Sharia
     round / a duplicate one-time commodity step inserted straight into PostgreSQL is refused by the unique indexes
  7  the runtime twin rule: a service booted with a planted one-line-only migration REFUSES to start on the postgres
     profile (MIGRATION_PARITY), nothing migrated; and no SQL / driver error in any service log
  8  SQLite unchanged: HELIX_DB unset boots SQLite (vendor SQLITE, pool 1, db/migration, parity ok); HELIX_DB=oracle
     refuses to start; the SQLite G1 migration applied over a POPULATED V1 database keeps every row, renames / supersedes
     only the surplus duplicates (recorded in g1_unique_quarantine) and enforces the indexes
  9  HA / DR drills on a second private pair: a streaming hot standby; WAL archiving; the primary crashes, the standby
     is promoted and config-service writes again through the multi-host URL with no restart, no committed write lost;
     a point-in-time restore from the base backup + the archive holds what preceded the target and not what followed

Run:  python3 scripts/e2e_postgres_profile.py     (needs: mvn -DskipTests clean package; PostgreSQL 16 binaries)
Env:  HELIX_PG_BIN (the dir holding initdb / pg_ctl; when set the only one consulted — /nonexistent shows the skip),
      HELIX_PG_RUN_AS (when root; default postgres), HELIX_G1_SMOKE=0 (skip section 3). Takes ~20-25 min.
"""
import base64
import concurrent.futures as cf
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _migration_lines as ML  # noqa: E402
import _pg_harness as PG  # noqa: E402
import check_migration_parity as PARITY  # noqa: E402

ROOT = H.ROOT
R = H.Results()
check = R.check
call = H.call
SVCS = ["counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limit", "workflow", "gateway"]
SUF = str(int(time.time()))[-6:]


def section(t):
    print(f"\n== {t} ==", flush=True)


def msg(b):
    return (b or {}).get("message") if isinstance(b, dict) else str(b)


def jhash(s):
    """java.lang.String.hashCode (KeyedLock's namespace / key hash)."""
    h = 0
    for ch in s:
        h = (31 * h + ord(ch)) & 0xFFFFFFFF
    return h - (1 << 32) if h >= (1 << 31) else h


def cluster_key(name):
    """ClusterLock.key: FNV-1a 64 over 'helix.cluster-lock:' + name, as a signed bigint."""
    h = 0xcbf29ce484222325
    for b in ("helix.cluster-lock:" + name).encode():
        h ^= b
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return h - (1 << 64) if h >= (1 << 63) else h


class HeldLock:
    """A PostgreSQL advisory lock held by a psql session OUTSIDE every service JVM (as another instance would)."""

    def __init__(self, pg, args):
        self.args = args
        self.p = subprocess.Popen(["psql", "-h", "127.0.0.1", "-p", str(pg.port), "-U", pg.user, "-d", pg.database,
                                   "-X", "-q", "-tA"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.p.stdin.write(f"select pg_advisory_lock({args}), 'HELD';\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        self.held = "HELD" in line

    def release(self):
        try:
            self.p.stdin.write(f"select pg_advisory_unlock({self.args});\n\\q\n")
            self.p.stdin.flush()
            self.p.wait(timeout=20)
        except Exception:
            self.p.kill()


def parallel(n, fn):
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(fn, range(n)))


# ===================================================================== 0. static twin rule
section("0. static twin rule (scripts/check_migration_parity.py)")
problems = []
for svc in ML.DATA_SERVICES:
    problems += PARITY.check(svc)
check("every SQLite migration above each service's Postgres baseline has a same-version twin, the baselines are "
      "fresh renders of the SQLite line", not problems, "; ".join(problems))
tree = tempfile.mkdtemp(prefix="helix-g1-parity-")
try:
    shutil.copytree(os.path.join(ROOT, "scripts"), os.path.join(tree, "scripts"),
                    ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    for svc in ML.DATA_SERVICES:
        for line in ("migration", "migration-postgres"):
            src = os.path.join(ROOT, f"{svc}-service", "src", "main", "resources", "db", line)
            shutil.copytree(src, os.path.join(tree, f"{svc}-service", "src", "main", "resources", "db", line))
    planted = os.path.join(tree, "limit-service", "src", "main", "resources", "db", "migration",
                           "V2.99__g1_planted_one_line_only.sql")
    with open(planted, "w") as fh:
        fh.write("ALTER TABLE limit_nodes ADD COLUMN g1_planted varchar(10);\n")
    p = subprocess.run([sys.executable, os.path.join(tree, "scripts", "check_migration_parity.py")],
                       env=dict(os.environ, HELIX_PARITY_ROOT=tree), capture_output=True, text=True, timeout=300)
    check("a SQLite migration planted without a Postgres twin fails the static check, naming it",
          p.returncode == 1 and "V2.99__g1_planted_one_line_only.sql has no Postgres twin" in p.stdout,
          p.stdout[-600:])
finally:
    shutil.rmtree(tree, ignore_errors=True)

if PG.find_bin() is None:
    print("\nNOTE: no PostgreSQL binaries found (initdb / pg_ctl; set HELIX_PG_BIN) — the live PostgreSQL sections are "
          "SKIPPED. The static twin rule above ran.")
    print(f"\nRESULT: {R.passed} passed, {R.failed} failed (PostgreSQL sections skipped)")
    sys.exit(1 if R.failed else 0)

pg = None
stack = None
extra = []   # extra JVMs this suite starts (second decision instance, probes)


def stop_extra():
    for p in extra:
        try:
            p.terminate()
            p.wait(timeout=20)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    extra.clear()


def spawn(stack, svc, port, env_over=None, jar_args=None, log_name=None):
    env = stack._env(svc)
    env["SERVER_PORT"] = str(port)
    env.update(env_over or {})
    jar = os.path.join(ROOT, H.SERVICE_JARS[svc], "target", f"{H.SERVICE_JARS[svc]}.jar")
    log = open(os.path.join(stack.log_dir, log_name or f"{svc}-{port}.log"), "w")
    cmd = ["java", "-Xmx384m", "-XX:TieredStopAtLevel=1"] + (jar_args or ["-jar", jar])
    if jar_args:
        cmd = ["java", "-Xmx384m", "-XX:TieredStopAtLevel=1"] + [a.replace("{JAR}", jar) for a in jar_args]
    p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    extra.append(p)
    return p


try:
    section("boot: a private PostgreSQL 16 cluster and the stack on HELIX_DB=postgres")
    pg = PG.PgCluster(label="g1").start()
    ver = pg.psql("postgres", "show server_version").strip()
    check(f"private PostgreSQL cluster up on 127.0.0.1:{pg.port} (version {ver}), database '{pg.database}' collation C",
          ver.split(".")[0].isdigit() and int(ver.split(".")[0]) >= 16
          and pg.rows(f"select datcollate from pg_database where datname = '{pg.database}'", db="postgres")[0][0] == "C")
    env = {"HELIX_DB": "postgres", "HELIX_DB_URL": pg.jdbc_url, "HELIX_DB_USER": pg.user}
    per = {"portfolio": {"HELIX_DB_KEYED_LOCK_TIMEOUT_MS": "3000"},
           "copilot": {"HELIX_NOTIFY_TEST_ENQUEUE_ENABLED": "true"},
           "origination": {"HELIX_ORIGINATION_WITHDRAW_OWNER_ONLY": "false"}}
    stack = H.Stack(SVCS, env, "g1pg", per_service_env=per)
    stack.start()
    check("all nine data services and the gateway are UP on the postgres profile", True)
    U = stack.url

    # ================================================================= 1. the profile
    section("1. the profile: vendor, own schema, Flyway line, pool, parity, SchemaSelfCheck, catalogue")
    for svc in ML.DATA_SERVICES:
        st, db = call(U(svc), "GET", "/api/schema/database")
        par = (db or {}).get("migrationParity") or {}
        check(f"{svc}: vendor POSTGRES, schema '{ML.SCHEMA[svc]}', db/migration-postgres, pool {db and db.get('poolMaximum')} > 1,"
              f" twin lines in parity (baseline V{par.get('postgresBaseline')})",
              st == 200 and db.get("vendor") == "POSTGRES" and db.get("schema") == ML.SCHEMA[svc]
              and db.get("flywayLocations") == "classpath:db/migration-postgres"
              and int(db.get("poolMaximum") or 0) > 1 and par.get("ok") is True, f"{st} {db}")
        st, h = call(U(svc), "GET", "/api/schema/health")
        check(f"{svc}: SchemaSelfCheck probed every entity on PostgreSQL (OK, {h and h.get('entitiesProbed')} entities)",
              st == 200 and h.get("status") == "OK" and h.get("entitiesProbed") == h.get("entitiesMapped") > 0,
              f"{st} {h}")
        st, g = call(U(svc), "GET", "/api/ingest/guarantee")
        check(f"{svc}: the (source, idempotency_key) guarantee is read from pg_catalog as ENFORCED",
              st == 200 and g.get("status") == "ENFORCED", f"{st} {g}")
        hist = pg.rows(f"select version, description, success from {ML.SCHEMA[svc]}.flyway_schema_history "
                       "where version is not null order by installed_rank")
        base = next(v for v, d, _ in ML.migrations(ML.postgres_dir(svc)) if d == ML.BASELINE_DESC)
        want = [(v, d.replace("_", " "), "t") for v, d, _ in ML.migrations(ML.postgres_dir(svc))]
        check(f"{svc}: Flyway history in schema '{ML.SCHEMA[svc]}' is the baseline V{base} + its twins, all successful",
              [tuple(r) for r in hist] == want, f"{hist} != {want}")
    seed_counts = pg.rows("select (select count(*) from config.rule_packs), (select count(*) from "
                          "config.master_records), (select count(*) from config.app_users)")[0]
    stray = pg.rows("select table_schema, table_name from information_schema.tables where table_schema not in "
                    "('pg_catalog','information_schema') and table_schema not in ("
                    + ",".join(f"'{ML.SCHEMA[s]}'" for s in ML.DATA_SERVICES) + ")")
    check("no service table lives outside its own schema (one schema per service, nothing in public)", not stray,
          str(stray))

    # ================================================================= 2. schema equivalence
    section("2. schema equivalence: PostgreSQL live vs the SQLite line, table by table and entity by entity")
    entity_cols = {}
    for svc in ML.DATA_SERVICES:
        sq = ML.sqlite_schema(ML.build_sqlite(svc))
        cols = {}
        for t, c, dt, nul, dflt in pg.rows(
                "select table_name, column_name, data_type, is_nullable, coalesce(column_default, '') "
                f"from information_schema.columns where table_schema = '{ML.SCHEMA[svc]}' order by table_name, ordinal_position"):
            cols.setdefault(t, []).append((c, dt, nul, dflt))
        cols.pop("flyway_schema_history", None)
        idx = {}
        for t, iname, uniq, prim, pred, icols in pg.rows(
                "select t.relname, i.relname, ix.indisunique, ix.indisprimary, coalesce(pg_get_expr(ix.indpred, "
                "ix.indrelid), ''), array_to_string(array(select a.attname from unnest(ix.indkey::int2[]) with "
                "ordinality k(n, o) join pg_attribute a on a.attrelid = t.oid and a.attnum = k.n order by k.o), ',') "
                "from pg_index ix join pg_class t on t.oid = ix.indrelid join pg_class i on i.oid = ix.indexrelid "
                f"join pg_namespace n on n.oid = t.relnamespace where n.nspname = '{ML.SCHEMA[svc]}'"):
            idx.setdefault(t, []).append((iname, uniq == "t", prim == "t", pred, tuple(icols.split(","))))
        diffs = []
        if set(sq) != set(cols):
            diffs.append(f"tables only on SQLite {sorted(set(sq) - set(cols))}, only on PG {sorted(set(cols) - set(sq))}")
        for t in sorted(set(sq) & set(cols)):
            s_cols = {c["name"]: c for c in sq[t]["columns"]}
            p_cols = {c: (dt, nul, dflt) for c, dt, nul, dflt in cols[t]}
            if set(s_cols) != set(p_cols):
                diffs.append(f"{t}: columns only SQLite {sorted(set(s_cols) - set(p_cols))} only PG "
                             f"{sorted(set(p_cols) - set(s_cols))}")
                continue
            pk = set()
            for con in sq[t]["constraints"]:
                m = re.match(r"(?is)primary\s+key\s*\((.*)\)", con.strip())
                if m:
                    pk |= {ML.unquote(x) for x in ML.split_top(m.group(1))}
            pk |= {c["name"] for c in sq[t]["columns"] if c["pk"]}
            for name, c in s_cols.items():
                dt, nul, dflt = p_cols[name]
                if ML.sqlite_family(c["type"]) != ML.postgres_family(dt):
                    diffs.append(f"{t}.{name}: SQLite {c['type']} ({ML.sqlite_family(c['type'])}) vs PG {dt}")
                if (c["notnull"] or name in pk) != (nul == "NO"):
                    diffs.append(f"{t}.{name}: NOT NULL SQLite {c['notnull'] or name in pk} vs PG {nul == 'NO'}")
                if (c["default"] is not None) != bool(dflt) and not (name in pk and "nextval" not in dflt):
                    diffs.append(f"{t}.{name}: default SQLite {c['default']!r} vs PG {dflt!r}")
            s_unique = {(c["name"],) for c in sq[t]["columns"] if c["unique"]}
            s_names = set()
            for ix in sq[t]["indexes"]:
                m = PG_IX = re.search(r"(?is)index\s+(?:if\s+not\s+exists\s+)?(\S+)\s+on\s+\S+\s*\((.*?)\)\s*(where.*)?$",
                                      ix["sql"])
                s_names.add(ML.unquote(m.group(1)))
                if ix["unique"]:
                    s_unique.add(tuple(sorted(x.split()[0] for x in ML.split_top(m.group(2)))) + (
                        ("partial",) if m.group(3) else ()))
            p_unique = {tuple(sorted(c)) + (("partial",) if pred else ()) for _, u, pr, pred, c in idx.get(t, [])
                        if u and not pr}
            p_pk = next((set(c) for _, u, pr, _, c in idx.get(t, []) if pr), set())
            if s_unique != p_unique:
                diffs.append(f"{t}: unique keys SQLite {sorted(s_unique)} vs PG {sorted(p_unique)}")
            if pk != p_pk:
                diffs.append(f"{t}: primary key SQLite {sorted(pk)} vs PG {sorted(p_pk)}")
            missing_ix = s_names - {n for n, *_ in idx.get(t, [])}
            if missing_ix:
                diffs.append(f"{t}: indexes missing on PG {sorted(missing_ix)}")
        check(f"{svc}: {len(cols)} tables — same tables, columns, type families, NOT NULL, defaults, keys and indexes on "
              "both stores", not diffs, "; ".join(diffs[:12]))
        # entity by entity
        st, ents = call(U(svc), "GET", "/api/schema/entity-columns")
        entity_cols[svc] = ents if st == 200 else []
        bad = []
        n_cols = 0
        for e in ents or []:
            for c in e["columns"]:
                n_cols += 1
                t, col, fam = c["table"], c["column"], c["family"]
                p = next(((dt, nul) for cc, dt, nul, _ in cols.get(t, []) if cc == col), None)
                s = next((x for x in sq.get(t, {}).get("columns", []) if x["name"] == col), None)
                if p is None or s is None:
                    bad.append(f"{e['entity'].split('.')[-1]}.{col}: {'absent on PG' if p is None else ''}"
                               f"{' absent on SQLite' if s is None else ''}")
                    continue
                if ML.postgres_family(p[0]) != fam:
                    bad.append(f"{e['entity'].split('.')[-1]}.{col}: mapped {fam}, PG {p[0]}")
                if ML.sqlite_family(s["type"]) != fam:
                    bad.append(f"{e['entity'].split('.')[-1]}.{col}: mapped {fam}, SQLite {s['type']}")
        check(f"{svc}: entity by entity — all {n_cols} columns of {len(ents or [])} entities exist on BOTH stores in the "
              "family the mapping reads them as", st == 200 and n_cols > 0 and not bad, "; ".join(bad[:12]))

    # ================================================================= 3. the full smoke on PostgreSQL
    section("3. e2e_smoke (the safety contract) through the private gateway, on PostgreSQL")
    if os.environ.get("HELIX_G1_SMOKE", "1") == "0":
        print("  NOTE  HELIX_G1_SMOKE=0: skipped")
    else:
        src = open(os.path.join(ROOT, "scripts", "e2e_smoke.py")).read()
        copy = os.path.join(stack.log_dir, "e2e_smoke_pg.py")
        with open(copy, "w") as fh:
            fh.write(src.replace("http://localhost:8080", U("gateway")))
        p = subprocess.run([sys.executable, copy], capture_output=True, text=True, timeout=1800, cwd=ROOT)
        m = re.search(r"RESULT: (\d+) passed, (\d+) failed", p.stdout)
        fails = [ln for ln in p.stdout.splitlines() if ln.strip().startswith("FAIL")]
        check(f"e2e_smoke on PostgreSQL: {m.group(1) if m else '?'} passed, {m.group(2) if m else '?'} failed",
              p.returncode == 0 and m and m.group(2) == "0", "; ".join(fails[:8]) or p.stdout[-800:])

    # ================================================================= 4. lifecycle
    section("4. a representative lifecycle on PostgreSQL")
    cp = H.make_counterparty(stack, f"G1 Postgres Steel {SUF} Ltd", f"U27100MH2015PLC{SUF}")
    ref = H.make_deal(stack, cp["legalName"], "G1 capex on PostgreSQL", 300_000_000, cp=cp)
    st, rs = call(U("risk"), "GET", f"/api/risk/{ref}")
    rating, pricing = (rs or {}).get("rating") or {}, (rs or {}).get("pricing") or {}
    check(f"onboard -> deal {ref} -> spread -> rate -> capital -> price: grade {rating.get('finalGrade')}, "
          f"PD {rating.get('pd')}, rate {pricing.get('recommendedRate')}",
          st == 200 and rating.get("confirmed") and pricing.get("recommendedRate"), f"{st} {rs}")
    st, d = call(U("decision"), "POST", f"/api/decisions/{ref}/route", actor="credit.ops")
    check(f"routed per DoA ({d and d.get('requiredAuthority')}, committee={d and d.get('committeeMode')})",
          st == 200 and d.get("status") == "PENDING_APPROVAL", f"{st} {d}")

    def decide_routed(r, body, single):
        st, cur = call(U("decision"), "GET", f"/api/decisions/{r}")
        if st != 200 or not cur.get("committeeMode"):
            return call(U("decision"), "POST", f"/api/decisions/{r}/decide",
                        dict(body, role=(cur or {}).get("requiredAuthority")), actor=single)
        rank = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
        need = rank.get(str(cur.get("requiredAuthority")), 99)
        st2, recs = call(U("config"), "GET", "/api/masters/ACTOR_ROLE")
        held = {x.get("recordKey"): ((x.get("payload") or {}).get("roles") or []) for x in (recs or [])
                if x.get("status", "ACTIVE") == "ACTIVE"}
        order = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]
        members = [a for a in order if a != cur.get("routedBy")
                   and any(rank.get(x, -1) >= need for x in held.get(a, []))][:max(2, int(cur.get("quorumRequired") or 2))]
        out = (st, cur)
        for m in members:
            out = call(U("decision"), "POST", f"/api/decisions/{r}/decide", dict(body, role=cur.get("requiredAuthority")),
                       actor=m)
            if out[0] != 200 or out[1].get("status") == "DECIDED":
                break
        return out

    st, d = decide_routed(ref, {"outcome": "APPROVE", "rationale": "G1 lifecycle on PostgreSQL"}, "cro")
    check("decided APPROVE by the named authority", st == 200 and d.get("status") == "DECIDED"
          and d.get("outcome") == "APPROVE", f"{st} {d}")
    st, tree = call(U("limit"), "POST", f"/api/limits/build/{ref}", actor="credit.ops")
    check("limit tree built from the deal", st == 200 and len((tree or {}).get("nodes") or []) >= 2, f"{st} {tree}")
    st, cad = call(U("decision"), "POST", "/api/cad/cases",
                   {"applicationRef": ref, "counterpartyName": cp["legalName"], "cpType": "NEW"}, actor="cad.officer")
    items = (cad or {}).get("items") or []
    for it in items:
        call(U("decision"), "POST", f"/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-G1"},
             actor="cad.officer")
    case_id = ((cad or {}).get("cadCase") or {}).get("id")
    st2, comp = call(U("decision"), "POST", f"/api/cad/cases/{case_id}/complete", actor="cad.maker")
    st3, rel = call(U("decision"), "POST", f"/api/cad/cases/{case_id}/limit-release",
                    {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True, "comment": "G1"},
                    actor="cad.maker")
    check("CAD: checklist opened from the master, complied, completed, limits released",
          st == 200 and len(items) >= 1 and st2 == 200 and st3 == 200
          and (rel or {}).get("cadCase", {}).get("status") == "LIMIT_RELEASED", f"{st}/{st2}/{st3} {rel}")
    st, view = call(U("limit"), "GET", f"/api/limits/view?cif={H.q(cp['reference'])}")
    nodes = (view or {}).get("nodes") or []
    leaf = next((n for n in nodes if n["level"] == 2), None) or next((n for n in nodes if n["level"] == 1), None)
    check("limit view: an ACTIVE line with headroom", st == 200 and leaf and leaf.get("available", 0) > 0
          and leaf.get("status") == "ACTIVE", f"{st} {leaf}")
    st, ur = call(U("limit"), "POST", "/api/limits/utilise",
                  {"cif": cp["reference"], "productProcessor": "G1", "actions": [
                      {"lineId": leaf["reference"], "action": "UTILISE", "amount": 1_000_000, "currency": "INR",
                       "transactionRef": f"G1-LC-{SUF}"}]}, actor="product.processor")
    check("utilisation booked and rolled up", st == 200 and ur.get("success"), f"{st} {ur}")
    st, exp = call(U("portfolio"), "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0},
                   actor="credit.ops")
    st2, ecl = call(U("portfolio"), "POST", f"/api/portfolio/exposures/{ref}/ecl", actor="credit.ops")
    check("exposure booked and ECL computed", st == 200 and st2 == 200 and (ecl or {}).get("stage"),
          f"{st}/{st2} {ecl}")
    st, rs2 = call(U("risk"), "GET", f"/api/risk/{ref}")
    check("the figures of record are unchanged by the decision, CAD, limits and booking",
          st == 200 and (rs2 or {}).get("rating", {}).get("pd") == rating.get("pd")
          and (rs2 or {}).get("pricing", {}).get("recommendedRate") == pricing.get("recommendedRate"))

    # ================================================================= 5. concurrency stress
    section("5. concurrency stress — the invariants SQLite's single writer serialised")
    # 4a ownership
    cpo = H.make_counterparty(stack, f"G1 Ownership {SUF} Ltd", f"U27100MH2016PLC{SUF}")
    res = parallel(20, lambda i: call(U("counterparty"), "POST",
                                      f"/api/initiation/counterparties/{cpo['id']}/ownership/request",
                                      {"toRm": f"rm.g1claim{i:02d}", "mode": "CLAIM"}, actor=f"rm.g1claim{i:02d}"))
    ok = [b for s, b in res if s == 200]
    refused = [b for s, b in res if s == 409]
    pending = pg.rows(f"select count(*) from counterparty.ownership_assignments where counterparty_id = {cpo['id']} "
                      "and status = 'PENDING'")[0][0]
    check(f"20 parallel ownership claims: exactly one PENDING transfer ({len(ok)} accepted, {len(refused)} refused)",
          len(ok) == 1 and pending == "1" and len(refused) == 19, f"{[s for s, _ in res]} pending={pending}")
    check("every losing claim got the SQLite-identical 409 OWNERSHIP_TRANSFER_PENDING naming the winner (it waited, "
          "then read the first) — never a 500, never the raw index",
          all("OWNERSHIP_TRANSFER_PENDING" in (msg(b) or "") and f"#{ok[0]['id']}" in msg(b) for b in refused) if ok
          else False, str([msg(b) for b in refused][:3]))
    # 4b ingestion
    key = f"WC-G1-{SUF}"
    envl = {"source": "SANCTIONS_SCREENING", "vendor": "WorldCheck", "idempotencyKey": key, "payloadVersion": "2024-06",
            "payload": {"entityName": cpo["legalName"], "matches": [
                {"list": "OFAC", "name": cpo["legalName"], "score": 0.71, "risk": "HIGH", "fields": ["name"]},
                {"list": "PEP", "name": cpo["legalName"], "score": 0.6, "risk": "MEDIUM", "fields": ["name"]}]}}
    res = parallel(20, lambda i: call(U("counterparty"), "POST", f"/api/counterparties/{cpo['id']}/ingest/screening",
                                      envl, actor="compliance.officer"))
    acc = [b for s, b in res if s == 200 and b.get("accepted") and not b.get("duplicate")]
    dup = [b for s, b in res if s == 200 and b.get("duplicate")]
    rows = pg.rows(f"select count(*) from counterparty.ingestion_records where idempotency_key = '{key}'")[0][0]
    hits = pg.rows(f"select count(*) from counterparty.screening_hits where counterparty_id = {cpo['id']}")[0][0]
    check(f"20 parallel ingests of one key: one ingestion row, one set of hits ({hits}), 1 accepted + 19 duplicate "
          "replays (all 200)", len(acc) == 1 and len(dup) == 19 and rows == "1" and hits == "2",
          f"{[s for s, _ in res]} rows={rows} hits={hits}")
    # 4c exports
    res = parallel(20, lambda i: call(U("portfolio"), "POST", "/api/exports/erm", actor="export.batch"))
    ids = {b.get("id") for s, b in res if s == 200}
    asof = time.strftime("%Y-%m-%d", time.gmtime())
    n = pg.rows("select count(*) from portfolio.export_batches where idempotency_key like 'ERM:OBLIGOR_RISK:%'")[0][0]
    check(f"20 parallel ERM exports: one batch for the day, every caller the same batch (id {ids})",
          all(s == 200 for s, _ in res) and len(ids) == 1 and n == "1", f"{[s for s, _ in res]} rows={n}")
    res = parallel(10, lambda i: call(U("portfolio"), "POST", "/api/exports/rating", actor="export.batch"))
    ids = {b.get("id") for s, b in res if s == 200}
    n = pg.rows("select count(*) from portfolio.export_batches where idempotency_key like 'ERM:OBLIGOR_RATING:%'")[0][0]
    check("10 parallel RATING exports (upstream reads outside the write): one batch, the same for every caller",
          all(s == 200 for s, _ in res) and len(ids) == 1 and n == "1", f"{[(s, msg(b)) for s, b in res][:3]} rows={n}")
    # 4d limit utilisation
    st, v = call(U("limit"), "GET", f"/api/limits/view?cif={H.q(cp['reference'])}")
    line = next(n for n in v["nodes"] if n["reference"] == leaf["reference"])
    head = line["available"]
    slice_ = float(int(head / 10))
    res = parallel(20, lambda i: call(U("limit"), "POST", "/api/limits/utilise", {
        "cif": cp["reference"], "productProcessor": "G1", "actions": [
            {"lineId": line["reference"], "action": "UTILISE", "amount": slice_, "currency": "INR",
             "transactionRef": f"G1-PAR-{SUF}-{i:02d}"}]}, actor="product.processor"))
    succ = sum(1 for s, b in res if s == 200 and b.get("success"))
    st, v2 = call(U("limit"), "GET", f"/api/limits/view?cif={H.q(cp['reference'])}")
    line2 = next(n for n in v2["nodes"] if n["reference"] == leaf["reference"])
    booked = float(pg.rows("select coalesce(sum(coalesce(base_amount, amount)), 0) from limits.utilisations where transaction_ref like "
                           f"'G1-PAR-{SUF}-%' and status = 'CONFIRMED' and action = 'UTILISE'")[0][0] or 0)
    check(f"20 parallel utilisations of 1/10 of the headroom: {succ} confirmed (<= 10), outstanding moved by exactly "
          "the confirmed ledger, never past the line (no lost update)",
          succ == 10 and abs((line2["outstanding"] - line["outstanding"]) - succ * slice_) < 1
          and abs(booked - succ * slice_) < 1 and line2["available"] >= -0.5,
          f"succ={succ} before={line['outstanding']} after={line2['outstanding']} ledger={booked}")
    res = parallel(10, lambda i: call(U("limit"), "POST", "/api/limits/utilise", {
        "cif": cp["reference"], "productProcessor": "G1", "actions": [
            {"lineId": line["reference"], "action": "RELEASE", "amount": slice_, "currency": "INR",
             "transactionRef": f"G1-ONE-{SUF}"}]}, actor="product.processor"))
    one = pg.rows(f"select count(*) from limits.utilisations where transaction_ref = 'G1-ONE-{SUF}' "
                  "and status = 'CONFIRMED'")[0][0]
    check("10 parallel replays of ONE transaction ref: one booking, nine idempotent replies", one == "1"
          and all(s == 200 for s, _ in res), f"rows={one} {[s for s, _ in res]}")
    # 4e master version line
    mkey = f"G1_STRESS_{SUF}"
    res = parallel(10, lambda i: call(U("config"), "POST", "/api/masters/CODE_VALUE", {
        "recordKey": mkey, "payload": {"domain": mkey, "label": f"G1 stress {i}", "values": [
            {"code": f"V{i}", "label": f"value {i}", "sortOrder": i}]}}, actor="master.maker"))
    vers = sorted(b.get("version") for s, b in res if s == 200)
    check(f"10 parallel submits of one master record: 10 DISTINCT versions {vers}",
          vers == list(range(1, 11)), f"{[(s, msg(b)) for s, b in res if s != 200][:3]} {vers}")
    # 4f workflow instance + exposure booking
    st, app2 = call(U("origination"), "POST", "/api/applications", {
        "counterpartyId": cpo["id"], "counterpartyRef": cpo["reference"], "counterpartyName": cpo["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 10_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "G1 workflow race",
        "collateralType": "PROPERTY", "collateralValue": 8_000_000, "secured": True}, actor="rm.user")
    ref2 = (app2 or {}).get("reference", f"HLX-G1-{SUF}")
    pg.psql(pg.database, f"delete from workflow.workflow_stage_states where instance_id in (select id from "
                         f"workflow.workflow_instances where application_reference = '{ref2}')")
    pg.psql(pg.database, f"delete from workflow.workflow_instances where application_reference = '{ref2}'")
    res = parallel(10, lambda i: call(U("workflow"), "POST", "/api/workflow/instances",
                                      {"applicationReference": ref2, "jurisdiction": "IN-RBI",
                                       "segment": "MID_CORPORATE"}, actor="system.origination-service"))
    wf_ids = {b.get("id") for s, b in res if s == 200}
    n = pg.rows(f"select count(*) from workflow.workflow_instances where application_reference = '{ref2}'")[0][0]
    check("10 parallel workflow materialisations of one deal: one instance, every caller the same one",
          n == "1" and len(wf_ids) == 1 and all(s == 200 for s, _ in res), f"{[(s, msg(b)) for s, b in res][:3]} n={n}")
    res = parallel(10, lambda i: call(U("portfolio"), "POST", f"/api/portfolio/exposures/{ref}/register",
                                      {"daysPastDue": 0}, actor="credit.ops"))
    n = pg.rows(f"select count(*) from portfolio.exposure_records where application_reference = '{ref}'")[0][0]
    check("10 parallel bookings of one deal: one exposure row, every call 200", n == "1"
          and all(s == 200 for s, _ in res), f"{[(s, msg(b)) for s, b in res][:3]} n={n}")
    # 4g notification idempotency
    nk = f"g1-dedupe-{SUF}"
    res = parallel(10, lambda i: call(U("copilot"), "POST", "/api/notifications/_test-enqueue", {
        "eventType": "G1_STRESS", "templateKey": "G1_STRESS", "subjectType": "Test", "subjectRef": f"G1-{SUF}",
        "dedupeKey": nk, "vars": {"n": i}}, actor="e2e.test"))
    nids = {b.get("id") for s, b in res if s == 200}
    n = pg.rows(f"select count(*) from copilot.notifications where dedupe_key = '{nk}'")[0][0]
    check("10 parallel enqueues of one notification key: one row, every caller the same row",
          n == "1" and len(nids) == 1, f"{[(s, msg(b)) for s, b in res][:3]} n={n}")
    # 4g2 human approval gate: two DIFFERENT eligible approvers decide one PENDING_L1 concession at the same instant.
    # Without the row lock both read PENDING_L1, both got 200, two decision events were written and the last write
    # stood; with KeyedLock the second waits, reads APPROVED and gets the existing "already APPROVED" 409.
    cref = H.make_deal(stack, cpo["legalName"], "G1 concession decision race", 40_000_000, cp=cpo)
    st, rsc = call(U("risk"), "GET", f"/api/risk/{cref}")
    crate = ((rsc or {}).get("pricing") or {}).get("recommendedRate") or 0
    st, pex = call(U("risk"), "POST", f"/api/risk/{cref}/pricing/exception",
                   {"proposedRate": round(crate - 0.003, 6), "reason": "G1 concession decision race"}, actor="rm.user")
    pex = pex or {}
    check(f"a single-level concession #{pex.get('id')} is PENDING_L1 ({pex.get('requiredAuthority')} tier)",
          st == 200 and pex.get("status") == "PENDING_L1" and pex.get("requiredLevels") == 1,
          f"{st} {msg(pex)} levels={pex.get('requiredLevels')}")
    approvers = ["cro", "credit.committee"]   # both hold a committee-class tier, neither is the proposer
    start = threading.Barrier(2)

    def decide_concession(i):
        start.wait(timeout=60)
        return call(U("risk"), "POST", f"/api/risk/pricing/exception/{pex.get('id')}/decision",
                    {"approve": True, "comment": f"G1 race {approvers[i]}"}, actor=approvers[i])

    res = parallel(2, decide_concession)
    won = [approvers[i] for i, (s, _) in enumerate(res) if s == 200]
    lost = [b for s, b in res if s == 409]
    ev = pg.rows("select actor from risk.audit_events where event_type in ('PRICING_EXCEPTION_APPROVED', "
                 f"'PRICING_EXCEPTION_L1_APPROVED', 'PRICING_EXCEPTION_REJECTED') and ((subject_type = 'Application' "
                 f"and subject_id = '{cref}') or (subject_type = 'PricingException' and subject_id = '{pex.get('id')}'))")
    rowc = pg.rows(f"select status, approverl1 from risk.pricing_exceptions where id = {pex.get('id') or 0}")
    check(f"2 approvers deciding one concession at once: exactly one 200 ({won}) and one 409, never a 5xx",
          len(won) == 1 and len(lost) == 1, f"{[(s, msg(b)) for s, b in res]}")
    check("the loser got the SQLite-identical refusal 'Pricing exception already APPROVED' (it waited, then read the "
          "winner's decision)", bool(lost) and "already APPROVED" in (msg(lost[0]) or ""),
          str([msg(b) for b in lost]))
    check(f"exactly ONE decision audit event, by the winner ({[r[0] for r in ev]})",
          len(ev) == 1 and bool(won) and ev[0][0] == won[0], f"events={ev} won={won}")
    check(f"the concession holds the winner's decision ({rowc})",
          len(rowc) == 1 and bool(won) and rowc[0][0] == "APPROVED" and rowc[0][1] == won[0], f"{rowc} won={won}")

    # 4h two decision-service instances on one schema
    port_b = H.free_port()
    spawn(stack, "decision", port_b, log_name="decision-b.log")
    up_b = H.wait_health(port_b, timeout=240)
    check("a SECOND decision-service instance boots on the same schema (Flyway: nothing to apply)", up_b)
    UB = f"http://127.0.0.1:{port_b}"
    cpr = H.make_counterparty(stack, f"G1 Route Race {SUF} Ltd", f"U27100MH2017PLC{SUF}")
    rref = H.make_deal(stack, cpr["legalName"], "G1 route race", 120_000_000, cp=cpr)
    res = parallel(10, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/decisions/{rref}/route",
                                      actor="credit.ops", timeout=200))
    oks = [b for s, b in res if s == 200]
    moved = [b for s, b in res if s == 409 and "ROUTING_MOVED" in (msg(b) or "")]
    st, histo = call(U("decision"), "GET", f"/api/decisions/{rref}/history")
    check(f"10 parallel routes split across two instances: serialised by the DATABASE lock — {len(oks)} routes, "
          f"{len(histo or [])} decisions, no ROUTING_MOVED, no 5xx",
          len(oks) == 10 and not moved and len(histo or []) == len(oks)
          and all(s in (200, 409) for s, _ in res), f"{[(s, msg(b)) for s, b in res if s != 200][:3]}")
    # the lock really is in the database: hold it from psql, as a third instance would
    held = HeldLock(pg, str(cluster_key("decision.credit-route")))
    check("psql (outside every JVM) holds the credit-route cluster lock", held.held)
    with cf.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(call, U("decision"), "POST", f"/api/decisions/{rref}/route", None, "credit.ops", 200)
        time.sleep(4)
        waited = not fut.done()
        held.release()
        st, _ = fut.result(timeout=200)
    check("a route WAITS while another holder has the cluster lock, then completes (200) once it is released",
          waited and st == 200, f"waited={waited} st={st}")
    held = HeldLock(pg, f"{jhash('counterparty-ownership')}, {jhash('all')}")
    cpw = H.make_counterparty(stack, f"G1 Lock Wait {SUF} Ltd", f"U27100MH2018PLC{SUF}")
    with cf.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(call, U("counterparty"), "POST", f"/api/initiation/counterparties/{cpw['id']}/ownership/request",
                        {"toRm": "rm.g1wait", "mode": "CLAIM"}, "rm.g1wait")
        time.sleep(4)
        waited = not fut.done()
        held.release()
        st, _ = fut.result(timeout=60)
    check("an ownership claim WAITS on the database key lock held elsewhere, then completes (200)",
          held.held and waited and st == 200, f"held={held.held} waited={waited} st={st}")
    held = HeldLock(pg, str(cluster_key("decision.lifecycle-outbox.sweep")))
    with cf.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(call, UB, "POST", "/api/decisions/lifecycle/outbox/sweep", None, "system.decision-service", 120)
        time.sleep(4)
        waited = not fut.done()
        held.release()
        st, sw = fut.result(timeout=120)
    check("the lifecycle-outbox sweep is one-at-a-time across instances: it waits for the holder, then runs",
          held.held and waited and st == 200, f"waited={waited} st={st} {sw}")
    before_n = pg.rows("select count(*) from portfolio.export_batches")[0][0]
    held = HeldLock(pg, f"{jhash('export-batch')}, {jhash('CPR:PORTFOLIO_COMPOSITION:' + asof)}")
    st, b = call(U("portfolio"), "POST", "/api/exports/cpr", actor="export.batch", timeout=60)
    held.release()
    n = pg.rows("select count(*) from portfolio.export_batches")[0][0]
    check("a key held past its bound (3 s on this portfolio-service) is 409 BUSY naming it, nothing written",
          st == 409 and "BUSY" in (msg(b) or "") and n == before_n, f"{st} {msg(b)} rows {before_n}->{n}")
    st, b = call(U("portfolio"), "POST", "/api/exports/cpr", actor="export.batch")
    check("...and the same export succeeds once the key is free", st == 200, f"{st} {msg(b)}")

    # 4i (H.3) the automated decision lane under a race: parallel routes of ONE scheme-tagged deal across BOTH
    # decision instances under an active DECLINE_ONLY pack -> exactly one automated decision and one evaluation row.
    adcode = f"g1_auto_race_{SUF}"
    adscheme = f"G1R{SUF}"
    adpayload = {"mode": "DECLINE_ONLY", "qaSampleRate": 0.10, "appealWindowDays": 15, "illustrative": True, "schemes": [{
        "code": adscheme, "label": "G1 race scheme", "scope": {"segments": ["MID_CORPORATE"]}, "currency": "INR",
        "maxAmount": 500_000_000, "requiredEvidence": ["spreadConfirmed", "ratingConfirmed"],
        "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT", "value": 0.0,
                         "reasonCode": "DR_PD_ABOVE_APPETITE"}]}]}
    st, rec = call(U("config"), "POST", "/api/masters/ACTOR_ROLE", {"recordKey": "policy.author.g1", "jurisdiction": None,
                   "payload": {"displayName": "G1 policy author", "roles": ["CREDIT_POLICY_AUTHOR"]}}, actor="config.admin")
    call(U("config"), "POST", f"/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.checker")

    def ad_activate(payload, label):
        st, dr = call(U("config"), "POST", "/api/rulepacks", {
            "jurisdiction": "IN-RBI", "type": "AUTO_DECISION_POLICY", "code": adcode, "payload": payload,
            "effectiveFrom": "2026-01-01", "rationale": f"G1 auto-decision race ({label})"}, actor="policy.author.g1")
        s1, _ = call(U("config"), "POST", f"/api/rulepacks/{(dr or {}).get('id')}/signoff?control=policy",
                     actor="policy.betty")
        if payload.get("mode") not in ("OFF", "SHADOW"):
            # H.6: the model-risk signer records the automated-decision impact preview first.
            call(U("config"), "POST", f"/api/rulepacks/{(dr or {}).get('id')}/preview-ack", actor="modelrisk.carol",
                 timeout=300)
        s2, pk = call(U("config"), "POST", f"/api/rulepacks/{(dr or {}).get('id')}/signoff?control=model-risk",
                      actor="modelrisk.carol")
        return st, s1, s2, pk

    sts = ad_activate(adpayload, "DECLINE_ONLY")
    check("a DECLINE_ONLY AUTO_DECISION_POLICY drafted and dual-signed on PostgreSQL",
          sts[:3] == (200, 200, 200) and (sts[3] or {}).get("active"), f"{sts[:3]}")
    cpa = H.make_counterparty(stack, f"G1 Auto Race {SUF} Ltd", f"U27100MH2019PLC{SUF}")
    st, app = call(U("origination"), "POST", "/api/applications", {
        "counterpartyId": cpa["id"], "counterpartyRef": cpa["reference"], "counterpartyName": cpa["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 40_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "G1 auto race",
        "collateralType": "PROPERTY", "collateralValue": 32_000_000, "secured": True, "scheme": adscheme},
        actor="rm.user")
    aref = (app or {}).get("reference")
    call(U("origination"), "POST", f"/api/applications/{aref}/spread", {"periods": H.periods()}, actor="analyst.user")
    call(U("origination"), "POST", f"/api/applications/{aref}/spread/confirm", actor="credit.officer")
    call(U("risk"), "POST", f"/api/risk/{aref}/rate", actor="analyst.user")
    call(U("risk"), "POST", f"/api/risk/{aref}/rating/confirm", actor="credit.officer")
    call(U("risk"), "POST", f"/api/risk/{aref}/capital", actor="credit.ops")
    call(U("risk"), "POST", f"/api/risk/{aref}/pricing", actor="rm.user")
    res = parallel(10, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/decisions/{aref}/route",
                                      actor="credit.ops", timeout=200))
    autos = pg.rows(f"select outcome, decision_id from decision.auto_decisions where application_reference = '{aref}'")
    decs = pg.rows(f"select status, outcome, decision_mode from decision.credit_decisions "
                   f"where application_reference = '{aref}'")
    check(f"10 parallel routes of one scheme deal across two instances: ONE AUTO_DECLINE evaluation ({autos}) and ONE "
          f"decision, AUTOMATED / DECIDED / DECLINE ({decs}); every caller 200 or 409, no 5xx",
          len(autos) == 1 and autos[0][0] == "AUTO_DECLINE" and len(decs) == 1
          and decs[0] == ["DECIDED", "DECLINE", "AUTOMATED"] and all(s in (200, 409) for s, _ in res),
          f"{[(s, msg(b)) for s, b in res if s != 200][:3]}")
    # restore: the same pack line as an OFF head, so nothing later in this run auto-decides
    sts = ad_activate(dict(adpayload, mode="OFF"), "restore OFF")
    check("the race pack is replaced by an OFF head (dual-signed)", sts[:3] == (200, 200, 200), f"{sts[:3]}")

    # 4i-b (week 3, H.3) an automated APPROVAL under the same race: the same pack line (its DECLINE_ONLY version above
    # ran the scheme, so the rollout order holds) as an APPROVE_AND_DECLINE head with every approval evidence item, a
    # scheme-scoped ELIGIBILITY_POLICY, and a deal every item holds for -> ONE AUTO_APPROVE evaluation, ONE decision.
    ev_all = ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear", "pricingOfRecord",
              "eligibilityPassed", "noOpenEws", "noNormBreach", "pricingAccepted", "noDeviations"]
    appr_scheme = dict(adpayload["schemes"][0], requiredEvidence=ev_all,
                       declineWhen=[{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                                     "value": 1.0, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
                       approveWhen=[{"id": "PD_WITHIN", "label": "PD within appetite", "fact": "rating.pd",
                                     "op": "LTE", "value": 1.0}],
                       approveCaps={"maxAmount": 500_000_000, "maxTenorMonths": 120, "maxPd": 1.0,
                                    "maxAuthority": "CRO"})
    appr_payload = dict(adpayload, mode="APPROVE_AND_DECLINE", qaSampleOutcomes=["AUTO_DECLINE", "AUTO_APPROVE"],
                        schemes=[appr_scheme])
    ekey = f"G1_ELIG_{SUF}"
    st, er = call(U("config"), "POST", "/api/masters/ELIGIBILITY_POLICY", {"recordKey": ekey, "jurisdiction": "IN-RBI",
                  "payload": {"label": "G1 race eligibility", "priority": 1, "scope": {"schemes": [adscheme]},
                              "rules": [{"id": "MAX_AMOUNT", "label": "Within 10bn", "severity": "HARD",
                                         "fact": "requestedAmount", "op": "LTE", "value": 10_000_000_000,
                                         "reasonCode": "DR_ELIGIBILITY"}], "illustrative": True, "active": True}},
                  actor="config.admin")
    call(U("config"), "POST", f"/api/masters/records/{(er or {}).get('id')}/approve", actor="config.checker")
    sts = ad_activate(appr_payload, "APPROVE_AND_DECLINE")
    check("an APPROVE_AND_DECLINE head of the same line is dual-signed on PostgreSQL (the rollout order holds)",
          sts[:3] == (200, 200, 200) and (sts[3] or {}).get("active"), f"{sts[:3]} {str(sts[3])[:300]}")
    cpp = H.make_counterparty(stack, f"G1 Auto Approve Race {SUF} Ltd", f"U27100MH2020PLC{SUF}")
    call(U("counterparty"), "PUT", f"/api/counterparties/{cpp['id']}/profile", {"incorporationDate": "2012-04-01",
         "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}, actor="rm.user")
    call(U("counterparty"), "POST", f"/api/counterparties/{cpp['id']}/kyc/verify", actor="compliance.officer")
    st, app = call(U("origination"), "POST", "/api/applications", {
        "counterpartyId": cpp["id"], "counterpartyRef": cpp["reference"], "counterpartyName": cpp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 40_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "G1 auto approve race",
        "collateralType": "PROPERTY", "collateralValue": 32_000_000, "secured": True, "scheme": adscheme},
        actor="rm.user")
    pref = (app or {}).get("reference")
    call(U("origination"), "POST", f"/api/applications/{pref}/spread", {"periods": H.periods()}, actor="analyst.user")
    call(U("origination"), "POST", f"/api/applications/{pref}/spread/confirm", actor="credit.officer")
    call(U("risk"), "POST", f"/api/risk/{pref}/rate", actor="analyst.user")
    call(U("risk"), "POST", f"/api/risk/{pref}/rating/confirm", actor="credit.officer")
    call(U("risk"), "POST", f"/api/risk/{pref}/capital", actor="credit.ops")
    call(U("risk"), "POST", f"/api/risk/{pref}/pricing", actor="rm.user")
    call(U("risk"), "POST", f"/api/risk/{pref}/pricing/accept", {}, actor="rm.user")
    res = parallel(10, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/decisions/{pref}/route",
                                      actor="credit.ops", timeout=200))
    autos = pg.rows(f"select outcome, decision_id from decision.auto_decisions where application_reference = '{pref}'"
                    f" and outcome = 'AUTO_APPROVE'")
    decs = pg.rows(f"select status, outcome, decision_mode from decision.credit_decisions "
                   f"where application_reference = '{pref}'")
    check(f"10 parallel routes of one approvable deal across two instances: ONE AUTO_APPROVE evaluation ({autos}) and "
          f"ONE decision, AUTOMATED / DECIDED / APPROVE ({decs}); the rest REFER over the standing approval or 409, "
          f"no 5xx",
          len(autos) == 1 and len([d for d in decs if d[2] == "AUTOMATED"]) == 1
          and ["DECIDED", "APPROVE", "AUTOMATED"] in decs and all(s in (200, 409) for s, _ in res),
          f"{[(s, msg(b)) for s, b in res if s != 200][:3]} decs={decs}")
    sts = ad_activate(dict(adpayload, mode="OFF"), "restore OFF after the approval race")
    check("...and the line is OFF again (dual-signed)", sts[:3] == (200, 200, 200), f"{sts[:3]}")
    st, er2 = call(U("config"), "POST", "/api/masters/ELIGIBILITY_POLICY", {"recordKey": ekey, "jurisdiction": "IN-RBI",
                   "payload": {"label": "G1 race eligibility", "priority": 1, "scope": {"schemes": [adscheme]},
                               "rules": [{"id": "MAX_AMOUNT", "label": "Within 10bn", "severity": "HARD",
                                          "fact": "requestedAmount", "op": "LTE", "value": 10_000_000_000,
                                          "reasonCode": "DR_ELIGIBILITY"}], "illustrative": True, "active": False}},
                   actor="config.admin")
    call(U("config"), "POST", f"/api/masters/records/{(er2 or {}).get('id')}/approve", actor="config.checker")

    # 4j (week 4, Theme T) the Sharia board and the commodity Murabaha under a race, across BOTH decision instances,
    # on one Islamic (BH-CBB) deal built by scripts/_islamic_fixture.py through this stack's gateway.
    import _islamic_fixture as F  # noqa: E402
    import commodity_broker_stub as BRK  # noqa: E402
    F.bind(stack, check)
    F.setup()
    wf_before, pr_before = F.active("WORKFLOW_DEFINITION"), F.active("PRICING")
    F.sign_islamic_packs()
    sref = F.islamic_deal(f"PgSharia{SUF}")
    res = parallel(8, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/sharia/{sref}/convene",
                                     {"note": "G1 convene race"}, actor=F.CONVENER, timeout=200))
    oks = [b for s_, b in res if s_ == 200]
    lost = [msg(b) for s_, b in res if s_ == 409]
    check(f"[T] 8 parallel convenes of one Islamic deal across two instances: ONE 200, the rest 409 "
          f"SHARIA_ALREADY_CONVENED / SHARIA_CONVENE_BUSY, never a 5xx",
          len(oks) == 1 and len(lost) == 7
          and all("SHARIA_ALREADY_CONVENED" in (m or "") or "SHARIA_CONVENE_BUSY" in (m or "") for m in lost),
          f"{[(s_, (msg(b) or '')[:120]) for s_, b in res if s_ != 200][:4]}")
    n = pg.rows(f"select count(*) from decision.sharia_reviews where application_reference = '{sref}'")[0][0]
    check("[T] decision.sharia_reviews holds ONE round for the deal", n == "1", f"rows={n}")
    s1 = F.SCHOLARS[0]
    res = parallel(6, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/sharia/{sref}/opinions",
                                     {"outcome": "APPROVE", "rationale": "G1 race: the structure is permissible.",
                                      "conditions": []}, actor=s1, timeout=200))
    n = pg.rows(f"select count(*) from decision.sharia_opinions where application_reference = '{sref}' "
                f"and voter = '{s1}'")[0][0]
    check(f"[T] one scholar's 6 parallel opinions: ONE opinion row ({n}), every caller 200 / 403 / 409, no 5xx",
          n == "1" and all(s_ in (200, 403, 409) for s_, _ in res), f"{[(s_, (msg(b) or '')[:120]) for s_, b in res][:4]}")
    F.must(*F.opine(sref, F.SCHOLARS[1]), "second opinion")
    check("[T] the board APPROVED the deal on PostgreSQL", F.verdict(sref).get("status") == "APPROVED",
          (msg(F.verdict(sref)) or "")[:200])
    F.decide(sref)
    F.cad_completed(sref)
    F.seed_actor("ops.g1", "Treasury operations (G1)", ["TREASURY_OPS"])
    for svc_ in ("decision",):
        call(U(svc_), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
        call(UB, "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
    stub = BRK.Stub()
    try:
        F.must(*F.master("COMMODITY_BROKER", "G1STUB", {
            "name": "Illustrative commodity broker (stub)", "approved": True, "baseUrl": stub.base, "host": "127.0.0.1",
            "buyerId": "BANK-G1", "jurisdictions": [F.BH], "commodities": ["COPPER"], "currencies": ["BHD"],
            "contract": "helix.commodity-broker/1", "licence": "illustrative", "illustrative": True}), "G1 broker")
        sfac = F.facility_refs(sref)[0]
        res = parallel(6, lambda i: call(UB if i % 2 else U("decision"), "POST",
                                         f"/api/commodity-murabaha/{sref}/facilities/{sfac}/purchase",
                                         {"brokerCode": "G1STUB", "commodity": "COPPER", "note": "G1 race"},
                                         actor="ops.g1", timeout=200))
        n = pg.rows(f"select count(*) from decision.commodity_trades where application_reference = '{sref}'")[0][0]
        check(f"[T2] 6 parallel purchases of one Murabaha facility across two instances: ONE trade ({n}), the rest "
              f"409 MURABAHA_TRADE_OPEN, no 5xx",
              n == "1" and len([1 for s_, _ in res if s_ == 200]) == 1
              and all(s_ == 200 or (s_ == 409 and "MURABAHA_TRADE_OPEN" in (msg(b) or "")) for s_, b in res),
              f"{[(s_, (msg(b) or '')[:120]) for s_, b in res if s_ != 200][:4]}")
        F.must(*F.master("COMMODITY_BROKER", "G1STUB", {
            "name": "Illustrative commodity broker (stub)", "approved": False, "baseUrl": stub.base, "host": "127.0.0.1",
            "buyerId": "BANK-G1", "jurisdictions": [F.BH], "commodities": ["COPPER"], "currencies": ["BHD"],
            "contract": "helix.commodity-broker/1", "licence": "illustrative", "illustrative": True}),
            "G1 broker withdrawn")
    finally:
        stub.stop()
    rate = (F.risk_summary(sref).get("pricing") or {}).get("recommendedRate")
    F.must(*F.g("POST", f"/risk/api/risk/{sref}/pricing/exception",
                {"proposedRate": round(float(rate) + 0.01, 6), "reason": "G1: a premium (auto-approved)"},
                actor="rm.user"), "G1 concession")
    check("[T3] an approved concession makes the decided deal's review STALE", F.verdict(sref).get("status") == "STALE",
          (msg(F.verdict(sref)) or "")[:200])
    res = parallel(6, lambda i: call(UB if i % 2 else U("decision"), "POST", f"/api/sharia/{sref}/rereview",
                                     {"note": "G1 re-review race"}, actor=F.CONVENER, timeout=200))
    n = pg.rows(f"select count(*) from decision.sharia_reviews where application_reference = '{sref}' "
                f"and kind = 'REREVIEW'")[0][0]
    check(f"[T3] 6 parallel re-review convenes across two instances: ONE local round ({n}), the rest 409 "
          f"SHARIA_ROUND_OPEN / SHARIA_CONVENE_BUSY, no 5xx",
          n == "1" and len([1 for s_, _ in res if s_ == 200]) == 1
          and all(s_ == 200 or (s_ == 409 and ("SHARIA_ROUND_OPEN" in (msg(b) or "") or "SHARIA_CONVENE_BUSY" in (msg(b) or "")))
                  for s_, b in res), f"{[(s_, (msg(b) or '')[:120]) for s_, b in res if s_ != 200][:4]}")
    # restore: the BH-CBB WORKFLOW_DEFINITION and PRICING lines as they were before the Islamic versions (dual-signed)
    restored = []
    for ptype, prev in (("WORKFLOW_DEFINITION", wf_before), ("PRICING", pr_before)):
        st_, d_ = F.draft(ptype, prev["code"], prev["payload"], "G1: restore the line after the Theme T race")
        st2_, b_ = F.sign(d_) if st_ == 200 else (st_, d_)
        restored.append((ptype, st_, st2_, bool((b_ or {}).get("active"))))
    check("[T] the block restores the BH-CBB WORKFLOW_DEFINITION and PRICING lines it activated (dual-signed)",
          all(r[1] == 200 and r[2] == 200 and r[3] for r in restored), str(restored))

    # 4k (week 4, Theme T2, review e-r2-1) the decisions of ONE amendment under its facility's commodity-trade key,
    # across BOTH decision instances. The key is held from psql (as a Murabaha purchase on another instance would hold
    # it) while the decisions queue on it; released, exactly one decides and the other reads the amendment as the winner
    # stored it (409 'Amendment is <status>'), never a PROPOSED copy it loaded before the lock. A reject queues on the
    # same key, so an approval and a reject of one amendment are one decision, never an approval over a REJECTED one.
    cpm = H.make_counterparty(stack, f"G1 Amendment Race {SUF} Ltd", f"U27100MH2021PLC{SUF}")
    mref = H.make_deal(stack, cpm["legalName"], "G1 amendment race", 60_000_000, cp=cpm)
    st, _t = call(U("limit"), "POST", f"/api/limits/build/{mref}", actor="credit.ops")
    check("[T2] the amendment race deal has a limit tree (built on PostgreSQL)", st == 200, f"{st} {msg(_t)}")
    _s, mfacs = call(U("origination"), "GET", f"/api/applications/{mref}/facilities")
    mfac = ((mfacs or [{}])[0] or {}).get("reference")
    mkey = f"{jhash('commodity-trade')}, {jhash(f'{mref}|{mfac}')}"

    def queued_decisions(label, decisions):
        """POST each (base, path, body) as credit.officer while psql holds the facility's key; release; the answers."""
        held_ = HeldLock(pg, mkey)
        with cf.ThreadPoolExecutor(max_workers=len(decisions)) as ex:
            futs = [ex.submit(call, b_, "POST", p_, body_, "credit.officer", 120) for b_, p_, body_ in decisions]
            time.sleep(4)
            waited_ = not any(f_.done() for f_ in futs)
            held_.release()
            res_ = [f_.result(timeout=120) for f_ in futs]
        check(f"[T2] {label}: each one WAITS on the facility's commodity-trade key held from psql",
              held_.held and waited_, f"held={held_.held} waited={waited_} {[(s_, msg(b_)) for s_, b_ in res_]}")
        return res_

    def facility_amount():
        _s2, fs_ = call(U("origination"), "GET", f"/api/applications/{mref}/facilities")
        return next((f_.get("amount") for f_ in (fs_ or []) if f_.get("reference") == mfac), None)

    def decision_events(aid_):
        return int(pg.rows("select count(*) from decision.audit_events where event_type in "
                           "('FACILITY_AMENDMENT_APPROVED', 'FACILITY_AMENDMENT_REJECTED') and subject_type = "
                           f"'FacilityAmendment' and subject_id = '{aid_}'")[0][0])

    st, am1 = call(U("decision"), "POST", f"/api/amendments/{mref}/propose",
                   {"facilityRef": mfac, "newAmount": 50_000_000, "reason": "G1 amendment race (decrease)"},
                   actor="rm.user")
    aid1 = (am1 or {}).get("id")
    check("[T2] a decrease of the race deal's facility is PROPOSED on PostgreSQL",
          st == 200 and (am1 or {}).get("status") == "PROPOSED", f"{st} {msg(am1)}")
    res = queued_decisions("two approvals of one amendment, one per decision instance",
                           [(U("decision"), f"/api/amendments/{aid1}/approve", {"comment": "G1 race (instance A)"}),
                            (UB, f"/api/amendments/{aid1}/approve", {"comment": "G1 race (instance B)"})])
    lost = [msg(b_) or "" for s_, b_ in res if s_ == 409]
    row = pg.rows(f"select status from decision.facility_amendments where id = {aid1 or 0}")
    check(f"[T2] released: ONE approval 200 and the other 409 'Amendment is APPROVED' (the winner's decision, read "
          f"once the lock was held), ONE decision event ({decision_events(aid1)}), the amendment APPROVED ({row})",
          sorted(s_ for s_, _ in res) == [200, 409] and len(lost) == 1 and "Amendment is APPROVED" in lost[0]
          and decision_events(aid1) == 1 and row == [["APPROVED"]],
          f"{[(s_, msg(b_)) for s_, b_ in res]}")
    check("[T2] ...and the facility of record carries the amendment once (50,000,000)",
          abs((facility_amount() or 0) - 50_000_000) < 1, str(facility_amount()))
    st, am2 = call(U("decision"), "POST", f"/api/amendments/{mref}/propose",
                   {"facilityRef": mfac, "newAmount": 45_000_000, "reason": "G1 amendment race (approve or reject)"},
                   actor="rm.user")
    aid2 = (am2 or {}).get("id")
    check("[T2] a second decrease is PROPOSED", st == 200 and (am2 or {}).get("status") == "PROPOSED",
          f"{st} {msg(am2)}")
    res = queued_decisions("an approval (instance A) and a reject (instance B) of one amendment",
                           [(U("decision"), f"/api/amendments/{aid2}/approve", {"comment": "G1 race approve"}),
                            (UB, f"/api/amendments/{aid2}/reject", {"reason": "G1 race reject"})])
    won = [kind for kind, (s_, _) in zip(("APPROVED", "REJECTED"), res) if s_ == 200]
    lost = [msg(b_) or "" for s_, b_ in res if s_ == 409]
    row = pg.rows(f"select status from decision.facility_amendments where id = {aid2 or 0}")
    amount = facility_amount()
    check(f"[T2] released: ONE decision ({won}), the other 409 naming it, ONE decision event "
          f"({decision_events(aid2)}), the amendment as the winner stored it ({row}) and the facility of record "
          f"amended only when it was approved ({amount})",
          len(won) == 1 and len(lost) == 1 and f"Amendment is {won[0]}" in lost[0] and decision_events(aid2) == 1
          and row == [[won[0]]] and abs((amount or 0) - (45_000_000 if won[0] == "APPROVED" else 50_000_000)) < 1,
          f"{[(s_, msg(b_)) for s_, b_ in res]}")

    # 5u U4 lane c: the guarantee-cover and report-request locks across TWO origination-service instances
    section("5u. U4 lane c: guarantee-cover and report-request races across two origination instances")
    port_ob = H.free_port()
    spawn(stack, "origination", port_ob, log_name="origination-b.log")
    up_ob = H.wait_health(port_ob, timeout=240)
    check("[U4c] a SECOND origination-service instance boots on the same schema (Flyway: nothing to apply)", up_ob)
    OB = f"http://127.0.0.1:{port_ob}"

    def master(mtype, key, payload):
        st_, rec_ = call(U("config"), "POST", f"/api/masters/{mtype}", {"recordKey": key, "payload": payload},
                         actor="config.admin")
        if st_ != 200:
            return st_, rec_
        return call(U("config"), "POST", f"/api/masters/records/{rec_.get('id')}/approve", actor="config.checker")

    st, _sch = master("GUARANTEE_SCHEME", "G1_RACE_SCHEME", {"label": "G1 race scheme", "guarantor": "Agency A",
                                                            "coverPct": 0.5, "active": True, "illustrative": True})
    check("[U4c] a global guarantee scheme is in force for the race", st == 200, f"{st} {msg(_sch)}")
    gcp = H.make_counterparty(stack, f"G1 Cover Race {SUF} Ltd", f"U27100MH2018PLC{SUF}")
    gref = H.make_deal(stack, gcp["legalName"], "G1 cover race", 10_000_000, cp=gcp, rated=False)
    _, gfacs = call(U("origination"), "GET", f"/api/applications/{gref}/facilities")
    gfid = (gfacs or [{}])[0].get("id")
    _, gdoc = call(U("origination"), "POST", "/api/documents",
                   {"subjectType": "Application", "subjectRef": gref, "filename": "guarantee_letter.txt",
                    "contentType": "text/plain",
                    "contentBase64": base64.b64encode(b"Guarantee issued by Agency A under the scheme, covering "
                                                      b"the facility as stated.").decode()}, actor="rm.user")
    cover_rounds, cover_bad = 8, []
    for k in range(cover_rounds):
        res = parallel(10, lambda i: call(OB if i % 2 else U("origination"), "POST",
                                          f"/api/applications/{gref}/facilities/{gfid}/guarantee-covers",
                                          {"schemeCode": "G1_RACE_SCHEME", "sourceDocumentId": (gdoc or {}).get("id")},
                                          actor="credit.ops" if i % 2 else "rm.user", timeout=200))
        open_ids = [r_[0] for r_ in pg.rows(f"select id from origination.facility_guarantee_covers where "
                                            f"application_reference = '{gref}' and status = 'PROPOSED'")]
        pend = [1 for s_, b_ in res if s_ == 409 and "GUARANTEE_COVER_PENDING" in (msg(b_) or "")]
        if not (len(open_ids) == 1 and len([1 for s_, _ in res if s_ == 200]) == 1 and len(pend) == 9
                and all(s_ < 500 for s_, _ in res)):
            cover_bad.append((k, len(open_ids), [(s_, (msg(b_) or "")[:80]) for s_, b_ in res if s_ != 409][:4]))
        for cid in open_ids:   # the next round starts from no open cover
            call(U("origination"), "POST", f"/api/applications/{gref}/facilities/{gfid}/guarantee-covers/{cid}/withdraw",
                 {"reason": f"G1 race round {k} closed"}, actor="rm.user")
    check(f"[U4c] {cover_rounds} rounds of 10 parallel proposals on one facility, split across two instances: each "
          f"round ONE PROPOSED row, one 200 and nine 409 GUARANTEE_COVER_PENDING, no 5xx", not cover_bad,
          f"{cover_bad[:3]}")
    blk = {"from": "2020-01-01", "reportKinds": ["VALUATION", "STOCK_AUDIT", "INSPECTION"],
           "rotation": {"subject": "COLLATERAL", "maxConsecutive": 2}}
    st, _ag = master("VALUATION_AGENCY", "G1_ROTATING", {"name": "G1 Rotating Valuers", "empanelled": True,
                                                         "empanelment": blk})
    check("[U4c] a global agency rotating per COLLATERAL (maxConsecutive 2) is empanelled for the race", st == 200,
          f"{st} {msg(_ag)}")
    O_ = U("origination")

    def held_pair(label, keyref, calls):
        """Hold (report-request, keyref) from psql, start each (base, path, body, actor) at once, check that none has
        returned after 4 s, release, and return the answers. Deterministic: with the lock removed, they return."""
        held_ = HeldLock(pg, f"{jhash('report-request')}, {jhash(keyref)}")
        with cf.ThreadPoolExecutor(max_workers=len(calls)) as ex:
            futs = [ex.submit(call, b_, "POST", p_, body_, a_, 120) for b_, p_, body_, a_ in calls]
            time.sleep(4)
            waited_ = not any(f_.done() for f_ in futs)
            held_.release()
            res_ = [f_.result(timeout=120) for f_ in futs]
        check(f"[U4c] {label}: each one WAITS on the report-request key ({keyref}) held from psql",
              held_.held and waited_, f"held={held_.held} waited={waited_} "
                                      f"{[(s_, (msg(b_) or '')[:100]) for s_, b_ in res_]}")
        return res_

    def new_collateral(ref, label):
        st_, col_ = call(O_, "POST", f"/api/applications/{ref}/collaterals",
                         {"collateralType": "PROPERTY", "description": f"G1 race {label}", "marketValue": 500_000,
                          "haircut": 0.3, "owner": "Borrower", "location": "Pune", "perfectionStatus": "PERFECTED"},
                         actor="rm.user")
        return st_, (col_ or {}).get("id")

    def one_ok_one_rotation(rr):
        return (len([1 for s_, _ in rr if s_ == 200]) == 1
                and len([1 for s_, b_ in rr if s_ == 409 and "AGENCY_ROTATION_REQUIRED" in (msg(b_) or "")]) == 1)

    _s, gapp = call(O_, "GET", f"/api/applications/{gref}")
    gcpref = (gapp or {}).get("counterpartyRef")
    # (u4c-r2-n1) rotation per COLLATERAL: one earlier request at maxConsecutive 2, then two requests of DIFFERENT kinds
    # queued on the counterparty's key, one per instance. Two rounds; each is deterministic on its own.
    for k in range(2):
        st, cid = new_collateral(gref, f"plot {k}")
        st1, _ = call(O_, "POST", f"/api/applications/{gref}/report-requests",
                      {"reportKind": "VALUATION", "agencyKey": "G1_ROTATING", "collateralId": cid}, actor="credit.ops")
        rr = held_pair(f"round {k + 1}: two requests of DIFFERENT kinds for one collateral, one per instance",
                       gcpref, [(O_ if i == 0 else OB, f"/api/applications/{gref}/report-requests",
                                 {"reportKind": ("STOCK_AUDIT", "INSPECTION")[i], "agencyKey": "G1_ROTATING",
                                  "collateralId": cid}, ("credit.ops", "cad.maker")[i]) for i in range(2)])
        check(f"[U4c] round {k + 1}: released, exactly ONE 200 and one 409 AGENCY_ROTATION_REQUIRED (one earlier "
              "request, maxConsecutive 2, rotating per COLLATERAL)", st == 200 and st1 == 200
              and one_ok_one_rotation(rr), str([(s_, (msg(b_) or "")[:100]) for s_, b_ in rr]))

    # (B15) rotation per COUNTERPARTY across TWO applications of one counterparty: the lock must be the counterparty's,
    # not the application's, or the two requests never meet.
    st, _agc = master("VALUATION_AGENCY", "G1_ROT_CP", {"name": "G1 Counterparty Rotating Valuers", "empanelled": True,
                                                        "empanelment": {"from": "2020-01-01",
                                                                        "reportKinds": ["VALUATION", "STOCK_AUDIT"],
                                                                        "rotation": {"subject": "COUNTERPARTY",
                                                                                     "maxConsecutive": 2}}})
    gref2 = H.make_deal(stack, gcp["legalName"], "G1 cover race (second deal)", 5_000_000, cp=gcp, rated=False)
    st1, _ = call(O_, "POST", f"/api/applications/{gref}/report-requests",
                  {"reportKind": "VALUATION", "agencyKey": "G1_ROT_CP"}, actor="credit.ops")
    rr = held_pair("(B15) one request per APPLICATION of one counterparty, one per instance", gcpref,
                   [(O_, f"/api/applications/{gref}/report-requests", {"reportKind": "STOCK_AUDIT",
                                                                       "agencyKey": "G1_ROT_CP"}, "credit.ops"),
                    (OB, f"/api/applications/{gref2}/report-requests", {"reportKind": "VALUATION",
                                                                        "agencyKey": "G1_ROT_CP"}, "cad.maker")])
    check("[U4c] (B15) released, exactly ONE 200 and one 409 AGENCY_ROTATION_REQUIRED across the two applications "
          "(one earlier request, maxConsecutive 2, rotating per COUNTERPARTY)",
          st == 200 and st1 == 200 and one_ok_one_rotation(rr),
          f"{st} {st1} {[(s_, (msg(b_) or '')[:100]) for s_, b_ in rr]}")

    # (B19) the analyse link: a cancel and an analyse naming ONE REQUESTED request, queued on its key, one per instance
    st, bcid = new_collateral(gref, "analyse link")
    st1, brq = call(O_, "POST", f"/api/applications/{gref}/report-requests",
                    {"reportKind": "VALUATION", "agencyKey": "G1_ROTATING", "collateralId": bcid}, actor="credit.ops")
    brid = (brq or {}).get("id")
    _s, bdoc = H.upload(O_, gref, "g1_race_valuation.txt",
                        b"VALUATION REPORT\nName of the valuer: G1 Rotating Valuers\nDate of valuation: 15-10-2026\n"
                        b"Fair market value: INR 450000\nRealisable value: INR 400000\n", declared="OTHER", actor="rm.user")
    rr = held_pair("(B19) a cancel and an analyse naming one REQUESTED request, one per instance", gcpref,
                   [(O_, f"/api/report-requests/{brid}/cancel", {"reason": "G1 race: cancel against analyse"},
                     "credit.ops"),
                    (OB, f"/api/applications/{gref}/third-party-reports",
                     {"documentId": (bdoc or {}).get("id"), "collateralId": bcid, "requestId": brid}, "credit.ops")])
    _s, bnow = call(O_, "GET", f"/api/report-requests/{brid}", actor="credit.ops")
    linked = pg.rows(f"select id from origination.third_party_reports where request_id = {brid or 0}")
    cancel_won = rr[0][0] == 200 and rr[1][0] == 409 and (bnow or {}).get("status") == "CANCELLED" \
        and (bnow or {}).get("reportId") is None and not linked
    analyse_won = rr[1][0] == 200 and rr[0][0] == 409 and (bnow or {}).get("status") == "RECEIVED" \
        and (bnow or {}).get("reportId") == (rr[1][1] or {}).get("id") and len(linked) == 1
    check("[U4c] (B19) released, exactly ONE succeeds: the request ends CANCELLED with no report linked, or RECEIVED "
          "naming the report", st == 200 and st1 == 200 and (cancel_won or analyse_won),
          f"{[(s_, (msg(b_) or '')[:100]) for s_, b_ in rr]} {json.dumps(bnow)[:200]} linked={linked}")

    # ================================================================= 6. database backstop
    section("6. the database-level backstop: the G1 unique indexes refuse a duplicate written past the service")
    one_pending = pg.rows(f"select counterparty_id, to_rm from counterparty.ownership_assignments where "
                          f"counterparty_id = {cpo['id']} and status = 'PENDING'")
    try:
        pg.psql(pg.database, "insert into counterparty.ownership_assignments (counterparty_id, mode, status, to_rm, "
                             f"requested_at) values ({cpo['id']}, 'CLAIM', 'PENDING', 'rm.bypass', now())")
        refused = False
    except RuntimeError as e:
        refused = "uq_ownership_one_pending" in str(e)
    check("a second PENDING transfer inserted straight into PostgreSQL is refused by uq_ownership_one_pending",
          refused and len(one_pending) == 1)
    try:
        pg.psql(pg.database, "insert into copilot.notifications (channel, created_at, event_type, idempotency_key, "
                             "status, transport) select channel, now(), event_type, idempotency_key, status, transport "
                             f"from copilot.notifications where dedupe_key = '{nk}'")
        refused = False
    except RuntimeError as e:
        refused = "uq_notify_idem" in str(e)
    check("a duplicate notification key inserted straight into PostgreSQL is refused by uq_notify_idem", refused)
    try:
        pg.psql(pg.database, "insert into decision.sharia_reviews (application_reference, round_no, stage_key, contract, "
                             "quorum, convened_by, pricing_id, pricing_accepted_by, structure_fingerprint) select "
                             "application_reference, round_no, stage_key, contract, quorum, 'g1.bypass', pricing_id, "
                             f"pricing_accepted_by, structure_fingerprint from decision.sharia_reviews where "
                             f"application_reference = '{sref}' and round_no = 1")
        refused = False
    except RuntimeError as e:
        refused = "ux_sharia_reviews_round" in str(e)
    check("[T] a duplicate (reference, round_no) inserted straight into PostgreSQL is refused by ux_sharia_reviews_round",
          refused)
    try:
        pg.psql(pg.database, "insert into decision.commodity_trade_steps (trade_id, application_reference, step, actor, "
                             "actor_type, recorded_at, once_key) select trade_id, application_reference, step, "
                             "'g1.bypass', actor_type, now(), once_key from decision.commodity_trade_steps where "
                             f"application_reference = '{sref}' and once_key is not null limit 1")
        refused = False
    except RuntimeError as e:
        refused = "ux_commodity_trade_steps_once" in str(e)
    check("[T2] a duplicate one-time step (once_key) inserted straight into PostgreSQL is refused by "
          "ux_commodity_trade_steps_once", refused)

    # ================================================================= 7. runtime twin rule
    section("7. the runtime twin rule: a one-line-only migration refuses to boot on the postgres profile")
    plant = tempfile.mkdtemp(prefix="helix-g1-plant-")
    os.makedirs(os.path.join(plant, "db", "migration"))
    with open(os.path.join(plant, "db", "migration", "V2.99__g1_planted_one_line_only.sql"), "w") as fh:
        fh.write("ALTER TABLE limit_nodes ADD COLUMN g1_planted varchar(10);\n")
    port_p = H.free_port()
    p = spawn(stack, "limit", port_p, env_over={"HELIX_DB_SCHEMA": "parity_probe"},
              jar_args=[f"-Dloader.path={plant}", "-cp", "{JAR}",
                        "org.springframework.boot.loader.launch.PropertiesLauncher"], log_name="limit-parity.log")
    try:
        rc = p.wait(timeout=180)
    except subprocess.TimeoutExpired:
        rc = None
    log = open(os.path.join(stack.log_dir, "limit-parity.log")).read()
    probe = pg.rows("select count(*) from pg_namespace where nspname = 'parity_probe'")[0][0]
    check("limit-service with a planted SQLite-only migration does not start (MIGRATION_PARITY names it) and "
          "nothing is migrated", rc not in (None, 0) and "MIGRATION_PARITY" in log
          and "V2.99__g1_planted_one_line_only has no PostgreSQL twin" in log and probe == "0",
          f"rc={rc} schema={probe} {log[-400:]}")
    shutil.rmtree(plant, ignore_errors=True)

    section("7b. the service logs")
    errs = []
    for f in os.listdir(stack.log_dir):
        if f.endswith(".log") and "parity" not in f:
            errs += [ln[:200] for ln in open(os.path.join(stack.log_dir, f), errors="replace")
                     if " ERROR " in ln and ("SQL" in ln or "PSQLException" in ln or "JDBC" in ln)]
    check("no SQL / driver error in any service log across the whole run", not errs, "; ".join(errs[:5]))
finally:
    stop_extra()
    if stack:
        stack.stop()
    if pg:
        pg.stop()

# ===================================================================== 8. SQLite unchanged
section("8. SQLite unchanged: the default, the refusal of an unknown store, the G1 migration over populated rows")
sq = H.Stack(["counterparty"], {}, "g1sqlite")
try:
    sq.start()
    st, db = call(sq.url("counterparty"), "GET", "/api/schema/database")
    par = (db or {}).get("migrationParity") or {}
    check("HELIX_DB unset: vendor SQLITE, pool 1, db/migration, the single-writer posture, twin lines in parity",
          st == 200 and db.get("vendor") == "SQLITE" and str(db.get("poolMaximum")) == "1"
          and db.get("flywayLocations") == "classpath:db/migration"
          and db.get("concurrencyGuards") == "SINGLE_WRITER_CONNECTION" and par.get("ok") is True, f"{st} {db}")
    st, h = call(sq.url("counterparty"), "GET", "/api/schema/health")
    check("SchemaSelfCheck OK on SQLite", st == 200 and h.get("status") == "OK", f"{st} {h}")
    live = sqlite3.connect(os.path.join(sq.data_dir, "counterparty.db"))
    a, b = ML.sqlite_schema(live), ML.sqlite_schema(ML.build_sqlite("counterparty"))
    check("the SQLite file Flyway built equals the SQLite line's end state the equivalence check compares with",
          a == b, f"{set(a) ^ set(b)}")
    st, ec = call(sq.url("counterparty"), "GET", "/api/schema/entity-columns")
    pg_ec = {(e["entity"], c["table"], c["column"]) for e in entity_cols.get("counterparty", []) for c in e["columns"]}
    sq_ec = {(e["entity"], c["table"], c["column"]) for e in (ec or []) for c in e["columns"]}
    check("entity by entity, the SQLite and PostgreSQL deployments map the same columns", st == 200 and pg_ec == sq_ec
          and len(sq_ec) > 0, f"{len(pg_ec ^ sq_ec)} differ")
finally:
    sq.stop()

bogus = H.Stack(["config"], {"HELIX_DB": "oracle"}, "g1bogus")
try:
    for s in bogus.services:
        bogus.ports[s] = H.free_port()
    bogus.dead = H.free_port()
    bogus._spawn("config")
    p = bogus.procs[0][1]
    try:
        rc = p.wait(timeout=120)
    except subprocess.TimeoutExpired:
        rc = None
    log = open(os.path.join(bogus.log_dir, "config.log")).read()
    check("HELIX_DB=oracle refuses to start, naming sqlite and postgres — never a silent SQLite fallback",
          rc not in (None, 0) and "HELIX_DB='oracle'" in log and "'postgres'" in log, f"rc={rc} {log[-300:]}")
finally:
    bogus.stop()

leg = H.Stack(["counterparty"], {}, "g1legacy")
try:
    dbp = os.path.join(leg.data_dir, "counterparty.db")
    con = sqlite3.connect(dbp)
    with open(os.path.join(ML.sqlite_dir("counterparty"), "V1__baseline_schema.sql")) as fh:
        con.executescript(fh.read())
    con.executemany("insert into ownership_assignments (id, counterparty_id, mode, status, to_rm, requested_at) "
                    "values (?, ?, 'CLAIM', 'PENDING', ?, 1700000000000)",
                    [(1, 7, "rm.a"), (2, 7, "rm.b"), (3, 8, "rm.c"), (4, 7, "rm.d")])
    con.executemany("insert into notifications (id, channel, created_at, event_type, idempotency_key, status, transport)"
                    " values (?, 'EMAIL', 1700000000000, 'E', ?, 'SENT', 'OUTBOX')",
                    [(1, "K1"), (2, "K1"), (3, "K2"), (4, "K1")])
    con.commit()
    con.close()
    leg.start()
    con = sqlite3.connect(dbp)
    own = con.execute("select id, status, decided_by from ownership_assignments order by id").fetchall()
    nts = con.execute("select id, idempotency_key from notifications order by id").fetchall()
    quar = con.execute("select table_name, row_id from g1_unique_quarantine order by table_name, row_id").fetchall()
    ver = con.execute("select version from flyway_schema_history where success = 1 order by installed_rank desc limit 1").fetchone()[0]
    check(f"a V1 database populated with duplicates upgrades to V{ver}: every row kept (4 transfers, 4 notifications)",
          len(own) == 4 and len(nts) == 4 and ver == ML.migrations(ML.sqlite_dir("counterparty"))[-1][0],
          f"{own} {nts} {ver}")
    check("only the SURPLUS rows moved: the earliest PENDING per counterparty stays PENDING, later ones SUPERSEDED by "
          "system.g1-migration; later duplicate keys suffixed '#G1DUP<id>'",
          own == [(1, "PENDING", None), (2, "SUPERSEDED", "system.g1-migration"), (3, "PENDING", None),
                  (4, "SUPERSEDED", "system.g1-migration")]
          and nts == [(1, "K1"), (2, "K1#G1DUP2"), (3, "K2"), (4, "K1#G1DUP4")], f"{own} {nts}")
    check("every rename is recorded in g1_unique_quarantine",
          quar == [("notifications", 2), ("notifications", 4), ("ownership_assignments", 2),
                   ("ownership_assignments", 4)], str(quar))
    try:
        con.execute("insert into ownership_assignments (counterparty_id, mode, status, to_rm, requested_at) "
                    "values (8, 'CLAIM', 'PENDING', 'rm.x', 1)")
        enforced = False
    except sqlite3.IntegrityError:
        enforced = True
    check("...and the index now holds on SQLite too (a second PENDING for counterparty 8 is refused)", enforced)
    con.close()
finally:
    leg.stop()

# ===================================================================== 9. HA / DR drills
section("9. HA / DR drills: streaming standby + failover with the multi-host URL, WAL archive + point-in-time restore")
primary = replica = restored = None
ha = None
try:
    primary = PG.PgCluster(label="g1ha-primary")
    primary.start()
    archive = primary.mkdir("archive")
    primary._append(os.path.join(primary.data, "postgresql.conf"),
                    f"\narchive_mode = on\narchive_command = 'test ! -f {archive}/%f && cp %p {archive}/%f'\n"
                    "archive_timeout = 60\nwal_keep_size = 256MB\nhot_standby = on\n")
    primary.run("pg_ctl", "-D", primary.data, "-w", "-t", "60", "-o", f"-p {primary.port} -k {primary.dir}",
                "restart", "-l", os.path.join(primary.dir, "postgres.log"))
    primary.psql(primary.database, "create schema drill; create table drill.marks (id int primary key, label text, "
                                   "at timestamptz default clock_timestamp())")
    base = primary.mkdir("base")
    primary.basebackup_from(primary, os.path.join(base, "data"))
    replica = PG.PgCluster.clone_of(primary, "g1ha-replica", standby=True, extra_conf="hot_standby = on\n")
    PG.wait_until(lambda: primary.rows("select state from pg_stat_replication") == [["streaming"]], timeout=60)
    check(f"a hot standby (127.0.0.1:{replica.port}) streams from the primary (127.0.0.1:{primary.port})",
          primary.rows("select state from pg_stat_replication") == [["streaming"]]
          and replica.rows("select pg_is_in_recovery()") == [["t"]])
    # point in time: A before T, B after
    primary.psql(primary.database, "insert into drill.marks (id, label) values (1, 'A: before the target')")
    time.sleep(1.2)
    target = primary.rows("select clock_timestamp()::text")[0][0]
    time.sleep(1.2)
    primary.psql(primary.database, "insert into drill.marks (id, label) values (2, 'B: after the target')")
    primary.rows("select pg_switch_wal()")
    PG.wait_until(lambda: primary.rows("select coalesce(last_archived_wal, '') from pg_stat_archiver")[0][0] != ""
                  and primary.rows("select failed_count from pg_stat_archiver")[0][0] == "0", timeout=60)
    archived = primary.rows("select archived_count, failed_count from pg_stat_archiver")[0]
    check(f"WAL is archived continuously (archive_timeout 60 s; {archived[0]} segments, {archived[1]} failures)",
          int(archived[0]) >= 1 and archived[1] == "0", str(archived))
    # the stack's write path on the HA pair: config-service with the MULTI-HOST URL
    ha = H.Stack(["config"], {"HELIX_DB": "postgres", "HELIX_DB_USER": primary.user,
                              "HELIX_DB_URL": f"jdbc:postgresql://127.0.0.1:{primary.port},127.0.0.1:{replica.port}/"
                                              f"{primary.database}?targetServerType=primary"}, "g1ha")
    # TWO config-service instances boot AT ONCE on the empty schema: Flyway and every seeder race unless the startup
    # runners are serialised across instances (StartupSerialiser) — the second must find everything seeded.
    ha.ports["config"] = H.free_port()
    ha.dead = H.free_port()
    ha._spawn("config")
    twin_port = H.free_port()
    twin_env = ha._env("config")
    twin_env["SERVER_PORT"] = str(twin_port)
    twin = subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar",
                             os.path.join(ROOT, "config-service", "target", "config-service.jar")], env=twin_env,
                            stdout=open(os.path.join(ha.log_dir, "config-twin.log"), "w"), stderr=subprocess.STDOUT,
                            cwd=ROOT)
    ha.procs.append(("config-twin", twin))
    both = H.wait_health(ha.ports["config"], timeout=240) and H.wait_health(twin_port, timeout=240)

    def started(f):
        try:
            # SchemaSelfCheck reports on ApplicationReadyEvent, after every startup runner (seeder) has finished.
            return "schema self-check [config-service]" in open(os.path.join(ha.log_dir, f), errors="replace").read()
        except OSError:
            return False
    # /actuator/health is UP (and "Started" is logged) BEFORE the startup runners run; the seeding is over once
    # each instance's ready-time schema self-check has reported.
    both = both and PG.wait_until(lambda: started("config.log") and started("config-twin.log"), timeout=300)
    dup = primary.rows("select 'rule_packs', code, version::text from config.rule_packs group by code, version "
                       "having count(*) > 1 union all select 'master_records', master_type || '/' || record_key || '/' "
                       "|| coalesce(jurisdiction, '-'), version::text from config.master_records group by master_type, "
                       "record_key, jurisdiction, version having count(*) > 1")
    counts = primary.rows("select (select count(*) from config.rule_packs), (select count(*) from "
                          "config.master_records), (select count(*) from config.app_users)")[0]
    check(f"two config-service instances booted at once on an empty schema: both UP, seeded ONCE "
          f"({counts[0]} rule packs, {counts[1]} masters, {counts[2]} users = a single boot's {seed_counts}), no "
          "duplicate version", both and not dup and counts == seed_counts, f"both={both} dup={dup[:5]} {counts}")

    def submit(tag):
        return call(ha.url("config"), "POST", "/api/masters/CODE_VALUE", {
            "recordKey": f"G1_HA_{SUF}_{tag}", "payload": {"domain": f"G1_HA_{tag}", "label": tag,
                                                          "values": [{"code": "X", "label": "x", "sortOrder": 1}]}},
            actor="master.maker", timeout=30)

    st, before = submit("BEFORE")
    PG.wait_until(lambda: replica.rows("select count(*) from config.master_records where record_key = "
                                       f"'G1_HA_{SUF}_BEFORE'") == [["1"]], timeout=30)
    check("config-service writes through the multi-host URL to the primary, and the write reaches the standby",
          st == 200 and replica.rows("select count(*) from config.master_records where record_key = "
                                     f"'G1_HA_{SUF}_BEFORE'") == [["1"]], f"{st} {msg(before)}")
    t0 = time.time()
    primary.crash()
    replica.promote()
    ok_after = None
    while time.time() - t0 < 120:
        st, after = submit("AFTER")
        if st == 200:
            ok_after = time.time() - t0
            break
        time.sleep(1)
    check(f"FAILOVER DRILL: the primary crashes, the standby is promoted, and the same service writes again with no "
          f"restart and no config change after {ok_after and round(ok_after, 1)} s (RTO target 4 h)",
          ok_after is not None and replica.rows("select pg_is_in_recovery()") == [["f"]])
    st, hist = call(ha.url("config"), "GET", f"/api/masters/history/CODE_VALUE/G1_HA_{SUF}_BEFORE")
    rows = replica.rows("select record_key from config.master_records where record_key like "
                        f"'G1_HA_{SUF}_%' order by record_key")
    check("no committed, replicated write was lost across the failover (RPO 0 for it): BEFORE and AFTER both on the "
          "new primary", rows == [[f"G1_HA_{SUF}_AFTER"], [f"G1_HA_{SUF}_BEFORE"]], str(rows))
    ha.stop()
    ha = None
    # point-in-time restore from the base backup + the archive, to the target between A and B
    restored = PG.PgCluster(label="g1ha-restore", database=primary.database, user=primary.user)
    restored.dir = primary.dir   # the base backup and the archive live there; the restore gets its own data dir
    rdata = os.path.join(primary.dir, "restore")
    subprocess.run((["runuser", "-u", primary.run_as, "--"] if primary.run_as else []) +
                   ["cp", "-a", os.path.join(base, "data"), rdata], check=True)
    rconf = (f"\nrestore_command = 'cp {archive}/%f %p'\nrecovery_target_time = '{target}'\n"
             "recovery_target_action = 'promote'\narchive_mode = off\n")
    primary._append(os.path.join(rdata, "postgresql.conf"), rconf)
    primary._append(os.path.join(rdata, "recovery.signal"), "")
    rport = PG.free_port()
    primary.run("pg_ctl", "-D", rdata, "-l", os.path.join(primary.dir, "restore.log"), "-w", "-t", "120",
                "-o", f"-p {rport} -k {primary.dir}", "start")
    restored.port = rport
    PG.wait_until(lambda: restored.rows("select pg_is_in_recovery()") == [["f"]], timeout=90)
    marks = restored.rows("select id, label from drill.marks order by id")
    check(f"POINT-IN-TIME RESTORE: base backup + archived WAL replayed to {target} holds A and not B",
          marks == [["1", "A: before the target"]], str(marks))
    primary.run("pg_ctl", "-D", rdata, "-m", "fast", "-w", "stop", check=False)
except Exception as e:  # noqa: BLE001 — a drill that cannot run is a FAIL with its reason, never a silent skip
    check("HA / DR drills ran", False, f"{type(e).__name__}: {e}")
finally:
    if ha:
        ha.stop()
    for c in (replica, primary):
        if c:
            c.stop()

print(f"\nRESULT: {R.passed} passed, {R.failed} failed")
sys.exit(1 if R.failed else 0)
