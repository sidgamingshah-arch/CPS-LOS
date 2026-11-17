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

Assumes the stack is already running behind the gateway on :8080 (the coordinator starts it).
Registered in run_regression; also runnable standalone:  python3 scripts/e2e_ubo_graph.py
"""
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0


def call(method, path, body=None, actor="rm.user"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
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

print(f"\n== UBO combined graph e2e: {PASS} passed, {FAIL} failed ==")
sys.exit(0 if FAIL == 0 else 1)
