#!/usr/bin/env python3
"""
U3 lane c (c) — GST trading parties as a third, governed source of value-chain leads (F4).

Through the gateway (HELIX_GATEWAY, default the integrated stack), with the external data contract stub
(scripts/external_data_stub.py) on an OS-assigned port registered as a GSTN test provider (retired in `finally`). The
stub's GSTN answer is extended in-process with a `counterparties` list (customers and suppliers, each a GSTIN with a
valid check digit — computed by this suite's own twin of the platform's rule — a legal name, a taxable value and a
period). The OPPORTUNITY_SCORING policy is changed by maker-checker and restored in `finally`.

  A  The policy gate (submit 400): `sources` unknown, duplicated or empty; `gstnMinSharePct` without GSTN listed, 0, or
     over 100. The shipped policy states no `sources` (leads read as before).
  B  The GSTN record lands with its trading parties in canonical shape and the summary counts them per relation and
     sums their value per relation per currency; a party whose GSTIN fails its check digit makes the answer unusable,
     so nothing lands for that counterparty.
  C  Leads ON, no `sources` stated: no GSTN name is a candidate, the view carries no `sources` key, a GSTN party is 409
     LEAD_NOT_IN_VALUE_CHAIN with the pre-U3 text.
  D  `sources` [BORROWER_PROFILE, SCF_PROGRAMME, GSTN], `gstnMinSharePct` 20: the parties at or above 20 % of their
     relation's listed value are candidates (a party already a counterparty by GSTIN is not), each with the record id,
     provider, share and period in its evidence and no GSTIN anywhere; the profile's names stay candidates; a GSTN
     candidate proposes (PROPOSED, contacted false) and an RM head (not the proposer) approves it.
  E  `sources` [GSTN] only: the profile's names are not candidates and a profile name is 409 naming the sources.
  F  The source's state per counterparty: a record whose GSTIN is not the counterparty's own is GSTN_SUBJECT_MISMATCH,
     a counterparty with nothing landed NOT_STATED — each listed under sourcesNotRead, neither yielding a candidate.
  G  Origination unreadable (a private decision-service whose origination is a fault proxy): the view still answers,
     GSTN listed unreadable; a GSTN-only name is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE (never a silent 409).
  H  Nothing contacts anyone and nothing of record moves: the counterparty records are byte-identical.

  Round 2 (the integration review): the share edges on a fifth counterparty (exactly 20 %, a minor unit under, a USD
  party, a party in two period rows); a record listing no parties NOT_STATED; every invalid entry's call-log reason, plus
  a 14-character GSTIN, a character outside the alphabet, a blank legal name and no taxable value; an RM head's own
  proposal 403 naming the proposer and a second RM head approving; in G a supply-chain programme list / view unreadable
  (SCF_PROGRAMME row, spoke 502, byte-identical with no sources stated); H compares the whole counterparty records, the
  counterparty count and a deal's figures of record; the provider retirement asserted.

Run:  python3 scripts/e2e_gst_value_chain.py
"""
import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
import external_data_stub as XS  # noqa: E402
from _knowledge_harness import call, canon, check, must, q  # noqa: E402

SUF = K.SUF
OP = "/decision/api/opportunities"
MASTER = "/config/api/masters/OPPORTUNITY_SCORING"
OXD = "/origination/api/external-data/counterparties"
RM = f"rm.gst{SUF}"
HEAD2 = f"rmhead.gst{SUF}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
B36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
REAL_SAMPLE = XS.sample
POLICY = {}
FAULT = "origination-service unavailable (test fault)"


def gstin(n):
    """A GSTIN with a valid check digit (an independent twin of the platform's rule), distinct per (run, n)."""
    letters = "".join(chr(ord("A") + int(c)) for c in SUF[:5])
    body = f"27{letters}{SUF[5:9]}{chr(ord('A') + n % 26)}{B36[1 + n // 26]}Z"
    s = 0
    for i, ch in enumerate(body):
        p = B36.index(ch) * (1 if i % 2 == 0 else 2)
        s += p // 36 + p % 36
    return body + B36[(36 - s % 36) % 36]


def broken(g):
    return g[:-1] + ("0" if g[-1] != "0" else "1")


def make_cp(tag, gst, profile=None):
    body = {"legalName": f"{tag} {SUF} Ltd", "legalForm": "PRIVATE_LTD", "registrationNo": f"GV{tag[:6].upper()}{SUF}",
            "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
            "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False, "highRiskJurisdiction": False,
            "complexOwnership": False, "rmId": RM}
    if gst:
        body["gstin"] = gst
    cp = must(*call("POST", "/counterparty/api/counterparties", body, actor="rm.user"), f"create counterparty {tag}")
    prof = {"incorporationDate": "2012-04-01", "ownershipType": "PRIVATE", "customerRiskCategory": "MEDIUM"}
    prof.update(profile or {})
    must(*call("PUT", f"/counterparty/api/counterparties/{cp['id']}/profile", prof, actor=RM), f"profile {tag}")
    call("POST", f"/counterparty/api/counterparties/{cp['id']}/kyc/verify", actor="compliance.officer")
    return cp


def party(g, name, rel, value, currency="INR", period=("2025-04", "2026-03")):
    return {"gstin": g, "legalName": name, "relation": rel, "taxableValue": value, "currency": currency,
            "periodFrom": period[0], "periodTo": period[1]}


def submit_policy(payload, approve=True, maker="config.admin"):
    st, rec = call("POST", MASTER, {"recordKey": "DEFAULT", "jurisdiction": None, "payload": payload,
                                    "comment": "e2e_gst_value_chain"}, actor=maker)
    if st != 200 or not approve:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def policy_with(**leads):
    p = copy.deepcopy(POLICY["payload"])
    vl = p.setdefault("valueChainLeads", {})
    vl["enabled"] = True
    for k in ("sources", "gstnMinSharePct"):
        vl.pop(k, None)
    vl.update(leads)
    return p


def provider_payload(code, port, prefix, approved=True):
    return {"providerName": f"{code} (contract stub)", "domain": "GSTN", "baseUrl": f"http://127.0.0.1:{port}/{prefix}",
            "host": "127.0.0.1", "path": "/v1/gstn", "licenceReference": f"LIC-TEST-{code}",
            "coverage": "All GST registrations (test)", "quota": {"calls": 100, "period": "MONTH"}, "unitCost": 5.0,
            "currency": "INR", "refreshDays": 30, "approved": approved, "timeoutMs": 3000, "contractVersion": "1"}


def leads():
    st, b = call("GET", f"{OP}/leads", actor=RM, timeout=300)
    return must(st, b, "leads")


def names(view, ref=None):
    return {(c["leadName"], c["relation"]) for c in view.get("candidates") or [] if ref is None or c["sourceCounterpartyRef"] == ref}


def not_read(view, ref, source="GSTN"):
    return next((n for n in view.get("sourcesNotRead") or [] if n.get("sourceCounterpartyRef") == ref
                 and n.get("source") == source), None)


def body(_provider):
    K.seed_actor(RM, "GST value-chain RM (U3 suite)", ["RM"])
    K.seed_actor(HEAD2, "GST value-chain second RM head (U3 suite)", ["RM_HEAD"])
    K.invalidate_rbac()
    _, rec = call("GET", f"{MASTER}/DEFAULT")
    POLICY["payload"] = copy.deepcopy((rec or {}).get("payload"))
    vl0 = (POLICY["payload"] or {}).get("valueChainLeads") or {}

    print("\n-- A. the policy gate --")
    check("the shipped policy states no value-chain lead sources (leads read as before)",
          POLICY["payload"] is not None and "sources" not in vl0 and "gstnMinSharePct" not in vl0, canon(vl0))
    for what, leadkw, word in (
            ("an unknown source", {"sources": ["GSTN", "WEBSITE"]}, "sources"),
            ("a duplicated source", {"sources": ["GSTN", "GSTN"]}, "sources"),
            ("an empty source list", {"sources": []}, "sources"),
            ("gstnMinSharePct without GSTN listed", {"sources": ["BORROWER_PROFILE"], "gstnMinSharePct": 10}, "gstnMinSharePct"),
            ("gstnMinSharePct 0", {"sources": ["GSTN"], "gstnMinSharePct": 0}, "gstnMinSharePct"),
            ("gstnMinSharePct over 100", {"sources": ["GSTN"], "gstnMinSharePct": 101}, "gstnMinSharePct")):
        st, b = submit_policy(policy_with(**leadkw), approve=False)
        check(f"{what}: 400 naming {word}", st == 400 and word in canon(b), f"{st} {canon(b)[:300]}")
    st, rec = submit_policy(POLICY["payload"], approve=False)
    check("the shipped record re-submitted unchanged is accepted (PENDING)", st == 200 and rec.get("status") != "ACTIVE",
          f"{st} {rec}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.admin")
    check("...maker = checker is 403", st == 403, f"{st} {b}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor="config.checker")
    check("...another person approves it", st == 200, f"{st} {b}")

    print("\n-- B. the GSTN record lands with its trading parties --")
    g_a, g_b, g_m, g_x = gstin(1), gstin(2), gstin(3), gstin(4)
    g_c1, g_c2, g_c3, g_s2, g_other = gstin(11), gstin(12), gstin(13), gstin(14), gstin(15)
    prof_supplier = f"Profile Supplier {SUF}"
    c1, c2, c3, s2 = (f"Gst Customer One {SUF}", f"Gst Customer Two {SUF}", f"Gst Customer Three {SUF}",
                      f"Gst Supplier Two {SUF}")
    cp_b = make_cp("GstKnown", g_b)          # a supplier of A's that is already a counterparty (by GSTIN)
    b_alias = f"Known Trading Alias {SUF}"   # ...listed under another spelling, so only its GSTIN can exclude it
    cp_r = make_cp("GstNoRec", gstin(7))     # the provider states it holds no GST record (NO_RECORD)
    cp_a = make_cp("GstA", g_a, profile={"keySuppliers": [prof_supplier]})
    cp_m = make_cp("GstMismatch", g_m)
    cp_n = make_cp("GstNone", gstin(5))
    cp_x = make_cp("GstBroken", g_x)
    g_plain = gstin(6)
    cp_plain = make_cp("GstPlain", g_plain)   # a GSTN answer with no trading parties
    g_u = gstin(8)
    cp_u = make_cp("GstEdge", g_u)            # the share edges: per currency, at the floor, a minor unit under, two rows
    u_big, u_at, u_under, u_usd = (f"Edge Customer Big {SUF}", f"Edge Customer AtFloor {SUF}",
                                   f"Edge Customer Under {SUF}", f"Edge Customer Dollar {SUF}")
    u_two, u_sup = f"Edge Supplier TwoRows {SUF}", f"Edge Supplier Big {SUF}"
    spoke = f"Programme Spoke {SUF}"          # a spoke of a supply-chain programme anchored on A
    bad_cases = [("an unknown relation", {"relation": "DISTRIBUTOR"}, "relation must be CUSTOMER or SUPPLIER"),
                 ("a value with no currency", {"currency": None}, "currency is required"),
                 ("periodFrom after periodTo", {"periodFrom": "2026-05", "periodTo": "2026-03"}, "periodFrom is after periodTo"),
                 ("a negative value", {"taxableValue": -5}, "taxableValue"),
                 ("a GSTIN of 14 characters", {"gstin": gstin(50)[:14]}, "not a valid GSTIN"),
                 ("a GSTIN with a character outside its alphabet", {"gstin": gstin(51)[:13] + "#" + gstin(51)[14]},
                  "not a valid GSTIN"),
                 ("a blank legal name", {"legalName": "  "}, "legalName"),
                 ("no taxable value", {"taxableValue": None}, "taxableValue is required")]
    bad_cps = []
    parties = {
        g_a: [party(g_c1, c1, "CUSTOMER", 600_000_000), party(g_c2, c2, "CUSTOMER", 300_000_000),
              party(g_c3, c3, "CUSTOMER", 100_000_000), party(g_b, b_alias, "SUPPLIER", 400_000_000),
              party(g_s2, s2, "SUPPLIER", 400_000_000), party(gstin(18), cp_m["legalName"], "SUPPLIER", 200_000_000)],
        g_m: [party(gstin(16), f"Mismatch Customer {SUF}", "CUSTOMER", 900_000_000)],
        g_x: [party(broken(gstin(17)), f"Broken Customer {SUF}", "CUSTOMER", 900_000_000)],
        # a 1e11 total, so a share a minor unit under the floor (19.99999999999 %) would round INTO it at scale 10
        g_u: [party(gstin(60), u_big, "CUSTOMER", 60_000_000_000.01), party(gstin(61), u_at, "CUSTOMER", 20_000_000_000.00),
              party(gstin(62), u_under, "CUSTOMER", 19_999_999_999.99),
              party(gstin(63), u_usd, "CUSTOMER", 50_000_000, currency="USD"),
              party(gstin(64), u_two, "SUPPLIER", 100_000_000, period=("2025-04", "2025-09")),
              party(gstin(64), u_two, "SUPPLIER", 100_000_000, period=("2025-10", "2026-03")),
              party(gstin(65), u_sup, "SUPPLIER", 600_000_000)],
    }
    for i, (what, change, why) in enumerate(bad_cases):
        g = gstin(30 + i)
        bad_cps.append((what, make_cp(f"GstBad{i}", g), why))
        e = party(gstin(40 + i), f"Bad Party {i} {SUF}", "CUSTOMER", 900_000_000)
        e.update(change)
        parties[g] = [{k: v for k, v in e.items() if v is not None}]
    record_gstin = {g_m: g_other}   # the provider answers with another GSTIN than the one asked on

    def sample(domain, subject, mode):
        d = REAL_SAMPLE(domain, subject, mode)
        if domain == "gstn" and subject.get("gstin") in parties:
            d = dict(d)
            d["gstin"] = record_gstin.get(subject["gstin"], subject["gstin"])
            d["counterparties"] = parties[subject["gstin"]]
        return d

    XS.sample = sample
    stub = XS.Stub()
    code, prefix = f"GV_GSTN_{SUF}", f"gvgstn{SUF.lower()}"
    before = {}
    try:
        must(*govern_provider(code, stub.port, prefix), "register the GSTN test provider")
        deal = K.make_deal(cp_a, rm=RM)
        prog = must(*call("POST", "/origination/api/scf/programs", {"anchorRef": cp_a["reference"],
                                                                    "anchorName": cp_a["legalName"], "programType": "VENDOR",
                                                                    "programLimit": 200_000_000, "perSpokeCap": 80_000_000,
                                                                    "currency": "INR"}, actor=RM), "scf programme")
        scf_ref = (prog.get("program") or prog).get("scfRef")
        must(*call("POST", f"/origination/api/scf/programs/{scf_ref}/spokes",
                   {"spokeRef": f"SPK-G{SUF[-6:]}", "spokeName": spoke, "requestedAmount": 50_000_000}, actor=RM), "spoke")
        all_cps = (cp_a, cp_b, cp_m, cp_n, cp_x, cp_r, cp_plain, cp_u) + tuple(c for _w, c, _y in bad_cps)
        for cp in all_cps:
            before[cp["id"]] = cp_state(cp["id"])
        figs_before = K.figures_of_record(deal)
        count_before = cp_count()
        for cp in (cp_a, cp_m, cp_plain, cp_u):
            st, b = call("POST", f"{OXD}/{q(cp['reference'])}/GSTN/fetch", {"providerCode": code}, actor="analyst.user")
            check(f"{cp['legalName']}: the GSTN answer LANDS in origination", st == 200 and b.get("outcome") == "LANDED",
                  f"{st} {canon(b)[:300]}")
        stub.set(prefix, mode="no_record")
        st, b = call("POST", f"{OXD}/{q(cp_r['reference'])}/GSTN/fetch", {"providerCode": code}, actor="analyst.user")
        check("a provider's stated absence is answered (NO_RECORD)", st == 200 and "NO_RECORD" in canon(b), f"{st} {canon(b)[:300]}")
        stub.set(prefix, mode="ok")
        _, pan = call("GET", f"{OXD}/{q(cp_a['reference'])}")
        rec_a = next((d for d in (pan or {}).get("domains") or [] if d.get("domain") == "GSTN"), {}).get("record") or {}
        listed = (rec_a.get("data") or {}).get("counterparties") or []
        check("the record carries the six trading parties in canonical shape, sorted by relation then GSTIN",
              len(listed) == 6 and [p["relation"] for p in listed] == ["CUSTOMER"] * 3 + ["SUPPLIER"] * 3
              and [p["gstin"] for p in listed] == sorted(x["gstin"] for x in listed if x["relation"] == "CUSTOMER")
              + sorted(x["gstin"] for x in listed if x["relation"] == "SUPPLIER")
              and all(set(p) >= {"gstin", "legalName", "relation", "taxableValue", "currency", "periodFrom", "periodTo"}
                      for p in listed), canon(listed)[:400])
        summ = rec_a.get("summary") or {}
        check("...the summary counts them per relation and sums their value per relation per currency",
              summ.get("counterpartiesListed") == {"CUSTOMER": 3, "SUPPLIER": 3}
              and summ.get("counterpartyValueBy") == {"CUSTOMER": {"INR": 1_000_000_000}, "SUPPLIER": {"INR": 1_000_000_000}},
              canon({k: summ.get(k) for k in ("counterpartiesListed", "counterpartyValueBy")}))
        rec_u = gstn_record(cp_u)
        vb_u = (rec_u.get("summary") or {}).get("counterpartyValueBy") or {}
        landed_u = (rec_u.get("data") or {}).get("counterparties") or []
        cust_inr = 0.0
        for p_ in landed_u:                    # the connector adds doubles in the listed order: so does the oracle
            if p_.get("relation") == "CUSTOMER" and p_.get("currency") == "INR":
                cust_inr += p_["taxableValue"]
        check("a record listing two currencies sums its value per relation PER CURRENCY (USD never added into INR)",
              {k: sorted(v) for k, v in vb_u.items()} == {"CUSTOMER": ["INR", "USD"], "SUPPLIER": ["INR"]}
              and vb_u["CUSTOMER"]["USD"] == 50_000_000 and vb_u["SUPPLIER"]["INR"] == 800_000_000
              and vb_u["CUSTOMER"]["INR"] == cust_inr, canon(vb_u) + f" vs CUSTOMER.INR {cust_inr}")
        rec_p = gstn_record(cp_plain)
        data_p, summ_p = rec_p.get("data") or {}, rec_p.get("summary") or {}
        check("an answer with no trading parties lands with canon keys exactly {gstin, legalName, status, returns}",
              set(data_p) == {"gstin", "legalName", "status", "returns"}, canon(sorted(data_p)))
        check("...and the summary key set of the cut (no counterparties key)",
              set(summ_p) == {"gstin", "status", "returns", "lateFilings", "notFiled", "turnoverLatest12Periods",
                              "turnoverPeriods", "turnoverFrom", "turnoverTo"}, canon(sorted(summ_p)))
        check("...every summary value equals an oracle over the landed returns", summ_p == gstn_oracle(data_p),
              f"{canon(summ_p)} vs {canon(gstn_oracle(data_p))}")
        sent = REAL_SAMPLE("gstn", {"gstin": g_plain}, "ok")["returns"]
        check("...the landed returns are the provider's own (period, filed, due, turnover)",
              [(r["period"], r["filedOn"], r["dueOn"], r["taxableTurnover"]) for r in sent]
              == [(r.get("period"), str(r.get("filedOn")), str(r.get("dueOn")), r.get("taxableTurnover"))
                  for r in data_p.get("returns") or []], "")
        for what, cpx, why in [("a party GSTIN failing its check digit", cp_x, "not a valid GSTIN")] + bad_cps:
            st, b = call("POST", f"{OXD}/{q(cpx['reference'])}/GSTN/fetch", {"providerCode": code}, actor="analyst.user")
            gx = gstn_domain(cpx)
            check(f"{what}: the answer is unusable and nothing lands",
                  (b or {}).get("outcome") != "LANDED" and gx.get("state") == "NOT_STATED",
                  f"{st} {canon(b)[:300]} / {canon(gx)[:200]}")
            _, calls = call("GET", f"/counterparty/api/external-data/calls?counterpartyRef={q(cpx['reference'])}")
            last = max(calls, key=lambda c: c.get("id") or 0) if isinstance(calls, list) and calls else {}
            check(f"...the hub's call log records INVALID_RESPONSE naming the field ({why})",
                  last.get("outcome") == "INVALID_RESPONSE" and last.get("recordId") is None
                  and why in (last.get("message") or ""), canon({k: last.get(k) for k in ("outcome", "message")}))
        landed_a = canon(rec_a)

        print("\n-- C0. leads OFF as shipped --")
        v_off = leads()
        check("leads OFF: no candidate even with a landed trading list", v_off.get("enabled") is False
              and v_off.get("candidates") == [] and "sources" not in v_off, canon(v_off)[:300])
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c1,
                                             "relation": "CUSTOMER"}, actor=RM)
        check("...a proposal is 409 VALUE_CHAIN_LEADS_DISABLED", st == 409 and "VALUE_CHAIN_LEADS_DISABLED" in K.msg(b), f"{st} {b}")

        print("\n-- C. leads ON, no sources stated: as before --")
        must(*submit_policy(policy_with()), "leads on, no sources")
        v0 = leads()
        check("no GSTN party is a candidate; the profile's name is", not ({(c1, "CUSTOMER"), (s2, "SUPPLIER")} & names(v0))
              and (prof_supplier, "SUPPLIER") in names(v0, cp_a["reference"]), canon(sorted(names(v0)))[:300])
        check("...the view carries no sources / sourcesNotRead key", "sources" not in v0 and "sourcesNotRead" not in v0,
              canon(list(v0.keys())))
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c1,
                                             "relation": "CUSTOMER"}, actor=RM)
        check("...a GSTN party is 409 LEAD_NOT_IN_VALUE_CHAIN with the pre-U3 text",
              st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b) and "borrower profile or a supply-chain programme" in K.msg(b),
              f"{st} {b}")

        print("\n-- D. sources incl. GSTN, gstnMinSharePct 20 --")
        must(*submit_policy(policy_with(sources=["BORROWER_PROFILE", "SCF_PROGRAMME", "GSTN"], gstnMinSharePct=20)),
             "sources incl GSTN")
        v1 = leads()
        na = names(v1, cp_a["reference"])
        check("the parties at or above 20 % are candidates (60 %, 30 %, 40 %); 10 % is not",
              {(c1, "CUSTOMER"), (c2, "CUSTOMER"), (s2, "SUPPLIER")} <= na and (c3, "CUSTOMER") not in na, canon(sorted(na)))
        check("...a party already a counterparty by GSTIN (listed under another name) is not a candidate",
              (b_alias, "SUPPLIER") not in na and (cp_b["legalName"], "SUPPLIER") not in na, "")
        check("...nor one already a counterparty by name (20 % share, at the floor)", (cp_m["legalName"], "SUPPLIER") not in na, "")
        check("...the profile's name stays a candidate", (prof_supplier, "SUPPLIER") in na, "")
        nu = names(v1, cp_u["reference"])
        check("a party at exactly 20 % of its relation's listed value is a candidate; one a minor unit under is not",
              (u_at, "CUSTOMER") in nu and (u_under, "CUSTOMER") not in nu, canon(sorted(nu)))
        check("...the share is per currency: a USD customer is 100 % of the USD customers (never added to the INR total)",
              (u_usd, "CUSTOMER") in nu and (u_big, "CUSTOMER") in nu, canon(sorted(nu)))
        evu = {c["leadName"]: c.get("evidence") or "" for c in v1["candidates"] if c["sourceCounterpartyRef"] == cp_u["reference"]}
        check("...its evidence states the share in the party's own currency",
              "100% of listed customer taxable value in USD 2025-04–2026-03" in evu.get(u_usd, ""), evu.get(u_usd))
        check("...the at-the-floor party's evidence states 20 %", "20% of listed customer taxable value in INR" in evu.get(u_at, ""),
              evu.get(u_at))
        check("a party listed in two period rows is one party: 200 of 800 (25 %) over both periods, though each row is 12.5 %",
              (u_two, "SUPPLIER") in nu and "25% of listed supplier taxable value in INR 2025-04–2026-03" in evu.get(u_two, "")
              and sum(1 for c in v1["candidates"] if c["leadName"] == u_two) == 1, evu.get(u_two))
        pl = not_read(v1, cp_plain["reference"])
        check("a GSTN record listing no trading parties: NOT_STATED 'lists no trading parties', no candidate",
              (pl or {}).get("state") == "NOT_STATED" and "lists no trading parties" in (pl.get("reason") or "")
              and not pl.get("unreadable") and not names(v1, cp_plain["reference"]), canon(pl))
        ev = next((c for c in v1["candidates"] if c["leadName"] == c1), {}).get("evidence") or ""
        check("...evidence names the record id, the provider, the share and the period",
              str(rec_a.get("id")) in ev and code in ev and "60%" in ev and "2025-04" in ev and "2026-03" in ev, ev)
        alltext = json.dumps(v1)
        check("...no GSTIN of a party appears anywhere in the view",
              not any(g in alltext for g in (g_c1, g_c2, g_c3, g_s2, g_b, gstin(18))), "")
        check("...the view names the sources the policy states", v1.get("sources") == ["BORROWER_PROFILE", "SCF_PROGRAMME", "GSTN"]
              and "GSTN" in (v1.get("statement") or ""), canon({k: v1.get(k) for k in ("sources", "statement")}))
        st, l1 = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c1,
                                              "relation": "CUSTOMER", "note": "large customer"}, actor=RM)
        check("a GSTN candidate proposes: PROPOSED, contacted false, the GSTN evidence kept",
              st == 200 and l1.get("status") == "PROPOSED" and l1.get("contacted") is False
              and code in (l1.get("evidence") or "") and g_c1 not in json.dumps(l1), f"{st} {l1}")
        ev_rows = [e for e in K.audit("decision", "ValueChainLead", str((l1 or {}).get("id")))
                   if e.get("eventType") == "VALUE_CHAIN_LEAD_PROPOSED"]
        check("...the VALUE_CHAIN_LEAD_PROPOSED event keeps the evidence (HUMAN)",
              len(ev_rows) == 1 and (ev_rows[0].get("detail") or {}).get("evidence") == l1.get("evidence")
              and ev_rows[0].get("actorType") == "HUMAN", canon(ev_rows)[:300])
        st, b = call("POST", f"{OP}/leads/{(l1 or {}).get('id')}/decision", {"approve": True}, actor=RM)
        check("...an RM (who holds no approver role) cannot approve it (403)", st == 403, f"{st} {b}")
        st, ap = call("POST", f"{OP}/leads/{(l1 or {}).get('id')}/decision", {"approve": True, "note": "fine"}, actor="rm.head")
        check("...an RM head approves it; contacted stays false", st == 200 and ap.get("status") == "APPROVED"
              and ap.get("contacted") is False, f"{st} {ap}")
        st, lh = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": s2,
                                              "relation": "SUPPLIER", "note": "proposed by the head"}, actor="rm.head")
        check("an RM head proposes a GSTN candidate of the book they oversee (PROPOSED)",
              st == 200 and (lh or {}).get("status") == "PROPOSED", f"{st} {lh}")
        st, b = call("POST", f"{OP}/leads/{(lh or {}).get('id')}/decision", {"approve": True}, actor="rm.head")
        check("...that head, an approver, cannot approve their own proposal: 403 naming the proposer",
              st == 403 and "proposer" in K.msg(b), f"{st} {b}")
        st, ah = call("POST", f"{OP}/leads/{(lh or {}).get('id')}/decision", {"approve": True, "note": "second head"},
                      actor=HEAD2)
        check("...a second RM head approves it", st == 200 and (ah or {}).get("status") == "APPROVED"
              and ah.get("decidedBy") in (HEAD2, None), f"{st} {ah}")
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": c3,
                                             "relation": "CUSTOMER"}, actor=RM)
        check("a party under the share floor is 409, naming the sources", st == 409 and "GSTN" in K.msg(b), f"{st} {b}")

        print("\n-- F. the source's state per counterparty --")
        m = not_read(v1, cp_m["reference"])
        check("a record for another GSTIN: GSTN_SUBJECT_MISMATCH, listed under sourcesNotRead, no candidate",
              (m or {}).get("state") == "GSTN_SUBJECT_MISMATCH" and not names(v1, cp_m["reference"]), canon(m))
        r = not_read(v1, cp_r["reference"])
        check("a stated absence: NO_RECORD, listed under sourcesNotRead, not unreadable, no candidate",
              (r or {}).get("state") == "NO_RECORD" and not r.get("unreadable") and not names(v1, cp_r["reference"]), canon(r))
        n = not_read(v1, cp_n["reference"])
        check("nothing landed: NOT_STATED with the reason, not marked unreadable",
              (n or {}).get("state") == "NOT_STATED" and n.get("reason") and not n.get("unreadable"), canon(n))
        check("...no GSTIN in any state's reason", not any(g in json.dumps(v1.get("sourcesNotRead"))
                                                            for g in (g_m, g_other, g_a)), canon(v1.get("sourcesNotRead"))[:300])

        print("\n-- E. sources [GSTN] only --")
        must(*submit_policy(policy_with(sources=["GSTN"], gstnMinSharePct=20)), "sources GSTN only")
        v2 = leads()
        check("the profile's name is not a candidate; the GSTN parties are",
              (prof_supplier, "SUPPLIER") not in names(v2) and (c2, "CUSTOMER") in names(v2), canon(sorted(names(v2)))[:300])
        st, b = call("POST", f"{OP}/leads", {"sourceCounterpartyRef": cp_a["reference"], "leadName": prof_supplier,
                                             "relation": "SUPPLIER"}, actor=RM)
        check("...a profile name is 409, the message naming the policy's sources",
              st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in K.msg(b) and "(GSTN)" in K.msg(b), f"{st} {b}")

        print("\n-- G. origination unreadable (private decision-service) --")
        check("fixture: the programme's spoke is a candidate of A while the programme reads (the source is live)",
              (spoke, "SUPPLIER") in names(v1, cp_a["reference"]), canon(sorted(names(v1, cp_a["reference"]))))
        private_case(cp_a, c2, spoke, scf_ref)

        print("\n-- H. nothing of record moved --")
        for cp in all_cps:
            check(f"{cp['legalName']}: the counterparty record is byte-identical, every field", cp_state(cp["id"]) == before[cp["id"]], "")
        check("no counterparty was created by any read, proposal or approval (the book's count is unchanged)",
              cp_count() == count_before, f"{cp_count()} vs {count_before}")
        check(f"the deal {deal} of the GSTN counterparty: rating, pricing, capital, decisions, covenants, proposals, limits "
              "and status byte-identical", K.figures_of_record(deal) == figs_before, "")
        check("the landed GSTN record is byte-identical after every read", canon(gstn_record(cp_a)) == landed_a, "")
    finally:
        XS.sample = REAL_SAMPLE
        if POLICY.get("payload") is not None:
            st, b = submit_policy(POLICY["payload"])
            check("the policy is restored", st == 200, f"{st} {b}")
        try:
            st, b = govern_provider(code, stub.port, prefix, approved=False)
            _, pr = call("GET", f"/config/api/masters/EXTERNAL_DATA_PROVIDER/{q(code)}")
            check("the test provider is retired (its ACTIVE record states approved false)",
                  st == 200 and ((pr or {}).get("payload") or {}).get("approved") is False, f"{st} {canon(pr)[:200]}")
        except BaseException as e:  # noqa: BLE001
            check("the test provider was retired", False, str(e))
        stub.stop()


def gstn_domain(cp):
    _, pan = call("GET", f"{OXD}/{q(cp['reference'])}")
    return next((d for d in (pan or {}).get("domains") or [] if d.get("domain") == "GSTN"), {})


def gstn_record(cp):
    return gstn_domain(cp).get("record") or {}


def gstn_oracle(data):
    """The cut's GSTN summary, recomputed here from the landed canon."""
    rets = data.get("returns") or []
    late = sum(1 for r in rets if r.get("filedOn") and r.get("dueOn") and str(r["filedOn"]) > str(r["dueOn"]))
    nf = sum(1 for r in rets if not r.get("filedOn"))
    three = sorted([r for r in rets if r.get("returnType") == "GSTR-3B" and r.get("taxableTurnover") is not None],
                   key=lambda r: r["period"], reverse=True)[:12]
    turn = {}
    for r in three:
        turn[r["currency"]] = turn.get(r["currency"], 0) + r["taxableTurnover"]
    out = {"gstin": data.get("gstin"), "status": data.get("status"), "returns": len(rets), "lateFilings": late,
           "notFiled": nf, "turnoverLatest12Periods": turn, "turnoverPeriods": len(three)}
    if three:
        out["turnoverFrom"], out["turnoverTo"] = three[-1]["period"], three[0]["period"]
    return out


def govern_provider(code, port, prefix, approved=True):
    st, rec = call("POST", "/config/api/masters/EXTERNAL_DATA_PROVIDER",
                   {"recordKey": code, "jurisdiction": None, "payload": provider_payload(code, port, prefix, approved)},
                   actor="config.admin")
    if st != 200:
        return st, rec
    return call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker")


def cp_state(cp_id):
    """The whole counterparty record and its profile, as canonical JSON."""
    _, c = call("GET", f"/counterparty/api/counterparties/{cp_id}")
    _, prof = call("GET", f"/counterparty/api/counterparties/{cp_id}/profile")
    return canon({"counterparty": c, "profile": prof})


def cp_count():
    _, cps = call("GET", "/counterparty/api/counterparties")
    return len(cps) if isinstance(cps, list) else None


def fault_proxy(upstream, mode):
    """In front of origination: `stale` rewrites the GSTN record's freshness to STALE, `down` answers 503."""
    class P(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self):
            hit = self.path.startswith("/api/external-data/counterparties/")
            scf_list = self.path.split("?")[0] == "/api/scf/programs"
            scf_view = self.path.startswith("/api/scf/programs/")
            if (hit and mode["m"] == "down") or (scf_list and mode["m"] == "scfdown") or (scf_view and mode["m"] == "scfviewdown"):
                out = json.dumps({"status": 503, "message": FAULT}).encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n) if n else None
            req = urllib.request.Request(upstream + self.path, data=data, method=self.command)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length", "connection", "accept-encoding"):
                    req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    st, out, ct = r.status, r.read(), r.headers.get("Content-Type", "application/json")
            except urllib.error.HTTPError as e:
                st, out, ct = e.code, e.read(), e.headers.get("Content-Type", "application/json")
            if hit and st == 200 and mode["m"] == "stale":
                b = json.loads(out)
                for d in b.get("domains") or []:
                    if d.get("domain") == "GSTN" and isinstance(d.get("record"), dict):
                        d["record"]["freshness"] = {**(d["record"].get("freshness") or {}), "status": "STALE"}
                out = json.dumps(b).encode()
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = do_PUT = do_DELETE = _do

    srv = ThreadingHTTPServer(("127.0.0.1", 0), P)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def private_call(port, method, path, body=None, actor=RM):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode())
    req.add_header("X-Actor", actor)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode()[:400]}


def private_case(cp_a, gst_only_name, spoke, scf_ref):
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if K.GW != "http://localhost:8080" or not os.path.exists(jar):
        print("  NOTE  the origination-outage case boots a private decision-service beside the shared stack; skipped here")
        return
    import _ai_safety_harness as H
    mode = {"m": "stale"}
    proxy = fault_proxy("http://127.0.0.1:8083", mode)
    port, dead = H.free_port(), H.free_port()
    shared = {"config": 8081, "counterparty": 8082, "origination": None, "risk": 8084, "decision": None,
              "portfolio": 8086, "copilot": 8087, "limit": 8088, "workflow": 8089}
    env = {k: v for k, v in os.environ.items() if not k.endswith("_SERVICE_URL") and k not in ("SERVER_PORT", "HELIX_DATA_DIR")}
    for name, var in H.URL_ENV.items():
        if name == "origination":
            env[var] = f"http://127.0.0.1:{proxy.server_address[1]}"
        elif name == "decision":
            env[var] = f"http://127.0.0.1:{port}"
        elif shared.get(name):
            env[var] = f"http://127.0.0.1:{shared[name]}"
        else:
            env[var] = f"http://127.0.0.1:{dead}"
    data_dir = tempfile.mkdtemp(prefix="gst-value-chain-")
    env.update(SERVER_PORT=str(port), HELIX_DATA_DIR=data_dir, HELIX_LLM_CONFIG=os.path.join(ROOT, "config", "llm.yml"))
    proc = subprocess.Popen(["java", "-jar", jar, "--helix.notify.sweep-enabled=false"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        up = H.wait_health(port, 180)
        check("a private decision-service came up (its origination answers the GSTN read 503)", up)
        if not up:
            return
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        sn = not_read(v or {}, cp_a["reference"])
        check("a STALE GSTN record: listed STALE with the reason, and yields no candidate",
              st == 200 and (sn or {}).get("state") == "STALE" and not names(v or {}, cp_a["reference"]), canon(sn))
        mode["m"] = "down"
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        check("the leads view still answers 200 with origination down", st == 200, f"{st} {canon(v)[:300]}")
        nr = not_read(v or {}, cp_a["reference"])
        check("...GSTN listed NOT_STATED, unreadable, with the upstream's reason",
              (nr or {}).get("state") == "NOT_STATED" and nr.get("unreadable") is True and FAULT in (nr.get("reason") or ""),
              canon(nr))
        st, b = private_call(port, "POST", "/api/opportunities/leads", {"sourceCounterpartyRef": cp_a["reference"],
                                                                        "leadName": gst_only_name, "relation": "CUSTOMER"})
        check("a GSTN-only name is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE, never a silent 409",
              st == 502 and "VALUE_CHAIN_SOURCE_UNAVAILABLE" in canon(b), f"{st} {canon(b)[:300]}")

        must(*submit_policy(policy_with(sources=["BORROWER_PROFILE", "SCF_PROGRAMME"])), "sources profile + programmes")
        mode["m"] = "scfdown"
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        sr = not_read(v or {}, cp_a["reference"], "SCF_PROGRAMME")
        check("the supply-chain programmes unreadable (sources stated): an SCF_PROGRAMME row, NOT_STATED, unreadable, "
              "with the upstream's reason; the view still 200",
              st == 200 and (sr or {}).get("state") == "NOT_STATED" and sr.get("unreadable") is True
              and FAULT in (sr.get("reason") or "") and (spoke, "SUPPLIER") not in names(v or {}), canon(sr))
        st, b = private_call(port, "POST", "/api/opportunities/leads", {"sourceCounterpartyRef": cp_a["reference"],
                                                                        "leadName": spoke, "relation": "SUPPLIER"})
        check("...the programme's spoke is 502 VALUE_CHAIN_SOURCE_UNAVAILABLE, never a silent 409",
              st == 502 and "VALUE_CHAIN_SOURCE_UNAVAILABLE" in canon(b), f"{st} {canon(b)[:300]}")
        mode["m"] = "scfviewdown"
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        sv = not_read(v or {}, cp_a["reference"], "SCF_PROGRAMME")
        check("a programme whose own read fails: ONE SCF_PROGRAMME row naming it, unreadable",
              st == 200 and (sv or {}).get("unreadable") is True and scf_ref in (sv.get("reason") or "")
              and sum(1 for n in v.get("sourcesNotRead") or [] if n.get("source") == "SCF_PROGRAMME"
                      and n.get("sourceCounterpartyRef") == cp_a["reference"]) == 1, canon(sv))
        must(*submit_policy(policy_with()), "leads on, no sources")
        mode["m"] = "scfdown"
        st, v = private_call(port, "GET", "/api/opportunities/leads")
        check("no sources stated (as before U3), programmes unreadable: the view carries no sourcesNotRead key",
              st == 200 and "sourcesNotRead" not in (v or {}) and "sources" not in (v or {}), canon(list((v or {}).keys())))
        st, b = private_call(port, "POST", "/api/opportunities/leads", {"sourceCounterpartyRef": cp_a["reference"],
                                                                        "leadName": spoke, "relation": "SUPPLIER"})
        check("...and the spoke is the pre-U3 409 LEAD_NOT_IN_VALUE_CHAIN (byte-identical when sources is absent)",
              st == 409 and "LEAD_NOT_IN_VALUE_CHAIN" in canon(b)
              and "borrower profile or a supply-chain programme" in canon(b), f"{st} {canon(b)[:300]}")
        mode["m"] = "pass"
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=30)
        except Exception:  # noqa: BLE001
            proc.kill()
        proxy.shutdown()
        shutil.rmtree(data_dir, ignore_errors=True)


def main(provider):
    body(provider)


if __name__ == "__main__":
    K.main_with("e2e_gst_value_chain", main)
