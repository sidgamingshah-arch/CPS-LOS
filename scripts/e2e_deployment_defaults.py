#!/usr/bin/env python3
"""Deployment defaults (U2 lane b, M7): helix.deployment.* replaces the India literals, and the FX base is fixed per
store.

helix-common `DeploymentDefaults` holds five keys; each key's UNSET value is the literal it replaced, so an unset
deployment answers byte for byte as before. A set key moves only its sites; an explicit request value always wins.
limit-service records the base its store was built in (`fx_store_base`, V2.410) and refuses a boot under another base.

Sections:
  A. static        - every converted site's literal is gone and the file reads the holder; FxService.BASE is gone;
                     the SHIPPED_* constants are defined only in DeploymentDefaults; (round 2) the due-diligence rule
                     reads the CAPITAL_SA pack first, config validates it at draft and sign-off, the boot audit exists,
                     and V2.410 holds fx_store_base to one row on both lines.
  B. shared stack  - (unset) every no-parameter read equals its explicit IN-RBI form; /fx states INR with the seeded
                     currencies; presentation currencies IN-RBI -> INR, AE-CBUAE -> AED, BH-CBB -> none; the RAROC
                     case's due-diligence uplift applies on IN-RBI only, its trace naming DEPLOYMENT_DEFAULT / IN-RBI;
                     every service states SHIPPED_DEFAULT and stamped no DEPLOYMENT_DEFAULTS_BOUND.
  C. invalid       - bare jar boots, each on a fresh empty data dir, refuse DEPLOYMENT_DEFAULT_INVALID naming the key
                     (env and -D spellings), a misspelt key refuses DEPLOYMENT_DEFAULT_UNKNOWN; one case on copilot.
  D. FX guard      - a bare limit-service with base AED: seeds {AED: 1.0} only, records AED / FIRST_BOOT; a currency
                     with no rate in force is refused (409 FX_RATE_NOT_IN_FORCE, nothing written) until two people put
                     its first rate in force; the created root (INR, base 44,000) and the tree view (base AED); a blank
                     currency is 409 FX_CURRENCY_NOT_STATED (nothing written), a padded ' INR' converts and (round
                     3) a UTILISE in it is stored INR; one DEPLOYMENT_DEFAULTS_BOUND per boot; an unset restart
                     refuses FX_BASE_MISMATCH and changes no row; AED boots.
  E. rows present  - a seeded store with its record removed: an unset boot backfills INR / PRE_EXISTING through the
                     migration; an AED boot then refuses; no row = FX_BASE_UNRECORDED; a second row is refused by the
                     unique index; two rows written around it = FX_BASE_RECORD_AMBIGUOUS.
  F. private stack - every service with AE-CBUAE / AED / BH=BHD / dd AE-CBUAE: one DEPLOYMENT_DEFAULTS_BOUND per
                     service naming the four keys; the no-parameter reads answer AE-CBUAE; a DOA-routed noting, a CRM
                     pull (stub), the presentation currency, the dd rule on a rated two-facility deal and on the RAROC
                     case, and the copilot's two concentration reads (stub); (round 2) a CAPITAL_SA
                     due_diligence_required that is not a boolean is 400 at draft and 409 at sign-off, and a signed
                     pack stating it decides over the deployment list both ways (source PACK in both traces).
  G. untouched     - the shared stack's probe deal (rating, capital, pricing, status, routing preview), its book reads
                     and the FX view, before and after the private runs: no private run leaked into the shared stack.
                     The unset deployment's byte-identity with the cut is proven by the full regression running
                     unchanged (the brief's "Run unchanged" list), not by this section.

Needs: the shared stack (scripts/run-all.sh) and every jar built (mvn -DskipTests clean package).
"""
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402  (wrapped, never edited)

ROOT = H.ROOT
GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080")
CONFIG = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081")
# The jars a run boots. A mutation proof points this at a second checkout's build, so the shared stack's own jars are
# never rebuilt under it; unset, the jars of this checkout.
JAR_ROOT = os.environ.get("HELIX_DD_JAR_ROOT", ROOT)
if JAR_ROOT != ROOT:
    H.ROOT = JAR_ROOT   # the private stack's jars too
LIMIT_JAR = os.path.join(JAR_ROOT, "limit-service", "target", "limit-service.jar")
COPILOT_JAR = os.path.join(JAR_ROOT, "copilot-service", "target", "copilot-service.jar")
SEEDED = {"INR", "AED", "USD", "EUR", "GBP", "SGD"}
SFX = str(int(time.time()))[-6:]

R = H.Results()
check = R.check
call = H.call
canon = H.canon

# Round 2 (b-gov-1): the event a boot stamps when any helix.deployment.* key is SET.
BOUND = "DEPLOYMENT_DEFAULTS_BOUND"
ENV_KEY = {"HELIX_DEPLOYMENT_JURISDICTION": "helix.deployment.jurisdiction",
           "HELIX_DEPLOYMENT_BASE_CURRENCY": "helix.deployment.base-currency",
           "HELIX_DEPLOYMENT_CURRENCY_BY_JURISDICTION": "helix.deployment.currency-by-jurisdiction",
           "HELIX_DEPLOYMENT_CURRENCY_BY_COUNTRY": "helix.deployment.currency-by-country",
           "HELIX_DEPLOYMENT_CAPITAL_DUE_DILIGENCE_JURISDICTIONS": "helix.deployment.capital-due-diligence-jurisdictions"}

# Keys that carry the read time, dropped before two reads are compared.
TIME_KEYS = {"readAt", "asOf", "generatedAt", "computedAt", "capturedAt", "fetchedAt", "snapshotAt", "evaluatedAt"}


def strip_time(o):
    if isinstance(o, dict):
        return {k: strip_time(v) for k, v in o.items() if k not in TIME_KEYS}
    if isinstance(o, list):
        return [strip_time(x) for x in o]
    return o


def gw(method, path, body=None, actor="cro"):
    return call(GW, method, path, body, actor=actor)


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:400]}", flush=True)
        raise SystemExit(1)
    return b


def bound_events(base):
    """(status, total, events) of this service's DEPLOYMENT_DEFAULTS_BOUND events (base = a service, not a gateway)."""
    st, ev = call(base, "GET", f"/api/audit/by-type?eventType={BOUND}", actor=None)
    if st != 200 or not isinstance(ev, dict):
        return st, None, []
    return st, ev.get("total"), ev.get("events") or []


def bound_ok(events, want):
    """Every event is the engine's, on Deployment/defaults, and its detail is exactly the SET keys with their values."""
    return all(e.get("actorType") == "SYSTEM" and e.get("subjectType") == "Deployment"
               and e.get("subjectId") == "defaults" and (e.get("detail") or {}) == want for e in events)


# ---------------------------------------------------------------- bare jar boots

def bare_env(port, data_dir, extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
    dead = H.free_port()
    for var in H.URL_ENV.values():
        env[var] = f"http://127.0.0.1:{dead}"
    env["CONFIG_SERVICE_URL"] = CONFIG
    env["SERVER_PORT"] = str(port)
    env["HELIX_DATA_DIR"] = data_dir
    env.update(extra or {})
    return env


class Bare:
    """One bare service jar on an OS-assigned port over a given data dir (as e2e_fx_persistence boots limit-service)."""

    def __init__(self, jar, data_dir, env=None, jvm_args=None, label="bare"):
        self.port = H.free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.data_dir = data_dir
        self.log_path = os.path.join(data_dir, f"{label}-{self.port}.log")
        os.makedirs(data_dir, exist_ok=True)
        self.logf = open(self.log_path, "wb")
        self.proc = subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1"] + (jvm_args or []) + ["-jar", jar],
                                     cwd=ROOT, env=bare_env(self.port, data_dir, env), stdout=self.logf,
                                     stderr=subprocess.STDOUT)

    def log(self):
        try:
            with open(self.log_path, "r", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def wait_up(self, timeout=180):
        """True once healthy; False if the process exited first or the time ran out."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False
            st, h = call(self.base, "GET", "/actuator/health", actor=None, timeout=3)
            if st == 200 and isinstance(h, dict) and h.get("status") == "UP":
                return True
            time.sleep(1)
        return False

    def wait_exit(self, timeout=150):
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
        self.logf.close()


def wait_fx_seeded(b, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st, fx = call(b.base, "GET", "/api/limits/eod/fx", actor=None, timeout=5)
        if st == 200 and isinstance(fx, dict) and fx.get("rates"):
            return fx
        time.sleep(1)
    return None


def refused(b, code, timeout=150):
    """(exited non-zero, the code is in the log) for a boot that must refuse."""
    # A boot that comes up healthy was not refused: stop it at once rather than wait out the timeout
    # (under a mutation proof every case boots, and waiting each one out would outlast run_suite's budget).
    up = b.wait_up(timeout)
    rc = None if up else b.wait_exit(10)
    if rc is None:
        b.stop()
    log = b.log()
    return rc is not None and rc != 0, code in log, log


def db_rows(data_dir, table):
    con = sqlite3.connect(os.path.join(data_dir, "limit.db"))
    try:
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        rows = con.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        return cols, rows
    finally:
        con.close()


def db_exec(data_dir, *sql):
    con = sqlite3.connect(os.path.join(data_dir, "limit.db"))
    try:
        for s in sql:
            con.execute(s)
        con.commit()
    finally:
        con.close()


# ---------------------------------------------------------------- A. static

def section_a():
    print("\n== A. Static: every converted site reads the holder ==", flush=True)
    sites = [
        ("limit-service/src/main/java/com/helix/limit/service/FxService.java",
         'public static final String BASE = "INR";'),
        ("copilot-service/src/main/java/com/helix/copilot/service/CopilotService.java", 'up.concentration("IN-RBI")'),
        ("copilot-service/src/main/java/com/helix/copilot/service/CopilotService.java",
         'up.concentrationMulti("IN-RBI", true)'),
        ("counterparty-service/src/main/java/com/helix/counterparty/service/CounterpartyService.java",
         'if (j.startsWith("IN")) return "INR";'),
        ("portfolio-service/src/main/java/com/helix/portfolio/service/BookCurrencyPolicy.java",
         'this.reportingCurrency = r == null ? "INR" : r;'),
        ("portfolio-service/src/main/java/com/helix/portfolio/api/PortfolioController.java",
         '@RequestParam(defaultValue = "IN-RBI")'),
        ("decision-service/src/main/java/com/helix/decision/api/DecisionController.java",
         'doaLadder(@RequestParam(defaultValue = "IN-RBI")'),
        ("decision-service/src/main/java/com/helix/decision/service/CompanyIntelService.java",
         '? "IN-RBI" : jurisdiction.strip()'),
        ("risk-service/src/main/java/com/helix/risk/service/RiskService.java", '"IN-RBI".equals(in.jurisdiction())'),
        ("risk-service/src/main/java/com/helix/risk/service/RarocCaseService.java",
         '"IN-RBI".equals(c.getJurisdiction())'),
        ("decision-service/src/main/java/com/helix/decision/service/NotingService.java",
         'str(n.getPayload(), "jurisdiction", "IN-RBI")'),
        ("counterparty-service/src/main/java/com/helix/counterparty/service/CrmObligorPullService.java",
         '? raw.jurisdiction() : "IN-RBI"'),
    ]
    for path, frag in sites:
        with open(os.path.join(ROOT, path)) as f:
            text = f.read()
        check(f"{os.path.basename(path)}: the literal `{frag}` is gone", frag not in text)
        check(f"{os.path.basename(path)}: reads DeploymentDefaults / helix.deployment.",
              "DeploymentDefaults" in text or "helix.deployment." in text or "FxService.base()" in text
              or "CapitalEngine.dueDiligenceRule(" in text)
    base_hits, shipped_defs = [], []
    for d, _, files in os.walk(ROOT):
        if "/target" in d or "/node_modules" in d or "/.git" in d:
            continue
        for fn in files:
            if not fn.endswith(".java"):
                continue
            p = os.path.join(d, fn)
            with open(p, errors="replace") as f:
                t = f.read()
            if "FxService.BASE" in t or re.search(r"\bBASE\s*=\s*\"INR\"", t):
                base_hits.append(os.path.relpath(p, ROOT))
            if re.search(r"\bSHIPPED_(JURISDICTION|BASE_CURRENCY|CURRENCY_BY_JURISDICTION|CURRENCY_BY_COUNTRY"
                                 r"|CAPITAL_DUE_DILIGENCE_JURISDICTIONS)\s*=", t):
                shipped_defs.append(os.path.relpath(p, ROOT))
    check("FxService.BASE occurs nowhere (javadoc included)", not base_hits, str(base_hits))
    check("the five SHIPPED_* constants are defined only in DeploymentDefaults",
          shipped_defs == ["helix-common/src/main/java/com/helix/common/deployment/DeploymentDefaults.java"],
          str(shipped_defs))
    with open(os.path.join(ROOT, "helix-common/src/main/resources/META-INF/spring.factories")) as f:
        check("the post-processor is registered in helix-common spring.factories",
              "com.helix.common.deployment.DeploymentDefaultsEnvironmentPostProcessor" in f.read())

    def src(path):
        with open(os.path.join(ROOT, path)) as f:
            return f.read()

    # Round 2 (b-gov-1): the CAPITAL_SA pack decides; the deployment list is only the fallback.
    rule = src("helix-common/src/main/java/com/helix/common/deployment/CapitalDueDiligenceRule.java")
    check("CapitalDueDiligenceRule: the pack's due_diligence_required first, the deployment list only as the fallback",
          'KEY = "due_diligence_required"' in rule and "Source.PACK" in rule
          and "DeploymentDefaults.capitalDueDiligenceRequired(jurisdiction), Source.DEPLOYMENT_DEFAULT" in rule)
    engine = src("risk-service/src/main/java/com/helix/risk/service/CapitalEngine.java")
    check("CapitalEngine: both traces add dueDiligenceRuleSource / dueDiligenceRuleValue (putDueDiligenceRule twice)",
          engine.count("putDueDiligenceRule(trace, dueDiligence);") == 2
          and "CAPITAL_DUE_DILIGENCE_RULE_UNREADABLE" in engine)
    cfg = src("config-service/src/main/java/com/helix/config/service/ConfigService.java")
    check("ConfigService: CAPITAL_SA runs CapitalDueDiligenceRule.problems at draft (400) and at sign-off (409)",
          "CapitalDueDiligenceRule.problems(payload)" in cfg
          and "CapitalDueDiligenceRule.problems(pack.getPayload())" in cfg)
    aud = src("helix-common/src/main/java/com/helix/common/deployment/DeploymentDefaultsAudit.java")
    check("DeploymentDefaultsAudit stamps DEPLOYMENT_DEFAULTS_BOUND on Deployment/defaults, only when a key is SET",
          '"DEPLOYMENT_DEFAULTS_BOUND"' in aud and '"Deployment"' in aud and '"defaults"' in aud
          and "if (set.isEmpty()) return;" in aud)
    # Round 2 (b-conc-1): one fx_store_base row is a database guarantee on both migration lines.
    sq = src("limit-service/src/main/resources/db/migration/V2.410__u2b_fx_store_base.sql")
    pg = src("limit-service/src/main/resources/db/migration-postgres/V2.410__u2b_fx_store_base.sql")
    check("V2.410 (both lines): singleton integer default 1 not null under the unique index uq_fx_store_base_singleton",
          "singleton integer default 1 not null" in sq.lower() and "create unique index uq_fx_store_base_singleton" in sq.lower()
          and "singleton integer default 1 not null" in pg.lower()
          and "uq_fx_store_base_singleton on fx_store_base (singleton nulls first)" in pg.lower())


# ---------------------------------------------------------------- probe deal helpers

def line(v):
    return {"value": v, "sourceDocument": "dd.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.96}


def per(label, ccy, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IFRS", "currency": ccy, "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def spread(ccy):
    return {"periods": [
        per("FY2024", ccy, 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", ccy, 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9)]}


def cp_body(name, jur, country, **over):
    b = {"legalName": name, "legalForm": "PUBLIC_LTD", "registrationNo": "DDR" + re.sub(r"[^A-Z0-9]", "", name.upper())[-14:],
         "jurisdiction": jur, "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": country,
         "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
         "highRiskJurisdiction": False, "complexOwnership": False}
    b.update(over)
    return b


def new_deal(c, jur, country, ccy, tag, second_facility=False):
    """counterparty -> application (TERM_LOAN, PROPERTY) [+ REVOLVING_CREDIT] -> spread -> confirm -> rate.
    `c(method, gateway_path, body, actor)` answers a gateway-style path (the shared gateway, or a private stack)."""
    st, cp = c("POST", "/counterparty/api/counterparties", cp_body(f"DD Probe {tag} {SFX} Ltd", jur, country), "rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    op = "/origination/api/applications"
    st, app = c("POST", op, {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": jur, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": ccy, "tenorMonths": 60, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": 40_000_000, "secured": True}, "rm.user")
    app = must(st, app, f"application {tag}")
    ref = app["reference"]
    if second_facility:
        st, f2 = c("POST", f"{op}/{ref}/facilities", {"facilityType": "REVOLVING_CREDIT", "amount": 20_000_000,
                                                      "currency": ccy, "tenorMonths": 24,
                                                      "purpose": "Working capital"}, "rm.user")
        must(st, f2, f"second facility {tag}")
    st, sp = c("POST", f"{op}/{ref}/spread", spread(ccy), "analyst.user")
    must(st, sp, f"spread {tag}")
    st, cf = c("POST", f"{op}/{ref}/spread/confirm", None, "credit.officer")
    must(st, cf, f"confirm spread {tag}")
    st, r = c("POST", f"/risk/api/risk/{ref}/rate", None, "analyst.user")
    must(st, r, f"rate {tag}")
    return ref, cp


def raroc_trace(base, prefix, jur, ccy, dd_done):
    inputs = {"counterpartyName": f"DD Raroc {jur}", "jurisdiction": jur, "segment": "MID_CORPORATE",
              "sector": "MANUFACTURING", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000, "currency": ccy,
              "tenorMonths": 60, "collateralType": "PROPERTY", "collateralValue": 20_000_000, "secured": True,
              "assumedGrade": "BBB", "ratingSource": "QUOTED", "dueDiligenceDone": dd_done}
    st, case = call(base, "POST", f"{prefix}/api/raroc-cases", {"inputs": inputs}, actor="pricing.pat")
    case = must(st, case, f"open RAROC case {jur}")
    st, priced = call(base, "POST", f"{prefix}/api/raroc-cases/{case['caseRef']}/price", actor="pricing.pat")
    priced = must(st, priced, f"price RAROC case {jur}")
    return priced.get("capitalTrace") or {}


# ---------------------------------------------------------------- B. shared stack, unset

def section_b():
    print("\n== B. Shared stack, unset: every default is the shipped literal ==", flush=True)
    reads = [
        ("DOA ladder", "GET", "/decision/api/decisions/doa/ladder", None),
        ("concentration", "GET", "/portfolio/api/portfolio/concentration", None),
        ("multi-dimensional concentration", "GET", "/portfolio/api/portfolio/concentration/multi", None),
        ("concentration stress", "POST", "/portfolio/api/portfolio/concentration/stress",
         {"shockedSector": "MANUFACTURING", "pdMultiplier": 2.0, "capitalBufferPct": 0.1}),
        ("company-intel industry view", "GET", "/decision/api/company-intel/industry/MANUFACTURING", None),
    ]
    for label, method, path, body in reads:
        st1, a = gw(method, path, body)
        sep = "&" if "?" in path else "?"
        st2, b = gw(method, f"{path}{sep}jurisdiction=IN-RBI", body)
        check(f"{label}: the no-parameter read equals its explicit IN-RBI form",
              st1 == 200 and st2 == 200 and canon(strip_time(a)) == canon(strip_time(b)),
              f"{st1}/{st2} {canon(strip_time(a))[:200]} vs {canon(strip_time(b))[:200]}")
        check(f"{label}: answers for IN-RBI", isinstance(a, dict) and a.get("jurisdiction") == "IN-RBI",
              str((a or {}).get("jurisdiction") if isinstance(a, dict) else a))
    st, fx = gw("GET", "/limits/api/limits/eod/fx")
    check("/fx states base INR", st == 200 and fx.get("base") == "INR", str(fx)[:200])
    rates = (fx or {}).get("rates") or {}
    check("/fx: INR is 1.0", rates.get("INR") == 1.0, str(rates))
    check("/fx still holds the six seeded currencies", SEEDED <= set(rates), str(sorted(rates)))
    for jur, country, want in [("IN-RBI", "IN", "INR"), ("AE-CBUAE", "AE", "AED"), ("BH-CBB", "BH", None)]:
        st, cp = gw("POST", "/counterparty/api/counterparties", cp_body(f"DD Ccy {jur} {SFX} Ltd", jur, country),
                    actor="rm.user")
        check(f"a {jur} counterparty with no presentation currency gets {want}",
              st == 200 and cp.get("presentationCurrency") == want, f"{st} {str(cp)[:200]}")
    for jur, required, uplift in [("IN-RBI", True, True), ("AE-CBUAE", False, False)]:
        t = raroc_trace(GW, "/risk", jur, "INR", False)
        check(f"RAROC case {jur}, dueDiligenceDone false: dueDiligenceRequired {required}",
              t.get("dueDiligenceRequired") is required, str(t.get("dueDiligenceRequired")))
        check(f"RAROC case {jur}, dueDiligenceDone false: uplift {'above 0' if uplift else '0'}",
              ((t.get("dueDiligenceUplift") or 0) > 0) is uplift, str(t.get("dueDiligenceUplift")))
        check(f"RAROC case {jur}: the trace names the rule's source DEPLOYMENT_DEFAULT with the shipped list IN-RBI"
              " (round 2, b-gov-1: no shipped pack states due_diligence_required)",
              t.get("dueDiligenceRuleSource") == "DEPLOYMENT_DEFAULT" and t.get("dueDiligenceRuleValue") == "IN-RBI",
              f"{t.get('dueDiligenceRuleSource')} {t.get('dueDiligenceRuleValue')}")
        t2 = raroc_trace(GW, "/risk", jur, "INR", True)
        check(f"RAROC case {jur}, dueDiligenceDone true: uplift 0 (non-vacuity)",
              t2.get("dueDiligenceUplift") == 0, str(t2.get("dueDiligenceUplift")))
    for svc in ["config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limits",
                "workflow"]:
        st, d = gw("GET", f"/{svc}/api/platform/deployment-defaults")
        vals = (d or {}).get("values") or [] if isinstance(d, dict) else []
        check(f"{svc}: every key reads SHIPPED_DEFAULT with its shipped value",
              st == 200 and len(vals) == 5 and all(v["source"] == "SHIPPED_DEFAULT" and v["value"] == v["shipped"]
                                                    for v in vals), f"{st} {str(d)[:300]}")
        st, ev = gw("GET", f"/{svc}/api/audit/by-type?eventType={BOUND}")
        check(f"{svc}: an unset deployment stamps no {BOUND} (the shipped trail is unchanged)",
              st == 200 and isinstance(ev, dict) and ev.get("total") == 0, f"{st} {str(ev)[:300]}")
    st, fb = gw("GET", "/limits/api/limits/eod/fx/base")
    check("/fx/base: the shared store is recorded INR, configured INR",
          st == 200 and fb.get("recordedBase") == "INR" and fb.get("configuredBase") == "INR"
          and fb.get("source") in ("FIRST_BOOT", "PRE_EXISTING"), f"{st} {fb}")


# ---------------------------------------------------------------- C. invalid values

def section_c():
    print("\n== C. Invalid values and unknown keys refuse to boot ==", flush=True)
    cases = [
        ("base 'inr' (env)", LIMIT_JAR, {"HELIX_DEPLOYMENT_BASE_CURRENCY": "inr"}, [],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.base-currency"),
        ("base 'XX1' (-D)", LIMIT_JAR, {}, ["-Dhelix.deployment.base-currency=XX1"],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.base-currency"),
        ("jurisdiction blank (env)", LIMIT_JAR, {"HELIX_DEPLOYMENT_JURISDICTION": ""}, [],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.jurisdiction"),
        ("jurisdiction 'in rbi' (-D)", LIMIT_JAR, {}, ["-Dhelix.deployment.jurisdiction=in rbi"],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.jurisdiction"),
        ("currency-by-jurisdiction IN twice", LIMIT_JAR, {}, ["-Dhelix.deployment.currency-by-jurisdiction=IN=INR,IN=AED"],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.currency-by-jurisdiction"),
        ("currency-by-country entry with no '='", LIMIT_JAR, {}, ["-Dhelix.deployment.currency-by-country=IN"],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.currency-by-country"),
        ("misspelt HELIX_DEPLOYMENT_BASE_CURRANCY", LIMIT_JAR, {"HELIX_DEPLOYMENT_BASE_CURRANCY": "AED"}, [],
         "DEPLOYMENT_DEFAULT_UNKNOWN", "HELIX_DEPLOYMENT_BASE_CURRANCY"),
        ("-D in the environment spelling (Spring never binds it)", LIMIT_JAR, {}, ["-DHELIX_DEPLOYMENT_BASE_CURRENCY=AED"],
         "DEPLOYMENT_DEFAULT_UNKNOWN", "HELIX_DEPLOYMENT_BASE_CURRENCY"),
        ("a moved separator helix.deployment.base.currency", LIMIT_JAR, {}, ["-Dhelix.deployment.base.currency=AED"],
         "DEPLOYMENT_DEFAULT_UNKNOWN", "helix.deployment.base.currency"),
        ("copilot: base 'inr' (the rule is helix-common's)", COPILOT_JAR, {"HELIX_DEPLOYMENT_BASE_CURRENCY": "inr"}, [],
         "DEPLOYMENT_DEFAULT_INVALID", "helix.deployment.base-currency"),
    ]
    boots = []
    for label, jar, env, jvm, code, key in cases:
        d = tempfile.mkdtemp(prefix="helix-dd-invalid-")   # a fresh, empty store: only the post-processor can refuse
        boots.append((label, Bare(jar, d, env, jvm, label="invalid"), code, key, d))
    # The positive control: a correctly spelt -D key binds (so the refusals above are not a refusal of every -D).
    pd = tempfile.mkdtemp(prefix="helix-dd-valid-")
    good = Bare(COPILOT_JAR, pd, {}, ["-Dhelix.deployment.jurisdiction=AE-CBUAE"], label="valid")
    for label, b, code, key, d in boots:
        nonzero, has_code, log = refused(b, code)
        check(f"{label}: refuses to boot (non-zero exit)", nonzero, log[-400:])
        check(f"{label}: names {code} and {key}", has_code and key in log, log[-600:])
        b.stop()
        shutil.rmtree(d, ignore_errors=True)
    up = good.wait_up()
    st, dd = call(good.base, "GET", "/api/platform/deployment-defaults", actor=None) if up else (0, None)
    j = next((v for v in (dd or {}).get("values", []) if v["key"] == "helix.deployment.jurisdiction"), {})
    check("control: -Dhelix.deployment.jurisdiction=AE-CBUAE boots and binds (AE-CBUAE, SET)",
          up and j.get("value") == "AE-CBUAE" and j.get("source") == "SET", f"{up} {j} {good.log()[-300:]}")
    good.stop()
    shutil.rmtree(pd, ignore_errors=True)


# ---------------------------------------------------------------- D. FX guard

def section_d():
    print("\n== D. The FX base is fixed per store (bare limit-service, base AED) ==", flush=True)
    d = tempfile.mkdtemp(prefix="helix-dd-fxguard-")
    aed = {"HELIX_DEPLOYMENT_BASE_CURRENCY": "AED"}
    try:
        b = Bare(LIMIT_JAR, d, aed, label="aed")
        check("AED store boots healthy", b.wait_up(), b.log()[-600:])
        fx = wait_fx_seeded(b) or {}
        check("base AED seeds {AED: 1.0} only, no invented cross rate", fx.get("rates") == {"AED": 1.0}, str(fx)[:300])
        check("/fx states base AED", fx.get("base") == "AED", str(fx.get("base")))
        st, fb = call(b.base, "GET", "/api/limits/eod/fx/base", actor=None)
        check("/fx/base records AED / FIRST_BOOT", st == 200 and fb.get("recordedBase") == "AED"
              and fb.get("source") == "FIRST_BOOT" and fb.get("configuredBase") == "AED", f"{st} {fb}")
        _, fsb = db_rows(d, "fx_store_base")
        check("the FIRST_BOOT row is the one row, singleton 1", len(fsb) == 1 and fsb[0][4] == 1, str(fsb))
        st, dd = call(b.base, "GET", "/api/platform/deployment-defaults", actor=None)
        bc = next((v for v in (dd or {}).get("values", []) if v["key"] == "helix.deployment.base-currency"), {})
        check("deployment-defaults states base-currency AED, source SET", bc.get("value") == "AED"
              and bc.get("source") == "SET" and bc.get("shipped") == "INR", str(bc))
        st, r = call(b.base, "POST", "/api/limits/eod/fx/refresh", {"currency": "USD", "rate": 3.67}, actor="treasury.ops")
        check("refreshing USD (no rate in force) is 409", st == 409, f"{st} {r}")
        st, r = call(b.base, "POST", "/api/limits/eod/fx/refresh", {"currency": "AED", "rate": 1.1}, actor="treasury.ops")
        check("AED (the base) at 1.1 is 400", st == 400, f"{st} {r}")
        root = {"cif": f"DD-ROOT-{SFX}", "counterpartyRef": f"DD-ROOT-{SFX}", "code": f"DD-ROOT-{SFX}",
                "sanctionedAmount": 1_000_000, "currency": "INR"}
        st, r = call(b.base, "POST", "/api/limits/root", root, actor="credit.ops")
        check("an INR root on the AED store is 409 FX_RATE_NOT_IN_FORCE", st == 409
              and "FX_RATE_NOT_IN_FORCE" in json.dumps(r), f"{st} {str(r)[:300]}")
        b_cols, b_rows = db_rows(d, "limit_nodes")
        check("the refused root wrote no node", not b_rows, str(b_rows))
        st, p = call(b.base, "POST", "/api/limits/eod/fx/proposals",
                     {"currency": "INR", "rate": 0.044, "reason": "First INR rate for the AED store"},
                     actor="treasury.ops")
        check("INR's first rate is proposed (maker)", st == 200, f"{st} {str(p)[:300]}")
        pid = ((p or {}).get("proposal") or {}).get("id") or (p or {}).get("id")
        st, a = call(b.base, "POST", f"/api/limits/eod/fx/proposals/{pid}/approve", {"note": "checked"},
                     actor="ops.checker")
        check("INR's first rate is approved by a second person (checker)", st == 200, f"{st} {str(a)[:300]}")
        st, r = call(b.base, "POST", "/api/limits/root", root, actor="credit.ops")
        check("once INR's rate is in force, the same root is created", st == 200, f"{st} {str(r)[:300]}")
        r = r if isinstance(r, dict) else {}
        # Round 2 (b-test-1): what was created. The root keeps the REQUEST currency (INR); its base amount is the
        # sanctioned amount converted at the approved rate (1,000,000 x 0.044 = 44,000 AED); the tree view states the
        # store's base (AED). LimitService's build-from-deal root (root.setCurrency(FxService.base())) is not reached
        # here: it needs a decided deal, and the static FxService.BASE check is its guard (handoff, round 2).
        check("the created root keeps the request currency INR, sanctioned 1,000,000",
              r.get("currency") == "INR" and abs(float(r.get("sanctionedAmount") or 0) - 1_000_000) < 0.01,
              f"{r.get('currency')} {r.get('sanctionedAmount')}")
        check("the created root's base amount is 44,000 (1,000,000 x the approved 0.044)",
              abs(float(r.get("baseAmount") or 0) - 44_000) < 0.01, str(r.get("baseAmount")))
        st, tv = call(b.base, "GET", f"/api/limits/view?cif=DD-ROOT-{SFX}", actor=None)
        tv = tv if isinstance(tv, dict) else {}
        node = next((n for n in tv.get("nodes") or [] if n.get("reference") == r.get("reference")), {})
        check("the tree view states base AED, total sanctioned base 44,000, the node INR with base 44,000",
              st == 200 and tv.get("baseCurrency") == "AED" and abs(float(tv.get("totalSanctionedBase") or 0) - 44_000) < 0.01
              and node.get("currency") == "INR" and abs(float(node.get("baseAmount") or 0) - 44_000) < 0.01,
              f"{st} {tv.get('baseCurrency')} {tv.get('totalSanctionedBase')} {node}")
        # Round 2 (b-corr-1): under a non-shipped base a blank currency is refused with its own sentence (nothing
        # written), and a padded one is trimmed (' INR' converts at INR's 0.044, never refused as unrated).
        u_before = db_rows(d, "utilisations")
        st, u = call(b.base, "POST", "/api/limits/utilise",
                     {"cif": f"DD-ROOT-{SFX}", "actions": [{"lineId": r.get("reference"), "action": "UTILISE",
                                                             "amount": 100, "currency": ""}]},
                     actor="product.processor")
        check("a UTILISE with a blank currency on the AED store is 409 FX_CURRENCY_NOT_STATED, naming base AED",
              st == 409 and "FX_CURRENCY_NOT_STATED" in json.dumps(u) and "AED" in json.dumps(u),
              f"{st} {str(u)[:300]}")
        check("the refused UTILISE wrote no utilisation row", canon(db_rows(d, "utilisations")) == canon(u_before))
        st, v = call(b.base, "POST", f"/api/limits/validate?cif=DD-ROOT-{SFX}&line={r.get('reference')}"
                     f"&amount=500000&currency={urllib.parse.quote(' INR')}", actor="product.processor")
        avail = next((c for c in (v or {}).get("checks") or [] if c.get("name") == "line_available"), {}) \
            if isinstance(v, dict) else {}
        check("a validation with the padded currency ' INR' converts at 0.044 (500,000 INR needs 22,000 base)",
              st == 200 and "need 22000" in str(avail.get("detail")), f"{st} {str(v)[:300]}")
        # Round 3: under a non-shipped base the padded currency is STORED as the FX table keys it ('INR'), never as
        # sent (' INR'), read back through the ledger read (GET /api/limits/{cif}/ledger).
        pad_txn = f"DD-PAD-{SFX}"
        st, u = call(b.base, "POST", "/api/limits/utilise",
                     {"cif": f"DD-ROOT-{SFX}", "actions": [{"lineId": r.get("reference"), "action": "UTILISE",
                                                             "amount": 100, "currency": " INR",
                                                             "transactionRef": pad_txn}]},
                     actor="product.processor")
        res = (((u or {}).get("results") or [{}])[0] or {}) if isinstance(u, dict) else {}
        check("a UTILISE of 100 with the padded currency ' INR' on the AED store is confirmed",
              st == 200 and res.get("success") is True, f"{st} {str(u)[:300]}")
        st, led = call(b.base, "GET", f"/api/limits/DD-ROOT-{SFX}/ledger", actor=None)
        row = next((x for x in led if isinstance(x, dict) and x.get("transactionRef") == pad_txn), {}) \
            if isinstance(led, list) else {}
        check("the ledger states that UTILISE's currency as 'INR' (stored normalised), base 4.4 (100 x 0.044)",
              st == 200 and row.get("currency") == "INR" and row.get("status") == "CONFIRMED"
              and abs(float(row.get("baseAmount") or 0) - 4.4) < 0.01, f"{st} {row or str(led)[:300]}")
        # Round 2 (b-gov-1): a boot with a SET key stamps ONE DEPLOYMENT_DEFAULTS_BOUND naming exactly that key.
        st, total, events = bound_events(b.base)
        check(f"the AED boot stamped one {BOUND} naming only helix.deployment.base-currency=AED",
              st == 200 and total == 1 and bound_ok(events, {"helix.deployment.base-currency": "AED"}),
              f"{st} {total} {str(events)[:300]}")
        b.stop()

        before = {t: db_rows(d, t) for t in ("fx_rates", "fx_store_base", "limit_nodes")}
        u = Bare(LIMIT_JAR, d, {}, label="unset")
        nonzero, has_code, log = refused(u, "FX_BASE_MISMATCH")
        check("restarted unset over the AED store: refuses to boot", nonzero, log[-400:])
        check("the refusal is FX_BASE_MISMATCH naming both bases", has_code and "AED" in log and "INR" in log,
              log[-800:])
        u.stop()
        after = {t: db_rows(d, t) for t in ("fx_rates", "fx_store_base", "limit_nodes")}
        check("the refused boot changed no row (fx_rates, fx_store_base, limit_nodes byte-identical)",
              canon(before) == canon(after))

        b2 = Bare(LIMIT_JAR, d, aed, label="aed2")
        check("restarted with AED: boots healthy", b2.wait_up(), b2.log()[-600:])
        st, total, events = bound_events(b2.base)
        check(f"each boot stamps its own {BOUND}: two after the AED restart, the refused unset boot none",
              st == 200 and total == 2 and bound_ok(events, {"helix.deployment.base-currency": "AED"}),
              f"{st} {total} {str(events)[:300]}")
        b2.stop()
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- E. rows present

def section_e():
    print("\n== E. Rows present: the backfill, and a store whose record is missing or doubled ==", flush=True)
    d = tempfile.mkdtemp(prefix="helix-dd-rows-")
    try:
        b = Bare(LIMIT_JAR, d, {}, label="seed")
        check("an unset store boots and seeds", b.wait_up() and wait_fx_seeded(b) is not None, b.log()[-600:])
        b.stop()
        seed_rates = db_rows(d, "fx_rates")
        # Make this a pre-V2.410 store holding rows: no fx_store_base, no 2.410 history row.
        db_exec(d, "DROP TABLE fx_store_base", "DELETE FROM flyway_schema_history WHERE version = '2.410'")
        b = Bare(LIMIT_JAR, d, {}, label="backfill")
        check("an unset boot over the pre-V2.410 store comes up", b.wait_up(), b.log()[-600:])
        b.stop()
        cols, rec = db_rows(d, "fx_store_base")
        check("the migration backfilled INR / PRE_EXISTING with no time, singleton 1",
              cols == ["id", "base_currency", "base_source", "recorded_at", "singleton"]
              and len(rec) == 1 and rec[0][1] == "INR" and rec[0][2] == "PRE_EXISTING" and rec[0][3] is None
              and rec[0][4] == 1, f"{cols} {rec}")
        check("the six seeded rates are byte-identical", canon(db_rows(d, "fx_rates")) == canon(seed_rates))
        a = Bare(LIMIT_JAR, d, {"HELIX_DEPLOYMENT_BASE_CURRENCY": "AED"}, label="aed-over-inr")
        nonzero, has_code, log = refused(a, "FX_BASE_MISMATCH")
        check("an AED boot over the backfilled INR store refuses FX_BASE_MISMATCH", nonzero and has_code, log[-600:])
        a.stop()
        db_exec(d, "DELETE FROM fx_store_base")
        u = Bare(LIMIT_JAR, d, {}, label="unrecorded")
        nonzero, has_code, log = refused(u, "FX_BASE_UNRECORDED")
        check("rows present and no record: refuses FX_BASE_UNRECORDED", nonzero and has_code, log[-600:])
        u.stop()
        db_exec(d, "INSERT INTO fx_store_base (base_currency, base_source, recorded_at) VALUES ('INR', 'PRE_EXISTING', NULL)")
        # Round 2 (b-conc-1): a second row is refused by the database itself (singleton = 1 under a unique index) ...
        try:
            db_exec(d, "INSERT INTO fx_store_base (base_currency, base_source, recorded_at) VALUES ('AED', 'FIRST_BOOT', NULL)")
            second_refused = False
        except sqlite3.IntegrityError:
            second_refused = True
        check("a second fx_store_base row is refused by the unique index uq_fx_store_base_singleton", second_refused,
              str(db_rows(d, "fx_store_base")))
        # ... so the guard's own refusal is reached only through a row written AROUND the index (singleton = 2).
        db_exec(d, "INSERT INTO fx_store_base (base_currency, base_source, recorded_at, singleton) "
                   "VALUES ('AED', 'FIRST_BOOT', NULL, 2)")
        before = db_rows(d, "fx_store_base")
        m = Bare(LIMIT_JAR, d, {}, label="ambiguous")
        nonzero, has_code, log = refused(m, "FX_BASE_RECORD_AMBIGUOUS")
        check("two records (one written around the index): the guard still refuses FX_BASE_RECORD_AMBIGUOUS",
              nonzero and has_code, log[-600:])
        m.stop()
        check("the ambiguous refusal wrote nothing", canon(db_rows(d, "fx_store_base")) == canon(before))
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- stubs for section F

class Recorder:
    """A tiny HTTP server: records every request path + query and answers with `answer(path, query)`."""

    def __init__(self, answer):
        self.requests = []
        rec = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                rec.requests.append((u.path, urllib.parse.parse_qs(u.query)))
                body = json.dumps(answer(u.path, urllib.parse.parse_qs(u.query))).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.port = H.free_port()
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()


def crm_answer(path, q):
    crm = (q.get("crmId") or ["X"])[0]
    return {"crmId": crm, "accountName": f"Borrower {crm}", "relationshipManager": "rm.stub", "segment": "CORPORATE",
            "relationshipValue": 1_000_000, "primaryContactName": "Contact", "primaryContactEmail": "c@example.com",
            "productsHeld": ["TERM_LOAN"], "lifecycleStage": "PROSPECT", "legalName": f"Stub Borrower {crm} Ltd",
            "borrowerType": "COMPANY", "jurisdiction": None, "country": "AE", "registrationNo": f"STUB{crm}",
            "pan": None, "gstin": None, "lei": None, "cin": None}


# ---------------------------------------------------------------- F. private stack, keys set

PRIVATE = {"HELIX_DEPLOYMENT_JURISDICTION": "AE-CBUAE", "HELIX_DEPLOYMENT_BASE_CURRENCY": "AED",
           "HELIX_DEPLOYMENT_CURRENCY_BY_JURISDICTION": "IN=INR,AE=AED,BH=BHD",
           "HELIX_DEPLOYMENT_CAPITAL_DUE_DILIGENCE_JURISDICTIONS": "AE-CBUAE"}


def section_f():
    print("\n== F. Private stack with every key set (AE-CBUAE, AED, BH=BHD, dd AE-CBUAE) ==", flush=True)
    crm = Recorder(crm_answer)
    port_stub = Recorder(lambda p, q: {})
    services = ["counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limit", "workflow"]
    per_env = {s: dict(PRIVATE) for s in ["config"] + services}
    per_env["counterparty"]["HELIX_CRM_FETCH_BASE_URL"] = crm.url
    per_env["copilot"]["PORTFOLIO_SERVICE_URL"] = port_stub.url
    stack = H.Stack(services, {}, "deploy-defaults", per_service_env=per_env)
    try:
        stack.start()
        u = stack.url
        # -- every service states the set values
        for s in ["config"] + services:
            st, d = call(u(s), "GET", "/api/platform/deployment-defaults", actor=None)
            vals = {v["key"]: v for v in (d or {}).get("values", [])} if isinstance(d, dict) else {}
            check(f"private {s}: jurisdiction AE-CBUAE (SET), base AED (SET)",
                  vals.get("helix.deployment.jurisdiction", {}).get("value") == "AE-CBUAE"
                  and vals.get("helix.deployment.jurisdiction", {}).get("source") == "SET"
                  and vals.get("helix.deployment.base-currency", {}).get("value") == "AED",
                  f"{st} {str(d)[:300]}")
        # -- round 2 (b-gov-1): each service's boot put its SET keys on its own trail, once
        want_bound = {ENV_KEY[k]: v for k, v in PRIVATE.items()}
        for s in ["config"] + services:
            st, total, events = bound_events(u(s))
            check(f"private {s}: one {BOUND} at boot naming exactly the four SET keys with their values",
                  st == 200 and total == 1 and bound_ok(events, want_bound), f"{st} {total} {str(events)[:300]}")
        st, fb = call(u("limit"), "GET", "/api/limits/eod/fx/base", actor=None)
        check("private limit: store recorded AED / FIRST_BOOT", fb.get("recordedBase") == "AED"
              and fb.get("source") == "FIRST_BOOT", str(fb))
        # -- no-parameter reads equal the explicit AE-CBUAE form; explicit IN-RBI still answers IN-RBI
        reads = [("DOA ladder", "decision", "GET", "/api/decisions/doa/ladder", None),
                 ("concentration", "portfolio", "GET", "/api/portfolio/concentration", None),
                 ("multi-dimensional concentration", "portfolio", "GET", "/api/portfolio/concentration/multi", None),
                 ("concentration stress", "portfolio", "POST", "/api/portfolio/concentration/stress",
                  {"shockedSector": "MANUFACTURING", "pdMultiplier": 2.0, "capitalBufferPct": 0.1}),
                 ("company-intel industry view", "decision", "GET", "/api/company-intel/industry/MANUFACTURING", None)]
        for label, s, method, path, body in reads:
            st1, a = call(u(s), method, path, body, actor="cro")
            st2, b = call(u(s), method, path + "?jurisdiction=AE-CBUAE", body, actor="cro")
            st3, c = call(u(s), method, path + "?jurisdiction=IN-RBI", body, actor="cro")
            check(f"private {label}: the no-parameter read answers AE-CBUAE",
                  st1 == 200 and isinstance(a, dict) and a.get("jurisdiction") == "AE-CBUAE", f"{st1} {str(a)[:200]}")
            check(f"private {label}: equals its explicit AE-CBUAE form",
                  st2 == 200 and canon(strip_time(a)) == canon(strip_time(b)), f"{st2}")
            check(f"private {label}: an explicit IN-RBI still answers IN-RBI",
                  st3 == 200 and isinstance(c, dict) and c.get("jurisdiction") == "IN-RBI", f"{st3} {str(c)[:200]}")
            if label == "DOA ladder":
                check("private DOA ladder: the AE-CBUAE tiers differ from IN-RBI's (the comparison is not vacuous)",
                      canon(a.get("tiers")) != canon(c.get("tiers")))
        # -- presentation currency
        for jur, country, over, want in [("BH-CBB", "BH", {}, "BHD"), ("BH-CBB", "BH", {"presentationCurrency": "usd"}, "USD"),
                                         ("AE-CBUAE", "AE", {}, "AED"), ("IN-RBI", "IN", {}, "INR")]:
            st, cp = call(u("counterparty"), "POST", "/api/counterparties",
                          cp_body(f"DD Priv {jur} {len(over)} {SFX} Ltd", jur, country, **over), actor="rm.user")
            check(f"private {jur} counterparty {'with explicit ' + over['presentationCurrency'] if over else 'with none'}"
                  f" gets {want}", st == 200 and cp.get("presentationCurrency") == want, f"{st} {str(cp)[:200]}")
        # -- CRM pull with no jurisdiction lands the deployment's
        st, pr = call(u("counterparty"), "POST", "/api/initiation/ingest/crm/pull-borrower", {"crmId": f"DD{SFX}"},
                      actor="rm.alice")
        check("CRM pull reached the stub", any(p.endswith("/crm/borrower") for p, _ in crm.requests), str(crm.requests))
        st2, got = call(u("counterparty"), "GET", f"/api/counterparties/{(pr or {}).get('counterpartyId')}")
        check("a CRM borrower stated with no jurisdiction lands AE-CBUAE", st == 200 and st2 == 200
              and got.get("jurisdiction") == "AE-CBUAE", f"{st} {str(pr)[:200]} {str(got)[:200]}")
        # -- a rated two-facility deal per jurisdiction, in AED (the one rate in force)
        def pcall(method, path, body=None, actor="analyst.user"):
            svc, rest = path.split("/", 2)[1], "/" + path.split("/", 2)[2]
            return call(u(svc), method, rest, body, actor=actor)

        deals = {}
        for jur, country in (("AE-CBUAE", "AE"), ("IN-RBI", "IN")):
            deals[jur], _ = new_deal(pcall, jur, country, "AED", f"priv-{jur}", second_facility=True)
        # -- noting: a DOA-routed type, maker != checker, routed on 30m (IN tier 1, AE tier 2)
        st, rec = call(u("config"), "POST", "/api/masters/NOTING_TYPE",
                       {"recordKey": "DD_DOA_PAPER", "payload": {"routing": "DOA", "cadRequired": False,
                                                                 "fields": ["product"]}}, actor="master.maker")
        rec = must(st, rec, "submit NOTING_TYPE")
        st, _ = call(u("config"), "POST", f"/api/masters/records/{rec['id']}/approve", actor="master.checker")
        must(st, _, "approve NOTING_TYPE")
        routed = {}
        for label, payload in (("none", {}), ("AE-CBUAE", {"jurisdiction": "AE-CBUAE"}), ("IN-RBI", {"jurisdiction": "IN-RBI"})):
            body = {"notingType": "DD_DOA_PAPER", "subjectRef": deals["AE-CBUAE"], "title": f"DD routing {label}",
                    "payload": dict({"amount": 30_000_000, "grade": "BBB", "product": "x"}, **payload)}
            st, n = call(u("decision"), "POST", "/api/notings", body, actor="rm.user")
            n = must(st, n, f"create noting {label}")
            st, s = call(u("decision"), "POST", f"/api/notings/{n['notingRef']}/submit", actor="rm.user")
            s = must(st, s, f"submit noting {label}")
            routed[label] = (s.get("routing"), s.get("approverRole"))
        check("a DOA noting with no jurisdiction routes as explicit AE-CBUAE", routed["none"] == routed["AE-CBUAE"]
              and routed["none"][0] == "DOA", str(routed))
        check("... which differs from explicit IN-RBI on the same 30m (IN tier 1, AE tier 2)",
              routed["none"] != routed["IN-RBI"], str(routed))
        # -- the dd rule follows the jurisdiction
        caps = {}
        for jur, ref in deals.items():
            st, cap = call(u("risk"), "POST", f"/api/risk/{ref}/capital", actor="credit.ops")
            cap = must(st, cap, f"capital {jur}")
            t = cap.get("trace") or {}
            check(f"rated deal {jur}: dueDiligenceRequired {jur == 'AE-CBUAE'}",
                  t.get("dueDiligenceRequired") is (jur == "AE-CBUAE"), str(t.get("dueDiligenceRequired")))
            check(f"rated deal {jur}: uplift 0 (a confirmed spread is due diligence done)",
                  t.get("dueDiligenceUplift") == 0, str(t.get("dueDiligenceUplift")))
            st, an = call(u("origination"), "GET", f"/api/applications/{ref}/analysis")
            an = must(st, an, f"analysis {jur}")
            cell = next(c for c in an["periods"][0]["lines"] if c["taxonomyKey"] == "COGS")
            st, ov = call(u("origination"), "PATCH", f"/api/applications/spread/cells/{cell['id']}/override",
                          {"value": cell["value"] * 1.01, "reason": "Audited restatement"}, actor="analyst.user")
            must(st, ov, f"override {jur}")
            st, cap2 = call(u("risk"), "POST", f"/api/risk/{ref}/capital", actor="credit.ops")
            cap2 = must(st, cap2, f"capital after override {jur}")
            t2 = cap2.get("trace") or {}
            check(f"after the override (spread unconfirmed) {jur}: uplift {'applied' if jur == 'AE-CBUAE' else 'not applied'}",
                  ((t2.get("dueDiligenceUplift") or 0) > 0) is (jur == "AE-CBUAE")
                  and t2.get("method") == "PER_FACILITY_AGGREGATE", f"{t2.get('dueDiligenceUplift')} {t2.get('method')}")
            check(f"capital {jur}: no pack states the rule, so the trace names DEPLOYMENT_DEFAULT with the set list AE-CBUAE",
                  t2.get("dueDiligenceRuleSource") == "DEPLOYMENT_DEFAULT" and t2.get("dueDiligenceRuleValue") == "AE-CBUAE",
                  f"{t2.get('dueDiligenceRuleSource')} {t2.get('dueDiligenceRuleValue')}")
            st, pr2 = call(u("risk"), "POST", f"/api/risk/{ref}/pricing", actor="rm.user")
            pr2 = must(st, pr2, f"pricing {jur}")
            prwa = sorted(round(x.get("rwa", -1), 2) for x in ((pr2.get("detail") or {}).get("perFacility") or []))
            crwa = sorted(round(x.get("rwa", -2), 2) for x in (t2.get("perFacility") or []))
            check(f"pricing {jur}: detail.perFacility[*].rwa equals the capital trace's", prwa and prwa == crwa,
                  f"{prwa} vs {crwa}")
            caps[jur] = t2
        for jur, uplift in (("AE-CBUAE", True), ("IN-RBI", False)):
            t = raroc_trace(u("risk"), "", jur, "AED", False)
            check(f"private RAROC case {jur}, dueDiligenceDone false: uplift {'applied' if uplift else '0'}",
                  ((t.get("dueDiligenceUplift") or 0) > 0) is uplift and t.get("dueDiligenceRequired") is uplift,
                  f"{t.get('dueDiligenceRequired')} {t.get('dueDiligenceUplift')}")
        # -- copilot asks portfolio for the deployment's jurisdiction
        for q in ("Give me a portfolio overview", "Show the concentration HHI"):
            call(u("copilot"), "POST", "/api/copilot/ask", {"question": q}, actor="cro")
        conc = [(p, qs) for p, qs in port_stub.requests if p.startswith("/api/portfolio/concentration")]
        single = [qs for p, qs in conc if p == "/api/portfolio/concentration"]
        multi = [qs for p, qs in conc if p == "/api/portfolio/concentration/multi"]
        check("copilot's portfolio answer asked for concentration?jurisdiction=AE-CBUAE",
              single and all(qs.get("jurisdiction") == ["AE-CBUAE"] for qs in single), str(conc))
        check("copilot's concentration answer asked for concentration/multi?jurisdiction=AE-CBUAE",
              multi and all(qs.get("jurisdiction") == ["AE-CBUAE"] for qs in multi), str(conc))
        section_f_pack(stack, deals)
    finally:
        stack.stop()
        crm.stop()
        port_stub.stop()


def section_f_pack(stack, deals):
    """Round 2 (b-gov-1): the regime decides. A CAPITAL_SA pack's optional due_diligence_required is refused at draft
    (400) and sign-off (409) unless it is a boolean; once a dual-signed pack in force states it, risk reads it (PACK) over
    the deployment list, both ways: IN-RBI (not in the private list AE-CBUAE) required by its pack, AE-CBUAE (in the
    list) not required by its pack."""
    print("\n-- F (round 2). The CAPITAL_SA pack states due_diligence_required: the pack decides --", flush=True)
    u = stack.url
    today = datetime.date.today().isoformat()

    def active_cap(jur):
        st, p = call(u("config"), "GET", f"/api/rulepacks?jurisdiction={jur}&type=CAPITAL_SA", actor=None)
        return p if st == 200 and isinstance(p, dict) else {}

    def history_ids(jur):
        st, h = call(u("config"), "GET", f"/api/rulepacks/history?jurisdiction={jur}&type=CAPITAL_SA", actor=None)
        return sorted(p.get("id") for p in h) if st == 200 and isinstance(h, list) else None

    def draft_cap(jur, value, label):
        base = active_cap(jur)
        payload = json.loads(json.dumps(base.get("payload") or {}))
        payload["due_diligence_required"] = value
        st, b = call(u("config"), "POST", "/api/rulepacks",
                     {"jurisdiction": jur, "type": "CAPITAL_SA", "code": base.get("code"), "payload": payload,
                      "effectiveFrom": today, "rationale": f"e2e_deployment_defaults: {label}"}, actor="config.admin")
        return base, st, b

    def sign_cap(pack):
        st, b = call(u("config"), "POST", f"/api/rulepacks/{pack['id']}/signoff?control=policy", actor="policy.betty")
        if st != 200:
            return st, b
        return call(u("config"), "POST", f"/api/rulepacks/{pack['id']}/signoff?control=model-risk",
                    actor="modelrisk.carol")

    def capital_trace(ref):
        st, cap = call(u("risk"), "POST", f"/api/risk/{ref}/capital", actor="credit.ops")
        return st, (cap.get("trace") or {}) if isinstance(cap, dict) else {}

    ids = history_ids("IN-RBI")
    base, st, b = draft_cap("IN-RBI", "yes", "a non-boolean due_diligence_required")
    check("a CAPITAL_SA draft whose due_diligence_required is 'yes' is 400, naming the key; nothing drafted",
          st == 400 and "due_diligence_required" in json.dumps(b) and history_ids("IN-RBI") == ids,
          f"{st} {str(b)[:300]}")
    base, st, probe = draft_cap("IN-RBI", True, "sign-off probe")
    probe = must(st, probe, "CAPITAL_SA sign-off probe draft")
    bad = json.loads(json.dumps(probe.get("payload") or {}))
    bad["due_diligence_required"] = "yes"
    with sqlite3.connect(os.path.join(stack.data_dir, "config.db"), timeout=30) as db:
        # Test-only: a stored draft the draft gate would never have let in, to prove the sign-off re-runs the check.
        db.execute("UPDATE rule_packs SET payload = ? WHERE id = ?", (json.dumps(bad), probe["id"]))
    st, b = sign_cap(probe)
    check("a draft whose stored due_diligence_required was made 'yes' is refused at sign-off (409), nothing activated",
          st == 409 and "due_diligence_required" in json.dumps(b) and active_cap("IN-RBI").get("id") == base.get("id"),
          f"{st} {str(b)[:300]}")

    for jur, value in (("IN-RBI", True), ("AE-CBUAE", False)):
        base, st, d = draft_cap(jur, value, f"the regime states due diligence {'required' if value else 'not required'}")
        d = must(st, d, f"CAPITAL_SA {jur} draft")
        st, b = sign_cap(d)
        check(f"CAPITAL_SA {jur} stating due_diligence_required {value} activates on the dual sign-off",
              st == 200 and isinstance(b, dict) and b.get("active") and active_cap(jur).get("id") == d.get("id"),
              f"{st} {str(b)[:300]}")
        st, t = capital_trace(deals[jur])
        check(f"capital {jur} (spread unconfirmed): the pack decides — source PACK, value {value}, required {value}"
              f" (the private deployment list says {jur == 'AE-CBUAE'})",
              st == 200 and t.get("dueDiligenceRuleSource") == "PACK" and t.get("dueDiligenceRuleValue") is value
              and t.get("dueDiligenceRequired") is value,
              f"{st} {t.get('dueDiligenceRuleSource')} {t.get('dueDiligenceRuleValue')} {t.get('dueDiligenceRequired')}")
        check(f"capital {jur}: uplift {'applied' if value else '0'} under the pack's rule",
              ((t.get("dueDiligenceUplift") or 0) > 0) is value, str(t.get("dueDiligenceUplift")))
        rt = raroc_trace(u("risk"), "", jur, "AED", False)
        check(f"private RAROC case {jur} under the pack: capitalTrace source PACK, required {value}, uplift"
              f" {'applied' if value else '0'}",
              rt.get("dueDiligenceRuleSource") == "PACK" and rt.get("dueDiligenceRuleValue") is value
              and rt.get("dueDiligenceRequired") is value and ((rt.get("dueDiligenceUplift") or 0) > 0) is value,
              f"{rt.get('dueDiligenceRuleSource')} {rt.get('dueDiligenceRequired')} {rt.get('dueDiligenceUplift')}")


# ---------------------------------------------------------------- G. byte-identical

def shared_snapshot(ref):
    out = {}
    for label, path in (("rating", f"/risk/api/risk/{ref}"),
                        ("application", f"/origination/api/applications/{ref}"),
                        ("routing preview", f"/decision/api/decisions/{ref}/exposure-norms"),
                        ("exposures", "/portfolio/api/portfolio/exposures"),
                        ("summary", "/portfolio/api/portfolio/summary"),
                        ("fx", "/limits/api/limits/eod/fx"),
                        ("doa ladder", "/decision/api/decisions/doa/ladder")):
        st, b = gw("GET", path)
        out[label] = (st, strip_time(b))
    return out


def main():
    for jar in (LIMIT_JAR, COPILOT_JAR):
        if not os.path.exists(jar):
            print(f"FATAL: {jar} is missing (mvn -DskipTests clean package)")
            return 1
    st, _ = call(CONFIG, "GET", "/actuator/health", actor=None, timeout=5)
    if st != 200:
        print(f"FATAL: config-service at {CONFIG} is not up; start the shared stack first")
        return 1
    t0 = time.time()
    section_a()
    print("\n== G0. The shared stack's probe deal, before the private runs ==", flush=True)
    ref, _ = new_deal(lambda m, p, body, actor: gw(m, p, body, actor=actor), "IN-RBI", "IN", "INR", "shared")
    st, cap = gw("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    must(st, cap, "shared capital")
    t0c = cap.get("trace") or {}
    check("the shared probe deal's capital trace names the rule's source DEPLOYMENT_DEFAULT (IN-RBI), required true",
          t0c.get("dueDiligenceRuleSource") == "DEPLOYMENT_DEFAULT" and t0c.get("dueDiligenceRuleValue") == "IN-RBI"
          and t0c.get("dueDiligenceRequired") is True,
          f"{t0c.get('dueDiligenceRuleSource')} {t0c.get('dueDiligenceRuleValue')} {t0c.get('dueDiligenceRequired')}")
    st, pr = gw("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
    must(st, pr, "shared pricing")
    before = shared_snapshot(ref)
    check("the probe deal's reads answer (rating with capital and pricing, status, routing preview, book, FX)",
          all(v[0] == 200 for v in before.values()) and before["rating"][1].get("capital") is not None
          and before["rating"][1].get("pricing") is not None,
          str({k: v[0] for k, v in before.items()}))
    only = set(filter(None, os.environ.get("HELIX_DD_SECTIONS", "").upper().split(",")))  # a developer's narrowing
    for name, fn in (("B", section_b), ("C", section_c), ("D", section_d), ("E", section_e), ("F", section_f)):
        if not only or name in only:
            fn()
    print("\n== G. The private runs left the shared stack untouched (the unset deployment's byte-identity with the cut is the full regression) ==", flush=True)
    after = shared_snapshot(ref)
    for k in before:
        check(f"shared {k}: byte-identical", canon(before[k]) == canon(after[k]),
              f"{canon(before[k])[:200]} vs {canon(after[k])[:200]}")
    print(f"\n== Deployment defaults e2e: {R.passed} passed, {R.failed} failed ({time.time() - t0:.0f}s) ==")
    return 0 if R.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
