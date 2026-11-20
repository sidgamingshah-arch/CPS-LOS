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
"""
import glob, json, os, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.request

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
