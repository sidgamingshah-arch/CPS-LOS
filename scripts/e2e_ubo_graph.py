#!/usr/bin/env python3
"""
UBO combined graph read model — e2e.

The UBO ownership structure is persisted as a directed graph: entity `UboNode`s (ROOT /
ENTITY / PERSON) and directed `UboEdge`s (parent owns child by ownershipPct). The node-only
read endpoint `GET /{id}/ubo` returns just the resolved nodes, so the frontend cannot render
the ownership tree on load — the edges are persisted but never returned.

This suite proves the new combined read model WITHOUT breaking back-compat:

  A. RESOLVE — POST a small structure (a ROOT + one ENTITY + one PERSON, two edges);
     the resolver returns the three nodes and flags the PERSON as a UBO.
  B. COMBINED GRAPH — `GET /{id}/ubo/graph` returns BOTH a non-empty `nodes` list AND a
     non-empty `edges` list, and an edge's parentKey / childKey / ownershipPct round-trips
     exactly what was POSTed.
  C. BACK-COMPAT — the pre-existing `GET /{id}/ubo` still returns the plain node list
     (a JSON array, not the combined object) unchanged.
  D2. NARRATIVE PROVENANCE — the graph carries the last resolve's narrative (the UBO_RESOLVED
     summary, verbatim) and narrativeLlmDrafted (that event's modelCall); false + the deterministic
     template on a no-model run; the authoritative flags/ownership are identical across reads.
  E. THE THRESHOLD COMES FROM THE CDD PACK (U5). The graph states uboThreshold (a fraction),
     uboThresholdPct, uboThresholdSource and jurisdiction; for IN-RBI and AE-CBUAE it is the active
     CDD_TIERS pack's ubo_threshold_pct / 100 (0.10, source CDD_TIERS), read from the pack itself, not
     assumed. The classification is unchanged at the boundary: a person at exactly 10.0% is a UBO, one
     at 9.9% is not. The UBO_RESOLVED event records the threshold and its source; the counterparty's
     CDD tier is unchanged by the resolve.
  E2. THE THRESHOLD THE FLAGS WERE CLASSIFIED AT (refute minor 13). uboThreshold* is the threshold in
     force NOW; the stored flags were classified at the last resolve. The graph also states
     classifiedThresholdPct / classifiedThresholdSource / classifiedJurisdiction / classifiedAt from the
     last UBO_RESOLVED event, classificationBasis RESOLVE_EVENT, thresholdChangedSinceResolve false when
     they agree; a counterparty never resolved reads NOT_RESOLVED with nothing classified.
  F. OFFLINE (optional): a PRIVATE counterparty-service on an OS-assigned free port with a dead
     CONFIG_SERVICE_URL reports source BUILT_IN (10%), and classifies the same boundary identically.
     Then the same private service is restarted on the same database with config REACHABLE: the
     threshold in force is now the CDD_TIERS pack's, while the flags are still stated as classified at
     the BUILT_IN 10% of the earlier resolve (the old graph stated only the current one, so it said
     CDD_TIERS for flags no CDD_TIERS pack classified).
     Skipped, said so, when the counterparty-service jar has not been built.

Assumes the stack is already running behind the gateway on :8080 (the coordinator starts it).
Registered in run_regression; also runnable standalone:  python3 scripts/e2e_ubo_graph.py
"""
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

GW = "http://localhost:8080"
ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL = 0, 0
STAMP = str(int(time.time() * 1000))[-8:]


def _free_port():
    """An OS-assigned free port. 8080-8093 and 8101-8110 belong to the stack and the built-in modules,
    so a private service never binds a fixed port."""
    import socket as _s
    with _s.socket(_s.AF_INET, _s.SOCK_STREAM) as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def call(method, path, body=None, actor="rm.user", base=GW):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, json.loads(txt) if txt else None
        except Exception:
            return e.code, txt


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


# ------------------------------------------------------------------ A. counterparty + resolve
st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "UboGraph Test Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": "U27100MH2020PTC777001",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": True}, actor="rm.user")
cp = must(st, cp, "create counterparty")
cp_id = cp["id"]

# ROOT (the counterparty) <- HOLDCO (entity) <- P1 (person). Two directed ownership edges.
structure = {
    "nodes": [
        {"key": "ROOT", "name": "UboGraph Test Ltd", "type": "ROOT", "country": "IN", "confidence": 1.0},
        {"key": "HOLDCO", "name": "UboGraph Holdings", "type": "ENTITY", "country": "IN", "confidence": 1.0},
        {"key": "P1", "name": "R. Kapoor", "type": "PERSON", "country": "IN", "confidence": 0.95}],
    "edges": [
        {"parent": "HOLDCO", "child": "ROOT", "ownershipPct": 0.8},
        {"parent": "P1", "child": "HOLDCO", "ownershipPct": 0.6}]}
st, nodes = call("POST", f"/counterparty/api/counterparties/{cp_id}/ubo", structure, actor="compliance.officer")
nodes = must(st, nodes, "resolve ubo")
check("resolver returned the 3 nodes", isinstance(nodes, list) and len(nodes) == 3, str(nodes))
p1 = next((n for n in nodes if n["nodeKey"] == "P1"), {})
# P1 effective = 0.6 * 0.8 = 0.48 >= 0.10 -> UBO
check("PERSON P1 flagged UBO (>=10%)", p1.get("ubo") is True, str(p1))

# ------------------------------------------------------------------ B. combined graph read model
st, graph = call("GET", f"/counterparty/api/counterparties/{cp_id}/ubo/graph")
graph = must(st, graph, "get ubo/graph")
check("combined graph is an object with nodes + edges keys",
      isinstance(graph, dict) and "nodes" in graph and "edges" in graph, str(graph))
gnodes = graph.get("nodes") or []
gedges = graph.get("edges") or []
check("combined graph has NON-EMPTY nodes", isinstance(gnodes, list) and len(gnodes) == 3, str(gnodes))
check("combined graph has NON-EMPTY edges", isinstance(gedges, list) and len(gedges) == 2, str(gedges))

# an edge round-trips parentKey / childKey / ownershipPct exactly
he = next((e for e in gedges if e.get("parentKey") == "HOLDCO" and e.get("childKey") == "ROOT"), None)
check("edge HOLDCO->ROOT present with correct keys", he is not None, str(gedges))
check("edge HOLDCO->ROOT ownershipPct round-trips 0.8",
      he is not None and abs(he.get("ownershipPct", 0) - 0.8) < 1e-9, str(he))
pe = next((e for e in gedges if e.get("parentKey") == "P1" and e.get("childKey") == "HOLDCO"), None)
check("edge P1->HOLDCO ownershipPct round-trips 0.6",
      pe is not None and abs(pe.get("ownershipPct", 0) - 0.6) < 1e-9, str(pe))

# graph nodes carry the same UBO flag as the resolver output
gp1 = next((n for n in gnodes if n.get("nodeKey") == "P1"), {})
check("combined-graph P1 node still flagged UBO", gp1.get("ubo") is True, str(gp1))

# ------------------------------------------------------------------ C. back-compat node-only GET
st, only = call("GET", f"/counterparty/api/counterparties/{cp_id}/ubo")
only = must(st, only, "get ubo (node-only)")
check("node-only GET /ubo still returns a plain JSON array (back-compat)",
      isinstance(only, list) and len(only) == 3, str(type(only)))
check("node-only GET /ubo carries no edges key (unchanged shape)",
      isinstance(only, list) and all(isinstance(n, dict) and "nodeKey" in n for n in only), str(only))

# ------------------------------------------------------------------ D. honest advisory attribution
# The resolver may append an advisory LLM NARRATIVE to the UBO_RESOLVED summary when a bank has
# configured a model. With none configured (the regression default) the summary is the deterministic
# template and nothing but Java ran, so the append-only trail must say SYSTEM/engine — not AI, which
# would manufacture evidence of a model decision that never happened. The capability stays on the
# detail so an examiner can still join the event to the governed capability. Asserted with all(),
# not any(): restoring an unconditional audit.ai on this no-model run fails this check.
st, uaud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={cp['reference']}")
uaud = must(st, uaud, "get ubo audit trail")
ubo_ev = [e for e in uaud if e.get("eventType") == "UBO_RESOLVED"]
check("UBO_RESOLVED is attributed SYSTEM/engine when no model drafted the narrative",
      len(ubo_ev) >= 1
      and all(e.get("actorType") == "SYSTEM" and e.get("actor") == "engine" for e in ubo_ev),
      str([(e.get("actor"), e.get("actorType")) for e in ubo_ev[:3]]))
check("UBO_RESOLVED keeps capability=ubo-graph-resolver + modelCall false, and claims no llmDrafted",
      len(ubo_ev) >= 1
      and all((e.get("detail") or {}).get("capability") == "ubo-graph-resolver"
              and (e.get("detail") or {}).get("modelCall") is False
              and "llmDrafted" not in (e.get("detail") or {}) for e in ubo_ev),
      str([(e.get("detail") or {}) for e in ubo_ev[:1]]))
# The authoritative figures are untouched by the attribution change: the same UBO flag and the same
# deterministic ownership maths that section A asserted are still what the trail describes.
check("the deterministic UBO facts the event reports match the resolved graph (uboCount=1)",
      len(ubo_ev) >= 1 and (ubo_ev[0].get("detail") or {}).get("uboCount") == 1
      and (ubo_ev[0].get("detail") or {}).get("hasCycle") is False,
      str((ubo_ev[0].get("detail") if ubo_ev else {})))

# ------------------------------------------------------------------ D2. the narrative's own provenance
# The graph read model now carries the last resolve's narrative and THAT narrative's provenance
# (narrativeLlmDrafted), read back from the UBO_RESOLVED event the resolve stamped — so the
# Counterparties screen can badge the narrative from the API's own flag instead of guessing. On the
# old code the keys were absent, so the isinstance(bool) check below fails rather than passing on a
# missing value. The figures beside it (UBO flags, effective ownership) are authoritative and must be
# byte-identical between two reads.
print("\n== D2. The graph carries the resolve narrative and its own llmDrafted flag")
check("graph.narrativeLlmDrafted is a boolean (the resolve's own modelCall observation)",
      isinstance(graph.get("narrativeLlmDrafted"), bool), repr(graph.get("narrativeLlmDrafted")))
latest_ev = ubo_ev[0] if ubo_ev else {}
check("graph.narrative is the latest UBO_RESOLVED event's summary, verbatim",
      bool(graph.get("narrative")) and graph.get("narrative") == latest_ev.get("summary"),
      f"{graph.get('narrative')!r} vs {latest_ev.get('summary')!r}")
check("graph.narrativeLlmDrafted equals that event's modelCall (the trail and the read model agree)",
      isinstance(graph.get("narrativeLlmDrafted"), bool)
      and graph.get("narrativeLlmDrafted") == (latest_ev.get("detail") or {}).get("modelCall"),
      f"{graph.get('narrativeLlmDrafted')!r} vs {(latest_ev.get('detail') or {}).get('modelCall')!r}")
check("graph.narrativeAt states when the narrative was stamped",
      bool(graph.get("narrativeAt")), repr(graph.get("narrativeAt")))

# E2. The threshold the STORED flags were classified at, from the last resolve's own record of it.
print("\n== E2. The graph states the threshold the stored flags were classified at (the last resolve's)")
_ld = latest_ev.get("detail") or {}
check("graph.classificationBasis is RESOLVE_EVENT (the last UBO_RESOLVED recorded its threshold)",
      graph.get("classificationBasis") == "RESOLVE_EVENT", repr(graph.get("classificationBasis")))
check("graph.classifiedThresholdPct / Source / Jurisdiction are the last UBO_RESOLVED event's own values",
      isinstance(_ld.get("uboThresholdPct"), (int, float))
      and graph.get("classifiedThresholdPct") == _ld.get("uboThresholdPct")
      and graph.get("classifiedThresholdSource") == _ld.get("uboThresholdSource")
      and graph.get("classifiedJurisdiction") == _ld.get("jurisdiction")
      and abs((graph.get("classifiedThreshold") or -1) - _ld.get("uboThreshold", -2)) < 1e-12,
      str({k: graph.get(k) for k in ("classifiedThreshold", "classifiedThresholdPct", "classifiedThresholdSource",
                                    "classifiedJurisdiction")}) + " vs " + str(_ld))
check("graph.classifiedAt is that resolve's time (the event's occurredAt)",
      bool(graph.get("classifiedAt")) and graph.get("classifiedAt") == graph.get("narrativeAt"),
      f"{graph.get('classifiedAt')!r} vs {graph.get('narrativeAt')!r}")
check("nothing changed since the resolve: thresholdChangedSinceResolve false, and the note says classified at 10%",
      graph.get("thresholdChangedSinceResolve") is False
      and "classified at 10%" in str(graph.get("classificationNote") or ""),
      f"{graph.get('thresholdChangedSinceResolve')!r} {graph.get('classificationNote')!r}")
st, cp_none = call("POST", "/counterparty/api/counterparties", {
    "legalName": f"UboGraph Unresolved {STAMP} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"UBONR{STAMP}",
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp_none = must(st, cp_none, "create a counterparty that is never resolved")
st, g_none = call("GET", f"/counterparty/api/counterparties/{cp_none['id']}/ubo/graph")
g_none = must(st, g_none, "get the unresolved counterparty's ubo/graph")
check("a counterparty never resolved: NOT_RESOLVED, nothing classified, change not stated",
      g_none.get("nodes") == [] and g_none.get("classificationBasis") == "NOT_RESOLVED"
      and g_none.get("classifiedThresholdPct") is None and g_none.get("classifiedAt") is None
      and g_none.get("thresholdChangedSinceResolve") is None
      and g_none.get("uboThresholdSource") in ("CDD_TIERS", "BUILT_IN"),
      str({k: g_none.get(k) for k in ("classificationBasis", "classifiedThresholdPct", "classifiedAt",
                                     "thresholdChangedSinceResolve", "uboThresholdSource")}))
if (latest_ev.get("detail") or {}).get("modelCall") is False:
    check("no-model run: narrativeLlmDrafted is false and the narrative is the deterministic template",
          graph.get("narrativeLlmDrafted") is False
          and str(graph.get("narrative") or "").startswith("Resolved 3 nodes; 1 UBO(s) >= "),
          repr(graph.get("narrative")))
st, graph2 = call("GET", f"/counterparty/api/counterparties/{cp_id}/ubo/graph")
graph2 = must(st, graph2, "re-read ubo/graph")
_auth = lambda g: sorted((n.get("nodeKey"), n.get("ubo"), n.get("effectiveOwnership"), n.get("needsReview"))
                         for n in (g.get("nodes") or []))
check("the authoritative UBO flags and effective ownership are byte-identical across reads",
      len(_auth(graph)) == 3 and _auth(graph2) == _auth(graph), f"{_auth(graph)} -> {_auth(graph2)}")

# ------------------------------------------------------------------ E. threshold from the CDD pack
print("\n== E. The UBO threshold is the active CDD_TIERS pack's ubo_threshold_pct, per jurisdiction")


def cp_body(name, jurisdiction, country, complex_ownership=True):
    return {"legalName": name, "legalForm": "PRIVATE_LTD", "registrationNo": f"UBOT{STAMP}{country}",
            "jurisdiction": jurisdiction, "segment": "MID_CORPORATE", "sector": "MANUFACTURING",
            "country": country, "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": complex_ownership}


# The boundary: two natural persons owning the ROOT directly, one at EXACTLY 10.0% and one at 9.9%,
# plus a holding entity for the rest. ">=" at the threshold is the rule; the 9.9% person must not be
# swept in by a rounding of the threshold, and the 10.0% one must not be lost to one.
BOUNDARY = {
    "nodes": [
        {"key": "ROOT", "name": "Boundary Ltd", "type": "ROOT", "country": "IN", "confidence": 1.0},
        {"key": "HOLD", "name": "Boundary Holdings", "type": "ENTITY", "country": "IN", "confidence": 1.0},
        {"key": "P100", "name": "A. Exactly-Ten", "type": "PERSON", "country": "IN", "confidence": 1.0},
        {"key": "P099", "name": "B. Just-Under", "type": "PERSON", "country": "IN", "confidence": 1.0}],
    "edges": [
        {"parent": "HOLD", "child": "ROOT", "ownershipPct": 0.801},
        {"parent": "P100", "child": "ROOT", "ownershipPct": 0.10},
        {"parent": "P099", "child": "ROOT", "ownershipPct": 0.099}]}


def boundary_case(label, jurisdiction, country, base=GW):
    """Create a counterparty, resolve BOUNDARY, return (cp, created_tier, nodes, graph, tier_after)."""
    st, c = call("POST", "/counterparty/api/counterparties" if base == GW else "/api/counterparties",
                 cp_body(f"UboThreshold {label} {STAMP} Ltd", jurisdiction, country), actor="rm.user",
                 base=base)
    c = must(st, c, f"create {label} counterparty")
    prefix = "/counterparty/api/counterparties" if base == GW else "/api/counterparties"
    st, ns = call("POST", f"{prefix}/{c['id']}/ubo", BOUNDARY, actor="compliance.officer", base=base)
    ns = must(st, ns, f"resolve {label} boundary structure")
    st, g = call("GET", f"{prefix}/{c['id']}/ubo/graph", base=base)
    g = must(st, g, f"get {label} ubo/graph")
    st, after = call("GET", f"{prefix}/{c['id']}", base=base)
    after = must(st, after, f"get {label} counterparty after resolve")
    return c, c.get("cddTier"), ns, g, after.get("cddTier")


for jur, ctry in (("IN-RBI", "IN"), ("AE-CBUAE", "AE")):
    st, pack = call("GET", f"/config/api/rulepacks?jurisdiction={jur}&type=CDD_TIERS")
    pack = must(st, pack, f"active CDD_TIERS pack for {jur}")
    pack_pct = (pack.get("payload") or {}).get("ubo_threshold_pct")
    check(f"[{jur}] non-vacuity: the active CDD_TIERS pack states ubo_threshold_pct (seeded 10.0)",
          isinstance(pack_pct, (int, float)) and abs(pack_pct - 10.0) < 1e-12, str(pack_pct))
    c, tier_created, ns, g, tier_after = boundary_case(jur, jur, ctry)
    check(f"[{jur}] graph.uboThreshold == 0.10 (the pack's {pack_pct} / 100), source CDD_TIERS",
          abs(g.get("uboThreshold", -1) - 0.10) < 1e-12 and g.get("uboThresholdSource") == "CDD_TIERS"
          and isinstance(pack_pct, (int, float)) and abs(g.get("uboThreshold", -1) - pack_pct / 100.0) < 1e-12,
          {k: g.get(k) for k in ("uboThreshold", "uboThresholdPct", "uboThresholdSource", "jurisdiction")})
    check(f"[{jur}] graph.uboThresholdPct is the pack's own figure and graph.jurisdiction names the pack asked",
          g.get("uboThresholdPct") == pack_pct and g.get("jurisdiction") == jur,
          f"{g.get('uboThresholdPct')} / {g.get('jurisdiction')}")
    by_key = {n.get("nodeKey"): n for n in ns}
    check(f"[{jur}] a person at EXACTLY 10.0% is flagged UBO (>= the threshold)",
          by_key.get("P100", {}).get("ubo") is True
          and abs(by_key.get("P100", {}).get("effectiveOwnership", 0) - 0.10) < 1e-12, str(by_key.get("P100")))
    check(f"[{jur}] a person at 9.9% is NOT flagged UBO (classification unchanged)",
          by_key.get("P099", {}).get("ubo") is False
          and abs(by_key.get("P099", {}).get("effectiveOwnership", 0) - 0.099) < 1e-12, str(by_key.get("P099")))
    check(f"[{jur}] the graph's stored flags agree with the resolver's",
          {n.get("nodeKey"): n.get("ubo") for n in g.get("nodes") or []}
          == {n.get("nodeKey"): n.get("ubo") for n in ns}, "")
    check(f"[{jur}] the CDD tier is unchanged by the resolve (complex ownership -> ENHANCED, before and after)",
          tier_created == "ENHANCED" and tier_after == tier_created, f"{tier_created} -> {tier_after}")
    st, aud = call("GET", f"/counterparty/api/audit/subject?type=Counterparty&id={c['reference']}")
    ev = [e for e in (aud if st == 200 and isinstance(aud, list) else []) if e.get("eventType") == "UBO_RESOLVED"]
    d = (ev[-1].get("detail") or {}) if ev else {}
    check(f"[{jur}] UBO_RESOLVED records the threshold it classified against and its source",
          len(ev) == 1 and abs(d.get("uboThreshold", -1) - 0.10) < 1e-12
          and d.get("uboThresholdSource") == "CDD_TIERS" and d.get("jurisdiction") == jur
          and d.get("uboCount") == 1,
          str(d))
    check(f"[{jur}] the deterministic summary quotes the pack's threshold verbatim (10%)",
          len(ev) == 1 and ">= 10%" in str(ev[-1].get("summary") or ev[-1].get("message") or ""),
          str(ev[-1] if ev else None)[:300])

# ------------------------------------------------------------------ F. offline: BUILT_IN
print("\n== F. OFFLINE (optional): config unreachable -> the built-in 10%, labelled BUILT_IN")
jar = ROOT / "counterparty-service" / "target" / "counterparty-service.jar"
if not jar.exists():
    print(f"  SKIP  offline branch: no counterparty-service jar at {jar} (build the reactor to run it)")
else:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = ROOT / "data" / f"ubo-offline-e2e-{port}"
    data_dir.mkdir(parents=True, exist_ok=True)

    def _boot(config_url):
        """The private counterparty-service on `port` and `data_dir`, with the given CONFIG_SERVICE_URL."""
        env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=str(data_dir),
                   CONFIG_SERVICE_URL=config_url, WORKFLOW_SERVICE_URL="http://127.0.0.1:1",
                   ORIGINATION_SERVICE_URL="http://127.0.0.1:1")
        # TEST-ONLY OVERRIDE: with config dead the actor directory never loads, and a fail-closed cold
        # start would refuse these (ungated in intent) writes with RBAC_POSTURE_DENY before the code under
        # test runs. Pinned explicitly so this branch tests the UBO threshold, not the RBAC posture.
        p = subprocess.Popen(["java", "-Dhelix.rbac.fail-closed-default=false", "-jar", str(jar)], env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"{base}/actuator/health", timeout=2) as r:
                    if r.status == 200:
                        return p, True
            except Exception:
                time.sleep(1)
        return p, False

    def _halt(p):
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(timeout=20)
        except Exception:
            p.kill()

    proc, up = _boot("http://127.0.0.1:1")
    try:
        check("private counterparty-service came up on an OS-assigned port (config dead)", up, "health never green")
        if up:
            c, tier_created, ns, g, tier_after = boundary_case("OFFLINE", "IN-RBI", "IN", base=base)
            check("[offline] graph.uboThreshold == 0.10 labelled BUILT_IN (config unreachable)",
                  abs(g.get("uboThreshold", -1) - 0.10) < 1e-12 and g.get("uboThresholdPct") == 10.0
                  and g.get("uboThresholdSource") == "BUILT_IN" and g.get("jurisdiction") == "IN-RBI",
                  {k: g.get(k) for k in ("uboThreshold", "uboThresholdPct", "uboThresholdSource", "jurisdiction")})
            by_key = {n.get("nodeKey"): n for n in ns}
            check("[offline] the boundary classifies identically (10.0% UBO, 9.9% not)",
                  by_key.get("P100", {}).get("ubo") is True and by_key.get("P099", {}).get("ubo") is False,
                  f"{by_key.get('P100')} {by_key.get('P099')}")
            st, aud = call("GET", f"/api/audit/subject?type=Counterparty&id={c['reference']}", base=base)
            ev = [e for e in (aud if st == 200 and isinstance(aud, list) else [])
                  if e.get("eventType") == "UBO_RESOLVED"]
            check("[offline] UBO_RESOLVED says the threshold was the BUILT_IN fallback",
                  len(ev) == 1 and (ev[0].get("detail") or {}).get("uboThresholdSource") == "BUILT_IN",
                  str(ev[0].get("detail") if ev else None))
            check("[offline] the CDD tier is unchanged by the resolve", tier_after == tier_created,
                  f"{tier_created} -> {tier_after}")
            check("[offline] the graph states the flags were classified at the BUILT_IN 10% of this resolve",
                  g.get("classificationBasis") == "RESOLVE_EVENT" and g.get("classifiedThresholdPct") == 10.0
                  and g.get("classifiedThresholdSource") == "BUILT_IN" and bool(g.get("classifiedAt")),
                  {k: g.get(k) for k in ("classificationBasis", "classifiedThresholdPct", "classifiedThresholdSource",
                                         "classifiedAt")})
            # The same database, config now REACHABLE: the threshold in force comes from the CDD_TIERS pack,
            # but no resolve has run since, so the flags are still the BUILT_IN classification. The graph
            # used to state only the current threshold — CDD_TIERS — for flags no CDD_TIERS pack classified.
            classified_at = g.get("classifiedAt")
            _halt(proc)
            proc, up2 = _boot(os.environ.get("CONFIG_SERVICE_URL", "http://localhost:8081"))
            check("[offline->online] the private service restarted on the same database with config reachable",
                  up2, "health never green")
            if up2:
                st, g2 = call("GET", f"/api/counterparties/{c['id']}/ubo/graph", base=base)
                g2 = must(st, g2, "re-read the private ubo/graph with config reachable")
                if g2.get("uboThresholdSource") != "CDD_TIERS":
                    print(f"  SKIP  [offline->online] the private service did not read the CDD_TIERS pack "
                          f"(source {g2.get('uboThresholdSource')!r}); the source-change check needs config reachable")
                else:
                    check("[offline->online] in force now: the CDD_TIERS pack's 10%; the flags: still classified at "
                          "the BUILT_IN 10% of the earlier resolve, at that resolve's time",
                          g2.get("uboThresholdPct") == 10.0 and g2.get("classifiedThresholdSource") == "BUILT_IN"
                          and g2.get("classifiedThresholdPct") == 10.0 and g2.get("classifiedAt") == classified_at
                          and g2.get("thresholdChangedSinceResolve") is False
                          and "(now from CDD_TIERS)" in str(g2.get("classificationNote") or ""),
                          {k: g2.get(k) for k in ("uboThresholdSource", "classifiedThresholdSource", "classifiedAt",
                                                  "thresholdChangedSinceResolve", "classificationNote")})
                    check("[offline->online] the stored flags were not re-classified by the read",
                          {n.get("nodeKey"): n.get("ubo") for n in g2.get("nodes") or []}
                          == {n.get("nodeKey"): n.get("ubo") for n in ns}, "")
    finally:
        _halt(proc)

print(f"\n== UBO combined graph e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
