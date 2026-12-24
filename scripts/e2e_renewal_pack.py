#!/usr/bin/env python3
"""
The renewal pack (U1 lane b) — e2e.

A renewal is a deal whose structure was copied from a prior deal (origination's
`structure.copiedFromReference`). CPS adds three CPS-only figure sections to the AI CAM figures package and three
sections to the RENEWAL_CAM proposal format, every value quoted from its owner's read, never recomputed:

  cps.assessment            risk-service GET /api/assessments/{ref}/of-record (the confirmed facility assessment)
  cps.prior_conditions      the PRIOR deal's conditions precedent, covenants (tracking state) and CAD deviations,
                            each row with its register state and the pack's reading MET / BREACHED / WAIVED / OPEN /
                            NOT_STATED; "not a renewal" when the deal was not copied from another
  cps.projection_validation risk-service GET /api/risk/{ref}/projection-validation; a 404 there reads "projection
                            validation is not installed", any other failure NOT_STATED with the upstream's reason

  A. setup: a prior deal P with CPs (one cleared, one waived, one open), covenants with tracking and a CAD deviation;
     a renewal R copied from P with a confirmed facility assessment; a non-renewal N with no assessment.
  B. figures package: each new section's table equals its source, re-read; NOT_STATED for N; the 404 rule
     (prints which path ran: READ or NOT_INSTALLED).
  C. proposals: RENEWAL_CAM renders the three sections; for N, RENEWAL_CAM with the three sections removed is
     byte-identical to FULL_CAM; FULL_CAM never carries them; account conduct states the core-banking read.
  D. byte-identical figures of record (rating, pricing, capital, the assessment of record, routing, case view).
  E. the seeded RENEWAL_CAM payload re-submitted through the master API is accepted (then rejected, so the
     seeded record stays the one of record).

Against the gateway on :8080; binds no ports.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

GW = os.environ.get("HELIX_GATEWAY", "http://localhost:8080")
PASS, FAIL = 0, 0
TOKEN = str(int(time.time() * 1000))[-8:]
NOT_INSTALLED = "projection validation is not installed"
NOT_A_RENEWAL = "not a renewal"
RENEWAL_KEYS = ("assessment", "prior_condition_compliance", "projection_validation")
RENEWAL_HEADINGS = ("## Facility assessment of record", "## Prior deal — condition and covenant compliance",
                    "## Projection validation")


def _send(req, timeout=120):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw) if raw else None
        except Exception:
            return e.code, raw


def call(method, path, body=None, actor="rm.user"):
    req = urllib.request.Request(GW + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method)
    req.add_header("Content-Type", "application/json")
    if actor:
        req.add_header("X-Actor", actor)
    return _send(req)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}")


def must(st, body, what):
    if st not in (200, 201, 202):
        print(f"  HARD ERROR {what}: {st} {str(body)[:400]}")
        print(f"\n{PASS} passed, {FAIL + 1} failed")
        sys.exit(1)
    return body


def dumps(x):
    return json.dumps(x, sort_keys=True)


def pointer(doc, ptr):
    cur = doc
    for part in [p for p in ptr.split("/") if p != ""]:
        part = part.replace("~1", "/").replace("~0", "~")
        cur = cur[int(part)] if isinstance(cur, list) else cur[part]
    return cur


EXPECTED = {
    "REVENUE": 6_840_000_000, "COGS": 4_380_000_000, "OPERATING_EXPENSES": 1_120_000_000,
    "DEPRECIATION": 290_000_000, "INTEREST_EXPENSE": 210_000_000, "TAX": 230_000_000,
    "TOTAL_ASSETS": 7_950_000_000, "CURRENT_ASSETS": 3_260_000_000, "CASH": 540_000_000,
    "CURRENT_LIABILITIES": 1_980_000_000, "SHORT_TERM_DEBT": 760_000_000, "LONG_TERM_DEBT": 1_420_000_000,
    "NET_WORTH": 3_610_000_000, "CFO": 960_000_000,
}


def new_counterparty(tag):
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Renewal Pack {tag} Forgings {TOKEN} Pvt Ltd", "legalForm": "PRIVATE_LTD",
        "registrationNo": f"U29300MH2013PTCR{tag}{TOKEN}", "jurisdiction": "IN-RBI",
        "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN", "listedEntity": False,
        "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    return must(st, cp, "counterparty")


def new_deal(cp, copy_from=None, route=True, structure=None):
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "WORKING_CAPITAL",
        "requestedAmount": 100_000_000, "currency": "INR", "tenorMonths": 12, "purpose": "e2e renewal pack",
        "collateralType": "PROPERTY", "collateralValue": 150_000_000, "secured": True}, actor="rm.user")
    ref = must(st, app, "application")["reference"]
    if structure:
        must(*call("POST", f"/origination/api/applications/{ref}/structure", {"structureType": structure},
                   actor="rm.user"), "structure")
    if copy_from:
        must(*call("POST", f"/origination/api/applications/{ref}/structure/copy-from/{copy_from}", {},
                   actor="rm.user"), "copy the prior deal's structure")
    lines = {k: {"value": float(v), "sourceDocument": "manual", "sourcePage": "1", "coordinates": "manual",
                 "confidence": None} for k, v in EXPECTED.items()}
    must(*call("POST", f"/origination/api/applications/{ref}/spread",
               {"periods": [{"label": "FY2025", "gaap": "IND_AS", "currency": "INR", "lines": lines}]},
               actor="analyst.user"), "spread")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), "confirm spread")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), "rate")
    must(*call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer"), "confirm rating")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), "capital")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), "pricing")
    for metric, op, thr in (("DSCR", ">=", 1.3), ("NET_LEVERAGE", "<=", 3.0)):
        must(*call("POST", f"/decision/api/decisions/{ref}/covenants", {
            "covenantType": "FINANCIAL_MAINTENANCE", "metric": metric, "operator": op, "threshold": thr,
            "testFrequency": "QUARTERLY", "source": "borrower_management_accounts", "curePeriodDays": 30,
            "breachSeverity": "MAJOR", "onBreach": ["notify_RM"]}, actor="analyst.user"), f"covenant {metric}")
    if route:
        must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), "route")
    return ref


def package(ref):
    return must(*call("GET", f"/decision/api/aicam/applications/{ref}/figures-package"), f"figures package {ref}")


def section(pk, key):
    return next((s for s in pk["figureSections"] if s["key"] == key), None)


# risk's summary carries the rating, capital and pricing of record; the decision read carries the routing.
SNAP = ["/risk/api/risk/{ref}", "/risk/api/risk/{ref}/rating",
        "/risk/api/assessments/{ref}/of-record", "/decision/api/decisions/{ref}",
        "/decision/api/decisions/{ref}/covenants", "/decision/api/case/{ref}",
        "/origination/api/applications/{ref}/envelope"]
VOLATILE = re.compile(r'"(timestamp|asOf|generatedAt|readAt|now|fetchedAt|computedAt|ageSeconds|age)"\s*:\s*"?[^,"}]*"?')


def snapshot(ref):
    out = {}
    for p in SNAP:
        st, b = call("GET", p.format(ref=ref))
        out[p] = (st, VOLATILE.sub("", dumps(b)))
    return out


# ================================================================== A. setup
print("== A. setup: a prior deal, its renewal (copied from it) and a non-renewal ==")
cp = new_counterparty("A")
prior = new_deal(cp, structure="SINGLE")
print(f"  prior deal {prior}")
# conditions precedent: seed from the master, clear one, waive one, leave the rest open
must(*call("POST", f"/decision/api/cps/{prior}/seed", actor="credit.ops"), "seed CPs")
cps = must(*call("GET", f"/decision/api/cps/{prior}"), "read CPs")
check("the prior deal holds at least three conditions precedent to work with", len(cps) >= 3, len(cps))
st, b = call("POST", f"/decision/api/cps/{cps[0]['id']}/clear", {"evidenceRef": "DOC-" + str(cps[0]["code"])},
             actor="cad.maker")
check("a prior CP is cleared", st == 200, (st, b))
st, b = call("POST", f"/decision/api/cps/{cps[1]['id']}/waive", {"reason": "e2e renewal pack: waived at sanction"},
             actor="credit.committee")
check("a prior CP is waived", st == 200, (st, b))
# covenant tracking for the prior deal
st, b = call("POST", "/decision/api/covenants/tracking/init",
             {"applicationRef": prior, "startDate": "2026-01-01", "endDate": "2026-12-31"}, actor="credit.ops")
check("covenant tracking initialised for the prior deal", st == 200, (st, b))
# a CAD case with a deviation
st, cad = call("POST", "/decision/api/cad/cases",
               {"applicationRef": prior, "counterpartyName": cp["legalName"], "cpType": "NEW"}, actor="cad.officer")
cad = must(st, cad, "CAD case")
st, dev = call("POST", f"/decision/api/cad/items/{cad['items'][0]['id']}/deviation",
               {"type": "WAIVER", "reason": "e2e renewal pack: valuation report pending"}, actor="cad.officer")
check("a CAD deviation is raised on the prior deal", st == 200, (st, dev))

renewal = new_deal(cp, copy_from=prior)
print(f"  renewal {renewal} (copied from {prior})")
st, run = call("POST", f"/risk/api/assessments/{renewal}/run", {}, actor="analyst.user")
run = must(st, run, "assessment run")
vno = run.get("versionNo")
must(*call("POST", f"/risk/api/assessments/{renewal}/versions/{vno}/confirm", {}, actor="credit.officer"),
     "assessment confirm")
cp_n = new_counterparty("N")
plain_deal = new_deal(cp_n)
print(f"  non-renewal {plain_deal}")

before = {r: snapshot(r) for r in (prior, renewal, plain_deal)}

# ================================================================== B. figures package
print("== B. figures package: each renewal-pack section equals its source, re-read ==")
pk = package(renewal)
pk2 = package(renewal)
check("two reads of the renewal's package are byte-identical", dumps(pk) == dumps(pk2))
keys = [s["key"] for s in pk["figureSections"]]
check("the three renewal-pack sections are present, CPS-only, at orders 995-997",
      all(section(pk, k) and section(pk, k)["replacesModuleSection"] is None
          for k in ("cps.assessment", "cps.prior_conditions", "cps.projection_validation"))
      and [section(pk, k)["order"] for k in ("cps.assessment", "cps.prior_conditions", "cps.projection_validation")]
      == [995, 996, 997], keys)

# cps.assessment == risk's of-record read
st, of_record = call("GET", f"/risk/api/assessments/{renewal}/of-record")
of_record = must(st, of_record, "assessment of record")
a = section(pk, "cps.assessment")
facts = pk["pkg"]["tables"]["assessmentFacts"]
check("cps.assessment is stated (no notStated.assessment) for the renewal", "assessment" not in pk["pkg"]["notStated"],
      pk["pkg"]["notStated"].get("assessment"))
bad = [(r["cells"]["fact"], r["cells"]["value"], of_record.get(r["cells"]["fact"])) for r in facts
       if dumps(r["cells"]["value"]) != dumps(of_record.get(r["cells"]["fact"]))
       or r["endpoint"] != f"/risk/api/assessments/{renewal}/of-record" or r["pointer"] != "/" + r["cells"]["fact"]]
check("every assessment fact equals the of-record read at its pointer (versionNo, status, totals, pack, confirmer ...)",
      facts and not bad and {"versionNo", "status", "totalAssessed", "confirmedBy", "resultSha256"}
      <= {r["cells"]["fact"] for r in facts}, bad[:5])
lines = pk["pkg"]["tables"]["assessmentFacilities"]
bad = []
for r in lines:
    src = pointer(of_record, r["pointer"])
    for k, v in r["cells"].items():
        if dumps(src.get(k)) != dumps(v):
            bad.append((r["pointer"], k, src.get(k), v))
check("every assessed-limit line equals result.facilities[i] of the of-record read",
      lines and len(lines) == len(of_record["result"]["facilities"]) and not bad, (len(lines), bad[:5]))
check("the assessment section's table is the facts table and its markdown names the source",
      a["table"] == facts and "risk-service" in a["markdown"], a["markdown"][:300])

# cps.prior_conditions == the prior deal's registers
pc = section(pk, "cps.prior_conditions")
rows = pk["pkg"]["tables"]["priorConditions"]
check("cps.prior_conditions is stated and names the prior deal",
      "priorConditions" not in pk["pkg"]["notStated"] and prior in pc["markdown"], pk["pkg"]["notStated"])
cp_rows = [r for r in rows if r["cells"]["kind"] == "CONDITION_PRECEDENT"]
cov_rows = [r for r in rows if r["cells"]["kind"] == "COVENANT"]
dev_rows = [r for r in rows if r["cells"]["kind"].startswith("CAD_")]
cps_now = must(*call("GET", f"/decision/api/cps/{prior}"), "re-read CPs")
check("one CP row per prior CP, in the register's order", [r["cells"]["reference"] for r in cp_rows]
      == [c["code"] for c in cps_now], ([r["cells"]["reference"] for r in cp_rows], [c["code"] for c in cps_now]))
bad = []
for r in cp_rows:
    src = pointer(cps_now, r["pointer"])
    if (r["endpoint"] != f"/decision/api/cps/{prior}" or src["code"] != r["cells"]["reference"]
            or src.get("title") != r["cells"]["text"] or src.get("status") != r["cells"]["registerStatus"]
            or src.get("facilityRef") != r["cells"]["facilityRef"]):
        bad.append((r["pointer"], r["cells"], {k: src.get(k) for k in ("code", "title", "status", "facilityRef")}))
check("every CP row equals the CP register at its pointer (code, title, status, facility), re-read", not bad, bad[:3])
CP_MAP = {"CLEARED": "MET", "WAIVED": "WAIVED", "OPEN": "OPEN"}
check("CP status reads MET / WAIVED / OPEN from CLEARED / WAIVED / OPEN (anything else NOT_STATED)",
      all(r["cells"]["status"] == CP_MAP.get(r["cells"]["registerStatus"], "NOT_STATED") for r in cp_rows)
      and {"MET", "WAIVED", "OPEN"} <= {r["cells"]["status"] for r in cp_rows},
      [(r["cells"]["registerStatus"], r["cells"]["status"]) for r in cp_rows])
covs_now = must(*call("GET", f"/decision/api/decisions/{prior}/covenants"), "re-read covenants")
st, tracking = call("GET", f"/decision/api/covenants/tracking/{prior}")
check("one covenant row per prior covenant", len(cov_rows) == len(covs_now) == 2, (len(cov_rows), len(covs_now)))
bad = []
COV_MAP = {"COMPLIANT": "MET", "BREACHED": "BREACHED", "WAIVED": "WAIVED", "SCHEDULED": "OPEN", "EXTENDED": "OPEN",
           "OVERDUE": "OPEN"}
for r in cov_rows:
    cov = next((c for c in covs_now if str(c["id"]) == r["cells"]["reference"]), None)
    if cov is None:
        bad.append(("no covenant", r["cells"]["reference"]))
        continue
    thr = format(__import__("decimal").Decimal(repr(cov["threshold"])).normalize(), "f")
    if r["cells"]["text"] != f"{cov['metric']} {cov['operator']} {thr}, tested {cov['testFrequency']}":
        bad.append(("text", r["cells"]["text"]))
    if r["endpoint"] == f"/decision/api/covenants/tracking/{prior}":
        src = pointer(tracking, r["pointer"])
        if str(src.get("covenantId")) != r["cells"]["reference"] or src.get("status") != r["cells"]["registerStatus"]:
            bad.append(("tracking", r["pointer"], src.get("covenantId"), src.get("status"), r["cells"]))
        # the latest schedule of that covenant (highest id)
        latest = max((s for s in tracking if str(s.get("covenantId")) == r["cells"]["reference"]), key=lambda s: s["id"])
        if latest["id"] != src["id"]:
            bad.append(("not the latest schedule", latest["id"], src["id"]))
    elif r["cells"]["registerStatus"] is not None or r["cells"]["status"] != "NOT_STATED":
        bad.append(("untracked covenant must be NOT_STATED", r["cells"]))
    if r["cells"]["registerStatus"] is not None and r["cells"]["status"] != COV_MAP.get(r["cells"]["registerStatus"],
                                                                                       "NOT_STATED"):
        bad.append(("status mapping", r["cells"]))
check("every covenant row equals its covenant and its latest tracking schedule, re-read; status mapped",
      st == 200 and not bad and all(r["endpoint"].endswith(f"/covenants/tracking/{prior}") for r in cov_rows),
      (st, bad[:3]))
cad_now = must(*call("GET", f"/decision/api/cad/cases/{cad['cadCase']['id']}"), "re-read CAD case")
bad = []
for r in dev_rows:
    src = pointer(cad_now, r["pointer"])
    if (str(src.get("id")) != r["cells"]["reference"] or src.get("reason") != r["cells"]["text"]
            or src.get("status") != r["cells"]["registerStatus"] or r["cells"]["kind"] != "CAD_" + str(src.get("type"))):
        bad.append((r["pointer"], r["cells"], {k: src.get(k) for k in ("id", "reason", "status", "type")}))
check("the CAD deviation row equals the CAD case's deviation at its pointer, re-read; a pending one reads OPEN",
      len(dev_rows) == 1 and not bad and dev_rows[0]["cells"]["status"] == "OPEN", (len(dev_rows), bad[:3]))
check("the prior-conditions section's table is the rows table",
      pc["table"] == rows, (len(pc["table"] or []), len(rows)))

# cps.projection_validation: the 404 rule
pv = section(pk, "cps.projection_validation")
st, pv_live = call("GET", f"/risk/api/risk/{renewal}/projection-validation")
if st == 404:
    print("  PATH  projection validation: NOT_INSTALLED (risk-service answered 404)")
    check("a 404 from projection-validation is NOT_STATED 'projection validation is not installed'",
          pk["pkg"]["notStated"].get("projectionValidation") == NOT_INSTALLED
          and pk["pkg"]["tables"]["projectionValidationLines"] == []
          and f"_Not stated: {NOT_INSTALLED}._" in pv["markdown"]
          and f"Projection validation: not stated — {NOT_INSTALLED}." in pk["text"], pk["pkg"]["notStated"])
elif st == 200:
    print("  PATH  projection validation: READ (risk-service answered 200)")
    bad = []
    for r in pk["pkg"]["tables"]["projectionValidationLines"]:
        src = pointer(pv_live, r["pointer"])
        bad += [(r["pointer"], k) for k, v in r["cells"].items() if dumps(src.get(k)) != dumps(v)]
    check("the projection-validation lines equal the live read, re-read",
          "projectionValidation" not in pk["pkg"]["notStated"]
          and len(pk["pkg"]["tables"]["projectionValidationLines"]) == len(pv_live.get("lines") or []) and not bad,
          bad[:5])
else:
    print(f"  PATH  projection validation: NOT_STATED (risk-service answered {st})")
    check("any other non-200 is NOT_STATED with the upstream's reason (never 'not installed')",
          pk["pkg"]["notStated"].get("projectionValidation", "").startswith(
              "risk-service's projection-validation read could not be read: "), pk["pkg"]["notStated"])

# the non-renewal and no assessment
pn = package(plain_deal)
check("a non-renewal: cps.prior_conditions is NOT_STATED 'not a renewal', no rows",
      pn["pkg"]["notStated"].get("priorConditions") == NOT_A_RENEWAL and pn["pkg"]["tables"]["priorConditions"] == []
      and f"_Not stated: {NOT_A_RENEWAL}._" in section(pn, "cps.prior_conditions")["markdown"]
      and f"Prior-deal conditions: not stated — {NOT_A_RENEWAL}." in pn["text"], pn["pkg"]["notStated"])
st, none_ar = call("GET", f"/risk/api/assessments/{plain_deal}/of-record")
check("no assessment of record (risk answers 404) -> cps.assessment NOT_STATED with that reason, no facts",
      st == 404 and pn["pkg"]["notStated"].get("assessment", "").startswith(
          f"risk-service holds no confirmed facility assessment of record for {plain_deal}")
      and pn["pkg"]["tables"]["assessmentFacts"] == [] and pn["pkg"]["tables"]["assessmentFacilities"] == []
      and section(pn, "cps.assessment")["table"] is None, (st, pn["pkg"]["notStated"].get("assessment")))
check("the prior deal itself (not copied from anything) is not a renewal",
      package(prior)["pkg"]["notStated"].get("priorConditions") == NOT_A_RENEWAL)

# ================================================================== C. proposals
print("== C. proposals: RENEWAL_CAM renders the renewal pack; FULL_CAM is unchanged by it ==")


def preview(ref, fmt):
    return must(*call("GET", f"/decision/api/decisions/{ref}/credit-proposal/preview?format={fmt}",
                      actor="credit.ops"), f"preview {fmt} {ref}")


def drop_sections(md, headings):
    """The markdown with each named `## ` section removed (heading up to the next `## ` heading)."""
    out, skip = [], False
    for ln in md.split("\n"):
        if ln.startswith("## "):
            skip = ln in headings
        if not skip:
            out.append(ln)
    return "\n".join(out)


rr = preview(renewal, "RENEWAL_CAM")
check("RENEWAL_CAM resolves (format code) and lists the three renewal sections",
      rr["format"] == "RENEWAL_CAM" and all(h in rr["markdown"] for h in RENEWAL_HEADINGS), rr.get("format"))
def md_section(md, heading):
    """The `## heading` section of a markdown document (up to the next `## `), or None when it is absent."""
    i = md.find(heading + "\n")
    if i < 0:
        return None
    j = md.find("\n## ", i + len(heading))
    return md[i:] if j < 0 else md[i:j]


sa = md_section(rr["markdown"], RENEWAL_HEADINGS[0]) or ""
want_lines = [f"- **versionNo:** {of_record['versionNo']}", f"- **status:** {of_record['status']}",
              f"- **confirmedBy:** {of_record['confirmedBy']}", f"- **runBy:** {of_record['runBy']}",
              f"- **resultSha256:** {of_record['resultSha256']}"]
check("RENEWAL_CAM's assessment section quotes the of-record read's own facts (version, status, runner, confirmer, "
      "result hash), inside that section",
      sa and all(w in sa.split("\n") for w in want_lines), [w for w in want_lines if w not in sa.split("\n")] or sa[:400])
check("RENEWAL_CAM's assessment section has one table row per assessed facility, each naming its facility and status",
      sa and all(any(ln.startswith(f"| {f['facilityRef']} | ") and f" | {f['status']} | " in ln for ln in sa.split("\n"))
                 for f in of_record["result"]["facilities"]), sa[:600])
seg = md_section(rr["markdown"], RENEWAL_HEADINGS[1]) or ""
table_lines = [ln for ln in seg.split("\n") if ln.startswith("| ")]
missing = [r["cells"] for r in rows
           if not any(ln.startswith(f"| {r['cells']['kind']} | {r['cells']['reference']} | ")
                      and f" | {r['cells']['status']} | " in ln
                      and ln.rstrip().endswith(f" | {r['endpoint']}{r['pointer']} |") for ln in table_lines)]
check("RENEWAL_CAM's prior-deal section names the prior deal and has one table row per package row (kind, reference, "
      "status and source pointer on the same line)",
      f"**Prior deal:** {prior}" in seg and len(table_lines) == len(rows) + 1 and not missing,
      (len(table_lines), len(rows), missing[:3]))
seg = md_section(rr["markdown"], RENEWAL_HEADINGS[2])
if pk["pkg"]["notStated"].get("projectionValidation"):
    check("RENEWAL_CAM's projection-validation section states the same reason as the package",
          seg is not None and f"_Not stated — {pk['pkg']['notStated']['projectionValidation']}._" in seg, seg)
else:
    check("RENEWAL_CAM's projection-validation section quotes the read's status and one row per line",
          seg is not None and f"- **Status:** {pv_live.get('status')}" in seg
          and len([ln for ln in seg.split("\n") if ln.startswith("| ")]) == len(pv_live.get("lines") or []) + 1, seg)

nr = preview(plain_deal, "RENEWAL_CAM")
nf = preview(plain_deal, "FULL_CAM")
check("for a non-renewal, RENEWAL_CAM reads 'Not stated — not a renewal.' for the prior deal",
      f"_Not stated — {NOT_A_RENEWAL}._" in nr["markdown"], nr["markdown"][nr["markdown"].find(RENEWAL_HEADINGS[1]):][:200])
check("for a non-renewal, RENEWAL_CAM minus its three renewal sections is byte-identical to FULL_CAM",
      drop_sections(nr["markdown"], RENEWAL_HEADINGS) == nf["markdown"],
      [ln for ln in set(drop_sections(nr["markdown"], RENEWAL_HEADINGS).split("\n")) ^ set(nf["markdown"].split("\n"))][:6])
check("FULL_CAM carries none of the renewal sections, and its section list equals RENEWAL_CAM's without them",
      not any(h in nf["markdown"] for h in RENEWAL_HEADINGS)
      and nf["sections"] == [s for s in nr["sections"] if s not in ("Facility Assessment of Record",
                                                                      "Prior Deal — Condition & Covenant Compliance",
                                                                      "Projection Validation")], (nf["sections"], nr["sections"]))
st, conduct = call("GET", f"/portfolio/api/portfolio/conduct/obligors/{cp_n['reference']}")
ac = md_section(nf["markdown"], "## Account conduct (banking summary)") or ""
if st == 200 and conduct.get("stated"):
    check("FULL_CAM account conduct quotes the core-banking read", "**Core-banking account conduct**" in ac, ac[:300])
else:
    note = (conduct or {}).get("notStated") if isinstance(conduct, dict) else None
    check("FULL_CAM account conduct states the core-banking read as not stated, with portfolio's own note for this "
          "deal's counterparty", st == 200 and note and f"_Core-banking account conduct: not stated — {note}._" in ac,
          (st, note, ac[:400]))
check("the old 'conduct feed is not wired' sentence is gone", "not wired" not in ac, ac[:300])

# ================================================================== D. byte-identical figures of record
print("== D. rating, pricing, capital, the assessment of record, routing and the case view are byte-identical ==")
for r in (prior, renewal, plain_deal):
    now = snapshot(r)
    moved = [p for p in SNAP if before[r][p] != now[p]]
    want = {p: (404 if p.endswith("/of-record") and r != renewal else 200) for p in SNAP}
    check(f"every snapshot read answered as expected (200; of-record 404 only where none is confirmed) ({r})",
          all(before[r][p][0] == want[p] for p in SNAP), [(p, before[r][p][0]) for p in SNAP if before[r][p][0] != want[p]])
    check(f"figures of record byte-identical after the packages and previews ({r})", not moved,
          [(p, before[r][p][1][:200], now[p][1][:200]) for p in moved][:2])

# ================================================================== E. the seeded payload through the API
print("== E. the seeded RENEWAL_CAM payload re-submitted through the master API is accepted ==")
st, seeded = call("GET", "/config/api/masters/PROPOSAL_FORMAT/RENEWAL_CAM", actor=None)
seeded = must(st, seeded, "seeded RENEWAL_CAM")
check("RENEWAL_CAM is seeded ACTIVE, explicit-pick (no segment), illustrative, and lists the three sections after "
      "account_conduct",
      seeded.get("status") == "ACTIVE" and not seeded["payload"].get("segment")
      and seeded["payload"].get("illustrative") is True
      and [s["key"] for s in seeded["payload"]["sections"]][
          [s["key"] for s in seeded["payload"]["sections"]].index("account_conduct") + 1:][:3] == list(RENEWAL_KEYS),
      seeded.get("payload"))
st, rec = call("POST", "/config/api/masters/PROPOSAL_FORMAT",
               {"recordKey": "RENEWAL_CAM", "jurisdiction": None, "payload": seeded["payload"]}, actor="config.maker")
check("re-submitting the seeded payload is accepted (200, pending approval)", st == 200
      and (rec or {}).get("status") == "PENDING_APPROVAL", (st, rec))
if st == 200 and rec and rec.get("id"):
    st2, rj = call("POST", f"/config/api/masters/records/{rec['id']}/reject?comment=e2e+renewal+pack+probe",
                   {"reason": "e2e renewal pack probe"}, actor="config.checker")
    check("the probe is rejected, leaving the seeded record of record", st2 == 200, (st2, rj))
st, again = call("GET", "/config/api/masters/PROPOSAL_FORMAT/RENEWAL_CAM", actor=None)
check("RENEWAL_CAM of record is unchanged by the probe", st == 200 and dumps(again) == dumps(seeded),
      (st, (again or {}).get("version"), seeded.get("version")))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
