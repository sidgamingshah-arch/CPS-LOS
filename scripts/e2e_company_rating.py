#!/usr/bin/env python3
"""
Company Rating report e2e (R9-D) — the per-obligor rating DOCUMENT, the last of the five
rating reports (Rating Trail / Transition Matrix / Comparison / Benchmarks already shipped).

Headline assertions:
  * the document ASSEMBLES, it does not recompute — its grade / model grade / score / PD / LGD /
    EAD reconcile FIELD BY FIELD with GET /risk/api/risk/{ref}/rating, and its capital / pricing
    blocks reconcile with GET /risk/api/risk/{ref};
  * the scorecard factors are present and INTERNALLY CONSISTENT — each stored contribution equals
    score x weight, and the contributions sum to the stored totalScore;
  * override + approval provenance appears once a grade has actually been overridden (who, how many
    notches, on what reason code, and the distinct human who confirmed it);
  * a section the upstream could not fill is reported EXPLICITLY (status + source + reason, payload
    null) rather than rendering as absent data — the trap this unit exists to avoid, because a
    rating document that silently drops a section still looks complete;
  * RBAC: no X-Actor -> 403, an actor without a report-run role -> 403;
  * THE INVARIANT: the authoritative grade and PD (and LGD/EAD/score) are byte-identical before and
    after generating the document, repeatedly. A report never moves a figure.

Read-only by construction, so this suite is safe to run anywhere in the regression order: it
creates its own obligor + deal and never books an exposure.
"""
import datetime
import json
import sys
import urllib.error
import urllib.request

GW = "http://localhost:8080"
PASS, FAIL = 0, 0

# The document endpoint is gated by ProtectedAction.REPORT_RUN, exactly like
# /portfolio/api/reports/run and /portfolio/api/rating-transitions.
READER = "credit.officer"        # holds CREDIT_OFFICER -> report-run
NO_ROLE = "treasury.ops"        # holds TREASURY_OPS only -> NOT report-run


def call(method, path, body=None, actor=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(GW + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if actor is not None:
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


def section(doc, key):
    """The published status block for one section of the document."""
    for s in doc.get("sections") or []:
        if s.get("key") == key:
            return s
    return None


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is b
    return abs(a - b) <= tol


def to_dt(v):
    """
    Parse a serialised Instant. NOT a string comparison: Jackson omits a zero fractional part, so
    "…:30Z" sorts AFTER "…:30.5Z" lexicographically ('Z' > '.') while being chronologically
    earlier — a string-ordered assertion would false-fail on a correct payload.
    """
    if not v:
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    return datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
print("== 1. Drive a deal to a confirmed rating (the document's subject) ==")

st, cp = call("POST", "/counterparty/api/counterparties", {
    "legalName": "Kaveri Precision Forgings Ltd", "legalForm": "PRIVATE_LTD",
    "registrationNo": "U27100KA2011PTC778899", "jurisdiction": "IN-RBI",
    "segment": "MID_CORPORATE", "sector": "MANUFACTURING", "country": "IN",
    "listedEntity": False, "regulatedFi": False, "pep": False, "adverseMedia": False,
    "highRiskJurisdiction": False, "complexOwnership": False}, actor="rm.user")
cp = must(st, cp, "counterparty")
cp_id = cp["id"]

# IN-RBI borrower-profile hard gate: the mandatory profile fields must be set before CDD sign-off.
call("PUT", f"/counterparty/api/counterparties/{cp_id}/profile",
     {"incorporationDate": "2011-04-01", "ownershipType": "PRIVATE",
      "customerRiskCategory": "MEDIUM"}, actor="rm.user")
st, hits = call("POST", f"/counterparty/api/counterparties/{cp_id}/screening/run",
                actor="compliance.officer")
for h in (hits or []):
    call("POST", f"/counterparty/api/counterparties/screening/{h['id']}/disposition",
         {"disposition": "FALSE_POSITIVE", "note": "no secondary identifier match"},
         actor="compliance.officer")
st, cpv = call("POST", f"/counterparty/api/counterparties/{cp_id}/kyc/verify",
               actor="compliance.officer")
cpv = must(st, cpv, "kyc verify")
check("KYC verified", cpv["kycStatus"] == "VERIFIED", str(cpv.get("kycStatus")))

st, app = call("POST", "/origination/api/applications", {
    "counterpartyId": cp_id, "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
    "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN",
    "requestedAmount": 640_000_000, "currency": "INR", "tenorMonths": 48,
    "purpose": "Forging line modernisation", "collateralType": "PROPERTY",
    "collateralValue": 500_000_000, "secured": True}, actor="rm.user")
app = must(st, app, "application")
ref = app["reference"]
print(f"  .. subject deal {ref}")


def period(label, rev, cogs, opex, dep, intexp, tax, ta, ca, cash, cl, std, ltd, cpltd, nw, cfo):
    def line(v):
        return {"value": v, "sourceDocument": "Kaveri_audited_FY24.pdf",
                "sourcePage": "P9", "coordinates": "tbl1", "confidence": 0.96}
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {
        "REVENUE": line(rev), "COGS": line(cogs), "OPERATING_EXPENSES": line(opex),
        "DEPRECIATION": line(dep), "INTEREST_EXPENSE": line(intexp), "TAX": line(tax),
        "TOTAL_ASSETS": line(ta), "CURRENT_ASSETS": line(ca), "CASH": line(cash),
        "CURRENT_LIABILITIES": line(cl), "SHORT_TERM_DEBT": line(std),
        "LONG_TERM_DEBT": line(ltd), "CURRENT_PORTION_LTD": line(cpltd),
        "NET_WORTH": line(nw), "CFO": line(cfo)}}


st, analysis = call("POST", f"/origination/api/applications/{ref}/spread", {"periods": [
    period("FY2024", 4.4e9, 2.8e9, 0.8e9, 0.18e9, 0.13e9, 0.10e9, 5.2e9, 2.2e9, 0.5e9,
           1.3e9, 0.45e9, 1.0e9, 0.18e9, 2.4e9, 0.62e9),
    period("FY2023", 4.0e9, 2.6e9, 0.75e9, 0.16e9, 0.14e9, 0.09e9, 4.9e9, 2.0e9, 0.45e9,
           1.25e9, 0.5e9, 1.05e9, 0.18e9, 2.2e9, 0.55e9)]}, actor="analyst.user")
must(st, analysis, "spread")
st, appc = call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer")
appc = must(st, appc, "spread confirm")
check("spread confirmed", appc["spreadConfirmed"] is True)

st, rated = call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user")
rated = must(st, rated, "rate")
check("rating produced with a factor breakdown",
      "factors" in (rated.get("scoreBreakdown") or {}), str(rated.get("modelGrade")))
st, cap = call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops")
cap = must(st, cap, "capital")
st, prc = call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user")
prc = must(st, prc, "pricing")
st, conf = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=READER)
conf = must(st, conf, "confirm")
check("rating confirmed", conf["confirmed"] is True)


# ---------------------------------------------------------------------------
print("== 2. RBAC — the document is gated like the sibling report surfaces ==")

st, _ = call("GET", f"/risk/api/risk/{ref}/company-rating")
check("no X-Actor -> 403 (a named actor is required)", st == 403, f"{st}")

st, _ = call("GET", f"/risk/api/risk/{ref}/company-rating", actor="")
check("blank X-Actor -> 403", st == 403, f"{st}")

st, denied = call("GET", f"/risk/api/risk/{ref}/company-rating", actor=NO_ROLE)
check(f"actor without a report-run role ({NO_ROLE}) -> 403", st == 403, f"{st} {denied}")

st, _ = call("GET", "/risk/api/risk/DEAL-DOES-NOT-EXIST/company-rating", actor=READER)
check("unrated / unknown deal -> 404 (nothing to document)", st == 404, f"{st}")


# ---------------------------------------------------------------------------
print("== 3. The document ASSEMBLES — it reconciles field by field with the rating ==")

st, before = call("GET", f"/risk/api/risk/{ref}/rating")
before = must(st, before, "rating before")
st, summary = call("GET", f"/risk/api/risk/{ref}")
summary = must(st, summary, "risk summary")

st, doc = call("GET", f"/risk/api/risk/{ref}/company-rating", actor=READER)
doc = must(st, doc, "company rating")

check("document is for the requested application", doc["applicationReference"] == ref, doc.get("applicationReference"))
check("document declares itself deterministic and AI-free",
      doc["deterministic"] is True and doc["aiInvolved"] is False,
      f"{doc.get('deterministic')}/{doc.get('aiInvolved')}")
check("basis states it is assembled, not recomputed", "ASSEMBLED" in doc["basis"], doc.get("basis"))
check("run is attributed to the requesting actor", doc["generatedBy"] == READER, doc.get("generatedBy"))

r = doc["rating"]
check("finalGrade reconciles with /rating", r["finalGrade"] == before["finalGrade"],
      f"{r.get('finalGrade')} vs {before.get('finalGrade')}")
check("modelGrade reconciles with /rating", r["modelGrade"] == before["modelGrade"],
      f"{r.get('modelGrade')} vs {before.get('modelGrade')}")
check("modelScore reconciles with /rating", close(r["modelScore"], before["modelScore"]),
      f"{r.get('modelScore')} vs {before.get('modelScore')}")
check("PD reconciles with /rating (byte-identical)", r["pd"] == before["pd"],
      f"{r.get('pd')} vs {before.get('pd')}")
check("LGD reconciles with /rating (byte-identical)", r["lgd"] == before["lgd"],
      f"{r.get('lgd')} vs {before.get('lgd')}")
check("EAD reconciles with /rating (byte-identical)", r["ead"] == before["ead"],
      f"{r.get('ead')} vs {before.get('ead')}")
check("grade/pack provenance carried through from the stored breakdown",
      r["gradeSource"] == "SCORECARD" and r["scorecardSource"] and r["pdSource"],
      f"{r.get('gradeSource')} / {r.get('scorecardSource')} / {r.get('pdSource')}")
check("scoring-run count is the accumulated row count", r["scoringRuns"] >= 1, str(r.get("scoringRuns")))

check("capital block reconciles with the risk summary",
      doc["capital"] is not None
      and doc["capital"]["rwa"] == summary["capital"]["rwa"]
      and doc["capital"]["capitalRequired"] == summary["capital"]["capitalRequired"]
      and doc["capital"]["exposureClass"] == summary["capital"]["exposureClass"],
      json.dumps(doc.get("capital"))[:200])
check("capital rule-pack provenance is quoted",
      doc["capital"]["capitalPack"] and doc["capital"]["capitalPack"].startswith(cap["capitalPackCode"]),
      str(doc["capital"].get("capitalPack")))
check("pricing block reconciles with the risk summary",
      doc["pricing"] is not None
      and doc["pricing"]["recommendedRate"] == summary["pricing"]["recommendedRate"]
      and doc["pricing"]["raroc"] == summary["pricing"]["raroc"]
      and doc["pricing"]["hurdleRaroc"] == summary["pricing"]["hurdleRaroc"],
      json.dumps(doc.get("pricing"))[:200])
check("pricing block reconciles with the pricing row it quotes",
      doc["pricing"]["expectedLoss"] == prc["expectedLoss"]
      and doc["pricing"]["belowHurdle"] == prc["belowHurdle"],
      json.dumps(doc.get("pricing"))[:200])
check("RWA density is EAD-relative, not invented",
      close(doc["capital"]["rwaDensity"], doc["capital"]["rwa"] / doc["capital"]["ead"], 1e-9),
      str(doc["capital"].get("rwaDensity")))


# ---------------------------------------------------------------------------
print("== 4. Scorecard factors are present and internally consistent ==")

sc = doc["scorecard"]
check("scorecard section present", sc is not None and len(sc["factors"]) > 0,
      json.dumps(sc)[:160] if sc else "None")
check("scorecard section reported AVAILABLE", section(doc, "scorecard")["status"] == "AVAILABLE",
      json.dumps(section(doc, "scorecard")))

stored_factors = (rated.get("scoreBreakdown") or {}).get("factors") or {}
check("every stored factor appears in the document",
      {f["factor"] for f in sc["factors"]} == set(stored_factors.keys()),
      f"{sorted(f['factor'] for f in sc['factors'])} vs {sorted(stored_factors)}")

bad = [f["factor"] for f in sc["factors"]
       if abs(f["contribution"] - f["score"] * f["weight"]) > 1e-3]
check("every factor's contribution == score x weight", not bad, str(bad))
bad2 = [f["factor"] for f in sc["factors"]
        if abs(f["recomputedContribution"] - f["score"] * f["weight"]) > 1e-3]
check("the reported recomputation matches score x weight", not bad2, str(bad2))

csum = sum(f["contribution"] for f in sc["factors"])
check("contributions sum to the stored totalScore",
      abs(csum - sc["totalScore"]) <= 1e-3, f"{csum} vs {sc['totalScore']}")
check("reported contributionTotal matches the recomputed sum",
      abs(sc["contributionTotal"] - csum) <= 1e-3, f"{sc['contributionTotal']} vs {csum}")
check("reported variance matches |contributionTotal - totalScore|",
      abs(sc["contributionVariance"] - abs(sc["contributionTotal"] - sc["totalScore"])) <= 1e-6,
      str(sc.get("contributionVariance")))
check("breakdown flagged internally consistent", sc["internallyConsistent"] is True,
      f"variance={sc.get('contributionVariance')}")
check("factor weights sum to 1", abs(sc["weightTotal"] - 1.0) <= 1e-3, str(sc.get("weightTotal")))
check("stored totalScore equals the authoritative model score (scorecard grade path)",
      abs(sc["totalScore"] - r["modelScore"]) <= 1e-3, f"{sc['totalScore']} vs {r['modelScore']}")
shares = sum(f["contributionShare"] for f in sc["factors"])
check("contribution shares sum to 1", abs(shares - 1.0) <= 5e-3, str(shares))
check("quantitative provenance carried (values trace to the confirmed spread)",
      (sc.get("quantitativeSource") or {}).get("template") == "FINANCIAL_SPREAD",
      json.dumps(sc.get("quantitativeSource"))[:160])


# ---------------------------------------------------------------------------
print("== 5. Degraded sections are reported, never rendered as absent data ==")

keys = {s["key"] for s in doc["sections"]}
check("every section publishes a status",
      keys == {"obligor", "rating", "scorecard", "provenance", "capital", "pricing",
               "peers", "obligorRollup", "history"},
      str(sorted(keys)))
check("every section names its source system",
      all(s.get("source") for s in doc["sections"]), json.dumps(doc["sections"])[:200])
check("every non-AVAILABLE section carries a non-blank reason",
      all(s.get("detail") for s in doc["sections"] if s["status"] != "AVAILABLE"),
      json.dumps([s for s in doc["sections"] if s["status"] != "AVAILABLE"])[:300])
check("no section reports an undeclared status",
      all(s["status"] in ("AVAILABLE", "NOT_APPLICABLE", "UNAVAILABLE") for s in doc["sections"]),
      str(sorted({s["status"] for s in doc["sections"]})))

# The whole contract in one assertion: a payload is present IF AND ONLY IF its section says
# AVAILABLE. A non-AVAILABLE section must never carry an empty object/list that a reader (or the
# print rendering) would show as "nothing to report" — that is indistinguishable from an outage.
PAYLOAD_OF = {"obligor": "obligor", "rating": "rating", "scorecard": "scorecard",
              "provenance": "provenance", "capital": "capital", "pricing": "pricing",
              "peers": "peers", "obligorRollup": "obligorRollup", "history": "history"}
mismatch = [(k, sec["status"], doc.get(f) is None)
            for k, f in PAYLOAD_OF.items()
            for sec in [section(doc, k)]
            if (doc.get(f) is None) != (sec["status"] != "AVAILABLE")]
check("a payload is present iff its section says AVAILABLE (never an empty stand-in)",
      not mismatch, str(mismatch))

# This deal is rated but NOT booked, so portfolio-service genuinely has no Customer-360 for it.
# The strict read reports that as a NAMED status with a reason and a NULL payload — the whole point
# of this unit: portfolio's own getList/getMap fail SOFT to an empty list/map, which would have made
# an outage indistinguishable from "no data" and left the document looking complete.
roll = section(doc, "obligorRollup")
check("un-booked obligor rollup is reported, not silently omitted",
      roll["status"] != "AVAILABLE" and roll["detail"],
      json.dumps(roll))
check("a non-AVAILABLE rollup section has a NULL payload (never an empty object)",
      doc["obligorRollup"] is None, json.dumps(doc.get("obligorRollup"))[:120])
check("the rollup's unavailability is attributed to portfolio-service",
      roll["source"] == "portfolio-service", roll.get("source"))

# The two degraded vocabularies must stay DISTINCT. "not booked yet" is NOT_APPLICABLE; only a read
# failure is UNAVAILABLE. Collapsing them either way is the trap: report an outage as "no data" and
# the document silently looks complete; report "no data" as an outage and every pre-booking rating
# document cries wolf.
#
# A genuine transport outage cannot be provoked from here without stopping portfolio-service, which
# the regression harness forbids — but it runs through the SAME strict read() wrapper as this 404
# (PortfolioReadClient), differing only in the status constant and message. What IS asserted here is
# that the healthy-source-with-no-subject case lands on NOT_APPLICABLE and does not borrow the
# outage wording, and (below, generically) that whatever statuses do occur obey the payload contract.
check("an un-booked obligor is NOT_APPLICABLE, not mislabelled as an outage",
      roll["status"] == "NOT_APPLICABLE", json.dumps(roll))
check("the NOT_APPLICABLE reason does not borrow the outage wording",
      "could not be read" not in (roll["detail"] or ""), roll.get("detail"))
# Per-SECTION granularity, not per-upstream: peers and the rollup both come from portfolio-service
# through the same strict client, and in this run they must land on DIFFERENT statuses (the ad-hoc
# peer cohort works pre-booking; the Customer-360 does not exist yet). One degraded section must
# never blanket its neighbour, and one upstream's health must never be applied wholesale.
_portfolio_sections = [x for x in doc["sections"] if x["source"] == "portfolio-service"]
check("both portfolio-service sections are reported independently",
      len(_portfolio_sections) == 2
      and len({x["status"] for x in _portfolio_sections}) == 2,
      json.dumps(_portfolio_sections))

# Peers use the AD-HOC cohort form, which works pre-booking — so this section IS available and its
# subject values must be the authoritative rating figures, not a re-derivation.
peers_s = section(doc, "peers")
check("peer positioning section is reported with a status",
      peers_s["status"] in ("AVAILABLE", "NOT_APPLICABLE", "UNAVAILABLE"), json.dumps(peers_s))
if peers_s["status"] == "AVAILABLE":
    check("peer payload present when the section says AVAILABLE", doc["peers"] is not None)
    check("peer cohort publishes a basis and its metrics",
          doc["peers"]["basis"] and len(doc["peers"]["metrics"]) >= 1,
          json.dumps(doc["peers"])[:200])
    pd_metric = next((m for m in doc["peers"]["metrics"] if m["metric"] == "pd"), None)
    check("the peer subject PD is the AUTHORITATIVE PD (quoted, not re-derived)",
          pd_metric is not None and pd_metric["subjectValue"] == before["pd"],
          json.dumps(pd_metric))
    check("peer cohort is keyed on the rating's own segment",
          doc["peers"]["segment"] == before["segment"],
          f"{doc['peers'].get('segment')} vs {before.get('segment')}")
    # EAD is the one money metric. portfolio-service converts the peers' EADs into ONE currency and positions
    # the subject among them only when told the subject's currency; risk-service's ad-hoc read used to pass
    # none, so the subject's EAD had no unit, its EAD percentile was null and the section carried portfolio's
    # "states no currency" warning. It now passes the deal's own currency (the rating's EAD is the requested
    # amount, in the application's currency).
    ead_metric = next((m for m in doc["peers"]["metrics"] if m["metric"] == "ead"), None)
    deal_ccy = (doc.get("obligor") or {}).get("currency")
    check("the peer EAD benchmark is stated in the DEAL's own currency (eadCurrency = the credit inputs' currency,"
          " the metric labelled so) — risk-service passes currency= to portfolio's /api/peers",
          bool(deal_ccy) and doc["peers"].get("eadCurrency") == deal_ccy and ead_metric is not None
          and ead_metric.get("label") == f"EAD ({deal_ccy})",
          json.dumps({"eadCurrency": doc["peers"].get("eadCurrency"), "deal": deal_ccy, "ead": ead_metric}))
    check("...so the subject IS positioned on EAD: its subject value is the authoritative EAD, it has a percentile"
          " whenever a peer EAD was convertible, and the 'states no currency' warning is gone",
          ead_metric is not None and ead_metric.get("subjectValue") == before["ead"]
          and (ead_metric.get("count") == 0 or ead_metric.get("subjectPercentile") is not None)
          and not any("states no currency" in str(w) for w in (doc["peers"].get("warnings") or [])),
          json.dumps({"ead": ead_metric, "warnings": doc["peers"].get("warnings")}))
else:
    check("a non-AVAILABLE peer section has a NULL payload and a reason",
          doc["peers"] is None and peers_s["detail"], json.dumps(peers_s))

hist_s = section(doc, "history")
check("grade history is reported AVAILABLE for a rated+confirmed deal",
      hist_s["status"] == "AVAILABLE" and len(doc["history"]) >= 2, json.dumps(hist_s))
check("history is oldest-first (chronologically, not lexicographically)",
      all(to_dt(doc["history"][i]["at"]) <= to_dt(doc["history"][i + 1]["at"])
          for i in range(len(doc["history"]) - 1)),
      str([h["at"] for h in doc["history"]]))
check("history carries the append-only grade events, not just the rows",
      any(h["source"] == "AUDIT_EVENT" for h in doc["history"])
      and any(h["source"] == "RATING_ROW" for h in doc["history"]),
      str(sorted({h["source"] for h in doc["history"]})))
check("the confirm event is in the history with its named human",
      any(h["event"] == "CONFIRMED" and h["actor"] == READER and h["actorType"] == "HUMAN"
          for h in doc["history"]),
      json.dumps([h for h in doc["history"] if h["event"] == "CONFIRMED"])[:200])


# ---------------------------------------------------------------------------
print("== 6. Provenance before an override: nothing invented ==")

prov = doc["provenance"]
check("no override is reported as no override",
      prov["overridden"] is False and prov["overriddenBy"] is None and prov["reasonCode"] is None,
      json.dumps(prov))
check("the confirming human is named", prov["confirmed"] is True and prov["confirmedBy"] == READER,
      json.dumps(prov))
st, appr = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
appr = must(st, appr, "scoring approval")
check("routed approval state matches /scoring-approval",
      prov["approvalStatus"] == appr["approvalStatus"]
      and prov["requiredAuthority"] == appr["requiredAuthority"]
      and prov["approvalRequired"] == appr["approvalRequired"],
      f"{json.dumps({k: prov[k] for k in ('approvalStatus', 'requiredAuthority', 'approvalRequired')})}"
      f" vs {json.dumps(appr)}")


# ---------------------------------------------------------------------------
print("== 7. Override + approval provenance appears once a grade is actually moved ==")

scale = ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]
down1 = scale[min(scale.index(before["modelGrade"]) + 1, len(scale) - 1)]
st, ov = call("POST", f"/risk/api/risk/{ref}/rating/override",
              {"proposedGrade": down1, "reasonCode": "MANAGEMENT_QUALITY", "role": "CREDIT_OFFICER",
               "note": "Succession risk at the promoter level"}, actor=READER)
ov = must(st, ov, "override")
check("1-notch officer downgrade accepted", ov["overridden"] and ov["overriddenBy"] == READER, f"{ov}")
st, _ = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor=READER)
check("overrider cannot confirm their own override (SoD, 403)", st == 403, f"{st}")
st, cf = call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="cro")
cf = must(st, cf, "confirm by a distinct approver")

st, after_ov = call("GET", f"/risk/api/risk/{ref}/rating")
after_ov = must(st, after_ov, "rating after override")
st, doc2 = call("GET", f"/risk/api/risk/{ref}/company-rating", actor=READER)
doc2 = must(st, doc2, "company rating after override")
p2 = doc2["provenance"]

check("override is reported", p2["overridden"] is True, json.dumps(p2))
check("the overriding human is named", p2["overriddenBy"] == READER, str(p2.get("overriddenBy")))
check("the reason code is carried", p2["reasonCode"] == "MANAGEMENT_QUALITY", str(p2.get("reasonCode")))
check("the override note is carried", "Succession risk" in (p2["overrideNote"] or ""),
      str(p2.get("overrideNote")))
check("the signed notch movement is carried",
      p2["overrideNotches"] == after_ov["overrideNotches"] == -1,
      f"{p2.get('overrideNotches')} vs {after_ov.get('overrideNotches')}")
check("the distinct confirming human is named (maker != checker)",
      p2["confirmed"] is True and p2["confirmedBy"] == "cro" and p2["confirmedBy"] != p2["overriddenBy"],
      json.dumps(p2))
check("the document's final grade is the OVERRIDDEN grade of record",
      doc2["rating"]["finalGrade"] == after_ov["finalGrade"] == down1,
      f"{doc2['rating'].get('finalGrade')} vs {after_ov.get('finalGrade')} vs {down1}")
check("the model grade is unchanged by the override (both are reported)",
      doc2["rating"]["modelGrade"] == before["modelGrade"],
      f"{doc2['rating'].get('modelGrade')} vs {before.get('modelGrade')}")
check("PD after the override reconciles with /rating (the pack-mapped PD, not a recompute)",
      doc2["rating"]["pd"] == after_ov["pd"], f"{doc2['rating'].get('pd')} vs {after_ov.get('pd')}")
check("the override movement is in the history with its notches and reason",
      any(h["event"] == "OVERRIDDEN" and h["actor"] == READER and h["notches"] == -1
          and h["reasonCode"] == "MANAGEMENT_QUALITY" for h in doc2["history"]),
      json.dumps([h for h in doc2["history"] if h["event"] == "OVERRIDDEN"])[:260])
check("history now records two confirmations (pre- and post-override)",
      sum(1 for h in doc2["history"] if h["event"] == "CONFIRMED") >= 2,
      str([h["actor"] for h in doc2["history"] if h["event"] == "CONFIRMED"]))

# overrideRating() MUTATES finalGrade / pd / reasonCode / overrideNotches on the latest ratings row
# IN PLACE. The RATING_ROW step is dated at that row's createdAt and attributed to the engine, so it
# must report ONLY the fields the override leaves alone — otherwise the document would date a human's
# grade movement to the scoring run and credit it to the deterministic engine, in the one view whose
# entire purpose is provenance.
rows_steps = [h for h in doc2["history"] if h["source"] == "RATING_ROW"]
check("the SCORED row step exists and is attributed to the engine",
      rows_steps and all(h["actor"] == "engine" and h["actorType"] == "SYSTEM" for h in rows_steps),
      json.dumps(rows_steps)[:260])
check("the SCORED row step reports the MODEL grade, not the overridden final grade",
      all(h["toGrade"] == before["modelGrade"] for h in rows_steps),
      f"{[h['toGrade'] for h in rows_steps]} vs model {before.get('modelGrade')} / final {down1}")
check("the SCORED row step carries no override reason code (that belongs to the human step)",
      all(h["reasonCode"] is None for h in rows_steps),
      str([h["reasonCode"] for h in rows_steps]))
check("the SCORED row step drops the re-mapped PD once the row has been overridden",
      all(h["pd"] is None for h in rows_steps),
      str([h["pd"] for h in rows_steps]))
check("the SCORED row step still quotes the untouched model score",
      all(close(h["score"], before["modelScore"]) for h in rows_steps),
      f"{[h['score'] for h in rows_steps]} vs {before.get('modelScore')}")
check("the human override step carries the real actor and timestamp, not the engine's",
      any(h["source"] == "AUDIT_EVENT" and h["event"] == "OVERRIDDEN"
          and h["actorType"] == "HUMAN" and to_dt(h["at"]) >= to_dt(rows_steps[0]["at"])
          for h in doc2["history"]),
      json.dumps([h for h in doc2["history"] if h["event"] == "OVERRIDDEN"])[:260])

# The floored confirm authority: /scoring-approval publishes requiredAuthority floored at
# CREDIT_OFFICER (the enforced baseline gate), so the document must publish the SAME label — quoting
# the raw nullable column would under-state the authority a confirmation actually needs.
st, appr2 = call("GET", f"/risk/api/risk/{ref}/scoring-approval")
appr2 = must(st, appr2, "scoring approval after override")
check("the document quotes the ENFORCED (floored) confirm authority",
      p2["requiredAuthority"] == appr2["requiredAuthority"] and p2["requiredAuthority"],
      f"{p2.get('requiredAuthority')} vs {appr2.get('requiredAuthority')}")


# ---------------------------------------------------------------------------
print("== 8. THE INVARIANT — generating the document moves no authoritative figure ==")

FIELDS = ("modelGrade", "finalGrade", "modelScore", "pd", "lgd", "ead",
          "overridden", "overrideNotches", "reasonCode", "overriddenBy",
          "confirmed", "confirmedBy", "approvalStatus", "requiredAuthority")

st, pre = call("GET", f"/risk/api/risk/{ref}/rating")
pre = must(st, pre, "rating pre-invariant")
st, pre_sum = call("GET", f"/risk/api/risk/{ref}")
pre_sum = must(st, pre_sum, "summary pre-invariant")

for i in range(3):
    st, again = call("GET", f"/risk/api/risk/{ref}/company-rating", actor=READER)
    must(st, again, f"company rating run {i + 1}")
    check(f"run {i + 1}: the document reproduces the same grade and PD",
          again["rating"]["finalGrade"] == pre["finalGrade"] and again["rating"]["pd"] == pre["pd"],
          f"{again['rating'].get('finalGrade')}/{again['rating'].get('pd')}")

st, post = call("GET", f"/risk/api/risk/{ref}/rating")
post = must(st, post, "rating post-invariant")
drift = {k: (pre.get(k), post.get(k)) for k in FIELDS if pre.get(k) != post.get(k)}
check("the authoritative rating row is byte-identical after 3 document runs", not drift, json.dumps(drift))

st, post_sum = call("GET", f"/risk/api/risk/{ref}")
post_sum = must(st, post_sum, "summary post-invariant")
check("capital of record byte-identical after the document runs",
      pre_sum["capital"]["rwa"] == post_sum["capital"]["rwa"]
      and pre_sum["capital"]["capitalRequired"] == post_sum["capital"]["capitalRequired"],
      f"{pre_sum['capital']} vs {post_sum['capital']}")
check("pricing of record byte-identical after the document runs",
      pre_sum["pricing"]["recommendedRate"] == post_sum["pricing"]["recommendedRate"]
      and pre_sum["pricing"]["raroc"] == post_sum["pricing"]["raroc"],
      f"{pre_sum['pricing']} vs {post_sum['pricing']}")

# No new ratings row may appear: the document must not trigger a scoring run.
check("no extra scoring run was created by generating the document",
      doc2["rating"]["scoringRuns"] == again["rating"]["scoringRuns"],
      f"{doc2['rating'].get('scoringRuns')} vs {again['rating'].get('scoringRuns')}")


# ---------------------------------------------------------------------------
print("== 9. The run is auditable and stamped as a deterministic engine act ==")

st, events = call("GET", f"/risk/api/audit/subject?type=Application&id={ref}")
events = must(st, events, "audit subject")
gen = [e for e in events if e["eventType"] == "COMPANY_RATING_REPORT_GENERATED"]
check("the document run stamps COMPANY_RATING_REPORT_GENERATED", len(gen) >= 1, str(len(gen)))
check("the run is stamped SYSTEM (a deterministic engine act, never AI)",
      all(e["actorType"] == "SYSTEM" for e in gen),
      str(sorted({e["actorType"] for e in gen})))
check("no run is stamped AI", not any(e["actorType"] == "AI" for e in gen),
      str(sorted({e["actorType"] for e in gen})))
check("the audit detail names the requesting human and the assembled-only nature",
      all(e["detail"].get("runBy") == READER and e["detail"].get("assembledOnly") is True for e in gen),
      json.dumps([e["detail"] for e in gen])[:300])
check("the audit detail carries the grade the document published",
      any(e["detail"].get("finalGrade") == post["finalGrade"] for e in gen),
      json.dumps([e["detail"].get("finalGrade") for e in gen]))
check("no RATING_* movement event was stamped by the report runs",
      len([e for e in events if e["eventType"] == "RATING_OVERRIDDEN"]) == 1,
      str([e["eventType"] for e in events if e["eventType"].startswith("RATING_")]))


print()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
