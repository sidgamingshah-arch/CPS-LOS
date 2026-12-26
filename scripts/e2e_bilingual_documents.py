#!/usr/bin/env python3
"""
Week 4, Theme O (lane c): governed clause text and the bilingual customer document, through the gateway.

  --capture-golden   writes scripts/fixtures/docgen_golden_en.json from the RUNNING stack. It was run once, at the
                     week-4 cut (f1cd787), BEFORE the clause text moved out of Java; the suite compares every English
                     document against it byte for byte.

The golden covers a probe DOC_TEMPLATE_MASTER ZZ_GOLDEN_ALL_CLAUSES naming all 32 clause keys (one in mixed case) plus
one unknown key under five variable sets (full; rate only; none; present-but-null; hostile), SANCTION_LETTER and
FACILITY_AGREEMENT on a decided deal (names and references normalised) and the sanction letter's print page (nonce and
timestamp normalised).

The suite:
  1. English unchanged: every golden document's html / clauses / clauseOrder / title byte-identical, no languages /
     languageNote key; the English print page equal to the cut's, with no font-src and no @font-face.
  2. Masters: the seeds (32 en:, 11 ar:, DOCUMENT_LANGUAGE/ar inactive); a document language whose script has no
     bundled print face refused;
     every DOC_CLAUSE_TEXT / DOCUMENT_LANGUAGE /
     TNC_MASTER texts refusal is 400 naming the record; a self-approval is 403. Review fixes: a record of either type
     for one jurisdiction is 400 (clause text is global); an Arabic approved_facilities with no labels is 400; a
     probe template naming no clauses (ZZ_NO_CLAUSES) renders the default list, and retiring en:facility is 400
     naming it.
  3. Opt-in OFF: an Arabic-preferring counterparty's sanction letter is English only, byte-identical.
  4. Opt-in ON (authored, then restored): two columns per block; the Arabic is the ar: record rendered with the deal's
     values; every figure in <bdi dir="ltr"> with Western digits; the legal name verbatim in both columns; a hostile
     borrower escaped in both. In the Arabic column the facilities table is headed by the ar: labels (never the
     English ones), each facility's reference / type in <bdi> and amount in <bdi dir="ltr">, and the conditions
     precedent quote each condition of the decision verbatim in <bdi>.
  5. Fallback: a retired ar: clause gives an English-only document with languageNote and DOCUMENT_LANGUAGE_FALLBACK.
  6. Surgery: TNC clauses with and without texts.ar; an English edit marks its counterpart stale and confirm is then
     409 BILINGUAL_TEXT_INCOMPLETE (a generator's confirm still 403 first); an Arabic edit clears it; language on an
     English document is 400; a second person confirms; the lock holds.
  7. Print: the CSP is the first head element with font-src data:; each embedded face decodes to the manifest sha256;
     no http: / https: / // URL; RTF / xlsx / csv of a bilingual document are 409 naming Print / PDF.
  8. Invariants: the stored html holds no font data; the figures of record are byte-identical; no AI event.

Not asserted live (named in the handoff): the 502 DOCUMENT_LANGUAGE_UNREADABLE and 503 PRINT_FONT_UNAVAILABLE paths —
config serves the template and the preference alike, so neither outage can be isolated on the shared stack.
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
# A probe template naming NO clauses: document generation renders helix-common DocTemplateClauses.DEFAULT for it, and
# the clause-text validator must count those clauses as named (review fix, week 4). Left ACTIVE, as Decision 18.
NO_CLAUSES_TEMPLATE = "ZZ_NO_CLAUSES"
DEFAULT_CLAUSES = ["definitions", "facility", "interest", "covenants", "events_of_default"]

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


def ensure_template(key, payload):
    """A probe template, submitted only when the active one differs (re-runs add no version)."""
    st, cur = call("GET", f"/config/api/masters/DOC_TEMPLATE_MASTER/{key}", actor="rm.user")
    if st == 200 and isinstance(cur, dict) and cur.get("payload") == payload:
        return
    rec = must(*call("POST", "/config/api/masters/DOC_TEMPLATE_MASTER",
                     {"recordKey": key, "jurisdiction": None, "payload": payload}, actor="config.admin"),
               f"submit probe template {key}")
    must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor="config.checker"),
         f"approve probe template {key}")


def ensure_probe_template():
    ensure_template(PROBE_TEMPLATE, {"format": "DOCX", "clauses": PROBE_CLAUSES, "illustrative": True})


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


# The conditions the decided deal is approved under (the sanction letter quotes each verbatim, in both columns).
DECISION_CONDITIONS = ["Maintain DSCR >= 1.25x", "Charge over plant & machinery"]


def decided_deal(tag):
    """A counterparty and a deal, rated, priced and decided CONDITIONAL_APPROVE (with conditions)."""
    cp = H.make_cp(tag, "rm.user")
    ref = H.make_deal(cp, amount=80_000_000, tenor=60)
    H.route_and_decide(ref, "CONDITIONAL_APPROVE", "Strong coverage; standard conditions.", list(DECISION_CONDITIONS))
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


# ====================================================================================== the suite

import base64  # noqa: E402
import hashlib  # noqa: E402
import time  # noqa: E402
from _knowledge_harness import msg  # noqa: E402

MAKER, CHECKER = "config.admin", "config.checker"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
I18N = os.path.join(ROOT, "config-service", "src", "main", "resources", "i18n")
MANIFEST = os.path.join(ROOT, "frontend", "src", "assets", "fonts", "fonts-manifest.json")
BDI = re.compile(r"<bdi[^>]*>.*?</bdi>", re.S)
AR_COL = re.compile(r'<div lang="ar" dir="rtl">(.*?)</div></div>', re.S)
EN_COL = re.compile(r'<div lang="en" dir="ltr">(.*?)</div><div lang="ar"', re.S)


def submit(type_, key, payload, actor=MAKER, jurisdiction=None):
    return call("POST", f"/config/api/masters/{type_}",
                {"recordKey": key, "jurisdiction": jurisdiction, "payload": payload}, actor=actor)


def author(type_, key, payload):
    rec = must(*submit(type_, key, payload), f"submit {type_}/{key}")
    return must(*call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=CHECKER), f"approve {type_}/{key}")


def refused(label, type_, key, payload, needle=None, jurisdiction=None):
    st, b = submit(type_, key, payload, jurisdiction=jurisdiction)
    named = f"{type_} '{key}'" in msg(b)
    ok = st == 400 and named and (needle is None or needle.lower() in msg(b).lower())
    check(f"{type_}: {label} is 400, naming the record" + (f" ({needle})" if needle else ""), ok, (st, msg(b)[:300]))
    if st == 200 and isinstance(b, dict) and b.get("id"):
        call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)


def active(type_):
    st, rows = call("GET", f"/config/api/masters/{type_}")
    return [r for r in (rows if st == 200 and isinstance(rows, list) else []) if r.get("status", "ACTIVE") == "ACTIVE"]


def record(type_, key):
    for r in active(type_):
        if r.get("recordKey") == key:
            return r
    return None


def resource(name):
    with open(os.path.join(I18N, name), encoding="utf-8") as f:
        return json.load(f)["records"]


def generate(ref, key, variables=None, actor="cad.officer"):
    return call("POST", f"/decision/api/docs/applications/{ref}/generate",
                {"templateKey": key, "variables": variables or {}}, actor=actor)


def ar_columns(html):
    return AR_COL.findall(html or "")


def unwrapped_digits(fragment):
    """Digits (Western or Arabic-Indic) that are NOT inside a <bdi>: none may remain in a right-to-left column."""
    rest = BDI.sub("", fragment)
    rest = re.sub(r"<[^>]+>", "", rest)
    return re.findall(r"[0-9\u0660-\u0669\u06F0-\u06F9]", rest)


def literal_fragment(body):
    """The longest stretch of an authored body that holds no placeholder, bold marker or figure (it is quoted as is)."""
    parts = re.split(r"\{\{[^}]*\}\}|\*\*|\d+(?:[.,]\d+)*%?", body)
    return max(parts, key=len).strip()


def esc(v):
    """DocGenService.escape: how a data value is written into document HTML."""
    return (str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("'", "&#39;"))


def grouped(amount):
    """DocGenService.fmt for a number: grouped thousands, no decimals, half up (Java's %,.0f)."""
    from decimal import Decimal, ROUND_HALF_UP
    return format(Decimal(str(amount)).quantize(Decimal("1"), rounding=ROUND_HALF_UP), ",")


TABLE_COLUMNS = ("facility", "type", "amount", "tenor", "rate")
EN_TABLE_LABELS = {"facility": "Facility", "type": "Type", "amount": "Amount", "tenor": "Tenor (months)",
                   "rate": "Indicative rate"}


def facilities_table_faults(body, labels, facilities):
    """What is wrong with the facilities table of a right-to-left column ([] = nothing): its headers must be the
    record's labels in column order (never the English ones), and each facility's reference and type a <bdi>, its
    amount a <bdi dir="ltr"> with grouped Western digits."""
    body = body or ""
    faults = []
    heads = re.findall(r"<th>(.*?)</th>", body, re.S)
    want = [esc(labels.get(c, "")) for c in TABLE_COLUMNS]
    if heads != want:
        faults.append(f"headers {heads} are not the record's labels {want}")
    english = [h for h in heads if h in {esc(v) for v in EN_TABLE_LABELS.values()}]
    if english:
        faults.append(f"English headers {english} in the right-to-left column")
    if not facilities:
        faults.append("the letter carries no facilities to look for")
    for f in facilities or []:
        cells = f"<td><bdi>{esc(f.get('reference'))}</bdi></td><td><bdi>{esc(f.get('facilityType'))}</bdi></td>"
        if cells not in body:
            faults.append(f"{f.get('reference')}: reference / type not each in a <bdi>")
        amount = f.get("amount")
        if not isinstance(amount, (int, float)) or isinstance(amount, bool):
            faults.append(f"{f.get('reference')}: amount {amount!r} is not a number")
        elif f'<bdi dir="ltr">{grouped(amount)}</bdi>' not in body:
            faults.append(f"{f.get('reference')}: amount {grouped(amount)} not in a <bdi dir=\"ltr\">")
    return faults


def conditions_list_faults(body, conditions, required):
    """What is wrong with the conditions list of a right-to-left column ([] = nothing): every condition the letter
    carries, the decision's own among them, quoted verbatim (escaped) as a list item in a <bdi>."""
    body = body or ""
    faults = [f"the decision's condition {c!r} is not among the letter's conditions" for c in required
              if c not in (conditions or [])]
    if not conditions:
        faults.append("the letter carries no conditions to look for")
    faults += [f"condition {c!r} is not verbatim in a <li><bdi>" for c in conditions or []
               if f"<li><bdi>{esc(c)}</bdi></li>" not in body]
    return faults


def audit_of(svc, subject_type, sid, event=None):
    rows = H.audit(svc, subject_type, sid)
    return [e for e in rows if event is None or e.get("eventType") == event]


def section_english(cp_dec, ref_dec, cp_probe, ref_probe):
    print("== 1. English documents are byte-identical to the cut ==")
    with open(GOLDEN, encoding="utf-8") as f:
        golden = json.load(f)["documents"]
    docs, letter, fa = english_documents(cp_dec, ref_dec, cp_probe, ref_probe)
    for key in sorted(golden):
        if key.startswith("print:"):
            continue
        g, d = golden[key], docs.get(key)
        for field in ("html", "clauses", "clauseOrder", "title"):
            check(f"{key}: {field} is byte-identical to the cut", d is not None and d.get(field) == g.get(field),
                  _diff(g.get(field), (d or {}).get(field)))
    for raw in (letter, fa):
        check(f"{raw.get('templateKey')}: an English document carries no languages / languageNote key",
              "languages" not in raw and "languageNote" not in raw, sorted(raw))
    gp, dp = golden["print:SANCTION_LETTER"]["page"], docs["print:SANCTION_LETTER"]["page"]
    check("the English print page is the cut's, apart from its nonce and timestamp", gp == dp, _diff(gp, dp))
    check("the English print CSP has no font-src and the page no @font-face",
          "font-src" not in dp and "@font-face" not in dp, "")
    return letter


def _diff(a, b):
    a, b = json.dumps(a, ensure_ascii=False), json.dumps(b, ensure_ascii=False)
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return f"first difference at {i}: cut …{a[max(0, i - 80):i + 80]}… now …{b[max(0, i - 80):i + 80]}…"
    return f"lengths {len(a)} vs {len(b)}"


def section_masters(ref_probe):
    print("== 2. DOC_CLAUSE_TEXT / DOCUMENT_LANGUAGE: seeds, refusals, maker-checker ==")
    en, ar = resource("doc-clause-text-en.json"), resource("doc-clause-text-ar.json")
    recs = active("DOC_CLAUSE_TEXT")
    by_key = {r["recordKey"]: r for r in recs}
    en_live = [k for k in by_key if k.startswith("en:") and (by_key[k].get("payload") or {}).get("active") is not False]
    ar_live = [k for k in by_key if k.startswith("ar:") and (by_key[k].get("payload") or {}).get("active") is not False]
    check("32 en: clause texts are ACTIVE", len(en_live) >= 32 and all(f"en:{k}" in by_key for k in CLAUSE_KEYS),
          sorted(en_live))
    check("the en: seeds hold the shipped resource's payloads verbatim",
          all((by_key.get(f"en:{k}") or {}).get("payload") == v for k, v in en.items()), "")
    check("11 ar: clause texts (the SANCTION_LETTER clauses) are ACTIVE, illustrative",
          all(f"ar:{k}" in ar_live and (by_key[f"ar:{k}"]["payload"]).get("illustrative") is True for k in ar)
          and len(ar) == 11, sorted(ar_live))
    dl = record("DOCUMENT_LANGUAGE", "ar")
    check("DOCUMENT_LANGUAGE/ar is seeded inactive (bilingual documents are OFF as shipped), listing SANCTION_LETTER",
          dl is not None and dl["payload"].get("active") is False and "SANCTION_LETTER" in dl["payload"].get("templates", {}),
          dl)
    base_ar = dict(ar["validity"])
    t = "DOC_CLAUSE_TEXT"
    k = f"ar:zz_probe_{SUF}"
    probe = {"language": "ar", "clauseKey": f"zz_probe_{SUF}", "title": "بند تجريبي",
             "variants": [{"requires": [], "body": "نص تجريبي للبند {{borrower}}."}], "illustrative": True}
    refused("markup in a body", t, k, dict(probe, variants=[{"requires": [], "body": "نص <b>عريض</b>"}]), "< or >")
    refused("an unknown placeholder", t, k, dict(probe, variants=[{"requires": [], "body": "نص {{secret}}"}]), "{{secret}}")
    refused("a requires entry outside the variables", t, k,
            dict(probe, variants=[{"requires": ["pd"], "body": "نص"}, {"requires": [], "body": "نص"}]), "requires 'pd'")
    refused("a key whose language differs from its payload", t, f"en:zz_probe_{SUF}", probe, "<language>:<clauseKey>")
    refused("a language that is not an ACTIVE LANGUAGE", t, f"qx:zz_probe_{SUF}", dict(probe, language="qx"), "not an active")
    refused("Arabic text not in the Arabic script", t, k, dict(probe, variants=[{"requires": [], "body": "Plain English"}]),
            "script")
    refused("an Arabic record with no title", t, k, {x: y for x, y in probe.items() if x != "title"}, "title")
    refused("a last variant that requires something", t, k,
            dict(probe, variants=[{"requires": ["rate"], "body": "نص {{rate}}"}]), "last variant")
    refused("labels on a clause other than approved_facilities", t, k,
            dict(probe, labels={"facility": "أ", "type": "ب", "amount": "ج", "tenor": "د", "rate": "ه"}), "labels")
    refused("an unknown payload key", t, k, dict(probe, extra=True), "unknown key")
    refused("retiring the shipped text of a clause an ACTIVE template names", t, "en:sanction_summary",
            dict(en["sanction_summary"], active=False), "SANCTION_LETTER")
    # Review fixes (week 4). Clause text is global — document generation reads only jurisdiction-free rows — so a
    # record for one jurisdiction is refused rather than approved, counted as coverage and never rendered.
    refused("a record for one jurisdiction", t, k, probe, "no jurisdiction", jurisdiction="IN-RBI")
    # An Arabic approved_facilities states its table headers (else the English ones would sit in the Arabic column).
    refused("an Arabic approved_facilities with no labels", t, "ar:approved_facilities",
            {x: y for x, y in ar["approved_facilities"].items() if x != "labels"}, "labels is required")
    # A template naming no clauses renders the default list, and the validator counts those clauses as named.
    ensure_template(NO_CLAUSES_TEMPLATE, {"format": "PDF", "illustrative": True})
    g = must(*generate(ref_probe, NO_CLAUSES_TEMPLATE), "generate the clause-less template")
    check("a template naming no clauses renders the default clause list", g.get("clauseOrder") == DEFAULT_CLAUSES,
          g.get("clauseOrder"))
    refused("retiring the shipped text of a default clause while a clause-less template is ACTIVE", t, "en:facility",
            dict(en["facility"], active=False), NO_CLAUSES_TEMPLATE)
    st, rec = submit(t, k, probe)
    if check("a well-formed Arabic clause text is accepted for approval", st == 200 and isinstance(rec, dict), (st, msg(rec))):
        st2, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=MAKER)
        check("DOC_CLAUSE_TEXT: the maker approving their own record is 403", st2 == 403, (st2, msg(b)[:200]))
        call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "test record"}, actor=CHECKER)
    d = "DOCUMENT_LANGUAGE"
    dlp = dict(dl["payload"]) if dl else {}
    refused("the shipped language", d, "en", dict(dlp, language="en"), "shipped")
    refused("a language that is not ACTIVE", d, "qx", dict(dlp, language="qx"), "not an active")
    # U3 lane f: a second column prints only in a bundled print face (helix-common PrintFaces). A probe ACTIVE language
    # whose script has no bundled face is refused as a document language; the probe is retired in a strict finally.
    author("LANGUAGE", "zx", {"label": "Probe X", "nativeLabel": "Probe X", "direction": "ltr", "script": "TAMIL",
                              "default": False, "active": True})
    try:
        refused("an ACTIVE language whose script has no bundled print face", d, "zx",
                dict(dlp, language="zx", labels={k: "Probe" for k in (dlp.get("labels") or {})},
                     templates={"SANCTION_LETTER": {"title": "Probe letter"}}), "no bundled print face")
    finally:
        z = record("LANGUAGE", "zx")
        if z and z["payload"].get("active") is not False:
            author("LANGUAGE", "zx", dict(z["payload"], active=False))
        z = record("LANGUAGE", "zx")
        check("restore: the probe language zx is retired", not z or z["payload"].get("active") is False, z)
    refused("a template that is not an ACTIVE DOC_TEMPLATE_MASTER", d, "ar",
            dict(dlp, templates={f"ZZ_NO_SUCH_{SUF}": {"title": "قالب"}}), "not an active DOC_TEMPLATE_MASTER")
    refused("a label not in the Arabic script", d, "ar", dict(dlp, labels=dict(dlp.get("labels", {}), months="months")),
            "script")
    refused("a record for one jurisdiction", d, "ar", dict(dlp, illustrative=True), "no jurisdiction",
            jurisdiction="IN-RBI")
    refused("active while a listed template's clauses lack ar: text", d, "ar",
            dict(dlp, templates={"FACILITY_AGREEMENT": {"title": "اتفاقية التسهيل"}}, active=True), "FACILITY_AGREEMENT/definitions")
    st, rec = submit(d, "ar", dict(dlp, illustrative=True))
    if check("a well-formed DOCUMENT_LANGUAGE is accepted for approval", st == 200 and isinstance(rec, dict), (st, msg(rec))):
        st2, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=MAKER)
        check("DOCUMENT_LANGUAGE: the maker approving their own record is 403", st2 == 403, (st2, msg(b)[:200]))
        call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "test record"}, actor=CHECKER)
    refused("TNC_MASTER texts.ar not in the Arabic script", "TNC_MASTER", f"ZZ_TNC_{SUF}",
            {"text": "A probe clause.", "appliesTo": "ALL", "texts": {"ar": {"title": "Title", "body": "Body"}}}, "script")
    refused("TNC_MASTER texts for the shipped language", "TNC_MASTER", f"ZZ_TNC_{SUF}",
            {"text": "A probe clause.", "appliesTo": "ALL", "texts": {"en": {"title": "T", "body": "B"}}}, "shipped")
    return dlp, base_ar


def set_preference(cp, language):
    payload = {"channels": ["EMAIL"], "email": f"doc.{SUF}@applicant.invalid", "active": True}
    if language:
        payload["language"] = language
    author("APPLICANT_CHANNEL_PREFERENCE", cp["reference"], payload)


def section_opt_in(cp_dec, ref_dec, english_letter, dlp, base_ar):
    print("== 3. Opt-in OFF: an Arabic-preferring counterparty's letter is English only ==")
    set_preference(cp_dec, "ar")
    off = must(*call("POST", f"/decision/api/decisions/{ref_dec}/sanction-letter", actor="cad.officer"), "letter (off)")
    check("opt-in OFF: no languages / languageNote key", "languages" not in off and "languageNote" not in off, sorted(off))
    check("opt-in OFF: the letter is byte-identical to the English one", off.get("html") == english_letter.get("html")
          and off.get("clauses") == english_letter.get("clauses"), _diff(english_letter.get("html"), off.get("html")))

    print("== 4. Opt-in ON: the bilingual sanction letter ==")
    author("DOCUMENT_LANGUAGE", "ar", dict(dlp, active=True))
    ar = resource("doc-clause-text-ar.json")
    on = must(*call("POST", f"/decision/api/decisions/{ref_dec}/sanction-letter", actor="cad.officer"), "letter (on)")
    html = on.get("html") or ""
    check("the document carries languages [en, ar]", on.get("languages") == ["en", "ar"], on.get("languages"))
    n = len(on.get("clauseOrder") or [])
    cols = ar_columns(html)
    check("every block has an Arabic column (title, meta, each clause, footer)", len(cols) == n + 3, (len(cols), n))
    check("every block has an English column beside it", html.count('<div lang="en" dir="ltr">') == n + 3, "")
    ok_rows, bad = True, []
    for key in on.get("clauseOrder") or []:
        row = (on.get("clauses") or {}).get(key) or {}
        t = ((row.get("texts") or {}).get("ar")) or {}
        if not (t.get("title") == ar[key]["title"] and t.get("stale") is False and t.get("trustedHtml") is True):
            ok_rows, bad = False, bad + [key]
        frag = literal_fragment(ar[key]["variants"][0]["body"] if key != "pricing_terms" else ar[key]["variants"][0]["body"])
        if frag and frag not in (t.get("body") or "") and key not in ("approved_facilities",):
            # the first variant may not be the one that applied: accept any variant's literal text
            if not any(literal_fragment(v["body"]) in (t.get("body") or "") for v in ar[key]["variants"]):
                ok_rows, bad = False, bad + [key + ":text"]
    check("each clause row's texts.ar is the ar: record (title, its rendered body, not stale)", ok_rows, bad)
    check("the English clause rows are the English document's (the Arabic sits beside them)",
          all({k: v for k, v in (on["clauses"][c]).items() if k != "texts"} == english_letter["clauses"][c]
              for c in on.get("clauseOrder") or []), "")
    en_sections = re.findall(r"<section>.*?</section>", english_letter.get("html") or "", re.S)
    check("every English section is in the bilingual document verbatim", en_sections and all(sct in html for sct in en_sections),
          len(en_sections))
    stray = [c for c in cols if unwrapped_digits(c)]
    check("in the Arabic column every figure sits in a <bdi> (none outside)", not stray, [unwrapped_digits(c) for c in stray][:3])
    check("figures are Western digits in <bdi dir=\"ltr\">", '<bdi dir="ltr">80,000,000</bdi>' in html
          and not re.search(r"[\u0660-\u0669\u06F0-\u06F9]", html), "")
    # Review fix (week 4): the two clauses that carry the deal's own rows, read in the Arabic column itself.
    rows, variables = on.get("clauses") or {}, on.get("variables") or {}
    fac_ar = (((rows.get("approved_facilities") or {}).get("texts") or {}).get("ar") or {}).get("body")
    cps_ar = (((rows.get("conditions_precedent") or {}).get("texts") or {}).get("ar") or {}).get("body")
    check("approved_facilities and conditions_precedent each sit in an Arabic column",
          bool(fac_ar) and bool(cps_ar) and any(fac_ar in c for c in cols) and any(cps_ar in c for c in cols),
          (bool(fac_ar), bool(cps_ar)))
    faults = facilities_table_faults(fac_ar, ar["approved_facilities"]["labels"], variables.get("facilities"))
    check("the Arabic facilities table: the ar: labels head it, each reference / type in <bdi>, each amount in "
          "<bdi dir=\"ltr\">", not faults, faults[:4])
    faults = conditions_list_faults(cps_ar, variables.get("conditions"), DECISION_CONDITIONS)
    check("the Arabic conditions precedent quote each condition of the decision verbatim, in <bdi>", not faults,
          faults[:4])
    name = cp_dec["legalName"]
    check("the legal name is verbatim in both columns", sum(name in c for c in cols) >= 2
          and name in "".join(EN_COL.findall(html)), name)
    ev = audit_of("decision", "Application", ref_dec, "DOCUMENT_GENERATED")
    last = ev[0] if ev else {}
    det = last.get("detail") or {}
    check("generation stays SYSTEM / engine: doc-generator, no model call, languages on the detail",
          last.get("actorType") == "SYSTEM" and det.get("capability") == "doc-generator" and det.get("modelCall") is False
          and det.get("languages") == ["en", "ar"], (last.get("actorType"), det))

    hostile = "Acme <img src=x onerror=alert(1)>&\"'"
    hb = must(*generate(ref_dec, "SANCTION_LETTER", {"borrower": hostile}), "hostile bilingual")
    hh = hb.get("html") or ""
    cols_h = ar_columns(hh)
    check("a hostile borrower is escaped in both columns (no <img)", "<img" not in hh
          and any("&lt;img" in c for c in cols_h) and "&lt;img" in "".join(EN_COL.findall(hh)), "")

    print("== 5. Fallback: a retired ar: clause gives an English-only document, stated ==")
    author("DOC_CLAUSE_TEXT", "ar:validity", dict(base_ar, active=False))
    try:
        fb = must(*call("POST", f"/decision/api/decisions/{ref_dec}/sanction-letter", actor="cad.officer"), "letter (fallback)")
        check("fallback: English only (no languages), byte-identical to the English letter",
              "languages" not in fb and fb.get("html") == english_letter.get("html"), sorted(fb))
        check("fallback: languageNote names the language and the clause", "ar" in str(fb.get("languageNote"))
              and "validity" in str(fb.get("languageNote")), fb.get("languageNote"))
        ev = audit_of("decision", "Application", ref_dec, "DOCUMENT_LANGUAGE_FALLBACK")
        check("fallback: DOCUMENT_LANGUAGE_FALLBACK is on the trail, naming the clause",
              ev and "validity" in json.dumps(ev[0].get("detail")) and ev[0].get("actorType") == "SYSTEM", ev[:1])
    finally:
        author("DOC_CLAUSE_TEXT", "ar:validity", base_ar)
    return on


def section_surgery(ref_dec, english_letter):
    print("== 6. Clause surgery and confirm on a bilingual document ==")
    tnc_key = "ZZ_TNC_BILINGUAL"
    tnc = {"text": "The Borrower shall maintain its registered office within the jurisdiction.", "appliesTo": "ALL",
           "title": "Registered office", "texts": {"ar": {"title": "المكتب المسجل",
                                                          "body": "يحتفظ المقترض بمكتبه المسجل داخل نطاق الاختصاص."}}}
    cur = record("TNC_MASTER", tnc_key)
    if not cur or cur.get("payload") != tnc:
        author("TNC_MASTER", tnc_key, tnc)
    doc = must(*call("POST", f"/decision/api/decisions/{ref_dec}/sanction-letter", actor="cad.officer"), "letter (surgery)")
    did = doc["id"]
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses", {"tncRecordKey": tnc_key}, actor="cad.officer"), "add tnc ar")
    t = (d["clauses"][tnc_key].get("texts") or {}).get("ar") or {}
    check("a TNC clause with texts.ar carries its Arabic counterpart (escaped free text, not stale)",
          t.get("title") == "المكتب المسجل" and t.get("trustedHtml") is False and t.get("stale") is False, t)
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses", {"tncRecordKey": "REGISTERED_MORTGAGE"}, actor="cad.officer"),
             "add tnc without ar")
    check("a TNC clause without texts.ar has no Arabic counterpart", "texts" not in d["clauses"]["REGISTERED_MORTGAGE"],
          d["clauses"]["REGISTERED_MORTGAGE"])
    st, b = call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "ok"}, actor="cad.officer")
    check("the generator's confirm is still 403 first", st == 403, (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "ok"}, actor="credit.officer")
    check("a missing Arabic counterpart: confirm is 409 BILINGUAL_TEXT_INCOMPLETE naming the clause",
          st == 409 and "BILINGUAL_TEXT_INCOMPLETE" in msg(b) and "REGISTERED_MORTGAGE" in msg(b), (st, msg(b)[:300]))
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses/REGISTERED_MORTGAGE/edit",
                   {"text": "يحافظ المقترض على تأمين ساري المفعول على العقار المرهون.", "language": "ar",
                    "title": "الرهن المسجل"}, actor="cad.officer"), "ar edit (new)")
    t = (d["clauses"]["REGISTERED_MORTGAGE"].get("texts") or {}).get("ar") or {}
    check("an Arabic edit creates the counterpart (escaped, ' · edited')", t.get("title") == "الرهن المسجل"
          and t.get("trustedHtml") is False and str(t.get("source")).endswith(" · edited") and t.get("stale") is False, t)
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit",
                   {"text": "The Lender is pleased to sanction the facilities."}, actor="cad.officer"), "en edit")
    t = (d["clauses"]["sanction_summary"].get("texts") or {}).get("ar") or {}
    check("an English edit marks its Arabic counterpart stale", t.get("stale") is True, t)
    st, b = call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "ok"}, actor="credit.officer")
    check("a stale counterpart: confirm is 409 BILINGUAL_TEXT_INCOMPLETE naming sanction_summary",
          st == 409 and "sanction_summary" in msg(b), (st, msg(b)[:300]))
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit",
                   {"text": "يسر المقرض الموافقة على التسهيلات.", "language": "ar"}, actor="cad.officer"), "ar edit")
    t = (d["clauses"]["sanction_summary"].get("texts") or {}).get("ar") or {}
    check("an Arabic edit clears the stale flag and keeps the Arabic title", t.get("stale") is False
          and t.get("trustedHtml") is False and str(t.get("source")).endswith(" · edited") and t.get("title"), t)
    ev = audit_of("decision", "GeneratedDocument", str(did), "DOCUMENT_CLAUSE_EDITED")
    check("the Arabic edit's audit names the language; the English edit's does not",
          any((e.get("detail") or {}).get("language") == "ar" for e in ev)
          and any("language" not in (e.get("detail") or {}) for e in ev), [e.get("detail") for e in ev])
    st, b = call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit", {"text": "x", "language": "fr"},
                 actor="cad.officer")
    check("a language the document does not carry is 400", st == 400, (st, msg(b)[:200]))
    eng = must(*generate(ref_dec, "FACILITY_AGREEMENT"), "english doc for 400")
    st, b = call("POST", f"/decision/api/docs/{eng['id']}/clauses/definitions/edit", {"text": "x", "language": "ar"},
                 actor="cad.officer")
    check("language on an English-only document is 400", st == 400 and "English only" in msg(b), (st, msg(b)[:200]))
    st, b = call("POST", f"/decision/api/docs/{eng['id']}/clauses",
                 {"clauseRef": "zz_custom", "customText": "A custom clause.", "customTexts": {"ar": {"title": "بند", "text": "نص"}}},
                 actor="cad.officer")
    check("customTexts on an English-only document is 400", st == 400, (st, msg(b)[:200]))
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses",
                   {"clauseRef": "zz_custom", "customTitle": "Custom", "customText": "A custom clause for this deal.",
                    "customTexts": {"ar": {"title": "بند خاص", "text": "بند خاص بهذه الصفقة."}}}, actor="cad.officer"),
             "custom bilingual")
    t = (d["clauses"]["zz_custom"].get("texts") or {}).get("ar") or {}
    check("a custom clause carries its customTexts.ar counterpart (not polished: provider none)",
          t.get("title") == "بند خاص" and t.get("trustedHtml") is False and t.get("stale") is False, t)
    cf = must(*call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "both columns reviewed"}, actor="credit.officer"),
              "confirm")
    check("a second person confirms once every counterpart is present and current", cf.get("status") == "CONFIRMED", cf.get("status"))
    st, b = call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit", {"text": "x", "language": "ar"},
                 actor="cad.officer")
    check("the confirm-lock holds: an edit after confirm is 409", st == 409, (st, msg(b)[:200]))
    return cf


def section_print(doc):
    print("== 7. Print: the Arabic face under the CSP ==")
    st, page = print_text(f"/decision/api/docs/{doc['id']}/print")
    check("the bilingual print is 200", st == 200, st)
    head = page.split("<head>", 1)[1] if "<head>" in page else ""
    check("the CSP is the FIRST head element", head.startswith('<meta http-equiv="Content-Security-Policy"'), head[:80])
    csp = re.search(r'Content-Security-Policy" content="([^"]*)"', page)
    csp = csp.group(1) if csp else ""
    check("the CSP gains font-src data: after img-src data:", "img-src data:; font-src data:; script-src 'nonce-" in csp, csp)
    with open(MANIFEST, encoding="utf-8") as f:
        sha = {e["file"]: e["sha256"] for e in json.load(f)["files"]}
    faces = re.findall(r"@font-face\{font-family:'IBM Plex Sans Arabic';font-weight:(\d+);[^}]*?base64,([A-Za-z0-9+/=]+)\)", page)
    want = {"400": sha["ibm-plex-sans-arabic-arabic-400-normal.woff2"], "700": sha["ibm-plex-sans-arabic-arabic-700-normal.woff2"]}
    got = {w: hashlib.sha256(base64.b64decode(b)).hexdigest() for w, b in faces}
    check("two faces (400, 700), each decoding to the manifest's sha256", got == want, (sorted(got), len(faces)))
    check("the Arabic column is set in the face", '[lang="ar"]{font-family:\'IBM Plex Sans Arabic\'' in page, "")
    check("<html lang=\"en\"> stays", '<html lang="en">' in page, "")
    stripped = re.sub(r"url\(data:[^)]*\)", "", page)
    check("no http: / https: / // URL in the page", not re.search(r"https?:|//", stripped),
          re.findall(r".{20}(?:https?:|//).{20}", stripped)[:3])
    check("the stored html holds no font data", "@font-face" not in (doc.get("html") or "")
          and "font/woff2" not in (doc.get("html") or ""), "")
    for fmt in ("rtf", "xlsx", "csv"):
        st, b = print_text(f"/decision/api/docs/{doc['id']}/print?format={fmt}")
        check(f"{fmt} of a bilingual document is 409 BILINGUAL_FORMAT_NOT_SUPPORTED naming Print / PDF",
              st == 409 and "BILINGUAL_FORMAT_NOT_SUPPORTED" in b and "Print / PDF" in b, (st, b[:200]))


def run(_provider):
    cp_dec, ref_dec = decided_deal("Bilingual Letter")
    cp_probe = H.make_cp("Bilingual Probe", "rm.user")
    ref_probe = H.make_deal(cp_probe, rated=False)
    before = H.figures_of_record(ref_dec)
    english_letter = section_english(cp_dec, ref_dec, cp_probe, ref_probe)
    dlp, base_ar = section_masters(ref_probe)
    try:
        section_opt_in(cp_dec, ref_dec, english_letter, dlp, base_ar)
        confirmed = section_surgery(ref_dec, english_letter)
        section_print(confirmed)
    finally:
        print("== restore: DOCUMENT_LANGUAGE/ar back to the shipped (inactive) payload ==")
        cur = record("DOCUMENT_LANGUAGE", "ar")
        restored = True
        if cur and cur["payload"].get("active") is not False:
            st, rec = submit("DOCUMENT_LANGUAGE", "ar", dict(dlp, active=False))
            st2, _ = call("POST", f"/config/api/masters/records/{(rec or {}).get('id')}/approve", actor=CHECKER) \
                if st == 200 else (st, None)
            restored = st == 200 and st2 == 200
        cur = record("DOCUMENT_LANGUAGE", "ar")
        check("restore: DOCUMENT_LANGUAGE/ar is inactive again", restored and cur and cur["payload"].get("active") is False,
              cur)
        v = record("DOC_CLAUSE_TEXT", "ar:validity")
        check("restore: ar:validity is active again", v and v["payload"].get("active") is not False, v)
    print("== 8. Invariants ==")
    after = H.figures_of_record(ref_dec)
    check("the figures and decisions of record are byte-identical", before == after,
          [k for k in before if before[k] != after.get(k)])
    ai = [e for e in audit_of("decision", "Application", ref_dec) if e.get("actorType") == "AI"]
    check("no AI event on the deal", not ai, ai[:2])


def ui_fixture(_provider):
    """For frontend/e2e/arabic_docs_ui.mjs: an opted-in deal with a bilingual DRAFT whose validity clause's Arabic
    text is marked to review. Leaves DOCUMENT_LANGUAGE/ar ACTIVE: the caller runs --ui-restore in its finally. A step
    that fails once it is switched on restores it here first (the shared stack never depends on the caller alone)."""
    cp, ref = decided_deal("Bilingual UI")
    set_preference(cp, "ar")
    try:
        cur = record("DOCUMENT_LANGUAGE", "ar")
        if cur["payload"].get("active") is not True:
            author("DOCUMENT_LANGUAGE", "ar", dict(cur["payload"], active=True))
        doc = must(*call("POST", f"/decision/api/decisions/{ref}/sanction-letter", actor="cad.officer"), "letter")
        if not check("ui fixture: the letter is bilingual", doc.get("languages") == ["en", "ar"], doc.get("languageNote")):
            raise H.Abort("ui fixture: the letter is not bilingual")
        must(*call("POST", f"/decision/api/docs/{doc['id']}/clauses/validity/edit",
                   {"text": "This sanction is valid for 45 days from the date of this letter."}, actor="cad.officer"),
             "edit validity (English)")
    except BaseException:
        ui_restore(_provider)
        raise
    print("UI_FIXTURE " + json.dumps({"ref": ref, "docId": doc["id"], "title": doc.get("title"),
                                      "staleClause": "validity"}))


def ui_restore(_provider):
    cur = record("DOCUMENT_LANGUAGE", "ar")
    if cur and cur["payload"].get("active") is not False:
        author("DOCUMENT_LANGUAGE", "ar", dict(cur["payload"], active=False))
    cur = record("DOCUMENT_LANGUAGE", "ar")
    check("ui restore: DOCUMENT_LANGUAGE/ar is inactive", cur and cur["payload"].get("active") is False, cur)


if __name__ == "__main__":
    if "--ui-fixture" in sys.argv:
        H.main_with("e2e_bilingual_documents --ui-fixture", ui_fixture)
    if "--ui-restore" in sys.argv:
        H.main_with("e2e_bilingual_documents --ui-restore", ui_restore)
    if "--capture-golden" in sys.argv:
        H.main_with("e2e_bilingual_documents --capture-golden", lambda _p: capture())
    H.main_with("e2e_bilingual_documents", run)
