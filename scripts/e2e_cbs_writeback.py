#!/usr/bin/env python3
"""
Theme Q (lane b) — core-banking write-back: the COLLATERAL_REGISTER feed, the governed CBS endpoint on its own CBS
egress channel, and the delivery outbox that posts the LIMITS / COLLATERAL / GL batches with every attempt and the
CBS's answer kept as evidence.

    POST /portfolio/api/exports/collateral                     CORE_BANKING / COLLATERAL_REGISTER (quotes origination)
    CBS_ENDPOINT/<CODE> master (config, maker-checker)         helix-common CbsEndpointPolicy, closed schema
    POST /portfolio/api/sweeps/cbs-delivery-sweep/run-now      one bounded pass of the outbox (a person)
    GET  /portfolio/api/cbs/coverage?asOf=                     every endpoint x subscribed feed, one state each
    GET  /portfolio/api/cbs/deliveries[?status=&endpoint=]     rows; /{id} with attempts and evidence ids
    POST /portfolio/api/cbs/deliveries/{id}/requeue {reason}   a named person holding cbs-delivery-operate

A PRIVATE stack (`_ai_safety_harness.Stack`, OS-assigned ports, its own HELIX_DATA_DIR): portfolio boots with
HELIX_CBS_EGRESS_ALLOWED_HOSTS=127.0.0.1, so a stub CBS on 127.0.0.1 is on the CBS channel and one on the second
loopback address is not. `scripts/cbs_stub.py` answers per endpoint by mode and records every request. Backoff is
driven with a 5 s base and run-now, never by waiting for the 60 s timer (set to an hour here).

Sections:
  1. the book: two booked deals with limit trees, ECL, and collaterals at FACILITY / DEAL_LEVEL / UNRESOLVED
  2. the COLLATERAL feed: X-Actor 400; a dead origination 502 with no batch; every line equal to origination's read
     field by field; the free-text fields absent; a null currency null; the basis stated; the same day the same batch
  3. CBS_ENDPOINT validation: every rule 400 at submit and in bulk; maker = checker refused; no ACTIVE record
  4. no record: coverage NOT_CONFIGURED, a pass sends nothing
  5. a record whose host is OFF the CBS channel: HELD / CBS_EGRESS_REFUSED, the outside stub saw no byte
  6. an approved, enabled endpoint: LIMITS, COLLATERAL and GL delivered and ACKED; the posted bytes' sha256 equals the
     pin and the stored export_batches.envelope text; the headers; one attempt row each with its evidence document
  7. the status table: NACK, PARTIAL, DISCREPANT, RECEIVED under SYNC, an echo mismatch, 500s with the doubling
     backoff then ACK, FAILED after maxAttempts, 400, a redirect not followed, a slow CBS, an EICAR answer
     quarantined, an oversized answer
  8. requeue: X-Actor 400, reason 400, a SERVICE principal 403, no role 403, NACKED 409; then delivered again with the
     history kept; reads need cbs-delivery-operate
  9. concurrency: two concurrent run-now passes give one row and one post
 10. coverage states: ACKED, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED, NOT_YET_ENQUEUED
 12. Q4 the asynchronous acknowledgement: an ASYNC endpoint's RECEIVED rows AWAITING_ACK with the deadline; X-Actor
     400; a person, system.* or another API client 403; closed payload 400; unknown delivery 404 (evidence kept); an
     echo mismatch 409; an EICAR acknowledgement quarantined 409; the right client's ACK applies; a replay is a
     duplicate; terminal 409; NACK and DISCREPANT through the ingest; CBS_ACK_INGESTED SYSTEM
 13. Q6 the notice: one CBS_DELIVERY_FAILED per failure state reached (NACKED, PARTIAL, DISCREPANT, FAILED, REFUSED,
     ANSWER_QUARANTINED), dedupe cbs:<id>:<status>:<attempt>, enqueued to LOAN_OPS, no applicant leg; none for ACKED
 11. the safety contract: exposures, ECL rows, limit trees, collaterals and every export envelope byte-identical; every
     ExportBatch still GENERATED; CBS_* events SYSTEM, the requeue HUMAN

Every abort is a FAIL (the harness's check counts it); never a vacuous pass (at least one line per feed is asserted).
"""
import datetime
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
from cbs_stub import CbsStub  # noqa: E402

NAME = "e2e_cbs_writeback"
R = H.Results()
check = R.check
TODAY = datetime.date.today().isoformat()
YESTERDAY = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
TOMORROW = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
OPS = "loan.ops"
MAKER = "cbs.maker.cfg"
CHECKER = "cbs.checker.cfg"
FEEDS = ["CORE_BANKING:LIMIT_SANCTION", "CORE_BANKING:COLLATERAL_REGISTER", "FINANCE_GL:PROVISION_ENTRY"]
EXCLUDED = ("description", "owner", "location", "insurerName", "counterpartyName", "climatePhysicalBand",
            "climateTransitionBand", "climateHazard", "climateSource", "priorChargeConfirmedBy", "climateConfirmedBy")
QUOTED = ("collateralType", "currency", "marketValue", "valuationDate", "valuationSource", "haircut",
          "perfectionStatus", "perfectionDate", "chargeRanking", "priorChargeStatus", "registryAssetId",
          "instrumentRef", "instrumentQuantity", "insurancePolicyRef", "insuranceExpiry")


_DROP = object()
EICAR_JSON = r"X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


class Abort(Exception):
    pass


def must(st, body, label, status=200):
    if st != status:
        check(f"[setup] {label}", False, f"HTTP {st} {str(body)[:600]}")
        raise Abort(label)
    return body


def payload(url, host, **over):
    p = {"endpoint": url, "host": host, "feeds": list(FEEDS), "enabled": True, "deliverFromAsOf": TODAY,
         "ackMode": "SYNC", "timeoutMs": 2000, "maxAttempts": 3, "backoffBaseSeconds": 5,
         "purpose": "e2e CBS write-back", "owner": "loan operations"}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


class Ctx:
    pass


def run(stack, stub, outside):
    C = Ctx()
    cfg, por, orig, lim = stack.url("config"), stack.url("portfolio"), stack.url("origination"), stack.url("limit")
    db = os.path.join(stack.data_dir, "portfolio.db")

    def p_call(method, path, body=None, actor=OPS, timeout=120):
        return H.call(por, method, path, body, actor=actor, timeout=timeout)

    def run_now(actor="loan.ops"):
        st, r = p_call("POST", "/api/sweeps/cbs-delivery-sweep/run-now", actor=actor, timeout=300)
        return st, r

    def submit(code, pl, actor=MAKER):
        return H.call(cfg, "POST", "/api/masters/CBS_ENDPOINT", {"recordKey": code, "jurisdiction": None, "payload": pl},
                      actor=actor)

    def endpoint(code, pl):
        rec = must(*submit(code, pl), f"submit CBS_ENDPOINT/{code}")
        return must(*H.approve_master(stack, rec["id"], actor=CHECKER), f"approve CBS_ENDPOINT/{code}")

    def deliveries(endpoint=None, status=None):
        qs = []
        if endpoint:
            qs.append("endpoint=" + H.q(endpoint))
        if status:
            qs.append("status=" + H.q(status))
        st, r = p_call("GET", "/api/cbs/deliveries" + ("?" + "&".join(qs) if qs else ""))
        return must(st, r, "deliveries read")

    def delivery(i):
        return must(*p_call("GET", f"/api/cbs/deliveries/{i}"), f"delivery {i}")

    def stored_envelope(batch_id):
        con = sqlite3.connect(db, timeout=30)
        try:
            row = con.execute("select envelope from export_batches where id = ?", (batch_id,)).fetchone()
            return row[0] if row else None
        finally:
            con.close()

    def all_batches_db():
        con = sqlite3.connect(db, timeout=30)
        try:
            return con.execute("select id, idempotency_key, status, record_count, envelope from export_batches "
                               "order by id").fetchall()
        finally:
            con.close()

    def sha(b):
        return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------ 1. the book
    print("\n== 1. the book: two booked deals with limit trees, ECL and collaterals ==")
    C.refs = []
    C.facility_ids = {}
    for i, tag in enumerate(("A", "B")):
        cp = H.make_counterparty(stack, f"CBS Writeback {tag} {H.uuid.uuid4().hex[:6]} Ltd", f"CBSW{tag}{H.uuid.uuid4().hex[:8]}")
        ref = H.make_deal(stack, cp["legalName"], "working capital", 80_000_000 + i * 10_000_000, cp=cp)
        facs = must(*H.call(orig, "GET", f"/api/applications/{ref}/facilities"), f"facilities {ref}")
        fid = facs[0]["id"]
        C.facility_ids[ref] = {f["id"]: f["reference"] for f in facs}
        for body in ({"collateralType": "RECEIVABLES", "description": "book debts of the borrower (private text)",
                      "marketValue": 12_345_678.91, "valuationDate": "2026-06-30", "valuationSource": "stock audit",
                      "haircut": 0.25, "owner": "Ms Private Owner", "location": "12 Private Lane",
                      "perfectionStatus": "PERFECTED", "facilityId": fid},
                     {"collateralType": "CASH", "description": "fixed deposit", "marketValue": 5_000_000,
                      "haircut": 0, "perfectionStatus": "IN_PROGRESS"},
                     {"collateralType": "EQUITY_LISTED", "description": "pledged shares", "marketValue": 7_500_000.5,
                      "haircut": 0.5, "perfectionStatus": "NOT_PERFECTED", "facilityId": 987654321}):
            must(*H.call(orig, "POST", f"/api/applications/{ref}/collaterals", body, actor="analyst.user"),
                 f"collateral {ref}")
        must(*H.call(lim, "POST", f"/api/limits/build/{ref}", actor="credit.ops"), f"limit tree {ref}")
        must(*p_call("POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"),
             f"book {ref}")
        must(*p_call("POST", f"/api/portfolio/exposures/{ref}/ecl", actor="credit.ops"), f"ecl {ref}")
        C.refs.append(ref)
    check("two deals booked with a limit tree and an ECL run each", len(C.refs) == 2, str(C.refs))

    def record_state():
        out = {}
        for ref in C.refs:
            out[f"exp:{ref}"] = H.canon(p_call("GET", f"/api/portfolio/exposures/{ref}")[1])
            out[f"ecl:{ref}"] = H.canon(p_call("GET", f"/api/portfolio/exposures/{ref}/ecl/latest")[1])
            out[f"lim:{ref}"] = H.canon(H.call(lim, "GET", f"/api/limits/by-application?applicationRef={H.q(ref)}")[1])
            out[f"col:{ref}"] = H.canon(H.call(orig, "GET", f"/api/applications/{ref}/collaterals")[1])
        return out

    # ------------------------------------------------------------------ 2. the COLLATERAL feed
    print("\n== 2. the COLLATERAL_REGISTER feed ==")
    st, r = p_call("POST", "/api/exports/collateral", actor=None)
    check("2a the collateral feed without X-Actor is 400", st == 400, f"{st} {r}")
    st, r = p_call("POST", "/api/exports/collateral", actor="  ")
    check("2a ...and with a blank X-Actor is 400", st == 400, f"{st} {r}")

    # a dead origination: 502, no batch
    orig_proc = [p for s, p in stack.procs if s == "origination"][0]
    orig_proc.terminate()
    orig_proc.wait(timeout=30)
    stack.procs = [(s, p) for s, p in stack.procs if s != "origination"]
    st, r = p_call("POST", "/api/exports/collateral", actor="export.batch")
    check("2b a dead origination is 502 naming the path", st == 502 and "/collaterals" in str((r or {}).get("message")),
          f"{st} {r}")
    st, bl = p_call("GET", "/api/exports/batches?destination=CORE_BANKING")
    check("2b ...and no COLLATERAL_REGISTER batch was persisted",
          st == 200 and not [b for b in bl if b.get("feedType") == "COLLATERAL_REGISTER"], f"{st} {bl}")
    stack._spawn("origination")
    if not H.wait_health(stack.ports["origination"]):
        raise Abort("origination did not come back")

    st, col = p_call("POST", "/api/exports/collateral", actor="export.batch")
    col = must(st, col, "collateral feed")
    recs = (col.get("envelope") or {}).get("records") or []
    check("2c the batch is CORE_BANKING / COLLATERAL_REGISTER, keyed by the day, GENERATED",
          col.get("destination") == "CORE_BANKING" and col.get("feedType") == "COLLATERAL_REGISTER"
          and col.get("idempotencyKey") == "CORE_BANKING:COLLATERAL_REGISTER:" + TODAY
          and col.get("status") == "GENERATED", H.canon({k: col.get(k) for k in ("destination", "feedType",
                                                                                 "idempotencyKey", "status")}))
    origin = {}
    for ref in C.refs:
        for c in H.call(orig, "GET", f"/api/applications/{ref}/collaterals")[1]:
            origin[c["id"]] = (ref, c)
    check("2c one line per collateral of every booked deal (at least six)",
          len(recs) == len(origin) and len(recs) >= 6, f"{len(recs)} lines vs {len(origin)} collaterals")
    mism = []
    for line in recs:
        ref, c = origin.get(line.get("collateralId"), (None, None))
        if c is None:
            mism.append(f"unknown collateral {line.get('collateralId')}")
            continue
        for k in QUOTED:
            if line.get(k) != c.get(k):
                mism.append(f"{c['id']}.{k}: {line.get(k)!r} != {c.get(k)!r}")
        if line.get("applicationRef") != ref:
            mism.append(f"{c['id']}.applicationRef")
        fid = c.get("facilityId")
        want = ("DEAL_LEVEL", None) if fid is None else (
            ("FACILITY", C.facility_ids[ref][fid]) if fid in C.facility_ids[ref] else ("UNRESOLVED", None))
        if (line.get("facilityBasis"), line.get("facilityRef")) != want:
            mism.append(f"{c['id']} basis {line.get('facilityBasis')}/{line.get('facilityRef')} != {want}")
        if line.get("asOf") != TODAY:
            mism.append(f"{c['id']}.asOf")
    check("2d every line equals origination's read field by field (values in its own types, never rounded)",
          not mism, "; ".join(mism[:8]))
    check("2d ...the 12,345,678.91 market value and the 0.25 haircut travel verbatim",
          any(l.get("marketValue") == 12_345_678.91 and l.get("haircut") == 0.25 for l in recs), "")
    check("2e the free-text fields (description, owner, location, insurer, counterparty name, climate) are absent",
          all(not (set(EXCLUDED) & set(l.keys())) for l in recs) and "Private" not in json.dumps(recs),
          str(sorted(set().union(*[set(l.keys()) for l in recs]) & set(EXCLUDED))))
    nulls = [l for l in recs if origin[l["collateralId"]][1].get("currency") is None]
    check("2f a collateral with no currency is currency null (never the deal's)",
          nulls and all(l.get("currency") is None for l in nulls), f"{len(nulls)} null-currency collateral(s)")
    bases = {l.get("facilityBasis") for l in recs}
    check("2g FACILITY, DEAL_LEVEL and UNRESOLVED are all stated; UNRESOLVED carries no reference",
          {"FACILITY", "DEAL_LEVEL", "UNRESOLVED"} <= bases
          and all(l.get("facilityRef") is None for l in recs if l.get("facilityBasis") == "UNRESOLVED"), str(bases))
    st, col2 = p_call("POST", "/api/exports/collateral", actor="export.batch")
    check("2h the same day returns the same batch (idempotent snapshot)",
          st == 200 and col2.get("id") == col.get("id"), f"{st} {(col2 or {}).get('id')} vs {col.get('id')}")

    # the eight older feeds still generate, with the record shapes they always had
    shapes = {
        "erm": ("ERM", "OBLIGOR_RISK", {"obligorRef", "name", "segment", "jurisdiction", "sector", "grade", "pd", "lgd",
                                        "ead", "rwa", "capitalRequired", "eclStage", "ecl", "daysPastDue", "currency"}),
        "finance-gl": ("FINANCE_GL", "PROVISION_ENTRY", {"obligorRef", "glAccount", "stage", "provisionAmount",
                                                         "policy", "currency", "asOf"}),
        "cpr": ("CPR", "PORTFOLIO_COMPOSITION", {"dimension", "bucket", "ead", "sharePct"}),
        "crilc": ("CRILC", "LARGE_CREDIT", None),
        "rating": ("ERM", "OBLIGOR_RATING", None),
        "credit-proposal": ("CRM", "CREDIT_PROPOSAL", None),
        "limits": ("CORE_BANKING", "LIMIT_SANCTION", {"lineRef", "obligorRef", "applicationRef", "facilityRef", "level",
                                                      "parentRef", "code", "productType", "classification", "revolving",
                                                      "fungible", "interchangeableGroup", "sanctionedAmount",
                                                      "baseAmount", "outstanding", "cumulativeDrawn", "reserved",
                                                      "currency", "status", "expiryDate", "asOf"}),
        "raroc": ("EDW", "RAROC_PERFORMANCE", None),
    }
    C.batches = {}
    bad = []
    for path, (dest, ft, keys) in shapes.items():
        st, b = p_call("POST", f"/api/exports/{path}", actor="export.batch")
        if st != 200 or b.get("destination") != dest or b.get("feedType") != ft or b.get("status") != "GENERATED":
            bad.append(f"{path}: {st} {str(b)[:160]}")
            continue
        C.batches[path] = b
        recs_ = (b.get("envelope") or {}).get("records") or []
        if keys is not None and recs_ and set(recs_[0].keys()) != keys:
            bad.append(f"{path}: record keys {sorted(recs_[0].keys())}")
    check("2i the eight older feeds generate as before (destination, feed type, GENERATED, record shape)", not bad,
          "; ".join(bad))
    check("2i ...LIMITS and GL each carry at least one line (the delivery below is never vacuous)",
          (C.batches.get("limits", {}).get("recordCount") or 0) >= 1
          and (C.batches.get("finance-gl", {}).get("recordCount") or 0) >= 1,
          f"{C.batches.get('limits', {}).get('recordCount')} / {C.batches.get('finance-gl', {}).get('recordCount')}")
    C.col = col
    BEFORE = record_state()
    BATCHES_BEFORE = all_batches_db()

    # ------------------------------------------------------------------ 3. validation
    print("\n== 3. CBS_ENDPOINT validation (one closed schema at submit, bulk and approval) ==")
    good = payload(stub.base + "/cbs/batches", "127.0.0.1")
    bad_cases = [
        ("bad-key", good, "record key"),
        ("BAD_SCHEME", payload("ftp://127.0.0.1/x", "127.0.0.1"), "https"),
        ("BAD_HTTP", payload("http://cbs.bank.example/x", "cbs.bank.example"), "https"),
        ("BAD_HTTP127", payload("http://127.evil.example/x", "127.evil.example"), "https"),
        ("BAD_HTTP127B", payload("http://127.0.0.1.evil.example/x", "127.0.0.1.evil.example"), "https"),
        ("BAD_TRAILDOT", payload("http://localhost./x", "localhost"), "must not end with a dot"),
        ("BAD_USERINFO", payload("https://u:p@cbs.bank.example/x", "cbs.bank.example"), "user name"),
        ("BAD_QUERY", payload("https://cbs.bank.example/x?a=1", "cbs.bank.example"), "query"),
        ("BAD_FRAGMENT", payload("https://cbs.bank.example/x#f", "cbs.bank.example"), "fragment"),
        ("BAD_HOST", payload("https://cbs.bank.example/x", "other.bank.example"), "not the endpoint's host"),
        ("BAD_HOSTCASE", payload("https://cbs.bank.example/x", "CBS.bank.example"), "lower case"),
        ("BAD_FEEDS", payload(stub.base, "127.0.0.1", feeds=[]), "feeds"),
        ("BAD_FEED", payload(stub.base, "127.0.0.1", feeds=["ERM:OBLIGOR_RISK"]), "is not one of"),
        ("BAD_DUP", payload(stub.base, "127.0.0.1", feeds=[FEEDS[0], FEEDS[0]]), "twice"),
        ("BAD_ENABLED", {k: v for k, v in good.items() if k != "enabled"}, "enabled"),
        ("BAD_FROM", {k: v for k, v in good.items() if k != "deliverFromAsOf"}, "deliverFromAsOf"),
        ("BAD_FROMDATE", payload(stub.base, "127.0.0.1", deliverFromAsOf="yesterday"), "not a date"),
        ("BAD_MODE", payload(stub.base, "127.0.0.1", ackMode="EVENTUALLY"), "ackMode"),
        ("BAD_ASYNC", payload(stub.base, "127.0.0.1", ackMode="ASYNC"), "ackPrincipal"),
        ("BAD_ASYNCH", payload(stub.base, "127.0.0.1", ackMode="ASYNC", ackPrincipal="apiclient.cbs",
                               ackTimeoutHours=500), "ackTimeoutHours"),
        ("BAD_ASYNCP", payload(stub.base, "127.0.0.1", ackMode="ASYNC", ackPrincipal="loan.ops",
                               ackTimeoutHours=4), "ackPrincipal"),
        ("BAD_SYNCP", payload(stub.base, "127.0.0.1", ackPrincipal="apiclient.cbs"), "only for ASYNC"),
        ("BAD_TIMEOUT", payload(stub.base, "127.0.0.1", timeoutMs=100), "timeoutMs"),
        ("BAD_ATTEMPTS", payload(stub.base, "127.0.0.1", maxAttempts=0), "maxAttempts"),
        ("BAD_BACKOFF", payload(stub.base, "127.0.0.1", backoffBaseSeconds=1), "backoffBaseSeconds"),
        ("BAD_FRACTION", payload(stub.base, "127.0.0.1", maxAttempts=2.5), "maxAttempts"),
        ("BAD_PURPOSE", payload(stub.base, "127.0.0.1", purpose=" "), "purpose"),
        ("BAD_OWNER", {k: v for k, v in good.items() if k != "owner"}, "owner"),
        ("BAD_UNKNOWN", dict(good, secret="x"), "unknown key"),
    ]
    fails = []
    for code, pl, needle in bad_cases:
        st, r = submit(code, pl)
        if st != 400 or needle.lower() not in str((r or {}).get("message")).lower():
            fails.append(f"{code}: {st} {str(r)[:200]}")
    check(f"3a every rule is refused 400 at submit, naming the problem ({len(bad_cases)} cases)", not fails,
          "; ".join(fails[:6]))
    st, r = H.call(cfg, "POST", "/api/masters/CBS_ENDPOINT/bulk",
                   [{"recordKey": "BULK_OK", "payload": good}, {"recordKey": "BULK_BAD", "payload": next(c[1] for c in bad_cases if c[0] == "BAD_HOST")}],
                   actor=MAKER)
    check("3b a bulk upsert with one bad row is refused 400 as a whole", st == 400, f"{st} {r}")
    rec = must(*submit("SELF_APPROVED", good), "submit SELF_APPROVED")
    st, r = H.approve_master(stack, rec["id"], actor=MAKER)
    check("3c the maker cannot approve their own CBS_ENDPOINT (maker != checker, 403)",
          st == 403 and "segregation of duties" in str(r).lower(), f"{st} {r}")
    H.call(cfg, "POST", f"/api/masters/records/{rec['id']}/reject", {"reason": "e2e"}, actor=CHECKER)
    st, active = H.call(cfg, "GET", "/api/masters/CBS_ENDPOINT")
    check("3d no CBS_ENDPOINT is ACTIVE yet (none ships; nothing refused became active)", st == 200 and active == [],
          f"{st} {active}")

    # ------------------------------------------------------------------ 4. no record
    print("\n== 4. no record: NOT_CONFIGURED and nothing sent ==")
    st, cov = p_call("GET", "/api/cbs/coverage")
    check("4a coverage is NOT_CONFIGURED for every CBS feed",
          st == 200 and cov.get("state") == "NOT_CONFIGURED"
          and sorted(l["feed"] for l in cov.get("lines") or []) == sorted(FEEDS)
          and all(l["state"] == "NOT_CONFIGURED" for l in cov["lines"]), f"{st} {cov}")
    st, rn = run_now()
    check("4b a pass with no record sends nothing", st == 200 and rn.get("outcome") == "RAN"
          and (rn.get("result") or {}).get("posted") == 0 and not stub.received() and not outside.received(),
          f"{st} {rn}")
    check("4c ...and enqueues nothing", deliveries() == [], "")

    # ------------------------------------------------------------------ 5. off the channel
    print("\n== 5. an approved record whose host is OFF the CBS egress channel ==")
    endpoint("CBS_OUTSIDE", payload(outside.base + "/cbs", outside.url_host))
    st, rn = run_now()
    rows = deliveries(endpoint="CBS_OUTSIDE")
    check("5a its three batches are enqueued and HELD with EGRESS_REFUSED naming the CBS channel",
          st == 200 and len(rows) == 3 and all(r["status"] == "HELD" and "EGRESS_REFUSED" in (r["lastReason"] or "")
                                               and "CBS egress" in r["lastReason"] for r in rows),
          H.canon([(r["status"], r["lastReason"]) for r in rows]))
    check("5b the outside stub saw no byte", outside.received() == [], str(len(outside.received())))
    ev = H.audit(stack, "portfolio", "CbsDelivery", str(rows[0]["id"])) if rows else []
    refused = [e for e in ev if e.get("eventType") == "CBS_EGRESS_REFUSED"]
    check("5c CBS_EGRESS_REFUSED is on the row's trail, SYSTEM", refused and refused[0].get("actorType") == "SYSTEM",
          H.canon([(e.get("eventType"), e.get("actorType")) for e in ev]))
    run_now()
    ev2 = H.audit(stack, "portfolio", "CbsDelivery", str(rows[0]["id"])) if rows else []
    check("5d a second pass keeps it HELD and audits nothing new (a change of state only)",
          len([e for e in ev2 if e.get("eventType") == "CBS_EGRESS_REFUSED"]) == 1
          and delivery(rows[0]["id"])["status"] == "HELD" and outside.received() == [], "")
    C.outside_rows = rows

    # ------------------------------------------------------------------ 6. the happy path
    print("\n== 6. an approved, enabled endpoint on the channel: LIMITS, COLLATERAL and GL delivered ==")
    endpoint("CBS_MAIN", payload(stub.base + "/cbs/batches", "127.0.0.1"))
    st, rn = run_now()
    main = deliveries(endpoint="CBS_MAIN")
    check("6a three rows, one per subscribed feed, all ACKED",
          st == 200 and sorted(r["feed"] for r in main) == sorted(FEEDS) and all(r["status"] == "ACKED" for r in main),
          H.canon([(r["feed"], r["status"], r["lastReason"]) for r in main]))
    hdr_bad, sha_bad = [], []
    for r in main:
        got = stub.received(key=r["idempotencyKey"], endpoint="CBS_MAIN")
        text = stored_envelope(r["exportBatchId"])
        if len(got) != 1:
            hdr_bad.append(f"{r['feed']}: {len(got)} posts")
            continue
        g = got[0]
        if not (g["sha256"] == r["payloadSha256"] == sha(text) == g["headers"].get("x-helix-payload-sha256")):
            sha_bad.append(f"{r['feed']}: posted {g['sha256'][:12]} pin {r['payloadSha256'][:12]} "
                           f"stored {sha(text or '')[:12]}")
        if g["body"] != text:
            sha_bad.append(f"{r['feed']}: the posted body is not the stored envelope text")
        h = g["headers"]
        if (h.get("idempotency-key") != r["idempotencyKey"] or h.get("x-helix-contract") != "helix.cbs.delivery/1"
                or h.get("x-helix-endpoint") != "CBS_MAIN" or h.get("authorization") is not None):
            hdr_bad.append(f"{r['feed']}: {h}")
    check("6b the posted bytes' sha256 equals the pin and the stored export_batches.envelope text (verbatim)",
          not sha_bad and main, "; ".join(sha_bad))
    check("6c Idempotency-Key = the batch key, X-Helix-Contract helix.cbs.delivery/1, X-Helix-Endpoint; no credential",
          not hdr_bad and main, "; ".join(hdr_bad))
    for r in main:
        d = delivery(r["id"])
        a = d.get("attemptHistory") or []
        ok = (len(a) == 1 and a[0]["httpStatus"] == 200 and a[0]["outcome"] == "ACKED" and a[0]["evidenceDocId"]
              and a[0]["endpointHost"] == "127.0.0.1" and d.get("cbsReference") and d.get("recordsRejected") == 0)
        st_m, meta = H.call(por, "GET", f"/api/documents/{a[0]['evidenceDocId']}/meta" if a else "/x", actor=OPS)
        check(f"6d {r['feed']}: one attempt row, 200 ACKED, the answer kept as DMS evidence whose sha256 is the "
              "attempt's", ok and st_m == 200 and (meta or {}).get("sha256") == a[0]["responseSha256"],
              H.canon(d) + f" meta {st_m} {meta}")
        C.main_evidence = a[0]["evidenceDocId"] if a else None
    C.main = main

    # ------------------------------------------------------------------ 7. the status table
    print("\n== 7. the status table, one endpoint per CBS answer ==")
    LIM = ["CORE_BANKING:LIMIT_SANCTION"]
    modes = {
        "CBS_NACK": ("NACK", {}), "CBS_PARTIAL": ("PARTIAL", {}), "CBS_DISCREPANT": ("DISCREPANT", {}),
        "CBS_RECV_SYNC": ("RECEIVED", {"maxAttempts": 2}), "CBS_ECHO": ("ECHO", {}),
        "CBS_RETRY": ("FAIL500:2", {"maxAttempts": 3}), "CBS_DOWN": ("FAIL500:99", {"maxAttempts": 2}),
        "CBS_E400": ("E400", {}), "CBS_E302": ("E302", {}), "CBS_SLOW": ("SLOW:3000", {"timeoutMs": 1000}),
        "CBS_EICAR": ("EICAR", {}), "CBS_BIG": ("OVERSIZED", {}),
    }
    stub.set_mode(by_endpoint={code: m for code, (m, _) in modes.items()})
    for code, (_, over) in modes.items():
        endpoint(code, payload(stub.base + "/cbs/" + code.lower(), "127.0.0.1", feeds=LIM, **over))
    t0 = time.time()
    st, rn = run_now()
    row = {code: (deliveries(endpoint=code) or [None])[0] for code in modes}
    check("7 one row per endpoint", all(row.values()), H.canon({k: bool(v) for k, v in row.items()}))
    if not all(row.values()):
        raise Abort("status-table rows")

    def is_(code, status, needle=None):
        d = delivery(row[code]["id"])
        return d["status"] == status and (needle is None or needle in (d.get("lastReason") or "")), d

    ok, d = is_("CBS_NACK", "NACKED")
    check("7a NACK is NACKED with the CBS's errors kept", ok and "E-SCHEMA" in (d.get("errors") or ""), H.canon(d))
    ok, d = is_("CBS_PARTIAL", "PARTIAL")
    check("7b ACK with a rejection (counts reconcile) is PARTIAL, errors kept",
          ok and d.get("recordsRejected") == 1 and "E-REC" in (d.get("errors") or ""), H.canon(d))
    ok, d = is_("CBS_DISCREPANT", "DISCREPANT", "CBS_ACK_COUNT_MISMATCH")
    check("7c ACK whose counts do not reconcile is DISCREPANT (CBS_ACK_COUNT_MISMATCH)", ok, H.canon(d))
    ok, d = is_("CBS_RECV_SYNC", "PENDING", "RECEIVED_UNDER_SYNC")
    check("7d RECEIVED from a SYNC endpoint stays PENDING with backoff", ok and d.get("nextAttemptAt"), H.canon(d))
    ok, d = is_("CBS_ECHO", "PENDING", "CBS_ACK_KEY_MISMATCH")
    check("7e an echo of the wrong idempotency key stays PENDING (CBS_ACK_KEY_MISMATCH)", ok, H.canon(d))
    ok, d = is_("CBS_RETRY", "PENDING", "HTTP_500")
    n1 = datetime.datetime.fromisoformat(d["nextAttemptAt"].replace("Z", "+00:00")).timestamp() if d.get("nextAttemptAt") else 0
    check("7f a 500 stays PENDING, next attempt about 5 s on (the base backoff)",
          ok and 3 <= n1 - t0 <= 8 + (time.time() - t0), H.canon(d))
    ok, d = is_("CBS_E400", "REFUSED", "HTTP_400")
    check("7g a 400 is REFUSED (not re-sent until a person requeues)", ok, H.canon(d))
    ok, d = is_("CBS_E302", "REFUSED", "CBS_REDIRECT_NOT_FOLLOWED")
    check("7h a 302 is REFUSED (CBS_REDIRECT_NOT_FOLLOWED) and was not followed",
          ok and len(stub.received(endpoint="CBS_E302")) == 1, H.canon(d))
    ok, d = is_("CBS_SLOW", "PENDING", "TIMEOUT")
    check("7i a CBS slower than the record's timeout stays PENDING (TIMEOUT)", ok, H.canon(d))
    ok, d = is_("CBS_EICAR", "ANSWER_QUARANTINED")
    att = (d.get("attemptHistory") or [{}])[-1]
    check("7j an EICAR answer is stored as evidence, quarantined, and nothing of it is read (ANSWER_QUARANTINED)",
          ok and att.get("evidenceDocId") and d.get("cbsReference") is None, H.canon(d))
    st_q, _ = H.call(por, "GET", f"/api/documents/{att.get('evidenceDocId')}", actor=OPS)
    check("7j ...the quarantined evidence is not served (409)", st_q == 409, str(st_q))
    ok, d = is_("CBS_BIG", "PENDING", "ANSWER_TOO_LARGE")
    check("7k an oversized answer stays PENDING (ANSWER_TOO_LARGE), only its first bytes kept",
          ok and (d.get("attemptHistory") or [{}])[-1].get("evidenceDocId"), H.canon(d))

    # backoff: an immediate pass posts nothing due later
    before = len(stub.received(endpoint="CBS_RETRY"))
    run_now()
    check("7l a pass before the backoff is due posts nothing", len(stub.received(endpoint="CBS_RETRY")) == before, "")
    time.sleep(max(0, n1 - time.time()) + 0.8)
    t1 = time.time()
    run_now()
    d = delivery(row["CBS_RETRY"]["id"])
    n2 = datetime.datetime.fromisoformat(d["nextAttemptAt"].replace("Z", "+00:00")).timestamp() if d.get("nextAttemptAt") else 0
    check("7m the second 500 doubles the backoff (about 10 s)", d["status"] == "PENDING" and d["attempts"] == 2
          and 8 <= n2 - t1 <= 13, H.canon({k: d.get(k) for k in ("status", "attempts", "nextAttemptAt")}))
    dn = delivery(row["CBS_DOWN"]["id"])
    rs = delivery(row["CBS_RECV_SYNC"]["id"])
    check("7n after maxAttempts (2) a CBS that keeps failing is FAILED", dn["status"] == "FAILED", H.canon(dn))
    check("7n ...and a SYNC endpoint that keeps answering RECEIVED is FAILED", rs["status"] == "FAILED", H.canon(rs))
    time.sleep(max(0, n2 - time.time()) + 0.8)
    run_now()
    d = delivery(row["CBS_RETRY"]["id"])
    a = d.get("attemptHistory") or []
    check("7o the third attempt is ACKED, with all three attempts kept (500, 500, 200)",
          d["status"] == "ACKED" and [x["httpStatus"] for x in a] == [500, 500, 200], H.canon(a))

    # ------------------------------------------------------------------ 8. requeue
    print("\n== 8. requeue by a person; reads need cbs-delivery-operate ==")
    qid = row["CBS_EICAR"]["id"]
    st, r = p_call("GET", "/api/cbs/deliveries", actor=None)
    check("8a reads without X-Actor are 400", st == 400, f"{st} {r}")
    st, r = p_call("GET", "/api/cbs/deliveries", actor="rm.user")
    check("8a ...and an actor without cbs-delivery-operate is 403", st == 403, f"{st} {r}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{qid}/requeue", {"reason": "x"}, actor=None)
    check("8b requeue without X-Actor is 400", st == 400, f"{st} {r}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{qid}/requeue", {}, actor=OPS)
    check("8b ...without a reason is 400", st == 400, f"{st} {r}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{qid}/requeue", {"reason": "x"}, actor="system.cbs-ops")
    check("8c ...by a SERVICE principal is 403, refused as not a person (before any role is read)",
          st == 403 and "Only a named person" in str(r), f"{st} {r}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{qid}/requeue", {"reason": "x"}, actor="rm.user")
    check("8c ...by a person without cbs-delivery-operate is 403", st == 403, f"{st} {r}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{row['CBS_NACK']['id']}/requeue", {"reason": "x"}, actor=OPS)
    check("8d a NACKED delivery is not requeueable (409 CBS_DELIVERY_NOT_REQUEUEABLE)",
          st == 409 and "CBS_DELIVERY_NOT_REQUEUEABLE" in str(r), f"{st} {r}")
    stub.set_mode(by_endpoint={"CBS_EICAR": "ACK", "CBS_E400": "ACK"})
    st, r = p_call("POST", f"/api/cbs/deliveries/{qid}/requeue", {"reason": "scanner false positive cleared"},
                   actor=OPS)
    check("8e a person holding cbs-delivery-operate requeues it: PENDING, attempts reset, who and why recorded",
          st == 200 and r["status"] == "PENDING" and r["attempts"] == 0 and r["requeuedBy"] == OPS
          and r["requeueReason"] == "scanner false positive cleared", f"{st} {r}")
    p_call("POST", f"/api/cbs/deliveries/{row['CBS_E400']['id']}/requeue", {"reason": "CBS fixed its schema"},
           actor=OPS)
    run_now()
    d = delivery(qid)
    a = d.get("attemptHistory") or []
    check("8f ...then it is delivered again and ACKED, the earlier attempt kept (attempt numbers 1, 2)",
          d["status"] == "ACKED" and [x["attemptNo"] for x in a] == [1, 2]
          and a[0]["outcome"] == "ANSWER_QUARANTINED", H.canon(a))
    check("8f ...and the requeued 400 is ACKED too", delivery(row["CBS_E400"]["id"])["status"] == "ACKED", "")
    ev = H.audit(stack, "portfolio", "CbsDelivery", str(qid))
    rq = [e for e in ev if e.get("eventType") == "CBS_DELIVERY_REQUEUED"]
    check("8g CBS_DELIVERY_REQUEUED is HUMAN, by the person", rq and rq[0].get("actorType") == "HUMAN"
          and rq[0].get("actor") == OPS, H.canon([(e.get("eventType"), e.get("actorType")) for e in ev]))
    C.row = row

    # ------------------------------------------------------------------ 9. concurrency
    print("\n== 9. two concurrent passes give one row and one post ==")
    endpoint("CBS_CONC", payload(stub.base + "/cbs/conc", "127.0.0.1", feeds=LIM))
    res = []

    def go():
        res.append(run_now())

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    conc = deliveries(endpoint="CBS_CONC")
    check("9a both passes answered", len(res) == 2 and all(s == 200 for s, _ in res), H.canon(res)[:400])
    check("9b exactly one row and one post, ACKED", len(conc) == 1 and conc[0]["status"] == "ACKED"
          and len(stub.received(endpoint="CBS_CONC")) == 1, H.canon(conc))

    # ------------------------------------------------------------------ 10. coverage
    print("\n== 10. coverage: one state per endpoint x subscribed feed ==")
    endpoint("CBS_LATER", payload(stub.base + "/cbs/later", "127.0.0.1", deliverFromAsOf=TOMORROW, feeds=LIM))
    endpoint("CBS_OFF", payload(stub.base + "/cbs/off", "127.0.0.1", enabled=False, feeds=LIM))
    endpoint("CBS_HISTORY", payload(stub.base + "/cbs/hist", "127.0.0.1", deliverFromAsOf=YESTERDAY, feeds=LIM))
    st, cov = p_call("GET", "/api/cbs/coverage")
    by = {(l["endpoint"], l["feed"]): l for l in (cov or {}).get("lines") or []}
    check("10a CBS_MAIN's three feeds read ACKED", all((by.get(("CBS_MAIN", f)) or {}).get("state") == "ACKED"
                                                       for f in FEEDS), H.canon(cov)[:600])
    check("10b an endpoint delivering from tomorrow is BEFORE_DELIVER_FROM",
          (by.get(("CBS_LATER", LIM[0])) or {}).get("state") == "BEFORE_DELIVER_FROM", "")
    check("10c a disabled endpoint is ENDPOINT_DISABLED", (by.get(("CBS_OFF", LIM[0])) or {}).get("state")
          == "ENDPOINT_DISABLED", "")
    check("10d a fresh endpoint before the next pass is NOT_YET_ENQUEUED",
          (by.get(("CBS_HISTORY", LIM[0])) or {}).get("state") == "NOT_YET_ENQUEUED", "")
    st, cy = p_call("GET", f"/api/cbs/coverage?asOf={YESTERDAY}")
    by_y = {(l["endpoint"], l["feed"]): l for l in (cy or {}).get("lines") or []}
    check("10e a day with no batch is NOT_GENERATED (the outbox never generates one)",
          (by_y.get(("CBS_HISTORY", LIM[0])) or {}).get("state") == "NOT_GENERATED", H.canon(cy)[:400])
    st, r = p_call("GET", "/api/cbs/coverage?asOf=not-a-date")
    check("10f a malformed as-of is 400", st == 400, f"{st}")
    st, r = p_call("GET", "/api/cbs/coverage", actor="rm.user")
    check("10g coverage needs cbs-delivery-operate (403)", st == 403, f"{st}")

    # ------------------------------------------------------------------ 12. Q4: the asynchronous acknowledgement
    print("\n== 12. Q4: an ASYNC endpoint and the acknowledgement through the canonical ingest ==")
    ACKER = "apiclient.cbs-acker"
    stub.set_mode(by_endpoint={"CBS_ASYNC": "RECEIVED"})
    endpoint("CBS_ASYNC", payload(stub.base + "/cbs/async", "127.0.0.1", feeds=FEEDS, ackMode="ASYNC",
                                  ackPrincipal=ACKER, ackTimeoutHours=24))
    run_now()
    arows = {r["feed"]: r for r in deliveries(endpoint="CBS_ASYNC")}
    check("12a every feed posted to the ASYNC endpoint is AWAITING_ACK after its RECEIVED answer",
          sorted(arows) == sorted(FEEDS) and all(r["status"] == "AWAITING_ACK" for r in arows.values()),
          H.canon([(f, r["status"]) for f, r in arows.items()]))
    counts = {b[1]: b[3] for b in all_batches_db()}
    lim_row, col_row, gl_row = (arows[f] for f in FEEDS)
    d_lim = delivery(lim_row["id"])
    check("12a ...with its ack deadline recorded and not yet overdue", d_lim.get("ackOverdueAt")
          and d_lim.get("ackOverdue") is False, H.canon({k: d_lim.get(k) for k in ("ackOverdueAt", "ackOverdue")}))

    def ack_env(key, row_, **over):
        pl = {"endpointCode": "CBS_ASYNC", "deliveryId": row_["id"], "idempotencyKey": row_["idempotencyKey"],
              "status": "ACK", "cbsReference": "CBS-ASYNC-" + str(row_["id"]),
              "recordsAccepted": counts[row_["idempotencyKey"]], "recordsRejected": 0}
        pl.update(over)
        return {"source": "CORE_BANKING", "vendor": "stub-cbs", "idempotencyKey": key,
                "payloadVersion": "helix.cbs.ack/1", "payload": {k: v for k, v in pl.items() if v is not _DROP}}

    def ack(body, actor=ACKER):
        return p_call("POST", "/api/cbs/acknowledgements/ingest/core-banking", body, actor=actor)

    snap = H.canon(delivery(lim_row["id"]))
    st, r = ack(ack_env("ACK-L1", lim_row), actor=None)
    check("12b an acknowledgement without X-Actor is 400", st == 400, f"{st} {r}")
    for who in ("loan.ops", "system.cbs-acker", "apiclient.someone-else"):
        st, r = ack(ack_env("ACK-L1", lim_row), actor=who)
        check(f"12c an acknowledgement from {who} (not the endpoint's ackPrincipal) is 403", st == 403, f"{st} {r}")
        st_l, kept = H.call(por, "GET", f"/api/documents?subjectType=CbsAcknowledgement&subjectRef={who}", actor=OPS)
        check(f"12c ...and nothing of {who}'s acknowledgement was kept in the DMS", st_l == 200 and kept == [],
              f"{st_l} {str(kept)[:200]}")
    st_b, before_docs = H.call(por, "GET", f"/api/documents?subjectType=CbsAcknowledgement&subjectRef={ACKER}",
                               actor=OPS)
    big = ack_env("ACK-BIG", lim_row)
    big["vendor"] = "x" * 300000
    st, r = ack(big)
    st_a, after_docs = H.call(por, "GET", f"/api/documents?subjectType=CbsAcknowledgement&subjectRef={ACKER}",
                              actor=OPS)
    check("12c an acknowledgement over the size bound is 413 PAYLOAD_TOO_LARGE and nothing of it is kept",
          st == 413 and "PAYLOAD_TOO_LARGE" in str(r) and st_b == 200 and st_a == 200
          and len(after_docs) == len(before_docs), f"{st} {str(r)[:200]} docs {len(before_docs or [])}"
          f"->{len(after_docs or [])}")
    for label, body in (("an unknown payload key", ack_env("ACK-L1", lim_row, extra=1)),
                        ("a status other than ACK / NACK", ack_env("ACK-L1", lim_row, status="RECEIVED")),
                        ("no deliveryId", ack_env("ACK-L1", lim_row, deliveryId=_DROP)),
                        ("the wrong payloadVersion", {**ack_env("ACK-L1", lim_row), "payloadVersion": "v1"}),
                        ("a key over 200 characters", ack_env("K" * 200, lim_row))):
        st, r = ack(body)
        check(f"12d {label} is 400", st == 400, f"{st} {str(r)[:200]}")
    st, r = ack(ack_env("ACK-U1", lim_row, deliveryId=99999999))
    doc = None
    import re as _re
    m = _re.search(r"document (\d+)", str(r))
    if m:
        doc = m.group(1)
    st_m, meta = H.call(por, "GET", f"/api/documents/{doc}/meta", actor=OPS) if doc else (0, None)
    check("12e an unknown delivery is 404 CBS_ACK_UNKNOWN_DELIVERY, the acknowledgement kept as evidence",
          st == 404 and "CBS_ACK_UNKNOWN_DELIVERY" in str(r) and st_m == 200, f"{st} {str(r)[:200]} meta {st_m}")
    st, r = ack(ack_env("ACK-M1", lim_row, idempotencyKey="CORE_BANKING:LIMIT_SANCTION:1999-01-01"))
    check("12f an echo of another batch key is 409 CBS_ACK_KEY_MISMATCH", st == 409
          and "CBS_ACK_KEY_MISMATCH" in str(r), f"{st} {str(r)[:200]}")
    # the bytes as a CBS might send them: the EICAR signature is not valid JSON, and the scan runs BEFORE any parse
    import urllib.request as _ur
    import urllib.error as _ue
    raw = (EICAR_JSON + " " + json.dumps(ack_env("ACK-E1", lim_row))).encode()
    req = _ur.Request(por + "/api/cbs/acknowledgements/ingest/core-banking", data=raw, method="POST",
                      headers={"Content-Type": "application/json", "X-Actor": ACKER})
    try:
        with _ur.urlopen(req, timeout=60) as resp:
            st, r = resp.status, resp.read().decode()
    except _ue.HTTPError as e:
        st, r = e.code, e.read().decode()
    check("12g an acknowledgement carrying the EICAR signature is 409 CBS_ACK_QUARANTINED, nothing applied",
          st == 409 and "CBS_ACK_QUARANTINED" in str(r), f"{st} {str(r)[:200]}")
    check("12h after every refusal the delivery is unchanged (still AWAITING_ACK)", H.canon(delivery(lim_row["id"]))
          == snap, "")
    st, r = ack(ack_env("ACK-L1", lim_row))
    d = delivery(lim_row["id"])
    check("12i the endpoint's own client's ACK applies: ACKED with the CBS reference, accepted as a fresh ingestion",
          st == 200 and r.get("accepted") and not r.get("duplicate") and d["status"] == "ACKED"
          and d.get("cbsReference") == "CBS-ASYNC-" + str(lim_row["id"]), f"{st} {r} {d['status']}")
    st, r2 = ack(ack_env("ACK-L1", lim_row))
    check("12j a replay of the same acknowledgement key returns the prior result (duplicate), nothing applied twice",
          st == 200 and r2.get("duplicate") and r2.get("canonicalRef") == r.get("canonicalRef"), f"{st} {r2}")
    st, r = ack(ack_env("ACK-L2", lim_row))
    check("12k an acknowledgement of a delivery already terminal is 409 CBS_ACK_ALREADY_TERMINAL", st == 409
          and "CBS_ACK_ALREADY_TERMINAL" in str(r), f"{st} {str(r)[:200]}")
    st, r = ack(ack_env("ACK-C1", col_row, status="NACK", recordsAccepted=0,
                        errors=[{"code": "E-COLL", "message": "unknown registry id"}]))
    d = delivery(col_row["id"])
    check("12l a NACK through the ingest is NACKED with its errors kept", st == 200 and d["status"] == "NACKED"
          and "E-COLL" in (d.get("errors") or ""), f"{st} {d['status']}")
    n = counts[gl_row["idempotencyKey"]]
    st, r = ack(ack_env("ACK-G1", gl_row, recordsAccepted=n + 5))
    d = delivery(gl_row["id"])
    check("12m an ACK whose counts do not reconcile is DISCREPANT through the ingest too", st == 200
          and d["status"] == "DISCREPANT", f"{st} {d['status']}")
    ev = H.audit(stack, "portfolio", "CbsDelivery", str(lim_row["id"]))
    ing = [e for e in ev if e.get("eventType") == "CBS_ACK_INGESTED"]
    check("12n CBS_ACK_INGESTED is SYSTEM, once, naming the acknowledging client and its evidence document",
          len(ing) == 1 and ing[0].get("actorType") == "SYSTEM" and ACKER in json.dumps(ing[0])
          and "evidenceDocumentId" in json.dumps(ing[0]), H.canon(ing)[:400])
    C.async_rows = list(arows.values())

    # ------------------------------------------------------------------ 13. Q6: the CBS_DELIVERY_FAILED notice
    print("\n== 13. Q6: one CBS_DELIVERY_FAILED notice per failure state, to loan operations ==")
    p_call("POST", "/api/notifications/lifecycle-notices/sweep", actor=OPS)

    def notices_of(i):
        st_n, rows = p_call("GET", f"/api/notifications/lifecycle-notices?subjectRef={i}&eventType=CBS_DELIVERY_FAILED")
        return [r for r in (rows or []) if r.get("subjectType") == "CbsDelivery"]

    expect = {"CBS_NACK": ["NACKED"], "CBS_PARTIAL": ["PARTIAL"], "CBS_DISCREPANT": ["DISCREPANT"],
              "CBS_DOWN": ["FAILED"], "CBS_RECV_SYNC": ["FAILED"], "CBS_E302": ["REFUSED"],
              "CBS_E400": ["REFUSED"], "CBS_EICAR": ["ANSWER_QUARANTINED"], "CBS_RETRY": [], "CBS_SLOW": None,
              "CBS_ECHO": None, "CBS_BIG": None}
    bad = []
    for code, states in expect.items():
        if states is None:
            continue
        rows = notices_of(row[code]["id"])
        got = sorted(r["vars"].get("status") for r in rows)
        if got != sorted(states):
            bad.append(f"{code}: {got} (expected {states})")
        for r in rows:
            dk = r.get("dedupeKey") or ""
            if not (dk.startswith(f"cbs:{row[code]['id']}:{r['vars'].get('status')}:") and r.get("recordedBy")
                    == "system.cbs-delivery" and r.get("status") == "ENQUEUED" and r.get("notificationIds")):
                bad.append(f"{code}: {dk} {r.get('status')} {r.get('lastError')} {r.get('notificationIds')}")
            if r.get("applicantOutcome") not in (None, "NOT_ROUTED"):
                bad.append(f"{code}: an applicant leg {r.get('applicantOutcome')}")
    for r_ in main:
        if notices_of(r_["id"]):
            bad.append(f"an ACKED delivery {r_['id']} has a notice")
    check("13a each failure state gave exactly one notice (dedupe cbs:<id>:<status>:<attempt>), enqueued, no "
          "applicant leg; an ACKED or retrying delivery none", not bad, "; ".join(bad[:8]))
    ar = {r["feed"]: r for r in C.async_rows} if getattr(C, "async_rows", None) else {}
    an = [notices_of(ar[f]["id"]) for f in ar if f == "CORE_BANKING:COLLATERAL_REGISTER"]
    check("13b a NACK through the acknowledgement ingest is noticed too",
          an and len(an[0]) == 1 and an[0][0]["vars"].get("status") == "NACKED", H.canon(an)[:300])
    st_t, tpl = H.call(stack.url("config"), "GET", "/api/masters/EMAIL_TEMPLATE")
    st_r, rts = H.call(stack.url("config"), "GET", "/api/masters/NOTIFICATION_ROUTE")
    t = next((x for x in (tpl or []) if x.get("recordKey") == "CBS_DELIVERY_FAILED"), None)
    rr = next((x for x in (rts or []) if x.get("recordKey") == "CBS_DELIVERY_FAILED"), None)
    check("13c the seeded template and route exist; the route names LOAN_OPS and no applicant leg",
          t is not None and rr is not None and (rr.get("payload") or {}).get("roles") == ["LOAN_OPS"]
          and not (rr.get("payload") or {}).get("applicant") and "CBS_DELIVERY_FAILED_APPLICANT" not in
          {x.get("recordKey") for x in (tpl or [])}, H.canon(rr))

    # ------------------------------------------------------------------ 11. the safety contract
    print("\n== 11. the safety contract ==")
    AFTER = record_state()
    moved = [k for k in BEFORE if BEFORE[k] != AFTER.get(k)]
    check("11a exposures, ECL rows, limit trees and collaterals are byte-identical across every delivery act",
          not moved, ", ".join(moved))
    after_batches = all_batches_db()
    check("11b every export batch (envelope text, record count, status) is byte-identical and still GENERATED",
          after_batches == BATCHES_BEFORE and all(b[2] == "GENERATED" for b in after_batches),
          f"{len(after_batches)} vs {len(BATCHES_BEFORE)}")
    sys_bad = []
    for r in main + list(row.values()) + list(getattr(C, "async_rows", [])):
        for e in H.audit(stack, "portfolio", "CbsDelivery", str(r["id"])):
            t = e.get("eventType") or ""
            if t.startswith("CBS_") and t != "CBS_DELIVERY_REQUEUED" and e.get("actorType") != "SYSTEM":
                sys_bad.append(f"{r['id']} {t} {e.get('actorType')}")
    check("11c every CBS_* event is SYSTEM (only the requeue is HUMAN)", not sys_bad, "; ".join(sys_bad[:5]))
    evm = H.audit(stack, "portfolio", "CbsDelivery", str(main[0]["id"])) if main else []
    types = {e.get("eventType") for e in evm}
    check("11d the trail names the enqueue, the attempt and the terminal status",
          {"CBS_DELIVERY_ENQUEUED", "CBS_DELIVERY_ATTEMPTED", "CBS_DELIVERY_ACKED"} <= types, str(types))
    return C


def main():
    print(f"== {NAME}: Theme Q core-banking write-back (private stack) ==")
    bind, url_host = H.second_loopback()
    stub = CbsStub("127.0.0.1").start()
    outside = CbsStub(bind, url_host=url_host).start()
    per = {"portfolio": {"HELIX_CBS_EGRESS_ALLOWED_HOSTS": "127.0.0.1",
                         "HELIX_PORTFOLIO_CBS_DELIVERY_SWEEP_INTERVAL_MS": "3600000"}}
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit"],
                    {"HELIX_LLM_PROVIDER": "none"}, "cbs-writeback", per_service_env=per)
    try:
        stack.start()
        run(stack, stub, outside)
    except Abort as a:
        # every abort is a FAIL, whether or not a failed check preceded it
        check(f"the suite ran to completion (aborted at: {a})", False, "")
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop(keep_data=os.environ.get("KEEP_DATA") == "1")
        stub.stop()
        outside.stop()
    print(f"\n== {NAME}: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
