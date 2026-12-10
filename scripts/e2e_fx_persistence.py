#!/usr/bin/env python3
"""limit-service's governed FX table is persisted (G1 known gap, docs/DEPLOYMENT-HA-DR.md §8).

The FX table (rates, maker-checker proposals, day anchors) used to live in JVM memory: a restart reset it to the seed
and a second instance held its own rates. It now lives in limit-service's database (V2.102, both migration lines).

This suite boots a PRIVATE limit-service on an OS-assigned port over a temporary HELIX_DATA_DIR. It reads the shared
stack's config-service for the ACTOR_ROLE directory only (read-only: nothing here writes a master). Every other
*_SERVICE_URL is pinned to a released free port, so nothing falls through to the shared stack. It then:
  1. reads the seeded table (the six seeded rates, exactly as before persistence);
  2. moves GBP out of band through a maker-checker proposal (treasury.ops proposes, ops.checker approves) and leaves a
     second, EUR proposal PENDING;
  3. stops limit-service and boots it again over the SAME data;
  4. asserts the approved GBP rate, its MAKER_CHECKER provenance, the snapshot version and both proposals survive, the
     seed was NOT re-applied, and the PENDING proposal is still actionable after the restart (SoD included);
  5. counts the rows in fx_rates / fx_rate_proposals directly.

Needs: the shared stack's config-service on :8081 (scripts/run-all.sh), limit-service/target/limit-service.jar.
"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAR = os.path.join(ROOT, "limit-service", "target", "limit-service.jar")
CONFIG = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081")
SEED = {"INR": 1.0, "AED": 22.8, "USD": 83.0, "EUR": 90.0, "GBP": 105.0, "SGD": 61.0}
URL_VARS = ["CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL", "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL",
            "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL", "COPILOT_SERVICE_URL", "LIMIT_SERVICE_URL",
            "WORKFLOW_SERVICE_URL", "AICAM_SERVICE_URL", "FINEXTRACT_SERVICE_URL", "AUTOSCORING_SERVICE_URL"]

passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  PASS  {name}")
    else:
        failed += 1
        print(f"  FAIL  {name}  {detail}")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(base, method, path, body=None, actor=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode() or "null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "null"
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw
    except Exception as e:  # noqa: BLE001 — connection refused while booting
        return 0, str(e)


def boot(port, data_dir, log_path, dead):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": data_dir})
    for v in URL_VARS:
        env[v] = f"http://127.0.0.1:{dead}"
    env["CONFIG_SERVICE_URL"] = CONFIG
    log = open(log_path, "ab")
    p = subprocess.Popen(["java", "-jar", JAR], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 180
    while time.time() < deadline:
        if p.poll() is not None:
            return p, None
        st, h = call(base, "GET", "/actuator/health", timeout=3)
        if st == 200 and isinstance(h, dict) and h.get("status") == "UP":
            # the seed runs after the web server starts: wait until the table answers
            st, fx = call(base, "GET", "/api/limits/eod/fx", timeout=5)
            if st == 200 and isinstance(fx, dict) and (fx.get("rates") or {}).get("USD"):
                return p, base
        time.sleep(1)
    return p, None


def stop(p):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=10)


def main():
    if not os.path.exists(JAR):
        print(f"FATAL: {JAR} is missing — build limit-service first")
        return 1
    st, _ = call(CONFIG, "GET", "/actuator/health", timeout=5)
    if st != 200:
        print(f"FATAL: config-service at {CONFIG} is not up (the ACTOR_ROLE directory) — start the stack first")
        return 1
    tmp = tempfile.mkdtemp(prefix="helix-fx-persist-")
    data = os.path.join(tmp, "data")
    os.makedirs(data)
    log = os.path.join(tmp, "limit.log")
    port, dead = free_port(), free_port()
    proc = None
    try:
        print("== 1. A private limit-service over a fresh database: the seeded table ==")
        proc, base = boot(port, data, log, dead)
        check("the private limit-service boots and answers the FX table", base is not None,
              f"see {log}")
        if base is None:
            return 1
        st, fx = call(base, "GET", "/api/limits/eod/fx")
        rates = (fx or {}).get("rates") or {}
        check("the six seeded rates read exactly as the in-memory seed did",
              all(rates.get(c) == v for c, v in SEED.items()), str(rates))
        check("the base currency is INR at 1.0", fx.get("base") == "INR" and rates.get("INR") == 1.0, str(fx.get("base")))
        v0 = fx.get("version", fx.get("snapshotVersion"))

        print("== 2. A maker-checker GBP move, and a EUR proposal left PENDING ==")
        gbp_up = round(SEED["GBP"] * 1.15, 4)
        st, pa = call(base, "POST", "/api/limits/eod/fx/proposals",
                      {"currency": "GBP", "rate": gbp_up, "reason": "fx persistence: GBP repricing"}, actor="treasury.ops")
        check("treasury.ops proposes an out-of-band GBP move (PENDING)",
              st == 200 and (pa or {}).get("status") == "PENDING", f"{st} {pa}")
        st, b = call(base, "POST", f"/api/limits/eod/fx/proposals/{(pa or {}).get('id')}/approve", {}, actor="treasury.ops")
        check("the maker cannot approve their own move (403)", st == 403, f"{st} {b}")
        st, ap = call(base, "POST", f"/api/limits/eod/fx/proposals/{(pa or {}).get('id')}/approve",
                      {"note": "checked vs screen"}, actor="ops.checker")
        check("ops.checker approves: GBP moves", st == 200 and (ap or {}).get("status") == "APPROVED"
              and (ap or {}).get("current") == gbp_up, f"{st} {ap}")
        eur_up = round(SEED["EUR"] * 1.2, 4)
        st, pe = call(base, "POST", "/api/limits/eod/fx/proposals",
                      {"currency": "EUR", "rate": eur_up, "reason": "fx persistence: pending across a restart"},
                      actor="treasury.ops")
        check("a EUR proposal is recorded PENDING", st == 200 and (pe or {}).get("status") == "PENDING", f"{st} {pe}")
        st, before = call(base, "GET", "/api/limits/eod/fx")
        v1 = before.get("version", before.get("snapshotVersion"))
        prov_before = (before.get("provenance") or {}).get("GBP") or {}
        check("before the restart: GBP at the approved rate, MAKER_CHECKER by treasury.ops / ops.checker",
              (before.get("rates") or {}).get("GBP") == gbp_up and prov_before.get("method") == "MAKER_CHECKER"
              and prov_before.get("approvedBy") == "ops.checker", str(prov_before))
        check("the snapshot version moved with the approval", v1 is not None and v1 != v0, f"{v0} -> {v1}")

        print("== 3. Stop limit-service and boot it again over the SAME data ==")
        stop(proc)
        proc, base = boot(port, data, log, dead)
        check("limit-service boots again over the same database", base is not None, f"see {log}")
        if base is None:
            return 1

        print("== 4. The table survived the restart; the seed was not re-applied ==")
        st, after = call(base, "GET", "/api/limits/eod/fx")
        ar = (after or {}).get("rates") or {}
        check("GBP still reads the approved rate (the seed did NOT reset it to 105.0)",
              ar.get("GBP") == gbp_up, f"GBP={ar.get('GBP')}")
        check("every other rate is unchanged", all(ar.get(c) == v for c, v in SEED.items() if c != "GBP"), str(ar))
        prov = (after.get("provenance") or {}).get("GBP") or {}
        check("GBP's provenance survived: MAKER_CHECKER, maker treasury.ops, checker ops.checker, the proposal id",
              prov.get("method") == "MAKER_CHECKER" and prov.get("refreshedBy") == "treasury.ops"
              and prov.get("approvedBy") == "ops.checker" and prov.get("proposalId") == (pa or {}).get("id"), str(prov))
        check("the snapshot version is the one before the restart", after.get("version", after.get("snapshotVersion")) == v1,
              f"{after.get('version', after.get('snapshotVersion'))} vs {v1}")
        check("the PENDING proposal is still counted", (after.get("pendingProposals") or 0) >= 1, str(after.get("pendingProposals")))
        st, props = call(base, "GET", "/api/limits/eod/fx/proposals")
        by_id = {p.get("id"): p for p in (props if isinstance(props, list) else [])}
        check("both proposals survived with their status (APPROVED, PENDING)",
              (by_id.get((pa or {}).get("id")) or {}).get("status") == "APPROVED"
              and (by_id.get((pe or {}).get("id")) or {}).get("status") == "PENDING", str(list(by_id.values()))[:400])
        st, b = call(base, "POST", f"/api/limits/eod/fx/proposals/{(pa or {}).get('id')}/approve", {}, actor="finance.ops")
        check("the APPROVED proposal still cannot be applied twice (409)", st == 409, f"{st} {b}")
        st, b = call(base, "POST", f"/api/limits/eod/fx/proposals/{(pe or {}).get('id')}/approve", {}, actor="treasury.ops")
        check("after the restart the maker still cannot approve their own proposal (403)", st == 403, f"{st} {b}")
        st, ae = call(base, "POST", f"/api/limits/eod/fx/proposals/{(pe or {}).get('id')}/approve",
                      {"note": "after restart"}, actor="ops.checker")
        check("the proposal left PENDING across the restart is approved by a second person: EUR moves",
              st == 200 and (ae or {}).get("current") == eur_up, f"{st} {ae}")

        print("== 5. The rows are in the database ==")
        db = os.path.join(data, "limit.db")
        try:
            c = sqlite3.connect(db)
            n_rates = c.execute("select count(*) from fx_rates").fetchone()[0]
            n_props = c.execute("select count(*) from fx_rate_proposals").fetchone()[0]
            gbp_db = c.execute("select rate from fx_rates where currency = 'GBP'").fetchone()
            c.close()
            check("fx_rates holds one row per currency (6)", n_rates == 6, str(n_rates))
            check("fx_rate_proposals holds both proposals", n_props == 2, str(n_props))
            check("the GBP row in the table is the approved rate", gbp_db is not None and gbp_db[0] == gbp_up, str(gbp_db))
        except sqlite3.Error as e:
            check("the FX tables are readable in limit.db", False, str(e))
    finally:
        stop(proc)
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n== e2e_fx_persistence: {passed} passed, {failed} failed ==")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
