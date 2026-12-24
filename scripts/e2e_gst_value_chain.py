#!/usr/bin/env python3
"""
U3 lane c (c) — GST trading parties as a third, governed source of value-chain leads (F4).

Through the gateway (HELIX_GATEWAY, default the integrated stack), with the external data contract stub
(scripts/external_data_stub.py) on an OS-assigned port registered as a GSTN test provider (retired in `finally`). The
stub's GSTN answer is extended in-process with a `counterparties` list (customers and suppliers, each a GSTIN with a
valid check digit — computed by this suite's own twin of the platform's rule — a legal name, a taxable value and a
period). The OPPORTUNITY_SCORING policy is changed by maker-checker and restored in `finally`.

  A  The policy gate (submit 400): `sources` unknown, duplicated or empty; `gstnMinSharePct` without GSTN listed, 0, or
     over 100. The shipped policy states no `sources` (leads read as before).
  B  The GSTN record lands with its trading parties in canonical shape and the summary counts them per relation and
     sums their value per relation per currency; a party whose GSTIN fails its check digit makes the answer unusable,
     so nothing lands for that counterparty.
  C  Leads ON, no `sources` stated: no GSTN name is a candidate, the view carries no `sources` key, a GSTN party is 409
     LEAD_NOT_IN_VALUE_CHAIN with the pre-U3 text.
  D  `sources` [BORROWER_PROFILE, SCF_PROGRAMME, GSTN], `gstnMinSharePct` 20: the parties at or above 20 % of their
     relation's listed value are candidates (a party already a counterparty by GSTIN is not), each with the record id,
     provider, share and period in its evidence and no GSTIN anywhere; the profile's names stay candidates; a GSTN
     candidate proposes (PROPOSED, contacted false) and an RM head (not the proposer) approves it.
  E  `sources` [GSTN] only: the profile's names are not candidates and a profile name is 409 naming the sources.
  F  The source's state per counterparty: a record whose GSTIN is not the counterparty's own is GSTN_SUBJECT_MISMATCH,
     a counterparty with nothing landed NOT_STATED — each listed under sourcesNotRead, neither yielding a candidate.
  G  Origination unreadable (a private decision-service whose origination is a fault proxy): the view still answers,
     GSTN listed unreadable; a GSTN-only name is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE (never a silent 409).
  H  Nothing contacts anyone and nothing of record moves: the counterparty records are byte-identical.

Run:  python3 scripts/e2e_gst_value_chain.py
"""
import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import call, canon, check, must, q  # noqa: E402

SUF = K.SUF
OP = "/decision/api/opportunities"
MASTER = "/config/api/masters/OPPORTUNITY_SCORING"
OXD = "/origination/api/external-data/counterparties"
RM = f"rm.gst{SUF}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
REAL_SAMPLE = XS.sample
POLICY = {}
FAULT = "origination-service unavailable (test fault)"


def gstin(n):
    """A GSTIN with a valid check digit (an independent twin of the platform's rule), distinct per (run, n)."""
    letters = "".join(chr(ord("A") + int(c)) for c in SUF[:5])
    body = f"27{letters}{SUF[5:9]}{chr(ord('A') + n % 26)}{B36[1 + n // 26]}Z"
    s = 0
    for i, ch in enumerate(body):
        p = B36.index(ch) * (1 if i % 2 == 0 else 2)
        s += p // 36 + p % 36
    return body + B36[(36 - s % 36) % 36]


def broken(g):
    return g[:-1] + ("0" if g[-1] != "0" else "1")


def make_cp(tag, gst, profile=None):
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"GV{tag[:6].upper()}{SUF}",
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False, "rmId": RM}
    if gst:
        body["gstin"] = gst
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")
    prof = {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}
    prof.update(profile or {})
    must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", prof, actor=RM), f"profile {tag}")
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def party(g, name, rel, value):
    return {"gstin": g, "legalName": name, "relation": rel, "taxableValue": value, "currency": "INR",
            "periodFrom": "2025-04", "periodTo": "2026-03"}


def submit_policy(payload, approve=True, maker="config.admin"):
    st, rec = call("POST", MASTER, {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload,
                                    "comment": "e2e_gst_value_chain"}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def policy_with(**leads):
    p = copy.deepcopy(POLICY["payload"])
    vl = p.setdefault("valueChainLeads", {})
    vl["enabled"] = True
    for k in ("sources", "gstnMinSharePct"):
        vl.pop(k, None)
    vl.update(leads)
    return p


def provider_payload(code, port, prefix, approved=True):
    return {"providerName": f"{code} (contract stub)", "domain": "GSTN", "baseUrl": f"http://127.0.0.1:{port}/{prefix}",
            "host": "127.0.0.1", "path": "/v1/gstn", "licenceReference": f"LIC-TEST-{code}",
            "coverage": "All GST registrations (test)", "quota": {"calls": 100, "period": "MONTH"}, "unitCost": 5.0,
            "currency": "INR", "refreshDays": 30, "approved": approved, "timeoutMs": 3000, "contractVersion": "1"}


def leads():
    st, b = call("GET", f"{OP}/leads", actor=RM, timeout=300)
    return must(st, b, "leads")


def names(view, ref=None):
    return {(c["leadName"], c["relation"]) for c in view.get("candidates") or [] if ref is None or c["sourceCounterpartyRef"] == ref}


def not_read(view, ref):
    return next((n for n in view.get("sourcesNotRead") or [] if n.get("sourceCounterpartyRef") == ref), None)


def body(_provider):
    K.seed_actor(RM, "GST value-chain RM (U3 suite)", ["RM"])
    K.invalidate_rbac()
    _, rec = call("GET", f"{MASTER}/DEFAULT")
    POLICY["payload"] = copy.deepcopy((rec or {}).get("payload"))
    vl0 = (POLICY["payload"] or {}).get("valueChainLeads") or {}

    print("\n-- A. the policy gate --")
    check("the shipped policy states no value-chain lead sources (leads read as before)",
          POLICY["payload"] is not None and "sources" not in vl0 and "gstnMinSharePct" not in vl0, canon(vl0))
    for what, leadkw, word in (
            ("an unknown source", {"sources": ["GSTN", "WEBSITE"]}, "sources"),
            ("a duplicated source", {"sources": ["GSTN", "GSTN"]}, "sources"),
            ("an empty source list", {"sources": []}, "sources"),
            ("gstnMinSharePct without GSTN listed", {"sources": ["BORROWER_PROFILE"], "gstnMinSharePct": 10}, "gstnMinSharePct"),
            ("gstnMinSharePct 0", {"sources": ["GSTN"], "gstnMinSharePct": 0}, "gstnMinSharePct"),
            ("gstnMinSharePct over 100", {"sources": ["GSTN"], "gstnMinSharePct": 101}, "gstnMinSharePct")):
        st, b = submit_policy(policy_with(**leadkw), approve=False)
        check(f"{what}: 400 naming {word}", st == 400 and word in canon(b), f"{st} {canon(b)[:300]}")

    print("\n-- B. the GSTN record lands with its trading parties --")
    g_a, g_b, g_m, g_x = gstin(1), gstin(2), gstin(3), gstin(4)
    g_c1, g_c2, g_c3, g_s2, g_other = gstin(11), gstin(12), gstin(13), gstin(14), gstin(15)
    prof_supplier = f"Profile Supplier {SUF}"
    c1, c2, c3, s2 = (f"Gst Customer One {SUF}", f"Gst Customer Two {SUF}", f"Gst Customer Three {SUF}",
                      f"Gst Supplier Two {SUF}")
    cp_b = make_cp("GstKnown", g_b)          # a supplier of A's that is already a counterparty (by GSTIN)
    cp_a = make_cp("GstA", g_a, profile={"keySuppliers": [prof_supplier]})
    cp_m = make_cp("GstMismatch", g_m)
    cp_n = make_cp("GstNone", gstin(5))
    cp_x = make_cp("GstBroken", g_x)
    parties = {
        g_a: [party(g_c1, c1, "CUSTOMER", 600_000_000), party(g_c2, c2, "CUSTOMER", 300_000_000),
              party(g_c3, c3, "CUSTOMER", 100_000_000), party(g_b, cp_b["legalName"], "SUPPLIER", 500_000_000),
              party(g_s2, s2, "SUPPLIER", 500_000_000)],
        g_m: [party(gstin(16), f"Mismatch Customer {SUF}", "CUSTOMER", 900_000_000)],
        g_x: [party(broken(gstin(17)), f"Broken Customer {SUF}", "CUSTOMER", 900_000_000)],
    }
    record_gstin = {g_m: g_other}   # the provider answers with another GSTIN than the one asked on

    def sample(domain, subject, mode):
        d = REAL_SAMPLE(domain, subject, mode)
        if domain == "gstn" and subject.get("gstin") in parties:
            d = dict(d)
            d["gstin"] = record_gstin.get(subject["gstin"], subject["gstin"])
            d["counterparties"] = parties[subject["gstin"]]
        return d

    XS.sample = sample
    stub = XS.Stub()
    code, prefix = f"GV_GSTN_{SUF}", f"gvgstn{SUF.lower()}"
    before = {}
    try:
        must(*govern_provider(code, stub.port, prefix), "register the GSTN test provider")
        for cp in (cp_a, cp_b, cp_m, cp_n, cp_x):
            before[cp["id"]] = cp_state(cp["id"])
        for cp in (cp_a, cp_m):
            st, b = call("POST", f"{OXD}/{q(cp['reference'])}/GSTN/fetch", {"providerCode": code}, actor="analyst.user")
            check(f"{cp['legalName']}: the GSTN answer LANDS in origination", st == 200 and b.get("outcome") == "LANDED",
                  f"{st} {canon(b)[:300]}")
        _, pan = call("GET", f"{OXD}/{q(cp_a['reference'])}")
        rec_a = next((d for d in (pan or {}).get("domains") or [] if d.get("domain") == "GSTN"), {}).get("record") or {}
        listed = (rec_a.get("data") or {}).get("counterparties") or []
        check("the record carries the five trading parties in canonical shape, sorted by relation then GSTIN",
              len(listed) == 5 and [p["relation"] for p in listed] == ["CUSTOMER"] * 3 + ["SUPPLIER"] * 2
              and all(set(p) >= {"gstin", "legalName", "relation", "taxableValue", "currency", "periodFrom", "periodTo"}
                      for p in listed), canon(listed)[:400])
        summ = rec_a.get("summary") or {}
        check("...the summary counts them per relation and sums their value per relation per currency",
              summ.get("counterpartiesListed") == {"CUSTOMER": 3, "SUPPLIER": 2}
              and summ.get("counterpartyValueBy") == {"CUSTOMER": {"INR": 1_000_000_000}, "SUPPLIER": {"INR": 1_000_000_000}},
              canon({k: summ.get(k) for k in ("counterpartiesListed", "counterpartyValueBy")}))
        st, b = call("POST", f"{OXD}/{q(cp_x['reference'])}/GSTN/fetch", {"providerCode": code}, actor="analyst.user")
        _, panx = call("GET", f"{OXD}/{q(cp_x['reference'])}")
        gx = next((d for d in (panx or {}).get("domains") or [] if d.get("domain") == "GSTN"), {})
        check("a party GSTIN failing its check digit: the answer is unusable and nothing lands",
              (b or {}).get("outcome") != "LANDED" and gx.get("state") == "NOT_STATED", f"{st} {canon(b)[:300]} / {canon(gx)[:200]}")

        print("\n-- C. leads ON, no sources stated: as before --")
        must(*submit_policy(policy_with()), "leads on, no sources")
        v0 = leads()
        check("no GSTN party is a candidate; the profile's name is", not ({(c1, "CUSTOMER"), (s2, "SUPPLIER")} & names(v0))
              and (prof_supplier, "SUPPLIER") in names(v0, cp_a["reference"]), canon(sorted(names(v0)))[:300])
        check("...the view carries no sources / sourcesNotRead key", "sources" not in v0 and "sourcesNotRead" not in v0,
              canon(list(v0.keys())))
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c1,
                                             "relation": "CUSTOMER"}, actor=RM)
        check("...a GSTN party is 409 LEAD_NOT_IN_VALUE_CHAIN with the pre-U3 text",
              st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b) and "borrower profile or a supply-chain programme" in K.msg(b),
              f"{st} {b}")

        print("\n-- D. sources incl. GSTN, gstnMinSharePct 20 --")
        must(*submit_policy(policy_with(sources=["BORROWER_PROFILE", "SCF_PROGRAMME", "GSTN"], gstnMinSharePct=20)),
             "sources incl GSTN")
        v1 = leads()
        na = names(v1, cp_a["reference"])
        check("the parties at or above 20 % are candidates (60 %, 30 %, 50 %); 10 % is not",
              {(c1, "CUSTOMER"), (c2, "CUSTOMER"), (s2, "SUPPLIER")} <= na and (c3, "CUSTOMER") not in na, canon(sorted(na)))
        check("...a party already a counterparty by GSTIN is not a candidate", (cp_b["legalName"], "SUPPLIER") not in na, "")
        check("...the profile's name stays a candidate", (prof_supplier, "SUPPLIER") in na, "")
        ev = next((c for c in v1["candidates"] if c["leadName"] == c1), {}).get("evidence") or ""
        check("...evidence names the record id, the provider, the share and the period",
              str(rec_a.get("id")) in ev and code in ev and "60%" in ev and "2025-04" in ev and "2026-03" in ev, ev)
        alltext = json.dumps(v1)
        check("...no GSTIN of a party appears anywhere in the view",
              not any(g in alltext for g in (g_c1, g_c2, g_c3, g_s2, g_b)), "")
        check("...the view names the sources the policy states", v1.get("sources") == ["BORROWER_PROFILE", "SCF_PROGRAMME", "GSTN"]
              and "GSTN" in (v1.get("statement") or ""), canon({k: v1.get(k) for k in ("sources", "statement")}))
        st, l1 = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c1,
                                              "relation": "CUSTOMER", "note": "large customer"}, actor=RM)
        check("a GSTN candidate proposes: PROPOSED, contacted false, the GSTN evidence kept",
              st == 200 and l1.get("status") == "PROPOSED" and l1.get("contacted") is False
              and code in (l1.get("evidence") or "") and g_c1 not in json.dumps(l1), f"{st} {l1}")
        st, b = call("POST", f"{OP}/leads/{(l1 or {}).get('id')}/decision", {"approve": True}, actor=RM)
        check("...its proposer cannot approve it (403)", st == 403, f"{st} {b}")
        st, ap = call("POST", f"{OP}/leads/{(l1 or {}).get('id')}/decision", {"approve": True, "note": "fine"}, actor="rm.head")
        check("...an RM head approves it; contacted stays false", st == 200 and ap.get("status") == "APPROVED"
              and ap.get("contacted") is False, f"{st} {ap}")
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c3,
                                             "relation": "CUSTOMER"}, actor=RM)
        check("a party under the share floor is 409, naming the sources", st == 409 and "GSTN" in K.msg(b), f"{st} {b}")

        print("\n-- F. the source's state per counterparty --")
        m = not_read(v1, cp_m["reference"])
        check("a record for another GSTIN: GSTN_SUBJECT_MISMATCH, listed under sourcesNotRead, no candidate",
              (m or {}).get("state") == "GSTN_SUBJECT_MISMATCH" and not names(v1, cp_m["reference"]), canon(m))
        n = not_read(v1, cp_n["reference"])
        check("nothing landed: NOT_STATED with the reason, not marked unreadable",
              (n or {}).get("state") == "NOT_STATED" and n.get("reason") and not n.get("unreadable"), canon(n))
        check("...no GSTIN in any state's reason", not any(g in json.dumps(v1.get("sourcesNotRead"))
                                                            for g in (g_m, g_other, g_a)), canon(v1.get("sourcesNotRead"))[:300])

        print("\n-- E. sources [GSTN] only --")
        must(*submit_policy(policy_with(sources=["GSTN"], gstnMinSharePct=20)), "sources GSTN only")
        v2 = leads()
        check("the profile's name is not a candidate; the GSTN parties are",
              (prof_supplier, "SUPPLIER") not in names(v2) and (c2, "CUSTOMER") in names(v2), canon(sorted(names(v2)))[:300])
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": prof_supplier,
                                             "relation": "SUPPLIER"}, actor=RM)
        check("...a profile name is 409, the message naming the policy's sources",
              st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b) and "(GSTN)" in K.msg(b), f"{st} {b}")

        print("\n-- G. origination unreadable (private decision-service) --")
        private_case(cp_a, c2)

        print("\n-- H. nothing of record moved --")
        for cp in (cp_a, cp_b, cp_m, cp_n, cp_x):
            check(f"{cp['legalName']}: the counterparty record is byte-identical", cp_state(cp["id"]) == before[cp["id"]], "")
    finally:
        XS.sample = REAL_SAMPLE
        if POLICY.get("payload") is not None:
            st, b = submit_policy(POLICY["payload"])
            check("the policy is restored", st == 200, f"{st} {b}")
        try:
            govern_provider(code, stub.port, prefix, approved=False)
        except BaseException as e:  # noqa: BLE001
            check("the test provider was retired", False, str(e))
        stub.stop()


def govern_provider(code, port, prefix, approved=True):
    st, rec = call("POST", "/config/api/masters/EXTERNAL_DATA_PROVIDER",
                   {"recordKey": code, "jurisdiction": None, "payload": provider_payload(code, port, prefix, approved)},
                   actor="config.admin")
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def cp_state(cp_id):
    _, c = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    c = c if isinstance(c, dict) else {}
    return canon({k: c.get(k) for k in ("legalName", "gstin", "rmId", "lifecycleStatus", "kycStatus", "sector")})


def fault_proxy(upstream):
    class P(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            if self.path.startswith("/api/external-data/counterparties/"):
                out = json.dumps({"status": 503, "message": FAULT}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else None
            req = urllib.request.Request(upstream + self.path, data=data, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection", "accept-encoding"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), P)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def private_call(port, method, path, body=None, actor=RM):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("X-Actor", actor)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode()[:400]}


def private_case(cp_a, gst_only_name):
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the origination-outage case boots a private decision-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    proxy = fault_proxy("http://127.0.0.1:8083")
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": 8082, "origination": None, "risk": 8084, "decision": None,
              "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "origination":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "decision":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"
    data_dir = tempfile.mkdtemp(prefix="gst-value-chain-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = H.wait_health(port, 180)
        check("a private decision-service came up (its origination answers the GSTN read 503)", up)
        if not up:
            return
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        check("the leads view still answers 200", st == 200, f"{st} {canon(v)[:300]}")
        nr = not_read(v or {}, cp_a["reference"])
        check("...GSTN listed NOT_STATED, unreadable, with the upstream's reason",
              (nr or {}).get("state") == "NOT_STATED" and nr.get("unreadable") is True and FAULT in (nr.get("reason") or ""),
              canon(nr))
        st, b = private_call(port, "POST", "/api/opportunities/leads", {"sourceCounterpartyRef": cp_a["reference"],
                                                                        "leadName": gst_only_name, "relation": "CUSTOMER"})
        check("a GSTN-only name is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE, never a silent 409",
              st == 502 and "VALUE_CHAIN_SOURCE_UNAVAILABLE" in canon(b), f"{st} {canon(b)[:300]}")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        proxy.shutdown()
        shutil.rmtree(data_dir, ignore_errors=True)


def main(provider):
    body(provider)


if __name__ == "__main__":
    K.main_with("e2e_gst_value_chain", main)
