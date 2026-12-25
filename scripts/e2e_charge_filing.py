#!/usr/bin/env python3
"""
U4 lane a — the charge filing outbox: a charge the bank holds over a deal's collateral, filed with the central registry
of security interests and (for a company chargor) the companies registry, on the Theme Q outbox pattern.

    FILING_ENDPOINT/<CODE>, CHARGE_FILING_RULE/<KEY>   config masters, maker-checker, helix-common closed schemas
    POST /decision/api/charge-filings                   prepare (a person holding charge-filing-prepare)
    POST /decision/api/charge-filings/{ref}/approve     a DIFFERENT person holding charge-filing-approve -> QUEUED
    POST .../{ref}/reject | withdraw | requeue          people's acts, each with a reason
    GET  /decision/api/charge-filings[/{ref}], /coverage?applicationRef=, /required/{applicationRef}
    POST /decision/api/sweeps/charge-filing-sweep/run-now   one bounded pass of the outbox (a person)

A PRIVATE stack (`_ai_safety_harness.Stack`, OS-assigned ports, its own HELIX_DATA_DIR): decision boots with
HELIX_FILING_EGRESS_ALLOWED_HOSTS=127.0.0.1, so a stub registry on 127.0.0.1 is on the FILING channel and one on the
second loopback address is not. `scripts/charge_filing_stub.py` answers per key / endpoint by mode and records every
request. Backoff is driven with a 5 s base and run-now (the timer is set to an hour), never by waiting.

Sections:
  1. the records' schemas (400 at submit, in bulk, at approval of a payload broken after submit; maker = checker)
  2. prepare refusals, each writing nothing (actor, kind, role, body, collateral, decision, CAD case, a withdrawn
     application, the instrument, origination / counterparty down)
  3. prepare: the payload quoted field by field, its pin, the governed 17-day deadline and its work item, one live
     filing per charge (a second prepare 409, two concurrent prepares: one wins, the loser's payload audited)
  4. approve / reject / withdraw: the gates, the instrument re-checked, the inputs fingerprint, the work item that
     follows the charge (a rejected filing's item stays open; the corrected filing supersedes it)
  5. no endpoint: HELD NO_ENDPOINT, nothing sent
  6. an endpoint OFF the FILING channel: HELD FILING_EGRESS_REFUSED; DATA and CBS approvals do not open it; FILING does
  7. delivered: REGISTERED, the bytes = the pin = the DMS, the headers, the evidence, the work item closed
  8. the status table (REJECTED, RECEIVED, ECHO, NOREF, 500s with the doubling backoff, FAILED, 400, 302, SLOW, EICAR,
     OVERSIZED, GARBLED, BADSTATUS, a refused connection)
  9. requeue: the gates, 409 for a non-requeueable filing, the same key and bytes
 10. the record re-read on every claim: ENDPOINT_AMBIGUOUS, the pinned endpoint, ENDPOINT_DISABLED, RECORD_AMBIGUOUS,
     RECORD_INVALID; config down mid-pass (nothing sent, CHARGE_FILING_REGISTRY_UNAVAILABLE, coverage 502, prepare 502)
 11. a lost answer: decision killed during a slow post -> IN_FLIGHT, nothing re-posted in the lease, OUTCOME_UNKNOWN,
     the same key and bytes, REGISTERED
 12. the deadline: OVERDUE with ONE notice, DEADLINE_NOT_GOVERNED (no work item), RULE_AMBIGUOUS (never the shorter),
     REGISTERED_LATE, a registry-rejected charge still OVERDUE; the required-filings read
 13. notices: one CHARGE_FILING_FAILED per failure state, no applicant leg; the seeded templates and routes
 14. the safety contract: every figure of record byte-identical; the trail SYSTEM for the sweep, HUMAN for people

Every abort is a FAIL; never a vacuous pass.
"""
import base64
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
from charge_filing_stub import FilingStub, EICAR  # noqa: E402

NAME = "e2e_charge_filing"
R = H.Results()
check = R.check
TODAY = datetime.date.today()
MAKER = "config.admin"
CHECKER = "config.checker"
PREPARER = "cad.maker"          # CAD_OPS
PREPARER2 = "credit.ops"        # CREDIT_OPS
APPROVER = "legal.counsel"      # LEGAL
DUAL = "cf.dual.holder"         # CAD_OPS + LEGAL, granted by the suite: the four-eyes rule itself
SIR = "SECURITY_INTEREST_REGISTRY"
CR = "COMPANIES_REGISTRY"
JUR = "IN-RBI"
RULE_DAYS = 17                  # an ODD window, so a literal cannot pass


class Abort(Exception):
    pass


def must(st, body, label, status=200):
    if st != status:
        check(f"[setup] {label}", False, f"HTTP {st} {str(body)[:600]}")
        raise Abort(label)
    return body


def msg(body):
    if isinstance(body, dict):
        return str(body.get("message") or body.get("error") or body)
    return str(body)


def ep_payload(url, host, kind, **over):
    p = {"endpoint": url, "host": host, "registryKind": kind, "jurisdictions": [JUR], "filingKinds": ["CREATION"],
         "enabled": True, "ackMode": "SYNC", "timeoutMs": 2000, "maxAttempts": 3, "backoffBaseSeconds": 5,
         "filerReference": "FILER-E2E-01", "purpose": "e2e charge filing", "owner": "credit administration"}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


def rule_payload(**over):
    p = {"registryKind": SIR, "jurisdictions": [JUR], "filingKind": "CREATION", "daysFromCreation": RULE_DAYS,
         "chargorLegalForms": ["PUBLIC_LTD"], "source": "e2e illustrative window", "owner": "legal"}
    p.update(over)
    return {k: v for k, v in p.items() if v is not None}


class Ctx:
    pass


LIVE_TASK = {"OPEN", "ASSIGNED", "CLAIMED", "IN_PROGRESS"}


def task_live(t):
    return bool(t) and t.get("status") in LIVE_TASK


def ns(t):
    base, _, frac = t.rstrip("Z").partition(".")
    whole = datetime.datetime.fromisoformat(base).replace(tzinfo=datetime.timezone.utc)
    return int(whole.timestamp()) * 1_000_000_000 + int((frac + "000000000")[:9])


def sha(b):
    return hashlib.sha256(b if isinstance(b, bytes) else b.encode("utf-8")).hexdigest()


def run(stack, stub, outside):
    C = Ctx()
    cfg, dec, orig, cpty, risk, lim, por, wf = (stack.url(s) for s in (
        "config", "decision", "origination", "counterparty", "risk", "limit", "portfolio", "workflow"))
    ddb = os.path.join(stack.data_dir, "decision.db")
    cdb = os.path.join(stack.data_dir, "config.db")
    odb = os.path.join(stack.data_dir, "origination.db")

    def d_call(method, path, body=None, actor=PREPARER, timeout=120):
        return H.call(dec, method, path, body, actor=actor, timeout=timeout)

    def run_now(actor="cad.maker"):
        return d_call("POST", "/api/sweeps/charge-filing-sweep/run-now", actor=actor, timeout=300)

    def sql(db, q, args=(), fetch=False):
        con = sqlite3.connect(db, timeout=30)
        try:
            cur = con.execute(q, args)
            rows = cur.fetchall() if fetch else None
            con.commit()
            return rows
        finally:
            con.close()

    def submit(mtype, key, pl, actor=MAKER, jurisdiction=None):
        return H.call(cfg, "POST", f"/api/masters/{mtype}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                              "payload": pl}, actor=actor)

    def approved(mtype, key, pl):
        rec = must(*submit(mtype, key, pl), f"submit {mtype}/{key}")
        return must(*H.approve_master(stack, rec["id"], actor=CHECKER), f"approve {mtype}/{key}")

    def filing(ref_):
        return must(*d_call("GET", f"/api/charge-filings/{ref_}"), f"filing {ref_}")

    def filings_of(app=None):
        return must(*d_call("GET", "/api/charge-filings" + (f"?applicationRef={H.q(app)}" if app else "")),
                    "filings read")

    def coverage(app):
        return d_call("GET", f"/api/charge-filings/coverage?applicationRef={H.q(app)}")

    def tasks_of(fref):
        st, r = H.call(wf, "GET", f"/api/tasks/subject?type=ChargeFiling&ref={H.q(fref)}", actor="cad.maker")
        return [t for t in (r or []) if isinstance(t, dict) and t.get("taskType") == "CHARGE_FILING_DUE"] \
            if st == 200 else None

    def plant_filing(fref, **cols):
        for k, v in cols.items():
            sql(ddb, f"update charge_filings set {k} = {v} where reference = ?", (fref,))

    def due_now(fref):
        plant_filing(fref, next_attempt_at="created_at")

    def outcomes(f):
        return [(x["attemptNo"], x["outcome"]) for x in f.get("attemptHistory") or []]

    def audit_types(fref):
        return [e.get("eventType") for e in H.audit(stack, "decision", "ChargeFiling", fref)]

    def by_type(t):
        st, r = d_call("GET", f"/api/audit/by-type?eventType={H.q(t)}")
        return (r or {}).get("events") or [] if st == 200 else []

    def notices(event=None, subject=None):
        cols = [r[1] for r in sql(ddb, "pragma table_info(lifecycle_notices)", fetch=True)]
        rows = sql(ddb, "select * from lifecycle_notices order by id", fetch=True)
        out = [dict(zip(cols, r)) for r in rows]
        return [n for n in out if (event is None or n.get("event_type") == event)
                and (subject is None or n.get("subject_ref") == subject)]

    def upload_instrument(ref_, text, name="security-instrument.txt", actor="cad.maker"):
        body = {"subjectType": "Application", "subjectRef": ref_, "filename": name, "contentType": "text/plain",
                "contentBase64": base64.b64encode(text.encode()).decode()}
        return must(*d_call("POST", "/api/documents", body, actor=actor), f"instrument {name} on {ref_}")

    def prepare(ref_, col_id, kind=SIR, created=None, amount="25000000.00", currency="INR", instrument=None,
                actor=PREPARER):
        body = {"applicationRef": ref_, "collateralId": col_id, "registryKind": kind,
                "chargeCreatedOn": (created or (TODAY - datetime.timedelta(days=3))).isoformat(),
                "securedAmount": amount, "currency": currency,
                "instrumentDocumentId": instrument if instrument is not None else C.instr[ref_]}
        return d_call("POST", "/api/charge-filings", body, actor=actor)

    def approve(fref, actor=APPROVER, reason="checked against the executed deed"):
        return d_call("POST", f"/api/charge-filings/{fref}/approve", {"reason": reason}, actor=actor)

    def queued(ref_, col_id, kind=SIR, label="", **kw):
        f = must(*prepare(ref_, col_id, kind=kind, **kw), f"prepare {label}")
        return must(*approve(f["reference"]), f"approve {label}")

    def stop_svc(svc):
        p = [p for s, p in stack.procs if s == svc][0]
        p.terminate()
        try:
            p.wait(timeout=30)
        except Exception:
            p.kill()
        stack.procs = [(s, q) for s, q in stack.procs if s != svc]

    def kill_svc(svc):
        p = [p for s, p in stack.procs if s == svc][0]
        p.kill()
        p.wait(timeout=30)
        stack.procs = [(s, q) for s, q in stack.procs if s != svc]

    def start_svc(svc):
        stack._spawn(svc)
        if not H.wait_health(stack.ports[svc]):
            raise Abort(f"{svc}-service did not come back")

    # ------------------------------------------------------------------ the deals
    print("\n== 0. the deals: decided, a CAD case, collaterals, instruments ==")
    roles = must(*H.call(cfg, "GET", "/api/masters/ACTOR_ROLE", actor=None), "ACTOR_ROLE")
    held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or []) for r in roles}
    rank = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_HEAD": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}

    def decide(ref_):
        d = must(*H.call(dec, "POST", f"/api/decisions/{ref_}/route", actor="credit.ops", timeout=120), f"route {ref_}")
        body = {"outcome": "APPROVE", "role": d.get("requiredAuthority"), "rationale": "e2e charge filing fixture"}
        if not d.get("committeeMode"):
            return must(*H.call(dec, "POST", f"/api/decisions/{ref_}/decide", body, actor="cro"), f"decide {ref_}")
        need = rank.get(str(d.get("requiredAuthority")), 99)
        out = d
        for m in ["cro", "credit.committee", "credit.head", "credit.officer.bot", "demo.user", "credit.officer"]:
            if m == d.get("routedBy") or not any(rank.get(r, -1) >= need for r in held.get(m, [])):
                continue
            st, out = H.call(dec, "POST", f"/api/decisions/{ref_}/decide", body, actor=m)
            must(st, out, f"committee vote {m} on {ref_}")
            if (out or {}).get("status") == "DECIDED":
                break
        if (out or {}).get("status") != "DECIDED":
            raise Abort(f"decide {ref_}: not DECIDED")
        return out

    def company(tag):
        body = {"legalName": f"Charge Filing {tag} {H.uuid.uuid4().hex[:6]} Ltd", "legalForm": "PUBLIC_LTD",
                "registrationNo": f"CF{tag}{H.uuid.uuid4().hex[:8].upper()}", "jurisdiction": JUR,
                "segment": "MID_CORPORATE", "sector": "STEEL", "country": "IN", "presentationCurrency": "INR",
                "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
                "highRiskJurisdiction": False, "complexOwnership": False}
        return must(*H.call(cpty, "POST", "/api/counterparties", body, actor="rm.user"), f"counterparty {tag}")

    def deal(tag, extra_collaterals=0, decided=True, cad=True):
        cp = company(tag)
        ref_ = H.make_deal(stack, cp["legalName"], "capex", 60_000_000, cp=cp, rated=False)
        for i in range(extra_collaterals):
            ctype = "VEHICLE" if i == 0 else "PROPERTY"
            must(*H.call(orig, "POST", f"/api/applications/{ref_}/collaterals",
                         {"collateralType": ctype, "description": f"{ctype.lower()} {i} charged to the bank",
                          "location": f"Plot {i + 7}, Industrial Estate", "marketValue": 9_000_000 + i,
                          "haircut": 0.3, "perfectionStatus": "NOT_PERFECTED"}, actor="analyst.user"),
                 f"collateral {i} on {ref_}")
        st, _ = H.call(orig, "POST", f"/api/applications/{ref_}/spread", {"periods": H.periods()}, actor="analyst.user")
        must(st, _, f"spread {ref_}")
        must(*H.call(orig, "POST", f"/api/applications/{ref_}/spread/confirm", actor="credit.officer"),
             f"confirm spread {ref_}")
        must(*H.call(risk, "POST", f"/api/risk/{ref_}/rate", actor="analyst.user"), f"rate {ref_}")
        H.call(risk, "POST", f"/api/risk/{ref_}/rating/confirm", actor="credit.officer")
        must(*H.call(risk, "POST", f"/api/risk/{ref_}/capital", actor="credit.ops"), f"capital {ref_}")
        pr = must(*H.call(risk, "POST", f"/api/risk/{ref_}/pricing", actor="rm.user"), f"pricing {ref_}")
        must(*H.call(risk, "POST", f"/api/risk/{ref_}/pricing/accept", {"pricingId": pr.get("id")}, actor="credit.officer"),
             f"accept pricing {ref_}")
        must(*H.call(lim, "POST", f"/api/limits/build/{ref_}", actor="credit.ops"), f"limit tree {ref_}")
        must(*H.call(por, "POST", f"/api/portfolio/exposures/{ref_}/register", {"daysPastDue": 0},
                     actor="credit.ops"), f"book {ref_}")
        must(*H.call(por, "POST", f"/api/portfolio/exposures/{ref_}/ecl", actor="credit.ops"), f"ecl {ref_}")
        if decided:
            decide(ref_)
        if cad:
            must(*H.call(dec, "POST", "/api/cad/cases", {"applicationRef": ref_, "counterpartyName": ref_,
                                                         "cpType": "NEW"}, actor="cad.officer"), f"CAD case {ref_}")
        cols = must(*H.call(orig, "GET", f"/api/applications/{ref_}/collaterals"), f"collaterals {ref_}")
        return ref_, cp, cols

    rec = must(*H.call(cfg, "POST", "/api/masters/ACTOR_ROLE", {"recordKey": DUAL, "jurisdiction": None,
               "payload": {"displayName": DUAL, "roles": ["CAD_OPS", "LEGAL"]}}, actor="config.admin"), "ACTOR_ROLE dual")
    must(*H.approve_master(stack, rec["id"], actor="config.checker"), "approve ACTOR_ROLE dual")
    C.instr = {}
    A, cpA, colsA = deal("A", extra_collaterals=32)
    B, cpB, colsB = deal("B", decided=False, cad=False)
    Cd, cpC, colsC = deal("C", cad=False)
    prim = next(c for c in colsA if str(c.get("description") or "").startswith("Primary collateral"))
    C.free = [c for c in colsA if c["id"] != prim["id"] and c.get("collateralType") == "PROPERTY"]
    vehicle = next(c for c in colsA if c.get("collateralType") == "VEHICLE")
    asset = "CF-ASSET-" + H.uuid.uuid4().hex[:10].upper()
    must(*H.call(orig, "POST", f"/api/collateral-registry/collaterals/{prim['id']}/asset-id",
                 {"registryAssetId": asset}, actor="analyst.user"), "bind the registry asset id")
    primC = next(c for c in colsC if str(c.get("description") or "").startswith("Primary collateral"))
    must(*H.call(orig, "POST", f"/api/collateral-registry/collaterals/{primC['id']}/asset-id",
                 {"registryAssetId": "CF-C-" + H.uuid.uuid4().hex[:8].upper()}, actor="analyst.user"),
         "bind deal C's asset id")
    for ref_ in (A, B, Cd):
        C.instr[ref_] = upload_instrument(ref_, f"Deed of hypothecation for {ref_}, executed and stamped.")["id"]
    eicar_doc = upload_instrument(A, EICAR, name="eicar-instrument.txt")
    check("0a three deals: A and C decided (A with a CAD case), B undecided; instruments in decision's DMS",
          all(C.instr.values()) and len(C.free) >= 20, f"{C.instr} free={len(C.free)}")

    def snapshot():
        out = {}
        for ref_ in (A, B, Cd):
            out[f"app:{ref_}"] = H.canon(H.call(orig, "GET", f"/api/applications/{ref_}")[1])
            out[f"fac:{ref_}"] = H.canon(H.call(orig, "GET", f"/api/applications/{ref_}/facilities")[1])
            out[f"col:{ref_}"] = H.canon(H.call(orig, "GET", f"/api/applications/{ref_}/collaterals")[1])
            out[f"dec:{ref_}"] = H.canon(H.call(dec, "GET", f"/api/decisions/{ref_}/history")[1])
            out[f"cad:{ref_}"] = H.canon([c for c in (H.call(dec, "GET", "/api/cad/cases")[1] or []) if isinstance(c, dict) and c.get("applicationRef") == ref_])
            out[f"fig:{ref_}"] = H.canon(H.figures_of_record(stack, ref_))
            out[f"exp:{ref_}"] = H.canon(H.call(por, "GET", f"/api/portfolio/exposures/{ref_}")[1])
            out[f"ecl:{ref_}"] = H.canon(H.call(por, "GET", f"/api/portfolio/exposures/{ref_}/ecl/latest")[1])
        return out

    # deal C's snapshot is taken again after section 4's own asset-id rebind (the suite's own registry-block write)
    BEFORE = snapshot()

    # ------------------------------------------------------------------ 1. schemas
    print("\n== 1. the records' schemas ==")
    good_ep = ep_payload("https://registry.bank.example/filings", "registry.bank.example", SIR)
    bad_eps = {
        "ASYNC": dict(good_ep, ackMode="ASYNC"),
        "MODIFICATION": dict(good_ep, filingKinds=["MODIFICATION"]),
        "credential key": dict(good_ep, apiKey="sk-not-a-field"),
        "empty jurisdictions": dict(good_ep, jurisdictions=[]),
        "host mismatch": dict(good_ep, host="other.bank.example"),
        "timeout 100": dict(good_ep, timeoutMs=100),
        "maxAttempts 0": dict(good_ep, maxAttempts=0),
        "unknown kind": dict(good_ep, registryKind="LAND_REGISTRY"),
        "a scheme other than https": dict(good_ep, endpoint="ftp://registry.bank.example/x"),
    }
    bad1 = []
    for label, pl in bad_eps.items():
        st, r = submit("FILING_ENDPOINT", "BAD_EP", pl)
        if st != 400:
            bad1.append(f"{label}: {st}")
    check("1a every FILING_ENDPOINT rule is 400 at submit (ASYNC, MODIFICATION, a credential-shaped key, no "
          "jurisdiction, host mismatch, timeout, attempts, kind, scheme)", not bad1, "; ".join(bad1))
    st, r = submit("FILING_ENDPOINT", "BAD_EP", bad_eps["ASYNC"])
    check("1a ...ASYNC names FILING_ACK_MODE_NOT_BUILT, MODIFICATION names FILING_KIND_NOT_BUILT",
          "FILING_ACK_MODE_NOT_BUILT" in msg(r)
          and "FILING_KIND_NOT_BUILT" in msg(submit("FILING_ENDPOINT", "BAD_EP", bad_eps["MODIFICATION"])[1]),
          msg(r)[:300])
    good_rule = rule_payload()
    bad_rules = {"days 0": rule_payload(daysFromCreation=0), "days 366": rule_payload(daysFromCreation=366),
                 "no jurisdictions": rule_payload(jurisdictions=[]), "MODIFICATION": rule_payload(filingKind="MODIFICATION"),
                 "unknown key": dict(good_rule, secretToken="x"), "no legal forms": rule_payload(chargorLegalForms=[])}
    bad2 = [f"{k}: {submit('CHARGE_FILING_RULE', 'BAD_RULE', v)[0]}" for k, v in bad_rules.items()
            if submit("CHARGE_FILING_RULE", "BAD_RULE", v)[0] != 400]
    check("1b every CHARGE_FILING_RULE rule is 400 at submit (days 0 / 366, no jurisdiction, MODIFICATION, an unknown "
          "key, no legal form)", not bad2, "; ".join(bad2))
    st, r = H.call(cfg, "POST", "/api/masters/FILING_ENDPOINT/bulk",
                   [{"recordKey": "BAD_BULK", "jurisdiction": None, "payload": bad_eps["ASYNC"]}], actor=MAKER)
    st2, r2 = H.call(cfg, "POST", "/api/masters/CHARGE_FILING_RULE/bulk",
                     [{"recordKey": "BAD_BULK", "jurisdiction": None, "payload": bad_rules["days 0"]}], actor=MAKER)
    check("1c ...and in bulk", st == 400 and st2 == 400, f"{st} {st2}")

    def record_status(rec_id):
        row = sql(cdb, "select status from master_records where id = ?", (rec_id,), fetch=True)
        return row[0][0] if row else None

    late = must(*submit("FILING_ENDPOINT", "RECHECK_EP", good_ep), "submit RECHECK_EP")
    sql(cdb, "update master_records set payload = ? where id = ?", (json.dumps(bad_eps["ASYNC"]), late["id"]))
    st, r = H.approve_master(stack, late["id"], actor=CHECKER)
    late2 = must(*submit("CHARGE_FILING_RULE", "RECHECK_RULE", good_rule), "submit RECHECK_RULE")
    sql(cdb, "update master_records set payload = ? where id = ?", (json.dumps(bad_rules["days 366"]), late2["id"]))
    st2, r2 = H.approve_master(stack, late2["id"], actor=CHECKER)
    check("1d approval re-runs both schemas on a payload broken after submit: 400, still PENDING_APPROVAL",
          st == 400 and st2 == 400 and "FILING_ACK_MODE_NOT_BUILT" in msg(r) and "daysFromCreation" in msg(r2)
          and record_status(late["id"]) == "PENDING_APPROVAL"
          and record_status(late2["id"]) == "PENDING_APPROVAL", f"{st} {msg(r)[:120]} {st2} {msg(r2)[:120]}")
    for rid in (late["id"], late2["id"]):
        H.call(cfg, "POST", f"/api/masters/records/{rid}/reject", {"reason": "e2e"}, actor=CHECKER)
    same = must(*submit("CHARGE_FILING_RULE", "SELF_APPROVED", good_rule), "submit SELF_APPROVED")
    st, r = H.approve_master(stack, same["id"], actor=MAKER)
    check("1e maker = checker is refused 403", st == 403, f"{st} {msg(r)[:200]}")
    H.call(cfg, "POST", f"/api/masters/records/{same['id']}/reject", {"reason": "e2e"}, actor=CHECKER)
    st, act = H.call(cfg, "GET", "/api/masters/FILING_ENDPOINT")
    st2, act2 = H.call(cfg, "GET", "/api/masters/CHARGE_FILING_RULE")
    check("1f nothing ships and nothing refused became ACTIVE: no FILING_ENDPOINT, no CHARGE_FILING_RULE",
          st == 200 and act == [] and st2 == 200 and act2 == [], f"{act} {act2}")
    C.rule = approved("CHARGE_FILING_RULE", "SIR_IN_CO", good_rule)

    # ------------------------------------------------------------------ 2. prepare refusals
    print("\n== 2. prepare refusals, each writing nothing ==")
    rows_before = len(filings_of())
    prepared_before = len(by_type("CHARGE_FILING_PREPARED"))
    refusals = []

    def refused(label, resp, status, needle=None):
        st, r = resp
        ok = st == status and (needle is None or needle in msg(r))
        if not ok:
            refusals.append(f"{label}: {st} {msg(r)[:160]}")
        return ok

    good = dict(applicationRef=A, collateralId=prim["id"], registryKind=SIR,
                chargeCreatedOn=(TODAY - datetime.timedelta(days=3)).isoformat(), securedAmount="25000000.00",
                currency="INR", instrumentDocumentId=C.instr[A])
    refused("no X-Actor", d_call("POST", "/api/charge-filings", good, actor=None), 400)
    refused("blank X-Actor", d_call("POST", "/api/charge-filings", good, actor="  "), 400)
    refused("a SERVICE principal", d_call("POST", "/api/charge-filings", good, actor="system.batch"), 403)
    refused("no role (an RM)", d_call("POST", "/api/charge-filings", good, actor="rm.user"), 403)
    for label, over in (("unknown registry kind", {"registryKind": "LAND_REGISTRY"}),
                        ("future creation date", {"chargeCreatedOn": (TODAY + datetime.timedelta(days=2)).isoformat()}),
                        ("unparseable date", {"chargeCreatedOn": "2026-13-45"}),
                        ("zero amount", {"securedAmount": "0"}), ("negative amount", {"securedAmount": "-5"}),
                        ("too many decimals", {"securedAmount": "100.125"}), ("currency not three letters",
                                                                                {"currency": "RUPEE"})):
        refused(label, d_call("POST", "/api/charge-filings", dict(good, **over)), 400)
    refused("another deal's collateral", d_call("POST", "/api/charge-filings", dict(good, collateralId=colsB[0]["id"])),
            404, "CHARGE_FILING_COLLATERAL_NOT_ON_DEAL")
    refused("an undecided deal", prepare(B, colsB[0]["id"]), 409, "CHARGE_FILING_DECISION_NOT_APPROVED")
    refused("no CAD case", prepare(Cd, primC["id"]), 409, "CHARGE_FILING_CAD_NOT_OPEN")
    status_a = sql(odb, "select status from loan_applications where reference = ?", (A,), fetch=True)
    if status_a:
        sql(odb, "update loan_applications set status = 'WITHDRAWN' where reference = ?", (A,))
        refused("a withdrawn application (status planted in origination's store, then restored)", prepare(A, prim["id"]),
                409, "APPLICATION_WITHDRAWN")
        sql(odb, "update loan_applications set status = ? where reference = ?", (status_a[0][0], A))
    else:
        refusals.append("the application table was not found to plant WITHDRAWN")
    refused("the EICAR instrument", prepare(A, prim["id"], instrument=eicar_doc["id"]), 409,
            "CHARGE_FILING_INSTRUMENT_NOT_SERVED")
    refused("another deal's instrument", prepare(A, prim["id"], instrument=C.instr[B]), 409,
            "CHARGE_FILING_INSTRUMENT_NOT_THE_DEALS")
    stop_svc("origination")
    refused("origination down", prepare(A, prim["id"]), 502)
    start_svc("origination")
    stop_svc("counterparty")
    refused("counterparty-service down", prepare(A, prim["id"]), 502)
    start_svc("counterparty")
    check("2a every refusal: X-Actor 400, SERVICE 403, no role 403, the bodies 400, another deal's collateral 404, "
          "undecided 409, no CAD case 409, withdrawn 409, EICAR / another deal's instrument 409, outages 502",
          not refusals, "; ".join(refusals))
    check("2b ...and none wrote a row or a CHARGE_FILING_PREPARED event",
          len(filings_of()) == rows_before and len(by_type("CHARGE_FILING_PREPARED")) == prepared_before,
          f"{len(filings_of())} vs {rows_before}")

    # ------------------------------------------------------------------ 3. prepare
    print("\n== 3. prepare: the payload, its pin, the governed deadline, one live filing per charge ==")
    created = TODAY - datetime.timedelta(days=3)
    f1 = must(*prepare(A, prim["id"], created=created), "prepare F1")
    C.f1 = f1["reference"]
    dl = f1.get("deadline") or {}
    check("3a PREPARED; the deadline is the creation date + the governed 17 days (RULE, the rule's key and version)",
          f1["status"] == "PREPARED" and dl.get("basis") == "RULE"
          and dl.get("dueDate") == (created + datetime.timedelta(days=RULE_DAYS)).isoformat()
          and dl.get("ruleKey") == "SIR_IN_CO" and dl.get("ruleVersion") == C.rule.get("version")
          and dl.get("state") == "ON_TIME", H.canon(f1)[:500])
    st, raw = H.call(dec, "GET", f"/api/documents/{f1['payloadDocumentId']}", actor=PREPARER, raw=True)
    payload_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    check("3b the payload document's sha256 is the pin", st == 200 and sha(payload_bytes) == f1["payloadSha256"],
          f"{st} {sha(payload_bytes)} {f1['payloadSha256']}")
    pl = json.loads(payload_bytes or b"{}")
    oc = next(c for c in must(*H.call(orig, "GET", f"/api/applications/{A}/collaterals"), "cols")
              if c["id"] == prim["id"])
    cp_now = must(*H.call(cpty, "GET", f"/api/counterparties/{cpA['id']}"), "cp read")
    app_now = must(*H.call(orig, "GET", f"/api/applications/{A}"), "app read")
    expect_asset = {"collateralId": oc["id"]}
    for k in ("collateralType", "description", "location", "registryAssetId", "chargeRanking"):
        if oc.get(k) is not None:
            expect_asset[k] = oc[k]
    expect = {"contract": "helix.charge-filing/1", "filingKey": C.f1, "registryKind": SIR, "filingKind": "CREATION",
              "jurisdiction": app_now["jurisdiction"],
              "chargor": {"counterpartyRef": cpA["reference"], "legalName": cp_now["legalName"],
                          "legalForm": cp_now["legalForm"], "registrationIdentifier": cp_now["registrationNo"]},
              "asset": expect_asset,
              "charge": {"createdOn": created.isoformat(), "securedAmount": "25000000.00", "currency": "INR",
                         "instrument": {"documentId": C.instr[A], "sha256": f1["instrumentSha256"]}},
              "applicationRef": A}
    check("3c every payload field equals origination's and counterparty-service's reads, field by field, in the fixed "
          "key order, and nothing else is in it (no filer reference: no endpoint resolves yet)",
          pl == expect and list(pl.keys()) == list(expect.keys()), H.canon(pl)[:600] + " vs " + H.canon(expect)[:600])
    check("3c ...the registry asset id and the chargor's registration number are quoted (non-null); the charge "
          "ranking, which needs a prior-charge ruling, and the location the primary collateral does not state are "
          "ABSENT, never invented",
          pl.get("asset", {}).get("registryAssetId") == asset and "chargeRanking" not in pl.get("asset", {})
          and ("location" in pl["asset"]) == (oc.get("location") is not None)
          and pl["chargor"].get("registrationIdentifier"), H.canon(pl.get("asset")))
    instr_bytes = must(*H.call(dec, "GET", f"/api/documents/{C.instr[A]}/meta", actor=PREPARER), "instrument meta")
    check("3d the instrument's sha256 is pinned as the DMS states it",
          f1["instrumentSha256"] == instr_bytes.get("sha256"), f"{f1['instrumentSha256']} {instr_bytes.get('sha256')}")
    t1 = tasks_of(C.f1) or []
    due_end = datetime.datetime.combine(created + datetime.timedelta(days=RULE_DAYS + 1), datetime.time()).astimezone()
    due_at = ns(t1[0]["dueAt"]) / 1e9 if t1 and t1[0].get("dueAt") else 0
    check("3e one CHARGE_FILING_DUE work item in cad.queue, its dueAt within the hour before the end of the due date",
          len(t1) == 1 and t1[0].get("queueKey") == "cad.queue" and task_live(t1[0])
          and 0 <= due_end.timestamp() - due_at <= 3600 and (t1[0].get("payload") or {}).get("dueDate")
          == dl.get("dueDate"), H.canon(t1)[:400])
    check("3e ...its payload names no chargor (references, codes and the date only)",
          t1 and cp_now["legalName"] not in json.dumps(t1[0].get("payload")), H.canon(t1[0].get("payload") if t1 else {}))
    st, r = prepare(A, prim["id"])
    check("3f a second prepare for the same charge is 409 CHARGE_FILING_EXISTS naming the live filing",
          st == 409 and "CHARGE_FILING_EXISTS" in msg(r) and C.f1 in msg(r), f"{st} {msg(r)[:200]}")
    race_col = C.free.pop(0)
    C.race_instr = upload_instrument(A, "Deed of mortgage, second property, executed.", name="race.txt")["id"]
    box = []
    barrier = threading.Barrier(2)

    def racer(who):
        barrier.wait()
        box.append(prepare(A, race_col["id"], instrument=C.race_instr, actor=who))

    ths = [threading.Thread(target=racer, args=(w,)) for w in (PREPARER, PREPARER2)]
    unused_before = len(by_type("CHARGE_FILING_PAYLOAD_UNUSED"))
    for t in ths:
        t.start()
    for t in ths:
        t.join(timeout=120)
    sts = sorted(s for s, _ in box)
    winners = [b for s, b in box if s == 200]
    check("3g two concurrent prepares of one charge: exactly one PREPARED, the other 409 CHARGE_FILING_EXISTS",
          sts == [200, 409] and len([f for f in filings_of(A) if f["collateralId"] == race_col["id"]]) == 1,
          f"{sts} {[msg(b)[:120] for s, b in box]}")
    check("3g ...the loser's stored payload is audited CHARGE_FILING_PAYLOAD_UNUSED (SYSTEM), never silently left",
          len(by_type("CHARGE_FILING_PAYLOAD_UNUSED")) == unused_before + 1
          and by_type("CHARGE_FILING_PAYLOAD_UNUSED")[0].get("actorType") == "SYSTEM", "")
    C.race = winners[0] if winners else None

    # ------------------------------------------------------------------ 4. approve, reject, withdraw
    print("\n== 4. approve / reject / withdraw: the gates and the work item that follows the charge ==")
    errs = []
    for label, actor, code in (("no X-Actor", None, 400), ("a SERVICE principal", "system.batch", 403),
                               ("no role (an RM)", "rm.user", 403), ("the preparer, who holds no approving role", PREPARER, 403)):
        st, r = approve(C.f1, actor=actor)
        if st != code:
            errs.append(f"{label}: {st} {msg(r)[:120]}")
    dual_col = C.free.pop(0)
    fd = must(*prepare(A, dual_col["id"], actor=DUAL), "prepare by the dual holder")
    st, r = approve(fd["reference"], actor=DUAL)
    st2, r2 = d_call("POST", f"/api/charge-filings/{fd['reference']}/reject", {"reason": "x"}, actor=DUAL)
    check("4a approve: X-Actor 400, SERVICE 403, no role 403; a preparer who also holds an approving role is 403 on "
          "approve and on reject, naming the four eyes",
          not errs and st == 403 and "another person approves it" in msg(r) and st2 == 403
          and filing(fd["reference"])["status"] == "PREPARED", "; ".join(errs) + f" {st} {msg(r)[:160]} {st2}")
    must(*d_call("POST", f"/api/charge-filings/{fd['reference']}/withdraw", {"reason": "four-eyes probe"}, actor=DUAL),
         "withdraw the dual probe")
    # the race winner's instrument rejected through the integrity disposition after prepare
    if C.race:
        rep = must(*H.call(dec, "GET", f"/api/documents/{C.race_instr}/integrity", actor="cad.maker"), "integrity")
        fnd = (rep.get("findings") or [{}])[0]
        if fnd.get("id"):
            must(*H.call(dec, "POST", f"/api/documents/integrity/findings/{fnd['id']}/disposition",
                         {"decision": "REJECT_DOCUMENT", "reason": "the deed's stamp page is missing"},
                         actor="credit.ops"), "reject the instrument")
        else:
            # no finding to disposition on a clean text document: the DMS row's status is planted REJECTED in
            # decision's own store (the state a disposition writes), its bytes untouched
            sql(ddb, "update document_integrity_report set status = 'REJECTED' where stored_document_id = ?", (C.race_instr,))
        st, r = approve(C.race["reference"])
        check("4b the instrument rejected after prepare: approve 409 CHARGE_FILING_INSTRUMENT_NOT_SERVED (its bytes did "
              "not change: the DMS re-check), nothing queued",
              st == 409 and "CHARGE_FILING_INSTRUMENT_NOT_SERVED" in msg(r)
              and filing(C.race["reference"])["status"] == "PREPARED", f"{st} {msg(r)[:200]}")
    # deal C: its CAD case now, a filing, then the collateral's registry asset id rebound through the asset-id path
    must(*H.call(dec, "POST", "/api/cad/cases", {"applicationRef": Cd, "counterpartyName": Cd, "cpType": "NEW"},
                 actor="cad.officer"), f"CAD case {Cd}")
    col_c_before_prepare = H.canon(H.call(orig, "GET", f"/api/applications/{Cd}/collaterals")[1])
    fc = must(*prepare(Cd, primC["id"]), "prepare on deal C")
    check("4c' prepare wrote nothing to deal C's collaterals (read before and after it, before the suite's own rebind)",
          H.canon(H.call(orig, "GET", f"/api/applications/{Cd}/collaterals")[1]) == col_c_before_prepare, "")
    must(*H.call(orig, "POST", f"/api/collateral-registry/collaterals/{primC['id']}/asset-id",
                 {"registryAssetId": "CF-C2-" + H.uuid.uuid4().hex[:8].upper()}, actor="analyst.user"), "rebind C")
    BEFORE[f"col:{Cd}"] = H.canon(H.call(orig, "GET", f"/api/applications/{Cd}/collaterals")[1])
    BEFORE[f"cad:{Cd}"] = H.canon([c for c in (H.call(dec, "GET", "/api/cad/cases")[1] or []) if isinstance(c, dict) and c.get("applicationRef") == Cd])
    st, r = approve(fc["reference"])
    check("4c deal C: the registry asset id rebound after prepare -> approve 409 CHARGE_FILING_INPUTS_MOVED, nothing "
          "queued", st == 409 and "CHARGE_FILING_INPUTS_MOVED" in msg(r)
          and filing(fc["reference"])["status"] == "PREPARED", f"{st} {msg(r)[:200]}")
    C.fc = fc["reference"]
    # reject and withdraw
    rerrs = []
    wp = C.race["preparedBy"]
    other = PREPARER2 if wp == PREPARER else PREPARER
    for label, path, body, actor, code in (
            ("reject without reason", "reject", {}, APPROVER, 400),
            ("reject by a SERVICE principal", "reject", {"reason": "x"}, "system.batch", 403),
            ("reject by the preparer", "reject", {"reason": "x"}, wp, 403),
            ("withdraw by another person", "withdraw", {"reason": "x"}, other, 403),
            ("withdraw without X-Actor", "withdraw", {"reason": "x"}, None, 400)):
        st, r = d_call("POST", f"/api/charge-filings/{C.race['reference']}/{path}", body, actor=actor)
        if st != code:
            rerrs.append(f"{label}: {st} {msg(r)[:120]}")
    check("4d reject / withdraw gates: reason 400, SERVICE 403, the preparer cannot reject, only the preparer "
          "withdraws, X-Actor 400", not rerrs, "; ".join(rerrs))
    race_ref = C.race["reference"]
    st, r = d_call("POST", f"/api/charge-filings/{race_ref}/reject",
                   {"reason": "the instrument is not served; re-file with the stamped deed"}, actor=APPROVER)
    race_tasks = tasks_of(race_ref) or []
    check("4e rejected: REJECTED, the live key released, and its due-date work item stays OPEN (the charge is still "
          "unfiled)", st == 200 and r["status"] == "REJECTED" and r["live"] is False
          and race_tasks and task_live(race_tasks[0]), f"{st} {msg(r)[:160]} {H.canon(race_tasks)[:200]}")
    C.race_instr2 = upload_instrument(A, "Deed of mortgage, second property, stamped and executed.",
                                      name="race-2.txt")["id"]
    succ = must(*prepare(A, race_col["id"], instrument=C.race_instr2, actor=other), "the corrected filing")
    for _ in range(20):
        race_tasks = tasks_of(race_ref) or []
        if race_tasks and not task_live(race_tasks[0]):
            break
        time.sleep(0.5)
    race_tasks = tasks_of(race_ref) or []
    succ_tasks = tasks_of(succ["reference"]) or []
    tl = must(*H.call(wf, "GET", f"/api/tasks/{race_tasks[0]['taskRef']}/timeline", actor="cad.maker"),
              "timeline") if race_tasks else []
    check("4f the corrected filing closes the rejected one's work item (CHARGE_FILING_SUPERSEDED, on behalf of its "
          "preparer) and opens its own", race_tasks and not task_live(race_tasks[0])
          and other in json.dumps(tl) and "CHARGE_FILING_SUPERSEDED" in json.dumps(tl)
          and succ_tasks and task_live(succ_tasks[0]),
          f"{H.canon(race_tasks)[:200]} {H.canon(succ_tasks)[:200]}")
    st, r = d_call("POST", f"/api/charge-filings/{race_ref}/withdraw", {"reason": "x"}, actor=wp)
    check("4g a REJECTED filing cannot be withdrawn (409 CHARGE_FILING_NOT_PREPARED)",
          st == 409 and "CHARGE_FILING_NOT_PREPARED" in msg(r), f"{st} {msg(r)[:160]}")
    st, r = d_call("POST", f"/api/charge-filings/{succ['reference']}/withdraw", {"reason": "prepared on the wrong date"},
                   actor=other)
    check("4h the preparer withdraws a PREPARED filing: WITHDRAWN, the live key released",
          st == 200 and r["status"] == "WITHDRAWN" and r["live"] is False, f"{st} {msg(r)[:160]}")
    ap = must(*approve(C.f1), "approve F1")
    check("4i a different person approves: QUEUED, decidedBy legal.counsel, CHARGE_FILING_APPROVED (HUMAN)",
          ap["status"] == "QUEUED" and ap["decidedBy"] == APPROVER
          and any(e.get("eventType") == "CHARGE_FILING_APPROVED" and e.get("actorType") == "HUMAN"
                  for e in H.audit(stack, "decision", "ChargeFiling", C.f1)), H.canon(ap)[:300])
    st, r = d_call("POST", f"/api/charge-filings/{C.f1}/reject", {"reason": "too late"}, actor=APPROVER)
    check("4j a QUEUED filing is not rejected (409 CHARGE_FILING_ALREADY_QUEUED)",
          st == 409 and "CHARGE_FILING_ALREADY_QUEUED" in msg(r), f"{st} {msg(r)[:160]}")
    st, r = d_call("GET", "/api/charge-filings", actor="rm.user")
    st2, r2 = d_call("GET", "/api/charge-filings", actor=None)
    check("4k reads need a charge-filing authority (an RM 403) and an X-Actor (400)", st == 403 and st2 == 400,
          f"{st} {st2}")

    # ------------------------------------------------------------------ 5. no endpoint
    print("\n== 5. no endpoint: nothing sent ==")
    st, rn = run_now()
    f = filing(C.f1)
    check("5a a pass with no FILING_ENDPOINT sends nothing: HELD NO_ENDPOINT", st == 200 and f["status"] == "HELD"
          and "NO_ENDPOINT" in (f["lastReason"] or "") and not stub.received() and not outside.received(),
          f"{st} {f['status']} {f['lastReason']}")
    st, cov = coverage(A)
    line = next((l for l in (cov or {}).get("filings") or [] if l["reference"] == C.f1), {})
    check("5b coverage states it: HELD with the reason, ON_TIME with the days left",
          st == 200 and line.get("deliveryState") == "HELD" and "NO_ENDPOINT" in (line.get("deliveryReason") or "")
          and line.get("deadlineState") == "ON_TIME" and isinstance(line["deadline"].get("daysLeft"), int),
          H.canon(line)[:300])
    check("5c ...and every filing of the deal is listed (never an empty list where a filing exists)",
          len(cov.get("filings") or []) == len(filings_of(A)), f"{len(cov.get('filings') or [])}")

    # ------------------------------------------------------------------ 6. off the channel (the companies registry)
    print("\n== 6. an approved endpoint OFF the FILING egress channel ==")
    approved("FILING_ENDPOINT", "CR_OUT", ep_payload(outside.base + "/filings", outside.url_host, CR))
    cr1 = queued(A, prim["id"], kind=CR, label="CR filing")
    C.cr1 = cr1["reference"]
    run_now()
    f = filing(C.cr1)
    check("6a HELD FILING_EGRESS_REFUSED naming the FILING channel; the outside stub saw no byte",
          f["status"] == "HELD" and "FILING_EGRESS_REFUSED" in (f["lastReason"] or "")
          and outside.url_host in f["lastReason"] and outside.received() == [], f"{f['status']} {f['lastReason']}")
    eg = [e for e in H.audit(stack, "decision", "ChargeFiling", C.cr1) if e.get("eventType") == "CHARGE_FILING_EGRESS_REFUSED"]
    check("6b CHARGE_FILING_EGRESS_REFUSED on its trail (SYSTEM), once", len(eg) == 1
          and eg[0].get("actorType") == "SYSTEM", str(audit_types(C.cr1)))
    run_now()
    check("6c a second pass keeps it HELD and audits nothing new", audit_types(C.cr1).count(
        "CHARGE_FILING_EGRESS_REFUSED") == 1 and filing(C.cr1)["status"] == "HELD", "")

    def egress_record(channels):
        rec_ = must(*H.call(cfg, "POST", "/api/masters/LLM_EGRESS_ALLOWLIST",
                            {"recordKey": outside.url_host,
                             "payload": {"host": outside.url_host, "channels": channels,
                                         "purpose": "e2e outside registry stub"}}, actor="config.admin"),
                    f"submit egress {channels}")
        out_ = must(*H.approve_master(stack, rec_["id"], actor="config.checker"), f"approve egress {channels}")
        stack.invalidate_llm()
        return out_

    egress_record(["DATA"])
    run_now()
    held_data = filing(C.cr1)["status"] == "HELD" and outside.received() == []
    egress_record(["CBS"])
    run_now()
    check("6d an LLM_EGRESS_ALLOWLIST approval of the host on DATA, then on CBS, leaves it HELD and sends nothing",
          held_data and filing(C.cr1)["status"] == "HELD" and outside.received() == [], filing(C.cr1)["lastReason"])
    egress_record(["FILING"])
    run_now()
    f = filing(C.cr1)
    check("6e one on FILING releases it: posted once, REGISTERED, pinned to CR_OUT",
          f["status"] == "REGISTERED" and f["endpointCode"] == "CR_OUT" and len(outside.received(key=C.cr1)) == 1,
          f"{f['status']} {f['lastReason']}")

    # ------------------------------------------------------------------ 7. delivered (the security-interest registry)
    print("\n== 7. an approved, enabled endpoint on the channel: delivered ==")
    approved("FILING_ENDPOINT", "SIR_MAIN", ep_payload(stub.base + "/registry/filings", "127.0.0.1", SIR))
    st, rn = run_now()
    f = filing(C.f1)
    got = stub.received(key=C.f1)
    check("7a the HELD filing resumes by itself: REGISTERED with the stub's reference and today's date",
          f["status"] == "REGISTERED" and (f["registryReference"] or "").startswith("REG-")
          and f["registeredOn"] == TODAY.isoformat() and len(got) == 1, f"{f['status']} {f['lastReason']}")
    check("7b the posted bytes' sha256 = the pin = the DMS bytes", got and got[0]["sha256"] == f["payloadSha256"]
          == sha(payload_bytes), f"{got[0]['sha256'] if got else None}")
    hd = got[0]["headers"] if got else {}
    check("7c the headers: Idempotency-Key = X-Helix-Filing-Reference = the reference, the contract, the sha256, the "
          "endpoint code", hd.get("idempotency-key") == C.f1 and hd.get("x-helix-filing-reference") == C.f1
          and hd.get("x-helix-contract") == "helix.charge-filing/1" and hd.get("x-helix-payload-sha256")
          == f["payloadSha256"] and hd.get("x-helix-endpoint") == "SIR_MAIN", H.canon(hd))
    ah = f.get("attemptHistory") or []
    check("7d one attempt row with its evidence document (the registry's answer, subject ChargeFiling)",
          len(ah) == 1 and ah[0]["outcome"] == "REGISTERED" and ah[0]["evidenceDocId"] and f["evidenceDocumentIds"]
          == [ah[0]["evidenceDocId"]] and (H.call(dec, "GET", f"/api/documents/{ah[0]['evidenceDocId']}/meta",
                                                   actor=PREPARER)[1] or {}).get("subjectType") == "ChargeFiling",
          H.canon(ah)[:300])
    time.sleep(1.5)
    t1 = tasks_of(C.f1) or []
    tl = must(*H.call(wf, "GET", f"/api/tasks/{t1[0]['taskRef']}/timeline", actor="cad.maker"), "timeline") if t1 else []
    check("7e its work item is closed on behalf of the approver", t1 and not task_live(t1[0])
          and APPROVER in json.dumps(tl), H.canon(t1)[:200] + H.canon(tl)[:300])
    st, cov = coverage(A)
    line = next((l for l in (cov or {}).get("filings") or [] if l["reference"] == C.f1), {})
    check("7f coverage: REGISTERED_ON_TIME", line.get("deadlineState") == "REGISTERED_ON_TIME", H.canon(line)[:200])
    pend = must(*H.call(dec, "GET", f"/api/charge-filings?status=REGISTERED", actor=APPROVER), "approver reads")
    check("7g an approver reads the list (any charge-filing authority)", any(x["reference"] == C.f1 for x in pend), "")

    # ------------------------------------------------------------------ 8. the status table
    print("\n== 8. the status table ==")

    def fresh(mode, label, **kw):
        col = C.free.pop(0)
        f_ = must(*prepare(A, col["id"], **kw), f"prepare {label}")
        stub.set_mode(by_key={f_["reference"]: mode})
        must(*approve(f_["reference"]), f"approve {label}")
        return f_["reference"], col

    modes = {}
    for mode in ("REJECTED", "RECEIVED", "ECHO", "NOREF", "FAIL500:2", "FAIL500:9", "E400", "E302", "SLOW:4000",
                 "EICAR", "OVERSIZED", "GARBLED", "BADSTATUS"):
        modes[mode] = fresh(mode, mode)
    run_now()
    S = {m: filing(r_) for m, (r_, _) in modes.items()}
    rej = S["REJECTED"]
    check("8a REJECTED: REJECTED_BY_REGISTRY (terminal), the live key released, the codes kept (the uncoded one "
          "dropped), no message text on the row",
          rej["status"] == "REJECTED_BY_REGISTRY" and rej["live"] is False and rej["errorCodes"] == ["E_ASSET_DESCRIPTION"]
          and "free text" not in json.dumps(rej) and "refuses this asset" not in json.dumps(rej), H.canon(rej)[:400])
    rt = tasks_of(modes["REJECTED"][0]) or []
    check("8a ...its work item stays OPEN, and a corrected filing of the same charge can be prepared",
          rt and task_live(rt[0]) and prepare(A, modes["REJECTED"][1]["id"])[0] == 200, H.canon(rt)[:200])
    retry_ok = []
    for m, needle in (("RECEIVED", "RECEIVED_UNDER_SYNC"), ("ECHO", "CHARGE_FILING_ACK_KEY_MISMATCH"),
                      ("NOREF", "registry reference"), ("FAIL500:2", "HTTP_500"), ("SLOW:4000", "TIMEOUT"),
                      ("OVERSIZED", "ANSWER_TOO_LARGE"), ("GARBLED", "UNREADABLE_ANSWER"),
                      ("BADSTATUS", "is not REGISTERED, REJECTED or RECEIVED")):
        x = S[m]
        if not (x["status"] == "PENDING" and needle in (x["lastReason"] or "") and x["attempts"] == 1):
            retry_ok.append(f"{m}: {x['status']} {x['lastReason'][:80]}")
    check("8b retried with backoff: RECEIVED under SYNC, an echo mismatch, NOREF, 500, a slow registry, an oversized, "
          "a non-JSON and an unknown-status answer", not retry_ok, "; ".join(retry_ok))
    ev_kept = [m for m in ("ECHO", "NOREF", "GARBLED", "BADSTATUS", "OVERSIZED")
               if not (S[m].get("attemptHistory") or [{}])[-1].get("evidenceDocId")]
    check("8c ...every answer that came back kept as evidence", not ev_kept, str(ev_kept))
    check("8d E400 REFUSED; E302 REFUSED, the redirect not followed (FILING_REDIRECT_NOT_FOLLOWED)",
          S["E400"]["status"] == "REFUSED" and "HTTP_400" in S["E400"]["lastReason"]
          and S["E302"]["status"] == "REFUSED" and "FILING_REDIRECT_NOT_FOLLOWED" in S["E302"]["lastReason"],
          f"{S['E400']['lastReason']} | {S['E302']['lastReason']}")
    eq = S["EICAR"]
    check("8e EICAR: ANSWER_QUARANTINED, nothing parsed, the evidence kept",
          eq["status"] == "ANSWER_QUARANTINED" and (eq.get("attemptHistory") or [{}])[-1].get("evidenceDocId")
          and eq["registryReference"] is None, H.canon(eq)[:300])

    def backoff_of(x):
        a_ = (x.get("attemptHistory") or [{}])[-1]
        if not x.get("nextAttemptAt") or not a_.get("finishedAt"):
            return None
        return (ns(x["nextAttemptAt"]) - ns(a_["finishedAt"])) / 1e9

    b1 = backoff_of(S["FAIL500:2"])
    f500 = modes["FAIL500:2"][0]
    due_now(f500)
    run_now()
    x = filing(f500)
    b2 = backoff_of(x)
    due_now(f500)
    run_now()
    x = filing(f500)
    check("8f FAIL500:2: the backoff is exactly 5 s then 10 s from the stored rows, then REGISTERED on attempt 3",
          b1 == 5.0 and b2 == 10.0 and x["status"] == "REGISTERED" and outcomes(x)[-1] == (3, "REGISTERED"),
          f"{b1} {b2} {x['status']} {outcomes(x)}")
    f9 = modes["FAIL500:9"][0]
    for _ in range(2):
        due_now(f9)
        run_now()
    x = filing(f9)
    n_posts = len(stub.received(key=f9))
    due_now(f9)
    run_now()
    check("8g FAIL500:9: FAILED after maxAttempts (3), never posted beyond it",
          x["status"] == "FAILED" and x["attempts"] == 3 and n_posts == 3 and len(stub.received(key=f9)) == 3,
          f"{x['status']} {x['attempts']} {n_posts}")
    C.failed = f9
    # a refused connection: the stub stopped, then started again on the same port
    cref, _ = fresh("REGISTERED", "refused connection")
    for m, (r_, _) in modes.items():
        if filing(r_)["status"] in ("PENDING", "QUEUED"):
            plant_filing(r_, next_attempt_at="32503680000000")
    port = stub.port
    C.first_stub_posts = stub.received()
    stub.stop()
    run_now()
    x = filing(cref)
    stub2 = FilingStub("127.0.0.1", port=port).start()
    C.stub = stub2
    due_now(cref)
    run_now()
    y = filing(cref)
    check("8h a registry that refuses the connection: CONNECTION_FAILED with backoff, REGISTERED once it listens",
          x["status"] == "PENDING" and "CONNECTION_FAILED" in (x["lastReason"] or "") and y["status"] == "REGISTERED",
          f"{x['status']} {x['lastReason'][:100]} -> {y['status']}")
    stub = stub2
    C.stubs = [stub2]

    # ------------------------------------------------------------------ 9. requeue
    print("\n== 9. requeue: a person's act, the same key and bytes ==")
    rq = lambda ref_, actor="cad.maker", reason="the registry has fixed its intake; filing again": d_call(  # noqa: E731
        "POST", f"/api/charge-filings/{ref_}/requeue", {"reason": reason} if reason is not None else {}, actor=actor)
    errs = []
    for label, actor, reason, code in (("no X-Actor", None, "x", 400), ("no reason", "cad.maker", None, 400),
                                       ("a SERVICE principal", "system.batch", "x", 403),
                                       ("no role (an RM)", "rm.user", "x", 403),
                                       ("no OPERATE role (legal)", APPROVER, "x", 403)):
        st, r = rq(C.failed, actor=actor, reason=reason)
        if st != code:
            errs.append(f"{label}: {st} {msg(r)[:120]}")
    st_rj, r_rj = rq(modes["REJECTED"][0])
    if st_rj != 409:
        errs.append(f"a REJECTED_BY_REGISTRY filing: {st_rj} {msg(r_rj)[:120]}")
    st, r = rq(C.f1)
    check("9a requeue gates: X-Actor 400, reason 400, SERVICE / no role / no operate role 403; a REJECTED_BY_REGISTRY and a REGISTERED filing 409 "
          "CHARGE_FILING_NOT_REQUEUEABLE", not errs and st == 409 and "CHARGE_FILING_NOT_REQUEUEABLE" in msg(r),
          "; ".join(errs) + f" {st} {msg(r)[:160]}")
    old_posts = outside.received(key=C.failed) + [x for x in C.first_stub_posts if x["headers"].get(
        "idempotency-key") == C.failed]
    st, r = rq(C.failed)
    run_now()
    x = filing(C.failed)
    new_posts = stub.received(key=C.failed)
    check("9b a FAILED filing requeued by a person: attempts reset, posted again with the SAME key and bytes, REGISTERED",
          st == 200 and x["status"] == "REGISTERED" and x["requeuedBy"] == "cad.maker" and len(new_posts) == 1
          and new_posts[0]["sha256"] == x["payloadSha256"] and all(p["sha256"] == x["payloadSha256"] for p in old_posts)
          and len(old_posts) == 3 and len(x.get("attemptHistory") or []) == 4 and x["attempts"] == 1
          and "CHARGE_FILING_REQUEUED" in audit_types(C.failed),
          f"{st} {x['status']} new={len(new_posts)} old={len(old_posts)} hist={len(x.get('attemptHistory') or [])}")
    e400 = modes["E400"][0]
    stub.set_mode(by_key={e400: "REGISTERED"})
    rq(e400)
    run_now()
    check("9c a REFUSED filing requeued: REGISTERED", filing(e400)["status"] == "REGISTERED", filing(e400)["lastReason"])
    eq_ref = modes["EICAR"][0]
    stub.set_mode(by_key={eq_ref: "EICAR"})
    rq(eq_ref)
    run_now()
    check("9d a requeued filing that fails the same way again is noticed again (two CHARGE_FILING_FAILED notices, "
          "keyed by the deciding attempt row, never the clock)", filing(eq_ref)["status"] == "ANSWER_QUARANTINED"
          and len(notices("CHARGE_FILING_FAILED", eq_ref)) == 2, str(len(notices("CHARGE_FILING_FAILED", eq_ref))))

    # ------------------------------------------------------------------ 10. the record re-read on every claim
    print("\n== 10. the record re-read on every claim ==")

    def ep_row(code):
        rows = sql(cdb, "select id, payload, jurisdiction from master_records where master_type = 'FILING_ENDPOINT' "
                        "and record_key = ? and status = 'ACTIVE'", (code,), fetch=True)
        return rows[0] if rows else None

    pinned = fresh("FAIL500:1", "pinned")[0]
    pinned2 = fresh("FAIL500:1", "pinned-2")[0]
    run_now()
    plant_filing(pinned2, next_attempt_at="32503680000000")   # parked until 10e, so a slow pass cannot re-post it
    check("10a two filings pinned to SIR_MAIN by their first post (500 then retry)",
          filing(pinned)["endpointCode"] == "SIR_MAIN" and filing(pinned2)["endpointCode"] == "SIR_MAIN"
          and filing(pinned)["status"] == "PENDING", f"{filing(pinned)['status']} {filing(pinned)['endpointCode']}")
    approved("FILING_ENDPOINT", "SIR_TWO", ep_payload(stub.base + "/registry/second", "127.0.0.1", SIR))
    amb = fresh("REGISTERED", "ambiguous")[0]
    due_now(pinned)
    run_now()
    a = filing(amb)
    p_ = filing(pinned)
    check("10b two valid records cover the registry: an unpinned filing is HELD ENDPOINT_AMBIGUOUS, nothing sent",
          a["status"] == "HELD" and "ENDPOINT_AMBIGUOUS" in (a["lastReason"] or "") and not stub.received(key=amb),
          a["lastReason"])
    check("10c ...a pinned filing re-posts to ITS endpoint only: REGISTERED via SIR_MAIN",
          p_["status"] == "REGISTERED" and {r_["headers"].get("x-helix-endpoint") for r_ in stub.received(key=pinned)}
          == {"SIR_MAIN"}, f"{p_['status']} {p_['lastReason']}")
    sir2 = ep_row("SIR_TWO")
    sql(cdb, "update master_records set status = 'RETIRED' where id = ?", (sir2[0],))
    run_now()
    check("10d SIR_TWO retired: the held filing resolves to SIR_MAIN and is REGISTERED",
          filing(amb)["status"] == "REGISTERED", filing(amb)["lastReason"])
    main_ = ep_row("SIR_MAIN")
    main_pl = json.loads(main_[1])
    sql(cdb, "update master_records set payload = ? where id = ?", (json.dumps(dict(main_pl, enabled=False)), main_[0]))
    due_now(pinned2)
    run_now()
    x = filing(pinned2)
    check("10e the pinned record switched off (enabled false): HELD ENDPOINT_DISABLED, nothing sent",
          x["status"] == "HELD" and "ENDPOINT_DISABLED" in (x["lastReason"] or "")
          and len(stub.received(key=pinned2)) == 1, x["lastReason"])
    sql(cdb, "update master_records set payload = ? where id = ?", (json.dumps(dict(main_pl, ackMode="ASYNC")), main_[0]))
    run_now()
    x = filing(pinned2)
    check("10f the record's payload broken in the store (ackMode ASYNC): HELD RECORD_INVALID, never routed around",
          x["status"] == "HELD" and "RECORD_INVALID" in (x["lastReason"] or "") and len(stub.received(key=pinned2)) == 1,
          x["lastReason"])
    sql(cdb, "update master_records set payload = ?, jurisdiction = 'IN-RBI' where id = ?", (main_[1], main_[0]))
    run_now()
    x = filing(pinned2)
    check("10g the record stored with a jurisdiction: HELD RECORD_AMBIGUOUS", x["status"] == "HELD"
          and "RECORD_AMBIGUOUS" in (x["lastReason"] or "") and len(stub.received(key=pinned2)) == 1, x["lastReason"])
    sql(cdb, "update master_records set jurisdiction = NULL where id = ?", (main_[0],))
    run_now()
    check("10h the record restored: the held filing is REGISTERED", filing(pinned2)["status"] == "REGISTERED",
          filing(pinned2)["lastReason"])
    down = fresh("REGISTERED", "config down")[0]
    unavailable_before = len(by_type("CHARGE_FILING_REGISTRY_UNAVAILABLE"))
    stop_svc("config")
    st_run, _ = run_now()
    x = filing(down)
    st_cov, _ = coverage(A)
    st_prep, r_prep = prepare(A, C.free[0]["id"])
    start_svc("config")
    check("10i config down mid-pass: nothing sent, the filing unchanged (QUEUED), CHARGE_FILING_REGISTRY_UNAVAILABLE",
          x["status"] == "QUEUED" and not stub.received(key=down)
          and len(by_type("CHARGE_FILING_REGISTRY_UNAVAILABLE")) == unavailable_before + 1, f"{st_run} {x['status']}")
    check("10j ...coverage 502 and prepare 502 (CHARGE_FILING_RULES_UNAVAILABLE), never a guess", st_cov == 502
          and st_prep == 502 and "CHARGE_FILING_RULES_UNAVAILABLE" in msg(r_prep), f"{st_cov} {st_prep} {msg(r_prep)[:160]}")
    run_now()
    check("10k config back: delivered", filing(down)["status"] == "REGISTERED", filing(down)["lastReason"])

    # ------------------------------------------------------------------ 11. a lost answer
    print("\n== 11. a lost answer: decision killed during a slow post ==")
    main_ = ep_row("SIR_MAIN")
    slow_pl = dict(json.loads(main_[1]), timeoutMs=30000)
    approved("FILING_ENDPOINT", "SIR_MAIN", slow_pl)
    lost = fresh("SLOW:25000", "lost answer")[0]
    th = threading.Thread(target=run_now, daemon=True)
    th.start()
    t0 = time.time()
    while not stub.received(key=lost) and time.time() - t0 < 60:
        time.sleep(0.2)
    kill_svc("decision")
    start_svc("decision")
    x = filing(lost)
    check("11a decision killed while the post waited: the attempt row stays IN_FLIGHT",
          outcomes(x) == [(1, "IN_FLIGHT")], str(outcomes(x)))
    stub.set_mode(by_key={lost: "REGISTERED"})
    run_now()
    check("11b within the lease nothing is re-posted", len(stub.received(key=lost)) == 1 and outcomes(filing(lost))
          == [(1, "IN_FLIGHT")], str(outcomes(filing(lost))))
    due_now(lost)
    run_now()
    x = filing(lost)
    posts = stub.received(key=lost)
    check("11c the lease past: attempt 1 OUTCOME_UNKNOWN, posted again with the same key and bytes, REGISTERED",
          [o for _, o in outcomes(x)] == ["OUTCOME_UNKNOWN", "REGISTERED"] and x["status"] == "REGISTERED"
          and len(posts) == 2 and len({p["sha256"] for p in posts}) == 1, str(outcomes(x)))
    approved("FILING_ENDPOINT", "SIR_MAIN", dict(slow_pl, timeoutMs=2000))

    # ------------------------------------------------------------------ 12. the deadline
    print("\n== 12. the deadline ==")
    late_created = TODAY - datetime.timedelta(days=30)
    od = must(*prepare(A, C.free.pop(0)["id"], created=late_created), "prepare overdue")
    run_now()
    run_now()
    x = filing(od["reference"])
    check("12a a charge created 30 days ago, still PREPARED: OVERDUE with the days overdue, ONE CHARGE_FILING_OVERDUE "
          "notice across passes", x["deadline"]["state"] == "OVERDUE" and x["deadline"]["daysOverdue"] == 30 - RULE_DAYS
          and len(notices("CHARGE_FILING_OVERDUE", od["reference"])) == 1, H.canon(x["deadline"]))
    crd = filing(C.cr1)["deadline"]
    check("12b no rule for the companies registry: DEADLINE_NOT_GOVERNED, no due date, no work item",
          crd["basis"] == "DEADLINE_NOT_GOVERNED" and crd["dueDate"] is None and tasks_of(C.cr1) == [], H.canon(crd))
    approved("CHARGE_FILING_RULE", "SIR_IN_VEH", rule_payload(daysFromCreation=9, collateralTypes=["VEHICLE"]))
    vf = must(*prepare(A, vehicle["id"]), "prepare the vehicle")
    check("12c two rules cover the vehicle (17 and 9 days): RULE_AMBIGUOUS, no due date, never the shorter",
          vf["deadline"]["basis"] == "RULE_AMBIGUOUS" and vf["deadline"]["dueDate"] is None, H.canon(vf["deadline"]))
    lr, _ = fresh("REGISTERED", "registered late", created=late_created)
    run_now()
    st, cov = coverage(A)
    states = {l_["reference"]: l_["deadlineState"] for l_ in (cov or {}).get("filings") or []}
    check("12d delivered after its due date: REGISTERED_LATE", states.get(lr) == "REGISTERED_LATE", str(states.get(lr)))
    rr, _ = fresh("REJECTED", "rejected late", created=late_created)
    run_now()
    st, cov = coverage(A)
    states = {l_["reference"]: l_["deadlineState"] for l_ in (cov or {}).get("filings") or []}
    check("12e rejected by the registry and past due: still OVERDUE (the charge is not filed)",
          filing(rr)["status"] == "REJECTED_BY_REGISTRY" and states.get(rr) == "OVERDUE"
          and task_live((tasks_of(rr) or [None])[0]), str(states.get(rr)))
    run_now()
    check("12e ...ONE overdue notice across passes", len(notices("CHARGE_FILING_OVERDUE", rr)) == 1,
          str(len(notices("CHARGE_FILING_OVERDUE", rr))))
    st, req = d_call("GET", f"/api/charge-filings/required/{A}")
    lines = (req or {}).get("required") or []
    check("12f the required-filings read: every collateral a rule covers, with the latest filing's state or "
          "NOT_PREPARED", st == 200 and lines and {l_["state"] for l_ in lines} >= {"REGISTERED", "NOT_PREPARED"}
          and req.get("chargorLegalForm") == "PUBLIC_LTD", H.canon(req)[:400])

    # ------------------------------------------------------------------ 13. notices
    print("\n== 13. notices ==")
    one_each = {r_: len(notices("CHARGE_FILING_FAILED", r_)) for r_ in (modes["E400"][0], modes["REJECTED"][0], rr,
                                                                         C.failed)}
    check("13a one CHARGE_FILING_FAILED notice per failure state (REFUSED, REJECTED_BY_REGISTRY, FAILED; ANSWER_QUARANTINED in 9d)",
          all(v == 1 for v in one_each.values()), str(one_each))
    fails = notices("CHARGE_FILING_FAILED") + notices("CHARGE_FILING_OVERDUE")
    check("13b no applicant leg on any of them, and no chargor name in their variables",
          fails and all(n.get("applicant_outcome") in ("NOT_APPLICABLE", "NOT_STATED", "NOT_ROUTED")
                        and n.get("subject_ref") in str(n.get("vars")) for n in fails) and all(cpA["legalName"] not in str(n.get("vars")) for n in fails),
          str([(n.get("applicant_outcome")) for n in fails][:5]))
    seeded = [H.call(cfg, "GET", f"/api/masters/{t}/{k}")[0] for t in ("EMAIL_TEMPLATE", "NOTIFICATION_ROUTE")
              for k in ("CHARGE_FILING_FAILED", "CHARGE_FILING_OVERDUE")]
    check("13c the seeded templates and routes are in force", seeded == [200] * 4, str(seeded))

    # ------------------------------------------------------------------ 14. the safety contract
    print("\n== 14. the safety contract ==")
    AFTER = snapshot()
    errorish = [k for k, v in BEFORE.items() if k.split(":")[0] in ("exp", "ecl", "fig", "app", "col", "fac")
                and (v in ("null", "[]", "{}") or '"status":404' in v or '"error"' in v)]
    check("14a' the baselines are real reads, never two 404s or nulls compared", not errorish, str(errorish))
    moved = [k for k in BEFORE if BEFORE[k] != AFTER.get(k)]
    check("14a every figure of record byte-identical: applications, facilities, collaterals, decisions, CAD cases, "
          "rating / pricing / capital / spread / limits, exposures and ECL (deal C's collaterals and CAD case re-read after "
          "the suite's own asset-id rebind in 4c, with 4c' proving prepare wrote nothing to them)", not moved, str(moved))
    atts = by_type("CHARGE_FILING_ATTEMPTED")
    check("14b the sweep's events are SYSTEM as system.charge-filing; people's acts HUMAN",
          atts and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "system.charge-filing" for e in atts)
          and all(e.get("actorType") == "HUMAN" for e in by_type("CHARGE_FILING_PREPARED") + by_type(
              "CHARGE_FILING_APPROVED") + by_type("CHARGE_FILING_REQUEUED") + by_type("CHARGE_FILING_REJECTED")
              + by_type("CHARGE_FILING_WITHDRAWN")), str(atts[:1]))
    return C, stub


def main():
    print(f"== {NAME}: U4 lane a charge filing outbox (private stack) ==")
    bind, url_host = H.second_loopback()
    stub = FilingStub("127.0.0.1").start()
    outside = FilingStub(bind, url_host=url_host).start()
    per = {"decision": {"HELIX_FILING_EGRESS_ALLOWED_HOSTS": "127.0.0.1",
                        "HELIX_DECISION_CHARGE_FILING_SWEEP_INTERVAL_MS": "3600000"}}
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "limit", "workflow", "portfolio"],
                    {"HELIX_LLM_PROVIDER": "none"}, "charge-filing", per_service_env=per)
    stubs = [stub, outside]
    try:
        stack.start()
        C, stub2 = run(stack, stub, outside)
        stubs.append(stub2)
    except Abort as a:
        check(f"the suite ran to completion (aborted at: {a})", False, "")
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop(keep_data=os.environ.get("KEEP_DATA") == "1")
        for s in stubs:
            try:
                s.stop()
            except Exception:
                pass
    print(f"\n== {NAME}: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
