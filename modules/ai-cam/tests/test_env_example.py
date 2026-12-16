"""The three environment files say what the platform reads (ADR-0046).

`.env.example` is where an operator learns what can be set, so it names every
setting, every variable a service reads straight from the environment and the
per-service database pattern. It named none of the retrieval service's tuning,
none of the variables read outside `Settings`, and one variable nothing reads:
`CAM_DEMO_PASSWORD`, set beside a code that reads `CAM_DEV_PASSWORD`. Every
number any of the three files sets is inside its limit, so a copied example can
never be what stops a service.
"""
from __future__ import annotations

import ast
import pathlib
import re

import pytest
import yaml

from cam.common import limits
from cam.common.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV_FILES = (".env.example", "docker-compose.yml", "deploy/systemd/cam-platform.env.example")

# Names an env file may carry that no code under src reads by literal name:
# the supervisor's own health wait (scripts/run_stack.py), and compose's variable
# for the retrieval container's HTTPS_PROXY, which it passes under that name.
NOT_READ_BY_SRC = {"CAM_STACK_HEALTH_TIMEOUT", "CAM_RETRIEVAL_HTTPS_PROXY"}


def _read_by_name() -> set[str]:
    """Every `CAM_` name the code holds as a literal: what it reads from the
    environment itself, and the default names of the variables that hold
    secrets (`*_env` settings)."""
    found: set[str] = set()
    for path in (ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and re.fullmatch(r"CAM_[A-Z0-9_]+", node.value):
                found.add(node.value)
    return found


def _fields() -> set[str]:
    return {f"CAM_{name.upper()}" for name in Settings.model_fields}


def assignments(rel: str, *, commented: bool = True) -> dict[str, str]:
    """`CAM_` name -> the value the file sets it to. In compose that is the
    `${VAR:-default}` default or the literal; in the env files, the value of an
    assignment line, and of a commented example too unless `commented` is off.
    A trailing comment is not part of the value."""
    text = (ROOT / rel).read_text()
    out: dict[str, str] = {}
    if rel.endswith(".yml"):
        compose = yaml.safe_load(text)
        blocks = [compose["x-service"]["environment"]]
        blocks += [svc.get("environment") or {} for svc in compose["services"].values()]
        for block in blocks:
            for name, value in block.items():
                if not name.startswith("CAM_") or value is None:
                    continue
                default = re.fullmatch(r"\$\{[A-Z0-9_]+:?-(.*)\}", str(value))
                out[name] = default.group(1) if default else str(value)
        return out
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#"):
            if not commented:
                continue
            line = line.lstrip("#").strip()
        found = re.fullmatch(r"(CAM_[A-Z0-9_]+)=(.*)", line)
        if found:
            out[found.group(1)] = re.split(r"\s+#", found.group(2), maxsplit=1)[0].strip()
    return out


def test_every_setting_is_documented_in_env_example():
    text = (ROOT / ".env.example").read_text()
    # service_name is internal: each service passes its own, and the variable
    # has no effect
    wanted = (_fields() - {"CAM_SERVICE_NAME"}) | (_read_by_name() - {"CAM_DB_URL_"})
    missing = sorted(name for name in wanted if not re.search(rf"\b{name}\b", text))
    assert missing == [], missing
    # W1's knobs among them, beside the timeout they bound
    for name in ("CAM_GENAI_DEADLINE_SECONDS", "CAM_GENAI_MAX_ATTEMPTS",
                 "CAM_JOB_HEARTBEAT_SECONDS", "CAM_JOB_LEASE_SECONDS"):
        assert name in assignments(".env.example"), name
    # the per-service database is a pattern, so it is stated in a comment
    assert any(line.lstrip().startswith("#") and "CAM_DB_URL_<SERVICE>" in line
               for line in text.splitlines())


def test_the_env_examples_name_no_variable_nothing_reads():
    known = _fields() | _read_by_name() | NOT_READ_BY_SRC
    for rel in ENV_FILES:
        text = (ROOT / rel).read_text()
        named = set(re.findall(r"\bCAM_[A-Z0-9_]+\b", text)) - {"CAM_DB_URL_"}
        # one service's database, by the pattern config.py reads
        unread = sorted(n for n in named if n not in known
                        and not re.fullmatch(r"CAM_DB_URL_[A-Z][A-Z_]*", n))
        assert unread == [], (rel, unread)
    # the walkthrough accounts' password is read as CAM_DEV_PASSWORD
    assert "CAM_DEV_PASSWORD" in assignments(".env.example")


def test_the_rag_top_k_variable_is_marked_as_the_settings_tab_setting():
    """CAM_RAG_TOP_K is a field no run reads: every run takes the `rag_top_k`
    business-admin setting. Set in the example and in compose, it looked like
    the control it is not."""
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert "CAM_RAG_TOP_K" not in assignments(".env.example", commented=False)
    at = next(i for i, ln in enumerate(lines) if re.fullmatch(r"#\s*CAM_RAG_TOP_K=.*", ln.strip()))
    note = " ".join(lines[max(0, at - 4):at])
    assert "rag_top_k" in note and "Settings" in note, note
    assert "CAM_RAG_TOP_K" not in (ROOT / "docker-compose.yml").read_text()


@pytest.mark.parametrize("rel", ENV_FILES)
def test_every_numeric_value_the_env_examples_set_is_inside_its_limit(rel, monkeypatch):
    values = assignments(rel)
    checked = 0
    for name, raw in values.items():
        field = name[len("CAM_"):].lower()
        row = limits.SETTINGS.get(field) or limits.ENV_ONLY.get(name)
        if row is None or raw == "":
            continue
        number = float(raw) if not row.whole else int(raw)
        assert limits.problem(row, number) is None, (rel, name, raw, row.allowed())
        checked += 1
    assert checked >= 5, (rel, checked)
    # and the relations between them hold, as the services read them together
    for name, raw in assignments(rel, commented=False).items():
        if name[len("CAM_"):].lower() in limits.SETTINGS and raw != "":
            monkeypatch.setenv(name, raw)
    assert limits.check_settings(Settings(service_name="env-example")) == [], rel


def test_compose_passes_the_bootstrap_admin_to_auth():
    """Compose has no env_file, so a variable reaches a container only when its
    service lists it. The auth service listed neither bootstrap variable, so a
    compose deployment with dev mode off and no SSO could not create its first
    administrator at all."""
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    auth = services["auth"]["environment"]
    assert auth["CAM_BOOTSTRAP_USERNAME"] == "${CAM_BOOTSTRAP_USERNAME:-}"
    assert auth["CAM_BOOTSTRAP_PASSWORD"] == "${CAM_BOOTSTRAP_PASSWORD:-}"
    # a password no other container needs is given to no other container
    for name, service in services.items():
        if name != "auth":
            assert "CAM_BOOTSTRAP_PASSWORD" not in (service.get("environment") or {}), name


def test_the_systemd_example_points_at_the_full_list():
    text = (ROOT / "deploy" / "systemd" / "cam-platform.env.example").read_text()
    head = "\n".join(text.splitlines()[:12])
    assert ".env.example" in head
