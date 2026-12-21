#!/usr/bin/env python3
"""End-to-end test for R9-G — pre-populated document generation, DMS versioning of generated
documents, and per-stage e-mail templates.

Drives a fresh deal through the lifecycle to a DECIDED (conditional-approve) sanction, then
asserts the three things that were missing when generation, a clause library, a DMS and a
notification transport all existed separately:

  1. PRE-POPULATION THAT RECONCILES. A generated document's substituted figures are compared
     FIELD-BY-FIELD against the systems that own them — the sanctioned amount and tenor from
     origination's deal envelope, each facility's amount / tenor / indicative rate, the collateral
     market value + perfection status, the covenant threshold, the authoritative grade / PD /
     recommended rate from risk-service, and the DoA authority + NAMED approver from the credit
     decision. Not "the placeholders were replaced": the exact value, and the exact LOSSLESS
     rendering of it inside the document (an amount that quietly rounds fails here).

  2. DMS VERSION CHAIN. Regenerating appends version 2 to the SAME chain; version 1 stays
     retrievable and byte-identical (JSON and DMS bytes, digest re-verified), is never deleted, and
     only its supersede POINTER moves. Changing a figure upstream produces a version whose
     changed-field list names exactly what moved. A CONFIRM-LOCKED version is never silently
     superseded: regenerating over it is 409 without an explicit reason, 403 (SoD) when the person
     who signed it off tries to unwind their own lock, and only then a governed supersede that
     leaves the locked version intact and lands the replacement as a fresh DRAFT. Each version
     records its OWN authorship (KNOWN-DEFECTS D7 residue): modelDrafted is the producing
     document's modelAuthored at commit, draftedByCapability names doc-generator, and both are
     immutable content (a legacy NULL reads PROVENANCE NOT STATED — proved over populated rows by
     `scripts/e2e_flyway_migration.py --service decision-service --version 99.7.47`).

  3. PER-STAGE E-MAIL TEMPLATES. An EMAIL_TEMPLATE bound to a lifecycle stage as master DATA
     (payload `stage`) is rendered and sent by a stage transition with the same exact
     substitutions; the default transport stays render-and-persist (OUTBOX, no egress); an unbound
     stage still records the transition and degrades to the fallback body; and a simulated
     transport failure leaves the business transaction (the stage event) fully intact.

  3b. TEMPLATE VARIANT SELECTORS (Theme K). A DOC_TEMPLATE_MASTER variant `when` naming schemes / sectors — facts
     the generator's deal envelope does not state, so the variant could never be chosen — is refused 400 at submit,
     naming the keys the generator evaluates, and nothing is recorded; a variant on segments / facility types is
     accepted. And an ACTIVE template approved before that check (PLANTED in the live config.db, since a governed
     record can no longer carry it) is refused at GENERATE: when the first-match walk reaches a variant on schemes /
     sector before any variant matched, both generate paths are 409 TEMPLATE_VARIANT_UNEVALUABLE naming the template,
     the variant and the key, and no document is written — never the base template in silence. Both directions: a
     variant this deal matches, listed before the unevaluable one, is chosen (first match decides) and generated.
     SKIPPED, and said so, when the live config.db is not reachable from the harness.

  4. THE INVARIANT. Generating documents moves NO authoritative figure — the rating, pricing,
     capital, facility amounts, limit tree and booked exposure are byte-identical before and after
     the whole run.

Run against a live stack on the gateway (:8080). Additive: the existing /api/docs generate /
clause-surgery / confirm-lock surface is untouched, and the notification transport default is
unchanged.
"""
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.request
from decimal import Decimal

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="test.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except json.JSONDecodeError:
            return e.code, txt


# ---- committee-aware decide (P0-3a) -------------------------------------------------------------
# A CREDIT_COMMITTEE / BOARD_COMMITTEE route is a COMMITTEE: it is decided by a quorum of distinct
# members, the router excluded (the engine's gate refuses the router's vote). A single-signatory tier
# (RM_HEAD / CREDIT_OFFICER) keeps its one named decider. Members are cro first (then credit.committee
# on a CREDIT_COMMITTEE tier); any further member is whichever seeded identity ACTOR_ROLE says holds
# the rank at run time, with demo.user only as the last resort (owner decision (h)7 is open).
_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    """`quorum` distinct seeded members holding `authority`'s rank, never the router."""
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide_routed(ref, body, single_actor):
    """Decide a routed deal the way its routing requires: one named decider on a single-signatory
    tier, else one vote from each of `quorumRequired` distinct eligible members until DECIDED.
    Returns (status, last decision body) like call()."""
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out



def call_raw(path, actor="test.user"):
    """GET a non-JSON endpoint; returns (status, raw_text, headers)."""
    req = urllib.request.Request(GW + path, method="GET")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, body, label, status=200):
    if st != status:
        print(f"  ABORT {label}: HTTP {st} {body}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def plain(v):
    """Lossless plain rendering, mirroring DealDataPackService.Fmt.plain (never exponent form,
    never rounded). This is the exact text the document's provenance appendix must carry."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return format(Decimal(repr(v)).normalize(), "f")
    return str(v)


def fill_min_profile(cp_id, actor):
    # IN-RBI borrower-profile hard gate: the 3 mandatory profile tabs must be set before CDD
    # sign-off (kyc/verify), else verify -> 409. Full-object PUT; not SoD-gated.
    call("PUT", f"/counterparty/api/counterparties/{cp_id}/profile",
         {"incorporationDate": "2016-04-01", "ownershipType": "PRIVATE",
          "customerRiskCategory": "MEDIUM"}, actor=actor)


# ==================================================================== 0. deal setup
print("== docver 0. Deal setup (counterparty -> rated -> priced -> decided) ==")
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Vertex Docversion Alloys Pvt Ltd", "legalForm": "PRIVATE_LTD",
    "registrationNo": "U27100MH2016PTC910044", "jurisdiction": "IN-RBI",
    "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty create")
check("counterparty created", "id" in cp, str(cp))
cp_id, cp_ref = cp["id"], cp["reference"]

st, hits = call("POST", f"/counterparty/api/counterparties/{cp_id}/screening/run", actor="compliance.officer")
for h in (hits or []):
    call("POST", f"/counterparty/api/counterparties/screening/{h['id']}/disposition",
         {"disposition": "FALSE_POSITIVE", "note": "no secondary identifier match"},
         actor="compliance.officer")
fill_min_profile(cp_id, "rm.user")
st, cpv = call("POST", f"/counterparty/api/counterparties/{cp_id}/kyc/verify", actor="compliance.officer")
cpv = must(st, cpv, "kyc verify")
check("KYC verified", cpv.get("kycStatus") == "VERIFIED", str(cpv.get("kycStatus")))

st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_id, "counterpartyRef": cp_ref, "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 640_000_000, "currency": "INR", "tenorMonths": 72,
    "purpose": "Rolling-mill capacity expansion", "collateralType": "PROPERTY",
    "collateralValue": 520_000_000, "secured": True}, actor="rm.user")
app = must(st, app, "application create")
ref = app["reference"]
check("application created", bool(ref), ref)


def period(label):
    def line(v):
        return {"value": v, "sourceDocument": "Vertex_FY25.pdf", "sourcePage": "P14",
                "coordinates": "tbl2", "confidence": 0.96}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(4.4e9), "COGS": line(2.8e9), "OPERATING_EXPENSES": line(0.72e9),
        "DEPRECIATION": line(0.18e9), "INTEREST_EXPENSE": line(0.13e9), "TAX": line(0.1e9),
        "TOTAL_ASSETS": line(5.4e9), "CURRENT_ASSETS": line(2.2e9), "CASH": line(0.5e9),
        "CURRENT_LIABILITIES": line(1.3e9), "SHORT_TERM_DEBT": line(0.45e9),
        "LONG_TERM_DEBT": line(1.05e9), "CURRENT_PORTION_LTD": line(0.18e9),
        "NET_WORTH": line(2.5e9), "CFO": line(0.62e9)}}


st, _ = call("POST", f"/origination/api/applications/{ref}/spread",
             {"periods": [period("FY2025"), period("FY2024")]}, actor="analyst.user")
check("spread generated", st == 200, f"{st}")
st, _ = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
check("spread confirmed", st == 200, f"{st}")

st, _ = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
check("rated", st == 200, f"{st}")
st, _ = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
check("rating confirmed", st == 200, f"{st}")
call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")

st, cov1 = call("POST", f"/decision/api/decisions/{ref}/covenants", {
    "covenantType": "FINANCIAL_MAINTENANCE", "metric": "DSCR", "operator": ">=", "threshold": 1.35,
    "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
    "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user")
cov1 = must(st, cov1, "covenant add")
check("covenant of record created (DSCR >= 1.35)", cov1.get("threshold") == 1.35, str(cov1))

st, dec = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
dec = must(st, dec, "route")
required = dec["requiredAuthority"]
st, dec = decide_routed(ref, {"outcome": "CONDITIONAL_APPROVE", "role": required,
                              "rationale": "Adequate coverage; standard security and covenant package.",
                              "conditions": ["Maintain DSCR >= 1.35x", "First charge over the rolling mill"]},
                       "cro")
dec = must(st, dec, "decide")
check("decision recorded (DECIDED)", dec.get("status") == "DECIDED", str(dec.get("status")))

# ---- sources of record, captured BEFORE any document is generated -------------------------
env0 = must(*call("GET", f"/origination/api/applications/{ref}/envelope"), "envelope")
risk0 = must(*call("GET", f"/risk/api/risk/{ref}"), "risk summary")
dec0 = must(*call("GET", f"/decision/api/decisions/{ref}"), "decision read")

# Limits + exposure, so the invariant covers the whole authoritative surface.
st, tree0 = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
limits_built = st == 200
st, limview0 = call("GET", f"/limits/api/limits/view?cif={cp_ref}")
limview0 = limview0 if st == 200 else None
st, exp0 = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
                {"daysPastDue": 0}, actor="credit.ops")
exposure_booked = st == 200
st, expread0 = call("GET", f"/portfolio/api/portfolio/exposures/{ref}")
expread0 = expread0 if st == 200 else None
check("limit tree built for the invariant baseline", limits_built, f"{st}")
check("exposure booked for the invariant baseline", exposure_booked, f"{st}")

# ==================================================================== 1. bind a stage template
print("== docver 1. Bind an EMAIL_TEMPLATE to a lifecycle stage (master maker-checker) ==")
STAGE_TEMPLATE = "E2E_R9G_STAGE_SANCTIONED"
st, tpl = call("POST", "/config/api/masters/EMAIL_TEMPLATE", {
    "recordKey": STAGE_TEMPLATE,
    "payload": {
        "stage": "SANCTIONED",
        "subject": "Sanction advised — {{borrower}} ({{reference}})",
        "body": ("{{borrower}} ({{reference}}) has been sanctioned {{currency}} {{amount}} for "
                 "{{tenorMonths}} months at rate {{rate}}. Rating {{grade}}. Approved by "
                 "{{approver}} under {{authority}} ({{outcome}}). Stage {{stage}}"
                 " (previous: {{previousStage}}). {{note}}"),
    }}, actor="master.maker")
tpl = must(st, tpl, "submit stage template")
check("stage-bound EMAIL_TEMPLATE submitted PENDING", tpl.get("status") == "PENDING_APPROVAL", str(tpl))
st, self_appr = call("POST", f"/config/api/masters/records/{tpl['id']}/approve", actor="master.maker")
check("maker cannot self-approve the stage template (SoD)", self_appr is not None and st in (400, 403),
      f"{st} {self_appr}")
st, tpla = call("POST", f"/config/api/masters/records/{tpl['id']}/approve", actor="master.checker")
tpla = must(st, tpla, "approve stage template")
check("stage-bound EMAIL_TEMPLATE ACTIVE", tpla.get("status") == "ACTIVE", str(tpla.get("status")))

must(*call("POST", "/decision/api/notifications/template-cache/invalidate", actor="config.admin"),
     "template cache invalidate")
bindings = must(*call("GET", "/decision/api/doc-stages/bindings?jurisdiction=IN-RBI"), "stage bindings")
by_stage = {b["stage"]: b for b in bindings}
check("SANCTIONED resolves to the stage-bound template (binding is DATA, not code)",
      by_stage.get("SANCTIONED", {}).get("templateKey") == STAGE_TEMPLATE,
      str(by_stage.get("SANCTIONED")))
check("binding source reported as STAGE_BINDING (payload-declared)",
      by_stage.get("SANCTIONED", {}).get("bindingSource") == "STAGE_BINDING",
      str(by_stage.get("SANCTIONED")))
check("an unbound stage is reported as NONE rather than hidden",
      by_stage.get("MONITORING", {}).get("bindingSource") == "NONE"
      and by_stage.get("MONITORING", {}).get("templateKey") is None,
      str(by_stage.get("MONITORING")))
check("every canonical stage is listed (no silent gap in the binding table)",
      len(bindings) >= 10 and "SANCTIONED" in by_stage and "CLOSED" in by_stage, str(len(bindings)))

# ==================================================================== 2. pre-populated generation
print("== docver 2. Pre-populated generation — figures reconcile FIELD-BY-FIELD ==")
st, c1 = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
              {"templateKey": "FACILITY_AGREEMENT", "variables": {}}, actor="cad.officer")
c1 = must(st, c1, "generate v1")
v1 = c1["version"]
chain = c1["chain"]["chainRef"]
check("version 1 committed on a derived chain", v1["version"] == 1 and v1["current"] is True, str(v1.get("version")))
check("chain ref derived from (deal, canonical template)", chain == f"DVC-{ref}-FACILITY_AGREEMENT", chain)
check("the editable source document is a DRAFT (clause surgery + confirm-lock still apply)",
      c1["document"]["status"] == "DRAFT" and c1["document"]["advisory"] is True,
      str(c1["document"].get("status")))
check("version snapshot carries a SHA-256 and a DMS row", bool(v1.get("contentSha256"))
      and v1.get("storedDocumentId") is not None, str(v1.get("storedDocumentId")))

# D7 residue (KNOWN-DEFECTS D7, decision V99.7.47): a committed version records its OWN authorship,
# read at commit off the producing GeneratedDocument's own flag. Before it, the version published no
# such field at all (`.get()` -> None), so the `is False` / key-present checks below fail on the old
# code rather than passing on an absent value.
doc1 = c1["document"]
check("D7: the producing document publishes its own modelAuthored flag (generation calls no model -> False)",
      doc1.get("modelAuthored") is False, str(doc1.get("modelAuthored")))
check("D7: version 1 carries the generator's OWN flag (modelDrafted == document.modelAuthored, published)",
      "modelDrafted" in v1 and v1.get("modelDrafted") is doc1.get("modelAuthored")
      and v1.get("modelDrafted") is False, f"{v1.get('modelDrafted')!r} vs {doc1.get('modelAuthored')!r}")
check("D7: version 1 names the capability that produced it (doc-generator)",
      v1.get("draftedByCapability") == "doc-generator", str(v1.get("draftedByCapability")))
st, v1_read = call("GET", f"/decision/api/doc-versions/chains/{chain}/versions/1")
check("D7: the version read endpoint serves the same persisted flag (not a commit-response echo)",
      st == 200 and (v1_read or {}).get("version", {}).get("modelDrafted") is False
      and (v1_read or {}).get("version", {}).get("draftedByCapability") == "doc-generator",
      f"{st} {str((v1_read or {}).get('version', {}).get('modelDrafted'))}")
aud_c1 = [e for e in (call("GET", f"/decision/api/audit/subject?type=DocumentVersion&id={chain}")[1] or [])
          if isinstance(e, dict) and e.get("eventType") == "DOCUMENT_VERSION_COMMITTED"]
check("D7: the DOCUMENT_VERSION_COMMITTED stamp carries the same authorship it persisted",
      any(isinstance(e.get("detail"), dict) and e["detail"].get("version") == 1
          and e["detail"].get("modelDrafted") is False
          and e["detail"].get("draftedByCapability") == "doc-generator" for e in aud_c1),
      str([e.get("detail") for e in aud_c1][:1])[:240])

fields = v1["prepopulatedFields"]
sources = v1["fieldSources"]
html1 = v1["html"]

# --- deal-level figures reconcile to origination's envelope
check("deal.sanctionedAmount == envelope.totalProposedAmount (exact, unrounded)",
      fields.get("deal.sanctionedAmount") == env0["totalProposedAmount"],
      f"{fields.get('deal.sanctionedAmount')} vs {env0['totalProposedAmount']}")
check("deal.tenorMonths == envelope.tenorMonths",
      fields.get("deal.tenorMonths") == env0["tenorMonths"],
      f"{fields.get('deal.tenorMonths')} vs {env0['tenorMonths']}")
check("deal.currency == envelope.currency",
      fields.get("deal.currency") == env0["currency"], str(fields.get("deal.currency")))
check("obligor.name == envelope.counterpartyName",
      fields.get("obligor.name") == env0["counterpartyName"], str(fields.get("obligor.name")))
check("obligor.reference resolves to the counterparty of record",
      fields.get("obligor.reference") == cp_ref, str(fields.get("obligor.reference")))

# --- per-facility figures reconcile one facility at a time
fac_ok, fac_detail = True, ""
for f in (env0.get("facilities") or []):
    k = f"facility.{f['reference']}"
    for suffix, expected in (("amount", f["amount"]), ("tenorMonths", f["tenorMonths"]),
                             ("indicativeRate", f.get("indicativeRate"))):
        if expected is None:
            continue
        if fields.get(f"{k}.{suffix}") != expected:
            fac_ok = False
            fac_detail = f"{k}.{suffix}: {fields.get(f'{k}.{suffix}')} vs {expected}"
check("every facility's amount / tenor / indicative rate reconciles to origination",
      fac_ok and len(env0.get("facilities") or []) >= 1, fac_detail)
check("deal.facilityCount == len(envelope.facilities)",
      fields.get("deal.facilityCount") == len(env0.get("facilities") or []),
      str(fields.get("deal.facilityCount")))

# --- collateral + perfection state reconcile
cols = env0.get("collaterals") or []
if cols:
    ck = f"collateral.{cols[0]['id']}"
    check("the collateral ledger key is the holding's own id, not its list position",
          f"{ck}.marketValue" in fields, f"{ck}.* missing from {sorted(k for k in fields if k.startswith('collateral.'))}")
    check(f"{ck}.marketValue == envelope.collaterals[0].marketValue",
          fields.get(f"{ck}.marketValue") == cols[0]["marketValue"],
          f"{fields.get(f'{ck}.marketValue')} vs {cols[0]['marketValue']}")
    check(f"{ck}.effectiveValue == envelope value after the deterministic haircut",
          fields.get(f"{ck}.effectiveValue") == cols[0]["effectiveValue"],
          f"{fields.get(f'{ck}.effectiveValue')} vs {cols[0]['effectiveValue']}")
    check(f"{ck}.perfectionStatus == the perfection state of record",
          fields.get(f"{ck}.perfectionStatus") == cols[0]["perfectionStatus"],
          str(fields.get(f"{ck}.perfectionStatus")))
else:
    check("collateral schedule present even with no collateral on record",
          not any(k.startswith("collateral.") for k in fields), "unexpected collateral fields")

# --- authoritative rating / pricing reconcile to risk-service
check("rating.finalGrade == risk-service finalGrade",
      fields.get("rating.finalGrade") == risk0["rating"]["finalGrade"],
      f"{fields.get('rating.finalGrade')} vs {risk0['rating']['finalGrade']}")
check("rating.modelGrade == risk-service modelGrade",
      fields.get("rating.modelGrade") == risk0["rating"]["modelGrade"],
      str(fields.get("rating.modelGrade")))
check("rating.pd == risk-service PD (exact double, not a rounded print)",
      fields.get("rating.pd") == risk0["rating"]["pd"],
      f"{fields.get('rating.pd')} vs {risk0['rating']['pd']}")
check("pricing.recommendedRate == risk-service recommendedRate",
      fields.get("pricing.recommendedRate") == risk0["pricing"]["recommendedRate"],
      f"{fields.get('pricing.recommendedRate')} vs {risk0['pricing']['recommendedRate']}")
check("pricing.raroc == risk-service RAROC",
      fields.get("pricing.raroc") == risk0["pricing"]["raroc"], str(fields.get("pricing.raroc")))
check("capital.rwa == risk-service RWA",
      fields.get("capital.rwa") == risk0["capital"]["rwa"], str(fields.get("capital.rwa")))

# --- approval authority + the NAMED approver reconcile to the credit decision
check("approval.requiredAuthority == the DoA authority of record",
      fields.get("approval.requiredAuthority") == dec0["requiredAuthority"],
      f"{fields.get('approval.requiredAuthority')} vs {dec0['requiredAuthority']}")
check("approval.outcome == the decision outcome of record",
      fields.get("approval.outcome") == dec0["outcome"], str(fields.get("approval.outcome")))
check("approval.approver == the NAMED human who decided",
      fields.get("approval.approver") == dec0["decidedBy"],
      f"{fields.get('approval.approver')} vs {dec0['decidedBy']}")

# --- covenant + conditions precedent reconcile
cov1_key = f"covenant.{cov1['id']}"
check("the covenant ledger key is the covenant's own id, not its list position",
      f"{cov1_key}.threshold" in fields,
      f"{cov1_key}.* missing from {sorted(k for k in fields if k.startswith('covenant.'))}")
check(f"{cov1_key}.threshold == the covenant of record",
      fields.get(f"{cov1_key}.threshold") == 1.35, str(fields.get(f"{cov1_key}.threshold")))
check(f"{cov1_key}.operator / metric quoted from the covenant of record",
      fields.get(f"{cov1_key}.metric") == "DSCR" and fields.get(f"{cov1_key}.operator") == ">=",
      f"{fields.get(f'{cov1_key}.metric')} {fields.get(f'{cov1_key}.operator')}")
check("covenant.count matches the covenants on record",
      fields.get("covenant.count") == 1, str(fields.get("covenant.count")))

# --- provenance: every field names the system that owns it
check("field ledger and source ledger cover the same keys",
      set(fields.keys()) == set(sources.keys()),
      str(set(fields.keys()) ^ set(sources.keys())))
check("deal.sanctionedAmount is sourced to origination's envelope",
      "origination-service" in str(sources.get("deal.sanctionedAmount")),
      str(sources.get("deal.sanctionedAmount")))
check("rating.finalGrade is sourced to risk-service",
      "risk-service" in str(sources.get("rating.finalGrade")), str(sources.get("rating.finalGrade")))
check("approval.approver is sourced to the credit decision",
      "CreditDecision" in str(sources.get("approval.approver")), str(sources.get("approval.approver")))

# --- the RENDERED document carries the exact values, losslessly
amt_plain = plain(env0["totalProposedAmount"])
rate_plain = plain(risk0["pricing"]["recommendedRate"])
check("rendered document quotes the sanctioned amount LOSSLESSLY (no rounding, no exponent form)",
      f">{amt_plain}<" in html1, f"expected >{amt_plain}< in the provenance appendix")
check("rendered facility schedule carries the exact amount as a machine-checkable data-value",
      f'data-value="{amt_plain}"' in html1 or f'data-value="{plain((env0["facilities"] or [{}])[0].get("amount"))}"' in html1,
      "no data-value carrying the exact facility amount")
check("rendered document quotes the recommended rate LOSSLESSLY",
      f">{rate_plain}<" in html1 or f'data-value="{rate_plain}"' in html1,
      f"expected the exact rate {rate_plain} in the document")
check("rendered document names the approving human",
      str(dec0["decidedBy"]) in html1, "approver missing from the document")
check("rendered document names the DoA authority",
      str(dec0["requiredAuthority"]) in html1, "authority missing from the document")
check("rendered document carries the authoritative grade",
      str(risk0["rating"]["finalGrade"]) in html1, "grade missing from the document")
check("pre-populated schedules are present (facilities / collateral / covenants / CPs / approval)",
      all(k in (v1.get("clauseOrder") or []) for k in
          ("facility_schedule", "collateral_schedule", "covenant_schedule",
           "conditions_schedule", "approval_authority", "figure_provenance")),
      str(v1.get("clauseOrder")))
check("no unsubstituted template token is left in the document",
      "{{" not in html1 and "populate from template" not in html1, "unsubstituted token in document")

# ==================================================================== 3. regenerate -> version 2
print("== docver 3. Regenerating appends version 2; version 1 stays retrievable and unchanged ==")
v1_before = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/versions/1"), "read v1")
st, v1_bytes_before, hdr1 = call_raw(f"/decision/api/doc-versions/chains/{chain}/versions/1/download",
                                     actor="cad.officer")
check("version 1 downloads from the governed DMS", st == 200 and len(v1_bytes_before) > 0, f"{st}")
check("download carries the committed digest header",
      (hdr1.get("X-Document-Sha256") or "") == v1["contentSha256"],
      str(hdr1.get("X-Document-Sha256")))
check("stored DMS bytes verify against the digest captured at commit",
      v1_before["bytesIntact"] is True and v1_before["sha256Recomputed"] == v1["contentSha256"],
      str(v1_before.get("sha256Recomputed")))

st, c2 = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
              {"templateKey": "FACILITY_AGREEMENT", "variables": {}}, actor="cad.officer")
c2 = must(st, c2, "generate v2")
v2 = c2["version"]
check("regeneration appends version 2 to the SAME chain",
      v2["version"] == 2 and v2["chainRef"] == chain, f"{v2.get('version')} {v2.get('chainRef')}")
check("version 2 is the current pointer", v2["current"] is True, str(v2.get("current")))
check("version 2 with no upstream change reports no changed field",
      (v2.get("changedFields") or []) == [], str(v2.get("changedFields")))
check("version 2 records who generated it and when",
      v2.get("generatedBy") == "cad.officer" and bool(v2.get("generatedAt")), str(v2.get("generatedBy")))

v1_after = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/versions/1"), "re-read v1")
check("version 1's IMMUTABLE content is byte-identical after the regeneration",
      json.dumps({k: v1_before["version"][k] for k in
                  ("html", "contentSha256", "sizeBytes", "prepopulatedFields", "fieldSources",
                   "variables", "clauseOrder", "storedDocumentId", "generatedBy", "generatedAt")},
                 sort_keys=True)
      == json.dumps({k: v1_after["version"][k] for k in
                     ("html", "contentSha256", "sizeBytes", "prepopulatedFields", "fieldSources",
                      "variables", "clauseOrder", "storedDocumentId", "generatedBy", "generatedAt")},
                    sort_keys=True),
      "version 1 content mutated by a later generation")
check("only version 1's supersede POINTER moved (no longer current, points at v2)",
      v1_after["version"]["current"] is False
      and v1_after["version"]["supersededByVersion"] == 2
      and v1_after["version"]["supersededBy"] == "cad.officer",
      str({k: v1_after["version"].get(k) for k in ("current", "supersededByVersion", "supersededBy")}))
check("D7: version 1's authorship record is part of its immutable content (unchanged after v2)",
      v1_after["version"].get("modelDrafted") is False
      and v1_after["version"].get("draftedByCapability") == "doc-generator",
      str({k: v1_after["version"].get(k) for k in ("modelDrafted", "draftedByCapability")}))
check("D7: version 2 records its own generator's flag (modelDrafted == its document.modelAuthored)",
      v2.get("modelDrafted") is c2["document"].get("modelAuthored") and v2.get("modelDrafted") is False,
      f"{v2.get('modelDrafted')!r} vs {c2['document'].get('modelAuthored')!r}")
st, v1_bytes_after, _ = call_raw(f"/decision/api/doc-versions/chains/{chain}/versions/1/download",
                                 actor="auditor.user")
check("version 1's DMS bytes are byte-identical after the regeneration",
      st == 200 and v1_bytes_after == v1_bytes_before, "v1 DMS bytes changed")

allv = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/versions"), "list versions")
check("the chain is append-only and ordered (v1 then v2, nothing deleted)",
      [v["version"] for v in allv] == [1, 2], str([v["version"] for v in allv]))
cur = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/current"), "current version")
check("exactly one current version, and it is v2",
      cur["version"]["version"] == 2 and len([v for v in allv if v["current"]]) == 1,
      str([v["version"] for v in allv if v["current"]]))
chview = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}"), "chain view")
check("chain summary reports the version count and current pointer",
      chview["versionCount"] == 2 and chview["currentVersion"] == 2 and chview["locked"] is False,
      str(chview))

# ==================================================================== 4. what-changed tracking
print("== docver 4. A moved upstream figure is named in the version's changed-field list ==")
st, cov2 = call("POST", f"/decision/api/decisions/{ref}/covenants", {
    "covenantType": "FINANCIAL_MAINTENANCE", "metric": "NET_LEVERAGE", "operator": "<=",
    "threshold": 3.25, "testFrequency": "QUARTERLY", "source": "borrower_management_accounts",
    "curePeriodDays": 30, "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]},
    actor="analyst.user")
cov2 = must(st, cov2, "second covenant")
st, c3 = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
              {"templateKey": "FACILITY_AGREEMENT", "variables": {}}, actor="cad.officer")
c3 = must(st, c3, "generate v3")
v3 = c3["version"]
changed3 = set(v3.get("changedFields") or [])
cov2_key = f"covenant.{cov2['id']}"
check("version 3 names covenant.count as a changed field", "covenant.count" in changed3, str(changed3))
check("version 3 names the newly-added covenant's own id-keyed fields as changed",
      f"{cov2_key}.threshold" in changed3 and f"{cov2_key}.metric" in changed3, str(changed3))
check("adding a covenant does NOT rename the FIRST covenant's fields (identity keys, not positions)",
      not any(k.startswith(cov1_key + ".") for k in changed3)
      and v3["prepopulatedFields"].get(f"{cov1_key}.threshold") == 1.35,
      str([k for k in changed3 if k.startswith("covenant.")]))
check("version 3 does NOT report the untouched deal figures as changed",
      "deal.sanctionedAmount" not in changed3 and "rating.finalGrade" not in changed3, str(changed3))
check("version 3's change summary states what moved",
      "changed" in (v3.get("changeSummary") or "").lower(), str(v3.get("changeSummary")))
check("version 3 quotes the new covenant threshold exactly",
      v3["prepopulatedFields"].get(f"{cov2_key}.threshold") == 3.25,
      str(v3["prepopulatedFields"].get(f"{cov2_key}.threshold")))

# ==================================================================== 5. confirm-lock behaviour
print("== docver 5. A confirm-locked version is never silently superseded ==")
doc3_id = v3["sourceDocumentId"]
st, sod = call("POST", f"/decision/api/docs/{doc3_id}/confirm", {"comment": "self"}, actor="cad.officer")
check("the generator still cannot confirm-lock their own document (existing SoD intact)",
      st == 403, f"{st} {sod}")
st, confd = call("POST", f"/decision/api/docs/{doc3_id}/confirm",
                 {"comment": "wording and figures verified"}, actor="credit.officer")
confd = must(st, confd, "confirm v3 source doc")
check("version 3's source document is CONFIRM-LOCKED by a second human",
      confd["status"] == "CONFIRMED" and confd["confirmedBy"] == "credit.officer", str(confd.get("status")))

chview = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}"), "chain view locked")
check("the chain reports itself LOCKED, naming the confirmer",
      chview["locked"] is True and chview["lockedBy"] == "credit.officer", str(chview))

st, noreason = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
                    {"templateKey": "FACILITY_AGREEMENT"}, actor="cad.officer")
check("regenerating over a confirm-locked version WITHOUT a reason -> 409", st == 409, f"{st} {noreason}")
check("the 409 names the locked version and demands a supersedeReason",
      "supersedeReason" in str(noreason) and "LOCKED" in str(noreason).upper(), str(noreason))

st, shortreason = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
                       {"templateKey": "FACILITY_AGREEMENT", "supersedeReason": "typo"},
                       actor="cad.officer")
check("a token reason is not enough (minimum length enforced) -> 409", st == 409, f"{st} {shortreason}")

REASON = "Committee revised the covenant package on re-look; documentation must be reissued"
st, selfsup = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
                   {"templateKey": "FACILITY_AGREEMENT", "supersedeReason": REASON},
                   actor="credit.officer")
check("the confirmer cannot unwind their OWN sign-off (SoD, 403)", st == 403, f"{st} {selfsup}")
check("the 403 is an autonomy/SoD refusal naming the confirmer",
      "cannot also supersede" in str(selfsup) or "different named human" in str(selfsup), str(selfsup))

st, c4 = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
              {"templateKey": "FACILITY_AGREEMENT", "supersedeReason": REASON}, actor="cad.officer")
c4 = must(st, c4, "governed supersede")
v4 = c4["version"]
check("with a reason and a different human, the supersede is allowed (version 4 current)",
      v4["version"] == 4 and v4["current"] is True and c4["supersededLockedVersion"] is True,
      str({k: v4.get(k) for k in ("version", "current")}))

v3_after = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/versions/3"), "re-read v3")
check("the superseded LOCKED version survives with its content byte-identical",
      v3_after["version"]["contentSha256"] == v3["contentSha256"]
      and v3_after["version"]["html"] == v3["html"], "locked version content mutated")
check("the superseded locked version records who superseded it, when, why, and whose lock",
      v3_after["version"]["supersededBy"] == "cad.officer"
      and v3_after["version"]["supersedeReason"] == REASON
      and v3_after["version"]["supersededLockConfirmedBy"] == "credit.officer"
      and bool(v3_after["version"]["supersededAt"]),
      str({k: v3_after["version"].get(k) for k in
           ("supersededBy", "supersedeReason", "supersededLockConfirmedBy")}))
check("the superseded version's DMS bytes still verify (nothing rewritten)",
      v3_after["bytesIntact"] is True, str(v3_after.get("sha256Recomputed")))
check("D7: the confirm-locked, superseded version keeps the authorship it was committed with",
      v3_after["version"].get("modelDrafted") is v3.get("modelDrafted") is False
      and v3_after["version"].get("draftedByCapability") == "doc-generator",
      str({k: v3_after["version"].get(k) for k in ("modelDrafted", "draftedByCapability")}))
check("D7: the governed replacement records its own generator's flag",
      v4.get("modelDrafted") is c4["document"].get("modelAuthored") and v4.get("modelDrafted") is False,
      f"{v4.get('modelDrafted')!r} vs {c4['document'].get('modelAuthored')!r}")
st, doc3_now = call("GET", f"/decision/api/docs/{doc3_id}")
check("the overridden confirm-lock itself is NOT unwound (source doc still CONFIRMED)",
      st == 200 and doc3_now["status"] == "CONFIRMED", str(doc3_now.get("status")))
st, doc4 = call("GET", f"/decision/api/docs/{v4['sourceDocumentId']}")
check("the replacement lands as a fresh DRAFT — the lock is not inherited",
      st == 200 and doc4["status"] == "DRAFT", str(doc4.get("status")))
allv = must(*call("GET", f"/decision/api/doc-versions/chains/{chain}/versions"), "list versions 4")
check("every version is still retrievable (1..4, nothing deleted)",
      [v["version"] for v in allv] == [1, 2, 3, 4], str([v["version"] for v in allv]))

aud = must(*call("GET", f"/decision/api/audit/subject?type=DocumentVersion&id={chain}"), "version audit")
sup_events = [e for e in aud if e.get("eventType") == "DOCUMENT_VERSION_SUPERSEDED"]
committed = [e for e in aud if e.get("eventType") == "DOCUMENT_VERSION_COMMITTED"]
check("every commit is stamped DOCUMENT_VERSION_COMMITTED (SYSTEM — deterministic snapshot)",
      len(committed) >= 4 and all(e.get("actorType") == "SYSTEM" for e in committed),
      f"{len(committed)} {[e.get('actorType') for e in committed][:4]}")
check("overriding a confirm-lock is stamped HUMAN and names the actor",
      any(e.get("actorType") == "HUMAN" and e.get("actor") == "cad.officer" for e in sup_events),
      str([(e.get("actorType"), e.get("actor")) for e in sup_events]))

# ==================================================================== 6. stage notification
print("== docver 6. A stage transition renders the bound template with exact substitutions ==")
st, ev1 = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
               {"stage": "SANCTIONED", "note": "Sanction letter issued to the borrower."},
               actor="credit.ops")
ev1 = must(st, ev1, "stage transition SANCTIONED")
check("the transition resolves the stage-bound template",
      ev1["templateKey"] == STAGE_TEMPLATE and ev1["bindingSource"] == "STAGE_BINDING", str(ev1))
check("first transition has no previous stage", ev1.get("previousStage") is None, str(ev1.get("previousStage")))
check("the default transport stays render-and-persist (OUTBOX — no egress)",
      ev1["notificationTransport"] == "OUTBOX" and ev1["notificationStatus"] == "SENT", str(ev1))

notif = must(*call("GET", f"/decision/api/notifications/{ev1['notificationId']}"), "read notification")
body = notif.get("renderedBody") or ""
subject = notif.get("renderedSubject") or ""
check("notification renders from the bound template (not the raw fallback body)",
      notif.get("templateKey") == STAGE_TEMPLATE and "has been sanctioned" in body, subject)
check("rendered subject substitutes the borrower and the deal reference",
      cp["legalName"] in subject and ref in subject, subject)
check("rendered body quotes the sanctioned amount LOSSLESSLY (same value as the source of record)",
      f" {amt_plain} " in body or body.endswith(amt_plain) or f"{amt_plain} for" in body, body)
check("rendered body quotes the authoritative grade and the NAMED approver",
      str(risk0["rating"]["finalGrade"]) in body and str(dec0["decidedBy"]) in body, body)
check("rendered body quotes the DoA authority and the decision outcome",
      str(dec0["requiredAuthority"]) in body and str(dec0["outcome"]) in body, body)
check("rendered body quotes the tenor of record",
      plain(env0["tenorMonths"]) in body, body)
check("no unsubstituted token survives in the rendered notification",
      "{{" not in body and "{{" not in subject, body)
check("outbox row records only (providerRef is the outbox handle, nothing was transmitted)",
      str(notif.get("providerRef") or "").startswith("outbox:"), str(notif.get("providerRef")))
check("the stage event stores the deterministic substitution vars",
      (ev1.get("vars") or {}).get("amount") == amt_plain
      and (ev1.get("vars") or {}).get("approver") == dec0["decidedBy"], str(ev1.get("vars")))

print("== docver 7. An UNBOUND stage still records the transition (fail-soft, fallback body) ==")
st, ev2 = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
               {"stage": "MONITORING"}, actor="credit.ops")
ev2 = must(st, ev2, "stage transition MONITORING")
check("an unbound stage transition succeeds", ev2["stage"] == "MONITORING", str(ev2.get("stage")))
check("the unbound stage reports NONE and no template key",
      ev2["bindingSource"] == "NONE" and ev2["templateKey"] is None, str(ev2))
check("the notification still lands (raw fallback body, existing behaviour)",
      ev2["notificationStatus"] == "SENT" and ev2["notificationId"] is not None, str(ev2))
check("the previous stage is carried on the new event",
      ev2["previousStage"] == "SANCTIONED", str(ev2.get("previousStage")))

# ==================================================================== 8. notification fail-soft
print("== docver 8. A notification failure leaves the business transaction intact ==")
st, armed = call("POST", "/decision/api/notifications/_simulate-transport-failure",
                 {"on": True, "reason": "simulated SMTP outage (e2e one-shot)", "subjectRef": ref},
                 actor="e2e.test")
armed = must(st, armed, "arm transport failure")
check("one-shot transport failure armed", armed.get("armed") is True, str(armed))
check("the arm is SCOPED to this deal (a background sweeper notification cannot consume it)",
      armed.get("subjectRef") == ref and armed.get("oneShot") is True, str(armed))

st, ev3 = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
               {"stage": "DOCUMENTED", "note": "Facility documentation executed."},
               actor="credit.ops")
ev3 = must(st, ev3, "stage transition under notification failure")
check("the stage transition still succeeds when delivery fails (business tx intact)",
      ev3["stage"] == "DOCUMENTED", str(ev3.get("stage")))
check("the delivery failure is recorded ON the business row, not swallowed",
      ev3["notificationStatus"] == "FAILED" and "simulated" in str(ev3.get("failureReason") or "").lower(),
      str({k: ev3.get(k) for k in ("notificationStatus", "failureReason")}))
hist = must(*call("GET", f"/decision/api/doc-stages/applications/{ref}"), "stage history")
check("the DOCUMENTED stage event is persisted and readable back",
      any(e["stage"] == "DOCUMENTED" and e["id"] == ev3["id"] for e in hist), str([e["stage"] for e in hist]))
check("the stage history is append-only and ordered newest-first",
      [e["stage"] for e in hist][:3] == ["DOCUMENTED", "MONITORING", "SANCTIONED"],
      str([e["stage"] for e in hist]))
nfail = must(*call("GET", f"/decision/api/notifications/{ev3['notificationId']}"), "failed notification")
check("the notification row itself is FAILED with a reason (outbox is the examiner's record)",
      nfail.get("status") == "FAILED" and bool(nfail.get("failureReason")), str(nfail.get("status")))
check("the failed notification still rendered its body (render-then-dispatch)",
      bool(nfail.get("renderedBody")), "no rendered body on the failed row")

st, disarmed = call("GET", "/decision/api/notifications/_simulate-transport-failure")
check("the fault injector auto-disarmed after one dispatch (no poisoned stack)",
      st == 200 and disarmed.get("armed") is False, str(disarmed))

# Re-entering the SAME stage must produce a NEW notification, not silently reuse the failed one:
# the notification is idempotent per TRANSITION (dedupe "<ref>|<stage>#<attempt>"), so a retry
# after a delivery failure can actually redeliver.
st, ev3b = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
                {"stage": "DOCUMENTED", "note": "Retry after the delivery failure."},
                actor="credit.ops")
ev3b = must(st, ev3b, "re-enter DOCUMENTED")
check("re-entering a stage mints a NEW notification (dedupe is per transition, not per stage)",
      ev3b["notificationId"] is not None and ev3b["notificationId"] != ev3["notificationId"],
      f"{ev3.get('notificationId')} -> {ev3b.get('notificationId')}")
check("the retry actually redelivers (the earlier FAILED row is not reused)",
      ev3b["notificationStatus"] == "SENT", str(ev3b.get("notificationStatus")))
check("the retry re-renders from the bound stage template state (its own note, own previousStage)",
      ev3b["previousStage"] == "DOCUMENTED"
      and "Retry after the delivery failure." in str((ev3b.get("vars") or {}).get("note")),
      str({k: ev3b.get(k) for k in ("previousStage", "vars")}))
check("the earlier FAILED stage event is untouched by the retry (append-only)",
      must(*call("GET", f"/decision/api/notifications/{ev3['notificationId']}"),
           "re-read failed notification").get("status") == "FAILED",
      "the failed notification row changed")
hist2 = must(*call("GET", f"/decision/api/doc-stages/applications/{ref}"), "stage history after retry")
check("the re-entry APPENDED a second DOCUMENTED event (nothing overwritten)",
      len([e for e in hist2 if e["stage"] == "DOCUMENTED"]) == 2
      and len(hist2) == len(hist) + 1,
      str([e["stage"] for e in hist2]))
check("both DOCUMENTED events survive with their own distinct outcomes (FAILED then SENT)",
      sorted(str(e.get("notificationStatus")) for e in hist2 if e["stage"] == "DOCUMENTED")
      == ["FAILED", "SENT"],
      str([(e["stage"], e.get("notificationStatus")) for e in hist2]))
st, ev4 = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
               {"stage": "EXECUTED"}, actor="credit.ops")
ev4 = must(st, ev4, "stage transition after failure")
check("the next transition delivers normally again (the failure was one-shot)",
      ev4["notificationStatus"] == "SENT" and ev4["notificationTransport"] == "OUTBOX", str(ev4))

# ==================================================================== 9. guards
print("== docver 9. Guards — unknown stage / chain / version / template ==")
st, bad = call("POST", f"/decision/api/doc-stages/applications/{ref}/transition",
               {"stage": "NOT_A_STAGE"}, actor="credit.ops")
check("an unknown lifecycle stage -> 400 listing the valid stages",
      st == 400 and "SANCTIONED" in str(bad), f"{st} {bad}")
st, bad = call("GET", "/decision/api/doc-versions/chains/DVC-NOPE-FACILITY_AGREEMENT/versions")
check("an unknown chain -> 404", st == 404, f"{st}")
st, bad = call("GET", f"/decision/api/doc-versions/chains/{chain}/versions/99")
check("an unknown version in a real chain -> 404", st == 404, f"{st}")
st, bad = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
               {"templateKey": "NO_SUCH_TEMPLATE"}, actor="cad.officer")
check("an unknown DOC_TEMPLATE_MASTER -> 404", st == 404, f"{st}")
st, c_lower = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
                   {"templateKey": "facility_agreement",
                    "supersedeReason": "case-insensitivity check on the chain identity"},
                   actor="cad.officer")
c_lower = must(st, c_lower, "lowercase template key")
check("a differently-cased template key appends to the SAME chain (no silent fork)",
      c_lower["version"]["chainRef"] == chain and c_lower["version"]["version"] == 5,
      str(c_lower["version"].get("chainRef")))

# ==================================================================== 9b. variant selectors
print("== docver 9b. A template variant names only facts the generator evaluates (scheme / sector refused) ==")
# DocGenService.selectVariant matches a DOC_TEMPLATE_MASTER variant on origination's deal envelope — jurisdiction,
# segment, facility types, total proposed amount, currency. The envelope states no scheme and no sector, so a variant
# naming either could never be chosen and the base template would be generated without a word; config's
# DecisioningMasterValidator refuses it at submit (400) instead, naming the keys the generator does evaluate.
VARIANT_KEY = f"E2E_R9G_VARIANT_{ref.replace('-', '_')}"
for bad_key in ("schemes", "scheme", "sectors", "sector"):
    st, bad = call("POST", "/config/api/masters/DOC_TEMPLATE_MASTER", {
        "recordKey": VARIANT_KEY,
        "payload": {"format": "DOCX", "clauses": ["definitions", "facility"],
                    "variants": [{"id": "V1", "when": {bad_key: ["ANY"]}, "clauses": ["definitions"]}]}},
        actor="master.maker")
    text = str(bad)
    check(f"a variant `when` naming '{bad_key}' is refused 400 at submit, saying the generator cannot evaluate it"
          " and naming the keys it can",
          st == 400 and f"when.{bad_key} cannot be evaluated by the document generator" in text
          and "segments" in text and "facilityTypes" in text, f"{st} {text[:400]}")
st, hist = call("GET", f"/config/api/masters/DOC_TEMPLATE_MASTER/{VARIANT_KEY}/history")
check("...and nothing was recorded for the refused template (no version, not even PENDING)",
      st == 200 and hist == [], f"{st} {str(hist)[:200]}")
st, ok_variant = call("POST", "/config/api/masters/DOC_TEMPLATE_MASTER", {
    "recordKey": VARIANT_KEY,
    "payload": {"format": "DOCX", "clauses": ["definitions", "facility"],
                "variants": [{"id": "V1", "when": {"segments": ["MID_CORPORATE"], "facilityTypes": ["TERM_LOAN"]},
                              "clauses": ["definitions"]}]}}, actor="master.maker")
check("BOTH DIRECTIONS: a variant on keys the generator evaluates (segments, facilityTypes) is accepted PENDING",
      st == 200 and isinstance(ok_variant, dict) and ok_variant.get("status") == "PENDING_APPROVAL",
      f"{st} {str(ok_variant)[:300]}")
if isinstance(ok_variant, dict) and ok_variant.get("id"):
    call("POST", f"/config/api/masters/records/{ok_variant['id']}/reject?comment=e2e%20probe", actor="master.checker")

# ==================================================================== 9c. an ACTIVE template from before the check
print("== docver 9c. A variant the generator cannot evaluate on an ACTIVE template is refused at generate, never"
      " skipped in silence ==")
# config's validator refuses a scheme / sector variant at submit and approval, but an ACTIVE record approved before
# that check is not re-judged there. DocGenService.selectVariant holds on its own: reaching such a variant before any
# variant matched makes the choice undetermined, so generation is a 409 TEMPLATE_VARIANT_UNEVALUABLE and nothing is
# written. The state is PLANTED on a governed record's ACTIVE row in the live config.db (the API cannot author it).
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DB = os.path.join(os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data"), "config.db")
PLANT_KEY = f"E2E_R9G_VARPLANT_{ref.replace('-', '_')}"
if not os.path.exists(CONFIG_DB):
    print(f"  SKIP  9c needs the live config.db at {CONFIG_DB} to plant an ACTIVE template carrying a scheme variant;"
          " the generate-time refusal is NOT asserted on this run")
else:
    seg = env0.get("segment") or "MID_CORPORATE"
    st, gov = call("POST", "/config/api/masters/DOC_TEMPLATE_MASTER", {
        "recordKey": PLANT_KEY,
        "payload": {"format": "DOCX", "clauses": ["definitions", "facility"],
                    "variants": [{"id": "GOV", "when": {"segments": [f"NO_SUCH_SEGMENT_{PLANT_KEY}"]},
                                  "clauses": ["definitions"]}]}}, actor="master.maker")
    gov = must(st, gov, "submit the governed template the 9c plant is made on")
    gova = must(*call("POST", f"/config/api/masters/records/{gov['id']}/approve", actor="master.checker"),
                "approve the governed template the 9c plant is made on")
    check("9c non-vacuity: the governed template (an evaluable variant this deal does not match) is ACTIVE",
          gova.get("status") == "ACTIVE", str(gova.get("status")))

    def plant_variants(variants):
        """Rewrite the ACTIVE row's `variants`; returns the previous payload text (None when not planted)."""
        conn = sqlite3.connect(f"file:{CONFIG_DB}?mode=rw", uri=True, timeout=30)
        try:
            row = conn.execute("SELECT payload FROM master_records WHERE id = ? AND status = 'ACTIVE'"
                               " AND master_type = 'DOC_TEMPLATE_MASTER'", (gova["id"],)).fetchone()
            if row is None:
                return None
            p = json.loads(row[0])
            p["variants"] = variants
            n = conn.execute("UPDATE master_records SET payload = ? WHERE id = ?",
                             (json.dumps(p), gova["id"])).rowcount
            conn.commit()
            return row[0] if n == 1 else None
        finally:
            conn.close()

    def restore_payload(text):
        conn = sqlite3.connect(f"file:{CONFIG_DB}?mode=rw", uri=True, timeout=30)
        try:
            conn.execute("UPDATE master_records SET payload = ? WHERE id = ?", (text, gova["id"]))
            conn.commit()
        finally:
            conn.close()

    for bad_key in ("schemes", "sector"):
        saved = plant_variants([{"id": "SCH", "when": {bad_key: ["ANY"]}, "clauses": ["definitions"]}])
        try:
            st, served = call("GET", f"/config/api/masters/DOC_TEMPLATE_MASTER/{PLANT_KEY}")
            sv = ((served or {}).get("payload") or {}).get("variants") if isinstance(served, dict) else None
            check(f"9c non-vacuity: config serves the planted ACTIVE template with a `{bad_key}` variant (the shape"
                  " 9b showed a submit cannot carry)", saved is not None and st == 200
                  and isinstance(sv, list) and sv and bad_key in (sv[0].get("when") or {}), f"{st} {sv}")
            st, before_docs = call("GET", f"/decision/api/docs/applications/{ref}")
            st, refused = call("POST", f"/decision/api/docs/applications/{ref}/generate",
                               {"templateKey": PLANT_KEY}, actor="cad.officer")
            text = str(refused)
            check(f"9c generate over the planted `{bad_key}` variant is 409 TEMPLATE_VARIANT_UNEVALUABLE naming the"
                  " template, the variant and the key — not the base template in silence",
                  st == 409 and "TEMPLATE_VARIANT_UNEVALUABLE" in text and PLANT_KEY in text and "'SCH'" in text
                  and bad_key in text, f"{st} {text[:400]}")
            st, vrefused = call("POST", f"/decision/api/doc-versions/applications/{ref}/generate",
                                {"templateKey": PLANT_KEY}, actor="cad.officer")
            check(f"9c ...and the versioned (pre-populated) generate path refuses the same (409)",
                  st == 409 and "TEMPLATE_VARIANT_UNEVALUABLE" in str(vrefused), f"{st} {str(vrefused)[:300]}")
            st, after_docs = call("GET", f"/decision/api/docs/applications/{ref}")
            check("9c ...and no document was written by either refusal",
                  isinstance(before_docs, list) and isinstance(after_docs, list)
                  and len(after_docs) == len(before_docs)
                  and not any(d.get("templateKey") == PLANT_KEY for d in after_docs),
                  f"{len(before_docs or [])} -> {len(after_docs or [])}")
        finally:
            if saved is not None:
                restore_payload(saved)

    # BOTH DIRECTIONS: a variant this deal matches, listed BEFORE the unevaluable one, decides first-match.
    saved = plant_variants([{"id": "MATCH", "when": {"segments": [seg]}, "clauses": ["definitions"]},
                            {"id": "SCH", "when": {"schemes": ["ANY"]}, "clauses": ["facility"]}])
    try:
        st, gen = call("POST", f"/decision/api/docs/applications/{ref}/generate",
                       {"templateKey": PLANT_KEY}, actor="cad.officer")
        clauses = (gen or {}).get("clauses") or {} if isinstance(gen, dict) else {}
        check("9c BOTH DIRECTIONS: a variant this deal matches, listed before the unevaluable one, is chosen and"
              " generated (a later variant cannot change a first-match choice)",
              saved is not None and st == 200 and (gen or {}).get("clauseOrder") == ["definitions"]
              and (clauses.get("definitions") or {}).get("source") == f"template:{PLANT_KEY}#MATCH",
              f"{st} {str(gen)[:300]}")
    finally:
        if saved is not None:
            restore_payload(saved)

# ==================================================================== 10. THE INVARIANT
print("== docver 10. THE INVARIANT — generating documents moves NO authoritative figure ==")
env1 = must(*call("GET", f"/origination/api/applications/{ref}/envelope"), "envelope after")
risk1 = must(*call("GET", f"/risk/api/risk/{ref}"), "risk summary after")
check("authoritative rating byte-identical after every generation / supersede",
      json.dumps(risk0["rating"], sort_keys=True) == json.dumps(risk1["rating"], sort_keys=True),
      f"{risk0['rating']} -> {risk1['rating']}")
check("authoritative pricing byte-identical after every generation / supersede",
      json.dumps(risk0["pricing"], sort_keys=True) == json.dumps(risk1["pricing"], sort_keys=True),
      f"{risk0['pricing']} -> {risk1['pricing']}")
check("projected capital byte-identical after every generation / supersede",
      json.dumps(risk0["capital"], sort_keys=True) == json.dumps(risk1["capital"], sort_keys=True),
      f"{risk0['capital']} -> {risk1['capital']}")
check("facility amounts / tenors of record byte-identical after every generation",
      json.dumps(env0.get("facilities"), sort_keys=True) == json.dumps(env1.get("facilities"), sort_keys=True),
      "facilities mutated by document generation")
check("total proposed amount + collateral cover byte-identical after every generation",
      env0["totalProposedAmount"] == env1["totalProposedAmount"]
      and env0["totalCollateralCover"] == env1["totalCollateralCover"],
      f"{env0['totalProposedAmount']}/{env0['totalCollateralCover']} -> "
      f"{env1['totalProposedAmount']}/{env1['totalCollateralCover']}")

if limview0 is not None:
    st, limview1 = call("GET", f"/limits/api/limits/view?cif={cp_ref}")
    check("the limit tree is byte-identical after every generation",
          st == 200 and json.dumps(limview0, sort_keys=True) == json.dumps(limview1, sort_keys=True),
          "limit view mutated by document generation")
else:
    check("limit view unavailable — skipped (limit tree not built)", True)

if expread0 is not None:
    st, expread1 = call("GET", f"/portfolio/api/portfolio/exposures/{ref}")
    check("the booked exposure is byte-identical after every generation",
          st == 200 and json.dumps(expread0, sort_keys=True) == json.dumps(expread1, sort_keys=True),
          "exposure mutated by document generation")
else:
    check("exposure unavailable — skipped (not booked)", True)

# The covenant added in section 4 is the ONLY deliberate upstream change; prove the document
# generation itself did not touch the covenants of record.
covs = must(*call("GET", f"/decision/api/decisions/{ref}/covenants"), "covenants after")
check("covenants of record unchanged by generation (still exactly the two deliberately added)",
      len(covs) == 2 and {c["metric"] for c in covs} == {"DSCR", "NET_LEVERAGE"},
      str([c["metric"] for c in covs]))
dec1 = must(*call("GET", f"/decision/api/decisions/{ref}"), "decision after")
check("the credit decision of record is byte-identical after every generation",
      json.dumps(dec0, sort_keys=True) == json.dumps(dec1, sort_keys=True),
      "credit decision mutated by document generation")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
