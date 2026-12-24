#!/usr/bin/env python3
"""
U2c — the UDIN `http` verifier: a CA certificate's UDIN asked of an internal verification relay
(helix.dms.udin.provider=http, helix-common HttpCertificateVerifier), only on a host the SCAN egress channel approves,
within ONE time budget per document.

SELF-CONTAINED: a private config + counterparty + origination on OS-assigned ports over its own temp HELIX_DATA_DIR,
every *_SERVICE_URL pinned (the Theme C `Stack` harness, wrapped). The relay is scripts/udin_stub.py on 127.0.0.1 (an
OS-assigned port): a contract stub, not the ICAI service.

  origination   HELIX_DMS_UDIN_PROVIDER=http at http://127.0.0.1:<stub>/verify (127.0.0.1 is on the loopback SCAN
                boot list), a short HELIX_DMS_UDIN_TIMEOUT_MS so the per-document budget is measurable.
  counterparty  HELIX_SCAN_EGRESS_ALLOWED_HOSTS=127.0.0.1 and the relay named as localhost:<stub> (NOT on that list).

What is asserted:
  1. The provider read states HTTP and the host, never the path. VERIFIED and NOT_FOUND map to their findings; the
     request body is exactly {udin, membershipNumber} (no document byte, name or subject, no credential header); the
     evidence names verifierHost only. The findings are advisory: neither document is QUARANTINED or REJECTED and no
     UDIN finding is blocking.
  2. Every other answer is NOT VERIFIED with a fixed sentence: 500 (whose body is never quoted), 204, an unknown
     status, malformed, an object followed by more text, an object naming a key twice (never read last-wins), oversize
     (over 4 KB), a redirect (never followed: its target is never hit), slow headers and a stalled body (both
     bounded); a NOT VERIFIED document is not quarantined either.
  3. The budget is per document: five UDINs of one membership number in slow or slow-body mode make ONE call; the
     other four are NOT VERIFIED ("the per-document verification time was spent"), and the upload takes at most one
     budget more than a fast one.
  4. Local checks never call: a membership mismatch, a future year, a CA certificate with no UDIN, an EICAR document.
  5. counterparty: the relay's host is refused before any byte (UDIN_EGRESS_REFUSED audited, SYSTEM, bytesSent 0) —
     ONCE per document: a five-UDIN certificate writes one refusal and five NOT VERIFIED findings; a DATA approval does
     not open it; a SCAN approval (maker-checker) does.
  6. The stored bytes (sha256) and the application of record are byte-identical.

Run:  python3 scripts/e2e_udin_verification.py        (needs: mvn -DskipTests clean package)
"""
import base64
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import udin_stub  # noqa: E402

R = H.Results()
check = R.check

BUDGET_MS = 1500
STALL_S = 8  # well beyond fast + budget + slack, so a bound met is a bound kept
UDIN = "25123456ABCDE00001"
EICAR = rb"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


def cert(udins, membership="123456"):
    lines = "\n".join(f"UDIN: {u}" for u in udins)
    return (f"CERTIFICATE\nWe, Rao & Iyer, Chartered Accountants, certify that the net worth of Relay Test Forgings Ltd "
            f"as at 31 March 2025 was INR 120 crore.\nCA R. Iyer, Partner, Membership No. {membership}\n{lines}\n").encode()


def integrity(base, sid):
    return H.call(base, "GET", f"/api/documents/{sid}/integrity")[1] or {}


def advisory_only(rep):
    """The UDIN findings changed nothing: the document is neither quarantined nor rejected, no UDIN finding blocks."""
    return (rep.get("status") not in (None, "QUARANTINED", "REJECTED")
            and all(f.get("blocking") is False for f in udin_findings(rep)))


def udin_findings(rep):
    return [f for f in rep.get("findings") or [] if str(f.get("code", "")).startswith("UDIN")
            or f.get("code") == "CA_CERTIFICATE_WITHOUT_UDIN"]


def upload_cert(orig, ref, name, content):
    t0 = time.time()
    st, d = H.upload(orig, ref, name, content, content_type="text/plain", declared="OTHER")
    elapsed = time.time() - t0
    sid = (d or {}).get("storedDocId")
    return st, sid, (integrity(orig, sid) if sid else {}), elapsed


def main():
    print("== e2e_udin_verification: U2c — the UDIN http verifier, the SCAN channel, one budget per document ==")
    stub = udin_stub.Stub()
    per = {
        "origination": {"HELIX_DMS_UDIN_PROVIDER": "http", "HELIX_DMS_UDIN_HTTP_URL": f"{stub.base}/verify",
                        "HELIX_DMS_UDIN_TIMEOUT_MS": str(BUDGET_MS)},
        "counterparty": {"HELIX_DMS_UDIN_PROVIDER": "http", "HELIX_DMS_UDIN_HTTP_URL": f"http://localhost:{stub.port}/verify",
                         "HELIX_SCAN_EGRESS_ALLOWED_HOSTS": "127.0.0.1", "HELIX_DMS_UDIN_TIMEOUT_MS": str(BUDGET_MS)},
    }
    stack = H.Stack(["counterparty", "origination", "risk"], {}, "udin-verification", per_service_env=per)
    try:
        stack.start()
        run(stack, stub)
    except Exception as e:  # noqa: BLE001
        check("the suite ran to completion", False, repr(e))
    finally:
        stack.stop()
        stub.stop()
    print(f"\n== e2e_udin_verification: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


def run(stack, stub):
    orig, cpty, cfg = stack.url("origination"), stack.url("counterparty"), stack.url("config")
    cp = H.make_counterparty(stack, "Relay Test Forgings Ltd", "U27300MH2018PLC900005")
    ref = H.make_deal(stack, "Relay Test Forgings Ltd", "Capex", 25_000_000, cp=cp, rated=False)
    app0 = H.canon({k: v for k, v in (H.call(orig, "GET", f"/api/applications/{ref}")[1] or {}).items()
                    if k not in ("documents", "documentCount", "updatedAt")})

    print("\n-- 1. the provider, and the two answers that settle a UDIN --")
    _, prov = H.call(orig, "GET", "/api/documents/integrity/providers")
    cv = (prov or {}).get("certificateVerification") or {}
    check("origination: the UDIN provider is HTTP at host 127.0.0.1; the path is never shown",
          cv.get("provider") == "HTTP" and cv.get("host") == "127.0.0.1" and "127.0.0.1" in str(cv.get("label"))
          and "/verify" not in json.dumps(prov), str(cv))
    stub.set("verified")
    content = cert([UDIN])
    st, sid, rep, fast = upload_cert(orig, ref, "networth_certificate.txt", content)
    f = udin_findings(rep)
    hits = stub.hits("/verify")
    check("VERIFIED: one UDIN_VERIFIED finding", st == 200 and [x.get("code") for x in f] == ["UDIN_VERIFIED"],
          json.dumps(f)[:300])
    ev = (f[0].get("evidence") or {}) if f else {}
    check("...its evidence names verifierProvider HTTP and verifierHost 127.0.0.1, never the path",
          ev.get("verifierProvider") == "HTTP" and ev.get("verifierHost") == "127.0.0.1" and "/verify" not in json.dumps(ev),
          json.dumps(ev))
    check("...the relay got ONE request whose body is exactly {udin, membershipNumber}",
          len(hits) == 1 and hits[0]["body"] == {"udin": UDIN, "membershipNumber": "123456"}, str(hits))
    hd = hits[0]["headers"] if hits else {}
    check("...JSON, with no credential header and nothing of the document (name, subject, text)",
          hd.get("content-type") == "application/json" and "authorization" not in hd and "cookie" not in hd
          and "networth_certificate" not in json.dumps(hits) and "Relay Test" not in json.dumps(hits), str(hd))
    check("...advisory: the document is not quarantined or rejected, the finding is not blocking", advisory_only(rep),
          f"{rep.get('status')} {json.dumps(f)[:200]}")
    _, ver = H.call(orig, "GET", f"/api/documents/{sid}/verify")
    check("...the stored bytes are intact (sha256 of what was uploaded)", (ver or {}).get("intact") is True
          and (ver or {}).get("sha256Expected") == hashlib.sha256(content).hexdigest(), str(ver))
    stub.set("not_found")
    st, sid, rep, warm = upload_cert(orig, ref, "turnover_certificate.txt", cert([UDIN]))
    fast = min(fast, warm)  # a warm baseline: the first upload of a cold JVM is slower
    check("NOT_FOUND: a UDIN_NOT_FOUND (WARN) finding", [x.get("code") for x in udin_findings(rep)] == ["UDIN_NOT_FOUND"],
          json.dumps(udin_findings(rep))[:300])
    check("...advisory: a NOT_FOUND certificate is not quarantined or rejected, the finding is not blocking",
          advisory_only(rep), f"{rep.get('status')} {json.dumps(udin_findings(rep))[:200]}")

    print("\n-- 2. every other answer is NOT VERIFIED, with the verifier's own sentence --")
    cases = [("error500", "answered HTTP 500"), ("nocontent", "answered HTTP 204"),
             ("unknown", "named neither VERIFIED nor NOT_FOUND"), ("malformed", "was not a JSON object"), ("trailing", "was not a JSON object"),
             ("duplicate", "named a key twice"),
             ("oversize", "larger than 4 KB"), ("redirect", "answered HTTP 302"),
             ("slow", "did not answer in time"), ("slowbody", "did not answer in time")]
    for mode, sentence in cases:
        stub.reset()
        stub.set(mode, delay=STALL_S)
        st, sid, rep, elapsed = upload_cert(orig, ref, f"cert_{mode}.txt", cert([UDIN]))
        f = udin_findings(rep)
        detail = ((f[0].get("evidence") or {}).get("verifierDetail") or "") if f else ""
        check(f"{mode}: UDIN_NOT_VERIFIED — {sentence}; the document is not quarantined or rejected",
              st == 200 and [x.get("code") for x in f] == ["UDIN_NOT_VERIFIED"] and sentence in detail
              and advisory_only(rep), f"{st} {rep.get('status')} {json.dumps(f)[:300]}")
        if mode == "duplicate":
            check("...a key named twice is never read last-wins: no UDIN_VERIFIED although the last value is VERIFIED",
                  "UDIN_VERIFIED" not in json.dumps(f), json.dumps(f)[:200])
        if mode == "error500":
            check("...the relay's error body (a path, a token) is never quoted", "internal" not in json.dumps(rep)
                  and "token" not in json.dumps(rep), detail)
        if mode == "redirect":
            check("...the redirect target was never requested", stub.hits("/landing") == [], str(stub.hits()))
        if mode in ("slow", "slowbody"):
            check(f"...bounded: the upload took {elapsed:.1f} s, at most one budget ({BUDGET_MS} ms) beyond a fast one",
                  elapsed <= fast + BUDGET_MS / 1000 + 1.5 < STALL_S, f"{elapsed:.2f} s vs {fast:.2f} s")

    print("\n-- 3. one budget per document --")
    five = [f"25123456ABCDE0000{i}" for i in range(1, 6)]
    for mode in ("slow", "slowbody"):
        stub.reset()
        stub.set(mode, delay=STALL_S)
        st, sid, rep, elapsed = upload_cert(orig, ref, f"five_udins_{mode}.txt", cert(five))
        f = udin_findings(rep)
        spent = [x for x in f if "per-document verification time was spent"
                 in ((x.get("evidence") or {}).get("verifierDetail") or "")]
        check(f"{mode}: five UDINs of one membership number, five NOT_VERIFIED findings",
              len(f) == 5 and all(x.get("code") == "UDIN_NOT_VERIFIED" for x in f), json.dumps(f)[:300])
        check(f"...ONE call reached the relay; the other four say the budget was spent, with no call",
              len(stub.hits("/verify")) == 1 and len(spent) == 4, f"{len(stub.hits('/verify'))} calls, {len(spent)} spent")
        check(f"...the upload took {elapsed:.1f} s: at most one budget beyond a fast one",
              elapsed <= fast + BUDGET_MS / 1000 + 1.5 < STALL_S, f"{elapsed:.2f} s vs {fast:.2f} s")

    print("\n-- 4. the local checks never call --")
    stub.reset()
    st, _, rep, _ = upload_cert(orig, ref, "mismatch_certificate.txt", cert([UDIN], membership="654321"))
    check("a membership mismatch: UDIN_MEMBERSHIP_MISMATCH, no call",
          [x.get("code") for x in udin_findings(rep)] == ["UDIN_MEMBERSHIP_MISMATCH"] and stub.hits() == [],
          json.dumps(udin_findings(rep))[:200])
    st, _, rep, _ = upload_cert(orig, ref, "future_certificate.txt", cert(["99123456ABCDE00001"]))
    check("a future year: UDIN_IMPLAUSIBLE_YEAR, no call",
          [x.get("code") for x in udin_findings(rep)] == ["UDIN_IMPLAUSIBLE_YEAR"] and stub.hits() == [],
          json.dumps(udin_findings(rep))[:200])
    st, _, rep, _ = upload_cert(orig, ref, "no_udin_certificate.txt", cert([]))
    check("a CA certificate with no UDIN: CA_CERTIFICATE_WITHOUT_UDIN, no call",
          [x.get("code") for x in udin_findings(rep)] == ["CA_CERTIFICATE_WITHOUT_UDIN"] and stub.hits() == [],
          json.dumps(udin_findings(rep))[:200])
    st, sid, rep, _ = upload_cert(orig, ref, "eicar_certificate.txt", cert([UDIN]) + EICAR + b"\n")
    matched = [x for x in rep.get("findings") or [] if x.get("code") == "MALWARE_SIGNATURE_MATCHED"]
    check("an EICAR (signature-matched) document carrying a UDIN: stored, checked, INFECTED / QUARANTINED",
          st == 200 and sid and rep.get("scanStatus") == "INFECTED" and rep.get("status") == "QUARANTINED" and matched,
          f"{st} {json.dumps(rep)[:300]}")
    check("...and no UDIN finding, no call", udin_findings(rep) == [] and stub.hits() == [], json.dumps(rep)[:300])

    print("\n-- 5. counterparty: the relay's host must be on the SCAN channel --")
    stub.reset()
    stub.set("verified")
    _, cprov = H.call(cpty, "GET", "/api/documents/integrity/providers")
    check("counterparty: the UDIN provider is HTTP at host localhost",
          ((cprov or {}).get("certificateVerification") or {}).get("host") == "localhost", str(cprov))

    def cp_store(name, udins=(UDIN,)):
        st, d = H.call(cpty, "POST", "/api/documents", {
            "subjectType": "Counterparty", "subjectRef": cp.get("reference"), "filename": name, "contentType": "text/plain",
            "contentBase64": base64.b64encode(cert(list(udins))).decode()}, actor="rm.user")
        return st, integrity(cpty, (d or {}).get("id"))

    def refusals():
        return [e for e in H.audit(stack, "counterparty", "AiSafety", "localhost")
                if e.get("eventType") == "UDIN_EGRESS_REFUSED"]

    st, rep = cp_store("kyc_networth_certificate.txt")
    f = udin_findings(rep)
    check("localhost is not on the SCAN list: NOT VERIFIED, 'not on the SCAN egress allow-list'",
          st == 200 and [x.get("code") for x in f] == ["UDIN_NOT_VERIFIED"]
          and "not on the SCAN egress allow-list" in ((f[0].get("evidence") or {}).get("verifierDetail") or ""),
          f"{st} {json.dumps(f)[:300]}")
    check("...nothing reached the relay", stub.hits() == [], str(stub.hits()))
    ev = [e for e in H.audit(stack, "counterparty", "AiSafety", "localhost") if e.get("eventType") == "UDIN_EGRESS_REFUSED"]
    det = (json.loads(ev[0]["detail"]) if ev and isinstance(ev[0].get("detail"), str) else (ev[0].get("detail") if ev else {})) or {}
    check("...UDIN_EGRESS_REFUSED is audited on the host (SYSTEM, channel SCAN, bytesSent 0)",
          ev and ev[0].get("actorType") == "SYSTEM" and det.get("channel") == "SCAN" and det.get("bytesSent") == 0,
          str(ev)[:300])
    before = len(refusals())
    st, rep = cp_store("kyc_five_udin_certificate.txt", udins=[f"25123456ABCDE0000{i}" for i in range(1, 6)])
    f = udin_findings(rep)
    check("a five-UDIN certificate off the SCAN list: five NOT VERIFIED findings, each 'not on the SCAN egress "
          "allow-list', nothing reached the relay",
          st == 200 and len(f) == 5 and all(x.get("code") == "UDIN_NOT_VERIFIED" and "not on the SCAN egress allow-list"
                                            in ((x.get("evidence") or {}).get("verifierDetail") or "") for x in f)
          and stub.hits() == [], f"{st} {json.dumps(f)[:300]}")
    check("...and ONE UDIN_EGRESS_REFUSED for the document (the egress check runs once per document, not per UDIN)",
          len(refusals()) == before + 1, f"{before} -> {len(refusals())}")
    st, rec = H.call(cfg, "POST", "/api/masters/LLM_EGRESS_ALLOWLIST", {"recordKey": "localhost", "payload": {
        "host": "localhost", "channels": ["DATA"], "purpose": "UDIN relay contract stub (test): DATA only"}},
        actor="config.admin")
    st2, _ = H.approve_master(stack, (rec or {}).get("id"))
    stack.invalidate_llm()
    st3, rep = cp_store("kyc_networth_certificate_2.txt")
    check("a DATA approval for localhost does not open the SCAN channel (still refused, no call)",
          st == 200 and st2 == 200 and [x.get("code") for x in udin_findings(rep)] == ["UDIN_NOT_VERIFIED"]
          and stub.hits() == [], f"{st} {st2} {json.dumps(udin_findings(rep))[:200]}")
    st, rec = H.call(cfg, "POST", "/api/masters/LLM_EGRESS_ALLOWLIST", {"recordKey": "localhost", "payload": {
        "host": "localhost", "channels": ["DATA", "SCAN"], "purpose": "UDIN relay contract stub (test)"}},
        actor="config.admin")
    st2, _ = H.approve_master(stack, (rec or {}).get("id"))
    stack.invalidate_llm()
    st3, rep = cp_store("kyc_networth_certificate_3.txt")
    check("a SCAN approval (maker-checker) opens it: UDIN_VERIFIED, one call",
          st == 200 and st2 == 200 and [x.get("code") for x in udin_findings(rep)] == ["UDIN_VERIFIED"]
          and len(stub.hits("/verify")) == 1, f"{st} {st2} {json.dumps(udin_findings(rep))[:200]} {stub.hits()}")

    print("\n-- 6. safety contract --")
    app1 = H.canon({k: v for k, v in (H.call(orig, "GET", f"/api/applications/{ref}")[1] or {}).items()
                    if k not in ("documents", "documentCount", "updatedAt")})
    check("the application of record is byte-identical", app1 == app0, "")


if __name__ == "__main__":
    main()
