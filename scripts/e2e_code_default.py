#!/usr/bin/env python3
"""
CODE_VALUE per-value default + single-option resolution — e2e (round-4 Wave 4F).

Two dropdown conveniences hinge on the CODE_VALUE resolver:
  1. An admin can mark ONE value in a domain as the DEFAULT (payload `default:true`); the resolver
     surfaces it as `isDefault` so the UI (CodeSelect) pre-selects it when the field is empty.
  2. A domain with a single value resolves to exactly one option, so the UI (Select/CodeSelect)
     auto-fills it — no one-item list to open (the conditional-dropdown-narrowed-to-one case).

Proves the resolver contract (the UI behaviours themselves are covered by tsc/build):
  - Authoring a CODE_VALUE (maker-checker) with one value flagged default → GET /code-values/{domain}
    returns that value with isDefault true and the others without it.
  - A single-value domain resolves to exactly one option (the data precondition for auto-fill).

Self-contained (bespoke demo domains). Against the gateway on :8080.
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


def author_domain(domain, values):
    st, rec = call("POST", "/config/api/masters/CODE_VALUE",
                   {"recordKey": domain, "payload": {"label": domain, "values": values}}, actor="config.admin")
    rec = must(st, rec, f"propose {domain}")
    st2, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    must(st2, _, f"approve {domain}")


print("== 1. A value marked default is surfaced as isDefault ==")
author_domain("E2E_DEFAULT_DEMO", [
    {"code": "A", "label": "Alpha", "sortOrder": 1},
    {"code": "B", "label": "Beta", "sortOrder": 2, "default": True},
    {"code": "C", "label": "Gamma", "sortOrder": 3},
])
st, cs = call("GET", "/config/api/code-values/E2E_DEFAULT_DEMO")
cs = must(st, cs, "resolve E2E_DEFAULT_DEMO")
byc = {v["code"]: v for v in (cs.get("values") or [])}
check("all three values resolved", len(byc) == 3, str(list(byc)))
check("the flagged value is isDefault=true", byc.get("B", {}).get("isDefault") is True, str(byc.get("B")))
check("non-default values are not isDefault", not byc.get("A", {}).get("isDefault") and not byc.get("C", {}).get("isDefault"),
      str([byc.get("A"), byc.get("C")]))

print("== 2. A single-value domain resolves to exactly one option (auto-fill precondition) ==")
author_domain("E2E_SINGLE_DEMO", [{"code": "ONLY", "label": "Only option", "sortOrder": 1}])
st, cs2 = call("GET", "/config/api/code-values/E2E_SINGLE_DEMO")
cs2 = must(st, cs2, "resolve E2E_SINGLE_DEMO")
check("single-value domain resolves to exactly one option", len(cs2.get("values") or []) == 1, str(cs2.get("values")))

print("== 3. Default is optional — a domain with no default surfaces none ==")
check("no value in the single-option domain is flagged default",
      not any(v.get("isDefault") for v in (cs2.get("values") or [])), str(cs2.get("values")))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
