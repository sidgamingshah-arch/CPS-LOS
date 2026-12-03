#!/usr/bin/env python3
"""
B4 — exposure-norm escalation (docs/PRODUCT-ROADMAP.md): sector, unsecured, geography and large-exposure checks at
proposal time; a breach forces escalation in the DoA route.

    POST /limits/api/limits/norms/evaluate            limit-service: the rule and the figures (read-only, deterministic)
    POST /decision/api/decisions/{ref}/route          routing evaluates the norms; a breach LIFTS the authority
    GET  /decision/api/decisions/{ref}/exposure-norms read-only preview the routing screen shows before the route
    POST /decision/api/amendments/{ref}/propose       an amount increase is evaluated the same way

Asserted:

  0. THE ENDPOINT AND THE PACK: every B4 threshold reads from the active EXPOSURE_LIMITS pack when it carries the key
     (source PACK) and otherwise from limit-service's built-in default, which equals the shipped seed (source
     BUILT_IN_DEFAULT); every figure is in ONE currency with a basis; the evaluation is deterministic (two calls equal)
     and read-only (no limit node created); a malformed deal is 400, a jurisdiction with no governed pack and an
     unquotable currency are 409.
  A. INSIDE EVERY NORM (the shipped pack): the route resolves exactly what the DoA tier alone resolves — authority,
     rule text, committee mode, quorum — recomputed here from the active DOA_MATRIX; routingBasis carries exactly the
     pre-B4 keys plus `exposureNorms`; nothing was lifted, no EXPOSURE_NORM_ESCALATED on the trail; a re-route is
     byte-identical in every routing field and in the basis minus the norm section.
  B0. A LEGACY-SHAPED revision (the original minus every B4 key, as a pack seeded before B4 is): the thresholds and
     breach authorities answer from limit-service's BUILT_IN_DEFAULT, equal to the shipped seed, and give the same
     figures the seed-shaped pack gives.
  B. A TRANSIENT IN-RBI EXPOSURE_LIMITS revision (dual-signed; the original payload restored as a new version in
     `finally`) puts every limit in reach — capital_base 1bn, portfolio_base 1bn, single-name 10% (100M), group 15%
     (150M), sector 12% (120M), geography 11% (110M), unsecured 8% (80M), explicit breach_escalation:
       B1 THRESHOLD: fresh obligors at L-1 / L / L+1 of the single-name limit — within / within (equal is within) /
          BREACH; only L+1 is lifted to BOARD_COMMITTEE (committee, quorum per the committee rules, the named tier),
          with limit / exposure after / headroom / breached in routingBasis, the rule text note and the trail event;
       B2 GROUP AGGREGATION: a member's built limit tree counts toward another member's group norm (not its single
          name) — the group breach lifts the route;
       B3 SECTOR: another obligor's tree in the sector counts; the sector breach lifts to the authority the pack names;
       B4 GEOGRAPHY: a cross-border country's book counts; the home country is NOT_APPLICABLE;
       B5 UNSECURED: an uncollateralised deal above the unsecured limit breaches (an individual-tier escalation, CRO);
          the same amount fully cash-covered is within;
       B6 PIPELINE: the obligor's other live (pending) decision counts toward its single-name norm;
       B7 AMENDMENT: an amount increase that breaches is lifted and records exposureNorms; a tenor-only amendment is
          not evaluated (exposureNorms null) and routes as before;
       B8 PREVIEW: the read-only preview states the norms the route then records, and writes nothing;
       B9 CASE VIEW: GET /decision/api/case/{ref} quotes routingBasis.exposureNorms verbatim from the decision.
  C. FAIL CLOSED: a PRIVATE decision-service (OS-assigned port, empty data dir) whose limit-service is a released port
     refuses the route of a rated deal with 502 naming limit-service, and records nothing (no decision on either
     decision-service); the preview is the same 502.
  D. The safety contract: every deal's grade / PD / pricing of record is byte-identical across the routes.

Runs against the gateway (:8080, HELIX_GW to override) like the other suites. Section C boots decision-service's
built jar; the direct service URLs default to the stack's (CONFIG_SERVICE_URL, ORIGINATION_SERVICE_URL,
RISK_SERVICE_URL to override).
"""
import copy
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0
SUF = str(int(time.time() * 1000) % 100_000_000)
FORBIDDEN_PORTS = set(range(8080, 8094)) | set(range(8101, 8111))

AUTH_RANK = {"ANALYST": 0, "RM": 0, "RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3,
             "BOARD_COMMITTEE": 4}
LADDER = ["RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE"]
COMMITTEE_CLASS = {"CREDIT_COMMITTEE", "BOARD_COMMITTEE"}
GRADES = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
NORMS = ["SINGLE_NAME", "GROUP", "SECTOR", "GEOGRAPHY", "UNSECURED"]
# The B4 keys and the values RulePackSeeder ships (= limit-service's ExposureNormDefaults).
SEEDED_B4 = {"portfolio_base": 500_000_000_000.0, "unsecured_pct_capital": 0.05}
SEEDED_ESCALATION = {"SINGLE_NAME": "BOARD_COMMITTEE", "GROUP": "BOARD_COMMITTEE", "SECTOR": "CREDIT_COMMITTEE",
                     "GEOGRAPHY": "CREDIT_COMMITTEE", "UNSECURED": "CREDIT_COMMITTEE"}
# Every key routing's basis carried before B4 (fxSnapshot only on a cross-currency route).
PRE_B4_BASIS = {"currency", "matrixCurrency", "matrixCurrencySource", "dealCurrency", "requestedAmount",
                "facilityCount", "basis", "fxSource", "note", "facilities", "dealExposure", "dealExposureInDealCurrency",
                "obligorAggregate", "routedOn", "routedExposure"}
ROUTING_FIELDS = ("requiredAuthority", "ruleApplied", "committeeMode", "quorumRequired", "decisionMode",
                  "committeeLabel", "committeeComposition", "routedExposure", "finalGrade", "deviations",
                  "doaPackCode", "doaPackVersion", "amount", "currency")


def free_port():
    while True:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        if port not in FORBIDDEN_PORTS:
            return port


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
    except Exception as e:  # unreachable / timeout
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
        print(f"== e2e_exposure_norm_escalation: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def msg(b):
    return str((b or {}).get("message") if isinstance(b, dict) else b)


# ------------------------------------------------------------------ fixtures

def line(v):
    return {"value": v, "sourceDocument": "norms.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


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


def counterparty(tag, sector=None, country="IN", group=None):
    N[0] += 1
    body = {"legalName": f"Norms {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD",
            "registrationNo": f"NRM{tag}{SUF}{N[0]}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
            "sector": sector or f"E2E_NORM_{tag}_{SUF}", "country": country, "listedEntity": True,
            "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False}
    if group:
        body["groupTag"] = group
    st, cp = call("POST", "/counterparty/api/counterparties", body, actor="rm.user")
    return must(st, cp, f"counterparty {tag}")


def application(cp, amount, covered=True):
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
            "requestedAmount": amount, "currency": "INR", "tenorMonths": 48, "purpose": "capex"}
    if covered:  # cash collateral, haircut 0: effective value == amount, so the deal is fully secured
        body.update({"collateralType": "CASH", "collateralValue": amount, "secured": True})
    st, app = call("POST", "/origination/api/applications", body, actor="rm.user")
    return must(st, app, f"application for {cp['reference']}")["reference"]


def rate(ref):
    must(*call("POST", f"/origination/api/applications/{ref}/spread", SPREAD, actor="analyst.user"), f"spread {ref}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"spread confirm {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def rated_deal(tag, amount, covered=True, sector=None, country="IN", group=None, cp=None):
    cp = cp or counterparty(tag, sector, country, group)
    ref = application(cp, amount, covered)
    rate(ref)
    return ref, cp


def booked_tree(tag, amount, sector=None, country="IN", group=None):
    """An existing exposure in limit-service's book: a deal whose limit tree is built (no decision is needed under
    a pack that switches no build guard on — the legacy build path)."""
    cp = counterparty(tag, sector, country, group)
    ref = application(cp, amount, covered=True)
    st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
    must(st, tree, f"limit tree for {tag}")
    return ref, cp


def route(ref, actor="credit.ops"):
    return call("POST", f"/decision/api/decisions/{ref}/route", actor=actor)


def preview(ref, base=None):
    path = f"/decision/api/decisions/{ref}/exposure-norms" if base is None else f"/api/decisions/{ref}/exposure-norms"
    return call("GET", path, actor=None, base=base)


def norm_of(section, name):
    ev = (section or {}).get("evaluation") or {}
    return next((n for n in ev.get("norms") or [] if n.get("norm") == name), {})


def figures_of_record(ref):
    st, s = call("GET", f"/risk/api/risk/{ref}")
    s = s if st == 200 and isinstance(s, dict) else {}
    return canon({"rating": s.get("rating"), "pricing": s.get("pricing")})


def grade_index(g):
    g = str(g or "").upper()
    return GRADES.index(g) if g in GRADES else len(GRADES) - 1


def amount_clause(mx):
    return "amount with no upper limit" if mx >= 1e300 else f"amount <= {mx:.0f}"


def expected_routing(payload, amount, grade, has_deviation):
    """(authority, ruleApplied, committee, quorum, label) DoaRouter.route + enforceCommitteeClass give — the DoA tier
    ALONE, recomputed from the active DOA_MATRIX (the e2e_decisioning recipe)."""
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
    return final, rule


def committee_of(payload, authority):
    """(committee, quorum, label) of a resolved authority under the committee rules."""
    lv = next((x for x in payload.get("levels") or [] if str(x.get("authority")).upper() == authority.upper()), None)
    declared = bool(lv and lv.get("committee") is True)
    dq = int((lv or {}).get("quorum") or 0)
    default_q = int(payload.get("committee_default_quorum") or 2)
    if authority in COMMITTEE_CLASS or declared:
        return True, max(2, dq, default_q), (lv or {}).get("committee_label")
    return False, 1, (lv or {}).get("committee_label")


def audit_events(ref, event_type):
    st, ev = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}", actor=None)
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == event_type]


def higher(a, b):
    return a if AUTH_RANK.get(a, -1) >= AUTH_RANK.get(b, -1) else b


# ============================================================ 0. the endpoint and the pack
print("== 0. The evaluation endpoint and the governed thresholds ==")
st, P0 = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS", actor=None)
P0 = must(st, P0, "the active IN-RBI EXPOSURE_LIMITS pack")
ORIGINAL = copy.deepcopy(P0["payload"])
PACK_CODE = P0["code"]
st, DOA = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX", actor=None)
DOA = must(st, DOA, "the active IN-RBI DOA_MATRIX")
DOA_PAYLOAD = DOA["payload"]

probe_cp = counterparty("PROBE")
probe = {"applicationRef": f"NORM-PROBE-{SUF}", "counterpartyRef": probe_cp["reference"], "jurisdiction": "IN-RBI",
         "facilities": [{"reference": "F1", "facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "USD"}],
         "collaterals": [{"reference": "C1", "collateralType": "CASH", "effectiveValue": 10_000_000,
                          "currency": "INR"}], "pipeline": []}
st, nodes_before = call("GET", f"/limits/api/limits/by-application?applicationRef=NORM-PROBE-{SUF}", actor=None)
st, e1 = call("POST", "/limits/api/limits/norms/evaluate", probe, actor=None)
e1 = must(st, e1, "evaluate the probe deal")
st, e2 = call("POST", "/limits/api/limits/norms/evaluate", probe, actor=None)
check("0: the evaluation is deterministic — two calls on the same facts are byte-identical",
      st == 200 and canon(e1) == canon(e2), f"{st}")
check("0: every norm is reported, in order", [n.get("norm") for n in e1.get("norms") or []] == NORMS,
      [n.get("norm") for n in e1.get("norms") or []])
check("0: ONE currency with a basis — INR (the jurisdiction's), FX_CONVERTED for the USD facility at a cited snapshot",
      e1.get("currency") == "INR" and e1.get("basis") == "FX_CONVERTED"
      and isinstance((e1.get("fx") or {}).get("snapshotVersion"), int)
      and set(((e1.get("fx") or {}).get("legs") or {}).keys()) == {"INR", "USD"}, canon(e1.get("fx")))
usd = ((e1.get("fx") or {}).get("legs") or {}).get("USD", {}).get("rate")
check("0: the USD facility is converted at the cited rate, the INR collateral is not converted",
      usd and abs(e1["deal"]["exposure"] - round(1_000_000 * usd, 2)) < 0.01
      and e1["deal"]["collateralCover"] == 10_000_000, canon(e1.get("deal")))
for key, seeded in SEEDED_B4.items():
    th = (e1.get("thresholds") or {}).get(key) or {}
    if key in ORIGINAL:
        check(f"0: {key} reads from the pack (source PACK, value {ORIGINAL[key]})",
              th.get("source") == "PACK" and th.get("value") == float(ORIGINAL[key]), canon(th))
    else:
        check(f"0: {key} is absent from the pack, so the BUILT_IN_DEFAULT answers — equal to the shipped seed "
              f"({seeded})", th.get("source") == "BUILT_IN_DEFAULT" and th.get("value") == seeded, canon(th))
for n in e1.get("norms") or []:
    want = (ORIGINAL.get("breach_escalation") or {}).get(n["norm"])
    if want:
        check(f"0: {n['norm']}'s breach authority is the pack's ({want})",
              n.get("breachAuthority") == want and n.get("breachAuthoritySource") == "PACK", canon(n))
    else:
        check(f"0: {n['norm']}'s breach authority is the BUILT_IN_DEFAULT, equal to the shipped seed "
              f"({SEEDED_ESCALATION[n['norm']]})", n.get("breachAuthority") == SEEDED_ESCALATION[n["norm"]]
              and n.get("breachAuthoritySource") == "BUILT_IN_DEFAULT", canon(n))
check("0: the probe's home-country obligor is GEOGRAPHY NOT_APPLICABLE (domestic exposure)",
      (next(n for n in e1["norms"] if n["norm"] == "GEOGRAPHY")).get("status") == "NOT_APPLICABLE", canon(e1["norms"]))
check("0: an ungrouped obligor is GROUP NOT_APPLICABLE, never WITHIN",
      (next(n for n in e1["norms"] if n["norm"] == "GROUP")).get("status") == "NOT_APPLICABLE", canon(e1["norms"]))
st, nodes_after = call("GET", f"/limits/api/limits/by-application?applicationRef=NORM-PROBE-{SUF}", actor=None)
check("0: read-only — the evaluation created no limit node", nodes_before == nodes_after == [], f"{nodes_after}")
st, b = call("POST", "/limits/api/limits/norms/evaluate", dict(probe, facilities=[]), actor=None)
check("0: a deal with no facility is 400", st == 400, f"{st} {b}")
st, b = call("POST", "/limits/api/limits/norms/evaluate", dict(probe, jurisdiction=f"ZZ-NONE-{SUF}"), actor=None)
check("0: a jurisdiction with no governed EXPOSURE_LIMITS pack is 409 NO_GOVERNED_EXPOSURE_LIMITS",
      st == 409 and "NO_GOVERNED_EXPOSURE_LIMITS" in msg(b), f"{st} {b}")
st, b = call("POST", "/limits/api/limits/norms/evaluate",
             dict(probe, facilities=[{"reference": "FX", "amount": 1, "currency": "QQQ"}]), actor=None)
check("0: a currency the FX table cannot quote is 409 EXPOSURE_NORM_FX_UNAVAILABLE (no rate is assumed)",
      st == 409 and "EXPOSURE_NORM_FX_UNAVAILABLE" in msg(b), f"{st} {b}")

FIG = {}

# ============================================================ A. inside every norm — byte-identical routing
print("\n== A. A deal inside every norm (the shipped pack) routes exactly as the DoA tier alone resolves ==")
A_REF, A_CP = rated_deal("A0", 60_000_000)
FIG[A_REF] = figures_of_record(A_REF)
st, a_pre = preview(A_REF)
a_pre = must(st, a_pre, "preview the inside-every-norm deal")
check("A: the preview reads the deal inside every norm, nothing lifted",
      ((a_pre.get("exposureNorms") or {}).get("evaluation") or {}).get("withinNorms") is True
      and ((a_pre.get("exposureNorms") or {}).get("escalation") or {}).get("lifted") is False, canon(a_pre)[:600])
st, a1 = route(A_REF)
a1 = must(st, a1, "route the inside-every-norm deal")
exp_auth, exp_rule = expected_routing(DOA_PAYLOAD, a1["routedExposure"], a1["finalGrade"], bool(a1.get("deviations")))
exp_c, exp_q, exp_label = committee_of(DOA_PAYLOAD, exp_auth)
check("A: authority and rule text are the DoA tier's, recomputed from the active DOA_MATRIX (no norm note)",
      a1["requiredAuthority"] == exp_auth and a1.get("ruleApplied") == exp_rule, f"{a1['requiredAuthority']} "
      f"{a1.get('ruleApplied')!r} vs {exp_auth} {exp_rule!r}")
check("A: committee mode and quorum are the DoA tier's under the committee rules",
      a1.get("committeeMode") is exp_c and a1.get("quorumRequired") == exp_q
      and a1.get("decisionMode") == ("COMMITTEE" if exp_c else "SINGLE_SIGNATORY"),
      canon({k: a1.get(k) for k in ("committeeMode", "quorumRequired", "decisionMode")}))
ab = a1.get("routingBasis") or {}
check("A: routingBasis carries exactly the pre-B4 keys plus exposureNorms",
      set(ab.keys()) - {"fxSnapshot"} == PRE_B4_BASIS | {"exposureNorms"}, sorted(ab.keys()))
an = ab.get("exposureNorms") or {}
check("A: exposureNorms quotes limit-service's evaluation (source, pack, currency INR SINGLE_CURRENCY, deterministic)",
      an.get("source") == "limit-service POST /api/limits/norms/evaluate"
      and (an.get("evaluation") or {}).get("deterministic") is True
      and ((an.get("evaluation") or {}).get("pack") or {}).get("code") == PACK_CODE
      and (an.get("evaluation") or {}).get("currency") == "INR", canon(an)[:600])
esc = an.get("escalation") or {}
check("A: the escalation records nothing breached and nothing lifted; base = required = the DoA tier",
      esc.get("breached") == [] and esc.get("lifted") is False and esc.get("requiredByNorms") is None
      and esc.get("baseAuthority") == esc.get("requiredAuthority") == a1["requiredAuthority"], canon(esc))
check("A: no EXPOSURE_NORM_ESCALATED on the trail", audit_events(A_REF, "EXPOSURE_NORM_ESCALATED") == [])
sn = norm_of(an, "SINGLE_NAME")
check("A: SINGLE_NAME states limit, exposure after the deal and headroom in INR (7.5bn = 15% of 50bn on the "
      "shipped pack)", sn.get("status") == "WITHIN" and sn.get("exposureAfter") == 60_000_000
      and sn.get("headroom") == round(sn.get("limit", 0) - 60_000_000, 2) and sn.get("breached") is False, canon(sn))
st, a2 = route(A_REF)
a2 = must(st, a2, "re-route the inside-every-norm deal")
check("A: a re-route is byte-identical in every routing field",
      all(a1.get(k) == a2.get(k) for k in ROUTING_FIELDS),
      {k: (a1.get(k), a2.get(k)) for k in ROUTING_FIELDS if a1.get(k) != a2.get(k)})
strip = lambda b: {k: v for k, v in (b or {}).items() if k != "exposureNorms"}  # noqa: E731
check("A: ...and in routingBasis minus the norm section", canon(strip(a1.get("routingBasis")))
      == canon(strip(a2.get("routingBasis"))), "")

# ============================================================ B. the transient pack
print("\n== B. A transient IN-RBI EXPOSURE_LIMITS revision: breaches in reach, routing escalates ==")
CAP, PORT = 1_000_000_000, 1_000_000_000
L_SINGLE, L_GROUP, L_SECTOR, L_GEO, L_UNSEC = 100_000_000, 150_000_000, 120_000_000, 110_000_000, 80_000_000
T_ESC = {"SINGLE_NAME": "BOARD_COMMITTEE", "GROUP": "BOARD_COMMITTEE", "SECTOR": "CREDIT_COMMITTEE",
         "GEOGRAPHY": "CREDIT_COMMITTEE", "UNSECURED": "CRO"}
T = copy.deepcopy(ORIGINAL)
T.update({"capital_base": float(CAP), "portfolio_base": float(PORT), "single_name_pct_capital": 0.10,
          "connected_group_pct_capital": 0.15, "sector_cap_pct_portfolio": 0.12, "geography_cap_pct_portfolio": 0.11,
          "unsecured_pct_capital": 0.08, "home_country": "IN", "breach_escalation": T_ESC})


def author_exposure_pack(payload):
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "EXPOSURE_LIMITS", "code": PACK_CODE, "payload": payload,
                      "rationale": "e2e_exposure_norm_escalation transient revision"}, actor="pack.author.alice")
    if st != 200:
        return st, draft
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    return call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")


# Fixtures first (trees can be built under any pack; every route happens under the transient one).
GROUP_TAG = f"E2E_NORM_GROUP_{SUF}"
SECTOR_X = f"E2E_NORM_SECTOR_X_{SUF}"
COUNTRY_X = f"XN{SUF}"
GA_REF, GA_CP = booked_tree("GA", 80_000_000, group=GROUP_TAG)
SA_REF, SA_CP = booked_tree("SA", 70_000_000, sector=SECTOR_X)
XA_REF, XA_CP = booked_tree("XA", 70_000_000, country=COUNTRY_X)
DEALS = {}
for tag, amt, kw in [("B1LO", L_SINGLE - 1, {}), ("B1EQ", L_SINGLE, {}), ("B1HI", L_SINGLE + 1, {}),
                     ("GB", 80_000_000, {"group": GROUP_TAG}), ("SB", 60_000_000, {"sector": SECTOR_X}),
                     ("XB", 50_000_000, {"country": COUNTRY_X}), ("U1", 90_000_000, {"covered": False}),
                     ("U2", 90_000_000, {}), ("P1", 60_000_000, {}), ("AM", 60_000_000, {}),
                     ("AM2", 60_000_000, {})]:
    DEALS[tag] = rated_deal(tag, amt, **kw)
DEALS["P2"] = rated_deal("P2", 50_000_000, cp=DEALS["P1"][1])
for ref, _ in DEALS.values():
    FIG[ref] = figures_of_record(ref)

restored = False
B4_KEYS = ("portfolio_base", "unsecured_pct_capital", "home_country", "breach_escalation")
try:
    # A pack seeded BEFORE B4 carries none of its keys (the seeder never rewrites a payload): the evaluation then
    # answers from limit-service's built-in defaults, labelled, and they equal the shipped seed.
    legacy = {k: v for k, v in ORIGINAL.items() if k not in B4_KEYS}
    st, signed = author_exposure_pack(legacy)
    must(st, signed, "author + dual-sign a legacy-shaped EXPOSURE_LIMITS revision (no B4 keys)")
    st, ev = call("POST", "/limits/api/limits/norms/evaluate", probe, actor=None)
    ev = must(st, ev, "evaluate the probe under the legacy-shaped pack")
    th = ev.get("thresholds") or {}
    check("B0: a pack without the B4 keys evaluates on the BUILT_IN_DEFAULT thresholds, equal to the shipped seed",
          all((th.get(k) or {}).get("source") == "BUILT_IN_DEFAULT" and (th.get(k) or {}).get("value") == v
              for k, v in SEEDED_B4.items()), canon(th))
    check("B0: ...its breach authorities are the BUILT_IN_DEFAULT ones, equal to the shipped seed",
          all(n.get("breachAuthoritySource") == "BUILT_IN_DEFAULT"
              and n.get("breachAuthority") == SEEDED_ESCALATION[n["norm"]] for n in ev.get("norms") or []),
          canon([(n.get("norm"), n.get("breachAuthority"), n.get("breachAuthoritySource")) for n in ev.get("norms")
                 or []]))
    check("B0: ...and its home country is the jurisdiction default (IN, JURISDICTION_DEFAULT)",
          th.get("home_country") == {"value": "IN", "source": "JURISDICTION_DEFAULT"}, canon(th.get("home_country")))
    seed_shaped = all(ORIGINAL.get(k, v) == v for k, v in
                      dict(SEEDED_B4, home_country="IN", breach_escalation=SEEDED_ESCALATION).items())
    rows = lambda e: canon([{k: n.get(k) for k in ("norm", "status", "limit", "exposureAfter", "headroom",  # noqa
                                                    "breached", "breachAuthority")} for n in e.get("norms") or []])
    if seed_shaped:
        check("B0: every norm's figures and breach authority are those the shipped-shape pack gave (the defaults ARE"
              " the seed)", rows(ev) == rows(e1), f"{rows(ev)} vs {rows(e1)}")

    st, signed = author_exposure_pack(T)
    must(st, signed, "author + dual-sign the transient EXPOSURE_LIMITS revision")
    st, now = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS", actor=None)
    check("B: the transient revision is the active IN-RBI EXPOSURE_LIMITS pack",
          st == 200 and canon((now or {}).get("payload")) == canon(T), f"{st} {(now or {}).get('version')}")
    T_VERSION = (now or {}).get("version")

    def routed(tag):
        ref = DEALS[tag][0]
        st, d = route(ref)
        return ref, must(st, d, f"route {tag}")

    def assert_lift(label, d, norm, authority_named):
        """The decision is the DoA tier lifted to the norm's authority (when that outranks it)."""
        sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
        esc = sec.get("escalation") or {}
        base_auth, base_rule = expected_routing(DOA_PAYLOAD, d["routedExposure"], d["finalGrade"],
                                                bool(d.get("deviations")))
        want = higher(authority_named, base_auth)
        lifted = AUTH_RANK[authority_named] > AUTH_RANK[base_auth]
        c, q, lbl = committee_of(DOA_PAYLOAD, want)
        note = (f"; exposure-norm breach ({norm}) -> escalated to {authority_named}" if lifted
                else f"; exposure-norm breach ({norm}) requires {authority_named}, met by {base_auth}")
        check(f"{label}: escalation.baseAuthority is the DoA tier recomputed from the matrix ({base_auth})",
              esc.get("baseAuthority") == base_auth, canon(esc))
        check(f"{label}: the required authority is the higher of the tier and the {norm} breach authority "
              f"({authority_named}) -> {want}, lifted={lifted}",
              d["requiredAuthority"] == want and esc.get("requiredAuthority") == want and esc.get("lifted") is lifted
              and esc.get("requiredByNorms") == authority_named and esc.get("breached") == [norm], canon(esc))
        check(f"{label}: the rule text is the tier's plus the norm note", d.get("ruleApplied") == base_rule + note,
              f"{d.get('ruleApplied')!r} vs {(base_rule + note)!r}")
        check(f"{label}: committee mode / quorum / mode follow the committee rules for {want}",
              d.get("committeeMode") is c and d.get("quorumRequired") == q
              and d.get("decisionMode") == ("COMMITTEE" if c else "SINGLE_SIGNATORY")
              and (not lifted or d.get("committeeLabel") == lbl),
              canon({k: d.get(k) for k in ("committeeMode", "quorumRequired", "decisionMode", "committeeLabel")}))
        ev = audit_events(d["applicationReference"], "EXPOSURE_NORM_ESCALATED")
        check(f"{label}: EXPOSURE_NORM_ESCALATED is on the trail exactly when the route was lifted",
              (len(ev) == 1 and (ev[0].get("detail") or {}).get("breached") == [norm]) if lifted else ev == [],
              canon(ev)[:400])
        return lifted

    # ---- B1 thresholds
    print("  -- B1 single-name threshold: L-1 / L / L+1 --")
    hi_ref = DEALS["B1HI"][0]
    st, hi_pre = preview(hi_ref)
    hi_pre = must(st, hi_pre, "preview the L+1 deal")
    pre_sn = norm_of(hi_pre.get("exposureNorms"), "SINGLE_NAME")
    check("B1: the preview reads the transient limit (10% of 1bn = 100M, source PACK) and the breach before routing",
          pre_sn.get("limit") == L_SINGLE and pre_sn.get("breached") is True
          and (pre_sn.get("thresholdSource") or {}).get("single_name_pct_capital", {}).get("source") == "PACK",
          canon(pre_sn))
    st, hist_pre = call("GET", f"/decision/api/decisions/{hi_ref}/history", actor=None)
    check("B8: the preview wrote nothing — the deal still has no credit decision",
          st == 200 and hist_pre == [], f"{st} {hist_pre}")
    for tag, amt, breach in [("B1LO", L_SINGLE - 1, False), ("B1EQ", L_SINGLE, False), ("B1HI", L_SINGLE + 1, True)]:
        ref, d = routed(tag)
        sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
        sn = norm_of(sec, "SINGLE_NAME")
        check(f"B1 {tag}: SINGLE_NAME limit {L_SINGLE}, exposure after {amt}, headroom {L_SINGLE - amt}, "
              f"breached {breach}", sn.get("limit") == L_SINGLE and sn.get("existingExposure") == 0
              and sn.get("exposureAfter") == amt and sn.get("headroom") == L_SINGLE - amt
              and sn.get("breached") is breach and sn.get("status") == ("BREACH" if breach else "WITHIN"), canon(sn))
        check(f"B1 {tag}: the evaluation is pinned to the transient pack v{T_VERSION}",
              ((sec.get("evaluation") or {}).get("pack") or {}).get("version") == T_VERSION,
              canon((sec.get("evaluation") or {}).get("pack")))
        if breach:
            lifted = assert_lift("B1 L+1", d, "SINGLE_NAME", "BOARD_COMMITTEE")
            check("B1 L+1 (non-vacuity): the DoA tier alone is below BOARD_COMMITTEE, so the lift is observable",
                  lifted, d.get("ruleApplied"))
            check("B8: the route recorded the norm rows the preview stated",
                  canon(((sec.get("evaluation") or {}).get("norms"))) ==
                  canon(((hi_pre.get("exposureNorms") or {}).get("evaluation") or {}).get("norms")), "")
            st, cv = call("GET", f"/decision/api/case/{ref}", actor=None)
            cv_latest = ((((cv or {}).get("decision") or {}).get("facts") or {}).get("latest") or {})
            check("B9: the case view quotes routingBasis.exposureNorms verbatim from the decision",
                  st == 200 and canon((cv_latest.get("routingBasis") or {}).get("exposureNorms")) == canon(sec),
                  f"{st} {canon(cv_latest.get('routingBasis'))[:300]}")
        else:
            exp_a, exp_r = expected_routing(DOA_PAYLOAD, d["routedExposure"], d["finalGrade"], bool(d.get("deviations")))
            check(f"B1 {tag}: within every norm, the route is the DoA tier's exactly (no note, nothing lifted)",
                  d["requiredAuthority"] == exp_a and d.get("ruleApplied") == exp_r
                  and (sec.get("escalation") or {}).get("lifted") is False
                  and (sec.get("evaluation") or {}).get("withinNorms") is True, f"{d['requiredAuthority']} "
                  f"{d.get('ruleApplied')!r} {canon(sec.get('escalation'))}")
            check(f"B1 {tag}: home-country obligor — GEOGRAPHY NOT_APPLICABLE",
                  norm_of(sec, "GEOGRAPHY").get("status") == "NOT_APPLICABLE", canon(norm_of(sec, "GEOGRAPHY")))

    # ---- B2 group aggregation
    print("  -- B2 group aggregation --")
    ref, d = routed("GB")
    sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
    g, s = norm_of(sec, "GROUP"), norm_of(sec, "SINGLE_NAME")
    check("B2: the group norm counts the other member's limit tree (existing 80M, 1 tree) + this deal = 160M > 150M",
          g.get("existingExposure") == 80_000_000 and g.get("existingTrees") == 1 and g.get("limit") == L_GROUP
          and g.get("exposureAfter") == 160_000_000 and g.get("breached") is True
          and g.get("key") == ((sec.get("evaluation") or {}).get("classification") or {}).get("groupReference"),
          canon(g))
    check("B2: ...while the member's own single-name exposure is only this deal (the tree is another obligor's)",
          s.get("existingExposure") == 0 and s.get("exposureAfter") == 80_000_000 and s.get("breached") is False,
          canon(s))
    assert_lift("B2 group", d, "GROUP", "BOARD_COMMITTEE")

    # ---- B3 sector
    print("  -- B3 sector --")
    ref, d = routed("SB")
    sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
    x = norm_of(sec, "SECTOR")
    check("B3: the sector norm counts another obligor's tree in the sector (70M) + this deal = 130M > 120M",
          x.get("key") == SECTOR_X and x.get("existingExposure") == 70_000_000 and x.get("limit") == L_SECTOR
          and x.get("exposureAfter") == 130_000_000 and x.get("breached") is True, canon(x))
    assert_lift("B3 sector", d, "SECTOR", "CREDIT_COMMITTEE")

    # ---- B4 geography
    print("  -- B4 geography --")
    ref, d = routed("XB")
    sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
    x = norm_of(sec, "GEOGRAPHY")
    check("B4: a cross-border country's book counts (70M) + this deal = 120M > 110M",
          x.get("key") == COUNTRY_X.upper() and x.get("existingExposure") == 70_000_000 and x.get("limit") == L_GEO
          and x.get("exposureAfter") == 120_000_000 and x.get("breached") is True, canon(x))
    assert_lift("B4 geography", d, "GEOGRAPHY", "CREDIT_COMMITTEE")

    # ---- B5 unsecured
    print("  -- B5 unsecured --")
    ref, d = routed("U1")
    sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
    u = norm_of(sec, "UNSECURED")
    check("B5: an uncollateralised 90M deal is 90M unsecured > the 80M limit",
          u.get("dealExposure") == 90_000_000 and u.get("limit") == L_UNSEC and u.get("breached") is True
          and ((sec.get("evaluation") or {}).get("deal") or {}).get("collateralCover") == 0, canon(u))
    assert_lift("B5 unsecured", d, "UNSECURED", "CRO")
    ref, d = routed("U2")
    sec = (d.get("routingBasis") or {}).get("exposureNorms") or {}
    u = norm_of(sec, "UNSECURED")
    check("B5: the same 90M fully cash-covered is 0 unsecured, within; the route is the DoA tier's",
          u.get("dealExposure") == 0 and u.get("breached") is False
          and ((sec.get("evaluation") or {}).get("deal") or {}).get("collateralCover") == 90_000_000
          and (sec.get("escalation") or {}).get("lifted") is False
          and sec.get("collateralCurrencyBasis", "").startswith("APPLICATION_CURRENCY"), canon(u))

    # ---- B6 pipeline
    print("  -- B6 the obligor's pipeline --")
    ref1, d1 = routed("P1")
    check("B6: the obligor's first deal (60M) is within its single-name norm",
          norm_of((d1.get("routingBasis") or {}).get("exposureNorms"), "SINGLE_NAME").get("breached") is False, "")
    ref2, d2 = routed("P2")
    sec = (d2.get("routingBasis") or {}).get("exposureNorms") or {}
    s = norm_of(sec, "SINGLE_NAME")
    check("B6: the second deal's single-name norm counts the first (pending) decision as pipeline: 60M + 50M > 100M",
          s.get("pipelineExposure") == 60_000_000 and s.get("dealExposure") == 50_000_000
          and s.get("exposureAfter") == 110_000_000 and s.get("breached") is True
          and [p.get("applicationRef") for p in ((sec.get("evaluation") or {}).get("pipeline") or {}).get("counted")
               or []] == [ref1], canon(s))
    assert_lift("B6 pipeline", d2, "SINGLE_NAME", "BOARD_COMMITTEE")

    # ---- B7 amendments
    print("  -- B7 facility amendments --")
    am_ref = DEALS["AM"][0]
    st, env = call("GET", f"/origination/api/applications/{am_ref}/envelope", actor=None)
    fref = must(st, env, "AM envelope")["facilities"][0]["reference"]
    st, am = call("POST", f"/decision/api/amendments/{am_ref}/propose",
                  {"facilityRef": fref, "newAmount": 120_000_000, "reason": "B4 increase over the single-name norm"},
                  actor="rm.user")
    am = must(st, am, "propose the increasing amendment")
    an = am.get("exposureNorms") or {}
    s = norm_of(an, "SINGLE_NAME")
    check("B7: an increase to 120M is evaluated on the POST-amendment facilities (120M > 100M) and recorded",
          s.get("dealExposure") == 120_000_000 and s.get("breached") is True
          and (an.get("escalation") or {}).get("breached") == ["SINGLE_NAME"], canon(an.get("escalation")))
    check("B7: the amendment's required authority is lifted to BOARD_COMMITTEE (a committee-class amendment, which"
          " approve() then refuses to a single signature)",
          am.get("requiredAuthority") == "BOARD_COMMITTEE" and "exposure-norm breach (SINGLE_NAME)" in
          str(am.get("ruleApplied")), f"{am.get('requiredAuthority')} {am.get('ruleApplied')!r}")
    am2_ref = DEALS["AM2"][0]
    st, env2 = call("GET", f"/origination/api/applications/{am2_ref}/envelope", actor=None)
    fref2 = must(st, env2, "AM2 envelope")["facilities"][0]["reference"]
    st, am2 = call("POST", f"/decision/api/amendments/{am2_ref}/propose",
                   {"facilityRef": fref2, "newTenorMonths": 60, "reason": "B4 tenor-only"}, actor="rm.user")
    am2 = must(st, am2, "propose the tenor-only amendment")
    check("B7: a tenor-only amendment adds no exposure — it is not evaluated (exposureNorms null) and carries no note",
          am2.get("exposureNorms") is None and "exposure-norm" not in str(am2.get("ruleApplied")),
          f"{am2.get('exposureNorms')} {am2.get('ruleApplied')!r}")
finally:
    st, back = author_exposure_pack(ORIGINAL)
    if st != 200:
        print(f"  WARN  could not restore the original EXPOSURE_LIMITS pack ({st} {back})")
    st, now = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS", actor=None)
    restored = st == 200 and canon((now or {}).get("payload")) == canon(ORIGINAL)
    check("B: the original EXPOSURE_LIMITS payload is active again (restored as a new version)", restored,
          f"{st} {(now or {}).get('version')}")

# ============================================================ C. fail closed
print("\n== C. FAIL CLOSED: limit-service unreachable — the route is a 502 naming it, nothing recorded ==")
jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
if not os.path.exists(jar):
    check(f"C: the decision-service jar is built ({jar})", False)
else:
    C_REF, _ = rated_deal("FC", 60_000_000)
    FIG[C_REF] = figures_of_record(C_REF)
    port, dead = free_port(), free_port()
    while dead == port:
        dead = free_port()
    data = tempfile.mkdtemp(prefix="norms-failclosed-")
    deadurl = f"http://127.0.0.1:{dead}"
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data,
               CONFIG_SERVICE_URL=os.environ.get("CONFIG_SERVICE_URL", "http://localhost:8081"),
               ORIGINATION_SERVICE_URL=os.environ.get("ORIGINATION_SERVICE_URL", "http://localhost:8083"),
               RISK_SERVICE_URL=os.environ.get("RISK_SERVICE_URL", "http://localhost:8084"),
               LIMIT_SERVICE_URL=deadurl, WORKFLOW_SERVICE_URL=deadurl, COUNTERPARTY_SERVICE_URL=deadurl,
               PORTFOLIO_SERVICE_URL=deadurl, AICAM_SERVICE_URL=deadurl, FINEXTRACT_SERVICE_URL=deadurl,
               AUTOSCORING_SERVICE_URL=deadurl)
    log = open(os.path.join(data, "decision.log"), "w")
    proc = subprocess.Popen(["java", "-Xmx384m", f"-Dhelix.aicam.base-url={deadurl}", "-jar", jar], env=env,
                            stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    base = f"http://127.0.0.1:{port}"
    try:
        up = False
        for _ in range(150):
            st, h = call("GET", "/actuator/health", actor=None, base=base, timeout=3)
            if st == 200:
                up = True
                break
            if proc.poll() is not None:
                break
            time.sleep(1)
        check("C: a private decision-service came up (empty data dir, limit-service a released port)", up)
        if up:
            st, b = call("POST", f"/api/decisions/{C_REF}/route", actor="credit.ops", base=base, timeout=60)
            check("C: the route of a rated deal is 502 EXPOSURE_NORMS_UNAVAILABLE naming limit-service",
                  st == 502 and "EXPOSURE_NORMS_UNAVAILABLE" in msg(b) and "limit-service" in msg(b), f"{st} {b}")
            st, h1 = call("GET", f"/api/decisions/{C_REF}/history", actor=None, base=base)
            check("C: ...and recorded nothing on the private decision-service (empty history)",
                  st == 200 and h1 == [], f"{st} {h1}")
            st, h2 = call("GET", f"/decision/api/decisions/{C_REF}/history", actor=None)
            check("C: ...nor on the stack's decision-service (the deal was never routed)", st == 200 and h2 == [],
                  f"{st} {h2}")
            st, pv = preview(C_REF, base=base)
            check("C: the preview is the same 502 (no fallback figures)",
                  st == 502 and "limit-service" in msg(pv), f"{st} {pv}")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
        log.close()
        shutil.rmtree(data, ignore_errors=True)

# ============================================================ D. safety contract
print("\n== D. The safety contract ==")
moved = [r for r, f in FIG.items() if figures_of_record(r) != f]
check(f"D: grade / PD / pricing of record byte-identical for all {len(FIG)} deals across every route", not moved,
      moved)

print(f"\n== e2e_exposure_norm_escalation: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
