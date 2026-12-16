#!/usr/bin/env python3
"""Verify V2 over LIVE ROWS — the path a fresh-stack run cannot see.

Takes the populated limit.db the suite just produced, reverses it to the PRE-migration V1 shape
(drop revolving_source, drop the Flyway history so baseline-on-migrate stamps V1 without executing
it), boots limit-service against that copy on a spare port, and checks that:

  * every row survives with its id and its `revolving` value byte-identical,
  * level 0 rows are backfilled to NOT_A_LINE (derivable, definitional),
  * level > 0 rows read 'UNKNOWN' — no back-dated confidence,
  * the live API serves them, with revolvingDetermined false for a legacy product line,
  * every index on limit_nodes is still there (an ADD COLUMN must not touch them),
  * and the HEADROOM RATCHET holds on the one shape only a migrated database can express: a legacy
    'UNKNOWN' line carrying revolving = TRUE is never flipped to false by a governed NON_REVOLVING
    answer (that would move an already-drawn line onto the never-decreasing cumulativeDrawn), the
    refusal is reported by node, and the same answer IS adopted where it costs no headroom.

A FRESH-STACK regression cannot see any of this — it applies the migration to empty tables — which
is exactly why CLAUDE.md requires a migration that touches an existing table to be run against rows
before it counts as verified. This is the R10-L instance of that rule; the generic ADD COLUMN
contract (NOT NULL-with-default applies, NOT NULL-without-default ABORTS startup) is
scripts/e2e_flyway_migration.py.

How to run — needs a POPULATED ./data/limit.db, so drive a suite against a live stack first:

    bash scripts/run-all.sh
    python3 scripts/e2e_facility_alias_resolution.py
    python3 scripts/e2e_r10l_revolving_migration.py     # boots its own copy on :8188

It never touches ./data: it works on a copy under $R10L_WORK_DIR (default /tmp/helix-r10l-premig).
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = f"{ROOT}/data/limit.db"
WORK = os.environ.get("R10L_WORK_DIR", "/tmp/helix-r10l-premig")
PORT = 8188
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def fatal(msg):
    print("  ERROR " + msg)
    sys.exit(1)


if not os.path.exists(SRC):
    fatal("no populated data/limit.db — run the suite against a live stack first")

shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)
db = f"{WORK}/limit.db"
shutil.copy(SRC, db)

c = sqlite3.connect(db)
before = {r[0]: r for r in c.execute(
    "select id, reference, level, revolving, revolving_source, outstanding, cumulative_drawn,"
    " base_amount, code, product_type, status from limit_nodes")}
idx_before = sorted(r[0] for r in c.execute(
    "select name from sqlite_master where type='index' and tbl_name='limit_nodes' and name is not null"))
if not before:
    fatal("the copied limit.db has no limit_nodes rows — nothing to verify over")

# Manufacture the one legacy shape that only a MIGRATED database can have, so the headroom ratchet
# is tested rather than assumed. V2 backfills 'UNKNOWN' onto every level > 0 row, and such a row
# may well carry revolving = TRUE — set by a lookup, or by a human on an addChild request before
# EXPLICIT existed to record that. Re-resolving it against a governed NON_REVOLVING answer would
# move an already-drawn line onto the never-decreasing cumulativeDrawn and strand live headroom, so
# the sweep must REFUSE it. Both cases are set up inside ONE application, so a single sweep covers
# them:
#   MISFLAGGED — governed NON_REVOLVING, revolving forced TRUE and a drawn balance: must be REFUSED.
#   AGREEING   — governed (either way), revolving left FALSE: must be ADOPTED, taking no headroom.
CONFIG = os.environ.get("CONFIG_SERVICE_URL", "http://localhost:8081")
try:
    with urllib.request.urlopen(f"{CONFIG}/api/masters/FACILITY_MASTER", timeout=15) as r:
        master_rows = json.loads(r.read().decode())
except Exception as e:                                      # noqa: BLE001
    fatal(f"config-service at {CONFIG} must be up: the ratchet block needs the governed "
          f"FACILITY_MASTER to know which answer re-resolution will reach ({e})")
GOVERNED = {}
for row in master_rows if isinstance(master_rows, list) else []:
    jur = (row.get("jurisdiction") or "").strip()
    payload = row.get("payload")
    if jur or not isinstance(payload, dict) or not payload.get("type"):
        continue                                            # unscoped rows only, as IN-RBI deals see
    GOVERNED[str(row.get("recordKey")).upper()] = str(payload["type"]).upper()

by_app = {}
for row in c.execute("select id, reference, application_ref, product_type from limit_nodes "
                     "where level > 0 and application_ref is not null"):
    by_app.setdefault(row[2], []).append(row)
MISFLAGGED = AGREEING = None
for app, rows in by_app.items():
    non_rev = [r for r in rows if GOVERNED.get((r[3] or "").upper()) == "NON_REVOLVING"]
    others = [r for r in rows if GOVERNED.get((r[3] or "").upper()) and r not in non_rev[:1]]
    if non_rev and others:
        MISFLAGGED, AGREEING = non_rev[0], others[0]
        break
if MISFLAGGED is None:
    fatal("no application in the populated db has both a governed NON_REVOLVING line and another "
          "governed line — cannot exercise the ratchet")
c.execute("UPDATE limit_nodes SET revolving = 1, cumulative_drawn = 3000000, outstanding = 0 "
          "WHERE id = ?", (MISFLAGGED[0],))
c.execute("UPDATE limit_nodes SET revolving = 0 WHERE id = ?", (AGREEING[0],))
c.commit()
RATCHET_APP = MISFLAGGED[2]
before = {r[0]: r for r in c.execute(
    "select id, reference, level, revolving, revolving_source, outstanding, cumulative_drawn,"
    " base_amount, code, product_type, status from limit_nodes")}
MISFLAGGED, AGREEING = before[MISFLAGGED[0]], before[AGREEING[0]]
print(f"== ratchet fixture: app {RATCHET_APP} — MISFLAGGED {MISFLAGGED[1]} ({MISFLAGGED[9]}, "
      f"governed NON_REVOLVING, forced revolving=true), AGREEING {AGREEING[1]} ({AGREEING[9]}) ==")

# Reverse to the PRE-migration shape.
c.execute("ALTER TABLE limit_nodes DROP COLUMN revolving_source")
c.execute("DROP TABLE flyway_schema_history")
c.commit()
cols = [r[1] for r in c.execute("PRAGMA table_info(limit_nodes)")]
if "revolving_source" in cols:
    fatal("could not reverse the column out — this SQLite lacks DROP COLUMN")
c.close()
print(f"== pre-migration V1 database prepared: {len(before)} limit_nodes rows, "
      f"{len(idx_before)} indexes ==")

env = dict(os.environ, HELIX_DATA_DIR=WORK, SERVER_PORT=str(PORT))
log = open(f"{WORK}/boot.log", "w")
proc = subprocess.Popen(["java", "-jar", f"{ROOT}/limit-service/target/limit-service.jar"],
                        env=env, stdout=log, stderr=subprocess.STDOUT)
try:
    up = False
    for _ in range(60):
        time.sleep(2)
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"http://localhost:{PORT}/actuator/health", timeout=5) as r:
                if r.status == 200:
                    up = True
                    break
        except Exception:
            pass
    check("limit-service BOOTS against a populated V1 database — the migration applies over live "
          "rows instead of aborting startup", up,
          f"exit={proc.poll()} (see {WORK}/boot.log)")
    if not up:
        print(open(f"{WORK}/boot.log").read()[-3000:])
        sys.exit(1)

    c = sqlite3.connect(db)
    hist = list(c.execute("select version, success from flyway_schema_history order by installed_rank"))
    # Asserted as a SHAPE, not as a fixed list. The properties that matter on the adopted
    # deployment path are: V1 is stamped first (baseline-on-migrate, never executed -- executing
    # it over live rows would be the disaster this harness exists to rule out), everything above
    # V1 is applied, and every applied migration SUCCEEDED. Pinning the exact list made the
    # harness fail the moment limit-service legitimately gained another migration above V2
    # (V2.5), which is a change to the service, not a regression in the adopted-upgrade path --
    # and a harness that cannot tell those apart stops being evidence about either.
    versions = [v for v, _ in hist]
    check("Flyway baselined at V1 WITHOUT executing it, then applied every migration above it",
          len(hist) >= 2 and versions[0] == "1" and all(ok == 1 for _, ok in hist)
          and "2" in versions
          and versions == sorted(versions, key=lambda v: [int(p) for p in v.split(".")]),
          str(hist))

    after = {r[0]: r for r in c.execute(
        "select id, reference, level, revolving, revolving_source, outstanding, cumulative_drawn,"
        " base_amount, code, product_type, status from limit_nodes")}
    check("every row survived with its ID — an ADD COLUMN never rewrites the table, so no id can move",
          sorted(after) == sorted(before), f"{len(before)} -> {len(after)}")
    unchanged = all(
        after[i][:4] == before[i][:4] and after[i][5:] == before[i][5:] for i in before if i in after)
    check("every pre-existing column of every row is BYTE-IDENTICAL, `revolving` included — the "
          "migration adds provenance and moves no value",
          unchanged,
          str([(i, before[i], after[i]) for i in before
               if i in after and (after[i][:4] != before[i][:4] or after[i][5:] != before[i][5:])][:2]))

    roots = [r for r in after.values() if r[2] == 0]
    lines = [r for r in after.values() if r[2] > 0]
    check("every LEGACY OBLIGOR ROOT is backfilled to NOT_A_LINE — derivable from level 0 and "
          "definitional, so a pre-migration root is not flagged as an unresolved product forever",
          roots and all(r[4] == "NOT_A_LINE" for r in roots),
          str(sorted({r[4] for r in roots})))
    check("every LEGACY PRODUCT LINE reads 'UNKNOWN' — their provenance was never recorded and the "
          "migration does not back-date a confidence nobody has",
          lines and all(r[4] == "UNKNOWN" for r in lines),
          str(sorted({r[4] for r in lines})))

    idx_after = sorted(r[0] for r in c.execute(
        "select name from sqlite_master where type='index' and tbl_name='limit_nodes' and name is not null"))
    check("every index on limit_nodes is still present (the reason an ADD COLUMN was chosen over a "
          "table REBUILD, which drops them all)",
          idx_after == idx_before, f"{idx_before} -> {idx_after}")

    hw = list(c.execute("select max(id) from limit_nodes"))[0][0]
    check("the id high-water mark is intact", hw == max(before), f"{max(before)} -> {hw}")
    c.close()

    # The live API over migrated rows.
    ref = next(r[1] for r in lines)
    with urllib.request.urlopen(f"http://localhost:{PORT}/api/limits/line/{ref}", timeout=15) as r:
        node = json.loads(r.read().decode())
    check("the live API serves a MIGRATED legacy product line and reports it as NOT a determination "
          "— which is the truthful reading of a row written before the column existed",
          node.get("revolvingSource") == "UNKNOWN" and node.get("revolvingDetermined") is False,
          str({k: node.get(k) for k in ("revolvingSource", "revolvingDetermined")}))
    root_ref = next(r[1] for r in roots)
    with urllib.request.urlopen(f"http://localhost:{PORT}/api/limits/line/{root_ref}", timeout=15) as r:
        rnode = json.loads(r.read().decode())
    check("…and a migrated obligor ROOT reads NOT_A_LINE / determined through the same API",
          rnode.get("revolvingSource") == "NOT_A_LINE"
          and rnode.get("revolvingDetermined") is True,
          str({k: rnode.get(k) for k in ("revolvingSource", "revolvingDetermined")}))

    # ---- the HEADROOM RATCHET, on the only database shape that can express it ----
    req = urllib.request.Request(
        f"http://localhost:{PORT}/api/limits/by-application/{RATCHET_APP}/revolving/reresolve",
        data=b"", method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", "credit.ops")
    with urllib.request.urlopen(req, timeout=30) as r:
        rr = json.loads(r.read().decode())
    check("re-resolution ran over the MIGRATED tree and read the governed master",
          rr.get("facilityMasterRead") is True, str(rr))

    c = sqlite3.connect(db)
    post = {r[0]: r for r in c.execute(
        "select id, reference, level, revolving, revolving_source, outstanding, cumulative_drawn,"
        " base_amount, code, product_type, status from limit_nodes")}
    c.close()
    mis = post[MISFLAGGED[0]]
    check("THE RATCHET: a legacy UNKNOWN line carrying revolving = TRUE is NOT flipped to false by "
          "the governed NON_REVOLVING answer — that adoption would move an already-drawn line onto "
          "the never-decreasing cumulativeDrawn and strand live headroom in one unreviewed call",
          mis[3] == 1 and mis[4] == "UNKNOWN",
          f"revolving={mis[3]} source={mis[4]}")
    check("…and the refusal is REPORTED, naming the node, so a named human can decide it rather "
          "than the sweep deciding silently",
          any(MISFLAGGED[1] in x for x in rr.get("refusedHeadroomReducing") or []),
          str(rr.get("refusedHeadroomReducing")))
    agree = post[AGREEING[0]]
    agree_governed = GOVERNED.get((AGREEING[9] or "").upper())
    check("the ratchet is a guard, not a freeze: a legacy UNKNOWN line reading FALSE takes the "
          f"governed answer in full ({AGREEING[9]} is {agree_governed}) and gains real "
          "FACILITY_MASTER provenance — such an adoption either leaves the measure alone or moves "
          "it onto `outstanding`, so it can only ever give headroom back",
          agree[4] == "FACILITY_MASTER"
          and agree[3] == (1 if agree_governed == "REVOLVING" else 0)
          and any(AGREEING[1] in x for x in rr.get("changes") or []),
          f"revolving={agree[3]} source={agree[4]} governed={agree_governed} "
          f"changes={rr.get('changes')}")
    ratcheted = [(i, before[i][3], post[i][3]) for i in before
                 if i in post and before[i][3] == 1 and post[i][3] == 0]
    check("across the WHOLE migrated tree, not one node moved from revolving TRUE to FALSE — "
          "re-resolution can only ever restore headroom, never take it",
          not ratcheted, str(ratcheted))

    boot = open(f"{WORK}/boot.log").read()
    check("startup logged no DDL / schema-migration failure and the schema self-check passed",
          "Cannot add a NOT NULL column" not in boot
          and "duplicate column" not in boot
          and "schema self-check" in boot and "OK" in boot,
          [l for l in boot.splitlines() if "self-check" in l or "Cannot add" in l][:2])
finally:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()
    log.close()

print(f"\n== V2 over live rows: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
