#!/usr/bin/env python3
"""
Roadmap D2 — the core-banking ACCOUNT-CONDUCT feed: governed conduct metrics per obligor / account / period, through
the canonical Envelope -> Connector -> IngestionGuard path (the extension of the core-banking -> exposure adapter),
read per obligor by portfolio-service, feeding the early-warning agent and the credit memo.

    GET  /portfolio/api/portfolio/conduct/metrics                  the governed ACCOUNT_CONDUCT_METRIC definitions
    POST /portfolio/api/portfolio/conduct/ingest/core-banking      Envelope<RawAccountConductFeed>, idempotent
    GET  /portfolio/api/portfolio/conduct/obligors/{counterparty}  every account / period, verbatim; stated:false
    POST /portfolio/api/portfolio/exposures/{ref}/ews/scan         EWS_TRIGGER records naming a conductMetric
    GET  /decision/api/aicam/applications/{ref}/figures-package    cps.account_conduct (the memo's conduct section)

Sections:
  0. definitions: the fifteen governed metrics with their units; the payload gate refuses an EWS_TRIGGER on an
     undefined metric and a metric with an unknown unit (400)
  1. ingestion gating: X-Actor 400, a foreign source 400, no key 400, an UNGOVERNED metric code 400 naming it with
     nothing stored, a CODE value outside its allowed list 400, a negative / fractional count 400
  2. ingestion: month 1 accepted; the same key again is an idempotent duplicate (no new value); the conduct key is
     namespaced so the existing position feed's key space is untouched (the same key on the position feed is its own
     delivery); month 2 with deteriorated conduct carries the "above 100%" warning; a re-delivery of month 2 under a
     new key RESTATES the earlier values (both kept, the read shows the restated one)
  3. the read: per account and period, every value verbatim with the governed unit (currency on AMOUNT metrics only);
     "latest" is each account's latest period; an obligor with no delivery is stated:false with the reason, never 0
  4. EWS: a scan of the booked exposure raises CONDUCT_* signals for the EWS_TRIGGER records that name a delivered
     metric (red HIGH / amber MEDIUM, rationale quoting the value, the account, the period and the delivery key);
     a metric not delivered raises nothing; a maker-checker edit of the trigger moves the band on the next scan;
     an obligor with no conduct gets no conduct signal
  5. memo: the figures package carries cps.account_conduct (replacing the template's account-conduct section), each
     cell equal to the live read at its endpoint + pointer; the obligor with no conduct reads "not stated" with the
     read's own reason
  6. safety contract: the rating / pricing of record and the booked exposure (EAD, PD, grade, DPD) are byte-identical
     across every ingestion and scan; ACCOUNT_CONDUCT_INGESTED is on the trail (SYSTEM)

Against HELIX_GW (default http://localhost:8080). Restores the EWS trigger it edits in `finally`.
"""
import atexit
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
NAME = "e2e_account_conduct"
FEEDER = "system.core-banking"
CONDUCT = "/portfolio/api/portfolio/conduct"


def call(method, path, body=None, actor="rm.user", timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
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


def pointer(doc, ptr):
    cur = doc
    for part in [p for p in ptr.split("/") if p]:
        cur = cur[int(part)] if isinstance(cur, list) else (cur or {}).get(part)
    return cur


# ------------------------------------------------------------------ fixtures

def line(v):
    return {"value": v, "sourceDocument": "conduct.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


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


def booked_deal(tag):
    body = {"legalName": f"Conduct {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"CND{tag}{SUF}",
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
            "highRiskJurisdiction": False, "complexOwnership": False}
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"counterparty {tag}")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 40_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "working capital",
        "collateralType": "CASH", "collateralValue": 40_000_000, "secured": True}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {tag}")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"),
         f"book {tag}")
    return cp, ref


def envelope(key, payload, source="CORE_BANKING"):
    return {"source": source, "vendor": "core-banking-e2e", "idempotencyKey": key, "payloadVersion": "1.0",
            "payload": payload}


def feed(cp_ref, account, start, end, label, metrics, currency="INR", facility=None):
    return {"counterpartyRef": cp_ref, "accountRef": account, "facilityRef": facility, "currency": currency,
            "periodStart": start, "periodEnd": end, "periodLabel": label, "metrics": metrics}


def ingest(key, payload, actor=FEEDER, source="CORE_BANKING"):
    return call("POST", f"{CONDUCT}/ingest/core-banking", envelope(key, payload, source), actor=actor)


def read(cp_ref):
    st, r = call("GET", f"{CONDUCT}/obligors/{q(cp_ref)}", actor=None)
    return must(st, r, f"conduct read {cp_ref}")


def figures(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}", actor=None)
    st2, e = call("GET", f"/portfolio/api/portfolio/exposures/{ref}", actor=None)
    e = e if st2 == 200 else {}
    return canon({"rating": (s or {}).get("rating"), "pricing": (s or {}).get("pricing"),
                  "exposure": {k: e.get(k) for k in ("ead", "pd", "lgd", "finalGrade", "daysPastDue", "status")}})


def scan(ref):
    st, sig = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/ews/scan", actor="portfolio.manager")
    return must(st, sig, f"EWS scan {ref}")


def conduct_signals(sigs):
    return {s["signalType"]: s for s in sigs if str(s.get("signalType", "")).startswith("CONDUCT_")}


def master(type_, key):
    st, rec = call("GET", f"/config/api/masters/{type_}/{q(key)}", actor=None)
    return rec if st == 200 else None


def author(type_, key, payload, expect=200):
    st, rec = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                   actor="cnd.maker.cfg")
    if expect != 200:
        return st, rec
    rec = must(st, rec, f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="cnd.checker.cfg"),
                f"approve {type_}/{key}")


ORIGINAL_TRIGGER = master("EWS_TRIGGER", "CONDUCT_CHEQUE_RETURNS")
TRIGGER_TOUCHED = [False]


def restore_trigger():
    if not TRIGGER_TOUCHED[0] or not ORIGINAL_TRIGGER:
        return
    TRIGGER_TOUCHED[0] = False
    author("EWS_TRIGGER", "CONDUCT_CHEQUE_RETURNS", ORIGINAL_TRIGGER["payload"])


atexit.register(restore_trigger)

try:
    print("== 0. governed metric definitions and the payload gate ==")
    st, defs = call("GET", f"{CONDUCT}/metrics", actor=None)
    defs = must(st, defs, "metric definitions")
    by = {d["code"]: d for d in defs}
    want = {"UTILISATION_AVG": "PERCENT", "UTILISATION_PEAK": "PERCENT", "OVERDRAWAL_DAYS": "DAYS",
            "OVERDRAWAL_MAX": "AMOUNT", "CHEQUE_RETURNS_COUNT": "COUNT", "CHEQUE_RETURNS_VALUE": "AMOUNT",
            "ECS_RETURNS_COUNT": "COUNT", "ECS_RETURNS_VALUE": "AMOUNT", "LC_DEVOLVEMENT_COUNT": "COUNT",
            "LC_DEVOLVEMENT_VALUE": "AMOUNT", "BG_INVOCATION_COUNT": "COUNT", "BG_INVOCATION_VALUE": "AMOUNT",
            "SMA_STATUS": "CODE", "INTEREST_SERVICING_DELAY_DAYS": "DAYS", "CREDIT_SUMMATIONS": "AMOUNT"}
    check("the fifteen governed conduct metrics are defined with their units and period basis",
          all(by.get(k, {}).get("unit") == u and by[k].get("periodBasis") for k, u in want.items())
          and by["SMA_STATUS"].get("allowedValues") == ["STANDARD", "SMA-0", "SMA-1", "SMA-2", "NPA"],
          {k: by.get(k, {}).get("unit") for k in want})
    st, b = author("EWS_TRIGGER", f"CONDUCT_E2E_{SUF}", {"enabled": True, "conductMetric": "NOT_A_METRIC",
                                                         "thresholds": {"amber": ">=1"}}, expect=400)
    check("an EWS trigger on an undefined conduct metric is refused 400", st == 400 and "NOT_A_METRIC" in msg(b),
          f"{st} {msg(b)}")
    st, b = author("ACCOUNT_CONDUCT_METRIC", f"E2E_{SUF}", {"label": "x", "unit": "FURLONGS", "periodBasis": "MONTHLY",
                                                           "aggregation": "SUM"}, expect=400)
    check("a metric with an unknown unit is refused 400", st == 400, f"{st} {msg(b)}")

    print("\n== 1. ingestion gating (canonical envelope, governed codes) ==")
    cpA, A = booked_deal("A")
    cpB, B = booked_deal("B")
    CA = cpA["reference"]
    F0A, F0B = figures(A), figures(B)
    ACC = f"CA-{SUF}-01"
    m1 = {"UTILISATION_AVG": 64.5, "UTILISATION_PEAK": 92, "OVERDRAWAL_DAYS": 3, "CHEQUE_RETURNS_COUNT": 0,
          "SMA_STATUS": "STANDARD", "CREDIT_SUMMATIONS": 182_500_000, "INTEREST_SERVICING_DELAY_DAYS": 0}
    good = feed(CA, ACC, "2026-09-01", "2026-09-30", "Sep 2026", m1)
    st, b = ingest(f"cnd-{SUF}-x", good, actor=None)
    check("a delivery with no X-Actor is 400", st == 400, f"{st} {msg(b)}")
    st, b = ingest(f"cnd-{SUF}-x", good, source="CRM")
    check("a delivery from a source other than CORE_BANKING is 400", st == 400, f"{st} {msg(b)}")
    st, b = ingest("", good)
    check("a delivery with no idempotency key is 400", st == 400, f"{st} {msg(b)}")
    st, b = ingest(f"cnd-{SUF}-x", feed(CA, ACC, "2026-09-01", "2026-09-30", "Sep 2026",
                                       dict(m1, WIBBLE_RATIO=3, ZED=1)))
    check("an UNGOVERNED metric code is 400 naming it, and nothing in the delivery is stored",
          st == 400 and "CONDUCT_METRIC_UNGOVERNED" in msg(b) and "WIBBLE_RATIO" in msg(b)
          and read(CA).get("stated") is False, f"{st} {msg(b)}")
    st, b = ingest(f"cnd-{SUF}-x", feed(CA, ACC, "2026-09-01", "2026-09-30", "Sep 2026", {"SMA_STATUS": "SMA-9"}))
    check("a CODE value outside the metric's allowed list is 400", st == 400 and "SMA-9" in msg(b), f"{st} {msg(b)}")
    st, b = ingest(f"cnd-{SUF}-x", feed(CA, ACC, "2026-09-01", "2026-09-30", "Sep 2026", {"CHEQUE_RETURNS_COUNT": 1.5}))
    check("a fractional count is 400", st == 400, f"{st} {msg(b)}")
    st, b = ingest(f"cnd-{SUF}-x", feed(CA, ACC, "2026-09-01", "2026-09-30", "Sep 2026", {"OVERDRAWAL_DAYS": -2}))
    check("a negative value is 400", st == 400, f"{st} {msg(b)}")

    print("\n== 2. ingestion, idempotency, namespacing, restatement ==")
    K1 = f"cnd-{SUF}-sep"
    st, r1 = ingest(K1, good)
    r1 = must(st, r1, "month 1")
    check("month 1 is accepted through the canonical path (source CORE_BANKING, the conduct key namespaced)",
          r1.get("accepted") and not r1.get("duplicate") and r1.get("source") == "CORE_BANKING"
          and r1.get("idempotencyKey") == "ACCOUNT_CONDUCT/" + K1, r1)
    before = read(CA)
    st, dup = ingest(K1, dict(good, metrics=dict(m1, OVERDRAWAL_DAYS=99)))
    check("the same key again is an idempotent duplicate and changes nothing (the replay's 99 is not applied)",
          st == 200 and dup.get("duplicate") is True and canon(read(CA)) == canon(before), f"{st} {dup}")
    st, pos = call("POST", f"/portfolio/api/portfolio/exposures/{A}/ingest/core-banking",
                   {"source": "CORE_BANKING", "vendor": "core-banking-e2e", "idempotencyKey": K1,
                    "payloadVersion": "1.0", "payload": {"facilityRef": "F1", "sanctionedLimit": 40_000_000,
                                                         "outstanding": 40_000_000, "currency": "INR",
                                                         "overdueDays": 0, "conductRating": None,
                                                         "accountStatus": "ACTIVE"}}, actor="credit.ops")
    check("the position feed's own key space is untouched: the same raw key is its own (first) delivery there",
          st == 200 and pos.get("accepted") and not pos.get("duplicate"), f"{st} {pos}")
    F0A = figures(A)   # the position feed may restate DPD/status — the conduct feed must not move anything after this
    m2 = {"UTILISATION_AVG": 97.0, "UTILISATION_PEAK": 104.5, "OVERDRAWAL_DAYS": 12, "OVERDRAWAL_MAX": 2_250_000,
          "CHEQUE_RETURNS_COUNT": 6, "CHEQUE_RETURNS_VALUE": 3_400_000, "SMA_STATUS": "SMA-1",
          "CREDIT_SUMMATIONS": 96_000_000, "INTEREST_SERVICING_DELAY_DAYS": 18}
    st, r2 = ingest(f"cnd-{SUF}-oct", feed(CA, ACC, "2026-10-01", "2026-10-31", "Oct 2026", m2))
    r2 = must(st, r2, "month 2")
    check("month 2 is accepted with the 'above 100%' utilisation warning surfaced, not swallowed",
          r2.get("accepted") and any("UTILISATION_PEAK" in w and "100" in w for w in r2.get("warnings") or []), r2)
    KR = f"cnd-{SUF}-oct-r"
    st, rr = ingest(KR, feed(CA, ACC, "2026-10-01", "2026-10-31", "Oct 2026", {"OVERDRAWAL_DAYS": 31}))
    rr = must(st, rr, "restatement of month 2")
    check("a re-delivery of month 2 under a new key RESTATES the earlier value (stated in the result)",
          rr.get("accepted") and "restated" in str(rr.get("message")), rr)

    print("\n== 3. the per-obligor read (verbatim, governed units, never 0) ==")
    rd = read(CA)
    acc = (rd.get("accounts") or [{}])[0]
    periods = acc.get("periods") or []
    latest = {m["code"]: m for m in rd.get("latest") or []}
    check("stated, one account with two periods, the restatement counted",
          rd.get("stated") is True and acc.get("accountRef") == ACC and len(periods) == 2
          and rd.get("restatedValueCount") == 1 and rd.get("asOf") == "2026-10-31", {k: rd.get(k) for k in
                                                                                    ("stated", "restatedValueCount",
                                                                                     "asOf")})
    check("'latest' is the account's latest period, the restated value shown (OVERDRAWAL_DAYS 31)",
          latest.get("OVERDRAWAL_DAYS", {}).get("value") == 31 and latest["OVERDRAWAL_DAYS"].get("periodEnd")
          == "2026-10-31" and latest.get("CHEQUE_RETURNS_COUNT", {}).get("value") == 6
          and latest.get("SMA_STATUS", {}).get("codeValue") == "SMA-1", latest.get("OVERDRAWAL_DAYS"))
    oct_vals = {m["code"]: m for m in periods[1].get("metrics") or []}
    check("every delivered value is verbatim, with the governed unit; currency only on AMOUNT metrics",
          oct_vals.get("UTILISATION_PEAK", {}).get("value") == 104.5
          and oct_vals["UTILISATION_PEAK"].get("unit") == "PERCENT" and oct_vals["UTILISATION_PEAK"].get("currency")
          is None and oct_vals.get("OVERDRAWAL_MAX", {}).get("unit") == "AMOUNT"
          and oct_vals["OVERDRAWAL_MAX"].get("currency") == "INR" and oct_vals["OVERDRAWAL_MAX"].get("value")
          == 2_250_000, oct_vals.get("UTILISATION_PEAK"))
    check("a metric the system did not deliver is ABSENT (no LC devolvement row), never a 0",
          "LC_DEVOLVEMENT_COUNT" not in latest and "LC_DEVOLVEMENT_COUNT" not in oct_vals)
    rb = read(cpB["reference"])
    check("an obligor with no delivery is stated:false with the reason, and no values",
          rb.get("stated") is False and "no account-conduct data" in str(rb.get("notStated"))
          and rb.get("latest") == [] and rb.get("accounts") == [], rb)

    print("\n== 4. early warning on governed conduct triggers ==")
    sigA = conduct_signals(scan(A))
    od, ch, sma = sigA.get("CONDUCT_OVERDRAWAL_DAYS"), sigA.get("CONDUCT_CHEQUE_RETURNS_COUNT"), \
        sigA.get("CONDUCT_SMA_STATUS")
    check("overdrawal 31 days >= 30 is RED (HIGH), from CORE_BANKING, quoting value, account, period and delivery",
          od and od["severity"] == "HIGH" and od["source"] == "CORE_BANKING" and "31" in od["rationale"]
          and ACC in od["rationale"] and "2026-10-31" in od["rationale"] and KR in od["rationale"], od)
    check("cheque returns 6 >= 5 is RED (HIGH); SMA-1 is AMBER (MEDIUM)",
          ch and ch["severity"] == "HIGH" and sma and sma["severity"] == "MEDIUM" and "SMA-1" in sma["rationale"],
          (ch, sma))
    check("a metric not delivered raises no signal (no LC devolvement signal)",
          "CONDUCT_LC_DEVOLVEMENT_COUNT" not in sigA, sorted(sigA))
    TRIGGER_TOUCHED[0] = True
    author("EWS_TRIGGER", "CONDUCT_CHEQUE_RETURNS", dict(ORIGINAL_TRIGGER["payload"],
                                                         thresholds={"amber": ">=2", "red": ">=10"}))
    sigA2 = conduct_signals(scan(A))
    check("a maker-checker edit of the trigger (red >=10) moves the band on the next scan: cheque returns now AMBER",
          sigA2.get("CONDUCT_CHEQUE_RETURNS_COUNT", {}).get("severity") == "MEDIUM", sigA2.get(
              "CONDUCT_CHEQUE_RETURNS_COUNT"))
    restore_trigger()
    sigB = conduct_signals(scan(B))
    check("an obligor with no conduct data gets no conduct signal", not sigB, sorted(sigB))

    print("\n== 5. the memo's account-conduct section (CPS-rendered, verbatim) ==")
    st, pk = call("GET", f"/decision/api/aicam/applications/{A}/figures-package", actor=None)
    pk = must(st, pk, "figures package A")
    rows = (pk.get("pkg") or {}).get("tables", {}).get("accountConduct") or []
    live = {}
    bad = []
    for row in rows:
        live.setdefault(row["endpoint"], call("GET", row["endpoint"], actor=None)[1])
        src = pointer(live[row["endpoint"]], row["pointer"])
        bad += [k for k, v in row["cells"].items() if json.dumps((src or {}).get(k)) != json.dumps(v)]
    check("the package's accountConduct rows are each account's latest values, every cell equal to the live read",
          rows and not bad and len(rows) == len(read(CA).get("latest") or []), (len(rows), bad[:5]))
    sec = next((s for s in pk.get("figureSections") or [] if s["key"] == "cps.account_conduct"), {})
    check("cps.account_conduct replaces the template's account-conduct section and prints the account and value",
          sec.get("replacesModuleSection") == "p2_account_conduct" and ACC in sec.get("markdown", "")
          and "OVERDRAWAL_DAYS" in sec.get("markdown", "") and "accountConduct" not in (pk["pkg"].get("notStated") or {}),
          sec.get("markdown", "")[:300])
    check("the package text tells the drafter the conduct values (no model writes them)",
          f"on account {ACC}" in pk.get("text", ""), pk.get("text", "")[-400:])
    st, pkB = call("GET", f"/decision/api/aicam/applications/{B}/figures-package", actor=None)
    pkB = must(st, pkB, "figures package B")
    secB = next((s for s in pkB.get("figureSections") or [] if s["key"] == "cps.account_conduct"), {})
    nsB = (pkB.get("pkg") or {}).get("notStated") or {}
    check("with no conduct delivered the section reads 'not stated' with the read's own reason (never 0)",
          not (pkB["pkg"]["tables"].get("accountConduct")) and "no account-conduct data" in str(nsB.get("accountConduct"))
          and "Not stated" in secB.get("markdown", ""), (nsB.get("accountConduct"), secB.get("markdown", "")[-200:]))

    print("\n== 6. safety contract and trail ==")
    check("the rating / pricing of record and the booked exposure are byte-identical across every ingestion and scan",
          figures(A) == F0A and figures(B) == F0B)
    st, tr = call("GET", f"/portfolio/api/audit/subject?type=Counterparty&id={q(CA)}", actor=None)
    ev = [e for e in (tr or []) if e.get("eventType") == "ACCOUNT_CONDUCT_INGESTED"]
    check("ACCOUNT_CONDUCT_INGESTED is on the trail for each accepted delivery (SYSTEM, naming the deliverer)",
          len(ev) == 3 and all(e.get("actorType") == "SYSTEM" and (e.get("detail") or {}).get("deliveredBy") == FEEDER
                               for e in ev), [(e.get("actorType"), (e.get("detail") or {}).get("deliveredBy")) for e in ev])
finally:
    restore_trigger()

print(f"\n== {NAME}: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
