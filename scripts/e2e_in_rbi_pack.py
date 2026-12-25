#!/usr/bin/env python3
"""
U2 lane d: the IN-RBI pack review as content (config/jurisdiction-packs/IN-RBI/pack-review.json) and its
pack-revisions overlay (config/jurisdiction-packs/IN-RBI/pack-revisions/manifest.json), applied only through
scripts/apply_overlay.py.

SELF-CONTAINED: a private stack (config, limit, gateway; limit answers the overlay tool's principal read) on
OS-assigned ports over its own temp HELIX_DATA_DIR, every *_SERVICE_URL pinned (`_ai_safety_harness.Stack`). The
shared stack is never touched: other suites re-sign IN-RBI packs there.

What is asserted:
  static (no stack)
    - the review file's contract; its (seededCode, type) set equals the pack( / unsignedPack( / draftPack( calls of
      RulePackSeeder.seedRbi(), each seededVersion by the per-line rule (draftPack = max + 1, else 1);
    - the closed status / unit vocabulary, the BANK_SUPPLIED path list, the ranges of a proposed value, heldFor on
      exactly the PROVISIONING entries under NpaStagingSchema.FLAT_PROVISIONING_KEYS;
    - the quote rule: every SOURCED_* quoteFigure is inside its quote, and number(quoteFigure) x quoteScale equals the
      proposed value (per cent read / 100 for a RATIO); sources only on rbi.org.in;
    - the pack-revisions manifest exists exactly when a SOURCED_CHANGE without heldFor exists, validates, and holds
      exactly one set-key per such entry (no base, no code, no stages, no signoff / preview-ack);
    - the CONCENTRATION_LIMITS twins equal their EXPOSURE_LIMITS values; no agency row proposes a change.
  live (the private stack, the overlay tool on the PERMISSIVE gateway with --actor)
    L1 every leaf of every LEAVES pack's live v1 is reviewed exactly once, its seeded value equal to the live one; every
       PACK entry resolves; each type's history lists exactly the codes the review names;
    L2 the pack canon (history of the 16 types, IN-RBI and AE-CBUAE) and every consumer read, before anything runs;
    L3 the shipped manifest: --plan writes nothing; the maker drafts each line's next version, inactive, unsigned,
       basedOnVersion 1, differing from v1 only at the sourced paths; --check 3 (DRIFT); a second run drafts nothing;
    L4 a PROBE manifest (one set-key on EXPOSURE_LIMITS) does the same; actors 'system' and an AI_AGENT holder are
       refused with nothing drafted;
    L5 every earlier version byte-identical, the only new versions L3's and L4's drafts, every consumer read and v1
       byte-identical, no signature the seed did not give.

Run:  python3 scripts/e2e_in_rbi_pack.py                   (needs: mvn -DskipTests clean package)
      python3 scripts/e2e_in_rbi_pack.py --static          (the static checks only, no stack)
      python3 scripts/e2e_in_rbi_pack.py --verify-sources  (re-fetch every source from rbi.org.in; needs the network,
                                                            never in the regression)
"""
import copy
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import uuid
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

ROOT = H.ROOT
PACK_DIR = os.path.join(ROOT, "config", "jurisdiction-packs", "IN-RBI")
REVIEW = os.path.join(PACK_DIR, "pack-review.json")
MANIFEST = os.path.join(PACK_DIR, "pack-revisions", "manifest.json")
TOOL = os.path.join(ROOT, "scripts", "apply_overlay.py")
SEEDER = os.path.join(ROOT, "config-service", "src", "main", "java", "com", "helix", "config", "seed",
                      "RulePackSeeder.java")
NPA_SCHEMA = os.path.join(ROOT, "helix-common", "src", "main", "java", "com", "helix", "common", "provisioning",
                          "NpaStagingSchema.java")

R = H.Results()
check = R.check

STATUSES = {"NOT_STATED", "BANK_SUPPLIED", "SOURCED_CONFIRMED", "SOURCED_CHANGE"}
UNITS = {"RATIO", "PERCENT", "DAYS", "MONTHS", "COUNT", "AMOUNT_INR", "TEXT", "CODE", "LIST"}
LEAVES_TYPES = ["EXPOSURE_LIMITS", "CONCENTRATION_LIMITS", "PROVISIONING", "CDD_TIERS", "CAPITAL_SA", "ECRA_MAPPING"]
PACK_LEVEL = {"RATING_PD_MAP": "BANK_SUPPLIED", "SCORECARD": "BANK_SUPPLIED", "LGD_MAP": "BANK_SUPPLIED",
              "GROUP_GRADE": "BANK_SUPPLIED", "DOA_MATRIX": "BANK_SUPPLIED", "PRICING": "BANK_SUPPLIED",
              "WORKFLOW_DEFINITION": "BANK_SUPPLIED", "ASSESSMENT_METHOD": "BANK_SUPPLIED",
              "AUTO_DECISION_POLICY": "BANK_SUPPLIED", "NPA_STAGING": "NOT_STATED"}
RBI_HOSTS = {"rbi.org.in", "www.rbi.org.in"}
SOURCE_KEYS = {"kind", "reference", "date", "title", "paragraph", "url", "retrievedOn", "sha256", "quote",
               "quoteFigure", "quoteScale"}
ENTRY_KEYS = {"id", "path", "unit", "seeded", "status", "proposed", "source", "reason"}
TWINS = {"/single_name_pct_capital": "/dimensions/SINGLE_NAME/limitPct",
         "/connected_group_pct_capital": "/dimensions/GROUP/limitPct"}
NUMBER_WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split(), 1)}
SCALES = {1, 1e5, 1e7, 12}
# D-03: the reasons that state the eligible capital base's definition, and the defining sentence of LEF paragraph 5.3,
# which --verify-sources checks on the same retrieved page (paragraph 5.3 is not among the recorded quotes).
DEFINITION_IDS = {"EL-01", "EL-02", "CL-06", "CL-08"}
DEFINITION_PHRASE = "The eligible capital base for this purpose is the effective amount of Tier 1 capital"
DEFINITION_TAIL = "as per the last audited balance sheet. However, the infusion of capital under Tier I after the published balance sheet date may also be taken into account"
CAPITAL_BASE_IDS = {"EL-05", "CL-01"}
CONDITION = "correct only when capital_base holds the eligible capital base"
# D-04: the NPA_STAGING keys (NpaStagingSchema.shipped) that mirror a FLAT_PROVISIONING_KEYS key.
STAGING_TWINS = {"eclStaging.stage2Dpd": "sicr_dpd_stage2", "eclStaging.stage3Dpd": "sicr_dpd_stage3",
                 "eclStaging.notchDowngradeStage2": "sicr_notch_downgrade_stage2",
                 "irac.substandardDpd": "irac_dpd_substandard", "irac.doubtfulDpd": "irac_dpd_doubtful",
                 "irac.doubtfulBands.d1MaxDpd": "irac_doubtful_d1_max_dpd",
                 "irac.doubtfulBands.d2MaxDpd": "irac_doubtful_d2_max_dpd", "sma.enabled": "sma_enabled",
                 "sma.sma0MaxDpd": "sma_0_max_dpd", "sma.sma1MaxDpd": "sma_1_max_dpd",
                 "sma.sma2MaxDpd": "sma_2_max_dpd", "restructure.holdMonths": "restructure_npa_hold_months",
                 "restructure.classificationFloor": "restructure_classification_floor"}
# D-05: NOT_STATED entries whose document WAS retrieved (the IRAC Master Circular) and is conditional.
RETRIEVED_CONDITIONAL = {"PV-09": "RBI/2025-26/13", "PV-10": "RBI/2025-26/13", "PV-21": "RBI/2025-26/13",
                         "PV-22": "RBI/2025-26/13"}
AGENCY_ROWS = {("EXTERNAL_DATA_DOMAIN", c) for c in ("MCA", "CIBIL", "CRILC", "GSTN", "AA", "LITIGATION", "RATING",
                                                     "NEWS")} | {("CHARGE_AGENCY", "MCA_ROC"),
                                                                 ("EXTERNAL_RATING_AGENCY", "CRISIL"),
                                                                 ("EXTERNAL_RATING_AGENCY", "ICRA")}


# ---------------------------------------------------------------- helpers

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def seeded_set():
    """(code, type) -> version, parsed from RulePackSeeder.seedRbi() (up to the next '// ----' line)."""
    src = open(SEEDER, encoding="utf-8").read()
    start = src.index("private void seedRbi()")
    end = src.index("// ----", start)
    calls = re.findall(r'\b(pack|unsignedPack|draftPack)\(\s*"([^"]+)",\s*"([^"]+)",\s*"IN-RBI"', src[start:end])
    out, per_line = {}, {}
    for kind, code, typ in calls:
        if kind != "draftPack":
            out[(code, typ)] = 1
            per_line[typ] = max(per_line.get(typ, 0), 1)
    for kind, code, typ in calls:
        if kind == "draftPack":
            out[(code, typ)] = per_line.get(typ, 0) + 1
            per_line[typ] = out[(code, typ)]
    return out


def flat_staging_keys():
    src = open(NPA_SCHEMA, encoding="utf-8").read()
    m = re.search(r"FLAT_PROVISIONING_KEYS\s*=\s*List\.of\((.*?)\);", src, re.S)
    return re.findall(r'"([^"]+)"', m.group(1)) if m else []


def _split_args(txt):
    """Top-level comma split (parentheses respected)."""
    out, depth, cur = [], 0, ""
    for ch in txt:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _ordered_keys(args, prefix):
    out = []
    parts = _split_args(args)
    for k, v in zip(parts[0::2], parts[1::2]):
        name = prefix + k.strip('"')
        m = re.fullmatch(r"ordered\((.*)\)", v, re.S)
        out.extend(_ordered_keys(m.group(1), name + ".") if m else [name])
    return out


def shipped_staging_keys():
    """Every leaf key of NpaStagingSchema.shipped(...), dotted (contract excluded)."""
    src = open(NPA_SCHEMA, encoding="utf-8").read()
    start = src.index("public static Map<String, Object> shipped(")
    body = src[start:src.index("return p;", start)]
    out = []
    for top_key, args in re.findall(r'p\.put\("(\w+)",\s*ordered\((.*?)\)\);', body, re.S):
        out.extend(_ordered_keys(args, top_key + "."))
    return out


def want_scale(entry):
    """d-suite-1: the scale the printed unit of quoteFigure calls for (crore 1e7, lakh 1e5, years held in MONTHS 12)."""
    fl = ((entry.get("source") or {}).get("quoteFigure") or "").lower()
    if "crore" in fl:
        return 1e7
    if "lakh" in fl:
        return 1e5
    years, months, days = (re.search(rf"\b{w}s?\b", fl) for w in ("year", "month", "day"))
    if entry.get("unit") == "MONTHS" and years:
        return 12
    if entry.get("unit") == "DAYS" and (years or months):
        return None  # a period printed in years / months held in DAYS has no exact scale: never sourced
    if entry.get("unit") == "MONTHS" and days:
        return None
    return 1


def esc(k):
    return k.replace("~", "~0").replace("/", "~1")


def leaves(o, p=""):
    """A leaf is a scalar or a list of scalars at its JSON pointer; objects are walked."""
    out = {}
    if isinstance(o, dict):
        for k, v in o.items():
            out.update(leaves(v, p + "/" + esc(k)))
    else:
        out[p] = o
    return out


def top(path):
    return path.split("/")[1]


def bank_allowed(typ, path):
    t = top(path)
    if typ == "EXPOSURE_LIMITS":
        return t in ("capital_base", "portfolio_base", "home_country", "breach_escalation")
    if typ == "CONCENTRATION_LIMITS":
        return path not in TWINS.values()
    if typ == "CAPITAL_SA":
        return t == "ccf_by_facility_type"
    if typ == "ECRA_MAPPING":
        return t == "internal_grade_to_bucket"
    if typ == "PROVISIONING":
        return t in ("reported_provision_policy", "ecl_macro_overlay", "sma_enabled", "drawing_power_enabled")
    if typ == "CDD_TIERS":
        return t == "default_tier"
    return False


DIGITS = re.compile(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def number(fig):
    """Digits (Indian or Western grouping) or ONE number word from the closed table one..twenty. Nothing else."""
    runs = DIGITS.findall(fig)
    if runs:
        if len(runs) != 1:
            return None
        return float(runs[0].replace(",", ""))
    words = [w for w in re.findall(r"[A-Za-z]+", fig.lower()) if w in NUMBER_WORDS]
    return float(NUMBER_WORDS[words[0]]) if len(words) == 1 else None


def printed_percent(src):
    fig, quote = src.get("quoteFigure") or "", src.get("quote") or ""
    if re.search(r"per\s?cent|%", fig, re.I):
        return True
    i = quote.find(fig)
    return i > 0 and "(%)" in quote[:i]


def sourced_value(entry):
    s = entry.get("source") or {}
    n = number(s.get("quoteFigure") or "")
    if n is None:
        return None
    v = n * float(s.get("quoteScale") or 0)
    if entry.get("unit") == "RATIO" and printed_percent(s):
        v = v / 100.0
    return v


def same_type(a, b):
    num = (int, float)
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b)
    if isinstance(a, num) and isinstance(b, num):
        return True
    return type(a) is type(b)


def in_range(entry, typ):
    v, u = entry.get("proposed"), entry.get("unit")
    if u in ("RATIO", "PERCENT", "AMOUNT_INR") and (not isinstance(v, (int, float)) or v < 0):
        return False
    if typ in ("EXPOSURE_LIMITS", "CONCENTRATION_LIMITS") and u == "RATIO" and not (0 < v <= 1):
        return False
    if u in ("DAYS", "MONTHS", "COUNT") and not (isinstance(v, (int, float)) and float(v).is_integer() and v > 0):
        return False
    return True


def effective(entry):
    return entry["proposed"] if entry["status"].startswith("SOURCED_") else entry["seeded"]


def changes(review):
    """{type: [entry]} of every SOURCED_CHANGE without heldFor."""
    out = {}
    for p in review.get("packs") or []:
        for e in p.get("entries") or []:
            if e.get("status") == "SOURCED_CHANGE" and "heldFor" not in e:
                out.setdefault(p["type"], []).append(e)
    return out


def tool(*args, manifest=None, gw=None, timeout=600):
    env = {k: v for k, v in os.environ.items() if k not in ("HELIX_TOKEN", "HELIX_GATEWAY")}
    if gw:
        env["HELIX_GATEWAY"] = gw
    cmd = [sys.executable, TOOL] + ([manifest] if manifest else []) + list(args)
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
    out = p.stdout + p.stderr
    print("    $ apply_overlay " + " ".join(os.path.basename(a) if a.startswith("/") else a for a in args)
          + f" -> {p.returncode}")
    for ln in out.strip().splitlines()[-12:]:
        print("      | " + ln)
    return p.returncode, out


# ---------------------------------------------------------------- static

def static_checks(review, manifest, manifest_path=MANIFEST, chk=check):
    """Every offline rule over the review and the manifest (manifest None = the file does not exist)."""
    ok = True

    def c(name, cond, detail=""):
        nonlocal ok
        ok = chk(name, cond, detail) and ok

    c("the review's contract, jurisdiction and loaded flag",
      review.get("contract") == "helix.jurisdiction-pack.pack-review/1" and review.get("jurisdiction") == "IN-RBI"
      and review.get("illustrative") is True and review.get("loaded") is False and review.get("reviewedOn")
      and review.get("note") and isinstance(review.get("packs"), list) and isinstance(review.get("agencies"), list),
      json.dumps({k: review.get(k) for k in ("contract", "jurisdiction", "illustrative", "loaded")}))
    seeded = seeded_set()
    got = {(p.get("seededCode"), p.get("type")): p.get("seededVersion") for p in review.get("packs") or []}
    c(f"the review's packs[] are exactly the {len(seeded)} codes RulePackSeeder.seedRbi() seeds, each at its seeded "
      f"version", got == seeded and len(review["packs"]) == len(seeded),
      f"missing={sorted(set(seeded) - set(got))} extra={sorted(set(got) - set(seeded))} "
      f"versions={[(k, got.get(k), v) for k, v in seeded.items() if got.get(k) != v]}")
    c("the seed set holds 18 codes over 16 types", len(seeded) == 18 and len({t for _, t in seeded}) == 16,
      str(len(seeded)))
    flat = set(flat_staging_keys())
    c("NpaStagingSchema.FLAT_PROVISIONING_KEYS was read (13 keys)", len(flat) == 13, str(sorted(flat)))
    bad, ids = [], set()
    for p in review.get("packs") or []:
        typ = p.get("type")
        if typ in LEAVES_TYPES:
            if p.get("scope") != "LEAVES" or not p.get("entries"):
                bad.append(f"{typ}: scope {p.get('scope')}")
                continue
            paths = [e.get("path") for e in p["entries"]]
            if len(paths) != len(set(paths)):
                bad.append(f"{typ}: a path twice")
            for e in p["entries"]:
                eid = e.get("id")
                if eid in ids:
                    bad.append(f"{eid}: id twice")
                ids.add(eid)
                extra = set(e) - ENTRY_KEYS - {"heldFor"}
                if extra or ENTRY_KEYS - set(e):
                    bad.append(f"{eid}: keys {sorted(set(e))}")
                    continue
                st, u = e["status"], e["unit"]
                if st not in STATUSES:
                    bad.append(f"{eid}: status {st}")
                if u not in UNITS:
                    bad.append(f"{eid}: unit {u}")
                if not e.get("reason"):
                    bad.append(f"{eid}: no reason")
                held = typ == "PROVISIONING" and top(e["path"]) in flat
                if held != ("heldFor" in e) or ("heldFor" in e and e["heldFor"] != "NPA_STAGING"):
                    bad.append(f"{eid}: heldFor {e.get('heldFor')} (staging key {held})")
                if st in ("NOT_STATED", "BANK_SUPPLIED") and (e["proposed"] is not None or e["source"] is not None):
                    bad.append(f"{eid}: {st} with a proposed value or a source")
                if st == "BANK_SUPPLIED" and not bank_allowed(typ, e["path"]):
                    bad.append(f"{eid}: BANK_SUPPLIED outside the list ({e['path']})")
                if st == "SOURCED_CONFIRMED" and e["proposed"] != e["seeded"]:
                    bad.append(f"{eid}: SOURCED_CONFIRMED with proposed != seeded")
                if st == "SOURCED_CHANGE" and (e["proposed"] == e["seeded"] or not same_type(e["proposed"], e["seeded"])):
                    bad.append(f"{eid}: SOURCED_CHANGE not a change of the same JSON type")
                if st.startswith("SOURCED_") and not in_range(e, typ):
                    bad.append(f"{eid}: proposed {e['proposed']} out of range for {u}")
        else:
            want = PACK_LEVEL.get(typ)
            if p.get("scope") != "PACK" or p.get("status") != want or not p.get("reason") or "entries" in p:
                bad.append(f"{p.get('seededCode')}: PACK scope / status {p.get('scope')} {p.get('status')} (want {want})")
    c("every entry obeys the closed status / unit vocabulary, the BANK_SUPPLIED list, the ranges and heldFor",
      not bad, "; ".join(bad[:12]))
    qbad = []
    for p in review.get("packs") or []:
        for e in p.get("entries") or []:
            if not str(e.get("status", "")).startswith("SOURCED_"):
                continue
            s = e.get("source") or {}
            fig, quote = s.get("quoteFigure") or "", s.get("quote") or ""
            host = urllib.parse.urlparse(s.get("url") or "").hostname
            if set(s) != SOURCE_KEYS or s.get("kind") != "RBI_PUBLICATION":
                qbad.append(f"{e['id']}: source keys / kind")
            elif not all(s.get(k) for k in ("reference", "date", "title", "paragraph", "retrievedOn")):
                qbad.append(f"{e['id']}: an empty source field")
            elif not re.fullmatch(r"[0-9a-f]{64}", s.get("sha256") or ""):
                qbad.append(f"{e['id']}: sha256")
            elif not (s.get("url") or "").startswith("https://") or host not in RBI_HOSTS:
                qbad.append(f"{e['id']}: url host {host}")
            elif not fig or fig not in quote or len(quote) > 600:
                qbad.append(f"{e['id']}: the quote does not contain its figure (or exceeds 600 characters)")
            elif s.get("quoteScale") not in SCALES:
                qbad.append(f"{e['id']}: quoteScale {s.get('quoteScale')}")
            elif want_scale(e) is None or float(s.get("quoteScale")) != want_scale(e):
                qbad.append(f"{e['id']}: quoteScale {s.get('quoteScale')} does not match the printed unit of "
                            f"{fig!r} for a {e.get('unit')} value (want {want_scale(e)})")
            else:
                v = sourced_value(e)
                prop = e.get("proposed")
                if v is None or not isinstance(prop, (int, float)) or abs(v - prop) > 1e-9 * max(1.0, abs(prop)):
                    qbad.append(f"{e['id']}: number({fig!r}) x {s.get('quoteScale')} = {v}, proposed {prop}")
    c("the quote rule: every SOURCED_* figure is in its quote, on rbi.org.in, its scale the printed unit's, and "
      "number x scale = proposed",
      not qbad, "; ".join(qbad[:8]))
    by = {p["type"]: {e["path"]: e for e in p.get("entries") or []} for p in review.get("packs") or []}
    tbad = []
    for el, cl in TWINS.items():
        a, b = by.get("EXPOSURE_LIMITS", {}).get(el), by.get("CONCENTRATION_LIMITS", {}).get(cl)
        if not a or not b:
            tbad.append(f"{el} / {cl} missing")
            continue
        if effective(a) != effective(b) or a["status"] != b["status"] or a["source"] != b["source"]:
            tbad.append(f"{el} ({a['status']} {effective(a)}) vs {cl} ({b['status']} {effective(b)})")
    c("the CONCENTRATION_LIMITS twins equal their EXPOSURE_LIMITS values, status and source", not tbad, "; ".join(tbad))
    ent = {e["id"]: e for pk in review.get("packs") or [] for e in pk.get("entries") or []}
    if any(str(ent.get(i, {}).get("status", "")).startswith("SOURCED_") for i in ("EL-01", "CL-06")):
        cb = {i: (ent.get(i) or {}).get("reason") or "" for i in CAPITAL_BASE_IDS}
        c("D-01 the capital_base reasons (EL-05, CL-01) name the eligible capital base as Tier 1, never capital funds "
          "nor Tier 1 plus Tier 2, while the single-name limit is sourced against it",
          all("eligible capital base" in r and "capital funds" not in r.lower() and "(Tier 1 capital" in r
              and r.lower().count("tier 2") == r.lower().count("not tier 1 plus tier 2") for r in cb.values()),
          json.dumps(cb))
        if manifest is not None:
            nr = [st.get("id") for st in manifest.get("steps") or []
                  if st.get("type") in ("EXPOSURE_LIMITS", "CONCENTRATION_LIMITS")
                  and CONDITION not in (st.get("rationale") or "")]
            c("D-01 every large-exposure manifest rationale states the capital_base condition", not nr, str(nr))
        cond = {i: CONDITION in ((ent.get(i) or {}).get("reason") or "") for i in DEFINITION_IDS}
        c("D-01 every sourced large-exposure limit (EL-01, EL-02, CL-06, CL-08) states it is correct only when "
          "capital_base holds the eligible capital base", all(cond.values()), json.dumps(cond))
    dbad = []
    for i, e in ent.items():
        if "tier 1" in (e.get("reason") or "").lower() and str(e.get("status", "")).startswith("SOURCED_"):
            if i not in DEFINITION_IDS or "paragraph 5.3" not in e["reason"] or "not among the recorded quotes" not in e["reason"]:
                dbad.append(i)
    for i in DEFINITION_IDS:
        if "paragraph 5.3" not in ((ent.get(i) or {}).get("reason") or ""):
            dbad.append(f"{i}: no paragraph 5.3")
    c("D-03 a sourced reason that states the eligible capital base's definition labels it paragraph 5.3, not "
      "quoted (and is one --verify-sources checks)", not dbad, str(dbad))
    npa = next((pk for pk in review.get("packs") or [] if pk.get("type") == "NPA_STAGING"), {})
    sk = shipped_staging_keys()
    untwinned = [k for k in sk if k not in STAGING_TWINS]
    c("D-04 NpaStagingSchema.shipped was read: its twins are exactly the FLAT_PROVISIONING_KEYS",
      set(STAGING_TWINS) <= set(sk) and set(STAGING_TWINS.values()) == flat and len(untwinned) == 7,
      f"{len(sk)} keys, untwinned {untwinned}")
    c("D-04 the NPA_STAGING reason names every shipped key with no PROVISIONING twin as not reviewed",
      all(k in (npa.get("reason") or "") for k in untwinned) and "not reviewed" in (npa.get("reason") or ""),
      str([k for k in untwinned if k not in (npa.get("reason") or "")]))
    rbad = [i for i, ref in RETRIEVED_CONDITIONAL.items()
            if ref not in ((ent.get(i) or {}).get("reason") or "")
            or "No RBI source was retrieved" in ((ent.get(i) or {}).get("reason") or "")
            or (ent.get(i) or {}).get("status") != "NOT_STATED"]
    c("D-05 the IRAC cuts whose circular WAS retrieved (PV-09, PV-10, PV-21, PV-22) name it and never say no source "
      "was retrieved", not rbad, str(rbad))
    ag = review.get("agencies") or []
    c("the agencies rows: the eight D3 domains, MCA_ROC, CRISIL and ICRA; none proposes a change",
      {(a.get("kind"), a.get("code")) for a in ag} == AGENCY_ROWS and len(ag) == len(AGENCY_ROWS)
      and all(a.get("change") == "NONE" and a.get("status") in STATUSES and a.get("reason") for a in ag)
      and all(a.get("state") == "NAMED_IN_POLICY_ONLY" and a.get("status") == "NOT_STATED"
              for a in ag if a.get("kind") == "EXTERNAL_RATING_AGENCY"),
      json.dumps([(a.get("code"), a.get("change"), a.get("status")) for a in ag]))
    ch = changes(review)
    c("the pack-revisions manifest exists exactly when a SOURCED_CHANGE without heldFor exists",
      (manifest is not None) == bool(ch), f"manifest={manifest is not None} changes={sorted(ch)}")
    if manifest is not None:
        c("the manifest's top level is exactly contract, name, description, illustrative, steps",
          set(manifest) == {"contract", "name", "description", "illustrative", "steps"}
          and manifest.get("contract") == "helix.overlay/1" and manifest.get("name") == "in-rbi-pack-revisions"
          and manifest.get("illustrative") is True, str(sorted(manifest)))
        steps = manifest.get("steps") or []
        mbad = []
        for st in steps:
            if st.get("kind") != "pack-patch":
                mbad.append(f"{st.get('id')}: kind {st.get('kind')}")
                continue
            if set(st) - {"id", "kind", "jurisdiction", "type", "ops", "rationale"}:
                mbad.append(f"{st.get('id')}: extra fields {sorted(set(st) - {'id', 'kind', 'jurisdiction', 'type', 'ops', 'rationale'})}")
            if st.get("jurisdiction") != "IN-RBI":
                mbad.append(f"{st.get('id')}: jurisdiction")
            want = {(e["path"], json.dumps(e["proposed"])) for e in ch.get(st.get("type"), [])}
            got_ops = [(o.get("op"), o.get("path"), json.dumps(o.get("value"))) for o in st.get("ops") or []]
            if any(o[0] != "set-key" for o in got_ops) or {(p, v) for _, p, v in got_ops} != want \
                    or len(got_ops) != len(want):
                mbad.append(f"{st.get('id')}: ops {got_ops} != {sorted(want)}")
            if any("$file" in json.dumps(o) for o in st.get("ops") or []):
                mbad.append(f"{st.get('id')}: a $file pointer")
            r = st.get("rationale") or ""
            if "pack-review.json" not in r or not all(e["id"] in r for e in ch.get(st.get("type"), [])):
                mbad.append(f"{st.get('id')}: rationale does not name pack-review.json and its entry ids")
        types = [str(st.get("type")) for st in steps]
        if sorted(types) != sorted(ch) or len(types) != len(set(types)):
            mbad.append(f"one step per changed type: {types} vs {sorted(ch)}")
        if "heldFor" in json.dumps(manifest):
            mbad.append("a heldFor key")
        c("the manifest holds exactly one pack-patch per changed type, one set-key per sourced change, inline; no "
          "base, no code, no stages, no signoff / preview-ack, nothing held for NPA_STAGING", not mbad, "; ".join(mbad))
        rc, out = tool("--validate", manifest_path)
        c("apply_overlay --validate exits 0 on the manifest", rc == 0, out[-300:])
    return ok


def _entry(review, eid):
    return next(e for pk in review["packs"] for e in pk.get("entries") or [] if e["id"] == eid)


def mutation_fixtures(review, manifest):
    """Each new static rule, planted wrong on a copy: the targeted case fails, every other case still passes, and the
    unmutated review passes them all. Run in the regression, so the proof is not a one-off."""
    def run(label, rv, mf, mf_path, want):
        fails = []

        def rec(name, cond, detail=""):
            if not cond:
                fails.append(name)
            return bool(cond)
        static_checks(rv, mf, mf_path, chk=rec)
        check(f"mutation fixture: {label} fails exactly the {want!r} case",
              bool(fails) and all(f.startswith(want) for f in fails), str(fails))

    work = tempfile.mkdtemp(prefix="in-rbi-fixture-")
    try:
        fails = []
        static_checks(review, manifest, MANIFEST, chk=lambda n, c, d="": c or fails.append(n) or False)
        check("mutation fixture: the unmutated review passes every static case", not fails, str(fails))
        # (a) PV-16 read in lakh where the circular prints crore, with the matching manifest step.
        rv, mf = copy.deepcopy(review), copy.deepcopy(manifest)
        e = _entry(rv, "PV-16")
        e.update(status="SOURCED_CHANGE", proposed=500000.0)
        e["source"]["quoteScale"] = 1e5
        mf["steps"].append({"id": "provisioning-crilc", "kind": "pack-patch", "jurisdiction": "IN-RBI",
                            "type": "PROVISIONING", "rationale": "pack-review.json PV-16 (fixture)",
                            "ops": [{"op": "set-key", "path": "/crilc_exposure_threshold", "value": 500000.0}]})
        mp = os.path.join(work, "a", "manifest.json")
        os.makedirs(os.path.dirname(mp))
        json.dump(mf, open(mp, "w"))
        run("(a) PV-16 '\u20b95 crore' at scale 1e5, proposed 5e5", rv, mf, mp, "the quote rule")
        # (b) a MONTHS entry quoting 'two years' at scale 1, proposed 2.
        rv = copy.deepcopy(review)
        e, src = _entry(rv, "PV-23"), copy.deepcopy(_entry(rv, "PV-13")["source"])
        src.update(quote="restructured accounts are held for two years", quoteFigure="two years", quoteScale=1)
        e.update(status="SOURCED_CHANGE", proposed=2, source=src)
        run("(b) a MONTHS entry quoting 'two years' at scale 1, proposed 2", rv, manifest, MANIFEST, "the quote rule")
        # (c) scale 12 on a DAYS entry.
        rv = copy.deepcopy(review)
        e = _entry(rv, "PV-13")
        e.update(status="SOURCED_CHANGE", proposed=360)
        e["source"]["quoteScale"] = 12
        run("(c) PV-13 'Up to 30 days' (DAYS) at scale 12, proposed 360", rv, manifest, MANIFEST, "the quote rule")
        # (d) years printed on a DAYS entry (no exact scale).
        rv = copy.deepcopy(review)
        e = _entry(rv, "PV-13")
        e.update(status="SOURCED_CHANGE", proposed=1)
        e["source"].update(quote="an account overdue for one year", quoteFigure="one year", quoteScale=1)
        run("(d) PV-13 (DAYS) quoting 'one year' at scale 1, proposed 1", rv, manifest, MANIFEST, "the quote rule")
        # D-01: the manifest rationale without its condition.
        mf = copy.deepcopy(manifest)
        for st in mf["steps"]:
            st["rationale"] = st["rationale"].replace(CONDITION, "right")
        mp = os.path.join(work, "d01", "manifest.json")
        os.makedirs(os.path.dirname(mp))
        json.dump(mf, open(mp, "w"))
        run("D-01 the manifest rationales without the condition", review, mf, mp, "D-01 every large-exposure manifest")
        # D-01: EL-05 as Tier 1 plus Tier 2.
        rv = copy.deepcopy(review)
        _entry(rv, "EL-05")["reason"] = "the bank's eligible capital base (Tier 1 capital plus Tier 2), a figure about the bank"
        run("D-01 EL-05 reading Tier 1 plus Tier 2", rv, manifest, MANIFEST, "D-01 the capital_base reasons")
        # D-01: the old EL-05 reason.
        rv = copy.deepcopy(review)
        _entry(rv, "EL-05")["reason"] = ("a figure about the bank itself (its capital funds / its total credit exposure "
                                         "as at its last reporting date), which no circular states")
        run("D-01 the old EL-05 reason (capital funds)", rv, manifest, MANIFEST, "D-01 the capital_base reasons")
        # D-01: a sourced limit without the condition.
        rv = copy.deepcopy(review)
        _entry(rv, "EL-02")["reason"] = _entry(rv, "EL-02")["reason"].replace(CONDITION, "right")
        run("D-01 EL-02 without its condition", rv, manifest, MANIFEST, "D-01 every sourced large-exposure limit")
        # D-03: the old gloss, stated as fact under a sourced status.
        rv = copy.deepcopy(review)
        _entry(rv, "EL-01")["reason"] = ("The circular states 20 percent. The circular's base is the eligible capital "
                                         "base (Tier 1 capital as per the last audited balance sheet). " + CONDITION)
        run("D-03 the old EL-01 gloss (Tier 1, unlabelled)", rv, manifest, MANIFEST, "D-03")
        # D-04: the old NPA_STAGING reason.
        rv = copy.deepcopy(review)
        next(pk for pk in rv["packs"] if pk["type"] == "NPA_STAGING")["reason"] = (
            "Its cuts mirror the PROVISIONING keys in NpaStagingSchema.FLAT_PROVISIONING_KEYS and are reviewed there.")
        run("D-04 the old NPA_STAGING reason", rv, manifest, MANIFEST, "D-04 the NPA_STAGING reason")
        # D-05: the old PV-10 reason.
        rv = copy.deepcopy(review)
        _entry(rv, "PV-10")["reason"] = ("No RBI source was retrieved for this value in this review; it stays as "
                                         "seeded until one is.")
        run("D-05 the old PV-10 reason", rv, manifest, MANIFEST, "D-05")
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- live

class Live:
    def __init__(self, gw):
        self.gw = gw

    def get(self, path):
        st, b = H.call(self.gw, "GET", path, actor="config.admin")
        if st != 200:
            raise RuntimeError(f"GET {path}: {st} {str(b)[:200]}")
        return b

    def history(self, jur, typ):
        return self.get(f"/config/api/rulepacks/history?jurisdiction={jur}&type={typ}")

    def lookup(self, code, v):
        return H.call(self.gw, "GET", f"/config/api/rulepacks/lookup?code={H.q(code)}&version={v}",
                      actor="config.admin")

    def active(self, jur, typ):
        st, b = H.call(self.gw, "GET", f"/config/api/rulepacks?jurisdiction={jur}&type={typ}", actor="config.admin")
        if st != 200 and isinstance(b, dict):
            b = {k: b.get(k) for k in ("status", "error", "message")}  # an error body's timestamp is not the read
        return H.canon({"status": st, "body": b})


def keep(v):
    return {k: v.get(k) for k in ("id", "code", "version", "active", "payload", "policySignedOffBy",
                                  "modelRiskSignedOffBy")}


def canon(live, types):
    out = {}
    for jur in ("IN-RBI", "AE-CBUAE"):
        for t in types:
            for v in live.history(jur, t):
                out[v["id"]] = H.canon(keep(v)) + "|" + jur + "|" + t
    return out


def consumer_reads(live, types):
    return {f"{j}/{t}": live.active(j, t) for j in ("IN-RBI", "AE-CBUAE") for t in types}


def agency_records(live):
    """d-suite-6: the agencies[] rows' facts, read from the live masters (not only the JSON)."""
    print("\n-- L1: the agencies rows against the live masters --")
    for code in ("CRISIL", "ICRA"):
        st, b = H.call(live.gw, "GET", f"/config/api/masters/EXTERNAL_RATING_AGENCY/{code}", actor="config.admin")
        hs, hist = H.call(live.gw, "GET", f"/config/api/masters/EXTERNAL_RATING_AGENCY/{code}/history",
                          actor="config.admin")
        check(f"L1 EXTERNAL_RATING_AGENCY/{code}: no record (404, an empty history) — NAMED_IN_POLICY_ONLY",
              st == 404 and hs == 200 and hist == [], f"{st} {hs} {str(hist)[:200]}")
    st, b = H.call(live.gw, "GET", "/config/api/masters/CHARGE_AGENCY/MCA_ROC?jurisdiction=IN-RBI", actor="config.admin")
    check("L1 CHARGE_AGENCY/MCA_ROC is ACTIVE for IN-RBI, as shipped",
          st == 200 and (b or {}).get("status") == "ACTIVE" and (b or {}).get("jurisdiction") == "IN-RBI",
          f"{st} {str(b)[:200]}")
    for code in sorted(c for k, c in AGENCY_ROWS if k == "EXTERNAL_DATA_DOMAIN"):
        st, b = H.call(live.gw, "GET", f"/config/api/masters/EXTERNAL_DATA_PROVIDER/STUB_{code}", actor="config.admin")
        pl = (b or {}).get("payload") or {}
        check(f"L1 EXTERNAL_DATA_PROVIDER/STUB_{code}: unapproved and unconnected, as the row states",
              st == 200 and pl.get("approved") is False and pl.get("baseUrl") == "",
              f"{st} approved={pl.get('approved')} baseUrl={pl.get('baseUrl')!r}")


def completeness(live, review, chk=check):
    ok = True
    for p in review["packs"]:
        if p["type"] in LEAVES_TYPES:
            st, v1 = live.lookup(p["seededCode"], 1)
            lv = leaves((v1 or {}).get("payload") or {}) if st == 200 else {}
            paths = [e["path"] for e in p["entries"]]
            missing = sorted(set(lv) - set(paths))
            extra = sorted(set(paths) - set(lv))
            diff = [e["id"] for e in p["entries"] if e["path"] in lv and H.canon(lv[e["path"]]) != H.canon(e["seeded"])]
            ok = chk(f"L1 {p['type']}: every leaf of the live v1 reviewed exactly once, each seeded value the live one"
                     f" ({len(lv)} leaves)", st == 200 and not missing and not extra and not diff
                     and len(paths) == len(set(paths)),
                     f"{st} missing={missing[:5]} extra={extra[:5]} differ={diff[:5]}") and ok
        else:
            st, b = live.lookup(p["seededCode"], p["seededVersion"])
            ok = chk(f"L1 {p['seededCode']} v{p['seededVersion']} resolves ({p['type']}, IN-RBI)",
                     st == 200 and b.get("type") == p["type"] and b.get("jurisdiction") == "IN-RBI",
                     f"{st} {str(b)[:160]}") and ok
    by_type = {}
    for p in review["packs"]:
        by_type.setdefault(p["type"], set()).add(p["seededCode"])
    for t, codes in sorted(by_type.items()):
        got = {v["code"] for v in live.history("IN-RBI", t)}
        ok = chk(f"L1 the {t} line lists exactly the reviewed codes", got == codes, f"{sorted(got)} vs {sorted(codes)}") \
            and ok
    return ok


def verify_draft(live, typ, before_line, d, base, expect_paths, label, flat):
    """d = the new version; base = the version it patched; expect_paths = {path: value}."""
    bl, dl = leaves(base["payload"]), leaves(d["payload"])
    moved = sorted(p for p in set(bl) | set(dl) if H.canon(bl.get(p)) != H.canon(dl.get(p)))
    check(f"{label}: the draft is the line's next version, with the base's code",
          d["version"] == max(v["version"] for v in before_line) + 1 and d["code"] == base["code"],
          f"v{d['version']} {d['code']} (base {base['code']})")
    check(f"{label}: inactive, both signatures null, basedOnVersion 1, createdBy config.admin",
          d["active"] is False and d.get("policySignedOffBy") is None and d.get("modelRiskSignedOffBy") is None
          and d.get("basedOnVersion") == 1 and d.get("createdBy") == "config.admin",
          json.dumps({k: d.get(k) for k in ("active", "policySignedOffBy", "modelRiskSignedOffBy", "basedOnVersion",
                                            "createdBy")}))
    check(f"{label}: the payload differs from its base only at {sorted(expect_paths)}, to the stated value",
          moved == sorted(expect_paths) and all(H.canon(dl.get(p)) == H.canon(v) for p, v in expect_paths.items()),
          f"moved={moved}")
    if typ == "PROVISIONING":
        check(f"{label}: no staging key moved", not [p for p in moved if top(p) in flat], str(moved))


def run_live(stack, review, manifest):
    gw = stack.url("gateway")
    live = Live(gw)
    work = tempfile.mkdtemp(prefix="in-rbi-pack-")
    types = sorted({t for _, t in seeded_set()})
    flat = set(flat_staging_keys())
    try:
        print("\n-- L1: completeness against the live seeded packs --")
        completeness(live, review)

        agency_records(live)

        print("\n-- L2: the pack canon and every consumer read, before anything runs --")
        canon0 = canon(live, types)
        reads0 = consumer_reads(live, types)
        bad_reads = [k for k, v in reads0.items() if k.startswith("IN-RBI/") and k != "IN-RBI/NPA_STAGING"
                     and json.loads(v)["status"] != 200]
        check("L2 every IN-RBI consumer read answers 200 (NPA_STAGING, unsigned, is the one 404)",
              not bad_reads and json.loads(reads0["IN-RBI/NPA_STAGING"])["status"] == 404, str(bad_reads))
        v1s = {p["seededCode"]: H.canon(live.lookup(p["seededCode"], p["seededVersion"])) for p in review["packs"]}
        per = {(j, t): sum(1 for v in canon0.values() if v.endswith(f"|{j}|{t}")) for j in ("IN-RBI", "AE-CBUAE")
               for t in types}
        check("L2 the canon covers both jurisdictions' 16 types (every line holds a version)",
              len(types) == 16 and all(per.values())
              and sum(n for (j, _), n in per.items() if j == "IN-RBI") == len(review["packs"]),
              f"{len(types)} types, {len(canon0)} versions, empty lines {[k for k, n in per.items() if not n]}")
        drafts = {}

        ch = changes(review)
        if manifest is not None:
            print("\n-- L3: the shipped pack-revisions manifest --")
            rec = os.path.join(work, "shipped-receipt.json")
            lines0 = {t: live.history("IN-RBI", t) for t in ch}
            rc, out = tool("--plan", "--receipt", rec, manifest=MANIFEST, gw=gw)
            check("L3 --plan exits 0 and leaves every line unchanged", rc == 0 and canon(live, types) == canon0,
                  out[-300:])
            rc, out = tool("--role", "maker", "--actor", "config.admin", "--receipt", rec, manifest=MANIFEST, gw=gw)
            check("L3 the maker run exits 0", rc == 0, out[-400:])
            for t, entries in ch.items():
                line = live.history("IN-RBI", t)
                new = [v for v in line if v["id"] not in {x["id"] for x in lines0[t]}]
                base = max(lines0[t], key=lambda v: v["version"])
                check(f"L3 {t}: exactly one version drafted", len(new) == 1, str([v["version"] for v in new]))
                if len(new) == 1:
                    verify_draft(live, t, lines0[t], new[0], base, {e["path"]: e["proposed"] for e in entries},
                                 f"L3 {t}", flat)
                    drafts[new[0]["id"]] = new[0]
            if {"EXPOSURE_LIMITS", "CONCENTRATION_LIMITS"} & set(ch):
                el = [d for d in drafts.values() if d["type"] == "EXPOSURE_LIMITS"]
                cl = [d for d in drafts.values() if d["type"] == "CONCENTRATION_LIMITS"]
                el_p = (el[0] if el else live.lookup("rbi_large_exposure_framework", 1)[1])["payload"]
                cl_p = (cl[0] if cl else live.lookup("rbi_concentration_limits", 1)[1])["payload"]
                check("L3 the drafted twins stay equal (single name and group, EXPOSURE_LIMITS vs CONCENTRATION_LIMITS)",
                      el_p["single_name_pct_capital"] == cl_p["dimensions"]["SINGLE_NAME"]["limitPct"]
                      and el_p["connected_group_pct_capital"] == cl_p["dimensions"]["GROUP"]["limitPct"],
                      json.dumps([el_p.get("single_name_pct_capital"), cl_p["dimensions"]["SINGLE_NAME"]]))
            rc, out = tool("--check", manifest=MANIFEST, gw=gw)
            check("L3 --check exits 3 naming every step DRIFT (an unsigned, inactive draft is not in force)",
                  rc == 3 and all(f"{s['id']} [pack-patch]: DRIFT" in out for s in manifest["steps"]), out[-300:])
            n = len(canon(live, types))
            rc, out = tool("--role", "maker", "--actor", "config.admin", "--receipt", rec, manifest=MANIFEST, gw=gw)
            check("L3 a second maker run drafts nothing", rc == 0 and len(canon(live, types)) == n, out[-300:])
        else:
            check("L3 no shipped manifest: nothing is sourced as a change (skipped)", not ch, str(sorted(ch)))

        print("\n-- L4: the PROBE manifest --")
        line0 = live.history("IN-RBI", "EXPOSURE_LIMITS")
        base = max(line0, key=lambda v: v["version"])
        val = round(base["payload"]["single_name_pct_capital"] - 0.01, 10)
        probe = {"contract": "helix.overlay/1", "name": "in-rbi-probe", "description": "e2e_in_rbi_pack probe",
                 "illustrative": True,
                 "steps": [{"id": "probe-el", "kind": "pack-patch", "jurisdiction": "IN-RBI", "type": "EXPOSURE_LIMITS",
                            "ops": [{"op": "set-key", "path": "/single_name_pct_capital", "value": val}],
                            "rationale": "PROBE"}]}
        pm = os.path.join(work, "probe", "manifest.json")
        os.makedirs(os.path.dirname(pm))
        json.dump(probe, open(pm, "w"))
        prec = os.path.join(work, "probe-receipt.json")
        rc, out = tool("--plan", "--receipt", prec, manifest=pm, gw=gw)
        check("L4 --plan leaves the EXPOSURE_LIMITS line unchanged",
              rc == 0 and H.canon(live.history("IN-RBI", "EXPOSURE_LIMITS")) == H.canon(line0), out[-200:])
        H.call(stack.url("config"), "POST", "/api/masters/ACTOR_ROLE",
               {"recordKey": "ai.overlay.agent", "payload": {"displayName": "Overlay agent (regression)",
                                                             "roles": ["AI_AGENT", "CREDIT_HEAD"]}}, actor="config.admin")
        pend = [r for r in H.call(stack.url("config"), "GET", "/api/masters/queue/pending", actor="config.admin")[1] or []
                if r.get("recordKey") == "ai.overlay.agent"]
        for r in pend:
            H.call(stack.url("config"), "POST", f"/api/masters/records/{r['id']}/approve", actor="config.checker")
        st_ar, ar = H.call(stack.url("config"), "GET", "/api/masters/ACTOR_ROLE/ai.overlay.agent", actor="config.admin")
        check("L4 the AI_AGENT holder is an ACTIVE ACTOR_ROLE record (so its refusal is the autonomy rule)",
              st_ar == 200 and (ar or {}).get("status") == "ACTIVE"
              and "AI_AGENT" in ((ar or {}).get("payload") or {}).get("roles", []), f"{st_ar} {str(ar)[:200]}")
        for who, kind in (("system", "SERVICE"), ("ai.overlay.agent", "AI_AGENT")):
            rc, out = tool("--role", "maker", "--actor", who, "--receipt", prec, manifest=pm, gw=gw)
            check(f"L4 the actor '{who}' is refused by the {kind} rule (the tool's or the server's) before any write, "
                  "nothing drafted",
                  rc != 0 and (f"is a {kind} principal" in out or (kind == "AI_AGENT" and "holds the AI_AGENT role" in out))
                  and H.canon(live.history("IN-RBI", "EXPOSURE_LIMITS")) == H.canon(line0), out[-200:])
        rc, out = tool("--role", "maker", "--actor", "config.admin", "--receipt", prec, manifest=pm, gw=gw)
        check("L4 the maker run exits 0", rc == 0, out[-300:])
        rp = (load(prec).get("steps") or {}).get("probe-el") or {}
        head_v = max((v["version"] for v in line0 if v.get("active")), default=0)
        check("L4 the tool patched the line's LATEST version (the receipt's base is it, not the head)"
              + (" — L3's draft, above the head" if base["version"] != head_v else ""),
              (rp.get("base") or {}).get("id") == base["id"] and (rp.get("base") or {}).get("version") == base["version"]
              and rp.get("latest") == base["version"] and rp.get("head") == head_v,
              json.dumps({k: rp.get(k) for k in ("base", "latest", "head")}) + f" want v{base['version']} head v{head_v}")
        line1 = live.history("IN-RBI", "EXPOSURE_LIMITS")
        new = [v for v in line1 if v["id"] not in {x["id"] for x in line0}]
        check("L4 exactly one version drafted", len(new) == 1, str([v["version"] for v in new]))
        if len(new) == 1:
            verify_draft(live, "EXPOSURE_LIMITS", line0, new[0], base, {"/single_name_pct_capital": val}, "L4 probe", flat)
            drafts[new[0]["id"]] = new[0]
        rc, out = tool("--check", manifest=pm, gw=gw)
        check("L4 --check exits 3 naming the step DRIFT", rc == 3 and "probe-el [pack-patch]: DRIFT" in out, out[-200:])
        rc, out = tool("--role", "maker", "--actor", "config.admin", "--receipt", prec, manifest=pm, gw=gw)
        check("L4 a second maker run drafts nothing",
              rc == 0 and len(live.history("IN-RBI", "EXPOSURE_LIMITS")) == len(line1), out[-200:])

        print("\n-- L5: nothing moved --")
        canon1 = canon(live, types)
        check("L5 every version in the canon before is byte-identical after",
              all(canon1.get(k) == v for k, v in canon0.items()),
              str([k for k, v in canon0.items() if canon1.get(k) != v][:5]))
        check("L5 the only new versions are L3's and L4's drafts, each inactive and unsigned",
              set(canon1) - set(canon0) == set(drafts)
              and all(not d["active"] and d.get("policySignedOffBy") is None and d.get("modelRiskSignedOffBy") is None
                      for d in drafts.values()),
              f"{sorted(set(canon1) - set(canon0))} vs {sorted(drafts)}")
        check("L5 every consumer read (the pack in force, 16 types x IN-RBI / AE-CBUAE) is byte-identical",
              consumer_reads(live, types) == reads0, "")
        check("L5 every seeded version is byte-identical by lookup",
              all(H.canon(live.lookup(p["seededCode"], p["seededVersion"])) == v1s[p["seededCode"]]
                  for p in review["packs"]), "")
        sig = [(v["code"], v["version"], v.get("policySignedOffBy"), v.get("modelRiskSignedOffBy"))
               for t in types for v in live.history("IN-RBI", t)
               if v.get("policySignedOffBy") not in (None, "seed.policy.officer")
               or v.get("modelRiskSignedOffBy") not in (None, "seed.model.risk")]
        check("L5 no IN-RBI version carries a signature the seed did not give it", not sig, str(sig))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- --verify-sources

class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def page_text(raw):
    p = _Text()
    p.feed(raw.decode("utf-8", "replace"))
    p.close()
    return re.sub(r"\s+", " ", html.unescape(" ".join(p.out))).strip()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """D-11: a source fetch never follows a redirect (it could leave rbi.org.in)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirect refused: {newurl}", headers, fp)


def fetch(url, hosts=RBI_HOSTS):
    """(raw bytes, None) from url, or (None, reason): only from an allowed host, redirects refused, and the final URL's
    host checked again before a byte is read."""
    if urllib.parse.urlparse(url).hostname not in hosts:
        return None, f"host of {url} is not allowed"
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with opener.open(req, timeout=60) as r:
            final = r.geturl()
            if urllib.parse.urlparse(final).hostname not in hosts:
                return None, f"the answer came from {final}"
            return r.read(), None
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.msg}"
    except (urllib.error.URLError, OSError) as e:
        return None, f"{type(e).__name__}: {e}"


def fetch_selftest():
    """A local server: a 200 is read; a 302 to another host is refused and nothing of the target is read."""
    hits = []

    class Hd(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            hits.append(self.path)
            if self.path == "/away":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.2:9/elsewhere")
                self.end_headers()
            elif self.path == "/same":
                self.send_response(302)
                self.send_header("Location", "/ok")
                self.end_headers()
            else:
                body = b"<p>the page</p>"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Hd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        raw, why = fetch(base + "/ok", hosts={"127.0.0.1"})
        check("fetch: a 200 from an allowed host is read", raw == b"<p>the page</p>" and why is None, str(why))
        raw, why = fetch(base + "/away", hosts={"127.0.0.1"})
        check("fetch: a 302 to another host is refused, nothing read", raw is None and "redirect refused" in (why or ""),
              str(why))
        raw, why = fetch(base + "/same", hosts={"127.0.0.1"})
        check("fetch: a 302 even on the same host is refused (redirects are never followed)",
              raw is None and "redirect refused" in (why or "") and "/ok" not in hits[-1:], f"{why} {hits}")
        raw, why = fetch("http://example.invalid/x", hosts={"127.0.0.1"})
        check("fetch: a URL off the allowed hosts is never requested", raw is None and "not allowed" in (why or ""),
              str(why))
    finally:
        srv.shutdown()
        srv.server_close()


def verify_sources(review):
    """Re-fetch every source (rbi.org.in only, redirects refused) and check its quote is still on the page; for the
    reasons that state the eligible capital base's definition, check LEF paragraph 5.3's sentence too. Needs the
    network."""
    cache = {}
    for p in review["packs"]:
        for e in p.get("entries") or []:
            s = e.get("source")
            if not s:
                continue
            url = s["url"]
            if url not in cache:
                raw, why = fetch(url)
                cache[url] = (page_text(raw), hashlib.sha256(raw).hexdigest()) if raw is not None else (None, why)
            txt, sha = cache[url]
            if not check(f"{e['id']}: fetched from rbi.org.in, no redirect", txt is not None, str(sha)):
                continue
            check(f"{e['id']}: the quote is on {url} today", s["quote"] in txt, s["quote"][:80])
            if e["id"] in DEFINITION_IDS:
                check(f"{e['id']}: the definition its reason cites (paragraph 5.3, both halves) is on the same page",
                      DEFINITION_PHRASE in txt and DEFINITION_TAIL in txt, DEFINITION_PHRASE)
            if sha != s["sha256"]:
                print(f"  NOTE  {e['id']}: the page's bytes changed since {s['retrievedOn']} (its navigation lists are "
                      f"dated); the quote is what is checked")


# ---------------------------------------------------------------- main

def main():
    args = sys.argv[1:]
    print("== e2e_in_rbi_pack: the IN-RBI pack review and its pack-revisions overlay ==")
    review = load(REVIEW)
    manifest = load(MANIFEST) if os.path.exists(MANIFEST) else None
    if "--verify-sources" in args:
        verify_sources(review)
    else:
        print("\n-- static: the review file and the manifest --")
        static_checks(review, manifest)
        print("\n-- static: the mutation fixtures (each new rule planted wrong) --")
        mutation_fixtures(review, manifest)
        print("\n-- static: the source fetch refuses a redirect (a local server) --")
        fetch_selftest()
        if "--static" not in args:
            stack = H.Stack(["limit", "gateway"], {}, "in-rbi-pack-" + uuid.uuid4().hex[:4])
            try:
                stack.start()
                run_live(stack, review, manifest)
            except Exception as e:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
            finally:
                stack.stop()
    print(f"\n== e2e_in_rbi_pack: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
