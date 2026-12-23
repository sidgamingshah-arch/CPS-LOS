#!/usr/bin/env python3
"""
Theme Q (BDB week 4, lane a) — the stateless repayment simulator, e2e through the gateway.

  1. Rows recomputed in Python Decimal (ROUND_HALF_UP to minor units) equal the answer for EMI, EQUAL_PRINCIPAL and
     BULLET, monthly and quarterly, with a moratorium and in BHD (3 decimals); the principals sum to P exactly.
  2. Prefill from a named deal: amount / currency / tenor from the FACILITY, the rate from the PRICING_OF_RECORD (said
     whether accepted), every input labelled; a default first due date is DEFAULT_ONE_PERIOD.
  3. Refusals (400): an unknown parameter, no rate stated, a tenor that is not a multiple of the period.
  4. It writes nothing: no audit event by the caller, no human event in decision-service, no schedule version.
  5. The print page: the nonce CSP is the first head element, it is headed NOT A SCHEDULE OF RECORD, no other script.
"""
import re
import time
import uuid
from datetime import date
from decimal import Decimal

from _servicing_fixture import Suite, call, msg, qs, recompute, rows_equal, build_deal, snapshot

S = Suite("e2e_repayment_simulator")
SIM = "/decision/api/servicing/simulate"

print("== 1. The engine, recomputed in Python Decimal ==")
cases = [
    ("EMI", "MONTHLY", 1_000_000, "INR", "0.095", 24, 0, "2027-01-31"),
    ("EMI", "QUARTERLY", 5_000_000, "USD", "0.0725", 36, 6, "2027-03-31"),
    ("EQUAL_PRINCIPAL", "MONTHLY", 777_777.77, "INR", "0.11", 18, 3, "2027-02-28"),
    ("EQUAL_PRINCIPAL", "QUARTERLY", 1_234_567, "BHD", "0.065", 24, 0, "2027-01-15"),
    ("BULLET", "MONTHLY", 250_000, "BHD", "0.0525", 12, 0, "2027-05-31"),
    ("BULLET", "QUARTERLY", 9_999_999.99, "INR", "0.08", 30, 6, "2027-01-31"),
    ("EMI", "MONTHLY", 100_000.123, "BHD", "0.0", 10, 2, "2027-01-30"),
]
for method, freq, p, ccy, rate, tenor, mor, first in cases:
    st, b = call("GET", f"{SIM}?" + qs({"principal": p, "currency": ccy, "annualRate": rate, "tenorMonths": tenor,
                                         "method": method, "frequency": freq, "moratoriumMonths": mor,
                                         "firstDueDate": first}), actor=None)
    label = f"{method} {freq} {ccy} {p} @ {rate} {tenor}m (moratorium {mor})"
    if not S.check(f"{label}: 200", st == 200, f"{st} {b}"):
        continue
    exp = recompute(p, ccy, rate, method, freq, tenor, mor, date.fromisoformat(first))
    ok, why = rows_equal(b["rows"], exp)
    S.check(f"{label}: every row equals the Python recompute", ok, why)
    P = sum(Decimal(str(r["principal"])) for r in b["rows"])
    S.check(f"{label}: principals sum to P exactly", P == Decimal(str(b["principal"])), f"{P} vs {b['principal']}")
    S.check(f"{label}: the last row closes at 0", Decimal(str(b["rows"][-1]["closing"])) == 0, b["rows"][-1])
    S.check(f"{label}: moratorium rows carry interest only",
            all(Decimal(str(r["principal"])) == 0 for r in b["rows"][:mor // (1 if freq == "MONTHLY" else 3)]), "")
    S.check(f"{label}: labelled a simulation, not a schedule of record",
            b["label"] == "DETERMINISTIC · SIMULATION — not a schedule of record", b.get("label"))
bhd = call("GET", f"{SIM}?" + qs({"principal": "1000.0005", "currency": "BHD", "annualRate": "0.05",
                                   "tenorMonths": 3, "method": "EMI", "frequency": "MONTHLY",
                                   "firstDueDate": "2027-01-31"}), actor=None)[1]
S.check("BHD figures carry 3 decimals (minor units from java.util.Currency)",
        bhd["minorUnits"] == 3 and str(bhd["principal"]) == "1000.001", bhd.get("principal"))
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "XQQ", "annualRate": "0.05", "tenorMonths": 3,
                                     "method": "EMI", "frequency": "MONTHLY"}), actor=None)
S.check("an unknown currency is 409 CURRENCY_MINOR_UNITS_NOT_STATED",
        st == 409 and "CURRENCY_MINOR_UNITS_NOT_STATED" in msg(b), f"{st} {b}")

print("\n== 2. Prefill from a named deal, every input labelled ==")
deal = build_deal(S, "SIM", release=False)
ref, fref = deal["ref"], deal["fref"]
before = snapshot(ref, deal["cif"])
st, b = call("GET", f"{SIM}?" + qs({"applicationReference": ref, "facilityRef": fref, "method": "EMI",
                                     "frequency": "MONTHLY"}), actor=None)
S.check("prefilled simulation 200", st == 200, f"{st} {b}")
if st == 200:
    i = b["inputs"]
    S.check("principal from the FACILITY", i["principal"]["source"] == "FACILITY"
            and Decimal(str(i["principal"]["value"])) == Decimal(600_000_000), i["principal"])
    S.check("currency from the FACILITY", i["currency"] == {"value": "INR", "source": "FACILITY"}, i["currency"])
    S.check("tenor from the FACILITY", i["tenorMonths"] == {"value": 60, "source": "FACILITY"}, i["tenorMonths"])
    S.check("rate from the PRICING_OF_RECORD, said accepted",
            i["annualRate"]["source"] == "PRICING_OF_RECORD" and "accepted by" in i["annualRate"].get("note", ""),
            i["annualRate"])
    S.check("a default first due date is DEFAULT_ONE_PERIOD",
            i["firstDueDate"]["source"] == "DEFAULT_ONE_PERIOD", i["firstDueDate"])
    S.check("entered figures are ENTERED", i["method"]["source"] == "ENTERED", i["method"])
    rate = i["annualRate"]["value"]
    exp = recompute(600_000_000, "INR", rate, "EMI", "MONTHLY", 60, 0, date.fromisoformat(b["firstDueDate"]))
    ok, why = rows_equal(b["rows"], exp)
    S.check("the prefilled rows equal the Python recompute", ok, why)
st, b = call("GET", f"{SIM}?" + qs({"applicationReference": ref, "facilityRef": fref, "method": "BULLET",
                                     "frequency": "QUARTERLY", "principal": 1000, "annualRate": "0.07"}), actor=None)
S.check("an entered figure wins over the prefill (ENTERED)",
        st == 200 and b["inputs"]["principal"]["source"] == "ENTERED"
        and b["inputs"]["annualRate"]["source"] == "ENTERED", f"{st} {b if st != 200 else b['inputs']}")
unacc = build_deal(S, "SIMU", release=False, accept_pricing=False)
st, b = call("GET", f"{SIM}?" + qs({"applicationReference": unacc["ref"], "facilityRef": unacc["fref"],
                                     "method": "EMI", "frequency": "MONTHLY"}), actor=None)
S.check("an unaccepted price of record is said so",
        st == 200 and b["inputs"]["annualRate"]["source"] == "PRICING_OF_RECORD"
        and "NOT YET ACCEPTED" in b["inputs"]["annualRate"].get("note", ""), f"{st} {b}")

print("\n== 3. Refusals ==")
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "INR", "annualRate": "0.05", "tenorMonths": 12,
                                     "method": "EMI", "frequency": "MONTHLY", "rate": "0.05"}), actor=None)
S.check("an unknown parameter is 400 naming it", st == 400 and "rate" in msg(b) and "Unknown" in msg(b), f"{st} {b}")
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "INR", "tenorMonths": 12, "method": "EMI",
                                     "frequency": "MONTHLY"}), actor=None)
S.check("no rate is 400 SIMULATION_RATE_NOT_STATED", st == 400 and "SIMULATION_RATE_NOT_STATED" in msg(b),
        f"{st} {b}")
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "INR", "annualRate": "0.05", "tenorMonths": 13,
                                     "method": "EMI", "frequency": "QUARTERLY"}), actor=None)
S.check("a tenor not a multiple of the period is 400", st == 400 and "multiple" in msg(b), f"{st} {b}")
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "INR", "annualRate": "0.05", "tenorMonths": 12,
                                     "moratoriumMonths": 2, "method": "EMI", "frequency": "QUARTERLY"}), actor=None)
S.check("a moratorium not a multiple of the period is 400", st == 400 and "multiple" in msg(b), f"{st} {b}")
st, b = call("GET", f"{SIM}?" + qs({"principal": 1000, "currency": "INR", "annualRate": "9.5", "tenorMonths": 12,
                                     "method": "EMI", "frequency": "MONTHLY"}), actor=None)
S.check("a percentage entered as a rate is 400 (a decimal is asked)", st == 400 and "decimal" in msg(b), f"{st} {b}")
st, b = call("GET", f"{SIM}?" + qs({"applicationReference": ref, "method": "EMI", "frequency": "MONTHLY"}),
             actor=None)
S.check("a deal without its facility is 400", st == 400, f"{st} {b}")
t0 = time.time()
st, b = call("GET", f"{SIM}?" + qs({"principal": 1, "currency": "USD", "annualRate": "0.1", "tenorMonths": 2_000_000_000,
                                     "method": "EQUAL_PRINCIPAL", "frequency": "MONTHLY"}), actor=None)
S.check("a tenor above the engine's 480-month ceiling is 400, refused at once (no unbounded schedule is built)",
        st == 400 and "ceiling" in msg(b) and time.time() - t0 < 10, f"{st} {b}")
for path in (SIM + "/print",):
    st, b = call("GET", f"{path}?" + qs({"principal": 1, "currency": "USD", "annualRate": "0.1", "tenorMonths": 481,
                                          "method": "EMI", "frequency": "MONTHLY"}), actor=None, raw=True)
    S.check("... and the print page refuses it too", st == 400, st)

print("\n== 4. The simulator and its print write nothing ==")
probe = "sim.probe." + uuid.uuid4().hex[:8]
st, latest = call("GET", "/decision/api/audit?limit=1")
before_id = latest[0]["id"] if latest else 0
st, sched_before = call("GET", f"/decision/api/servicing/{ref}/facilities/{fref}/schedules")
for path in (SIM, SIM + "/print"):
    st, body = call("GET", f"{path}?" + qs({"applicationReference": ref, "facilityRef": fref, "method": "EMI",
                                             "frequency": "MONTHLY"}), actor=probe, raw=path.endswith("print"))
    answered = st == 200 and (("<td" in body) if path.endswith("print") else bool((body or {}).get("rows")))
    S.check(f"the prefilled {'print' if path.endswith('print') else 'simulation'} answered with its rows "
            "(so 'writes nothing' below is measured on a call that ran)", answered, f"{st} {str(body)[:200]}")
st, by_probe = call("GET", f"/decision/api/audit?actor={probe}")
S.check("no audit event by the caller", st == 200 and by_probe == [], f"{st} {by_probe}")
st, newer = call("GET", "/decision/api/audit?limit=200")
human_new = [e for e in (newer or []) if e["id"] > before_id and e.get("actorType") == "HUMAN"]
S.check("no human audit event in decision-service since", human_new == [], human_new[:3])
st, sched_after = call("GET", f"/decision/api/servicing/{ref}/facilities/{fref}/schedules")
S.check("no schedule version written", sched_before == [] and sched_after == [], f"{sched_before} {sched_after}")
S.check("the figures of record are byte-identical", snapshot(ref, deal["cif"]) == before, "")

print("\n== 5. The print page ==")
st, html = call("GET", f"{SIM}/print?" + qs({"principal": 1000, "currency": "INR", "annualRate": "0.05",
                                               "tenorMonths": 12, "method": "EMI", "frequency": "MONTHLY",
                                               "firstDueDate": "2027-01-31"}), actor=None, raw=True)
S.check("print 200", st == 200, st)
head = html.split("<head>", 1)[1] if "<head>" in html else ""
S.check("the first head element is the nonce CSP",
        head.startswith('<meta http-equiv="Content-Security-Policy"') and "script-src 'nonce-" in head[:400], head[:200])
S.check("headed NOT A SCHEDULE OF RECORD", "REPAYMENT SIMULATION — NOT A SCHEDULE OF RECORD, NOT AN OFFER" in html, "")
S.check("every row printed (12 rows + header)", html.count("<tr>") >= 13, html.count("<tr>"))
scripts = re.findall(r"<script[^>]*>", html)
S.check("no un-nonced script on the page", all("nonce=" in s for s in scripts), scripts)

S.finish()
