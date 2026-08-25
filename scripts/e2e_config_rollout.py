#!/usr/bin/env python3
"""
Config rollout to an ALREADY-POPULATED database — e2e.

The defect this suite guards. `MasterSeeder.run` used to begin with a GLOBAL bail-out
("if the database holds ANY master record, skip the whole seeder"), and `RulePackSeeder.run`
with the same shape ("if ANY jurisdiction profile exists, skip"). That made every master
and every rule pack shipped in a release FRESH-INSTALL-ONLY: records added in a later
release were entirely absent from any already-running deployment, so "config-as-data" —
the platform's core thesis — was undeliverable. The seeders now seed ABSENT-ONLY, per
record, on every startup: a record that does not exist yet is created, a record that
already exists is left exactly as the bank left it (never overwritten, and an INACTIVE
record is NOT resurrected because it still HAS a version).

The natural assertion — "restart the service and watch a new record appear" — is not
available to a suite that talks to an already-running gateway (restarting config-service
mid-run would break every other suite sharing the stack), so this asserts the OBSERVABLE
properties of a correct absent-only re-seed instead. Be clear about the limit: on a FRESH
regression stack these properties also hold for the old global-bail-out code (the bail-out
never fires against an empty database), so this suite is an INVARIANT guard — it catches a
re-seed that duplicates, clobbers or drops shipped config — not a detector for the bail-out
itself. What it does assert:

 1. Every record the seeder ships is present and ACTIVE (a representative set spanning
    many master types, including the FINANCIAL_TEMPLATE charts and the
    COUNTERPARTY_IDENTIFIERS VALIDATION_PARAMETER domain rules).
 2. Exactly ONE ACTIVE row per (masterType, recordKey, jurisdiction) across EVERY master
    type — the duplicate-ACTIVE mess that a naive "re-seed on every startup" would produce.
 3. Every shipped jurisdiction profile + rule pack is present, each shipped pack code
    appears exactly once at version 1 (a re-seed would add a second v1 row for the same
    code), and every (jurisdiction, type) line still resolves an effective pack.
 4. An operator edit SURVIVES: a maker submits and a DIFFERENT checker approves a change
    to a seeded record (SoD enforced — self-approval is 403); the edited payload is what
    resolves and the version count grew, i.e. the shipped seed did not clobber authored
    config. The record is restored to its original payload at the end of the suite.
 5. A jurisdiction-scoped record and the shared default coexist without either being
    superseded (CP_MASTER/TERM_LOAN ships a default + an IN-RBI + an AE-CBUAE row), and
    jurisdiction-aware resolution picks the right one, falling back to the default.

Scope note (deliberate, mirrored in the seeder comments): absent-only seeding delivers
missing RECORDS, not rewritten PAYLOADS. A new key added to an already-seeded record or
pack still does not reach an existing deployment — consumers keep a conservative built-in
fallback for such keys, and a sibling suite asserts fallback == seeded value. Rewriting a
bank's authored payload on restart would be the wrong fix; that is the governed
version-bump path's job. Nothing here asserts payload reconciliation.
"""
import json
import os
import sys
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GW", "http://localhost:8080")
PASS, FAIL = 0, 0

MAKER = "rollout.maker"
CHECKER = "rollout.checker"


def call(method, path, body=None, actor="config.admin"):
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


def note(msg):
    print(f"  NOTE  {msg}")


# --------------------------------------------------------------------------- shipped data
# Every master type the platform seeder ships. The uniqueness scan below runs over all of
# them (plus the types other suites author into), because a duplicated ACTIVE row is the
# exact failure mode a bad re-seed produces.
SEEDED_TYPES = [
    "ACTION_ROLE", "ACTOR_ROLE", "AI_GOVERNANCE", "ANNEXURE_TYPE", "ASSIGNMENT_POOL",
    "BENCHMARK", "BORROWER_PROFILE_POLICY", "CHARGE_AGENCY", "CHECKLIST_MASTER",
    "CODE_VALUE", "COLLATERAL_MASTER", "COVENANT_LIBRARY", "CP_MASTER", "DEDUP_RULES",
    "DOC_TEMPLATE_MASTER", "DRAFT_CLEANUP", "EMAIL_TEMPLATE", "ESG_BAND", "EWS_TRIGGER",
    "EXTERNAL_RATING_AGENCY", "FACILITY_MASTER", "FIELD_ACCESS", "FIELD_POLICY",
    "FINANCIAL_TEMPLATE", "FTP_CURVE", "FX_RATE", "GOVERNANCE_POSTURE",
    "INACTIVITY_THRESHOLD", "INDUSTRY_BENCHMARK", "LLM_CONFIG", "MODEL_DEFINITION",
    "NEGATIVE_LIST", "NOTIFICATION_ROUTE", "PEER_PRICING", "PROJECTION_TEMPLATE",
    "PROPOSAL_FORMAT", "RAROC_BENCHMARK", "RAROC_CCF", "RAROC_FTP",
    "RAROC_LIQUIDITY_PREMIUM", "RAROC_OPERATING_COST", "RAROC_PD_TERM_STRUCTURE",
    "RISK_FLAG", "SCORING_APPROVAL_POLICY", "SYNDICATION_FEE_MASTER", "TNC_MASTER",
    "USER_HIERARCHY", "VALIDATION_PARAMETER", "VALUATION_AGENCY",
]
# Types the platform does not seed but other governed flows author into — included so the
# one-ACTIVE-row invariant is asserted over the whole master store, not just shipped types.
EXTRA_TYPES = [
    "REPORT_DEFINITION", "MONITORING_ARTIFACT_TYPE", "NOTING_TYPE", "VENDOR_MASTER",
    "SCF_ELIGIBILITY", "E2E_JUR_TEST",
]

# (type, recordKey, jurisdiction-or-None) the seeder ships — a representative spread.
SPOT_CHECKS = [
    ("DEDUP_RULES", "default", None),
    ("VALIDATION_PARAMETER", "COUNTERPARTY_IDENTIFIERS", None),
    ("FIELD_POLICY", "ORIGINATION_APPLICATION", None),
    ("FIELD_ACCESS", "ORIGINATION_APPLICATION", None),
    ("USER_HIERARCHY", "rm.user", None),
    ("USER_HIERARCHY", "credit.head", None),
    ("RISK_FLAG", "PEP", None),
    ("GOVERNANCE_POSTURE", "rbac", None),
    ("FINANCIAL_TEMPLATE", "fin-default", None),
    ("FINANCIAL_TEMPLATE", "fin-sme", None),
    ("FINANCIAL_TEMPLATE", "fin-mfg", None),
    ("PROJECTION_TEMPLATE", "proj-corp-v1", None),
    ("MODEL_DEFINITION", "corporate-rating-v1", None),
    ("MODEL_DEFINITION", "sme-rating-v1", None),
    ("FACILITY_MASTER", "TERM_LOAN", None),
    ("COLLATERAL_MASTER", "PROPERTY", None),
    ("COVENANT_LIBRARY", "DSCR", None),
    ("CHECKLIST_MASTER", "CORP_TERM_LOAN_SECURED", None),
    ("DOC_TEMPLATE_MASTER", "SANCTION_LETTER", None),
    ("TNC_MASTER", "EVENTS_OF_DEFAULT", None),
    ("EMAIL_TEMPLATE", "COVENANT_BREACH", None),
    ("NOTIFICATION_ROUTE", "EWS_BREACH", None),
    ("EWS_TRIGGER", "DSCR", None),
    ("NEGATIVE_LIST", "country:KP", None),
    ("EXTERNAL_RATING_AGENCY", "MOODYS", None),
    ("VALUATION_AGENCY", "ARGUS_VALUERS", None),
    ("ESG_BAND", "LEADING", None),
    ("INDUSTRY_BENCHMARK", "MANUFACTURING", None),
    ("PEER_PRICING", "DEFAULT", None),
    ("PEER_PRICING", "MID_CORPORATE:BBB:TERM_LOAN", None),
    ("PROPOSAL_FORMAT", "STANDARD", None),
    ("ANNEXURE_TYPE", "CRI_SHEET", None),
    ("ASSIGNMENT_POOL", "origination.queue", None),
    ("SCORING_APPROVAL_POLICY", "default", None),
    ("SYNDICATION_FEE_MASTER", "default", None),
    ("RAROC_CCF", "default", None),
    ("RAROC_FTP", "default", None),
    ("RAROC_PD_TERM_STRUCTURE", "default", None),
    ("RAROC_LIQUIDITY_PREMIUM", "default", None),
    ("RAROC_OPERATING_COST", "MID_CORPORATE", None),
    ("FTP_CURVE", "INR", None),
    ("FX_RATE", "USD@2024-03-31", None),
    ("BENCHMARK", "EBLR", None),
    ("ACTOR_ROLE", "rm.user", None),
    ("AI_GOVERNANCE", "doc-intel", None),
    ("BORROWER_PROFILE_POLICY", "DEFAULT", None),
    ("BORROWER_PROFILE_POLICY", "IN-RBI", None),
    ("LLM_CONFIG", "DEFAULT", None),
    ("DRAFT_CLEANUP", "default", None),
    ("INACTIVITY_THRESHOLD", "default", None),
    # jurisdiction-scoped shipped records
    ("CP_MASTER", "TERM_LOAN", None),
    ("CP_MASTER", "TERM_LOAN", "IN-RBI"),
    ("CP_MASTER", "TERM_LOAN", "AE-CBUAE"),
    ("CP_MASTER", "WORKING_CAPITAL", "IN-RBI"),
    ("CHARGE_AGENCY", "MCA_ROC", "IN-RBI"),
    ("CHARGE_AGENCY", "EIRC", "AE-CBUAE"),
    ("RAROC_BENCHMARK", "MIBOR", "IN-RBI"),
    ("RAROC_BENCHMARK", "EIBOR", "AE-CBUAE"),
]

# Records a later release may ship that this build's seeder does not necessarily carry
# (e.g. the CMA Schedule-III financial template, the RBI-returns REPORT_DEFINITIONs).
# Checked FORWARD-COMPATIBLY: if the build ships them they must be present, ACTIVE and
# unique; if it does not, the suite reports a NOTE instead of a false failure. The
# uniqueness scan above covers them either way.
FORWARD_SPOT_CHECKS = [
    ("FINANCIAL_TEMPLATE", "cma-schedule3", None),
    ("REPORT_DEFINITION", "rbi_dsb_return", None),
]

# (code, type, jurisdiction) every rule pack the seeder ships.
SHIPPED_PACKS = [
    ("rbi_sa_directions_2026", "CAPITAL_SA", "IN-RBI"),
    ("rbi_ecra_2026", "ECRA_MAPPING", "IN-RBI"),
    ("rbi_rating_pd_v3", "RATING_PD_MAP", "IN-RBI"),
    ("rbi_scorecard_v1", "SCORECARD", "IN-RBI"),
    ("rbi_lgd_foundation", "LGD_MAP", "IN-RBI"),
    ("ind_as_109_sicr_v2", "PROVISIONING", "IN-RBI"),
    ("rbi_doa_matrix", "DOA_MATRIX", "IN-RBI"),
    ("rbi_group_grade", "GROUP_GRADE", "IN-RBI"),
    ("rbi_kyc_md_tiers", "CDD_TIERS", "IN-RBI"),
    ("rbi_large_exposure_framework", "EXPOSURE_LIMITS", "IN-RBI"),
    ("rbi_concentration_limits", "CONCENTRATION_LIMITS", "IN-RBI"),
    ("rbi_pricing_v1", "PRICING", "IN-RBI"),
    ("workflow_mid_corp_rbi_v1", "WORKFLOW_DEFINITION", "IN-RBI"),
    ("workflow_sme_rbi_v1", "WORKFLOW_DEFINITION", "IN-RBI"),
    ("cbuae_sa_basel3", "CAPITAL_SA", "AE-CBUAE"),
    ("cbuae_ecra", "ECRA_MAPPING", "AE-CBUAE"),
    ("cbuae_rating_pd", "RATING_PD_MAP", "AE-CBUAE"),
    ("cbuae_scorecard", "SCORECARD", "AE-CBUAE"),
    ("cbuae_lgd", "LGD_MAP", "AE-CBUAE"),
    ("ifrs_9_sicr_v1", "PROVISIONING", "AE-CBUAE"),
    ("cbuae_doa_matrix", "DOA_MATRIX", "AE-CBUAE"),
    ("cbuae_group_grade", "GROUP_GRADE", "AE-CBUAE"),
    ("cbuae_aml_tiers", "CDD_TIERS", "AE-CBUAE"),
    ("cbuae_large_exposure", "EXPOSURE_LIMITS", "AE-CBUAE"),
    ("cbuae_concentration_limits", "CONCENTRATION_LIMITS", "AE-CBUAE"),
    ("cbuae_pricing", "PRICING", "AE-CBUAE"),
    ("workflow_mid_corp_cbuae_v1", "WORKFLOW_DEFINITION", "AE-CBUAE"),
]


def master(mtype, key, jurisdiction=None):
    path = f"/config/api/masters/{mtype}/{key}"
    if jurisdiction:
        path += f"?jurisdiction={jurisdiction}"
    return call("GET", path)


# ============================================================ 1. shipped records present
print("== 1. Every shipped master record is present and ACTIVE ==")
missing = []
inactive = []
for mtype, key, jur in SPOT_CHECKS:
    st, rec = master(mtype, key, jur)
    if st != 200 or not isinstance(rec, dict):
        missing.append(f"{mtype}/{key}{'@' + jur if jur else ''} -> HTTP {st}")
        continue
    if rec.get("status") != "ACTIVE" or int(rec.get("version") or 0) < 1:
        inactive.append(f"{mtype}/{key} status={rec.get('status')} v={rec.get('version')}")
check(f"all {len(SPOT_CHECKS)} spot-checked shipped records resolve", not missing, "; ".join(missing[:6]))
check("every spot-checked record is ACTIVE at version >= 1", not inactive, "; ".join(inactive[:6]))

# The identifier validation rules the India-Stack hygiene flow depends on.
st, vp = master("VALIDATION_PARAMETER", "COUNTERPARTY_IDENTIFIERS")
vp = must(st, vp, "VALIDATION_PARAMETER/COUNTERPARTY_IDENTIFIERS")
fields = {str(r.get("field")) for r in (vp.get("payload") or {}).get("rules") or []}
check("COUNTERPARTY_IDENTIFIERS ships identifier rules for pan/gstin/lei/cin",
      {"pan", "gstin", "lei", "cin"} <= fields, str(sorted(fields)))

# FINANCIAL_TEMPLATE charts (the type a new release most often extends).
st, ft = call("GET", "/config/api/masters/FINANCIAL_TEMPLATE")
ft = must(st, ft, "list FINANCIAL_TEMPLATE")
ft_keys = {r.get("recordKey") for r in ft}
check("FINANCIAL_TEMPLATE ships the default + SME + manufacturing charts",
      {"fin-default", "fin-sme", "fin-mfg"} <= ft_keys, str(sorted(ft_keys)))

print("== 1b. Records a later release may ship (forward-compatible check) ==")
for mtype, key, jur in FORWARD_SPOT_CHECKS:
    st, rec = master(mtype, key, jur)
    if st == 404:
        note(f"{mtype}/{key} not shipped by this build — skipped (uniqueness scan still covers it)")
        continue
    check(f"{mtype}/{key} present and ACTIVE",
          st == 200 and isinstance(rec, dict) and rec.get("status") == "ACTIVE",
          f"HTTP {st} {rec}")

# ================================================== 2. one ACTIVE row per (type,key,jur)
print("== 2. Exactly ONE ACTIVE row per (masterType, recordKey, jurisdiction) ==")
dupes = []
scanned_types = 0
scanned_rows = 0
for mtype in SEEDED_TYPES + EXTRA_TYPES:
    st, rows = call("GET", f"/config/api/masters/{mtype}")
    if st != 200 or not isinstance(rows, list):
        check(f"list {mtype}", False, f"HTTP {st} {rows}")
        continue
    scanned_types += 1
    seen = {}
    # GET /api/masters/{type} is listActive, so every row here is ACTIVE by construction: the
    # thing worth asserting is that no (recordKey, jurisdiction) appears twice.
    for r in rows:
        scanned_rows += 1
        triple = (mtype, r.get("recordKey"), r.get("jurisdiction") or "")
        seen[triple] = seen.get(triple, 0) + 1
    for triple, n in seen.items():
        if n > 1:
            dupes.append(f"{triple[0]}/{triple[1]}@{triple[2] or 'DEFAULT'} has {n} ACTIVE rows")
check(f"scanned {scanned_types} master types / {scanned_rows} ACTIVE rows", scanned_types > 40,
      f"types={scanned_types}")
check("no (type, recordKey, jurisdiction) triple carries more than one ACTIVE row",
      not dupes, "; ".join(dupes[:8]))

# ==================================================== 3. shipped profiles + packs present
print("== 3. Every shipped jurisdiction profile + rule pack is present exactly once ==")
st, profiles = call("GET", "/config/api/jurisdictions")
profiles = must(st, profiles, "list jurisdictions")
codes = {p.get("code") for p in profiles}
check("IN-RBI + AE-CBUAE profiles present", {"IN-RBI", "AE-CBUAE"} <= codes, str(sorted(codes)))

pack_missing, pack_dupes, line_unresolved = [], [], []
histories = {}
for code, ptype, jur in SHIPPED_PACKS:
    key = (jur, ptype)
    if key not in histories:
        st, hist = call("GET", f"/config/api/rulepacks/history?jurisdiction={jur}&type={ptype}")
        histories[key] = hist if st == 200 and isinstance(hist, list) else []
        st2, eff = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type={ptype}")
        if st2 != 200 or not isinstance(eff, dict):
            line_unresolved.append(f"{jur}/{ptype} -> HTTP {st2}")
    rows = [p for p in histories[key] if p.get("code") == code]
    if not rows:
        pack_missing.append(f"{jur}/{ptype}/{code}")
        continue
    # A re-seed against a populated DB would add a SECOND version-1 row for the same code.
    # Legitimate re-authoring (a suite bumping a shipped code to v2) leaves v1 count at 1.
    v1 = [p for p in rows if int(p.get("version") or 0) == 1]
    if len(v1) != 1:
        pack_dupes.append(f"{jur}/{ptype}/{code} has {len(v1)} version-1 rows")
check(f"all {len(SHIPPED_PACKS)} shipped pack codes present", not pack_missing, "; ".join(pack_missing[:6]))
check("each shipped pack code has exactly one version-1 row (no re-seed duplicate)",
      not pack_dupes, "; ".join(pack_dupes[:6]))
check("every (jurisdiction, type) pack line still resolves an effective pack",
      not line_unresolved, "; ".join(line_unresolved[:6]))

# No (code, version) collision anywhere in the scanned lines — the universal form of the
# "restart wrote the pack again" failure.
collisions = []
for (jur, ptype), hist in histories.items():
    seen = {}
    for p in hist:
        k = (p.get("code"), p.get("version"))
        seen[k] = seen.get(k, 0) + 1
    collisions += [f"{jur}/{ptype}/{k[0]} v{k[1]} x{n}" for k, n in seen.items() if n > 1]
check("no (pack code, version) collision in any scanned pack line", not collisions,
      "; ".join(collisions[:6]))

# The profile references pack codes by name; a shipped profile whose packs never landed
# would leave the regime unusable.
st, inp = call("GET", "/config/api/jurisdictions/IN-RBI")
inp = must(st, inp, "IN-RBI profile")
in_codes = {p.get("code") for p in histories.get(("IN-RBI", "CAPITAL_SA"), [])}
check("IN-RBI profile's capitalRuleset pack code exists",
      inp.get("capitalRuleset") in in_codes, f"{inp.get('capitalRuleset')} not in {sorted(in_codes)}")

# ======================================================= 4. an operator edit is not clobbered
print("== 4. An operator's maker-checker edit survives (the seeder never overwrites) ==")
EDIT_TYPE, EDIT_KEY = "USER_HIERARCHY", "analyst.user"
st, before = master(EDIT_TYPE, EDIT_KEY)
before = must(st, before, f"read seeded {EDIT_TYPE}/{EDIT_KEY}")
original = dict(before.get("payload") or {})
st, hist_before = call("GET", f"/config/api/masters/{EDIT_TYPE}/{EDIT_KEY}/history")
hist_before = must(st, hist_before, "history before edit")
# The history endpoint is key-scoped, not jurisdiction-scoped, but versioning is per
# (type, key, jurisdiction) line — so measure the DEFAULT line only.
default_line_before = [r for r in hist_before if not r.get("jurisdiction")]
versions_before = len(default_line_before)
next_version = max(int(r.get("version") or 0) for r in default_line_before) + 1

# Edit = the seeded payload plus an operator-authored marker key: the record keeps its
# semantics for every consumer while the suite runs, and it is restored verbatim below.
edited = dict(original)
edited["rolloutOperatorEdit"] = "authored-by-operator"
st, pending = call("POST", f"/config/api/masters/{EDIT_TYPE}",
                   {"recordKey": EDIT_KEY, "payload": edited,
                    "comment": "e2e_config_rollout: operator edit must survive a re-seed"},
                   actor=MAKER)
pending = must(st, pending, "maker submits the edit")
check("maker's edit enters the approval queue as PENDING on the next version",
      pending.get("status") == "PENDING_APPROVAL" and pending.get("version") == next_version,
      f"{pending.get('status')} v{pending.get('version')} (expected v{next_version})")

st, self_approved = call("POST", f"/config/api/masters/records/{pending['id']}/approve", actor=MAKER)
check("maker cannot approve their own master edit (403 SoD)", st == 403, f"HTTP {st} {self_approved}")

st, approved = call("POST", f"/config/api/masters/records/{pending['id']}/approve", actor=CHECKER)
approved = must(st, approved, "checker approves the edit")
check("a different checker approves the edit -> ACTIVE", approved.get("status") == "ACTIVE",
      str(approved.get("status")))

st, after = master(EDIT_TYPE, EDIT_KEY)
after = must(st, after, "resolve after edit")
check("the EDITED payload is what resolves (not the shipped seed)",
      (after.get("payload") or {}).get("rolloutOperatorEdit") == "authored-by-operator",
      str(after.get("payload")))
check("the shipped keys the operator did not touch are preserved verbatim",
      all((after.get("payload") or {}).get(k) == v for k, v in original.items()),
      f"{original} vs {after.get('payload')}")
st, hist_after = call("GET", f"/config/api/masters/{EDIT_TYPE}/{EDIT_KEY}/history")
hist_after = must(st, hist_after, "history after edit")
default_line_after = [r for r in hist_after if not r.get("jurisdiction")]
check("version count grew by exactly one (append-only version line)",
      len(default_line_after) == versions_before + 1,
      f"{versions_before} -> {len(default_line_after)}")
active_after = [r for r in default_line_after if r.get("status") == "ACTIVE"]
check("exactly one ACTIVE row after the edit (prior version superseded, not duplicated)",
      len(active_after) == 1 and active_after[0].get("version") == next_version,
      str([(r.get("version"), r.get("status")) for r in default_line_after]))

# Restore the shipped payload so the suite leaves the master store as it found it.
st, restore = call("POST", f"/config/api/masters/{EDIT_TYPE}",
                   {"recordKey": EDIT_KEY, "payload": original,
                    "comment": "e2e_config_rollout: restore the shipped payload"}, actor=MAKER)
restore = must(st, restore, "maker submits the restore")
st, restored = call("POST", f"/config/api/masters/records/{restore['id']}/approve", actor=CHECKER)
restored = must(st, restored, "checker approves the restore")
st, final = master(EDIT_TYPE, EDIT_KEY)
final = must(st, final, "resolve after restore")
check("record restored to the shipped payload (marker gone)",
      (final.get("payload") or {}) == original, str(final.get("payload")))

# ================================================ 5. override + default coexist (shipped)
print("== 5. A jurisdiction-scoped shipped record and the shared default coexist ==")
st, cp_hist = call("GET", "/config/api/masters/CP_MASTER/TERM_LOAN/history")
cp_hist = must(st, cp_hist, "CP_MASTER/TERM_LOAN history")
cp_active = [r for r in cp_hist if r.get("status") == "ACTIVE"]
by_jur = {}
for r in cp_active:
    by_jur.setdefault(r.get("jurisdiction") or "", []).append(r)
check("the shipped default and BOTH jurisdiction overrides are ACTIVE at the same time",
      all(len(by_jur.get(j, [])) == 1 for j in ("", "IN-RBI", "AE-CBUAE")),
      str({k: len(v) for k, v in by_jur.items()}))

st, res_in = master("CP_MASTER", "TERM_LOAN", "IN-RBI")
res_in = must(st, res_in, "resolve CP_MASTER/TERM_LOAN for IN-RBI")
check("IN-RBI resolves its own override", res_in.get("jurisdiction") == "IN-RBI",
      str(res_in.get("jurisdiction")))
st, res_ae = master("CP_MASTER", "TERM_LOAN", "AE-CBUAE")
res_ae = must(st, res_ae, "resolve CP_MASTER/TERM_LOAN for AE-CBUAE")
check("AE-CBUAE resolves its own override", res_ae.get("jurisdiction") == "AE-CBUAE",
      str(res_ae.get("jurisdiction")))
st, res_other = master("CP_MASTER", "TERM_LOAN", "SG-MAS")
res_other = must(st, res_other, "resolve CP_MASTER/TERM_LOAN for an unshipped jurisdiction")
check("an unshipped jurisdiction falls back to the shared default (no cross-regime leak)",
      not res_other.get("jurisdiction"), str(res_other.get("jurisdiction")))
st, res_def = master("CP_MASTER", "TERM_LOAN")
res_def = must(st, res_def, "resolve CP_MASTER/TERM_LOAN default")
check("no-jurisdiction resolution still returns the shared default",
      not res_def.get("jurisdiction") and (res_def.get("payload") or {}).get("items"),
      str(res_def.get("jurisdiction")))

print(f"\n== config rollout e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(1 if FAIL else 0)
