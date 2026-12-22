#!/usr/bin/env python3
"""
Air-gapped deployment self-check (G2, docs/DEPLOYMENT-AIR-GAPPED.md). Reports, check by check, whether a deployment's
configuration lets anything leave the bank's network:

  EGRESS_*        every boot egress allow-list (LLM / OCR / SCAN / DATA) names only loopback or a declared internal host
  LLM_BASE_URL    the model is `none`, or an OpenAI-compatible server on an internal host that IS on the LLM allow-list
                  (a provider with no base-url would use the vendor's public endpoint)
  OCR / SCAN      an `http` OCR or malware-scan provider points at an internal host on its channel's list
  CONNECTORS      every source-system connector base-url (CRM, bureau, registry, market data, rating agency, inbound
                  mail, S3, identity provider) is empty or internal; notifications stay in the outbox / an internal relay
  MODULE_*        the built-in modules' outbound fetchers are off: AI CAM (model mock or internal, no SerpAPI, no
                  connector URL or proxy out), FinExtract (stub / internal model, no Azure OCR, no hosted document engine),
                  Auto-scoring (no direct vendor LLM, no web research)
  TELEMETRY       no telemetry exporter is configured (OTEL / Micrometer registry / Zipkin / Sentry / Langfuse env) and
                  none is built in (reactor POMs, the frontend's dependencies, actuator exposure health,info only)
  LIVE_*          (with --stack) every running service's effective LLM lane and egress list, and the governed
                  LLM_EGRESS_ALLOWLIST / EXTERNAL_DATA_PROVIDER records, name no outside host

Usage:
  python3 scripts/airgap_check.py                         # this environment's variables + the repo's shipped config
  python3 scripts/airgap_check.py --env-file deploy.env   # ONLY the variables in that file (KEY=VALUE lines)
  python3 scripts/airgap_check.py --internal-hosts llm.bank.internal,ocr.bank.internal
  python3 scripts/airgap_check.py --stack http://helix-gateway:8080     # also read the running stack
  python3 scripts/airgap_check.py --json

Exit 0 when no check FAILs (WARN and NOTE do not fail), 1 otherwise. Reads only; changes nothing.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOOPBACK = {"localhost", "127.0.0.1", "::1", "[::1]", "0:0:0:0:0:0:0:1"}
LOOPBACK_DEFAULT = "localhost,127.0.0.1,::1"
SERVICES = ["config", "counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limit", "workflow"]

CONNECTOR_VARS = [
    ("HELIX_CRM_BASE_URL", "CRM write-back"), ("HELIX_CRM_FETCH_BASE_URL", "CRM obligor fetch"),
    ("HELIX_BUREAU_BASE_URL", "credit bureau"), ("HELIX_COLLATERAL_REGISTRY_BASE_URL", "collateral / charge registry"),
    ("HELIX_MARKET_DATA_BASE_URL", "collateral market data"), ("HELIX_RATING_AGENCY_BASE_URL", "rating agency"),
    ("HELIX_INBOUND_MAIL_BASE_URL", "inbound mail"), ("HELIX_DMS_S3_ENDPOINT", "S3 document store"),
    ("HELIX_SECURITY_ISSUER_URI", "identity provider (OIDC issuer)"), ("HELIX_SECURITY_LDAP_URL", "directory (LDAP)"),
    ("HELIX_NOTIFY_SMS_GATEWAY_URL", "SMS gateway"), ("SPRING_MAIL_HOST", "SMTP relay"),
]
TELEMETRY_VARS = ["OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
                  "MANAGEMENT_OTLP_TRACING_ENDPOINT", "MANAGEMENT_OTLP_METRICS_EXPORT_URL", "MANAGEMENT_ZIPKIN_TRACING_ENDPOINT",
                  "SENTRY_DSN", "CAM_SENTRY_DSN", "LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "OPIK_URL_OVERRIDE",
                  "POSTHOG_HOST", "DD_AGENT_HOST", "NEW_RELIC_LICENSE_KEY"]
# micrometer-registry-prometheus is PULL-only (Theme L: scraped on an internal, loopback-bound, opt-in listener; it
# sends nothing), so it is not an exporter. Every other registry is, and so is a Prometheus push gateway.
TELEMETRY_DEPS = re.compile(r"(opentelemetry|micrometer-registry-(?!prometheus</)[a-z0-9-]+|micrometer-tracing-bridge|"
                            r"pushgateway|zipkin|sentry|newrelic|datadog|elastic-apm|honeycomb|langfuse|posthog)", re.I)
FRONTEND_ANALYTICS = re.compile(r"(@sentry/|posthog|mixpanel|segment|amplitude|datadog|newrelic|"
                                r"google-analytics|gtag|@vercel/analytics|hotjar|logrocket)", re.I)


# ---------------------------------------------------------------- helpers

class Report:
    def __init__(self):
        self.rows = []

    def add(self, cid, status, title, detail=""):
        self.rows.append({"check": cid, "status": status, "title": title, "detail": detail})

    def failed(self):
        return [r for r in self.rows if r["status"] == "FAIL"]


def host_of(url):
    if not url:
        return None
    u = url.strip()
    if "://" not in u:
        u = "http://" + u
    try:
        h = urllib.parse.urlsplit(u).hostname
    except ValueError:
        return None
    return h.lower() if h else None


def hosts(csv):
    return [h.strip().lower() for h in (csv or "").split(",") if h.strip()]


def is_loopback(h):
    return h in LOOPBACK or h.startswith("127.")


def load_env(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def toml_section(path, section):
    """A minimal TOML reader for `key = "value"` lines of one [section] (enough for FinExtract's config.toml)."""
    out = {}
    if not os.path.exists(path):
        return out
    cur = None
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.split("#", 1)[0].strip() if not line.strip().startswith("#") else ""
            if not s:
                continue
            m = re.match(r"^\[([^\]]+)\]$", s)
            if m:
                cur = m.group(1).strip()
                continue
            if cur == section and "=" in s:
                k, v = s.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


# ---------------------------------------------------------------- the checks

def check_egress(env, internal, rep):
    for var, chan in (("HELIX_LLM_EGRESS_ALLOWED_HOSTS", "LLM"), ("HELIX_OCR_EGRESS_ALLOWED_HOSTS", "OCR"),
                      ("HELIX_SCAN_EGRESS_ALLOWED_HOSTS", "SCAN"), ("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA")):
        listed = hosts(env.get(var, LOOPBACK_DEFAULT))
        outside = [h for h in listed if not is_loopback(h) and h not in internal]
        if outside:
            rep.add(f"EGRESS_{chan}", "FAIL", f"the {chan} egress allow-list names a host outside the bank",
                    f"{var}: {', '.join(outside)} (declare internal hosts with --internal-hosts)")
        else:
            extra = [h for h in listed if not is_loopback(h)]
            rep.add(f"EGRESS_{chan}", "PASS", f"the {chan} egress allow-list is loopback" + (" + internal hosts" if extra else " only"),
                    ", ".join(listed))
    return {chan: set(hosts(env.get(var, LOOPBACK_DEFAULT))) for var, chan in
            (("HELIX_LLM_EGRESS_ALLOWED_HOSTS", "LLM"), ("HELIX_OCR_EGRESS_ALLOWED_HOSTS", "OCR"),
             ("HELIX_SCAN_EGRESS_ALLOWED_HOSTS", "SCAN"), ("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA"))}


def check_llm(env, internal, lists, rep):
    provider = (env.get("HELIX_LLM_PROVIDER") or "none").strip().lower()
    base = env.get("HELIX_LLM_BASE_URL") or ""
    if provider == "none":
        rep.add("LLM_BASE_URL", "PASS", "no model is configured (provider none): every AI capability is on its "
                "deterministic path", "HELIX_LLM_PROVIDER=none")
        return
    if provider == "recorded":
        rep.add("LLM_BASE_URL", "WARN", "provider recorded is a TEST-ONLY cassette replay (no network call)", "")
        return
    h = host_of(base)
    if not h:
        rep.add("LLM_BASE_URL", "FAIL", f"provider {provider} has no base-url: the client would use the vendor's "
                "public endpoint", "set HELIX_LLM_BASE_URL to the local OpenAI-compatible server")
        return
    on_list = h in lists.get("LLM", set())
    inside = is_loopback(h) or h in internal
    if on_list and inside:
        rep.add("LLM_BASE_URL", "PASS", f"the model is served on {h}, inside the bank and on the LLM allow-list",
                f"provider {provider}")
    else:
        rep.add("LLM_BASE_URL", "FAIL", f"the model's host {h} is " + ("not on the LLM egress allow-list" if not on_list
                else "not a declared internal host"), f"provider {provider}")


def check_ocr_scan(env, internal, lists, rep):
    ocr = (env.get("HELIX_OCR_PROVIDER") or "none").strip().lower()
    if ocr == "http":
        h = host_of(env.get("HELIX_OCR_HTTP_URL"))
        ok = h and (is_loopback(h) or h in internal) and h in lists.get("OCR", set())
        rep.add("OCR", "PASS" if ok else "FAIL", f"the http OCR provider is {h or 'not set'}",
                "internal and on the OCR allow-list" if ok else "must be an internal host on HELIX_OCR_EGRESS_ALLOWED_HOSTS")
    else:
        rep.add("OCR", "PASS", f"OCR provider {ocr} makes no network call", "")
    scan = (env.get("HELIX_DMS_SCAN_PROVIDER") or "builtin").strip().lower()
    if scan == "http":
        h = host_of(env.get("HELIX_DMS_SCAN_HTTP_URL"))
        ok = h and (is_loopback(h) or h in internal) and h in lists.get("SCAN", set())
        rep.add("SCAN", "PASS" if ok else "FAIL", f"the http malware scanner is {h or 'not set'}",
                "internal and on the SCAN allow-list" if ok else "must be an internal host on HELIX_SCAN_EGRESS_ALLOWED_HOSTS")
    else:
        rep.add("SCAN", "PASS", f"malware scan provider {scan} makes no network call", "")


def check_connectors(env, internal, rep):
    bad, set_ = [], []
    for var, what in CONNECTOR_VARS:
        v = env.get(var)
        if not v:
            continue
        h = host_of(v)
        set_.append(f"{what}: {h}")
        if not h or not (is_loopback(h) or h in internal):
            bad.append(f"{var} ({what}) -> {h or v}")
    if bad:
        rep.add("CONNECTORS", "FAIL", "a source-system connector points outside the bank", "; ".join(bad))
    else:
        rep.add("CONNECTORS", "PASS", "every connector base-url is empty or internal", "; ".join(set_) or "none set")
    transport = (env.get("HELIX_NOTIFY_TRANSPORT") or "outbox").strip().lower()
    if transport in ("outbox", "smtp", "sms"):
        rep.add("NOTIFY", "PASS", f"notifications use the {transport} transport", "smtp / sms hosts are checked under CONNECTORS")
    else:
        rep.add("NOTIFY", "FAIL", f"notification transport {transport} sends through a cloud service", "use outbox or an internal smtp relay")
    if (env.get("HELIX_COEDIT_PROVIDER") or "noop").strip().lower() == "graph":
        rep.add("COEDIT", "FAIL", "co-editing uses Microsoft Graph (a cloud service)", "HELIX_COEDIT_PROVIDER=graph")
    else:
        rep.add("COEDIT", "PASS", "co-editing makes no cloud call", "")


def check_modules(env, internal, rep):
    # AI CAM
    problems = []
    cam = (env.get("CAM_LLM_PROVIDER") or "mock").strip().lower()
    if cam not in ("mock", "none"):
        h = host_of(env.get("CAM_GENAI_BASE_URL"))
        if not h or not (is_loopback(h) or h in internal):
            problems.append(f"CAM_LLM_PROVIDER={cam} with CAM_GENAI_BASE_URL host {h or 'unset'}")
    emb = (env.get("CAM_GENAI_EMBED_PROVIDER") or "mock").strip().lower()
    if emb not in ("mock", "none"):
        h = host_of(env.get("CAM_GENAI_EMBED_BASE_URL") or env.get("CAM_GENAI_BASE_URL"))
        if not h or not (is_loopback(h) or h in internal):
            problems.append(f"CAM_GENAI_EMBED_PROVIDER={emb} with an embedding host {h or 'unset'}")
    for kind in ("SEARCH", "NEWS"):
        if (env.get(f"CAM_CONNECTOR_{kind}_PROVIDER") or "endpoint").strip().lower() == "serpapi":
            problems.append(f"CAM_CONNECTOR_{kind}_PROVIDER=serpapi (a public web-search vendor)")
        h = host_of(env.get(f"CAM_CONNECTOR_{kind}_URL"))
        if h and not (is_loopback(h) or h in internal):
            problems.append(f"CAM_CONNECTOR_{kind}_URL -> {h}")
    if (env.get("CAM_RETRIEVAL_LOOKUP_PROVIDER") or "").strip().lower() == "serpapi" and env.get("SERPAPI_API_KEY"):
        problems.append("AI CAM public-document lookup through SerpAPI with a key set")
    if env.get("CAM_RETRIEVAL_HTTPS_PROXY"):
        problems.append("CAM_RETRIEVAL_HTTPS_PROXY gives AI CAM's public-document retrieval a route out")
    rep.add("MODULE_AICAM", "FAIL" if problems else "PASS",
            "AI CAM's outbound fetchers are " + ("ON" if problems else "off (mock model, no web search, no proxy out)"),
            "; ".join(problems))
    # FinExtract
    problems = []
    cfg = os.path.join(ROOT, "modules", "finextract", "config.toml")
    local = os.path.join(ROOT, "modules", "finextract", "config.local.toml")
    llm = toml_section(cfg, "llm")
    llm.update(toml_section(local, "llm"))
    ocr = toml_section(cfg, "ocr")
    ocr.update(toml_section(local, "ocr"))
    de = toml_section(cfg, "document_engine")
    de.update(toml_section(local, "document_engine"))
    prov = (llm.get("provider") or "stub").lower()
    if prov != "stub":
        h = host_of(llm.get("base_url"))
        if not h or not (is_loopback(h) or h in internal):
            problems.append(f"[llm] provider {prov} with base_url host {h or 'unset'}")
    if (ocr.get("engine") or "stub").lower() == "azure":
        problems.append("[ocr] engine azure (Azure AI Document Intelligence, a cloud service)")
    for k in ("kensho_submit_url", "kensho_result_url", "kensho_token_url"):
        h = host_of(de.get(k))
        if h and not (is_loopback(h) or h in internal):
            problems.append(f"[document_engine] {k} -> {h}")
    rep.add("MODULE_FINEXTRACT", "FAIL" if problems else "PASS",
            "FinExtract's outbound calls are " + ("ON" if problems else "off (stub model, offline OCR, no hosted engine)"),
            "; ".join(problems))
    # Auto-scoring
    problems = []
    if (env.get("AUTOSCORING_LLM") or "fixture").strip().lower() not in ("fixture", "none"):
        problems.append(f"AUTOSCORING_LLM={env.get('AUTOSCORING_LLM')} calls a model vendor directly")
    if (env.get("AUTOSCORING_SEARCH") or "none").strip().lower() not in ("none", "fixtures"):
        problems.append(f"AUTOSCORING_SEARCH={env.get('AUTOSCORING_SEARCH')}")
    rep.add("MODULE_AUTOSCORING", "FAIL" if problems else "PASS",
            "Auto-scoring's outbound calls are " + ("ON" if problems else "off (fixture model, no research search)"),
            "; ".join(problems))


def check_telemetry(env, rep):
    set_ = [v for v in TELEMETRY_VARS if env.get(v)]
    for v in ("OTEL_TRACES_EXPORTER", "OTEL_METRICS_EXPORTER", "OTEL_LOGS_EXPORTER"):
        if env.get(v) and env.get(v).strip().lower() != "none":
            set_.append(f"{v}={env.get(v)}")
    if (env.get("MANAGEMENT_TRACING_ENABLED") or "").strip().lower() == "true":
        set_.append("MANAGEMENT_TRACING_ENABLED=true")
    if (env.get("MANAGEMENT_PROMETHEUS_METRICS_EXPORT_PUSHGATEWAY_ENABLED") or "").strip().lower() == "true":
        set_.append("MANAGEMENT_PROMETHEUS_METRICS_EXPORT_PUSHGATEWAY_ENABLED=true")
    rep.add("TELEMETRY_ENV", "FAIL" if set_ else "PASS",
            "a telemetry exporter is configured" if set_ else "no telemetry exporter is configured", ", ".join(set_))
    poms = []
    for d in sorted(os.listdir(ROOT)):
        p = os.path.join(ROOT, d, "pom.xml")
        if os.path.isfile(p):
            poms.append(p)
    poms.append(os.path.join(ROOT, "pom.xml"))
    hits = []
    for p in poms:
        txt = open(p, encoding="utf-8").read()
        for m in TELEMETRY_DEPS.finditer(re.sub(r"<!--.*?-->", "", txt, flags=re.S)):
            hits.append(f"{os.path.relpath(p, ROOT)}: {m.group(1)}")
    rep.add("TELEMETRY_BUILD", "FAIL" if hits else "PASS",
            "a telemetry exporter is built into the reactor" if hits else "no telemetry exporter is built into the Maven reactor",
            "; ".join(sorted(set(hits))))
    pkg = os.path.join(ROOT, "frontend", "package.json")
    fe = []
    if os.path.exists(pkg):
        deps = json.load(open(pkg, encoding="utf-8"))
        for k in list((deps.get("dependencies") or {}).keys()) + list((deps.get("devDependencies") or {}).keys()):
            if FRONTEND_ANALYTICS.search(k):
                fe.append(k)
    rep.add("TELEMETRY_FRONTEND", "FAIL" if fe else "PASS",
            "the frontend ships an analytics library" if fe else "the frontend ships no analytics or error-reporting library",
            ", ".join(fe))
    exposed = []
    for s in SERVICES:
        p = os.path.join(ROOT, f"{s}-service", "src", "main", "resources", "application.yml")
        if not os.path.exists(p):
            continue
        m = re.search(r"exposure:\s*\n\s*include:\s*([^\n]+)", open(p, encoding="utf-8").read())
        inc = (m.group(1).strip() if m else "")
        if set(x.strip() for x in inc.split(",")) - {"health", "info"}:
            exposed.append(f"{s}: {inc}")
    # Theme L: the Prometheus scrape is INBOUND (a bank's Prometheus pulls it), so it is never a failure here; it is off
    # unless a port is set and loopback unless an address is named. Say where it listens.
    sp = (env.get("HELIX_METRICS_SCRAPE_PORT") or "").strip()
    sa = (env.get("HELIX_METRICS_SCRAPE_ADDRESS") or "127.0.0.1").strip()
    if not sp or sp == "0":
        rep.add("METRICS_SCRAPE", "PASS", "the internal Prometheus scrape listener is off (HELIX_METRICS_SCRAPE_PORT unset)")
    else:
        rep.add("METRICS_SCRAPE", "PASS" if host_of(sa) in LOOPBACK else "NOTE",
                f"the Prometheus scrape listens on {sa}:{sp} (pull only; never routed by the gateway)",
                "" if host_of(sa) in LOOPBACK else "bound to a non-loopback address: keep it on the bank's management network")
    rep.add("TELEMETRY_ACTUATOR", "FAIL" if exposed else "PASS",
            "an actuator endpoint beyond health / info is exposed" if exposed else "actuator exposes health and info only",
            "; ".join(exposed))


def get_json(url, actor="airgap.check"):
    req = urllib.request.Request(url, headers={"X-Actor": actor})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode() or "null")


def check_live(stack, internal, rep):
    base = stack.rstrip("/")
    for s in SERVICES:
        try:
            eff = get_json(f"{base}/{s}/api/governance/llm/effective")
        except Exception as e:  # noqa: BLE001
            rep.add(f"LIVE_{s.upper()}", "WARN", f"{s}-service's effective LLM lane could not be read", str(e)[:160])
            continue
        eg = (eff or {}).get("egress") or {}
        h = eg.get("baseUrlHost")
        problems = []
        if h and (not eg.get("baseUrlAllowed") or not (is_loopback(h) or h in internal)):
            problems.append(f"model host {h} (allowed={eg.get('baseUrlAllowed')})")
        snap = eg.get("allowList") or {}
        for chan, lst in (snap.items() if isinstance(snap, dict) else []):
            vals = lst if isinstance(lst, list) else (lst.get("hosts") if isinstance(lst, dict) else [])
            for x in vals or []:
                hx = str(x.get("host") if isinstance(x, dict) else x).lower()
                if hx and not is_loopback(hx) and hx not in internal:
                    problems.append(f"{chan} allow-list: {hx}")
        rep.add(f"LIVE_{s.upper()}", "FAIL" if problems else "PASS",
                f"{s}-service: lane {(eff or {}).get('lane')}, provider {(eff or {}).get('provider')}", "; ".join(problems))
    for mtype, field in (("LLM_EGRESS_ALLOWLIST", "host"), ("EXTERNAL_DATA_PROVIDER", "host")):
        try:
            recs = get_json(f"{base}/config/api/masters/{mtype}")
        except Exception as e:  # noqa: BLE001
            rep.add(f"LIVE_{mtype}", "WARN", f"the governed {mtype} records could not be read", str(e)[:160])
            continue
        outside = []
        for r in recs or []:
            p = (r or {}).get("payload") or {}
            if p.get("active") is False or (mtype == "EXTERNAL_DATA_PROVIDER" and not p.get("approved")):
                continue
            hx = str(p.get(field) or host_of(p.get("endpoint")) or "").lower()
            if hx and not is_loopback(hx) and hx not in internal:
                outside.append(f"{r.get('recordKey')}: {hx}")
        rep.add(f"LIVE_{mtype}", "FAIL" if outside else "PASS",
                f"the governed {mtype} records name " + ("hosts outside the bank" if outside else "no outside host"),
                "; ".join(outside))


def run(env, internal, stack=None):
    rep = Report()
    lists = check_egress(env, internal, rep)
    check_llm(env, internal, lists, rep)
    check_ocr_scan(env, internal, lists, rep)
    check_connectors(env, internal, rep)
    check_modules(env, internal, rep)
    check_telemetry(env, rep)
    if stack:
        check_live(stack, internal, rep)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description="Air-gapped deployment self-check (reads only)")
    ap.add_argument("--env-file", help="check ONLY the KEY=VALUE variables in this file (else this process's environment)")
    ap.add_argument("--internal-hosts", default="", help="comma-separated hosts the bank declares internal")
    ap.add_argument("--stack", help="a running stack's gateway URL: also read every service's effective lane")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    a = ap.parse_args(argv)
    env = load_env(a.env_file) if a.env_file else dict(os.environ)
    internal = set(hosts(a.internal_hosts))
    rep = run(env, internal, a.stack)
    if a.json:
        print(json.dumps({"checks": rep.rows, "failed": len(rep.failed()), "internalHosts": sorted(internal)}, indent=1))
    else:
        print("== air-gap self-check ==")
        for r in rep.rows:
            print(f"  {r['status']:<4}  {r['check']:<22} {r['title']}" + (f"  [{r['detail']}]" if r["detail"] else ""))
        print(f"== {len(rep.rows)} checks, {len(rep.failed())} failed ==")
    return 1 if rep.failed() else 0


if __name__ == "__main__":
    sys.exit(main())
