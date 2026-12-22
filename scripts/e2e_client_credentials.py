#!/usr/bin/env python3
"""
OAuth2 client credentials for third-party API clients — e2e (Theme R).

Needs the shared stack (gateway :8080, PERMISSIVE as run-all.sh ships it). Each run registers run-unique clients
(`e2e-cc-<n>-...`) on the API_CLIENT master (maker config.admin, checker config.checker) and revokes them at the end.

Proves:
  1. registration is governed: an internal-only scope (masters, rule packs, auth, governance, lifecycle doors), a
     malformed scope, a system owner, a past or over-long expiry and an unknown tier are each 400; an RM cannot
     propose; the maker cannot approve;
  2. the secret: only the named owner (a person) receives it, once, `Cache-Control: no-store`; a non-owner is 403;
     the secret never appears in the registry list, the sign-in log, the audit trail or the access report;
  3. POST /auth/token (RFC 6749 client_credentials): form-encoded only; client_secret_basic and _post both work; an
     unknown client, a wrong secret and a client with no secret are all `invalid_client` 401 with the same words; a
     scope the client was not granted is `invalid_scope` 400; the token is the ONE codec's (knd=SERVICE,
     sub=apiclient.<id>, scp, tier) and lives at most the policy's 900 s; the client-token door of config-service is
     never reachable through the gateway;
  4. the gateway enforces scope: an in-scope read is 200; an out-of-scope route, a method the scope does not
     admit, an internal-only path and a path with dot-segments are 403 SCOPE_REFUSED and never reach the service;
  5. a client never acts as a person: a person-only gate refuses it 403 even when the request also sends
     `X-Actor: <a person>` (the gateway forwards the token's subject, never the header); a header-only
     `X-Actor: apiclient.*` without a token is 401 in every posture;
  6. rotation: issuing a new secret retires the old secret and every token minted before it (401 after the
     gateway's next revocation refresh);
  7. revocation: a reason is required, a non-owner RM is 403; after it the client's token is 401 at the gateway,
     a new token is refused and a new secret is 409;
 7b. step-up on revocation: with LOGIN_POLICY listing api-client-revoke, the owner's revoke and an access
     administrator's revoke are each 403 STEP_UP_REQUIRED (nothing revoked) until the person re-authenticates; the
     policy is restored to the payload it had;
  8. expiry: a client registered to expire in ~40 s gets a token no longer than that, and after the expiry both the
     token and a new token request are refused;
  9. the rate tier: a RESTRICTED client is throttled (429 RATE_LIMITED) well before a person's default;
 10. PERMISSIVE is unchanged for the UI: a token-less request with a person's X-Actor still passes;
 11. an owner change (a new registration version naming another person, maker-checker) retires the previous owner's
     secret and every token minted under it (invalid_client, reason OWNER_CHANGED on the log; 401 at the gateway);
     the registry says AWAITING_SECRET; changing the owner back never revives the first secret; only the owner in
     force receives a fresh secret, which works once the gateway has refreshed.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080").rstrip("/")
ADMIN, CHECKER, OWNER, RM = "config.admin", "config.checker", "treasury.ops", "rm.user"
NEW_OWNER = "finance.ops"   # a second named person (TREASURY_OPS) the owner-change section hands a client to
PASSWORD = "Helix@2026"     # the seeded demo sign-in password (UserSeeder)
RUN = str(int(time.time()))[-6:]
PASS, FAIL = 0, 0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SECRETS = []


def raw(method, path, data=None, headers=None, timeout=60):
    req = urllib.request.Request(GW + path, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read().decode(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), dict(e.headers)


def call(method, path, body=None, actor=None, token=None, headers=None):
    h = {"Content-Type": "application/json"}
    if actor is not None:
        h["X-Actor"] = actor
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    st, txt, hd = raw(method, path, json.dumps(body).encode() if body is not None else None, h)
    try:
        return st, (json.loads(txt) if txt else None), hd
    except Exception:
        return st, txt, hd


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        sys.exit(1)
    return b


def msg(b):
    return str(b.get("message") or b.get("error_description") or b.get("error") or b) if isinstance(b, dict) else str(b)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def register(cid, scopes, tier="STANDARD", owner=OWNER, expires=None, maker=ADMIN, checker=CHECKER):
    payload = {"name": f"E2E client {cid}", "owner": owner, "scopes": scopes, "rateTier": tier,
               "expiresAt": expires or iso(datetime.now(timezone.utc) + timedelta(days=30)),
               "purpose": "e2e client-credentials suite"}
    st, rec, _ = call("POST", "/config/api/masters/API_CLIENT", {"recordKey": cid, "payload": payload}, actor=maker)
    if checker is None:
        return st, rec
    rec = must(st, rec, f"propose {cid}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)[:2], f"approve {cid}")
    return st, rec


def issue(cid, actor=OWNER):
    st, b, hd = call("POST", f"/config/api/api-clients/{cid}/secret", actor=actor)
    if st == 200 and isinstance(b, dict) and b.get("clientSecret"):
        SECRETS.append(b["clientSecret"])
    return st, b, hd


def token(cid, secret, scope=None, basic=True, content_type="application/x-www-form-urlencoded"):
    form = {"grant_type": "client_credentials"}
    h = {"Content-Type": content_type}
    if basic:
        h["Authorization"] = "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()
    else:
        form["client_id"], form["client_secret"] = cid, secret
    if scope:
        form["scope"] = scope
    data = urllib.parse.urlencode(form).encode() if content_type.startswith("application/x-www") else json.dumps(form).encode()
    st, txt, hd = raw("POST", "/auth/token", data, h)
    try:
        b = json.loads(txt) if txt else None
    except Exception:
        b = txt
    if st == 200 and isinstance(b, dict) and b.get("access_token"):
        SECRETS.append(b["access_token"])
    return st, b, hd


def claims(tok):
    p = tok.split(".")[0]
    return dict(urllib.parse.parse_qsl(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)).decode()))


def wait_refused(tok, path, label, seconds=40):
    end = time.time() + seconds
    st = None
    while time.time() < end:
        st, b, _ = call("GET", path, token=tok)
        if st == 401:
            return st, b
        time.sleep(1)
    return st, None


def login_policy_record():
    st, rec, _ = call("GET", "/config/api/masters/LOGIN_POLICY/DEFAULT")
    return must(st, rec, "LOGIN_POLICY/DEFAULT")


def put_login_policy(payload, maker=ADMIN, checker=CHECKER):
    st, rec, _ = call("POST", "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": payload}, actor=maker)
    rec = must(st, rec, "propose LOGIN_POLICY")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)[:2], "approve LOGIN_POLICY")


def wait_login_policy(pred, label, seconds=40):
    end = time.time() + seconds
    p = None
    while time.time() < end:
        st, p, _ = call("GET", "/config/api/auth/policy")
        if st == 200 and pred(p):
            return p
        time.sleep(1)
    print(f"  ERROR {label}: policy never became as expected: {p}")
    sys.exit(1)


def person_login(user):
    st, b, _ = call("POST", "/config/api/auth/login", {"username": user, "password": PASSWORD})
    tok = must(st, b, f"login {user}")["token"]
    SECRETS.append(tok)
    return tok


def main():
    A = f"e2e-cc-{RUN}-a"
    READ_SCOPE = ["GET /counterparty/api/counterparties", "GET /counterparty/api/counterparties/**",
                  "POST /counterparty/api/documents/*/protected-export"]

    print("== 1. governed registration ==")
    future = iso(datetime.now(timezone.utc) + timedelta(days=30))
    for scopes, owner, exp, tier, why in (
            (["* /config/api/masters/**"], OWNER, future, "STANDARD", "an internal-only scope (masters)"),
            (["POST /config/api/rulepacks/*/sign-off"], OWNER, future, "STANDARD", "an internal-only scope (rule-pack sign-off)"),
            (["* /origination/api/applications/*/lifecycle"], OWNER, future, "STANDARD", "an internal-only scope (lifecycle door)"),
            (["GET /config/api/auth/me"], OWNER, future, "STANDARD", "an internal-only scope (auth)"),
            (["GET counterparty/api"], OWNER, future, "STANDARD", "a malformed scope"),
            (["GET /counterparty/api/../config/api/x"], OWNER, future, "STANDARD", "a scope with dot-segments"),
            (READ_SCOPE, "system.batch", future, "STANDARD", "a system owner"),
            (READ_SCOPE, OWNER, iso(datetime.now(timezone.utc) - timedelta(days=1)), "STANDARD", "a past expiry"),
            (READ_SCOPE, OWNER, iso(datetime.now(timezone.utc) + timedelta(days=500)), "STANDARD", "an expiry over 366 days"),
            (READ_SCOPE, OWNER, future, "UNLIMITED", "an unknown rate tier")):
        st, b = register(f"e2e-cc-{RUN}-bad", scopes, tier=tier, owner=owner, expires=exp, checker=None)
        check(f"registration refuses {why} (400)", st == 400, f"{st} {msg(b)}")
    st, b = register(f"e2e-cc-{RUN}-rm", READ_SCOPE, maker=RM, checker=None)
    check("an RM cannot propose an API client (403)", st == 403, f"{st} {msg(b)}")
    st, rec = register(A, READ_SCOPE, checker=None)
    rec = must(st, rec, "propose A")
    st, b, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=ADMIN)
    check("the maker cannot approve their own client", st in (400, 403, 409), f"{st} {msg(b)}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)[:2], "approve A")

    print("== 2. the secret, shown once ==")
    st, b, _ = token(A, "hcs_nothing-issued-yet")
    check("before a secret is issued the client cannot get a token (invalid_client)",
          st == 401 and (b or {}).get("error") == "invalid_client", (st, b))
    st, b, _ = issue(A, actor=ADMIN)
    check("a non-owner cannot receive the secret (403)", st == 403, f"{st} {msg(b)}")
    st, b, _ = issue(A, actor="system.batch")
    check("a system principal cannot receive the secret (403)", st == 403, f"{st} {msg(b)}")
    st, b, hd = issue(A)
    b = must(st, b, "issue A")
    secret_a = b["clientSecret"]
    check("the owner receives it once", b.get("shownOnce") is True and secret_a.startswith("hcs_"), b.keys())
    check("... with Cache-Control: no-store", "no-store" in str(hd.get("Cache-Control", "")).lower(), hd.get("Cache-Control"))
    st, lst, _ = call("GET", "/config/api/api-clients", actor=ADMIN)
    lst = must(st, lst, "client list")
    row = next((c for c in lst.get("clients", []) if c.get("clientId") == A), {})
    check("the registry lists the client ACTIVE with its scopes and tier",
          row.get("state") == "ACTIVE" and row.get("scopes") == READ_SCOPE and row.get("rateTier") == "STANDARD", row)
    check("the registry does not hold the secret", secret_a not in json.dumps(lst) and "clientSecret" not in json.dumps(lst))
    st, b, _ = call("GET", "/config/api/api-clients", actor=RM)
    check("an RM cannot list the API clients (403)", st == 403, st)

    print("== 3. POST /auth/token ==")
    st, b, _ = token(A, secret_a, content_type="application/json")
    check("a JSON body is refused (form-encoded only)", st in (400, 415), (st, b))
    st, b, _ = token(A, secret_a + "x")
    check("a wrong secret: invalid_client 401", st == 401 and b.get("error") == "invalid_client", (st, b))
    words = b.get("error_description")
    st, b, _ = token(f"e2e-cc-{RUN}-ghost", secret_a)
    check("an unknown client: invalid_client 401, the same words",
          st == 401 and b.get("error") == "invalid_client" and b.get("error_description") == words, (st, b))
    st, b, _ = token(A, secret_a, scope="GET:/risk/api/risk/**")
    check("a scope not granted: invalid_scope 400", st == 400 and b.get("error") == "invalid_scope", (st, b))
    st, b, hd = token(A, secret_a, basic=False)
    check("client_secret_post works", st == 200 and b.get("token_type") == "Bearer", (st, b))
    st, b, hd = token(A, secret_a)
    b = must(st, b, "token (basic)")
    tok_a = b["access_token"]
    check("client_secret_basic works; no-store", "no-store" in str(hd.get("Cache-Control", "")).lower(), hd.get("Cache-Control"))
    check("expires_in at most the policy's 900 s", 0 < b["expires_in"] <= 900, b["expires_in"])
    c = claims(tok_a)
    check("the ONE codec: sub apiclient.<id>, knd SERVICE, iss / aud / jti present",
          c.get("sub") == "apiclient." + A and c.get("knd") == "SERVICE" and all(c.get(k) for k in ("iss", "aud", "jti")), c)
    check("the token carries the granted scopes and tier", c.get("scp", "").split(",") == READ_SCOPE and c.get("tier") == "STANDARD", c)
    st, b, _ = token(A, secret_a, scope="GET:/counterparty/api/counterparties")
    check("a narrower requested scope is granted as asked",
          st == 200 and claims(b["access_token"]).get("scp") == "GET /counterparty/api/counterparties", (st, b))
    st, b, _ = call("POST", "/config/api/auth/client-token", {"clientId": A, "clientSecret": secret_a}, actor="system.gateway")
    check("config-service's client-token door is never reachable through the gateway (403)", st == 403, (st, b))

    print("== 4. the gateway enforces scope ==")
    st, b, _ = call("GET", "/counterparty/api/counterparties", token=tok_a)
    check("an in-scope read is 200", st == 200, (st, str(b)[:200]))
    for path, method, why in (("/risk/api/risk/ANY", "GET", "an out-of-scope route"),
                              ("/counterparty/api/counterparties", "POST", "a method the scope does not admit"),
                              ("/config/api/masters/ACTOR_ROLE", "GET", "an internal-only path"),
                              ("/counterparty/api/governance/rbac/principal?actor=x", "GET", "a governance path"),
                              ("/counterparty/api/counterparties/../../api/privacy/overview", "GET", "dot-segments")):
        st, b, _ = call(method, path, body={} if method == "POST" else None, token=tok_a)
        check(f"{why} is refused 403", st in (400, 403) and (st == 400 or "SCOPE" in json.dumps(b)), (st, msg(b)))

    print("== 5. a client never acts as a person ==")
    st, b, _ = call("POST", "/counterparty/api/documents/1/protected-export", token=tok_a)
    check("a person-only gate refuses the client (403)", st == 403, (st, msg(b)))
    st, b, _ = call("POST", "/counterparty/api/documents/1/protected-export", token=tok_a, actor="config.admin")
    check("... even when it also sends X-Actor: a person (the token's subject is forwarded)",
          st == 403 and "apiclient." in msg(b), (st, msg(b)))
    st, b, _ = call("GET", "/counterparty/api/counterparties", actor="apiclient." + A)
    check("a header-only X-Actor: apiclient.* is 401", st == 401, (st, msg(b)))

    print("== 10. PERMISSIVE unchanged for the UI ==")
    st, b, _ = call("GET", "/counterparty/api/counterparties", actor=RM)
    check("a token-less request with a person's X-Actor still passes", st == 200, st)

    print("== 6. rotation retires the old secret and its tokens ==")
    time.sleep(1.1)
    st, b, _ = issue(A)
    b = must(st, b, "rotate A")
    secret_a2 = b["clientSecret"]
    check("the rotation is reported", b.get("rotation") is True)
    st, b, _ = token(A, secret_a)
    check("the old secret is refused", st == 401, (st, b))
    st, _ = wait_refused(tok_a, "/counterparty/api/counterparties", "old token after rotation")
    check("a token minted under the old secret is 401 after the gateway's refresh", st == 401, st)
    st, b, _ = token(A, secret_a2)
    tok_a2 = must(st, b, "token after rotation")["access_token"]
    st, b, _ = call("GET", "/counterparty/api/counterparties", token=tok_a2)
    check("a token under the new secret works", st == 200, st)

    print("== 6b. narrowing a client's scopes bars tokens minted under the wider ones ==")
    N = f"e2e-cc-{RUN}-n"
    register(N, ["GET /counterparty/api/counterparties", "GET /counterparty/api/counterparties/**"])
    st, b, _ = issue(N)
    secret_n = must(st, b, "issue N")["clientSecret"]
    st, b, _ = token(N, secret_n)
    tok_wide = must(st, b, "token N (wide)")["access_token"]
    st, _, _ = call("GET", "/counterparty/api/counterparties", token=tok_wide)
    check("the wide token works before the narrowing", st == 200, st)
    time.sleep(1.1)
    register(N, ["GET /counterparty/api/counterparties/*/summary"])   # a new version, approved by the checker
    st, _ = wait_refused(tok_wide, "/counterparty/api/counterparties", "wide token after narrowing")
    check("a token minted before the narrower registration was approved is 401", st == 401, st)
    st, b, _ = token(N, secret_n)
    b = must(st, b, "token N (narrow)")
    check("the same secret mints a token carrying only the narrowed scope",
          claims(b["access_token"]).get("scp") == "GET /counterparty/api/counterparties/*/summary"
          and b.get("scope") == "GET:/counterparty/api/counterparties/*/summary", (claims(b["access_token"]).get("scp"), b.get("scope")))
    st, bb, _ = call("GET", "/counterparty/api/counterparties", token=b["access_token"])
    check("... and the route the narrowing removed is refused 403", st == 403, (st, msg(bb)))

    print("== 9. the rate tier ==")
    R = f"e2e-cc-{RUN}-r"
    register(R, ["GET /counterparty/api/counterparties"], tier="RESTRICTED")
    st, b, _ = issue(R)
    st, b, _ = token(R, must(st, b, "issue R")["clientSecret"])
    tok_r = must(st, b, "token R")["access_token"]
    codes = [call("GET", "/counterparty/api/counterparties", token=tok_r)[0] for _ in range(45)]
    check("a RESTRICTED client is throttled (429 within 45 quick calls)", 429 in codes, codes)
    st, b, hd = call("GET", "/counterparty/api/counterparties", token=tok_r)
    if st == 429:
        check("the throttle answers RATE_LIMITED with Retry-After", "RATE_LIMITED" in json.dumps(b) and hd.get("Retry-After"), (b, hd))
    rm_codes = [call("GET", "/counterparty/api/counterparties", actor=RM)[0] for _ in range(45)]
    check("a person's default limit is not hit by the same burst", 429 not in rm_codes, rm_codes)

    print("== 7. revocation ==")
    st, b, _ = call("POST", f"/config/api/api-clients/{A}/revoke", {"reason": "e2e"}, actor=RM)
    check("a non-owner RM cannot revoke (403)", st == 403, (st, msg(b)))
    st, b, _ = call("POST", f"/config/api/api-clients/{A}/revoke", {"reason": " "}, actor=OWNER)
    check("a revocation needs a reason (400)", st == 400, (st, msg(b)))
    st, b, _ = call("POST", f"/config/api/api-clients/{A}/revoke", {"reason": "e2e: client retired"}, actor=OWNER)
    check("the owner revokes with a reason", st == 200, (st, msg(b)))
    st, _ = wait_refused(tok_a2, "/counterparty/api/counterparties", "revoked token")
    check("the revoked client's token is 401 at the gateway", st == 401, st)
    st, b, _ = token(A, secret_a2)
    check("a revoked client gets no new token (invalid_client)", st == 401 and b.get("error") == "invalid_client", (st, b))
    st, b, _ = issue(A)
    check("a revoked client gets no new secret (409)", st == 409, (st, msg(b)))
    st, lst, _ = call("GET", "/config/api/api-clients", actor=ADMIN)
    row = next((c for c in lst.get("clients", []) if c.get("clientId") == A), {})
    check("the registry shows it REVOKED with the reason", row.get("state") == "REVOKED" and "retired" in str(row.get("revokeReason")), row)

    print("== 7b. step-up on revocation, when the policy lists api-client-revoke ==")
    S = f"e2e-cc-{RUN}-s"
    register(S, ["GET /counterparty/api/counterparties"])
    st, b, _ = issue(S)
    must(st, b, "issue S")
    prior = login_policy_record().get("payload") or {}
    step_on = {**prior, "stepUp": {**(prior.get("stepUp") or {}), "enabled": True, "actions": ["api-client-revoke"],
                                   "maxAgeSeconds": 300}}
    put_login_policy(step_on)
    try:
        wait_login_policy(lambda p: p["stepUp"]["enabled"] and "api-client-revoke" in p["stepUp"]["actions"], "step-up on")
        st, b, _ = call("POST", f"/config/api/api-clients/{S}/revoke", {"reason": "e2e: step-up probe"}, actor=OWNER)
        check("the OWNER's revoke without a recent re-authentication is 403 STEP_UP_REQUIRED",
              st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, b, _ = call("POST", f"/config/api/api-clients/{S}/revoke", {"reason": "e2e: step-up probe"}, actor=ADMIN)
        check("an access administrator's revoke (the role path) without one is 403 STEP_UP_REQUIRED too",
              st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
        st, lst, _ = call("GET", "/config/api/api-clients", actor=ADMIN)
        row = next((c for c in (lst or {}).get("clients", []) if c.get("clientId") == S), {})
        check("... and nothing was revoked", row.get("state") == "ACTIVE" and not row.get("revokedAt"), row)
        otok = person_login(OWNER)
        st, b, _ = call("POST", "/config/api/auth/step-up", {"password": PASSWORD}, token=otok)
        stepped = must(st, b, "owner step-up")["token"]
        SECRETS.append(stepped)
        st, b, _ = call("POST", f"/config/api/api-clients/{S}/revoke", {"reason": "e2e: step-up shown"}, token=stepped)
        check("the owner's revoke with a stepped-up session succeeds", st == 200 and (b or {}).get("state") == "REVOKED",
              (st, msg(b)))
    finally:
        put_login_policy(prior)
        wait_login_policy(lambda p: p["stepUp"]["enabled"] == bool((prior.get("stepUp") or {}).get("enabled"))
                          and p["stepUp"]["actions"] == list((prior.get("stepUp") or {}).get("actions") or []),
                          "policy restored")
        print("  (LOGIN_POLICY restored to the payload it had)")

    print("== 11. an owner change retires the previous owner's secret ==")
    O = f"e2e-cc-{RUN}-o"
    O_SCOPE = ["GET /counterparty/api/counterparties"]
    register(O, O_SCOPE)
    st, b, _ = issue(O)
    secret_o = must(st, b, "issue O")["clientSecret"]
    st, b, _ = token(O, secret_o)
    tok_o = must(st, b, "token O")["access_token"]
    st, _, _ = call("GET", "/counterparty/api/counterparties", token=tok_o)
    check("the first owner's token works before the change", st == 200, st)
    time.sleep(1.1)
    register(O, O_SCOPE, owner=NEW_OWNER)   # v2 names another person (maker-checker); nobody issues a secret yet
    st, b, _ = token(O, secret_o)
    check("the previous owner's secret mints nothing after the change (invalid_client, the same words)",
          st == 401 and (b or {}).get("error") == "invalid_client" and (b or {}).get("error_description") == words, (st, b))
    st, _ = wait_refused(tok_o, "/counterparty/api/counterparties", "previous owner's token")
    check("a token minted under the previous owner's secret is 401 at the gateway", st == 401, st)
    st, lst, _ = call("GET", "/config/api/api-clients", actor=ADMIN)
    row = next((c for c in (lst or {}).get("clients", []) if c.get("clientId") == O), {})
    check("the registry names the new owner and says AWAITING_SECRET",
          row.get("owner") == NEW_OWNER and row.get("state") == "AWAITING_SECRET", row)
    st, b, _ = issue(O, actor=OWNER)
    check("the previous owner can no longer receive a secret (403)", st == 403, (st, msg(b)))
    time.sleep(1.1)
    register(O, O_SCOPE, owner=OWNER)       # v3 names the first owner again; the secret they hold was never re-issued
    st, b, _ = token(O, secret_o)
    check("changing the owner back never revives the first owner's secret (invalid_client)",
          st == 401 and (b or {}).get("error") == "invalid_client", (st, b))
    st, ev, _ = call("GET", "/config/api/auth/login-events?clientId=" + O + "&limit=50", actor=ADMIN)
    owner_changed = [e for e in (ev or []) if e.get("eventType") == "CLIENT_TOKEN_REFUSED" and e.get("reason") == "OWNER_CHANGED"]
    check("both refusals are on the sign-in log with reason OWNER_CHANGED", len(owner_changed) >= 2,
          [(e.get("eventType"), e.get("reason")) for e in (ev or [])][:6])
    time.sleep(1.1)
    register(O, O_SCOPE, owner=NEW_OWNER)   # v4: the new owner again, who now issues a fresh secret
    st, b, _ = issue(O, actor=NEW_OWNER)
    secret_o2 = must(st, b, "issue O by the new owner")["clientSecret"]
    st, b, _ = token(O, secret_o2)
    tok_o2 = must(st, b, "token O (new owner)")["access_token"]
    end_at, st = time.time() + 40, None
    while time.time() < end_at:   # the gateway barred every token of O until its next refresh after the fresh issue
        st, _, _ = call("GET", "/counterparty/api/counterparties", token=tok_o2)
        if st == 200:
            break
        time.sleep(1)
    check("the new owner's fresh secret mints a token the gateway admits (after its refresh)", st == 200, st)
    st, b, _ = token(O, secret_o)
    check("... and the previous owner's secret stays refused", st == 401, (st, b))

    print("== 8. expiry ==")
    E = f"e2e-cc-{RUN}-e"
    exp_at = datetime.now(timezone.utc) + timedelta(seconds=40)
    register(E, ["GET /counterparty/api/counterparties"], expires=iso(exp_at))
    st, b, _ = issue(E)
    secret_e = must(st, b, "issue E")["clientSecret"]
    st, b, _ = token(E, secret_e)
    b = must(st, b, "token E")
    tok_e = b["access_token"]
    check("the token lives no longer than the client", b["expires_in"] <= 41, b["expires_in"])
    st, _, _ = call("GET", "/counterparty/api/counterparties", token=tok_e)
    check("before expiry the token works", st == 200, st)
    time.sleep(max(0.0, (exp_at - datetime.now(timezone.utc)).total_seconds()) + 2)
    st, _ = wait_refused(tok_e, "/counterparty/api/counterparties", "expired token")
    check("after the client's expiry its token is 401", st == 401, st)
    st, b, _ = token(E, secret_e)
    check("an expired client gets no new token (invalid_client)", st == 401 and b.get("error") == "invalid_client", (st, b))

    print("== 2b. no secret stored or logged ==")
    st, ev, _ = call("GET", "/config/api/auth/login-events?limit=500", actor=ADMIN)
    blobs = [json.dumps(ev), json.dumps(call("GET", "/config/api/audit")[1]),
             json.dumps(call("GET", f"/config/api/audit/subject?type=ApiClient&id={A}")[1]),
             json.dumps(call("GET", "/config/api/access-report?sinceDays=1", actor=ADMIN)[1]),
             json.dumps(call("GET", "/config/api/api-clients", actor=ADMIN)[1])]
    blob = "\n".join(blobs)
    leaked = [s[:8] + "…" for s in set(SECRETS) if s in blob]
    check(f"none of the {len(set(SECRETS))} secrets / client tokens appears in events, audit, report or registry", not leaked, leaked)
    reasons = {e.get("reason") for e in ev if e.get("clientId") in (A, E)}
    check("refusals are recorded with their reason (BAD_SECRET, REVOKED, EXPIRED, SCOPE_NOT_GRANTED)",
          {"BAD_SECRET", "REVOKED", "EXPIRED", "SCOPE_NOT_GRANTED"} <= reasons, reasons)
    st, rep, _ = call("GET", "/config/api/access-report?sinceDays=1", actor=ADMIN)
    crow = next((r for r in rep.get("rows", []) if r.get("actor") == "apiclient." + A), None)
    check("the access report lists the client as a SERVICE principal that cannot sign in",
          crow is not None and crow.get("principalKind") == "SERVICE" and crow.get("canSignIn") is False, crow)

    # tidy: revoke the throttle / expiry clients so the registry is left closed
    for cid, owner in ((R, OWNER), (O, NEW_OWNER)):
        call("POST", f"/config/api/api-clients/{cid}/revoke", {"reason": "e2e tidy"}, actor=owner)

    section_bi_connector()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


def section_bi_connector():
    """
    11. W4 — a BI connector (Power BI) reads governed dataset rows as an API client, and never writes.

    The seeded `powerbi.reader` has no sign-in, so under ENFORCED no token is ever minted for it. The supported path
    (docs/API-PLATFORM.md §6, docs/INTEGRATIONS.md "Outbound read: Power BI") is two governed records, each proposed by
    one ACCESS_ADMIN person and approved by another: an API_CLIENT scoped to the two dataset reads, and an ACTOR_ROLE
    `apiclient.<id>` holding only REPORT_READER_SERVICE (declared SERVICE). Proves:
      a. the doors W3 closed (the reporting engine's raw owner reads, workflow engine writes, the facility amend and
         limit re-sync doors, limit root / child construction, the monitoring sweep's collections auto-open, the
         auto-decision kill switch, the schema diagnostics) are refused at registration (400), and one request per
         door is refused at the gateway to a live token (403 'internal to the platform'). The gateway check is a
         sample of each door, not every path: helix-auth ClientTokenAndScopesTest.weekTwoInternalDoorsAreClosed runs
         ApiClientScopes.internalFor (the gateway's own test) over every door W3 listed;
      b. with the client registered but no ACTOR_ROLE record the rows read is 403: the scope admits the path, only the
         role grants the read;
      c. with the role, the token reads a dataset's rows through the gateway (BANKWIDE, DETERMINISTIC, rowCount equal
         to the rows) and the catalogue, and the read is audited REPORT_DATASET_READ naming the client;
      d. a write is refused twice: at the gateway by the GET-only scopes (403 SCOPE_REFUSED, never reaching a service),
         and, for a client whose scope was widened to POST the report run, at the service by ReadOnlyPrincipalGuard
         (403 READ_ONLY_PRINCIPAL), because the role marks the principal read-only.
    """
    print("== 11. a BI connector as an API client: dataset rows only, never a write ==")
    B, W = f"e2e-cc-{RUN}-bi", f"e2e-cc-{RUN}-biw"
    BI_SCOPES = ["GET /portfolio/api/reports/datasets", "GET /portfolio/api/reports/datasets/*/rows"]

    def grant_reader(cid):
        st, rec, _ = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": "apiclient." + cid, "jurisdiction": None,
                          "payload": {"displayName": f"BI connector {cid} (read-only API client)",
                                      "roles": ["REPORT_READER_SERVICE"], "principalKind": "SERVICE"}}, actor=ADMIN)
        rec = must(st, rec, f"propose ACTOR_ROLE apiclient.{cid}")
        must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)[:2],
             f"approve ACTOR_ROLE apiclient.{cid}")
        call("POST", "/portfolio/api/governance/rbac/cache/invalidate", actor=ADMIN)

    def poll(method, path, tok, until, body=None, seconds=30):
        end, st, b = time.time() + seconds, None, None
        while time.time() < end:
            st, b, _ = call(method, path, body, token=tok)
            if until(st, b):
                break
            time.sleep(1)
        return st, b

    for scope, why in (("GET /decision/api/report-sources/**", "the reporting engine's raw owner reads"),
                       ("GET /workflow/api/report-sources/tasks", "workflow's raw task read"),
                       ("POST /workflow/api/workflow/instances/*/advance", "a workflow engine write"),
                       ("POST /origination/api/applications/*/facilities/*/amend", "the facility amend door"),
                       ("POST /limits/api/limits/*", "a wildcard reaching the limit re-sync door"),
                       ("* /config/api/auto-decision-control/**", "the auto-decision kill switch"),
                       ("GET /portfolio/api/schema/**", "the schema diagnostics"),
                       ("POST /decision/api/collections/**", "a wildcard reaching the monitoring sweep's collections auto-open"),
                       ("POST /limits/api/limits/root", "limit root construction outside a deal"),
                       ("POST /limits/api/limits/*/child", "limit child construction outside a deal")):
        st, b = register(f"e2e-cc-{RUN}-bad11", [scope], checker=None)
        check(f"registration refuses {why} (400)", st == 400, f"{scope}: {st} {msg(b)}")

    register(B, BI_SCOPES)
    st, b, _ = issue(B)
    secret_b = must(st, b, "issue BI")["clientSecret"]
    st, b, _ = token(B, secret_b)
    tok_b = must(st, b, "BI token")["access_token"]
    check("the BI client's token is a SERVICE token carrying exactly its two GET scopes",
          claims(tok_b).get("knd") == "SERVICE" and claims(tok_b).get("sub") == "apiclient." + B
          and set(claims(tok_b).get("scp", "").split(",")) == set(BI_SCOPES), claims(tok_b))

    rows_path = "/portfolio/api/reports/datasets/PIPELINE/rows"
    st, b, _ = call("GET", rows_path, token=tok_b)
    check("with no ACTOR_ROLE record the rows read is refused 403 (the scope admits the path, not the read)",
          st == 403 and "may not read dataset rows" in msg(b), (st, msg(b)[:200]))

    grant_reader(B)
    st, b = poll("GET", rows_path, tok_b, lambda s, _b: s == 200)
    check("with REPORT_READER_SERVICE the token reads PIPELINE rows through the gateway: BANKWIDE, DETERMINISTIC",
          st == 200 and isinstance(b, dict) and b.get("dataset") == "PIPELINE" and b.get("scope") == "BANKWIDE"
          and b.get("provenance") == "DETERMINISTIC" and b.get("rowCount") == len(b.get("rows") or []), str(b)[:300])
    st, cat, _ = call("GET", "/portfolio/api/reports/datasets", token=tok_b)
    check("... and the dataset catalogue", st == 200 and "PIPELINE" in {d.get("key") for d in (cat or [])}, (st, str(cat)[:200]))
    st, ev, _ = call("GET", f"/portfolio/api/audit?eventType=REPORT_DATASET_READ&q=apiclient.{B}", actor="cro")
    check("the read is audited REPORT_DATASET_READ naming the client",
          st == 200 and any("apiclient." + B in str(e.get("summary")) for e in (ev or [])), (st, str(ev)[:200]))

    # Every write below would write nothing even through a gateway that let it pass: the auto-open, the advance and
    # the amend name a deal that does not exist (404; the advance has no stageKey, 400), and the root, child and
    # re-sync bodies are empty (400 at validation, or no tree for the deal), and the kill switch's suspend is written
    # only by system.decision-service (helix.auto-decision-control.writers, 403 for any other principal).
    no_deal = f"E2E-CC-{RUN}-NO-DEAL"
    for method, path in (("GET", "/decision/api/report-sources/decisions"), ("GET", "/workflow/api/report-sources/tasks"),
                         ("GET", "/origination/api/report-sources/collaterals"), ("GET", "/portfolio/api/schema/database"),
                         ("POST", f"/decision/api/collections/{no_deal}/monitoring/open"),
                         ("POST", "/limits/api/limits/root"),
                         ("POST", "/limits/api/limits/999999999/child"),
                         ("POST", "/limits/api/limits/resync-facility"),
                         ("POST", f"/origination/api/applications/{no_deal}/facilities/NO-FAC/amend"),
                         ("POST", f"/workflow/api/workflow/instances/{no_deal}/advance"),
                         ("GET", "/config/api/auto-decision-control"),
                         ("POST", "/config/api/auto-decision-control/suspend")):
        body = {"daysPastDue": 0, "overdueAmount": 0, "trigger": "e2e"} if path.endswith("/monitoring/open") else (
            {} if method == "POST" else None)
        st, b, _ = call(method, path, body, token=tok_b)
        check(f"the gateway refuses {method} {path} to the client as internal to the platform (403)",
              st == 403 and "internal to the platform" in msg(b), (st, msg(b)[:200]))

    for method, path, body in (("POST", "/portfolio/api/reports/run", {"dataset": "PIPELINE", "measures": []}),
                               ("POST", "/portfolio/api/reports/definitions/validate", {"dataset": "PIPELINE"}),
                               ("POST", "/counterparty/api/counterparties", {"legalName": "x"}),
                               ("GET", "/portfolio/api/reports/definitions", None)):
        st, b, _ = call(method, path, body, token=tok_b)
        check(f"{method} {path} is outside the BI client's scopes: 403 at the gateway",
              st == 403 and "outside this API client's scopes" in msg(b), (st, msg(b)[:200]))

    # a client whose scopes were (wrongly) widened to a write is still refused it, by the role, at the service
    register(W, BI_SCOPES + ["POST /portfolio/api/reports/run"])
    grant_reader(W)
    st, b, _ = issue(W)
    secret_w = must(st, b, "issue BI-wide")["clientSecret"]
    st, b, _ = token(W, secret_w)
    tok_w = must(st, b, "BI-wide token")["access_token"]
    st, b = poll("POST", "/portfolio/api/reports/run", tok_w, lambda s, bb: s == 403 and "READ_ONLY_PRINCIPAL" in msg(bb),
                 body={"dataset": "PIPELINE", "measures": []})
    check("a write the scope admits is refused at the service: 403 READ_ONLY_PRINCIPAL",
          st == 403 and "READ_ONLY_PRINCIPAL" in msg(b) and "apiclient." + W in msg(b), (st, msg(b)[:200]))
    st, b, _ = call("GET", rows_path, token=tok_w)
    check("... while its reads still work", st == 200 and b.get("scope") == "BANKWIDE", (st, str(b)[:200]))

    # tidy: revoke both clients; the role records are emptied (best effort: a revoked client never mints a token)
    for cid in (B, W):
        st, b, _ = call("POST", f"/config/api/api-clients/{cid}/revoke", {"reason": "e2e tidy (BI connector)"}, actor=OWNER)
        check(f"the BI client {cid} is revoked", st == 200, (st, msg(b)[:200]))
        st, rec, _ = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": "apiclient." + cid, "jurisdiction": None,
                          "payload": {"displayName": f"BI connector {cid} (retired)", "roles": [],
                                      "principalKind": "SERVICE"}}, actor=ADMIN)
        if st == 200 and isinstance(rec, dict) and rec.get("id"):
            call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER)
    st, _ = wait_refused(tok_b, rows_path, "revoked BI token")
    check("after revocation the BI token is 401 at the gateway", st == 401, st)


if __name__ == "__main__":
    main()
