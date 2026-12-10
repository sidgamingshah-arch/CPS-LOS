"""Schema migrations.

Without these, a `SCHEMA_VERSION` bump means a new database file -- which is
harmless in a demo and unrecoverable once a real rating has been published,
because every table that matters is append-only and cannot be re-derived.

FOUR RULES, each of which is a decision rather than a default.

**Forward only, one version at a time.** Each step declares the version it
produces, and the runner applies them in order. There is no down-migration: the
schema exists to protect records that cannot be rewritten, so a rollback path
would be a way to lose them.

**A step and its version bump share one transaction.** A failure therefore
leaves the recorded version untouched rather than half-applied, so re-running
resumes from the last good version instead of skipping a step.

**A file database is copied before anything runs.** DDL inside a transaction is
mostly safe in sqlite, but "mostly" is the wrong standard for published ratings.
The backup path is printed and returned.

**Every step is audited.** `audit_event` is append-only, so the record of what
was migrated, when, and from which version cannot later be tidied up.

A migration that needs to REWRITE rows in an append-only table will be refused
by that table's trigger. `without_append_only_triggers` exists for exactly that
case: the triggers are recreated from code on every `initialise`, so dropping
them for the duration of a step is safe and is not a way to bypass the
guarantee outside one.
"""
import os
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Callable, List, Optional, Sequence, Tuple

from . import db


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _columns(conn, table: str) -> set:
    return {row["name"] for row in
            conn.execute("PRAGMA table_info(%s)" % table)}


def add_column(conn, table: str, column: str, definition: str) -> bool:
    """`ALTER TABLE ... ADD COLUMN`, skipped when the column is already there.

    Idempotent so a partially-applied step can be re-run. ALTER is DDL, so the
    append-only triggers -- which fire on UPDATE and DELETE -- do not block it.
    """
    if column in _columns(conn, table):
        return False
    conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, definition))
    return True


@contextmanager
def without_append_only_triggers(conn):
    """Drop the append-only triggers for the duration of a step, then restore.

    For a migration that has to rewrite existing rows -- backfilling a column
    from another table, say -- which the triggers would otherwise refuse. They
    are recreated from `db._append_only_triggers()`, the same source
    `initialise` uses, so this cannot leave a table permanently unprotected.
    """
    names = [row["name"] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' "
        "AND (name LIKE 'trg_%_no_update' OR name LIKE 'trg_%_no_delete')")]
    for name in names:
        conn.execute("DROP TRIGGER IF EXISTS %s" % name)
    try:
        yield conn
    finally:
        conn.executescript(db._append_only_triggers())


# ── the steps ────────────────────────────────────────────────────────────────
# Only what CREATE TABLE IF NOT EXISTS cannot do for itself. New tables, indexes
# and triggers are created by db.initialise after the steps run, so a step is
# needed only for a column added to an existing table or for data movement.
def _to_6(conn) -> List[str]:
    # rating_explanation is a new table; initialise creates it.
    return ["rating_explanation created by the schema"]


def _to_7(conn) -> List[str]:
    done = []
    if add_column(conn, "assessment_run", "scope", "TEXT"):
        done.append("assessment_run.scope added")
    if add_column(conn, "assessment_run", "started_by",
                  "TEXT NOT NULL DEFAULT ''"):
        done.append("assessment_run.started_by added")
    if add_column(conn, "parameter_assessment", "carried_from_run_id",
                  "TEXT REFERENCES assessment_run(id)"):
        done.append("parameter_assessment.carried_from_run_id added")
    return done


def _to_8(conn) -> List[str]:
    # app_user and user_session are new tables.
    return ["app_user and user_session created by the schema"]


def _to_9(conn) -> List[str]:
    # eval_set, eval_set_member and eval_run are new tables.
    return ["eval_set, eval_set_member and eval_run created by the schema"]


def _to_10(conn) -> List[str]:
    done = []
    for column, definition in (
        ("keyed_outcome", "TEXT"),
        ("keyed_detail", "TEXT NOT NULL DEFAULT ''"),
        ("keyed_reason", "TEXT NOT NULL DEFAULT ''"),
    ):
        if add_column(conn, "analyst_decision", column, definition):
            done.append("analyst_decision.%s added" % column)
    return done


def _to_11(conn) -> List[str]:
    done = []
    if add_column(conn, "llm_call", "prompt_template_id",
                  "TEXT REFERENCES prompt_template(id)"):
        done.append("llm_call.prompt_template_id added")
    done.append("prompt_policy and prompt_template created by the schema")
    return done


def _to_12(conn) -> List[str]:
    """The tier-3 config revision table.

    Nothing to backfill. An existing database keeps rating on its config FILE
    until someone publishes a revision -- config_service.effective_config falls
    back to the file exactly as effective_policy does -- so there is no
    synthetic revision 1 to invent here. Revision 1 is registered from the file
    the first time the service asks for it, which keeps the seeded row's hash
    equal to the file's rather than to whatever this migration guessed.
    """
    return ["model_config created by the schema"]


def _to_13(conn) -> List[str]:
    """Entity attributes the portfolio and peer views need.

    Nullable and not backfilled: a case opened before this migration has no
    industry, and guessing one from the borrower name would put it in a peer
    set it does not belong to. The screens show "not set" instead.
    """
    done = []
    for column, definition in (("industry", "TEXT"),
                               ("exposure_cr", "REAL")):
        if add_column(conn, "rating_case", column, definition):
            done.append("rating_case.%s added" % column)
    return done


def _to_14(conn) -> List[str]:
    """How a page's text was obtained.

    Backfilled as 'text_layer' rather than NULL: every page that exists
    before this migration WAS read out of a file, because OCR did not exist
    until now. NULL would say "unknown" about pages whose provenance is in
    fact certain, and an audit column that reads unknown where it is known is
    worse than no column.
    """
    done = []
    columns = {row["name"] for row in
               conn.execute("PRAGMA table_info(doc_page)")}
    if "source" not in columns:
        conn.execute("ALTER TABLE doc_page ADD COLUMN source TEXT NOT NULL "
                     "DEFAULT 'text_layer'")
        done.append("doc_page.source added, existing pages set to text_layer")
    if "ocr_provider" not in columns:
        conn.execute("ALTER TABLE doc_page ADD COLUMN ocr_provider TEXT")
        done.append("doc_page.ocr_provider added")
    return done


def _to_15(conn) -> List[str]:
    """How much admissible evidence the prompt could not fit.

    Zero is the right backfill, and it is a fact rather than a default: runs
    before this migration applied no budget, so every admissible item was in
    the prompt and nothing was held back. Recording 0 says exactly that.
    """
    done = []
    columns = {row["name"] for row in
               conn.execute("PRAGMA table_info(parameter_assessment)")}
    if "evidence_withheld" not in columns:
        conn.execute("ALTER TABLE parameter_assessment ADD COLUMN "
                     "evidence_withheld INTEGER NOT NULL DEFAULT 0")
        done.append("parameter_assessment.evidence_withheld added; earlier "
                    "runs were unbudgeted, so 0 is what happened")
    return done


def _to_16(conn) -> List[str]:
    """Where the ledger stood when each answer was produced.

    NOT backfilled, and that is the correct answer rather than a gap. Every
    row that exists before this migration was produced before the prompt
    budget (migration 15), when the evidence list offered to a factor was ALL
    of it -- so for those rows "available but not offered" already means
    "arrived after", exactly, and a NULL horizon tells the reader to use that
    rule. Inventing a horizon for them from the run's timestamp would replace
    an exact answer with a guess about a clock.
    """
    done = []
    columns = {row["name"] for row in
               conn.execute("PRAGMA table_info(parameter_assessment)")}
    if "evidence_horizon" not in columns:
        conn.execute("ALTER TABLE parameter_assessment ADD COLUMN "
                     "evidence_horizon INTEGER")
        done.append("parameter_assessment.evidence_horizon added; earlier "
                    "rows stay NULL, which means every available item that "
                    "was not offered arrived after")
    return done


def _to_17(conn) -> List[str]:
    """The page index, and what chose each answer's context.

    The three index tables are created by the schema. The column is NOT
    backfilled, for the reason migration 16 gives: every row before this was
    chosen by word overlap, because nothing else existed, and NULL tells the
    reader exactly that. Writing 'words' into them would be the same fact
    stated less precisely -- and would also stamp it on numeric factors,
    which no retrieval ever ran for.
    """
    done = ["page_index_run, page_note and page_tag created by the schema"]
    if add_column(conn, "parameter_assessment", "retrieval_basis", "TEXT"):
        done.append("parameter_assessment.retrieval_basis added; earlier rows "
                    "stay NULL, which means word overlap chose their context")
    return done


Step = Tuple[int, str, Callable[[sqlite3.Connection], List[str]]]

MIGRATIONS: Sequence[Step] = (
    (6, "store an explanation for every published rating", _to_6),
    (7, "scope and carry-forward on assessment runs", _to_7),
    (8, "users and sessions", _to_8),
    (9, "eval sets, members and runs", _to_9),
    (10, "analyst-keyed answers for unscoreable numeric parameters", _to_10),
    (11, "versioned tier-2 prompt policy and composed prompt templates", _to_11),
    (12, "tier-3 parameter config revisions, authored as a workbook", _to_12),
    (13, "entity industry and exposure, for the portfolio and peer views",
     _to_13),
    (14, "how each page's text was obtained: text layer or OCR", _to_14),
    (15, "how much admissible evidence the prompt could not fit", _to_15),
    (16, "where the evidence ledger stood when each answer was produced",
     _to_16),
    (17, "a page index read by the model, and what chose each answer's "
         "context", _to_17),
)

# The oldest version these steps can start from. Anything older predates the
# migration mechanism and cannot be upgraded, which is said plainly rather than
# attempted and half-done.
OLDEST_SUPPORTED = 5


def current_version(conn) -> Optional[int]:
    existing = conn.execute("""
        SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'
    """).fetchone()
    if not existing:
        return None
    row = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    return None if row is None else int(row["version"])


def plan(from_version: int) -> List[Step]:
    return [step for step in MIGRATIONS if step[0] > from_version]


class MigrationError(RuntimeError):
    pass


def describe(conn) -> dict:
    """What migrating this database would do, without doing it."""
    version = current_version(conn)
    if version is None:
        return {"version": None, "target": db.SCHEMA_VERSION, "steps": [],
                "note": "new database; the schema is created directly"}
    if version == db.SCHEMA_VERSION:
        return {"version": version, "target": db.SCHEMA_VERSION, "steps": [],
                "note": "already current"}
    if version > db.SCHEMA_VERSION:
        return {"version": version, "target": db.SCHEMA_VERSION, "steps": [],
                "note": "database is NEWER than this build; refusing"}
    if version < OLDEST_SUPPORTED:
        return {"version": version, "target": db.SCHEMA_VERSION, "steps": [],
                "note": "older than the oldest migratable version (%d)"
                        % OLDEST_SUPPORTED}
    return {
        "version": version, "target": db.SCHEMA_VERSION,
        "steps": [{"to_version": to, "description": text}
                  for to, text, _fn in plan(version)],
        "note": "",
    }


def backup(path: str) -> Optional[str]:
    """Copy the database beside itself before migrating. None for :memory:."""
    if not path or path == ":memory:" or not os.path.isfile(path):
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = "%s.backup-%s" % (path, stamp)
    # Copy the WAL and shared-memory files too, or the copy can be missing the
    # most recent commits.
    shutil.copy2(path, target)
    for suffix in ("-wal", "-shm"):
        if os.path.isfile(path + suffix):
            shutil.copy2(path + suffix, target + suffix)
    return target


def migrate(conn, path: Optional[str] = None,
            make_backup: bool = True) -> dict:
    """Bring `conn` up to db.SCHEMA_VERSION. Returns what was done."""
    version = current_version(conn)
    if version is None:
        return {"migrated": False, "from": None, "to": db.SCHEMA_VERSION,
                "applied": [], "backup": None,
                "note": "new database; nothing to migrate"}
    if version == db.SCHEMA_VERSION:
        return {"migrated": False, "from": version, "to": version,
                "applied": [], "backup": None, "note": "already current"}
    if version > db.SCHEMA_VERSION:
        raise MigrationError(
            "database is schema version %d but this build is %d. A newer "
            "database in an older build is refused rather than downgraded: "
            "the tables this protects are append-only and cannot be rewritten."
            % (version, db.SCHEMA_VERSION))
    if version < OLDEST_SUPPORTED:
        raise MigrationError(
            "database is schema version %d, older than the oldest version "
            "these migrations start from (%d). It predates the migration "
            "mechanism and cannot be upgraded."
            % (version, OLDEST_SUPPORTED))

    steps = plan(version)
    if not steps:
        raise MigrationError(
            "no migration step produces version %d from %d; the step registry "
            "is incomplete." % (db.SCHEMA_VERSION, version))
    if steps[-1][0] != db.SCHEMA_VERSION:
        raise MigrationError(
            "the last migration step produces version %d but this build is %d; "
            "add the missing step rather than bumping the version."
            % (steps[-1][0], db.SCHEMA_VERSION))

    backup_path = backup(path) if make_backup else None
    applied = []
    started_from = version

    for to_version, description, run in steps:
        # The step and its version bump share one transaction, so a failure
        # leaves the recorded version untouched and re-running resumes here.
        with db.tx(conn):
            notes = run(conn)
            conn.execute("UPDATE schema_version SET version = ?", (to_version,))
            conn.execute("""
                INSERT INTO audit_event
                    (case_id, actor, action, entity_type, entity_id, after_json, at)
                VALUES (NULL, 'migration', 'schema.migrated', 'schema', ?, ?, ?)
            """, (str(to_version), db.as_json({
                "from": version, "to": to_version,
                "description": description, "changes": notes,
            }), _now()))
        applied.append({"to_version": to_version, "description": description,
                        "changes": notes})
        version = to_version

    return {"migrated": True, "from": started_from, "to": version,
            "applied": applied, "backup": backup_path, "note": ""}
