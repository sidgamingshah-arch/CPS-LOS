#!/usr/bin/env python3
"""
Decisioning loop closure — e2e (P1 track 2).

Three connected additions to the credit-decision lane, all behaviour-preserving
(inert unless the new path is exercised):

  1. CONDITIONAL_APPROVE (or APPROVE) carrying structured conditions of sanction
     materialises them into the pre-disbursement CP register (source=SANCTION),
     so the existing gate enforces them. A blank facilityRef fans out to every
     facility on the deal.
  2. A sanction letter is generated from the approved decision through the
     existing DocGen machinery — DRAFT + advisory, quoting the deterministic
     approved facilities/pricing + conditions, human-confirmed with maker≠checker.
  3. A COMMITTEE authority tier (flagged in the DOA_MATRIX pack) requires a
     QUORUM of distinct approving votes; the router of the deal cannot vote and
     no member votes twice (SoD); the decision finalises only on quorum.
     Since R3 that quorum is NOT a second state machine in decision-service: routing a
     committee tier CONVENES a multi-actor approval gate on the lifecycle's approval stage
     in workflow-service's WorkflowEngine, and every vote is recorded there — so the gate's
     actorType derivation, SoD, tally and stage transition are the engine's, and block /
     unblock / send-back / withdraw / SLA act on the committee as on any other stage. These
     assertions check the gate from BOTH ends: the decision-service contract above is
     unchanged, and the engine really holds the state behind it.
     3d-3g pin the committee to the ROUND that decides it: a decided committee's /votes is its
     deciding round even after a send-back re-arms the gate (and the re-armed gate is fed by a
     re-route, never by reopening the decided decision); a convergence finalisation (the gate at
     quorum, the decision still pending) refuses a DECLINE, a withdrawn deal and the router, refuses an
     approving request whose outcome is not the round's (409 CONVERGENCE_OUTCOME_MISMATCH, both ways:
     APPROVE on a conditional round, CONDITIONAL_APPROVE on an unconditional one) rather than replacing
     it, and takes outcome / rationale / conditions from the engine's round, stamped SYSTEM; every approving
     member's structured conditions of sanction reach the CP register, not only the closer's; and a
     committee round recorded before the engine (planted in the live decision.db, because today's
     API cannot produce one) is never restarted at zero on a fresh gate.

  0. DoA ON THE DEAL TOTAL and THE COMMITTEE-CLASS INVARIANT, first, on the SEEDED IN-RBI pack (whose
     levels declare no committee): (b) a single facility routes on its requested amount, byte-identical to
     before, single signatory at quorum 1; (a) a 200M + 150M deal routes on the SUM (350M) to
     CREDIT_COMMITTEE — a tier above the primary alone — as a committee of quorum 2; (c) a USD facility is
     converted at limit-service's table and the rate cited; (d) a currency the table cannot convert is a
     409 naming it, with no decision row written; (e) the open-ended BOARD_COMMITTEE tier is a committee
     whose rule text says "no upper limit", the router's vote is 403, one vote leaves it pending, a second
     decides it, and DECISION_RECORDED is SYSTEM naming both members; (e') a pack with no open-ended tier
     can no longer be AUTHORED (config's DoaMatrixValidator, 400 — so the true fall-through is unreachable
     from a governed pack) and the active pack is unchanged by the refusal. Every deal's figures of record
     (GET /risk/api/risk/{ref}: grade, PD, LGD, recommended rate, RAROC) are byte-identical before the
     route and after the decision.
  0j/0k. The two refute minors a governed pack can no longer produce, PLANTED on a transient active pack in
     the live config.db (and a PENDING row in decision.db), because an already-active legacy pack is never
     re-judged by DoaMatrixValidator: (0j) a tier the pack DECLARES committee: true at quorum 1 routes as a
     committee of two (DoaRouter's committee floor max(2, declared, committee_default_quorum)), not of one;
     (0k) an authority off the Authorities ladder (rank -1, which every role used to satisfy) is refused at
     route (409 UNKNOWN_AUTHORITY, no row) and at decide (409, for the lowest role and a CRO alike, nothing
     recorded), and the same deal re-routed under the governed pack decides normally. SKIPPED, and said so,
     when the live databases are not reachable from the harness.
  0n. A scheme tag cannot LOWER the approving authority (Theme K review fix). A deal's scheme is a tag the RM types
     at origination and picks a scheme-scoped DOA_MATRIX level, so: (a) DoaMatrixValidator refuses at draft (400) a
     scoped level below the unscoped ladder's authority for its max_amount at its min_grade, and the refusal writes
     nothing; (b) a scoped level that RAISES the authority is authored and signed, a deal tagged with its scheme
     routes to it (routingBasis.scopedDoaLevel, lifted false) and an untagged deal on the same pack routes
     byte-identically to the ladder (no scopedDoaLevel key); (c) a LOWER scoped level PLANTED on a transient active
     pack in the live config.db (a governed pack can no longer carry it) is LIFTED at routing to the ladder's
     authority — the rule text says so, routingBasis.scopedDoaLevel and the APPROVAL_ROUTED detail record scoped vs
     ladder, the exposure-norms preview reports the same — and the figures of record are byte-identical. (c) is
     SKIPPED, and said so, when the live databases are not reachable from the harness. (a') The draft check is the
     router's rule, not stricter: a level's amount band bounds its reach — an RM_HEAD level with max_amount in the
     CREDIT_OFFICER band but max_amount_band at the RM_HEAD ceiling carries no finding (with or without the band in
     the matrix currency), while the same level with no band, a band in another currency, or a band reaching into the
     CREDIT_OFFICER band is refused; (d) that band-bounded level is authored and dual-signed, a tagged deal inside the
     band matches it and is not lifted, and a tagged deal above the band routes on the ladder with no scopedDoaLevel.
  0l. A route holds no database connection across its upstream reads (DecisionService.initiate is reads
     outside any transaction, then one short re-check + write): on a route made slow by 120 planted live
     siblings (one origination envelope read each), a probe reading decision-service in a tight loop never
     waits for the route; the route still aggregates every sibling; and (b) a sibling DECIDED while the route
     is in flight makes its write 409 ROUTING_MOVED (the write re-checks the aggregate the held connection used
     to freeze), nothing written, and a re-route then routes. The planted rows are removed afterwards.
  0m. A committee VOTE holds no database connection across the workflow engine (decide() on the committee
     path is admission + engine calls outside any transaction, then one short re-check + write): on votes made
     slow by 15000 recorded dissents PLANTED on the round in the live workflow.db (returned with every gate
     read and recordApproval), a probe reading decision-service in a tight loop never waits for either vote
     (the pending one or the quorum-meeting one); the router and a repeat voter are still 403, the second
     member decides it BY COMMITTEE with the same trail (two HUMAN COMMITTEE_VOTE_CAST, one SYSTEM
     DECISION_RECORDED naming both), and the figures of record are byte-identical. The planted rows are
     removed afterwards; SKIPPED, and said so, when workflow.db is not reachable from the harness.

The committee DOA_MATRIX flag is authored into a transient IN-RBI pack version at
the start and RESTORED in a finally block. Since P0-3a a v1-shaped pack (no declared
currency, committee-class tiers declaring no committee) cannot be authored, so every
transient pack and the restore are in DoaMatrixValidator's form (scripts/doa_governed.py):
the same tiers, the jurisdiction-default currency routing already converts into, and the
committee-class tiers declaring the quorum 2 the credit-decision invariant already enforces —
credit decisions route byte-identically on it. This suite is registered LAST in run_regression.
"""
import copy

from doa_governed import COMMITTEE_CLASS, governed, routing_keys  # DoaMatrixValidator's form (P0-3a)
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def line(v):
    return {"value": v, "sourceDocument": "dec.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def gate_of(ref, stage="APPROVAL"):
    """The engine's approval gate behind a committee decision (workflow-service, not this one)."""
    st, g = call("GET", f"/workflow/api/workflow/instances/{ref}/approval-gates/{stage}")
    return st, g


def wf_stages(ref):
    st, v = call("GET", f"/workflow/api/workflow/instances/{ref}")
    if st != 200 or not isinstance(v, dict):
        return {}, {}
    return {x["stageKey"]: x for x in v["stages"]}, v["instance"]


def new_counterparty(suffix, jurisdiction="IN-RBI"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Decisioning {suffix} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"DEC{suffix}",
        "jurisdiction": jurisdiction, "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "cp")


def rated_deal(suffix, amount, extra_facilities=(), priced=False, currency="INR", jurisdiction="IN-RBI",
               counterparty=None, scheme=None):
    """cp -> app [-> extra facilities] -> spread -> confirm -> rate -> rating/confirm [-> capital -> pricing];
    returns (ref, facility_ref of the primary).

    `extra_facilities` is a list of (facilityType, amount, currency) added as further MAIN-LINE proposed
    facilities before the deal is rated. `priced=True` makes the deal UNSECURED (so its RWA, and with it
    the RAROC of record, is non-zero and the route carries no below-hurdle deviation) and runs capital +
    pricing, so the figures of record include a recommended rate and a RAROC to hold constant.
    `currency` is the application's headline currency (the primary facility's); `counterparty` reuses an
    existing obligor (a fresh one per deal otherwise); `scheme` tags the application (Theme K) — absent, the
    request carries no scheme key at all, exactly as before."""
    cp = counterparty if counterparty is not None else new_counterparty(suffix, jurisdiction)
    secured = not priced
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": jurisdiction, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": currency, "tenorMonths": 60, "purpose": "Capex",
        "collateralType": "PROPERTY" if secured else None, "collateralValue": amount * 1.5 if secured else 0,
        "secured": secured, **({"scheme": scheme} if scheme else {})}, actor="rm.user")
    ref = must(st, app, "app")["reference"]
    for ftype, famt, fccy in extra_facilities:
        must(*call("POST", f"/origination/api/applications/{ref}/facilities",
                   {"facilityType": ftype, "amount": famt, "currency": fccy, "tenorMonths": 12,
                    "purpose": "Additional main-line facility"}, actor="rm.user"),
             f"add a {fccy} {ftype} facility to {ref}")
    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        per("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    if priced:
        must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital for {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing for {ref}")
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities")
    return ref, facs[0]["reference"]


# ============================================================ DoA on the deal total — helpers
# A re-derivation of DoaRouter.route + DoaRouter.enforceCommitteeClass from the pack AS SERVED by
# config-service, so the assertions below compare the decision against the matrix, not against a
# second copy of the code's constants.
GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
LADDER = ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE"]
AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
COMMITTEE_CLASS = {"CREDIT_COMMITTEE", "BOARD_COMMITTEE"}
FX_SOURCE = "limit-service /api/limits/eod/fx"
BASIS_SUM = "SUM_OF_MAIN_LINE_FACILITIES"


def grade_index(g):
    g = str(g or "").upper()
    return GRADES.index(g) if g in GRADES else len(GRADES) - 1   # unknown grade treated as worst


def amount_clause(mx):
    if mx != mx or mx == float("inf") or mx >= 1e300:
        return "amount with no upper limit"
    return f"amount <= {mx:.0f}"


def expected_routing(payload, amount, grade, has_deviation):
    """(authority, ruleApplied, committee, quorum) the credit-decision route must produce."""
    lvls = payload.get("levels") or []
    base, rule = "BOARD_COMMITTEE", "amount/grade exceeded all delegated tiers"
    for lv in lvls:
        mx = float(lv["max_amount"])
        if amount <= mx and grade_index(grade) <= grade_index(lv.get("min_grade")):
            base = lv["authority"]
            rule = f"{amount_clause(mx)} and grade >= {lv.get('min_grade')} -> {base}"
            break
    final = base
    if has_deviation and payload.get("deviation_escalates_one_level") is True:
        final = LADDER[min(LADDER.index(base) + 1, len(LADDER) - 1)] if base in LADDER else base
        rule = f"{rule}; deviation present -> escalated to {final}"
    declared_committee, declared_quorum = False, 0
    for lv in lvls:
        if str(lv.get("authority")).upper() == final.upper():
            declared_committee = lv.get("committee") is True
            declared_quorum = int(lv.get("quorum") or 0)
            break
    default_q = int(payload.get("committee_default_quorum") or 2)
    # One committee formula for a committee-class authority AND for any level declaring committee: true
    # (DoaRouter.committeeQuorum, refute minor 2): a committee is never a quorum of one.
    if final in COMMITTEE_CLASS or declared_committee:
        return final, rule, True, max(2, declared_quorum, default_q)
    return final, rule, False, 1


def fx_rates():
    st, fx = call("GET", "/limits/api/limits/eod/fx")
    fx = must(st, fx, "limit-service FX table")
    return {str(k).upper(): float(v) for k, v in (fx.get("rates") or {}).items()}


def figures_of_record(ref):
    """The authoritative figures — GET /risk/api/risk/{ref} (the risk summary; there is no /summary path).
    Returns (status, the five named figures, the whole body serialised)."""
    st, rs = call("GET", f"/risk/api/risk/{ref}")
    if st != 200 or not isinstance(rs, dict):
        return st, None, None
    rt, pr = rs.get("rating") or {}, rs.get("pricing") or {}
    figs = {"finalGrade": rt.get("finalGrade"), "pd": rt.get("pd"), "lgd": rt.get("lgd"),
            "recommendedRate": pr.get("recommendedRate"), "raroc": pr.get("raroc")}
    return st, figs, json.dumps(rs, sort_keys=True)


def figures_present(snap):
    st, figs, _ = snap
    return st == 200 and figs is not None and all(figs[k] is not None for k in figs)


def check_figures_unchanged(label, before, after):
    check(f"{label}: non-vacuity — GET /risk/api/risk/{{ref}} is 200 with a rating AND a pricing of record,"
          " before and after", figures_present(before) and figures_present(after),
          f"before={before[:2]} after={after[:2]}")
    check(f"{label}: INVARIANT — grade, PD, LGD, recommended rate and RAROC (and the whole risk summary)"
          " byte-identical before the route and after the decision",
          before[1] == after[1] and before[2] == after[2], f"{before[1]} -> {after[1]}")


_PREFERRED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot"]


def actor_roles():
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE")
    recs = must(st, recs, "ACTOR_ROLE master")
    return {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
            for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}


def committee_members(authority, router, n):
    """`n` distinct members holding `authority`'s rank, read from ACTOR_ROLE at run time, NEVER the
    router. The named seeded members come first; demo.user (the demo super-user persona, whose committee
    roles are open owner decision (h)7) is only ever the last resort."""
    need = AUTH_RANK.get(str(authority), 99)
    held = actor_roles()
    eligible = [a for a, roles in held.items()
                if a and a.lower() != str(router or "").lower()
                and any(AUTH_RANK.get(str(x), -1) >= need for x in roles)]
    ordered = ([a for a in _PREFERRED_MEMBERS if a in eligible]
               + sorted(a for a in eligible if a not in _PREFERRED_MEMBERS and a != "demo.user")
               + (["demo.user"] if "demo.user" in eligible else []))
    return ordered[:n]


def committee_round(ref, d, rationale):
    """Vote a routed committee to a decision with distinct eligible members (router excluded).
    Returns (voters, the decision after the last vote, the decision after the FIRST vote)."""
    members = committee_members(d["requiredAuthority"], d.get("routedBy"), int(d.get("quorumRequired") or 2))
    voters, first, last = [], None, d
    for m in members:
        st, last = call("POST", f"/decision/api/decisions/{ref}/decide",
                        {"outcome": "APPROVE", "role": d["requiredAuthority"], "rationale": f"{rationale} ({m})"},
                        actor=m)
        last = must(st, last, f"committee vote by {m} on {ref}")
        voters.append(m)
        first = first or last
        if last.get("status") == "DECIDED":
            break
    return voters, last, first


def decide_as_routed(ref, d, rationale, single_actor="credit.officer"):
    if d.get("committeeMode"):
        _, last, _ = committee_round(ref, d, rationale)
        return last
    st, out = call("POST", f"/decision/api/decisions/{ref}/decide",
                   {"outcome": "APPROVE", "role": d["requiredAuthority"], "rationale": rationale},
                   actor=single_actor)
    return must(st, out, f"single-signatory decision on {ref}")


def routed_event(ref):
    st, t = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    t = t if st == 200 and isinstance(t, list) else []
    ev = [e for e in t if e.get("eventType") == "APPROVAL_ROUTED"]
    return t, ((ev[0].get("detail") or {}) if ev else None), len(ev)


# ============================================================ committee-pack author/restore

st, cur = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
cur = must(st, cur, "current DOA_MATRIX")
original_payload = copy.deepcopy(cur["payload"])
pack_code = cur["code"]
levels = cur["payload"]["levels"]


def max_for(auth):
    for lv in levels:
        if lv.get("authority") == auth:
            return lv.get("max_amount")
    return None


rm_max = max_for("RM_HEAD") or 50_000_000
co_max = max_for("CREDIT_OFFICER") or 250_000_000
cc_max = max_for("CREDIT_COMMITTEE") or 1_000_000_000
committee_amount = (co_max + cc_max) / 2.0     # lands in the CREDIT_COMMITTEE band
officer_amount = (rm_max + co_max) / 2.0       # lands in the CREDIT_OFFICER band (single signatory)


def author_committee_pack():
    payload = governed(original_payload)
    for lv in payload["levels"]:
        if lv.get("authority") == "CREDIT_COMMITTEE":
            lv["committee"] = True
            lv["quorum"] = 2
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": payload},
                     actor="pack.author.alice")
    draft = must(st, draft, "author committee pack")
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    st, signed = call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")
    must(st, signed, "sign committee pack")


def restore_original_pack():
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code,
                      "payload": governed(original_payload)}, actor="pack.author.alice")
    if st != 200:
        print(f"  WARN  could not re-author original DOA_MATRIX ({st})")
        return
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")


# ---- 3g's PRE-ENGINE fixture, routed BEFORE the committee pack is authored ----
# A committee decision recorded before the committee moved into the engine has committee_mode=1, no
# approval_gate_stage_key, local committee_votes rows with no engine id, and NO gate armed in the
# engine. Today's API cannot produce that (route is fail-loud and always arms a gate for a committee
# tier), so 3g plants it: these two deals are routed in the CREDIT_OFFICER band — a single-signatory
# tier, which arms no gate — and 3g then flips their rows to a quorum-2 CREDIT_COMMITTEE in the live
# decision.db. (They used to be routed in the CREDIT_COMMITTEE band under the seeded pack, which was
# single-approver there; the committee-class invariant now makes ANY CREDIT_COMMITTEE route a committee
# with a gate, so only an individual tier can stand in for "routed, no gate".)
LEGACY_REF, _ = rated_deal("CMTL", officer_amount)
LEGACY_ROUTED = must(*call("POST", f"/decision/api/decisions/{LEGACY_REF}/route", actor="credit.ops"),
                     "route the pre-engine fixture (single-signatory tier, no gate)")
LEGACY_ZERO_REF, _ = rated_deal("CMTZ", officer_amount)
LEGACY_ZERO_ROUTED = must(*call("POST", f"/decision/api/decisions/{LEGACY_ZERO_REF}/route", actor="credit.ops"),
                          "route the zero-vote pre-engine fixture (single-signatory tier, no gate)")
# 3h's fixture: a committee-class decision routed as a SINGLE SIGNATORY before the committee-class invariant
# (committee_mode = 0, decision_mode NULL) — planted from a single-signatory route, like 3g's.
LEGACY_SINGLE_REF, _ = rated_deal("CMTS", officer_amount)
LEGACY_SINGLE_ROUTED = must(*call("POST", f"/decision/api/decisions/{LEGACY_SINGLE_REF}/route", actor="credit.ops"),
                            "route the legacy single-signatory fixture (no gate)")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECISION_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "decision.db")


def author_doa(payload, label):
    """Author + dual-sign a transient IN-RBI DOA_MATRIX version (restored in the finally block)."""
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": payload},
                     actor="pack.author.alice")
    draft = must(st, draft, f"author {label}")
    did = draft["id"]
    must(*call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty"),
         f"policy sign-off of {label}")
    must(*call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol"),
         f"model-risk sign-off of {label}")


def run_matrix_currency_and_aggregate(payload, pk, l1, l2, l3):
    """(f) the matrix currency, (g) the facility of record, (h) the obligor aggregate, (i) no governed pack —
    each on the SEEDED IN-RBI pack, each an assertion the pre-fix routing failed."""
    # ---- (f) the matrix is evaluated in ITS currency, never the deal's headline currency ----
    print("\n== 0f. DoA in the MATRIX's currency: a USD headline cannot push an exposure down the tiers ==")
    fx = fx_rates()
    usd_inr = fx.get("USD", 0.0) / (fx.get("INR") or 1.0)
    usd_amt = 5_000_000
    inr_leg = 800_000_000
    usd_in_inr = round(usd_amt * usd_inr, 2)
    total_inr = usd_in_inr + inr_leg
    want_src = "PACK" if (payload.get("currency") or payload.get("matrix_currency")) else "JURISDICTION_DEFAULT"
    check("(f) non-vacuity: USD 5M + INR 800M is past l3 in INR, yet its figure IN USD sits inside the RM_HEAD"
          " band — the gap a deal-currency comparison opened",
          usd_inr > 1 and total_inr > l3 and total_inr / usd_inr <= l1, str((usd_inr, total_inr, l1, l3)))
    uref, _ = rated_deal("MCU", usd_amt, extra_facilities=[("WORKING_CAPITAL", inr_leg, "INR")], currency="USD")
    tref, _ = rated_deal("MCI", usd_in_inr, extra_facilities=[("WORKING_CAPITAL", inr_leg, "INR")])
    st, u = call("POST", f"/decision/api/decisions/{uref}/route", actor="credit.ops")
    u = must(st, u, "(f) route the USD-headline deal")
    st, t = call("POST", f"/decision/api/decisions/{tref}/route", actor="credit.ops")
    t = must(st, t, "(f) route its INR-headline twin")
    ub = u.get("routingBasis") or {}
    uexp = expected_routing(payload, total_inr, u.get("finalGrade"), bool(u.get("deviations")))
    check("(f) the USD-headline deal routes on the INR total to " + str(uexp[0]) + " (BOARD_COMMITTEE on IN-RBI) as"
          " a committee of quorum >= 2 — not RM_HEAD on its USD figure",
          u["requiredAuthority"] == uexp[0] == "BOARD_COMMITTEE" and u["committeeMode"] is True
          and u["quorumRequired"] >= 2 and u.get("decisionMode") == "COMMITTEE",
          str({k: u.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired", "routedExposure")}))
    check("(f) routingBasis is in the matrix currency (INR, source " + want_src + ") with the deal currency"
          " (USD) and the deal-currency figure recorded separately",
          ub.get("currency") == "INR" and ub.get("matrixCurrency") == "INR"
          and ub.get("matrixCurrencySource") == want_src and ub.get("dealCurrency") == "USD"
          and abs(float(u.get("routedExposure") or 0) - total_inr) < 0.01
          and abs(float(ub.get("dealExposureInDealCurrency") or 0) - total_inr / usd_inr) < 1.0
          and ub.get("fxSource") == FX_SOURCE,
          str({k: ub.get(k) for k in ("currency", "matrixCurrency", "matrixCurrencySource", "dealCurrency",
                                      "dealExposureInDealCurrency", "fxSource")}))
    ulines = ub.get("facilities") or []
    check("(f) the USD facility is converted INTO INR at rate(USD)/rate(INR) and cited; the INR leg at 1.0",
          any(f.get("currency") == "USD" and abs(float(f.get("fxRate") or 0) - usd_inr) < 1e-9
              and f.get("convertedAmount") == usd_in_inr for f in ulines)
          and any(f.get("currency") == "INR" and f.get("fxRate") == 1.0 and f.get("convertedAmount") == inr_leg
                  for f in ulines), json.dumps(ulines))
    check("(f) ...the SAME tier, committee mode and quorum as its INR-headline twin (INR 415M + INR 800M)",
          u["requiredAuthority"] == t["requiredAuthority"] and u["committeeMode"] == t["committeeMode"]
          and u["quorumRequired"] == t["quorumRequired"]
          and abs(float(u.get("routedExposure") or 0) - float(t.get("routedExposure") or 0)) < 0.01,
          str((u["requiredAuthority"], t["requiredAuthority"], u.get("routedExposure"), t.get("routedExposure"))))
    st, rr = call("POST", f"/decision/api/decisions/{uref}/decide",
                  {"outcome": "APPROVE", "role": "RM_HEAD", "rationale": "one signature on a committee deal"},
                  actor="rm.head")
    check("(f) rm.head can no longer decide it alone (rank refusal 403); it stays PENDING_APPROVAL",
          st == 403 and decision_status(uref) == "PENDING_APPROVAL", f"{st} {rr}")
    decide_as_routed(uref, u, "matrix-currency committee")
    decide_as_routed(tref, t, "matrix-currency twin")

    # ---- (g) a single facility routes on its CURRENT amount (the facility of record) ----
    print("\n== 0g. A single facility routes on its current amount, not the never-updated requestedAmount ==")
    small = round(l1 * 0.8)      # 40M on IN-RBI: RM_HEAD on its own
    grown = round(l2 * 0.96)     # 240M: inside the CREDIT_OFFICER band
    gref, gfac = rated_deal("SFA", small)
    must(*call("POST", f"/limits/api/limits/build/{gref}", actor="credit.ops"), "(g) limit tree")
    am = must(*call("POST", f"/decision/api/amendments/{gref}/propose",
                    {"facilityRef": gfac, "newAmount": grown, "reason": "pre-sanction re-sizing"}, actor="rm.user"),
              "(g) propose the pre-sanction increase")
    must(*call("POST", f"/decision/api/amendments/{am['id']}/approve", {"comment": "re-sized"},
               actor="credit.officer"), "(g) approve the increase at its individual tier")
    st, gfacs = call("GET", f"/origination/api/applications/{gref}/facilities")
    gfacs = must(st, gfacs, "(g) facilities")
    st, gapp = call("GET", f"/origination/api/applications/{gref}")
    gapp = must(st, gapp, "(g) application")
    check("(g) non-vacuity: ONE facility, now at its amended amount, while requestedAmount is still the original",
          len(gfacs) == 1 and gfacs[0]["amount"] == grown and gapp.get("requestedAmount") == small,
          str(([f.get("amount") for f in gfacs], gapp.get("requestedAmount"))))
    st, g = call("POST", f"/decision/api/decisions/{gref}/route", actor="credit.ops")
    g = must(st, g, "(g) route the amended single-facility deal")
    gexp = expected_routing(payload, grown, g.get("finalGrade"), bool(g.get("deviations")))
    small_exp = expected_routing(payload, small, g.get("finalGrade"), bool(g.get("deviations")))
    glines = (g.get("routingBasis") or {}).get("facilities") or []
    check("(g) routedExposure is the facility's CURRENT amount (240M), routed to its tier — not the requested 40M's",
          g.get("routedExposure") == grown and g["requiredAuthority"] == gexp[0]
          and AUTH_RANK[gexp[0]] > AUTH_RANK.get(small_exp[0], 0) and g.get("amount") == small,
          str((g.get("routedExposure"), g["requiredAuthority"], gexp[0], small_exp[0], g.get("amount"))))
    check("(g) the facility is cited and COUNTED at that amount; no line is 'not counted' while routing below it",
          [f.get("reference") for f in glines] == [gfac]
          and glines[0].get("counted") is True and glines[0].get("amount") == grown
          and not any(f.get("counted") is False and float(f.get("amount") or 0) > float(g.get("routedExposure") or 0)
                      for f in glines), json.dumps(glines))
    decide_as_routed(gref, g, "re-sized single facility")

    # ---- (h) the OBLIGOR's aggregate: one exposure split across sibling applications ----
    print("\n== 0h. DoA on the obligor's aggregate: sibling applications on one counterparty are summed ==")
    piece = round(l1 * 0.9)              # 45M on IN-RBI: the RM_HEAD band on its own
    n = int(l2 // piece) + 1             # 6: n x 45M = 270M crosses l2 into the CREDIT_COMMITTEE band
    obligor = new_counterparty("SPLT")
    rows = []
    for k in range(1, n + 1):
        r, _ = rated_deal(f"SPL{k}", piece, counterparty=obligor)
        d = must(*call("POST", f"/decision/api/decisions/{r}/route", actor="credit.ops"), f"(h) route sibling {k}")
        rows.append((r, d))
        if k < n:
            decide_as_routed(r, d, f"sibling {k}")
    first_ref, first = rows[0]
    last_ref, last = rows[-1]
    agg = piece * n
    piece_exp = expected_routing(payload, piece, first.get("finalGrade"), bool(first.get("deviations")))
    last_exp = expected_routing(payload, agg, last.get("finalGrade"), bool(last.get("deviations")))
    check("(h) non-vacuity: one piece alone is an individual tier; the obligor's aggregate is a committee tier",
          piece_exp[0] in ("RM_HEAD", "CREDIT_OFFICER") and last_exp[0] == "CREDIT_COMMITTEE" and agg > l2,
          str((piece_exp[0], last_exp[0], agg, l2)))
    check("(h) the first application (no live sibling yet) routes on its own deal total",
          first.get("routedExposure") == piece and first["requiredAuthority"] == piece_exp[0]
          and (first.get("routingBasis") or {}).get("routedOn") == "DEAL_TOTAL",
          str((first.get("routedExposure"), first["requiredAuthority"])))
    check("(h) each further sibling routes on the running aggregate (45M x k)",
          [d.get("routedExposure") for _, d in rows] == [piece * k for k in range(1, n + 1)],
          str([d.get("routedExposure") for _, d in rows]))
    lb = last.get("routingBasis") or {}
    lagg = lb.get("obligorAggregate") or {}
    members = lagg.get("members") or []
    check(f"(h) the {n}th 45M application routes CREDIT_COMMITTEE as a committee on the aggregate ({agg:.0f})",
          last["requiredAuthority"] == "CREDIT_COMMITTEE" and last["committeeMode"] is True
          and last["quorumRequired"] >= 2 and last.get("routedExposure") == agg,
          str({k: last.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired", "routedExposure")}))
    check("(h) routingBasis records the aggregate: routedOn OBLIGOR_AGGREGATE, the deal's own share, and every live"
          " sibling counted at its exposure",
          lb.get("routedOn") == "OBLIGOR_AGGREGATE" and lb.get("dealExposure") == piece
          and lagg.get("counterpartyRef") == obligor["reference"]
          and sorted(m.get("applicationReference") for m in members) == sorted(r for r, _ in rows[:-1])
          and all(m.get("counted") is True and m.get("exposure") == piece for m in members)
          and lagg.get("otherLiveExposure") == piece * (n - 1), json.dumps(lagg)[:600])
    decide_as_routed(last_ref, last, "aggregate committee")

    # ---- (i) no governed DOA_MATRIX for the jurisdiction: 409, nothing routed under a fallback ----
    print("\n== 0i. A jurisdiction with no effective DOA_MATRIX is refused, never routed under a fallback ==")
    nj = "SG-MAS"
    st_pack, _ = call("GET", f"/config/api/rulepacks?jurisdiction={nj}&type=DOA_MATRIX")
    nref, _ = rated_deal("NDOA", 200_000_000, jurisdiction=nj)
    st, nrisk = call("GET", f"/risk/api/risk/{nref}")
    check(f"(i) non-vacuity: config-service has NO effective DOA_MATRIX for {nj} (404), and the deal holds a"
          " confirmed rating (so a refusal is not the rating gate)",
          st_pack == 404 and st == 200 and ((nrisk or {}).get("rating") or {}).get("confirmed") is True,
          str((st_pack, st, ((nrisk or {}).get("rating") or {}).get("confirmed"))))
    st, r = call("POST", f"/decision/api/decisions/{nref}/route", actor="credit.ops")
    check(f"(i) routing refuses with 409 NO_GOVERNED_DOA naming {nj} — not CREDIT_OFFICER under fallback_doa_matrix v0",
          st == 409 and "NO_GOVERNED_DOA" in str(r) and nj in str(r), f"{st} {r}")
    st, h = call("GET", f"/decision/api/decisions/{nref}/history")
    st2, _ = call("GET", f"/decision/api/decisions/{nref}")
    check("(i) no decision row was written (history empty, latest 404)", st == 200 and h == [] and st2 == 404,
          str((st, h, st2)))


def decision_status(ref):
    st, d = call("GET", f"/decision/api/decisions/{ref}")
    return (d or {}).get("status") if st == 200 and isinstance(d, dict) else None


def run_doa_total_section():
    """DoA ON THE DEAL TOTAL (5.5-3(a)) and THE COMMITTEE-CLASS INVARIANT (P0-3a), on the SEEDED IN-RBI pack
    — whose levels declare no committee anywhere — and then on a transient pack with no open-ended tier
    (the true fall-through). Every deal holds its figures of record constant across route + decision."""
    print("\n== 0. DoA on the deal total and committee class (seeded IN-RBI DOA_MATRIX) ==")
    st, pk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    pk = must(st, pk, "the DOA_MATRIX pack the routes will read")
    payload = pk["payload"]
    by_auth = {lv.get("authority"): lv for lv in payload.get("levels") or []}
    # The seeded v1 declares no committee anywhere; once any suite has restored it in DoaMatrixValidator's
    # form, the committee-class tiers declare exactly the quorum 2 the invariant enforces. Both are asserted.
    declares_committee = any(lv.get("committee") for lv in payload.get("levels") or [])
    if not declares_committee:
        check("non-vacuity: the seeded pack declares NO committee on any level, so every committee below is the"
              " invariant's, not the pack's",
              True, "")
    else:
        check("the active pack is the seeded one in DoaMatrixValidator's form: only the committee-class tiers"
              " declare a committee, each at quorum 2 (what the invariant enforces), so routing is unchanged",
              all(str(lv.get("authority")) in COMMITTEE_CLASS and lv.get("quorum") == 2
                  for lv in payload.get("levels") or [] if lv.get("committee"))
              and all(lv.get("committee") is True for lv in payload.get("levels") or []
                      if str(lv.get("authority")) in COMMITTEE_CLASS),
              str([(lv.get("authority"), lv.get("committee"), lv.get("quorum")) for lv in payload.get("levels") or []]))
    l1 = float(by_auth["RM_HEAD"]["max_amount"])
    l2 = float(by_auth["CREDIT_OFFICER"]["max_amount"])
    l3 = float(by_auth["CREDIT_COMMITTEE"]["max_amount"])
    primary_amt = round(l2 * 0.8)      # 200M on IN-RBI: inside the CREDIT_OFFICER band on its own
    second_amt = round(l2 * 0.6)       # 150M: the two together cross l2 into the CREDIT_COMMITTEE band
    check("non-vacuity: the fixture straddles a tier — the primary alone is in (l1, l2], the deal total in"
          " (l2, l3] (IN-RBI: l1 50M / l2 250M / l3 1bn)",
          l1 < primary_amt <= l2 < primary_amt + second_amt <= l3, str((l1, l2, l3, primary_amt, second_amt)))

    # ---- (b) single-facility control: byte-identical to routing on the requested amount ----
    bref, bfac = rated_deal("DTB", primary_amt, priced=True)
    b_before = figures_of_record(bref)
    st, b = call("POST", f"/decision/api/decisions/{bref}/route", actor="credit.ops")
    b = must(st, b, "(b) route the single-facility control")
    exp = expected_routing(payload, primary_amt, b.get("finalGrade"), bool(b.get("deviations")))
    check("(b) non-vacuity: the control carries no deviation, so its tier is the matrix tier itself",
          not b.get("deviations"), str(b.get("deviations")))
    check("(b) requiredAuthority and ruleApplied are the tier recomputed from GET /config/api/rulepacks",
          b["requiredAuthority"] == exp[0] and b.get("ruleApplied") == exp[1],
          f"{b['requiredAuthority']} / {b.get('ruleApplied')!r} vs {exp[:2]}")
    check("(b) the single facility lands in the CREDIT_OFFICER band: single signatory, quorum 1, no gate",
          b["requiredAuthority"] == "CREDIT_OFFICER" and b["committeeMode"] is False and b["quorumRequired"] == 1
          and b.get("decisionMode") == "SINGLE_SIGNATORY" and b.get("approvalGateStageKey") is None,
          str({k: b.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired", "decisionMode",
                                     "approvalGateStageKey")}))
    bb = b.get("routingBasis") or {}
    blines = bb.get("facilities") or []
    check("(b) routed on its ONE facility of record, COUNTED at its current amount (== the requested amount on"
          " an unamended deal): basis SUM_OF_MAIN_LINE_FACILITIES, rate 1.0, no FX cited, matrix currency INR",
          b.get("routedExposure") == b.get("amount") == primary_amt and bb.get("basis") == BASIS_SUM
          and [f.get("reference") for f in blines] == [bfac]
          and all(f.get("counted") is True and f.get("fxRate") == 1.0 and f.get("convertedAmount") == primary_amt
                  for f in blines)
          and bb.get("fxSource") is None and bb.get("currency") == "INR" and bb.get("dealCurrency") == "INR",
          str({"routedExposure": b.get("routedExposure"), "amount": b.get("amount"), "basis": bb}))
    check("(b) a single-currency deal pins no FX snapshot (no conversion took place)",
          "fxSnapshot" not in bb, str(bb.get("fxSnapshot")))
    check("(b) no routing evidence lists a facility as not counted while routing below it",
          not any(f.get("counted") is False and float(f.get("amount") or 0) > float(b.get("routedExposure") or 0)
                  for f in blines), json.dumps(blines))
    check("(b) the pack of record is cited on the decision (doaPackCode / doaPackVersion == the served pack)",
          b.get("doaPackCode") == pk["code"] and b.get("doaPackVersion") == pk["version"],
          str((b.get("doaPackCode"), b.get("doaPackVersion"), pk["code"], pk["version"])))
    check("(b) a bounded tier keeps its 'amount <= N' rule text (readers parse it)",
          str(b.get("ruleApplied")).startswith("amount <= "), repr(b.get("ruleApplied")))
    # P0-3c: credit authority is a PERSON's. An AI_AGENT holder that ALSO holds CREDIT_OFFICER (rank enough for
    # this deal) is refused; before principalKind it was typed HUMAN by its roles alone and would have decided.
    ai_decider = f"ai.decider.{int(time.time() * 1000)}"
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": ai_decider, "payload": {"displayName": "AI decider probe",
                                                         "roles": ["AI_AGENT", "CREDIT_OFFICER"]}},
                   actor="config.admin")
    rec = must(st, rec, "(b) submit the AI_AGENT + CREDIT_OFFICER ACTOR_ROLE record")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         "(b) approve the AI_AGENT + CREDIT_OFFICER ACTOR_ROLE record")
    call("POST", "/decision/api/governance/rbac/cache/invalidate")
    st, aid = call("POST", f"/decision/api/decisions/{bref}/decide",
                   {"outcome": "APPROVE", "role": "CREDIT_OFFICER", "rationale": "AI decider probe"}, actor=ai_decider)
    st2, still = call("GET", f"/decision/api/decisions/{bref}")
    check("(b) P0-3c: an AI_AGENT holder cannot decide even holding CREDIT_OFFICER (403 naming AI_AGENT); the"
          " decision stays PENDING_APPROVAL",
          st == 403 and "AI_AGENT" in json.dumps(aid or {}) and st2 == 200
          and (still or {}).get("status") == "PENDING_APPROVAL", f"{st} {aid} / {st2} {(still or {}).get('status')}")
    bd = decide_as_routed(bref, b, "single-signatory control")
    check("(b) one named signatory decides it; no committee round exists",
          bd["status"] == "DECIDED" and bd["decidedBy"] == "credit.officer" and bd.get("committeeMode") is False,
          str((bd.get("status"), bd.get("decidedBy"))))
    check_figures_unchanged("(b)", b_before, figures_of_record(bref))

    # ---- (a) two INR facilities: routed on their sum, a tier higher than the primary alone ----
    aref, afac = rated_deal("DTA", primary_amt, extra_facilities=[("WORKING_CAPITAL", second_amt, "INR")],
                            priced=True)
    st, afacs = call("GET", f"/origination/api/applications/{aref}/facilities")
    afacs = must(st, afacs, "(a) facilities")
    a_before = figures_of_record(aref)
    st, a = call("POST", f"/decision/api/decisions/{aref}/route", actor="credit.ops")
    a = must(st, a, "(a) route the two-facility deal")
    total = primary_amt + second_amt
    exp = expected_routing(payload, total, a.get("finalGrade"), bool(a.get("deviations")))
    alone = expected_routing(payload, primary_amt, a.get("finalGrade"), bool(a.get("deviations")))
    ab = a.get("routingBasis") or {}
    lines = ab.get("facilities") or []
    check("(a) non-vacuity: origination lists exactly the two main-line facilities, and the route has no deviation",
          len(afacs) == 2 and not a.get("deviations"), str(([f.get("reference") for f in afacs], a.get("deviations"))))
    check("(a) routedExposure is the SUM of the main-line facilities (350M on IN-RBI), basis"
          " SUM_OF_MAIN_LINE_FACILITIES",
          a.get("routedExposure") == total and ab.get("basis") == BASIS_SUM, str((a.get("routedExposure"), ab.get("basis"))))
    check("(a) routingBasis lists BOTH facilities, each counted once at its own amount in INR (rate 1.0)",
          sorted(f.get("reference") for f in lines) == sorted(f["reference"] for f in afacs)
          and all(f.get("counted") is True and f.get("currency") == "INR" and f.get("fxRate") == 1.0
                  and f.get("convertedAmount") == f.get("amount") for f in lines)
          and sum(f.get("convertedAmount") or 0 for f in lines) == total
          and [f.get("reference") for f in lines if f.get("primary")] == [afac],
          json.dumps(lines))
    check("(a) `amount` keeps its meaning (the requested amount); the matrix was evaluated on routedExposure",
          a.get("amount") == primary_amt and a.get("routedExposure") != a.get("amount"),
          str((a.get("amount"), a.get("routedExposure"))))
    check("(a) it routes to the tier of the deal TOTAL — CREDIT_COMMITTEE — higher than the primary alone"
          " (CREDIT_OFFICER)",
          a["requiredAuthority"] == exp[0] == "CREDIT_COMMITTEE" and alone[0] == "CREDIT_OFFICER"
          and AUTH_RANK[a["requiredAuthority"]] > AUTH_RANK[alone[0]] and a.get("ruleApplied") == exp[1],
          f"{a['requiredAuthority']} / {a.get('ruleApplied')!r} vs total {exp[:2]} alone {alone[0]}")
    check("(a) committee class on a pack that declares no committee: committeeMode true, quorum 2,"
          " decisionMode COMMITTEE, a gate on APPROVAL",
          a["committeeMode"] is True and a["quorumRequired"] == exp[3] == 2 and a.get("decisionMode") == "COMMITTEE"
          and a.get("approvalGateStageKey") == "APPROVAL",
          str({k: a.get(k) for k in ("committeeMode", "quorumRequired", "decisionMode", "approvalGateStageKey")}))
    st, ag = gate_of(aref)
    ag = must(st, ag, "(a) engine gate")
    check("(a) the ENGINE holds the committee: an armed gate, quorum 2, the router excluded, 0 votes",
          ag["armed"] is True and ag["quorum"] == 2 and ag["excludedActor"] == "credit.ops" and ag["approvals"] == 0,
          str({k: ag.get(k) for k in ("armed", "quorum", "excludedActor", "approvals")}))
    _, adet, n_routed = routed_event(aref)
    check("(a) APPROVAL_ROUTED cites the routed exposure, its basis, the pack code/version and that the"
          " committee class was enforced",
          n_routed == 1 and adet is not None and adet.get("routedExposure") == total
          and adet.get("basis") == BASIS_SUM and adet.get("doaPackCode") == pk["code"]
          and adet.get("doaPackVersion") == pk["version"]
          and adet.get("committeeClassEnforced") is (not declares_committee)
          and adet.get("quorumRequired") == 2 and adet.get("requestedAmount") == primary_amt,
          str(adet))
    voters, ad, first = committee_round(aref, a, "deal-total committee")
    check("(a) one member's vote leaves it PENDING; a second distinct member (router excluded) decides it"
          " BY COMMITTEE",
          len(voters) == 2 and "credit.ops" not in voters and first.get("status") == "PENDING_APPROVAL"
          and ad["status"] == "DECIDED" and ad["decidedBy"] == "COMMITTEE",
          str((voters, first.get("status"), ad.get("status"), ad.get("decidedBy"))))
    check_figures_unchanged("(a)", a_before, figures_of_record(aref))

    # ---- (c) cross-currency: an INR deal plus a USD facility, converted at limit-service's table ----
    usd_amt = 1_000_000
    inr_amt = round(l1 * 0.6)
    cref_, cfac = rated_deal("DTC", inr_amt, extra_facilities=[("WORKING_CAPITAL", usd_amt, "USD")], priced=True)
    c_before = figures_of_record(cref_)
    fx_before = fx_rates()
    st, c = call("POST", f"/decision/api/decisions/{cref_}/route", actor="credit.ops")
    c = must(st, c, "(c) route the cross-currency deal")
    fx_after = fx_rates()
    check("(c) non-vacuity: limit-service's table quotes USD and INR at a rate other than 1, unchanged across"
          " the route", "USD" in fx_before and "INR" in fx_before and fx_before["USD"] != fx_before["INR"]
          and fx_before == fx_after, str((fx_before, fx_after)))
    rate = fx_before.get("USD", 0.0) / (fx_before.get("INR") or 1.0)
    cb = c.get("routingBasis") or {}
    usd_lines = [f for f in cb.get("facilities") or [] if f.get("currency") == "USD"]
    inr_lines = [f for f in cb.get("facilities") or [] if f.get("currency") == "INR"]
    want_usd = round(usd_amt * rate, 2)
    check("(c) the USD facility is converted at rate(USD)/rate(INR) from GET /limits/api/limits/eod/fx and the"
          " rate is cited: convertedAmount == round(amount x rate, 2)",
          len(usd_lines) == 1 and usd_lines[0].get("amount") == usd_amt
          and abs(float(usd_lines[0].get("fxRate") or 0) - rate) < 1e-12
          and usd_lines[0].get("convertedAmount") == want_usd,
          f"{usd_lines} vs rate {rate} -> {want_usd}")
    check("(c) the FX source is named on the basis, and the INR facility is counted at rate 1.0",
          cb.get("fxSource") == FX_SOURCE and cb.get("basis") == BASIS_SUM and cb.get("currency") == "INR"
          and len(inr_lines) == 1 and inr_lines[0].get("fxRate") == 1.0 and inr_lines[0].get("convertedAmount") == inr_amt,
          str({k: cb.get(k) for k in ("fxSource", "basis", "currency")}))
    # THE FX SNAPSHOT IS PINNED (refute round, decision half): the decision names WHICH table version and which
    # governed rate per leg it was routed at — fxSource alone said only where the rates came from.
    st, fxview = call("GET", "/limits/api/limits/eod/fx")
    fxview = must(st, fxview, "(c) limit-service FX view after the route")
    pin = cb.get("fxSnapshot") or {}
    legs = pin.get("legs") or {}
    prov = fxview.get("provenance") or {}
    check("(c) routingBasis.fxSnapshot pins limit-service's snapshotVersion, its base and BOTH conversion legs"
          " (USD and INR), each with the rate, method and version the FX view's provenance carries",
          pin.get("snapshotVersion") == fxview.get("snapshotVersion") and pin.get("base") == fxview.get("base")
          and pin.get("source") == FX_SOURCE and set(legs) == {"USD", "INR"}
          and all(legs[c].get("rate") == float(fxview["rates"][c]) and legs[c].get("method") == prov[c]["method"]
                  and legs[c].get("version") == prov[c]["version"] for c in ("USD", "INR")),
          str({"pin": pin, "snapshotVersion": fxview.get("snapshotVersion")}))
    check("(c) every pinned leg is a governed rate: SEED or an authorised write (IN_BAND_REFRESH / MAKER_CHECKER)",
          bool(legs) and all(l.get("method") in ("SEED", "IN_BAND_REFRESH", "MAKER_CHECKER") for l in legs.values()),
          str({c: l.get("method") for c, l in legs.items()}))
    check("(c) routedExposure is the INR facility plus the converted USD facility",
          abs(float(c.get("routedExposure") or 0) - (inr_amt + want_usd)) < 0.005,
          str((c.get("routedExposure"), inr_amt + want_usd)))
    cexp = expected_routing(payload, inr_amt + want_usd, c.get("finalGrade"), bool(c.get("deviations")))
    check("(c) the tier is the matrix tier of the CONVERTED total",
          c["requiredAuthority"] == cexp[0] and c.get("ruleApplied") == cexp[1]
          and c["committeeMode"] is cexp[2] and c["quorumRequired"] == cexp[3],
          f"{c['requiredAuthority']} {c.get('ruleApplied')!r} vs {cexp}")
    cd = decide_as_routed(cref_, c, "cross-currency deal")
    check("(c) decided as routed", cd["status"] == "DECIDED", str(cd.get("status")))
    check_figures_unchanged("(c)", c_before, figures_of_record(cref_))

    # ---- (d) a currency the FX table cannot convert: 409 naming it, and nothing saved ----
    missing = next(x for x in ("JPY", "CHF", "CAD", "AUD", "HKD", "CNY", "ZAR", "SEK", "NOK", "DKK", "NZD")
                   if x not in fx_after)
    dref, _ = rated_deal("DTD", inr_amt, extra_facilities=[("WORKING_CAPITAL", usd_amt, missing)], priced=True)
    st, dfacs = call("GET", f"/origination/api/applications/{dref}/facilities")
    dfacs = must(st, dfacs, "(d) facilities")
    dfx = next((f["reference"] for f in dfacs if f.get("currency") == missing), None)
    d_before = figures_of_record(dref)
    st, h0 = call("GET", f"/decision/api/decisions/{dref}/history")
    check(f"(d) non-vacuity: {missing} is absent from the FX table, the deal carries a {missing} facility and"
          " has no decision row yet", missing not in fx_after and dfx is not None and st == 200 and h0 == [],
          str((missing, dfx, st, h0)))
    st, r = call("POST", f"/decision/api/decisions/{dref}/route", actor="credit.ops")
    check(f"(d) routing refuses with 409 naming the currency ({missing}) and the facility — never an assumed 1.0",
          st == 409 and missing in str(r) and str(dfx) in str(r), f"{st} {r}")
    st, h1 = call("GET", f"/decision/api/decisions/{dref}/history")
    st2, _ = call("GET", f"/decision/api/decisions/{dref}")
    dtrail, _, d_routed = routed_event(dref)
    check("(d) NO credit_decisions row exists for the deal (history empty, latest 404) and no APPROVAL_ROUTED"
          " was stamped", st == 200 and h1 == [] and st2 == 404 and d_routed == 0, str((st, h1, st2, d_routed)))
    if os.path.exists(DECISION_DB):
        ro = sqlite3.connect(f"file:{DECISION_DB}?mode=ro", uri=True, timeout=30)
        try:
            n = ro.execute("SELECT count(*) FROM credit_decisions WHERE application_reference = ?",
                           (dref,)).fetchone()[0]
        finally:
            ro.close()
        check("(d) ...and the live decision.db holds no row for it", n == 0, str(n))
    check_figures_unchanged("(d) (route refused)", d_before, figures_of_record(dref))

    # ---- (e) the open-ended BOARD_COMMITTEE tier: a committee, and the router cannot vote ----
    big = round(l3 * 1.5)
    eref, _ = rated_deal("DTE", big, priced=True)
    e_before = figures_of_record(eref)
    held = actor_roles()
    check("(e) non-vacuity: the router cro HOLDS BOARD_COMMITTEE, so a 403 on its vote is the router rule,"
          " not an authority refusal", "BOARD_COMMITTEE" in (held.get("cro") or []), str(held.get("cro")))
    st, e = call("POST", f"/decision/api/decisions/{eref}/route", actor="cro")
    e = must(st, e, "(e) route the open-ended-tier deal as cro (a committee-role holder)")
    eexp = expected_routing(payload, big, e.get("finalGrade"), bool(e.get("deviations")))
    rule = str(e.get("ruleApplied") or "")
    longest = max((len(x) for x in re.findall(r"\d+", rule)), default=0)
    check("(e) the unbounded tier routes BOARD_COMMITTEE with the recomputed rule text",
          e["requiredAuthority"] == eexp[0] == "BOARD_COMMITTEE" and rule == eexp[1],
          f"{e['requiredAuthority']} {rule!r} vs {eexp[:2]}")
    check("(e) the rule says 'no upper limit' and carries no number longer than 20 digits (it printed"
          " Double.MAX_VALUE as 309 digits)", "no upper limit" in rule and longest <= 20, f"{rule!r} longest={longest}")
    check("(e) committee class: committeeMode true, quorum >= 2, decisionMode COMMITTEE",
          e["committeeMode"] is True and e["quorumRequired"] >= 2 and e.get("decisionMode") == "COMMITTEE",
          str({k: e.get(k) for k in ("committeeMode", "quorumRequired", "decisionMode")}))
    st, eg = gate_of(eref)
    eg = must(st, eg, "(e) engine gate")
    check("(e) the engine gate excludes the router (cro)", eg["armed"] is True and eg["excludedActor"] == "cro",
          str({k: eg.get(k) for k in ("armed", "excludedActor")}))
    vote = {"outcome": "APPROVE", "role": "BOARD_COMMITTEE", "rationale": "router's own vote"}
    st, r = call("POST", f"/decision/api/decisions/{eref}/decide", vote, actor="cro")
    check("(e) the router's vote is 403 — the engine's router exclusion, relayed",
          st == 403 and "Workflow engine refused" in str(r), f"{st} {r}")
    st, eg = gate_of(eref)
    check("(e) ...and it reached no round (0 approvals)", st == 200 and eg["approvals"] == 0, str(eg.get("approvals")))
    members = committee_members("BOARD_COMMITTEE", "cro", int(e["quorumRequired"]))
    check("(e) non-vacuity: ACTOR_ROLE names enough distinct BOARD_COMMITTEE holders besides the router",
          len(members) == e["quorumRequired"] and "cro" not in members, str(members))
    voters, ed, first = committee_round(eref, e, "open-ended tier committee")
    check("(e) one member's vote leaves the decision PENDING_APPROVAL",
          first.get("status") == "PENDING_APPROVAL" and first.get("outcome") is None, str(first.get("status")))
    check("(e) a second distinct member's vote decides it BY COMMITTEE",
          ed["status"] == "DECIDED" and ed["decidedBy"] == "COMMITTEE" and voters == members, str((voters, ed.get("status"))))
    st, eg = gate_of(eref)
    etrail, _, _ = routed_event(eref)
    recd = [x for x in etrail if x.get("eventType") == "DECISION_RECORDED"]
    cast = [x for x in etrail if x.get("eventType") == "COMMITTEE_VOTE_CAST"]
    rd = (recd[0].get("detail") or {}) if recd else {}
    named = sorted(m.get("approver") for m in rd.get("approvingMembers") or [])
    check("(e) the committee's DECISION_RECORDED is SYSTEM ('engine'), never a HUMAN named 'COMMITTEE'",
          len(recd) == 1 and recd[0].get("actorType") == "SYSTEM" and recd[0].get("actor") == "engine",
          str([(x.get("actor"), x.get("actorType")) for x in recd]))
    check("(e) ...and it names both approving members with their engine approval ids, the quorum and the round",
          named == sorted(voters) and all(isinstance(m.get("engineApprovalId"), int) for m in rd.get("approvingMembers") or [])
          and rd.get("quorum") == e["quorumRequired"] and rd.get("decidedBy") == "COMMITTEE"
          and rd.get("roundEntryStamp") == eg.get("entryStamp") and eg.get("entryStamp") is not None,
          str(rd))
    check("(e) each member's own vote stays a HUMAN act by that member",
          sorted(x.get("actor") for x in cast) == sorted(voters) and all(x.get("actorType") == "HUMAN" for x in cast),
          str([(x.get("actor"), x.get("actorType")) for x in cast]))
    check_figures_unchanged("(e)", e_before, figures_of_record(eref))

    run_matrix_currency_and_aggregate(payload, pk, l1, l2, l3)

    # ---- (e') a pack with no open-ended tier can no longer be AUTHORED (P0-3a pack validation) ----
    # The true fall-through used to be exercised on a transient pack whose levels stop at l3. config's
    # DoaMatrixValidator now refuses that draft (400, named), so no governed pack can produce it; the
    # router's fall-through stays covered for a legacy active pack and the outage pack by the code invariant.
    variant = governed(original_payload)
    variant["levels"] = [lv for lv in variant["levels"] if float(lv["max_amount"]) < 1e300]
    st, before_pk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    st, refused = call("POST", "/config/api/rulepacks",
                       {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": variant},
                       actor="pack.author.alice")
    text = str((refused or {}).get("message") if isinstance(refused, dict) else refused)
    check("(e') a DOA_MATRIX with no open-ended tier is refused at draft (400, 'no open-ended top tier')",
          st == 400 and "no open-ended top tier" in text, f"{st} {text[:400]}")
    st, after_pk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    check("(e') the refusal wrote nothing: the active pack is the same row, version and payload",
          isinstance(before_pk, dict) and isinstance(after_pk, dict)
          and (before_pk.get("id"), before_pk.get("version"), before_pk.get("payload"))
          == (after_pk.get("id"), after_pk.get("version"), after_pk.get("payload")),
          str(((before_pk or {}).get("version"), (after_pk or {}).get("version"))))


CONFIG_DB = os.path.join(os.path.dirname(DECISION_DB), "config.db")
OFF_LADDER = "SUPER_APPROVER"


def _plant_active_doa(pack_id, mutate):
    """Rewrite the payload of the ACTIVE IN-RBI DOA_MATRIX row `pack_id` in the live config.db (a state the API
    refuses to author: DoaMatrixValidator 400s it at draft and 409s it at sign-off, and an already-active pack
    is never re-judged). Returns the row's previous payload text, for the restore."""
    conn = sqlite3.connect(f"file:{CONFIG_DB}?mode=rw", uri=True, timeout=30)
    try:
        row = conn.execute("SELECT payload FROM rule_packs WHERE id = ? AND active = 1 AND type = 'DOA_MATRIX'"
                           " AND jurisdiction = 'IN-RBI'", (pack_id,)).fetchone()
        if row is None:
            return None
        before = row[0]
        p = json.loads(before)
        mutate(p)
        n = conn.execute("UPDATE rule_packs SET payload = ? WHERE id = ? AND active = 1",
                         (json.dumps(p), pack_id)).rowcount
        conn.commit()
        return before if n == 1 else None
    finally:
        conn.close()


def _restore_active_doa(pack_id, text):
    conn = sqlite3.connect(f"file:{CONFIG_DB}?mode=rw", uri=True, timeout=30)
    try:
        conn.execute("UPDATE rule_packs SET payload = ? WHERE id = ?", (text, pack_id))
        conn.commit()
    finally:
        conn.close()


def run_off_ladder_and_declared_committee_section():
    """0j / 0k — the two refute minors on routing and deciding authority, each PLANTED because a governed pack
    can no longer produce it (DoaMatrixValidator refuses both at draft and at sign-off; an already-active
    legacy pack is never re-judged, so the router and decide() must hold on their own):

      0j (refute minor 2) an individual tier an active pack declares `committee: true` at quorum 1 used to route
         a "committee" of ONE (DoaRouter.route took max(1, declared)); it is now a committee at
         max(2, declared, committee_default_quorum) — one vote leaves it pending, a second decides it.
      0k (refute minor 1) an authority off the Authorities ladder ranks -1, so `rank(role) >= -1` let ANY role
         decide it: (i) the router refuses to route onto one (409 UNKNOWN_AUTHORITY naming it, no row written);
         (ii) decide() refuses a PENDING row that already carries one (409 naming it) for every actor — the
         lowest role and a role that does outrank every real tier alike — and nothing is recorded; (iii) a
         re-route under the governed pack decides normally (the refusal is about the authority, not the deal).

    The figures of record of every deal routed here are byte-identical before the route and after the decision
    (or the refusal)."""
    print("\n== 0j. A tier an active pack DECLARES a committee at quorum 1 is a committee of two, not one ==")
    if not (os.path.exists(CONFIG_DB) and os.path.exists(DECISION_DB)):
        print(f"  SKIP  0j / 0k need the live config.db and decision.db beside {DECISION_DB} to plant a legacy"
              " active pack; the declared-committee floor and the off-ladder refusals are NOT asserted on this run")
        return
    # (k-ii)'s fixture is routed FIRST, under the governed pack: a single-signatory CREDIT_OFFICER decision.
    kref, _ = rated_deal("OFLD", officer_amount, priced=True)
    k_before = figures_of_record(kref)
    kd = must(*call("POST", f"/decision/api/decisions/{kref}/route", actor="credit.ops"),
              "route the off-ladder decide fixture (single signatory, governed pack)")

    # A transient governed version is authored and the plant is made on IT, so the seeded row is never touched
    # (the finally block re-authors the original either way).
    author_doa(governed(original_payload), "the transient pack 0j / 0k plant on")
    st, tpk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    tpk = must(st, tpk, "the transient DOA_MATRIX")
    tid = tpk["id"]

    def declare_officer_committee_of_one(p):
        for lv in p.get("levels") or []:
            if lv.get("authority") == "CREDIT_OFFICER":
                lv["committee"] = True
                lv["quorum"] = 1
        p.pop("committee_default_quorum", None)

    # The validator refuses to AUTHOR this shape — so only a legacy active pack can carry it.
    refused_shape = governed(original_payload)
    declare_officer_committee_of_one(refused_shape)
    st, r = call("POST", "/config/api/rulepacks",
                 {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": refused_shape},
                 actor="pack.author.alice")
    check("0j non-vacuity: a draft declaring CREDIT_OFFICER a committee at quorum 1 is refused 400 (validator) —"
          " the state below exists only on a legacy active pack", st == 400 and "quorum" in str(r), f"{st} {r}")
    saved = _plant_active_doa(tid, declare_officer_committee_of_one)
    try:
        st, spk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
        so = next((lv for lv in (spk or {}).get("payload", {}).get("levels") or []
                   if lv.get("authority") == "CREDIT_OFFICER"), {})
        check("0j non-vacuity: config serves the planted active pack — CREDIT_OFFICER committee: true, quorum 1,"
              " no committee_default_quorum",
              saved is not None and st == 200 and spk.get("id") == tid and so.get("committee") is True
              and so.get("quorum") == 1 and "committee_default_quorum" not in (spk.get("payload") or {}),
              str((saved is not None, so)))
        jref, _ = rated_deal("DCQ1", officer_amount, priced=True)
        j_before = figures_of_record(jref)
        st, jd = call("POST", f"/decision/api/decisions/{jref}/route", actor="credit.ops")
        jd = must(st, jd, "route a CREDIT_OFFICER-band deal under the planted pack")
        exp = expected_routing(spk["payload"], officer_amount, jd.get("finalGrade"), bool(jd.get("deviations")))
        check("0j non-vacuity: the deal routed to the declared-committee tier (CREDIT_OFFICER), no deviation",
              jd["requiredAuthority"] == "CREDIT_OFFICER" == exp[0] and not jd.get("deviations"),
              str((jd.get("requiredAuthority"), jd.get("deviations"))))
        check("0j a tier DECLARED committee at quorum 1 routes as a committee of TWO (max(2, declared, default)),"
              " never a committee of one",
              jd["committeeMode"] is True and jd["quorumRequired"] == 2 == exp[3]
              and jd.get("decisionMode") == "COMMITTEE",
              str((jd.get("committeeMode"), jd.get("quorumRequired"), jd.get("decisionMode"))))
        st, jg = gate_of(jref)
        check("0j the engine gate is armed at quorum 2 with the router excluded",
              st == 200 and jg["armed"] is True and jg["quorum"] == 2 and jg["excludedActor"] == "credit.ops",
              str({k: (jg or {}).get(k) for k in ("armed", "quorum", "excludedActor")}))
        members = committee_members("CREDIT_OFFICER", "credit.ops", 2)
        check("0j non-vacuity: two distinct CREDIT_OFFICER-rank members (router excluded) are on ACTOR_ROLE",
              len(members) == 2, str(members))
        st, j1 = call("POST", f"/decision/api/decisions/{jref}/decide",
                      {"outcome": "APPROVE", "role": "CREDIT_OFFICER", "rationale": "0j first member"},
                      actor=members[0])
        j1 = must(st, j1, "0j first vote")
        check("0j ONE vote does not decide it — still PENDING_APPROVAL (a committee of one used to close here)",
              j1["status"] == "PENDING_APPROVAL" and j1.get("outcome") is None, str((j1.get("status"), j1.get("outcome"))))
        st, j2 = call("POST", f"/decision/api/decisions/{jref}/decide",
                      {"outcome": "APPROVE", "role": "CREDIT_OFFICER", "rationale": "0j second member"},
                      actor=members[1])
        j2 = must(st, j2, "0j second vote")
        check("0j BOTH DIRECTIONS: the second distinct member decides it, by COMMITTEE",
              j2["status"] == "DECIDED" and j2["decidedBy"] == "COMMITTEE" and j2["outcome"] == "APPROVE",
              str((j2.get("status"), j2.get("decidedBy"), j2.get("outcome"))))
        check_figures_unchanged("0j", j_before, figures_of_record(jref))

        # ---- 0k (i): the router refuses an authority off the ladder ----
        print("\n== 0k. An authority off the Authorities ladder is refused at route and at decide — by anyone ==")

        def officer_off_ladder(p):
            for lv in p.get("levels") or []:
                if lv.get("authority") == "CREDIT_OFFICER":
                    lv["authority"] = OFF_LADDER
                    lv.pop("committee", None)
                    lv.pop("quorum", None)

        refused_auth = governed(original_payload)
        officer_off_ladder(refused_auth)
        st, r = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": refused_auth},
                     actor="pack.author.alice")
        check(f"0k non-vacuity: a draft naming '{OFF_LADDER}' is refused 400 'unknown authority' (validator)",
              st == 400 and f"unknown authority '{OFF_LADDER}'" in str(r), f"{st} {r}")
        _restore_active_doa(tid, saved)
        _plant_active_doa(tid, officer_off_ladder)
        st, apk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
        check(f"0k non-vacuity: config serves the planted active pack — the CREDIT_OFFICER band names '{OFF_LADDER}'",
              st == 200 and apk.get("id") == tid
              and any(lv.get("authority") == OFF_LADDER for lv in (apk.get("payload") or {}).get("levels") or [])
              and not any(lv.get("authority") == "CREDIT_OFFICER" for lv in (apk.get("payload") or {}).get("levels") or []),
              str([lv.get("authority") for lv in (apk or {}).get("payload", {}).get("levels") or []]))
        uref, _ = rated_deal("OFLR", officer_amount, priced=True)
        u_before = figures_of_record(uref)
        st, r = call("POST", f"/decision/api/decisions/{uref}/route", actor="credit.ops")
        check(f"0k (i) routing onto an authority off the ladder is refused 409 UNKNOWN_AUTHORITY naming '{OFF_LADDER}'"
              " and the pack", st == 409 and "UNKNOWN_AUTHORITY" in str(r) and OFF_LADDER in str(r)
              and pack_code in str(r), f"{st} {r}")
        st, uh = call("GET", f"/decision/api/decisions/{uref}/history")
        check("0k (i) ...and no decision row was written (history empty)", st == 200 and uh == [], f"{st} {uh}")
        check_figures_unchanged("0k (i)", u_before, figures_of_record(uref))
    finally:
        if saved is not None:
            _restore_active_doa(tid, saved)
    st, rpk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    check("0j / 0k the transient pack's planted payload is restored (the governed form, byte-for-byte as served)",
          st == 200 and rpk.get("id") == tid and rpk.get("payload") == tpk.get("payload"),
          str([(lv.get("authority"), lv.get("committee"), lv.get("quorum")) for lv in (rpk or {}).get("payload", {}).get("levels") or []]))

    # ---- 0k (ii): decide() refuses a PENDING row that already carries an off-ladder authority ----
    conn = sqlite3.connect(DECISION_DB, timeout=30)
    try:
        planted = conn.execute(
            "UPDATE credit_decisions SET required_authority = ? WHERE id = ? AND application_reference = ?"
            " AND status = 'PENDING_APPROVAL' AND committee_mode = 0 AND approval_gate_stage_key IS NULL",
            (OFF_LADDER, kd["id"], kref)).rowcount
        conn.commit()
    finally:
        conn.close()
    held = actor_roles()
    st, kd1 = call("GET", f"/decision/api/decisions/{kref}")
    check(f"0k (ii) non-vacuity: the planted single-signatory row requires '{OFF_LADDER}', PENDING, no gate — and"
          " rm.user holds only a rank-0 role, so a refusal of a HIGHER role below is not an authority-rank refusal",
          planted == 1 and st == 200 and kd1["requiredAuthority"] == OFF_LADDER and kd1["status"] == "PENDING_APPROVAL"
          and kd1["committeeMode"] is False and kd1.get("approvalGateStageKey") is None
          and set(held.get("rm.user") or []) <= {"RM", "ANALYST"} and "CRO" in (held.get("cro") or []),
          str((planted, kd1.get("requiredAuthority"), held.get("rm.user"), held.get("cro"))))
    for who in ("rm.user", "credit.officer", "cro"):
        st, r = call("POST", f"/decision/api/decisions/{kref}/decide",
                     {"outcome": "APPROVE", "role": OFF_LADDER, "rationale": f"0k decide by {who}"}, actor=who)
        check(f"0k (ii) '{who}' cannot decide a decision requiring '{OFF_LADDER}' -> 409 UNKNOWN_AUTHORITY naming it"
              " (rank -1 used to let ANY role through)",
              st == 409 and "UNKNOWN_AUTHORITY" in str(r) and OFF_LADDER in str(r), f"{st} {r}")
    st, kd2 = call("GET", f"/decision/api/decisions/{kref}")
    check("0k (ii) ...and nothing was recorded: still PENDING_APPROVAL, no outcome, no decider",
          st == 200 and kd2["status"] == "PENDING_APPROVAL" and kd2.get("outcome") is None
          and kd2.get("decidedBy") is None, str((kd2.get("status"), kd2.get("outcome"), kd2.get("decidedBy"))))
    # ---- 0k (iii): BOTH DIRECTIONS — re-routed under the governed pack, the same deal decides normally ----
    kr = must(*call("POST", f"/decision/api/decisions/{kref}/route", actor="credit.ops"),
              "re-route the off-ladder fixture under the governed pack")
    check("0k (iii) the re-route is a NEW single-signatory decision on the ladder (CREDIT_OFFICER)",
          kr["id"] != kd["id"] and kr["requiredAuthority"] == "CREDIT_OFFICER" and kr["committeeMode"] is False,
          str((kr.get("id"), kr.get("requiredAuthority"), kr.get("committeeMode"))))
    st, kfin = call("POST", f"/decision/api/decisions/{kref}/decide",
                    {"outcome": "APPROVE", "role": "CREDIT_OFFICER", "rationale": "0k re-routed"}, actor="credit.officer")
    check("0k (iii) ...and credit.officer decides it (the refusal was the authority's, not the deal's or the actor's)",
          st == 200 and kfin["status"] == "DECIDED" and kfin["decidedBy"] == "credit.officer", f"{st} {kfin}")
    check_figures_unchanged("0k (ii)/(iii)", k_before, figures_of_record(kref))


# Every key a DOA_MATRIX level may carry to be SCOPED (helix-common DealSelector.keys()).
SELECTOR_KEYS = ("jurisdictions", "jurisdiction", "segments", "segment", "facilityTypes", "facilityType",
                 "facility_types", "facility_type", "schemes", "scheme", "sectors", "sector", "minAmount",
                 "min_amount_band", "maxAmount", "max_amount_band", "amountCurrency", "amount_currency")
SCOPED_RUN = str(int(time.time() * 1000))[-9:]


def ladder_only(payload):
    """The pack's UNSCOPED ladder — what a deal outside every scope routes on (expected_routing ignores selectors)."""
    p = copy.deepcopy(payload or {})
    p["levels"] = [lv for lv in p.get("levels") or [] if not any(k in lv for k in SELECTOR_KEYS)]
    return p


def run_scoped_level_cannot_lower_section():
    """0n — a scheme tag cannot LOWER the approving authority (Theme K review fix 3). The scheme is an RM-typed tag
    (origination only checks its pattern) that selects a scheme-scoped DOA_MATRIX level; a scoped level whose authority
    sat below the unscoped ladder's would let a deal's creator choose a lower approver. config's DoaMatrixValidator
    now refuses such a level at draft, and decision-service's DoaRouter.resolve lifts one an already-active pack
    carries to the ladder's authority for the same amount, grade and deviations."""
    print("\n== 0n. A scheme-scoped DOA level may only RAISE the approving authority, never lower it ==")
    low_scheme = f"DOALOW{SCOPED_RUN}"
    raise_scheme = f"DOAUP{SCOPED_RUN}"
    low_level = {"max_amount": co_max, "min_grade": "D", "authority": "RM_HEAD", "schemes": [low_scheme]}
    raise_level = {"max_amount": co_max, "min_grade": "BB", "authority": "CREDIT_COMMITTEE", "committee": True,
                   "quorum": 2, "schemes": [raise_scheme]}

    # ---- (a) the validator refuses a LOWER scoped level at draft; a level at or above the ladder passes ----
    st, before_pk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    refused = governed(original_payload)
    refused["levels"] = [dict(low_level)] + list(refused["levels"])
    st, r = call("POST", "/config/api/rulepacks",
                 {"jurisdiction": "IN-RBI", "type": "DOA_MATRIX", "code": pack_code, "payload": refused},
                 actor="pack.author.alice")
    text = str((r or {}).get("message") if isinstance(r, dict) else r)
    check("0n (a) a draft whose scheme-scoped level (RM_HEAD) is below the unscoped ladder's authority for its"
          " max_amount at its min_grade is refused 400, naming the scoped tier and the rule",
          st == 400 and "scoped, RM_HEAD" in text and "may only raise the authority" in text
          and "below the unscoped ladder's" in text, f"{st} {text[:500]}")
    st, after_pk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    check("0n (a) the refusal wrote nothing: the active pack is the same row, version and payload",
          isinstance(before_pk, dict) and isinstance(after_pk, dict)
          and (before_pk.get("id"), before_pk.get("version"), before_pk.get("payload"))
          == (after_pk.get("id"), after_pk.get("version"), after_pk.get("payload")),
          str(((before_pk or {}).get("version"), (after_pk or {}).get("version"))))
    st, dry = call("POST", "/config/api/rulepacks/doa-matrix/validate", refused, actor="pack.author.alice")
    probs = (dry or {}).get("problems", []) if isinstance(dry, dict) else []
    check("0n (a) the validator's dry run lists the same finding", any("may only raise" in str(p) for p in probs),
          f"{st} {probs}")
    raised = governed(original_payload)
    raised["levels"] = [dict(raise_level)] + list(raised["levels"])
    st, dry = call("POST", "/config/api/rulepacks/doa-matrix/validate", raised, actor="pack.author.alice")
    probs = (dry or {}).get("problems", []) if isinstance(dry, dict) else []
    check("0n (a) BOTH DIRECTIONS: a scoped level that RAISES the authority (CREDIT_COMMITTEE over the ladder's"
          " CREDIT_OFFICER band) carries no such finding", st == 200 and not any("scoped" in str(p) for p in probs),
          f"{st} {probs}")

    # ---- (a') the level's AMOUNT BAND bounds its reach: the draft check is the router's rule, not stricter ----
    # A level with max_amount co_max but max_amount_band rm_max can only match deals of at most rm_max, where the
    # ladder gives RM_HEAD — DoaRouter.resolve would never lift it, so the validator must not refuse it either. A band
    # reaching into the CREDIT_OFFICER band, or a band in a currency the routed (matrix-currency) amount is not in, is
    # still refused (the latter conservatively: routing converts nothing, so the band does not bound the reach).
    band_grade = next((lv.get("min_grade") for lv in levels if lv.get("authority") == "RM_HEAD"), "BBB")
    band_scheme = f"DOABAND{SCOPED_RUN}"
    band_level = {"max_amount": co_max, "min_grade": band_grade, "authority": "RM_HEAD", "schemes": [band_scheme],
                  "max_amount_band": rm_max}
    matrix_ccy = str(governed(original_payload).get("currency") or governed(original_payload).get("matrix_currency"))

    def scoped_findings(level):
        p = governed(original_payload)
        p["levels"] = [dict(level)] + list(p["levels"])
        s, d = call("POST", "/config/api/rulepacks/doa-matrix/validate", p, actor="pack.author.alice")
        found = (d or {}).get("problems", []) if isinstance(d, dict) else []
        return s, [x for x in found if "scoped" in str(x)]

    st, f_noband = scoped_findings({k: v for k, v in band_level.items() if k != "max_amount_band"})
    check("0n (a') non-vacuity: the same RM_HEAD level WITHOUT its band is refused (the ladder gives CREDIT_OFFICER"
          " at its max_amount)", st == 200 and any("may only raise" in str(x) and "its max_amount" in str(x)
                                                    for x in f_noband), f"{st} {f_noband}")
    st, f_band = scoped_findings(band_level)
    check("0n (a') a scoped RM_HEAD level whose max_amount_band (rm_max) keeps it inside the ladder's RM_HEAD band"
          " carries no scoped finding — every deal it can match routes to RM_HEAD on the ladder too",
          st == 200 and f_band == [], f"{st} {f_band}")
    st, f_band_ccy = scoped_findings(dict(band_level, amountCurrency=matrix_ccy))
    check(f"0n (a') ...and the same with the band stated in the matrix currency ({matrix_ccy})",
          st == 200 and f_band_ccy == [], f"{st} {f_band_ccy}")
    other_ccy = "USD" if matrix_ccy != "USD" else "EUR"
    st, f_band_fx = scoped_findings(dict(band_level, amountCurrency=other_ccy))
    check(f"0n (a') a band in another currency ({other_ccy}) does not bound the reach (routing converts nothing):"
          " refused on its max_amount", st == 200 and any("may only raise" in str(x) for x in f_band_fx),
          f"{st} {f_band_fx}")
    st, f_band_wide = scoped_findings(dict(band_level, max_amount_band=officer_amount))
    check("0n (a') a band reaching into the ladder's CREDIT_OFFICER band is refused, naming the band's upper bound as"
          " the largest amount the level can match",
          st == 200 and any("may only raise" in str(x) and "largest amount it can match" in str(x)
                            for x in f_band_wide), f"{st} {f_band_wide}")

    # ---- (b) the raising level, authored and signed: the tagged deal is raised, an untagged one is unchanged ----
    author_doa(raised, "the transient pack with a raising scheme-scoped level")
    st, spk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    spk = must(st, spk, "the transient DOA_MATRIX with the raising scoped level")
    tid = spk["id"]
    ladder = ladder_only(spk["payload"])
    up_ref, _ = rated_deal("SCUP", officer_amount, priced=True, scheme=raise_scheme)
    up_before = figures_of_record(up_ref)
    up = must(*call("POST", f"/decision/api/decisions/{up_ref}/route", actor="credit.ops"),
              "route the deal tagged with the raising scheme")
    up_exp = expected_routing(ladder, officer_amount, up.get("finalGrade"), bool(up.get("deviations")))
    sl = (up.get("routingBasis") or {}).get("scopedDoaLevel") or {}
    check("0n (b) non-vacuity: the ladder alone would route this deal to CREDIT_OFFICER (no deviation)",
          up_exp[0] == "CREDIT_OFFICER" and not up.get("deviations"), str((up_exp[:2], up.get("deviations"))))
    check("0n (b) the tagged deal routes to the scoped level's CREDIT_COMMITTEE, a committee of 2, rule text naming"
          " the scoped level and no lift", up["requiredAuthority"] == "CREDIT_COMMITTEE" and up["committeeMode"] is True
          and up["quorumRequired"] == 2 and "[scoped level" in str(up.get("ruleApplied"))
          and "lifted" not in str(up.get("ruleApplied")),
          str({k: up.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired", "ruleApplied")}))
    check("0n (b) routingBasis.scopedDoaLevel records the scoped level against the ladder: lifted false",
          sl.get("lifted") is False and sl.get("scopedAuthority") == "CREDIT_COMMITTEE"
          and sl.get("ladderAuthority") == up_exp[0] and sl.get("ladderRule") == up_exp[1]
          and sl.get("requiredAuthority") == "CREDIT_COMMITTEE" and sl.get("scope", {}).get("schemes") == [raise_scheme],
          str(sl))
    check_figures_unchanged("0n (b)", up_before, figures_of_record(up_ref))
    plain_ref, _ = rated_deal("SCPL", officer_amount, priced=True)
    plain = must(*call("POST", f"/decision/api/decisions/{plain_ref}/route", actor="credit.ops"),
                 "route the untagged control on the same pack")
    plain_exp = expected_routing(ladder, officer_amount, plain.get("finalGrade"), bool(plain.get("deviations")))
    check("0n (b) an UNTAGGED deal on the same pack routes byte-identically to the ladder: same authority and rule"
          " text, single signatory, no scopedDoaLevel key in its routing basis",
          plain["requiredAuthority"] == plain_exp[0] and plain.get("ruleApplied") == plain_exp[1]
          and plain["committeeMode"] is plain_exp[2] and "scopedDoaLevel" not in (plain.get("routingBasis") or {}),
          str({k: plain.get(k) for k in ("requiredAuthority", "ruleApplied", "committeeMode")}))
    _, ev, _ = routed_event(plain_ref)
    check("0n (b) ...and its APPROVAL_ROUTED detail carries no scopedDoaLevel key",
          ev is not None and "scopedDoaLevel" not in ev, str(sorted((ev or {}).keys())))

    # ---- (c) a LOWER scoped level on an already-active pack is lifted to the ladder's authority at routing ----
    if not (os.path.exists(CONFIG_DB) and os.path.exists(DECISION_DB)):
        print(f"  SKIP  0n (c) needs the live config.db beside {DECISION_DB} to plant a legacy active pack; the"
              " runtime lift of a lower scoped level is NOT asserted on this run")
    else:
        def plant_low(p):
            p["levels"] = [dict(low_level)] + list(p.get("levels") or [])

        saved = _plant_active_doa(tid, plant_low)
        try:
            st, apk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
            first = ((apk or {}).get("payload", {}).get("levels") or [{}])[0]
            check("0n (c) non-vacuity: config serves the planted active pack — its first level is the RM_HEAD level"
                  " scoped to the low scheme (the shape (a) showed a draft cannot carry)",
                  saved is not None and st == 200 and apk.get("id") == tid and first.get("authority") == "RM_HEAD"
                  and first.get("schemes") == [low_scheme], str((saved is not None, first)))
            st, stat = call("GET", "/config/api/rulepacks/doa-matrix/status?jurisdiction=IN-RBI")
            check("0n (c) the read-only status view reports the planted active pack's scoped finding (an active pack"
                  " is never re-judged, so routing must hold on its own)",
                  st == 200 and (stat.get("active") or {}).get("id") == tid and stat.get("passesValidator") is False
                  and any("may only raise" in str(p) for p in stat.get("problems") or []),
                  f"{st} {str((stat or {}).get('problems'))[:400]}")
            low_ref, _ = rated_deal("SCLO", officer_amount, priced=True, scheme=low_scheme)
            low_before = figures_of_record(low_ref)
            st, pv = call("GET", f"/decision/api/decisions/{low_ref}/exposure-norms", actor="credit.ops")
            pv_sl = (pv or {}).get("scopedDoaLevel") or {} if isinstance(pv, dict) else {}
            check("0n (c) the exposure-norms preview resolves the same lift (read-only)",
                  st == 200 and pv.get("requiredAuthority") == "CREDIT_OFFICER" and pv_sl.get("lifted") is True
                  and pv_sl.get("scopedAuthority") == "RM_HEAD", f"{st} {str(pv_sl)[:300]}")
            low = must(*call("POST", f"/decision/api/decisions/{low_ref}/route", actor="credit.ops"),
                       "route the deal tagged with the planted low scheme")
            low_exp = expected_routing(ladder_only(apk["payload"]), officer_amount, low.get("finalGrade"),
                                       bool(low.get("deviations")))
            lsl = (low.get("routingBasis") or {}).get("scopedDoaLevel") or {}
            check("0n (c) non-vacuity: the ladder routes this deal to an authority above RM_HEAD, with no deviation",
                  AUTH_RANK.get(low_exp[0], 0) > AUTH_RANK["RM_HEAD"] and not low.get("deviations"),
                  str((low_exp[:2], low.get("deviations"))))
            check("0n (c) the scheme tag did NOT lower the approver: the deal routes to the ladder's authority, not the"
                  " scoped RM_HEAD, with the ladder's committee flag and quorum",
                  low["requiredAuthority"] == low_exp[0] and low["committeeMode"] is low_exp[2]
                  and low["quorumRequired"] == low_exp[3],
                  str({k: low.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired")}))
            rule = str(low.get("ruleApplied"))
            check("0n (c) the rule text names the scoped level and says it was lifted to the ladder's authority",
                  "-> RM_HEAD [scoped level" in rule and f"lifted to {low_exp[0]}" in rule and low_exp[1] in rule,
                  rule)
            check("0n (c) routingBasis.scopedDoaLevel records scoped RM_HEAD vs the ladder's authority: lifted true",
                  lsl.get("lifted") is True and lsl.get("scopedAuthority") == "RM_HEAD"
                  and lsl.get("ladderAuthority") == low_exp[0] and lsl.get("ladderRule") == low_exp[1]
                  and lsl.get("requiredAuthority") == low_exp[0] and lsl.get("scope", {}).get("schemes") == [low_scheme]
                  and "may only raise" in str(lsl.get("rule")), str(lsl))
            _, ev, _ = routed_event(low_ref)
            check("0n (c) the APPROVAL_ROUTED detail carries the same scopedDoaLevel (lifted true)",
                  ev is not None and (ev.get("scopedDoaLevel") or {}).get("lifted") is True
                  and ev.get("requiredAuthority") == low_exp[0], str((ev or {}).get("scopedDoaLevel")))
            check_figures_unchanged("0n (c)", low_before, figures_of_record(low_ref))
        finally:
            if saved is not None:
                _restore_active_doa(tid, saved)

    # ---- (d) the band-bounded RM_HEAD level (a') is authored and signed, and routing never lifts it ----
    banded = governed(original_payload)
    banded["levels"] = [dict(band_level)] + list(banded["levels"])
    author_doa(banded, "the transient pack with a band-bounded scheme-scoped RM_HEAD level")
    st, bpk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    bpk = must(st, bpk, "the transient DOA_MATRIX with the band-bounded scoped level")
    check("0n (d) the band-bounded scoped level was drafted, dual-signed and is ACTIVE (a legitimate pack the"
          " pre-fix check refused)", (bpk.get("payload", {}).get("levels") or [{}])[0] == band_level,
          str((bpk.get("payload", {}).get("levels") or [{}])[0]))
    bladder = ladder_only(bpk["payload"])
    in_amt = rm_max / 2.0
    in_ref, _ = rated_deal("SCBI", in_amt, priced=True, scheme=band_scheme)
    in_before = figures_of_record(in_ref)
    ind = must(*call("POST", f"/decision/api/decisions/{in_ref}/route", actor="credit.ops"),
               "route the tagged deal inside the band")
    in_exp = expected_routing(bladder, in_amt, ind.get("finalGrade"), bool(ind.get("deviations")))
    isl = (ind.get("routingBasis") or {}).get("scopedDoaLevel")
    if grade_index(ind.get("finalGrade")) <= grade_index(band_grade):
        check("0n (d) a tagged deal INSIDE the band matches the scoped level and is NOT lifted: the scoped authority is"
              " the ladder's, the rule text names the scoped level and no lift, routingBasis says lifted false",
              ind["requiredAuthority"] == in_exp[0] and "[scoped level" in str(ind.get("ruleApplied"))
              and "lifted" not in str(ind.get("ruleApplied")) and isinstance(isl, dict) and isl.get("lifted") is False
              and isl.get("scopedAuthority") == isl.get("ladderAuthority") == in_exp[0],
              str({"requiredAuthority": ind.get("requiredAuthority"), "rule": ind.get("ruleApplied"), "sl": isl}))
    else:
        check("0n (d) a tagged deal graded below the level's min_grade does not match it: it routes on the ladder with"
              " no scopedDoaLevel", ind["requiredAuthority"] == in_exp[0] and isl is None,
              str({"requiredAuthority": ind.get("requiredAuthority"), "grade": ind.get("finalGrade"), "sl": isl}))
    check_figures_unchanged("0n (d) inside the band", in_before, figures_of_record(in_ref))
    out_ref, _ = rated_deal("SCBO", officer_amount, priced=True, scheme=band_scheme)
    out_before = figures_of_record(out_ref)
    outd = must(*call("POST", f"/decision/api/decisions/{out_ref}/route", actor="credit.ops"),
                "route the tagged deal above the band")
    out_exp = expected_routing(bladder, officer_amount, outd.get("finalGrade"), bool(outd.get("deviations")))
    check("0n (d) BOTH DIRECTIONS: a tagged deal ABOVE the band (officer_amount) never matches the RM_HEAD level — it"
          " routes on the ladder (same authority and rule text) with no scopedDoaLevel, so the band, not max_amount,"
          " is the level's reach", outd["requiredAuthority"] == out_exp[0] and outd.get("ruleApplied") == out_exp[1]
          and "scopedDoaLevel" not in (outd.get("routingBasis") or {}),
          str({k: outd.get(k) for k in ("requiredAuthority", "ruleApplied")}))
    check_figures_unchanged("0n (d) above the band", out_before, figures_of_record(out_ref))

    # The plain governed pack again, so every later section routes on the seeded ladder.
    author_doa(governed(original_payload), "the governed seeded pack after 0n")
    st, rpk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    check("0n the active pack is the governed seeded ladder again (no scoped level left behind)",
          st == 200 and rpk.get("payload") == governed(original_payload), str((st, (rpk or {}).get("version"))))


ROUTE_SIBLINGS = 120


def _timed_call(method, path, actor="credit.ops"):
    t0 = time.monotonic()
    st, b = call(method, path, actor=actor)
    return st, b, t0, time.monotonic()


def run_route_holds_no_connection_section():
    """0l — DecisionService.initiate used to be @Transactional around every upstream read it makes, so the
    service's ONE SQLite connection was held for the whole route and every read in decision-service waited
    behind it. The route is now reads-outside-the-transaction, then one short re-check + write. Pinned on a
    route made deliberately slow and measurable: the obligor has ROUTE_SIBLINGS other applications, each with
    a PENDING decision PLANTED in decision.db (copied from a real routed sibling), so the route reads one
    envelope per sibling from origination. While it runs, a probe reads decision-service in a tight loop; no
    probe may wait for the route (old code: the probe sent just after the route began waited until it
    committed). The planted rows are removed afterwards."""
    print("\n== 0l. A route holds no database connection across its upstream reads ==")
    if not os.path.exists(DECISION_DB):
        print(f"  SKIP  0l needs the live decision.db at {DECISION_DB} to plant the obligor's sibling decisions;"
              " the route's connection hold is NOT asserted on this run")
        return
    cp = new_counterparty("NCX")
    tref, _ = rated_deal("NCT", 1_000_000, counterparty=cp)
    tdec = must(*call("POST", f"/decision/api/decisions/{tref}/route", actor="credit.ops"),
                "route the template sibling (single signatory)")
    sibs = []
    for i in range(ROUTE_SIBLINGS):
        st, app = call("POST", "/origination/api/applications", {
            "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
            "requestedAmount": 1000, "currency": "INR", "tenorMonths": 12, "purpose": f"0l sibling {i}",
            "collateralType": None, "collateralValue": 0, "secured": False}, actor="rm.user")
        sibs.append(must(st, app, f"0l sibling application {i}")["reference"])
    conn = sqlite3.connect(DECISION_DB, timeout=30)
    planted_ids = []
    try:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(credit_decisions)") if r[1] != "id"]
        sel = ", ".join("?" if c == "application_reference" else f'"{c}"' for c in cols)
        names = ", ".join(f'"{c}"' for c in cols)
        for sref in sibs:
            cur = conn.execute(f"INSERT INTO credit_decisions ({names}) SELECT {sel} FROM credit_decisions"
                               " WHERE id = ? AND status = 'PENDING_APPROVAL'", (sref, tdec["id"]))
            if cur.rowcount == 1:
                planted_ids.append(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    try:
        check(f"0l non-vacuity: {ROUTE_SIBLINGS} sibling applications on the obligor each hold a PLANTED PENDING"
              " decision (copied from a real single-signatory route)", len(planted_ids) == ROUTE_SIBLINGS,
              f"{len(planted_ids)} of {ROUTE_SIBLINGS}")
        xref, _ = rated_deal("NCR", 10_000_000, priced=True, counterparty=cp)
        x_before = figures_of_record(xref)
        probe_ref = f"NO-SUCH-DEAL-{int(time.time() * 1000)}"
        result = {}

        def route():
            result["route"] = _timed_call("POST", f"/decision/api/decisions/{xref}/route")

        th = threading.Thread(target=route)
        th.start()
        probes = []
        while th.is_alive():
            st, b, a, z = _timed_call("GET", f"/decision/api/decisions/{probe_ref}/history", actor="rm.user")
            probes.append((a, z, st))
        th.join()
        st, xd, r0, r1 = result["route"]
        xd = must(st, xd, "0l the slow route")
        dur = r1 - r0
        members = ((xd.get("routingBasis") or {}).get("obligorAggregate") or {}).get("members") or []
        check("0l non-vacuity: the route read one envelope per live sibling — every planted sibling and the"
              " template are counted members of the obligor aggregate", len(members) == ROUTE_SIBLINGS + 1,
              f"{len(members)} counted")
        inside = [(a, z, s) for a, z, s in probes if a >= r0 + 0.05 * dur and a <= r1 - 0.05 * dur]
        worst = max((z - a for a, z, _ in inside), default=None)
        check("0l non-vacuity: the route was slow enough to measure (>= 0.2 s) and the probe read decision-service"
              " at least 5 times while it ran, every read 200",
              dur >= 0.2 and len(inside) >= 5 and all(s == 200 for _, _, s in inside),
              f"route {dur:.3f}s, {len(inside)} probes inside, statuses {sorted({s for _, _, s in inside})}")
        check("0l no decision-service read waited for the route: the slowest probe sent while it ran took under"
              " half the route's time (a held connection made it wait until the route committed)",
              worst is not None and worst < 0.5 * dur,
              f"slowest probe {worst if worst is None else round(worst, 3)}s vs route {dur:.3f}s")
        check("0l the restructured route still routes on the obligor aggregate (deal + every live sibling)",
              xd.get("status") == "PENDING_APPROVAL"
              and (xd.get("routingBasis") or {}).get("routedOn") == "OBLIGOR_AGGREGATE"
              and abs(float(xd.get("routedExposure") or 0)
                      - (float((xd.get("routingBasis") or {}).get("dealExposure") or 0)
                         + float(((xd.get("routingBasis") or {}).get("obligorAggregate") or {})
                                 .get("otherLiveExposure") or 0))) < 0.01,
              str((xd.get("status"), xd.get("routedExposure"), (xd.get("routingBasis") or {}).get("routedOn"))))
        check_figures_unchanged("0l", x_before, figures_of_record(xref))

        # ---- 0l (b): a sibling's decide sent mid-route is SERIALISED after the route ----
        # Every decide — the single signature included — shares the route lock (code review #1: a decide that
        # committed between a committee route's read and its write used to leave the engine gate armed for no
        # decision). So a sibling decided mid-route cannot slip under the aggregate at all: its decide waits for
        # the route, the route commits on the aggregate it read (the sibling still PENDING in its basis), and the
        # decide lands after it. Reads never wait (asserted above). The write's re-check (409 ROUTING_MOVED) stays
        # as the backstop for any writer outside the lock.
        first_id = xd["id"]
        res2 = {}

        def route2():
            res2["route"] = _timed_call("POST", f"/decision/api/decisions/{xref}/route")

        th2 = threading.Thread(target=route2)
        th2.start()
        time.sleep(0.4 * dur)
        dsend = time.monotonic()
        st_d, dd = call("POST", f"/decision/api/decisions/{tref}/decide",
                        {"outcome": "APPROVE", "role": tdec["requiredAuthority"],
                         "rationale": "0l: a sibling decided while the obligor's other deal is being routed"},
                        actor="credit.officer")
        dend = time.monotonic()
        th2.join()
        st2, r2, a2, z2 = res2["route"]
        d2 = z2 - a2
        if not (a2 + 0.2 * d2 <= dsend <= z2 - 0.3 * d2):
            print(f"  SKIP  0l (b) the sibling's decide was sent at {dsend - a2:.3f}s of a {d2:.3f}s route, outside its"
                  " middle — the mid-route re-check is NOT asserted on this run")
        else:
            check("0l (b) non-vacuity: the sibling's decide, sent mid-route, succeeded",
                  st_d == 200 and (dd or {}).get("status") == "DECIDED", f"{st_d} {dd}")
            check("0l (b) the sibling's decide WAITED for the route (serialised on the route lock): it answered only"
                  " after the route had committed", dend >= z2 - 0.05, f"decide done {dend - a2:.3f}s, route done"
                  f" {z2 - a2:.3f}s")
            sib = [m for m in (((r2 or {}).get("routingBasis") or {}).get("obligorAggregate") or {}).get("members")
                   or [] if m.get("applicationReference") == tref]
            check("0l (b) the route committed on the aggregate it read: 200, the sibling still PENDING in its basis",
                  st2 == 200 and sib and sib[0].get("decisionStatus") == "PENDING_APPROVAL",
                  f"{st2} {sib} {str(r2)[:200]}")
            st, xl = call("GET", f"/decision/api/decisions/{xref}")
            check("0l (b) ...and nothing interleaved: the deal's latest decision is that route's",
                  st == 200 and xl.get("id") == (r2 or {}).get("id") != first_id,
                  str((st, (xl or {}).get("id"), (r2 or {}).get("id"), first_id)))
            st, x3 = call("POST", f"/decision/api/decisions/{xref}/route", actor="credit.ops")
            check("0l (b) BOTH DIRECTIONS: routed again on the moved aggregate, it routes (a new decision, the decided"
                  " sibling still counted as live exposure)",
                  st == 200 and x3.get("id") != first_id and x3.get("status") == "PENDING_APPROVAL"
                  and any(m.get("applicationReference") == tref and m.get("decisionStatus") == "DECIDED"
                          for m in ((x3.get("routingBasis") or {}).get("obligorAggregate") or {}).get("members") or []),
                  f"{st} {str(x3)[:300]}")
    finally:
        if planted_ids:
            conn = sqlite3.connect(DECISION_DB, timeout=30)
            try:
                conn.execute(f"DELETE FROM credit_decisions WHERE id IN ({','.join('?' * len(planted_ids))})",
                             planted_ids)
                conn.commit()
            finally:
                conn.close()


WORKFLOW_DB = os.path.join(os.path.dirname(DECISION_DB), "workflow.db")
VOTE_PLANTED_DISSENTS = 15000


def _vote_with_probe(ref, member, body):
    """Cast one committee vote on a thread while the probe reads decision-service in a tight loop.
    Returns (status, body, vote seconds, probes sent while it ran, slowest of those probes)."""
    probe_ref = f"NO-SUCH-DEAL-{int(time.time() * 1000)}"
    result = {}

    def vote():
        t0 = time.monotonic()
        st, b = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=member)
        result["vote"] = (st, b, t0, time.monotonic())

    th = threading.Thread(target=vote)
    th.start()
    probes = []
    while th.is_alive():
        st, b, a, z = _timed_call("GET", f"/decision/api/decisions/{probe_ref}/history", actor="rm.user")
        probes.append((a, z, st))
    th.join()
    st, b, v0, v1 = result["vote"]
    dur = v1 - v0
    inside = [(a, z, s) for a, z, s in probes if v0 + 0.05 * dur <= a <= v1 - 0.05 * dur]
    worst = max((z - a for a, z, _ in inside), default=None)
    return st, b, dur, inside, worst


def run_vote_holds_no_connection_section():
    """0m — decide() was @Transactional around everything, so a COMMITTEE vote held decision-service's ONE SQLite
    connection across every workflow-engine call it makes (the gate read and recordApproval; convene on the
    pre-engine path), and every read in decision-service waited behind the engine. A committee vote is now reads
    and engine calls outside any transaction, then one short re-check + write. Pinned on votes made deliberately
    slow and measurable: the round of a fresh committee deal is given VOTE_PLANTED_DISSENTS recorded DISSENTS,
    PLANTED in the live workflow.db (DECLINE rows by names nobody holds, so they count toward no quorum and
    collide with no member), which the engine returns with every gate read and every recordApproval. While each
    vote runs, a probe reads decision-service in a tight loop; no probe may wait for the vote (old code: a probe
    sent just after the vote began waited until it committed). The committee itself behaves exactly as before:
    one vote leaves it pending, the router and a repeat voter are refused, the second member decides it BY
    COMMITTEE, and the figures of record are byte-identical. The planted rows are removed afterwards."""
    print("\n== 0m. A committee vote holds no database connection across the workflow engine ==")
    if not (os.path.exists(DECISION_DB) and os.path.exists(WORKFLOW_DB)):
        print(f"  SKIP  0m needs the live decision.db and workflow.db beside {DECISION_DB} to plant the round's"
              " dissents; the committee vote's connection hold is NOT asserted on this run")
        return
    mref, _ = rated_deal("NCV", committee_amount, priced=True)
    m_before = figures_of_record(mref)
    md = must(*call("POST", f"/decision/api/decisions/{mref}/route", actor="credit.ops"),
              "0m route the committee fixture")
    st, g0 = gate_of(mref)
    g0 = must(st, g0, "0m the fixture's engine gate")
    check("0m non-vacuity: the fixture routed as a committee of two with an armed, empty engine gate",
          md.get("committeeMode") is True and md.get("quorumRequired") == 2
          and md.get("approvalGateStageKey") == "APPROVAL" and g0.get("armed") is True
          and g0.get("approvals") == 0 and not (g0.get("recordedApprovals") or []) and g0.get("entryStamp"),
          str((md.get("requiredAuthority"), md.get("committeeMode"), md.get("quorumRequired"),
               {k: g0.get(k) for k in ("armed", "approvals", "entryStamp")})))
    members = committee_members(md["requiredAuthority"], md.get("routedBy"), 2)
    if len(members) < 2:
        check("0m non-vacuity: two distinct eligible committee members", False, str(members))
        return
    entry = int(g0["entryStamp"])
    conn = sqlite3.connect(f"file:{WORKFLOW_DB}?mode=rw", uri=True, timeout=30)
    planted = 0
    try:
        row = conn.execute("SELECT id FROM workflow_instances WHERE application_reference = ?", (mref,)).fetchone()
        if row is not None:
            now_ms = int(time.time() * 1000)
            cur = conn.executemany(
                "INSERT INTO workflow_approvals (instance_id, stage_key, entry_stamp, approver, approver_type,"
                " approver_role, outcome, approving, rationale, conditions, cast_at)"
                " VALUES (?, 'APPROVAL', ?, ?, 'HUMAN', ?, 'DECLINE', 0, '0m planted dissent', '[]', ?)",
                [(row[0], entry, f"zz.0m.dissent.{i:05d}", md["requiredAuthority"], now_ms)
                 for i in range(VOTE_PLANTED_DISSENTS)])
            planted = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    try:
        st, g1 = gate_of(mref)
        check(f"0m non-vacuity: the fixture's round holds {VOTE_PLANTED_DISSENTS} PLANTED dissents and still no"
              " approval — the gate the engine returns on every read and every recordApproval is that heavy",
              planted == VOTE_PLANTED_DISSENTS and st == 200 and g1.get("armed") is True
              and g1.get("approvals") == 0 and len(g1.get("recordedApprovals") or []) == VOTE_PLANTED_DISSENTS
              and g1.get("entryStamp") == g0.get("entryStamp"),
              str((planted, st, (g1 or {}).get("approvals"), len((g1 or {}).get("recordedApprovals") or []))))

        a, b = members[0], members[1]
        body = {"outcome": "APPROVE", "role": md["requiredAuthority"], "rationale": "0m vote"}
        st, v1, dur, inside, worst = _vote_with_probe(mref, a, dict(body, rationale=f"0m vote ({a})"))
        check(f"0m the first vote ({a}) is recorded and leaves the committee pending (one of two)",
              st == 200 and (v1 or {}).get("status") == "PENDING_APPROVAL", f"{st} {str(v1)[:300]}")
        check("0m non-vacuity: the vote was slow enough to measure (>= 0.2 s) and the probe read decision-service"
              " at least 5 times while it ran, every read 200",
              dur >= 0.2 and len(inside) >= 5 and all(s == 200 for _, _, s in inside),
              f"vote {dur:.3f}s, {len(inside)} probes inside, statuses {sorted({s for _, _, s in inside})}")
        check("0m no decision-service read waited for the vote: the slowest probe sent while it ran took under half"
              " the vote's time (a held connection made it wait until the vote committed)",
              worst is not None and worst < 0.5 * dur,
              f"slowest probe {worst if worst is None else round(worst, 3)}s vs vote {dur:.3f}s")
        st, g2 = gate_of(mref)
        check("0m ...and the engine holds that one approval (plus the planted dissents), not yet satisfied",
              st == 200 and g2.get("approvals") == 1 and g2.get("satisfied") is False
              and [x.get("approver") for x in (g2.get("recordedApprovals") or []) if x.get("approving")] == [a],
              str((st, (g2 or {}).get("approvals"), (g2 or {}).get("satisfied"))))

        # Every committee behaviour is unchanged: the router and a repeat voter are refused, nothing moves.
        st, r = call("POST", f"/decision/api/decisions/{mref}/decide", dict(body, rationale="0m router"),
                     actor=md.get("routedBy") or "credit.ops")
        check("0m the router still cannot vote on its own deal (403)", st == 403, f"{st} {str(r)[:200]}")
        st, r = call("POST", f"/decision/api/decisions/{mref}/decide", dict(body, rationale="0m again"), actor=a)
        check(f"0m '{a}' still cannot vote twice in one round (403)", st == 403, f"{st} {str(r)[:200]}")
        st, dnow = call("GET", f"/decision/api/decisions/{mref}")
        check("0m ...and the decision is still PENDING_APPROVAL after both refusals",
              st == 200 and dnow.get("status") == "PENDING_APPROVAL", str((st, (dnow or {}).get("status"))))

        st, v2, dur2, inside2, worst2 = _vote_with_probe(mref, b, dict(body, rationale=f"0m vote ({b})"))
        check(f"0m the second member ({b}) meets the quorum: DECIDED, APPROVE, by COMMITTEE",
              st == 200 and (v2 or {}).get("status") == "DECIDED" and v2.get("outcome") == "APPROVE"
              and v2.get("decidedBy") == "COMMITTEE", f"{st} {str(v2)[:300]}")
        check("0m no decision-service read waited for the quorum-meeting vote either (its finalisation is one short"
              " write after the engine has answered)",
              dur2 >= 0.2 and len(inside2) >= 5 and worst2 is not None and worst2 < 0.5 * dur2,
              f"vote {dur2:.3f}s, {len(inside2)} probes inside, slowest {worst2}")
        t, _, _ = routed_event(mref)
        rec = [e for e in t if e.get("eventType") == "DECISION_RECORDED"]
        cast = [e for e in t if e.get("eventType") == "COMMITTEE_VOTE_CAST"]
        check("0m the trail is unchanged in shape: one COMMITTEE_VOTE_CAST per member (HUMAN) and one SYSTEM"
              " DECISION_RECORDED naming both approving members",
              len(cast) == 2 and all(e.get("actorType") == "HUMAN" for e in cast) and len(rec) == 1
              and rec[0].get("actorType") == "SYSTEM"
              and {m.get("approver") for m in ((rec[0].get("detail") or {}).get("approvingMembers") or [])} == {a, b},
              str([(e.get("eventType"), e.get("actorType")) for e in cast + rec]))
        check_figures_unchanged("0m", m_before, figures_of_record(mref))
    finally:
        conn = sqlite3.connect(f"file:{WORKFLOW_DB}?mode=rw", uri=True, timeout=30)
        try:
            conn.execute("DELETE FROM workflow_approvals WHERE approver LIKE 'zz.0m.dissent.%' AND entry_stamp = ?",
                         (entry,))
            conn.commit()
        finally:
            conn.close()


try:
    run_doa_total_section()
    run_off_ladder_and_declared_committee_section()
    run_scoped_level_cannot_lower_section()
    run_route_holds_no_connection_section()
    run_vote_holds_no_connection_section()
    author_committee_pack()
    st, chk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    chk = must(st, chk, "committee pack active")
    cc = next((lv for lv in chk["payload"]["levels"] if lv.get("authority") == "CREDIT_COMMITTEE"), {})
    check("committee DOA_MATRIX active (CREDIT_COMMITTEE flagged, quorum 2)",
          cc.get("committee") is True and cc.get("quorum") == 2, str(cc))

    # ============================================================ 3. committee / quorum
    print("\n== 3. Committee / quorum decision mode ==")
    cref, _ = rated_deal("CMTE", committee_amount)
    # Route by a committee member -> that member becomes the proposer and cannot vote (SoD).
    st, routed = call("POST", f"/decision/api/decisions/{cref}/route", actor="credit.committee")
    routed = must(st, routed, "route committee deal")
    check("deal routed to CREDIT_COMMITTEE in committee mode",
          routed["requiredAuthority"] == "CREDIT_COMMITTEE" and routed["committeeMode"] is True,
          f"{routed.get('requiredAuthority')} committee={routed.get('committeeMode')}")
    check("quorum required = 2, status PENDING_APPROVAL, router recorded",
          routed["quorumRequired"] == 2 and routed["status"] == "PENDING_APPROVAL"
          and routed["routedBy"] == "credit.committee", str(routed))

    # ---- THE COMMITTEE'S STATE IS IN THE ENGINE, not in this service ----
    # Routing a committee tier arms a multi-actor approval gate on the lifecycle's approval stage.
    # Everything below reads it from workflow-service directly, so a committee that was merely
    # "tallied with the same arithmetic" locally would fail here.
    check("the decision names the WORKFLOW stage that hosts its gate",
          routed.get("approvalGateStageKey") == "APPROVAL", str(routed.get("approvalGateStageKey")))
    st, g = gate_of(cref)
    g = must(st, g, "engine approval gate for the committee deal")
    check("workflow-service holds an ARMED gate for this deal: quorum 2, router excluded, 0 votes",
          g["armed"] is True and g["quorum"] == 2 and g["excludedActor"] == "credit.committee"
          and g["approvals"] == 0 and g["satisfied"] is False and g["stageStatus"] == "IN_PROGRESS",
          str({k: g.get(k) for k in ("armed", "quorum", "excludedActor", "approvals", "satisfied",
                                     "stageStatus")}))
    # The grade of record, captured before a single vote is cast.
    st, rb = call("GET", f"/risk/api/risk/{cref}")
    rb = must(st, rb, "risk before the committee sits")
    cmte_grade_before, cmte_pd_before = rb["rating"]["finalGrade"], rb["rating"]["pd"]

    body = {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "Within appetite"}
    st, r = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="credit.committee")
    check("the member who routed the deal cannot vote (SoD) -> 403", st == 403, f"{st} {r}")
    # WHOSE refusal it is, is the point of this round: the router exclusion is enforced by the
    # ENGINE's gate, so the 403 is relayed from workflow-service rather than decided locally. If
    # the committee were still tallied in decision-service this message could not say so.
    check("the router's 403 is the ENGINE's refusal, relayed",
          "Workflow engine refused" in str(r), str(r))
    st, r = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="analyst.user")
    check("insufficient-authority actor cannot vote -> 403", st == 403, f"{st} {r}")
    # BOTH DIRECTIONS on where each refusal comes from: ranking delegated authority is NOT the
    # engine's job and stays here, so this 403 must NOT be an engine relay. Asserting only the
    # first message would pass just as well if everything were relayed, or nothing was.
    check("the insufficient-authority 403 is decided HERE (DoA ranking is not the engine's job)",
          "Workflow engine refused" not in str(r) and "CREDIT_COMMITTEE" in str(r), str(r))
    st, g = gate_of(cref)
    g = must(st, g, "gate after the two refusals")
    check("neither refused attempt reached the engine's round (still 0 approvals, 0 dissents)",
          g["approvals"] == 0 and g["dissents"] == 0, str((g.get("approvals"), g.get("dissents"))))

    st, v1 = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="cro")
    v1 = must(st, v1, "vote 1 (cro)")
    check("first approving vote leaves the decision PENDING_APPROVAL (quorum not met)",
          v1["status"] == "PENDING_APPROVAL" and v1.get("outcome") is None, str(v1.get("status")))
    st, g = gate_of(cref)
    g = must(st, g, "gate after vote 1")
    check("the first vote landed in the ENGINE's gate (1 of 2), stage still open",
          g["approvals"] == 1 and g["satisfied"] is False and g["stageStatus"] == "IN_PROGRESS",
          str({k: g.get(k) for k in ("approvals", "satisfied", "stageStatus")}))
    check("the engine recorded the voter with a SERVER-derived actorType and the DoA role this"
          " service resolved",
          len(g["recordedApprovals"]) == 1
          and g["recordedApprovals"][0]["approver"] == "cro"
          and g["recordedApprovals"][0]["approverType"] == "HUMAN"
          and g["recordedApprovals"][0]["approverRole"] in ("CRO", "CREDIT_COMMITTEE", "BOARD_COMMITTEE"),
          str(g.get("recordedApprovals")))
    st, dup = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="cro")
    check("a member cannot vote twice (SoD) -> 403", st == 403, f"{st}")
    check("the double-vote 403 is the ENGINE's refusal too (one SoD implementation, not two)",
          "Workflow engine refused" in str(dup), str(dup))

    st, v2 = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="credit.officer.bot")
    v2 = must(st, v2, "vote 2 (credit.officer.bot)")
    check("second approving vote meets quorum -> DECIDED",
          v2["status"] == "DECIDED" and v2["outcome"] == "APPROVE", str(v2))
    check("finalised as a COMMITTEE decision", v2["decidedBy"] == "COMMITTEE", str(v2.get("decidedBy")))
    st, after = call("POST", f"/decision/api/decisions/{cref}/decide", body, actor="demo.user")
    check("no vote accepted after the decision is DECIDED -> 409", st == 409, f"{st}")
    st, votes = call("GET", f"/decision/api/decisions/{cref}/votes")
    votes = must(st, votes, "votes")
    voters = sorted(v["voter"] for v in votes)
    check("exactly the two qualifying votes recorded (no rejected attempts persisted)",
          voters == ["credit.officer.bot", "cro"], str(voters))
    check("the votes are READ BACK FROM THE ENGINE (source=ENGINE on every row)",
          len(votes) == 2 and all(v.get("source") == "ENGINE" for v in votes),
          str([v.get("source") for v in votes]))
    check("the Committee Room's columns survive the move (voter / voterRole / voteOutcome / castAt)",
          len(votes) >= 1 and all(v.get("voterRole") and v.get("voteOutcome") == "APPROVE"
                                  and v.get("castAt") and v.get("dissent") is False for v in votes),
          str([(v.get("voterRole"), v.get("voteOutcome"), v.get("dissent")) for v in votes]))

    # The quorum CLOSED THE STAGE and moved the lifecycle — the committee is a stage, so this is
    # the ordinary stage machinery, not committee-specific code.
    st, g = gate_of(cref)
    g = must(st, g, "gate after quorum")
    check("the engine's gate is satisfied and its stage COMPLETE",
          g["satisfied"] is True and g["approvals"] == 2 and g["stageStatus"] == "COMPLETE",
          str({k: g.get(k) for k in ("satisfied", "approvals", "stageStatus")}))
    by_key, inst = wf_stages(cref)
    check("the APPROVAL stage records who closed it and that they were HUMAN",
          by_key.get("APPROVAL", {}).get("completedBy") == "credit.officer.bot"
          and by_key.get("APPROVAL", {}).get("completedByType") == "HUMAN",
          str(by_key.get("APPROVAL")))
    check("the lifecycle cursor moved past the satisfied committee",
          inst.get("currentStageKey") not in (None, "APPROVAL"), str(inst.get("currentStageKey")))

    # The engine's OWN trail carries the committee acts, with the quorum arithmetic it acted on.
    st, wtrail = call("GET", f"/workflow/api/audit/subject?type=WorkflowInstance&id={cref}")
    wtrail = must(st, wtrail, "engine trail for the committee deal")
    wrec = [e for e in wtrail if e.get("eventType") == "WORKFLOW_APPROVAL_RECORDED"]
    wmet = [e for e in wtrail if e.get("eventType") == "WORKFLOW_APPROVAL_QUORUM_MET"]
    check("both votes are on the ENGINE's append-only trail, stamped HUMAN with the voter named",
          len(wrec) == 2 and all(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in wrec),
          str([(e.get("actor"), e.get("actorType")) for e in wrec]))
    check("the engine stamped exactly one QUORUM_MET, quoting 2 of 2",
          len(wmet) == 1 and (wmet[0].get("detail") or {}).get("approvals") == 2
          and (wmet[0].get("detail") or {}).get("quorum") == 2, str(wmet))
    # And THIS service's own committee events are unchanged — the shipped audit contract.
    st, dtrail = call("GET", f"/decision/api/audit/subject?type=Application&id={cref}")
    dtrail = must(st, dtrail, "decision trail for the committee deal")
    cast = [e for e in dtrail if e.get("eventType") == "COMMITTEE_VOTE_CAST"]
    metq = [e for e in dtrail if e.get("eventType") == "COMMITTEE_QUORUM_MET"]
    recd = [e for e in dtrail if e.get("eventType") == "DECISION_RECORDED"]
    check("decision-service still emits COMMITTEE_VOTE_CAST x2, COMMITTEE_QUORUM_MET and"
          " DECISION_RECORDED (the shipped audit contract)",
          len(cast) == 2 and len(metq) == 1 and len(recd) == 1,
          str({"cast": len(cast), "met": len(metq), "recorded": len(recd)}))
    check("each member's vote and the quorum-meeting act stay HUMAN acts by named members",
          all(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in cast + metq),
          str([(e.get("eventType"), e.get("actor"), e.get("actorType")) for e in cast + metq]))
    # P0-3d: 'COMMITTEE' is not a human. The finalisation the quorum produced is stamped SYSTEM ('engine')
    # and names every approving member of the deciding round, so it traces to the named humans behind it.
    recd_detail = (recd[0].get("detail") or {}) if recd else {}
    check("the committee's DECISION_RECORDED is SYSTEM ('engine') and names both approving members",
          len(recd) == 1 and recd[0].get("actorType") == "SYSTEM" and recd[0].get("actor") == "engine"
          and sorted(m.get("approver") for m in recd_detail.get("approvingMembers") or [])
          == ["credit.officer.bot", "cro"]
          and recd_detail.get("quorum") == 2 and recd_detail.get("decidedBy") == "COMMITTEE",
          str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in recd]))

    # AUTHORITATIVE FIGURES UNCHANGED by the whole committee round.
    st, ra = call("GET", f"/risk/api/risk/{cref}")
    ra = must(st, ra, "risk after the committee sat")
    check("authoritative grade + PD byte-identical before and after the committee round",
          ra["rating"]["finalGrade"] == cmte_grade_before and ra["rating"]["pd"] == cmte_pd_before,
          f"{cmte_grade_before}/{cmte_pd_before} -> {ra['rating']['finalGrade']}/{ra['rating']['pd']}")

    # ============================================================ 3b. the committee IS a stage
    print("\n== 3b. Block / unblock / withdraw act on a committee like any other stage ==")
    cref2, _ = rated_deal("CMTB", committee_amount)
    st, routed2 = call("POST", f"/decision/api/decisions/{cref2}/route", actor="credit.ops")
    routed2 = must(st, routed2, "route the second committee deal")
    check("second committee deal routed with a gate on APPROVAL",
          routed2["committeeMode"] is True and routed2.get("approvalGateStageKey") == "APPROVAL",
          str((routed2.get("committeeMode"), routed2.get("approvalGateStageKey"))))
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/stages/APPROVAL/block",
                 {"reason": "chair unavailable"}, actor="credit.ops")
    must(st, _, "block the committee's stage")
    st, blocked = call("POST", f"/decision/api/decisions/{cref2}/decide", body, actor="cro")
    check("a BLOCKED committee refuses a vote -> 409, because block works on this stage like any"
          " other", st == 409 and "BLOCKED" in str(blocked), f"{st} {blocked}")
    st, g2 = gate_of(cref2)
    g2 = must(st, g2, "gate while blocked")
    check("the blocked gate recorded nothing and names its reason",
          g2["approvals"] == 0 and g2["blockedReason"] == "chair unavailable",
          str((g2.get("approvals"), g2.get("blockedReason"))))
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/stages/APPROVAL/unblock",
                 actor="credit.ops")
    must(st, _, "unblock the committee's stage")
    # BOTH DIRECTIONS: the 409 above was the block, not a dead committee — the same actor, the same
    # body and the same deal now succeed.
    st, after_unblock = call("POST", f"/decision/api/decisions/{cref2}/decide", body, actor="cro")
    after_unblock = must(st, after_unblock, "vote after unblock")
    check("UNBLOCKING resumes the committee: the same vote now lands and the deal stays pending",
          after_unblock["status"] == "PENDING_APPROVAL", str(after_unblock.get("status")))
    st, g2b = gate_of(cref2)
    g2b = must(st, g2b, "gate after unblock")
    check("the resumed round holds the vote (1 of 2)", g2b["approvals"] == 1, str(g2b.get("approvals")))
    # The workflow withdrawal is the deal's owning RM's act (owner decision 2026-12-03): rm.user created the
    # counterparty, so it is the RM of record.
    st, _ = call("POST", f"/workflow/api/workflow/instances/{cref2}/withdraw",
                 {"note": "deal pulled before the committee reconvened"}, actor="rm.user")
    must(st, _, "withdraw the committee's lifecycle as the deal's owning RM")
    st, gone = call("POST", f"/decision/api/decisions/{cref2}/decide", body,
                    actor="credit.officer.bot")
    check("a WITHDRAWN lifecycle refuses the remaining vote -> 409 (the committee dies with the"
          " deal, with no committee-specific code)", st == 409 and "WITHDRAWN" in str(gone),
          f"{st} {gone}")

    # ============================================================ 3c. the engine's gate is not a second door
    print("\n== 3c. A committee decision is finalised only from a round that honours its routing ==")

    def engine_open(ref, quorum, excluded, actor):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates",
                    {"stageKey": "APPROVAL", "quorum": quorum, "excludedActor": excluded,
                     "note": "re-armed directly at the engine"}, actor=actor)

    def engine_vote(ref, actor, outcome="APPROVE"):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/APPROVAL/record",
                    {"outcome": outcome, "rationale": f"direct engine vote by {actor}"}, actor=actor)

    def decision_of(ref):
        st, d = call("GET", f"/decision/api/decisions/{ref}")
        return must(st, d, f"decision of {ref}")

    # (a) The router re-arms its own empty round at quorum 1 with no exclusion, then votes there.
    tref, _ = rated_deal("CMTT", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{tref}/route", actor="credit.committee"), "route tref")
    st, rearm = engine_open(tref, 1, None, "credit.committee")
    must(st, rearm, "the convener re-arms its own empty round (the engine permits a convener this)")
    st, sv = engine_vote(tref, "credit.committee")
    sv = must(st, sv, "the router votes on the round it re-armed")
    check("non-vacuity: the tampered engine gate really reads SATISFIED at quorum 1",
          sv["satisfied"] is True and sv["quorum"] == 1, str((sv.get("satisfied"), sv.get("quorum"))))
    st, r = call("POST", f"/decision/api/decisions/{tref}/decide", body, actor="credit.committee")
    check("the router cannot finalise its own committee from the convergence branch -> 403",
          st == 403 and "routed this deal" in str(r), f"{st} {r}")
    st, r = call("POST", f"/decision/api/decisions/{tref}/decide",
                 {"outcome": "DECLINE", "role": "CREDIT_COMMITTEE", "rationale": "no"}, actor="cro")
    check("a ranked member's /decide does NOT finalise from a gate whose terms were rewritten -> 409",
          st == 409 and "committee terms" in str(r), f"{st} {r}")
    d = decision_of(tref)
    check("the decision is still PENDING_APPROVAL with no outcome (the tampered gate decided nothing)",
          d["status"] == "PENDING_APPROVAL" and d.get("outcome") is None,
          str((d.get("status"), d.get("outcome"))))

    # (b) The terms are intact, but the round holds an approval below the deal's DoA rank.
    uref2, _ = rated_deal("CMTU", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{uref2}/route", actor="credit.ops"), "route uref2")
    must(*engine_vote(uref2, "cro"), "a ranked member votes directly at the engine")
    st, lo = engine_vote(uref2, "credit.officer")
    lo = must(st, lo, "a CREDIT_OFFICER (rank below CREDIT_COMMITTEE) votes directly at the engine")
    check("non-vacuity: the engine counted both and reads SATISFIED at the routed quorum 2",
          lo["satisfied"] is True and lo["quorum"] == 2 and lo["approvals"] == 2,
          str((lo.get("satisfied"), lo.get("quorum"), lo.get("approvals"))))
    st, r = call("POST", f"/decision/api/decisions/{uref2}/decide", body, actor="credit.officer.bot")
    check("finalisation re-ranks every approver: a below-rank approval in the round -> 403",
          st == 403 and "CREDIT_COMMITTEE" in str(r) and "credit.officer" in str(r), f"{st} {r}")
    d = decision_of(uref2)
    check("...and the decision stays PENDING_APPROVAL",
          d["status"] == "PENDING_APPROVAL" and d.get("outcome") is None, str(d.get("status")))

    # (c) Re-routing over a round with votes in flight would hand them to the new decision.
    rref, _ = rated_deal("CMTR", committee_amount)
    first = must(*call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops"), "route rref")
    second = must(*call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops"),
                  "re-route rref while its round is still EMPTY")
    check("BOTH DIRECTIONS: re-routing over an EMPTY round is allowed (it carries nothing)",
          second["id"] != first["id"] and second["status"] == "PENDING_APPROVAL", str((first["id"], second["id"])))
    must(*call("POST", f"/decision/api/decisions/{rref}/decide", body, actor="cro"), "vote 1 on rref")
    st, r = call("POST", f"/decision/api/decisions/{rref}/route", actor="credit.ops")
    check("re-routing while the committee round holds a vote -> 409 naming the round in flight",
          st == 409 and "in flight" in str(r), f"{st} {r}")
    d = decision_of(rref)
    check("...and the decision the vote was cast on is still the latest one",
          d["id"] == second["id"] and d["status"] == "PENDING_APPROVAL", str((d.get("id"), second["id"])))
    st, fin = call("POST", f"/decision/api/decisions/{rref}/decide", body, actor="credit.officer.bot")
    fin = must(st, fin, "vote 2 on rref")
    check("the legitimate committee still decides after every refusal above (re-check is not a dead end)",
          fin["status"] == "DECIDED" and fin["outcome"] == "APPROVE" and fin["decidedBy"] == "COMMITTEE",
          str((fin.get("status"), fin.get("outcome"), fin.get("decidedBy"))))

    def votes_of(ref):
        st, vs = call("GET", f"/decision/api/decisions/{ref}/votes")
        return st, (vs if isinstance(vs, list) else [])

    def send_back(ref, to_stage, note):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/send-back",
                    {"toStageKey": to_stage, "note": note}, actor="credit.ops")

    def sanction_codes(ref):
        st, reg = call("GET", f"/decision/api/cps/{ref}")
        reg = must(st, reg, f"cp register of {ref}")
        return sorted({c["code"] for c in reg if c.get("source") == "SANCTION"})

    def trail(ref):
        st, t = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
        return must(st, t, f"decision trail of {ref}")

    # ============================================================ 3d. the sanction record is the DECIDING round
    print("\n== 3d. A decided committee's votes are the round that DECIDED it, after any send-back ==")
    # The engine scopes a round to the gate stage's ENTRY. /votes used to read the stage's CURRENT
    # round, so a send-back to (or past) APPROVAL after the decision re-entered the stage with an empty
    # round and the sanction record of a decision "by COMMITTEE" read as no votes at all.
    vref, _ = rated_deal("CMTV", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{vref}/route", actor="credit.ops"), "route vref")
    must(*call("POST", f"/decision/api/decisions/{vref}/decide", body, actor="cro"), "vref vote 1")
    vdec = must(*call("POST", f"/decision/api/decisions/{vref}/decide", body, actor="credit.officer.bot"),
                "vref vote 2")
    vg = must(*gate_of(vref), "vref gate after quorum")
    deciding = vg.get("entryStamp")
    # The persisted row, read back — the decide RESPONSE serialises the in-memory instant at a finer
    # precision than the column stores, so "untouched" below is compared against what was stored.
    vstored = decision_of(vref)
    check("non-vacuity: vref was DECIDED by COMMITTEE on a satisfied engine round with an entry stamp",
          vdec["status"] == "DECIDED" and vdec["decidedBy"] == "COMMITTEE" and vg["satisfied"] is True
          and isinstance(deciding, int), str((vdec.get("status"), vdec.get("decidedBy"), deciding)))
    check("the decision records the round that DECIDED it (decidingEntryStamp == the gate's entry stamp)",
          vdec.get("decidingEntryStamp") == deciding and deciding is not None,
          str((vdec.get("decidingEntryStamp"), deciding)))
    st, vv = votes_of(vref)
    vids = sorted(v.get("id") for v in vv)
    check("before any send-back: the two ENGINE votes, each naming the deciding round",
          st == 200 and len(vv) == 2 and all(v.get("source") == "ENGINE"
                                             and v.get("roundEntryStamp") == deciding for v in vv),
          str([(v.get("voter"), v.get("source"), v.get("roundEntryStamp")) for v in vv]))

    st, sb = send_back(vref, "APPROVAL", "Sanction to be re-examined after the decision")
    must(st, sb, "send vref back to APPROVAL after the decision")
    vg2 = must(*gate_of(vref), "vref gate after the send-back")
    rearmed = vg2.get("entryStamp")
    check("non-vacuity: the send-back RE-ARMED the gate on a fresh, EMPTY round (new entry, 0 of 2)",
          vg2["armed"] is True and vg2["stageStatus"] == "IN_PROGRESS" and vg2["approvals"] == 0
          and len(vg2.get("recordedApprovals") or []) == 0 and rearmed is not None and rearmed != deciding,
          str({k: vg2.get(k) for k in ("armed", "stageStatus", "approvals", "entryStamp")}))
    st, vv2 = votes_of(vref)
    st_h, hist = call("GET", f"/workflow/api/workflow/instances/{vref}/approval-gates/APPROVAL/history")
    hist_ids = sorted(a.get("id") for a in (hist if isinstance(hist, list) else [])
                      if a.get("entryStamp") == deciding)
    check("/votes on the DECIDED decision still returns the two votes that decided it — not the empty"
          " current round — and they are exactly the engine history's rows for the deciding round",
          st == 200 and len(vids) == 2 and sorted(v.get("id") for v in vv2) == vids == hist_ids
          and all(v.get("source") == "ENGINE" and v.get("roundEntryStamp") == deciding for v in vv2),
          f"HTTP {st}: {[(v.get('id'), v.get('voter')) for v in vv2]} vs {vids} / history {hist_ids}")

    # The behaviour chosen for the re-armed gate: the DECIDED decision is NOT reopened by it (a
    # send-back over a decided sanction is the engine saying "redo this stage"); the governed way
    # forward is a RE-ROUTE, which convenes a NEW decision on the fresh round. Both directions.
    st, r = call("POST", f"/decision/api/decisions/{vref}/decide", body, actor="credit.committee")
    check("the re-armed gate does not reopen the DECIDED decision -> 409 'already decided'",
          st == 409 and "already been decided" in str(r), f"{st} {r}")
    vd = decision_of(vref)
    check("...and the decided row is untouched (same id, outcome, decidedAt and deciding round)",
          vd["id"] == vstored["id"] == vdec["id"] and vd["outcome"] == vstored["outcome"]
          and vd["decidedAt"] == vstored["decidedAt"] and vd.get("decidingEntryStamp") == deciding,
          str((vd.get("id"), vd.get("outcome"), vd.get("decidingEntryStamp"))))
    rr = must(*call("POST", f"/decision/api/decisions/{vref}/route", actor="credit.ops"),
              "re-route vref onto the re-armed gate")
    check("a RE-ROUTE feeds the re-armed gate: a NEW committee decision, PENDING, on the APPROVAL gate",
          rr["id"] != vdec["id"] and rr["status"] == "PENDING_APPROVAL" and rr["committeeMode"] is True
          and rr.get("approvalGateStageKey") == "APPROVAL", str((rr.get("id"), rr.get("status"))))
    st, nv = votes_of(vref)
    check("the new decision starts with NO votes — the decided round is not carried over to it",
          st == 200 and nv == [], str(nv))
    must(*call("POST", f"/decision/api/decisions/{vref}/decide", body, actor="cro"), "vref re-route vote 1")
    nfin = must(*call("POST", f"/decision/api/decisions/{vref}/decide", body, actor="credit.officer.bot"),
                "vref re-route vote 2")
    check("the new committee decides on the FRESH round and records that round as its deciding one",
          nfin["status"] == "DECIDED" and nfin["decidedBy"] == "COMMITTEE"
          and nfin.get("decidingEntryStamp") == rearmed,
          str((nfin.get("status"), nfin.get("decidingEntryStamp"), rearmed)))
    st, nv2 = votes_of(vref)
    check("the new decision's sanction record is ITS round: two votes, none of them the earlier round's",
          st == 200 and len(nv2) == 2 and all(v.get("roundEntryStamp") == rearmed for v in nv2)
          and not ({v.get("id") for v in nv2} & set(vids)),
          str([(v.get("id"), v.get("roundEntryStamp")) for v in nv2]))

    # ============================================================ 3e. convergence takes nothing from the caller
    print("\n== 3e. Convergence finalises from the engine's round — never from the caller's request ==")

    def engine_vote_full(ref, actor, outcome, rationale, conditions):
        return call("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/APPROVAL/record",
                    {"outcome": outcome, "rationale": rationale, "conditions": conditions}, actor=actor)

    # Two ranked members vote directly at the engine (the same state a 502 after the engine committed
    # the quorum-meeting vote leaves): the round is at quorum, the decision is still PENDING.
    xref, xfac = rated_deal("CMTX", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{xref}/route", actor="credit.ops"), "route xref")
    must(*engine_vote_full(xref, "cro", "CONDITIONAL_APPROVE", "cro: approve subject to the escrow",
                           ["Escrow of the promoter infusion"]), "cro votes at the engine")
    xg = must(*engine_vote_full(xref, "credit.officer.bot", "APPROVE",
                                "bot: within appetite (the quorum-meeting vote)", []),
              "credit.officer.bot votes at the engine")
    check("non-vacuity: the engine round is at quorum on an ACTIVE lifecycle while the decision is PENDING",
          xg["satisfied"] is True and xg["approvals"] == 2 and xg["quorum"] == 2
          and xg["instanceStatus"] == "ACTIVE" and decision_of(xref)["status"] == "PENDING_APPROVAL",
          str({k: xg.get(k) for k in ("satisfied", "approvals", "quorum", "instanceStatus")}))
    st, r = call("POST", f"/decision/api/decisions/{xref}/decide",
                 {"outcome": "DECLINE", "role": "CREDIT_COMMITTEE", "rationale": "I would have declined"},
                 actor="credit.committee")
    check("a DECLINE submitted after the round closed is REFUSED -> 409, not converted into an approval",
          st == 409 and "will not be converted" in str(r), f"{st} {r}")
    xd0 = decision_of(xref)
    check("...the decision is still PENDING_APPROVAL with no outcome and no decider",
          xd0["status"] == "PENDING_APPROVAL" and xd0.get("outcome") is None and xd0.get("decidedBy") is None,
          str((xd0.get("status"), xd0.get("outcome"), xd0.get("decidedBy"))))

    caller_req = {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE",
                  "rationale": "CALLER TEXT - this is not the committee's rationale",
                  "conditions": ["CALLER-ONLY free-text condition"],
                  "conditionsPrecedent": [{"facilityRef": xfac, "code": "COS-CALLER-ONLY",
                                           "title": "A condition only the caller asked for", "mandatory": True}]}
    # The REQUESTED OUTCOME is respected or refused, never replaced: this round closed CONDITIONAL_APPROVE (one
    # conditional vote), so an APPROVE request is refused naming the round's outcome — it used to come back
    # DECIDED CONDITIONAL_APPROVE, a different outcome from the one the caller submitted.
    st, r = call("POST", f"/decision/api/decisions/{xref}/decide", caller_req, actor="credit.committee")
    check("an APPROVE submitted on a round that closed CONDITIONAL_APPROVE is REFUSED -> 409"
          " CONVERGENCE_OUTCOME_MISMATCH naming the round's outcome (not replaced by it)",
          st == 409 and "CONVERGENCE_OUTCOME_MISMATCH" in str(r) and "as CONDITIONAL_APPROVE" in str(r),
          f"{st} {r}")
    xdm = decision_of(xref)
    check("...the decision is still PENDING_APPROVAL with no outcome (the mismatch recorded nothing)",
          xdm["status"] == "PENDING_APPROVAL" and xdm.get("outcome") is None, str((xdm.get("status"), xdm.get("outcome"))))
    caller_req = dict(caller_req, outcome="CONDITIONAL_APPROVE")
    st, xd = call("POST", f"/decision/api/decisions/{xref}/decide", caller_req, actor="credit.committee")
    xd = must(st, xd, "a request in the round's own outcome finalises the converged round")
    check("BOTH DIRECTIONS: a request in the round's own outcome finalises it as the COMMITTEE's, outcome from"
          " the round (one CONDITIONAL vote -> CONDITIONAL_APPROVE)",
          xd["status"] == "DECIDED" and xd["decidedBy"] == "COMMITTEE" and xd["outcome"] == "CONDITIONAL_APPROVE",
          str((xd.get("status"), xd.get("decidedBy"), xd.get("outcome"))))
    check("the rationale is the quorum-meeting vote's, from the engine round — not the caller's text",
          xd.get("rationale") == "bot: within appetite (the quorum-meeting vote)", repr(xd.get("rationale")))
    check("the free-text conditions are the round's, not the caller's",
          xd.get("conditions") == ["Escrow of the promoter infusion"], str(xd.get("conditions")))
    check("the converged decision records its deciding round",
          xd.get("decidingEntryStamp") == xg.get("entryStamp") and xg.get("entryStamp") is not None,
          str((xd.get("decidingEntryStamp"), xg.get("entryStamp"))))
    check("the caller's structured condition of sanction was NOT materialised into the CP register",
          "COS-CALLER-ONLY" not in sanction_codes(xref), str(sanction_codes(xref)))
    xtrail = trail(xref)
    xmet = [e for e in xtrail if e.get("eventType") == "COMMITTEE_QUORUM_MET"]
    xdet = (xmet[0].get("detail") or {}) if xmet else {}
    check("the finalisation is stamped a SYSTEM convergence (actor 'engine'), the caller named only as"
          " the requester and their request marked not applied",
          len(xmet) == 1 and xmet[0].get("actorType") == "SYSTEM" and xmet[0].get("actor") == "engine"
          and xdet.get("convergence") is True and xdet.get("requestedBy") == "credit.committee"
          and xdet.get("callerRequestApplied") is False and xdet.get("requestedOutcome") == "CONDITIONAL_APPROVE",
          str([(e.get("actor"), e.get("actorType"), e.get("detail")) for e in xmet]))
    check("no finalisation or vote act is attributed to the caller as a HUMAN on this deal",
          not [e for e in xtrail if e.get("actor") == "credit.committee"
               and e.get("eventType") in ("COMMITTEE_QUORUM_MET", "DECISION_RECORDED", "COMMITTEE_VOTE_CAST")],
          str([(e.get("eventType"), e.get("actor")) for e in xtrail]))
    xround_ids = sorted(a.get("id") for a in (xg.get("recordedApprovals") or []))
    check("the convergence names the round approvals with no local record (both were cast at the engine,"
          " so any structured conditions they carried were never recorded)",
          len(xround_ids) == 2 and sorted(xdet.get("approvalsWithoutLocalRecord") or []) == xround_ids,
          str((xdet.get("approvalsWithoutLocalRecord"), xround_ids)))

    # The reverse mismatch, the one that loses a condition: the round closed UNCONDITIONALLY, and a
    # CONDITIONAL_APPROVE (with the caller's condition) used to come back DECIDED APPROVE, the condition gone.
    yref, yfac = rated_deal("CMTY", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{yref}/route", actor="credit.ops"), "route yref")
    must(*engine_vote_full(yref, "cro", "APPROVE", "cro: approve", []), "cro votes APPROVE at the engine")
    yg = must(*engine_vote_full(yref, "credit.officer.bot", "APPROVE", "bot: approve (quorum-meeting)", []),
              "credit.officer.bot votes APPROVE at the engine")
    check("non-vacuity: yref's engine round is at quorum, every vote APPROVE, the decision PENDING",
          yg["satisfied"] is True and yg["approvals"] == 2
          and all(a.get("outcome") == "APPROVE" for a in yg.get("recordedApprovals") or [])
          and decision_of(yref)["status"] == "PENDING_APPROVAL",
          str((yg.get("satisfied"), [a.get("outcome") for a in yg.get("recordedApprovals") or []])))
    st, r = call("POST", f"/decision/api/decisions/{yref}/decide",
                 {"outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "approve, subject to",
                  "conditions": ["A condition the closed round never carried"]}, actor="credit.committee")
    check("a CONDITIONAL_APPROVE on a round that closed APPROVE is REFUSED -> 409 CONVERGENCE_OUTCOME_MISMATCH"
          " naming APPROVE (the caller's condition is not silently dropped under an unconditional sanction)",
          st == 409 and "CONVERGENCE_OUTCOME_MISMATCH" in str(r) and "as APPROVE" in str(r), f"{st} {r}")
    yd0 = decision_of(yref)
    check("...and nothing was recorded: still PENDING_APPROVAL, no outcome",
          yd0["status"] == "PENDING_APPROVAL" and yd0.get("outcome") is None, str((yd0.get("status"), yd0.get("outcome"))))
    st, yd = call("POST", f"/decision/api/decisions/{yref}/decide",
                  {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "finalise"}, actor="credit.committee")
    check("BOTH DIRECTIONS: an APPROVE (the round's own outcome) finalises it — DECIDED APPROVE by COMMITTEE",
          st == 200 and yd["status"] == "DECIDED" and yd["outcome"] == "APPROVE" and yd["decidedBy"] == "COMMITTEE"
          and yd.get("conditions") == [], f"{st} {yd}")

    # A quorum met on a WITHDRAWN deal sanctions nothing.
    wref, _ = rated_deal("CMTW", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{wref}/route", actor="credit.ops"), "route wref")
    must(*engine_vote(wref, "cro"), "cro votes at the engine on wref")
    must(*engine_vote(wref, "credit.officer.bot"), "credit.officer.bot votes at the engine on wref")
    must(*call("POST", f"/workflow/api/workflow/instances/{wref}/withdraw",
               {"note": "deal pulled after the committee met"}, actor="rm.user"),
         "withdraw wref as its owning RM (owner decision 2026-12-03)")
    wg = must(*gate_of(wref), "wref gate after the withdrawal")
    check("non-vacuity: the engine still reports wref's round SATISFIED, on a WITHDRAWN lifecycle",
          wg["satisfied"] is True and wg["instanceStatus"] == "WITHDRAWN",
          str((wg.get("satisfied"), wg.get("instanceStatus"))))
    st, r = call("POST", f"/decision/api/decisions/{wref}/decide", body, actor="credit.committee")
    check("a quorum met on a WITHDRAWN deal does not finalise the credit decision -> 409 naming WITHDRAWN",
          st == 409 and "WITHDRAWN" in str(r), f"{st} {r}")
    wd = decision_of(wref)
    check("...and the decision stays PENDING_APPROVAL with no outcome",
          wd["status"] == "PENDING_APPROVAL" and wd.get("outcome") is None, str((wd.get("status"), wd.get("outcome"))))

    # ============================================================ 3f. every approving member's conditions
    print("\n== 3f. Every approving member's structured conditions of sanction are applied ==")
    # They were materialised from the CLOSING voter's request alone, so an earlier member's
    # CONDITIONAL_APPROVE could finalise with its conditions in no register at all.
    kref, kfac = rated_deal("CMTK", committee_amount)
    must(*call("POST", f"/decision/api/decisions/{kref}/route", actor="credit.ops"), "route kref")

    def cos(code, title):
        return [{"facilityRef": kfac, "code": code, "title": title, "mandatory": True}]

    must(*call("POST", f"/decision/api/decisions/{kref}/decide",
               {"outcome": "DECLINE", "role": "CREDIT_COMMITTEE", "rationale": "dissent on leverage",
                "conditionsPrecedent": cos("COS-CMTE-DISSENT", "A dissenter's condition")},
               actor="credit.committee"), "kref dissent")
    k1 = must(*call("POST", f"/decision/api/decisions/{kref}/decide",
                    {"outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_COMMITTEE",
                     "rationale": "approve on the first member's condition",
                     "conditionsPrecedent": cos("COS-CMTE-FIRST", "First approving member's condition")},
                    actor="cro"), "kref vote 1 (conditional)")
    check("non-vacuity: after a dissent and one conditional approval the decision is still PENDING",
          k1["status"] == "PENDING_APPROVAL", str(k1.get("status")))
    k2 = must(*call("POST", f"/decision/api/decisions/{kref}/decide",
                    {"outcome": "APPROVE", "role": "CREDIT_COMMITTEE", "rationale": "closing vote",
                     "conditionsPrecedent": cos("COS-CMTE-CLOSER", "Closing member's condition")},
                    actor="credit.officer.bot"), "kref vote 2 (closing)")
    st, kv = votes_of(kref)
    check("non-vacuity: the committee DECIDED CONDITIONAL_APPROVE on a round of three, one a dissent",
          k2["status"] == "DECIDED" and k2["outcome"] == "CONDITIONAL_APPROVE" and len(kv) == 3
          and [v.get("voter") for v in kv if v.get("dissent") is True] == ["credit.committee"],
          str((k2.get("status"), k2.get("outcome"), [(v.get("voter"), v.get("dissent")) for v in kv])))
    kcodes = sanction_codes(kref)
    check("an EARLIER approving member's structured condition is materialised, not only the closer's",
          "COS-CMTE-FIRST" in kcodes, str(kcodes))
    check("BOTH DIRECTIONS: the closing member's condition is still materialised, and a dissent's sanctions"
          " nothing — the register holds exactly the approving votes' conditions",
          kcodes == ["COS-CMTE-CLOSER", "COS-CMTE-FIRST"], str(kcodes))

    # ============================================================ 3g. a pre-engine round is never restarted
    print("\n== 3g. A committee round recorded before the engine is never silently restarted at zero ==")
    # THIS STATE CANNOT BE PRODUCED THROUGH TODAY'S API (route is fail-loud and always arms a gate for
    # a committee tier), so it is PLANTED in the live decision.db: the two deals routed above under the
    # seeded single-approver pack (no gate armed) are flipped to a quorum-2 committee, and one of them
    # is given a local vote with no engine id — byte-for-byte the shape of a pre-engine round in flight.
    # If the live database is not reachable from this harness the section is SKIPPED and says so; it
    # is then NOT asserted on this run.
    if not os.path.exists(DECISION_DB):
        print(f"  SKIP  3g needs the live decision.db at {DECISION_DB} to plant the pre-engine state;"
              " the pre-engine path is NOT asserted on this run")
    else:
        lid, zid = LEGACY_ROUTED["id"], LEGACY_ZERO_ROUTED["id"]
        legacy_rationale = "Pre-engine local vote: approve"
        conn = sqlite3.connect(DECISION_DB, timeout=30)
        try:
            # A pre-engine committee row was routed to CREDIT_COMMITTEE before V99.1 existed, so its
            # routing-evidence columns are NULL — exactly what an upgraded deployment holds. Those
            # columns are cleared (when present) so the planted row IS that legacy shape.
            cols = {r[1] for r in conn.execute("PRAGMA table_info(credit_decisions)")}
            legacy_null = [c for c in ("routed_exposure", "routing_basis", "doa_pack_code", "doa_pack_version",
                                       "rule_applied", "decision_mode") if c in cols]
            set_null = "".join(f", {c} = NULL" for c in legacy_null)
            planted = 0
            for did, dref in ((lid, LEGACY_REF), (zid, LEGACY_ZERO_REF)):
                planted += conn.execute(
                    "UPDATE credit_decisions SET committee_mode = 1, quorum_required = 2,"
                    " required_authority = 'CREDIT_COMMITTEE'" + set_null +
                    " WHERE id = ? AND application_reference = ? AND status = 'PENDING_APPROVAL'"
                    " AND approval_gate_stage_key IS NULL AND committee_mode = 0", (did, dref)).rowcount
            if planted == 2:
                conn.execute(
                    "INSERT INTO committee_votes (application_reference, decision_id, voter, voter_role,"
                    " vote_outcome, rationale, conditions, dissent, engine_approval_id, cast_at)"
                    " VALUES (?, ?, 'cro', 'CRO', 'APPROVE', ?, '[]', 0, NULL, ?)",
                    (LEGACY_REF, lid, legacy_rationale, int(time.time() * 1000)))
                conn.commit()
            else:
                conn.rollback()
        finally:
            conn.close()
        check("non-vacuity: both fixture rows were routed single-approver (no gate) and planted as quorum-2"
              " committees", planted == 2 and LEGACY_ROUTED.get("committeeMode") is False
              and LEGACY_ROUTED.get("approvalGateStageKey") is None
              and LEGACY_ZERO_ROUTED.get("approvalGateStageKey") is None,
              f"planted={planted} routed={LEGACY_ROUTED.get('committeeMode')}")
        ld = decision_of(LEGACY_REF)
        check("the planted legacy row reads NULL routing evidence (routed before V99.1) and still serves",
              all(ld.get(k) is None for k in ("routedExposure", "routingBasis", "doaPackCode", "doaPackVersion",
                                              "ruleApplied", "decisionMode")),
              str({k: ld.get(k) for k in ("routedExposure", "routingBasis", "doaPackCode", "decisionMode")}))
        st, lv = votes_of(LEGACY_REF)
        lg = must(*gate_of(LEGACY_REF), "engine gate of the pre-engine fixture")
        check("non-vacuity: the service reads it as a pre-engine committee in flight — committee, quorum 2,"
              " no gate stage, one LOCAL_PRE_ENGINE vote by cro, and no gate armed in the engine",
              ld["id"] == lid and ld["committeeMode"] is True and ld["quorumRequired"] == 2
              and ld.get("approvalGateStageKey") is None and ld["status"] == "PENDING_APPROVAL"
              and len(lv) == 1 and lv[0].get("voter") == "cro" and lv[0].get("source") == "LOCAL_PRE_ENGINE"
              and lg["armed"] is False,
              str((ld.get("committeeMode"), ld.get("approvalGateStageKey"),
                   [(v.get("voter"), v.get("source")) for v in lv], lg.get("armed"))))

        st, r = call("POST", f"/decision/api/decisions/{LEGACY_REF}/decide", body, actor="credit.officer.bot")
        check("a new member's vote on a pre-engine round that HOLDS votes is refused -> 409 (no fresh gate"
              " at zero)", st == 409 and "before the committee moved into the workflow engine" in str(r),
              f"{st} {r}")
        st, r = call("POST", f"/decision/api/decisions/{LEGACY_REF}/decide", body, actor="cro")
        check("the member who already voted on the local ledger cannot vote again through an engine gate -> 409",
              st == 409 and "before the committee moved into the workflow engine" in str(r), f"{st} {r}")
        st, lv2 = votes_of(LEGACY_REF)
        check("the recorded vote is still the sanction record, unchanged (never silently discarded)",
              st == 200 and [(v.get("id"), v.get("voter"), v.get("source"), v.get("rationale")) for v in lv2]
              == [(v.get("id"), v.get("voter"), v.get("source"), v.get("rationale")) for v in lv]
              and lv2[0].get("rationale") == legacy_rationale,
              str([(v.get("voter"), v.get("source")) for v in lv2]))
        lg2 = must(*gate_of(LEGACY_REF), "engine gate after the refused votes")
        ld2 = decision_of(LEGACY_REF)
        check("...and neither attempt armed an engine gate or attached one to the decision",
              lg2["armed"] is False and len(lg2.get("recordedApprovals") or []) == 0
              and ld2.get("approvalGateStageKey") is None,
              str((lg2.get("armed"), ld2.get("approvalGateStageKey"))))

        # BOTH DIRECTIONS (1): the governed way forward is a re-route, which convenes in the engine. The
        # fixture was routed in the CREDIT_OFFICER band, so its DEAL TOTAL has to reach the CREDIT_COMMITTEE
        # band for the re-route to land on the committee tier the planted row claims. Adding that second
        # main-line facility through the API is now REFUSED: the deal is ROUTED (its decision is
        # PENDING_APPROVAL), so its structure is LOCKED — the tier the matrix chose binds the structure
        # (asserted here: the 409 naming the decision, and the envelope unchanged). A routed structure
        # changes only through a send-back and a re-route, and this pre-engine round refuses every decide,
        # REFER included (asserted above). So the facility is PLANTED in origination.db exactly as the round
        # itself was planted in decision.db — a state today's API refuses to produce — and the re-route
        # then reaches the committee tier through the deal-total routing.
        top_up = committee_amount - officer_amount
        st, lenv0 = call("GET", f"/origination/api/applications/{LEGACY_REF}/envelope")
        lenv0 = must(st, lenv0, "envelope of the routed pre-engine fixture")
        st, refused = call("POST", f"/origination/api/applications/{LEGACY_REF}/facilities",
                           {"facilityType": "WORKING_CAPITAL", "amount": top_up, "currency": "INR",
                            "tenorMonths": 12, "purpose": "Second main-line facility"}, actor="rm.user")
        check("STRUCTURE LOCK: a facility added to the ROUTED fixture is refused 409 STRUCTURE_LOCKED, naming "
              "its pending decision",
              st == 409 and "STRUCTURE_LOCKED" in str(refused) and f"credit decision #{lid} " in str(refused),
              f"{st} {refused}")
        st, lenv1 = call("GET", f"/origination/api/applications/{LEGACY_REF}/envelope")
        check("...and the routed fixture's envelope is byte-identical (nothing slipped in under the decision)",
              st == 200 and json.dumps(lenv1, sort_keys=True) == json.dumps(lenv0, sort_keys=True),
              f"{lenv0.get('totalProposedAmount')} -> {(lenv1 or {}).get('totalProposedAmount')}")
        origination_db = os.path.join(os.path.dirname(DECISION_DB), "origination.db")
        # mode=rw: the file must already exist beside decision.db (one HELIX_DATA_DIR) — never create one.
        oconn = sqlite3.connect(f"file:{origination_db}?mode=rw", uri=True, timeout=30)
        try:
            # Copied from the fixture's own primary row (application id, currency, timestamps in the
            # stored format), so the planted line differs from an API-added one only in how it arrived.
            planted_fac = oconn.execute(
                "INSERT INTO proposed_facilities (amount, application_id, created_at, currency, facility_type,"
                " ordinal, is_primary, purpose, reference, tenor_months, updated_at)"
                " SELECT ?, p.application_id, p.created_at, p.currency, 'WORKING_CAPITAL',"
                " (SELECT COUNT(*) FROM proposed_facilities q WHERE q.application_id = p.application_id), 0,"
                " 'Second main-line facility (planted: the API refuses it on a routed deal)', ?, 12, p.updated_at"
                " FROM proposed_facilities p JOIN loan_applications a ON a.id = p.application_id"
                " WHERE a.reference = ? ORDER BY p.ordinal LIMIT 1",
                (top_up, f"FAC-P{lid % 1000000:06d}", LEGACY_REF)).rowcount
            oconn.commit()
        finally:
            oconn.close()
        st, lenv2 = call("GET", f"/origination/api/applications/{LEGACY_REF}/envelope")
        check("non-vacuity: the planted second main-line facility is in the envelope (deal total = committee band)",
              planted_fac == 1 and st == 200 and len((lenv2 or {}).get("facilities") or []) == 2
              and abs((lenv2 or {}).get("totalProposedAmount", 0) - committee_amount) < 1,
              f"planted={planted_fac} total={(lenv2 or {}).get('totalProposedAmount')}")
        lr = must(*call("POST", f"/decision/api/decisions/{LEGACY_REF}/route", actor="credit.ops"),
                  "re-route the pre-engine fixture")
        check("re-routing convenes the committee in the engine: a NEW decision on the APPROVAL gate",
              lr["id"] != lid and lr["committeeMode"] is True and lr.get("approvalGateStageKey") == "APPROVAL",
              str((lr.get("id"), lr.get("approvalGateStageKey"))))
        check("...routed on its deal total (two main-line facilities) to CREDIT_COMMITTEE",
              lr.get("routedExposure") == committee_amount
              and (lr.get("routingBasis") or {}).get("basis") == BASIS_SUM
              and lr.get("requiredAuthority") == "CREDIT_COMMITTEE",
              str((lr.get("routedExposure"), (lr.get("routingBasis") or {}).get("basis"), lr.get("requiredAuthority"))))
        lnv = must(*call("POST", f"/decision/api/decisions/{LEGACY_REF}/decide", body, actor="cro"),
                   "cro votes on the re-routed decision")
        st, lv3 = votes_of(LEGACY_REF)
        check("cro's vote lands on the NEW decision's engine round (1 of 2, PENDING)",
              lnv["status"] == "PENDING_APPROVAL" and len(lv3) == 1 and lv3[0].get("voter") == "cro"
              and lv3[0].get("source") == "ENGINE", str([(v.get("voter"), v.get("source")) for v in lv3]))
        ro = sqlite3.connect(f"file:{DECISION_DB}?mode=ro", uri=True, timeout=30)
        try:
            kept = ro.execute("SELECT count(*) FROM committee_votes WHERE decision_id = ?"
                              " AND engine_approval_id IS NULL", (lid,)).fetchone()[0]
        finally:
            ro.close()
        check("the superseded pre-engine decision's local vote is still on file", kept == 1, str(kept))

        # BOTH DIRECTIONS (2): a pre-engine committee with NO recorded vote is armed on its first vote.
        zv = must(*call("POST", f"/decision/api/decisions/{LEGACY_ZERO_REF}/decide", body, actor="cro"),
                  "first vote on the zero-vote pre-engine fixture")
        zg = must(*gate_of(LEGACY_ZERO_REF), "engine gate of the zero-vote fixture")
        check("a pre-engine committee with NO recorded vote is armed in the engine on its first vote, on the"
              " decision's own terms, with that vote in it",
              zv["status"] == "PENDING_APPROVAL" and zv.get("approvalGateStageKey") == "APPROVAL"
              and zg["armed"] is True and zg["quorum"] == 2 and zg["excludedActor"] == "credit.ops"
              and [a.get("approver") for a in (zg.get("recordedApprovals") or [])] == ["cro"],
              str((zv.get("approvalGateStageKey"), {k: zg.get(k) for k in ("armed", "quorum", "excludedActor")})))

    # ============================================================ 3h. legacy single-signatory committee rows
    print("\n== 3h. A committee-class decision routed as a single signatory (pre-invariant) cannot be decided by one ==")
    # The invariant must hold when a decision is DECIDED, not only when it is routed: a PENDING_APPROVAL row
    # routed to BOARD_COMMITTEE before the invariant carries committee_mode = 0 and decision_mode NULL, and
    # decide() branched on that stored flag alone. Planted in the live decision.db (today's routing cannot
    # produce it); SKIPPED, and said so, when the database is not reachable from this harness.
    if not os.path.exists(DECISION_DB):
        print(f"  SKIP  3h needs the live decision.db at {DECISION_DB}; the legacy single-signatory path is NOT"
              " asserted on this run")
    else:
        sid = LEGACY_SINGLE_ROUTED["id"]
        conn = sqlite3.connect(DECISION_DB, timeout=30)
        try:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(credit_decisions)")}
            legacy_null = [c for c in ("routed_exposure", "routing_basis", "doa_pack_code", "doa_pack_version",
                                       "rule_applied", "decision_mode") if c in cols]
            set_null = "".join(f", {c} = NULL" for c in legacy_null)
            planted_single = conn.execute(
                "UPDATE credit_decisions SET required_authority = 'BOARD_COMMITTEE', committee_mode = 0,"
                " quorum_required = 1" + set_null +
                " WHERE id = ? AND application_reference = ? AND status = 'PENDING_APPROVAL'"
                " AND approval_gate_stage_key IS NULL AND committee_mode = 0", (sid, LEGACY_SINGLE_REF)).rowcount
            conn.commit()
        finally:
            conn.close()
        sd = decision_of(LEGACY_SINGLE_REF)
        held = actor_roles()
        check("non-vacuity: the planted row is BOARD_COMMITTEE, committeeMode false, decisionMode null, PENDING —"
              " and cro HOLDS BOARD_COMMITTEE, so a refusal is not an authority refusal",
              planted_single == 1 and sd["id"] == sid and sd["requiredAuthority"] == "BOARD_COMMITTEE"
              and sd["committeeMode"] is False and sd.get("decisionMode") is None
              and sd["status"] == "PENDING_APPROVAL" and "BOARD_COMMITTEE" in (held.get("cro") or []),
              str((planted_single, sd.get("requiredAuthority"), sd.get("committeeMode"), sd.get("decisionMode"))))
        st, r = call("POST", f"/decision/api/decisions/{LEGACY_SINGLE_REF}/decide",
                     {"outcome": "APPROVE", "role": "BOARD_COMMITTEE", "rationale": "one signature"}, actor="cro")
        check("one BOARD_COMMITTEE-rank member's /decide on it is 409 LEGACY_SINGLE_SIGNATORY_COMMITTEE",
              st == 409 and "LEGACY_SINGLE_SIGNATORY_COMMITTEE" in str(r), f"{st} {r}")
        sd2 = decision_of(LEGACY_SINGLE_REF)
        check("...and NO single-signatory decision was recorded: still PENDING_APPROVAL, no decidedBy, no outcome",
              sd2["status"] == "PENDING_APPROVAL" and sd2.get("decidedBy") is None and sd2.get("outcome") is None,
              str((sd2.get("status"), sd2.get("decidedBy"), sd2.get("outcome"))))

    # ============================================================ 1. conditions -> CP register
    print("\n== 1. CONDITIONAL_APPROVE conditions -> CP register ==")
    # 35M + 15M: the DoA now evaluates the DEAL TOTAL (two main-line facilities), so the primary is sized
    # to keep that total at 50M — the same RM_HEAD/CREDIT_OFFICER band the old 40M primary routed in.
    ref, fac1 = rated_deal("COND", 35_000_000)
    # add a second facility so the fan-out (blank facilityRef) is observable
    st, fac2obj = call("POST", f"/origination/api/applications/{ref}/facilities",
                       {"facilityType": "WORKING_CAPITAL", "amount": 15_000_000, "currency": "INR",
                        "tenorMonths": 12, "purpose": "WC"}, actor="rm.user")
    fac2 = must(st, fac2obj, "second facility")["reference"]
    st, cond_routed = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
    cond_routed = must(st, cond_routed, "route the conditions deal")
    check("the two-facility conditions deal is routed on its deal total (35M + 15M), a single-signatory tier",
          cond_routed.get("routedExposure") == 50_000_000
          and (cond_routed.get("routingBasis") or {}).get("basis") == BASIS_SUM
          and cond_routed.get("committeeMode") is False,
          str((cond_routed.get("routedExposure"), cond_routed.get("requiredAuthority"))))

    st, neg = call("POST", f"/decision/api/decisions/{ref}/decide",
                   {"outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_OFFICER",
                    "rationale": "conditions to follow"}, actor="credit.officer")
    check("CONDITIONAL_APPROVE with neither free-text nor structured conditions -> 400", st == 400, f"{st} {neg}")

    st, decided = call("POST", f"/decision/api/decisions/{ref}/decide", {
        "outcome": "CONDITIONAL_APPROVE", "role": "CREDIT_OFFICER",
        "rationale": "Sanctioned subject to conditions",
        "conditionsPrecedent": [
            {"code": "COS-CHARGE", "title": "Perfect first charge over new plant & machinery", "mandatory": True},
            {"facilityRef": fac1, "code": "COS-EQUITY", "title": "Promoter equity infusion evidenced",
             "mandatory": True}]}, actor="credit.officer")
    decided = must(st, decided, "decide conditional")
    check("deal DECIDED (single-approver, non-committee tier)",
          decided["status"] == "DECIDED" and decided["outcome"] == "CONDITIONAL_APPROVE"
          and decided.get("committeeMode") is False, str(decided.get("status")))

    # NEGATIVE CONTROL for the gate itself: a single-approver tier opens NO gate, so the armed /
    # approvalGateStageKey signals above are real distinctions rather than values that are always
    # set. The lifecycle instance exists (origination materialised it), so an un-armed gate here is
    # a genuine "no committee", not a missing workflow.
    check("a single-approver decision names no gate stage",
          decided.get("approvalGateStageKey") is None, str(decided.get("approvalGateStageKey")))
    st, ng = gate_of(ref)
    ng = must(st, ng, "gate view for the single-approver deal")
    check("its APPROVAL stage carries NO gate (armed=false, quorum 0) and nothing was recorded",
          ng["armed"] is False and ng["quorum"] == 0 and len(ng["recordedApprovals"]) == 0,
          str({k: ng.get(k) for k in ("armed", "quorum", "recordedApprovals")}))
    st, nv = call("GET", f"/decision/api/decisions/{ref}/votes")
    nv = must(st, nv, "votes on the single-approver deal")
    check("a single-approver decision has no votes at all", nv == [], str(nv))

    st, reg = call("GET", f"/decision/api/cps/{ref}")
    reg = must(st, reg, "cp register")
    sanction = [c for c in reg if c.get("source") == "SANCTION"]
    codes = sorted({c["code"] for c in sanction})
    check("conditions materialised into the CP register as source=SANCTION",
          codes == ["COS-CHARGE", "COS-EQUITY"], str(codes))
    charge = [c for c in sanction if c["code"] == "COS-CHARGE"]
    charge_facs = sorted(c["facilityRef"] for c in charge)
    check("blank-facilityRef condition fanned out to BOTH facilities",
          charge_facs == sorted([fac1, fac2]), str(charge_facs))
    equity = [c for c in sanction if c["code"] == "COS-EQUITY"]
    check("pinned condition attached only to its facility", len(equity) == 1 and equity[0]["facilityRef"] == fac1,
          str([c["facilityRef"] for c in equity]))
    check("materialised CPs are mandatory + OPEN", all(c["mandatory"] and c["status"] == "OPEN" for c in sanction))

    st, gate = call("GET", f"/decision/api/cps/gate/{ref}/{fac1}")
    gate = must(st, gate, "gate fac1")
    blocker_codes = {b["code"] for b in gate.get("blockers", [])}
    check("the pre-disbursement gate now blocks on the sanction conditions",
          gate["canDrawdown"] is False and "COS-CHARGE" in blocker_codes and "COS-EQUITY" in blocker_codes,
          f"canDraw={gate.get('canDrawdown')} blockers={blocker_codes}")

    # clear the sanction CPs on fac1 -> gate opens (proves they're normal, clearable CPs)
    for c in [c for c in sanction if c["facilityRef"] == fac1]:
        call("POST", f"/decision/api/cps/{c['id']}/clear",
             {"evidenceRef": "DMS-DEC", "note": "evidence on file"}, actor="credit.ops")
    st, gate2 = call("GET", f"/decision/api/cps/gate/{ref}/{fac1}")
    gate2 = must(st, gate2, "gate fac1 after clear")
    check("clearing the sanction CPs opens the gate", gate2["canDrawdown"] is True, str(gate2.get("canDrawdown")))

    # ============================================================ 2. sanction letter
    print("\n== 2. Sanction letter on the approved deal ==")
    st, risk_before = call("GET", f"/risk/api/risk/{ref}")
    grade_before = must(st, risk_before, "risk before")["rating"]["finalGrade"]

    st, letter = call("POST", f"/decision/api/decisions/{ref}/sanction-letter", actor="cad.officer")
    letter = must(st, letter, "sanction letter")
    check("sanction letter generated DRAFT + advisory",
          letter["status"] == "DRAFT" and letter["advisory"] is True
          and letter["templateKey"] == "SANCTION_LETTER", str(letter.get("status")))
    check("letter carries the sanction clauses (facilities + conditions)",
          "approved_facilities" in letter["clauseOrder"] and "conditions_precedent" in letter["clauseOrder"],
          str(letter.get("clauseOrder")))
    html = letter.get("html", "")
    check("letter body quotes borrower, a facility, and a condition of sanction",
          "Decisioning COND Ltd" in html and fac1 in html and "COS-CHARGE" in html,
          f"borrower={'Decisioning COND Ltd' in html} fac={fac1 in html} cond={'COS-CHARGE' in html}")

    # ---- ATTRIBUTION: the PERSISTED BODY may not claim a model either ----
    # The audit checks below prove the EVENT is honest; this proves the artefact is. DocGenService
    # .renderHtml used to append "AI-drafted document" into the stored html on every generation, in
    # a service whose generate path calls no model under any configuration — the same false claim as
    # an audit.ai stamp, in the place the borrower reads. The footer now follows the document's own
    # clause rows (a clause is marked llmDrafted only when an addClause polish really ran), so on
    # this template-only letter it must state the deterministic branch. The non-binding /
    # human-confirm half is true either way and must survive.
    check("the sanction letter's footer states it was template-assembled with NO model call",
          "no model was called" in html and "non-binding until human-confirmed" in html, html[-260:])
    check("the persisted body makes no AI-authorship claim on a no-model generation",
          "AI-drafted document" not in html and "AI-polished" not in html, html[-260:])
    # (The print / PDF wrapper around this same body — its governance chips and flow line — is
    # asserted by e2e_docpdf, the suite that owns the print endpoints.)

    st, risk_after = call("GET", f"/risk/api/risk/{ref}")
    grade_after = must(st, risk_after, "risk after")["rating"]["finalGrade"]
    check("advisory invariant: authoritative grade unchanged by letter generation",
          grade_after == grade_before, f"{grade_before} -> {grade_after}")
    st, dec_after = call("GET", f"/decision/api/decisions/{ref}")
    check("advisory invariant: decision outcome unchanged by letter generation",
          dec_after["outcome"] == "CONDITIONAL_APPROVE", str(dec_after.get("outcome")))

    # ---- ATTRIBUTION: document generation calls no model, so it may not claim one ----
    # DocGenService.generateInternal renders DOC_TEMPLATE_MASTER clause bodies with deterministic
    # variable substitution. There is no LlmClient call on that path under ANY configuration (the
    # service's only model call is the clause polish in addClause), yet the event was stamped
    # audit.ai — manufacturing evidence of a model decision that cannot happen here. These checks
    # fail the moment audit.ai is restored on this path.
    st, gen_aud = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    gen_aud = must(st, gen_aud, "audit trail for the sanction-letter deal")
    gen_ev = [e for e in gen_aud if e.get("eventType") == "DOCUMENT_GENERATED"]
    check("the document generation is on the deal's trail at all", len(gen_ev) >= 1,
          str([e.get("eventType") for e in gen_aud]))
    check("DOCUMENT_GENERATED is stamped SYSTEM/'engine' — generation never calls a model",
          all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in gen_ev),
          str([(e.get("actor"), e.get("actorType")) for e in gen_ev]))
    check("DOCUMENT_GENERATED still names its governed capability and records modelCall false",
          all((e.get("detail") or {}).get("capability") == "doc-generator"
              and (e.get("detail") or {}).get("modelCall") is False for e in gen_ev),
          str([(e.get("detail") or {}).get("capability") for e in gen_ev]))
    # Anti-vacuity: the same trail must still DISCRIMINATE — the named-human confirm/decision acts
    # on this deal are HUMAN, so "no AI" above is not passing because actorType is blank or absent.
    check("the same trail carries named-HUMAN acts, so the SYSTEM stamp is a real distinction",
          any(e.get("actorType") == "HUMAN" and bool(e.get("actor")) for e in gen_aud)
          and all(e.get("actorType") in ("HUMAN", "AI", "SYSTEM", "EXTERNAL") for e in gen_aud),
          str(sorted({str(e.get("actorType")) for e in gen_aud})))

    st, self_conf = call("POST", f"/decision/api/docs/{letter['id']}/confirm", actor="cad.officer")
    check("generator cannot confirm own sanction letter (maker != checker) -> 403", st == 403, f"{st}")
    st, conf = call("POST", f"/decision/api/docs/{letter['id']}/confirm", actor="credit.officer")
    conf = must(st, conf, "confirm letter")
    check("a different named human confirms the letter -> CONFIRMED",
          conf["status"] == "CONFIRMED" and conf["confirmedBy"] == "credit.officer", str(conf.get("status")))

    # ---- ATTRIBUTION: the committee note is assembled by a service with no model client ----
    # DecisionService.committeeNote formats the note from the CreditDecision row; the service
    # injects no LLM client at all, so no configuration can make it model-written, yet the header
    # declared itself "AI-generated" to the credit committee — and contradicted the note's own
    # closing line in the same breath. There is no llmDrafted flag to follow on this path because
    # nothing could set one, so the claim is gone rather than conditional.
    st, note = call("GET", f"/decision/api/decisions/{ref}/committee-note", actor="credit.ops")
    note = must(st, note, "committee note")
    draft = note.get("draft", "")
    header = draft.splitlines()[0] if draft else ""
    check("committee note is served for the decided deal and quotes its figures",
          len(draft) > 0 and ref in draft and "Decisioning COND Ltd" in draft, draft[:120])
    check("committee-note header claims no AI authorship (the service cannot call a model)",
          "AI-generated" not in draft and "AI-drafted" not in draft and "AI-assisted" not in draft, header)
    check("committee-note header states it is SYSTEM-assembled with no model call",
          "SYSTEM-ASSEMBLED, no model call" in header, header)
    check("the note still declares itself a DRAFT needing human edit and sign-off",
          "DRAFT" in header and "requires human edit and sign-off" in header, header)

    # negative: sanction letter only for a DECIDED approval
    uref, _ = rated_deal("UND", 40_000_000)
    call("POST", f"/decision/api/decisions/{uref}/route", actor="credit.ops")
    st, no = call("POST", f"/decision/api/decisions/{uref}/sanction-letter", actor="cad.officer")
    check("sanction letter refused on an un-decided deal -> 409", st == 409, f"{st}")

    # The credit decision's two acts name their person: they used to default an unnamed request to
    # 'credit.ops' / 'credit.officer', so it routed or decided under a seeded person's name.
    n_hist = len((call("GET", f"/decision/api/decisions/{uref}/history")[1]) or [])
    st, r = call("POST", f"/decision/api/decisions/{uref}/route", actor="")
    check("a route with no X-Actor is 400 (no default 'credit.ops'), nothing routed",
          st == 400 and "X-Actor" in str(r)
          and len((call("GET", f"/decision/api/decisions/{uref}/history")[1]) or []) == n_hist, f"{st} {r}")
    st, r = call("POST", f"/decision/api/decisions/{uref}/decide",
                 {"outcome": "APPROVE", "role": "CREDIT_OFFICER", "rationale": "no actor"}, actor="")
    check("a decide with no X-Actor is 400 (no default 'credit.officer'), nothing decided",
          st == 400 and "X-Actor" in str(r), f"{st} {r}")

finally:
    restore_original_pack()
    st, chk = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX")
    if st == 200:
        restored = (chk["payload"] == governed(original_payload)
                    and routing_keys(chk["payload"]) == routing_keys(original_payload))
        check("DOA_MATRIX restored to the seeded tiers in DoaMatrixValidator's form (credit routing unchanged)",
              restored, str([(lv.get("authority"), lv.get("committee"), lv.get("quorum"))
                             for lv in chk["payload"]["levels"]]))


print(f"\n== decisioning loop closure e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
