"""Removing a mapped column is not the same as removing a column.

The ORM model is the only schema definition here, and `create_all` never alters
an existing table. So deleting `booking_country` from the model left the physical
column behind — and because every non-optional `Mapped[str]` is NOT NULL with no
server default, the next INSERT omitted it and failed the constraint.

The whole test suite passed. Tests build the table fresh, so the column they had
just stopped writing was never there to be violated. Reproduced against a copy of
a real development database: `POST /api/cases` → `IntegrityError: NOT NULL
constraint failed: cases.booking_country`, on every transaction, on every
deployment that had ever run the previous release.

`drop_columns` is the counterpart to `ensure_columns`, and this file is the guard
that the retirement is actually performed rather than merely intended.
"""
from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import inspect, text

from cam.common.db import drop_columns, ensure_columns, make_engine

ROOT = pathlib.Path(__file__).resolve().parents[1]


@pytest.fixture()
def legacy(tmp_path):
    """A table carrying a NOT NULL column the model no longer maps."""
    engine = make_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE cases ("
                          "id VARCHAR(36) NOT NULL PRIMARY KEY, "
                          "borrower_name VARCHAR(256) NOT NULL, "
                          "booking_country VARCHAR(16) NOT NULL, "
                          "exposure_countries JSON)"))
        conn.execute(text("INSERT INTO cases VALUES ('c1', 'Acme', 'ae', '[\"ae\"]')"))
    return engine


def _columns(engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns("cases")}


def test_a_retired_column_is_dropped(legacy):
    assert "booking_country" in _columns(legacy)
    assert drop_columns(legacy, "cases", ["booking_country"]) == ["booking_country"]
    assert "booking_country" not in _columns(legacy)


def test_the_rows_survive_the_drop(legacy):
    """It removes a column, not the table. The transactions a bank has already
    booked are not collateral."""
    drop_columns(legacy, "cases", ["booking_country"])
    with legacy.begin() as conn:
        rows = conn.execute(text("SELECT id, borrower_name, exposure_countries "
                                 "FROM cases")).all()
    assert rows == [("c1", "Acme", '["ae"]')]


def test_a_write_that_omits_the_column_succeeds_afterwards(legacy):
    """The defect itself, in miniature: before the drop this INSERT fails."""
    stmt = text("INSERT INTO cases (id, borrower_name, exposure_countries) "
                "VALUES ('c2', 'Beta', '[\"sa\"]')")
    with pytest.raises(Exception) as failed:
        with legacy.begin() as conn:
            conn.execute(stmt)
    assert "NOT NULL" in str(failed.value)

    drop_columns(legacy, "cases", ["booking_country"])
    with legacy.begin() as conn:
        conn.execute(stmt)          # no exception
    assert "booking_country" not in _columns(legacy)


def test_it_is_idempotent_and_safe_on_a_fresh_database(legacy, tmp_path):
    """It runs on every startup, so the second call must be a no-op — and on a
    database where the table does not exist yet it must not raise, because
    `create_all` builds it with the right shape anyway."""
    assert drop_columns(legacy, "cases", ["booking_country"]) == ["booking_country"]
    assert drop_columns(legacy, "cases", ["booking_country"]) == []
    assert drop_columns(legacy, "cases", ["never_existed"]) == []

    empty = make_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    assert drop_columns(empty, "cases", ["booking_country"]) == []


def test_it_does_not_disturb_the_columns_it_was_not_asked_about(legacy):
    before = _columns(legacy)
    drop_columns(legacy, "cases", ["booking_country"])
    assert _columns(legacy) == before - {"booking_country"}


def test_ensure_columns_is_still_purely_additive(legacy):
    """The two are deliberately separate: `ensure_columns` runs on every startup
    of every service and must never be able to destroy anything, whatever it is
    handed."""
    added = ensure_columns(legacy, "cases", {"exposure_countries": "JSON",
                                             "new_field": "VARCHAR(8)"})
    assert added == ["new_field"]                 # the existing one is left alone
    assert "booking_country" in _columns(legacy)  # nothing is ever removed
    # the SQL it actually executes, not its prose about not dropping things
    import ast
    import inspect as _inspect

    tree = ast.parse(_inspect.getsource(ensure_columns))
    executed = [ast.unparse(node) for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and getattr(node.func, "attr", "") == "execute"]
    assert executed, "ensure_columns executes no SQL — the test is not looking at it"
    for statement in executed:
        assert "ADD COLUMN" in statement, statement
        assert "DROP" not in statement.upper(), statement


# ------------------------------------------------ the retirement is wired up
def test_the_document_service_retires_the_column_at_startup():
    """A helper nothing calls is a helper that fixes nothing. This is the service
    that owned the column."""
    source = (ROOT / "src" / "cam" / "services" / "document" / "main.py").read_text()
    startup = source[source.index("def startup()"):source.index("def startup()") + 2500]
    assert 'drop_columns(engine, "cases", ["booking_country"])' in startup
    # ...and after create_all, which would otherwise not have built the table yet
    assert startup.index("create_all") < startup.index("drop_columns")


def test_the_model_really_no_longer_maps_it():
    """If it came back, the drop would fight the ORM on every startup."""
    from cam.services.document.models import Case
    assert "booking_country" not in Case.__table__.columns
