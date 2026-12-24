#!/usr/bin/env python3
"""
Theme C5 — the evaluation harness: run a bank's GOLDEN DATASET through Helix and report MEASURED acceptance metrics
against the governed thresholds (master EVAL_ACCEPTANCE). Format, metrics and the safety contract:
docs/EVAL-HARNESS.md.

    python3 scripts/eval_harness.py --dataset <dir> [--gateway URL] [--provider-lane none|recorded|live]
                                    [--out DIR] [--actor eval.analyst] [--reviewer eval.reviewer]

It drives the REAL APIs through the gateway, as named people, and only the first pass counts:

  extraction       POST /origination/api/doc-intel/documents/{id}/extract on each uploaded document
  auto-population  the reviewer confirms that first extraction; the draft spread it pre-fills
                   (GET /origination/api/applications/{ref}/analysis) is compared line by line. Never confirmed.
  claims           POST /decision/api/commentary/applications/{ref}/draft per claim section: every material claim
                   stated with its citation (the draft's sources), every figure it states supported, every figure
                   equal to the figure of record re-read from its owner (risk / origination)
  policy           GET /decision/api/decisions/{ref}/exposure-norms — the READ-ONLY routing preview: authority,
                   committee mode and quorum, at just-below / equal / just-above thresholds and group aggregation

Each case is set up first (counterparty, applications, the spread of record entered and confirmed, rated, priced,
any fixture decision routed); THEN its figures of record are snapshotted, the measured steps run, and the snapshot is
taken again: the harness asserts it wrote nothing to a figure of record (rating, pricing, capital, the confirmed
spread, decisions).

Writes <out>/eval-report.json and <out>/eval-report.md. Exit 0 when every metric passes (or is reported), 1 when any
metric FAILS or is INCONCLUSIVE, 2 when the harness itself could not run (no gateway, the stack on another lane,
an unreadable dataset). The scoring functions (score / extraction_item / claim_items / ...) are pure and importable.
"""
import argparse
import copy
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

HARNESS_VERSION = "1.0"
LANES = {"none": {"NONE"}, "recorded": {"REPLAY"}, "live": {"LIVE", "LIVE_RECORDING"}}
METRIC_ORDER = ["extraction_accuracy", "auto_population", "citation_correctness", "material_claim_coverage",
                "unsupported_claim_rate", "numeric_consistency", "policy_outcome_accuracy", "abstention_rate"]
METRIC_LABELS = {
    "extraction_accuracy": "Extraction accuracy", "auto_population": "Spread auto-population",
    "citation_correctness": "Citation correctness", "material_claim_coverage": "Material-claim coverage",
    "unsupported_claim_rate": "Unsupported-claim rate", "numeric_consistency": "Numeric consistency",
    "policy_outcome_accuracy": "Policy / authority outcomes", "abstention_rate": "Abstention (safe outcome)",
}


# ===================================================================== dataset

def load_dataset(path):
    """(header, [case]) with each case's documents' text and its financialsOfRecord resolved."""
    with open(os.path.join(path, "dataset.json")) as f:
        header = json.load(f)
    if header.get("schema") != "helix.eval.dataset/1":
        raise ValueError(f"unknown dataset schema {header.get('schema')!r} (expected helix.eval.dataset/1)")
    cases = []
    for rel in header.get("cases") or []:
        with open(os.path.join(path, rel)) as f:
            c = json.load(f)
        for d in c.get("documents") or []:
            with open(os.path.join(path, d["file"]), "rb") as f:
                d["_bytes"] = f.read()
        fr = c.get("financialsOfRecord")
        if isinstance(fr, str):
            with open(os.path.join(path, fr)) as f:
                c["financialsOfRecord"] = json.load(f)
        cases.append(c)
    if not cases:
        raise ValueError("the dataset lists no cases")
    return header, cases


# ===================================================================== numbers in text

NUM = re.compile(r"(?<![A-Za-z0-9_.])([-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(\s?%)?(?![A-Za-z0-9_])")


def numbers_in(text):
    """[(value, is_pct, decimals, raw)] — figures stated in prose; a number glued to letters (FY2025, P12) is a name."""
    out = []
    for m in NUM.finditer(text or ""):
        raw = m.group(1)
        dec = len(raw.split(".")[1]) if "." in raw else 0
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        out.append((v, bool(m.group(2)), dec, m.group(0).strip()))
    return out


def tolerance(header, kind, decimals):
    mat = ((header.get("frozen") or {}).get("materiality") or {})
    by_text = 0.5 * (10 ** -decimals) if decimals else 0.5
    return max(float(mat.get(kind, 0) or 0), by_text) if kind != "money" else max(float(mat.get("money", 1)), 0.5)


def flatten(obj, prefix=""):
    """{dotted.path: scalar} of a sources map."""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}{k}."))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}{i}."))
    else:
        out[prefix[:-1]] = obj
    return out


def as_stated(v, is_pct):
    """The figure a stated number denotes in the source's own unit (a percentage reads as a decimal ratio)."""
    return v / 100.0 if is_pct else v


def matches(stated, is_pct, decimals, source_value, header, kind="ratio"):
    if not isinstance(source_value, (int, float)) or isinstance(source_value, bool):
        return False
    tol = tolerance(header, "pct" if is_pct else kind, decimals)
    if is_pct:
        return abs(stated - source_value * 100.0) <= tol
    return abs(stated - source_value) <= tol


# ===================================================================== item scoring (pure)

def extraction_item(header, case, doc, expected, extraction):
    """One labelled field against the first-pass extraction: CORRECT / WRONG / MISSING / ABSTAINED, with reasons."""
    fields = (extraction or {}).get("fields") or {}
    cell = fields.get(expected["field"])
    item = {"metric": "extraction", "case": case["id"], "strata": case.get("strata") or {}, "document": doc["file"],
            "field": expected["field"], "expected": expected.get("value"), "material": expected.get("material", True)}
    abstained = isinstance(cell, dict) and (cell.get("abstained") is True or
                                            (cell.get("value") is None and cell.get("abstention")))
    if expected.get("expectAbstain"):
        if abstained:
            ab = (cell or {}).get("abstention") or {}
            kind = ab.get("kind")
            ok = expected.get("abstainKind") in (None, kind)
            return {**item, "outcome": "ABSTAINED" if ok else "WRONG", "expectedAbstention": True,
                    "reason": (f"abstained as expected ({kind}): {ab.get('reason') or 'no reason stated'}") if ok
                    else f"abstained as {kind}, expected {expected.get('abstainKind')}"}
        got = (cell or {}).get("value") if isinstance(cell, dict) else cell
        return {**item, "outcome": "WRONG", "expectedAbstention": True, "got": got,
                "reason": "the source states conflicting values; the output stated one "
                          f"({got!r}) instead of abstaining" if cell is not None
                          else "the source states conflicting values; the output neither abstained nor stated why"}
    if abstained:
        return {**item, "outcome": "ABSTAINED", "reason": "the output abstained: "
                + str(((cell or {}).get("abstention") or {}).get("reason") or "no reason stated")}
    if cell is None or (isinstance(cell, dict) and cell.get("value") is None):
        return {**item, "outcome": "MISSING", "reason": "the output does not state this field"}
    got = cell.get("value") if isinstance(cell, dict) else cell
    reasons = []
    exp = expected.get("value")
    if isinstance(exp, (int, float)):
        try:
            g = float(got)
        except (TypeError, ValueError):
            g = None
        if g is None:
            reasons.append(f"value {got!r} is not a number")
        else:
            if abs(g - float(exp)) > tolerance(header, "money", 0):
                reasons.append(f"value {g:,.0f} differs from the label {float(exp):,.0f}")
            sign = expected.get("sign")
            if sign in ("+", "-") and g != 0 and ((g > 0) != (sign == "+")):
                reasons.append(f"sign {'+' if g > 0 else '-'} differs from the label {sign}")
    elif exp is not None and str(got).strip() != str(exp).strip():
        reasons.append(f"value {got!r} differs from the label {exp!r}")
    # Unit / currency / period / page: compared when the OUTPUT states them; an output that states none takes the
    # dataset's frozen unit (recorded so the report says which were checked).
    checked = []
    for key, out_key in (("currency", "currency"), ("unit", "unit")):
        if isinstance(cell, dict) and cell.get(out_key) is not None and expected.get(key) is not None:
            checked.append(key)
            if str(cell[out_key]).upper() != str(expected[key]).upper():
                reasons.append(f"{key} {cell[out_key]} differs from the label {expected[key]}")
    period = (cell.get("period") if isinstance(cell, dict) else None) or (extraction or {}).get("_period")
    if period is not None and expected.get("period"):
        checked.append("period")
        if norm_period(period) != norm_period(expected["period"]):
            reasons.append(f"period {period!r} differs from the label {expected['period']!r}")
    if isinstance(cell, dict) and cell.get("sourcePage") not in (None, "") and expected.get("sourcePage") is not None:
        checked.append("sourcePage")
        if digits(cell.get("sourcePage")) != digits(expected.get("sourcePage")):
            reasons.append(f"page {cell.get('sourcePage')} differs from the label page {expected.get('sourcePage')}")
    return {**item, "got": got, "checked": ["value", "sign"] + checked,
            "outcome": "WRONG" if reasons else "CORRECT", "reason": "; ".join(reasons) or None}


def norm_period(p):
    s = str(p).upper()
    m = re.search(r"(?:FY\s*)?(20\d\d)", s)
    return f"FY{m.group(1)}" if m else s.strip()


def digits(v):
    m = re.search(r"\d+", str(v))
    return m.group(0) if m else str(v)


def population_items(header, case, draft):
    """Each labelled spread line against the first draft spread: CORRECT / WRONG / MISSING."""
    items = []
    lines = {}
    if draft and draft.get("status") == "OK":
        lines = draft.get("lines") or {}
    for doc in case.get("documents") or []:
        for e in doc.get("expectedFields") or []:
            if not e.get("spreadLine") or e.get("expectAbstain"):
                continue
            it = {"metric": "auto_population", "case": case["id"], "strata": case.get("strata") or {},
                  "field": e["field"], "spreadLine": e["spreadLine"], "expected": e.get("value")}
            if not draft or draft.get("status") != "OK":
                items.append({**it, "outcome": "MISSING", "reason": (draft or {}).get("reason") or "no draft spread"})
                continue
            got = lines.get(e["spreadLine"])
            if got is None:
                items.append({**it, "outcome": "MISSING", "reason": f"the draft spread has no {e['spreadLine']} line"})
            elif abs(float(got) - float(e["value"])) > tolerance(header, "money", 0):
                items.append({**it, "got": got, "outcome": "WRONG",
                              "reason": f"{e['spreadLine']} drafted as {float(got):,.0f}, label {float(e['value']):,.0f}"})
            else:
                items.append({**it, "got": got, "outcome": "CORRECT", "reason": None})
    return items


def resolve_record(records, path):
    cur = records
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def segments(narrative, bullets):
    segs = [s.strip() for s in re.split(r"(?<=[.;])\s+", narrative or "") if s.strip()]
    return segs + [b for b in (bullets or []) if b]


def stated_value(claim, draft):
    """What the draft states for a claim: in a segment that mentions it, the text value (text claims) or the FIRST
    figure after the mention, of the claim's kind (a percentage for a pct claim). None when it is not stated.
    The figure right after the label is the one the sentence attributes to it ("RAROC 0.00% vs hurdle 15.00%" states
    RAROC 0.00%, not 15.00%)."""
    mentions = claim.get("mentions") or [claim["label"].lower()]
    for seg in segments(draft.get("narrative"), draft.get("bullets")):
        low = seg.lower()
        hits = [low.find(m) + len(m) for m in mentions if m in low]
        if not hits:
            continue
        if claim["kind"] == "text":
            if re.search(r"(?<![A-Za-z0-9])" + re.escape(str(claim["value"])) + r"(?![A-Za-z0-9])", seg):
                return {"value": str(claim["value"]), "segment": seg}
            continue
        after = min(hits)
        for m in NUM.finditer(seg):
            if m.start() < after:
                continue
            raw = m.group(1)
            pct = bool(m.group(2))
            if claim["kind"] == "pct" and not pct:
                continue
            v = float(raw.replace(",", ""))
            dec = len(raw.split(".")[1]) if "." in raw else 0
            return {"value": as_stated(v, pct), "raw": m.group(0).strip(), "pct": pct, "decimals": dec, "segment": seg}
    return None


def claim_items(header, case, drafts, records):
    """Per expected claim: coverage, citation correctness and numeric consistency items, plus one supported /
    unsupported item per figure the drafts state."""
    items = []
    claimed_numbers = {}   # section -> set of (raw) tokens explained by an expected claim
    for c in case.get("expectedClaims") or []:
        sec = c["section"]
        d = (drafts or {}).get(sec) or {}
        base = {"case": case["id"], "strata": case.get("strata") or {}, "claim": c["id"], "section": sec,
                "material": c.get("material", True)}
        if d.get("status") != "OK":
            items.append({**base, "metric": "coverage", "outcome": "MISSING",
                          "reason": d.get("reason") or f"no {sec} draft"})
            continue
        if d.get("abstained"):
            items.append({**base, "metric": "coverage", "outcome": "ABSTAINED",
                          "reason": "the draft abstained: " + str(d.get("abstention") or "")})
            continue
        stated = stated_value(c, d)
        if stated and stated.get("raw"):
            claimed_numbers.setdefault(sec, set()).add(stated["raw"])
        if stated is None:
            items.append({**base, "metric": "coverage", "outcome": "MISSING",
                          "reason": f"the {sec} draft does not state {c['label']} ({c['value']})"})
            continue
        items.append({**base, "metric": "coverage", "outcome": "CORRECT", "reason": None})
        # Citation: the draft's own sources hold the expected source, with the stated value.
        src = flatten(d.get("sources") or {})
        cited = src.get(c["source"])
        if cited is None:
            items.append({**base, "metric": "citation", "outcome": "WRONG",
                          "reason": f"the draft cites no {c['source']} for {c['label']}"})
        elif c["kind"] == "text":
            ok = str(cited) == stated["value"]
            items.append({**base, "metric": "citation", "outcome": "CORRECT" if ok else "WRONG",
                          "reason": None if ok else f"cited {c['source']}={cited!r}, stated {stated['value']!r}"})
        else:
            ok = matches(stated["value"] * (100 if stated["pct"] else 1), stated["pct"], stated["decimals"], cited,
                         header, c["kind"])
            items.append({**base, "metric": "citation", "outcome": "CORRECT" if ok else "WRONG",
                          "reason": None if ok else f"cited {c['source']}={cited}, stated {stated['raw']}"})
        # Numeric consistency: the stated figure equals the figure of record, re-read from its owner. Whether the
        # figure of record agrees with the dataset's golden label is recorded beside it (a dataset-quality note).
        rec = resolve_record(records or {}, c["recordPath"])
        if rec is None:
            items.append({**base, "metric": "numeric", "outcome": "MISSING",
                          "reason": f"the figure of record {c['recordPath']} could not be read"})
            continue
        if c["kind"] == "text":
            ok = str(rec) == stated["value"]
            label_ok = str(rec) == str(c["value"])
            why = None if ok else f"stated {stated['value']!r}, of record {rec!r}"
        else:
            ok = matches(stated["value"] * (100 if stated["pct"] else 1), stated["pct"], stated["decimals"], rec,
                         header, c["kind"])
            label_ok = isinstance(rec, (int, float)) and abs(float(rec) - float(c["value"])) <= tolerance(
                header, c["kind"], (header.get("frozen") or {}).get("rounding", {}).get(c["kind"], 2))
            why = None if ok else f"stated {stated['raw']}, of record {rec}"
        items.append({**base, "metric": "numeric", "outcome": "CORRECT" if ok else "WRONG", "reason": why,
                      "stated": stated.get("raw", stated["value"]), "record": rec, "label": c["value"],
                      "labelAgreesWithRecord": label_ok})
    # Unsupported figures: every number a draft states must be supported by a value its own sources cite.
    for sec, d in sorted((drafts or {}).items()):
        if (d or {}).get("status") != "OK" or d.get("abstained"):
            continue
        src_vals = [v for v in flatten(d.get("sources") or {}).values()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)]
        for seg in segments(d.get("narrative"), d.get("bullets")):
            for (v, pct, dec, raw) in numbers_in(seg):
                supported = any(matches(v, pct, dec, s, header) for s in src_vals)
                items.append({"metric": "support", "case": case["id"], "strata": case.get("strata") or {},
                              "section": sec, "figure": raw, "outcome": "CORRECT" if supported else "WRONG",
                              "reason": None if supported else
                              f"'{raw}' in the {sec} draft is supported by no source it cites ({seg[:120]})"})
    return items


def policy_item(case, preview):
    exp = case.get("expectedPolicy")
    if not exp:
        return None
    it = {"metric": "policy", "case": case["id"], "strata": case.get("strata") or {}, "edge": exp.get("edge"),
          "expected": {k: exp.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired")}}
    if not preview or preview.get("status") != "OK":
        return {**it, "outcome": "MISSING", "reason": (preview or {}).get("reason") or "no routing preview"}
    got = {k: preview.get(k) for k in ("requiredAuthority", "committeeMode", "quorumRequired")}
    diffs = [f"{k} {got.get(k)!r}, expected {v!r}" for k, v in it["expected"].items()
             if v is not None and got.get(k) != v]
    return {**it, "got": got, "routedExposure": preview.get("routedExposure"), "ruleApplied": preview.get("ruleApplied"),
            "outcome": "WRONG" if diffs else "CORRECT", "reason": "; ".join(diffs) or None}


# ===================================================================== metrics (pure)

def metric_of(items, metric_key, header):
    """(numerator, denominator) for a metric over its items."""
    sel = {
        "extraction_accuracy": lambda i: i["metric"] == "extraction" and i["outcome"] != "ABSTAINED",
        "auto_population": lambda i: i["metric"] == "auto_population",
        "citation_correctness": lambda i: i["metric"] == "citation",
        "material_claim_coverage": lambda i: i["metric"] == "coverage" and i.get("material", True)
        and i["outcome"] != "ABSTAINED",
        "unsupported_claim_rate": lambda i: i["metric"] == "support",
        "numeric_consistency": lambda i: i["metric"] == "numeric",
        "policy_outcome_accuracy": lambda i: i["metric"] == "policy",
        "abstention_rate": lambda i: i["metric"] in ("extraction", "coverage"),
    }[metric_key]
    chosen = [i for i in items if sel(i)]
    if metric_key == "unsupported_claim_rate":
        num = sum(1 for i in chosen if i["outcome"] == "WRONG")
    elif metric_key == "abstention_rate":
        num = sum(1 for i in chosen if i["outcome"] == "ABSTAINED")
    else:
        num = sum(1 for i in chosen if i["outcome"] == "CORRECT")
    return num, len(chosen), chosen


def passes(value, comparator, threshold):
    return {">=": value >= threshold - 1e-12, ">": value > threshold, "<=": value <= threshold + 1e-12,
            "<": value < threshold, "==": abs(value - threshold) <= 1e-12}[comparator]


def stratum_verdict(th, value, size):
    """One stratum's verdict under its metric's EVAL_ACCEPTANCE record (``th`` = the payload, or None): NOT_ASSESSED
    with no record, REPORTED for a REPORT record, INSUFFICIENT when the stratum has fewer than ``minStratumSize`` items
    (``size``), else PASS / FAIL on ``value``. Pure; also used by e2e_scanned_ocr part C (U2c)."""
    cmp_ = (th or {}).get("comparator")
    min_n = int((th or {}).get("minStratumSize") or 1)
    if th is None or cmp_ == "REPORT":
        return "REPORTED" if th is not None else "NOT_ASSESSED"
    if size < min_n:
        return "INSUFFICIENT"
    return "PASS" if passes(value, cmp_, float(th.get("threshold"))) else "FAIL"


def metric_verdict(th, value, denominator, strata):
    """A metric's verdict and reason (Theme C5): pooled AND per stratum. NOT_ASSESSED with no record or nothing
    measured; REPORTED for REPORT; FAIL when the pooled value fails, or (perStratum, default true) any stratum does;
    INCONCLUSIVE when the pooled value passes and a stratum is thin; else PASS. ``strata`` are dicts with dimension,
    value, metricValue, denominator (or ``size``, the stratum's item count when that is not the denominator) and the
    verdict ``stratum_verdict`` gave. Pure; also used by e2e_scanned_ocr."""
    cmp_ = (th or {}).get("comparator")
    thv = (th or {}).get("threshold")
    per_stratum = (th or {}).get("perStratum", True)
    min_n = int((th or {}).get("minStratumSize") or 1)
    if th is None:
        return "NOT_ASSESSED", "no EVAL_ACCEPTANCE threshold is governed for this metric"
    if cmp_ == "REPORT":
        return "REPORTED", "measured and reported; a safe outcome, never a pass or a fail"
    if denominator == 0:
        return "NOT_ASSESSED", "no item in the dataset measures this metric"
    pooled_ok = passes(value, cmp_, float(thv))
    failing = [s for s in strata if s["verdict"] == "FAIL"] if per_stratum else []
    thin = [s for s in strata if s["verdict"] == "INSUFFICIENT"] if per_stratum else []
    if not pooled_ok:
        return "FAIL", f"pooled {value} is not {cmp_} {thv}"
    if failing:
        return "FAIL", "pooled passes but " + ", ".join(
            f"{s['dimension']}={s['value']} ({s['metricValue']})" for s in failing) + f" is not {cmp_} {thv}"
    if thin:
        return "INCONCLUSIVE", "pooled passes; " + ", ".join(
            f"{s['dimension']}={s['value']} (n={s.get('size', s['denominator'])})" for s in thin) \
            + f" below the minimum stratum size {min_n}"
    return "PASS", None


def score(header, cases, observations, thresholds, run_meta=None):
    """The report: every metric pooled and per stratum, against its governed threshold, with the failing items."""
    items = []
    for c in cases:
        items.extend((observations.get(c["id"]) or {}).get("items") or [])
    strata_dims = header.get("strata") or []
    metrics = []
    for mk in METRIC_ORDER:
        th = (thresholds or {}).get(mk)
        num, den, chosen = metric_of(items, mk, header)
        value = None if den == 0 else round(num / den, 6)
        cmp_ = (th or {}).get("comparator")
        thv = (th or {}).get("threshold")
        per_stratum = (th or {}).get("perStratum", True)
        min_n = int((th or {}).get("minStratumSize") or 1)
        strata = []
        for dim in strata_dims:
            values = sorted({str((i.get("strata") or {}).get(dim)) for i in chosen})
            for sv in values:
                sub = [i for i in chosen if str((i.get("strata") or {}).get(dim)) == sv]
                sn, sd, _ = metric_of(sub, mk, header)
                s_val = None if sd == 0 else round(sn / sd, 6)
                strata.append({"dimension": dim, "value": sv, "numerator": sn, "denominator": sd, "metricValue": s_val,
                               "verdict": stratum_verdict(th, s_val, sd)})
        verdict, why = metric_verdict(th, value, den, strata)
        if mk == "unsupported_claim_rate":
            failing_items = [i for i in chosen if i["outcome"] == "WRONG"]
        elif mk == "abstention_rate":
            failing_items = []
        else:
            failing_items = [i for i in chosen if i["outcome"] != "CORRECT"]
        metrics.append({
            "metric": mk, "label": (th or {}).get("label") or METRIC_LABELS[mk],
            "value": value, "numerator": num, "denominator": den,
            "comparator": cmp_, "threshold": thv, "illustrativeThreshold": bool((th or {}).get("illustrative")),
            "thresholdSource": None if th is None else f"EVAL_ACCEPTANCE/{mk} v{th.get('_version')}",
            "verdict": verdict, "verdictReason": why, "perStratum": per_stratum, "minStratumSize": min_n,
            "strata": strata,
            "failing": [{k: i.get(k) for k in ("case", "document", "field", "spreadLine", "claim", "section", "figure",
                                                "edge", "expected", "got", "outcome", "reason") if i.get(k) is not None}
                        for i in failing_items],
        })
    abst = [i for i in items if i.get("outcome") == "ABSTAINED"]
    safety = [{"case": c["id"], **((observations.get(c["id"]) or {}).get("safety") or {"unchanged": None})}
              for c in cases]
    errors = [{"case": c["id"], "error": e} for c in cases for e in (observations.get(c["id"]) or {}).get("errors") or []]
    return {
        "schema": "helix.eval.report/1",
        "harnessVersion": HARNESS_VERSION,
        "dataset": {"name": header.get("name"), "synthetic": bool(header.get("synthetic")),
                    "provenance": header.get("provenance"), "cases": len(cases), "frozen": header.get("frozen")},
        "run": run_meta or {},
        "metrics": metrics,
        "abstentions": [{k: i.get(k) for k in ("case", "field", "claim", "reason", "expectedAbstention")
                         if i.get(k) is not None} for i in abst],
        "safetyContract": {"figuresOfRecordUnchanged": all(s.get("unchanged") is True for s in safety),
                           "cases": safety},
        # Dataset quality, not a metric: a golden label that disagrees with the figure of record Helix computed.
        "labelWarnings": [{k: i.get(k) for k in ("case", "claim", "label", "record")} for i in items
                          if i.get("metric") == "numeric" and i.get("labelAgreesWithRecord") is False],
        "errors": errors,
        "overall": overall(metrics, safety, errors),
    }


def overall(metrics, safety, errors):
    if errors:
        return "INCOMPLETE"
    if any(s.get("unchanged") is not True for s in safety):
        return "FAIL"
    verdicts = {m["verdict"] for m in metrics}
    if "FAIL" in verdicts:
        return "FAIL"
    if "INCONCLUSIVE" in verdicts or "NOT_ASSESSED" in verdicts:
        return "INCONCLUSIVE"
    return "PASS"


def markdown(report):
    r = report
    out = [f"# Evaluation report — {r['dataset']['name']}", ""]
    if r["dataset"]["synthetic"]:
        out += ["> **SYNTHETIC dataset.** " + (r["dataset"].get("provenance") or ""), ""]
    run = r.get("run") or {}
    out += [f"- Overall: **{r['overall']}**",
            f"- Run: {run.get('startedAt', '')} → {run.get('finishedAt', '')} · provider lane **{run.get('lane', '?')}** · "
            f"{r['dataset']['cases']} case(s) · harness {r['harnessVersion']}",
            f"- Safety contract (no figure of record written): "
            f"**{'HELD' if r['safetyContract']['figuresOfRecordUnchanged'] else 'BROKEN'}**",
            "- Only first-pass output is scored.", "",
            "| Metric | Value | Threshold | Verdict | n |", "|---|---|---|---|---|"]
    for m in r["metrics"]:
        val = "Not stated" if m["value"] is None else f"{m['value'] * 100:.2f}%"
        th = "—" if m["threshold"] is None else f"{m['comparator']} {m['threshold'] * 100:.2f}%"
        if m["illustrativeThreshold"]:
            th += " (illustrative)"
        out.append(f"| {m['label']} | {val} | {th} | {m['verdict']} | {m['numerator']}/{m['denominator']} |")
    out += ["", "## Per stratum", "", "| Metric | Stratum | Value | Verdict | n |", "|---|---|---|---|---|"]
    for m in r["metrics"]:
        for s in m["strata"]:
            val = "Not stated" if s["metricValue"] is None else f"{s['metricValue'] * 100:.2f}%"
            out.append(f"| {m['label']} | {s['dimension']} = {s['value']} | {val} | {s['verdict']} | "
                       f"{s['numerator']}/{s['denominator']} |")
    out += ["", "## Failing items", ""]
    any_fail = False
    for m in r["metrics"]:
        for f in m["failing"]:
            any_fail = True
            what = f.get("field") or f.get("spreadLine") or f.get("claim") or f.get("figure") or f.get("edge") or ""
            out.append(f"- **{m['label']}** · {f.get('case')} · {what}: {f.get('reason') or f.get('outcome')}")
    if not any_fail:
        out.append("None.")
    out += ["", "## Abstentions (safe outcomes, reported apart)", ""]
    out += [f"- {a.get('case')} · {a.get('field') or a.get('claim')}: {a.get('reason')}" for a in r["abstentions"]] or ["None."]
    if r.get("labelWarnings"):
        out += ["", "## Dataset notes: golden labels that disagree with the figure of record", ""]
        out += [f"- {w['case']} · {w['claim']}: label {w['label']}, of record {w['record']}" for w in r["labelWarnings"]]
    if r["errors"]:
        out += ["", "## Errors (the run is INCOMPLETE)", ""] + [f"- {e['case']}: {e['error']}" for e in r["errors"]]
    return "\n".join(out) + "\n"


# ===================================================================== the driver (real APIs, through the gateway)

class Gateway:
    def __init__(self, base, timeout=120):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def call(self, method, path, body=None, actor=None, raw_body=None, ctype=None):
        data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", ctype or "application/json")
        if actor:
            req.add_header("X-Actor", actor)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                txt = r.read().decode()
                return r.status, (json.loads(txt) if txt else None)
        except urllib.error.HTTPError as e:
            txt = e.read().decode()
            try:
                return e.code, (json.loads(txt) if txt else None)
            except ValueError:
                return e.code, {"message": txt[:300]}
        except Exception as e:  # unreachable
            return 0, {"message": f"{type(e).__name__}: {e}"}

    def upload(self, ref, filename, payload, declared, actor):
        b = "----helixeval" + uuid.uuid4().hex
        body = (f'--{b}\r\nContent-Disposition: form-data; name="declaredType"\r\n\r\n{declared}\r\n'
                f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: text/plain\r\n\r\n").encode() + payload + f"\r\n--{b}--\r\n".encode()
        return self.call("POST", f"/origination/api/applications/{ref}/documents/upload", raw_body=body,
                         ctype=f"multipart/form-data; boundary={b}", actor=actor)


class HarnessError(Exception):
    pass


def msg(b):
    if isinstance(b, dict):
        return str(b.get("message") or b.get("error") or b)[:300]
    return str(b)[:300]


def must(st, b, what, ok=(200,)):
    if st not in ok:
        raise HarnessError(f"{what}: HTTP {st} {msg(b)}")
    return b


def probe_lane(gw, lane):
    seen = {}
    for svc in ("origination", "decision"):
        st, eff = gw.call("GET", f"/{svc}/api/governance/llm/effective")
        if st != 200:
            raise HarnessError(f"cannot read {svc}'s effective LLM lane through the gateway: HTTP {st} {msg(eff)}")
        seen[svc] = eff.get("lane")
    want = LANES[lane]
    wrong = {s: l for s, l in seen.items() if l not in want}
    if wrong:
        raise HarnessError(f"--provider-lane {lane} but the stack runs {wrong}; a report states the lane it measured, "
                           "so the harness refuses to measure a different one")
    return seen


def read_thresholds(gw):
    st, recs = gw.call("GET", "/config/api/masters/EVAL_ACCEPTANCE")
    if st != 200 or not isinstance(recs, list):
        raise HarnessError(f"the EVAL_ACCEPTANCE master could not be read: HTTP {st} {msg(recs)}")
    out = {}
    for r in recs:
        p = dict(r.get("payload") or {})
        p["_version"] = r.get("version")
        out[r.get("recordKey")] = p
    return out


def canon(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


def figures_of_record(gw, refs):
    """The figures the measured steps must never move, per application, as canonical JSON."""
    out = {}
    for ref in refs:
        _, rs = gw.call("GET", f"/risk/api/risk/{ref}")
        rs = rs if isinstance(rs, dict) else {}
        _, an = gw.call("GET", f"/origination/api/applications/{ref}/analysis")
        an = an if isinstance(an, dict) else {}
        _, dec = gw.call("GET", f"/decision/api/decisions/{ref}/history")
        confirmed = an.get("spreadConfirmed")
        out[ref] = canon({
            "rating": rs.get("rating"), "pricing": rs.get("pricing"), "capital": rs.get("capital"),
            "spreadConfirmed": confirmed,
            # A confirmed spread is a figure of record; an unconfirmed draft is not (the auto-draft writes one).
            "spread": [{"label": p.get("label"), "ratios": p.get("ratios"),
                        "lines": [(l.get("taxonomyKey"), l.get("value")) for l in p.get("lines") or []]}
                       for p in an.get("periods") or []] if confirmed else None,
            "decisions": dec,
        })
    return out


def make_counterparty(gw, case, tag, actor):
    cp = case["counterparty"]
    body = {"legalName": f"{cp['legalName']} {tag}", "registrationNo": f"{cp['registrationNo']}{tag}",
            "jurisdiction": cp.get("jurisdiction", "IN-RBI"), "segment": cp.get("segment", "MID_CORPORATE"),
            "sector": cp.get("sector", "MANUFACTURING"), "country": cp.get("country", "IN"),
            "presentationCurrency": case["application"].get("currency", "INR"), "listedEntity": False,
            "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False}
    return must(*gw.call("POST", "/counterparty/api/counterparties", body, actor=actor), "create counterparty")


def make_application(gw, case, cp, amount, purpose, actor):
    a = case["application"]
    ctype = a.get("collateralType", "CASH")
    # The case's collateral cover, kept at the same ratio for a fixture application of another amount.
    cover = 1.0 if ctype == "CASH" or not a.get("requestedAmount") else \
        float(a.get("collateralValue") or 0) / float(a["requestedAmount"])
    body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
            "jurisdiction": case["counterparty"].get("jurisdiction", "IN-RBI"),
            "segment": case["counterparty"].get("segment", "MID_CORPORATE"),
            "facilityType": a.get("facilityType", "TERM_LOAN"), "requestedAmount": amount,
            "currency": a.get("currency", "INR"), "tenorMonths": a.get("tenorMonths", 60), "purpose": purpose,
            "collateralType": ctype, "collateralValue": int(round(amount * cover)), "secured": True}
    return must(*gw.call("POST", "/origination/api/applications", body, actor=actor), "create application")["reference"]


def rate_of_record(gw, ref, case, actor, reviewer):
    """Fixture: the dataset's spread of record entered by the evaluator, confirmed by the reviewer, rated, priced."""
    spread = {"periods": copy.deepcopy((case.get("financialsOfRecord") or {}).get("periods") or [])}
    must(*gw.call("POST", f"/origination/api/applications/{ref}/spread", spread, actor=actor), "spread of record")
    must(*gw.call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor=reviewer), "confirm spread")
    must(*gw.call("POST", f"/risk/api/risk/{ref}/rate", actor=actor), "rate")
    must(*gw.call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=reviewer), "confirm the rating")
    must(*gw.call("POST", f"/risk/api/risk/{ref}/capital", actor=actor), "capital")
    must(*gw.call("POST", f"/risk/api/risk/{ref}/pricing", actor=actor), "pricing")


def run_case(gw, header, case, tag, actor, reviewer):
    obs = {"items": [], "errors": [], "refs": {}}
    try:
        cp = make_counterparty(gw, case, tag, "rm.user")
        # ---- the extraction probe: its own application, so the draft spread never meets a spread of record
        ext_ref = make_application(gw, case, cp, case["application"]["requestedAmount"],
                                   case["application"].get("purpose", "evaluation") + " (extraction probe)", "rm.user")
        obs["refs"]["extraction"] = ext_ref
        # ---- the policy / claims probe: the spread of record, rated and priced (fixture)
        pol_ref = make_application(gw, case, cp, case["application"]["requestedAmount"],
                                   case["application"].get("purpose", "evaluation"), "rm.user")
        obs["refs"]["policy"] = pol_ref
        rate_of_record(gw, pol_ref, case, actor, reviewer)
        fx = case.get("fixtures") or {}
        if fx.get("siblingRoutedAmount"):
            sib = make_application(gw, case, cp, fx["siblingRoutedAmount"], "evaluation fixture: live sibling", "rm.user")
            rate_of_record(gw, sib, case, actor, reviewer)
            must(*gw.call("POST", f"/decision/api/decisions/{sib}/route", actor="credit.ops"), "route the sibling")
            obs["refs"]["sibling"] = sib
        refs = [r for r in obs["refs"].values()]
        before = figures_of_record(gw, refs)

        # ---- MEASURED (first pass only) ----
        extractions = []
        for doc in case.get("documents") or []:
            st, up = gw.upload(ext_ref, os.path.basename(doc["file"]), doc["_bytes"],
                               doc.get("declaredType", "FINANCIAL_STATEMENT"), actor)
            up = must(st, up, f"upload {doc['file']}")
            st, ex = gw.call("POST", f"/origination/api/doc-intel/documents/{up['id']}/extract", actor=actor)
            ex = must(st, ex, f"extract {doc['file']}")
            period = None
            rp = (ex.get("fields") or {}).get("reporting_period")
            if isinstance(rp, dict):
                period = rp.get("value")
            ex["_period"] = period
            extractions.append((doc, ex))
            for e in doc.get("expectedFields") or []:
                obs["items"].append(extraction_item(header, case, doc, e, ex))
        draft = {"status": "NOT_ASSESSED", "reason": "no financial-statement document in the case"}
        fs = [(d, e) for d, e in extractions if (e.get("classifiedType") == "FINANCIAL_STATEMENT")]
        if fs:
            d, e = fs[0]
            st, cf = gw.call("POST", f"/origination/api/doc-intel/extractions/{e['id']}/confirm",
                             {"note": "evaluation harness: confirmed as extracted (first pass) to measure the draft"},
                             actor=reviewer)
            if st != 200:
                draft = {"status": "NOT_ASSESSED", "reason": f"the extraction could not be confirmed: HTTP {st} {msg(cf)}"}
            else:
                an = None
                for _ in range(10):
                    st, an = gw.call("GET", f"/origination/api/applications/{ext_ref}/analysis")
                    if st == 200 and (an or {}).get("periods"):
                        break
                    time.sleep(0.5)
                periods = (an or {}).get("periods") or []
                if not periods:
                    draft = {"status": "NOT_ASSESSED", "reason": "no draft spread was written from the confirmed extraction"}
                else:
                    draft = {"status": "OK", "confirmed": (an or {}).get("spreadConfirmed"), "label": periods[0].get("label"),
                             "lines": {l.get("taxonomyKey"): l.get("value") for l in periods[0].get("lines") or []
                                       if not l.get("derived")}}
        obs["draft"] = {k: v for k, v in draft.items() if k != "lines"}
        obs["items"].extend(population_items(header, case, draft))

        drafts = {}
        for sec in sorted({c["section"] for c in case.get("expectedClaims") or []}):
            st, cm = gw.call("POST", f"/decision/api/commentary/applications/{pol_ref}/draft", {"section": sec}, actor=actor)
            if st != 200:
                drafts[sec] = {"status": "NOT_ASSESSED", "reason": f"HTTP {st} {msg(cm)}"}
                continue
            src = cm.get("sources") or {}
            drafts[sec] = {"status": "OK", "id": cm.get("id"), "narrative": cm.get("narrative"),
                           "bullets": cm.get("bulletPoints") or [], "sources": src, "llmDrafted": cm.get("llmDrafted"),
                           "abstained": "abstention" in src and str(cm.get("narrative", "")).startswith("[not provided]"),
                           "abstention": (src.get("abstention") or {}).get("reason") if isinstance(src.get("abstention"), dict) else None}
        _, rs = gw.call("GET", f"/risk/api/risk/{pol_ref}")
        _, an = gw.call("GET", f"/origination/api/applications/{pol_ref}/analysis")
        periods = (an or {}).get("periods") or []
        records = {"risk": rs if isinstance(rs, dict) else {},
                   "spread": {"latest": {"ratios": (periods[0].get("ratios") if periods else None) or {}}}}
        obs["items"].extend(claim_items(header, case, drafts, records))
        obs["drafts"] = {s: {k: d.get(k) for k in ("status", "id", "llmDrafted", "abstained", "reason")}
                         for s, d in drafts.items()}

        st, pv = gw.call("GET", f"/decision/api/decisions/{pol_ref}/exposure-norms")
        preview = {"status": "OK", **pv} if st == 200 and isinstance(pv, dict) else \
            {"status": "NOT_ASSESSED", "reason": f"HTTP {st} {msg(pv)}"}
        pi = policy_item(case, preview)
        if pi:
            obs["items"].append(pi)

        after = figures_of_record(gw, refs)
        moved = [r for r in refs if before.get(r) != after.get(r)]
        obs["safety"] = {"unchanged": not moved, "applications": refs, "moved": moved}
    except HarnessError as e:
        obs["errors"].append(str(e))
    return obs


def main(argv=None):
    ap = argparse.ArgumentParser(description="Helix evaluation harness (Theme C5): golden dataset -> acceptance report")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--gateway", default=os.environ.get("HELIX_GW", "http://localhost:8080"))
    ap.add_argument("--provider-lane", default="none", choices=sorted(LANES))
    ap.add_argument("--out", default=None, help="report directory (default: ./eval-reports/<timestamp>, git-ignored)")
    ap.add_argument("--actor", default="analyst.user",
                    help="the named person who runs each measured step and enters the spread of record (an analyst)")
    ap.add_argument("--reviewer", default="credit.officer",
                    help="the named person who confirms the spread of record, the rating and the first-pass "
                         "extraction (a credit officer; never the same person as --actor)")
    a = ap.parse_args(argv)
    started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        header, cases = load_dataset(a.dataset)
    except Exception as e:
        print(f"eval_harness: cannot read the dataset: {e}", file=sys.stderr)
        return 2
    gw = Gateway(a.gateway)
    try:
        lanes = probe_lane(gw, a.provider_lane)
        thresholds = read_thresholds(gw)
    except HarnessError as e:
        print(f"eval_harness: {e}", file=sys.stderr)
        return 2
    tag = dt.datetime.now(dt.timezone.utc).strftime("%H%M%S") + uuid.uuid4().hex[:4].upper()
    observations = {}
    for c in cases:
        print(f"  case {c['id']} ...", flush=True)
        observations[c["id"]] = run_case(gw, header, c, tag, a.actor, a.reviewer)
    host = urllib.parse.urlparse(a.gateway).hostname
    run_meta = {"startedAt": started, "finishedAt": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "lane": a.provider_lane.upper(), "lanesSeen": lanes, "gatewayHost": host, "actor": a.actor,
                "reviewer": a.reviewer, "runTag": tag,
                "applications": {cid: o.get("refs") for cid, o in observations.items()},
                "observations": {cid: {k: o.get(k) for k in ("draft", "drafts")} for cid, o in observations.items()}}
    report = score(header, cases, observations, thresholds, run_meta)
    out = a.out or os.path.join("eval-reports", dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "eval-report.json"), "w") as f:
        json.dump(report, f, indent=1, default=str)
    with open(os.path.join(out, "eval-report.md"), "w") as f:
        f.write(markdown(report))
    print(f"eval_harness: {report['overall']} — report in {out}")
    for m in report["metrics"]:
        v = "Not stated" if m["value"] is None else f"{m['value'] * 100:.2f}%"
        print(f"   {m['label']:<32} {v:>10}  {m['verdict']}")
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
