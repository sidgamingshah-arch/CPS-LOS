#!/usr/bin/env python3
"""
Roadmap D1 — the internal-rating-system adapter: a bank's own rating system (an "ICON"-style system) as the rating
OF RECORD when the jurisdiction's governed mode says so, with Helix's scorecard / model of record as the challenger.

    GET  /risk/api/risk/rating-system/mode?jurisdiction=      the governed RATING_SYSTEM_OF_RECORD mode + basis
    GET  /risk/api/risk/{ref}/external-rating/readiness       the system's mandatory inputs against CPS's records
    POST /risk/api/risk/{ref}/external-rating/request         the mapped outbound request (person-only)
    GET  /risk/api/risk/{ref}/external-rating/requests        the request / response log (who, when, sha256s)
    POST /risk/api/risk/external-rating/ingest                the system's inbound push (Envelope, idempotent)
    GET  /risk/api/risk/{ref}/rating-of-record                lane, flag, figures of record, challenger
    POST /risk/api/risk/{ref}/external-rating/authorisations  override / fallback proposal (maker)
    POST /risk/api/risk/external-rating/authorisations/{id}/decision   authorisation (checker, never the maker)
    GET  /risk/api/risk/external-ratings/migration            previous vs current external grade per obligor

The bank system is the CONTRACT STUB scripts/internal_rating_stub.py, started by this suite on an OS-assigned port and
reached through a suite-owned INTERNAL_RATING_SYSTEM record (its endpoint), never a fixed port.

Sections:
  0. governed masters: the payload gate refuses a bad mode / an unknown system / an off-ladder equivalence (400); the
     suite's system + field map are maker-checker records; IN-RBI is pointed at the suite's system while still
     INTERNAL_OF_RECORD (nothing moves)
  1. mandatory-field gating: an unspread deal is not ready (the missing labels named) and its request is 409
     RATING_REQUEST_INCOMPLETE; nothing is logged
  2. request + ingest (INTERNAL_OF_RECORD): X-Actor 400, an AI agent 403; the RM's request is RATED; the log holds the
     exact payload CPS sent (sha256 equal to what the stub received; fields mapped from CPS's records, not re-keyed);
     the grade is kept verbatim with its authored equivalence; Helix's rating, capital and pricing are BYTE-IDENTICAL
  3. idempotency: the same grade pushed again with the same key is a duplicate (no second row); an unknown request id
     is 409; a non-ladder grade is ingested UNMAPPED with a warning and is never of record
  4. the MODE SWITCH (maker-checker on RATING_SYSTEM_OF_RECORD) is the one act that moves the lane of record: the
     summary's rating becomes the external grade (flag EXTERNAL) with Helix's grade as challenger; Helix's own row and
     the stored capital / pricing are unchanged by the switch; a re-price prices on the external PD; the routing
     preview routes on the external grade
  5. override SoD: X-Actor 400, an AI agent 403, a short reason / an ungoverned reason code / an off-ladder grade 400,
     one pending proposal at a time 409; the maker, an RM and an AI agent cannot authorise (403); a credit officer
     authorises -> flag EXTERNAL_OVERRIDE, PD remapped through the PINNED RATING_PD_MAP; the case view, the memo figures
     package and the routed decision (finalGrade, routingBasis.ratingOfRecord, the override deviation) all show it
  6. grade migration: a fresh grade supersedes the override; previous vs current per obligor (UPGRADE, -1 notch, on
     the master ladder and on the system's own scale)
  7. fallback: in EXTERNAL_OF_RECORD with no external grade the summary's rating is null and pricing is 404 naming why;
     the system down is a 502 recorded SYSTEM_UNAVAILABLE; an OVERRIDE is 409 (nothing to override); a FALLBACK to
     Helix's confirmed grade authorised by a checker is on record flagged FALLBACK_INTERNAL; INSUFFICIENT_DATA is
     logged with the system's missing fields
  8. switching back to INTERNAL_OF_RECORD restores Helix's grade of record exactly; a re-price reproduces the
     original price
  9. safety contract + trail: Helix's rating rows are byte-identical from start to finish; the trail names the human
     request, the SYSTEM ingestion and the human authorisation. IN-RBI's original mode record is restored in `finally`.

Against HELIX_GW (default http://localhost:8080).
"""
import atexit
import datetime
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import internal_rating_stub as stub  # noqa: E402

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
SYS = f"E2E_IRS_{SUF}"
JUR = "IN-RBI"
NAME = "e2e_external_rating_adapter"


def call(method, path, body=None, actor="rm.user", timeout=90, base=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request((base or GW) + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}
    except Exception as e:
        return 0, {"error": str(e)}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:900]}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:900]}")
        print(f"== {NAME}: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def q(s):
    return urllib.parse.quote(str(s), safe="")


# ------------------------------------------------------------------ governed masters

def master(type_, key):
    st, rec = call("GET", f"/config/api/masters/{type_}/{q(key)}", actor=None)
    return rec if st == 200 else None


def author(type_, key, payload, maker="ira.maker.cfg", checker="ira.checker.cfg", expect=200):
    st, rec = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                   actor=maker)
    if expect != 200:
        return st, rec
    rec = must(st, rec, f"submit {type_}/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=checker)
    return st, must(st, ap, f"approve {type_}/{key}")


def seed_actor(key, display, roles):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ACTOR_ROLE {key}")


def mode_now():
    st, m = call("GET", f"/risk/api/risk/rating-system/mode?jurisdiction={JUR}", actor=None)
    return m if st == 200 else {}


def wait_mode(mode, system):
    for _ in range(30):
        m = mode_now()
        if m.get("mode") == mode and m.get("systemCode") == system and m.get("basis") == "MASTER":
            return m
        time.sleep(0.5)
    return mode_now()


ORIGINAL_MODE = master("RATING_SYSTEM_OF_RECORD", JUR)
RESTORED = [False]


def restore_mode():
    if RESTORED[0] or not ORIGINAL_MODE:
        return
    RESTORED[0] = True
    cur = master("RATING_SYSTEM_OF_RECORD", JUR) or {}
    if canon(cur.get("payload")) == canon(ORIGINAL_MODE.get("payload")):
        return
    st, rec = call("POST", "/config/api/masters/RATING_SYSTEM_OF_RECORD",
                   {"recordKey": JUR, "jurisdiction": None, "payload": ORIGINAL_MODE["payload"],
                    "comment": f"{NAME}: restore the original mode"}, actor="ira.maker.cfg")
    if st == 200:
        call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="ira.checker.cfg")


atexit.register(restore_mode)


# ------------------------------------------------------------------ deal fixtures

def line(v):
    return {"value": v, "sourceDocument": "irs.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SPREAD = {"periods": [
    per("FY2024", 4.0e9, 2.4e9, 0.65e9, 0.10e9, 5.0e9, 2.2e9, 0.6e9, 1.2e9, 0.40e9, 0.9e9, 2.5e9, 0.75e9),
    per("FY2023", 3.6e9, 2.2e9, 0.62e9, 0.11e9, 4.6e9, 2.0e9, 0.5e9, 1.2e9, 0.42e9, 0.95e9, 2.2e9, 0.68e9)]}
N = [0]


def counterparty(tag):
    N[0] += 1
    body = {"legalName": f"IRS {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"IRS{tag}{SUF}{N[0]}",
            "jurisdiction": JUR, "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False}
    st, cp = call("POST", "/counterparty/api/counterparties", body, actor="rm.user")
    return must(st, cp, f"counterparty {tag}")


def application(cp, amount=60_000_000):
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": amount,
            "currency": "INR", "tenorMonths": 48, "purpose": "capex", "collateralType": "CASH",
            "collateralValue": amount, "secured": True}
    st, app = call("POST", "/origination/api/applications", body, actor="rm.user")
    return must(st, app, f"application for {cp['reference']}")["reference"]


def spread_and_rate(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"), f"spread {ref}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"spread confirm {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def helix_row(ref):
    st, r = call("GET", f"/risk/api/risk/{ref}/rating", actor=None)
    return r if st == 200 else None


def summary(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}", actor=None)
    return s if st == 200 else {}


def plan(ref, answer):
    stub_call("POST", "/control/answer", {"applicationReference": ref, "answer": answer})


def stub_call(method, path, body=None):
    return call(method, path, body, actor=None, base=STUB)


def request(ref, actor):
    return call("POST", f"/risk/api/risk/{ref}/external-rating/request", actor=actor)


def externals(ref):
    st, rows = call("GET", f"/risk/api/risk/{ref}/external-ratings", actor=None)
    return rows if st == 200 and isinstance(rows, list) else []


def requests_log(ref):
    st, rows = call("GET", f"/risk/api/risk/{ref}/external-rating/requests", actor=None)
    return rows if st == 200 and isinstance(rows, list) else []


def of_record(ref):
    st, o = call("GET", f"/risk/api/risk/{ref}/rating-of-record", actor=None)
    return o if st == 200 else {}


def propose(ref, body, actor):
    return call("POST", f"/risk/api/risk/{ref}/external-rating/authorisations", body, actor=actor)


def decide(aid, approve, actor, note="reviewed"):
    return call("POST", f"/risk/api/risk/external-rating/authorisations/{aid}/decision",
                {"approve": approve, "note": note}, actor=actor)


def push(ref, key, payload, actor="system.bank-irs"):
    env = {"source": "INTERNAL_RATING_SYSTEM", "vendor": SYS, "idempotencyKey": key, "payloadVersion": "1.0",
           "payload": dict({"systemCode": SYS, "applicationReference": ref}, **payload)}
    return call("POST", "/risk/api/risk/external-rating/ingest", env, actor=actor)


def trail(ref):
    st, rows = call("GET", f"/risk/api/audit/subject?type=Application&id={q(ref)}", actor=None)
    return rows if st == 200 and isinstance(rows, list) else []


# ================================================================================================== run
STUB_SRV, STUB_PORT = stub.serve(0)
STUB = f"http://127.0.0.1:{STUB_PORT}"
atexit.register(STUB_SRV.shutdown)
print(f"   contract stub on {STUB} (OS-assigned)")
if not ORIGINAL_MODE:
    print(f"  ERROR RATING_SYSTEM_OF_RECORD/{JUR} is not seeded (config-service lacks the D1 seeder)")
    print(f"== {NAME}: {PASS} passed, {FAIL + 1} failed ==")
    sys.exit(1)

MAKER, CHECKER, RM, AI = f"ira.maker{SUF}", f"ira.checker{SUF}", f"ira.rm{SUF}", f"ira.ai{SUF}"
try:
    print("== 0. governed masters (payload gate, the suite's system, IN-RBI pointed at it while INTERNAL) ==")
    for key, disp, roles in ((MAKER, "IRS override maker (D1 suite)", ["ANALYST"]),
                             (CHECKER, "IRS override authoriser (D1 suite)", ["CREDIT_OFFICER"]),
                             (RM, "IRS requesting RM (D1 suite)", ["RM"]),
                             (AI, "AI agent holding credit roles (D1 suite)", ["AI_AGENT", "CREDIT_OFFICER", "RM"])):
        seed_actor(key, disp, roles)
    call("POST", "/risk/api/governance/rbac/cache/invalidate", actor="config.admin")

    st, b = author("RATING_SYSTEM_OF_RECORD", f"E2E-{SUF}", {"mode": "SOMETIMES"}, expect=400)
    check("a mode other than INTERNAL_OF_RECORD / EXTERNAL_OF_RECORD is refused 400", st == 400, f"{st} {msg(b)}")
    st, b = author("RATING_SYSTEM_OF_RECORD", f"E2E-{SUF}", {"mode": "EXTERNAL_OF_RECORD", "systemCode": "NOPE"},
                   expect=400)
    check("EXTERNAL_OF_RECORD naming no defined rating system is refused 400", st == 400 and "NOPE" in msg(b),
          f"{st} {msg(b)}")
    seeded_sys = master("INTERNAL_RATING_SYSTEM", "BANK_IRS")
    seeded_map = master("INTERNAL_RATING_FIELD_MAP", "BANK_IRS")
    check("the generic system (BANK_IRS) and its field map are seeded, the system not connected (blank endpoint)",
          seeded_sys and seeded_map and not (seeded_sys["payload"].get("endpoint") or "")
          and seeded_sys["payload"].get("gradeEquivalence", {}).get("IRS6") == "B",
          (seeded_sys or {}).get("payload"))
    bad = dict(seeded_sys["payload"], gradeEquivalence={"IRS1": "ZZZ"})
    st, b = author("INTERNAL_RATING_SYSTEM", SYS, bad, expect=400)
    check("an equivalence onto a grade off the master ladder is refused 400", st == 400 and "ZZZ" in msg(b),
          f"{st} {msg(b)}")
    sys_payload = dict(seeded_sys["payload"], name=f"Suite contract stub {SUF}", endpoint=STUB, timeoutMs=4000)
    author("INTERNAL_RATING_SYSTEM", SYS, sys_payload)
    author("INTERNAL_RATING_FIELD_MAP", SYS, dict(seeded_map["payload"], systemCode=SYS))
    author("RATING_SYSTEM_OF_RECORD", JUR, {"mode": "INTERNAL_OF_RECORD", "systemCode": SYS,
                                            "description": f"{NAME}: the suite's system, still INTERNAL"})
    m = wait_mode("INTERNAL_OF_RECORD", SYS)
    check("IN-RBI names the suite's system and stays INTERNAL_OF_RECORD (basis MASTER)",
          m.get("mode") == "INTERNAL_OF_RECORD" and m.get("systemCode") == SYS and m.get("basis") == "MASTER", m)

    print("\n== 1. mandatory-field gating ==")
    cpA = counterparty("A")
    A = application(cpA)
    st, rd = call("GET", f"/risk/api/risk/{A}/external-rating/readiness", actor=None)
    rd = must(st, rd, "readiness of an unspread deal")
    missing = rd.get("missingMandatory") or []
    check("an unspread deal is not ready: the spread of record and its financials are named as missing",
          rd.get("ready") is False and "Spread of record confirmed" in missing and "Revenue" in missing
          and "EBITDA" in missing and "Legal name" not in missing, missing)
    st, b = request(A, RM)
    check("its request is 409 RATING_REQUEST_INCOMPLETE naming the missing inputs, and nothing is logged",
          st == 409 and "RATING_REQUEST_INCOMPLETE" in msg(b) and "Revenue" in msg(b) and not requests_log(A),
          f"{st} {msg(b)}")

    print("\n== 2. request + ingest while INTERNAL_OF_RECORD (nothing authoritative moves) ==")
    spread_and_rate(A)
    H0 = helix_row(A)
    S0 = summary(A)
    PR0 = S0.get("pricing")
    check("Helix's own rating is confirmed and of record (lane INTERNAL)",
          H0 and H0.get("confirmed") and (S0.get("ratingOfRecord") or {}).get("lane") == "INTERNAL"
          and canon(S0.get("rating")) == canon(H0), S0.get("ratingOfRecord"))
    st, rd = call("GET", f"/risk/api/risk/{A}/external-rating/readiness", actor=None)
    rd = must(st, rd, "readiness of a spread deal")
    check("the spread deal is ready; the request data is mapped from CPS's records (counterparty master, spread)",
          rd.get("ready") is True and rd["data"]["obligor"]["legalName"] == cpA["legalName"]
          and rd["data"]["obligor"]["registrationNo"] == cpA["registrationNo"]
          and rd["data"]["financials"]["spreadConfirmed"] is True and rd.get("connected") is True
          and rd.get("endpointAllowed") is True, {k: rd.get(k) for k in ("ready", "missingMandatory", "connected")})
    st, b = request(A, None)
    check("a request with no X-Actor is 400, never a defaulted person", st == 400, f"{st} {msg(b)}")
    st, b = request(A, AI)
    check("an AI agent cannot send a rating request even holding RM (403)", st == 403, f"{st} {msg(b)}")
    plan(A, {"status": "RATED", "grade": "IRS6", "pd": 0.035, "rationale": "Leverage above peer; thin coverage.",
             "approvalStatus": "APPROVED", "approvedBy": "irs.approver.one"})
    st, r1 = request(A, RM)
    r1 = must(st, r1, "the RM's rating request")
    check("the request is RATED and its grade ingested through the canonical path",
          r1.get("status") == "RATED" and (r1.get("ingestion") or {}).get("accepted") is True
          and r1.get("externalRatingId"), r1)
    log = requests_log(A)
    got = [x for x in stub_call("GET", "/requests")[1] if x.get("applicationReference") == A]
    check("the log holds who sent it, when, and the sha256 of the exact bytes the system received",
          log and log[0]["requestedBy"] == RM and log[0]["requestedAt"] and got
          and log[0]["payloadSha256"] == got[-1]["sha256"] and log[0]["responseSha256"]
          and log[0]["responseHttpStatus"] == 200, (log[:1], got[-1:]))
    sent = json.loads(log[0]["payload"]) if log else {}
    check("the payload sent is the governed mapping of CPS's records (no field re-keyed)",
          sent.get("contract") == "helix.internal-rating.request/1" and sent.get("systemCode") == SYS
          and sent.get("data", {}).get("obligor", {}).get("legalName") == cpA["legalName"]
          and sent.get("data", {}).get("deal", {}).get("applicationReference") == A
          and isinstance(sent.get("data", {}).get("financials", {}).get("revenue"), (int, float)), sent.get("data"))
    ext = externals(A)
    check("the grade is kept verbatim (IRS6), mapped by the authored equivalence (B), PD from the system, Helix's"
          " grade recorded as the challenger",
          ext and ext[0]["systemGrade"] == "IRS6" and ext[0]["mappedGrade"] == "B" and ext[0]["pd"] == 0.035
          and ext[0]["pdSource"] == "EXTERNAL_SYSTEM" and ext[0]["challengerGrade"] == H0["finalGrade"]
          and ext[0]["status"] == "CURRENT" and ext[0]["pdPackCode"], ext[:1])
    S1 = summary(A)
    check("INTERNAL_OF_RECORD: the summary's rating, capital and pricing are BYTE-IDENTICAL; the external grade is a"
          " reference only",
          canon(S1.get("rating")) == canon(S0.get("rating")) and canon(S1.get("pricing")) == canon(PR0)
          and canon(S1.get("capital")) == canon(S0.get("capital"))
          and (S1.get("ratingOfRecord") or {}).get("other", {}).get("systemGrade") == "IRS6"
          and (S1.get("ratingOfRecord") or {}).get("other", {}).get("role") == "REFERENCE", S1.get("ratingOfRecord"))

    print("\n== 3. idempotency and the UNMAPPED guard ==")
    key1 = ext[0]["idempotencyKey"]
    st, dup = push(A, key1, {"externalRef": ext[0]["externalRef"], "grade": "IRS6", "pd": 0.035})
    check("the same grade pushed again under the same key is an idempotent duplicate (no second row)",
          st == 200 and dup.get("duplicate") is True and len(externals(A)) == 1, f"{st} {dup}")
    st, b = push(A, f"{SYS}:unknown-{SUF}", {"externalRef": "X-1", "grade": "IRS5", "requestId": "IRQ-not-sent"})
    check("a push naming a request CPS never sent is 409 UNKNOWN_RATING_REQUEST", st == 409
          and "UNKNOWN_RATING_REQUEST" in msg(b), f"{st} {msg(b)}")
    st, b = push(A, f"{SYS}:nopd-{SUF}", {"externalRef": "X-2", "grade": "IRS5", "pd": 1.7})
    check("a PD outside (0, 1) is refused 400 and nothing is stored", st == 400 and len(externals(A)) == 1,
          f"{st} {msg(b)}")

    print("\n== 4. the mode switch moves the lane of record (and nothing else does) ==")
    PRICE_INTERNAL = summary(A).get("pricing")
    author("RATING_SYSTEM_OF_RECORD", JUR, {"mode": "EXTERNAL_OF_RECORD", "systemCode": SYS,
                                            "description": f"{NAME}: transient switch"})
    m = wait_mode("EXTERNAL_OF_RECORD", SYS)
    check("the governed mode now reads EXTERNAL_OF_RECORD (maker-checker on RATING_SYSTEM_OF_RECORD)",
          m.get("mode") == "EXTERNAL_OF_RECORD" and m.get("basis") == "MASTER", m)
    S2 = summary(A)
    r2 = S2.get("rating") or {}
    oor = S2.get("ratingOfRecord") or {}
    check("the summary's rating of record is the external grade B (flag EXTERNAL), PD the system's own",
          r2.get("finalGrade") == "B" and r2.get("pd") == 0.035 and r2.get("confirmed") is True
          and oor.get("lane") == "EXTERNAL" and oor.get("flag") == "EXTERNAL"
          and (r2.get("scoreBreakdown") or {}).get("systemGrade") == "IRS6", (r2, oor))
    check("Helix's own grade is shown as the challenger, and its row is byte-identical",
          oor.get("other", {}).get("role") == "CHALLENGER" and oor["other"].get("finalGrade") == H0["finalGrade"]
          and canon(helix_row(A)) == canon(H0), oor.get("other"))
    check("the switch rewrote no stored figure: the pricing and capital of record are unchanged until re-run",
          canon(S2.get("pricing")) == canon(PRICE_INTERNAL) and canon(S2.get("capital")) == canon(S0.get("capital")))
    must(*call("POST", f"/risk/api/risk/{A}/capital", actor="credit.ops"), "capital on the external grade")
    st, p2 = call("POST", f"/risk/api/risk/{A}/pricing", actor="rm.user")
    p2 = must(st, p2, "re-price on the external grade")
    basis = (p2.get("detail") or {}).get("ratingOfRecord") or {}
    check("a re-price prices on the external grade of record (detail.ratingOfRecord: EXTERNAL, B, PD 0.035)",
          basis.get("lane") == "EXTERNAL" and basis.get("finalGrade") == "B" and basis.get("pd") == 0.035
          and p2.get("recommendedRate") != PRICE_INTERNAL.get("recommendedRate"), basis)
    st, pv = call("GET", f"/decision/api/decisions/{A}/exposure-norms", actor=None)
    check("the routing preview routes on the external grade", st == 200 and pv.get("routedOnGrade") == "B"
          and (pv.get("ratingOfRecord") or {}).get("lane") == "EXTERNAL", f"{st} {msg(pv)[:300]}")

    print("\n== 5. override: documented reason, named authoriser, maker != checker ==")
    OV = {"kind": "OVERRIDE", "proposedGrade": "BB", "reasonCode": "GROUP_OR_PARENT_SUPPORT",
          "reason": "Parent guarantee executed after the system's run; the system had no record of it."}
    st, b = propose(A, OV, None)
    check("a proposal with no X-Actor is 400", st == 400, f"{st} {msg(b)}")
    st, b = propose(A, OV, AI)
    check("an AI agent cannot propose an override (403)", st == 403, f"{st} {msg(b)}")
    st, b = propose(A, dict(OV, reason="too short"), MAKER)
    check("a reason under 15 characters is 400", st == 400, f"{st} {msg(b)}")
    st, b = propose(A, dict(OV, reasonCode="BECAUSE"), MAKER)
    check("a reason code the system's record does not govern is 400 naming the governed codes",
          st == 400 and "GROUP_OR_PARENT_SUPPORT" in msg(b), f"{st} {msg(b)}")
    st, b = propose(A, dict(OV, proposedGrade="BB+"), MAKER)
    check("an override grade off the master ladder is 400", st == 400, f"{st} {msg(b)}")
    st, ov = propose(A, OV, MAKER)
    ov = must(st, ov, "the maker's override proposal")
    check("the proposal is PROPOSED, its PD remapped through the external grade's PINNED RATING_PD_MAP",
          ov.get("status") == "PROPOSED" and ov.get("grade") == "BB" and str(ov.get("pdSource")).startswith("PINNED"),
          ov)
    check("a proposal moves nothing: the rating of record is still the external B",
          (summary(A).get("rating") or {}).get("finalGrade") == "B")
    st, b = propose(A, OV, MAKER)
    check("one pending proposal at a time (409 EXTERNAL_RATING_AUTHORISATION_PENDING naming it)",
          st == 409 and "PENDING" in msg(b) and f"#{ov['id']}" in msg(b), f"{st} {msg(b)}")
    st, b = decide(ov["id"], True, MAKER)
    check("the maker cannot authorise their own override (403)", st == 403, f"{st} {msg(b)}")
    st, b = decide(ov["id"], True, RM)
    check("an RM (no authorise role) cannot authorise it (403)", st == 403, f"{st} {msg(b)}")
    st, b = decide(ov["id"], True, AI)
    check("an AI agent cannot authorise it even holding CREDIT_OFFICER (403)", st == 403, f"{st} {msg(b)}")
    st, b = decide(ov["id"], None, CHECKER)
    check("a decision must say approve true / false (400)", st == 400, f"{st} {msg(b)}")
    st, au = decide(ov["id"], True, CHECKER, note="guarantee seen")
    au = must(st, au, "the checker authorises")
    st, pdmap = call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=RATING_PD_MAP", actor=None)
    S3 = summary(A)
    r3 = S3.get("rating") or {}
    check("authorised by the checker: the rating of record is BB, flagged EXTERNAL_OVERRIDE, overridden",
          au.get("status") == "AUTHORISED" and au.get("decidedBy") == CHECKER and r3.get("finalGrade") == "BB"
          and r3.get("modelGrade") == "B" and r3.get("overridden") is True
          and (S3.get("ratingOfRecord") or {}).get("flag") == "EXTERNAL_OVERRIDE"
          and r3.get("confirmedBy") == CHECKER, (au, r3.get("finalGrade"), S3.get("ratingOfRecord")))
    check("its PD is the pinned pack's BB PD", st == 200 and r3.get("pd") == (pdmap.get("payload") or {}).get("BB"),
          (r3.get("pd"), (pdmap or {}).get("payload", {}).get("BB")))
    st, cv = call("GET", f"/decision/api/case/{A}", actor=None)
    cvr = ((cv or {}).get("rating") or {}).get("facts") or {}
    check("the case view's rating section quotes the override (finalGrade BB, flag EXTERNAL_OVERRIDE)",
          st == 200 and cvr.get("finalGrade") == "BB" and (cvr.get("ratingOfRecord") or {}).get("flag")
          == "EXTERNAL_OVERRIDE", cvr)
    st, pk = call("GET", f"/decision/api/aicam/applications/{A}/figures-package", actor=None)
    figs = {f["key"]: f for f in ((pk or {}).get("pkg") or {}).get("figures", [])} if st == 200 else {}
    check("the memo figures package carries the flag, the system's grade and who authorised it",
          figs.get("rating.ofRecordFlag", {}).get("value") == "EXTERNAL_OVERRIDE"
          and figs.get("rating.systemGrade", {}).get("value") == "IRS6"
          and figs.get("rating.authorisedBy", {}).get("value") == CHECKER
          and figs.get("rating.finalGrade", {}).get("value") == "BB", f"{st} {sorted(figs)[:40]}")
    must(*call("POST", f"/risk/api/risk/{A}/capital", actor="credit.ops"), "capital on the override")
    must(*call("POST", f"/risk/api/risk/{A}/pricing", actor="rm.user"), "pricing on the override")
    st, dec = call("POST", f"/decision/api/decisions/{A}/route", actor="credit.ops")
    if st == 200:
        rb = dec.get("routingBasis") or {}
        check("the routed decision records the external override: finalGrade BB, routingBasis.ratingOfRecord,"
              " the override deviation",
              dec.get("finalGrade") == "BB" and (rb.get("ratingOfRecord") or {}).get("flag") == "EXTERNAL_OVERRIDE"
              and any("overridden" in d for d in dec.get("deviations") or []), (dec.get("finalGrade"), rb.get(
                  "ratingOfRecord"), dec.get("deviations")))
    else:
        check("the deal routes on the external override", False, f"{st} {msg(dec)}")

    print("\n== 6. grade migration (a fresh grade supersedes the override) ==")
    plan(A, {"status": "RATED", "grade": "IRS5", "pd": 0.012, "approvalStatus": "APPROVED",
             "rationale": "Guarantee now captured in the system."})
    st, r2req = request(A, RM)
    must(st, r2req, "the second rating request")
    S4 = summary(A)
    auths = of_record(A).get("authorisations") or []
    check("the fresh grade IRS5 (BB) is of record (flag EXTERNAL); the override is SUPERSEDED",
          (S4.get("rating") or {}).get("finalGrade") == "BB" and (S4.get("ratingOfRecord") or {}).get("flag")
          == "EXTERNAL" and (S4.get("rating") or {}).get("pd") == 0.012
          and any(a["id"] == ov["id"] and a["status"] == "SUPERSEDED" for a in auths), (S4.get("ratingOfRecord"),
                                                                                       auths[:2]))
    st, mig = call("GET", f"/risk/api/risk/external-ratings/migration?counterpartyRef={q(cpA['reference'])}",
                   actor=None)
    ob = ((mig or {}).get("obligors") or [{}])[0]
    check("migration: previous IRS6 (B) -> current IRS5 (BB), UPGRADE by 1 notch on the ladder and the system scale",
          st == 200 and ob.get("previous", {}).get("systemGrade") == "IRS6"
          and ob.get("current", {}).get("systemGrade") == "IRS5" and ob.get("direction") == "UPGRADE"
          and ob.get("notches") == -1 and ob.get("systemScaleNotches") == -1, ob)
    st, un = push(A, f"{SYS}:nr-{SUF}", {"externalRef": f"NR-{SUF}", "grade": "IRS-NR", "rationale": "not rated"})
    check("a grade with no authored equivalence is ingested UNMAPPED with a warning",
          st == 200 and un.get("accepted") and any("UNMAPPED" in w for w in un.get("warnings") or []), f"{st} {un}")
    check("an UNMAPPED grade is never of record: IRS5 (BB) stays",
          (summary(A).get("rating") or {}).get("finalGrade") == "BB"
          and externals(A)[0]["status"] == "UNMAPPED")
    st, mig = call("GET", f"/risk/api/risk/external-ratings/migration?counterpartyRef={q(cpA['reference'])}",
                   actor=None)
    ob = ((mig or {}).get("obligors") or [{}])[0]
    check("migration against an UNMAPPED grade is NOT_COMPARABLE (no notch is invented)",
          ob.get("direction") == "NOT_COMPARABLE" and ob.get("notches") is None, ob)

    print("\n== 7. fallback when the system cannot rate ==")
    cpB = counterparty("B")
    B = application(cpB)
    must(*call("POST", f"/origination/api/applications/{B}/spread", SPREAD, actor="analyst.user"), "spread B")
    must(*call("POST", f"/origination/api/applications/{B}/spread/confirm", actor="credit.officer"), "confirm B")
    must(*call("POST", f"/risk/api/risk/{B}/rate", actor="analyst.user"), "rate B")
    call("POST", f"/risk/api/risk/{B}/rating/confirm", actor="credit.officer")
    HB = helix_row(B)
    SB = summary(B)
    check("EXTERNAL_OF_RECORD with no external grade: the summary's rating is null, the reason stated",
          SB.get("rating") is None and "No external rating of record" in str((SB.get("ratingOfRecord") or {})
                                                                             .get("noneReason")), SB.get("ratingOfRecord"))
    st, b = call("POST", f"/risk/api/risk/{B}/capital", actor="credit.ops")
    check("capital has no rating of record to compute on (404 naming why)", st == 404
          and "No external rating of record" in msg(b), f"{st} {msg(b)}")
    stub_call("POST", "/control/down", {"down": True})
    st, b = request(B, RM)
    stub_call("POST", "/control/down", {"down": False})
    lg = requests_log(B)
    check("the system down is 502 RATING_SYSTEM_UNAVAILABLE, the request logged SYSTEM_UNAVAILABLE",
          st == 502 and "RATING_SYSTEM_UNAVAILABLE" in msg(b) and lg and lg[0]["status"] == "SYSTEM_UNAVAILABLE",
          f"{st} {msg(b)} {lg[:1]}")
    st, b = propose(B, OV, MAKER)
    check("an OVERRIDE with no external grade on record is 409 NO_EXTERNAL_GRADE", st == 409
          and "NO_EXTERNAL_GRADE" in msg(b), f"{st} {msg(b)}")
    FB = {"kind": "FALLBACK", "reasonCode": "SYSTEM_UNAVAILABLE",
          "reason": "The bank rating system is down for the quarter-end batch; Helix's confirmed grade is used."}
    st, fb = propose(B, FB, MAKER)
    fb = must(st, fb, "the fallback proposal")
    st, b = decide(fb["id"], True, MAKER)
    check("the fallback's maker cannot authorise it (403)", st == 403, f"{st} {msg(b)}")
    st, fa = decide(fb["id"], True, CHECKER)
    must(st, fa, "the checker authorises the fallback")
    SB2 = summary(B)
    check("authorised: Helix's confirmed grade is on record flagged FALLBACK_INTERNAL",
          (SB2.get("rating") or {}).get("finalGrade") == HB["finalGrade"] and (SB2.get("rating") or {}).get("pd")
          == HB["pd"] and (SB2.get("ratingOfRecord") or {}).get("flag") == "FALLBACK_INTERNAL", SB2.get("ratingOfRecord"))
    plan(B, {"status": "INSUFFICIENT_DATA", "missingFields": ["audited FY2025 statements"]})
    st, ins = request(B, RM)
    check("INSUFFICIENT_DATA is logged with the system's missing fields; the fallback stays on record",
          st == 200 and ins.get("status") == "INSUFFICIENT_DATA" and "audited FY2025" in str(ins.get("errorText"))
          and (summary(B).get("ratingOfRecord") or {}).get("flag") == "FALLBACK_INTERNAL", f"{st} {ins}")

    print("\n== 8. switching back restores Helix's rating of record ==")
    author("RATING_SYSTEM_OF_RECORD", JUR, ORIGINAL_MODE["payload"])
    RESTORED[0] = True
    m = wait_mode(ORIGINAL_MODE["payload"].get("mode"), ORIGINAL_MODE["payload"].get("systemCode"))
    check("IN-RBI is back on its original mode (INTERNAL_OF_RECORD)", m.get("mode") == "INTERNAL_OF_RECORD", m)
    S5 = summary(A)
    check("Helix's own rating row is of record again, byte-identical to before the suite",
          canon(S5.get("rating")) == canon(H0) and (S5.get("ratingOfRecord") or {}).get("lane") == "INTERNAL",
          S5.get("ratingOfRecord"))
    must(*call("POST", f"/risk/api/risk/{A}/capital", actor="credit.ops"), "capital back on Helix's grade")
    st, p5 = call("POST", f"/risk/api/risk/{A}/pricing", actor="rm.user")
    p5 = must(st, p5, "re-price back on Helix's grade")
    check("the re-price reproduces the original internal price and carries no external basis",
          p5.get("recommendedRate") == PRICE_INTERNAL.get("recommendedRate")
          and p5.get("raroc") == PRICE_INTERNAL.get("raroc") and "ratingOfRecord" not in (p5.get("detail") or {}),
          (p5.get("recommendedRate"), PRICE_INTERNAL.get("recommendedRate")))
    check("deal B: Helix's row is of record again (the fallback is moot in INTERNAL_OF_RECORD)",
          canon(summary(B).get("rating")) == canon(HB))

    print("\n== 9. safety contract and trail ==")
    check("Helix's rating rows are byte-identical from start to finish (A and B)",
          canon(helix_row(A)) == canon(H0) and canon(helix_row(B)) == canon(HB))
    tr = trail(A)
    ev = {e.get("eventType"): e for e in tr}
    check("the trail names the human request, the SYSTEM ingestion and the human authorisation",
          ev.get("EXTERNAL_RATING_REQUESTED", {}).get("actorType") == "HUMAN"
          and ev.get("EXTERNAL_RATING_REQUESTED", {}).get("actor") == RM
          and ev.get("EXTERNAL_RATING_INGESTED", {}).get("actorType") == "SYSTEM"
          and ev.get("EXTERNAL_RATING_OVERRIDE_AUTHORISED", {}).get("actor") == CHECKER,
          sorted(ev)[:30])
finally:
    restore_mode()
    m = wait_mode((ORIGINAL_MODE or {}).get("payload", {}).get("mode"),
                  (ORIGINAL_MODE or {}).get("payload", {}).get("systemCode"))
    check("finally: IN-RBI's RATING_SYSTEM_OF_RECORD is its original record",
          m.get("mode") == (ORIGINAL_MODE or {}).get("payload", {}).get("mode"), m)

print(f"\n== {NAME}: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
