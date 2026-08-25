#!/usr/bin/env python3
"""
Rating reports — REPORT_DEFINITION seeder (config-as-data).

WHAT THIS IS
------------
Authors the platform's rating-report suite purely as CONFIGURATION, through the generic
Master-Data engine (POST /config/api/masters/REPORT_DEFINITION + maker-checker approve).
No service code, no frontend code: every report below executes on the EXISTING deterministic
ReportEngine in portfolio-service, so a new rating view is overlay data, never a code branch.

Each master's `recordKey` IS the report key, and its `payload` IS the ReportDefinition the
engine consumes:

    {title, dataset, dimensions, measures:[{field,agg,as}],
     filters:[{field,op,value}], sort:[{by,dir}], limit}

`sort.by` must name a RESULT column — a dimension name or a measure alias — not a raw
dataset field.

THE FOUR REPORTS
----------------
  1. rating_grade_migration   EXPOSURE_BOOK · originationGrade -> finalGrade (long form)
                              The grade at FIRST booking is immutable, so pairing it with the
                              current grade is a migration view. LONG FORM by design: the
                              engine has no pivot/cross-tab, so N dimensions produce rows, not
                              a matrix (a ladder-ordered transition MATRIX is a separate job).
  2. rating_grade_distribution EXPOSURE_BOOK · deals / EAD / average PD per current grade.
                              Reconciles byte-for-byte with /portfolio/api/mis/composition
                              byGrade — the report engine adds nothing on top of the
                              deterministic figures.
  3. rating_model_vs_final    RATING_BOOK · model grade vs final grade for every deal.
                              The diagonal is "model accepted"; off-diagonal rows are the
                              overrides. This is the "comparison" report.
  4. rating_override_analysis RATING_BOOK · overrides only, by reason code and approver, with
                              the average signed notch movement.

ENGINE LIMITS THESE DEFINITIONS RESPECT
---------------------------------------
Only SUM/COUNT/AVG/MIN/MAX (no derived, ratio or percent-of-total measures); no pivot; no
HAVING; sort is lexicographic, so it CANNOT order the AAA->D ladder (grade columns sort
alphabetically — that is a known, documented limitation, not a bug in these definitions).

MAKER-CHECKER
-------------
Every record is submitted by MAKER and approved by a DIFFERENT checker (CHECKER) — the config
engine 403s a self-approve. Both actors hold a role permitted to perform
ProtectedAction.REPORT_DEFINE (CREDIT_OPS), which is the privilege the portfolio-service
define path enforces.

IDEMPOTENCY / RE-RUN SAFETY
---------------------------
A record is created only when no ACTIVE record already exists for its key (checked via GET),
so a second run makes no mutating call and never versions the masters. Deterministic: no
clock or random input anywhere.

HOW TO RUN
----------
  1. Start the stack:   bash scripts/run-all.sh   (health-gated on :8080-8088)
  2. Seed:              python3 scripts/seed_rating_reports.py
  3. Custom gateway:    HELIX_GATEWAY=http://localhost:9090 python3 scripts/seed_rating_reports.py

The seeder is also imported by scripts/e2e_rating_reports.py (run_seed()).
"""
import json
import os
import sys
import urllib.error
import urllib.request

GW_DEFAULT = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
# Both hold CREDIT_OPS in the ACTOR_ROLE master -> both are REPORT_DEFINE-capable, and being
# two DIFFERENT names keeps segregation of duties intact on the approval.
MAKER = "credit.ops"
CHECKER = "demo.user"


# ------------------------------------------------------------------ HTTP helper

def _call(gw, method, path, body=None, actor=MAKER):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(gw + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt
    except urllib.error.URLError as e:
        return 0, {"message": str(e.reason)}


# ------------------------------------------------------------ payload builders

def _measure(field, agg, alias):
    return {"field": field, "agg": agg, "as": alias}


def _definition(title, dataset, dimensions, measures, filters=None, sort=None, limit=None):
    """A ReportDefinition exactly as portfolio-service's ReportEngine consumes it."""
    return {
        "title": title,
        "dataset": dataset,
        "dimensions": list(dimensions),
        "measures": list(measures),
        "filters": list(filters or []),
        "sort": list(sort or []),
        "limit": limit,
    }


COUNT_DEALS = _measure("*", "COUNT", "deals")
SUM_EAD = _measure("ead", "SUM", "ead")
AVG_PD = _measure("pd", "AVG", "avgPd")

REPORTS = [
    {
        "key": "rating_grade_migration",
        "payload": _definition(
            "Rating migration — origination grade to current grade",
            "EXPOSURE_BOOK",
            ["originationGrade", "finalGrade"],
            [COUNT_DEALS, SUM_EAD],
            sort=[{"by": "originationGrade", "dir": "ASC"},
                  {"by": "finalGrade", "dir": "ASC"}],
            limit=500),
    },
    {
        "key": "rating_grade_distribution",
        "payload": _definition(
            "Rating grade distribution — booked book",
            "EXPOSURE_BOOK",
            ["finalGrade"],
            [COUNT_DEALS, SUM_EAD, AVG_PD],
            sort=[{"by": "ead", "dir": "DESC"}],
            limit=100),
    },
    {
        "key": "rating_model_vs_final",
        "payload": _definition(
            "Rating comparison — model grade vs final grade",
            "RATING_BOOK",
            ["modelGrade", "finalGrade"],
            [COUNT_DEALS, SUM_EAD, AVG_PD],
            sort=[{"by": "modelGrade", "dir": "ASC"},
                  {"by": "finalGrade", "dir": "ASC"}],
            limit=500),
    },
    {
        "key": "rating_override_analysis",
        "payload": _definition(
            "Override analysis — reason and approver",
            "RATING_BOOK",
            ["reasonCode", "overriddenBy"],
            [COUNT_DEALS, SUM_EAD, _measure("overrideNotches", "AVG", "avgNotches")],
            filters=[{"field": "overridden", "op": "EQ", "value": "Y"}],
            sort=[{"by": "deals", "dir": "DESC"}],
            limit=200),
    },
]

REPORT_KEYS = [r["key"] for r in REPORTS]


# --------------------------------------------------------------- seed helpers

class SeedStats:
    def __init__(self):
        self.created = 0
        self.skipped = 0
        self.errors = []

    def note(self, created):
        if created:
            self.created += 1
        else:
            self.skipped += 1


def _ensure_master(gw, mtype, key, payload, stats, maker=MAKER, checker=CHECKER):
    """Create + approve a master record iff no ACTIVE record exists for the key.
    Idempotent: a second run finds it present and makes no mutating call."""
    st, existing = _call(gw, "GET", f"/config/api/masters/{mtype}/{key}")
    if st == 200 and isinstance(existing, dict) and existing.get("status") == "ACTIVE":
        stats.note(created=False)
        return "exists"
    st, sub = _call(gw, "POST", f"/config/api/masters/{mtype}",
                    {"recordKey": key, "payload": payload,
                     "comment": "Rating reports pack (seed)"}, actor=maker)
    if st != 200 or not isinstance(sub, dict) or "id" not in sub:
        stats.errors.append(f"submit {mtype}/{key}: HTTP {st} {sub}")
        return "error"
    st, ap = _call(gw, "POST", f"/config/api/masters/records/{sub['id']}/approve", actor=checker)
    if st != 200 or not isinstance(ap, dict) or ap.get("status") != "ACTIVE":
        stats.errors.append(f"approve {mtype}/{key}: HTTP {st} {ap}")
        return "error"
    stats.note(created=True)
    return "created"


def run_seed(gw=None, maker=MAKER, checker=CHECKER, verbose=True):
    """Seed the rating REPORT_DEFINITION masters (idempotent). Returns SeedStats."""
    gw = gw or GW_DEFAULT
    stats = SeedStats()

    def log(msg):
        if verbose:
            print(msg)

    log(f"[*] Seeding {len(REPORTS)} rating REPORT_DEFINITION masters via {gw}")
    for r in REPORTS:
        outcome = _ensure_master(gw, "REPORT_DEFINITION", r["key"], r["payload"],
                                 stats, maker, checker)
        log(f"    - {r['key']:28s} dataset={r['payload']['dataset']:14s} {outcome}")

    log(f"[+] Rating reports seeded: {stats.created} created, {stats.skipped} already present"
        + (f", {len(stats.errors)} error(s)" if stats.errors else ""))
    for e in stats.errors[:10]:
        log(f"    ERROR {e}")
    return stats


def main():
    gw = GW_DEFAULT
    # Reachability check (also warms config-service).
    st, _ = _call(gw, "GET", "/config/api/masters/REPORT_DEFINITION")
    if st == 0:
        print(f"Gateway not reachable at {gw} (GET REPORT_DEFINITION -> connection error).")
        print("Start the stack first:  bash scripts/run-all.sh   (health-gated on :8080-8088)")
        return 2
    stats = run_seed(gw)
    return 0 if not stats.errors else 1


if __name__ == "__main__":
    sys.exit(main())
