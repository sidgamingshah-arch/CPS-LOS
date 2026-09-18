#!/usr/bin/env python3
"""
Source-system AUTO-POPULATE + inbound DMS + news / adverse-media feed — e2e (R9-K).

Three feeds, all riding the EXISTING canonical ingestion contract (Envelope / Provenance /
Connector / IngestionGuard), wiring up the already-declared-but-unused SourceSystem values
CORPORATE_REGISTRY / GST_TAX / DOCUMENT_STORE plus the new NEWS_MEDIA:

  * AUTO-POPULATE — corporate registry + GST/tax registration + credit bureau pre-fill
    borrower-profile fields. Every ingested value is an ADVISORY SourcedProfileField carrying
    PER-FIELD provenance (source system, vendor, source reference, retrieved-at); it is NOT the
    authoritative profile value until a NAMED HUMAN accepts it.
  * INBOUND DMS — a document fetched from a source system lands in the EXISTING helix-common
    document store (one store, not two) with its provenance, linked to the counterparty.
  * NEWS / ADVERSE MEDIA — stories are ingested as ADVISORY signals raised for human review.
    Deliberately NOT screening: a news item can never create, clear or reopen a screening hit,
    and it moves no rating, grade or KYC state.

Asserted governance invariants:
  * envelope + provenance accepted; every ingest is idempotent (a REPLAY of the same
    idempotencyKey returns duplicate=true and is NOT applied twice);
  * validation warnings are SURFACED on the result, never silently dropped;
  * THE NON-NEGOTIABLE ONE — the authoritative borrower profile (fields AND the deterministic
    completeness gate) is BYTE-IDENTICAL before vs after any ingest, and an unconfirmed sourced
    value cannot satisfy the mandatory-profile / CDD sign-off gate. Only the human accept writes;
  * the closed whitelist keeps identity, statutory identifiers, risk flags and the customer risk
    category off the feed entirely, so a source system can never unlock the gate by itself;
  * a fetched document lands in the DMS with provenance and a matching SHA-256;
  * a news item raises a reviewable advisory item that moves NO rating, grade or KYC state and
    cannot create OR resolve a screening hit;
  * SIMULATED is the default when no vendor is configured, marked on the provenance vendor and on
    a persisted `simulated` flag (no external egress);
  * every write is audited with the right actor type (HUMAN for the human-triggered ingest and the
    accept/reject/review gates; SYSTEM for the deterministic field mapping).

Runs against the gateway (:8080) by default like the other suites; for isolated verification
set HELIX_BASE to a direct counterparty-service port and HELIX_CP_PREFIX="".
"""
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

BASE = os.environ.get("HELIX_BASE", os.environ.get("HELIX_GW", "http://localhost:8080"))
# Path prefix for counterparty-service routes. Through the gateway it is "/counterparty"
# (StripPrefix=1); hitting the service directly it is "".
CP = os.environ.get("HELIX_CP_PREFIX", "/counterparty")
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def new_cp(name_suffix, maker="rm.maker"):
    """Create a fresh IN-RBI OBLIGOR counterparty and return (id, reference)."""
    st, cp = call("POST", f"{CP}/api/counterparties", {
        "legalName": f"AutoPopulate Test Co {name_suffix}", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U27100MH2009PTC{name_suffix}",
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
        "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor=maker)
    if st != 200 or not cp:
        print(f"  FATAL  could not create counterparty ({st} {cp})")
        sys.exit(2)
    return cp["id"], cp["reference"]


def fields_of(cp_id, all_rows=False):
    st, rows = call("GET", f"{CP}/api/counterparties/{cp_id}/autopopulate/fields"
                    + ("?all=true" if all_rows else ""))
    return st, (rows or [])


def by_key(rows, key):
    for r in rows:
        if r.get("fieldKey") == key:
            return r
    return None


sfx = str(int(time.time() * 1000))[-9:]

# ============================================================ 1. REGISTRY PUSH
print("== 1. Corporate-registry PUSH — raw vendor payload -> canonical -> ADVISORY sourced fields ==")
cp_id, cp_ref = new_cp(sfx)
reg_key = f"REG-{sfx}-A"
reg_env = {
    "source": "CORPORATE_REGISTRY", "vendor": "MCA", "idempotencyKey": reg_key, "payloadVersion": "1.0",
    "payload": {"companyName": "AutoPopulate Test Co", "cin": f"U27100MH2009PTC{sfx}",
                "companyClass": "PRIVATE_LTD", "dateOfIncorporation": "2009-04-15",
                "companyStatus": "ACTIVE",
                "registrationAuthority": "Registrar of Companies, Mumbai",
                "placeOfIncorporation": "Mumbai, Maharashtra",
                "registeredAddress": "Unit 7, Industrial Estate, Mumbai, Maharashtra 400001",
                "country": "IN",
                "directors": [{"name": "A Director", "designation": "DIRECTOR"}]}}
st, res = call("POST", f"{CP}/api/counterparties/{cp_id}/ingest/registry", reg_env, actor="rm.alice")
res = res or {}
check("registry push accepted (200, accepted=true, duplicate=false)",
      st == 200 and res.get("accepted") is True and res.get("duplicate") is False, f"{st} {res}")
check("result carries the source system + idempotency key",
      res.get("source") == "CORPORATE_REGISTRY" and res.get("idempotencyKey") == reg_key, str(res))
check("result names the counterparty as the canonical ref", res.get("canonicalRef") == cp_ref, str(res))

print("\n== 2. Sourced fields are ADVISORY, PENDING, with PER-FIELD provenance ==")
st, rows = fields_of(cp_id)
check("GET autopopulate/fields returns the sourced rows (200)", st == 200 and len(rows) >= 4, f"{st} {len(rows)}")
check("every sourced row is advisory=true", all(r.get("advisory") is True for r in rows),
      str([r.get("advisory") for r in rows]))
check("every sourced row is PENDING (nothing auto-applied)",
      all(r.get("status") == "PENDING" for r in rows), str([r.get("status") for r in rows]))
inc = by_key(rows, "incorporationDate")
check("incorporationDate sourced verbatim from the registry payload",
      inc is not None and inc.get("suggestedValue") == "2009-04-15", str(inc))
check("per-field provenance: sourceSystem + vendor + sourceReference == idempotencyKey",
      inc is not None and inc.get("sourceSystem") == "CORPORATE_REGISTRY"
      and inc.get("sourceVendor") == "MCA" and inc.get("sourceReference") == reg_key, str(inc))
check("per-field provenance carries retrievedAt + payloadVersion",
      inc is not None and bool(inc.get("retrievedAt")) and inc.get("payloadVersion") == "1.0", str(inc))
check("a configured vendor is NOT marked simulated", inc is not None and inc.get("simulated") is False,
      str(inc and inc.get("simulated")))
check("evidence names the source attribute the value came from",
      inc is not None and bool(inc.get("evidence")), str(inc and inc.get("evidence")))
own = by_key(rows, "ownershipType")
check("ownershipType derived from the registry companyClass (labelled as derived)",
      own is not None and own.get("suggestedValue") == "PRIVATE"
      and "derived" in str(own.get("evidence", "")).lower(), str(own))
check("placeOfIncorporation sourced from the registry's OWN field, not the postal address",
      (by_key(rows, "placeOfIncorporation") or {}).get("suggestedValue") == "Mumbai, Maharashtra",
      str(by_key(rows, "placeOfIncorporation")))
check("registrationAuthority sourced from the issuing registry office, not the vendor id",
      (by_key(rows, "registrationAuthority") or {}).get("suggestedValue") == "Registrar of Companies, Mumbai",
      str(by_key(rows, "registrationAuthority")))
check("the postal registeredAddress is NOT sourced onto any profile field (it belongs in `addresses`)",
      not any(str(r.get("suggestedValue", "")).startswith("Unit 7") for r in rows),
      str([r.get("suggestedValue") for r in rows]))
check("NO identity / statutory identifier was sourced (legalName, cin, registrationNo)",
      not any(r.get("fieldKey") in ("legalName", "cin", "registrationNo", "pan", "gstin", "lei")
              for r in rows), str([r.get("fieldKey") for r in rows]))

# ============================================================ 3. THE INVARIANT
print("\n== 3. THE INVARIANT — the authoritative profile is BYTE-IDENTICAL across an ingest ==")
gov_id, gov_ref = new_cp(sfx + "G")
st, before = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
check("baseline profile read (200)", st == 200 and before is not None, f"{st}")
st, before_cp = call("GET", f"{CP}/api/counterparties/{gov_id}")
gov_key = f"REG-{sfx}-GOV"
gov_env = json.loads(json.dumps(reg_env))
gov_env["idempotencyKey"] = gov_key
st, gres = call("POST", f"{CP}/api/counterparties/{gov_id}/ingest/registry", gov_env, actor="rm.alice")
check("governance-subject registry push accepted", st == 200 and (gres or {}).get("accepted") is True,
      f"{st} {gres}")
st, gov_rows = fields_of(gov_id)
check("the ingest DID produce advisory sourced fields", len(gov_rows) >= 4, str(len(gov_rows)))
st, after = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
check("borrower profile BYTE-IDENTICAL before vs after the ingest (fields AND completeness gate)",
      before == after, "before != after")
st, after_cp = call("GET", f"{CP}/api/counterparties/{gov_id}")
check("counterparty record BYTE-IDENTICAL before vs after the ingest (no KYC / figure side effect)",
      before_cp == after_cp, "before != after")
check("no rating / grade / PD field appeared on the obligor from the ingest",
      not any(k in (after_cp or {}) for k in ("rating", "grade", "pd", "internalGrade")),
      str(list((after_cp or {}).keys())))

# ============================================================ 4. THE KYC GATE
print("\n== 4. An UNCONFIRMED sourced value cannot satisfy the mandatory-profile / CDD gate ==")
comp_before = (before or {}).get("completeness") or {}
check("the seeded IN-RBI profile policy gates CDD sign-off on this fresh obligor",
      comp_before.get("signOffBlocked") is True, str(comp_before))
comp_after = (after or {}).get("completeness") or {}
check("completeness % UNCHANGED by the ingest",
      comp_before.get("overallPct") == comp_after.get("overallPct"),
      f"{comp_before.get('overallPct')} -> {comp_after.get('overallPct')}")
check("the SAME mandatory tabs still block after the ingest",
      comp_before.get("blockingTabs") == comp_after.get("blockingTabs"),
      f"{comp_before.get('blockingTabs')} -> {comp_after.get('blockingTabs')}")
st, kres = call("POST", f"{CP}/api/counterparties/{gov_id}/kyc/verify", actor="credit.checker")
check("CDD sign-off REFUSED (409) while the sourced values are unaccepted", st == 409, f"{st} {kres}")
check("the refusal names the incomplete mandatory profile tab(s)",
      "borrower-profile" in str((kres or {}).get("message", "")).lower(), str(kres))
st, still = call("GET", f"{CP}/api/counterparties/{gov_id}")
check("KYC status still not VERIFIED after the refused sign-off",
      (still or {}).get("kycStatus") != "VERIFIED", str((still or {}).get("kycStatus")))

# ============================================================ 5. HUMAN ACCEPT
print("\n== 5. HUMAN ACCEPT is the only authoritative write ==")
inc_row = by_key(gov_rows, "incorporationDate")
own_row = by_key(gov_rows, "ownershipType")
auth_row = by_key(gov_rows, "registrationAuthority")
st, acc = call("POST", f"{CP}/api/counterparties/autopopulate/fields/{inc_row['id']}/accept",
               {"note": "verified against the certificate of incorporation"}, actor="rm.alice")
acc = acc or {}
check("accept returns the row as ACCEPTED with the named human recorded",
      st == 200 and acc.get("status") == "ACCEPTED" and acc.get("reviewedBy") == "rm.alice", f"{st} {acc}")
check("accept snapshots the prior authoritative value (null here — it was unset)",
      acc.get("priorValue") is None, str(acc.get("priorValue")))
st, prof = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
check("the accepted value is NOW the authoritative profile value",
      ((prof or {}).get("profile") or {}).get("incorporationDate") == "2009-04-15",
      str(((prof or {}).get("profile") or {}).get("incorporationDate")))
st, _ = call("POST", f"{CP}/api/counterparties/autopopulate/fields/{own_row['id']}/accept",
             {"note": "matches the constitution documents"}, actor="rm.alice")
st, prof2 = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
comp2 = (prof2 or {}).get("completeness") or {}
check("ownershipType accepted onto the profile",
      ((prof2 or {}).get("profile") or {}).get("ownershipType") == "PRIVATE",
      str(((prof2 or {}).get("profile") or {}).get("ownershipType")))
check("completeness % MOVED once a human accepted (it did not move on ingest)",
      comp2.get("overallPct", 0) > comp_before.get("overallPct", 0),
      f"{comp_before.get('overallPct')} -> {comp2.get('overallPct')}")
check("the constitution tab no longer blocks",
      "Constitution & Registration" not in (comp2.get("blockingTabs") or []),
      str(comp2.get("blockingTabs")))
check("CDD sign-off STILL blocked — customerRiskCategory is not source-populatable",
      comp2.get("signOffBlocked") is True and len(comp2.get("blockingTabs") or []) >= 1,
      str(comp2))
st, kres2 = call("POST", f"{CP}/api/counterparties/{gov_id}/kyc/verify", actor="credit.checker")
check("a source feed alone cannot unlock CDD sign-off (still 409)", st == 409, f"{st} {kres2}")

print("\n== 5b. HUMAN REJECT writes nothing ==")
st, rej = call("POST", f"{CP}/api/counterparties/autopopulate/fields/{auth_row['id']}/reject",
               {"note": "we record the authority differently in our own register"}, actor="rm.alice")
check("reject returns the row as REJECTED", st == 200 and (rej or {}).get("status") == "REJECTED", f"{st} {rej}")
st, prof3 = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
check("the rejected field was NOT written to the profile",
      ((prof3 or {}).get("profile") or {}).get("registrationAuthority") is None,
      str(((prof3 or {}).get("profile") or {}).get("registrationAuthority")))
st, _ = call("POST", f"{CP}/api/counterparties/autopopulate/fields/{auth_row['id']}/reject", None,
             actor="rm.alice")
check("re-reviewing a closed row is refused (409)", st == 409, f"{st}")

# ============================================================ 6. IDEMPOTENCY
print("\n== 6. Idempotent replay of the same idempotencyKey -> duplicate, NOT re-applied ==")
replay = json.loads(json.dumps(gov_env))
replay["payload"]["dateOfIncorporation"] = "1999-01-01"
replay["vendor"] = "SHOULD-NOT-OVERWRITE"
st, res2 = call("POST", f"{CP}/api/counterparties/{gov_id}/ingest/registry", replay, actor="rm.alice")
check("replay returns duplicate=true (idempotent)", st == 200 and (res2 or {}).get("duplicate") is True,
      f"{st} {res2}")
st, all_rows = fields_of(gov_id, all_rows=True)
check("replay created NO new sourced row (same row count)", len(all_rows) == len(gov_rows),
      f"{len(gov_rows)} -> {len(all_rows)}")
check("no PENDING incorporationDate reappeared with the replayed value",
      not any(r.get("fieldKey") == "incorporationDate" and r.get("status") == "PENDING" for r in all_rows),
      str([(r.get("fieldKey"), r.get("status")) for r in all_rows]))
st, prof4 = call("GET", f"{CP}/api/counterparties/{gov_id}/profile")
check("the accepted profile value is UNCHANGED by the replay",
      ((prof4 or {}).get("profile") or {}).get("incorporationDate") == "2009-04-15",
      str(((prof4 or {}).get("profile") or {}).get("incorporationDate")))

print("\n== 6b. Missing idempotencyKey -> clear 400 (fail-soft, never a raw 500) ==")
bad = json.loads(json.dumps(reg_env))
bad["idempotencyKey"] = ""
st, _ = call("POST", f"{CP}/api/counterparties/{cp_id}/ingest/registry", bad, actor="rm.alice")
check("blank idempotencyKey rejected with 400 (not 500)", st == 400, f"{st}")

# ============================================================ 7. WARNINGS
print("\n== 7. Validation warnings are SURFACED on the result, never silently dropped ==")
warn_id, warn_ref = new_cp(sfx + "W")
warn_env = {
    "source": "CORPORATE_REGISTRY", "vendor": "MCA", "idempotencyKey": f"REG-{sfx}-WARN",
    "payloadVersion": "1.0",
    "payload": {"companyName": "AutoPopulate Test Co", "cin": None,
                "companyClass": "SOME_EXOTIC_CLASS", "dateOfIncorporation": "15-04-2009",
                "companyStatus": None, "registeredAddress": None, "country": "IN", "directors": None}}
st, wres = call("POST", f"{CP}/api/counterparties/{warn_id}/ingest/registry", warn_env, actor="rm.alice")
wres = wres or {}
warns = wres.get("warnings") or []
check("ingest still accepted (warnings are not failures)", st == 200 and wres.get("accepted") is True,
      f"{st} {wres}")
check("a non-ISO date is reported as a warning, not silently dropped",
      any("not an ISO date" in w for w in warns), str(warns))
check("missing cin / companyStatus / registeredAddress each surface a warning",
      any("cin" in w for w in warns) and any("companyStatus" in w for w in warns)
      and any("registeredAddress" in w for w in warns), str(warns))
check("missing registrationAuthority / placeOfIncorporation each surface a warning",
      any("registrationAuthority" in w for w in warns)
      and any("placeOfIncorporation" in w for w in warns), str(warns))
check("an unmappable companyClass warns rather than guessing an ownership type",
      any("ownership type" in w for w in warns), str(warns))
st, wrows = fields_of(warn_id)
check("no ownershipType was invented from the unmappable class",
      by_key(wrows, "ownershipType") is None, str([r.get("fieldKey") for r in wrows]))

# ============================================================ 8. GST / TAX
print("\n== 8. GST / tax PUSH — commencement date + tax residency, turnover kept as provenance only ==")
gst_key = f"GST-{sfx}-A"
gst_env = {
    "source": "GST_TAX", "vendor": "GSTN", "idempotencyKey": gst_key, "payloadVersion": "1.0",
    "payload": {"gstin": "27AABCU9603R1ZM", "tradeName": "AutoPopulate Test Co",
                "turnover": 412500000.0, "filingStatus": "FILED", "taxPeriod": "2026-06",
                "registrationDate": "2017-07-01"}}
st, gstres = call("POST", f"{CP}/api/counterparties/{cp_id}/ingest/gst", gst_env, actor="rm.alice")
gstres = gstres or {}
check("gst push accepted (200, source GST_TAX)",
      st == 200 and gstres.get("accepted") is True and gstres.get("source") == "GST_TAX", f"{st} {gstres}")
st, rows = fields_of(cp_id)
com = by_key(rows, "commencementDate")
tax = by_key(rows, "taxResidencyCountry")
check("commencementDate sourced from the tax-registration effective date",
      com is not None and com.get("suggestedValue") == "2017-07-01", str(com))
check("commencementDate provenance points at the GST feed, not the registry",
      com is not None and com.get("sourceSystem") == "GST_TAX" and com.get("sourceVendor") == "GSTN",
      str(com))
check("taxResidencyCountry sourced from the 15-character GSTIN",
      tax is not None and tax.get("suggestedValue") == "IN", str(tax))
check("turnover was NOT turned into a profile figure / segment / MSME class",
      not any(r.get("fieldKey") in ("marketCap", "msmeCategory", "employeeCount") for r in rows),
      str([r.get("fieldKey") for r in rows]))

print("\n== 8b. The closed whitelist — a feed can never widen its own reach ==")
st, populatable = call("GET", f"{CP}/api/counterparties/autopopulate/populatable-fields")
populatable = populatable or []
check("populatable-fields lists the profile keys a feed may propose (200)",
      st == 200 and "incorporationDate" in populatable and "ownershipType" in populatable,
      f"{st} {len(populatable)}")
check("identity + statutory identifiers are EXCLUDED",
      not any(k in populatable for k in ("legalName", "registrationNo", "pan", "gstin", "lei", "cin",
                                        "tan", "iec", "udyamRegistration")), str(populatable))
check("risk-flag booleans are EXCLUDED",
      not any(k in populatable for k in ("willfulDefaulter", "crilcReported", "statutoryDuesDefault",
                                        "prioritySector", "relatedPartyLending")), str(populatable))
check("collections are EXCLUDED",
      not any(k in populatable for k in ("addresses", "keyPersons", "shareholding", "externalRatings")),
      str(populatable))
check("customerRiskCategory is EXCLUDED (so a feed can never clear the CDD gate alone)",
      "customerRiskCategory" not in populatable, str(populatable))

print("\n== 8c. A machine-fed value outside a closed CODE_VALUE domain can never reach the profile ==")
vocab_id, vocab_ref = new_cp(sfx + "V")
vocab_env = {
    "source": "CORPORATE_REGISTRY", "vendor": "MCA", "idempotencyKey": f"REG-{sfx}-VOCAB",
    "payloadVersion": "1.0",
    "payload": {"companyName": "AutoPopulate Test Co", "cin": f"U27100MH2009PTC{sfx}V",
                "companyClass": "COOPERATIVE_SOCIETY", "dateOfIncorporation": "2009-04-15",
                "companyStatus": "ACTIVE", "registrationAuthority": "Registrar of Companies, Mumbai",
                "placeOfIncorporation": "Mumbai, Maharashtra",
                "registeredAddress": "Unit 7, Industrial Estate, Mumbai", "country": "IN",
                "directors": None}}
st, vres = call("POST", f"{CP}/api/counterparties/{vocab_id}/ingest/registry", vocab_env, actor="rm.alice")
vres = vres or {}
check("an unmappable company class yields NO ownershipType suggestion at all",
      st == 200 and by_key(fields_of(vocab_id)[1], "ownershipType") is None,
      str([r.get("fieldKey") for r in fields_of(vocab_id)[1]]))
check("and the reason is surfaced as a warning",
      any("ownership type" in w for w in (vres.get("warnings") or [])), str(vres.get("warnings")))

print("\n== 8d. Malformed request shapes are clear 4xx, never a raw 500 ==")
st, nores = call("POST", f"{CP}/api/counterparties/{vocab_id}/ingest/registry", {
    "source": "CORPORATE_REGISTRY", "vendor": "MCA", "idempotencyKey": f"REG-{sfx}-NOPAYLOAD",
    "payloadVersion": "1.0"}, actor="rm.alice")
check("an envelope with NO payload is a 400, not a 500 NPE", st == 400, f"{st} {nores}")
st, nogst = call("POST", f"{CP}/api/counterparties/{vocab_id}/ingest/gst", {
    "source": "GST_TAX", "vendor": "GSTN", "idempotencyKey": f"GST-{sfx}-NOPAYLOAD",
    "payloadVersion": "1.0"}, actor="rm.alice")
check("same for the GST feed (400, not 500)", st == 400, f"{st} {nogst}")
st, nonews = call("POST", f"{CP}/api/counterparties/{vocab_id}/ingest/news", {
    "source": "NEWS_MEDIA", "vendor": "newsdesk", "idempotencyKey": f"NEWS-{sfx}-NOPAYLOAD",
    "payloadVersion": "1.0"}, actor="rm.alice")
check("same for the news feed (400, not 500)", st == 400, f"{st} {nonews}")
st, unknown = call("POST", f"{CP}/api/counterparties/autopopulate/fields/999999999/accept", None,
                   actor="rm.alice")
check("accepting a non-existent sourced field is a 404", st == 404, f"{st} {unknown}")

# ============================================================ 9. SIMULATED PULL
print("\n== 9. PULL is SIMULATED by default (no vendor configured) — ZERO external calls ==")
sim_id, sim_ref = new_cp(sfx + "S")
st, pres = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/registry/pull", actor="rm.bob")
check("registry pull accepted (200)", st == 200 and (pres or {}).get("accepted") is True, f"{st} {pres}")
st, srows = fields_of(sim_id)
sim_inc = by_key(srows, "incorporationDate")
check("pulled rows carry the simulated marker on the provenance vendor",
      sim_inc is not None and "simulated" in str(sim_inc.get("sourceVendor", "")).lower(),
      str(sim_inc and sim_inc.get("sourceVendor")))
check("pulled rows carry the persisted simulated=true flag",
      sim_inc is not None and sim_inc.get("simulated") is True, str(sim_inc and sim_inc.get("simulated")))
check("pulled rows are still advisory + PENDING",
      sim_inc is not None and sim_inc.get("advisory") is True and sim_inc.get("status") == "PENDING",
      str(sim_inc))
st, pres2 = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/registry/pull", actor="rm.bob")
check("a same-day re-pull is an idempotent replay (duplicate=true)",
      st == 200 and (pres2 or {}).get("duplicate") is True, f"{st} {pres2}")
st, gpull = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/gst/pull", actor="rm.bob")
check("gst pull accepted, source GST_TAX",
      st == 200 and (gpull or {}).get("accepted") is True and (gpull or {}).get("source") == "GST_TAX",
      f"{st} {gpull}")

# ============================================================ 10. COMBINED RUN
print("\n== 10. Combined auto-populate run (registry + tax + bureau) writes ZERO profile fields ==")
run_id, run_ref = new_cp(sfx + "R")
st, run_before = call("GET", f"{CP}/api/counterparties/{run_id}/profile")
st, run = call("POST", f"{CP}/api/counterparties/{run_id}/autopopulate", actor="rm.bob")
run = run or {}
check("auto-populate run accepted (200)", st == 200 and run.get("counterpartyReference") == run_ref,
      f"{st} {run}")
check("the run reports profileFieldsWritten == 0 (by construction)",
      run.get("profileFieldsWritten") == 0, str(run.get("profileFieldsWritten")))
check("the run reports pending advisory fields awaiting a human",
      (run.get("pendingFields") or 0) >= 5, str(run.get("pendingFields")))
check("the run returns one Result per feed, all accepted",
      isinstance(run.get("results"), list) and len(run["results"]) >= 3
      and all(r.get("accepted") is True for r in run["results"]), str(run.get("results")))
st, run_after = call("GET", f"{CP}/api/counterparties/{run_id}/profile")
check("borrower profile BYTE-IDENTICAL across the whole combined run", run_before == run_after,
      "before != after")
st, rrows = fields_of(run_id)
check("bureau fields were sourced as ADVISORY too (bureauScore / bureauReportDate)",
      by_key(rrows, "bureauScore") is not None and by_key(rrows, "bureauReportDate") is not None,
      str([r.get("fieldKey") for r in rrows]))
bscore = by_key(rrows, "bureauScore")
check("the bureau-sourced row carries CREDIT_BUREAU provenance",
      bscore is not None and bscore.get("sourceSystem") == "CREDIT_BUREAU", str(bscore))
# bureauName is a BUREAU_NAME code field. The simulated vendor is "simulated-bureau", which is not
# one of the seeded code values, so the feed must NOT source it — writing an out-of-domain code that
# the RM's dropdown cannot render is exactly the silent-corruption this guard exists to stop.
check("bureauName is NOT sourced from a vendor id that is not a BUREAU_NAME code value",
      by_key(rrows, "bureauName") is None, str([r.get("fieldKey") for r in rrows]))
bureau_res = next((r for r in (run.get("results") or [])
                   if r.get("source") == "CREDIT_BUREAU" and "profile field" in str(r.get("message", ""))), None)
check("the skipped bureauName is explained in the warnings, not silently dropped",
      bureau_res is not None and any("BUREAU_NAME" in w for w in (bureau_res.get("warnings") or [])),
      str(bureau_res))

print("\n== 10b. The PULL idempotency key is namespaced by the OBLIGOR, not by a hash ==")
# A 32-bit hash of the subject would collide across a large book, and a collision here is silent and
# destructive (obligor B's pull returns duplicate=true carrying obligor A's canonical ref).
reg_pull_row = next((r for r in rrows if r.get("sourceSystem") == "CORPORATE_REGISTRY"), None)
check("the registry pull's source reference contains the counterparty's own reference",
      reg_pull_row is not None and run_ref in str(reg_pull_row.get("sourceReference", "")),
      str(reg_pull_row and reg_pull_row.get("sourceReference")))
check("two different obligors therefore hold DIFFERENT registry pull keys",
      reg_pull_row is not None and sim_inc is not None
      and reg_pull_row.get("sourceReference") != sim_inc.get("sourceReference"),
      f"{reg_pull_row and reg_pull_row.get('sourceReference')} vs {sim_inc and sim_inc.get('sourceReference')}")

# ============================================================ 11. INBOUND DMS
print("\n== 11. DMS integration (inbound) — a fetched document lands in the EXISTING store ==")
st, dres = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/document/pull"
                + "?docType=CERTIFICATE_OF_INCORPORATION", actor="cad.ops")
dres = dres or {}
check("document pull accepted (200, source DOCUMENT_STORE)",
      st == 200 and dres.get("accepted") is True and dres.get("source") == "DOCUMENT_STORE",
      f"{st} {dres}")
st, links = call("GET", f"{CP}/api/counterparties/{sim_id}/source-documents")
links = links or []
check("the source-document link row is returned (200)", st == 200 and len(links) == 1, f"{st} {len(links)}")
link = links[0] if links else {}
check("the link points at a DMS stored-document id (one store, not two)",
      isinstance(link.get("storedDocumentId"), int) and link["storedDocumentId"] > 0,
      str(link.get("storedDocumentId")))
check("the link carries full provenance (source system / vendor / reference / retrieved-at)",
      link.get("sourceSystem") == "DOCUMENT_STORE" and bool(link.get("sourceVendor"))
      and bool(link.get("sourceReference")) and bool(link.get("retrievedAt")), str(link))
check("the pulled document is marked simulated (no vendor configured)",
      link.get("simulated") is True and "simulated" in str(link.get("sourceVendor", "")).lower(), str(link))
check("a fetched document is advisory EVIDENCE", link.get("advisory") is True, str(link.get("advisory")))
st, dms = call("GET", f"{CP}/api/documents?subjectType=Counterparty&subjectRef={sim_ref}")
dms = dms or []
stored = next((d for d in dms if d.get("id") == link.get("storedDocumentId")), None)
check("the document is findable through the SHARED DMS index by subject",
      st == 200 and stored is not None, f"{st} {len(dms)}")
check("the DMS row and the provenance link agree on filename + sha256 + size",
      stored is not None and stored.get("sha256") == link.get("sha256")
      and stored.get("filename") == link.get("filename")
      and stored.get("sizeBytes") == link.get("sizeBytes"), f"{stored} vs {link}")
check("the DMS row records a real storage backend + key (bytes actually stored)",
      stored is not None and bool(stored.get("storageBackend")) and bool(stored.get("storageKey")),
      str(stored))

print("\n== 11b. DMS PUSH — an external system's bytes round-trip with a verifiable SHA-256 ==")
raw_doc = b"GST return for the period 2026-06. Filed. (e2e fixture)\n"
push_doc_key = f"SRCDOC-{sfx}-PUSH"
st, pdres = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/document", {
    "source": "DOCUMENT_STORE", "vendor": "gstn-dms", "idempotencyKey": push_doc_key,
    "payloadVersion": "1.0",
    "payload": {"docType": "GST_RETURN", "filename": "gst-return-2026-06.txt",
                "contentType": "text/plain",
                "contentBase64": base64.b64encode(raw_doc).decode()}}, actor="cad.ops")
check("document push accepted (200)", st == 200 and (pdres or {}).get("accepted") is True, f"{st} {pdres}")
st, links2 = call("GET", f"{CP}/api/counterparties/{sim_id}/source-documents")
pushed = next((l for l in (links2 or []) if l.get("sourceReference") == push_doc_key), None)
check("the pushed document's stored SHA-256 matches the bytes we sent",
      pushed is not None and pushed.get("sha256") == hashlib.sha256(raw_doc).hexdigest(),
      str(pushed and pushed.get("sha256")))
check("a configured vendor is NOT marked simulated on the push path",
      pushed is not None and pushed.get("simulated") is False, str(pushed and pushed.get("simulated")))
st, dup_doc = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/document", {
    "source": "DOCUMENT_STORE", "vendor": "gstn-dms", "idempotencyKey": push_doc_key,
    "payloadVersion": "1.0",
    "payload": {"docType": "GST_RETURN", "filename": "different.txt", "contentType": "text/plain",
                "contentBase64": base64.b64encode(b"REPLAYED - MUST NOT BE STORED").decode()}},
    actor="cad.ops")
check("document replay returns duplicate=true", st == 200 and (dup_doc or {}).get("duplicate") is True,
      f"{st} {dup_doc}")
st, links3 = call("GET", f"{CP}/api/counterparties/{sim_id}/source-documents")
check("the replay stored NO second copy", len(links3 or []) == len(links2 or []),
      f"{len(links2 or [])} -> {len(links3 or [])}")
st, _ = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/document", {
    "source": "DOCUMENT_STORE", "vendor": "gstn-dms", "idempotencyKey": f"SRCDOC-{sfx}-BAD",
    "payloadVersion": "1.0",
    "payload": {"docType": "GST_RETURN", "filename": "x.txt", "contentType": "text/plain",
                "contentBase64": "!!! not base64 !!!"}}, actor="cad.ops")
check("undecodable content is a clear 400, never a raw 500", st == 400, f"{st}")

# ============================================================ 12. NEWS FEED
print("\n== 12. News / adverse-media PUSH — ADVISORY signals raised for human review ==")
news_id, news_ref = new_cp(sfx + "N")
st, hits_before = call("POST", f"{CP}/api/counterparties/{news_id}/screening/run", actor="compliance.ops")
check("screening produced the baseline hit(s) to protect", st == 200 and len(hits_before or []) >= 1,
      f"{st} {len(hits_before or [])}")
st, hits_snapshot = call("GET", f"{CP}/api/counterparties/{news_id}/screening")
st, cp_snapshot = call("GET", f"{CP}/api/counterparties/{news_id}")
news_key = f"NEWS-{sfx}-A"
news_env = {
    "source": "NEWS_MEDIA", "vendor": "newsdesk", "idempotencyKey": news_key, "payloadVersion": "1.0",
    "payload": {"entityName": "AutoPopulate Test Co", "stories": [
        {"headline": "AutoPopulate Test Co named in a sanctions probe, regulator confirms",
         "body": "A wire story reporting that the regulator has opened a probe.",
         "link": "https://news.example/1", "publisher": "Wire Daily",
         "publishedOn": "2026-08-01", "topic": None, "tone": None, "score": 0.88},
        {"headline": "AutoPopulate Test Co opens a second plant",
         "body": "Capacity expansion.", "link": "https://news.example/2", "publisher": "Wire Daily",
         "publishedOn": "2026-07-20", "topic": None, "tone": None, "score": 0.21}]}}
st, nres = call("POST", f"{CP}/api/counterparties/{news_id}/ingest/news", news_env, actor="rm.alice")
nres = nres or {}
check("news push accepted (200, source NEWS_MEDIA)",
      st == 200 and nres.get("accepted") is True and nres.get("source") == "NEWS_MEDIA", f"{st} {nres}")
st, signals = call("GET", f"{CP}/api/counterparties/{news_id}/news")
signals = signals or []
check("both stories raised a reviewable item (200)", st == 200 and len(signals) == 2, f"{st} {len(signals)}")
check("every news signal is advisory=true and PENDING_REVIEW",
      all(s.get("advisory") is True and s.get("reviewStatus") == "PENDING_REVIEW" for s in signals),
      str([(s.get("advisory"), s.get("reviewStatus")) for s in signals]))
check("news signals carry provenance (NEWS_MEDIA / vendor / source reference)",
      all(s.get("sourceSystem") == "NEWS_MEDIA" and s.get("sourceVendor") == "newsdesk"
          and s.get("sourceReference") == news_key for s in signals), str(signals))
check("the headline round-trips in clear through the API (encrypted only at rest)",
      any("sanctions probe" in str(s.get("headline", "")) for s in signals),
      str([s.get("headline") for s in signals]))
adverse = next((s for s in signals if "sanctions probe" in str(s.get("headline", ""))), None)
check("the adverse story is deterministically categorised REGULATORY with a NEGATIVE tone",
      adverse is not None and adverse.get("category") == "REGULATORY"
      and adverse.get("sentiment") == "NEGATIVE", str(adverse))
benign = next((s for s in signals if "second plant" in str(s.get("headline", ""))), None)
check("the benign story is categorised GENERAL / NEUTRAL (no over-flagging)",
      benign is not None and benign.get("category") == "GENERAL" and benign.get("sentiment") == "NEUTRAL",
      str(benign))

print("\n== 12b. A news item creates NO screening hit and moves NO rating / grade / KYC state ==")
st, hits_after = call("GET", f"{CP}/api/counterparties/{news_id}/screening")
check("screening hit list BYTE-IDENTICAL after the news ingest (no hit created)",
      hits_snapshot == hits_after, "screening list changed")
st, cp_after = call("GET", f"{CP}/api/counterparties/{news_id}")
check("counterparty record BYTE-IDENTICAL after the news ingest (KYC state untouched)",
      cp_snapshot == cp_after, "counterparty changed")
check("no rating / grade / PD field appeared from a news ingest",
      not any(k in (cp_after or {}) for k in ("rating", "grade", "pd", "internalGrade")),
      str(list((cp_after or {}).keys())))

print("\n== 12c. Human review dispositions the signal and NOTHING else ==")
st, rev = call("POST", f"{CP}/api/counterparties/news/{adverse['id']}/review",
               {"disposition": "REFERRED_TO_COMPLIANCE", "note": "passing to compliance for a look"},
               actor="compliance.ops")
rev = rev or {}
check("review recorded with the named human + disposition",
      st == 200 and rev.get("reviewStatus") == "REFERRED_TO_COMPLIANCE"
      and rev.get("reviewedBy") == "compliance.ops", f"{st} {rev}")
st, hits_after2 = call("GET", f"{CP}/api/counterparties/{news_id}/screening")
check("a REFERRED_TO_COMPLIANCE review still creates NO screening hit",
      hits_snapshot == hits_after2, "screening list changed")
check("no screening hit was auto-RESOLVED either (dispositions byte-identical)",
      [h.get("disposition") for h in (hits_snapshot or [])]
      == [h.get("disposition") for h in (hits_after2 or [])],
      f"{[h.get('disposition') for h in (hits_snapshot or [])]} vs "
      f"{[h.get('disposition') for h in (hits_after2 or [])]}")
st, cp_after2 = call("GET", f"{CP}/api/counterparties/{news_id}")
check("counterparty record still BYTE-IDENTICAL after the review", cp_snapshot == cp_after2,
      "counterparty changed")
st, _ = call("POST", f"{CP}/api/counterparties/news/{benign['id']}/review",
             {"disposition": "NOT_RELEVANT", "note": "routine capex story"}, actor="compliance.ops")
check("the benign signal closes as NOT_RELEVANT", st == 200, f"{st}")
st, pending = call("GET", f"{CP}/api/counterparties/{news_id}/news")
check("the review queue is now empty (both items dispositioned)", len(pending or []) == 0,
      str(len(pending or [])))
st, allsig = call("GET", f"{CP}/api/counterparties/{news_id}/news?all=true")
check("closed signals remain visible with ?all=true (append-only history)", len(allsig or []) == 2,
      str(len(allsig or [])))
st, bad_disp = call("POST", f"{CP}/api/counterparties/news/{adverse['id']}/review",
                    {"disposition": "CLEAR_THE_SCREENING_HIT"}, actor="compliance.ops")
check("an out-of-vocabulary disposition is refused (400)", st == 400, f"{st} {bad_disp}")
st, _ = call("POST", f"{CP}/api/counterparties/news/{benign['id']}/review",
             {"disposition": "NOTED"}, actor="compliance.ops")
check("re-reviewing a closed signal is refused (409)", st == 409, f"{st}")

print("\n== 12d. The keyword classifier does not flag an obligor for its OWN NAME ==")
# The subject name is stripped from the haystack before matching, and every keyword is anchored at a
# word start — so "Probe Logistics" does not make every story about itself REGULATORY/NEGATIVE.
name_id, name_ref = new_cp(sfx + "K")
st, kres3 = call("POST", f"{CP}/api/counterparties/{name_id}/ingest/news", {
    "source": "NEWS_MEDIA", "vendor": "newsdesk", "idempotencyKey": f"NEWS-{sfx}-NAME",
    "payloadVersion": "1.0",
    "payload": {"entityName": "Probe Logistics Ltd", "stories": [
        {"headline": "Probe Logistics Ltd opens a new depot in Pune",
         "body": "Probe Logistics Ltd has commissioned a depot; management is afraid of nothing.",
         "link": "https://news.example/9", "publisher": "Wire Daily", "publishedOn": "2026-08-05",
         "topic": None, "tone": None, "score": 0.18}]}}, actor="rm.alice")
check("the name-collision story ingested", st == 200 and (kres3 or {}).get("accepted") is True, f"{st} {kres3}")
st, ksig = call("GET", f"{CP}/api/counterparties/{name_id}/news")
ksig = ksig or []
check("a benign story about 'Probe Logistics' is GENERAL / NEUTRAL, not REGULATORY / NEGATIVE",
      len(ksig) == 1 and ksig[0].get("category") == "GENERAL" and ksig[0].get("sentiment") == "NEUTRAL",
      str(ksig))

print("\n== 12e. A payload that raises NOTHING does not burn the idempotency key ==")
empty_key = f"NEWS-{sfx}-EMPTY"
st, eres = call("POST", f"{CP}/api/counterparties/{name_id}/ingest/news", {
    "source": "NEWS_MEDIA", "vendor": "newsdesk", "idempotencyKey": empty_key, "payloadVersion": "1.0",
    "payload": {"entityName": "Probe Logistics Ltd",
                "stories": [{"headline": None, "body": "no headline", "link": None, "publisher": None,
                             "publishedOn": None, "topic": None, "tone": None, "score": None}]}},
    actor="rm.alice")
eres = eres or {}
check("a headline-less story is dropped WITH a warning, not silently",
      st == 200 and any("no headline" in w or "headline" in w for w in (eres.get("warnings") or [])),
      f"{st} {eres}")
check("the warnings say the idempotency key was NOT consumed",
      any("NOT consumed" in w for w in (eres.get("warnings") or [])), str(eres.get("warnings")))
st, fixed = call("POST", f"{CP}/api/counterparties/{name_id}/ingest/news", {
    "source": "NEWS_MEDIA", "vendor": "newsdesk", "idempotencyKey": empty_key, "payloadVersion": "1.0",
    "payload": {"entityName": "Probe Logistics Ltd", "stories": [
        {"headline": "Probe Logistics Ltd faces a regulator investigation",
         "body": "Corrected re-send under the same key.", "link": "https://news.example/10",
         "publisher": "Wire Daily", "publishedOn": "2026-08-06", "topic": None, "tone": None,
         "score": 0.61}]}}, actor="rm.alice")
fixed = fixed or {}
check("the CORRECTED payload is accepted under the same key (not swallowed as a replay)",
      st == 200 and fixed.get("accepted") is True and fixed.get("duplicate") is False, f"{st} {fixed}")
st, ksig2 = call("GET", f"{CP}/api/counterparties/{name_id}/news")
check("the corrected story is now a reviewable signal", len(ksig2 or []) == 2, str(len(ksig2 or [])))
check("and the corrected adverse story IS categorised REGULATORY",
      any(n.get("category") == "REGULATORY" for n in (ksig2 or [])),
      str([n.get("category") for n in (ksig2 or [])]))

print("\n== 12f. News idempotency + simulated-by-default pull ==")
news_replay = json.loads(json.dumps(news_env))
news_replay["payload"]["stories"] = [news_replay["payload"]["stories"][0]]
st, nres2 = call("POST", f"{CP}/api/counterparties/{news_id}/ingest/news", news_replay, actor="rm.alice")
check("news replay returns duplicate=true", st == 200 and (nres2 or {}).get("duplicate") is True,
      f"{st} {nres2}")
st, allsig2 = call("GET", f"{CP}/api/counterparties/{news_id}/news?all=true")
check("the replay created no third signal", len(allsig2 or []) == 2, str(len(allsig2 or [])))
st, npull = call("POST", f"{CP}/api/counterparties/{sim_id}/ingest/news/pull", actor="rm.bob")
check("news pull accepted (200)", st == 200 and (npull or {}).get("accepted") is True, f"{st} {npull}")
st, nsig = call("GET", f"{CP}/api/counterparties/{sim_id}/news")
nsig = nsig or []
check("pulled news signals are marked simulated (no vendor configured)",
      len(nsig) >= 1 and all(s.get("simulated") is True
                             and "simulated" in str(s.get("sourceVendor", "")).lower() for s in nsig),
      str([(s.get("simulated"), s.get("sourceVendor")) for s in nsig]))
check("pulled news signals still require human review",
      all(s.get("reviewStatus") == "PENDING_REVIEW" for s in nsig),
      str([s.get("reviewStatus") for s in nsig]))

# ============================================================ 13. AUDIT
print("\n== 13. Every write is audited with the RIGHT actor type ==")


def events(ref):
    st_, evts = call("GET", f"{CP}/api/audit/subject?type=Counterparty&id={ref}")
    return evts or []


def find(evts, event_type):
    return [e for e in evts if e.get("eventType") == event_type]


gov_events = events(gov_ref)
ing = find(gov_events, "REGISTRY_INGESTED")
check("the registry ingest is audited as HUMAN, naming the triggering actor",
      len(ing) >= 1 and ing[0].get("actorType") == "HUMAN" and ing[0].get("actor") == "rm.alice",
      str(ing[:1]))
check("the ingest audit detail records advisory=true and profileFieldsWritten=0",
      len(ing) >= 1 and (ing[0].get("detail") or {}).get("advisory") is True
      and str((ing[0].get("detail") or {}).get("profileFieldsWritten")) == "0", str(ing[:1]))
mapped = find(gov_events, "AUTOPOPULATE_FIELDS_SOURCED")
check("the deterministic field MAPPING is audited as SYSTEM (no model in the path)",
      len(mapped) >= 1 and mapped[0].get("actorType") == "SYSTEM", str(mapped[:1]))
acc_ev = find(gov_events, "AUTOPOPULATE_FIELD_ACCEPTED")
check("the accept gate is audited as HUMAN, naming the accepting human",
      len(acc_ev) >= 1 and acc_ev[0].get("actorType") == "HUMAN" and acc_ev[0].get("actor") == "rm.alice",
      str(acc_ev[:1]))
rej_ev = find(gov_events, "AUTOPOPULATE_FIELD_REJECTED")
check("the reject gate is audited as HUMAN", len(rej_ev) >= 1 and rej_ev[0].get("actorType") == "HUMAN",
      str(rej_ev[:1]))

sim_events = events(sim_ref)
check("the inbound source document is audited as HUMAN",
      any(e.get("actorType") == "HUMAN" for e in find(sim_events, "SOURCE_DOCUMENT_INGESTED")),
      str(find(sim_events, "SOURCE_DOCUMENT_INGESTED")[:1]))
# The bytes went through the SHARED DMS lane, so that lane stamped its own StoredDocument-subject
# event too — the proof there is one document store, not a private second one.
st, dms_evts = call("GET", f"{CP}/api/audit/subject?type=StoredDocument"
                    + f"&id={link.get('storedDocumentId')}")
dms_evts = dms_evts or []
check("the shared DMS lane stamped its own DOCUMENT_STORED event for the same document id",
      st == 200 and any(e.get("eventType") == "DOCUMENT_STORED" and e.get("actorType") == "HUMAN"
                        for e in dms_evts), f"{st} {dms_evts[:1]}")
check("the DMS event names the human who triggered the fetch (cad.ops), not a synthetic principal",
      any(e.get("actor") == "cad.ops" for e in dms_evts if e.get("eventType") == "DOCUMENT_STORED"),
      str([e.get("actor") for e in dms_evts]))

news_events = events(news_ref)
ni = find(news_events, "NEWS_INGESTED")
check("the news ingest is audited as HUMAN with screeningHitsCreated=0",
      len(ni) >= 1 and ni[0].get("actorType") == "HUMAN"
      and str((ni[0].get("detail") or {}).get("screeningHitsCreated")) == "0", str(ni[:1]))
nr = find(news_events, "NEWS_SIGNAL_REVIEWED")
check("the news review is audited as HUMAN, naming the reviewer",
      len(nr) >= 1 and nr[0].get("actorType") == "HUMAN"
      and any(e.get("actor") == "compliance.ops" for e in nr), str(nr[:1]))
check("the news review audit records that no screening hit was created or resolved",
      len(nr) >= 1 and str((nr[0].get("detail") or {}).get("screeningHitsCreated")) == "0"
      and str((nr[0].get("detail") or {}).get("screeningHitsResolved")) == "0", str(nr[:1]))

run_events = events(run_ref)
check("the combined auto-populate run is audited as HUMAN with profileFieldsWritten=0",
      any(e.get("actorType") == "HUMAN"
          and str((e.get("detail") or {}).get("profileFieldsWritten")) == "0"
          for e in find(run_events, "PROFILE_AUTOPOPULATE_RUN")),
      str(find(run_events, "PROFILE_AUTOPOPULATE_RUN")[:1]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
