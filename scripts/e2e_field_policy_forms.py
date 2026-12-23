#!/usr/bin/env python3
"""
FIELD_POLICY on the main lifecycle forms + NOMENCLATURE (the bank's names for terms), through the gateway.

  1. Every form ships a policy that lists its fields with NO rule (behaviour unchanged): the new-deal form
     ORIGINATION_APPLICATION, COUNTERPARTY_ONBOARDING, FACILITY, COLLATERAL and DRAWDOWN_REQUEST, each served by
     its owning service's /api/field-policy/{form}.
  2. A rule a bank authors is ENFORCED by that form's create endpoint, before anything is written: a field the
     policy makes required (statically, or by requiredWhen) is a 400 naming it when blank, and the same
     submission with the field passes the policy (it then meets the endpoint's own rules). Each form's seeded
     policy is restored afterwards (maker-checker both ways).
  3. NOMENCLATURE renames a term once and the server's field-rule refusal names it the bank's way, in the
     occurrence's case; the validator refuses a blank / markup name, a one-sided plural and a term another
     active record already renames; retiring the rename (active: false) restores the shipped name.

Maker / checker: master.maker / master.checker (a master record is approved by a different person).
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
MAKER, CHECKER = "master.maker", "master.checker"
TTL_WAIT = 6.5           # the services cache FIELD_POLICY / NOMENCLATURE for 5 s
SUF = str(int(time.time()))[-6:]
PASS = FAIL = 0


def call(method, path, body=None, actor="rm.user"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            t = r.read().decode()
            return r.status, (json.loads(t) if t else None)
    except urllib.error.HTTPError as e:
        t = e.read().decode()
        try:
            return e.code, (json.loads(t) if t else None)
        except json.JSONDecodeError:
            return e.code, t


def msg(b):
    return str((b or {}).get("message") if isinstance(b, dict) else b)


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:400]}")


def must(st, b, what):
    if st != 200:
        print(f"  ERROR {what}: HTTP {st} {str(b)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return b


def approve(master_type, key, payload, why):
    st, sub = call("POST", f"/config/api/masters/{master_type}",
                   {"recordKey": key, "payload": payload, "comment": why}, actor=MAKER)
    sub = must(st, sub, f"submit {master_type}/{key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor=CHECKER)
    return must(st, ap, f"approve {master_type}/{key}")


def active_payload(master_type, key):
    st, rec = call("GET", f"/config/api/masters/{master_type}/{key}")
    return rec.get("payload") if st == 200 and isinstance(rec, dict) else None


FORMS = {
    "ORIGINATION_APPLICATION": "/origination",
    "COUNTERPARTY_ONBOARDING": "/counterparty",
    "FACILITY": "/origination",
    "COLLATERAL": "/origination",
    "DRAWDOWN_REQUEST": "/decision",
    "INDIVIDUAL": "/counterparty",
}

print("== 1. Every main form ships a field policy (fields listed, no rule) ==")
seeded = {}
for form, svc in FORMS.items():
    st, b = call("GET", f"{svc}/api/field-policy/{form}")
    fields = [f.get("field") for f in ((b or {}).get("fields") or [])] if st == 200 else []
    seeded[form] = active_payload("FIELD_POLICY", form)
    check(f"{form}: served by {svc} with its fields ({len(fields)})", st == 200 and len(fields) >= 2, f"{st} {b}")
for form in ("COUNTERPARTY_ONBOARDING", "FACILITY", "COLLATERAL", "DRAWDOWN_REQUEST"):
    rules = [f for f in ((seeded[form] or {}).get("fields") or [])
             if any(k in f for k in ("required", "requiredWhen", "hidden", "visibleWhen"))]
    check(f"{form}: the shipped policy carries no rule (behaviour unchanged until a bank authors one)", not rules,
          rules)

# fixtures: a counterparty and a deal to add facilities / collateral to
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"FieldPolicy Forge {SUF} Ltd", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
    "sector": "MANUFACTURING", "country": "IN", "listedEntity": False, "regulatedFi": False, "pep": False,
    "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty fixture")
st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 100_000_000, "currency": "INR", "tenorMonths": 60, "purpose": "Capex"}, actor="rm.user")
ref = must(st, app, "deal fixture")["reference"]


def onboarding(sector):
    body = {"legalName": f"FieldPolicy Mill {SUF}-{time.time_ns() % 100000} Ltd", "jurisdiction": "IN-RBI",
            "segment": "MID_CORPORATE", "country": "IN", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}
    if sector:
        body["sector"] = sector
    return call("POST", "/counterparty/api/counterparties", body, actor="rm.user")


def facility(purpose):
    body = {"facilityType": "WORKING_CAPITAL", "amount": 20_000_000, "currency": "INR", "tenorMonths": 12}
    if purpose:
        body["purpose"] = purpose
    return call("POST", f"/origination/api/applications/{ref}/facilities", body, actor="rm.user")


def collateral(location):
    body = {"collateralType": "RECEIVABLES", "description": "Receivables pool", "marketValue": 50_000_000,
            "haircut": 0.5, "perfectionStatus": "IN_PROGRESS"}
    if location:
        body["location"] = location
    return call("POST", f"/origination/api/applications/{ref}/collaterals", body, actor="analyst.user")


def drawdown(narrative):
    body = {"facilityRef": "FAC-NONE", "amount": 1_000_000, "currency": "INR", "purpose": "Tranche"}
    if narrative:
        body["narrative"] = narrative
    return call("POST", f"/decision/api/disbursement/{ref}/request", body, actor="credit.ops")


CASES = [
    # form, field, its label, a submit with / without the field
    ("COUNTERPARTY_ONBOARDING", "sector", "Sector", lambda v: onboarding("MANUFACTURING" if v else None)),
    ("FACILITY", "purpose", "Purpose", lambda v: facility("Stock build-up" if v else None)),
    ("COLLATERAL", "location", "Location", lambda v: collateral("Pune" if v else None)),
    ("DRAWDOWN_REQUEST", "narrative", "Narrative", lambda v: drawdown("First tranche" if v else None)),
]

print("\n== 2. An authored rule is enforced by the form's create endpoint, before anything is written ==")
try:
    for form, field, label, submit in CASES:
        base = json.loads(json.dumps(seeded[form] or {"fields": []}))
        for f in base.get("fields") or []:
            if f.get("field") == field:
                f.update({"label": label, "required": True})
        approve("FIELD_POLICY", form, base, f"e2e: make {field} required on {form}")
    time.sleep(TTL_WAIT)
    for form, field, label, submit in CASES:
        st, b = submit(False)
        check(f"{form}: without {field} -> 400 naming '{label} is required' (the policy, before the endpoint)",
              st == 400 and f"Field policy [{form}]" in msg(b) and f"{label} is required" in msg(b), f"{st} {msg(b)}")
        st, b = submit(True)
        check(f"{form}: with {field} the policy passes (no field-policy refusal; the endpoint's own rules then apply)",
              "Field policy [" not in msg(b), f"{st} {msg(b)}")

    print("\n== 3. NOMENCLATURE renames a term once; the field-rule refusal uses the bank's name ==")
    nk = f"e2e-location-{SUF}"
    for bad, why in (({"term": "", "label": "x"}, "a blank term"),
                     ({"term": "Location", "label": "<b>x</b>"}, "markup in the name"),
                     ({"term": "Location", "label": "Site", "termPlural": "Locations"}, "a one-sided plural")):
        st, r = call("POST", "/config/api/masters/NOMENCLATURE", {"recordKey": f"{nk}-bad", "payload": bad},
                     actor=MAKER)
        check(f"the validator refuses {why} (400)", st == 400, f"{st} {msg(r)}")
    approve("NOMENCLATURE", nk, {"term": "Location", "label": "Asset location"}, "e2e: rename Location")
    st, r = call("POST", "/config/api/masters/NOMENCLATURE",
                 {"recordKey": f"{nk}-dup", "payload": {"term": "location", "label": "Place"}}, actor=MAKER)
    check("a term another active record already renames is refused (400 naming that record)",
          st == 400 and nk in msg(r), f"{st} {msg(r)}")
    time.sleep(TTL_WAIT)
    st, b = collateral(None)
    check("the COLLATERAL refusal now names the field the bank's way: 'Asset location is required'",
          st == 400 and "Asset location is required" in msg(b), f"{st} {msg(b)}")
    approve("NOMENCLATURE", nk, {"term": "Location", "label": "Asset location", "active": False},
            "e2e: retire the rename")
    time.sleep(TTL_WAIT)
    st, b = collateral(None)
    check("retired (active: false), the shipped name is back: 'Location is required'",
          st == 400 and "Location is required" in msg(b) and "Asset location" not in msg(b), f"{st} {msg(b)}")
finally:
    print("\n== 4. Restore every form's shipped policy ==")
    for form, *_ in CASES:
        if seeded.get(form) is not None:
            approve("FIELD_POLICY", form, seeded[form], "e2e: restore the shipped policy")
    time.sleep(TTL_WAIT)
    for form, field, label, submit in CASES:
        st, b = submit(False)
        check(f"{form}: restored — the field is optional again (no field-policy refusal)",
              "Field policy [" not in msg(b), f"{st} {msg(b)}")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
