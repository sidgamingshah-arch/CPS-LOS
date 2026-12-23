#!/usr/bin/env python3
"""
Theme S F4 — one invalidate reaches every instance of the service (docs/DEPLOYMENT-HA-DR.md §7 / §8).

Behind a load balancer `POST …/cache/invalidate` reaches ONE task. helix-common `ClusterCacheInvalidation` carries it
to the service's OTHER instances over PostgreSQL LISTEN / NOTIFY. This suite boots a private PostgreSQL 16 cluster,
config-service and TWO decision-service instances (A and B, HELIX_RBAC_CACHE_TTL_SECONDS=600 so the TTL cannot be what
makes B fresh) and proves:

  1  both instances report cacheInvalidation mode LISTEN_NOTIFY, listening, the five caches
  2  an ACTOR_ROLE grant approved through maker-checker; CONTROL: B still answers the stale roles; A's invalidate makes
     B fresh within 5 s; one invalidate on A is exactly one notice (B received +1, A +0: nothing is re-published)
  3  each of the other four endpoints on A raises B's applied[cache]
  4  a config-service invalidate does not reach decision B (same service only)
  5  pg_terminate_backend of B's listener; a role change and A's invalidate while B is down; B reconnects,
     lastResyncAt moves and B is fresh
  6  no ERROR line in A's or B's log
  7  SQLite: a decision-service with HELIX_DB unset has no cacheInvalidation key and an unchanged invalidate body

Private services on OS-assigned ports only. Without PostgreSQL binaries it SKIPS with a NOTE (exit 0).
Run: python3 scripts/e2e_cache_invalidation_bus.py   (needs mvn -DskipTests clean package; PostgreSQL 16) ~3 min.
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _pg_harness as PG  # noqa: E402

R = H.Results()
check = R.check
call = H.call
SUF = str(int(time.time()))[-6:]
BUS_APP = "helix-cache-bus:decision-service"
CACHES = ["ai-governance", "facility-types", "llm-config", "notification-templates", "rbac"]
SQLITE_DB_KEYS = {"service", "vendor", "schema", "flywayLocations", "poolMaximum", "concurrencyGuards",
                  "keyedLockNamespaces", "migrationParity"}


def section(t):
    print(f"\n== {t} ==", flush=True)


if PG.find_bin() is None:
    print("\nNOTE: no PostgreSQL binaries found (initdb / pg_ctl; set HELIX_PG_BIN) — the cache invalidation bus needs "
          "a private PostgreSQL 16 cluster and is SKIPPED.")
    print(f"\nRESULT: {R.passed} passed, {R.failed} failed (skipped: no PostgreSQL)")
    sys.exit(0)


def bus(base):
    st, body = call(base, "GET", "/api/schema/database")
    return (body or {}).get("cacheInvalidation") if st == 200 else None


def roles(base, actor):
    st, body = call(base, "GET", f"/api/governance/rbac/principal?actor={H.q(actor)}")
    return (body or {}).get("roles") if st == 200 else None


def wait_for(pred, timeout=5.0, step=0.1):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


def grant(cfg, key, role_list):
    st, rec = call(cfg, "POST", "/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None,
                    "payload": {"displayName": f"Bus probe {key}", "roles": role_list}}, actor="config.admin")
    assert st == 200, f"propose ACTOR_ROLE {key}: {st} {rec}"
    st, ok = call(cfg, "POST", f"/api/masters/records/{rec['id']}/approve", actor="config.checker")
    assert st == 200, f"approve ACTOR_ROLE {key}: {st} {ok}"


def bus_pids(pg):
    return {r[0] for r in pg.rows(f"select pid from pg_stat_activity where application_name = '{BUS_APP}'")}


def error_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return [ln.rstrip() for ln in fh if " ERROR " in ln]
    except FileNotFoundError:
        return ["<no log>"]


pg = stack = sq = None
procs = []
try:
    section("boot: private PostgreSQL 16, config-service, decision-service A and B (RBAC TTL 600 s)")
    pg = PG.PgCluster(label="s4bus").start()
    env = {"HELIX_DB": "postgres", "HELIX_DB_URL": pg.jdbc_url, "HELIX_DB_USER": pg.user}
    stack = H.Stack(["decision"], env, "s4bus", per_service_env={"decision": {"HELIX_RBAC_CACHE_TTL_SECONDS": "600"}})
    stack.start()
    A = stack.url("decision")
    CFG = stack.url("config")
    wait_for(lambda: (bus(A) or {}).get("listening"), timeout=30)
    a_pids = bus_pids(pg)
    b_port = H.free_port()
    b_env = stack._env("decision")
    b_env["SERVER_PORT"] = str(b_port)
    b_env["HELIX_CACHE_INVALIDATION_RECONNECT_INITIAL_MS"] = "6000"
    b_env["HELIX_CACHE_INVALIDATION_PROBE_MS"] = "2000"
    b_env["HELIX_CACHE_INVALIDATION_PROBE_TIMEOUT_SECONDS"] = "3"
    b_log = os.path.join(stack.log_dir, "decision-b.log")
    jar = os.path.join(H.ROOT, "decision-service", "target", "decision-service.jar")
    with open(b_log, "w") as lf:
        procs.append(subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar", jar], env=b_env,
                                      stdout=lf, stderr=subprocess.STDOUT, cwd=H.ROOT))
    if not H.wait_health(b_port):
        raise RuntimeError(f"decision-service B did not come up ({b_log})")
    B = f"http://127.0.0.1:{b_port}"
    check(f"private PostgreSQL on 127.0.0.1:{pg.port}; config, decision A ({stack.ports['decision']}) and B ({b_port}) "
          "UP on OS-assigned ports", True)

    section("1. both instances listen")
    for name, base in (("A", A), ("B", B)):
        s = wait_for(lambda base=base: (bus(base) or {}).get("listening") and bus(base), timeout=30)
        check(f"{name}: cacheInvalidation mode LISTEN_NOTIFY, listening", bool(s) and s.get("mode") == "LISTEN_NOTIFY"
              and s.get("listening") is True, str(s))
        check(f"{name}: the five caches are registered", bool(s) and sorted(s.get("caches") or []) == CACHES, str(s))
    for name, base in (("A", A), ("B", B)):
        s = bus(base) or {}
        check(f"{name}: the first LISTEN resynced every cache once (lastResyncAt set, applied >= 1 each)",
              s.get("lastResyncAt") is not None and all((s.get("applied") or {}).get(c, 0) >= 1 for c in CACHES), str(s))
    b_pids = bus_pids(pg) - a_pids
    check("each instance holds ONE dedicated listener connection named helix-cache-bus:decision-service",
          len(a_pids) == 1 and len(b_pids) == 1, f"A {a_pids} B {b_pids}")

    section("2. an ACTOR_ROLE grant: stale on B until A's invalidate, then fresh within 5 s")
    probe = f"bus.probe{SUF}"
    check("before the grant both instances know no roles for the probe", roles(A, probe) == [] and roles(B, probe) == [],
          f"A {roles(A, probe)} B {roles(B, probe)}")
    grant(CFG, probe, ["CREDIT_OPS"])
    time.sleep(1.5)
    check("CONTROL: after the approval B still answers the STALE roles (its 600 s snapshot)", roles(B, probe) == [],
          str(roles(B, probe)))
    ra0, rb0 = bus(A)["received"], bus(B)["received"]
    st, body = call(A, "POST", "/api/governance/rbac/cache/invalidate")
    check("A's invalidate answers its unchanged body", st == 200 and body == {"invalidated": True,
                                                                              "service": "decision-service"},
          f"{st} {body}")
    t0 = time.time()
    fresh = wait_for(lambda: roles(B, probe) == ["CREDIT_OPS"], timeout=5.0)
    check(f"B is fresh within 5 s of A's invalidate ({time.time() - t0:.2f} s)", bool(fresh), str(roles(B, probe)))
    check("A itself is fresh (its local invalidate)", roles(A, probe) == ["CREDIT_OPS"], str(roles(A, probe)))
    time.sleep(2.5)  # longer than the coalescing window: any echo would have arrived
    ra1, rb1 = bus(A)["received"], bus(B)["received"]
    check(f"one invalidate on A is exactly one notice: B received +1 ({rb0}->{rb1}), A +0 ({ra0}->{ra1}) — nothing "
          "re-published", rb1 - rb0 == 1 and ra1 - ra0 == 0)

    section("3. the other four endpoints reach B")
    for cache, path in (("ai-governance", "/api/governance/ai/cache/invalidate"),
                        ("facility-types", "/api/facility-types/cache/invalidate"),
                        ("llm-config", "/api/governance/llm/cache/invalidate"),
                        ("notification-templates", "/api/notifications/template-cache/invalidate")):
        before = bus(B)["applied"].get(cache, 0)
        st, _ = call(A, "POST", path)
        moved = wait_for(lambda: bus(B)["applied"].get(cache, 0) > before, timeout=5.0)
        check(f"{path} on A raises B's applied[{cache}] ({before} -> {bus(B)['applied'].get(cache)})",
              st == 200 and bool(moved))

    section("4. another service's invalidate does not reach decision B")
    s_cfg = bus(CFG)
    check("config-service runs the bus too, with the two caches it serves",
          bool(s_cfg) and sorted(s_cfg.get("caches") or []) == ["llm-config", "notification-templates"], str(s_cfg))
    rb2 = bus(B)["received"]
    for path in ("/api/governance/llm/cache/invalidate", "/api/notifications/template-cache/invalidate"):
        st, _ = call(CFG, "POST", path)
        check(f"config-service {path} answers 200", st == 200)
    time.sleep(2.5)
    check("decision B received nothing from config-service's invalidates (same service only)",
          bus(B)["received"] == rb2, f"{rb2} -> {bus(B)['received']}")

    section("5. B's listener is terminated; what was sent while it was away is resynced")
    resync0 = bus(B).get("lastResyncAt")
    rc0 = bus(B)["reconnects"]
    killed = pg.rows(f"select pg_terminate_backend(pid) from pg_stat_activity where pid = {next(iter(b_pids))}")
    check("pg_terminate_backend of B's listener", killed and killed[0][0] in ("t", True), str(killed))
    down = wait_for(lambda: bus(B)["listening"] is False, timeout=5.0)
    check("B reports listening false", bool(down), str(bus(B)))
    probe2 = f"bus.probe2{SUF}"
    check("B knows no roles for a second probe (warms its snapshot)", roles(B, probe2) == [], str(roles(B, probe2)))
    grant(CFG, probe2, ["CREDIT_OPS"])
    call(A, "POST", "/api/governance/rbac/cache/invalidate")
    time.sleep(1.0)
    check("CONTROL: while B is away it is still stale for the second probe", roles(B, probe2) == [] and
          bus(B)["listening"] is False, f"{roles(B, probe2)} {bus(B)}")
    back = wait_for(lambda: bus(B)["listening"] and bus(B).get("lastResyncAt") != resync0 and bus(B), timeout=30)
    check("B reconnects, counts the reconnect and records lastResyncAt", bool(back)
          and back["reconnects"] > rc0 and back.get("lastResyncAt") not in (None, resync0), str(back))
    check("after the resync B is fresh for the second probe", roles(B, probe2) == ["CREDIT_OPS"], str(roles(B, probe2)))
    check("B holds one listener connection again", len(bus_pids(pg) - a_pids) == 1, str(bus_pids(pg)))

    section("5b. a peer that vanishes WITHOUT a reset (the backend frozen with SIGSTOP) is noticed by the probe")
    b_pid = next(iter(bus_pids(pg) - a_pids))
    probed = wait_for(lambda: any(r[0] == "SELECT 1" for r in pg.rows(
        f"select query from pg_stat_activity where pid = {b_pid}")), timeout=10)
    check("B's listener sends its periodic round trip (SELECT 1)", bool(probed))
    rc1 = bus(B)["reconnects"]
    os.kill(int(b_pid), 19)  # SIGSTOP: the socket stays open, nothing answers, no reset is sent
    try:
        lost = wait_for(lambda: bus(B)["reconnects"] > rc1, timeout=20)
        check("B notices the silent peer and counts a reconnect (probe 2 s, socket timeout 3 s)", bool(lost), str(bus(B)))
    finally:
        os.kill(int(b_pid), 18)  # SIGCONT, then end the frozen backend
        pg.rows(f"select pg_terminate_backend({b_pid})")
    back2 = wait_for(lambda: bus(B)["listening"] and len(bus_pids(pg) - a_pids - {b_pid}) == 1, timeout=30)
    check("B listens again on a new connection", bool(back2), str(bus(B)))

    section("6. no ERROR line in either decision log")
    for name, path in (("A", os.path.join(stack.log_dir, "decision.log")), ("B", b_log)):
        errs = error_lines(path)
        check(f"{name}: no ERROR line ({len(errs)})", not errs, "\n".join(errs[:5]))
    warns = [ln for ln in open(b_log, encoding="utf-8", errors="replace") if "Cache invalidation bus" in ln
             and " WARN " in ln]
    check("B logged the lost connection at WARN", bool(warns))
finally:
    for p in procs:
        p.terminate()
        try:
            p.wait(timeout=20)
        except Exception:
            p.kill()
    if stack:
        stack.stop()
    if pg:
        pg.stop()

try:
    section("7. SQLite: no bus, unchanged bodies")
    sq = H.Stack(["decision"], {}, "s4bussqlite")
    sq.start()
    D = sq.url("decision")
    st, db = call(D, "GET", "/api/schema/database")
    check("a SQLite decision-service has no cacheInvalidation key", st == 200 and "cacheInvalidation" not in db,
          str(db)[:300])
    check("its /api/schema/database keys are the pre-F4 set", st == 200 and set(db) <= SQLITE_DB_KEYS, str(sorted(db)))
    st, body = call(D, "POST", "/api/governance/rbac/cache/invalidate")
    check("its rbac invalidate body is unchanged", st == 200 and body == {"invalidated": True,
                                                                         "service": "decision-service"}, f"{st} {body}")
    st, body = call(D, "POST", "/api/governance/llm/cache/invalidate")
    check("its llm invalidate body is unchanged", st == 200 and body == {"invalidated": True}, f"{st} {body}")
    errs = error_lines(os.path.join(sq.log_dir, "decision.log"))
    check("no ERROR line on SQLite", not errs, "\n".join(errs[:5]))
finally:
    if sq:
        sq.stop()

print(f"\nRESULT: {R.passed} passed, {R.failed} failed")
sys.exit(0 if R.failed == 0 else 1)
