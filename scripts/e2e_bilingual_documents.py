#!/usr/bin/env python3
"""
BDB week 4, Theme O (lane c): governed clause text and the bilingual customer document, through the gateway.

  --capture-golden   writes scripts/fixtures/docgen_golden_en.json from the RUNNING stack (run once, at the week-4 cut,
                     BEFORE the clause text moved out of Java). The suite proper compares every English document against
                     it byte for byte.

The golden covers:
  * a probe DOC_TEMPLATE_MASTER ZZ_GOLDEN_ALL_CLAUSES naming all 32 clause keys the generator rendered in Java (one of
    them in mixed case) plus one unknown key, generated under five variable sets: full; rate only; none (empty
    facilities / conditions); present-but-null (borrower, rate); hostile (markup in the borrower, a string amount, a
    string rate);
  * SANCTION_LETTER and FACILITY_AGREEMENT on a real decided deal, with the counterparty name and references normalised;
  * the English print page of the sanction letter, nonce and timestamp normalised.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must, SUF  # noqa: E402

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "docgen_golden_en.json")
PROBE_TEMPLATE = "ZZ_GOLDEN_ALL_CLAUSES"

# The 32 clause keys DocGenService.renderTemplateClause rendered in Java at the week-4 cut, in its switch order.
CLAUSE_KEYS = [
    "sanction_summary", "approved_facilities", "pricing_terms", "conditions_precedent", "conditions_general",
    "validity", "acceptance", "security_summary", "covenants_summary", "insurance_summary", "fees_summary",
    "definitions", "facility", "drawdown", "interest", "default_interest", "security_and_perfection",
    "financial_covenants", "information_covenants", "covenants", "prepayment", "fees_and_charges",
    "events_of_default", "cross_default", "representations", "indemnity", "force_majeure", "confidentiality",
    "set_off", "assignment", "governing_law_jurisdiction", "governing_law",
]
# One key in mixed case (the switch matched key.toLowerCase(); the default branch quoted the key as given) and one
# key no render case knows.
PROBE_CLAUSES = ["Sanction_Summary"] + CLAUSE_KEYS[1:] + ["zz_unknown_clause"]

VAR_SETS = {
    "full": {
        "borrower": "Golden Full Borrower W.L.L.", "currency": "BHD", "amount": 1234567.89, "tenorMonths": 36,
        "grade": "BB+", "rate": 0.0875, "raroc": 0.1825, "jurisdiction": "Bahrain",
        "facilities": [
            {"reference": "GF-1", "facilityType": "TERM_LOAN", "amount": 1000000, "currency": "BHD",
             "tenorMonths": 36, "indicativeRate": 0.08},
            {"reference": "GF-2", "facilityType": "WORKING_CAPITAL", "amount": 234567.89, "tenorMonths": 12},
        ],
        "conditions": ["CP-BR: Board resolution", "Insurance & <assignment> of 'policies'"],
    },
    "rate_only": {"rate": 0.07},
    "none": {"facilities": [], "conditions": []},
    "present_null": {"borrower": None, "rate": None},
    "hostile": {
        "borrower": "Acme <img src=x onerror=alert(1)>&\"'", "amount": "12abc", "rate": "x%",
        "facilities": [{"reference": "<b>R</b>", "facilityType": "T&L", "amount": "9z", "indicativeRate": "q"}],
        "conditions": ["<script>alert(1)</script>"],
    },
}

NONCE = re.compile(r"nonce-[A-Za-z0-9_-]+|nonce=\"[A-Za-z0-9_-]+\"")
RENDERED_AT = re.compile(r"Rendered \d{4}-\d{2}-\d{2}T[0-9:.]+Z")


def normalise(obj, names, refs):
    """Replace the run's counterparty names and references with stable tokens, recursively."""
    s = json.dumps(obj, ensure_ascii=False)
    for i, n in enumerate(sorted(names, key=len, reverse=True)):
        if n:
            s = s.replace(json.dumps(n, ensure_ascii=False)[1:-1], f"<NAME{i}>")
    for i, r in enumerate(sorted(refs, key=len, reverse=True)):
        if r:
            s = s.replace(r, f"<REF{i}>")
    return json.loads(s)


def normalise_print(page):
    return RENDERED_AT.sub("Rendered <AT>", NONCE.sub("nonce-<N>", page))


def doc_shape(d):
    return {"html": d.get("html"), "clauses": d.get("clauses"), "clauseOrder": d.get("clauseOrder"),
            "title": d.get("title")}


def ensure_probe_template():
    """The probe template, submitted only when the active one differs (re-runs add no version)."""
    payload = {"format": "DOCX", "clauses": PROBE_CLAUSES, "illustrative": True}
    st, cur = call("GET", f"/config/api/masters/DOC_TEMPLATE_MASTER/{PROBE_TEMPLATE}", actor="rm.user")
    if st == 200 and isinstance(cur, dict) and cur.get("payload") == payload:
        return
    rec = must(*call("POST", "/config/api/masters/DOC_TEMPLATE_MASTER",
                     {"recordKey": PROBE_TEMPLATE, "jurisdiction": None, "payload": payload}, actor="config.admin"),
               "submit probe template")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"), "approve probe template")


def print_text(path, actor="cad.officer"):
    import urllib.request
    import urllib.error
    req = urllib.request.Request(H.GW + path, method="GET")
    req.add_header("X-Actor", actor)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def decided_deal(tag):
    """A counterparty and a deal, rated, priced and decided CONDITIONAL_APPROVE (with conditions)."""
    cp = H.make_cp(tag, "rm.user")
    ref = H.make_deal(cp, amount=80_000_000, tenor=60)
    H.route_and_decide(ref, "CONDITIONAL_APPROVE", "Strong coverage; standard conditions.",
                       ["Maintain DSCR >= 1.25x", "Charge over plant & machinery"])
    return cp, ref


def english_documents(cp_dec, ref_dec, cp_probe, ref_probe):
    """Every English document the golden pins, as (key -> shape); the names / references to normalise."""
    out = {}
    names = [cp_dec["legalName"], cp_probe["legalName"]]
    refs = [ref_dec, ref_probe, cp_dec.get("reference"), cp_probe.get("reference")]
    ensure_probe_template()
    for name, vars_ in VAR_SETS.items():
        g = must(*call("POST", f"/decision/api/docs/applications/{ref_probe}/generate",
                       {"templateKey": PROBE_TEMPLATE, "variables": vars_}, actor="cad.officer"),
                 f"generate probe {name}")
        out[f"probe:{name}"] = doc_shape(g)
    letter = must(*call("POST", f"/decision/api/decisions/{ref_dec}/sanction-letter", actor="cad.officer"),
                  "sanction letter")
    out["SANCTION_LETTER"] = doc_shape(letter)
    for f in (letter.get("variables") or {}).get("facilities") or []:
        refs.append(f.get("reference"))
    fa = must(*call("POST", f"/decision/api/docs/applications/{ref_dec}/generate",
                    {"templateKey": "FACILITY_AGREEMENT", "variables": {}}, actor="cad.officer"), "facility agreement")
    out["FACILITY_AGREEMENT"] = doc_shape(fa)
    st, page = print_text(f"/decision/api/docs/{letter['id']}/print")
    must(st, page, "print sanction letter")
    out["print:SANCTION_LETTER"] = {"page": normalise_print(page)}
    return normalise(out, names, [r for r in refs if r]), letter, fa


def capture():
    cp_dec, ref_dec = decided_deal("Golden Letter")
    cp_probe = H.make_cp("Golden Probe", "rm.user")
    ref_probe = H.make_deal(cp_probe, rated=False)
    docs, _, _ = english_documents(cp_dec, ref_dec, cp_probe, ref_probe)
    os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
    with open(GOLDEN, "w", encoding="utf-8") as f:
        json.dump({"_about": "English documents at the week-4 cut (lane c Tier A step 0), captured by "
                             "e2e_bilingual_documents.py --capture-golden; names and references normalised.",
                   "documents": docs}, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print(f"wrote {GOLDEN} ({len(docs)} documents)")
    check("the golden holds every pinned document", len(docs) == len(VAR_SETS) + 3, sorted(docs))


if __name__ == "__main__":
    if "--capture-golden" in sys.argv:
        H.main_with("e2e_bilingual_documents --capture-golden", lambda _p: capture())
    print("run without --capture-golden: the suite is built in the next commits")
    sys.exit(2)
