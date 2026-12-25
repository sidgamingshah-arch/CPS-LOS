"""Shared fixture for Account Aggregator consents (week U3, lane d).

Every AA fetch now needs a REGISTERED, LIVE consent (`/counterparty/api/aa-consents`), registered under an approved
`CONSENT_RECORD` of the counterparty, while the governed `AA_CONSENT_POLICY/DEFAULT` is in force. The policy ships
ILLUSTRATIVE and OFF, so a suite that fetches AA data turns it on (maker != checker) and puts it back at cleanup.

    import _aa_consent_fixture as AAC
    restore = AAC.enable_policy(cfg)                       # returns a callable that puts the found payload back
    ref = AAC.live_consent(cfg, cp_url, cp_ref, actor="aa.registrar")["reference"]
    ... POST .../AA/fetch {"consentRef": ref}
    restore()

The calls go through `_ai_safety_harness.call(base, method, path, body, actor=)`; nothing here talks to a store.
"""
import datetime as dt
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

POLICY_TYPE = "AA_CONSENT_POLICY"
POLICY_KEY = "DEFAULT"
CONSENTS = "/api/aa-consents"
# The shipped seed's customer-handle shape is `<name>@<aa>`; a suite uses a synthetic one.
CUSTOMER_HANDLE = "synthetic.customer@aa-test"


def _utc_today():
    """Today as the server decides it (UTC, AaConsentState.today()), never the runner's local date."""
    return dt.datetime.now(dt.timezone.utc).date()


def _govern(cfg, mtype, key, payload, maker, checker):
    s, rec = H.call(cfg, "POST", f"/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor=maker)
    if s != 200:
        raise RuntimeError(f"submit {mtype}/{key}: {s} {rec}")
    s, a = H.call(cfg, "POST", f"/api/masters/records/{rec['id']}/approve", actor=checker)
    if s != 200:
        raise RuntimeError(f"approve {mtype}/{key}: {s} {a}")
    return a


def govern(cfg, mtype, key, payload, maker="config.admin", checker="config.checker"):
    """Submit and approve one master record, maker != checker."""
    return _govern(cfg, mtype, key, payload, maker, checker)


def consent_record_payload(cfg, key):
    """The ACTIVE CONSENT_RECORD payload of `key` (for a withdrawal: a new version with `withdrawnAt`)."""
    s, rec = H.call(cfg, "GET", f"/api/masters/CONSENT_RECORD/{key}")
    if s != 200:
        raise RuntimeError(f"read CONSENT_RECORD/{key}: {s} {rec}")
    return rec.get("payload")


def policy(cfg):
    """The ACTIVE AA_CONSENT_POLICY/DEFAULT payload (None when no record is held)."""
    s, rec = H.call(cfg, "GET", f"/api/masters/{POLICY_TYPE}/{POLICY_KEY}")
    return (rec or {}).get("payload") if s == 200 else None


def set_policy(cfg, payload, maker="config.admin", checker="config.checker"):
    return _govern(cfg, POLICY_TYPE, POLICY_KEY, payload, maker, checker)


def enable_policy(cfg, maker="config.admin", checker="config.checker", **overrides):
    """Turn the policy on (the payload found, `active: true`, plus any overrides); maker != checker. Returns a callable
    that restores the payload found (a no-op when it already equals the one in force)."""
    if maker == checker:
        raise ValueError("enable_policy: the maker and the checker are two people")
    found = policy(cfg)
    if found is None:
        raise RuntimeError("enable_policy: no AA_CONSENT_POLICY/DEFAULT record is held")
    on = dict(found, active=True, **overrides)
    if on != found:
        set_policy(cfg, on, maker, checker)

    def restore():
        if policy(cfg) != found:
            set_policy(cfg, found, maker, checker)
    return restore


def consent_record(cfg, key, cp_ref, purpose="CREDIT_APPRAISAL", maker="config.admin", checker="config.checker",
                   given_at=None, categories=("AA_STATEMENTS",), **extra):
    """An approved G3 CONSENT_RECORD of the counterparty for `purpose` (given today unless stated)."""
    payload = {"subjectRef": cp_ref, "subjectName": "Authorised signatory (synthetic)", "subjectType": "AUTHORISED_SIGNATORY",
               "counterpartyRef": cp_ref, "purpose": purpose,
               "givenAt": (given_at or _utc_today()).isoformat(),
               "evidence": {"kind": "ELECTRONIC", "reference": "synthetic Account Aggregator consent artefact"},
               "noticeVersion": "N-TEST-1"}
    if categories is not None:
        payload["dataCategories"] = list(categories)
    payload.update(extra)
    return _govern(cfg, "CONSENT_RECORD", key, payload, maker, checker)


def seed_registrar(cfg, cp_url, key, roles=("CREDIT_OPS",), maker="config.admin", checker="config.checker"):
    """A person holding aa-consent-manage (CREDIT_OPS by default), approved maker != checker, and the counterparty
    service's directory cache dropped so the new actor is read at once."""
    _govern(cfg, "ACTOR_ROLE", key, {"displayName": f"AA consent registrar ({key})", "roles": list(roles)}, maker, checker)
    H.call(cp_url, "POST", "/api/governance/rbac/cache/invalidate", actor=maker)
    return key


def register(cp_url, body, actor):
    return H.call(cp_url, "POST", CONSENTS, body, actor=actor)


def consent_body(cp_ref, record_key, provider="AA_ALPHA", handle=None, fetch_type="PERIODIC", frequency=None,
                 fi_types=("DEPOSIT",), data_from=None, data_to=None, start=None, expiry=None,
                 purpose_code="AA_CREDIT_APPRAISAL", customer=CUSTOMER_HANDLE):
    """A registration body whose range starts thirteen months back and runs to today, so it covers the contract
    stub's twelve-month sample; valid from today for eleven months."""
    today = _utc_today()
    body = {"counterpartyRef": cp_ref, "aaProviderCode": provider,
            "consentHandle": handle or f"AAH-{uuid.uuid4().hex[:12].upper()}", "customerHandle": customer,
            "purposeCode": purpose_code, "fiTypes": list(fi_types),
            "dataFrom": (data_from or _months_back(today, 13)).isoformat(), "dataTo": (data_to or today).isoformat(),
            "consentStart": (start or today).isoformat(),
            "consentExpiry": (expiry or _months_back(today, -11)).isoformat(),
            "fetchType": fetch_type, "consentRecordKey": record_key}
    if fetch_type == "PERIODIC":
        body["frequency"] = frequency or {"unit": "MONTH", "value": 4}
    elif frequency is not None:
        body["frequency"] = frequency
    return body


def live_consent(cfg, cp_url, cp_ref, actor, provider="AA_ALPHA", record_key=None, maker="config.admin",
                 checker="config.checker", **terms):
    """Approve a CONSENT_RECORD for the counterparty and register a live consent under it. Returns the consent view
    (its `reference` is the `consentRef` a fetch sends). The policy must already be in force."""
    key = record_key or f"CNS-AA-{uuid.uuid4().hex[:8].upper()}"
    consent_record(cfg, key, cp_ref, maker=maker, checker=checker)
    s, b = register(cp_url, consent_body(cp_ref, key, provider=provider, **terms), actor)
    if s != 200:
        raise RuntimeError(f"register an AA consent for {cp_ref}: {s} {b}")
    return b


def _months_back(d, n):
    m = d.month - 1 - n
    y = d.year + m // 12
    m = m % 12 + 1
    day = min(d.day, 28)
    return dt.date(y, m, day)
