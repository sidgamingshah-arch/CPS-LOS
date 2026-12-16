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
     releases exactly as before — even with an INCOMPLETE perfection case linked to the deal. And the
     CAD CHECKER gate: a deal origination does not hold opens no case (404, nothing saved); complete and
     limit-release need X-Actor (400), a CAD checker role (403 for compliance.officer) and a checker who
     made no item resolved — complied it, or raised the waiver that waived it (403, maker-checker, 8c);
     limits are released only under an APPROVED credit decision (409 NO_APPROVED_DECISION); a case
     carrying a pre-fix FALLBACK key cannot complete (409); a deviation decision needs X-Actor (400); a
     REJECTION disposes only of a deviation still pending its level — a PENDING_L1 one rejects (200), a
     REJECTED one cannot be rejected again and an L2-APPROVED waiver cannot be rejected afterwards (409,
     the waiver stays APPROVED and its item WAIVED).
  8. The CAD checklist is resolved BY PRODUCT x SECURITY (CadService.resolveChecklist), in two
     dimensions whose documents UNION: the product list '<FT>:*' plus, for each security, '<FT>:<SEC>' >
     '*:<SEC>' > LEGACY. A TERM_LOAN x PROPERTY deal gets TERM_LOAN:PROPERTY (mortgage + title items),
     WORKING_CAPITAL x RECEIVABLES the hypothecation items, an unsecured deal *:NONE — which still carries
     the CAD_BASE documents and cannot complete empty — an alias-typed LC on CASH resolves canonically to
     LETTER_OF_CREDIT:* AND *:CASH, a second facility with no collateral of its own resolves separately,
     a facility type with no record falls back to LEGACY CORP_TERM_LOAN_SECURED labelled, a guarantee on
     property keeps its mortgage documents (MIXED) and on a deposit its lien letter, a deal-level cash
     margin counts beside a linked mortgage, and collateral orphaned by a removed facility is applied, not
     dropped; and the rating + pricing of record are byte-identical across the CAD open and release.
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


def raw_call(method, path, body=None):
    """A request with NO X-Actor header at all (call() always sends one)."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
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
    st, _ = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    if st != 200:
        # the scoring-approval policy can route a larger exposure's confirm above CREDIT_OFFICER
        must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro"), f"rating confirm {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="risk.officer"), f"capital {ref}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {ref}")


def approve_deal(ref):
    """Route the (rated) deal and record an APPROVE as routed — the sanction a limit release needs."""
    d = must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {ref}")
    body = {"outcome": "APPROVE", "role": d["requiredAuthority"], "rationale": "CAD e2e sanction"}
    if d.get("committeeMode"):
        for m in ("cro", "credit.officer.bot"):   # both hold CREDIT_COMMITTEE + BOARD_COMMITTEE
            d = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m), f"committee vote {ref}")
            if d.get("status") == "DECIDED":
                break
    else:
        d = must(*call("POST", f"/decision/api/decisions/{ref}/decide", body, actor="credit.officer"), f"decide {ref}")
    return d


RELEASE_BODY = {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True, "comment": "ok"}

print("== 7. DEFAULT-OFF limit-release gate, and the CAD CHECKER gate (role, maker-checker, sanction) ==")
# (a) a deal origination does NOT hold opens NO CAD case — it used to open as FALLBACK, complete and
#     release limits for a deal that does not exist.
ghost = f"PERF-GATE-{NONCE}"
st, r = call("POST", "/decision/api/cad/cases",
             {"applicationRef": ghost, "counterpartyName": "Gatehouse Ltd", "cpType": "NEW"}, actor="cad.officer")
check("a CAD case for an application origination does not hold is 404", st == 404, f"{st} {r}")
st, inbox = call("GET", "/decision/api/cad/cases")
check("...and no cad_cases row was saved for it",
      st == 200 and not any(c.get("applicationRef") == ghost for c in (inbox or [])),
      str([c.get("id") for c in (inbox or []) if c.get("applicationRef") == ghost]))

# (b) a REAL, sanctioned deal with an INCOMPLETE perfection case linked: with perfectionRequired ABSENT
#     (every seeded DOA pack) the incomplete perfection case does not block the release.
gate_ref, gate_name = new_deal("GATE", "TERM_LOAN", "PROPERTY", 60_000_000, amount=40_000_000)
rate_and_price(gate_ref)
gate_dec = approve_deal(gate_ref)
check("non-vacuity: the gate deal's credit decision is DECIDED APPROVE",
      gate_dec.get("status") == "DECIDED" and gate_dec.get("outcome") == "APPROVE", str(gate_dec.get("status")))
st, gcase = call("POST", "/decision/api/perfection/cases",
                 {"subjectType": "FACILITY", "subjectRef": f"FAC-{NONCE}", "applicationRef": gate_ref},
                 actor="cad.ops")
gcase = must(st, gcase, "create gate perfection case")
check("gate perfection case is NOT completed (still OPEN)", gcase["perfectionCase"]["status"] == "OPEN",
      gcase["perfectionCase"]["status"])
cad = open_cad(gate_ref, gate_name)
cad_id = cad["cadCase"]["id"]
# lmo.user HOLDS CAD_OPS (granted in §1b) and complies ONE item, so its refusal below is maker-checker, not
# a missing role; cad.officer (no CAD role) complies the rest; cad.ops (CAD_OPS) complied nothing.
first, rest = cad["items"][0], cad["items"][1:]
must(*call("POST", f"/decision/api/cad/items/{first['id']}", {"status": "COMPLIED", "docRef": "DMS-G0"},
           actor="lmo.user"), "lmo.user complies one item")
for it in rest:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-G"}, actor="cad.officer")
st, r = raw_call("POST", f"/decision/api/cad/cases/{cad_id}/complete")
check("complete with NO X-Actor is 400 (no default principal any more)", st == 400, f"{st} {r}")
st, r = call("POST", f"/decision/api/cad/cases/{cad_id}/complete", actor="compliance.officer")
check("complete by compliance.officer (no CAD checker role) is 403", st == 403, f"{st} {r}")
st, r = call("POST", f"/decision/api/cad/cases/{cad_id}/complete", actor="lmo.user")
check("complete by a CAD_OPS holder who COMPLIED an item is 403 (maker-checker)",
      st == 403 and "complied" in str(r), f"{st} {r}")
st, comp = call("POST", f"/decision/api/cad/cases/{cad_id}/complete", actor="cad.ops")
comp = must(st, comp, "complete CAD case")
check("CAD case completed by the checker (cad.ops)", comp["cadCase"]["status"] == "COMPLETED", comp["cadCase"]["status"])
st, r = raw_call("POST", f"/decision/api/cad/cases/{cad_id}/limit-release", RELEASE_BODY)
check("limit-release with NO X-Actor is 400", st == 400, f"{st} {r}")
st, r = call("POST", f"/decision/api/cad/cases/{cad_id}/limit-release", RELEASE_BODY, actor="compliance.officer")
check("limit-release by compliance.officer is 403", st == 403, f"{st} {r}")
st, r = call("POST", f"/decision/api/cad/cases/{cad_id}/limit-release", RELEASE_BODY, actor="lmo.user")
check("limit-release by the CAD_OPS holder who complied an item is 403 (maker-checker)",
      st == 403 and "complied" in str(r), f"{st} {r}")
st, rel = call("POST", f"/decision/api/cad/cases/{cad_id}/limit-release", RELEASE_BODY, actor="cad.ops")
check("DEFAULT-OFF: limit-release by the checker succeeds despite an incomplete perfection case",
      st == 200 and rel["cadCase"]["status"] == "LIMIT_RELEASED", f"{st} {rel}")
check("...and the case was resolved against the real deal (never a FALLBACK key)",
      not str(cad["cadCase"].get("checklistKey") or "").startswith("FALLBACK"),
      str(cad["cadCase"].get("checklistKey")))

# (c) a case opened on the PRE-FIX labelled fallback (checklist_key FALLBACK:...) is refused. Today's API
#     cannot open one, so the key is planted in the live decision.db; SKIPPED (and said so) without it.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DECISION_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "decision.db")
fb_ref, fb_name = new_deal("FBK", "TERM_LOAN", "PROPERTY", 60_000_000, amount=40_000_000)
fb = open_cad(fb_ref, fb_name)
if not os.path.exists(DECISION_DB):
    print(f"  SKIP  7c needs the live decision.db at {DECISION_DB}; the legacy FALLBACK refusal is NOT asserted")
else:
    import sqlite3
    conn = sqlite3.connect(DECISION_DB, timeout=30)
    try:
        planted = conn.execute("UPDATE cad_cases SET checklist_key = 'FALLBACK:CORP_TERM_LOAN_SECURED'"
                               " WHERE id = ? AND application_ref = ?", (fb["cadCase"]["id"], fb_ref)).rowcount
        conn.commit()
    finally:
        conn.close()
    for it in fb["items"]:
        call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-FB"},
             actor="cad.officer")
    st, r = call("POST", f"/decision/api/cad/cases/{fb['cadCase']['id']}/complete", actor="cad.ops")
    check("a case carrying a legacy FALLBACK key cannot complete (409), every item complied or not",
          planted == 1 and st == 409 and "fallback" in str(r).lower(), f"planted={planted} {st} {r}")


# =============================================================================================
print("== 8. CAD checklist BY PRODUCT x SECURITY ==")
# Resolved per facility in TWO dimensions whose documents UNION: the PRODUCT list '<FT>:*' and, for each
# security attached, '<FT>:<SEC>' > '*:<SEC>' > LEGACY CORP_TERM_LOAN_SECURED (labelled); the facility type
# LITERAL_THEN_CANONICAL, the base documents (CAD_BASE) first, de-duplicated.

st, ck_all = call("GET", "/config/api/masters/CHECKLIST_MASTER")
ck_keys = {m["recordKey"] for m in must(st, ck_all, "list CHECKLIST_MASTER")}
SHIPPED = {"CAD_BASE", "TERM_LOAN:PROPERTY", "WORKING_CAPITAL:RECEIVABLES", "CASH_CREDIT:RECEIVABLES",
           "*:CASH", "*:NONE", "BANK_GUARANTEE:*", "LETTER_OF_CREDIT:*", "CORP_TERM_LOAN_SECURED"}
check("the shipped product x security records are ACTIVE (CAD_BASE, TERM_LOAN:PROPERTY, *:NONE, ...)",
      SHIPPED <= ck_keys, str(sorted(SHIPPED - ck_keys)))
check("no new key carries the substring 'SECURED' — CORP_TERM_LOAN_SECURED stays the only one",
      sorted(k for k in ck_keys if "SECURED" in k) == ["CORP_TERM_LOAN_SECURED"],
      str(sorted(k for k in ck_keys if "SECURED" in k)))
check("non-vacuity: no '*:PROPERTY' or 'BANK_GUARANTEE:PROPERTY' record exists, so a guarantee on property has"
      " no security-specific list (8g)", "*:PROPERTY" not in ck_keys and "BANK_GUARANTEE:PROPERTY" not in ck_keys,
      str(sorted(k for k in ck_keys if "PROPERTY" in k)))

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
      and m0.get("matchedKey") == "TERM_LOAN:PROPERTY" and m0.get("tier") == "FACILITY_SECURITY"
      and (fac0.get("product") or {}).get("tier") == "NONE",
      str(det))
st1, fig1 = figures_of_record(ref_tl)
check("INVARIANT: rating + pricing of record byte-identical across the CAD open",
      st1 == 200 and fig1 is not None and fig1 == fig0, "figures drifted")
# The perfection gate is unchanged: no perfectionRequired on the seeded packs.
for it in tl["items"]:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-TLP"}, actor="cad.officer")
st, comp = call("POST", f"/decision/api/cad/cases/{tl['cadCase']['id']}/complete", actor="cad.ops")
check("the resolved case completes once every item is complied (by the checker)",
      st == 200 and comp["cadCase"]["status"] == "COMPLETED", f"{st} {comp}")
st, r = call("POST", f"/decision/api/cad/cases/{tl['cadCase']['id']}/limit-release", RELEASE_BODY, actor="cad.ops")
check("...but its limits are NOT released while the deal has no credit decision: 409 NO_APPROVED_DECISION",
      st == 409 and "NO_APPROVED_DECISION" in str(r), f"{st} {r}")
approve_deal(ref_tl)
st, rel = call("POST", f"/decision/api/cad/cases/{tl['cadCase']['id']}/limit-release", RELEASE_BODY, actor="cad.ops")
check("once the deal is APPROVED, the completed case limit-releases (perfection gate default-off)",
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
det_un = last_detail(cad_initiated(ref_un))
check("...and no record names TERM_LOAN for NONE, so only the wildcard '*:NONE' spoke: basis WILDCARD, not PRODUCT_SECURITY",
      det_un.get("basis") == "WILDCARD" and fac_un.get("basis") == "WILDCARD" and fac_un.get("productNamed") is False
      and ((fac_un.get("matches") or [{}])[0]).get("tier") == "ANY_FACILITY_SECURITY",
      f"basis={det_un.get('basis')} {fac_un}")
st, err = call("POST", f"/decision/api/cad/cases/{un['cadCase']['id']}/complete", actor="cad.ops")
check("an unsecured case does NOT complete with nothing complied -> 409 (the human gate holds)",
      st == 409, f"{st} {err}")
# MAKER != CHECKER covers a WAIVED item too: its maker is whoever RAISED the deviation that waived it. cad.ops
# (CAD_OPS) raises the waiver on the last item, so its completion is refused on maker-checker — not on a
# missing role — and lmo.user (CAD_OPS, who complied and raised nothing on this case) completes it.
un_items = un["items"]
for it in un_items[:-1]:
    call("POST", f"/decision/api/cad/items/{it['id']}", {"status": "COMPLIED", "docRef": "DMS-UNS"}, actor="cad.officer")


def deviation_of(case_id, dev_id):
    st, v = call("GET", f"/decision/api/cad/cases/{case_id}")
    return next((d for d in ((v or {}).get("deviations") or []) if d.get("id") == dev_id), {}) if st == 200 else {}


def item_of(case_id, item_id):
    st, v = call("GET", f"/decision/api/cad/cases/{case_id}")
    return next((i for i in ((v or {}).get("items") or []) if i.get("id") == item_id), {}) if st == 200 else {}


# A REJECTION disposes only of a deviation still PENDING its level. A first waiver is rejected at L1 (allowed),
# and the rejected deviation cannot be rejected again (409: the reject branch used to have no status guard).
dv0 = must(*call("POST", f"/decision/api/cad/items/{un_items[-1]['id']}/deviation",
                 {"type": "WAIVER", "reason": "first ask: board resolution to follow"}, actor="cad.ops"),
           "raise a first waiver (cad.ops)")
st, rj = call("POST", f"/decision/api/cad/deviations/{dv0['id']}/decision", {"approve": False, "comment": "no: L1"},
              actor="cad.l1")
check("a deviation still PENDING_L1 can be rejected (200 REJECTED)",
      st == 200 and (rj or {}).get("status") == "REJECTED", f"{st} {rj}")
st, rj2 = call("POST", f"/decision/api/cad/deviations/{dv0['id']}/decision",
               {"approve": False, "comment": "second rejection"}, actor="cad.l2")
check("a REJECTED deviation cannot be rejected again (409; its first rejection stands)",
      st == 409 and deviation_of(un["cadCase"]["id"], dv0["id"]).get("decisionComment") == "no: L1",
      f"{st} {rj2} {deviation_of(un['cadCase']['id'], dv0['id'])}")
dv = must(*call("POST", f"/decision/api/cad/items/{un_items[-1]['id']}/deviation",
                {"type": "WAIVER", "reason": "board resolution to follow"}, actor="cad.ops"), "raise a waiver (cad.ops)")
must(*call("POST", f"/decision/api/cad/deviations/{dv['id']}/decision", {"approve": True, "comment": "L1"},
           actor="cad.l1"), "waiver L1")
must(*call("POST", f"/decision/api/cad/deviations/{dv['id']}/decision", {"approve": True, "comment": "L2"},
           actor="cad.l2"), "waiver L2")
st, r = call("POST", f"/decision/api/cad/cases/{un['cadCase']['id']}/complete", actor="cad.ops")
check("the CAD_OPS holder who RAISED the waiver that resolved an item cannot complete the case (403 maker-checker)",
      st == 403 and "waived" in str(r), f"{st} {r}")
st, r = raw_call("POST", f"/decision/api/cad/deviations/{dv['id']}/decision", {"approve": True})
check("a deviation decision with NO X-Actor is 400 (no default 'cad.checker' principal)", st == 400, f"{st} {r}")
st, r = call("POST", f"/decision/api/cad/cases/{un['cadCase']['id']}/complete", actor="lmo.user")
check("...a CAD_OPS checker who made none of its items completes it",
      st == 200 and (r or {}).get("cadCase", {}).get("status") == "COMPLETED", f"{st} {r}")
st, rj3 = call("POST", f"/decision/api/cad/deviations/{dv['id']}/decision",
               {"approve": False, "comment": "late rejection"}, actor="cad.l1")
check("an L2-APPROVED waiver cannot be rejected afterwards (409; the old reject branch accepted it)",
      st == 409 and "APPROVED" in json.dumps(rj3 or {}), f"{st} {rj3}")
check("...the waiver is still APPROVED and its checklist item still WAIVED",
      deviation_of(un["cadCase"]["id"], dv["id"]).get("status") == "APPROVED"
      and item_of(un["cadCase"]["id"], un_items[-1]["id"]).get("status") == "WAIVED",
      f"{deviation_of(un['cadCase']['id'], dv['id']).get('status')} "
      f"{item_of(un['cadCase']['id'], un_items[-1]['id']).get('status')}")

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

print("-- 8d2. An UNKNOWN product whose security hits a wildcard (*:CASH) is WILDCARD, never PRODUCT_SECURITY --")
# PROJECT_LOAN is named by no CHECKLIST_MASTER record (8d's non-vacuity), so nothing about the product
# resolved; its cash security resolved only through the product-agnostic '*:CASH'. The basis used to read
# PRODUCT_SECURITY here, claiming a product x security resolution that never happened (refute minor 4).
check("non-vacuity: no CHECKLIST_MASTER record names PROJECT_LOAN, and '*:CASH' exists",
      not any(k.split(":")[0] == "PROJECT_LOAN" for k in ck_keys) and "*:CASH" in ck_keys,
      str(sorted(k for k in ck_keys if k.startswith("PROJECT_LOAN") or k == "*:CASH")))
ref_wc2, name_wc2 = new_deal("PLC", "PROJECT_LOAN", "CASH", 60_000_000, amount=60_000_000)
wc2 = open_cad(ref_wc2, name_wc2)
det_wc2 = last_detail(cad_initiated(ref_wc2))
f_wc2 = (det_wc2.get("facilities") or [{}])[0]
m_wc2 = (f_wc2.get("matches") or [{}])[0]
check("PROJECT_LOAN x CASH: the case carries the base documents and the '*:CASH' lien letter, not the legacy mortgage list",
      descs(wc2)[:3] == list(BASE_DOCS) and has(wc2, "lien letter") and "Mortgage deed" not in descs(wc2)
      and "*:CASH" in (wc2["cadCase"].get("checklistKey") or ""), f"{descs(wc2)} key={wc2['cadCase'].get('checklistKey')}")
check("...the security matched the wildcard (tier ANY_FACILITY_SECURITY) and the product matched nothing (tier NONE)",
      m_wc2.get("matchedKey") == "*:CASH" and m_wc2.get("tier") == "ANY_FACILITY_SECURITY"
      and (f_wc2.get("product") or {}).get("tier") == "NONE", str(f_wc2))
check("...so the basis is WILDCARD (deal and facility), productNamed false — the old code said PRODUCT_SECURITY",
      det_wc2.get("basis") == "WILDCARD" and f_wc2.get("basis") == "WILDCARD" and f_wc2.get("productNamed") is False,
      f"basis={det_wc2.get('basis')} facility={f_wc2.get('basis')} productNamed={f_wc2.get('productNamed')}")
check("control: TERM_LOAN x PROPERTY (8a) is PRODUCT_SECURITY on the facility too — the record names the product",
      det.get("basis") == "PRODUCT_SECURITY" and fac0.get("basis") == "PRODUCT_SECURITY" and fac0.get("productNamed") is True,
      str({k: fac0.get(k) for k in ("basis", "productNamed")}))
check("control: LEGACY (8d) stays LEGACY on the facility row",
      ((det_lg.get("facilities") or [{}])[0]).get("basis") == "LEGACY", str(det_lg.get("facilities")))

print("-- 8e. An alias-typed facility (LC) on CASH: the product list AND the security list, unioned --")
ref_lc, name_lc = new_deal("ALC", "LC", "CASH", 100_000_000)
lc = open_cad(ref_lc, name_lc)
key_lc = lc["cadCase"].get("checklistKey") or ""
check("an LC facility reaches LETTER_OF_CREDIT:* (LITERAL_THEN_CANONICAL) AND *:CASH — one does not displace"
      " the other", "LETTER_OF_CREDIT:*" in key_lc and "*:CASH" in key_lc, key_lc)
check("...with the counter-indemnity (product) AND the lien letter (security)",
      has(lc, "counter-indemnity") and has(lc, "lien letter"), str(descs(lc)))
det_lc = last_detail(cad_initiated(ref_lc))
f_lc = (det_lc.get("facilities") or [{}])[0]
p_lc = f_lc.get("product") or {}
m_lc = (f_lc.get("matches") or [{}])[0]
check("...the per-facility basis records the alias resolution on the product (LC -> LETTER_OF_CREDIT) and the"
      " security match *:CASH; basis PRODUCT_SECURITY",
      p_lc.get("facilityTypeResolvedTo") == "LETTER_OF_CREDIT" and p_lc.get("tier") == "FACILITY_PRODUCT"
      and m_lc.get("security") == "CASH" and m_lc.get("matchedKey") == "*:CASH"
      and m_lc.get("tier") == "ANY_FACILITY_SECURITY" and det_lc.get("basis") == "PRODUCT_SECURITY",
      str(f_lc))

print("-- 8f. Two facilities, resolved separately; the items union without duplicates --")
ref_mx, name_mx = new_deal("MIX", "TERM_LOAN", "PROPERTY", 250_000_000)
must(*call("POST", f"/origination/api/applications/{ref_mx}/facilities",
           {"facilityType": "BANK_GUARANTEE", "amount": 50_000_000, "currency": "INR", "tenorMonths": 24,
            "purpose": "performance guarantee"}, actor="rm.user"), "add a BANK_GUARANTEE facility")
mx = open_cad(ref_mx, name_mx)
key_mx = mx["cadCase"].get("checklistKey") or ""
check("the case key joins the matched keys (TERM_LOAN:PROPERTY and BANK_GUARANTEE:*)",
      "TERM_LOAN:PROPERTY" in key_mx and "BANK_GUARANTEE:*" in key_mx, key_mx)
check("...the items are the union: mortgage + counter-indemnity, every description exactly once",
      has(mx, "mortgage") and has(mx, "counter-indemnity")
      and len(descs(mx)) == len({d.lower() for d in descs(mx)}), str(descs(mx)))
facs_mx = last_detail(cad_initiated(ref_mx)).get("facilities") or []
check("...and the guarantee, with no collateral linked to it, resolved on security NONE"
      " (not the term loan's property)",
      len(facs_mx) == 2 and facs_mx[1].get("facilityType") == "BANK_GUARANTEE"
      and facs_mx[1].get("securityTypes") == ["NONE"], str(facs_mx))

print("-- 8g. A guarantee SECURED by property / by a deposit keeps its security documents --")
ref_bp, name_bp = new_deal("BGP", "BANK_GUARANTEE", "PROPERTY", 80_000_000, amount=60_000_000)
bp = open_cad(ref_bp, name_bp)
det_bp = last_detail(cad_initiated(ref_bp))
check("BANK_GUARANTEE x PROPERTY: the counter-indemnity AND a mortgage / title item — never the counter-indemnity"
      " alone reported as fully resolved",
      has(bp, "counter-indemnity") and (has(bp, "mortgage") or has(bp, "title"))
      and det_bp.get("basis") != "PRODUCT_SECURITY", f"{descs(bp)} basis={det_bp.get('basis')}")
check("...no security-specific record exists for it, so the security falls back to LEGACY, labelled MIXED",
      det_bp.get("basis") == "MIXED"
      and (((det_bp.get("facilities") or [{}])[0].get("matches") or [{}])[0]).get("tier") == "LEGACY",
      str(det_bp.get("facilities")))
ref_bc, name_bc = new_deal("BGC", "BANK_GUARANTEE", "CASH", 60_000_000, amount=60_000_000)
bc = open_cad(ref_bc, name_bc)
check("BANK_GUARANTEE x CASH: the counter-indemnity AND the '*:CASH' lien letter on the deposit",
      has(bc, "counter-indemnity") and has(bc, "lien letter")
      and last_detail(cad_initiated(ref_bc)).get("basis") == "PRODUCT_SECURITY", str(descs(bc)))


def envelope_collaterals(ref):
    st, env = call("GET", f"/origination/api/applications/{ref}/envelope")
    return must(st, env, f"envelope {ref}").get("collaterals") or []


def all_collateral_accounted(ref):
    """Every collateral of the envelope appears in some facility's securityTypes on CAD_INITIATED."""
    det = last_detail(cad_initiated(ref))
    seen = set()
    for f in det.get("facilities") or []:
        seen.update(f.get("securityTypes") or [])
    cols = envelope_collaterals(ref)
    return bool(cols) and all(str(c.get("collateralType")).upper() in seen for c in cols), cols, det


print("-- 8h. DEAL-LEVEL collateral counts beside LINKED collateral (it used to count only when nothing was linked) --")
ref_dl, name_dl = new_deal("DLC", "TERM_LOAN", "PROPERTY", 80_000_000, amount=60_000_000)
must(*call("POST", f"/origination/api/applications/{ref_dl}/collaterals",
           {"collateralType": "CASH", "description": "cash margin (deal level)", "marketValue": 6_000_000,
            "haircut": 0.0, "perfectionStatus": "PENDING"}, actor="rm.user"), "add a deal-level cash margin")
dl = open_cad(ref_dl, name_dl)
ok_dl, cols_dl, det_dl = all_collateral_accounted(ref_dl)
f_dl = (det_dl.get("facilities") or [{}])[0]
check("non-vacuity: the envelope holds a LINKED property and a DEAL-LEVEL (facilityId null) cash margin",
      any(c.get("collateralType") == "PROPERTY" and c.get("facilityId") is not None for c in cols_dl)
      and any(c.get("collateralType") == "CASH" and c.get("facilityId") is None for c in cols_dl), str(cols_dl))
check("every envelope collateral is accounted for: the term loan resolves on PROPERTY AND CASH",
      ok_dl and set(f_dl.get("securityTypes") or []) >= {"PROPERTY", "CASH"}
      and f_dl.get("securitySource") == "LINKED+DEAL_LEVEL", str(f_dl))
check("...so the checklist carries the mortgage AND the lien letter on the deposit",
      has(dl, "mortgage") and has(dl, "lien letter"), str(descs(dl)))

print("-- 8i. ORPHANED collateral (its facility removed) is not silently dropped --")
ref_or, name_or = new_deal("ORP", "TERM_LOAN", amount=60_000_000)
bgf = must(*call("POST", f"/origination/api/applications/{ref_or}/facilities",
                 {"facilityType": "BANK_GUARANTEE", "amount": 20_000_000, "currency": "INR", "tenorMonths": 24,
                  "purpose": "guarantee"}, actor="rm.user"), "add the guarantee facility")
must(*call("POST", f"/origination/api/applications/{ref_or}/collaterals",
           {"collateralType": "PROPERTY", "description": "property behind the guarantee", "marketValue": 30_000_000,
            "haircut": 0.3, "perfectionStatus": "PENDING", "facilityId": bgf["id"]}, actor="rm.user"),
     "link a property to the guarantee")
must(*call("DELETE", f"/origination/api/applications/facilities/{bgf['id']}", actor="rm.user"),
     "remove the guarantee facility")
cols_or = envelope_collaterals(ref_or)
check("non-vacuity: the envelope still lists the property, pointing at a facility the deal no longer has",
      any(c.get("collateralType") == "PROPERTY" and c.get("facilityId") == bgf["id"] for c in cols_or), str(cols_or))
orp = open_cad(ref_or, name_or)
ok_or, _, det_or = all_collateral_accounted(ref_or)
check("the orphaned property is applied to the remaining facility (labelled ORPHANED) — accounted for",
      ok_or and "ORPHANED" in str(((det_or.get("facilities") or [{}])[0]).get("securitySource"))
      and any(c.get("attachment") == "ORPHANED" for c in det_or.get("collaterals") or []), str(det_or)[:600])
check("...so the checklist carries a property item (mortgage / title), not the unsecured base list",
      has(orp, "mortgage") or has(orp, "title"), str(descs(orp)))

print(f"\nperfection e2e: {PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
