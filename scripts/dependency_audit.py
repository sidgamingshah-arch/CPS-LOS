#!/usr/bin/env python3
"""
Dependency audit (Theme R, CI): every Maven and npm dependency checked against the OSV database.

  python3 scripts/dependency_audit.py [--maven-list FILE ...] [--npm-lock frontend/package-lock.json]
                                      [--report out.json] [--fail-on HIGH] [--offline-selftest]

* Maven coordinates come from `mvn dependency:list -DoutputFile=<file>` output (one or more files; the CI job writes
  one per module). npm packages come from `package-lock.json` (lockfileVersion 2/3, every installed package).
* Each package@version is sent to https://api.osv.dev/v1/querybatch (package names and versions only — nothing about
  the deployment), then each advisory's detail is read for its severity: the advisory's own rating
  (`database_specific.severity`, e.g. GHSA's LOW / MODERATE / HIGH / CRITICAL), else the CVSS v3 base score computed
  from its vector here (>= 9.0 CRITICAL, >= 7.0 HIGH, >= 4.0 MODERATE, else LOW). An advisory with neither is
  UNKNOWN: reported, and counted as failing (the conservative reading) unless `--unknown-passes`.
* A development-only npm package (`dev` / `devOptional` in the lock: the build toolchain, never shipped to a browser
  or a server) is reported as `dev` and does not fail the audit unless `--include-dev`.
* Exit 1 when any finding is at or above `--fail-on` (default HIGH) and is not in `scripts/dependency_audit_allow.json`
  (each entry: id, package, reason, until — an entry past its `until` date no longer applies). Exit 2 when OSV
  cannot be read (never a silent pass).
"""
import argparse
import datetime as dt
import json
import math
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OSV = "https://api.osv.dev/v1"
RANK = {"LOW": 1, "MODERATE": 2, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4, "UNKNOWN": 3}
MAVEN_LINE = re.compile(r"^\s*([A-Za-z0-9_.\-]+):([A-Za-z0-9_.\-]+):([a-z\-]+):(?:[A-Za-z0-9_.\-]+:)?([A-Za-z0-9_.\-+]+):(compile|runtime|provided|test|system|import)")


# ------------------------------------------------------------------ CVSS v3.x base score
W = {"AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}, "AC": {"L": 0.77, "H": 0.44},
     "UI": {"N": 0.85, "R": 0.62}, "C": {"H": 0.56, "L": 0.22, "N": 0}, "I": {"H": 0.56, "L": 0.22, "N": 0},
     "A": {"H": 0.56, "L": 0.22, "N": 0}}


def _roundup(x):
    i = int(round(x * 100000))
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def cvss3_score(vector):
    try:
        m = dict(p.split(":", 1) for p in vector.split("/")[1:])
        scope_changed = m["S"] == "C"
        pr = {"N": 0.85, "L": 0.68 if scope_changed else 0.62, "H": 0.5 if scope_changed else 0.27}[m["PR"]]
        iss = 1 - (1 - W["C"][m["C"]]) * (1 - W["I"][m["I"]]) * (1 - W["A"][m["A"]])
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if scope_changed else 6.42 * iss
        expl = 8.22 * W["AV"][m["AV"]] * W["AC"][m["AC"]] * pr * W["UI"][m["UI"]]
        if impact <= 0:
            return 0.0
        return _roundup(min(1.08 * (impact + expl), 10)) if scope_changed else _roundup(min(impact + expl, 10))
    except Exception:
        return None


def band(score):
    if score is None:
        return "UNKNOWN"
    return "CRITICAL" if score >= 9 else "HIGH" if score >= 7 else "MODERATE" if score >= 4 else "LOW"


def severity_of(vuln):
    ds = (vuln.get("database_specific") or {}).get("severity")
    if isinstance(ds, str) and ds.upper() in RANK and ds.upper() != "UNKNOWN":
        return ds.upper(), "advisory"
    best = None
    for s in vuln.get("severity") or []:
        if str(s.get("type", "")).startswith("CVSS_V3") or str(s.get("score", "")).startswith("CVSS:3"):
            sc = cvss3_score(str(s.get("score")))
            if sc is not None and (best is None or sc > best):
                best = sc
    for a in vuln.get("affected") or []:
        ds2 = (a.get("database_specific") or {}).get("severity") if isinstance(a.get("database_specific"), dict) else None
        if isinstance(ds2, str) and ds2.upper() in RANK and best is None:
            return ds2.upper(), "advisory"
    return (band(best), f"cvss {best}") if best is not None else ("UNKNOWN", "no rating")


# ------------------------------------------------------------------ inputs
def maven_packages(files):
    out = set()
    for f in files:
        for line in Path(f).read_text(errors="replace").splitlines():
            m = MAVEN_LINE.match(line)
            if m and not m.group(1).startswith("com.helix"):
                out.add(("Maven", f"{m.group(1)}:{m.group(2)}", m.group(4)))
    return out


DEV_ONLY = set()   # (ecosystem, name, version) installed only as a development / build tool


def npm_packages(lock):
    data = json.loads(Path(lock).read_text())
    out = set()
    for path, meta in (data.get("packages") or {}).items():
        if not path or "node_modules/" not in path or not isinstance(meta, dict) or not meta.get("version"):
            continue
        if meta.get("link"):
            continue
        name = meta.get("name") or path.rsplit("node_modules/", 1)[1]
        out.add(("npm", name, meta["version"]))
        if meta.get("dev") or meta.get("devOptional"):
            DEV_ONLY.add(("npm", name, meta["version"]))
    return out


# ------------------------------------------------------------------ OSV
def post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "helix-dependency-audit"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "helix-dependency-audit"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def audit(packages):
    pkgs = sorted(packages)
    hits = {}
    for i in range(0, len(pkgs), 500):
        chunk = pkgs[i:i + 500]
        res = post(OSV + "/querybatch", {"queries": [{"package": {"ecosystem": e, "name": n}, "version": v} for e, n, v in chunk]})
        for (e, n, v), r in zip(chunk, res.get("results", [])):
            for vu in r.get("vulns") or []:
                hits.setdefault(vu["id"], []).append({"ecosystem": e, "package": n, "version": v})
    findings = []
    for vid, where in sorted(hits.items()):
        detail = get(f"{OSV}/vulns/{vid}")
        sev, basis = severity_of(detail)
        for w in where:
            findings.append({**w, "id": vid, "aliases": detail.get("aliases", []), "severity": sev, "basis": basis,
                             "summary": (detail.get("summary") or "")[:200]})
    return findings


def allowed(f, allow, today):
    for a in allow:
        if a.get("id") in ([f["id"]] + f.get("aliases", [])) and a.get("package") in (None, f["package"]):
            until = a.get("until")
            if until and dt.date.fromisoformat(until) < today:
                continue
            return a
    return None


def selftest():
    ok = True
    for vec, want in (("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
                      ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
                      ("CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N", 5.5),
                      ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:N/A:N", 5.9)):
        got = cvss3_score(vec)
        print(f"  {'PASS' if got == want else 'FAIL'}  cvss {vec} = {got} (want {want})")
        ok &= got == want
    s, _ = severity_of({"database_specific": {"severity": "HIGH"}})
    print(f"  {'PASS' if s == 'HIGH' else 'FAIL'}  advisory rating wins")
    ok &= s == "HIGH"
    s, _ = severity_of({})
    print(f"  {'PASS' if s == 'UNKNOWN' else 'FAIL'}  no rating is UNKNOWN")
    ok &= s == "UNKNOWN"
    line = "[INFO]    org.apache.pdfbox:pdfbox:jar:3.0.5:compile -- module org.apache.pdfbox"
    m = MAVEN_LINE.match(line.replace("[INFO]", ""))
    print(f"  {'PASS' if m and m.group(4) == '3.0.5' else 'FAIL'}  maven list line parses")
    ok &= bool(m)
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--maven-list", nargs="*", default=[])
    ap.add_argument("--npm-lock", default=None)
    ap.add_argument("--report", default=None)
    ap.add_argument("--fail-on", default="HIGH")
    ap.add_argument("--unknown-passes", action="store_true")
    ap.add_argument("--include-dev", action="store_true",
                    help="let a development-only npm package fail the audit too (default: reported, not failing)")
    ap.add_argument("--offline-selftest", action="store_true")
    a = ap.parse_args()
    if a.offline_selftest:
        sys.exit(0 if selftest() else 1)
    pkgs = maven_packages(a.maven_list)
    if a.npm_lock:
        pkgs |= npm_packages(a.npm_lock)
    if not pkgs:
        print("dependency audit: no packages read (pass --maven-list / --npm-lock)")
        sys.exit(2)
    try:
        findings = audit(pkgs)
    except Exception as e:
        print(f"dependency audit: OSV could not be read ({e}); NOT a pass")
        sys.exit(2)
    allow_file = ROOT / "scripts" / "dependency_audit_allow.json"
    allow = json.loads(allow_file.read_text()).get("ignore", []) if allow_file.exists() else []
    today = dt.date.today()
    threshold = RANK[a.fail_on.upper()]
    failing = []
    for f in findings:
        f["allowedBy"] = (allowed(f, allow, today) or {}).get("reason")
        f["devOnly"] = (f["ecosystem"], f["package"], f["version"]) in DEV_ONLY
        counts = RANK.get(f["severity"], 3) >= threshold and not (a.unknown_passes and f["severity"] == "UNKNOWN")
        if f["devOnly"] and not a.include_dev:
            counts = False
        f["fails"] = bool(counts and not f["allowedBy"])
        if f["fails"]:
            failing.append(f)
    eco = {e: sum(1 for p in pkgs if p[0] == e) for e in ("Maven", "npm")}
    print(f"dependency audit: {eco['Maven']} Maven + {eco['npm']} npm packages; {len(findings)} finding(s), "
          f"{len(failing)} at or above {a.fail_on.upper()} not allowed")
    for f in sorted(findings, key=lambda x: -RANK.get(x["severity"], 0)):
        mark = "FAIL" if f["fails"] else ("ALLOW" if f["allowedBy"] else ("dev" if f["devOnly"] else "info"))
        print(f"  {mark:5} {f['severity']:8} {f['id']:22} {f['ecosystem']}:{f['package']}@{f['version']} ({f['basis']}) {f['summary'][:90]}")
    if a.report:
        Path(a.report).write_text(json.dumps({"packages": eco, "findings": findings, "failOn": a.fail_on.upper()}, indent=2))
    sys.exit(1 if failing else 0)


if __name__ == "__main__":
    main()
