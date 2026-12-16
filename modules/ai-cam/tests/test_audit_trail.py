"""The audit trail is only as good as the reader's route to it.

The service was never the problem: 601 events, hash chain intact, every entity
type captured, and correct per-role scoping. What was broken was everything
between that and a person.

  - An ANALYST holds `audit:read` and sees their own actions plus every event on
    their own cases — 91 events on a stack with one transaction on it. Both the
    route and the nav were gated on auditor/business_admin, so for the account
    the product actually points an analyst at, the audit trail did not exist.
  - A BUSINESS_ADMIN sees master and settings events only. Nothing said so, and
    the empty state told them to clear the filters to see "the full trail" — so a
    page correctly showing a subset was indistinguishable from a broken one.
  - Ten actions the backend emits were missing from the filter's autocomplete,
    including the whole policy assessment (`run.policy_assessed`,
    `run.deviations_checked`), party attribution and `run.blocked`. One action it
    never emits (`document.embedded`) was offered.

These tests hold the UI to what the service actually does.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "src"


def _strings(node, bound: dict[str, set[str]]) -> set[str]:
    """Every action name an `action=` expression can evaluate to.

    A constant, a ternary between constants, or a local name bound to either.
    Constants alone were not enough: the retention sweeps pass
    `action = "retention.scan" if dry else "retention.purged"` through a
    variable, so `retention.purged` was invisible to this scan — and the test
    that asserts every action belongs to exactly one family PASSED while being
    violated by the most consequential event the platform emits.
    """
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) and "." in node.value else set()
    if isinstance(node, ast.IfExp):
        return _strings(node.body, bound) | _strings(node.orelse, bound)
    if isinstance(node, ast.Name):
        return set(bound.get(node.id, set()))
    return set()


def _emitted_actions() -> set[str]:
    """Every action name that reaches `audit.emit`, including the ones passed
    through a helper (`_audit(...)`), a parameter (`vaf.process_file(action=)`)
    or a local variable holding a ternary.
    """
    found: set[str] = set()
    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text())
        # names assigned a constant or a ternary of constants anywhere in the
        # module. Scoping is not modelled: over-collecting a name can only make
        # this scan see MORE actions, and an action it cannot see is the failure
        bound: dict[str, set[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                    and isinstance(node.targets[0], ast.Name):
                values = _strings(node.value, {})
                if values:
                    bound.setdefault(node.targets[0].id, set()).update(values)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            values = [kw.value for kw in node.keywords if kw.arg == "action"]
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name == "_audit" and node.args:
                values.append(node.args[0])
            for v in values:
                found |= _strings(v, bound)
    return found


def _declared_actions() -> list[str]:
    text = (FRONTEND / "api" / "types.ts").read_text()
    block = re.search(r"AUDIT_ACTIONS: string\[\] = \[(.*?)\];", text, re.S)
    assert block, "AUDIT_ACTIONS not found in types.ts"
    return re.findall(r"'([a-z_.]+)'", block.group(1))


# ------------------------------------------------------- the action catalogue
def test_the_filter_offers_every_action_the_backend_emits():
    """A filter that cannot name an action is a filter that reports nothing
    happened. Ten were missing."""
    missing = sorted(_emitted_actions() - set(_declared_actions()))
    assert missing == [], missing


def test_the_filter_offers_no_action_the_backend_never_emits():
    """`document.embedded` was offered and always returned nothing — which reads
    as a broken trail rather than an action that does not exist.

    The one admissible exception is a name the platform USED to emit. The trail
    is hash-chained, so a renamed action cannot be rewritten in the rows already
    written to it: those rows keep the old name forever, and a filter that
    cannot name it cannot find them. Every entry here must be classified into a
    family by the audit service, which the next test checks.
    """
    from cam.services.audit import main as audit_main
    legacy = set(audit_main.LEGACY_CONFIGURATION_ACTIONS)
    dead = sorted(set(_declared_actions()) - _emitted_actions() - legacy)
    assert dead == [], dead


def test_a_renamed_action_is_still_filed_in_its_family():
    """A legacy name that no family claims is an event no screen shows — the
    exact defect the rename fixed. `cam.house_template_*` classified as `case`
    by prefix while carrying no case_id, so the bank's biggest presentation
    change appeared on neither governance screen."""
    from cam.services.audit import main as audit_main
    declared = set(_declared_actions())
    for action in audit_main.LEGACY_CONFIGURATION_ACTIONS:
        # in the picker, so the rows can be found
        assert action in declared, action
        # and claimed by `configuration`, not by the prefix it happens to carry
        assert action.startswith(audit_main.CASE_PREFIXES), action


def test_the_action_catalogue_has_no_duplicates():
    declared = _declared_actions()
    dupes = sorted({a for a in declared if declared.count(a) > 1})
    assert dupes == []


def test_the_policy_assessment_is_auditable_by_name():
    """It writes a section a credit committee reads, so 'which run assessed
    policy, and when' has to be answerable from the trail."""
    for action in ("run.policy_assessed", "run.deviations_checked"):
        assert action in _emitted_actions(), f"{action} is not emitted at all"
        assert action in _declared_actions(), f"{action} cannot be filtered for"


def _documented_actions() -> set[str]:
    text = (ROOT / "docs" / "contracts.md").read_text()
    block = re.search(r"Canonical action strings: `(.*?)`", text, re.S)
    assert block, "the canonical action list is not in contracts.md §8"
    return {a.strip() for a in block.group(1).split("|") if a.strip()}


def test_the_contract_lists_every_action_the_backend_emits():
    """The contract is what an integrator reads to know what the trail can
    hold. Eighteen emitted actions were missing from it, the policy assessment
    among them, so a consumer built from the contract could not name them."""
    missing = sorted(_emitted_actions() - _documented_actions())
    assert missing == [], missing


# --------------------------------------------------- every reader has a route
AUDIT_ROLES = {"auditor", "business_admin", "analyst", "reviewer"}
# The trail is now TWO screens (ADR-0021): the configuration change log, and a
# transaction's own activity. A role that changes no master would read a
# permanently empty configuration log, so the rule is no longer "everyone lands on
# /audit" — it is that every holder of `audit:read` reaches the screen showing the
# family they are in a position to read.
CONFIGURATION_READERS = {"auditor", "business_admin"}
CASE_READERS = {"auditor", "analyst", "reviewer"}


def _route_roles(app: str, path: str) -> set[str]:
    """The route's own roles array. Deliberately not the surrounding block: the
    comment there explains WHY a role is absent and names it."""
    block = app[app.index(f'path="{path}"'):]
    block = block[:block.index("/>")]
    guard = re.search(r"roles=\{(\[[^\]]*\])\}", block).group(1)
    return set(re.findall(r"'([a-z_]+)'", guard))


def test_every_role_holding_audit_read_can_reach_one_of_the_two_screens():
    """The original defect and its shape today. `ROLE_CAPABILITIES` is the
    authorisation model; the route guards are how a person gets there. A holder
    of `audit:read` with no screen at all is the failure — which is exactly what
    splitting the trail would have caused for an analyst had Case activity not
    been added in the same change."""
    from cam.common.rbac import ROLE_CAPABILITIES
    holders = {r for r, caps in ROLE_CAPABILITIES.items()
               if "audit:read" in caps and r != "service"}
    assert holders == AUDIT_ROLES, holders

    app = (FRONTEND / "App.tsx").read_text()
    config = _route_roles(app, "/audit")
    case = _route_roles(app, "/activity")
    assert config == CONFIGURATION_READERS, sorted(config)
    assert case == CASE_READERS, sorted(case)
    # nobody is left without a way in
    assert holders - (config | case) == set()


def test_the_user_domain_has_a_reader_and_that_reader_has_a_screen():
    """The other half of ADR-0016's exclusion. `user.*` is withheld from a
    business admin because user administration is it_admin's domain — and
    it_admin held no audit capability, so those events were readable by nobody
    who administers users. `audit:users` reaches them, and only them."""
    from cam.common.rbac import ROLE_CAPABILITIES
    holders = {r for r, caps in ROLE_CAPABILITIES.items() if "audit:users" in caps}
    assert holders == {"it_admin"}, holders
    # NOT audit:read: that capability also opens every memo-read route in the
    # output service (VIEW_CAPABILITIES), which it_admin holds nothing over
    assert "audit:read" not in ROLE_CAPABILITIES["it_admin"]
    app = (FRONTEND / "App.tsx").read_text()
    assert _route_roles(app, "/audit/users") == {"it_admin"}


def test_the_navigation_offers_each_screen_to_the_roles_that_can_use_it():
    """A route nothing links to is a route nobody finds."""
    shell = (FRONTEND / "layout" / "Shell.tsx").read_text()
    for path, expected in (("/audit", CONFIGURATION_READERS), ("/activity", CASE_READERS)):
        entry = shell[shell.index(f"to: '{path}'"):]
        roles = set(re.findall(r"'([a-z_]+)'", entry[:entry.index("]")]))
        assert roles == expected, (path, sorted(roles))


# ------------------------------------------------------- the page tells truth
def test_the_page_states_the_slice_the_signed_in_role_can_see():
    page = (FRONTEND / "pages" / "audit" / "AuditPage.tsx").read_text()
    assert "function scopeNote(" in page
    # the two roles that can open it each get their own sentence
    for role in CONFIGURATION_READERS:
        assert f"'{role}'" in page, role
    # ...and it is actually rendered, not merely defined — with the action family,
    # because "every event" is false on a page showing one of two
    assert "scopeNote(user?.roles ?? [], scope)" in page


def test_the_empty_state_distinguishes_a_filter_from_a_boundary():
    """"Clear the filters to see the full trail" is false for a business_admin:
    there is no fuller trail for them to reach."""
    page = (FRONTEND / "pages" / "audit" / "AuditPage.tsx").read_text()
    assert "const hasFilters =" in page
    assert "hasFilters" in page[page.index("No audit events match"):
                                page.index("No audit events match") + 400]
    assert "clear them to see the full trail" not in page


# ------------------------------------------- the scopes the page describes are real
def test_the_described_scope_matches_the_services_own_filter():
    """The page's wording is a claim about `_visible` in the audit service. If
    that filter changes, the wording becomes a lie.

    business_admin's clause is the one that moved: masters-only became
    everything-but-`user.*`, and the sentence the page shows changed with it."""
    import inspect

    from cam.services.audit import main as audit_main

    source = inspect.getsource(audit_main._visible)
    # an auditor's clause is "no clause" — full visibility
    assert '"auditor" in roles' in source and "return q  # full visibility" in source
    # a business admin: everything except the withheld prefix, in one return
    assert '"business_admin" in roles' in source
    assert "_WITHHELD_FROM_BUSINESS_ADMIN" in source
    assert audit_main._WITHHELD_FROM_BUSINESS_ADMIN == "user.%"
    # ...and the masters-only clause is gone, not merely bypassed
    assert "_MASTERS_ACTION_PREFIXES" not in inspect.getsource(audit_main)


def test_the_withheld_domain_is_the_it_administrators():
    """`user.*` stays with it_admin, which business_admin holds no capability for.
    If a user.* action stopped being emitted by the auth service, or a new one
    appeared outside that prefix, the exclusion would silently stop covering it."""
    from cam.common.rbac import ROLE_CAPABILITIES

    assert "users:admin" in ROLE_CAPABILITIES["it_admin"]
    assert "users:admin" not in ROLE_CAPABILITIES["business_admin"]
    withheld = {a for a in _emitted_actions() if a.startswith("user.")}
    assert withheld == {"user.login", "user.created", "user.updated",
                        "user.password_reset"}, withheld


def test_the_page_says_what_is_withheld_rather_than_implying_nothing_is():
    """A reader auditing the audit trail is exactly the reader who would notice a
    claim of completeness that is false by one prefix."""
    page = (FRONTEND / "pages" / "audit" / "AuditPage.tsx").read_text()
    branch = page[page.index("roles.includes('business_admin')"):]
    branch = branch[:branch.index(";")]
    assert "User administration" in branch
    assert "IT administrator" in branch
