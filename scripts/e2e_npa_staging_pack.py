#!/usr/bin/env python3
"""
Theme Q (lane b, Q3) — the NPA_STAGING rule pack (contract helix.npa-staging/1, helix-common NpaStagingSchema).

    GET  /config/api/rulepacks?jurisdiction=&type=NPA_STAGING      the pack in force (404: none)
    POST /config/api/rulepacks {type: NPA_STAGING, ...}             a draft: the schema, 400 listing every problem
    POST /config/api/rulepacks/{id}/signoff?control=policy|model-risk   dual sign-off; the schema again, 409
    POST /portfolio/api/portfolio/exposures/{ref}/ecl               a saved run, pinned (staging_basis / pack / version)
    GET  /portfolio/api/portfolio/exposures/{ref}/ecl/history       every saved run, newest first, with its pin

A PRIVATE stack (signing a pack on the shared stack would move every later suite). IN-RBI exposures are booked and
their days past due set through the core-banking ingest to 0 / 20 / 45 / 75 / 100 / 400 / 800 / 1500, with grade CCC
on the 0-DPD one and D on the 400-DPD one; two more IN-RBI exposures at 0 DPD, one with a RESTRUCTURED collections
case dated now (inside the 12-month hold: SUB_STANDARD / STAGE_2 by the floor) and one booked at its model grade and
downgraded 3 notches after booking to a grade that is not a SICR grade (STAGE_2 by the notch rule alone); two AE-CBUAE
exposures at 0 and 100.

Sections:
  1. the seed: v1 UNSIGNED and INACTIVE in IN-RBI, AE-CBUAE and BH-CBB, its values equal to the shipped table
  2. the schema: an off-scale grade, a broken ordering, an unknown key, a non-integer, an overlapping grade list,
     a loose classification floor — each 400 at draft; a pack stored before the rule (none can be) is covered by
     the sign-off re-check: the seeded v1 passes it
  3. the book, with no pack in force: every saved run is PROVISIONING_KEYS, nothing pinned
  4. v1 signed by two persons: stage, IRAC, SMA, band, ECL, IRAC provision, reported provision and every legacy trace
     key BYTE-IDENTICAL for every exposure, the restructured and the downgraded one included; the row pins
     NPA_STAGING v1; summary, exposures list and dashboard byte-identical
  5. v2 (stage2Dpd 15, substandardDpd 60, sma1 50, sma2 60): substandardDpd 60 alone is 400 (sma2 <= substandardDpd);
     after the policy signature alone nothing moves; after the model-risk signature exactly the 20-DPD exposure
     (stage) and the 75-DPD exposure (IRAC, SMA) move, the 45-DPD one stays SMA_1 / STAGE_2; the exposures list,
     the summary's byStage and provision per currency and the dashboard's lines and DPD buckets follow v2 (each equal
     to the saved v2 runs, moved by exactly those two exposures); earlier rows keep their v1 pins (history read); the
     authoritative booking, rating and limits are unchanged
  5d. one probe preview per governed value, each moved away from the old code literal: stage3Dpd, stage2Grades,
     stage3Grades, notchDowngradeStage2, lifetimePdHorizonYears, lossGrades, lossMinDpd, doubtfulDpd, d1MaxDpd,
     d2MaxDpd, sma.enabled, sma0MaxDpd, holdMonths, classificationFloor, stageFloor and daysPerMonth (the restructure
     dated 365 days back in decision's database for that one probe, then restored), each moving exactly the expected
     exposures with the expected class changes
  5b. an NPA_STAGING in force that fails the schema (planted in config's database): a saved run 409
     NPA_STAGING_INVALID with nothing saved; a transient read stages on the keys
  Q5: the model-risk sign-off 409 until the signer recorded the Staging Impact Preview (only the prospective
     signer may); the preview's figures recomputed from the saved runs; a truncated preview (the cap set to the book)
     is 409 PREVIEW_TRUNCATED; the PROVISIONING overlap guard 400 at draft and 409 at sign-off
  6. a config outage: NPA_STAGING_UNREADABLE (labelled, the run saved), never refused

Every abort is a FAIL. Never a vacuous pass: at least one moved exposure is asserted.
"""
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402

NAME = "e2e_npa_staging_pack"
R = H.Results()
check = R.check
AUTHOR = "npa.author"
POLICY = "policy.betty"
MRM = "modelrisk.carol"
JURS = ("IN-RBI", "AE-CBUAE", "BH-CBB")
IN_DPD = [0, 20, 45, 75, 100, 400, 800, 1500]
GRADES = {0: "CCC", 400: "D"}
AE_DPD = [0, 100]
# two more IN-RBI exposures at 0 DPD: one with a RESTRUCTURED collections case inside the hold window, one booked at its
# model grade and downgraded 3 notches after booking to a grade that is not a SICR grade
N_IN = len(IN_DPD) + 2
LADDER = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
FIGURES = ("stage", "iracClass", "smaClass", "doubtfulAgeBand", "ecl", "iracProvision", "iracProvisionRate",
           "reportedProvision", "reportedProvisionPolicy", "pd12m", "pdLifetime", "lgd", "ead", "macroOverlay",
           "securedPortion", "unsecuredPortion", "securedProvision", "unsecuredProvision", "restructureFloorApplied",
           "provisioningPackCode", "provisioningPackVersion")
ADDED_TRACE = ("stagingBasis", "stagingPack")


class Abort(Exception):
    pass


def must(st, body, label, status=200):
    if st != status:
        check(f"[setup] {label}", False, f"HTTP {st} {str(body)[:600]}")
        raise Abort(label)
    return body


def shipped(sma, hold):
    return {"contract": "helix.npa-staging/1",
            "eclStaging": {"stage2Dpd": 30, "stage3Dpd": 90, "stage2Grades": ["CCC", "CC", "C"], "stage3Grades": ["D"],
                           "notchDowngradeStage2": 3, "lifetimePdHorizonYears": 3},
            "irac": {"substandardDpd": 90, "doubtfulDpd": 365, "lossGrades": ["D"], "lossMinDpd": 365,
                     "doubtfulBands": {"d1MaxDpd": 730, "d2MaxDpd": 1460}},
            "sma": {"enabled": sma, "sma0MaxDpd": 30, "sma1MaxDpd": 60, "sma2MaxDpd": 90},
            "restructure": {"holdMonths": hold, "classificationFloor": "SUB_STANDARD", "stageFloor": "STAGE_2",
                            "daysPerMonth": 30}}


def mutate(p, path, value):
    q = json.loads(json.dumps(p))
    node = q
    keys = path.split(".")
    for k in keys[:-1]:
        node = node[k]
    if value is _DEL:
        node.pop(keys[-1], None)
    else:
        node[keys[-1]] = value
    return q


_DEL = object()


def run(stack):
    cfg, por, risk, lim = stack.url("config"), stack.url("portfolio"), stack.url("risk"), stack.url("limit")

    def c(method, path, body=None, actor=None):
        return H.call(cfg, method, path, body, actor=actor)

    def p(method, path, body=None, actor="credit.ops", timeout=120):
        return H.call(por, method, path, body, actor=actor, timeout=timeout)

    def draft(jur, payload, code):
        return c("POST", "/api/rulepacks", {"jurisdiction": jur, "type": "NPA_STAGING", "code": code,
                                            "payload": payload, "effectiveFrom": "2026-01-01",
                                            "rationale": "e2e NPA staging"}, actor=AUTHOR)

    def sign(pid, control, actor):
        return c("POST", f"/api/rulepacks/{pid}/signoff?control={control}", actor=actor)

    def preview(code, version, actor=MRM):
        return p("GET", f"/api/provisioning/staging/preview?packCode={H.q(code)}&version={version}", actor=actor)

    def ack(pid, actor=MRM):
        return c("POST", f"/api/rulepacks/{pid}/preview-ack", actor=actor)

    def prov_draft(jur, payload, code):
        return c("POST", "/api/rulepacks", {"jurisdiction": jur, "type": "PROVISIONING", "code": code,
                                            "payload": payload, "effectiveFrom": "2026-01-01",
                                            "rationale": "e2e overlap guard"}, actor=AUTHOR)

    def active(jur):
        return c("GET", f"/api/rulepacks?jurisdiction={H.q(jur)}&type=NPA_STAGING")

    def ecl(ref):
        return must(*p("POST", f"/api/portfolio/exposures/{ref}/ecl"), f"ecl {ref}")

    def snapshot():
        return {ref: ecl(ref) for ref in REFS}

    def legacy_view(r):
        t = {k: v for k, v in (r.get("trace") or {}).items() if k not in ADDED_TRACE}
        return H.canon({**{k: r.get(k) for k in FIGURES}, "trace": t})

    def book_raw():
        # the same three reads as structures: the summary, every listed stage, every exposure's dashboard line (topN
        # 100 lists the whole book) and the DPD bucket counts
        st, s = p("GET", "/api/portfolio/summary")
        st2, ex = p("GET", "/api/portfolio/exposures")
        st3, d = p("GET", "/api/portfolio/dashboard?topN=100")
        must(st, s, "summary")
        must(st2, ex, "exposures")
        must(st3, d, "dashboard")
        te = d.get("topEcl") or {}
        rows = te.get("rows") if te.get("rows") is not None else \
            [x for lst in (te.get("byCurrency") or {}).values() for x in lst]
        return {"summary": s, "stage": {e["applicationReference"]: e.get("stage") for e in ex},
                "lines": {x["applicationReference"]: x for x in rows},
                "buckets": {b["bucket"]: b["exposures"] for b in d.get("dpdBuckets") or []},
                "defaulters": d.get("defaulters")}

    def book_views():
        st, s = p("GET", "/api/portfolio/summary")
        st2, ex = p("GET", "/api/portfolio/exposures")
        st3, d = p("GET", "/api/portfolio/dashboard")
        must(st, s, "summary")
        must(st2, ex, "exposures")
        must(st3, d, "dashboard")
        d = {k: v for k, v in d.items() if k != "asOf"}
        return {"summary": H.canon(s), "exposures": H.canon(sorted(ex, key=lambda e: e["applicationReference"])),
                "dashboard": H.canon(d)}

    def record_of(ref):
        _, rs = H.call(risk, "GET", f"/api/risk/{ref}")
        _, nodes = H.call(lim, "GET", f"/api/limits/by-application?applicationRef={H.q(ref)}")
        _, ex = p("GET", f"/api/portfolio/exposures/{ref}")
        return H.canon({"rating": {k: (rs or {}).get("rating", {}).get(k) for k in ("finalGrade", "pd", "lgd", "ead")},
                        "limits": nodes,
                        "exposure": {k: (ex or {}).get(k) for k in ("ead", "pd", "lgd", "finalGrade", "daysPastDue",
                                                                     "rwa", "capitalRequired", "currency")}})

    print("== 1. the seed: v1 UNSIGNED and INACTIVE in three jurisdictions, the shipped values ==")
    seeded = {}
    for jur in JURS:
        st, hist = c("GET", f"/api/rulepacks/history?jurisdiction={H.q(jur)}&type=NPA_STAGING")
        hist = hist if isinstance(hist, list) else []
        v1 = next((x for x in hist if x.get("version") == 1), None)
        seeded[jur] = v1
        check(f"{jur}: the seeded NPA_STAGING v1 exists, UNSIGNED and INACTIVE",
              st == 200 and len(hist) == 1 and v1 is not None and v1.get("active") is False
              and not v1.get("policySignedOffBy") and not v1.get("modelRiskSignedOffBy"),
              f"{st} {[(x.get('version'), x.get('active')) for x in hist]}")
        st, a = active(jur)
        check(f"{jur}: no NPA_STAGING pack is in force (404)", st == 404, f"{st}")
    want = {"IN-RBI": shipped(True, 12), "AE-CBUAE": shipped(False, 0), "BH-CBB": shipped(False, 0)}
    for jur in JURS:
        got = (seeded[jur] or {}).get("payload")
        check(f"{jur}: the seed's values equal the shipped table", H.canon(got) == H.canon(want[jur]),
              f"{H.canon(got)}")
    if not seeded["IN-RBI"] or not seeded["AE-CBUAE"]:
        raise Abort("seed")

    print("== 2. the schema: every rule 400 at draft ==")
    base = shipped(True, 12)
    bad = [
        ("an off-scale grade", mutate(base, "eclStaging.stage2Grades", ["CCC", "Z"]), "not a grade on the master scale"),
        ("a stage-2 / stage-3 overlap", mutate(base, "eclStaging.stage3Grades", ["CCC", "D"]), "disjoint"),
        ("stage2Dpd above stage3Dpd", mutate(base, "eclStaging.stage2Dpd", 120), "stage2Dpd <= stage3Dpd"),
        ("stage2Dpd 0", mutate(base, "eclStaging.stage2Dpd", 0), "0 < stage2Dpd"),
        ("substandard not below doubtful", mutate(base, "irac.doubtfulDpd", 90), "substandardDpd < doubtfulDpd"),
        ("lossMinDpd below doubtfulDpd", mutate(base, "irac.lossMinDpd", 300), "doubtfulDpd <= lossMinDpd"),
        ("d1 not below d2", mutate(base, "irac.doubtfulBands.d2MaxDpd", 730), "d1MaxDpd < d2MaxDpd"),
        ("d1 below doubtful", mutate(base, "irac.doubtfulBands.d1MaxDpd", 300), "doubtfulDpd <= d1MaxDpd"),
        ("sma out of order", mutate(base, "sma.sma1MaxDpd", 20), "sma0MaxDpd < sma1MaxDpd"),
        ("substandardDpd 60 alone (sma2 90 above it)", mutate(base, "irac.substandardDpd", 60),
         "sma2MaxDpd <= irac.substandardDpd"),
        ("a non-integer cut", mutate(base, "eclStaging.stage2Dpd", 30.5), "an integer"),
        ("a string cut", mutate(base, "irac.substandardDpd", "90"), "an integer"),
        ("a loose classification floor", mutate(base, "restructure.classificationFloor", "substandard"),
         "exactly one of"),
        ("an unknown stage floor", mutate(base, "restructure.stageFloor", "STAGE_4"), "exactly one of"),
        ("daysPerMonth 27", mutate(base, "restructure.daysPerMonth", 27), "28 to 31"),
        ("a 40-year horizon", mutate(base, "eclStaging.lifetimePdHorizonYears", 40), "1 to 30"),
        ("an unknown key", mutate(base, "eclStaging.extra", 1), "unknown key eclStaging.extra"),
        ("a missing key", mutate(base, "sma.enabled", _DEL), "sma.enabled is required"),
        ("a missing section", mutate(base, "restructure", _DEL), "restructure is required"),
        ("a wrong contract", mutate(base, "contract", "helix.npa-staging/2"), "contract must be"),
        ("enabled not a boolean", mutate(base, "sma.enabled", 1), "true or false"),
    ]
    for label, pl, needle in bad:
        st, b = draft("IN-RBI", pl, "e2e_npa_bad")
        check(f"draft refused 400 — {label}", st == 400 and needle in str(b), f"{st} {str(b)[:300]}")
    st, hist = c("GET", "/api/rulepacks/history?jurisdiction=IN-RBI&type=NPA_STAGING")
    check("no refused draft was stored", st == 200 and len(hist) == 1, f"{st} {len(hist or [])}")
    st, rd = c("GET", f"/api/rulepacks/{seeded['IN-RBI']['id']}/readiness", actor=POLICY)
    check("the seeded IN-RBI v1 passes the sign-off re-check (readiness lists no schema refusal)",
          st == 200 and "NPA_STAGING sign-off refused" not in json.dumps(rd), f"{st} {str(rd)[:400]}")
    # ...and the sign-off re-check itself: no API stores a draft that fails the schema, so a valid BH-CBB draft's
    # stored payload is broken in config's own database, then signed
    import sqlite3
    bh = must(*draft("BH-CBB", base, "cbb_npa_staging_e2e_broken"), "BH-CBB draft to break")
    con = sqlite3.connect(os.path.join(stack.data_dir, "config.db"), timeout=30)
    try:
        bp = json.loads(con.execute("select payload from rule_packs where id = ?", (bh["id"],)).fetchone()[0])
        bp["eclStaging"]["stage2Dpd"] = 120
        con.execute("update rule_packs set payload = ? where id = ?", (json.dumps(bp), bh["id"]))
        con.commit()
    finally:
        con.close()
    st, b = sign(bh["id"], "policy", POLICY)
    check("a draft that fails the schema is refused 409 at sign-off, naming the broken ordering",
          st == 409 and "NPA_STAGING sign-off refused" in str(b) and "stage2Dpd <= stage3Dpd" in str(b),
          f"{st} {str(b)[:300]}")
    st, hb = c("GET", "/api/rulepacks/history?jurisdiction=BH-CBB&type=NPA_STAGING")
    row = next((x for x in (hb or []) if x.get("id") == bh["id"]), {})
    check("...and it stays inactive with no policy signature",
          st == 200 and row and not row.get("active") and not row.get("policySignedOffBy"), f"{st} {str(row)[:300]}")

    print("== 3. the book, with no pack in force: PROVISIONING_KEYS ==")
    REFS = []
    DPD = {}
    for i, dpd in enumerate(IN_DPD):
        ref = book("IN-RBI", f"NPA IN {dpd}", i, dpd, GRADES.get(dpd))
        REFS.append(ref)
        DPD[ref] = dpd
    for i, dpd in enumerate(AE_DPD):
        ref = book("AE-CBUAE", f"NPA AE {dpd}", 20 + i, dpd, None)
        REFS.append(ref)
        DPD[ref] = dpd
    in_ref = {d: REFS[i] for i, d in enumerate(IN_DPD)}
    ae_ref = {d: REFS[len(IN_DPD) + i] for i, d in enumerate(AE_DPD)}
    # the restructure floor and the notch rule decide a class only on an exposure that has them: a RESTRUCTURED
    # collections case dated now (inside the 12-month hold), and a grade 3 notches below the one it was booked at
    r_ref = book("IN-RBI", "NPA IN restructured", 30, 0, None)
    restructure(r_ref)
    n_ref = book("IN-RBI", "NPA IN notch", 31, 0, None)
    n_booked, n_now = downgrade(n_ref, 3)
    for ref in (r_ref, n_ref):
        REFS.append(ref)
        DPD[ref] = 0
    in_book = [in_ref[d] for d in IN_DPD] + [r_ref, n_ref]
    records_before = {r: record_of(r) for r in REFS}
    legacy = snapshot()
    for ref, r in legacy.items():
        check(f"{ref} (dpd {DPD[ref]}): the run pins PROVISIONING_KEYS, no pack, no added trace key",
              r.get("stagingBasis") == "PROVISIONING_KEYS" and r.get("stagingPackCode") is None
              and r.get("stagingPackVersion") is None
              and not any(k in (r.get("trace") or {}) for k in ADDED_TRACE),
              f"{r.get('stagingBasis')} {r.get('stagingPackCode')}")
    # non-vacuity of the book: the DPD ladder covers every class the pack governs
    l_in = {d: legacy[in_ref[d]] for d in IN_DPD}
    check("non-vacuity: the IN-RBI book spans STAGE_1 / 2 / 3, every IRAC class, SMA_0 / 1 / 2 and D2 / D3",
          {l_in[d]["stage"] for d in IN_DPD} == {"STAGE_1", "STAGE_2", "STAGE_3"}
          and {l_in[d]["iracClass"] for d in IN_DPD} == {"STANDARD", "SUB_STANDARD", "DOUBTFUL", "LOSS"}
          and {"SMA_0", "SMA_1", "SMA_2"} <= {l_in[d]["smaClass"] for d in IN_DPD}
          and {l_in[d].get("doubtfulAgeBand") for d in IN_DPD} >= {"D2", "D3"},
          str({d: (l_in[d]["stage"], l_in[d]["iracClass"], l_in[d]["smaClass"], l_in[d].get("doubtfulAgeBand"))
               for d in IN_DPD}))
    check("non-vacuity: CCC at 0 DPD is STAGE_2 by grade, D at 400 DPD is LOSS",
          l_in[0]["stage"] == "STAGE_2" and l_in[400]["iracClass"] == "LOSS", f"{l_in[0]['stage']} {l_in[400]['iracClass']}")
    lr, ln = legacy[r_ref], legacy[n_ref]
    check("non-vacuity: the restructured exposure at 0 DPD is floored to SUB_STANDARD / STAGE_2 (restructureFloorApplied)",
          lr.get("restructureFloorApplied") is True and lr.get("iracClass") == "SUB_STANDARD"
          and lr.get("stage") == "STAGE_2" and (lr.get("trace") or {}).get("restructureHoldMonths") == 12,
          f"{lr.get('restructureFloorApplied')} {lr.get('iracClass')} {lr.get('stage')} "
          f"{(lr.get('trace') or {}).get('restructureHoldMonths')}")
    check(f"non-vacuity: the exposure downgraded {n_booked} -> {n_now} after booking is STAGE_2 at 0 DPD by the "
          "3-notch rule alone", ln.get("stage") == "STAGE_2" and ln.get("iracClass") == "STANDARD"
          and ln.get("restructureFloorApplied") is False and (ln.get("trace") or {}).get("sicrNotchDowngrade") == 3
          and (ln.get("trace") or {}).get("originationGrade") == n_booked,
          f"{ln.get('stage')} {ln.get('iracClass')} {(ln.get('trace') or {}).get('sicrNotchDowngrade')} "
          f"{(ln.get('trace') or {}).get('originationGrade')}")
    views0 = book_views()
    # a PROVISIONING draft moving a staging cut, written while no NPA_STAGING is in force (signed later: 409)
    st, prov_in = c("GET", "/api/rulepacks?jurisdiction=IN-RBI&type=PROVISIONING")
    must(st, prov_in, "active IN-RBI PROVISIONING")
    early = must(*prov_draft("IN-RBI", {**prov_in["payload"], "sicr_dpd_stage2": 25}, "e2e_prov_overlap_early"),
                 "PROVISIONING draft before NPA_STAGING is in force")

    print("== 4. v1 signed by two persons: byte-identical, pinned ==")
    signed = {}
    for jur in ("IN-RBI", "AE-CBUAE"):
        pid = seeded[jur]["id"]
        must(*sign(pid, "policy", POLICY), f"{jur} v1 policy")
        st, b = sign(pid, "model-risk", MRM)
        check(f"{jur}: the model-risk sign-off of v1 is 409 until the signer recorded the Staging Impact Preview",
              st == 409 and "Staging Impact Preview" in str(b), f"{st} {str(b)[:300]}")
        st, b = ack(pid, actor=POLICY)
        check(f"{jur}: the policy signer may not record the preview (only the prospective model-risk signer)",
              st in (403, 409), f"{st} {str(b)[:200]}")
        st, pv = preview(seeded[jur]["code"], 1)
        check(f"{jur}: the v1 preview moves nothing (the seed equals the keys in force), deltas 0 per currency",
              st == 200 and pv.get("movedCount") == 0 and pv.get("truncated") is False
              and pv.get("inForce", {}).get("basis") == "PROVISIONING_KEYS"
              and pv.get("exposuresEvaluated") == (N_IN if jur == "IN-RBI" else len(AE_DPD))
              and all(v[f]["delta"] == 0 for v in pv.get("deltasByCurrency", {}).values()
                      for f in ("ecl", "iracProvision", "reportedProvision"))
              and pv.get("modelCall") is False, f"{st} {str(pv)[:400]}")
        acked = must(*ack(pid), f"{jur} v1 preview-ack")
        import hashlib
        _, raw_pv = H.call(por, "GET", f"/api/provisioning/staging/preview?packCode={H.q(seeded[jur]['code'])}"
                           f"&version=1", actor=MRM, raw=True)
        check(f"{jur}: the acknowledgement stores the sha256 of the preview body (the suite's own read hashes the same)",
              acked.get("previewAckBy") == MRM
              and hashlib.sha256(raw_pv.encode()).hexdigest() == acked.get("previewSha256"),
              f"{acked.get('previewAckBy')} {acked.get('previewSha256')}")
        st, a = active(jur)
        check(f"{jur}: after the policy signature alone v1 is not in force", st == 404, f"{st}")
        signed[jur] = must(*sign(pid, "model-risk", MRM), f"{jur} v1 model-risk")
        st, a = active(jur)
        check(f"{jur}: after both signatures v1 is in force", st == 200 and a.get("version") == 1
              and a.get("code") == seeded[jur]["code"], f"{st} {a}")
    v1 = snapshot()
    for ref in REFS:
        a, b = legacy[ref], v1[ref]
        check(f"{ref} (dpd {DPD[ref]}): every figure, class and legacy trace key BYTE-IDENTICAL under NPA_STAGING v1",
              legacy_view(a) == legacy_view(b), f"\n  before {legacy_view(a)}\n  after  {legacy_view(b)}")
        jur = "AE-CBUAE" if ref in ae_ref.values() else "IN-RBI"
        check(f"{ref}: the row pins NPA_STAGING {seeded[jur]['code']} v1 and the trace names it",
              b.get("stagingBasis") == "NPA_STAGING" and b.get("stagingPackCode") == seeded[jur]["code"]
              and b.get("stagingPackVersion") == 1 and (b.get("trace") or {}).get("stagingBasis") == "NPA_STAGING"
              and (b.get("trace") or {}).get("stagingPack") == f"{seeded[jur]['code']} v1",
              f"{b.get('stagingBasis')} {b.get('stagingPackCode')} {b.get('stagingPackVersion')}")
    vr, vn = v1[r_ref], v1[n_ref]
    check("under v1 the restructured exposure is still floored by the pack's restructure block (SUB_STANDARD / STAGE_2)",
          vr.get("restructureFloorApplied") is True and vr.get("iracClass") == "SUB_STANDARD"
          and vr.get("stage") == "STAGE_2", f"{vr.get('restructureFloorApplied')} {vr.get('iracClass')} {vr.get('stage')}")
    check("under v1 the downgraded exposure is still STAGE_2 by the pack's notchDowngradeStage2",
          vn.get("stage") == "STAGE_2" and (vn.get("trace") or {}).get("sicrNotchThreshold") == 3, f"{vn.get('stage')}")
    views1 = book_views()
    for k in ("summary", "exposures", "dashboard"):
        check(f"the {k} read is byte-identical under NPA_STAGING v1", views0[k] == views1[k],
              f"\n  before {views0[k][:400]}\n  after  {views1[k][:400]}")
    raw1 = book_raw()
    ev = H.audit(stack, "portfolio", "Application", in_ref[75])
    ecl_ev = [e for e in ev if e.get("eventType") == "ECL_COMPUTED"]
    check("the ECL_COMPUTED audit names the staging pack on the NPA path, and its text is unchanged",
          len(ecl_ev) >= 2 and "stagingPack" in json.dumps(ecl_ev[0].get("detail") or ecl_ev[0])
          and ecl_ev[0].get("description", ecl_ev[0].get("summary")) == ecl_ev[1].get("description", ecl_ev[1].get("summary")),
          str(ecl_ev[:2])[:600])

    print("== 4b. the PROVISIONING overlap guard while NPA_STAGING is in force ==")
    st, b = prov_draft("IN-RBI", {**prov_in["payload"], "irac_dpd_substandard": 60}, "e2e_prov_overlap")
    check("a PROVISIONING draft moving a staging cut is 400 STAGING_OVERLAP naming NPA_STAGING",
          st == 400 and "STAGING_OVERLAP" in str(b) and "NPA_STAGING" in str(b) and "irac_dpd_substandard" in str(b),
          f"{st} {str(b)[:300]}")
    st, b = prov_draft("IN-RBI", {k: v for k, v in prov_in["payload"].items() if k != "sma_enabled"}, "e2e_prov_overlap")
    check("...and so is one that drops a staging key (absent counts as a change)", st == 400 and "sma_enabled" in str(b),
          f"{st} {str(b)[:300]}")
    st, b = prov_draft("IN-RBI", {**prov_in["payload"], "ecl_macro_overlay": 1.11}, "e2e_prov_overlay_only")
    check("a PROVISIONING draft changing only a key NPA_STAGING does not hold is accepted", st == 200, f"{st} {str(b)[:200]}")
    st, b = sign(early["id"], "policy", POLICY)
    check("signing the PROVISIONING draft written before (it moves sicr_dpd_stage2) is 409 STAGING_OVERLAP",
          st == 409 and "STAGING_OVERLAP" in str(b) and "sicr_dpd_stage2" in str(b), f"{st} {str(b)[:300]}")
    st, prov_now = c("GET", "/api/rulepacks?jurisdiction=IN-RBI&type=PROVISIONING")
    check("the active PROVISIONING pack is unchanged", st == 200 and prov_now.get("version") == prov_in.get("version"),
          f"{prov_now.get('version')} vs {prov_in.get('version')}")

    print("== 5. v2: four cuts move, two signatures, exactly the expected exposures ==")
    v2pl = mutate(mutate(mutate(mutate(base, "eclStaging.stage2Dpd", 15), "irac.substandardDpd", 60),
                         "sma.sma1MaxDpd", 50), "sma.sma2MaxDpd", 60)
    st, b = draft("IN-RBI", mutate(base, "irac.substandardDpd", 60), "rbi_npa_staging_v2")
    check("substandardDpd 60 alone is refused at draft (sma2MaxDpd 90 > 60)", st == 400
          and "sma2MaxDpd <= irac.substandardDpd" in str(b), f"{st} {str(b)[:300]}")
    v2 = must(*draft("IN-RBI", v2pl, "rbi_npa_staging_v2"), "v2 draft")
    check("v2 is a draft at version 2", v2.get("version") == 2 and v2.get("active") is False, str(v2)[:200])
    must(*sign(v2["id"], "policy", POLICY), "v2 policy")
    half = snapshot()
    for ref in REFS:
        check(f"{ref}: after the v2 policy signature alone nothing moved (still v1)",
              legacy_view(half[ref]) == legacy_view(v1[ref]) and half[ref].get("stagingPackVersion") == 1,
              f"{half[ref].get('stagingPackVersion')}")
    st, pv2 = preview("rbi_npa_staging_v2", 2)
    must(st, pv2, "v2 preview")
    must(*ack(v2["id"]), "v2 preview-ack")
    must(*sign(v2["id"], "model-risk", MRM), "v2 model-risk")
    after = snapshot()
    # moved = a figure or a classification changed (the trace's cut values change for every IN-RBI row, by design)
    moved = sorted(ref for ref in REFS if H.canon({k: after[ref].get(k) for k in FIGURES})
                   != H.canon({k: v1[ref].get(k) for k in FIGURES}))
    check("non-vacuity + exactness: exactly the 20-DPD and the 75-DPD exposures moved",
          moved == sorted([in_ref[20], in_ref[75]]), f"moved {[(r, DPD[r]) for r in moved]}")
    a20, b20 = v1[in_ref[20]], after[in_ref[20]]
    check("20 DPD: STAGE_1 -> STAGE_2 under stage2Dpd 15; IRAC and SMA unchanged",
          a20["stage"] == "STAGE_1" and b20["stage"] == "STAGE_2" and a20["iracClass"] == b20["iracClass"] == "STANDARD"
          and a20["smaClass"] == b20["smaClass"] == "SMA_0" and b20["ecl"] > a20["ecl"],
          f"{a20['stage']}->{b20['stage']} {a20['ecl']}->{b20['ecl']}")
    a75, b75 = v1[in_ref[75]], after[in_ref[75]]
    check("75 DPD: STANDARD -> SUB_STANDARD (substandardDpd 60) and SMA_2 -> NONE; stage unchanged",
          a75["iracClass"] == "STANDARD" and b75["iracClass"] == "SUB_STANDARD"
          and a75["smaClass"] == "SMA_2" and b75["smaClass"] == "NONE" and a75["stage"] == b75["stage"] == "STAGE_2"
          and b75["iracProvision"] > a75["iracProvision"],
          f"{a75['iracClass']}->{b75['iracClass']} {a75['smaClass']}->{b75['smaClass']}")
    b45 = after[in_ref[45]]
    check("45 DPD stays SMA_1 and STAGE_2 (sma1MaxDpd 50)", b45["smaClass"] == "SMA_1" and b45["stage"] == "STAGE_2",
          f"{b45['smaClass']} {b45['stage']}")
    tr = (after[in_ref[0]].get("trace") or {})
    check("the trace states the v2 cut it staged on (iracDpdSubstandard 60)", tr.get("iracDpdSubstandard") == 60,
          str(tr.get("iracDpdSubstandard")))
    check("the IN-RBI rows pin v2; the AE-CBUAE rows keep their own v1",
          all(after[r].get("stagingPackVersion") == 2 for r in in_book)
          and all(after[ae_ref[d]].get("stagingPackVersion") == 1 for d in AE_DPD),
          str({DPD[r]: after[r].get("stagingPackVersion") for r in REFS}))
    # the transient reads (the exposures list, the summary, the dashboard) stage on the pack in force too. They pass
    # no restructure context (as before Theme Q), so the restructured exposure reads unfloored there; it is compared
    # with its own earlier transient read, every other exposure with its saved v2 run.
    raw2 = book_raw()
    ref20, ref75 = in_ref[20], in_ref[75]
    off = [f"{r} listed {raw2['stage'].get(r)} saved {after[r]['stage']}" for r in REFS
           if r != r_ref and raw2["stage"].get(r) != after[r]["stage"]]
    check("exposures list under v2: the 20-DPD exposure is listed STAGE_2 (STAGE_1 under v1), every other listed "
          "stage equals its saved v2 run, the restructured one its own v1 listing",
          raw1["stage"].get(ref20) == "STAGE_1" and raw2["stage"].get(ref20) == "STAGE_2" and not off
          and raw2["stage"].get(r_ref) == raw1["stage"].get(r_ref), f"{raw1['stage'].get(ref20)} -> "
          f"{raw2['stage'].get(ref20)}; {'; '.join(off)}")
    want_stage = dict(raw1["summary"].get("byStage") or {})
    want_stage["STAGE_1"] = want_stage.get("STAGE_1", 0) - 1
    want_stage["STAGE_2"] = want_stage.get("STAGE_2", 0) + 1
    want_stage = {k: v for k, v in want_stage.items() if v}
    check("summary byStage under v2 moved by exactly the 20-DPD exposure (STAGE_1 -1, STAGE_2 +1)",
          (raw2["summary"].get("byStage") or {}) == want_stage,
          f"v1 {raw1['summary'].get('byStage')} v2 {raw2['summary'].get('byStage')} want {want_stage}")
    lines1, lines2 = raw1["lines"], raw2["lines"]
    bad = []
    for r in REFS:
        ln2 = lines2.get(r)
        if ln2 is None:
            bad.append(f"{r} has no dashboard line")
            continue
        want = (lines1.get(r) or {}) if r == r_ref else after[r]
        for f in ("stage", "iracClass"):
            if ln2.get(f) != want.get(f):
                bad.append(f"{r} {f} {ln2.get(f)} vs {want.get(f)}")
        if abs((ln2.get("reportedProvision") or 0) - (want.get("reportedProvision") or 0)) > 0.011:
            bad.append(f"{r} reportedProvision {ln2.get('reportedProvision')} vs {want.get('reportedProvision')}")
    check("dashboard lines under v2: every exposure's stage, IRAC class and reported provision equal its saved v2 run "
          "(the restructured one its own v1 line); the 20-DPD one is STAGE_2, the 75-DPD one SUB_STANDARD",
          not bad and (lines1.get(ref20) or {}).get("stage") == "STAGE_1" and lines2[ref20]["stage"] == "STAGE_2"
          and (lines1.get(ref75) or {}).get("iracClass") == "STANDARD" and lines2[ref75]["iracClass"] == "SUB_STANDARD",
          "; ".join(bad))
    want_b = dict(raw1["buckets"])
    want_b["SMA_2"] = want_b.get("SMA_2", 0) - 1
    want_b["SUB_STANDARD"] = want_b.get("SUB_STANDARD", 0) + 1
    check("dashboard DPD buckets under v2 moved by exactly the 75-DPD exposure (SMA_2 -1, SUB_STANDARD +1); the "
          "stage-3 count unchanged", raw2["buckets"] == want_b and raw2["defaulters"] == raw1["defaulters"],
          f"v1 {raw1['buckets']} v2 {raw2['buckets']} want {want_b}")
    bad = []
    prov1 = raw1["summary"].get("provisionByCurrency") or {}
    prov2 = raw2["summary"].get("provisionByCurrency") or {}
    for ccy in sorted(set(prov1) | set(prov2)):
        mine = [r for r in REFS if (lines2.get(r) or {}).get("currency") == ccy]
        saved = sum(after[r]["reportedProvision"] for r in mine if r != r_ref) \
            + sum((lines1.get(r) or {}).get("reportedProvision") or 0 for r in mine if r == r_ref)
        if abs((prov2.get(ccy) or 0) - round(saved, 2)) > 0.02:
            bad.append(f"{ccy} summary {prov2.get(ccy)} vs saved v2 runs {round(saved, 2)}")
        moved_delta = sum(after[r]["reportedProvision"] - v1[r]["reportedProvision"] for r in mine)
        if abs(((prov2.get(ccy) or 0) - (prov1.get(ccy) or 0)) - round(moved_delta, 2)) > 0.02:
            bad.append(f"{ccy} summary moved {round((prov2.get(ccy) or 0) - (prov1.get(ccy) or 0), 2)} vs saved runs "
                       f"{round(moved_delta, 2)}")
    check("summary provision per currency under v2 equals the sum of the saved v2 runs (the restructured exposure at "
          "its transient read), and moved from v1 by exactly what the saved runs moved",
          not bad and set(prov2) == {"INR", "AED"} and abs(prov2["INR"] - prov1["INR"]) > 0.01, "; ".join(bad))
    # Q5: the preview read under v1 recomputed independently from the saved runs before / after v2
    pm = {m["applicationReference"]: m for m in pv2.get("moved") or []}
    check("the v2 preview listed exactly the exposures that then moved, with their class changes",
          sorted(pm) == moved and pm.get(in_ref[20], {}).get("changes", {}).get("stage")
          == {"inForce": "STAGE_1", "candidate": "STAGE_2"}
          and pm.get(in_ref[75], {}).get("changes", {}).get("iracClass") == {"inForce": "STANDARD",
                                                                            "candidate": "SUB_STANDARD"}
          and pm.get(in_ref[75], {}).get("changes", {}).get("smaClass") == {"inForce": "SMA_2", "candidate": "NONE"},
          H.canon(pv2.get("moved"))[:600])
    bad = []
    tot = {"ecl": 0.0, "iracProvision": 0.0, "reportedProvision": 0.0}
    for ref in moved:
        for f in tot:
            d = round(after[ref][f] - v1[ref][f], 2)
            tot[f] += after[ref][f] - v1[ref][f]
            if abs(pm.get(ref, {}).get(f, {}).get("delta", 1e18) - d) > 0.011 \
                    or pm[ref][f]["inForce"] != v1[ref][f] or pm[ref][f]["candidate"] != after[ref][f]:
                bad.append(f"{ref} {f} preview {pm.get(ref, {}).get(f)} vs runs {v1[ref][f]} -> {after[ref][f]}")
    inr = (pv2.get("deltasByCurrency") or {}).get("INR") or {}
    for f in tot:
        if abs((inr.get(f) or {}).get("delta", 1e18) - round(tot[f], 2)) > 0.02:
            bad.append(f"INR {f} preview {inr.get(f)} vs runs {round(tot[f], 2)}")
    check("every preview figure equals the saved runs (per exposure and the INR totals); only INR is stated",
          not bad and list((pv2.get("deltasByCurrency") or {}).keys()) == ["INR"], "; ".join(bad))
    st, hist = p("GET", f"/api/portfolio/exposures/{in_ref[20]}/ecl/history")
    pins = [(h.get("stagingBasis"), h.get("stagingPackVersion")) for h in (hist or [])]
    check("history: newest first, every earlier row keeps its own pin (v2, v1, v1, PROVISIONING_KEYS)",
          st == 200 and pins == [("NPA_STAGING", 2), ("NPA_STAGING", 1), ("NPA_STAGING", 1),
                                 ("PROVISIONING_KEYS", None)], f"{st} {pins}")
    st, h404 = p("GET", "/api/portfolio/exposures/NO-SUCH-REF/ecl/history")
    check("history of an unknown exposure is 404", st == 404, f"{st}")
    for ref in REFS:
        check(f"{ref}: rating, limit tree and booking unchanged by every staging act",
              record_of(ref) == records_before[ref], ref)

    print("== 5b. a pack in force that fails the schema: the saved run is 409, nothing saved ==")
    # No API can put such a pack in force (the schema runs at draft and at sign-off), so the stored payload of the
    # AE-CBUAE v1 in force is broken in config's own database, then restored.
    import sqlite3
    cdb = os.path.join(stack.data_dir, "config.db")
    pid = seeded["AE-CBUAE"]["id"]
    con = sqlite3.connect(cdb, timeout=30)
    try:
        orig_payload = con.execute("select payload from rule_packs where id = ?", (pid,)).fetchone()[0]
        broken = json.loads(orig_payload)
        # 500 / 400 breaks the ordering AND would stage the 100-DPD exposure STAGE_1, so a transient read that
        # staged on this invalid pack is told apart from the PROVISIONING keys' STAGE_3
        broken["eclStaging"]["stage2Dpd"] = 500
        broken["eclStaging"]["stage3Dpd"] = 400
        con.execute("update rule_packs set payload = ? where id = ?", (json.dumps(broken), pid))
        con.commit()
    finally:
        con.close()
    ae = ae_ref[100]
    st, h0 = p("GET", f"/api/portfolio/exposures/{ae}/ecl/history")
    st, r = p("POST", f"/api/portfolio/exposures/{ae}/ecl")
    check("a saved run under an NPA_STAGING in force that fails the schema is 409 NPA_STAGING_INVALID",
          st == 409 and "NPA_STAGING_INVALID" in str(r) and "stage2Dpd <= stage3Dpd" in str(r), f"{st} {str(r)[:300]}")
    st, h1 = p("GET", f"/api/portfolio/exposures/{ae}/ecl/history")
    check("nothing was saved by the refused run", len(h1 or []) == len(h0 or []), f"{len(h0 or [])} -> {len(h1 or [])}")
    st, ex = p("GET", "/api/portfolio/exposures")
    row = next((e for e in (ex or []) if e.get("applicationReference") == ae), {})
    check("a transient read stages on the PROVISIONING keys (the exposures list still answers, the stage unchanged)",
          st == 200 and after[ae]["stage"] == "STAGE_3" and row.get("stage") == "STAGE_3",
          f"{st} {row.get('stage')} vs {after[ae]['stage']}")
    con = sqlite3.connect(cdb, timeout=30)
    try:
        con.execute("update rule_packs set payload = ? where id = ?", (orig_payload, pid))
        con.commit()
    finally:
        con.close()
    st, r = p("POST", f"/api/portfolio/exposures/{ae}/ecl")
    check("restored: the run saves again on NPA_STAGING v1", st == 200 and r.get("stagingBasis") == "NPA_STAGING",
          f"{st} {r.get('stagingBasis')}")

    print("== 5d. every other governed cut reaches the engine (probe previews against v2 in force; nothing signed) ==")
    # Under v2: 0 CCC STAGE_2 / STANDARD / NONE; 20 STAGE_2 SMA_0; 45 STAGE_2 SMA_1; 75 STAGE_2 SUB_STANDARD NONE;
    # 100 STAGE_3 SUB_STANDARD; 400 D STAGE_3 LOSS; 800 STAGE_3 DOUBTFUL D2; 1500 STAGE_3 DOUBTFUL D3;
    # R (restructured, 0 DPD) STAGE_2 SUB_STANDARD by the floor; N (3 notches below its booking grade, 0 DPD) STAGE_2
    # STANDARD by the notch rule.
    # Each probe moves one governed value away from the old code literal, so an engine reading the literal (or the
    # PROVISIONING key) instead of the pack moves nothing and the probe fails.
    v2grades = mutate(mutate(v2pl, "eclStaging.stage2Grades", ["CC", "C"]), "eclStaging.stage3Grades", ["D", "CCC"])
    probes = [
        ("stage3Dpd 90 -> 70", mutate(v2pl, "eclStaging.stage3Dpd", 70),
         {75: {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_3"}}}),
        ("CCC moved to stage3Grades", v2grades, {0: {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_3"}}}),
        ("lossMinDpd 365 -> 500", mutate(v2pl, "irac.lossMinDpd", 500),
         {400: {"iracClass": {"inForce": "LOSS", "candidate": "DOUBTFUL"},
                "doubtfulAgeBand": {"inForce": None, "candidate": "D1"}}}),
        ("d1MaxDpd 730 -> 900", mutate(v2pl, "irac.doubtfulBands.d1MaxDpd", 900),
         {800: {"doubtfulAgeBand": {"inForce": "D2", "candidate": "D1"}}}),
        ("doubtfulDpd 365 -> 90", mutate(v2pl, "irac.doubtfulDpd", 90),
         {100: {"iracClass": {"inForce": "SUB_STANDARD", "candidate": "DOUBTFUL"},
                "doubtfulAgeBand": {"inForce": None, "candidate": "D1"}}}),
        ("sma.enabled false", mutate(v2pl, "sma.enabled", False),
         {d: {"smaClass": {"inForce": cls, "candidate": None}} for d, cls in
          ((0, "NONE"), (20, "SMA_0"), (45, "SMA_1"), (75, "NONE"), (100, "NONE"), (400, "NONE"), (800, "NONE"),
           (1500, "NONE"), ("R", "NONE"), ("N", "NONE"))}),
        ("lifetimePdHorizonYears 3 -> 5", mutate(v2pl, "eclStaging.lifetimePdHorizonYears", 5),
         {d: {} for d in (0, 20, 45, 75, "R", "N")}),
        ("stage2Grades without CCC", mutate(v2pl, "eclStaging.stage2Grades", ["CC", "C"]),
         {0: {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_1"}}}),
        ("lossGrades C instead of D", mutate(v2pl, "irac.lossGrades", ["C"]),
         {400: {"iracClass": {"inForce": "LOSS", "candidate": "DOUBTFUL"},
                "doubtfulAgeBand": {"inForce": None, "candidate": "D1"}}}),
        ("sma0MaxDpd 30 -> 15", mutate(v2pl, "sma.sma0MaxDpd", 15),
         {20: {"smaClass": {"inForce": "SMA_0", "candidate": "SMA_1"}}}),
        ("d2MaxDpd 1460 -> 1600", mutate(v2pl, "irac.doubtfulBands.d2MaxDpd", 1600),
         {1500: {"doubtfulAgeBand": {"inForce": "D3", "candidate": "D2"}}}),
        ("notchDowngradeStage2 3 -> 0", mutate(v2pl, "eclStaging.notchDowngradeStage2", 0),
         {"N": {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_1"}}}),
        ("classificationFloor SUB_STANDARD -> DOUBTFUL", mutate(v2pl, "restructure.classificationFloor", "DOUBTFUL"),
         {"R": {"iracClass": {"inForce": "SUB_STANDARD", "candidate": "DOUBTFUL"},
                "doubtfulAgeBand": {"inForce": None, "candidate": "D1"}}}),
        ("stageFloor STAGE_2 -> STAGE_3", mutate(v2pl, "restructure.stageFloor", "STAGE_3"),
         {"R": {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_3"}}}),
        ("holdMonths 12 -> 0", mutate(v2pl, "restructure.holdMonths", 0),
         {"R": {"stage": {"inForce": "STAGE_2", "candidate": "STAGE_1"},
                "iracClass": {"inForce": "SUB_STANDARD", "candidate": "STANDARD"}}}),
    ]
    by_ref = {in_ref[d]: d for d in IN_DPD}
    by_ref[r_ref] = "R"
    by_ref[n_ref] = "N"
    for n, (label, pl, expect) in enumerate(probes):
        pr = must(*draft("IN-RBI", pl, f"rbi_npa_staging_probe{n}"), f"probe {label}")
        st, pv = preview(f"rbi_npa_staging_probe{n}", pr["version"])
        got = {by_ref[m["applicationReference"]]: m for m in (pv or {}).get("moved") or []
               if m["applicationReference"] in by_ref}
        bad = []
        if sorted(got, key=str) != sorted(expect, key=str):
            bad.append(f"moved {sorted(got, key=str)} expected {sorted(expect, key=str)}")
        for d, chg in expect.items():
            if d in got and got[d].get("changes") != chg:
                bad.append(f"{d} DPD changes {got[d].get('changes')} expected {chg}")
            if d in got and not chg and got[d]["ecl"]["candidate"] <= got[d]["ecl"]["inForce"]:
                bad.append(f"{d} DPD ecl {got[d]['ecl']} did not rise")
        check(f"probe '{label}': the preview moves exactly the expected exposures, with the expected changes",
              st == 200 and not bad, f"{st} {'; '.join(bad)} {str(pv)[:200] if st != 200 else ''}")
    # daysPerMonth decides only for a restructure more than a few days old: no API dates a restructure, so the case is
    # dated 365 days back in decision's own database, then restored. 365 // 30 = 12 (the 12-month hold has run out,
    # unfloored in force) and 365 // 31 = 11 (floored under the probe).
    import sqlite3
    ddb = os.path.join(stack.data_dir, "decision.db")
    con = sqlite3.connect(ddb, timeout=30)
    try:
        cur = con.execute("select id, restructured_at from collections_cases where application_reference = ? "
                          "and status = 'RESTRUCTURED'", (r_ref,)).fetchall()
        if len(cur) != 1 or not isinstance(cur[0][1], int):
            check("[setup] the restructured exposure has one RESTRUCTURED case dated in epoch milliseconds", False,
                  str(cur))
            raise Abort("restructure date")
        case_id, dated = cur[0]
        con.execute("update collections_cases set restructured_at = ? where id = ?",
                    (dated - 365 * 86_400_000, case_id))
        con.commit()
    finally:
        con.close()
    try:
        pr = must(*draft("IN-RBI", mutate(v2pl, "restructure.daysPerMonth", 31), "rbi_npa_staging_probe_dpm"),
                  "probe daysPerMonth")
        st, pv = preview("rbi_npa_staging_probe_dpm", pr["version"])
        got = {by_ref[m["applicationReference"]]: m.get("changes") for m in (pv or {}).get("moved") or []
               if m["applicationReference"] in by_ref}
        check("probe 'daysPerMonth 30 -> 31' (restructure 365 days old): only the restructured exposure moves, "
              "unfloored in force and floored to SUB_STANDARD / STAGE_2 under the probe",
              st == 200 and got == {"R": {"stage": {"inForce": "STAGE_1", "candidate": "STAGE_2"},
                                          "iracClass": {"inForce": "STANDARD", "candidate": "SUB_STANDARD"}}},
              f"{st} {got}")
    finally:
        con = sqlite3.connect(ddb, timeout=30)
        try:
            con.execute("update collections_cases set restructured_at = ? where id = ?", (dated, case_id))
            con.commit()
        finally:
            con.close()
    st, pv = preview("rbi_npa_staging_probe_dpm", pr["version"])
    check("...and with the restructure date restored the same probe moves nothing (both sides floored)",
          st == 200 and pv.get("movedCount") == 0, f"{st} {str(pv)[:300]}")
    st2, a5 = active("IN-RBI")
    check("...and no probe moved the pack in force (v2)", a5.get("version") == 2, str(a5.get("version")))

    print("== 5e. a preview that could not read an input is INCOMPLETE and cannot be acknowledged ==")
    inc = must(*draft("IN-RBI", mutate(v2pl, "restructure.holdMonths", 24), "rbi_npa_staging_incomplete"),
               "incomplete-probe draft")
    dec_proc = next(pp for s_, pp in stack.procs if s_ == "decision")
    dec_proc.terminate()
    try:
        dec_proc.wait(timeout=20)
    except Exception:
        dec_proc.kill()
    stack.procs = [(s_, pp) for s_, pp in stack.procs if s_ != "decision"]
    time.sleep(1)
    try:
        st, pvi = preview("rbi_npa_staging_incomplete", inc["version"])
        outs = (pvi or {}).get("upstreamOutages") or []
        check("with decision-service down the preview still answers, saying incomplete and naming the failed read",
              st == 200 and pvi.get("incomplete") is True and pvi.get("truncated") is False and outs
              and "decision-service" in str(outs[0].get("reason")), f"{st} {str(pvi)[:400]}")
        st, b = ack(inc["id"])
        check("its acknowledgement is 409 PREVIEW_INCOMPLETE, nothing recorded",
              st == 409 and "PREVIEW_INCOMPLETE" in str(b), f"{st} {str(b)[:300]}")
    finally:
        stack._spawn("decision")
        check("[setup] decision-service restarted", H.wait_health(stack.ports["decision"]), "")
    st, pvc = preview("rbi_npa_staging_incomplete", inc["version"])
    check("with decision-service back the same preview is complete (incomplete false, no outage)",
          st == 200 and pvc.get("incomplete") is False and pvc.get("upstreamOutages") == [], f"{st} {str(pvc)[:300]}")
    st, b = ack(inc["id"])
    check("...and is acknowledged", st == 200, f"{st} {str(b)[:300]}")

    print("== 5c. a truncated preview cannot be acknowledged ==")
    REFS_EXTRA = book("IN-RBI", "NPA IN extra", 40, 10, None)
    v3 = must(*draft("IN-RBI", mutate(v2pl, "eclStaging.stage2Dpd", 20), "rbi_npa_staging_v3"), "v3 draft")
    must(*sign(v3["id"], "policy", POLICY), "v3 policy")
    st, pv3 = preview("rbi_npa_staging_v3", v3["version"])
    check("with more booked exposures than the cap the preview says truncated, with in-scope and evaluated counts",
          st == 200 and pv3.get("truncated") is True and pv3.get("exposuresInScope") == N_IN + 1
          and pv3.get("exposuresEvaluated") == N_IN, f"{st} {str(pv3)[:300]}")
    st, b = ack(v3["id"])
    check("its acknowledgement is 409 PREVIEW_TRUNCATED, nothing recorded", st == 409 and "PREVIEW_TRUNCATED" in str(b),
          f"{st} {str(b)[:300]}")
    st, b = sign(v3["id"], "model-risk", MRM)
    st2, a3 = active("IN-RBI")
    check("...so v3's model-risk sign-off stays 409 and v2 stays in force", st == 409 and a3.get("version") == 2,
          f"{st} {a3.get('version')}")
    st, b = preview("no_such_pack", 1)
    check("a preview of an unknown pack is 404", st == 404, f"{st}")
    st, b = preview("rbi_npa_staging_v2", 2, actor=None)
    check("a preview without X-Actor is 400", st == 400, f"{st}")

    print("== 6. a config outage: NPA_STAGING_UNREADABLE, labelled, never refused ==")
    cfg_proc = next(pp for s, pp in stack.procs if s == "config")
    cfg_proc.terminate()
    try:
        cfg_proc.wait(timeout=20)
    except Exception:
        cfg_proc.kill()
    stack.procs = [(s, pp) for s, pp in stack.procs if s != "config"]
    time.sleep(1)
    st, r = p("POST", f"/api/portfolio/exposures/{in_ref[100]}/ecl")
    check("with config down a saved run still answers 200, labelled NPA_STAGING_UNREADABLE, nothing pinned",
          st == 200 and r.get("stagingBasis") == "NPA_STAGING_UNREADABLE" and r.get("stagingPackCode") is None
          and (r.get("trace") or {}).get("stagingBasis") == "NPA_STAGING_UNREADABLE",
          f"{st} {str(r)[:300]}")
    stack._spawn("config")
    check("[setup] config-service restarted", H.wait_health(stack.ports["config"]), "")


def book(jur, name, i, dpd, grade):
    st = STACK
    cpu, orig, risk, por = st.url("counterparty"), st.url("origination"), st.url("risk"), st.url("portfolio")
    ccy = "INR" if jur == "IN-RBI" else "AED"
    ctry = "IN" if jur == "IN-RBI" else "AE"
    cp = must(*H.call(cpu, "POST", "/api/counterparties", {
        "legalName": name, "registrationNo": f"NPA-{int(time.time())}-{i}", "jurisdiction": jur,
        "segment": "MID_CORPORATE", "sector": "STEEL", "country": ctry, "presentationCurrency": ccy,
        "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
        "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user"), f"counterparty {name}")
    amount = 60_000_000 + i * 1_000_000
    app = must(*H.call(orig, "POST", "/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": name,
        "jurisdiction": jur, "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": amount,
        "currency": ccy, "tenorMonths": 60, "purpose": "capex", "collateralType": "PROPERTY",
        "collateralValue": int(amount * 0.8), "secured": True}, actor="rm.user"), f"application {name}")
    ref = app["reference"]
    must(*H.call(orig, "POST", f"/api/applications/{ref}/spread", {"periods": H.periods(1.0)}, actor="analyst.user"),
         f"spread {ref}")
    must(*H.call(orig, "POST", f"/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm {ref}")
    must(*H.call(risk, "POST", f"/api/risk/{ref}/rate", actor="analyst.user"), f"rate {ref}")
    must(*H.call(risk, "POST", f"/api/risk/{ref}/rating/confirm", actor="credit.officer"), f"rating confirm {ref}")
    if grade:
        must(*H.call(risk, "POST", f"/api/risk/{ref}/rating/override",
                     {"proposedGrade": grade, "reasonCode": "SECTOR_OUTLOOK", "note": f"e2e NPA -> {grade}",
                      "role": "CREDIT_COMMITTEE"}, actor="credit.committee"), f"override {ref} -> {grade}")
        must(*H.call(risk, "POST", f"/api/risk/{ref}/rating/confirm", actor="cro"), f"override confirm {ref}")
    H.call(risk, "POST", f"/api/risk/{ref}/capital", actor="credit.ops")
    H.call(risk, "POST", f"/api/risk/{ref}/pricing", actor="rm.user")
    must(*H.call(por, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"),
         f"register {ref}")
    env = {"source": "CORE_BANKING", "vendor": "Finacle", "idempotencyKey": f"NPA-{ref}-{dpd}", "payloadVersion": "v1",
           "payload": {"facilityRef": f"FAC-{ref}", "sanctionedLimit": amount, "outstanding": amount,
                       "currency": ccy, "overdueDays": dpd, "conductRating": 0.5, "accountStatus": "ACTIVE"}}
    must(*H.call(por, "POST", f"/api/portfolio/exposures/{ref}/ingest/core-banking", env, actor="credit.ops"),
         f"core-banking DPD {ref}")
    _, ex = H.call(por, "GET", f"/api/portfolio/exposures/{ref}")
    if (ex or {}).get("daysPastDue") != dpd or (grade and (ex or {}).get("finalGrade") != grade):
        check(f"[setup] {ref} booked at dpd {dpd} grade {grade or 'model'}", False, str(ex)[:300])
        raise Abort("book")
    return ref


def restructure(ref):
    """A RESTRUCTURED collections case on the deal's facility, dated now (the floor reads only the case's status and
    restructure date, as e2e_india_rbi does)."""
    st = STACK
    orig, dec, por = st.url("origination"), st.url("decision"), st.url("portfolio")
    facs = must(*H.call(orig, "GET", f"/api/applications/{ref}/facilities"), f"facilities {ref}")
    case = must(*H.call(dec, "POST", f"/api/collections/{ref}/open",
                        {"facilityRef": facs[0]["reference"], "daysPastDue": 95, "overdueAmount": 5_000_000},
                        actor="collections.ops"), f"collections case {ref}")
    must(*H.call(dec, "POST", f"/api/collections/{case['id']}/restructure/propose",
                 {"newTenorMonths": 84, "reason": "e2e NPA staging: stretch the tenor"}, actor="collections.ops"),
         f"restructure proposal {ref}")
    done = must(*H.call(dec, "POST", f"/api/collections/{case['id']}/restructure/applied", {},
                        actor="collections.ops"), f"restructure applied {ref}")
    _, ex = H.call(por, "GET", f"/api/portfolio/exposures/{ref}")
    if done.get("status") != "RESTRUCTURED" or not done.get("restructuredAt") or (ex or {}).get("daysPastDue") != 0:
        check(f"[setup] {ref} restructured at 0 DPD", False, f"{str(done)[:300]} {str(ex)[:200]}")
        raise Abort("restructure")


def downgrade(ref, notches):
    """Override the rating of record `notches` below the grade it was booked at and re-book at 0 DPD: the booking keeps
    its origination grade. The target must not be a SICR grade, so the notch rule alone decides the stage."""
    st = STACK
    risk, por = st.url("risk"), st.url("portfolio")
    _, ex0 = H.call(por, "GET", f"/api/portfolio/exposures/{ref}")
    booked = (ex0 or {}).get("finalGrade")
    i = LADDER.index(booked) if booked in LADDER else 99
    if i + notches > LADDER.index("B"):
        check(f"[setup] {ref} booked at {booked}: {notches} notches below it is not a SICR-free grade", False, "")
        raise Abort("downgrade")
    grade = LADDER[i + notches]
    must(*H.call(risk, "POST", f"/api/risk/{ref}/rating/override",
                 {"proposedGrade": grade, "reasonCode": "SECTOR_OUTLOOK", "note": f"e2e NPA notch {booked} -> {grade}",
                  "role": "CREDIT_COMMITTEE"}, actor="credit.committee"), f"override {ref} -> {grade}")
    must(*H.call(risk, "POST", f"/api/risk/{ref}/rating/confirm", actor="cro"), f"override confirm {ref}")
    must(*H.call(por, "POST", f"/api/portfolio/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"),
         f"re-book {ref}")
    _, ex = H.call(por, "GET", f"/api/portfolio/exposures/{ref}")
    if (ex or {}).get("finalGrade") != grade or (ex or {}).get("originationGrade") != booked \
            or (ex or {}).get("daysPastDue") != 0:
        check(f"[setup] {ref} booked {booked}, now {grade} at 0 DPD", False, str(ex)[:300])
        raise Abort("downgrade")
    return booked, grade


STACK = None


def main():
    global STACK
    print(f"== {NAME}: private stack ==")
    stack = H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit"], {}, "npa-staging",
                    per_service_env={"portfolio": {"HELIX_PORTFOLIO_STAGING_PREVIEW_MAX_EXPOSURES": str(N_IN)}})
    STACK = stack
    try:
        stack.start()
        run(stack)
    except Abort as a:
        check(f"aborted at {a}", False, "")
    except Exception as e:  # noqa: BLE001
        check("unexpected failure", False, f"{type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()
    finally:
        stack.stop(keep_data=os.environ.get("KEEP_DATA") == "1")
    print(f"\n{NAME}: {R.passed} passed, {R.failed} failed")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
