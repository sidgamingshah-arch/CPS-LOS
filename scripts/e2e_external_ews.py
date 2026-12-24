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


def cp_master(cp_id):
    _, c = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    return canon(c)


def oracle(cp_ref):
    """The enabled triggers' value and band, recomputed here from the hub's facts (bands >=1 amber / >=3 red)."""
    out = {}
    for key, domain, field in ((NEWS_KEY, "NEWS", "adverse"), (LIT_KEY, "LITIGATION", "pendingAsRespondent")):
        rec = hub_record(cp_ref, domain)
        v = (rec.get("summary") or {}).get(field, 0) if rec.get("resultStatus") == "FOUND" else 0
        out[key] = (v, "red" if v >= 3 else "amber" if v >= 1 else None)
    return out


def latest_scan_event(ref):
    evs = [e for e in K.audit("portfolio", "Application", ref) if e.get("eventType") == "EWS_SCAN"]
    evs.sort(key=lambda e: e.get("id") or 0)
    return (evs[-1].get("detail") or {}) if evs else {}


def news_sample(today):
    """Three adverse items: two dated (2 and 40 days old) and one undated."""
    def s(domain, subject, mode):
        if domain != "news":
            return REAL_SAMPLE(domain, subject, mode)
        if "ExtEwsZ" in (subject.get("legalName") or ""):
            return {"items": [{"headline": "New plant opens", "publisher": "Sample Wire", "category": "BUSINESS",
                               "publishedOn": (today - dt.timedelta(days=3)).isoformat(), "sentiment": 0.5}]}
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
    st, b = call("POST", "/config/api/masters/EWS_TRIGGER/bulk",
                 [{"recordKey": "EXTERNAL_T15", "jurisdiction": None, "payload": {**base, "externalDomain": "CIBIL"}}],
                 actor=MAKER)
    check("the bulk path refuses the same way (400 EWS_EXTERNAL_DOMAIN_UNSUPPORTED), nothing stored",
          st == 400 and "EWS_EXTERNAL_DOMAIN_UNSUPPORTED" in canon(b) and master("EWS_TRIGGER", "EXTERNAL_T15") is None,
          f"{st} {canon(b)[:200]}")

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
        cp_z, ref_z = booked("Z")      # a record with no adverse item
        before = {r: state(r) for r in (ref, ref_e, ref_n, ref_z)}
        masters_before = {c["id"]: cp_master(c["id"]) for c in (cp, cp_e, cp_n, cp_z)}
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
        want = oracle(cp["reference"])
        check("the run's checks equal an independent oracle over the facts read from the hub",
              {k: (c1[k].get("value"), c1[k].get("band")) for k in (NEWS_KEY, LIT_KEY)} == want, f"{canon(c1)} vs {want}")
        check("...amber signals score 0.6", all(x.get("score") == 0.6 for x in n1 + l1), canon(n1 + l1))
        ev = latest_scan_event(ref)
        check("the EWS_SCAN trail's externalSignals equal the raised external signals",
              sorted((x.get("trigger"), x.get("band")) for x in (ev.get("externalSignals") or []))
              == sorted((NEWS_KEY, "amber") if x["signalType"] == NEWS_KEY else (LIT_KEY, "amber") for x in n1 + l1)
              and len(ev.get("externalSignals") or []) == 2, canon(ev))

        XS.sample = news_sample(today)
        stub.set(provs["NEWS"][1], version=2)
        fetch(cp, "NEWS", news, force=True)
        r2 = run(ref)
        n2 = ext(r2["signals"], NEWS_KEY)
        check("three adverse items raise EXTERNAL_ADVERSE_NEWS HIGH (red)", len(n2) == 1 and n2[0]["severity"] == "HIGH"
              and checks(r2)[NEWS_KEY].get("band") == "red" and checks(r2)[NEWS_KEY].get("value") == 3, canon(n2))
        check("...no provider headline reaches the rationale", all(h not in (n2[0].get("rationale") if n2 else "")
                                                                   for h in ("Plant closure", "Auditor")), canon(n2))
        check("...a red signal scores 0.8", n2 and n2[0].get("score") == 0.8, canon(n2))
        sw = must(*call("POST", f"{PF}/monitoring/sweep/{ref}", actor="portfolio.manager"), "monitoring sweep")
        check("a HIGH external signal opens no collections case (only SEVERE escalates)",
              sw.get("escalated") is False and sw.get("collectionsCaseId") is None, canon(sw))
        _, rows = call("GET", f"{PF}/exposures/{ref}/ews")
        row = next((x for x in rows or [] if x.get("signalType") == NEWS_KEY), None)
        st, dsp = call("POST", f"{PF}/ews/{(row or {}).get('id')}/disposition", {"status": "REVIEWED"}, actor="portfolio.manager")
        check("...and is dispositioned like any signal (REVIEWED)", row is not None and st == 200
              and (dsp or {}).get("status") == "REVIEWED", f"{st} {canon(dsp)[:200]}")

        trigger(LIT_KEY, enabled=True, thresholds={"amber": ">=1"})
        stub.set(provs["LITIGATION"][1], mode="adverse", version=2)
        fetch(cp, "LITIGATION", lit, force=True)
        ra = run(ref)
        la = ext(ra["signals"], LIT_KEY)
        check("an amber-only trigger never yields HIGH: two suits as respondent raise MEDIUM",
              checks(ra).get(LIT_KEY, {}).get("value") == 2 and [x["severity"] for x in la] == ["MEDIUM"], canon(la))
        trigger(LIT_KEY, enabled=True)

        stub.set(provs["NEWS"][1], version=4)   # a new provider reference: the fixtures share a subject key
        fz = fetch(cp_z, "NEWS", news)
        check("fixture: the no-adverse news record LANDS", fz.get("outcome") == "LANDED", canon(fz)[:400])
        rz = run(ref_z)
        cz = checks(rz).get(NEWS_KEY, {})
        check("a record with no adverse item: EVALUATED value 0, no band, no signal",
              cz.get("state") == "EVALUATED" and cz.get("value") == 0 and cz.get("band") is None
              and not ext(rz["signals"], NEWS_KEY), canon(cz))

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

        print("\n-- G. a private portfolio-service: no request while off, STALE, subject, outages --")
        private_case(cp, ref)

        print("\n-- H. nothing of record moved --")
        for r in (ref, ref_e, ref_n, ref_z):
            check(f"{r}: rating, pricing, capital, decisions, limits, status and the booked exposure are byte-identical",
                  state(r) == before[r], "")
        for c in (cp, cp_e, cp_n, cp_z):
            check(f"{c['reference']}: the counterparty master is byte-identical", cp_master(c["id"]) == masters_before[c["id"]], "")
    finally:
        XS.sample = REAL_SAMPLE
        restore()
        for domain, (code, prefix) in provs.items():
            try:
                govern("EXTERNAL_DATA_PROVIDER", code, provider_payload(code, domain, prefix, stub.port, approved=False))
            except BaseException as e:  # noqa: BLE001
                check(f"the test provider {code} was retired", False, str(e))
        stub.stop()


class Proxy:
    """A programmable forwarding proxy. `rules(path, method)` may answer a fault (status, body) before forwarding;
    `rewrite(path, body)` may change a 200 JSON answer. Counts every request whose path starts with `count_prefix`."""

    def __init__(self, upstream, count_prefix=None):
        self.mode = "pass"
        self.count = 0
        outer = self

        class P(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, st, out, ct="application/json"):
                self.send_response(st)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def _do(self):
                path = self.path.split("?")[0]
                if count_prefix and path.startswith(count_prefix):
                    outer.count += 1
                fault = outer.fault(path, self.command)
                if fault:
                    return self._send(fault[0], json.dumps(fault[1]).encode())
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
                if st == 200:
                    out = outer.rewrite(path, self.path, out)
                self._send(st, out, ct)

            do_GET = do_POST = do_PUT = do_DELETE = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), P)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def fault(self, path, method):
        return None

    def rewrite(self, path, full, out):
        return out

    def stop(self):
        self.srv.shutdown()


HUB_FAULT = "external data hub unavailable (test fault)"
CFG_FAULT = "config-service unavailable (test fault)"


class HubProxy(Proxy):
    """In front of counterparty-service: `stale` rewrites every facts record's freshness to STALE, `subject` adds a
    request-entered identifier label to the NEWS record, `down` answers the facts path 503."""

    def fault(self, path, method):
        if self.mode == "down" and path == "/api/external-data/facts":
            return 503, {"status": 503, "message": HUB_FAULT}
        return None

    def rewrite(self, path, full, out):
        if path != "/api/external-data/facts" or self.mode not in ("stale", "subject"):
            return out
        b = json.loads(out)
        rec = b.get("record")
        if isinstance(rec, dict):
            if self.mode == "stale":
                rec["freshness"] = {**(rec.get("freshness") or {}), "status": "STALE"}
            elif "domain=NEWS" in full:
                rec["subjectIdentifierLabel"] = "registration number entered with the request (masked)"
        return json.dumps(b).encode()


class ConfigProxy(Proxy):
    """In front of config-service: `down` answers GET /api/masters/EWS_TRIGGER 503; `held` serves that list with
    `held_key`'s amber band rewritten to a bare number (a record stored before the grammar); every other path passes."""
    held_key = None

    def fault(self, path, method):
        if self.mode == "down" and method == "GET" and path == "/api/masters/EWS_TRIGGER":
            return 503, {"status": 503, "message": CFG_FAULT}
        return None

    def rewrite(self, path, full, out):
        if self.mode != "held" or path != "/api/masters/EWS_TRIGGER":
            return out
        rows = json.loads(out)
        for r in rows if isinstance(rows, list) else []:
            if r.get("recordKey") == self.held_key:
                p = dict(r.get("payload") or {})
                p["thresholds"] = {"amber": 1}
                r["payload"] = p
        return json.dumps(rows).encode()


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


def private_case(cp, ref):
    jar = os.path.join(ROOT, "portfolio-service", "target", "portfolio-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the private cases boot a portfolio-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    hub = HubProxy("http://127.0.0.1:8082", count_prefix="/api/external-data/facts")
    cfg = ConfigProxy("http://127.0.0.1:8081")
    port, dead = H.free_port(), H.free_port()
    shared = {"config": None, "counterparty": None, "origination": 8083, "risk": 8084, "decision": 8085,
              "portfolio": None, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "counterparty":
            env[var] = f"http://127.0.0.1:{hub.port}"
        elif name == "config":
            env[var] = f"http://127.0.0.1:{cfg.port}"
        elif name == "portfolio":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"
    data_dir = tempfile.mkdtemp(prefix="ext-ews-private-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def prun():
        st, r = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/ews/run")
        check("...the private scan answers 200", st == 200, f"{st} {canon(r)[:300]}")
        return r if st == 200 else {"signals": []}

    def last_event():
        st, arr = private_call(port, "GET", f"/api/audit/subject?type=Application&id={q(ref)}")
        evs = sorted([e for e in (arr if isinstance(arr, list) else []) if e.get("eventType") == "EWS_SCAN"],
                     key=lambda e: e.get("id") or 0)
        return (evs[-1].get("detail") or {}) if evs else {}

    try:
        up = H.wait_health(port, 180)
        check("a private portfolio-service came up (its counterparty and config URLs are proxies)", up)
        if not up:
            return
        st, b = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops")
        check("the deal is booked on the private portfolio-service", st == 200, f"{st} {b}")
        for key in (NEWS_KEY, LIT_KEY):
            govern("EWS_TRIGGER", key, ORIGINAL[key])

        hub.count = 0
        r0 = prun()
        check("as shipped (both triggers off): no externalDataChecks key, and NO facts request reaches the hub",
              "externalDataChecks" not in r0 and hub.count == 0, f"{hub.count} {canon(list(r0.keys()))}")
        check("...the EWS_SCAN detail carries neither new key",
              not ({"externalSignals", "externalNotEvaluated"} & set(last_event())), canon(last_event()))
        healthy_internal = internal(r0["signals"])

        cfg.mode = "down"
        r1 = prun()
        c1 = r1.get("externalDataChecks") or []
        check("EWS_TRIGGER unreadable (every external trigger off): ONE EWS_TRIGGERS_UNREADABLE check with the reason",
              len(c1) == 1 and c1[0].get("reasonCode") == "EWS_TRIGGERS_UNREADABLE" and c1[0].get("state") == "NOT_EVALUATED"
              and CFG_FAULT in (c1[0].get("reason") or ""), canon(c1))
        check("...the other rules run on their lenient fallbacks, signals as in the healthy run",
              internal(r1["signals"]) == healthy_internal, f"{internal(r1['signals'])} vs {healthy_internal}")
        check("...the trail carries externalNotEvaluated", any(x.get("trigger") == "EWS_TRIGGER"
                                                             for x in last_event().get("externalNotEvaluated") or []),
              canon(last_event()))
        cfg.mode = "pass"

        trigger(NEWS_KEY, enabled=True)
        trigger(LIT_KEY, enabled=True, thresholds={"amber": ">=5"})
        hub.mode = "stale"
        r2 = prun()
        c2 = checks(r2)
        n2 = ext(r2["signals"], NEWS_KEY)
        check("STALE and breaching (3 adverse items): the signal stands, STALE in its rationale",
              len(n2) == 1 and "STALE" in (n2[0].get("rationale") or "") and c2.get(NEWS_KEY, {}).get("state") == "EVALUATED",
              canon(n2))
        check("STALE and clean (2 suits vs amber >=5): NOT_EVALUATED RECORD_STALE, no signal",
              c2.get(LIT_KEY, {}).get("reasonCode") == "RECORD_STALE" and not ext(r2["signals"], LIT_KEY), canon(c2.get(LIT_KEY)))

        hub.mode = "subject"
        r3 = prun()
        c3 = checks(r3).get(NEWS_KEY, {})
        check("a record landed on a request-entered identifier: NOT_EVALUATED SUBJECT_NOT_COUNTERPARTY, no signal",
              c3.get("reasonCode") == "SUBJECT_NOT_COUNTERPARTY" and not ext(r3["signals"], NEWS_KEY), canon(c3))

        hub.mode = "pass"
        cfg.held_key, cfg.mode = LIT_KEY, "held"
        r5 = prun()
        c5 = checks(r5)
        check("a stored record that fails the grammar on read: NOT_EVALUATED TRIGGER_HELD naming the problem, no signal",
              c5.get(LIT_KEY, {}).get("reasonCode") == "TRIGGER_HELD" and "thresholds" in (c5[LIT_KEY].get("reason") or "")
              and not ext(r5["signals"], LIT_KEY), canon(c5.get(LIT_KEY)))
        check("...the other external trigger is still evaluated", c5.get(NEWS_KEY, {}).get("state") == "EVALUATED",
              canon(c5.get(NEWS_KEY)))
        cfg.mode = "pass"

        hub.mode = "down"
        hub.count = 0
        r4 = prun()
        c4 = checks(r4)
        check("the hub down: every enabled trigger NOT_EVALUATED HUB_UNAVAILABLE with the upstream's own message",
              all(c4.get(k, {}).get("reasonCode") == "HUB_UNAVAILABLE" and HUB_FAULT in (c4[k].get("reason") or "")
                  for k in (NEWS_KEY, LIT_KEY)), canon(c4))
        check("...ONE facts request reached the hub for the scan (the first outage short-circuits the rest)",
              hub.count == 1, str(hub.count))
        check("...no external signal; the other rules' signals as in the healthy run",
              not ext(r4["signals"]) and internal(r4["signals"]) == healthy_internal, canon(r4["signals"])[:300])
        check("...the trail carries externalNotEvaluated for both",
              {x.get("trigger") for x in last_event().get("externalNotEvaluated") or []} == {NEWS_KEY, LIT_KEY},
              canon(last_event()))
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        hub.stop()
        cfg.stop()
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
