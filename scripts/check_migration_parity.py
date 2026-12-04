#!/usr/bin/env python3
"""
The twin rule between each data service's two Flyway lines (G1) — static, no database, no stack.

  python3 scripts/check_migration_parity.py          # exit 1 on any violation, naming each

For every data service:
  1. the Postgres line (db/migration-postgres) exists and starts with exactly ONE V<b>__postgres_baseline.sql;
  2. b is a version the SQLite line has (the baseline is the end shape of SQLite V1..b);
  3. every SQLite migration above b has a Postgres migration with the IDENTICAL version AND description
     (a migration that lands on one line only is the defect this check exists for);
  4. every Postgres migration other than the baseline has that SQLite twin;
  5. no Postgres migration sorts below the baseline;
  6. the committed baseline is still exactly what scripts/pg_twin_baseline.py renders from SQLite V1..b (a hand edit
     of the generated file, or of a SQLite migration at or below b after the baseline was cut, fails here).

The same rule runs inside every service at startup on the postgres profile (com.helix.common.db.MigrationParity),
which refuses to boot on a violation, and as the first section of scripts/e2e_postgres_profile.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _migration_lines as ml  # noqa: E402
import pg_twin_baseline as gen  # noqa: E402


def check(svc):
    problems = []
    sq = ml.migrations(ml.sqlite_dir(svc))
    pg = ml.migrations(ml.postgres_dir(svc))
    if not pg:
        return [f"{svc}: no Postgres line at {os.path.relpath(ml.postgres_dir(svc), ml.ROOT)}"]
    baselines = [m for m in pg if m[1] == ml.BASELINE_DESC]
    if len(baselines) != 1:
        return [f"{svc}: the Postgres line must start with exactly one V<b>__{ml.BASELINE_DESC}.sql (found "
                f"{len(baselines)})"]
    b = baselines[0][0]
    bk = ml.version_key(b)
    sq_versions = {v: d for v, d, _ in sq}
    if b not in sq_versions:
        problems.append(f"{svc}: baseline V{b} names no SQLite migration (it must be the SQLite tip it was cut at)")
    if pg[0][0] != b:
        problems.append(f"{svc}: V{pg[0][0]} sorts below the baseline V{b} on the Postgres line")
    pg_rest = {v: d for v, d, _ in pg if d != ml.BASELINE_DESC}
    for v, d, f in sq:
        if ml.version_key(v) <= bk:
            continue
        if v not in pg_rest:
            problems.append(f"{svc}: SQLite {f} has no Postgres twin — add db/migration-postgres/V{v}__{d}.sql "
                            "with the same change in PostgreSQL's dialect")
        elif pg_rest[v] != d:
            problems.append(f"{svc}: V{v} is '{d}' on SQLite but '{pg_rest[v]}' on Postgres")
    for v, d in pg_rest.items():
        if v not in sq_versions:
            problems.append(f"{svc}: Postgres V{v}__{d}.sql has no SQLite twin")
        elif ml.version_key(v) <= bk:
            problems.append(f"{svc}: Postgres V{v} is at or below the baseline V{b}")
    try:
        _, text = gen.render_upto(svc, b)
        path = gen.target(svc, b)
        if open(path, encoding="utf-8").read() != text:
            problems.append(f"{svc}: {os.path.relpath(path, ml.ROOT)} differs from a fresh render of SQLite V1..V{b}"
                            " (a generated baseline is never hand-edited, and SQLite migrations at or below it are "
                            "never changed)")
    except Exception as e:  # noqa: BLE001 — reported, not raised
        problems.append(f"{svc}: could not render the baseline from SQLite V1..V{b}: {e}")
    return problems


def main():
    all_problems = []
    for svc in ml.DATA_SERVICES:
        p = check(svc)
        pg = ml.migrations(ml.postgres_dir(svc))
        sq = ml.migrations(ml.sqlite_dir(svc))
        status = "OK" if not p else f"{len(p)} problem(s)"
        print(f"  {svc:13s} sqlite {len(sq):3d} migrations (tip V{sq[-1][0] if sq else '-'}) | postgres "
              f"{len(pg):3d} (baseline V{next((v for v, d, _ in pg if d == ml.BASELINE_DESC), '-')}) | {status}")
        all_problems += p
    for p in all_problems:
        print("  FAIL  " + p)
    print(f"\nmigration parity: {'OK' if not all_problems else str(len(all_problems)) + ' violation(s)'}")
    return 1 if all_problems else 0


if __name__ == "__main__":
    sys.exit(main())
