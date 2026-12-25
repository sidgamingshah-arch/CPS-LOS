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
  H  Safety contract: rating, pricing, capital, decisions, limits, status, the booked exposure and its ECL byte-identical.

  Round 2 (the integration review): an independent oracle of the internal rules on a DPD-45 fixture (C, D, and the
  private config-down / hub-down runs); the oracle over the hub's facts refuses a missing measure; litigation NO_RECORD;
  an amber-only trigger at four suits; four more gate refusals; the lookback edges (N = 30, 2, 1); F2 jurisdiction copies
  of a run-unique trigger; in G the proxy modes nofresh / nomeasure / noresult and the carry-forward of a prior external
  signal across HUB_UNAVAILABLE, EWS_TRIGGERS_UNREADABLE and TRIGGER_HELD (replaced by a superseding record).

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


def booked(tag, dpd=0):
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
    must(*call("POST", f"{PF}/exposures/{ref}/register", {"daysPastDue": dpd}, actor="credit.ops"), f"book {tag}")
    must(*call("POST", f"{PF}/exposures/{ref}/ecl", actor="credit.ops"), f"ecl {tag}")
    return cp, ref


def state(ref):
    _, e = call("GET", f"{PF}/exposures/{ref}")
    e = e if isinstance(e, dict) else {}
    _, ecl = call("GET", f"{PF}/exposures/{ref}/ecl/latest")
    ecl = ecl if isinstance(ecl, dict) else {}
    return canon({"figures": K.figures_of_record(ref),
                  "exposure": {k: e.get(k) for k in ("ead", "pd", "lgd", "finalGrade", "daysPastDue", "status", "stage")},
                  "ecl": {k: v for k, v in ecl.items() if k not in ("computedAt", "createdAt")}})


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


def oracle(cp_ref, reader=None):
    """The enabled triggers' value and band, recomputed here from the hub's facts (bands >=1 amber / >=3 red). A FOUND
    record whose summary states no whole count is refused (MEASURE_NOT_STATED), never read as 0; NO_RECORD is a stated 0."""
    out = {}
    for key, domain, field in ((NEWS_KEY, "NEWS", "adverse"), (LIT_KEY, "LITIGATION", "pendingAsRespondent")):
        rec = (reader or hub_record)(cp_ref, domain)
        if rec.get("resultStatus") == "NO_RECORD":
            v = 0
        elif rec.get("resultStatus") == "FOUND":
            v = (rec.get("summary") or {}).get(field)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                out[key] = ("MEASURE_NOT_STATED", None)
                continue
        else:
            out[key] = ("RESULT_NOT_STATED", None)
            continue
        out[key] = (v, "red" if v >= 3 else "amber" if v >= 1 else None)
    return out


def agrees(chk, want):
    """The run's checks agree with the oracle: a refused measure is that NOT_EVALUATED reason, else (value, band)."""
    for k, (v, band) in want.items():
        c = chk.get(k) or {}
        if isinstance(v, str):
            if c.get("state") != "NOT_EVALUATED" or c.get("reasonCode") != v:
                return False
        elif c.get("state") != "EVALUATED" or (c.get("value"), c.get("band")) != (v, band):
            return False
    return True


def _bound(v, fallback):
    """EwsTriggerDto.numberIn: a bare number, or a string whose leading operators are dropped; else the fallback."""
    if v is None:
        return fallback
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().lstrip("<>=").strip()
    try:
        return float(s) if s else fallback
    except ValueError:
        return fallback


def _jfmt(x, places):
    """Java's %.<n>f: the shortest decimal digits of the double (repr, as Java's FormattedFloatingDecimal reads them),
    rounded HALF_UP. Decimal(x) would round the exact binary value instead: 1.005 is "1.00" there, "1.01" in Java."""
    from decimal import Decimal, ROUND_HALF_UP
    return str(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _jscore(x):
    """EwsService.build: Math.round(score * 1000) / 1000."""
    import math
    return math.floor(x * 1000.0 + 0.5) / 1000.0


def internal_oracle(ref, dpd, grade, triggers_readable=True):
    """The internal rules' signals (type, severity, source, score, rationale, proposedAction), recomputed here from origination's credit inputs, the EWS_TRIGGER
    records (last record per key, as the scan reads them; the built-in fallbacks when config cannot be read) and the
    exposure's DPD and grade. The fixtures carry no covenant and no conduct delivery: anything else is refused."""
    _, ci = call("GET", f"/origination/api/applications/{q(ref)}/credit-inputs")
    ratios = (ci or {}).get("ratios") or {}
    _, covs = call("GET", f"/decision/api/decisions/{q(ref)}/covenants")
    if covs not in ([], None):
        return ("ORACLE_REFUSED", "the fixture carries covenants")
    trig = {}
    if triggers_readable:
        _, rows = call("GET", "/config/api/masters/EWS_TRIGGER")
        for r in rows or []:
            if isinstance(r.get("payload"), dict):
                trig[r["recordKey"]] = r["payload"]
    def on(key):
        p = trig.get(key)
        return p is None or p.get("enabled") is not False
    def th(key, band, fb):
        return _bound(((trig.get(key) or {}).get("thresholds") or {}).get(band), fb)
    if on("RATIO_DATA_GAP") and "RATIO_DATA_GAP" in trig:
        return ("ORACLE_REFUSED", "RATIO_DATA_GAP is enabled")
    out = []
    lev, dscr = ratios.get("NET_LEVERAGE"), ratios.get("DSCR")
    lt, dt_ = th("NET_LEVERAGE", "amber", 4.0), th("DSCR", "amber", 1.1)
    if on("NET_LEVERAGE") and lev is not None and lev > lt:
        out.append(("LEVERAGE_SPIKE", "MEDIUM", "INTERNAL", _jscore(min(0.5 + (lev - lt) / 10.0, 0.9)),
                    f"Net leverage {_jfmt(lev, 1)}x above {_jfmt(lt, 1)}x watch level",
                    "Refresh financials; assess for watchlist"))
    if on("DSCR") and dscr is not None and dscr < dt_:
        out.append(("DSCR_PRESSURE", "HIGH", "INTERNAL", 0.8,
                    f"DSCR {_jfmt(dscr, 2)} below {_jfmt(dt_, 2)}x — debt-service pressure",
                    "Engage RM; consider review trigger"))
    if on("DPD") and dpd >= int(th("DPD", "amber", 30)):
        severe = dpd >= int(th("DPD", "red", 90))
        out.append(("DAYS_PAST_DUE", "SEVERE" if severe else "HIGH", "INTERNAL", 0.95 if severe else 0.7,
                    f"{dpd} days past due",
                    "Candidate for stage migration — staging is human-decided, not auto-applied"))
    if grade in ("CCC", "CC", "C", "D"):
        out.append(("SUB_INVESTMENT_GRADE", "HIGH", "EXTERNAL", 0.72,
                    f"Current grade {grade} is deep sub-investment grade",
                    "Watchlist candidate; review remediation options"))
    return sorted(out)


def internal_fields(sigs):
    """The six fields of the internal rules' signals (every non-EXTERNAL_DATA signal), sorted, as the oracle states them."""
    return sorted((s.get("signalType"), s.get("severity"), s.get("source"), s.get("score"),
                   s.get("rationale"), s.get("proposedAction"))
                  for s in sigs if s.get("source") != "EXTERNAL_DATA")


def same_internal(sigs, want, scan_detail):
    """The scan's internal signals equal the oracle's six fields. The rationale is dropped from BOTH sides only when
    the compared scan's own EWS_SCAN detail says llmDrafted (a configured model may rewrite the prose on that lane);
    on every other scan it is compared."""
    if not isinstance(want, list):
        return False
    got = internal_fields(sigs)
    if (scan_detail or {}).get("llmDrafted"):
        def strip(rows):
            return sorted(tuple(r[:4]) + (None,) + tuple(r[5:]) for r in rows)
        return strip(got) == strip(want)
    return got == want


def exposure_of(ref):
    _, e = call("GET", f"{PF}/exposures/{ref}")
    return e if isinstance(e, dict) else {}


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


def more_suits(prev, name, n):
    """`prev`, with `n` further pending suits as respondent added to the litigation answer of the subject named `name`."""
    def s(domain, subject, mode):
        out = prev(domain, subject, mode)
        if domain == "litigation" and name in (subject.get("legalName") or ""):
            out = dict(out)
            out["cases"] = list(out.get("cases") or []) + [
                {"caseNumber": f"CS/9{i}/2025", "court": "Sample Court", "filedOn": "2025-01-0" + str(i + 1),
                 "role": "RESPONDENT", "caseType": "Commercial suit", "status": "PENDING", "amountClaimed": 1000000,
                 "currency": "INR"} for i in range(n)]
        return out
    return s


def edge_sample(prev, name, today):
    """`prev`, with the news answer of the subject named `name` holding four DATED adverse items on the lookback edges:
    today, yesterday, today-29 and today-30."""
    def s(domain, subject, mode):
        if domain == "news" and name in (subject.get("legalName") or ""):
            return {"items": [{"headline": f"Edge item {d}", "publisher": "Sample Wire", "category": "ADVERSE",
                               "publishedOn": (today - dt.timedelta(days=d)).isoformat(), "sentiment": -0.6}
                              for d in (0, 1, 29, 30)]}
        return prev(domain, subject, mode)
    return s


J_KEY = f"EXTERNAL_NEWSJ{SUF}"


def submit_j(jur, payload):
    rec = must(*call("POST", "/config/api/masters/EWS_TRIGGER", {"recordKey": J_KEY, "jurisdiction": jur, "payload": payload},
                     actor=MAKER), f"submit {J_KEY}@{jur}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {J_KEY}@{jur}")


def jurisdiction_copies(ref, cp):
    """A run-unique news trigger with a global record, an AE-CBUAE copy on another band and an IN-RBI copy switched
    off (the deal is IN-RBI). Every copy is switched off in `finally` (a disabled record is not read)."""
    jp = {**ORIGINAL[NEWS_KEY], "enabled": True}
    jp.pop("lookbackDays", None)
    written = []
    try:
        submit_j(None, jp)
        written.append(None)
        submit_j("AE-CBUAE", {**jp, "thresholds": {"amber": ">=10"}})
        written.append("AE-CBUAE")
        want = oracle(cp["reference"])[NEWS_KEY]
        cj = checks(run(ref)).get(J_KEY, {})
        check("another jurisdiction's copy (AE-CBUAE, amber >=10) is not read for an IN-RBI deal: the global bands apply",
              cj.get("state") == "EVALUATED" and (cj.get("value"), cj.get("band")) == want and want[1] == "red", canon(cj))
        submit_j("IN-RBI", {**jp, "enabled": False})
        written.append("IN-RBI")
        submit_j(None, {**jp, "description": "re-approved after the IN-RBI copy, so the global row is read after it"})
        _, rows = call("GET", "/config/api/masters/EWS_TRIGGER")
        order = [r.get("jurisdiction") for r in rows or [] if r.get("recordKey") == J_KEY]
        check("fixture: the list holds the IN-RBI copy BEFORE the global record (the order the guard must withstand)",
              "IN-RBI" in order and None in order and order.index("IN-RBI") < order.index(None), canon(order))
        rj = run(ref)
        check("the deal's own jurisdiction's copy wins over the global record: switched off there, the trigger is not "
              "read for the IN-RBI deal (no check, no signal)",
              J_KEY not in checks(rj) and not ext(rj["signals"], J_KEY), canon(checks(rj).get(J_KEY)))
    finally:
        for jur in written:
            try:
                submit_j(jur, {**jp, "enabled": False})
            except BaseException as e:  # noqa: BLE001
                check(f"the test trigger {J_KEY}@{jur} was switched off", False, str(e))
        _, rows = call("GET", "/config/api/masters/EWS_TRIGGER")
        check(f"every copy of the test trigger {J_KEY} is switched off at the end",
              all((r.get("payload") or {}).get("enabled") is False for r in rows or [] if r.get("recordKey") == J_KEY), "")


def body(_provider):
    today = dt.date.today()
    print("\n-- 0. the oracle's formatting (no call) --")
    # Recorded once against String.format("%.2f|%.1f", 1.005, 4.35) on the stack's JDK (OpenJDK 21.0.13.1): "1.01|4.4".
    check("fixture (no call): the oracle formats as Java's %.nf does — 1.005 at two places is 1.01, 4.35 at one is 4.4",
          _jfmt(1.005, 2) == "1.01" and _jfmt(4.35, 1) == "4.4", f"{_jfmt(1.005, 2)} {_jfmt(4.35, 1)}")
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
        ("a band with no operator ('3')", "EXTERNAL_T16", {**base, "thresholds": {"amber": "3", "red": ">=5"}}, "amber"),
        ("a negative band ('>=-1')", "EXTERNAL_T17", {**base, "thresholds": {"amber": ">=-1", "red": ">=3"}}, "amber"),
        ("a band past nine digits ('>=1234567890')", "EXTERNAL_T18",
         {**base, "thresholds": {"amber": ">=1", "red": ">=1234567890"}}, "red"),
        ("a description of 1001 characters", "EXTERNAL_T19", {**base, "description": "d" * 1001}, "description"),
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
        cp_d, ref_d = booked("D", dpd=45)   # an internal rule fires: the external triggers must leave it as it is
        cp_l, ref_l = booked("L")      # the lookback edges
        refs = (ref, ref_e, ref_n, ref_z, ref_d, ref_l)
        before = {r: state(r) for r in refs}
        _, ecl0 = call("GET", f"{PF}/exposures/{ref}/ecl/latest")   # the pre-case ECL row, for H's re-run
        ecl0 = ecl0 if isinstance(ecl0, dict) else {}
        masters_before = {c["id"]: cp_master(c["id"]) for c in (cp, cp_e, cp_n, cp_z, cp_d, cp_l)}
        grade_d = exposure_of(ref_d).get("finalGrade")
        want_d = internal_oracle(ref_d, 45, grade_d)
        check("fixture: DPD 45 fires the internal DPD rule (HIGH, below the severe cut) in the oracle",
              isinstance(want_d, list) and ("DAYS_PAST_DUE", "HIGH") in [w[:2] for w in want_d], canon(want_d))
        as_sigs = [dict(zip(("signalType", "severity", "source", "score", "rationale", "proposedAction"), w))
                   for w in (want_d if isinstance(want_d, list) else [])]
        reworded = [dict(s, rationale="(a model's rewording) " + str(s["rationale"])) for s in as_sigs]
        check("fixture (no call): the comparison drops the rationale only on a scan whose detail says llmDrafted — "
              "reworded prose matches under llmDrafted, not without it; the oracle's own prose matches without it",
              bool(as_sigs) and same_internal(reworded, want_d, {"llmDrafted": True})
              and not same_internal(reworded, want_d, {}) and same_internal(as_sigs, want_d, {}),
              canon(reworded))
        st, ecl_d = call("GET", f"{PF}/exposures/{ref_d}/ecl/latest")
        check("fixture: every deal carries an ECL run of record (state() compares it)", st == 200 and isinstance(ecl_d, dict)
              and ecl_d.get("ecl") is not None, f"{st} {canon(ecl_d)[:200]}")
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
        check("...its internal signals equal an independent oracle of the internal rules",
              same_internal(r0["signals"], internal_oracle(ref, 0, exposure_of(ref).get("finalGrade")),
                            latest_scan_event(ref)),
              canon(internal_fields(r0["signals"])))
        r0d = run(ref_d)
        base_internal_d = internal(r0d["signals"])
        check("the DPD-45 deal (disabled): its internal signals equal the oracle, DAYS_PAST_DUE HIGH among them",
              same_internal(r0d["signals"], want_d, latest_scan_event(ref_d)), f"{canon(internal_fields(r0d['signals']))} vs {canon(want_d)}")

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
        r1d = run(ref_d)
        check("the DPD-45 deal (enabled, nothing landed): its internal signals are unchanged and equal the oracle",
              internal(r1d["signals"]) == base_internal_d and same_internal(r1d["signals"], want_d, latest_scan_event(ref_d)),
              f"{canon(internal_fields(r1d['signals']))} vs {canon(want_d)}")
        check("...and its external checks are NOT_EVALUATED (nothing landed), raising nothing",
              not ext(r1d["signals"]) and all(c.get("state") == "NOT_EVALUATED" for c in checks(r1d).values())
              and set(checks(r1d)) == {NEWS_KEY, LIT_KEY}, canon(checks(r1d)))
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
        XS.sample = more_suits(XS.sample, "ExtEwsA", 2)
        stub.set(provs["LITIGATION"][1], mode="adverse", version=5)
        fetch(cp, "LITIGATION", lit, force=True)
        ra4 = run(ref)
        la4 = ext(ra4["signals"], LIT_KEY)
        check("...and four suits (past what the seeded red band would call red) still raise MEDIUM amber: no red is "
              "inherited from the seed",
              checks(ra4).get(LIT_KEY, {}).get("value") == 4 and checks(ra4)[LIT_KEY].get("band") == "amber"
              and [x["severity"] for x in la4] == ["MEDIUM"], canon(checks(ra4).get(LIT_KEY)))
        XS.sample = news_sample(today)
        stub.set(provs["LITIGATION"][1], mode="adverse", version=6)
        fetch(cp, "LITIGATION", lit, force=True)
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
        stub.set(provs["LITIGATION"][1], mode="no_record", version=7)
        fl = fetch(cp_n, "LITIGATION", lit)
        rec_nl = hub_record(cp_n["reference"], "LITIGATION")
        check("fixture: the litigation provider's stated absence LANDS as NO_RECORD",
              fl.get("outcome") == "LANDED" and rec_nl.get("resultStatus") == "NO_RECORD", canon(fl)[:300])
        rnl = run(ref_n)
        cnl = checks(rnl).get(LIT_KEY, {})
        check("a litigation NO_RECORD: EVALUATED at 0 (a stated zero, not its summary), no band, no signal",
              cnl.get("state") == "EVALUATED" and cnl.get("value") == 0 and cnl.get("band") is None
              and cnl.get("recordId") == rec_nl.get("id") and not ext(rnl["signals"], LIT_KEY), canon(cnl))
        check("...and the oracle over the hub's facts agrees for both triggers",
              {k: (checks(rnl)[k].get("value"), checks(rnl)[k].get("band")) for k in (NEWS_KEY, LIT_KEY)}
              == oracle(cp_n["reference"]), canon(checks(rnl)))
        stub.set(provs["LITIGATION"][1], mode="ok")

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

        XS.sample = edge_sample(XS.sample, "ExtEwsL", today)
        stub.set(provs["NEWS"][1], version=8)
        fetch(cp_l, "NEWS", news)
        for n, want in ((30, 3), (2, 2), (1, 1)):
            trigger(NEWS_KEY, enabled=True, lookbackDays=n)
            ce_ = checks(run(ref_l)).get(NEWS_KEY, {})
            check(f"lookbackDays {n} over items dated today, yesterday, today-29 and today-30: {want} counted "
                  f"(the window is today and the {n - 1} day(s) before it; today-{n} is outside)",
                  ce_.get("value") == want and ce_.get("undatedCounted") == 0, canon(ce_))
        XS.sample = news_sample(today)

        print("\n-- F2. a jurisdiction's own record wins; another jurisdiction's is not read --")
        jurisdiction_copies(ref, cp)

        print("\n-- G. a private portfolio-service: no request while off, STALE, subject, outages --")
        private_case(cp, ref)

        print("\n-- H. nothing of record moved --")
        for r in refs:
            check(f"{r}: rating, pricing, capital, decisions, limits, status, the booked exposure and its ECL are byte-identical",
                  state(r) == before[r], "")
        for c in (cp, cp_e, cp_n, cp_z, cp_d, cp_l):
            check(f"{c['reference']}: the counterparty master is byte-identical", cp_master(c["id"]) == masters_before[c["id"]], "")
        # u3c-ews-8 / N2: the ECL RE-RUN with a HIGH external signal OPEN stages and provisions as before
        trigger(NEWS_KEY, enabled=True)
        run(ref)
        _, rows_h = call("GET", f"{PF}/exposures/{ref}/ews")
        open_news = [s for s in rows_h or [] if s.get("signalType") == NEWS_KEY and s.get("status") == "OPEN"
                     and s.get("severity") == "HIGH"]
        check("fixture: the deal holds an OPEN HIGH EXTERNAL_ADVERSE_NEWS row before the ECL re-run",
              len(open_news) == 1, canon([(s.get("signalType"), s.get("status"), s.get("severity")) for s in rows_h or []]))
        st_e, ecl1 = call("POST", f"{PF}/exposures/{ref}/ecl", actor="credit.ops")
        ecl_keys = ("stage", "pd12m", "pdLifetime", "lgd", "ead", "macroOverlay", "ecl", "iracClass", "iracProvision",
                    "reportedProvision", "stagingBasis")
        check("an ECL re-run with that signal OPEN: stage, PDs, LGD, EAD, overlay, ECL, IRAC and staging basis equal the "
              "pre-case row's (only its id and time differ)",
              st_e == 200 and all(k in ecl0 for k in ecl_keys) and ecl0.get("stage") is not None
              and {k: (ecl1 or {}).get(k) for k in ecl_keys} == {k: ecl0.get(k) for k in ecl_keys},
              canon({k: (ecl1 or {}).get(k) for k in ecl_keys}) + " vs " + canon({k: ecl0.get(k) for k in ecl_keys}))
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
                fault = outer.fault(path, self.command, self.path)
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

    def fault(self, path, method, full=""):
        return None

    def rewrite(self, path, full, out):
        return out

    def stop(self):
        self.srv.shutdown()


HUB_FAULT = "external data hub unavailable (test fault)"
CFG_FAULT = "config-service unavailable (test fault)"
HUB_REFUSED_MSG = ("EXTERNAL_DATA_DOMAIN_UNKNOWN: 'NEWS' is not an active EXTERNAL_DATA_DOMAIN record; domain must be "
                   "one of LITIGATION (test fault)")
HUB_NOCP_MSG = "No counterparty CP-REFUSED (test fault)"


class HubProxy(Proxy):
    """In front of counterparty-service: `stale` rewrites every facts record's freshness to STALE, `nofresh` removes it,
    `nomeasure` removes the summary's counts, `noresult` removes the result status, `subject` adds a request-entered
    identifier label to the NEWS record, `down` answers the facts path 503, `refused` answers the NEWS facts read 400 in
    the hub's own shape (a domain record not served), `nocp` answers every facts read 404 (a counterparty not held)."""

    def fault(self, path, method, full=""):
        if self.mode == "down" and path == "/api/external-data/facts":
            return 503, {"status": 503, "message": HUB_FAULT}
        if self.mode == "refused" and path == "/api/external-data/facts" and "domain=NEWS" in full:
            return 400, {"status": 400, "error": "Bad Request", "message": HUB_REFUSED_MSG}
        if self.mode == "nocp" and path == "/api/external-data/facts":
            return 404, {"status": 404, "error": "Not Found", "message": HUB_NOCP_MSG}
        return None

    def rewrite(self, path, full, out):
        if path != "/api/external-data/facts" or self.mode not in ("stale", "subject", "nofresh", "nomeasure", "noresult"):
            return out
        b = json.loads(out)
        rec = b.get("record")
        if isinstance(rec, dict):
            if self.mode == "stale":
                rec["freshness"] = {**(rec.get("freshness") or {}), "status": "STALE"}
            elif self.mode == "nofresh":
                rec.pop("freshness", None)
            elif self.mode == "nomeasure":
                rec["summary"] = {k: v for k, v in (rec.get("summary") or {}).items()
                                  if k not in ("adverse", "pendingAsRespondent", "pending")}
            elif self.mode == "noresult":
                rec.pop("resultStatus", None)
            elif "domain=NEWS" in full:
                rec["subjectIdentifierLabel"] = "registration number entered with the request (masked)"
        return json.dumps(b).encode()


class ConfigProxy(Proxy):
    """In front of config-service: `down` answers GET /api/masters/EWS_TRIGGER 503; `held` serves that list with
    `held_key`'s amber band rewritten to a bare number (a record stored before the grammar); every other path passes."""
    held_key = None

    def fault(self, path, method, full=""):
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
        st, b = private_call(port, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 45}, actor="credit.ops")
        check("the deal is booked on the private portfolio-service at 45 days past due", st == 200, f"{st} {b}")
        _, pe = private_call(port, "GET", f"/api/portfolio/exposures/{ref}")
        grade = (pe or {}).get("finalGrade") if isinstance(pe, dict) else None
        want_int = internal_oracle(ref, 45, grade)
        want_fallback = internal_oracle(ref, 45, grade, triggers_readable=False)
        check("fixture: the internal oracle has DAYS_PAST_DUE HIGH on the private deal",
              isinstance(want_int, list) and ("DAYS_PAST_DUE", "HIGH") in [w[:2] for w in want_int], canon(want_int))

        def via_proxy(cp_ref, domain):
            _, f = private_call(hub.port, "GET", f"/api/external-data/facts?counterpartyRef={q(cp_ref)}&domain={domain}")
            return (f or {}).get("record") or {}

        def rows():
            _, arr = private_call(port, "GET", f"/api/portfolio/exposures/{ref}/ews")
            return arr if isinstance(arr, list) else []
        for key in (NEWS_KEY, LIT_KEY):
            govern("EWS_TRIGGER", key, ORIGINAL[key])

        hub.count = 0
        r0 = prun()
        check("as shipped (both triggers off): no externalDataChecks key, and NO facts request reaches the hub",
              "externalDataChecks" not in r0 and hub.count == 0, f"{hub.count} {canon(list(r0.keys()))}")
        check("...the EWS_SCAN detail carries neither new key",
              not ({"externalSignals", "externalNotEvaluated"} & set(last_event())), canon(last_event()))
        healthy_internal = internal(r0["signals"])
        check("...its internal signals equal the independent oracle (DPD 45 among them)",
              same_internal(r0["signals"], want_int, last_event()), f"{canon(internal_fields(r0['signals']))} vs {canon(want_int)}")

        cfg.mode = "down"
        r1 = prun()
        c1 = r1.get("externalDataChecks") or []
        check("EWS_TRIGGER unreadable (every external trigger off): ONE EWS_TRIGGERS_UNREADABLE check with the reason",
              len(c1) == 1 and c1[0].get("reasonCode") == "EWS_TRIGGERS_UNREADABLE" and c1[0].get("state") == "NOT_EVALUATED"
              and CFG_FAULT in (c1[0].get("reason") or ""), canon(c1))
        check("...the other rules run on their lenient fallbacks, signals as in the healthy run",
              internal(r1["signals"]) == healthy_internal, f"{internal(r1['signals'])} vs {healthy_internal}")
        check("...and equal the oracle computed on the built-in fallback thresholds",
              same_internal(r1["signals"], want_fallback, last_event()), f"{canon(internal_fields(r1['signals']))} vs {canon(want_fallback)}")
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

        hub.mode = "nofresh"
        rf = prun()
        cf = checks(rf)
        nf = ext(rf["signals"], NEWS_KEY)
        check("a record stating no freshness and breaching: the signal stands, its freshness NOT_STATED in the rationale",
              len(nf) == 1 and "NOT_STATED" in (nf[0].get("rationale") or "") and cf.get(NEWS_KEY, {}).get("freshness") == "NOT_STATED",
              canon(cf.get(NEWS_KEY)))
        check("a record stating no freshness and clean: NOT_EVALUATED RECORD_STALE (an unstated freshness is not FRESH)",
              cf.get(LIT_KEY, {}).get("reasonCode") == "RECORD_STALE" and "NOT_STATED" in (cf[LIT_KEY].get("reason") or "")
              and not ext(rf["signals"], LIT_KEY), canon(cf.get(LIT_KEY)))

        hub.mode = "nomeasure"
        rm = prun()
        cm = checks(rm)
        check("a FOUND record whose summary states no count: both NOT_EVALUATED MEASURE_NOT_STATED, no signal (never 0)",
              all(cm.get(k, {}).get("reasonCode") == "MEASURE_NOT_STATED" and cm[k].get("value") is None
                  for k in (NEWS_KEY, LIT_KEY)) and not ext(rm["signals"]), canon(cm))
        check("...and the oracle over the same facts refuses the missing measure the same way",
              agrees(cm, oracle(cp["reference"], via_proxy))
              and all(v[0] == "MEASURE_NOT_STATED" for v in oracle(cp["reference"], via_proxy).values()),
              canon(oracle(cp["reference"], via_proxy)))

        hub.mode = "noresult"
        rr = prun()
        cr = checks(rr)
        check("a record stating no result: both NOT_EVALUATED RESULT_NOT_STATED, no signal",
              all(cr.get(k, {}).get("reasonCode") == "RESULT_NOT_STATED" for k in (NEWS_KEY, LIT_KEY))
              and not ext(rr["signals"]) and agrees(cr, oracle(cp["reference"], via_proxy)), canon(cr))

        hub.mode = "pass"
        cfg.held_key, cfg.mode = LIT_KEY, "held"
        r5 = prun()
        c5 = checks(r5)
        check("a stored record that fails the grammar on read: NOT_EVALUATED TRIGGER_HELD naming the problem, no signal",
              c5.get(LIT_KEY, {}).get("reasonCode") == "TRIGGER_HELD" and "thresholds" in (c5[LIT_KEY].get("reason") or "")
              and not ext(r5["signals"], LIT_KEY), canon(c5.get(LIT_KEY)))
        check("...the other external trigger is still evaluated", c5.get(NEWS_KEY, {}).get("state") == "EVALUATED",
              canon(c5.get(NEWS_KEY)))
        n5 = ext(r5["signals"], NEWS_KEY)
        kept = n5[0].get("id") if n5 else None
        check("fixture: that scan raised (and stored) an EXTERNAL_ADVERSE_NEWS HIGH row",
              kept is not None and n5[0].get("severity") == "HIGH", canon(n5))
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
        check("...and the internal signals equal the oracle", same_internal(r4["signals"], want_int, last_event()),
              canon(internal_fields(r4["signals"])))

        def carried_row():
            return next((x for x in rows() if x.get("id") == kept), None)

        row = carried_row()
        check("the hub down: the prior EXTERNAL_ADVERSE_NEWS row is carried forward untouched (same id, OPEN, HIGH)",
              row is not None and row.get("signalType") == NEWS_KEY and row.get("status") == "OPEN"
              and row.get("severity") == "HIGH", canon(row))
        cf4 = r4.get("externalCarriedForward") or []
        check("...the run names it under externalCarriedForward with the outage, and does not list it among its signals",
              [(x.get("trigger"), x.get("signalId")) for x in cf4] == [(NEWS_KEY, kept)]
              and "HUB_UNAVAILABLE" in (cf4[0].get("reason") or "") and kept not in [x.get("id") for x in r4["signals"]],
              canon(cf4))
        check("...and so does the EWS_SCAN trail", [x.get("signalId") for x in last_event().get("externalCarriedForward") or []]
              == [kept], canon(last_event()))
        hub.mode = "pass"

        cfg.mode = "down"
        r6 = prun()
        cf6 = r6.get("externalCarriedForward") or []
        check("EWS_TRIGGER unreadable: every prior external row is carried (EWS_TRIGGERS_UNREADABLE), the row untouched",
              [x.get("signalId") for x in cf6] == [kept] and "EWS_TRIGGERS_UNREADABLE" in (cf6[0].get("reason") or "")
              and (carried_row() or {}).get("status") == "OPEN", canon(cf6))
        check("...internal signals on the fallback thresholds equal the oracle", same_internal(r6["signals"], want_fallback, last_event()),
              canon(internal_fields(r6["signals"])))
        cfg.held_key, cfg.mode = NEWS_KEY, "held"
        r7 = prun()
        cf7 = r7.get("externalCarriedForward") or []
        check("the news trigger held on read (TRIGGER_HELD): its prior row is carried, the row untouched",
              [x.get("signalId") for x in cf7] == [kept] and "TRIGGER_HELD" in (cf7[0].get("reason") or "")
              and carried_row() is not None, canon(cf7))
        cfg.mode = "pass"

        # N6: a refusal (a hub 400 / 404) is not a read the hub answered: the prior row is carried, per domain
        hub.mode, hub.count = "refused", 0
        r9 = prun()
        c9 = checks(r9)
        cf9 = r9.get("externalCarriedForward") or []
        check("the hub refuses the NEWS facts read (400, its domain record not served): NOT_EVALUATED HUB_REFUSED quoting it",
              c9.get(NEWS_KEY, {}).get("reasonCode") == "HUB_REFUSED" and HUB_REFUSED_MSG in (c9[NEWS_KEY].get("reason") or ""),
              canon(c9.get(NEWS_KEY)))
        check("...a refusal is per domain: LITIGATION still EVALUATED, both facts reads reached the hub (no short-circuit)",
              c9.get(LIT_KEY, {}).get("state") == "EVALUATED" and hub.count == 2, canon(c9.get(LIT_KEY)) + f" count={hub.count}")
        row = carried_row()
        check("...the prior EXTERNAL_ADVERSE_NEWS row is carried untouched (same id, OPEN, HIGH)",
              row is not None and row.get("status") == "OPEN" and row.get("severity") == "HIGH", canon(row))
        check("...named under externalCarriedForward with HUB_REFUSED, not among the run's signals, and on the EWS_SCAN trail",
              [(x.get("trigger"), x.get("signalId")) for x in cf9] == [(NEWS_KEY, kept)]
              and "HUB_REFUSED" in (cf9[0].get("reason") or "") and kept not in [x.get("id") for x in r9["signals"]]
              and [x.get("signalId") for x in last_event().get("externalCarriedForward") or []] == [kept],
              canon(cf9))
        hub.mode = "nocp"
        r10 = prun()
        c10 = checks(r10)
        cf10 = r10.get("externalCarriedForward") or []
        check("the hub answers 404 (the counterparty not held): both checks HUB_REFUSED, the row carried, every reason HUB_REFUSED",
              all(c10.get(k, {}).get("reasonCode") == "HUB_REFUSED" for k in (NEWS_KEY, LIT_KEY))
              and kept in [x.get("signalId") for x in cf10] and cf10
              and all("HUB_REFUSED" in (x.get("reason") or "") for x in cf10)
              and (carried_row() or {}).get("status") == "OPEN", canon(cf10))

        hub.mode = "subject"
        r8 = prun()
        check("a superseding record (SUBJECT_NOT_COUNTERPARTY, a read the hub answered) is not an outage: the prior row is replaced, nothing carried",
              carried_row() is None and "externalCarriedForward" not in r8 and not ext(r8["signals"], NEWS_KEY),
              canon([x.get("signalType") for x in rows()]))
        hub.mode = "pass"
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
