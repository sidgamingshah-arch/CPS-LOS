#!/usr/bin/env python3
"""
Theme U — external data sources as CONFIGURATION (counterparty-service /api/external-data, config-service masters).

The connector hub reads its domains from the maker-checker EXTERNAL_DATA_DOMAIN master instead of a code list. This
suite proves, on a PRIVATE stack (config, counterparty) over its own temp HELIX_DATA_DIR with every *_SERVICE_URL
pinned, and the contract stub scripts/external_data_stub.py on an OS-assigned port (no real provider):

  1. the eight D3 domains are seeded exactly as the former code list stated them (label, source system, owner,
     identifiers, path, served-from-record, landing connector = their own code), next to the shipped Theme U domains;
  2. the domain master's payload gate (400 with the reason) and maker-checker;
  3. a NEW domain added purely as configuration — a domain record, a provider record, a routing record, all
     maker-checker — is called end to end on the stub: evidence stored before parsing, its facts landed typed, an
     optional fact the provider did not state is absent (never 0), a required one missing makes the answer unusable
     (NOT_STATED), NO_RECORD is a stated absence, the facts of record read back;
  4. refusals before any byte leaves: an unknown domain (400), an unapproved provider (409), an unlisted host, a domain
     scoped to another jurisdiction (409), an undeclared / mis-shaped identifier (400);
  5. real-time screening: a named person's act; the answer lands through the EXISTING screening connector (hits OPEN,
     SCREENING_INGESTED), a replay is idempotent, a potential match is stated, an outage is NOT_PERFORMED — never clear;
     a replay is a repeat of the CURRENT result only (match, no match, the same match again lands and opens its hit;
     an identical re-ask stays a DUPLICATE), and a long vendor reference never cuts the result hash off the key;
     a request-entered identifier is recorded MASKED on the record and the call, such a request is never served
     from a stored record, a record asked on one is never served in place of a fresh call, and under ONE provider
     reference a different subject lands while an identical re-ask is a DUPLICATE (section 3);
  6. the domain registry unreadable (config-service down) refuses a fetch with nothing sent.
Throughout, the counterparty master is byte-identical (nothing here writes it).

Run:  python3 scripts/e2e_data_sources_config.py        (needs: mvn -DskipTests clean package)
"""
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ai_safety_harness as H  # noqa: E402
import external_data_stub as XS  # noqa: E402
import e2e_connector_hub as D3  # noqa: E402  (its helpers only; importing does not run it)

R = H.Results()
check = R.check
XD = "/api/external-data"
D3_DOMAINS = {
    # code: (label, sourceSystem, owner, identifiers, path) — the former ExternalData.Domain enum (e38f9ee), verbatim
    "MCA": ("MCA company master and charges", "CORPORATE_REGISTRY", "COUNTERPARTY", ["cin", "registrationNo"], "/v1/mca"),
    "CIBIL": ("Commercial bureau report (CIBIL)", "CREDIT_BUREAU", "COUNTERPARTY", ["pan", "cin"], "/v1/cibil"),
    "CRILC": ("CRILC large-credit repository", "CREDIT_BUREAU", "COUNTERPARTY", ["pan", "cin"], "/v1/crilc"),
    "GSTN": ("GSTN returns", "GST_TAX", "ORIGINATION", ["gstin"], "/v1/gstn"),
    "AA": ("Account Aggregator bank statement", "ACCOUNT_AGGREGATOR", "ORIGINATION", ["consentHandle"], "/v1/aa"),
    "LITIGATION": ("Litigation search", "LITIGATION_REGISTRY", "COUNTERPARTY", ["legalName"], "/v1/litigation"),
    "RATING": ("External credit ratings", "RATING_AGENCY", "COUNTERPARTY", ["legalName"], "/v1/rating"),
    "NEWS": ("News and adverse media", "NEWS_MEDIA", "COUNTERPARTY", ["legalName"], "/v1/news"),
}
NEW = "XT_REGISTRY"


def msg(b):
    return json.dumps(b) if not isinstance(b, str) else b


def xt_sample(subject, mode):
    """The suite's own registry: 'adverse' omits the REQUIRED legalName (an unusable answer)."""
    reg = {"status": "ACTIVE", "registeredOn": "2012-05-01"}
    if mode != "adverse":
        reg["legalName"] = subject.get("legalName")
    return {"registry": reg}   # capital is deliberately NOT stated: an optional fact absent, never 0


def domain_payload(**over):
    p = {"label": "Test registry (configured by the suite)", "sourceSystem": "CORPORATE_REGISTRY",
         "owner": "COUNTERPARTY", "landingConnector": "FACTS", "identifiers": ["regNo"],
         "identifierTypes": [{"key": "regNo", "label": "Registration number", "pattern": "^[A-Z0-9]{6,24}$",
                              "source": "COUNTERPARTY", "field": "registrationNo"},
                             {"key": "branchCode", "label": "Branch code", "pattern": "^[0-9]{3}$", "source": "REQUEST"}],
         "evidence": {"store": "DMS", "retain": "EXACT_BYTES", "scan": True},
         "freshness": {"servedFromRecord": True, "maxRefreshDays": 30},
         "facts": [{"key": "legalName", "path": "registry.legalName", "type": "TEXT", "required": True, "label": "Name"},
                   {"key": "status", "path": "registry.status", "type": "TEXT", "required": True, "label": "Status"},
                   {"key": "registeredOn", "path": "registry.registeredOn", "type": "DATE", "required": False},
                   {"key": "paidUpCapital", "path": "capital.paidUp", "type": "NUMBER", "required": False}],
         "illustrative": True, "note": "e2e_data_sources_config"}
    p.update(over)
    return p


def run(stack, stub):
    hub = D3.Hub(stack, stub)
    cfg, cp_url = hub.cfg, hub.cp
    D3.seed_actor(cfg, "ai.fetch.agent", "Fetch agent (regression)", ["AI_AGENT", "RM"])
    cp1 = D3.make_cp(stack, "Config Source Steel Pvt Ltd")
    reg = cp1.get("registrationNo")
    before = D3.master_snapshot(stack, cp1["id"])

    print("\n-- 1. the eight D3 domains, seeded byte-identical, beside the configured Theme U domains --")
    s, doms = H.call(cp_url, "GET", f"{XD}/domains")
    by = {d["domain"]: d for d in doms or []} if s == 200 else {}
    for code, (label, src, owner, ids, path) in D3_DOMAINS.items():
        d = by.get(code) or {}
        check(f"{code}: label, source, owner, identifiers, path and connector as the former code list",
              d.get("label") == label and d.get("source") == src and d.get("owner") == owner
              and d.get("identifiers") == ids and d.get("defaultPath") == path and d.get("landingConnector") == code
              and d.get("servedFromRecord") is True and d.get("identifierTypes") == [] and d.get("facts") == []
              and d.get("illustrative") is False, json.dumps(d)[:300])
    check("the D3 domains come first, in the former order", [d["domain"] for d in doms or []][:8] == list(D3_DOMAINS),
          str([d["domain"] for d in doms or []]))
    check("the Theme U domains are configured beside them (SCREENING_RT, BH_CR_REGISTRY, BH_CREDIT_BUREAU, BH_EKYC)",
          {"SCREENING_RT", "BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC"} <= set(by), str(sorted(by)))
    check("...the Bahrain ones scoped to BH-CBB, SCREENING_RT global and not served from a stored record",
          all(by.get(c, {}).get("jurisdictions") == ["BH-CBB"] for c in ("BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC"))
          and by.get("SCREENING_RT", {}).get("servedFromRecord") is False
          and by.get("SCREENING_RT", {}).get("landingConnector") == "SCREENING", "")
    prov = hub.providers()
    shipped = {c: prov.get("STUB_" + c) for c in ("SCREENING_RT", "BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC")}
    check("each configured domain ships ONE contract-stub provider, NOT approved and NOT connected",
          all(v and v["approved"] is False and v["connected"] is False and v["callable"] is False for v in shipped.values()),
          json.dumps(shipped)[:300])

    print("\n-- 2. the domain master: payload gate and maker-checker --")
    bad = [
        ("a lower-case key", "xt_bad", domain_payload()),
        ("a built-in connector borrowed by another code", "XT_BORROW", domain_payload(landingConnector="MCA")),
        ("a FACTS domain on the screening source", "XT_SANCT", domain_payload(sourceSystem="SANCTIONS_SCREENING")),
        ("a FACTS domain with no required fact", "XT_NOREQ",
         domain_payload(facts=[{"key": "status", "path": "registry.status", "type": "TEXT", "required": False}])),
        ("a weakened evidence rule", "XT_EVID", domain_payload(evidence={"store": "NONE", "retain": "PARSED", "scan": False})),
        ("cpsReference as a provider identifier", "XT_CPSREF", domain_payload(identifiers=["cpsReference"])),
        ("an identifier the record does not declare", "XT_UNDECL", domain_payload(identifiers=["passport"])),
        ("an unknown fact type", "XT_TYPE",
         domain_payload(facts=[{"key": "legalName", "path": "registry.legalName", "type": "MONEY", "required": True}])),
        ("a refresh cap out of range", "XT_FRESH", domain_payload(freshness={"servedFromRecord": True, "maxRefreshDays": 0})),
        ("a malformed jurisdiction", "XT_JUR", domain_payload(jurisdictions=["bahrain"])),
    ]
    for label, key, payload in bad:
        s, b = D3.submit_master(cfg, "EXTERNAL_DATA_DOMAIN", key, payload)
        check(f"the domain gate refuses {label} (400)", s == 400 and "EXTERNAL_DATA_DOMAIN" in msg(b), f"{s} {msg(b)[:200]}")
    s, rec = D3.submit_master(cfg, "EXTERNAL_DATA_DOMAIN", NEW, domain_payload())
    s2, _ = D3.approve(cfg, rec, checker="config.admin")
    check("a domain record is maker-checker: its maker cannot approve it", s == 200 and s2 in (400, 403, 409), f"{s} {s2}")
    s, b = hub.fetch(cp1["id"], NEW)
    check("...while it is pending the domain is unknown to the hub (400) and nothing is sent",
          s == 400 and "EXTERNAL_DATA_DOMAIN_UNKNOWN" in msg(b) and not stub.hits(), f"{s} {msg(b)[:200]}")
    s3, _ = D3.approve(cfg, rec)
    check("...a second person approves it (ACTIVE)", s3 == 200, f"{s3}")
    s, b = D3.submit_master(cfg, "EXTERNAL_DATA_PROVIDER", "XT_WRONG", dict(hub.provider("XT_WRONG", "WEATHER", "x")))
    check("a provider for a domain that is not governed is refused (400)", s == 400, f"{s} {msg(b)[:200]}")
    st, rec = H.call(cfg, "POST", "/api/masters/EXTERNAL_DATA_DOMAIN",
                     {"recordKey": "MCA", "jurisdiction": "BH-CBB",
                      "payload": dict(domain_payload(), label="MCA override (must not be served)", landingConnector="FACTS")},
                     actor="config.admin")
    if st == 200:
        D3.approve(cfg, rec)
    _, doms2 = H.call(cp_url, "GET", f"{XD}/domains")
    mca = next((d for d in doms2 or [] if d.get("domain") == "MCA"), {})
    check("a jurisdiction override of a domain record is never served: MCA keeps its one definition",
          mca.get("label") == D3_DOMAINS["MCA"][0] and mca.get("landingConnector") == "MCA", f"{st} {json.dumps(mca)[:200]}")

    print("\n-- 3. the configured domain, end to end on the stub --")
    XS.EXTRA["xt_registry"] = xt_sample
    s, b = hub.fetch(cp1["id"], NEW)
    check("with no provider routed the fetch is refused (409) and nothing is sent", s == 409 and not stub.hits(),
          f"{s} {msg(b)[:200]}")
    hub.put_provider("XT_LOCAL", NEW, "xtlocal", host="localhost", coverage="Test registry (suite)")
    hub.route(NEW, ["XT_LOCAL"])
    s, b = hub.fetch(cp1["id"], NEW)
    check("an approved provider on a host NOT on the DATA egress list is refused before any byte leaves",
          s in (409, 403) and "EGRESS" in msg(b).upper() and not stub.hits("xtlocal"), f"{s} {msg(b)[:200]}")
    hub.put_provider("XT_UNAPPROVED", NEW, "xtun", approved=False, coverage="Test registry (suite)")
    hub.route(NEW, ["XT_UNAPPROVED"])
    s, b = hub.fetch(cp1["id"], NEW)
    check("an unapproved provider -> 409 EXTERNAL_DATA_PROVIDER_NOT_APPROVED, nothing sent",
          s == 409 and "NOT_APPROVED" in msg(b) and not stub.hits("xtun"), f"{s} {msg(b)[:200]}")
    # the provider's refresh policy (90 days) is longer than the domain's cap (freshness.maxRefreshDays 30): every
    # record view states the capped 30 (F3)
    hub.put_provider("XT_ALPHA", NEW, "xtalpha", coverage="Test registry (suite)", ccy="USD", refresh=90)
    hub.route(NEW, ["XT_ALPHA"])
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"passport": "X1"}})
    check("an identifier the domain does not declare -> 400, nothing sent",
          s == 400 and "EXTERNAL_DATA_IDENTIFIER_UNKNOWN" in msg(b) and not stub.hits("xtalpha"), f"{s} {msg(b)[:200]}")
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"branchCode": "12AB"}})
    check("a request identifier without the governed shape -> 400, the value not echoed, nothing sent",
          s == 400 and "EXTERNAL_DATA_IDENTIFIER_INVALID" in msg(b) and "12AB" not in msg(b) and not stub.hits("xtalpha"),
          f"{s} {msg(b)[:200]}")
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"branchCode": "042"}})
    rec1 = (b or {}).get("record") or {}
    summ = rec1.get("summary") or {}
    check("the configured domain LANDS through the governed FACTS mapping",
          s == 200 and b.get("outcome") == "LANDED" and b.get("state") == "STATED" and rec1.get("resultStatus") == "FOUND",
          f"{s} {msg(b)[:300]}")
    check("...its facts typed as the record declares (name, status, the date)",
          summ.get("legalName") == cp1["legalName"] and summ.get("status") == "ACTIVE"
          and summ.get("registeredOn") == "2012-05-01", json.dumps(summ))
    check("...an optional fact the provider did not state is ABSENT (never 0), with a warning",
          "paidUpCapital" not in summ and any("paidUpCapital" in w for w in (b.get("warnings") or rec1.get("warnings") or [])),
          json.dumps(b)[:400])
    hit = (stub.hits("xtalpha") or [{}])[-1]
    subj = (hit.get("body") or {}).get("subject") or {}
    check("...the request carried the declared identifiers (the master's regNo and the entered branch code)",
          subj.get("regNo") == reg and subj.get("branchCode") == "042", json.dumps(subj))
    check("...the answer's exact bytes are the evidence (sha256 + a stored DMS document)",
          rec1.get("evidenceSha256") and rec1.get("evidenceStoredDocumentId"), json.dumps(rec1)[:300])
    s, f = H.call(cp_url, "GET", f"{XD}/facts?counterpartyRef={H.q(cp1['reference'])}&domain={NEW}")
    check("the facts of record read back (STATED, the domain version and source system named)",
          s == 200 and f.get("state") == "STATED" and (f.get("record") or {}).get("summary") == summ
          and f.get("sourceSystem") == "CORPORATE_REGISTRY" and f.get("domainVersion"), f"{s} {msg(f)[:300]}")
    s, one = H.call(cp_url, "GET", f"{XD}/records/{rec1.get('id')}")
    _, fr = H.call(cp_url, "GET", f"{XD}/freshness")
    fr_row = next((x for x in (fr or {}).get("records") or [] if x.get("recordId") == rec1.get("id")), {})
    _, hist = H.call(cp_url, "GET", f"{XD}/counterparties/{cp1['id']}/history?domain={NEW}")
    check("(F3) the domain's refresh cap (30 days, under the provider's 90) on the landing, the record, the book-wide"
          " freshness monitor and the history",
          (rec1.get("freshness") or {}).get("refreshDays") == 30 and (f.get("record") or {}).get("freshness", {}).get("refreshDays") == 30
          and ((one or {}).get("freshness") or {}).get("refreshDays") == 30 and fr_row.get("refreshDays") == 30
          and ((hist or [{}])[0].get("freshness") or {}).get("refreshDays") == 30,
          json.dumps([(rec1.get("freshness") or {}).get("refreshDays"), ((one or {}).get("freshness") or {}).get("refreshDays"),
                      fr_row.get("refreshDays"), ((hist or [{}])[0].get("freshness") or {}).get("refreshDays")]))
    s, f = H.call(cp_url, "GET", f"{XD}/facts?counterpartyRef={H.q(cp1['reference'])}&domain=NO_SUCH")
    check("facts of an unknown domain -> 400", s == 400, f"{s} {msg(f)[:200]}")
    check("...the record names the request-entered identifier it was asked on, MASKED (a 3-character value wholly)",
          rec1.get("subjectIdentifierType") == "branchCode" and rec1.get("subjectMasked") == "***"
          and rec1.get("subjectSource") == "REQUEST", json.dumps({k: rec1.get(k) for k in ("subjectIdentifierType",
                                                                                          "subjectMasked")}))
    call1 = next((c for c in hub.calls(counterpartyRef=cp1["reference"]) if c.get("recordId") == rec1.get("id")), {})
    check("...and so does its call-log row", call1.get("subjectIdentifierType") == "branchCode"
          and call1.get("subjectMasked") == "***", json.dumps(call1)[:300])
    # Theme U (F4): a record is served from the store only when it was asked on the counterparty's own identifiers, and
    # only to a request on them. The stub answers every cp1 ask under ONE provider reference (its master regNo), so
    # telling the subjects apart is the hub's job, never the reference's.
    s, b = hub.fetch(cp1["id"], NEW)
    rec_m = (b or {}).get("record") or {}
    check("a fetch on the master's identifiers after a landing asked on a request-entered branch code is a FRESH call"
          " (that record is never served in its place) and lands, under the same reference, with no subject",
          s == 200 and b.get("outcome") == "LANDED" and len(stub.hits("xtalpha")) == 2
          and "branchCode" not in ((stub.hits("xtalpha")[-1].get("body") or {}).get("subject") or {})
          and "subjectMasked" not in rec_m and "subjectIdentifierType" not in rec_m
          and rec_m.get("id") != rec1.get("id") and rec_m.get("providerReference") == rec1.get("providerReference"),
          f"{s} {(b or {}).get('outcome')} {len(stub.hits('xtalpha'))} {json.dumps(rec_m)[:200]}")
    s, b = hub.fetch(cp1["id"], NEW)
    check("...a second fetch inside the refresh window, on the master's identifiers, is served from THAT record (no call)",
          s == 200 and b.get("outcome") == "SERVED_FROM_RECORD" and (b.get("record") or {}).get("id") == rec_m.get("id")
          and len(stub.hits("xtalpha")) == 2, f"{s} {(b or {}).get('outcome')} {len(stub.hits('xtalpha'))}")
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"branchCode": "077"}})
    rec_e = (b or {}).get("record") or {}
    check("a request carrying a request-entered identifier is always a FRESH governed call, never SERVED_FROM_RECORD",
          s == 200 and b.get("outcome") != "SERVED_FROM_RECORD" and len(stub.hits("xtalpha")) == 3
          and ((stub.hits("xtalpha")[-1].get("body") or {}).get("subject") or {}).get("branchCode") == "077",
          f"{s} {(b or {}).get('outcome')} {len(stub.hits('xtalpha'))}")
    check("...under the same provider reference it LANDS (a different subject from the CURRENT record), masked, CURRENT",
          b.get("outcome") == "LANDED" and rec_e.get("subjectMasked") == "***" and rec_e.get("recordState") == "CURRENT"
          and rec_e.get("id") not in (rec1.get("id"), rec_m.get("id"))
          and rec_e.get("providerReference") == rec1.get("providerReference"), json.dumps(rec_e)[:300])
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"branchCode": "077"}})
    check("...an identical re-ask is a fresh call and a DUPLICATE of that CURRENT record (nothing new lands)",
          s == 200 and b.get("outcome") == "DUPLICATE" and (b.get("record") or {}).get("id") == rec_e.get("id")
          and len(stub.hits("xtalpha")) == 4, f"{s} {(b or {}).get('outcome')} {len(stub.hits('xtalpha'))}")
    s, b = hub.fetch(cp1["id"], NEW)
    check("...and with a record asked on a request-entered identifier CURRENT, a master-only fetch is again a fresh call",
          s == 200 and b.get("outcome") == "LANDED" and len(stub.hits("xtalpha")) == 5
          and "subjectMasked" not in ((b.get("record") or {})), f"{s} {(b or {}).get('outcome')} {len(stub.hits('xtalpha'))}")
    s, b = hub.fetch(cp1["id"], NEW, {"identifiers": {"branchCode": "12AB"}})
    check("...an invalid one is refused before a stored record could be served (400, nothing sent)",
          s == 400 and "EXTERNAL_DATA_IDENTIFIER_INVALID" in msg(b) and len(stub.hits("xtalpha")) == 5, f"{s} {msg(b)[:200]}")
    cp2 = D3.make_cp(stack, "Config Source Second Ltd")
    stub.set("xtalpha", mode="adverse")
    s, b = hub.fetch(cp2["id"], NEW)
    check("an answer missing a REQUIRED fact is unusable: nothing lands, the domain is NOT_STATED",
          b.get("outcome") != "LANDED" and b.get("state") == "NOT_STATED", f"{s} {msg(b)[:300]}")
    stub.set("xtalpha", mode="no_record")
    s, b = hub.fetch(cp2["id"], NEW, {"force": True})
    check("a provider's NO_RECORD lands as a stated absence (STATED, NO_RECORD), not NOT_STATED",
          s == 200 and b.get("outcome") == "LANDED" and (b.get("record") or {}).get("resultStatus") == "NO_RECORD",
          f"{s} {msg(b)[:300]}")
    stub.set("xtalpha", mode="ok")
    pan = hub.panel(cp1["id"])
    names = [d.get("domain") for d in pan.get("domains") or []]
    check("the counterparty panel lists the configured domain, and NOT the BH-CBB-scoped ones for an IN-RBI party",
          NEW in names and not ({"BH_CR_REGISTRY", "BH_CREDIT_BUREAU", "BH_EKYC"} & set(names)), str(names))
    xt_row = hub.domain_of(pan, NEW)
    check("(F5) the panel row names the identifier a person enters with the request (key and label only, no pattern),"
          " optional while the master supplies another; a D3 row carries none",
          xt_row.get("requestIdentifiers") == [{"key": "branchCode", "label": "Branch code"}]
          and xt_row.get("requestIdentifierRequired") is False and "pattern" not in json.dumps(xt_row.get("requestIdentifiers"))
          and "requestIdentifiers" not in hub.domain_of(pan, "MCA"),
          json.dumps({k: xt_row.get(k) for k in ("requestIdentifiers", "requestIdentifierRequired")}))

    print("\n-- 4. refusals before any byte leaves --")
    n = len(stub.hits())
    s, b = hub.fetch(cp1["id"], "WEATHER")
    check("an unknown domain -> 400 naming the governed domains", s == 400 and "EXTERNAL_DATA_DOMAIN_UNKNOWN" in msg(b),
          f"{s} {msg(b)[:200]}")
    s, b = hub.fetch(cp1["id"], "BH_CR_REGISTRY")
    check("a domain scoped to BH-CBB for an IN-RBI counterparty -> 409 EXTERNAL_DATA_DOMAIN_OUT_OF_SCOPE",
          s == 409 and "OUT_OF_SCOPE" in msg(b), f"{s} {msg(b)[:200]}")
    s, b = hub.fetch(cp1["id"], NEW, actor="ai.fetch.agent")
    check("an AI agent -> 403", s == 403, f"{s} {msg(b)[:200]}")
    check("...and the stub received nothing for any of them", len(stub.hits()) == n, "")

    print("\n-- 5. real-time screening: the existing screening connector, idempotent, an outage never clear --")
    rt = f"{XD}/counterparties/{cp1['id']}/screening/realtime"
    s, b = H.call(cp_url, "POST", rt, {}, actor=None)
    check("no X-Actor -> 400", s == 400, f"{s} {msg(b)[:200]}")
    s, b = H.call(cp_url, "POST", rt, {}, actor="ai.fetch.agent")
    check("an AI agent -> 403 (a screening request is a named person's act)", s == 403, f"{s} {msg(b)[:200]}")
    s, b = H.call(cp_url, "POST", rt, {"domain": "MCA"}, actor="analyst.user")
    check("a domain that does not land through screening -> 400 EXTERNAL_DATA_NOT_SCREENING",
          s == 400 and "EXTERNAL_DATA_NOT_SCREENING" in msg(b), f"{s} {msg(b)[:200]}")
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    ev = [e for e in H.audit(stack, "counterparty", "Counterparty", cp1["reference"])
          if e.get("eventType") == "SCREENING_REALTIME_NOT_PERFORMED"]
    check("with the shipped stub unapproved: refused 409 NOT_APPROVED, nothing sent, recorded NOT_PERFORMED — never clear",
          s == 409 and "NOT_APPROVED" in msg(b) and not stub.hits("screenalpha") and len(ev) == 1,
          f"{s} {msg(b)[:300]} {len(ev)}")
    hits_before = H.call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening")[1] or []
    hub.put_provider("SCREEN_ALPHA", "SCREENING_RT", "screenalpha", coverage="Global lists (suite)", ccy="USD", refresh=1)
    hub.route("SCREENING_RT", ["SCREEN_ALPHA"])
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    sc = (b or {}).get("screening") or {}
    check("a clean answer: SCREENED, NO_MATCH, 0 matches, landed through the screening connector",
          s == 200 and sc.get("state") == "SCREENED" and sc.get("result") == "NO_MATCH" and sc.get("matches") == 0
          and (b.get("screeningIngestion") or {}).get("accepted") is True
          and (b.get("screeningIngestion") or {}).get("duplicate") is False,
          f"{s} {msg(b)[:400]}")
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    sc = (b or {}).get("screening") or {}
    check("the same answer again is an idempotent replay (duplicate, nothing new ingested)",
          s == 200 and sc.get("duplicate") is True, f"{s} {msg(b)[:300]}")
    # the SAME provider reference (version 1) with a NEW answer: a screening is point-in-time, so this must land, not
    # be read as a replay of the clean answer (the review finding: a persistent vendor case id)
    stub.set("screenalpha", mode="match")
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    sc = (b or {}).get("screening") or {}
    hits_after = H.call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening")[1] or []
    new_hits = [h for h in hits_after if h.get("id") not in {x.get("id") for x in hits_before}]
    check("a potential match is stated (POTENTIAL_MATCH) and lands as ONE OPEN hit for a named person to dispose of",
          s == 200 and sc.get("result") == "POTENTIAL_MATCH" and len(new_hits) == 1
          and new_hits[0].get("disposition") == "OPEN" and new_hits[0].get("listSource") == "OFAC",
          f"{s} {msg(b)[:300]} {json.dumps(new_hits)[:300]}")
    ev = [e for e in H.audit(stack, "counterparty", "Counterparty", cp1["reference"]) if e.get("eventType") == "SCREENING_INGESTED"]
    check("...SCREENING_INGESTED on the trail (the existing connector's own event)", len(ev) >= 1, str(len(ev)))
    stub.set("screenalpha", mode="down", version=3)
    n_hits = len(hits_after)
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    sc = (b or {}).get("screening") or {}
    check("the provider down: NOT_PERFORMED, clear false, the reason stated — not a clean result",
          s == 200 and sc.get("state") == "NOT_PERFORMED" and sc.get("clear") is False and sc.get("reason"),
          f"{s} {msg(b)[:300]}")
    check("...no hit was added or cleared", len(H.call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening")[1] or []) == n_hits, "")
    ev = [e for e in H.audit(stack, "counterparty", "Counterparty", cp1["reference"])
          if e.get("eventType") == "SCREENING_REALTIME_NOT_PERFORMED"]
    check("...audited SCREENING_REALTIME_NOT_PERFORMED (SYSTEM), once more", len(ev) == 2
          and all(e.get("actorType") == "SYSTEM" for e in ev), str(ev)[:200])
    stub.set("screenalpha", mode="ok")

    print("\n-- 5b. a replay is a repeat of the CURRENT result only; a long vendor reference keeps its result hash --")

    def screen():
        st, body = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
        return st, body or {}, (body or {}).get("screening") or {}, (body or {}).get("record") or {}

    def hits_now():
        return H.call(cp_url, "GET", f"/api/counterparties/{cp1['id']}/screening")[1] or []

    def new_open(before):
        seen = {x.get("id") for x in before}
        return [h for h in hits_now() if h.get("id") not in seen and h.get("disposition") == "OPEN"]

    stub.set("screenalpha", mode="match", version=4)
    h0 = hits_now()
    s, b, sc, r_match = screen()
    check("(F2) answer 1, a match: lands, one OPEN hit", s == 200 and b.get("outcome") == "LANDED"
          and sc.get("result") == "POTENTIAL_MATCH" and len(new_open(h0)) == 1, f"{s} {msg(b)[:300]}")
    stub.set("screenalpha", mode="ok")
    h1 = hits_now()
    s, b, sc, r_clear = screen()
    check("(F2) answer 2, no match: lands and is CURRENT (the match SUPERSEDED), no hit",
          s == 200 and b.get("outcome") == "LANDED" and sc.get("result") == "NO_MATCH" and r_clear.get("recordState") == "CURRENT"
          and not new_open(h1), f"{s} {msg(b)[:300]}")
    stub.set("screenalpha", mode="match")
    h2 = hits_now()
    s, b, sc, r_again = screen()
    check("(F2) answer 3, the SAME match as answer 1: a new screening result — it lands, CURRENT, and its hit opens",
          s == 200 and b.get("outcome") == "LANDED" and sc.get("duplicate") is False and sc.get("result") == "POTENTIAL_MATCH"
          and r_again.get("recordState") == "CURRENT" and r_again.get("id") not in (r_match.get("id"), r_clear.get("id"))
          and len(new_open(h2)) == 1 and (b.get("screeningIngestion") or {}).get("accepted") is True,
          f"{s} {msg(b)[:400]}")
    check("...keyed on the transition it makes (its result key @ the record it supersedes), under 200 characters",
          str(r_again.get("idempotencyKey") or "").endswith(f"@{r_clear.get('id')}")
          and str(r_again.get("idempotencyKey")).startswith(str(r_match.get("idempotencyKey")) + "@")
          and len(r_again.get("idempotencyKey")) <= 200, f"{r_again.get('idempotencyKey')} {r_match.get('idempotencyKey')}")
    s, f = H.call(cp_url, "GET", f"{XD}/facts?counterpartyRef={H.q(cp1['reference'])}&domain=SCREENING_RT")
    check("...the screening of record now reads the match (POTENTIAL_MATCH), not the superseded clear answer",
          s == 200 and ((f.get("record") or {}).get("summary") or {}).get("result") == "POTENTIAL_MATCH"
          and (f.get("record") or {}).get("id") == r_again.get("id"), f"{s} {msg(f)[:300]}")
    h3 = hits_now()
    s, b, sc, r_dup = screen()
    check("...an IDENTICAL re-ask is still a DUPLICATE: no new hit, the CURRENT record quoted",
          s == 200 and sc.get("duplicate") is True and b.get("outcome") == "DUPLICATE" and r_dup.get("id") == r_again.get("id")
          and r_dup.get("recordState") == "CURRENT" and len(hits_now()) == len(h3), f"{s} {msg(b)[:300]}")

    long_ref = "CASE-" + "7" * 190   # a persistent vendor case id: 'XDATA/<domain>/<provider>/' + it is over 200
    stub.set("screenalpha", mode="ok", reference=long_ref)
    s, b, sc, r_long = screen()
    k_long = str(r_long.get("idempotencyKey") or "")
    check("(F1) a clean answer under a 195-character vendor reference lands; its key fits (the reference hashed)",
          s == 200 and b.get("outcome") == "LANDED" and sc.get("result") == "NO_MATCH" and len(k_long) <= 200
          and "/sha256:" in k_long and "#" in k_long and long_ref not in k_long, f"{s} {k_long} {msg(b)[:200]}")
    check("...the raw reference stays on the record (as before)", r_long.get("providerReference") == long_ref[:120],
          str(r_long.get("providerReference"))[:80])
    stub.set("screenalpha", mode="match")
    h4 = hits_now()
    s, b, sc, r_long2 = screen()
    check("(F1) a NEW match under the SAME long reference lands (not a replay) and its hit opens",
          s == 200 and b.get("outcome") == "LANDED" and sc.get("result") == "POTENTIAL_MATCH" and sc.get("duplicate") is False
          and len(new_open(h4)) == 1 and r_long2.get("idempotencyKey") != k_long
          and len(r_long2.get("idempotencyKey") or "") <= 200, f"{s} {msg(b)[:300]}")
    s, b, sc, _ = screen()
    check("...and the identical re-ask under it is a DUPLICATE", s == 200 and sc.get("duplicate") is True, f"{s} {msg(b)[:200]}")
    stub.set("screenalpha", mode="ok", reference="")

    print("\n-- 6. the domain registry unreadable: nothing is sent --")
    n = len(stub.hits())
    for svc, proc in stack.procs:
        if svc == "config":
            proc.terminate()
            proc.wait(timeout=30)
    time.sleep(1.0)
    s, b = hub.fetch(cp1["id"], NEW, {"force": True})
    check("config-service down: the fetch is refused (502, or the fail-closed directory's 403) and nothing is sent",
          s in (502, 403) and len(stub.hits()) == n, f"{s} {msg(b)[:200]}")
    s, b = H.call(cp_url, "POST", rt, {}, actor="analyst.user")
    check("...a real-time screening request is refused or NOT_PERFORMED — never clear",
          len(stub.hits()) == n and (s in (502, 403) or ((b or {}).get("screening") or {}).get("clear") is False),
          f"{s} {msg(b)[:200]}")
    check("throughout, the counterparty master is byte-identical", D3.master_snapshot(stack, cp1["id"]) == before, "")


def main():
    print("== e2e_data_sources_config: Theme U — external data domains as governed configuration ==")
    stub = XS.Stub()
    per = {"counterparty": {"HELIX_DATA_EGRESS_ALLOWED_HOSTS": "127.0.0.1"}}
    stack = H.Stack(["counterparty", "origination"], {}, "data-sources-" + uuid.uuid4().hex[:4], per_service_env=per)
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
    print(f"\n== e2e_data_sources_config: {R.passed} passed, {R.failed} failed ==")
    sys.exit(1 if R.failed else 0)


if __name__ == "__main__":
    main()
