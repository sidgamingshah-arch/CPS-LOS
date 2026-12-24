#!/usr/bin/env python3
"""
U2 lane e: the charges schedule, through the gateway (docs/handoff/u2-brief-e.md item 7).

  --capture-golden   writes scripts/fixtures/docgen_golden_charges_en.json from the RUNNING stack (the probe template
                     ZZ_GOLDEN_CHARGES on a deal of its own, names and references normalised).
  --skip-private     skips section 9 (the two private decision-service boots).

Sections:
  0. Clean-up of a ZZ_ probe left in force by an aborted run; the figures of record of a decided, booked deal and the
     proposals every shipped format (and the no-format default) renders, read BEFORE any probe is in force.
  1. Masters: every validator refusal is 400 (one per rule of item 1, plus: taxCode required — a TAX_RATE code or
     EXEMPT —, EXEMPT reserved as a TAX_RATE key, a money value past the currency's minor units, a money-bearing SLAB /
     min / max schedule with no currency); the seeds (TAX_RATE/GST IN-RBI inert, en:charges_schedule ACTIVE)
     re-submitted through the API are accepted, then rejected so nothing is left pending.
  2. No schedule in force: the read lists no line and states no total; the letter refuses CHARGES_NOT_STATED.
  3. Hand-computed lines: flat, %, both slab modes, an amount exactly on an upTo, min / max clamp, the HALF_UP tie
     after an EVEN digit, tax, the deal-jurisdiction record beating the global one, a retired deal-jurisdiction record
     shadowing an in-force global one (no line), another jurisdiction never read, a segment `when`; every line's
     taxBasis (EXEMPT / TAX_RATE) and amountBasis (FACILITY_DEAL_AMOUNT for a percent / slab charge).
  4. Documents: ZZ_GOLDEN_CHARGES equals its golden (an EXEMPT line's tax reads "(exempt)") and stores a charges
     fingerprint; a caller's variables.charges does not reach it; every shipped English document equals
     docgen_golden_en.json and no shipped letter's stored variables carry `charges` (nor a charges fingerprint).
  5. Proposals: the probe format (no segment) renders `charges`; every shipped format and the no-format preview are
     byte-identical before and after, with probe schedules in force.
  6. Waivers: X-Actor 400, blank reason 400, person 403, role 403, SoD 403, RM of record 403, no-line 404,
     NOT_WAIVABLE / PENDING / EXISTS / DECIDED / MOVED 409; an approved waiver applies, then reads STALE when the
     line moves; a waiver refused MOVED is still PROPOSED; the letter refuses CHARGE_WAIVER_PENDING. The document
     confirm re-runs the guards: unchanged 200; a waiver proposed after generate 409 CHARGE_WAIVER_PENDING; the
     charges moved since generate 409 CHARGES_MOVED; a document naming charges_schedule with no fingerprint 409
     CHARGES_MOVED; a document carrying no charges confirms as before. The unrated deal's facilities, limit nodes and
     application status are byte-identical across every waiver act (in windows split at the facility-amount PATCHes,
     which move them by design); its risk / exposure / ECL / decision reads are asserted absent at each window's start
     (no rating, capital or pricing; 404 on the others), so a waiver creating one would show as a change.
  7. NOT_STATED: currency mismatch ("schedule in INR, facility in USD; nothing is converted"), missing minor units,
     a missing / retired TAX_RATE and the inert GST seed — each with its currency total null and the deal total
     NOT_STATED; then MIXED_CURRENCY; the letter refuses.
  8. Waivers proposed, approved and rejected on the decided, booked deal; then its figures of record (rating, pricing,
     capital, routing basis, status, exposure, ECL) are byte-identical to section 0's.
  9. Two private decision-services: the charges client closed (read 502, the probe proposal NOT_STATED, the letter
     502 with no document, each 502 naming config-service and the CHARGE_SCHEDULE master) and counterparty-service
     closed (the approve 502 at the RM-of-record read, still PROPOSED).

A HELIX_DATA_DIR reused from a run before taxCode was required may hold ZZ_ schedules without one; section 0 re-versions
them (taxCode EXEMPT, retired), since the charges read re-validates every record it reads (409 CHARGE_MASTER_INVALID).
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, msg  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, "scripts", "fixtures", "docgen_golden_charges_en.json")
GOLDEN_EN = os.path.join(ROOT, "scripts", "fixtures", "docgen_golden_en.json")
TEMPLATE = "ZZ_GOLDEN_CHARGES"
TEMPLATE_PAYLOAD = {"format": "DOCX", "clauses": ["sanction_summary", "charges_schedule", "acceptance"],
                    "illustrative": True}
FORMAT = "ZZ_CHARGES_FORMAT"
FORMAT_PAYLOAD = {"label": "Probe CAM with the charges section",
                  "sections": [{"key": "facilities", "title": "Facilities"},
                               {"key": "charges", "title": "Charges schedule"}]}
RM_OFFICER = "charges.rm.officer"      # holds RM and CREDIT_OFFICER: the RM of record who could otherwise approve
RM_TWO = "charges.rm.two"              # holds RM only: neither the proposer nor the RM of record (the role 403)
SERVICE_BOT = "charges.service.bot"    # DECLARED SERVICE, holding RM and CREDIT_OFFICER (the person 403)
JUR = "IN-RBI"
MAKER, CHECKER = "config.admin", "config.checker"
SCHED, TAX = "CHARGE_SCHEDULE", "TAX_RATE"
CAPTURE = "--capture-golden" in sys.argv
SKIP_PRIVATE = "--skip-private" in sys.argv


def D(x):
    return Decimal(str(x))


def q2(x):
    return D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ masters

def active(type_):
    st, rows = call("GET", f"/config/api/masters/{type_}", actor="rm.user")
    must(st, rows, f"list {type_}")
    return rows


def find(type_, key, jur=None):
    for r in active(type_):
        rj = r.get("jurisdiction") or None
        if r.get("recordKey") == key and (rj or None) == (jur or None):
            return r
    return None


def put(type_, key, payload, jur=None):
    """Submit and approve one version (maker-checker)."""
    rec = must(*call("POST", f"/config/api/masters/{type_}",
                     {"recordKey": key, "jurisdiction": jur, "payload": payload}, actor=MAKER),
               f"submit {type_}/{key}@{jur}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER),
         f"approve {type_}/{key}@{jur}")


def _repair(type_, payload):
    """A probe schedule written before taxCode / a money currency were required, made valid to be retired."""
    p = dict(payload)
    if type_ == SCHED:
        p.setdefault("taxCode", "EXEMPT")
        money = p.get("basis") in ("FLAT", "SLAB") or "min" in p or "max" in p
        if money and not p.get("currency"):
            p["currency"] = "INR"
    return p


def retire(type_, key, jur=None):
    r = find(type_, key, jur)
    if r and ((r.get("payload") or {}).get("active") is not False or _repair(type_, r["payload"]) != r["payload"]):
        p = _repair(type_, r["payload"])
        p["active"] = False
        put(type_, key, p, jur)


def retire_all_probes():
    for t in (SCHED, TAX):
        for r in active(t):
            stale = t == SCHED and _repair(t, r.get("payload") or {}) != (r.get("payload") or {})
            if str(r.get("recordKey", "")).startswith("ZZ_") and (
                    (r.get("payload") or {}).get("active") is not False or stale):
                retire(t, r["recordKey"], r.get("jurisdiction") or None)


def submit_refused(type_, key, payload, needle, label, jur=None):
    st, b = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": jur, "payload": payload},
                 actor=MAKER)
    ok = check(label, st == 400 and needle.lower() in msg(b).lower(), (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        call("POST", f"/config/api/masters/records/{b['id']}/reject", actor=CHECKER)
    return ok


def flat(amount, ccy="INR", **kw):
    p = {"label": kw.pop("label", "Probe flat"), "basis": "FLAT", "frequency": "ONE_TIME", "currency": ccy,
         "amount": amount, "taxCode": kw.pop("taxCode", "EXEMPT"), "illustrative": True}
    p.update(kw)
    return p


def pct(rate, **kw):
    p = {"label": kw.pop("label", "Probe percent"), "basis": "PERCENT_OF_LIMIT", "frequency": "ONE_TIME",
         "rate": rate, "taxCode": kw.pop("taxCode", "EXEMPT"), "illustrative": True}
    p.update(kw)
    return p


def slab(mode, slabs, ccy="INR", **kw):
    p = {"label": kw.pop("label", "Probe slab"), "basis": "SLAB", "frequency": "ONE_TIME", "currency": ccy,
         "slabMode": mode, "slabs": slabs, "taxCode": kw.pop("taxCode", "EXEMPT"), "illustrative": True}
    p.update(kw)
    return p


def when(*types, segments=None):
    w = {}
    if types:
        w["facilityTypes"] = list(types)
    if segments:
        w["segments"] = segments
    return w


# ------------------------------------------------------------------ reads

def charges(ref):
    return call("GET", f"/decision/api/charges/{ref}", actor="rm.user")


def lines_of(read):
    return {(l["facilityRef"], l["chargeCode"]): l for l in (read or {}).get("lines") or []}


def docs_of(ref):
    st, b = call("GET", f"/decision/api/docs/applications/{ref}", actor="cad.officer")
    return len(b) if st == 200 and isinstance(b, list) else -1


def generate_template(ref, variables=None, template=TEMPLATE):
    return call("POST", f"/decision/api/docs/applications/{ref}/generate",
                {"templateKey": template, "variables": variables or {}}, actor="cad.officer")


def confirm_doc(doc_id, actor="credit.officer"):
    return call("POST", f"/decision/api/docs/{doc_id}/confirm", {"comment": "charges suite"}, actor=actor)


def doc_status(doc_id):
    st, b = call("GET", f"/decision/api/docs/{doc_id}", actor="cad.officer")
    return (b or {}).get("status") if st == 200 and isinstance(b, dict) else st


def ensure_template(key, payload):
    st, cur = call("GET", f"/config/api/masters/DOC_TEMPLATE_MASTER/{key}", actor="rm.user")
    if st == 200 and isinstance(cur, dict) and cur.get("payload") == payload:
        return
    put("DOC_TEMPLATE_MASTER", key, payload)


def ensure_format():
    st, rows = call("GET", "/config/api/masters/PROPOSAL_FORMAT", actor="rm.user")
    for r in rows or []:
        if r.get("recordKey") == FORMAT and r.get("payload") == FORMAT_PAYLOAD:
            return
    put("PROPOSAL_FORMAT", FORMAT, FORMAT_PAYLOAD)


def ensure_actor(key, roles, kind=None):
    st, rows = call("GET", "/config/api/masters/ACTOR_ROLE", actor="rm.user")
    payload = {"displayName": "Charges suite probe principal", "roles": list(roles)}
    if kind:
        payload["principalKind"] = kind
    for r in rows or []:
        if r.get("recordKey") == key and r.get("payload") == payload:
            return
    put("ACTOR_ROLE", key, payload)
    H.invalidate_rbac()


def previews(ref, codes):
    out = {}
    for c in [None] + codes:
        path = f"/decision/api/decisions/{ref}/credit-proposal/preview" + (f"?format={c}" if c else "")
        st, b = call("GET", path, actor="credit.officer")
        out[c or "<none>"] = (st, {k: (b or {}).get(k) for k in ("format", "sections", "markdown", "html")}
                              if isinstance(b, dict) else b)
    return out


def normalise(obj, names, refs):
    s = json.dumps(obj, ensure_ascii=False)
    for i, n in enumerate(sorted([n for n in names if n], key=len, reverse=True)):
        s = s.replace(json.dumps(n, ensure_ascii=False)[1:-1], f"<NAME{i}>")
    for i, r in enumerate(sorted([r for r in refs if r], key=len, reverse=True)):
        s = s.replace(r, f"<REF{i}>")
    return json.loads(s)


def doc_shape(d):
    return {"html": d.get("html"), "clauses": d.get("clauses"), "clauseOrder": d.get("clauseOrder"),
            "title": d.get("title")}


class _Adapter:
    """_servicing_fixture.build_deal's `suite` argument, on this harness's counters."""
    @staticmethod
    def must(st, body, label, status=200):
        return must(st, body, label, status)


def figures(ref, cif, booked=True):
    """booked=False only for deal_b, which is unrated and has no booked exposure by design."""
    import _servicing_fixture as SF
    snap = SF.snapshot(ref, cif, booked=booked)
    dst, dec = call("GET", f"/decision/api/decisions/{ref}", actor="rm.user")
    _, app = call("GET", f"/origination/api/applications/{ref}", actor="rm.user")
    rb = dec.get("routingBasis") if isinstance(dec, dict) else dec
    return json.dumps({"snapshot": snap, "decisionRead": dst, "routingBasis": rb,
                       "decisionStatus": (dec or {}).get("status") if isinstance(dec, dict) else None,
                       "applicationStatus": (app or {}).get("status") if isinstance(app, dict) else None},
                      sort_keys=True, default=str)


# deal B is unrated, unrouted and unbooked by design: B_FIGURES names what its snapshot compares, and b_absent() pins
# the reads that are absent by design, so an absence is never compared with an absence unchecked.
B_FIGURES = ("deal B's facilities, limit nodes and application status (its risk / exposure / ECL / decision reads stay "
             "absent: no rating, capital or pricing on the risk read, 404 on the exposure, ECL and decision reads, "
             "before and after)")


def b_absent(fb):
    """The problems (an empty list when none) with deal B's snapshot `fb` as the premise of every B_FIGURES check: the
    risk read is 200 with no rating, capital or pricing; the exposure, ECL and decision reads are 404; the facilities
    read is 200 with facilities and the application states a status. So a waiver that created a rating, a price, an
    exposure, an ECL run or a decision shows as a change, never as two equal absences (or two equal outages)."""
    f = json.loads(fb)
    s = json.loads(f["snapshot"])
    out = []
    rst, risk = s["risk"]
    if not (rst == 200 and isinstance(risk, dict)
            and all(risk.get(k) is None for k in ("rating", "capital", "pricing"))):
        out.append(f"risk read {rst}: " + str({k: (risk or {}).get(k) for k in ("rating", "capital", "pricing")}
                                             if isinstance(risk, dict) else risk))
    for k in ("exposure", "ecl"):
        if s[k][0] != 404:
            out.append(f"{k} read {s[k][0]}, not 404")
    if f.get("decisionRead") != 404:
        out.append(f"decision read {f.get('decisionRead')}, not 404")
    fst, facs = s["facilities"]
    if not (fst == 200 and isinstance(facs, list) and facs):
        out.append(f"facilities read {fst} with {len(facs) if isinstance(facs, list) else facs}")
    if f.get("applicationStatus") is None:
        out.append("the application read states no status")
    return out


# ====================================================================================== the suite

PROBE_RECORDS = []   # (type, key, jurisdiction) put in force by this run, retired in finally


def probe(type_, key, payload, jur=None):
    put(type_, key, payload, jur)
    PROBE_RECORDS.append((type_, key, jur))


def section_masters():
    print("== 1. Masters: the validator refuses, the seeds re-submit", flush=True)
    base = flat(1000)
    cases = [
        ({**base, "colour": "red"}, "not a charge schedule field", "an unknown key"),
        ({k: v for k, v in base.items() if k != "amount"}, "amount is required for basis FLAT",
         "a basis's own field missing"),
        ({**base, "rate": 0.01}, "belongs to basis PERCENT_OF_LIMIT", "another basis's field present"),
        ({k: v for k, v in base.items() if k != "currency"}, "currency is required", "money with no currency"),
        (pct(0.01, currency="INR", min=-1), "min must not be below 0", "a money value below 0"),
        ({**base, "amount": 0}, "amount must be above 0", "a FLAT amount of 0"),
        (pct(0.01, currency="INR", min=500, max=100), "is above max", "min above max"),
        (slab("WHOLE_AMOUNT", [{"upTo": 500, "rate": 0.01}, {"upTo": 100, "rate": 0.02}, {"upTo": None, "rate": 0}]),
         "strictly ascending", "slabs not ascending"),
        (slab("WHOLE_AMOUNT", [{"upTo": 500, "rate": 0.01}]), "last slab must be open", "slabs not ending open"),
        (slab("MARGINAL", [{"upTo": 500, "rate": 0.01}, {"upTo": None, "amount": 10}]),
         "not allowed in MARGINAL", "a MARGINAL slab with an amount"),
        (slab("WHOLE_AMOUNT", [{"upTo": None, "rate": 1.5}]), "between 0 and 1", "a slab rate above 1"),
        ({**base, "frequency": "MONTHLY"}, "only ONE_TIME is built", "a frequency other than ONE_TIME"),
        ({**base, "when": {"colour": "red"}}, "not a selector key", "a when failing closedProblems"),
        ({**base, "when": {"jurisdictions": ["IN-RBI"]}}, "segment and facility type only", "a when naming a jurisdiction"),
        ({**base, "when": {"sectors": ["STEEL"]}}, "segment and facility type only", "a when naming a sector"),
        ({**base, "when": {"schemes": ["X"]}}, "segment and facility type only", "a when naming a scheme"),
        ({**base, "when": {"minAmount": 10}}, "segment and facility type only", "a when naming an amount band"),
        (pct(0), "rate must be above 0", "a PERCENT rate of 0"),
        (pct(1.2), "rate must be above 0 and at most 1", "a PERCENT rate above 1"),
        ({k: v for k, v in base.items() if k != "taxCode"}, "taxCode is required", "a schedule with no taxCode"),
        ({**base, "taxCode": "exempt"}, "must be a TAX_RATE code", "a lower-case exempt (only the literal EXEMPT)"),
        ({**base, "amount": 1499.999}, "has more decimal places than INR allows", "a FLAT amount past INR's minor units"),
        (pct(0.0001, currency="INR", min=7500.001), "has more decimal places than INR allows",
         "a min past INR's minor units"),
        (slab("WHOLE_AMOUNT", [{"upTo": 500, "rate": 0.01}, {"upTo": None, "amount": 10.005}]),
         "has more decimal places than INR allows", "a slab amount past INR's minor units"),
        (flat(1000.5, ccy="JPY"), "has more decimal places than JPY allows",
         "a JPY amount with a minor unit (JPY has none)"),
        ({k: v for k, v in slab("WHOLE_AMOUNT", [{"upTo": None, "rate": 0.01}]).items() if k != "currency"},
         "currency is required", "a SLAB schedule with no currency (money-bearing whatever its slabs)"),
        (pct(0.001, min=100), "currency is required", "a percent schedule stating min with no currency"),
    ]
    for payload, needle, label in cases:
        submit_refused(SCHED, "ZZ_REFUSED", payload, needle, f"1: CHARGE_SCHEDULE refuses {label} (400)")
    submit_refused(SCHED, "zz_lower", flat(1000), "record key is the charge code", "1: a lower-case charge code (400)")
    submit_refused(TAX, "ZZ_TAX_BAD", {"label": "x", "rate": 1.0}, "below 1", "1: TAX_RATE refuses a rate of 1 (400)")
    submit_refused(TAX, "ZZ_TAX_BAD", {"label": "x", "rate": -0.01}, "at least 0", "1: TAX_RATE refuses a negative rate (400)")
    submit_refused(TAX, "ZZ_TAX_BAD", {"label": "x", "rate": 0.1, "note": "n"}, "not a tax rate field",
                   "1: TAX_RATE refuses an unknown key (400)")
    submit_refused(TAX, "ZZ_TAX_BAD", {"rate": 0.1}, "label is required", "1: TAX_RATE refuses a missing label (400)")
    submit_refused(TAX, "EXEMPT", {"label": "x", "rate": 0.1}, "reserved",
                   "1: TAX_RATE refuses the record key EXEMPT (reserved for a charge carrying no tax) (400)")

    gst = find(TAX, "GST", JUR)
    gp = (gst or {}).get("payload") or {}
    check("1: the seed TAX_RATE/GST is scoped to IN-RBI, rate 0.18, illustrative and active:false (inert)",
          gst is not None and D(gp.get("rate")) == D("0.18") and gp.get("illustrative") is True
          and gp.get("active") is False, gst)
    check("1: no CHARGE_SCHEDULE is seeded (only this suite's ZZ_ probes exist)",
          all(str(r.get("recordKey", "")).startswith("ZZ_") for r in active(SCHED)), [r.get("recordKey") for r in active(SCHED)])
    clause = find("DOC_CLAUSE_TEXT", "en:charges_schedule")
    check("1: the seed DOC_CLAUSE_TEXT en:charges_schedule is ACTIVE and illustrative",
          clause is not None and (clause.get("payload") or {}).get("illustrative") is True, clause)
    for type_, key, jur, rec in ((TAX, "GST", JUR, gst), ("DOC_CLAUSE_TEXT", "en:charges_schedule", None, clause)):
        if not rec:
            continue
        st, b = call("POST", f"/config/api/masters/{type_}", {"recordKey": key, "jurisdiction": jur,
                                                              "payload": rec["payload"]}, actor=MAKER)
        check(f"1: the seeded {type_}/{key} payload re-submitted through the API is accepted", st == 200, (st, msg(b)))
        if st == 200:
            st2, _ = call("POST", f"/config/api/masters/records/{b['id']}/reject", actor=CHECKER)
            check(f"1: ... and rejected, so nothing is left pending ({type_}/{key})", st2 == 200, st2)
    # The clause rules: the charges table and its variable are en:charges_schedule's alone.
    body = lambda b, req=None: {"language": "en", "clauseKey": "zz_probe_clause", "variants": [  # noqa: E731
        {"requires": req or [], "body": b}, {"requires": [], "body": "Fallback text."}] if req else
        [{"requires": [], "body": b}]}
    submit_refused("DOC_CLAUSE_TEXT", "en:zz_probe_clause", body("Charges: {{chargesTable}}"),
                   "only in the record en:charges_schedule", "1: {{chargesTable}} in another clause record is 400")
    submit_refused("DOC_CLAUSE_TEXT", "en:zz_probe_clause", body("Charges apply.", ["charges"]),
                   "only in the record en:charges_schedule", "1: requires [charges] in another clause record is 400")
    ar = {"language": "ar", "clauseKey": "charges_schedule", "title": "جدول الرسوم",
          "variants": [{"requires": ["charges"], "body": "الرسوم:{{chargesTable}}"},
                       {"requires": [], "body": "الرسوم كما في الجدول."}], "illustrative": True}
    submit_refused("DOC_CLAUSE_TEXT", "ar:charges_schedule", ar, "English only",
                   "1: an ar:charges_schedule record (with {{chargesTable}}) is 400")
    ar2 = dict(ar, variants=[{"requires": [], "body": "الرسوم كما في الجدول."}])
    submit_refused("DOC_CLAUSE_TEXT", "ar:charges_schedule", ar2, "English only",
                   "1: an ar:charges_schedule record with no placeholder at all is 400 too")


def section_confirm(deal_b, wc, wpath):
    """e-missed-1: the document confirm re-runs the charges guards (deal B, no waiver pending, ZZ_WAIVE2 undecided)."""
    print("== 6c. The document confirm re-runs the charges guards", flush=True)
    st, d_ok = generate_template(deal_b)
    must(st, d_ok, "generate the charges letter (unchanged case)")
    st, d_pend = generate_template(deal_b)
    must(st, d_pend, "generate the charges letter (waiver case)")
    check("6c: both documents store the same charges fingerprint (the charges did not move between them)",
          len(str(d_ok.get("chargesFingerprint") or "")) == 64
          and d_ok.get("chargesFingerprint") == d_pend.get("chargesFingerprint"),
          (d_ok.get("chargesFingerprint"), d_pend.get("chargesFingerprint")))
    st, b = confirm_doc(d_ok["id"])
    check("6c: the charges unchanged since generate -> confirm 200 CONFIRMED",
          st == 200 and (b or {}).get("status") == "CONFIRMED", (st, msg(b)))
    st, w5 = call("POST", wpath, {"facilityRef": wc, "chargeCode": "ZZ_WAIVE2", "amount": 750,
                                  "reason": "Proposed after the letter was generated"}, actor="rm.user")
    must(st, w5, "propose W5 on ZZ_WAIVE2 after generate")
    st, b = confirm_doc(d_pend["id"])
    check("6c: a waiver proposed after generate -> confirm 409 CHARGE_WAIVER_PENDING naming it",
          st == 409 and "CHARGE_WAIVER_PENDING" in msg(b) and str(w5["id"]) in msg(b), (st, msg(b)))
    check("6c: ... and the document is still DRAFT", doc_status(d_pend["id"]) == "DRAFT", doc_status(d_pend["id"]))
    must(*call("POST", f"/decision/api/charges/waivers/{w5['id']}/approve", {"reason": "Concession agreed"},
               actor="credit.officer"), "approve W5")
    st, b = confirm_doc(d_pend["id"])
    check("6c: the charges moved since generate (W5 now applies) -> confirm 409 CHARGES_MOVED, one sentence",
          st == 409 and msg(b).startswith("CHARGES_MOVED:") and "generate it again" in msg(b)
          and msg(b).count(". ") == 0, (st, msg(b)))
    check("6c: ... and the document is still DRAFT", doc_status(d_pend["id"]) == "DRAFT", doc_status(d_pend["id"]))
    st, d_new = generate_template(deal_b)
    must(st, d_new, "generate the charges letter again")
    check("6c: the regenerated document's fingerprint differs from the one before the waiver",
          d_new.get("chargesFingerprint") not in (None, d_pend.get("chargesFingerprint")), d_new.get("chargesFingerprint"))
    st, b = confirm_doc(d_new["id"])
    check("6c: ... and it confirms (200 CONFIRMED)", st == 200 and (b or {}).get("status") == "CONFIRMED",
          (st, msg(b)))
    # The rule for a document with no fingerprint: refused CHARGES_MOVED only when it names charges_schedule.
    st, plain = generate_template(deal_b, template="FACILITY_AGREEMENT")
    must(st, plain, "generate a FACILITY_AGREEMENT (no charges)")
    st, hand = generate_template(deal_b, template="FACILITY_AGREEMENT")
    must(st, hand, "generate a second FACILITY_AGREEMENT")
    check("6c: a document whose template names no charges_schedule stores no charges fingerprint",
          "chargesFingerprint" not in plain and "chargesFingerprint" not in hand, sorted(plain.keys()))
    must(*call("POST", f"/decision/api/docs/{hand['id']}/clauses",
               {"clauseRef": "charges_schedule", "customTitle": "Charges", "customText": "Charges as agreed."},
               actor="cad.officer"), "add a hand-written charges_schedule clause")
    st, b = confirm_doc(hand["id"])
    check("6c: a document naming charges_schedule with no fingerprint -> confirm 409 CHARGES_MOVED (no record of the "
          "charges it was generated on)", st == 409 and "CHARGES_MOVED" in msg(b) and "no record" in msg(b),
          (st, msg(b)))
    st, b = confirm_doc(plain["id"])
    check("6c: a document carrying no charges confirms exactly as before (200 CONFIRMED)",
          st == 200 and (b or {}).get("status") == "CONFIRMED", (st, msg(b)))


def section_waivers_on_decided(deal_s, fref):
    """e-testhonesty-1: waivers proposed, approved and rejected on the decided, booked deal before its snapshot."""
    probe(SCHED, "ZZ_WAIVE_S", flat(3000, waivable=True, label="Waivable fee (decided deal)", when=when("TERM_LOAN")))
    probe(SCHED, "ZZ_WAIVE_S2", flat(2000, waivable=True, label="Second waivable fee (decided deal)",
                                     when=when("TERM_LOAN")))
    _, app = call("GET", f"/origination/api/applications/{deal_s}", actor="rm.user")
    _, cp = call("GET", f"/counterparty/api/counterparties/by-reference/{(app or {}).get('counterpartyRef')}",
                 actor="rm.user")
    rm_id = (cp or {}).get("rmId") if isinstance(cp, dict) else None
    check("8: the decided deal's RM of record is read, and it is not the approving credit officer",
          rm_id is not None and str(rm_id).lower() != "credit.officer", rm_id)
    path = f"/decision/api/charges/{deal_s}/waivers"
    st, w = call("POST", path, {"facilityRef": fref, "chargeCode": "ZZ_WAIVE_S", "amount": 1000,
                                "reason": "Concession on the decided deal"}, actor="rm.user")
    check("8: an RM proposes a waiver on the decided, booked deal -> PROPOSED",
          st == 200 and (w or {}).get("status") == "PROPOSED", (st, msg(w)))
    if st == 200:
        st, b = call("POST", f"/decision/api/charges/waivers/{w['id']}/approve", {"reason": "Agreed"},
                     actor="credit.officer")
        check("8: a credit officer who is not its RM of record approves it -> APPROVED",
              st == 200 and (b or {}).get("status") == "APPROVED", (st, msg(b)))
    st, w2 = call("POST", path, {"facilityRef": fref, "chargeCode": "ZZ_WAIVE_S2", "amount": 500,
                                 "reason": "Second concession on the decided deal"}, actor="rm.user")
    check("8: a second waiver is proposed on it -> PROPOSED", st == 200 and (w2 or {}).get("status") == "PROPOSED",
          (st, msg(w2)))
    if st == 200:
        st, b = call("POST", f"/decision/api/charges/waivers/{w2['id']}/reject", {"reason": "Not justified"},
                     actor="credit.head")
        check("8: ... and another person rejects it -> REJECTED",
              st == 200 and (b or {}).get("status") == "REJECTED", (st, msg(b)))
    wl = lines_of(charges(deal_s)[1]).get((fref, "ZZ_WAIVE_S")) or {}
    check("8: the approved waiver applies on the decided deal's charges (net 2000.00)",
          (wl.get("waiver") or {}).get("state") == "APPLIED" and D(wl.get("net")) == D("2000"), wl)


def main():
    global_probes = []
    deal_s = cif_s = None
    try:
        print("== 0. Clean-up and the 'before' reads", flush=True)
        retire_all_probes()
        ensure_actor(RM_OFFICER, ["RM", "CREDIT_OFFICER"])
        ensure_actor(RM_TWO, ["RM"])
        ensure_actor(SERVICE_BOT, ["RM", "CREDIT_OFFICER"], kind="SERVICE")
        ensure_template(TEMPLATE, TEMPLATE_PAYLOAD)
        ensure_format()

        import _servicing_fixture as SF
        S = SF.build_deal(_Adapter, "CHG", release=False)
        deal_s, cif_s = S["ref"], S["cif"]
        must(*call("POST", f"/risk/api/risk/{deal_s}/rating/confirm", actor="credit.officer"), "confirm rating S")
        H.route_and_decide(deal_s, "APPROVE", "Probe decision for the charges suite.")
        fig_before = figures(deal_s, cif_s)
        st, fmts = call("GET", "/decision/api/decisions/proposal-formats", actor="rm.user")
        codes = sorted({f.get("code") for f in (fmts or []) if f.get("code") and f.get("code") != FORMAT})
        check("0: the shipped proposal formats are listed", st == 200 and "STANDARD" in codes, (st, codes))
        prev_before = previews(deal_s, codes)
        check("0: the no-format preview of a MID_CORPORATE deal resolves STANDARD",
              prev_before["<none>"][0] == 200 and prev_before["<none>"][1].get("format") == "STANDARD",
              prev_before["<none>"][0])

        if not CAPTURE:
            section_masters()

        # ---- the computation deal: four facilities (INR term loan / working capital, USD, a currency with no minor units)
        cp_b = H.make_cp("Charges Calc", RM_OFFICER)
        deal_b = H.make_deal(cp_b, amount=50_000_000, rated=False, rm="rm.user")
        facs = must(*call("GET", f"/origination/api/applications/{deal_b}/facilities"), "facilities of B")
        tl = facs[0]["reference"]
        added = {}
        for ftype, amount, ccy in (("WORKING_CAPITAL", 10_000_000, "INR"), ("CASH_CREDIT", 1_000_000, "USD"),
                                   ("OVERDRAFT", 1_000, "XXX")):
            st, f = call("POST", f"/origination/api/applications/{deal_b}/facilities",
                         {"facilityType": ftype, "amount": amount, "currency": ccy, "tenorMonths": 12,
                          "purpose": "probe"}, actor="rm.user")
            must(st, f, f"add {ftype} {ccy} to B")
            added[ftype] = f
        wc, usd, xxx = (added["WORKING_CAPITAL"]["reference"], added["CASH_CREDIT"]["reference"],
                        added["OVERDRAFT"]["reference"])

        # ---- the golden deal: its primary TERM_LOAN only
        cp_g = H.make_cp("Golden Charges", "rm.user")
        deal_g = H.make_deal(cp_g, amount=50_000_000, rated=False)
        facs_g = must(*call("GET", f"/origination/api/applications/{deal_g}/facilities"), "facilities of G")

        print("== 2. No schedule in force", flush=True)
        st, r = charges(deal_g)
        check("2: with no schedule in force the read lists no line and states no total",
              st == 200 and r["lines"] == [] and r["totals"] == [] and r["total"]["amount"] is None
              and r["total"]["basis"] == "NO_CHARGES", (st, r))
        n0 = docs_of(deal_g)
        st, b = generate_template(deal_g)
        check("2: the charges template with no line -> 409 CHARGES_NOT_STATED", st == 409
              and "CHARGES_NOT_STATED" in msg(b), (st, msg(b)))
        check("2: ... and no document is written", docs_of(deal_g) == n0, (n0, docs_of(deal_g)))
        st, r = charges("NO-SUCH-REF-ZZ")
        check("2: an unknown deal is 404", st == 404, st)

        print("== 3. Hand-computed lines", flush=True)
        probe(TAX, "ZZ_TAX_G", {"label": "Probe tax", "rate": 0.18, "illustrative": True})
        probe(TAX, "ZZ_TAX_J", {"label": "Probe tax (global)", "rate": 0.10, "illustrative": True})
        probe(TAX, "ZZ_TAX_J", {"label": "Probe tax (IN-RBI)", "rate": 0.05, "illustrative": True}, JUR)
        probe(SCHED, "ZZ_FLAT", flat(25000, taxCode="ZZ_TAX_G", when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_TIE", pct(0.0000020001, when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_MIN", pct(0.0001, currency="INR", min=7500, when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_MAX", pct(0.01, currency="INR", max=300000, when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_SLAB_W", slab("WHOLE_AMOUNT", [{"upTo": 10_000_000, "rate": 0.01},
                                                        {"upTo": 50_000_000, "rate": 0.002},
                                                        {"upTo": None, "amount": 1}],
                                       when=when("TERM_LOAN", "WORKING_CAPITAL")))
        probe(SCHED, "ZZ_SLAB_M", slab("MARGINAL", [{"upTo": 10_000_000, "rate": 0.01},
                                                    {"upTo": 30_000_000, "rate": 0.005},
                                                    {"upTo": None, "rate": 0.001}], when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_JUR", flat(1000, label="Global record", when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_JUR", flat(2000, label="IN-RBI record", taxCode="ZZ_TAX_J", when=when("TERM_LOAN")), JUR)
        probe(SCHED, "ZZ_RET", flat(1000, when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_RET", flat(1000, active=False, when=when("TERM_LOAN")), JUR)
        probe(SCHED, "ZZ_OTHER", flat(1000), "BH-CBB")
        probe(SCHED, "ZZ_SEG", flat(1, when=when(segments=["PROJECT_FINANCE"])))
        probe(SCHED, "ZZ_WAIVE", flat(10000, waivable=True, label="Waivable fee", when=when("WORKING_CAPITAL")))
        probe(SCHED, "ZZ_WAIVE2", flat(5000, waivable=True, label="Second waivable fee", when=when("WORKING_CAPITAL")))

        st, r = charges(deal_b)
        must(st, r, "charges of B")
        L = lines_of(r)
        expect = {  # (facility, code) -> (gross, tax, total)
            (tl, "ZZ_FLAT"): ("25000.00", "4500.00", "29500.00"),
            (tl, "ZZ_TIE"): ("100.01", "0.00", "100.01"),
            (tl, "ZZ_MIN"): ("7500.00", "0.00", "7500.00"),
            (tl, "ZZ_MAX"): ("300000.00", "0.00", "300000.00"),
            (tl, "ZZ_SLAB_W"): ("100000.00", "0.00", "100000.00"),
            (wc, "ZZ_SLAB_W"): ("100000.00", "0.00", "100000.00"),
            (tl, "ZZ_SLAB_M"): ("220000.00", "0.00", "220000.00"),
            (tl, "ZZ_JUR"): ("2000.00", "100.00", "2100.00"),
            (wc, "ZZ_WAIVE"): ("10000.00", "0.00", "10000.00"),
            (wc, "ZZ_WAIVE2"): ("5000.00", "0.00", "5000.00"),
        }
        names = {"ZZ_FLAT": "flat 25000 with an 18% tax", "ZZ_TIE": "50,000,000 x 0.0000020001 = 100.005 -> 100.01 "
                 "(HALF_UP after an EVEN digit; HALF_EVEN would give 100.00)", "ZZ_MIN": "0.01% = 5000 clamped up to "
                 "min 7500", "ZZ_MAX": "1% = 500000 clamped down to max 300000", "ZZ_SLAB_M": "MARGINAL: 100000 + "
                 "100000 + 20000", "ZZ_JUR": "the IN-RBI record (2000, tax 5%) beats the global one (1000, 10%)",
                 "ZZ_WAIVE": "flat 10000", "ZZ_WAIVE2": "flat 5000"}
        for (fac, code), (g, t, tot) in expect.items():
            l = L.get((fac, code))
            label = names.get(code) or ("WHOLE_AMOUNT: an amount exactly on upTo falls in that slab"
                                        + (" (50,000,000 -> 0.2%)" if fac == tl else " (10,000,000 -> 1%)"))
            check(f"3: {code} on {'TL' if fac == tl else 'WC'}: {label}",
                  l is not None and l["status"] == "STATED" and D(l["gross"]) == D(g) and D(l["tax"]) == D(t)
                  and D(l["total"]) == D(tot) and q2(l["gross"]) == D(g), l)
        taxed = {"ZZ_FLAT", "ZZ_JUR"}
        check("3: every line states its taxBasis: TAX_RATE for a TAX_RATE code in force, EXEMPT (tax 0.00) for EXEMPT",
              all(l.get("taxBasis") == ("TAX_RATE" if c in taxed else "EXEMPT") for (_, c), l in L.items())
              and all(D(l.get("tax")) == 0 for (_, c), l in L.items() if c not in taxed),
              {c: (l.get("taxBasis"), l.get("tax")) for (_, c), l in L.items()})
        check("3: an EXEMPT line pins no TAX_RATE record (taxRate null, taxCode EXEMPT)",
              all(l.get("taxRate") is None and l.get("taxCode") == "EXEMPT" for (_, c), l in L.items()
                  if c not in taxed), {c: (l.get("taxCode"), l.get("taxRate")) for (_, c), l in L.items()})
        check("3: a percent / slab line states amountBasis FACILITY_DEAL_AMOUNT (the facility's current deal amount, "
              "not the limit tree); a flat line states none",
              all(l.get("amountBasis") == (None if l.get("basis") == "FLAT" else "FACILITY_DEAL_AMOUNT")
                  for l in L.values()) and "not the limit tree" in str(r.get("note")),
              {c: (l.get("basis"), l.get("amountBasis")) for (_, c), l in L.items()})
        tie = L.get((tl, "ZZ_TIE")) or {}
        check("3: the tie rounds HALF_UP to 100.01 (HALF_EVEN would give 100.00)", str(tie.get("gross")) == "100.01",
              tie.get("gross"))
        jur_line = L.get((tl, "ZZ_JUR")) or {}
        check("3: the ZZ_JUR line pins the IN-RBI schedule record and the IN-RBI tax record (code + version + "
              "jurisdiction)", jur_line.get("schedule", {}).get("jurisdiction") == JUR
              and isinstance(jur_line.get("schedule", {}).get("version"), int)
              and (jur_line.get("taxRate") or {}).get("jurisdiction") == JUR
              and D((jur_line.get("taxRate") or {}).get("rate")) == D("0.05"), jur_line)
        check("3: a retired (active:false) IN-RBI record over an in-force global one: no ZZ_RET line (no fall-back)",
              not any(c == "ZZ_RET" for (_, c) in L), sorted(L))
        check("3: another jurisdiction's record (BH-CBB) is never read: no ZZ_OTHER line",
              not any(c == "ZZ_OTHER" for (_, c) in L), sorted(L))
        check("3: a `when` naming another segment applies to no facility: no ZZ_SEG line",
              not any(c == "ZZ_SEG" for (_, c) in L), sorted(L))
        check("3: the USD and the XXX facilities carry no line (no schedule names their types)",
              not any(f in (usd, xxx) for (f, _) in L), sorted(L))
        check("3: one line per (facility, applying code), and exactly the expected set", set(L) == set(expect),
              sorted(set(L) ^ set(expect)))
        inr_total = sum((D(v[2]) for v in expect.values()), Decimal(0))
        tot = {t["currency"]: t for t in r["totals"]}
        check(f"3: the INR total is the sum of the stated line totals ({inr_total})",
              "INR" in tot and D(tot["INR"]["total"]) == inr_total and tot["INR"]["basis"] == "STATED", tot)
        check("3: the deal total is SINGLE_CURRENCY INR, every line stated",
              r["total"]["basis"] == "SINGLE_CURRENCY" and r["total"]["currency"] == "INR"
              and D(r["total"]["amount"]) == inr_total, r["total"])
        check("3: every line carries a sha256 fingerprint and the read says it is deterministic",
              all(len(l.get("fingerprint") or "") == 64 for l in r["lines"]) and r.get("deterministic") is True)
        st2, r2 = charges(deal_b)
        check("3: the read is repeatable (byte-identical twice)", st2 == 200 and json.dumps(r2, sort_keys=True)
              == json.dumps(r, sort_keys=True))

        print("== 4. Documents", flush=True)
        st, gr = charges(deal_g)
        gl = lines_of(gr)
        check("4: the golden deal's TERM_LOAN lines are stated (7 codes)",
              st == 200 and len(gl) == 7 and all(l["status"] == "STATED" for l in gl.values()), sorted(gl))
        n0 = docs_of(deal_g)
        st, doc = generate_template(deal_g)
        must(st, doc, "generate ZZ_GOLDEN_CHARGES")
        refs = [deal_g, cp_g.get("reference")] + [f.get("reference") for f in facs_g]
        shape = normalise(doc_shape(doc), [cp_g["legalName"]], refs)
        if CAPTURE:
            with open(GOLDEN, "w", encoding="utf-8") as fh:
                json.dump({"_about": "U2 lane e: the probe template ZZ_GOLDEN_CHARGES (sanction_summary, "
                                     "charges_schedule, acceptance) on an unrated deal with one TERM_LOAN of INR "
                                     "50,000,000 under the suite's section-3 probe schedules; captured by "
                                     "e2e_charges_schedule.py --capture-golden; names and references normalised.",
                           "document": shape}, fh, ensure_ascii=False, indent=1, sort_keys=True)
                fh.write("\n")
            print(f"wrote {GOLDEN}")
            return 0
        golden = json.load(open(GOLDEN, encoding="utf-8"))["document"]
        check("4: ZZ_GOLDEN_CHARGES equals docgen_golden_charges_en.json (html, clauses, order, title)",
              shape == golden, json.dumps(shape)[:400])
        html = doc.get("html") or ""
        check("4: the document stores the fingerprint of the charges it was generated on (64 hex characters)",
              len(str(doc.get("chargesFingerprint") or "")) == 64
              and all(c in "0123456789abcdef" for c in str(doc.get("chargesFingerprint"))), doc.get("chargesFingerprint"))
        check("4: an EXEMPT line's tax cell reads 'INR 0.00 (exempt)'; a taxed line's carries no '(exempt)'",
              html.count("INR 0.00 (exempt)") == 5 and "INR 4500.00 (exempt)" not in html, html.count("(exempt)"))
        g_total = sum((D(l["total"]) for l in gr["lines"]), Decimal(0))
        check("4: the charges table quotes each line's own amounts beside its currency, and the INR total as read",
              "INR 25000.00" in html and "INR 100.01" in html and f"Total in INR</th><td>INR {g_total}" in html,
              (g_total, html[-300:]))
        stored = (doc.get("variables") or {}).get("charges")
        check("4: the stored variables carry the read's line list as `charges`",
              isinstance(stored, list) and [l["fingerprint"] for l in stored] == [l["fingerprint"] for l in gr["lines"]])
        injected = [{"facilityRef": "INJECTED-ZZ-FAC", "label": "Injected", "currency": "INR", "gross": 1,
                     "net": 1, "tax": 0, "total": 1, "status": "STATED"}]
        st, doc2 = generate_template(deal_g, {"charges": injected, "chargesTotals": [{"currency": "INR", "total": 1}]})
        must(st, doc2, "generate ZZ_GOLDEN_CHARGES with an injected variable")
        check("4: a caller's variables.charges does not reach the document (the read overwrites it)",
              "INJECTED-ZZ-FAC" not in (doc2.get("html") or "")
              and normalise(doc_shape(doc2), [cp_g["legalName"]], refs) == golden
              and doc2.get("chargesFingerprint") == doc.get("chargesFingerprint")
              and [l.get("fingerprint") for l in (doc2.get("variables") or {}).get("charges") or []]
              == [l["fingerprint"] for l in gr["lines"]], (doc2.get("variables") or {}).get("charges"))
        check("4: two documents were written for the golden deal (no refusal wrote one before)", docs_of(deal_g) == n0 + 2)

        # Every shipped English document, with probe schedules in force: unchanged, and no letter carries `charges`.
        import e2e_bilingual_documents as BD
        cp_dec, ref_dec = BD.decided_deal("Golden Letter")
        cp_probe = H.make_cp("Golden Probe", "rm.user")
        ref_probe = H.make_deal(cp_probe, rated=False)
        docs, letter, fa = BD.english_documents(cp_dec, ref_dec, cp_probe, ref_probe)
        gold_en = json.load(open(GOLDEN_EN, encoding="utf-8"))["documents"]
        for k in sorted(gold_en):
            check(f"4: {k} equals docgen_golden_en.json with probe schedules in force", docs.get(k) == gold_en[k],
                  json.dumps(docs.get(k))[:300])
        st, rl = charges(ref_dec)
        check("4: ... while the charges read of that deal lists lines (the probes do apply to it)",
              st == 200 and len(rl["lines"]) > 0, (st, len((rl or {}).get("lines") or [])))
        for name, d in (("SANCTION_LETTER", letter), ("FACILITY_AGREEMENT", fa)):
            check(f"4: the shipped {name}'s stored variables carry no `charges`",
                  "charges" not in (d.get("variables") or {}) and "chargesTotals" not in (d.get("variables") or {}),
                  sorted((d.get("variables") or {}).keys()))
            check(f"4: ... and the shipped {name} carries no charges fingerprint (the key is absent)",
                  "chargesFingerprint" not in d, sorted(d.keys()))

        print("== 5. Proposals", flush=True)
        prev_after = previews(deal_s, codes)
        check("5: every shipped format's preview (and the no-format one) reads 200, so the comparison compares documents",
              all(v[0] == 200 for v in list(prev_before.values()) + list(prev_after.values())),
              {k: v[0] for k, v in prev_after.items()})
        for c in ["<none>"] + codes:
            check(f"5: the {c} proposal preview is byte-identical with probe schedules in force",
                  prev_after[c] == prev_before[c], c)
        st, pv = call("GET", f"/decision/api/decisions/{deal_s}/credit-proposal/preview?format={FORMAT}",
                      actor="credit.officer")
        md = (pv or {}).get("markdown") or ""
        sl = lines_of(charges(deal_s)[1])
        check("5: the probe format (no segment), requested by name, renders the Charges schedule section",
              st == 200 and "## Charges schedule" in md and "ZZ_FLAT" in md and "INR 25000.00" in md
              and "Read from GET /decision/api/charges/" in md, (st, md[-900:]))
        check("5: ... one table row per charge line of the deal", md.count("(ZZ_") == len(sl), (md.count("(ZZ_"), len(sl)))
        st, gen = call("POST", f"/decision/api/decisions/{deal_s}/credit-proposal/generate", {"format": FORMAT},
                       actor="analyst.user")
        check("5: a generated proposal in the probe format carries the section (and is not refused)",
              st == 200 and "## Charges schedule" in (gen or {}).get("markdown", ""), st)
        check("5: ... and its citations are the standard six (no charges citation is added)",
              st == 200 and sorted((gen or {}).get("citations", {}).keys()) == sorted(
                  ["envelope", "rating", "capital", "pricing", "covenants", "decision"]), (gen or {}).get("citations"))

        print("== 6. Waivers", flush=True)
        wpath = f"/decision/api/charges/{deal_b}/waivers"
        # e-testhonesty-1: deal_b's figures of record across every waiver act, in windows split at the two
        # facility-amount PATCHes below (which move the facilities by design; nothing else may move).
        fb_0 = figures(deal_b, None, booked=False)
        b_gaps = b_absent(fb_0)
        check("6: deal B's snapshot before any waiver: the risk read states no rating, capital or pricing, the exposure, "
              "ECL and decision reads are 404, and its facilities and application status are read", not b_gaps, b_gaps)
        good = {"facilityRef": wc, "chargeCode": "ZZ_WAIVE", "amount": 2500, "reason": "Relationship concession"}
        st, b = call("POST", wpath, good, actor=None)
        check("6: propose with no X-Actor -> 400", st == 400, (st, msg(b)))
        st, b = call("POST", wpath, dict(good, reason="  "))
        check("6: propose with a blank reason -> 400", st == 400 and "reason" in msg(b).lower(), (st, msg(b)))
        for amt, why in ((0, "0"), (-5, "negative"), (10000.01, "above the gross"), (1.234, "past INR's minor units")):
            st, b = call("POST", wpath, dict(good, amount=amt))
            check(f"6: propose an amount {why} -> 400", st == 400, (st, msg(b)))
        st, b = call("POST", wpath, good, actor=SERVICE_BOT)
        check("6: propose by a principal DECLARED SERVICE that holds the role -> 403 (a person's act)",
              st == 403 and "named person's act" in msg(b), (st, msg(b)))
        st, b = call("POST", wpath, good, actor="analyst.user")
        check("6: propose without charge-waiver-propose (an analyst) -> 403 naming the action",
              st == 403 and "charge-waiver-propose" in msg(b), (st, msg(b)))
        st, b = call("POST", wpath, dict(good, facilityRef="NO-SUCH-FAC"))
        check("6: propose on a facility / code the read has no line for -> 404 naming them",
              st == 404 and "NO-SUCH-FAC" in msg(b) and "ZZ_WAIVE" in msg(b), (st, msg(b)))
        st, b = call("POST", wpath, dict(good, facilityRef=tl, chargeCode="ZZ_FLAT", amount=10))
        check("6: propose on a schedule that is not waivable -> 409 CHARGE_NOT_WAIVABLE",
              st == 409 and "CHARGE_NOT_WAIVABLE" in msg(b), (st, msg(b)))
        st, w1 = call("POST", wpath, good, actor="rm.user")
        check("6: the RM proposes a waiver of 2500 -> PROPOSED", st == 200 and w1.get("status") == "PROPOSED", (st, w1))
        w1 = w1 if st == 200 else {"id": -1}
        st, b = call("POST", wpath, dict(good, amount=100))
        check("6: a second proposal on the same line -> 409 CHARGE_WAIVER_PENDING",
              st == 409 and "CHARGE_WAIVER_PENDING" in msg(b), (st, msg(b)))
        n0 = docs_of(deal_b)
        st, b = generate_template(deal_b)
        check("6: the charges template while a waiver is pending -> 409 CHARGE_WAIVER_PENDING, no document",
              st == 409 and "CHARGE_WAIVER_PENDING" in msg(b) and docs_of(deal_b) == n0, (st, msg(b)))
        ap = f"/decision/api/charges/waivers/{w1['id']}/approve"
        rj = f"/decision/api/charges/waivers/{w1['id']}/reject"
        for path, word in ((ap, "approve"), (rj, "reject")):
            st, b = call("POST", path, {"reason": "ok"}, actor=None)
            check(f"6: {word} with no X-Actor -> 400", st == 400, (st, msg(b)))
            st, b = call("POST", path, {"reason": " "}, actor="credit.officer")
            check(f"6: {word} with a blank reason -> 400", st == 400 and "reason" in msg(b).lower(), (st, msg(b)))
        st, b = call("POST", ap, {"reason": "ok"}, actor=SERVICE_BOT)
        check("6: approve by a principal DECLARED SERVICE that holds the role -> 403 (a person's act)",
              st == 403 and "named person's act" in msg(b), (st, msg(b)))
        st, b = call("POST", ap, {"reason": "ok"}, actor=RM_TWO)
        check("6: approve without charge-waiver-approve (an RM who neither proposed it nor is the RM of record) -> "
              "403 naming the action", st == 403 and "charge-waiver-approve" in msg(b), (st, msg(b)))
        st, b = call("POST", ap, {"reason": "ok"}, actor=RM_OFFICER)
        check("6: approve by the deal's RM of record (who holds CREDIT_OFFICER) -> 403 naming the RM of record",
              st == 403 and "RM of record" in msg(b), (st, msg(b)))
        # SoD: a credit officer proposes and then tries to decide their own waiver
        st, w2 = call("POST", wpath, dict(good, chargeCode="ZZ_WAIVE2", amount=1000), actor="credit.officer")
        must(st, w2, "credit officer proposes on ZZ_WAIVE2")
        for word in ("approve", "reject"):
            st, b = call("POST", f"/decision/api/charges/waivers/{w2['id']}/{word}", {"reason": "mine"},
                         actor="credit.officer")
            check(f"6: the proposer may not {word} their own waiver -> 403 (segregation of duties)",
                  st == 403 and "segregation" in msg(b).lower(), (st, msg(b)))
        st, b = call("POST", ap, {"reason": "Concession agreed by credit"}, actor="credit.officer")
        check("6: a different credit officer approves -> APPROVED", st == 200 and b.get("status") == "APPROVED", (st, b))
        r = charges(deal_b)[1]
        wl = lines_of(r).get((wc, "ZZ_WAIVE")) or {}
        check("6: the approved waiver applies: gross 10000.00, net 7500.00, total 7500.00, waiver APPLIED",
              D(wl.get("gross")) == D("10000") and D(wl.get("net")) == D("7500") and D(wl.get("total")) == D("7500")
              and (wl.get("waiver") or {}).get("state") == "APPLIED", wl)
        check("6: the applied waiver amount reads at INR's scale ('2500.00', as every other amount on the line)",
              (wl.get("waiver") or {}).get("amount") == "2500.00", wl.get("waiver"))
        st, ws = call("GET", wpath)
        check("6: ... and so does the waiver list ('2500.00')",
              next((w.get("amount") for w in ws or [] if w.get("id") == w1["id"]), None) == "2500.00", ws)
        check("6: ... and the INR total falls by exactly 2500",
              D({t["currency"]: t for t in r["totals"]}["INR"]["total"]) == inr_total - 2500, r["totals"])
        for path, word in ((ap, "approve"), (rj, "reject")):
            st, b = call("POST", path, {"reason": "again"}, actor="credit.head")
            check(f"6: {word} a decided waiver -> 409 CHARGE_WAIVER_DECIDED",
                  st == 409 and "CHARGE_WAIVER_DECIDED" in msg(b), (st, msg(b)))
        st, b = call("POST", wpath, dict(good, amount=100))
        check("6: a new proposal while an approved waiver applies -> 409 CHARGE_WAIVER_EXISTS",
              st == 409 and "CHARGE_WAIVER_EXISTS" in msg(b), (st, msg(b)))
        st, b = call("POST", f"/decision/api/charges/waivers/{w2['id']}/reject", {"reason": "Not justified"},
                     actor="credit.head")
        check("6: another person rejects the second waiver -> REJECTED", st == 200 and b.get("status") == "REJECTED",
              (st, b))
        st, w3 = call("POST", wpath, dict(good, chargeCode="ZZ_WAIVE2", amount=500), actor="rm.user")
        must(st, w3, "propose W3 on ZZ_WAIVE2")
        check(f"6: {B_FIGURES} are byte-identical across the waiver proposals, approvals and rejections so far",
              figures(deal_b, None, booked=False) == fb_0)
        # MOVED / STALE: the NON-primary facility's amount changes (the deal is not past PRICING)
        st, b = call("PATCH", f"/origination/api/applications/facilities/{added['WORKING_CAPITAL']['id']}",
                     {"amount": 12_000_000}, actor="rm.user")
        must(st, b, "PATCH the working-capital facility's amount")
        fb_1 = figures(deal_b, None, booked=False)
        b_gaps = b_absent(fb_1)
        check("6: deal B's absent reads are still absent after the working-capital amount moved (no rating, capital or pricing; exposure, ECL "
              "and decision 404)", not b_gaps, b_gaps)
        st, b = call("POST", f"/decision/api/charges/waivers/{w3['id']}/approve", {"reason": "ok"},
                     actor="credit.officer")
        check("6: approve after the line moved -> 409 CHARGE_LINE_MOVED", st == 409 and "CHARGE_LINE_MOVED" in msg(b),
              (st, msg(b)))
        st, ws = call("GET", wpath)
        w3now = next((w for w in ws or [] if w["id"] == w3["id"]), {})
        check("6: ... and the waiver refused MOVED is still PROPOSED", w3now.get("status") == "PROPOSED", w3now)
        r = charges(deal_b)[1]
        wl = lines_of(r).get((wc, "ZZ_WAIVE")) or {}
        check("6: the approved waiver now reads STALE and is not applied (net = gross)",
              (wl.get("waiver") or {}).get("state") == "STALE" and D(wl.get("net")) == D(wl.get("gross")), wl)
        sw = lines_of(r).get((wc, "ZZ_SLAB_W")) or {}
        check("6: the slab line follows the moved amount (12,000,000 -> 0.2% = 24000.00)",
              D(sw.get("gross")) == D("24000.00"), sw)
        st, b = call("POST", f"/decision/api/charges/waivers/{w3['id']}/reject", {"reason": "Line moved"},
                     actor="credit.officer")
        check("6: a waiver refused MOVED can still be rejected", st == 200 and b.get("status") == "REJECTED", (st, b))
        # A second waiver approved on the moved line, then the line moved BACK: the earlier waiver matches again and
        # applies (the read and propose's CHARGE_WAIVER_EXISTS choose the same waiver; the line is never stuck).
        st, w4 = call("POST", wpath, dict(good, amount=4000), actor="rm.user")
        must(st, w4, "propose W4 on the moved line")
        must(*call("POST", f"/decision/api/charges/waivers/{w4['id']}/approve", {"reason": "Moved-line concession"},
                   actor="credit.officer"), "approve W4")
        wl = lines_of(charges(deal_b)[1]).get((wc, "ZZ_WAIVE")) or {}
        check("6: the waiver approved on the moved line applies (net 6000.00)",
              (wl.get("waiver") or {}).get("id") == w4["id"] and D(wl.get("net")) == D("6000"), wl)
        check(f"6: {B_FIGURES} are byte-identical across the refused approval, the rejection and the approval on "
              "the moved line", figures(deal_b, None, booked=False) == fb_1)
        must(*call("PATCH", f"/origination/api/applications/facilities/{added['WORKING_CAPITAL']['id']}",
                   {"amount": 10_000_000}, actor="rm.user"), "PATCH the working-capital facility back")
        fb_2 = figures(deal_b, None, booked=False)
        b_gaps = b_absent(fb_2)
        check("6: deal B's absent reads are still absent after the amount moved back (no rating, capital or pricing; exposure, ECL "
              "and decision 404)", not b_gaps, b_gaps)
        wl = lines_of(charges(deal_b)[1]).get((wc, "ZZ_WAIVE")) or {}
        check("6: the line moved back: the earlier approved waiver matches again and applies (net 7500.00), not the "
              "later stale one", (wl.get("waiver") or {}).get("id") == w1["id"]
              and (wl.get("waiver") or {}).get("state") == "APPLIED" and D(wl.get("net")) == D("7500"), wl)
        st, b = call("POST", wpath, dict(good, amount=100))
        check("6: ... and a new proposal names that applying waiver (409 CHARGE_WAIVER_EXISTS)",
              st == 409 and "CHARGE_WAIVER_EXISTS" in msg(b) and str(w1["id"]) in msg(b), (st, msg(b)))
        events = H.audit("decision", "ChargeWaiver", str(w1["id"]))
        types = sorted(e.get("eventType") for e in events)
        check("6: the trail holds CHARGE_WAIVER_PROPOSED and CHARGE_WAIVER_APPROVED as HUMAN acts",
              types == ["CHARGE_WAIVER_APPROVED", "CHARGE_WAIVER_PROPOSED"]
              and all(e.get("actorType") == "HUMAN" for e in events), events)
        section_confirm(deal_b, wc, wpath)
        check(f"6: {B_FIGURES} are byte-identical across everything since the facility moved back (the refused "
              "proposal, the documents, their confirms and the waiver acts of the confirm cases)",
              figures(deal_b, None, booked=False) == fb_2)

        print("== 7. NOT_STATED and MIXED_CURRENCY", flush=True)
        probe(TAX, "ZZ_TAX_R", {"label": "Probe tax (global)", "rate": 0.10, "illustrative": True})
        probe(TAX, "ZZ_TAX_R", {"label": "Probe tax (IN-RBI, retired)", "rate": 0.10, "active": False,
                                "illustrative": True}, JUR)
        probe(SCHED, "ZZ_MISMATCH", flat(100, when=when("CASH_CREDIT")))
        probe(SCHED, "ZZ_PCT_USD", pct(0.001, when=when("CASH_CREDIT")))
        probe(SCHED, "ZZ_MINOR", pct(0.001, when=when("OVERDRAFT")))
        probe(SCHED, "ZZ_TAXR", flat(100, taxCode="ZZ_TAX_R", when=when("TERM_LOAN")))
        probe(SCHED, "ZZ_GSTUSE", flat(100, taxCode="GST", when=when("TERM_LOAN")))
        st, r = charges(deal_b)
        L = lines_of(r)
        tot = {t["currency"]: t for t in r["totals"]}

        def ns(key, needle, label):
            l = L.get(key) or {}
            return check(label, l.get("status") == "NOT_STATED" and needle in str(l.get("reason")), l)
        ns((usd, "ZZ_MISMATCH"), "CHARGE_CURRENCY_MISMATCH: schedule in INR, facility in USD; nothing is converted",
           "7: an INR flat schedule on a USD facility -> NOT_STATED 'schedule in INR, facility in USD; nothing is "
           "converted'")
        check("7: ... its gross / net / tax / total are null, never 0",
              all((L.get((usd, "ZZ_MISMATCH")) or {}).get(k, 0) is None for k in ("gross", "net", "tax", "total")))
        pl = L.get((usd, "ZZ_PCT_USD")) or {}
        check("7: a pure % with no min / max is computed in the facility's own currency (USD 1000.00)",
              pl.get("status") == "STATED" and pl.get("currency") == "USD" and D(pl.get("gross")) == D("1000"), pl)
        ns((xxx, "ZZ_MINOR"), "CURRENCY_MINOR_UNITS_NOT_STATED",
           "7: a facility in a currency with no minor units -> NOT_STATED CURRENCY_MINOR_UNITS_NOT_STATED")
        ns((tl, "ZZ_TAXR"), "TAX_RATE_NOT_STATED",
           "7: a retired IN-RBI TAX_RATE over an in-force global one -> TAX_RATE_NOT_STATED (no fall-back)")
        ns((tl, "ZZ_GSTUSE"), "TAX_RATE_NOT_STATED", "7: the inert seed TAX_RATE/GST -> TAX_RATE_NOT_STATED")
        tr = L.get((tl, "ZZ_TAXR")) or {}
        check("7: ... the tax and total of a TAX_RATE_NOT_STATED line are null", tr.get("tax") is None
              and tr.get("total") is None, tr)
        check("7: the INR and USD totals are null (a NOT_STATED line, never a partial sum)",
              all(tot.get(c, {}).get("total") is None and tot.get(c, {}).get("basis") == "NOT_STATED"
                  for c in ("INR", "USD")), tot)
        check("7: the deal total is NOT_STATED with a warning", r["total"]["amount"] is None
              and r["total"]["basis"] == "NOT_STATED" and r["warnings"], (r["total"], r["warnings"]))
        n0 = docs_of(deal_b)
        st, b = generate_template(deal_b)
        check("7: the charges template with a NOT_STATED line -> 409 CHARGES_NOT_STATED naming it, no document",
              st == 409 and "CHARGES_NOT_STATED" in msg(b) and "ZZ_MISMATCH" in msg(b) and docs_of(deal_b) == n0,
              (st, msg(b)))
        st, b = call("POST", wpath, {"facilityRef": usd, "chargeCode": "ZZ_MISMATCH", "amount": 1, "reason": "x"})
        check("7: a waiver of a NOT_STATED line -> 409 CHARGE_LINE_NOT_STATED",
              st == 409 and "CHARGE_LINE_NOT_STATED" in msg(b), (st, msg(b)))
        check(f"7: {B_FIGURES} are still byte-identical after the refused waiver of a NOT_STATED line",
              figures(deal_b, None, booked=False) == fb_2)
        for code in ("ZZ_MISMATCH", "ZZ_MINOR", "ZZ_TAXR", "ZZ_GSTUSE"):
            retire(SCHED, code)
        st, r = charges(deal_b)
        tot = {t["currency"]: t for t in r["totals"]}
        stated_inr = sum((D(l["total"]) for l in r["lines"] if l["currency"] == "INR"), Decimal(0))
        check("7: every line stated in two currencies -> the deal total is null, MIXED_CURRENCY, with a warning",
              all(l["status"] == "STATED" for l in r["lines"]) and r["total"]["amount"] is None
              and r["total"]["basis"] == "MIXED_CURRENCY" and r["warnings"], (r["total"], r["warnings"]))
        check("7: ... each currency's own total is stated (INR = the sum of its lines, USD 1000.00)",
              D(tot["INR"]["total"]) == stated_inr and D(tot["USD"]["total"]) == D("1000.00"), tot)

        print("== 8. The figures of record are byte-identical", flush=True)
        section_waivers_on_decided(deal_s, S["fref"])
        check("8: rating, pricing, capital, routing basis, decision and application status, exposure and ECL of the "
              "decided deal are byte-identical (after waivers proposed, approved and rejected on it)",
              figures(deal_s, cif_s) == fig_before)

        if not SKIP_PRIVATE:
            private_section(deal_b, wc, deal_s)
    except H.Abort as e:
        check(f"no setup step aborted ({e})", False)
    finally:
        print("== finally: retire every probe schedule and tax rate this run put in force", flush=True)
        try:
            retire_all_probes()
            check("finally: no ZZ_ CHARGE_SCHEDULE / TAX_RATE probe is left in force",
                  not any(str(r.get("recordKey", "")).startswith("ZZ_") and (r.get("payload") or {}).get("active")
                          is not False for t in (SCHED, TAX) for r in active(t)))
        except H.Abort:
            check("finally: the probes could be retired", False)
    return H.summary("e2e_charges_schedule")


# ====================================================================================== 9. private boots

_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pcall(base, method, path, body=None, actor="credit.officer"):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json",
                                                         **({"X-Actor": actor} if actor else {})})
    try:
        with _DIRECT.open(req, timeout=120) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt else None)
    except urllib.error.HTTPError as e:
        txt = e.read().decode()
        try:
            return e.code, (json.loads(txt) if txt else None)
        except ValueError:
            return e.code, txt
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def boot_private(label, overrides, args):
    jar = os.path.join(ROOT, "decision-service", "target", "decision-service.jar")
    if not check(f"9{label}: the decision-service jar is built", os.path.exists(jar)):
        return None, None, None
    port, dead = _free_port(), _free_port()
    data = tempfile.mkdtemp(prefix=f"charges-{label}-")
    shared = {"CONFIG": 8081, "COUNTERPARTY": 8082, "ORIGINATION": 8083, "RISK": 8084, "PORTFOLIO": 8086,
              "COPILOT": 8087, "LIMIT": 8088, "WORKFLOW": 8089}
    env = dict(os.environ, SERVER_PORT=str(port), HELIX_DATA_DIR=data)
    for k, p in shared.items():
        env[f"{k}_SERVICE_URL"] = os.environ.get(f"{k}_SERVICE_URL", f"http://localhost:{p}")
    env["DECISION_SERVICE_URL"] = f"http://127.0.0.1:{port}"
    for k in ("AICAM", "FINEXTRACT", "AUTOSCORING"):
        env[f"{k}_SERVICE_URL"] = f"http://127.0.0.1:{dead}"
    for k, v in overrides.items():
        env[k] = v.replace("{dead}", str(dead))
    args = [a.replace("{dead}", str(dead)) for a in args]
    log = open(os.path.join(data, "decision.log"), "w")
    proc = subprocess.Popen(["java", "-Xmx384m", "-jar", jar] + args, env=env, stdout=log,
                            stderr=subprocess.STDOUT, cwd=ROOT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(180):
        if proc.poll() is not None:
            break
        if pcall(base, "GET", "/actuator/health", actor=None)[0] == 200:
            check(f"9{label}: a private decision-service came up", True)
            return proc, base, data
        time.sleep(1)
    check(f"9{label}: a private decision-service came up", False)
    proc.kill()
    return None, None, None


def private_section(deal_b, wc, ref_rated):
    print("== 9. Private decision-services (outages fail closed)", flush=True)
    # A: only the charges client's config URL is closed (RBAC and the proposal format still read config).
    proc, base, _ = boot_private("A", {}, ["--helix.charges.config-base-url=http://127.0.0.1:{dead}"])
    if proc:
        try:
            st, b = pcall(base, "GET", f"/api/charges/{deal_b}", actor="rm.user")
            check("9A: the charges read with the master client closed -> 502 naming config-service and the "
                  "CHARGE_SCHEDULE master", st == 502 and "config-service" in msg(b) and "CHARGE_SCHEDULE" in msg(b),
                  (st, msg(b)))
            st2, gen = pcall(base, "POST", f"/api/charges/{deal_b}/waivers",
                             {"facilityRef": wc, "chargeCode": "ZZ_WAIVE2", "amount": 1, "reason": "x"},
                             actor="rm.user")
            check("9A: a waiver proposal with the masters unreadable -> 502 naming config-service and the CHARGE_SCHEDULE"
                  " master, nothing written", st2 == 502 and "config-service" in msg(gen)
                  and "CHARGE_SCHEDULE" in msg(gen) and pcall(base, "GET", f"/api/charges/{deal_b}/waivers")[1] == [],
                  (st2, msg(gen)))
            st3, d = pcall(base, "POST", f"/api/docs/applications/{deal_b}/generate",
                           {"templateKey": TEMPLATE, "variables": {}}, actor="cad.officer")
            st4, lst = pcall(base, "GET", f"/api/docs/applications/{deal_b}", actor="cad.officer")
            check("9A: ZZ_GOLDEN_CHARGES with the masters unreadable -> 502 naming config-service and the "
                  "CHARGE_SCHEDULE master, and no document is written", st3 == 502 and "config-service" in msg(d)
                  and "CHARGE_SCHEDULE" in msg(d) and st4 == 200 and lst == [], (st3, msg(d), st4, lst))
            if ref_rated:
                st5, pv = pcall(base, "GET", f"/api/decisions/{ref_rated}/credit-proposal/preview?format={FORMAT}")
                md = (pv or {}).get("markdown") or ""
                check("9A: the probe proposal is generated with the charges section NOT_STATED (never refused)",
                      st5 == 200 and "## Charges schedule" in md and "NOT_STATED" in md and "config-service" in md,
                      (st5, md[-500:]))
                st6, g = pcall(base, "POST", f"/api/decisions/{ref_rated}/credit-proposal/generate",
                               {"format": FORMAT}, actor="analyst.user")
                check("9A: ... and the persisting generate succeeds too (a joined transaction is not marked "
                      "rollback-only)", st6 == 200 and "NOT_STATED" in (g or {}).get("markdown", ""), (st6, msg(g)))
        finally:
            proc.kill()
            proc.wait(timeout=30)
    # B: counterparty-service closed: the RM-of-record read on approve fails closed.
    proc, base, _ = boot_private("B", {"COUNTERPARTY_SERVICE_URL": "http://127.0.0.1:{dead}"}, [])
    if proc:
        try:
            st, w = pcall(base, "POST", f"/api/charges/{deal_b}/waivers",
                          {"facilityRef": wc, "chargeCode": "ZZ_WAIVE2", "amount": 100, "reason": "Private probe"},
                          actor="rm.user")
            check("9B: a waiver is proposed on the private store", st == 200 and w.get("status") == "PROPOSED",
                  (st, msg(w)))
            if st == 200:
                st, b = pcall(base, "POST", f"/api/charges/waivers/{w['id']}/approve", {"reason": "ok"})
                check("9B: approve with counterparty-service closed -> 502 at the RM-of-record read",
                      st == 502 and "counterparty" in msg(b).lower(), (st, msg(b)))
                st, ws = pcall(base, "GET", f"/api/charges/{deal_b}/waivers")
                check("9B: ... and the waiver is still PROPOSED",
                      [x.get("status") for x in ws or []] == ["PROPOSED"], ws)
        finally:
            proc.kill()
            proc.wait(timeout=30)


if __name__ == "__main__":
    sys.exit(main())
