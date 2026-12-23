#!/usr/bin/env python3
"""
F3 — company and industry intelligence (decision-service /api/company-intel).

Through the gateway (HELIX_GATEWAY, default the integrated stack; `--private` boots its own stack with a scripted
provider — see scripts/_knowledge_harness.py). The suite makes a counterparty with a borrower profile naming key
customers / suppliers and a pending suit, screens it, makes it the anchor of a vendor supply-chain programme with
two spokes, and gives a rated deal project-finance milestones (one certified after its planned date, one overdue,
one ahead).

What is asserted:
  1. Gates: X-Actor required (400); an identity recognised only outside credit is refused (403); an unknown
     counterparty is a 404.
  2. Every section names its source and is READ or NOT_STATED with a reason — never a 0: the company master quoted
     from counterparty-service; the profile's facts; no group, no external rating and no bureau record are NOT_STATED;
     with nothing fetched, filings and charges are NOT_STATED with the external data panel's own reason; litigation
     states what the profile says with the court registry NOT_STATED.
  2b. The external data hub (U1e; scripts/external_data_stub.py on an OS-assigned port, two approved providers on
     127.0.0.1 — the DATA egress boot list — by maker-checker, retired in `finally`): a landed MCA record makes filings
     and charges READ with the panel's gateway path and the record quoted verbatim, a landed litigation search makes the
     court registry READ (the profile's statement kept); as of a day past the refresh policy each is STALE with the
     record still quoted; a provider's stated absence is NO_RECORD; a domain never fetched is NOT_STATED with the
     panel's reason; an unreadable panel (a private decision-service whose counterparty-service answers the hub's path
     503) is NOT_STATED with the read's reason and the profile is still 200.
  3. Value chain: the key customers / suppliers are the profile's, their share NOT_STATED; each programme spoke's share
     of the programme limit is its requested amount ÷ the limit, both in the programme's currency.
  4. Projects: the certified share of planned milestone amounts per currency, the days a milestone was certified after
     plan and the days one is overdue — each from the milestone record; physical progress and cost overrun NOT_STATED.
  5. Industry view: the book's concentration line for the sector is quoted verbatim from portfolio-service (or
     NOT_STATED); the sector's EWS counts re-count from the watchlist and exposure reads; AI CAM's guide is READ or
     NOT_STATED with a reason; AI CAM's signed-memo peers are NOT_STATED (service-only route).
  6. Narrative: advisory, from numbered facts each naming its source; a drafted narrative cites a fact in every
     sentence (with a scripted provider, an uncited draft / a figure the facts do not state abstains); the requester
     cannot review it (403); another person confirms it; a second review is 409; a rejection needs a reason (400).
  7. Safety contract: the deal's rating, pricing, capital, decisions, limits and status, the counterparty's KYC / RM /
     lifecycle and the milestones are byte-identical before and after every read, narrative and review.

Run:  python3 scripts/e2e_company_intelligence.py [--private]
"""
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, check, must, q  # noqa: E402
import external_data_stub as XS  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HUB_PATH = "/counterparty/api/external-data/counterparties"
STATES = ("READ", "NOT_STATED", "NO_RECORD", "STALE")

CI = "/decision/api/company-intel"
SUF = K.SUF
CUSTOMERS = [f"Northwind Motors {SUF}", f"Bharat Rail Works {SUF}"]
SUPPLIERS = [f"Shakti Castings {SUF}"]
SECTOR = "MANUFACTURING"  # mapped to an AI CAM industry (helix.aicam.industry-map), so the guide read is exercised
SUIT = f"Commercial suit 412 of 2025 before the Bombay High Court, claim under dispute ({SUF})"


def cp_state(cp_id, ref):
    _, cp = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    _, ms = call("GET", f"/decision/api/pf/{ref}/milestones")
    return K.canon({"cp": {k: (cp or {}).get(k) for k in ("kycStatus", "rmId", "lifecycleStatus", "riskRating", "groupId")},
                    "milestones": [(m.get("id"), m.get("status"), m.get("lieCertifiedAt")) for m in ms or []]})


def run(provider):
    today = dt.datetime.now(dt.timezone.utc).date()  # the service dates milestones in UTC
    print("\n-- 0. the counterparty, its programme and its project --")
    cp = K.make_cp("Intel", "rm.user", sector=SECTOR, profile={"keyCustomers": CUSTOMERS, "keySuppliers": SUPPLIERS,
                                                "pendingLitigation": SUIT, "natureOfBusiness": "Forgings and castings"})
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/screening/run", actor="compliance.officer")
    prog = must(*call("POST", "/origination/api/scf/programs", {"anchorRef": cp["reference"], "anchorName": cp["legalName"],
                                                                "programType": "VENDOR", "programLimit": 200_000_000,
                                                                "perSpokeCap": 80_000_000, "currency": "INR"}, actor="rm.user"), "scf programme")
    scf_ref = (prog.get("program") or prog).get("scfRef")
    for name, amt in ((f"Spoke One {SUF}", 50_000_000), (f"Spoke Two {SUF}", 30_000_000)):
        must(*call("POST", f"/origination/api/scf/programs/{scf_ref}/spokes", {"spokeRef": f"SPK-{name[-6:]}", "spokeName": name,
                                                                                "requestedAmount": amt}, actor="rm.user"), "spoke")
    ref = K.make_deal(cp)
    plan = [(1, "Site preparation", 40_000_000, (today - dt.timedelta(days=30)).isoformat()),
            (2, "Civil works", 60_000_000, (today - dt.timedelta(days=10)).isoformat()),
            (3, "Commissioning", 100_000_000, (today + dt.timedelta(days=90)).isoformat())]
    ms = []
    for seq, name, amt, date in plan:
        ms.append(must(*call("POST", f"/decision/api/pf/{ref}/milestones", {"facilityRef": "FAC-1", "sequence": seq, "name": name,
                                                                          "plannedAmount": amt, "currency": "INR", "plannedDate": date},
                             actor="credit.ops"), f"milestone {seq}"))
    must(*call("POST", f"/decision/api/pf/milestones/{ms[0]['id']}/certify", {"certificationRef": f"LIE-{SUF}", "note": "visit"},
               actor="lie.engineer"), "certify milestone 1")
    before = (K.figures_of_record(ref), cp_state(cp["id"], ref))

    print("\n-- 1. gates --")
    st, b = call("GET", f"{CI}/{cp['reference']}", actor=None)
    check("no X-Actor is refused 400", st == 400, f"{st} {b}")
    st, b = call("GET", f"{CI}/{cp['reference']}", actor="treasury.ops")
    check("an identity recognised only outside credit (TREASURY_OPS) is refused 403", st == 403, f"{st} {b}")
    st, b = call("GET", f"{CI}/CP-NOPE-{SUF}", actor="credit.officer")
    check("an unknown counterparty is a 404", st == 404, f"{st} {b}")

    print("\n-- 2. every section is READ or NOT_STATED, with its source --")
    st, p = call("GET", f"{CI}/{cp['reference']}", actor="credit.officer", timeout=300)
    must(st, p, "company profile")
    _, cpr = call("GET", f"/counterparty/api/counterparties/by-reference/{cp['reference']}")
    facts = p["company"]["facts"]
    check("the company master is quoted from counterparty-service", p["company"]["status"] == "READ"
          and all(facts.get(k) == cpr.get(k) for k in ("legalName", "reference", "segment", "sector", "kycStatus", "rmId"))
          and p["company"]["source"].startswith("/counterparty/"), K.canon(facts)[:300])
    sections = ["company", "profile", "ownership", "group", "screening", "externalRatings", "bureau", "filings", "charges",
                "litigation", "projects", "decisionMemory"]
    check("every section is READ, NOT_STATED, NO_RECORD or STALE", all(p.get(s, {}).get("status") in STATES for s in sections),
          {s: p.get(s, {}).get("status") for s in sections})
    check("a section that is not READ always states why", all(p[s].get("reason") for s in sections if p[s].get("status") != "READ"),
          {s: p[s].get("reason") for s in sections})
    check("the profile's facts are the borrower profile's", p["profile"]["status"] == "READ"
          and p["profile"]["facts"].get("natureOfBusiness") == "Forgings and castings", K.canon(p["profile"])[:300])
    check("no group, no external rating, no bureau record: each NOT_STATED (never empty-as-zero)",
          p["group"]["status"] == "NOT_STATED" and p["externalRatings"]["status"] == "NOT_STATED"
          and p["bureau"]["status"] == "NOT_STATED", K.canon({k: p[k] for k in ("group", "externalRatings", "bureau")})[:400])
    _, panel = call("GET", f"{HUB_PATH}/{cp['id']}")
    mca_reason = hub_domain(panel, "MCA").get("reason")
    check("nothing fetched: filings and charges are NOT_STATED with the external data panel's own reason, read from the hub",
          mca_reason and all(p[s]["status"] == "NOT_STATED" and mca_reason in p[s]["reason"]
                             and p[s]["source"] == f"{HUB_PATH}/{cp['id']}" for s in ("filings", "charges")),
          K.canon({s: p[s] for s in ("filings", "charges")})[:400])
    check("...and the hard-coded 'no connector is installed' sentence is gone",
          all("is installed" not in str(p[s].get("reason")) for s in ("filings", "charges", "litigation")), "")
    lit = p["litigation"]
    check("litigation states what the profile says; the court registry is NOT_STATED", lit["status"] == "READ"
          and lit.get("statedInProfile") == SUIT and lit.get("registry") == "NOT_STATED", K.canon(lit)[:300])
    check("screening is read from counterparty-service's screening record", p["screening"]["status"] == "READ"
          and isinstance(p["screening"].get("hits"), list), K.canon(p["screening"])[:200])

    hub_cases(cp, today)

    print("\n-- 3. value chain --")
    named = p["valueChain"]["named"]
    check("the key customers / suppliers are the profile's, their share NOT_STATED", named["keyCustomers"] == CUSTOMERS
          and named["keySuppliers"] == SUPPLIERS and named["shareOfRevenue"] == "NOT_STATED", K.canon(named)[:300])
    progs = {m["scfRef"]: m for m in p["valueChain"]["supplyChainProgrammes"].get("asAnchor", [])}
    m = progs.get(scf_ref, {})
    _, view = call("GET", f"/origination/api/scf/programs/{scf_ref}")
    limit = (view or {}).get("program", {}).get("programLimit")
    want = {s.get("spokeName"): round(100 * s["requestedAmount"] / limit, 2) for s in (view or {}).get("spokes", [])}
    got = {s.get("spokeName"): s.get("shareOfProgramLimitPct") for s in m.get("spokes", [])}
    check("each spoke's share of the programme limit is requested ÷ limit, in the programme's currency",
          m and m.get("currency") == "INR" and got == want and len(got) == 2, f"{got} vs {want}")

    print("\n-- 4. projects --")
    proj = next((x for x in p["projects"].get("projects", []) if x["applicationReference"] == ref), {})
    fin = {f["currency"]: f for f in proj.get("financialProgress", [])}.get("INR", {})
    check("the certified share is certified ÷ planned milestone amounts (INR)", fin and float(fin["plannedTotal"]) == 200_000_000
          and float(fin["certifiedTotal"]) == 40_000_000 and float(fin["certifiedSharePct"]) == 20.0, K.canon(fin))
    rows = {r["sequence"]: r for r in proj.get("milestones", [])}
    check("milestone 1 was certified 30 days after plan; milestone 2 is 10 days overdue; milestone 3 is neither",
          rows.get(1, {}).get("certifiedDaysAfterPlan") == 30 and rows.get(2, {}).get("overdueDays") == 10
          and "overdueDays" not in rows.get(3, {}) and proj.get("milestonesCertifiedLate") == 1 and proj.get("milestonesOverdue") == 1,
          K.canon(rows)[:400])
    check("physical progress and cost overrun are NOT_STATED (the LIE report figures are not held)",
          proj.get("physicalProgress") == "NOT_STATED" and proj.get("costOverrun") == "NOT_STATED", "")

    print("\n-- 5. the industry view --")
    st, ind = call("GET", f"{CI}/industry/{SECTOR}?jurisdiction=IN-RBI&segment=MID_CORPORATE", actor="credit.officer", timeout=300)
    must(st, ind, "industry view")
    _, conc = call("GET", "/portfolio/api/portfolio/concentration?jurisdiction=IN-RBI")
    line = next((l for l in (conc or {}).get("sector", []) if str(l.get("key")).upper() == SECTOR or str(l.get("label")).upper() == SECTOR), None)
    bc = ind["bookConcentration"]
    check("the book's concentration line is portfolio-service's, verbatim (or NOT_STATED with a reason)",
          (bc["status"] == "READ" and K.canon(bc["line"]) == K.canon(line) and bc["currency"] == conc.get("currency"))
          or (bc["status"] == "NOT_STATED" and line is None and bc.get("reason")), K.canon(bc)[:300])
    _, exps = call("GET", "/portfolio/api/portfolio/exposures")
    _, watch = call("GET", "/portfolio/api/portfolio/ews/watchlist")
    in_sector = [e for e in exps or [] if str(e.get("sector")).upper() == SECTOR]
    rows_in_sector = len(in_sector)
    refs = {str(e.get("applicationReference")).upper() for e in in_sector}
    sev = {}
    for w in watch or []:
        if str(w.get("applicationReference")).upper() in refs:
            sev[str(w.get("severity"))] = sev.get(str(w.get("severity")), 0) + 1
    check("the sector's EWS counts re-count from the watchlist and exposure reads", ind["ews"]["status"] == "READ"
          and ind["ews"]["signalsBySeverity"] == sev and ind["ews"]["bookedExposures"] == rows_in_sector, K.canon(ind["ews"])[:300])
    g = ind["aiCamGuide"]
    check("AI CAM's sector guide is READ with versioned guides, or NOT_STATED with a reason",
          (g["status"] == "READ" and all(x.get("versionNo", 0) > 0 for x in g.get("guides", [])))
          or (g["status"] == "NOT_STATED" and g.get("reason")), K.canon(g)[:300])
    check("AI CAM's signed-memo peer figures are NOT_STATED (service-only route)", ind["aiCamPeers"]["status"] == "NOT_STATED"
          and "service" in ind["aiCamPeers"]["reason"], "")

    print("\n-- 6. the narrative --")
    st, n = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=true", actor="credit.officer", timeout=300)
    must(st, n, "narrative")
    check("the narrative is advisory and rests on numbered facts, each naming its source", n.get("advisory") is True
          and n.get("mode") in ("DRAFTED", "FACTS_ONLY", "ABSTAINED") and n.get("facts")
          and all(f.get("source") for f in n["facts"]), K.canon(n)[:400])
    check("...the facts quote what the profile holds (the pending suit)", any(SUIT in f.get("quote", "") for f in n["facts"]), "")
    if n.get("mode") == "DRAFTED":
        check("...a drafted narrative cites a fact in every sentence", all(s.get("citations") for s in n.get("narrative") or []), "")
    st, b = call("POST", f"{CI}/narratives/{n['id']}/review", {"decision": "CONFIRM", "note": "ok"}, actor="credit.officer")
    check("the requester cannot review their own narrative (403)", st == 403 and "requester" in K.msg(b), f"{st} {b}")
    st, b = call("POST", f"{CI}/narratives/{n['id']}/review", {"decision": "CONFIRM", "note": "checked"}, actor=None)
    check("a review needs a named person (400)", st == 400, f"{st} {b}")
    st, c = call("POST", f"{CI}/narratives/{n['id']}/review", {"decision": "CONFIRM", "note": "checked against the file"}, actor="rm.user")
    check("another person confirms it", st == 200 and c.get("status") == "CONFIRMED" and c.get("reviewedBy") == "rm.user", f"{st} {c}")
    st, b = call("POST", f"{CI}/narratives/{n['id']}/review", {"decision": "REJECT", "note": "late"}, actor="rm.head")
    check("a second review is 409", st == 409, f"{st} {b}")
    st, n2 = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=false", actor="credit.officer", timeout=300)
    st, b = call("POST", f"{CI}/narratives/{(n2 or {}).get('id')}/review", {"decision": "REJECT"}, actor="rm.user")
    check("a rejection needs a reason (400)", st == 400, f"{st} {b}")
    ev = [e for e in K.audit("decision", "CompanyIntel", f"narrative-{n['id']}")]
    types = {e.get("eventType"): e.get("actorType") for e in ev}
    check("the trail carries the advisory draft and the HUMAN confirmation", "COMPANY_INTEL_NARRATIVE_DRAFTED" in types
          and types.get("COMPANY_INTEL_NARRATIVE_CONFIRMED") == "HUMAN", str(types))

    if provider:
        print("\n-- 6b. the citation rule on a real draft (scripted provider) --")
        provider.set("cited")
        st, d = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=false", actor="credit.officer", timeout=300)
        check("a cited draft is DRAFTED, every sentence citing a fact it quotes", d.get("mode") == "DRAFTED" and d.get("narrative")
              and all(s.get("citations") and all(c.get("quote") for c in s["citations"]) for s in d["narrative"]), K.canon(d)[:400])
        req = provider.since(0)[-1] if provider.since(0) else {}
        check("...the facts reached the model only inside document fences", "<document source=\"P1 · " in req.get("user", ""), "")
        for shape in ("uncited", "wrongfigure"):
            provider.set(shape)
            st, d = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=false", actor="credit.officer", timeout=300)
            check(f"a {shape} draft ABSTAINS and is not shown", d.get("mode") == "ABSTAINED" and d.get("narrative") is None
                  and d.get("facts"), K.canon(d)[:300])
        provider.set("cited")

    print("\n-- 7. nothing of record moved --")
    after = (K.figures_of_record(ref), cp_state(cp["id"], ref))
    moved = [k for k in before[0] if before[0][k] != after[0][k]] + (["counterparty/milestones"] if before[1] != after[1] else [])
    check("the deal's figures, decisions, limits and status, the counterparty's KYC / RM / lifecycle and the milestones are "
          "byte-identical after every read, narrative and review", not moved, str(moved))


# ---------------------------------------------------------------- 2b. the external data hub (U1e)

def hub_domain(panel, code):
    return next((d for d in (panel or {}).get("domains") or [] if d.get("domain") == code), {})


def govern(mtype, key, payload):
    rec = must(*call("POST", f"/config/api/masters/{mtype}", {"recordKey": key, "jurisdiction": None, "payload": payload},
                     actor="config.admin"), f"submit {mtype}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
                f"approve {mtype}/{key}")


def provider_payload(code, domain, prefix, port, approved=True):
    return {"providerName": f"{code} (contract stub)", "domain": domain, "baseUrl": f"http://127.0.0.1:{port}/{prefix}",
            "host": "127.0.0.1", "path": f"/v1/{domain.lower()}", "licenceReference": f"LIC-TEST-{code}",
            "coverage": "All Indian companies (test)", "quota": {"calls": 100, "period": "MONTH"}, "unitCost": 25.0,
            "currency": "INR", "refreshDays": 30, "approved": approved, "timeoutMs": 3000, "contractVersion": "1"}


def hub_cases(cp, today):
    print("\n-- 2b. filings, charges and litigation from the external data hub --")
    stub = XS.Stub()
    tag = SUF.lower()
    provs = {"MCA": (f"CI_MCA_{SUF}", f"cimca{tag}"), "LITIGATION": (f"CI_LIT_{SUF}", f"cilit{tag}")}
    try:
        for domain, (code, prefix) in provs.items():
            govern("EXTERNAL_DATA_PROVIDER", code, provider_payload(code, domain, prefix, stub.port))
        mca, lit = provs["MCA"][0], provs["LITIGATION"][0]
        must(*call("POST", f"{HUB_PATH}/{cp['id']}/MCA/fetch", {"providerCode": mca}, actor="analyst.user"), "fetch MCA")
        must(*call("POST", f"{HUB_PATH}/{cp['id']}/LITIGATION/fetch", {"providerCode": lit}, actor="analyst.user"), "fetch litigation")
        _, panel = call("GET", f"{HUB_PATH}/{cp['id']}")
        rec_m, rec_l = hub_domain(panel, "MCA").get("record") or {}, hub_domain(panel, "LITIGATION").get("record") or {}
        st, p = call("GET", f"{CI}/{cp['reference']}", actor="credit.officer", timeout=300)
        must(st, p, "company profile after the hub fetch")
        f, c, lt = p["filings"], p["charges"], p["litigation"]
        src = f"{HUB_PATH}/{cp['id']}"
        check("a landed MCA record: filings READ from the panel's gateway path, the company block quoted verbatim",
              f["status"] == "READ" and f["source"] == src and f.get("company") == rec_m.get("data", {}).get("company")
              and f.get("providerCode") == mca and f.get("recordId") == rec_m.get("id"), K.canon(f)[:400])
        check("...charges READ: the charge register and the open / satisfied counts quoted verbatim",
              c["status"] == "READ" and c.get("charges") == rec_m.get("data", {}).get("charges")
              and c.get("summary", {}).get("openCharges") == rec_m.get("summary", {}).get("openCharges"), K.canon(c)[:400])
        check("...with the record's provenance (licence, fetched-at, freshness) and its own read path",
              f.get("licenceReference") == rec_m.get("licenceReference") and f.get("fetchedAt") == rec_m.get("fetchedAt")
              and (f.get("freshness") or {}).get("status") == "FRESH"
              and f.get("recordSource") == f"/counterparty/api/external-data/records/{rec_m.get('id')}", K.canon(f)[:300])
        check("a landed litigation search: the court registry READ, the cases quoted verbatim, the profile's statement kept",
              lt["status"] == "READ" and lt.get("registry") == "READ" and lt.get("source") == src
              and lt.get("cases") == rec_l.get("data", {}).get("cases") and lt.get("statedInProfile") == SUIT, K.canon(lt)[:400])
        st, n = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=false", actor="credit.officer", timeout=300)
        prof_fact = [x for x in (n or {}).get("facts") or [] if SUIT in x.get("quote", "")]
        check("...the narrative's profile fact still names the profile read, not the registry", prof_fact
              and all(x.get("source", "").startswith("/counterparty/api/counterparties/") for x in prof_fact), K.canon(prof_fact)[:300])

        stale_day = (today + dt.timedelta(days=45)).isoformat()
        st, ps = call("GET", f"{CI}/{cp['reference']}?asOf={stale_day}", actor="credit.officer", timeout=300)
        must(st, ps, "company profile as of a later day")
        check("as of a day past the 30-day refresh policy, filings / charges and the court registry are STALE with a reason",
              all(ps[s]["status"] == "STALE" and "refresh" in (ps[s].get("reason") or "") for s in ("filings", "charges"))
              and ps["litigation"].get("registry") == "STALE" and "refresh" in (ps["litigation"].get("registryReason") or ""),
              K.canon({s: (ps[s]["status"], ps[s].get("reason"), ps[s].get("registry")) for s in ("filings", "charges", "litigation")})[:400])
        check("...a stale registry never hides the profile-stated suit: litigation READ from the profile",
              ps["litigation"]["status"] == "READ" and ps["litigation"].get("statedInProfile") == SUIT
              and "STALE" in (ps["litigation"].get("reason") or ""), K.canon(ps["litigation"])[:300])
        check("...the stale record is still quoted (never dropped)", ps["filings"].get("company") == f.get("company"), "")
        check("...the rest of the profile is unchanged by the day", K.canon(ps["company"]) == K.canon(p["company"]), "")
        st, b = call("GET", f"{CI}/{cp['reference']}?asOf=not-a-day", actor="credit.officer")
        check("an asOf that is not an ISO date is 400", st == 400, f"{st} {b}")

        # The court registry then answers NO_RECORD: the profile-stated suit still makes the section READ (from the
        # profile), the registry's own answer kept beside it, and the narrative keeps the profile's fact.
        stub.set(provs["LITIGATION"][1], mode="no_record", version=2)   # a new record, not a replay of v1
        must(*call("POST", f"{HUB_PATH}/{cp['id']}/LITIGATION/fetch", {"providerCode": lit, "force": True},
                   actor="analyst.user"), "fetch litigation no_record (forced: the first record is within its refresh policy)")
        st, pn = call("GET", f"{CI}/{cp['reference']}", actor="credit.officer", timeout=300)
        must(st, pn, "company profile after a NO_RECORD registry answer")
        ln = pn["litigation"]
        check("a registry NO_RECORD never hides a profile-stated suit: litigation READ from the profile, registry NO_RECORD",
              ln["status"] == "READ" and ln.get("registry") == "NO_RECORD" and ln.get("statedInProfile") == SUIT
              and ln.get("source", "").startswith("/counterparty/api/counterparties/") and "NO_RECORD" in (ln.get("reason") or ""),
              K.canon({k: v for k, v in ln.items() if k not in ("cases", "newsSignals")})[:600])
        st, n2 = call("POST", f"{CI}/{cp['reference']}/narrative?includeIndustry=false", actor="credit.officer", timeout=300)
        check("...and the narrative still carries the profile's litigation fact",
              any(SUIT in x.get("quote", "") for x in (n2 or {}).get("facts") or []), K.canon((n2 or {}).get("facts"))[:300])

        cp2 = K.make_cp("IntelNoRec", "rm.user", sector=SECTOR)
        stub.set(provs["MCA"][1], mode="no_record")
        must(*call("POST", f"{HUB_PATH}/{cp2['id']}/MCA/fetch", {"providerCode": mca}, actor="analyst.user"), "fetch MCA no_record")
        _, panel2 = call("GET", f"{HUB_PATH}/{cp2['id']}")
        st, p2 = call("GET", f"{CI}/{cp2['reference']}", actor="credit.officer", timeout=300)
        must(st, p2, "company profile (no record)")
        check("a provider's stated absence: filings and charges are NO_RECORD (a fact, never NOT_STATED), with a reason",
              all(p2[s]["status"] == "NO_RECORD" and p2[s].get("reason") and p2[s].get("resultStatus") == "NO_RECORD"
                  for s in ("filings", "charges")), K.canon({s: p2[s] for s in ("filings", "charges")})[:400])
        lit_reason = hub_domain(panel2, "LITIGATION").get("reason")
        check("a domain never fetched: litigation NOT_STATED with the panel's own reason",
              p2["litigation"]["status"] == "NOT_STATED" and lit_reason and lit_reason in p2["litigation"].get("reason", "")
              and p2["litigation"].get("registry") == "NOT_STATED", K.canon(p2["litigation"])[:300])

        outage_case(cp)
    finally:
        for domain, (code, prefix) in provs.items():
            try:
                govern("EXTERNAL_DATA_PROVIDER", code, provider_payload(code, domain, prefix, stub.port, approved=False))
            except BaseException as e:  # noqa: BLE001
                check(f"the test provider {code} was retired (approved: false)", False, str(e))
        stub.stop()


FAULT = "external data hub unavailable (test fault)"


def fault_proxy(upstream):
    """Forwards every request to counterparty-service, except the hub's paths, answered 503 with a message."""
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            if self.path.startswith("/api/external-data/"):
                body = json.dumps({"status": 503, "message": FAULT}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else None
            req = urllib.request.Request(upstream + self.path, data=data, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def outage_case(cp):
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the hub-outage case boots a private decision-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    proxy = fault_proxy("http://127.0.0.1:8082")
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": None, "origination": 8083, "risk": 8084, "decision": None,
              "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "counterparty":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "decision":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"   # the built-in modules: a released port, never a shared one
    data_dir = tempfile.mkdtemp(prefix="company-intel-outage-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = H.wait_health(port, 180)
        check("a private decision-service came up (its counterparty-service answers the hub's path 503)", up)
        if not up:
            return
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/company-intel/{q(cp['reference'])}", method="GET")
        req.add_header("X-Actor", "credit.officer")
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                st, p = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            st, p = e.code, {"raw": e.read().decode()[:300]}
        check("the hub unreadable: the profile is still 200 (the aggregation is fail-soft, never a 5xx)", st == 200, f"{st} {p}")
        if st != 200:
            return
        check("...filings, charges and the court registry are NOT_STATED with the upstream's own reason",
              p["filings"]["status"] == "NOT_STATED" and FAULT in (p["filings"].get("reason") or "")
              and p["charges"]["status"] == "NOT_STATED" and FAULT in (p["charges"].get("reason") or "")
              and p["litigation"].get("registry") == "NOT_STATED" and FAULT in (p["litigation"].get("registryReason") or ""),
              K.canon({s: (p[s]["status"], p[s].get("reason"), p[s].get("registryReason")) for s in ("filings", "charges", "litigation")})[:500])
        check("...no landed record is shown while the hub is unreadable", all(k not in p["filings"] for k in ("company", "recordId")), "")
        check("...the company master still reads from counterparty-service", p["company"]["status"] == "READ", "")
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        proxy.shutdown()
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    K.main_with("e2e_company_intelligence", run)
