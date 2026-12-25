#!/usr/bin/env python3
"""
Week U3, lane f: Hindi customer documents, through the gateway.

  --capture-golden-ar  writes scripts/fixtures/docgen_golden_ar_bilingual.json from the RUNNING stack. It was run once,
                       at the U3 cut (669c599a), BEFORE any lane f code change; §3 compares every Arabic bilingual
                       sanction letter against it. Never re-capture after a code change: that would bless a regression.
  --ui-fixture / --ui-restore  for frontend/e2e/hindi_docs_ui.mjs (a Hindi bilingual DRAFT; the restore retires it all).

The suite (every probe retired in a strict finally):
  0. Before: no ZZ_HI_* charges probe in force (a leftover is retired first); a Hindi-preferring deal (LARGE_CORPORATE:
     the §8 probe schedule is scoped to TERM_LOAN × LARGE_CORPORATE, the closest the when grammar allows; the suite's
     Arabic deal is MID_CORPORATE) and an Arabic one (through arabic_letter, the capture's helper); the figures of
     record; the Hindi deal's English letter as baseline.
  1. Seeds: LANGUAGE/hi (ltr, DEVANAGARI, inactive); exactly 11 hi: texts, illustrative and inactive, with the ar: / en:
     requires lists and placeholder sets; no hi:charges_schedule; DOCUMENT_LANGUAGE/hi inactive listing SANCTION_LETTER;
     no UI_TRANSLATION hi:*; the active LANGUAGE set still {ar, en}.
  2. Refusals (400 naming the record; self-approval 403): DOCUMENT_LANGUAGE/hi active while LANGUAGE/hi is not; a
     faceless script (zw, TAMIL); a direction other than the face's (zv: ltr ARABIC, then rtl DEVANAGARI);
     hi:charges_schedule; {{chargesTable}} in a hi: body; a hi: body in Latin letters; a jurisdiction on either type.
  3. Arabic unchanged: the letter and its print page equal the cut's golden; two Arabic faces, no Devanagari one.
  4. Opt-in OFF: LANGUAGE/hi active and preferred, DOCUMENT_LANGUAGE/hi inactive: English, the baseline byte for byte.
  5. Opt-in ON: two columns, the hi one lang="hi" dir="ltr" (no dir="rtl" anywhere), figures and values isolated, the
     hi labels on the facilities table, conditions verbatim, a hostile borrower escaped; direction / script pinned;
     no fallback. A LANGUAGE/hi edit to a faceless script or to rtl is 400 naming DOCUMENT_LANGUAGE/hi.
  6. Surgery: an English edit marks the hi text stale (confirm 409), a Devanagari edit clears it; the re-render keeps
     dir="ltr" on hi and dir="rtl" on the §3 Arabic document; a second person confirms; Word / Excel / CSV 409.
 6b. Pinned: a fresh Hindi draft, then DOCUMENT_LANGUAGE/hi retired and LANGUAGE/hi moved to rtl TAMIL; an English
     edit re-renders it still ltr with documentTexts.hi ltr / DEVANAGARI, and its print embeds the Devanagari faces.
  7. Print: two Devanagari faces decoding to the manifest sha256 with the Devanagari range, the [lang="hi"] rule, no
     Arabic face, the nonce CSP first with font-src data:, <html lang="en">, no remote URL, no font data stored.
  8. Charges stay English: DOCUMENT_LANGUAGE/hi listing a charges template is 400; a template that gains
     charges_schedule after activation is English only with languageNote + DOCUMENT_LANGUAGE_FALLBACK, the same
     document as with Hindi off, and confirms.
  9. Fallbacks: a retired hi: text is English only, stated; a preferred ACTIVE language with no DOCUMENT_LANGUAGE of
     its own (zw) stays silent English, the baseline byte for byte.
 10. Invariants: the figures of record byte-identical on both deals; no AI event.

Not asserted live (handoff §4): 503 PRINT_FONT_UNAVAILABLE for the Devanagari face, 502 DOCUMENT_LANGUAGE_UNREADABLE,
and the renderer's faceless-language fallback (DocGenService.documentLanguage), which the LANGUAGE-side guard (§5)
makes unreachable through the API.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must  # noqa: E402
from e2e_bilingual_documents import (  # noqa: E402
    decided_deal, normalise, normalise_print, print_text, set_preference, record, author, active, submit, refused,
    doc_shape, generate, unwrapped_digits, facilities_table_faults, conditions_list_faults, ensure_template, audit_of,
    resource, esc, _diff, DECISION_CONDITIONS, MAKER, CHECKER, MANIFEST,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN_AR = os.path.join(ROOT, "scripts", "fixtures", "docgen_golden_ar_bilingual.json")


def arabic_shape(letter):
    """The parts of an Arabic bilingual letter the golden pins."""
    return {"html": letter.get("html"), "clauses": letter.get("clauses"), "clauseOrder": letter.get("clauseOrder"),
            "title": letter.get("title"), "languages": letter.get("languages"),
            "variables": {"documentTexts": (letter.get("variables") or {}).get("documentTexts")}}


def arabic_letter(tag):
    """ONE helper for the capture and the §3 comparison: an ar-preferring counterparty's decided deal, its sanction
    letter (DOCUMENT_LANGUAGE/ar must be ACTIVE — the caller's business) and its print page, normalised with the same
    name / reference lists in the same order. Returns (normalised {document, print}, raw letter, cp, ref)."""
    cp, ref = decided_deal(tag)
    set_preference(cp, "ar")
    letter = must(*call("POST", f"/decision/api/decisions/{ref}/sanction-letter", actor="cad.officer"),
                  "Arabic sanction letter")
    st, page = print_text(f"/decision/api/docs/{letter['id']}/print")
    must(st, page, "print the Arabic sanction letter")
    names = [cp["legalName"]]
    refs = [ref, cp.get("reference")] + [f.get("reference") for f in
                                         (letter.get("variables") or {}).get("facilities") or []]
    out = normalise({"document": arabic_shape(letter), "print": normalise_print(page)}, names,
                    [r for r in refs if r])
    return out, letter, cp, ref


def activate_document_language_ar():
    """DOCUMENT_LANGUAGE/ar ACTIVE from its shipped payload; returns the shipped payload (for the restore)."""
    cur = record("DOCUMENT_LANGUAGE", "ar")
    if not cur:
        raise H.Abort("DOCUMENT_LANGUAGE/ar is not seeded")
    shipped = dict(cur["payload"], active=False)
    if cur["payload"].get("active") is not True:
        author("DOCUMENT_LANGUAGE", "ar", dict(shipped, active=True))
    return shipped


def restore_document_language_ar(shipped):
    cur = record("DOCUMENT_LANGUAGE", "ar")
    if cur and cur["payload"] != shipped:
        author("DOCUMENT_LANGUAGE", "ar", shipped)
    cur = record("DOCUMENT_LANGUAGE", "ar")
    check("restore: DOCUMENT_LANGUAGE/ar is back to its shipped (inactive) payload",
          bool(cur) and cur["payload"] == shipped, cur)


def capture_ar():
    shipped = activate_document_language_ar()
    try:
        out, letter, _, _ = arabic_letter("Arabic Golden")
    finally:
        restore_document_language_ar(shipped)
    if not check("the captured letter is bilingual [en, ar]", letter.get("languages") == ["en", "ar"],
                 letter.get("languageNote")):
        raise H.Abort("the Arabic letter is not bilingual: nothing written")
    with open(GOLDEN_AR, "w", encoding="utf-8") as f:
        json.dump(dict({"_about": "The Arabic bilingual SANCTION_LETTER and its print page at the U3 cut (669c599a), "
                                  "captured before any U3 lane f code change by "
                                  "`python3 scripts/e2e_hindi_documents.py --capture-golden-ar` on a fresh "
                                  "HELIX_DATA_DIR; names, references, the print nonce and time normalised. Never "
                                  "re-captured after a code change."}, **out),
                  f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    print(f"wrote {GOLDEN_AR}")




# ====================================================================================== the suite

import base64  # noqa: E402
import hashlib  # noqa: E402
import re  # noqa: E402
from _knowledge_harness import msg  # noqa: E402

HI_COL = re.compile(r'<div lang="hi" dir="ltr">(.*?)</div></div>', re.S)
EN_COL = re.compile(r'<div lang="en" dir="ltr">(.*?)</div><div lang="hi"', re.S)
DEVANAGARI_RANGE = ("U+0900-097F, U+1CD0-1CF9, U+200C-200D, U+20A8, U+20B9, U+20F0, U+25CC, U+A830-A839, "
                    "U+A8E0-A8FF, U+11B00-11B09")
HI_SEGMENT = "LARGE_CORPORATE"
SHIPPED_LANGUAGE_HI = {"label": "Hindi", "nativeLabel": "हिन्दी", "direction": "ltr", "script": "DEVANAGARI",
                       "default": False, "active": False}
PH = re.compile(r"\{\{(\w+)\}\}")
CHARGE_TEMPLATE, LATE_TEMPLATE = "ZZ_HI_CHARGES", "ZZ_HI_CHARGES_LATE"
SCHED, TAX = "CHARGE_SCHEDULE", "TAX_RATE"
SCHED_KEY, TAX_KEY = "ZZ_HI_FEE", "ZZ_HI_TAX"


def hi_deal(tag):
    """A decided deal of a LARGE_CORPORATE counterparty (the §8 charges probe is scoped to that segment)."""
    cp = H.make_cp(tag, "rm.user", segment=HI_SEGMENT)
    ref = H.make_deal(cp, amount=80_000_000, tenor=60)
    H.route_and_decide(ref, "CONDITIONAL_APPROVE", "Strong coverage; standard conditions.", list(DECISION_CONDITIONS))
    return cp, ref


def letter(ref, label):
    return must(*call("POST", f"/decision/api/decisions/{ref}/sanction-letter", actor="cad.officer"), label)


def shape_of(variants):
    return [(list(v.get("requires") or []), sorted(set(PH.findall(v.get("body") or "")))) for v in variants or []]


def fallbacks(ref):
    return len(audit_of("decision", "Application", ref, "DOCUMENT_LANGUAGE_FALLBACK"))


def set_record(type_, key, payload):
    """Author a record only when its live payload differs (re-runs add no version)."""
    cur = record(type_, key)
    if not cur or cur.get("payload") != payload:
        author(type_, key, payload)


def section_seeds():
    print("== 1. The Hindi seeds: inactive, illustrative, complete ==")
    lang = record("LANGUAGE", "hi")
    check("LANGUAGE/hi is seeded exactly: ltr, DEVANAGARI, not the default, inactive",
          bool(lang) and lang["payload"] == SHIPPED_LANGUAGE_HI, lang)
    hi, ar, en = resource("doc-clause-text-hi.json"), resource("doc-clause-text-ar.json"), resource("doc-clause-text-en.json")
    live = {r["recordKey"]: r for r in active("DOC_CLAUSE_TEXT")}
    hi_keys = sorted(k for k in live if k.startswith("hi:"))
    check("exactly 11 hi: clause texts are seeded, one per SANCTION_LETTER clause (none silently dropped)",
          hi_keys == sorted(f"hi:{k}" for k in ar) and len(hi_keys) == 11, hi_keys)
    check("every hi: text is illustrative and inactive, and holds the shipped resource's payload verbatim",
          all(live[f"hi:{k}"]["payload"] == hi[k] and hi[k].get("illustrative") is True and hi[k].get("active") is False
              for k in hi if f"hi:{k}" in live), "")
    bad = [k for k in ar if f"hi:{k}" in live
           and not (shape_of(live[f"hi:{k}"]["payload"].get("variants")) == shape_of(ar[k]["variants"])
                    and [r for r, _ in shape_of(en[k]["variants"])] == [r for r, _ in shape_of(ar[k]["variants"])])]
    check("each hi: text has its ar: counterpart's requires lists and placeholder sets, variant by variant (and the en: "
          "requires lists)", not bad, bad)
    check("there is no hi:charges_schedule", "hi:charges_schedule" not in live, "")
    dl = record("DOCUMENT_LANGUAGE", "hi")
    check("DOCUMENT_LANGUAGE/hi is seeded inactive and illustrative, listing SANCTION_LETTER only",
          bool(dl) and dl["payload"].get("active") is False and dl["payload"].get("illustrative") is True
          and list((dl["payload"].get("templates") or {})) == ["SANCTION_LETTER"], dl)
    ui = [r["recordKey"] for r in active("UI_TRANSLATION") if str(r.get("recordKey", "")).startswith("hi:")]
    check("no UI_TRANSLATION hi:* is seeded", not ui, ui)
    langs = sorted(r["recordKey"] for r in active("LANGUAGE") if (r.get("payload") or {}).get("active") is True)
    check("the active LANGUAGE set is still {ar, en}", langs == ["ar", "en"], langs)
    # The shipped payload is inactive whatever the live record says (a killed UI run may have left it on).
    return dict(dl["payload"], active=False) if dl else {}, hi


def section_refusals(dl_hi, hi):
    print("== 2. Refusals: the face rule, charges English only, global only ==")
    d, t = "DOCUMENT_LANGUAGE", "DOC_CLAUSE_TEXT"
    refused("DOCUMENT_LANGUAGE/hi active while LANGUAGE/hi is inactive", d, "hi", dict(dl_hi, active=True),
            "not an active")
    latin = {"labels": {k: "Probe" for k in (dl_hi.get("labels") or {})},
             "templates": {"SANCTION_LETTER": {"title": "Probe letter"}}}
    author("LANGUAGE", "zw", {"label": "Probe W", "nativeLabel": "Probe W", "direction": "ltr", "script": "TAMIL",
                              "default": False, "active": True})
    refused("an ACTIVE language whose script has no bundled print face (zw, TAMIL)", d, "zw",
            dict(dl_hi, language="zw", **latin), "no bundled print face")
    author("LANGUAGE", "zv", {"label": "Probe V", "nativeLabel": "Probe V", "direction": "ltr", "script": "ARABIC",
                              "default": False, "active": True})
    refused("an ACTIVE Arabic-script language recorded left to right (zv)", d, "zv",
            dict(dl_hi, language="zv", **latin), "is recorded as ltr")
    author("LANGUAGE", "zv", {"label": "Probe V", "nativeLabel": "Probe V", "direction": "rtl", "script": "DEVANAGARI",
                              "default": False, "active": True})
    refused("an ACTIVE Devanagari-script language recorded right to left (zv)", d, "zv",
            dict(dl_hi, language="zv", **latin), "is recorded as rtl")
    retire_language("zv")
    charges = {"language": "hi", "clauseKey": "charges_schedule", "title": "शुल्क अनुसूची",
               "variants": [{"requires": [], "body": "{{chargesTable}}"}], "illustrative": True, "active": False}
    refused("a hi:charges_schedule", t, "hi:charges_schedule", charges, "English only")
    fees = hi["fees_summary"]
    refused("{{chargesTable}} in a hi: body", t, "hi:fees_summary",
            dict(fees, variants=[{"requires": [], "body": "शुल्क {{chargesTable}}"}]), "only in the record en:charges_schedule")
    refused("a hi: body in Latin letters", t, "hi:fees_summary",
            dict(fees, variants=[{"requires": [], "body": "Fees as per the schedule."}]),
            "not written in the DEVANAGARI script")
    refused("a hi: record for one jurisdiction", t, "hi:fees_summary", fees, "no jurisdiction", jurisdiction="IN-RBI")
    refused("DOCUMENT_LANGUAGE/hi for one jurisdiction", d, "hi", dl_hi, "no jurisdiction", jurisdiction="IN-RBI")
    st, rec = submit(t, "hi:fees_summary", dict(fees))
    if check("a well-formed hi: text is accepted for approval", st == 200 and isinstance(rec, dict), (st, msg(rec))):
        st2, b = call("POST", f"/config/api/masters/records/{rec['id']}/approve", actor=MAKER)
        check("DOC_CLAUSE_TEXT hi: the maker approving their own record is 403", st2 == 403, (st2, msg(b)[:200]))
        call("POST", f"/config/api/masters/records/{rec['id']}/reject", {"reason": "test record"}, actor=CHECKER)


def retire_language(code):
    z = record("LANGUAGE", code)
    if z and z["payload"].get("active") is not False:
        author("LANGUAGE", code, dict(z["payload"], active=False))
    z = record("LANGUAGE", code)
    check(f"restore: the probe language {code} is retired", not z or z["payload"].get("active") is False, z)


def section_arabic(ar_out, ar_raw):
    print("== 3. Arabic bilingual documents are byte-identical to the cut ==")
    with open(GOLDEN_AR, encoding="utf-8") as f:
        golden = json.load(f)
    for field in ("html", "clauses", "clauseOrder", "title", "languages", "variables"):
        g, d = golden["document"].get(field), ar_out["document"].get(field)
        check(f"Arabic letter: {field} is byte-identical to the cut", g == d, _diff(g, d))
    dt = ((ar_raw.get("variables") or {}).get("documentTexts") or {}).get("ar") or {}
    check("Arabic letter: documentTexts.ar carries no direction / script key (the legacy pair is not stored)",
          "direction" not in dt and "script" not in dt, sorted(dt))
    check("Arabic print page is the cut's, apart from its nonce and timestamp", golden["print"] == ar_out["print"],
          _diff(golden["print"], ar_out["print"]))
    page = ar_out["print"]
    with open(MANIFEST, encoding="utf-8") as f:
        sha = {e["file"]: e["sha256"] for e in json.load(f)["files"]}
    faces = re.findall(r"@font-face\{font-family:'IBM Plex Sans Arabic';font-weight:(\d+);[^}]*?base64,([A-Za-z0-9+/=]+)\)",
                       page)
    got = {w: hashlib.sha256(base64.b64decode(b)).hexdigest() for w, b in faces}
    check("Arabic print: exactly two Arabic faces, each the manifest's sha256",
          got == {"400": sha["ibm-plex-sans-arabic-arabic-400-normal.woff2"],
                  "700": sha["ibm-plex-sans-arabic-arabic-700-normal.woff2"]} and len(faces) == 2, sorted(got))
    check("Arabic print: the [lang=\"ar\"] rule, and no Devanagari face",
          '[lang="ar"]{font-family:\'IBM Plex Sans Arabic\'' in page and "Devanagari" not in page, "")
    n = len(ar_raw.get("clauseOrder") or [])
    html = ar_raw.get("html") or ""
    check("Arabic columns are lang=\"ar\" dir=\"rtl\", one per block", html.count('<div lang="ar" dir="rtl">') == n + 3,
          (html.count('<div lang="ar" dir="rtl">'), n))


def section_opt_in(cp_hi, ref_hi, baseline, hi, dl_hi):
    print("== 4. Opt-in OFF: LANGUAGE/hi active and preferred, DOCUMENT_LANGUAGE/hi inactive ==")
    author("LANGUAGE", "hi", dict(SHIPPED_LANGUAGE_HI, active=True))
    set_preference(cp_hi, "hi")
    off = letter(ref_hi, "letter (Hindi off)")
    check("opt-in OFF: no languages / languageNote key", "languages" not in off and "languageNote" not in off, sorted(off))
    check("opt-in OFF: the letter is the same deal's English letter byte for byte", doc_shape(off) == baseline,
          _diff(baseline, doc_shape(off)))

    print("== 5. Opt-in ON: the Hindi bilingual sanction letter ==")
    for k, p in hi.items():
        author("DOC_CLAUSE_TEXT", f"hi:{k}", dict(p, active=True))
    author("DOCUMENT_LANGUAGE", "hi", dict(dl_hi, active=True))
    fb0 = fallbacks(ref_hi)
    on = letter(ref_hi, "letter (Hindi on)")
    html = on.get("html") or ""
    n = len(on.get("clauseOrder") or [])
    check("the document carries languages [en, hi] and no languageNote",
          on.get("languages") == ["en", "hi"] and "languageNote" not in on, (on.get("languages"), on.get("languageNote")))
    cols = HI_COL.findall(html)
    check("every block pairs <div lang=\"en\" dir=\"ltr\"> with <div lang=\"hi\" dir=\"ltr\"> (title, meta, each clause, "
          "footer)", len(cols) == n + 3 and html.count('<div lang="en" dir="ltr">') == n + 3, (len(cols), n))
    check("dir=\"rtl\" appears nowhere in the Hindi document", 'dir="rtl"' not in html, "")
    stray = [c for c in cols if unwrapped_digits(c)]
    check("in the Hindi column every figure sits in a <bdi> (none outside)", not stray,
          [unwrapped_digits(c) for c in stray][:3])
    check("figures are Western digits in <bdi dir=\"ltr\">", '<bdi dir="ltr">80,000,000</bdi>' in html
          and not re.search(r"[\u0966-\u096F]", html), "")
    rows, variables = on.get("clauses") or {}, on.get("variables") or {}
    ok = all((((rows.get(k) or {}).get("texts") or {}).get("hi") or {}).get("title") == hi[k]["title"]
             for k in on.get("clauseOrder") or [])
    check("each clause row's texts.hi carries the hi: record's title", ok, "")
    fac = (((rows.get("approved_facilities") or {}).get("texts") or {}).get("hi") or {}).get("body")
    cps = (((rows.get("conditions_precedent") or {}).get("texts") or {}).get("hi") or {}).get("body")
    faults = facilities_table_faults(fac, hi["approved_facilities"]["labels"], variables.get("facilities"))
    check("the Hindi facilities table: the hi: labels head it, each reference / type in <bdi>, each amount in "
          "<bdi dir=\"ltr\">", not faults and any(fac in c for c in cols), faults[:4])
    faults = conditions_list_faults(cps, variables.get("conditions"), DECISION_CONDITIONS)
    check("the Hindi conditions precedent quote each condition of the decision verbatim, in <bdi>",
          not faults and any(cps in c for c in cols), faults[:4])
    dt = (variables.get("documentTexts") or {}).get("hi") or {}
    check("documentTexts.hi pins direction ltr and script DEVANAGARI",
          dt.get("direction") == "ltr" and dt.get("script") == "DEVANAGARI", dt)
    check("no DOCUMENT_LANGUAGE_FALLBACK is stamped for the Hindi letter", fallbacks(ref_hi) == fb0, (fb0, fallbacks(ref_hi)))
    hostile = "Acme <img src=x onerror=alert(1)>&\"'"
    hh = (must(*generate(ref_hi, "SANCTION_LETTER", {"borrower": hostile}), "hostile bilingual").get("html") or "")
    check("a hostile borrower is escaped in both columns (no <img)", "<img" not in hh
          and any("&lt;img" in c for c in HI_COL.findall(hh)) and "&lt;img" in "".join(EN_COL.findall(hh)), "")
    # Item 2b: the LANGUAGE side of the face rule, while DOCUMENT_LANGUAGE/hi is active.
    live = dict(SHIPPED_LANGUAGE_HI, active=True)
    for label, change, needle in (("a faceless script (TAMIL)", {"script": "TAMIL"}, "no bundled print face"),
                                  ("right to left", {"direction": "rtl"}, "is recorded as rtl"),
                                  ("retired and right to left (review fix: a retirement is no way round)",
                                   {"active": False, "direction": "rtl"}, "is recorded as rtl")):
        st, b = submit("LANGUAGE", "hi", dict(live, **change))
        check(f"LANGUAGE/hi edited to {label} is 400 naming DOCUMENT_LANGUAGE/hi",
              st == 400 and "LANGUAGE 'hi'" in msg(b) and "DOCUMENT_LANGUAGE/hi is active" in msg(b) and needle in msg(b),
              (st, msg(b)[:300]))
        if st == 200 and isinstance(b, dict) and b.get("id"):
            call("POST", f"/config/api/masters/records/{b['id']}/reject", {"reason": "test record"}, actor=CHECKER)
    cur = record("LANGUAGE", "hi")
    check("LANGUAGE/hi is unchanged after the refused edits", bool(cur) and cur["payload"] == live, cur)
    return on


def section_surgery(on, ar_raw):
    print("== 6. Clause surgery and confirm on a Hindi bilingual document ==")
    did = on["id"]
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit",
                   {"text": "The Lender is pleased to sanction the facilities."}, actor="cad.officer"), "en edit")
    t = (d["clauses"]["sanction_summary"].get("texts") or {}).get("hi") or {}
    check("an English edit marks its Hindi counterpart stale", t.get("stale") is True, t)
    st, b = call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "ok"}, actor="credit.officer")
    check("a stale counterpart: confirm is 409 BILINGUAL_TEXT_INCOMPLETE naming sanction_summary",
          st == 409 and "BILINGUAL_TEXT_INCOMPLETE" in msg(b) and "sanction_summary" in msg(b), (st, msg(b)[:300]))
    d = must(*call("POST", f"/decision/api/docs/{did}/clauses/sanction_summary/edit",
                   {"text": "ऋणदाता को सुविधाएँ स्वीकृत करते हुए प्रसन्नता है।", "language": "hi"}, actor="cad.officer"),
             "hi edit")
    t = (d["clauses"]["sanction_summary"].get("texts") or {}).get("hi") or {}
    check("a Devanagari edit clears the stale flag", t.get("stale") is False and str(t.get("source")).endswith(" · edited"), t)
    html = d.get("html") or ""
    check("the re-rendered Hindi document keeps dir=\"ltr\" on its hi column (pinned) and no dir=\"rtl\"",
          '<div lang="hi" dir="ltr">' in html and 'dir="rtl"' not in html, "")
    a = must(*call("POST", f"/decision/api/docs/{ar_raw['id']}/clauses/validity/edit",
                   {"text": "This sanction is valid for 45 days from the date of this letter."}, actor="cad.officer"),
             "edit the Arabic document")
    ah = a.get("html") or ""
    check("the §3 Arabic document, re-rendered by an edit, keeps dir=\"rtl\" (the absent value reads rtl)",
          '<div lang="ar" dir="rtl">' in ah and 'lang="ar" dir="ltr"' not in ah, "")
    cf = must(*call("POST", f"/decision/api/docs/{did}/confirm", {"comment": "both columns reviewed"},
                    actor="credit.officer"), "confirm")
    check("a person other than the generator confirms the Hindi document", cf.get("status") == "CONFIRMED", cf.get("status"))
    for fmt in ("rtf", "xlsx", "csv"):
        st, body = print_text(f"/decision/api/docs/{did}/print?format={fmt}")
        check(f"{fmt} of a Hindi bilingual document is 409 BILINGUAL_FORMAT_NOT_SUPPORTED",
              st == 409 and "BILINGUAL_FORMAT_NOT_SUPPORTED" in body, (st, body[:200]))
    return cf


def section_pinned(ref_hi, dl_hi):
    """§6b: the direction and script are read from the DOCUMENT, never the LANGUAGE master. A Hindi draft is
    generated, then the master is moved (DOCUMENT_LANGUAGE/hi retired, so 2b allows LANGUAGE/hi to rtl TAMIL); an
    English clause edit re-renders the draft and its print still embeds the Devanagari face."""
    print("== 6b. The pinned direction and script survive a moved LANGUAGE record ==")
    d2 = letter(ref_hi, "a fresh Hindi draft (§6b)")
    check("§6b: the fresh draft is bilingual [en, hi]", d2.get("languages") == ["en", "hi"], d2.get("languageNote"))
    try:
        author("DOCUMENT_LANGUAGE", "hi", dict(dl_hi, active=False))
        st, b = submit("LANGUAGE", "hi", dict(SHIPPED_LANGUAGE_HI, active=True, direction="rtl", script="TAMIL"))
        ok = st == 200 and isinstance(b, dict) and b.get("id")
        if ok:
            st, b = call("POST", f"/config/api/masters/records/{b['id']}/approve", {}, actor=CHECKER)
        cur = record("LANGUAGE", "hi")
        check("§6b: with no ACTIVE DOCUMENT_LANGUAGE/hi, LANGUAGE/hi may move to rtl TAMIL (2b guards an active one only)",
              bool(cur) and cur["payload"].get("direction") == "rtl" and cur["payload"].get("script") == "TAMIL",
              (st, msg(b)[:200] if not isinstance(b, dict) else b.get("status")))
        e = must(*call("POST", f"/decision/api/docs/{d2['id']}/clauses/sanction_summary/edit",
                       {"text": "The Lender is pleased to sanction the facilities set out below."}, actor="cad.officer"),
                 "§6b English edit (re-render)")
        html = e.get("html") or ""
        check("§6b: the re-rendered draft keeps <div lang=\"hi\" dir=\"ltr\"> and no dir=\"rtl\" (pinned, not the master)",
              '<div lang="hi" dir="ltr">' in html and 'dir="rtl"' not in html, "")
        texts = ((e.get("variables") or {}).get("documentTexts") or {}).get("hi") or {}
        check("§6b: variables.documentTexts.hi still pins ltr / DEVANAGARI",
              texts.get("direction") == "ltr" and texts.get("script") == "DEVANAGARI",
              {k: texts.get(k) for k in ("direction", "script")})
        st, page = print_text(f"/decision/api/docs/{d2['id']}/print")
        with open(MANIFEST, encoding="utf-8") as f:
            sha = {x["file"]: x["sha256"] for x in json.load(f)["files"]}
        faces = re.findall(r"@font-face\{font-family:'IBM Plex Sans Devanagari';font-weight:(400|700);[^}]*?"
                           r"base64,([A-Za-z0-9+/=]+)\)", page)
        got = {w: hashlib.sha256(base64.b64decode(x)).hexdigest() for w, x in faces}
        check("§6b: its print is 200 with the two Devanagari faces of the manifest (the pinned script, not TAMIL)",
              st == 200 and got == {"400": sha["ibm-plex-sans-devanagari-devanagari-400-normal.woff2"],
                                    "700": sha["ibm-plex-sans-devanagari-devanagari-700-normal.woff2"]}
              and page.count("@font-face") == 2, (st, sorted(got), page[:160] if st != 200 else ""))
    finally:
        # LANGUAGE first: DOCUMENT_LANGUAGE/hi cannot be re-activated while LANGUAGE/hi is rtl TAMIL (the face rule).
        set_record("LANGUAGE", "hi", dict(SHIPPED_LANGUAGE_HI, active=True))
        set_record("DOCUMENT_LANGUAGE", "hi", dict(dl_hi, active=True))
    check("§6b: LANGUAGE/hi and DOCUMENT_LANGUAGE/hi are back on (ltr DEVANAGARI)",
          record("LANGUAGE", "hi")["payload"] == dict(SHIPPED_LANGUAGE_HI, active=True)
          and record("DOCUMENT_LANGUAGE", "hi")["payload"].get("active") is True, "")


def fallback_detail(ref, label, missing):
    """The newest DOCUMENT_LANGUAGE_FALLBACK's detail is the cut's shape: `reason` is added only on the faceless path."""
    evs = audit_of("decision", "Application", ref, "DOCUMENT_LANGUAGE_FALLBACK")
    ev = max(evs, key=lambda x: x.get("id") or 0) if evs else {}
    det = ev.get("detail") or {}
    check(f"{label}: the fallback detail is exactly documentId / language / missingClauses / templateKey (no reason)",
          sorted(det) == ["documentId", "language", "missingClauses", "templateKey"], sorted(det))
    check(f"{label}: ...language hi, missingClauses {missing}",
          det.get("language") == "hi" and det.get("missingClauses") == missing, det)


def section_print(doc):
    print("== 7. Print: the Devanagari face under the CSP ==")
    st, page = print_text(f"/decision/api/docs/{doc['id']}/print")
    check("the Hindi bilingual print is 200", st == 200, (st, page[:200]))
    head = page.split("<head>", 1)[1] if "<head>" in page else ""
    check("the CSP is the FIRST head element", head.startswith('<meta http-equiv="Content-Security-Policy"'), head[:80])
    csp = re.search(r'Content-Security-Policy" content="([^"]*)"', page)
    check("the CSP carries font-src data:", bool(csp) and " font-src data:;" in csp.group(1), csp and csp.group(1))
    with open(MANIFEST, encoding="utf-8") as f:
        sha = {e["file"]: e["sha256"] for e in json.load(f)["files"]}
    faces = re.findall(r"@font-face\{font-family:'IBM Plex Sans Devanagari';font-weight:(400|700);font-style:normal;"
                       r"src:url\(data:font/woff2;base64,([A-Za-z0-9+/=]+)\) format\('woff2'\);unicode-range:([^}]*)\}",
                       page)
    got = {w: hashlib.sha256(base64.b64decode(b)).hexdigest() for w, b, _ in faces}
    check("exactly two Devanagari faces (400, 700), each decoding to the manifest's sha256",
          len(faces) == 2 and got == {"400": sha["ibm-plex-sans-devanagari-devanagari-400-normal.woff2"],
                                      "700": sha["ibm-plex-sans-devanagari-devanagari-700-normal.woff2"]}, sorted(got))
    check("each face's unicode-range is the Devanagari one", faces and all(r == DEVANAGARI_RANGE for _, _, r in faces),
          [r for _, _, r in faces])
    check("the [lang=\"hi\"] rule sets the Devanagari family, and there is no Arabic face",
          '[lang="hi"]{font-family:\'IBM Plex Sans Devanagari\'' in page and "IBM Plex Sans Arabic" not in page, "")
    check("<html lang=\"en\"> stays", '<html lang="en">' in page, "")
    stripped = re.sub(r"url\(data:[^)]*\)", "", page)
    check("no url(http or remote URL in the page", "url(http" not in page and not re.search(r"https?:|//", stripped), "")
    check("the stored html holds no font data", "@font-face" not in (doc.get("html") or "")
          and "font/woff2" not in (doc.get("html") or ""), "")


def section_charges(ref_hi, dl_hi):
    print("== 8. A charges document stays English only ==")
    set_record(TAX, TAX_KEY, {"label": "Probe tax (Hindi suite)", "rate": 0.18, "illustrative": True})
    set_record(SCHED, SCHED_KEY, {"label": "Probe fee (Hindi suite)", "basis": "FLAT", "frequency": "ONE_TIME",
                                  "currency": "INR", "amount": 1000, "taxCode": TAX_KEY, "illustrative": True,
                                  "when": {"facilityTypes": ["TERM_LOAN"], "segments": [HI_SEGMENT]}})
    ensure_template(CHARGE_TEMPLATE, {"format": "PDF", "clauses": ["sanction_summary", "charges_schedule", "acceptance"],
                                      "illustrative": True})
    refused("active listing a template that names charges_schedule", "DOCUMENT_LANGUAGE", "hi",
            dict(dl_hi, active=True, templates=dict(dl_hi["templates"], **{CHARGE_TEMPLATE: {"title": "शुल्क पत्र"}})),
            "cannot be active while these clauses have no active hi:")
    ensure_template(LATE_TEMPLATE, {"format": "PDF", "clauses": ["sanction_summary", "acceptance"], "illustrative": True})
    late = dict(dl_hi, active=True, templates=dict(dl_hi["templates"], **{LATE_TEMPLATE: {"title": "शुल्क पत्र"}}))
    author("DOCUMENT_LANGUAGE", "hi", late)
    ensure_template(LATE_TEMPLATE, {"format": "PDF", "clauses": ["sanction_summary", "charges_schedule", "acceptance"],
                                    "illustrative": True})
    fb0 = fallbacks(ref_hi)
    g = must(*generate(ref_hi, LATE_TEMPLATE), "generate the late charges template (Hindi on)")
    check("the late charges template is English only (no languages key)", "languages" not in g, g.get("languages"))
    note = str(g.get("languageNote"))
    check("languageNote names hi and charges_schedule", "hi" in note and "charges_schedule" in note, note)
    check("DOCUMENT_LANGUAGE_FALLBACK is stamped", fallbacks(ref_hi) == fb0 + 1, (fb0, fallbacks(ref_hi)))
    fallback_detail(ref_hi, "§8 charges fallback", ["charges_schedule"])
    check("chargesFingerprint is set", bool(g.get("chargesFingerprint")), sorted(g))
    author("DOCUMENT_LANGUAGE", "hi", dict(late, active=False))
    off = must(*generate(ref_hi, LATE_TEMPLATE), "generate the late charges template (Hindi off)")
    check("it is the same document as with Hindi off (html / clauses / order / title); only languageNote differs",
          doc_shape(g) == doc_shape(off) and "languageNote" not in off, _diff(doc_shape(off), doc_shape(g)))
    cf = must(*call("POST", f"/decision/api/docs/{g['id']}/confirm", {"comment": "charges reviewed"},
                    actor="credit.officer"), "confirm the charges document")
    check("the charges document confirms (its charges unchanged)", cf.get("status") == "CONFIRMED", cf.get("status"))
    author("DOCUMENT_LANGUAGE", "hi", dict(dl_hi, active=True))


def section_fallbacks(cp_hi, ref_hi, baseline, hi):
    print("== 9. Fallbacks ==")
    fb0 = fallbacks(ref_hi)
    author("DOC_CLAUSE_TEXT", "hi:validity", dict(hi["validity"], active=False))
    try:
        fb = letter(ref_hi, "letter (a hi: text retired)")
        check("a retired hi: text: English only (no languages)", "languages" not in fb
              and doc_shape(fb) == baseline, sorted(fb))
        check("languageNote names hi and the clause", "hi" in str(fb.get("languageNote"))
              and "validity" in str(fb.get("languageNote")), fb.get("languageNote"))
        check("DOCUMENT_LANGUAGE_FALLBACK is stamped", fallbacks(ref_hi) == fb0 + 1, (fb0, fallbacks(ref_hi)))
        fallback_detail(ref_hi, "§9a missing-clause fallback", ["validity"])
    finally:
        author("DOC_CLAUSE_TEXT", "hi:validity", dict(hi["validity"], active=True))
    set_preference(cp_hi, "zw")
    try:
        fb0 = fallbacks(ref_hi)
        z = letter(ref_hi, "letter (preferring zw)")
        check("a preferred language with no DOCUMENT_LANGUAGE of its own stays silent English: no languages / "
              "languageNote key", "languages" not in z and "languageNote" not in z, sorted(z))
        check("...no DOCUMENT_LANGUAGE_FALLBACK, and the baseline byte for byte",
              fallbacks(ref_hi) == fb0 and doc_shape(z) == baseline, _diff(baseline, doc_shape(z)))
    finally:
        set_preference(cp_hi, "hi")


def restore(cp_hi, dl_hi, hi, ar_shipped):
    print("== restore (in reverse) ==")
    steps = [
        ("the Hindi deal's preference names no language", lambda: cp_hi and set_preference(cp_hi, None)),
        ("DOCUMENT_LANGUAGE/hi is back to its shipped payload", lambda: dl_hi and set_record("DOCUMENT_LANGUAGE", "hi", dl_hi)),
        ("the 11 hi: texts are back to their shipped (inactive) payloads",
         lambda: [set_record("DOC_CLAUSE_TEXT", f"hi:{k}", p) for k, p in (hi or {}).items()]),
        ("LANGUAGE/hi is back to its shipped (inactive) payload", lambda: set_record("LANGUAGE", "hi", SHIPPED_LANGUAGE_HI)),
        ("the probe language zw is retired", lambda: retire_language("zw")),
        ("the probe language zv is retired", lambda: retire_language("zv")),
        ("the ZZ_HI_* charges records are retired", retire_charges),
        ("DOCUMENT_LANGUAGE/ar is back to shipped", lambda: ar_shipped and restore_document_language_ar(ar_shipped)),
    ]
    for label, fn in steps:
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 — every later step still runs
            check(f"restore: {label}", False, f"{type(e).__name__}: {e}")
    langs = sorted(r["recordKey"] for r in active("LANGUAGE") if (r.get("payload") or {}).get("active") is True)
    check("restore: the active LANGUAGE set is {ar, en}", langs == ["ar", "en"], langs)
    dl = record("DOCUMENT_LANGUAGE", "hi")
    check("restore: DOCUMENT_LANGUAGE/hi is inactive", not dl or dl["payload"].get("active") is False, dl)


def retire_charges():
    for t, k in ((SCHED, SCHED_KEY), (TAX, TAX_KEY)):
        r = record(t, k)
        if r and (r.get("payload") or {}).get("active") is not False:
            author(t, k, dict(r["payload"], active=False))


def run(_provider):
    cp_hi = dl_hi = hi = ar_shipped = None
    try:
        print("== 0. Before ==")
        retire_charges()  # a leftover from a killed run is cleared here, before §8 relies on it
        for t, k in ((SCHED, SCHED_KEY), (TAX, TAX_KEY)):
            r = record(t, k)
            check(f"§0: no probe {t}/{k} is in force", not r or (r.get("payload") or {}).get("active") is False, r)
        cp_hi, ref_hi = hi_deal("Hindi Letter")
        baseline = doc_shape(letter(ref_hi, "letter (baseline)"))
        ar_shipped = activate_document_language_ar()
        try:
            ar_out, ar_raw, _, ref_ar = arabic_letter("Arabic Compare")
        finally:
            restore_document_language_ar(ar_shipped)
        before = {ref_hi: H.figures_of_record(ref_hi), ref_ar: H.figures_of_record(ref_ar)}
        dl_hi, hi = section_seeds()
        if not dl_hi:
            raise H.Abort("DOCUMENT_LANGUAGE/hi is not seeded")
        section_refusals(dl_hi, hi)
        section_arabic(ar_out, ar_raw)
        on = section_opt_in(cp_hi, ref_hi, baseline, hi, dl_hi)
        confirmed = section_surgery(on, ar_raw)
        section_pinned(ref_hi, dl_hi)
        section_print(confirmed)
        section_charges(ref_hi, dl_hi)
        section_fallbacks(cp_hi, ref_hi, baseline, hi)
        print("== 10. Invariants ==")
        for ref, fig in before.items():
            after = H.figures_of_record(ref)
            check(f"{ref}: the figures and decisions of record are byte-identical", fig == after,
                  [k for k in fig if fig[k] != after.get(k)])
            ai = [e for e in audit_of("decision", "Application", ref) if e.get("actorType") == "AI"]
            check(f"{ref}: no AI event on the deal", not ai, ai[:2])
    finally:
        restore(cp_hi, dl_hi, hi, ar_shipped)


def ui_fixture(_provider):
    """For frontend/e2e/hindi_docs_ui.mjs: a Hindi bilingual DRAFT. Leaves Hindi ACTIVE: the caller runs --ui-restore
    in its finally; a step that fails restores here first."""
    hi = resource("doc-clause-text-hi.json")
    dl_hi = dict(record("DOCUMENT_LANGUAGE", "hi")["payload"], active=False)
    cp, ref = hi_deal("Hindi Screen")
    try:
        author("LANGUAGE", "hi", dict(SHIPPED_LANGUAGE_HI, active=True))
        set_preference(cp, "hi")
        for k, p in hi.items():
            set_record("DOC_CLAUSE_TEXT", f"hi:{k}", dict(p, active=True))
        set_record("DOCUMENT_LANGUAGE", "hi", dict(dl_hi, active=True))
        doc = letter(ref, "letter")
        if not check("ui fixture: the letter is bilingual [en, hi]", doc.get("languages") == ["en", "hi"],
                     doc.get("languageNote")):
            raise H.Abort("ui fixture: the letter is not bilingual")
    except BaseException:
        restore(cp, dl_hi, hi, None)
        raise
    print("UI_FIXTURE " + json.dumps({"ref": ref, "docId": doc["id"], "title": doc.get("title"),
                                      "cpRef": cp.get("reference")}))


def ui_restore(_provider):
    cp_ref = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--cp=")), None)
    hi = resource("doc-clause-text-hi.json")
    dl = record("DOCUMENT_LANGUAGE", "hi")
    restore({"reference": cp_ref} if cp_ref else None, dict(dl["payload"], active=False) if dl else None, hi, None)


if __name__ == "__main__":
    if "--capture-golden-ar" in sys.argv:
        H.main_with("e2e_hindi_documents --capture-golden-ar", lambda _p: capture_ar())
    if "--ui-fixture" in sys.argv:
        H.main_with("e2e_hindi_documents --ui-fixture", ui_fixture)
    if "--ui-restore" in sys.argv:
        H.main_with("e2e_hindi_documents --ui-restore", ui_restore)
    H.main_with("e2e_hindi_documents", run)
