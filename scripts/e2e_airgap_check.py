#!/usr/bin/env python3
"""
G2 — the on-prem / air-gapped kit, STACK-FREE (no service is started, nothing is read from the network).

  1. scripts/airgap_check.py passes the shipped defaults (an empty environment) and exits 0;
  2. it names each planted failure and exits 1: a non-loopback host on an egress channel, a model provider with no
     base-url (the vendor's public endpoint), a model host not on the allow-list or not internal, an http OCR / scan
     provider outside, a connector base-url outside, a cloud notification / co-edit transport, AI CAM's web search /
     connector URL / proxy out, Auto-scoring's direct vendor model, a telemetry exporter; a local model on a declared
     internal host on the allow-list PASSES;
  3. the AI-BOM lists every capability (E3's doc-translation / document-qa included) with its human gate, models by
     LABEL only — no cassette header's model identifier appears anywhere in it — every prompt site with a hash, the
     prompt-normaliser version the code declares, each cassette's provenance;
  4. the frontend SBOM is CycloneDX 1.5 built from package-lock.json (every versioned package, a purl each) plus
     one file component per bundled font (fonts-manifest.json: sha256, licence, a version only where stated);
  5. the Maven reactor manages the CycloneDX plugin and never binds it to a phase (an offline build does not need it);
     the committed sbom/ files parse;
  6. docs/DEPLOYMENT-AIR-GAPPED.md states the posture table, the local model behind the boundary, GPU sizing with its
     assumptions, the offline build, the SBOM / AI-BOM and the self-check.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import airgap_check as AC  # noqa: E402
import ai_bom  # noqa: E402
import build_sbom  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def status(rep, cid):
    for r in rep.rows:
        if r["check"] == cid:
            return r["status"]
    return None


def cli(env_lines, *args):
    with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
        f.write("\n".join(env_lines) + "\n")
        path = f.name
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "airgap_check.py"), "--env-file", path, "--json", *args],
                           capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout or "{}")
    finally:
        os.unlink(path)


def main():
    print("== e2e_airgap_check: G2 — no outbound by default, the self-check, SBOM and AI-BOM (stack-free) ==")

    print("\n-- 1. the shipped defaults pass --")
    rc, out = cli([])
    check("an empty environment (the shipped defaults) passes every check, exit 0",
          rc == 0 and out.get("failed") == 0 and len(out.get("checks") or []) >= 15, json.dumps(out)[:300])
    ids = {c["check"] for c in out.get("checks") or []}
    check("...the report names the egress, model, OCR, scan, connector, module and telemetry checks",
          {"EGRESS_LLM", "EGRESS_OCR", "EGRESS_SCAN", "EGRESS_DATA", "EGRESS_CBS", "LLM_BASE_URL", "OCR", "SCAN", "CONNECTORS",
           "MODULE_AICAM", "MODULE_FINEXTRACT", "MODULE_AUTOSCORING", "TELEMETRY_ENV", "TELEMETRY_BUILD",
           "TELEMETRY_FRONTEND", "TELEMETRY_ACTUATOR", "FONTS"} <= ids, str(sorted(ids)))

    check("...and the Theme T2 BROKER egress check (EGRESS_BROKER), passing on the shipped loopback default",
          "EGRESS_BROKER" in ids and next((c for c in out.get("checks") or [] if c["check"] == "EGRESS_BROKER"),
                                          {}).get("status") == "PASS", str(sorted(ids)))
    check("...and the U4 a FILING egress check (EGRESS_FILING), passing on the shipped loopback default",
          "EGRESS_FILING" in ids and next((c for c in out.get("checks") or [] if c["check"] == "EGRESS_FILING"),
                                          {}).get("status") == "PASS", str(sorted(ids)))
    check("...and the U2c UDIN verifier check (UDIN), passing on the shipped none provider",
          "UDIN" in ids and next((c for c in out.get("checks") or [] if c["check"] == "UDIN"), {}).get("status") == "PASS",
          str(sorted(ids)))
    check("...and the U4 lane b ESIGN egress check (EGRESS_ESIGN), passing on the shipped loopback default",
          "EGRESS_ESIGN" in ids and next((c for c in out.get("checks") or [] if c["check"] == "EGRESS_ESIGN"),
                                         {}).get("status") == "PASS", str(sorted(ids)))

    print("\n-- 2. each planted failure is named --")
    planted = [
        ({"HELIX_LLM_EGRESS_ALLOWED_HOSTS": "localhost,api.vendor.example"}, set(), "EGRESS_LLM"),
        ({"HELIX_OCR_EGRESS_ALLOWED_HOSTS": "127.0.0.1,ocr.cloud.example"}, set(), "EGRESS_OCR"),
        ({"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "bureau.example.com"}, set(), "EGRESS_DATA"),
        ({"HELIX_CBS_EGRESS_ALLOWED_HOSTS": "cbs.vendor.example"}, set(), "EGRESS_CBS"),
        ({"HELIX_ESIGN_EGRESS_ALLOWED_HOSTS": "esign.example.com"}, set(), "EGRESS_ESIGN"),
        ({"HELIX_LLM_PROVIDER": "openai"}, set(), "LLM_BASE_URL"),
        ({"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": "http://llm.bank.internal:8000/v1"},
         {"llm.bank.internal"}, "LLM_BASE_URL"),
        ({"HELIX_OCR_PROVIDER": "http", "HELIX_OCR_HTTP_URL": "https://ocr.cloud.example/v1"}, set(), "OCR"),
        ({"HELIX_BROKER_EGRESS_ALLOWED_HOSTS": "broker.example.com"}, set(), "EGRESS_BROKER"),
        ({"HELIX_FILING_EGRESS_ALLOWED_HOSTS": "registry.example.com"}, set(), "EGRESS_FILING"),
        ({"HELIX_DMS_SCAN_PROVIDER": "http", "HELIX_DMS_SCAN_HTTP_URL": "https://scan.cloud.example"}, set(), "SCAN"),
        ({"HELIX_DMS_UDIN_PROVIDER": "http", "HELIX_DMS_UDIN_HTTP_URL": "https://udin.cloud.example/verify"}, set(), "UDIN"),
        ({"HELIX_BUREAU_BASE_URL": "https://bureau.example.com"}, set(), "CONNECTORS"),
        ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "instance-profile"}, set(), "DMS_S3_CREDENTIALS"),
        ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
          "AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://10.0.0.5/creds"}, set(), "DMS_S3_CREDENTIALS"),
        ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
          "AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://127.evil.example/creds"}, set(), "DMS_S3_CREDENTIALS"),
        ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
          "AWS_CONTAINER_CREDENTIALS_FULL_URI": "ftp://127.0.0.1/creds"}, set(), "DMS_S3_CREDENTIALS"),
        ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role", "HELIX_DMS_S3_ACCESS_KEY": "AKIAX",
          "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/x"}, set(), "DMS_S3_CREDENTIALS"),
        ({"HELIX_NOTIFY_TRANSPORT": "graph"}, set(), "NOTIFY"),
        ({"HELIX_COEDIT_PROVIDER": "graph"}, set(), "COEDIT"),
        ({"CAM_CONNECTOR_SEARCH_PROVIDER": "serpapi"}, set(), "MODULE_AICAM"),
        ({"CAM_CONNECTOR_NEWS_URL": "https://news.vendor.example/feed"}, set(), "MODULE_AICAM"),
        ({"CAM_RETRIEVAL_HTTPS_PROXY": "http://proxy.bank:3128"}, set(), "MODULE_AICAM"),
        ({"CAM_LLM_PROVIDER": "openai"}, set(), "MODULE_AICAM"),
        # U1 integration: the anthropic provider calls ANTHROPIC_BASE_URL, else the public default host — never
        # CAM_GENAI_BASE_URL, so a loopback CAM_GENAI_BASE_URL beside it (which the old rule passed) is no answer
        ({"CAM_LLM_PROVIDER": "anthropic"}, set(), "MODULE_AICAM"),
        ({"CAM_LLM_PROVIDER": "anthropic", "CAM_GENAI_BASE_URL": "http://127.0.0.1:9/v1"}, set(), "MODULE_AICAM"),
        ({"CAM_LLM_PROVIDER": "anthropic", "ANTHROPIC_BASE_URL": "https://relay.vendor.example"}, set(), "MODULE_AICAM"),
        ({"CAM_LLM_EGRESS_ALLOWED_HOSTS": "localhost,api.vendor.example"}, set(), "MODULE_AICAM"),
        ({"AUTOSCORING_LLM": "anthropic"}, set(), "MODULE_AUTOSCORING"),
        # U5c: the module's OpenAI-compatible adapter only to an internal host on its own egress list
        ({"AUTOSCORING_LLM": "openai-compatible"}, set(), "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "https://api.vendor.example/v1",
          "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,api.vendor.example"}, set(), "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "https://llm.bank.internal/v1"},
         {"llm.bank.internal"}, "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,api.vendor.example"}, set(), "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "http://llm.bank.internal/v1",
          "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,llm.bank.internal"}, {"llm.bank.internal"}, "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "llm.bank.internal/v1",
          "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,llm.bank.internal"}, {"llm.bank.internal"}, "MODULE_AUTOSCORING"),
        # u5c-module-5: a DNS name starting "127." is not loopback, wherever DNS points it.
        ({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "https://127.evil.example/v1",
          "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "127.evil.example"}, set(), "MODULE_AUTOSCORING"),
        ({"AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,127.evil.example"}, set(), "MODULE_AUTOSCORING"),
        ({"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4317"}, set(), "TELEMETRY_ENV"),
        ({"MANAGEMENT_TRACING_ENABLED": "true"}, set(), "TELEMETRY_ENV"),
        ({"SENTRY_DSN": "https://key@sentry.example/1"}, set(), "TELEMETRY_ENV"),
    ]
    for env, internal, cid in planted:
        rep = AC.run(env, internal)
        check(f"{cid} FAILs on {', '.join(f'{k}={v}' for k, v in env.items())}", status(rep, cid) == "FAIL",
              str([(r["check"], r["status"]) for r in rep.rows if r["status"] != "PASS"]))
    rep = AC.run({"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": "http://llm.bank.internal:8000/v1",
                  "HELIX_LLM_EGRESS_ALLOWED_HOSTS": "localhost,127.0.0.1,::1,llm.bank.internal",
                  "CAM_LLM_PROVIDER": "openai", "CAM_GENAI_BASE_URL": "http://llm.bank.internal:8000/v1"},
                 {"llm.bank.internal"})
    check("a local model on a declared internal host that IS on the LLM allow-list passes (Helix and AI CAM)",
          status(rep, "LLM_BASE_URL") == "PASS" and status(rep, "EGRESS_LLM") == "PASS" and status(rep, "MODULE_AICAM") == "PASS"
          and not rep.failed(), str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["status"] != "PASS"]))
    rep = AC.run({"CAM_LLM_PROVIDER": "anthropic", "ANTHROPIC_BASE_URL": "https://llm.bank.internal/relay"},
                 {"llm.bank.internal"})
    check("AI CAM's anthropic provider pointed (ANTHROPIC_BASE_URL) at a declared internal host passes",
          status(rep, "MODULE_AICAM") == "PASS", str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["status"] != "PASS"]))
    rep = AC.run({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "https://llm.bank.internal/v1",
                  "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "localhost,127.0.0.1,::1,llm.bank.internal"},
                 {"llm.bank.internal"})
    check("Auto-scoring's OpenAI-compatible adapter on a declared internal host that IS on its list passes",
          status(rep, "MODULE_AUTOSCORING") == "PASS" and not rep.failed(),
          str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["status"] != "PASS"]))
    rep = AC.run({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "http://127.0.0.1:8000/v1"}, set())
    check("Auto-scoring's adapter on plain http to loopback, on the default list, passes",
          status(rep, "MODULE_AUTOSCORING") == "PASS",
          str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["status"] != "PASS"]))
    # u5c-module-5: the call itself is judged, not only the list (the list check would also fire here)
    rep = AC.run({"AUTOSCORING_LLM": "openai-compatible", "AUTOSCORING_LLM_BASE_URL": "https://127.evil.example/v1",
                  "AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS": "127.evil.example"}, set())
    _d = " ".join(r["detail"] for r in rep.rows if r["check"] == "MODULE_AUTOSCORING")
    check("Auto-scoring's adapter calling https://127.evil.example is named as a call to a host that is not loopback",
          "calls 127.evil.example, neither loopback nor a declared internal host" in _d, _d)
    rep = AC.run({"CAM_LLM_EGRESS_ALLOWED_HOSTS": "localhost,llm.bank.internal"}, {"llm.bank.internal"})
    check("AI CAM's model-host list naming only loopback and a declared internal host passes",
          status(rep, "MODULE_AICAM") == "PASS", str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["status"] != "PASS"]))
    # U1 lane d: the default cps-run.sh passes must be loopback only — planted in a temporary copy
    import tempfile as _tf
    _orig_run_sh = AC.CAM_RUN_SH
    with open(_orig_run_sh, encoding="utf-8") as _f:
        _text = _f.read()
    for _label, _planted in (("a vendor host in the default", _text.replace(
            'CAM_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1', 'CAM_LLM_EGRESS_ALLOWED_HOSTS:-localhost,api.vendor.example')),
            ("no default passed at all", _text.replace('export CAM_LLM_EGRESS_ALLOWED_HOSTS=', 'export CAM_LLM_EGRESS_NOT_THE_LIST=')),
            ("the export commented out", _text.replace('export CAM_LLM_EGRESS_ALLOWED_HOSTS=', '# export CAM_LLM_EGRESS_ALLOWED_HOSTS='))):
        with _tf.NamedTemporaryFile("w", suffix=".sh", delete=False) as _t:
            _t.write(_planted)
        AC.CAM_RUN_SH = _t.name
        try:
            rep = AC.run({}, set())
            check(f"MODULE_AICAM FAILs on cps-run.sh with {_label}", status(rep, "MODULE_AICAM") == "FAIL",
                  str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["check"] == "MODULE_AICAM"]))
        finally:
            AC.CAM_RUN_SH = _orig_run_sh
            os.unlink(_t.name)
    # U5c: the default the Auto-scoring launcher passes must be present and loopback only
    _orig_as_sh = AC.AUTOSCORING_RUN_SH
    with open(_orig_as_sh, encoding="utf-8") as _f:
        _text = _f.read()
    for _label, _planted in (("a vendor host in the default", _text.replace(
            'AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1',
            'AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,api.vendor.example')),
            ("a default naming 127.evil.example", _text.replace(
            'AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1',
            'AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.evil.example')),
            ("no default passed at all", _text.replace('export AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS=',
                                                       'export AUTOSCORING_LLM_EGRESS_NOT_THE_LIST=')),
            ("the export commented out", _text.replace('export AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS=',
                                                       '# export AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS='))):
        check(f"the Auto-scoring launcher plant ({_label}) changed the copy", _planted != _text)
        with _tf.NamedTemporaryFile("w", suffix=".sh", delete=False) as _t:
            _t.write(_planted)
        AC.AUTOSCORING_RUN_SH = _t.name
        try:
            rep = AC.run({}, set())
            check(f"MODULE_AUTOSCORING FAILs on cps-run.sh with {_label}", status(rep, "MODULE_AUTOSCORING") == "FAIL",
                  str([(r["check"], r["status"], r["detail"]) for r in rep.rows if r["check"] == "MODULE_AUTOSCORING"]))
        finally:
            AC.AUTOSCORING_RUN_SH = _orig_as_sh
            os.unlink(_t.name)
    rc, out = cli(["HELIX_LLM_EGRESS_ALLOWED_HOSTS=localhost,api.vendor.example", "AUTOSCORING_LLM=anthropic"])
    check("the CLI exits 1 and counts the failures", rc == 1 and out.get("failed") == 2, json.dumps(out)[:300])
    rc, out = cli(["HELIX_LLM_PROVIDER=recorded"])
    check("the test-only recorded lane is a WARN, never a PASS and never a hard failure",
          rc == 0 and any(c["check"] == "LLM_BASE_URL" and c["status"] == "WARN" for c in out.get("checks") or []), json.dumps(out)[:300])

    print("\n-- 2b. FONTS: a remote src and a hash mismatch, planted in a temporary copy --")
    import shutil
    fe_src = os.path.join(ROOT, "frontend", "src")
    tmp = tempfile.mkdtemp(prefix="airgap-fonts-")
    try:
        copy = os.path.join(tmp, "src")
        os.makedirs(copy)
        shutil.copytree(os.path.join(fe_src, "assets", "fonts"), os.path.join(copy, "assets", "fonts"))
        shutil.copy(os.path.join(fe_src, "studio.css"), os.path.join(copy, "studio.css"))
        # The index.html beside the copied src/ is scanned too (its <link> tags and inline <style> blocks).
        index_copy = os.path.join(tmp, "index.html")
        shutil.copy(os.path.join(ROOT, "frontend", "index.html"), index_copy)
        rep = AC.run({}, set(), frontend_src=copy)
        check("FONTS passes on an untouched copy of the bundled fonts and index.html", status(rep, "FONTS") == "PASS",
              str([(r["check"], r["detail"]) for r in rep.rows if r["check"] == "FONTS"]))
        shipped_index = open(index_copy, encoding="utf-8").read()
        planted_head = ('<link rel="stylesheet" href="https://rsms.me/inter/inter.css">\n'
                        '<LINK REL="preload" AS="font" HREF="https://cdn.example.com/a.woff2" crossorigin>\n'
                        '<style>@FONT-FACE { font-family: "Inline"; src: URL(https://cdn.example.com/inline.woff2); }</style>\n'
                        '</head>')
        with open(index_copy, "w", encoding="utf-8") as f:
            f.write(shipped_index.replace("</head>", planted_head, 1))
        with open(os.path.join(copy, "imported.css"), "w", encoding="utf-8") as f:
            f.write('@import url("https://cdn.jsdelivr.net/npm/inter-ui@3.19.3/inter.css");\n')
        rep = AC.run({}, set(), frontend_src=copy)
        fonts = [r for r in rep.rows if r["check"] == "FONTS"]
        detail = fonts[0]["detail"] if fonts else ""
        check("FONTS FAILs on index.html's remote stylesheet <link>, whatever its host text",
              status(rep, "FONTS") == "FAIL" and "rsms.me/inter/inter.css" in detail, str(fonts))
        check("...on a remote <link rel=preload as=font> (any case)", "cdn.example.com/a.woff2" in detail, detail)
        check("...on a remote @font-face src in an inline <style> block of index.html", "inline.woff2" in detail, detail)
        check("...and on a remote @import in a stylesheet", "inter-ui@3.19.3/inter.css" in detail, detail)
        with open(index_copy, "w", encoding="utf-8") as f:
            f.write(shipped_index)
        os.unlink(os.path.join(copy, "imported.css"))
        rep = AC.run({}, set(), frontend_src=copy)
        check("...and FONTS passes again once the copy is restored", status(rep, "FONTS") == "PASS",
              str([(r["check"], r["detail"]) for r in rep.rows if r["check"] == "FONTS"]))
        with open(os.path.join(copy, "planted.css"), "w", encoding="utf-8") as f:
            f.write('@font-face { font-family: "Planted"; src: url("https://fonts.gstatic.example/planted.woff2") format("woff2"); }\n')
        rep = AC.run({}, set(), frontend_src=copy)
        fonts = [r for r in rep.rows if r["check"] == "FONTS"]
        check("FONTS FAILs on a remote @font-face src, naming it", status(rep, "FONTS") == "FAIL"
              and "planted.woff2" in (fonts[0]["detail"] if fonts else ""), str(fonts))
        os.unlink(os.path.join(copy, "planted.css"))
        victim = os.path.join(copy, "assets", "fonts", "ibm-plex-sans-arabic-arabic-400-normal.woff2")
        with open(victim, "ab") as f:
            f.write(b"\0")
        rep = AC.run({}, set(), frontend_src=copy)
        fonts = [r for r in rep.rows if r["check"] == "FONTS"]
        check("FONTS FAILs on a bundled font whose bytes no longer match the manifest's sha256",
              status(rep, "FONTS") == "FAIL" and "sha256" in (fonts[0]["detail"] if fonts else ""), str(fonts))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rep = AC.run({}, set())
    check("...and the repository's own fonts are untouched (FONTS passes on the real tree)", status(rep, "FONTS") == "PASS", "")

    # Theme S (F1): the S3 document store's credentials (lane f; its plants sit after the CONNECTORS plant).
    check("DMS_S3_CREDENTIALS is reported and PASSes on the shipped defaults (filesystem store)",
          status(rep, "DMS_S3_CREDENTIALS") == "PASS", "")
    for env_, want in ((({"HELIX_DMS_STORE": "s3"}), "PASS"),
                       ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
                         "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI": "/v2/credentials/abc"}, "PASS"),
                       ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
                         "AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://127.0.0.1:51679/creds"}, "PASS"),
                       ({"HELIX_DMS_STORE": "s3", "HELIX_DMS_S3_CREDENTIALS": "task-role",
                         "AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://169.254.169.254/latest/meta-data/"}, "FAIL")):
        check(f"DMS_S3_CREDENTIALS is {want} on {', '.join(f'{k}={v}' for k, v in env_.items())}",
              status(AC.run(env_, set()), "DMS_S3_CREDENTIALS") == want, "")
    st_rows = [r for r in AC.run({"HELIX_DMS_STORE": "s3"}, set()).rows if r["check"] == "DMS_S3_CREDENTIALS"]
    check("...static keys carry the NOTE that they belong in secrets",
          bool(st_rows) and "NOTE" in st_rows[0]["detail"], str(st_rows))

    print("\n-- 3. the AI-BOM --")
    bom = ai_bom.build()
    text = json.dumps(bom)
    keys = {c["key"] for c in bom["capabilities"]}
    check("every governed capability is listed, E3's doc-translation and document-qa among them",
          {"doc-intel", "policy-answer", "doc-translation", "document-qa"} <= keys and len(keys) >= 20, str(sorted(keys)))
    check("...with the human gate that decides its output (doc-translation -> DocumentTranslation)",
          any(c["key"] == "doc-translation" and c.get("humanGate") == "DocumentTranslation" for c in bom["capabilities"]), "")
    ids_in_cassettes = set()
    for d, _, files in os.walk(os.path.join(ROOT, "cassettes")):
        for f in files:
            if f.endswith(".json"):
                src = (json.load(open(os.path.join(d, f), encoding="utf-8")).get("source") or {})
                if src.get("model"):
                    ids_in_cassettes.add(src["model"])
    check("models are listed by LABEL only: no cassette header's model identifier appears in the AI-BOM",
          ids_in_cassettes and not any(m in text for m in ids_in_cassettes) and all("label" in m for m in bom["models"]),
          str(ids_in_cassettes))
    norm = open(os.path.join(ROOT, "helix-common/src/main/java/com/helix/common/llm/PromptNormaliser.java")).read()
    ver = re.search(r'VERSION\s*=\s*"([^"]+)"', norm).group(1)
    check("the prompt-normaliser version is the one the code declares", bom["prompts"]["normaliserVersion"] == ver,
          f"{bom['prompts']['normaliserVersion']} vs {ver}")
    sites = {s["file"]: s for s in bom["prompts"]["sites"]}
    check("every prompt site exists, carries a sha256 and the capabilities it names (the E3 sites included)",
          all(os.path.exists(os.path.join(ROOT, f)) and len(s["sha256"]) == 64 for f, s in sites.items())
          and "doc-translation" in (sites.get("origination-service/src/main/java/com/helix/origination/service/CrossLingualService.java") or {}).get("capabilities", [])
          and "document-qa" in (sites.get("decision-service/src/main/java/com/helix/decision/service/DealDocumentQaService.java") or {}).get("capabilities", []),
          str(list(sites)[:4]))
    # u5c-module-9: the Auto-scoring module's prompts (what its adapter sends a bank-hosted model) are hashed too
    mp = bom.get("modulePrompts") or []
    check("every Auto-scoring module prompt file exists with a sha256, Call B's prompts.py among them",
          bool(mp) and all(os.path.exists(os.path.join(ROOT, m["file"])) and re.fullmatch(r"[0-9a-f]{64}", m["sha256"] or "")
                           for m in mp)
          and "modules/autoscoring/assessment/prompts.py" in {m["file"] for m in mp}, str(mp)[:300])
    check("each committed cassette set's provenance (origin, provider kind, normaliser, note) is recorded",
          bom["cassettes"] and all(c.get("origin") and c.get("normaliser") == ver and c.get("note") for c in bom["cassettes"]),
          json.dumps(bom["cassettes"][:1])[:300])
    check("the no-learning statement is part of the AI-BOM", "No autonomous learning" in bom.get("learning", ""), "")
    # Week U5 (lane d): the bundled retrieval embedder is listed, and its sha256 is the resource's and the Java pin's.
    bundled = [e for e in bom.get("embedders", []) if e.get("provider") == "bundled"]
    lex_path = os.path.join(ROOT, "decision-service/src/main/resources/retrieval/concept-lexicon-v1.json")
    lex_sha = hashlib.sha256(open(lex_path, "rb").read()).hexdigest() if os.path.exists(lex_path) else None
    pin_src = open(os.path.join(ROOT, "decision-service/src/main/java/com/helix/decision/retrieval/ConceptHashEmbedder.java")).read()
    pin = re.search(r'LEXICON_SHA256\s*=\s*"([0-9a-f]{64})"', pin_src)
    check("the bundled retrieval embedder is listed by label, its sha256 equal to the resource's and to the Java pin",
          len(bundled) == 1 and bundled[0].get("label") and lex_sha and bundled[0].get("sha256") == lex_sha
          and pin and pin.group(1) == lex_sha, f"{bundled} resource={lex_sha} pin={pin.group(1) if pin else None}")
    lex_label = (json.load(open(lex_path, encoding="utf-8")) if os.path.exists(lex_path) else {}).get("label")
    seed_src = open(os.path.join(ROOT, "helix-common/src/main/java/com/helix/common/retrieval/HybridRetrievalPolicy.java")).read()
    seed_label = re.search(r'embedder\.put\("label",\s*"([^"]+)"\)', seed_src)
    check("...its label is the lexicon's own label and the label HybridRetrievalPolicy seeds (the record governs that"
          " embedder)", bundled and lex_label and bundled[0].get("label") == lex_label
          and seed_label and seed_label.group(1) == lex_label,
          f"bom={bundled[0].get('label') if bundled else None} lexicon={lex_label} seed={seed_label.group(1) if seed_label else None}")
    committed = os.path.join(ROOT, "sbom/helix-ai-bom.json")
    c_emb = (json.load(open(committed, encoding="utf-8")) if os.path.exists(committed) else {}).get("embedders")
    check("...and the COMMITTED sbom/helix-ai-bom.json lists the same embedders (regenerate with scripts/build_sbom.py)",
          c_emb == bom.get("embedders"), f"committed={c_emb} generated={bom.get('embedders')}")

    print("\n-- 4. the frontend SBOM --")
    fe = build_sbom.frontend_bom()
    lock = json.load(open(os.path.join(ROOT, "frontend", "package-lock.json")))
    versioned = [p for k, p in (lock.get("packages") or {}).items() if k and p.get("version")]
    libs = [c for c in fe["components"] if c["type"] == "library"]
    check("CycloneDX 1.5 from package-lock.json: one library component per versioned package, each with a purl",
          fe["bomFormat"] == "CycloneDX" and fe["specVersion"] == "1.5" and len(libs) == len(versioned)
          and all(c["purl"].startswith("pkg:npm/") for c in libs), f"{len(libs)} vs {len(versioned)}")
    check("...react is in it as a required (runtime) dependency", any(c["name"] == "react" and c["scope"] == "required"
          for c in libs), "")
    # Theme O week 4: every bundled font is a `file` component carrying the manifest's sha256 and licence.
    fman = json.load(open(build_sbom.FONTS_MANIFEST, encoding="utf-8"))
    ffiles = {f["file"]: f for f in fman.get("files") or []}
    fcomps = {c["name"]: c for c in fe["components"] if c["type"] == "file"}
    check("...every bundled font (fonts-manifest.json) is a file component, and nothing else is",
          set(fcomps) == set(ffiles) and len(fcomps) > 0
          and len(fe["components"]) == len(libs) + len(fcomps), f"{sorted(set(ffiles) ^ set(fcomps))}")
    on_disk = {}
    for n in ffiles:
        fp = os.path.join(os.path.dirname(build_sbom.FONTS_MANIFEST), n)
        on_disk[n] = hashlib.sha256(open(fp, "rb").read()).hexdigest() if os.path.exists(fp) else None
    check("...each with the file's own sha256 (recomputed from the bytes) and its licence by name, and no purl",
          all(c.get("hashes") == [{"alg": "SHA-256", "content": on_disk[n]}]
              and c.get("licenses") == [{"license": {"name": ffiles[n]["licence"]}}] and "purl" not in c
              for n, c in fcomps.items()), "")
    check("...a version only where the manifest states one (NOT STATED is left out, never guessed)",
          all(("version" in c) == (ffiles[n].get("version") not in (None, "NOT STATED")) for n, c in fcomps.items()), "")
    planted = build_sbom.font_components(os.path.join(ROOT, "no-such-manifest.json"))
    check("...a missing manifest yields no font components (never an invented one)", planted == [], str(planted))

    print("\n-- 5. the Maven SBOM plugin and the committed BOMs --")
    pom = open(os.path.join(ROOT, "pom.xml")).read()
    pm = re.search(r"<pluginManagement>(.*?)</pluginManagement>", pom, re.S)
    outside = re.sub(r"<pluginManagement>.*?</pluginManagement>", "", pom, flags=re.S)
    check("the root pom manages the CycloneDX plugin and never binds it to a phase",
          pm and "cyclonedx-maven-plugin" in pm.group(1) and "cyclonedx-maven-plugin" not in outside, "")
    for f, kind in (("sbom/helix-maven.cdx.json", "CycloneDX"), ("sbom/helix-frontend.cdx.json", "CycloneDX"),
                    ("sbom/helix-ai-bom.json", "Helix-AI-BOM")):
        p = os.path.join(ROOT, f)
        ok = os.path.exists(p)
        doc = json.load(open(p)) if ok else {}
        check(f"{f} is committed and parses ({kind})", ok and doc.get("bomFormat") == kind, str(doc.get("bomFormat")))
    mv = json.load(open(os.path.join(ROOT, "sbom/helix-maven.cdx.json"))) if os.path.exists(os.path.join(ROOT, "sbom/helix-maven.cdx.json")) else {}
    check("...the reactor SBOM lists the framework and library components (spring-boot, pdfbox, helix-common)",
          {"spring-boot", "pdfbox"} <= {c.get("name") for c in mv.get("components") or []}, str(len(mv.get("components") or [])))

    print("\n-- 6. the deployment guide --")
    doc = open(os.path.join(ROOT, "docs/DEPLOYMENT-AIR-GAPPED.md")).read() if os.path.exists(
        os.path.join(ROOT, "docs/DEPLOYMENT-AIR-GAPPED.md")) else ""
    for needle in ("No outbound calls by default", "local open-weight model behind the one LLM boundary", "GPU sizing",
                   "assumptions", "Offline build", "docker save", "SBOM and AI-BOM", "Startup self-check",
                   "HELIX_LLM_EGRESS_ALLOWED_HOSTS"):
        check(f"docs/DEPLOYMENT-AIR-GAPPED.md states '{needle}'", needle in doc, "")

    print(f"\n== e2e_airgap_check: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
