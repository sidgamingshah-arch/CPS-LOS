"""The services' comments say what passage ranking does now (D-19, item 8).

A document goes to the model whole, or is read in full in parts. Passage
ranking, the built-in keyword ranking or the hybrid one with a real embedding
model, only picks which pages of a long document are sent in full. Comments
and docstrings still called it "large-document retrieval (RAG)", said a caller
"falls back to full-text grounding", or named the removed MAX_DOC_CHARS: none
of that is true, and a reader of the code was told the old design. This holds
the files of the document, genai and master-config services and the settings
to it. Each service's owner holds its own files."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The screen's word lists stay byte for byte as they are and are not read here.
FROZEN = {"screen.py", "common_words.py", "market_words.py"}

STALE = re.compile(r"large-document retrieval|full-text grounding|\bMAX_DOC_CHARS\b"
                   r"|\(RAG\)|/ RAG\b|top-K most relevant", re.IGNORECASE)


def _files() -> list[pathlib.Path]:
    src = ROOT / "src" / "cam"
    files = [src / "common" / "config.py", src / "common" / "limits.py",
             ROOT / ".env.example", ROOT / "docker-compose.yml"]
    for service in ("document", "genai", "master_config"):
        files += [p for p in sorted((src / "services" / service).rglob("*.py"))
                  if p.name not in FROZEN]
    return files


def test_no_comment_describes_the_old_retrieval():
    found = [f"{path.relative_to(ROOT)}:{n}: {line.strip()}"
             for path in _files()
             for n, line in enumerate(path.read_text().splitlines(), start=1)
             if STALE.search(line)]
    assert found == [], "\n".join(found)


def test_the_retrieve_route_says_what_its_ranking_is_for():
    from cam.services.document import main
    doc = main.retrieve.__doc__ or ""
    assert "sent in full" in doc and "built-in ranking" in doc, doc
