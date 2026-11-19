"""The block (spec §8): the canonical text of the guides one memo is drafted
with.

D-15 places it, unchanged, first in every model call for the memo, so the
provider can cache it. That only works if the same guides always render to the
same bytes: so the text is canonical, carries no version number, and is never
cut short. There is no cap anywhere.
"""
from __future__ import annotations

import hashlib

from cam.common.tokens import heuristic_count
from cam.services.document.knowledge import block

META = [{"code": "financial_analysis", "name": "Financial Analysis"},
        {"code": "industry_overview", "name": "Industry Overview"}]


def _entry(guide_id, scope, name, content, version_no=1, meta=META, sector_code=""):
    return {"guide_id": guide_id, "scope": scope, "sector_code": sector_code, "name": name,
            "version_no": version_no, "content": content, "sections_meta": meta}


GENERAL = _entry("general", "general", "General guide",
                 {"overview": "- Read the whole file first.",
                  "sections": {"financial_analysis": "- Test cover against the policy."}},
                 version_no=3)
CONSTRUCTION = _entry("sector-construction", "sector", "Construction",
                      {"overview": "",
                       "sections": {"industry_overview": "- Describe the order book.",
                                    "financial_analysis": "- Read margins per contract."}},
                      version_no=5, sector_code="construction")
ENERGY = _entry("sector-energy", "sector", "Energy",
                {"overview": "- Say which part of the chain the borrower sits in.",
                 "sections": {}}, version_no=2, sector_code="energy")

EXPECTED = (
    "# General guide\n\n"
    "## Overview\n\n"
    "- Read the whole file first.\n\n"
    "## Financial Analysis (`financial_analysis`)\n\n"
    "- Test cover against the policy.\n\n"
    "# Industry guide: Construction\n\n"
    "## Financial Analysis (`financial_analysis`)\n\n"
    "- Read margins per contract.\n\n"
    "## Industry Overview (`industry_overview`)\n\n"
    "- Describe the order book.\n\n"
    "# Industry guide: Energy\n\n"
    "## Overview\n\n"
    "- Say which part of the chain the borrower sits in.")


def test_the_exact_text_of_a_general_guide_and_two_sectors():
    out = block.assemble([GENERAL, CONSTRUCTION, ENERGY])
    assert out["text"] == EXPECTED
    assert out["sha256"] == hashlib.sha256(EXPECTED.encode("utf-8")).hexdigest()
    assert out["chars"] == len(EXPECTED)
    assert out["est_tokens"] == heuristic_count(EXPECTED)
    assert out["guides"] == [
        {"guide_id": "general", "scope": "general", "sector_code": "", "name": "General guide",
         "version_no": 3},
        {"guide_id": "sector-construction", "scope": "sector", "sector_code": "construction",
         "name": "Construction", "version_no": 5},
        {"guide_id": "sector-energy", "scope": "sector", "sector_code": "energy",
         "name": "Energy", "version_no": 2}]
    assert out["skipped"] == []
    # render_block is the same text, from the same parts
    assert block.render_block([
        (block.name_line(e["scope"], e["name"]), e["content"], e["sections_meta"])
        for e in (GENERAL, CONSTRUCTION, ENERGY)]) == EXPECTED


def test_the_order_of_the_guides_follows_the_request():
    out = block.assemble([GENERAL, ENERGY, CONSTRUCTION])["text"]
    assert out.index("# General guide") < out.index("# Industry guide: Energy") \
        < out.index("# Industry guide: Construction")


def test_empty_guides_and_sections_are_left_out_and_listed():
    empty = _entry("sector-retail", "sector", "Retail", {"overview": "  \n",
                                                         "sections": {"a": ""}})
    missing = _entry("sector-trading", "sector", "Trading", None, version_no=0, meta=[])
    out = block.assemble([GENERAL, empty, missing, ENERGY])
    assert out["skipped"] == [{"guide_id": "sector-retail", "reason": "empty"},
                              {"guide_id": "sector-trading", "reason": "empty"}]
    assert [g["guide_id"] for g in out["guides"]] == ["general", "sector-energy"]
    assert "Retail" not in out["text"] and "Trading" not in out["text"]
    # an empty section within a guide is left out, its heading too
    assert "Industry Overview" not in out["text"]


def test_a_field_missing_from_the_meta_follows_sorted_by_code():
    guide = _entry("general", "general", "General guide",
                   {"overview": "", "sections": {"zeta": "- z", "alpha": "- a",
                                                 "financial_analysis": "- f"}})
    assert block.assemble([guide])["text"] == (
        "# General guide\n\n## Financial Analysis (`financial_analysis`)\n\n- f\n\n"
        "## alpha (`alpha`)\n\n- a\n\n## zeta (`zeta`)\n\n- z")


def test_each_fields_text_is_normalised():
    messy = _entry("general", "general", "General guide",
                   {"overview": "\r\n\n  \n- one   \r\n- two\t\r- three\n\n\n",
                    "sections": {}})
    assert block.assemble([messy])["text"] == (
        "# General guide\n\n## Overview\n\n- one\n- two\n- three")
    assert block.normalise_text("\n\n  a  \n\n  b \n\n") == "  a\n\n  b"


def test_the_sha256_is_stable_and_is_the_texts_own():
    first = block.assemble([GENERAL, CONSTRUCTION])
    again = block.assemble([dict(GENERAL), dict(CONSTRUCTION)])
    assert first["sha256"] == again["sha256"]
    assert first["sha256"] == hashlib.sha256(first["text"].encode()).hexdigest()
    # the empty block carries the hash of the empty string
    nothing = block.assemble([])
    assert nothing["text"] == "" and nothing["chars"] == 0 and nothing["est_tokens"] == 0
    assert nothing["sha256"] == hashlib.sha256(b"").hexdigest()


def test_the_content_hash_ignores_what_normalising_removes():
    one = {"overview": "- a  \r\n- b", "sections": {"x": "- c\n\n", "y": ""}}
    two = {"overview": "\n- a\n- b", "sections": {"x": "- c"}}
    assert block.content_sha256(one) == block.content_sha256(two)
    assert block.content_sha256(one) != block.content_sha256({"overview": "- a",
                                                               "sections": {}})


def test_a_megabyte_guide_comes_back_whole():
    big = "- " + ("cover " * 200_000)
    guide = _entry("general", "general", "General guide",
                   {"overview": "", "sections": {"financial_analysis": big}})
    out = block.assemble([guide])
    assert len(big) > 1_000_000
    assert out["text"].endswith(big.rstrip())
    assert out["chars"] == len(out["text"]) > 1_000_000


def test_no_version_number_appears_in_the_text():
    renumbered = dict(GENERAL, version_no=97)
    out = block.assemble([renumbered, dict(CONSTRUCTION, version_no=98)])
    assert out["text"] == block.assemble([GENERAL, CONSTRUCTION])["text"]
    assert "97" not in out["text"] and "98" not in out["text"]
    assert "version" not in out["text"].lower()
