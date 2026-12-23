#!/usr/bin/env python3
"""
Theme T: the Islamic-finance deal fixture shared by e2e_islamic_finance and the week-4 Islamic suites
(e2e_sharia_vote_door, e2e_islamic_vocabulary, e2e_commodity_murabaha, e2e_sharia_rereview, e2e_islamic_capital,
e2e_musharaka_terms) and e2e_postgres_profile's T4 block.

Every helper drives a PRIVATE stack (scripts/_ai_safety_harness.Stack, all twelve *_SERVICE_URLs pinned, OS-assigned
ports) bound with bind(stack, check). The deal-building steps are the ones e2e_islamic_finance always ran:
  * setup(): the BH-CBB packs signed as e2e_bahrain_pack signs them (BHD enters the FX table maker-checker first), the
    Sharia-board members created through ACTOR_ROLE maker-checker (the seed gives no one SHARIA_BOARD);
  * sign_islamic_packs(): the WORKFLOW_DEFINITION with the SHARIA_REVIEW stage and the PRICING `islamic` block, built
    from config/jurisdiction-packs/BH-CBB/islamic-finance.json, drafted and dual-signed;
  * islamic_deal(): a counterparty, an application on an Islamic type, a confirmed spread, a confirmed rating, capital,
    a price of record accepted by a named credit officer.
Nothing here asserts a product rule except through the bound check(): the suites own their assertions.
"""
import datetime
import json
import os
import sqlite3
import sys
import threading
import time
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = None
_CHECK = None
SERVICES = ["config", "counterparty", "origination", "risk", "decision", "workflow", "limit", "gateway"]


def bind(stack, check_fn):
    """Bind the fixture to a running private stack and to the suite's check()."""
    global STACK, _CHECK
    STACK = stack
    _CHECK = check_fn


def check(name, cond, detail=""):
    if _CHECK is None:
        raise RuntimeError("the Islamic fixture is not bound to a suite (bind(stack, check))")
    _CHECK(name, cond, detail)


BH = "BH-CBB"
POLICY, MRM = "policy.betty", "modelrisk.carol"
TODAY = datetime.date.today().isoformat()
SUF = str(int(time.time()))[-6:]
PACK_TYPES = ["CAPITAL_SA", "ECRA_MAPPING", "RATING_PD_MAP", "SCORECARD", "LGD_MAP", "PROVISIONING", "DOA_MATRIX",
              "GROUP_GRADE", "CDD_TIERS", "EXPOSURE_LIMITS", "CONCENTRATION_LIMITS", "PRICING", "WORKFLOW_DEFINITION",
              "ASSESSMENT_METHOD", "AUTO_DECISION_POLICY"]
SCHOLARS = ["sharia.amina", "sharia.bilal", "sharia.chaudhry", "sharia.only"]
CONVENER = "sharia.convener"      # CREDIT_OPS + SHARIA_BOARD: may convene, and is still refused a vote as convener
RM_SCHOLAR = "sharia.rm"          # RM + SHARIA_BOARD: the RM of record of the main deal, refused a vote as such

def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b.get("detail") or json.dumps(b, default=str))
    return json.dumps(b, default=str)


def g(method, path, body=None, actor="analyst.user"):
    return H.call(STACK.url("gateway"), method, path, body, actor=actor, timeout=120)


def must(st, b, what):
    if st != 200:
        raise RuntimeError(f"{what}: {st} {msg(b)[:400]}")
    return b


# ------------------------------------------------------------------ config helpers

def history(ptype):
    st, h = g("GET", f"/config/api/rulepacks/history?jurisdiction={BH}&type={ptype}", actor=None)
    return h if st == 200 and isinstance(h, list) else []


def active(ptype):
    st, p = g("GET", f"/config/api/rulepacks?jurisdiction={BH}&type={ptype}", actor=None)
    return p if st == 200 and isinstance(p, dict) else None


def sign(pack):
    pid = pack["id"]
    if not pack.get("policySignedOffBy"):
        st, b = g("POST", f"/config/api/rulepacks/{pid}/signoff?control=policy", actor=POLICY)
        if st != 200:
            return st, b
    if pack.get("type") == "RATING_PD_MAP":
        st, b = g("POST", f"/config/api/rulepacks/{pid}/preview-ack", actor=MRM)
        if st not in (200, 404, 405):
            return st, b
    return g("POST", f"/config/api/rulepacks/{pid}/signoff?control=model-risk", actor=MRM)


def draft(ptype, code, payload, rationale):
    return g("POST", "/config/api/rulepacks", {"jurisdiction": BH, "type": ptype, "code": code, "payload": payload,
                                               "effectiveFrom": TODAY, "rationale": rationale}, actor="config.admin")


def config_db():
    return sqlite3.connect(os.path.join(STACK.data_dir, "config.db"), timeout=30)


def set_pack_payload(pack_id, payload):
    """Test-only: rewrite a DRAFT's stored payload, to prove the sign-off re-runs the schema (409) on a payload the
    draft gate would never have let in."""
    with config_db() as db:
        db.execute("UPDATE rule_packs SET payload = ? WHERE id = ?", (json.dumps(payload), pack_id))


def set_master_payload(rec_id, payload):
    with config_db() as db:
        db.execute("UPDATE master_records SET payload = ? WHERE id = ?", (json.dumps(payload), rec_id))


def master(mtype, key, payload, approve=True):
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                actor="config.admin")
    if st != 200 or not approve:
        return st, rec
    return g("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor="config.checker")


def seed_actor(key, display, roles):
    must(*master("ACTOR_ROLE", key, {"displayName": display, "roles": roles}), f"ACTOR_ROLE {key}")


# ------------------------------------------------------------------ deal helpers

def bh_periods(scale):
    out = H.periods(scale=scale)
    for p in out:
        p["currency"] = "BHD"
        p["gaap"] = "IFRS"
    return out


def make_party(tag, rm="rm.user"):
    body = {"legalName": f"{tag} {SUF} W.L.L.", "legalForm": "PRIVATE_LTD", "registrationNo": f"{tag[:4].upper()}{SUF}",
            "jurisdiction": BH, "segment": "MID_CORPORATE", "sector": "STEEL", "country": "BH",
            "presentationCurrency": "BHD", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False, "rmId": rm}
    cp = must(*g("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"counterparty {tag}")
    g("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile",
      {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}, actor="rm.user")
    g("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def make_app(cp, ftype, amount, tenor=60, scale=0.01):
    app = must(*g("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": BH, "segment": "MID_CORPORATE", "facilityType": ftype, "requestedAmount": amount,
        "currency": "BHD", "tenorMonths": tenor, "purpose": "Working capital (commodity purchase)",
        "collateralType": "PROPERTY", "collateralValue": int(amount * 0.8), "secured": True}, actor="rm.user"),
        f"application {ftype}")
    ref = app["reference"]
    must(*g("POST", f"/origination/api/applications/{ref}/spread", {"periods": bh_periods(scale)},
            actor="analyst.user"), "spread")
    must(*g("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    return ref


def rate_and_capital(ref):
    must(*g("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    must(*g("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {ref}")
    must(*g("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")


def price(ref):
    return g("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")


def risk_summary(ref):
    st, rs = g("GET", f"/risk/api/risk/{ref}")
    return rs if st == 200 and isinstance(rs, dict) else {}


def accept(ref):
    pid = (risk_summary(ref).get("pricing") or {}).get("id")
    return g("POST", f"/risk/api/risk/{ref}/pricing/accept", {"pricingId": pid}, actor="credit.officer")


def price_accept(ref):
    must(*price(ref), f"pricing {ref}")
    must(*accept(ref), f"accept pricing {ref}")


def stages(ref):
    st, v = g("GET", f"/workflow/api/workflow/instances/{ref}", actor="credit.ops")
    return [s.get("stageKey") for s in (v or {}).get("stages") or []] if st == 200 else [], (v or {})


def verdict(ref):
    st, v = g("GET", f"/decision/api/sharia/{ref}", actor="credit.ops")
    return v if st == 200 and isinstance(v, dict) else {"_status": st, "_body": v}


def convene(ref, actor=CONVENER):
    return g("POST", f"/decision/api/sharia/{ref}/convene", {"note": "e2e_islamic_finance: board convened"}, actor=actor)


def opine(ref, actor, outcome="APPROVE", rationale="The contract structure is permissible.", conditions=None):
    return g("POST", f"/decision/api/sharia/{ref}/opinions",
             {"outcome": outcome, "rationale": rationale, "conditions": conditions or []}, actor=actor)


def route(ref):
    return g("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")


def send_back(ref, to_stage):
    return g("POST", f"/workflow/api/workflow/instances/{ref}/send-back",
             {"toStageKey": to_stage, "note": "e2e_islamic_finance: rework"}, actor="credit.officer")


PAUSE = "/api/sharia/_test/opinion-pause"


def opine_held(ref, actor, outcome="APPROVE", rationale="The contract structure is permissible."):
    """Start a REAL opinion() that decision's test-only pause (helix.sharia.opinion-test-pause-enabled, set on this
    private boot only) holds after every check and before its engine write. Returns once it is held."""
    st, b = H.call(STACK.url("decision"), "POST", f"{PAUSE}?reference={ref}", actor="config.admin")
    must(st, b, f"arm the opinion pause on {ref}")
    box = {}
    t = threading.Thread(target=lambda: box.update(res=opine(ref, actor, outcome, rationale)), daemon=True)
    t.start()
    deadline = time.time() + 30
    while time.time() < deadline:
        st, b = H.call(STACK.url("decision"), "GET", f"{PAUSE}?reference={ref}", actor=None)
        if st == 200 and (b or {}).get("holding") is True:
            return t, box
        if not t.is_alive():
            raise RuntimeError(f"the opinion of {actor} on {ref} returned before it was held: {box.get('res')}")
        time.sleep(0.2)
    raise RuntimeError(f"the opinion of {actor} on {ref} was not held within 30 s")


def release_held(ref, t, box):
    """Let the held opinion go on to its engine write; its (status, body)."""
    must(*H.call(STACK.url("decision"), "POST", f"{PAUSE}/release?reference={ref}", actor="config.admin"),
         f"release the opinion pause on {ref}")
    t.join(timeout=90)
    return box.get("res") or (0, {"error": "the held opinion did not return"})


def opinion_event(ref, voter):
    """The latest SHARIA_OPINION_RECORDED audit event of `voter` on `ref` (decision-service's trail)."""
    for e in H.audit(STACK, "decision", "ShariaReview", ref):
        if e.get("eventType") == "SHARIA_OPINION_RECORDED" and str(e.get("actor", "")).lower() == voter.lower():
            return e
    return {}


def pricing_id(ref):
    return (risk_summary(ref).get("pricing") or {}).get("id")


def sharia_basis(d):
    basis = (d or {}).get("routingBasis") or {}
    if isinstance(basis, str):
        basis = json.loads(basis)
    return basis.get("sharia") or {}


RECORDER = "system.decision-service"


def engine_vote(ref, actor, outcome):
    """An ENGINE-ONLY vote on the SHARIA_REVIEW gate: written the one way the engine still takes one (week 4, T1a: the
    listed recorder on the scholar's behalf), with no Sharia opinion projected in decision-service — the shape of a
    raced engine write, or a week-3 direct vote. (status, the engine's approval id of `actor`)."""
    st, gv = g("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/SHARIA_REVIEW/record",
               {"outcome": outcome, "rationale": "e2e: the engine write of a raced opinion", "onBehalfOf": actor},
               actor=RECORDER)
    ids = [a.get("id") for a in (gv or {}).get("recordedApprovals") or [] if isinstance(a, dict)
           and str(a.get("approver", "")).lower() == actor.lower()] if st == 200 else []
    return st, (ids[-1] if ids else None)


def direct_engine_vote(ref, actor, outcome="APPROVE", stage="SHARIA_REVIEW", on_behalf=None):
    """A vote cast straight on the engine's gate by `actor` (week 4: refused on a Sharia stage). (status, body)."""
    body = {"outcome": outcome, "rationale": "e2e: straight on the engine"}
    if on_behalf is not None:
        body["onBehalfOf"] = on_behalf
    return g("POST", f"/workflow/api/workflow/instances/{ref}/approval-gates/{stage}/record", body, actor=actor)


def stop_service(name):
    """Stop one service of the private stack (the suite's last section: nothing after it needs the service)."""
    for svc, p in STACK.procs:
        if svc == name:
            p.terminate()
            try:
                p.wait(timeout=20)
            except Exception:
                p.kill()


def figures(ref):
    rs = risk_summary(ref)
    rating, pricing, capital = rs.get("rating") or {}, rs.get("pricing") or {}, rs.get("capital") or {}
    return H.canon({"rating": {k: rating.get(k) for k in ("id", "finalGrade", "modelGrade", "pd", "lgd", "ead",
                                                          "confirmed", "pdPackCode", "pdPackVersion")},
                    "pricing": {k: pricing.get(k) for k in ("id", "recommendedRate", "raroc", "expectedLoss",
                                                            "breakdown", "detail", "acceptedBy")},
                    "capital": {k: capital.get(k) for k in ("id", "rwa", "capitalRequired")}})


# ------------------------------------------------------------------ independent T2 arithmetic

def dec(x):
    return Decimal(repr(float(x)))


def q3(x):
    return x.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def annuity(pv, fv, r, n):
    if r == 0.0:
        return (pv - fv) / n
    return (pv - fv / (1 + r) ** n) * r / (1 - (1 + r) ** -n)


def murabaha(cost, rate, tenor, freq):
    n, r = tenor // freq, rate * freq / 12.0
    inst = q3(dec(annuity(cost, 0.0, r, n)))
    profit = q3(inst * n - dec(cost))
    return {"installment": inst, "totalProfit": profit, "deferredSalePrice": q3(dec(cost)) + profit}


def ijara(cost, rate, tenor, freq, share):
    n, r = tenor // freq, rate * freq / 12.0
    residual = cost * share
    rental = q3(dec(annuity(cost, residual, r, n)))
    rv = q3(dec(residual))
    return {"rental": rental, "residualValue": rv, "totalRentals": rental * n,
            "totalProfit": q3(rental * n + rv - dec(cost))}


def same_figures(stated, expected):
    out = []
    for k, v in expected.items():
        s = stated.get(k)
        if s is None or q3(Decimal(str(s))) != q3(v):
            out.append(f"{k}: stated {s}, recomputed {v}")
    return out


# ------------------------------------------------------------------ the suite

def setup():
    print("\n-- setup: the BH-CBB packs signed as e2e_bahrain_pack signs them --")
    st, fx = g("GET", "/limits/api/limits/eod/fx", actor=None)
    rates = (fx or {}).get("rates") or {}
    if "BHD" not in rates:
        usd = rates.get("USD")
        st, pr = g("POST", "/limits/api/limits/eod/fx/proposals",
                   {"currency": "BHD", "rate": round(usd * 2.6596, 4) if usd else 221.0,
                    "reason": "Theme T: BHD for the BH-CBB pack (illustrative rate)"}, actor="treasury.ops")
        must(st, pr, "BHD FX proposal")
        must(*g("POST", f"/limits/api/limits/eod/fx/proposals/{pr.get('id')}/approve", {"note": "Theme T"},
                actor="ops.checker"), "BHD FX approval")
    failures = []
    for t in PACK_TYPES:
        p = (history(t) or [None])[0]
        if p is None:
            failures.append(f"{t}: no pack")
            continue
        if p.get("active"):
            continue
        s, b = sign(p)
        if s != 200 or not (b or {}).get("active"):
            failures.append(f"{t}: {s} {msg(b)[:200]}")
    check("setup: every BH-CBB pack activates on a policy and a model-risk signature", not failures, "; ".join(failures))

    print("\n-- setup: the Sharia-board members, through ACTOR_ROLE maker-checker --")
    st, roles = g("GET", "/config/api/masters/ACTOR_ROLE", actor=None)
    holders = [r.get("recordKey") for r in (roles or []) if isinstance(r, dict)
               and "SHARIA_BOARD" in ((r.get("payload") or {}).get("roles") or [])]
    check("setup: the shipped seed gives no one SHARIA_BOARD (a board member is a named person the bank adds)",
          st == 200 and not holders, str(holders))
    for s in SCHOLARS:
        seed_actor(s, f"Sharia scholar {s.split('.')[1].title()} (e2e)", ["SHARIA_BOARD"])
    seed_actor(CONVENER, "Credit operations, also a Sharia scholar (e2e)", ["CREDIT_OPS", "SHARIA_BOARD"])
    seed_actor(RM_SCHOLAR, "RM, also a Sharia scholar (e2e)", ["RM", "SHARIA_BOARD"])
    for svc in ("decision", "workflow"):
        H.call(STACK.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")
    check("setup: six named people hold SHARIA_BOARD after maker-checker", True)


# ------------------------------------------------------------------ the packs and a ready deal (week-4 suites)

def islamic_content():
    with open(os.path.join(ROOT, "config", "jurisdiction-packs", "BH-CBB", "islamic-finance.json"), encoding="utf-8") as fh:
        content = json.load(fh)
    wf = next(p for p in content["packs"] if p["type"] == "WORKFLOW_DEFINITION")
    pr = next(p for p in content["packs"] if p["type"] == "PRICING")
    return content, wf, pr


def workflow_with(stage_block):
    base = active("WORKFLOW_DEFINITION")
    payload = json.loads(json.dumps(base["payload"]))
    st_list = [s for s in payload["stages"] if s.get("key") != "SHARIA_REVIEW"]
    at = next(i for i, s in enumerate(st_list) if s.get("key") == "APPROVAL")
    st_list.insert(at, stage_block)
    payload["stages"] = st_list
    return base, payload


def pricing_with(block):
    base = active("PRICING")
    payload = json.loads(json.dumps(base["payload"]))
    payload["islamic"] = block
    return base, payload


def sign_islamic_packs():
    """The SHARIA_REVIEW workflow version and the PRICING islamic block, each drafted and dual-signed (no probes)."""
    _, wf, pr = islamic_content()
    base, good = workflow_with(wf["stage"])
    d = must(*draft("WORKFLOW_DEFINITION", base["code"], good, wf["rationale"]), "draft SHARIA_REVIEW workflow")
    st, b = sign(d)
    check("fixture: the WORKFLOW_DEFINITION with SHARIA_REVIEW activates on the dual sign-off",
          st == 200 and (b or {}).get("active"), f"{st} {msg(b)[:300]}")
    base, good = pricing_with(pr["value"])
    d = must(*draft("PRICING", base["code"], good, pr["rationale"]), "draft islamic PRICING")
    st, b = sign(d)
    check("fixture: the PRICING version with the islamic block activates on the dual sign-off",
          st == 200 and (b or {}).get("active"), f"{st} {msg(b)[:300]}")
    return active("PRICING")


def islamic_deal(tag, ftype="MURABAHA", amount=2_000_000, tenor=12, rm="rm.user", accept_price=True, scale=0.01):
    """A deal on `ftype`: spread confirmed, rated, capital, priced and (by default) the price accepted. Its reference."""
    ref = make_app(make_party(tag, rm=rm), ftype, amount, tenor=tenor, scale=scale)
    rate_and_capital(ref)
    if accept_price:
        price_accept(ref)
    return ref


def boot(label, per_service_env=None, services=None):
    """A private stack for one suite (all twelve *_SERVICE_URLs pinned by the harness, OS-assigned ports)."""
    return H.Stack(services or SERVICES, {}, label, per_service_env=per_service_env or {}).start()


def facility_refs(ref):
    st, fs = g("GET", f"/origination/api/applications/{ref}/facilities")
    return [f.get("reference") for f in (fs or []) if isinstance(f, dict)] if st == 200 else []


def approve_board(ref, scholars=None):
    """Convene and give two approvals (the default quorum) through decision-service: the verdict after."""
    who = scholars or SCHOLARS[:2]
    must(*convene(ref), f"convene {ref}")
    for s in who:
        must(*opine(ref, s), f"opinion {s} on {ref}")
    return verdict(ref)


# ------------------------------------------------------------------ after the decision (T2 / T3 suites)

_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_HEAD": 2, "CREDIT_COMMITTEE": 3, "CRO": 3,
              "BOARD_COMMITTEE": 4}
_MEMBERS = ["cro", "credit.committee", "credit.head", "credit.officer.bot", "demo.user", "credit.officer"]


def _members(authority, router, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = g("GET", "/config/api/masters/ACTOR_ROLE", actor=None)
    held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
            for r in (recs or []) if isinstance(r, dict)} if st == 200 else {}
    out = []
    for a in _MEMBERS:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide(ref, outcome="APPROVE"):
    """Route (the board must have APPROVED) and decide: a single signature, or the committee's votes. The decision."""
    d = must(*route(ref), f"route {ref}")
    body = {"outcome": outcome, "role": d.get("requiredAuthority"), "rationale": "Theme T fixture: " + outcome}
    if not d.get("committeeMode"):
        return must(*g("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro"), f"decide {ref}")
    out = d
    for m in _members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = g("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        must(st, out, f"committee vote {m} on {ref}")
        if isinstance(out, dict) and out.get("status") == "DECIDED":
            break
    if not (isinstance(out, dict) and out.get("status") == "DECIDED"):
        raise RuntimeError(f"decide {ref}: not DECIDED after the committee's votes: {msg(out)[:300]}")
    return out


def cad_completed(ref):
    """A CAD case for `ref`, every item complied by cad.officer and completed by cad.maker. The case id."""
    cad = must(*g("POST", "/decision/api/cad/cases", {"applicationRef": ref, "counterpartyName": ref, "cpType": "NEW"},
                  actor="cad.officer"), f"CAD case {ref}")
    for it in cad["items"]:
        must(*g("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": f"DMS-{ref}"},
                actor="cad.officer"), f"comply {ref}")
    case_id = cad["cadCase"]["id"]
    must(*g("POST", f"/decision/api/cad/cases/{case_id}/complete", actor="cad.maker"), f"CAD complete {ref}")
    return case_id


RELEASE_BODY = {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                "comment": "Theme T fixture release"}


def build_tree(ref):
    return must(*g("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops"), f"limit tree {ref}")


def limit_release(case_id):
    return g("POST", f"/decision/api/cad/cases/{case_id}/limit-release", RELEASE_BODY, actor="cad.maker")


def drawdown(ref, fref, amount, currency="BHD"):
    """Seed and clear the CPs, request and authorise a drawdown. Its id (release is the caller's act)."""
    g("POST", f"/decision/api/cps/{ref}/seed", actor="credit.ops")
    st, reg = g("GET", f"/decision/api/cps/{ref}")
    for c in (reg or []) if st == 200 and isinstance(reg, list) else []:
        if c.get("mandatory") and c.get("status") == "OPEN":
            g("POST", f"/decision/api/cps/{c['id']}/clear", {"evidenceRef": "DOC-" + str(c.get("code"))},
              actor="cad.maker")
    d = must(*g("POST", f"/decision/api/disbursement/{ref}/request",
                {"facilityRef": fref, "amount": amount, "currency": currency, "purpose": "Theme T tranche"},
                actor="credit.ops"), f"drawdown request {ref}")
    must(*g("POST", f"/decision/api/disbursement/{d['id']}/authorize", {}, actor="credit.officer"),
         f"drawdown authorise {ref}")
    return d["id"]


def release_drawdown(did):
    return g("POST", f"/decision/api/disbursement/{did}/release", actor="treasury.ops")


def upload(svc_prefix, subject_type, subject_ref, text, actor="credit.ops", filename="acceptance.txt"):
    import base64
    return g("POST", f"/{svc_prefix}/api/documents", {"subjectType": subject_type, "subjectRef": subject_ref,
                                                     "filename": filename, "contentType": "text/plain",
                                                     "contentBase64": base64.b64encode(text.encode()).decode()},
             actor=actor)


def db(name):
    return sqlite3.connect(os.path.join(STACK.data_dir, f"{name}.db"), timeout=30)
