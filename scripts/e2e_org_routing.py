#!/usr/bin/env python3
"""
Week U2, lane a: DoA level and committee by org unit.

  DealSelector  orgUnits / orgLevels sit OUTSIDE keys(): the default problems / closedProblems refuse them ("not
                evaluated on this path: it needs the deal's placement"); only the DOA_MATRIX level opts in
  OrgUnits      helix-common: ORG_STRUCTURE / ORG_UNIT read live and strictly (502 ORG_UNITS_UNAVAILABLE)
  placement     the APPLICATION's branchCode -> the chain up to the root; no branch, a branch not ACTIVE or a broken
                chain is NOT_STATED and matches no org key (never the counterparty's home branch)
  DOA level     {orgUnits: [<zone>], authority: CREDIT_COMMITTEE, committee, quorum, label, composition, ...}: may only
                RAISE the authority; routing reads the placement STRICTLY, only when the pack declares such a level
                (502 ORG_PLACEMENT_UNAVAILABLE, nothing routed), and records routingBasis.orgPlacement

Sections:
  0. preflight: no rule pack or master on the stack carries an org spelling; the suite's org tree, built through
     maker-checker under the shipped HO / ZONE / REGION / BRANCH structure
  1. control: under the shipped pack, deals at a zone branch, at the other zone and with no branch preview with no
     orgPlacement key
  2. authoring (a private jurisdiction): an unknown unit, a retired unit, orgLevels alone, orgLevels naming the wrong
     level, a malformed code, a scoped level below the ladder are refused by the dry run and the draft (400, nothing
     drafted); a unit retired between draft and sign-off refuses the sign-off (409)
  3. refusals elsewhere: a stage `when`, a variant `when`, an ELIGIBILITY_POLICY scope and an AUTO_DECISION_POLICY scope
     naming orgUnits are 400, nothing written; the existing unknown-key and scheme-in-variant messages are unchanged
  4. routing under a transient IN-RBI pack with one org-scoped committee level for the suite's zone: the zone deal,
     the other zone's, the no-branch deal (whose counterparty's home branch is under the zone), a retired branch; the
     exposure-norm preview agrees; an amount-increasing amendment on a zone deal records the level and the placement
  5. outage: a private decision-service whose org read is dead: the zone route and preview are 502
     ORG_PLACEMENT_UNAVAILABLE, nothing stored, the shared deal's status unchanged
  6. restore: the original pack re-authored and compared canonically; the previews byte-identical to the control; the
     post-restore preview on the outage boot is 200 with no orgPlacement (no read); figures of record unchanged
"""
import copy
import datetime
import json
import os
import sqlite3
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_org_hierarchy as H  # noqa: E402  (fixtures only: its counters are not used)
from doa_governed import governed  # noqa: E402

ROOT = H.ROOT
SUITE = "e2e_org_routing"
SUF = datetime.datetime.now().strftime("%H%M%S%f")[:9]
PASS, FAIL = 0, 0
MAKER, CHECKER = "config.admin", "config.checker"
call = H.call
canon = H.canon
msg = H.msg


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {str(detail)[:600]}")
    return bool(cond)


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {str(b)[:600]}")
        print(f"== {SUITE}: {PASS} passed, {FAIL + 1} failed ==")
        sys.exit(1)
    return b


def put(mtype, key, payload):
    st, rec = H.submit(mtype, key, payload)
    rec = must(st, rec, f"submit {mtype}/{key}")
    return must(*H.approve(rec["id"]), f"approve {mtype}/{key}")


# ------------------------------------------------------------------ the suite's org tree
ZA, ZB = f"ZA{SUF}", f"ZB{SUF}"
RA, RB = f"RA{SUF}", f"RB{SUF}"
BA1, BA2, BB1, BX = f"BA1{SUF}", f"BA2{SUF}", f"BB1{SUF}", f"BX{SUF}"
TREE = [(ZA, "ZONE", "HO"), (ZB, "ZONE", "HO"), (RA, "REGION", ZA), (RB, "REGION", ZB),
        (BA1, "BRANCH", RA), (BA2, "BRANCH", RA), (BB1, "BRANCH", RB), (BX, "BRANCH", RA)]
N = [0]


def cp_body(tag, home=None):
    N[0] += 1
    b = {"legalName": f"OrgRoute {tag} {SUF} Ltd", "legalForm": "PUBLIC_LTD", "registrationNo": f"ORT{tag}{SUF}{N[0]}",
         "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": f"E2E_ORT_{SUF}", "country": "IN",
         "listedEntity": True, "regulatedFi": False, "pep": False, "adverseMedia": False,
         "highRiskJurisdiction": False, "complexOwnership": False}
    if home:
        b["homeBranchCode"] = home
    return b


def deal(tag, branch=None, home=None, amount=5.0e7):
    cp = must(*call("POST", "/counterparty/api/counterparties", cp_body(tag, home)), f"counterparty {tag}")
    app = must(*call("POST", "/origination/api/applications", H.app_body(cp, amount, branch=branch)), f"deal {tag}")
    H.rate(app["reference"])
    return cp, app["reference"]


def preview(ref, base=None):
    path = f"/decision/api/decisions/{ref}/exposure-norms" if base is None else f"/api/decisions/{ref}/exposure-norms"
    return call("GET", path, actor=None, base=base)


def strip(p, *keys):
    return {k: v for k, v in (p or {}).items() if k not in keys}


def app_status(ref):
    st, a = call("GET", f"/origination/api/applications/{ref}", actor=None)
    return (a or {}).get("status") if st == 200 else f"HTTP {st}"


def refused(label, st, b, status=400, needle=None):
    ok = st == status and (needle is None or needle.lower() in msg(b).lower())
    check(label, ok, f"HTTP {st} {msg(b)[:400]}")


def problems_of(b):
    return (b or {}).get("problems", []) if isinstance(b, dict) else []


def main():
    scratch = tempfile.mkdtemp(prefix="e2e_org_routing_")
    live_dir = os.environ.get("HELIX_DATA_DIR") or os.path.join(ROOT, "data")
    st, cur = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX", actor=None)
    cur = must(st, cur, "current IN-RBI DOA_MATRIX")
    original = copy.deepcopy(cur["payload"])
    pack_code = cur["code"]
    authored = [False]
    try:
        run(scratch, live_dir, original, pack_code, authored, lambda p: None)
    finally:
        if authored[0]:
            restore(original, pack_code)
        cleanup()
        shutil.rmtree(scratch, ignore_errors=True)
    print(f"\n== {SUITE}: {PASS} passed, {FAIL} failed ==")
    sys.exit(0 if FAIL == 0 else 1)


def author(payload, pack_code, jurisdiction="IN-RBI"):
    st, d = call("POST", "/config/api/rulepacks", {"jurisdiction": jurisdiction, "type": "DOA_MATRIX",
                                                   "code": pack_code, "payload": payload}, actor="pack.author.alice")
    if st != 200:
        return st, d
    call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor="policy.betty")
    return call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=model-risk", actor="modelrisk.carol")


def restore(original, pack_code):
    st, b = author(governed(original), pack_code)
    if st != 200:
        print(f"  WARN  could not re-author the original DOA_MATRIX ({st} {msg(b)[:200]})")


def cleanup():
    """Retire the suite's tree bottom-up, where U1 f's rules allow (no pack names it once restored)."""
    for code, level, parent in reversed(TREE):
        rec = H.active_record("ORG_UNIT", code)
        if not rec or not (rec.get("payload") or {}).get("active"):
            continue
        st, r = H.submit("ORG_UNIT", code, H.unit(code, level, parent, active=False))
        if st == 200:
            H.approve(r["id"])


def org_level(units, **kw):
    lv = {"orgUnits": units, "authority": "CREDIT_COMMITTEE", "committee": True, "quorum": 3,
          "committee_label": f"Zone {ZA} credit committee", "composition": "Zone head-chaired, with the zone risk officer",
          "max_amount": 2.5e8, "min_grade": "B"}
    lv.update(kw)
    return lv


def run(scratch, live_dir, original, pack_code, authored, _):
    # ---------------------------------------------------------------- 0
    print("== 0. Preflight and the suite's org tree ==")
    con = sqlite3.connect(os.path.join(live_dir, "config.db"))
    try:
        packs = con.execute("SELECT type, code, version FROM rule_packs WHERE active = 1 AND (payload LIKE "
                            "'%\"orgUnit%' OR payload LIKE '%\"orgLevel%')").fetchall()
        masters = con.execute("SELECT master_type, record_key FROM master_records WHERE status = 'ACTIVE' AND "
                              "master_type <> 'ACTOR_ROLE' AND (payload LIKE '%\"orgUnit%' OR payload LIKE '%\"orgLevel%')"
                              ).fetchall()
    finally:
        con.close()
    check("preflight: no ACTIVE rule pack carries an org selector spelling (this suite's own superseded versions and refused drafts are history, never in force)", not packs, packs)
    check("preflight: no ACTIVE master other than ACTOR_ROLE carries an org selector spelling", not masters, masters)
    for code, level, parent in TREE:
        put("ORG_UNIT", code, H.unit(code, level, parent))
    check("the suite's tree is ACTIVE (two zones, a region each, three branches and a spare under the first)",
          all((H.active_record("ORG_UNIT", c) or {}).get("payload", {}).get("active") for c, _, _ in TREE))

    # Deals: Z at a branch under ZA; O under ZB; NB with no branch (its counterparty's home branch is under ZA);
    # R at BA2 (retired later); ZM for the amendment; Z3 for the outage (never routed on the shared stack).
    cp_z, z = deal("Z", branch=BA1)
    cp_o, o = deal("O", branch=BB1)
    cp_n, nb = deal("N", home=BA1)
    cp_r, r = deal("R", branch=BA2)
    cp_m, zm = deal("M", branch=BA1)
    cp_3, z3 = deal("3", branch=BA1)
    st, gn = call("GET", f"/origination/api/applications/{nb}", actor=None)
    check("the no-branch deal states no branch while its counterparty's home branch is under the zone",
          "branchCode" not in (gn or {}) and cp_n.get("homeBranchCode") == BA1, f"{gn.get('branchCode')} {cp_n}")
    figures_before = {ref: H.figures_of_record(ref) for ref in (z, o, nb)}
    status_before = {ref: app_status(ref) for ref in (z, o, nb, r, z3)}

    # ---------------------------------------------------------------- 1
    print("\n== 1. Control: the shipped pack reads no placement ==")
    control = {}
    for name, ref in (("zone", z), ("other zone", o), ("no branch", nb), ("retired-later", r), ("outage", z3)):
        st, p = preview(ref)
        control[ref] = must(st, p, f"control preview {name}")
        check(f"control: the {name} deal's preview carries no orgPlacement and no scopedDoaLevel",
              "orgPlacement" not in p and "scopedDoaLevel" not in p, list(p.keys()))
    check("control: a zone deal and an other-zone deal of the same shape resolve the same authority and rule",
          control[z].get("requiredAuthority") == control[o].get("requiredAuthority")
          and control[z].get("ruleApplied") == control[o].get("ruleApplied"),
          f"{control[z].get('requiredAuthority')} / {control[o].get('requiredAuthority')}")

    # ---------------------------------------------------------------- 2
    print("\n== 2. Authoring: refused by the dry run and the draft; a unit retired before sign-off refuses it ==")
    kjur = f"KW-{SUF}"
    kcode = f"k_doa_org_{SUF}"
    base = governed(original)

    def with_level(lv):
        return dict(copy.deepcopy(base), levels=[lv] + copy.deepcopy(base["levels"]))

    st, b0 = call("POST", "/config/api/rulepacks/doa-matrix/validate", base, actor=MAKER)
    baseline = set(problems_of(b0))
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", with_level(org_level([ZA])), actor=MAKER)
    new = [p for p in problems_of(b) if p not in baseline]
    check("dry run: a level scoped by an ACTIVE zone adds no problem", st == 200 and not new, (st, new))
    # The retired probe: put a spare unit, then retire it.
    retired = f"RT{SUF}"
    put("ORG_UNIT", retired, H.unit(retired, "BRANCH", RB))
    put("ORG_UNIT", retired, H.unit(retired, "BRANCH", RB, active=False))
    cases = [
        ("an unknown unit", org_level([f"NOPE{SUF}"]), "is not an org unit"),
        ("a retired unit", org_level([retired]), "is retired"),
        ("orgLevels alone", {k: v for k, v in org_level([ZA], orgLevels=["ZONE"]).items() if k != "orgUnits"},
         "orgLevels names no unit"),
        ("orgLevels naming the wrong level", org_level([ZA], orgLevels=["REGION"]), "not one of the orgLevels"),
        ("orgLevels naming no level of the structure", org_level([ZA], orgLevels=["SUBZONE"]),
         "not a level of the ACTIVE ORG_STRUCTURE"),
        ("a malformed unit code", org_level(["za-lower case"]), "must list org unit codes"),
        ("a scoped level below the ladder", org_level([ZA], authority="RM_HEAD", committee=False, quorum=None,
                                                      max_amount=2.5e8, min_grade="B"), "below the unscoped ladder"),
    ]
    for label, lv, needle in cases:
        lv = {k: v for k, v in lv.items() if v is not None}
        payload = with_level(lv)
        st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", payload, actor=MAKER)
        check(f"dry run refuses {label}", st == 200 and any(needle.lower() in str(p).lower() for p in problems_of(b)),
              (st, problems_of(b)))
        st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "DOA_MATRIX", "code": kcode,
                                                       "payload": payload}, actor="pack.author.alice")
        refused(f"the draft is 400 for {label}", st, b, 400, needle)
    st, drafts = call("GET", f"/config/api/rulepacks/history?jurisdiction={kjur}&type=DOA_MATRIX", actor=None)
    check("nothing was drafted on the private line", st in (200, 404) and not (drafts if isinstance(drafts, list) else []),
          (st, drafts))
    # A unit retired between draft and sign-off.
    st, d = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "DOA_MATRIX", "code": kcode,
                                                   "payload": with_level(org_level([BX]))}, actor="pack.author.alice")
    d = must(st, d, "a valid draft naming the spare branch")
    put("ORG_UNIT", BX, H.unit(BX, "BRANCH", RA, active=False))
    st, b = call("POST", f"/config/api/rulepacks/{d['id']}/signoff?control=policy", actor="policy.betty")
    refused("a unit retired between draft and sign-off refuses the sign-off (409, naming it)", st, b, 409, "is retired")
    st, dd = call("GET", f"/config/api/rulepacks/{d['id']}", actor=None)
    check("the refused draft stays unsigned and inactive",
          st == 200 and not dd.get("active") and not dd.get("policySignedOffBy"), dd)

    # ---------------------------------------------------------------- 3
    print("\n== 3. Paths that do not read the placement refuse the org keys ==")
    stages = [
        {"key": "INTAKE", "label": "Intake", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24},
        {"key": "ZONE_VISIT", "label": "Zone visit", "autonomy": "A", "ai": False, "humanGate": False, "slaHours": 24,
         "when": {"orgUnits": [ZA]}},
        {"key": "APPROVAL", "label": "Approval", "autonomy": "D", "ai": False, "humanGate": True, "slaHours": 24}]
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "WORKFLOW_DEFINITION",
                                                   "code": f"k_wf_org_{SUF}",
                                                   "payload": {"segment": "SME", "stages": stages}},
                 actor="wf.author.k")
    refused("a stage `when` naming orgUnits is 400 (not evaluated on this path)", st, b, 400,
            "orgUnits is not evaluated on this path")
    st, h = call("GET", f"/config/api/rulepacks/history?jurisdiction={kjur}&type=WORKFLOW_DEFINITION", actor=None)
    check("... and no workflow draft was written", not (h if isinstance(h, list) else []), h)
    tkey = f"K_ORG_LETTER_{SUF}"
    st, b = H.submit("DOC_TEMPLATE_MASTER", tkey, {"format": "DOCX", "clauses": ["definitions", "facility"],
                                                    "variants": [{"id": "ZONE", "when": {"orgUnits": [ZA]},
                                                                  "clauses": ["definitions"]}]})
    refused("a template variant `when` naming orgUnits is 400", st, b, 400, "orgUnits is not evaluated on this path")
    check("... and no template record was written", H.active_record("DOC_TEMPLATE_MASTER", tkey) is None
          and not _pending("DOC_TEMPLATE_MASTER", tkey))
    st, el = call("GET", "/config/api/masters/ELIGIBILITY_POLICY", actor=None)
    elp = copy.deepcopy(must(st, el, "eligibility policies")[0]["payload"])
    elp["scope"] = {"segments": ["SME"], "orgUnits": [ZA]}
    ekey = f"E2E_ORG_{SUF}"
    st, b = H.submit("ELIGIBILITY_POLICY", ekey, elp)
    refused("an ELIGIBILITY_POLICY scope naming orgUnits is 400", st, b, 400, "scope.orgUnits is not evaluated")
    check("... and no eligibility record was written", not _pending("ELIGIBILITY_POLICY", ekey)
          and H.active_record("ELIGIBILITY_POLICY", ekey) is None)
    st, ad = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=AUTO_DECISION_POLICY", actor=None)
    adp = copy.deepcopy(must(st, ad, "auto-decision policy")["payload"])
    adp["schemes"][0]["scope"] = dict(adp["schemes"][0].get("scope") or {}, orgUnits=[ZA])
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "AUTO_DECISION_POLICY",
                                                   "code": f"k_auto_org_{SUF}", "payload": adp}, actor="pack.author.alice")
    refused("an AUTO_DECISION_POLICY scheme scope naming orgUnits is 400", st, b, 400,
            "schemes[0].scope.orgUnits is not evaluated")
    st, h = call("GET", f"/config/api/rulepacks/history?jurisdiction={kjur}&type=AUTO_DECISION_POLICY", actor=None)
    check("... and no auto-decision draft was written", not (h if isinstance(h, list) else []), h)
    # The existing messages read as at the cut: keys() is unchanged (its order is a Map.of's, salted per JVM, so the
    # set of keys it lists is pinned, not their order).
    cut_keys = {"jurisdictions", "jurisdiction", "segments", "segment", "facilityTypes", "facilityType",
                "facility_types", "facility_type", "schemes", "scheme", "sectors", "sector", "minAmount",
                "min_amount_band", "maxAmount", "max_amount_band", "amountCurrency", "amount_currency"}
    bad_stage = copy.deepcopy(stages)
    bad_stage[1]["when"] = {"segmnts": ["SME"]}
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "WORKFLOW_DEFINITION",
                                                   "code": f"k_wf_org_{SUF}",
                                                   "payload": {"segment": "SME", "stages": bad_stage}},
                 actor="wf.author.k")
    m = msg(b)
    listed = set()
    if "is not a selector key (one of [" in m:
        listed = {k.strip() for k in m.split("is not a selector key (one of [", 1)[1].split("]", 1)[0].split(",")}
    check("the unknown-key refusal reads as at the cut: '<path>.segmnts is not a selector key (one of [...])' listing "
          "exactly the cut's keys (no org key)", st == 400 and ".segmnts is not a selector key (one of [" in m
          and listed == cut_keys, (st, m[:500], listed ^ cut_keys))
    st, b = H.submit("DOC_TEMPLATE_MASTER", tkey, {"format": "DOCX", "clauses": ["definitions"],
                                                    "variants": [{"id": "S", "when": {"schemes": ["X"]},
                                                                  "clauses": ["definitions"]}]})
    gen = set()
    if "name only keys the generator evaluates (" in msg(b):
        gen = {k.strip() for k in msg(b).split("name only keys the generator evaluates (", 1)[1].rsplit(")", 1)[0]
               .split(",")}
    check("the scheme-in-variant refusal reads as at the cut (state no scheme and no sector), listing exactly the "
          "cut's generator keys (no org key)", st == 400 and "state no scheme and no sector" in msg(b)
          and gen == cut_keys - {"schemes", "scheme", "sectors", "sector"}, (st, msg(b)[:400], gen))

    # ---------------------------------------------------------------- 4
    print("\n== 4. Routing under a transient IN-RBI pack with an org-scoped committee level ==")
    org_pack = with_level(org_level([ZA]))
    authored[0] = True
    must(*author(org_pack, pack_code), "author and sign the org pack")
    st, act = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX", actor=None)
    check("the org pack is in force", st == 200 and (act or {}).get("payload", {}).get("levels", [{}])[0].get(
        "orgUnits") == [ZA], (act or {}).get("version"))
    ctl_dev = "deviation present" in str(control[z].get("ruleApplied"))
    expect = "BOARD_COMMITTEE" if ctl_dev else "CREDIT_COMMITTEE"
    st, pz = preview(z)
    pz = must(st, pz, "preview zone")
    sc = pz.get("scopedDoaLevel") or {}
    op = pz.get("orgPlacement") or {}
    check(f"preview: the zone deal resolves {expect} on the org-scoped level",
          pz.get("requiredAuthority") == expect and (sc.get("scope") or {}).get("orgUnits") == [ZA], (pz.get("requiredAuthority"), sc))
    check("preview: the zone deal's placement is PLACED with its chain branch -> region -> zone -> HO",
          op.get("status") == "PLACED" and op.get("branchCode") == BA1
          and [u.get("code") for u in op.get("chain", [])] == [BA1, RA, ZA, "HO"]
          and [u.get("level") for u in op.get("chain", [])] == ["BRANCH", "REGION", "ZONE", "HO"], op)
    for name, ref, want in (("other zone", o, ("PLACED", None)), ("no-branch", nb, ("NOT_STATED", "NO_BRANCH"))):
        st, p = preview(ref)
        p = must(st, p, f"preview {name}")
        opx = p.get("orgPlacement") or {}
        check(f"preview: the {name} deal routes the ladder (authority and rule equal the control's), no scoped level",
              p.get("requiredAuthority") == control[ref].get("requiredAuthority")
              and p.get("ruleApplied") == control[ref].get("ruleApplied") and "scopedDoaLevel" not in p,
              (p.get("requiredAuthority"), p.get("ruleApplied"), control[ref].get("ruleApplied")))
        check(f"preview: the {name} deal's placement is {want[0]}{' ' + want[1] if want[1] else ''}",
              opx.get("status") == want[0] and opx.get("reason") == want[1], opx)
        check(f"preview: the {name} deal's preview equals the control's apart from orgPlacement and the pack version",
              canon(strip(p, "orgPlacement", "doaPackVersion")) == canon(strip(control[ref], "doaPackVersion")),
              H.hint(canon(strip(p, "orgPlacement", "doaPackVersion")), canon(strip(control[ref], "doaPackVersion"))))
    # A branch retired after the deal was created.
    put("ORG_UNIT", BA2, H.unit(BA2, "BRANCH", RA, active=False))
    st, pr = preview(r)
    pr = must(st, pr, "preview retired-branch deal")
    check("a deal whose branch was retired after creation is NOT_STATED BRANCH_NOT_ACTIVE and routes the ladder",
          (pr.get("orgPlacement") or {}).get("reason") == "BRANCH_NOT_ACTIVE"
          and pr.get("requiredAuthority") == control[r].get("requiredAuthority") and "scopedDoaLevel" not in pr,
          (pr.get("orgPlacement"), pr.get("requiredAuthority")))
    # Real routes.
    st, dz = call("POST", f"/decision/api/decisions/{z}/route", actor="credit.ops")
    dz = must(st, dz, "route the zone deal")
    rb = dz.get("routingBasis") or {}
    check(f"route: the zone deal is routed to {expect} in committee mode",
          dz.get("requiredAuthority") == expect and dz.get("committeeMode") is True, (dz.get("requiredAuthority"),
                                                                                       dz.get("committeeMode")))
    if not ctl_dev:
        check("route: quorum max(2, 3, default) = 3, with the level's label and composition",
              dz.get("quorumRequired") == 3 and dz.get("committeeLabel") == f"Zone {ZA} credit committee"
              and dz.get("committeeComposition") == "Zone head-chaired, with the zone risk officer",
              (dz.get("quorumRequired"), dz.get("committeeLabel"), dz.get("committeeComposition")))
    else:
        # The deal carries a deviation (the control escalated too), so the org level's CREDIT_COMMITTEE escalates one
        # level, to the ladder's BOARD_COMMITTEE level, whose label and quorum apply; the amendment below (no deviation)
        # proves the org level's own quorum and label.
        board = [lv for lv in governed(original)["levels"] if lv.get("authority") == "BOARD_COMMITTEE"][0]
        check("route: the deviation escalates the org level one tier, to the ladder's board level (its label, quorum "
              ">= 2)", dz.get("committeeLabel") == board.get("committee_label") and dz.get("quorumRequired") >= 2
              and (rb.get("scopedDoaLevel") or {}).get("scopedAuthority") == "BOARD_COMMITTEE",
              (dz.get("committeeLabel"), dz.get("quorumRequired"), rb.get("scopedDoaLevel")))
    check("route: the rule text names the scoped level and its orgUnits",
          f"[scoped level; orgUnits {ZA}]" in str(dz.get("ruleApplied")), dz.get("ruleApplied"))
    check("route: routingBasis.scopedDoaLevel.scope.orgUnits is the zone, not lifted",
          (rb.get("scopedDoaLevel") or {}).get("scope", {}).get("orgUnits") == [ZA]
          and (rb.get("scopedDoaLevel") or {}).get("lifted") is False, rb.get("scopedDoaLevel"))
    check("route: routingBasis.orgPlacement is PLACED with the same chain as the preview",
          canon(rb.get("orgPlacement")) == canon(op), (rb.get("orgPlacement"), op))
    for name, ref in (("other-zone", o), ("no-branch", nb)):
        st, dx = call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops")
        dx = must(st, dx, f"route the {name} deal")
        check(f"route: the {name} deal routes the control's authority and rule, with orgPlacement and no scoped level",
              dx.get("requiredAuthority") == control[ref].get("requiredAuthority")
              and dx.get("ruleApplied") == control[ref].get("ruleApplied")
              and "orgPlacement" in (dx.get("routingBasis") or {})
              and "scopedDoaLevel" not in (dx.get("routingBasis") or {}),
              (dx.get("requiredAuthority"), dx.get("ruleApplied")))
        want = ("PLACED", None) if ref == o else ("NOT_STATED", "NO_BRANCH")
        opr = (dx.get("routingBasis") or {}).get("orgPlacement") or {}
        check(f"route: the {name} deal's recorded placement is {want[0]}{' ' + want[1] if want[1] else ''} (never the "
              "counterparty's home branch, which is in the zone)", (opr.get("status"), opr.get("reason")) == want, opr)
    # Amount-increasing amendment on a zone deal.
    st, fs = call("GET", f"/origination/api/applications/{zm}/facilities", actor=None)
    fref = must(st, fs, "zone deal facilities")[0]["reference"]
    st, am = call("POST", f"/decision/api/amendments/{zm}/propose",
                  {"facilityRef": fref, "newAmount": 6.0e7, "reason": "zone expansion"}, actor="rm.user")
    if check("an amount-increasing amendment on a zone deal is proposed", st == 200, (st, msg(am)[:300])):
        check("the amendment routes to the org-scoped committee level (CREDIT_COMMITTEE), not below it",
              am.get("requiredAuthority") == "CREDIT_COMMITTEE", am.get("requiredAuthority"))
        ev = H.audit_of("decision", "FacilityAmendment", str(am["id"]), "FACILITY_AMENDMENT_PROPOSED")
        det = (ev[0].get("detail") or {}) if ev else {}
        check("the amendment's committee is the org level's: committee class, quorum max(2, 3, default) = 3",
              det.get("committeeClass") is True and det.get("quorumRequired") == 3, str(det)[:300])
        check("the amendment's evidence records the same scoped level and placement",
              (det.get("scopedDoaLevel") or {}).get("scope", {}).get("orgUnits") == [ZA]
              and (det.get("orgPlacement") or {}).get("status") == "PLACED"
              and [u.get("code") for u in (det.get("orgPlacement") or {}).get("chain", [])] == [BA1, RA, ZA, "HO"],
              str(det)[:500])
        call("POST", f"/decision/api/amendments/{am['id']}/reject", {"reason": "probe only"}, actor="credit.officer")

    # ---------------------------------------------------------------- 5
    print("\n== 5. Outage: a private decision-service whose org read is dead ==")
    priv = H.Private("decision-service", os.path.join(scratch, "dec"), scratch)
    os.makedirs(priv.datadir, exist_ok=True)
    shared = ["--helix.config-service.base-url=http://127.0.0.1:8081",
              "--helix.origination-service.base-url=http://127.0.0.1:8083",
              "--helix.risk-service.base-url=http://127.0.0.1:8084",
              "--helix.limit-service.base-url=http://127.0.0.1:8088",
              "--helix.counterparty-service.base-url=http://127.0.0.1:8082",
              f"--helix.org-units.base-url=http://127.0.0.1:{priv.dead}"]
    try:
        up = priv.boot("org-dead", extra=shared)
        check("the private decision-service boots with its org read pointed at a dead port", up, priv.log)
        if up:
            st, b = call("POST", f"/api/decisions/{z3}/route", actor="credit.ops", base=priv.base())
            refused("routing the zone deal on the outage boot is 502 ORG_PLACEMENT_UNAVAILABLE", st, b, 502,
                    "ORG_PLACEMENT_UNAVAILABLE")
            check("... in one plain reason: the inner org read's code and closing clause are not repeated",
                  "ORG_UNITS_UNAVAILABLE" not in msg(b) and "could not be read from config-service" in msg(b)
                  and msg(b).count("nothing was") == 1, msg(b)[:400])
            con = sqlite3.connect(os.path.join(priv.datadir, "decision.db"))
            try:
                n = con.execute("SELECT count(*) FROM credit_decisions WHERE application_reference = ?",
                                (z3,)).fetchone()[0]
            finally:
                con.close()
            check("... the private store holds no decision row for it", n == 0, n)
            check("... and the shared deal's status is unchanged", app_status(z3) == status_before[z3],
                  (status_before[z3], app_status(z3)))
            st, b = preview(z3, base=priv.base())
            refused("the exposure-norm preview of the zone deal on the outage boot is 502 too", st, b, 502,
                    "ORG_PLACEMENT_UNAVAILABLE")

            # ------------------------------------------------------------ 6 (restore first, then the no-read proof)
            print("\n== 6. Restore ==")
            restore(original, pack_code)
            authored[0] = False
            st, b = preview(z3, base=priv.base())
            check("after the restore, the zone deal's preview on the outage boot is 200 with no orgPlacement (no read)",
                  st == 200 and "orgPlacement" not in (b or {}), (st, msg(b)[:300]))
    finally:
        priv.stop()
    if authored[0]:
        print("\n== 6. Restore ==")
        restore(original, pack_code)
        authored[0] = False
    st, act = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=DOA_MATRIX", actor=None)
    check("the original IN-RBI payload is in force again (canonically, in the validator's form)",
          st == 200 and canon(act.get("payload")) == canon(governed(original)), act.get("version"))
    for name, ref in (("outage", z3),):
        st, p = preview(ref)
        check(f"the {name} deal's preview is byte-identical to the control's again (pack version aside)",
              st == 200 and canon(strip(p, "doaPackVersion")) == canon(strip(control[ref], "doaPackVersion")),
              H.hint(canon(strip(p, "doaPackVersion")), canon(strip(control[ref], "doaPackVersion"))))
    for ref in (z, o, nb):
        check(f"figures of record of {ref} (rating, pricing, capital) are byte-identical before and after",
              H.figures_of_record(ref) == figures_before[ref])
    check("the status of the outage deal and the retired-branch deal is unchanged",
          app_status(z3) == status_before[z3] and app_status(r) == status_before[r])


def _pending(mtype, key):
    st, q = call("GET", "/config/api/masters/queue/pending", actor=None)
    return [x for x in (q or []) if x.get("masterType") == mtype and x.get("recordKey") == key] if st == 200 else []


if __name__ == "__main__":
    main()
