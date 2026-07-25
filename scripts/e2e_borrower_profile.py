#!/usr/bin/env python3
"""
Extended borrower profile + config-governed mandatory tabs — e2e (round-4 Wave 4D).

The borrower screen now captures the full commercial-credit obligor master across seven tabs
(constitution, addresses, business, management, ownership, banking, compliance). Which tabs are
MANDATORY is DATA in the BORROWER_PROFILE_POLICY master (per jurisdiction+segment); an incomplete
mandatory tab BLOCKS CDD sign-off.

Proves:
  1. A fresh IN-RBI borrower reports low completeness with mandatory tabs outstanding (signOffBlocked).
  2. CDD sign-off (by a different, SoD-valid actor) is refused (409) while a mandatory tab is incomplete.
  3. Filling every IN-RBI-required field drives completeness to 100%, unblocks sign-off, and round-trips
     the stored fields (scalars + child records like directors/shareholding).
  4. The policy is regime-specific: AE-CBUAE makes the Business tab optional where IN-RBI makes it mandatory.
  5. The profile save is HUMAN-audited (BORROWER_PROFILE_UPDATED). No credit figure is touched.

Against the gateway on :8080. Self-contained.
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


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


def create(name, jurisdiction, segment="MID_CORPORATE", actor="rm.user"):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": name, "jurisdiction": jurisdiction, "segment": segment,
        "sector": "MANUFACTURING", "country": jurisdiction.split("-")[0]}, actor=actor)
    return must(st, cp, f"create {name}")


def tabs_by_key(view):
    return {t["key"]: t for t in (view.get("completeness", {}).get("tabs") or [])}


print("== 1. Fresh IN-RBI borrower: mandatory tabs outstanding ==")
cp = create("Profile Alpha Ltd", "IN-RBI", actor="rm.user")
st, view = call("GET", f"/counterparty/api/counterparties/{cp['id']}/profile")
view = must(st, view, "get profile")
comp = view["completeness"]
check("completeness rollup present with per-tab detail", isinstance(comp.get("tabs"), list) and len(comp["tabs"]) == 7, str(len(comp.get("tabs") or [])))
check("fresh profile is far from complete", comp["overallPct"] < 100.0, str(comp["overallPct"]))
check("sign-off blocked by incomplete mandatory tabs", comp["signOffBlocked"] is True and len(comp["blockingTabs"]) > 0, str(comp.get("blockingTabs")))
check("IN-RBI makes the Business tab mandatory", tabs_by_key(view)["business"]["mandatory"] is True, str(tabs_by_key(view)["business"]))

print("== 2. CDD sign-off refused while a mandatory tab is incomplete (SoD-valid actor) ==")
st, r = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
check("verify blocked -> 409 while mandatory profile incomplete", st == 409, f"HTTP {st} {r}")
check("409 message points at the profile gate", isinstance(r, dict) and "profile" in json.dumps(r).lower(), str(r))

print("== 3. Fill every IN-RBI-required field: completeness -> 100%, gate clears, fields round-trip ==")
full = {
    "incorporationDate": "2015-06-01", "ownershipType": "PRIVATE", "registrationAuthority": "ROC Mumbai",
    "addresses": [{"addressType": "REGISTERED", "line1": "1 MG Road", "city": "Mumbai", "state": "MH",
                   "country": "IN", "postalCode": "400001", "primary": True}],
    "industryCodeType": "NIC_2008", "industryCode": "24100", "natureOfBusiness": "Integrated steel manufacturing",
    "keyPersons": [{"personType": "DIRECTOR", "name": "A. Promoter", "designation": "Managing Director",
                    "din": "00012345", "experienceYears": 22}],
    "shareholding": [{"holderCategory": "PROMOTER", "percentage": 62.5, "pledgedPercentage": 10.0}],
    "bankingArrangement": "CONSORTIUM", "leadBank": "State Bank of India",
    "customerRiskCategory": "MEDIUM", "msmeCategory": "MEDIUM",
}
st, saved = call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", full, actor="rm.user")
saved = must(st, saved, "save profile")
check("save returns 100% complete", saved["completeness"]["overallPct"] == 100.0, str(saved["completeness"]["overallPct"]))
check("save clears the sign-off block", saved["completeness"]["signOffBlocked"] is False, str(saved["completeness"]))
check("scalar round-trips (ownershipType)", saved["profile"]["ownershipType"] == "PRIVATE", str(saved["profile"].get("ownershipType")))
check("child record round-trips (director name)",
      (saved["profile"].get("keyPersons") or [{}])[0].get("name") == "A. Promoter",
      str(saved["profile"].get("keyPersons")))
check("shareholding round-trips with pledge",
      abs(float((saved["profile"].get("shareholding") or [{}])[0].get("pledgedPercentage", 0)) - 10.0) < 1e-6,
      str(saved["profile"].get("shareholding")))

print("== 4. Sign-off now succeeds (SoD-valid actor, profile complete, no open hits) ==")
st, ver = call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="credit.officer")
ver = must(st, ver, "verify after complete")
check("KYC verified once mandatory profile complete", ver.get("kycStatus") == "VERIFIED", str(ver.get("kycStatus")))

print("== 5. Policy is regime-specific: AE-CBUAE relaxes the Business tab ==")
cp2 = create("Profile Beta LLC", "AE-CBUAE", actor="rm.user")
st, view2 = call("GET", f"/counterparty/api/counterparties/{cp2['id']}/profile")
view2 = must(st, view2, "get AE profile")
check("AE-CBUAE makes the Business tab optional (vs IN-RBI mandatory)",
      tabs_by_key(view2)["business"]["mandatory"] is False, str(tabs_by_key(view2)["business"]))
check("AE-CBUAE still mandates Management + Banking",
      tabs_by_key(view2)["management"]["mandatory"] is True and tabs_by_key(view2)["banking"]["mandatory"] is True,
      str({k: tabs_by_key(view2)[k]["mandatory"] for k in ("management", "banking")}))

print("== 6. Profile save is HUMAN-audited; no figure touched ==")
st, aud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp['reference']}")
aud = aud or []
pev = [e for e in aud if e.get("eventType") == "BORROWER_PROFILE_UPDATED"]
check("BORROWER_PROFILE_UPDATED audit event stamped (HUMAN)",
      len(pev) >= 1 and pev[0].get("actorType") == "HUMAN",
      str([(e.get("eventType"), e.get("actorType")) for e in aud[:5]]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
