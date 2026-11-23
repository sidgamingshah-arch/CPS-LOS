#!/usr/bin/env python3
"""
Ready APIs — standard downstream pushes for RATING · CREDIT PROPOSAL · LIMITS · RAROC (R10-H).

The canonical outbound export contract (`com.helix.common.export`: DownstreamSystem +
`Export.Envelope.of(...)` + an idempotent `ExportBatch` per as-of day) already carried ERM
(obligor risk), Finance/GL (provision entries), CPR (portfolio composition) and CRILC (RBI large
credits) — all assembled from portfolio-service's OWN data. This suite covers the four feeds that
close the "APIs to push downstream (rating, CP, limits, RAROC)" row, and they are different in
kind: **every figure they carry is authoritative in ANOTHER service**, so each feed QUOTES its
source of truth over RestClient and copies the value verbatim.

    POST /portfolio/api/exports/rating            -> ERM           OBLIGOR_RATING
    POST /portfolio/api/exports/credit-proposal   -> CRM           CREDIT_PROPOSAL
    POST /portfolio/api/exports/limits            -> CORE_BANKING  LIMIT_SANCTION
    POST /portfolio/api/exports/raroc             -> EDW           RAROC_PERFORMANCE

Asserted governance invariants:

  * QUOTED, NEVER RECOMPUTED — every exported figure is fetched again from the service that owns
    it (risk-service rating/capital/pricing, decision-service proposal + named-human decision,
    limit-service sanctioned tree) and compared for exact equality. A feed that re-derived or
    rounded a number would differ in the last digit and fail here; the limit money fields are
    carried as BigDecimal so limit-service's scale-2 ledger crosses the wire unchanged;
  * the record count of each batch equals the count independently computed from those sources;
  * IDEMPOTENT per as-of day — re-running a feed returns the SAME batch id, never a second batch;
  * FAIL-LOUD — an unreadable upstream yields 502 and NO batch is persisted. Proven for real (no
    test backdoor): an isolated portfolio-service is booted on its own port over a copy of the
    live book with RISK/DECISION/LIMIT_SERVICE_URL pointed at a dead port, and all four feeds are
    refused. An export that silently ships a SHORT file is worse than one that fails, because a
    downstream risk system cannot tell a genuinely empty reporting day from a Helix outage;
  * SYSTEM-stamped: every batch carries an `EXPORT_GENERATED` event on the append-only trail with
    actorType SYSTEM — a deterministic engine action, never `audit.ai`;
  * ADDITIVE — the four pre-existing feeds (erm / finance-gl / cpr / crilc) are captured before the
    new feeds run and re-read after: same batch id, byte-identical envelope JSON;
  * CLOSING INVARIANTS — the authoritative rating grade/PD, the booked capital RWA/capital-required
    and the pricing of record are byte-identical after exporting them. Reading a figure out to a
    downstream system may never move it.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user", base=GW, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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


# ---- committee-aware decide (P0-3a) -------------------------------------------------------------
# A CREDIT_COMMITTEE / BOARD_COMMITTEE route is a COMMITTEE: it is decided by a quorum of distinct
# members, the router excluded (the engine's gate refuses the router's vote). A single-signatory tier
# (RM_HEAD / CREDIT_OFFICER) keeps its one named decider. Members are cro first (then credit.committee
# on a CREDIT_COMMITTEE tier); any further member is whichever seeded identity ACTOR_ROLE says holds
# the rank at run time, with demo.user only as the last resort (owner decision (h)7 is open).
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank, never the router."""
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide_routed(ref, body, single_actor):
    """Decide a routed deal the way its routing requires: one named decider on a single-signatory
    tier, else one vote from each of `quorumRequired` distinct eligible members until DECIDED.
    Returns (status, last decision body) like call()."""
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out



def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def assert_status_never_typed():
    """P0-1e: this suite never TYPES the application status — past PRICING it is derived from the decision of
    record. A status PATCH reintroduced here would be a refused or same-value write that hides whether the
    lifecycle derived the status, so the suite's own source is checked for one."""
    import re as _re_p
    with open(__file__, encoding="utf-8") as fh:
        src = fh.read()
    hits = _re_p.findall(r'"PATCH",\s*f"/origination/api/applications/\{[^}]+\}/status"', src)
    check("P0-1e: the suite sends no application-status PATCH (the status is derived, never typed)",
          not hits, f"{len(hits)} status PATCH call(s) in {__file__}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def line(v):
    return {"value": v, "sourceDocument": "exports.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def by_ref(records, ref, key="applicationRef"):
    return [r for r in records if r.get(key) == ref]


# ===========================================================================================
print("== 0. Seed one full-lifecycle deal so the four feeds have a known, verifiable line ==")

SUFFIX = str(int(time.time()) % 1_000_000)
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"Export Feeds Ltd {SUFFIX}", "legalForm": "PUBLIC_LTD",
    "registrationNo": f"EXPFEED{SUFFIX}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
    "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
    "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty")

st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "WORKING_CAPITAL",
    "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "WC",
    "collateralType": "PROPERTY", "collateralValue": 150_000_000, "secured": True}, actor="rm.user")
REF = must(st, app, "application")["reference"]
print(f"  deal under test: {REF}")

must(*call("POST", f"/origination/api/applications/{REF}/spread", {"periods": [
    per("FY2024", 4.0e9, 2.4e9, 0.65e9, 0.10e9, 5.0e9, 2.2e9, 0.6e9, 1.2e9, 0.40e9, 0.9e9, 2.5e9, 0.75e9),
    per("FY2023", 3.6e9, 2.2e9, 0.62e9, 0.11e9, 4.6e9, 2.0e9, 0.5e9, 1.2e9, 0.42e9, 0.95e9, 2.2e9, 0.68e9),
]}, actor="analyst.user"), "spread")
must(*call("POST", f"/origination/api/applications/{REF}/spread/confirm", actor="credit.officer"), "spread confirm")
must(*call("POST", f"/risk/api/risk/{REF}/rate", actor="analyst.user"), "rate")
call("POST", f"/risk/api/risk/{REF}/rating/confirm", actor="credit.officer")
must(*call("POST", f"/risk/api/risk/{REF}/capital", actor="credit.ops"), "capital")
must(*call("POST", f"/risk/api/risk/{REF}/pricing", actor="rm.user"), "pricing")

st, dec = call("POST", f"/decision/api/decisions/{REF}/route", actor="credit.ops")
dec = must(st, dec, "route")
required = dec["requiredAuthority"]
st, dec = decide_routed(REF, {"outcome": "APPROVE", "role": required, "rationale": "Downstream feed fixture."},
                       "cro")
check("deal decided by a named human holding the routed authority (or a committee quorum of them)",
      st == 200 and dec and dec.get("status") == "DECIDED", f"{st} {dec}")

st, prop = call("POST", f"/decision/api/decisions/{REF}/credit-proposal/generate", actor="analyst.user")
prop = must(st, prop, "credit proposal")
st, tree = call("POST", f"/limits/api/limits/build/{REF}", actor="credit.ops")
check("limit tree built from the deal", st == 200, f"{st}")
# The status past PRICING is DERIVED from the decision of record (LIFECYCLE-PLAN §3); the PATCH to APPROVED this
# suite used to send here was a same-value no-op (P0-1e). Assert the derived truth instead: APPROVED on a
# LIFECYCLE basis naming the decision above, in sync with the evidence.
st, lv = call("GET", f"/origination/api/applications/{REF}/lifecycle", actor="rm.user")
lv = lv if isinstance(lv, dict) else {}
check("the application status is DERIVED from the decision: APPROVED, statusBasis LIFECYCLE, inSync",
      st == 200 and lv.get("status") == "APPROVED" and lv.get("derivedStatus") == "APPROVED"
      and lv.get("statusBasis") == "LIFECYCLE" and lv.get("inSync") is True
      and isinstance(dec, dict) and dec.get("id") is not None and lv.get("statusDecisionId") == dec.get("id"),
      f"{st} " + str({k: lv.get(k) for k in ("status", "derivedStatus", "statusBasis", "inSync",
                                             "statusDecisionId", "derivation", "derivationReason")}))
assert_status_never_typed()
st, exp = call("POST", f"/portfolio/api/portfolio/exposures/{REF}/register", {"daysPastDue": 0}, actor="credit.ops")
check("exposure booked into the portfolio book", st == 200, f"{st} {exp}")
must(*call("POST", f"/portfolio/api/portfolio/exposures/{REF}/ecl", actor="credit.ops"), "ecl")

# The sources of truth, fetched independently — every feed assertion below compares against these.
st, BOOK = call("GET", "/portfolio/api/portfolio/exposures")
BOOK = must(st, BOOK, "book")
check("the seeded deal is in the booked book", any(e["applicationReference"] == REF for e in BOOK),
      f"{len(BOOK)} exposures")

RISK, PROPOSAL, DECISION, LIMITS = {}, {}, {}, {}
for e in BOOK:
    r = e["applicationReference"]
    st, rs = call("GET", f"/risk/api/risk/{r}")
    RISK[r] = rs if st == 200 else None
    st, pr = call("GET", f"/decision/api/decisions/{r}/credit-proposal")
    PROPOSAL[r] = pr if st == 200 else None
    st, dc = call("GET", f"/decision/api/decisions/{r}")
    DECISION[r] = dc if st == 200 else None
    st, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={r}")
    LIMITS[r] = nodes if st == 200 and nodes else []

check("risk-service holds a rating of record for every booked exposure",
      all(RISK.get(e["applicationReference"]) and RISK[e["applicationReference"]].get("rating") for e in BOOK),
      "a booked exposure with no rating would refuse the RATING feed by design")
check("the seeded deal has a credit proposal, a decision and a limit tree",
      PROPOSAL.get(REF) and DECISION.get(REF) and len(LIMITS.get(REF, [])) >= 1,
      f"prop={bool(PROPOSAL.get(REF))} dec={bool(DECISION.get(REF))} nodes={len(LIMITS.get(REF, []))}")


# ===========================================================================================
print("\n== 1. Baseline: the four PRE-EXISTING feeds, captured before the new ones run ==")

BASELINE = {}
for path, dest, feed in (("erm", "ERM", "OBLIGOR_RISK"),
                         ("finance-gl", "FINANCE_GL", "PROVISION_ENTRY"),
                         ("cpr", "CPR", "PORTFOLIO_COMPOSITION"),
                         ("crilc", "CRILC", "LARGE_CREDIT")):
    st, b = call("POST", f"/portfolio/api/exports/{path}", actor="export.batch")
    b = must(st, b, f"{path} feed")
    BASELINE[path] = b
    check(f"pre-existing {path} feed still generates to {dest}/{feed}",
          b["destination"] == dest and b["envelope"]["feedType"] == feed
          and b["envelope"]["payloadVersion"] == "1.0",
          f"{b.get('destination')}/{b['envelope'].get('feedType')}")


# ===========================================================================================
print("\n== 2. RATING feed -> ERM/OBLIGOR_RATING, quoted from risk-service ==")

st, rating = call("POST", "/portfolio/api/exports/rating", actor="export.batch")
rating = must(st, rating, "rating feed")
check("RATING batch generated to ERM with feedType OBLIGOR_RATING",
      rating["destination"] == "ERM" and rating["envelope"]["feedType"] == "OBLIGOR_RATING"
      and rating["envelope"]["payloadVersion"] == "1.0",
      f"{rating.get('destination')}/{rating['envelope'].get('feedType')}")
check("RATING idempotency key is destination:feed:as-of",
      rating["idempotencyKey"] == f"ERM:OBLIGOR_RATING:{rating['asOf']}", rating.get("idempotencyKey"))

rating_recs = rating["envelope"]["records"]
check("RATING record count == one line per booked exposure (fixture)",
      rating["recordCount"] == len(rating_recs) == len(BOOK),
      f"batch={rating['recordCount']} records={len(rating_recs)} book={len(BOOK)}")

# ---- byte-for-byte: every figure equals its authoritative source
mismatch = []
for e in BOOK:
    r = e["applicationReference"]
    rows = by_ref(rating_recs, r)
    if len(rows) != 1:
        mismatch.append(f"{r}: {len(rows)} lines")
        continue
    row, rs = rows[0], RISK[r]
    src, cap = rs["rating"], rs.get("capital")
    if row["grade"] != src["finalGrade"]:
        mismatch.append(f"{r} grade {row['grade']} != {src['finalGrade']}")
    if row["pd"] != src["pd"] or row["lgd"] != src["lgd"] or row["ead"] != src["ead"]:
        mismatch.append(f"{r} pd/lgd/ead {row['pd']}/{row['lgd']}/{row['ead']} != "
                        f"{src['pd']}/{src['lgd']}/{src['ead']}")
    if cap:
        if row["rwa"] != cap["rwa"] or row["capitalRequired"] != cap["capitalRequired"]:
            mismatch.append(f"{r} rwa/capital {row['rwa']}/{row['capitalRequired']} != "
                            f"{cap['rwa']}/{cap['capitalRequired']}")
        if row["exposureClass"] != cap["exposureClass"]:
            mismatch.append(f"{r} exposureClass {row['exposureClass']} != {cap['exposureClass']}")
    else:
        if row["rwa"] is not None or row["capitalRequired"] is not None:
            mismatch.append(f"{r} exports a capital figure risk-service does not hold")
    if row["obligorRef"] != e["counterpartyRef"] or row["name"] != e["counterpartyName"]:
        mismatch.append(f"{r} identity {row['obligorRef']}/{row['name']}")
    if row["originationGrade"] != e.get("originationGrade"):
        mismatch.append(f"{r} originationGrade {row['originationGrade']} != {e.get('originationGrade')}")
    if row["asOf"] != rating["asOf"]:
        mismatch.append(f"{r} asOf {row['asOf']} != {rating['asOf']}")
check("RATING feed QUOTES risk-service byte for byte (grade/PD/LGD/EAD/RWA/capital/exposureClass)",
      not mismatch, "; ".join(mismatch[:5]))

st, rating2 = call("POST", "/portfolio/api/exports/rating", actor="export.batch")
check("RATING feed idempotent per as-of day (same batch id, same record count)",
      st == 200 and rating2["id"] == rating["id"] and rating2["recordCount"] == rating["recordCount"],
      f"{rating['id']} vs {rating2.get('id')}")

st, trail = call("GET", f"/portfolio/api/audit/subject?type=ExportBatch&id={rating['id']}")
gen = [a for a in (trail or []) if a["eventType"] == "EXPORT_GENERATED"]
check("RATING batch carries an EXPORT_GENERATED event on the append-only trail", len(gen) == 1,
      f"{st} {[a['eventType'] for a in (trail or [])]}")
check("EXPORT_GENERATED is SYSTEM-stamped (deterministic engine action, never AI)",
      bool(gen) and gen[0]["actorType"] == "SYSTEM", str(gen[:1]))


# ===========================================================================================
print("\n== 3. CREDIT PROPOSAL feed -> CRM/CREDIT_PROPOSAL, quoted from decision-service ==")

st, cpf = call("POST", "/portfolio/api/exports/credit-proposal", actor="export.batch")
cpf = must(st, cpf, "credit-proposal feed")
check("CREDIT_PROPOSAL batch generated to CRM",
      cpf["destination"] == "CRM" and cpf["envelope"]["feedType"] == "CREDIT_PROPOSAL",
      f"{cpf.get('destination')}/{cpf['envelope'].get('feedType')}")

cp_recs = cpf["envelope"]["records"]
expected_cp = [e["applicationReference"] for e in BOOK if PROPOSAL.get(e["applicationReference"])]
check("CREDIT_PROPOSAL record count == booked deals holding a proposal of record (fixture)",
      cpf["recordCount"] == len(cp_recs) == len(expected_cp),
      f"batch={cpf['recordCount']} expected={len(expected_cp)}")
check("the seeded deal has exactly one credit-proposal line", len(by_ref(cp_recs, REF)) == 1,
      str(len(by_ref(cp_recs, REF))))

mismatch = []
for r in expected_cp:
    rows = by_ref(cp_recs, r)
    if len(rows) != 1:
        mismatch.append(f"{r}: {len(rows)} lines")
        continue
    row, p, d = rows[0], PROPOSAL[r], DECISION.get(r)
    if row["proposalId"] != p["id"] or row["proposalVersion"] != p["version"]:
        mismatch.append(f"{r} proposal {row['proposalId']}v{row['proposalVersion']} != {p['id']}v{p['version']}")
    if row["format"] != p.get("format") or row["generatedBy"] != p.get("generatedBy"):
        mismatch.append(f"{r} format/generatedBy {row['format']}/{row['generatedBy']}")
    if row["generatedAt"] != p.get("generatedAt"):
        mismatch.append(f"{r} generatedAt {row['generatedAt']} != {p.get('generatedAt')}")
    if d:
        for feed_key, src_key in (("requiredAuthority", "requiredAuthority"), ("decisionStatus", "status"),
                                  ("outcome", "outcome"), ("decidedBy", "decidedBy"),
                                  ("deciderRole", "deciderRole"), ("decidedAt", "decidedAt"),
                                  ("amount", "amount"), ("currency", "currency"),
                                  ("grade", "finalGrade"), ("raroc", "raroc")):
            if row[feed_key] != d.get(src_key):
                mismatch.append(f"{r} {feed_key} {row[feed_key]!r} != {d.get(src_key)!r}")
    else:
        if any(row[k] is not None for k in ("outcome", "decidedBy", "amount", "raroc")):
            mismatch.append(f"{r} exports a decision decision-service does not hold")
check("CREDIT_PROPOSAL feed QUOTES decision-service byte for byte (proposal version + named-human decision)",
      not mismatch, "; ".join(mismatch[:5]))

seeded = by_ref(cp_recs, REF)[0] if by_ref(cp_recs, REF) else {}
check("the exported outcome is the named human's, not inferred",
      seeded.get("outcome") == dec.get("outcome") and seeded.get("decidedBy") == dec.get("decidedBy"),
      f"{seeded.get('outcome')}/{seeded.get('decidedBy')} vs {dec.get('outcome')}/{dec.get('decidedBy')}")

st, cpf2 = call("POST", "/portfolio/api/exports/credit-proposal", actor="export.batch")
check("CREDIT_PROPOSAL feed idempotent per as-of day (same batch id)",
      st == 200 and cpf2["id"] == cpf["id"] and cpf2["recordCount"] == cpf["recordCount"],
      f"{cpf['id']} vs {cpf2.get('id')}")
st, trail = call("GET", f"/portfolio/api/audit/subject?type=ExportBatch&id={cpf['id']}")
gen = [a for a in (trail or []) if a["eventType"] == "EXPORT_GENERATED"]
check("CREDIT_PROPOSAL batch EXPORT_GENERATED present and SYSTEM-stamped",
      len(gen) == 1 and gen[0]["actorType"] == "SYSTEM", str(gen[:1]))


# ===========================================================================================
print("\n== 4. LIMITS feed -> CORE_BANKING/LIMIT_SANCTION, quoted from limit-service ==")

st, lim = call("POST", "/portfolio/api/exports/limits", actor="export.batch")
lim = must(st, lim, "limits feed")
check("LIMIT_SANCTION batch generated to CORE_BANKING",
      lim["destination"] == "CORE_BANKING" and lim["envelope"]["feedType"] == "LIMIT_SANCTION",
      f"{lim.get('destination')}/{lim['envelope'].get('feedType')}")

lim_recs = lim["envelope"]["records"]
expected_nodes = sum(len(LIMITS[e["applicationReference"]]) for e in BOOK)
check("LIMIT_SANCTION record count == every node of every booked deal's tree (fixture)",
      lim["recordCount"] == len(lim_recs) == expected_nodes,
      f"batch={lim['recordCount']} expected={expected_nodes}")
check("the seeded deal contributes its whole tree (root + facilities)",
      len(by_ref(lim_recs, REF)) == len(LIMITS[REF]) >= 1,
      f"{len(by_ref(lim_recs, REF))} vs {len(LIMITS[REF])}")

mismatch = []
for e in BOOK:
    r = e["applicationReference"]
    nodes = {n["reference"]: n for n in LIMITS[r]}
    ids = {n["id"]: n["reference"] for n in LIMITS[r]}
    for row in by_ref(lim_recs, r):
        n = nodes.get(row["lineRef"])
        if not n:
            mismatch.append(f"{r} exported line {row['lineRef']} limit-service does not hold")
            continue
        for feed_key, src_key in (("obligorRef", "cif"), ("facilityRef", "facilityRef"),
                                  ("level", "level"), ("code", "code"), ("productType", "productType"),
                                  ("classification", "classification"), ("revolving", "revolving"),
                                  ("fungible", "fungible"), ("interchangeableGroup", "interchangeableGroup"),
                                  ("sanctionedAmount", "sanctionedAmount"), ("baseAmount", "baseAmount"),
                                  ("outstanding", "outstanding"), ("cumulativeDrawn", "cumulativeDrawn"),
                                  ("reserved", "reserved"), ("currency", "currency"),
                                  ("status", "status"), ("expiryDate", "expiryDate")):
            if row[feed_key] != n.get(src_key):
                mismatch.append(f"{r}/{row['lineRef']} {feed_key} {row[feed_key]!r} != {n.get(src_key)!r}")
        want_parent = ids.get(n.get("parentId")) if n.get("parentId") is not None else None
        if row["parentRef"] != want_parent:
            mismatch.append(f"{r}/{row['lineRef']} parentRef {row['parentRef']!r} != {want_parent!r}")
check("LIMITS feed QUOTES limit-service byte for byte (sanctioned/base amounts + live ledger balances)",
      not mismatch, "; ".join(mismatch[:5]))
roots = [row for row in by_ref(lim_recs, REF) if row["level"] == 0]
check("the exported tree keeps its hierarchy (exactly one level-0 root, children carry parentRef)",
      len(roots) == 1 and all(row["parentRef"] for row in by_ref(lim_recs, REF) if row["level"] > 0),
      f"roots={len(roots)}")

st, lim2 = call("POST", "/portfolio/api/exports/limits", actor="export.batch")
check("LIMITS feed idempotent per as-of day (same batch id)",
      st == 200 and lim2["id"] == lim["id"] and lim2["recordCount"] == lim["recordCount"],
      f"{lim['id']} vs {lim2.get('id')}")
st, trail = call("GET", f"/portfolio/api/audit/subject?type=ExportBatch&id={lim['id']}")
gen = [a for a in (trail or []) if a["eventType"] == "EXPORT_GENERATED"]
check("LIMITS batch EXPORT_GENERATED present and SYSTEM-stamped",
      len(gen) == 1 and gen[0]["actorType"] == "SYSTEM", str(gen[:1]))


# ===========================================================================================
print("\n== 5. RAROC feed -> EDW/RAROC_PERFORMANCE, quoted from risk-service pricing of record ==")

st, rar = call("POST", "/portfolio/api/exports/raroc", actor="export.batch")
rar = must(st, rar, "raroc feed")
check("RAROC_PERFORMANCE batch generated to EDW",
      rar["destination"] == "EDW" and rar["envelope"]["feedType"] == "RAROC_PERFORMANCE",
      f"{rar.get('destination')}/{rar['envelope'].get('feedType')}")

rar_recs = rar["envelope"]["records"]
expected_raroc = [e["applicationReference"] for e in BOOK
                  if RISK.get(e["applicationReference"]) and RISK[e["applicationReference"]].get("pricing")]
check("RAROC record count == booked deals holding a pricing of record (fixture)",
      rar["recordCount"] == len(rar_recs) == len(expected_raroc),
      f"batch={rar['recordCount']} expected={len(expected_raroc)}")

mismatch = []
for r in expected_raroc:
    rows = by_ref(rar_recs, r)
    if len(rows) != 1:
        mismatch.append(f"{r}: {len(rows)} lines")
        continue
    row, p = rows[0], RISK[r]["pricing"]
    for key in ("recommendedRate", "raroc", "hurdleRaroc", "belowHurdle", "expectedLoss",
                "capitalCharge", "costOfFundsAmount", "opexAmount", "ead"):
        if row[key] != p.get(key):
            mismatch.append(f"{r} {key} {row[key]!r} != {p.get(key)!r}")
check("RAROC feed QUOTES the authoritative PricingResult byte for byte (rate/RAROC/hurdle/EL/capital charge)",
      not mismatch, "; ".join(mismatch[:5]))

st, rar2 = call("POST", "/portfolio/api/exports/raroc", actor="export.batch")
check("RAROC feed idempotent per as-of day (same batch id)",
      st == 200 and rar2["id"] == rar["id"] and rar2["recordCount"] == rar["recordCount"],
      f"{rar['id']} vs {rar2.get('id')}")
st, trail = call("GET", f"/portfolio/api/audit/subject?type=ExportBatch&id={rar['id']}")
gen = [a for a in (trail or []) if a["eventType"] == "EXPORT_GENERATED"]
check("RAROC batch EXPORT_GENERATED present and SYSTEM-stamped",
      len(gen) == 1 and gen[0]["actorType"] == "SYSTEM", str(gen[:1]))


# ===========================================================================================
print("\n== 6. Batch registry: the four new destinations are queryable and retrievable ==")

st, all_batches = call("GET", "/portfolio/api/exports/batches")
all_batches = must(st, all_batches, "batches")
ids = {b["id"] for b in all_batches}
check("all four new batches are in the registry",
      {rating["id"], cpf["id"], lim["id"], rar["id"]} <= ids, str(sorted(ids)[:12]))
for dest, batch in (("ERM", rating), ("CRM", cpf), ("CORE_BANKING", lim), ("EDW", rar)):
    st, scoped = call("GET", f"/portfolio/api/exports/batches?destination={dest}")
    check(f"batches filterable by destination={dest}",
          st == 200 and any(b["id"] == batch["id"] for b in scoped), f"{st}")
st, detail = call("GET", f"/portfolio/api/exports/batches/{lim['id']}")
check("batch detail returns the full canonical envelope (examiner-retrievable)",
      st == 200 and detail["envelope"]["destination"] == "CORE_BANKING"
      and len(detail["envelope"]["records"]) == lim["recordCount"], f"{st}")
check("exactly one batch per new (destination, as-of day) — no duplicate feed for the day",
      all(len([b for b in all_batches if b["idempotencyKey"] == k]) == 1
          for k in (rating["idempotencyKey"], cpf["idempotencyKey"],
                    lim["idempotencyKey"], rar["idempotencyKey"])),
      str([b["idempotencyKey"] for b in all_batches][:12]))


# ===========================================================================================
print("\n== 7. ADDITIVE: the four pre-existing feeds are byte-identical after the new ones ==")

for path, dest in (("erm", "ERM"), ("finance-gl", "FINANCE_GL"), ("cpr", "CPR")):
    before = BASELINE[path]
    st, after = call("POST", f"/portfolio/api/exports/{path}", actor="export.batch")
    check(f"{path} batch unchanged by the new feeds (same id, byte-identical envelope)",
          st == 200 and after["id"] == before["id"]
          and json.dumps(after["envelope"], sort_keys=True) == json.dumps(before["envelope"], sort_keys=True),
          f"{before['id']} vs {after.get('id')}")
# CRILC is a documented in-place refresh (stable id, recomputed records) — assert the id and the
# record set, not the generatedAt-bearing envelope.
st, crilc_after = call("POST", "/portfolio/api/exports/crilc", actor="export.batch")
check("crilc batch unchanged by the new feeds (same id, same records)",
      st == 200 and crilc_after["id"] == BASELINE["crilc"]["id"]
      and json.dumps(crilc_after["envelope"]["records"], sort_keys=True)
      == json.dumps(BASELINE["crilc"]["envelope"]["records"], sort_keys=True),
      f"{BASELINE['crilc']['id']} vs {crilc_after.get('id')}")


# ===========================================================================================
print("\n== 8. FAIL-LOUD: an unreadable upstream yields 502 and NO batch is persisted ==")
#
# No test backdoor: an isolated portfolio-service is booted on its own port over a COPY of the
# live book (taken with the SQLite backup API, then its export_batches cleared so the day's keys
# are free) with RISK/DECISION/LIMIT_SERVICE_URL pointed at a dead port. config / counterparty /
# origination stay real, so the outage is isolated to exactly the three quoted sources.

def snapshot_book(live_db_path, iso_db_path):
    """Consistent copy of the live portfolio book via the SQLite backup API, with the day's
    export batches cleared so the four feeds actually run. Returns the exposure count, or 0
    when the snapshot could not be taken."""
    src = dst = None
    try:
        src = sqlite3.connect(f"file:{live_db_path}?mode=ro", uri=True)
        dst = sqlite3.connect(iso_db_path)
        src.backup(dst)
        dst.execute("DELETE FROM export_batches")
        dst.commit()
        return dst.execute("SELECT count(*) FROM exposure_records").fetchone()[0]
    except sqlite3.Error as e:
        print(f"  SKIP  could not snapshot the live book ({e})")
        return 0
    finally:
        for c in (dst, src):
            if c is not None:
                c.close()


jar = os.path.join(ROOT, "portfolio-service", "target", "portfolio-service.jar")
live_db = os.path.join(os.environ.get("HELIX_DATA_DIR", os.path.join(ROOT, "data")), "portfolio.db")
booked, iso_port, dead_port, iso_dir = 0, 0, 0, None
if not os.path.exists(jar) or not os.path.exists(live_db):
    print(f"  SKIP  need {jar} and {live_db}; fail-loud section skipped (build + run the stack to enable)")
else:
    iso_port = int(os.environ.get("HELIX_EXPORTS_ISO_PORT", "0")) or free_port()
    dead_port = free_port()          # bound then released -> connection refused, a genuine outage
    iso_dir = os.path.join(ROOT, "data", f"exports-iso-{iso_port}")
    os.makedirs(iso_dir, exist_ok=True)
    booked = snapshot_book(live_db, os.path.join(iso_dir, "portfolio.db"))
    check("isolated book copied with the live exposures and a cleared batch table", booked >= 1, f"{booked} rows")

if booked >= 1:
    dead = f"http://127.0.0.1:{dead_port}"
    env = dict(os.environ, SERVER_PORT=str(iso_port), HELIX_DATA_DIR=iso_dir,
               RISK_SERVICE_URL=dead, DECISION_SERVICE_URL=dead, LIMIT_SERVICE_URL=dead)
    proc = subprocess.Popen(["java", "-jar", jar], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base, up = f"http://127.0.0.1:{iso_port}", False
        for _ in range(90):
            try:
                with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1)
        check("isolated portfolio-service came up over the copied book", up, "health never green")
        if up:
            for path, label in (("rating", "RATING"), ("credit-proposal", "CREDIT_PROPOSAL"),
                                ("limits", "LIMITS"), ("raroc", "RAROC")):
                st, err = call("POST", f"/api/exports/{path}", actor="export.batch", base=base)
                check(f"{label} feed refuses with 502 when its source of truth is unreadable",
                      st == 502, f"{st} {err}")
                check(f"{label} 502 names the unreadable upstream (operator can retry knowingly)",
                      st == 502 and isinstance(err, dict)
                      and ("unavailable" in json.dumps(err).lower() or "refused" in json.dumps(err).lower()),
                      str(err))
            st, iso_batches = call("GET", "/api/exports/batches", base=base)
            keys = [b["idempotencyKey"] for b in (iso_batches or [])]
            check("NO batch was persisted by any refused feed (a short file never reaches the wire)",
                  st == 200 and not any(k.startswith(("ERM:OBLIGOR_RATING", "CRM:CREDIT_PROPOSAL",
                                                      "CORE_BANKING:LIMIT_SANCTION", "EDW:RAROC_PERFORMANCE"))
                                        for k in keys),
                  str(keys))
            # A self-contained feed is unaffected by the upstream outage — the refusal is scoped to
            # the feeds that actually quote a foreign figure, not a blanket export outage.
            st, iso_gl = call("POST", "/api/exports/finance-gl", actor="export.batch", base=base)
            check("a self-contained feed (finance-gl) still generates during the same outage",
                  st == 200 and iso_gl["destination"] == "FINANCE_GL", f"{st}")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
        # Never leave a full copy of the live book behind in the repo's data directory.
        shutil.rmtree(iso_dir, ignore_errors=True)


# ===========================================================================================
print("\n== 9. CLOSING INVARIANTS — exporting a figure never moves it ==")

st, rs_final = call("GET", f"/risk/api/risk/{REF}")
rs_final = must(st, rs_final, "final risk summary")
rs_before = RISK[REF]
check("authoritative rating grade UNCHANGED by the RATING export",
      rs_final["rating"]["finalGrade"] == rs_before["rating"]["finalGrade"],
      f"{rs_before['rating']['finalGrade']} -> {rs_final['rating']['finalGrade']}")
check("authoritative PD / LGD / EAD UNCHANGED by the RATING export",
      rs_final["rating"]["pd"] == rs_before["rating"]["pd"]
      and rs_final["rating"]["lgd"] == rs_before["rating"]["lgd"]
      and rs_final["rating"]["ead"] == rs_before["rating"]["ead"],
      f"{rs_before['rating']['pd']} -> {rs_final['rating']['pd']}")
check("capital RWA / capitalRequired UNCHANGED by the RATING export",
      rs_final["capital"]["rwa"] == rs_before["capital"]["rwa"]
      and rs_final["capital"]["capitalRequired"] == rs_before["capital"]["capitalRequired"],
      f"{rs_before['capital']['rwa']} -> {rs_final['capital']['rwa']}")
check("pricing of record (recommendedRate / RAROC / hurdle) UNCHANGED by the RAROC export",
      rs_final["pricing"]["recommendedRate"] == rs_before["pricing"]["recommendedRate"]
      and rs_final["pricing"]["raroc"] == rs_before["pricing"]["raroc"]
      and rs_final["pricing"]["hurdleRaroc"] == rs_before["pricing"]["hurdleRaroc"],
      f"{rs_before['pricing']['recommendedRate']} -> {rs_final['pricing']['recommendedRate']}")

st, prop_final = call("GET", f"/decision/api/decisions/{REF}/credit-proposal")
check("credit proposal of record UNCHANGED by the CREDIT_PROPOSAL export (same id + version)",
      st == 200 and prop_final["id"] == PROPOSAL[REF]["id"]
      and prop_final["version"] == PROPOSAL[REF]["version"],
      f"{PROPOSAL[REF]['id']}v{PROPOSAL[REF]['version']} -> {prop_final.get('id')}v{prop_final.get('version')}")

st, nodes_final = call("GET", f"/limits/api/limits/by-application?applicationRef={REF}")
check("sanctioned limit tree UNCHANGED by the LIMITS export (same nodes, same balances)",
      st == 200 and json.dumps([{k: n[k] for k in ("reference", "sanctionedAmount", "baseAmount",
                                                   "outstanding", "cumulativeDrawn", "reserved", "status")}
                                for n in nodes_final], sort_keys=True)
      == json.dumps([{k: n[k] for k in ("reference", "sanctionedAmount", "baseAmount",
                                        "outstanding", "cumulativeDrawn", "reserved", "status")}
                     for n in LIMITS[REF]], sort_keys=True),
      f"{st}")

st, exp_final = call("GET", f"/portfolio/api/portfolio/exposures/{REF}")
exp_before = [e for e in BOOK if e["applicationReference"] == REF][0]
check("booked exposure UNCHANGED by every export (grade / EAD / RWA / capitalRequired)",
      st == 200 and exp_final["finalGrade"] == exp_before["finalGrade"]
      and exp_final["ead"] == exp_before["ead"] and exp_final["rwa"] == exp_before["rwa"]
      and exp_final["capitalRequired"] == exp_before["capitalRequired"],
      f"{st}")


print(f"\n== exports extended (ready APIs): {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
