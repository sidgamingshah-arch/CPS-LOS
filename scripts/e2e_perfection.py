#!/usr/bin/env python3
"""
Mortgage / MOE security-perfection — e2e (decision-service, via the gateway).

Proves the Wave-2 perfection module end-to-end:
  1. Seed the CHECKLIST_MASTER PERFECTION_MOE row (maker → checker, SoD).
  2. Create a case → steps are materialised IN ORDER from the master (version pinned).
  3. Steps are role-gated SERVER-SIDE: the actual X-Actor must HOLD the step's ownerRole in the
     ACTOR_ROLE directory — a spoofed request-body role that merely MATCHES the ownerRole is still
     rejected (403); the genuine role-holder completes it. The body role is a display hint only.
  4. A VENDOR step raises an EXTERNAL_VENDOR QueryThread; the vendor report returns via
     the existing external-response callback.
  5. MOE-vetting SoD: vetting by the MOE-execution actor → 403 forbiddenAutonomy.
  6. Case flips to COMPLETED once every step is DONE / WAIVED.
  7. The OPTIONAL limit-release gate is DEFAULT-OFF: a flow with NO perfectionRequired config
     releases exactly as before — even with an INCOMPLETE perfection case linked to the deal.
  8. The CAD checklist is resolved BY PRODUCT x SECURITY (CadService.resolveChecklist), not "the
     first CHECKLIST_MASTER key containing SECURED" for every deal: a TERM_LOAN x PROPERTY deal gets
     TERM_LOAN:PROPERTY (mortgage + title items), WORKING_CAPITAL x RECEIVABLES the hypothecation
     items, an unsecured deal *:NONE — which still carries the CAD_BASE documents and cannot complete
     empty — an alias-typed facility (LC) resolves canonically to LETTER_OF_CREDIT:* and says so, a
     second facility with no collateral of its own resolves separately and the items union without
     duplicates, a facility type with no record falls back to LEGACY CORP_TERM_LOAN_SECURED labelled,
     and a deal origination does not hold is labelled FALLBACK; the perfection / limit-release gate is
     unchanged; and the rating + pricing of record are byte-identical across the CAD open.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0
NONCE = str(int(time.time()))


def call(method, path, body=None, actor="cad.ops"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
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


MOE_STEPS = [
    {"key": "TITLE_SEARCH", "title": "Title search report (master)", "ownerRole": "LEGAL"},
    {"key": "LEGAL_OPINION", "title": "Legal opinion on title (master)", "ownerRole": "LEGAL"},
    {"key": "VALUATION", "title": "Property valuation (master)", "ownerRole": "VENDOR"},
    {"key": "MOE_EXECUTION", "title": "MOE execution (master)", "ownerRole": "LMO"},
    {"key": "MOE_VETTING", "title": "MOE vetting (master)", "ownerRole": "CAD_OPS"},
    {"key": "CERSAI_FILING", "title": "CERSAI charge filing (master)", "ownerRole": "CAD_OPS"},
]


print("== 1. Seed CHECKLIST_MASTER PERFECTION_MOE (maker -> checker, SoD) ==")
st, sub = call("POST", "/config/api/masters/CHECKLIST_MASTER",
               {"recordKey": "PERFECTION_MOE", "payload": {"steps": MOE_STEPS}}, actor="master.maker")
sub = must(st, sub, "submit PERFECTION_MOE")
check("PERFECTION_MOE submitted PENDING_APPROVAL", sub["status"] == "PENDING_APPROVAL", sub.get("status"))
rec_id = sub["id"]
# SoD: maker cannot self-approve
st, sod = call("POST", f"/config/api/masters/records/{rec_id}/approve", actor="master.maker")
check("maker cannot self-approve the master (403)", st == 403, f"{st}")
st, appr = call("POST", f"/config/api/masters/records/{rec_id}/approve", actor="master.checker")
appr = must(st, appr, "approve PERFECTION_MOE")
check("PERFECTION_MOE ACTIVE after checker approval", appr["status"] == "ACTIVE", appr.get("status"))
master_version = appr["version"]


def seed_actor_role(actor, roles):
    """Grant an actor its step-owner role(s) via the ACTOR_ROLE master (maker -> checker, SoD)."""
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": actor, "jurisdiction": None,
                    "payload": {"displayName": actor, "roles": roles}}, actor="config.admin")
    rec = must(st, rec, f"submit ACTOR_ROLE {actor}")
    st, _ = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")
    must(st, _, f"approve ACTOR_ROLE {actor}")


print("== 1b. Seed step-owner ACTOR_ROLE grants — role is verified server-side, the body role is NOT trusted ==")
# The step actors must actually HOLD the step's ownerRole in the ACTOR_ROLE directory. legal.counsel
# already holds LEGAL (seeded). lmo.user is granted LMO AND CAD_OPS so it can PASS the MOE-vetting
# role gate — that isolates the MOE-vetting SoD (§5) from the role gate (it is blocked because it
# performed the execution, not for lacking the role).
seed_actor_role("cad.ops", ["CAD_OPS"])
seed_actor_role("lmo.user", ["LMO", "CAD_OPS"])
seed_actor_role("vendor.user", ["VENDOR"])
st, inv = call("POST", "/decision/api/governance/rbac/cache/invalidate")
check("decision-service RBAC cache invalidated so the grants take effect",
      st == 200 and inv.get("invalidated") is True, f"{st} {inv}")

print("== 2. Create a perfection case -> steps materialised IN ORDER from the master ==")
subject = f"COL-{NONCE}"
st, cv = call("POST", "/decision/api/perfection/cases",
              {"subjectType": "COLLATERAL", "subjectRef": subject, "applicationRef": f"PERF-APP-{NONCE}"},
              actor="cad.ops")
cv = must(st, cv, "create case")
case = cv["perfectionCase"]
perf_ref = case["perfRef"]
steps = cv["steps"]
check("perfRef generated PRF-XXXXXX", perf_ref.startswith("PRF-") and len(perf_ref) == 10, perf_ref)
check("case opens OPEN", case["status"] == "OPEN", case["status"])
check("6 steps materialised", len(steps) == 6, len(steps))
check("steps in order with keys from the master",
      [s["stepKey"] for s in steps] == [m["key"] for m in MOE_STEPS],
      [s["stepKey"] for s in steps])
check("step titles came from the master (not the built-in fallback)",
      [s["title"] for s in steps] == [m["title"] for m in MOE_STEPS],
      [s["title"] for s in steps])
check("step order 0..5", [s["stepOrder"] for s in steps] == list(range(6)),
      [s["stepOrder"] for s in steps])
check("master version pinned onto the case", case.get("masterVersion") == master_version,
      f"{case.get('masterVersion')} vs {master_version}")

print("== 3. Steps are role-gated to the ACTOR's real ACTOR_ROLE (the request-body role is NOT trusted) ==")
# NEGATIVE (the crux of the fix): an actor who does NOT hold the owner role is rejected EVEN WHEN the
# request-body role string matches the step's ownerRole. rm.user holds RM only, not LEGAL — a spoofed
# body role "LEGAL" must not let it through.
st, wr = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/TITLE_SEARCH/complete",
              {"role": "LEGAL", "evidence": "spoofed"}, actor="rm.user")
check("actor lacking the role rejected despite a MATCHING body role (403)", st == 403, f"{st} {wr}")
check("403 is a real ACTOR_ROLE denial (body role not trusted)",
      ("ACTOR_ROLE" in str(wr)) or ("not trusted" in str(wr)), str(wr)[:220])
# Correct role -> DONE (the body role is only a display hint; the actor genuinely holds LEGAL)
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/TITLE_SEARCH/complete",
              {"role": "LEGAL", "evidence": "DMS-TS-1"}, actor="legal.counsel")
ok = must(st, ok, "complete TITLE_SEARCH")
ts = next(s for s in ok["steps"] if s["stepKey"] == "TITLE_SEARCH")
check("TITLE_SEARCH DONE by LEGAL", ts["status"] == "DONE" and ts["completedBy"] == "legal.counsel", ts)
check("case moved to IN_PROGRESS after first action", ok["perfectionCase"]["status"] == "IN_PROGRESS",
      ok["perfectionCase"]["status"])
# LEGAL_OPINION (LEGAL) -> DONE
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/LEGAL_OPINION/complete",
              {"role": "LEGAL", "evidence": "DMS-LO-1"}, actor="legal.counsel")
must(st, ok, "complete LEGAL_OPINION")

print("== 4. VENDOR step raises an EXTERNAL_VENDOR query; report returns via external-response ==")
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/VALUATION/vendor-rfq",
              {"vendorId": "acme.valuers", "question": "Please provide the valuation certificate."},
              actor="cad.ops")
ok = must(st, ok, "vendor rfq")
val = next(s for s in ok["steps"] if s["stepKey"] == "VALUATION")
q_ref = val["vendorQueryRef"]
check("VALUATION step stored a vendorQueryRef", bool(q_ref) and q_ref.startswith("QRY-"), q_ref)
st, q = call("GET", f"/decision/api/queries/{q_ref}")
q = must(st, q, "get vendor query")
check("query is an EXTERNAL_VENDOR thread, OPEN", q["thread"]["channel"] == "EXTERNAL_VENDOR"
      and q["thread"]["status"] == "OPEN", q["thread"])
# Fix 1: external-response now requires the one-time token from the RFI callback link. The
# vendor RFQ raised the thread internally, so we read the token off the outbound RFI notification.
st, notes = call("GET", f"/decision/api/notifications?eventType=RFI_REQUEST&subjectRef={q_ref}")
notes = must(st, notes, "list vendor RFI notification")
vtoken = (notes[0].get("vars") or {}).get("responseToken") if notes else None
check("vendor RFI notification carries the one-time response token", bool(vtoken), notes)
# Vendor report returns via the tokenised external-response callback
st, q = call("POST", f"/decision/api/queries/{q_ref}/external-response?token={vtoken}",
             {"body": "Valuation INR 4.2cr, valid to 2027.", "from": "acme.valuers"}, actor="portal.callback")
q = must(st, q, "external response")
check("external-response flips the query to RESPONDED", q["thread"]["status"] == "RESPONDED", q["thread"]["status"])
check("an inbound vendor message was appended", any(m.get("inbound") for m in q["messages"]), q["messages"])
# Now the VENDOR-owned step is completed (role VENDOR)
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/VALUATION/complete",
              {"role": "VENDOR", "evidence": q_ref}, actor="vendor.user")
ok = must(st, ok, "complete VALUATION")
check("VALUATION DONE by VENDOR", next(s for s in ok["steps"] if s["stepKey"] == "VALUATION")["status"] == "DONE")

print("== 5. MOE execution, then MOE-vetting SoD (vetting != execution actor) ==")
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/MOE_EXECUTION/complete",
              {"role": "LMO", "evidence": "DMS-MOE-1"}, actor="lmo.user")
ok = must(st, ok, "complete MOE_EXECUTION")
check("MOE_EXECUTION DONE by LMO (lmo.user)",
      next(s for s in ok["steps"] if s["stepKey"] == "MOE_EXECUTION")["completedBy"] == "lmo.user")
# SoD isolated from the role gate: lmo.user ALSO holds CAD_OPS (seeded above), so it PASSES the
# vetting role gate — yet is still blocked because it performed the MOE execution (segregation of duties).
st, sod = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/MOE_VETTING/complete",
               {"role": "CAD_OPS", "evidence": "x"}, actor="lmo.user")
check("MOE-vetting by the execution actor -> 403 (SoD, not merely the role gate)",
      st == 403 and "segregation" in str(sod).lower(), f"{st} {sod}")
# A different CAD_OPS actor vets successfully
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/MOE_VETTING/complete",
              {"role": "CAD_OPS", "evidence": "DMS-VET-1"}, actor="cad.ops")
ok = must(st, ok, "complete MOE_VETTING")
check("MOE_VETTING DONE by a different CAD_OPS actor",
      next(s for s in ok["steps"] if s["stepKey"] == "MOE_VETTING")["status"] == "DONE")

print("== 6. Case COMPLETED once every step is DONE / WAIVED ==")
st, ok = call("POST", f"/decision/api/perfection/cases/{perf_ref}/steps/CERSAI_FILING/complete",
              {"role": "CAD_OPS", "evidence": "CERSAI-REF-1"}, actor="cad.ops")
ok = must(st, ok, "complete CERSAI_FILING")
check("case COMPLETED after last step", ok["perfectionCase"]["status"] == "COMPLETED",
      ok["perfectionCase"]["status"])
st, fin = call("GET", f"/decision/api/perfection/cases/{perf_ref}")
check("GET reflects COMPLETED + all steps terminal", fin["perfectionCase"]["status"] == "COMPLETED"
      and all(s["status"] in ("DONE", "WAIVED") for s in fin["steps"]),
      [s["status"] for s in fin["steps"]])

print("== 7. DEFAULT-OFF limit-release gate: no perfectionRequired -> release unchanged ==")
# A fresh deal with an INCOMPLETE perfection case linked. With perfectionRequired ABSENT
# (every seeded DOA pack), CAD limit-release must succeed exactly as before — the incomplete
# perfection case must NOT block, proving the gate is genuinely default-off.
gate_app = f"PERF-GATE-{NONCE}"
st, gcase = call("POST", "/decision/api/perfection/cases",
                 {"subjectType": "FACILITY", "subjectRef": f"FAC-{NONCE}", "applicationRef": gate_app},
                 actor="cad.ops")
gcase = must(st, gcase, "create gate perfection case")
check("gate perfection case is NOT completed (still OPEN)", gcase["perfectionCase"]["status"] == "OPEN",
      gcase["perfectionCase"]["status"])
# Stand up a CAD case for the same deal and drive it to a limit release.
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": gate_app, "counterpartyName": "Gatehouse Ltd", "cpType": "NEW"}, actor="cad.officer")
cad = must(st, cad, "open CAD case")
cad_id = cad["cadCase"]["id"]
for it in cad["items"]:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-G"}, actor="cad.officer")
st, comp = call("POST", f"/decision/api/cad/cases/{cad_id}/complete", actor="cad.officer")
comp = must(st, comp, "complete CAD case")
check("CAD case completed", comp["cadCase"]["status"] == "COMPLETED", comp["cadCase"]["status"])
st, rel = call("POST", f"/decision/api/cad/cases/{cad_id}/limit-release",
               {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True, "comment": "ok"},
               actor="cad.officer")
check("DEFAULT-OFF: limit-release succeeds despite an incomplete perfection case",
      st == 200 and rel["cadCase"]["status"] == "LIMIT_RELEASED", f"{st} {rel}")
check("...and that deal (unknown to origination) is LABELLED FALLBACK, never a silent pick",
      str(cad["cadCase"].get("checklistKey") or "").startswith("FALLBACK:"), str(cad["cadCase"].get("checklistKey")))


# =============================================================================================
print("== 8. CAD checklist BY PRODUCT x SECURITY ==")
# Every deal used to get the first ACTIVE CHECKLIST_MASTER whose key contained "SECURED". The case
# is now resolved per facility: '<FT>:<SEC>' > '<FT>:*' > '*:<SEC>' > LEGACY CORP_TERM_LOAN_SECURED,
# the facility type LITERAL_THEN_CANONICAL, the base documents (CAD_BASE) first, de-duplicated.


def new_deal(tag, facility_type, collateral_type=None, collateral_value=None, amount=200_000_000):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"CAD Checklist {tag} {NONCE} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"CADCK{tag}{NONCE}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False},
        actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": facility_type,
            "requestedAmount": amount, "currency": "INR", "tenorMonths": 48, "purpose": f"CAD checklist {tag}",
            "secured": collateral_type is not None}
    if collateral_type is not None:
        body["collateralType"] = collateral_type
        body["collateralValue"] = collateral_value or amount * 1.2
    st, app = call("POST", "/origination/api/applications", body, actor="rm.user")
    return must(st, app, f"application {tag}")["reference"], cp["legalName"]


def open_cad(ref, name):
    st, v = call("POST", "/decision/api/cad/cases",
                 {"applicationRef": ref, "counterpartyName": name, "cpType": "NEW"}, actor="cad.officer")
    return must(st, v, f"open CAD case on {ref}")


def descs(view):
    return [i["description"] for i in view["items"]]


def has(view, needle):
    return any(needle.lower() in d.lower() for d in descs(view))


def cad_initiated(ref):
    st, t = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    t = t if st == 200 and isinstance(t, list) else []
    return [e for e in t if e.get("eventType") == "CAD_INITIATED"]


def last_detail(events):
    return (events[-1].get("detail") or {}) if events else {}


BASE_DOCS = ("Sanction letter", "Facility agreement", "Board resolution")


def figures_of_record(ref):
    """The deal's authoritative figures through GET /risk/api/risk/{ref} (the summary every caller reads)."""
    st, rs = call("GET", f"/risk/api/risk/{ref}")
    if st != 200 or not isinstance(rs, dict) or not isinstance(rs.get("rating"), dict) \
            or not isinstance(rs.get("pricing"), dict):
        return st, None
    r, p = rs["rating"], rs["pricing"]
    return st, json.dumps({"finalGrade": r.get("finalGrade"), "pd": r.get("pd"), "lgd": r.get("lgd"),
                           "recommendedRate": p.get("recommendedRate"), "raroc": p.get("raroc"),
                           "rating": r, "pricing": p}, sort_keys=True)


def rate_and_price(ref):
    def line(v):
        return {"value": v, "sourceDocument": f"cad_ck_{NONCE}.pdf", "sourcePage": "P1",
                "coordinates": "tbl1", "confidence": 0.95}

    def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
        return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
            "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
            "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
            "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
            "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
            "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}

    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 5e9, 3.2e9, 0.9e9, 0.15e9, 6e9, 2.5e9, 0.6e9, 1.5e9, 0.5e9, 1.2e9, 2.8e9, 0.7e9),
        per("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.16e9, 5.6e9, 2.3e9, 0.5e9, 1.45e9, 0.55e9, 1.25e9, 2.5e9, 0.6e9),
    ]}, actor="analyst.user"), f"spread {ref}")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


st, ck_all = call("GET", "/config/api/masters/CHECKLIST_MASTER")
ck_keys = {m["recordKey"] for m in must(st, ck_all, "list CHECKLIST_MASTER")}
SHIPPED = {"CAD_BASE", "TERM_LOAN:PROPERTY", "WORKING_CAPITAL:RECEIVABLES", "CASH_CREDIT:RECEIVABLES",
           "*:CASH", "*:NONE", "BANK_GUARANTEE:*", "LETTER_OF_CREDIT:*", "CORP_TERM_LOAN_SECURED"}
check("the shipped product x security records are ACTIVE (CAD_BASE, TERM_LOAN:PROPERTY, *:NONE, ...)",
      SHIPPED <= ck_keys, str(sorted(SHIPPED - ck_keys)))
check("no new key carries the substring 'SECURED' — CORP_TERM_LOAN_SECURED stays the only one",
      sorted(k for k in ck_keys if "SECURED" in k) == ["CORP_TERM_LOAN_SECURED"],
      str(sorted(k for k in ck_keys if "SECURED" in k)))

print("-- 8a. TERM_LOAN x PROPERTY (rated + priced: the figures of record across the CAD open) --")
ref_tl, name_tl = new_deal("TLP", "TERM_LOAN", "PROPERTY", 300_000_000)
rate_and_price(ref_tl)
st0, fig0 = figures_of_record(ref_tl)
check("non-vacuity: the TERM_LOAN deal's risk summary is 200 with a rating AND a pricing of record",
      st0 == 200 and fig0 is not None, f"HTTP {st0}")
tl = open_cad(ref_tl, name_tl)
check("TERM_LOAN x PROPERTY -> checklistKey contains TERM_LOAN:PROPERTY",
      "TERM_LOAN:PROPERTY" in (tl["cadCase"].get("checklistKey") or ""), str(tl["cadCase"].get("checklistKey")))
check("...with the mortgage AND the title items", has(tl, "mortgage") and has(tl, "title"), str(descs(tl)))
check("...and the CAD_BASE documents first, each exactly once",
      descs(tl)[:3] == list(BASE_DOCS) and all(descs(tl).count(d) == 1 for d in BASE_DOCS), str(descs(tl)))
check("...and NOT the legacy one-size list (no bare 'Mortgage deed' from CORP_TERM_LOAN_SECURED)",
      "Mortgage deed" not in descs(tl), str(descs(tl)))
det = last_detail(cad_initiated(ref_tl))
fac0 = (det.get("facilities") or [{}])[0]
m0 = (fac0.get("matches") or [{}])[0]
check("CAD_INITIATED carries the per-facility basis (facility type, LINKED security, exact tier)",
      det.get("basis") == "PRODUCT_SECURITY" and fac0.get("facilityType") == "TERM_LOAN"
      and fac0.get("securitySource") == "LINKED" and m0.get("security") == "PROPERTY"
      and m0.get("matchedKey") == "TERM_LOAN:PROPERTY" and m0.get("tier") == "FACILITY_SECURITY",
      str(det))
st1, fig1 = figures_of_record(ref_tl)
check("INVARIANT: rating + pricing of record byte-identical across the CAD open",
      st1 == 200 and fig1 is not None and fig1 == fig0, "figures drifted")
# The perfection gate is unchanged: no perfectionRequired on the seeded packs -> the resolved case
# completes and releases exactly as before.
for it in tl["items"]:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-TLP"}, actor="cad.officer")
st, comp = call("POST", f"/decision/api/cad/cases/{tl['cadCase']['id']}/complete", actor="cad.officer")
check("the resolved case completes once every item is complied",
      st == 200 and comp["cadCase"]["status"] == "COMPLETED", f"{st} {comp}")
st, rel = call("POST", f"/decision/api/cad/cases/{tl['cadCase']['id']}/limit-release",
               {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True, "comment": "ok"},
               actor="cad.officer")
check("perfection gate unchanged (default-off): the resolved case limit-releases as before",
      st == 200 and rel["cadCase"]["status"] == "LIMIT_RELEASED", f"{st} {rel}")
st2, fig2 = figures_of_record(ref_tl)
check("INVARIANT: ...and still byte-identical after the case completed and released",
      st2 == 200 and fig2 == fig0, "figures drifted")

print("-- 8b. WORKING_CAPITAL x RECEIVABLES --")
ref_wc, name_wc = new_deal("WCR", "WORKING_CAPITAL", "RECEIVABLES")
wc = open_cad(ref_wc, name_wc)
check("WORKING_CAPITAL x RECEIVABLES -> checklistKey contains WORKING_CAPITAL:RECEIVABLES",
      "WORKING_CAPITAL:RECEIVABLES" in (wc["cadCase"].get("checklistKey") or ""),
      str(wc["cadCase"].get("checklistKey")))
check("...with the hypothecation items (deed, stock/book-debt statement, ROC CHG-1)",
      has(wc, "hypothecation") and has(wc, "book-debt") and has(wc, "CHG-1"), str(descs(wc)))
check("...and no mortgage item (a receivables line is not a mortgage)", not has(wc, "mortgage"), str(descs(wc)))

print("-- 8c. An UNSECURED deal: *:NONE, base documents only, and it cannot complete empty --")
ref_un, name_un = new_deal("UNS", "TERM_LOAN")
un = open_cad(ref_un, name_un)
check("an unsecured deal matches *:NONE", "*:NONE" in (un["cadCase"].get("checklistKey") or ""),
      str(un["cadCase"].get("checklistKey")))
check("...and its case still carries the base documents (never an empty checklist)",
      descs(un) == list(BASE_DOCS), str(descs(un)))
fac_un = (last_detail(cad_initiated(ref_un)).get("facilities") or [{}])[0]
check("...the basis says why: securitySource NONE, security NONE",
      fac_un.get("securitySource") == "NONE" and fac_un.get("securityTypes") == ["NONE"], str(fac_un))
st, err = call("POST", f"/decision/api/cad/cases/{un['cadCase']['id']}/complete", actor="cad.officer")
check("an unsecured case does NOT complete with nothing complied -> 409 (the human gate holds)",
      st == 409, f"{st} {err}")

print("-- 8d. A facility type with no record falls back to LEGACY, labelled --")
ref_lg, name_lg = new_deal("LEG", "PROJECT_LOAN", "PROPERTY", 400_000_000)
lg = open_cad(ref_lg, name_lg)
check("PROJECT_LOAN x PROPERTY (no record) -> LEGACY:CORP_TERM_LOAN_SECURED, labelled",
      lg["cadCase"].get("checklistKey") == "LEGACY:CORP_TERM_LOAN_SECURED", str(lg["cadCase"].get("checklistKey")))
check("...with the legacy record's items (Mortgage deed, Insurance assignment) after the base documents",
      "Mortgage deed" in descs(lg) and "Insurance assignment" in descs(lg)
      and descs(lg)[:3] == list(BASE_DOCS) and descs(lg).count("Sanction letter") == 1, str(descs(lg)))
det_lg = last_detail(cad_initiated(ref_lg))
check("...and the audit names the basis LEGACY with tier LEGACY on the facility",
      det_lg.get("basis") == "LEGACY"
      and ((det_lg.get("facilities") or [{}])[0].get("matches") or [{}])[0].get("tier") == "LEGACY",
      str(det_lg))

print("-- 8e. An alias-typed facility (LC) resolves through the canonical vocabulary, and says so --")
ref_lc, name_lc = new_deal("ALC", "LC", "CASH", 100_000_000)
lc = open_cad(ref_lc, name_lc)
check("an LC facility reaches LETTER_OF_CREDIT:* (LITERAL_THEN_CANONICAL; <FT>:* beats *:CASH)",
      lc["cadCase"].get("checklistKey") == "LETTER_OF_CREDIT:*", str(lc["cadCase"].get("checklistKey")))
check("...with the counter-indemnity item", has(lc, "counter-indemnity"), str(descs(lc)))
m_lc = (((last_detail(cad_initiated(ref_lc)).get("facilities") or [{}])[0].get("matches")) or [{}])[0]
check("...and the per-facility basis records the alias resolution (LC -> LETTER_OF_CREDIT)",
      m_lc.get("facilityTypeResolvedTo") == "LETTER_OF_CREDIT" and m_lc.get("tier") == "FACILITY_ANY_SECURITY",
      str(m_lc))

print("-- 8f. Two facilities, resolved separately; the items union without duplicates --")
ref_mx, name_mx = new_deal("MIX", "TERM_LOAN", "PROPERTY", 250_000_000)
must(*call("POST", f"/origination/api/applications/{ref_mx}/facilities",
           {"facilityType": "BANK_GUARANTEE", "amount": 50_000_000, "currency": "INR", "tenorMonths": 24,
            "purpose": "performance guarantee"}, actor="rm.user"), "add a BANK_GUARANTEE facility")
mx = open_cad(ref_mx, name_mx)
key_mx = mx["cadCase"].get("checklistKey") or ""
check("the case key joins BOTH matched keys (TERM_LOAN:PROPERTY and BANK_GUARANTEE:*)",
      "TERM_LOAN:PROPERTY" in key_mx and "BANK_GUARANTEE:*" in key_mx, key_mx)
check("...the items are the union: mortgage + counter-indemnity, every description exactly once",
      has(mx, "mortgage") and has(mx, "counter-indemnity")
      and len(descs(mx)) == len({d.lower() for d in descs(mx)}), str(descs(mx)))
facs_mx = last_detail(cad_initiated(ref_mx)).get("facilities") or []
check("...and the guarantee, with no collateral linked to it, resolved on security NONE"
      " (not the term loan's property)",
      len(facs_mx) == 2 and facs_mx[1].get("facilityType") == "BANK_GUARANTEE"
      and facs_mx[1].get("securityTypes") == ["NONE"], str(facs_mx))

print(f"\nperfection e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
