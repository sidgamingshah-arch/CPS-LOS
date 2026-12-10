#!/usr/bin/env python3
"""
Auto-scoring answers behind /model/suggest — e2e (module replacement, step 3a).

Decision of record (docs/ALIGNMENT-DECISIONS.md, "Replacement decisions"): Auto-scoring supplies the
per-question ANSWERS, with evidence, behind Risk Lab's auto-score; a named human adopts each one; Helix's
deterministic rating engine stays the grade of record. The built-in heuristic (StandaloneScorer) is the
labelled OFFLINE FALLBACK, per question: never presented as the module's output, always SYSTEM /
modelCall=false.

What this suite proves:

  0. GOVERNANCE OF THE MAP. AUTOSCORING_MAP is a maker-checker master: a map onto a module-sourced
     question (a CPS figure of record), onto a label the question does not have, onto an undeclared
     question, under the wrong modelKey, with an inverted option order, or sending identity documents, is
     refused 400; the maker cannot approve their own map (403). The SHIPPED maps only map standalone
     questions, onto labels those questions actually have (anti-drift).
  A. THE ADVISORY INVARIANT. The authoritative rating (GET .../rating, the whole JSON) is BYTE-IDENTICAL
     after every suggest, replay, adoption, discard and confirm in this suite; a re-rate after confirm
     reproduces finalGrade / pd / modelScore with gradeSource SCORECARD.
  B. MODULE ANSWERS ARE RECOMMENDATIONS. A mapped question the module answered lands as source
     AUTOSCORING, HELD (no score, composite withheld), with its citations (quote verified, a verbatim span
     of the document CPS sent, naming that document) frozen in a hashed run snapshot; /confirm is refused
     (403) while any is outstanding; adopting one scores it and the adopter is refused at confirm (403,
     SoD); a second human confirms. DISCARDING one binds the discarder the same way: the model view
     publishes question.disposedBy (beside adoptedBy), and a human who only discarded is refused at
     confirm (403) while a third human confirms — on both branches (AUTOSCORING origin online,
     BUILT_IN offline), with the rating JSON byte-identical through the discard and the refusal.
     The bar is a SET per question that no write shrinks: after a discard, a re-suggest refills the
     same row, and the human who then ADOPTS the refill is refused at confirm (403, the instance stays
     DRAFT) though the row also carries the discarder; and when a second human DISCARDS the refill, the
     FIRST discarder — who then types the machine's own value — is refused too. The view publishes the
     whole set as question.disposers.
  C. THE LABELLED FALLBACK, PER QUESTION. Unmapped (UNMAPPED), not answered (MODULE_NO_ANSWER, with the
     module's own reason), no document (NO_DOCUMENTS), map switched off (MAPPING_DISABLED), module
     refusing (MODULE_REFUSED, e.g. a map onto an engine-computed ratio), module down
     (MODULE_UNREACHABLE): each is HEURISTIC with recommendationOrigin BUILT_IN, the reason on the row,
     its rationale prefixed and still saying no model was called. No map at all = the legacy path exactly.
  D. TRUTHFUL ATTRIBUTION. MODEL_SUGGESTED is SYSTEM/engine on every path (CPS's own step is
     deterministic). AUTOSCORING_ANSWERS_RECEIVED is AI only when the MODULE's run called a model, and a
     replay is SYSTEM. AUTOSCORING_UNAVAILABLE is SYSTEM. On the shipped scripted fixture no event on the
     deal is AI. The module's own trail names CPS's service principal and the requesting user, and the
     module stores no rating and takes no decision (the human gate is CPS's).

BRANCHES. ONLINE-FIXTURE (the module answers with its scripted fixture, which calls no model): exact
outcomes from modules/autoscoring/fixtures/cps_probe.py. ONLINE-LIVE (a live model): structure only —
each mapped question is either AUTOSCORING with a verified citation from the sent text, or BUILT_IN with a
coded reason; attribution follows the run's own modelCalled. OFFLINE (module down, or up without the CPS
answers endpoint): the fallback contract. Run once with HELIX_SKIP_MODULES=1 to exercise OFFLINE.

PREREQUISITES. A clean build of config-service, risk-service and gateway-service; the Auto-scoring module
restarted from THIS checkout (modules/autoscoring/cps-run.sh restart, AUTOSCORING_LLM=fixture). Binds no
port; talks to the gateway on :8080.

REPEATABILITY. MODEL_DEFINITIONs and the AUTOSCORING_MAP are authored under FIXED record keys and
re-published each run (approve supersedes); every deal is new (TOKEN-stamped); assertions read only this
run's deals. The module case id is derived from the package, and the package names the deal, so a second
run opens new module cases. A replay assertion needs both suggests on the same UTC day (it is one call
apart).
"""
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "modules" / "autoscoring" / "fixtures"))
import cps_probe  # noqa: E402  (the module's own probe text and the fixture's expected outcomes)

PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]

MODEL = "u3a-autoscoring-v1"
UNMAPPED_MODEL = "u3a-autoscoring-unmapped-v1"
SEGMENT = "PROJECT_FINANCE"
SECTOR = "U3A_AUTOSCORING_PROBE"
UNMAPPED_SECTOR = "U3A_AUTOSCORING_UNMAPPED"
MAKER, CHECKER = "master.maker", "master.checker"
ANALYST, OFFICER = "risk.analyst", "credit.officer"
SERVICE_PRINCIPAL = "cps-risk-service"
STANDALONE = ["as_mgmt", "as_customers", "as_position", "as_governance", "as_outlook"]
MAPPED = ["as_mgmt", "as_customers", "as_position", "as_governance"]


# ---------------------------------------------------------------------------- plumbing
def _send(req, timeout=240):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw) if raw else None
        except Exception:
            return e.code, raw


def call(method, path, body=None, actor="rm.user"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req)


def upload(path, name, data, actor, declared_type, ctype="text/plain"):
    b = "----u3a" + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\n{declared_type}\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(GW + path, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={b}")
    req.add_header("X-Actor", actor)
    return _send(req)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:500]}")


def must(st, body, what, ok=(200, 201)):
    if st not in ok:
        print(f"  HARD ERROR {what}: {st} {str(body)[:500]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def msg(b):
    return (b or {}).get("message", "") if isinstance(b, dict) else str(b)


def line(v):
    return {"value": v, "sourceDocument": "u3a.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


def deal(tag, sector=SECTOR, segment=SEGMENT):
    """cp -> app -> two-period spread -> confirmed by a second human -> rated."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"U3A {tag} Chemicals {TOKEN} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"U3A{tag[:3].upper()}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": segment, "sector": sector, "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": segment, "facilityType": "TERM_LOAN",
        "requestedAmount": 250_000_000, "currency": "INR", "tenorMonths": 60, "purpose": f"u3a {tag}",
        "collateralType": "PROPERTY", "collateralValue": 300_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, f"application {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2025", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2024", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.head"),
         f"spread confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    return ref


def upload_probe(ref):
    st, doc = upload(f"/origination/api/applications/{ref}/documents/upload", "probe-annual-report-fy2025.txt",
                     cps_probe.PROBE_TEXT.encode("utf-8"), "analyst.user", "FINANCIAL_STATEMENT")
    return must(st, doc, f"upload probe document on {ref}")


def upload_bank_statement(ref):
    text = ("Bank statement summary for the quarter. Average monthly credits were steady across the period "
            "under review. No cheque returns were recorded in the quarter.")
    st, doc = upload(f"/origination/api/applications/{ref}/documents/upload", "bank-statement-summary.txt",
                     text.encode("utf-8"), "analyst.user", "BANK_STATEMENT")
    return must(st, doc, f"upload bank statement on {ref}")


def rating_json(ref):
    st, r = call("GET", f"/risk/api/risk/{ref}/rating")
    r = must(st, r, f"rating {ref}")
    return json.dumps(r, sort_keys=True)


def suggest(ref, actor=ANALYST):
    return call("POST", f"/risk/api/risk/{ref}/model/suggest", actor=actor)


def q(view, key):
    for s in (view or {}).get("sections") or []:
        for qq in s.get("questions") or []:
            if qq.get("key") == key:
                return qq
    return {}


def events(ref, event_type=None):
    st, evs = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
    evs = evs if st == 200 and isinstance(evs, list) else []
    return [e for e in evs if event_type is None or e.get("eventType") == event_type]


def runs(ref):
    st, rs = call("GET", f"/risk/api/risk/{ref}/model/autoscoring")
    return must(st, rs, f"autoscoring runs {ref}")


def publish(master_type, key, payload):
    st, sub = call("POST", f"/config/api/masters/{master_type}", {"recordKey": key, "payload": payload}, actor=MAKER)
    sub = must(st, sub, f"submit {master_type}/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    return must(st, ap, f"approve {master_type}/{key}")


def dropdown(key, label, weight, options, required=False):
    return {"key": key, "type": "DROPDOWN", "label": label, "weight": weight, "required": required,
            "source": {"kind": "STANDALONE"},
            "options": [{"label": lb, "score": sc} for lb, sc in options]}


def model_payload(model_key, sector):
    return {
        "modelKey": model_key,
        "displayName": f"Auto-scoring answers probe ({model_key})",
        "selector": {"segment": SEGMENT, "sector": sector},
        "ratingModelOfRecord": False,
        "constraints": {"minAnswered": 2, "mandatory": ["as_mgmt", "as_leverage"]},
        "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 45},
                              {"band": "WEAK", "min": 0}]},
        "sections": [
            {"key": "QUALITATIVE", "kind": "QUALITATIVE", "label": "Qualitative", "weight": 0.6, "questions": [
                dropdown("as_mgmt", "Management experience", 0.3,
                         [("Strong", 90), ("Adequate", 60), ("Weak", 30)], required=True),
                dropdown("as_customers", "Customer concentration", 0.2,
                         [("Diversified", 85), ("Moderate", 60), ("Concentrated", 30)]),
                dropdown("as_position", "Competitive position", 0.2,
                         [("Leader", 90), ("Established", 65), ("Marginal", 30)]),
                dropdown("as_governance", "Governance", 0.15,
                         [("Strong", 85), ("Adequate", 60), ("Weak", 25)]),
                dropdown("as_outlook", "Industry outlook", 0.15,
                         [("Positive", 80), ("Stable", 60), ("Negative", 30)]),
            ]},
            {"key": "QUANTITATIVE", "kind": "QUANTITATIVE", "label": "Quantitative", "weight": 0.4, "questions": [
                {"key": "as_leverage", "type": "NUMBER", "label": "Net leverage (x)", "weight": 1.0,
                 "required": True, "source": {"kind": "MODULE", "ref": "RATIO:NET_LEVERAGE"},
                 "scoreBands": [{"max": 2.0, "score": 90}, {"max": 3.5, "score": 60}, {"max": 99, "score": 30}]},
            ]},
        ],
    }


def map_payload(enabled=True, questions=None, doc_types=None, model_key=MODEL):
    return {
        "modelKey": model_key, "autoscoringModel": "CORP_V1", "enabled": enabled,
        "docTypeMap": doc_types or {"FINANCIAL_STATEMENT": "annual_report"},
        "questions": questions or {
            "as_mgmt": {"parameter": "MANAGEMENT_EXPERIENCE",
                        "options": {"A": "Strong", "B": "Adequate", "C": "Weak", "D": "Weak"}},
            "as_customers": {"parameter": "CUSTOMER_CONCENTRATION",
                             "options": {"A": "Diversified", "B": "Moderate", "C": "Concentrated", "D": "Concentrated"}},
            "as_position": {"parameter": "COMPETITIVE_POSITION",
                            "options": {"A": "Leader", "B": "Established", "C": "Marginal", "D": "Marginal"}},
            "as_governance": {"parameter": "GOVERNANCE",
                              "options": {"A": "Strong", "B": "Adequate", "C": "Weak", "D": "Weak"}},
        },
    }


def norm(s):
    return " ".join(str(s or "").split())


def builtin_row_ok(row, code):
    """A labelled built-in fallback row for reason `code`."""
    return (row.get("answerSource") == "HEURISTIC" and row.get("recommendationOrigin") == "BUILT_IN"
            and str(row.get("fallbackReason") or "").startswith(code)
            and str(row.get("rationale") or "").startswith(f"Built-in fallback ({code})")
            and "no model was called" in str(row.get("rationale") or "")
            and row.get("recommendationModelCalled") is False and row.get("autoscoring") is None)


DISCARDER = "analyst.user"   # disposes of ONE recommendation by DISCARD only, and adopts nothing


def discard_binds_the_discarder(tag, origin):
    """The model view publishes question.disposedBy, and a DISCARD binds its actor at confirm.

    Discriminating on purpose: the discarder adopts NOTHING, so a 403 for them can only come from
    the disposedBy stamp (an adoption-only rule would let them confirm). A second human adopts the
    rest, and a third — neither adopter nor discarder — confirms. The rating of record is compared
    as whole JSON before the discard, after it, after the refused confirm and after the confirm."""
    ref = deal(tag)
    upload_probe(ref)
    r_before = rating_json(ref)
    st, sg = suggest(ref)
    sg = must(st, sg, f"suggest on {tag}")
    # as_mgmt is mandatory: discarding it would leave the model unconfirmable for a reason that has
    # nothing to do with SoD, so the discarded slot is a scored, weighted, optional question.
    cands = [k for k in STANDALONE if k != "as_mgmt" and q(sg, k).get("recommendationOrigin") == origin
             and q(sg, k).get("held") is True]
    if not cands:
        check(f"[{tag}] a non-mandatory {origin} recommendation exists to discard "
              f"(ONLINE-LIVE may answer none; the fixture always answers as_customers)",
              not FIXTURE and origin == "AUTOSCORING",
              {k: q(sg, k).get("recommendationOrigin") for k in STANDALONE})
        return
    k = cands[0]
    check(f"[{tag}] non-vacuity: {k} holds a HELD {origin} recommendation, nobody has disposed of it",
          q(sg, k).get("held") is True and q(sg, k).get("recommendationOrigin") == origin
          and q(sg, k).get("disposedBy") is None and q(sg, k).get("adoptedBy") is None, q(sg, k))
    st, dv = call("POST", f"/risk/api/risk/{ref}/model/discard",
                  {"questionKeys": [k], "reason": f"u5: {origin} recommendation rejected"}, actor=DISCARDER)
    dv = must(st, dv, f"discard {k} on {tag}")
    row = q(dv, k)
    check(f"[{tag}] the discard response names the discarder on the question: disposedBy == {DISCARDER}",
          row.get("disposedBy") == DISCARDER and row.get("adoptedBy") is None
          and row.get("held") is False and row.get("answer") in (None, ""), row)
    check(f"[{tag}] ADVISORY INVARIANT: rating byte-identical after the discard", rating_json(ref) == r_before, "")
    must(*call("POST", f"/risk/api/risk/{ref}/model/adopt", {"questionKeys": []}, actor=ANALYST),
         f"adopt the remaining recommendations on {tag}")
    st, view = call("GET", f"/risk/api/risk/{ref}/model")
    view = must(st, view, f"render {tag} after disposal")
    check(f"[{tag}] GET /model (persisted) publishes question.disposedBy == {DISCARDER} on {k}",
          q(view, k).get("disposedBy") == DISCARDER and q(view, k).get("adoptedBy") is None, q(view, k))
    check(f"[{tag}] ...and it reads the ROW, not a constant: as_mgmt carries adoptedBy {ANALYST}, "
          f"disposedBy null",
          q(view, "as_mgmt").get("adoptedBy") == ANALYST and q(view, "as_mgmt").get("disposedBy") is None,
          q(view, "as_mgmt"))
    check(f"[{tag}] nothing is outstanding, so the confirm below is decided by SoD alone",
          not (view.get("outstandingRecommendations") or []) and view.get("compositeHeld") is False,
          view.get("outstandingRecommendations"))
    st, b = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=DISCARDER)
    check(f"[{tag}] /confirm by the DISCARDER is 403 (disposer != confirmer), naming them and {k}",
          st == 403 and DISCARDER in msg(b) and k in msg(b) and "disposed of" in msg(b), f"{st} {msg(b)}")
    check(f"[{tag}] ADVISORY INVARIANT: rating byte-identical after the refused confirm",
          rating_json(ref) == r_before, "")
    st, conf = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=OFFICER)
    check(f"[{tag}] a different human confirms (200)",
          st == 200 and (conf or {}).get("status") == "CONFIRMED" and (conf or {}).get("confirmedBy") == OFFICER,
          f"{st} {conf}")
    check(f"[{tag}] ADVISORY INVARIANT: rating byte-identical after the confirm", rating_json(ref) == r_before, "")


REFILL_ADOPTER = OFFICER           # adopts ONLY the refilled k1, after DISCARDER discarded it
FIRST_DISCARDER = "credit.head"    # discards ONLY k2 first, then types the machine's own value into it
REFILL_DISCARDER = ANALYST         # discards the refilled k2, adopts the rest, never confirms
CLEAN_CONFIRMER = "cro"            # disposes of nothing on this deal


def actors(qq):
    return {str(a).lower() for a in (qq.get("disposers") or [])}


def resuggest_after_discard_binds_every_disposer(tag):
    """The disposer != confirmer bar is a SET per question, and a re-suggest never shrinks it.

    k1: DISCARDER discards, /model/suggest refills the same row, REFILL_ADOPTER adopts the refill. The
    row now carries disposedBy=DISCARDER AND adoptedBy=REFILL_ADOPTER; the bar used to keep one actor
    per key (the discarder), so the adopter confirmed alone (live on 71fe839: 200 CONFIRMED).
    k2: FIRST_DISCARDER discards, the refill is discarded by REFILL_DISCARDER (whose stamp used to
    OVERWRITE the first), then FIRST_DISCARDER types the machine's own value and confirms alone (also
    200 on 71fe839). Discriminating: each refused actor disposed of exactly one question, so their 403
    can only come from that question's set. The rating of record is whole-JSON identical throughout."""
    ref = deal(tag)
    upload_probe(ref)
    r_before = rating_json(ref)
    st, sg = suggest(ref)
    sg = must(st, sg, f"suggest on {tag}")
    # as_mgmt is mandatory (a discard there blocks confirm for a non-SoD reason), so the two slots are
    # scored, weighted, optional questions.
    cands = [k for k in STANDALONE if k != "as_mgmt" and q(sg, k).get("held") is True]
    if len(cands) < 2:
        check(f"[{tag}] two non-mandatory recommendations exist (every optional standalone question is "
              f"recommended, by Auto-scoring or the built-in fallback)", False,
              {k: q(sg, k).get("recommendationOrigin") for k in STANDALONE})
        return
    k1, k2 = cands[0], cands[1]
    must(*call("POST", f"/risk/api/risk/{ref}/model/discard",
               {"questionKeys": [k1], "reason": "u5: first recommendation rejected"}, actor=DISCARDER),
         f"discard {k1} on {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/model/discard",
               {"questionKeys": [k2], "reason": "u5: first recommendation rejected"}, actor=FIRST_DISCARDER),
         f"discard {k2} on {tag}")
    st, sg2 = suggest(ref)
    sg2 = must(st, sg2, f"re-suggest on {tag}")
    for k, who in ((k1, DISCARDER), (k2, FIRST_DISCARDER)):
        check(f"[{tag}] non-vacuity: the re-suggest REFILLED {k} — held again, the row still stamped "
              f"disposedBy {who}, nobody's adoption",
              q(sg2, k).get("held") is True and q(sg2, k).get("disposedBy") == who
              and q(sg2, k).get("adoptedBy") is None and bool(q(sg2, k).get("recommendedValue")), q(sg2, k))
    machine_value = q(sg2, k2).get("recommendedValue")
    must(*call("POST", f"/risk/api/risk/{ref}/model/adopt", {"questionKeys": [k1]}, actor=REFILL_ADOPTER),
         f"{REFILL_ADOPTER} adopts the refilled {k1}")
    must(*call("POST", f"/risk/api/risk/{ref}/model/discard",
               {"questionKeys": [k2], "reason": "u5: refill rejected"}, actor=REFILL_DISCARDER),
         f"{REFILL_DISCARDER} discards the refilled {k2}")
    must(*call("POST", f"/risk/api/risk/{ref}/model/adopt", {"questionKeys": []}, actor=REFILL_DISCARDER),
         f"adopt the remaining recommendations on {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/model/answer",
               {"answers": [{"questionKey": k2, "value": machine_value}]}, actor=FIRST_DISCARDER),
         f"{FIRST_DISCARDER} types the machine's own value '{machine_value}' into {k2}")
    st, view = call("GET", f"/risk/api/risk/{ref}/model")
    view = must(st, view, f"render {tag}")
    r1, r2 = q(view, k1), q(view, k2)
    check(f"[{tag}] {k1} carries BOTH stamps (adoptedBy {REFILL_ADOPTER}, disposedBy {DISCARDER}) and "
          f"question.disposers names both",
          r1.get("adoptedBy") == REFILL_ADOPTER and r1.get("disposedBy") == DISCARDER
          and actors(r1) == {REFILL_ADOPTER, DISCARDER}, r1)
    check(f"[{tag}] {k2}: disposedBy is the refill's discarder {REFILL_DISCARDER}, yet question.disposers "
          f"still names the FIRST discarder {FIRST_DISCARDER}; the answer is theirs and HUMAN",
          r2.get("disposedBy") == REFILL_DISCARDER and r2.get("adoptedBy") is None
          and actors(r2) == {FIRST_DISCARDER, REFILL_DISCARDER}
          and r2.get("answerSource") == "HUMAN" and r2.get("answer") == machine_value, r2)
    check(f"[{tag}] nothing is outstanding, so every confirm below is decided by SoD alone",
          not (view.get("outstandingRecommendations") or []) and view.get("compositeHeld") is False,
          view.get("outstandingRecommendations"))
    st, b = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=REFILL_ADOPTER)
    check(f"[{tag}] /confirm by the ADOPTER of the refilled {k1} is 403 (forbiddenAutonomy) naming them "
          f"and {k1} — though the row also carries the discarder",
          st == 403 and REFILL_ADOPTER in msg(b) and k1 in msg(b) and "disposed of" in msg(b), f"{st} {msg(b)}")
    st, after = call("GET", f"/risk/api/risk/{ref}/model")
    check(f"[{tag}] ...and the instance stays DRAFT, unsigned",
          st == 200 and (after or {}).get("status") == "DRAFT" and (after or {}).get("confirmedBy") is None,
          f"{st} {(after or {}).get('status')} {(after or {}).get('confirmedBy')}")
    st, b = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=FIRST_DISCARDER)
    check(f"[{tag}] /confirm by the FIRST discarder of {k2}, who typed the machine's value after a second "
          f"human discarded the refill, is 403 naming them and {k2}",
          st == 403 and FIRST_DISCARDER in msg(b) and k2 in msg(b) and "disposed of" in msg(b), f"{st} {msg(b)}")
    check(f"[{tag}] ADVISORY INVARIANT: rating byte-identical after the refused confirms",
          rating_json(ref) == r_before, "")
    st, conf = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=CLEAN_CONFIRMER)
    check(f"[{tag}] a human who disposed of nothing confirms (200)",
          st == 200 and (conf or {}).get("status") == "CONFIRMED"
          and (conf or {}).get("confirmedBy") == CLEAN_CONFIRMER, f"{st} {conf}")
    check(f"[{tag}] ADVISORY INVARIANT: rating byte-identical after the confirm", rating_json(ref) == r_before, "")


# ============================================================================ 0. status
print("== 0. Auto-scoring status, fixtures and map governance")
st, status = call("GET", "/risk/api/risk/autoscoring/status")
status = must(st, status, "autoscoring status")
UP = status.get("available") is True
CALLS = status.get("clientCallsAModel")
FIXTURE = UP and status.get("assessmentClient") == "scripted-fixture" and CALLS is False
print(f"  (module available={UP} client={status.get('assessmentClient')} callsAModel={CALLS} "
      f"-> branch {'ONLINE-FIXTURE' if FIXTURE else 'ONLINE-LIVE' if UP else 'OFFLINE'})")
if UP:
    check("status: Auto-scoring is the primary path", status.get("primaryPath") == "AUTOSCORING", status)
    check("status names the module's assessment client and whether it calls a model",
          bool(status.get("assessmentClient")) and isinstance(CALLS, bool), status)
else:
    check("status: the built-in heuristic is the primary path when the module cannot answer",
          status.get("primaryPath") == "BUILT_IN_FALLBACK", status)
    check("...and the message names the built-in fallback", "built-in heuristic" in msg(status).lower(), status)

# The CPS answers endpoint is server-to-server only: the gateway refuses it from a browser.
st, gw = call("POST", "/autoscoring/api/cps/answers", {"cps_reference": "probe-u3a"}, actor=ANALYST)
check("the gateway refuses /autoscoring/api/cps/** (server-to-server only)", st == 403, f"{st} {gw}")

# ---- 0b. fixtures: two probe definitions (advisory; not the model of record)
publish("MODEL_DEFINITION", MODEL, model_payload(MODEL, SECTOR))
publish("MODEL_DEFINITION", UNMAPPED_MODEL, model_payload(UNMAPPED_MODEL, UNMAPPED_SECTOR))
st, res = call("GET", f"/config/api/models/resolve?jurisdiction=IN-RBI&sector={SECTOR}&segment={SEGMENT}")
check("the probe selector resolves the probe definition",
      st == 200 and (res or {}).get("recordKey") == MODEL, f"{st} {(res or {}).get('recordKey')}")

# ---- 0c. AUTOSCORING_MAP governance
def submit_map(payload):
    return call("POST", "/config/api/masters/AUTOSCORING_MAP", {"recordKey": MODEL, "payload": payload}, actor=MAKER)


bad = map_payload(questions={"as_leverage": {"parameter": "TOL_TNW", "options": {"A": "Strong"}}})
st, b = submit_map(bad)
check("a map onto a module-sourced question (a CPS figure of record) is refused 400",
      st == 400 and "module-sourced" in msg(b), f"{st} {msg(b)}")
st, b = submit_map(map_payload(questions={"as_mgmt": {"parameter": "MANAGEMENT_EXPERIENCE",
                                                      "options": {"A": "Superb", "B": "Adequate"}}}))
check("a label the question does not have is refused 400", st == 400 and "Superb" in msg(b), f"{st} {msg(b)}")
st, b = submit_map(map_payload(questions={"as_nope": {"parameter": "GOVERNANCE", "options": {"A": "Strong"}}}))
check("an undeclared question is refused 400", st == 400 and "as_nope" in msg(b), f"{st} {msg(b)}")
st, b = submit_map(map_payload(model_key="other"))
check("a modelKey that is not the record key is refused 400", st == 400 and "modelKey" in msg(b), f"{st} {msg(b)}")
st, b = submit_map(map_payload(questions={"as_mgmt": {"parameter": "MANAGEMENT_EXPERIENCE",
                                                      "options": {"A": "Weak", "D": "Strong"}}}))
check("an inverted option order (D -> the top option) is refused 400",
      st == 400 and "inverted" in msg(b), f"{st} {msg(b)}")
st, b = submit_map(map_payload(doc_types={"FINANCIAL_STATEMENT": "annual_report", "KYC_ID": "company_profile"}))
check("an identity document type is refused 400", st == 400 and "identity" in msg(b), f"{st} {msg(b)}")

st, sub = submit_map(map_payload())
sub = must(st, sub, "submit the valid map")
st, self_ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=MAKER)
check("the maker cannot approve their own map (403)", st == 403, f"{st} {self_ap}")
st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
ap = must(st, ap, "approve the valid map")
check("a second human activates it", ap.get("status") == "ACTIVE", ap.get("status"))
MAP_VERSION = ap.get("version")
st, none = call("GET", f"/config/api/masters/AUTOSCORING_MAP/{UNMAPPED_MODEL}")
check("the unmapped probe definition has no map (404)", st == 404, st)

# ---- shipped maps: anti-drift (keys, labels, sources, document types)
for shipped in ("corporate-rating-v1", "corporate-rating-mfg-v1"):
    st, m = call("GET", f"/config/api/masters/AUTOSCORING_MAP/{shipped}")
    if not check(f"shipped map {shipped} is seeded", st == 200 and isinstance(m, dict), f"{st} {m}"):
        pass
    if st != 200:
        continue
    pl = m.get("payload") or {}
    check(f"{shipped}: answered by Auto-scoring CORP_V1", pl.get("autoscoringModel") == "CORP_V1", pl)
    keys = set((pl.get("questions") or {}).keys())
    check(f"{shipped}: maps only mgmt_quality / business_profile / esg_band",
          keys and keys <= {"mgmt_quality", "business_profile", "esg_band"}, keys)
    check(f"{shipped}: sends no identity document",
          not ({"KYC_ID", "UBO"} & set((pl.get("docTypeMap") or {}).keys())), pl.get("docTypeMap"))
    st, d = call("GET", f"/config/api/masters/MODEL_DEFINITION/{shipped}")
    d = must(st, d, f"shipped definition {shipped}")
    qs = {qq["key"]: qq for s in (d.get("payload") or {}).get("sections") or [] for qq in s.get("questions") or []}
    st, esg = call("GET", "/config/api/masters/ESG_BAND")
    esg_labels = {str((r.get("payload") or {}).get("label", r.get("recordKey"))) for r in (esg or [])}
    for k in sorted(keys):
        qq = qs.get(k) or {}
        src = (qq.get("source") or {}).get("kind", "STANDALONE")
        labels = esg_labels if qq.get("optionsFromMaster") else {o.get("label") for o in qq.get("options") or []}
        mapped_labels = set(((pl.get("questions") or {}).get(k) or {}).get("options", {}).values())
        check(f"{shipped}.{k} is a standalone dropdown in the shipped definition",
              qq.get("type") == "DROPDOWN" and src != "MODULE", f"type={qq.get('type')} source={src}")
        check(f"{shipped}.{k}: every mapped label is one of the question's options",
              mapped_labels and mapped_labels <= labels, f"{mapped_labels} vs {labels}")


# ============================================================================ OFFLINE
if not UP:
    print("\n== OFFLINE: the module cannot answer — every mapped question is the labelled built-in fallback")
    ref = deal("Offline")
    probe = upload_probe(ref)
    r0 = rating_json(ref)
    st, sg = suggest(ref)
    sg = must(st, sg, "suggest with the module down (never a 502)")
    a = sg.get("autoscoring") or {}
    reason = str(a.get("fallbackReason") or "")
    code = reason.split(":", 1)[0]
    check("the run says why: unreachable, timed out, or refused (an old module without the endpoint)",
          a.get("status") in ("UNREACHABLE", "TIMEOUT", "REFUSED")
          and code in ("MODULE_UNREACHABLE", "MODULE_TIMEOUT", "MODULE_REFUSED"), a)
    check("...and the reason names the built-in fallback", "built-in heuristic" in reason.lower(), reason)
    for k in MAPPED:
        check(f"{k}: BUILT_IN fallback ({code})", builtin_row_ok(q(sg, k), code), q(sg, k))
    check("as_outlook: BUILT_IN, UNMAPPED", builtin_row_ok(q(sg, "as_outlook"), "UNMAPPED"), q(sg, "as_outlook"))
    check("no AUTOSCORING row anywhere",
          all(q(sg, k).get("answerSource") != "AUTOSCORING" for k in STANDALONE), "")
    unav = events(ref, "AUTOSCORING_UNAVAILABLE")
    check("AUTOSCORING_UNAVAILABLE is SYSTEM/engine, modelCall false, fallback BUILT_IN",
          len(unav) == 1 and unav[0].get("actorType") == "SYSTEM" and unav[0].get("actor") == "engine"
          and (unav[0].get("detail") or {}).get("modelCall") is False
          and (unav[0].get("detail") or {}).get("fallback") == "BUILT_IN", unav)
    sugg = events(ref, "MODEL_SUGGESTED")
    check("MODEL_SUGGESTED is SYSTEM/engine with the heuristic engine named",
          len(sugg) == 1 and sugg[0].get("actorType") == "SYSTEM"
          and (sugg[0].get("detail") or {}).get("engine") == "standalone-heuristic-scoring"
          and (sugg[0].get("detail") or {}).get("modelCall") is False, sugg)
    check("no event on the deal is attributed to AI", all(e.get("actorType") != "AI" for e in events(ref)), "")
    check("rating byte-identical after the fallback suggest", rating_json(ref) == r0, "")
    must(*call("POST", f"/risk/api/risk/{ref}/model/adopt", {"questionKeys": []}, actor=ANALYST), "adopt all")
    st, b = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=ANALYST)
    check("the fallback keeps the human gate: the adopter is refused at confirm (403)", st == 403, f"{st} {b}")
    st, conf = call("POST", f"/risk/api/risk/{ref}/model/confirm", actor=OFFICER)
    check("...and a second human confirms", st == 200 and (conf or {}).get("status") == "CONFIRMED", f"{st} {conf}")
    check("rating byte-identical after the confirm", rating_json(ref) == r0, "")

    print("\n== OFFLINE b. A DISCARD of a BUILT_IN recommendation binds the discarder (question.disposedBy)")
    discard_binds_the_discarder("OffDisc", "BUILT_IN")

    print("\n== OFFLINE c. Re-suggest after a discard: the bar is a SET per question (question.disposers)")
    resuggest_after_discard_binds_every_disposer("OffRefill")

# ============================================================================ ONLINE
else:
    # ------------------------------------------------------------------ 1. the probe deal
    print("\n== 1. Deal A: the probe document on a mapped definition")
    refA = deal("Alpha")
    probe = upload_probe(refA)
    PROBE_DOC_ID = str(probe["id"])
    check("the probe document is classified FINANCIAL_STATEMENT with text",
          probe.get("classifiedType") == "FINANCIAL_STATEMENT" and bool(probe.get("extractedText")), probe.get("classifiedType"))
    bank = upload_bank_statement(refA)
    R0 = rating_json(refA)
    r0 = json.loads(R0)

    # ------------------------------------------------------------------ 2. suggest
    print("\n== 2. /model/suggest asks Auto-scoring for the mapped questions")
    st, sg = suggest(refA)
    sg = must(st, sg, "suggest on A")
    a = sg.get("autoscoring") or {}
    check("the run was CONSULTED, on a CPS-prefixed module case and a module run",
          a.get("status") == "CONSULTED" and str(a.get("moduleCaseId", "")).startswith("CPS-")
          and str(a.get("moduleAssessmentRunId", "")).startswith("RUN-"), a)
    check("the run names the module's client as the status does, and is not a replay",
          a.get("assessmentClient") == status.get("assessmentClient") and a.get("replayed") is False, a)
    check("the run's own modelCalled agrees with what the module's client can do",
          a.get("modelCalled") is False if CALLS is False else isinstance(a.get("modelCalled"), bool), a)
    mg = q(sg, "as_mgmt")
    lev = q(sg, "as_leverage")
    check("as_leverage (module-sourced) is a SYSTEM answer, never asked of Auto-scoring",
          lev.get("answerSource") == "SYSTEM" and lev.get("held") is False and lev.get("autoscoring") is None, lev)
    check("the composite is WITHHELD while recommendations are outstanding",
          sg.get("compositeHeld") is True and sg.get("compositeBand") == "HELD", sg.get("compositeBand"))
    check("every standalone question awaits a named human",
          set(STANDALONE) <= set(sg.get("outstandingRecommendations") or []), sg.get("outstandingRecommendations"))

    for k in STANDALONE:
        row = q(sg, k)
        if row.get("recommendationOrigin") == "AUTOSCORING":
            ev = row.get("autoscoring") or {}
            cits = ev.get("citations") or []
            check(f"{k}: an AUTOSCORING recommendation is HELD, unscored, with verified citations from the sent text",
                  row.get("answerSource") == "AUTOSCORING" and row.get("held") is True and row.get("score") is None
                  and cits and all(c.get("quoteVerified") for c in cits)
                  and all(norm(c.get("quote")) in norm(cps_probe.PROBE_TEXT) for c in cits)
                  and all(str(c.get("cpsDocumentId")) == PROBE_DOC_ID for c in cits), row)
            check(f"{k}: its model flag is the module run's own record",
                  row.get("recommendationModelCalled") is (bool(ev.get("modelCalled"))), row)
        else:
            check(f"{k}: otherwise a coded BUILT_IN fallback",
                  row.get("recommendationOrigin") == "BUILT_IN" and row.get("answerSource") == "HEURISTIC"
                  and bool(row.get("fallbackReason")) and row.get("recommendationModelCalled") is False, row)
    check("as_outlook is unmapped, so the built-in heuristic recommends it",
          builtin_row_ok(q(sg, "as_outlook"), "UNMAPPED"), q(sg, "as_outlook"))

    if FIXTURE:
        print("  -- ONLINE-FIXTURE: the scripted fixture's exact outcomes (cps_probe.EXPECTED)")
        ev = mg.get("autoscoring") or {}
        check("as_mgmt: AUTOSCORING 'Adequate' (module B), previewing 60",
              mg.get("answerSource") == "AUTOSCORING" and mg.get("recommendedValue") == "Adequate"
              and mg.get("recommendedScore") == 60 and ev.get("parameter") == "MANAGEMENT_EXPERIENCE"
              and ev.get("moduleOption") == "B", mg)
        check("as_mgmt: exactly the two verified citations the fixture expects, from the annual report",
              len(ev.get("citations") or []) == cps_probe.EXPECTED["MANAGEMENT_EXPERIENCE"][2]
              and all(c.get("docType") == "annual_report" and c.get("pageBasis") == "chunk"
                      for c in ev.get("citations") or []), ev.get("citations"))
        check("as_mgmt: the undated document is flagged recency_unverified",
              any(str(r).startswith("recency_unverified") for r in ev.get("reviewReasons") or []),
              ev.get("reviewReasons"))
        cu = q(sg, "as_customers")
        check("as_customers: AUTOSCORING 'Moderate' with one verified citation",
              cu.get("answerSource") == "AUTOSCORING" and cu.get("recommendedValue") == "Moderate"
              and len((cu.get("autoscoring") or {}).get("citations") or []) == 1, cu)
        po = q(sg, "as_position")
        check("as_position: the module did not answer (one item of two) -> BUILT_IN MODULE_NO_ANSWER",
              builtin_row_ok(po, "MODULE_NO_ANSWER") and "minimum_evidence" in str(po.get("fallbackReason")), po)
        gv = q(sg, "as_governance")
        check("as_governance: an unverifiable citation -> BUILT_IN MODULE_NO_ANSWER",
              builtin_row_ok(gv, "MODULE_NO_ANSWER")
              and "were not in the evidence supplied" in str(gv.get("fallbackReason")), gv)
        check("the AUTOSCORING rows say no model produced them",
              mg.get("recommendationModelCalled") is False and cu.get("recommendationModelCalled") is False, "")
        check("the summary counts two answered, three built-in, none from a model",
              a.get("answeredCount") == 2 and len(a.get("fallbacks") or {}) == 3
              and a.get("recommendationsFromModel") == 0, a)

    # ------------------------------------------------------------------ 3. persisted, frozen, hashed
    print("\n== 3. The evidence is persisted in a frozen, hashed run snapshot")
    st, view = call("GET", f"/risk/api/risk/{refA}/model")
    view = must(st, view, "render A")
    check("GET /model returns the same recommendation and evidence (persisted, not only on the POST)",
          q(view, "as_mgmt").get("autoscoring") == mg.get("autoscoring")
          and q(view, "as_mgmt").get("recommendedValue") == mg.get("recommendedValue"), "")
    rr = runs(refA)
    run1 = rr[0] if rr else {}
    check("one run on file, advisory, its snapshot hash recomputable",
          len(rr) == 1 and run1.get("advisory") is True
          and hashlib.sha256(run1.get("snapshot", "").encode("utf-8")).hexdigest() == run1.get("snapshotSha256"), run1)
    sv = run1.get("snapshotView") or {}
    sent_ids = [str(d.get("cpsDocumentId")) for d in sv.get("documentsSent") or []]
    withheld = {str(d.get("cpsDocumentId")): d.get("reason") for d in sv.get("documentsWithheld") or []}
    check("only the probe document was sent", sent_ids == [PROBE_DOC_ID], sent_ids)
    check("the bank statement was withheld (its type is not in the map)",
          withheld.get(str(bank["id"])) == "NO_DOC_TYPE_MAPPING", withheld)
    if FIXTURE:
        check("run counts: 2 answered, 3 fallback", run1.get("answeredCount") == 2 and run1.get("fallbackCount") == 3,
              f"{run1.get('answeredCount')} {run1.get('fallbackCount')}")

    # ------------------------------------------------------------------ 4. invariant
    print("\n== 4. ADVISORY INVARIANT")
    check("rating byte-identical after the suggest", rating_json(refA) == R0, "")

    # ------------------------------------------------------------------ 5. replay
    print("\n== 5. A repeat replays the module's issued run")
    st, sg2 = suggest(refA)
    sg2 = must(st, sg2, "second suggest on A")
    a2 = sg2.get("autoscoring") or {}
    check("replayed: same module case and run, no new module call",
          a2.get("replayed") is True and a2.get("moduleCaseId") == a.get("moduleCaseId")
          and a2.get("moduleAssessmentRunId") == a.get("moduleAssessmentRunId"), a2)
    check("a second CPS run row records the replay", len(runs(refA)) == 2, "")
    check("the answers are the same", q(sg2, "as_mgmt").get("recommendedValue") == mg.get("recommendedValue")
          and q(sg2, "as_mgmt").get("answerSource") == mg.get("answerSource"), q(sg2, "as_mgmt"))
    check("rating byte-identical after the replay", rating_json(refA) == R0, "")

    # ------------------------------------------------------------------ 6. confirm refused
    print("\n== 6. /confirm is refused while recommendations are outstanding")
    st, b = call("POST", f"/risk/api/risk/{refA}/model/confirm", actor=OFFICER)
    check("confirm -> 403 naming the outstanding keys", st == 403 and "as_mgmt" in json.dumps(b), f"{st} {b}")

    # ------------------------------------------------------------------ 7. adopt an Auto-scoring answer
    auto_keys = [k for k in STANDALONE if q(sg2, k).get("recommendationOrigin") == "AUTOSCORING"]
    builtin_keys = [k for k in STANDALONE if k not in auto_keys]
    print(f"\n== 7. A named human adopts an Auto-scoring answer ({auto_keys[:1] or 'none answered'})")
    if auto_keys:
        k0 = auto_keys[0]
        rec_value = q(sg2, k0).get("recommendedValue")
        rec_score = q(sg2, k0).get("recommendedScore")
        before = sg2.get("answeredCount")
        st, ad = call("POST", f"/risk/api/risk/{refA}/model/adopt", {"questionKeys": [k0]}, actor=ANALYST)
        ad = must(st, ad, f"adopt {k0}")
        row = q(ad, k0)
        check(f"{k0}: now HUMAN, adopted by the analyst, still showing its Auto-scoring origin and evidence",
              row.get("answerSource") == "HUMAN" and row.get("adoptedBy") == ANALYST
              and row.get("recommendationOrigin") == "AUTOSCORING" and row.get("answer") == rec_value
              and bool((row.get("autoscoring") or {}).get("citations")), row)
        check(f"{k0}: it scores what it previewed", row.get("score") == rec_score, f"{row.get('score')} {rec_score}")
        check(f"{k0}: the rationale records the adoption of the Auto-scoring recommendation",
              str(row.get("rationale", "")).startswith(f"ADOPTED by {ANALYST} from the Auto-scoring recommendation"),
              row.get("rationale"))
        check("the scored map changed by exactly one answer", ad.get("answeredCount") == (before or 0) + 1,
              f"{before} -> {ad.get('answeredCount')}")
        check("the composite is still withheld (other recommendations outstanding)", ad.get("compositeHeld") is True, "")
        adopt_ev = events(refA, "MODEL_RECOMMENDATION_ADOPTED")
        check("MODEL_RECOMMENDATION_ADOPTED is HUMAN by the analyst and names the Auto-scoring origin",
              adopt_ev and adopt_ev[-1].get("actorType") == "HUMAN" and adopt_ev[-1].get("actor") == ANALYST
              and ((adopt_ev[-1].get("detail") or {}).get("origins") or {}).get(k0) == "AUTOSCORING", adopt_ev[-1:])
        check("rating byte-identical after the adoption", rating_json(refA) == R0, "")
    else:
        check("ONLINE-LIVE may answer nothing on the probe text; then every row is a coded fallback",
              not FIXTURE and all(q(sg2, k).get("recommendationOrigin") == "BUILT_IN" for k in STANDALONE), "")

    # ------------------------------------------------------------------ 8. dispose of the rest, SoD
    print("\n== 8. Dispose of the rest; the adopter/disposer may not confirm; a second human does")
    # as_mgmt is mandatory: adopt it whichever machine recommended it, so the model can be confirmed.
    to_adopt = auto_keys[1:] + [k for k in builtin_keys if k == "as_mgmt"]
    to_discard = [k for k in builtin_keys if k != "as_mgmt"]
    if to_adopt:
        must(*call("POST", f"/risk/api/risk/{refA}/model/adopt", {"questionKeys": to_adopt}, actor=ANALYST),
             "adopt the remaining recommendations")
    if to_discard:
        must(*call("POST", f"/risk/api/risk/{refA}/model/discard",
                   {"questionKeys": to_discard, "reason": "u3a: built-in fallback not used"}, actor=ANALYST),
             "discard the built-in fallbacks")
    st, v8 = call("GET", f"/risk/api/risk/{refA}/model")
    v8 = must(st, v8, "render A after disposal")
    check("the composite now computes from human answers and the module datapoint",
          v8.get("compositeHeld") is False and (v8.get("compositeScore") or 0) > 0 and v8.get("valid") is True,
          f"{v8.get('compositeScore')} held={v8.get('compositeHeld')} valid={v8.get('valid')} {v8.get('errors')}")
    st, b = call("POST", f"/risk/api/risk/{refA}/model/confirm", actor=ANALYST)
    check("the human who disposed of the recommendations is refused at confirm (403, SoD)", st == 403, f"{st} {b}")
    st, conf = call("POST", f"/risk/api/risk/{refA}/model/confirm", actor=OFFICER)
    check("a second human confirms", st == 200 and (conf or {}).get("status") == "CONFIRMED"
          and conf.get("confirmedBy") == OFFICER, f"{st} {conf}")

    # ------------------------------------------------------------------ 9. authoritative figures
    print("\n== 9. Authoritative figures after confirm")
    check("rating byte-identical after the confirm", rating_json(refA) == R0, "")
    st, r9 = call("POST", f"/risk/api/risk/{refA}/rate", actor="analyst.user")
    r9 = must(st, r9, "re-rate A")
    check("a re-rate reproduces finalGrade / pd / modelScore, still SCORECARD",
          r9.get("finalGrade") == r0.get("finalGrade") and r9.get("pd") == r0.get("pd")
          and r9.get("modelScore") == r0.get("modelScore")
          and (r9.get("scoreBreakdown") or {}).get("gradeSource") == "SCORECARD",
          f"{r0.get('finalGrade')}/{r0.get('pd')} -> {r9.get('finalGrade')}/{r9.get('pd')} "
          f"{(r9.get('scoreBreakdown') or {}).get('gradeSource')}")

    # ------------------------------------------------------------------ 9b. disposedBy
    print("\n== 9b. A DISCARD of an AUTOSCORING recommendation binds the discarder (question.disposedBy)")
    discard_binds_the_discarder("Delta", "AUTOSCORING")

    # ------------------------------------------------------------------ 9c. the disposer set
    print("\n== 9c. Re-suggest after a discard: the bar is a SET per question (question.disposers)")
    resuggest_after_discard_binds_every_disposer("Refill")

    # ------------------------------------------------------------------ 10. the trail
    print("\n== 10. The trail: truthful attribution, in CPS and in the module")
    recv = events(refA, "AUTOSCORING_ANSWERS_RECEIVED")
    check("one AUTOSCORING_ANSWERS_RECEIVED per consult (the first and its replay)", len(recv) == 2, len(recv))
    for e in recv:
        d = e.get("detail") or {}
        if d.get("replayed"):
            check("a replay is SYSTEM (no model acted on this request), with replayedFromModelRun",
                  e.get("actorType") == "SYSTEM" and d.get("modelCall") is False
                  and d.get("replayedFromModelRun") is bool(d.get("moduleRunModelCalled")), e)
        else:
            check("the first is AI only if the module's run called a model",
                  e.get("actorType") == ("AI" if d.get("moduleRunModelCalled") else "SYSTEM")
                  and d.get("modelCall") is bool(d.get("moduleRunModelCalled"))
                  and d.get("moduleRunModelCalled") is bool(a.get("modelCalled")), e)
        check("it names the governed capability and the module case",
              d.get("capability") == "model-scoring" and d.get("moduleCaseId") == a.get("moduleCaseId"), d)
    sugg = events(refA, "MODEL_SUGGESTED")
    check("MODEL_SUGGESTED is SYSTEM/engine on every suggest (CPS's own step is deterministic)",
          len(sugg) == 2 and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine"
                                  and (e.get("detail") or {}).get("modelCall") is False
                                  and (e.get("detail") or {}).get("capability") == "MODEL_SCORING" for e in sugg), sugg)
    if FIXTURE:
        check("MODEL_SUGGESTED names both engines and the counts (2 Auto-scoring, 3 built-in)",
              all((e.get("detail") or {}).get("engine") == "autoscoring+standalone-heuristic-scoring"
                  and (e.get("detail") or {}).get("autoscoringRecommended") == 2
                  and (e.get("detail") or {}).get("standaloneRecommended") == 3 for e in sugg),
              [(e.get("detail") or {}).get("engine") for e in sugg])
        check("on the scripted fixture NO event on the deal is attributed to AI",
              all(e.get("actorType") != "AI" for e in events(refA)), "")
        check("...and no summary claims a model call it did not make",
              all("model-assessed" not in str(e.get("summary", "")) for e in sugg), "")
    mod_case = a.get("moduleCaseId")
    st, mtrail = call("GET", f"/autoscoring/api/cases/{mod_case}/audit", actor=ANALYST)
    evs = (mtrail or {}).get("events") or [] if isinstance(mtrail, dict) else []
    actions = {e.get("action") for e in evs}
    check("the module's trail records the whole CPS case",
          st == 200 and {"case.created", "document.added", "evidence.extracted", "assessment.ran",
                         "cps.package_received", "cps.answers_issued"} <= actions, f"{st} {actions}")
    check("...every step as CPS's service principal", evs and {e.get("actor") for e in evs} == {SERVICE_PRINCIPAL},
          {e.get("actor") for e in evs})
    issued = next((e for e in evs if e.get("action") == "cps.answers_issued"), {})
    check("...with the requesting CPS user recorded", json.loads(issued.get("after_json") or "{}").get("requested_by")
          == ANALYST, issued.get("after_json"))
    st, mdec = call("GET", f"/autoscoring/api/cases/{mod_case}/decisions", actor=ANALYST)
    check("the module took no decision (the human gate is CPS's)", st == 200 and (mdec or {}).get("decisions") == [],
          f"{st} {mdec}")
    st, mrat = call("GET", f"/autoscoring/api/cases/{mod_case}/ratings", actor=ANALYST)
    check("the module stored no rating for the case (answers only)", st == 200 and (mrat or {}).get("ratings") == [],
          f"{st} {mrat}")
    st, mcase = call("GET", f"/autoscoring/api/cases/{mod_case}", actor=ANALYST)
    check("the module's rating view refuses the CPS case (answers only)",
          st == 409 and ((mcase or {}).get("error") or {}).get("code") == "cps_answers_only", f"{st} {mcase}")
    st, planted = call("POST", "/autoscoring/api/cases", {"case_id": "CPS-" + "0" * 24, "borrower_name": "probe-u3a",
                                                          "model_code": "CORP_V1", "assessment_date": "2026-08-27"},
                       actor=ANALYST)
    check("a CPS case id cannot be opened through the module's case route (400)",
          st == 400 and ((planted or {}).get("error") or {}).get("code") == "reserved_case_id", f"{st} {planted}")

    # ------------------------------------------------------------------ 11. no documents
    print("\n== 11. A mapped deal with no sendable document never calls the module")
    refB = deal("Bravo")
    st, sgB = suggest(refB)
    sgB = must(st, sgB, "suggest on B")
    aB = sgB.get("autoscoring") or {}
    check("NOT_CONSULTED: NO_DOCUMENTS, no module case", aB.get("status") == "NOT_CONSULTED"
          and aB.get("fallbackReason") == "NO_DOCUMENTS" and not aB.get("moduleCaseId"), aB)
    for k in MAPPED:
        check(f"{k}: BUILT_IN, NO_DOCUMENTS", builtin_row_ok(q(sgB, k), "NO_DOCUMENTS"), q(sgB, k))
    check("as_outlook: BUILT_IN, UNMAPPED", builtin_row_ok(q(sgB, "as_outlook"), "UNMAPPED"), q(sgB, "as_outlook"))
    check("no AUTOSCORING_ANSWERS_RECEIVED", not events(refB, "AUTOSCORING_ANSWERS_RECEIVED"), "")
    sB = events(refB, "MODEL_SUGGESTED")
    check("MODEL_SUGGESTED is SYSTEM/engine, the heuristic engine",
          len(sB) == 1 and sB[0].get("actorType") == "SYSTEM"
          and (sB[0].get("detail") or {}).get("engine") == "standalone-heuristic-scoring", sB)

    # ------------------------------------------------------------------ 12. not mapped: legacy
    print("\n== 12. No map at all: the legacy path exactly")
    refC = deal("Charlie", sector=UNMAPPED_SECTOR)
    upload_probe(refC)
    st, sgC = suggest(refC)
    sgC = must(st, sgC, "suggest on C")
    check("no Auto-scoring run, none on file", sgC.get("autoscoring") is None and runs(refC) == [], sgC.get("autoscoring"))
    for k in STANDALONE:
        row = q(sgC, k)
        check(f"{k}: HEURISTIC with the unprefixed heuristic rationale",
              row.get("answerSource") == "HEURISTIC" and row.get("recommendationOrigin") == "BUILT_IN"
              and not str(row.get("rationale", "")).startswith("Built-in fallback")
              and row.get("fallbackReason") is None, row)
    sC = events(refC, "MODEL_SUGGESTED")
    check("MODEL_SUGGESTED: SYSTEM/engine, standalone-heuristic-scoring, modelCall false, 'No model call.'",
          len(sC) == 1 and sC[0].get("actorType") == "SYSTEM"
          and (sC[0].get("detail") or {}).get("engine") == "standalone-heuristic-scoring"
          and (sC[0].get("detail") or {}).get("modelCall") is False
          and "autoscoring" not in (sC[0].get("detail") or {})
          and str(sC[0].get("summary", "")).endswith("No model call."), sC)

    # ------------------------------------------------------------------ 13. the shipped map
    print("\n== 13. The shipped corporate map")
    st, res13 = call("GET", "/config/api/models/resolve?jurisdiction=IN-RBI&sector=SERVICES&segment=MID_CORPORATE")
    if st == 200 and (res13 or {}).get("recordKey") == "corporate-rating-v1":
        refD = deal("Delta", sector="SERVICES", segment="MID_CORPORATE")
        st, sgD = suggest(refD)
        sgD = must(st, sgD, "suggest on D")
        check("no document: mgmt_quality is the built-in fallback, NO_DOCUMENTS",
              builtin_row_ok(q(sgD, "mgmt_quality"), "NO_DOCUMENTS")
              and (sgD.get("autoscoring") or {}).get("status") == "NOT_CONSULTED", q(sgD, "mgmt_quality"))
        sD = events(refD, "MODEL_SUGGESTED")
        check("MODEL_SUGGESTED stays the heuristic engine, SYSTEM, modelCall false, capability MODEL_SCORING",
              len(sD) == 1 and sD[0].get("actorType") == "SYSTEM"
              and (sD[0].get("detail") or {}).get("engine") == "standalone-heuristic-scoring"
              and (sD[0].get("detail") or {}).get("modelCall") is False
              and (sD[0].get("detail") or {}).get("capability") == "MODEL_SCORING", sD)
        if FIXTURE:
            refE = deal("Echo", sector="SERVICES", segment="MID_CORPORATE")
            upload_probe(refE)
            st, sgE = suggest(refE)
            sgE = must(st, sgE, "suggest on E")
            mq = q(sgE, "mgmt_quality")
            check("with the probe document, the SHIPPED map gives mgmt_quality Auto-scoring's 'Adequate'",
                  mq.get("answerSource") == "AUTOSCORING" and mq.get("recommendedValue") == "Adequate", mq)
            check("...and business_profile / esg_band fall back labelled MODULE_NO_ANSWER",
                  builtin_row_ok(q(sgE, "business_profile"), "MODULE_NO_ANSWER")
                  and builtin_row_ok(q(sgE, "esg_band"), "MODULE_NO_ANSWER"),
                  [q(sgE, "business_profile").get("fallbackReason"), q(sgE, "esg_band").get("fallbackReason")])
    else:
        print(f"  SKIP  §13: MID_CORPORATE/SERVICES resolves {(res13 or {}).get('recordKey')}, not corporate-rating-v1")

    # ------------------------------------------------------------------ 14. governed switches
    print("\n== 14. The map's own switches: disabled, and a parameter the module refuses")
    publish("AUTOSCORING_MAP", MODEL, map_payload(enabled=False))
    refF = deal("Foxtrot")
    upload_probe(refF)
    st, sgF = suggest(refF)
    sgF = must(st, sgF, "suggest on F (map disabled)")
    aF = sgF.get("autoscoring") or {}
    check("MAPPING_DISABLED: not consulted, no module case", aF.get("status") == "NOT_CONSULTED"
          and aF.get("fallbackReason") == "MAPPING_DISABLED" and not aF.get("moduleCaseId"), aF)
    check("every mapped question is the built-in fallback, MAPPING_DISABLED",
          all(builtin_row_ok(q(sgF, k), "MAPPING_DISABLED") for k in MAPPED), [q(sgF, k).get("fallbackReason") for k in MAPPED])

    refused_map = map_payload(questions={
        "as_mgmt": {"parameter": "MANAGEMENT_EXPERIENCE", "options": {"A": "Strong", "B": "Adequate", "C": "Weak", "D": "Weak"}},
        "as_customers": {"parameter": "TOL_TNW", "options": {"A": "Diversified", "B": "Moderate", "C": "Concentrated", "D": "Concentrated"}},
    })
    publish("AUTOSCORING_MAP", MODEL, refused_map)
    refG = deal("Golf")
    upload_probe(refG)
    st, sgG = suggest(refG)
    sgG = must(st, sgG, "suggest on G (an engine-computed ratio mapped)")
    aG = sgG.get("autoscoring") or {}
    check("the module refuses an engine-computed ratio (not_answerable_here) -> REFUSED, never a 502",
          aG.get("status") == "REFUSED" and "not_answerable_here" in str(aG.get("fallbackReason")), aG)
    check("both mapped questions fall back labelled MODULE_REFUSED",
          builtin_row_ok(q(sgG, "as_mgmt"), "MODULE_REFUSED") and builtin_row_ok(q(sgG, "as_customers"), "MODULE_REFUSED"),
          [q(sgG, "as_mgmt").get("fallbackReason"), q(sgG, "as_customers").get("fallbackReason")])
    unav = events(refG, "AUTOSCORING_UNAVAILABLE")
    check("AUTOSCORING_UNAVAILABLE: SYSTEM, modelCall false, fallback BUILT_IN",
          len(unav) == 1 and unav[0].get("actorType") == "SYSTEM"
          and (unav[0].get("detail") or {}).get("modelCall") is False
          and (unav[0].get("detail") or {}).get("fallback") == "BUILT_IN", unav)
    publish("AUTOSCORING_MAP", MODEL, map_payload())   # restore for the next run

    # ------------------------------------------------------------------ 15. AI off-switch first
    print("\n== 15. The AI off-switch refuses before the module is asked")
    refH = deal("Hotel")
    upload_probe(refH)
    st, gov = call("POST", "/config/api/masters/AI_GOVERNANCE",
                   {"recordKey": "model-scoring", "payload": {"enabled": False}}, actor=MAKER)
    gov = must(st, gov, "disable model-scoring")
    call("POST", f"/config/api/masters/records/{gov['id']}/approve", actor=CHECKER)
    call("POST", "/risk/api/governance/ai/cache/invalidate")
    try:
        st, off = suggest(refH)
        check("suggest -> 403 with model-scoring off", st == 403, f"{st} {off}")
        check("...and no Auto-scoring run was recorded (the module was not asked)", runs(refH) == [], "")
    finally:
        st, gov2 = call("POST", "/config/api/masters/AI_GOVERNANCE",
                        {"recordKey": "model-scoring", "payload": {"enabled": True}}, actor=MAKER)
        if st in (200, 201):
            call("POST", f"/config/api/masters/records/{gov2['id']}/approve", actor=CHECKER)
        call("POST", "/risk/api/governance/ai/cache/invalidate")
    st, on = suggest(refH)
    check("suggest works again once re-enabled", st == 200, st)

print(f"\n{'=' * 70}\n  Auto-scoring answers (step 3a): {PASS} passed, {FAIL} failed\n{'=' * 70}")
sys.exit(1 if FAIL else 0)
