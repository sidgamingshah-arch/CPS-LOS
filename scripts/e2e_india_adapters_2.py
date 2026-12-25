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


def hit_key(h):
    return (h.get("listSource"), h.get("matchedName") or h.get("name"), float(h.get("score") or h.get("matchScore") or 0),
            h.get("riskLevel") or h.get("risk"), h.get("disposition"))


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
    s_self, _ = D3.approve(cfg, rec, checker="config.admin")
    s2, a2 = D3.approve(cfg, rec)
    w.probes.add("WIRE2_E2E_LIT0")
    check("a valid mapped LITIGATION provider: accepted, self-approval refused, a second person approves",
          s == 200 and s_self in (400, 403, 409) and s2 == 200 and ((a2 or {}).get("payload") or {}).get("wireMapping")
          == CODE["litigation_v1"], f"{s} {s_self} {s2}")
    _, pend = H.call(cfg, "GET", "/api/masters/queue/pending")
    left = [p for p in pend or [] if str(p.get("recordKey")).startswith("WIRE2_")]
    check("nothing is left pending", left == [], msg(left)[:200])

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
          len(new_m) == 1 and strip(new_m[0]) == strip(new_t[0]) and new_m[0].get("disposition") == "OPEN",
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
        s, b = fetch(code)
        hit = (stub.hits(prefix) or [{}])[-1]
        raw = (hit.get("raw") or "").encode()
        req = hit.get("body") or {}
        check(f"{label}: the request is {{hdr, qry}} with qry exactly [legalName]",
              list(req.keys()) == ["hdr", "qry"] and list((req.get("qry") or {}).keys()) == ["legalName"], msg(req)[:200])
        leaks = [k for k in ("pan", "cin", "registrationNo", "gstin") if cpC.get(k) and cpC[k].encode() in raw]
        leaks += ["cpsReference"] if cpC["reference"].encode() in raw else []
        check(f"{label}: the PAN, CIN, registration number, GSTIN and reference appear nowhere in the bytes",
              raw and not leaks, f"leaked {leaks}")
        row = next((c for c in w.calls(code) if c.get("requestSha256")), {})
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
    check("no canonical probe view carries a wireMapping key",
          not any(c.startswith("WIRE2C_") for c in named), str(sorted(named)))
    return {"lit": lit, "news": news, "san": san}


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
        try:
            tier1(stack, stub, w, cps)
        finally:
            switch_off(w, routing)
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
