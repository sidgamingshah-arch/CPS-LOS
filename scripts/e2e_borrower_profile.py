#!/usr/bin/env python3
"""
Extended borrower profile + FIELD-LEVEL config-governed gate — e2e (round-4 Wave 4E).

The obligor master spans seven tabs (constitution, addresses, business, management, ownership,
banking, compliance). The BORROWER_PROFILE_POLICY master carries FIELD-LEVEL overrides
(fields:[{key,mandatory,hidden}]) per jurisdiction+segment: mandatory HARD-GATES CDD sign-off,
hidden removes the field from the screen. All admin-editable (maker-checker).

Proves:
  1. Seeded IN-RBI is a curated-minimal HARD gate: a fresh IN-RBI borrower reports its mandatory
     fields (incorporationDate, ownershipType, customerRiskCategory) incomplete and sign-off blocked;
     the resolved policy is returned so the screen can render per policy.
  2. CDD sign-off is refused (409, after the SoD check) while a mandatory field is empty.
  3. Filling the mandatory fields clears the block, unblocks sign-off, and round-trips scalars + child
     records (directors).
  4. FIELD-LEVEL admin control is real: authoring a policy (maker-checker) that HIDES one field and
     marks another mandatory is reflected in the resolved policy + the gate — pure config, no code.
  5. The profile save is HUMAN-audited (BORROWER_PROFILE_UPDATED). No credit figure is touched.

Self-contained. Against the gateway on :8080.
"""
import json
import sys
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
        with urllib.request.urlopen(req, timeout=40) as r:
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


def must(st, b, label, ok=(200, 201)):
    if st not in ok:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def create(name, jurisdiction, segment, actor="rm.user"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "jurisdiction": jurisdiction, "segment": segment,
        "sector": "MANUFACTURING", "country": jurisdiction.split("-")[0]}, actor=actor)
    return must(st, cp, f"create {name}")


def tabs_by_key(view):
    return {t["key"]: t for t in (view.get("completeness", {}).get("tabs") or [])}


def policy_field(view, tabkey, fieldkey):
    for t in (view.get("policy", {}).get("tabs") or []):
        if t.get("key") == tabkey:
            for f in (t.get("fields") or []):
                if f.get("key") == fieldkey:
                    return f
    return None


print("== 1. Seeded IN-RBI is a curated-minimal HARD gate + resolves a policy ==")
cp = create("Profile Gate Ltd", "IN-RBI", "MID_CORPORATE", actor="rm.user")
st, view = call("GET", f"/counterparty/api/counterparties/{cp['id']}/profile")
view = must(st, view, "get profile")
check("resolved policy returned for per-field rendering", isinstance(view.get("policy"), dict) and view["policy"].get("tabs"), str(view.get("policy"))[:120])
check("Constitution + Compliance are mandatory (field-level curated gate)",
      tabs_by_key(view)["constitution"]["mandatory"] is True and tabs_by_key(view)["compliance"]["mandatory"] is True,
      str({k: tabs_by_key(view)[k]["mandatory"] for k in ("constitution", "compliance")}))
check("incorporationDate is a required field on Constitution", "incorporationDate" in (tabs_by_key(view)["constitution"]["missing"]),
      str(tabs_by_key(view)["constitution"]["missing"]))
check("sign-off blocked by the incomplete mandatory fields",
      view["completeness"]["signOffBlocked"] is True and view["completeness"]["blockingTabs"], str(view["completeness"].get("blockingTabs")))

print("== 2. CDD sign-off refused while a mandatory field is empty (SoD-valid actor) ==")
st, r = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
check("verify blocked -> 409 while a mandatory field incomplete", st == 409, f"HTTP {st} {r}")
check("409 message points at the profile gate", isinstance(r, dict) and "profile" in json.dumps(r).lower(), str(r))

print("== 3. Fill the mandatory fields: gate clears + fields round-trip ==")
full = {
    "incorporationDate": "2015-06-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM",
    "keyPersons": [{"personType": "DIRECTOR", "name": "A. Promoter", "designation": "Managing Director",
                    "din": "00012345", "experienceYears": 22}],
}
st, saved = call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", full, actor="rm.user")
saved = must(st, saved, "save profile")
check("save clears the sign-off block", saved["completeness"]["signOffBlocked"] is False, str(saved["completeness"]))
check("mandatory tabs now complete",
      tabs_by_key(saved)["constitution"]["complete"] and tabs_by_key(saved)["compliance"]["complete"],
      str({k: tabs_by_key(saved)[k]["complete"] for k in ("constitution", "compliance")}))
check("scalar round-trips (ownershipType)", saved["profile"]["ownershipType"] == "PRIVATE", str(saved["profile"].get("ownershipType")))
check("child record round-trips (director name)",
      (saved["profile"].get("keyPersons") or [{}])[0].get("name") == "A. Promoter", str(saved["profile"].get("keyPersons")))

print("== 4. Sign-off now succeeds (SoD-valid actor, mandatory fields complete, no open hits) ==")
st, ver = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
ver = must(st, ver, "verify after complete")
check("KYC verified once mandatory fields complete", ver.get("kycStatus") == "VERIFIED", str(ver.get("kycStatus")))

print("== 5. FIELD-LEVEL admin control: author a policy that HIDES + requires specific fields ==")
cfg_tabs = [
    {"key": "constitution", "label": "Constitution & Registration",
     "fields": [{"key": "tan", "mandatory": True, "hidden": False},
                {"key": "swiftBic", "mandatory": False, "hidden": True}]},
    {"key": "addresses", "label": "Addresses & Contact", "fields": []},
    {"key": "business", "label": "Business Profile", "fields": []},
    {"key": "management", "label": "Management & Governance", "fields": []},
    {"key": "ownership", "label": "Ownership & Group", "fields": []},
    {"key": "banking", "label": "Banking & Credit", "fields": []},
    {"key": "compliance", "label": "Compliance & Regulatory", "fields": []},
]
st, rec = call("POST", "/config/api/masters/BORROWER_PROFILE_POLICY", {
    "recordKey": "IN-RBI:PROFILE_CFG_TEST",
    "payload": {"label": "e2e field-level config", "jurisdiction": "IN-RBI", "segment": "PROFILE_CFG_TEST",
                "tabs": cfg_tabs}}, actor="config.admin")
rec = must(st, rec, "propose field-level policy")
st2, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
must(st2, _, "approve field-level policy")
cpc = create("Profile Cfg Ltd", "IN-RBI", "PROFILE_CFG_TEST", actor="rm.user")
st, vc = call("GET", f"/counterparty/api/counterparties/{cpc['id']}/profile")
vc = must(st, vc, "get cfg profile")
check("admin-hidden field reflected in resolved policy (swiftBic hidden)",
      (policy_field(vc, "constitution", "swiftBic") or {}).get("hidden") is True, str(policy_field(vc, "constitution", "swiftBic")))
check("admin-mandatory field reflected + gates (tan mandatory)",
      (policy_field(vc, "constitution", "tan") or {}).get("mandatory") is True
      and "tan" in tabs_by_key(vc)["constitution"]["missing"], str(tabs_by_key(vc)["constitution"]))
check("field-level mandatory blocks sign-off", vc["completeness"]["signOffBlocked"] is True, str(vc["completeness"]))

print("== 6. Profile save is HUMAN-audited; no figure touched ==")
st, aud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp['reference']}")
aud = aud or []
pev = [e for e in aud if e.get("eventType") == "BORROWER_PROFILE_UPDATED"]
check("BORROWER_PROFILE_UPDATED audit event stamped (HUMAN)",
      len(pev) >= 1 and pev[0].get("actorType") == "HUMAN",
      str([(e.get("eventType"), e.get("actorType")) for e in aud[:5]]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
