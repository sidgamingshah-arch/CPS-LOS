#!/usr/bin/env python3
"""Upgrade a database's schema, or show what upgrading would do.

    python3 scripts/migrate.py --db var/workbench.db --dry-run
    python3 scripts/migrate.py --db var/workbench.db

A file database is copied beside itself before anything runs. DDL inside a
transaction is mostly safe in sqlite, but "mostly" is the wrong standard for a
database of published ratings that cannot be re-derived.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import db, migrate as migrations                       # noqa: E402


def main(argv):
    ap = argparse.ArgumentParser(prog="migrate")
    ap.add_argument("--db", default=None, help="sqlite path (default var/workbench.db)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan and change nothing")
    ap.add_argument("--no-backup", action="store_true",
                    help="skip the pre-migration copy (not recommended)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    path = args.db or db.DEFAULT_PATH
    if not os.path.isfile(path):
        print("no database at %s; it will be created at version %d on first use"
              % (path, db.SCHEMA_VERSION))
        return 0

    conn = db.connect(path)
    try:
        outline = migrations.describe(conn)
        if args.dry_run:
            print(json.dumps(outline, indent=2) if args.json
                  else _render_plan(path, outline))
            return 0
        if outline["note"] in ("already current",):
            print("%s is already at version %d" % (path, outline["version"]))
            return 0
        if outline["note"]:
            print("cannot migrate %s: %s" % (path, outline["note"]))
            return 1
        result = migrations.migrate(conn, path,
                                    make_backup=not args.no_backup)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print("migrated %s from version %d to %d"
                  % (path, result["from"], result["to"]))
            if result["backup"]:
                print("  backup: %s" % result["backup"])
            for step in result["applied"]:
                print("  v%d  %s" % (step["to_version"], step["description"]))
                for change in step["changes"]:
                    print("        - %s" % change)
        return 0
    except migrations.MigrationError as exc:
        print("refused: %s" % exc)
        return 1
    finally:
        conn.close()


def _render_plan(path, outline):
    lines = ["%s: version %s, this build is %s"
             % (path, outline["version"], outline["target"])]
    if outline["note"]:
        lines.append("  %s" % outline["note"])
    for step in outline["steps"]:
        lines.append("  would apply v%d  %s"
                     % (step["to_version"], step["description"]))
    if not outline["steps"] and not outline["note"]:
        lines.append("  nothing to do")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
