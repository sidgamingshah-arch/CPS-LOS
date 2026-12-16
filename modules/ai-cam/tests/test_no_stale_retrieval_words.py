"""The orchestration, grounding, retrieval and output code says what D-19
built (item 8 of the second fix round).

A document goes to the model whole, or is read in full in parts; passage
ranking (the built-in lexical ranking, or the hybrid with a real embedding
model) only picks which pages of a long document are sent in full. Nothing
falls back to a document's opening text. The memo's sources appendix and the
code's own words say so, and no longer describe "large-document retrieval"
or "retrieved passages"."""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

from cam.services.output import exports

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "cam"
FILES = sorted([*(SRC / "services" / "orchestration").glob("*.py"),
                SRC / "common" / "grounding.py",
                *(SRC / "services" / "retrieval").glob("*.py"),
                *(SRC / "services" / "output").glob("*.py")])

STALE = ("large-document retrieval", "(rag)", "retrieved passages", "full-text grounding",
         "fell back to full text", "re-ran retrieval", "the retrieval the chunks exist for",
         "retrieval shortfall")


def test_the_sources_appendix_says_how_each_document_was_read():
    intro = exports.SOURCES_INTRO
    assert "retrieved" not in intro
    assert "sent whole" in intro and "read in parts" in intro
    # held by the export tests too: a locator claims no precision it lacks
    assert "only where the evidence pins them" in intro and "whole document" in intro


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(SRC)))
def test_no_file_describes_the_old_retrieval(path):
    text = path.read_text(encoding="utf-8").lower()
    found = [phrase for phrase in STALE if phrase in text]
    assert not found, found


# Comments outside those folders that called the same case by the old words
# (FIX2.md, Finish, FX2V-4): the citation rule in common and its copy in the
# SPA's types say "extraction shortfall", as output/verify.py does, and the
# chunk locator says the passages are ranked, not retrieved.
ELSEWHERE = {SRC / "common" / "citations.py": ("retrieval shortfall",
                                               "retrieval/extraction shortfall"),
             SRC / "services" / "document" / "locators.py": ("separately retrieved",),
             ROOT / "frontend" / "src" / "api" / "types.ts": ("retrieval shortfall",)}


@pytest.mark.parametrize("path", sorted(ELSEWHERE), ids=lambda p: p.name)
def test_the_citation_rule_and_the_chunk_locator_say_what_is_true(path):
    text = path.read_text(encoding="utf-8").lower()
    found = [phrase for phrase in ELSEWHERE[path] if phrase in text]
    assert not found, found


def test_a_figure_in_the_file_but_not_among_the_facts_is_an_extraction_shortfall():
    for path in (SRC / "common" / "citations.py", ROOT / "frontend" / "src" / "api" / "types.ts",
                 SRC / "services" / "output" / "verify.py"):
        assert "extraction shortfall" in path.read_text(encoding="utf-8"), path
    locators = (SRC / "services" / "document" / "locators.py").read_text(encoding="utf-8")
    assert "separately ranked passages" in locators


# The architecture deck (FX2V-3): its slide on long documents says what D-19
# built, in the script that makes the deck and in the deck as committed.
DECK_SCRIPT = ROOT / "scripts" / "make_architecture_pptx.py"
DECK = ROOT / "docs" / "CAM-Platform-Architecture.pptx"
DECK_STALE = ("retrieval / rag", "grounding is retrieved", "whole-document grounding",
              "whole-doc fallback", "top-k passages", "rather than whole-document")
DECK_SAYS = ("read in full in parts", "passage ranking", "named with the reason",
             "no document is cut to its first pages")


def _deck_text() -> str:
    with zipfile.ZipFile(DECK) as deck:
        slides = [deck.read(name).decode("utf-8") for name in sorted(deck.namelist())
                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
    runs = [" ".join(re.findall(r"<a:t>([^<]*)</a:t>", xml)) for xml in slides]
    return " ".join(runs).replace("&amp;", "&").lower()


def test_the_architecture_deck_says_how_a_long_document_is_read():
    script = DECK_SCRIPT.read_text(encoding="utf-8").lower()
    deck = _deck_text()
    for where, text in (("script", script), ("deck", deck)):
        assert not [p for p in DECK_STALE if p in text], where
        assert all(p in text for p in DECK_SAYS), (where, [p for p in DECK_SAYS if p not in text])


# Slide 6 of the deck (FIX2.md, Finish 2, FX2R-5): the Index step says what the
# document service does. It indexes an upload when passage ranking uses an
# embedding model, and the index only picks which pages of a long document are
# sent in full. Slide 4's retrieval plane, the embedding and search egress,
# still exists and is left as it is.
SLIDE6_STALE = ("if rag on", "vector store")
SLIDE6_SAYS = ("passage ranking uses an embedding model",
               "the index only picks which pages of a long document are sent in full")


def _slide_text(n: int) -> str:
    with zipfile.ZipFile(DECK) as deck:
        xml = deck.read(f"ppt/slides/slide{n}.xml").decode("utf-8")
    return " ".join(re.findall(r"<a:t>([^<]*)</a:t>", xml)).replace("&amp;", "&").lower()


def test_slide_6_says_when_an_upload_is_indexed_and_what_the_index_does():
    script = DECK_SCRIPT.read_text(encoding="utf-8")
    step = script[script.index("# 6 — document lifecycle"):script.index("# 7 — generation flow")]
    slide = _slide_text(6)
    assert "document lifecycle" in slide
    for where, text in (("script", step.lower()), ("deck", slide)):
        assert not [p for p in SLIDE6_STALE if p in text], where
        assert all(p in text for p in SLIDE6_SAYS), (where, [p for p in SLIDE6_SAYS
                                                            if p not in text])
    # the retrieval plane of slide 4 stays
    assert "retrieval" in _slide_text(4) and "embeddings / index" in _slide_text(4)
