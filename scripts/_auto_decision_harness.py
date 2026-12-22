#!/usr/bin/env python3
"""
BDB week 3, lane b — the shared automated-decision e2e harness (H.3 APPROVE_AND_DECLINE, H.7 quote, and lane a's
channel suites, which import it inside try/except).

Built on `_knowledge_harness`; everything goes through the gateway and no port is bound. It works on a stack where
APPROVE_AND_DECLINE is still behind its activation fence too: `activate_policy("APPROVE_AND_DECLINE")` then raises
`PolicyRefused(409, "AUTO_APPROVAL_NOT_ENABLED: …")`, and SHADOW / DECLINE_ONLY work as before.

The API is FIXED (listed in docs/handoff/w3-lane-b.md); add to it, never change a signature:

  policy(mode, schemes=None, **over)                      -> an AUTO_DECISION_POLICY payload
  scheme(code=SCHEME, approve=True, caps=None, conditions=None, decline_pd=None, **over) -> one scheme
  activate_policy(mode, payload=None, jurisdiction="IN-RBI") -> the ACTIVE pack (dict)
  make_ready_deal(tag, scheme=SCHEME, amount=None)        -> application reference
  probe_thresholds(ref)                                    -> {"pd", "grade", "ratios", "amount", "tenorMonths"}
  figures(ref)                                             -> rating / pricing / capital / spread, canonical JSON
  with_eligibility_policy(scheme=SCHEME, rules=None)       -> the ELIGIBILITY_POLICY record key
  retire_eligibility(key)                                  -> None (safe in finally)
  restore_off(jurisdiction="IN-RBI")                       -> the dual-signed OFF head (safe in finally)

The scheme code and the pack code are suite-only (suffixed with the run's SUF), and the ELIGIBILITY_POLICY is
scheme-scoped, so nothing here touches another suite's deals.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, must, msg, SUF, canon  # noqa: E402

JUR = "IN-RBI"
SCHEME = f"WB{SUF}"
CODE = f"w3b_auto_{SUF}"
AUTHOR = "policy.author.w3b"
POLICY_SIGNER = "policy.betty"
MRM_SIGNER = "modelrisk.carol"
RM = "rm.user"

# Every evidence item an approving scheme must list (AutoDecisionPolicyValidator.EVIDENCE).
EVIDENCE = ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear", "pricingOfRecord",
            "eligibilityPassed", "noOpenEws", "noNormBreach", "pricingAccepted", "noDeviations"]
DECLINE_EVIDENCE = ["spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"]

_ACTORS = [False]
_ELIG_KEYS = []


class PolicyRefused(Exception):
    """config-service refused a draft or a sign-off of the policy (status, message)."""

    def __init__(self, status, message):
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message


def _actors():
    if _ACTORS[0]:
        return
    H.seed_actor(AUTHOR, "W3 lane b policy author", ["CREDIT_POLICY_AUTHOR"])
    H.invalidate_rbac()
    _ACTORS[0] = True


# ---------------------------------------------------------------- payloads

def scheme(code=None, approve=True, caps=None, conditions=None, decline_pd=None, **over):
    """One scheme in scope for SME term loans in INR. `decline_pd` None = a decline rule that never holds (PD > 1)."""
    code = code or SCHEME
    s = {
        "code": code, "label": f"W3 lane b scheme {code}", "scope": {"segments": ["SME"]},
        "currency": "INR", "maxAmount": 100_000_000,
        "requiredEvidence": list(EVIDENCE) if approve else list(DECLINE_EVIDENCE),
        "declineWhen": [{"id": "PD_ABOVE", "label": "PD above appetite", "fact": "rating.pd", "op": "GT",
                         "value": 1.0 if decline_pd is None else decline_pd, "reasonCode": "DR_PD_ABOVE_APPETITE"}],
    }
    if approve:
        s["approveWhen"] = [{"id": "PD_WITHIN", "label": "PD within appetite", "fact": "rating.pd", "op": "LTE",
                             "value": 1.0}]
        s["approveCaps"] = caps if caps is not None else {"maxAmount": 100_000_000, "maxTenorMonths": 120,
                                                          "maxPd": 1.0, "maxAuthority": "CRO"}
        if conditions is not None:
            s["standardConditions"] = conditions
    s.update(over)
    return s


def policy(mode, schemes=None, **over):
    """An AUTO_DECISION_POLICY payload. APPROVE_AND_DECLINE samples AUTO_APPROVE at the owner's 10 %."""
    p = {"mode": mode, "qaSampleRate": 0.10, "appealWindowDays": 15, "overrideWindowDays": 15, "illustrative": True,
         "qaSampleOutcomes": ["AUTO_DECLINE", "AUTO_APPROVE"] if mode == "APPROVE_AND_DECLINE" else ["AUTO_DECLINE"],
         "schemes": schemes if schemes is not None else [scheme(approve=(mode == "APPROVE_AND_DECLINE"))]}
    p.update(over)
    return p


# ---------------------------------------------------------------- activation

def draft(payload, jurisdiction=JUR, code=CODE, actor=AUTHOR):
    return call("POST", "/config/api/rulepacks", {"jurisdiction": jurisdiction, "type": "AUTO_DECISION_POLICY",
                                                 "code": code, "payload": payload, "effectiveFrom": "2026-01-01",
                                                 "rationale": "w3 lane b e2e"}, actor=actor)


def active_pack(jurisdiction=JUR):
    st, p = call("GET", f"/config/api/rulepacks?jurisdiction={jurisdiction}&type=AUTO_DECISION_POLICY")
    return p if st == 200 and isinstance(p, dict) else {}


def _sign(pack_id, control, actor):
    st, b = call("POST", f"/config/api/rulepacks/{pack_id}/signoff?control={control}", actor=actor)
    if st != 200:
        raise PolicyRefused(st, msg(b))
    return b


def _line_ran_decline_only(jurisdiction, codes):
    st, rows = call("GET", f"/config/api/rulepacks/history?jurisdiction={jurisdiction}&type=AUTO_DECISION_POLICY")
    if st != 200 or not isinstance(rows, list):
        return False
    ran = set()
    for r in rows:
        p = r.get("payload") or {}
        if (r.get("code") == CODE and r.get("policySignedOffBy") and r.get("modelRiskSignedOffBy")
                and str(p.get("mode")).upper() == "DECLINE_ONLY"):
            ran.update(s.get("code") for s in p.get("schemes") or [])
    return set(codes) <= ran


def activate_policy(mode, payload=None, jurisdiction=JUR):
    """Draft (author), policy sign, preview-ack + model-risk sign (a different person). The author is neither signer,
    all three are persons. APPROVE_AND_DECLINE first activates a DECLINE_ONLY version of the same schemes when the
    line holds none (owner decision 1). Raises PolicyRefused when config refuses."""
    _actors()
    payload = payload if payload is not None else policy(mode)
    payload = dict(payload, mode=mode)
    if mode == "APPROVE_AND_DECLINE":
        codes = [s.get("code") for s in payload.get("schemes") or [] if s.get("approveWhen")]
        if not _line_ran_decline_only(jurisdiction, codes):
            declining = [dict(s, requiredEvidence=list(s.get("requiredEvidence") or DECLINE_EVIDENCE))
                         for s in payload.get("schemes") or []]
            for s in declining:
                s.pop("approveCaps", None)
                s.pop("standardConditions", None)
            activate_policy("DECLINE_ONLY", policy("DECLINE_ONLY", schemes=declining), jurisdiction)
    st, d = draft(payload, jurisdiction)
    if st != 200:
        raise PolicyRefused(st, msg(d))
    _sign(d["id"], "policy", POLICY_SIGNER)
    if mode not in ("OFF", "SHADOW"):
        st, b = call("POST", f"/config/api/rulepacks/{d['id']}/preview-ack", actor=MRM_SIGNER, timeout=300)
        if st != 200:
            raise PolicyRefused(st, msg(b))
    return _sign(d["id"], "model-risk", MRM_SIGNER)


def restore_off(jurisdiction=JUR):
    """A dual-signed OFF head for the jurisdiction (safe in finally: never raises)."""
    try:
        return activate_policy("OFF", policy("OFF", schemes=[scheme(approve=False)]), jurisdiction)
    except Exception as e:  # noqa: BLE001
        print(f"  WARN  could not restore the AUTO_DECISION_POLICY of {jurisdiction} to OFF: {e}", flush=True)
        return None


# ---------------------------------------------------------------- deals

def make_ready_deal(tag, scheme=None, amount=None, tenor=36, rm=RM, accept_price=True):
    """A deal every approval evidence item holds for: KYC verified, screening clear, the spread confirmed by a second
    person, the rating confirmed, capital + pricing run and the price of record accepted by the RM."""
    _actors()
    amount = amount or 50_000_000
    cp = H.make_cp(tag, rm, segment="SME")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": JUR, "segment": "SME", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": "INR", "tenorMonths": tenor, "purpose": "Capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True, "scheme": scheme or SCHEME}, actor=rm),
        f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": H.periods()}, actor="analyst.user"),
         f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm spread {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"confirm rating {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor=rm), f"pricing {tag}")
    if accept_price:
        must(*call("POST", f"/risk/api/risk/{ref}/pricing/accept", {}, actor=rm), f"accept price {tag}")
    return ref


def probe_thresholds(ref):
    """The deal's own confirmed figures, read FIRST, from which a suite takes every threshold (never a constant)."""
    rs = must(*call("GET", f"/risk/api/risk/{ref}"), f"risk {ref}")
    rating = rs.get("rating") or {}
    _, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
    ci = ci if isinstance(ci, dict) else {}
    return {"pd": rating.get("pd"), "grade": rating.get("finalGrade"), "ratios": ci.get("ratios") or {},
            "amount": ci.get("requestedAmount"), "tenorMonths": ci.get("tenorMonths")}


def figures(ref):
    """Rating, pricing, capital and spread of record, as canonical JSON, for byte-identical comparisons."""
    f = H.figures_of_record(ref)
    out = {k: f[k] for k in ("rating", "pricing", "capital")}
    _, sp = call("GET", f"/origination/api/applications/{ref}/spread/versions")
    out["spread"] = canon([(v.get("versionNo"), v.get("confirmed"), v.get("confirmedBy")) for v in sp]
                          if isinstance(sp, list) else sp)
    return out


# ---------------------------------------------------------------- eligibility

def with_eligibility_policy(scheme=None, rules=None, key=None):
    """An ACTIVE, scheme-scoped ELIGIBILITY_POLICY (maker-checker). Default: one HARD rule every deal passes."""
    key = key or f"W3B_ELIG_{SUF}_{len(_ELIG_KEYS)}"
    payload = {"label": "W3 lane b eligibility", "priority": 1, "scope": {"schemes": [scheme or SCHEME]},
               "rules": rules or [{"id": "MAX_AMOUNT", "label": "Within 10bn", "severity": "HARD",
                                   "fact": "requestedAmount", "op": "LTE", "value": 10_000_000_000,
                                   "reasonCode": "DR_ELIGIBILITY"}],
               "illustrative": True, "active": True}
    rec = must(*call("POST", "/config/api/masters/ELIGIBILITY_POLICY", {"recordKey": key, "jurisdiction": JUR,
                                                                       "payload": payload}, actor="config.admin"),
               f"submit ELIGIBILITY_POLICY {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve ELIGIBILITY_POLICY {key}")
    _ELIG_KEYS.append((key, payload))
    return key


def retire_eligibility(key):
    """A new INACTIVE version of the record (safe in finally: never raises)."""
    try:
        payload = next((p for k, p in _ELIG_KEYS if k == key), None)
        if payload is None:
            return
        rec = must(*call("POST", "/config/api/masters/ELIGIBILITY_POLICY",
                         {"recordKey": key, "jurisdiction": JUR, "payload": dict(payload, active=False)},
                         actor="config.admin"), f"retire ELIGIBILITY_POLICY {key}")
        must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
             f"approve retirement {key}")
    except Exception as e:  # noqa: BLE001
        print(f"  WARN  could not retire ELIGIBILITY_POLICY {key}: {e}", flush=True)
