#!/usr/bin/env python3
"""
U2 lane d: PAN verification (PAN_VERIFY) and the Central KYC Records Registry search (CKYC) as CONFIGURATION — the
IN-RBI identity-domains overlay (config/jurisdiction-packs/IN-RBI/identity-domains/manifest.json), applied only
through scripts/apply_overlay.py by a maker and a DIFFERENT checker.

SELF-CONTAINED: a private stack (config, counterparty, origination, limit, gateway; limit answers the overlay tool's
principal read) on OS-assigned ports over its own temp HELIX_DATA_DIR, every *_SERVICE_URL pinned
(`_ai_safety_harness.Stack`), the DATA egress list loopback only, and the contract stub scripts/external_data_stub.py
on an OS-assigned port. No real provider is reachable.

What is asserted:
  static   the manifest validates; every provider unapproved and unconnected; both domains IN-RBI only and
           illustrative; the facts are the closed minimal sets; no fact or identifier names a name, a date of birth,
           Aadhaar, an address, a photo, a relative, a contact detail or a gender.
  before   the panNumber pattern is the identity policy's PAN pattern and a field PII masking already masks;
           --check 3; PAN_VERIFY is an unknown domain (400) and nothing is sent; --plan queues nothing.
  apply    the checker run as the maker is refused (exit 1) before any approval; an AI_AGENT actor is refused before any
           write; alternating maker / checker runs end at --check 0 with every record ACTIVE and equal to the manifest;
           a further maker run submits nothing.
  refusals on an IN-RBI party: each domain 409 EXTERNAL_DATA_PROVIDER_NOT_APPROVED with a NOT_APPROVED call row and
           an EXTERNAL_DATA_PROVIDER_REFUSED audit event; a mis-shaped PAN 400 never echoed; an undeclared identifier
           400; an AI agent 403; no X-Actor 400. On an AE-CBUAE party holding a PAN: 409 OUT_OF_SCOPE. The stub
           received nothing. The IN-RBI panel lists both domains NOT_STATED, the AE-CBUAE panel neither.
  unchanged the counterparty master of both parties, the eight D3 stubs, the BH domains, the identity policy and the
           pack canon (every IN-RBI / AE-CBUAE rule-pack version).
  Tier 2(a) a suite-only approved provider on the stub: a fetch lands typed, an optional fact absent; a required fact
           missing reads NOT_STATED; a request-entered PAN is recorded REQUEST and masked, never in clear.
  Tier 3(b) the identity policy maps PAN to PAN_VERIFY by a master-patch through the tool; an IN-RBI person with a PAN
           goes PENDING_REVIEW naming the suite provider, the requester's verify 403, a second person verifies; the
           policy is restored by maker-checker and read back equal.

Run:  python3 scripts/e2e_pan_ckyc_domains.py           (needs: mvn -DskipTests clean package)
      python3 scripts/e2e_pan_ckyc_domains.py --static  (the static checks only)
"""
import copy
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import e2e_connector_hub as D3  # noqa: E402  (helpers only; importing it runs nothing)
import e2e_in_rbi_pack as P  # noqa: E402  (the pack canon; importing it runs nothing)
import external_data_stub as XS  # noqa: E402

ROOT = H.ROOT
MANIFEST = os.path.join(ROOT, "config", "jurisdiction-packs", "IN-RBI", "identity-domains", "manifest.json")
TOOL = os.path.join(ROOT, "scripts", "apply_overlay.py")
XD = "/api/external-data"
DOMAINS = ("PAN_VERIFY", "CKYC")
FACTS = {"PAN_VERIFY": {"matchResult", "panStatus"}, "CKYC": {"recordStatus", "lastUpdatedOn"}}
REQUIRED = {"PAN_VERIFY": {"matchResult"}, "CKYC": {"recordStatus"}}
FORBIDDEN = ("name", "birth", "dob", "aadhaar", "uid", "address", "photo", "father", "mobile", "email", "gender")
D3_STUBS = ["STUB_" + d for d in ("MCA", "CIBIL", "CRILC", "GSTN", "AA", "LITIGATION", "RATING", "NEWS")]
BH_DOMAINS = ("BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC")
SUITE_PROV = "SUITE_PAN_A"

R = P.R  # one Results for both modules' checks
check = R.check

XS.EXTRA["pan_verify"] = lambda subject, mode: (
    {"verification": {"panStatus": "VALID"}} if mode == "adverse" else {"verification": {"result": "MATCH"}})
XS.EXTRA["ckyc"] = lambda subject, mode: {"record": {"status": "FOUND"}}


def msg(b):
    return (b or {}).get("message") or json.dumps(b)[:300] if isinstance(b, dict) else str(b)


def steps_of(m, kind, typ=None):
    return [s for s in m["steps"] if s["kind"] == kind and (typ is None or s.get("type") == typ)]


def random_pan(entity="P"):
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return ("".join(random.choice(letters) for _ in range(3)) + entity + random.choice(letters)
            + f"{random.randint(0, 9999):04d}" + random.choice(letters))


# ---------------------------------------------------------------- static

def static_checks(m):
    rc, out = P.tool("--validate", MANIFEST)
    check("static: apply_overlay --validate exits 0 on the identity-domains manifest", rc == 0, out[-300:])
    check("static: the manifest's contract, name and illustrative flag",
          m.get("contract") == "helix.overlay/1" and m.get("name") == "in-rbi-identity-domains"
          and m.get("illustrative") is True, json.dumps({k: m.get(k) for k in ("contract", "name", "illustrative")}))
    order = [s["id"] for s in m["steps"]]
    check("static: the step order (domains, approve, providers after it, approve, routing after it, approve)",
          order == ["pan-domain", "ckyc-domain", "approve-domains", "pan-provider", "ckyc-provider",
                    "approve-providers", "pan-routing", "ckyc-routing", "approve-routing"]
          and all(s.get("after") == ["approve-domains"] for s in m["steps"] if s["kind"] == "master" and s["id"].endswith("-provider"))
          and all(s.get("after") == ["approve-providers"] for s in m["steps"] if s["kind"] == "master" and s["id"].endswith("-routing")), str(order))
    provs = steps_of(m, "master", "EXTERNAL_DATA_PROVIDER")
    check("static: every provider is approved false with baseUrl, host, licence and coverage empty",
          len(provs) == 2 and all(s["payload"].get("approved") is False and s["payload"].get("baseUrl") == ""
                                  and s["payload"].get("host") == "" and s["payload"].get("licenceReference") == ""
                                  and s["payload"].get("coverage") == "" and s["payload"].get("illustrative") is True
                                  for s in provs),
          json.dumps([(s["recordKey"], s["payload"].get("approved"), s["payload"].get("baseUrl")) for s in provs]))
    check("static: no provider names a host or vendor (a contract stub, not a licensed provider)",
          all("not a licensed provider" in s["payload"]["providerName"] and "://" not in json.dumps(s["payload"])
              for s in provs), "")
    doms = {s["recordKey"]: s for s in steps_of(m, "master", "EXTERNAL_DATA_DOMAIN")}
    check("static: the two domains, global records, each jurisdictions ['IN-RBI'] and illustrative",
          set(doms) == set(DOMAINS) and all("jurisdiction" not in s and s["payload"].get("jurisdictions") == ["IN-RBI"]
                                            and s["payload"].get("illustrative") is True for s in doms.values()),
          json.dumps({k: (s.get("jurisdiction"), s["payload"].get("jurisdictions")) for k, s in doms.items()}))
    check("static: the fact keys are the closed minimal sets, required as stated",
          all({f["key"] for f in doms[d]["payload"]["facts"]} == FACTS[d]
              and {f["key"] for f in doms[d]["payload"]["facts"] if f.get("required")} == REQUIRED[d]
              for d in DOMAINS if d in doms), json.dumps({d: [f["key"] for f in doms[d]["payload"]["facts"]]
                                                          for d in doms}))
    words = []
    for d, s in doms.items():
        for f in s["payload"].get("facts") or []:
            words += [f.get("key", ""), f.get("path", ""), f.get("label", "")]
        for t in s["payload"].get("identifierTypes") or []:
            words += [t.get("key", ""), t.get("label", "")]
    hits = sorted({w for w in words for bad in FORBIDDEN if bad in w.lower()})
    check("static: no fact or identifier key, path or label names a name, a date of birth, Aadhaar, an address, a "
          "photo, a relative, a contact detail or a gender", not hits, str(hits))
    routes = steps_of(m, "master", "EXTERNAL_DATA_ROUTING")
    check("static: each routing record names only its stub",
          {s["recordKey"]: s["payload"].get("order") for s in routes}
          == {"PAN_VERIFY": ["STUB_PAN_VERIFY"], "CKYC": ["STUB_CKYC"]}, "")
    return doms


# ---------------------------------------------------------------- live helpers

class Ctx:
    pass


def masters(path):
    st, b = H.call(Ctx.gw, "GET", "/config/api/masters" + path, actor="config.admin")
    return b if st == 200 else None


def payload_of(typ, key):
    return (masters(f"/{typ}/{key}") or {}).get("payload")


def pending():
    q = masters("/queue/pending")
    if not isinstance(q, list):
        raise RuntimeError("the pending queue could not be read")
    return H.canon(sorted((r.get("masterType"), r.get("recordKey"), r.get("id")) for r in q))


def run_tool(*args, receipt=None, manifest=MANIFEST):
    extra = ["--receipt", receipt] if receipt else []
    return P.tool(*args, *extra, manifest=manifest, gw=Ctx.gw)


def snapshot(cps):
    bh = {k: payload_of("EXTERNAL_DATA_DOMAIN", k) for k in BH_DOMAINS}
    if not all(bh.values()):
        raise RuntimeError(f"a BH domain could not be read: {[k for k, v in bh.items() if not v]}")
    out = {"cp": {c["id"]: D3.master_snapshot(Ctx.stack, c["id"]) for c in cps},
           "d3": {k: H.canon(payload_of("EXTERNAL_DATA_PROVIDER", k)) for k in D3_STUBS},
           "bh": {k: H.canon(v) for k, v in bh.items()},
           "policy": H.canon(payload_of("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT")),
           "packs": P.canon(P.Live(Ctx.gw), Ctx.types)}
    return out


def make_ae_cp(name):
    sfx = uuid.uuid4().hex[:6].upper()
    digits = str(int(sfx, 16) % 1_000_000).zfill(6)
    pan = "AABC" + chr(65 + int(digits[0])) + digits[1:5] + "C"
    body = {"legalName": name, "legalForm": "PRIVATE_LTD", "registrationNo": f"U27100MH2009PTC{digits}",
            "jurisdiction": "AE-CBUAE", "segment": "MID_CORPORATE", "sector": "STEEL", "country": "IN",
            "presentationCurrency": "INR", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False,
            "cin": f"U27100MH2009PTC{digits}", "pan": pan, "gstin": D3.gstin_for(pan)}
    st, r = H.call(Ctx.stack.url("counterparty"), "POST", "/api/counterparties", body, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"create AE-CBUAE counterparty: {st} {r}")
    return r


def audit_count(event, ref):
    st, b = H.call(Ctx.cp, "GET", f"/api/audit?eventType={event}&subjectId={H.q(ref)}&limit=500", actor="config.admin")
    return len(b) if st == 200 and isinstance(b, list) else -1


# ---------------------------------------------------------------- the suite

def run(stack, stub, m, doms):
    Ctx.stack, Ctx.gw, Ctx.cfg, Ctx.cp = stack, stack.url("gateway"), stack.url("config"), stack.url("counterparty")
    Ctx.types = sorted({t for _, t in P.seeded_set()})
    hub = D3.Hub(stack, stub)
    work = tempfile.mkdtemp(prefix="pan-ckyc-")
    rec = os.path.join(work, "receipt.json")
    state = {}
    try:
        D3.seed_actor(Ctx.cfg, "ai.domains.agent", "Domains agent (regression)", ["AI_AGENT", "CREDIT_ADMIN"])
        ar = masters("/ACTOR_ROLE/ai.domains.agent") or {}
        check("the AI_AGENT holder is an ACTIVE ACTOR_ROLE record (so its refusals are the autonomy rule)",
              ar.get("status") == "ACTIVE" and "AI_AGENT" in (ar.get("payload") or {}).get("roles", []), str(ar)[:200])
        cp_in = D3.make_cp(stack, "Pan Ckyc India Steel Pvt Ltd")
        cp_ae = make_ae_cp("Pan Ckyc Gulf Alloys LLC")
        before = snapshot([cp_in, cp_ae])
        check("the snapshot reads are real (both parties' masters hold their PAN)",
              all(json.loads(before["cp"][c["id"]]).get("pan") == c["pan"] for c in (cp_in, cp_ae)), "")

        print("\n-- before the apply --")
        idp = payload_of("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT") or {}
        pan_type = next((t for t in idp.get("idTypes") or [] if t.get("code") == "PAN"), {})
        state["policy"] = copy.deepcopy(idp)
        pat = {d: (doms[d]["payload"]["identifierTypes"][0]).get("pattern") for d in DOMAINS}
        check("the panNumber pattern equals the live identity policy's PAN pattern, character for character",
              pan_type.get("pattern") and all(p == pan_type["pattern"] for p in pat.values()),
              f"{pat} vs {pan_type.get('pattern')}")
        pii = payload_of("PII_MASKING_POLICY", "DEFAULT") or {}
        pan_mask = next((i for i in pii.get("identifiers") or [] if i.get("kind") == "PAN"), {})
        check("panNumber is a field the live PII_MASKING_POLICY already masks as a PAN",
              "panNumber" in (pan_mask.get("fields") or []), json.dumps(pan_mask))
        rc, out = run_tool("--check")
        check("--check exits 3 before the apply", rc == 3, out[-200:])
        rc, out = run_tool("--plan", "--stage", "production")
        ill = [st["id"] for st in steps_of(m, "master")]
        check("--plan --stage production is refused, naming every illustrative master step (the shipped file is for "
              "uat / evaluation; a bank copies it into its client overlay)",
              rc != 0 and "production refuses" in out and all(f"step {i}:" in out for i in ill)
              and "illustrative:true" in out, out[-400:])
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY")
        check("a PAN_VERIFY fetch before the apply is 400 EXTERNAL_DATA_DOMAIN_UNKNOWN and nothing is sent",
              s == 400 and "EXTERNAL_DATA_DOMAIN_UNKNOWN" in msg(b) and not stub.hits(), f"{s} {msg(b)[:200]}")
        q0 = pending()
        rc, out = run_tool("--plan", receipt=rec)
        check("--plan exits 0 and leaves the pending queue unchanged", rc == 0 and pending() == q0, out[-200:])

        print("\n-- the apply: maker and a different checker, alternating --")
        rc, out = run_tool("--role", "maker", "--actor", "ai.domains.agent", receipt=rec)
        check("an AI_AGENT actor is refused as an AI_AGENT principal before any write",
              rc != 0 and "is a AI_AGENT principal" in out and pending() == q0, out[-200:])
        rc, out = run_tool("--role", "maker", "--actor", "config.admin", receipt=rec)
        check("maker run 1 submits the two domains and waits on their approval",
              rc == 0 and pending() != q0 and payload_of("EXTERNAL_DATA_DOMAIN", "PAN_VERIFY") is None, out[-300:])
        q1 = pending()
        rc, out = run_tool("--role", "master-checker", "--actor", "config.admin", receipt=rec)
        check("the checker run as the maker is refused (exit 1) before any approval",
              rc == 1 and pending() == q1 and payload_of("EXTERNAL_DATA_DOMAIN", "PAN_VERIFY") is None, out[-300:])
        for i in range(6):
            rc_c, out = run_tool("--check")
            if rc_c == 0:
                break
            run_tool("--role", "master-checker", "--actor", "config.checker", receipt=rec)
            run_tool("--role", "maker", "--actor", "config.admin", receipt=rec)
        rc, out = run_tool("--check")
        check("the alternation ends with --check 0", rc == 0, out[-300:])
        wrong = [(s["type"], s["recordKey"]) for s in steps_of(m, "master")
                 if (masters(f"/{s['type']}/{s['recordKey']}") or {}).get("status") != "ACTIVE"
                 or H.canon(payload_of(s["type"], s["recordKey"])) != H.canon(s["payload"])]
        check("every record ACTIVE with exactly the manifest's payload", not wrong, str(wrong))
        q2 = pending()
        rc, out = run_tool("--role", "maker", "--actor", "config.admin", receipt=rec)
        check("a further maker run submits nothing", rc == 0 and pending() == q2, out[-200:])

        print("\n-- refusals: nothing is sent --")
        for d in DOMAINS:
            n_ev = audit_count("EXTERNAL_DATA_PROVIDER_REFUSED", cp_in["reference"])
            s, b = hub.fetch(cp_in["id"], d)
            rows = [c for c in hub.calls(counterpartyRef=cp_in["reference"]) if c.get("domain") == d]
            check(f"{d}: 409 EXTERNAL_DATA_PROVIDER_NOT_APPROVED, nothing sent",
                  s == 409 and "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" in msg(b) and not stub.hits(), f"{s} {msg(b)[:200]}")
            check(f"{d}: a NOT_APPROVED call-log row and an EXTERNAL_DATA_PROVIDER_REFUSED audit event",
                  any(c.get("outcome") == "NOT_APPROVED" for c in rows)
                  and audit_count("EXTERNAL_DATA_PROVIDER_REFUSED", cp_in["reference"]) == n_ev + 1,
                  json.dumps([c.get("outcome") for c in rows]))
        bad_pan = "ABCDE12345"
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY", {"identifiers": {"panNumber": bad_pan}})
        check("a mis-shaped panNumber is 400 EXTERNAL_DATA_IDENTIFIER_INVALID and the value is not in the body",
              s == 400 and "EXTERNAL_DATA_IDENTIFIER_INVALID" in msg(b) and bad_pan not in json.dumps(b),
              f"{s} {msg(b)[:200]}")
        s, b = hub.fetch(cp_in["id"], "CKYC", {"identifiers": {"passport": "X1234567"}})
        check("an undeclared identifier is 400 EXTERNAL_DATA_IDENTIFIER_UNKNOWN",
              s == 400 and "EXTERNAL_DATA_IDENTIFIER_UNKNOWN" in msg(b), f"{s} {msg(b)[:200]}")
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY", actor="ai.domains.agent")
        check("an AI agent is 403 by the autonomy rule (it resolves as an AI_AGENT principal), not the role check",
              s == 403 and "resolves as a AI_AGENT principal" in msg(b), f"{s} {msg(b)[:200]}")
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY", actor=None)
        check("no X-Actor is 400", s == 400, f"{s} {msg(b)[:200]}")
        for d in DOMAINS:
            s, b = hub.fetch(cp_ae["id"], d)
            check(f"{d} for an AE-CBUAE party holding a PAN: 409 EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE",
                  s == 409 and "OUT_OF_SCOPE" in msg(b), f"{s} {msg(b)[:200]}")
        check("the stub received nothing throughout", not stub.hits(), str(len(stub.hits())))
        pin, pae = hub.panel(cp_in["id"]), hub.panel(cp_ae["id"])
        check("the IN-RBI party's panel lists both domains NOT_STATED (never empty-clean)",
              all(hub.domain_of(pin, d).get("state") == "NOT_STATED" for d in DOMAINS),
              json.dumps([hub.domain_of(pin, d) for d in DOMAINS])[:400])
        check("the AE-CBUAE party's panel lists neither (and it is a real panel: it lists the D3 domains)",
              "MCA" in {d.get("domain") for d in pae.get("domains") or []}
              and not ({d.get("domain") for d in pae.get("domains") or []} & set(DOMAINS)),
              str([d.get("domain") for d in pae.get("domains") or []]))

        print("\n-- Tier 2(a): the positive landing case (a suite-only provider) --")
        state["provider"] = True
        hub.put_provider(SUITE_PROV, "PAN_VERIFY", "pana", coverage="PAN holders (test)", approved=False)
        state["routing"] = True
        hub.route("PAN_VERIFY", [SUITE_PROV])
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY")
        check("counterfactual: an UNAPPROVED provider that points at the stub is 409 NOT_APPROVED and the stub "
              "receives nothing", s == 409 and "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" in msg(b) and not stub.hits("pana"),
              f"{s} {msg(b)[:200]}")
        hub.put_provider(SUITE_PROV, "PAN_VERIFY", "pana", coverage="PAN holders (test)")
        s, b = hub.fetch(cp_ae["id"], "PAN_VERIFY")
        check("counterfactual: with an APPROVED, reachable provider the AE-CBUAE party is still 409 OUT_OF_SCOPE and "
              "the stub receives nothing", s == 409 and "OUT_OF_SCOPE" in msg(b) and not stub.hits("pana"),
              f"{s} {msg(b)[:200]}")
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY")
        r1 = (b or {}).get("record") or {}
        summ = r1.get("summary") or {}
        check("a fetch on the counterparty's PAN lands", s == 200 and b.get("outcome") == "LANDED"
              and b.get("state") == "STATED", f"{s} {msg(b)[:300]}")
        check("...matchResult typed TEXT, the optional panStatus absent (never 0, never '')",
              isinstance(summ.get("matchResult"), str) and summ.get("matchResult") == "MATCH" and "panStatus" not in summ, json.dumps(summ))
        sent = (stub.hits("pana") or [{}])[-1].get("body") or {}
        check("...the request carried the counterparty's own PAN",
              (sent.get("subject") or {}).get("pan") == cp_in["pan"], json.dumps(sent.get("subject"))[:300])
        stub.set("pana", mode="adverse")
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY", {"force": True})
        check("an answer missing the required matchResult reads NOT_STATED (nothing lands)",
              (b or {}).get("outcome") != "LANDED" and (b or {}).get("state") == "NOT_STATED", f"{s} {msg(b)[:300]}")
        stub.set("pana", mode="ok")
        other = random_pan("C")
        while other == cp_in["pan"]:
            other = random_pan("C")
        s, b = hub.fetch(cp_in["id"], "PAN_VERIFY", {"identifiers": {"panNumber": other}})
        r2 = (b or {}).get("record") or {}
        masked = "*******" + other[-3:]
        call2 = next((c for c in hub.calls(counterpartyRef=cp_in["reference"]) if c.get("recordId") == r2.get("id")), {})
        check("a request-entered PAN lands, recorded REQUEST and masked as seven '*' plus its last 3",
              s == 200 and r2.get("subjectSource") == "REQUEST" and r2.get("subjectMasked") == masked,
              json.dumps({k: r2.get(k) for k in ("subjectSource", "subjectMasked", "subjectIdentifierType")}))
        check("...and so does its call-log row (REQUEST, masked)",
              call2.get("subjectSource") == "REQUEST" and call2.get("subjectMasked") == masked, json.dumps(call2)[:300])
        st_r, rec_r = H.call(Ctx.cp, "GET", f"{XD}/records/{r2.get('id')}", actor="analyst.user")
        st_a, aud = H.call(Ctx.cp, "GET", f"/api/audit/subject?type=Counterparty&id={H.q(cp_in['reference'])}",
                           actor="config.admin")
        calls_now, panel_now = hub.calls(counterpartyRef=cp_in["reference"]), hub.panel(cp_in["id"])
        check("the leak reads are real: the record read is 200 and masked, the call log holds the masked row, the "
              "panel lists PAN_VERIFY, the audit-subject read is 200 and non-empty",
              st_r == 200 and (rec_r or {}).get("subjectMasked") == masked
              and any(c.get("subjectMasked") == masked for c in calls_now)
              and hub.domain_of(panel_now, "PAN_VERIFY") and st_a == 200 and aud, f"{st_r} {st_a}")
        reads = [json.dumps(b), json.dumps(calls_now), json.dumps(panel_now), json.dumps(rec_r), json.dumps(aud)]
        check("the clear entered PAN appears in no record, call, panel or audit-subject read",
              all(other not in t for t in reads), "")

        print("\n-- unchanged (taken before the identity policy is touched) --")
        after = snapshot([cp_in, cp_ae])
        for k, label in (("cp", "the counterparty master of both parties"), ("d3", "the eight STUB_<D3> providers"),
                         ("bh", "the BH domains' payloads"), ("policy", "INDIVIDUAL_IDENTITY_POLICY/DEFAULT"),
                         ("packs", "the pack canon (every IN-RBI / AE-CBUAE rule-pack version)")):
            check(f"unchanged: {label}", after[k] == before[k], k)
        check("unchanged: the eight STUB_<D3> providers are still unapproved with no endpoint",
              all((payload_of("EXTERNAL_DATA_PROVIDER", k) or {}).get("approved") is False
                  and (payload_of("EXTERNAL_DATA_PROVIDER", k) or {}).get("baseUrl") == "" for k in D3_STUBS), "")
        check("unchanged: the identity policy's onlineChecks still map only CPR",
              [c.get("idType") for c in (payload_of("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT") or {}).get("onlineChecks")
               or []] == ["CPR"], "")

        print("\n-- Tier 3(b): the PAN mapping, configuration only --")
        tier3b(stack, stub, cp_in, work, state)
    finally:
        cleanup(hub, state)
        shutil.rmtree(work, ignore_errors=True)


def tier3b(stack, stub, cp, work, state):
    mapping = {"idType": "PAN", "domain": "PAN_VERIFY", "identifierKey": "panNumber", "matchFact": "matchResult",
               "matchValues": ["MATCH"]}
    mf = os.path.join(work, "pan-mapping", "manifest.json")
    os.makedirs(os.path.dirname(mf))
    json.dump({"contract": "helix.overlay/1", "name": "suite-pan-mapping", "description": "e2e_pan_ckyc_domains",
               "illustrative": True,
               "steps": [{"id": "pan-mapping", "kind": "master-patch", "type": "INDIVIDUAL_IDENTITY_POLICY",
                          "recordKey": "DEFAULT", "ops": [{"op": "list-add", "path": "/onlineChecks", "value": mapping}],
                          "comment": "suite: PAN mapped to PAN_VERIFY"},
                         {"id": "approve-mapping", "kind": "master-approve"}]}, open(mf, "w"))
    rec = os.path.join(work, "pan-mapping-receipt.json")
    state["policy_changed"] = True
    run_tool("--role", "maker", "--actor", "config.admin", receipt=rec, manifest=mf)
    run_tool("--role", "master-checker", "--actor", "config.checker", receipt=rec, manifest=mf)
    rc, out = run_tool("--check", manifest=mf)
    check("the master-patch maps PAN to PAN_VERIFY (maker, then a different checker; --check 0)", rc == 0, out[-200:])
    cpu = stack.url("counterparty")
    pan = random_pan("P")
    dob = f"19{random.randint(50, 79)}-0{random.randint(1, 9)}-{random.randint(10, 28)}"
    st, person = H.call(cpu, "POST", "/api/individuals",
                        {"fullName": "Pan Holder " + uuid.uuid4().hex[:4], "idType": "PAN", "issuingCountry": "IN",
                         "nationalId": pan, "nationality": "IN", "dateOfBirth": dob}, actor="analyst.user")
    check("an IN-RBI person registered with a PAN", st == 200 and (person or {}).get("reference"), f"{st} {msg(person)}")
    if st != 200:
        return
    ref = person["reference"]
    st, b = H.call(cpu, "POST", f"/api/counterparties/{cp['id']}/individuals",
                   {"individualRef": ref, "role": "KEY_PERSON", "designation": "DIRECTOR"}, actor="analyst.user")
    check("...linked to the IN-RBI counterparty", st == 200, f"{st} {msg(b)}")
    n = len(stub.hits("pana"))
    st, c = H.call(cpu, "POST", f"/api/individuals/{ref}/idv/online", {"counterpartyId": cp["id"]}, actor="analyst.user")
    check("the online ID&V goes PENDING_REVIEW through PAN_VERIFY, naming the suite provider",
          st == 200 and c.get("status") == "PENDING_REVIEW" and c.get("domain") == "PAN_VERIFY"
          and c.get("providerCode") == SUITE_PROV and len(stub.hits("pana")) == n + 1, f"{st} {json.dumps(c)[:300]}")
    check("...the check is masked on its row (never the clear PAN)",
          pan not in json.dumps(c) and "*" in str((c or {}).get("subjectMasked")), str((c or {}).get("subjectMasked")))
    body = (stub.hits("pana") or [{}])[-1].get("body") or {}
    sent = json.dumps(body)
    y, mo, d = dob.split("-")
    dob_forms = {dob, f"{d}/{mo}/{y}", f"{d}-{mo}-{y}", f"{y}{mo}{d}", f"{d}{mo}{y}", f"{y}/{mo}/{d}"}

    def keys(o):
        if isinstance(o, dict):
            for k, v in o.items():
                yield str(k).lower()
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    bad_keys = [k for k in keys(body) if any(w in k for w in ("birth", "dob", "fullname", "aadhaar"))]
    check("...the stub received the PAN and no date of birth (any format), name or birth / Aadhaar key",
          pan in sent and not any(f in sent for f in dob_forms) and "pan holder" not in sent.lower()
          and not bad_keys, sent[:300] + str(bad_keys))
    if not (c or {}).get("id"):
        return
    st, b = H.call(cpu, "POST", f"/api/individuals/{ref}/idv/{c['id']}/verify", {"reason": "PAN seen"},
                   actor="analyst.user")
    check("the requester's verify is 403", st == 403, f"{st} {msg(b)}")
    st, b = H.call(cpu, "POST", f"/api/individuals/{ref}/idv/{c['id']}/verify", {"reason": "PAN seen"},
                   actor="compliance.officer")
    check("a second person verifies it", st == 200 and (b or {}).get("status") == "VERIFIED", f"{st} {msg(b)}")
    st_v1, v1 = H.call(cpu, "POST", f"/api/individuals/{ref}/idv/{c['id']}/verify", {"reason": "PAN seen"},
                       actor="analyst.user")
    check("...a further verify of the decided check (by its requester) is refused, and nothing changes",
          400 <= st_v1 < 500, f"{st_v1} {msg(v1)}")
    st_p, pers = H.call(cpu, "GET", f"/api/individuals/{ref}", actor="analyst.user")
    st_c, calls = H.call(cpu, "GET", f"{XD}/calls?counterpartyRef={H.q(cp['reference'])}", actor="analyst.user")
    st_a, aud = H.call(cpu, "GET", f"/api/audit/subject?type=Individual&id={H.q(ref)}", actor="config.admin")
    row = next((x for x in (calls or []) if isinstance(x, dict) and x.get("callUid") == c.get("callUid")), {})
    check("the leak reads are real: the person read 200, the call log holds this check's PAN_VERIFY row masked, the "
          "Individual trail 200 and non-empty",
          st_p == 200 and st_c == 200 and row.get("domain") == "PAN_VERIFY" and "*" in str(row.get("subjectMasked"))
          and st_a == 200 and bool(aud), f"{st_p} {st_c} {json.dumps(row)[:200]} {st_a} {len(aud or [])}")
    texts = [json.dumps(person), json.dumps(c), json.dumps(v1), json.dumps(b), json.dumps(pers), json.dumps(calls),
             json.dumps(aud)]
    leaked = [i for i, t in enumerate(texts) if pan in t]
    check("the clear PAN appears in none of: the registration, the check, both verify answers, the person read, the "
          "call log, the Individual trail", not leaked, str(leaked))

    def without_dob(o):  # a person holding individual-maintain is shown the date of birth (mayReadDateOfBirth)
        return {k: v for k, v in o.items() if k != "dateOfBirth"} if isinstance(o, dict) else o
    dob_texts = [json.dumps(without_dob(person)), json.dumps(c), json.dumps(v1), json.dumps(b),
                 json.dumps(without_dob(pers)), json.dumps(calls), json.dumps(aud)]
    leaked = [(i, f) for i, t in enumerate(dob_texts) for f in sorted(dob_forms) if f in t]
    check("the date of birth (any format) appears nowhere but the person view's own dateOfBirth field, shown to an "
          "individual-maintain holder: not in the check, either verify answer, the call log or the Individual trail",
          not leaked and (pers or {}).get("dateOfBirth") == dob, str(leaked))


def govern(typ, key, payload):
    st, rec = H.call(Ctx.cfg, "POST", f"/api/masters/{typ}", {"recordKey": key, "payload": payload}, actor="config.admin")
    if st != 200:
        return st
    return H.call(Ctx.cfg, "POST", f"/api/masters/records/{rec.get('id')}/approve", actor="config.checker")[0]


def cleanup(hub, state):
    if state.get("policy_changed") and state.get("policy") is not None:
        st = govern("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT", state["policy"])
        check("cleanup: the identity policy restored by maker-checker and equal to the payload taken at the start",
              st == 200 and H.canon(payload_of("INDIVIDUAL_IDENTITY_POLICY", "DEFAULT")) == H.canon(state["policy"]),
              str(st))
    if state.get("provider"):
        p = hub.provider(SUITE_PROV, "PAN_VERIFY", "pana", approved=False)
        p.update(baseUrl="", host="")
        st = govern("EXTERNAL_DATA_PROVIDER", SUITE_PROV, p)
        check(f"cleanup: {SUITE_PROV} unapproved and disconnected", st == 200, str(st))
    if state.get("routing"):
        st = govern("EXTERNAL_DATA_ROUTING", "PAN_VERIFY", {"order": ["STUB_PAN_VERIFY"], "illustrative": True})
        check("cleanup: the PAN_VERIFY routing restored to STUB_PAN_VERIFY", st == 200
              and payload_of("EXTERNAL_DATA_ROUTING", "PAN_VERIFY") == {"order": ["STUB_PAN_VERIFY"], "illustrative": True},
              str(st))


def main():
    print("== e2e_pan_ckyc_domains: PAN_VERIFY / CKYC as configuration (the IN-RBI identity-domains overlay) ==")
    m = P.load(MANIFEST)
    print("\n-- static --")
    doms = static_checks(m)
    if "--static" not in sys.argv[1:]:
        stub = XS.Stub()
        per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
        stack = H.Stack(["counterparty", "origination", "limit", "gateway"], {}, "pan-ckyc-" + uuid.uuid4().hex[:4],
                        per_service_env=per)
        try:
            stack.start()
            run(stack, stub, m, doms)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
        finally:
            stack.stop()
            stub.stop()
    print(f"\n== e2e_pan_ckyc_domains: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
