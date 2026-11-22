"""
P0-1d — the limit-tree build guard, SANCTIONED nodes and the named-human release (limit-service).

    POST /limits/api/limits/build/{ref}                          (guarded)
    POST /limits/api/limits/by-application/{ref}/release         SANCTIONED -> ACTIVE (named human)
    GET  /limits/api/limits/by-application/{ref}/release-status  read model

Asserted:

  A. FLAG OFF (every seeded pack — the key `release_required_for_utilisation` is absent):
     an APPROVED deal builds exactly as before — every node ACTIVE, the release columns NULL,
     utilisation books at once — and the release op has nothing to release (409 NOT_SANCTIONED).
     A deal with NO decision at all still builds (the legacy path the other suites use), labelled
     NONE_ROUTED on the trail.
  A2. CAD limit release (decision-service) of a flag-off tree is an idempotent no-op RECORDED on the
     CAD trail (LIMIT_RELEASE_TRIGGER outcome NOT_REQUIRED, 0 released): no node moves, the release
     columns stay NULL, limit-service's release is not called, and release-status reads releasedAt NULL
     with a per-node row for every node.
  B. THE GUARD (unconditional): a deal whose decision of record is routed but undecided
     (PENDING_APPROVAL) or DECLINED is refused 409 NO_APPROVED_DECISION and no tree is created.
  C. FLAG ON (a transient EXPOSURE_LIMITS revision for IN-RBI carrying
     release_required_for_utilisation=true, dual-signed, and restored in `finally`):
       - a deal with no decision is refused (the flag implies the decision requirement);
       - an APPROVED deal builds with EVERY node SANCTIONED and release_required = true;
       - utilisation of a SANCTIONED line is 409 SANCTIONED_NOT_RELEASED, and no ledger row;
       - an unfreeze is not a release: per-node unfreeze is 409, an application unfreeze moves 0;
       - the release refuses no actor (400) and a system principal (403 forbiddenAutonomy);
       - P0-3c: an identity whose ACTOR_ROLE record DECLARES principalKind SERVICE (or AI_AGENT) holding
         CAD_OPS is refused 403 naming the declared kind (the old gate read only the name and the role);
       - a named human releases every node to ACTIVE (releasedBy recorded, audit.human);
       - the replay is idempotent (0 moved), then utilisation books normally.
       - EOD revalues a SANCTIONED foreign-currency node (old code skipped every non-ACTIVE node).
  C2. THE CAD DEFECT (flag on): CadService.limitRelease called limit-service's /unfreeze, which never
     moves a SANCTIONED node, so a CAD limit release left the deal undrawable while the case read
     LIMIT_RELEASED. Now:
       - the tree view / line view (NodeView) carry releaseRequired / releasedBy / releasedAt;
       - a refusal by limit-service SURFACES through CAD (a CAD_OPS + AI_AGENT probe: 403 naming
         AI_AGENT and limit-service), the case stays COMPLETED, no node moves, no trigger recorded;
       - the CAD checker's release moves every node SANCTIONED -> ACTIVE with releasedBy = the CAD actor,
         release-status reads released with releasedAt + per-node rows, limit-service's trail has the
         HUMAN LIMIT_SANCTION_RELEASED, the CAD trail outcome RELEASED, and utilisation then books.
  D. The authoritative grade / PD / pricing of record are byte-identical across the whole run.
  E. FAIL-CLOSED: a private limit-service (OS-assigned port, empty data dir) whose decision-service
     is unreachable refuses even an APPROVED deal's build with 502 and persists no node.

Runs against the gateway (:8080) like the other suites (bash scripts/run-all.sh).
"""
import copy
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

GW = "http://localhost:8080"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASS, FAIL = 0, 0


def free_port():
    """An OS-assigned free port (never one of the stack's or the built-in modules' fixed ports)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def call(method, path, body=None, actor="rm.user", timeout=60, base=GW):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except Exception:
            return e.code, {"raw": txt}


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def must(st, b, label, status=200):
    if st != status:
        print(f"  ERROR {label}: HTTP {st} {b}")
        sys.exit(1)
    return b


_AUTH_RANK = {"RM_HEAD": 1, "CREDIT_OFFICER": 2, "CREDIT_COMMITTEE": 3, "CRO": 3, "BOARD_COMMITTEE": 4}
_SEEDED_MEMBERS = ["cro", "credit.committee", "credit.officer.bot", "demo.user"]


def committee_members(authority, router, quorum):
    need = _AUTH_RANK.get(str(authority), 99)
    st, recs = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    held = {}
    if st == 200 and isinstance(recs, list):
        held = {r.get("recordKey"): ((r.get("payload") or {}).get("roles") or [])
                for r in recs if r.get("status", "ACTIVE") == "ACTIVE"}
    order = ["cro"] + (["credit.committee"] if authority == "CREDIT_COMMITTEE" else []) + _SEEDED_MEMBERS
    out = []
    for a in order:
        if a in out or a.lower() == str(router or "").lower():
            continue
        if held and not any(_AUTH_RANK.get(r, -1) >= need for r in held.get(a, [])):
            continue
        out.append(a)
    return out[:max(2, int(quorum or 2))]


def decide_routed(ref, body, single_actor):
    st, d = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    if st != 200 or not isinstance(d, dict) or not d.get("committeeMode"):
        return call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=single_actor)
    out = d
    for m in committee_members(d.get("requiredAuthority"), d.get("routedBy"), d.get("quorumRequired")):
        st, out = call("POST", f"/decision/api/decisions/{ref}/decide", body, actor=m)
        if st != 200 or (isinstance(out, dict) and out.get("status") == "DECIDED"):
            break
    return st, out


def line(v):
    return {"value": v, "sourceDocument": "sanctioned.pdf", "sourcePage": "P1", "coordinates": "x",
            "confidence": 0.95}


def per(label, rev, cogs, opex, intexp, ta, ca, cash, cl, std, ltd, nw, cfo):
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(rev * 0.04), "INTEREST_EXPENSE": line(intexp), "TAX": line(rev * 0.025),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std), "LONG_TERM_DEBT": line(ltd),
        "CURRENT_PORTION_LTD": line(std * 0.4), "NET_WORTH": line(nw), "CFO": line(cfo)}}


SUFFIX = str(int(time.time()) % 1_000_000)
# The seeded CAD checker (ACTOR_ROLE CAD_OPS): the release needs one of CAD_OPS / CAD_HEAD /
# CREDIT_ADMIN, the set CAD limit release already requires.
RELEASER = "cad.maker"


def new_deal(tag, amount=120_000_000, second_ccy="INR", second_amount=20_000_000):
    """A rated, priced deal with one extra facility (a two-leg tree). Returns (ref, cif)."""
    st, cp = call("POST", "/counterparty/api/counterparties", {
        "legalName": f"Sanctioned {tag} Ltd {SUFFIX}", "legalForm": "PUBLIC_LTD",
        "registrationNo": f"SNCT{tag}{SUFFIX}", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
        "sector": "MANUFACTURING", "country": "IN", "listedEntity": True, "regulatedFi": False,
        "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
        "complexOwnership": False}, actor="rm.user")
    cp = must(st, cp, f"counterparty {tag}")
    st, app = call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "WORKING_CAPITAL",
        "requestedAmount": amount, "currency": "INR", "tenorMonths": 36, "purpose": "WC",
        "collateralType": "PROPERTY", "collateralValue": amount, "secured": True}, actor="rm.user")
    ref = must(st, app, f"application {tag}")["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/facilities",
               {"facilityType": "TERM_LOAN", "amount": second_amount, "currency": second_ccy,
                "tenorMonths": 48, "purpose": "capex"}, actor="rm.user"), f"second facility {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
        per("FY2024", 4.0e9, 2.4e9, 0.65e9, 0.10e9, 5.0e9, 2.2e9, 0.6e9, 1.2e9, 0.40e9, 0.9e9, 2.5e9, 0.75e9),
        per("FY2023", 3.6e9, 2.2e9, 0.62e9, 0.11e9, 4.6e9, 2.0e9, 0.5e9, 1.2e9, 0.42e9, 0.95e9, 2.2e9, 0.68e9),
    ]}, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"),
         f"spread confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {tag}")
    return ref, cp["reference"]


def route(ref):
    return must(*call("POST", f"/decision/api/decisions/{ref}/route", actor="credit.ops"), f"route {ref}")


def decide(ref, outcome):
    d = route(ref)
    st, out = decide_routed(ref, {"outcome": outcome, "role": d["requiredAuthority"],
                                  "rationale": f"P0-1d fixture: {outcome}"}, "cro")
    return st, out


def nodes_of(ref):
    st, ns = call("GET", f"/limits/api/limits/by-application?applicationRef={ref}")
    return ns if st == 200 and isinstance(ns, list) else []


def figures_of_record(ref):
    """The authoritative figures a limit build or release must never move."""
    st, s = call("GET", f"/risk/api/risk/{ref}")
    s = s if st == 200 and isinstance(s, dict) else {}
    # The rating and pricing records of record, whole — any moved field shows up here.
    return json.dumps({"rating": s.get("rating"), "pricing": s.get("pricing")}, sort_keys=True)


def utilise(cif, line_id, amount, txn):
    return call("POST", "/limits/api/limits/utilise",
                {"cif": cif, "productProcessor": "FINACLE",
                 "actions": [{"lineId": line_id, "action": "UTILISE", "amount": amount, "currency": "INR",
                              "transactionRef": txn}]}, actor="product.processor")


# ---- the CAD path (decision-service): CAD limit release must call limit-service's REAL release ----
RELEASE_BODY = {"processingFeeAmortised": True, "lienMarked": True, "cashMarginCaptured": True,
                "comment": "P0-1d CAD release"}


def cad_case_completed(ref, tag):
    """Opens a CAD case for `ref`, complies every item (cad.officer, the maker) and completes it (RELEASER,
    the checker — who complied nothing, so maker-checker lets it release). Returns the case id."""
    st, cad = call("POST", "/decision/api/cad/cases",
                   {"applicationRef": ref, "counterpartyName": f"Sanctioned {tag} Ltd {SUFFIX}", "cpType": "NEW"},
                   actor="cad.officer")
    cad = must(st, cad, f"CAD case {tag}")
    for it in cad["items"]:
        must(*call("POST", f"/decision/api/cad/items/{it['id']}",
                   {"status": "COMPLIED", "docRef": f"DMS-SNCT-{tag}"}, actor="cad.officer"), f"comply {tag}")
    case_id = cad["cadCase"]["id"]
    st, comp = call("POST", f"/decision/api/cad/cases/{case_id}/complete", actor=RELEASER)
    comp = must(st, comp, f"CAD complete {tag}")
    check(f"CAD-{tag}: the CAD case is COMPLETED (non-vacuity: {len(cad['items'])} item(s) complied)",
          comp["cadCase"]["status"] == "COMPLETED" and len(cad["items"]) >= 1, str(comp.get("cadCase")))
    return case_id


def cad_case_status(case_id):
    st, v = call("GET", f"/decision/api/cad/cases/{case_id}")
    return ((v or {}).get("cadCase") or {}).get("status") if st == 200 else f"HTTP {st}"


def cad_triggers(ref):
    """decision-service's LIMIT_RELEASE_TRIGGER events for the deal (the CAD side of the release)."""
    st, ev = call("GET", f"/decision/api/audit/subject?type=Application&id={ref}")
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == "LIMIT_RELEASE_TRIGGER"]


def limit_events(ref, event_type):
    st, ev = call("GET", f"/limits/api/audit/subject?type=Application&id={ref}")
    return [e for e in (ev if isinstance(ev, list) else []) if e.get("eventType") == event_type]


# ============================================================ A. flag off — byte-identical build
print("== A. Flag OFF (no pack carries release_required_for_utilisation): build exactly as before ==")
A_REF, A_CIF = new_deal("A")
st, a_dec = decide(A_REF, "APPROVE")
check("A: deal APPROVED by the routed authority", st == 200 and (a_dec or {}).get("status") == "DECIDED",
      f"{st} {a_dec}")
# Snapshot AFTER the decision: the claim under test is that the limit build / release / utilise
# path never moves the figures of record, not anything about the decision itself.
a_fig_before = figures_of_record(A_REF)
check("A: the rating and pricing of record exist (so 'byte-identical' below compares real records)",
      json.loads(a_fig_before).get("rating") and json.loads(a_fig_before).get("pricing"), a_fig_before[:200])
st, a_tree = call("POST", f"/limits/api/limits/build/{A_REF}", actor="credit.ops")
check("A: build of an APPROVED deal succeeds", st == 200 and len((a_tree or {}).get("nodes") or []) >= 3,
      f"{st} {a_tree}")
a_nodes = nodes_of(A_REF)
check("A: every node is ACTIVE (flag off: never SANCTIONED)",
      len(a_nodes) >= 3 and all(n.get("status") == "ACTIVE" for n in a_nodes),
      str([n.get("status") for n in a_nodes]))
check("A: the release columns stay NULL on a flag-off tree (releaseRequired / releasedBy / releasedAt)",
      all(n.get("releaseRequired") is None and n.get("releasedBy") is None and n.get("releasedAt") is None
          for n in a_nodes), json.dumps([{k: n.get(k) for k in ("releaseRequired", "releasedBy")} for n in a_nodes]))
a_root = next((n for n in a_nodes if n.get("level") == 0), {})
a_legs = [n for n in a_nodes if n.get("level") == 1]
check("A: the tree shape is unchanged — root cap = Σ facility legs (base), two facility legs",
      len(a_legs) == 2 and abs(float(a_root.get("baseAmount") or 0)
                               - sum(float(n.get("baseAmount") or 0) for n in a_legs)) < 0.01,
      f"root={a_root.get('baseAmount')} legs={[n.get('baseAmount') for n in a_legs]}")
st, a_rs = call("GET", f"/limits/api/limits/by-application/{A_REF}/release-status")
check("A: release-status reads 0 nodes requiring release", st == 200 and (a_rs or {}).get("releaseRequiredNodes") == 0
      and (a_rs or {}).get("awaitingRelease") == 0, f"{st} {a_rs}")
st, a_rel = call("POST", f"/limits/api/limits/by-application/{A_REF}/release", {"reason": "nothing to do"},
                 actor=RELEASER)
check("A: release of a flag-off tree is 409 NOT_SANCTIONED (there is nothing to release)",
      st == 409 and "NOT_SANCTIONED" in json.dumps(a_rel), f"{st} {a_rel}")
a_line = a_legs[0]["reference"] if a_legs else "?"
st, a_ur = utilise(A_CIF, a_line, 1_000_000, f"SNCT-A-{SUFFIX}")
check("A: utilisation books at once on a flag-off line (no release step)",
      st == 200 and (a_ur or {}).get("success") is True, f"{st} {a_ur}")

N_REF, _ = new_deal("N")
st, n_tree = call("POST", f"/limits/api/limits/build/{N_REF}", actor="credit.ops")
check("A: a deal with NO decision at all still builds with the flag off (the legacy path)",
      st == 200 and all(n.get("status") == "ACTIVE" for n in nodes_of(N_REF)), f"{st} {n_tree}")
n_root = next((n for n in nodes_of(N_REF) if n.get("level") == 0), {})
st, n_audit = call("GET", f"/limits/api/audit/subject?type=Limit&id={n_root.get('reference', '')}")
n_events = n_audit if isinstance(n_audit, list) else []
check("A: ...and the trail says so (LIMIT_TREE_BUILT decisionBasis = NONE_ROUTED)",
      any(e.get("eventType") == "LIMIT_TREE_BUILT" and "NONE_ROUTED" in json.dumps(e) for e in n_events),
      f"{st} {json.dumps(n_events)[:300]}")
a_root_ref = a_root.get("reference", "")
st, a_audit = call("GET", f"/limits/api/audit/subject?type=Limit&id={a_root_ref}")
check("A: the APPROVED build's trail cites the decision of record (decisionBasis = credit decision # DECIDED)",
      isinstance(a_audit, list) and any(e.get("eventType") == "LIMIT_TREE_BUILT"
                                        and "DECIDED APPROVE" in json.dumps(e.get("detail")) for e in a_audit),
      f"{st} {json.dumps(a_audit)[:300]}")

print("\n== A2. CAD limit release of a flag-OFF tree: an idempotent no-op, recorded on the trail ==")
a_case = cad_case_completed(A_REF, "A")
a_before_rel = {n.get("reference"): (n.get("status"), n.get("releasedBy"), n.get("releasedAt")) for n in nodes_of(A_REF)}
st, a_cad = call("POST", f"/decision/api/cad/cases/{a_case}/limit-release", RELEASE_BODY, actor=RELEASER)
check("A2: CAD limit release of the flag-off deal succeeds (LIMIT_RELEASED)",
      st == 200 and ((a_cad or {}).get("cadCase") or {}).get("status") == "LIMIT_RELEASED", f"{st} {a_cad}")
a_trig = cad_triggers(A_REF)
check("A2: the CAD trail records it as a no-op — LIMIT_RELEASE_TRIGGER outcome NOT_REQUIRED, 0 released, "
      "every node counted (the old unfreeze call recorded no outcome at all)",
      any((e.get("detail") or {}).get("outcome") == "NOT_REQUIRED"
          and (e.get("detail") or {}).get("releasedCount") == 0
          and (e.get("detail") or {}).get("totalNodes") == len(a_before_rel) for e in a_trig),
      json.dumps([e.get("detail") for e in a_trig]))
a_after_rel = {n.get("reference"): (n.get("status"), n.get("releasedBy"), n.get("releasedAt")) for n in nodes_of(A_REF)}
check("A2: ...and no node moved: still ACTIVE, release columns still NULL (the flag is not flipped)",
      a_after_rel == a_before_rel and all(v == ("ACTIVE", None, None) for v in a_after_rel.values()),
      f"{a_before_rel} -> {a_after_rel}")
check("A2: limit-service's release was NOT called for a tree that needed none (no LIMIT_SANCTION_RELEASED)",
      limit_events(A_REF, "LIMIT_SANCTION_RELEASED") == [],
      json.dumps(limit_events(A_REF, "LIMIT_SANCTION_RELEASED"))[:300])
st, a_rs2 = call("GET", f"/limits/api/limits/by-application/{A_REF}/release-status")
check("A2: release-status on a flag-off tree: releasedAt NULL, and a per-node row for every node with NULL "
      "release columns", st == 200 and (a_rs2 or {}).get("releasedAt") is None
      and len((a_rs2 or {}).get("nodes") or []) == len(a_after_rel)
      and all(r.get("releaseRequired") is None and r.get("releasedBy") is None and r.get("releasedAt") is None
              for r in (a_rs2 or {}).get("nodes") or []), f"{st} {a_rs2}")

# ============================================================ B. the guard — unconditional
print("\n== B. The approving-decision guard: routed-but-undecided and DECLINED deals are refused ==")
P_REF, _ = new_deal("P")
p_dec = route(P_REF)
check("B: the probe deal is routed and still PENDING_APPROVAL", p_dec.get("status") == "PENDING_APPROVAL",
      str(p_dec.get("status")))
st, p_tree = call("POST", f"/limits/api/limits/build/{P_REF}", actor="credit.ops")
check("B: build of an UNDECIDED (pending) deal is 409 NO_APPROVED_DECISION",
      st == 409 and "NO_APPROVED_DECISION" in json.dumps(p_tree), f"{st} {p_tree}")
check("B: ...and no limit node was created for it", nodes_of(P_REF) == [], str(nodes_of(P_REF)))

D_REF, _ = new_deal("D")
st, d_dec = decide(D_REF, "DECLINE")
check("B: the second probe deal is DECIDED DECLINE",
      st == 200 and (d_dec or {}).get("status") == "DECIDED" and (d_dec or {}).get("outcome") == "DECLINE",
      f"{st} {d_dec}")
st, d_tree = call("POST", f"/limits/api/limits/build/{D_REF}", actor="credit.ops")
check("B: build of a DECLINED deal is 409 NO_APPROVED_DECISION",
      st == 409 and "NO_APPROVED_DECISION" in json.dumps(d_tree), f"{st} {d_tree}")
check("B: ...and no limit node was created for it", nodes_of(D_REF) == [], str(nodes_of(D_REF)))

# ============================================================ C. flag on — SANCTIONED + release
print("\n== C. Flag ON (transient EXPOSURE_LIMITS revision): SANCTIONED nodes, utilisation 409 until release ==")
st, cur = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS")
cur = must(st, cur, "current EXPOSURE_LIMITS pack")
ORIGINAL = copy.deepcopy(cur["payload"])
PACK_CODE = cur["code"]


def author_exposure_pack(payload, label):
    st, draft = call("POST", "/config/api/rulepacks",
                     {"jurisdiction": "IN-RBI", "type": "EXPOSURE_LIMITS", "code": PACK_CODE, "payload": payload},
                     actor="pack.author.alice")
    if st != 200:
        return st, draft
    did = draft["id"]
    call("POST", f"/config/api/rulepacks/{did}/signoff?control=policy", actor="policy.betty")
    return call("POST", f"/config/api/rulepacks/{did}/signoff?control=model-risk", actor="modelrisk.carol")


try:
    flagged = copy.deepcopy(ORIGINAL)
    flagged["release_required_for_utilisation"] = True
    st, signed = author_exposure_pack(flagged, "flag on")
    must(st, signed, "author + dual-sign EXPOSURE_LIMITS with release_required_for_utilisation=true")
    st, now_pack = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS")
    check("C: the active IN-RBI EXPOSURE_LIMITS pack now carries release_required_for_utilisation=true",
          st == 200 and (now_pack or {}).get("payload", {}).get("release_required_for_utilisation") is True,
          f"{st} {(now_pack or {}).get('version')}")
    check("C: ...and every exposure-norm figure in it is byte-identical to the original",
          all((now_pack or {}).get("payload", {}).get(k) == v for k, v in ORIGINAL.items()))

    N2_REF, _ = new_deal("N2")
    st, n2 = call("POST", f"/limits/api/limits/build/{N2_REF}", actor="credit.ops")
    check("C: with the flag on, a deal with NO decision is refused (409 NO_APPROVED_DECISION)",
          st == 409 and "NO_APPROVED_DECISION" in json.dumps(n2), f"{st} {n2}")

    # A USD leg, so the EOD revaluation of a SANCTIONED node is observable.
    B_REF, B_CIF = new_deal("B", second_ccy="USD", second_amount=200_000)
    st, b_dec = decide(B_REF, "APPROVE")
    check("C: deal B APPROVED", st == 200 and (b_dec or {}).get("status") == "DECIDED", f"{st} {b_dec}")
    b_fig_before = figures_of_record(B_REF)
    st, b_tree = call("POST", f"/limits/api/limits/build/{B_REF}", actor="credit.ops")
    check("C: build of the APPROVED deal succeeds", st == 200, f"{st} {b_tree}")
    b_nodes = nodes_of(B_REF)
    check("C: EVERY node is SANCTIONED with releaseRequired = true (none ACTIVE before the release)",
          len(b_nodes) >= 3 and all(n.get("status") == "SANCTIONED" and n.get("releaseRequired") is True
                                    for n in b_nodes),
          str([(n.get("status"), n.get("releaseRequired")) for n in b_nodes]))
    st, b_rs = call("GET", f"/limits/api/limits/by-application/{B_REF}/release-status")
    check("C: release-status: every node awaits its release",
          st == 200 and (b_rs or {}).get("awaitingRelease") == len(b_nodes) and (b_rs or {}).get("released") is False,
          f"{st} {b_rs}")

    b_legs = [n for n in b_nodes if n.get("level") == 1]
    b_line = b_legs[0]["reference"] if b_legs else "?"
    st, ledger_before = call("GET", f"/limits/api/limits/{B_CIF}/ledger")
    st, b_ur = utilise(B_CIF, b_line, 1_000_000, f"SNCT-B1-{SUFFIX}")
    check("C: utilisation of a SANCTIONED line is 409 SANCTIONED_NOT_RELEASED",
          st == 409 and "SANCTIONED_NOT_RELEASED" in json.dumps(b_ur), f"{st} {b_ur}")
    st, ledger_after = call("GET", f"/limits/api/limits/{B_CIF}/ledger")
    check("C: ...and no ledger row was booked against it",
          len(ledger_after or []) == len(ledger_before or []), f"{len(ledger_before or [])} -> {len(ledger_after or [])}")

    b_leg_id = b_legs[0]["id"] if b_legs else 0
    st, uf = call("POST", f"/limits/api/limits/{b_leg_id}/unfreeze", actor="credit.ops")
    check("C: a per-node unfreeze of a SANCTIONED node is 409 (an unfreeze is not a release)",
          st == 409 and "SANCTIONED_NOT_RELEASED" in json.dumps(uf), f"{st} {uf}")
    st, auf = call("POST", f"/limits/api/limits/by-application/{B_REF}/unfreeze", {"reason": "probe"},
                   actor="credit.ops")
    check("C: an application unfreeze moves 0 SANCTIONED nodes",
          st == 200 and (auf or {}).get("affectedCount") == 0
          and all(n.get("status") == "SANCTIONED" for n in nodes_of(B_REF)), f"{st} {auf}")

    # EOD revalues SANCTIONED nodes too: a sanctioned-but-unreleased USD line must not go stale.
    usd_node = next((n for n in b_nodes if n.get("currency") == "USD"), None)
    check("C: deal B carries a SANCTIONED USD line", usd_node is not None and usd_node.get("status") == "SANCTIONED",
          str([(n.get("currency"), n.get("status")) for n in b_nodes]))
    st, fx0 = call("GET", "/limits/api/limits/eod/fx")
    usd0 = float(((fx0 or {}).get("rates") or {}).get("USD") or 0)
    bumped = round(usd0 * 1.001, 6)
    fx_moved = False
    try:
        st, fxr = call("POST", "/limits/api/limits/eod/fx/refresh", {"currency": "USD", "rate": bumped},
                       actor="treasury.ops")
        fx_moved = st == 200
        check("C: an in-band USD refresh (+0.1%) by treasury.ops is accepted", fx_moved, f"{st} {fxr}")
        st, run = call("POST", "/limits/api/limits/eod/run", actor="eod.batch")
        st2, detail = call("GET", f"/limits/api/limits/eod/runs/{(run or {}).get('id')}")
        revals = (detail or {}).get("revaluations") or []
        check("C: the EOD run revalued the SANCTIONED USD node (it is no longer skipped as non-ACTIVE)",
              st == 200 and usd_node is not None and any(e.get("nodeId") == usd_node.get("id") for e in revals),
              f"{st} {st2} revals={len(revals)}")
        after_usd = next((n for n in nodes_of(B_REF) if usd_node and n.get("id") == usd_node.get("id")), {})
        check("C: ...its base amount moved to the new rate and it is still SANCTIONED",
              after_usd.get("status") == "SANCTIONED"
              and abs(float(after_usd.get("baseAmount") or 0) - 200_000 * bumped) < 1.0,
              f"{after_usd.get('status')} {after_usd.get('baseAmount')} vs {200_000 * bumped}")
    finally:
        if fx_moved:
            st, _ = call("POST", "/limits/api/limits/eod/fx/refresh", {"currency": "USD", "rate": usd0},
                         actor="treasury.ops")
            if st != 200:
                print(f"  WARN  could not restore USD to {usd0} ({st})")
            call("POST", "/limits/api/limits/eod/run", actor="eod.batch")   # bring the book back to it

    st, r400 = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "anon"}, actor=None)
    check("C: the release without an X-Actor is 400", st == 400, f"{st} {r400}")
    st, r403 = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "sys"},
                    actor="system")
    check("C: the release by a system principal is 403 (a named human releases limits)", st == 403, f"{st} {r403}")
    st, r403b = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "wrong role"},
                     actor="credit.ops")
    check("C: the release by a named human WITHOUT a CAD checker role (credit.ops, CREDIT_OPS) is 403",
          st == 403 and "CAD_OPS" in json.dumps(r403b), f"{st} {r403b}")
    # The release authority is a catalogue ProtectedAction now (helix-common LIMIT_RELEASE), resolved through
    # ActorDirectory.allowedRolesFor like every other key, rather than a set private to limit-service. Same
    # permitted roles as before; the refusal names the action key, which the private set never had.
    check("C: ...the refusal names the catalogue action limit-release and its three roles (it was a private set"
          " with no action key)",
          st == 403 and "limit-release" in json.dumps(r403b)
          and all(r in json.dumps(r403b) for r in ("CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN")), f"{st} {r403b}")
    st, cat = call("GET", "/limits/api/governance/rbac/actions")
    lr = (cat or {}).get("LIMIT_RELEASE") or {} if st == 200 else {}
    check("C: limit-service's effective RBAC catalogue lists LIMIT_RELEASE = limit-release over exactly"
          " CAD_OPS / CAD_HEAD / CREDIT_ADMIN (the roles the release always required)",
          lr.get("action") == "limit-release" and set(lr.get("roles") or []) == {"CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"}
          and lr.get("source") in ("ACTION_ROLE_MASTER", "ENUM_FALLBACK"), f"{st} {lr}")
    st, ar = call("GET", "/config/api/masters/ACTION_ROLE")
    ar_lr = [r for r in (ar or []) if st == 200 and r.get("recordKey") == "limit-release"]
    check("C: config-service seeds the ACTION_ROLE/limit-release record mirroring the enum (absent-only, like"
          " every ProtectedAction), so the catalogue reads ACTION_ROLE_MASTER and stays byte-identical",
          len(ar_lr) >= 1 and all(set((r.get("payload") or {}).get("roles") or []) == {"CAD_OPS", "CAD_HEAD", "CREDIT_ADMIN"}
                                  for r in ar_lr)
          and lr.get("source") == "ACTION_ROLE_MASTER", f"{st} {ar_lr} {lr.get('source')}")

    # P0-3c: the release authority refused a non-human only by the NAME rule and the AI_AGENT role. An
    # identity whose ACTOR_ROLE record DECLARES principalKind SERVICE (an integration with an ordinary
    # dotted name) and holds CAD_OPS passed both, so the old gate released every node for it. Now
    # ActorDirectory.principalKind is read and a declared SERVICE / AI_AGENT is 403 naming the kind.
    def actor_role(key, payload):
        st, rec = call("POST", "/config/api/masters/ACTOR_ROLE", {"recordKey": key, "payload": payload},
                       actor="config.admin")
        rec = must(st, rec, f"C: submit ACTOR_ROLE/{key}")
        must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
             f"C: approve ACTOR_ROLE/{key}")

    def rbac_flush():
        st_l, _ = call("POST", "/limits/api/governance/rbac/cache/invalidate")
        st_d, _ = call("POST", "/decision/api/governance/rbac/cache/invalidate")
        if st_l != 200 or st_d != 200:
            time.sleep(6)   # the ACTOR_ROLE snapshot's TTL (helix.rbac.cache-ttl-seconds, 5s)

    svc_rel, ai_decl_rel = f"recon.feed.releaser.{SUFFIX}", f"cad.agent.releaser.{SUFFIX}"
    actor_role(svc_rel, {"displayName": "Release feed probe", "roles": ["CAD_OPS"], "principalKind": "SERVICE"})
    actor_role(ai_decl_rel, {"displayName": "Release agent probe", "roles": ["CAD_OPS"],
                             "principalKind": "AI_AGENT"})
    rbac_flush()
    try:
        st, kd = call("GET", f"/limits/api/governance/rbac/principal?actor={svc_rel}")
        check("C: non-vacuity — limit-service's directory reads the probe as declared SERVICE, holding CAD_OPS",
              st == 200 and (kd or {}).get("principalKind") == "SERVICE"
              and "CAD_OPS" in ((kd or {}).get("roles") or []), f"{st} {kd}")
        st, r403s = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "feed"},
                         actor=svc_rel)
        check("C: P0-3c: an identity DECLARED principalKind SERVICE holding CAD_OPS cannot release (403 naming"
              " the declared kind; the old gate checked only the name and the AI_AGENT role, and released)",
              st == 403 and "principalKind SERVICE" in json.dumps(r403s), f"{st} {r403s}")
        st, r403a = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "agent"},
                         actor=ai_decl_rel)
        check("C: P0-3c: ...nor one DECLARED principalKind AI_AGENT that does not hold the AI_AGENT role (403"
              " naming the declared kind)",
              st == 403 and "principalKind AI_AGENT" in json.dumps(r403a), f"{st} {r403a}")
    finally:
        # Hygiene: the probes keep no CAD_OPS once they have served (new, approved revisions of their records).
        for key in (svc_rel, ai_decl_rel):
            st, rev = call("POST", "/config/api/masters/ACTOR_ROLE",
                           {"recordKey": key, "payload": {"displayName": "Release probe (retired)", "roles": []}},
                           actor="config.admin")
            if st == 200 and isinstance(rev, dict) and rev.get("id"):
                call("POST", f"/config/api/masters/records/{rev['id']}/approve", actor="config.checker")
        rbac_flush()
    check("C: ...and no refusal moved a node", all(n.get("status") == "SANCTIONED" for n in nodes_of(B_REF)))

    st, rel = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "CAD release"},
                   actor=RELEASER)
    check("C: a named human releases every SANCTIONED node (affected = total)",
          st == 200 and (rel or {}).get("affectedCount") == len(b_nodes), f"{st} {rel}")
    b_after = nodes_of(B_REF)
    check("C: every node is now ACTIVE, releasedBy = the named releaser, releasedAt stamped",
          all(n.get("status") == "ACTIVE" and n.get("releasedBy") == RELEASER and n.get("releasedAt")
              for n in b_after), str([(n.get("status"), n.get("releasedBy")) for n in b_after]))
    st, b_rs2 = call("GET", f"/limits/api/limits/by-application/{B_REF}/release-status")
    check("C: release-status reads released, 0 awaiting",
          st == 200 and (b_rs2 or {}).get("released") is True and (b_rs2 or {}).get("awaitingRelease") == 0,
          f"{st} {b_rs2}")
    st, root_audit = call("GET", f"/limits/api/audit/subject?type=Application&id={B_REF}")
    check("C: the release is on the trail as a HUMAN act (LIMIT_SANCTION_RELEASED by the CAD checker)",
          isinstance(root_audit, list) and any(e.get("eventType") == "LIMIT_SANCTION_RELEASED"
                                               and e.get("actor") == RELEASER
                                               and e.get("actorType") == "HUMAN" for e in root_audit),
          f"{st} {json.dumps(root_audit)[:300]}")
    st, rel2 = call("POST", f"/limits/api/limits/by-application/{B_REF}/release", {"reason": "replay"},
                    actor=RELEASER)
    check("C: the release replay is idempotent (200, 0 moved)", st == 200 and (rel2 or {}).get("affectedCount") == 0,
          f"{st} {rel2}")
    st, b_ur2 = utilise(B_CIF, b_line, 1_000_000, f"SNCT-B2-{SUFFIX}")
    check("C: after the release, utilisation books normally",
          st == 200 and (b_ur2 or {}).get("success") is True, f"{st} {b_ur2}")
    check("D: deal B grade / PD / pricing of record byte-identical across build + release + utilise",
          figures_of_record(B_REF) == b_fig_before, f"{b_fig_before} -> {figures_of_record(B_REF)}")

    # ---- C2. THE DEFECT: CAD limit release called /unfreeze, which never moves a SANCTIONED node ----
    print("\n== C2. CAD limit release (decision-service) runs limit-service's REAL release ==")
    R_REF, R_CIF = new_deal("R")
    st, r_dec = decide(R_REF, "APPROVE")
    check("C2: deal R APPROVED", st == 200 and (r_dec or {}).get("status") == "DECIDED", f"{st} {r_dec}")
    r_fig_before = figures_of_record(R_REF)
    st, r_tree = call("POST", f"/limits/api/limits/build/{R_REF}", actor="credit.ops")
    check("C2: build of the APPROVED deal succeeds", st == 200, f"{st} {r_tree}")
    r_nodes = nodes_of(R_REF)
    check("C2: every node is SANCTIONED before the CAD release",
          len(r_nodes) >= 3 and all(n.get("status") == "SANCTIONED" for n in r_nodes),
          str([n.get("status") for n in r_nodes]))
    tv_nodes = (r_tree or {}).get("nodes") or []
    check("C2: the tree view (NodeView) now carries releaseRequired = true and NULL releasedBy / releasedAt",
          len(tv_nodes) == len(r_nodes) and all(n.get("releaseRequired") is True and n.get("releasedBy") is None
                                                and n.get("releasedAt") is None for n in tv_nodes),
          json.dumps([{k: n.get(k) for k in ("reference", "releaseRequired", "releasedBy")} for n in tv_nodes]))
    r_case = cad_case_completed(R_REF, "R")

    # A refusal by limit-service must SURFACE. A probe actor holding CAD_OPS (so the CAD checker gate
    # passes) AND AI_AGENT (so limit-service's release authority refuses it): the old /unfreeze call had no
    # authority check at all, so the CAD case went LIMIT_RELEASED with every node still SANCTIONED.
    ai_rel = f"cad.ai.releaser.{SUFFIX}"
    st, rec = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": ai_rel, "payload": {"displayName": "CAD release AI probe",
                                                     "roles": ["CAD_OPS", "AI_AGENT"]}}, actor="config.admin")
    rec = must(st, rec, "C2: submit the CAD_OPS + AI_AGENT ACTOR_ROLE probe")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         "C2: approve the CAD_OPS + AI_AGENT ACTOR_ROLE probe")
    st_d, _ = call("POST", "/decision/api/governance/rbac/cache/invalidate")
    st_l, _ = call("POST", "/limits/api/governance/rbac/cache/invalidate")
    if st_d != 200 or st_l != 200:
        time.sleep(6)   # the ACTOR_ROLE snapshot's TTL (helix.rbac.cache-ttl-seconds, 5s) lets the probe in anyway
    st, r403 = call("POST", f"/decision/api/cad/cases/{r_case}/limit-release", RELEASE_BODY, actor=ai_rel)
    check("C2: limit-service's refusal SURFACES through CAD: 403 naming AI_AGENT (the old unfreeze returned 200)",
          st == 403 and "AI_AGENT" in json.dumps(r403), f"{st} {r403}")
    check("C2: ...the refusal names limit-service as the refuser", "limit-service" in json.dumps(r403), json.dumps(r403))
    check("C2: ...the CAD case is still COMPLETED (nothing recorded) and every node still SANCTIONED",
          cad_case_status(r_case) == "COMPLETED" and all(n.get("status") == "SANCTIONED" for n in nodes_of(R_REF)),
          f"{cad_case_status(r_case)} {[n.get('status') for n in nodes_of(R_REF)]}")
    check("C2: ...and the refused attempt left no LIMIT_RELEASE_TRIGGER on the CAD trail", cad_triggers(R_REF) == [],
          json.dumps([e.get("detail") for e in cad_triggers(R_REF)]))
    # Best-effort hygiene: the probe keeps no CAD_OPS once it has served (a new, approved revision of its record).
    st, rev = call("POST", "/config/api/masters/ACTOR_ROLE",
                   {"recordKey": ai_rel, "payload": {"displayName": "CAD release AI probe (retired)",
                                                     "roles": ["AI_AGENT"]}}, actor="config.admin")
    if st == 200 and isinstance(rev, dict) and rev.get("id"):
        call("POST", f"/config/api/masters/records/{rev['id']}/approve", actor="config.checker")

    st, r_cad = call("POST", f"/decision/api/cad/cases/{r_case}/limit-release", RELEASE_BODY, actor=RELEASER)
    check("C2: CAD limit release by the CAD checker succeeds (LIMIT_RELEASED)",
          st == 200 and ((r_cad or {}).get("cadCase") or {}).get("status") == "LIMIT_RELEASED", f"{st} {r_cad}")
    r_after = nodes_of(R_REF)
    check("C2: THE DEFECT: every node moved SANCTIONED -> ACTIVE, releasedBy = the CAD actor, releasedAt stamped "
          "(the old /unfreeze call moved none)",
          len(r_after) == len(r_nodes) and all(n.get("status") == "ACTIVE" and n.get("releasedBy") == RELEASER
                                               and n.get("releasedAt") for n in r_after),
          str([(n.get("status"), n.get("releasedBy")) for n in r_after]))
    st, r_rs = call("GET", f"/limits/api/limits/by-application/{R_REF}/release-status")
    rows = (r_rs or {}).get("nodes") or []
    check("C2: release-status reads released, 0 awaiting, releasedAt stamped and releasedBy = [the CAD actor]",
          st == 200 and (r_rs or {}).get("released") is True and (r_rs or {}).get("awaitingRelease") == 0
          and (r_rs or {}).get("releasedAt") and (r_rs or {}).get("releasedBy") == [RELEASER], f"{st} {r_rs}")
    check("C2: ...with a per-node row for every node carrying its own releasedBy / releasedAt",
          len(rows) == len(r_after) and all(r.get("releaseRequired") is True and r.get("releasedBy") == RELEASER
                                            and r.get("releasedAt") for r in rows), json.dumps(rows)[:400])
    check("C2: release-status releasedAt is the latest per-node releasedAt",
          (r_rs or {}).get("releasedAt") == max((r.get("releasedAt") or "") for r in rows) if rows else False,
          f"{(r_rs or {}).get('releasedAt')} vs {[r.get('releasedAt') for r in rows]}")
    r_leg = next((n for n in r_after if n.get("level") == 1), {})
    st, r_line = call("GET", f"/limits/api/limits/line/{r_leg.get('reference', '')}")
    check("C2: the line view (NodeView) carries releasedBy / releasedAt after the release",
          st == 200 and (r_line or {}).get("status") == "ACTIVE" and (r_line or {}).get("releasedBy") == RELEASER
          and (r_line or {}).get("releasedAt") and (r_line or {}).get("releaseRequired") is True, f"{st} {r_line}")
    check("C2: limit-service's trail has the release as the CAD actor's HUMAN act (LIMIT_SANCTION_RELEASED)",
          any(e.get("actor") == RELEASER and e.get("actorType") == "HUMAN"
              for e in limit_events(R_REF, "LIMIT_SANCTION_RELEASED")),
          json.dumps(limit_events(R_REF, "LIMIT_SANCTION_RELEASED"))[:300])
    r_trig = cad_triggers(R_REF)
    check("C2: the CAD trail records outcome RELEASED with every node released and none awaiting",
          any((e.get("detail") or {}).get("outcome") == "RELEASED"
              and (e.get("detail") or {}).get("releasedCount") == len(r_nodes)
              and (e.get("detail") or {}).get("awaitingRelease") == 0 for e in r_trig),
          json.dumps([e.get("detail") for e in r_trig]))
    r_line_ref = r_leg.get("reference", "?")
    st, r_ur = utilise(R_CIF, r_line_ref, 1_000_000, f"SNCT-R1-{SUFFIX}")
    check("C2: after the CAD release, utilisation books normally",
          st == 200 and (r_ur or {}).get("success") is True, f"{st} {r_ur}")
    check("D: deal R grade / PD / pricing of record byte-identical across build + CAD release + utilise",
          figures_of_record(R_REF) == r_fig_before, f"{r_fig_before} -> {figures_of_record(R_REF)}")
finally:
    st, restored = author_exposure_pack(ORIGINAL, "restore")
    if st != 200:
        print(f"  WARN  could not restore the original EXPOSURE_LIMITS pack ({st} {restored})")
    st, back = call("GET", "/config/api/rulepacks?jurisdiction=IN-RBI&type=EXPOSURE_LIMITS")
    check("C: the transient flag is gone — the active pack no longer carries release_required_for_utilisation",
          st == 200 and not (back or {}).get("payload", {}).get("release_required_for_utilisation"),
          f"{st} {(back or {}).get('version')}")

print("\n== D. Closing invariants ==")
check("D: deal A grade / PD / pricing of record byte-identical across decide + build + utilise",
      figures_of_record(A_REF) == a_fig_before, f"{a_fig_before} -> {figures_of_record(A_REF)}")
st, after_restore = call("POST", f"/limits/api/limits/build/{A_REF}", actor="credit.ops")
check("D: a second build of deal A is still the pre-existing 409 (one tree per deal)", st == 409, f"{st}")

# ============================================================ E. fail-closed decision read
print("\n== E. FAIL-CLOSED: a build whose decision of record cannot be read is 502, nothing persisted ==")
# A PRIVATE limit-service on an OS-assigned port over an EMPTY data dir, with DECISION_SERVICE_URL
# pointed at a port that was bound and released (connection refused: a genuine outage, no backdoor).
# Origination and config stay real, so the ONLY thing missing is the sanction.
jar = os.path.join(ROOT, "limit-service", "target", "limit-service.jar")
if not os.path.exists(jar):
    print(f"  SKIP  need {jar}; fail-closed section skipped (build the stack to enable)")
else:
    iso_port, dead_port = free_port(), free_port()
    iso_dir = tempfile.mkdtemp(prefix="limit-sanctioned-iso-")
    env = dict(os.environ, SERVER_PORT=str(iso_port), HELIX_DATA_DIR=iso_dir,
               DECISION_SERVICE_URL=f"http://127.0.0.1:{dead_port}")
    proc = subprocess.Popen(["java", "-jar", jar], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        base, up = f"http://127.0.0.1:{iso_port}", False
        for _ in range(120):
            try:
                with urllib.request.urlopen(base + "/actuator/health", timeout=2) as r:
                    if r.status == 200:
                        up = True
                        break
            except Exception:
                time.sleep(1)
        check("E: the private limit-service came up (empty book, decision-service unreachable)", up)
        if up:
            st, e_tree = call("POST", f"/api/limits/build/{A_REF}", actor="credit.ops", base=base)
            check("E: building even an APPROVED deal is 502 when its decision of record cannot be read",
                  st == 502 and "decision-service" in json.dumps(e_tree), f"{st} {e_tree}")
            st, e_nodes = call("GET", f"/api/limits/by-application?applicationRef={A_REF}", base=base)
            check("E: ...and no limit node was persisted by the refused build",
                  st == 200 and e_nodes == [], f"{st} {e_nodes}")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:
            proc.kill()
        shutil.rmtree(iso_dir, ignore_errors=True)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
