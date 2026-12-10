"""Schema migrations.

The point of these is recoverability: without them a `SCHEMA_VERSION` bump means
a new database file, which is harmless in a demo and unrecoverable once a real
rating has been published, because every table that matters is append-only.

The load-bearing test builds a database from the REAL version-5 schema -- read
out of git history, not hand-written -- puts a case and its rating in it, and
migrates it forward. A migration that passes against a schema I wrote for the
test would prove nothing about the schema that actually shipped.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, migrate                                    # noqa: E402

SCRATCH = os.path.join(ROOT, "var", "migrationtests")

# The commit that shipped schema version 5, so the old schema comes from
# history rather than from a re-typed copy that could disagree with it.
V5_COMMIT = "15e7c8a"


def historical_schema(commit: str) -> str:
    """The db module as it was at `commit`, so its SCHEMA can be executed."""
    return subprocess.run(
        ["git", "show", "%s:api/db.py" % commit],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout


def build_v5(path: str) -> None:
    """A version-5 database, created by executing the version-5 schema."""
    source = historical_schema(V5_COMMIT)
    # The historical module reads __file__ to compute its default db path.
    namespace: dict = {"__name__": "db_v5",
                       "__file__": os.path.join(ROOT, "api", "db.py")}
    exec(compile(source, "db_v5.py", "exec"), namespace)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(namespace["SCHEMA"])
    conn.executescript(namespace["_append_only_triggers"]())
    conn.executescript(namespace["FROZEN_CASE_TRIGGER"])
    conn.execute("INSERT INTO schema_version (version) VALUES (5)")
    conn.commit()
    conn.close()


def seed_v5_rows(path: str) -> None:
    """A case, an assessment run and a rating, so the migration has data to
    preserve rather than an empty shell to walk over."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        INSERT INTO rating_case
            (id, borrower_name, reg_no, entity_id, assessment_date, model_code,
             model_version, config_hash, config_json, created_by, created_at)
        VALUES ('CASE-OLD', 'Legacy Borrower Ltd', 'U1', 'ENT-OLD',
                '2025-03-31', 'CORP_V1', 1, 'deadbeef', '{}', 'analyst.old',
                '2025-04-01T00:00:00Z')
    """)
    conn.execute("""
        INSERT INTO assessment_run (id, case_id, config_hash, mode, status,
                                    started_at)
        VALUES ('RUN-OLD', 'CASE-OLD', 'deadbeef', 'ai_assisted', 'completed',
                '2025-04-01T00:00:00Z')
    """)
    conn.execute("""
        INSERT INTO parameter_assessment
            (run_id, case_id, parameter_code, state, recommended_option,
             rationale)
        VALUES ('RUN-OLD', 'CASE-OLD', 'GOVERNANCE', 'answered', 'B',
                'the legacy rationale')
    """)
    conn.execute("""
        INSERT INTO rating_result
            (case_id, engine_version, config_hash, inputs_json, base_score,
             base_grade, final_grade, pd, publishable, result_json, reason,
             created_by, created_at)
        VALUES ('CASE-OLD', '1.0.0', 'deadbeef', '{}', 61.5, 'BB', 'BB', 0.035,
                1, '{}', 'publish', 'head.old', '2025-04-02T00:00:00Z')
    """)
    conn.commit()
    conn.close()


class Registry(unittest.TestCase):
    """The registry has to stay in step with SCHEMA_VERSION, or a bump silently
    ships without the step that makes it survivable."""

    def test_a_step_exists_for_every_version_up_to_the_current_one(self):
        produced = [to for to, _text, _fn in migrate.MIGRATIONS]
        self.assertEqual(produced, sorted(produced), "steps are out of order")
        self.assertEqual(len(set(produced)), len(produced),
                         "two steps produce the same version")
        self.assertEqual(produced[-1], db.SCHEMA_VERSION,
                         "the last step produces %d but the build is %d -- add "
                         "the missing step rather than bumping the version"
                         % (produced[-1], db.SCHEMA_VERSION))

    def test_the_steps_are_contiguous_from_the_oldest_supported(self):
        produced = [to for to, _text, _fn in migrate.MIGRATIONS]
        expected = list(range(migrate.OLDEST_SUPPORTED + 1,
                              db.SCHEMA_VERSION + 1))
        self.assertEqual(produced, expected)

    def test_every_step_has_a_description(self):
        for to_version, text, _fn in migrate.MIGRATIONS:
            self.assertTrue(text.strip(), to_version)

    def test_the_plan_from_the_current_version_is_empty(self):
        self.assertEqual(migrate.plan(db.SCHEMA_VERSION), [])


class MigratingARealOldDatabase(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH, exist_ok=True)
        self.path = os.path.join(SCRATCH, "v5.db")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                os.remove(self.path + suffix)
        build_v5(self.path)
        seed_v5_rows(self.path)

    def tearDown(self):
        shutil.rmtree(SCRATCH, ignore_errors=True)

    def test_the_fixture_really_is_version_5(self):
        conn = db.connect(self.path)
        try:
            self.assertEqual(migrate.current_version(conn), 5)
            # And it genuinely lacks what later versions added.
            columns = {row["name"] for row in
                       conn.execute("PRAGMA table_info(assessment_run)")}
            self.assertNotIn("scope", columns)
            self.assertNotIn("started_by", columns)
        finally:
            conn.close()

    def test_opening_it_migrates_it_to_the_current_version(self):
        conn = db.open_db(self.path)
        try:
            self.assertEqual(migrate.current_version(conn), db.SCHEMA_VERSION)
        finally:
            conn.close()

    def test_the_data_survives(self):
        conn = db.open_db(self.path)
        try:
            case = conn.execute(
                "SELECT * FROM rating_case WHERE id = 'CASE-OLD'").fetchone()
            self.assertEqual(case["borrower_name"], "Legacy Borrower Ltd")
            rating = conn.execute(
                "SELECT * FROM rating_result WHERE case_id = 'CASE-OLD'"
            ).fetchone()
            self.assertEqual(rating["final_grade"], "BB")
            self.assertEqual(rating["base_score"], 61.5)
            assessment = conn.execute(
                "SELECT * FROM parameter_assessment WHERE case_id = 'CASE-OLD'"
            ).fetchone()
            self.assertEqual(assessment["rationale"], "the legacy rationale")
        finally:
            conn.close()

    def test_a_migrated_database_can_hold_a_config_revision(self):
        """Version 12 adds model_config. An existing database keeps rating on
        its config FILE until someone publishes a revision, so the migration
        invents nothing -- but the table has to be usable, and its triggers
        have to be in place."""
        from api import config_service
        from tests.helpers import raw_config
        conn = db.open_db(self.path)
        try:
            tables = {row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("model_config", tables)
            self.assertIsNone(config_service.published(conn, "CORP_V1"))

            seeded = config_service.seed_from_file(
                conn, "CORP_V1", raw_config(), "2026-09-09T00:00:00Z")
            self.assertEqual(seeded["revision"], 1)
            with self.assertRaises(Exception):
                conn.execute("UPDATE model_config SET notes = 'x' WHERE id = ?",
                             (seeded["id"],))
        finally:
            conn.close()

    def test_the_columns_later_versions_added_are_present(self):
        conn = db.open_db(self.path)
        try:
            runs = {row["name"] for row in
                    conn.execute("PRAGMA table_info(assessment_run)")}
            self.assertIn("scope", runs)
            self.assertIn("started_by", runs)
            params = {row["name"] for row in
                      conn.execute("PRAGMA table_info(parameter_assessment)")}
            self.assertIn("carried_from_run_id", params)
        finally:
            conn.close()

    def test_the_tables_later_versions_added_are_present(self):
        conn = db.open_db(self.path)
        try:
            tables = {row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ("rating_explanation", "app_user", "user_session",
                          "eval_set", "eval_set_member", "eval_run"):
                self.assertIn(table, tables)
        finally:
            conn.close()

    def test_the_append_only_triggers_are_restored_afterwards(self):
        """A migration must not leave a table permanently unprotected."""
        conn = db.open_db(self.path)
        try:
            with self.assertRaises(Exception):
                conn.execute("UPDATE rating_result SET final_grade = 'AAA'")
            with self.assertRaises(Exception):
                conn.execute("DELETE FROM rating_result")
        finally:
            conn.close()

    def test_the_new_tables_are_append_only_too(self):
        conn = db.open_db(self.path)
        try:
            conn.execute("""
                INSERT INTO rating_explanation
                    (rating_id, case_id, document_version, engine_version,
                     config_hash, document_json, created_by, created_at)
                VALUES (1, 'CASE-OLD', 1, '1.0.0', 'deadbeef', '{}', 'x',
                        '2025-04-02T00:00:00Z')
            """)
            with self.assertRaises(Exception):
                conn.execute("UPDATE rating_explanation SET document_json='{}'")
        finally:
            conn.close()

    def test_every_step_is_audited(self):
        conn = db.open_db(self.path)
        try:
            rows = conn.execute("""
                SELECT * FROM audit_event WHERE action = 'schema.migrated'
                ORDER BY id
            """).fetchall()
            self.assertEqual(len(rows), db.SCHEMA_VERSION
                             - migrate.OLDEST_SUPPORTED)
            self.assertEqual(rows[0]["actor"], "migration")
            self.assertIn("rating_explanation", rows[0]["after_json"])
        finally:
            conn.close()

    def test_a_backup_is_written_before_anything_runs(self):
        before = set(os.listdir(SCRATCH))
        conn = db.open_db(self.path)
        conn.close()
        added = set(os.listdir(SCRATCH)) - before
        backups = [name for name in added if ".backup-" in name]
        self.assertTrue(backups, "no backup was written: %s" % added)
        # And the backup is still the OLD version, which is what makes it useful.
        old = db.connect(os.path.join(SCRATCH, sorted(backups)[0]))
        try:
            self.assertEqual(migrate.current_version(old), 5)
        finally:
            old.close()

    def test_migrating_twice_is_a_no_op(self):
        db.open_db(self.path).close()
        conn = db.connect(self.path)
        try:
            result = migrate.migrate(conn, self.path)
            self.assertFalse(result["migrated"])
            self.assertEqual(result["note"], "already current")
        finally:
            conn.close()

    def test_a_dry_run_changes_nothing(self):
        conn = db.connect(self.path)
        try:
            outline = migrate.describe(conn)
            self.assertEqual(outline["version"], 5)
            self.assertEqual(outline["target"], db.SCHEMA_VERSION)
            self.assertEqual(len(outline["steps"]),
                             db.SCHEMA_VERSION - migrate.OLDEST_SUPPORTED)
            self.assertEqual(migrate.current_version(conn), 5)
        finally:
            conn.close()

    def test_opening_with_migrate_false_refuses_and_says_what_to_run(self):
        with self.assertRaises(RuntimeError) as caught:
            db.open_db(self.path, migrate=False)
        self.assertIn("scripts/migrate.py", str(caught.exception))
        conn = db.connect(self.path)
        try:
            self.assertEqual(migrate.current_version(conn), 5,
                             "a refused open must not have changed anything")
        finally:
            conn.close()

    def test_the_cli_migrates_it(self):
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "migrate.py"),
             "--db", self.path],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("migrated", result.stdout)
        conn = db.connect(self.path)
        try:
            self.assertEqual(migrate.current_version(conn), db.SCHEMA_VERSION)
        finally:
            conn.close()

    def test_the_cli_dry_run_changes_nothing(self):
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scripts", "migrate.py"),
             "--db", self.path, "--dry-run"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would apply", result.stdout)
        conn = db.connect(self.path)
        try:
            self.assertEqual(migrate.current_version(conn), 5)
        finally:
            conn.close()


class Refusals(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH, exist_ok=True)
        self.path = os.path.join(SCRATCH, "refuse.db")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(self.path + suffix):
                os.remove(self.path + suffix)

    def tearDown(self):
        shutil.rmtree(SCRATCH, ignore_errors=True)

    def at_version(self, version: int):
        """A FRESH file each time: reusing one meant the second open_db in a
        loop hit the version left behind by the first and refused."""
        path = os.path.join(SCRATCH, "refuse-%d.db" % version)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
        conn = db.open_db(path)
        conn.execute("UPDATE schema_version SET version = ?", (version,))
        conn.commit()
        conn.close()
        self.path = path
        return db.connect(path)

    def test_a_newer_database_is_refused_not_downgraded(self):
        """The tables this protects are append-only and cannot be rewritten, so
        there is no rollback path that does not lose records."""
        conn = self.at_version(db.SCHEMA_VERSION + 3)
        try:
            with self.assertRaises(migrate.MigrationError) as caught:
                migrate.migrate(conn, self.path)
            self.assertIn("newer database", str(caught.exception))
        finally:
            conn.close()

    def test_a_database_older_than_the_oldest_step_is_refused(self):
        conn = self.at_version(2)
        try:
            with self.assertRaises(migrate.MigrationError) as caught:
                migrate.migrate(conn, self.path)
            self.assertIn("predates the migration mechanism",
                          str(caught.exception))
        finally:
            conn.close()

    def test_describe_reports_both_refusals_without_raising(self):
        for version, expected in ((db.SCHEMA_VERSION + 1, "NEWER"),
                                  (1, "oldest migratable")):
            conn = self.at_version(version)
            try:
                self.assertIn(expected, migrate.describe(conn)["note"])
            finally:
                conn.close()


class AddColumnIsIdempotent(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")

    def test_adding_an_existing_column_is_skipped(self):
        """So a step that half-applied can be re-run."""
        self.assertFalse(migrate.add_column(
            self.conn, "assessment_run", "scope", "TEXT"))

    def test_adding_a_new_column_reports_that_it_did(self):
        self.assertTrue(migrate.add_column(
            self.conn, "assessment_run", "a_new_column", "TEXT"))
        self.assertFalse(migrate.add_column(
            self.conn, "assessment_run", "a_new_column", "TEXT"))


class RewritingAnAppendOnlyTable(unittest.TestCase):
    """The one genuinely hard part of migrating this schema: a step that has to
    backfill existing rows is refused by the very triggers that make the table
    trustworthy."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.conn.execute("""
            INSERT INTO rating_case
                (id, borrower_name, entity_id, assessment_date, model_code,
                 model_version, config_hash, config_json, created_by, created_at)
            VALUES ('C1', 'X', 'E1', '2025-03-31', 'M', 1, 'h', '{}', 'a', 't')
        """)
        self.conn.execute("""
            INSERT INTO audit_event (case_id, actor, action, at)
            VALUES ('C1', 'a', 'test', 't')
        """)

    def test_a_rewrite_is_refused_by_default(self):
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE audit_event SET actor = 'b'")

    def test_the_helper_permits_a_rewrite_and_restores_protection(self):
        with migrate.without_append_only_triggers(self.conn):
            self.conn.execute("UPDATE audit_event SET actor = 'b'")
        row = self.conn.execute("SELECT actor FROM audit_event").fetchone()
        self.assertEqual(row["actor"], "b")
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE audit_event SET actor = 'c'")

    def test_protection_is_restored_even_when_the_step_fails(self):
        with self.assertRaises(ValueError):
            with migrate.without_append_only_triggers(self.conn):
                raise ValueError("the step blew up")
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE audit_event SET actor = 'd'")

    def test_every_append_only_table_is_protected_again_afterwards(self):
        with migrate.without_append_only_triggers(self.conn):
            pass
        triggers = {row["name"] for row in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        for table in db.APPEND_ONLY:
            self.assertIn("trg_%s_no_update" % table, triggers)
            self.assertIn("trg_%s_no_delete" % table, triggers)


if __name__ == "__main__":
    unittest.main()
