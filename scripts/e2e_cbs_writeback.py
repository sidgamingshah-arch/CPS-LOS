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
  1. the book: two booked deals with limit trees, ECL, and collaterals at FACILITY / DEAL_LEVEL / UNRESOLVED, every
     quoted collateral field set to a distinct value through origination's own write paths (perfect, registry asset
     id, a ruled prior charge, instrument, insurance; the currency planted, since no path sets it on a deal's collateral)
  2. the COLLATERAL feed: X-Actor 400; a dead origination 502 with no batch; every line equal to origination's read
     field by field, every quoted field non-null on at least one line; the free-text fields absent; a null currency
     null beside a stated one verbatim; the basis stated; the same day the same batch
  3. CBS_ENDPOINT validation: every rule 400 at submit, in bulk and at approval (a stored payload broken after submit);
     a jurisdiction 400 at submit, in bulk and at approval; maker = checker refused; no ACTIVE record
  4. no record: coverage NOT_CONFIGURED, a pass sends nothing
  5. a record whose host is OFF the CBS channel: HELD / CBS_EGRESS_REFUSED, the outside stub saw no byte; an
     LLM_EGRESS_ALLOWLIST record for its host on DATA leaves it HELD, one on CBS releases it (posted, ACKED)
  6. an approved, enabled endpoint: LIMITS, COLLATERAL and GL delivered and ACKED; the posted bytes' sha256 equals the
     pin and the stored export_batches.envelope text; the headers; one attempt row each with its evidence document
  7. the status table: NACK, PARTIAL, DISCREPANT, RECEIVED under SYNC, an echo mismatch, 500s with the doubling
     backoff (exactly 5 s then 10 s from the stored rows) then ACK, FAILED after maxAttempts, 400, a redirect not
     followed, a slow CBS, an EICAR answer quarantined, an oversized answer, a non-JSON 2xx and an unknown status
     (UNREADABLE_ANSWER, evidence kept, FAILED after maxAttempts), an ACK with no counts (DISCREPANT), a CBS that
     refuses the connection (CONNECTION_FAILED with backoff, ACKED once it listens)
  8. requeue: X-Actor 400, reason 400, a SERVICE principal 403, no role 403, NACKED 409; a requeued 400 that is
     refused again; then delivered again with the history kept; reads need cbs-delivery-operate
  9. two concurrent run-now passes: the sweep lock serialises them (one RAN, the other SKIPPED_LOCK_HELD or a RAN that
     enqueued and posted nothing); one row and one post. The outbox's own enqueue / claim guards under two instances
     are proved only on PostgreSQL (a follow-up in e2e_postgres_profile)
 10. coverage states: ACKED, ENDPOINT_DISABLED, BEFORE_DELIVER_FROM, NOT_GENERATED, NOT_YET_ENQUEUED
 12. Q4 the asynchronous acknowledgement: an ASYNC endpoint's RECEIVED rows AWAITING_ACK with the deadline; X-Actor
     400; a person, system.* or a client acking no ASYNC endpoint 403 (nothing kept); the client of ANOTHER ASYNC
     endpoint 403 naming this one, and 404 under its own code with this endpoint's delivery; closed payload 400;
     unknown delivery 404 (evidence kept); an echo mismatch 409; an EICAR acknowledgement quarantined 409; the right
     client's ACK applies and is the delivery's next attempt row with its evidence; a replay is a duplicate; terminal
     409; NACK and DISCREPANT through the ingest; CBS_ACK_INGESTED SYSTEM. The race: an ACK that overtakes the mark of
     its RECEIVED answer is applied and the mark leaves it; an ACK after a post that timed out here is applied. Past
     ackTimeoutHours a row reads ackOverdue (delivery and coverage) and a person may requeue it
 14. the record is re-read on every claim: a cut-off moved later holds an open row (BEFORE_DELIVER_FROM, nothing
     sent) and moving it back releases it; two ACTIVE lines of one code, or one on a jurisdiction, hold it
     (RECORD_AMBIGUOUS); an ACTIVE record whose stored payload is broken holds it (RECORD_INVALID); resolved, ACKED
 15. never a silent drop: config-service down mid-pass (RAN, registryRead false, CBS_REGISTRY_UNAVAILABLE, nothing
     sent or changed; coverage 502); portfolio killed during a post (the attempt IN_FLIGHT, nothing re-posted inside
     the lease, then OUTCOME_UNKNOWN and posted again with the same key and bytes, ACKED)
 16. a second portfolio instance on the same database (the real two-instance shape of a lost lease): the last allowed
     attempt's lease runs out while its post waits, instance 2 records it OUTCOME_UNKNOWN and FAILS (or HOLDS) the row,
     and the CBS's ACK then arrives late: the row stays OUTCOME_UNKNOWN with the answer kept on it (lateAnswers,
     CBS_DELIVERY_LATE_ANSWER), the status unchanged, no post beyond maxAttempts once released, a person's requeue the
     remedy; an ACK that decides a post still under way on an instance killed before its mark: the IN_FLIGHT row is
     left alone inside the longest lease and closed OUTCOME_UNKNOWN after it, the delivery untouched; a mark that
     fails after the answer was stored (a planted database fault): the row names the stored answer
 13. Q6 the notice: one CBS_DELIVERY_FAILED per failure state reached (NACKED, PARTIAL, DISCREPANT, FAILED, REFUSED,
     ANSWER_QUARANTINED), dedupe cbs:<id>:<status>:<attempt>, a requeued delivery refused again noticed again,
     enqueued to LOAN_OPS, no applicant leg; none for ACKED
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
from cbs_stub import CbsStub, _free_port  # noqa: E402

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

    def ns(t):
        """An ISO instant ('...T..:..:..[.fffffffff]Z') as integer nanoseconds, exactly (no float rounding)."""
        base, _, frac = t.rstrip("Z").partition(".")
        whole = datetime.datetime.fromisoformat(base).replace(tzinfo=datetime.timezone.utc)
        return int(whole.timestamp()) * 1_000_000_000 + int((frac + "000000000")[:9])

    def backoff_of(d):
        """nextAttemptAt minus the latest attempt's finishedAt, in seconds (mark writes both from one instant)."""
        a_ = (d.get("attemptHistory") or [{}])[-1]
        if not d.get("nextAttemptAt") or not a_.get("finishedAt"):
            return None
        return (ns(d["nextAttemptAt"]) - ns(a_["finishedAt"])) / 1e9

    def plant_delivery(i, **cols):
        con = sqlite3.connect(db, timeout=30)
        try:
            for k, v in cols.items():
                con.execute(f"update cbs_deliveries set {k} = {v} where id = ?", (i,))
            con.commit()
        finally:
            con.close()

    def plant_attempt(delivery_id, attempt_no, **cols):
        con = sqlite3.connect(db, timeout=30)
        try:
            for k, v in cols.items():
                con.execute(f"update cbs_delivery_attempts set {k} = {v} where delivery_id = ? and attempt_no = ?",
                            (delivery_id, attempt_no))
            con.commit()
        finally:
            con.close()

    def outcomes(d):
        return [(x["attemptNo"], x["outcome"]) for x in d.get("attemptHistory") or []]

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

    # every QUOTED collateral field non-null somewhere, each set through origination's own write path, so the
    # field-by-field comparison below is never null == null
    A = C.refs[0]
    cols_a = must(*H.call(orig, "GET", f"/api/applications/{A}/collaterals"), f"collaterals {A}")
    prim = next(c for c in cols_a if str(c.get("description") or "").startswith("Primary collateral"))
    recv = next(c for c in cols_a if c.get("collateralType") == "RECEIVABLES")
    equity = next(c for c in cols_a if c.get("collateralType") == "EQUITY_LISTED")
    cash = next(c for c in cols_a if c.get("collateralType") == "CASH")
    must(*H.call(orig, "POST", f"/api/applications/collaterals/{recv['id']}/perfect", actor="legal.officer"),
         "perfect the receivables charge (perfectionDate)")
    asset = "CBSW-ASSET-" + H.uuid.uuid4().hex[:10].upper()
    must(*H.call(orig, "POST", f"/api/collateral-registry/collaterals/{prim['id']}/asset-id",
                 {"registryAssetId": asset}, actor="analyst.user"), "bind the registry asset id")
    charge_day = (datetime.date.today() - datetime.timedelta(days=400)).isoformat()
    must(*H.call(orig, "POST", "/api/collateral-registry/ingest", {
        "source": "COLLATERAL_REGISTRY", "vendor": "cersai-sim", "idempotencyKey": "CBSW-CHG-" + asset,
        "payloadVersion": "1.0",
        "payload": {"registry": "Central Registry (e2e)", "jurisdiction": "IN-RBI", "assetClass": "PROPERTY",
                    "assetId": asset, "owner": "Borrower", "status": "SEARCHED", "searchDate": TODAY,
                    "charges": [{"chargeId": "CHG-RIVAL-1", "holder": "Rival Finance Co Ltd", "chargeType": "MORTGAGE",
                                 "amount": 25_000_000, "currency": "INR", "chargeDate": charge_day, "ranking": 1,
                                 "status": "ACTIVE"}]}}, actor="registry.ops.cbsw"), "registry charge search")
    srch = must(*H.call(orig, "GET", f"/api/collateral-registry/collaterals/{prim['id']}/searches"), "searches")
    must(*H.call(orig, "POST", f"/api/collateral-registry/searches/{srch[0]['id']}/review",
                 {"acknowledge": True, "ourRanking": 2, "note": "confirmed against the registry extract"},
                 actor="credit.officer"), "rule the prior charge (priorChargeStatus, chargeRanking)")
    must(*H.call(orig, "POST", f"/api/collateral-intel/collaterals/{equity['id']}/instrument",
                 {"instrumentRef": "INE002A01018", "quantity": 1500}, actor="analyst.user"), "bind the instrument")
    must(*H.call(orig, "POST", f"/api/collateral-journey/holdings/{prim['id']}/insurance",
                 {"policyRef": "POL-CBSW-0001", "insurerName": "Private Insurer Co", "expiry": "2027-06-30"},
                 actor="analyst.user"), "capture the insurance cover")
    # No origination write path sets a DEAL-scoped collateral's currency (only an obligor-level holding or a cash
    # margin carries one, and the deal's collateral read lists neither), so it is written in origination's own
    # database: what the feed is checked against is origination's read either way.
    con = sqlite3.connect(os.path.join(stack.data_dir, "origination.db"), timeout=30)
    try:
        con.execute("update collaterals set currency = 'USD' where id = ?", (cash["id"],))
        con.commit()
    finally:
        con.close()
    C.usd_collateral = cash["id"]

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
    vacuous = [k for k in QUOTED
               if not any(l.get(k) is not None and l.get(k) == origin[l["collateralId"]][1].get(k)
                          for l in recs if l.get("collateralId") in origin)]
    check(f"2d ...and every one of the {len(QUOTED)} quoted fields is non-null on at least one line, equal to "
          "origination's read (no field compared only as null == null)", not vacuous, str(vacuous))
    set_by_path = {"perfectionDate": TODAY, "registryAssetId": asset, "priorChargeStatus": "CONFIRMED",
                   "chargeRanking": 2, "instrumentQuantity": 1500, "insurancePolicyRef": "POL-CBSW-0001",
                   "insuranceExpiry": "2027-06-30"}
    got_set = {k: sorted({str(l.get(k)) for l in recs if l.get(k) is not None}) for k in set_by_path}
    check("2d ...the values origination's write paths set travel as written (perfection date, registry asset id, "
          "the ruled prior charge and ranking, instrument quantity, insurance policy and expiry)",
          all(str(v) in got_set[k] or (k == "instrumentQuantity" and "1500.0" in got_set[k])
              for k, v in set_by_path.items()), H.canon(got_set))
    check("2e the free-text fields (description, owner, location, insurer, counterparty name, climate) are absent",
          all(not (set(EXCLUDED) & set(l.keys())) for l in recs) and "Private" not in json.dumps(recs),
          str(sorted(set().union(*[set(l.keys()) for l in recs]) & set(EXCLUDED))))
    nulls = [l for l in recs if origin[l["collateralId"]][1].get("currency") is None]
    check("2f a collateral with no currency is currency null (never the deal's)",
          nulls and all(l.get("currency") is None for l in nulls), f"{len(nulls)} null-currency collateral(s)")
    usd = [l for l in recs if l.get("collateralId") == C.usd_collateral]
    check("2f ...and a collateral with a currency carries it verbatim (USD, beside the null-currency ones of the same "
          "INR deal)", len(usd) == 1 and usd[0].get("currency") == "USD", H.canon(usd))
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

    # approval re-runs the schema: a draft that passed submit, its stored payload then broken in config's database
    cdb = os.path.join(stack.data_dir, "config.db")

    def plant_master(rec_id, payload_=None, jurisdiction=_DROP):
        con = sqlite3.connect(cdb, timeout=30)
        try:
            if payload_ is not None:
                con.execute("update master_records set payload = ? where id = ?", (json.dumps(payload_), rec_id))
            if jurisdiction is not _DROP:
                con.execute("update master_records set jurisdiction = ? where id = ?", (jurisdiction, rec_id))
            con.commit()
        finally:
            con.close()

    def record_status(rec_id):
        con = sqlite3.connect(cdb, timeout=30)
        try:
            row_ = con.execute("select status from master_records where id = ?", (rec_id,)).fetchone()
            return row_[0] if row_ else None
        finally:
            con.close()

    late = must(*submit("APPROVE_RECHECK", good), "submit APPROVE_RECHECK")
    plant_master(late["id"], payload_=payload("https://cbs.bank.example/x", "other.bank.example"))
    st, r = H.approve_master(stack, late["id"], actor=CHECKER)
    check("3e approval re-runs the schema: a stored payload broken after submit is refused 400 naming the rule, the "
          "record still PENDING_APPROVAL", st == 400 and "not the endpoint's host" in str((r or {}).get("message"))
          and record_status(late["id"]) == "PENDING_APPROVAL", f"{st} {str(r)[:200]} {record_status(late['id'])}")
    H.call(cfg, "POST", f"/api/masters/records/{late['id']}/reject", {"reason": "e2e"}, actor=CHECKER)

    # a CBS endpoint is ONE global record: a jurisdiction would open a second ACTIVE line beside the default one
    st, r = H.call(cfg, "POST", "/api/masters/CBS_ENDPOINT", {"recordKey": "CBS_JUR", "jurisdiction": "IN-RBI",
                                                               "payload": good}, actor=MAKER)
    check("3f a CBS_ENDPOINT for a jurisdiction is refused 400 at submit",
          st == 400 and "jurisdiction" in str((r or {}).get("message")), f"{st} {str(r)[:200]}")
    st, r = H.call(cfg, "POST", "/api/masters/CBS_ENDPOINT/bulk",
                   [{"recordKey": "CBS_JUR", "jurisdiction": "AE-CBUAE", "payload": good}], actor=MAKER)
    check("3f ...and in bulk", st == 400 and "jurisdiction" in str((r or {}).get("message")), f"{st} {str(r)[:200]}")
    jur = must(*submit("CBS_JUR", good), "submit CBS_JUR")
    plant_master(jur["id"], jurisdiction="IN-RBI")
    st, r = H.approve_master(stack, jur["id"], actor=CHECKER)
    check("3f ...and at approval (a jurisdiction planted on a pending record), the record still PENDING_APPROVAL",
          st == 400 and "jurisdiction" in str((r or {}).get("message"))
          and record_status(jur["id"]) == "PENDING_APPROVAL", f"{st} {str(r)[:200]} {record_status(jur['id'])}")
    H.call(cfg, "POST", f"/api/masters/records/{jur['id']}/reject", {"reason": "e2e"}, actor=CHECKER)
    C.plant_master = plant_master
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

    # the CBS channel's second key, an ACTIVE LLM_EGRESS_ALLOWLIST record naming CBS (maker != checker): a record for
    # the same host on DATA never opens CBS
    def egress_record(channels):
        rec_ = must(*H.call(cfg, "POST", "/api/masters/LLM_EGRESS_ALLOWLIST",
                            {"recordKey": outside.url_host, "payload": {"host": outside.url_host, "channels": channels,
                                                                        "purpose": "e2e outside CBS stub"}},
                            actor="config.admin"), f"submit LLM_EGRESS_ALLOWLIST {channels}")
        out_ = must(*H.approve_master(stack, rec_["id"], actor="config.checker"), f"approve egress {channels}")
        stack.invalidate_llm()
        return out_

    egress_record(["DATA"])
    run_now()
    check("5e an approved LLM_EGRESS_ALLOWLIST record for the host on DATA leaves every row HELD and sends nothing",
          all(delivery(r["id"])["status"] == "HELD" for r in rows) and outside.received() == [],
          H.canon([(delivery(r["id"])["status"], delivery(r["id"])["lastReason"]) for r in rows]))
    cbs_rec = egress_record(["CBS"])
    check("5f a channel-CBS LLM_EGRESS_ALLOWLIST record is accepted and ACTIVE",
          cbs_rec.get("status") == "ACTIVE" and (cbs_rec.get("payload") or {}).get("channels") == ["CBS"], H.canon(cbs_rec))
    run_now()
    rel = [delivery(r["id"]) for r in rows]
    bad5 = []
    for r in rel:
        ev_ = H.audit(stack, "portfolio", "CbsDelivery", str(r["id"]))
        n_ack = len([e for e in ev_ if e.get("eventType") == "CBS_DELIVERY_ACKED"])
        n_att = len([e for e in ev_ if e.get("eventType") == "CBS_DELIVERY_ATTEMPTED"])
        if r["status"] != "ACKED" or n_ack != 1 or n_att != 1 or len(outside.received(key=r["idempotencyKey"])) != 1:
            bad5.append(f"{r['feed']}: {r['status']} acked-events {n_ack} attempted-events {n_att} "
                        f"posts {len(outside.received(key=r['idempotencyKey']))}")
    check("5g ...then the HELD rows resume by themselves: each posted once and ACKED, one attempt and one ACKED event",
          not bad5 and len(rel) == 3, "; ".join(bad5))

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
    dead_port = _free_port("127.0.0.1")   # released at once: nothing listens there until a stub is started on it
    modes = {
        "CBS_GARBLED": ("GARBLED", {"maxAttempts": 2}), "CBS_BADSTATUS": ("BADSTATUS", {"maxAttempts": 2}),
        "CBS_NOCOUNTS": ("NOCOUNTS", {}), "CBS_CONNREFUSED": ("ACK", {"maxAttempts": 3}),
        "CBS_NACK": ("NACK", {}), "CBS_PARTIAL": ("PARTIAL", {}), "CBS_DISCREPANT": ("DISCREPANT", {}),
        "CBS_RECV_SYNC": ("RECEIVED", {"maxAttempts": 2}), "CBS_ECHO": ("ECHO", {}),
        "CBS_RETRY": ("FAIL500:2", {"maxAttempts": 3}), "CBS_DOWN": ("FAIL500:99", {"maxAttempts": 2}),
        "CBS_E400": ("E400", {}), "CBS_E302": ("E302", {}), "CBS_SLOW": ("SLOW:3000", {"timeoutMs": 1000}),
        "CBS_EICAR": ("EICAR", {}), "CBS_BIG": ("OVERSIZED", {}),
    }
    stub.set_mode(by_endpoint={code: m for code, (m, _) in modes.items()})
    for code, (_, over) in modes.items():
        base_ = f"http://127.0.0.1:{dead_port}" if code == "CBS_CONNREFUSED" else stub.base
        endpoint(code, payload(base_ + "/cbs/" + code.lower(), "127.0.0.1", feeds=LIM, **over))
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
    n1 = ns(d["nextAttemptAt"]) / 1e9 if d.get("nextAttemptAt") else 0
    check("7f a 500 stays PENDING, the next attempt exactly 5 s after attempt 1 finished (the base backoff)",
          ok and backoff_of(d) == 5.0, f"{backoff_of(d)} {H.canon(d)[:300]}")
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
    for code, label in (("CBS_GARBLED", "a 200 whose body is not JSON"),
                        ("CBS_BADSTATUS", "a 200 whose status is outside ACK / NACK / RECEIVED")):
        ok, d = is_(code, "PENDING", "UNREADABLE_ANSWER")
        ev_id = (d.get("attemptHistory") or [{}])[-1].get("evidenceDocId")
        st_m, meta = H.call(por, "GET", f"/api/documents/{ev_id}/meta", actor=OPS) if ev_id else (0, None)
        check(f"7p {label} is never an acknowledgement: PENDING with UNREADABLE_ANSWER and backoff, the answer kept "
              "as evidence", ok and d.get("nextAttemptAt") and d.get("cbsReference") is None and st_m == 200
              and (meta or {}).get("sha256") == (d.get("attemptHistory") or [{}])[-1].get("responseSha256"),
              H.canon(d)[:400])
    ok, d = is_("CBS_NOCOUNTS", "DISCREPANT", "CBS_ACK_COUNT_MISMATCH")
    check("7q an ACK that states no record counts is DISCREPANT (an unstated number, never taken as all accepted)",
          ok and "unstated" in (d.get("lastReason") or ""), H.canon(d)[:400])
    ok, d = is_("CBS_CONNREFUSED", "PENDING", "CONNECTION_FAILED")
    check("7r a CBS that refuses the connection is PENDING with CONNECTION_FAILED and the base backoff (never REFUSED)",
          ok and backoff_of(d) == 5.0, f"{backoff_of(d)} {H.canon(d)[:300]}")
    revived = CbsStub("127.0.0.1", port=dead_port).start()   # the CBS comes back on the same address
    C.revived = revived

    # backoff: an immediate pass posts nothing due later
    before = len(stub.received(endpoint="CBS_RETRY"))
    run_now()
    check("7l a pass before the backoff is due posts nothing", len(stub.received(endpoint="CBS_RETRY")) == before, "")
    time.sleep(max(0, n1 - time.time()) + 0.8)
    t1 = time.time()
    run_now()
    d = delivery(row["CBS_RETRY"]["id"])
    n2 = ns(d["nextAttemptAt"]) / 1e9 if d.get("nextAttemptAt") else 0
    check("7m the second 500 doubles the backoff: exactly 10 s after attempt 2 finished",
          d["status"] == "PENDING" and d["attempts"] == 2 and backoff_of(d) == 10.0,
          f"{backoff_of(d)} " + H.canon({k: d.get(k) for k in ("status", "attempts", "nextAttemptAt")}))
    for code in ("CBS_GARBLED", "CBS_BADSTATUS"):
        d = delivery(row[code]["id"])
        a_ = d.get("attemptHistory") or []
        check(f"7p {code}: after maxAttempts (2) unreadable answers it is FAILED, both answers kept as evidence",
              d["status"] == "FAILED" and "UNREADABLE_ANSWER" in (d.get("lastReason") or "") and len(a_) == 2
              and all(x.get("evidenceDocId") for x in a_), H.canon(d)[:400])
    d = delivery(row["CBS_CONNREFUSED"]["id"])
    check("7r ...and once the CBS listens again the next attempt is ACKED (attempts CONNECTION_FAILED, ACKED)",
          d["status"] == "ACKED" and [x["outcome"] for x in d.get("attemptHistory") or []] == ["RETRY", "ACKED"]
          and len(C.revived.received(endpoint="CBS_CONNREFUSED")) == 1, H.canon(d)[:400])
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
    # a requeued delivery the CBS refuses again is REFUSED again, attempt 2, and noticed again (section 13)
    e400 = row["CBS_E400"]["id"]
    st, r = p_call("POST", f"/api/cbs/deliveries/{e400}/requeue", {"reason": "CBS says the schema is fixed"}, actor=OPS)
    check("8d2 a REFUSED delivery is requeued while the CBS still answers 400", st == 200 and r["status"] == "PENDING",
          f"{st} {r}")
    run_now()
    d = delivery(e400)
    check("8d2 ...and is REFUSED again on its second attempt (attempt numbers 1, 2; both 400)",
          d["status"] == "REFUSED" and [x["attemptNo"] for x in d.get("attemptHistory") or []] == [1, 2]
          and [x["httpStatus"] for x in d.get("attemptHistory") or []] == [400, 400], H.canon(d)[:400])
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
    d = delivery(row["CBS_E400"]["id"])
    check("8f ...and the requeued 400 is ACKED too, its three attempts kept (400, 400, 200)", d["status"] == "ACKED"
          and [x["httpStatus"] for x in d.get("attemptHistory") or []] == [400, 400, 200], H.canon(d)[:300])
    ev = H.audit(stack, "portfolio", "CbsDelivery", str(qid))
    rq = [e for e in ev if e.get("eventType") == "CBS_DELIVERY_REQUEUED"]
    check("8g CBS_DELIVERY_REQUEUED is HUMAN, by the person", rq and rq[0].get("actorType") == "HUMAN"
          and rq[0].get("actor") == OPS, H.canon([(e.get("eventType"), e.get("actorType")) for e in ev]))
    C.row = row

    # ------------------------------------------------------------------ 9. concurrency
    print("\n== 9. two concurrent run-now passes: the sweep lock serialises them; one row, one post ==")
    endpoint("CBS_CONC", payload(stub.base + "/cbs/conc", "127.0.0.1", feeds=LIM))
    res = []

    def go():
        res.append(run_now())

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    conc = deliveries(endpoint="CBS_CONC")
    outs = sorted(str((b or {}).get("outcome")) for _, b in res)
    serialised = outs == ["RAN", "SKIPPED_LOCK_HELD"] or (
        outs == ["RAN", "RAN"] and any(not ((b or {}).get("result") or {}).get("enqueued")
                                       and ((b or {}).get("result") or {}).get("posted") == 0 for _, b in res))
    check("9a both passes answered and the sweep lock serialised them (one RAN and one SKIPPED_LOCK_HELD, or the "
          "second RAN after the first and enqueued and posted nothing)",
          len(res) == 2 and all(s == 200 for s, _ in res) and serialised, H.canon(res)[:400])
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
    ACKER2 = "apiclient.cbs-acker-two"
    stub.set_mode(by_endpoint={"CBS_ASYNC": "RECEIVED", "CBS_ASYNC2": "RECEIVED"})
    endpoint("CBS_ASYNC", payload(stub.base + "/cbs/async", "127.0.0.1", feeds=FEEDS, ackMode="ASYNC",
                                  ackPrincipal=ACKER, ackTimeoutHours=24))
    # a second ASYNC endpoint with its OWN acknowledging client: the per-endpoint gate is what tells them apart
    endpoint("CBS_ASYNC2", payload(stub.base + "/cbs/async2", "127.0.0.1", feeds=LIM, ackMode="ASYNC",
                                   ackPrincipal=ACKER2, ackTimeoutHours=24))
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
    for who, needle in (("loan.ops", "is not an API client"), ("system.cbs-acker", "is not an API client"),
                        ("apiclient.someone-else", "is not the acknowledging client of any ASYNC CBS endpoint")):
        st, r = ack(ack_env("ACK-L1", lim_row), actor=who)
        check(f"12c an acknowledgement from {who} (not the endpoint's ackPrincipal) is 403 ({needle})",
              st == 403 and needle in str(r), f"{st} {r}")
        st_l, kept = H.call(por, "GET", f"/api/documents?subjectType=CbsAcknowledgement&subjectRef={who}", actor=OPS)
        check(f"12c ...and nothing of {who}'s acknowledgement was kept in the DMS", st_l == 200 and kept == [],
              f"{st_l} {str(kept)[:200]}")
    a2 = (deliveries(endpoint="CBS_ASYNC2") or [None])[0]
    check("12c2 the second ASYNC endpoint's row is AWAITING_ACK", a2 is not None and a2["status"] == "AWAITING_ACK",
          H.canon(a2))
    snap2 = H.canon(delivery(a2["id"])) if a2 else None
    st, r = ack(ack_env("ACK-X1", lim_row), actor=ACKER2)
    check("12c2 the client of ANOTHER ASYNC endpoint naming this one is 403 at the named endpoint's own gate",
          st == 403 and "of an ASYNC CBS endpoint 'CBS_ASYNC'" in str(r), f"{st} {str(r)[:200]}")
    st, r = ack(ack_env("ACK-X2", lim_row, endpointCode="CBS_ASYNC2"), actor=ACKER2)
    check("12c2 ...and naming its own endpoint with this endpoint's delivery id is 404 CBS_ACK_UNKNOWN_DELIVERY",
          st == 404 and "CBS_ACK_UNKNOWN_DELIVERY" in str(r), f"{st} {str(r)[:200]}")
    check("12c2 ...both deliveries unchanged (CBS_ASYNC's still AWAITING_ACK)",
          H.canon(delivery(lim_row["id"])) == snap and a2 is not None and H.canon(delivery(a2["id"])) == snap2, "")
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
    ah = d.get("attemptHistory") or []
    sent = json.dumps(ack_env("ACK-L1", lim_row)).encode()
    ev_doc = ah[-1].get("evidenceDocId") if ah else None
    st_m, meta = H.call(por, "GET", f"/api/documents/{ev_doc}/meta", actor=OPS) if ev_doc else (0, None)
    check("12i ...and is the delivery's next attempt row: attempt 2 after the RECEIVED post, no HTTP status, ACKED, "
          "the sha256 of the bytes received, its evidence document listed on the delivery",
          [x["attemptNo"] for x in ah] == [1, 2] and ah[0]["outcome"] == "AWAITING_ACK"
          and ah[1]["httpStatus"] is None and ah[1]["outcome"] == "ACKED"
          and ah[1]["responseSha256"] == sha(sent) and ev_doc in (d.get("evidenceDocumentIds") or [])
          and "ACKNOWLEDGEMENT" in (ah[1].get("reason") or "") and st_m == 200
          and (meta or {}).get("sha256") == sha(sent), H.canon(ah)[:500])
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
    lh = (d.get("attemptHistory") or [{}])[-1]
    check("12l ...the NACK that decided it is the delivery's last attempt row, with its evidence",
          lh.get("outcome") == "NACKED" and lh.get("evidenceDocId") in (d.get("evidenceDocumentIds") or []), H.canon(lh))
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

    # the race: the CBS's ACK overtakes the mark of its own RECEIVED answer (the post is still under way)
    stub.set_mode(by_endpoint={"CBS_RACE": "SLOWRECV:4000", "CBS_RACE2": "SLOW:2500"})
    endpoint("CBS_RACE", payload(stub.base + "/cbs/race", "127.0.0.1", feeds=LIM, ackMode="ASYNC",
                                 ackPrincipal=ACKER, ackTimeoutHours=24, timeoutMs=10000))
    res_r = []
    th = threading.Thread(target=lambda: res_r.append(run_now()))
    th.start()
    t_end = time.time() + 60
    while time.time() < t_end and not stub.received(endpoint="CBS_RACE"):
        time.sleep(0.1)
    race = (deliveries(endpoint="CBS_RACE") or [None])[0]
    if race is None:
        th.join(timeout=120)
        raise Abort("CBS_RACE was never enqueued")
    dr = delivery(race["id"])
    check("12o while its post is under way the row is PENDING and the attempt is recorded IN_FLIGHT (written at the "
          "claim, before any byte was sent)", dr["status"] == "PENDING"
          and [x["outcome"] for x in dr.get("attemptHistory") or []] == ["IN_FLIGHT"], H.canon(dr)[:400])
    st, r = ack(ack_env("ACK-R1", race, endpointCode="CBS_RACE"))
    mid = delivery(race["id"])
    post_alive = th.is_alive()
    check("12o an ACK arriving before the RECEIVED answer is marked is applied at once (ACKED), the post still "
          "waiting for its answer", st == 200 and r.get("accepted") and mid["status"] == "ACKED" and post_alive,
          f"{st} {str(r)[:200]} {mid['status']} post alive {post_alive}")
    th.join(timeout=120)
    dr = delivery(race["id"])
    ah = dr.get("attemptHistory") or []
    check("12p the mark that follows leaves the status the ACK set: ACKED with the ACK's reference; the post's own row "
          "records its RECEIVED answer as not changing it; the ACK is attempt 2",
          dr["status"] == "ACKED" and dr.get("cbsReference") == "CBS-ASYNC-" + str(race["id"])
          and [x["attemptNo"] for x in ah] == [1, 2] and ah[0]["httpStatus"] == 200
          and ah[0]["outcome"] == "AWAITING_ACK" and "already decided" in (ah[0].get("reason") or "")
          and ah[1]["outcome"] == "ACKED" and ah[1]["httpStatus"] is None and dr.get("ackOverdueAt") is None,
          H.canon(dr)[:600])
    evr = H.audit(stack, "portfolio", "CbsDelivery", str(race["id"]))
    att = [e for e in evr if e.get("eventType") == "CBS_DELIVERY_ATTEMPTED"]
    check("12p ...its CBS_DELIVERY_ATTEMPTED says statusUnchanged, and no CBS_DELIVERY_AWAITING_ACK was recorded",
          len(att) == 1 and "statusUnchanged" in json.dumps(att[0])
          and not [e for e in evr if e.get("eventType") == "CBS_DELIVERY_AWAITING_ACK"],
          H.canon([(e.get("eventType"), e.get("summary")) for e in evr])[:500])

    # an ACK after a post that timed out HERE but reached the CBS
    endpoint("CBS_RACE2", payload(stub.base + "/cbs/race2", "127.0.0.1", feeds=LIM, ackMode="ASYNC",
                                  ackPrincipal=ACKER, ackTimeoutHours=24, timeoutMs=1000))
    run_now()
    r2row = (deliveries(endpoint="CBS_RACE2") or [None])[0]
    if r2row is None:
        raise Abort("CBS_RACE2 was never enqueued")
    d2 = delivery(r2row["id"])
    check("12q a post that timed out here is PENDING (TIMEOUT) with backoff", d2["status"] == "PENDING"
          and "TIMEOUT" in (d2.get("lastReason") or ""), H.canon(d2)[:300])
    st, r = ack(ack_env("ACK-R2", r2row, endpointCode="CBS_RACE2"))
    d2 = delivery(r2row["id"])
    check("12q ...the CBS's ACK of the batch it did receive is applied (ACKED), never refused CBS_ACK_NOT_AWAITING",
          st == 200 and d2["status"] == "ACKED", f"{st} {str(r)[:200]} {d2['status']}")
    # due now, past the TIMEOUT's 5 s backoff: a row the ACK had failed to close would be posted by this pass
    plant_delivery(r2row["id"], next_attempt_at="created_at")
    run_now()
    check("12q ...and nothing is posted again (one post), though the row is due",
          len(stub.received(endpoint="CBS_RACE2")) == 1 and delivery(r2row["id"])["status"] == "ACKED",
          str(len(stub.received(endpoint="CBS_RACE2"))))

    # past ackTimeoutHours: ackOverdue, and a person may requeue it (same bytes, same key)
    st, r = p_call("POST", f"/api/cbs/deliveries/{a2['id']}/requeue", {"reason": "no acknowledgement yet"}, actor=OPS)
    check("12r an AWAITING_ACK delivery inside its acknowledgement deadline is not requeueable (409)",
          st == 409 and "CBS_DELIVERY_NOT_REQUEUEABLE" in str(r) and "not yet past its acknowledgement deadline" in str(r),
          f"{st} {str(r)[:200]}")
    first_deadline = delivery(a2["id"]).get("ackOverdueAt")
    plant_delivery(a2["id"], ack_overdue_at="created_at")
    d = delivery(a2["id"])
    st, cov = p_call("GET", "/api/cbs/coverage")
    ln = next((l for l in (cov or {}).get("lines") or [] if l.get("endpoint") == "CBS_ASYNC2"), {})
    check("12r past its deadline the row reads ackOverdue true, on the delivery and on its coverage line",
          d["status"] == "AWAITING_ACK" and d.get("ackOverdue") is True and ln.get("ackOverdue") is True
          and ln.get("deliveryId") == a2["id"], H.canon({"d": d.get("ackOverdue"), "line": ln}))
    st, r = p_call("POST", f"/api/cbs/deliveries/{a2['id']}/requeue", {"reason": "x"}, actor=None)
    check("12r ...requeueing it needs X-Actor (400)", st == 400, f"{st}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{a2['id']}/requeue", {"reason": "x"}, actor="system.cbs-ops")
    check("12r ...and a person: a SERVICE principal is 403", st == 403, f"{st} {str(r)[:200]}")
    st, r = p_call("POST", f"/api/cbs/deliveries/{a2['id']}/requeue",
                   {"reason": "no acknowledgement by the deadline; re-sending"}, actor=OPS)
    check("12r ...a person holding cbs-delivery-operate requeues it: PENDING, attempts 0, the deadline cleared",
          st == 200 and r["status"] == "PENDING" and r["attempts"] == 0 and r.get("ackOverdueAt") is None
          and r["requeuedBy"] == OPS, f"{st} {str(r)[:300]}")
    rq = [e for e in H.audit(stack, "portfolio", "CbsDelivery", str(a2["id"]))
          if e.get("eventType") == "CBS_DELIVERY_REQUEUED"]
    check("12r ...audited HUMAN, naming the AWAITING_ACK it came from and the deadline it missed",
          len(rq) == 1 and rq[0].get("actorType") == "HUMAN" and "AWAITING_ACK" in json.dumps(rq[0])
          and "ackOverdueAt" in json.dumps(rq[0]), H.canon(rq)[:400])
    run_now()
    d = delivery(a2["id"])
    posts = stub.received(endpoint="CBS_ASYNC2")
    check("12r ...then posted again with the same key and bytes, AWAITING_ACK with a fresh deadline, not overdue",
          d["status"] == "AWAITING_ACK" and d.get("ackOverdue") is False and d.get("ackOverdueAt")
          and first_deadline and ns(d["ackOverdueAt"]) > ns(first_deadline) and len(posts) == 2
          and len({p_["sha256"] for p_ in posts}) == 1
          and {p_["headers"].get("idempotency-key") for p_ in posts} == {a2["idempotencyKey"]},
          H.canon({k: d.get(k) for k in ("status", "ackOverdue", "ackOverdueAt")}) + f" posts {len(posts)}")
    C.async_rows = list(arows.values())

    # ------------------------------------------------------------------ 14. the record, re-read on every claim
    print("\n== 14. the governed record is re-read on every claim (cut-off, one global line, schema) ==")
    cdb = os.path.join(stack.data_dir, "config.db")
    codes14 = ("CBS_CUTOFF", "CBS_TWIN", "CBS_BROKEN")
    stub.set_mode(by_endpoint={c: "FAIL500:99" for c in codes14})
    rec14 = {c: endpoint(c, payload(stub.base + "/cbs/" + c.lower(), "127.0.0.1", feeds=LIM)) for c in codes14}
    run_now()
    r14 = {c: (deliveries(endpoint=c) or [None])[0] for c in codes14}
    check("14 each endpoint's row was posted once and is PENDING (a 500) with backoff",
          all(r and r["status"] == "PENDING" and len(stub.received(endpoint=c)) == 1 for c, r in r14.items()),
          H.canon({c: (r or {}).get("status") for c, r in r14.items()}))
    if not all(r14.values()):
        raise Abort("section 14 rows")
    due = max(ns(delivery(r["id"])["nextAttemptAt"]) for r in r14.values()) / 1e9
    # the cut-off moved later by maker-checker; a second ACTIVE line of CBS_TWIN (as the generic master accepted one
    # before the gate refused a jurisdiction) planted in config's database; CBS_BROKEN's stored payload broken
    endpoint("CBS_CUTOFF", payload(stub.base + "/cbs/cbs_cutoff", "127.0.0.1", feeds=LIM, deliverFromAsOf=TOMORROW))
    con = sqlite3.connect(cdb, timeout=30)
    try:
        cur = con.execute(
            "insert into master_records (checker, checker_at, comment, created_at, jurisdiction, maker, maker_at, "
            "master_type, payload, record_key, status, updated_at, version) select checker, checker_at, comment, "
            "created_at, 'IN-RBI', maker, maker_at, master_type, payload, record_key, status, updated_at, version "
            "from master_records where id = ?", (rec14["CBS_TWIN"]["id"],))
        twin_copy = cur.lastrowid
        con.commit()
    finally:
        con.close()
    broken_ok = rec14["CBS_BROKEN"]["payload"]
    C.plant_master(rec14["CBS_BROKEN"]["id"], payload_={k: v for k, v in broken_ok.items() if k != "owner"})
    time.sleep(max(0, due - time.time()) + 0.8)
    run_now()
    d14 = {c: delivery(r["id"]) for c, r in r14.items()}
    st, cov = p_call("GET", "/api/cbs/coverage")
    by14 = {}
    for l in (cov or {}).get("lines") or []:
        by14.setdefault(l.get("endpoint"), []).append(l)
    ev_c = H.audit(stack, "portfolio", "CbsDelivery", str(r14["CBS_CUTOFF"]["id"]))
    check("14a a cut-off moved later over a queued row HOLDS it: HELD BEFORE_DELIVER_FROM, nothing posted, audited",
          d14["CBS_CUTOFF"]["status"] == "HELD"
          and (d14["CBS_CUTOFF"].get("lastReason") or "").startswith("BEFORE_DELIVER_FROM")
          and len(stub.received(endpoint="CBS_CUTOFF")) == 1
          and any(e.get("eventType") == "CBS_EGRESS_REFUSED" and "BEFORE_DELIVER_FROM" in json.dumps(e) for e in ev_c),
          H.canon(d14["CBS_CUTOFF"])[:300])
    lc = (by14.get("CBS_CUTOFF") or [{}])[0]
    check("14a ...and coverage reads it BEFORE_DELIVER_FROM, naming the held delivery (not PENDING / HELD)",
          lc.get("state") == "BEFORE_DELIVER_FROM" and lc.get("deliveryId") == r14["CBS_CUTOFF"]["id"], H.canon(lc))
    check("14b two ACTIVE lines of one code hold its row: HELD RECORD_AMBIGUOUS naming both lines, nothing posted",
          d14["CBS_TWIN"]["status"] == "HELD" and "RECORD_AMBIGUOUS" in (d14["CBS_TWIN"].get("lastReason") or "")
          and "2 ACTIVE CBS_ENDPOINT records share the code 'CBS_TWIN'" in d14["CBS_TWIN"]["lastReason"]
          and len(stub.received(endpoint="CBS_TWIN")) == 1, H.canon(d14["CBS_TWIN"])[:300])
    lt = by14.get("CBS_TWIN") or []
    check("14b ...and coverage reads the code ENDPOINT_INVALID with the same reason (one line, neither picked)",
          len(lt) == 1 and lt[0].get("state") == "ENDPOINT_INVALID" and "RECORD_AMBIGUOUS" in (lt[0].get("reason") or ""),
          H.canon(lt))
    check("14c an ACTIVE record whose stored payload fails the schema holds its row: HELD RECORD_INVALID naming the "
          "rule, nothing posted", d14["CBS_BROKEN"]["status"] == "HELD"
          and "RECORD_INVALID" in (d14["CBS_BROKEN"].get("lastReason") or "")
          and "owner" in d14["CBS_BROKEN"]["lastReason"] and len(stub.received(endpoint="CBS_BROKEN")) == 1,
          H.canon(d14["CBS_BROKEN"])[:300])
    lb = (by14.get("CBS_BROKEN") or [{}])[0]
    check("14c ...and coverage reads it ENDPOINT_INVALID (the record fails its schema)",
          lb.get("state") == "ENDPOINT_INVALID" and "fails its schema" in (lb.get("reason") or ""), H.canon(lb))
    # one line only, but on a jurisdiction: still not the global record
    con = sqlite3.connect(cdb, timeout=30)
    try:
        con.execute("delete from master_records where id = ?", (twin_copy,))
        con.commit()
    finally:
        con.close()
    C.plant_master(rec14["CBS_TWIN"]["id"], jurisdiction="IN-RBI")
    run_now()
    dt = delivery(r14["CBS_TWIN"]["id"])
    check("14b2 a single ACTIVE line on a jurisdiction holds it too (RECORD_AMBIGUOUS: on jurisdiction IN-RBI)",
          dt["status"] == "HELD" and "is on jurisdiction IN-RBI" in (dt.get("lastReason") or "")
          and len(stub.received(endpoint="CBS_TWIN")) == 1, H.canon(dt)[:300])
    # resolved: the cut-off moved back (maker-checker), the line global again, the payload restored
    endpoint("CBS_CUTOFF", payload(stub.base + "/cbs/cbs_cutoff", "127.0.0.1", feeds=LIM, deliverFromAsOf=TODAY))
    C.plant_master(rec14["CBS_TWIN"]["id"], jurisdiction=None)
    C.plant_master(rec14["CBS_BROKEN"]["id"], payload_=broken_ok)
    stub.set_mode(by_endpoint={c: "ACK" for c in codes14})
    run_now()
    bad14 = []
    for c, r in r14.items():
        d_ = delivery(r["id"])
        posts = stub.received(endpoint=c)
        if (d_["status"] != "ACKED" or len(posts) != 2 or len({p_["sha256"] for p_ in posts}) != 1
                or {p_["headers"].get("idempotency-key") for p_ in posts} != {r["idempotencyKey"]}):
            bad14.append(f"{c}: {d_['status']} posts {len(posts)} {d_.get('lastReason')}")
    check("14d once resolved each held row resumes by itself: posted again (same key, same bytes) and ACKED",
          not bad14, "; ".join(bad14))

    # ------------------------------------------------------------------ 15. outages and a crash
    print("\n== 15. never a silent drop: config-service down mid-pass, portfolio killed during a post ==")
    stub.set_mode(by_endpoint={"CBS_OUTAGE": "FAIL500:1"})
    endpoint("CBS_OUTAGE", payload(stub.base + "/cbs/outage", "127.0.0.1", feeds=LIM))
    run_now()
    og = (deliveries(endpoint="CBS_OUTAGE") or [None])[0]
    if og is None:
        raise Abort("CBS_OUTAGE was never enqueued")
    plant_delivery(og["id"], next_attempt_at="created_at")     # due now: an outage-free pass would post it
    rows_before = H.canon(deliveries())
    cfg_proc = [p for s, p in stack.procs if s == "config"][0]
    cfg_proc.terminate()
    cfg_proc.wait(timeout=30)
    stack.procs = [(s, p) for s, p in stack.procs if s != "config"]
    try:
        st, rn = run_now()
        ev_reg = H.audit(stack, "portfolio", "CbsDelivery", "registry")
        check("15a with config-service down a pass RAN with registryRead false and sends nothing",
              st == 200 and rn.get("outcome") == "RAN" and (rn.get("result") or {}).get("registryRead") is False
              and len(stub.received(endpoint="CBS_OUTAGE")) == 1, f"{st} {str(rn)[:300]}")
        check("15a ...CBS_REGISTRY_UNAVAILABLE is on the trail (SYSTEM) and no delivery row changed",
              any(e.get("eventType") == "CBS_REGISTRY_UNAVAILABLE" and e.get("actorType") == "SYSTEM" for e in ev_reg)
              and H.canon(deliveries()) == rows_before, H.canon([e.get("eventType") for e in ev_reg]))
        st, r = p_call("GET", "/api/cbs/coverage")
        check("15a ...and coverage is 502 CBS_REGISTRY_UNAVAILABLE (never NOT_CONFIGURED)",
              st == 502 and "CBS_REGISTRY_UNAVAILABLE" in str(r), f"{st} {str(r)[:200]}")
    finally:
        stack._spawn("config")
        if not H.wait_health(stack.ports["config"]):
            raise Abort("config-service did not come back")
    run_now()
    d = delivery(og["id"])
    check("15b once config-service is back the next pass delivers it (ACKED on its second post)",
          d["status"] == "ACKED" and len(stub.received(endpoint="CBS_OUTAGE")) == 2, H.canon(d)[:300])

    # a crash between the send and the record: portfolio killed while its post waits for the CBS's answer
    stub.set_mode(by_endpoint={"CBS_CRASH": "SLOW:8000"})
    endpoint("CBS_CRASH", payload(stub.base + "/cbs/crash", "127.0.0.1", feeds=LIM, timeoutMs=30000))
    thc = threading.Thread(target=run_now)
    thc.start()
    t_end = time.time() + 60
    while time.time() < t_end and not stub.received(endpoint="CBS_CRASH"):
        time.sleep(0.1)
    por_proc = [p for s, p in stack.procs if s == "portfolio"][0]
    por_proc.kill()
    por_proc.wait(timeout=30)
    stack.procs = [(s, p) for s, p in stack.procs if s != "portfolio"]
    thc.join(timeout=60)
    stack._spawn("portfolio")
    if not H.wait_health(stack.ports["portfolio"]):
        raise Abort("portfolio-service did not come back")
    cr = (deliveries(endpoint="CBS_CRASH") or [None])[0]
    if cr is None:
        raise Abort("CBS_CRASH was never enqueued")
    d = delivery(cr["id"])
    check("15c the killed post is on record: PENDING under its lease, attempt 1 IN_FLIGHT (sent, its answer never "
          "recorded)", d["status"] == "PENDING" and d["attempts"] == 1
          and [x["outcome"] for x in d.get("attemptHistory") or []] == ["IN_FLIGHT"]
          and d.get("nextAttemptAt") and ns(d["nextAttemptAt"]) / 1e9 > time.time(), H.canon(d)[:400])
    stub.set_mode(by_endpoint={"CBS_CRASH": "ACK"})
    run_now()
    check("15d inside the lease a pass posts nothing again", len(stub.received(endpoint="CBS_CRASH")) == 1
          and [x["outcome"] for x in delivery(cr["id"]).get("attemptHistory") or []] == ["IN_FLIGHT"], "")
    plant_delivery(cr["id"], next_attempt_at="created_at")     # the lease (timeoutMs + 60 s) expires, without waiting
    run_now()
    d = delivery(cr["id"])
    ah = d.get("attemptHistory") or []
    posts = stub.received(endpoint="CBS_CRASH")
    check("15e after the lease the next claim records attempt 1 OUTCOME_UNKNOWN, then posts attempt 2 with the same "
          "key and bytes: ACKED, the counter and the history agree",
          d["status"] == "ACKED" and d["attempts"] == 2
          and [(x["attemptNo"], x["outcome"]) for x in ah] == [(1, "OUTCOME_UNKNOWN"), (2, "ACKED")]
          and len(posts) == 2 and len({p_["sha256"] for p_ in posts}) == 1
          and {p_["headers"].get("idempotency-key") for p_ in posts} == {cr["idempotencyKey"]}, H.canon(ah)[:500])
    evc = H.audit(stack, "portfolio", "CbsDelivery", str(cr["id"]))
    check("15e ...the lost attempt is audited (CBS_DELIVERY_ATTEMPTED, OUTCOME_UNKNOWN, SYSTEM)",
          any(e.get("eventType") == "CBS_DELIVERY_ATTEMPTED" and "OUTCOME_UNKNOWN" in json.dumps(e)
              and e.get("actorType") == "SYSTEM" for e in evc), "")

    # ------------------------------------------------------------------ 16. a second instance, a late answer, a lost mark
    print("\n== 16. a second portfolio instance on the same database: an answer after the lease, an acknowledged post "
          "whose mark is lost, a mark that fails ==")
    C.late_rows = []
    p2 = {}

    def start_p2():
        port = H.free_port()
        env = stack._env("portfolio")
        env["SERVER_PORT"] = str(port)
        jar = os.path.join(H.ROOT, H.SERVICE_JARS["portfolio"], "target", H.SERVICE_JARS["portfolio"] + ".jar")
        logf = open(os.path.join(stack.log_dir, "portfolio-second.log"), "w")
        proc = H.subprocess.Popen(["java", "-Xmx384m", "-XX:TieredStopAtLevel=1", "-jar", jar], env=env,
                                  stdout=logf, stderr=H.subprocess.STDOUT, cwd=H.ROOT)
        stack.procs.append(("portfolio-second", proc))   # stopped with the stack on any abort
        p2.update(port=port, proc=proc, url=f"http://127.0.0.1:{port}")
        if not H.wait_health(port):
            raise Abort("the second portfolio instance did not come up")

    def stop_p2():
        proc = p2.get("proc")
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)
        stack.procs = [(s, p) for s, p in stack.procs if s != "portfolio-second"]

    def run_now_p2():
        return H.call(p2["url"], "POST", "/api/sweeps/cbs-delivery-sweep/run-now", actor=OPS, timeout=300)

    def wait_posted(code, secs=60):
        t_end = time.time() + secs
        while time.time() < t_end and not stub.received(endpoint=code):
            time.sleep(0.1)
        return bool(stub.received(endpoint=code))

    def one_row(code):
        r_ = (deliveries(endpoint=code) or [None])[0]
        if r_ is None:
            raise Abort(f"{code} was never enqueued")
        C.late_rows.append(r_)
        return r_

    def meta(doc_id):
        st_m, m_ = H.call(por, "GET", f"/api/documents/{doc_id}/meta", actor=OPS) if doc_id else (0, None)
        return m_ if st_m == 200 else {}

    start_p2()
    H.call(p2["url"], "GET", "/api/cbs/coverage", actor=OPS)     # warmed, so its claims fall inside the slow posts
    stub.set_mode(by_endpoint={"CBS_LATE_F": "SLOW:12000", "CBS_LATE_H": "SLOW:12000"})

    # 16a: the last allowed attempt's lease runs out while its post waits; instance 2 records it OUTCOME_UNKNOWN and
    # FAILS the row; the CBS's ACK then arrives on instance 1
    endpoint("CBS_LATE_F", payload(stub.base + "/cbs/late-f", "127.0.0.1", feeds=LIM, maxAttempts=1, timeoutMs=20000))
    th = threading.Thread(target=run_now)
    th.start()
    if not wait_posted("CBS_LATE_F"):
        th.join(timeout=120)
        raise Abort("CBS_LATE_F was never posted")
    lf = one_row("CBS_LATE_F")
    plant_delivery(lf["id"], next_attempt_at="created_at")     # its lease expires while the post still waits
    st, rn2 = run_now_p2()
    mid = delivery(lf["id"])
    alive = th.is_alive()
    check("16a while instance 1's post waits for its answer, instance 2's claim after the (planted) lease expiry records "
          "attempt 1 OUTCOME_UNKNOWN and, it being the last allowed (maxAttempts 1), FAILS the row; nothing posted again",
          st == 200 and (rn2 or {}).get("outcome") == "RAN" and mid["status"] == "FAILED" and mid["attempts"] == 1
          and outcomes(mid) == [(1, "OUTCOME_UNKNOWN")] and alive and len(stub.received(endpoint="CBS_LATE_F")) == 1,
          f"{st} {str(rn2)[:200]} {mid['status']} {outcomes(mid)} post alive {alive}")
    th.join(timeout=120)
    d = delivery(lf["id"])
    a1 = (d.get("attemptHistory") or [{}])[0]
    check("16a ...the ACK that arrives after that never overwrites the OUTCOME_UNKNOWN: one attempt, still "
          "OUTCOME_UNKNOWN, its reason LATE_ANSWER ACKED, the answer's HTTP status, sha256 and evidence kept on the row; "
          "the delivery still FAILED with the reason it had",
          d["status"] == "FAILED" and d["attempts"] == 1 and outcomes(d) == [(1, "OUTCOME_UNKNOWN")]
          and (a1.get("reason") or "").startswith("LATE_ANSWER ACKED:") and a1.get("httpStatus") == 200
          and a1.get("responseSha256") and a1.get("evidenceDocId") in (d.get("evidenceDocumentIds") or [])
          and d.get("lastReason") == mid.get("lastReason"), H.canon(d)[:700])
    m1 = meta(a1.get("evidenceDocId"))
    check("16a ...and named on the delivery view: lateAnswers [attempt 1, ACKED, decisive] with the evidence document, "
          "which holds the bytes the row names (cbs-answer-<id>-1.json)",
          d.get("lateAnswers") == [{"attemptNo": 1, "answer": "ACKED", "decisive": True, "httpStatus": 200,
                                    "responseSha256": a1.get("responseSha256"),
                                    "evidenceDocId": a1.get("evidenceDocId")}]
          and m1.get("sha256") == a1.get("responseSha256") and m1.get("filename") == f"cbs-answer-{lf['id']}-1.json",
          H.canon({"late": d.get("lateAnswers"), "meta": {k: m1.get(k) for k in ("filename", "sha256")}}))
    evf = H.audit(stack, "portfolio", "CbsDelivery", str(lf["id"]))
    lae = [e for e in evf if e.get("eventType") == "CBS_DELIVERY_LATE_ANSWER"]
    det = (lae[0].get("detail") or {}) if lae else {}
    check("16a ...and audited once (SYSTEM): CBS_DELIVERY_LATE_ANSWER, answer ACKED, the delivery left FAILED, naming "
          "a person's requeue as the remedy",
          len(lae) == 1 and lae[0].get("actorType") == "SYSTEM" and det.get("answer") == "ACKED"
          and det.get("status") == "FAILED" and det.get("statusUnchanged") is True
          and det.get("evidenceDocumentId") == a1.get("evidenceDocId") and "requeue" in (lae[0].get("summary") or ""),
          H.canon(lae)[:500])
    stub.set_mode(by_endpoint={"CBS_LATE_F": "ACK"})
    st, r = p_call("POST", f"/api/cbs/deliveries/{lf['id']}/requeue",
                   {"reason": "the CBS answered ACK after the attempt was recorded unknown; re-sending the same key"})
    run_now()
    d = delivery(lf["id"])
    posts = stub.received(endpoint="CBS_LATE_F")
    check("16a ...the remedy is a person's requeue: posted again with the same key and bytes and ACKED, the late answer "
          "still on attempt 1",
          st == 200 and d["status"] == "ACKED" and outcomes(d) == [(1, "OUTCOME_UNKNOWN"), (2, "ACKED")]
          and len(posts) == 2 and len({p_["sha256"] for p_ in posts}) == 1
          and {p_["headers"].get("idempotency-key") for p_ in posts} == {lf["idempotencyKey"]}
          and [x["attemptNo"] for x in d.get("lateAnswers") or []] == [1], H.canon(d)[:500])

    # 16b: the same, but instance 2's claim HOLDS the row at its last allowed attempt (the record disabled meanwhile);
    # once released, the late ACK on the row must not let a post beyond maxAttempts through
    rec_h = endpoint("CBS_LATE_H", payload(stub.base + "/cbs/late-h", "127.0.0.1", feeds=LIM, maxAttempts=1,
                                           timeoutMs=20000))
    th = threading.Thread(target=run_now)
    th.start()
    if not wait_posted("CBS_LATE_H"):
        th.join(timeout=120)
        raise Abort("CBS_LATE_H was never posted")
    lh = one_row("CBS_LATE_H")
    plant_delivery(lh["id"], next_attempt_at="created_at")
    C.plant_master(rec_h["id"], payload_={**rec_h["payload"], "enabled": False})
    st, rn2 = run_now_p2()
    mid = delivery(lh["id"])
    alive = th.is_alive()
    check("16b instance 2's claim after the lease, the record disabled meanwhile, records attempt 1 OUTCOME_UNKNOWN and "
          "HOLDS the row at its last allowed attempt",
          st == 200 and mid["status"] == "HELD" and "ENDPOINT_DISABLED" in (mid.get("lastReason") or "")
          and mid["attempts"] == 1 and outcomes(mid) == [(1, "OUTCOME_UNKNOWN")] and alive,
          f"{st} {mid['status']} {mid.get('lastReason')} {outcomes(mid)} post alive {alive}")
    th.join(timeout=120)
    stub.set_mode(by_endpoint={"CBS_LATE_H": "ACK"})
    d = delivery(lh["id"])
    a1 = (d.get("attemptHistory") or [{}])[0]
    check("16b ...the late ACK is kept on the row (still OUTCOME_UNKNOWN, LATE_ANSWER ACKED, named in lateAnswers); the "
          "row still HELD",
          d["status"] == "HELD" and outcomes(d) == [(1, "OUTCOME_UNKNOWN")]
          and (a1.get("reason") or "").startswith("LATE_ANSWER ACKED:")
          and [(x["attemptNo"], x["answer"]) for x in d.get("lateAnswers") or []] == [(1, "ACKED")], H.canon(d)[:600])
    C.plant_master(rec_h["id"], payload_=rec_h["payload"])
    run_now()
    d = delivery(lh["id"])
    posts = stub.received(endpoint="CBS_LATE_H")
    check("16b ...released, the next claim posts nothing beyond maxAttempts: FAILED after its 1 attempt, naming the late "
          "answer it did not apply; one post in all",
          d["status"] == "FAILED" and d["attempts"] == 1 and len(posts) == 1 and outcomes(d) == [(1, "OUTCOME_UNKNOWN")]
          and "its late answer, ACKED, is kept on the attempt row and was not applied" in (d.get("lastReason") or ""),
          f"{d['status']} posts {len(posts)} {outcomes(d)} {d.get('lastReason')}")

    # 16c: an acknowledgement decides a post still under way on instance 2, which is then killed before its mark
    stub.set_mode(by_endpoint={"CBS_LATE_A": "SLOWRECV:15000"})
    endpoint("CBS_LATE_A", payload(stub.base + "/cbs/late-a", "127.0.0.1", feeds=LIM, ackMode="ASYNC",
                                   ackPrincipal=ACKER, ackTimeoutHours=24, timeoutMs=30000))
    res2 = []
    th = threading.Thread(target=lambda: res2.append(run_now_p2()))
    th.start()
    if not wait_posted("CBS_LATE_A"):
        th.join(timeout=120)
        raise Abort("CBS_LATE_A was never posted")
    la = one_row("CBS_LATE_A")
    st, r = ack(ack_env("ACK-LATE-A", la, endpointCode="CBS_LATE_A"))
    stop_p2()                                                   # killed: its post's mark never comes
    th.join(timeout=60)
    d = delivery(la["id"])
    check("16c an ACK decides the row while instance 2's post is under way; instance 2 is killed before its mark: "
          "ACKED, attempt 1 IN_FLIGHT, the ACK attempt 2",
          st == 200 and d["status"] == "ACKED" and outcomes(d) == [(1, "IN_FLIGHT"), (2, "ACKED")],
          f"{st} {str(r)[:200]} {d['status']} {outcomes(d)}")
    snap_a = {k: v for k, v in d.items() if k != "attemptHistory"}
    st, rn = run_now()
    d = delivery(la["id"])
    check("16c ...inside the longest lease a pass leaves the IN_FLIGHT row alone (its mark could still come)",
          outcomes(d) == [(1, "IN_FLIGHT"), (2, "ACKED")] and "inFlightClosed" not in ((rn or {}).get("result") or {}),
          f"{outcomes(d)} {str(rn)[:300]}")
    plant_attempt(la["id"], 1, started_at="started_at - 86400000")     # the longest lease has passed, without waiting
    st, rn = run_now()
    d = delivery(la["id"])
    a1 = (d.get("attemptHistory") or [{}])[0]
    check("16c ...after it a pass records the lost post OUTCOME_UNKNOWN and leaves the delivery exactly as the ACK set it",
          outcomes(d) == [(1, "OUTCOME_UNKNOWN"), (2, "ACKED")] and a1.get("finishedAt")
          and "the delivery was decided meanwhile (ACKED)" in (a1.get("reason") or "")
          and ((rn or {}).get("result") or {}).get("inFlightClosed") == [la["id"]]
          and {k: v for k, v in d.items() if k != "attemptHistory"} == snap_a,
          H.canon({"rn": (rn or {}).get("result"), "d": d})[:700])
    eva = [e for e in H.audit(stack, "portfolio", "CbsDelivery", str(la["id"]))
           if e.get("eventType") == "CBS_DELIVERY_ATTEMPTED" and (e.get("detail") or {}).get("attemptNo") == 1]
    check("16c ...audited once (SYSTEM, OUTCOME_UNKNOWN, status ACKED, statusUnchanged); a further pass changes nothing",
          len(eva) == 1 and eva[0].get("actorType") == "SYSTEM" and eva[0]["detail"].get("outcome") == "OUTCOME_UNKNOWN"
          and eva[0]["detail"].get("status") == "ACKED" and eva[0]["detail"].get("statusUnchanged") is True
          and ((run_now()[1] or {}).get("result") or {}).get("inFlightClosed") is None
          and outcomes(delivery(la["id"])) == outcomes(d),
          H.canon(eva)[:400])

    # 16d: the mark itself fails after the answer was stored (a fault planted in portfolio's database for this endpoint)
    stub.set_mode(by_endpoint={"CBS_MARKFAIL": "ACK"})
    con = sqlite3.connect(db, timeout=30)
    try:
        con.execute("create trigger e2e_cbs_markfail before update on cbs_delivery_attempts when old.outcome = "
                    "'IN_FLIGHT' and new.outcome <> 'IN_FLIGHT' and new.delivery_id in (select id from cbs_deliveries "
                    "where endpoint_code = 'CBS_MARKFAIL') begin select raise(abort, 'e2e: a planted mark failure'); end")
        con.commit()
    finally:
        con.close()
    try:
        endpoint("CBS_MARKFAIL", payload(stub.base + "/cbs/markfail", "127.0.0.1", feeds=LIM))
        st, rn = run_now()
        mf = one_row("CBS_MARKFAIL")
        d = delivery(mf["id"])
        a1 = (d.get("attemptHistory") or [{}])[0]
        m1 = meta(a1.get("evidenceDocId"))
        check("16d a mark that fails after the answer was stored leaves the row PENDING with attempt 1 IN_FLIGHT, which "
              "names the stored answer (its evidence document, sha256 and HTTP status), nothing of it applied",
              st == 200 and d["status"] == "PENDING" and outcomes(d) == [(1, "IN_FLIGHT")]
              and a1.get("evidenceDocId") and a1.get("httpStatus") == 200
              and m1.get("sha256") == a1.get("responseSha256")
              and m1.get("filename") == f"cbs-answer-{mf['id']}-1.json"
              and len(stub.received(endpoint="CBS_MARKFAIL")) == 1, H.canon({"d": d, "meta": m1})[:700])
    finally:
        con = sqlite3.connect(db, timeout=30)
        try:
            con.execute("drop trigger if exists e2e_cbs_markfail")
            con.commit()
        finally:
            con.close()
    ev_id = a1.get("evidenceDocId")
    plant_delivery(mf["id"], next_attempt_at="created_at")     # its lease expires, without waiting
    run_now()
    d = delivery(mf["id"])
    a1 = (d.get("attemptHistory") or [{}])[0]
    evm = [e for e in H.audit(stack, "portfolio", "CbsDelivery", str(mf["id"]))
           if e.get("eventType") == "CBS_DELIVERY_ATTEMPTED" and (e.get("detail") or {}).get("outcome") == "OUTCOME_UNKNOWN"]
    check("16d ...the next claim after the lease records it OUTCOME_UNKNOWN still naming that document (row, reason and "
          "audit), then posts the same key once more: ACKED",
          d["status"] == "ACKED" and outcomes(d) == [(1, "OUTCOME_UNKNOWN"), (2, "ACKED")]
          and a1.get("evidenceDocId") == ev_id and ev_id in (d.get("evidenceDocumentIds") or [])
          and f"stored as evidence (document {ev_id})" in (a1.get("reason") or "")
          and len(evm) == 1 and evm[0]["detail"].get("evidenceDocumentId") == ev_id
          and len(stub.received(endpoint="CBS_MARKFAIL")) == 2, H.canon(d)[:600])

    # ------------------------------------------------------------------ 13. Q6: the CBS_DELIVERY_FAILED notice
    print("\n== 13. Q6: one CBS_DELIVERY_FAILED notice per failure state, to loan operations ==")
    p_call("POST", "/api/notifications/lifecycle-notices/sweep", actor=OPS)

    def notices_of(i):
        st_n, rows = p_call("GET", f"/api/notifications/lifecycle-notices?subjectRef={i}&eventType=CBS_DELIVERY_FAILED")
        return [r for r in (rows or []) if r.get("subjectType") == "CbsDelivery"]

    expect = {"CBS_NACK": ["NACKED"], "CBS_PARTIAL": ["PARTIAL"], "CBS_DISCREPANT": ["DISCREPANT"],
              "CBS_DOWN": ["FAILED"], "CBS_RECV_SYNC": ["FAILED"], "CBS_E302": ["REFUSED"],
              "CBS_E400": ["REFUSED", "REFUSED"], "CBS_EICAR": ["ANSWER_QUARANTINED"], "CBS_RETRY": [],
              "CBS_GARBLED": ["FAILED"], "CBS_BADSTATUS": ["FAILED"], "CBS_NOCOUNTS": ["DISCREPANT"],
              "CBS_CONNREFUSED": [], "CBS_SLOW": None, "CBS_ECHO": None, "CBS_BIG": None}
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
    e400_keys = sorted(r.get("dedupeKey") or "" for r in notices_of(row["CBS_E400"]["id"]))
    check("13a2 a requeued delivery refused again is noticed again: two REFUSED notices, attempts 1 and 2 in the "
          "dedupe key", e400_keys == [f"cbs:{row['CBS_E400']['id']}:REFUSED:1", f"cbs:{row['CBS_E400']['id']}:REFUSED:2"],
          str(e400_keys))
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
    for r in main + list(row.values()) + list(getattr(C, "async_rows", [])) + list(getattr(C, "late_rows", [])):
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
