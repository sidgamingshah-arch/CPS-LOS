#!/usr/bin/env python3
"""
ENG-04 — limit-service's partitioned ledger locks on PostgreSQL (docs/DEPLOYMENT-HA-DR.md §4 / §7 / §8).

Until ENG-04 every ledger / tree / EOD / country / FI write in limit-service took ONE advisory key
(`limit-ledger:all`). Now each write takes exactly the partitions it reads-then-writes — `limit-tree` (root id),
`limit-obligor` (CIF), `limit-reference` (TXN/<ref>, APP/<deal>, FI/<id>), `limit-cap` (COUNTRY/<ISO>) — in ONE
`KeyedLock.lockAll` call, in one global order. This drill proves the four properties that change asks for:

  0  the profile: limit-service on PostgreSQL registers the four partition namespaces and no `limit-ledger`
  a  DIFFERENT trees proceed in parallel: with tree A's key held from an outside psql session, a utilisation on
     tree B completes at once while tree A's waits (visible as an ungranted advisory lock); releasing A lets it finish
  b  the SAME tree is serialised and the ledger stays consistent: two draws on the held tree both wait; 20 parallel
     draws of 1/10 of a line's headroom -> exactly 10 confirmed, outstanding moved by exactly the confirmed ledger,
     never past the line (no lost update, no over-utilisation)
  c  overlapping multi-key operations do not deadlock: requests drawing two trees of one obligor in OPPOSITE action
     orders, EOD runs (every tree key) and single-tree draws, all at once -> every request 200, every balance equal to
     its ledger, no `deadlock detected` in the PostgreSQL log
  d  one transaction reference posted concurrently books ONCE — 10 parallel posts on one line, and 10 parallel posts
     of the same ref on TWO different trees (the reference key is the only key they share)
  e  a country cap is one partition: parallel draws by two obligors under one capped country keep the cap's
     outstanding equal to the confirmed ledger; the country key is normalised (" sg " / "sg-mas" name the cap "SG")
  e2 maintenance (freeze) waits only on its own tree; 4 concurrent approvals of one FI transaction: one decides, one
     utilisation is booked, the department's gross OSUC rolls once
  g  a UTILISE racing a limit cancellation (Theme Q): the cancellation's approval queued behind a UTILISE on the
     same tree reads the line only after the lock — 409 LIMIT_UTILISED, the outstanding equal to the ledger, nothing
     CLOSED (an entity read before the lock would hand back the undrawn line and close it over the draw)
  f  SQLite unchanged: limit-service with HELIX_DB unset boots, draws, replays a ref once and runs EOD

SELF-CONTAINED: a private PostgreSQL 16 cluster (scripts/_pg_harness) on an OS-assigned port, a private config-service
and limit-service on OS-assigned ports (scripts/_ai_safety_harness.Stack, every *_SERVICE_URL pinned) — never the
shared stack (8080-8093 / 8101-8110). Without PostgreSQL binaries it SKIPS with a NOTE (exit 0).

Run:  python3 scripts/e2e_limit_ledger_partition.py     (needs: mvn -DskipTests clean package; PostgreSQL 16)
Env:  HELIX_PG_BIN (the dir holding initdb / pg_ctl), HELIX_PG_RUN_AS (when root; default postgres). ~3 min.
"""
import concurrent.futures as cf
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _pg_harness as PG  # noqa: E402

R = H.Results()
check = R.check
call = H.call
SUF = str(int(time.time()))[-6:]
PP = "product.processor"


def section(t):
    print(f"\n== {t} ==", flush=True)


def jhash(s):
    """Java's String.hashCode — the two ints KeyedLock takes pg_advisory_xact_lock on."""
    h = 0
    for ch in s.encode("utf-16-be").decode("utf-16-be"):
        for unit in ([ord(ch)] if ord(ch) < 0x10000 else
                     [0xD800 + ((ord(ch) - 0x10000) >> 10), 0xDC00 + ((ord(ch) - 0x10000) & 0x3FF)]):
            h = (31 * h + unit) & 0xFFFFFFFF
    return h - (1 << 32) if h >= (1 << 31) else h


def parallel(n, fn):
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        return list(ex.map(fn, range(n)))


if PG.find_bin() is None:
    print("\nNOTE: no PostgreSQL binaries found (initdb / pg_ctl; set HELIX_PG_BIN) — the ENG-04 partition drill needs "
          "a private PostgreSQL 16 cluster and is SKIPPED.")
    print(f"\nRESULT: {R.passed} passed, {R.failed} failed (skipped: no PostgreSQL)")
    sys.exit(0)


class Holder:
    """An outside psql session holding session-level advisory locks until release()."""

    def __init__(self, pg, pairs):
        psql = os.path.join(pg.bin, "psql")
        psql = psql if os.path.exists(psql) else "psql"
        self.p = subprocess.Popen([psql, "-h", "127.0.0.1", "-p", str(pg.port), "-U", pg.user, "-d", pg.database,
                                   "-X", "-q", "-tA"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1)
        for a, b in pairs:
            self.p.stdin.write(f"select pg_advisory_lock({a}, {b});\n")
        self.p.stdin.write("select 'HELD';\n")
        self.p.stdin.flush()
        deadline = time.time() + 30
        while time.time() < deadline:
            line = self.p.stdout.readline()
            if line.strip() == "HELD":
                return
            if line == "" and self.p.poll() is not None:
                break
        raise RuntimeError("the psql holder did not take its locks")

    def release(self):
        try:
            self.p.stdin.write("select pg_advisory_unlock_all();\n\\q\n")
            self.p.stdin.flush()
            self.p.wait(timeout=20)
        except Exception:
            self.p.kill()


def tree_pair(root_id):
    return jhash("limit-tree"), jhash(str(root_id))


pg = None
stack = None
sq = None
try:
    section("boot: a private PostgreSQL 16 cluster, config-service + limit-service on HELIX_DB=postgres")
    pg = PG.PgCluster(label="eng04").start()
    env = {"HELIX_DB": "postgres", "HELIX_DB_URL": pg.jdbc_url, "HELIX_DB_USER": pg.user}
    stack = H.Stack(["limit"], env, "eng04pg")
    stack.start()
    L = stack.url("limit")
    check(f"private PostgreSQL on 127.0.0.1:{pg.port}; config + limit UP on OS-assigned ports "
          f"({stack.ports['config']}, {stack.ports['limit']})", True)

    def waiters():
        return int(pg.rows("select count(*) from pg_locks where locktype = 'advisory' and not granted")[0][0])

    def make_tree(cif, amount=1_000_000_000.0, country="IN"):
        st, root = call(L, "POST", "/api/limits/root", {
            "cif": cif, "code": "OBLIGOR", "sanctionedAmount": amount, "currency": "INR", "tenorMonths": 60,
            "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": country, "fungible": False},
            actor="credit.ops")
        assert st == 200, f"root {st} {root}"
        st, line = call(L, "POST", f"/api/limits/{root['id']}/child", {
            "code": "WC", "productType": "WORKING_CAPITAL", "classification": "FUND_BASED", "revolving": True,
            "sanctionedAmount": amount, "currency": "INR", "tenorMonths": 12, "fungible": False},
            actor="credit.ops")
        assert st == 200, f"child {st} {line}"
        return root, line

    def draw(cif, line_ref, amount, ref=None, action="UTILISE"):
        a = {"lineId": line_ref, "action": action, "amount": amount, "currency": "INR"}
        if ref:
            a["transactionRef"] = ref
        return call(L, "POST", "/api/limits/utilise", {"cif": cif, "productProcessor": "ENG04", "actions": [a]},
                    actor=PP, timeout=120)

    def node(line_ref):
        return call(L, "GET", f"/api/limits/line/{line_ref}")[1]

    def ledger(where):
        return float(pg.rows("select coalesce(sum(base_amount), 0) from limits.utilisations "
                             f"where status = 'CONFIRMED' and {where}")[0][0] or 0)

    # ================================================================= 0. profile
    section("0. the profile: the four partition namespaces, no global ledger key")
    st, db = call(L, "GET", "/api/schema/database")
    ns = (db or {}).get("keyedLockNamespaces") or []
    check(f"limit-service on POSTGRES registers limit-tree / limit-obligor / limit-reference / limit-cap ({ns})",
          st == 200 and db.get("vendor") == "POSTGRES"
          and {"limit-tree", "limit-obligor", "limit-reference", "limit-cap"} <= set(ns), f"{st} {db}")
    check("no `limit-ledger` namespace is registered any more (the one global key is gone)",
          "limit-ledger" not in ns, str(ns))

    cif_a, cif_b = f"ENG04-A-{SUF}", f"ENG04-B-{SUF}"
    root_a, line_a = make_tree(cif_a)
    root_b, line_b = make_tree(cif_b)

    # ================================================================= a. different trees in parallel
    section("a. different trees proceed in parallel")
    hold = Holder(pg, [tree_pair(root_a["id"])])
    box = {}
    ta = threading.Thread(target=lambda: box.__setitem__("a", draw(cif_a, line_a["reference"], 1_000_000.0)))
    ta.start()
    PG.wait_until(lambda: waiters() >= 1, timeout=15, step=0.2)
    w_a = waiters()
    t0 = time.time()
    st_b, r_b = draw(cif_b, line_b["reference"], 1_000_000.0)
    dt = time.time() - t0
    a_waiting = ta.is_alive()
    check(f"with tree A's key held outside the JVM, tree A's utilisation WAITS (ungranted advisory locks: {w_a})",
          w_a >= 1 and a_waiting, f"waiters={w_a} alive={a_waiting}")
    check(f"... while tree B's utilisation completes at once ({dt:.2f}s, confirmed) — different trees do not wait "
          "for each other", st_b == 200 and r_b.get("success") and dt < 10 and ta.is_alive(), f"{st_b} {r_b}")
    hold.release()
    ta.join(timeout=60)
    st_a, r_a = box.get("a", (0, {}))
    check("releasing tree A lets its waiting utilisation finish, confirmed", st_a == 200 and r_a.get("success"),
          f"{st_a} {r_a}")
    hold = Holder(pg, [(jhash("limit-cap"), jhash("COUNTRY/IN"))])
    t0 = time.time()
    outs = parallel(2, lambda i: draw([cif_a, cif_b][i], [line_a, line_b][i]["reference"], 1_000_000.0))
    dt = time.time() - t0
    hold.release()
    check(f"a country with NO cap row is no partition: with COUNTRY/IN held outside, draws of two IN obligors both "
          f"complete ({dt:.2f}s)", all(s == 200 and b.get("success") for s, b in outs) and dt < 10, str(outs))

    # ================================================================= b. same tree serialised
    section("b. the same tree is serialised; the ledger stays consistent")
    hold = Holder(pg, [tree_pair(root_a["id"])])
    res = {}
    ths = [threading.Thread(target=lambda i=i: res.__setitem__(i, draw(cif_a, line_a["reference"], 500_000.0)))
           for i in range(2)]
    for t in ths:
        t.start()
    PG.wait_until(lambda: waiters() >= 2, timeout=15, step=0.2)
    w = waiters()
    both_wait = all(t.is_alive() for t in ths)
    hold.release()
    for t in ths:
        t.join(timeout=60)
    check(f"two utilisations of the held tree BOTH wait ({w} ungranted), then both complete once it is released",
          w >= 2 and both_wait and all(res.get(i, (0, {}))[0] == 200 and res[i][1].get("success") for i in range(2)),
          f"waiters={w} {res}")

    cif_s = f"ENG04-S-{SUF}"
    root_s, line_s = make_tree(cif_s, amount=100_000_000.0)
    before = node(line_s["reference"])
    slice_ = float(int(before["available"] / 10))
    out = parallel(20, lambda i: draw(cif_s, line_s["reference"], slice_, ref=f"ENG04-PAR-{SUF}-{i:02d}"))
    succ = sum(1 for s, b in out if s == 200 and b.get("success"))
    after = node(line_s["reference"])
    booked = ledger(f"transaction_ref like 'ENG04-PAR-{SUF}-%' and action = 'UTILISE'")
    check(f"20 parallel draws of 1/10 of one line's headroom: exactly 10 confirmed ({succ}), the rest refused "
          "(all 200)", succ == 10 and all(s == 200 for s, _ in out), f"{[(s, (b or {}).get('success')) for s, b in out]}")
    check(f"outstanding moved by exactly the confirmed ledger ({after['outstanding']} = {booked}), never past the "
          f"line (available {after['available']})",
          abs((after["outstanding"] - before["outstanding"]) - booked) < 1 and abs(booked - 10 * slice_) < 1
          and after["available"] >= -0.5, f"before={before} after={after} ledger={booked}")
    rootv = call(L, "GET", f"/api/limits/view?cif={H.q(cif_s)}")[1]
    rootn = next(n for n in rootv["nodes"] if n["level"] == 0)
    check("the obligor root rolled up the same amount (no lost update on the shared ancestor)",
          abs(rootn["outstanding"] - after["outstanding"]) < 1, f"root={rootn} line={after}")

    # ================================================================= c. no deadlock
    section("c. overlapping multi-key operations do not deadlock")
    cif_m = f"ENG04-M-{SUF}"
    root_m1, line_m1 = make_tree(cif_m)
    root_m2, line_m2 = make_tree(cif_m)
    others = [make_tree(f"ENG04-C{i}-{SUF}") for i in range(4)]

    def two_tree(i):
        a1 = {"lineId": line_m1["reference"], "action": "UTILISE", "amount": 10_000.0, "currency": "INR"}
        a2 = {"lineId": line_m2["reference"], "action": "UTILISE", "amount": 10_000.0, "currency": "INR"}
        acts = [a1, a2] if i % 2 == 1 else [a2, a1]
        return call(L, "POST", "/api/limits/utilise", {"cif": cif_m, "productProcessor": "ENG04", "actions": acts},
                    actor=PP, timeout=120)

    def mixed(i):
        k = i % 4
        if k == 0:
            return ("eod",) + call(L, "POST", "/api/limits/eod/run", actor="eod.batch", timeout=120)
        if k in (1, 2):
            return ("two",) + two_tree(k)   # k=1 lines (M1, M2), k=2 lines (M2, M1): opposite orders
        root, line = others[(i // 4) % len(others)]   # i = 3, 7, 11, … spreads over all four trees
        return ("one",) + draw(root["cif"], line["reference"], 10_000.0)

    out = parallel(32, mixed)
    bad = [(k, s, b) for k, s, b in out if s != 200 or (k != "eod" and not b.get("success"))]
    check(f"32 concurrent requests — 8 EOD runs (every tree key), 16 two-tree draws in OPPOSITE orders, 8 single-tree "
          f"draws: every one 200 and confirmed ({len(out) - len(bad)}/{len(out)})", not bad, str(bad[:3]))
    log = ""
    try:
        log = open(os.path.join(pg.dir, "postgres.log")).read()
    except OSError:
        pass
    check("no `deadlock detected` in the PostgreSQL log", "deadlock detected" not in log)
    m1, m2 = node(line_m1["reference"]), node(line_m2["reference"])
    l1 = ledger(f"limit_node_id = {line_m1['id']}")
    l2 = ledger(f"limit_node_id = {line_m2['id']}")
    check(f"both trees of the two-tree obligor equal their ledgers ({m1['outstanding']} = {l1}, "
          f"{m2['outstanding']} = {l2}; 16 × 10 000 each)",
          abs(m1["outstanding"] - l1) < 1 and abs(m2["outstanding"] - l2) < 1 and abs(l1 - 160_000) < 1
          and abs(l2 - 160_000) < 1, f"{m1} {m2} {l1} {l2}")
    st, runs = call(L, "GET", "/api/limits/eod/runs")
    mine = (runs or [])[:8]   # newest first: the 8 EOD runs this section raced against the draws
    last = (mine or [{}])[0]
    check(f"every one of the 8 concurrent EOD runs completed with no reconciliation variance ({len(runs or [])} runs, "
          f"variances {[r.get('varianceCount') for r in mine]})",
          st == 200 and len(mine) == 8 and all(r.get("varianceCount") == 0 for r in mine), f"{st} {mine[:2]}")

    # ================================================================= d. one reference books once
    section("d. one transaction reference posted concurrently books once")
    ref = f"ENG04-ONE-{SUF}"
    out = parallel(10, lambda i: draw(cif_b, line_b["reference"], 2_000_000.0, ref=ref))
    rows = pg.rows(f"select count(*) from limits.utilisations where transaction_ref = '{ref}' and status = 'CONFIRMED'")
    check("10 parallel posts of ONE ref on one line: one booking, nine idempotent replies (all 200)",
          rows[0][0] == "1" and all(s == 200 and b.get("success") for s, b in out), f"rows={rows} {out[:2]}")
    ref2 = f"ENG04-X-{SUF}"
    trees = [(cif_a, line_a), (cif_b, line_b)]
    out = parallel(10, lambda i: draw(trees[i % 2][0], trees[i % 2][1]["reference"], 3_000_000.0, ref=ref2))
    rows = pg.rows(f"select count(*), count(distinct limit_node_id) from limits.utilisations "
                   f"where transaction_ref = '{ref2}' and status = 'CONFIRMED'")
    check("10 parallel posts of ONE ref split across TWO different trees (the ref key is all they share): one "
          f"booking ({rows[0][0]} row on {rows[0][1]} line)", rows[0][0] == "1"
          and all(s == 200 and b.get("success") for s, b in out), f"rows={rows} {out[:2]}")

    # ================================================================= e. country cap
    section("e. a country cap is one partition; its key is normalised")
    st, cl = call(L, "POST", "/api/limits/country", {"country": " sg ", "overallLimit": 50_000_000_000.0,
                                                      "currency": "INR", "externalRating": "AA"}, actor="credit.ops")
    check("a cap upserted as ' sg ' is stored under the normalised key SG",
          st == 200 and cl.get("country") == "SG", f"{st} {cl}")
    st, cv = call(L, "GET", "/api/limits/country/sg-mas")
    check("the cap reads back under any spelling the normaliser maps to SG ('sg-mas')",
          st == 200 and cv.get("country") == "SG", f"{st} {cv}")
    capped = [make_tree(f"ENG04-SG{i}-{SUF}", country="SG-MAS") for i in range(2)]
    out = parallel(20, lambda i: draw(capped[i % 2][0]["cif"], capped[i % 2][1]["reference"], 1_000_000.0,
                                      ref=f"ENG04-SG-{SUF}-{i:02d}"))
    st, cv = call(L, "GET", "/api/limits/country/SG")
    booked = ledger(f"transaction_ref like 'ENG04-SG-{SUF}-%' and action = 'UTILISE'")
    check(f"20 parallel draws by two obligors under the SG cap: all confirmed, the cap's outstanding = the ledger "
          f"({cv.get('outstanding')} = {booked})",
          all(s == 200 and b.get("success") for s, b in out) and abs(cv.get("outstanding", -1) - booked) < 1
          and abs(booked - 20_000_000) < 1, f"{cv} {booked} {[s for s, _ in out]}")

    hold = Holder(pg, [(jhash("limit-cap"), jhash("COUNTRY/SG"))])
    box = {}
    tc = threading.Thread(target=lambda: box.__setitem__("c", draw(capped[0][0]["cif"], capped[0][1]["reference"],
                                                                   1_000_000.0)))
    tc.start()
    PG.wait_until(lambda: waiters() >= 1, timeout=15, step=0.2)
    st_i, r_i = draw(cif_b, line_b["reference"], 1_000_000.0)
    sg_waits = tc.is_alive()
    hold.release()
    tc.join(timeout=60)
    check("with COUNTRY/SG held outside, a draw under the SG cap waits while an uncapped IN draw completes; then it "
          "lands", sg_waits and st_i == 200 and r_i.get("success") and box.get("c", (0, {}))[0] == 200
          and box["c"][1].get("success"), f"waits={sg_waits} in={st_i} {box}")

    # ================================================================= e2. maintenance + FI on their partitions
    section("e2. maintenance waits on its own tree only; an FI decision books once under its keys")
    hold = Holder(pg, [tree_pair(root_a["id"])])
    box = {}
    tf = threading.Thread(target=lambda: box.__setitem__("f", call(L, "POST", f"/api/limits/{line_a['id']}/freeze",
                                                                   {"reason": "ENG-04 drill"}, actor="credit.ops")))
    tf.start()
    PG.wait_until(lambda: waiters() >= 1, timeout=15, step=0.2)
    st_x, ext = call(L, "POST", f"/api/limits/{line_b['id']}/extend", {"expiryDate": "2031-12-31"}, actor="credit.ops")
    freeze_waits = tf.is_alive()
    hold.release()
    tf.join(timeout=60)
    st_f, fz = box.get("f", (0, {}))
    check("a freeze of a line on the held tree waits while an extend on another tree completes; then the freeze "
          "lands", freeze_waits and st_x == 200 and st_f == 200 and fz.get("status") == "FROZEN",
          f"waits={freeze_waits} extend={st_x} freeze={st_f} {fz}")
    call(L, "POST", f"/api/limits/{line_a['id']}/unfreeze", actor="credit.ops")
    st, dl = call(L, "POST", "/api/limits/department", {"country": "sg", "department": "fi", "limit": 1e10,
                                                         "currency": "INR", "cashCollateral": 0}, actor="credit.ops")
    check("a department cap upserted as ('sg', 'fi') lands under (SG, FI)",
          st == 200 and dl.get("country") == "SG" and dl.get("department") == "FI", f"{st} {dl}")
    cp0, ln0 = capped[0]
    st, fi = call(L, "POST", "/api/limits/fi/transactions", {
        "cif": cp0["cif"], "country": "Sg", "department": "Fi", "lineId": ln0["reference"],
        "facilityType": "WORKING_CAPITAL", "amount": 4_000_000.0, "currency": "INR", "productProcessor": "ENG04"},
        actor="fi.maker")
    out = parallel(4, lambda i: call(L, "POST", f"/api/limits/fi/transactions/{fi['id']}/decision",
                                     {"approve": True, "comment": "ENG-04"}, actor=f"fi.checker{i}"))
    ok = [b for s, b in out if s == 200]
    st, cv = call(L, "GET", "/api/limits/country/SG")
    dept = next((d for d in cv.get("departments", []) if d.get("department") == "FI"), {})
    fi_rows = pg.rows(f"select count(*) from limits.utilisations where transaction_ref = '{fi['fid']}' "
                      "and status = 'CONFIRMED'")[0][0]
    check(f"4 concurrent approvals of one FI transaction: one decides ({len(ok)} × 200, the rest 409 'already "
          f"decided'), one utilisation booked ({fi_rows}), the department's gross OSUC rolled once "
          f"({dept.get('grossOsuc')})",
          len(ok) == 1 and all(s == 409 for s, _ in out if s != 200) and fi_rows == "1"
          and abs((dept.get("grossOsuc") or 0) - 4_000_000) < 1, f"{[(s, (b or {}).get('message')) for s, b in out]} {dept}")

    # ================================================================= g. a UTILISE racing a limit cancellation
    section("g. a UTILISE racing a limit cancellation (Theme Q): the cancellation reads the line only after the lock")
    cif_g = f"ENG04-G-{SUF}"
    root_g, line_g = make_tree(cif_g, amount=100_000_000.0)
    app_g, fac_g = f"ENG04-APP-{SUF}", f"FAC-G-{SUF}"
    # A line names its deal and facility only when it is built from a deal (origination + decision), which this private
    # stack does not run: the drill stamps the two identifying columns on its own line, in its own database.
    pg.psql(pg.database, f"update limits.limit_nodes set application_ref = '{app_g}' where id = {root_g['id']}")
    pg.psql(pg.database, f"update limits.limit_nodes set application_ref = '{app_g}', facility_ref = '{fac_g}' "
                         f"where id = {line_g['id']}")
    st, lcn = call(L, "POST", "/api/limits/cancellations", {"applicationRef": app_g, "facilityRef": fac_g,
                                                             "reason": "ENG-04 drill"}, actor="credit.ops")
    check("an undrawn facility line's cancellation is REQUESTED (credit.ops)",
          st == 200 and (lcn or {}).get("status") == "REQUESTED", f"{st} {lcn}")
    hold = Holder(pg, [tree_pair(root_g["id"])])
    box = {}
    g_ref = f"ENG04-G-{SUF}"
    tu = threading.Thread(target=lambda: box.__setitem__("u", draw(cif_g, line_g["reference"], 5_000_000.0,
                                                                   ref=g_ref)))
    tu.start()
    PG.wait_until(lambda: waiters() >= 1, timeout=15, step=0.2)
    tcx = threading.Thread(target=lambda: box.__setitem__("c", call(
        L, "POST", f"/api/limits/cancellations/{lcn['id']}/approve", {"reason": "ENG-04 drill"}, actor="credit.head",
        timeout=120)))
    tcx.start()
    PG.wait_until(lambda: waiters() >= 2, timeout=15, step=0.2)
    w_g = waiters()
    queued = tu.is_alive() and tcx.is_alive()
    hold.release()   # the first waiter (the UTILISE) is granted the tree key first
    tu.join(timeout=60)
    tcx.join(timeout=60)
    st_u, r_u = box.get("u", (0, {}))
    st_c, r_c = box.get("c", (0, {}))
    check(f"with the tree held outside, a UTILISE of 5 000 000 queues first and the approval of the cancellation "
          f"second ({w_g} ungranted); released, the UTILISE is confirmed",
          queued and w_g >= 2 and st_u == 200 and (r_u or {}).get("success"), f"waiters={w_g} {st_u} {r_u}")
    msg_c = str((r_c or {}).get("message"))
    check("the approval that waited behind it is refused 409 LIMIT_UTILISED naming the 5 000 000 outstanding — it "
          "read the line AFTER the lock, not the stale undrawn line it would have cached before it",
          st_c == 409 and "LIMIT_UTILISED" in msg_c and "5000000" in msg_c and line_g["reference"] in msg_c,
          f"{st_c} {r_c}")
    after_g = node(line_g["reference"])
    booked_g = ledger(f"limit_node_id = {line_g['id']}")
    rootv_g = call(L, "GET", f"/api/limits/view?cif={H.q(cif_g)}")[1]
    rootn_g = next(n for n in rootv_g["nodes"] if n["level"] == 0)
    st, lcn_after = call(L, "GET", f"/api/limits/cancellations/{lcn['id']}")
    check(f"the line stays {after_g.get('status')} with its outstanding equal to the confirmed ledger "
          f"({after_g.get('outstanding')} = {booked_g}) and to the root's ({rootn_g.get('outstanding')}); the "
          f"cancellation stays {lcn_after.get('status')} — no utilisation lost on a CLOSED line",
          after_g.get("status") == "ACTIVE" and abs(after_g["outstanding"] - booked_g) < 1
          and abs(booked_g - 5_000_000) < 1 and abs(rootn_g["outstanding"] - after_g["outstanding"]) < 1
          and lcn_after.get("status") == "REQUESTED", f"{after_g} {booked_g} {rootn_g} {lcn_after}")

except Exception as e:  # noqa: BLE001 — a drill that cannot run is a FAIL with its reason
    check("the PostgreSQL drill ran", False, f"{type(e).__name__}: {e}")
finally:
    if stack:
        print(f"  (logs: {stack.log_dir})")
        stack.stop()
    if pg:
        pg.stop()

# ================================================================= f. SQLite unchanged
section("f. SQLite unchanged: the locks are no-ops")
try:
    sq = H.Stack(["limit"], {}, "eng04sq")
    sq.start()
    L = sq.url("limit")
    st, db = call(L, "GET", "/api/schema/database")
    check("HELIX_DB unset: limit-service on SQLITE (pool 1, single writer)",
          st == 200 and db.get("vendor") == "SQLITE" and db.get("concurrencyGuards") == "SINGLE_WRITER_CONNECTION",
          f"{st} {db}")
    st, root = call(L, "POST", "/api/limits/root", {
        "cif": f"ENG04-Q-{SUF}", "code": "OBLIGOR", "sanctionedAmount": 1e8, "currency": "INR", "country": "IN",
        "fungible": False}, actor="credit.ops")
    st2, line = call(L, "POST", f"/api/limits/{root['id']}/child", {
        "code": "WC", "productType": "WORKING_CAPITAL", "revolving": True, "sanctionedAmount": 1e8,
        "currency": "INR", "fungible": False}, actor="credit.ops")
    ref = f"ENG04-Q-{SUF}"
    outs = [call(L, "POST", "/api/limits/utilise", {"cif": f"ENG04-Q-{SUF}", "productProcessor": "ENG04", "actions": [
        {"lineId": line["reference"], "action": "UTILISE", "amount": 1e6, "currency": "INR",
         "transactionRef": ref}]}, actor=PP) for _ in range(3)]
    st3, ln = call(L, "GET", f"/api/limits/line/{line['reference']}")
    st4, run = call(L, "POST", "/api/limits/eod/run", actor="eod.batch")
    check("on SQLite a tree is built, a ref posted three times books once (outstanding 1 000 000) and EOD runs "
          "with no variance", st == 200 and st2 == 200 and all(s == 200 and b.get("success") for s, b in outs)
          and abs(ln.get("outstanding", 0) - 1e6) < 1 and st4 == 200 and run.get("varianceCount") == 0,
          f"{outs} {ln} {st4} {run}")
except Exception as e:  # noqa: BLE001
    check("the SQLite section ran", False, f"{type(e).__name__}: {e}")
finally:
    if sq:
        sq.stop()

print(f"\nRESULT: {R.passed} passed, {R.failed} failed")
sys.exit(1 if R.failed else 0)
