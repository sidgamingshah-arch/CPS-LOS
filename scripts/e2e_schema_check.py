#!/usr/bin/env python3
"""
Startup schema self-check — e2e.

THE DEFECT THIS GUARDS (verified by reproduction, no Flyway/Liquibase anywhere — Hibernate
`ddl-auto=update` is the only migration path):

  * A new entity column of a Java PRIMITIVE type (double/int/long/boolean) maps to NOT NULL.
  * SQLite REFUSES `ALTER TABLE t ADD COLUMN x NOT NULL` with no default once `t` ALREADY HAS
    ROWS ("Cannot add a NOT NULL column with default value NULL"). On an EMPTY table the same
    ALTER succeeds — which is precisely why a fresh-stack test never sees it.
  * With `hibernate.hbm2ddl.halt_on_error` unset, Hibernate logs that rejection at WARN and
    STARTUP CONTINUES. The service reports healthy and then every insert/select touching the
    missing column 500s.

The guard (helix-common, therefore auto-present in all nine services) probes EVERY mapped JPA
entity once on ApplicationReadyEvent with a bounded `select e from <Entity> e` (max 1 row) and
publishes the outcome read-only at `GET /api/schema/health`. An EMPTY table is a SUCCESS; only a
missing-column / missing-table driver signature is a failure; anything else is INCONCLUSIVE so an
unrelated hiccup cannot raise a false alarm; a sweep that could not reach every entity is PARTIAL
(ok=false) rather than green. It never blocks startup.

This suite asserts:

  A. REACHABLE — the endpoint answers through the gateway on every service that carries
     helix-common (config, counterparty, origination, risk, decision, portfolio, copilot, limits,
     workflow). The gateway strips the first segment, so `/portfolio/api/schema/health` ->
     `/api/schema/health` on portfolio-service.
  B. HEALTHY + ACTUALLY PROBED — each service reports ok=true / status=OK with a NON-ZERO probed
     entity count (a zero count would mean the check silently probed nothing — the one way this
     guard could be worthless while looking green), every mapped entity probed, every probe
     accounted for, and an empty failure list. Each answer also names its OWN service, proving the
     nine answers come from nine different backends rather than one.
  C. THE GUARD HAS TEETH — each service re-classifies pinned canonical driver messages on every
     sweep and reports `classifierSelfTest`, so the drift path (`no such column` ->
     MISSING_COLUMN, `no such table` -> MISSING_TABLE, SQLITE_BUSY -> INCONCLUSIVE) is covered
     from this green-path suite without having to break a real database.
  D. READ-ONLY + STABLE — the check stamps NO audit event (nothing schema-related anywhere in the
     trail) and repeated calls return a byte-identical payload (same `checkedAt`), i.e. the sweep
     is memoised and the endpoint changes no state.

Assumes the stack is already running behind the gateway on :8080 (the coordinator starts it).
Registered in run_regression; also runnable standalone:  python3 scripts/e2e_schema_check.py
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# gateway prefix -> spring.application.name of the backend behind it.
# Every one of these carries helix-common (gateway-service does NOT, and has no JPA).
SERVICES = {
    "config": "config-service",
    "counterparty": "counterparty-service",
    "origination": "origination-service",
    "risk": "risk-service",
    "decision": "decision-service",
    "portfolio": "portfolio-service",
    "copilot": "copilot-service",
    "limits": "limit-service",
    "workflow": "workflow-service",
}

# helix-common alone maps 8 entities (audit_events, ingestion_record, stored_document, llm_usage,
# notification, query_thread, query_message, crm_write_back) into EVERY service, so any healthy
# service must probe at least that many. Deliberately a floor, not an exact count: new entities
# land every round and this assertion must not need editing for that.
MIN_ENTITIES = 8


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


# ------------------------------------------------------------------ A + B + C. every service reports
print("== 1. The startup schema self-check answers, and is healthy, on every service ==")
reports = {}
for prefix, app_name in SERVICES.items():
    st, rpt = call("GET", f"/{prefix}/api/schema/health")
    check(f"{app_name}: GET /{prefix}/api/schema/health answers 200",
          st == 200 and isinstance(rpt, dict), f"HTTP {st} {str(rpt)[:200]}")
    if st != 200 or not isinstance(rpt, dict):
        continue
    reports[prefix] = rpt

    # The schema is healthy. status=OK is stronger than ok=true: it also rules out SKIPPED
    # (nothing probed, which is deliberately ok=true) and PARTIAL (sweep aborted part-way).
    check(f"{app_name}: reports ok=true", rpt.get("ok") is True, str(rpt)[:400])
    check(f"{app_name}: status is OK (not SCHEMA_DRIFT / PARTIAL / SKIPPED)",
          rpt.get("status") == "OK", str(rpt.get("status")))
    check(f"{app_name}: no per-entity failures",
          rpt.get("failures") == [] and rpt.get("failureCount") == 0,
          str(rpt.get("failures"))[:400])
    # hint is null EXACTLY when status is OK — there is nothing to remedy or explain.
    check(f"{app_name}: no hint text on an OK schema", rpt.get("hint") is None, str(rpt.get("hint")))

    # The classifier is the guard's only teeth: if the failure-signature tables stopped matching
    # this platform's driver messages, real drift would be filed as INCONCLUSIVE and every service
    # would report OK on a broken schema. The service re-classifies pinned canonical SQLite
    # messages ("no such column" -> MISSING_COLUMN, "no such table" -> MISSING_TABLE, SQLITE_BUSY
    # -> INCONCLUSIVE) on every sweep, which is how this green-path suite covers the drift path.
    check(f"{app_name}: the failure-signature classifier passes its own self-test",
          rpt.get("classifierSelfTest") == "OK", str(rpt.get("classifierSelfTest")))

    # ...and it actually probed something. A zero count is the one way this guard could be
    # worthless while still looking green, so it is asserted explicitly.
    mapped = rpt.get("entitiesMapped")
    probed = rpt.get("entitiesProbed")
    ok_count = rpt.get("entitiesOk")
    incon = rpt.get("inconclusive")
    check(f"{app_name}: probed a NON-ZERO number of entities",
          isinstance(probed, int) and probed > 0, f"entitiesProbed={probed}")
    check(f"{app_name}: probed at least the {MIN_ENTITIES} helix-common entities",
          isinstance(probed, int) and probed >= MIN_ENTITIES, f"entitiesProbed={probed}")
    check(f"{app_name}: probed EVERY mapped entity (mapped == probed)",
          isinstance(mapped, int) and mapped == probed, f"mapped={mapped} probed={probed}")
    check(f"{app_name}: at least one entity actually answered a probe",
          isinstance(ok_count, int) and ok_count > 0, f"entitiesOk={ok_count}")
    # Accounting identity, NOT "entitiesOk == probed": an INCONCLUSIVE probe (a locked DB, a
    # converter that cannot decode a stored value) is by design not a schema problem, so it must
    # not turn this suite red. What must always hold is that every probe is accounted for.
    check(f"{app_name}: every probe is accounted for (ok + failures + inconclusive == probed)",
          isinstance(incon, list) and ok_count + rpt.get("failureCount", 0) + len(incon) == probed,
          f"ok={ok_count} failures={rpt.get('failureCount')} inconclusive={incon} probed={probed}")

    # ...and the answer came from THAT service, not from one backend answering for all nine.
    check(f"{app_name}: the report names its own service", rpt.get("service") == app_name,
          str(rpt.get("service")))
    check(f"{app_name}: the report carries a checkedAt timestamp",
          isinstance(rpt.get("checkedAt"), str) and len(rpt["checkedAt"]) > 0, str(rpt.get("checkedAt")))

print("== 2. The nine reports are nine distinct backends (entity counts differ per service) ==")
check("every service in the map produced a report", len(reports) == len(SERVICES),
      f"{len(reports)} of {len(SERVICES)}")
names = sorted({r.get("service") for r in reports.values()})
check("the reports name nine distinct services", len(names) == len(SERVICES), str(names))
counts = {r.get("service"): r.get("entitiesProbed") for r in reports.values()}
# Each service maps helix-common's 8 PLUS its own domain entities, so the counts cannot all be
# identical unless something is answering on everyone's behalf.
check("probed-entity counts differ across services (per-service metamodels)",
      len(set(counts.values())) > 1, str(counts))

# ------------------------------------------------------------------ D. read-only and stable
print("== 3. The check is read-only: no audit event, and repeated calls are stable ==")
# The report is a memoised startup result, so three successive reads must be byte-identical —
# including checkedAt. Anything else would mean the endpoint re-runs work (or mutates state).
first = json.dumps(must(*call("GET", "/portfolio/api/schema/health"), "schema health #1"),
                   sort_keys=True)
second = json.dumps(must(*call("GET", "/portfolio/api/schema/health"), "schema health #2"),
                    sort_keys=True)
third = json.dumps(must(*call("GET", "/portfolio/api/schema/health"), "schema health #3"),
                   sort_keys=True)
check("repeated reads return a byte-identical payload (memoised, no re-run)",
      first == second == third, f"{first[:160]} / {second[:160]}")
check("the memoised checkedAt is stable across reads",
      json.loads(first).get("checkedAt") == json.loads(third).get("checkedAt"),
      f"{json.loads(first).get('checkedAt')} vs {json.loads(third).get('checkedAt')}")

# No audit event: the self-check takes no X-Actor and stamps nothing. Assert on CONTENT rather
# than on a raw trail count — background sweepers in the live stack legitimately append events,
# so a count comparison would be flaky while this is exact.
for prefix in ("portfolio", "config", "risk"):
    st, trail = call("GET", f"/{prefix}/api/audit?limit=500")
    trail = must(st, trail, f"{prefix} audit trail")
    schema_events = [e for e in trail
                     if "SCHEMA" in str(e.get("eventType", "")).upper()
                     or "schema" in str(e.get("summary", "")).lower()]
    check(f"{SERVICES[prefix]}: the self-check stamped NO audit event",
          schema_events == [], str(schema_events[:3]))

print(f"\n== Startup schema self-check e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
