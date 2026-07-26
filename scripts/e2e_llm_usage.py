#!/usr/bin/env python3
"""
LLM configuration (admin surface) + per-capability token-usage ledger — e2e (round-4 Wave 4G).

Two governed features, both hanging off the single {@code LlmClient.complete(...)} chokepoint:

  A. LLM CONFIG is an admin-editable master ({@code LLM_CONFIG}), surfaced masked at
     {@code /config/api/governance/llm/config}. The API key is WRITE-ONLY: the GET reports only
     whether one is set ({@code apiKeySet}) and NEVER returns the key; a PUT with a blank apiKey
     keeps the stored one. Provider {@code none} (the seeded default) keeps every capability on its
     deterministic path — this test never switches a live provider on, so the shared regression
     stack stays byte-identical.

  B. TOKEN USAGE is logged for EVERY capability call ("tokens taken by each agent for every task
     performed"). One {@code llm_usage} row per call — capability ("agent"), subjectRef ("task"),
     model, prompt/completion/total tokens, latency — recorded fail-soft at the chokepoint, whether
     a real provider answered (tokens > 0) or the platform fell back deterministically
     (configured=false, 0 tokens). Read back at {@code /<svc>/api/llm/usage} + {@code /summary}.

Triggers a real capability (doc-intel language-normalise — fires unconditionally, no setup) and
proves a usage row lands, then proves the masking / merge / audit contract on the config surface.
Against the gateway on :8080.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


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


def must(st, b, label, ok=(200, 201)):
    if st not in ok:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


# ------------------------------------------------------------------ A. config surface
print("== 1. LLM config is read masked — the API key is never returned ==")
st, cfg = call("GET", "/config/api/governance/llm/config")
cfg = must(st, cfg, "GET llm config")
check("config exposes provider", "provider" in cfg, str(cfg))
check("config exposes apiKeySet flag", "apiKeySet" in cfg, str(cfg))
check("config NEVER returns the api key", "apiKey" not in cfg, str(list(cfg)))
seeded_provider = cfg.get("provider")
check("seeded provider is 'none' (byte-identical deterministic default)", seeded_provider == "none", str(seeded_provider))

print("== 2. Writing an API key sets apiKeySet but the key is still never returned ==")
st, saved = call("PUT", "/config/api/governance/llm/config",
                 {"provider": "none", "model": "e2e-probe-model", "timeoutMs": 15000,
                  "apiKey": "sk-e2e-secret-should-never-echo"}, actor="llm.admin")
saved = must(st, saved, "PUT llm config with key")
check("PUT response is masked (no apiKey)", "apiKey" not in saved, str(list(saved)))
check("apiKeySet is now true", saved.get("apiKeySet") is True, str(saved))
check("non-secret field persisted (model)", saved.get("model") == "e2e-probe-model", str(saved))
check("provider stayed 'none' (no live provider switched on)", saved.get("provider") == "none", str(saved))
# The secret must not surface anywhere in the returned document.
check("secret value absent from the whole masked payload",
      "sk-e2e-secret-should-never-echo" not in json.dumps(saved), "leak!")

print("== 2b. The key never leaks via the GENERIC Master-Data API (stored encrypted at rest) ==")
# LLM_CONFIG is served by the same generic /api/masters engine as every other master; the key must
# be stored ENCRYPTED so this path (and its /history) can only ever return ciphertext, not the secret.
st, raw = call("GET", "/config/api/masters/LLM_CONFIG")
raw = must(st, raw, "generic master read")
blob = json.dumps(raw)
check("generic master API does NOT return the plaintext api key",
      "sk-e2e-secret-should-never-echo" not in blob, "PLAINTEXT KEY LEAK via /api/masters")
st, hist = call("GET", "/config/api/masters/LLM_CONFIG/DEFAULT/history")
# history may or may not be exposed; only assert when it is
if st == 200 and hist is not None:
    check("master history does NOT return the plaintext api key",
          "sk-e2e-secret-should-never-echo" not in json.dumps(hist), "PLAINTEXT KEY LEAK via /history")

print("== 3. A blank apiKey on a later save KEEPS the stored key (merge semantics) ==")
st, saved2 = call("PUT", "/config/api/governance/llm/config",
                  {"provider": "none", "model": "e2e-probe-model-2", "apiKey": ""}, actor="llm.admin")
saved2 = must(st, saved2, "PUT llm config blank key")
check("blank apiKey kept the stored key (apiKeySet still true)", saved2.get("apiKeySet") is True, str(saved2))
check("other field still updated alongside the kept key", saved2.get("model") == "e2e-probe-model-2", str(saved2))

print("== 4. The config write is audited as a HUMAN action ==")
st, ev = call("GET", "/config/api/audit/subject?type=LlmConfig&id=DEFAULT")
ev = must(st, ev, "audit for LlmConfig")
updates = [e for e in (ev or []) if e.get("eventType") == "LLM_CONFIG_UPDATED"]
check("an LLM_CONFIG_UPDATED audit event exists", len(updates) >= 1, str(ev)[:200])
check("the config write is attributed to a HUMAN actor",
      any(e.get("actorType") == "HUMAN" for e in updates), str(updates[:1]))

# Restore the seeded default so the shared regression stack is left clean (provider none, no probe model).
call("PUT", "/config/api/governance/llm/config", {"provider": "none", "model": "", "baseUrl": ""}, actor="llm.admin")
call("POST", "/config/api/governance/llm/cache/invalidate")

# ------------------------------------------------------------------ B. token-usage ledger
print("== 5. A capability call is logged in the token-usage ledger (every task metered) ==")
# doc-intel language-normalise fires the 'language-normalise' capability unconditionally — no setup.
st, _ = call("POST", "/origination/api/doc-intel/normalise-language",
             {"text": "borrower repaid the AED 5,000,000 facility on 12 March", "target": "LEGAL"},
             actor="analyst.user")
must(st, _, "trigger language-normalise capability")

st, rows = call("GET", "/origination/api/llm/usage?capability=language-normalise")
rows = must(st, rows, "usage by capability")
check("the triggered capability produced a usage row", isinstance(rows, list) and len(rows) >= 1, str(rows)[:200])
if rows:
    row = rows[0]
    check("the row is tagged with the capability ('agent')", row.get("capability") == "language-normalise", str(row))
    check("the row records the owning service", bool(row.get("service")), str(row))
    check("the row carries token counts (0 on the deterministic default path)",
          all(k in row for k in ("promptTokens", "completionTokens", "totalTokens")), str(row))
    check("provider=none default logs a not-configured, zero-token row",
          row.get("configured") is False and row.get("totalTokens") == 0, str(row))
    check("the row is timestamped", bool(row.get("occurredAt")), str(row))

print("== 6. The per-service summary aggregates tokens per capability ('agent') ==")
st, summ = call("GET", "/origination/api/llm/usage/summary")
summ = must(st, summ, "usage summary")
check("summary reports an overall call count", isinstance(summ.get("calls"), int) and summ["calls"] >= 1, str(summ)[:200])
check("summary reports overall token totals", "totalTokens" in summ, str(list(summ)))
caps = {c.get("capability"): c for c in (summ.get("byCapability") or [])}
check("summary breaks usage down per capability", "language-normalise" in caps, str(list(caps)))
check("the per-capability roll-up has a call count",
      caps.get("language-normalise", {}).get("calls", 0) >= 1, str(caps.get("language-normalise")))

print("== 7. The usage ledger is auto-present in every service (helix-common) ==")
for svc in ("decision", "risk", "counterparty", "portfolio", "copilot"):
    st, s = call("GET", f"/{svc}/api/llm/usage/summary")
    check(f"{svc}-service exposes the usage ledger", st == 200 and isinstance(s, dict), f"HTTP {st}")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
