#!/usr/bin/env python3
"""
Fixture blind-spots + pack-fallback parity — e2e (R7 B2).

This suite exists because two real defects shipped past a green regression: the
ASSERTIONS were right, the FIXTURES could not see the bug. It closes two such
blind spots.

PART 1 — multi-facility / mixed-type fixtures.
Every other suite's deal carries exactly ONE facility whose type equals the
application's headline `facilityType`. On such a deal "resolve the ASSESSED
facility" and "resolve the DEAL's headline facility" are observationally
identical, so a per-facility engine that reads the deal-level attribute passes
every test. Here one deal carries THREE facilities that deliberately disagree
with the headline and with each other:

    application.facilityType = WORKING_CAPITAL   (FUND_BASED, revolving)
      · primary  WORKING_CAPITAL   200,000,000 INR / 36m
      · added    LETTER_OF_CREDIT   60,000,000 INR / 12m  (NON_FUND_BASED)
      · added    TERM_LOAN          90,000,000 INR / 84m  (FUND_BASED, non-revolving)

Type, amount AND tenor differ per facility, so any engine that substitutes a
deal-level attribute for a facility-level one is caught on at least one axis.
Four per-facility surfaces are asserted: drawing power (portfolio), the limit
tree node (limit), the per-facility capital trace (risk) and the CP register
(decision).

PART 2 — pack-fallback parity.
Consumers read rule-pack values through a hard-coded fallback, e.g.
`pack.number("dp_stock_margin_pct", 0.25)`. If a consumer's fallback does not
equal the value seeded into the pack, a fresh install and an upgraded
deployment compute DIFFERENT figures, silently — and an upgraded deployment can
legitimately be running on the fallback, because an additive seeder does not
rewrite an EXISTING pack's payload. This part enumerates every numeric pack-key
fallback in the Java sources and compares it against the seeded packs.

Reading the repo's Java sources from disk inside a test is deliberate here: the
fallback is a compile-time constant that no runtime API exposes, so the source
IS the only observable. Nothing about the key set is hard-coded — the keys, their
fallbacks and the (jurisdiction, packType) inventory are all DISCOVERED at run
time (the latter from RulePackSeeder), so a newly added key or pack type is
picked up automatically and cannot slip past this check.

Requires a stack whose config-service has been seeded (the default). IN-RBI is
the jurisdiction under test in Part 1 because drawing-power monitoring is an
IN-RBI pack feature.

Part 1 is written against the per-facility resolution contract: the
drawing-power assessment reports the ASSESSED facility's own `facilityType` and
its FACILITY_MASTER `facilityClassification`. On a tree that predates that
contract those fields do not exist and the section fails — by design; the
assertions state the correct behaviour rather than the behaviour of an older
tree.

Part 2 is printed FIRST (sections 1-3) even though it is the second theme: it is
read-only, so unlike Part 1 (sections 4-8) it cannot abort on a fixture problem,
and running it first means its signal survives a failure to build the deal.
"""
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL = 0, 0
NOTES = []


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


def num(v):
    """Numeric value of a JSON scalar, or None. BigDecimal columns can serialise as
    either a JSON number or a quoted decimal string, so both are accepted."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


# ============================================================ PART 2 — pack-fallback parity
# Runs FIRST: it is read-only and cannot abort on a fixture problem, so its signal
# survives even if the mixed-facility deal in Part 1 fails to build.

print("== 1. Pack-key fallbacks are enumerable from the Java sources ==")

# `pack.number("key", default)` — the default is a compile-time constant that no runtime
# API exposes, so the source file is the only place it can be observed. Restricting the
# second group to "no parens, no commas" keeps this to genuinely simple defaults and
# skips call sites whose default is itself an expression (e.g. `defaultPd(grade)`),
# which are reported separately rather than guessed at.
NUMBER_RE = re.compile(r'\.number\(\s*"([A-Za-z0-9_]+)"\s*,\s*([^(),]+?)\s*\)')
# Every literal-key call site, however complex its default. Compared against NUMBER_RE's
# haul so a future `.number("k", Math.max(a, b))` cannot be silently skipped by the
# stricter pattern — an uncounted call site is an unchecked fallback.
ANY_KEYED_NUMBER_RE = re.compile(r'\.number\(\s*"([A-Za-z0-9_]+)"\s*,')
# pack("code", "TYPE", "JURISDICTION", payload) in the rule-pack seeder. Read rather
# than hard-coded so a newly seeded pack type is covered automatically.
PACK_SEED_RE = re.compile(r'pack\(\s*"[^"]+"\s*,\s*"([A-Z_0-9]+)"\s*,\s*"([A-Za-z-]+)"')


def java_literal(raw):
    """Java numeric literal -> float, or None when the default is not a plain literal.
    Strips the d/f/l type suffixes; a long literal must not be mistaken for a sentinel."""
    t = raw.strip().replace("_", "")
    if t[-1:] in ("d", "D", "f", "F", "l", "L"):
        t = t[:-1]
    try:
        return float(t)
    except ValueError:
        return None


def pack_number(payload, key):
    """The value `RulePackDto.number()` would actually read: a top-level entry that is a
    JSON *number*. Anything else (a quoted decimal, a string, a nested map) makes the Java
    `v instanceof Number` test fail and the consumer falls through to its hard-coded
    fallback — so a numeric-looking STRING must not be scored as parity-matching here,
    which is why this is stricter than the tolerant num() used on BigDecimal columns."""
    v = payload.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


fallbacks = {}       # key -> {value, sites[]}
non_literal = {}     # key -> sites[]  (sentinels / expressions)
all_sites = 0        # literal-key call sites seen by the loose pattern
matched_sites = 0    # literal-key call sites parsed by the strict pattern
java_files = sorted(ROOT.glob("*/src/main/java/**/*.java"))
for f in java_files:
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        continue
    rel = f.relative_to(ROOT).as_posix()
    all_sites += len(ANY_KEYED_NUMBER_RE.findall(text))
    for m in NUMBER_RE.finditer(text):
        matched_sites += 1
        key, raw = m.group(1), m.group(2)
        site = f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"
        val = java_literal(raw)
        if val is None:
            non_literal.setdefault(key, []).append(f"{site} ({raw.strip()})")
            continue
        entry = fallbacks.setdefault(key, {"value": val, "sites": []})
        entry["sites"].append(site)
        if abs(entry["value"] - val) > 1e-12:
            entry.setdefault("conflicts", set()).add(val)

check("java sources are readable from the suite", len(java_files) > 100, f"{len(java_files)} files")
check("every literal-key pack.number(...) call site was parsed (none silently skipped)",
      all_sites == matched_sites,
      f"{matched_sites} of {all_sites} parsed — a call site whose default is an expression "
      f"needs adding to this scan, not ignoring")
check("numeric pack-key fallbacks enumerated (>= 30 distinct keys expected)",
      len(fallbacks) >= 30, f"{len(fallbacks)} keys: {sorted(fallbacks)}")
# Two consumers of the SAME key with DIFFERENT fallbacks disagree with each other
# regardless of what the pack says — a divergence with no possible correct pack value.
conflicted = {k: sorted(v["conflicts"]) for k, v in fallbacks.items() if v.get("conflicts")}
check("no two consumers of the same pack key use different fallbacks", not conflicted,
      str(conflicted))

seeder = ROOT / "config-service/src/main/java/com/helix/config/seed/RulePackSeeder.java"
seeded_pairs = sorted(set(PACK_SEED_RE.findall(seeder.read_text(encoding="utf-8")))) \
    if seeder.exists() else []
check("(packType, jurisdiction) inventory read from RulePackSeeder", len(seeded_pairs) >= 20,
      f"{len(seeded_pairs)} pairs")
jurisdictions = sorted({j for _, j in seeded_pairs})
check("both jurisdictions in play are covered by the inventory",
      {"IN-RBI", "AE-CBUAE"} <= set(jurisdictions), str(jurisdictions))


print("\n== 2. Every seeded pack value equals its consumer's fallback ==")

# Fetch each seeded pack once. `number()` reads TOP-LEVEL payload keys only, and only
# when the value is a Number — anything else falls through to the fallback, so only
# top-level numeric entries are comparable.
payloads = {}   # (jurisdiction, type) -> payload dict
for ptype, jur in seeded_pairs:
    st, pk = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type={ptype}")
    if st == 200 and isinstance(pk, dict) and isinstance(pk.get("payload"), dict):
        payloads[(jur, ptype)] = pk["payload"]
check("every seeded (jurisdiction, packType) pair resolves an active pack with a payload",
      len(payloads) == len(seeded_pairs),
      f"{len(payloads)}/{len(seeded_pairs)} — missing "
      f"{sorted(set(seeded_pairs) - {(t, j) for (j, t) in payloads})}")

# Keys whose seeded value legitimately DIFFERS between jurisdictions: no single
# hard-coded constant can equal all of them, so parity is not the right expectation.
# They are pinned here so a NEW divergence cannot appear unreviewed, and are still
# required to equal at least one seeded value (never a third, unreviewed number).
REGIME_VARYING = {
    "hurdle_raroc":             "RBI 15% vs CBUAE 13.5% target RAROC hurdle",
    "cost_of_funds":            "INR 7.5% vs AED 4.5% funding cost",
    "opex_rate":                "1.0% vs 1.1% cost-to-serve",
    "single_name_pct_capital":  "RBI LEF 15% vs CBUAE 25% single-name cap",
}
# Keys that at least one jurisdiction expresses by OMITTING them, where omission must mean
# "feature off / no floor". The fallback therefore HAS to be the off value, and being
# unequal to the value the other regime seeds is correct — but only while the omission is
# real, which is asserted below rather than assumed. Each also carries a residual risk that
# is stated in a note, not swept away: a pack for a regime that DOES use the feature but
# predates the key silently loses the behaviour, which is precisely the additive-seeder
# upgrade path this suite exists for.
OFF_BY_DEFAULT = {
    "sma_enabled":                  (0.0, "RBI SMA sub-classification off unless a pack enables it"),
    "drawing_power_enabled":        (0.0, "DP monitoring off unless a pack enables it"),
    "restructure_npa_hold_months":  (0.0, "no restructure hold unless a pack sets a period"),
}
# Keys seeded in EVERY jurisdiction but with different values, where the fallback is the
# arithmetic identity rather than any regime's number — so an outage cannot make one
# regime's overlay appear on another's book. Not the same case as OFF_BY_DEFAULT: nothing
# is omitted anywhere, so the "absence means off" premise does not apply.
NEUTRAL_MULTIPLIER = {
    "ecl_macro_overlay": (1.0, "identity multiplier; IN 1.10 / AE 1.05 are supervisory overlays"),
}
EXEMPT = set(REGIME_VARYING) | set(OFF_BY_DEFAULT) | set(NEUTRAL_MULTIPLIER)

# How "absent on purpose" is told apart from "mismatched": absence is directly
# observable — the key is simply not a member of the pack payload, so there is no
# seeded value to disagree with and that (jurisdiction, pack) is skipped. A mismatch
# requires the key to be PRESENT with a numerically different value. AE-CBUAE's
# PROVISIONING pack, for instance, omits every RBI overlay key (sma_*, dp_*, irac_*):
# those are skipped for AE-CBUAE and still checked for IN-RBI, where they are present.
uniform_checked = 0
mismatches, unseeded, non_numeric = [], [], []
# Which (jurisdiction, packType) pairs could carry a key at all: the pack types that
# actually seed it somewhere. Used to tell "omitted by this regime" from "this pack type
# was never the key's home".
home_types = {}
for key in sorted(fallbacks) + sorted(non_literal):
    home_types[key] = {t for (j, t), p in payloads.items() if key in p}

for key in sorted(fallbacks):
    fb = fallbacks[key]["value"]
    site = fallbacks[key]["sites"][0]
    seen = []            # (jurisdiction, packType, seeded value)
    omitted = []         # (jurisdiction, packType) that could carry the key but does not
    for (jur, ptype), payload in payloads.items():
        if key not in payload:
            if ptype in home_types[key]:
                omitted.append((jur, ptype))
            continue
        v = pack_number(payload, key)
        if v is None:
            non_numeric.append(f"{key} in {jur}/{ptype} = {payload[key]!r}")
            continue
        seen.append((jur, ptype, v))

    if not seen:
        unseeded.append(f"{key} (fallback {fb}, {site})")
        continue

    if key in OFF_BY_DEFAULT:
        want, why = OFF_BY_DEFAULT[key]
        check(f"[off-by-default] {key} fallback is the off value {want} ({why})",
              abs(fb - want) < 1e-12, f"fallback={fb}")
        # The exemption is only sound while some regime really does omit the key. If every
        # pack seeds it, "absence means off" is no longer a live case and parity is the
        # right expectation again — so the table must be revisited, not trusted.
        check(f"[off-by-default] {key} really is omitted by at least one pack "
              f"(else the off-value exemption no longer applies)",
              bool(omitted),
              f"every pack that could carry {key} seeds it ({[f'{j}/{t}' for j, t, _ in seen]}) "
              f"— reclassify {key} as uniform and require fallback parity")
        enabled = sorted({j for j, _, v in seen if abs(v - want) > 1e-12})
        if enabled:
            note(f"pack-fallback: {key} defaults to {want} (off) but {'/'.join(enabled)} seeds a "
                 f"live value {sorted({v for _, _, v in seen})}. An {'/'.join(enabled)} pack that "
                 f"predates the key therefore runs with the behaviour SILENTLY OFF — fail-open, "
                 f"not inert. Additive seeding does not rewrite an existing payload, so an "
                 f"upgraded deployment needs the key back-filled explicitly ({site}).")
        continue

    if key in NEUTRAL_MULTIPLIER:
        want, why = NEUTRAL_MULTIPLIER[key]
        check(f"[neutral] {key} fallback is the identity {want} ({why})",
              abs(fb - want) < 1e-12, f"fallback={fb}")
        check(f"[neutral] {key} fallback is no regime's own value (an outage cannot "
              f"apply one regime's overlay to another)",
              all(abs(fb - v) > 1e-12 for _, _, v in seen),
              f"fallback={fb} seeded={sorted({v for _, _, v in seen})}")
        note(f"pack-fallback: {key} defaults to the identity {want} while every regime seeds a "
             f"real overlay {sorted({v for _, _, v in seen})}, so a pack missing the key drops "
             f"the overlay entirely ({site}).")
        continue

    if key in REGIME_VARYING:
        values = {v for _, _, v in seen}
        check(f"[regime-varying] {key} really does differ across regimes "
              f"({REGIME_VARYING[key]})",
              len(values) > 1,
              f"seeded {sorted(values)} — values converged, so reclassify {key} as uniform "
              f"and require fallback parity")
        check(f"[regime-varying] {key} fallback matches a seeded regime value, not a third number",
              any(abs(fb - v) < 1e-12 for v in values),
              f"fallback={fb} seeded={sorted(values)}")
        mirrors = sorted({j for j, _, v in seen if abs(fb - v) < 1e-12})
        if mirrors:
            note(f"pack-fallback: {key} fallback {fb} is {'/'.join(mirrors)}'s own value, so a "
                 f"config-service outage prices the other regime on {'/'.join(mirrors)} numbers "
                 f"({site}).")
        continue

    uniform_checked += 1
    bad = [f"{j}/{t}={v}" for j, t, v in seen if abs(fb - v) > 1e-12]
    if bad:
        mismatches.append(f"{key}: fallback {fb} vs {', '.join(bad)} ({site})")
    # The per-key check is the report; a single aggregate check on top of it would count
    # the same divergence twice in the regression tally.
    check(f"{key}: consumer fallback {fb} == every seeded value",
          not bad, f"seeded {', '.join(bad)} @ {site}")

print(f"    uniform keys compared: {uniform_checked} · exempt: {len(EXEMPT)} · "
      f"unseeded: {len(unseeded)} · divergent: {len(mismatches)}")
check("no pack key is seeded with a non-numeric value (number() would silently fall back)",
      not non_numeric, " | ".join(non_numeric))
check(f"the uniform-key parity sweep actually ran over the packs ({uniform_checked} keys)",
      uniform_checked >= 20, f"only {uniform_checked} uniform keys compared")

# Classification tables must not rot: an entry for a key that no longer exists in the
# sources is a stale exemption that would hide a future mismatch.
stale = sorted(EXEMPT - set(fallbacks))
check("no stale entry in the pack-fallback exemption tables", not stale, str(stale))

for key in sorted(unseeded):
    note(f"pack-fallback: {key} is seeded in NO pack — every deployment runs on the "
         f"consumer's fallback, so there is nothing to diverge from (yet).")

# A non-literal default (e.g. Double.MAX_VALUE) is a fail-safe sentinel: unconfigured
# means "nothing qualifies". That is only sound if some pack actually carries the key,
# otherwise the feature is permanently inert.
print("\n== 3. Sentinel-defaulted keys are actually configured somewhere ==")
check("sentinel-defaulted pack keys were found (documenting the pattern exists)",
      len(non_literal) >= 1, str(sorted(non_literal)))
for key in sorted(non_literal):
    where = [f"{j}/{t}" for (j, t), p in payloads.items() if pack_number(p, key) is not None]
    check(f"[sentinel] {key} is seeded in at least one pack (else the feature is dead)",
          bool(where), f"default is a sentinel at {non_literal[key][0]} and no pack sets it")
    if where:
        note(f"pack-fallback: {key} defaults to a fail-safe sentinel "
             f"({non_literal[key][0]}) and is configured in {', '.join(sorted(where))}.")



# ============================================================ PART 1 — mixed-facility fixture
# Builds the deal whose facilities disagree with the application headline, then asserts
# four per-facility surfaces against it.

def spread_line(v):
    return {"value": v, "sourceDocument": "blindspot.pdf", "sourcePage": "P1",
            "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": spread_line(rev), "COGS": spread_line(cogs), "OPERATING_EXPENSES": spread_line(opex),
        "DEPRECIATION": spread_line(rev * 0.04), "INTEREST_EXPENSE": spread_line(intexp),
        "TAX": spread_line(rev * 0.025), "TOTAL_ASSETS": spread_line(ta), "CURRENT_ASSETS": spread_line(ca),
        "CASH": spread_line(cash), "CURRENT_LIABILITIES": spread_line(cl), "SHORT_TERM_DEBT": spread_line(std),
        "LONG_TERM_DEBT": spread_line(ltd), "CURRENT_PORTION_LTD": spread_line(std * 0.4),
        "NET_WORTH": spread_line(nw), "CFO": spread_line(cfo)}}


# Facility plan. The application headline is WORKING_CAPITAL, so the primary facility
# (auto-created by origination from the application) is WORKING_CAPITAL. The two ADDED
# facilities disagree with the headline on type, amount and tenor.
HEADLINE_TYPE = "WORKING_CAPITAL"
WC_AMOUNT, WC_TENOR = 200_000_000, 36
LC_AMOUNT, LC_TENOR = 60_000_000, 12
TL_AMOUNT, TL_TENOR = 90_000_000, 84
COLLATERAL_VALUE = 120_000_000


def build_mixed_deal(suffix):
    """A WORKING_CAPITAL-headline IN-RBI deal carrying a WC + an LC + a TL facility."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Blindspot {suffix} Ltd", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"BLIND{suffix}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, "counterparty")

    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"],
        "counterpartyName": cp["legalName"], "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "facilityType": HEADLINE_TYPE, "requestedAmount": WC_AMOUNT, "currency": "INR",
        "tenorMonths": WC_TENOR, "purpose": "WC + LC line + term loan",
        "collateralType": "PROPERTY", "collateralValue": COLLATERAL_VALUE,
        "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]

    # The mixed-type facilities. Amount and tenor differ from the headline too, so an
    # engine that substitutes the deal-level figure is caught on three axes, not one.
    st, lc = call("POST", f"/origination/api/applications/{ref}/facilities", {
        "facilityType": "LETTER_OF_CREDIT", "amount": LC_AMOUNT, "currency": "INR",
        "tenorMonths": LC_TENOR, "purpose": "import LC line"}, actor="rm.user")
    lc_ref = must(st, lc, "add LC facility")["reference"]
    st, tl = call("POST", f"/origination/api/applications/{ref}/facilities", {
        "facilityType": "TERM_LOAN", "amount": TL_AMOUNT, "currency": "INR",
        "tenorMonths": TL_TENOR, "purpose": "capex term loan"}, actor="rm.user")
    tl_ref = must(st, tl, "add TERM_LOAN facility")["reference"]

    call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        period("FY2024", 5e9, 3.0e9, 0.8e9, 0.12e9, 6e9, 2.6e9, 0.7e9, 1.4e9, 0.45e9, 1.1e9, 3.0e9, 0.9e9),
        period("FY2023", 4.5e9, 2.8e9, 0.78e9, 0.13e9, 5.6e9, 2.4e9, 0.6e9, 1.4e9, 0.5e9, 1.15e9, 2.7e9, 0.8e9),
    ]}, actor="analyst.user")
    call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
    call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
    # SoD: the confirming credit officer is not the analyst who rated.
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    st, cap = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
    cap = must(st, cap, "capital")

    st, facs = call("GET", f"/origination/api/applications/{ref}/facilities")
    facs = must(st, facs, "facilities")
    by_ref = {f["reference"]: f for f in facs}
    wc_ref = next(f["reference"] for f in facs if f.get("primary"))
    return {"cp": cp, "ref": ref, "cap": cap, "facilities": facs, "by_ref": by_ref,
            "wc": wc_ref, "lc": lc_ref, "tl": tl_ref}


print("== 4. Fixture: a deal whose facilities DISAGREE with the deal headline ==")
d = build_mixed_deal("MIX")
ref, wc, lc, tl = d["ref"], d["wc"], d["lc"], d["tl"]
check("deal carries 3 facilities of 3 different types", len(d["facilities"]) == 3
      and {f["facilityType"] for f in d["facilities"]}
      == {"WORKING_CAPITAL", "LETTER_OF_CREDIT", "TERM_LOAN"},
      str([f["facilityType"] for f in d["facilities"]]))
check("the primary facility carries the deal headline type (so headline != added types)",
      d["by_ref"][wc]["facilityType"] == HEADLINE_TYPE
      and d["by_ref"][lc]["facilityType"] != HEADLINE_TYPE
      and d["by_ref"][tl]["facilityType"] != HEADLINE_TYPE,
      str({r: d["by_ref"][r]["facilityType"] for r in (wc, lc, tl)}))
check("each facility carries its own amount + tenor (three distinct pairs)",
      {(d["by_ref"][r]["amount"], d["by_ref"][r]["tenorMonths"]) for r in (wc, lc, tl)}
      == {(WC_AMOUNT, WC_TENOR), (LC_AMOUNT, LC_TENOR), (TL_AMOUNT, TL_TENOR)},
      str([(d["by_ref"][r]["amount"], d["by_ref"][r]["tenorMonths"]) for r in (wc, lc, tl)]))

# Fund/non-fund framing is DATA (FACILITY_MASTER), never a code table — read the
# expectation from config rather than hard-coding it, and guard the fixture itself:
# if LETTER_OF_CREDIT were ever reclassified FUND_BASED the mixed deal would stop
# exercising the fund/non-fund split and this suite would silently test nothing.
st, fm = call("GET", "/config/api/masters/FACILITY_MASTER")
fm = must(st, fm, "FACILITY_MASTER")
CLASSIFICATION = {r["recordKey"]: (r.get("payload") or {}).get("classification")
                  for r in fm if (r.get("payload") or {}).get("classification")}
check("FACILITY_MASTER splits the fixture's types across fund / non-fund",
      CLASSIFICATION.get("WORKING_CAPITAL") == "FUND_BASED"
      and CLASSIFICATION.get("TERM_LOAN") == "FUND_BASED"
      and CLASSIFICATION.get("LETTER_OF_CREDIT") == "NON_FUND_BASED",
      str({k: CLASSIFICATION.get(k) for k in ("WORKING_CAPITAL", "TERM_LOAN", "LETTER_OF_CREDIT")}))

# Facility types the platform OFFERS (CODE_VALUE FACILITY_TYPE) but FACILITY_MASTER
# cannot classify -> drawing power would report classification UNKNOWN for them.
st, ftcodes = call("GET", "/config/api/code-values/FACILITY_TYPE")
OFFERED_TYPES = set()
if st == 200 and isinstance(ftcodes, dict):
    OFFERED_TYPES = {c.get("code") for c in (ftcodes.get("values") or []) if c.get("code")}
    unclassified = sorted(OFFERED_TYPES - set(CLASSIFICATION))
    if unclassified:
        note("FACILITY_MASTER has no record for these offered FACILITY_TYPE code values, so "
             f"drawing power reports classification=UNKNOWN for them: {unclassified} "
             "(config-service MasterSeeder: the FACILITY_MASTER seedActive rows vs the "
             "codes(\"FACILITY_TYPE\", ...) block, which is commented 'kept aligned with "
             "FACILITY_MASTER record keys').")


print("\n== 5. Drawing power resolves the ASSESSED facility, not the deal headline ==")
st, exp = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/register",
               {"daysPastDue": 0}, actor="credit.ops")
exp = must(st, exp, "register exposure")
# The exposure record's facilityType is the APPLICATION-level headline by design. It is
# the wrong answer for two of the three facilities — which is exactly what makes this
# fixture able to see the bug.
check("booked exposure carries the deal-level headline facilityType (the wrong-answer source)",
      exp.get("facilityType") == HEADLINE_TYPE, str(exp.get("facilityType")))
ead_before = exp["ead"]


def dp(facility_ref, sanctioned, stock=100_000_000, debtors=50_000_000, creditors=20_000_000):
    """One DP assessment. `sanctioned` is the ASSESSED facility's own sanctioned limit —
    passing the deal headline 200M for all three legs would have this fixture commit the
    very deal-for-facility substitution the suite exists to catch."""
    st, r = call("POST", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power", {
        "facilityRef": facility_ref, "stock": stock, "debtors": debtors, "creditors": creditors,
        "debtorsOver90Days": 0, "sanctionedLimit": sanctioned, "outstanding": 40_000_000,
        "currency": "INR"}, actor="credit.ops")
    return must(st, r, f"drawing power {facility_ref}")


dp_lc = dp(lc, LC_AMOUNT)
check("LC facility assessed as LETTER_OF_CREDIT (not the WORKING_CAPITAL headline)",
      dp_lc.get("facilityType") == "LETTER_OF_CREDIT", str(dp_lc.get("facilityType")))
check("LC facility classified NON_FUND_BASED (headline WORKING_CAPITAL is FUND_BASED)",
      dp_lc.get("facilityClassification") == "NON_FUND_BASED",
      str(dp_lc.get("facilityClassification")))
dp_tl = dp(tl, TL_AMOUNT)
check("TERM_LOAN facility assessed as TERM_LOAN / FUND_BASED (not LC-special-casing)",
      dp_tl.get("facilityType") == "TERM_LOAN"
      and dp_tl.get("facilityClassification") == "FUND_BASED",
      f"{dp_tl.get('facilityType')} / {dp_tl.get('facilityClassification')}")
dp_wc = dp(wc, WC_AMOUNT)
check("WC facility assessed as WORKING_CAPITAL / FUND_BASED",
      dp_wc.get("facilityType") == HEADLINE_TYPE
      and dp_wc.get("facilityClassification") == "FUND_BASED",
      f"{dp_wc.get('facilityType')} / {dp_wc.get('facilityClassification')}")
# Explicitly non-vacuous: both sides must be present. Comparing two None values would
# report PASS on a response that carries no classification at all, which would make the
# one assertion whose job is proving FACILITY_MASTER drives the framing unfalsifiable.
resolved = [(a.get("facilityType"), a.get("facilityClassification")) for a in (dp_lc, dp_tl, dp_wc)]
check("every assessed classification agrees with FACILITY_MASTER (config, not a code table)",
      len(resolved) == 3
      and all(t in CLASSIFICATION and c is not None and c == CLASSIFICATION[t] for t, c in resolved),
      f"{resolved} vs master {CLASSIFICATION}")
# Each assessment must record the limit it was actually given, not another leg's.
check("each assessment records ITS facility's sanctioned limit",
      (num(dp_lc.get("sanctionedLimit")), num(dp_tl.get("sanctionedLimit")),
       num(dp_wc.get("sanctionedLimit"))) == (LC_AMOUNT, TL_AMOUNT, WC_AMOUNT),
      str([dp_lc.get("sanctionedLimit"), dp_tl.get("sanctionedLimit"), dp_wc.get("sanctionedLimit")]))
# A facilityRef that is not a facility of THIS deal must not silently borrow another
# deal's type; it falls back to the deal-level type rather than inventing one.
dp_bogus = dp("FAC-NOT-ON-THIS-DEAL", WC_AMOUNT)
check("unresolvable facilityRef falls back to the deal type (never another facility's)",
      dp_bogus.get("facilityType") == HEADLINE_TYPE, str(dp_bogus.get("facilityType")))

st, hist = call("GET", f"/portfolio/api/portfolio/exposures/{ref}/drawing-power?facilityRef={lc}")
hist = must(st, hist, "dp history by facility")
check("DP history filtered by facilityRef returns only that facility's assessments",
      len(hist) >= 1 and all(h.get("facilityRef") == lc for h in hist),
      str({h.get("facilityRef") for h in hist}))
st, exp_after = call("GET", f"/portfolio/api/portfolio/exposures/{ref}")
check("advisory invariant: four DP assessments left the authoritative EAD untouched",
      abs(must(st, exp_after, "exposure after")["ead"] - ead_before) < 1.0,
      f"{ead_before} -> {exp_after.get('ead')}")


print("\n== 6. Limit tree builds each node from ITS facility, not the deal headline ==")
st, tree = call("POST", f"/limits/api/limits/build/{ref}", actor="credit.ops")
must(st, tree, "build limit tree")


def node(facility_ref):
    st, n = call("GET", f"/limits/api/limits/by-facility?applicationRef={ref}&facilityRef={facility_ref}")
    return must(st, n, f"limit node {facility_ref}")


n_wc, n_lc, n_tl = node(wc), node(lc), node(tl)
check("each facility node carries its OWN productType",
      (n_wc.get("productType"), n_lc.get("productType"), n_tl.get("productType"))
      == (HEADLINE_TYPE, "LETTER_OF_CREDIT", "TERM_LOAN"),
      str([n_wc.get("productType"), n_lc.get("productType"), n_tl.get("productType")]))
check("each facility node carries its OWN sanctioned amount",
      (num(n_wc.get("sanctionedAmount")), num(n_lc.get("sanctionedAmount")),
       num(n_tl.get("sanctionedAmount"))) == (WC_AMOUNT, LC_AMOUNT, TL_AMOUNT),
      str([n_wc.get("sanctionedAmount"), n_lc.get("sanctionedAmount"), n_tl.get("sanctionedAmount")]))
check("each facility node carries its OWN tenor (deal tenor is 36m)",
      (n_wc.get("tenorMonths"), n_lc.get("tenorMonths"), n_tl.get("tenorMonths"))
      == (WC_TENOR, LC_TENOR, TL_TENOR),
      str([n_wc.get("tenorMonths"), n_lc.get("tenorMonths"), n_tl.get("tenorMonths")]))
# Revolving is derived per facility type: a TERM_LOAN is not revolving while the WC line
# and the LC line are. A deal-level derivation would mark all three revolving.
check("revolving flag derived per facility (TERM_LOAN false, WC + LC true)",
      n_wc.get("revolving") is True and n_lc.get("revolving") is True
      and n_tl.get("revolving") is False,
      str([n_wc.get("revolving"), n_lc.get("revolving"), n_tl.get("revolving")]))
st, all_nodes = call("GET", f"/limits/api/limits/by-application?applicationRef={ref}")
all_nodes = must(st, all_nodes, "nodes by application")
roots = [x for x in all_nodes if x.get("level") == 0]
leg_sum = WC_AMOUNT + LC_AMOUNT + TL_AMOUNT
check("obligor root caps the SUM of the three legs, not the headline amount",
      len(roots) == 1 and abs((num(roots[0].get("sanctionedAmount")) or 0) - leg_sum) < 1.0,
      f"roots={len(roots)} amount={roots[0].get('sanctionedAmount') if roots else None} "
      f"expected {leg_sum}")
if n_lc.get("classification") is None:
    note("LimitNode.classification (FUND_BASED|NON_FUND_BASED) is never populated when the "
         "limit tree is built — the facility-node child(...) call passes null for it — so a "
         "non-fund-based leg is indistinguishable from a funded one in the limit tree "
         "(limit-service/.../service/LimitService.java, the facility loop in the build method).")


print("\n== 7. Per-facility capital trace reads each facility, not the deal headline ==")
cap = d["cap"]
trace = cap.get("trace") or {}
per_facility = trace.get("perFacility") or []
check("3-facility deal capitalises on the per-facility aggregate path",
      trace.get("method") == "PER_FACILITY_AGGREGATE" and len(per_facility) == 3,
      f"{trace.get('method')} n={len(per_facility)}")
pf_by_ref = {p.get("facilityReference"): p for p in per_facility}
check("each capital trace line stamps ITS facility's own type",
      all(pf_by_ref.get(r, {}).get("facilityType") == d["by_ref"][r]["facilityType"]
          for r in (wc, lc, tl)),
      str({r: pf_by_ref.get(r, {}).get("facilityType") for r in (wc, lc, tl)}))
check("each capital trace line stamps ITS facility's own nominal amount",
      all(abs((pf_by_ref.get(r, {}).get("nominalAmount") or -1) - d["by_ref"][r]["amount"]) < 1.0
          for r in (wc, lc, tl)),
      str({r: pf_by_ref.get(r, {}).get("nominalAmount") for r in (wc, lc, tl)}))
check("aggregate EAD is the sum of the per-facility post-CCF exposures",
      abs(cap.get("ead", 0) - sum(p.get("exposureAfterCcf", 0) for p in per_facility)) < 1.0,
      f"{cap.get('ead')} vs {sum(p.get('exposureAfterCcf', 0) for p in per_facility)}")
lc_ccf = pf_by_ref.get(lc, {}).get("ccf")
tl_ccf = pf_by_ref.get(tl, {}).get("ccf")
if lc_ccf == tl_ccf == 1.0:
    note("CapitalEngine.ccf() switches on REVOLVING_CREDIT / GUARANTEE / TRADE_LINE, none of "
         "which are FACILITY_MASTER / CODE_VALUE facility types, so a LETTER_OF_CREDIT leg takes "
         "the default CCF 1.0 rather than the pack's ccf_trade_contingent (0.2) and a "
         "BANK_GUARANTEE leg takes 1.0 only by coincidence. No fixture had a non-fund-based "
         "facility, so the ccf_trade_contingent / ccf_direct_credit_substitute pack keys are "
         "unreachable in practice (risk-service/.../service/CapitalEngine.java, method ccf).")


print("\n== 8. CP register resolves the template per FACILITY type ==")
st, seeded = call("POST", f"/decision/api/cps/{ref}/seed", actor="credit.ops")
must(st, seeded, "seed CP register")


def cp_codes(facility_ref):
    st, rows = call("GET", f"/decision/api/cps/{ref}?facilityRef={facility_ref}")
    return {r["code"] for r in must(st, rows, f"cp register {facility_ref}")}


codes_wc, codes_tl, codes_lc = cp_codes(wc), cp_codes(tl), cp_codes(lc)
# IN-RBI CP_MASTER: the TERM_LOAN template carries CP-ROC / CP-CERSAI (Companies-Act
# charge filing + SARFAESI registration); the WORKING_CAPITAL template carries
# CP-DP / CP-HYPO (drawing-power working + hypothecation of current assets). Neither
# set appears in the other, so a register keyed off the DEAL headline would give the
# term-loan leg the working-capital conditions.
check("TERM_LOAN facility gets the TERM_LOAN template (CP-ROC + CP-CERSAI)",
      {"CP-ROC", "CP-CERSAI"} <= codes_tl, str(sorted(codes_tl)))
check("WORKING_CAPITAL facility gets the WC template (CP-DP + CP-HYPO)",
      {"CP-DP", "CP-HYPO"} <= codes_wc, str(sorted(codes_wc)))
check("term-loan leg did NOT inherit the deal headline's working-capital conditions",
      not ({"CP-DP", "CP-HYPO"} & codes_tl), str(sorted(codes_tl)))
check("LC leg did NOT inherit the deal headline's working-capital conditions",
      not ({"CP-DP", "CP-HYPO"} & codes_lc), str(sorted(codes_lc)))

# ---------------------------------------------------------------------------
# EXPECTED FAILURE — documents correct behaviour the product does not yet have.
#
# CP_MASTER is keyed "LC" / "BG" / "OVERDRAFT" / "PROJECT_FINANCE" while the facility
# types the platform actually offers (CODE_VALUE FACILITY_TYPE, aligned to
# FACILITY_MASTER) are LETTER_OF_CREDIT / BANK_GUARANTEE / CASH_CREDIT / ... . So
# ConditionPrecedentService.pickPack finds nothing for an LC leg, seeds zero
# conditions, and the pre-disbursement gate then computes mandatoryOpen == 0 ->
# canDrawdown == true. A facility can be drawn with NO conditions precedent, silently.
#
# Every existing fixture uses TERM_LOAN or WORKING_CAPITAL (both of which DO have a
# CP_MASTER row), which is why this was never seen. The assertion below is
# fix-agnostic: it is satisfied either by giving the offered facility types a CP
# template, or by making the gate fail closed on an unseeded register.
# ---------------------------------------------------------------------------
st, gate_lc = call("GET", f"/decision/api/cps/gate/{ref}/{lc}")
gate_lc = must(st, gate_lc, "cp gate LC")
check("[EXPECTED FAIL] LC leg is not cleared for drawdown on an empty CP register",
      not (gate_lc.get("mandatoryTotal") == 0 and gate_lc.get("canDrawdown") is True),
      f"mandatoryTotal={gate_lc.get('mandatoryTotal')} canDrawdown={gate_lc.get('canDrawdown')} "
      f"codes={sorted(codes_lc)} — CP_MASTER has no row keyed LETTER_OF_CREDIT "
      f"(config-service MasterSeeder seeds the LC template under recordKey 'LC'), so "
      f"ConditionPrecedentService.pickPack returns null for the leg (called from "
      f"seedFromMaster), no CPs are seeded, and gate() then computes mandatoryOpen == 0 "
      f"-> canDrawdown = true: decision-service/.../service/ConditionPrecedentService.java, "
      f"methods seedFromMaster / pickPack / gate")
st, gate_tl = call("GET", f"/decision/api/cps/gate/{ref}/{tl}")
gate_tl = must(st, gate_tl, "cp gate TL")
check("control: the TERM_LOAN leg IS gated (mandatory CPs open, cannot draw)",
      gate_tl.get("mandatoryTotal", 0) > 0 and gate_tl.get("canDrawdown") is False,
      f"mandatoryTotal={gate_tl.get('mandatoryTotal')} canDrawdown={gate_tl.get('canDrawdown')}")

st, cpm = call("GET", "/config/api/masters/CP_MASTER")
if st == 200 and isinstance(cpm, list) and OFFERED_TYPES:
    cp_keys = {r.get("recordKey") for r in cpm}
    uncovered = sorted(OFFERED_TYPES - cp_keys)
    orphaned = sorted(cp_keys - OFFERED_TYPES)
    if uncovered:
        note("CP_MASTER has no template for these offered FACILITY_TYPE code values, so a "
             f"facility of that type seeds ZERO conditions precedent: {uncovered}.")
    if orphaned:
        note("CP_MASTER carries templates keyed to facility types no FACILITY_TYPE code value "
             f"can select, so they are unreachable: {orphaned}.")


if NOTES:
    print("\n-- observations (not assertions) --")
    for i, n in enumerate(NOTES, 1):
        print(f"  [{i}] {n}")

print(f"\n== fixture blind-spots + pack-fallback parity e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
