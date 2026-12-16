#!/usr/bin/env python3
"""
Rating calibration pins — e2e (PD configuration engine, risk half, step 3b).

Every rating PINS the calibration it was rated under, and nothing moves it retroactively.

Proves, through the gateway (:8080), stdlib only:
  §0  baseline + self-heal: the IN-RBI RATING_PD_MAP line is anchored to a fully signed, hand-authored
      pack this suite did not author (the seeded v1); an interrupted earlier run is repaired first.
      GET /risk/api/risk/calibration/status reports the active line as TOTAL / RULE_PACK.
  §1  a NEW rating carries the pins: RATING_PD_MAP / LGD_MAP / SCORECARD code + version, the PD pack id,
      calibrationSource RULE_PACK, pinBasis STAMPED, jurisdiction; the legacy pdSource text is kept.
  §2  OLD-A is confirmed, priced, booked and provisioned; five JSON snapshots are taken.
  §3  a candidate RATING_PD_MAP draft is previewed: refusals (400 / 404 / wrong type), idempotence (same
      previewHash), per-grade figures recomputed independently from the book, "no outcome-based
      discriminatory evidence" stated, and the preview WRITES NOTHING (no audit row in risk or config,
      ratings / book byte-identical, the draft untouched).
  §4  the candidate is activated through config's existing dual sign-off (named, role-holding humans:
      policy.betty, then modelrisk.carol records the impact preview and signs model-risk).
  §5  NO RETROACTIVE MOVEMENT: OLD-A's rating / summary / exposure / ECL and OLD-B's rating are
      byte-identical; a re-price of OLD-A prices off the pinned PD.
  §6  a NEW deal uses the new pack (pin = the candidate, PD = candidate PD of its grade).
  §7  an override on OLD-A remaps PD through the OLD (pinned) pack; the audit says PINNED.
  §8  a confirmed modifier on OLD-B remaps PD through the OLD (pinned) pack; the audit says PINNED.
  §9  a re-score is the separate act: OLD-B's new row pins the candidate; old history rows keep theirs.
  §10 the preview shows the pin mix of the book and stays hash-stable and write-free.
  §11 a PARTIAL RATING_PD_MAP (adaptive): config's validator refuses it (4xx, never 5xx) — or, on a
      config without the validator, it is stamped PARTIAL_PACK, never swapped to BUILT_IN.
  §12 Auto-scoring ONLINE / OFFLINE: the rating path never calls the module (pins come from config only);
      when the module serves calibrations, an import into a SANDBOX jurisdiction (no profile, no book)
      previews 200 with calibrationSource AUTOSCORING and calibrationRef == the revision id.
  FINALLY the IN-RBI line is restored verbatim (grade values == the anchor) and a control deal proves
      parity for every later suite. A restore that cannot be signed is a loud ERROR + exit 1.

Nothing here is AI: no model computes a pin, a PD or the preview. Writes to the Auto-scoring module: none.
"""
import json
import sys
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
RUN = str(int(time.time()))[-6:]

LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
JUR = "IN-RBI"
AUTHOR = "pack.author.alice"
POLICY_SIGNER = "policy.betty"
MODEL_RISK_SIGNER = "modelrisk.carol"
CAND_AAA_MARK = 0.00041
PARTIAL_AAA_MARK = 0.00042
MARKERS = (CAND_AAA_MARK, PARTIAL_AAA_MARK)
# Total, strictly increasing, D = 1.0, differs from the seeded ladder on every grade but D.
CAND = {"AAA": CAND_AAA_MARK, "AA": 0.0007, "A": 0.0015, "BBB": 0.0040, "BB": 0.0130, "B": 0.0450,
        "CCC": 0.1500, "CC": 0.3000, "C": 0.4500, "D": 1.0}
IMPORT = "/config/api/rulepacks/import/autoscoring"
GRADE_MAP = {"AAA": "AAA", "AA": "AA", "A": "A", "BBB": "BBB", "BB": "BB", "B": "B",
             "CCC": "C", "CC": "C", "C": "C", "D": "D"}
NOISE_PREFIXES = ("NOTIFICATION_", "QUERY_")
AUTHORED = []          # every RATING_PD_MAP version this run drafted (restore must sort above them)


def call(method, path, body=None, actor="test.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        return 0, str(e)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")
    return cond


def note(msg):
    print(f"  NOTE  {msg}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:400]}")
        raise RuntimeError(label)
    return b


def pds(payload):
    return {g: (payload or {}).get(g) for g in LADDER}


def label(p):
    return f"{p['code']} v{p['version']}"


def idx(g):
    return LADDER.index(g)


def shift(g, n):
    return LADDER[max(0, min(len(LADDER) - 1, idx(g) + n))]


# ------------------------------------------------------------------ fixtures

def line(v):
    return {"value": v, "sourceDocument": "pins.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(lbl, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": lbl, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def deal(suffix):
    """cp -> app -> spread -> confirm, IDENTICAL financials on every deal (copied from e2e_scorecard_pack):
    any PD difference between two deals can only come from the RATING_PD_MAP they were rated under."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"RatingPins {suffix}{RUN} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"PIN{suffix}{RUN}", "jurisdiction": JUR,
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"cp {suffix}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, f"app {suffix}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user"), f"spread {suffix}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"confirm spread {suffix}")
    return ref


def rate(ref):
    return must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")


def rating_of(ref):
    return must(*call("GET", f"/risk/api/risk/{ref}/rating"), f"rating {ref}")


# ------------------------------------------------------------------ config: drafts + sign-off

def active_pd():
    return must(*call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=RATING_PD_MAP"), "active RATING_PD_MAP")


def pd_history():
    st, h = call("GET", f"/config/api/rulepacks/history?jurisdiction={JUR}&type=RATING_PD_MAP")
    return h if st == 200 and isinstance(h, list) else []


def draft_pd(payload, code, rationale):
    st, d = call("POST", "/config/api/rulepacks", {"jurisdiction": JUR, "type": "RATING_PD_MAP", "code": code,
                                                   "payload": payload, "rationale": rationale}, actor=AUTHOR)
    if st == 200:
        AUTHORED.append(d["version"])
    return st, d


def preview_ack(pid):
    """The model-risk signer records the Calibration Impact Preview (config reads risk's preview
    server-to-server, OUTSIDE its sign-off transaction). Older configs have no such route: 404/405 -> skip."""
    st, b = call("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=MODEL_RISK_SIGNER)
    if st in (404, 405):
        return True, "no preview-ack route (pre-3b config)"
    return st == 200, f"{st} {str(b)[:300]}"


def sign_pd(pid):
    """policy.betty signs policy; modelrisk.carol records the preview, then signs model-risk. Explicit
    X-Actor on every call — never a defaulted actor."""
    st, b = call("POST", f"/config/api/rulepacks/{pid}/signoff?control=policy", actor=POLICY_SIGNER)
    if st != 200:
        return st, b
    ok, why = preview_ack(pid)
    if not ok:
        return 409, f"preview-ack refused: {why}"
    return call("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MODEL_RISK_SIGNER)


def max_audit_id(prefix):
    st, ev = call("GET", f"{prefix}/api/audit")
    ids = [e.get("id") for e in (ev or []) if isinstance(e, dict) and isinstance(e.get("id"), int)] \
        if st == 200 and isinstance(ev, list) else []
    return max(ids) if ids else 0


def audit_new(prefix, since):
    st, ev = call("GET", f"{prefix}/api/audit")
    if st != 200 or not isinstance(ev, list):
        return [f"audit unreadable ({st})"]
    return [e for e in ev if isinstance(e, dict) and isinstance(e.get("id"), int) and e["id"] > since
            and not str(e.get("eventType", "")).startswith(NOISE_PREFIXES)]


def subject_audit(svc_prefix, typ, sid):
    st, ev = call("GET", f"{svc_prefix}/api/audit/subject?type={typ}&id={sid}")
    return ev if st == 200 and isinstance(ev, list) else []


def preview(q):
    return call("GET", f"/risk/api/risk/calibration/preview?{q}", actor=None)


def strip_time(p):
    return {k: v for k, v in (p or {}).items() if k != "generatedAt"}


# =========================================================================== §0
ANCHOR = None
BASE = None          # the anchor's grade values: what every later suite expects active
ACT0 = None          # the active pack at start (after any self-heal)


def anchor():
    """The fully signed, hand-authored pack this suite did NOT author: no calibration block, no marker,
    created by neither the suite's author nor an importer. The seeded v1 is the natural anchor."""
    rows = [p for p in pd_history()
            if p.get("fullySignedOff") and "calibration" not in (p.get("payload") or {})
            and p.get("createdBy") not in (AUTHOR, "pdcal.analyst", "pdcal.author")
            and (p.get("payload") or {}).get("AAA") not in MARKERS
            and all(isinstance((p.get("payload") or {}).get(g), (int, float)) for g in LADDER)]
    rows.sort(key=lambda p: p["version"])
    return rows[0] if rows else None


exit_code = 0
try:
    print("== 0. Baseline + self-heal ==")
    ANCHOR = anchor()
    if ANCHOR is None:
        print("  ERROR no fully signed hand-authored IN-RBI RATING_PD_MAP anchor in the line's history")
        sys.exit(1)
    BASE = pds(ANCHOR["payload"])
    check("§0 the anchor carries all 10 numeric grades", all(isinstance(BASE[g], (int, float)) for g in LADDER),
          str(BASE))
    act = active_pd()
    if pds(act["payload"]) != BASE or "calibration" in act["payload"]:
        note(f"the active pack {label(act)} differs from the anchor {label(ANCHOR)} (an interrupted earlier run?) "
             f"— restoring the anchor's grade values first")
        st, d = draft_pd(dict(BASE), ANCHOR["code"], "e2e_rating_pins self-heal: restore the anchor PDs")
        must(st, d, "self-heal draft")
        must(*sign_pd(d["id"]), "self-heal sign-off")
        act = active_pd()
    ACT0 = act
    check("§0 the active IN-RBI RATING_PD_MAP grade values equal the anchor", pds(ACT0["payload"]) == BASE,
          f"{pds(ACT0['payload'])} != {BASE}")
    LGD_ACTIVE = must(*call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=LGD_MAP"), "active LGD_MAP")
    SC_ACTIVE = must(*call("GET", f"/config/api/rulepacks?jurisdiction={JUR}&type=SCORECARD"), "active SCORECARD")

    st, status = call("GET", "/risk/api/risk/calibration/status", actor=None)
    check("§0 calibration status answers 200", st == 200 and isinstance(status, dict), f"{st} {status}")
    live = {r.get("jurisdiction"): r for r in ((status or {}).get("live") or {}).get("rows", [])}
    row = live.get(JUR) or {}
    check("§0 live status: IN-RBI row names the active pack, TOTAL, RULE_PACK",
          row.get("packId") == ACT0["id"] and row.get("coverage") == "TOTAL"
          and row.get("calibrationSource") == "RULE_PACK", str(row))
    check("§0 live status carries the AE-CBUAE row too", "AE-CBUAE" in live, str(list(live)))
    check("§0 startup scan result is VERIFIED | UNVERIFIED | PENDING",
          ((status or {}).get("startup") or {}).get("result") in ("VERIFIED", "UNVERIFIED", "PENDING"),
          str((status or {}).get("startup")))

    # =========================================================================== §1
    print("== 1. A new rating carries the pins ==")
    OLD_A, OLD_B = deal("A"), deal("B")
    rA, rB = rate(OLD_A), rate(OLD_B)
    for nm, r in (("OLD-A", rA), ("OLD-B", rB)):
        bd = r.get("scoreBreakdown") or {}
        cal = bd.get("pdCalibration") or {}
        check(f"§1 {nm} PD pin = the active pack (id, code, version)",
              r.get("pdPackId") == ACT0["id"] and r.get("pdPackCode") == ACT0["code"]
              and r.get("pdPackVersion") == ACT0["version"], f"{r.get('pdPackId')} {r.get('pdPackCode')} v{r.get('pdPackVersion')}")
        check(f"§1 {nm} LGD + SCORECARD pins = the active packs",
              r.get("lgdPackCode") == LGD_ACTIVE["code"] and r.get("lgdPackVersion") == LGD_ACTIVE["version"]
              and r.get("scorecardPackCode") == SC_ACTIVE["code"]
              and r.get("scorecardPackVersion") == SC_ACTIVE["version"]
              and bd.get("scorecardSource") == label(SC_ACTIVE),
              f"{r.get('lgdPackCode')} v{r.get('lgdPackVersion')} / {r.get('scorecardPackCode')} v{r.get('scorecardPackVersion')}")
        check(f"§1 {nm} no model-of-record pin on a SCORECARD rating",
              r.get("modelKey") is None and r.get("modelVersion") is None, f"{r.get('modelKey')} {r.get('modelVersion')}")
        check(f"§1 {nm} calibrationSource RULE_PACK, no ref, jurisdiction IN-RBI, pinBasis STAMPED",
              r.get("calibrationSource") == "RULE_PACK" and r.get("calibrationRef") is None
              and r.get("jurisdiction") == JUR and r.get("pinBasis") == "STAMPED",
              f"{r.get('calibrationSource')} {r.get('calibrationRef')} {r.get('jurisdiction')} {r.get('pinBasis')}")
        check(f"§1 {nm} PD == the pinned pack's PD of its grade", abs(r["pd"] - BASE[r["finalGrade"]]) < 1e-12,
              f"{r['finalGrade']} {r['pd']}")
        check(f"§1 {nm} legacy pdSource text is kept ('<code> v<version>')", bd.get("pdSource") == label(ACT0),
              str(bd.get("pdSource")))
        check(f"§1 {nm} breakdown.pdCalibration: TOTAL, grade served by the pack, same version",
              cal.get("coverage") == "TOTAL" and cal.get("gradeServedByPack") is True
              and cal.get("packVersion") == ACT0["version"], str(cal))
    st, hist = call("GET", f"/risk/api/risk/ratings/history?application={OLD_A}")
    prop = [h for h in (hist or []) if h.get("event") == "PROPOSED"] if st == 200 else []
    check("§1 the PROPOSED history row carries the pins",
          bool(prop) and prop[-1].get("pdPackCode") == ACT0["code"] and prop[-1].get("pdPackVersion") == ACT0["version"]
          and prop[-1].get("calibrationSource") == "RULE_PACK" and prop[-1].get("pinBasis") == "STAMPED",
          f"{st} {prop[-1] if prop else hist}")
    ev = [e for e in subject_audit("/risk", "Application", OLD_A) if e.get("eventType") == "RATING_PROPOSED"]
    check("§1 RATING_PROPOSED is SYSTEM and names the PD pack",
          bool(ev) and ev[-1].get("actorType") == "SYSTEM" and (ev[-1].get("detail") or {}).get("pdPack") == label(ACT0),
          str(ev[-1] if ev else "none"))
    G = rA["finalGrade"]
    check("§1 identical financials give OLD-A and OLD-B the same grade", rB["finalGrade"] == G,
          f"{G} vs {rB['finalGrade']}")
    check("§1 the candidate PD of that grade differs from the active one (the test can see a move)",
          CAND[G] != BASE[G], f"{G}: {CAND[G]} vs {BASE[G]}")

    # =========================================================================== §2
    print("== 2. Book OLD-A ==")
    # The SCORING_APPROVAL_POLICY routes the confirm to an authority; try the senior-most first.
    conf_st = None
    for who in ("cro", "credit.committee", "credit.officer"):
        conf_st, _cb = call("POST", f"/risk/api/risk/{OLD_A}/rating/confirm", actor=who)
        if conf_st == 200:
            break
    check("§2 OLD-A's rating is confirmed by a named authority", conf_st == 200, str(conf_st))
    must(*call("POST", f"/risk/api/risk/{OLD_A}/capital", actor="credit.ops"), "capital OLD-A")
    must(*call("POST", f"/risk/api/risk/{OLD_A}/pricing", actor="rm.user"), "pricing OLD-A")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{OLD_A}/register", {"daysPastDue": 0},
               actor="credit.ops"), "register OLD-A")
    must(*call("POST", f"/portfolio/api/portfolio/exposures/{OLD_A}/ecl", actor="credit.ops"), "ecl OLD-A")
    R_A = rating_of(OLD_A)
    SUM_A = must(*call("GET", f"/risk/api/risk/{OLD_A}"), "summary OLD-A")
    EXP_A = must(*call("GET", f"/portfolio/api/portfolio/exposures/{OLD_A}"), "exposure OLD-A")
    ECL_A = must(*call("GET", f"/portfolio/api/portfolio/exposures/{OLD_A}/ecl/latest"), "ecl OLD-A")
    R_B = rating_of(OLD_B)
    check("§2 OLD-A is booked at the pinned PD", abs((EXP_A.get("pd") or -1) - R_A["pd"]) < 1e-12,
          f"{EXP_A.get('pd')} vs {R_A['pd']}")

    # =========================================================================== §3
    print("== 3. Candidate draft + the preview writes nothing ==")
    st, D = draft_pd(dict(CAND), ACT0["code"], "e2e_rating_pins candidate")
    if st != 200:
        print(f"  ERROR §3 config refused the candidate RATING_PD_MAP draft: HTTP {st} {str(D)[:400]}")
        raise RuntimeError("candidate draft")
    check("§3 the candidate is an inactive, unsigned draft", not D.get("active") and not D.get("fullySignedOff"),
          str({k: D.get(k) for k in ("active", "fullySignedOff")}))
    RISK_TOP, CFG_TOP = max_audit_id("/risk"), max_audit_id("/config")
    BOOK = must(*call("GET", "/risk/api/risk/ratings/book"), "book")
    st, TRAIL_A = call("GET", f"/risk/api/risk/ratings/history?application={OLD_A}")

    st, b = preview("")
    check("§3 P1 preview with no selector -> 400", st == 400, f"{st} {b}")
    st, b = preview("packId=999999999")
    check("§3 P2 unknown pack -> 404", st == 404, f"{st} {b}")
    st, b = preview(f"packId={SC_ACTIVE['id']}")
    check("§3 P3 a SCORECARD pack -> 400 (wrong type)", st == 400, f"{st} {b}")
    st1, P = preview(f"packId={D['id']}")
    st2, P2 = preview(f"packId={D['id']}")
    check("§3 P4 preview answers 200 twice", st1 == 200 and st2 == 200, f"{st1} {st2} {str(P)[:300]}")
    P = P if isinstance(P, dict) else {}
    check("§3 P4 identical previewHash and identical bodies (minus generatedAt)",
          P.get("previewHash") and P.get("previewHash") == (P2 or {}).get("previewHash")
          and strip_time(P) == strip_time(P2), f"{P.get('previewHash')} {(P2 or {}).get('previewHash')}")
    check("§3 P4 previewHash is 64-hex sha256", len(P.get("previewHash") or "") == 64, str(P.get("previewHash")))
    st, P5 = preview(f"packCode={ACT0['code']}&version={D['version']}")
    check("§3 P5 by packCode + version: same previewHash, echoes code + version",
          st == 200 and (P5 or {}).get("previewHash") == P.get("previewHash")
          and (P5 or {}).get("packCode") == ACT0["code"] and (P5 or {}).get("version") == D["version"],
          f"{st} {str(P5)[:200]}")
    cand, actv = P.get("candidate") or {}, P.get("active") or {}
    check("§3 P6 candidate = the draft (inactive, unsigned); active = the active pack; IN-RBI",
          cand.get("id") == D["id"] and cand.get("active") is False and cand.get("fullySignedOff") is False
          and actv.get("id") == ACT0["id"] and P.get("jurisdiction") == JUR, f"{cand.get('id')} {actv.get('id')}")
    per_grade = {r["grade"]: r for r in P.get("perGrade") or []}
    check("§3 P7 ten per-grade rows in ladder order", [r["grade"] for r in P.get("perGrade") or []] == LADDER,
          str(list(per_grade)))
    ok7 = all(abs(per_grade[g]["activePd"] - BASE[g]) < 1e-15 and per_grade[g]["activePdServedBy"] == "PACK"
              and abs(per_grade[g]["candidatePd"] - CAND[g]) < 1e-15
              and abs(per_grade[g]["pdDelta"] - (CAND[g] - BASE[g])) < 1e-12 for g in LADDER) if len(per_grade) == 10 else False
    check("§3 P7 activePd / candidatePd / pdDelta per grade", ok7, json.dumps(per_grade)[:400])
    mine = [r for r in (BOOK or []) if r.get("jurisdiction") == JUR]
    ok8 = len(per_grade) == 10
    el_act = el_cand = 0.0
    for g in LADDER:
        rows = [r for r in mine if r.get("finalGrade") == g]
        if not ok8:
            break
        ok8 = ok8 and per_grade[g]["ratings"] == len(rows) \
            and abs(per_grade[g]["ead"] - round(sum(r["ead"] for r in rows), 2)) <= 0.011
        el_act += sum(BASE[g] * r["lgd"] * r["ead"] for r in rows)
        el_cand += sum(CAND[g] * r["lgd"] * r["ead"] for r in rows)
    tot = P.get("totals") or {}

    def close(a, b):
        return a is not None and abs(a - b) <= max(0.011 * 10, abs(b) * 1e-6)

    check("§3 P8 per-grade counts + EAD equal an independent recomputation from the book", ok8, "")
    check("§3 P8 totals.elActive / elCandidate equal Σ PD x LGD x EAD", close(tot.get("elActive"), el_act)
          and close(tot.get("elCandidate"), el_cand), f"{tot.get('elActive')} vs {el_act}; {tot.get('elCandidate')} vs {el_cand}")
    check("§3 P8 bookAsOf.ratingsConsidered == the IN-RBI book", (P.get("bookAsOf") or {}).get("ratingsConsidered")
          == len(mine), f"{(P.get('bookAsOf') or {}).get('ratingsConsidered')} vs {len(mine)}")
    check("§3 P9 both old deals counted at their grade under the active pin",
          per_grade.get(G, {}).get("ratings", 0) >= 2
          and (per_grade.get(G, {}).get("byPinnedPack") or {}).get(label(ACT0), 0) >= 2,
          str(per_grade.get(G)))
    evd = P.get("evidence") or {}
    check("§3 P10 no outcome-based discriminatory evidence, stated plainly",
          evd.get("outcomeBasedDiscriminatoryEvidence") is False
          and "no outcome-based discriminatory evidence" in str(evd.get("statement", "")).lower()
          and bool(P.get("noRetroactiveMovement")), str(evd))
    rt = P.get("routing") or {}
    bh = rt.get("belowHurdleIndicative") or {}
    check("§3 P11 DoA tier changes 0 (tiers key on amount x final grade)",
          rt.get("tierChanges") == 0 and "final grade" in str(rt.get("tierBasis", "")), str(rt)[:300])
    check("§3 P11 the indicative below-hurdle count is computed over priced deals",
          bh.get("computed") is True and (bh.get("pricedRatings") or 0) >= 1, str(bh))
    st, PB = preview(f"packId={ACT0['id']}")
    check("§3 P12 previewing the active pack against itself: every pdDelta 0, elDelta 0",
          st == 200 and all(r.get("pdDelta") == 0 for r in (PB or {}).get("perGrade", []))
          and ((PB or {}).get("totals") or {}).get("elDelta") == 0, f"{st} {str((PB or {}).get('totals'))[:200]}")
    check("§3 P13 the previews wrote NO audit row in risk-service", audit_new("/risk", RISK_TOP) == [],
          str(audit_new("/risk", RISK_TOP))[:300])
    check("§3 P13 the previews wrote NO audit row in config-service", audit_new("/config", CFG_TOP) == [],
          str(audit_new("/config", CFG_TOP))[:300])
    check("§3 P13 OLD-A / OLD-B ratings byte-identical", rating_of(OLD_A) == R_A and rating_of(OLD_B) == R_B)
    check("§3 P13 the book is byte-identical", call("GET", "/risk/api/risk/ratings/book")[1] == BOOK)
    check("§3 P13 OLD-A's trail length is unchanged",
          len(call("GET", f"/risk/api/risk/ratings/history?application={OLD_A}")[1] or []) == len(TRAIL_A or []))
    st, D_now = call("GET", f"/config/api/rulepacks/{D['id']}")
    check("§3 P13 the draft is untouched (inactive, no signer)", st == 200 and not D_now.get("active")
          and D_now.get("policySignedOffBy") is None and D_now.get("modelRiskSignedOffBy") is None, str(D_now)[:200])

    # =========================================================================== §4
    print("== 4. Activation through the existing dual sign-off ==")
    st, signed = sign_pd(D["id"])
    if st != 200:
        print(f"  ERROR §4 the candidate could not be activated: HTTP {st} {str(signed)[:400]}")
        raise RuntimeError("activation")
    now = active_pd()
    check("§4 the candidate is fully signed and ACTIVE", signed.get("fullySignedOff") and now["id"] == D["id"],
          f"{now['id']} vs {D['id']}")
    check("§4 its version sorts above every earlier version", D["version"] > ACT0["version"]
          and all(D["version"] >= p["version"] for p in pd_history()), str(D["version"]))
    trail = subject_audit("/config", "RulePack", D["id"])
    by = lambda t: [e for e in trail if e.get("eventType") == t]
    check("§4 RULEPACK_DRAFTED is HUMAN by the author",
          any(e.get("actorType") == "HUMAN" and e.get("actor") == AUTHOR for e in by("RULEPACK_DRAFTED")),
          str([(e.get("eventType"), e.get("actor")) for e in trail]))
    check("§4 two HUMAN sign-offs by the two named signers",
          {e.get("actor") for e in by("RULEPACK_SIGNOFF") if e.get("actorType") == "HUMAN"}
          >= {POLICY_SIGNER, MODEL_RISK_SIGNER}, str([(e.get("eventType"), e.get("actor")) for e in trail]))
    check("§4 no AI event on the pack's trail", not any(e.get("actorType") == "AI" for e in trail))

    # =========================================================================== §5
    print("== 5. No retroactive movement ==")
    check("§5 OLD-A rating byte-identical after activation", rating_of(OLD_A) == R_A)
    check("§5 OLD-A summary (rating + capital + pricing) byte-identical",
          call("GET", f"/risk/api/risk/{OLD_A}")[1] == SUM_A)
    check("§5 OLD-A booked exposure byte-identical", call("GET", f"/portfolio/api/portfolio/exposures/{OLD_A}")[1] == EXP_A)
    check("§5 OLD-A ECL byte-identical", call("GET", f"/portfolio/api/portfolio/exposures/{OLD_A}/ecl/latest")[1] == ECL_A)
    check("§5 OLD-B rating byte-identical", rating_of(OLD_B) == R_B)
    check("§5 both old ratings still pin the old version",
          R_A.get("pdPackVersion") == ACT0["version"] and R_B.get("pdPackVersion") == ACT0["version"])
    st, rp = call("POST", f"/risk/api/risk/{OLD_A}/pricing", actor="rm.user")
    old_p = SUM_A.get("pricing") or {}
    keys = ("recommendedRate", "raroc", "expectedLoss", "capitalCharge", "hurdleRaroc", "belowHurdle")
    check("§5 a re-price of OLD-A prices off the PINNED PD (figures equal the pre-activation price)",
          st == 200 and all(rp.get(k) == old_p.get(k) for k in keys),
          f"{st} {[(k, rp.get(k) if isinstance(rp, dict) else None, old_p.get(k)) for k in keys]}")
    st, PD5 = preview(f"packId={D['id']}")
    check("§5 the preview now shows the candidate ACTIVE and every pdDelta 0",
          st == 200 and (PD5.get("candidate") or {}).get("active") is True
          and all(r.get("pdDelta") == 0 for r in PD5.get("perGrade", [])), f"{st}")

    # =========================================================================== §6
    print("== 6. A new deal uses the new pack ==")
    NEW = deal("N")
    rN = rate(NEW)
    check("§6 NEW grades like the old deals (identical financials, scorecard unchanged)", rN["finalGrade"] == G,
          f"{rN['finalGrade']} vs {G}")
    check("§6 NEW pins the candidate (id + version), RULE_PACK",
          rN.get("pdPackId") == D["id"] and rN.get("pdPackVersion") == D["version"]
          and rN.get("calibrationSource") == "RULE_PACK", f"{rN.get('pdPackId')} v{rN.get('pdPackVersion')}")
    check("§6 NEW PD == the candidate PD of its grade, != OLD-A's", abs(rN["pd"] - CAND[rN["finalGrade"]]) < 1e-12
          and rN["pd"] != R_A["pd"], f"{rN['pd']} vs {R_A['pd']}")

    # =========================================================================== §7
    print("== 7. An override on the old deal remaps through the OLD pack ==")
    T = shift(R_A["finalGrade"], 1) if R_A["finalGrade"] != "D" else shift(R_A["finalGrade"], -1)
    st, ov = call("POST", f"/risk/api/risk/{OLD_A}/rating/override",
                  {"proposedGrade": T, "reasonCode": "MANAGEMENT_QUALITY", "role": "CREDIT_OFFICER",
                   "note": "pin remap"}, actor="credit.officer")
    check("§7 override answers 200 at the target grade", st == 200 and (ov or {}).get("finalGrade") == T,
          f"{st} {str(ov)[:300]}")
    if st == 200:
        check("§7 PD remapped through the OLD pack (== anchor PD of T, != candidate PD of T)",
              abs(ov["pd"] - BASE[T]) < 1e-12 and ov["pd"] != CAND[T], f"{ov['pd']} {BASE[T]} {CAND[T]}")
        check("§7 the PD pin is unchanged (old id + version)",
              ov.get("pdPackId") == ACT0["id"] and ov.get("pdPackVersion") == ACT0["version"],
              f"{ov.get('pdPackId')} v{ov.get('pdPackVersion')}")
        ev = [e for e in subject_audit("/risk", "Application", OLD_A) if e.get("eventType") == "RATING_OVERRIDDEN"]
        det = (ev[-1].get("detail") or {}) if ev else {}
        check("§7 RATING_OVERRIDDEN says PINNED through the old pack",
              det.get("pd_remap_basis") == "PINNED" and det.get("pd_remap_pack") == label(ACT0), str(det))
        st, h7 = call("GET", f"/risk/api/risk/ratings/history?application={OLD_A}")
        ovr = [h for h in (h7 or []) if h.get("event") == "OVERRIDDEN"]
        check("§7 the OVERRIDDEN history row keeps the old pin",
              bool(ovr) and ovr[-1].get("pdPackVersion") == ACT0["version"], str(ovr[-1] if ovr else h7)[:300])
    R_A7 = rating_of(OLD_A)

    # =========================================================================== §8
    print("== 8. A confirmed modifier on the old deal remaps through the OLD pack ==")
    st, pol = call("GET", f"/risk/api/rating-modifiers/policy/resolve?jurisdiction={JUR}&segment=MID_CORPORATE")
    # The resolved RATING_MODIFIER_POLICY master: payload.creditPolicy.reasons = [{code, direction, notches}].
    cpol = (((pol or {}).get("payload") or {}).get("creditPolicy") or (pol or {}).get("creditPolicy") or {}) \
        if st == 200 and isinstance(pol, dict) else {}
    reasons = cpol.get("reasons", []) if isinstance(cpol, dict) else (cpol if isinstance(cpol, list) else [])
    pick = next((r for r in reasons if str(r.get("direction")).upper() == "DOWNGRADE" and r.get("notches") == 1), None)
    if pick is None or idx(G) > len(LADDER) - 2:
        note(f"§8 skipped: no 1-notch CREDIT_POLICY downgrade reason ({str(reasons)[:200]}) or grade {G} at the floor")
    else:
        code = pick.get("code") or pick.get("reasonCode")
        st, mod = call("POST", f"/risk/api/rating-modifiers/{OLD_B}/propose",
                       {"kind": "CREDIT_POLICY", "reasonCode": code, "note": "pin remap"}, actor="rm.user")
        mod = must(st, mod, "propose modifier OLD-B")
        st, cm = call("POST", f"/risk/api/rating-modifiers/{mod['id']}/confirm", {"note": "pin remap"},
                      actor="credit.officer")
        check("§8 the modifier is CONFIRMED", st == 200 and (cm or {}).get("status") == "CONFIRMED", f"{st} {str(cm)[:300]}")
        if st == 200:
            mb = rating_of(OLD_B)
            ng = shift(G, 1)
            check("§8 OLD-B moved one notch", mb["finalGrade"] == ng, f"{mb['finalGrade']} vs {ng}")
            check("§8 PD remapped through the OLD pack (== anchor PD, != candidate PD)",
                  abs(mb["pd"] - BASE[ng]) < 1e-12 and mb["pd"] != CAND[ng], f"{mb['pd']}")
            check("§8 modifier.pdAfter == the anchor PD", cm.get("pdAfter") is None
                  or abs(cm["pdAfter"] - BASE[ng]) < 1e-12, str(cm.get("pdAfter")))
            check("§8 OLD-B still pins the old version", mb.get("pdPackVersion") == ACT0["version"],
                  str(mb.get("pdPackVersion")))
            ev = [e for e in subject_audit("/risk", "RatingModifier", mod["id"])
                  + subject_audit("/risk", "Application", OLD_B) if e.get("eventType") == "RATING_MODIFIER_CONFIRMED"]
            det = (ev[-1].get("detail") or {}) if ev else {}
            check("§8 RATING_MODIFIER_CONFIRMED says PINNED through the old pack",
                  det.get("pdRemapBasis") == "PINNED" and det.get("pdRemapPack") == label(ACT0), str(det))

    # =========================================================================== §9
    print("== 9. A re-score is the separate act ==")
    rB2 = rate(OLD_B)
    check("§9 OLD-B's re-score pins the candidate and prices off it",
          rB2.get("pdPackVersion") == D["version"] and abs(rB2["pd"] - CAND[rB2["finalGrade"]]) < 1e-12,
          f"v{rB2.get('pdPackVersion')} {rB2['pd']}")
    st, h9 = call("GET", f"/risk/api/risk/ratings/history?application={OLD_B}")
    props = [h for h in (h9 or []) if h.get("event") == "PROPOSED"]
    check("§9 OLD-B's first PROPOSED row keeps the old pin, the new one names the candidate",
          len(props) >= 2 and {props[0].get("pdPackVersion"), props[-1].get("pdPackVersion")} == {ACT0["version"], D["version"]},
          str([(h.get("event"), h.get("pdPackVersion")) for h in (h9 or [])]))

    # =========================================================================== §10
    print("== 10. The preview shows the pin mix ==")
    RISK_TOP, CFG_TOP = max_audit_id("/risk"), max_audit_id("/config")
    st, P10 = preview(f"packId={D['id']}")
    st2, P10b = preview(f"packId={D['id']}")
    mix = {}
    for r in (P10 or {}).get("perGrade", []):
        for k, v in (r.get("byPinnedPack") or {}).items():
            mix[k] = mix.get(k, 0) + v
    check("§10 the book carries both pins (old >= 1, candidate >= 2)",
          mix.get(label(ACT0), 0) >= 1 and mix.get(label(D), 0) >= 2, str(mix))
    check("§10 hash-stable", st == 200 and st2 == 200 and P10.get("previewHash") == P10b.get("previewHash"))
    check("§10 still write-free (risk + config)", audit_new("/risk", RISK_TOP) == [] and audit_new("/config", CFG_TOP) == [])

    # =========================================================================== §11
    print("== 11. A PARTIAL RATING_PD_MAP (adaptive) ==")
    partial = {g: CAND[g] for g in LADDER if g != "CC"}
    partial["AAA"] = PARTIAL_AAA_MARK
    st, PD11 = draft_pd(partial, ACT0["code"], "e2e_rating_pins partial (expected refusal)")
    if st != 200:
        check("§11 config refuses a partial RATING_PD_MAP draft with a 4xx (never 5xx)", 400 <= st < 500, f"{st} {PD11}")
        check("§11 the active pack is still the candidate", active_pd()["id"] == D["id"])
        note("config's validator refuses partial RATING_PD_MAP drafts: PARTIAL_PACK stamping applies only to a pack "
             "activated before the validator existed, and is reported at startup (GET /calibration/status)")
    else:
        st, s11 = sign_pd(PD11["id"])
        if st != 200:
            note(f"§11 the partial draft could not be signed ({st}); stamping not exercised")
        else:
            st, status = call("GET", "/risk/api/risk/calibration/status", actor=None)
            row = {r.get("jurisdiction"): r for r in ((status or {}).get("live") or {}).get("rows", [])}.get(JUR, {})
            check("§11 live status: PARTIAL, missing CC, PARTIAL_PACK, per-grade fallback behaviour",
                  row.get("coverage") == "PARTIAL" and row.get("missingGrades") == ["CC"]
                  and row.get("calibrationSource") == "PARTIAL_PACK"
                  and str(row.get("behaviour", "")).startswith("PER_GRADE_BUILT_IN_FALLBACK"), str(row))
            rP = rate(deal("P"))
            cal = (rP.get("scoreBreakdown") or {}).get("pdCalibration") or {}
            check("§11 a rating under it is stamped PARTIAL_PACK (never BUILT_IN), version not 0",
                  rP.get("calibrationSource") == "PARTIAL_PACK" and rP.get("pdPackVersion") == PD11["version"]
                  and cal.get("coverage") == "PARTIAL" and cal.get("missingGrades") == ["CC"], str(cal))
            check("§11 OLD-A is byte-identical", rating_of(OLD_A) == R_A7)

    # =========================================================================== §12
    print("== 12. Auto-scoring calibration, ONLINE / OFFLINE ==")
    st, hist = call("GET", "/autoscoring/api/models/CORP_V1/config/history", actor="analyst.user")
    if st == 0 or st >= 500:
        note(f"§12 OFFLINE: Auto-scoring unreachable ({st}) — the rating path must not depend on it")
        rO = rate(deal("O"))
        check("§12 OFFLINE: a rating still succeeds with config-only pins",
              rO.get("calibrationSource") in ("RULE_PACK", "PARTIAL_PACK") and rO.get("pdPackCode"), str(rO.get("calibrationSource")))
    elif st in (401, 403):
        note(f"§12 Auto-scoring reachable but refused the probe ({st}); import skipped")
    else:
        pub = next((r for r in (hist or {}).get("revisions", []) if r.get("status") == "published"), None)
        st_s, imp_status = call("GET", IMPORT + "/status", actor="analyst.user")
        serves = st_s == 200 and (imp_status or {}).get("available") and (imp_status or {}).get("servesCalibration") is True
        if not pub or not serves:
            note(f"§12 ONLINE but no published revision / config does not serve the import ({st_s}); skipped")
        else:
            SANDBOX = "PINS-" + RUN
            st_k, pk = call("GET", f"{IMPORT}/models/CORP_V1/revisions/{pub['id']}", actor="pdcal.analyst")
            body12 = {"modelCode": "CORP_V1", "revisionId": pub["id"], "gradeMap": GRADE_MAP,
                      "jurisdiction": SANDBOX, "rationale": "e2e_rating_pins sandbox"}
            rev_hash = ((pk or {}).get("calibration") or {}).get("revisionHash") if st_k == 200 else None
            if rev_hash:
                body12["expectedRevisionHash"] = rev_hash
            st, imp = call("POST", IMPORT, body12, actor="pdcal.analyst")
            if st in (404, 405):
                note(f"§12 the import route is absent ({st}); skipped")
            elif st != 200:
                note(f"§12 the sandbox import was refused ({st} {str(imp)[:200]}); the import contract is owned by "
                     f"e2e_pd_calibration")
            else:
                pack = imp.get("draft") or imp.get("pack") or imp
                check("§12 the import carries calibration.source AUTOSCORING + the revision id",
                      ((pack.get("payload") or {}).get("calibration") or {}).get("source") == "AUTOSCORING"
                      and ((pack.get("payload") or {}).get("calibration") or {}).get("revisionId") == pub["id"],
                      str((pack.get("payload") or {}).get("calibration"))[:300])
                st, PI = preview(f"packCode={pack.get('code')}&version={pack.get('version')}")
                check("§12 a sandbox jurisdiction with no profile, no book and no active pack previews 200",
                      st == 200 and (PI or {}).get("packCode") == pack.get("code")
                      and (PI or {}).get("version") == pack.get("version"), f"{st} {str(PI)[:300]}")
                if st == 200:
                    c12 = PI.get("candidate") or {}
                    check("§12 the preview attributes the candidate to AUTOSCORING with the revision id",
                          c12.get("calibrationSource") == "AUTOSCORING" and c12.get("calibrationRef") == pub["id"],
                          f"{c12.get('calibrationSource')} {c12.get('calibrationRef')}")
                    check("§12 ... compared against the built-in table (no active pack), counting no deal",
                          PI.get("active") is None and str(PI.get("activeBasis", "")).startswith("NO_ACTIVE_PACK")
                          and (PI.get("bookAsOf") or {}).get("ratingsConsidered") == 0, str(PI.get("activeBasis")))
        check("§12 no rating of this run was attributed to the module", all(
            r.get("calibrationSource") != "AUTOSCORING" for r in (rating_of(OLD_A), rating_of(NEW))))
except RuntimeError as e:
    exit_code = 1
    print(f"  ERROR aborted: {e}")
finally:
    # =========================================================================== FINALLY
    print("== FINALLY. Restore the IN-RBI line verbatim + parity ==")
    if BASE is not None:
        try:
            act = active_pd()
            if pds(act["payload"]) != BASE or "calibration" in act["payload"]:
                st, rd = draft_pd(dict(BASE), ANCHOR["code"], "e2e_rating_pins: restore the anchor PDs")
                ok = st == 200 and sign_pd(rd["id"])[0] == 200
                if not ok:
                    print(f"  ERROR the IN-RBI RATING_PD_MAP could not be restored — the ACTIVE pack is still "
                          f"{label(act)} (id {act['id']}); every later IN-RBI suite would price off it")
                    exit_code = 1
                act = active_pd()
            check("FINALLY the active grade values equal the anchor", pds(act["payload"]) == BASE)
            check("FINALLY the active version sorts above every version this run authored",
                  all(act["version"] >= v for v in AUTHORED) and "calibration" not in act["payload"], str(act["version"]))
            rC = rate(deal("C"))
            check("FINALLY control: a new rating prices off the anchor PD under the restored pin",
                  abs(rC["pd"] - BASE[rC["finalGrade"]]) < 1e-12 and rC.get("pdPackVersion") == act["version"]
                  and rC.get("calibrationSource") == "RULE_PACK", f"{rC['pd']} v{rC.get('pdPackVersion')}")
        except Exception as e:  # noqa: BLE001 — the restore must report, never mask
            print(f"  ERROR restore failed: {e}")
            exit_code = 1
    print(f"\n== e2e_rating_pins: {PASS} passed, {FAIL} failed ==")
    sys.exit(1 if (FAIL or exit_code) else 0)
