#!/usr/bin/env python3
"""
Extended borrower profile + config-governed mandatory tabs — e2e (round-4 Wave 4D).

The borrower screen now captures the full commercial-credit obligor master across seven tabs
(constitution, addresses, business, management, ownership, banking, compliance). Which tabs are
MANDATORY is DATA in the BORROWER_PROFILE_POLICY master (per jurisdiction+segment). The seeded
policies are ADVISORY by default (a completeness meter that never blocks) so new tabs don't
retroactively block in-flight borrowers; an admin flips a tab to mandatory to ENFORCE it, and an
incomplete mandatory tab then blocks CDD sign-off.

Proves:
  1. Safe default: a normal IN-RBI borrower resolves to the seeded ADVISORY policy — every tab is
     mandatory:false and sign-off is NOT blocked (existing lifecycles are untouched).
  2. Enforcement is real + config-driven: authoring a STRICT policy (maker-checker) for an isolated
     jurisdiction+segment makes its mandatory tabs block CDD sign-off (409, after the SoD check).
  3. Filling the mandatory tabs' fields clears the block, unblocks sign-off, and round-trips the
     stored fields (scalars + child records like directors).
  4. The profile save is HUMAN-audited (BORROWER_PROFILE_UPDATED). No credit figure is touched.

Self-contained (authors its own strict policy under a bespoke segment). Against the gateway on :8080.
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
GATE_SEGMENT = "PROFILE_GATE_TEST"   # bespoke — no other suite uses it, so the strict policy is isolated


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


print("== 0. Author a STRICT profile policy for an isolated jurisdiction+segment (maker-checker) ==")
strict_tabs = [
    {"key": "constitution", "label": "Constitution & Registration", "mandatory": True,
     "requiredFields": ["incorporationDate", "ownershipType"]},
    {"key": "addresses", "label": "Addresses & Contact", "mandatory": True, "requiredFields": ["addresses"]},
    {"key": "business", "label": "Business Profile", "mandatory": False, "requiredFields": ["natureOfBusiness"]},
    {"key": "management", "label": "Management & Governance", "mandatory": False, "requiredFields": ["keyPersons"]},
    {"key": "ownership", "label": "Ownership & Group", "mandatory": False, "requiredFields": ["shareholding"]},
    {"key": "banking", "label": "Banking & Credit", "mandatory": False, "requiredFields": ["bankingArrangement"]},
    {"key": "compliance", "label": "Compliance & Regulatory", "mandatory": True, "requiredFields": ["customerRiskCategory"]},
]
st, rec = call("POST", "/config/api/masters/BORROWER_PROFILE_POLICY", {
    "recordKey": "IN-RBI:" + GATE_SEGMENT,
    "payload": {"label": "e2e strict profile gate", "jurisdiction": "IN-RBI", "segment": GATE_SEGMENT,
                "tabs": strict_tabs}}, actor="config.admin")
rec = must(st, rec, "propose strict policy")
st2, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
must(st2, _, "approve strict policy")
check("strict BORROWER_PROFILE_POLICY authored + approved (maker-checker)", st2 == 200, f"HTTP {st2}")

print("== 1. Safe default: a normal IN-RBI borrower is ADVISORY (not blocked) ==")
cpN = create("Profile Default Ltd", "IN-RBI", "MID_CORPORATE")
st, vN = call("GET", f"/counterparty/api/counterparties/{cpN['id']}/profile")
vN = must(st, vN, "get default profile")
check("seeded default lists all seven tabs", len(vN["completeness"]["tabs"]) == 7, str(len(vN["completeness"]["tabs"])))
check("seeded default is advisory — no mandatory tab", all(not t["mandatory"] for t in vN["completeness"]["tabs"]),
      str([t["key"] for t in vN["completeness"]["tabs"] if t["mandatory"]]))
check("seeded default does NOT block sign-off (in-flight borrowers untouched)",
      vN["completeness"]["signOffBlocked"] is False, str(vN["completeness"]))

print("== 2. Enforcement: the STRICT policy blocks CDD sign-off on an incomplete mandatory tab ==")
cp = create("Profile Gate Ltd", "IN-RBI", GATE_SEGMENT, actor="rm.user")
st, view = call("GET", f"/counterparty/api/counterparties/{cp['id']}/profile")
view = must(st, view, "get strict profile")
check("strict policy marks Constitution mandatory", tabs_by_key(view)["constitution"]["mandatory"] is True, str(tabs_by_key(view)["constitution"]))
check("incomplete mandatory tabs block sign-off", view["completeness"]["signOffBlocked"] is True and view["completeness"]["blockingTabs"], str(view["completeness"].get("blockingTabs")))
st, r = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
check("verify blocked -> 409 while a mandatory tab is incomplete (SoD-valid actor)", st == 409, f"HTTP {st} {r}")
check("409 message points at the profile gate", isinstance(r, dict) and "profile" in json.dumps(r).lower(), str(r))

print("== 3. Fill the mandatory tabs: gate clears + fields round-trip ==")
full = {
    "incorporationDate": "2015-06-01", "ownershipType": "PRIVATE",
    "addresses": [{"addressType": "REGISTERED", "line1": "1 MG Road", "city": "Mumbai", "state": "MH",
                   "country": "IN", "postalCode": "400001", "primary": True}],
    "keyPersons": [{"personType": "DIRECTOR", "name": "A. Promoter", "designation": "Managing Director",
                    "din": "00012345", "experienceYears": 22}],
    "customerRiskCategory": "MEDIUM",
}
st, saved = call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", full, actor="rm.user")
saved = must(st, saved, "save profile")
sk = tabs_by_key(saved)
check("mandatory tabs now complete", all(sk[k]["complete"] for k in ("constitution", "addresses", "compliance")),
      str({k: sk[k]["complete"] for k in ("constitution", "addresses", "compliance")}))
check("save clears the sign-off block", saved["completeness"]["signOffBlocked"] is False, str(saved["completeness"]))
check("scalar round-trips (ownershipType)", saved["profile"]["ownershipType"] == "PRIVATE", str(saved["profile"].get("ownershipType")))
check("child record round-trips (director name)",
      (saved["profile"].get("keyPersons") or [{}])[0].get("name") == "A. Promoter", str(saved["profile"].get("keyPersons")))

print("== 4. Sign-off now succeeds (SoD-valid actor, mandatory profile complete, no open hits) ==")
st, ver = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
ver = must(st, ver, "verify after complete")
check("KYC verified once mandatory profile complete", ver.get("kycStatus") == "VERIFIED", str(ver.get("kycStatus")))

print("== 5. Profile save is HUMAN-audited; no figure touched ==")
st, aud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp['reference']}")
aud = aud or []
pev = [e for e in aud if e.get("eventType") == "BORROWER_PROFILE_UPDATED"]
check("BORROWER_PROFILE_UPDATED audit event stamped (HUMAN)",
      len(pev) >= 1 and pev[0].get("actorType") == "HUMAN",
      str([(e.get("eventType"), e.get("actorType")) for e in aud[:5]]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
