#!/usr/bin/env python3
"""
Air-gapped deployment self-check (G2, docs/DEPLOYMENT-AIR-GAPPED.md). Reports, check by check, whether a deployment's
configuration lets anything leave the bank's network:

  EGRESS_*        every boot egress allow-list (LLM / OCR / SCAN / DATA / CBS / BROKER / FILING / ESIGN) names only loopback
                  or a declared internal host
  LLM_BASE_URL    the model is `none`, or an OpenAI-compatible server on an internal host that IS on the LLM allow-list
                  (a provider with no base-url would use the vendor's public endpoint)
  OCR / SCAN      an `http` OCR or malware-scan provider points at an internal host on its channel's list
  UDIN            (U2c) an `http` UDIN verifier points at an internal relay on the SCAN list; `stub` is a WARN (a test stand-in)
  CONNECTORS      every source-system connector base-url (CRM, bureau, registry, market data, rating agency, inbound
                  mail, S3, identity provider) is empty or internal; notifications stay in the outbox / an internal relay
  DMS_S3_CREDENTIALS  the S3 document store's credentials: static keys (a NOTE: they belong in secrets) or the ECS task
                  role read only from 169.254.170.2 or a loopback FULL_URI, never the instance metadata address
  MODULE_*        the built-in modules' outbound fetchers are off: AI CAM (model mock or internal, no SerpAPI, no
                  connector URL or proxy out), FinExtract (stub / internal model, no Azure OCR, no hosted document engine),
                  Auto-scoring (no direct vendor LLM, no web research)
  TELEMETRY       no telemetry exporter is configured (OTEL / Micrometer registry / Zipkin / Sentry / Langfuse env) and
                  none is built in (reactor POMs, the frontend's dependencies, actuator exposure health,info only)
  FONTS           every @font-face src in the frontend's stylesheets is a bundled file listed in
                  src/assets/fonts/fonts-manifest.json with its sha256 (no remote src, no remote @import, and no
                  <link> in index.html fetching a stylesheet or font from an absolute URL, whatever its host; index.html's
                  inline <style> blocks are scanned like a stylesheet), every bundled woff2 is listed, and each family's licence file is present (--frontend-src to check a copy)
  LIVE_*          (with --stack) every running service's effective LLM lane and egress list, and the governed
                  LLM_EGRESS_ALLOWLIST / EXTERNAL_DATA_PROVIDER records, name no outside host
  EGRESS_ESIGN / LIVE_ESIGN_PROVIDER  (U4 lane b) the ESIGN egress list and the approved ESIGN_PROVIDER records name no outside host
  EGRESS_BROKER / LIVE_COMMODITY_BROKER  (Theme T2) the BROKER egress list and the approved COMMODITY_BROKER records name no outside host
  EGRESS_FILING / LIVE_FILING_ENDPOINT  (U4 a) the FILING egress list and the enabled FILING_ENDPOINT records name no outside host

Usage:
  python3 scripts/airgap_check.py                         # this environment's variables + the repo's shipped config
  python3 scripts/airgap_check.py --env-file deploy.env   # ONLY the variables in that file (KEY=VALUE lines)
  python3 scripts/airgap_check.py --internal-hosts llm.bank.internal,ocr.bank.internal
  python3 scripts/airgap_check.py --stack http://helix-gateway:8080     # also read the running stack
  python3 scripts/airgap_check.py --json
  python3 scripts/airgap_check.py --frontend-src /path/to/frontend/src   # check the fonts of another copy

Exit 0 when no check FAILs (WARN and NOTE do not fail), 1 otherwise. Reads only; changes nothing.
"""
import argparse
import hashlib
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
                      ("HELIX_SCAN_EGRESS_ALLOWED_HOSTS", "SCAN"), ("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA"),
                      ("HELIX_CBS_EGRESS_ALLOWED_HOSTS", "CBS")):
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
             ("HELIX_SCAN_EGRESS_ALLOWED_HOSTS", "SCAN"), ("HELIX_DATA_EGRESS_ALLOWED_HOSTS", "DATA"),
             ("HELIX_CBS_EGRESS_ALLOWED_HOSTS", "CBS"))}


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
    # U2c: the UDIN verification relay sends {udin, membershipNumber} on the SCAN channel.
    udin = (env.get("HELIX_DMS_UDIN_PROVIDER") or "none").strip().lower()
    if udin == "http":
        h = host_of(env.get("HELIX_DMS_UDIN_HTTP_URL"))
        ok = h and (is_loopback(h) or h in internal) and h in lists.get("SCAN", set())
        rep.add("UDIN", "PASS" if ok else "FAIL", f"the http UDIN verifier is {h or 'not set'}",
                "internal and on the SCAN allow-list" if ok else "must be an internal host on HELIX_SCAN_EGRESS_ALLOWED_HOSTS")
    elif udin == "stub":
        rep.add("UDIN", "WARN", "the UDIN provider is the contract stub: a test stand-in, not a verification service", "")
    else:
        rep.add("UDIN", "PASS", f"UDIN provider {udin} makes no network call", "")


def check_esign_egress(env, internal, rep):
    """U4 lane b: the ESIGN channel's boot list (an e-sign provider) names only loopback or internal hosts."""
    var = "HELIX_ESIGN_EGRESS_ALLOWED_HOSTS"
    listed = hosts(env.get(var, LOOPBACK_DEFAULT))
    outside = [h for h in listed if not is_loopback(h) and h not in internal]
    if outside:
        rep.add("EGRESS_ESIGN", "FAIL", "the ESIGN egress allow-list names a host outside the bank",
                f"{var}: {', '.join(outside)} (declare internal hosts with --internal-hosts)")
    else:
        extra = [h for h in listed if not is_loopback(h)]
        rep.add("EGRESS_ESIGN", "PASS", "the ESIGN egress allow-list is loopback" + (" + internal hosts" if extra else " only"),
                ", ".join(listed))
    return {"ESIGN": set(listed)}


def check_broker_egress(env, internal, rep):
    """Theme T2: the BROKER channel's boot list (a commodity broker of a Murabaha) names only loopback or internal hosts."""
    var = "HELIX_BROKER_EGRESS_ALLOWED_HOSTS"
    listed = hosts(env.get(var, LOOPBACK_DEFAULT))
    outside = [h for h in listed if not is_loopback(h) and h not in internal]
    if outside:
        rep.add("EGRESS_BROKER", "FAIL", "the BROKER egress allow-list names a host outside the bank",
                f"{var}: {', '.join(outside)} (declare internal hosts with --internal-hosts)")
    else:
        extra = [h for h in listed if not is_loopback(h)]
        rep.add("EGRESS_BROKER", "PASS", "the BROKER egress allow-list is loopback" + (" + internal hosts" if extra else " only"),
                ", ".join(listed))
    return {"BROKER": set(listed)}


def check_filing_egress(env, internal, rep):
    """U4 a: the FILING channel's boot list (a charge registry, or the bank's filing relay) names only loopback or
    internal hosts."""
    var = "HELIX_FILING_EGRESS_ALLOWED_HOSTS"
    listed = hosts(env.get(var, LOOPBACK_DEFAULT))
    outside = [h for h in listed if not is_loopback(h) and h not in internal]
    if outside:
        rep.add("EGRESS_FILING", "FAIL", "the FILING egress allow-list names a host outside the bank",
                f"{var}: {', '.join(outside)} (declare internal hosts with --internal-hosts)")
    else:
        extra = [h for h in listed if not is_loopback(h)]
        rep.add("EGRESS_FILING", "PASS", "the FILING egress allow-list is loopback" + (" + internal hosts" if extra else " only"),
                ", ".join(listed))
    return {"FILING": set(listed)}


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


def check_dms_credentials(env, internal, rep):
    """F1: helix-common S3Credentials' closed rule, read from the deployment's variables (PASS / NOTE / FAIL)."""
    store = (env.get("HELIX_DMS_STORE") or "filesystem").strip().lower()
    if store != "s3":
        rep.add("DMS_S3_CREDENTIALS", "PASS", f"the document store is {store}: no S3 credentials are read", "")
        return
    mode = (env.get("HELIX_DMS_S3_CREDENTIALS") or "static").strip().lower()
    if mode == "static":
        rep.add("DMS_S3_CREDENTIALS", "PASS", "the S3 store signs with static keys",
                "NOTE: HELIX_DMS_S3_ACCESS_KEY / HELIX_DMS_S3_SECRET_KEY belong in the secret store, never in a file")
        return
    if mode != "task-role":
        rep.add("DMS_S3_CREDENTIALS", "FAIL", f"HELIX_DMS_S3_CREDENTIALS is '{mode}', neither static nor task-role",
                "the service refuses to boot (S3_CREDENTIALS_UNKNOWN)")
        return
    if (env.get("HELIX_DMS_S3_ACCESS_KEY") or "").strip() or (env.get("HELIX_DMS_S3_SECRET_KEY") or "").strip():
        rep.add("DMS_S3_CREDENTIALS", "FAIL", "task-role credentials with a static key also set",
                "the service refuses to boot (S3_CREDENTIALS_AMBIGUOUS): two credential sources are never mixed")
        return
    rel = (env.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI") or "").strip()
    full = (env.get("AWS_CONTAINER_CREDENTIALS_FULL_URI") or "").strip()
    if rel:
        ok = rel.startswith("/") and not rel.startswith("//") and "@" not in rel and "\\" not in rel
        rep.add("DMS_S3_CREDENTIALS", "PASS" if ok else "FAIL",
                "the task role's credentials are read from the ECS endpoint 169.254.170.2" if ok
                else "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI is not a path on 169.254.170.2", rel)
        return
    if full:
        h = host_of(full) or ""
        p = urllib.parse.urlsplit(full) if "://" in full else None
        literal = re.fullmatch(r"127\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})", h)
        # The same closed rule as S3Credentials.allowedFullUriHost: literal addresses only, never a name.
        ok = (p is not None and p.scheme.lower() in ("http", "https") and "@" not in (p.netloc or "")
              and (h in ("169.254.170.2", "::1") or bool(literal and all(int(x) <= 255 for x in literal.groups()))))
        rep.add("DMS_S3_CREDENTIALS", "PASS" if ok else "FAIL",
                f"the task role's credentials are read from {h or full}" if ok
                else f"AWS_CONTAINER_CREDENTIALS_FULL_URI's host {h or full} is neither loopback nor 169.254.170.2",
                "the instance metadata address 169.254.169.254 is never read")
        return
    rep.add("DMS_S3_CREDENTIALS", "PASS", "task-role credentials: the container credentials URI is set by ECS at run time",
            "NOTE: neither AWS_CONTAINER_CREDENTIALS_* variable is in this file; ECS sets the relative URI")


# AI CAM's settings-API egress list (U1 lane d): cps-run.sh passes CAM_LLM_EGRESS_ALLOWED_HOSTS with this default.
CAM_RUN_SH = os.path.join(ROOT, "modules", "ai-cam", "cps-run.sh")
# The host AI CAM's anthropic provider calls when ANTHROPIC_BASE_URL is not set (the vendor SDK's public default).
CAM_ANTHROPIC_DEFAULT_HOST = "api.anthropic.com"
CAM_EGRESS_DEFAULT = re.compile(r'^[ \t]*export[ \t]+CAM_LLM_EGRESS_ALLOWED_HOSTS="\$\{CAM_LLM_EGRESS_ALLOWED_HOSTS:-([^}"]*)\}"', re.M)


def cam_egress_problems(env, internal):
    """The module's model-host list: the default cps-run.sh passes is loopback only, and a list set in the
    deployment names only loopback or a declared internal host."""
    out = []
    # A tree without the module's launcher (a deployment copy, a container that starts the module itself) leaves the
    # variable unset, and the module reads unset as loopback only; a launcher that IS there must pass that default.
    try:
        with open(CAM_RUN_SH, encoding="utf-8") as f:
            m = CAM_EGRESS_DEFAULT.search(f.read())
        present = True
    except FileNotFoundError:
        m, present = None, False
    except OSError:
        m, present = None, True
    if present and not m:
        out.append("cps-run.sh does not pass CAM_LLM_EGRESS_ALLOWED_HOSTS with a default")
    elif m:
        hosts = [h.strip() for h in m.group(1).split(",") if h.strip()]
        bad = [h for h in hosts if not is_loopback(h.strip("[]").lower())]
        if not hosts or bad:
            out.append("cps-run.sh's default CAM_LLM_EGRESS_ALLOWED_HOSTS is not loopback only ("
                       + (", ".join(bad) or "empty") + ")")
    raw = env.get("CAM_LLM_EGRESS_ALLOWED_HOSTS")
    if raw is not None:
        for h in [x.strip().strip("[]").lower() for x in raw.split(",") if x.strip()]:
            if not (is_loopback(h) or h in internal):
                out.append(f"CAM_LLM_EGRESS_ALLOWED_HOSTS lists {h}, neither loopback nor a declared internal host")
    return out


def check_modules(env, internal, rep):
    # AI CAM
    problems = []
    problems += cam_egress_problems(env, internal)
    cam = (env.get("CAM_LLM_PROVIDER") or "mock").strip().lower()
    if cam == "anthropic":
        # The anthropic provider never reads CAM_GENAI_BASE_URL: its SDK calls ANTHROPIC_BASE_URL, else the vendor's
        # public default host, so that is the host judged (U1 integration).
        named = (env.get("ANTHROPIC_BASE_URL") or "").strip()
        h = host_of(named) if named else CAM_ANTHROPIC_DEFAULT_HOST
        if not h or not (is_loopback(h) or h in internal):
            problems.append(f"CAM_LLM_PROVIDER=anthropic calls {h or 'no host'} ("
                            + ("ANTHROPIC_BASE_URL" if named else "the public default; ANTHROPIC_BASE_URL is not set")
                            + ")")
    elif cam not in ("mock", "none"):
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
    problems += autoscoring_egress_problems(env, internal)
    as_llm = (env.get("AUTOSCORING_LLM") or "fixture").strip().lower()
    if as_llm == "openai-compatible":
        # U5c: the module's own OpenAI-compatible adapter, allowed only to an internal host on its egress list.
        raw_url = (env.get("AUTOSCORING_LLM_BASE_URL") or "").strip()
        scheme = raw_url.split("://", 1)[0].lower() if "://" in raw_url else ""
        h = host_of(raw_url)
        if not h:
            problems.append("AUTOSCORING_LLM=openai-compatible with no AUTOSCORING_LLM_BASE_URL")
        elif scheme not in ("http", "https"):
            # The module's own rule (OpenAICompatibleClient): http or https, stated; it refuses anything else at start.
            problems.append("AUTOSCORING_LLM_BASE_URL must start http:// or https:// (the module refuses it otherwise)")
        elif scheme == "http" and h not in AUTOSCORING_MODULE_DEFAULT:
            problems.append(f"AUTOSCORING_LLM_BASE_URL is plain http to {h}; the module allows http only to "
                            "localhost, 127.0.0.1 or ::1 (use https)")
        elif not (autoscoring_is_loopback(h) or h in internal):
            problems.append(f"AUTOSCORING_LLM=openai-compatible calls {h}, neither loopback nor a declared internal host")
        elif h not in autoscoring_effective_hosts(env):
            problems.append(f"AUTOSCORING_LLM=openai-compatible calls {h}, which is not on "
                            "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS (the module would refuse it)")
    elif as_llm not in ("fixture", "none"):
        problems.append(f"AUTOSCORING_LLM={env.get('AUTOSCORING_LLM')} calls a model vendor directly")
    if (env.get("AUTOSCORING_SEARCH") or "none").strip().lower() not in ("none", "fixtures"):
        problems.append(f"AUTOSCORING_SEARCH={env.get('AUTOSCORING_SEARCH')}")
    on_adapter = as_llm == "openai-compatible" and not problems
    rep.add("MODULE_AUTOSCORING", "FAIL" if problems else "PASS",
            "Auto-scoring's outbound calls are " + ("ON" if problems else (
                "an internal OpenAI-compatible model on its egress list only (no research search)" if on_adapter
                else "off (fixture model, no research search)")),
            "; ".join(problems))


# Auto-scoring's model-host list (U5c): cps-run.sh passes AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS with this default,
# and the module's OpenAI-compatible adapter refuses any host not on it (exact match, at start-up and per call).
AUTOSCORING_RUN_SH = os.path.join(ROOT, "modules", "autoscoring", "cps-run.sh")
AUTOSCORING_EGRESS_DEFAULT = re.compile(
    r'^[ \t]*export[ \t]+AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS="\$\{AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-([^}"]*)\}"', re.M)
AUTOSCORING_MODULE_DEFAULT = ["localhost", "127.0.0.1", "::1"]


def autoscoring_is_loopback(h):
    """Loopback for the Auto-scoring rules: localhost, ::1 or a LITERAL 127.d.d.d address (check_dms_credentials'
    rule), never a name such as 127.evil.example, which DNS resolves wherever its owner points it. The shared
    is_loopback is left unchanged (a follow-up: it has the same gap for its other callers)."""
    h = (h or "").strip().strip("[]").lower()
    if h in ("localhost", "::1"):
        return True
    literal = re.fullmatch(r"127\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})", h)
    return bool(literal and all(int(x) <= 255 for x in literal.groups()))


def _autoscoring_launcher_default():
    """(present, hosts or None): whether the launcher is in the tree, and the default it passes (None = none found)."""
    try:
        with open(AUTOSCORING_RUN_SH, encoding="utf-8") as f:
            m = AUTOSCORING_EGRESS_DEFAULT.search(f.read())
        present = True
    except FileNotFoundError:
        m, present = None, False
    except OSError:
        m, present = None, True
    if not m:
        return present, None
    return present, [h.strip().strip("[]").lower() for h in m.group(1).split(",") if h.strip()]


def autoscoring_effective_hosts(env):
    """The hosts the module would allow: the deployment's list, else the launcher's default, else the module's own."""
    raw = env.get("AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")
    if raw is not None and raw.strip():
        return [x.strip().strip("[]").lower() for x in raw.split(",") if x.strip()]
    present, listed = _autoscoring_launcher_default()
    return listed if listed else AUTOSCORING_MODULE_DEFAULT


def autoscoring_egress_problems(env, internal):
    """The launcher's default is present and loopback only, and a list set in the deployment names only loopback or a
    declared internal host (AI CAM's rule, cam_egress_problems)."""
    out = []
    present, listed = _autoscoring_launcher_default()
    if present and listed is None:
        out.append("cps-run.sh does not pass AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS with a default")
    elif listed is not None:
        bad = [h for h in listed if not autoscoring_is_loopback(h)]
        if not listed or bad:
            out.append("cps-run.sh's default AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS is not loopback only ("
                       + (", ".join(bad) or "empty") + ")")
    raw = env.get("AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")
    if raw is not None:
        for h in [x.strip().strip("[]").lower() for x in raw.split(",") if x.strip()]:
            if not (autoscoring_is_loopback(h) or h in internal):
                out.append(f"AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS lists {h}, neither loopback nor a declared internal host")
    return out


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
    # The gateway too (review 2026-12-23): its actuator once listed Spring Cloud Gateway's route-administration endpoint.
    for s in SERVICES + ["gateway"]:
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


FONT_FACE = re.compile(r"@font-face\s*\{(.*?)\}", re.S | re.I)
FONT_URL = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
# A URL that leaves the bundle: a scheme (https:, http:, data:, ...) or a protocol-relative //host.
ABSOLUTE_URL = re.compile(r"^\s*(?:[a-z][a-z0-9+.-]*:|//)", re.I)
# Any @import of an absolute URL, whatever its host text (a stylesheet fetched at page load).
REMOTE_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?['\"]?\s*((?:[a-z][a-z0-9+.-]*:)?//[^'\")\s;]*)", re.I)
STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.S | re.I)
LINK_TAG = re.compile(r"<link\b([^>]*)>", re.S | re.I)
TAG_ATTR = re.compile(r"([a-z][a-z0-9-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I)
# A <link> rel that makes the browser fetch (or connect for) a stylesheet or a font at load.
FETCHING_RELS = {"stylesheet", "preload", "prefetch", "preconnect", "dns-prefetch", "modulepreload"}


def check_fonts(frontend_src, rep):
    """FONTS: the UI's fonts are bundled, hashed and licensed (Theme O / G2). Reads only."""
    src = frontend_src or os.path.join(ROOT, "frontend", "src")
    fonts_dir = os.path.join(src, "assets", "fonts")
    man_path = os.path.join(fonts_dir, "fonts-manifest.json")
    problems = []
    try:
        manifest = json.load(open(man_path, encoding="utf-8"))
        listed = {f["file"]: f for f in manifest.get("files") or []}
    except (OSError, ValueError, KeyError, TypeError) as e:
        rep.add("FONTS", "FAIL", "the font manifest cannot be read", f"{os.path.relpath(man_path, ROOT) if man_path.startswith(ROOT) else man_path}: {e}")
        return
    used = set()
    scan = []
    for d, _, files in os.walk(src):
        for f in files:
            if f.endswith(".css"):
                scan.append(os.path.join(d, f))
    index_html = os.path.join(os.path.dirname(src), "index.html")
    for path in scan + ([index_html] if os.path.isfile(index_html) else []):
        txt = open(path, encoding="utf-8").read()
        rel = os.path.relpath(path, os.path.dirname(src))
        if path.endswith(".css"):
            css = txt
        else:
            # index.html: every <link> that fetches a stylesheet or a font from an absolute URL, whatever its host
            # text, and the CSS of its inline <style> blocks (scanned below like a stylesheet).
            for attrs in LINK_TAG.findall(re.sub(r"<!--.*?-->", "", txt, flags=re.S)):
                a = {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None
                                          else m.group(4)) for m in TAG_ATTR.finditer(attrs)}
                href = (a.get("href") or "").strip()
                rels = set((a.get("rel") or "").lower().split())
                if ABSOLUTE_URL.match(href) and (rels & FETCHING_RELS or (a.get("as") or "").strip().lower() == "font"):
                    problems.append(f"{rel}: <link rel={a.get('rel') or ''} href={href}> is a remote stylesheet or font")
            css = "\n".join(STYLE_BLOCK.findall(txt))
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        for u in REMOTE_IMPORT.findall(css):
            problems.append(f"{rel}: @import {u} is a remote stylesheet")
        for block in FONT_FACE.findall(css):
            for u in FONT_URL.findall(block):
                if ABSOLUTE_URL.match(u):
                    problems.append(f"{rel}: @font-face src {u} is not a bundled file")
                    continue
                # A root-relative URL resolves against the Vite root (the folder holding index.html and src/).
                base = os.path.dirname(src) if u.startswith("/") else os.path.dirname(path)
                target = os.path.normpath(os.path.join(base, u.lstrip("/")))
                name = os.path.basename(target)
                if os.path.dirname(target) != os.path.normpath(fonts_dir):
                    problems.append(f"{rel}: @font-face src {u} is outside src/assets/fonts")
                    continue
                used.add(name)
                if name not in listed:
                    problems.append(f"{rel}: {name} is not in the font manifest")
    for name, f in sorted(listed.items()):
        fp = os.path.join(fonts_dir, name)
        if not os.path.isfile(fp):
            problems.append(f"{name}: listed but not bundled")
            continue
        if hashlib.sha256(open(fp, "rb").read()).hexdigest() != f.get("sha256"):
            problems.append(f"{name}: sha256 does not match the manifest")
        lic = f.get("licenceFile")
        if not lic or not os.path.isfile(os.path.join(fonts_dir, lic)):
            problems.append(f"{name}: licence file {lic or '(none named)'} is missing")
        for k in ("family", "weight", "subset", "licence", "source", "version"):
            if f.get(k) in (None, ""):
                problems.append(f"{name}: the manifest states no {k}")
    for name in sorted(os.listdir(fonts_dir)) if os.path.isdir(fonts_dir) else []:
        if name.endswith((".woff2", ".woff", ".ttf", ".otf")) and name not in listed:
            problems.append(f"{name}: bundled but not in the font manifest")
    rep.add("FONTS", "FAIL" if problems else "PASS",
            "a font is remote, unlisted, unlicensed or does not match its hash" if problems
            else f"every font is bundled, listed with its sha256 and licensed ({len(listed)} files, {len(used)} referenced)",
            "; ".join(problems[:8]))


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
    for mtype, field in (("LLM_EGRESS_ALLOWLIST", "host"), ("EXTERNAL_DATA_PROVIDER", "host"), ("CBS_ENDPOINT", "host")):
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
            if mtype == "CBS_ENDPOINT" and p.get("enabled") is False:
                continue
            hx = str(p.get(field) or host_of(p.get("endpoint")) or "").lower()
            if hx and not is_loopback(hx) and hx not in internal:
                outside.append(f"{r.get('recordKey')}: {hx}")
        rep.add(f"LIVE_{mtype}", "FAIL" if outside else "PASS",
                f"the governed {mtype} records name " + ("hosts outside the bank" if outside else "no outside host"),
                "; ".join(outside))
    # U4 lane b: an APPROVED, active ESIGN_PROVIDER record names its provider's host; it must be inside the bank too.
    try:
        recs = get_json(f"{base}/config/api/masters/ESIGN_PROVIDER")
        outside = []
        for r in recs or []:
            p = (r or {}).get("payload") or {}
            if p.get("active") is False or p.get("approved") is not True:
                continue
            hx = str(p.get("host") or host_of(p.get("baseUrl")) or "").lower()
            if hx and not is_loopback(hx) and hx not in internal:
                outside.append(f"{r.get('recordKey')}: {hx}")
        rep.add("LIVE_ESIGN_PROVIDER", "FAIL" if outside else "PASS",
                "the approved ESIGN_PROVIDER records name " + ("hosts outside the bank" if outside else "no outside host"),
                "; ".join(outside))
    except Exception as e:  # noqa: BLE001
        rep.add("LIVE_ESIGN_PROVIDER", "WARN", "the governed ESIGN_PROVIDER records could not be read", str(e)[:160])
    # Theme T2: an APPROVED, active COMMODITY_BROKER record names its broker's host; it must be inside the bank too.
    try:
        recs = get_json(f"{base}/config/api/masters/COMMODITY_BROKER")
        outside = []
        for r in recs or []:
            p = (r or {}).get("payload") or {}
            if p.get("active") is False or p.get("approved") is not True:
                continue
            hx = str(p.get("host") or host_of(p.get("baseUrl")) or "").lower()
            if hx and not is_loopback(hx) and hx not in internal:
                outside.append(f"{r.get('recordKey')}: {hx}")
        rep.add("LIVE_COMMODITY_BROKER", "FAIL" if outside else "PASS",
                "the approved COMMODITY_BROKER records name " + ("hosts outside the bank" if outside else "no outside host"),
                "; ".join(outside))
    except Exception as e:  # noqa: BLE001
        rep.add("LIVE_COMMODITY_BROKER", "WARN", "the governed COMMODITY_BROKER records could not be read", str(e)[:160])
    # U4 a: an enabled FILING_ENDPOINT record names its registry's (or relay's) host; it must be inside the bank too.
    try:
        recs = get_json(f"{base}/config/api/masters/FILING_ENDPOINT")
        outside = []
        for r in recs or []:
            p = (r or {}).get("payload") or {}
            if p.get("enabled") is not True:
                continue
            hx = str(p.get("host") or host_of(p.get("endpoint")) or "").lower()
            if hx and not is_loopback(hx) and hx not in internal:
                outside.append(f"{r.get('recordKey')}: {hx}")
        rep.add("LIVE_FILING_ENDPOINT", "FAIL" if outside else "PASS",
                "the enabled FILING_ENDPOINT records name " + ("hosts outside the bank" if outside else "no outside host"),
                "; ".join(outside))
    except Exception as e:  # noqa: BLE001
        rep.add("LIVE_FILING_ENDPOINT", "WARN", "the governed FILING_ENDPOINT records could not be read", str(e)[:160])


def run(env, internal, stack=None, frontend_src=None):
    rep = Report()
    lists = check_egress(env, internal, rep)
    lists.update(check_broker_egress(env, internal, rep))
    lists.update(check_filing_egress(env, internal, rep))
    lists.update(check_esign_egress(env, internal, rep))
    check_llm(env, internal, lists, rep)
    check_ocr_scan(env, internal, lists, rep)
    check_connectors(env, internal, rep)
    check_dms_credentials(env, internal, rep)
    check_modules(env, internal, rep)
    check_telemetry(env, rep)
    check_fonts(frontend_src, rep)
    if stack:
        check_live(stack, internal, rep)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description="Air-gapped deployment self-check (reads only)")
    ap.add_argument("--env-file", help="check ONLY the KEY=VALUE variables in this file (else this process's environment)")
    ap.add_argument("--internal-hosts", default="", help="comma-separated hosts the bank declares internal")
    ap.add_argument("--stack", help="a running stack's gateway URL: also read every service's effective lane")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--frontend-src", help="the frontend src directory whose fonts FONTS checks (default: this repo's)")
    a = ap.parse_args(argv)
    env = load_env(a.env_file) if a.env_file else dict(os.environ)
    internal = set(hosts(a.internal_hosts))
    rep = run(env, internal, a.stack, a.frontend_src)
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
