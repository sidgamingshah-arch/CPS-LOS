#!/usr/bin/env python3
"""
Flyway migration-safety harness (standalone — NOT registered in run_regression.py).

Proves the failure class that shipped in R7 is now structurally impossible.

BEFORE: `ddl-auto=update` was the only migration path. SQLite REFUSES
"ALTER TABLE ... ADD COLUMN <x> NOT NULL" with no default on a table that already holds
rows; Hibernate logged that refusal at WARN and STARTED ANYWAY, so the service reported
healthy and then 500'd on every read/write touching the missing column.

AFTER: Flyway owns the schema and a failed migration ABORTS STARTUP. This harness asserts
that directly, by running one real service against a populated database with injected
migrations supplied through an extra `filesystem:` location (so nothing is rebuilt and no
migration is ever committed):

  1. baseline consistency — every service DB has history, V1 applied or baselined, none failed
  2. a GOOD migration (NOT NULL *with* a default) applies over live rows and backfills them
  3. a BAD migration (NOT NULL, no default) makes the service FAIL TO START, loudly
  4. after the bad migration is withdrawn, the service recovers

Run standalone, after scripts/run-all.sh has produced a populated ./data:
    python3 scripts/e2e_flyway_migration.py

PROBE MODE (above, no arguments) owns the stack lifecycle: it binds portfolio-service's fixed port
and calls scripts/stop-all.sh. Never run it beside a shared stack.

--service / --version MODE proves ONE REAL, shipped migration over a POPULATED copy instead, on a
PRIVATE service (OS-assigned free port, every upstream pointed at a dead port, no stop-all):

    python3 scripts/e2e_flyway_migration.py --service decision-service --version 99.7.40 \
            --base /path/to/a/populated/pre-migration/data-dir      [--keep]

It boots the jar at spring.flyway.target = the version's predecessor (plus a control restart), then
at the version, then at the head, and prints rows before / after, the id set, column identity of
every pre-existing column of every row, the added columns' state on the legacy rows, an UPDATE's
derived changes, index survival, the schema self-check, and a per-version API profile. A base whose
head already includes the version is refused: build a pre-migration copy from an older data dir.
"""
import glob, json, os, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVC, PORT = "portfolio-service", 8086
DB = "portfolio.db"
TABLE = "drawing_power_assessments"
SCRATCH = "/tmp/helix-flyway-probe"
MIGDIR = f"{SCRATCH}/migrations"
DATADIR = f"{SCRATCH}/data"
PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"  PASS  {name}")
    else:
        FAIL += 1; print(f"  FAIL  {name}  {detail}")


def note(msg):
    print(f"  NOTE  {msg}")


def fatal(msg):
    print(f"\n  FATAL {msg}")
    print(f"\n== Flyway migration safety: {PASS} passed, {FAIL + 1} failed ==")
    sys.exit(1)


def health(timeout):
    """True once the service answers; False if it never does inside `timeout`."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://localhost:{PORT}/actuator/health", timeout=3) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1.5)
    return False


def stop():
    subprocess.run(["bash", f"{ROOT}/scripts/stop-all.sh"],
                   capture_output=True, cwd=ROOT, timeout=180)
    # stop-all is a blanket kill; give the port time to release.
    for _ in range(20):
        try:
            with urllib.request.urlopen(f"http://localhost:{PORT}/actuator/health", timeout=1):
                time.sleep(1)
        except Exception:
            return
    return


def start(label, wait=90):
    """Start ONLY this service, with the scratch migration dir appended to Flyway's locations."""
    env = dict(os.environ)
    env["SERVER_PORT"] = str(PORT)
    env["HELIX_DATA_DIR"] = DATADIR
    env["SPRING_FLYWAY_LOCATIONS"] = f"classpath:db/migration,filesystem:{MIGDIR}"
    log = open(f"{SCRATCH}/{label}.log", "w")
    p = subprocess.Popen(["java", "-jar", f"{ROOT}/{SVC}/target/{SVC}.jar"],
                         stdout=log, stderr=subprocess.STDOUT, cwd=ROOT, env=env)
    up = health(wait)
    return p, up


def hist(db_path):
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return c.execute("select version, description, type, success "
                         "from flyway_schema_history order by installed_rank").fetchall()
    finally:
        c.close()


def cols(db_path, table):
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {r[1]: {"notnull": r[3], "dflt": r[4]} for r in
                c.execute(f"PRAGMA table_info({table})")}
    finally:
        c.close()


# ======================================================================================================
# --service / --version mode: ONE REAL migration over a POPULATED copy, on a PRIVATE service.
#
# The probe mode below proves the ADD COLUMN contract with injected V900/V901 probes. It does not prove
# that a migration the platform actually SHIPS is safe over the rows a deployment already holds — and a
# fresh-stack regression cannot, because it applies every migration to empty tables. This mode does:
#
#   python3 scripts/e2e_flyway_migration.py --service decision-service --version 99.7.40 \
#           [--base /path/to/populated/data-dir]        # default: HELIX_FLYWAY_BASE_DATA_DIR, then
#                                                       # HELIX_DATA_DIR, then ./data — only ever READ
#
#   0. the built jar carries the migration under test byte-identical to the source tree, and the same
#      migration SET (a stale jar would prove a migration that is not the one under review)
#   1. the base copy is POPULATED and PRE-migration: its head sorts below the version, and every
#      version it has applied exists in the source tree; the migration is parsed into the tables and
#      columns it touches (ALTER TABLE .. ADD COLUMN, UPDATE .. SET, CREATE TABLE / INDEX — anything
#      else, a rebuild included, is refused and pointed at scripts/e2e_rebuild_migration.py). The
#      "touched table is POPULATED" check is for the ALTER / UPDATE targets; a CREATE-only migration
#      touches no existing table, so it instead proves the database it lands on is populated, its new
#      table(s) do not exist yet at the floor, they come back EMPTY with their indexes, and EVERY
#      pre-existing table (columns, shape, every row, its indexes) is byte-identical across it
#   2. phase 1 boots the jar with spring.flyway.target = the version's PREDECESSOR (so the schema sits
#      exactly on the floor the migration starts from); a CONTROL boot at the same target follows, so
#      whatever a plain restart writes is measured rather than blamed on the migration
#   3. phase 2 boots with spring.flyway.target = the version: exactly that migration applies
#   4. evidence per touched table — rows before / after, the id set, every PRE-EXISTING column of every
#      pre-existing row byte-identical (value AND storage type) with its id, the added columns' shape and
#      their NULL / default state on the legacy rows, an UPDATE's derived changes counted per value; and
#      for the whole database — no row lost anywhere, no index lost, every untouched table unchanged
#   5. phase 3 boots the FULL jar (head): every migration applied, the schema self-check probes every
#      mapped entity over the migrated rows (ok = true), and a per-version PROFILE reads the legacy rows
#      back through the live API where the version has one
#
# The private service binds an OS-assigned free port and points every upstream it names in its
# application.yml (*_URL) at a port nobody listens on, so it never touches a running stack, and nothing
# here ever calls stop-all.sh. Scratch lives under a fresh temp dir; the base dir is never written.
# ======================================================================================================
import argparse as _argparse
import hashlib as _hashlib
import re as _re
import socket as _socket
import tempfile as _tempfile
import zipfile as _zipfile


def _vt(v):
    return tuple(int(x) for x in str(v).split("."))


def _free_port():
    with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _split_sql(sql):
    """Statements of a migration, comments removed, quote-aware (a ';' or '--' inside a literal stays)."""
    out, buf, i, n, q = [], [], 0, len(sql), None
    while i < n:
        ch = sql[i]
        if q:
            buf.append(ch)
            if ch == q:
                if i + 1 < n and sql[i + 1] == q:
                    buf.append(sql[i + 1]); i += 1
                else:
                    q = None
        elif ch in "'\"":
            q = ch; buf.append(ch)
        elif sql.startswith("--", i):
            j = sql.find("\n", i); i = n if j < 0 else j; continue
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2); i = n if j < 0 else j + 2; continue
        elif ch == ";":
            s = "".join(buf).strip()
            if s:
                out.append(s)
            buf = []
        else:
            buf.append(ch)
        i += 1
    s = "".join(buf).strip()
    if s:
        out.append(s)
    return out


def _set_columns(set_clause):
    """Target columns of an UPDATE's SET list (top level only: subqueries / CASE stay intact)."""
    depth, q, cur, parts = 0, None, [], []
    i, n = 0, len(set_clause)
    while i < n:
        ch = set_clause[i]
        if q:
            cur.append(ch)
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch; cur.append(ch)
        elif ch == "(":
            depth += 1; cur.append(ch)
        elif ch == ")":
            depth -= 1; cur.append(ch)
        elif depth == 0 and ch == ",":
            parts.append("".join(cur)); cur = []
        elif depth == 0 and _re.match(r"\bWHERE\b", set_clause[i:], _re.I) and (i == 0 or not set_clause[i - 1].isalnum()):
            break
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    cols = []
    for p in parts:
        m = _re.match(r'\s*"?(\w+)"?\s*=', p)
        if m:
            cols.append(m.group(1))
    return cols


def _classify(statements):
    """{added: {table: [(col, ddl)]}, updated: {table: {cols}}, created: [tables], indexes: [names]}."""
    plan = {"added": {}, "updated": {}, "created": [], "indexes": [], "unsupported": []}
    for st in statements:
        one = " ".join(st.split())
        m = _re.match(r'ALTER\s+TABLE\s+"?(\w+)"?\s+ADD\s+(?:COLUMN\s+)?"?(\w+)"?\s*(.*)$', one, _re.I)
        if m:
            plan["added"].setdefault(m.group(1), []).append((m.group(2), m.group(3).strip()))
            continue
        m = _re.match(r'UPDATE\s+"?(\w+)"?\s+SET\s+(.*)$', one, _re.I)
        if m:
            plan["updated"].setdefault(m.group(1), set()).update(_set_columns(m.group(2)))
            continue
        m = _re.match(r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)"?', one, _re.I)
        if m:
            plan["created"].append(m.group(1)); continue
        m = _re.match(r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?"?(\w+)"?', one, _re.I)
        if m:
            plan["indexes"].append(m.group(1)); continue
        plan["unsupported"].append(one[:160])
    return plan


def _snapshot(db):
    """Every table: columns (+ shape), rows keyed by rowid with typed values, a digest; every index."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        snap = {"tables": {}, "indexes": {}}
        for (t,) in c.execute("select name from sqlite_master where type='table' "
                              "and name not like 'sqlite_%' order by name").fetchall():
            info = c.execute(f'PRAGMA table_info("{t}")').fetchall()
            cols = [r[1] for r in info]
            try:
                raw = c.execute(f'select rowid, * from "{t}" order by rowid').fetchall()
                rows = {r[0]: tuple((type(v).__name__, v) for v in r[1:]) for r in raw}
            except sqlite3.OperationalError:       # WITHOUT ROWID: key by position
                raw = c.execute(f'select * from "{t}"').fetchall()
                rows = {i: tuple((type(v).__name__, v) for v in r) for i, r in enumerate(raw)}
            snap["tables"][t] = {
                "cols": cols,
                "shape": {r[1]: {"type": r[2], "notnull": r[3], "dflt": r[4], "pk": r[5]} for r in info},
                "rows": rows,
                "digest": _hashlib.sha256(repr(sorted(rows.items())).encode()).hexdigest(),
            }
        for name, tbl, sql in c.execute("select name, tbl_name, sql from sqlite_master where type='index'"):
            snap["indexes"][name] = (tbl, sql)
        return snap
    finally:
        c.close()


def _project(row, cols_from, cols_to):
    """`row` (typed tuple over cols_from) re-expressed over cols_to, by NAME (never by position)."""
    pos = {c: i for i, c in enumerate(cols_from)}
    return tuple(row[pos[c]] for c in cols_to)


def _digest(rows, cols_from, cols_to):
    h = _hashlib.sha256()
    for rid in sorted(rows):
        h.update(repr((rid, _project(rows[rid], cols_from, cols_to))).encode())
    return h.hexdigest()


def _diff_tables(a, b):
    """{table: (added_ids, removed_ids, changed_ids)} over columns common to both snapshots."""
    out = {}
    for t, ta in a["tables"].items():
        tb = b["tables"].get(t)
        if tb is None:
            out[t] = (set(), set(ta["rows"]), set()); continue
        common = [c for c in ta["cols"] if c in tb["cols"]]
        added = set(tb["rows"]) - set(ta["rows"])
        removed = set(ta["rows"]) - set(tb["rows"])
        changed = {rid for rid in set(ta["rows"]) & set(tb["rows"])
                   if _project(ta["rows"][rid], ta["cols"], common) != _project(tb["rows"][rid], tb["cols"], common)}
        if added or removed or changed:
            out[t] = (added, removed, changed)
    return out


def _upstream_vars(yml_text):
    return sorted(set(_re.findall(r"\$\{([A-Z0-9_]+_URL):", yml_text)))


def _vhist(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [(r[0], r[1], r[2]) for r in c.execute(
            "select version, type, success from flyway_schema_history order by installed_rank")]
    finally:
        c.close()


def _ids(s, limit=12):
    s = sorted(s)
    return str(s) if len(s) <= limit else f"{s[:limit]} … ({len(s)} ids)"


# ---- per-version profiles: what the LIVE API must say about the legacy rows (phase 3, full head) ----
def _p_get(port, path):
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", headers={"X-Actor": "auditor.user"}), timeout=30) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]
    except Exception as e:
        return 0, str(e)


def _legacy(before, table, col):
    t = before["tables"][table]
    return [(rid, dict(zip(t["cols"], (v for _, v in row)))) for rid, row in sorted(t["rows"].items())]


def _profile_docver_authorship(port, before, dbfile):
    legacy = _legacy(before, "document_versions", None)
    chains = sorted({r["chain_ref"] for _, r in legacy})
    ids = {r["id"] for _, r in legacy}
    seen, flags, caps, intact = 0, [], [], []
    for ch in chains:
        st, vs = _p_get(port, f"/api/doc-versions/chains/{urllib.parse.quote(ch, safe='')}/versions")
        check(f"[profile] GET the legacy chain {ch} reads 200", st == 200 and isinstance(vs, list), f"{st} {str(vs)[:200]}")
        for v in (vs or []) if isinstance(vs, list) else []:
            if v.get("id") in ids:
                seen += 1
                flags.append(v.get("modelDrafted", "<absent>"))
                caps.append(v.get("draftedByCapability", "<absent>"))
        if chains and ch == chains[0] and isinstance(vs, list) and vs:
            st1, one = _p_get(port, f"/api/doc-versions/chains/{urllib.parse.quote(ch, safe='')}/versions/{vs[0]['version']}")
            intact.append((st1, (one or {}).get("bytesIntact") if isinstance(one, dict) else None,
                           ((one or {}).get("version") or {}).get("modelDrafted", "<absent>") if isinstance(one, dict) else None))
    check("[profile] every legacy version is served through the API", seen == len(ids), f"{seen} of {len(ids)}")
    check("[profile] every legacy version reads modelDrafted = null (no record → PROVENANCE NOT STATED, never false)",
          flags and all(f is None for f in flags), str(flags))
    check("[profile] every legacy version reads draftedByCapability = null", caps and all(c is None for c in caps), str(caps))
    check("[profile] a legacy version's own read carries the null flag and its DMS bytes still verify",
          intact and intact[0][0] == 200 and intact[0][2] is None and intact[0][1] is True, str(intact))
    note("the screen half: ProvenanceBadge(modelDrafted=null) renders 'PROVENANCE NOT STATED' "
         "(frontend/src/ui.tsx), pinned on DocVersions by scripts/case_nav_needles/d7.json")


def _profile_amendment_fx(port, before, dbfile):
    legacy = _legacy(before, "facility_amendments", None)
    refs = sorted({r["application_reference"] for _, r in legacy})
    ids = {r["id"] for _, r in legacy}
    got = []
    for ref in refs:
        st, xs = _p_get(port, f"/api/amendments/{urllib.parse.quote(ref, safe='')}")
        check(f"[profile] GET /api/amendments/{ref} reads 200", st == 200 and isinstance(xs, list), f"{st} {str(xs)[:200]}")
        got += [x.get("fxSnapshot", "<absent>") for x in (xs if isinstance(xs, list) else []) if x.get("id") in ids]
    check("[profile] every legacy amendment is served and reads fxSnapshot = null (not pinned, not invented)",
          len(got) == len(ids) and all(g is None for g in got), f"{len(got)} of {len(ids)}: {got[:8]}")


def _profile_covenant_stamp(port, before, dbfile):
    legacy = _legacy(before, "covenants", None)
    refs = sorted({r["application_reference"] for _, r in legacy})[:8]
    ids = {r["id"] for _, r in legacy}
    got = []
    for ref in refs:
        st, xs = _p_get(port, f"/api/decisions/{urllib.parse.quote(ref, safe='')}/covenants")
        check(f"[profile] GET /api/decisions/{ref}/covenants reads 200", st == 200 and isinstance(xs, list), f"{st} {str(xs)[:200]}")
        got += [(x.get("updatedAt", "<absent>"), x.get("updatedBy", "<absent>"))
                for x in (xs if isinstance(xs, list) else []) if x.get("id") in ids]
    check(f"[profile] the legacy covenants of {len(refs)} deal(s) read updatedAt / updatedBy = null",
          got and all(a is None and b is None for a, b in got), f"{len(got)}: {got[:6]}")


def _profile_routing_evidence(port, before, dbfile):
    legacy = _legacy(before, "credit_decisions", None)
    refs = sorted({r["application_reference"] for _, r in legacy})[:8]
    ids = {r["id"] for _, r in legacy}
    keys = ("routedExposure", "routingBasis", "doaPackCode", "doaPackVersion", "ruleApplied", "decisionMode")
    got = []
    for ref in refs:
        st, xs = _p_get(port, f"/api/decisions/{urllib.parse.quote(ref, safe='')}/history")
        check(f"[profile] GET /api/decisions/{ref}/history reads 200", st == 200 and isinstance(xs, list), f"{st} {str(xs)[:200]}")
        got += [{k: x.get(k, "<absent>") for k in keys} for x in (xs if isinstance(xs, list) else []) if x.get("id") in ids]
    check(f"[profile] the legacy decisions of {len(refs)} deal(s) read every routing-evidence field null "
          "(shown LEGACY_SINGLE_SIGNATORY, never a back-dated route)",
          got and all(all(v is None for v in g.values()) for g in got), f"{len(got)}: {got[:3]}")


def _profile_cpt_backfill(port, before, dbfile):
    c = sqlite3.connect(f"file:{dbfile}?mode=ro", uri=True)
    try:
        now = {r[0]: (r[1], r[2], r[3]) for r in c.execute(
            "select id, counterparty_reference, version, generated_by from client_planning_templates")}
        anx = c.execute("select annexure_ref from annexures order by id limit 3").fetchall()
    finally:
        c.close()
    allowed = {"ai:cpt-generator", "engine:cpt-generator", "unstated:cpt-generator"}
    check("[profile] every CPT row's generated_by is one of ai / engine / unstated after the backfill",
          now and all(g in allowed for _, _, g in now.values()), str(sorted({g for *_, g in now.values()})))
    ok = True
    for cp in sorted({cp for cp, _, _ in now.values()}):
        st, vs = _p_get(port, f"/api/cpt/{urllib.parse.quote(cp, safe='')}/versions")
        want = sorted((v, g) for c2, v, g in now.values() if c2 == cp)
        have = sorted((x.get("version"), x.get("generatedBy")) for x in (vs if isinstance(vs, list) else []))
        if st != 200 or have != want:
            ok = False
            note(f"{cp}: {st} api={have} db={want}")
    check("[profile] the API serves exactly the backfilled generatedBy of every CPT version", ok, "")
    for (ref,) in anx:
        st, a = _p_get(port, f"/api/annexures/{urllib.parse.quote(ref, safe='')}")
        check(f"[profile] legacy annexure {ref} reads with no section provenance (not invented)",
              st == 200 and isinstance(a, dict) and not (a.get("sectionProvenance") or {}), f"{st} {str(a)[:160]}")


def _profile_prior_disposers(port, before, dbfile):
    # model_answers carries instance_id; the deal is on its model_instances row.
    inst = {r["id"]: r["application_reference"] for _, r in _legacy(before, "model_instances", None)}
    legacy = _legacy(before, "model_answers", None)
    refs = sorted({inst.get(r["instance_id"]) for _, r in legacy} - {None})[:3]
    check("[profile] every legacy model answer belongs to a model instance of a deal",
          all(r["instance_id"] in inst for _, r in legacy), "")
    note("prior_disposers is read by the disposer != confirmer SoD check only; no read endpoint "
         "publishes it, so the entity read over the migrated rows (schema self-check above) is the API-level proof")
    for ref in refs:
        st, _mv = _p_get(port, f"/api/risk/{urllib.parse.quote(ref, safe='')}/model")
        note(f"GET /api/risk/{ref}/model -> {st} (it resolves the scorecard through config-service, "
             f"which is deliberately DEAD here; recorded, not asserted)")


PROFILES = {
    ("decision-service", "99.7.47"): _profile_docver_authorship,
    ("decision-service", "99.7.40"): _profile_amendment_fx,
    ("decision-service", "99.6.7"): _profile_covenant_stamp,
    ("decision-service", "99.1"): _profile_routing_evidence,
    ("decision-service", "99.5"): _profile_cpt_backfill,
    ("risk-service", "109.16"): _profile_prior_disposers,
}


def version_mode(svc, version, base_dir, keep=False):
    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    migdir = f"{ROOT}/{svc}/src/main/resources/db/migration"
    jar = f"{ROOT}/{svc}/target/{svc}.jar"
    yml_path = f"{ROOT}/{svc}/src/main/resources/application.yml"
    print(f"== Migration over POPULATED rows: {svc} V{version} ==")
    try:
        rev = subprocess.run(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except Exception:
        rev = "?"
    note(f"started {started}; tree {rev}; base (read-only) = {base_dir}")
    if not os.path.isdir(migdir) or not os.path.exists(yml_path):
        fatal(f"{svc} has no db/migration or application.yml under {ROOT}")
    yml = open(yml_path, encoding="utf-8").read()
    m = _re.search(r"jdbc:sqlite:\$\{HELIX_DATA_DIR:[^}]*\}/([A-Za-z0-9_\-]+\.db)", yml)
    if not m:
        fatal(f"cannot find the SQLite file name in {yml_path}")
    dbname = m.group(1)
    files = {}
    for f in os.listdir(migdir):
        mm = _re.match(r"V([0-9][0-9.]*)__.+\.sql$", f)
        if mm:
            files[mm.group(1)] = f
    ordered = sorted(files, key=_vt)
    if version not in files:
        fatal(f"no V{version}__*.sql in {migdir} (have: {ordered[-6:]})")
    i = ordered.index(version)
    if i == 0:
        fatal("V1 is the baseline; this mode tests a migration ABOVE a floor")
    pred, head = ordered[i - 1], ordered[-1]
    sql_name = files[version]
    sql_src = open(f"{migdir}/{sql_name}", "rb").read()

    print("\n== V0. The jar under test carries THIS migration (no stale build) ==")
    if not os.path.exists(jar):
        fatal(f"{jar} not built — mvn -q -pl {svc} -am package -DskipTests "
              f"(in this container add -Dmaven.compiler.release=21; never commit it)")
    with _zipfile.ZipFile(jar) as z:
        names = z.namelist()
        jar_migs = sorted(n.rsplit("/", 1)[1] for n in names
                          if n.startswith("BOOT-INF/classes/db/migration/") and n.endswith(".sql"))
        try:
            in_jar = z.read(f"BOOT-INF/classes/db/migration/{sql_name}")
        except KeyError:
            in_jar = None
    check(f"{svc}.jar carries {sql_name} byte-identical to the source tree", in_jar == sql_src,
          "absent" if in_jar is None else "bytes differ — rebuild the jar")
    check(f"{svc}.jar carries exactly the source tree's {len(files)} migration(s)",
          set(jar_migs) == set(files.values()), f"jar-only={sorted(set(jar_migs) - set(files.values()))} "
          f"source-only={sorted(set(files.values()) - set(jar_migs))}")
    note(f"V{version} = {sql_name}; predecessor V{pred}; head V{head}; sha256 {_hashlib.sha256(sql_src).hexdigest()[:16]}; "
         f"jar built {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(os.path.getmtime(jar)))}")

    print("\n== V1. The base copy is POPULATED and PRE-migration ==")
    base_db = os.path.join(base_dir, dbname)
    if not os.path.exists(base_db):
        fatal(f"no {dbname} in {base_dir}")
    bh = _vhist(base_db)
    applied = [v for v, _, s in bh if s == 1 and v and v[0].isdigit()]
    bhead = max(applied, key=_vt) if applied else None
    note(f"base {dbname}: Flyway head V{bhead}, {len(applied)} applied, {sum(1 for *_, s in bh if s != 1)} failed")
    if bhead is None:
        fatal("the base database has no successful Flyway history")
    if _vt(bhead) >= _vt(version):
        fatal(f"V{version} is ALREADY applied (base head V{bhead}) — pick a base data dir whose {svc} head "
              f"predates it; booting an older dir builds one")
    stray = [v for v in applied if v not in files and v != "1"]
    if stray:
        fatal(f"the base has applied version(s) the source tree does not carry: {stray}")
    check("no failed migration in the base history", all(s == 1 for *_, s in bh), str([h for h in bh if h[2] != 1]))
    plan = _classify(_split_sql(sql_src.decode("utf-8")))
    if plan["unsupported"]:
        fatal("statement(s) this ADD COLUMN / UPDATE mode does not cover — a table REBUILD is "
              f"scripts/e2e_rebuild_migration.py's shape: {plan['unsupported']}")
    touched = sorted(set(plan["added"]) | set(plan["updated"]))
    note(f"V{version} touches: added={ {t: [c for c, _ in cs] for t, cs in plan['added'].items()} } "
         f"updated={ {t: sorted(cs) for t, cs in plan['updated'].items()} } created={plan['created']} "
         f"indexes={plan['indexes']}")

    scratch = _tempfile.mkdtemp(prefix=f"helix-mig-{svc}-{version}-")
    datadir = f"{scratch}/data"
    os.makedirs(datadir)
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(base_db + suffix):
            shutil.copy2(base_db + suffix, os.path.join(datadir, dbname + suffix))
    # The governed DMS keeps its bytes under ${HELIX_DATA_DIR}/documents: a stored_document row whose
    # bytes are not copied would read as "missing" and blame the migration for a copy artefact.
    if os.path.isdir(os.path.join(base_dir, "documents")):
        shutil.copytree(os.path.join(base_dir, "documents"), os.path.join(datadir, "documents"))
    db = os.path.join(datadir, dbname)
    port, dead = _free_port(), _free_port()
    ups = _upstream_vars(yml)
    note(f"scratch {scratch}; private port {port}; every upstream ({', '.join(ups)}) -> 127.0.0.1:{dead} (dead)")

    def boot(label, target):
        env = dict(os.environ)
        env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": datadir, "HELIX_LLM_PROVIDER": "none",
                    **{k: f"http://127.0.0.1:{dead}" for k in ups}})
        args = ["java", "-Xmx384m", "-XX:+UseSerialGC", "-jar", jar] + (
            [f"--spring.flyway.target={target}"] if target else [])
        logp = f"{scratch}/{label}.log"
        lf = open(logp, "w")
        p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, cwd=scratch, env=env)
        up, deadline = False, time.time() + 240
        while time.time() < deadline and p.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/actuator/health", timeout=3) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1.5)
        return p, lf, logp, up

    def halt(p, lf):
        p.terminate()
        try:
            p.wait(timeout=60)
        except Exception:
            p.kill()
        lf.close()

    def schema_health():
        st, body = _p_get(port, "/api/schema/health")
        return body if st == 200 and isinstance(body, dict) else {"ok": None, "raw": f"{st} {body}"}

    try:
        before_base = _snapshot(db)
        for t in touched:
            if t not in before_base["tables"]:
                fatal(f"V{version} touches {t}, which the base does not have")
        populated = {t: len(before_base["tables"][t]["rows"]) for t in touched}
        create_only = not touched and bool(plan["created"])
        note(f"rows in the touched table(s) at the base: {populated}")
        if touched and not all(populated.values()):
            fatal(f"a touched table is EMPTY in the base copy — the failure class needs live rows: {populated}")
        if create_only:
            # A CREATE-only migration alters / updates no existing table, so there is no touched table to be
            # populated. What it must prove over live rows instead: the database it lands on IS populated, the
            # new table(s) do not exist yet, and (V4) every pre-existing table is byte-identical across it.
            live = {t: len(v["rows"]) for t, v in before_base["tables"].items()
                    if t != "flyway_schema_history" and v["rows"]}
            pre_existing = sorted(t for t in plan["created"] if t in before_base["tables"])
            note(f"V{version} is CREATE-only ({plan['created']}): {len(live)} pre-existing table(s) hold "
                 f"{sum(live.values())} row(s) at the base")
            check("CREATE-only: the migration alters / updates NO existing table (nothing to be POPULATED), the "
                  "database it lands on is populated, and none of its new table(s) exists at the base",
                  bool(live) and not pre_existing, f"populated tables {len(live)}; already present {pre_existing}")
        else:
            check("every table the migration touches (ALTER / UPDATE) is POPULATED in the copy",
                  bool(touched) and all(populated.values()), str(populated))

        print(f"\n== V2. Phase 1 — the floor: spring.flyway.target={pred}, then a CONTROL restart ==")
        p, lf, l1, up = boot("phase1-floor", pred)
        try:
            check(f"the private service boots with the schema held at V{pred}", up, f"see {l1}")
            if not up:
                fatal(f"phase 1 never became healthy; see {l1}")
        finally:
            halt(p, lf)
        h1 = _vhist(db)
        check(f"nothing above V{pred} is applied (V{version} has NOT run)",
              all(_vt(v) <= _vt(pred) for v, _, s in h1 if v and v[0].isdigit()), str(h1[-4:]))
        s1 = _snapshot(db)
        for t in touched:
            missing = [c for c, _ in plan["added"].get(t, []) if c in s1["tables"][t]["cols"]]
            check(f"{t} does not yet carry the column(s) V{version} adds", not missing, str(missing))
        for t in plan["created"]:
            check(f"the new table {t} does not exist yet at the floor V{pred}", t not in s1["tables"], "")
        p, lf, lc, up = boot("phase1-control", pred)
        try:
            check("the control restart (same target, no migration) boots", up, f"see {lc}")
        finally:
            halt(p, lf)
        s1c = _snapshot(db)
        noise = _diff_tables(s1, s1c)
        if noise:
            for t, (a, r, ch) in sorted(noise.items()):
                note(f"control restart alone wrote {t}: +{len(a)} / -{len(r)} / ~{len(ch)} row(s)")
        else:
            note("the control restart wrote nothing — any change below is the migration's")
        check("a plain restart touches none of the migration's tables (so their diff is the migration's alone)",
              not any(t in noise for t in touched), str({t: tuple(len(x) for x in noise[t]) for t in touched if t in noise}))

        print(f"\n== V3. Phase 2 — spring.flyway.target={version}: exactly V{version} applies over the rows ==")
        p, lf, l2, up = boot("phase2-version", version)
        try:
            check(f"the service STARTS with V{version} applied over live rows", up, f"see {l2}")
            if not up:
                fatal(f"phase 2 never became healthy; see {l2}")
            sh2 = schema_health()
        finally:
            halt(p, lf)
        h2 = _vhist(db)
        newly = [(v, t, s) for v, t, s in h2 if (v, t, s) not in h1]
        check(f"exactly V{version} was applied in phase 2, and it succeeded",
              [(v, s) for v, _, s in newly] == [(version, 1)], str(newly))
        check("no migration in the history failed", all(s == 1 for *_, s in h2), str([h for h in h2 if h[2] != 1]))
        added_pairs = {(t, c) for t, cs in plan["added"].items() for c, _ in cs}
        fails = (sh2.get("failures") or []) if isinstance(sh2, dict) else []

        def _missing(f):   # the driver names the ONE column it could not find ("no such column: a.col")
            mm = _re.search(r"no such column: (?:\w+\.)?(\w+)", str(f.get("message", "")))
            return (f.get("table"), mm.group(1)) if mm else (f.get("table"), None)
        blamed = [f for f in fails if _missing(f) in added_pairs or _missing(f)[1] is None
                  and f.get("table") in plan["added"]]
        if _vt(version) == _vt(head):
            check("schema self-check at the head: every mapped entity reads over the migrated rows",
                  sh2.get("ok") is True, str(sh2)[:300])
        else:
            note(f"schema self-check at V{version} (below head V{head}): {sh2.get('status')} — "
                 f"{len(fails)} probe(s) miss a column a LATER migration adds: "
                 f"{sorted('%s.%s' % _missing(f) for f in fails)}")
            check(f"no entity probe misses a column V{version} itself adds", not blamed, str(blamed)[:300])
        s2 = _snapshot(db)

        print("\n== V4. Evidence — rows before / after, column identity, the added columns ==")
        for t in touched:
            tb, ta = s1c["tables"][t], s2["tables"][t]
            pre_cols = tb["cols"]
            upd = sorted(plan["updated"].get(t, set()) & set(pre_cols))
            ident_cols = [c for c in pre_cols if c not in upd]
            print(f"  EVIDENCE  {t}: rows_before={len(tb['rows'])} rows_after={len(ta['rows'])}")
            print(f"  EVIDENCE  {t}: ids_before={_ids(tb['rows'])}")
            print(f"  EVIDENCE  {t}: ids_after ={_ids(ta['rows'])}")
            check(f"{t}: same row count and the SAME ids (nothing lost, nothing added by the migration)",
                  set(tb["rows"]) == set(ta["rows"]), f"-{_ids(set(tb['rows']) - set(ta['rows']))} "
                  f"+{_ids(set(ta['rows']) - set(tb['rows']))}")
            common = sorted(set(tb["rows"]) & set(ta["rows"]))
            d_before = _digest({r: tb["rows"][r] for r in common}, pre_cols, ident_cols)
            d_after = _digest({r: ta["rows"][r] for r in common}, ta["cols"], ident_cols)
            print(f"  EVIDENCE  {t}: {len(ident_cols)} pre-existing column(s) compared over {len(common)} row(s); "
                  f"digest before={d_before[:24]} after={d_after[:24]}")
            diffs = [r for r in common if _project(tb["rows"][r], pre_cols, ident_cols)
                     != _project(ta["rows"][r], ta["cols"], ident_cols)]
            check(f"{t}: every pre-existing column of every row is byte-identical (value and storage type), "
                  f"ids included" + (f" — {upd} excepted as the UPDATE's own targets" if upd else ""),
                  not diffs and d_before == d_after, f"rows differing: {_ids(diffs)}")
            check(f"{t}: the column ORDER of the pre-existing columns is unchanged (an ADD COLUMN appends)",
                  ta["cols"][:len(pre_cols)] == pre_cols, f"{pre_cols} -> {ta['cols'][:len(pre_cols)]}")
            for col, ddl in plan["added"].get(t, []):
                shape = ta["shape"].get(col)
                check(f"{t}.{col} exists after the migration", shape is not None, str(ta["cols"][-4:]))
                if shape is None:
                    continue
                vals = [dict(zip(ta["cols"], ta["rows"][r]))[col] for r in common]
                nulls = sum(1 for _, v in vals if v is None)
                print(f"  EVIDENCE  {t}.{col}: declared `{ddl}` -> type={shape['type']} notnull={shape['notnull']} "
                      f"default={shape['dflt']}; on the {len(vals)} legacy row(s): NULL={nulls} non-NULL={len(vals) - nulls}")
                if shape["notnull"] and shape["dflt"] is None:
                    check(f"{t}.{col}: a NOT NULL add carries a DDL default (SQLite refuses it over rows otherwise)",
                          False, ddl)
                elif col in plan["updated"].get(t, set()):
                    note(f"{t}.{col} is also an UPDATE target: its legacy values are DERIVED (counted below)")
                elif shape["dflt"] is None:
                    check(f"{t}.{col}: NULL on every legacy row — not recorded then, so not invented now",
                          nulls == len(vals), f"{len(vals) - nulls} legacy row(s) carry a value")
                else:
                    check(f"{t}.{col}: every legacy row carries the declared default {shape['dflt']}",
                          all(str(v) == str(shape["dflt"]).strip("'") for _, v in vals), str(vals[:5]))
            for col in upd:
                pairs = {}
                for r in common:
                    b = dict(zip(pre_cols, tb["rows"][r]))[col][1]
                    a = dict(zip(ta["cols"], ta["rows"][r]))[col][1]
                    pairs[(b, a)] = pairs.get((b, a), 0) + 1
                for (b, a), n in sorted(pairs.items(), key=lambda kv: (-kv[1], str(kv[0]))):
                    print(f"  EVIDENCE  {t}.{col} (UPDATE target): {b!r} -> {a!r} on {n} row(s)"
                          + ("" if b != a else "  (unchanged)"))
        others = _diff_tables(s1c, s2)
        for t in touched:
            others.pop(t, None)
        unexplained = {t: d for t, d in others.items() if t not in noise and t != "flyway_schema_history"}
        for t, (a, r, ch) in sorted(others.items()):
            if t != "flyway_schema_history":
                note(f"phase 2 also wrote {t}: +{len(a)} / -{len(r)} / ~{len(ch)} "
                     f"({'a plain restart does the same' if t in noise else 'NOT seen on the control restart'})")
        check("no pre-existing row was DELETED from any table",
              not any(r for t, (_, r, _) in _diff_tables(s1c, s2).items() if t != "flyway_schema_history"),
              str({t: _ids(r) for t, (_, r, _) in _diff_tables(s1c, s2).items() if r}))
        check("every table the migration does NOT touch is unchanged, except what a plain restart also writes",
              not unexplained, str({t: tuple(len(x) for x in d) for t, d in unexplained.items()}))
        n_before = sum(len(t["rows"]) for k, t in s1c["tables"].items() if k != "flyway_schema_history")
        n_after = sum(len(t["rows"]) for k, t in s2["tables"].items() if k != "flyway_schema_history")
        print(f"  EVIDENCE  whole database: {len(s1c['tables'])} table(s) before, {len(s2['tables'])} after; "
              f"{n_before} row(s) before, {n_after} after (flyway_schema_history excluded)")
        lost = sorted(set(s1c["indexes"]) - set(s2["indexes"]))
        check("no index was lost (an ADD COLUMN / UPDATE rebuilds nothing)", not lost, str(lost))
        for t in touched:
            idx = sorted(n for n, (tb, _) in s2["indexes"].items() if tb == t)
            print(f"  EVIDENCE  indexes on {t}: {idx}")
        for t in plan["created"]:
            check(f"the new table {t} exists", t in s2["tables"], "")
            if t in s2["tables"]:
                n_rows = len(s2["tables"][t]["rows"])
                print(f"  EVIDENCE  new table {t}: columns {s2['tables'][t]['cols']}; rows {n_rows}")
                check(f"the new table {t} is EMPTY after the migration (nothing invented over the live rows)",
                      n_rows == 0, f"{n_rows} row(s)")
        for n in plan["indexes"]:
            check(f"the new index {n} exists", n in s2["indexes"], "")
            if n in s2["indexes"]:
                print(f"  EVIDENCE  new index {n} on {s2['indexes'][n][0]}")
        if create_only:
            # Strict: every pre-existing table is byte-identical across phase 2 — the same columns in the same
            # order with the same declared shape, the same rows (every value and storage type, keyed by rowid)
            # and the same indexes (by name and SQL). Only the Flyway history moves; a table the plain control
            # restart itself wrote would be excluded and named (none was, or this says so).
            pre = sorted(t for t in s1c["tables"] if t != "flyway_schema_history")
            excluded = sorted(t for t in pre if t in noise)
            for t in excluded:
                note(f"CREATE-only identity: {t} excluded — the control restart alone wrote it")
            changed = []
            for t in pre:
                if t in excluded:
                    continue
                a, b = s1c["tables"][t], s2["tables"].get(t)
                if b is None:
                    changed.append(f"{t}: dropped")
                elif a["cols"] != b["cols"] or a["shape"] != b["shape"]:
                    changed.append(f"{t}: columns / shape")
                elif a["digest"] != b["digest"] or len(a["rows"]) != len(b["rows"]):
                    changed.append(f"{t}: rows")
            idx_before = {n: v for n, v in s1c["indexes"].items() if v[0] in pre}
            idx_after = {n: v for n, v in s2["indexes"].items() if v[0] in pre}
            n_rows = sum(len(s1c["tables"][t]["rows"]) for t in pre)
            print(f"  EVIDENCE  CREATE-only identity: {len(pre) - len(excluded)} pre-existing table(s), {n_rows} "
                  f"row(s), {len(idx_before)} index(es) compared by digest / shape / SQL")
            check("CREATE-only: EVERY pre-existing table is byte-identical across the migration (columns, shape, every "
                  "row by rowid with its storage type)", not changed, str(changed[:10]))
            check("CREATE-only: every pre-existing table's indexes are identical (same names, same SQL); the new "
                  "index(es) sit on the new table(s) only",
                  idx_before == idx_after
                  and all(s2["indexes"].get(n, ("?",))[0] in plan["created"] for n in plan["indexes"]),
                  f"before-only={sorted(set(idx_before) - set(idx_after))} "
                  f"after-only={sorted(set(idx_after) - set(idx_before))}")

        print(f"\n== V5. Phase 3 — the FULL jar (head V{head}) over the same rows; the live API reads them ==")
        p, lf, l3, up = boot("phase3-head", None)
        try:
            check(f"the full jar boots over the migrated copy (every migration to V{head} applied)", up, f"see {l3}")
            if up:
                h3 = _vhist(db)
                check(f"the history reaches V{head} with no failure",
                      any(v == head and s == 1 for v, _, s in h3) and all(s == 1 for *_, s in h3), str(h3[-4:]))
                sh3 = schema_health()
                check("schema self-check at the head: every mapped entity reads over the migrated rows (ok = true)",
                      sh3.get("ok") is True and (sh3.get("entitiesProbed") or 0) > 0,
                      f"{sh3.get('status')} failures={str(sh3.get('failures'))[:300]}")
                note(f"schema self-check: {sh3.get('status')} — {sh3.get('entitiesOk')}/{sh3.get('entitiesMapped')} entities")
                prof = PROFILES.get((svc, version))
                if prof:
                    prof(port, s1c, db)
                else:
                    note(f"no API profile for {svc} V{version}; the schema self-check is the entity-level read")
        finally:
            halt(p, lf)
    finally:
        if FAIL == 0 and not keep:
            shutil.rmtree(scratch, ignore_errors=True)
        else:
            note(f"scratch kept for inspection: {scratch}")
    note(f"base data dir never written: {base_dir}")
    print(f"\n== Migration over populated rows — {svc} V{version}: {PASS} passed, {FAIL} failed ==")
    return 0 if FAIL == 0 and PASS > 0 else 1


if any(a == "--version" or a.startswith("--version=") for a in sys.argv[1:]):
    _ap = _argparse.ArgumentParser(description="one real migration over a populated copy, on a private service")
    _ap.add_argument("--service", required=True)
    _ap.add_argument("--version", required=True)
    _ap.add_argument("--base", default=(os.environ.get("HELIX_FLYWAY_BASE_DATA_DIR")
                                        or os.environ.get("HELIX_DATA_DIR") or f"{ROOT}/data"))
    _ap.add_argument("--keep", action="store_true", help="keep the scratch copy and logs")
    _a = _ap.parse_args()
    sys.exit(version_mode(_a.service, _a.version.lstrip("Vv"), os.path.abspath(_a.base), _a.keep))


print("== 0. Baseline consistency across every service database ==")
# The populated source: HELIX_FLYWAY_BASE_DATA_DIR, else HELIX_DATA_DIR (the dir a regression just
# filled), else ./data — the same precedence e2e_upgrade_migration uses. Only ever READ.
BASE_DATA = (os.environ.get("HELIX_FLYWAY_BASE_DATA_DIR") or os.environ.get("HELIX_DATA_DIR")
             or f"{ROOT}/data")
live = sorted(glob.glob(f"{BASE_DATA}/*.db"))
if not live:
    fatal("no ./data/*.db — run scripts/run-all.sh first so there is a populated database")
for db in live:
    name = os.path.basename(db)
    try:
        h = hist(db)
    except Exception as e:
        check(f"{name} has Flyway history", False, str(e)); continue
    check(f"{name}: V1 present and successful",
          any(v == "1" and s == 1 for v, _, _, s in h), str(h))
    check(f"{name}: no failed migration", all(s == 1 for *_, s in h), str(h))
    check(f"{name}: V1 is SQL (fresh) or BASELINE (adopted), not something else",
          any(v == "1" and t in ("SQL", "BASELINE") for v, _, t, _ in h), str(h))

print("\n== 1. Prepare a POPULATED scratch database (never touch ./data) ==")
shutil.rmtree(SCRATCH, ignore_errors=True)
os.makedirs(MIGDIR, exist_ok=True); os.makedirs(DATADIR, exist_ok=True)
for db in live:
    shutil.copy2(db, os.path.join(DATADIR, os.path.basename(db)))
scratch_db = os.path.join(DATADIR, DB)
c = sqlite3.connect(scratch_db)
rows_before = c.execute(f"select count(*) from {TABLE}").fetchone()[0]
c.close()
note(f"copied {len(live)} database(s) to {DATADIR}; {TABLE} carries {rows_before} row(s)")
if rows_before == 0:
    fatal(f"{TABLE} is EMPTY in the copied database. The whole failure class only appears on a "
          f"POPULATED table, so this harness would prove nothing. Run a suite that creates a "
          f"drawing-power assessment first (e.g. scripts/e2e_india_rbi.py).")
check("probe table is populated (the failure class needs live rows)", rows_before > 0,
      f"{rows_before}")

print("\n== 2. A GOOD migration — NOT NULL *with* a default — applies over live rows ==")
with open(f"{MIGDIR}/V900__probe_good.sql", "w") as f:
    f.write("-- harness probe: the SAFE shape. NOT NULL is fine when a default is supplied,\n"
            "-- because SQLite can then backfill the existing rows.\n"
            f'ALTER TABLE {TABLE} ADD COLUMN probe_good float DEFAULT 0 NOT NULL;\n')
stop()
proc, up = start("good", wait=120)
check("service starts with the good migration applied", up,
      "did not become healthy — see " + f"{SCRATCH}/good.log")
if up:
    h = hist(scratch_db)
    applied = [r for r in h if r[0] == "900"]
    check("V900 recorded as applied and successful", bool(applied) and applied[0][3] == 1, str(h))
    cc = cols(scratch_db, TABLE)
    check("probe_good column exists", "probe_good" in cc, str(list(cc)[:5]))
    check("probe_good is NOT NULL with a default (the safe shape)",
          cc.get("probe_good", {}).get("notnull") == 1
          and cc.get("probe_good", {}).get("dflt") is not None,
          str(cc.get("probe_good")))
    c = sqlite3.connect(f"file:{scratch_db}?mode=ro", uri=True)
    backfilled = c.execute(f"select count(*) from {TABLE} where probe_good = 0").fetchone()[0]
    total = c.execute(f"select count(*) from {TABLE}").fetchone()[0]
    c.close()
    check("pre-existing rows were backfilled with the default, not left NULL",
          backfilled == total == rows_before, f"backfilled={backfilled} total={total} before={rows_before}")
if proc:
    proc.terminate(); proc.wait(timeout=60)

print("\n== 3. A BAD migration — NOT NULL, NO default — must ABORT STARTUP ==")
note("under the OLD ddl-auto=update path this exact statement was refused by SQLite, logged at "
     "WARN, and startup CONTINUED — the service reported healthy and then 500'd. That is the "
     "behaviour this assertion exists to make impossible.")
with open(f"{MIGDIR}/V901__probe_bad.sql", "w") as f:
    f.write("-- harness probe: the UNSAFE shape R7 shipped by accident. SQLite refuses this on a\n"
            "-- populated table. Flyway must fail the migration and PREVENT startup.\n"
            f'ALTER TABLE {TABLE} ADD COLUMN probe_bad float NOT NULL;\n')
stop()
proc, up = start("bad", wait=75)
check("service REFUSES to start on a failed migration (no silent 'healthy' boot)", not up,
      "the service came up despite a migration that cannot succeed — the R7 failure class is "
      "NOT closed")
log_txt = ""
try:
    log_txt = open(f"{SCRATCH}/bad.log").read()
except Exception:
    pass
check("the failure is reported loudly, naming the migration",
      ("V901" in log_txt or "probe_bad" in log_txt)
      and ("Migration" in log_txt or "FlywayException" in log_txt or "migrate" in log_txt.lower()),
      "log did not name the failing migration")
check("the underlying SQLite refusal is surfaced, not swallowed",
      "Cannot add a NOT NULL column" in log_txt or "NOT NULL" in log_txt,
      "the driver's reason was not propagated")
h_bad = []
try:
    h_bad = hist(scratch_db)
except Exception:
    pass
check("the bad migration did not record itself as successful",
      not any(v == "901" and s == 1 for v, _, _, s in h_bad), str(h_bad))
if proc:
    proc.terminate()
    try: proc.wait(timeout=60)
    except Exception: proc.kill()

print("\n== 4. Withdrawing the bad migration restores service ==")
os.remove(f"{MIGDIR}/V901__probe_bad.sql")
stop()
proc, up = start("recover", wait=120)
check("service starts again once the bad migration is withdrawn", up,
      "still down — see " + f"{SCRATCH}/recover.log")
if up:
    c = sqlite3.connect(f"file:{scratch_db}?mode=ro", uri=True)
    n = c.execute(f"select count(*) from {TABLE}").fetchone()[0]
    c.close()
    check("no data was lost across the failed-migration cycle", n == rows_before,
          f"{n} vs {rows_before}")
if proc:
    proc.terminate(); proc.wait(timeout=60)

print("\n== 5. Cleanup ==")
stop()
note(f"scratch database and logs left at {SCRATCH} for inspection; ./data was never written to")
note("restart the shared stack with: bash scripts/run-all.sh")

print(f"\n== Flyway migration safety: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
