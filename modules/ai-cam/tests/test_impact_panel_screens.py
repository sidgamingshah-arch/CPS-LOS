"""The approver sees what a change affects before approving it (ADR-0047).

Both screens a master is governed from, MasterDetail and the prompt editor,
render the impact report inside each confirmation that changes what is in
force: the approval of a version, the proposal of a retirement and its
approval. The proposal is held while anything blocks it, as the service
refuses it then whatever the screen allows.
"""
from __future__ import annotations

import pathlib
import re

import pytest

MASTERS = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src" / "pages" / "masters"


def _modals(src: str) -> dict[str, str]:
    """Each `<Modal ...>...</Modal>` of a screen, by the start of its title."""
    out: dict[str, str] = {}
    for start in [m.start() for m in re.finditer(r"<Modal\b", src)]:
        end = src.index("</Modal>", start)
        title = re.search(r"title=\{`([^`$]*)", src[start:end])
        if title:
            out[title.group(1).strip()] = src[start:end]
    return out


@pytest.mark.parametrize("page", ["MasterDetail.tsx", "PromptEditor.tsx"])
def test_the_approve_and_retire_confirmations_render_the_impact_panel(page):
    src = (MASTERS / page).read_text()
    modals = _modals(src)
    approve = next(body for title, body in modals.items() if title.startswith("Approve v"))
    propose = next(body for title, body in modals.items() if title.startswith("Retire"))
    retire = next(body for title, body in modals.items()
                  if title.startswith("Approve retirement"))
    for name, body in (("approve", approve), ("propose retirement", propose),
                       ("approve retirement", retire)):
        assert "<ImpactPanel" in body, (page, name)
    # the approval shows the diff against the published version beside it
    assert "<DiffView" in approve, page
    # a blocked retirement cannot be proposed or approved from the screen
    for body in (propose, retire):
        assert "impactBlocks(" in body, page
    # the report is never printed as raw JSON (test_master_payload_view)
    assert "JSON.stringify" not in src, page
