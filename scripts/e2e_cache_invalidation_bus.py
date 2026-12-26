#!/usr/bin/env python3
"""
Theme S F4 — one invalidate reaches every instance of the service (docs/DEPLOYMENT-HA-DR.md §7 / §8).

Behind a load balancer `POST …/cache/invalidate` reaches ONE task. helix-common `ClusterCacheInvalidation` carries it
to the service's OTHER instances over PostgreSQL LISTEN / NOTIFY. This suite boots a private PostgreSQL 16 cluster,
config-service and TWO decision-service instances (A and B, HELIX_RBAC_CACHE_TTL_SECONDS=600 so the TTL cannot be what
makes B fresh; the CONTROLs are read more than 6 s after B's own read, past the 5 s default TTL, so they prove the 600 s
override is in effect) and proves:

  1  both instances report cacheInvalidation mode LISTEN_NOTIFY, listening, the five caches
  2  an ACTOR_ROLE grant approved through maker-checker; CONTROL: 6 s after B's read B still answers the stale roles;
     A's invalidate makes B fresh within 5 s; one invalidate on A is exactly one notice (B received +1, A +0: nothing
     is re-published)
  3  each of the other four endpoints on A raises B's applied[cache]
  4  a config-service invalidate does not reach decision B (same service only); POSITIVE CONTROL: a psql LISTEN on the
     channel saw config-service's notices, so B's flat counter is its filter, not a notice never sent
  5  pg_terminate_backend of B's listener; a role change and A's invalidate while B is down; CONTROL: 6 s after B's read
     B is still stale and still away; B reconnects, lastResyncAt moves, every cache's applied rises and B is fresh
  5b a backend frozen with SIGSTOP (the socket open, no reset) is noticed by B's periodic SELECT 1 probe
  5c the reconnect backoff resets only once a new connection has answered a probe: B's listener dropped before its
     first probe waits 18000 ms (the doubled backoff), dropped after a probe answered waits the initial 9000 ms
  6  no ERROR line in A's or B's log
  7  a resync EXPIRES, never DROPS: covenant-intel disabled, a stage-bound template and a known actor read on B;
     config-service STOPPED; B's listener terminated; B reconnects and resyncs; B still refuses covenant-intel, still
     holds the template and still authorises the actor (each refresh failed and served the last copy, logged at WARN)
  8  SQLite: a decision-service with HELIX_DB unset has no cacheInvalidation key and an unchanged invalidate body

Private services on OS-assigned ports only. Without PostgreSQL binaries it SKIPS with a NOTE (exit 0).
Run: python3 scripts/e2e_cache_invalidation_bus.py   (needs mvn -DskipTests clean package; PostgreSQL 16) ~4 min.
"""
import os
import re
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


class ChannelListener:
    """A psql session LISTENing on the bus channel: what it was sent is printed after its next command."""

    def __init__(self, pg):
        exe = os.path.join(pg.bin, "psql") if os.path.exists(os.path.join(pg.bin, "psql")) else "psql"
        self.p = subprocess.Popen([exe, "-h", "127.0.0.1", "-p", str(pg.port), "-U", pg.user, "-d", pg.database,
                                   "-X", "-q", "-tA"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True)
        self.p.stdin.write("LISTEN helix_cache_invalidate;\nSELECT 'listening';\n")
        self.p.stdin.flush()
        self.ready = self.p.stdout.readline().strip() == "listening"

    def payloads(self):
        out, _ = self.p.communicate("SELECT 'done';\n\\q\n", timeout=20)
        return re.findall(r'Asynchronous notification "helix_cache_invalidate" with payload "([^"]*)"', out or "")


def log_lines(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.readlines()


def extract_covenants(base):
    return call(base, "POST", f"/api/covenants/intel/BUSPROBE-{SUF}/extract",
                {"text": "The borrower shall maintain a DSCR of at least 1.25x, tested annually."},
                actor="credit.officer")


def capability_refused(res):
    st, body = res
    return st == 403 and "'covenant-intel' is disabled" in str(body)


def stage_bound(base, key):
    st, body = call(base, "GET", "/api/notifications/stage-bindings")
    return st == 200 and any((b or {}).get("templateKey") == key for b in (body or []))


def approve(cfg, master, key, payload):
    st, rec = call(cfg, "POST", f"/api/masters/{master}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                   actor="config.admin")
    assert st == 200, f"propose {master} {key}: {st} {rec}"
    st, ok = call(cfg, "POST", f"/api/masters/records/{rec['id']}/approve", actor="config.checker")
    assert st == 200, f"approve {master} {key}: {st} {ok}"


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
    b_env["HELIX_CACHE_INVALIDATION_RECONNECT_INITIAL_MS"] = "9000"  # longer than a 6 s control: still away at it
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
    t_read = time.time()
    grant(CFG, probe, ["CREDIT_OPS"])
    time.sleep(max(0.0, t_read + 6.5 - time.time()))
    check(f"CONTROL: {time.time() - t_read:.1f} s after B's read (past the 5 s default TTL) B still answers the STALE "
          "roles: its 600 s TTL is in effect", roles(B, probe) == [], str(roles(B, probe)))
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
    lsn = ChannelListener(pg)
    check("POSITIVE CONTROL: a psql session LISTENs on helix_cache_invalidate", lsn.ready)
    for path in ("/api/governance/llm/cache/invalidate", "/api/notifications/template-cache/invalidate"):
        st, _ = call(CFG, "POST", path)
        check(f"config-service {path} answers 200", st == 200)
    time.sleep(2.5)
    seen = lsn.payloads()
    sent = sorted(x.split("|")[1] for x in seen if x.startswith("config-service|"))
    check("POSITIVE CONTROL: the channel carried config-service's two notices (config-service|llm-config|…, "
          "config-service|notification-templates|…)", sent == ["llm-config", "notification-templates"], str(seen))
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
    applied0 = dict(bus(B)["applied"])
    t_read2 = time.time()
    check("B knows no roles for a second probe (warms its snapshot)", roles(B, probe2) == [], str(roles(B, probe2)))
    grant(CFG, probe2, ["CREDIT_OPS"])
    call(A, "POST", "/api/governance/rbac/cache/invalidate")
    time.sleep(max(0.0, t_read2 + 6.5 - time.time()))
    check(f"CONTROL: {time.time() - t_read2:.1f} s after B's read (past the 5 s default TTL), while B is away, it is "
          "still stale for the second probe", roles(B, probe2) == [] and bus(B)["listening"] is False,
          f"{roles(B, probe2)} {bus(B)}")
    back = wait_for(lambda: bus(B)["listening"] and bus(B).get("lastResyncAt") != resync0 and bus(B), timeout=30)
    check("B reconnects, counts the reconnect and records lastResyncAt", bool(back)
          and back["reconnects"] > rc0 and back.get("lastResyncAt") not in (None, resync0), str(back))
    check("the resync ran every cache's handler: applied rose for each of the five caches",
          bool(back) and all((back.get("applied") or {}).get(c, 0) > applied0.get(c, 0) for c in CACHES),
          f"{applied0} -> {(back or {}).get('applied')}")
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
    back2 = wait_for(lambda: bus(B)["listening"] and len(bus_pids(pg) - a_pids - {b_pid}) == 1, timeout=45)
    t_back2 = time.time()
    check("B listens again on a new connection", bool(back2), str(bus(B)))

    section("5c. the reconnect backoff resets only once the new connection has answered a probe")
    # 5b's loss slept B's initial 9 s and doubled its backoff to 18 s. B's new connection reaches its first probe 2 s
    # after it listened: dropped before that it must keep backing off; dropped after a probe answered it starts over.

    def lost_line(mark):
        got = wait_for(lambda: [ln for ln in log_lines(b_log)[mark:] if "lost its listener connection" in ln],
                       timeout=10)
        return got[0].strip() if got else "no 'lost its listener connection' WARN line"

    def probed(pid):
        # 'SELECT 1' finished (idle), then a moment for the listener to act on its answer
        done = wait_for(lambda: any(r[0] == "SELECT 1" and r[1] == "idle" for r in pg.rows(
            f"select query, state from pg_stat_activity where pid = {pid}")), timeout=10)
        time.sleep(0.3)
        return bool(done)
    pid_c1 = next(iter(bus_pids(pg) - a_pids - {b_pid}))   # never 5b's frozen backend, if still listed
    mark_c = len(log_lines(b_log))
    since = time.time() - t_back2
    pg.rows(f"select pg_terminate_backend({pid_c1})")
    check(f"B's new listener is terminated {since:.2f} s after it listened again, before its first probe (2 s)",
          since < 1.5)
    line = lost_line(mark_c)
    check("a connection lost before it answered a probe keeps backing off: B waits 18000 ms, not the initial 9000",
          "reconnecting in 18000 ms" in line, line)
    back_c = wait_for(lambda: bus(B)["listening"] and len(bus_pids(pg) - a_pids - {b_pid, pid_c1}) == 1,
                      timeout=40)
    check("B listens again after its 18 s backoff", bool(back_c), str(bus(B)))
    pid_c2 = next(iter(bus_pids(pg) - a_pids - {b_pid, pid_c1}), None)
    check("its new connection answers a probe (SELECT 1)", pid_c2 is not None and probed(pid_c2))
    mark_c = len(log_lines(b_log))
    pg.rows(f"select pg_terminate_backend({pid_c2 or 0})")
    line = lost_line(mark_c)
    check("a connection that answered a probe resets the backoff: B waits the initial 9000 ms again",
          "reconnecting in 9000 ms" in line, line)
    back_c2 = wait_for(lambda: bus(B)["listening"] and len(bus_pids(pg) - a_pids - {b_pid, pid_c1, pid_c2}) == 1,
                      timeout=30)
    check("B listens again after 9 s", bool(back_c2), str(bus(B)))

    section("6. no ERROR line in either decision log")
    for name, path in (("A", os.path.join(stack.log_dir, "decision.log")), ("B", b_log)):
        errs = error_lines(path)
        check(f"{name}: no ERROR line ({len(errs)})", not errs, "\n".join(errs[:5]))
    warns = [ln for ln in open(b_log, encoding="utf-8", errors="replace") if "Cache invalidation bus" in ln
             and " WARN " in ln]
    check("B logged the lost connection at WARN", bool(warns))

    section("7. a resync EXPIRES, never DROPS: config-service down across B's reconnect")
    tpl = f"BUS_PROBE_{SUF}"
    approve(CFG, "AI_GOVERNANCE", "covenant-intel", {"enabled": False, "description": "switched off by the cache-bus e2e"})
    approve(CFG, "EMAIL_TEMPLATE", tpl, {"subject": "Bus probe", "body": "Bus probe {{reference}}",
                                         "stage": f"BUS_STAGE_{SUF}"})
    applied_p = dict(bus(B)["applied"])
    for path in ("/api/governance/ai/cache/invalidate", "/api/notifications/template-cache/invalidate"):
        call(A, "POST", path)
    # Wait for B to APPLY both notices (a notice inside the 1 s coalescing window is applied on its trailing edge): a
    # drop landing after the warm reads below would leave B nothing to serve, which is not what this section tests.
    check("B applied both notices (its drops are done before it is warmed)", bool(wait_for(
        lambda: all(bus(B)["applied"].get(c, 0) > applied_p.get(c, 0) for c in ("ai-governance",
                                                                              "notification-templates")),
        timeout=10)), f"{applied_p} -> {bus(B)['applied']}")
    check("B refuses covenant-intel after the governed switch-off (403, disabled)",
          bool(wait_for(lambda: capability_refused(extract_covenants(B)), timeout=10)), str(extract_covenants(B)))
    check("B holds the stage-bound probe template", bool(wait_for(lambda: stage_bound(B, tpl), timeout=10)))
    check("B authorises the known actor (its roles)", roles(B, probe) == ["CREDIT_OPS"], str(roles(B, probe)))
    cfg_proc = next(p for name, p in stack.procs if name == "config")
    cfg_proc.terminate()
    cfg_proc.wait(timeout=30)
    check("config-service is STOPPED (no answer on its port)", call(CFG, "GET", "/actuator/health")[0] != 200)
    mark = len(log_lines(b_log))
    resync1 = bus(B).get("lastResyncAt")
    applied1 = dict(bus(B)["applied"])
    pids = bus_pids(pg) - a_pids
    pg.rows(f"select pg_terminate_backend(pid) from pg_stat_activity where pid in ({','.join(pids) or '0'})")
    back3 = wait_for(lambda: bus(B)["listening"] and bus(B).get("lastResyncAt") != resync1 and bus(B), timeout=45)
    check("B reconnects and resyncs while config-service is down (lastResyncAt moves, applied rises for every cache)",
          bool(back3) and all((back3.get("applied") or {}).get(c, 0) > applied1.get(c, 0) for c in CACHES),
          f"{applied1} -> {(back3 or {}).get('applied')}")
    check("after the resync B STILL authorises the known actor (the directory is served stale, not refused by the "
          "posture)", roles(B, probe) == ["CREDIT_OPS"], str(roles(B, probe)))
    check("after the resync B STILL refuses covenant-intel (a disabled capability stays disabled, never fail-open)",
          capability_refused(extract_covenants(B)), str(extract_covenants(B)))
    check("after the resync B STILL holds the stage-bound template (never an empty template list)",
          stage_bound(B, tpl))
    after = log_lines(b_log)[mark:]

    def warned(text):
        return any(" WARN " in ln and text in ln for ln in after)
    check("the resync forced a refresh of B's 600 s directory, which failed and served the last copy (WARN 'ACTOR_ROLE "
          "refresh failed … serving stale snapshot')", warned("ACTOR_ROLE refresh failed"), "".join(after[-20:]))
    check("…and of AI_GOVERNANCE (WARN 'AI_GOVERNANCE refresh failed … serving stale snapshot')",
          warned("AI_GOVERNANCE refresh failed"))
    check("…and of EMAIL_TEMPLATE (WARN 'EMAIL_TEMPLATE refresh failed … serving stale')",
          warned("EMAIL_TEMPLATE refresh failed"))
    dropped = [ln for ln in after if any(f"{m} fetch failed and no snapshot" in ln
                                         for m in ("ACTOR_ROLE", "AI_GOVERNANCE", "EMAIL_TEMPLATE"))]
    check("no probed read found its cache dropped ('<master> fetch failed and no snapshot …' never logged)",
          not dropped, "".join(dropped)[:600])
    check("the cache bus logged nothing at ERROR across the outage",
          not any(" ERROR " in ln and "Cache invalidation bus" in ln for ln in after))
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
    section("8. SQLite: no bus, unchanged bodies")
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
