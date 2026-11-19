"""The knowledge base has a way in for every role that can read it (ADR-0048).

The lesson `tests/test_runs_dashboard.py` holds for the dashboard: a capability
with no route to it does not exist. The page's guard, its tabs and its
navigation item read capabilities, not roles, so they follow the matrix in
`common/rbac.py`: every holder of `knowledge:read` reaches the guides, and the
uploads tab is for the holder of `knowledge:manage` alone (D-12).

Read-only: these tests read the SPA's source and the capability matrix.
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPA = ROOT / "frontend" / "src"
KNOWLEDGE = {"knowledge:read", "knowledge:manage"}


def _matrix() -> dict[str, set[str]]:
    from cam.common.rbac import ROLE_CAPABILITIES
    # the service identity reaches the block route by being a service, not by
    # a capability, and never opens a page
    return {role: caps for role, caps in ROLE_CAPABILITIES.items() if role != "service"}


def _holders(capability: str) -> set[str]:
    return {role for role, caps in _matrix().items() if capability in caps}


def _guard(path: str) -> set[str]:
    """The capabilities the route's own guard admits.

    The element must be the capability guard around the page and nothing
    else: a role guard inside or around it would turn away a holder the
    matrix lets in."""
    app = (SPA / "App.tsx").read_text()
    m = re.search(
        r'<Route\s+path="' + re.escape(path) + r'"\s+element=\{\s*'
        r"<RequireCapability anyOf=\{\[([^\]]*)\]\}>\s*<KnowledgePage\s*/>\s*"
        r"</RequireCapability>\s*\}\s*/>",
        app)
    assert m, f"no capability-guarded route for {path} in App.tsx"
    return set(re.findall(r"'([a-z_:]+)'", m.group(1)))


def _tabs() -> dict[str, set[str]]:
    page = (SPA / "pages" / "knowledge" / "KnowledgePage.tsx").read_text()
    found = re.findall(r"\{ id: '([a-z]+)', label: '[^']+', anyOf: \[([^\]]*)\] \}", page)
    return {tab: set(re.findall(r"'([a-z_:]+)'", caps)) for tab, caps in found}


def test_every_reader_of_a_guide_reaches_the_page():
    readers = _holders("knowledge:read")
    assert readers, "no role holds knowledge:read"
    for path in ("/admin/knowledge", "/admin/knowledge/:tab"):
        admits = _guard(path)
        assert admits == KNOWLEDGE, (path, sorted(admits))
        for role in readers | _holders("knowledge:manage"):
            assert _matrix()[role] & admits, (path, role)
    # the guard admits a holder of ANY of them, as the retrieval page's does
    guards = (SPA / "auth" / "guards.tsx").read_text()
    assert "if (!anyOf.some((c) => can(c))) {" in guards


def test_every_reader_lands_on_the_guides_and_only_the_manager_on_uploads():
    """The page redirects away when its holder can see no tab, so a route
    alone is not a way in: each reader must also see a tab."""
    tabs = _tabs()
    assert tabs == {"guides": {"knowledge:read"}, "uploads": {"knowledge:manage"}}, tabs
    for role in _holders("knowledge:read"):
        assert _matrix()[role] & tabs["guides"], role


def test_a_role_with_neither_capability_is_turned_away():
    admits = _guard("/admin/knowledge")
    for role, caps in _matrix().items():
        if not caps & KNOWLEDGE:
            assert not caps & admits, role


def test_the_navigation_item_is_gated_by_capability():
    """A route nothing links to is a route nobody finds, and an item shown by
    role would be a second copy of the matrix, the first to drift."""
    shell = (SPA / "layout" / "Shell.tsx").read_text()
    entry = shell[shell.index("to: '/admin/knowledge'"):]
    entry = entry[:entry.index("}")]
    assert "label: 'Knowledge base'" in entry, entry
    assert "roles: []" in entry, entry
    assert "capabilities: ['knowledge:read']" in entry, entry
    # the shell shows a capability item to a holder of any of its capabilities
    assert "item.capabilities ? item.capabilities.some((c) => can(c))" in shell
