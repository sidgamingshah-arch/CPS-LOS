#!/usr/bin/env python3
"""ENG-03: the outbound timeouts hold against a peer that stalls (needs the built jars; binds only free ports).

  0. SWEEP NAMES. Every ScheduledSweep class in portfolio-service and decision-service is read from its Java source:
     its NAME constant, which name() returns, is the name its run-now door answers on. A class whose NAME cannot be
     read, a sweep made some other way and a sweep class in helix-common each fail the suite. Section 2 probes every
     name found; RUN_NOW_STAYS (empty) holds any run-now kept on the default route, with its reason.
  1. BODY STALL. A stub answers 200 + headers + 10 of 100 body bytes, then stalls. Through HelixRestClients with a
     2 s read timeout, the URL_CONNECTION transport, the JDK transport and a bare JDK client sent through
     HelixRestClients.send must each give up (scripts/http_timeouts/BodyStall.java, run against the helix-common
     embedded in config-service's jar).
  2. GATEWAY. A private gateway (free port) routes /workflow and /copilot to a stub that answers after 4 s, with the
     global response timeout set to 2 s: /workflow must 504 at ~2 s, /copilot (route metadata 300 s) must 200. Batch 3:
     /portfolio goes to the same stub. The three dashboard widget-run paths (a shared widget, a personal widget, the
     preview POST) ride portfolio-service-long and must 200. Batch 5: so do the three reads that resolve the reader's
     scope (the list, GET shared/{key}, GET personal/{key}), the PUT and DELETE that share the personal read's path,
     and the three report doors that resolve the reader's scope and then read the dataset's owners (the report run, the
     saved report run, the dataset rows read); the personal list, the two lint POSTs, the dataset list and the
     scheduled-send log stay on the default portfolio route and must 504 at ~2 s. Each portfolio sweep's run-now (each
     name section 0 found: the answer waits for the whole pass) rides the long route by its exact path and must 200;
     the sweep status read and a run-now of a name no portfolio sweep is registered under stay on the default route and
     must 504 at ~2 s. The monitoring sweep and its one-exposure form (the EWS scan per exposure, then a collections
     case on an escalation) ride portfolio-service-long too and must 200; /portfolio/api/monitoring/artifacts and
     .../sweep/<ref>/x stay on the default route and must 504 at ~2 s. /decision goes to the same stub: each scheduled
     decision sweep's run-now (each name section 0 found) rides decision-service-long by its exact path and must 200;
     the decision sweep status read and a run-now of an unregistered name stay on the default route and must 504 at
     ~2 s. The doors a person presses for such a pass (the MER sweep and reminders, the covenant run and alerts, the
     lifecycle outbox sweep) and the two re-sends (a commodity order's, an e-sign request's) ride decision-service-long
     too, each by its exact path, and must 200; the reads beside them and a deeper path no door holds stay on the
     default route and must 504 at ~2 s. The other commodity and e-sign doors whose fixed chain can pass 120 s (the
     Murabaha view, the purchase, the confirmations fetch, the sale; the e-sign first send with the request list on
     its path, refresh, cancel and readiness) ride decision-service-long by their exact paths and must 200; the
     commodity cancel and a deeper path beside each moved pattern stay on the default route and must 504 at ~2 s.

Usage: python3 scripts/e2e_http_timeouts.py   (after mvn -DskipTests package). Standard library only.
"""
import http.server
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        FAILS.append(name)


# Batch 5: the run-now probes are derived from the code, never typed. Each ScheduledSweep class in these services
# names its sweep in a NAME constant that name() returns, and POST /api/sweeps/{name}/run-now matches that name. A
# renamed or newly registered sweep therefore changes the path probed, and the probe fails unless the -long route
# holds the new path. A sweep class whose NAME cannot be read fails the suite, naming its file.
SWEEP_SERVICES = ("portfolio", "decision")
SWEEP_CLASS_RX = re.compile(r"\bclass\s+(\w+)\b[^{;]*?\bimplements\b[^{;]*?\bScheduledSweep\b")
SWEEP_NAME_RX = re.compile(r"\bstatic\s+final\s+String\s+NAME\s*=\s*\"([^\"]+)\"\s*;")
SWEEP_NAME_RETURNS_NAME_RX = re.compile(r"\bString\s+name\s*\(\s*\)\s*\{\s*return\s+NAME\s*;\s*\}")
# A sweep made some other way (an anonymous class, a bean method returning one) has no NAME the scan can read.
SWEEP_UNREADABLE_RX = re.compile(r"\bnew\s+ScheduledSweep\s*\(|\bScheduledSweep\s+\w+\s*\(")
# The registered sweeps whose run-now stays on the default route, each with the reason its pass cannot pass 120 s;
# each is probed for 504 instead of 200. Empty: every portfolio and decision sweep's pass can outlast 120 s (the
# -long route comments count each chain), so every run-now rides its service's -long route. An entry needs its
# counted chain in its reason, and must name a sweep the scan found.
RUN_NOW_STAYS = {"portfolio": {}, "decision": {}}


def java_sources(src_root):
    for dirpath, _, files in sorted(os.walk(src_root)):
        for fn in sorted(files):
            if fn.endswith(".java"):
                path = os.path.join(dirpath, fn)
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    yield path, fh.read()


def registered_sweeps(root=ROOT):
    """{service: {sweep name: class file}} for every ScheduledSweep class in portfolio- and decision-service."""
    print("== 0. the run-now probes are derived from the sweeps' NAME constants")
    shared = [os.path.relpath(path, root) for path, src in
              java_sources(os.path.join(root, "helix-common", "src", "main", "java")) if SWEEP_CLASS_RX.search(src)]
    check("no ScheduledSweep class is in helix-common (one would register in every service, unprobed here)",
          not shared, ", ".join(shared))
    out = {}
    for svc in SWEEP_SERVICES:
        src_root = os.path.join(root, f"{svc}-service", "src", "main", "java")
        names = {}
        unreadable = []
        for path, src in java_sources(src_root):
            rel = os.path.relpath(path, root)
            if SWEEP_UNREADABLE_RX.search(src):
                unreadable.append(rel)
            cls = SWEEP_CLASS_RX.search(src)
            if cls:
                m = SWEEP_NAME_RX.findall(src)
                returns = SWEEP_NAME_RETURNS_NAME_RX.search(src)
                ok = len(m) == 1 and returns is not None and m[0] not in names
                check(f"{svc}: {cls.group(1)} names its sweep in one NAME constant that name() returns, held by no "
                      f"other class", ok, f"{rel}: {len(m)} NAME constant(s), name() "
                      + ("returns NAME" if returns else "does not return NAME")
                      + (f", {m[0]!r} also in {names[m[0]]}" if len(m) == 1 and m[0] in names else "")
                      + ("" if ok else " (the suite cannot derive this sweep's run-now path: declare one static "
                         "final String NAME, a literal, and return it from name())"))
                if ok:
                    names[m[0]] = rel
        check(f"{svc}: every ScheduledSweep is a class whose NAME the scan can read", not unreadable,
              ", ".join(unreadable))
        check(f"{svc}: the scan found the service's ScheduledSweep classes", bool(names),
              f"{len(names)} under {os.path.relpath(src_root, root)}: " + ", ".join(sorted(names)))
        stays = RUN_NOW_STAYS.get(svc, {})
        unknown = sorted(n for n in stays if n not in names)
        check(f"{svc}: every run-now stay names a registered sweep and states its reason",
              not unknown and all(str(r).strip() for r in stays.values()),
              f"{len(stays)} stay(s); not registered: {unknown}")
        out[svc] = names
    return out


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def stall_server():
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(16)

    def handle(c):
        try:
            c.recv(65536)
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: 100\r\n\r\n0123456789")
            time.sleep(15)
        except OSError:
            pass
        finally:
            c.close()

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(c,), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv.getsockname()[1]


class Slow(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.do_GET()

    def do_PUT(self):
        self.do_POST()

    def do_DELETE(self):
        self.do_POST()

    def do_GET(self):
        time.sleep(4)
        b = b'{"ok":true}'
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        except OSError:
            pass

    def log_message(self, *a):
        pass


def body_stall():
    print("== 1. a body that stalls after the headers times out on every transport")
    jar = os.path.join(ROOT, "config-service", "target", "config-service.jar")
    with tempfile.TemporaryDirectory() as d:
        with zipfile.ZipFile(jar) as z:
            for n in z.namelist():
                if n.startswith("BOOT-INF/lib/") and n.endswith(".jar"):
                    z.extract(n, d)
        port = stall_server()
        cp = os.path.join(d, "BOOT-INF", "lib", "*")
        p = subprocess.run(["java", "-cp", cp, os.path.join(ROOT, "scripts", "http_timeouts", "BodyStall.java"),
                            str(port)], capture_output=True, text=True, timeout=120)
    got = {}
    for line in p.stdout.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) == 3 and parts[0].isupper():
            got[parts[0]] = (float(parts[1]), parts[2])
    for case, limit in (("URL_CONNECTION", 6.0), ("JDK", 3.5), ("JDK_HTTP_CLIENT_SEND", 3.5)):
        secs, outcome = got.get(case, (None, "NOT RUN"))
        check(f"{case}: a stalled body is given up within {limit} s at a 2 s read timeout",
              secs is not None and outcome.startswith("THREW") and secs < limit, f"{secs} s, {outcome}")
    if not got:
        print(p.stderr[-2000:])


def gateway(sweeps):
    print("== 2. the gateway bounds every route; a long route's metadata outlasts the global bound")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    up = f"http://127.0.0.1:{srv.server_address[1]}"
    port = free_port()
    env = dict(os.environ, SERVER_PORT=str(port), WORKFLOW_SERVICE_URL=up, COPILOT_SERVICE_URL=up,
               PORTFOLIO_SERVICE_URL=up, DECISION_SERVICE_URL=up, HELIX_GATEWAY_RESPONSE_TIMEOUT="2s")
    log = tempfile.NamedTemporaryFile(prefix="gw-", suffix=".log", delete=False)
    proc = subprocess.Popen(["java", "-jar", os.path.join(ROOT, "gateway-service", "target", "gateway-service.jar")],
                            env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(90):
            try:
                with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except (urllib.error.URLError, OSError):
                time.sleep(1)

        def get(path, method="GET"):
            t0 = time.time()
            data = b'{"widget":{}}' if method in ("POST", "PUT") else None
            req = urllib.request.Request(base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"} if data else {})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, time.time() - t0
            except urllib.error.HTTPError as e:
                return e.code, time.time() - t0

        def run_now_probes(svc):
            # Every sweep the scan found is probed at the run-now path its NAME gives: on the -long route (200 after
            # the stub's 4 s), or, when RUN_NOW_STAYS names it with its reason, on the default route (504 at ~2 s).
            check(f"{svc}: the scan derived the sweep names to probe", bool(sweeps.get(svc)), str(sweeps.get(svc)))
            for name in sorted(sweeps.get(svc, {})):
                path = f"/{svc}/api/sweeps/{name}/run-now"
                st, secs = get(path, "POST")
                if name in RUN_NOW_STAYS.get(svc, {}):
                    check(f"a {svc} sweep's run-now kept on the default route (POST {path}: "
                          f"{RUN_NOW_STAYS[svc][name]}) answers 504 at ~2 s", st == 504 and secs < 3.5,
                          f"{st} in {secs:.2f} s")
                else:
                    check(f"a {svc} sweep's run-now (POST {path}, from {sweeps[svc][name]}), which answers when its "
                          f"pass is done, outlasts the global bound on {svc}-service-long",
                          st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")

        st, secs = get("/workflow/api/x")
        check("a route under the global 2 s bound answers 504 at ~2 s", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        st, secs = get("/copilot/api/x")
        check("a route with metadata response-timeout outlasts it (200 after the stub's 4 s)",
              st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        # Batch 3: the dashboard widget runs ride portfolio-service-long. Batch 5: so do the three reads that resolve
        # the reader's scope strictly (an own-unit reader's scope alone is four reads at 5 s connect + 30 s read), and
        # the PUT and DELETE that share the personal read's path (one -long route per service is kept, so the writes
        # on its paths ride it too; their chain is the role directory and a local write).
        for path, method in (("/portfolio/api/dashboards/shared/E2E_KEY/widgets/w1?version=1", "GET"),
                             ("/portfolio/api/dashboards/personal/E2E_KEY/widgets/w1?version=1", "GET"),
                             ("/portfolio/api/dashboards/widgets/preview", "POST")):
            st, secs = get(path, method)
            check(f"a dashboard widget run ({method} {path.split('?')[0]}) outlasts the global bound on "
                  f"portfolio-service-long", st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        for path, method in (("/portfolio/api/dashboards", "GET"),
                             ("/portfolio/api/dashboards/shared/E2E_KEY", "GET"),
                             ("/portfolio/api/dashboards/personal/E2E_KEY", "GET"),
                             ("/portfolio/api/dashboards/personal/E2E_KEY", "PUT"),
                             ("/portfolio/api/dashboards/personal/E2E_KEY?version=1", "DELETE")):
            st, secs = get(path, method)
            check(f"a dashboard read that resolves the reader's scope, or a write on its path "
                  f"({method} {path.split('?')[0]}), outlasts the global bound on portfolio-service-long",
                  st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        for path, method in (("/portfolio/api/dashboards/personal", "GET"),
                             ("/portfolio/api/dashboards/definitions/validate", "POST")):
            st, secs = get(path, method)
            check(f"a dashboard door that resolves no scope ({method} {path}) stays on the default portfolio route "
                  f"(504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: the report doors that resolve the reader's scope and then read the dataset's owners, each read
        # strict (an own-unit reader of a four-read org roll-up is eight reads, 280 s; a saved report also reads its
        # definition, after the REPORT_RUN check and before the scope, 315 s), ride portfolio-service-long; the report
        # doors that read no owner do not.
        for path, method in (("/portfolio/api/reports/run", "POST"),
                             ("/portfolio/api/reports/E2E_KEY/run", "GET"),
                             ("/portfolio/api/reports/datasets/PIPELINE/rows", "GET")):
            st, secs = get(path, method)
            check(f"a report door that resolves the reader's scope and reads the dataset's owners ({method} {path}) "
                  f"outlasts the global bound on portfolio-service-long", st == 200 and 3.5 < secs < 10,
                  f"{st} in {secs:.2f} s")
        for path, method in (("/portfolio/api/reports/datasets", "GET"),
                             ("/portfolio/api/reports/definitions/validate", "POST"),
                             ("/portfolio/api/reports/schedule-runs", "GET")):
            st, secs = get(path, method)
            check(f"a report door that reads no dataset owner ({method} {path}) stays on the default portfolio route "
                  f"(504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: a sweep's run-now answers only when its pass is done. Each portfolio sweep's pass can outlast 120 s
        # (the report-schedule sweep reads each due schedule's definition and the dataset's owners, 35 s each; the CBS
        # delivery sweep posts up to 20 due deliveries at up to 30 s each), so each run-now rides portfolio-service-long
        # by its exact path. The status read and a name no portfolio sweep is registered under stay on the default route.
        # The names probed are the sweeps' NAME constants (registered_sweeps), never a list typed here.
        run_now_probes("portfolio")
        for path, method in (("/portfolio/api/sweeps", "GET"),
                             ("/portfolio/api/sweeps/e2e-unregistered-sweep/run-now", "POST")):
            st, secs = get(path, method)
            check(f"a sweep door that runs no portfolio pass ({method} {path}) stays on the default portfolio route "
                  f"(504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: the monitoring sweep runs the EWS scan per exposure (the credit inputs, the covenants and the
        # EWS_TRIGGER list two or three times, 35 s each, before any model call or hub read), which sends an EWS_BREACH
        # notice per new SEVERE or HIGH signal type (its template, its route's roles and, when the route read failed,
        # the route's reminder policy, 35 s each on a miss, a failed read not cached), and opens a collections case on
        # an escalation; the book's sweep walks every exposure, as scan-all does, unbounded in exposures. Both forms
        # ride portfolio-service-long by their exact paths; the monitoring artifacts register and a deeper path no door
        # holds stay on the default route.
        for path in ("/portfolio/api/portfolio/monitoring/sweep",
                     "/portfolio/api/portfolio/monitoring/sweep/E2E_REF"):
            st, secs = get(path, "POST")
            check(f"a monitoring sweep (POST {path}), which runs the EWS scan per exposure, outlasts the global bound "
                  f"on portfolio-service-long", st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        for path, method in (("/portfolio/api/monitoring/artifacts", "GET"),
                             ("/portfolio/api/portfolio/monitoring/sweep/E2E_REF/x", "POST")):
            st, secs = get(path, method)
            check(f"a monitoring door that runs no scan ({method} {path}) stays on the default portfolio route "
                  f"(504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: each scheduled decision sweep's pass can outlast 120 s (the e-sign refresh reads the policy and the
        # provider record per pending request; the automated-decision QA reads the pinned pack per decision not yet
        # considered and creates a task per sample; the MER sweep reads each new notice's template, its route's roles
        # and, when the route read failed, the route's reminder policy, 35 s each on a miss, a failed read not cached,
        # and creates a task per renewal in its window; the charge filing posts up to 20 filings at up to 30 s; the
        # drift alerts read each pack and scheme line), so each run-now rides decision-service-long by its exact path.
        # The status read and a name no decision sweep is registered under stay on the default route.
        run_now_probes("decision")
        for path, method in (("/decision/api/sweeps", "GET"),
                             ("/decision/api/sweeps/e2e-unregistered-sweep/run-now", "POST")):
            st, secs = get(path, method)
            check(f"a sweep door that runs no decision pass ({method} {path}) stays on the default decision route "
                  f"(504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: the doors a person presses for such a pass answer only when it is done too: the MER sweep and
        # reminders and the covenant alerts (a notice per item or schedule, each new one reading its template and
        # route), the covenant run (the deal's credit inputs, then a breach notice per covenant in breach) and the
        # lifecycle outbox sweep (each due row posted once). The two re-sends are fixed chains that can pass 120 s
        # (the commodity order's reads its RM of record, the envelope and the Sharia verdict before the broker; the
        # e-sign request's reads and stores the signing copy and answer through the document store). Each rides
        # decision-service-long by its exact path; its reads and a deeper path no door holds stay on the default route.
        for path in ("/decision/api/mer/sweep", "/decision/api/mer/reminders/send?days=30",
                     "/decision/api/covenants/tracking/E2E_REF/run-due",
                     "/decision/api/covenants/tracking/alerts/send?days=30",
                     "/decision/api/decisions/lifecycle/outbox/sweep",
                     "/decision/api/commodity-murabaha/trades/1/resend", "/decision/api/esign/requests/E2E_REF/resend"):
            st, secs = get(path, "POST")
            check(f"a decision door that runs a pass or a re-send (POST {path.split('?')[0]}) outlasts the global "
                  f"bound on decision-service-long", st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        for path in ("/decision/api/mer", "/decision/api/mer/upcoming", "/decision/api/mer/reminders/x",
                     "/decision/api/covenants/tracking/upcoming", "/decision/api/covenants/tracking/E2E_REF/x",
                     "/decision/api/decisions/lifecycle/outbox", "/decision/api/commodity-murabaha/trades/1",
                     "/decision/api/commodity-murabaha/trades/1/x", "/decision/api/esign/requests/E2E_REF",
                     "/decision/api/esign/requests/E2E_REF/x"):
            st, secs = get(path)
            check(f"a decision read beside those doors, or a deeper path no door holds (GET {path}), stays on the "
                  f"default decision route (504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
        # Batch 5: the other commodity and e-sign doors whose fixed chain can pass 120 s (each counted in the
        # decision-service-long comment): the Murabaha view (the Sharia verdict, the RM of record and the broker
        # registry after the envelope), the purchase, the confirmations fetch and the sale (the RM of record, then the
        # envelope, the Sharia verdict, the registry or the price of record before the broker), and the e-sign first
        # send, refresh, cancel and readiness (the policy, the provider and the egress master before the provider; the
        # document store for each answer). The local request list shares the first send's exact path and rides with it.
        # Each rides decision-service-long by its exact path and must 200. The commodity cancel (the role checks and
        # the RM of record, about 75 s, then a local write) and a deeper path beside each moved pattern that no door
        # holds stay on the default route and must 504.
        for path, method in (("/decision/api/commodity-murabaha/E2E_REF", "GET"),
                             ("/decision/api/commodity-murabaha/E2E_REF/facilities/F1/purchase", "POST"),
                             ("/decision/api/commodity-murabaha/trades/1/confirmations/fetch", "POST"),
                             ("/decision/api/commodity-murabaha/trades/1/sale", "POST"),
                             ("/decision/api/esign/requests", "POST"),
                             ("/decision/api/esign/requests", "GET"),
                             ("/decision/api/esign/requests/E2E_REF/refresh", "POST"),
                             ("/decision/api/esign/requests/E2E_REF/cancel", "POST"),
                             ("/decision/api/esign/readiness/1", "GET")):
            st, secs = get(path, method)
            check(f"a commodity or e-sign door whose chain can pass 120 s ({method} {path}) outlasts the global bound "
                  f"on decision-service-long", st == 200 and 3.5 < secs < 10, f"{st} in {secs:.2f} s")
        for path, method in (("/decision/api/commodity-murabaha/trades/1/cancel", "POST"),
                             ("/decision/api/commodity-murabaha/E2E_REF/x", "GET"),
                             ("/decision/api/commodity-murabaha/E2E_REF/facilities/F1/x", "POST"),
                             ("/decision/api/commodity-murabaha/trades/1/confirmations/x", "POST"),
                             ("/decision/api/esign/readiness/1/x", "GET")):
            st, secs = get(path, method)
            check(f"the commodity cancel, or a deeper path no door holds beside a moved door ({method} {path}), stays "
                  f"on the default decision route (504 at ~2 s)", st == 504 and secs < 3.5, f"{st} in {secs:.2f} s")
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        srv.shutdown()


if __name__ == "__main__":
    SWEEPS = registered_sweeps()
    body_stall()
    gateway(SWEEPS)
    print("e2e_http_timeouts: " + ("OK" if not FAILS else f"{len(FAILS)} FAILED"))
    sys.exit(1 if FAILS else 0)
