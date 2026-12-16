#!/usr/bin/env python3
"""
LLM endpoint TLS-trust + visible-degrade — e2e.

Context: doc-intel extraction calls a configurable LLM through the user's corporate proxy. When
the LLM endpoint's TLS certificate chains to a corporate/root CA that is NOT in the JVM truststore,
the handshake fails. Extraction is FAIL-SOFT, so it still returns HTTP 200 with the deterministic
parser's fields — but historically the AI degrade was invisible, so the user just saw plain fields.
This suite proves the two governed fixes hold end-to-end through the gateway:

  A. VISIBLE DEGRADE — with provider=none (no external model), extraction still returns HTTP 200
     with deterministic fields (the parser is authoritative and always runs) AND the response now
     carries an advisory signal aiStatus=DISABLED + aiNote, so the UI can surface the state instead
     of a silent plain-fields result. The LLM is never a hard dependency. The fixture document is
     filename-only, so its fields are SYNTHETIC placeholders (model doc-intel-synthetic, null
     confidences, overallConfidence null) — asserted as such, never as readings.

  B. RUNTIME CA-TRUST KEYS ACCEPTED — the new CA-trust keys (caBundle, trustStore,
     trustStorePassword, insecureSkipVerify) are accepted by the LLM_CONFIG admin master PUT without
     error, and the config remains intact (provider still none, insecure default OFF). This lets an
     operator point Helix at a corporate CA at runtime — no truststore surgery, no restart.

This suite is LIGHTWEIGHT and drives the ALREADY-RUNNING gateway on :8080 (the coordinator starts
the stack). It does NOT start services or bind ports itself. It sets provider=none via the LLM
admin master for the duration of the test and RESTORES the original config in a finally block —
including CLEARING the CA-trust fields it set, so it leaves no junk in the shared LLM_CONFIG master.
Secrets stay write-only: the stored apiKey is preserved (a blank apiKey on the PUT keeps it), and
trustStorePassword is never returned by the masked GET.

The config-service `LlmConfigController` whitelist persists the CA-trust keys (caBundle, trustStore,
insecureSkipVerify) and returns them (non-secret) on the masked GET, with trustStorePassword
write-only; this suite asserts that round-trip AND that trustStorePassword never leaks.

Registered in run_regression; also runnable standalone:  python3 scripts/e2e_llm_tls.py
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Services that host an LLM cache-invalidate endpoint (mirrors the frontend fan-out).
LLM_SERVICES = ["origination", "config", "decision", "risk", "counterparty", "portfolio", "copilot"]


def call(method, path, body=None, actor="config.admin"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def invalidate_llm_caches():
    """Drop every service's cached effective LLM config so a master change is live at once."""
    for s in LLM_SERVICES:
        call("POST", f"/{s}/api/governance/llm/cache/invalidate")


def set_llm_config(payload):
    """PUT the LLM_CONFIG admin master and fan a cache-invalidate across services."""
    st, out = call("PUT", "/config/api/governance/llm/config", payload, actor="tls.e2e.admin")
    invalidate_llm_caches()
    return st, out


# ---------------------------------------------------------------- save current config for restore
st, current = call("GET", "/config/api/governance/llm/config")
current = must(st, current, "GET current LLM config")
ORIGINAL = {
    "provider": current.get("provider", "none"),
    "baseUrl": current.get("baseUrl", ""),
    "model": current.get("model", ""),
    "timeoutMs": current.get("timeoutMs", 20000),
    "maxTokens": current.get("maxTokens", 1024),
    "temperature": current.get("temperature", 0.2),
    "anthropicVersion": current.get("anthropicVersion", "2023-06-01"),
    "azureApiVersion": current.get("azureApiVersion", "2024-02-15-preview"),
    "capabilityModels": current.get("capabilityModels", {}),
    # CA-trust fields are non-secret and ARE returned by the masked GET, so capture them and restore
    # (clearing) whatever this suite writes — on a clean stack these are "" / False.
    "caBundle": current.get("caBundle", ""),
    "trustStore": current.get("trustStore", ""),
    "insecureSkipVerify": bool(current.get("insecureSkipVerify", False)),
    # apiKey is write-only (never returned); omitting it on the restore PUT keeps the stored key.
    # trustStorePassword is likewise write-only; a blank value is kept-on-blank (harmless once the
    # caBundle/trustStore it would unlock are cleared above).
    "trustStorePassword": "",
}


def make_doc():
    """Create an application + a FINANCIAL_STATEMENT document (filename-only quick path); return docId."""
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": 1, "counterpartyRef": "CP-TLS-E2E", "counterpartyName": "Meridian TLS Test Ltd",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 500_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": 400_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "create application")["reference"]
    st, doc = call("POST", f"/origination/api/applications/{ref}/documents",
                   {"fileName": "tls_test_financials_FY24.pdf", "declaredType": "FINANCIAL_STATEMENT"},
                   actor="analyst.user")
    doc = must(st, doc, "create document")
    return doc["id"]


def main():
    print(f"== e2e_llm_tls: gateway {GW} · original provider={ORIGINAL['provider']} ==")

    # ---- Phase A: provider=none → deterministic fields + VISIBLE aiStatus=DISABLED ----
    print("\n== A. provider=none — extraction returns deterministic fields; degrade is VISIBLE (aiStatus=DISABLED) ==")
    st, _ = set_llm_config({"provider": "none"})
    check("A: LLM_CONFIG set to provider=none (accepted)", st == 200, f"HTTP {st}")

    doc_id = make_doc()
    st, ext = call("POST", f"/origination/api/doc-intel/documents/{doc_id}/extract", actor="doc.intel")
    check("A: extraction returns HTTP 200 even with no LLM (fail-soft, never a hard dependency)", st == 200, f"HTTP {st} {ext}")
    fields = (ext or {}).get("fields") or {}
    # The document is filename-only (no source text), so since 5.3.10 the deterministic path records
    # the per-type KEYS as labelled SYNTHETIC placeholders — never values at invented confidences.
    check("A: the deterministic path still returns the per-type field keys (as synthetic placeholders)",
          isinstance(fields, dict) and len(fields) > 0
          and {"reporting_period", "revenue", "ebitda", "auditor"}.issubset(set(fields.keys()))
          and all(isinstance(c, dict) and c.get("synthetic") is True and c.get("confidence") is None
                  for c in fields.values()),
          f"keys={sorted(fields.keys())}")
    check("A: extraction stays an advisory SUGGESTED record (human confirm gate intact)",
          (ext or {}).get("status") == "SUGGESTED", (ext or {}).get("status"))
    check("A: response carries advisory aiStatus=DISABLED (degrade is now VISIBLE, not silent)",
          (ext or {}).get("aiStatus") == "DISABLED", (ext or {}).get("aiStatus"))
    check("A: response carries a human-readable aiNote",
          isinstance((ext or {}).get("aiNote"), str) and (ext or {}).get("aiNote"), (ext or {}).get("aiNote"))
    check("A: a text-less document is tagged doc-intel-synthetic (no external model, nothing read)",
          (ext or {}).get("model") == "doc-intel-synthetic" and (ext or {}).get("synthetic") is True
          and (ext or {}).get("sourceStatus") == "NO_SOURCE_TEXT",
          str({k: (ext or {}).get(k) for k in ("model", "synthetic", "sourceStatus")}))
    # Absent, not zero: the response publishes null rather than a number. `"missing"` as the default
    # keeps an absent key from passing as null.
    check("A: overallConfidence is null on a synthetic extraction (never a number nobody measured)",
          (ext or {}).get("overallConfidence", "missing") is None, repr((ext or {}).get("overallConfidence", "missing")))

    # ---- Phase B: the new runtime CA-trust keys are ACCEPTED by the LLM_CONFIG master ----
    print("\n== B. runtime CA-trust keys accepted by the LLM_CONFIG master (no truststore surgery, no restart) ==")
    ca_payload = {
        "provider": "none",
        "caBundle": "/etc/ssl/corp-root-ca.pem",
        "trustStore": "/etc/ssl/corp-truststore.p12",
        "trustStorePassword": "e2e-only-not-a-real-secret",
        "insecureSkipVerify": False,
    }
    st, out = set_llm_config(ca_payload)
    check("B: LLM_CONFIG PUT with caBundle/trustStore/trustStorePassword/insecureSkipVerify accepted (HTTP 200)",
          st == 200, f"HTTP {st} {out}")

    # Config stays intact + safe: provider still none, insecure default still OFF (never flipped on by us).
    st, after = call("GET", "/config/api/governance/llm/config")
    check("B: config intact after CA-trust PUT (provider still none)", st == 200 and (after or {}).get("provider") == "none",
          f"HTTP {st} provider={(after or {}).get('provider')}")
    check("B: masked GET never leaks insecureSkipVerify=true (insecure default stays OFF)",
          (after or {}).get("insecureSkipVerify") in (None, False), (after or {}).get("insecureSkipVerify"))
    # The CA-trust keys persist + round-trip through the masked GET (non-secret), and the password
    # is reported set-but-never-returned — the secret-leakage net.
    check("B: caBundle round-trips through the masked GET (persisted, not dropped)",
          (after or {}).get("caBundle") == ca_payload["caBundle"], (after or {}).get("caBundle"))
    check("B: trustStore round-trips through the masked GET",
          (after or {}).get("trustStore") == ca_payload["trustStore"], (after or {}).get("trustStore"))
    check("B: trustStorePasswordSet reported true (a password was stored)",
          (after or {}).get("trustStorePasswordSet") is True, (after or {}).get("trustStorePasswordSet"))
    check("B: masked GET NEVER returns the raw trustStorePassword (write-only secret)",
          "trustStorePassword" not in (after or {}), "raw trustStorePassword present in GET response!")

    # An inline PEM value is also accepted (caBundle may be a path OR inline PEM text).
    st, out2 = set_llm_config({
        "provider": "none",
        "caBundle": "-----BEGIN CERTIFICATE-----\nMIIB/e2e/inline/pem/placeholder\n-----END CERTIFICATE-----\n",
        "insecureSkipVerify": False,
    })
    check("B: inline-PEM caBundle value also accepted by the master PUT", st == 200, f"HTTP {st} {out2}")

    # Re-assert fail-soft still holds with CA-trust keys present but provider=none (no LLM call made).
    doc_id2 = make_doc()
    st, ext2 = call("POST", f"/origination/api/doc-intel/documents/{doc_id2}/extract", actor="doc.intel")
    check("B: extraction still 200 + DISABLED with CA-trust keys present (provider none → no LLM call)",
          st == 200 and (ext2 or {}).get("aiStatus") == "DISABLED" and (ext2 or {}).get("status") == "SUGGESTED",
          f"HTTP {st} aiStatus={(ext2 or {}).get('aiStatus')}")


if __name__ == "__main__":
    try:
        main()
    finally:
        # Restore the coordinator's original non-secret LLM config (stored API key preserved).
        try:
            call("PUT", "/config/api/governance/llm/config", ORIGINAL, actor="tls.e2e.admin")
            invalidate_llm_caches()
            print("\n-- restored original LLM config --")
        except Exception as e:
            print(f"\n-- WARN: could not restore original LLM config: {e} --")
    print(f"\n== e2e_llm_tls: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if FAIL else 0)
