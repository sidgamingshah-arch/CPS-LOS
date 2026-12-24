#!/usr/bin/env python3
"""
U3 lane c (a) — adverse NEWS / LITIGATION hub records as early-warning triggers (EWS_TRIGGER.externalDomain).

Through the gateway (HELIX_GATEWAY, default the integrated stack), with the external data contract stub
(scripts/external_data_stub.py) on an OS-assigned port registered as two test providers (maker-checker, retired in
`finally`).

  A  The seeds: EWS_TRIGGER/EXTERNAL_ADVERSE_NEWS and /EXTERNAL_LITIGATION are ACTIVE, enabled:false, illustrative,
     global; each seeded payload re-submitted through the API is accepted; maker = checker is 403.
  B  The gate (submit 400, nothing stored): an unsupported domain (EWS_EXTERNAL_DOMAIN_UNSUPPORTED), a domain no
     EXTERNAL_DATA_DOMAIN record holds, a severity / score key, a band that is not a whole-number string, a measure of
     another domain, lookbackDays on a litigation measure, conductMetric beside externalDomain, an EXTERNAL_ key with no
     domain, a domain on a key outside EXTERNAL_, markup in the description, an unknown key.
  C  Disabled (as shipped): a deal whose counterparty has landed NEWS and LITIGATION records scans byte-identical to
     the plain scan — no external signal, no externalDataChecks key.
  D  Enabled (maker-checker): the stub's news (one adverse item) raises EXTERNAL_ADVERSE_NEWS MEDIUM (amber),
     source EXTERNAL_DATA, the rationale naming the hub record, its provider and freshness and no provider text; the
     litigation record (one pending suit as respondent) raises EXTERNAL_LITIGATION MEDIUM; three adverse items raise
     HIGH (red). Every other signal is unchanged.
  E  NOT_STATED / NO_RECORD: a counterparty with no landed record is NOT_STATED with the hub's reason and raises nothing;
     a provider's stated absence (NO_RECORD) is EVALUATED at 0 and raises nothing.
  F  lookbackDays: a news trigger counting only items within its window (an undated item counted and said so).
  G  The hub unavailable (a private portfolio-service whose counterparty-service is a fault proxy): every external
     trigger is NOT_EVALUATED HUB_UNAVAILABLE, the scan still answers, its internal signals unchanged.
  H  Safety contract: rating, pricing, capital, decisions, limits, status and the booked exposure byte-identical.

Run:  python3 scripts/e2e_external_ews.py
"""
import datetime as dt
import json
import os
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
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import call, canon, check, must, q  # noqa: E402

SUF = K.SUF
PF = "/portfolio/api/portfolio"
HUB_PATH = "/counterparty/api/external-data/counterparties"
NEWS_KEY, LIT_KEY = "EXTERNAL_ADVERSE_NEWS", "EXTERNAL_LITIGATION"
MAKER, CHECKER = "config.admin", "config.checker"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIGINAL = {}
RESTORE_KEYS = []
REAL_SAMPLE = XS.sample


def line(v):
    return {"value": v, "sourceDocument": "ext-ews.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def period(label):
    rev = 5e9
    vals = dict(REVENUE=rev, COGS=3.2e9, OPERATING_EXPENSES=0.9e9, DEPRECIATION=0.04 * rev, INTEREST_EXPENSE=0.03 * rev,
                TAX=0.0, TOTAL_ASSETS=6e9, CURRENT_ASSETS=2.5e9, CASH=0.3e9, CURRENT_LIABILITIES=1.5e9,
                SHORT_TERM_DEBT=0.5e9, LONG_TERM_DEBT=1.2e9, CURRENT_PORTION_LTD=0.2e9, NET_WORTH=2.8e9, CFO=0.7e9)
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {k: line(round(v)) for k, v in vals.items()}}


def booked(tag):
    cp = K.make_cp(f"ExtEws{tag}", "rm.user", sector="MANUFACTURING")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "CASH", "collateralValue": 40_000_000,
        "secured": True}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [period("FY2024"), period("FY2023")]},
               actor="analyst.user"), f"spread {tag}")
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


def master(mtype, key):
    st, rec = call("GET", f"/config/api/masters/{mtype}/{q(key)}")
    return rec if st == 200 else None


def submit(mtype, key, payload, maker=MAKER):
    return call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload}, actor=maker)


def govern(mtype, key, payload):
    rec = must(*submit(mtype, key, payload), f"submit {mtype}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {mtype}/{key}")


def trigger(key, **changes):
    p = dict(ORIGINAL[key])
    p.update(changes)
    if key not in RESTORE_KEYS:
        RESTORE_KEYS.append(key)
    return govern("EWS_TRIGGER", key, p)


def provider_payload(code, domain, prefix, port, approved=True):
    return {"providerName": f"{code} (contract stub)", "domain": domain, "baseUrl": f"http://127.0.0.1:{port}/{prefix}",
            "host": "127.0.0.1", "path": f"/v1/{domain.lower()}", "licenceReference": f"LIC-TEST-{code}",
            "coverage": "All Indian companies (test)", "quota": {"calls": 100, "period": "MONTH"}, "unitCost": 25.0,
            "currency": "INR", "refreshDays": 30, "approved": approved, "timeoutMs": 3000, "contractVersion": "1"}


def run(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/run", actor="portfolio.manager"), f"run {ref}")


def scan(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/scan", actor="portfolio.manager"), f"scan {ref}")


def content(sigs):
    keep = ("applicationReference", "counterpartyRef", "signalType", "severity", "source", "score", "rationale",
            "proposedAction", "status")
    return sorted(canon({k: s.get(k) for k in keep}) for s in sigs)


def ext(sigs, key=None):
    return [s for s in sigs if s.get("source") == "EXTERNAL_DATA" and (key is None or s.get("signalType") == key)]


def internal(sigs):
    return content([s for s in sigs if s.get("source") != "EXTERNAL_DATA"])


def checks(r):
    return {c["trigger"]: c for c in r.get("externalDataChecks") or []}


def hub_record(cp_ref, domain):
    _, f = call("GET", f"/counterparty/api/external-data/facts?counterpartyRef={q(cp_ref)}&domain={domain}")
    return (f or {}).get("record") or {}


def fetch(cp, domain, code, force=False):
    body = {"providerCode": code}
    if force:
        body["force"] = True
    return must(*call("POST", f"{HUB_PATH}/{cp['id']}/{domain}/fetch", body, actor="analyst.user"), f"fetch {domain} {code}")


def news_sample(today):
    """Three adverse items: two dated (2 and 40 days old) and one undated."""
    def s(domain, subject, mode):
        if domain != "news":
            return REAL_SAMPLE(domain, subject, mode)
        return {"items": [{"headline": "Plant closure reported", "publisher": "Sample Daily", "category": "ADVERSE",
                           "publishedOn": (today - dt.timedelta(days=2)).isoformat(), "sentiment": -0.7},
                          {"headline": "Lender dispute aired", "publisher": "Sample Daily", "category": "ADVERSE",
                           "publishedOn": (today - dt.timedelta(days=40)).isoformat(), "sentiment": -0.5},
                          {"headline": "Auditor resigns", "publisher": "Sample Wire", "category": "ADVERSE"}]}
    return s


def body(_provider):
    today = dt.date.today()
    print("\n-- A. the seeds: ACTIVE, disabled, illustrative, global --")
    for key in (NEWS_KEY, LIT_KEY):
        rec = master("EWS_TRIGGER", key)
        p = (rec or {}).get("payload") or {}
        ORIGINAL[key] = p
        check(f"EWS_TRIGGER/{key} is seeded ACTIVE, enabled:false, illustrative, global",
              rec is not None and rec.get("status") == "ACTIVE" and p.get("enabled") is False
              and p.get("illustrative") is True and rec.get("jurisdiction") is None, canon(rec)[:300])
    check("the news trigger counts adverse items, the litigation trigger pending suits as respondent; bands >=1 / >=3",
          ORIGINAL[NEWS_KEY].get("externalDomain") == "NEWS" and ORIGINAL[NEWS_KEY].get("measure") == "ADVERSE_ITEMS"
          and ORIGINAL[LIT_KEY].get("externalDomain") == "LITIGATION"
          and ORIGINAL[LIT_KEY].get("measure") == "PENDING_AS_RESPONDENT"
          and all(ORIGINAL[k].get("thresholds") == {"amber": ">=1", "red": ">=3"} for k in (NEWS_KEY, LIT_KEY)),
          canon(ORIGINAL))
    for key in (NEWS_KEY, LIT_KEY):
        st, rec = submit("EWS_TRIGGER", key, ORIGINAL[key])
        check(f"{key}: the seeded payload, re-submitted through the API, is accepted (PENDING)",
              st == 200 and rec.get("status") != "ACTIVE", f"{st} {rec}")
        st2, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=MAKER)
        check(f"{key}: maker = checker is refused 403", st2 == 403, f"{st2} {b}")
        st3, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=CHECKER)
        check(f"{key}: another person approves it", st3 == 200 and (b or {}).get("status") == "ACTIVE", f"{st3} {b}")

    print("\n-- B. the gate refuses every malformed external trigger at submit --")
    base = dict(ORIGINAL[NEWS_KEY])
    bad = [
        ("an unsupported domain", "EXTERNAL_T1", {**base, "externalDomain": "CIBIL"}, "EWS_EXTERNAL_DOMAIN_UNSUPPORTED"),
        ("a domain that is not a word the grammar knows", "EXTERNAL_T2", {**base, "externalDomain": "WEATHER"},
         "EWS_EXTERNAL_DOMAIN_UNSUPPORTED"),
        ("a severity key (severity is the band's)", "EXTERNAL_T3", {**base, "severity": "HIGH"}, "severity"),
        ("a score key", "EXTERNAL_T4", {**base, "riskScore": 0.9}, "riskScore"),
        ("a numeric band (bands are strings)", "EXTERNAL_T5", {**base, "thresholds": {"amber": 1, "red": ">=3"}}, "amber"),
        ("a fractional band", "EXTERNAL_T6", {**base, "thresholds": {"amber": ">=1.5", "red": ">=3"}}, "amber"),
        ("a measure of another domain", "EXTERNAL_T7", {**base, "measure": "PENDING_AS_RESPONDENT"}, "measure"),
        ("lookbackDays on a litigation measure", "EXTERNAL_T8",
         {**ORIGINAL[LIT_KEY], "lookbackDays": 30}, "lookbackDays"),
        ("conductMetric beside externalDomain", "EXTERNAL_T9", {**base, "conductMetric": "CHEQUE_BOUNCES"}, "conductMetric"),
        ("an EXTERNAL_ key with no domain", "EXTERNAL_T10", {k: v for k, v in base.items() if k != "externalDomain"},
         "externalDomain"),
        ("a domain on a key outside EXTERNAL_", f"NEWS_T{SUF}", base, "EXTERNAL_"),
        ("markup in the description", "EXTERNAL_T11", {**base, "description": "<b>bold</b> claim"}, "description"),
        ("an unknown key", "EXTERNAL_T12", {**base, "colour": "red"}, "colour"),
        ("enabled not a boolean", "EXTERNAL_T13", {**base, "enabled": "yes"}, "enabled"),
    ]
    for what, key, payload, word in bad:
        st, b = submit("EWS_TRIGGER", key, payload)
        msg = canon(b)
        check(f"{what}: 400 naming {word}", st == 400 and word in msg, f"{st} {msg[:300]}")
        check(f"...nothing stored for {key}", master("EWS_TRIGGER", key) is None, "")
    st, b = submit("EWS_TRIGGER", "EXTERNAL_T14", {**base, "lookbackDays": 0})
    check("lookbackDays 0 is refused 400", st == 400 and "lookbackDays" in canon(b), f"{st} {canon(b)[:200]}")

    print("\n-- C. disabled (as shipped): a landed record changes nothing --")
    stub = XS.Stub()
    tag = SUF.lower()
    provs = {"NEWS": (f"XE_NEWS_{SUF}", f"xenews{tag}"), "LITIGATION": (f"XE_LIT_{SUF}", f"xelit{tag}")}
    try:
        for domain, (code, prefix) in provs.items():
            govern("EXTERNAL_DATA_PROVIDER", code, provider_payload(code, domain, prefix, stub.port))
        news, lit = provs["NEWS"][0], provs["LITIGATION"][0]
        cp, ref = booked("A")
        cp_e, ref_e = booked("E")      # never fetched: NOT_STATED
        cp_n, ref_n = booked("N")      # NO_RECORD
        before = {r: state(r) for r in (ref, ref_e, ref_n)}
        fetch(cp, "NEWS", news)
        fetch(cp, "LITIGATION", lit)
        rec_news, rec_lit = hub_record(cp["reference"], "NEWS"), hub_record(cp["reference"], "LITIGATION")
        check("fixture: the hub holds a FOUND news record with one adverse item and a litigation record with one "
              "pending suit as respondent",
              rec_news.get("resultStatus") == "FOUND" and (rec_news.get("summary") or {}).get("adverse") == 1
              and (rec_lit.get("summary") or {}).get("pendingAsRespondent") == 1,
              canon({"news": rec_news.get("summary"), "lit": rec_lit.get("summary")}))
        r0 = run(ref)
        check("disabled: no EXTERNAL_DATA signal is raised", not ext(r0["signals"]), canon(r0["signals"])[:300])
        check("...and the run carries no externalDataChecks key (byte-identical shape)", "externalDataChecks" not in r0,
              canon(list(r0.keys())))
        check("...the run's signals equal the plain scan's, field for field", content(scan(ref)) == content(r0["signals"]), "")
        base_internal = internal(r0["signals"])

        print("\n-- D. enabled: the band decides the severity --")
        trigger(NEWS_KEY, enabled=True)
        trigger(LIT_KEY, enabled=True)
        r1 = run(ref)
        n1, l1 = ext(r1["signals"], NEWS_KEY), ext(r1["signals"], LIT_KEY)
        check("one adverse item raises exactly one EXTERNAL_ADVERSE_NEWS signal, MEDIUM (amber), source EXTERNAL_DATA",
              len(n1) == 1 and n1[0]["severity"] == "MEDIUM", canon(n1))
        rat = (n1[0].get("rationale") if n1 else "") or ""
        check("...its rationale names the hub record, the provider and the freshness",
              str(rec_news.get("id")) in rat and news in rat and "FRESH" in rat and ">=1" in rat, rat)
        check("...and quotes no provider text (no headline, no publisher)",
              "Regulator" not in rat and "Sample" not in rat, rat)
        check("one pending suit as respondent raises EXTERNAL_LITIGATION MEDIUM",
              len(l1) == 1 and l1[0]["severity"] == "MEDIUM" and str(rec_lit.get("id")) in (l1[0].get("rationale") or ""),
              canon(l1))
        c1 = checks(r1)
        check("both checks are EVALUATED with the measured value, the band and the record id",
              c1.get(NEWS_KEY, {}).get("state") == "EVALUATED" and c1[NEWS_KEY].get("value") == 1
              and c1[NEWS_KEY].get("band") == "amber" and c1[NEWS_KEY].get("recordId") == rec_news.get("id")
              and c1.get(LIT_KEY, {}).get("value") == 1, canon(c1))
        check("...every internal signal is unchanged", internal(r1["signals"]) == base_internal,
              f"{internal(r1['signals'])} vs {base_internal}")
        check("...the plain scan raises the same signals as the run", content(scan(ref)) == content(r1["signals"]), "")

        XS.sample = news_sample(today)
        stub.set(provs["NEWS"][1], version=2)
        fetch(cp, "NEWS", news, force=True)
        r2 = run(ref)
        n2 = ext(r2["signals"], NEWS_KEY)
        check("three adverse items raise EXTERNAL_ADVERSE_NEWS HIGH (red)", len(n2) == 1 and n2[0]["severity"] == "HIGH"
              and checks(r2)[NEWS_KEY].get("band") == "red" and checks(r2)[NEWS_KEY].get("value") == 3, canon(n2))
        check("...no provider headline reaches the rationale", all(h not in (n2[0].get("rationale") if n2 else "")
                                                                   for h in ("Plant closure", "Auditor")), canon(n2))

        print("\n-- E. NOT_STATED and NO_RECORD raise nothing --")
        re_ = run(ref_e)
        ce = checks(re_)
        check("a counterparty with nothing landed: both triggers NOT_EVALUATED (NOT_STATED) with the hub's reason, no signal",
              not ext(re_["signals"]) and all(ce.get(k, {}).get("state") == "NOT_EVALUATED" and ce[k].get("reasonCode") == "NOT_STATED"
                                              and "has landed" in (ce[k].get("reason") or "")
                                              for k in (NEWS_KEY, LIT_KEY)), canon(ce))
        stub.set(provs["NEWS"][1], mode="no_record", version=3)
        fetch(cp_n, "NEWS", news)
        rn = run(ref_n)
        cn = checks(rn)
        check("a provider's stated absence (NO_RECORD): EVALUATED at 0, no signal",
              cn.get(NEWS_KEY, {}).get("state") == "EVALUATED" and cn[NEWS_KEY].get("value") == 0
              and not ext(rn["signals"], NEWS_KEY), canon(cn.get(NEWS_KEY)))
        stub.set(provs["NEWS"][1], mode="ok")

        print("\n-- F. lookbackDays counts within its window --")
        trigger(NEWS_KEY, enabled=True, lookbackDays=30)
        rf = run(ref)
        cf = checks(rf).get(NEWS_KEY, {})
        check("lookbackDays 30: the 40-day-old item is not counted; the undated one is, and said so (2, amber)",
              cf.get("value") == 2 and cf.get("lookbackDays") == 30 and cf.get("undatedCounted") == 1
              and cf.get("band") == "amber", canon(cf))
        check("...raising MEDIUM", [s["severity"] for s in ext(rf["signals"], NEWS_KEY)] == ["MEDIUM"],
              canon(ext(rf["signals"])))
        trigger(NEWS_KEY, enabled=True, lookbackDays=1)
        cf1 = checks(run(ref)).get(NEWS_KEY, {})
        check("lookbackDays 1: only the undated item counts (1)", cf1.get("value") == 1, canon(cf1))

        print("\n-- G. the hub unavailable: NOT_EVALUATED, the scan still answers --")
        outage_case(ref, base_internal)

        print("\n-- H. nothing of record moved --")
        for r in (ref, ref_e, ref_n):
            check(f"{r}: rating, pricing, capital, decisions, limits, status and the booked exposure are byte-identical",
                  state(r) == before[r], "")
    finally:
        XS.sample = REAL_SAMPLE
        restore()
        for domain, (code, prefix) in provs.items():
            try:
                govern("EXTERNAL_DATA_PROVIDER", code, provider_payload(code, domain, prefix, stub.port, approved=False))
            except BaseException as e:  # noqa: BLE001
                check(f"the test provider {code} was retired", False, str(e))
        stub.stop()


def fault_proxy(upstream):
    """Forwards to counterparty-service; the hub's facts read answers 503."""
    class P(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            if self.path.startswith("/api/external-data/facts"):
                out = json.dumps({"message": "external data hub unavailable (test fault)"}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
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


def outage_case(ref, base_internal):
    jar = os.path.join(ROOT, "portfolio-service", "target", "portfolio-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the outage case boots a private portfolio-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    proxy = fault_proxy("http://127.0.0.1:8082")
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": None, "origination": 8083, "risk": 8084, "decision": 8085,
              "portfolio": None, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "counterparty":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "portfolio":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"
    data_dir = tempfile.mkdtemp(prefix="ext-ews-outage-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = H.wait_health(port, 180)
        check("a private portfolio-service came up (its counterparty-service is the fault proxy)", up)
        if not up:
            return
        st, b = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
        check("the deal is booked on the private portfolio-service", st == 200, f"{st} {b}")
        st, r = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/ews/run")
        check("the scan still answers 200 with the hub down", st == 200, f"{st} {canon(r)[:300]}")
        if st != 200:
            return
        c = checks(r)
        check("every external trigger is NOT_EVALUATED HUB_UNAVAILABLE with the reason",
              all(c.get(k, {}).get("state") == "NOT_EVALUATED" and c[k].get("reasonCode") == "HUB_UNAVAILABLE"
                  and c[k].get("reason") for k in (NEWS_KEY, LIT_KEY)), canon(c))
        check("...no external signal is raised (an outage is never a clean read, nor a breach)", not ext(r["signals"]),
              canon(r["signals"])[:300])
        check("...the internal signals are the shared stack's", internal(r["signals"]) == base_internal,
              f"{internal(r['signals'])} vs {base_internal}")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        proxy.shutdown()
        shutil.rmtree(data_dir, ignore_errors=True)


def restore():
    for key in RESTORE_KEYS:
        try:
            cur = master("EWS_TRIGGER", key)
            if cur is None or canon(cur.get("payload")) != canon(ORIGINAL[key]):
                govern("EWS_TRIGGER", key, ORIGINAL[key])
        except BaseException as e:  # noqa: BLE001
            check(f"the trigger {key} was restored", False, str(e))


def main(provider):
    body(provider)


if __name__ == "__main__":
    K.main_with("e2e_external_ews", main)
