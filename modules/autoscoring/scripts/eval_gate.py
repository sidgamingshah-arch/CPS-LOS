#!/usr/bin/env python3
"""The eval gate, as a CI command.

    python3 scripts/eval_gate.py list
    python3 scripts/eval_gate.py report  --set EVS-...
    python3 scripts/eval_gate.py gate    --set EVS-...

Named eval_gate.py, not evals.py: `scripts/` is on sys.path for the seeder and
the tests, so a module here called `evals` shadows the `evals` package and every
import of it fails. That is not hypothetical -- it happened on the first run.

`gate` runs the set, compares it to the set's baseline, prints the reasons and
exits non-zero on a regression. That exit code is the whole point: a gate whose
result someone has to read and interpret is a report, not a gate.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api import db, eval_service                                # noqa: E402
from api.server import utcnow                                   # noqa: E402


def _print_totals(title, totals):
    print("  %s" % title)
    if not totals.get("labels"):
        print("    (no labels)")
        return
    print("    labels %d   comparable %d   agreement %s"
          % (totals["labels"], totals["comparable"],
             "n/a" if totals["agreement"] is None
             else "%.1f%%" % (100 * totals["agreement"])))
    print("    agreed %d   changed %d   model declined %d   "
          "analyst answered a decline %d"
          % (totals["agreed"], totals["changed"],
             totals["declined_a_recommendation"] + totals["both_declined"],
             totals["answered_a_decline"]))
    print("    citation validity %s   mean option distance %s   downgrades %d"
          % ("n/a" if totals["citation_validity"] is None
             else "%.1f%%" % (100 * totals["citation_validity"]),
             totals["mean_option_distance"],
             totals["labels_with_a_downgrade"]))


def _print_report(report):
    print("eval set %s   generated %s" % (report["set_id"],
                                          report["generated_at"]))
    print("  config %s   prompts %s   models %s"
          % (",".join(report["config_hashes"]) or "-",
             ",".join(report["prompt_versions"]) or "-",
             ",".join(report["model_ids"]) or "-"))
    _print_totals("ALL LABELS", report["overall"]["all"])
    _print_totals("BLIND-REVIEWED ONLY", report["overall"]["blind"])
    impact = report["notch_impact"]
    print("  RATING IMPACT (AI answers vs analyst answers)")
    print("    cases measured %s   moving a grade %s   mean |notches| %s   "
          "worst %s" % (impact.get("cases_measured"),
                        impact.get("cases_moving_a_grade"),
                        impact.get("mean_abs_notches"),
                        impact.get("worst_abs_notches")))
    if report["caveats"]:
        print("\n  CAVEATS")
        for caveat in report["caveats"]:
            print("    ! %s" % caveat)


def main(argv):
    ap = argparse.ArgumentParser(prog="eval_gate")
    ap.add_argument("command", choices=["list", "report", "gate"])
    ap.add_argument("--set", dest="set_id")
    ap.add_argument("--db", default=None)
    ap.add_argument("--actor", default="ci")
    ap.add_argument("--label", default="ci")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    conn = db.open_db(args.db)
    try:
        if args.command == "list":
            sets = eval_service.list_sets(conn)
            if args.json:
                print(json.dumps(sets, indent=2))
            elif not sets:
                print("no eval sets yet")
            else:
                for entry in sets:
                    print("%-18s %-28s %3d members  %s"
                          % (entry["id"], entry["name"], entry["members"],
                             "frozen %s" % entry["frozen_at"]
                             if entry["frozen_at"] else "open"))
            return 0

        if not args.set_id:
            ap.error("--set is required for %s" % args.command)

        out = eval_service.run(conn, args.set_id, args.actor, utcnow(),
                               label=args.label)
        if args.command == "report":
            print(json.dumps(out["report"], indent=2) if args.json
                  else _print_report(out["report"]) or "")
            return 0

        result = eval_service.gate(conn, args.set_id, out["run_id"])
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            _print_report(out["report"])
            print("\ngate: %s" % ("PASS" if result["passed"] else "FAIL"))
            for note in result["notes"]:
                print("  - %s" % note)
            for regression in result["regressions"]:
                print("  REGRESSION: %s" % regression)
            for improvement in result["improvements"]:
                print("  improved:   %s" % improvement)
        # The exit code is the gate. A result someone has to read and interpret
        # is a report.
        return 0 if result["passed"] else 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
