#!/usr/bin/env python3
"""
Upgrade / migration regression — e2e (structural gap B1).

WHY THIS SUITE EXISTS
=====================
Every other suite under scripts/ starts from a wiped HELIX_DATA_DIR, i.e. a FRESH
INSTALL. That makes one entire production failure class structurally invisible.

The mechanism, verified against this codebase's own generated schema:

  * Hibernate emits `NOT NULL` for a Java primitive column, not just for an explicit
    `@Column(nullable = false)` one. `private double stock;` becomes
    `stock float not null`; `private boolean capped;` becomes `capped boolean not null`.
  * SQLite REFUSES `ALTER TABLE t ADD COLUMN x <type> NOT NULL` with no DEFAULT when
    `t` ALREADY HAS ROWS — "Cannot add a NOT NULL column with default value NULL".
    On an EMPTY table the very same statement SUCCEEDS.
  * `spring.jpa.hibernate.ddl-auto=update` with `hibernate.hbm2ddl.halt_on_error`
    unset logs that refusal at WARN and STARTUP CONTINUES. /actuator/health stays UP,
    the service looks healthy, and then every insert AND select that mentions the
    column 500s, because JPA still maps a column the table does not have.

Because `rm -rf data` always leaves an EMPTY table, the ALTER always succeeds and a
fresh-install suite can never see any of this.

The fix a round must ship for every column it adds to a table that carries live data
is a DDL default, e.g. `@ColumnDefault("0")`, which turns the statement into
`add column x float not null default 0` — accepted by SQLite over existing rows, and
read back by JPA as the documented default on rows that predate the column.

WHAT THIS SUITE ASSERTS
=======================
The contract: **a NOT NULL column that declares a DDL default must be addable to a
POPULATED table, and the endpoints over that table must still read and write.**

A DDL default is the author's own declaration that the column is safe to add over
live data. This suite proves that declaration end-to-end — through Hibernate's
generated ALTER, SQLite's acceptance of it, the JPA read of a pre-existing row, and
the JPA write of a new one — rather than taking it on trust. It exercises the UPGRADE
path, not a fresh install:

  1. Establish a POPULATED database. The baseline HELIX_DATA_DIR is only ever READ:
     it is copied to a scratch dir and every write in this suite lands there.
  2. Stage A — restart the CURRENT build over that populated database unchanged. The
     cheap "does the build even boot over live data" gate, which also catches non-DDL
     upgrade hazards (seeders that assume an empty table, unique indexes that cannot
     be built over existing duplicates).
  3. Stage B — synthesise the PREVIOUS schema by dropping the probe columns from a
     table that demonstrably has rows, then restart the CURRENT build over it. This is
     the reproduction of the shipped bug, run as a test.
  4. Assert the upgrade was CLEAN: no service logged a DDL failure (naming the service
     AND the refused statement), every dropped column came back, pre-existing rows are
     intact, a READ of a pre-existing row returns the column's declared default instead
     of erroring, and a WRITE still succeeds.

The probe columns are DISCOVERED from the live schema, not hard-coded: every droppable
NOT NULL column of a probe table that carries a DDL default. So the suite tracks the
code — a round that adds a properly-defaulted column automatically gets it regression
-tested, and a probe table where NO column declares a default is reported as a FAIL
naming what to fix, never quietly skipped.

HOW TO RUN — STANDALONE ONLY. Deliberately NOT registered in scripts/run_regression.py
======================================================================================
This suite OWNS the stack lifecycle: it stops and restarts all ten services several
times and repoints them at a scratch HELIX_DATA_DIR. run_regression.py runs dozens of
suites against ONE shared running stack, so registering this one there would rip the
stack out from under its siblings mid-run — producing false reds for them and, worse,
false greens for whichever sibling happens to hit a half-started stack. Run it as its
own gate, before or after run_regression.py, never inside it:

    mvn -q -DskipTests package          # in this container add -Dmaven.compiler.release=21
                                        # (CONTAINER WORKAROUND — never commit it to a pom/CI)
    bash scripts/stop-all.sh            # start from a known-stopped stack
    python3 scripts/e2e_upgrade_migration.py

Exit code 0 == clean upgrade. Non-zero == a real finding (or a harness precondition
that could not be met — see "NO SILENT DEGRADATION" below).

It never writes to the baseline HELIX_DATA_DIR, and when it finishes it restarts the
stack against that baseline so a following gate finds a normal stack. Every service
log is archived per stage under /tmp/helix-upgrade-logs/<stage>/ BEFORE anything can
truncate it, so a red run keeps its own evidence.

Environment knobs:
    HELIX_DATA_DIR                  baseline data dir (default <repo>/data). READ ONLY.
    HELIX_UPGRADE_BASE_DATA_DIR     override the baseline explicitly.
    HELIX_UPGRADE_WORK_DATA_DIR     scratch copy (default /tmp/helix-upgrade-data).
    HELIX_UPGRADE_KEEP_STACK=1      skip the final restore-to-baseline restart
                                    (or pass --keep-stack).

NO SILENT DEGRADATION
=====================
A green run that proved nothing is worse than a red one, so the harness fails loudly
rather than quietly turning into a fresh-install test:

  G1  SQLite must still refuse `ADD COLUMN ... NOT NULL` on a POPULATED table and still
      accept it on an EMPTY one (section 0 self-test). If that asymmetry ever goes away
      this suite is vacuous, and it says so instead of passing.
  G2  The row this run created must be present in the scratch database before any probe
      runs — proof the stack really wrote where we think it did.
  G3  Every probe table must have rows > 0 at the moment its columns are dropped.
      Dropping from an empty table would re-create the invisible fresh-install case.
  G4  A dropped column must actually be gone from PRAGMA table_info before the restart.
  G5  Every service log must have been (re)written by THIS restart — non-empty, newer
      than the restart marker, and carrying a "Started ...Application" line. Scanning a
      stale log and calling it clean is the classic false green.
  G6  A probe table with no droppable defaulted column is a FAIL, not a skip.
  G7  Every service must answer /actuator/health after each restart, and the suite must
      finish with at least one passing assertion (PASS > 0) to exit 0.

WHAT A REAL FAILURE LOOKS LIKE
==============================
  * Hibernate refused the ALTER — the log scan prints, per service:
        portfolio-service:1234  [SQLite refused ADD COLUMN NOT NULL over existing rows]
          statement: alter table drawing_power_assessments add column eligible_debtors float not null
          | ... Caused by: org.sqlite.SQLiteException: [SQLITE_ERROR] ...
            (Cannot add a NOT NULL column with default value NULL)
    followed by "ddl-auto=update re-added ... still missing ['eligible_debtors']" and
    the POST/GET assertions going red with the 500 body.
  * Hibernate added the column but the read path breaks — the log scan is clean, the
    POST passes, and "GET drawing-power (READ over pre-existing rows)" goes red with
    the 500 PropertyAccessException body (a SQL NULL into a Java primitive).
  * No column on a probe table declares a DDL default — a FAIL saying exactly that,
    with the remedy (@ColumnDefault on the columns the round added).
  * The upgrade damaged the data — "pre-existing rows survived" reports the before/after
    row counts and the ids that went missing.
"""
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"

# Fixed ports, as wired in scripts/run-all.sh.
SERVICE_PORTS = {
    "config-service": 8081,
    "counterparty-service": 8082,
    "origination-service": 8083,
    "risk-service": 8084,
    "decision-service": 8085,
    "portfolio-service": 8086,
    "copilot-service": 8087,
    "limit-service": 8088,
    "workflow-service": 8089,
    "gateway-service": 8080,
}
SERVICE_NAMES = list(SERVICE_PORTS)

BASE_DATA = Path(os.environ.get("HELIX_UPGRADE_BASE_DATA_DIR")
                 or os.environ.get("HELIX_DATA_DIR")
                 or (ROOT / "data")).resolve()
WORK_DATA = Path(os.environ.get("HELIX_UPGRADE_WORK_DATA_DIR")
                 or "/tmp/helix-upgrade-data").resolve()
SELFTEST_DB = Path("/tmp/helix-upgrade-selftest.db")
LOG_ARCHIVE_ROOT = Path("/tmp/helix-upgrade-logs")
# Only a directory carrying this marker is ever deleted by this harness.
SCRATCH_MARKER = ".helix-upgrade-scratch"
KEEP_STACK = os.environ.get("HELIX_UPGRADE_KEEP_STACK") == "1" or "--keep-stack" in sys.argv

PASS, FAIL = 0, 0
_MARKERS = {}
_ARCHIVES = {}
_STACK = {"data_dir": None, "ever_started": False}
_BASELINE_PREPOPULATED = False

# ---------------------------------------------------------------------------
# Migration probe manifest.
#
# A probe names a table whose schema ddl-auto=update must be able to re-derive over
# LIVE rows. The columns to probe are DISCOVERED from the running schema rather than
# listed here: every droppable NOT NULL column that carries a DDL default, because a
# DDL default is precisely the author's declaration "this column is safe to ALTER onto
# a populated table". `pinned_columns` is the extension point — name a column there to
# force it into the probe regardless of its default (useful to hold a specific new
# column to the contract). Names match case- and underscore-insensitively, so either
# the Java property name or the snake_case column works.
#
# A re-added column legitimately reads its DECLARED DEFAULT on pre-existing rows: a
# column that did not exist has no historical value. The assertion is that the read
# does not error and the row survives — not that an old value is recovered. The
# expected value is taken from the column's own post-migration DDL default, so
# @ColumnDefault("true") is honoured rather than assumed to be 0.
#
# drawing_power_assessments is the probe because it is the table this round's columns
# landed on. Other tables are covered read/write by exercise() and by name in the
# hazard inventory in section 6.
# ---------------------------------------------------------------------------
PROBES = [
    {
        "key": "drawing_power_assessments",
        "service": "portfolio-service",
        "db": "portfolio.db",
        "table": "drawing_power_assessments",
        "pinned_columns": [],
    },
]

# Borrowing base used for every drawing-power write. Only the posted INPUTS are
# asserted on the way back (stock/debtors/creditors); the derived figures are the
# domain engine's business and are covered by e2e_india_rbi, not here.
DP_BODY = {
    "stock": 100_000_000.0,
    "debtors": 50_000_000.0,
    "creditors": 20_000_000.0,
    "sanctionedLimit": 200_000_000.0,
    "outstanding": 120_000_000.0,
    "currency": "INR",
}

# ---------------------------------------------------------------------------
# Log-scan signatures for a schema-migration failure. Verified against real logs from
# a healthy run (which contain none of these), so a hit is a genuine finding.
# ---------------------------------------------------------------------------
DDL_SIGNATURES = [
    (re.compile(r"Cannot add a NOT NULL column", re.I),
     "SQLite refused ADD COLUMN NOT NULL over existing rows"),
    (re.compile(r"GenerationTarget encountered exception", re.I),
     "Hibernate schema-migration command failed"),
    (re.compile(r"\bUnsuccessful:", re.I),
     "Hibernate DDL statement failed"),
    (re.compile(r"CommandAcceptanceException", re.I),
     "Hibernate rejected a DDL command"),
    (re.compile(r"Error executing DDL", re.I),
     "JDBC rejected a DDL statement"),
    (re.compile(r"SchemaManagementException", re.I),
     "Hibernate schema management failed"),
    (re.compile(r"Unable to (?:create|alter|update|execute) schema", re.I),
     "Hibernate could not apply the schema"),
]
ALTER_LINE = re.compile(r"alter\s+table", re.I)
ERRORISH = re.compile(r"error|exception|unsuccessful|cannot|refus|fail", re.I)
ALTER_STMT = re.compile(r"alter\s+table\s+[^\"\n]{0,240}", re.I)
STARTED_MARKER = re.compile(r"Started \w+Application in", re.I)


class Fatal(Exception):
    """A harness precondition that could not be met — never degrade, always report."""


def fatal(msg):
    raise Fatal(msg)


# ---------------------------------------------------------------------------
# suite helpers (same shape as the other e2e_*.py suites)
# ---------------------------------------------------------------------------
def call(method, path, body=None, actor="rm.user", timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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
    except Exception as e:                                  # connection refused, timeout, ...
        return 0, f"{type(e).__name__}: {e}"


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def note(msg):
    print(f"  NOTE  {msg}")


def must(st, b, label, status=200):
    if st != status:
        fatal(f"{label}: HTTP {st} {str(b)[:600]}")
    return b


def _norm(s):
    return str(s).lower().replace("_", "")


def jget(obj, column, default="<<absent>>"):
    """Read a JSON field by DATABASE column name. Jackson serialises the Java property
    (debtorsOver90Days) while the column is snake_case (debtors_over90days), and a
    naive snake->camel conversion cannot recover interior capitals, so match on the
    underscore- and case-insensitive form instead."""
    if not isinstance(obj, dict):
        return default
    want = _norm(column)
    for k, v in obj.items():
        if _norm(k) == want:
            return v
    return default


def num(obj, key, default=float("nan")):
    """Numeric field read that never raises on a 500 body, a missing key or a JSON
    null — the comparisons below must report a FAIL, not crash the harness."""
    v = jget(obj, key, None)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def acceptable_defaults(dflt):
    """The values a re-added column may legitimately read on a PRE-EXISTING row, given
    its DDL default from PRAGMA table_info.dflt_value. No default -> the type's zero."""
    if dflt is None:
        return [None, 0, 0.0, False]
    s = str(dflt).strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    low = s.lower()
    if low == "null":
        return [None]
    if low == "true":
        return [True, 1, 1.0]
    if low == "false":
        return [False, 0, 0.0]
    try:
        f = float(s)
    except ValueError:
        return [s]
    return [f, int(f)] if f.is_integer() else [f]


def _contains(outer, inner):
    """True when `inner` is `outer` itself or lives underneath it."""
    return inner == outer or outer in inner.parents


# ---------------------------------------------------------------------------
# process / stack control
# ---------------------------------------------------------------------------
def sh(args, env_extra=None, timeout=900):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(args, cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=timeout)


def port_open(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def log_path(svc):
    return Path(f"/tmp/helix-{svc}.log")


def require_jars():
    missing = [svc for svc in SERVICE_NAMES
               if not (ROOT / svc / "target" / f"{svc}.jar").is_file()]
    if missing:
        fatal("jars not built for: " + ", ".join(missing)
              + "\n        build with: mvn -q -DskipTests package"
              + "  (this container: add -Dmaven.compiler.release=21, never commit that)")
    check("all ten service jars present (the CURRENT build under test)", True)


def stop_stack():
    """Stop the stack WITHOUT shelling out to scripts/stop-all.sh.

    That script finishes with a blanket `pkill -9 -f 'helix'`. Every other e2e_*.py is
    a short-lived HTTP client that never invokes it; this harness is a long-lived
    process that has to SURVIVE the stop, and a checkout path containing the product's
    own name (e.g. /opt/helix/scripts/...) would make that pattern match our own argv
    and SIGKILL the run mid-flight, leaving the stack on the scratch data dir with no
    restore. So we do the precise part ourselves: the pid files run-all.sh wrote, then
    a per-service jar-name pkill — a pattern that can never match this script."""
    for svc in SERVICE_NAMES:
        pid_file = Path(f"/tmp/helix-{svc}.pid")
        try:
            pid = int(pid_file.read_text().strip())
        except (FileNotFoundError, ValueError, OSError):
            pid = None
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            pid_file.unlink()
        except FileNotFoundError:
            pass
    for svc in SERVICE_NAMES:
        try:
            subprocess.run(["pkill", "-9", "-f", f"{svc}.jar"],
                           capture_output=True, timeout=30)
        except (FileNotFoundError, subprocess.SubprocessError):
            pass                                            # no pkill; pid kill above stands
    busy = []
    for _ in range(90):
        busy = [n for n, p in SERVICE_PORTS.items() if port_open(p)]
        if not busy:
            _STACK["data_dir"] = None
            return
        time.sleep(1)
    fatal("services still listening after the stop: " + ", ".join(busy))


def start_stack(data_dir, label):
    """Start every service against `data_dir`, after clearing the logs so the scan
    can only ever see output produced by THIS start (gate G5)."""
    data_dir.mkdir(parents=True, exist_ok=True)
    for svc in SERVICE_NAMES:
        try:
            log_path(svc).unlink()
        except FileNotFoundError:
            pass
    _MARKERS[label] = time.time()
    print(f"  ..    starting the stack on HELIX_DATA_DIR={data_dir}  [{label}]")
    r = sh(["bash", str(SCRIPTS / "run-all.sh")], {"HELIX_DATA_DIR": str(data_dir)}, timeout=1200)
    if r.returncode != 0:
        archive_logs(label)
        fatal(f"[{label}] run-all.sh exited {r.returncode} (health gate not met) with "
              f"HELIX_DATA_DIR={data_dir}; logs archived to {_ARCHIVES.get(label)}"
              f"\n--- stdout ---\n{r.stdout[-2000:]}\n--- stderr ---\n{r.stderr[-2000:]}")
    _STACK["data_dir"] = data_dir
    _STACK["ever_started"] = True
    for _ in range(120):
        st, _b = call("GET", "/actuator/health", timeout=10)
        if st == 200:
            return
        time.sleep(1)
    archive_logs(label)
    fatal(f"[{label}] gateway never became healthy on {GW}; "
          f"logs archived to {_ARCHIVES.get(label)}")


def assert_services_up(label):
    down = []
    for svc, port in SERVICE_PORTS.items():
        ok = False
        for _ in range(20):
            try:
                with urllib.request.urlopen(
                        f"http://localhost:{port}/actuator/health", timeout=5) as r:
                    ok = r.status == 200
                    break
            except Exception:
                time.sleep(1)
        if not ok:
            down.append(svc)
    check(f"[{label}] every service answers /actuator/health after the upgrade restart",
          not down, "down: " + ", ".join(down))


def archive_logs(label):
    """Copy the ten service logs aside BEFORE any later restart can truncate them, so
    a red run keeps the evidence its own FAIL messages point at."""
    d = LOG_ARCHIVE_ROOT / label
    try:
        d.mkdir(parents=True, exist_ok=True)
        for svc in SERVICE_NAMES:
            p = log_path(svc)
            if p.exists():
                shutil.copy2(p, d / f"{svc}.log")
    except OSError as e:
        note(f"could not archive logs for {label}: {e}")
        return None
    _ARCHIVES[label] = d
    return d


def assert_logs_fresh(label):
    """G5 — refuse to scan stale logs. A log that predates this restart, is empty, or
    never reached 'Started ...Application' would make a clean scan meaningless."""
    marker = _MARKERS.get(label, 0) - 2
    stale, empty, no_start = [], [], []
    for svc in SERVICE_NAMES:
        p = log_path(svc)
        if not p.exists() or p.stat().st_size == 0:
            empty.append(svc)
            continue
        if p.stat().st_mtime < marker:
            stale.append(svc)
            continue
        if not STARTED_MARKER.search(p.read_text(errors="replace")):
            no_start.append(svc)
    check(f"[{label}] every service log was freshly written by THIS restart "
          f"(non-empty, newer than the marker, carries 'Started ...Application')",
          not (stale or empty or no_start),
          f"stale={stale} empty={empty} never-started={no_start}")


def scan_logs():
    """Return de-duplicated DDL/schema failures with the service and the statement."""
    findings, seen = [], set()
    for svc in SERVICE_NAMES:
        p = log_path(svc)
        if not p.exists():
            continue
        lines = p.read_text(errors="replace").splitlines()
        for i, line in enumerate(lines):
            why = None
            for rx, label in DDL_SIGNATURES:
                if rx.search(line):
                    why = label
                    break
            if why is None and ALTER_LINE.search(line) and ERRORISH.search(line):
                why = "an `alter table` statement failed"
            if why is None:
                continue
            window = lines[i:i + 5]
            stmt = ""
            for w in window:
                m = re.search(r"accepting command\s*:\s*(.+)$", w)
                if m:
                    stmt = m.group(1).strip()
                    break
                m = ALTER_STMT.search(w)
                if m:
                    stmt = m.group(0).strip()
                    break
            key = (svc, why, stmt)
            if key in seen:
                continue
            seen.add(key)
            findings.append({"service": svc, "line_no": i + 1, "why": why,
                             "statement": stmt, "excerpt": window[1:4]})
    return findings


def assert_no_ddl_failure(label):
    archive = archive_logs(label)                           # before anything truncates them
    findings = scan_logs()
    for f in findings[:12]:
        print(f"        {f['service']}:{f['line_no']}  [{f['why']}]")
        if f["statement"]:
            print(f"          statement: {f['statement'][:240]}")
        for ln in f["excerpt"]:
            print(f"          | {ln.strip()[:200]}")
    if len(findings) > 12:
        print(f"        ... {len(findings) - 12} further finding(s) suppressed")
    check(f"[{label}] no service logged a DDL / schema-migration failure",
          not findings,
          f"{len(findings)} finding(s) in "
          + ", ".join(sorted({f['service'] for f in findings}))
          + (f"; full logs archived to {archive}" if archive else ""))
    if archive:
        note(f"[{label}] service logs archived to {archive}")


# ---------------------------------------------------------------------------
# sqlite helpers
# ---------------------------------------------------------------------------
def connect(path, mode="ro"):
    last = None
    for _ in range(12):
        try:
            c = sqlite3.connect(f"file:{path}?mode={mode}", uri=True, timeout=5)
            c.execute("PRAGMA busy_timeout=5000")
            return c
        except sqlite3.Error as e:                          # locked by a live writer
            last = e
            time.sleep(0.5)
    fatal(f"cannot open {path} (mode={mode}): {last}")


def table_exists(conn, table):
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                       "AND lower(name)=lower(?)", (table,)).fetchone()
    return row is not None


def table_columns(conn, table):
    return [{"name": r[1], "type": r[2], "notnull": r[3], "dflt": r[4], "pk": r[5]}
            for r in conn.execute(f'PRAGMA table_info("{table}")')]


def indexed_columns(conn, table):
    out = set()
    for r in conn.execute(f'PRAGMA index_list("{table}")'):
        for ir in conn.execute(f'PRAGMA index_info("{r[1]}")'):
            if ir[2]:
                out.add(_norm(ir[2]))
    return out


def resolve_column(cols, wanted):
    for c in cols:
        if _norm(c["name"]) == _norm(wanted):
            return c
    return None


def row_facts(conn, table):
    n = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    ids = [r[0] for r in conn.execute(f'SELECT id FROM "{table}" ORDER BY id')]
    return n, ids


def probe_db(probe):
    return WORK_DATA / probe["db"]


def describe_column(c):
    return (f"{c['name']} {c['type']}"
            + (" NOT NULL" if c["notnull"] else "")
            + (f" DEFAULT {c['dflt']}" if c["dflt"] is not None else " (no DDL default)"))


# ---------------------------------------------------------------------------
# 0. self-test — is the failure class still real?
# ---------------------------------------------------------------------------
def selftest_sqlite():
    try:
        SELFTEST_DB.unlink()
    except FileNotFoundError:
        pass
    conn = sqlite3.connect(SELFTEST_DB)
    try:
        conn.execute("CREATE TABLE populated (id INTEGER PRIMARY KEY, a INTEGER)")
        conn.execute("INSERT INTO populated (a) VALUES (1)")
        conn.execute("CREATE TABLE empty_t (id INTEGER PRIMARY KEY, a INTEGER)")
        conn.commit()

        refused, err = False, ""
        try:
            conn.execute("ALTER TABLE populated ADD COLUMN b FLOAT NOT NULL")
        except sqlite3.Error as e:
            refused, err = True, str(e)
        check("SQLite still REFUSES `ADD COLUMN ... NOT NULL` on a POPULATED table "
              "(the shipped failure class is real)", refused,
              "the ALTER succeeded — this suite would now be vacuous")
        if refused:
            note(f"sqlite {sqlite3.sqlite_version} said: {err}")

        accepted, err2 = True, ""
        try:
            conn.execute("ALTER TABLE empty_t ADD COLUMN b FLOAT NOT NULL")
            conn.commit()
        except sqlite3.Error as e:
            accepted, err2 = False, str(e)
        check("SQLite still ACCEPTS the identical statement on an EMPTY table "
              "(which is why every fresh-install suite is blind to it)",
              accepted, err2)

        defaulted, err3 = True, ""
        try:
            conn.execute("ALTER TABLE populated ADD COLUMN c FLOAT NOT NULL DEFAULT 0")
            conn.commit()
        except sqlite3.Error as e:
            defaulted, err3 = False, str(e)
        check("a NOT NULL column WITH a DDL default IS accepted on a POPULATED table "
              "(the contract this suite asserts is achievable)", defaulted, err3)
    finally:
        conn.close()
        try:
            SELFTEST_DB.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# 2. establish a populated database — in a SCRATCH dir, never the baseline
# ---------------------------------------------------------------------------
def prepare_work_dir():
    global _BASELINE_PREPOPULATED
    if _contains(WORK_DATA, BASE_DATA) or _contains(BASE_DATA, WORK_DATA) \
            or _contains(WORK_DATA, ROOT):
        fatal(f"the scratch dir {WORK_DATA} overlaps the baseline {BASE_DATA} or the "
              f"repository {ROOT}; refusing to delete anything. Point "
              f"HELIX_UPGRADE_WORK_DATA_DIR somewhere separate.")
    if WORK_DATA.exists():
        if not (WORK_DATA / SCRATCH_MARKER).is_file():
            fatal(f"{WORK_DATA} exists but carries no {SCRATCH_MARKER} marker, so this "
                  f"harness did not create it — refusing to delete it. Remove it "
                  f"yourself or set HELIX_UPGRADE_WORK_DATA_DIR elsewhere.")
        shutil.rmtree(WORK_DATA)
    _BASELINE_PREPOPULATED = BASE_DATA.is_dir() and any(BASE_DATA.glob("*.db"))
    if _BASELINE_PREPOPULATED:
        shutil.copytree(BASE_DATA, WORK_DATA)
    else:
        WORK_DATA.mkdir(parents=True)
    (WORK_DATA / SCRATCH_MARKER).write_text(
        f"created by scripts/e2e_upgrade_migration.py pid {os.getpid()}\n")
    check("scratch data dir prepared; the baseline HELIX_DATA_DIR is only ever READ",
          WORK_DATA.is_dir() and (WORK_DATA / SCRATCH_MARKER).is_file())
    if _BASELINE_PREPOPULATED:
        dbs = sorted(p.name for p in WORK_DATA.glob("*.db"))
        note(f"copied {len(dbs)} db file(s) from {BASE_DATA} -> {WORK_DATA} "
             f"[{', '.join(dbs)}]")
    else:
        note(f"{BASE_DATA} holds no *.db, so the scratch dir starts empty and this run "
             f"populates it itself before the upgrade restarts")


def _fline(v):
    return {"value": v, "sourceDocument": "upgrade.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def _period(label, rev):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": _fline(rev), "COGS": _fline(rev * 0.60),
        "OPERATING_EXPENSES": _fline(rev * 0.16), "DEPRECIATION": _fline(rev * 0.04),
        "INTEREST_EXPENSE": _fline(rev * 0.024), "TAX": _fline(rev * 0.025),
        "TOTAL_ASSETS": _fline(rev * 1.20), "CURRENT_ASSETS": _fline(rev * 0.52),
        "CASH": _fline(rev * 0.14), "CURRENT_LIABILITIES": _fline(rev * 0.28),
        "SHORT_TERM_DEBT": _fline(rev * 0.09), "LONG_TERM_DEBT": _fline(rev * 0.22),
        "CURRENT_PORTION_LTD": _fline(rev * 0.036), "NET_WORTH": _fline(rev * 0.60),
        "CFO": _fline(rev * 0.18)}}


def seed_lifecycle():
    """Drive a real deal to a booked exposure + ECL + drawing-power assessment so the
    probe table is guaranteed to hold rows we can identify afterwards. This runs
    against the SCRATCH data dir, so it leaks nothing into the baseline database."""
    suffix = f"UPG{int(time.time()) % 1000000}"
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Upgrade Probe {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"REG{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "create counterparty")

    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "facilityType": "WORKING_CAPITAL",
        "requestedAmount": 800_000_000, "currency": "INR", "tenorMonths": 36,
        "purpose": "Working capital", "collateralType": "PROPERTY",
        "collateralValue": 400_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "create application")["reference"]

    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": [_period("FY2024", 5e9), _period("FY2023", 4.5e9)]},
               actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm",
               actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"),
         "confirm rating")
    call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")

    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities")
    if not facs:
        fatal(f"no facility on {ref} — cannot drive a drawing-power assessment")
    fac = facs[0]["reference"]

    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
               {"daysPastDue": 0}, actor="credit.ops"), "register exposure")
    st, ecl = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ecl", actor="credit.ops")
    ecl = must(st, ecl, "compute ECL")

    st, dp = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power",
                  dict(DP_BODY, facilityRef=fac), actor="credit.ops")
    dp = must(st, dp, "compute drawing power")

    check("baseline lifecycle produced a booked exposure, an ECL row and a "
          "drawing-power assessment",
          dp.get("id") is not None and ecl.get("id") is not None,
          f"dp={dp.get('id')} ecl={ecl.get('id')}")
    note(f"probe deal {ref}, facility {fac}, dp#{dp.get('id')}, ecl#{ecl.get('id')}")
    return {"ref": ref, "facilityRef": fac, "dpId": dp.get("id"), "eclId": ecl.get("id"),
            "dp": dp, "ecl": ecl}


def assert_populated(ctx):
    """G2/G3 — the scratch database must really contain this run's rows before any
    probe touches it; an empty probe table would make the ALTER succeed for the wrong
    reason and turn this suite into the fresh-install test it exists to replace."""
    for probe in PROBES:
        path = probe_db(probe)
        if not path.is_file():
            fatal(f"{path} missing — the stack did not write to {WORK_DATA}")
        conn = connect(path)
        try:
            if not table_exists(conn, probe["table"]):
                fatal(f"table {probe['table']} absent from {path}; cannot establish an "
                      f"upgrade baseline")
            n, _ids = row_facts(conn, probe["table"])
            refcol = resolve_column(table_columns(conn, probe["table"]), "applicationReference")
            if refcol is None:
                fatal(f"{probe['table']} has no applicationReference column in {path}; "
                      f"the PROBES manifest is stale")
            mine = conn.execute(
                f'SELECT COUNT(*) FROM "{probe["table"]}" WHERE "{refcol["name"]}" = ?',
                (ctx["ref"],)).fetchone()[0]
            if n == 0 or mine == 0:
                fatal(f"{probe['table']} holds {n} row(s) ({mine} for {ctx['ref']}) — "
                      f"refusing to run an upgrade probe against an empty table.")
            check(f"{probe['table']} is POPULATED in the upgrade baseline "
                  f"({n} row(s), {mine} from this run)", True)
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 4. synthesise the previous schema
# ---------------------------------------------------------------------------
def downgrade_schema():
    """Drop each probe's columns from the populated scratch DB, so ddl-auto=update has
    to re-derive them over live rows. Returns {probe_key: {...}} for the probes that
    could be set up, and records a FAIL (never a silent skip) for those that could
    not."""
    dropped = {}
    for probe in PROBES:
        path = probe_db(probe)
        conn = connect(path, mode="rw")
        try:
            n, ids = row_facts(conn, probe["table"])
            if n == 0:
                fatal(f"{probe['table']} is empty at drop time — refusing to run a probe "
                      f"that would ALTER an empty table (gate G3)")
            idx = indexed_columns(conn, probe["table"])
            cols = table_columns(conn, probe["table"])

            # Candidates: every NOT NULL column declaring a DDL default (its author's
            # own promise that it is safe to add over live data), plus any pin.
            candidates, hazards = [], []
            for c in cols:
                if c["pk"] or _norm(c["name"]) in idx:
                    continue
                if c["notnull"] and c["dflt"] is not None:
                    candidates.append(c)
                elif c["notnull"]:
                    hazards.append(c)
            for pin in probe.get("pinned_columns", []):
                c = resolve_column(cols, pin)
                if c is None:
                    note(f"{probe['table']}.{pin}: pinned but not in the current schema "
                         f"— update the PROBES manifest")
                elif c["pk"] or _norm(c["name"]) in idx:
                    note(f"{probe['table']}.{c['name']}: pinned but primary-key/indexed, "
                         f"so SQLite cannot drop it — skipped")
                elif not any(x["name"] == c["name"] for x in candidates):
                    candidates.append(c)

            if hazards:
                note(f"{probe['table']}: {len(hazards)} NOT NULL column(s) carry NO DDL "
                     f"default and could NOT be re-added over live rows — "
                     + ", ".join(c["name"] for c in hazards[:12])
                     + (" ..." if len(hazards) > 12 else ""))
            if not candidates:
                check(f"{probe['table']} declares at least one NOT NULL column with a "
                      f"DDL default, so an additive migration to it can succeed over "
                      f"live data", False,
                      f"none of its {len(cols)} columns carries a DDL default. Every "
                      f"column this round added to it must declare one (e.g. "
                      f"@ColumnDefault(\"0\")) or `alter table {probe['table']} add "
                      f"column ... not null` will be refused by SQLite on any populated "
                      f"database. Stage B cannot probe this table.")
                continue

            facts = []
            for c in candidates:
                try:
                    conn.execute(f'ALTER TABLE "{probe["table"]}" DROP COLUMN "{c["name"]}"')
                    conn.commit()
                except sqlite3.Error as e:
                    note(f"{probe['table']}.{c['name']}: could not be dropped ({e}) "
                         f"— skipped")
                    continue
                if resolve_column(table_columns(conn, probe["table"]), c["name"]) is not None:
                    fatal(f"DROP COLUMN {probe['table']}.{c['name']} silently did nothing "
                          f"(gate G4)")
                facts.append(dict(c))
            if not facts:
                check(f"at least one column of {probe['table']} could be dropped to "
                      f"synthesise the previous schema", False,
                      "every candidate was rejected by SQLite; Stage B cannot probe "
                      "this table")
                continue
            dropped[probe["key"]] = {"probe": probe, "columns": facts,
                                     "pre_count": n, "pre_ids": ids}
            check(f"synthesised the previous schema: dropped {len(facts)} defaulted "
                  f"NOT NULL column(s) from {probe['table']} over {n} live row(s)", True)
            for f in facts:
                note(f"  must be re-derived: {describe_column(f)}")
        finally:
            conn.close()
    return dropped


def assert_columns_restored(dropped, label):
    archive = _ARCHIVES.get(label)
    for d in dropped.values():
        probe = d["probe"]
        conn = connect(probe_db(probe))
        try:
            cols = table_columns(conn, probe["table"])
            missing = [f["name"] for f in d["columns"] if resolve_column(cols, f["name"]) is None]
            log_hint = (f"{archive}/{probe['service']}.log" if archive
                        else f"/tmp/helix-{probe['service']}.log")
            check(f"[{label}] ddl-auto=update re-added all {len(d['columns'])} column(s) "
                  f"to {probe['table']} over {d['pre_count']} populated row(s)",
                  not missing,
                  f"still missing {missing} — see {log_hint} for the refused "
                  f"`alter table {probe['table']} add column ...`")
            # Carry the POST-migration default forward: the expected value on a
            # pre-existing row is whatever the re-derived column actually declares,
            # so @ColumnDefault("true") is honoured instead of assumed to be 0.
            for f in d["columns"]:
                c = resolve_column(cols, f["name"])
                f["post_dflt"] = c["dflt"] if c else None
                f["restored"] = c is not None
                if c is None or f["dflt"] is None:
                    continue
                # It had a DDL default before the downgrade. If Hibernate's ALTER
                # dropped it, every pre-existing row now holds SQL NULL behind a Java
                # primitive — the ALTER succeeded and the READ is what will break.
                check(f"[{label}] {probe['table']}.{c['name']} kept its DDL default "
                      f"through the re-add (an ALTER that drops it leaves old rows NULL "
                      f"behind a primitive)",
                      c["dflt"] is not None,
                      f"was DEFAULT {f['dflt']}, came back as {describe_column(c)}")
        finally:
            conn.close()


def assert_old_rows_intact(dropped, label):
    for d in dropped.values():
        probe = d["probe"]
        conn = connect(probe_db(probe))
        try:
            n, ids = row_facts(conn, probe["table"])
            lost = [i for i in d["pre_ids"] if i not in set(ids)]
            check(f"[{label}] pre-existing rows in {probe['table']} survived the upgrade "
                  f"({d['pre_count']} before, {n} after)",
                  n >= d["pre_count"] and not lost,
                  f"before={d['pre_count']} after={n} lost_ids={lost[:10]}")
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# exercise the endpoints that touch the migrated tables
# ---------------------------------------------------------------------------
def exercise(ctx, label, dropped=None):
    ref, fac = ctx["ref"], ctx["facilityRef"]
    dp_cols = (dropped or {}).get("drawing_power_assessments", {}).get("columns", [])

    # ---- READS FIRST. A pre-existing row is precisely the row that breaks when a
    #      newly added column is missing or lands NULL against a Java primitive; a
    #      fresh POST would hide that, so the GET must come before the write.
    st, hist = call("GET", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power")
    dp_read_ok = st == 200 and isinstance(hist, list)
    check(f"[{label}] GET drawing-power (READ over pre-existing rows) answers 200",
          dp_read_ok, f"HTTP {st} {str(hist)[:400]}")
    old = next((r for r in hist if r.get("id") == ctx["dpId"]), None) if dp_read_ok else None
    check(f"[{label}] the pre-existing drawing-power row (id={ctx['dpId']}) is still readable",
          old is not None,
          f"got ids {[r.get('id') for r in hist][:10] if dp_read_ok else str(hist)[:200]}")

    if dp_cols and old is None:
        note(f"[{label}] per-column checks on {len(dp_cols)} re-added drawing-power "
             f"column(s) are unreachable — the read above already failed")
    elif dp_cols:
        for f in dp_cols:
            allowed = acceptable_defaults(f.get("post_dflt", f.get("dflt")))
            v = jget(old, f["name"])
            check(f"[{label}] re-added {f['name']} reads its declared default "
                  f"{f.get('post_dflt', f.get('dflt'))!r} on the pre-existing row "
                  f"instead of erroring",
                  any(v == a for a in allowed), f"{f['name']}={v!r} allowed={allowed}")
    else:
        check(f"[{label}] the pre-existing drawing-power row round-trips its real inputs",
              old is not None and abs(num(old, "stock") - DP_BODY["stock"]) < 1.0
              and abs(num(old, "debtors") - DP_BODY["debtors"]) < 1.0
              and jget(old, "advisory") is True,
              f"stock={jget(old, 'stock')} debtors={jget(old, 'debtors')} "
              f"advisory={jget(old, 'advisory')}")

    st, ecl_now = call("GET", f"/portfolio/api/portfolio/exposures/{ref}/ecl/latest")
    check(f"[{label}] GET ecl/latest (READ over a pre-existing row on a second "
          f"migrated table) answers 200",
          st == 200 and isinstance(ecl_now, dict), f"HTTP {st} {str(ecl_now)[:400]}")

    # ---- WRITES. The classic symptom is a working SELECT and a failing INSERT (or the
    #      reverse), so a read-only probe would miss half the failure mode.
    st, dp2 = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power",
                   dict(DP_BODY, facilityRef=fac), actor="credit.ops")
    check(f"[{label}] POST drawing-power (WRITE through the migrated table) answers 200",
          st == 200 and isinstance(dp2, dict) and dp2.get("id") is not None,
          f"HTTP {st} {str(dp2)[:500]}")
    check(f"[{label}] the written row carries the posted borrowing base",
          abs(num(dp2, "stock") - DP_BODY["stock"]) < 1.0
          and abs(num(dp2, "debtors") - DP_BODY["debtors"]) < 1.0
          and abs(num(dp2, "creditors") - DP_BODY["creditors"]) < 1.0
          and jget(dp2, "advisory") is True,
          f"stock={jget(dp2, 'stock')} debtors={jget(dp2, 'debtors')} "
          f"creditors={jget(dp2, 'creditors')} advisory={jget(dp2, 'advisory')}")

    st, reg = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                   {"daysPastDue": 0}, actor="credit.ops")
    check(f"[{label}] POST register (WRITE on exposure_records) answers 200",
          st == 200 and isinstance(reg, dict), f"HTTP {st} {str(reg)[:400]}")
    st, ecl2 = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ecl", actor="credit.ops")
    check(f"[{label}] POST ecl (WRITE on ecl_results) answers 200",
          st == 200 and isinstance(ecl2, dict) and ecl2.get("id") is not None,
          f"HTTP {st} {str(ecl2)[:500]}")

    # ---- READ BACK what we just wrote: both paths over a row created against the
    #      migrated schema.
    st, hist2 = call("GET", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power")
    dp2_id = dp2.get("id") if isinstance(dp2, dict) else None
    fresh = next((r for r in hist2 if r.get("id") == dp2_id), None) \
        if st == 200 and isinstance(hist2, list) and dp2_id is not None else None
    check(f"[{label}] the just-written drawing-power row reads back with its real values",
          fresh is not None and abs(num(fresh, "stock") - DP_BODY["stock"]) < 1.0,
          f"HTTP {st} row={str(fresh)[:300]}")
    st, ecl3 = call("GET", f"/portfolio/api/portfolio/exposures/{ref}/ecl/latest")
    ecl2_id = ecl2.get("id") if isinstance(ecl2, dict) else None
    check(f"[{label}] the just-written ECL row reads back as the latest",
          st == 200 and ecl2_id is not None
          and (ecl3.get("id") if isinstance(ecl3, dict) else None) == ecl2_id,
          f"HTTP {st} {str(ecl3)[:200]} vs id {ecl2_id}")


# ---------------------------------------------------------------------------
# 6. forward-looking hazard inventory (diagnostic only — never fails the run)
# ---------------------------------------------------------------------------
def inventory():
    """Name the columns that WOULD break a future `ddl-auto=update` if they were newly
    added: NOT NULL, no DDL default, on a table that already carries rows. Purely
    informational, and defensively wrapped — a `database is locked` from a background
    sweep must never turn a clean upgrade into a reported failure."""
    try:
        risky, by_db = [], {}
        for db in sorted(WORK_DATA.glob("*.db")):
            try:
                conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            except sqlite3.Error as e:
                note(f"{db.name}: unreadable ({e})")
                continue
            try:
                conn.execute("PRAGMA busy_timeout=5000")
                tables = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                for t in tables:
                    try:
                        n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                        if n == 0:
                            continue
                        cols = table_columns(conn, t)
                    except sqlite3.Error:
                        continue
                    for c in cols:
                        if c["notnull"] and c["dflt"] is None and not c["pk"]:
                            risky.append((db.name, t, c["name"], c["type"], n))
                            by_db[db.name] = by_db.get(db.name, 0) + 1
            except sqlite3.Error as e:
                note(f"{db.name}: partial inventory ({e})")
            finally:
                conn.close()
        note(f"{len(risky)} NOT NULL / no-default column(s) sit on populated tables "
             f"across {len(by_db)} database(s). Each marks a table where adding a "
             f"further NOT NULL column WITHOUT a DDL default would be refused by "
             f"SQLite on any live database.")
        for dbname, count in sorted(by_db.items(), key=lambda kv: -kv[1])[:10]:
            note(f"  {dbname}: {count}")
        for probe in PROBES:
            here = [r for r in risky if r[0] == probe["db"] and r[1] == probe["table"]]
            if here:
                note(f"  on the probe table {probe['table']}: "
                     + ", ".join(f"{r[2]} {r[3]}" for r in here[:12])
                     + (" ..." if len(here) > 12 else ""))
    except Exception as e:                                  # diagnostic only
        note(f"hazard inventory skipped: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
def restore_stack():
    if not _STACK["ever_started"]:
        return                                              # nothing to put back
    if KEEP_STACK:
        note(f"HELIX_UPGRADE_KEEP_STACK set — leaving the stack on "
             f"{_STACK['data_dir']} for post-mortem; run `bash scripts/stop-all.sh` "
             f"when done")
        return
    if _STACK["data_dir"] == BASE_DATA:
        return
    stop_stack()
    if not _BASELINE_PREPOPULATED:
        note(f"stack stopped. The baseline {BASE_DATA} held no database before this "
             f"run, so it is left untouched rather than being seeded — start the stack "
             f"yourself with `bash scripts/run-all.sh` when you need it.")
        return
    print(f"\n  ..    restoring the stack on the baseline HELIX_DATA_DIR={BASE_DATA}")
    start_stack(BASE_DATA, "restore")
    note(f"stack restored on {BASE_DATA} (untouched by this run)")


def run():
    print("== 0. Harness self-test: is the SQLite failure class still real? ==")
    selftest_sqlite()

    print("\n== 1. Preconditions: the CURRENT build is packaged, the stack is stopped ==")
    require_jars()
    note(f"baseline (read-only) HELIX_DATA_DIR={BASE_DATA}")
    note(f"scratch data dir={WORK_DATA}   log archive={LOG_ARCHIVE_ROOT}")
    stop_stack()

    print("\n== 2. Establish a POPULATED database in the scratch dir ==")
    prepare_work_dir()
    start_stack(WORK_DATA, "seed")
    ctx = seed_lifecycle()
    stop_stack()
    assert_populated(ctx)

    print("\n== 3. Stage A: apply the CURRENT build over the POPULATED database ==")
    start_stack(WORK_DATA, "stage-A")
    assert_logs_fresh("stage-A")
    assert_no_ddl_failure("stage-A")
    assert_services_up("stage-A")
    exercise(ctx, "stage-A")

    print("\n== 4. Synthesise the PREVIOUS schema over the populated data ==")
    stop_stack()

    # ---------------------------------------------------------------- Stage B is RETIRED
    # Stage B synthesised the previous schema by DROPPING columns and then asserted that
    # `ddl-auto=update` re-added them. That capability is now deliberately GONE: Flyway owns the
    # schema and every service runs `ddl-auto: none`, so Hibernate issues no DDL at all and
    # nothing would re-add a dropped column. Running Stage B here would fail for the wrong
    # reason — reporting the intended design as a regression.
    #
    # Stage A above is unchanged and still valuable: it proves the CURRENT build applies over a
    # POPULATED database with no DDL failure and with reads AND writes still working, which is
    # exactly the upgrade smoke test that was missing when the R7 bug shipped.
    #
    # The behaviour Stage B used to approximate — "a schema change applies safely over live
    # rows, and an UNSAFE one is refused loudly" — is now asserted directly, and far more
    # sharply, by scripts/e2e_flyway_migration.py: it applies a real NOT NULL-with-default
    # migration over live rows, then proves a NOT NULL-without-default migration ABORTS STARTUP
    # instead of being logged at WARN and ignored. Run that harness for the migration contract.
    STAGE_B_RETIRED = True
    if STAGE_B_RETIRED:
        print("\n== 5. Stage B RETIRED — superseded by scripts/e2e_flyway_migration.py ==")
        note("Flyway now owns the schema (ddl-auto: none), so Hibernate no longer re-adds a "
             "dropped column and the drop/re-add probe no longer describes the system.")
        note("the migration contract is asserted by scripts/e2e_flyway_migration.py, which "
             "proves a bad migration ABORTS STARTUP rather than booting 'healthy' then 500ing.")
        dropped = None
    else:
        dropped = downgrade_schema()

    if STAGE_B_RETIRED:
        pass
    elif not dropped:
        print("\n== 5. Stage B SKIPPED — no probe table could be downgraded ==")
        note("the FAIL above states which table and why; Stage B is the reproduction "
             "of the shipped bug and cannot run without a downgradable probe")
    else:
        print("\n== 5. Stage B: apply the CURRENT build over the DOWNGRADED database ==")
        start_stack(WORK_DATA, "stage-B")
        assert_logs_fresh("stage-B")
        assert_no_ddl_failure("stage-B")
        assert_services_up("stage-B")
        assert_columns_restored(dropped, "stage-B")
        assert_old_rows_intact(dropped, "stage-B")
        exercise(ctx, "stage-B", dropped)

    print("\n== 6. Forward-looking hazard inventory (diagnostic) ==")
    inventory()


def main():
    global FAIL
    try:
        run()
    except Fatal as e:
        FAIL += 1
        print(f"\n  FAIL  harness precondition not met — refusing to report a green run "
              f"that proved nothing:\n        {e}")
    except Exception:
        FAIL += 1
        print("\n  FAIL  harness crashed:")
        traceback.print_exc()
    finally:
        try:
            restore_stack()
        except Exception as e:
            note(f"could not restore the stack: {type(e).__name__}: {e}")

    if _ARCHIVES:
        note("archived service logs: "
             + ", ".join(f"{k} -> {v}" for k, v in _ARCHIVES.items()))
    print(f"\n== Upgrade/migration e2e: {PASS} passed, {FAIL} failed ==")
    if PASS == 0 and FAIL == 0:
        print("  FAIL  no assertion ran at all — treating as a failure")
        sys.exit(1)
    sys.exit(0 if FAIL == 0 and PASS > 0 else 1)


if __name__ == "__main__":
    main()
