#!/usr/bin/env python3
"""
Selector-resolution determinism (A1) — e2e.

ONE method in config-service (`ModelResolveService.resolve`) picks the active
MODEL_DEFINITION *and* the active FINANCIAL_TEMPLATE / PROJECTION_TEMPLATE for a
(jurisdiction, sector, segment) triple. It used to score a candidate by a RAW COUNT of
pinned selector fields, so `{segment: SME}` and `{sector: MANUFACTURING}` tied at 1 and
the winner fell out of `recordKey` ASC order — alphabetical accident. For a template that
silently swapped the chart of accounts; for a MODEL_DEFINITION it silently swapped the
SCORECARD, i.e. the score, grade, PD and price.

The fix gives each selector field a documented precedence weight — segment > sector >
jurisdiction — while keeping the number of pinned fields dominant (a two-field selector
still beats any one-field selector) and keeping highest-version as the final discriminator.

Proves, through the gateway:
  1. segment beats sector on an equal-specificity tie (charts AND scorecards).
  2. a MANUFACTURING borrower in a CAM segment gets that segment's chart/model, not the
     sector chart/model  (CAM records are seeded by scripts/seed_cam_packs_core.py — this
     block self-skips when they are absent; block 5 proves the same property with records
     this suite publishes itself, so the contract is asserted either way).
  3. true specificity ordering is UNCHANGED: a pinned sector still beats the {} default,
     and a two-field selector still beats a higher-precedence single-field selector.
  4. the plain default still resolves for an unpinned query.
  5. precedence outranks version (a higher-version sector record no longer wins back a
     segment record), while version is still the discriminator BETWEEN equal-precedence
     records — and a residual tie resolves deterministically (stable winner, no 500)
     instead of throwing. The ambiguity WARN itself is server-log-only, so what is asserted
     here is the observable contract: non-fatal + stable + version-ordered.
"""
import json
import random
import string
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# Suite-owned selector values — deliberately unique so no other suite's resolution moves.
# Run-unique so the suite is genuinely idempotent against a PERSISTENT ./data. The probe
# block asserts a {segment}-only record wins BEFORE publishing a {segment,sector} record on
# the same segment; with a fixed segment value the two-field record left behind by an earlier
# run satisfies that later query first and defeats the earlier assertion. Matching the
# run-unique fixture convention in scripts/e2e_hygiene.py.
PROBE_SEG = "A1_RESOLVER_PROBE_" + "".join(random.choices(string.ascii_uppercase, k=5))
PROBE_SECTOR = "A1_RESOLVER_SECTOR"
VER_SEG = "A1_RESOLVER_VERSION"
TIE_SEG = "A1_RESOLVER_TIE"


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


def resolve_template(**q):
    """GET /config/api/financial-templates/resolve -> (status, templateKey|None)."""
    qs = "&".join(f"{k}={v}" for k, v in q.items() if v is not None)
    st, b = call("GET", f"/config/api/financial-templates/resolve?{qs}")
    if st != 200 or not isinstance(b, dict):
        return st, None
    return st, (b.get("payload") or {}).get("templateKey")


def resolve_model(**q):
    """GET /config/api/models/resolve -> (status, modelKey|None)."""
    qs = "&".join(f"{k}={v}" for k, v in q.items() if v is not None)
    st, b = call("GET", f"/config/api/models/resolve?{qs}")
    if st != 200 or not isinstance(b, dict):
        return st, None
    return st, (b.get("payload") or {}).get("modelKey")


def active_keys(master_type):
    st, rows = call("GET", f"/config/api/masters/{master_type}")
    rows = must(st, rows, f"list {master_type}")
    return {r["recordKey"] for r in rows if r.get("status") == "ACTIVE"}


def active_version(master_type, record_key):
    """Version of the currently-ACTIVE row for a record key (None when absent)."""
    st, rows = call("GET", f"/config/api/masters/{master_type}")
    rows = must(st, rows, f"list {master_type}")
    for r in rows:
        if r["recordKey"] == record_key and r.get("status") == "ACTIVE":
            return r.get("version")
    return None


def equalise_versions(key_a, key_b, selector, attempts=6):
    """Re-publish whichever FINANCIAL_TEMPLATE key sits on the lower version until both match.

    Needed because the version lines survive in ./data across regression runs, and the tie this
    suite asserts only exists while the two records carry the SAME version."""
    va, vb = active_version("FINANCIAL_TEMPLATE", key_a), active_version("FINANCIAL_TEMPLATE", key_b)
    for _ in range(attempts):
        if va is None or vb is None or va == vb:
            break
        lower = key_a if va < vb else key_b
        publish("FINANCIAL_TEMPLATE", lower, probe_template(lower, selector))
        va, vb = active_version("FINANCIAL_TEMPLATE", key_a), active_version("FINANCIAL_TEMPLATE", key_b)
    return va, vb


def publish(master_type, record_key, payload):
    """Author a master record through maker-checker (SoD: maker != checker) and activate it."""
    st, sub = call("POST", f"/config/api/masters/{master_type}",
                   {"recordKey": record_key, "payload": payload}, actor="master.maker")
    sub = must(st, sub, f"submit {master_type}/{record_key}")
    st, ap = call("POST", f"/config/api/masters/records/{sub['id']}/approve", actor="master.checker")
    return must(st, ap, f"approve {master_type}/{record_key}")


def probe_template(template_key, selector):
    return {"templateKey": template_key, "displayName": f"A1 probe {template_key}",
            "selector": selector, "extraInputLines": [], "extraDerivedLines": [],
            "extraRatios": []}


def probe_model(model_key, selector):
    """A minimal single-dropdown MODEL_DEFINITION — enough to be resolvable."""
    return {"modelKey": model_key, "displayName": f"A1 probe {model_key}",
            "selector": selector,
            "constraints": {"minAnswered": 1, "mandatory": ["risk_view"]},
            "scoring": {"bands": [{"band": "STRONG", "min": 67}, {"band": "ADEQUATE", "min": 45},
                                  {"band": "WEAK", "min": 0}]},
            "sections": [{"key": "OVERALL", "kind": "QUALITATIVE", "label": "Overall", "weight": 1.0,
                          "questions": [{"key": "risk_view", "type": "DROPDOWN", "label": "Credit view",
                                         "weight": 1.0, "required": True,
                                         "options": [{"label": "Strong", "score": 80},
                                                     {"label": "Weak", "score": 40}]}]}]}


print("== 0. Seeded selector records present (the fixture this suite reasons over) ==")
tmpl_keys = active_keys("FINANCIAL_TEMPLATE")
model_keys = active_keys("MODEL_DEFINITION")
check("fin-default {} / fin-sme {segment:SME} / fin-mfg {sector:MANUFACTURING} all ACTIVE",
      {"fin-default", "fin-sme", "fin-mfg"} <= tmpl_keys, str(sorted(tmpl_keys)))
check("corporate-rating-v1 {} / sme-rating-v1 {segment:SME} / corporate-rating-mfg-v1 "
      "{sector:MANUFACTURING} all ACTIVE",
      {"corporate-rating-v1", "sme-rating-v1", "corporate-rating-mfg-v1"} <= model_keys,
      str(sorted(model_keys)))


print("== 1. Equal specificity: segment BEATS sector (the defect) ==")
# An SME manufacturer matches BOTH fin-sme {segment:SME} and fin-mfg {sector:MANUFACTURING}:
# one pinned field each. Precedence (segment > sector) must decide it, NOT recordKey order.
st, key = resolve_template(jurisdiction="IN-RBI", sector="MANUFACTURING", segment="SME")
check("SME + MANUFACTURING chart resolves fin-sme (segment wins), not fin-mfg",
      st == 200 and key == "fin-sme", f"HTTP {st} -> {key}")
# The SAME method selects the scorecard, so this tie is credit-consequential: a heavier
# corporate scorecard would ask different questions and produce a different score/grade/PD.
st, key = resolve_model(jurisdiction="IN-RBI", sector="MANUFACTURING", segment="SME")
check("SME + MANUFACTURING model resolves sme-rating-v1 (segment wins), not corporate-rating-mfg-v1",
      st == 200 and key == "sme-rating-v1", f"HTTP {st} -> {key}")
# Order of the query parameters must never matter.
st, key = resolve_model(segment="SME", sector="MANUFACTURING", jurisdiction="IN-RBI")
check("resolution is independent of query-parameter order",
      st == 200 and key == "sme-rating-v1", f"HTTP {st} -> {key}")


print("== 2. A MANUFACTURING borrower in a CAM segment gets THAT segment's records ==")
# The eight CAM formats are seeded by scripts/seed_cam_packs_core.py (maker-checker), not by
# the Java seeder, so this block asserts only over the formats actually present. Every CAM
# record pins {segment: X} (one field) and therefore used to tie with fin-mfg {sector:
# MANUFACTURING} — and lost whenever its recordKey sorted after "fin-mfg" / "corporate-".
CAM_CORE = [
    ("STANDARD_CORPORATE", "fin-standard-corporate", "cam-standard-corporate-v1"),
    ("NBFC", "fin-nbfc", "cam-nbfc-v1"),
    ("WORKING_CAPITAL", "fin-working-capital", "cam-working-capital-v1"),
    ("TERM_LOAN", "fin-term-loan", "cam-term-loan-v1"),
    ("PROJECT_FINANCE_CAM", "fin-project-finance", "cam-project-finance-v1"),
    ("LEASE_RENTAL_DISCOUNTING", "fin-lrd", "cam-lrd-v1"),
    ("TRADE_FINANCE_LCBG", "fin-trade-lcbg", "cam-trade-lcbg-v1"),
    ("CONSTRUCTION_REAL_ESTATE", "fin-construction-re", "cam-construction-re-v1"),
]
cam_present = [(seg, t, m) for (seg, t, m) in CAM_CORE if t in tmpl_keys or m in model_keys]
if not cam_present:
    print("  SKIP  CAM core packs not seeded (run scripts/seed_cam_packs_core.py) — "
          "block 5 proves the same property with suite-owned records")
for seg, tkey, mkey in cam_present:
    if tkey in tmpl_keys:
        st, key = resolve_template(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=seg)
        check(f"{seg} + MANUFACTURING chart resolves {tkey}, not fin-mfg",
              st == 200 and key == tkey, f"HTTP {st} -> {key}")
    if mkey in model_keys:
        st, key = resolve_model(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=seg)
        check(f"{seg} + MANUFACTURING model resolves {mkey}, not corporate-rating-mfg-v1",
              st == 200 and key == mkey, f"HTTP {st} -> {key}")


print("== 3. True specificity ordering is UNCHANGED (a pinned sector still beats the default) ==")
# MID_CORPORATE has no segment-scoped record, so fin-mfg (1 pinned field) must still beat
# fin-default ({}, 0 pinned fields). Precedence weights must never outrank field count.
st, key = resolve_template(jurisdiction="IN-RBI", sector="MANUFACTURING", segment="MID_CORPORATE")
check("MID_CORPORATE + MANUFACTURING still resolves fin-mfg (specificity 1 beats 0)",
      st == 200 and key == "fin-mfg", f"HTTP {st} -> {key}")
st, key = resolve_model(jurisdiction="IN-RBI", sector="MANUFACTURING", segment="MID_CORPORATE")
check("MID_CORPORATE + MANUFACTURING still resolves corporate-rating-mfg-v1",
      st == 200 and key == "corporate-rating-mfg-v1", f"HTTP {st} -> {key}")
# Segment-only queries (sector absent -> a sector-pinned record cannot match) are unchanged.
st, key = resolve_template(jurisdiction="IN-RBI", segment="SME")
check("SME with no sector still resolves fin-sme", st == 200 and key == "fin-sme", f"HTTP {st} -> {key}")
st, key = resolve_model(jurisdiction="IN-RBI", segment="MID_CORPORATE")
check("MID_CORPORATE with no sector still resolves the default corporate model",
      st == 200 and key == "corporate-rating-v1", f"HTTP {st} -> {key}")


print("== 4. The plain default resolves for an unpinned query ==")
st, key = resolve_template(jurisdiction="IN-RBI")
check("unpinned query resolves fin-default", st == 200 and key == "fin-default", f"HTTP {st} -> {key}")
st, key = resolve_model(jurisdiction="IN-RBI")
check("unpinned query resolves corporate-rating-v1",
      st == 200 and key == "corporate-rating-v1", f"HTTP {st} -> {key}")


print("== 5. Suite-owned probes: precedence holds, but field COUNT still dominates ==")
publish("FINANCIAL_TEMPLATE", "a1-probe-seg", probe_template("a1-probe-seg", {"segment": PROBE_SEG}))
publish("MODEL_DEFINITION", "a1-probe-seg-v1", probe_model("a1-probe-seg-v1", {"segment": PROBE_SEG}))
st, key = resolve_template(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=PROBE_SEG)
check("a freshly-authored segment chart beats the sector chart for a MANUFACTURING borrower",
      st == 200 and key == "a1-probe-seg", f"HTTP {st} -> {key}")
st, key = resolve_model(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=PROBE_SEG)
check("a freshly-authored segment model beats the sector model for a MANUFACTURING borrower",
      st == 200 and key == "a1-probe-seg-v1", f"HTTP {st} -> {key}")
# Now publish a TWO-field selector on the same segment: it must win, proving the precedence
# bonus can never outweigh an extra pinned field (the "do not over-fix" guard).
publish("FINANCIAL_TEMPLATE", "a1-probe-both",
        probe_template("a1-probe-both", {"segment": PROBE_SEG, "sector": "MANUFACTURING"}))
publish("MODEL_DEFINITION", "a1-probe-both-v1",
        probe_model("a1-probe-both-v1", {"segment": PROBE_SEG, "sector": "MANUFACTURING"}))
st, key = resolve_template(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=PROBE_SEG)
check("a {segment,sector} chart beats the {segment}-only chart (2 pinned fields > 1)",
      st == 200 and key == "a1-probe-both", f"HTTP {st} -> {key}")
st, key = resolve_model(jurisdiction="IN-RBI", sector="MANUFACTURING", segment=PROBE_SEG)
check("a {segment,sector} model beats the {segment}-only model (2 pinned fields > 1)",
      st == 200 and key == "a1-probe-both-v1", f"HTTP {st} -> {key}")
# ...and the {segment}-only record still serves a borrower in the same segment from another
# sector (the two-field record cannot match, so nothing was shadowed permanently).
st, key = resolve_model(jurisdiction="IN-RBI", sector="SERVICES", segment=PROBE_SEG)
check("the {segment}-only model still serves the same segment in another sector",
      st == 200 and key == "a1-probe-seg-v1", f"HTTP {st} -> {key}")


print("== 6. Precedence outranks version; version still separates equal-precedence records ==")
# A version bump must NOT be a back door around precedence: publish a suite-owned SECTOR record
# TWICE (so it carries the higher version) and a SEGMENT record once. If version were still
# consulted before precedence, a bank could silently take a segment programme back by
# re-publishing a sector record — exactly the kind of invisible re-ordering this unit removes.
publish("FINANCIAL_TEMPLATE", "a1-ver-sector", probe_template("a1-ver-sector", {"sector": PROBE_SECTOR}))
publish("FINANCIAL_TEMPLATE", "a1-ver-sector", probe_template("a1-ver-sector", {"sector": PROBE_SECTOR}))
publish("FINANCIAL_TEMPLATE", "a1-ver-segment", probe_template("a1-ver-segment", {"segment": VER_SEG}))
v_sec = active_version("FINANCIAL_TEMPLATE", "a1-ver-sector")
v_seg = active_version("FINANCIAL_TEMPLATE", "a1-ver-segment")
check("fixture: the sector record carries the strictly HIGHER version",
      v_sec is not None and v_seg is not None and v_sec > v_seg, f"sector v{v_sec} vs segment v{v_seg}")
st, key = resolve_template(jurisdiction="IN-RBI", sector=PROBE_SECTOR, segment=VER_SEG)
check("the LOWER-version segment record still wins (precedence outranks version)",
      st == 200 and key == "a1-ver-segment", f"HTTP {st} -> {key}")

# Two records at identical weight ({segment: TIE_SEG}, one pinned field each) AND identical
# version: genuinely ambiguous. The resolver must NOT throw — it logs a WARN naming every tied
# candidate (server-side; not observable through the API) and returns a stable winner.
publish("FINANCIAL_TEMPLATE", "a1-tie-alpha", probe_template("a1-tie-alpha", {"segment": TIE_SEG}))
publish("FINANCIAL_TEMPLATE", "a1-tie-zulu", probe_template("a1-tie-zulu", {"segment": TIE_SEG}))
# The regression harness runs against a persistent ./data, so on a second run these two keys
# start out at DIFFERENT versions (the block below bumps zulu) and the tie path would never be
# entered. Level the version lines explicitly so the ambiguity is real on every run.
va, vz = equalise_versions("a1-tie-alpha", "a1-tie-zulu", {"segment": TIE_SEG})
check("fixture: both tie candidates carry the SAME version (a real, unseparable tie)",
      va is not None and va == vz, f"alpha v{va} vs zulu v{vz}")
st1, k1 = resolve_template(jurisdiction="IN-RBI", segment=TIE_SEG)
st2, k2 = resolve_template(jurisdiction="IN-RBI", segment=TIE_SEG)
check("an unseparable tie still resolves (no 500) and is stable across calls",
      st1 == 200 and st2 == 200 and k1 == k2 and k1 in ("a1-tie-alpha", "a1-tie-zulu"),
      f"HTTP {st1}/{st2} -> {k1}/{k2}")
# Re-publish zulu: maker-checker supersedes the active row with vN+1 on the same key, so zulu
# now carries the higher version and must win the otherwise-equal tie.
publish("FINANCIAL_TEMPLATE", "a1-tie-zulu", probe_template("a1-tie-zulu", {"segment": TIE_SEG}))
st, key = resolve_template(jurisdiction="IN-RBI", segment=TIE_SEG)
check("the higher-version record wins an otherwise-equal tie (version tie-break preserved)",
      st == 200 and key == "a1-tie-zulu", f"HTTP {st} -> {key}")


print(f"\n== resolver precedence e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
