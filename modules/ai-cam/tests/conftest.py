"""Shared pytest fixtures.

Environment is pinned BEFORE any cam import: every service resolves its SQLite
DB and blob dirs under a session-scoped temp directory, and audit emission is
captured in-memory instead of hitting the network.
"""
from __future__ import annotations

import atexit
import hashlib
import os
import shutil
import tempfile

_TMP = tempfile.mkdtemp(prefix="cam-tests-")
# The session's own folder, and no other, is removed when the test process exits
# normally: when its tests pass or fail, or Ctrl-C stops them. A process killed by a
# signal, such as SIGTERM, leaves it (F5-2). Left behind, one machine held about
# 12,000 of them.
atexit.register(shutil.rmtree, _TMP, ignore_errors=True)
os.environ["CAM_DATA_DIR"] = _TMP
os.environ.setdefault("CAM_JWT_SECRET", "test-secret")
# Tests are a development context: the auth adapter seeds its walkthrough accounts
# only in dev mode, and several suites sign in as them. Set explicitly rather than
# relied on by default, because the default being OFF is what stops a deployment
# shipping those accounts.
os.environ.setdefault("CAM_DEV_MODE", "1")
# unit tests drive the orchestration worker synchronously (worker.drain())
os.environ.setdefault("CAM_WORKER_ENABLED", "false")
# unit tests compose the rule stack in-process (no gateway hop); the standalone
# rules service is covered by test_rules_service.py and the mock-stack e2e.
os.environ.setdefault("CAM_RULES_SERVICE_ENABLED", "false")
# The product installs its shipped configuration at master-config startup
# (ADR-0023). Off here: nearly every suite publishes the masters it is about and
# asserts on exactly those, so 187 shipped masters would change what "the
# published templates" or "every code list" means in a hundred assertions. The
# install itself is covered by tests/test_shipped_baseline.py, which turns it
# back on deliberately.
os.environ.setdefault("CAM_INSTALL_BASELINE_MASTERS", "false")

import pytest  # noqa: E402

from cam.common import audit as audit_client  # noqa: E402
from cam.common import security  # noqa: E402
from cam.common.config import get_settings  # noqa: E402
from cam.common.security import create_service_token, create_user_token  # noqa: E402

# The test files mint their service tokens when they are imported, and one whole
# `make test` run takes longer than the ten minutes a deployment's service token
# lives: its last files failed on "token expired". Three hours covers one run on
# a slow machine; a deployment still mints ten-minute tokens.
security.SERVICE_TOKEN_MINUTES = 180


@pytest.fixture(autouse=True)
def captured_audit(monkeypatch):
    """No network in unit tests: capture audit events in a list."""
    events: list[dict] = []

    def fake_emit(settings, *, action, entity_type, entity_id, principal=None,
                  case_id=None, run_id=None, cam_id=None, detail=None,
                  entity_label=None):
        # `entity_label` travels INSIDE `detail` on the wire (ADR-0029). Folded
        # in with the real client's own function rather than a copy of it, so a
        # test asserting on the captured detail sees exactly what the service
        # would have stored — and so this fixture cannot drift from the rule.
        detail = audit_client.with_label(detail, entity_label)
        events.append({"action": action, "entity_type": entity_type, "entity_id": entity_id,
                       "case_id": case_id, "run_id": run_id, "cam_id": cam_id,
                       "actor": principal.username if principal else "svc",
                       "entity_label": entity_label or "",
                       "detail": detail})

    monkeypatch.setattr(audit_client, "emit", fake_emit)
    # services import `from cam.common import audit` and call audit.emit -> patched above
    yield events


@pytest.fixture(autouse=True)
def no_validity_master(monkeypatch):
    """No network in unit tests: the document service reads the document
    validity master on every documents read (ADR-0041). Default: no rules
    published, so nothing expires and every other suite sees exactly the tags it
    saw before. A test about validity patches its own rules over this. The
    string target imports the module, so a test that imports the document
    service lazily is covered too.

    The retrieval service reads the industry_report rule on every industry
    lookup and every library list: stubbed to "no rule published", so the
    industry library's staleness is the setting's, exactly as before the
    master existed. Left to the network, the read would fail, and an
    unreadable master marks nothing stale at all."""
    monkeypatch.setattr("cam.services.document.main.fetch_validity_rules", lambda: {})
    monkeypatch.setattr("cam.services.retrieval.resolver.fetch_validity_rule", lambda code: None)


@pytest.fixture(autouse=True)
def internet_documents_on(monkeypatch):
    """No network in unit tests: the retrieval service reads the master switch
    for documents from the internet (ADR-0042) before every request a lookup
    sends, every library read that serves a stored copy and every filing, and
    the document service reads it before it files anything retrieved. Default:
    ON, so every other suite fetches and files exactly as it did before the
    switch existed. A test about the switch sets its own answer over this,
    off or unreadable. Each reader's ten-second cache is emptied first, so no
    test reads another's answer. Set with raising=False, so a tree whose
    readers are missing is stubbed rather than errored here: an unstubbed real
    read fails closed, and says so in every lookup it stops."""
    from cam.services.document import resolver as document_reader
    from cam.services.retrieval import resolver as retrieval_reader
    for reader in (retrieval_reader, document_reader):
        getattr(reader, "reset_internet_documents_cache", lambda: None)()
        monkeypatch.setattr(reader, "fetch_internet_documents_enabled", lambda: True,
                            raising=False)


@pytest.fixture(autouse=True)
def no_knowledge_base(monkeypatch):
    """No network in unit tests: run creation reads the knowledge-base block
    once per run (ADR-0048). Default: an empty block, as before any guide has
    text, so every other suite creates runs as it did before the knowledge base
    existed: status `empty`, no block in any model call, and no line in the
    memo's trailer. A test about the knowledge base sets its own block over
    this. Set with raising=False, as for the readers above."""
    from cam.services.orchestration import resolver as orchestration_reader
    monkeypatch.setattr(orchestration_reader, "fetch_knowledge_block",
                        lambda sectors, industries=None: {"text": "", "sha256": hashlib.sha256(b"").hexdigest(),
                                         "chars": 0, "est_tokens": 0, "guides": [],
                                         "skipped": []},
                        raising=False)


@pytest.fixture(autouse=True)
def no_portfolio_peers(monkeypatch):
    """No network in unit tests: a run whose settings switch the portfolio peer
    comparison on reads the peers from the output service once, when it is
    created (ADR-0050). The switch is on by default (D-22); a suite that resolves
    a template with the Financial Analysis without its own peers gets none, and
    its Financial Analysis says there were too few. Reading a signed memo for peers
    reads the periods of its facts, and choosing peers reads which industries a
    sector holds: none of either. A test about peers sets its own over this. Set
    with raising=False, as for the readers above."""
    from cam.services.orchestration import resolver as orchestration_reader
    from cam.services.output import resolver as output_reader
    monkeypatch.setattr(orchestration_reader, "fetch_peer_candidates",
                        lambda industry_code, sector_code, industry_codes=None: [],
                        raising=False)
    # the industries of a sector now, read when peers are chosen: none mapped
    monkeypatch.setattr(orchestration_reader, "fetch_published_industries",
                        lambda: [], raising=False)
    # the periods of the facts behind a signed memo's blocks, read for a year-end
    # its text does not state: none
    monkeypatch.setattr(output_reader, "fetch_section_periods",
                        lambda run_id, section_code: {}, raising=False)


@pytest.fixture(autouse=True)
def no_knowledge_edits_notice(monkeypatch):
    """No network in unit tests: finalising a memo tells the knowledge base, on
    a thread, so it can read what analysts changed (ADR-0048). The real notice
    goes to the gateway URL. Default: a notice the knowledge base took, so a
    finalise in any suite sends nothing and records nothing. A test about the
    offer sets its own notifier over this. A test about the notice itself gets
    the real function as this fixture's value. Set with raising=False, as for
    the readers above."""
    from cam.services.output import main as output_main
    real = getattr(output_main, "notify_knowledge_edits", None)
    monkeypatch.setattr(output_main, "notify_knowledge_edits", lambda cam_id: 202,
                        raising=False)
    return real


@pytest.fixture(autouse=True)
def document_extract_from_text(monkeypatch):
    """No network in unit tests: the worker reads every input document through
    `fetch_document_extract` (D-19), which returns the text with its page map
    and what intake recorded. Default: the text from `fetch_document_text`,
    looked up at call time so every suite's existing double of it keeps
    working, with no page map, no cuts and no sha. A test about pages or cuts
    patches `fetch_document_extract` itself. genai's model view, read to match
    a stored reading to the model, answers the offline stand-in. Set with
    raising=False, as for the readers above."""
    from cam.services.orchestration import resolver as orchestration_reader

    def from_text(doc_id):
        text = orchestration_reader.fetch_document_text(doc_id)
        return {"text": text, "page_map": [], "text_chars": len(text or ""),
                "extract_cuts": [], "empty_pages": [], "sha256": None,
                "no_text_reason": None}

    monkeypatch.setattr(orchestration_reader, "fetch_document_extract", from_text,
                        raising=False)
    monkeypatch.setattr(orchestration_reader, "fetch_genai_config",
                        lambda: {"provider": "mock", "model": "mock", "embed_provider": "mock"},
                        raising=False)


@pytest.fixture(autouse=True)
def no_retry_sleep(monkeypatch):
    """No waiting in unit tests: genai's one retry point (ADR-0043) backs off
    between attempts, and a suite that drives failing live-provider doubles would
    sleep through every backoff. Only the sleep is stubbed; the clock and the
    deadline stay real, and a test about timing injects its own clock over this.
    A tree without the module is left alone, as for the readers above."""
    try:
        from cam.services.genai import reliability
    except ImportError:
        return
    monkeypatch.setattr(reliability, "_sleep", lambda seconds: None)


def make_user_headers(username: str, roles: list[str], sub: str | None = None) -> dict:
    settings = get_settings("tests")
    token, _ = create_user_token(settings, sub=sub or f"uid-{username}", username=username,
                                 display_name=username, roles=roles)
    return {"Authorization": f"Bearer {token}"}


def make_service_headers(svc: str = "tests") -> dict:
    settings = get_settings("tests")
    return {"Authorization": f"Bearer {create_service_token(settings, svc)}"}


@pytest.fixture
def analyst_headers():
    return make_user_headers("analyst1", ["analyst"])


@pytest.fixture
def admin_headers():
    return make_user_headers("admin1", ["business_admin"])


@pytest.fixture
def admin2_headers():
    return make_user_headers("admin2", ["business_admin"])


@pytest.fixture
def reviewer_headers():
    return make_user_headers("reviewer1", ["reviewer"])


@pytest.fixture
def auditor_headers():
    return make_user_headers("auditor1", ["auditor"])


@pytest.fixture
def service_headers():
    return make_service_headers()
