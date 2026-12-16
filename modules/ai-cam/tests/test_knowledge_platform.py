"""The knowledge base's plumbing (spec §13): the gateway route, the two
capabilities, the settings and their limits, and the environment file.

The knowledge base lives in the document service, so its prefix is routed
where `/api/cases` is, by the same override. Reading the guides is open to the
four roles that read memos or govern them; changing them is the business
admin's alone (D-12). The service identity holds neither: the one route a
service calls, the block, is gated on the token's type.
"""
from __future__ import annotations

import pathlib
import re

from cam.common import limits
from cam.common.config import Settings
from cam.common.rbac import ROLE_CAPABILITIES

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _holders(capability: str) -> set[str]:
    return {role for role, caps in ROLE_CAPABILITIES.items() if capability in caps}


# ================================================================== gateway
def test_the_gateway_routes_the_prefix_to_the_document_service():
    from cam.gateway.main import DEFAULT_ROUTES
    assert DEFAULT_ROUTES["/api/knowledge"] == DEFAULT_ROUTES["/api/cases"]
    source = (ROOT / "src" / "cam" / "gateway" / "main.py").read_text()
    assert '"/api/knowledge": "CAM_ROUTE_DOCUMENT"' in source


def test_the_prefix_follows_the_document_services_own_override(monkeypatch):
    from cam.gateway import main as gateway
    monkeypatch.setenv("CAM_ROUTE_DOCUMENT", "http://document:8000")
    table = gateway.routes()
    assert table["/api/knowledge"] == "http://document:8000" == table["/api/cases"]


# ============================================================= capabilities
def test_the_guides_are_read_by_the_roles_that_read_or_govern_memos():
    assert _holders("knowledge:read") == {"business_admin", "analyst", "reviewer", "auditor"}


def test_only_a_business_admin_changes_the_knowledge_base():
    """D-12: no maker-checker. One role uploads, accepts, edits and rolls back."""
    assert _holders("knowledge:manage") == {"business_admin"}


def test_neither_the_platform_administrator_nor_a_service_holds_either():
    for role in ("it_admin", "service"):
        assert not {c for c in ROLE_CAPABILITIES[role] if c.startswith("knowledge:")}, role


def test_the_contract_lists_both_capabilities():
    matrix = (ROOT / "docs" / "contracts.md").read_text()
    head = matrix[matrix.index("## Roles → capabilities"):matrix.index("## 1. auth-adapter")]
    assert "`knowledge:read`" in head and "`knowledge:manage`" in head


# ================================================================= settings
def test_the_settings_and_their_defaults():
    s = Settings(service_name="knowledge-defaults")
    assert s.knowledge_block_enabled is True
    assert s.knowledge_block_timeout_seconds == 5.0
    assert s.knowledge_chunk_chars == 24000
    assert s.knowledge_max_upload_mb == 25
    # no output cap of the platform's (D-23)
    assert "knowledge_max_output_tokens" not in Settings.model_fields
    assert s.knowledge_template_key == ""
    assert s.knowledge_run_inline is False
    fields = Settings.model_fields
    assert fields["knowledge_block_timeout_seconds"].annotation is float
    for name in ("knowledge_chunk_chars", "knowledge_max_upload_mb"):
        assert fields[name].annotation is int, name


def test_each_number_has_its_row():
    rows = limits.SETTINGS
    assert rows["knowledge_block_timeout_seconds"] == limits.Limit(1, 30, whole=False, new=True)
    assert rows["knowledge_chunk_chars"] == limits.Limit(2000, 30000, new=True)
    assert rows["knowledge_max_upload_mb"] == limits.Limit(1, 500, new=True)
    # a reply runs to the model's own maximum: no cap, so no row (D-23)
    assert "knowledge_max_output_tokens" not in rows


def test_a_chunk_never_outgrows_what_genai_keeps_of_a_document():
    from cam.services.genai.assembly import KNOWLEDGE_NOTES_MAX_CHARS
    assert limits.SETTINGS["knowledge_chunk_chars"].hi == KNOWLEDGE_NOTES_MAX_CHARS


def test_a_value_outside_its_row_stops_the_service():
    found = limits.check_settings(Settings(service_name="knowledge-range",
                                           knowledge_chunk_chars=40000,
                                           knowledge_block_timeout_seconds=0.5))
    assert any(p.startswith("CAM_KNOWLEDGE_CHUNK_CHARS=40000 ") for p in found), found
    assert any(p.startswith("CAM_KNOWLEDGE_BLOCK_TIMEOUT_SECONDS=0.5 ") for p in found), found


ENV_LINES = """\
# The sector knowledge base (ADR-0048): the block of guides a run freezes and
# sends first in every model call for its memo. Set false to send none.
CAM_KNOWLEDGE_BLOCK_ENABLED=true
# How long run creation waits for the block (1 to 30 seconds).
CAM_KNOWLEDGE_BLOCK_TIMEOUT_SECONDS=5
# Extracted text per notes call (2000 to 30000 characters).
CAM_KNOWLEDGE_CHUNK_CHARS=24000
# Largest knowledge-base file accepted, in megabytes (1 to 500).
CAM_KNOWLEDGE_MAX_UPLOAD_MB=25
# The notes and merge calls' replies run to the model's own maximum (D-23).
# The template the guides follow; empty means the first published template.
# CAM_KNOWLEDGE_TEMPLATE_KEY=
# Tests only: run knowledge-base work inline.
# CAM_KNOWLEDGE_RUN_INLINE=false
"""


def test_the_environment_file_names_every_setting_beside_the_upload_limit():
    text = (ROOT / ".env.example").read_text()
    assert "CAM_MAX_UPLOAD_MB=25\n\n" + ENV_LINES in text
    for name in re.findall(r"CAM_KNOWLEDGE_[A-Z_]+", ENV_LINES):
        assert text.count(f"{name}=") == 1, name


# ============================================================== the screen
def test_the_log_patterns_are_read_through_a_public_name():
    """The screen reuses the log redactor's patterns rather than copying them,
    and `redact()` itself is unchanged."""
    from cam.common import logredact
    assert logredact.REDACTION_PATTERNS is logredact._PATTERNS
    assert logredact.redact("mail test.person@example.com") == "mail [REDACTED_EMAIL]"


# ============================================================ the industry master
def _industry_errors(sector_code: str) -> list[str]:
    from cam.services.master_config.schemas import validate_payload
    payload = {"sector_code": sector_code, "sector_name": "Example Sector",
               "industry_code": "example-industry", "industry_name": "Example Industry"}
    return validate_payload("industry", "example-industry", payload, doctype_codes=set(),
                            prompt_keys=set(), industry_codes=set())[1]


def test_an_industry_is_published_only_under_a_sector_code_a_guide_can_be_named_by():
    """A sector's guide is `sector-<code>`, and the block a run reads takes only
    such codes (KB-B5, M2). The industry master refuses any other on write, as
    D-7 has every bad value refused, so no published sector can be one the
    knowledge base never takes an upload for."""
    for code in ("construction", "metals_mining", "fi", "s" * 64):
        assert _industry_errors(code) == [], code
    for code in ("oil-gas", "Renewable-Energy", "Energy", "solar power", "", "s" * 65):
        errors = _industry_errors(code)
        assert any(e.startswith("sector_code") for e in errors), (code, errors)


def test_a_code_followed_by_a_line_break_is_refused_wherever_codes_are_checked():
    """VF-02: `$` also matches before a final line break, so "energy\\n" passed
    every check written as `re.match("^...$")`. Each check now ends at the end
    of the text."""
    import cam.services.orchestration.main as orch
    from cam.services.document.knowledge import service
    from cam.services.master_config import schemas
    assert any(e.startswith("sector_code") for e in _industry_errors("energy\n"))
    assert _industry_errors("energy") == []
    for pattern, good, bad in [
            (schemas.SECTOR_CODE_RE, "energy", "energy\n"),
            (schemas.SLUG_RE, "audited_financials", "audited_financials\n"),
            (service.SECTOR_CODE, "energy", "energy\n"),
            (service.GUIDE_ID, "sector-energy", "sector-energy\n"),
            (service.GUIDE_ID, "general", "general\n"),
            (service.PRODUCT, "Term loan", "Term loan\n"),
            (service.COUNTRY, "AE", "AE\n"),
            (service.CAM_ID, "0b6d-cam", "0b6d-cam\n"),
            (orch._GUIDE_SECTOR_CODE, "energy", "energy\n")]:
        assert pattern.match(good), (pattern.pattern, good)
        assert not pattern.match(bad), (pattern.pattern, bad)
    # a run maps such an industry to no sector, as it maps any code no guide takes
    case = {"parties": []}
    kpis = {"example-industry": {"industry": {"industry_code": "example-industry",
                                              "sector_code": "energy\n"}}}
    assert orch._knowledge_sectors(case, "example-industry", kpis) == \
        ([], ["example-industry"])
