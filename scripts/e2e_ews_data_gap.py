#!/usr/bin/env python3
"""
U1e — the EWS data gap: an early-warning ratio that is not a figure is NOT_EVALUATED, never read as a pass.

Through the gateway (HELIX_GATEWAY, default the integrated stack). Three booked deals:
  A  a spread with real leverage and coverage figures (both ratios are figures);
  C  a spread whose EBITDA is negative, so StandardRatios publishes a NET_LEVERAGE that is a FALLBACK, not a figure
     (the old scan read it as a healthy leverage);
  D  real figures with a weak cash flow: a DSCR below the seeded threshold (the old rule raises DSCR_PRESSURE) and a
     leverage within it (the old rule raises no LEVERAGE_SPIKE).

What is asserted:
  1. The run: POST /portfolio/api/portfolio/exposures/{ref}/ews/run answers the scan's signals and every ratio rule's
     state. A: NET_LEVERAGE and DSCR EVALUATED, no reason. C: NET_LEVERAGE NOT_EVALUATED with the reason (its
     denominator EBITDA), the observed value quoted as the credit inputs carry it; DSCR EVALUATED.
  2. No signal moves with the trigger disabled (as shipped): EWS_TRIGGER/RATIO_DATA_GAP is seeded ACTIVE with
     enabled:false and illustrative; every scan's LEVERAGE_SPIKE / DSCR_PRESSURE set equals an independent oracle of the
     OLD rule (absent leverage = 0.0, absent DSCR = 99.0, the EWS_TRIGGER thresholds) over the deal's own credit inputs
     (D's is not empty: DSCR_PRESSURE), no RATIO_DATA_GAP is raised, and the run's signals equal the plain scan's
     signals field for field.
  3. The trail: the EWS_SCAN event of C names the ratio not evaluated; A's EWS_SCAN detail is the signal count as before.
  4. The seeded payload, re-submitted through the API (maker-checker), is accepted; maker = checker is refused.
  5. Enabled (maker-checker, restored in `finally`): C gains EXACTLY one RATIO_DATA_GAP signal (MEDIUM, INTERNAL) naming
     NET_LEVERAGE, every other signal unchanged; A is byte-identical (no gap signal).
  6. An ABSENT ratio, NO ratios at all, and ratios with NO financial period, which the shared stack never produces
     (StandardRatios publishes every key over every confirmed spread, and a deal is booked only on a confirmed one): a
     private portfolio-service (OS-assigned port, own data dir) reads origination through a proxy that drops A's
     NET_LEVERAGE / DSCR keys, C's ratios and financial periods, and only D's financial periods (D's ratios kept). All
     three booked there: A's two checks are NOT_EVALUATED with observed null and the reason naming the absence, and
     raise no LEVERAGE_SPIKE / DSCR_PRESSURE (restoring `getOrDefault("DSCR", 99.0)` fails this); C's say no ratios are
     stated; D's NET_LEVERAGE (the old rule does not fire) is NOT_EVALUATED saying the deal holds no financial period,
     and D's DSCR (the old rule fires) is EVALUATED saying it was evaluated on the value the credit inputs carry,
     although the deal holds no financial period, with DSCR_PRESSURE raised exactly where the old rule raises it.
  7. Safety contract: rating, pricing, capital, decisions, limits, status and the booked exposure of both deals are
     byte-identical across every scan.

Run:  python3 scripts/e2e_ews_data_gap.py
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, canon, check, must, q  # noqa: E402

SUF = K.SUF
PF = "/portfolio/api/portfolio"
GAP = "RATIO_DATA_GAP"
MAKER, CHECKER = "ews.gap.maker", "ews.gap.checker"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ABSENT = "it is not in the deal's latest credit inputs"
NO_RATIOS = "the deal's latest credit inputs state no ratios"
NO_PERIOD = "the deal holds no financial period, so the ratio is computed over nothing"
FIRED_ON = "evaluated on the value the credit inputs carry, although "
ORIGINAL = {}


def line(v):
    return {"value": v, "sourceDocument": "ews-gap.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, cfo):
    vals = dict(REVENUE=rev, COGS=cogs, OPERATING_EXPENSES=opex, DEPRECIATION=0.04 * rev, INTEREST_EXPENSE=0.03 * rev,
                TAX=0.0, TOTAL_ASSETS=6e9, CURRENT_ASSETS=2.5e9, CASH=0.3e9, CURRENT_LIABILITIES=1.5e9,
                SHORT_TERM_DEBT=0.5e9, LONG_TERM_DEBT=1.2e9, CURRENT_PORTION_LTD=0.2e9, NET_WORTH=2.8e9, CFO=cfo)
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {k: line(round(v)) for k, v in vals.items()}}


def booked(tag, periods):
    cp = K.make_cp(f"EwsGap{tag}", "rm.user", sector="MANUFACTURING")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "CASH", "collateralValue": 40_000_000,
        "secured": True}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": periods}, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {tag}")
    must(*call("POST", f"{PF}/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"), f"book {tag}")
    return cp, ref


def state(ref):
    _, e = call("GET", f"{PF}/exposures/{ref}")
    e = e if isinstance(e, dict) else {}
    return canon({"figures": K.figures_of_record(ref),
                  "exposure": {k: e.get(k) for k in ("ead", "pd", "lgd", "finalGrade", "daysPastDue", "status", "stage")}})


def master(key):
    st, rec = call("GET", f"/config/api/masters/EWS_TRIGGER/{q(key)}")
    return rec if st == 200 else None


def submit(key, payload, maker=MAKER):
    return call("POST", "/config/api/masters/EWS_TRIGGER", {"recordKey": key, "jurisdiction": None, "payload": payload}, actor=maker)


def govern(key, payload):
    rec = must(*submit(key, payload), f"submit EWS_TRIGGER/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve EWS_TRIGGER/{key}")


def scan(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/scan", actor="portfolio.manager"), f"scan {ref}")


def run(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/run", actor="portfolio.manager"), f"run {ref}")


def content(sigs):
    """A scan's signals without their row identity (each scan replaces the rows)."""
    keep = ("applicationReference", "counterpartyRef", "counterpartyName", "signalType", "severity", "source", "score",
            "rationale", "proposedAction", "status")
    return sorted(canon({k: s.get(k) for k in keep}) for s in sigs)


def bound(v, fallback):
    """The EWS_TRIGGER threshold as portfolio reads it: a number, or a ">4.0" / "<1.1" string with its operator dropped."""
    if v is None:
        return fallback
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"^[<>=]+", "", str(v).strip()).strip()
    try:
        return float(s) if s else fallback
    except ValueError:
        return fallback


def old_rule(ref):
    """An independent oracle of the PRE-U1e leverage / coverage rule: getOrDefault(NET_LEVERAGE, 0.0) > amber and
    getOrDefault(DSCR, 99.0) < amber, each only while its EWS_TRIGGER is enabled (absent trigger = enabled, 4.0 / 1.1)."""
    _, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
    ratios = (ci or {}).get("ratios") or {}
    out = set()
    lev_t, dscr_t = master("NET_LEVERAGE"), master("DSCR")
    lev_p, dscr_p = (lev_t or {}).get("payload") or {}, (dscr_t or {}).get("payload") or {}
    lev_on = lev_t is None or lev_p.get("enabled") is not False
    dscr_on = dscr_t is None or dscr_p.get("enabled") is not False
    lev = ratios.get("NET_LEVERAGE")
    lev = 0.0 if lev is None else lev
    dscr = ratios.get("DSCR")
    dscr = 99.0 if dscr is None else dscr
    if lev_on and lev > bound((lev_p.get("thresholds") or {}).get("amber"), 4.0):
        out.add("LEVERAGE_SPIKE")
    if dscr_on and dscr < bound((dscr_p.get("thresholds") or {}).get("amber"), 1.1):
        out.add("DSCR_PRESSURE")
    return out, ratios


def ratio_types(sigs):
    return {s["signalType"] for s in sigs if s["signalType"] in ("LEVERAGE_SPIKE", "DSCR_PRESSURE")}


def checks_by_ratio(r):
    return {c["ratio"]: c for c in r.get("ratioChecks") or []}


def scan_events(ref):
    return [e for e in K.audit("portfolio", "Application", ref) if e.get("eventType") == "EWS_SCAN"]


def body(_provider):
    K.seed_actor(MAKER, "EWS gap maker (regression)", ["CONFIG_ADMIN"])
    K.seed_actor(CHECKER, "EWS gap checker (regression)", ["CONFIG_ADMIN"])
    K.invalidate_rbac()

    print("\n-- 0. three booked deals: real figures (A), a negative EBITDA (C), a weak cash flow (D) --")
    _, ref_a = booked("A", [period("FY2024", 5e9, 3.2e9, 0.9e9, 0.7e9), period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.6e9)])
    _, ref_c = booked("C", [period("FY2024", 1e9, 0.9e9, 0.2e9, 0.3e9), period("FY2023", 1e9, 0.85e9, 0.2e9, 0.3e9)])
    # D: A's P&L and balance sheet (EBITDA 0.9e9, net debt 1.4e9: leverage about 1.6) with CFO 0.2e9 against a debt
    # service of 0.35e9 (interest + current portion): DSCR about 0.57, below the seeded 1.1.
    _, ref_d = booked("D", [period("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9), period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.2e9)])
    before = {ref_a: state(ref_a), ref_c: state(ref_c), ref_d: state(ref_d)}

    print("\n-- 1. the seeded trigger: ACTIVE, enabled:false, illustrative --")
    seeded = master(GAP)
    ORIGINAL["payload"] = (seeded or {}).get("payload")
    p = (seeded or {}).get("payload") or {}
    check("EWS_TRIGGER/RATIO_DATA_GAP is seeded ACTIVE, disabled and illustrative",
          seeded is not None and seeded.get("status") == "ACTIVE" and p.get("enabled") is False and p.get("illustrative") is True,
          canon(seeded)[:300])
    check("...global (no jurisdiction) and not a conduct trigger", seeded is not None and seeded.get("jurisdiction") is None
          and "conductMetric" not in p, canon(seeded)[:200])

    print("\n-- 2. the run: per ratio, EVALUATED / NOT_EVALUATED with its reason --")
    ra, rc = run(ref_a), run(ref_c)
    ca, cc = checks_by_ratio(ra), checks_by_ratio(rc)
    check("the run names the deal and the counterparty", ra.get("applicationReference") == ref_a and ra.get("counterpartyRef"),
          canon(ra)[:200])
    check("A: NET_LEVERAGE and DSCR are EVALUATED with no reason",
          all(ca.get(k, {}).get("state") == "EVALUATED" and ca.get(k, {}).get("reason") is None for k in ("NET_LEVERAGE", "DSCR")),
          canon(ca))
    _, ratios_c = old_rule(ref_c)
    lev_c = cc.get("NET_LEVERAGE", {})
    check("C: NET_LEVERAGE is NOT_EVALUATED (never a pass), naming its EBITDA denominator",
          lev_c.get("state") == "NOT_EVALUATED" and "EBITDA" in (lev_c.get("reason") or ""), canon(lev_c))
    check("...its observed value is quoted as the credit inputs carry it (the fallback), never replaced",
          lev_c.get("observed") == ratios_c.get("NET_LEVERAGE"), f"{lev_c.get('observed')} vs {ratios_c.get('NET_LEVERAGE')}")
    check("C: DSCR is EVALUATED (a coverage convention, not a fallback)", cc.get("DSCR", {}).get("state") == "EVALUATED",
          canon(cc.get("DSCR")))
    rd = run(ref_d)
    cd = checks_by_ratio(rd)
    want_d, ratios_d = old_rule(ref_d)
    check("fixture: D's credit inputs fire the OLD DSCR rule and not the leverage rule (a non-empty oracle)",
          want_d == {"DSCR_PRESSURE"}, f"{want_d} over {canon({k: ratios_d.get(k) for k in ('NET_LEVERAGE', 'DSCR')})}")
    check("D (both ratios figures): NET_LEVERAGE and DSCR are EVALUATED with no reason",
          all(cd.get(k, {}).get("state") == "EVALUATED" and cd.get(k, {}).get("reason") is None for k in ("NET_LEVERAGE", "DSCR")),
          canon(cd))
    check("every ratio check states the rule's operator and threshold",
          all(c.get("operator") in (">", "<") and isinstance(c.get("threshold"), (int, float))
              for c in list(ca.values()) + list(cc.values()) + list(cd.values())),
          canon([ca, cc, cd]))

    print("\n-- 3. no signal moves while the trigger is disabled --")
    for tag, ref, r in (("A", ref_a, ra), ("C", ref_c, rc), ("D", ref_d, rd)):
        want, _ = old_rule(ref)
        check(f"{tag}: the leverage / coverage signals equal the OLD rule's (oracle over the credit inputs)",
              ratio_types(r["signals"]) == want, f"{ratio_types(r['signals'])} vs {want}")
        check(f"{tag}: no {GAP} signal is raised", all(s["signalType"] != GAP for s in r["signals"]), "")
        plain = scan(ref)
        check(f"{tag}: the run's signals equal the plain scan's, field for field", content(plain) == content(r["signals"]),
              f"{content(plain)} vs {content(r['signals'])}")

    print("\n-- 4. the trail --")
    ev_c = scan_events(ref_c)
    ev_a = scan_events(ref_a)
    ne = ((ev_c[0].get("detail") or {}).get("ratiosNotEvaluated") if ev_c else None) or []
    check("C's EWS_SCAN event names NET_LEVERAGE as not evaluated, with its reason",
          any(x.get("ratio") == "NET_LEVERAGE" and x.get("state") == "NOT_EVALUATED" and x.get("reason") for x in ne), canon(ne))
    # the trail stamps capability / modelCall on every advisory event; the scan's own detail is the signal count only
    check("A's EWS_SCAN detail is the signal count as before (no ratiosNotEvaluated key)",
          ev_a and all(set((e.get("detail") or {}).keys()) - {"capability", "modelCall"} == {"signalCount"} for e in ev_a),
          canon([e.get("detail") for e in ev_a]))

    print("\n-- 5. the seeded payload through the API; maker-checker --")
    st, rec = submit(GAP, ORIGINAL["payload"])
    check("the seeded payload, re-submitted through the API, is accepted (PENDING)", st == 200 and rec.get("status") != "ACTIVE",
          f"{st} {rec}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=MAKER)
    check("maker = checker is refused 403", st == 403, f"{st} {b}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=CHECKER)
    check("another person approves it", st == 200 and (b or {}).get("status") == "ACTIVE", f"{st} {b}")

    print("\n-- 6. enabled (maker-checker): exactly the gap signal --")
    base_a, base_c = content(scan(ref_a)), content(scan(ref_c))
    enabled = dict(ORIGINAL["payload"] or {})
    enabled["enabled"] = True
    govern(GAP, enabled)
    ea, ec = run(ref_a), run(ref_c)
    gap = [s for s in ec["signals"] if s["signalType"] == GAP]
    check("C gains exactly one RATIO_DATA_GAP signal (MEDIUM, INTERNAL) naming NET_LEVERAGE",
          len(gap) == 1 and gap[0]["severity"] == "MEDIUM" and gap[0]["source"] == "INTERNAL"
          and "NET_LEVERAGE" in gap[0]["rationale"], canon(gap))
    check("...every other signal of C is unchanged", content([s for s in ec["signals"] if s["signalType"] != GAP]) == base_c,
          f"{content(ec['signals'])} vs {base_c}")
    check("A (both ratios figures) is byte-identical: no gap signal", content(ea["signals"]) == base_a,
          f"{content(ea['signals'])} vs {base_a}")
    restore()
    rc2 = run(ref_c)
    check("restored to disabled, the gap signal is gone again", all(s["signalType"] != GAP for s in rc2["signals"]), "")

    print("\n-- 6b. an ABSENT ratio, and no ratios at all (a private portfolio-service, credit inputs proxied) --")
    absent_case(ref_a, ref_c, ref_d)

    print("\n-- 7. nothing of record moved --")
    for ref in (ref_a, ref_c, ref_d):
        check(f"{ref}: rating, pricing, capital, decisions, limits, status and the booked exposure are byte-identical",
              state(ref) == before[ref], "")


def inputs_proxy(upstream, drop_keys_for, no_ratios_for, no_period_for):
    """Forwards every request to origination-service. The credit-inputs answer of `drop_keys_for` loses its
    NET_LEVERAGE and DSCR keys; that of `no_ratios_for` loses its ratios and financial periods altogether; that of
    `no_period_for` loses only its financial periods (its ratios kept) — the three shapes the shared stack never
    produces (StandardRatios publishes every key over every confirmed spread)."""
    class P(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else None
            req = urllib.request.Request(upstream + self.path, data=data, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection", "accept-encoding"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            path = self.path.split("?")[0]
            if st == 200 and path.endswith("/credit-inputs"):
                body = json.loads(out)
                if path == f"/api/applications/{drop_keys_for}/credit-inputs":
                    body["ratios"] = {k: v for k, v in (body.get("ratios") or {}).items() if k not in ("NET_LEVERAGE", "DSCR")}
                elif path == f"/api/applications/{no_ratios_for}/credit-inputs":
                    body["ratios"] = None
                    body["latestFinancials"] = None
                elif path == f"/api/applications/{no_period_for}/credit-inputs":
                    body["latestFinancials"] = None
                out = json.dumps(body).encode()
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), P)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def private_call(port, method, path, body=None, actor="portfolio.manager"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("X-Actor", actor)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode()[:300]}


def absent_case(ref_a, ref_c, ref_d):
    """An ABSENT ratio, NO ratios at all and NO financial period, through a private portfolio-service whose origination
    is the proxy."""
    jar = os.path.join(ROOT, "portfolio-service", "target", "portfolio-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the absent-ratio case boots a private portfolio-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    # D's credit inputs as the shared stack serves them: the proxy keeps these ratios and drops only the periods, so
    # the old rule over them is the oracle for the private scan, and the periods it drops must be there to drop.
    want_d, ratios_d = old_rule(ref_d)
    _, ci_d = call("GET", f"/origination/api/applications/{ref_d}/credit-inputs")
    check("fixture: D's credit inputs hold a financial period and both ratios (what the proxy drops is really there)",
          bool((ci_d or {}).get("latestFinancials")) and all(isinstance(ratios_d.get(k), (int, float)) for k in ("NET_LEVERAGE", "DSCR")),
          canon({"latestFinancials": bool((ci_d or {}).get("latestFinancials")), "ratios": {k: ratios_d.get(k) for k in ("NET_LEVERAGE", "DSCR")}}))
    proxy = inputs_proxy("http://127.0.0.1:8083", ref_a, ref_c, ref_d)
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": 8082, "origination": None, "risk": 8084, "decision": 8085,
              "portfolio": None, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "origination":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "portfolio":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"   # the built-in modules: a released port, never a shared one
    data_dir = tempfile.mkdtemp(prefix="ews-gap-absent-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = H.wait_health(port, 180)
        check("a private portfolio-service came up (its origination is the credit-inputs proxy)", up)
        if not up:
            return
        for ref in (ref_a, ref_c, ref_d):
            st, b = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
            check(f"{ref} is booked on the private portfolio-service", st == 200, f"{st} {b}")
        st, ra = private_call(port, "POST", f"/api/portfolio/exposures/{ref_a}/ews/run")
        st2, rc = private_call(port, "POST", f"/api/portfolio/exposures/{ref_c}/ews/run")
        st3, rd = private_call(port, "POST", f"/api/portfolio/exposures/{ref_d}/ews/run")
        check("all three runs answer 200", st == 200 and st2 == 200 and st3 == 200, f"{st} {ra} / {st2} {rc} / {st3} {rd}")
        if st != 200 or st2 != 200 or st3 != 200:
            return
        ca, cc, cd = checks_by_ratio(ra), checks_by_ratio(rc), checks_by_ratio(rd)
        check("A without NET_LEVERAGE / DSCR keys: both NOT_EVALUATED, observed null, the reason names the absence",
              all(ca.get(k, {}).get("state") == "NOT_EVALUATED" and ca.get(k, {}).get("observed") is None
                  and ca.get(k, {}).get("reason") == ABSENT for k in ("NET_LEVERAGE", "DSCR")), canon(ca))
        check("...an absent ratio raises no LEVERAGE_SPIKE / DSCR_PRESSURE (it is never read as a value)",
              not ({"LEVERAGE_SPIKE", "DSCR_PRESSURE"} & set(ratio_types(ra["signals"]))), canon(ra["signals"])[:300])
        check("C with no ratios and no financial period: both NOT_EVALUATED, the reason says no ratios are stated",
              all(cc.get(k, {}).get("state") == "NOT_EVALUATED" and cc.get(k, {}).get("reason") == NO_RATIOS
                  for k in ("NET_LEVERAGE", "DSCR")), canon(cc))
        lev_d, dscr_d = cd.get("NET_LEVERAGE", {}), cd.get("DSCR", {})
        check("D with ratios but no financial period: NET_LEVERAGE (the old rule does not fire) is NOT_EVALUATED, "
              "the reason says the deal holds no financial period",
              lev_d.get("state") == "NOT_EVALUATED" and lev_d.get("reason") == NO_PERIOD, canon(lev_d))
        check("...D's DSCR (the old rule fires) is EVALUATED, the reason says it was evaluated on the value the credit "
              "inputs carry although the deal holds no financial period",
              dscr_d.get("state") == "EVALUATED" and dscr_d.get("reason") == FIRED_ON + NO_PERIOD, canon(dscr_d))
        check("...both observed values are the credit inputs' own, never replaced",
              lev_d.get("observed") == ratios_d.get("NET_LEVERAGE") and dscr_d.get("observed") == ratios_d.get("DSCR"),
              f"{lev_d.get('observed')}, {dscr_d.get('observed')} vs {ratios_d.get('NET_LEVERAGE')}, {ratios_d.get('DSCR')}")
        check("...and D's leverage / coverage signals are exactly the OLD rule's (DSCR_PRESSURE raised, no LEVERAGE_SPIKE)",
              want_d == {"DSCR_PRESSURE"} and ratio_types(rd["signals"]) == want_d, f"{ratio_types(rd['signals'])} vs {want_d}")
        check(f"...and no {GAP} signal while the trigger is disabled",
              all(s["signalType"] != GAP for s in ra["signals"] + rc["signals"] + rd["signals"]), "")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        proxy.shutdown()
        shutil.rmtree(data_dir, ignore_errors=True)


def restore():
    if ORIGINAL.get("payload") is not None:
        cur = master(GAP)
        if cur is None or canon(cur.get("payload")) != canon(ORIGINAL["payload"]):
            govern(GAP, ORIGINAL["payload"])


def main(provider):
    try:
        body(provider)
    finally:
        try:
            restore()
        except Exception as e:  # noqa: BLE001
            check("the trigger was restored", False, str(e))


if __name__ == "__main__":
    K.main_with("e2e_ews_data_gap", main)
