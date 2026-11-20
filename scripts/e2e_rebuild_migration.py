#!/usr/bin/env python3
"""
Table-REBUILD migration safety (standalone — NOT registered in run_regression.py).

scripts/e2e_flyway_migration.py covers the ADD COLUMN shape. This covers the other, riskier
shape — the create-copy-drop-rename REBUILD that SQLite forces on you whenever a migration must
RELAX a NOT NULL, because SQLite has no `ALTER TABLE ... ALTER COLUMN`.

WHY THIS EXISTS. origination-service V2 rebuilds two POPULATED tables (`collaterals` and
`collateral_revaluations`) to make `application_id` / `application_reference` nullable, and then
backfills the new obligor-anchor columns from the owning application. Its header claims "every row
is copied verbatim — ids included". The full regression is a FRESH stack, so it applies V2 to EMPTY
tables: the INSERT..SELECT, the backfill UPDATE and the id/rowid high-water mark are all completely
unexercised there. A dropped column, a mis-ordered SELECT, a lost index or a reset id sequence would
be invisible — and silent data loss on a customer's populated database is the worst failure this
platform has.

WHAT IT PROVES, against a database built at V1 and filled with rows BEFORE V2 ever runs:
  1. the service starts, Flyway adopts V1 as a BASELINE and applies V2 (the real upgrade path)
  2. every pre-existing row survives, with every V1 column value and its id byte-identical
  3. the NOT NULL really was relaxed — an obligor-level holding inserts through the live API
  4. the backfill is derived, not invented: it populates from the owning application and leaves a
     row whose application cannot be resolved NULL
  5. indexes are back, the new tables exist, and the id sequence continues rather than restarting

Run standalone (the main stack may stay up — this boots its own instance on a spare port):
    python3 scripts/e2e_rebuild_migration.py
"""
import json, os, shutil, sqlite3, subprocess, sys, time, urllib.error, urllib.request


import os
def _free_port():
    """An OS-assigned free port. 8091-8093 and 8101-8110 now belong to the built-in modules
    (FinExtract, AI CAM, Auto-scoring), so a fixed alt port collides with a running module."""
    import socket as _s
    with _s.socket(_s.AF_INET, _s.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SVC = "origination-service"
PORT = int(os.environ.get("HELIX_REBUILD_PORT", "0")) or _free_port()  # never a stack or module port
SCRATCH = "/tmp/helix-rebuild-probe"
DATADIR = f"{SCRATCH}/data"
DB = f"{DATADIR}/origination.db"
V1 = f"{ROOT}/{SVC}/src/main/resources/db/migration/V1__baseline_schema.sql"
PASS = FAIL = 0

# The V1 column list of each rebuilt table — what MUST survive verbatim.
V1_COLLATERAL_COLS = ["id", "application_id", "collateral_type", "created_at", "description",
                      "facility_id", "haircut", "instrument_quantity", "instrument_ref", "location",
                      "market_value", "owner", "perfection_date", "perfection_status", "updated_at",
                      "valuation_date", "valuation_source"]
V1_REVAL_COLS = ["id", "alert_severity", "application_reference", "collateral_id", "confirm_status",
                 "created_at", "drawn_exposure", "effective_date", "instrument_ref", "ltv_after",
                 "ltv_before", "ltv_breached", "ltv_threshold", "new_market_value", "note",
                 "observation_as_of", "observed_unit", "observed_unit_value", "previous_market_value",
                 "reviewed_at", "reviewed_by", "source_payload_version", "source_reference",
                 "source_system", "source_vendor", '"trigger"', "triggered_by"]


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
    print(f"\n== rebuild migration safety: {PASS} passed, {FAIL + 1} failed ==")
    sys.exit(1)


def health(timeout):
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


def api(method, path, body=None, actor="migration.probe"):
    url = f"http://localhost:{PORT}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


def rows(sql, params=()):
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        return c.execute(sql, params).fetchall()
    finally:
        c.close()


def table_info(table):
    return {r[1]: {"notnull": r[3], "dflt": r[4]} for r in rows(f"PRAGMA table_info({table})")}


print("== 0. Build a database at V1 ONLY, with no Flyway history (an adopted deployment) ==")
shutil.rmtree(SCRATCH, ignore_errors=True)
os.makedirs(DATADIR, exist_ok=True)
if not os.path.exists(V1):
    fatal(f"missing {V1}")
if not os.path.exists(f"{ROOT}/{SVC}/target/{SVC}.jar"):
    fatal(f"{SVC}.jar not built — run: mvn -q -pl {SVC} -am package -DskipTests")
con = sqlite3.connect(DB)
con.executescript(open(V1).read())
con.commit()
hist_tables = [r[0] for r in con.execute(
    "select name from sqlite_master where type='table' and name='flyway_schema_history'")]
check("the scratch database has the V1 schema and NO Flyway history (baseline-on-migrate path)",
      not hist_tables and con.execute(
          "select count(*) from sqlite_master where type='table' and name='collaterals'"
      ).fetchone()[0] == 1, str(hist_tables))
check("collaterals.application_id starts NOT NULL, as V1 declares it",
      [r for r in con.execute("PRAGMA table_info(collaterals)") if r[1] == "application_id"][0][3] == 1)

print("\n== 1. Fill it with rows BEFORE V2 ever runs — that is the whole point ==")
# Two real applications plus a collateral pointing at an application that no longer exists, so the
# backfill has something it must REFUSE to invent.
con.executemany(
    "insert into loan_applications (id, collateral_value, counterparty_id, counterparty_name, "
    "counterparty_ref, currency, facility_type, jurisdiction, purpose, reference, requested_amount, "
    "secured, segment, spread_confirmed, status, tenor_months, sector) values "
    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    [(1, 50_000_000.0, 11, "Aurora Steel Pvt Ltd", "CP-AUR-1", "INR", "TERM_LOAN", "IN-RBI",
      "capex", "APP-REBUILD-1", 200_000_000.0, 1, "MID_CORPORATE", 1, "SANCTIONED", 60, "MANUFACTURING"),
     (2, 0.0, 12, "Bhaskar Logistics Ltd", "CP-BHA-2", "INR", "WORKING_CAPITAL", "IN-RBI",
      "wc", "APP-REBUILD-2", 90_000_000.0, 0, "SME", 0, "UNDER_REVIEW", 12, "SERVICES")])
# Awkward-on-purpose values: a quote, a unicode name, NULLs in every nullable column, a float that
# must not be re-rounded, and a 0.0 that must not become NULL.
con.executemany(
    "insert into collaterals (id, application_id, collateral_type, created_at, description, "
    "facility_id, haircut, instrument_quantity, instrument_ref, location, market_value, owner, "
    "perfection_date, perfection_status, updated_at, valuation_date, valuation_source) values "
    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    [(1, 1, "PROPERTY", "2026-01-02T03:04:05Z", "Plant & machinery, O'Brien's yard — Pune",
      7, 0.35, None, None, "Pune", 123_456_789.55, "Promoter", "2026-02-01", "PERFECTED",
      "2026-03-01T00:00:00Z", "2026-01-15", "Knight & Co"),
     (2, 1, "RECEIVABLES", None, "Book debts — शाखा Mumbai", None, 0.0, 1234.5, "INSTR-9",
      None, 0.0, None, None, "IN_PROGRESS", None, None, None),
     (3, 2, "EQUITY_LISTED", "2026-04-05T06:07:08Z", "Listed equity pledge", None, 0.5,
      10_000.0, "NSE:ABC", "Mumbai", 7_500_000.25, "Corporate", None, "IN_PROGRESS", None,
      "2026-04-01", "Exchange feed"),
     # application_id 999 does not exist: the backfill MUST leave this row's obligor NULL.
     (4, 999, "CASH", None, "Orphaned deal-scoped collateral", None, 0.0, None, None, None,
      1_000_000.0, None, None, "PERFECTED", None, None, None)])
con.executemany(
    'insert into collateral_revaluations (id, alert_severity, application_reference, collateral_id, '
    'confirm_status, created_at, drawn_exposure, effective_date, instrument_ref, ltv_after, '
    'ltv_before, ltv_breached, ltv_threshold, new_market_value, note, observation_as_of, '
    'observed_unit, observed_unit_value, previous_market_value, reviewed_at, reviewed_by, '
    'source_payload_version, source_reference, source_system, source_vendor, "trigger", '
    'triggered_by) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
    [(1, "WARN", "APP-REBUILD-1", 1, "APPLIED", "2026-05-01T00:00:00Z", 80_000_000.0, "2026-05-01",
      None, 0.64, 0.60, 0, 0.80, 125_000_000.0, "periodic", None, None, None, 123_456_789.55,
      "2026-05-02T00:00:00Z", "checker.user", None, None, None, None, "PERIODIC", "maker.user"),
     (2, None, "APP-REBUILD-2", 3, "PENDING", None, 5_000_000.0, None, "NSE:ABC", 0.70, 0.66, 1,
      0.65, 7_000_000.0, None, "2026-06-01", "PRICE", 750.5, 7_500_000.25, None, None, "v1",
      "MD-FEED-1", "MARKET_DATA", "Refinitiv", "MARKET_DATA", "feed")])
con.commit()

before_collaterals = con.execute(
    f"select {', '.join(V1_COLLATERAL_COLS)} from collaterals order by id").fetchall()
before_revals = con.execute(
    f"select {', '.join(V1_REVAL_COLS)} from collateral_revaluations order by id").fetchall()
con.close()
note(f"seeded {len(before_collaterals)} collateral row(s) and {len(before_revals)} revaluation row(s) "
     f"at V1")
check("the tables to be rebuilt are POPULATED (an empty rebuild proves nothing)",
      len(before_collaterals) == 4 and len(before_revals) == 2,
      f"{len(before_collaterals)} / {len(before_revals)}")

print("\n== 2. Boot the real service against it — Flyway baselines V1 and applies the real V2 ==")
env = dict(os.environ)
env["SERVER_PORT"] = str(PORT)
env["HELIX_DATA_DIR"] = DATADIR
log_path = f"{SCRATCH}/boot.log"
log = open(log_path, "w")
proc = subprocess.Popen(["java", "-jar", f"{ROOT}/{SVC}/target/{SVC}.jar"],
                        stdout=log, stderr=subprocess.STDOUT, cwd=ROOT, env=env)
up = health(150)
try:
    check("the service STARTS with the rebuild applied over live rows", up,
          f"never became healthy — see {log_path}")
    if not up:
        proc.kill()
        fatal(f"cannot assert anything further; see {log_path}")

    hist = rows("select version, type, success from flyway_schema_history order by installed_rank")
    check("V1 was adopted as a BASELINE (not re-executed over the existing schema)",
          any(v == "1" and t == "BASELINE" for v, t, _ in hist), str(hist))
    check("V2 applied and succeeded", any(v == "2" and s == 1 for v, _, s in hist), str(hist))
    check("no migration failed", all(s == 1 for *_, s in hist), str(hist))

    print("\n== 3. Every pre-existing row survived the drop-and-rename, byte-identical ==")
    after_collaterals = rows(f"select {', '.join(V1_COLLATERAL_COLS)} from collaterals order by id")
    after_revals = rows(f"select {', '.join(V1_REVAL_COLS)} from collateral_revaluations order by id")
    check("collaterals: row count unchanged",
          len(after_collaterals) == len(before_collaterals),
          f"{len(before_collaterals)} -> {len(after_collaterals)}")
    check("collaterals: every V1 column of every row is byte-identical, ids included",
          after_collaterals == before_collaterals,
          next((f"row {i}: {b} != {a}" for i, (b, a) in
                enumerate(zip(before_collaterals, after_collaterals)) if b != a), ""))
    check("collateral_revaluations: row count unchanged",
          len(after_revals) == len(before_revals),
          f"{len(before_revals)} -> {len(after_revals)}")
    check("collateral_revaluations: every V1 column of every row is byte-identical, ids included",
          after_revals == before_revals,
          next((f"row {i}: {b} != {a}" for i, (b, a) in
                enumerate(zip(before_revals, after_revals)) if b != a), ""))
    check('the quoted `trigger` column kept its name and its values (a SQLite keyword survived)',
          [r[0] for r in rows('select "trigger" from collateral_revaluations order by id')]
          == ["PERIODIC", "MARKET_DATA"], "")

    print("\n== 4. The NOT NULL really was relaxed, and the new shape is what the entity expects ==")
    ci = table_info("collaterals")
    ri = table_info("collateral_revaluations")
    check("collaterals.application_id is now NULLABLE", ci["application_id"]["notnull"] == 0,
          str(ci.get("application_id")))
    check("collateral_revaluations.application_reference is now NULLABLE",
          ri["application_reference"]["notnull"] == 0, str(ri.get("application_reference")))
    for col in ("counterparty_ref", "counterparty_name", "jurisdiction", "currency",
                "insurance_policy_ref", "climate_physical_band", "climate_confirmed_by"):
        check(f"collaterals.{col} was added and is nullable (safe on a populated table)",
              col in ci and ci[col]["notnull"] == 0, str(ci.get(col)))

    print("\n== 5. The backfill is DERIVED, never invented ==")
    back = {r[0]: (r[1], r[2]) for r in
            rows("select id, counterparty_ref, counterparty_name from collaterals order by id")}
    check("a deal-scoped row inherited its obligor from the owning application",
          back[1] == ("CP-AUR-1", "Aurora Steel Pvt Ltd") and back[3] == ("CP-BHA-2", "Bhaskar Logistics Ltd"),
          str(back))
    check("a row whose application cannot be resolved is left NULL, not guessed",
          back[4] == (None, None), str(back[4]))

    print("\n== 6. Indexes are back and the new tables exist ==")
    idx = {r[0] for r in rows("select name from sqlite_master where type='index'")}
    for want in ("idx_collateral_app", "idx_collateral_facility", "idx_collateral_cp",
                 "idx_reval_collateral"):
        check(f"index {want} exists after the rebuild (DROP TABLE took the originals with it)",
              want in idx, str(sorted(i for i in idx if 'col' in i)))
    tabs = {r[0] for r in rows("select name from sqlite_master where type='table'")}
    for want in ("collateral_allocations", "collateral_cash_margins", "collateral_monitoring_items"):
        check(f"new table {want} created", want in tabs, "")
    check("the temporary rebuild tables were renamed away, not left behind",
          "collaterals_r9h" not in tabs and "collateral_revaluations_r9h" not in tabs, str(sorted(tabs)))

    print("\n== 7. The relaxed column WORKS through the live API, and the id sequence continues ==")
    max_before = max(r[0] for r in before_collaterals)
    st, holding = api("POST", "/api/collateral-journey/holdings", {
        "counterpartyRef": "CP-AUR-1", "counterpartyName": "Aurora Steel Pvt Ltd",
        "jurisdiction": "IN-RBI", "collateralType": "PROPERTY",
        "description": "Obligor-level holding created AFTER the rebuild",
        "marketValue": 10_000_000.0, "haircut": 0.4, "currency": "INR",
        "perfectionStatus": "IN_PROGRESS"}, actor="collateral.analyst")
    check("an obligor-level holding (application_id NULL) inserts through the live API — the "
          "relaxed NOT NULL is real, not merely declared",
          st == 200 and isinstance(holding, dict) and holding.get("applicationId") is None,
          f"{st} {holding}")
    if st == 200 and isinstance(holding, dict):
        new_id = holding.get("id")
        check("the id sequence CONTINUED from the copied high-water mark rather than restarting "
              "(a restart would collide with a surviving row)",
              isinstance(new_id, int) and new_id > max_before, f"max before={max_before} new={new_id}")
        check("creating it did not disturb any pre-existing row",
              rows(f"select {', '.join(V1_COLLATERAL_COLS)} from collaterals "
                   f"where id <= {max_before} order by id") == before_collaterals, "")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except Exception:
        proc.kill()
    log.close()

print(f"\n== rebuild migration safety: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
