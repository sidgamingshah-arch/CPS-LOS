#!/usr/bin/env python3
"""
U4 lane e — India adapters II: litigation, news and sanctions WIRE MAPPINGS, a person-screening mapping, and a consumer
bureau for individuals (docs/INTEGRATIONS.md §2d-W, docs/INDIVIDUALS.md §15).

Every wire shape is invented (scripts/external_data_wire_shapes_2.py); no real provider, host or licence is involved.
SELF-CONTAINED: a private stack (config, counterparty, origination, decision) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness), the contract stub on an OS-assigned port, the
DATA egress boot list 127.0.0.1 only. Probe providers are WIRE2_E2E_<D> (mapped) and WIRE2C_E2E_<D> (canonical twin),
governed maker-checker; every probe is switched off in `finally`.

Tier 1
  1. the catalogue: the new codes, synthetic, with connector (and emits for FACTS); U3 lane e's four unchanged.
  2. the validator: a mapping on another domain's provider, a sanctions mapping on a FACTS domain: 400, nothing pending;
     a valid mapped record is maker-checker.
  3. litigation equivalence (mapped vs twin), spot values, unusable answers (INVALID_RESPONSE, metered, path + code,
     never a value, fallback).
  4. news equivalence; bad_scale / bad_url unusable.
  5. sanctions: OPEN hits equal to the twin's; empty_hits NO_MATCH; no_record / bad_scale / bad_score / unknown_list
     NOT_PERFORMED with no hit opened.
  6. minimisation: the envelope plus legalName only.
  7. domain drift: the SCREENING_RT record edited after approval refuses the mapped call before any byte leaves.
  8. canonical providers unchanged.
Every tier
 21. nothing of record moves.

Run:  python3 scripts/e2e_india_adapters_2.py        (needs: mvn -DskipTests clean package)
"""
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import external_data_stub as XS  # noqa: E402
import external_data_wire_shapes_2 as W2  # noqa: E402
import e2e_connector_hub as D3  # noqa: E402
import e2e_india_adapters_1 as I1  # noqa: E402

R = H.Results()
check = R.check
XD = "/api/external-data"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CODE = {s: v["code"] for s, v in W2.SHAPES.items()}
U3_CODES = ["SYNTH_REGISTRY_WIRE_1", "SYNTH_COMMERCIAL_BUREAU_WIRE_1", "SYNTH_CRILC_WIRE_1", "SYNTH_GST_RETURNS_WIRE_1"]
NEW_CODES = [CODE[s] for s in ("litigation_v1", "news_v1", "sanctions_v1", "consumer_bureau_v1", "person_sanctions_v1")]
WATCHED = ("SCREENING_RT", "SCREENING_RT_PERSON", "BH_EKYC", "BH_CREDIT_BUREAU", "LITIGATION", "NEWS")


def msg(b):
    return json.dumps(b) if not isinstance(b, str) else b


def floats(o):
    return I1.strip_amounts(o)


class Wire:
    def __init__(self, stack, stub):
        self.stack, self.stub = stack, stub
        self.hub = D3.Hub(stack, stub)
        self.cfg, self.cp = self.hub.cfg, self.hub.cp
        self.probes = set()

    def payload(self, code, shape, prefix, mapped=True, host="127.0.0.1", approved=True, **kw):
        domain = W2.SHAPES[shape]["domain"]
        p = self.hub.provider(code, domain, prefix, host=host, approved=approved, **kw)
        p["path"] = f"/wire/{shape if mapped else W2.TWIN[shape]}"
        p["providerName"] = f"{code} (synthetic wire probe)"
        if mapped:
            p["wireMapping"] = CODE[shape]
        return p

    def put(self, code, shape, prefix, mapped=True, **kw):
        self.probes.add(code)
        return D3.govern(self.cfg, "EXTERNAL_DATA_PROVIDER", code, self.payload(code, shape, prefix, mapped, **kw))

    def pair(self, shape, tag, **kw):
        d = W2.SHAPES[shape]["domain"]
        m = (f"WIRE2_E2E_{tag}", f"w2{tag.lower()}")
        t = (f"WIRE2C_E2E_{tag}", f"w2c{tag.lower()}")
        self.put(m[0], shape, m[1], **kw)
        self.put(t[0], shape, t[1], mapped=False, **kw)
        return m, t, d

    def fetch(self, cp_id, domain, provider=None, actor="analyst.user"):
        body = {"force": True}
        if provider:
            body["providerCode"] = provider
        return self.hub.fetch(cp_id, domain, body, actor=actor)

    def screen(self, cp_id, provider=None, domain="SCREENING_RT", actor="analyst.user", identifiers=None):
        body = {"domain": domain}
        if identifiers:
            body["identifiers"] = identifiers
        if provider:
            body["providerCode"] = provider
        return H.call(self.cp, "POST", f"{XD}/counterparties/{cp_id}/screening/realtime", body, actor=actor)

    def calls(self, provider):
        return self.hub.calls(providerCode=provider)


def domain_payloads(cfg):
    out = {}
    for d in WATCHED:
        out[d] = H.canon((H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_DOMAIN/{d}")[1] or {}).get("payload"))
        out["routing:" + d] = H.canon((H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{d}")[1] or {}).get("payload"))
    return out


def hits_of(stack, cp_id):
    return H.call(stack.url("counterparty"), "GET", f"/api/counterparties/{cp_id}/screening")[1] or []


def unusable(stack, w, cp, shape, mode, mapped, twin, domain, label=None):
    """One unusable mapped answer: INVALID_RESPONSE, metered, the path + the code, never a value; the twin answers."""
    code, prefix = mapped
    tcode, tprefix = twin
    w.stub.set(prefix, mode=mode, reference=f"SYN2-BAD-{uuid.uuid4().hex[:6]}")
    w.stub.set(tprefix, reference=f"SYN2-FB-{uuid.uuid4().hex[:6]}")
    s, b = w.fetch(cp["id"], domain)
    att = (b or {}).get("attempts") or []
    first = att[0] if att else {}
    m = str(first.get("message") or "")
    path = W2.MODE_PATH.get((shape, mode)) or W2.GENERIC_PATH.get(mode) or W2.UNKNOWN_CODE_PATH[shape]
    vals = [v for v in W2.fixture_values(shape) if v in m]
    pl = W2.planted(shape, mode)
    lab = label or f"{domain} {mode}"
    check(f"{lab}: INVALID_RESPONSE, metered", first.get("outcome") == "INVALID_RESPONSE" and first.get("metered") is True,
          msg(first)[:300])
    check(f"{lab}: the message names {path} and {CODE[shape]}", path in m and CODE[shape] in m, m[:300])
    check(f"{lab}: ...and quotes neither the planted value nor any fixture value",
          W2.TOKEN not in m and not vals and (pl is None or pl not in m), f"{vals} {m[:200]}")
    check(f"{lab}: the canonical twin answers (fallbackUsed)",
          s == 200 and b.get("fallbackUsed") is True and b.get("providerCode") == tcode and len(att) == 2, f"{s} {msg(b)[:300]}")
    w.stub.set(prefix, mode="ok")


# ================================================================ Tier 1

def tier1(stack, stub, w, cps):
    cfg, cp_url = w.cfg, w.cp
    cpA, cpB, cpC = cps[:3]

    print("\n-- 1. the catalogue --")
    s, cat = H.call(cp_url, "GET", f"{XD}/wire-mappings")
    codes = [m.get("code") for m in cat or []]
    by = {m.get("code"): m for m in cat or []}
    check("GET /wire-mappings lists U3 lane e's four first, then the five new codes, in catalogue order",
          s == 200 and codes == U3_CODES + NEW_CODES, f"{s} {codes}")
    for shape, v in W2.SHAPES.items():
        m = by.get(v["code"]) or {}
        kind = "FACTS" if shape == "consumer_bureau_v1" else "SCREENING" if "sanctions" in shape else v["domain"]
        check(f"{v['code']}: domain {v['domain']}, synthetic, connector {kind}, sends {v['sends']}",
              m.get("domain") == v["domain"] and m.get("synthetic") is True and m.get("connector") == kind
              and m.get("sends") == v["sends"] and m.get("adapterVersion") == 1 and m.get("wireVersion") == "1", msg(m))
        check(f"{v['code']}: emits stated exactly for a FACTS mapping", ("emits" in m) == (kind == "FACTS"), msg(m))
    check("the consumer-bureau mapping emits its six report paths",
          (by.get(CODE["consumer_bureau_v1"]) or {}).get("emits") == ["report.fileStatus", "report.score",
                                                                      "report.enquiriesLast12m", "report.overdueAccounts",
                                                                      "report.overdueAmount", "report.overdueCurrency"], "")
    check("the person-screening mapping requires personName and sends no date of birth",
          (by.get(CODE["person_sanctions_v1"]) or {}).get("requiresOneOf") == ["personName"]
          and not any("birth" in k.lower() or k.lower() == "dob" for m in cat or [] for k in m.get("sends") or []), "")
    for c in U3_CODES:
        m = by.get(c) or {}
        check(f"{c}: U3 fields unchanged (connector its own domain, no emits)",
              m.get("connector") == m.get("domain") and "emits" not in m and m.get("synthetic") is True, msg(m))

    print("\n-- 2. the validator --")
    bad = [("the litigation mapping on a NEWS provider",
            dict(w.payload("WIRE2_BAD", "news_v1", "w2bad"), wireMapping=CODE["litigation_v1"]), "reads LITIGATION answers"),
           ("the sanctions mapping on a LITIGATION provider",
            dict(w.payload("WIRE2_BAD", "litigation_v1", "w2bad"), wireMapping=CODE["sanctions_v1"]), "reads SCREENING_RT answers")]
    # a private probe FACTS domain, and the sanctions mapping on its provider
    probe_dom = {"label": "Probe facts domain (suite)", "sourceSystem": "CREDIT_BUREAU", "owner": "COUNTERPARTY",
                 "landingConnector": "FACTS", "identifiers": ["legalName"], "evidence": {"store": "DMS", "retain": "EXACT_BYTES", "scan": True},
                 "facts": [{"key": "score", "path": "report.score", "type": "NUMBER", "required": True}],
                 "illustrative": True}
    D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "PROBE_FACTS_W2", probe_dom)
    pf = w.hub.provider("WIRE2_BAD", "PROBE_FACTS_W2", "w2bad")
    bad.append(("the sanctions mapping on a FACTS domain's provider", dict(pf, wireMapping=CODE["sanctions_v1"]),
                "reads SCREENING_RT answers"))
    bad.append(("the consumer-bureau (FACTS) mapping on another FACTS domain", dict(pf, wireMapping=CODE["consumer_bureau_v1"]),
                "reads IN_CONSUMER_BUREAU answers"))
    for label, payload, needle in bad:
        s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE2_BAD", payload)
        check(f"{label}: 400 at submit, naming the reason", s == 400 and needle in msg(b), f"{s} {msg(b)[:240]}")
    s, rec = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE2_E2E_LIT0", w.payload("WIRE2_E2E_LIT0", "litigation_v1", "w2lit0"))
    s_self, b_self = D3.approve(cfg, rec, checker="config.admin")
    s2, a2 = D3.approve(cfg, rec)
    w.probes.add("WIRE2_E2E_LIT0")
    check("a valid mapped LITIGATION provider: accepted, self-approval refused 403 by the maker-checker rule, "
          "a second person approves",
          s == 200 and s_self == 403 and s2 == 200 and ((a2 or {}).get("payload") or {}).get("wireMapping")
          == CODE["litigation_v1"], f"{s} {s_self} {s2}")
    _, pend = H.call(cfg, "GET", "/api/masters/queue/pending")
    left = [p for p in pend or [] if str(p.get("recordKey")).startswith("WIRE2_")]
    check("nothing is left pending (the pending queue read)", isinstance(pend, list) and left == [], msg(left)[:200])

    print("\n-- 3. litigation: mapped and canonical twin, one fixture --")
    m, t, d = w.pair("litigation_v1", "LIT")
    ref = f"SYN2-EQ-LIT-{uuid.uuid4().hex[:6]}"
    stub.set(m[1], reference=ref)
    stub.set(t[1], reference=ref)
    s1, b1 = w.fetch(cpA["id"], d, m[0])
    s2, b2 = w.fetch(cpB["id"], d, t[0])
    r1, r2 = (b1 or {}).get("record") or {}, (b2 or {}).get("record") or {}
    check("both land", s1 == 200 and s2 == 200 and r1 and r2, f"{s1} {s2} {msg(b1)[:200]}")
    for k in ("data", "summary", "resultStatus", "asOf", "providerReference"):
        check(f"litigation: {k} is equal on the mapped and the canonical record", r1.get(k) == r2.get(k),
              f"{msg(r1.get(k))[:200]} || {msg(r2.get(k))[:200]}")
    check("litigation: the data equals the hand-written expected values",
          floats(r1.get("data")) == floats(W2.expected_canonical("litigation_v1")), msg(r1.get("data"))[:300])
    sm = r1.get("summary") or {}
    check("litigation summary: 2 cases, 1 pending, 1 pending as respondent, INR 45,000,000 claimed",
          sm.get("cases") == 2 and sm.get("pending") == 1 and sm.get("pendingAsRespondent") == 1
          and floats(sm.get("claimedAgainstPending")) == {"INR": 45000000.0}, msg(sm))
    cs0 = ((r1.get("data") or {}).get("cases") or [{}])[0]
    check("spot: R -> RESPONDENT, PND -> PENDING, dd-MM-yyyy -> ISO, the amount verbatim",
          cs0.get("role") == "RESPONDENT" and cs0.get("status") == "PENDING" and cs0.get("filedOn") == "2025-03-12"
          and float(cs0.get("amountClaimed")) == 45000000.0, msg(cs0))
    check("litigation: the mapped record states its wireMapping, the twin's none",
          r1.get("wireMapping") == CODE["litigation_v1"] + "@1" and "wireMapping" not in r2, "")
    w.hub.route(d, [m[0], t[0]])
    for mode in ("bad_status", "amount_no_currency", "unknown_code", "wire_error", "wire_v2", "wrong_request",
                 "unit_scaled", "bad_date", "no_ref"):
        unusable(stack, w, cpC, "litigation_v1", mode, m, t, d)
    stub.set(m[1], mode="no_record", reference=f"SYN2-NR-{uuid.uuid4().hex[:6]}")
    s, b = w.fetch(cpC["id"], d, m[0])
    check("litigation res.cd 04 lands NO_RECORD (a stated absence)", s == 200
          and ((b or {}).get("record") or {}).get("resultStatus") == "NO_RECORD", f"{s} {msg(b)[:200]}")
    stub.set(m[1], mode="ok")
    lit = (m, t)

    print("\n-- 4. news: mapped and canonical twin --")
    m, t, d = w.pair("news_v1", "NEWS")
    ref = f"SYN2-EQ-NEWS-{uuid.uuid4().hex[:6]}"
    stub.set(m[1], reference=ref)
    stub.set(t[1], reference=ref)
    s1, b1 = w.fetch(cpA["id"], d, m[0])
    s2, b2 = w.fetch(cpB["id"], d, t[0])
    r1, r2 = (b1 or {}).get("record") or {}, (b2 or {}).get("record") or {}
    check("both land", s1 == 200 and s2 == 200 and r1 and r2, f"{s1} {s2} {msg(b1)[:200]}")
    for k in ("data", "summary", "resultStatus", "asOf", "providerReference"):
        check(f"news: {k} is equal on the mapped and the canonical record", r1.get(k) == r2.get(k),
              f"{msg(r1.get(k))[:200]} || {msg(r2.get(k))[:200]}")
    sm = r1.get("summary") or {}
    check("news summary: 2 items, 1 adverse (computed by the connector), latest 2026-11-26",
          sm.get("items") == 2 and sm.get("adverse") == 1 and sm.get("latestPublishedOn") == "2026-11-26", msg(sm))
    items = (r1.get("data") or {}).get("items") or []
    exp = W2.expected_canonical("news_v1")["items"]
    check("news: every hand-written field holds (BUS -> BUSINESS, ADV -> ADVERSE, sentiment verbatim, ISO dates)",
          len(items) == 2 and all(all(floats(i.get(k)) == floats(v) for k, v in e.items()) for i, e in zip(items, exp)),
          msg(items)[:300])
    w.hub.route(d, [m[0], t[0]])
    for mode in ("bad_scale", "bad_url", "unknown_code", "bad_date"):
        unusable(stack, w, cpC, "news_v1", mode, m, t, d)
    news = (m, t)

    print("\n-- 5. sanctions onto SCREENING_RT --")
    m, t, d = w.pair("sanctions_v1", "SAN")
    w.hub.route(d, [m[0]])
    before = {h.get("id") for h in hits_of(stack, cpA["id"])}
    stub.set(m[1], reference=f"SYN2-SAN-{uuid.uuid4().hex[:6]}")
    s, b = w.screen(cpA["id"], m[0])
    new_m = [h for h in hits_of(stack, cpA["id"]) if h.get("id") not in before]
    sc = (b or {}).get("screening") or {}
    check("a mapped screening lands SCREENED, POTENTIAL_MATCH, 1 match", s == 200 and sc.get("state") == "SCREENED"
          and sc.get("result") == "POTENTIAL_MATCH" and sc.get("matches") == 1, f"{s} {msg(b)[:300]}")
    before = {h.get("id") for h in hits_of(stack, cpB["id"])}
    stub.set(t[1], reference=f"SYN2-SANC-{uuid.uuid4().hex[:6]}")
    s, b = w.screen(cpB["id"], t[0])
    new_t = [h for h in hits_of(stack, cpB["id"]) if h.get("id") not in before]
    check("...the twin lands one hit too", s == 200 and len(new_t) == 1, f"{s} {msg(b)[:300]}")
    strip = lambda h: {k: v for k, v in h.items() if k not in ("id", "counterpartyId", "counterpartyRef", "createdAt",
                                                               "updatedAt", "screenedAt", "ingestionId", "sourceRef",
                                                               "providerReference", "batchRef", "idempotencyKey",
                                                               "screeningRef", "reference", "aiRationale", "externalRecordId")}
    check("the OPEN hit equals the twin's (list, name, score, risk, fields, disposition)",
          len(new_m) == 1 and len(new_t) == 1 and strip(new_m[0]) == strip(new_t[0]) and new_m[0].get("disposition") == "OPEN",
          str([(k, (new_m[0] if new_m else {}).get(k), (new_t[0] if new_t else {}).get(k))
               for k in set(strip(new_m[0] if new_m else {})) | set(strip(new_t[0] if new_t else {}))
               if strip(new_m[0] if new_m else {}).get(k) != strip(new_t[0] if new_t else {}).get(k)]))
    print("   (the hit as landed: " + msg(new_m[:1])[:300] + ")")
    stub.set(m[1], mode="empty_hits", reference=f"SYN2-SANE-{uuid.uuid4().hex[:6]}")
    n = len(hits_of(stack, cpC["id"]))
    s, b = w.screen(cpC["id"], m[0])
    sc = (b or {}).get("screening") or {}
    check("empty_hits: SCREENED, NO_MATCH, no hit opened", s == 200 and sc.get("state") == "SCREENED"
          and sc.get("result") == "NO_MATCH" and len(hits_of(stack, cpC["id"])) == n, f"{s} {msg(b)[:300]}")
    for mode in ("no_record", "bad_scale", "bad_score", "unknown_list"):
        stub.set(m[1], mode=mode, reference=f"SYN2-SANX-{uuid.uuid4().hex[:6]}")
        n = len(hits_of(stack, cpC["id"]))
        ev0 = len([e for e in H.audit(stack, "counterparty", "Counterparty", cpC["reference"])
                   if e.get("eventType") == "SCREENING_REALTIME_NOT_PERFORMED"])
        s, b = w.screen(cpC["id"], m[0])
        sc = (b or {}).get("screening") or {}
        att = ((b or {}).get("attempts") or [{}])[0]
        ev1 = len([e for e in H.audit(stack, "counterparty", "Counterparty", cpC["reference"])
                   if e.get("eventType") == "SCREENING_REALTIME_NOT_PERFORMED"])
        check(f"sanctions {mode}: NOT_PERFORMED (clear false), INVALID_RESPONSE, no hit opened, on the trail",
              s == 200 and sc.get("state") == "NOT_PERFORMED" and sc.get("clear") is False
              and att.get("outcome") == "INVALID_RESPONSE" and len(hits_of(stack, cpC["id"])) == n and ev1 == ev0 + 1,
              f"{s} {msg(sc)[:200]} {msg(att)[:200]}")
        if mode != "no_record":
            mm = str(att.get("message") or "")
            pl = W2.planted("sanctions_v1", mode)
            check(f"sanctions {mode}: the message names {W2.MODE_PATH[('sanctions_v1', mode)]}, never the value",
                  W2.MODE_PATH[("sanctions_v1", mode)] in mm and (pl is None or pl not in mm) and W2.TOKEN not in mm, mm[:200])
    stub.set(m[1], mode="ok")
    san = (m, t)

    print("\n-- 6. minimisation: the envelope plus legalName only --")
    for label, (mm, _), fetch in (("LITIGATION", lit, lambda p: w.fetch(cpC["id"], "LITIGATION", p)),
                                  ("NEWS", news, lambda p: w.fetch(cpC["id"], "NEWS", p)),
                                  ("SCREENING_RT", san, lambda p: w.screen(cpC["id"], p))):
        code, prefix = mm
        stub.set(prefix, mode="ok", reference=f"SYN2-MIN-{uuid.uuid4().hex[:6]}")
        h0 = len(stub.hits(prefix))
        s, b = fetch(code)
        check(f"{label}: the minimisation call was answered 200 and reached the stub once",
              s == 200 and len(stub.hits(prefix)) == h0 + 1, f"{s} {msg(b)[:200]}")
        hit = (stub.hits(prefix) or [{}])[-1]
        raw = (hit.get("raw") or "").encode()
        req = hit.get("body") or {}
        check(f"{label}: the request is {{hdr, qry}} with qry exactly [legalName]",
              list(req.keys()) == ["hdr", "qry"] and list((req.get("qry") or {}).keys()) == ["legalName"], msg(req)[:200])
        leaks = [k for k in ("pan", "cin", "registrationNo", "gstin") if cpC.get(k) and cpC[k].encode() in raw]
        leaks += ["cpsReference"] if cpC["reference"].encode() in raw else []
        check(f"{label}: the PAN, CIN, registration number, GSTIN and reference appear nowhere in the bytes",
              raw and not leaks, f"leaked {leaks}")
        row = max((c for c in w.calls(code) if c.get("requestSha256")), key=lambda c: c.get("id") or 0, default={})
        check(f"{label}: the call's requestSha256 is the stub's sha",
              row.get("requestSha256") == hit.get("sha256") == hashlib.sha256(raw).hexdigest(), "")

    print("\n-- 7. domain drift: SCREENING_RT's record edited after the provider was approved --")
    code, prefix = san[0]
    _, dom = H.call(cfg, "GET", "/api/masters/EXTERNAL_DATA_DOMAIN/SCREENING_RT")
    orig = (dom or {}).get("payload") or {}
    drift = dict(orig, identifierTypes=[{"key": "screenName", "label": "Screened name", "pattern": "^.{2,120}$",
                                         "source": "REQUEST"}], identifiers=["screenName"])
    D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "SCREENING_RT", drift)
    try:
        n = len(stub.hits())
        h0 = len(hits_of(stack, cpA["id"]))
        # the request states the drifted domain's identifier, so the subject is complete and the mapping alone refuses
        s, b = w.screen(cpA["id"], code, identifiers={"screenName": "Wire2 Alpha Synthetic Pvt Ltd"})
        sc = (b or {}).get("screening") or {}
        msgs = msg(b)
        check("the mapped call is refused before any byte leaves (EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN), no hit, "
              "NOT_PERFORMED", len(stub.hits()) == n and len(hits_of(stack, cpA["id"])) == h0
              and ("EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN" in msgs) and (s == 409 or sc.get("state") == "NOT_PERFORMED"),
              f"{s} {msgs[:300]}")
        check("...the refusal carries the mismatch sentence (legalName is not one of the domain's identifiers)",
              "legalName" in msgs and "identifiers" in msgs, msgs[:300])
        v = w.hub.providers().get(code) or {}
        check("...the providers view lists the blocker and calls it not callable",
              v.get("callable") is False and any("legalName" in x for x in v.get("blockers") or []), msg(v.get("blockers")))
        s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE2_BAD", w.payload("WIRE2_BAD", "sanctions_v1", "w2bad"))
        check("...and a new mapped provider on the drifted domain is 400 at submit (sends is not in its identifiers)",
              s == 400 and "legalName" in msg(b), f"{s} {msg(b)[:200]}")
    finally:
        D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "SCREENING_RT", orig)
    v = w.hub.providers().get(code) or {}
    check("the domain restored: the mapped provider is callable again", v.get("callable") is True, msg(v.get("blockers")))

    print("\n-- 8. canonical providers unchanged --")
    w.hub.put_provider("WIRE2C_E2E_STUBLIT", "LITIGATION", "w2canonlit")
    w.probes.add("WIRE2C_E2E_STUBLIT")
    s, b = w.fetch(cpB["id"], "LITIGATION", "WIRE2C_E2E_STUBLIT")
    req = ((stub.hits("w2canonlit") or [{}])[-1]).get("body") or {}
    check("a canonical LITIGATION provider lands as before", s == 200 and b.get("outcome") in ("LANDED", "DUPLICATE"),
          f"{s} {msg(b)[:200]}")
    check("...its request keeps the D3 keys in order, and its subject the base keys in the D3 order",
          list(req.keys()) == ["contract", "requestId", "domain", "providerCode", "licenceReference", "requestedAt", "subject"]
          and list((req.get("subject") or {}).keys()) == ["cpsReference", "legalName", "registrationNo", "cin", "pan",
                                                          "gstin", "country"], str(list(req.keys())))
    named = {c for c, p in w.hub.providers().items() if "wireMapping" in p}
    check("no canonical probe view carries a wireMapping key (and every mapped probe's does)",
          not any(c.startswith("WIRE2C_") for c in named) and {lit[0][0], news[0][0], san[0][0]} <= named,
          str(sorted(named)))
    return {"lit": lit, "news": news, "san": san}


# ================================================================ Tier 2 – 4: the person bureau

IND = "/api/individuals"
POLICY = "INDIVIDUAL_IDENTITY_POLICY"
CB = "IN_CONSUMER_BUREAU"
PURPOSE = "CREDIT_APPRAISAL"


def pan_of():
    d = str(uuid.uuid4().int % 10_000).zfill(4)
    return "".join(chr(65 + (uuid.uuid4().int % 26)) for _ in range(5)) + d + chr(65 + (uuid.uuid4().int % 26))


class People:
    """Probe persons on the private register (synthetic names, PANs and dates of birth), and their consents."""

    def __init__(self, stack, w):
        self.stack, self.w, self.cp, self.cfg = stack, w, w.cp, w.cfg
        self.clear = []          # every clear PAN and date of birth the suite used (none may appear in a trail)
        self.consents = []

    def register(self, name, actor="rm.user"):
        pan = pan_of()
        y, m, d = 1970 + uuid.uuid4().int % 20, 1 + uuid.uuid4().int % 12, 10 + uuid.uuid4().int % 18
        dob = f"{y}-{m:02d}-{d:02d}"
        self.clear += [pan, dob, f"{d:02d}-{m:02d}-{y}", f"{y}{m:02d}{d:02d}"]
        body = {"fullName": name, "idType": "PAN", "issuingCountry": "IN", "nationalId": pan, "nationality": "IN",
                "dateOfBirth": dob, "idExpiry": "2036-06-30"}
        st, b = H.call(self.cp, "POST", IND, body, actor=actor)
        if st != 200:
            raise RuntimeError(f"register {name}: {st} {msg(b)[:300]}")
        return {"ref": b["reference"], "pan": pan, "dob": dob, "name": name}

    def link(self, cp, person, role="KEY_PERSON"):
        body = {"individualRef": person["ref"], "role": role}
        if role == "KEY_PERSON":
            body["designation"] = "DIRECTOR"
        st, b = H.call(self.cp, "POST", f"/api/counterparties/{cp['id']}/individuals", body, actor="rm.user")
        if st != 200:
            raise RuntimeError(f"link {person['ref']}: {st} {msg(b)[:300]}")
        return b

    def consent(self, key, person, cp, purpose=PURPOSE, withdrawn=None, cp_ref=True):
        p = {"subjectRef": person["ref"], "subjectName": person["name"], "subjectType": "DIRECTOR", "purpose": purpose,
             "givenAt": "2026-01-15", "evidence": {"kind": "SIGNED_FORM", "reference": f"FORM-{key}"}}
        if cp_ref:
            p["counterpartyRef"] = cp["reference"]
        if withdrawn:
            p["withdrawnAt"] = withdrawn
        self.consents.append(key)
        return D3.govern(self.cfg, "CONSENT_RECORD", key, p)

    def ask(self, person, cp, actor="analyst.user", provider=None):
        body = {"counterpartyId": cp["id"]}
        if provider:
            body["providerCode"] = provider
        return H.call(self.cp, "POST", f"{IND}/{person['ref']}/bureau", body, actor=actor)

    def checks(self, person, cp, actor="compliance.officer"):
        return H.call(self.cp, "GET", f"{IND}/{person['ref']}/bureau?counterpartyId={cp['id']}", actor=actor)

    def row(self, person):
        st, b = H.call(self.cp, "GET", f"{IND}/{person['ref']}", actor="compliance.officer")
        if st != 200:
            raise RuntimeError(f"read {person['ref']}: {st}")
        b = dict(b or {})
        for k in ("roles", "idv", "updatedAt"):
            b.pop(k, None)
        return H.canon(b)


def db_rows(stack, sql, args=()):
    con = sqlite3.connect(f"file:{os.path.join(stack.data_dir, 'counterparty.db')}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def policy_payload(cfg):
    return copy.deepcopy((H.call(cfg, "GET", f"/api/masters/{POLICY}/DEFAULT")[1] or {}).get("payload") or {})


def with_bureau(base, **over):
    p = copy.deepcopy(base)
    cb = {"checks": [{"idType": "PAN", "domain": CB, "identifierKey": "panNumber"}], "consentPurpose": PURPOSE,
          "validForDays": 365}
    cb.update(over)
    p["consumerBureau"] = cb
    return p


def tier2(stack, stub, w, cps, ctx):
    cfg, cp_url = w.cfg, w.cp
    cpA, cpB = cps[0], cps[1]

    print("\n-- 9. the shipped domain --")
    s, doms = H.call(cp_url, "GET", f"{XD}/domains")
    dom = next((d for d in doms or [] if d.get("domain") == CB), {})
    check("/domains lists IN_CONSUMER_BUREAU: personFacts, IN-RBI only, FACTS, illustrative, never served from record",
          dom.get("personFacts") is True and dom.get("jurisdictions") == ["IN-RBI"] and dom.get("landingConnector") == "FACTS"
          and dom.get("illustrative") is True and dom.get("servedFromRecord") is False, msg(dom)[:300])
    others = [d.get("domain") for d in doms or [] if d.get("personFacts")]
    check("...and it is the only personFacts domain; every other domain's view carries no personFacts key",
          others == [CB], str(others))
    prov = w.hub.providers()
    stubp = prov.get("STUB_IN_CONSUMER_BUREAU") or {}
    check("STUB_IN_CONSUMER_BUREAU ships unapproved and unconnected",
          stubp.get("approved") is False and stubp.get("connected") is False, msg(stubp)[:200])
    _, routing = H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{CB}")
    check("the seeded routing names the stub alone", ((routing or {}).get("payload") or {}).get("order")
          == ["STUB_IN_CONSUMER_BUREAU"], msg(routing)[:200])
    n0, c0 = len(stub.hits()), len(w.hub.calls())
    s, b = w.fetch(cpA["id"], CB)
    check("the generic fetch of the domain is 409 EXTERNAL_DATA_PERSON_BUREAU_DOOR naming the individuals door",
          s == 409 and "EXTERNAL_DATA_PERSON_BUREAU_DOOR" in msg(b) and "/individuals/{ref}/bureau" in msg(b), f"{s} {msg(b)[:200]}")
    s, b = H.call(cp_url, "GET", f"{XD}/facts?counterpartyRef={H.q(cpA['reference'])}&domain={CB}")
    check("GET /facts on the domain is the same 409", s == 409 and "EXTERNAL_DATA_PERSON_BUREAU_DOOR" in msg(b), f"{s}")
    s, b = w.screen(cpA["id"], domain=CB)
    check("real-time screening on it is 400 EXTERNAL_DATA_NOT_SCREENING", s == 400 and "EXTERNAL_DATA_NOT_SCREENING" in msg(b), f"{s}")
    check("...nothing reached the stub and no call row was written", len(stub.hits()) == n0 and len(w.hub.calls()) == c0,
          f"{len(stub.hits()) - n0} hits, {len(w.hub.calls()) - c0} calls")
    panel = w.hub.panel(cpA["id"])
    check("an IN-RBI counterparty's panel does not list the domain",
          panel and CB not in [d.get("domain") for d in panel.get("domains") or []], "")
    s, b = D3.submit_master(cfg, "SCORECARD_BUREAU_INPUT", "W2_BUREAU_SCORE", {"domain": CB, "fact": "score"})
    check("a SCORECARD_BUREAU_INPUT naming it is 400", s == 400 and "personFacts" in msg(b), f"{s} {msg(b)[:200]}")
    base = policy_payload(cfg)
    bad = copy.deepcopy(base)
    bad["onlineChecks"] = list(bad.get("onlineChecks") or []) + [
        {"idType": "PAN", "domain": CB, "identifierKey": "panNumber", "matchFact": "fileStatus", "matchValues": ["SCORED"]}]
    s, b = D3.submit_master(cfg, POLICY, "DEFAULT", bad)
    check("an onlineChecks entry naming it is 400", s == 400 and "personFacts" in msg(b), f"{s} {msg(b)[:200]}")
    check("the shipped policy carries no consumerBureau block", "consumerBureau" not in base, "")

    print("\n-- 10. the policy block --")
    cases = [("an unknown key", with_bureau(base, extra=1), "is not a key of the consumerBureau block"),
             ("a non-personFacts domain", with_bureau(base, checks=[{"idType": "PAN", "domain": "BH_CREDIT_BUREAU",
                                                                     "identifierKey": "cpr"}]), "personFacts"),
             ("an inactive purpose", with_bureau(base, consentPurpose="NO_SUCH_PURPOSE"), "PROCESSING_PURPOSE"),
             ("an ID type not in idTypes", with_bureau(base, checks=[{"idType": "NOPE", "domain": CB,
                                                                       "identifierKey": "panNumber"}]), "idTypes"),
             ("a duplicate ID type", with_bureau(base, checks=[{"idType": "PAN", "domain": CB, "identifierKey": "panNumber"},
                                                              {"idType": "PAN", "domain": CB, "identifierKey": "panNumber"}]),
              "at most one"),
             ("a date-of-birth identifier key", with_bureau(base, checks=[{"idType": "PAN", "domain": CB,
                                                                            "identifierKey": "dateOfBirth"}]), "date of birth"),
             ("validForDays 0", with_bureau(base, validForDays=0), "validForDays")]
    for label, payload, needle in cases:
        s, b = D3.submit_master(cfg, POLICY, "DEFAULT", payload)
        check(f"the block with {label}: 400", s == 400 and needle in msg(b), f"{s} {msg(b)[:240]}")
    # the door before the block exists
    P = People(stack, w)
    ctx["people"] = P
    A = P.register("Wire Two Person Alpha")
    P.link(cpA, A)
    n0 = len(stub.hits())
    s, b = P.ask(A, cpA)
    check("before the block: 409 INDIVIDUAL_BUREAU_NOT_CONFIGURED, nothing sent", s == 409
          and "INDIVIDUAL_BUREAU_NOT_CONFIGURED" in msg(b) and len(stub.hits()) == n0, f"{s} {msg(b)[:200]}")
    ctx["policy_restore"] = base          # set BEFORE the submit: any failure after it is restored in finally
    s, rec = D3.submit_master(cfg, POLICY, "DEFAULT", with_bureau(base))
    s_self, _ = D3.approve(cfg, rec, checker="config.admin")
    s2, a2 = D3.approve(cfg, rec)
    after = ((a2 or {}).get("payload") or {})
    check("a valid block: accepted, self-approval refused, a second person approves",
          s == 200 and s_self == 403 and s2 == 200 and "consumerBureau" in after, f"{s} {s_self} {s2}")
    check("...the policy's other keys are byte-identical",
          H.canon({k: v for k, v in after.items() if k != "consumerBureau"}) == H.canon(base), "")

    print("\n-- 11. the door's refusals (no row, nothing sent) --")
    m = ("WIRE2_E2E_CB", "w2cb")
    t = ("WIRE2C_E2E_CB", "w2ccb")
    w.put(m[0], "consumer_bureau_v1", m[1])
    w.put(t[0], "consumer_bureau_v1", t[1], mapped=False)
    w.hub.route(CB, [m[0]])
    ctx["cb"] = (m, t)
    D3.seed_actor(cfg, "w2.service", "Wire2 batch (suite)", ["ANALYST"], kind="SERVICE")
    D3.seed_actor(cfg, "w2.nofetch", "Wire2 person without fetch (suite)", ["RM_HEAD"])
    D3.seed_actor(cfg, "w2.noindiv", "Wire2 person without individual-maintain (suite)", ["CREDIT_OFFICER"])
    D3.seed_actor(cfg, "w2.agent", "Wire2 AI agent (suite)", ["AI_AGENT"])
    for _svc in ("counterparty", "origination"):
        H.call(stack.url(_svc), "POST", "/api/governance/rbac/cache/invalidate", None, actor="config.admin")
    B = P.register("Wire Two Person Beta")
    P.link(cpA, B)
    C = P.register("Wire Two Person Gamma")          # no role on cpA
    P.consent("W2-CONSENT-A", A, cpA)
    P.consent("W2-CONSENT-B", B, cpA)
    P.consent("W2-CONSENT-C", C, cpA)
    rows0 = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]

    def refused(label, s, b, code, status):
        check(f"{label}: {status} {code}", s == status and (code is None or code in msg(b)), f"{s} {msg(b)[:240]}")

    n0 = len(stub.hits())
    s, b = H.call(cp_url, "POST", f"{IND}/{A['ref']}/bureau", {"counterpartyId": cpA["id"]}, actor=None)
    refused("no X-Actor", s, b, None, 400)
    s, b = P.ask(A, cpA, actor="w2.service")
    refused("a SERVICE principal (person-only)", s, b, "SERVICE", 403)
    s, b = P.ask(A, cpA, actor="w2.agent")
    refused("an AI agent", s, b, None, 403)
    for who in ("w2.service", "w2.agent", "w2.noindiv"):
        s, b = P.checks(A, cpA, actor=who)
        refused(f"the GET as {who}", s, b, None, 403)
    s, b = P.ask(A, cpA, actor="w2.noindiv")
    refused("a person without individual-maintain", s, b, "individual-maintain", 403)
    s, b = P.ask(A, cpA, actor="w2.nofetch")
    refused("a person holding individual-maintain but not external-data-fetch (the hub's own refusal)", s, b,
            "external-data-fetch", 403)
    s, b = P.ask(C, cpA)
    refused("a person with no role on the counterparty", s, b, "INDIVIDUAL_BUREAU_NO_ROLE", 409)
    D = P.register("Wire Two Person Delta")
    P.link(cpA, D)
    s, b = P.ask(D, cpA)
    refused("no consent", s, b, "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
    check("...the refusal names the purpose, never a value", PURPOSE in msg(b) and D["pan"] not in msg(b), "")
    P.consent("W2-CONSENT-D", D, cpA, withdrawn="2026-02-01")
    s, b = P.ask(D, cpA)
    refused("a withdrawn consent", s, b, "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
    P.consent("W2-CONSENT-D", D, cpB)
    s, b = P.ask(D, cpA)
    refused("a consent naming another counterparty", s, b, "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
    P.consent("W2-CONSENT-D", D, cpA, cp_ref=False)
    s, b = P.ask(D, cpA)
    refused("a consent naming no counterparty", s, b, "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
    check("every refusal: zero stub hits and no check row", len(stub.hits()) == n0
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == rows0, "")

    print("\n-- 12. the happy path --")
    reg0 = {x["ref"]: P.row(x) for x in (A, B)}
    stub.set(m[1], mode="ok", reference=f"SYN2-CB-{uuid.uuid4().hex[:6]}")
    s, chk = P.ask(A, cpA)
    check("A's report is recorded FOUND, with the hand-written facts", s == 200 and chk.get("resultStatus") == "FOUND"
          and floats(chk.get("facts")) == floats(W2.EXPECTED_FACTS), f"{s} {msg(chk)[:300]}")
    check("...it pins the consent key and version, and states stale false / expired false",
          chk.get("consentKey") == "W2-CONSENT-A" and isinstance(chk.get("consentVersion"), int)
          and chk.get("stale") is False and chk.get("expired") is False, msg(chk)[:300])
    s_l, lst0 = P.checks(A, cpA)
    check("the answer and the GET carry the masked ID only, never the clear PAN; requestedBy is the asker",
          A["pan"] not in msg(chk) and s_l == 200 and A["pan"] not in msg(lst0)
          and chk.get("subjectMasked") not in (None, A["pan"]) and chk.get("requestedBy") == "analyst.user", "")
    cl = db_rows(stack, "SELECT count(*) FROM external_data_calls WHERE request_body LIKE ? OR subject_masked = ?",
                 (f"%{A['pan']}%", A["pan"])) if "request_body" in [c[1] for c in db_rows(
                     stack, "PRAGMA table_info(external_data_calls)")] else db_rows(
                     stack, "SELECT count(*) FROM external_data_calls WHERE subject_masked = ?", (A["pan"],))
    check("the call log holds no clear PAN", cl and cl[0][0] == 0, str(cl))
    hit = (stub.hits(m[1]) or [{}])[-1]
    raw = (hit.get("raw") or "").encode()
    req = hit.get("body") or {}
    check("the wire request is {hdr, qry} with qry exactly [panNumber], the person's PAN",
          list(req.keys()) == ["hdr", "qry"] and req.get("qry") == {"panNumber": A["pan"]}, msg(req)[:200])
    leaks = [v for v in (A["name"], A["dob"], A["dob"][8:10] + "-" + A["dob"][5:7] + "-" + A["dob"][:4],
                         A["dob"].replace("-", ""), cpA["legalName"], cpA.get("pan"), cpA.get("cin"))
             if v and v.encode() in raw]
    check("the bytes hold neither the person's name nor date of birth (three forms) nor the counterparty's name, PAN or CIN",
          raw and not leaks, f"leaked {leaks}")
    rid = chk.get("hubRecordId")
    s, rv = H.call(cp_url, "GET", f"{XD}/records/{rid}")
    check("the hub record's view states withheld PERSON_FACTS, with no data, summary or warnings",
          s == 200 and rv.get("withheld") == "PERSON_FACTS" and not ({"data", "summary", "warnings"} & set(rv)), msg(rv)[:300])
    s, hist = H.call(cp_url, "GET", f"{XD}/counterparties/{cpA['id']}/history")
    mine = [r for r in (hist if isinstance(hist, list) else (hist or {}).get("records") or []) if r.get("id") == rid]
    check("...and so does the counterparty's history", len(mine) == 1 and all(r.get("withheld") == "PERSON_FACTS" and "data" not in r
                                                            for r in mine), msg(mine)[:200])
    db = db_rows(stack, "SELECT subject_kind, data, evidence_stored_doc_id FROM external_data_records WHERE id = ?", (rid,))
    check("on the store the record is subject_kind INDIVIDUAL and its data equals the check row's facts",
          db and db[0][0] == "INDIVIDUAL" and floats(json.loads(db[0][1])) == floats(chk.get("facts")), str(db)[:200])
    doc = db[0][2] if db else None
    dsub = db_rows(stack, "SELECT subject_type FROM stored_document WHERE id = ?", (doc,)) if doc else []
    check("the evidence document's subject is ExternalDataPerson", dsub and dsub[0][0] == "ExternalDataPerson", str(dsub))
    s, b = H.call(cp_url, "GET", f"/api/documents/{doc}/integrity", actor="w2.noindiv")
    check("a person without individual-maintain / individual-idv-verify reading it is 403", s == 403, f"{s} {msg(b)[:160]}")
    s, b = H.call(cp_url, "GET", f"/api/documents/{doc}/integrity", actor="compliance.officer")
    check("...a person holding individual-idv-verify reads it", s == 200, f"{s} {msg(b)[:160]}")
    dup, dup_err = True, ""
    con = sqlite3.connect(os.path.join(stack.data_dir, "counterparty.db"), timeout=10)
    try:
        con.execute("INSERT INTO individual_bureau_checks (individual_id, individual_ref, counterparty_id, counterparty_ref,"
                    " domain, hub_record_id, call_uid, result_status, requested_by, recorded_at)"
                    " SELECT individual_id, individual_ref, counterparty_id, counterparty_ref, domain, hub_record_id, call_uid,"
                    " result_status, requested_by, recorded_at FROM individual_bureau_checks WHERE id = ?", (chk.get("id"),))
        con.commit()
    except sqlite3.IntegrityError as e:
        dup, dup_err = False, str(e)
    finally:
        con.close()
    check("one call cannot carry two rows (the unique call_uid index refuses a copy)",
          dup is False and "call_uid" in dup_err, dup_err)
    evs = H.audit(stack, "counterparty", "Individual", A["ref"])
    rec_ev = [e for e in evs if e.get("eventType") == "INDIVIDUAL_BUREAU_RECORDED"]
    check("the trail holds INDIVIDUAL_BUREAU_RECORDED (HUMAN)", len(rec_ev) == 1 and rec_ev[0].get("actorType") == "HUMAN", "")
    trail = msg(evs) + msg(H.audit(stack, "counterparty", "Counterparty", cpA["reference"]))
    whole = db_rows(stack, "SELECT count(*) FROM audit_events WHERE coalesce(detail,'') || coalesce(summary,'') LIKE ?",
                    (f"%{A['pan']}%",)) if "summary" in [c[1] for c in db_rows(stack, "PRAGMA table_info(audit_events)")] \
        else db_rows(stack, "SELECT count(*) FROM audit_events WHERE coalesce(detail,'') LIKE ?", (f"%{A['pan']}%",))
    check("no audit event anywhere holds the clear PAN, and none on the person holds the score, name or date of birth",
          evs and A["pan"] not in trail and whole[0][0] == 0 and "748" not in msg(rec_ev)
          and A["name"] not in msg(evs) and A["dob"] not in msg(evs), str(whole))
    ctx["A"], ctx["B"], ctx["D"], ctx["A_check"] = A, B, D, chk

    print("\n-- 13. unusable answers --")
    for mode in ("score_out_of_range", "no_history_with_score", "bad_status"):
        stub.set(m[1], mode=mode, reference=f"SYN2-CBX-{uuid.uuid4().hex[:6]}")
        r0 = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
        np = lambda: [e for e in H.audit(stack, "counterparty", "Individual", B["ref"])
                      if e.get("eventType") == "INDIVIDUAL_BUREAU_NOT_PERFORMED"]
        e0 = len(np())
        s, b = P.ask(B, cpA)
        check(f"{mode}: 502 INDIVIDUAL_BUREAU_NOT_PERFORMED, audited once, no row",
              s == 502 and "INDIVIDUAL_BUREAU_NOT_PERFORMED" in msg(b) and len(np()) == e0 + 1
              and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r0, f"{s} {msg(b)[:240]}")
        pl = W2.planted("consumer_bureau_v1", mode)
        check(f"{mode}: the refusal quotes no planted value and no PAN", (pl is None or str(pl) not in msg(b))
              and B["pan"] not in msg(b), msg(b)[:200])
    stub.set(m[1], mode="no_record", reference=f"SYN2-CBN-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("no_record: a NO_RECORD check that states no facts", s == 200 and b.get("resultStatus") == "NO_RECORD"
          and not b.get("facts"), f"{s} {msg(b)[:240]}")
    r0 = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
    s, b = P.ask(B, cpA)
    check("asking again with the provider's reference unchanged is the hub's DUPLICATE: 409 "
          "INDIVIDUAL_BUREAU_UNATTRIBUTABLE naming the repeat, and nothing is recorded",
          s == 409 and "INDIVIDUAL_BUREAU_UNATTRIBUTABLE" in msg(b) and "DUPLICATE" in msg(b)
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r0, f"{s} {msg(b)[:240]}")
    stub.set(m[1], mode="no_record", reference=f"SYN2-CBN-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("...a new provider reference lands a fresh check", s == 200 and b.get("resultStatus") == "NO_RECORD"
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r0 + 1, f"{s} {msg(b)[:240]}")
    stub.set(m[1], mode="ok")

    print("\n-- 14. two people, one counterparty --")
    stub.set(m[1], mode="ok", reference=f"SYN2-CBB-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("B's report lands", s == 200 and b.get("resultStatus") == "FOUND", f"{s} {msg(b)[:200]}")
    st = dict(db_rows(stack, "SELECT id, record_state FROM external_data_records WHERE id IN (?, ?)",
                      (ctx["A_check"]["hubRecordId"], b.get("hubRecordId"))))
    check("B's FOUND record is the CURRENT one on the domain and A's hub record is SUPERSEDED (the hub keeps one current "
          "record per counterparty and domain; each check row keeps its own facts)",
          st.get(b.get("hubRecordId")) == "CURRENT" and st.get(ctx["A_check"]["hubRecordId"]) == "SUPERSEDED", str(st))
    s, lst = P.checks(A, cpA)
    a_now = ((lst or {}).get("checks") or [{}])[0]
    check("A's GET still states A's own facts, unchanged", s == 200 and a_now.get("id") == ctx["A_check"]["id"]
          and a_now.get("facts") == ctx["A_check"]["facts"], f"{s} {msg(a_now)[:200]}")
    check("every probe person's register row is unchanged by the bureau calls",
          all(reg0[x["ref"]] != H.canon({}) and P.row(x) == reg0[x["ref"]] for x in (A, B)), "")

    print("\n-- 16. G3 --")
    _, inv = H.call(cp_url, "GET", "/api/data-protection/inventory")
    cats = [c.get("dataCategory") for c in (inv or {}).get("categories") or []]
    check("the inventory lists both categories", "INDIVIDUAL_BUREAU_CHECKS" in cats and "INDIVIDUAL_BUREAU_REPORTS" in cats,
          str(cats))
    s, sub = H.call(cp_url, "GET", f"/api/data-protection/subject?kind=INDIVIDUAL_REF&value={H.q(A['ref'])}",
                    actor="compliance.officer")
    by = {c.get("dataCategory"): c for c in (sub or {}).get("categories") or []} if isinstance(sub, dict) else {}
    check("A's subject rows include the check row and its hub record",
          s == 200 and (by.get("INDIVIDUAL_BUREAU_CHECKS") or {}).get("rows") and (by.get("INDIVIDUAL_BUREAU_REPORTS") or {}).get("rows"),
          f"{s} {msg(sub)[:300]}")
    check("...and no export column holds the clear PAN", A["pan"] not in msg(sub), "")
    s, er = H.call(cp_url, "GET", f"/api/data-protection/erasure/assessment?subjectRef={H.q(A['ref'])}",
                   actor="compliance.officer")
    ecat = {c.get("dataCategory"): c for c in (er or {}).get("categories") or []}
    verdicts = {k: sorted({v.get("verdict") for v in (ecat.get(k) or {}).get("rows") or []})
                for k in ("INDIVIDUAL_BUREAU_CHECKS", "INDIVIDUAL_BUREAU_REPORTS")}
    print(f"   erasure verdicts for A: {verdicts}")
    check("an erasure assessment of A states a verdict for both categories, quoting no clear PAN",
          s == 200 and all(verdicts.values()) and A["pan"] not in msg(er), f"{s} {verdicts}")
    print("   (the evidence document under ExternalDataPerson stays outside G3: Decision 15)")


def tier3(stack, stub, w, cps, ctx):
    print("\n-- 18. the derived bureauScore person fact --")
    P, A, B, D = ctx["people"], ctx["A"], ctx["B"], ctx["D"]
    cpA = cps[0]

    def facts(as_of=None):
        q = f"/api/individuals/eligibility-facts?counterpartyId={cpA['id']}" + (f"&asOf={as_of}" if as_of else "")
        s, b = H.call(w.cp, "GET", q, actor="system.origination-service")
        return s, {r["individualRef"]: r.get("facts") or {} for r in (b or {}).get("persons") or []}

    s, f = facts()
    check("A's latest check states bureauScore 748; B's latest (FOUND, SCORED) states it too", s == 200
          and f.get(A["ref"], {}).get("bureauScore") == 748 and f.get(B["ref"], {}).get("bureauScore") == 748,
          f"{s} {msg(f)[:300]}")
    check("a person with no check states none", "bureauScore" not in f.get(D["ref"], {"bureauScore": 1}), "")
    s, f = facts("2099-01-01")
    check("at an asOf past validForDays it is absent", s == 200 and A["ref"] in f and "bureauScore" not in f[A["ref"]], msg(f)[:200])
    P.consent("W2-CONSENT-A", A, cpA, withdrawn="2026-03-01")
    s, f = facts()
    check("after A's consent is withdrawn it is absent for A", s == 200 and A["ref"] in f and "bureauScore" not in f[A["ref"]], "")
    P.consent("W2-CONSENT-A", A, cpA)
    s, f = facts()
    check("...and back when the consent is given again", s == 200 and f.get(A["ref"], {}).get("bureauScore") == 748, "")
    s, b = H.call(w.cp, "PUT", f"{IND}/{A['ref']}", {"idExpiry": "2037-01-31", "reason": "card renewed (suite)"},
                  actor="rm.user")
    s2, f = facts()
    _, lst = P.checks(A, cpA)
    check("after an identity correction it is absent, and the GET reads the check stale: true", s == 200 and s2 == 200
          and A["ref"] in f and "bureauScore" not in f[A["ref"]]
          and ((lst or {}).get("checks") or [{}])[0].get("stale") is True, f"{s} {msg(b)[:160]}")
    pol = {"label": "Probe bureau-score eligibility (suite)", "priority": 1, "scope": {"schemes": ["W2_PROBE_SCHEME"]},
           "rules": [{"id": "KP_SCORE", "label": "Key person bureau score at least 650", "severity": "HARD",
                      "applies": "KEY_PERSON", "fact": "bureauScore", "op": "GTE", "value": 650,
                      "reasonCode": "DR_ELIGIBILITY"}], "illustrative": True, "active": False}
    s, b = D3.submit_master(w.cfg, "ELIGIBILITY_POLICY", "W2_PROBE", pol)
    check("an ELIGIBILITY_POLICY draft with a person rule on bureauScore passes the gate (bureauScore is a PERSON_FACT)",
          s == 200, f"{s} {msg(b)[:240]}")
    if s == 200:
        rs, _ = H.call(w.cfg, "POST", f"/api/masters/records/{b.get('id')}/reject", {"reason": "suite probe"},
                       actor="config.checker")
        check("...and the probe draft is rejected, nothing left pending", rs == 200, f"{rs}")
    bad = dict(pol, rules=[dict(pol["rules"][0], fact="bureauScoreX")])
    s, b = D3.submit_master(w.cfg, "ELIGIBILITY_POLICY", "W2_PROBE_BAD", bad)
    check("...while an unknown person fact is still 400", s == 400, f"{s} {msg(b)[:200]}")


def tier4(stack, stub, w, cps, ctx):
    print("\n-- 19. the reference seeds --")
    prov = w.hub.providers()
    for code in ("REF_LITIGATION_WIRE", "REF_NEWS_WIRE", "REF_SANCTIONS_WIRE", "REF_CONSUMER_BUREAU_WIRE",
                 "REF_PERSON_SANCTIONS_WIRE"):
        v = prov.get(code) or {}
        raw_rec = ((H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_PROVIDER/{code}")[1] or {}).get("payload") or {})
        check(f"{code}: approved false, connected false, callable false, illustrative, no endpoint",
              v.get("approved") is False and v.get("connected") is False and v.get("callable") is False
              and raw_rec.get("illustrative") is True and raw_rec.get("baseUrl") == "" and raw_rec.get("host") == "",
              msg(v)[:200])
    n0 = len(stub.hits())
    q0 = (w.hub.providers().get("REF_LITIGATION_WIRE") or {}).get("usage")
    s, b = w.fetch(cps[2]["id"], "LITIGATION", "REF_LITIGATION_WIRE")
    q1 = (w.hub.providers().get("REF_LITIGATION_WIRE") or {}).get("usage")
    check("an explicit fetch on REF_LITIGATION_WIRE is refused NOT_APPROVED, unmetered, nothing sent",
          s == 409 and "NOT_APPROVED" in msg(b) and len(stub.hits()) == n0 and q0 == q1, f"{s} {msg(b)[:200]} {q0} {q1}")


def switch_off(w, routing):
    for d in ("LITIGATION", "NEWS", "SCREENING_RT"):
        try:
            D3.govern(w.cfg, "EXTERNAL_DATA_ROUTING", d, routing[d])
        except Exception as e:  # noqa: BLE001
            print(f"  (restore {d} routing: {e})")
    for code in sorted(w.probes):
        try:
            cur = (H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_PROVIDER/{code}")[1] or {}).get("payload") or {}
            if cur and (cur.get("approved") or cur.get("baseUrl")):
                D3.govern(w.cfg, "EXTERNAL_DATA_PROVIDER", code, dict(cur, approved=False, baseUrl="", host=""))
        except Exception as e:  # noqa: BLE001
            print(f"  (switch off {code}: {e})")
    prov = w.hub.providers()
    check("finally: every probe provider is unapproved, with no endpoint",
          all(prov.get(c, {}).get("approved") is False and prov.get(c, {}).get("connected") is False for c in w.probes),
          str([c for c in w.probes if prov.get(c, {}).get("approved") is not False]))


def main():
    print("== e2e_india_adapters_2: U4 lane e — litigation, news, sanctions and consumer-bureau wire mappings ==")
    stub = XS.Stub()
    per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"},
           "origination": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
    stack = H.Stack(["counterparty", "origination"], {}, "india-adapters-2-" + uuid.uuid4().hex[:4],
                    per_service_env=per)
    w = None
    try:
        stack.start()
        cps = [I1.make_cp(stack, "Wire2 Alpha Synthetic Pvt Ltd"), I1.make_cp(stack, "Wire2 Beta Synthetic Pvt Ltd"),
               I1.make_cp(stack, "Wire2 Gamma Synthetic Pvt Ltd"), I1.make_cp(stack, "Wire2 Control Synthetic Pvt Ltd")]
        w = Wire(stack, stub)
        snaps = {c["id"]: D3.master_snapshot(stack, c["id"]) for c in cps}
        doms = domain_payloads(w.cfg)
        routing = {d: (H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{d}")[1] or {}).get("payload")
                   for d in ("LITIGATION", "NEWS", "SCREENING_RT")}
        cb_routing = (H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{CB}")[1] or {}).get("payload")
        ctx = {}
        try:
            tier1(stack, stub, w, cps)
            tier2(stack, stub, w, cps, ctx)
            tier3(stack, stub, w, cps, ctx)
            tier4(stack, stub, w, cps, ctx)
        finally:
            if ctx.get("policy_restore") is not None:
                try:
                    D3.govern(w.cfg, POLICY, "DEFAULT", ctx["policy_restore"])
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore the identity policy: {e})")
            if cb_routing:
                try:
                    D3.govern(w.cfg, "EXTERNAL_DATA_ROUTING", CB, cb_routing)
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore {CB} routing: {e})")
            switch_off(w, routing)
        pol_now = (H.call(w.cfg, "GET", f"/api/masters/{POLICY}/DEFAULT")[1] or {}).get("payload") or {}
        check("finally: the identity policy carries no consumerBureau block again, and IN_CONSUMER_BUREAU's routing is "
              "the seeded one", "consumerBureau" not in pol_now
              and H.canon((H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{CB}")[1] or {}).get("payload"))
              == H.canon(cb_routing), "")
        print("\n-- 21. nothing of record moves --")
        check("the counterparty master is byte-identical for every counterparty",
              all(D3.master_snapshot(stack, cid) == s for cid, s in snaps.items()), "")
        after = domain_payloads(w.cfg)
        check("the SCREENING_RT, SCREENING_RT_PERSON, BH_EKYC, BH_CREDIT_BUREAU, LITIGATION and NEWS domain and routing "
              "payloads are byte-identical", after == doms,
              str([k for k in doms if doms[k] != after.get(k)]))
        ai = [e for c in cps for e in H.audit(stack, "counterparty", "Counterparty", c["reference"]) if e.get("actorType") == "AI"]
        check("no AI-actor audit event on any counterparty", ai == [], msg(ai)[:200])
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        shutil.rmtree(stack.data_dir, ignore_errors=True)
        stub.stop()
    print(f"\n== e2e_india_adapters_2: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
