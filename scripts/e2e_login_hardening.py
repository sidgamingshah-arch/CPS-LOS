#!/usr/bin/env python3
"""
Built-in sign-in hardening — e2e (Theme R).

Needs the shared stack (gateway :8080). Every change it makes to the governed LOGIN_POLICY is restored before it
exits (a new version equal to the shipped payload), and every account it locks is unlocked.

Proves:
  1. the governed policy: LOGIN_POLICY/DEFAULT is seeded (5 failures / 15 min, manual unlock, 8 h session, step-up
     OFF) and its validator refuses out-of-range values and unknown fields (400) — never an ungoverned value;
  2. the sign-in audit: a success and a failure each land as a login event with the source address and the user
     agent; NO password and NO token appears anywhere in the events, the config-service audit trail or the
     access report;
  3. lockout: the 5th failure in the window locks the account (ACCOUNT_LOCKED event + SYSTEM audit), the RIGHT
     password is then refused with the SAME words as a wrong one (no account enumeration), an unknown username gets
     the same words and no lockout row; the lockouts read is ACCESS_ADMIN / COMPLIANCE / CRO only;
  4. unlock: X-Actor missing 400, a non-admin 403, an AI / system principal 403, no reason 400, an administrator on
     their OWN account 403; a second administrator with a reason unlocks it (ACCOUNT_UNLOCKED event + HUMAN audit);
     the account signs in again; unlocking an unlocked account is 409;
  5. the session cap: a login asking for a week gets at most the policy's maxSessionSeconds (token exp - iat too);
     tightening the policy (maker-checker; the maker cannot approve) to 1 h caps the next login at 1 h;
  6. logout is on the sign-in log;
  7. the access report reconciles with ACTOR_ROLE: every ACTIVE record is a row with exactly its roles, the probe's
     last sign-in is stated, acts are counted per service, and a service-only / RM reader is refused.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

GW = os.environ.get("HELIX_GATEWAY_URL", "http://localhost:8080").rstrip("/")
CONFIG = os.environ.get("HELIX_CONFIG_URL", "http://localhost:8081").rstrip("/")
PASSWORD = "Helix@2026"
WRONG = "Wrong-Password-e2e-7Q"
PROBE = "security.probe"
ADMIN, CHECKER = "config.admin", "config.checker"
UA = "e2e-login-hardening/1 (probe)"
PASS, FAIL = 0, 0
RUNTAG = str(int(time.time()))
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
SECRETS_SEEN = []   # every password / token this run used, to prove none was stored


def call(method, path, body=None, actor=None, headers=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    if actor is not None:
        req.add_header("X-Actor", actor)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=60) as r:
            txt = r.read().decode()
            try:
                return r.status, (json.loads(txt) if txt else None)
            except Exception:
                return r.status, txt
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, txt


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
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def login(user, pw, ttl=None):
    SECRETS_SEEN.append(pw)
    body = {"username": user, "password": pw}
    if ttl is not None:
        body["ttlSeconds"] = ttl
    st, b = call("POST", "/config/api/auth/login", body)
    if st == 200 and isinstance(b, dict) and b.get("token"):
        SECRETS_SEEN.append(b["token"])
    return st, b


def claims(token):
    payload = token.split(".")[0]
    raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)).decode()
    return dict(urllib.parse.parse_qsl(raw))


def events(**q):
    qs = urllib.parse.urlencode({k: v for k, v in q.items() if v is not None})
    st, b = call("GET", "/config/api/auth/login-events?" + qs, actor=ADMIN)
    return must(st, b, "login events")


def unlock(user, actor, reason="e2e: the failed attempts were the probe's own"):
    return call("POST", f"/config/api/auth/lockouts/{user}/unlock", {"reason": reason} if reason is not None else None,
                actor=actor)


def locked(user):
    st, b = call("GET", "/config/api/auth/lockouts", actor=ADMIN)
    b = must(st, b, "lockouts")
    return any(r.get("username") == user and r.get("locked") for r in b.get("lockouts", []))


def put_policy(payload, maker=ADMIN, checker=CHECKER):
    st, rec = call("POST", "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": payload}, actor=maker)
    rec = must(st, rec, "propose LOGIN_POLICY")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker), "approve LOGIN_POLICY")
    return rec


def wait_policy(pred, label, seconds=40):
    end = time.time() + seconds
    p = None
    while time.time() < end:
        st, p = call("GET", "/config/api/auth/policy")
        if st == 200 and pred(p):
            return p
        time.sleep(1)
    print(f"  ERROR {label}: policy never became as expected: {p}")
    sys.exit(1)


def main():
    print("== 1. the governed LOGIN_POLICY ==")
    st, pol = call("GET", "/config/api/auth/policy")
    pol = must(st, pol, "policy")
    shipped = {"maxFailures": pol.get("maxFailures"), "windowMinutes": pol.get("windowMinutes"),
               "autoUnlockMinutes": pol.get("autoUnlockMinutes"), "maxSessionSeconds": pol.get("maxSessionSeconds"),
               "clientTokenSeconds": pol.get("clientTokenSeconds"), "stepUp": pol.get("stepUp")}
    check("policy read from the master", str(pol.get("source", "")).startswith("MASTER LOGIN_POLICY/DEFAULT"), pol)
    check("shipped: 5 failures / 15 min, manual unlock, 8 h session, 15 min client token",
          (pol["maxFailures"], pol["windowMinutes"], pol["autoUnlockMinutes"], pol["maxSessionSeconds"],
           pol["clientTokenSeconds"]) == (5, 15, 0, 28800, 900), pol)
    check("shipped: 20 failures per source address", pol.get("maxFailuresPerAddress") == 20, pol)
    check("shipped: step-up OFF", pol["stepUp"]["enabled"] is False and pol["stepUp"]["actions"] == [], pol["stepUp"])
    check("hard ceiling stated (12 h)", pol.get("hardMaxSessionSeconds") == 43200, pol)
    for bad, why in ([{**shipped, "maxFailures": 1}, "maxFailures below 3"],
                     [{**shipped, "maxSessionSeconds": 50000}, "session above the hard 12 h"],
                     [{**shipped, "clientTokenSeconds": 86400}, "client token above 1 h"],
                     [{**shipped, "surprise": True}, "an unknown field"],
                     [{**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": []}}, "step-up on with no actions"],
                     [{**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["no-such-action"]}}, "an unknown action"],
                     [{**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["rulepack-signoff-policy"]}},
                      "a step-up on an action whose gate cannot ask for one (rule-pack sign-off)"],
                     [{**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["application-lifecycle"]}},
                      "a step-up on a service-only door no person holds (application-lifecycle)"],
                     [{**shipped, "maxFailuresPerAddress": 2}, "an address throttle below 5"]):
        st, b = call("POST", "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": bad}, actor=ADMIN)
        check(f"validator refuses {why} (400)", st == 400, f"{st} {msg(b)}")
    st, b = call("POST", "/config/api/masters/LOGIN_POLICY", {"recordKey": "DEFAULT", "payload": shipped}, actor=PROBE)
    check("an RM cannot propose a LOGIN_POLICY (governance control: ACCESS_ADMIN only)", st == 403, f"{st} {msg(b)}")

    print("== 2. the sign-in audit ==")
    # a clean slate for the probe (a previous run may have left a failure count)
    st, _ = login(PROBE, PASSWORD)
    if st != 200 and locked(PROBE):
        must(*unlock(PROBE, ADMIN), "pre-unlock")
        st, _ = login(PROBE, PASSWORD)
    check("the probe signs in", st == 200, st)
    ev = events(username=PROBE, limit=5)
    last = ev[0] if ev else {}
    check("a success is a LOGIN_SUCCEEDED event", last.get("eventType") == "LOGIN_SUCCEEDED", last)
    check("the event names the principal", last.get("actorKey") == PROBE, last)
    check("the event carries a source address", bool(last.get("sourceAddress")), last)
    check("the event carries the user agent", UA in str(last.get("userAgent")), last)
    st, b = login(PROBE, WRONG)
    check("a wrong password is 401", st == 401, st)
    refusal = msg(b)
    last = events(username=PROBE, limit=1)[0]
    check("a failure is a LOGIN_FAILED event with reason BAD_PASSWORD",
          (last.get("eventType"), last.get("reason")) == ("LOGIN_FAILED", "BAD_PASSWORD"), last)

    print("== 3. lockout ==")
    for i in range(4):   # 1 failure above + 4 = the 5th failure in the window
        login(PROBE, WRONG + str(i))
    check("the 5th failure locks the account", locked(PROBE))
    ev = events(username=PROBE, limit=10)
    check("an ACCOUNT_LOCKED event (TOO_MANY_FAILURES)",
          any(e.get("eventType") == "ACCOUNT_LOCKED" and e.get("reason") == "TOO_MANY_FAILURES" for e in ev), ev[:3])
    st, b = call("GET", "/config/api/audit/subject?type=Login&id=" + PROBE)
    trail = b if isinstance(b, list) else (b or {}).get("events", []) if isinstance(b, dict) else []
    check("the lock is on the config-service audit trail as SYSTEM",
          any(e.get("eventType") == "ACCOUNT_LOCKED" and e.get("actorType") == "SYSTEM" for e in trail), str(trail)[:300])
    st, b = login(PROBE, PASSWORD)
    check("the RIGHT password is refused while locked (401)", st == 401, st)
    check("... with the same words as a wrong password (no enumeration)", msg(b) == refusal, (msg(b), refusal))
    last = events(username=PROBE, limit=1)[0]
    check("... recorded LOGIN_FAILED / LOCKED", (last.get("eventType"), last.get("reason")) == ("LOGIN_FAILED", "LOCKED"), last)
    ghost = f"no.such.user.{int(time.time())}"
    st, b = login(ghost, WRONG)
    check("an unknown username: 401 with the same words", st == 401 and msg(b) == refusal, (st, msg(b)))
    st, lk = call("GET", "/config/api/auth/lockouts", actor=ADMIN)
    check("an unknown username gets no lockout row", not any(r.get("username") == ghost for r in lk.get("lockouts", [])))
    st, b = call("GET", "/config/api/auth/lockouts", actor=PROBE)
    check("lockouts read refused for an RM (403)", st == 403, st)
    st, b = call("GET", "/config/api/auth/lockouts")
    check("lockouts read with no X-Actor is 400", st == 400, st)

    print("== 4. unlock ==")
    st, b = unlock(PROBE, None)
    check("unlock with no X-Actor is 400", st == 400, f"{st} {msg(b)}")
    st, b = unlock(PROBE, "rm.user")
    check("unlock by an RM is 403", st == 403, f"{st} {msg(b)}")
    st, b = unlock(PROBE, "system.batch")
    check("unlock by a system principal is 403", st == 403, f"{st} {msg(b)}")
    st, b = unlock(PROBE, "apiclient.e2e-anything")
    check("an API client NAME in X-Actor is refused at the gateway (401: a client must present its own token)",
          st == 401, f"{st} {msg(b)}")
    st, b = unlock(PROBE, ADMIN, reason="  ")
    check("unlock with no reason is 400", st == 400, f"{st} {msg(b)}")
    # own account: lock the administrator, refuse their own unlock, the second administrator unlocks
    for i in range(5):
        login(ADMIN, WRONG + "a" + str(i))
    try:
        check("the administrator's own account locks too", locked(ADMIN))
        st, b = unlock(ADMIN, ADMIN)
        check("an administrator cannot unlock their OWN account (403)", st == 403, f"{st} {msg(b)}")
    finally:
        st, b = unlock(ADMIN, CHECKER)
        check("a second administrator unlocks it", st == 200, f"{st} {msg(b)}")
    st, b = unlock(PROBE, ADMIN)
    check("an administrator unlocks the probe with a reason", st == 200, f"{st} {msg(b)}")
    check("the probe is no longer locked", not locked(PROBE))
    ev = events(username=PROBE, limit=3)
    check("ACCOUNT_UNLOCKED event (ADMIN_UNLOCK, by the administrator)",
          ev and ev[0].get("eventType") == "ACCOUNT_UNLOCKED" and ev[0].get("reason") == "ADMIN_UNLOCK", ev[:1])
    st, b = call("GET", "/config/api/audit/subject?type=Login&id=" + PROBE)
    trail = b if isinstance(b, list) else []
    check("the unlock is a HUMAN audit event naming the administrator",
          any(e.get("eventType") == "ACCOUNT_UNLOCKED" and e.get("actorType") == "HUMAN" and e.get("actor") == ADMIN
              for e in trail), str(trail)[:300])
    st, b = login(PROBE, PASSWORD)
    check("the probe signs in again", st == 200, st)
    st, b = unlock(PROBE, ADMIN)
    check("unlocking an unlocked account is 409", st == 409, f"{st} {msg(b)}")

    print("== 5. the session cap ==")
    st, b = login(PROBE, PASSWORD, ttl=7 * 24 * 3600)
    b = must(st, b, "login asking for a week")
    check("a week is capped at the policy's 8 h", b.get("expiresInSeconds") <= 28800, b.get("expiresInSeconds"))
    c = claims(b["token"])
    check("token exp - iat <= 8 h", int(c["exp"]) - int(c["iat"]) <= 28800 * 1000, c)
    st, b = call("POST", "/config/api/masters/LOGIN_POLICY",
                 {"recordKey": "DEFAULT", "payload": {**shipped, "maxSessionSeconds": 3600}}, actor=ADMIN)
    rec = must(st, b, "propose 1 h cap")
    st, b2 = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=ADMIN)
    check("the maker cannot approve their own policy change", st in (400, 403, 409), f"{st} {msg(b2)}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), "approve 1 h cap")
    try:
        wait_policy(lambda p: p.get("maxSessionSeconds") == 3600, "1 h cap")
        st, b = login(PROBE, PASSWORD, ttl=7 * 24 * 3600)
        b = must(st, b, "login under the 1 h cap")
        check("under the tightened policy the session is <= 1 h", b.get("expiresInSeconds") <= 3600, b.get("expiresInSeconds"))
        c = claims(b["token"])
        check("... and so is the token itself", int(c["exp"]) - int(c["iat"]) <= 3600 * 1000, c)
    finally:
        put_policy(shipped)
        wait_policy(lambda p: p.get("maxSessionSeconds") == 28800, "restore")
        print("  (policy restored to the shipped values)")

    print("== 6. logout on the sign-in log ==")
    st, b = login(PROBE, PASSWORD)
    tok = must(st, b, "login for logout")["token"]
    req = urllib.request.Request(GW + "/auth/logout", method="POST", data=b"")
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("User-Agent", UA)
    try:
        with OPENER.open(req, timeout=30) as r:
            lst = r.status
    except urllib.error.HTTPError as e:
        lst = e.code
    check("logout is 204", lst == 204, lst)
    ev = events(actor=PROBE, type="LOGOUT", limit=3)
    check("a LOGOUT event names the principal", ev and ev[0].get("actorKey") == PROBE, ev[:1])

    print("== 7. the access report reconciles with ACTOR_ROLE ==")
    st, rep = call("GET", "/config/api/access-report?sinceDays=30", actor=ADMIN)
    rep = must(st, rep, "access report")
    rows = {r["actor"]: r for r in rep.get("rows", [])}
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
    recs = must(st, recs, "ACTOR_ROLE")
    active = [r for r in recs if str(r.get("status", "ACTIVE")).upper() == "ACTIVE"]
    missing = [r["recordKey"] for r in active if r["recordKey"] not in rows]
    check(f"every ACTIVE ACTOR_ROLE record ({len(active)}) is a row", not missing and len(active) > 0, missing[:5])
    wrong = []
    for r in active:
        want = sorted((r.get("payload") or {}).get("roles") or [])
        got = sorted(rows.get(r["recordKey"], {}).get("roles") or [])
        if want != got:
            wrong.append((r["recordKey"], want, got))
    check("each row holds exactly its record's roles", not wrong, wrong[:3])
    check("each directory row says inDirectory", all(rows[r["recordKey"]]["inDirectory"] for r in active if r["recordKey"] in rows))
    p = rows.get(PROBE, {})
    check("the probe's last sign-in is stated", bool(p.get("lastLoginAt")), p)
    check("the probe can sign in and is not locked", p.get("canSignIn") is True and p.get("locked") is False, p)
    a = rows.get(ADMIN, {})
    check("acts are counted per service (the administrator acted on config-service)",
          (a.get("actsByService") or {}).get("config-service", 0) > 0 and a.get("acts", 0) >= a["actsByService"]["config-service"], a)
    check("activity complete: every service's trail read", rep.get("activityComplete") is True, rep.get("sources"))
    st, b = call("GET", "/config/api/access-report", actor=PROBE)
    check("an RM cannot read the access report (403)", st == 403, st)
    st, b = call("GET", "/config/api/access-report", actor="system.batch")
    check("a system principal cannot read the access report (403)", st == 403, st)
    st, b = call("GET", "/config/api/access-report")
    check("no X-Actor is 400", st == 400, st)

    print("== 9. the gateway owns the caller-origin and step-up headers ==")
    st, b = call("POST", "/config/api/auth/login", {"username": PROBE, "password": PASSWORD},
                 headers={"X-Helix-Client-Address": "198.51.100.9", "X-Helix-Client-Agent": "forged-agent/1"})
    tok = must(st, b, "login with forged origin headers")["token"]
    SECRETS_SEEN.append(tok)
    ev = events(username=PROBE, type="LOGIN_SUCCEEDED", limit=1)
    check("a caller's X-Helix-Client-Address never becomes the recorded source address",
          ev and ev[0].get("sourceAddress") != "198.51.100.9", ev[:1])
    check("a caller's X-Helix-Client-Agent never becomes the recorded user agent",
          ev and ev[0].get("userAgent") != "forged-agent/1", ev[:1])

    print("== 10. one source address cannot lock every account out ==")
    src = f"203.0.113.{int(time.time()) % 200 + 20}"   # TEST-NET-3: never a real caller

    def direct_login(user, pw):
        SECRETS_SEEN.append(pw)
        req = urllib.request.Request(CONFIG + "/api/auth/login", method="POST",
                                     data=json.dumps({"username": user, "password": pw}).encode())
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", UA)
        req.add_header("X-Forwarded-For", src)   # config-service reached directly: the last entry is the source
        try:
            with OPENER.open(req, timeout=30) as r:
                body = json.loads(r.read().decode() or "null")
                if isinstance(body, dict) and body.get("token"):
                    SECRETS_SEEN.append(body["token"])
                return r.status, body
        except urllib.error.HTTPError as e:
            txt = e.read().decode()
            try:
                return e.code, json.loads(txt)
            except Exception:
                return e.code, txt

    refusals = set()
    for i in range(20):
        st, b = direct_login(f"no-such-user-{RUNTAG}-{i}", WRONG)
        refusals.add((st, msg(b)))
    st, b = direct_login(PROBE, PASSWORD)
    check("after 20 failures from one address, even the right password from it is refused 401", st == 401, (st, b))
    refusals.add((st, msg(b)))
    check("... with the same words as any other refusal", len({r[1] for r in refusals}) == 1, refusals)
    ev = events(username=PROBE, limit=3)
    check("the refusal is on the sign-in log as ADDRESS_THROTTLED with that source",
          ev and ev[0].get("reason") == "ADDRESS_THROTTLED" and ev[0].get("sourceAddress") == src, ev[:1])
    check("the throttle did not count against the account (not locked)", not locked(PROBE))
    st, b = login(PROBE, PASSWORD)
    check("the same account still signs in from another address", st == 200, (st, msg(b)))

    print("== 11. step-up, when the policy lists an access act, is enforced by config-service ==")
    for _ in range(5):
        login(PROBE, WRONG)
    check("the probe is locked for the step-up check", locked(PROBE))
    put_policy({**shipped, "stepUp": {**shipped["stepUp"], "enabled": True, "actions": ["login-unlock"], "maxAgeSeconds": 300}})
    wait_policy(lambda p: p["stepUp"]["enabled"], "step-up on")
    st, b = unlock(PROBE, CHECKER)
    check("unlock without a recent re-authentication is 403 STEP_UP_REQUIRED", st == 403 and "STEP_UP_REQUIRED" in msg(b), (st, msg(b)))
    check("... and the account stays locked", locked(PROBE))
    st, b = login(CHECKER, PASSWORD)
    ctok = must(st, b, "checker login")["token"]
    st, b = call("POST", "/config/api/auth/step-up", {"password": PASSWORD}, token=ctok)
    stepped = must(st, b, "step-up")["token"]
    SECRETS_SEEN.append(stepped)
    check("the stepped-up token carries the re-authentication time", "sua" in claims(stepped), claims(stepped).keys())
    st, b = call("POST", f"/config/api/auth/lockouts/{PROBE}/unlock", {"reason": "e2e: confirmed the failures were the probe's own"},
                 token=stepped)
    check("the same unlock with a stepped-up session succeeds", st == 200, (st, msg(b)))
    check("the probe is unlocked", not locked(PROBE))
    put_policy(shipped)
    wait_policy(lambda p: not p["stepUp"]["enabled"], "step-up restored off")
    check("the shipped policy is restored (step-up OFF)", True)

    print("== 8. no password or token stored anywhere ==")
    blobs = []
    for q in ({"username": PROBE, "limit": 500}, {"username": ADMIN, "limit": 200}, {"limit": 500}):
        blobs.append(json.dumps(events(**q)))
    for t, i in (("Login", PROBE), ("Login", ADMIN)):
        blobs.append(json.dumps(call("GET", f"/config/api/audit/subject?type={t}&id={i}")[1]))
    blobs.append(json.dumps(call("GET", "/config/api/audit")[1]))
    blobs.append(json.dumps(rep))
    blob = "\n".join(blobs)
    leaked = [s[:6] + "…" for s in set(SECRETS_SEEN) if s and len(s) >= 8 and s in blob]
    check(f"none of the {len(set(SECRETS_SEEN))} passwords / tokens used appears in events, audit or report", not leaked, leaked)
    check("no 'password' value field on an event", '"password"' not in blob)

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
