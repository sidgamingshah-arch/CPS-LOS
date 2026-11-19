"""One table of limits (ADR-0046).

Every number an operator or a business admin can set has one row in
`cam.common.limits`, and everything that checks a number takes its bounds from
that row: the startup check, the Settings and LLM-endpoint forms' write models,
both model-override models, the bundle import and the Settings screen. Two
copies of a bound drift apart, which is how the screen offered a 600 s timeout
for a call that could never wait that long; these tests keep there being one.
"""
from __future__ import annotations

import math
import pathlib
import re

import pytest

from cam.common import limits
from cam.common.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
SETTINGS_TAB = ROOT / "frontend" / "src" / "pages" / "masters" / "SettingsTab.tsx"


def _numeric_fields() -> dict:
    return {name: f for name, f in Settings.model_fields.items() if f.annotation in (int, float)}


def _bounds(model, name: str) -> tuple:
    meta = model.model_fields[name].metadata
    return (next((m.ge for m in meta if hasattr(m, "ge")), None),
            next((m.le for m in meta if hasattr(m, "le")), None))


def _bounded(model) -> set[str]:
    return {name for name, f in model.model_fields.items()
            if any(hasattr(m, "ge") or hasattr(m, "le") for m in f.metadata)}


# ------------------------------------------------------------ the rows
def test_every_numeric_settings_field_has_a_limit():
    """A number with no row is a number nothing checks: a deployment set
    CAM_RETRIEVAL_EDINET_SCAN_DAYS=900 and found out only when every Japanese
    lookup failed."""
    numeric = _numeric_fields()
    assert set(numeric) == set(limits.SETTINGS), sorted(set(numeric) ^ set(limits.SETTINGS))
    for name, f in numeric.items():
        assert limits.SETTINGS[name].whole == (f.annotation is int), name
    # the call deadline and the attempts its retries may take are rows like any other
    deadline = limits.SETTINGS["genai_deadline_seconds"]
    assert (deadline.lo, deadline.hi) == (10, 1800)
    attempts = limits.SETTINGS["genai_max_attempts"]
    assert (attempts.lo, attempts.hi) == (1, 8)
    # a timeout ceiling above the deadline's own maximum would only be a number
    # that buys no longer wait
    timeout = limits.SETTINGS["genai_timeout_seconds"]
    assert (timeout.lo, timeout.hi) == (1, deadline.hi)
    # 0 or less disables purging (ADR-0035), and a negative warning window is
    # read as 0: neither reading is refused
    assert limits.SETTINGS["retention_days"].lo is None
    assert limits.SETTINGS["document_validity_warning_days"].lo is None


def test_the_env_only_names_have_rows_and_keep_their_types():
    rows = {"CAM_GATEWAY_RATE_LIMIT_PER_MINUTE": (10, 100000, 300),
            "CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE": (10, 1000000, 6000),
            "CAM_JOB_LEASE_SECONDS": (60, 7200, 600),
            "CAM_JOB_HEARTBEAT_SECONDS": (1, 1200, 60),
            "CAM_MAX_SECTION_ATTEMPTS": (1, 10, 3),
            "CAM_BLOCKED_RUN_GRACE_SECONDS": (0, 3600, 120),
            "CAM_TAGGING_CACHE_TTL_SECONDS": (0, 3600, 60.0)}
    assert {name: (row.lo, row.hi, row.default) for name, row in limits.ENV_ONLY.items()} == rows
    from cam.gateway import main as gateway
    from cam.services.orchestration import worker
    from cam.services.tagging import main as tagging
    read = {"CAM_GATEWAY_RATE_LIMIT_PER_MINUTE": gateway.RATE_LIMIT,
            "CAM_GATEWAY_SERVICE_RATE_LIMIT_PER_MINUTE": gateway.SERVICE_RATE_LIMIT,
            "CAM_JOB_LEASE_SECONDS": worker.JOB_LEASE_SECONDS,
            "CAM_JOB_HEARTBEAT_SECONDS": worker.JOB_HEARTBEAT_SECONDS,
            "CAM_MAX_SECTION_ATTEMPTS": worker.MAX_SECTION_ATTEMPTS,
            "CAM_BLOCKED_RUN_GRACE_SECONDS": worker.BLOCKED_RUN_GRACE_SECONDS,
            "CAM_TAGGING_CACHE_TTL_SECONDS": tagging._CACHE_TTL_SECONDS}
    for name, value in read.items():
        # unset here, so each module holds the default its row names, as the
        # type it always had
        assert value == limits.ENV_ONLY[name].default, name
        assert type(value) is type(limits.ENV_ONLY[name].default), name


def test_every_shipped_default_is_inside_its_limit():
    for name, f in _numeric_fields().items():
        assert limits.problem(limits.SETTINGS[name], f.default) is None, (name, f.default)
    for name, row in limits.ENV_ONLY.items():
        assert limits.problem(row, row.default) is None, name
    from cam.services.master_config.models import DEFAULT_SETTINGS
    for key, row in limits.MASTER.items():
        assert limits.problem(row, DEFAULT_SETTINGS[key]) is None, key
    # and the relations hold between the defaults
    assert limits.check_settings(Settings(service_name="limits-defaults")) == []


def test_the_master_and_llm_models_take_their_bounds_from_the_table():
    from cam.services.genai.main import ModelOverrides as RequestOverrides
    from cam.services.master_config.main import LlmConfigPatch, SettingsPatch
    from cam.services.master_config.schemas import ModelOverrides as PromptOverrides
    import inspect
    for model, table, named in ((SettingsPatch, limits.MASTER, "limits.MASTER"),
                                (LlmConfigPatch, limits.LLM, "limits.LLM"),
                                (PromptOverrides, limits.OVERRIDES, "limits.OVERRIDES"),
                                (RequestOverrides, limits.OVERRIDES, "limits.OVERRIDES")):
        assert _bounded(model) == set(table), (model.__name__, sorted(_bounded(model) ^ set(table)))
        source = inspect.getsource(model)
        for name, row in table.items():
            assert _bounds(model, name) == (row.lo, row.hi), (model.__name__, name)
            # read from the row, not restated beside it
            assert re.search(rf'{name}: [^=]*= limits\.field\(\s*{re.escape(named)}, "{name}"\)',
                             source), (model.__name__, name)
    # the values they always had, the timeout's ceiling apart: it is the call
    # deadline's own maximum, because a model call never waits longer than that
    assert {k: (r.lo, r.hi) for k, r in limits.MASTER.items()} == {
        "tagging_confidence_threshold": (0, 1), "agent_revision_limit": (0, 3),
        "worker_concurrency": (1, 64), "max_concurrent_runs": (1, 64), "rag_top_k": (1, 50),
        "grounding_budget_chars": (20000, 10000000), "grounding_max_facts": (20, 1000),
        "reading_facts_per_section": (5, 80)}
    assert {k: (r.lo, r.hi) for k, r in limits.LLM.items()} == {
        "genai_temperature": (0, 2),
        "genai_timeout_seconds": (1, 1800), "genai_embed_dim": (16, 8192)}
    # one call's own temperature stays under the provider-wide one: the
    # Anthropic path sends only the per-request value
    assert {k: (r.lo, r.hi) for k, r in limits.OVERRIDES.items()} == {
        "temperature": (0, 1), "max_tokens": (0, 1000000)}
    # a setting that is both a deployment default and an admin lever has one bound
    for key in ("worker_concurrency", "max_concurrent_runs", "rag_top_k",
                "grounding_budget_chars"):
        assert limits.MASTER[key] == limits.SETTINGS[key], key
    for key in limits.LLM:
        assert limits.LLM[key] == limits.SETTINGS[key], key


def test_the_long_document_settings():
    """Document text per model call, the facts limits, the spreadsheet row cap
    and the intake cap: one row each, a run fallback for the three a run
    snapshots, and the shipped defaults. A reading call's reply has no cap of
    the platform's, so no row (D-23)."""
    rows = {"grounding_budget_chars": (20000, 10000000),
            "xlsx_max_rows_per_sheet": (1000, 1000000), "max_extract_chars": (10000, 50000000)}
    assert {k: (limits.SETTINGS[k].lo, limits.SETTINGS[k].hi) for k in rows} == rows
    assert "reading_max_output_tokens" not in limits.SETTINGS
    defaults = {name: Settings.model_fields[name].default for name in rows}
    assert defaults == {"grounding_budget_chars": 200000,
                        "xlsx_max_rows_per_sheet": 50000, "max_extract_chars": 5000000}
    assert {k: limits.RUN_SETTINGS[k] for k in ("grounding_budget_chars", "grounding_max_facts",
                                                "reading_facts_per_section")} == {
        "grounding_budget_chars": 200000, "grounding_max_facts": 120,
        "reading_facts_per_section": 12}
    from cam.services.master_config.main import SettingsPatch
    from cam.services.master_config.models import DEFAULT_SETTINGS
    for key in ("grounding_budget_chars", "grounding_max_facts", "reading_facts_per_section"):
        assert DEFAULT_SETTINGS[key] == limits.RUN_SETTINGS[key], key
    # a snapshot without the new keys reads the fallbacks and records no clamp
    old = {"agent_revision_limit": 1, "rag_top_k": 3, "rag_mode": "keyword"}
    same, clamped = limits.clamp_run_settings(old)
    assert same is old and clamped == []
    # a stored budget outside its row is held to it where a run takes it
    applied, clamped = limits.clamp_run_settings({"grounding_budget_chars": 50_000_000})
    assert applied["grounding_budget_chars"] == 10_000_000
    assert clamped[0]["reason"] == "above_max"
    # reuse of a reading across runs is a switch, on by default, with the same
    # fallback for a run snapshot taken before it existed
    assert DEFAULT_SETTINGS["reading_reuse_enabled"] is True
    assert limits.RUN_SWITCHES == {"reading_reuse_enabled": True}
    assert SettingsPatch.model_validate({"reading_reuse_enabled": False}).reading_reuse_enabled \
        is False
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        SettingsPatch.model_validate({"grounding_budget_chars": 19999})
    with pytest.raises(ValidationError):
        SettingsPatch.model_validate({"reading_facts_per_section": 81})


def test_the_threshold_is_refused_by_the_model_not_by_a_check_beside_it():
    import inspect

    from cam.services.master_config import main as mc
    assert "tagging_confidence_threshold must be within" not in inspect.getsource(mc.put_settings)
    from pydantic import ValidationError
    with pytest.raises(ValidationError) as exc:
        mc.SettingsPatch.model_validate({"tagging_confidence_threshold": 1.5})
    assert exc.value.errors()[0]["type"] == "less_than_equal"


# ------------------------------------------------------------ the screen
# Each number the Settings tab edits, by the expression its input shows, the
# variable its save check compares and the start of the message it refuses with.
SCREEN = {
    "form.tagging_confidence_threshold": (limits.MASTER, "tagging_confidence_threshold",
                                          "threshold", "Tagging confidence threshold"),
    "form.agent_revision_limit": (limits.MASTER, "agent_revision_limit", "revisionLimit",
                                  "Agent revision limit"),
    # Long documents (D-19): rag_top_k is read by no run and left the screen
    "form.grounding_budget_chars": (limits.MASTER, "grounding_budget_chars", "budgetChars",
                                    "Document text per model call"),
    "form.grounding_max_facts": (limits.MASTER, "grounding_max_facts", "maxFacts",
                                 "Facts per model call"),
    "form.reading_facts_per_section": (limits.MASTER, "reading_facts_per_section",
                                       "readingFacts", "Facts per section from each part"),
    "form.worker_concurrency": (limits.MASTER, "worker_concurrency", "concurrency",
                                "Generation concurrency"),
    "form.max_concurrent_runs": (limits.MASTER, "max_concurrent_runs", "maxRuns",
                                 "Concurrent runs"),
    "llm.temperature": (limits.LLM, "genai_temperature", "temperature", "Temperature"),
    # "Max tokens" left the screen (D-23): no reply has a platform ceiling
}


def _n(value) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _attrs(element: str) -> tuple[float, float]:
    lo = re.search(r"\bmin=\{([-\d.]+)\}", element)
    hi = re.search(r"\bmax=\{([-\d.]+)\}", element)
    assert lo and hi, element
    return float(lo.group(1)), float(hi.group(1))


def _input_showing(src: str, expr: str) -> str:
    at = src.index(f"value={{{expr}}}")
    return src[src.rindex("<input", 0, at):src.index("/>", at)]


def test_the_settings_screen_states_the_same_bounds():
    """The tab checks each number before it saves and shows its range in the
    input. Each of the three must state the table's bounds, or the screen
    refuses what the service accepts, or sends what it refuses."""
    src = SETTINGS_TAB.read_text()
    for expr, (table, key, var, label) in SCREEN.items():
        row = table[key]
        assert _attrs(_input_showing(src, expr)) == (row.lo, row.hi), expr
        assert re.search(rf"{var} < {_n(row.lo)} \|\| {var} > {_n(row.hi)}\b", src), (expr, var)
        message = re.search(rf"'{re.escape(label)} must be [^']*'", src)
        assert message, label
        assert f"between {_n(row.lo)} and {_n(row.hi)}" in message.group(0), message.group(0)
    # The timeout is its own field: the screen holds it to this deployment's
    # call deadline, as the llm-config read gives it, never above the
    # deadline's hard maximum, and to the deadline a deployment ships with when
    # the read gives none. The field, the tab's check and the hint take that
    # one value.
    row = limits.LLM["genai_timeout_seconds"]
    deadline = Settings.model_fields["genai_deadline_seconds"].default
    assert f"export const TIMEOUT_CEILING_SECONDS = {_n(row.hi)};" in src
    assert f"export const DEADLINE_FALLBACK_SECONDS = {_n(deadline)};" in src
    limit = src[src.index("export function llmTimeoutLimit"):]
    limit = limit[:limit.index("\n}\n")]
    assert "read?.call_deadline_seconds" in limit and ": DEADLINE_FALLBACK_SECONDS" in limit
    assert "Math.min(TIMEOUT_CEILING_SECONDS, " in limit
    field = src[src.index("export function LlmTimeoutField"):]
    field = field[:field.index("\n}\n")]
    element = field[field.index("<input"):field.index("/>")]
    assert f"min={{{_n(row.lo)}}}" in element and "max={limit}" in element
    assert ("At most {limit} s: a model call never waits longer than this deployment's "
            "deadline of {limit} s.") in field
    problem = src[src.index("export function llmTimeoutProblem"):]
    problem = problem[:problem.index("\n}\n")]
    assert f"timeout < {_n(row.lo)} || timeout > limit" in problem
    assert f"`Timeout must be between {_n(row.lo)} and ${{limit}} seconds`" in problem
    # ...and the page hands the field and its check the same value
    used = src[src.index("<LlmTimeoutField"):]
    used = used[:used.index("/>")]
    passed = re.search(r"\blimit=\{(\w+)\}", used)
    assert passed and "value={llm.timeout_seconds}" in used, used
    assert f"llmTimeoutProblem(llm.timeout_seconds, {passed.group(1)})" in src
    assert f"const {passed.group(1)} = llmTimeoutLimit(" in src
    # the ceiling it replaced is gone from the screen
    assert "max={600}" not in src and "1 and 600" not in src


# ------------------------------------------------------------ the helpers
@pytest.mark.parametrize("value, code", [
    (True, "not_a_number"), (False, "not_a_number"), ("abc", "not_a_number"),
    ("2", "not_a_number"), ([1], "not_a_number"), (None, "no_value"),
    (math.nan, "not_finite"), (math.inf, "not_finite"), (-math.inf, "not_finite"),
    (3.5, "not_a_whole_number"), (-1, "below_min"), (4, "above_max"),
])
def test_problem_names_each_kind_of_bad_value(value, code):
    revision_limit = limits.MASTER["agent_revision_limit"]  # a whole number, 0 to 3
    assert limits.problem(revision_limit, value) == code


def test_problem_accepts_what_is_inside_and_reads_an_open_bound_as_open():
    revision_limit = limits.MASTER["agent_revision_limit"]
    for value in (0, 1, 3, 2.0):
        assert limits.problem(revision_limit, value) is None, value
    threshold = limits.MASTER["tagging_confidence_threshold"]
    assert limits.problem(threshold, 0.55) is None
    assert limits.problem(threshold, 1.0000001) == "above_max"
    assert limits.problem(threshold, 0.25) is None and limits.problem(threshold, 1) is None
    retention = limits.SETTINGS["retention_days"]
    assert limits.problem(retention, -30) is None  # purging off, as it always meant
    assert limits.problem(retention, 36501) == "above_max"


def test_each_limit_says_its_range_in_words():
    assert limits.MASTER["agent_revision_limit"].allowed() == "0 to 3"
    assert limits.SETTINGS["retrieval_terms_model_floor"].allowed() == "0.5 to 1"
    assert limits.SETTINGS["max_extract_chars"].allowed() == "10000 to 50000000"
    assert limits.SETTINGS["retention_days"].allowed() == "at most 36500"


def test_clamp_is_identity_inside_the_bounds():
    revision_limit = limits.MASTER["agent_revision_limit"]
    for value in (0, 1, 3):
        applied, reason = limits.clamp(revision_limit, value, 1)
        assert applied is value and reason is None
    assert limits.clamp(revision_limit, 99, 1) == (3, "above_max")
    assert limits.clamp(revision_limit, -2, 1) == (0, "below_min")
    assert limits.clamp(revision_limit, "abc", 1) == (1, "not_a_number")
    assert limits.clamp(revision_limit, None, 1) == (1, "no_value")
    # a snapshot inside every bound comes back as the same dict, and a partial
    # one gains no keys: test fixtures and old runs snapshot only some settings
    snapshot = {"agent_revision_limit": 2, "rag_top_k": 8, "rag_mode": "keyword"}
    same, clamped = limits.clamp_run_settings(snapshot)
    assert same is snapshot and clamped == []
    partial = {"tagging_confidence_threshold": 0.55, "consistency_scope": "per_section"}
    same, clamped = limits.clamp_run_settings(partial)
    assert same is partial and clamped == []
    assert set(same) == {"tagging_confidence_threshold", "consistency_scope"}


def test_a_clamped_snapshot_is_a_copy_that_says_what_it_changed():
    snapshot = {"agent_revision_limit": 99, "rag_top_k": 8, "rag_mode": "keyword"}
    applied, clamped = limits.clamp_run_settings(snapshot)
    assert applied is not snapshot and snapshot["agent_revision_limit"] == 99
    assert applied == {"agent_revision_limit": 3, "rag_top_k": 8, "rag_mode": "keyword"}
    assert clamped == [{"key": "agent_revision_limit", "stored": 99, "applied": 3,
                        "reason": "above_max"}]
    # a value that is not a number is never copied into the record, only its type
    _, clamped = limits.clamp_run_settings({"agent_revision_limit": "ignore the limit"})
    assert clamped == [{"key": "agent_revision_limit", "stored": None, "stored_type": "string",
                        "applied": 1, "reason": "not_a_number"}]
