#!/usr/bin/env python3
"""
D3 — the external data connector hub (counterparty-service /api/external-data; origination-service for GSTN / AA).

SELF-CONTAINED: a private stack (config, counterparty, origination) on OS-assigned ports over its own temp
HELIX_DATA_DIR, every *_SERVICE_URL pinned (the Theme C `Stack` harness), and the multi-domain CONTRACT STUB
scripts/external_data_stub.py on an OS-assigned port — it never touches the shared stack. No real provider is
reachable or licensed here: every "provider" below is a path prefix on the stub. The DATA egress boot list of both
services is 127.0.0.1 only, so `localhost` is an UNLISTED host until a maker-checker LLM_EGRESS_ALLOWLIST record
approves it for the DATA channel.

What is asserted:
  1. the registry: the shipped providers are contract stubs, NOT approved and NOT connected; the payload gate refuses
     an unknown domain, an approved provider with no licence / coverage, an expired licence, a host that is not the
     endpoint's host or is a wildcard, a quota period other than DAY / MONTH, and a fallback order naming a provider of
     another domain or none at all (400); provider and routing records are maker-checker.
  2. refusals BEFORE any byte leaves, each logged and audited: no X-Actor 400; an AI agent 403; a role outside the
     fetch set 403; an unapproved provider 409 (EXTERNAL_DATA_PROVIDER_REFUSED); an approved provider whose host is not
     on the DATA egress allow-list 409 (DATA_EGRESS_REFUSED) — the stub receives nothing — until a second person
     approves the host for DATA.
  3. landing: the canonical Envelope -> Connector -> IngestionGuard path; provenance (provider, licence, fetched-at,
     the sha256 of the response bytes = the stored evidence's bytes, E1-scanned); the request hash = the bytes the
     provider received; a fresh record is served without a call; a forced re-fetch of the same provider record is a
     DUPLICATE (metered, not re-applied); a new record SUPERSEDES the old (kept); a provider fact that differs from the
     counterparty master is flagged, never applied (master byte-identical).
  4. every counterparty domain lands (MCA, CIBIL, CRILC, LITIGATION, RATING, NEWS); a stated absence is NO_RECORD (a
     fact), never confused with NOT_STATED (not asked / no answer).
  5. quota and cost: past quota 409 EXTERNAL_DATA_QUOTA_EXHAUSTED with nothing sent; the override needs a named person
     holding external-data-quota-override, with a reason; costs from each call's own unit cost, per currency, the
     total FX_UNAVAILABLE (null + warning) when two currencies are present.
  6. fallback in the governed order: an unavailable (503), unusable (not JSON) or timed-out provider falls back to the
     next (FALLBACK audited, the failed call not metered unless the provider answered 200); a 4xx refusal stops the
     chain; every provider down is SOURCE_UNAVAILABLE and the panel reads NOT_STATED — never an empty clean list.
  7. evidence integrity (E1): an answer carrying a malware signature is stored as evidence, QUARANTINED, and nothing of
     it lands.
  8. refresh monitoring: FRESH / STALE against each provider's refresh policy, by as-of date, both services.
  9. GSTN / AA land in origination-service (the hub calls, meters and keeps the evidence; origination maps and lands);
     AA only inside a registered live consent (a free-typed handle is 409, nothing sent); an idempotent replay; the
     counterparty panel and the freshness monitor show them.
 10. the registry unreadable (config-service down) refuses every fetch with nothing sent.

Run:  python3 scripts/e2e_connector_hub.py        (needs: mvn -DskipTests clean package)
"""
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import external_data_stub as XS  # noqa: E402
import _aa_consent_fixture as AAC  # noqa: E402

R = H.Results()
check = R.check
XD = "/api/external-data"


# ---------------------------------------------------------------- helpers

def raw_get(base, path, actor="credit.ops"):
    req = urllib.request.Request(base + path, method="GET")
    if actor:
        req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode()


def msg(b):
    return json.dumps(b) if not isinstance(b, str) else b


def gstin_for(pan, state="27", entity="1"):
    """A GSTIN with a valid check character (state + PAN + entity + Z + check)."""
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    body = f"{state}{pan}{entity}Z"
    total = 0
    for i, c in enumerate(body):
        p = chars.index(c) * (1 if i % 2 == 0 else 2)
        total += p // 36 + p % 36
    return body + chars[(36 - total % 36) % 36]


def submit_master(cfg, mtype, key, payload, maker="config.admin"):
    return H.call(cfg, "POST", f"/api/masters/{mtype}", {"recordKey": key, "payload": payload}, actor=maker)


def approve(cfg, rec, checker="config.checker"):
    return H.call(cfg, "POST", f"/api/masters/records/{(rec or {}).get('id')}/approve", actor=checker)


def govern(cfg, mtype, key, payload):
    s, rec = submit_master(cfg, mtype, key, payload)
    if s != 200:
        raise RuntimeError(f"submit {mtype}/{key}: {s} {rec}")
    s, a = approve(cfg, rec)
    if s != 200:
        raise RuntimeError(f"approve {mtype}/{key}: {s} {a}")
    return a


def seed_actor(cfg, key, display, roles, kind=None):
    p = {"displayName": display, "roles": roles}
    if kind:
        p["principalKind"] = kind
    govern(cfg, "ACTOR_ROLE", key, p)


class Hub:
    def __init__(self, stack, stub):
        self.stack = stack
        self.stub = stub
        self.cfg = stack.url("config")
        self.cp = stack.url("counterparty")
        self.orig = stack.url("origination")

    def provider(self, code, domain, prefix, host="127.0.0.1", approved=True, quota=100, period="MONTH", cost=25.0,
                 ccy="INR", refresh=30, timeout=3000, licence=None, until=None, coverage="All Indian companies (test)"):
        p = {"providerName": f"{code} (contract stub)", "domain": domain,
             "baseUrl": f"http://{host}:{self.stub.port}/{prefix}", "host": host, "path": f"/v1/{domain.lower()}",
             "licenceReference": licence or f"LIC-TEST-{code}", "coverage": coverage,
             "quota": {"calls": quota, "period": period}, "unitCost": cost, "currency": ccy, "refreshDays": refresh,
             "approved": approved, "timeoutMs": timeout, "contractVersion": "1"}
        if until:
            p["licenceValidUntil"] = until
        return p

    def put_provider(self, code, domain, prefix, **kw):
        return govern(self.cfg, "EXTERNAL_DATA_PROVIDER", code, self.provider(code, domain, prefix, **kw))

    def route(self, domain, order):
        return govern(self.cfg, "EXTERNAL_DATA_ROUTING", domain, {"order": order})

    def fetch(self, cp_id, domain, body=None, actor="analyst.user"):
        return H.call(self.cp, "POST", f"{XD}/counterparties/{cp_id}/{domain}/fetch", body or {}, actor=actor)

    def ofetch(self, cp_ref, domain, body=None, actor="analyst.user"):
        return H.call(self.orig, "POST", f"{XD}/counterparties/{H.q(cp_ref)}/{domain}/fetch", body or {}, actor=actor)

    def panel(self, cp_id, as_of=None):
        return H.call(self.cp, "GET", f"{XD}/counterparties/{cp_id}" + (f"?asOf={as_of}" if as_of else ""))[1] or {}

    def domain_of(self, panel, d):
        return next((x for x in panel.get("domains") or [] if x.get("domain") == d), {})

    def calls(self, **q):
        qs = "&".join(f"{k}={H.q(v)}" for k, v in q.items())
        return H.call(self.cp, "GET", f"{XD}/calls" + (f"?{qs}" if qs else ""))[1] or []

    def providers(self):
        return {p["providerCode"]: p for p in (H.call(self.cp, "GET", f"{XD}/providers")[1] or [])}


def make_cp(stack, name, with_ids=True):
    sfx = uuid.uuid4().hex[:6].upper()
    digits = str(int(sfx, 16) % 1_000_000).zfill(6)
    pan = "AABC" + chr(65 + int(digits[0])) + digits[1:5] + "C"
    body = {"legalName": name, "legalForm": "PRIVATE_LTD", "registrationNo": f"U27100MH2009PTC{digits}",
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "STEEL", "country": "IN",
            "presentationCurrency": "INR", "listedEntity": False, "regulatedFi": False, "pep": False,
            "adverseMedia": False, "highRiskJurisdiction": False, "complexOwnership": False}
    if with_ids:
        body.update({"cin": f"U27100MH2009PTC{digits}", "pan": pan, "gstin": gstin_for(pan)})
    st, r = H.call(stack.url("counterparty"), "POST", "/api/counterparties", body, actor="rm.user")
    if st != 200:
        raise RuntimeError(f"create counterparty {name}: {st} {r}")
    return r


def master_snapshot(stack, cp_id):
    _, c = H.call(stack.url("counterparty"), "GET", f"/api/counterparties/{cp_id}")
    c = c or {}
    return H.canon({k: c.get(k) for k in ("legalName", "registrationNo", "cin", "pan", "gstin", "kycStatus", "cddTier",
                                          "riskRating", "lifecycleStatus", "rmId", "segment", "sector")})


# ---------------------------------------------------------------- the suite

def run(stack, stub):
    hub = Hub(stack, stub)
    cfg, cp_url, orig = hub.cfg, hub.cp, hub.orig
    today = dt.date.today()
    seed_actor(cfg, "ai.fetch.agent", "Fetch agent (regression)", ["AI_AGENT", "RM"])
    seed_actor(cfg, "credit.admin.xd", "Credit Administration (regression)", ["CREDIT_ADMIN"])
    cp1 = make_cp(stack, "Hub Test Steel Pvt Ltd")
    cp2 = make_cp(stack, "Hub Second Alloys Pvt Ltd", with_ids=True)
    cp3 = make_cp(stack, "Hub No Identifiers Ltd", with_ids=False)
    before_master = master_snapshot(stack, cp1["id"])

    print("\n-- 1. the registry: shipped contract stubs, the payload gate, maker-checker --")
    prov = hub.providers()
    # Theme U adds configured domains (EXTERNAL_DATA_DOMAIN records) with their own stubs: this section checks the
    # eight D3 domains exactly as before (e2e_data_sources_config covers the configured ones).
    D3_DOMAINS = {"MCA", "CIBIL", "CRILC", "GSTN", "AA", "LITIGATION", "RATING", "NEWS"}
    stubs = {k: v for k, v in prov.items() if k.startswith("STUB_") and k[len("STUB_"):] in D3_DOMAINS}
    check("eight shipped providers, one per domain, each a contract stub NOT approved and NOT connected",
          len(stubs) == 8 and all(v["approved"] is False and v["connected"] is False and v["callable"] is False
                                  and "not approved" in v["blockers"] for v in stubs.values()), json.dumps(stubs)[:300])
    _, routing = H.call(cp_url, "GET", f"{XD}/routing")
    routing = [r for r in routing or [] if r.get("domain") in D3_DOMAINS]
    check("each domain has a governed fallback order naming its stub",
          len(routing or []) == 8 and all(r["state"] == "GOVERNED" and r["order"][0]["providerCode"] == "STUB_" + r["domain"]
                                          for r in routing or []), json.dumps(routing)[:300])
    bad = [
        ("an unknown domain", "BAD_DOMAIN", dict(hub.provider("BAD_DOMAIN", "MCA", "x"), domain="WEATHER")),
        ("an approved provider with no licence", "NO_LICENCE", dict(hub.provider("NO_LICENCE", "MCA", "x"), licenceReference="")),
        ("an approved provider with no coverage", "NO_COVERAGE", dict(hub.provider("NO_COVERAGE", "MCA", "x"), coverage="")),
        ("an expired licence", "EXPIRED", hub.provider("EXPIRED", "MCA", "x", until=(today - dt.timedelta(days=1)).isoformat())),
        ("a host that is not the endpoint's", "HOST_MISMATCH", dict(hub.provider("HOST_MISMATCH", "MCA", "x"), host="api.provider.test")),
        ("a wildcard host", "WILDCARD", dict(hub.provider("WILDCARD", "MCA", "x"), host="*.provider.test",
                                              baseUrl="http://*.provider.test/x")),
        ("a quota period of WEEK", "WEEKLY", dict(hub.provider("WEEKLY", "MCA", "x"), quota={"calls": 5, "period": "WEEK"})),
        ("approved left unstated", "NO_APPROVAL", {k: v for k, v in hub.provider("NO_APPROVAL", "MCA", "x").items() if k != "approved"}),
    ]
    for label, code, payload in bad:
        s, b = submit_master(cfg, "EXTERNAL_DATA_PROVIDER", code, payload)
        check(f"the payload gate refuses {label} (400)", s == 400 and "EXTERNAL_DATA_PROVIDER" in msg(b), f"{s} {b}")
    s, rec = submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "MCA_LOCAL", hub.provider("MCA_LOCAL", "MCA", "mcalocal", host="localhost"))
    s2, _ = approve(cfg, rec, checker="config.admin")
    check("a provider record is maker-checker: its maker cannot approve it", s == 200 and s2 in (400, 403, 409), f"{s} {s2}")
    s3, _ = approve(cfg, rec)
    check("...a second person approves it (ACTIVE)", s3 == 200, f"{s3}")
    hub.put_provider("CIBIL_ALPHA", "CIBIL", "cibilalpha", quota=2, period="DAY", cost=150.0)
    s, b = submit_master(cfg, "EXTERNAL_DATA_ROUTING", "MCA", {"order": ["CIBIL_ALPHA"]})
    check("a fallback order naming another domain's provider is refused (400)", s == 400 and "serves" in msg(b), f"{s} {b}")
    s, b = submit_master(cfg, "EXTERNAL_DATA_ROUTING", "MCA", {"order": ["NO_SUCH_PROVIDER"]})
    check("a fallback order naming no active provider is refused (400)", s == 400, f"{s} {b}")
    s, b = submit_master(cfg, "EXTERNAL_DATA_ROUTING", "MCA", {"order": []})
    check("an empty fallback order is refused (400)", s == 400, f"{s} {b}")

    print("\n-- 2. refusals before any byte leaves --")
    s, b = hub.fetch(cp1["id"], "MCA", actor=None)
    check("no X-Actor -> 400 (a fetch is a named person's act)", s == 400, f"{s} {b}")
    s, b = hub.fetch(cp1["id"], "MCA", actor="ai.fetch.agent")
    check("an AI agent holding RM -> 403", s == 403, f"{s} {b}")
    s, b = hub.fetch(cp1["id"], "MCA", actor="legal.counsel")
    check("a role outside the fetch set (LEGAL) -> 403", s == 403 and "external-data-fetch" in msg(b), f"{s} {b}")
    s, b = hub.fetch(cp1["id"], "WEATHER")
    check("an unknown domain -> 400", s == 400, f"{s} {b}")
    s, b = hub.fetch(cp1["id"], "MCA")
    check("the shipped order names only the unapproved stub -> 409 EXTERNAL_DATA_PROVIDER_NOT_APPROVED",
          s == 409 and "EXTERNAL_DATA_PROVIDER_NOT_APPROVED" in msg(b), f"{s} {b}")
    check("...and the stub received nothing", len(stub.hits()) == 0, str(stub.hits())[:200])
    rows = hub.calls(counterpartyRef=cp1["reference"])
    check("...the refused attempt is on the call log (NOT_APPROVED, not metered)",
          rows and rows[0]["outcome"] == "NOT_APPROVED" and rows[0]["metered"] is False, json.dumps(rows[:1])[:300])
    ev = [e for e in H.audit(stack, "counterparty", "Counterparty", cp1["reference"]) if e.get("eventType") == "EXTERNAL_DATA_PROVIDER_REFUSED"]
    check("...and audited EXTERNAL_DATA_PROVIDER_REFUSED (SYSTEM)", ev and ev[0].get("actorType") == "SYSTEM", str(ev)[:200])
    hub.route("MCA", ["MCA_LOCAL"])
    p = hub.providers()["MCA_LOCAL"]
    check("the registry view shows MCA_LOCAL approved but its host not on the DATA egress allow-list",
          p["approved"] is True and p["egress"]["allowed"] is False and "host not on the DATA egress allow-list" in p["blockers"],
          json.dumps(p)[:300])
    s, b = hub.fetch(cp1["id"], "MCA")
    check("an approved provider on an UNLISTED host -> 409 EXTERNAL_DATA_EGRESS_REFUSED", s == 409
          and "EXTERNAL_DATA_EGRESS_REFUSED" in msg(b), f"{s} {b}")
    check("...not one byte reached it", len(stub.hits("mcalocal")) == 0, str(stub.hits())[:200])
    ev = [e for e in H.audit(stack, "counterparty", "AiSafety", "localhost") if e.get("eventType") == "DATA_EGRESS_REFUSED"]
    check("...DATA_EGRESS_REFUSED is audited on the host (SYSTEM)", ev and ev[0].get("actorType") == "SYSTEM", str(ev)[:200])
    s, rec = submit_master(cfg, "LLM_EGRESS_ALLOWLIST", "localhost", {"host": "localhost", "channels": ["DATA"],
                                                                      "purpose": "external data contract stub (test)"})
    s2, _ = approve(cfg, rec)
    stack.invalidate_llm()
    p = hub.providers()["MCA_LOCAL"]
    check("a second person approves the host for the DATA channel: the provider is callable (egress MASTER)",
          s == 200 and s2 == 200 and p["egress"]["allowed"] is True and p["egress"]["source"] == "MASTER" and p["callable"] is True,
          json.dumps(p)[:300])

    print("\n-- 3. landing, provenance, evidence, idempotency --")
    s, b = hub.fetch(cp1["id"], "MCA")
    rec1 = (b or {}).get("record") or {}
    check("the fetch LANDS a record with its provider, licence and fetched-at", s == 200 and b.get("outcome") == "LANDED"
          and rec1.get("providerCode") == "MCA_LOCAL" and rec1.get("licenceReference") == "LIC-TEST-MCA_LOCAL"
          and rec1.get("fetchedAt") and rec1.get("resultStatus") == "FOUND", f"{s} {json.dumps(b)[:400]}")
    check("...through the canonical ingestion contract (Ingestion.Result accepted, the XDATA/ key)",
          (b.get("ingestion") or {}).get("accepted") is True and str((b.get("ingestion") or {}).get("idempotencyKey")).startswith("XDATA/MCA/MCA_LOCAL/"),
          json.dumps(b.get("ingestion")))
    hits = stub.hits("mcalocal")
    row = next((c for c in hub.calls(counterpartyRef=cp1["reference"]) if c["outcome"] == "OK"), {})
    check("the request hash on the call log is the sha256 of the exact bytes the provider received",
          hits and row.get("requestSha256") == hits[-1]["sha256"], f"{row.get('requestSha256')} vs {hits[-1]['sha256'] if hits else None}")
    check("...the call is metered at the provider's unit cost and currency", row.get("metered") is True
          and row.get("unitCost") == 25.0 and row.get("currency") == "INR", json.dumps(row)[:300])
    st, body = raw_get(cp_url, f"/api/documents/{rec1.get('evidenceStoredDocumentId')}")
    check("the response bytes are kept as evidence in the DMS; the record's sha256 is theirs",
          st == 200 and hashlib.sha256(body).hexdigest() == rec1.get("evidenceSha256") == row.get("responseSha256"), f"{st}")
    _, integ = H.call(cp_url, "GET", f"/api/documents/{rec1.get('evidenceStoredDocumentId')}/integrity")
    check("...and the evidence was scanned like every stored document (E1: NO_KNOWN_SIGNATURE)",
          (integ or {}).get("scanStatus") == "NO_KNOWN_SIGNATURE", json.dumps(integ)[:200])
    summ = rec1.get("summary") or {}
    check("the MCA connector's summary: one open charge of INR 300,000,000, the company ACTIVE",
          summ.get("openCharges") == 1 and (summ.get("openChargeAmount") or {}).get("INR") == 300000000
          and summ.get("companyStatus") == "ACTIVE", json.dumps(summ))
    n_hits = len(stub.hits())
    s, b = hub.fetch(cp1["id"], "MCA")
    check("asked again within the refresh policy: SERVED_FROM_RECORD, no provider called",
          s == 200 and b.get("outcome") == "SERVED_FROM_RECORD" and len(stub.hits()) == n_hits, f"{s} {b.get('outcome')}")
    s, b = hub.fetch(cp1["id"], "MCA", {"force": True})
    check("a forced re-fetch of the same provider record is a DUPLICATE (not re-applied)",
          s == 200 and b.get("outcome") == "DUPLICATE" and (b.get("ingestion") or {}).get("duplicate") is True
          and (b.get("record") or {}).get("id") == rec1.get("id"), f"{s} {json.dumps(b)[:300]}")
    usage = {u["providerCode"]: u for u in (H.call(cp_url, "GET", f"{XD}/usage")[1] or {}).get("providers", [])}
    check("...but it was a real call: metered twice now", usage.get("MCA_LOCAL", {}).get("meteredCalls") == 2, json.dumps(usage.get("MCA_LOCAL")))
    stub.set("mcalocal", mode="adverse", version=2)
    s, b = hub.fetch(cp1["id"], "MCA", {"force": True})
    rec2 = (b or {}).get("record") or {}
    hist = H.call(cp_url, "GET", f"{XD}/counterparties/{cp1['id']}/history?domain=MCA")[1] or []
    old = next((h for h in hist if h["id"] == rec1["id"]), {})
    check("a new provider record LANDS and SUPERSEDES the old one, which is kept",
          b.get("outcome") == "LANDED" and rec2.get("id") != rec1.get("id") and old.get("recordState") == "SUPERSEDED"
          and old.get("supersededById") == rec2.get("id"), json.dumps(old)[:300])
    check("...the provider's different legal name is flagged, 'not applied'",
          any("legal name" in w and "not applied" in w for w in rec2.get("warnings") or []), str(rec2.get("warnings")))
    check("...and the counterparty master is byte-identical", master_snapshot(stack, cp1["id"]) == before_master, "")
    stub.set("mcalocal", mode="ok")

    print("\n-- 4. every counterparty domain lands; a stated absence is a fact --")
    for code, dom, prefix in [("CRILC_ALPHA", "CRILC", "crilcalpha"), ("LIT_ALPHA", "LITIGATION", "litalpha"),
                              ("NEWS_ALPHA", "NEWS", "newsalpha"), ("NEWS_BETA", "NEWS", "newsbeta")]:
        hub.put_provider(code, dom, prefix, timeout=1000)
    hub.put_provider("RATING_USD", "RATING", "ratingusd", cost=2.5, ccy="USD", refresh=90)
    hub.route("CIBIL", ["CIBIL_ALPHA"])
    hub.route("CRILC", ["CRILC_ALPHA"])
    hub.route("LITIGATION", ["LIT_ALPHA"])
    hub.route("RATING", ["RATING_USD"])
    hub.route("NEWS", ["NEWS_ALPHA", "NEWS_BETA"])
    for dom in ("CIBIL", "CRILC", "LITIGATION", "RATING", "NEWS"):
        s, b = hub.fetch(cp1["id"], dom)
        check(f"{dom} LANDS from its governed provider", s == 200 and b.get("outcome") == "LANDED", f"{s} {json.dumps(b)[:300]}")
    lit = hub.domain_of(hub.panel(cp1["id"]), "LITIGATION").get("record") or {}
    check("the litigation summary counts the pending case with the subject as respondent",
          (lit.get("summary") or {}).get("pendingAsRespondent") == 1, json.dumps(lit.get("summary")))
    stub.set("litalpha", mode="no_record")
    s, b = hub.fetch(cp2["id"], "LITIGATION")
    nr = (b or {}).get("record") or {}
    check("a provider's NO_RECORD lands as a stated absence (STATED, 0 cases), not NOT_STATED",
          b.get("outcome") == "LANDED" and nr.get("resultStatus") == "NO_RECORD" and b.get("state") == "STATED"
          and (nr.get("summary") or {}).get("cases") == 0, json.dumps(b)[:300])
    stub.set("litalpha", mode="ok")
    pan = hub.panel(cp1["id"])
    cpdoms = [d for d in pan.get("domains") or [] if d.get("owner") == "COUNTERPARTY"
              and d.get("domain") in {"MCA", "CIBIL", "CRILC", "GSTN", "AA", "LITIGATION", "RATING", "NEWS"}]
    check("the counterparty's External data panel: all six of its domains STATED, each with provider, licence, "
          "fetched-at and evidence hash", len(cpdoms) == 6 and all(d.get("state") == "STATED" and (d.get("record") or {}).get("providerCode")
                                                                   and (d.get("record") or {}).get("licenceReference")
                                                                   and (d.get("record") or {}).get("evidenceSha256") for d in cpdoms),
          json.dumps([(d["domain"], d.get("state")) for d in cpdoms]))
    g = hub.domain_of(pan, "GSTN")
    check("...GSTN (origination's) reads NOT_STATED with the reason, never empty", g.get("state") == "NOT_STATED"
          and "no" in str(g.get("reason")).lower(), json.dumps(g)[:200])

    print("\n-- 5. quota and cost --")
    stub.set("cibilalpha", version=2)
    s, b = hub.fetch(cp1["id"], "CIBIL", {"force": True})
    check("CIBIL_ALPHA (quota 2 per DAY): the second call lands", s == 200 and b.get("outcome") == "LANDED", f"{s} {b}")
    n = len(stub.hits("cibilalpha"))
    s, b = hub.fetch(cp1["id"], "CIBIL", {"force": True})
    check("the third is refused 409 EXTERNAL_DATA_QUOTA_EXHAUSTED naming the override remedy",
          s == 409 and "EXTERNAL_DATA_QUOTA_EXHAUSTED" in msg(b) and "external-data-quota-override" in msg(b), f"{s} {b}")
    check("...and nothing was sent", len(stub.hits("cibilalpha")) == n, "")
    ov = f"{XD}/quota/overrides"
    good = {"providerCode": "CIBIL_ALPHA", "extraCalls": 1, "reason": "month-end portfolio review needs one more pull"}
    s, b = H.call(cp_url, "POST", ov, good, actor="rm.user")
    check("an RM cannot grant extra calls (403)", s == 403, f"{s} {b}")
    s, b = H.call(cp_url, "POST", ov, good, actor="system.batch")
    check("a SYSTEM principal cannot (403)", s == 403, f"{s} {b}")
    s, b = H.call(cp_url, "POST", ov, dict(good, reason="more"), actor="cro")
    check("a reason is required (400)", s == 400, f"{s} {b}")
    s, b = H.call(cp_url, "POST", ov, None and good or good, actor=None)
    check("X-Actor is required (400)", s == 400, f"{s} {b}")
    s, b = H.call(cp_url, "POST", ov, good, actor="credit.admin.xd")
    check("a person holding external-data-quota-override grants one extra call with a reason", s == 200
          and b.get("grantedBy") == "credit.admin.xd" and b.get("extraCalls") == 1, f"{s} {b}")
    s, b = hub.fetch(cp1["id"], "CIBIL", {"force": True})
    last = next((c for c in hub.calls(providerCode="CIBIL_ALPHA") if c["metered"]), {})
    check("...the next call goes through, marked as over the base quota", s == 200 and last.get("overBaseQuota") is True,
          f"{s} {json.dumps(last)[:200]}")
    us = H.call(cp_url, "GET", f"{XD}/usage")[1] or {}
    u = {x["providerCode"]: x for x in us.get("providers", [])}.get("CIBIL_ALPHA", {})
    check("usage: 3 metered of a limit of 3 (2 governed + 1 granted), exhausted, cost INR 450 from each call's unit cost",
          u.get("meteredCalls") == 3 and u.get("limit") == 3 and u.get("exhausted") is True
          and (u.get("costByCurrency") or {}).get("INR") == 450.0, json.dumps(u))
    tc = us.get("totalCost") or {}
    check("the book's cost is per currency (INR and USD), and with two currencies no single total is stated "
          "(FX_UNAVAILABLE, null, a warning)", set((us.get("costByCurrency") or {}).keys()) == {"INR", "USD"}
          and tc.get("basis") == "FX_UNAVAILABLE" and tc.get("amount") is None and tc.get("warning"), json.dumps(us.get("totalCost")))
    ev = [e for e in H.audit(stack, "counterparty", "ExternalDataProvider", "CIBIL_ALPHA") if e.get("eventType") == "EXTERNAL_DATA_QUOTA_OVERRIDE_GRANTED"]
    check("...the override is a HUMAN audit event with its reason", ev and ev[0].get("actor") == "credit.admin.xd"
          and ev[0].get("actorType") == "HUMAN" and "portfolio review" in json.dumps(ev[0].get("detail")), str(ev)[:200])

    print("\n-- 6. fallback in the governed order --")
    beta0 = len(stub.hits("newsbeta"))
    stub.set("newsalpha", mode="down")
    stub.set("newsbeta", version=2)
    s, b = hub.fetch(cp1["id"], "NEWS", {"force": True})
    att = [(a.get("providerCode"), a.get("outcome"), a.get("metered")) for a in b.get("attempts") or []]
    check("NEWS_ALPHA down (503): the hub falls back to NEWS_BETA, the next in the governed order",
          s == 200 and b.get("outcome") == "LANDED" and b.get("fallbackUsed") is True and b.get("providerCode") == "NEWS_BETA"
          and att == [("NEWS_ALPHA", "UNAVAILABLE", False), ("NEWS_BETA", "OK", True)], f"{s} {att}")
    ev = [e for e in H.audit(stack, "counterparty", "Counterparty", cp1["reference"]) if e.get("eventType") == "EXTERNAL_DATA_FALLBACK_USED"]
    check("...EXTERNAL_DATA_FALLBACK_USED is audited", bool(ev), "")
    stub.set("newsalpha", mode="invalid")
    stub.set("newsbeta", version=3)
    s, b = hub.fetch(cp1["id"], "NEWS", {"force": True})
    att = [(a.get("providerCode"), a.get("outcome"), a.get("metered")) for a in b.get("attempts") or []]
    check("an unusable 200 (not JSON) is INVALID_RESPONSE (metered: the provider answered) and falls back",
          att == [("NEWS_ALPHA", "INVALID_RESPONSE", True), ("NEWS_BETA", "OK", True)], str(att))
    stub.set("newsalpha", mode="slow")
    stub.set("newsbeta", version=4)
    t0 = time.time()
    s, b = hub.fetch(cp1["id"], "NEWS", {"force": True})
    att = [(a.get("providerCode"), a.get("outcome")) for a in b.get("attempts") or []]
    check("a provider past its own timeout (1 s) is UNAVAILABLE and the next one answers",
          att == [("NEWS_ALPHA", "UNAVAILABLE"), ("NEWS_BETA", "OK")] and time.time() - t0 < 7, f"{att} {time.time() - t0:.1f}s")
    stub.set("newsalpha", mode="reject")
    b0 = len(stub.hits("newsbeta"))
    s, b = hub.fetch(cp1["id"], "NEWS", {"force": True})
    check("a 4xx is the provider refusing the request: REJECTED_BY_PROVIDER, NOT_STATED, no fallback",
          s == 200 and b.get("outcome") == "REJECTED_BY_PROVIDER" and b.get("state") == "NOT_STATED"
          and len(stub.hits("newsbeta")) == b0 and "not on the provider's register" in str(b.get("reason")), f"{s} {json.dumps(b)[:300]}")
    hub.put_provider("CRILC_BETA", "CRILC", "crilcbeta")
    hub.route("CRILC", ["CRILC_ALPHA", "CRILC_BETA"])
    stub.set("crilcalpha", mode="down")
    stub.set("crilcbeta", mode="down")
    s, b = hub.fetch(cp2["id"], "CRILC")
    check("every provider in the order down: SOURCE_UNAVAILABLE, NOT_STATED, both attempts named",
          s == 200 and b.get("outcome") == "SOURCE_UNAVAILABLE" and b.get("state") == "NOT_STATED"
          and len(b.get("attempts") or []) == 2, f"{s} {json.dumps(b)[:300]}")
    d = hub.domain_of(hub.panel(cp2["id"]), "CRILC")
    check("...the panel reads CRILC NOT_STATED with the last attempt UNAVAILABLE — never an empty clean list",
          d.get("state") == "NOT_STATED" and (d.get("lastAttempt") or {}).get("outcome") == "UNAVAILABLE"
          and "record" not in d, json.dumps(d)[:300])
    stub.set("crilcalpha", mode="ok")
    stub.set("crilcbeta", mode="ok")
    check("the failed NEWS_ALPHA / CRILC calls that never got a 200 were not metered",
          all(not c["metered"] for c in hub.calls(providerCode="CRILC_BETA")), "")
    _ = beta0

    print("\n-- 7. evidence integrity (E1): a quarantined answer never lands --")
    stub.set("newsalpha", mode="down")
    stub.set("newsbeta", mode="eicar", version=9)
    s, b = hub.fetch(cp2["id"], "NEWS", {"force": True})
    att = b.get("attempts") or []
    check("an answer carrying a malware signature is EVIDENCE_QUARANTINED and NOT_STATED", s == 200
          and b.get("outcome") == "EVIDENCE_QUARANTINED" and b.get("state") == "NOT_STATED", f"{s} {json.dumps(b)[:300]}")
    qid = (att[-1] if att else {}).get("evidenceStoredDocumentId")
    _, integ = H.call(cp_url, "GET", f"/api/documents/{qid}/integrity")
    check("...the stored evidence is QUARANTINED (INFECTED) and nothing landed for the counterparty",
          (integ or {}).get("status") == "QUARANTINED" and hub.domain_of(hub.panel(cp2["id"]), "NEWS").get("state") == "NOT_STATED",
          json.dumps(integ)[:200])
    stub.set("newsalpha", mode="ok")
    stub.set("newsbeta", mode="ok")

    print("\n-- 8. refresh monitoring --")
    later = (today + dt.timedelta(days=100)).isoformat()
    fr_now = H.call(cp_url, "GET", f"{XD}/freshness")[1] or {}
    fr_later = H.call(cp_url, "GET", f"{XD}/freshness?asOf={later}")[1] or {}
    mca_now = next((r for r in fr_now.get("records") or [] if r.get("domain") == "MCA" and r.get("counterpartyRef") == cp1["reference"]), {})
    mca_later = next((r for r in fr_later.get("records") or [] if r.get("domain") == "MCA" and r.get("counterpartyRef") == cp1["reference"]), {})
    check("today the MCA record is FRESH against its 30-day refresh policy; 100 days on it is STALE",
          mca_now.get("freshness") == "FRESH" and mca_later.get("freshness") == "STALE" and mca_later.get("refreshDays") == 30
          and fr_later.get("stale", 0) >= 6, f"{mca_now} {mca_later} stale={fr_later.get('stale')}")
    d = hub.domain_of(hub.panel(cp1["id"], later), "MCA")
    check("...the panel flags it STALE as of that day", ((d.get("record") or {}).get("freshness") or {}).get("status") == "STALE", json.dumps(d)[:200])
    rat = next((r for r in fr_later.get("records") or [] if r.get("domain") == "RATING"), {})
    check("...a 90-day policy is still judged by its own days (RATING STALE at 100)", rat.get("freshness") == "STALE"
          and rat.get("refreshDays") == 90, json.dumps(rat))

    print("\n-- 9. GSTN and AA land in origination-service, beside the spread --")
    s, b = hub.fetch(cp1["id"], "GSTN")
    check("counterparty-service refuses to land GSTN itself (400, names origination's endpoint)",
          s == 400 and "EXTERNAL_DATA_OWNED_ELSEWHERE" in msg(b), f"{s} {b}")
    hub.put_provider("GSTN_ALPHA", "GSTN", "gstnalpha")
    hub.put_provider("AA_ALPHA", "AA", "aaalpha")
    hub.route("GSTN", ["GSTN_ALPHA"])
    hub.route("AA", ["AA_ALPHA"])
    s, b = hub.ofetch(cp1["reference"], "GSTN", actor=None)
    check("origination: no X-Actor -> 400", s == 400, f"{s} {b}")
    s, b = hub.ofetch(cp1["reference"], "GSTN", actor="ai.fetch.agent")
    check("origination: an AI agent -> 403", s == 403, f"{s} {b}")
    s, b = hub.ofetch(cp3["reference"], "GSTN")
    check("a counterparty with no GSTIN -> 409 EXTERNAL_DATA_SUBJECT_INCOMPLETE (passed on from the hub)",
          s == 409 and "EXTERNAL_DATA_SUBJECT_INCOMPLETE" in msg(b), f"{s} {b}")
    s, b = hub.ofetch(cp1["reference"], "GSTN", {"applicationRef": "HLX-TEST"})
    g = (b or {}).get("record") or {}
    check("GSTN LANDS in origination: twelve GSTR-3B periods, INR 480,000,000 turnover, one late filing",
          s == 200 and b.get("outcome") == "LANDED" and (g.get("summary") or {}).get("turnoverLatest12Periods", {}).get("INR") == 480000000
          and (g.get("summary") or {}).get("lateFilings") == 1, f"{s} {json.dumps(b)[:400]}")
    check("...with the hub's provenance: provider, licence, evidence sha256 kept in counterparty-service's DMS",
          g.get("providerCode") == "GSTN_ALPHA" and g.get("licenceReference") == "LIC-TEST-GSTN_ALPHA"
          and g.get("evidenceService") == "counterparty-service" and g.get("evidenceSha256"), json.dumps(g)[:300])
    st, body = raw_get(cp_url, f"/api/documents/{g.get('evidenceStoredDocumentId')}")
    check("...the evidence bytes hash to the record's sha256", st == 200 and hashlib.sha256(body).hexdigest() == g.get("evidenceSha256"), str(st))
    row = next((c for c in hub.calls(providerCode="GSTN_ALPHA") if c["outcome"] == "OK"), {})
    check("...the hub's call log says it was handed to origination to land (metered)",
          row.get("landedIn") == "ORIGINATION" and row.get("metered") is True and row.get("callerService") == "origination-service", json.dumps(row)[:300])
    s, b = hub.ofetch(cp1["reference"], "GSTN", {"force": True})
    check("a forced re-fetch of the same GSTN record is a DUPLICATE in origination", s == 200 and b.get("outcome") == "DUPLICATE", f"{s} {b.get('outcome')}")
    s, b = hub.ofetch(cp1["reference"], "AA")
    check("Account Aggregator data needs the customer's consent handle (409, nothing sent)",
          s == 409 and "consent" in msg(b).lower() and len(stub.hits("aaalpha")) == 0, f"{s} {b}")
    s, b = hub.ofetch(cp1["reference"], "AA", {"consentHandle": "AA-CONSENT-0001"})
    check("U3: a free-typed consent handle is no consent: 409 AA_CONSENT_NOT_REGISTERED, nothing sent",
          s == 409 and "AA_CONSENT_NOT_REGISTERED" in msg(b) and len(stub.hits("aaalpha")) == 0, f"{s} {b}")
    restore_policy = AAC.enable_policy(cfg)
    try:
        AAC.seed_registrar(cfg, cp_url, "aa.registrar.xd")
        consent = AAC.live_consent(cfg, cp_url, cp1["reference"], actor="aa.registrar.xd", provider="AA_ALPHA")
        s, b = hub.ofetch(cp1["reference"], "AA", {"consentRef": consent["reference"]})
    finally:
        restore_policy()
    a = (b or {}).get("record") or {}
    check("inside a registered live consent the AA statement LANDS (12 months, annualised credits INR 300,000,000)",
          s == 200 and b.get("outcome") == "LANDED" and (a.get("summary") or {}).get("annualisedCredits") == 300000000
          and stub.hits("aaalpha")[-1]["body"]["subject"].get("consentHandle") == consent["consentHandle"]
          and a.get("aaConsentRef") == consent["reference"], f"{s} {json.dumps(b)[:300]}")
    pan = hub.panel(cp1["id"])
    check("the counterparty panel now shows GSTN and AA STATED, read from origination",
          hub.domain_of(pan, "GSTN").get("state") == "STATED" and hub.domain_of(pan, "AA").get("state") == "STATED"
          and (hub.domain_of(pan, "GSTN").get("record") or {}).get("providerCode") == "GSTN_ALPHA", json.dumps(hub.domain_of(pan, "GSTN"))[:200])
    fr = H.call(cp_url, "GET", f"{XD}/freshness")[1] or {}
    check("...and the freshness monitor lists origination's records too", any(r.get("service") == "origination-service"
                                                                               and r.get("domain") == "GSTN" for r in fr.get("records") or [])
          and (fr.get("origination") or {}).get("state") == "READ", json.dumps(fr.get("origination")))

    print("\n-- 5b. the quota is strict under concurrency: each call is reserved before any byte leaves --")
    race_cps = [make_cp(stack, f"Hub Race {i} Industries Pvt Ltd") for i in range(8)]
    hub.put_provider("RATING_RACE", "RATING", "ratingrace", quota=3, period="DAY", cost=10.0)
    stub.set("ratingrace", delay=1.5)   # hold every answer in flight while the others reserve
    sent_before = len(stub.hits("ratingrace"))

    def race_fetch(c):
        return hub.fetch(c["id"], "RATING", {"providerCode": "RATING_RACE", "force": True})

    with ThreadPoolExecutor(max_workers=len(race_cps)) as pool:
        race = list(pool.map(race_fetch, race_cps))
    stub.set("ratingrace", delay=0)
    ok = [b for s_, b in race if s_ == 200]
    refused = [b for s_, b in race if s_ == 409 and "EXTERNAL_DATA_QUOTA_EXHAUSTED" in msg(b)]
    check("8 concurrent calls against a quota of 3: exactly 3 succeed, the other 5 are 409 EXTERNAL_DATA_QUOTA_EXHAUSTED",
          len(ok) == 3 and len(refused) == 5, json.dumps([(s_, (b or {}).get("outcome") or msg(b)[:80]) for s_, b in race])[:600])
    check("...and the provider received exactly 3 requests (nothing was sent for a refused call)",
          len(stub.hits("ratingrace")) - sent_before == 3, f"{len(stub.hits('ratingrace')) - sent_before}")
    rc = hub.calls(providerCode="RATING_RACE")
    metered = [c for c in rc if c.get("metered")]
    check("the call log for the period holds exactly 3 metered calls, 5 QUOTA_EXHAUSTED refusals and nothing left IN_FLIGHT",
          len(metered) == 3 and sum(1 for c in rc if c.get("outcome") == "QUOTA_EXHAUSTED") == 5
          and not any(c.get("outcome") == "IN_FLIGHT" for c in rc),
          json.dumps([(c.get("outcome"), c.get("metered"), c.get("quotaUsedBefore")) for c in rc]))
    check("...each metered call reserved its own slot (quota used before: 0, 1, 2)",
          sorted(c.get("quotaUsedBefore") for c in metered) == [0, 1, 2], json.dumps([c.get("quotaUsedBefore") for c in metered]))
    us = H.call(cp_url, "GET", f"{XD}/usage")[1] or {}
    u = {x["providerCode"]: x for x in us.get("providers", [])}.get("RATING_RACE", {})
    check("usage: 3 metered of a limit of 3, exhausted", u.get("meteredCalls") == 3 and u.get("limit") == 3
          and u.get("exhausted") is True, json.dumps(u))
    stub.set("ratingrace", mode="down")
    s, b = hub.fetch(race_cps[0]["id"], "RATING", {"providerCode": "RATING_RACE", "force": True})
    check("...still past quota: the next call is refused before any byte leaves", s == 409
          and "EXTERNAL_DATA_QUOTA_EXHAUSTED" in msg(b), f"{s} {b}")
    hub.put_provider("RATING_FREE", "RATING", "ratingfree", quota=1, period="DAY", cost=10.0)
    stub.set("ratingfree", mode="down")
    s, b = hub.fetch(race_cps[0]["id"], "RATING", {"providerCode": "RATING_FREE", "force": True})
    stub.set("ratingfree", mode="ok")
    s2, b2 = hub.fetch(race_cps[0]["id"], "RATING", {"providerCode": "RATING_FREE", "force": True})
    fc = hub.calls(providerCode="RATING_FREE")
    check("a reserved call that ends UNAVAILABLE gives its slot back (unmetered, as before): a quota of 1 still lands one",
          s2 == 200 and sum(1 for c in fc if c.get("metered")) == 1
          and any(c.get("outcome") == "UNAVAILABLE" and not c.get("metered") for c in fc),
          f"{s} {b2 if s2 != 200 else ''} {json.dumps([(c.get('outcome'), c.get('metered')) for c in fc])}")

    print("\n-- 10. the registry unreadable: nothing is sent --")
    n = len(stub.hits())
    for svc, proc in stack.procs:
        if svc == "config":
            proc.terminate()
            proc.wait(timeout=30)
    time.sleep(1.0)
    s, b = hub.fetch(cp1["id"], "MCA", {"force": True})
    check("config-service down: the fetch is refused (502 EXTERNAL_DATA_REGISTRY_UNAVAILABLE, or the fail-closed "
          "directory's 403) and the stub received nothing", s in (502, 403) and len(stub.hits()) == n
          and ("EXTERNAL_DATA_REGISTRY_UNAVAILABLE" in msg(b) or s == 403), f"{s} {b}")
    p = hub.panel(cp1["id"])
    check("...the panel still reads, saying the registry could not be read", hub.domain_of(p, "MCA").get("state") == "STATED"
          and p.get("registryNote"), json.dumps(p.get("registryNote")))
    check("throughout, the counterparty master is byte-identical", master_snapshot(stack, cp1["id"]) == before_master, "")


def main():
    print("== e2e_connector_hub: D3 — provider registry, egress, quota / cost, fallback, freshness, NOT_STATED ==")
    stub = XS.Stub()
    per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"},
           "origination": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
    stack = H.Stack(["counterparty", "origination"], {}, "connector-hub", per_service_env=per)
    try:
        stack.start()
        run(stack, stub)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("the suite ran to completion", False, f"{type(e).__name__}: {e}")
    finally:
        stack.stop()
        stub.stop()
    print(f"\n== e2e_connector_hub: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
