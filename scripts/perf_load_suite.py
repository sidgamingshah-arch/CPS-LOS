#!/usr/bin/env python3
"""
Theme S2 — a reference load measurement of Helix on the PostgreSQL profile, through a private gateway.

Python standard library only. Targets, percentiles, load levels and the endpoint-to-class map are read from
config/perf/targets.json (contract helix.perf.targets/1), never from code.

The boot (nothing shared is touched):
  * a private PostgreSQL 16 (scripts/_pg_harness.PgCluster) on an OS-assigned port;
  * PerfStack, a subclass of scripts/_ai_safety_harness.Stack: config, counterparty, origination, risk, decision,
    workflow, limit, portfolio and a private gateway on OS-assigned ports (never 8080-8093, 8101-8110 or 5173), on
    HELIX_DB=postgres (passed through Stack's env argument, since Stack strips the caller's HELIX_* variables). It
    overrides _spawn with its own JVM flags (-Xms1g -Xmx1g, default tiered compilation) and records them in the
    report; the shared harness and every other suite's boot are unchanged;
  * the gateway runs the shipped Theme L limits unchanged; virtual users rotate over distinct principals.

The run: fixtures are built UNTIMED (rated, capitalised and priced deals; scratch deals for facility writes), then for
each load level (nominal, then peak) closed-loop virtual users cycle through every mapped endpoint for the warm-up
(discarded) and the measured duration.

Gates (exit 1 when any fails):
  * per class and load level, each gated percentile within the class bound;
  * zero 5xx and zero unexpected statuses (a 429 / 413 is unexpected and reported with the limit in force; a status 0,
    a connection error or timeout, is unexpected too and listed apart in the report);
  * correctness under load: the figures of the compute fixtures re-read afterwards equal the pre-run snapshot;
  * DEGRADATION (only when targets.json carries the optional `degradation` block, Theme S F7): per class,
    peak p / max(nominal p, floorMs) <= maxPeakOverNominal at the block's percentile; a class with no sample at either
    level fails. Without the block the gates are exactly the list above and the ratio is only reported.
Reported, not gated: per-endpoint p50 / p90 / p95, and peak over nominal per class and percentile.

The measured cluster is started DURABLE (fsync, synchronous_commit and full_page_writes on, overriding the test
harness's defaults), and the report says so.

Exit 0 pass, 1 a gate failed, 2 NOT RUN (no PostgreSQL binaries, or missing jars). The report goes to
regression-reports/perf-<ts>/ (report.json + report.md): a reference measurement on this host, not a production
capacity claim.

  python3 scripts/perf_load_suite.py              # measure (about 10 minutes)
  python3 scripts/perf_load_suite.py --selftest   # no stack: percentile maths, gates, targets file, port refusal
"""
import argparse
import datetime
import json
import math
import os
import platform
import random
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
TARGETS = os.path.join(ROOT, "config", "perf", "targets.json")
CONTRACT = "helix.perf.targets/1"
RESERVED = set(range(8080, 8094)) | set(range(8101, 8111)) | {5173}
JVM_FLAGS = ["-Xms1g", "-Xmx1g"]
LABEL = "A reference measurement on this host, not a production capacity claim."
# The measured cluster commits durably: later lines of postgresql.conf win over the harness's fsync-off defaults.
DURABLE_CONF = "\n# perf_load_suite: durable commits for the measurement\nfsync = on\nsynchronous_commit = on\nfull_page_writes = on\n"
SERVICES = ["config", "counterparty", "origination", "risk", "decision", "workflow", "limit", "portfolio", "gateway"]
# Distinct principals per endpoint, rotated so no one principal x route bucket of the gateway carries the load.
PRINCIPALS = {
    "INTERACTIVE_READ": ["analyst.user", "credit.officer", "rm.user", "credit.ops", "rm.head", "demo.user"],
    "create-application": ["rm.user", "rm.head"],
    "add-facility": ["rm.user", "rm.head"],
    "rate": ["analyst.user", "demo.user"],
    "capital": ["credit.ops", "demo.user"],
    "pricing": ["rm.user", "demo.user"],
}


# ------------------------------------------------------------------ pure parts (the selftest covers them)

def percentile(samples, p):
    """Nearest-rank percentile: the smallest sample with at least p% of the samples at or below it. None when empty."""
    if not samples:
        return None
    if not 0 < p <= 100:
        raise ValueError(f"percentile {p} is outside (0, 100]")
    s = sorted(samples)
    k = max(1, math.ceil(p / 100.0 * len(s)))
    return s[k - 1]


def validate_targets(t):
    """Problems with a targets document (empty list = usable)."""
    out = []
    if not isinstance(t, dict):
        return ["the targets file is not a JSON object"]
    if t.get("contract") != CONTRACT:
        out.append(f"contract must be {CONTRACT}")
    classes = t.get("classes")
    if not isinstance(classes, dict) or not classes:
        out.append("classes must be a non-empty object")
        classes = {}
    for name, c in classes.items():
        b = (c or {}).get("boundMs") if isinstance(c, dict) else None
        if not isinstance(b, (int, float)) or isinstance(b, bool) or b <= 0:
            out.append(f"class {name}: boundMs must be a positive number")
    ps = t.get("percentiles")
    if not isinstance(ps, list) or not ps or any(not isinstance(p, (int, float)) or isinstance(p, bool) or not 0 < p <= 100
                                                 for p in ps):
        out.append("percentiles must be a non-empty list of numbers in (0, 100]")
    load = t.get("load")
    for lvl in ("nominal", "peak"):
        L = (load or {}).get(lvl) if isinstance(load, dict) else None
        if not isinstance(L, dict):
            out.append(f"load.{lvl} is required")
            continue
        for k in ("concurrency", "durationSeconds"):
            v = L.get(k)
            if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
                out.append(f"load.{lvl}.{k} must be a positive whole number")
        w = L.get("warmupSeconds", 0)
        if not isinstance(w, int) or isinstance(w, bool) or w < 0:
            out.append(f"load.{lvl}.warmupSeconds must be a whole number >= 0")
    if isinstance(load, dict) and all(isinstance(load.get(x), dict) for x in ("nominal", "peak")):
        if (load["peak"].get("concurrency") or 0) < (load["nominal"].get("concurrency") or 0):
            out.append("load.peak.concurrency must be at least load.nominal.concurrency")
    eps = t.get("endpoints")
    if not isinstance(eps, list) or not eps:
        out.append("endpoints must be a non-empty list")
        eps = []
    keys = set()
    for i, e in enumerate(eps):
        if not isinstance(e, dict):
            out.append(f"endpoints[{i}] is not an object")
            continue
        if e.get("key") in keys:
            out.append(f"endpoints[{i}]: duplicate key {e.get('key')}")
        keys.add(e.get("key"))
        if e.get("class") not in classes:
            out.append(f"endpoints[{i}] ({e.get('key')}): class {e.get('class')} is not declared")
        if e.get("method") not in ("GET", "POST"):
            out.append(f"endpoints[{i}] ({e.get('key')}): method must be GET or POST")
        if not isinstance(e.get("path"), str) or not e["path"].startswith("/"):
            out.append(f"endpoints[{i}] ({e.get('key')}): path must start with /")
    for name in classes:
        if not any(isinstance(e, dict) and e.get("class") == name for e in eps):
            out.append(f"class {name} has no endpoint mapped to it")
    if "degradation" in t:
        d = t["degradation"]
        if not isinstance(d, dict):
            out.append("degradation must be an object")
        else:
            p = d.get("percentile")
            if not isinstance(p, (int, float)) or isinstance(p, bool) or not isinstance(ps, list) or p not in ps:
                out.append("degradation.percentile must be one of the gated percentiles")
            b = d.get("maxPeakOverNominal")
            if not isinstance(b, (int, float)) or isinstance(b, bool) or b < 1:
                out.append("degradation.maxPeakOverNominal must be a number >= 1")
            f = d.get("floorMs", 0)
            if not isinstance(f, (int, float)) or isinstance(f, bool) or f < 0:
                out.append("degradation.floorMs must be a number >= 0")
            extra = set(d) - {"percentile", "maxPeakOverNominal", "floorMs", "note"}
            if extra:
                out.append(f"degradation has unknown keys {sorted(extra)}")
    if "ai" in t:
        out.extend(_validate_ai(t["ai"], t))
    return out


AI_KEYS = {"note", "responder", "llmTimeoutMs", "classes", "endpoints", "load", "services"}
AI_RESPONDER_KEYS = {"ttftMs", "tokensPerSecond", "completionTokens", "slots", "label", "jitterPct"}
AI_CLASS_KEYS = {"overheadBoundMs", "label"}
AI_ENDPOINT_KEYS = {"key", "class", "method", "path", "capability", "drafted", "actor", "body"}
AI_SERVICES = {"copilot"}
MAX_COMPLETION_TOKENS = 1024     # config/llm.yml helix.llm.max-tokens: a longer answer is never asked for
TIMEOUT_MARGIN_MS = 1000         # a modelled call must end at least this far inside helix.llm.timeout-ms
LABEL_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"


def _num(v, positive=True):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and (v > 0 if positive else v >= 0)


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _validate_ai(ai, t):
    """Problems with the optional `ai` block (U5 lane c), each naming its key. Run only when the block is present."""
    import re
    out = []
    if not isinstance(ai, dict):
        return ["ai must be an object"]
    extra = set(ai) - AI_KEYS
    if extra:
        out.append(f"ai has unknown keys {sorted(extra)}")
    r = ai.get("responder")
    modelled = {}
    if not isinstance(r, dict):
        out.append("ai.responder must be an object")
        r = {}
    else:
        extra = set(r) - AI_RESPONDER_KEYS
        if extra:
            out.append(f"ai.responder has unknown keys {sorted(extra)}")
        if not _num(r.get("ttftMs"), positive=False):
            out.append("ai.responder.ttftMs must be a number >= 0")
        if not _num(r.get("tokensPerSecond")):
            out.append("ai.responder.tokensPerSecond must be a positive number")
        if not _whole(r.get("slots")):
            out.append("ai.responder.slots must be a positive whole number")
        if not isinstance(r.get("label"), str) or not re.match(LABEL_PATTERN, r["label"]):
            out.append("ai.responder.label must match " + LABEL_PATTERN)
        if "jitterPct" in r and r["jitterPct"] != 0:
            out.append("ai.responder.jitterPct must be 0 in a gated run")
        ct = r.get("completionTokens")
        if not isinstance(ct, dict) or "default" not in ct:
            out.append("ai.responder.completionTokens must be an object with a default")
            ct = {}
        for cap, n in ct.items():
            if not _whole(n):
                out.append(f"ai.responder.completionTokens.{cap} must be a positive whole number")
            elif n > MAX_COMPLETION_TOKENS:
                out.append(f"ai.responder.completionTokens.{cap} is above {MAX_COMPLETION_TOKENS} (helix.llm.max-tokens)")
            elif _num(r.get("ttftMs"), positive=False) and _num(r.get("tokensPerSecond")):
                modelled[cap] = r["ttftMs"] + n * 1000.0 / r["tokensPerSecond"]
    tmo = ai.get("llmTimeoutMs")
    if not _whole(tmo):
        out.append("ai.llmTimeoutMs must be a positive whole number")
    else:
        for cap, ms in sorted(modelled.items()):
            if ms > tmo - TIMEOUT_MARGIN_MS:
                out.append(f"ai.responder.completionTokens.{cap}: the modelled call ({ms:.0f} ms) is not at least "
                           f"{TIMEOUT_MARGIN_MS} ms under ai.llmTimeoutMs ({tmo} ms); it would time out into the fallback")
    top_classes = t.get("classes") if isinstance(t.get("classes"), dict) else {}
    classes = ai.get("classes")
    if not isinstance(classes, dict) or not classes:
        out.append("ai.classes must be a non-empty object")
        classes = {}
    for name, c in classes.items():
        if name in top_classes:
            out.append(f"ai.classes.{name} has the name of a top-level class")
        if not isinstance(c, dict):
            out.append(f"ai.classes.{name} must be an object")
            continue
        extra = set(c) - AI_CLASS_KEYS
        if extra:
            out.append(f"ai.classes.{name} has unknown keys {sorted(extra)}")
        if not _num(c.get("overheadBoundMs")):
            out.append(f"ai.classes.{name}.overheadBoundMs must be a positive number")
    load = ai.get("load")
    conc = {}
    if not isinstance(load, dict):
        out.append("ai.load must be an object")
        load = {}
    extra = set(load) - {"nominal", "peak"}
    if extra:
        out.append(f"ai.load has unknown keys {sorted(extra)}")
    for lvl in ("nominal", "peak"):
        L = load.get(lvl)
        if not isinstance(L, dict):
            out.append(f"ai.load.{lvl} is required")
            continue
        extra = set(L) - {"concurrency"}
        if extra:
            out.append(f"ai.load.{lvl} has unknown keys {sorted(extra)}")
        if not _whole(L.get("concurrency")):
            out.append(f"ai.load.{lvl}.concurrency must be a positive whole number")
        else:
            conc[lvl] = L["concurrency"]
    if "nominal" in conc and "peak" in conc and conc["peak"] < conc["nominal"]:
        out.append("ai.load.peak.concurrency must be at least ai.load.nominal.concurrency")
    if "peak" in conc and _whole(r.get("slots")) and conc["peak"] > r["slots"]:
        out.append(f"ai.load.peak.concurrency ({conc['peak']}) is above ai.responder.slots ({r['slots']}); "
                   "responder queueing would be charged to Helix")
    svcs = ai.get("services", [])
    if not isinstance(svcs, list) or any(s not in AI_SERVICES for s in svcs):
        out.append(f"ai.services may name only {sorted(AI_SERVICES)}")
    eps = ai.get("endpoints")
    if not isinstance(eps, list) or not eps:
        out.append("ai.endpoints must be a non-empty list")
        eps = []
    keys = {e.get("key") for e in (t.get("endpoints") or []) if isinstance(e, dict)}
    for i, e in enumerate(eps):
        if not isinstance(e, dict):
            out.append(f"ai.endpoints[{i}] is not an object")
            continue
        k = e.get("key")
        extra = set(e) - AI_ENDPOINT_KEYS
        if extra:
            out.append(f"ai.endpoints[{i}] ({k}) has unknown keys {sorted(extra)}")
        if not isinstance(k, str) or not k.strip():
            out.append(f"ai.endpoints[{i}]: key must be a non-blank string")
        elif k in keys:
            out.append(f"ai.endpoints[{i}]: duplicate key {k}")
        keys.add(k)
        if e.get("class") not in classes:
            out.append(f"ai.endpoints[{i}] ({k}): class {e.get('class')} is not an ai class")
        if e.get("method") not in ("GET", "POST"):
            out.append(f"ai.endpoints[{i}] ({k}): method must be GET or POST")
        if not isinstance(e.get("path"), str) or not e["path"].startswith("/"):
            out.append(f"ai.endpoints[{i}] ({k}): path must start with /")
        for f in ("capability", "drafted", "actor"):
            if not isinstance(e.get(f), str) or not e[f].strip():
                out.append(f"ai.endpoints[{i}] ({k}): {f} must be a non-blank string")
        if "body" in e and not isinstance(e["body"], dict):
            out.append(f"ai.endpoints[{i}] ({k}): body must be an object")
    for name in classes:
        if not any(isinstance(e, dict) and e.get("class") == name for e in eps):
            out.append(f"ai class {name} has no endpoint mapped to it")
    return out


def refuse_reserved(port):
    """A port of the shared stack or the built-in modules is never used by this suite."""
    if port in RESERVED:
        raise RuntimeError(f"port {port} is reserved (8080-8093, 8101-8110, 5173); the load suite never binds it")
    return port


def evaluate(targets, levels, correctness_ok):
    """The gates over the measured levels: [{gate, level, class?, percentile?, valueMs?, boundMs?, ok, detail}]."""
    gates = []
    for lvl, res in levels.items():
        for cname, c in targets["classes"].items():
            samples = res["samples"].get(cname, [])
            for p in targets["percentiles"]:
                v = percentile(samples, p)
                ok = v is not None and v <= c["boundMs"]
                gates.append({"gate": "LATENCY", "level": lvl, "class": cname, "percentile": p, "valueMs": v,
                              "boundMs": c["boundMs"], "ok": ok,
                              "detail": "no successful sample" if v is None else f"p{p} {v:.0f} ms vs {c['boundMs']} ms"})
        five = sum(n for s, n in res["statuses"].items() if str(s).startswith("5"))
        unexpected = {s: n for s, n in res["statuses"].items() if s != 200}
        gates.append({"gate": "NO_5XX", "level": lvl, "ok": five == 0, "detail": f"{five} 5xx"})
        gates.append({"gate": "NO_UNEXPECTED_STATUS", "level": lvl, "ok": not unexpected,
                      "detail": "none" if not unexpected else ", ".join(f"{s}: {n}" for s, n in sorted(unexpected.items(),
                                                                                                         key=str))})
    gates.append({"gate": "CORRECTNESS_UNDER_LOAD", "level": "after", "ok": bool(correctness_ok),
                  "detail": "the compute fixtures' figures re-read equal the pre-run snapshot" if correctness_ok
                  else "a figure moved under load"})
    d = targets.get("degradation")
    if isinstance(d, dict):
        p, bound, floor = d["percentile"], d["maxPeakOverNominal"], d.get("floorMs", 0)
        for cname in targets["classes"]:
            a = percentile(((levels.get("nominal") or {}).get("samples") or {}).get(cname, []), p)
            b = percentile(((levels.get("peak") or {}).get("samples") or {}).get(cname, []), p)
            if a is None or b is None:
                gates.append({"gate": "DEGRADATION", "level": "peak/nominal", "class": cname, "percentile": p,
                              "valueMs": None, "boundMs": None, "ok": False,
                              "detail": f"no successful sample at {'nominal' if a is None else 'peak'}"})
                continue
            ratio = b / max(a, floor) if max(a, floor) > 0 else math.inf
            gates.append({"gate": "DEGRADATION", "level": "peak/nominal", "class": cname, "percentile": p,
                          "ratio": round(ratio, 3), "bound": bound, "ok": ratio <= bound,
                          "detail": f"p{p} {b:.0f} ms / max({a:.0f}, {floor}) ms = {ratio:.2f} vs {bound}"})
    return gates


# ------------------------------------------------------------------ the AI lane's pure parts (U5 lane c)

AI_BAD_OUTCOMES = ("QUARANTINED", "EGRESS_REFUSED", "FAILED")
HONEST_SLACK_MS = 5.0   # an overhead sample below -5 ms means the responder answered faster than its profile
EXTERNAL_LATENCY = "external model: no modelled service time"


def ai_modelled_ms(ai, cap):
    """The responder's modelled service time of one `cap` call (scripts/perf_llm_responder.modelled_ms, at the
    max-tokens the services send, which the validator keeps above every completion length)."""
    r = ai["responder"]
    ct = r["completionTokens"]
    return float(r["ttftMs"]) + ct.get(cap, ct["default"]) * 1000.0 / float(r["tokensPerSecond"])


def ai_samples_by_capability(ai, ai_levels):
    out = {}
    for e in ai["endpoints"]:
        out.setdefault(e["capability"], 0)
        for res in ai_levels.values():
            out[e["capability"]] += len((res.get("byEndpoint") or {}).get(e["key"], []))
    return out


def _parse_instant(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        d = datetime.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def _pcts(xs, ps=(50, 90, 95)):
    return {f"p{p}": (None if percentile(xs, p) is None else round(percentile(xs, p), 1)) for p in ps}


def ledger_summary(rows, start, end):
    """Counts and percentiles of the ledger rows (GET /api/llm/usage) that occurred in [start, end] (UTC). It reads
    only latencyMs, promptTokens, completionTokens, outcome, modelCall, modelLabel and occurredAt, and copies no row:
    a row's `model` (the provider's identifier), `error` and `subjectRef` never reach the report."""
    inside, outcomes = [], {}
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        at = _parse_instant(r.get("occurredAt"))
        if at is None or at < start or at > end:
            continue
        inside.append(r)
        o = str(r.get("outcome"))
        outcomes[o] = outcomes.get(o, 0) + 1
    num = lambda k: [r[k] for r in inside if isinstance(r.get(k), (int, float)) and not isinstance(r.get(k), bool)]
    return {"rows": len(inside),
            "answered": sum(1 for r in inside if r.get("modelCall") is True and r.get("outcome") == "ANSWERED"),
            "modelCalls": sum(1 for r in inside if r.get("modelCall") is True),
            "outcomes": dict(sorted(outcomes.items())),
            "latencyMs": _pcts(num("latencyMs")),
            "promptTokens": {**_pcts(num("promptTokens"), (50, 95)), "sum": sum(num("promptTokens"))},
            "completionTokens": {**_pcts(num("completionTokens"), (50, 95)), "sum": sum(num("completionTokens"))},
            "modelLabels": sorted({str(r.get("modelLabel")) for r in inside if r.get("modelLabel")})}


def ai_gates(ai, ai_levels, ledger, responder_stats, figures, percentiles=(90, 95), external=False):
    """The AI lane's gates, appended after evaluate()'s list (which they never alter). `ledger` maps capability to
    {"readable", "reason"?, **ledger_summary}; `responder_stats` is the responder's /stats (None in external mode);
    `figures` is {"ok": bool, "detail": str}."""
    gates = []
    for lvl, res in ai_levels.items():
        for cname, c in ai["classes"].items():
            for p in percentiles:
                if external:
                    gates.append({"gate": "AI_LATENCY", "level": lvl, "class": cname, "percentile": p,
                                  "status": "NOT_ASSESSED", "ok": True, "detail": f"NOT_ASSESSED: {EXTERNAL_LATENCY}"})
                    continue
                v = percentile((res.get("overhead") or {}).get(cname, []), p)
                ok = v is not None and v <= c["overheadBoundMs"]
                gates.append({"gate": "AI_LATENCY", "level": lvl, "class": cname, "percentile": p, "valueMs": v,
                              "boundMs": c["overheadBoundMs"], "ok": ok,
                              "detail": "no model-drafted sample" if v is None
                              else f"overhead p{p} {v:.0f} ms vs {c['overheadBoundMs']} ms"})
        fb = res.get("fallbacks") or {}
        nfb = sum(fb.values())
        empty = [e["key"] for e in ai["endpoints"] if not (res.get("byEndpoint") or {}).get(e["key"])]
        parts = []
        if nfb:
            parts.append(f"{nfb} fallback answer(s): " + ", ".join(f"{k} {n}" for k, n in sorted(fb.items()) if n))
        if empty:
            parts.append("no model-drafted sample for " + ", ".join(empty))
        gates.append({"gate": "AI_MODEL_DRAFTED", "level": lvl, "ok": not parts,
                      "detail": "every answer model-drafted; every endpoint sampled" if not parts else "; ".join(parts)})
        sts = res.get("statuses") or {}
        five = sum(n for s, n in sts.items() if str(s).startswith("5"))
        unexpected = {s: n for s, n in sts.items() if s != 200}
        gates.append({"gate": "AI_NO_5XX", "level": lvl, "ok": five == 0, "detail": f"{five} 5xx"})
        gates.append({"gate": "AI_NO_UNEXPECTED_STATUS", "level": lvl, "ok": not unexpected,
                      "detail": "none" if not unexpected else ", ".join(f"{s}: {n}" for s, n in sorted(unexpected.items(),
                                                                                                         key=str))})
    samples = ai_samples_by_capability(ai, ai_levels)
    for cap in sorted(samples):
        L = (ledger or {}).get(cap)
        if not L or not L.get("readable"):
            gates.append({"gate": "AI_LEDGER", "level": "after", "capability": cap, "ok": False,
                          "detail": f"the ledger could not be read ({(L or {}).get('reason') or 'not read'})"})
            continue
        bad = {o: n for o, n in (L.get("outcomes") or {}).items() if o in AI_BAD_OUTCOMES}
        ok = L.get("answered", 0) >= samples[cap] and not bad
        gates.append({"gate": "AI_LEDGER", "level": "after", "capability": cap, "ok": ok,
                      "detail": f"{L.get('answered', 0)} answered model calls in the window vs {samples[cap]} samples"
                      + ("" if not bad else "; " + ", ".join(f"{o}: {n}" for o, n in sorted(bad.items())))})
    if not external:
        probs = []
        caps = (responder_stats or {}).get("capabilities")
        if not isinstance(caps, dict):
            probs.append("the responder's stats could not be read")
            caps = {}
        for cap in sorted(samples):
            got = caps.get(cap) or {}
            if (got.get("calls") or 0) < samples[cap]:
                probs.append(f"{cap}: {got.get('calls') or 0} responder calls vs {samples[cap]} samples")
            if samples[cap]:
                p50 = (got.get("heldMs") or {}).get("p50")
                m = ai_modelled_ms(ai, cap)
                if p50 is None or p50 < m:
                    probs.append(f"{cap}: held p50 {p50} ms is under the modelled {m:.0f} ms")
        low = [x for res in ai_levels.values() for xs in (res.get("overhead") or {}).values() for x in xs
               if x < -HONEST_SLACK_MS]
        if low:
            probs.append(f"{len(low)} overhead sample(s) below -{HONEST_SLACK_MS:.0f} ms (lowest {min(low):.1f} ms)")
        gates.append({"gate": "AI_RESPONDER_HONEST", "level": "after", "ok": not probs,
                      "detail": "the responder served every sample at its modelled time" if not probs
                      else "; ".join(probs)})
    f = figures or {}
    gates.append({"gate": "AI_FIGURES_UNCHANGED", "level": "after", "ok": f.get("ok") is True,
                  "detail": f.get("detail") or ("the AI deals' figures of record are byte-identical" if f.get("ok") is True
                                                else "the figures of record could not be compared")})
    return gates


def classify_ai_answer(status, body, drafted_key):
    """SAMPLE: a 200 whose own drafted flag is true. FALLBACK: a 200 that was not model-drafted (counted, never a
    sample). ERROR: anything else."""
    if status != 200:
        return "ERROR"
    return "SAMPLE" if isinstance(body, dict) and body.get(drafted_key) is True else "FALLBACK"


def compare_ai_figures(before, after, canon, reason=None):
    """{ok, detail, moved, countryLimitsMoved}: the AI deals' figures of record after the run against before it,
    byte for byte. A read that failed (after None) is never compared as unchanged. The book-wide countryLimits, which
    the classic writes may move, is compared per deal only when it alone moved, and the detail says so."""
    if after is None or before is None or set(after) != set(before or {}):
        return {"ok": False, "moved": [], "countryLimitsMoved": False,
                "detail": f"a figures read failed, never compared as unchanged: {reason or 'no snapshot'}"}
    moved, country = [], False
    for ref in sorted(before):
        b0, a0 = before[ref], after[ref]
        if canon(b0) == canon(a0):
            continue
        per_deal = {k for k in set(b0) | set(a0) if k != "countryLimits"}
        diff = sorted(k for k in per_deal if b0.get(k) != a0.get(k))
        if diff:
            moved.append({"ref": ref, "keys": diff})
        else:
            country = True
    detail = ("the AI deals' figures of record are byte-identical" if not moved
              else "moved: " + "; ".join(f"{m['ref']} {', '.join(m['keys'])}" for m in moved))
    if country:
        detail += (" (the book-wide countryLimits moved under the classic writes, so it was compared per deal only)")
    return {"ok": not moved, "moved": moved, "countryLimitsMoved": country, "detail": detail}


def ai_level_report(ai, res, external=False):
    """Per AI class and endpoint: samples, fallbacks, latency and overhead percentiles (reported)."""
    classes = {}
    for cname, c in ai["classes"].items():
        keys = [e["key"] for e in ai["endpoints"] if e["class"] == cname]
        lat = (res.get("samples") or {}).get(cname, [])
        ov = (res.get("overhead") or {}).get(cname, [])
        classes[cname] = {"samples": len(lat), "fallbacks": sum((res.get("fallbacks") or {}).get(k, 0) for k in keys),
                          "latencyMs": _pcts(lat), "overheadMs": None if external else _pcts(ov),
                          "overheadBoundMs": c["overheadBoundMs"]}
    eps = {}
    for e in ai["endpoints"]:
        lat = (res.get("byEndpoint") or {}).get(e["key"], [])
        ov = (res.get("overheadByEndpoint") or {}).get(e["key"], [])
        eps[e["key"]] = {"capability": e["capability"], "samples": len(lat),
                         "fallbacks": (res.get("fallbacks") or {}).get(e["key"], 0), "latencyMs": _pcts(lat),
                         "overheadMs": None if external else _pcts(ov),
                         "modelledMs": None if external else round(ai_modelled_ms(ai, e["capability"]), 1)}
    return {"concurrency": res.get("concurrency"), "statuses": {str(k): v for k, v in (res.get("statuses") or {}).items()},
            "connectionErrors": connection_errors(res.get("statuses") or {}), "errors": res.get("errors") or [],
            "classes": classes, "endpoints": eps}


def ai_peak_over_nominal(ai, ai_levels, percentile_=95):
    """AI peak over nominal per class, on latency (reported, never gated: responder queueing is the GPU's model)."""
    out = {}
    for cname in ai["classes"]:
        a = percentile(((ai_levels.get("nominal") or {}).get("samples") or {}).get(cname, []), percentile_)
        b = percentile(((ai_levels.get("peak") or {}).get("samples") or {}).get(cname, []), percentile_)
        out[f"{cname} p{percentile_}"] = None if not a or b is None else round(b / a, 2)
    return out


def degradation(targets, levels):
    """Peak over nominal, per class and percentile (REPORTED, not gated)."""
    out = {}
    if "nominal" not in levels or "peak" not in levels:
        return out
    for cname in targets["classes"]:
        for p in targets["percentiles"]:
            a = percentile(levels["nominal"]["samples"].get(cname, []), p)
            b = percentile(levels["peak"]["samples"].get(cname, []), p)
            out[f"{cname} p{p}"] = None if not a or b is None else round(b / a, 2)
    return out


def connection_errors(statuses):
    """Status 0: a connection error or timeout (H.call's 0), listed apart from HTTP statuses."""
    return sum(n for s, n in statuses.items() if str(s) == "0")


def endpoint_percentiles(by_endpoint):
    """Per-endpoint p50 / p90 / p95 over successful samples (reported, never gated)."""
    out = {}
    for k, s in by_endpoint.items():
        out[k] = {"samples": len(s), **{f"p{p}Ms": (None if percentile(s, p) is None else round(percentile(s, p), 1))
                                        for p in (50, 90, 95)}}
    return out


CUT_GOLDEN = os.path.join(ROOT, "scripts", "fixtures", "perf_evaluate_cut_golden.json")


def _shown(path):
    return os.path.relpath(path, ROOT) if os.path.abspath(path).startswith(ROOT + os.sep) else path


def cut_golden():
    """The week-4 cut's evaluate() output over fixed inputs, vendored so no git history is needed (a shallow CI clone
    has none). Generated once by running the cut's own evaluate() (f1cd787…:scripts/perf_load_suite.py) over each case.
    Returns (cases, None), or (None, reason) when the file cannot be read: the caller FAILS on that, never passes."""
    try:
        with open(CUT_GOLDEN, encoding="utf-8") as fh:
            g = json.load(fh)
    except (OSError, ValueError) as e:
        return None, f"{_shown(CUT_GOLDEN)} could not be read ({e})"
    cases = g.get("cases") if isinstance(g, dict) and g.get("contract") == "helix.perf.evaluate-golden/1" else None
    if not isinstance(cases, list) or not cases:
        return None, f"{_shown(CUT_GOLDEN)} holds no golden cases"
    for c in cases:
        for lvl in c["levels"].values():   # [status, count] pairs: integer statuses, as the measured run keeps them
            lvl["statuses"] = {s: n for s, n in lvl["statuses"]}
    return cases, None


def build_provenance():
    """The source tree the run was made from: its commit and whether it had uncommitted changes to tracked files
    (the jars are built from this tree). Not stated, with the reason, when git cannot say."""
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                               text=True, timeout=60)
        if head.returncode != 0 or dirty.returncode != 0:
            return {"commit": None, "dirty": None,
                    "reason": (head.stderr or dirty.stderr).strip() or "git could not read the source tree"}
        return {"commit": head.stdout.strip(), "dirty": bool(dirty.stdout.strip())}
    except (OSError, subprocess.SubprocessError) as e:
        return {"commit": None, "dirty": None, "reason": f"git could not be run ({e})"}


def provenance_line(build):
    b = build or {}
    if not b.get("commit"):
        return f"- Source tree: Not stated ({b.get('reason') or 'no build provenance recorded'})"
    return (f"- Source tree: commit `{b['commit']}`"
            + (" with uncommitted changes to tracked files (dirty)" if b.get("dirty") else " (clean)"))


# ------------------------------------------------------------------ selftest

def load_targets(path):
    """Read and validate a targets file (contract helix.perf.targets/1). Returns (targets, problems)."""
    with open(path, encoding="utf-8") as fh:
        t = json.load(fh)
    return t, validate_targets(t)


def selftest(targets_path=TARGETS):
    fails = []

    def ok(name, cond):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")
        if not cond:
            fails.append(name)

    data = list(range(1, 101))
    ok("nearest-rank p90 of 1..100 is 90, p95 is 95, p100 is 100", percentile(data, 90) == 90 and percentile(data, 95) == 95
       and percentile(data, 100) == 100)
    ok("nearest-rank on 10 samples: p90 is the 9th, p95 the 10th", percentile(list(range(10, 101, 10)), 90) == 90
       and percentile(list(range(10, 101, 10)), 95) == 100)
    ok("one sample is every percentile; none is None", percentile([7], 50) == 7 and percentile([], 90) is None)
    ok("order of the samples does not matter", percentile([5, 1, 3, 2, 4], 60) == 3)
    try:
        percentile([1], 0)
        ok("a percentile of 0 is refused", False)
    except ValueError:
        ok("a percentile of 0 is refused", True)
    with open(TARGETS, encoding="utf-8") as fh:
        shipped = json.load(fh)
    ok("the shipped targets file is valid", validate_targets(shipped) == [])
    ok("...with the three classes at 2 s / 3 s / 5 s, gated at p90 and p95",
       {k: v["boundMs"] for k, v in shipped["classes"].items()}
       == {"INTERACTIVE_READ": 2000, "TRANSACTION_WRITE": 3000, "HEAVY_COMPUTE": 5000}
       and shipped["percentiles"] == [90, 95])
    bad = json.loads(json.dumps(shipped))
    bad["contract"] = "x"
    bad["classes"]["HEAVY_COMPUTE"]["boundMs"] = 0
    bad["percentiles"] = [0]
    bad["load"]["peak"]["concurrency"] = 1
    bad["endpoints"].append({"key": "rate", "class": "NOPE", "method": "PUT", "path": "x"})
    probs = validate_targets(bad)
    for frag in ("contract", "boundMs", "percentiles", "peak.concurrency", "duplicate key", "NOPE", "method", "path"):
        ok(f"a broken targets file is refused naming '{frag}'", any(frag in p for p in probs))
    lonely = json.loads(json.dumps(shipped))
    lonely["endpoints"] = [e for e in lonely["endpoints"] if e["class"] != "TRANSACTION_WRITE"]
    ok("a class with no endpoint mapped is refused", any("TRANSACTION_WRITE has no endpoint" in p for p in validate_targets(lonely)))
    # --targets <file> (U1a): a second, temporary targets file is read through the same loader the run uses.
    import tempfile
    second = json.loads(json.dumps(shipped))
    second["classes"]["HEAVY_COMPUTE"]["boundMs"] = 7000
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(second, fh)
        tmp_targets = fh.name
    try:
        t2, p2 = load_targets(tmp_targets)
        ok("--targets: a second, temporary targets file is valid and read as written",
           p2 == [] and t2["classes"]["HEAVY_COMPUTE"]["boundMs"] == 7000)
        second["classes"]["HEAVY_COMPUTE"]["boundMs"] = 0
        with open(tmp_targets, "w", encoding="utf-8") as fh:
            json.dump(second, fh)
        ok("--targets: a broken second targets file is refused", any("boundMs" in p for p in load_targets(tmp_targets)[1]))
    finally:
        os.unlink(tmp_targets)
    if os.path.abspath(targets_path) != os.path.abspath(TARGETS):
        ok(f"--targets {targets_path} is valid", load_targets(targets_path)[1] == [])
    for port in (8080, 8093, 8101, 8110, 5173):
        try:
            refuse_reserved(port)
            ok(f"reserved port {port} refused", False)
        except RuntimeError:
            ok(f"reserved port {port} refused", True)
    ok("an ordinary port is accepted", refuse_reserved(40123) == 40123)
    t = {"classes": {"A": {"boundMs": 100}}, "percentiles": [90, 95]}
    good = {"nominal": {"samples": {"A": [10] * 95 + [200] * 5}, "statuses": {200: 100}}}
    g = evaluate(t, good, True)
    ok("gates: p90 within the bound passes, p95 at the bound passes, everything green",
       all(x["ok"] for x in g))
    slow = {"nominal": {"samples": {"A": [10] * 90 + [200] * 10}, "statuses": {200: 99, 429: 1}}}
    g = evaluate(t, slow, False)
    byname = {(x["gate"], x.get("percentile")): x for x in g}
    ok("gates: p95 over the bound fails, p90 still passes", byname[("LATENCY", 95)]["ok"] is False
       and byname[("LATENCY", 90)]["ok"] is True)
    ok("gates: a 429 is an unexpected status (never raised to pass), not a 5xx",
       byname[("NO_UNEXPECTED_STATUS", None)]["ok"] is False and byname[("NO_5XX", None)]["ok"] is True)
    ok("gates: a moved figure fails correctness", byname[("CORRECTNESS_UNDER_LOAD", None)]["ok"] is False)
    empty = {"nominal": {"samples": {}, "statuses": {}}}
    ok("gates: a class with no successful sample fails (never passes on nothing)",
       not evaluate(t, empty, True)[0]["ok"])
    five = {"nominal": {"samples": {"A": [1]}, "statuses": {200: 1, 503: 2}}}
    ok("gates: a 5xx fails NO_5XX", not next(x for x in evaluate(t, five, True) if x["gate"] == "NO_5XX")["ok"])
    d = degradation(t, {"nominal": {"samples": {"A": [10, 20]}}, "peak": {"samples": {"A": [30, 40]}}})
    ok("degradation is peak over nominal per class and percentile", d == {"A p90": 2.0, "A p95": 2.0})
    # ---- Theme S F7: the optional degradation gate
    ok("the shipped targets file carries the degradation block (p95, 2.0, 50 ms)",
       shipped.get("degradation", {}).get("percentile") == 95
       and shipped["degradation"].get("maxPeakOverNominal") == 2.0 and shipped["degradation"].get("floorMs") == 50)
    for mutate, frag in ((lambda d: d.update(maxPeakOverNominal=0.5), "maxPeakOverNominal"),
                         (lambda d: d.update(maxPeakOverNominal="2"), "maxPeakOverNominal"),
                         (lambda d: d.update(percentile=99), "gated percentiles"),
                         (lambda d: d.update(floorMs=-1), "floorMs"),
                         (lambda d: d.update(window=3), "unknown keys")):
        b2 = json.loads(json.dumps(shipped))
        mutate(b2["degradation"])
        ok(f"a degradation block is refused naming '{frag}'", any(frag in x for x in validate_targets(b2)))
    td = {"classes": {"A": {"boundMs": 1000}}, "percentiles": [90, 95],
          "degradation": {"percentile": 95, "maxPeakOverNominal": 2.0, "floorMs": 50}}

    def lv(nom, peak):
        return {"nominal": {"samples": {"A": nom}, "statuses": {200: len(nom)}},
                "peak": {"samples": {"A": peak}, "statuses": {200: len(peak)}}}
    dg = lambda levels: [x for x in evaluate(td, levels, True) if x["gate"] == "DEGRADATION"]
    ok("degradation gate: exactly 2.0x passes (at the bound)", [x["ok"] for x in dg(lv([100] * 20, [200] * 20))] == [True])
    ok("degradation gate: 2.01x fails", [x["ok"] for x in dg(lv([100] * 20, [201] * 20))] == [False])
    ok("degradation gate: the floor applies (nominal 10 ms, peak 100 ms is 100/50 = 2.0, passes)",
       [x["ok"] for x in dg(lv([10] * 20, [100] * 20))] == [True])
    ok("degradation gate: an empty peak level fails (never passes on nothing)", [x["ok"] for x in dg(lv([10] * 5, []))] == [False])
    ok("degradation gate: an empty nominal level fails", [x["ok"] for x in dg(lv([], [10] * 5))] == [False])
    base_levels = lv([100] * 20, [150] * 20)
    without = evaluate(t, base_levels, True)
    ok("no degradation block: no DEGRADATION gate, the cut's gate sequence",
       all(x["gate"] != "DEGRADATION" for x in without)
       and [x["gate"] for x in without] == ["LATENCY", "LATENCY", "NO_5XX", "NO_UNEXPECTED_STATUS", "LATENCY",
                                             "LATENCY", "NO_5XX", "NO_UNEXPECTED_STATUS", "CORRECTNESS_UNDER_LOAD"])
    golden, why = cut_golden()
    ok("the week-4 cut's evaluate() golden is readable" + (f": {why}" if why else f" ({len(golden)} cases)"),
       golden is not None)
    for c in golden or []:
        mine = evaluate(c["targets"], c["levels"], c["correctnessOk"])
        ok(f"no degradation block, '{c['name']}': the gates are byte-identical to the cut's evaluate()",
           json.dumps(mine) == json.dumps(c["gates"]))
    ok("status 0 (a connection error) is an unexpected status and counted apart",
       not next(x for x in evaluate(t, {"nominal": {"samples": {"A": [1]}, "statuses": {200: 1, 0: 1}}}, True)
                if x["gate"] == "NO_UNEXPECTED_STATUS")["ok"] and connection_errors({200: 3, 0: 2, 503: 1}) == 2)
    pe = endpoint_percentiles({"k": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]})
    ok("per-endpoint percentiles are p50 / p90 / p95 (reported)", pe == {"k": {"samples": 10, "p50Ms": 5, "p90Ms": 9,
                                                                             "p95Ms": 10}})
    b = build_provenance()
    ok("the build provenance is a 40-hex commit with a dirty flag, or Not stated with its reason",
       (isinstance(b.get("commit"), str) and len(b["commit"]) == 40 and all(ch in "0123456789abcdef" for ch in b["commit"])
        and isinstance(b.get("dirty"), bool)) or (b.get("commit") is None and bool(b.get("reason"))))
    import contextlib
    import io
    import tempfile
    with tempfile.TemporaryDirectory(prefix="perf-selftest-") as td, contextlib.redirect_stdout(io.StringIO()):
        write_report({"label": "selftest", "at": "now", "host": {"node": "n", "platform": "p", "cpus": 1},
                      "jvm": "j", "jvmFlags": [], "postgres": "pg", "postgresDurability": {}, "gatewayLimits": "g",
                      "targets": {"classes": {}}, "levels": {}, "gates": [], "degradationPeakOverNominal": {},
                      "passed": True}, td)
        with open(os.path.join(td, "report.md"), encoding="utf-8") as fh:
            md = fh.read()
        with open(os.path.join(td, "report.json"), encoding="utf-8") as fh:
            rj = json.load(fh)
    ok("every report states the source tree it measured (report.md line and report.json 'build')",
       provenance_line(b) in md.splitlines() and rj.get("build") == b)
    ai_selftest(ok, shipped, golden)
    ok("the measured cluster's extra configuration turns durable commits on",
       all(f"{k} = on" in DURABLE_CONF for k in ("fsync", "synchronous_commit", "full_page_writes")))
    print(f"\nperf_load_suite selftest: {'PASS' if not fails else 'FAIL'} ({len(fails)} failed)")
    return 0 if not fails else 1


def _strip_ai(t):
    return {k: v for k, v in t.items() if k != "ai"}


def ai_selftest(ok, shipped, golden):
    """U5 lane c: the AI lane's pure parts, the responder's pure parts and its live mini check (no stack)."""
    import re
    import urllib.request
    # ---- the targets' ai block
    ok("AI lane: the shipped targets file carries an `ai` block, and it is valid",
       isinstance(shipped.get("ai"), dict) and _validate_ai(shipped["ai"], shipped) == [])
    ok("AI lane: the block stripped, validate_targets gives the cut's answer on the shipped file (no problem)",
       validate_targets(_strip_ai(shipped)) == [])
    brk = json.loads(json.dumps(shipped))
    brk["contract"] = "x"
    brk["classes"]["HEAVY_COMPUTE"]["boundMs"] = 0
    ok("AI lane: on a broken top-level document the problems are the same with the block or without it",
       validate_targets(brk) == validate_targets(_strip_ai(brk)) and validate_targets(brk) != [])
    a0 = shipped["ai"]

    def refused(name, mutate, frag):
        t2 = json.loads(json.dumps(shipped))
        mutate(t2, t2["ai"])
        probs = validate_targets(t2)
        ok(f"AI lane: {name} is refused naming '{frag}'", any(frag in x for x in probs))
    refused("an unknown key in the block", lambda t, a: a.update(window=1), "ai has unknown keys")
    refused("an unknown key in the responder", lambda t, a: a["responder"].update(seed=3), "ai.responder has unknown keys")
    refused("an unknown key in a class", lambda t, a: a["classes"]["AI_DRAFT"].update(boundMs=1), "ai.classes.AI_DRAFT has unknown keys")
    refused("an unknown key in an endpoint", lambda t, a: a["endpoints"][0].update(timeout=1), "has unknown keys ['timeout']")
    refused("a zero tokensPerSecond", lambda t, a: a["responder"].update(tokensPerSecond=0), "tokensPerSecond")
    refused("a zero slots", lambda t, a: a["responder"].update(slots=0), "slots must be")
    refused("a zero completion length", lambda t, a: a["responder"]["completionTokens"].update(default=0),
            "completionTokens.default must be a positive")
    refused("a completion length above 1024", lambda t, a: a["responder"]["completionTokens"].update(copilot=1025),
            "completionTokens.copilot is above 1024")
    refused("a jitterPct other than 0", lambda t, a: a["responder"].update(jitterPct=5), "jitterPct must be 0")
    refused("a modelled call not 1000 ms under llmTimeoutMs", lambda t, a: a.update(llmTimeoutMs=6000),
            "not at least 1000 ms under ai.llmTimeoutMs")
    refused("peak AI concurrency above the responder's slots", lambda t, a: a["load"]["peak"].update(concurrency=9),
            "is above ai.responder.slots")
    refused("AI peak below nominal", lambda t, a: a["load"]["nominal"].update(concurrency=7),
            "ai.load.peak.concurrency must be at least")
    refused("an AI class named like a top-level class",
            lambda t, a: a["classes"].update(HEAVY_COMPUTE=a["classes"].pop("AI_COPILOT")) or
            a["endpoints"][3].update({"class": "HEAVY_COMPUTE"}), "has the name of a top-level class")
    refused("an AI endpoint key equal to a classic one", lambda t, a: a["endpoints"][0].update(key="rate"), "duplicate key rate")
    refused("two AI endpoints with one key", lambda t, a: a["endpoints"][1].update(key="rag"), "duplicate key rag")
    refused("an endpoint class that is not an AI class", lambda t, a: a["endpoints"][0].update({"class": "NOPE"}),
            "class NOPE is not an ai class")
    refused("an AI class with no endpoint", lambda t, a: a["classes"].update(AI_SPARE={"overheadBoundMs": 1}),
            "ai class AI_SPARE has no endpoint")
    refused("a method other than GET / POST", lambda t, a: a["endpoints"][0].update(method="PUT"), "method must be GET or POST")
    refused("a path not starting with /", lambda t, a: a["endpoints"][0].update(path="risk"), "path must start with /")
    refused("a blank capability", lambda t, a: a["endpoints"][0].update(capability=" "), "capability must be a non-blank")
    refused("a blank drafted key", lambda t, a: a["endpoints"][0].update(drafted=""), "drafted must be a non-blank")
    refused("a service outside {copilot}", lambda t, a: a.update(services=["copilot", "autoscoring"]),
            "ai.services may name only")
    # ---- evaluate() is untouched by the block
    lv_shipped = {"nominal": {"samples": {c: [100, 200, 300] for c in shipped["classes"]}, "statuses": {200: 9, 503: 1}},
                  "peak": {"samples": {c: [150, 250] for c in shipped["classes"]}, "statuses": {200: 6}}}
    ok("AI lane: evaluate() on the shipped targets is byte-identical with the `ai` block present or stripped",
       json.dumps(evaluate(shipped, lv_shipped, True)) == json.dumps(evaluate(_strip_ai(shipped), lv_shipped, True)))
    for c in golden or []:
        t3 = json.loads(json.dumps(c["targets"]))
        t3["ai"] = a0
        ok(f"AI lane: golden '{c['name']}' with an `ai` block added: evaluate() still equals the cut's",
           json.dumps(evaluate(t3, c["levels"], c["correctnessOk"])) == json.dumps(c["gates"]))
    # ---- the report's shape
    cut_keys = ["label", "build", "at", "host", "jvm", "jvmFlags", "postgres", "postgresDurability", "database",
                "services", "gatewayLimits", "targets", "levels", "gates", "degradationPeakOverNominal", "correctness",
                "passed"]
    meta = {"build": {"commit": None, "dirty": None, "reason": "selftest"}, "at": "t", "host": {"node": "n"},
            "jvm": "j", "postgres": "16", "postgresDurability": {"fsync": "on"}, "database": None, "services": SERVICES}
    fl = {n: {"concurrency": 1, "durationSeconds": 10, "warmupSeconds": 0, "statuses": {200: 3}, "errors": [],
              "byEndpoint": {"rate": [1, 2, 3]}, "samples": {c: [1, 2, 3] for c in shipped["classes"]}}
          for n in ("nominal", "peak")}
    g0 = evaluate(_strip_ai(shipped), fl, True)
    r_with = build_report(meta, shipped, fl, g0, {"ok": True, "fixtures": 1, "moved": []})
    r_without = build_report(meta, _strip_ai(shipped), fl, g0, {"ok": True, "fixtures": 1, "moved": []})
    ok("AI lane: without --ai the report has the cut's top-level keys, gate list and an ai-free targets copy, with "
       "or without the block in the targets", list(r_with) == cut_keys and json.dumps(r_with) == json.dumps(r_without)
       and "ai" not in r_with["targets"] and [g["gate"] for g in r_with["gates"]] == [g["gate"] for g in g0])
    r_ai = build_report(meta, shipped, fl, g0 + [{"gate": "AI_NO_5XX", "level": "nominal", "ok": False, "detail": "x"}],
                        {"ok": True, "fixtures": 1, "moved": []}, {"mode": "responder"})
    ok("AI lane: with --ai the report adds only the `ai` key, and `passed` covers its gates",
       [k for k in r_ai if k not in cut_keys] == ["ai"] and set(cut_keys) <= set(r_ai) and r_ai["passed"] is False)
    # ---- answer classification and the gates
    ok("AI lane: a 200 with its drafted flag true is a SAMPLE, a 200 without it a FALLBACK, anything else an ERROR",
       classify_ai_answer(200, {"llmDrafted": True}, "llmDrafted") == "SAMPLE"
       and classify_ai_answer(200, {"llmDrafted": False}, "llmDrafted") == "FALLBACK"
       and classify_ai_answer(200, {}, "llmDrafted") == "FALLBACK"
       and classify_ai_answer(200, {"llmDrafted": "true"}, "llmDrafted") == "FALLBACK"
       and classify_ai_answer(502, {"llmDrafted": True}, "llmDrafted") == "ERROR")
    ai = {"responder": {"ttftMs": 100, "tokensPerSecond": 10, "completionTokens": {"default": 10}, "slots": 4,
                        "label": "perf-responder"},
          "classes": {"AI_DRAFT": {"overheadBoundMs": 100}},
          "endpoints": [{"key": "rag", "class": "AI_DRAFT", "capability": "rag-narrative", "drafted": "llmDrafted"}]}
    m = ai_modelled_ms(ai, "rag-narrative")   # 100 + 10 x 1000 / 10 = 1100

    def lv(ov, fallbacks=0, statuses=None):
        return {"nominal": {"samples": {"AI_DRAFT": [m + x for x in ov]}, "overhead": {"AI_DRAFT": list(ov)},
                            "byEndpoint": {"rag": [m + x for x in ov]}, "fallbacks": {"rag": fallbacks},
                            "statuses": statuses or {200: len(ov) + fallbacks}}}
    good_ledger = {"rag-narrative": {"readable": True, "answered": 10, "outcomes": {"ANSWERED": 10}}}
    stats = {"capabilities": {"rag-narrative": {"calls": 10, "heldMs": {"p50": m + 2}}}}
    figs = {"ok": True, "detail": "same"}
    G = lambda *a, **k: {(x["gate"], x.get("percentile")): x for x in ai_gates(*a, **k)}
    g = G(ai, lv([100] * 10), good_ledger, stats, figs, (90, 95))
    ok("ai_gates: overhead exactly at the bound passes, and every gate is green", all(x["ok"] for x in g.values())
       and ("AI_LATENCY", 95) in g and ("AI_RESPONDER_HONEST", None) in g)
    g = G(ai, lv([100] * 9 + [101]), good_ledger, stats, figs, (90, 95))
    ok("ai_gates: 1 ms over the bound fails AI_LATENCY p95", g[("AI_LATENCY", 95)]["ok"] is False
       and g[("AI_LATENCY", 90)]["ok"] is True)
    g = G(ai, lv([10] * 3, fallbacks=1), good_ledger, stats, figs)
    ok("ai_gates: a fallback fails AI_MODEL_DRAFTED", g[("AI_MODEL_DRAFTED", None)]["ok"] is False)
    rag = {"key": "rag", "class": "AI_DRAFT"}

    def fresh():
        return {"samples": {"AI_DRAFT": []}, "overhead": {"AI_DRAFT": []}, "byEndpoint": {"rag": []},
                "overheadByEndpoint": {"rag": []}, "fallbacks": {"rag": 0}, "statuses": {}, "errors": []}
    acc = fresh()
    record_ai_answer(acc, rag, "SAMPLE", 200, {"llmDrafted": True}, 400.0, 300.0, False, "a")
    record_ai_answer(acc, rag, "FALLBACK", 200, {"llmDrafted": False}, 20.0, 300.0, False, "a")
    ok("record_ai_answer (the measured loop's own accounting): a FALLBACK 200 is counted and never a sample",
       acc["fallbacks"]["rag"] == 1 and len(acc["samples"]["AI_DRAFT"]) == len(acc["overhead"]["AI_DRAFT"])
       == len(acc["byEndpoint"]["rag"]) == 1 and acc["overhead"]["AI_DRAFT"] == [100.0] and acc["statuses"] == {200: 2})
    acc = fresh()
    record_ai_answer(acc, rag, "SAMPLE", 200, {"llmDrafted": True}, 400.0, 300.0, True, "a")
    record_ai_answer(acc, rag, "ERROR", 502, {"message": "m"}, 5.0, 300.0, True, "a")
    ok("record_ai_answer: in external mode a SAMPLE records no overhead; an ERROR is an error, never a sample",
       acc["overhead"]["AI_DRAFT"] == [] and len(acc["samples"]["AI_DRAFT"]) == 1 and acc["statuses"] == {200: 1, 502: 1}
       and acc["errors"] == [{"endpoint": "rag", "status": 502, "actor": "a", "message": "m"}])
    g = G(ai, lv([]), {"rag-narrative": {"readable": True, "answered": 0, "outcomes": {}}}, stats, figs)
    ok("ai_gates: an AI class with no sample fails AI_LATENCY and AI_MODEL_DRAFTED (never passes on nothing)",
       g[("AI_LATENCY", 90)]["ok"] is False and g[("AI_MODEL_DRAFTED", None)]["ok"] is False)
    g = G(ai, lv([10, -6]), good_ledger, stats, figs)
    ok("ai_gates: an overhead sample below -5 ms fails AI_RESPONDER_HONEST", g[("AI_RESPONDER_HONEST", None)]["ok"] is False)
    g = G(ai, lv([10, -5]), good_ledger, stats, figs)
    ok("ai_gates: an overhead of exactly -5 ms is still honest", g[("AI_RESPONDER_HONEST", None)]["ok"] is True)
    g = G(ai, lv([10] * 3), good_ledger, {"capabilities": {"rag-narrative": {"calls": 10, "heldMs": {"p50": m - 1}}}}, figs)
    ok("ai_gates: a responder held p50 under the modelled time fails AI_RESPONDER_HONEST",
       g[("AI_RESPONDER_HONEST", None)]["ok"] is False)
    g = G(ai, lv([10] * 3), good_ledger, {"capabilities": {"rag-narrative": {"calls": 2, "heldMs": {"p50": m}}}}, figs)
    ok("ai_gates: fewer responder calls than samples (a misread capability) fails AI_RESPONDER_HONEST",
       g[("AI_RESPONDER_HONEST", None)]["ok"] is False)
    g = G(ai, lv([10] * 11), good_ledger, {"capabilities": {"rag-narrative": {"calls": 11, "heldMs": {"p50": m}}}}, figs)
    ok("ai_gates: a short ledger (10 answered rows for 11 samples) fails AI_LEDGER", g[("AI_LEDGER", None)]["ok"] is False)
    g = G(ai, lv([10] * 3), {"rag-narrative": {"readable": True, "answered": 10, "outcomes": {"ANSWERED": 10,
                                                                                            "QUARANTINED": 1}}},
          stats, figs)
    ok("ai_gates: a QUARANTINED row in the window fails AI_LEDGER", g[("AI_LEDGER", None)]["ok"] is False)
    g = G(ai, lv([10] * 3), {"rag-narrative": {"readable": False, "reason": "502"}}, stats, figs)
    ok("ai_gates: an unreadable ledger fails AI_LEDGER", g[("AI_LEDGER", None)]["ok"] is False)
    g = G(ai, lv([10] * 3, statuses={200: 3, 502: 1, 0: 1}), good_ledger, stats, figs)
    ok("ai_gates: a 5xx fails AI_NO_5XX, a status 0 fails AI_NO_UNEXPECTED_STATUS",
       g[("AI_NO_5XX", None)]["ok"] is False and g[("AI_NO_UNEXPECTED_STATUS", None)]["ok"] is False)
    canon = lambda o: json.dumps(o, sort_keys=True)
    before = {"P-1": {"rating": "a", "countryLimits": "c"}, "P-2": {"rating": "b", "countryLimits": "c"}}
    moved = compare_ai_figures(before, {"P-1": {"rating": "a", "countryLimits": "c"},
                                        "P-2": {"rating": "B", "countryLimits": "c"}}, canon)
    g = G(ai, lv([10] * 3), good_ledger, stats, moved)
    ok("ai_gates: a moved figure fails AI_FIGURES_UNCHANGED, naming the deal and the key",
       g[("AI_FIGURES_UNCHANGED", None)]["ok"] is False and "P-2 rating" in g[("AI_FIGURES_UNCHANGED", None)]["detail"])
    unread = compare_ai_figures(before, None, canon, reason="risk read of P-1 failed: 0")
    g = G(ai, lv([10] * 3), good_ledger, stats, unread)
    ok("ai_gates: an unreadable figures read fails AI_FIGURES_UNCHANGED (never compared as unchanged)",
       g[("AI_FIGURES_UNCHANGED", None)]["ok"] is False and "never compared" in g[("AI_FIGURES_UNCHANGED", None)]["detail"])
    g = G(ai, lv([10] * 3), good_ledger, stats, None)
    ok("ai_gates: no figures comparison at all fails AI_FIGURES_UNCHANGED", g[("AI_FIGURES_UNCHANGED", None)]["ok"] is False)
    country = compare_ai_figures(before, {"P-1": {"rating": "a", "countryLimits": "d"},
                                          "P-2": {"rating": "b", "countryLimits": "d"}}, canon)
    ok("compare_ai_figures: the book-wide countryLimits alone moving is compared per deal, and said so",
       country["ok"] is True and country["countryLimitsMoved"] is True and "per deal only" in country["detail"])
    ok("compare_ai_figures: identical snapshots are unchanged",
       compare_ai_figures(before, json.loads(json.dumps(before)), canon)["ok"] is True)
    # ---- the ledger summary
    t0 = datetime.datetime(2026, 1, 1, 10, 0, tzinfo=datetime.timezone.utc)
    t1 = datetime.datetime(2026, 1, 1, 10, 5, tzinfo=datetime.timezone.utc)
    rows = [{"occurredAt": "2026-01-01T10:01:00Z", "outcome": "ANSWERED", "modelCall": True, "latencyMs": 900,
             "promptTokens": 40, "completionTokens": 120, "modelLabel": "perf-responder",
             "model": "vendor-model-name-xyz", "error": "secret-error-text", "subjectRef": "P-SECRET"},
            {"occurredAt": "2026-01-01T10:02:00.123456Z", "outcome": "ABSTAINED", "modelCall": False, "latencyMs": 0},
            {"occurredAt": "2026-01-01T09:59:59Z", "outcome": "FAILED", "modelCall": True},
            {"occurredAt": "2026-01-01T10:05:01Z", "outcome": "QUARANTINED", "modelCall": True}]
    L = ledger_summary(rows, t0, t1)
    ok("ledger_summary: only rows inside [run start, run end] (UTC) count; answered = modelCall and ANSWERED",
       L["rows"] == 2 and L["answered"] == 1 and L["outcomes"] == {"ABSTAINED": 1, "ANSWERED": 1})
    dumped = json.dumps(L)
    ok("ledger_summary: copies no row (no provider model identifier, error text or subject reference)",
       "vendor-model-name-xyz" not in dumped and "secret-error-text" not in dumped and "P-SECRET" not in dumped
       and L["modelLabels"] == ["perf-responder"])
    # ---- the external-model mode
    g = ai_gates(ai, lv([10] * 3), good_ledger, None, figs, (90, 95), external=True)
    lat = [x for x in g if x["gate"] == "AI_LATENCY"]
    ok("external mode: AI_LATENCY is NOT_ASSESSED with its reason (ok true, status named), AI_RESPONDER_HONEST absent",
       lat and all(x["ok"] is True and x.get("status") == "NOT_ASSESSED" and EXTERNAL_LATENCY in x["detail"] for x in lat)
       and all(x["gate"] != "AI_RESPONDER_HONEST" for x in g))
    ok("external mode: AI_MODEL_DRAFTED, AI_LEDGER and AI_FIGURES_UNCHANGED stay gated",
       {x["gate"] for x in g} >= {"AI_MODEL_DRAFTED", "AI_LEDGER", "AI_FIGURES_UNCHANGED", "AI_NO_5XX"}
       and not next(x for x in ai_gates(ai, lv([10], fallbacks=1), good_ledger, None, figs, external=True)
                    if x["gate"] == "AI_MODEL_DRAFTED")["ok"])
    for url, host, label, frag in (("https://llm.vendor.example/v1", "llm.bank.internal", "lbl", "neither loopback"),
                                   ("https://u:p@llm.bank.internal/v1", "llm.bank.internal", "lbl", "userinfo"),
                                   ("https://llm.bank.internal/v1?x=1", "llm.bank.internal", "lbl", "query"),
                                   ("https://llm.bank.internal/v1#f", "llm.bank.internal", "lbl", "fragment"),
                                   ("https://llm.bank.internal/v1", "llm.bank.internal", None, "--model-label"),
                                   ("ftp://llm.bank.internal/v1", "llm.bank.internal", "lbl", "http(s)")):
        ok(f"external mode: refused before boot naming '{frag}'",
           any(frag in x for x in external_model_problems(url, host, label)))
    ok("external mode: an internal host named by --model-egress-host, or loopback, is accepted",
       external_model_problems("https://LLM.bank.internal/v1", "llm.bank.internal", "gpu-a") == []
       and external_model_problems("http://127.0.0.1:9/v1", None, "gpu-a") == [])
    shipped_text = json.dumps(shipped)
    for nm, frag in (("gpu-a", "--model-name"), ("gpu", "--model-name"), ("ai", "targets file")):
        ok(f"external mode: --model-name {nm!r} (bound to land in the report) is refused before boot",
           any(frag in x for x in external_model_problems("http://127.0.0.1:9/v1", None, "gpu-a", name=nm,
                                                          targets_text=shipped_text)))
    ok("external mode: a --model-name the report does not carry is accepted",
       external_model_problems("http://127.0.0.1:9/v1", None, "gpu-a", name="qx7-served-model",
                               targets_text=shipped_text) == [])
    ok("external mode: a --model-ca-bundle that is not a readable file is refused before boot",
       any("--model-ca-bundle" in x for x in external_model_problems("https://llm.bank.internal/v1", "llm.bank.internal",
                                                                    "gpu-a", ca_bundle="/nonexistent/ca.pem"))
       and external_model_problems("https://llm.bank.internal/v1", "llm.bank.internal", "gpu-a",
                                   ca_bundle=os.path.abspath(__file__)) == [])
    _a = argparse.Namespace(model_base_url="https://llm.bank.internal/v1", model_label="gpu-a", model_name=None,
                            model_egress_host="llm.bank.internal", model_ca_bundle=None)
    _without = external_llm_env(_a, {"llmTimeoutMs": 20000})
    _a.model_ca_bundle = "ca.pem"
    _with = external_llm_env(_a, {"llmTimeoutMs": 20000})
    ok("external mode: the CA bundle reaches the stack as HELIX_LLM_CA_BUNDLE (absolute), and nothing without it",
       "HELIX_LLM_CA_BUNDLE" not in _without and _with.get("HELIX_LLM_CA_BUNDLE") == os.path.abspath("ca.pem")
       and _with["HELIX_LLM_EGRESS_ALLOWED_HOSTS"] == ",".join(list(LOOPBACK) + ["llm.bank.internal"]))
    ok("external mode: a loopback server with no --model-egress-host gets the loopback list (no crash on None)",
       external_egress_hosts(None) == list(LOOPBACK) and external_egress_hosts("") == list(LOOPBACK)
       and external_egress_hosts(" LLM.bank.internal ") == list(LOOPBACK) + ["llm.bank.internal"])
    ext_part = {"mode": "external", "profile": {"label": "gpu-a"},
                "ledger": {"rag-narrative": {"readable": True, **ledger_summary(rows, t0, t1)}}}
    rep = build_report(meta, shipped, fl, g0 + g, {"ok": True, "fixtures": 1, "moved": []}, ext_part)
    ok("external mode: the report never contains the server's model name, even when a ledger row's `model` carries it",
       "vendor-model-name-xyz" not in json.dumps(rep, default=str)
       and "vendor-model-name-xyz" not in "\n".join(ai_report_lines(rep["ai"])))
    ok("AI lane: {ref} is substituted in the path and in every string value of the body",
       ai_request({"method": "POST", "path": "/x/{ref}/y", "actor": "a",
                   "body": {"reference": "{ref}", "n": 1, "list": ["{ref}"]}}, "P-9")
       == ("POST", "/x/P-9/y", {"reference": "P-9", "n": 1, "list": ["P-9"]}, "a"))
    # ---- the responder's pure parts
    import perf_llm_responder as R
    ok("responder: the reserved ports are the load suite's own", R.RESERVED == RESERVED)
    p = {"ttftMs": 300, "tokensPerSecond": 40, "completionTokens": {"default": 120, "commentary": 200}}
    ok("responder: modelled time is ttft + tokens x 1000 / tokens per second, per capability with a default",
       R.modelled_ms(p, "commentary") == 5300.0 and R.modelled_ms(p, "rag-narrative") == 3300.0
       and R.modelled_ms(p, "commentary", 40) == 1300.0)
    ok("responder: the suite's modelled time is the responder's", all(
        ai_modelled_ms(a0, cap) == R.modelled_ms(a0["responder"], cap, 1024)
        for cap in ("rag-narrative", "commentary", "translation", "copilot", "prose")))
    ok("responder: the answer's length is min(completionTokens, max_tokens)",
       R.completion_length(p, "commentary", 50) == 50 and R.completion_length(p, "commentary", 4096) == 200
       and R.completion_length(p, "x", None) == 120)
    ok("responder: deterministic content (same capability and length, same bytes)",
       R.content("copilot", 300) == R.content("copilot", 300) and R.content("copilot", 5) != R.content("rag-narrative", 5))
    digit, url = re.compile(r"\d"), re.compile(r"(?i)(https?:|www\.|://|\.(com|org|net|io)\b)")
    import _ai_safety_harness as HS
    worst = None
    for cap in ("rag-narrative", "commentary", "translation", "copilot", "prose", "doc-extract"):
        for n in range(0, 1025):
            c = R.content(cap, n)
            if digit.search(c) or url.search(c) or HS.DIRECTIVE_HINT.search(c) or "ABSTAIN(" in c:
                worst = (cap, n)
                break
        if worst:
            break
    ok("responder: no digit, URL, ABSTAIN( or DIRECTIVE_HINT substring in any answer up to 1024 words"
       + (f" (first hit {worst})" if worst else ""), worst is None)
    ok("responder: the word list itself holds no DIRECTIVE_HINT substring and no digit",
       not any(HS.DIRECTIVE_HINT.search(w) or digit.search(w) for w in R.WORDS + (R.LEAD,)))
    ok("responder: the token estimate is ceil(characters / 4)",
       R.token_estimate(0) == 0 and R.token_estimate(1) == 1 and R.token_estimate(8) == 2 and R.token_estimate(9) == 3)
    for port in (8080, 8093, 8101, 8110, 5173):
        try:
            R.check_port(port)
            ok(f"responder: reserved port {port} refused", False)
        except RuntimeError:
            ok(f"responder: reserved port {port} refused", True)
    for host in ("0.0.0.0", "::", "localhost", "10.0.0.1"):
        try:
            R.start({}, host=host)
            ok(f"responder: a non-loopback bind ({host}) refused", False)
        except RuntimeError:
            ok(f"responder: a non-loopback bind ({host}) refused", True)
    # ---- the live mini check (still no stack): ttft 20 ms, one slot
    srv, port = R.start({"ttftMs": 20, "tokensPerSecond": 1000000, "completionTokens": {"default": 3}, "slots": 1,
                         "label": "perf-mini"})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{port}"

    def post(body, path="/v1/chat/completions"):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            with op.open(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")
    msg = lambda cap: {"messages": [{"role": "system", "content": f"rules capability={cap}"},
                                    {"role": "user", "content": "case data"}], "max_tokens": 1024}
    try:
        refuse_reserved(port)
        st, b = post(msg("rag-narrative"))
        ch = ((b or {}).get("choices") or [{}])[0]
        ok("live: a chat completion answers in the OpenAI shape with model == the label",
           st == 200 and b.get("model") == "perf-mini" and ch.get("finish_reason") == "stop"
           and ch.get("message", {}).get("content", "").startswith(R.LEAD) and b.get("usage", {}).get("completion_tokens"))
        held1 = srv.stats.snapshot()["capabilities"].get("rag-narrative", {}).get("heldMinMs") or 0
        ok(f"live: the held time is at least the 20 ms ttft ({held1} ms)", held1 >= 20)
        # One slot, a 300 ms call: the queued request is held for its own 300 ms plus the first one's remainder, so
        # the longer of the two held times is near 600 ms when the slot serialises and near 300 ms when it does not.
        # The arrival gap between the two threads (milliseconds) cannot bridge that, loaded host or not.
        srv2, port2 = R.start({"ttftMs": 300, "tokensPerSecond": 1000000, "completionTokens": {"default": 3},
                               "slots": 1, "label": "perf-mini"})
        try:
            base2 = f"http://127.0.0.1:{port2}"
            res = []

            def post2():
                req = urllib.request.Request(base2 + "/v1/chat/completions", data=json.dumps(msg("copilot")).encode(),
                                             method="POST")
                req.add_header("Content-Type", "application/json")
                with op.open(req, timeout=10) as r:
                    res.append(r.status)
            ths = [threading.Thread(target=post2) for _ in range(2)]
            for th in ths:
                th.start()
            for th in ths:
                th.join()
            cp = srv2.stats.snapshot()["capabilities"].get("copilot", {})
            longest = (cp.get("heldMs") or {}).get("p95") or 0
            ok(f"live: two concurrent requests on one slot are served one after the other (the queued one held "
               f"{longest} ms >= 500 for a 300 ms call)", res == [200, 200] and cp.get("calls") == 2
               and longest >= 500 and (cp.get("heldMinMs") or 0) >= 300)
        finally:
            R.stop(srv2)
        st, b = post(dict(msg("copilot"), stream=True))
        ok("live: stream true is 400 with one plain sentence", st == 400 and "Streaming is not served" in str(b))
        st, b = post(dict(msg("copilot"), tools=[{"type": "function"}]))
        ok("live: a tools request in profile prose is 400", st == 400)
        st, b = post({"messages": [{"role": "system", "content": "s"}]})
        ok("live: no user message is 400", st == 400)
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.putrequest("POST", "/chat/completions")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        data = json.dumps(msg("translation")).encode()
        for i in range(0, len(data), 17):
            part = data[i:i + 17]
            conn.send(f"{len(part):x}\r\n".encode() + part + b"\r\n")
        conn.send(b"0\r\n\r\n")
        rr = conn.getresponse()
        cb = json.loads(rr.read().decode())
        conn.close()
        ok("live: a chunked request body is read", rr.status == 200 and cb.get("model") == "perf-mini")
        st, sb = op.open(base + "/stats", timeout=10).status, json.loads(op.open(base + "/stats", timeout=10).read())
        ok("live: /stats counts every call and every refusal",
           sb["calls"] == 2 and set(sb["capabilities"]) == {"rag-narrative", "translation"}
           and sb["refusals"] == {"NO_USER_MESSAGE": 1, "STREAM": 1, "TOOLS": 1} and "SYNTHETIC" in sb["label"])
        mini = {"responder": {"ttftMs": 20, "tokensPerSecond": 1000000, "completionTokens": {"default": 3}},
                "classes": {"AI_DRAFT": {"overheadBoundMs": 1000}},
                "endpoints": [{"key": "rag", "class": "AI_DRAFT", "capability": "rag-narrative", "drafted": "d"}]}
        mm = ai_modelled_ms(mini, "rag-narrative")
        lv1 = {"nominal": {"samples": {"AI_DRAFT": [held1]}, "overhead": {"AI_DRAFT": [held1 - mm]},
                           "byEndpoint": {"rag": [held1]}, "fallbacks": {"rag": 0}, "statuses": {200: 1}}}
        hon = next(x for x in ai_gates(mini, lv1, {"rag-narrative": {"readable": True, "answered": 1, "outcomes": {}}},
                                       srv.stats.snapshot(), figs) if x["gate"] == "AI_RESPONDER_HONEST")
        ok(f"live: AI_RESPONDER_HONEST holds on the live responder's own stats ({hon['detail']})", hon["ok"])
        st, _ = post({}, "/stats/reset")
        ok("live: /stats/reset clears the stats", st == 200 and srv.stats.snapshot()["calls"] == 0)
        srv3, port3 = R.start({"ttftMs": 20, "tokensPerSecond": 1000000, "completionTokens": {"default": 3},
                               "slots": 1, "label": "perf-mini"}, kind="autoscoring")
        try:
            base3 = f"http://127.0.0.1:{port3}"

            def post3(body):
                req = urllib.request.Request(base3 + "/v1/chat/completions", data=json.dumps(body).encode(),
                                             method="POST")
                req.add_header("Content-Type", "application/json")
                with op.open(req, timeout=10) as r:
                    return r.status, json.loads(r.read().decode())
            tool = lambda params: [{"type": "function", "function": {"name": "submit_assessment",
                                                                      "parameters": params}}]
            call_b = {"messages": [{"role": "system", "content": "assess one parameter"},
                                   {"role": "user", "content": "Parameter: Management experience (MANAGEMENT_EXPERIENCE)"}],
                      "tools": tool({"type": "object", "required": ["recommended_option"]}), "max_tokens": 64}
            st, b = post3(call_b)
            ch = ((b or {}).get("choices") or [{}])[0]
            calls = (ch.get("message") or {}).get("tool_calls") or []
            args_ = json.loads(((calls[0] if calls else {}).get("function") or {}).get("arguments") or "{}")
            ok("live autoscoring: a Call B tools request gets the fixture's scripted tool call, model == the label",
               st == 200 and b.get("model") == "perf-mini" and len(calls) == 1
               and args_.get("recommended_option") == "B" and (b.get("usage") or {}).get("completion_tokens"))
            call_a = {"messages": [{"role": "system", "content": "extract"},
                                   {"role": "user", "content": "--- PAGE 1 ---\nThe managing director has led the "
                                    "company through two full industry cycles with steady results."}],
                      "tools": tool({"type": "object", "required": ["items"], "properties": {"items": {}}})}
            st, b = post3(call_a)
            calls = (((b or {}).get("choices") or [{}])[0].get("message") or {}).get("tool_calls") or []
            items = json.loads(((calls[0] if calls else {}).get("function") or {}).get("arguments") or "{}").get("items")
            ok("live autoscoring: a Call A extraction request gets one sentence-level item, quoted verbatim",
               st == 200 and isinstance(items, list) and len(items) == 1
               and "two full industry cycles" in json.dumps(items))
            unknown = dict(call_b, messages=[{"role": "user", "content": "Parameter: Unknown (NOT_A_CODE)"}])
            st, b = post3(unknown)
            msg_ = (((b or {}).get("choices") or [{}])[0].get("message") or {})
            ok("live autoscoring: a code the fixture cannot answer gets prose and no tool call",
               st == 200 and not msg_.get("tool_calls") and msg_.get("content"))
            snap = srv3.stats.snapshot()
            au = snap["capabilities"].get("autoscoring") or {}
            ok("live autoscoring: every call is counted under capability autoscoring, held at least the 20 ms ttft",
               snap["calls"] == 3 and au.get("calls") == 3 and (au.get("heldMinMs") or 0) >= 20
               and set(snap["capabilities"]) == {"autoscoring"})
        finally:
            R.stop(srv3)
    finally:
        R.stop(srv)


# ------------------------------------------------------------------ the measured run

GATEWAY_LIMITS = ("the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and route); "
                  "virtual users rotate over distinct principals")


def build_report(meta, targets, levels, gates, correctness, ai_part=None):
    """The report of a measured run, as a pure function of what was measured (the selftest calls it on a fixed fake
    run). Without the AI lane it has the cut's top-level keys and a `targets` copy with no `ai` key, whether or not
    the targets file carries the block; with the AI lane it adds only the `ai` key."""
    report = {
        "label": LABEL, "build": meta.get("build"), "at": meta.get("at"), "host": meta.get("host"),
        "jvm": meta.get("jvm"), "jvmFlags": JVM_FLAGS, "postgres": meta.get("postgres"),
        "postgresDurability": meta.get("postgresDurability"), "database": meta.get("database"),
        "services": meta.get("services"), "gatewayLimits": GATEWAY_LIMITS,
        "targets": targets if ai_part is not None else {k: v for k, v in targets.items() if k != "ai"},
        "levels": {n: {"concurrency": r["concurrency"], "durationSeconds": r["durationSeconds"],
                       "warmupSeconds": r["warmupSeconds"], "statuses": {str(k): v for k, v in r["statuses"].items()},
                       "errors": r["errors"], "connectionErrors": connection_errors(r["statuses"]),
                       "endpoints": endpoint_percentiles(r["byEndpoint"]),
                       "classes": {c: {"samples": len(s), "throughputPerSecond": round(len(s) / r["durationSeconds"], 2),
                                       **{f"p{p}Ms": (None if percentile(s, p) is None else round(percentile(s, p), 1))
                                          for p in [50] + targets["percentiles"]},
                                       "maxMs": round(max(s), 1) if s else None}
                                   for c, s in r["samples"].items()}}
                   for n, r in levels.items()},
        "gates": gates, "degradationPeakOverNominal": degradation(targets, levels),
        "correctness": correctness,
    }
    if ai_part is not None:
        report["ai"] = ai_part
    report["passed"] = all(g["ok"] for g in gates)
    return report


LOOPBACK = ("localhost", "127.0.0.1", "::1")


def external_egress_hosts(egress_host):
    """The stack's LLM egress list in external mode: loopback, plus --model-egress-host when one was given (a loopback
    base URL needs none)."""
    extra = (egress_host or "").strip().lower()
    return list(LOOPBACK) + ([extra] if extra and extra not in LOOPBACK else [])


def external_model_problems(url, egress_host, label, name=None, targets_text=None, ca_bundle=None):
    """Refusals of --model-base-url before anything boots (empty list = usable). A --model-name the report is bound
    to carry (equal to, inside or containing the label, or anywhere in the targets text the report copies) is refused
    here, not after a 20-minute run; a --model-ca-bundle must be a readable file."""
    import re
    import urllib.parse
    out = []
    if not label or not re.match(LABEL_PATTERN, label):
        out.append("--model-label is required and must match " + LABEL_PATTERN)
    nm = (name or "").strip()
    if nm:
        lo, lb = nm.lower(), (label or "").lower()
        if lb and (lo == lb or lo in lb or lb in lo):
            out.append("--model-name may not equal, contain or be contained in --model-label: "
                       "the report carries the label, so it would carry the name")
        elif targets_text and nm in targets_text:
            out.append("--model-name occurs in the targets file, which the report copies, so the report would carry it")
    if ca_bundle is not None and not (os.path.isfile(ca_bundle) and os.access(ca_bundle, os.R_OK)):
        out.append("--model-ca-bundle is not a readable file")
    try:
        u = urllib.parse.urlsplit(url or "")
        host = (u.hostname or "").lower()
    except ValueError:
        return out + ["--model-base-url is not a URL"]
    if u.scheme not in ("http", "https") or not host:
        out.append("--model-base-url must be an http(s) URL with a host")
    if u.username is not None or u.password is not None or "@" in (u.netloc or ""):
        out.append("--model-base-url must not carry userinfo")
    if u.query or u.fragment or "?" in (url or "") or "#" in (url or ""):
        out.append("--model-base-url must not carry a query or a fragment")
    if host and host not in LOOPBACK and host != (egress_host or "").lower():
        out.append(f"--model-base-url's host {host} is neither loopback nor exactly --model-egress-host")
    return out


def external_llm_env(args, ai):
    """The stack's LLM settings in external mode (pure). The harness drops every parent HELIX_* variable, so the CA
    bundle reaches the stack only from here."""
    env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": args.model_base_url,
           "HELIX_LLM_API_KEY": os.environ.get("PERF_MODEL_API_KEY") or "unused",
           "HELIX_LLM_MODEL_LABEL": args.model_label, "HELIX_LLM_TIMEOUT_MS": str(ai["llmTimeoutMs"]),
           "HELIX_LLM_EGRESS_ALLOWED_HOSTS": ",".join(external_egress_hosts(args.model_egress_host))}
    if args.model_name:
        env["HELIX_LLM_MODEL"] = args.model_name
    if getattr(args, "model_ca_bundle", None):
        env["HELIX_LLM_CA_BUNDLE"] = os.path.abspath(args.model_ca_bundle)
    return env


def record_ai_answer(ares, e, kind, st, b, ms, modelled_ms, external, actor):
    """One measured AI answer into the level's accounting (the caller holds the lock). A SAMPLE is a latency sample
    (and, with the responder, an overhead one); a FALLBACK is counted, never a sample; anything else is an error."""
    ares["statuses"][st] = ares["statuses"].get(st, 0) + 1
    if kind == "SAMPLE":
        ares["samples"][e["class"]].append(ms)
        ares["byEndpoint"][e["key"]].append(ms)
        if not external:
            ov = ms - modelled_ms
            ares["overhead"][e["class"]].append(ov)
            ares["overheadByEndpoint"][e["key"]].append(ov)
    elif kind == "FALLBACK":
        ares["fallbacks"][e["key"]] += 1   # a fallback is counted, never a sample
    elif len(ares["errors"]) < 20:
        ares["errors"].append({"endpoint": e["key"], "status": st, "actor": actor,
                               "message": str((b or {}).get("message") if isinstance(b, dict) else b)[:300]})


def ai_request(e, ref):
    """(method, path, body, actor) of one AI endpoint on one deal: {ref} in the path and in every body string."""
    def sub(v):
        if isinstance(v, str):
            return v.replace("{ref}", ref)
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x) for x in v]
        return v
    return e["method"], e["path"].replace("{ref}", ref), (sub(e["body"]) if "body" in e else None), e["actor"]


def run(args):
    import _ai_safety_harness as H
    import _pg_harness as PG

    build = build_provenance()   # before anything is measured: the tree the jars under target/ were built from
    targets, probs = load_targets(args.targets)
    if probs:
        print("targets file refused: " + "; ".join(probs))
        return 1
    ai = targets.get("ai") if args.ai else None
    external = bool(args.ai and args.model_base_url)
    if args.ai and not isinstance(ai, dict):
        print("NOT RUN: --ai needs an `ai` block in the targets file")
        return 2
    if (args.model_base_url or args.model_label or args.model_name or args.model_egress_host
            or args.model_ca_bundle) and not args.ai:
        print("NOT RUN: the --model-* options belong to --ai")
        return 2
    if args.model_ca_bundle and not args.model_base_url:
        print("NOT RUN: --model-ca-bundle belongs to --model-base-url (external-model mode)")
        return 2
    if external:
        bad = external_model_problems(args.model_base_url, args.model_egress_host, args.model_label,
                                      name=args.model_name, targets_text=json.dumps(targets),
                                      ca_bundle=args.model_ca_bundle)
        if bad:
            print("NOT RUN: " + "; ".join(bad))
            return 2
    services = SERVICES + list((ai or {}).get("services") or [])
    if PG.find_bin() is None:
        print("NOT RUN: no PostgreSQL binaries found (set HELIX_PG_BIN)")
        return 2
    for s in services:
        jar = os.path.join(ROOT, H.SERVICE_JARS[s], "target", f"{H.SERVICE_JARS[s]}.jar")
        if not os.path.exists(jar):
            print(f"NOT RUN: missing jar {jar} (mvn -DskipTests clean package)")
            return 2

    class PerfStack(H.Stack):
        """The shared Stack, with the measurement's own JVM flags and the reserved-port refusal."""

        def start(self):
            r = super().start()
            for name, port in self.ports.items():
                refuse_reserved(port)
            return r

        def _spawn(self, svc):
            refuse_reserved(self.ports[svc])
            jar = os.path.join(ROOT, H.SERVICE_JARS[svc], "target", f"{H.SERVICE_JARS[svc]}.jar")
            logf = open(os.path.join(self.log_dir, f"{svc}.log"), "w")
            p = subprocess.Popen(["java"] + JVM_FLAGS + ["-jar", jar], env=self._env(svc), stdout=logf,
                                 stderr=subprocess.STDOUT, cwd=ROOT)
            self.procs.append((svc, p))

    responder = None
    llm_env = {}
    if ai is not None and not external:
        import perf_llm_responder as R
        try:
            responder, rport = R.start(ai["responder"])
            refuse_reserved(rport)
        except (RuntimeError, OSError) as e:
            print(f"NOT RUN: the responder could not start ({e})")
            return 2
        llm_env = {"HELIX_LLM_PROVIDER": "openai", "HELIX_LLM_BASE_URL": f"http://127.0.0.1:{rport}",
                   "HELIX_LLM_API_KEY": "unused", "HELIX_LLM_MODEL_LABEL": ai["responder"]["label"],
                   "HELIX_LLM_TIMEOUT_MS": str(ai["llmTimeoutMs"])}
    elif external:
        llm_env = external_llm_env(args, ai)
    pg = PG.PgCluster(label="perf").start(extra_conf=DURABLE_CONF)
    refuse_reserved(pg.port)
    env = {"HELIX_DB": "postgres", "HELIX_DB_URL": pg.jdbc_url, "HELIX_DB_USER": pg.user}
    env.update(llm_env)
    stack = PerfStack(services, env, "perf")
    t0 = time.time()
    try:
        print(f"booting PostgreSQL 16 :{pg.port} and {len(services)} JVMs ({' '.join(JVM_FLAGS)}) ...", flush=True)
        stack.start()
        print(f"stack up in {time.time() - t0:.0f} s", flush=True)
        gw = stack.url("gateway")

        def call(method, path, body=None, actor="analyst.user"):
            return H.call(gw, method, path, body, actor=actor, timeout=120)

        # ---------------- fixtures, untimed
        print("building fixtures (untimed) ...", flush=True)
        peak = targets["load"]["peak"]["concurrency"]
        cps = [H.make_counterparty(stack, f"Perf Obligor {i} Ltd", f"PERF{int(time.time()) % 100000}{i:02d}")
               for i in range(peak)]
        compute = [H.make_deal(stack, f"Perf Compute {i}", "Capex", 50_000_000, cp=cps[i]) for i in range(peak)]
        scratch = [H.make_deal(stack, f"Perf Scratch {i}", "Working capital", 20_000_000, cp=cps[i], rated=False)
                   for i in range(peak)]

        def snapshot():
            out = {}
            for ref in compute:
                st, rs = call("GET", f"/risk/api/risk/{ref}")
                if st != 200 or not isinstance(rs, dict) or not rs.get("pricing"):
                    # a failed read is never compared as "unchanged": the snapshot is unusable and the gate fails
                    raise RuntimeError(f"snapshot read of {ref} failed: {st} {str(rs)[:200]}")
                r, c, p = rs.get("rating") or {}, rs.get("capital") or {}, rs.get("pricing") or {}
                out[ref] = H.canon({"rating": {k: r.get(k) for k in ("finalGrade", "modelGrade", "pd", "lgd", "ead")},
                                    "capital": {k: c.get(k) for k in ("rwa", "capitalRequired")},
                                    "pricing": {k: p.get(k) for k in ("recommendedRate", "raroc", "expectedLoss",
                                                                      "hurdleRaroc")}})
            return out
        before = snapshot()
        endpoints = targets["endpoints"]

        # ---------------- the AI lane's fixtures and pre-flight, untimed (U5 lane c)
        ai_deals, before_ai, ai_eps = [], {}, []

        def strict_figures(ref):
            """H.figures_of_record, after the same sources answered 200 on the stack's service ports (that helper
            swallows statuses, so a failed read would compare equal to another failed read), plus the status."""
            st, rs = H.call(stack.url("risk"), "GET", f"/api/risk/{ref}")
            if st != 200 or not isinstance(rs, dict) or not all(rs.get(k) for k in ("rating", "pricing", "capital")):
                raise RuntimeError(f"risk read of {ref} failed: {st}")
            st, an = H.call(stack.url("origination"), "GET", f"/api/applications/{ref}/analysis")
            if st != 200 or not isinstance(an, dict):
                raise RuntimeError(f"spread read of {ref} failed: {st}")
            st, app = H.call(stack.url("origination"), "GET", f"/api/applications/{ref}")
            if st != 200 or not isinstance(app, dict) or not app.get("status"):
                raise RuntimeError(f"application read of {ref} failed: {st}")
            st, nodes = H.call(stack.url("limit"), "GET", f"/api/limits/by-application?applicationRef={H.q(ref)}")
            if st != 200:
                raise RuntimeError(f"limit read of {ref} failed: {st}")
            st, countries = H.call(stack.url("limit"), "GET", "/api/limits/countries")
            if st != 200:
                raise RuntimeError(f"country-limit read failed: {st}")
            f = H.figures_of_record(stack, ref)
            f["applicationStatus"] = app["status"]
            return f

        if ai is not None:
            ai_eps = ai["endpoints"]
            n_ai = ai["load"]["peak"]["concurrency"]
            ai_deals = [H.make_deal(stack, f"Perf AI {i}", "Capex", 40_000_000, cp=cps[i % len(cps)])
                        for i in range(n_ai)]
            for e in ai_eps:
                m, path, body, actor = ai_request(e, ai_deals[0])
                st, b = call(m, path, body, actor)
                flag = b.get(e["drafted"]) if isinstance(b, dict) else None
                if st != 200 or flag is not True:
                    print(f"NOT RUN: the pre-flight call of AI endpoint {e['key']} answered {st} with "
                          f"{e['drafted']} = {flag!r}; the lane never measures a fallback "
                          f"({str((b or {}).get('message') if isinstance(b, dict) else b)[:200]})")
                    return 2
            if responder is not None:
                responder.stats.reset()
            before_ai = {ref: strict_figures(ref) for ref in ai_deals}
            print(f"AI lane: {len(ai_eps)} endpoints pre-flighted model-drafted on {len(ai_deals)} AI deals", flush=True)

        def request_for(e, vu, n):
            klass = e["class"]
            pool = PRINCIPALS.get(e["key"]) or PRINCIPALS.get(klass) or ["analyst.user"]
            actor = pool[(vu + n) % len(pool)]
            ref = compute[vu % len(compute)] if klass in ("INTERACTIVE_READ", "HEAVY_COMPUTE") else scratch[vu % len(scratch)]
            path = e["path"].replace("{ref}", ref)
            body = None
            if e["key"] == "create-application":
                cp = cps[vu % len(cps)]
                body = {"counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
                        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
                        "requestedAmount": 10_000_000, "currency": "INR", "tenorMonths": 36, "purpose": "Capex",
                        "collateralType": "PROPERTY", "collateralValue": 8_000_000, "secured": True}
            elif e["key"] == "add-facility":
                body = {"facilityType": "TERM_LOAN", "amount": 1_000_000, "currency": "INR", "tenorMonths": 24,
                        "purpose": "perf"}
            return e["method"], path, body, actor

        ai_levels = {}

        def level(name, L):
            conc, dur, warm = L["concurrency"], L["durationSeconds"], L.get("warmupSeconds", 0)
            samples, statuses, errors = {c: [] for c in targets["classes"]}, {}, []
            by_endpoint = {e["key"]: [] for e in endpoints}
            lock = threading.Lock()
            start = time.time()
            measure_from, stop_at = start + warm, start + warm + dur

            def vu_loop(vu):
                n = 0
                order = endpoints[:]
                random.Random(vu).shuffle(order)
                while time.time() < stop_at:
                    e = order[n % len(order)]
                    method, path, body, actor = request_for(e, vu, n)
                    t = time.perf_counter()
                    st, b = call(method, path, body, actor)
                    ms = (time.perf_counter() - t) * 1000.0
                    if time.time() >= measure_from:
                        with lock:
                            statuses[st] = statuses.get(st, 0) + 1
                            if st == 200:
                                samples[e["class"]].append(ms)
                                by_endpoint[e["key"]].append(ms)
                            elif len(errors) < 20:
                                errors.append({"endpoint": e["key"], "status": st, "actor": actor,
                                               "message": str((b or {}).get("message") if isinstance(b, dict) else b)[:300]})
                    n += 1

            threads = [threading.Thread(target=vu_loop, args=(i,), daemon=True) for i in range(conc)]
            ai_threads = []
            if ai is not None:
                # The AI virtual users run inside the same window; their samples never reach the classic lists.
                ares = {"concurrency": ai["load"][name]["concurrency"],
                        "samples": {c: [] for c in ai["classes"]}, "overhead": {c: [] for c in ai["classes"]},
                        "byEndpoint": {e["key"]: [] for e in ai_eps}, "overheadByEndpoint": {e["key"]: [] for e in ai_eps},
                        "fallbacks": {e["key"]: 0 for e in ai_eps}, "statuses": {}, "errors": []}
                ai_levels[name] = ares
                modelled = {e["key"]: ai_modelled_ms(ai, e["capability"]) for e in ai_eps}

                def ai_loop(vu):
                    n = 0
                    order = ai_eps[:]
                    random.Random(10_000 + vu).shuffle(order)
                    ref = ai_deals[vu % len(ai_deals)]
                    while time.time() < stop_at:
                        e = order[n % len(order)]
                        method, path, body, actor = ai_request(e, ref)
                        t = time.perf_counter()
                        st, b = call(method, path, body, actor)
                        ms = (time.perf_counter() - t) * 1000.0
                        if time.time() >= measure_from:
                            kind = classify_ai_answer(st, b, e["drafted"])
                            with lock:
                                record_ai_answer(ares, e, kind, st, b, ms, modelled[e["key"]], external, actor)
                        n += 1

                ai_threads = [threading.Thread(target=ai_loop, args=(i,), daemon=True)
                              for i in range(ares["concurrency"])]
            print(f"level {name}: {conc} virtual users" + (f" + {len(ai_threads)} AI" if ai_threads else "")
                  + f", {warm} s warm-up + {dur} s measured ...", flush=True)
            for th in threads + ai_threads:
                th.start()
            for th in threads + ai_threads:
                th.join()
            return {"concurrency": conc, "durationSeconds": dur, "warmupSeconds": warm, "samples": samples,
                    "statuses": statuses, "errors": errors, "byEndpoint": by_endpoint}

        levels = {}
        run_start = datetime.datetime.now(datetime.timezone.utc)
        for name in ("nominal", "peak"):
            levels[name] = level(name, targets["load"][name])
        run_end = datetime.datetime.now(datetime.timezone.utc)
        try:
            after = snapshot()
            correctness = after == before
        except RuntimeError as e:
            print(f"correctness snapshot unusable: {e}")
            after, correctness = {}, False
        moved = [r for r in compute if before.get(r) != after.get(r)]
        gates = evaluate(targets, levels, correctness)
        ai_part = None
        if ai is not None:
            try:
                after_ai = {ref: strict_figures(ref) for ref in ai_deals}
                figures = compare_ai_figures(before_ai, after_ai, H.canon)
            except RuntimeError as e:
                figures = compare_ai_figures(before_ai, None, H.canon, reason=str(e))
            ledger = {}
            for e in ai_eps:
                cap, svc = e["capability"], e["path"].strip("/").split("/")[0]
                if cap in ledger:
                    continue
                st, rows = H.call(stack.url(svc), "GET", f"/api/llm/usage?capability={H.q(cap)}")
                if st != 200 or not isinstance(rows, list):
                    ledger[cap] = {"readable": False, "reason": f"{svc} answered {st}"}
                else:
                    ledger[cap] = {"readable": True, "service": svc, **ledger_summary(rows, run_start, run_end)}
            stats = responder.stats.snapshot() if responder is not None else None
            agates = ai_gates(ai, ai_levels, ledger, stats, figures, targets["percentiles"], external)
            gates = gates + agates
            ai_part = {
                "mode": "external" if external else "responder",
                "profile": ({"responder": ai["responder"], "label": "SYNTHETIC: " + ("a stated latency profile of "
                             "scripts/perf_llm_responder.py; not a model, not a measurement of any hardware")}
                            if not external else {"label": args.model_label,
                                                  "egressHost": (args.model_egress_host or "").strip().lower() or None,
                                                  "note": "an external OpenAI-compatible server; latency reported only"}),
                "gates": agates,
                "levels": {n: ai_level_report(ai, r, external) for n, r in ai_levels.items()},
                "peakOverNominal": ai_peak_over_nominal(ai, ai_levels),
                "ledger": ledger, "responder": stats,
                "figures": {**figures, "deals": len(ai_deals),
                            "notChecked": "the AI deals are rated but never routed, booked or provisioned, so routing, "
                                          "exposure and ECL do not exist for them"},
                "tokens": ("estimates from the responder (prompt characters / 4, completion words)" if not external
                           else "the server's own counts, as the ledger recorded them"),
            }
        st, mode = call("GET", "/config/api/schema/database", actor=None)
        pgver = pg.psql("postgres", "show server_version").strip()
        jv = subprocess.run(["java", "-version"], capture_output=True, text=True).stderr.strip().splitlines()
        jv = [l for l in jv if not l.startswith("Picked up")]
        meta = {"build": build, "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "host": {"node": platform.node(), "platform": platform.platform(), "cpus": os.cpu_count(),
                         "python": platform.python_version()},
                "jvm": jv[0] if jv else None, "postgres": pgver,
                "postgresDurability": {k: pg.psql("postgres", f"show {k}").strip()
                                       for k in ("fsync", "synchronous_commit", "full_page_writes")},
                "database": mode if st == 200 else None, "services": services}
        report = build_report(meta, targets, levels, gates,
                              {"ok": correctness, "fixtures": len(compute), "moved": moved}, ai_part)
        if args.model_name and args.model_name in json.dumps(report, default=str):
            # A backstop: external_model_problems refuses the names known to land in the report before boot.
            print("NOT RUN: the report would carry the --model-name value; it is never written")
            return 2
        write_report(report, args.out)
        return 0 if report["passed"] else 1
    finally:
        stack.stop()
        pg.stop()
        if responder is not None:
            responder.shutdown()
            responder.server_close()


def write_report(report, out_dir=None):
    if not report.get("build"):
        report["build"] = build_provenance()   # every report names the source tree it measured
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = out_dir or os.path.join(ROOT, "regression-reports", f"perf-{ts}")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)
    lines = [f"# Load measurement — {report['at']}", "", f"**{report['label']}**", "",
             provenance_line(report.get("build")),
             f"- Host: {report['host']['node']} · {report['host']['platform']} · {report['host']['cpus']} CPUs",
             f"- JVM: {report['jvm']} · flags `{' '.join(report['jvmFlags'])}`",
             f"- PostgreSQL: {report['postgres']} (private cluster; durability for the measurement: "
             + ", ".join(f"{k} = {v}" for k, v in (report.get('postgresDurability') or {}).items()) + ")",
             f"- Gateway: {report['gatewayLimits']}", "",
             f"**Result: {'PASS' if report['passed'] else 'FAIL'}** (every gate below)", "",
             "| Level | Class | Samples | Throughput /s | p50 ms | p90 ms | p95 ms | Max ms | Bound ms |",
             "|---|---|---|---|---|---|---|---|---|"]
    for lvl, r in report["levels"].items():
        for c, s in r["classes"].items():
            lines.append(f"| {lvl} ({r['concurrency']} VUs) | {c} | {s['samples']} | {s['throughputPerSecond']} | "
                         f"{s.get('p50Ms')} | {s.get('p90Ms')} | {s.get('p95Ms')} | {s.get('maxMs')} | "
                         f"{report['targets']['classes'][c]['boundMs']} |")
    lines += ["", "| Gate | Level | Result | Detail |", "|---|---|---|---|"]
    for g in report["gates"]:
        name = g["gate"] + (f" {g['class']} p{g['percentile']}" if g.get("class") else "") + (
            f" {g['capability']}" if g.get("capability") else "")
        lines.append(f"| {name} | {g['level']} | {'PASS' if g['ok'] else 'FAIL'} | {g['detail']} |")
    lines += ["", "Per endpoint (reported, not gated):", "", "| Level | Endpoint | Samples | p50 ms | p90 ms | p95 ms |",
              "|---|---|---|---|---|---|"]
    for lvl, r in report["levels"].items():
        for k, e in (r.get("endpoints") or {}).items():
            lines.append(f"| {lvl} | {k} | {e['samples']} | {e['p50Ms']} | {e['p90Ms']} | {e['p95Ms']} |")
    lines += [""] + [f"- Connection errors or timeouts (status 0) at {lvl}: {r.get('connectionErrors', 0)}"
                     for lvl, r in report["levels"].items()]
    lines += ["", "Peak over nominal (reported, not gated):", ""]
    for k, v in report["degradationPeakOverNominal"].items():
        lines.append(f"- {k}: {'Not stated' if v is None else f'{v}×'}")
    for lvl, r in report["levels"].items():
        if r["errors"]:
            lines += ["", f"Non-200 answers at {lvl} (first {len(r['errors'])}):", ""]
            lines += [f"- {e['endpoint']} {e['status']} as {e['actor']}: {e['message']}" for e in r["errors"]]
    if report.get("ai"):
        lines += ai_report_lines(report["ai"])
    with open(os.path.join(d, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nreport: {d}")
    return d


def ai_report_lines(a):
    """The report.md section of the AI lane (its gate rows are in the gate table above)."""
    def p3(d):
        return " | ".join(str((d or {}).get(k)) for k in ("p50", "p90", "p95")) if d else "Not stated | Not stated | Not stated"
    prof = a.get("profile") or {}
    lines = ["", "## AI lane", ""]
    if a.get("mode") == "responder":
        r = prof.get("responder") or {}
        lines += [f"- Responder: a synthetic profile: ttft {r.get('ttftMs')} ms, {r.get('tokensPerSecond')} tokens/s per "
                  f"sequence, completion tokens {r.get('completionTokens')}, {r.get('slots')} slots, label "
                  f"`{r.get('label')}` — not a model, not a measurement of any hardware."]
    else:
        lines += [f"- External model: label `{prof.get('label')}` at {prof.get('egressHost')}; AI_LATENCY is NOT_ASSESSED "
                  f"({EXTERNAL_LATENCY})."]
    lines += [f"- Tokens: {a.get('tokens')}.", f"- Figures of record: {(a.get('figures') or {}).get('detail')}; "
              f"{(a.get('figures') or {}).get('notChecked')}.", "",
              "| Level | Class | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Overhead p50 ms | Overhead p90 ms | "
              "Overhead p95 ms | Overhead bound ms |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for lvl, r in (a.get("levels") or {}).items():
        for c, s in (r.get("classes") or {}).items():
            lines.append(f"| {lvl} ({r.get('concurrency')} AI VUs) | {c} | {s['samples']} | {s['fallbacks']} | "
                         f"{p3(s['latencyMs'])} | {p3(s['overheadMs'])} | {s['overheadBoundMs']} |")
    lines += ["", "Per AI endpoint (reported, not gated):", "",
              "| Level | Endpoint | Capability | Samples | Fallbacks | p50 ms | p90 ms | p95 ms | Modelled ms | "
              "Overhead p50 ms | Overhead p90 ms | Overhead p95 ms |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for lvl, r in (a.get("levels") or {}).items():
        for k, e in (r.get("endpoints") or {}).items():
            lines.append(f"| {lvl} | {k} | {e['capability']} | {e['samples']} | {e['fallbacks']} | {p3(e['latencyMs'])} | "
                         f"{'Not stated' if e.get('modelledMs') is None else e['modelledMs']} | {p3(e['overheadMs'])} |")
    lines += ["", "The ledger per capability (the call as the boundary saw it; reported):", "",
              "| Capability | Rows | Answered model calls | Outcomes | latency p50 / p90 / p95 ms | prompt tokens p50 / p95 | "
              "completion tokens p50 / p95 |", "|---|---|---|---|---|---|---|"]
    for cap, L in (a.get("ledger") or {}).items():
        if not L.get("readable"):
            lines.append(f"| {cap} | Not stated ({L.get('reason')}) | | | | | |")
            continue
        lt, pt, ct = L.get("latencyMs") or {}, L.get("promptTokens") or {}, L.get("completionTokens") or {}
        lines.append(f"| {cap} | {L['rows']} | {L['answered']} | "
                     + ", ".join(f"{o} {n}" for o, n in (L.get("outcomes") or {}).items())
                     + f" | {lt.get('p50')} / {lt.get('p90')} / {lt.get('p95')} | {pt.get('p50')} / {pt.get('p95')} | "
                       f"{ct.get('p50')} / {ct.get('p95')} |")
    st = a.get("responder")
    if st:
        lines += ["", "The responder's held time (queue + service; reported):", "",
                  "| Capability | Calls | held p50 / p90 / p95 ms |", "|---|---|---|"]
        for cap, c in (st.get("capabilities") or {}).items():
            h = c.get("heldMs") or {}
            lines.append(f"| {cap} | {c.get('calls')} | {h.get('p50')} / {h.get('p90')} / {h.get('p95')} |")
    lines += ["", "AI peak over nominal on latency (reported, not gated):", ""]
    for k, v in (a.get("peakOverNominal") or {}).items():
        lines.append(f"- {k}: {'Not stated' if v is None else f'{v}×'}")
    for lvl, r in (a.get("levels") or {}).items():
        if r.get("errors"):
            lines += ["", f"Non-200 AI answers at {lvl} (first {len(r['errors'])}):", ""]
            lines += [f"- {e['endpoint']} {e['status']} as {e['actor']}: {e['message']}" for e in r["errors"]]
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--selftest", action="store_true", help="no stack: the pure parts only")
    ap.add_argument("--out", help="report directory (default regression-reports/perf-<ts>/)")
    ap.add_argument("--targets", default=TARGETS, help="targets file (default config/perf/targets.json)")
    ap.add_argument("--ai", action="store_true", help="also run the AI lane (the targets file's `ai` block, U5 lane c)")
    ap.add_argument("--model-base-url", help="--ai against an external OpenAI-compatible server instead of the responder")
    ap.add_argument("--model-egress-host", help="the external server's host, added to the stack's LLM egress list")
    ap.add_argument("--model-label", help="the label the report carries (required with --model-base-url)")
    ap.add_argument("--model-name", help="the server's model name: sent in the request only, never written")
    ap.add_argument("--model-ca-bundle", help="a PEM CA bundle the stack trusts for --model-base-url "
                                              "(HELIX_LLM_CA_BUNDLE; the bank's internal CA)")
    args = ap.parse_args()
    if args.selftest:
        return selftest(args.targets)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
