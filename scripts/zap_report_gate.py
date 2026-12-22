#!/usr/bin/env python3
"""
ZAP baseline gate (Theme R, CI): reads one or more ZAP JSON reports (`zap-baseline.py -J`) and fails on HIGH.

  python3 scripts/zap_report_gate.py zap-gateway.json [zap-ui.json ...] [--selftest]

Every alert is printed (risk, plugin id, name, count, the first URL). Exit 1 when any alert has riskcode >= 3 (High)
and its plugin id is not in `scripts/zap_allow.json` ({"ignore": [{"pluginid": "...", "reason": "...", "until":
"YYYY-MM-DD"}]}; an entry past `until` no longer applies). Exit 2 when a report is missing or unreadable — never a
silent pass. Medium / Low / Informational alerts are reported, not failing.
"""
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RISK = {"0": "Informational", "1": "Low", "2": "Medium", "3": "High"}


def alerts(report):
    out = []
    for site in report.get("site", []) or []:
        for a in site.get("alerts", []) or []:
            inst = a.get("instances") or []
            out.append({"site": site.get("@name"), "pluginid": str(a.get("pluginid")), "name": a.get("name") or a.get("alert"),
                        "riskcode": str(a.get("riskcode", "0")), "count": int(a.get("count") or len(inst) or 0),
                        "url": inst[0].get("uri") if inst else None})
    return out


def gate(reports, allow, today):
    failing, seen = [], []
    for a in (x for r in reports for x in alerts(r)):
        ok = next((e for e in allow if str(e.get("pluginid")) == a["pluginid"]
                   and (not e.get("until") or dt.date.fromisoformat(e["until"]) >= today)), None)
        a["allowedBy"] = ok.get("reason") if ok else None
        a["fails"] = int(a["riskcode"]) >= 3 and not ok
        seen.append(a)
        if a["fails"]:
            failing.append(a)
    return seen, failing


def selftest():
    rep = {"site": [{"@name": "http://x", "alerts": [
        {"pluginid": "10020", "name": "Anti-clickjacking", "riskcode": "2", "instances": [{"uri": "http://x/"}]},
        {"pluginid": "40012", "name": "XSS (Reflected)", "riskcode": "3", "instances": [{"uri": "http://x/q"}]}]}]}
    _, f = gate([rep], [], dt.date.today())
    a = len(f) == 1 and f[0]["pluginid"] == "40012"
    _, f2 = gate([rep], [{"pluginid": "40012", "reason": "t", "until": "2999-01-01"}], dt.date.today())
    b = not f2
    _, f3 = gate([rep], [{"pluginid": "40012", "reason": "t", "until": "2000-01-01"}], dt.date.today())
    c = len(f3) == 1
    for n, ok in (("a High alert fails", a), ("an allowed High passes", b), ("an expired allowance no longer applies", c)):
        print(f"  {'PASS' if ok else 'FAIL'}  {n}")
    return a and b and c


def main(argv):
    if "--selftest" in argv:
        return 0 if selftest() else 1
    files = [p for p in argv if not p.startswith("--")]
    if not files:
        print("zap gate: no report given")
        return 2
    reports = []
    for f in files:
        try:
            reports.append(json.loads(Path(f).read_text()))
        except Exception as e:
            print(f"zap gate: {f} unreadable ({e}); NOT a pass")
            return 2
    allow_file = ROOT / "scripts" / "zap_allow.json"
    allow = json.loads(allow_file.read_text()).get("ignore", []) if allow_file.exists() else []
    seen, failing = gate(reports, allow, dt.date.today())
    print(f"zap gate: {len(seen)} alert type(s) across {len(files)} report(s); {len(failing)} High not allowed")
    for a in sorted(seen, key=lambda x: -int(x["riskcode"])):
        mark = "FAIL" if a["fails"] else ("ALLOW" if a["allowedBy"] else "info")
        print(f"  {mark:5} {RISK.get(a['riskcode'], a['riskcode']):13} {a['pluginid']:>6} {a['name']} x{a['count']} {a['url'] or ''}")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
