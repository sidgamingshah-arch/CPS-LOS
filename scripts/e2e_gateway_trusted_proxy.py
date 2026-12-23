#!/usr/bin/env python3
"""
e2e_gateway_trusted_proxy — Theme S, F3: the client address behind the load balancer.

A PRIVATE config-service and private gateways on OS-assigned ports (never the shared stack):

  * default (helix.gateway.trusted-proxies empty): an X-Forwarded-For is ignored; the sign-in log records the socket
    peer, and the address-keyed rate bucket is the peer's whatever XFF a caller sends (byte-identical to before);
  * trusted 127.0.0.1/32: the LAST X-Forwarded-For entry is recorded (a caller's entries to its left are ignored,
    two XFF headers are read as one list), a hostname entry or no entry falls back to the peer, and the address-keyed
    rate bucket follows the trusted address;
  * an untrusted peer: the XFF is ignored. Two independent constructions, neither vacuous: a gateway trusting only
    127.0.0.2/32 reached normally (peer 127.0.0.1), and a client whose SOURCE address is bound to 127.0.0.2 against
    the gateway trusting 127.0.0.1/32 (the suite first checks the source address really arrives as 127.0.0.2);
  * under ENFORCED the gateway's own /actuator/health answers 200 without a bearer (the load balancer's target health
    path) and the trusted address is recorded on an open sign-in;
  * every boot refusal (GATEWAY_TRUSTED_PROXIES_INVALID in the log, the process not up).

The XFF values are documentation addresses (203.0.113.0/24, 198.51.100.0/24): once a recorded address is not
loopback, config's loopback exemption stops applying, so the failed sign-ins count against this suite's own config.
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _ai_safety_harness import ROOT, URL_ENV, Results, free_port, wait_health  # noqa: E402

R = Results()
PROCS, TMP = [], []
TAG = uuid.uuid4().hex[:6]


def jar(mod):
    return os.path.join(ROOT, mod, "target", f"{mod}.jar")


def spawn(mod, extra, label, config_port=None):
    port = free_port()
    data = tempfile.mkdtemp(prefix=f"helix-xff-{label}-data-")
    logp = os.path.join(tempfile.mkdtemp(prefix=f"helix-xff-{label}-log-"), f"{label}.log")
    TMP.append(data)
    dead = free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT",
                                                                                           "SPRING_PROFILES_ACTIVE")}
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": data,
                "HELIX_LLM_CONFIG": os.path.join(ROOT, "config", "llm.yml")})
    for name, var in URL_ENV.items():
        env[var] = f"http://127.0.0.1:{config_port if (name == 'config' and config_port) else dead}"
    env.update(extra)
    p = subprocess.Popen(["java", "-Xmx256m", "-XX:TieredStopAtLevel=1", "-jar", jar(mod)], env=env,
                         stdout=open(logp, "w"), stderr=subprocess.STDOUT, cwd=ROOT)
    PROCS.append(p)
    return {"proc": p, "port": port, "log": logp}


def req(port, method, path, body=None, headers=None, source=None, timeout=30):
    """One request; `headers` is a list of (name, value) so a header can repeat; `source` binds the client address."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout,
                                      source_address=(source, 0) if source else None)
    data = json.dumps(body).encode() if body is not None else None
    try:
        conn.putrequest(method, path)
        hdrs = list(headers or [])
        if data is not None:
            hdrs += [("Content-Type", "application/json"), ("Content-Length", str(len(data)))]
        for k, v in hdrs:
            conn.putheader(k, v)
        conn.endheaders(data)
        r = conn.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw.decode() or "null")
        except ValueError:
            return r.status, {"raw": raw.decode(errors="replace")}
    except Exception as e:
        return 0, {"error": str(e)}
    finally:
        conn.close()


CFG = {}


def sign_in_source(gw_port, xff=None, source=None, extra_headers=None):
    """A failed sign-in of a fresh unknown user through the gateway; returns the sourceAddress config recorded."""
    user = f"xff.probe.{TAG}.{uuid.uuid4().hex[:6]}"
    hdrs = [("X-Actor", "probe." + uuid.uuid4().hex[:6])]
    if xff is not None:
        for v in (xff if isinstance(xff, list) else [xff]):
            hdrs.append(("X-Forwarded-For", v))
    hdrs += extra_headers or []
    st, _ = req(gw_port, "POST", "/config/api/auth/login", {"username": user, "password": "Wrong-Password-xff-1"},
                headers=hdrs, source=source)
    ev = []
    for _ in range(10):
        s2, ev = req(CFG["port"], "GET", f"/api/auth/login-events?username={user}",
                     headers=[("X-Actor", "config.admin")])
        if s2 == 200 and ev:
            break
        time.sleep(0.3)
    return st, (ev[0].get("sourceAddress") if isinstance(ev, list) and ev else None)


def burst(gw_port, xff, n, source=None):
    out = []
    for _ in range(n):
        out.append(req(gw_port, "GET", "/config/api/security/mode",
                       headers=[("X-Forwarded-For", xff)] if xff else [], source=source))
    return out


def main():
    for mod in ("config-service", "gateway-service"):
        if not os.path.exists(jar(mod)):
            print(f"missing {jar(mod)}")
            return 1
    cfg = spawn("config-service", {}, "config")
    CFG.update(cfg)
    if not wait_health(cfg["port"], 240):
        print(f"config-service did not come up ({cfg['log']})")
        return 1
    tight = {"HELIX_GATEWAY_LIMITS_RATE_CAPACITY": "3", "HELIX_GATEWAY_LIMITS_RATE_REFILL_PER_SECOND": "0.001"}
    gws = {
        "default": spawn("gateway-service", dict(tight, HELIX_AUTH_MODE="PERMISSIVE"), "gw-default", cfg["port"]),
        "trust": spawn("gateway-service", dict(tight, HELIX_AUTH_MODE="PERMISSIVE",
                                               HELIX_GATEWAY_TRUSTED_PROXIES="127.0.0.1/32"), "gw-trust", cfg["port"]),
        "untrust": spawn("gateway-service", dict(tight, HELIX_AUTH_MODE="PERMISSIVE",
                                                 HELIX_GATEWAY_TRUSTED_PROXIES="127.0.0.2/32"), "gw-untrust",
                         cfg["port"]),
        "enforced": spawn("gateway-service", {"HELIX_AUTH_MODE": "ENFORCED", "HELIX_AUTH_ALLOW_DEV_SECRET": "true",
                                              "HELIX_GATEWAY_TRUSTED_PROXIES": "10.20.0.0/22, 127.0.0.1/32"},
                          "gw-enforced", cfg["port"]),
    }
    bad = {"0.0.0.0/0": "0.0.0.0/0", "::/0": "::/0", "a malformed CIDR": "10.0.0.0/33",
           "a hostname": "alb.internal/24", "an address with no prefix": "10.0.0.1",
           "a /0 beside a good entry": "10.0.0.0/16,0.0.0.0/0"}
    refused = {k: spawn("gateway-service", {"HELIX_AUTH_MODE": "PERMISSIVE", "HELIX_GATEWAY_TRUSTED_PROXIES": v},
                        "gw-refuse", cfg["port"]) for k, v in bad.items()}
    for k, g in gws.items():
        if not wait_health(g["port"], 180):
            print(f"gateway {k} did not come up ({g['log']})")
            return 1
    P = {k: g["port"] for k, g in gws.items()}

    print("== 1. default: no forwarded header is trusted (byte-identical) ==")
    st, src = sign_in_source(P["default"], "203.0.113.5")
    R.check("the sign-in is refused (401) and logged", st == 401 and src is not None, f"{st} {src}")
    R.check("an X-Forwarded-For is ignored: the sign-in log records the socket peer", src == "127.0.0.1", str(src))
    st, src = sign_in_source(P["default"], "198.51.100.9, 203.0.113.5")
    R.check("...a two-entry X-Forwarded-For too", src == "127.0.0.1", str(src))
    res = burst(P["default"], "203.0.113.20", 3) + burst(P["default"], "203.0.113.21", 1)
    R.check("the address bucket is the peer's whatever XFF is sent: three pass, the fourth (another XFF) is 429",
            [s for s, _ in res] == [200, 200, 200, 429], str([s for s, _ in res]))
    R.check("...the refusal names the peer, not the XFF value",
            "127.0.0.1" in json.dumps(res[-1][1]) and "203.0.113" not in json.dumps(res[-1][1]), json.dumps(res[-1][1]))

    print("\n== 2. trusted 127.0.0.1/32: the last X-Forwarded-For entry ==")
    st, src = sign_in_source(P["trust"], "203.0.113.6")
    R.check("the trusted proxy's XFF entry is recorded", src == "203.0.113.6", str(src))
    st, src = sign_in_source(P["trust"], "198.51.100.77, 203.0.113.7")
    R.check("the LAST entry is recorded; a caller's left-hand entry is ignored", src == "203.0.113.7", str(src))
    st, src = sign_in_source(P["trust"], ["198.51.100.78", "203.0.113.8"])
    R.check("two X-Forwarded-For headers are one list: the last entry of the last header", src == "203.0.113.8", str(src))
    st, src = sign_in_source(P["trust"], "2001:db8::17")
    R.check("an IPv6 literal is recorded", src in ("2001:db8:0:0:0:0:0:17", "2001:db8::17"), str(src))
    st, src = sign_in_source(P["trust"], "203.0.113.9, evil.example.com")
    R.check("a hostname as the last entry falls back to the peer (never a DNS lookup)", src == "127.0.0.1", str(src))
    st, src = sign_in_source(P["trust"], "203.0.113.9:443")
    R.check("an address with a port falls back to the peer", src == "127.0.0.1", str(src))
    st, src = sign_in_source(P["trust"], None)
    R.check("no X-Forwarded-For is the peer", src == "127.0.0.1", str(src))
    st, src = sign_in_source(P["trust"], "203.0.113.12", extra_headers=[("X-Helix-Client-Address", "198.51.100.1")])
    R.check("a caller's own X-Helix-Client-Address is still stripped (the trusted XFF is recorded)",
            src == "203.0.113.12", str(src))
    res = burst(P["trust"], "203.0.113.30", 4)
    R.check("the address bucket follows the trusted address: three pass, the fourth is 429",
            [s for s, _ in res] == [200, 200, 200, 429], str([s for s, _ in res]))
    R.check("...the refusal names the client address", "203.0.113.30" in json.dumps(res[-1][1]), json.dumps(res[-1][1]))
    res2 = burst(P["trust"], "203.0.113.31", 1)
    R.check("...another client address has its own bucket (200)", res2[0][0] == 200, str(res2))

    print("\n== 3. an untrusted peer: the XFF is ignored ==")
    st, src = sign_in_source(P["untrust"], "203.0.113.13")
    R.check("a gateway trusting only 127.0.0.2/32, reached from 127.0.0.1: the peer is recorded", src == "127.0.0.1",
            str(src))
    bound = True
    try:
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.2", 0))
    except OSError:
        bound = False
    if bound:
        st, src = sign_in_source(P["trust"], None, source="127.0.0.2")
        R.check("(control) a client bound to source 127.0.0.2 really arrives as 127.0.0.2", src == "127.0.0.2", str(src))
        st, src = sign_in_source(P["trust"], "203.0.113.14", source="127.0.0.2")
        R.check("a peer outside the trusted 127.0.0.1/32: the XFF is ignored, the peer recorded", src == "127.0.0.2",
                str(src))
    else:
        print("  NOTE  127.0.0.2 is not bindable here: the source-address construction is skipped")

    print("\n== 4. ENFORCED ==")
    st, body = req(P["enforced"], "GET", "/actuator/health")
    R.check("the gateway's own /actuator/health answers 200 without a bearer (the target health path)",
            st == 200 and (body or {}).get("status") == "UP", f"{st} {body}")
    st, _ = req(P["enforced"], "GET", "/config/api/masters/ACTOR_ROLE")
    R.check("(control) a routed read without a bearer is 401 under ENFORCED", st == 401, str(st))
    st, src = sign_in_source(P["enforced"], "198.51.100.5, 203.0.113.15")
    R.check("an open sign-in records the trusted address under ENFORCED", src == "203.0.113.15", str(src))

    print("\n== 5. boot refusals ==")
    for k, g in refused.items():
        try:
            g["proc"].wait(timeout=120)
        except Exception:
            pass
        text = open(g["log"], errors="replace").read()
        R.check(f"{k} ({bad[k]}) refuses to boot with GATEWAY_TRUSTED_PROXIES_INVALID",
                g["proc"].poll() is not None and g["proc"].returncode != 0 and "GATEWAY_TRUSTED_PROXIES_INVALID" in text,
                f"rc={g['proc'].poll()} ({g['log']})")
    logs = "".join(open(g["log"], errors="replace").read() for g in gws.values())
    R.check("the trusting gateways log their posture at boot",
            "one trusted hop" in logs and "no forwarded header is trusted" in logs, "")
    return 0


if __name__ == "__main__":
    rc = 1
    try:
        rc = main()
    finally:
        for p in PROCS:
            if p.poll() is None:
                p.terminate()
        for p in PROCS:
            try:
                p.wait(timeout=20)
            except Exception:
                p.kill()
        for d in TMP:
            shutil.rmtree(d, ignore_errors=True)
    print(f"\ne2e_gateway_trusted_proxy: {R.passed} passed, {R.failed} failed")
    sys.exit(1 if (R.failed or rc) else 0)
