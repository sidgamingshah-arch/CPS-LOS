"""SQLAlchemy plumbing. Models must remain SQLite + PostgreSQL compatible
(String/Text/Integer/Float/Boolean/DateTime/JSON only) — SQLite for local dev
and tests, PostgreSQL as the production system-of-record (NFR-03).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import logging

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

log = logging.getLogger("cam.db")


class Base(DeclarativeBase):
    pass


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_engine(db_url: str):
    kwargs: dict = {"pool_pre_ping": True}
    if db_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(db_url, **kwargs)


def make_session_factory(engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def drop_columns(engine, table: str, columns: list[str]) -> list[str]:
    """Drop columns a release has RETIRED (idempotent).

    The counterpart to ``ensure_columns``, and needed for the same reason: the ORM
    model is the only schema definition, and ``create_all`` never alters an
    existing table. Removing a mapped column therefore leaves the physical column
    behind — and if it was declared NOT NULL with no server default, which every
    non-optional ``Mapped[str]`` is, the next INSERT omits it and fails the
    constraint. The whole test suite passes while every write on a real database
    fails, because tests build the table fresh.

    ``ALTER TABLE ... DROP COLUMN`` is portable across PostgreSQL and SQLite
    (3.35+, 2021). Where it is refused — an older SQLite, a column under an index
    or a view — the failure is logged and startup continues rather than taking the
    service down: the caller is retiring a field it no longer reads.

    This IS destructive, which ``ensure_columns`` deliberately is not, so call it
    only for a column the release has genuinely removed from the model, and
    expect the data in it to be gone.
    """
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return []
    existing = {c["name"] for c in inspector.get_columns(table)}
    dropped: list[str] = []
    for name in columns:
        if name not in existing:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {name}"))
            dropped.append(name)
        except Exception:  # pragma: no cover - refused by the engine
            log.warning("could not drop retired column %s.%s — writes to this table "
                        "will fail if it is NOT NULL; drop it by hand",
                        table, name, exc_info=True)
    if dropped:
        log.info("schema: dropped retired %s from %s", ", ".join(dropped), table)
    return dropped


def ensure_columns(engine, table: str, columns: dict[str, str]) -> list[str]:
    """Add missing NULLABLE columns to an existing table (idempotent).

    ``Base.metadata.create_all`` creates tables but never alters them, so a
    release that adds a column would otherwise be invisible on a database that
    already exists. This applies only additive, nullable/defaulted
    ``ALTER TABLE ... ADD COLUMN`` statements — portable across SQLite and
    PostgreSQL, and safe to run on every startup. Never drops or retypes
    anything; a destructive change still needs a considered migration.

    ``columns`` maps column name -> column DDL (e.g. {"borrower_id": "VARCHAR(36)"}).
    Returns the columns actually added.
    """
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return []  # create_all will build it with every column
    existing = {c["name"] for c in inspector.get_columns(table)}
    added: list[str] = []
    for name, ddl in columns.items():
        if name in existing:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
            added.append(name)
        except Exception:  # pragma: no cover - raced with another worker, or denied
            log.warning("could not add column %s.%s (continuing)", table, name, exc_info=True)
    if added:
        log.info("schema: added %s to %s", ", ".join(added), table)
    return added


# How long a widen waits for its table's lock (PostgreSQL's `lock_timeout`).
# The ALTER needs an exclusive lock, so it queues behind every session still
# reading the table, and every reader that arrives after it queues behind the
# ALTER: waiting without limit stops the table for as long as the slowest
# reader holds on. Past this the widen fails like any other.
WIDEN_LOCK_TIMEOUT = "10s"
# PostgreSQL's code for a lock wait that ran past `lock_timeout`.
_LOCK_NOT_AVAILABLE = "55P03"


def _lock_timed_out(exc: BaseException) -> bool:
    """Whether a statement failed because its lock wait ran out, as psycopg
    (`sqlstate`) or psycopg2 (`pgcode`) reports it under SQLAlchemy's error."""
    orig = getattr(exc, "orig", None)
    return _LOCK_NOT_AVAILABLE in (getattr(orig, "sqlstate", None), getattr(orig, "pgcode", None))


def widen_columns(engine, table: str, columns: dict[str, int]) -> list[str]:
    """Widen VARCHAR columns an existing PostgreSQL table holds narrower than
    the model now declares (idempotent).

    ``ensure_columns`` never retypes a column, so a model whose ``String(n)``
    grew is invisible on a database created before it: ``create_all`` skips the
    existing table, and every value longer than the old width is refused at
    INSERT. Only PostgreSQL enforces the width; SQLite stores any length, so
    there this does nothing and the tests cannot see the problem it fixes.

    Unlike ``ensure_columns``, a failure here is raised, not logged: the caller
    is a service that must not start on a column it knows will refuse rows.
    Widening a VARCHAR keeps every value and every index, and takes a brief
    exclusive lock on the table. It waits for that lock no longer than
    ``WIDEN_LOCK_TIMEOUT``: a session still holding the table then fails the
    widen, and the log says to let that session finish and start again.

    ``columns`` maps column name -> the width it must hold at least. Returns
    the columns actually widened.
    """
    if engine.dialect.name != "postgresql":
        return []
    inspector = inspect(engine)
    if table not in inspector.get_table_names():
        return []  # create_all will build it at the declared width
    widths = {c["name"]: getattr(c["type"], "length", None)
              for c in inspector.get_columns(table)}
    widened: list[str] = []
    for name, width in columns.items():
        current = widths.get(name)
        if current is None or current >= width:
            continue  # absent, unbounded, or already wide enough
        try:
            with engine.begin() as conn:
                # LOCAL: it holds for the ALTER's own transaction and ends with it
                conn.execute(text(f"SET LOCAL lock_timeout = '{WIDEN_LOCK_TIMEOUT}'"))
                conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {name} "
                                  f"TYPE VARCHAR({width})"))
        except Exception as exc:
            if _lock_timed_out(exc):
                log.error("could not widen %s.%s from VARCHAR(%s) to VARCHAR(%s): another "
                          "session held the table past the %s lock timeout. Refusing to "
                          "start; let that session finish, then start the service again",
                          table, name, current, width, WIDEN_LOCK_TIMEOUT)
            else:
                log.error("could not widen %s.%s from VARCHAR(%s) to VARCHAR(%s); refusing "
                          "to start, because rows longer than the old width would be lost",
                          table, name, current, width)
            raise
        widened.append(name)
    if widened:
        log.info("schema: widened %s in %s", ", ".join(widened), table)
    return widened
