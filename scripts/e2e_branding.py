#!/usr/bin/env python3
"""
Branding — e2e (Theme N; through the gateway).

  1. With no active BRANDING, the open pre-login GET /config/api/security/mode carries no `branding` key (the answer is
     what it was before branding existed).
  2. The validator refuses, 400 naming the field, at submit: a key other than DEFAULT, an unknown field, a blank or
     markup product name, a remote address in a text field, a non-#rrggbb colour, an unknown token, every provenance lane
     (ai / ai-soft / human / human-soft / det / det-soft), text contrast below WCAG AA (naming the pair and its ratio),
     an SVG logo, a linked (https) logo, a PNG declared as JPEG, a logo over 8 KB, a logo outside 16-256 px, a logo
     without alt text. Nothing refused reaches the approval queue.
  3. Maker-checker: the maker cannot approve their own record (403); until a second person approves, the pre-login
     answer still has no branding; once approved it carries exactly the validated presentation fields (product name,
     tagline, palette, stored logo, version).
  4. Retiring (active: false, again maker-checker) removes `branding` from the pre-login answer.
  5. With --ui (or HELIX_BRANDING_UI=1), frontend/e2e/branding_ui.mjs checks the applied tokens, brand mark, sign-in
     page and title in a browser against a running Vite.
Everything is retired at the end, whatever happened.
"""
import base64
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080").rstrip("/")
MAKER, CHECKER = "master.maker", "master.checker"
PASS, FAIL = 0, 0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def call(method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(GW + path, data=data, method=method)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    if actor:
        r.add_header("X-Actor", actor)
    try:
        with OPENER.open(r, timeout=30) as resp:
            t = resp.read().decode()
            return resp.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(t)
        except Exception:
            return e.code, {"message": t}


def png(w, h, noise=False):
    from PIL import Image
    import random
    img = Image.new("RGB", (w, h), (122, 31, 61))
    if noise:
        rnd = random.Random(7)
        img.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(w * h)])
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def uri(kind, raw):
    return f"data:image/{kind};base64," + base64.b64encode(raw).decode()


def mode():
    s, b = call("GET", "/config/api/security/mode")
    return s, b or {}


def pending_branding():
    s, rows = call("GET", "/config/api/masters/queue/pending")
    return [r for r in (rows or []) if str(r.get("masterType")).upper() == "BRANDING"]


def approve(payload, comment="e2e_branding"):
    s, rec = call("POST", "/config/api/masters/BRANDING", {"recordKey": "DEFAULT", "payload": payload, "comment": comment}, MAKER)
    if s != 200:
        return s, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", None, CHECKER)


def retire():
    s, cur = call("GET", "/config/api/masters/BRANDING/DEFAULT")
    if s == 200 and (cur or {}).get("payload", {}).get("active") is not False:
        p = dict(cur["payload"], active=False)
        approve(p, "e2e_branding: retire")


GOOD_LOGO = uri("png", png(64, 64))
GOOD = {"productName": "Gulf Credit Studio", "tagline": "Governed wholesale credit",
        "palette": {"ocean-8": "#7a1f3d", "ocean-7": "#5c1730", "brand-deep": "#3b0f20", "accent-ink": "#6b1b36",
                    "accent-quiet": "#f7e9ee"},
        "logo": {"dataUri": GOOD_LOGO, "alt": "Gulf Credit Studio logo"}}

try:
    s, _b = call("GET", "/config/actuator/health")
    if s != 200:
        print(f"  ERROR the stack is not up (HTTP {s})")
        FAIL += 1
        raise SystemExit
    retire()   # a leftover from an interrupted run

    print("== 1. no active branding: the pre-login answer is unchanged")
    s, m = mode()
    check("GET /config/api/security/mode is open and carries no branding key", s == 200 and "branding" not in m, m)
    check("... and only its pre-existing keys", set(m) <= {"mode", "oidc", "ldap", "secured", "oidcClient"}, sorted(m))

    print("== 2. the validator")
    before = len(pending_branding())
    cases = [
        ("a record key other than DEFAULT", "OTHER", {"productName": "X"}, "record key must be DEFAULT"),
        ("an unknown field", "DEFAULT", {"productName": "X", "css": "body{}"}, "'css' is not a branding field"),
        ("a blank product name", "DEFAULT", {"productName": " "}, "productName is required"),
        ("markup in the product name", "DEFAULT", {"productName": "<b>Bank</b>"}, "may not contain < or >"),
        ("a remote address in the tagline", "DEFAULT", {"productName": "Bank", "tagline": "see https://evil.example"},
         "never linked"),
        ("a style reference in the product name", "DEFAULT", {"productName": "url(x)"}, "never linked"),
        ("a direction override in the product name", "DEFAULT", {"productName": "Bank\u202eknaB"},
         "invisible formatting characters"),
        ("a colour that is not #rrggbb", "DEFAULT", {"productName": "Bank", "palette": {"ink": "red"}}, "#rrggbb"),
        ("an unknown token", "DEFAULT", {"productName": "Bank", "palette": {"font": "#000000"}}, "is not brandable"),
        ("ink below AA on the page (names the pair and ratio)", "DEFAULT",
         {"productName": "Bank", "palette": {"ink": "#aaaaaa"}}, "ink on page is 2."),
        ("white on a pale accent below AA", "DEFAULT", {"productName": "Bank", "palette": {"ocean-8": "#9fd3c7"}},
         "white on ocean-8"),
        ("an SVG logo", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": "data:image/svg+xml;base64,PHN2Zy8+", "alt": "a"}},
         "SVG is not accepted"),
        ("a linked logo", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": "https://cdn.example/logo.png", "alt": "a"}},
         "never linked from another address"),
        ("a PNG declared as JPEG", "DEFAULT",
         {"productName": "Bank", "logo": {"dataUri": "data:image/jpeg;base64," + GOOD_LOGO.split(",", 1)[1], "alt": "a"}},
         "declared image/jpeg but its bytes are png"),
        ("a logo over 8 KB", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": uri("png", png(200, 200, True)), "alt": "a"}},
         "the limit is 8192"),
        ("a logo larger than 256 px", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": uri("png", png(300, 20)), "alt": "a"}},
         "each side must be 16"),
        ("a logo smaller than 16 px", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": uri("png", png(8, 8)), "alt": "a"}},
         "each side must be 16"),
        ("a logo with no alt text", "DEFAULT", {"productName": "Bank", "logo": {"dataUri": GOOD_LOGO}}, "logo.alt is required"),
    ]
    for lane in ("ai", "ai-soft", "human", "human-soft", "det", "det-soft", "--ai"):
        cases.append((f"the provenance lane '{lane}'", "DEFAULT", {"productName": "Bank", "palette": {lane: "#000000"}},
                      "provenance lane"))
    for name, key, payload, needle in cases:
        s, b = call("POST", "/config/api/masters/BRANDING", {"recordKey": key, "payload": payload}, MAKER)
        check(f"refused 400: {name}", s == 400 and needle in (b or {}).get("message", ""), f"{s} {b}")
    check("nothing refused reached the approval queue", len(pending_branding()) == before, len(pending_branding()))

    print("== 3. maker-checker")
    s, rec = call("POST", "/config/api/masters/BRANDING", {"recordKey": "DEFAULT", "payload": GOOD, "comment": "e2e"}, MAKER)
    check("a valid branding is accepted into the queue (PENDING_APPROVAL)",
          s == 200 and (rec or {}).get("status") == "PENDING_APPROVAL", f"{s} {rec}")
    rid = (rec or {}).get("id")
    s, b = call("POST", f"/config/api/masters/records/{rid}/approve", None, MAKER)
    check("the maker cannot approve their own branding (403)", s == 403, f"{s} {b}")
    s, m = mode()
    check("while pending, the pre-login answer still carries no branding", "branding" not in m, m)
    s, b = call("POST", f"/config/api/masters/records/{rid}/approve", None, CHECKER)
    check("a second person approves it", s == 200 and (b or {}).get("status") == "ACTIVE", f"{s} {b}")
    s, m = mode()
    br = m.get("branding") or {}
    check("once approved, the open pre-login answer carries the branding",
          br.get("productName") == GOOD["productName"] and br.get("tagline") == GOOD["tagline"]
          and br.get("palette") == GOOD["palette"] and (br.get("logo") or {}).get("dataUri") == GOOD_LOGO
          and isinstance(br.get("version"), int), br)
    check("... only the presentation fields (no maker, checker or comment)",
          set(br) <= {"productName", "tagline", "palette", "logo", "version"}, sorted(br))
    check("the mode keys themselves are unchanged", {k for k in m if k != "branding"} <= {"mode", "oidc", "ldap", "secured", "oidcClient"}, sorted(m))

    print("== 4. retiring")
    s, cur = call("GET", "/config/api/masters/BRANDING/DEFAULT")
    s, b = approve(dict(cur["payload"], active=False), "e2e_branding: retire")
    check("active: false is approved by a second person", s == 200, f"{s} {b}")
    s, m = mode()
    check("retired: the pre-login answer carries no branding again", "branding" not in m, m)
    if "--ui" in sys.argv or os.environ.get("HELIX_BRANDING_UI") == "1":
        print("== 5. the browser check (frontend/e2e/branding_ui.mjs)")
        r = subprocess.run(["node", str(ROOT / "frontend" / "e2e" / "branding_ui.mjs")], capture_output=True, text=True,
                           cwd=str(ROOT / "frontend"), timeout=600)
        print(r.stdout[-4000:])
        check("branding_ui.mjs passed", r.returncode == 0, r.stderr[-800:])

except SystemExit:
    pass
finally:
    try:
        retire()
    except Exception as e:
        print(f"  WARN could not retire the branding: {e}")

print(f"\nbranding e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
