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
     last sign-in is stated, acts are counted per service, and a service-only / RM reader is refused;
  9. the gateway owns the caller-origin headers: a caller's X-Helix-Client-Address / -Agent never land on the log;
     the gateway reports the peer it accepted and the caller's User-Agent (from a non-loopback address of this host,
     that address — never its own hop);
 10. the per-address throttle, under a governed threshold lowered to 5 and restored: driven ALWAYS against
     config-service directly with a TEST-NET X-Forwarded-For (its last entry is the source, a caller's entry to its
     left never is), and THROUGH THE GATEWAY from that non-loopback address when this host has one (the login and
     the step-up); each is refused with the same words, the account is not locked, and each address signs in again
     once restored; the policy read states the loopback exemption (boot switch
     helix.auth.address-throttle.exempt-loopback) and, when on, a loopback source the gateway reports is never
     throttled.
"""
import base64
import calendar
import json
import os
import re
import socket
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


def call(method, path, body=None, actor=None, headers=None, token=None, base=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", UA)
    if actor is not None:
        req.add_header("X-Actor", actor)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with OPENER.open(req, timeout=timeout) as r:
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


def login(user, pw, ttl=None, base=None):
    SECRETS_SEEN.append(pw)
    body = {"username": user, "password": pw}
    if ttl is not None:
        body["ttlSeconds"] = ttl
    st, b = call("POST", "/config/api/auth/login", body, base=base)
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


def is_loopback(addr):
    a = (addr or "").strip().lower()
    if a.startswith("[") and a.endswith("]"):
        a = a[1:-1]
    return a.startswith("127.") or a in ("::1", "0:0:0:0:0:0:0:1", "localhost") or a.startswith("::ffff:127.")


def is_ip_literal(host):
    for fam in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.inet_pton(fam, host)
            return True
        except (OSError, ValueError):
            pass
    return False


def alt_gateway_candidates():
    """The gateway reached through a NON-loopback address of this host, so the peer it accepts is not loopback.

    HELIX_GATEWAY_ALT_URL wins when set. Otherwise only when GW is on loopback (the shared run-all stack): the host's
    own non-loopback IPv4 addresses, on GW's scheme and port (the gateway binds every interface). A UDP connect sends
    no packet; it only asks the kernel which local address the default route would use."""
    env = os.environ.get("HELIX_GATEWAY_ALT_URL")
    if env:
        return [env.rstrip("/")]
    u = urllib.parse.urlsplit(GW)
    if not is_loopback(u.hostname or ""):
        return []
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        ips += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    port = u.port or (443 if u.scheme == "https" else 80)
    out = []
    for ip in ips:
        url = f"{u.scheme}://{ip}:{port}"
        if not is_loopback(ip) and url not in out:
            out.append(url)
    return out


def epoch(iso_text):
    """An Instant.toString() value as epoch seconds (fractions of any length), or None."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z$", str(iso_text or ""))
    if not m:
        return None
    return calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")) + float("0" + (m.group(2) or ".0"))


def throttle_failures_from(address, window_minutes):
    """The failures from one source address config-service counts toward its throttle (LOGIN_FAILED / STEP_UP_FAILED,
    BAD_PASSWORD / UNKNOWN_USER) within the window, read off the sign-in log. A minute is left off the window so the
    count can only be LOW: driving a few too many failures is harmless, too few would leave the throttle unmet."""
    since = time.time() - window_minutes * 60 + 60
    n = 0
    for typ in ("LOGIN_FAILED", "STEP_UP_FAILED"):
        for e in events(type=typ, limit=1000):
            at = epoch(e.get("occurredAt"))
            if (e.get("sourceAddress") == address and e.get("reason") in ("BAD_PASSWORD", "UNKNOWN_USER")
                    and at is not None and at >= since):
                n += 1
    return n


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
    # The log reads ONE filter (actor wins; a `type` beside it is ignored), so the event type is checked here: the
    # probe's latest event by actor must be the LOGOUT itself, not the sign-in just before it.
    ev = events(actor=PROBE, limit=3)
    check("a LOGOUT event names the principal (the probe's latest event)",
          ev and ev[0].get("eventType") == "LOGOUT" and ev[0].get("actorKey") == PROBE, ev[:1])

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
    # The log reads ONE filter (username first; a `type` beside it is ignored), so the event type is checked here.
    ev = events(username=PROBE, limit=1)
    check("the forged-header sign-in is the probe's latest event, LOGIN_SUCCEEDED",
          ev and ev[0].get("eventType") == "LOGIN_SUCCEEDED", ev[:1])
    check("a caller's X-Helix-Client-Address never becomes the recorded source address",
          ev and ev[0].get("sourceAddress") != "198.51.100.9", ev[:1])
    check("a caller's X-Helix-Client-Agent never becomes the recorded user agent",
          ev and ev[0].get("userAgent") != "forged-agent/1", ev[:1])
    # review e-security #0: the gateway reports the caller on EVERY routed request (the login and the step-up
    # included): the address of the connection it accepted, and the caller's own User-Agent.
    check("the recorded user agent is the caller's own User-Agent, as the gateway reports it",
          ev and ev[0].get("userAgent") == UA, ev[:1])
    loop_src = ev[0].get("sourceAddress") if ev else None
    if is_loopback(urllib.parse.urlsplit(GW).hostname or ""):
        check("from this harness on loopback the recorded source is the loopback peer the gateway accepted",
              is_loopback(loop_src), ev[:1])
    alt, alt_src = None, None
    for cand in alt_gateway_candidates():
        try:
            st, _ = call("GET", "/auth/mode", base=cand, timeout=5)
        except OSError:
            continue
        if st != 200:
            continue
        st, b = login(PROBE, PASSWORD, base=cand)
        if st != 200:
            continue
        e = events(username=PROBE, limit=1)
        src = e[0].get("sourceAddress") if e and e[0].get("eventType") == "LOGIN_SUCCEEDED" else None
        alt, alt_src = cand, src
        host = urllib.parse.urlsplit(cand).hostname or ""
        check("through the gateway from a NON-loopback address, the recorded source is that address, never the "
              "gateway's own hop to config-service", src is not None and not is_loopback(src)
              and (src == host or not is_ip_literal(host)), (cand, e[:1]))
        break
    if alt is None:
        print("  NOTE  no non-loopback address of this host reaches the gateway (set HELIX_GATEWAY_ALT_URL to one that "
              "does): the gateway-reported source and section 10's drive through the gateway cannot be proved here")

    print("== 10. one source address cannot lock every account out ==")
    # The loopback exemption is a boot switch (helix.auth.address-throttle.exempt-loopback, default true), stated on
    # the policy read so a deployment behind a same-host proxy or mesh sidecar can see it is on.
    thr = pol.get("addressThrottle") or {}
    check("the policy read states whether a gateway-reported loopback source is address-throttled, and the setting "
          "that decides it", isinstance(thr.get("loopbackExempt"), bool)
          and thr.get("setting") == "helix.auth.address-throttle.exempt-loopback" and bool(thr.get("note")), thr)
    loop_exempt = thr.get("loopbackExempt") is True
    if not loop_exempt:
        print("  NOTE  this stack throttles loopback too (exempt-loopback=false): the loopback exemption is not proved")
    # The throttle counts BAD_PASSWORD / UNKNOWN_USER failures per source address within the window; a loopback source
    # the GATEWAY reports is exempt (the stack's own host) while exempt-loopback is true, as run-all.sh boots it, so
    # every suite on this host, this one included, can never trip it. The section drives it under a governed
    # threshold lowered to its minimum (5) and restored in `finally`, from addresses that are never the stack's own:
    #   (a) ALWAYS: config-service reached DIRECTLY (inside the trust boundary, no gateway report) with a TEST-NET-3
    #       X-Forwarded-For, so ClientOrigin's fallback (the LAST entry; anything a caller put to its left is ignored)
    #       is the source — not gateway-reported, so throttled whatever the loopback switch says;
    #   (b) when this host has a non-loopback address that reaches the gateway: THROUGH THE GATEWAY from it, so the
    #       source is the peer the gateway accepted and reports.
    # Each address is left with at most a handful of counted failures, far below the shipped 20, so no throttled
    # address outlives the section (proved at its end).
    low = 5
    window = pol["windowMinutes"]
    direct_src = f"203.0.113.{int(time.time()) % 200 + 20}"   # TEST-NET-3: never a real caller
    direct_xff = "198.51.100.77, " + direct_src               # a caller's own entry to the LEFT is never the source

    def direct_login(user, pw):
        SECRETS_SEEN.append(pw)
        st, b = call("POST", "/api/auth/login", {"username": user, "password": pw},
                     headers={"X-Forwarded-For": direct_xff}, base=CONFIG, timeout=30)
        if st == 200 and isinstance(b, dict) and b.get("token"):
            SECRETS_SEEN.append(b["token"])
        return st, b

    try:
        direct_ok = call("GET", "/api/auth/policy", base=CONFIG, timeout=10)[0] == 200
    except OSError as e:
        direct_ok = False
        print(f"  NOTE  config-service not reachable directly at {CONFIG}: {e}")
    check(f"config-service is reachable directly at HELIX_CONFIG_URL ({CONFIG}) for the X-Forwarded-For drive",
          direct_ok)
    gw_drive = alt is not None and alt_src is not None and not is_loopback(alt_src)
    if not gw_drive:
        print("  NOTE  no non-loopback source reaches the gateway here: the throttle is proved on the direct drive only")
    direct_before = throttle_failures_from(direct_src, window) if direct_ok else 0
    alt_before = throttle_failures_from(alt_src, window) if gw_drive else 0
    # the session for the step-up check, taken before the threshold is lowered (a stack with exempt-loopback=false
    # throttles loopback at 5 too, and sections 2-4 left more failures than that from it)
    st, b = login(PROBE, PASSWORD)
    stok = must(st, b, "login from loopback for the step-up")["token"]
    put_policy({**shipped, "maxFailuresPerAddress": low})
    try:
        wait_policy(lambda p: p.get("maxFailuresPerAddress") == low, "address throttle at its governed minimum")
        if direct_ok:
            refusals = set()
            for i in range(max(0, low - direct_before)):
                st, b = direct_login(f"no-such-user-{RUNTAG}-d{i}", WRONG)
                refusals.add((st, msg(b)))
            st, b = direct_login(PROBE, PASSWORD)
            check(f"after {low} failures (the governed threshold) from one X-Forwarded-For source, config-service "
                  "reached directly refuses even the right password from it (401)", st == 401, (st, msg(b)))
            refusals.add((st, msg(b)))
            check("... with the same words as any other refusal", {r[1] for r in refusals} == {refusal}, refusals)
            ev = events(username=PROBE, limit=1)
            check("the refusal is on the sign-in log as LOGIN_FAILED / ADDRESS_THROTTLED with the LAST X-Forwarded-For "
                  "entry as the source (never the caller's entry to its left)",
                  ev and ev[0].get("eventType") == "LOGIN_FAILED" and ev[0].get("reason") == "ADDRESS_THROTTLED"
                  and ev[0].get("sourceAddress") == direct_src, ev[:1])
            check("the throttle did not count against the account (not locked)", not locked(PROBE))
        if gw_drive:
            refusals = set()
            for i in range(max(0, low - alt_before)):
                st, b = login(f"no-such-user-{RUNTAG}-{i}", WRONG, base=alt)
                refusals.add((st, msg(b)))
            st, b = login(PROBE, PASSWORD, base=alt)
            check(f"after {low} failures (the governed threshold) from one address THROUGH THE GATEWAY, even the right "
                  "password from it is refused 401", st == 401, (st, msg(b)))
            refusals.add((st, msg(b)))
            check("... with the same words as any other refusal", {r[1] for r in refusals} == {refusal}, refusals)
            ev = events(username=PROBE, limit=3)
            check("the refusal is on the sign-in log as LOGIN_FAILED / ADDRESS_THROTTLED with the address the gateway "
                  "accepted", ev and ev[0].get("eventType") == "LOGIN_FAILED" and ev[0].get("reason") == "ADDRESS_THROTTLED"
                  and ev[0].get("sourceAddress") == alt_src, ev[:1])
            check("the throttle did not count against the account (not locked)", not locked(PROBE))
            st, b = call("POST", "/config/api/auth/step-up", {"password": PASSWORD}, token=stok, base=alt)
            check("a step-up through the gateway from the throttled address is refused too (401, the same words)",
                  st == 401 and msg(b) == refusal, (st, msg(b)))
            ev = events(username=PROBE, limit=1)
            check("... recorded STEP_UP_FAILED / ADDRESS_THROTTLED with that address",
                  ev and ev[0].get("eventType") == "STEP_UP_FAILED" and ev[0].get("reason") == "ADDRESS_THROTTLED"
                  and ev[0].get("sourceAddress") == alt_src, ev[:1])
        if loop_src and is_loopback(loop_src) and loop_exempt:
            loop_failures = throttle_failures_from(loop_src, window)
            st, b = login(PROBE, PASSWORD)
            check(f"the loopback source the gateway reports is exempt: {loop_failures} counted failures from it in "
                  f"the window (threshold {low}) and the right password still signs in",
                  st == 200 and loop_failures >= low, (st, loop_failures))
    finally:
        put_policy(shipped)
        wait_policy(lambda p: p.get("maxFailuresPerAddress") == 20, "address throttle restored")
        print("  (policy restored to the shipped values)")
    if direct_ok:
        st, b = direct_login(PROBE, PASSWORD)
        check("with the shipped threshold restored the X-Forwarded-For source signs in again: no throttled address is "
              "left behind", st == 200, (st, msg(b)))
    if gw_drive:
        st, b = login(PROBE, PASSWORD, base=alt)
        check("with the shipped threshold restored the same address signs in again through the gateway: no throttled "
              "address is left behind for any later suite", st == 200, (st, msg(b)))
    st, b = login(PROBE, PASSWORD)
    check("the same account still signs in from loopback", st == 200, (st, msg(b)))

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
