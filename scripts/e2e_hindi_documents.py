#!/usr/bin/env python3
"""
Week U3, lane f: Hindi customer documents, through the gateway.

  --capture-golden-ar  writes scripts/fixtures/docgen_golden_ar_bilingual.json from the RUNNING stack. It was run once,
                       at the U3 cut (669c599a), BEFORE any lane f code change; §3 compares every Arabic bilingual
                       sanction letter against it. Never re-capture after a code change: that would bless a regression.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _knowledge_harness as H  # noqa: E402
from _knowledge_harness import call, check, must  # noqa: E402
from e2e_bilingual_documents import (  # noqa: E402
    decided_deal, normalise, normalise_print, print_text, set_preference, record, author,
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


if __name__ == "__main__":
    if "--capture-golden-ar" in sys.argv:
        H.main_with("e2e_hindi_documents --capture-golden-ar", lambda _p: capture_ar())
