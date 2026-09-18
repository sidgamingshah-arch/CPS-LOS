#!/usr/bin/env python3
"""
Canonical facility-type vocabulary — e2e (R9-A).

Facility types ran under THREE incompatible vocabularies, and each one shipped its
own defect before anyone noticed they were the same defect:

  1. the values the UI offers (CODE_VALUE FACILITY_TYPE);
  2. product names that only ever appear in DATA — BILL_DISCOUNTING, OVERDRAFT,
     PROJECT_FINANCE — which no dropdown could produce and which several masters
     therefore never covered. CP_MASTER was keyed LC / BG / OVERDRAFT /
     PROJECT_FINANCE, so seven of the nine OFFERED types resolved NO conditions-
     precedent template, seeded zero conditions, and cleared the pre-disbursement
     gate outright. FACILITY_MASTER had no row for four of them, so every
     fund/non-fund consumer read UNKNOWN. CapitalEngine.ccf() recognised neither
     LETTER_OF_CREDIT nor BANK_GUARANTEE;
  3. eight CAM_* values that are CAM (credit-appraisal-memo) FORMAT identifiers,
     seeded into a facilityType position by the CAM pack scripts. A CAM format is
     a document layout — it has no fund/non-fund nature, and classifying one is a
     category error.

Those three defects were fixed one record at a time. This suite covers the fix for
the CLASS of defect: ONE canonical vocabulary, authoritative and reconciled, so the
next consumer cannot rediscover the split.

What it asserts
  1. the registry answers, and its canonical list is internally coherent;
  2. every canonical type resolves a FACILITY_MASTER classification AND a CP_MASTER
     template — read from the MASTERS themselves, not from the registry's own join,
     so the registry cannot vouch for itself;
  3. every declared alias resolves to its canonical type, and carries its canonical
     type's EXACT classification triple (an alias must be a pure synonym, or
     collapsing it would move a figure);
  4. the CODE_VALUE FACILITY_TYPE dropdown offers nothing that is neither canonical
     nor a declared alias — the dropdown cannot produce a value no master covers;
  5. every CAM_* value is NOT a facility type: no classification, no dropdown entry,
     reported as NOT_A_FACILITY_TYPE (including an unseen ninth format, via the
     excluded-prefix rule);
  6. the masters-vs-vocabulary reconciliation is clean;
  7. THE BEHAVIOURAL ONE — a drawdown gate on an ALIASED facility type behaves
     exactly as it does on the canonical one: both fail closed with mandatory
     conditions open, and both open once those conditions are cleared. This is the
     control that the LC leg silently bypassed.

Read-only except section 7, which builds its own deal. No figure is asserted and
none is moved: the vocabulary is classification metadata, not a number.

Requires the standard seeded stack (gateway :8080).
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0
NOTES = []

# The eight CAM FORMAT identifiers the CAM pack scripts seed into a facilityType
# position (scripts/seed_cam_packs_*.py, key "cpFacilityType"). Pinned here rather
# than discovered: the point of the assertion is that these specific values, which
# ARE in the wild, are not treated as products.
CAM_FORMATS = [
    "CAM_CORPORATE_TL", "CAM_CRE", "CAM_LRD", "CAM_NBFC_LOAN",
    "CAM_PROJECT_FINANCE", "CAM_TERM_LOAN", "CAM_TRADE_LC_BG", "CAM_WC_LIMIT",
]
# A format no script has shipped yet — must still be excluded, via the prefix rule.
CAM_UNSEEN = "CAM_SOME_FUTURE_FORMAT"

# Fund/non-fund is the only classification vocabulary a consumer may see.
CLASSIFICATIONS = {"FUND_BASED", "NON_FUND_BASED"}


def call(method, path, body=None, actor="rm.user"):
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
    """Observation for the reviewer — never a pass/fail. Printed in a final block."""
    NOTES.append(msg)


def payload_of(records, key):
    """Payload of the active record for `key`, preferring the jurisdiction-agnostic row."""
    best = None
    for r in records:
        if r.get("recordKey") != key:
            continue
        if best is None or (best.get("jurisdiction") and not r.get("jurisdiction")):
            best = r
    return (best or {}).get("payload") or {}


def keys_of(records):
    return {r.get("recordKey") for r in records if r.get("recordKey")}


# ============================================================ 1. the registry answers
print("== 1. The canonical facility-type registry answers ==")
st, reg = call("GET", "/config/api/facility-types")
reg = must(st, reg, "facility-type registry")

CANON = [e["code"] for e in reg.get("canonical") or []]
ALIASES = {e["code"]: e["canonicalCode"] for e in reg.get("aliases") or []}
NOT_TYPES = [e["code"] for e in reg.get("notFacilityTypes") or []]

check("registry declares a non-empty canonical vocabulary", len(CANON) >= 9, f"{CANON}")
check("registry states its resolution rule as LITERAL_THEN_CANONICAL",
      reg.get("resolutionRule") == "LITERAL_THEN_CANONICAL", str(reg.get("resolutionRule")))
# The vocabulary is CONFIG (a maker-checkable master) with the shipped payload as the
# built-in fallback. Either source is a valid answer; a third value is not.
check("registry names the source it resolved the vocabulary from",
      reg.get("source") in ("MASTER", "BUILT_IN_FALLBACK"), str(reg.get("source")))
if reg.get("source") == "BUILT_IN_FALLBACK":
    note("the FACILITY_TYPE_REGISTRY master is absent, so the registry answered from its "
         "built-in fallback — expected only on a deployment that has not restarted since "
         "the release that ships the record.")
check("no code is both canonical and an alias",
      not (set(CANON) & set(ALIASES)), str(sorted(set(CANON) & set(ALIASES))))
check("no code is both a facility type and a declared non-product value",
      not ((set(CANON) | set(ALIASES)) & set(NOT_TYPES)),
      str(sorted((set(CANON) | set(ALIASES)) & set(NOT_TYPES))))
check("every alias points at a canonical type",
      all(t in CANON for t in ALIASES.values()), str(ALIASES))
check("every canonical entry is self-canonical and typed CANONICAL",
      all(e.get("status") == "CANONICAL" and e.get("canonicalCode") == e.get("code")
          for e in reg.get("canonical") or []),
      str([(e.get("code"), e.get("status"), e.get("canonicalCode")) for e in reg.get("canonical") or []]))
# The three names that caused the shipped defects must all be accounted for — as a
# canonical product or as a declared alias, never as an unknown.
for name in ("BILL_DISCOUNTING", "OVERDRAFT", "PROJECT_FINANCE"):
    check(f"{name} (a name real data uses) is in the vocabulary",
          name in CANON or name in ALIASES,
          f"canonical={name in CANON} alias={ALIASES.get(name)}")
print(f"    {len(CANON)} canonical · {len(ALIASES)} alias(es) · {len(NOT_TYPES)} non-product value(s) "
      f"· source {reg.get('source')}")


# ============================================================ 2. masters cover every canonical type
print("\n== 2. Every canonical type resolves a classification AND a CP template ==")
# Read the MASTERS directly. Asserting against the registry's own join would let the
# registry vouch for itself; these are the records the downstream consumers actually read
# (limit-service / portfolio drawing power read FACILITY_MASTER, decision-service reads
# CP_MASTER by EXACT record key).
st, fm = call("GET", "/config/api/masters/FACILITY_MASTER")
fm = must(st, fm, "FACILITY_MASTER")
st, cpm = call("GET", "/config/api/masters/CP_MASTER")
cpm = must(st, cpm, "CP_MASTER")

missing_class = [c for c in CANON
                 if payload_of(fm, c).get("classification") not in CLASSIFICATIONS]
check("every canonical type has a FACILITY_MASTER fund/non-fund classification",
      not missing_class,
      f"unclassified={missing_class} (drawing power and the limit tree read UNKNOWN for these)")

missing_cp = [c for c in CANON if not (payload_of(cpm, c).get("items") or [])]
check("every canonical type has a non-empty CP_MASTER template",
      not missing_cp,
      f"no template={missing_cp} (a facility of this type seeds ZERO conditions precedent, "
      f"so the pre-disbursement gate can never be satisfied)")

# Classification is definitional, not policy: a guarantee / LC / trade line is a
# contingent obligation, the funded products are funded. Pinned so a future edit that
# reclassifies one has to argue with a test.
EXPECTED_NON_FUND = {"LETTER_OF_CREDIT", "BANK_GUARANTEE", "GUARANTEE", "TRADE_LINE"}
wrong = {c: payload_of(fm, c).get("classification") for c in CANON
         if (payload_of(fm, c).get("classification") == "NON_FUND_BASED")
         != (c in EXPECTED_NON_FUND)}
check("contingent products are NON_FUND_BASED and the rest are FUND_BASED", not wrong, str(wrong))


# ============================================================ 3. aliases resolve
print("\n== 3. Every declared alias resolves to its canonical type ==")
for alias, target in sorted(ALIASES.items()):
    st, res = call("GET", f"/config/api/facility-types/resolve/{alias}")
    res = must(st, res, f"resolve {alias}")
    check(f"{alias} resolves as an ALIAS of {target}",
          res.get("status") == "ALIAS" and res.get("canonicalCode") == target,
          f"{res.get('status')} -> {res.get('canonicalCode')}")
    # A pure synonym: same classification triple as the canonical type. If they differed,
    # collapsing the alias would move a figure — which is why this is asserted, not assumed.
    canon_payload = payload_of(fm, target)
    check(f"{alias} carries {target}'s exact classification triple",
          (res.get("classification"), res.get("type"), res.get("category"))
          == (canon_payload.get("classification"), canon_payload.get("type"),
              canon_payload.get("category")),
          f"{alias}={(res.get('classification'), res.get('type'), res.get('category'))} "
          f"vs {target}={(canon_payload.get('classification'), canon_payload.get('type'), canon_payload.get('category'))}")
    # LITERAL_THEN_CANONICAL: the alias must ALSO be resolvable by a consumer that reads
    # FACILITY_MASTER by exact record key and cannot see the alias map at all.
    check(f"{alias} has its own FACILITY_MASTER row (direct readers cannot see the alias map)",
          payload_of(fm, alias).get("classification") in CLASSIFICATIONS,
          str(payload_of(fm, alias)))

for c in CANON:
    st, res = call("GET", f"/config/api/facility-types/resolve/{c}")
    if st != 200 or (res or {}).get("status") != "CANONICAL" or res.get("canonicalCode") != c:
        check(f"{c} resolves as CANONICAL", False, f"{st} {res}")
        break
else:
    check(f"every canonical type resolves as CANONICAL ({len(CANON)} checked)", True)

st, res = call("GET", "/config/api/facility-types/resolve/NOT_A_REAL_PRODUCT")
res = must(st, res, "resolve unknown")
check("an unrecognised name resolves UNKNOWN with no classification (never a silent default)",
      res.get("status") == "UNKNOWN" and res.get("classification") is None
      and res.get("canonicalCode") is None, str(res))


# ============================================================ 4. the dropdown offers only known names
print("\n== 4. The offered dropdown contains nothing outside the vocabulary ==")
st, ftcodes = call("GET", "/config/api/code-values/FACILITY_TYPE")
ftcodes = must(st, ftcodes, "CODE_VALUE FACILITY_TYPE")
OFFERED = [v["code"] for v in (ftcodes.get("values") or []) if v.get("code")]
check("the FACILITY_TYPE dropdown is non-empty", len(OFFERED) >= 9, str(OFFERED))
stray = [o for o in OFFERED if o not in CANON and o not in ALIASES]
check("every offered value is canonical or a declared alias", not stray,
      f"neither canonical nor alias={stray} — the dropdown can produce a value no master covers")
not_offered = [c for c in CANON if c not in OFFERED]
if not_offered:
    note("canonical types not offered by the CODE_VALUE FACILITY_TYPE dropdown: "
         f"{not_offered}. Master seeding is absent-only, so a deployment that already has "
         "an ACTIVE CODE_VALUE/FACILITY_TYPE record keeps its own list until an operator "
         "extends it through maker-checker — this is an observation, not a defect.")
offered_aliases = [o for o in OFFERED if o in ALIASES]
if offered_aliases:
    note(f"the dropdown offers alias name(s) {offered_aliases} rather than their canonical "
         "form; harmless under LITERAL_THEN_CANONICAL but worth collapsing.")


# ============================================================ 5. CAM formats are not facility types
print("\n== 5. CAM_* values are CAM FORMATS, not facility types ==")
fm_keys, cp_keys = keys_of(fm), keys_of(cpm)
for cam in CAM_FORMATS:
    st, res = call("GET", f"/config/api/facility-types/resolve/{cam}")
    res = must(st, res, f"resolve {cam}")
    check(f"{cam} is reported NOT_A_FACILITY_TYPE",
          res.get("status") == "NOT_A_FACILITY_TYPE", str(res.get("status")))
    check(f"{cam} is given NO fund/non-fund classification (classifying a memo format is a "
          f"category error)",
          res.get("classification") is None and res.get("canonicalCode") is None, str(res))
check("the registry documents why every CAM_* value is excluded",
      all((e.get("note") or "").strip() for e in reg.get("notFacilityTypes") or []),
      str([e.get("code") for e in reg.get("notFacilityTypes") or [] if not (e.get("note") or "").strip()]))
classified_cams = sorted(k for k in fm_keys if k.startswith("CAM_"))
check("no CAM_* value carries a FACILITY_MASTER classification", not classified_cams,
      f"classified in FACILITY_MASTER={classified_cams}")
check("no CAM_* value is selectable in the FACILITY_TYPE dropdown",
      not [o for o in OFFERED if o.startswith("CAM_")],
      str([o for o in OFFERED if o.startswith("CAM_")]))
# A ninth format added by a later pack script must be excluded automatically, not silently
# admitted to the facility-type namespace.
st, res = call("GET", f"/config/api/facility-types/resolve/{CAM_UNSEEN}")
res = must(st, res, f"resolve {CAM_UNSEEN}")
check("an unseen CAM_* format is excluded by the prefix rule, not admitted as UNKNOWN",
      res.get("status") == "NOT_A_FACILITY_TYPE" and res.get("classification") is None, str(res))
cam_cp = sorted(k for k in cp_keys if k.startswith("CAM_"))
if cam_cp:
    note(f"CAM_* CP_MASTER templates present: {len(cam_cp)}. That is legitimate — a CAM "
         "format has its own conditions checklist — but it is why these identifiers ended up "
         "in a facilityType position in the first place.")


# ============================================================ 6. reconciliation
print("\n== 6. Masters reconcile against the canonical vocabulary ==")
st, rec = call("GET", "/config/api/facility-types/reconciliation")
rec = must(st, rec, "reconciliation")
check("reconciliation reports ok with zero issues",
      rec.get("ok") is True and not (rec.get("issues") or []),
      str(rec.get("issues")))
for o in rec.get("observations") or []:
    note("reconciliation observation: " + o)

# The vocabulary record itself is a master like any other, and the invariant that matters for it
# is the one a bad re-seed breaks: exactly ONE ACTIVE row on its (type, recordKey, jurisdiction)
# line. A duplicate here is what would let `source` flip between MASTER and BUILT_IN_FALLBACK, or
# two vocabularies coexist. e2e_config_rollout's SEEDED_TYPES list does not know this new type
# yet, so the invariant is asserted here.
st, vocab_rows = call("GET", "/config/api/masters/FACILITY_TYPE_REGISTRY")
vocab_rows = must(st, vocab_rows, "FACILITY_TYPE_REGISTRY")
default_rows = [r for r in vocab_rows
                if r.get("recordKey") == "default" and not r.get("jurisdiction")]
check("the vocabulary master has exactly ONE ACTIVE default row (no duplicate from a re-seed)",
      len(default_rows) == 1, f"{len(default_rows)} rows: {[r.get('version') for r in default_rows]}")
check("the vocabulary record was delivered through the absent-only seeder (maker+checker stamped)",
      bool(default_rows) and default_rows[0].get("maker") and default_rows[0].get("checker"),
      str({k: (default_rows[0].get(k) if default_rows else None)
           for k in ("maker", "checker", "status")}))


# ============================================================ 7. the gate behaves the same on an alias
print("\n== 7. A drawdown gate on an ALIASED type behaves as on the canonical one ==")
# The behavioural assertion. The shipped defect was not "a master row is missing" — it was
# that a facility whose type resolved no CP template seeded zero conditions and then PASSED
# the pre-disbursement gate. So the vocabulary is only fixed if an alias-typed facility is
# gated exactly like its canonical twin: closed while mandatory conditions are open, open
# once they are cleared.
def template_codes(facility_type):
    return {str(i.get("code")) for i in payload_of(cpm, facility_type).get("items") or []}


# Pick a pair whose two templates DIFFER. With identical code sets ("the alias leg got its own
# template, not the canonical leg's") passes whether or not a substitution happened, so it could
# only ever detect a MISSING template — and LC/LETTER_OF_CREDIT and BG/BANK_GUARANTEE are
# byte-identical templates. PROJECT_FINANCE vs PROJECT_LOAN differ (PF carries CP-IA + CP-INS),
# which is what makes the substitution observable. A non-discriminating pair is the fallback, but
# it is called out as such rather than being quietly counted as proof.
CANDIDATES = [(a, t) for a, t in sorted(ALIASES.items())
              if template_codes(a) and template_codes(t)]
DISCRIMINATING = [(a, t) for a, t in CANDIDATES if template_codes(a) != template_codes(t)]
ALIAS_PAIR = (DISCRIMINATING or CANDIDATES or [None])[0]
if ALIAS_PAIR is None:
    check("a declared alias with its own CP template exists to exercise the gate", False,
          f"aliases={ALIASES}")
else:
    alias_type, canon_type = ALIAS_PAIR
    if not DISCRIMINATING:
        note(f"no declared alias has a CP template that DIFFERS from its canonical type's, so the "
             f"'got its own template' assertion on {alias_type}/{canon_type} can only detect a "
             f"missing template, not a substituted one.")
    print(f"    canonical leg {canon_type} · alias leg {alias_type}")
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": "Helix Vocabulary Infra Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": "VOCAB9A01", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "INFRASTRUCTURE", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": canon_type, "requestedAmount": 400_000_000, "currency": "INR",
        "tenorMonths": 96, "purpose": "canonical vs alias facility-type gate",
        "collateralType": "PROPERTY", "collateralValue": 600_000_000, "secured": True},
        actor="rm.user")
    ref = must(st, app, "application")["reference"]
    st, extra = call("POST", f"/origination/api/applications/{ref}/facilities", {
        "facilityType": alias_type, "amount": 150_000_000, "currency": "INR",
        "tenorMonths": 96, "purpose": "same product, legacy name"}, actor="rm.user")
    alias_ref = must(st, extra, "add alias-typed facility")["reference"]
    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities")
    canon_ref = next((f["reference"] for f in facs if f.get("primary")), None)
    check("deal carries one canonical-typed and one alias-typed facility",
          canon_ref is not None and alias_ref is not None
          and {f["facilityType"] for f in facs} == {canon_type, alias_type},
          str([(f["reference"], f["facilityType"]) for f in facs]))

    st, seeded = call("POST", f"/decision/api/cps/{ref}/seed", actor="credit.ops")
    must(st, seeded, "seed CP register")

    def register(facility_ref):
        st_, rows = call("GET", f"/decision/api/cps/{ref}?facilityRef={facility_ref}")
        return must(st_, rows, f"cp register {facility_ref}")

    def gate(facility_ref):
        st_, g = call("GET", f"/decision/api/cps/gate/{ref}/{facility_ref}")
        return must(st_, g, f"cp gate {facility_ref}")

    canon_rows, alias_rows = register(canon_ref), register(alias_ref)
    check(f"the {alias_type} leg seeded a CP register (this is what silently seeded ZERO before)",
          len(alias_rows) > 0, f"{len(alias_rows)} rows")
    check(f"the {canon_type} leg seeded a CP register", len(canon_rows) > 0, f"{len(canon_rows)} rows")
    # LITERAL_THEN_CANONICAL, proven behaviourally: CP template resolution is an EXACT
    # record-key match, so the alias leg must get the template authored for ITS name — the
    # alias declaration must not silently substitute the canonical leg's conditions.
    alias_codes = {r["code"] for r in alias_rows}
    canon_codes = {r["code"] for r in canon_rows}
    check(f"the {alias_type} leg got the template authored for its own name, not "
          f"{canon_type}'s",
          alias_codes == template_codes(alias_type),
          f"{sorted(alias_codes)} vs template {sorted(template_codes(alias_type))}")
    if DISCRIMINATING:
        # The pair was chosen because the two templates differ, so this is the assertion that
        # can actually SEE a substitution: the alias leg's conditions must not equal the
        # canonical leg's.
        check(f"the two legs' registers genuinely differ ({alias_type} carries "
              f"{sorted(template_codes(alias_type) - template_codes(canon_type))})",
              alias_codes != canon_codes,
              f"alias={sorted(alias_codes)} canonical={sorted(canon_codes)}")
        check(f"the {canon_type} leg got ITS own template, unaffected by the alias declaration",
              canon_codes == template_codes(canon_type),
              f"{sorted(canon_codes)} vs template {sorted(template_codes(canon_type))}")

    canon_gate, alias_gate = gate(canon_ref), gate(alias_ref)
    check("both legs are gated CLOSED with mandatory conditions open",
          canon_gate.get("canDrawdown") is False and alias_gate.get("canDrawdown") is False
          and canon_gate.get("mandatoryOpen", 0) > 0 and alias_gate.get("mandatoryOpen", 0) > 0,
          f"canonical={canon_gate.get('canDrawdown')}/{canon_gate.get('mandatoryOpen')} "
          f"alias={alias_gate.get('canDrawdown')}/{alias_gate.get('mandatoryOpen')}")
    check("both legs expose their blockers",
          len(canon_gate.get("blockers") or []) > 0 and len(alias_gate.get("blockers") or []) > 0,
          f"canonical={len(canon_gate.get('blockers') or [])} "
          f"alias={len(alias_gate.get('blockers') or [])}")

    cleared = 0
    for rows in (canon_rows, alias_rows):
        for row in rows:
            if not row.get("mandatory") or row.get("status") != "OPEN":
                continue
            st_, _ = call("POST", f"/decision/api/cps/{row['id']}/clear",
                          {"evidenceRef": "DOC-" + row["code"], "note": "evidence on file"},
                          actor="cad.maker")
            if st_ != 200:
                check(f"clear {row['code']} on {row['facilityRef']}", False, f"{st_}")
                break
            cleared += 1
    print(f"    cleared {cleared} mandatory condition(s) across both legs")
    canon_gate2, alias_gate2 = gate(canon_ref), gate(alias_ref)
    check("both legs OPEN once their mandatory conditions are cleared (a real gate, not a "
          "permanently-closed one)",
          canon_gate2.get("canDrawdown") is True and alias_gate2.get("canDrawdown") is True
          and canon_gate2.get("mandatoryOpen") == 0 and alias_gate2.get("mandatoryOpen") == 0,
          f"canonical={canon_gate2.get('canDrawdown')}/{canon_gate2.get('mandatoryOpen')} "
          f"alias={alias_gate2.get('canDrawdown')}/{alias_gate2.get('mandatoryOpen')}")


if NOTES:
    print("\n-- observations (not assertions) --")
    for i, n in enumerate(NOTES, 1):
        print(f"  [{i}] {n}")

print(f"\n== facility-type vocabulary e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
