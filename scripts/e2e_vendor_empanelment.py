#!/usr/bin/env python3
"""
U4 lane c: agency empanelment on VALUATION_AGENCY / CHARGE_AGENCY and third-party report requests assigned to an
empanelled agency, on a PRIVATE stack (scripts/_islamic_fixture.py over _ai_safety_harness.Stack, OS-assigned ports,
all twelve *_SERVICE_URLs pinned), driven through its gateway.

  1. the `empanelment` block validator (400 for each problem); the three shipped payloads re-submitted unchanged pass,
     and the shipped records stay byte-identical;
  2. request refusals, each writing nothing (X-Actor, non-person, no role, an RM, a body date, OTHER_LENDER_SANCTION,
     a collateral not on the deal, unknown / out-of-scope agency, LEGAL_TITLE, the legacy record, empanelled false,
     the period's boundaries (inclusive), a suspension, a kind not served, a stored block made invalid, a COLLATERAL
     rotation with no collateral);
  3. an assignment pins the agency key + version, the panel basis and the rotation basis;
  4. rotation: COLLATERAL maxConsecutive 2, CANCELLED not counted, another agency resets the run, COUNTERPARTY across
     two applications of one counterparty;
  5. concurrency: two parallel requests for one subject give one row and one 409;
  6. cancel: a reason; a CANCELLED request 409 REPORT_REQUEST_NOT_OPEN;
  7. a suspension authored after assignment leaves the request REQUESTED and reads agencyNow AGENCY_SUSPENDED;
  8. the next-agency proposal: deterministic, never an ineligible agency, writes nothing;
 11. figures of record (collaterals, reports, findings, observations, the application, its locks) byte-identical;
  9. the analyse link: a mismatch 409 before any file read, the request's kind used, requestId + reanalyse 400, a
     match RECEIVED, a second 409, two in parallel link one, a re-analysis carries the link, the issuer signal, the
     shape without requestId unchanged; and (§6) a cancel and an analyse of one request in parallel: one wins;
 and last, with config-service stopped, a request is 502 and writes nothing.
 (§10, the rows-present proof of V106.542, runs scripts/e2e_flyway_migration.py over a cut-populated store.)

Run:  python3 scripts/e2e_vendor_empanelment.py        (needs the jars: mvn -DskipTests clean package)
"""
import datetime
import json
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import _islamic_fixture as F  # noqa: E402
from _islamic_fixture import msg, g, must  # noqa: E402

R = H.Results()
TODAY = datetime.date.today()
DAY = datetime.timedelta(days=1)
KINDS3 = ["VALUATION", "STOCK_AUDIT", "INSPECTION"]
SVC_OPS, AI_OPS = "vendor.service.ops", "vendor.ai.ops"   # hold CREDIT_OPS: only the principal kind refuses them
RM_OPS = "vendor.rm.ops"   # holds RM AND CREDIT_OPS: refused only as the counterparty's RM of record (u4c-backend-2)


def check(name, cond, detail=""):
    R.check(name, cond, detail)


def iso(dt):
    return dt.isoformat()


def master_in(mtype, key, payload, jurisdiction=None, approve=True, maker="config.admin", checker="config.checker"):
    st, rec = g("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": jurisdiction,
                                                         "payload": payload}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return g("POST", f"/config/api/masters/records/{rec.get('id')}/approve", actor=checker)


def agency(name, block=None, empanelled=True):
    p = {"name": name, "empanelled": empanelled}
    if block is not None:
        p["empanelment"] = block
    return p


def block(**over):
    b = {"from": "2020-01-01", "reportKinds": list(KINDS3)}
    b.update(over)
    return {k: v for k, v in b.items() if v is not None}


def active_record(mtype, key):
    st, rows = g("GET", f"/config/api/masters/{mtype}", actor=None)
    return next((r for r in rows or [] if r.get("recordKey") == key and r.get("status") == "ACTIVE"), None)


def collateral(ref, value=500_000):
    return must(*g("POST", f"/origination/api/applications/{ref}/collaterals",
                   {"collateralType": "PROPERTY", "description": "Warehouse, plot 7", "marketValue": value,
                    "haircut": 0.3, "owner": "Borrower", "location": "Manama", "perfectionStatus": "PERFECTED"},
                   actor="rm.user"), f"collateral {ref}")["id"]


def request(ref, body, actor="credit.ops"):
    return g("POST", f"/origination/api/applications/{ref}/report-requests", body, actor=actor)


def cancel(rid, reason, actor="credit.ops"):
    return g("POST", f"/origination/api/report-requests/{rid}/cancel",
             {"reason": reason} if reason is not None else {}, actor=actor)


def listing(ref):
    return must(*g("GET", f"/origination/api/applications/{ref}/report-requests", actor="credit.ops"), "list")


def next_agency(ref, kind, coll=None):
    q = f"?reportKind={kind}" + (f"&collateralId={coll}" if coll else "")
    return g("GET", f"/origination/api/applications/{ref}/report-requests/next-agency{q}", actor="credit.ops")


def alternatives(m):
    """The agencies a rotation refusal names as accepted for the same request today."""
    marker = "accepted for this request today: "
    if marker not in m:
        return []
    return [a.strip() for a in m.split(marker, 1)[1].split(". Nothing", 1)[0].split(",")]


def count(table):
    with F.db("origination") as db:
        return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def request_rows():
    return count("third_party_report_requests")


def figures(ref):
    out = {"rows:" + t: count(t) for t in ("third_party_reports", "report_findings", "report_observations",
                                           "other_lender_exposures")}
    for k, path in (("collaterals", f"/origination/api/applications/{ref}/collaterals"),
                    ("app", f"/origination/api/applications/{ref}"),
                    ("locks", f"/origination/api/applications/{ref}/locks"),
                    ("reports", f"/origination/api/applications/{ref}/third-party-reports")):
        st, b = g("GET", path, actor="credit.ops")
        out[k] = [st, b]
    return H.canon(out)


def run():
    stack = F.boot("vendor-empanelment")
    F.bind(stack, check)
    try:
        F.setup()
        must(*master_in("ACTOR_ROLE", SVC_OPS, {"displayName": "Vendor suite service", "roles": ["CREDIT_OPS"],
                                                "principalKind": "SERVICE"}), "declared SERVICE with CREDIT_OPS")
        must(*master_in("ACTOR_ROLE", AI_OPS, {"displayName": "Vendor suite AI agent",
                                               "roles": ["AI_AGENT", "CREDIT_OPS"]}), "AI agent with CREDIT_OPS")
        must(*master_in("ACTOR_ROLE", RM_OPS, {"displayName": "Vendor suite RM with an ops role",
                                               "roles": ["RM", "CREDIT_OPS"]}), "a person holding RM and CREDIT_OPS")
        for svc in ("origination", "config"):
            H.call(F.STACK.url(svc), "POST", "/api/governance/rbac/cache/invalidate", actor="config.admin")

        # ------------------------------------------------------------ §1 the validator
        print("\n-- §1 the empanelment block validator --")
        shipped = {k: active_record(t, k) for t, k in (("VALUATION_AGENCY", "ARGUS_VALUERS"),
                                                       ("CHARGE_AGENCY", "MCA_ROC"), ("CHARGE_AGENCY", "EIRC"))}
        bad = (
            ("VALUATION_AGENCY", "to before from", block(**{"from": "2027-02-01", "to": "2027-01-01"})),
            ("VALUATION_AGENCY", "a suspension outside the period",
             block(**{"from": "2027-01-01", "to": "2027-12-31",
                      "suspensions": [{"from": "2026-12-01", "to": "2027-01-10", "reason": "audit pending"}]})),
            ("VALUATION_AGENCY", "overlapping suspensions",
             block(suspensions=[{"from": "2027-03-01", "to": "2027-03-31", "reason": "audit pending"},
                                {"from": "2027-03-15", "to": "2027-04-15", "reason": "licence review"}])),
            ("VALUATION_AGENCY", "a suspension reason under five characters",
             block(suspensions=[{"from": "2027-03-01", "to": "2027-03-31", "reason": "no"}])),
            ("VALUATION_AGENCY", "empty reportKinds", block(reportKinds=[])),
            ("VALUATION_AGENCY", "reportKinds naming LEGAL_TITLE", block(reportKinds=["VALUATION", "LEGAL_TITLE"])),
            ("CHARGE_AGENCY", "reportKinds on a charge agency", block()),
            ("VALUATION_AGENCY", "maxConsecutive 0", block(rotation={"subject": "COLLATERAL", "maxConsecutive": 0})),
            ("VALUATION_AGENCY", "maxConsecutive 11", block(rotation={"subject": "COLLATERAL", "maxConsecutive": 11})),
            ("VALUATION_AGENCY", "an unknown key inside the block", block(capacity=10)),
            ("VALUATION_AGENCY", "no from", block(**{"from": None})),
        )
        for mtype, label, b in bad:
            st, body = master_in(mtype, "PROBE_AGENCY", agency("Agency Probe", b), approve=False)
            check(f"§1 a {mtype} with {label} is 400", st == 400 and "empanelment" in msg(body),
                  f"{st} {msg(body)[:240]}")
        for (t, k), rec in zip((("VALUATION_AGENCY", "ARGUS_VALUERS"), ("CHARGE_AGENCY", "MCA_ROC"),
                                ("CHARGE_AGENCY", "EIRC")), shipped.values()):
            st, body = master_in(t, k, rec["payload"], jurisdiction=rec.get("jurisdiction"), approve=False)
            check(f"§1 the shipped {t}/{k} payload re-submitted unchanged passes the gate", st == 200,
                  f"{st} {msg(body)[:200]}")
            if st == 200:
                g("POST", f"/config/api/masters/records/{body.get('id')}/reject",
                  {"reason": "e2e: re-submission probe only"}, actor="config.checker")
        after = {k: active_record(t, k) for t, k in (("VALUATION_AGENCY", "ARGUS_VALUERS"),
                                                     ("CHARGE_AGENCY", "MCA_ROC"), ("CHARGE_AGENCY", "EIRC"))}
        check("§1 ARGUS_VALUERS / MCA_ROC / EIRC stay byte-identical", H.canon(after) == H.canon(shipped),
              json.dumps(after)[:300])

        # the agencies the suite uses (BH-CBB records, so the deal's jurisdiction)
        J = F.BH
        rot2 = block(rotation={"subject": "COLLATERAL", "maxConsecutive": 2})
        recs = {}
        for key, payload, j in (
                ("AGENCY_A", agency("Agency A", rot2), J),
                ("AGENCY_B", agency("Agency B", rot2), J),
                ("AGENCY_C", agency("Agency C", block(rotation={"subject": "COUNTERPARTY", "maxConsecutive": 2})), J),
                ("AGENCY_PLAIN", agency("Agency Plain", block()), J),
                ("AGENCY_OFF", agency("Agency Off", block(), empanelled=False), J),
                ("AGENCY_FROM_TOMORROW", agency("Agency Later", block(**{"from": iso(TODAY + DAY)})), J),
                ("AGENCY_FROM_TODAY", agency("Agency Today", block(**{"from": iso(TODAY)})), J),
                ("AGENCY_TO_YESTERDAY", agency("Agency Ended", block(**{"from": "2020-01-01",
                                                                         "to": iso(TODAY - DAY)})), J),
                ("AGENCY_TO_TODAY", agency("Agency Ending", block(**{"from": "2020-01-01", "to": iso(TODAY)})), J),
                ("AGENCY_SUSPENDED", agency("Agency Suspended", block(
                    suspensions=[{"from": iso(TODAY - DAY), "to": iso(TODAY + DAY),
                                  "reason": "licence under review"}])), J),
                ("AGENCY_VAL_ONLY", agency("Agency Valuation", block(reportKinds=["VALUATION"])), J),
                ("AGENCY_PLANT", agency("Agency Planted", block()), J),
                ("AGENCY_LATER_SUSP", agency("Agency Later Suspended", block()), J),
                ("AGENCY_INDIA", agency("Agency India", block()), "IN-RBI"),
                # u4c-suites-docs-6: the order of the panel verdict, each one ineligible
                ("AGENCY_OFF_NO_BLOCK", agency("Agency Off Unstated", None, empanelled=False), J),
                ("AGENCY_SUSP_VAL_ONLY", agency("Agency Suspended Valuation", block(
                    reportKinds=["VALUATION"], suspensions=[{"from": iso(TODAY - DAY), "to": iso(TODAY + DAY),
                                                             "reason": "licence under review"}])), J),
                ("AGENCY_ENDED_VAL_ONLY", agency("Agency Ended Valuation", block(
                    reportKinds=["VALUATION"], **{"from": "2020-01-01", "to": iso(TODAY - DAY)})), J)):
            recs[key] = must(*master_in("VALUATION_AGENCY", key, payload, jurisdiction=j), f"agency {key}")

        # ------------------------------------------------------------ §2 refusals
        print("\n-- §2 request refusals: each writes nothing --")
        cp = F.make_party("VendorMain")
        main = F.make_app(cp, "TERM_LOAN", 1_000_000, tenor=36)
        coll = collateral(main)
        other = F.make_app(F.make_party("VendorOther"), "TERM_LOAN", 1_000_000, tenor=36)
        foreign_coll = collateral(other)
        good = {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN"}
        n0 = request_rows()
        fig0 = figures(main)
        refusals = (
            ("without X-Actor is 400", request(main, good, actor=None), 400, "X-Actor"),
            ("by a SERVICE principal is 403", request(main, good, actor="system.decision-service"), 403, None),
            ("by a declared SERVICE holding CREDIT_OPS is 403 (a person's act)", request(main, good, actor=SVC_OPS),
             403, "person's act"),
            ("by an AI agent holding CREDIT_OPS is 403 (a person's act)", request(main, good, actor=AI_OPS),
             403, "person's act"),
            ("by a principal with no role is 403", request(main, good, actor="analyst.user"), 403, None),
            ("by the RM is 403 (valuer choice is kept from the deal's owner)", request(main, good, actor="rm.user"),
             403, None),
            ("with a body date is 400", request(main, dict(good, requestDate=iso(TODAY - 30 * DAY))), 400, "date"),
            ("with an unknown key is 400", request(main, dict(good, fee=10)), 400, None),
            ("for OTHER_LENDER_SANCTION is 400", request(main, dict(good, reportKind="OTHER_LENDER_SANCTION")),
             400, "OTHER_LENDER_SANCTION"),
            ("naming a collateral not on the deal is 400", request(main, dict(good, collateralId=foreign_coll)),
             400, "is not on application"),
            ("naming an unknown agency is 404", request(main, dict(good, agencyKey="AGENCY_NONE")), 404, None),
            ("naming another jurisdiction's agency is 409 AGENCY_OUT_OF_SCOPE",
             request(main, dict(good, agencyKey="AGENCY_INDIA")), 409, "AGENCY_OUT_OF_SCOPE"),
            ("for LEGAL_TITLE is 409 REPORT_KIND_HAS_NO_PANEL", request(main, dict(good, reportKind="LEGAL_TITLE")),
             409, "REPORT_KIND_HAS_NO_PANEL"),
            ("to the legacy ARGUS_VALUERS (empanelled true, no block) is 409 AGENCY_EMPANELMENT_NOT_STATED",
             request(main, dict(good, agencyKey="ARGUS_VALUERS")), 409, "AGENCY_EMPANELMENT_NOT_STATED"),
            ("to an agency with empanelled false is 409 AGENCY_NOT_EMPANELLED",
             request(main, dict(good, agencyKey="AGENCY_OFF")), 409, "AGENCY_NOT_EMPANELLED"),
            ("on the day before `from` is 409 AGENCY_NOT_EMPANELLED",
             request(main, dict(good, agencyKey="AGENCY_FROM_TOMORROW")), 409, "AGENCY_NOT_EMPANELLED"),
            ("on the day after `to` is 409 AGENCY_NOT_EMPANELLED",
             request(main, dict(good, agencyKey="AGENCY_TO_YESTERDAY")), 409, "AGENCY_NOT_EMPANELLED"),
            ("inside a suspension is 409 AGENCY_SUSPENDED naming its window and reason",
             request(main, dict(good, agencyKey="AGENCY_SUSPENDED")), 409, "licence under review"),
            ("for a kind the agency does not serve is 409 AGENCY_KIND_NOT_SERVED",
             request(main, dict(good, agencyKey="AGENCY_VAL_ONLY", reportKind="STOCK_AUDIT")), 409,
             "AGENCY_KIND_NOT_SERVED"),
            ("to a COLLATERAL-rotating agency with no collateralId is 409 ROTATION_SUBJECT_NOT_STATED",
             request(main, dict(good, agencyKey="AGENCY_A")), 409, "ROTATION_SUBJECT_NOT_STATED"),
        )
        refusals += (
            ("to an agency with empanelled false AND no block is 409 AGENCY_NOT_EMPANELLED (legacy false before no "
             "block)", request(main, dict(good, agencyKey="AGENCY_OFF_NO_BLOCK")), 409, "AGENCY_NOT_EMPANELLED"),
            ("to a suspended VALUATION-only agency for STOCK_AUDIT is 409 AGENCY_SUSPENDED (suspension before kind)",
             request(main, dict(good, agencyKey="AGENCY_SUSP_VAL_ONLY", reportKind="STOCK_AUDIT")), 409,
             "AGENCY_SUSPENDED"),
            ("to an ended VALUATION-only agency for STOCK_AUDIT is 409 AGENCY_NOT_EMPANELLED (period before kind)",
             request(main, dict(good, agencyKey="AGENCY_ENDED_VAL_ONLY", reportKind="STOCK_AUDIT")), 409,
             "AGENCY_NOT_EMPANELLED"),
        )
        for label, (st, b), want, needle in refusals:
            check(f"§2 a request {label}", st == want and (needle is None or needle in msg(b)), f"{st} {msg(b)[:260]}")
        st, b = request(main, dict(good, agencyKey="AGENCY_SUSPENDED"))
        check("§2 ...the suspension refusal is AGENCY_SUSPENDED with its window",
              "AGENCY_SUSPENDED" in msg(b) and iso(TODAY - DAY) in msg(b) and iso(TODAY + DAY) in msg(b),
              msg(b)[:300])
        planted = recs["AGENCY_PLANT"]
        bad_payload = agency("Agency Planted", block(reportKinds=["LEGAL_TITLE"]))
        F.set_master_payload(planted["id"], bad_payload)
        st, b = request(main, dict(good, agencyKey="AGENCY_PLANT"))
        check("§2 an agency whose stored block was made invalid after approval is 409 AGENCY_RECORD_INVALID",
              st == 409 and "AGENCY_RECORD_INVALID" in msg(b), f"{st} {msg(b)[:240]}")
        check("§2 ...and none of the refusals wrote a request row", request_rows() == n0, f"{n0} -> {request_rows()}")

        print("\n-- §2 the RM of record never assigns the agency, whatever other role they hold --")
        xcp = F.make_party("VendorRmOps")
        xapp = F.make_app(xcp, "TERM_LOAN", 1_000_000, tenor=36)
        asg = must(*g("POST", f"/counterparty/api/initiation/counterparties/{xcp['id']}/ownership/request",
                      {"toRm": RM_OPS, "mode": "ASSIGN", "note": "e2e: coverage change"}, actor="rm.user"),
                   "assign the counterparty to the RM with an ops role")
        must(*g("POST", f"/counterparty/api/initiation/ownership/{asg['id']}/decision?accept=true", actor=RM_OPS),
             "the receiving RM accepts")
        st, xv = g("GET", f"/counterparty/api/counterparties/{xcp['id']}", actor="rm.user")
        check("§2 the ownership ASSIGN / accept makes that person the counterparty's RM of record",
              st == 200 and (xv or {}).get("rmId") == RM_OPS, f"{st} {(xv or {}).get('rmId')}")
        n = request_rows()
        st, b = request(xapp, good, actor=RM_OPS)
        check("§2 their request on their own counterparty's deal is 403 naming the RM of record, nothing written",
              st == 403 and "RM of record" in msg(b) and request_rows() == n, f"{st} {msg(b)[:260]}")
        st, b = request(main, good, actor=RM_OPS)
        check("§2 ...while the same person's request on a deal they do not own is 200 (the ops role stands)",
              st == 200 and b.get("status") == "REQUESTED", f"{st} {msg(b)[:240]}")
        if st == 200:
            must(*cancel(b["id"], "e2e: control request only"), "cancel the control request")

        print("\n-- §2 the period's boundaries are inclusive --")
        for key, kind in (("AGENCY_FROM_TODAY", "VALUATION"), ("AGENCY_TO_TODAY", "STOCK_AUDIT")):
            st, b = request(main, {"reportKind": kind, "agencyKey": key})
            check(f"§2 {key}: the boundary day itself is empanelled (200)", st == 200 and b.get("status") == "REQUESTED",
                  f"{st} {msg(b)[:200]}")

        # ------------------------------------------------------------ §3 pins
        print("\n-- §3 the assignment pins --")
        st, r3 = request(main, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_PLAIN", "note": "site visit"})
        pb, rb = (r3 or {}).get("panelBasis") or {}, (r3 or {}).get("rotationBasis") or {}
        check("§3 the request pins the agency key + version, the request date (the server's) and the panel basis",
              st == 200 and r3.get("agencyKey") == "AGENCY_PLAIN" and r3.get("agencyVersion") == recs["AGENCY_PLAIN"].get("version")
              and r3.get("requestDate") == iso(TODAY) and r3.get("agencyAtRequest") == "EMPANELLED" and pb,
              f"{st} {json.dumps(r3)[:400]}")
        check("§3 ...and the rotation basis NOT_STATED_ON_RECORD when the record states no rule",
              rb.get("rule") == "NOT_STATED_ON_RECORD", json.dumps(rb)[:200])

        # ------------------------------------------------------------ §4 rotation
        print("\n-- §4 rotation --")
        rotapp = F.make_app(F.make_party("VendorRotation"), "TERM_LOAN", 1_000_000, tenor=36)
        rc = collateral(rotapp)
        ids = []
        for kind in KINDS3[:2]:
            ids.append(must(*request(rotapp, {"reportKind": kind, "agencyKey": "AGENCY_A", "collateralId": rc}),
                            f"{kind} to A")["id"])
        n = request_rows()
        st, b = request(rotapp, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_A", "collateralId": rc})
        check("§4 COLLATERAL, maxConsecutive 2: the third consecutive request to Agency A is 409 "
              "AGENCY_ROTATION_REQUIRED naming 2 / 2 and Agency B",
              st == 409 and "AGENCY_ROTATION_REQUIRED" in msg(b) and "2 / 2" in msg(b) and "AGENCY_B" in msg(b)
              and request_rows() == n, f"{st} {msg(b)[:300]}")
        must(*cancel(ids[1], "duplicate instruction"), "cancel the second")
        st, b = request(rotapp, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_A", "collateralId": rc})
        check("§4 a CANCELLED request does not count: after cancelling one, Agency A may be assigned again",
              st == 200 and (b.get("rotationBasis") or {}).get("consecutive") == 1, f"{st} {msg(b)[:300]}")
        st, b = request(rotapp, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_A", "collateralId": rc})
        check("§4 ...and the run is 2 again after that (refused)", st == 409 and "AGENCY_ROTATION_REQUIRED" in msg(b),
              f"{st} {msg(b)[:200]}")
        rc2 = collateral(rotapp, 300_000)
        must(*request(rotapp, {"reportKind": "VALUATION", "agencyKey": "AGENCY_A", "collateralId": rc2}), "A on c2")
        must(*request(rotapp, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_B", "collateralId": rc2}), "B on c2")
        st, b = request(rotapp, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_A", "collateralId": rc2})
        check("§4 Agency B in between resets the run: A, B, A on one collateral is allowed",
              st == 200 and (b.get("rotationBasis") or {}).get("consecutive") == 0, f"{st} {msg(b)[:300]}")
        cpc = F.make_party("VendorCounterparty")
        app1 = F.make_app(cpc, "TERM_LOAN", 1_000_000, tenor=36)
        app2 = F.make_app(cpc, "TERM_LOAN", 800_000, tenor=36)
        must(*request(app1, {"reportKind": "VALUATION", "agencyKey": "AGENCY_C"}), "C on app1")
        must(*request(app2, {"reportKind": "VALUATION", "agencyKey": "AGENCY_C"}), "C on app2")
        st, b = request(app1, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_C"})
        check("§4 COUNTERPARTY subject: the run spans two applications of one counterparty (third is 409)",
              st == 409 and "AGENCY_ROTATION_REQUIRED" in msg(b), f"{st} {msg(b)[:300]}")
        alts = alternatives(msg(b))
        check("§4 ...its alternatives are the agencies the same deal-level request would accept: AGENCY_PLAIN, and "
              "neither COLLATERAL-rotating AGENCY_A nor AGENCY_B", "AGENCY_PLAIN" in alts and "AGENCY_A" not in alts
              and "AGENCY_B" not in alts, msg(b)[:400])
        alt_cp = F.make_party("VendorAlternatives")
        alt_app = F.make_app(alt_cp, "TERM_LOAN", 1_000_000, tenor=36)
        c1, c2 = collateral(alt_app), collateral(alt_app, 300_000)
        for kind, key, cc in (("VALUATION", "AGENCY_A", c1), ("STOCK_AUDIT", "AGENCY_A", c1),
                              ("VALUATION", "AGENCY_C", c2), ("STOCK_AUDIT", "AGENCY_C", c2)):
            must(*request(alt_app, {"reportKind": kind, "agencyKey": key, "collateralId": cc}), f"{kind} {key}")
        st, b = request(alt_app, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_A", "collateralId": c1})
        alts = alternatives(msg(b))
        check("§4 a refusal on collateral c1 names AGENCY_B and not AGENCY_C, whose per-counterparty run is 2 / 2",
              st == 409 and "AGENCY_ROTATION_REQUIRED" in msg(b) and "AGENCY_B" in alts and "AGENCY_C" not in alts,
              f"{st} {msg(b)[:400]}")

        # ------------------------------------------------------------ §5 concurrency
        print("\n-- §5 two parallel requests for one subject --")
        par = F.make_app(F.make_party("VendorParallel"), "TERM_LOAN", 1_000_000, tenor=36)
        pc = collateral(par)
        seq = F.make_app(F.make_party("VendorSequential"), "TERM_LOAN", 1_000_000, tenor=36)
        must(*request(seq, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN"}), "first deal-level request")
        n = request_rows()
        st, b = request(seq, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN"})
        check("§5 a second open request for the same subject and kind is 409 REPORT_REQUEST_OPEN and writes nothing",
              st == 409 and "REPORT_REQUEST_OPEN" in msg(b) and request_rows() == n, f"{st} {msg(b)[:200]}")
        n = request_rows()
        results, barrier = [], threading.Barrier(2)

        def race(actor):
            barrier.wait()
            results.append(request(par, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN", "collateralId": pc},
                                   actor=actor))

        ts = [threading.Thread(target=race, args=(a,)) for a in ("credit.ops", "cad.maker")]
        [t.start() for t in ts]
        [t.join(timeout=120) for t in ts]
        codes = sorted(st for st, _ in results)
        check("§5 exactly one 200 and one 409 REPORT_REQUEST_OPEN, one row written",
              codes == [200, 409] and request_rows() == n + 1
              and any(st == 409 and "REPORT_REQUEST_OPEN" in msg(b) for st, b in results),
              f"{codes} {[msg(b)[:120] for _, b in results]} rows {n} -> {request_rows()}")

        # ------------------------------------------------------------ §6 cancel
        print("\n-- §6 cancel --")
        st, b = cancel(ids[0], None)
        check("§6 a cancel without a reason is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = cancel(ids[0], "x")
        check("§6 a cancel with a reason under five characters is 400", st == 400, f"{st} {msg(b)[:200]}")
        st, b = cancel(ids[0], "e2e: valuation withdrawn", actor="rm.user")
        check("§6 a cancel by the RM is 403", st == 403, f"{st} {msg(b)[:200]}")
        st, b = cancel(ids[1], "already cancelled")
        check("§6 a CANCELLED request is 409 REPORT_REQUEST_NOT_OPEN", st == 409 and "REPORT_REQUEST_NOT_OPEN" in msg(b),
              f"{st} {msg(b)[:200]}")

        # ------------------------------------------------------------ §7 a later suspension
        print("\n-- §7 a suspension authored after assignment --")
        ls = must(*request(main, {"reportKind": "VALUATION", "agencyKey": "AGENCY_LATER_SUSP", "collateralId": coll}),
                  "assign the later-suspended agency")
        must(*master_in("VALUATION_AGENCY", "AGENCY_LATER_SUSP", agency("Agency Later Suspended", block(
            suspensions=[{"from": iso(TODAY), "to": iso(TODAY + 10 * DAY), "reason": "complaint under review"}])),
            jurisdiction=J), "suspend later")
        st, v = g("GET", f"/origination/api/report-requests/{ls['id']}", actor="credit.ops")
        check("§7 the request stays REQUESTED and reads agencyAtRequest EMPANELLED, agencyNow AGENCY_SUSPENDED",
              st == 200 and v.get("status") == "REQUESTED" and v.get("agencyAtRequest") == "EMPANELLED"
              and v.get("agencyNow") == "AGENCY_SUSPENDED", f"{st} {json.dumps(v)[:300]}")

        # ------------------------------------------------------------ §8 next agency
        print("\n-- §8 the next-agency proposal --")
        na = F.make_app(F.make_party("VendorNext"), "TERM_LOAN", 1_000_000, tenor=36)
        nc = collateral(na)
        n = request_rows()
        st1, p1 = next_agency(na, "VALUATION", nc)
        st2, p2 = next_agency(na, "VALUATION", nc)
        rows = {r.get("agencyKey"): r for r in (p1 or {}).get("agencies") or []}
        prop = (p1 or {}).get("proposal")
        check("§8 the proposal is deterministic run to run", st1 == st2 == 200 and H.canon(p1) == H.canon(p2),
              f"{st1} {st2}")
        check("§8 ...it is an eligible agency (never the suspended, ended, legacy or kind-excluded one)",
              prop is not None and rows.get(prop, {}).get("eligible") is True
              and prop not in ("AGENCY_SUSPENDED", "AGENCY_TO_YESTERDAY", "ARGUS_VALUERS", "AGENCY_OFF",
                               "AGENCY_FROM_TOMORROW", "AGENCY_INDIA", "AGENCY_PLANT"),
              f"{prop} {json.dumps(rows.get(prop))[:200]}")
        check("§8 ...every ineligible agency is marked so with its reason", all(
            rows.get(k, {}).get("eligible") is False for k in ("AGENCY_SUSPENDED", "AGENCY_TO_YESTERDAY",
                                                                 "ARGUS_VALUERS", "AGENCY_OFF", "AGENCY_PLANT")),
              json.dumps({k: rows.get(k, {}).get("panel") for k in rows})[:400])
        check("§8 ...it is advisory and deterministic, and writes nothing",
              p1.get("advisory") is True and p1.get("basis") == "DETERMINISTIC" and request_rows() == n, "")
        # on §4's collateral Agency A's run is 2 / 2: the proposal must exclude it on rotation
        st, pr4 = next_agency(rotapp, "VALUATION", rc)
        r4 = {r.get("agencyKey"): r for r in (pr4 or {}).get("agencies") or []}
        check("§8 where Agency A's run is at its maximum, A is AGENCY_ROTATION_REQUIRED and ineligible, and is not "
              "proposed", st == 200 and r4.get("AGENCY_A", {}).get("rotation") == "AGENCY_ROTATION_REQUIRED"
              and r4.get("AGENCY_A", {}).get("eligible") is False and pr4.get("proposal") not in (None, "AGENCY_A"),
              f"{st} {json.dumps(r4.get('AGENCY_A'))[:200]} proposal={(pr4 or {}).get('proposal')}")
        # u4c-suites-docs-7: WHICH agency: the least recently assigned for the subject, ties by record key
        nx = F.make_app(F.make_party("VendorOrder"), "TERM_LOAN", 1_000_000, tenor=36)
        xc = collateral(nx)
        must(*request(nx, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN", "collateralId": xc}), "PLAIN on xc")
        must(*request(nx, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_B", "collateralId": xc}), "B on xc")
        st, po = next_agency(nx, "INSPECTION", xc)
        check("§8 after PLAIN then B on a collateral, the proposal is the never-assigned first by key: AGENCY_A",
              st == 200 and po.get("proposal") == "AGENCY_A", f"{st} {(po or {}).get('proposal')}")
        must(*request(nx, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_A", "collateralId": xc}), "A on xc")
        st, po = next_agency(nx, "INSPECTION", xc)
        check("§8 ...once A is assigned there, the proposal is the next never-assigned by key: AGENCY_C",
              st == 200 and po.get("proposal") == "AGENCY_C", f"{st} {(po or {}).get('proposal')}")
        od = F.make_app(F.make_party("VendorOldest"), "TERM_LOAN", 1_000_000, tenor=36)
        od1, od2 = collateral(od), collateral(od, 300_000)
        for kind, key, cc in (("VALUATION", "AGENCY_PLAIN", None), ("STOCK_AUDIT", "AGENCY_C", None),
                              ("INSPECTION", "AGENCY_FROM_TODAY", None), ("VALUATION", "AGENCY_TO_TODAY", od1),
                              ("VALUATION", "AGENCY_VAL_ONLY", od2)):
            body = {"reportKind": kind, "agencyKey": key}
            if cc:
                body["collateralId"] = cc
            must(*request(od, body), f"{key} once")
        st, po = next_agency(od, "VALUATION")
        elig = [r for r in (po or {}).get("agencies") or [] if r.get("eligible")]
        check("§8 at deal level, every eligible agency has been assigned once (each row states lastAssignedRequestId)",
              st == 200 and len(elig) == 5 and all(r.get("lastAssignedRequestId") for r in elig),
              json.dumps([(r.get("agencyKey"), r.get("lastAssignedRequestId")) for r in elig])[:300])
        check("§8 ...and the proposal is the one assigned longest ago: AGENCY_PLAIN",
              po.get("proposal") == "AGENCY_PLAIN", f"{(po or {}).get('proposal')}")

        # ------------------------------------------------------------ §11 figures of record
        print("\n-- §11 figures of record across every request act --")
        check("§11 collaterals, reports, findings, observations, the application and its locks are byte-identical "
              "across every request / cancel act on the deal", figures(main) == fig0,
              "")

        # ------------------------------------------------------------ §9 the analyse link
        print("\n-- §9 the analyse link --")
        orig = F.STACK.url("origination")
        lk = F.make_app(F.make_party("VendorLink"), "TERM_LOAN", 1_000_000, tenor=36)
        lc = collateral(lk)
        val = ("VALUATION REPORT\nName of the valuer: Agency Plain Valuers\nDate of valuation: 15-10-2026\n"
               "Fair market value: BHD 450000\nRealisable value: BHD 400000\n")
        other_val = val.replace("Agency Plain Valuers", "Some Other Valuers")

        def up(name, text):
            return must(*H.upload(orig, lk, name, text.encode(), declared="OTHER", actor="rm.user"), f"upload {name}")

        def analyse(body, actor="credit.ops"):
            return g("POST", f"/origination/api/applications/{lk}/third-party-reports", body, actor=actor)

        rq = must(*request(lk, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN", "collateralId": lc}), "rq")
        doc = up("valuation_agency_plain.txt", val)
        st_q, qdoc = H.upload(orig, lk, "infected.txt", ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-"
                                                         "TEST-FILE!$H+H*").encode(), declared="OTHER", actor="rm.user")
        nrep = count("third_party_reports")
        for label, body in (("a stated kind other than the request's", {"documentId": doc["id"], "collateralId": lc,
                                                                        "reportKind": "STOCK_AUDIT",
                                                                        "requestId": rq["id"]}),
                            ("no collateral where the request names one", {"documentId": doc["id"],
                                                                           "requestId": rq["id"]}),
                            ("a quarantined file and a mismatched kind (the mismatch answers, not the quarantine)",
                             {"documentId": (qdoc or {}).get("id"), "collateralId": lc, "reportKind": "INSPECTION",
                              "requestId": rq["id"]})):
            st, b = analyse(body)
            check(f"§9 {label}: 409 REPORT_REQUEST_MISMATCH", st == 409 and "REPORT_REQUEST_MISMATCH" in msg(b),
                  f"{st} {msg(b)[:240]}")
        rqd = must(*request(lk, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN"}), "deal-level rqd")
        st, b = g("POST", f"/origination/api/applications/{main}/third-party-reports",
                  {"documentId": must(*H.upload(orig, main, "valuation_main.txt", val.encode(), declared="OTHER",
                                                actor="rm.user"), "upload on main")["id"], "requestId": rqd["id"],
                   "reportKind": "VALUATION"},
                  actor="credit.ops")
        check("§9 a (deal-level) request of another application is 409 REPORT_REQUEST_MISMATCH naming "
              "applicationReference", st == 409 and "REPORT_REQUEST_MISMATCH" in msg(b)
              and "applicationReference" in msg(b), f"{st} {msg(b)[:240]}")
        must(*cancel(rqd["id"], "probe request only"), "cancel rqd")
        st, b = analyse({"documentId": doc["id"], "collateralId": lc, "requestId": rq["id"], "reanalyse": True})
        check("§9 requestId with reanalyse is 400", st == 400, f"{st} {msg(b)[:200]}")
        check("§9 ...and none of those wrote a report", count("third_party_reports") == nrep, "")
        st, rp = analyse({"documentId": doc["id"], "collateralId": lc, "requestId": rq["id"]})
        st2, rv = g("GET", f"/origination/api/report-requests/{rq['id']}", actor="credit.ops")
        check("§9 a matching analysis with no reportKind takes the request's kind, links the report and makes the "
              "request RECEIVED", st == 200 and rp.get("reportKind") == "VALUATION" and rp.get("requestId") == rq["id"]
              and rv.get("status") == "RECEIVED" and rv.get("reportId") == rp.get("id"),
              f"{st} {json.dumps(rp)[:200]} {json.dumps(rv)[:200]}")
        st, b = cancel(rq["id"], "probe: already received")
        st2, rv2 = g("GET", f"/origination/api/report-requests/{rq['id']}", actor="credit.ops")
        check("§6 a RECEIVED request cannot be cancelled: 409 REPORT_REQUEST_NOT_OPEN, still RECEIVED naming its report",
              st == 409 and "REPORT_REQUEST_NOT_OPEN" in msg(b) and rv2.get("status") == "RECEIVED"
              and rv2.get("reportId") == rp.get("id"), f"{st} {msg(b)[:200]} {json.dumps(rv2)[:200]}")
        check("§9 the issuer matches the assigned agency: no issuer signal",
              bool(rp.get("issuer")) and not any("issuer differs" in x for x in rp.get("signals") or []), json.dumps(rp.get("signals"))[:300])
        doc2 = up("valuation_second.txt", val + "Note: second copy\n")
        st, b = analyse({"documentId": doc2["id"], "collateralId": lc, "requestId": rq["id"]})
        check("§9 a second analysis naming a RECEIVED request is 409 REPORT_REQUEST_NOT_OPEN",
              st == 409 and "REPORT_REQUEST_NOT_OPEN" in msg(b), f"{st} {msg(b)[:200]}")
        st, re_ = analyse({"documentId": doc["id"], "collateralId": lc, "reanalyse": True})
        st2, rv = g("GET", f"/origination/api/report-requests/{rq['id']}", actor="credit.ops")
        check("§9 a re-analysis of the linked file (no requestId) carries the link: the request stays RECEIVED and "
              "names the new report", st == 200 and re_.get("id") != rp.get("id") and re_.get("requestId") == rq["id"]
              and rv.get("status") == "RECEIVED" and rv.get("reportId") == re_.get("id"), f"{st} {json.dumps(rv)[:240]}")
        with F.db("origination") as db:
            linked = db.execute("SELECT request_id FROM third_party_reports WHERE id = ?", (re_.get("id"),)).fetchone()
        check("§9 the new report row stores request_id", linked and linked[0] == rq["id"], str(linked))
        with F.db("origination") as db:
            col = [r for r in db.execute("PRAGMA table_info(third_party_reports)") if r[1] == "request_id"]
        check("§9 third_party_reports.request_id is nullable with NO default: a report stored before the link answers "
              "no request (NULL), never a made-up id", len(col) == 1 and col[0][3] == 0 and col[0][4] is None,
              str(col))
        nrep = count("third_party_reports")
        lc2 = collateral(lk, 200_000)
        for label, body, field in (
                ("a stated kind other than the request's", {"documentId": doc["id"], "collateralId": lc,
                                                            "reanalyse": True, "reportKind": "STOCK_AUDIT"},
                 "reportKind"),
                ("another collateral of the deal", {"documentId": doc["id"], "collateralId": lc2, "reanalyse": True},
                 "collateralId")):
            st, b = analyse(body)
            _, rvm = g("GET", f"/origination/api/report-requests/{rq['id']}", actor="credit.ops")
            check(f"§9 a re-analysis carrying the link with {label} is 409 REPORT_REQUEST_MISMATCH naming {field}; the "
                  f"request still RECEIVED naming its report, no report written",
                  st == 409 and "REPORT_REQUEST_MISMATCH" in msg(b) and field in msg(b)
                  and rvm.get("status") == "RECEIVED" and rvm.get("reportId") == re_.get("id")
                  and count("third_party_reports") == nrep, f"{st} {msg(b)[:240]}")

        rq2 = must(*request(lk, {"reportKind": "VALUATION", "agencyKey": "AGENCY_PLAIN", "collateralId": lc}), "rq2")
        sdoc = up("valuation_other.txt", other_val)
        st, sr = analyse({"documentId": sdoc["id"], "collateralId": lc, "requestId": rq2["id"]})
        def strip_ids(fs):
            drop = {"id", "reportId", "createdAt", "updatedAt", "documentId"}
            return [{k: v for k, v in f.items() if k not in drop} for f in fs or []]
        f_with = strip_ids((sr or {}).get("findings"))
        check("§9 an issuer other than the assigned agency adds the signal (advisory, the report still made)",
              st == 200 and bool(sr.get("issuer")) and any("issuer differs from the assigned agency AGENCY_PLAIN" in x
                                                           for x in sr.get("signals") or []),
              f"{st} issuer={sr.get('issuer')} {json.dumps(sr.get('signals'))[:300]}")
        plain_doc = up("valuation_plain.txt", other_val + " ")
        st, pr = analyse({"documentId": plain_doc["id"], "collateralId": lc, "reportKind": "VALUATION"})
        check("§9 ...the findings equal an unlinked analysis of the same text",
              st == 200 and bool(f_with) and strip_ids(pr.get("findings")) == f_with,
              f"{json.dumps(f_with)[:300]} vs {json.dumps(strip_ids(pr.get('findings')))[:300]}")
        check("§9 analyse without requestId returns the report shape as before (no requestId key)",
              st == 200 and "requestId" not in pr, json.dumps(sorted(pr))[:300])

        print("\n-- §9 / §6 races on one request --")
        for label, other_act in (("two analyses", "analyse"), ("a cancel and an analysis", "cancel")):
            rq3 = must(*request(lk, {"reportKind": "INSPECTION", "agencyKey": "AGENCY_PLAIN", "collateralId": lc}),
                       "rq3")
            d1 = up(f"inspection_{other_act}_1.txt", "INSPECTION REPORT\nObservations:\n1. Stock stored well.\n")
            d2 = up(f"inspection_{other_act}_2.txt", "INSPECTION REPORT\nObservations:\n1. Stock stored well!\n")
            out, barrier = {}, threading.Barrier(2)

            def a1():
                barrier.wait()
                out["a1"] = analyse({"documentId": d1["id"], "collateralId": lc, "requestId": rq3["id"]})

            def a2():
                barrier.wait()
                out["a2"] = (analyse({"documentId": d2["id"], "collateralId": lc, "requestId": rq3["id"]})
                             if other_act == "analyse" else cancel(rq3["id"], "instruction withdrawn"))

            ts = [threading.Thread(target=a1), threading.Thread(target=a2)]
            [t.start() for t in ts]
            [t.join(timeout=180) for t in ts]
            codes = sorted(v[0] for v in out.values())
            _, rv = g("GET", f"/origination/api/report-requests/{rq3['id']}", actor="credit.ops")
            with F.db("origination") as db:
                n_linked = db.execute("SELECT count(*) FROM third_party_reports WHERE request_id = ?",
                                      (rq3["id"],)).fetchone()[0]
            ok = codes == [200, 409] and ((rv.get("status") == "RECEIVED" and n_linked == 1 and rv.get("reportId"))
                                          or (rv.get("status") == "CANCELLED" and n_linked == 0))
            check(f"§9 {label} on one request in parallel: exactly one wins, and the request ends RECEIVED with one "
                  "report or CANCELLED with none", ok, f"{codes} {rv.get('status')} linked={n_linked}")
            if rv.get("status") == "REQUESTED":
                cancel(rq3["id"], "cleanup after the race")

        # ------------------------------------------------------------ last: counterparty, then config, stopped
        print("\n-- last: counterparty-service stopped, then config-service --")
        n = request_rows()
        F.stop_service("counterparty")
        st, b = request(na, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_PLAIN"})
        check("§2 with counterparty-service stopped, a request is 502 naming counterparty-service (the RM of record "
              "cannot be read) and writes nothing", st == 502 and "counterparty-service" in msg(b)
              and request_rows() == n, f"{st} {msg(b)[:240]}")
        n = request_rows()
        F.stop_service("config")
        st, b = request(na, {"reportKind": "STOCK_AUDIT", "agencyKey": "AGENCY_PLAIN"})
        check("§2 with config-service stopped, a request is 502 and writes nothing", st == 502 and request_rows() == n,
              f"{st} {msg(b)[:200]}")
    finally:
        stack.stop()


if __name__ == "__main__":
    try:
        run()
    except Exception as e:  # a setup failure is a failure, never a silent pass
        R.check(f"suite ran to the end ({type(e).__name__})", False, str(e)[:600])
    print(f"\n{R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)
