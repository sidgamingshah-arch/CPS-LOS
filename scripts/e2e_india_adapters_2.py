#!/usr/bin/env python3
"""
U4 lane e — India adapters II: litigation, news and sanctions WIRE MAPPINGS, a person-screening mapping, and a consumer
bureau for individuals (docs/INTEGRATIONS.md §2d-W / §2d-P, docs/INDIVIDUALS.md §15).

Every wire shape is invented (scripts/external_data_wire_shapes_2.py); no real provider, host or licence is involved.
SELF-CONTAINED: a private stack of all nine services (config, counterparty, origination, risk, decision, portfolio,
copilot, limit, workflow — every peer the data-protection hub assesses, for §16b) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness), the contract stub on an OS-assigned port, the
DATA egress boot list 127.0.0.1 only. Probe providers are WIRE2_E2E_<D> (mapped) and WIRE2C_E2E_<D> (canonical twin),
governed maker-checker; every probe is switched off in `finally`.

Tier 1 (the mappings)
  1. the catalogue: the new codes, synthetic, with connector (and emits for FACTS); U3 lane e's four unchanged.
  2. the validator: a mapping on another domain's provider: 400, nothing pending; a valid mapped record is maker-checker.
  3. litigation equivalence (mapped vs twin), spot values, unusable answers (INVALID_RESPONSE, metered, path + code,
     never a value, fallback), absent_code (no role-less pending suit lands), empty_cases FOUND with 0 cases.
  4. news equivalence; bad_scale / bad_url / absent_code / snt_no_scale unusable.
  5. sanctions: OPEN hits equal to the twin's; empty_hits NO_MATCH; no_record / no_record_no_ref / bad_scale /
     bad_score / unknown_list / absent_code / empty_lists NOT_PERFORMED with no hit opened.
  6. minimisation: the envelope plus legalName only.
  7. domain drift: the SCREENING_RT record edited after approval refuses the mapped call before any byte leaves; a
     config-service restart during the drift logs no validator ERROR for the delivered reference provider.
  7b. connector-kind drift: a domain edited to land through FACTS blocks its mapped provider.
  8. canonical providers unchanged.
Tier 2 (the person bureau)
  9. the shipped domain: personFacts, refused on every generic door, never on the panel, never a scorecard input.
 10. the policy block (closed keys, refusals) and the door before it.
 11. the door's refusals (actor, person-only, roles, no role, consent rules incl. the latest record across keys and a
     future givenAt), config down (502, never NOT_CONFIGURED), a domain requiring a fact the mapping does not emit
     (400 at submit, the blocker, the ask refused before a byte), the generic fetch carrying an identifier (409).
 12. the happy path: masked ID, minimised request, withheld hub views, ExternalDataPerson evidence, unique call_uid,
     no PAN / score / name / date of birth in any trail.
 13. unusable answers (incl. absent_code, no_record_no_ref, eicar, notfound): 502 naming the outcome and the call (the
     path is on the call-log row); a provider echoing the PAN (reject_echo) reaches neither the trail nor the 502;
     NO_RECORD; DUPLICATE refused; sparse; NO_CHECK_FOR_ID_TYPE.
 14. two people, two different reports (ok_b); each check keeps its own facts.
 15. an identity corrected during a delayed call: STALE, no row, the landed record subject_kind INDIVIDUAL.
 16. G3: inventory, subject rows, exact REFUSED_PURPOSE_ACTIVE verdicts on a live relationship; 16b. a hub erasure of
     a person whose relationships are closed anonymises both categories; the door then refuses ANONYMISED.
 17. rows present: V109.560 over a populated V109.500 store (subject_kind NULL on every copied row).
Tier 3 – 4
 18. the derived bureauScore: latest check, SCORED only, validity, the pinned consent and the latest consent record.
 19. the reference seeds: unapproved, unconnected, never called.
 20. person screening through SYNTH_PERSON_SANCTIONS_WIRE_1: mapped == twin == hand-written, {personName,
     nationality} only, no date of birth; bad_score / absent_code NOT_PERFORMED with no hit.
Every tier
 21. nothing of record moves.
 22. the whole-store scan: no probe person's clear PAN in any text column, no exception (a positive control),
     none in the hub views, no score in any audit detail.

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
    path = path_of(shape, mode)
    vals = [v for v in W2.fixture_values(shape) if v in m]
    pl = W2.planted(shape, mode)
    lab = label or f"{domain} {mode}"
    check(f"{lab}: INVALID_RESPONSE, metered", first.get("outcome") == "INVALID_RESPONSE" and first.get("metered") is True,
          msg(first)[:300])
    check(f"{lab}: the message names {path} and {CODE[shape]}", path in m and CODE[shape] in m, m[:300])
    check(f"{lab}: ...and quotes neither the planted value nor any fixture value (case-insensitive)",
          W2.TOKEN.lower() not in m.lower() and not vals and (pl is None or str(pl).lower() not in m.lower()),
          f"{vals} {m[:200]}")
    check(f"{lab}: the canonical twin answers (fallbackUsed)",
          s == 200 and b.get("fallbackUsed") is True and b.get("providerCode") == tcode and len(att) == 2, f"{s} {msg(b)[:300]}")
    w.stub.set(prefix, mode="ok")


def path_of(shape, mode):
    """The field path an unusable mode's refusal must name (a removed closed-table code reads '<path> is required')."""
    if mode == "absent_code":
        return W2.UNKNOWN_CODE_PATH[shape] + " is required"
    return (W2.MODE_PATH.get((shape, mode)) or W2.REMOVED_PATH.get((shape, mode)) or W2.GENERIC_PATH.get(mode)
            or W2.UNKNOWN_CODE_PATH[shape])


def restart_config(stack, while_down=None):
    """Stop the private config-service, run `while_down()` while it is down, start it again on the SAME port (its log
    reopened, so it holds only the restart) and wait for health. The suite's own helper: the harness is not edited."""
    for svc, proc in list(stack.procs):
        if svc == "config":
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except Exception:  # noqa: BLE001
                proc.kill()
            stack.procs.remove((svc, proc))
    time.sleep(1.0)
    out = None
    try:
        if while_down:
            out = while_down()
    finally:
        stack._spawn("config")
        up = H.wait_health(stack.ports["config"])
    if not up:
        raise RuntimeError("config-service did not come back up")
    # health answers before Spring's startup runners run (the seeders among them): wait for the schema self-check line,
    # which the runners write after the seeders, so a check of the restart's log reads the seeders' output
    deadline = time.time() + 90
    while time.time() < deadline and SEEDERS_DONE not in config_log(stack):
        time.sleep(0.5)
    return out


SEEDERS_DONE = "schema self-check [config-service]"


def mask_of(v):
    """The hub's own mask (ExternalDataHub.mask): all stars below 7 characters, else stars (at most 20) + the last 3."""
    n = len(v)
    return "*" * n if n < 7 else "*" * min(n - 3, 20) + v[n - 3:]


def config_log(stack):
    try:
        with open(os.path.join(stack.log_dir, "config.log"), errors="replace") as f:
            return f.read()
    except OSError:
        return ""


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
    for mode in ("bad_status", "amount_no_currency", "unknown_code", "absent_code", "wire_error", "wire_v2",
                 "wrong_request", "unit_scaled", "bad_date", "no_ref", "no_record_no_ref"):
        unusable(stack, w, cpC, "litigation_v1", mode, m, t, d)
    # round 2 (u4e-backend-1): a pending suit with no role is never landed as a clean record
    lit_rows = db_rows(stack, "SELECT id FROM external_data_records WHERE domain = 'LITIGATION' AND counterparty_id = ?"
                              " AND provider_code = ?", (cpC["id"], m[0]))
    check("litigation absent_code: no record of the mapped provider landed on the counterparty (the role-less pending "
          "suit was never read as not against the subject)", lit_rows == [], str(lit_rows))
    stub.set(m[1], mode="no_record", reference=f"SYN2-NR-{uuid.uuid4().hex[:6]}")
    s, b = w.fetch(cpC["id"], d, m[0])
    check("litigation res.cd 04 lands NO_RECORD (a stated absence)", s == 200
          and ((b or {}).get("record") or {}).get("resultStatus") == "NO_RECORD", f"{s} {msg(b)[:200]}")
    stub.set(m[1], mode="empty_cases", reference=f"SYN2-EC-{uuid.uuid4().hex[:6]}")
    s, b = w.fetch(cpC["id"], d, m[0])
    rec = (b or {}).get("record") or {}
    check("litigation empty_cases (cs: []): lands FOUND with cases 0 and no pending suit (hand-written)",
          s == 200 and rec.get("resultStatus") == "FOUND" and (rec.get("data") or {}).get("cases") == []
          and (rec.get("summary") or {}).get("cases") == 0 and (rec.get("summary") or {}).get("pending") == 0,
          f"{s} {msg(b)[:300]}")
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
    for mode in ("bad_scale", "bad_url", "unknown_code", "absent_code", "snt_no_scale", "bad_date"):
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
    for mode in ("no_record", "no_record_no_ref", "bad_scale", "bad_score", "unknown_list", "absent_code", "empty_lists"):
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
            pth = path_of("sanctions_v1", mode)
            check(f"sanctions {mode}: the message names {pth}, never the value",
                  pth in mm and (pl is None or str(pl) not in mm) and W2.TOKEN not in mm, mm[:200])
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
        # round 2 (u4e-backend-7): REF_SANCTIONS_WIRE now fails its validator against the drifted domain; a boot must not
        # re-validate a record it already delivered (a seeder validates only a record it is about to insert)
        restart_config(stack)
        log = config_log(stack)
        check("a config-service restart during the drift logs no 'EXTERNAL_DATA_PROVIDER/REF_SANCTIONS_WIRE is refused "
              "by its validator' line for the delivered reference provider",
              SEEDERS_DONE in log and "EXTERNAL_DATA_PROVIDER/REF_SANCTIONS_WIRE is refused by its validator" not in log,
              f"{len(log)} bytes of log")
    finally:
        D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "SCREENING_RT", orig)
    v = w.hub.providers().get(code) or {}
    check("the domain restored: the mapped provider is callable again", v.get("callable") is True, msg(v.get("blockers")))

    print("\n-- 7b. connector-kind drift: a domain edited to land through another connector blocks its mapped provider --")
    connector_drift(stack, w, cfg, {"SCREENING_RT": san[0][0], "LITIGATION": lit[0][0]})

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
    # round 4 (u4e-r3-2a): a canonical provider's 422 echoing the subject's GSTIN (which holds the PAN) and CIN — the hub
    # masks the longest value first, so no part of either is left in clear around the PAN's mask
    stub.set(lit[1][1], mode="reject_echo_ids")
    try:
        s, b = w.fetch(cpB["id"], "LITIGATION", lit[1][0])
        row = max(w.calls(lit[1][0]), key=lambda c: c.get("id") or 0, default={})
    finally:
        stub.set(lit[1][1], mode="ok")
    rm = str(row.get("message"))
    gst, cin = cpB.get("gstin"), cpB.get("cin")
    check("reject_echo_ids: the REJECTED call row holds the 422, the hub's mask of cpB's GSTIN and of its CIN, and "
          "neither clear value (case-insensitive)", row.get("outcome") == "REJECTED" and "422" in rm
          and bool(gst) and bool(cin) and mask_of(gst) in rm and mask_of(cin) in rm
          and gst.lower() not in rm.lower() and cin.lower() not in rm.lower()
          and cpB.get("pan", "").lower() not in rm.lower(), rm[:240])
    named = {c for c, p in w.hub.providers().items() if "wireMapping" in p}
    check("no canonical probe view carries a wireMapping key (and every mapped probe's does)",
          not any(c.startswith("WIRE2C_") for c in named) and {lit[0][0], news[0][0], san[0][0]} <= named,
          str(sorted(named)))
    return {"lit": lit, "news": news, "san": san}


def connector_drift(stack, w, cfg, probe_of):
    """u4e-suites-docs-1: SCREENING_RT edited to land through FACTS (else LITIGATION, if the domain gate refuses a FACTS
    SCREENING_RT): the mapped provider's view names the connector mismatch and is not callable; restored after."""
    for dom_code in ("SCREENING_RT", "LITIGATION"):
        _, dom = H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_DOMAIN/{dom_code}")
        orig = (dom or {}).get("payload") or {}
        drift = dict(orig, landingConnector="FACTS",
                     facts=[{"key": "probe", "path": "report.probe", "type": "TEXT", "required": True}])
        s, rec = D3.submit_master(cfg, "EXTERNAL_DATA_DOMAIN", dom_code, drift)
        if s != 200:
            print(f"   ({dom_code} as FACTS is refused by the domain gate: {s} {msg(rec)[:160]} — trying the next)")
            continue
        s2, _ = D3.approve(cfg, rec)
        try:
            check(f"{dom_code} drifted to landingConnector FACTS (maker-checker)", s2 == 200, str(s2))
            code = probe_of[dom_code]
            v = w.hub.providers().get(code) or {}
            want = f"the {dom_code} domain's record lands through FACTS"
            check(f"...the mapped probe {code} names the mismatch ('lands through the ... connector, but {want}') and is "
                  "not callable", v.get("callable") is False and any("lands through the" in x and want in x
                                                                     for x in v.get("blockers") or []),
                  msg(v.get("blockers")))
        finally:
            D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", dom_code, orig)
        v = w.hub.providers().get(probe_of[dom_code]) or {}
        check(f"{dom_code} restored: {probe_of[dom_code]} is callable again", v.get("callable") is True,
              msg(v.get("blockers")))
        print(f"   (the connector-kind drift used {dom_code})")
        return
    check("a domain could be drifted to FACTS for the connector-kind case", False, "both refused by the domain gate")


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
        self.all = []            # every probe person registered (the end-of-suite scan reads their PANs)

    def register(self, name, actor="rm.user", id_type="PAN"):
        pan = pan_of() if id_type == "PAN" else "P" + uuid.uuid4().hex[:7].upper()
        y, m, d = 1970 + uuid.uuid4().int % 20, 1 + uuid.uuid4().int % 12, 10 + uuid.uuid4().int % 18
        dob = f"{y}-{m:02d}-{d:02d}"
        self.clear += [pan, dob, f"{d:02d}-{m:02d}-{y}", f"{y}{m:02d}{d:02d}"]
        country = "IN" if id_type == "PAN" else "GB"
        body = {"fullName": name, "idType": id_type, "issuingCountry": country, "nationalId": pan, "nationality": country,
                "dateOfBirth": dob, "idExpiry": "2036-06-30"}
        st, b = H.call(self.cp, "POST", IND, body, actor=actor)
        if st != 200:
            raise RuntimeError(f"register {name}: {st} {msg(b)[:300]}")
        self.all.append({"ref": b["reference"], "pan": pan, "dob": dob, "name": name})
        return self.all[-1]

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
    # 10 s: §15 holds an answer 3 s while the identity is corrected (the D3 helper's 3 s default would time it out)
    w.put(m[0], "consumer_bureau_v1", m[1], timeout=10000)
    w.put(t[0], "consumer_bureau_v1", t[1], mapped=False, timeout=10000)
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

    def recorded(person):
        return [e for e in H.audit(stack, "counterparty", "Individual", person["ref"])
                if e.get("eventType") == "INDIVIDUAL_BUREAU_RECORDED"]

    # round 2 (u4e-backend-2): the LATEST consent record wins, whatever its key
    E = P.register("Wire Two Person Epsilon")
    P.link(cpA, E)
    P.consent("W2-CONSENT-E1", E, cpA)
    P.consent("W2-CONSENT-E2", E, cpA)
    P.consent("W2-CONSENT-E2", E, cpA, withdrawn="2026-03-01")
    n1 = len(stub.hits())
    s, b = P.ask(E, cpA)
    refused("a GIVEN consent under one key, then a later key given and withdrawn (the latest record is withdrawn)", s, b,
            "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
    check("...zero stub hits, no check row, no INDIVIDUAL_BUREAU_RECORDED event", len(stub.hits()) == n1
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == rows0 and recorded(E) == [], "")
    F = P.register("Wire Two Person Zeta")
    P.link(cpA, F)
    p_future = {"subjectRef": F["ref"], "subjectName": F["name"], "subjectType": "DIRECTOR", "purpose": PURPOSE,
                "givenAt": "2099-01-15", "counterpartyRef": cpA["reference"],
                "evidence": {"kind": "SIGNED_FORM", "reference": "FORM-W2-CONSENT-F"}}
    P.consents.append("W2-CONSENT-F")
    s_f, rec_f = D3.submit_master(cfg, "CONSENT_RECORD", "W2-CONSENT-F", p_future)
    if s_f == 200:
        s_fa, _ = D3.approve(cfg, rec_f)
        check("a consent given in the future is recorded (maker-checker)", s_fa == 200, str(s_fa))
        s, b = P.ask(F, cpA)
        refused("a consent given in the future (givenAt 2099-01-15) is no consent today", s, b,
                "INDIVIDUAL_BUREAU_NO_CONSENT", 409)
        check("...nothing sent", len(stub.hits()) == n1, "")
    else:
        print(f"   (a future givenAt is refused by the consent validator itself: {s_f}; the door's rule is not reached)")
        check("a consent given in the future is refused at the CONSENT_RECORD gate (never recorded)", s_f == 400, str(s_f))
    ctx["E"] = E

    # u4e-suites-docs-3: the identity policy read is STRICT — config down is 502, never "not configured"
    s_w, _ = P.checks(A, cpA, actor="analyst.user")      # warms the counterparty's RBAC directory as the asking person
    check("setup: a role-gated read as the asking person succeeds before config stops (the directory is warm)",
          s_w == 200, str(s_w))
    n2, r2 = len(stub.hits()), db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
    ev2 = len(recorded(A))
    down = restart_config(stack, while_down=lambda: P.ask(A, cpA, actor="analyst.user"))
    s, b = down
    check("config-service down: POST .../bureau is 502 (the strict policy read), never 409 NOT_CONFIGURED",
          s == 502 and "INDIVIDUAL_BUREAU_NOT_CONFIGURED" not in msg(b), f"{s} {msg(b)[:240]}")
    check("...zero stub hits, no check row, no RECORDED event", len(stub.hits()) == n2
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r2 and len(recorded(A)) == ev2, "")
    check("config back up: the policy still carries the consumerBureau block", "consumerBureau" in policy_payload(cfg), "")
    for _svc in ("counterparty", "origination"):
        H.call(stack.url(_svc), "POST", "/api/governance/rbac/cache/invalidate", None, actor="config.admin")

    # u4e-suites-docs-1: a FACTS mapping on a domain that now REQUIRES a fact the mapping does not emit
    _, cbdom = H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_DOMAIN/{CB}")
    cb_orig = (cbdom or {}).get("payload") or {}
    cb_drift = dict(cb_orig, facts=list(cb_orig.get("facts") or []) + [
        {"key": "x", "path": "report.unemitted", "type": "TEXT", "required": True}])
    D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", CB, cb_drift)
    try:
        s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE2_BAD", w.payload("WIRE2_BAD", "consumer_bureau_v1", "w2bad"))
        check("(a) a new SYNTH_CONSUMER_BUREAU_WIRE_1 provider on the drifted domain is 400 naming report.unemitted",
              s == 400 and "report.unemitted" in msg(b), f"{s} {msg(b)[:240]}")
        v = w.hub.providers().get(m[0]) or {}
        check("(b) WIRE2_E2E_CB's view names the missing required fact and is not callable",
              v.get("callable") is False and any("report.unemitted" in x for x in v.get("blockers") or []),
              msg(v.get("blockers")))
        n3 = len(stub.hits())
        s, b = P.ask(A, cpA)
        check("(c) a bureau ask is refused EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN with zero stub hits",
              s == 409 and "EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN" in msg(b) and len(stub.hits()) == n3, f"{s} {msg(b)[:240]}")
    finally:
        D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", CB, cb_orig)
    v = w.hub.providers().get(m[0]) or {}
    check("the domain restored: WIRE2_E2E_CB is callable again", v.get("callable") is True, msg(v.get("blockers")))

    # u4e-suites-docs-14: the generic door refuses the person domain even when the request carries a valid identifier
    # and the domain is routed to an APPROVED, connected provider
    n4, c4 = len(stub.hits()), len(w.hub.calls())
    s, b = w.hub.fetch(cpA["id"], CB, {"force": True, "identifiers": {"panNumber": pan_of()}})
    check("a generic fetch with identifiers {panNumber} on the routed, approved domain is 409 "
          "EXTERNAL_DATA_PERSON_BUREAU_DOOR", s == 409 and "EXTERNAL_DATA_PERSON_BUREAU_DOOR" in msg(b), f"{s} {msg(b)[:240]}")
    s, b = H.call(cp_url, "GET", f"{XD}/facts?counterpartyRef={H.q(cpA['reference'])}&domain={CB}")
    check("...the domain's /facts is the same 409", s == 409 and "EXTERNAL_DATA_PERSON_BUREAU_DOOR" in msg(b), f"{s}")
    check("...zero stub hits and no new call row", len(stub.hits()) == n4 and len(w.hub.calls()) == c4,
          f"{len(stub.hits()) - n4} hits, {len(w.hub.calls()) - c4} calls")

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
    for mode in ("score_out_of_range", "no_history_with_score", "bad_status", "absent_code", "no_record_no_ref"):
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
        last = max(w.calls(m[0]), key=lambda c: c.get("id") or 0, default={})
        pth = path_of("consumer_bureau_v1", mode)
        check(f"{mode}: the call-log row is INVALID_RESPONSE naming {pth} and the mapping; the 502 names only the hub's "
              "outcome (SOURCE_UNAVAILABLE: no provider in the order gave a usable answer) and the call uid, never the path",
              last.get("outcome") == "INVALID_RESPONSE" and pth in str(last.get("message"))
              and CODE["consumer_bureau_v1"] in str(last.get("message")) and "SOURCE_UNAVAILABLE" in msg(b)
              and str(last.get("callUid")) in msg(b) and pth not in msg(b), f"{msg(last)[:240]} || {msg(b)[:200]}")
    for mode, outcome in (("eicar", "EVIDENCE_QUARANTINED"), ("notfound", "REJECTED_BY_PROVIDER")):
        stub.set(m[1], mode=mode, reference=f"SYN2-CBQ-{uuid.uuid4().hex[:6]}")
        r0 = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
        s, b = P.ask(B, cpA)
        check(f"{mode}: 502 INDIVIDUAL_BUREAU_NOT_PERFORMED naming {outcome}, no row",
              s == 502 and "INDIVIDUAL_BUREAU_NOT_PERFORMED" in msg(b) and outcome in msg(b)
              and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r0, f"{s} {msg(b)[:240]}")
    # u4e-backend-4: a provider's error text that echoes the identifier never reaches the person-side trail or the 502
    R = P.register("Wire Two Person Rho")
    P.link(cpA, R)
    P.consent("W2-CONSENT-R", R, cpA)
    stub.set(m[1], mode="reject_echo", reference=f"SYN2-CBR-{uuid.uuid4().hex[:6]}")
    s_r, b_r = P.ask(R, cpA)        # R's own answer, kept apart: the down_echo block below asks for DE
    last = max(w.calls(m[0]), key=lambda c: c.get("id") or 0, default={})
    ctx["reject_echo_call"] = last.get("callUid")
    check("reject_echo: the provider's 422 is 502 INDIVIDUAL_BUREAU_NOT_PERFORMED naming REJECTED_BY_PROVIDER",
          s_r == 502 and "REJECTED_BY_PROVIDER" in msg(b_r), f"{s_r} {msg(b_r)[:240]}")
    rmsg = str(last.get("message"))
    check("...the reject_echo call row keeps the provider's diagnosis (the 422 and its 'invalid PAN' text) with the PAN "
          "masked, never clear (case-insensitive)", "422" in rmsg and "invalid PAN" in rmsg
          and R["pan"].lower() not in rmsg.lower(), rmsg[:200])
    ctx["reject_echo_text"] = "invalid PAN"
    # round 3 (hub provider text): an outage whose text echoes the identifier — masked on the call row and in the hub's
    # own EXTERNAL_DATA_PROVIDER_UNAVAILABLE event
    DE = P.register("Wire Two Person Down Echo")
    P.link(cpA, DE)
    P.consent("W2-CONSENT-DE", DE, cpA)
    stub.set(m[1], mode="down_echo", reference=f"SYN2-CBD-{uuid.uuid4().hex[:6]}")
    r_de = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
    s, b = P.ask(DE, cpA)
    dlast = max(w.calls(m[0]), key=lambda c: c.get("id") or 0, default={})
    dmsg = str(dlast.get("message"))
    check("down_echo: the provider's 503 is 502 INDIVIDUAL_BUREAU_NOT_PERFORMED, no row, the PAN not in the answer",
          s == 502 and "INDIVIDUAL_BUREAU_NOT_PERFORMED" in msg(b) and DE["pan"].lower() not in msg(b).lower()
          and db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r_de, f"{s} {msg(b)[:240]}")
    check("...its call row is UNAVAILABLE and keeps the 503 diagnosis ('bureau busy') with the PAN masked",
          dlast.get("outcome") == "UNAVAILABLE" and "503" in dmsg and "bureau busy" in dmsg
          and DE["pan"].lower() not in dmsg.lower(), msg(dlast)[:240])
    unav = db_rows(stack, "SELECT coalesce(summary,'') || ' ' || coalesce(detail,'') FROM audit_events WHERE "
                          "event_type = 'EXTERNAL_DATA_PROVIDER_UNAVAILABLE' AND detail LIKE ?",
                   (f"%{dlast.get('callUid')}%",))
    check("...the hub's EXTERNAL_DATA_PROVIDER_UNAVAILABLE event for that call names the 503 and holds no PAN",
          len(unav) == 1 and "503" in unav[0][0] and DE["pan"].lower() not in unav[0][0].lower(), str(unav)[:240])
    # round 4 (u4e-r3-2b): a plain-text 503 with the PAN across the 240-character cut — masked before the cut, so no
    # 4+ character prefix of the PAN reaches the call row or the hub's UNAVAILABLE event
    DL = P.register("Wire Two Person Down Long")
    P.link(cpA, DL)
    P.consent("W2-CONSENT-DL", DL, cpA)
    stub.set(m[1], mode="down_echo_long", reference=f"SYN2-CBL2-{uuid.uuid4().hex[:6]}")
    s_l, b_l = P.ask(DL, cpA)
    llast = max(w.calls(m[0]), key=lambda c: c.get("id") or 0, default={})
    lmsg = str(llast.get("message"))
    lunav = db_rows(stack, "SELECT coalesce(summary,'') || ' ' || coalesce(detail,'') FROM audit_events WHERE "
                           "event_type = 'EXTERNAL_DATA_PROVIDER_UNAVAILABLE' AND detail LIKE ?",
                    (f"%{llast.get('callUid')}%",))
    prefixes = [DL["pan"][:k].lower() for k in range(4, len(DL["pan"]) + 1)]
    ltxt = lmsg + " " + (lunav[0][0] if lunav else "")
    # round 5 (u4e-r4-1): the row read is DL's own call — DL's 502 is NOT_PERFORMED and names that row's call uid, so a
    # 502 answered before the hub wrote a row (a consent read failing, HUB_FAILED) can never pass on DE's row
    check("down_echo_long: 502 NOT_PERFORMED naming the call row read; that row and its UNAVAILABLE event hold 'bureau "
          "busy' and no 4+ character prefix of the PAN (case-insensitive)", s_l == 502
          and "INDIVIDUAL_BUREAU_NOT_PERFORMED" in msg(b_l) and llast.get("callUid") is not None
          and str(llast.get("callUid")) in msg(b_l) and len(lunav) == 1 and "bureau busy" in lmsg
          and "bureau busy" in lunav[0][0] and not any(x in ltxt.lower() for x in prefixes), f"{s_l} {msg(b_l)[:160]} | {ltxt[:300]}")
    check("...R's own response does not carry R's clear PAN (case-insensitive)", R["pan"].lower() not in msg(b_r).lower(),
          msg(b_r)[:200])
    whole = db_rows(stack, "SELECT count(*) FROM audit_events WHERE lower(coalesce(detail,'') || ' ' || coalesce(summary,''))"
                           " LIKE ?", (f"%{R['pan'].lower()}%",))
    check("...no audit event anywhere (detail or summary, case-insensitive) holds the clear PAN", whole[0][0] == 0, str(whole))
    npr = [e for e in H.audit(stack, "counterparty", "Individual", R["ref"])
           if e.get("eventType") == "INDIVIDUAL_BUREAU_NOT_PERFORMED"]
    check("...the INDIVIDUAL_BUREAU_NOT_PERFORMED event names the outcome and the call uid",
          len(npr) == 1 and "REJECTED_BY_PROVIDER" in msg(npr) and str(last.get("callUid")) in msg(npr), msg(npr)[:300])
    # NO_CHECK_FOR_ID_TYPE: a person whose ID type the block names no check for
    G = P.register("Wire Two Person Passport", id_type="PASSPORT")
    P.link(cpA, G)
    P.consent("W2-CONSENT-G", G, cpA)
    n5 = len(stub.hits())
    s, b = P.ask(G, cpA)
    check("a PASSPORT holder (the block asks on PAN only): 409 INDIVIDUAL_BUREAU_NO_CHECK_FOR_ID_TYPE, nothing sent",
          s == 409 and "INDIVIDUAL_BUREAU_NO_CHECK_FOR_ID_TYPE" in msg(b) and len(stub.hits()) == n5, f"{s} {msg(b)[:240]}")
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
    stub.set(m[1], mode="sparse", reference=f"SYN2-CBS-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("sparse (enq12 / odAcc / odAmt / ccy left out): FOUND, the facts exactly the hand-written two (each left-out "
          "count ABSENT, never 0)", s == 200 and b.get("resultStatus") == "FOUND"
          and floats(b.get("facts")) == floats(W2.EXPECTED_FACTS_SPARSE), f"{s} {msg(b)[:240]}")
    stub.set(m[1], mode="ok")

    print("\n-- 14. two people, one counterparty --")
    stub.set(m[1], mode="ok_b", reference=f"SYN2-CBB-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("B's report lands (ok_b), its facts exactly the hand-written EXPECTED_FACTS_B (no overdue amount or currency: "
          "absent, never 0)", s == 200 and b.get("resultStatus") == "FOUND"
          and floats(b.get("facts")) == floats(W2.EXPECTED_FACTS_B), f"{s} {msg(b)[:200]}")
    st = dict(db_rows(stack, "SELECT id, record_state FROM external_data_records WHERE id IN (?, ?)",
                      (ctx["A_check"]["hubRecordId"], b.get("hubRecordId"))))
    check("B's FOUND record is the CURRENT one on the domain and A's hub record is SUPERSEDED (the hub keeps one current "
          "record per counterparty and domain; each check row keeps its own facts)",
          st.get(b.get("hubRecordId")) == "CURRENT" and st.get(ctx["A_check"]["hubRecordId"]) == "SUPERSEDED", str(st))
    s, lst = P.checks(A, cpA)
    a_now = ((lst or {}).get("checks") or [{}])[0]
    check("A's GET still states A's own facts (the hand-written literal, not B's), unchanged",
          s == 200 and a_now.get("id") == ctx["A_check"]["id"] and floats(a_now.get("facts")) == floats(W2.EXPECTED_FACTS)
          and floats(a_now.get("facts")) != floats(W2.EXPECTED_FACTS_B), f"{s} {msg(a_now)[:200]}")
    stub.set(m[1], mode="ok")

    print("\n-- 15. an identity correction during the call: STALE, nothing recorded --")
    S = P.register("Wire Two Person Sigma")
    P.link(cpA, S)
    P.consent("W2-CONSENT-S", S, cpA)
    stub.set(m[1], mode="ok", delay=3, reference=f"SYN2-CBST-{uuid.uuid4().hex[:6]}")
    r0 = db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0]
    rec0 = db_rows(stack, "SELECT coalesce(max(id), 0) FROM external_data_records")[0][0]
    out = {}
    try:
        th = threading.Thread(target=lambda: out.update(r=P.ask(S, cpA), t=time.time()))
        th.start()
        time.sleep(1.0)
        s_put, b_put = H.call(cp_url, "PUT", f"{IND}/{S['ref']}", {"idExpiry": "2037-03-31",
                                                                    "reason": "card renewed during the call (suite)"},
                              actor="rm.user")
        t_put = time.time()
        th.join(timeout=60)
    finally:
        stub.set(m[1], delay=0)
    s, b = out.get("r") or (0, None)
    check("the identity correction (PUT) answered 200 BEFORE the delayed bureau call returned",
          s_put == 200 and out.get("t") is not None and t_put < out["t"], f"{s_put} {msg(b_put)[:160]}")
    check("the call is refused 409 INDIVIDUAL_BUREAU_STALE", s == 409 and "INDIVIDUAL_BUREAU_STALE" in msg(b),
          f"{s} {msg(b)[:240]}")
    check("...no check row and no INDIVIDUAL_BUREAU_RECORDED event",
          db_rows(stack, "SELECT count(*) FROM individual_bureau_checks")[0][0] == r0 and recorded(S) == [], "")
    landed = db_rows(stack, "SELECT subject_kind FROM external_data_records WHERE id > ? AND domain = ? AND counterparty_id = ?",
                     (rec0, CB, cpA["id"]))
    check("...the hub record the call landed is there, subject_kind INDIVIDUAL (withheld, never the counterparty's)",
          landed == [("INDIVIDUAL",)], str(landed))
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
    lacking = [k for k in verdicts for v in (ecat.get(k) or {}).get("rows") or [] if not v.get("verdict")]
    check("an erasure assessment of A (a live relationship): every row of both categories is exactly "
          "REFUSED_PURPOSE_ACTIVE (the purpose is refused before any rule is read), no row lacks a verdict, no clear PAN",
          s == 200 and all(verdicts[k] == ["REFUSED_PURPOSE_ACTIVE"] for k in verdicts) and not lacking
          and A["pan"] not in msg(er), f"{s} {verdicts} {lacking}")
    print("   (the evidence document under ExternalDataPerson stays outside G3: Decision 15)")
    erasure_case(stack, stub, w, ctx)


IND_RULES = ("INDIVIDUALS", "INDIVIDUAL_IDV_CHECKS", "INDIVIDUAL_ROLES")
PRIV = "/api/privacy"


def erasure_case(stack, stub, w, ctx):
    """u4e-suites-docs-4 (d-privacy-1): a person whose every relationship is closed is erased through the hub (ERASURE
    by INDIVIDUAL_REF, proposed by one person, approved by another); both bureau categories are ERASABLE (no retention
    rule), and their rows are anonymised exactly as the catalogue's maps say. The person's own three categories are
    retained 0 days for this run (their KYC obligation dropped, as e2e_individuals_privacy §10 does) so the person is
    anonymised too and the door's ANONYMISED refusal can be asked; the shipped rules are restored by maker-checker."""
    print("\n-- 16b. d-privacy-1: the hub erasure of a person whose every relationship is closed --")
    P, cfg, cp_url = ctx["people"], w.cfg, w.cp
    m = ctx["cb"][0]
    shipped = {c: (H.call(cfg, "GET", f"/api/masters/RETENTION_RULE/{c}")[1] or {}).get("payload") for c in IND_RULES}
    check("the three individual retention rules are on the private stack", all(shipped.values()), msg(shipped)[:200])
    ctx["retention_restore"] = shipped
    for c, pl in shipped.items():
        if pl:
            D3.govern(cfg, "RETENTION_RULE", c, {k: v for k, v in dict(pl, retainForDays=0).items() if k != "obligation"})
    cpX = I1.make_cp(stack, "Wire2 Erased Synthetic Pvt Ltd")
    Q = P.register("Wire Two Person Erased")
    P.link(cpX, Q)
    P.consent("W2-CONSENT-Q", Q, cpX)
    stub.set(m[1], mode="ok", reference=f"SYN2-CBE-{uuid.uuid4().hex[:6]}")
    s, chk = P.ask(Q, cpX)
    check("setup: the person's report is recorded FOUND on the counterparty", s == 200 and chk.get("resultStatus") == "FOUND",
          f"{s} {msg(chk)[:200]}")
    s, b = H.call(cp_url, "POST", f"/api/counterparties/{cpX['id']}/close", {"reason": "relationship exited (suite)"},
                  actor="rm.user")
    check("setup: the person's only counterparty is closed", s == 200, f"{s} {msg(b)[:200]}")
    s, er = H.call(cp_url, "POST", f"{PRIV}/requests", {"requestType": "ERASURE", "subjectName": Q["name"],
                                                         "identifiers": {"INDIVIDUAL_REF": Q["ref"]}, "channel": "EMAIL",
                                                         "details": "e2e_india_adapters_2"}, actor="dpo.officer")
    check("an ERASURE naming the person by INDIVIDUAL_REF is registered", s == 200 and (er or {}).get("id"), f"{s} {msg(er)[:200]}")
    rid = (er or {}).get("id")
    s, asm = H.call(cp_url, "GET", f"{PRIV}/requests/{rid}/erasure-assessment", actor="dpo.officer")
    rows = {}
    for sv in (asm or {}).get("services") or []:
        if sv.get("service") == "counterparty-service":
            for c in sv.get("categories") or []:
                if c.get("dataCategory") in ("INDIVIDUAL_BUREAU_CHECKS", "INDIVIDUAL_BUREAU_REPORTS"):
                    rows.setdefault(c["dataCategory"], []).extend(c.get("rows") or [])
    check("the assessment is complete and every bureau row (checks and reports) is ERASABLE (no retention rule)",
          s == 200 and set(rows) == {"INDIVIDUAL_BUREAU_CHECKS", "INDIVIDUAL_BUREAU_REPORTS"}
          and all(r.get("verdict") == "ERASABLE" for rs in rows.values() for r in rs) and all(rows.values()),
          f"{s} {msg(rows)[:300]} {msg(asm)[:300] if s != 200 else ''}")
    s, b = H.call(cp_url, "POST", f"{PRIV}/requests/{rid}/erasure", None, actor="dpo.officer")
    check("the erasure is proposed by dpo.officer", s == 200, f"{s} {msg(b)[:240]}")
    s, done = H.call(cp_url, "POST", f"{PRIV}/requests/{rid}/erasure/approve", {"note": "erase (suite)"}, actor="dpo.checker")
    res = (done or {}).get("erasureResult") or {}
    check("...and approved by dpo.checker, nothing refused", s == 200 and res.get("refused") == 0 and res.get("applied", 0) >= 1,
          f"{s} {msg(done)[:300]}")
    crow = db_rows(stack, "SELECT subject_masked, facts, identity_fingerprint FROM individual_bureau_checks WHERE id = ?",
                   (chk.get("id"),))
    check("the check row: subject_masked '[ANONYMISED]', facts '{}', identity_fingerprint NULL",
          crow == [("[ANONYMISED]", "{}", None)], str(crow))
    rrow = db_rows(stack, "SELECT data, summary, subject_masked FROM external_data_records WHERE id = ?", (chk.get("hubRecordId"),))
    check("the hub's report row: data '{}', summary '{}', subject_masked '[ANONYMISED]'",
          rrow == [("{}", "{}", "[ANONYMISED]")], str(rrow))
    n0 = len(stub.hits())
    s, b = P.ask(Q, cpX)
    check("the door on the anonymised person: 409 INDIVIDUAL_ANONYMISED, nothing sent",
          s == 409 and "INDIVIDUAL_ANONYMISED" in msg(b) and len(stub.hits()) == n0, f"{s} {msg(b)[:240]}")
    for c, pl in shipped.items():
        if pl:
            D3.govern(cfg, "RETENTION_RULE", c, pl)
    ctx["retention_restore"] = None
    now = {c: (H.call(cfg, "GET", f"/api/masters/RETENTION_RULE/{c}")[1] or {}).get("payload") for c in IND_RULES}
    check("the shipped individual retention rules are restored", all(H.canon(now[c]) == H.canon(shipped[c]) for c in IND_RULES), "")


def tier3(stack, stub, w, cps, ctx):
    print("\n-- 18. the derived bureauScore person fact --")
    P, A, B, D = ctx["people"], ctx["A"], ctx["B"], ctx["D"]
    cpA = cps[0]

    def facts(as_of=None):
        q = f"/api/individuals/eligibility-facts?counterpartyId={cpA['id']}" + (f"&asOf={as_of}" if as_of else "")
        s, b = H.call(w.cp, "GET", q, actor="system.origination-service")
        return s, {r["individualRef"]: r.get("facts") or {} for r in (b or {}).get("persons") or []}

    s, f = facts()
    check("A's latest check states bureauScore 748; B's latest (FOUND, SCORED, ok_b) states 655 — two people, two scores",
          s == 200 and f.get(A["ref"], {}).get("bureauScore") == 748 and f.get(B["ref"], {}).get("bureauScore") == 655,
          f"{s} {msg(f)[:300]}")
    check("a person with no check states none", "bureauScore" not in f.get(D["ref"], {"bureauScore": 1}), "")
    # round 2 (u4e-backend-2): a withdrawal recorded under a SECOND key for the same person, purpose and counterparty
    P.consent("W2-CONSENT-A2", A, cpA)
    s, f = facts()
    check("a second consent key given for A: still 748", s == 200 and f.get(A["ref"], {}).get("bureauScore") == 748, msg(f)[:200])
    P.consent("W2-CONSENT-A2", A, cpA, withdrawn="2026-03-01")
    s, f = facts()
    check("...that second key withdrawn (the LATEST record): bureauScore absent for A, though the pinned key is GIVEN",
          s == 200 and A["ref"] in f and "bureauScore" not in f[A["ref"]], msg(f.get(A["ref"]))[:200])
    P.consent("W2-CONSENT-A2", A, cpA)
    s, f = facts()
    check("...given again (a GIVEN record later than the withdrawn one restores it): 748 again",
          s == 200 and f.get(A["ref"], {}).get("bureauScore") == 748, msg(f.get(A["ref"]))[:200])
    # u4e-suites-docs-12: the LATEST check decides, and only a SCORED file states a score
    m, t = ctx["cb"]
    stub.set(m[1], mode="no_record", reference=f"SYN2-CBL-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(B, cpA)
    check("setup: a fresh NO_RECORD check is B's latest", s == 200 and b.get("resultStatus") == "NO_RECORD", f"{s} {msg(b)[:200]}")
    s, f = facts()
    check("B's latest check is NO_RECORD: bureauScore absent for B (an earlier FOUND 655 is not read)",
          s == 200 and B["ref"] in f and "bureauScore" not in f[B["ref"]], msg(f.get(B["ref"]))[:200])
    NH = P.register("Wire Two Person NoHistory")
    P.link(cpA, NH)
    P.consent("W2-CONSENT-NH", NH, cpA)
    stub.set(t[1], mode="no_history_scored", reference=f"SYN2-CBNH-{uuid.uuid4().hex[:6]}")
    s, b = P.ask(NH, cpA, provider=t[0])
    check("setup: the canonical twin, asked by providerCode, lands a FOUND NO_HISTORY file stating a score",
          s == 200 and b.get("resultStatus") == "FOUND" and b.get("providerCode") == t[0]
          and floats(b.get("facts")) == floats(W2.EXPECTED_FACTS_NO_HISTORY), f"{s} {msg(b)[:240]}")
    # u4e-r2-1: the canonical person-bureau request carries the person's identifier alone — nothing else of the subject
    hit = (stub.hits(t[1]) or [{}])[-1]
    raw = (hit.get("raw") or "").encode()
    req = hit.get("body") or {}
    check("the canonical person-bureau request's subject is exactly {panNumber: NH's PAN}",
          req.get("subject") == {"panNumber": NH["pan"]}, msg(req.get("subject"))[:200])
    leaks = [v for v in (NH["name"], NH["dob"], NH["dob"][8:10] + "-" + NH["dob"][5:7] + "-" + NH["dob"][:4],
                         NH["dob"].replace("-", ""), cpA["legalName"], cpA.get("pan"), cpA.get("cin"),
                         cpA.get("reference"), cpA.get("registrationNo"))
             if v and v.encode() in raw]
    check("...its bytes hold neither NH's name nor date of birth (three forms) nor cpA's name, PAN, CIN, reference or "
          "registration number", raw and not leaks, f"leaked {leaks}")
    s, f = facts()
    check("a NO_HISTORY file with a score states no bureauScore (only a SCORED file does)",
          s == 200 and NH["ref"] in f and "bureauScore" not in f[NH["ref"]], msg(f.get(NH["ref"]))[:200])
    stub.set(m[1], mode="ok")
    stub.set(t[1], mode="ok")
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


PSD = "SCREENING_RT_PERSON"


def person_screening(stack, stub, w, cps, ctx):
    """u4e-backend-6 §20: a person screened on the individuals door through the reference person-sanctions mapping —
    the only mapping that needs Decision 17's identifier-TYPE widening (nationality)."""
    print("\n-- 20. person screening through SYNTH_PERSON_SANCTIONS_WIRE_1 --")
    P, cfg, cpA = ctx["people"], w.cfg, cps[0]
    m, t, d = w.pair("person_sanctions_v1", "PS")
    check("the mapped provider and its twin are governed on SCREENING_RT_PERSON", d == PSD, d)
    w.hub.route(PSD, [m[0]])
    cur = policy_payload(cfg)
    D3.govern(cfg, POLICY, "DEFAULT", dict(cur, screening={"domain": PSD, "nameKey": "personName",
                                                          "nationalityKey": "nationality", "validForDays": 365}))
    PS1 = P.register("Wire Two Person Screened")
    PS2 = P.register("Wire Two Person Twinned")
    for x in (PS1, PS2):
        P.link(cpA, x)
    ref = f"SYN2-PS-{uuid.uuid4().hex[:6]}"
    stub.set(m[1], mode="ok", reference=ref)
    stub.set(t[1], mode="ok", reference=ref)
    h0 = len(stub.hits(m[1]))
    s1, b1 = H.call(w.cp, "POST", f"{IND}/{PS1['ref']}/screening", {"counterpartyId": cpA["id"]}, actor="analyst.user")
    s2, b2 = H.call(w.cp, "POST", f"{IND}/{PS2['ref']}/screening", {"counterpartyId": cpA["id"], "providerCode": t[0]},
                    actor="analyst.user")
    check("the mapped and the canonical person screenings both land", s1 == 200 and s2 == 200
          and (b1 or {}).get("hubRecordId") and (b2 or {}).get("hubRecordId"), f"{s1} {msg(b1)[:240]} || {s2} {msg(b2)[:200]}")
    d1 = db_rows(stack, "SELECT data FROM external_data_records WHERE id = ?", ((b1 or {}).get("hubRecordId"),))
    d2 = db_rows(stack, "SELECT data FROM external_data_records WHERE id = ?", ((b2 or {}).get("hubRecordId"),))
    j1 = json.loads(d1[0][0]) if d1 and d1[0][0] else None
    j2 = json.loads(d2[0][0]) if d2 and d2[0][0] else None
    # the screening connector keeps the screened name and the matches on the record, not the list codes asked
    want = {k: v for k, v in W2.expected_canonical("person_sanctions_v1").items() if k != "lists"}
    check("mapped data == twin data == the hand-written expected_canonical('person_sanctions_v1') (less the list codes, "
          "which the screening connector does not keep on the record)",
          j1 is not None and floats(j1) == floats(j2) == floats(want), f"{msg(j1)[:200]} || {msg(j2)[:200]}")
    check("...each lands its one OPEN hit (MEDIUM risk) on the counterparty",
          (b1 or {}).get("result") == (b2 or {}).get("result") and ((b1 or {}).get("screening") or {}).get("openHits") == 1,
          f"{msg((b1 or {}).get('screening'))[:200]}")
    hit = (stub.hits(m[1]) or [{}])[-1]
    req = hit.get("body") or {}
    raw = (hit.get("raw") or "").encode()
    check("the mapped request reached the stub once and is exactly {hdr, qry: {personName, nationality}}",
          len(stub.hits(m[1])) == h0 + 1 and list(req.keys()) == ["hdr", "qry"]
          and req.get("qry") == {"personName": PS1["name"], "nationality": "IN"}, msg(req)[:240])
    dob = PS1["dob"]
    leaks = [v for v in (dob, dob[8:10] + "-" + dob[5:7] + "-" + dob[:4], dob.replace("-", ""), PS1["pan"],
                         cpA["legalName"], cpA.get("pan"), cpA.get("cin")) if v and v.encode() in raw]
    check("the bytes hold no date of birth (ISO, dd-MM-yyyy, yyyyMMdd), no PAN, and none of the counterparty's name, PAN "
          "or CIN", raw and not leaks, f"leaked {leaks}")
    for mode in ("bad_score", "absent_code"):
        x = P.register(f"Wire Two Person Unusable {mode.split('_')[0].title()}")
        P.link(cpA, x)
        stub.set(m[1], mode=mode, reference=f"SYN2-PSX-{uuid.uuid4().hex[:6]}")
        n_hits = len(hits_of(stack, cpA["id"]))
        s, b = H.call(w.cp, "POST", f"{IND}/{x['ref']}/screening", {"counterpartyId": cpA["id"]}, actor="analyst.user")
        last = max(w.calls(m[0]), key=lambda c: c.get("id") or 0, default={})
        pth = path_of("person_sanctions_v1", mode)
        check(f"person sanctions {mode}: 502 INDIVIDUAL_SCREENING_NOT_PERFORMED, INVALID_RESPONSE naming {pth}, no hit",
              s == 502 and "INDIVIDUAL_SCREENING_NOT_PERFORMED" in msg(b) and last.get("outcome") == "INVALID_RESPONSE"
              and pth in str(last.get("message")) and len(hits_of(stack, cpA["id"])) == n_hits,
              f"{s} {msg(b)[:200]} || {msg(last)[:200]}")
    stub.set(m[1], mode="ok")


def pan_scan(stack, w, P, ctx, cps):
    """u4e-suites-docs-11: every probe person's clear PAN, case-insensitively, over EVERY text column of EVERY table of
    the private counterparty store, with no exception (the hub masks an echoed identifier in the provider's text, and a
    positive control proves the scan reads the call row's message). Then the hub views, and no audit detail carries a
    score."""
    print("\n-- 22. the whole-store scan: no clear PAN, no score in any audit detail --")
    pans = [x["pan"] for x in P.all]
    db = os.path.join(stack.data_dir, "counterparty.db")
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    hits = []
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        for tb in tables:
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{tb}")')]
            for c in cols:
                for pan in pans:
                    q = f'SELECT rowid FROM "{tb}" WHERE lower(CAST("{c}" AS TEXT)) LIKE ?'
                    for (rowid,) in con.execute(q, (f"%{pan.lower()}%",)):
                        hits.append((tb, c, rowid, pan))
        check(f"no clear PAN of the {len(pans)} probe persons in any text column of any of the {len(tables)} tables",
              hits == [], str(hits[:6]))
        # positive control: the scan's own query, run for a text the reject_echo call row's message is known to hold,
        # finds that row (so the scan reads the column a provider echo would sit in)
        echo, probe = ctx.get("reject_echo_call"), ctx.get("reject_echo_text")
        echo_rows = {r[0] for r in con.execute("SELECT rowid FROM external_data_calls WHERE call_uid = ?", (echo,))}
        found = {r[0] for r in con.execute('SELECT rowid FROM "external_data_calls" WHERE lower(CAST("message" AS TEXT)) '
                                          'LIKE ?', (f"%{(probe or '').lower()}%",))}
        check("...positive control: the same query finds the reject_echo call row by its known provider text",
              bool(echo and probe and echo_rows) and echo_rows <= found, f"{echo_rows} {sorted(found)[:5]}")
        bad = []
        for (detail,) in con.execute("SELECT detail FROM audit_events WHERE detail IS NOT NULL"):
            try:
                dj = json.loads(detail)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(dj, dict) and ("score" in dj or any(v in (748, 655, "748", "655", W2.NO_HISTORY_SCORE)
                                                               for v in dj.values())):
                bad.append(detail[:160])
        check("no audit event's detail carries a 'score' key or the value 748 / 655 / the NO_HISTORY score", bad == [],
              str(bad[:3]))
    finally:
        con.close()
    cpA = cps[0]
    A = ctx["A"]
    _, rv = H.call(w.cp, "GET", f"{XD}/records/{ctx['A_check']['hubRecordId']}")
    _, hist = H.call(w.cp, "GET", f"{XD}/counterparties/{cpA['id']}/history")
    panel = w.hub.panel(cpA["id"])
    blob = (msg(rv) + msg(hist) + msg(panel)).lower()
    check("the record view, the counterparty's history and its panel hold no probe person's clear PAN",
          not [p for p in pans if p.lower() in blob] and A["pan"].lower() not in blob, "")


FLOOR, HEAD = "109.500", "109.560"


def rows_present(live_db):
    """u4e-backend-6 §17: V109.560 over a POPULATED store held at the floor V109.500 (the e2e_flyway_migration pattern,
    e2e_india_adapters_1 §16's helpers): subject_kind is NULL on every copied row, every floor column byte-identical."""
    print(f"\n-- 17. rows present: V{HEAD} over a populated floor store (V{FLOOR}) --")
    scratch = tempfile.mkdtemp(prefix="helix-u4e-rows-")
    datadir = os.path.join(scratch, "data")
    os.makedirs(datadir)
    db = os.path.join(datadir, "counterparty.db")
    try:
        p, lf, _, _ = I1._boot(scratch, datadir, "floor", target=FLOOR)
        I1._stop(p, lf)
        hist = I1._flyway(db) if os.path.exists(db) else {}
        built = hist and max(hist, key=lambda v: tuple(int(x) for x in v.split("."))) == FLOOR
        check(f"a private counterparty store is built with its schema held at V{FLOOR}", bool(built), str(sorted(hist)[-3:]))
        if not built:
            return
        table = "external_data_records"
        fc = I1._cols(db, table)
        check(f"at V{FLOOR} {table} has no subject_kind column", "subject_kind" not in fc, str(fc))
        src = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        con = sqlite3.connect(db)
        try:
            live_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            common = [c for c in fc if c in live_cols]
            q = ", ".join(f'"{c}"' for c in common)
            data = src.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
            con.executemany(f"INSERT INTO {table} ({q}) VALUES ({', '.join('?' for _ in common)})", data)
            con.commit()
        finally:
            src.close()
            con.close()
        before = I1._rows(db, table, fc)
        check(f"the floor store is POPULATED ({len(before)} {table} rows copied from this suite's store)", len(before) > 0,
              str(len(before)))
        p, lf, port, up = I1._boot(scratch, datadir, "head")
        try:
            check("the populated store boots at the head", up, scratch)
            if not up:
                return
            check(f"V{HEAD} is in the Flyway history, applied successfully", I1._flyway(db).get(HEAD) == 1, "")
            check(f"{table}.subject_kind exists after V{HEAD}", "subject_kind" in I1._cols(db, table), "")
            check(f"{table}: every row keeps every floor column byte-identical ({len(before)} rows)",
                  I1._rows(db, table, fc) == before, "")
            sk = I1._rows(db, table, ["subject_kind"])
            check(f"{table}: subject_kind is NULL on every copied row (never a default)", all(r[0] is None for r in sk),
                  str(sk[:3]))
            check("individual_bureau_checks exists after the head, empty",
                  db_rows_at(db, "SELECT count(*) FROM individual_bureau_checks") == [(0,)], "")
        finally:
            I1._stop(p, lf)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def db_rows_at(db, sql, args=()):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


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
    # every DataProtectionPeers peer is booted: the hub proposes an erasure only on a complete assessment (§16b)
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "copilot", "limit", "workflow"], {},
                    "india-adapters-2-" + uuid.uuid4().hex[:4], per_service_env=per)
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
        ps_routing = (H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_ROUTING/{PSD}")[1] or {}).get("payload")
        ctx = {}
        try:
            tier1(stack, stub, w, cps)
            tier2(stack, stub, w, cps, ctx)
            tier3(stack, stub, w, cps, ctx)
            tier4(stack, stub, w, cps, ctx)
            person_screening(stack, stub, w, cps, ctx)
            pan_scan(stack, w, ctx["people"], ctx, cps)
        finally:
            if ctx.get("policy_restore") is not None:
                try:
                    D3.govern(w.cfg, POLICY, "DEFAULT", ctx["policy_restore"])
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore the identity policy: {e})")
            for c, pl in (ctx.get("retention_restore") or {}).items():
                try:
                    if pl:
                        D3.govern(w.cfg, "RETENTION_RULE", c, pl)
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore RETENTION_RULE/{c}: {e})")
            if cb_routing:
                try:
                    D3.govern(w.cfg, "EXTERNAL_DATA_ROUTING", CB, cb_routing)
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore {CB} routing: {e})")
            if ps_routing:
                try:
                    D3.govern(w.cfg, "EXTERNAL_DATA_ROUTING", PSD, ps_routing)
                except Exception as e:  # noqa: BLE001
                    print(f"  (restore {PSD} routing: {e})")
            switch_off(w, routing)
        pol_now = (H.call(w.cfg, "GET", f"/api/masters/{POLICY}/DEFAULT")[1] or {}).get("payload") or {}
        check("finally: the identity policy carries no consumerBureau or screening block again, and IN_CONSUMER_BUREAU's "
              "routing is the seeded one", "consumerBureau" not in pol_now and "screening" not in pol_now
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
        stack.stop(keep_data=True)
        rows_present(os.path.join(stack.data_dir, "counterparty.db"))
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
