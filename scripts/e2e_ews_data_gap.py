#!/usr/bin/env python3
"""
U1e — the EWS data gap: an early-warning ratio that is not a figure is NOT_EVALUATED, never read as a pass.

Through the gateway (HELIX_GATEWAY, default the integrated stack). Two booked deals:
  A  a spread with real leverage and coverage figures (both ratios are figures);
  C  a spread whose EBITDA is negative, so StandardRatios publishes a NET_LEVERAGE that is a FALLBACK, not a figure
     (the old scan read it as a healthy leverage).

What is asserted:
  1. The run: POST /portfolio/api/portfolio/exposures/{ref}/ews/run answers the scan's signals and every ratio rule's
     state. A: NET_LEVERAGE and DSCR EVALUATED, no reason. C: NET_LEVERAGE NOT_EVALUATED with the reason (its
     denominator EBITDA), the observed value quoted as the credit inputs carry it; DSCR EVALUATED.
  2. No signal moves with the trigger disabled (as shipped): EWS_TRIGGER/RATIO_DATA_GAP is seeded ACTIVE with
     enabled:false and illustrative; every scan's LEVERAGE_SPIKE / DSCR_PRESSURE set equals an independent oracle of the
     OLD rule (absent leverage = 0.0, absent DSCR = 99.0, the EWS_TRIGGER thresholds) over the deal's own credit inputs,
     no RATIO_DATA_GAP is raised, and the run's signals equal the plain scan's signals field for field.
  3. The trail: the EWS_SCAN event of C names the ratio not evaluated; A's EWS_SCAN detail is the signal count as before.
  4. The seeded payload, re-submitted through the API (maker-checker), is accepted; maker = checker is refused.
  5. Enabled (maker-checker, restored in `finally`): C gains EXACTLY one RATIO_DATA_GAP signal (MEDIUM, INTERNAL) naming
     NET_LEVERAGE, every other signal unchanged; A is byte-identical (no gap signal).
  6. Safety contract: rating, pricing, capital, decisions, limits, status and the booked exposure of both deals are
     byte-identical across every scan.

Run:  python3 scripts/e2e_ews_data_gap.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as K  # noqa: E402
from _knowledge_harness import call, canon, check, must, q  # noqa: E402

SUF = K.SUF
PF = "/portfolio/api/portfolio"
GAP = "RATIO_DATA_GAP"
MAKER, CHECKER = "ews.gap.maker", "ews.gap.checker"
ORIGINAL = {}


def line(v):
    return {"value": v, "sourceDocument": "ews-gap.pdf", "sourcePage": "P1", "coordinates": "x", "confidence": 0.95}


def period(label, rev, cogs, opex, cfo):
    vals = dict(REVENUE=rev, COGS=cogs, OPERATING_EXPENSES=opex, DEPRECIATION=0.04 * rev, INTEREST_EXPENSE=0.03 * rev,
                TAX=0.0, TOTAL_ASSETS=6e9, CURRENT_ASSETS=2.5e9, CASH=0.3e9, CURRENT_LIABILITIES=1.5e9,
                SHORT_TERM_DEBT=0.5e9, LONG_TERM_DEBT=1.2e9, CURRENT_PORTION_LTD=0.2e9, NET_WORTH=2.8e9, CFO=cfo)
    return {"label": label, "gaap": "IND_AS", "currency": "INR", "lines": {k: line(round(v)) for k, v in vals.items()}}


def booked(tag, periods):
    cp = K.make_cp(f"EwsGap{tag}", "rm.user", sector="MANUFACTURING")
    app = must(*call("POST", "/origination/api/applications", {
        "counterpartyId": cp["id"], "counterpartyRef": cp["reference"], "counterpartyName": cp["legalName"],
        "jurisdiction": "IN-RBI", "segment": "MID_CORPORATE", "facilityType": "TERM_LOAN", "requestedAmount": 40_000_000,
        "currency": "INR", "tenorMonths": 36, "purpose": "Capex", "collateralType": "CASH", "collateralValue": 40_000_000,
        "secured": True}, actor="rm.user"), f"application {tag}")
    ref = app["reference"]
    must(*call("POST", f"/origination/api/applications/{ref}/spread", {"periods": periods}, actor="analyst.user"), f"spread {tag}")
    must(*call("POST", f"/origination/api/applications/{ref}/spread/confirm", actor="credit.officer"), f"confirm {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/rate", actor="analyst.user"), f"rate {tag}")
    call("POST", f"/risk/api/risk/{ref}/rating/confirm", actor="credit.officer")
    must(*call("POST", f"/risk/api/risk/{ref}/capital", actor="credit.ops"), f"capital {tag}")
    must(*call("POST", f"/risk/api/risk/{ref}/pricing", actor="rm.user"), f"pricing {tag}")
    must(*call("POST", f"{PF}/exposures/{ref}/register", {"daysPastDue": 0}, actor="credit.ops"), f"book {tag}")
    return cp, ref


def state(ref):
    _, e = call("GET", f"{PF}/exposures/{ref}")
    e = e if isinstance(e, dict) else {}
    return canon({"figures": K.figures_of_record(ref),
                  "exposure": {k: e.get(k) for k in ("ead", "pd", "lgd", "finalGrade", "daysPastDue", "status", "stage")}})


def master(key):
    st, rec = call("GET", f"/config/api/masters/EWS_TRIGGER/{q(key)}")
    return rec if st == 200 else None


def submit(key, payload, maker=MAKER):
    return call("POST", "/config/api/masters/EWS_TRIGGER", {"recordKey": key, "jurisdiction": None, "payload": payload}, actor=maker)


def govern(key, payload):
    rec = must(*submit(key, payload), f"submit EWS_TRIGGER/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve EWS_TRIGGER/{key}")


def scan(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/scan", actor="portfolio.manager"), f"scan {ref}")


def run(ref):
    return must(*call("POST", f"{PF}/exposures/{ref}/ews/run", actor="portfolio.manager"), f"run {ref}")


def content(sigs):
    """A scan's signals without their row identity (each scan replaces the rows)."""
    keep = ("applicationReference", "counterpartyRef", "counterpartyName", "signalType", "severity", "source", "score",
            "rationale", "proposedAction", "status")
    return sorted(canon({k: s.get(k) for k in keep}) for s in sigs)


def bound(v, fallback):
    """The EWS_TRIGGER threshold as portfolio reads it: a number, or a ">4.0" / "<1.1" string with its operator dropped."""
    if v is None:
        return fallback
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"^[<>=]+", "", str(v).strip()).strip()
    try:
        return float(s) if s else fallback
    except ValueError:
        return fallback


def old_rule(ref):
    """An independent oracle of the PRE-U1e leverage / coverage rule: getOrDefault(NET_LEVERAGE, 0.0) > amber and
    getOrDefault(DSCR, 99.0) < amber, each only while its EWS_TRIGGER is enabled (absent trigger = enabled, 4.0 / 1.1)."""
    _, ci = call("GET", f"/origination/api/applications/{ref}/credit-inputs")
    ratios = (ci or {}).get("ratios") or {}
    out = set()
    lev_t, dscr_t = master("NET_LEVERAGE"), master("DSCR")
    lev_p, dscr_p = (lev_t or {}).get("payload") or {}, (dscr_t or {}).get("payload") or {}
    lev_on = lev_t is None or lev_p.get("enabled") is not False
    dscr_on = dscr_t is None or dscr_p.get("enabled") is not False
    lev = ratios.get("NET_LEVERAGE")
    lev = 0.0 if lev is None else lev
    dscr = ratios.get("DSCR")
    dscr = 99.0 if dscr is None else dscr
    if lev_on and lev > bound((lev_p.get("thresholds") or {}).get("amber"), 4.0):
        out.add("LEVERAGE_SPIKE")
    if dscr_on and dscr < bound((dscr_p.get("thresholds") or {}).get("amber"), 1.1):
        out.add("DSCR_PRESSURE")
    return out, ratios


def ratio_types(sigs):
    return {s["signalType"] for s in sigs if s["signalType"] in ("LEVERAGE_SPIKE", "DSCR_PRESSURE")}


def checks_by_ratio(r):
    return {c["ratio"]: c for c in r.get("ratioChecks") or []}


def scan_events(ref):
    return [e for e in K.audit("portfolio", "Application", ref) if e.get("eventType") == "EWS_SCAN"]


def body(_provider):
    K.seed_actor(MAKER, "EWS gap maker (regression)", ["CONFIG_ADMIN"])
    K.seed_actor(CHECKER, "EWS gap checker (regression)", ["CONFIG_ADMIN"])
    K.invalidate_rbac()

    print("\n-- 0. two booked deals: real figures (A) and a negative EBITDA (C) --")
    _, ref_a = booked("A", [period("FY2024", 5e9, 3.2e9, 0.9e9, 0.7e9), period("FY2023", 4.5e9, 2.95e9, 0.85e9, 0.6e9)])
    _, ref_c = booked("C", [period("FY2024", 1e9, 0.9e9, 0.2e9, 0.3e9), period("FY2023", 1e9, 0.85e9, 0.2e9, 0.3e9)])
    before = {ref_a: state(ref_a), ref_c: state(ref_c)}

    print("\n-- 1. the seeded trigger: ACTIVE, enabled:false, illustrative --")
    seeded = master(GAP)
    ORIGINAL["payload"] = (seeded or {}).get("payload")
    p = (seeded or {}).get("payload") or {}
    check("EWS_TRIGGER/RATIO_DATA_GAP is seeded ACTIVE, disabled and illustrative",
          seeded is not None and seeded.get("status") == "ACTIVE" and p.get("enabled") is False and p.get("illustrative") is True,
          canon(seeded)[:300])
    check("...global (no jurisdiction) and not a conduct trigger", seeded is not None and seeded.get("jurisdiction") is None
          and "conductMetric" not in p, canon(seeded)[:200])

    print("\n-- 2. the run: per ratio, EVALUATED / NOT_EVALUATED with its reason --")
    ra, rc = run(ref_a), run(ref_c)
    ca, cc = checks_by_ratio(ra), checks_by_ratio(rc)
    check("the run names the deal and the counterparty", ra.get("applicationReference") == ref_a and ra.get("counterpartyRef"),
          canon(ra)[:200])
    check("A: NET_LEVERAGE and DSCR are EVALUATED with no reason",
          all(ca.get(k, {}).get("state") == "EVALUATED" and ca.get(k, {}).get("reason") is None for k in ("NET_LEVERAGE", "DSCR")),
          canon(ca))
    _, ratios_c = old_rule(ref_c)
    lev_c = cc.get("NET_LEVERAGE", {})
    check("C: NET_LEVERAGE is NOT_EVALUATED (never a pass), naming its EBITDA denominator",
          lev_c.get("state") == "NOT_EVALUATED" and "EBITDA" in (lev_c.get("reason") or ""), canon(lev_c))
    check("...its observed value is quoted as the credit inputs carry it (the fallback), never replaced",
          lev_c.get("observed") == ratios_c.get("NET_LEVERAGE"), f"{lev_c.get('observed')} vs {ratios_c.get('NET_LEVERAGE')}")
    check("C: DSCR is EVALUATED (a coverage convention, not a fallback)", cc.get("DSCR", {}).get("state") == "EVALUATED",
          canon(cc.get("DSCR")))
    check("every ratio check states the rule's operator and threshold",
          all(c.get("operator") in (">", "<") and isinstance(c.get("threshold"), (int, float)) for c in list(ca.values()) + list(cc.values())),
          canon([ca, cc]))

    print("\n-- 3. no signal moves while the trigger is disabled --")
    for tag, ref, r in (("A", ref_a, ra), ("C", ref_c, rc)):
        want, _ = old_rule(ref)
        check(f"{tag}: the leverage / coverage signals equal the OLD rule's (oracle over the credit inputs)",
              ratio_types(r["signals"]) == want, f"{ratio_types(r['signals'])} vs {want}")
        check(f"{tag}: no {GAP} signal is raised", all(s["signalType"] != GAP for s in r["signals"]), "")
        plain = scan(ref)
        check(f"{tag}: the run's signals equal the plain scan's, field for field", content(plain) == content(r["signals"]),
              f"{content(plain)} vs {content(r['signals'])}")

    print("\n-- 4. the trail --")
    ev_c = scan_events(ref_c)
    ev_a = scan_events(ref_a)
    ne = ((ev_c[0].get("detail") or {}).get("ratiosNotEvaluated") if ev_c else None) or []
    check("C's EWS_SCAN event names NET_LEVERAGE as not evaluated, with its reason",
          any(x.get("ratio") == "NET_LEVERAGE" and x.get("state") == "NOT_EVALUATED" and x.get("reason") for x in ne), canon(ne))
    # the trail stamps capability / modelCall on every advisory event; the scan's own detail is the signal count only
    check("A's EWS_SCAN detail is the signal count as before (no ratiosNotEvaluated key)",
          ev_a and all(set((e.get("detail") or {}).keys()) - {"capability", "modelCall"} == {"signalCount"} for e in ev_a),
          canon([e.get("detail") for e in ev_a]))

    print("\n-- 5. the seeded payload through the API; maker-checker --")
    st, rec = submit(GAP, ORIGINAL["payload"])
    check("the seeded payload, re-submitted through the API, is accepted (PENDING)", st == 200 and rec.get("status") != "ACTIVE",
          f"{st} {rec}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=MAKER)
    check("maker = checker is refused 403", st == 403, f"{st} {b}")
    st, b = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=CHECKER)
    check("another person approves it", st == 200 and (b or {}).get("status") == "ACTIVE", f"{st} {b}")

    print("\n-- 6. enabled (maker-checker): exactly the gap signal --")
    base_a, base_c = content(scan(ref_a)), content(scan(ref_c))
    enabled = dict(ORIGINAL["payload"] or {})
    enabled["enabled"] = True
    govern(GAP, enabled)
    ea, ec = run(ref_a), run(ref_c)
    gap = [s for s in ec["signals"] if s["signalType"] == GAP]
    check("C gains exactly one RATIO_DATA_GAP signal (MEDIUM, INTERNAL) naming NET_LEVERAGE",
          len(gap) == 1 and gap[0]["severity"] == "MEDIUM" and gap[0]["source"] == "INTERNAL"
          and "NET_LEVERAGE" in gap[0]["rationale"], canon(gap))
    check("...every other signal of C is unchanged", content([s for s in ec["signals"] if s["signalType"] != GAP]) == base_c,
          f"{content(ec['signals'])} vs {base_c}")
    check("A (both ratios figures) is byte-identical: no gap signal", content(ea["signals"]) == base_a,
          f"{content(ea['signals'])} vs {base_a}")
    restore()
    rc2 = run(ref_c)
    check("restored to disabled, the gap signal is gone again", all(s["signalType"] != GAP for s in rc2["signals"]), "")

    print("\n-- 7. nothing of record moved --")
    for ref in (ref_a, ref_c):
        check(f"{ref}: rating, pricing, capital, decisions, limits, status and the booked exposure are byte-identical",
              state(ref) == before[ref], "")


def restore():
    if ORIGINAL.get("payload") is not None:
        cur = master(GAP)
        if cur is None or canon(cur.get("payload")) != canon(ORIGINAL["payload"]):
            govern(GAP, ORIGINAL["payload"])


def main(provider):
    try:
        body(provider)
    finally:
        try:
            restore()
        except Exception as e:  # noqa: BLE001
            check("the trigger was restored", False, str(e))


if __name__ == "__main__":
    K.main_with("e2e_ews_data_gap", main)
