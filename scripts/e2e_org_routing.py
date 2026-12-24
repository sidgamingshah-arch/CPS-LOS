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
     orgPlacement key; fresh deals at a CREDIT_COMMITTEE-tier amount ROUTE with no orgPlacement / scopedDoaLevel, the
     with-branch and no-branch bases equal (deal references aside)
  2. authoring (a private jurisdiction): an unknown unit, a retired unit, orgLevels alone, orgLevels naming the wrong
     level, a malformed code, a scoped level below the ladder are refused by the dry run and the draft (400, nothing
     drafted); a unit retired between draft and sign-off refuses the sign-off (409)
  3. refusals elsewhere: a stage `when`, a variant `when`, an ELIGIBILITY_POLICY scope and an AUTO_DECISION_POLICY scope
     naming orgUnits are 400, nothing written; the existing unknown-key and scheme-in-variant messages are unchanged
  4. routing under a transient IN-RBI pack with one org-scoped committee level for the suite's zone: the zone deal,
     the other zone's, the no-branch deal (whose counterparty's home branch is under the zone), a retired branch; the
     exposure-norm preview agrees; an amount-increasing amendment on a zone deal records the level and the placement.
     Committee terms come only from a level that applies to the deal: CREDIT_COMMITTEE-tier deals outside the zone
     (other zone, no branch) keep the ladder's quorum, label and composition (round 2, a-routing-1); under a second
     pack (a small zone committee, the ladder's committee at quorum 4) a zone deal above the zone level's band takes
     the ladder's terms with no scopedDoaLevel (a-routing-2) and an other-zone deal keeps quorum 4; a planted
     pre-check pack whose zone committee is smaller than the ladder's at the same authority routes at the ladder's
     quorum (a-routing-4). The suite's deals carry a below-hurdle deviation, so the CREDIT_COMMITTEE tier is reached
     by escalation from the ladder's CREDIT_OFFICER tier (1.5e8 INR)
  5. outage: a private decision-service whose org read is dead: the zone route and preview are 502
     ORG_PLACEMENT_UNAVAILABLE, nothing stored, the shared deal's status unchanged
  6. restore: the original pack re-authored and compared canonically; the previews byte-identical to the control; the
     post-restore preview on the outage boot is 200 with no orgPlacement (no read); a fresh zone deal routes with the
     pre-pack control's basis; figures of record unchanged, a booked probe deal's exposure and ECL included
"""
import copy
import re
import datetime
import json
import os
import sqlite3
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import e2e_org_hierarchy as H  # noqa: E402  (fixtures only: its counters are not used)
import _servicing_fixture as SF  # noqa: E402  (the booked-deal fixture and its snapshot)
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


CC_AMT = 1.5e8      # the ladder's CREDIT_OFFICER tier, escalated by the deviation to CREDIT_COMMITTEE
ROUTE_KEYS = ("requiredAuthority", "quorumRequired", "committeeMode", "committeeLabel", "committeeComposition",
              "ruleApplied")


class _Suite:
    """The servicing fixture's `suite` argument: its must()."""
    @staticmethod
    def must(st, b, label, status=200):
        return must(st, b, label, status)


def route(ref, label):
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), label)


def pick(d):
    return {k: (d or {}).get(k) for k in ROUTE_KEYS}


def basis_scrub(d, cp, ref):
    t = H.scrub((d or {}).get("routingBasis"), [(ref, "REF"), (cp["reference"], "CP"), (cp["legalName"], "NAME")])
    return re.sub(r'"doaPackVersion": [0-9]+', '"doaPackVersion": "_"', t)


def ccy_src(t):
    """The restore re-authors the shipped pack in the validator's form, which states the jurisdiction's currency
    (doa_governed): the routed figure is the same, only matrixCurrencySource reads PACK for JURISDICTION_DEFAULT."""
    return t.replace('"matrixCurrencySource": "JURISDICTION_DEFAULT"', '"matrixCurrencySource": "PACK"')


def plant_active(pack_code, mutate):
    """Rewrite the ACTIVE IN-RBI DOA_MATRIX row in place: a pack as it could have been activated before a check."""
    con = sqlite3.connect(f"file:{os.path.join(LIVE[0], 'config.db')}?mode=rw", uri=True, timeout=30)
    try:
        row = con.execute("SELECT id, payload FROM rule_packs WHERE active = 1 AND type = 'DOA_MATRIX' AND "
                          "jurisdiction = 'IN-RBI' AND code = ?", (pack_code,)).fetchone()
        if row is None:
            return False
        p = json.loads(row[1])
        mutate(p)
        n = con.execute("UPDATE rule_packs SET payload = ? WHERE id = ?", (json.dumps(p), row[0])).rowcount
        con.commit()
        return n == 1
    finally:
        con.close()


LIVE = [None]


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
    LIVE[0] = live_dir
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
    # Round 2: CREDIT_COMMITTEE-tier deals. CZ / CO / CN are routed in the control (section 1); O2 / N2 under the org
    # pack, Z4 / O3 under the second pack, Z5 under the planted pack (section 4).
    cp_cz, cz = deal("CZ", branch=BA1, amount=CC_AMT)
    cp_co, co = deal("CO", branch=BB1, amount=CC_AMT)
    cp_cn, cn = deal("CN", home=BA1, amount=CC_AMT)
    _, o2 = deal("O2", branch=BB1, amount=CC_AMT)
    _, n2 = deal("N2", home=BA1, amount=CC_AMT)
    _, z4 = deal("Z4", branch=BA1, amount=CC_AMT)
    _, o3 = deal("O3", branch=BB1, amount=CC_AMT)
    _, z5 = deal("Z5", branch=BA1, amount=5.0e8)
    # A probe deal with a booked exposure and an ECL run (the servicing suites' fixture), never routed.
    probe = SF.build_deal(_Suite, f"ORP{SUF}", amount=1.0e8, draw=0, release=False)
    probe_before = (SF.snapshot(probe["ref"], probe["cif"]), app_status(probe["ref"]))
    figures_before = {ref: H.figures_of_record(ref) for ref in (z, o, nb, cz, co, cn, o2, n2, z4, o3, z5)}
    status_before = {ref: app_status(ref) for ref in (z, o, nb, r, z3)}

    # ---------------------------------------------------------------- 1
    print("\n== 1. Control: the shipped pack reads no placement ==")
    control = {}
    for name, ref in (("zone", z), ("other zone", o), ("no branch", nb), ("retired-later", r), ("outage", z3),
                      ("CC-tier other zone", o2), ("CC-tier no branch", n2)):
        st, p = preview(ref)
        control[ref] = must(st, p, f"control preview {name}")
        check(f"control: the {name} deal's preview carries no orgPlacement and no scopedDoaLevel",
              "orgPlacement" not in p and "scopedDoaLevel" not in p, list(p.keys()))
    check("control: a zone deal and an other-zone deal of the same shape resolve the same authority and rule",
          control[z].get("requiredAuthority") == control[o].get("requiredAuthority")
          and control[z].get("ruleApplied") == control[o].get("ruleApplied"),
          f"{control[z].get('requiredAuthority')} / {control[o].get('requiredAuthority')}")
    ctl = {"zone": (cp_cz, cz, route(cz, "control route CZ")), "other zone": (cp_co, co, route(co, "control route CO")),
           "no branch": (cp_cn, cn, route(cn, "control route CN"))}
    for name, (_, _, d) in ctl.items():
        rb0 = d.get("routingBasis") or {}
        check(f"control route: the CC-tier {name} deal's routingBasis has no orgPlacement and no scopedDoaLevel",
              "orgPlacement" not in rb0 and "scopedDoaLevel" not in rb0, sorted(rb0))
    ctl_route = ctl["zone"][2]
    check("control route: the CC-tier deals route to CREDIT_COMMITTEE (escalated from the ladder's CREDIT_OFFICER)",
          all(d.get("requiredAuthority") == "CREDIT_COMMITTEE" for _, _, d in ctl.values()),
          [d.get("requiredAuthority") for _, _, d in ctl.values()])
    check("control route: the three CC-tier routes have the same authority, quorum, committee, label, composition, rule",
          pick(ctl["zone"][2]) == pick(ctl["other zone"][2]) == pick(ctl["no branch"][2]),
          [pick(d) for _, _, d in ctl.values()])
    for name in ("other zone", "no branch"):
        cpx, refx, dx = ctl[name]
        check(f"control route: the zone deal's and the {name} deal's routingBasis are equal (deal references aside)",
              basis_scrub(ctl_route, cp_cz, cz) == basis_scrub(dx, cpx, refx),
              H.hint(basis_scrub(ctl_route, cp_cz, cz), basis_scrub(dx, cpx, refx)))
    ladder_cc = [lv for lv in governed(original)["levels"] if lv.get("authority") == "CREDIT_COMMITTEE"
                 and not any(k in lv for k in ("orgUnits", "orgLevels"))][0]
    check("control route: the CC terms are the ladder's committee level (label, composition)",
          ctl_route.get("committeeLabel") == ladder_cc.get("committee_label")
          and ctl_route.get("committeeComposition") == ladder_cc.get("composition"), pick(ctl_route))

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
    # Round 2 (a-routing-4): at the SAME committee-class authority a scoped committee may not be smaller than the
    # ladder's. The ladder's CREDIT_COMMITTEE at quorum 3, the zone's (in band where the ladder is CREDIT_COMMITTEE) at 2.
    small = copy.deepcopy(base)
    for lv in small["levels"]:
        if lv.get("authority") == "CREDIT_COMMITTEE":
            lv["quorum"] = 3
    small["levels"] = [org_level([ZA], quorum=2)] + small["levels"]
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", small, actor=MAKER)
    check("dry run refuses a scoped committee smaller than the ladder's at the same authority",
          st == 200 and any("is below the unscoped ladder's 3 for the same authority" in str(p) for p in problems_of(b)),
          (st, problems_of(b)))
    st, b = call("POST", "/config/api/rulepacks", {"jurisdiction": kjur, "type": "DOA_MATRIX", "code": kcode,
                                                   "payload": small}, actor="pack.author.alice")
    refused("the draft is 400 for a scoped committee smaller than the ladder's", st, b, 400,
            "is below the unscoped ladder's 3 for the same authority")
    same = copy.deepcopy(small)
    same["levels"][0]["quorum"] = 3
    st, b = call("POST", "/config/api/rulepacks/doa-matrix/validate", same, actor=MAKER)
    check("... at the ladder's quorum it adds no problem", st == 200 and not [
        p for p in problems_of(b) if p not in baseline and "for the same authority" in str(p)], (st, problems_of(b)))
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

    # Round 2 (a-routing-1, a-routing-3): CREDIT_COMMITTEE-tier deals outside the zone keep the ladder's committee.
    for name, ref in (("other-zone", o2), ("no-branch", n2)):
        st, p = preview(ref)
        p = must(st, p, f"preview CC-tier {name}")
        check(f"CC tier: the {name} deal's preview equals its control apart from orgPlacement and the pack version",
              canon(strip(p, "orgPlacement", "doaPackVersion")) == canon(strip(control[ref], "doaPackVersion")),
              H.hint(canon(strip(p, "orgPlacement", "doaPackVersion")), canon(strip(control[ref], "doaPackVersion"))))
        d = route(ref, f"route CC-tier {name}")
        check(f"CC tier: the {name} deal routes with the control route's authority, quorum, committee, label, "
              "composition and rule (never the zone committee's)", pick(d) == pick(ctl_route), (pick(d), pick(ctl_route)))
        check(f"... and records no scopedDoaLevel", "scopedDoaLevel" not in (d.get("routingBasis") or {}),
              (d.get("routingBasis") or {}).get("scopedDoaLevel"))

    # Round 2 (a-routing-2, a-routing-1): a small zone committee (quorum 2, up to 5e7 at BBB) and the ladder's committee
    # at quorum 4. A zone deal above the zone band takes the ladder's terms; an other-zone deal keeps quorum 4.
    second = copy.deepcopy(base)
    for lv in second["levels"]:
        if lv.get("authority") == "CREDIT_COMMITTEE":
            lv["quorum"] = 4
    second["levels"] = [org_level([ZA], quorum=2, max_amount=5.0e7, min_grade="BBB")] + second["levels"]
    must(*author(second, pack_code), "author and sign the second org pack")
    d = route(z4, "route Z4 under the second pack")
    check("second pack: a zone deal above the zone level's band routes CREDIT_COMMITTEE with the ladder's label and "
          "composition and quorum 4, and no scopedDoaLevel",
          d.get("requiredAuthority") == "CREDIT_COMMITTEE" and d.get("quorumRequired") == 4
          and d.get("committeeLabel") == ctl_route.get("committeeLabel")
          and d.get("committeeComposition") == ctl_route.get("committeeComposition")
          and "scopedDoaLevel" not in (d.get("routingBasis") or {})
          and ((d.get("routingBasis") or {}).get("orgPlacement") or {}).get("status") == "PLACED", pick(d))
    d = route(o3, "route O3 under the second pack")
    check("second pack: an other-zone deal routes at the ladder committee's quorum 4, not the zone's 2",
          d.get("requiredAuthority") == "CREDIT_COMMITTEE" and d.get("quorumRequired") == 4
          and d.get("committeeLabel") == ctl_route.get("committeeLabel"), pick(d))

    # Round 2 (a-routing-4): a pack activated before the same-authority check (planted on the active row): no deviation
    # escalation, the zone committee at quorum 2 up to 6e8, the ladder's committee at quorum 4.
    def smaller_zone(p):
        p["deviation_escalates_one_level"] = False
        p["levels"][0].update({"quorum": 2, "max_amount": 6.0e8, "min_grade": "B"})
    if check("a pre-check pack (zone committee smaller than the ladder's at the same authority) is planted on the "
             "active row", plant_active(pack_code, smaller_zone)):
        d = route(z5, "route Z5 under the planted pack")
        sc = (d.get("routingBasis") or {}).get("scopedDoaLevel") or {}
        check("planted pack: the zone deal routes on the zone level at the LADDER's quorum 4, never the zone's 2",
              d.get("requiredAuthority") == "CREDIT_COMMITTEE" and d.get("quorumRequired") == 4
              and d.get("committeeLabel") == f"Zone {ZA} credit committee", pick(d))
        check("... the basis records the raise (quorumRaisedFrom 2, quorumRaisedTo 4), not lifted",
              sc.get("quorumRaisedFrom") == 2 and sc.get("quorumRaisedTo") == 4 and sc.get("lifted") is False, sc)
        check("... and the rule text says so", "raised to 4" in str(d.get("ruleApplied")), d.get("ruleApplied"))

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
    cp_zr, zr = deal("ZR", branch=BA1, amount=CC_AMT)
    d = route(zr, "route a fresh zone deal after the restore")
    check("after the restore, a fresh zone deal routes with no orgPlacement and the pre-pack control route's basis "
          "(deal references and the pack version aside)",
          "orgPlacement" not in (d.get("routingBasis") or {})
          and ccy_src(basis_scrub(d, cp_zr, zr)) == ccy_src(basis_scrub(ctl_route, cp_cz, cz))
          and pick(d) == pick(ctl_route),
          H.hint(ccy_src(basis_scrub(d, cp_zr, zr)), ccy_src(basis_scrub(ctl_route, cp_cz, cz))))
    for ref in figures_before:
        check(f"figures of record of {ref} (rating, pricing, capital) are byte-identical before and after",
              H.figures_of_record(ref) == figures_before[ref])
    check("the booked probe deal's rating, pricing, capital, facilities, exposure, ECL, limits and status are "
          "byte-identical before and after",
          (SF.snapshot(probe["ref"], probe["cif"]), app_status(probe["ref"])) == probe_before)
    check("the status of the outage deal and the retired-branch deal is unchanged",
          app_status(z3) == status_before[z3] and app_status(r) == status_before[r])


def _pending(mtype, key):
    st, q = call("GET", "/config/api/masters/queue/pending", actor=None)
    return [x for x in (q or []) if x.get("masterType") == mtype and x.get("recordKey") == key] if st == 200 else []


if __name__ == "__main__":
    main()
