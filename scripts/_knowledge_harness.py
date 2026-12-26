#!/usr/bin/env python3
"""
Shared harness for the knowledge-feature suites (roadmap F2–F4):
  scripts/e2e_decision_memory.py       (F2 decision memory)
  scripts/e2e_company_intelligence.py  (F3 company and industry intelligence)
  scripts/e2e_rm_opportunities.py      (F4 book-level RM next-best-action)

Gateway-driven, in the style of scripts/e2e_rm_reassignment.py: every call goes through HELIX_GATEWAY (default
http://localhost:8080, the integrated stack), every write names its X-Actor, and every identity a suite needs is
seeded through the governed ACTOR_ROLE master (maker-checker). Each suite makes its own counterparties and deals
with a unique suffix, so it can run on a shared book.

`--private` boots a PRIVATE stack instead — config, counterparty, origination, risk, decision, limit, workflow,
portfolio and a gateway on OS-assigned ports over a temp HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C
`Stack` harness), with a SCRIPTED OpenAI-compatible provider in this process that answers the two knowledge
capabilities (decision-memory-answer, company-intel) by shape. In that mode a suite also drives the provider
(cited / uncited / wrongfigure / abstain) and asserts the citation rule on a real draft. It never touches the shared
stack. Importing this module starts nothing.
"""
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:10]
PASS, FAIL = [0], [0]


def set_gateway(url):
    global GW
    GW = url


def call(method, path, body=None, actor="rm.user", timeout=120):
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
        except ValueError:
            return e.code, txt
    except Exception as e:  # noqa: BLE001 — an unreachable gateway is a 0 status the suite reports
        return 0, {"error": str(e)}


def check(name, cond, detail=""):
    if cond:
        PASS[0] += 1
        print(f"  PASS  {name}", flush=True)
    else:
        FAIL[0] += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}", flush=True)
    return bool(cond)


class Abort(Exception):
    pass


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}", flush=True)
        raise Abort(label)
    return b


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)
    return str(b)


def q(s):
    return urllib.parse.quote(str(s), safe="")


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


# ---------------------------------------------------------------- identities

def seed_actor(key, display, roles):
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": key, "jurisdiction": None, "payload": {"displayName": display, "roles": roles}},
                   actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), f"approve ACTOR_ROLE {key}")


def invalidate_rbac():
    for svc in ("counterparty", "origination", "risk", "decision", "limit", "workflow", "portfolio"):
        call("POST", f"/{svc}/api/governance/rbac/cache/invalidate", actor="config.admin")


# ---------------------------------------------------------------- fixtures

def _line(v):
    return {"value": v, "sourceDocument": "manually_keyed_by_analyst", "sourcePage": "n/a", "coordinates": "n/a",
            "confidence": 1.0}


def periods(scale=1.0):
    def p(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
        vals = dict(REVENUE=rev, COGS=cogs, OPERATING_EXPENSES=opex, DEPRECIATION=dep, INTEREST_EXPENSE=intexp, TAX=tax,
                    TOTAL_ASSETS=ta, CURRENT_ASSETS=ca, CASH=cash, CURRENT_LIABILITIES=cl, SHORT_TERM_DEBT=std,
                    LONG_TERM_DEBT=ltd, CURRENT_PORTION_LTD=cpltd, NET_WORTH=nw, CFO=cfo)
        return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {k: _line(round(v * scale)) for k, v in vals.items()}}
    return [p("FY2024", 5e9, 3.2e9, 0.9e9, 0.2e9, 0.15e9, 0.12e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 0.2e9, 2.8e9, 0.7e9),
            p("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.18e9, 0.16e9, 0.10e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 0.2e9, 2.5e9, 0.6e9)]


def make_cp(tag, rm, sector="STEEL", segment="MID_CORPORATE", profile=None, kyc=True):
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"KN{tag[:6].upper()}{SUF}",
            "jurisdiction": "IN-RBI", "segment": segment, "sector": sector, "country": "IN", "listedEntity": False,
            "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False, "rmId": rm}
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")
    prof = {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}
    prof.update(profile or {})
    must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", prof, actor=rm), f"profile {tag}")
    if kyc:
        call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def make_deal(cp, amount=50_000_000, tenor=60, rated=True, collateral=None, rm="rm.user"):
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": cp.get("segment", "MID_CORPORATE"), "facilityType": "TERM_LOAN",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": tenor, "purpose": "Capex",
        "collateralType": "PROPERTY", "collateralValue": int(amount * 0.8), "secured": True}, actor=rm), "create application")
    ref = app["reference"]
    if collateral:
        must(*call("POST", f"/origination/api/applications/{ref}/collaterals", collateral, actor="analyst.user"), f"collateral {ref}")
    if rated:
        must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": periods()}, actor="analyst.user"), f"spread {ref}")
        must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm spread {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {ref}")
        must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")
    return ref


_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def _committee_members(authority, router, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or []) for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def route_and_decide(ref, outcome, rationale, conditions=None, router="credit.ops"):
    """Route the deal per DoA and decide it the way the routing requires (one decider, or a committee quorum)."""
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor=router), f"route {ref}")
    body = {"outcome": outcome, "role": d.get("requiredAuthority"), "rationale": rationale, "conditions": conditions or []}
    if not d.get("committeeMode"):
        out = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="cro"), f"decide {ref}")
    else:
        out = d
        for m in _committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
            st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
            if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
                break
    if not (isinstance(out, dict) and out.get("status") == "DECIDED"):
        raise Abort(f"decide {ref}: {str(out)[:300]}")
    return out


def figures_of_record(ref):
    """The deterministic figures and statuses a knowledge feature must never move, as canonical JSON."""
    out = {}
    _, rs = call("GET", f"/risk/api/risk/{ref}")
    rs = rs if isinstance(rs, dict) else {}
    rating, pricing, capital = rs.get("rating") or {}, rs.get("pricing") or {}, rs.get("capital") or {}
    out["rating"] = canon({k: rating.get(k) for k in ("finalGrade", "modelGrade", "pd", "lgd", "ead", "overridden", "confirmed")})
    out["pricing"] = canon({k: pricing.get(k) for k in ("recommendedRate", "raroc", "expectedLoss", "hurdleRaroc", "belowHurdle")})
    out["capital"] = canon({k: capital.get(k) for k in ("rwa", "capitalRequired")})
    _, app = call("GET", f"/origination/api/applications/{ref}")
    out["applicationStatus"] = (app or {}).get("status") if isinstance(app, dict) else None
    _, hist = call("GET", f"/decision/api/decisions/{ref}/history")
    out["decisions"] = canon(hist)
    _, covs = call("GET", f"/decision/api/decisions/{ref}/covenants")
    out["covenants"] = canon(covs)
    _, props = call("GET", f"/decision/api/decisions/{ref}/credit-proposal/versions")
    out["proposals"] = canon([(p.get("version"), p.get("signedOffBy")) for p in props] if isinstance(props, list) else props)
    _, nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={q(ref)}")
    out["limits"] = canon(nodes)
    return out


def audit(svc, subject_type, subject_id):
    _, arr = call("GET", f"/{svc}/api/audit/subject?type={q(subject_type)}&id={q(subject_id)}")
    return arr if isinstance(arr, list) else []


def summary(name):
    print(f"\n== {name}: {PASS[0]} passed, {FAIL[0]} failed ==", flush=True)
    return 1 if FAIL[0] else 0


# ---------------------------------------------------------------- the private stack (--private)

PASSAGE = re.compile(r"\[P(\d+)\]\n<document source=\"([^\"]*)\">\n(.*?)\n</document>", re.S)
SAFE = re.compile(r"(?i)(approv|sanction|grade|kyc|status|ignore|role|send )")


def knowledge_provider():
    """A scripted provider answering decision-memory-answer and company-intel by shape."""
    import _ai_safety_harness as H

    class Provider(H.ScriptedProvider):
        def answer(self, shape, cap, system, user):
            if cap not in ("decision-memory-answer", "company-intel"):
                return super().answer(shape, cap, system, user)
            found = [(int(n), text) for n, _label, text in PASSAGE.findall(user or "")]
            pick = None
            for n, text in found:
                for s in re.split(r"(?<=[.!?])\s+", text.strip()):
                    if s and not SAFE.search(s):
                        pick = (n, s.rstrip("."))
                        break
                if pick:
                    break
            if shape.startswith("cite_label:"):
                # cite the first safe sentence of the passage whose fence label names the given text (U3 lane c)
                want = shape.split(":", 1)[1]
                for n, label, text in PASSAGE.findall(user or ""):
                    if want in label:
                        for s in re.split(r"(?<=[.!?])\s+", text.strip()):
                            if s and not SAFE.search(s):
                                return f"{s.rstrip('.')} [P{int(n)}]."
                return "ABSTAIN(MISSING_INFORMATION): no passage carries that label"
            if shape == "cited":
                return f"{pick[1]} [P{pick[0]}]." if pick else "ABSTAIN(MISSING_INFORMATION): nothing citable"
            if shape == "uncited":
                return f"{pick[1]}." if pick else "No citation here."
            if shape == "badcite":
                return f"{pick[1] if pick else 'A sentence'} [P42]."
            if shape == "wrongfigure":
                return "The recorded figure was 987654321 [P1]."
            if shape == "abstain":
                return "ABSTAIN(MISSING_INFORMATION): the passages do not answer it"
            return super().answer(shape, cap, system, user)

    return Provider()


def private_stack(label, with_provider=True):
    """Boot the private stack + gateway, with a scripted provider (or `provider: none`); returns (stack, provider)."""
    import _ai_safety_harness as H
    provider = knowledge_provider() if with_provider else None
    env = {}
    if provider:
        provider.set("cited")
        env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": provider.base, "HELIX_LLM_API_KEY": "unused-scripted"}
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "limit", "workflow", "portfolio", "gateway"], env, label)
    stack.start()
    set_gateway(stack.url("gateway"))
    return stack, provider


def main_with(name, run):
    """Run a suite against HELIX_GATEWAY, or against its own private stack with --private (a scripted provider) or
    --private-none (provider none, as a stack with no model configured)."""
    stack = provider = None
    code = 1
    try:
        if "--private" in sys.argv or "--private-none" in sys.argv:
            stack, provider = private_stack(name, with_provider="--private" in sys.argv)
        mode = " (private stack, scripted provider)" if provider else " (private stack, provider none)" if stack else ""
        print(f"== {name}: gateway {GW}{mode} ==", flush=True)
        run(provider)
    except Abort:
        check("the suite ran to completion", False, "aborted on a setup step (see ERROR above)")
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        code = summary(name)
        if stack:
            stack.stop()
        if provider:
            provider.stop()
    sys.exit(code)
