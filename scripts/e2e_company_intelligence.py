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
     filings and charges are NOT_STATED naming the D3 connectors; litigation states what the profile says with the
     court registry NOT_STATED.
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
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, check, must, q  # noqa: E402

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
    check("every section is READ or NOT_STATED", all(p.get(s, {}).get("status") in ("READ", "NOT_STATED") for s in sections),
          {s: p.get(s, {}).get("status") for s in sections})
    check("a NOT_STATED section always states why", all(p[s].get("reason") for s in sections if p[s].get("status") == "NOT_STATED"),
          {s: p[s].get("reason") for s in sections})
    check("the profile's facts are the borrower profile's", p["profile"]["status"] == "READ"
          and p["profile"]["facts"].get("natureOfBusiness") == "Forgings and castings", K.canon(p["profile"])[:300])
    check("no group, no external rating, no bureau record: each NOT_STATED (never empty-as-zero)",
          p["group"]["status"] == "NOT_STATED" and p["externalRatings"]["status"] == "NOT_STATED"
          and p["bureau"]["status"] == "NOT_STATED", K.canon({k: p[k] for k in ("group", "externalRatings", "bureau")})[:400])
    check("filings and charges are NOT_STATED naming the D3 connectors", all(p[s]["status"] == "NOT_STATED" and "D3" in p[s]["reason"]
                                                                           for s in ("filings", "charges")), "")
    lit = p["litigation"]
    check("litigation states what the profile says; the court registry is NOT_STATED", lit["status"] == "READ"
          and lit.get("statedInProfile") == SUIT and lit.get("registry") == "NOT_STATED", K.canon(lit)[:300])
    check("screening is read from counterparty-service's screening record", p["screening"]["status"] == "READ"
          and isinstance(p["screening"].get("hits"), list), K.canon(p["screening"])[:200])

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


if __name__ == "__main__":
    K.main_with("e2e_company_intelligence", run)
