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
    ok("the measured cluster's extra configuration turns durable commits on",
       all(f"{k} = on" in DURABLE_CONF for k in ("fsync", "synchronous_commit", "full_page_writes")))
    print(f"\nperf_load_suite selftest: {'PASS' if not fails else 'FAIL'} ({len(fails)} failed)")
    return 0 if not fails else 1


# ------------------------------------------------------------------ the measured run

def run(args):
    import _ai_safety_harness as H
    import _pg_harness as PG

    build = build_provenance()   # before anything is measured: the tree the jars under target/ were built from
    targets, probs = load_targets(args.targets)
    if probs:
        print("targets file refused: " + "; ".join(probs))
        return 1
    if PG.find_bin() is None:
        print("NOT RUN: no PostgreSQL binaries found (set HELIX_PG_BIN)")
        return 2
    for s in SERVICES:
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

    pg = PG.PgCluster(label="perf").start(extra_conf=DURABLE_CONF)
    refuse_reserved(pg.port)
    env = {"HELIX_DB": "postgres", "HELIX_DB_URL": pg.jdbc_url, "HELIX_DB_USER": pg.user}
    stack = PerfStack(SERVICES, env, "perf")
    t0 = time.time()
    try:
        print(f"booting PostgreSQL 16 :{pg.port} and {len(SERVICES)} JVMs ({' '.join(JVM_FLAGS)}) ...", flush=True)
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
            print(f"level {name}: {conc} virtual users, {warm} s warm-up + {dur} s measured ...", flush=True)
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            return {"concurrency": conc, "durationSeconds": dur, "warmupSeconds": warm, "samples": samples,
                    "statuses": statuses, "errors": errors, "byEndpoint": by_endpoint}

        levels = {}
        for name in ("nominal", "peak"):
            levels[name] = level(name, targets["load"][name])
        try:
            after = snapshot()
            correctness = after == before
        except RuntimeError as e:
            print(f"correctness snapshot unusable: {e}")
            after, correctness = {}, False
        moved = [r for r in compute if before.get(r) != after.get(r)]
        gates = evaluate(targets, levels, correctness)
        deg = degradation(targets, levels)
        st, mode = call("GET", "/config/api/schema/database", actor=None)
        pgver = pg.psql("postgres", "show server_version").strip()
        jv = subprocess.run(["java", "-version"], capture_output=True, text=True).stderr.strip().splitlines()
        jv = [l for l in jv if not l.startswith("Picked up")]
        report = {
            "label": LABEL, "build": build,
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "host": {"node": platform.node(), "platform": platform.platform(), "cpus": os.cpu_count(),
                     "python": platform.python_version()},
            "jvm": jv[0] if jv else None, "jvmFlags": JVM_FLAGS, "postgres": pgver,
            "postgresDurability": {k: pg.psql("postgres", f"show {k}").strip()
                                   for k in ("fsync", "synchronous_commit", "full_page_writes")},
            "database": mode if st == 200 else None, "services": SERVICES,
            "gatewayLimits": "the shipped Theme L limits, unchanged (rate capacity 5000, refill 1000/s per principal and "
                             "route); virtual users rotate over distinct principals",
            "targets": targets,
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
            "correctness": {"ok": correctness, "fixtures": len(compute), "moved": moved},
            "passed": all(g["ok"] for g in gates),
        }
        write_report(report, args.out)
        return 0 if report["passed"] else 1
    finally:
        stack.stop()
        pg.stop()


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
        name = g["gate"] + (f" {g['class']} p{g['percentile']}" if g.get("class") else "")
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
    with open(os.path.join(d, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nreport: {d}")
    return d


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--selftest", action="store_true", help="no stack: the pure parts only")
    ap.add_argument("--out", help="report directory (default regression-reports/perf-<ts>/)")
    ap.add_argument("--targets", default=TARGETS, help="targets file (default config/perf/targets.json)")
    args = ap.parse_args()
    if args.selftest:
        return selftest(args.targets)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
