#!/usr/bin/env python3
"""
U3 lane e — India adapters I: provider WIRE MAPPINGS behind the external data hub (docs/INTEGRATIONS.md §2d-W).

A wire mapping is code in a closed helix-common catalogue (`ingest/wire/ExternalDataWires`): it builds a provider's own
wire request from the hub's canonical one and turns the provider's wire answer back into the canonical
`helix.external-data.response/1` map the existing domain connectors read. A governed EXTERNAL_DATA_PROVIDER record
SELECTS one by code (`payload.wireMapping`); with none the provider speaks the canonical contract, byte for byte.
Base ships four SYNTHETIC mappings (MCA, CIBIL, CRILC, GSTN); every shape is invented
(scripts/external_data_wire_shapes.py) and no real provider, host or licence is involved.

SELF-CONTAINED: a private stack (config, counterparty, origination) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness), the contract stub on an OS-assigned port. The
DATA egress boot list is 127.0.0.1 only. No consentHandle is ever sent (GSTN included).

What is asserted:
  1. the catalogue: exactly the four synthetic mappings, with domain, versions, sends and requiresOneOf.
  2. the validator: an unknown code, another domain's code, a non-text, a blank or padded value, any code on an AA
     provider are 400 at submit; a valid mapped record is maker-checker; an approved wire provider with no baseUrl is
     still 400; nothing is left pending.
  3. the reference seeds: four unapproved, unconnected, illustrative records naming the four mappings; seeded routing
     unchanged; an explicit fetch of each is 409 NOT_APPROVED with nothing sent, unmetered, the row stating wireMapping;
     the uat-only routing overlay validates.
  4. egress: an approved mapped provider on an unlisted host is EGRESS_REFUSED, nothing sent.
  5. minimisation: the wire request holds only the envelope and the mapping's declared keys; the counterparty's other
     identifiers, its legal name, its reference, its country and the licence reference are nowhere in the bytes; the
     request sha is the stub's; a subject without the mapping's identifiers is EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE.
  6. equivalence: a mapped provider and its canonical twin serving one fixture land the same data, summary, status,
     as-of and reference; the hand-written expected values hold; provenance wire_mapping; the evidence is the WIRE bytes.
  7. a wire no-hit (res.cd 04) is NO_RECORD; an HTTP 404 is REJECTED_BY_PROVIDER and stops the chain.
  8. every unusable 200 is INVALID_RESPONSE (metered), names a field path and the mapping, never a value, and falls back.
  9. evidence first: a quarantined wire answer lands nothing.
 10. replay: the same res.ref is a DUPLICATE under XDATA/MCA/<provider>/<res.ref>; both evidence documents kept.
 11. GSTN through origination: yyyy-MM periods, the wire evidence sha; the application's spread and locks unchanged.
 12. the read-time re-check: a stored record naming a mapping this release does not ship refuses before any byte.
 13. canonical providers unchanged: request keys and order as before, no wireMapping key on their views.
 14. nothing of record moves: the counterparty master, other domains' facts, no AI-actor events; probes switched off.
 15. config-service down: a mapped fetch is refused with nothing sent.
 16. rows present: V109.500 over a populated floor store (109.390) adds wire_mapping NULL on every row.

Run:  python3 scripts/e2e_india_adapters_1.py        (needs: mvn -DskipTests clean package)
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import external_data_stub as XS  # noqa: E402
import external_data_wire_shapes as WS  # noqa: E402
import e2e_connector_hub as D3  # noqa: E402

R = H.Results()
check = R.check
XD = "/api/external-data"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLOOR = "109.390"
HEAD = "109.500"

CODES = {d: WS.SHAPES[s]["code"] for s, d in (("registry_v1", "MCA"), ("commercial_bureau_v1", "CIBIL"),
                                             ("crilc_v1", "CRILC"), ("gst_returns_v1", "GSTN"))}
SHAPE_OF = {"MCA": "registry_v1", "CIBIL": "commercial_bureau_v1", "CRILC": "crilc_v1", "GSTN": "gst_returns_v1"}
REFS = {"MCA": "REF_MCA_WIRE", "CIBIL": "REF_BUREAU_WIRE", "CRILC": "REF_CRILC_WIRE", "GSTN": "REF_GSTN_WIRE"}
# U4 lane e seeds five more reference providers, each naming a wire mapping (e2e_india_adapters_2 §19).
REFS_II = {"REF_LITIGATION_WIRE", "REF_NEWS_WIRE", "REF_SANCTIONS_WIRE", "REF_CONSUMER_BUREAU_WIRE",
           "REF_PERSON_SANCTIONS_WIRE"}


def msg(b):
    return json.dumps(b) if not isinstance(b, str) else b


def raw_get(base, path):
    return D3.raw_get(base, path)


class Wire:
    """The private stack's hub, with mapped (WIRE_E2E_<D>) and canonical-twin (WIREC_E2E_<D>) probe providers."""

    def __init__(self, stack, stub):
        self.stack, self.stub = stack, stub
        self.hub = D3.Hub(stack, stub)
        self.cfg, self.cp = self.hub.cfg, self.hub.cp
        self.probes = set()

    def payload(self, code, domain, prefix, shape, mapped=True, host="127.0.0.1", approved=True, **kw):
        p = self.hub.provider(code, domain, prefix, host=host, approved=approved, **kw)
        p["path"] = f"/wire/{shape}"
        p["providerName"] = f"{code} (synthetic wire probe)"
        if mapped:
            p["wireMapping"] = CODES[domain]
        return p

    def put(self, code, domain, prefix, shape, mapped=True, **kw):
        self.probes.add(code)
        return D3.govern(self.cfg, "EXTERNAL_DATA_PROVIDER", code, self.payload(code, domain, prefix, shape, mapped, **kw))

    def mapped(self, domain):
        code, prefix = f"WIRE_E2E_{domain}", f"wire{domain.lower()}"
        self.put(code, domain, prefix, SHAPE_OF[domain])
        return code, prefix

    def twin(self, domain):
        code, prefix = f"WIREC_E2E_{domain}", f"wirec{domain.lower()}"
        self.put(code, domain, prefix, WS.TWIN[SHAPE_OF[domain]], mapped=False)
        return code, prefix

    def fetch(self, cp_id, domain, provider=None, force=True, actor="analyst.user"):
        body = {"force": force}
        if provider:
            body["providerCode"] = provider
        return self.hub.fetch(cp_id, domain, body, actor=actor)

    def ofetch(self, cp_ref, provider=None, app_ref=None):
        body = {"force": True}
        if provider:
            body["providerCode"] = provider
        if app_ref:
            body["applicationRef"] = app_ref
        return self.hub.ofetch(cp_ref, "GSTN", body)

    def calls(self, provider):
        return [c for c in self.hub.calls(providerCode=provider)]


def make_cp(stack, name, cin=True, reg=True, pan=True, gstin=True):
    """A counterparty whose every identifier is a DIFFERENT synthetic value (a byte search can tell them apart)."""
    sfx = uuid.uuid4().hex[:6].upper()
    digits = str(int(sfx, 16) % 1_000_000).zfill(6)
    p = "AABC" + chr(65 + int(digits[0])) + digits[1:5] + "C"
    body = {"legalName": name, "legalForm": "PRIVATE_LTD", "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE",
            "sector": "STEEL", "country": "IN", "presentationCurrency": "INR", "listedEntity": False, "regulatedFi": False,
            "pep": False, "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}
    if cin:
        body["cin"] = f"U27100MH2009PTC{digits}"
    if reg:
        body["registrationNo"] = f"REG-{digits}-SYN"
    if pan:
        body["pan"] = p
    if gstin:
        body["gstin"] = D3.gstin_for(p)
    st, r = H.call(stack.url("counterparty"), "POST", "/api/counterparties", body, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"create counterparty {name}: {st} {r}")
    return r


def facts(stack, cp, domain):
    """The facts of record for one domain. `domainVersion` is the governed EXTERNAL_DATA_DOMAIN record's version, not a
    fact: section 5 widens and restores the MCA domain (two new versions), so it is left out of the comparison."""
    s, b = H.call(stack.url("counterparty"), "GET", f"{XD}/facts?counterpartyRef={H.q(cp['reference'])}&domain={domain}")
    if isinstance(b, dict):
        b = {k: v for k, v in b.items() if k != "domainVersion"}
    return H.canon([s, b])


def first_diff(a, b, path=""):
    """The first path where two JSON values differ (a diagnostic for a byte-identity check)."""
    if isinstance(a, str) and isinstance(b, str) and a[:1] in "[{" and b[:1] in "[{":
        try:
            a, b = json.loads(a), json.loads(b)
        except ValueError:
            pass
    if type(a) is not type(b):
        return f"{path}: {str(a)[:120]} != {str(b)[:120]}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}/{k}: only on one side"
            d = first_diff(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return ""
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = first_diff(x, y, f"{path}[{i}]")
            if d:
                return d
        return ""
    return "" if a == b else f"{path}: {str(a)[:120]} != {str(b)[:120]}"


def fetched_event(stack, cp, provider):
    """The latest EXTERNAL_DATA_FETCHED audit detail for this provider on this counterparty (None when absent)."""
    out = None
    for e in H.audit(stack, "counterparty", "Counterparty", cp["reference"]):
        if e.get("eventType") != "EXTERNAL_DATA_FETCHED":
            continue
        det = e.get("detail")
        if isinstance(det, str):
            try:
                det = json.loads(det)
            except ValueError:
                det = {}
        if isinstance(det, dict) and det.get("providerCode") == provider:
            out = det
    return out


def evidence_sha(stack, rec):
    st, body = raw_get(stack.url("counterparty"), f"/api/documents/{rec.get('evidenceStoredDocumentId')}")
    return (hashlib.sha256(body).hexdigest() if st == 200 else None), (body if st == 200 else b"")


def gstn_as_stored(e=None):
    """GSTN's hand-written canonical data as origination's connector stores it: the connector adds each return's
    `late` flag (filedOn after dueOn). Written by hand from the fixture: 18 Nov vs 20 Nov on time, 29 Oct vs 20 Oct
    late, 11 Sep vs 11 Sep on time."""
    e = WS.expected_canonical("gst_returns_v1") if e is None else e
    for r, late in zip(e["returns"], (False, True, False)):
        r["late"] = late
    return e


def strip_amounts(o):
    """The landed data with every number as a float (the connectors read money as doubles)."""
    if isinstance(o, dict):
        return {k: strip_amounts(v) for k, v in o.items()}
    if isinstance(o, list):
        return [strip_amounts(v) for v in o]
    if isinstance(o, bool) or o is None or isinstance(o, str):
        return o
    return float(o)


# ================================================================ the suite

def run(stack, stub, cps):
    w = Wire(stack, stub)
    cfg, cp_url, orig = w.cfg, w.cp, stack.url("origination")
    cpA, cpB, cpC, cpPan, cpX = cps
    # u3e-suite-6: land one CANONICAL record per compared domain first, so §14 compares STATED records (a change to an
    # existing record would show), not NOT_STATED with NOT_STATED
    print("\n-- 0. facts of record to compare later (canonical stub providers) --")
    for who, doms in ((cpA, ("LITIGATION", "RATING", "NEWS")), (cpX, ("MCA", "CIBIL", "CRILC"))):
        for d in doms:
            pcode = f"WIREC_PRE_{d}"
            w.hub.put_provider(pcode, d, f"pre{d.lower()}")
            w.probes.add(pcode)
            sp, bp = w.fetch(who["id"], d, pcode)
            fx = json.loads(facts(stack, who, d))[1] or {}
            check(f"{who['legalName'][:10]} {d}: a canonical record lands and reads STATED",
                  sp == 200 and bp.get("outcome") == "LANDED" and fx.get("state") == "STATED", f"{sp} {msg(bp)[:200]} {msg(fx)[:200]}")
    snapshots = {c["id"]: D3.master_snapshot(stack, c["id"]) for c in cps}
    x_facts = {d: facts(stack, cpX, d) for d in ("MCA", "CIBIL", "CRILC", "LITIGATION", "RATING", "NEWS")}
    a_facts = {d: facts(stack, cpA, d) for d in ("LITIGATION", "RATING", "NEWS")}

    print("\n-- 1. the catalogue --")
    s, cat = H.call(cp_url, "GET", f"{XD}/wire-mappings")
    by = {m.get("code"): m for m in cat or []}
    # U4 lane e: later mappings follow these four in the catalogue, so the four are checked as the catalogue's first
    # entries, in order, with their U3 fields unchanged (below), not as the whole list
    check("GET /wire-mappings lists the four U3 synthetic mappings first, in catalogue order",
          s == 200 and [m.get("code") for m in cat][:4] == [CODES["MCA"], CODES["CIBIL"], CODES["CRILC"], CODES["GSTN"]],
          f"{s} {msg(cat)[:300]}")
    for d, code in CODES.items():
        m = by.get(code) or {}
        shape = WS.SHAPES[SHAPE_OF[d]]
        check(f"{code}: domain {d}, synthetic, adapter 1, wire version 1, sends {shape['sends']}",
              m.get("domain") == d and m.get("synthetic") is True and m.get("adapterVersion") == 1
              and m.get("wireVersion") == "1" and m.get("sends") == shape["sends"]
              and m.get("requiresOneOf") == shape["sends"], msg(m))

    print("\n-- 2. the validator (submit and approval run the same gate) --")
    base = w.payload("WIRE_BAD", "MCA", "wirebad", "registry_v1")
    bad = [("an unknown code", dict(base, wireMapping="SYNTH_NO_SUCH_WIRE_9"), "not one this release ships"),
           ("a code of another domain", dict(base, wireMapping=CODES["CIBIL"]), "reads CIBIL answers"),
           ("a non-text value", dict(base, wireMapping=7), "wireMapping"),
           ("a blank value", dict(base, wireMapping=""), "wireMapping"),
           ("a padded value", dict(base, wireMapping=" " + CODES["MCA"]), "wireMapping"),
           ("an explicit null", dict(base, wireMapping=None), "wireMapping")]
    for label, payload, needle in bad:
        s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_BAD", payload)
        check(f"{label} is refused at submit (400, naming the field)", s == 400 and needle in msg(b), f"{s} {msg(b)[:240]}")
    s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_BAD", dict(base, wireMapping=CODES["CIBIL"]))
    check("...the refusal lists the codes this release ships for the provider's domain",
          CODES["MCA"] in msg(b) and CODES["CRILC"] not in msg(b), msg(b)[:300])
    aa = dict(D3.Hub(stack, stub).provider("WIRE_BAD_AA", "AA", "wirebadaa"), wireMapping=CODES["GSTN"])
    s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_BAD_AA", aa)
    check("an AA provider naming any mapping is refused (no AA mapping ships: an AA request is always canonical)",
          s == 400 and "no wire mapping for AA" in msg(b), f"{s} {msg(b)[:240]}")
    s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_BAD", dict(base, baseUrl="", host=""))
    check("an APPROVED wire provider with no baseUrl is still 400 (every existing rule stands)",
          s == 400 and "baseUrl" in msg(b), f"{s} {msg(b)[:240]}")
    s, rec = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_E2E_MCA",
                              w.payload("WIRE_E2E_MCA", "MCA", "wiremca", "registry_v1"))
    s_self, b_self = D3.approve(cfg, rec, checker="config.admin")
    check("a valid mapped provider is accepted at submit; its maker cannot approve it",
          s == 200 and s_self in (400, 403, 409), f"{s} {s_self} {msg(b_self)[:200]}")
    s2, a2 = D3.approve(cfg, rec)
    check("...a second person approves it (approval re-runs the gate): ACTIVE, wireMapping kept",
          s2 == 200 and (a2 or {}).get("status") == "ACTIVE"
          and ((a2 or {}).get("payload") or {}).get("wireMapping") == CODES["MCA"], f"{s2} {msg(a2)[:200]}")
    w.probes.add("WIRE_E2E_MCA")
    _, pend = H.call(cfg, "GET", "/api/masters/queue/pending")
    left = [p for p in pend or [] if p.get("masterType") == "EXTERNAL_DATA_PROVIDER" and str(p.get("recordKey")).startswith("WIRE_")]
    check("nothing is left pending (every refusal wrote nothing)", left == [], msg(left)[:200])
    p = w.hub.providers().get("WIRE_E2E_MCA") or {}
    check("the registry view states wireMapping on the mapped provider", p.get("wireMapping") == CODES["MCA"], msg(p)[:300])

    print("\n-- 3. the reference seeds (unapproved, unconnected, illustrative) and the uat-only overlay --")
    prov = w.hub.providers()
    _, routing = H.call(cp_url, "GET", f"{XD}/routing")
    order = {r.get("domain"): [o.get("providerCode") for o in r.get("order") or []] for r in routing or []}
    for d, ref in REFS.items():
        v = prov.get(ref) or {}
        check(f"{ref}: approved false, connected false, illustrative, naming {CODES[d]}",
              v.get("approved") is False and v.get("connected") is False and v.get("illustrative") is True
              and v.get("wireMapping") == CODES[d] and v.get("domain") == d and v.get("baseUrl") in ("", None)
              and v.get("host") in ("", None), msg(v)[:300])
        check(f"{ref}: not callable, blocked 'not approved' and 'not connected (no endpoint)'",
              v.get("callable") is False and "not approved" in (v.get("blockers") or [])
              and "not connected (no endpoint)" in (v.get("blockers") or []), msg(v.get("blockers")))
        check(f"the seeded {d} routing is unchanged (STUB_{d} first; {ref} in no order)",
              (order.get(d) or [None])[0] == "STUB_" + d and ref not in sum(order.values(), []), msg(order.get(d)))
        n = len(stub.hits())
        fetch = (lambda: w.ofetch(cpA["reference"], ref)) if d == "GSTN" else (lambda: w.fetch(cpA["id"], d, ref))
        s, b = fetch()
        row = next(iter(w.calls(ref)), {})
        check(f"an explicit fetch of {ref} is 409 EXTERNAL_DATA_PROVIDER_NOT_APPROVED, nothing sent",
              s == 409 and "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" in msg(b) and len(stub.hits()) == n, f"{s} {msg(b)[:200]}")
        check(f"...its NOT_APPROVED row states wireMapping {CODES[d]}@1, unmetered",
              row.get("outcome") == "NOT_APPROVED" and row.get("wireMapping") == CODES[d] + "@1"
              and row.get("metered") is False, msg(row)[:300])
    seeded = H.call(cfg, "GET", f"/api/masters/EXTERNAL_DATA_PROVIDER/{REFS['MCA']}")[1] or {}
    seed_payload = seeded.get("payload") or {}
    s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "WIRE_SEED_ECHO", seed_payload)
    check("the seeded payload passes the gate when re-submitted through the API (the seeder validated it)",
          s == 200, f"{s} {msg(b)[:200]}")
    if s == 200:
        H.call(cfg, "POST", f"/api/masters/records/{b.get('id')}/reject", {"reason": "suite probe"}, actor="config.checker")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "apply_overlay.py"), "--validate",
                        os.path.join(ROOT, "config", "overlays", "india-wire-reference", "manifest.json")],
                       capture_output=True, text=True)
    check("the uat-only routing overlay validates (apply_overlay --validate exit 0); base never applies it",
          r.returncode == 0, (r.stdout + r.stderr)[-200:])
    man = json.load(open(os.path.join(ROOT, "config", "overlays", "india-wire-reference", "manifest.json")))
    check("...it is illustrative, uat-only, and only appends (list-add on /order) each reference provider",
          man.get("illustrative") is True and all(st.get("stages") == ["uat"] for st in man["steps"])
          and sorted(op["value"] for st in man["steps"] for op in st.get("ops", [])) == sorted(REFS.values())
          and all(op["op"] == "list-add" and op["path"] == "/order" for st in man["steps"] for op in st.get("ops", [])),
          msg(man)[:200])

    print("\n-- 4. egress: an approved mapped provider on an unlisted host --")
    w.put("WIRE_E2E_LOCAL", "MCA", "wirelocal", "registry_v1", host="localhost")
    n = len(stub.hits())
    s, b = w.fetch(cpA["id"], "MCA", "WIRE_E2E_LOCAL")
    check("409 EXTERNAL_DATA_EGRESS_REFUSED, and nothing reached the stub",
          s == 409 and "EXTERNAL_DATA_EGRESS_REFUSED" in msg(b) and len(stub.hits()) == n, f"{s} {msg(b)[:200]}")
    ev = [e for e in H.audit(stack, "counterparty", "AiSafety", "localhost") if e.get("eventType") == "DATA_EGRESS_REFUSED"]
    check("...DATA_EGRESS_REFUSED is on the trail", bool(ev), "")

    print("\n-- 5. minimisation: only the mapping's declared identifiers leave --")
    mapped = {d: w.mapped(d) for d in ("MCA", "CIBIL", "CRILC", "GSTN")}
    for d in ("MCA", "CIBIL", "CRILC", "GSTN"):
        code, prefix = mapped[d]
        stub.set(prefix, reference=f"SYN-MIN-{d}")
        s, b = w.ofetch(cpC["reference"], code) if d == "GSTN" else w.fetch(cpC["id"], d, code)
        hits = stub.hits(prefix)
        hit = hits[-1] if hits else {}
        raw = (hit.get("raw") or "").encode()
        sends = WS.SHAPES[SHAPE_OF[d]]["sends"]
        req = hit.get("body") or {}
        check(f"{d}: the mapped fetch LANDS", s == 200 and b.get("outcome") in ("LANDED", "RETRIEVED"), f"{s} {msg(b)[:300]}")
        check(f"{d}: the wire request is the envelope {{hdr, qry}} with qry = exactly {sends}",
              list(req.keys()) == ["hdr", "qry"] and list((req.get("hdr") or {}).keys()) == ["ver", "msgId", "ts"]
              and list((req.get("qry") or {}).keys()) == sends, msg(req)[:300])
        check(f"{d}: each declared key carries the counterparty's own value",
              req.get("qry") == {k: cpC[k] for k in sends if cpC.get(k)}, msg(req.get("qry"))[:300])
        other = [k for k in ("cin", "registrationNo", "pan", "gstin") if k not in sends]
        # A GSTIN embeds its holder's PAN by construction (state + PAN + entity + check), so an identifier is searched
        # for with the SENT identifiers' own values blanked out: what is looked for is a value the request carries
        # beyond what the mapping declares.
        rest = raw
        for k in sends:
            if cpC.get(k):
                rest = rest.replace(cpC[k].encode(), b"")
        leaks = [k for k in other if cpC.get(k) and cpC[k].encode() in rest]
        leaks += [f for f, v in (("legalName", cpC["legalName"]), ("cpsReference", cpC["reference"]),
                                 ("licenceReference", f"LIC-TEST-{code}"), ("providerCode", code)) if v.encode() in raw]
        leaks += ["country"] if b'"IN"' in raw or b"country" in raw else []
        check(f"{d}: no other identifier ({', '.join(other)}), legal name, reference, country or licence is in the bytes",
              raw and not leaks, f"leaked {leaks}")
        row = next((c for c in w.calls(code) if c.get("requestSha256")), {})
        check(f"{d}: the call row's requestSha256 is the sha256 of the exact bytes the stub received",
              hit and row.get("requestSha256") == hit.get("sha256") == hashlib.sha256(raw).hexdigest(),
              f"{row.get('requestSha256')} {hit.get('sha256')}")
    # The governed MCA domain (shipped: cin / registrationNo) widened, on this private store only, to also take a PAN:
    # the domain's own check then passes on a PAN-only counterparty, and the MAPPING's needs (cin / registrationNo)
    # are what refuses — before any byte leaves.
    _, mca_dom = H.call(cfg, "GET", "/api/masters/EXTERNAL_DATA_DOMAIN/MCA")
    dom_payload = (mca_dom or {}).get("payload") or {}
    D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "MCA", dict(dom_payload, identifiers=["cin", "registrationNo", "pan"]))
    try:
        code, prefix = mapped["MCA"]
        n = len(stub.hits())
        before = len(w.calls(code))
        s, b = w.fetch(cpPan["id"], "MCA", code)
        rows = w.calls(code)
        new = rows[0] if len(rows) > before else {}
        check("a counterparty with no CIN and no registration number, on the registry mapping: 409 "
              "EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE, nothing sent",
              s == 409 and "EXTERNAL_DATA_WIRE_SUBJECT_INCOMPLETE" in msg(b) and len(stub.hits()) == n, f"{s} {msg(b)[:300]}")
        check("...the message names the keys, never a value", "cin" in msg(b) and cpPan["pan"] not in msg(b), msg(b)[:300])
        check("...a SUBJECT_INCOMPLETE row, unmetered, stating the mapping",
              new.get("outcome") == "SUBJECT_INCOMPLETE" and new.get("metered") is False
              and new.get("wireMapping") == CODES["MCA"] + "@1", msg(new)[:300])
    finally:
        D3.govern(cfg, "EXTERNAL_DATA_DOMAIN", "MCA", dom_payload)

    print("\n-- 6. equivalence: a mapped provider and its canonical twin, one fixture --")
    twins = {d: w.twin(d) for d in ("MCA", "CIBIL", "CRILC", "GSTN")}
    for d in ("MCA", "CIBIL", "CRILC", "GSTN"):
        code, prefix = mapped[d]
        tcode, tprefix = twins[d]
        ref = f"SYN-EQ-{d}-{uuid.uuid4().hex[:6]}"
        stub.set(prefix, reference=ref)
        stub.set(tprefix, reference=ref)
        if d == "GSTN":
            s1, b1 = w.ofetch(cpA["reference"], code)
            s2, b2 = w.ofetch(cpB["reference"], tcode)
        else:
            s1, b1 = w.fetch(cpA["id"], d, code)
            s2, b2 = w.fetch(cpB["id"], d, tcode)
        r1, r2 = (b1 or {}).get("record") or {}, (b2 or {}).get("record") or {}
        check(f"{d}: both land", s1 == 200 and s2 == 200 and r1 and r2, f"{s1} {s2} {msg(b1)[:200]} {msg(b2)[:200]}")
        same = {k: (r1.get(k) == r2.get(k)) for k in ("data", "summary", "resultStatus", "asOf", "providerReference")}
        check(f"{d}: the landed data, summary, resultStatus, asOf and providerReference are equal", all(same.values()),
              f"{same} | {msg(r1.get('data'))[:300]} || {msg(r2.get('data'))[:300]}")
        check(f"{d}: and equal to the hand-written expected values (as the connector stores them)",
              strip_amounts(r1.get("data")) == strip_amounts(json.loads(json.dumps(WS.expected_canonical(SHAPE_OF[d]))))
              if d != "GSTN" else strip_amounts(r1.get("data")) == strip_amounts(gstn_as_stored())
              , msg(r1.get("data"))[:300])
        check(f"{d}: providerReference is res.ref and asOf the ISO of res.asOn",
              r1.get("providerReference") == ref and r1.get("asOf") == WS.AS_OF, f"{r1.get('providerReference')} {r1.get('asOf')}")
        if d != "GSTN":
            check(f"{d}: the mapped record states wireMapping {CODES[d]}@1; the twin's record has NO wireMapping key",
                  r1.get("wireMapping") == CODES[d] + "@1" and "wireMapping" not in r2, f"{r1.get('wireMapping')} {list(r2)}")
        else:
            # GSTN is ORIGINATION-owned: the record is origination's, which is unchanged and stores nothing new; the
            # hub's call row (next check) is where the mapping is stated.
            check(f"{d}: origination's records carry no wireMapping key, mapped or twin (origination is unchanged)",
                  "wireMapping" not in r1 and "wireMapping" not in r2, f"{list(r1)}")
        row = next((c for c in w.calls(code) if c.get("outcome") in ("OK", "NO_RECORD")), {})
        check(f"{d}: the mapped call row states wireMapping {CODES[d]}@1", row.get("wireMapping") == CODES[d] + "@1",
              msg(row)[:200])
        if d != "GSTN":
            sha, evb = evidence_sha(stack, r1)
            try:
                ev = json.loads(evb.decode() or "{}")
            except ValueError:
                ev = {}
            hit = stub.hits(prefix)[-1]
            check(f"{d}: the evidence is the WIRE bytes (hdr / res / body, msgId = the request's), sha = the record's",
                  sha and sha == r1.get("evidenceSha256") == row.get("responseSha256") and "res" in ev and "hdr" in ev
                  and ev["hdr"].get("msgId") == (hit.get("body") or {}).get("hdr", {}).get("msgId"), f"{sha} {r1.get('evidenceSha256')}")
            check(f"{d}: ...and that sha is the sha of the EXACT bytes the stub answered",
                  sha and sha == hit.get("response_sha256"), f"{sha} {hit.get('response_sha256')}")
            ev1 = fetched_event(stack, cpA, code)
            ev2 = fetched_event(stack, cpB, tcode)
            check(f"{d}: the EXTERNAL_DATA_FETCHED landing detail states wireMapping {CODES[d]}@1; the twin's has no key",
                  ev1 is not None and ev1.get("wireMapping") == CODES[d] + "@1" and ev2 is not None and "wireMapping" not in ev2,
                  f"{msg(ev1)[:200]} || {msg(ev2)[:200]}")
        else:
            # origination keeps the hand-over's provenance only in its own columns, so read the hub's hand-over itself
            # (the person door origination calls), once per provider, after the landed checks above
            _, h1 = H.call(w.hub.cp, "POST", "/api/external-data/retrieve",
                           {"counterpartyRef": cpA["reference"], "domain": "GSTN", "providerCode": code}, actor="analyst.user")
            _, h2 = H.call(w.hub.cp, "POST", "/api/external-data/retrieve",
                           {"counterpartyRef": cpB["reference"], "domain": "GSTN", "providerCode": tcode}, actor="analyst.user")
            p1, p2 = (h1 or {}).get("provenance") or {}, (h2 or {}).get("provenance") or {}
            ev1 = fetched_event(stack, cpA, code)
            ev2 = fetched_event(stack, cpB, tcode)
            check(f"{d}: the hand-over provenance and EXTERNAL_DATA_FETCHED detail state wireMapping {CODES[d]}@1; the twin's have no key",
                  p1.get("wireMapping") == CODES[d] + "@1" and "wireMapping" not in p2 and p2
                  and ev1 is not None and ev1.get("wireMapping") == CODES[d] + "@1" and ev2 is not None and "wireMapping" not in ev2,
                  f"{msg(p1)[:200]} || {msg(p2)[:150]} || {msg(ev1)[:150]} || {msg(ev2)[:150]}")
    # hand-computed spot values (the shape module's fixture, read through the canonical connector)
    _, recs = H.call(cp_url, "GET", f"{XD}/counterparties/{cpA['id']}")
    dom = {x.get("domain"): (x.get("record") or {}) for x in (recs or {}).get("domains") or []}
    crilc = dom.get("CRILC", {}).get("data") or {}
    check("spot: CRILC S1 -> SMA-1 (and the summary's worst status is SMA-1)",
          (crilc.get("exposures") or [{}])[0].get("smaStatus") == "SMA-1"
          and (dom.get("CRILC", {}).get("summary") or {}).get("worstSmaStatus") == "SMA-1", msg(crilc)[:200])
    mca = dom.get("MCA", {}).get("data") or {}
    check("spot: MCA dd-MM-yyyy -> ISO (incorporated 2011-04-01; a director ceased 2025-06-30)",
          (mca.get("company") or {}).get("dateOfIncorporation") == "2011-04-01"
          and ((mca.get("company") or {}).get("directors") or [{}, {}])[1].get("ceasedOn") == "2025-06-30", msg(mca)[:200])
    check("spot: amounts equal the fixture's (charge 300000000, paid-up 320000000), never scaled",
          ((mca.get("charges") or [{}])[0].get("amount")) == 300000000
          and (mca.get("company") or {}).get("paidUpCapital") == 320000000, msg(mca.get("charges"))[:200])
    cib = dom.get("CIBIL", {})
    check("spot: bureau SM1 -> SMA-1, CC -> Cash credit, Y/N flags -> booleans, outstanding per currency",
          ((cib.get("data") or {}).get("facilities") or [{}, {}])[1].get("assetClassification") == "SMA-1"
          and ((cib.get("data") or {}).get("facilities") or [{}, {}])[1].get("facilityType") == "Cash credit"
          and (cib.get("data") or {}).get("wilfulDefaulter") is False
          and ((cib.get("summary") or {}).get("outstanding") or {}).get("INR") == 350000000, msg(cib.get("summary"))[:200])

    print("\n-- 6b. sparse answers: an optional number or flag left out is ABSENT, never 0 / false --")
    for d in ("MCA", "CIBIL", "CRILC", "GSTN"):
        code, prefix = mapped[d]
        tcode, tprefix = twins[d]
        ref = f"SYN-SP-{d}-{uuid.uuid4().hex[:6]}"
        stub.set(prefix, mode="sparse", reference=ref)
        stub.set(tprefix, mode="sparse", reference=ref)
        if d == "GSTN":
            s1, b1 = w.ofetch(cpA["reference"], code)
            s2, b2 = w.ofetch(cpB["reference"], tcode)
        else:
            s1, b1 = w.fetch(cpA["id"], d, code)
            s2, b2 = w.fetch(cpB["id"], d, tcode)
        r1, r2 = (b1 or {}).get("record") or {}, (b2 or {}).get("record") or {}
        want = WS.expected_sparse(SHAPE_OF[d])
        if d == "GSTN":
            want = gstn_as_stored(want)
        check(f"{d} sparse: mapped data == twin data == the hand-written sparse expectation",
              s1 == 200 and s2 == 200 and r1.get("data") == r2.get("data")
              and strip_amounts(r1.get("data")) == strip_amounts(want), f"{s1} {s2} {msg(r1.get('data'))[:300]}")
        data = r1.get("data") or {}
        absent = []
        for path, key in WS.EXPECTED_SPARSE_ABSENT[SHAPE_OF[d]]:
            try:
                o = data
                for k in path:
                    o = o[k]
                if key in o:
                    absent.append(f"{'/'.join(map(str, path))}/{key}={o[key]!r}")
            except (KeyError, IndexError, TypeError):
                absent.append(f"{path} missing")
        check(f"{d} sparse: every left-out key is ABSENT from the landed data (never 0 / false): "
              + ", ".join(k for _, k in WS.EXPECTED_SPARSE_ABSENT[SHAPE_OF[d]]), not absent, str(absent))
        stub.set(prefix, mode="ok")
        stub.set(tprefix, mode="ok")


    print("\n-- 7. NO_RECORD: a wire no-hit is a stated absence; an HTTP 404 stops the chain --")
    code, prefix = mapped["CRILC"]
    tcode, tprefix = twins["CRILC"]
    stub.set(prefix, mode="no_record", reference=f"SYN-NR-{uuid.uuid4().hex[:6]}")
    s, b = w.fetch(cpC["id"], "CRILC", code)
    nr = (b or {}).get("record") or {}
    check("res.cd 04 lands NO_RECORD (STATED), a fact", s == 200 and b.get("outcome") == "LANDED"
          and nr.get("resultStatus") == "NO_RECORD" and b.get("state") == "STATED", f"{s} {msg(b)[:300]}")
    D3.Hub.route(w.hub, "CRILC", [code, tcode])
    stub.set(prefix, mode="notfound")
    t0 = len(stub.hits(tprefix))
    s, b = w.fetch(cpC["id"], "CRILC")
    att = [(a.get("providerCode"), a.get("outcome")) for a in (b or {}).get("attempts") or []]
    check("HTTP 404 is REJECTED_BY_PROVIDER, NOT_STATED — never NO_RECORD", s == 200 and b.get("state") == "NOT_STATED"
          and b.get("outcome") == "REJECTED_BY_PROVIDER" and att == [(code, "REJECTED")], f"{s} {msg(b)[:300]}")
    check("...and the chain stops: the canonical twin next in the order got nothing", len(stub.hits(tprefix)) == t0, "")
    stub.set(prefix, mode="ok")

    print("\n-- 8. unusable 200s: INVALID_RESPONSE (metered), a field path and the mapping, never a value, fallback --")
    paths = {"wire_error": "res.cd", "unknown_code": None, "wire_v2": "hdr.ver", "wrong_request": "hdr.msgId",
             "unit_scaled": "body.unit", "bad_date": "res.asOn", "no_ref": "res.ref"}
    unknown_at = {"MCA": "body.co.st", "CIBIL": "body.acc[1].ac", "CRILC": "body.exp[0].sma", "GSTN": "body.rtn[0].typ"}
    paths["no_record_no_ref"] = "res.ref"
    # every closed-table code the mapping reads with required=true, LEFT OUT (round 3, N2): hand-written paths, one
    # case per code (mode absent_code = entry 0, absent_code:1 = entry 1 of the shape module's ABSENT_CODES_AT)
    absent_at = {("MCA", "absent_code"): "body.co.st", ("MCA", "absent_code:1"): "body.chg[0].st",
                 ("CIBIL", "absent_code"): "body.acc[1].ac", ("CIBIL", "absent_code:1"): "body.acc[0].typ",
                 ("CRILC", "absent_code"): "body.exp[0].sma", ("CRILC", "absent_code:1"): "body.exp[1].ac"}
    cases = [("MCA", m) for m in paths] + [(d, "unknown_code") for d in ("CIBIL", "CRILC")] + list(absent_at)
    for d in ("MCA", "CIBIL", "CRILC"):
        D3.Hub.route(w.hub, d, [mapped[d][0], twins[d][0]])
    for i, (d, mode) in enumerate(cases):
        code, prefix = mapped[d]
        tcode, tprefix = twins[d]
        stub.set(prefix, mode=mode, reference=f"SYN-BAD-{i}-{uuid.uuid4().hex[:4]}")
        stub.set(tprefix, reference=f"SYN-FB-{i}-{uuid.uuid4().hex[:6]}")
        fb0 = len([e for e in H.audit(stack, "counterparty", "Counterparty", cpB["reference"])
                   if e.get("eventType") == "EXTERNAL_DATA_FALLBACK_USED"])
        s, b = w.fetch(cpB["id"], d)
        att = (b or {}).get("attempts") or []
        first = att[0] if att else {}
        m = str(first.get("message") or "")
        absent = mode.startswith("absent_code")
        path = (absent_at[(d, mode)] + " is required") if absent else (paths[mode] or unknown_at[d])
        values = [v for v in WS.fixture_values(SHAPE_OF[d]) if v in m]
        planted = WS.planted(SHAPE_OF[d], mode)
        unplanted = absent or mode in ("no_ref", "no_record_no_ref")   # these modes REMOVE a value
        if planted and planted in m:
            values.append(planted)
        check(f"{d} {mode}: INVALID_RESPONSE, metered", first.get("outcome") == "INVALID_RESPONSE" and first.get("metered") is True,
              msg(first)[:300])
        check(f"{d} {mode}: the message names {path} and {CODES[d]}", path in m and CODES[d] in m, m[:300])
        check(f"{d} {mode}: ...and quotes neither the value this mode planted ({'none: it removes one' if unplanted else 'stated'}) nor any fixture value",
              WS.TOKEN not in m and not values and (unplanted or planted), f"{values} {m[:200]}")
        fb1 = len([e for e in H.audit(stack, "counterparty", "Counterparty", cpB["reference"])
                   if e.get("eventType") == "EXTERNAL_DATA_FALLBACK_USED"])
        check(f"{d} {mode}: the canonical twin answers (fallbackUsed, EXTERNAL_DATA_FALLBACK_USED)",
              s == 200 and b.get("fallbackUsed") is True and b.get("providerCode") == tcode and len(att) == 2
              and att[1].get("outcome") in ("OK", "DUPLICATE") and fb1 == fb0 + 1, f"{s} {msg(b)[:300]}")
        if mode == "absent_code" and d == "CRILC":
            check("CRILC absent_code: no record landed reading worstSmaStatus STANDARD (the twin's SMA-1 stands)",
                  ((b.get("record") or {}).get("summary") or {}).get("worstSmaStatus") == "SMA-1", msg(b.get("record"))[:300])
        stub.set(prefix, mode="ok")
    # GSTN's unknown code, through origination (the hub's own GSTN connector check runs before the hand-over)
    code, prefix = mapped["GSTN"]
    tcode, tprefix = twins["GSTN"]
    D3.Hub.route(w.hub, "GSTN", [code, tcode])
    stub.set(prefix, mode="unknown_code")
    stub.set(tprefix, reference=f"SYN-FB-G-{uuid.uuid4().hex[:6]}")
    s, b = w.ofetch(cpB["reference"])
    gst_rows = w.calls(code)
    first = gst_rows[0] if gst_rows else {}
    check("GSTN unknown_code: INVALID_RESPONSE naming body.rtn[0].typ and the mapping, no token; the twin lands",
          s == 200 and first.get("outcome") == "INVALID_RESPONSE" and "body.rtn[0].typ" in str(first.get("message"))
          and CODES["GSTN"] in str(first.get("message")) and WS.TOKEN not in str(first.get("message"))
          and (b.get("record") or {}).get("providerCode") == tcode, f"{s} {msg(b)[:300]} {msg(first)[:200]}")
    stub.set(prefix, mode="absent_code")
    stub.set(tprefix, reference=f"SYN-FB-GA-{uuid.uuid4().hex[:6]}")
    n_rows = len(w.calls(code))
    s, b = w.ofetch(cpB["reference"])
    rows_now = w.calls(code)
    first = rows_now[0] if len(rows_now) > n_rows else {}
    check("GSTN absent_code: INVALID_RESPONSE, metered, naming body.rtn[0].typ is required and the mapping; the twin lands",
          s == 200 and first.get("outcome") == "INVALID_RESPONSE" and first.get("metered") is True
          and "body.rtn[0].typ is required" in str(first.get("message")) and CODES["GSTN"] in str(first.get("message"))
          and (b.get("record") or {}).get("providerCode") == tcode, f"{s} {msg(b)[:300]} {msg(first)[:200]}")
    stub.set(prefix, mode="absent_code:1")
    stub.set(tprefix, reference=f"SYN-FB-GS-{uuid.uuid4().hex[:6]}")
    n_rows = len(w.calls(code))
    s, b = w.ofetch(cpB["reference"])
    rows_now = w.calls(code)
    first = rows_now[0] if len(rows_now) > n_rows else {}
    m = str(first.get("message") or "")
    check("GSTN absent_code:1: INVALID_RESPONSE, metered, naming body.st is required and the mapping, no fixture "
          "value; the twin lands",
          s == 200 and first.get("outcome") == "INVALID_RESPONSE" and first.get("metered") is True
          and "body.st is required" in m and CODES["GSTN"] in m
          and not [v for v in WS.fixture_values(SHAPE_OF["GSTN"]) if v in m]
          and (b.get("record") or {}).get("providerCode") == tcode, f"{s} {msg(b)[:300]} {msg(first)[:200]}")
    stub.set(prefix, mode="ok")

    print("\n-- 9. evidence first: a quarantined wire answer is never translated --")
    code, prefix = mapped["MCA"]
    stub.set(prefix, mode="eicar", reference=f"SYN-EV-{uuid.uuid4().hex[:6]}")
    hist0 = H.call(cp_url, "GET", f"{XD}/counterparties/{cpC['id']}/history?domain=MCA")[1] or []
    s, b = w.fetch(cpC["id"], "MCA", code)
    hist1 = H.call(cp_url, "GET", f"{XD}/counterparties/{cpC['id']}/history?domain=MCA")[1] or []
    row = w.calls(code)[0]
    check("EVIDENCE_QUARANTINED: NOT_STATED, no record lands", s == 200 and b.get("state") == "NOT_STATED"
          and b.get("outcome") == "EVIDENCE_QUARANTINED" and len(hist1) == len(hist0), f"{s} {msg(b)[:300]}")
    check("...the row is EVIDENCE_QUARANTINED (stored, never read)", row.get("outcome") == "EVIDENCE_QUARANTINED"
          and row.get("evidenceStoredDocumentId"), msg(row)[:200])
    stub.set(prefix, mode="ok")

    print("\n-- 10. replay: the same res.ref is a DUPLICATE under the D3 key --")
    cpR = make_cp(stack, "Wire Replay Synthetic Pvt Ltd")
    snapshots[cpR["id"]] = D3.master_snapshot(stack, cpR["id"])
    ref = f"SYN-REPLAY-{uuid.uuid4().hex[:8]}"
    stub.set(prefix, reference=ref)
    s1, b1 = w.fetch(cpR["id"], "MCA", code)
    s2, b2 = w.fetch(cpR["id"], "MCA", code)
    k = ((b1 or {}).get("record") or {}).get("idempotencyKey")
    rows = [c for c in w.calls(code) if c.get("counterpartyRef") == cpR["reference"]]
    hist = H.call(cp_url, "GET", f"{XD}/counterparties/{cpR['id']}/history?domain=MCA")[1] or []
    check("the first lands, the second is a DUPLICATE (one record)", b1.get("outcome") == "LANDED"
          and b2.get("outcome") == "DUPLICATE" and len(hist) == 1, f"{b1.get('outcome')} {b2.get('outcome')} {len(hist)}")
    check(f"...the key is XDATA/MCA/{code}/<res.ref> (the provider's reference, not a sha)",
          k == f"XDATA/MCA/{code}/{ref}", str(k))
    shas = [c.get("responseSha256") for c in rows[:2]]
    ok_ev = True
    for c in rows[:2]:
        st, body = raw_get(cp_url, f"/api/documents/{c.get('evidenceStoredDocumentId')}")
        ok_ev = ok_ev and st == 200 and hashlib.sha256(body).hexdigest() == c.get("responseSha256")
    check("...both evidence documents are kept, each with its own wire bytes' sha (the bytes differ: msgId echoes each)",
          len(rows) >= 2 and shas[0] != shas[1] and ok_ev, f"{shas}")
    answered = {h.get("response_sha256") for h in stub.hits(prefix)}
    check("...each evidence sha is the sha of the EXACT bytes the stub answered", len(rows) >= 2
          and all(x in answered for x in shas), f"{shas}")

    print("\n-- 11. GSTN through origination --")
    st, app = H.call(orig, "POST", "/api/applications", {
        "counterpartyId": cpA["id"], "counterpartyRef": cpA["reference"], "counterpartyName": cpA["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 100000000,
        "currency": "INR", "tenorMonths": 60, "purpose": "wire mapping probe", "collateralType": "PROPERTY",
        "collateralValue": 80000000, "secured": True}, actor="rm.user")
    app_ref = (app or {}).get("reference")
    check("an application exists for the GSTN probe", st == 200 and app_ref, f"{st} {msg(app)[:200]}")

    def app_state():
        a = H.call(orig, "GET", f"/api/applications/{app_ref}/analysis")
        lk = H.call(orig, "GET", f"/api/applications/{app_ref}/locks")
        ap = H.call(orig, "GET", f"/api/applications/{app_ref}")
        return H.canon({"analysis": a, "locks": lk, "status": (ap[1] or {}).get("status")})
    before_app = app_state()
    code, prefix = mapped["GSTN"]
    stub.set(prefix, mode="ok", reference=f"SYN-GSTN-{uuid.uuid4().hex[:6]}")
    s, b = w.ofetch(cpA["reference"], code, app_ref)
    g = (b or {}).get("record") or {}
    periods = [r.get("period") for r in (g.get("data") or {}).get("returns") or []]
    row = next((c for c in w.calls(code) if c.get("landedIn") == "ORIGINATION" and c.get("outcome") == "OK"), {})
    check("GSTN lands in origination with yyyy-MM periods (MMyyyy translated)",
          s == 200 and b.get("outcome") == "LANDED" and periods == ["2026-10", "2026-09", "2026-08"], f"{s} {periods} {msg(b)[:200]}")
    st_ev, ev_bytes = raw_get(cp_url, f"/api/documents/{g.get('evidenceStoredDocumentId')}")
    check("...evidenceSha256 is the WIRE bytes' sha (the hub's stored evidence)",
          g.get("evidenceSha256") and g.get("evidenceSha256") == row.get("responseSha256")
          and st_ev == 200 and hashlib.sha256(ev_bytes).hexdigest() == g.get("evidenceSha256")
          and b'"hdr"' in ev_bytes, f"{g.get('evidenceSha256')} {row.get('responseSha256')}")
    check("...and the sha of the EXACT bytes the stub answered",
          g.get("evidenceSha256") == (stub.hits(prefix) or [{}])[-1].get("response_sha256"),
          f"{g.get('evidenceSha256')} {(stub.hits(prefix) or [{}])[-1].get('response_sha256')}")
    check("...the GSTN summary reads the translated 3B turnover (INR 78,500,000 over two periods)",
          ((g.get("summary") or {}).get("turnoverLatest12Periods") or {}).get("INR") == 78500000, msg(g.get("summary")))
    after_app = app_state()
    check("...the locks are read (200, decision-service is on this stack), before and after",
          '"locks":[200' in before_app and '"locks":[200' in after_app, first_diff(before_app, after_app))
    check("...the application's spread, locks and status are byte-identical", after_app == before_app,
          first_diff(before_app, after_app))

    print("\n-- 12. the read-time re-check: a stored mapping this release does not ship --")
    code, prefix = mapped["CIBIL"]
    # round 3 (u3e-ui-1): an approved, connected probe whose stored record states wireMapping "" — a blank is a mapping
    # this release does not ship, never the canonical contract (the WIRE_ prefix keeps §13's key-presence check exact)
    w.put("WIRE_E2E_BLANK", "MCA", "wireblank", SHAPE_OF["MCA"])
    stack.stop(keep_data=True)
    db = os.path.join(stack.data_dir, "config.db")
    con = sqlite3.connect(db)
    try:
        rows_db = con.execute("SELECT id, payload FROM master_records WHERE master_type = ? AND record_key = ? "
                              "AND status = 'ACTIVE'", ("EXTERNAL_DATA_PROVIDER", code)).fetchall()
        for rid, pl in rows_db:
            p = json.loads(pl)
            p["wireMapping"] = "SYNTH_DROPPED_WIRE_9"
            con.execute("UPDATE master_records SET payload = ? WHERE id = ?", (json.dumps(p), rid))
        blank_db = con.execute("SELECT id, payload FROM master_records WHERE master_type = ? AND record_key = ? "
                               "AND status = 'ACTIVE'", ("EXTERNAL_DATA_PROVIDER", "WIRE_E2E_BLANK")).fetchall()
        for rid, pl in blank_db:
            p = json.loads(pl)
            p["wireMapping"] = ""
            con.execute("UPDATE master_records SET payload = ? WHERE id = ?", (json.dumps(p), rid))
        con.commit()
    finally:
        con.close()
    check("the stored ACTIVE record now names a mapping this release does not ship", len(rows_db) == 1, str(len(rows_db)))
    stack.start()
    cfg, cp_url, orig = stack.url("config"), stack.url("counterparty"), stack.url("origination")
    w.cfg, w.cp, w.hub = cfg, cp_url, D3.Hub(stack, stub)
    n = len(stub.hits())
    s, b = w.fetch(cpA["id"], "CIBIL", code)
    check("the fetch is 409 EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN with nothing sent",
          s == 409 and "EXTERNAL_DATA_WIRE_MAPPING_UNKNOWN" in msg(b) and len(stub.hits()) == n, f"{s} {msg(b)[:300]}")
    row = w.calls(code)[0]
    check("...a NOT_APPROVED row stating the bare code, unmetered", row.get("outcome") == "NOT_APPROVED"
          and row.get("wireMapping") == "SYNTH_DROPPED_WIRE_9" and row.get("metered") is False, msg(row)[:300])
    v = w.hub.providers().get(code) or {}
    check("...the providers view keeps it listed with the blocker", v.get("callable") is False
          and "wire mapping SYNTH_DROPPED_WIRE_9 is not one this release ships" in (v.get("blockers") or []), msg(v.get("blockers")))
    vb = w.hub.providers().get("WIRE_E2E_BLANK") or {}
    check("a stored blank wireMapping: the view keeps the KEY with the value \"\" (never read as canonical), not callable",
          len(blank_db) == 1 and "wireMapping" in vb and vb.get("wireMapping") == "" and vb.get("callable") is False,
          f"{len(blank_db)} {msg(vb)[:300]}")
    check("...with the blocker naming the blank between two spaces (\"wire mapping  is not one this release ships\")",
          "wire mapping  is not one this release ships" in (vb.get("blockers") or []), msg(vb.get("blockers")))
    n = len(stub.hits())
    s, b = w.fetch(cpA["id"], "MCA", "WIRE_E2E_BLANK")
    check("...and a fetch naming it is refused with nothing sent", s >= 400 and len(stub.hits()) == n, f"{s} {msg(b)[:200]}")

    print("\n-- 13. canonical providers unchanged --")
    w.hub.put_provider("WIREC_E2E_STUBSHAPE", "MCA", "canonmca")
    w.probes.add("WIREC_E2E_STUBSHAPE")
    s, b = w.fetch(cpB["id"], "MCA", "WIREC_E2E_STUBSHAPE")
    hit = (stub.hits("canonmca") or [{}])[-1]
    req = hit.get("body") or {}
    check("a canonical provider lands as before", s == 200 and b.get("outcome") == "LANDED", f"{s} {msg(b)[:200]}")
    check("...its request keeps contract, requestId, domain, providerCode, licenceReference, requestedAt, subject, in order",
          list(req.keys()) == ["contract", "requestId", "domain", "providerCode", "licenceReference", "requestedAt", "subject"],
          str(list(req.keys())))
    check("...its subject keeps every non-null base key, in the D3 order",
          list((req.get("subject") or {}).keys()) == ["cpsReference", "legalName", "registrationNo", "cin", "pan", "gstin", "country"],
          str(list((req.get("subject") or {}).keys())))
    evc = fetched_event(stack, cpB, "WIREC_E2E_STUBSHAPE")
    check("...its EXTERNAL_DATA_FETCHED landing detail carries no wireMapping key",
          evc is not None and "wireMapping" not in evc, msg(evc)[:200])
    check("...its record and call views carry no wireMapping key",
          "wireMapping" not in ((b or {}).get("record") or {})
          and all("wireMapping" not in c for c in w.calls("WIREC_E2E_STUBSHAPE")), "")
    named = {c for c, p in w.hub.providers().items() if "wireMapping" in p}
    expect = {c for c in w.probes if c.startswith("WIRE_")} | set(REFS.values()) | REFS_II
    check("every provider view carries the wireMapping KEY exactly when its record names one (no null key on a canonical view)", named == expect,
          f"{sorted(named)} vs {sorted(expect)}")

    print("\n-- 14. nothing of record moves --")
    check("the counterparty master is byte-identical for every counterparty",
          all(D3.master_snapshot(stack, cid) == snap for cid, snap in snapshots.items()), "")
    check("an untouched counterparty's facts of record are unchanged in every domain",
          all(facts(stack, cpX, d) == f for d, f in x_facts.items()),
          "; ".join(f"{d} {first_diff(f, facts(stack, cpX, d))}" for d, f in x_facts.items() if facts(stack, cpX, d) != f))
    check("the fetched counterparty's other domains' facts of record are unchanged",
          all(facts(stack, cpA, d) == f for d, f in a_facts.items()), "")
    ai = [e for c in cps + [cpR] for e in H.audit(stack, "counterparty", "Counterparty", c["reference"])
          if e.get("actorType") == "AI"]
    check("no AI-actor audit event on any counterparty", ai == [], msg(ai)[:200])
    return w


def switch_off(w):
    """Every probe provider unapproved and unconnected, every probe order restored (always runs)."""
    for d in ("MCA", "CIBIL", "CRILC", "GSTN"):
        try:
            w.hub.route(d, ["STUB_" + d])
        except Exception as e:  # noqa: BLE001
            print(f"  (restore {d} routing: {e})")
    for code in sorted(w.probes):
        try:
            cur = (H.call(w.cfg, "GET", f"/api/masters/EXTERNAL_DATA_PROVIDER/{code}")[1] or {}).get("payload") or {}
            if cur:
                off = dict(cur, approved=False, baseUrl="", host="")
                if off.get("wireMapping") not in CODES.values():   # section 12's planted, unshipped code is dropped
                    off.pop("wireMapping", None)
                D3.govern(w.cfg, "EXTERNAL_DATA_PROVIDER", code, off)
        except Exception as e:  # noqa: BLE001
            print(f"  (switch off {code}: {e})")
    prov = w.hub.providers()
    check("finally: every probe provider is unapproved and unconnected, every probe order restored",
          all(prov.get(c, {}).get("approved") is False and prov.get(c, {}).get("connected") is False for c in w.probes)
          and all(r["order"][0]["providerCode"] == "STUB_" + r["domain"]
                  for r in (H.call(w.cp, "GET", f"{XD}/routing")[1] or []) if r.get("domain") in ("MCA", "CIBIL", "CRILC", "GSTN")),
          "")


def config_down(stack, stub, w):
    print("\n-- 15. config-service down: nothing is sent --")
    # a LIVE control first: the mapped probe approved and connected again, and seen to send while config is up — so
    # "nothing sent" below is the strict registry read refusing, not an unconnected provider
    code, prefix = w.mapped("MCA")
    stub.set(prefix, mode="ok", reference=f"SYN-CFGDOWN-{uuid.uuid4().hex[:6]}")
    n0 = len(stub.hits(prefix))
    s0, b0 = w.fetch(w._cpA["id"], "MCA", code)
    check("control: with config up, the approved mapped provider sends and lands",
          s0 == 200 and len(stub.hits(prefix)) == n0 + 1, f"{s0} {msg(b0)[:200]}")
    n = len(stub.hits())
    for svc, proc in stack.procs:
        if svc == "config":
            proc.terminate()
            proc.wait(timeout=30)
    time.sleep(1.0)
    s, b = w.fetch(w._cpA["id"], "MCA", "WIRE_E2E_MCA")
    check("an APPROVED, connected mapped fetch is refused 502 (the strict registry read) with nothing sent",
          s == 502 and len(stub.hits()) == n, f"{s} {msg(b)[:200]}")
    # the store is discarded with the stack: the probe re-approved for this control is never left on a shared stack


# ---------------------------------------------------------------- 16. rows present (V109.500 over a populated floor)

def _flyway(db):
    con = sqlite3.connect(db)
    try:
        return {r[0]: r[1] for r in con.execute("SELECT version, success FROM flyway_schema_history") if r[0]}
    finally:
        con.close()


def _cols(db, table):
    con = sqlite3.connect(db)
    try:
        return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    finally:
        con.close()


def _rows(db, table, cols):
    con = sqlite3.connect(db)
    try:
        q = ", ".join(f'"{c}"' for c in cols)
        return con.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
    finally:
        con.close()


def _boot(scratch, datadir, label, target=None):
    port, dead = H.free_port(), H.free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("HELIX_") and not k.endswith("_SERVICE_URL") and k != "SERVER_PORT"}
    env.update({"SERVER_PORT": str(port), "HELIX_DATA_DIR": datadir, "HELIX_LLM_PROVIDER": "none"})
    for var in H.URL_ENV.values():
        env[var] = f"http://127.0.0.1:{dead}"
    args = ["java", "-Xmx384m", "-XX:+UseSerialGC", "-jar",
            os.path.join(ROOT, "counterparty-service", "target", "counterparty-service.jar")]
    if target:
        args.append(f"--spring.flyway.target={target}")
    lf = open(os.path.join(scratch, f"counterparty-{label}.log"), "w")
    p = subprocess.Popen(args, stdout=lf, stderr=subprocess.STDOUT, cwd=scratch, env=env)
    up = False
    deadline = time.time() + 240
    while time.time() < deadline and p.poll() is None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/actuator/health", timeout=3) as r:
                if r.status == 200:
                    up = True
                    break
        except Exception:
            time.sleep(1.5)
    return p, lf, port, up


def _stop(p, lf):
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=60)
        except Exception:
            p.kill()
    lf.close()


def rows_present(live_db):
    print(f"\n-- 16. rows present: V{HEAD} over a populated floor store (V{FLOOR}) --")
    scratch = tempfile.mkdtemp(prefix="helix-u3e-rows-")
    datadir = os.path.join(scratch, "data")
    os.makedirs(datadir)
    db = os.path.join(datadir, "counterparty.db")
    try:
        p, lf, _, _ = _boot(scratch, datadir, "floor", target=FLOOR)
        _stop(p, lf)
        hist = _flyway(db) if os.path.exists(db) else {}
        built = hist and max(hist, key=lambda v: tuple(int(x) for x in v.split("."))) == FLOOR
        check(f"a private counterparty store is built with its schema held at V{FLOOR}", bool(built), str(sorted(hist)[-3:]))
        if not built:
            return
        floor_cols = {}
        before = {}
        src = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        con = sqlite3.connect(db)
        try:
            for table in ("external_data_calls", "external_data_records"):
                fc = _cols(db, table)
                floor_cols[table] = fc
                check(f"at V{FLOOR} {table} has no wire_mapping column", "wire_mapping" not in fc, str(fc))
                live_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                common = [c for c in fc if c in live_cols]
                q = ", ".join(f'"{c}"' for c in common)
                data = src.execute(f"SELECT {q} FROM {table} ORDER BY rowid").fetchall()
                con.executemany(f"INSERT INTO {table} ({q}) VALUES ({', '.join('?' for _ in common)})", data)
            con.commit()
        finally:
            src.close()
            con.close()
        for table, fc in floor_cols.items():
            before[table] = _rows(db, table, fc)
            check(f"the floor store is POPULATED ({len(before[table])} {table} row(s) copied from this suite's store)",
                  len(before[table]) > 0, str(len(before[table])))
        p, lf, port, up = _boot(scratch, datadir, "head")
        try:
            check("the populated store boots at the head", up, scratch)
            if not up:
                return
            check(f"V{HEAD} is in the Flyway history, applied successfully", _flyway(db).get(HEAD) == 1, "")
            for table, fc in floor_cols.items():
                check(f"{table}.wire_mapping exists after V{HEAD}", "wire_mapping" in _cols(db, table), "")
                check(f"{table}: every row keeps every floor column byte-identical ({len(before[table])} rows)",
                      _rows(db, table, fc) == before[table], "")
                nulls = _rows(db, table, ["wire_mapping"])
                check(f"{table}: wire_mapping is NULL on every copied row (never a default)",
                      all(r[0] is None for r in nulls), str(nulls[:3]))
            st, calls = H.call(f"http://127.0.0.1:{port}", "GET", f"{XD}/calls")
            check("a copied call reads through the API with no wireMapping key (null is left out)",
                  st == 200 and calls and all("wireMapping" not in c for c in calls), f"{st} {msg(calls)[:200]}")
        finally:
            _stop(p, lf)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def main():
    print("== e2e_india_adapters_1: U3 lane e — provider wire mappings behind the external data hub ==")
    stub = XS.Stub()
    per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"},
           "origination": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
    stack = H.Stack(["counterparty", "origination", "decision"], {}, "india-adapters-" + uuid.uuid4().hex[:4], per_service_env=per)
    w = None
    try:
        stack.start()
        cps = [make_cp(stack, "Wire Alpha Synthetic Pvt Ltd"), make_cp(stack, "Wire Beta Synthetic Pvt Ltd"),
               make_cp(stack, "Wire Gamma Synthetic Pvt Ltd"),
               make_cp(stack, "Wire PAN Only Synthetic Pvt Ltd", cin=False, reg=False, gstin=False),
               make_cp(stack, "Wire Control Synthetic Pvt Ltd")]
        try:
            w = run(stack, stub, cps)
        finally:
            if w is None:
                w = Wire(stack, stub)
                w.probes |= {f"WIRE_E2E_{d}" for d in CODES} | {f"WIREC_E2E_{d}" for d in CODES}
            switch_off(w)
        w._cpA = cps[0]
        config_down(stack, stub, w)
        stack.stop(keep_data=True)
        rows_present(os.path.join(stack.data_dir, "counterparty.db"))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        shutil.rmtree(stack.data_dir, ignore_errors=True)
        stub.stop()
    print(f"\n== e2e_india_adapters_1: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
