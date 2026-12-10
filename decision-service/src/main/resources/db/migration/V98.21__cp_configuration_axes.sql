-- CP configuration depth: the declared axes the consumer used to discard.
--
-- WHY THESE COLUMNS EXIST
-- CP_MASTER templates declare more about a condition than "is it mandatory": whether the desk may
-- amend it (`editable`), how evidence reaches it (`populateMode` / the `prePopulate` toggle), and
-- the authored target to clear it (`targetDays`). config-service's authoring summary tallied those
-- three axes off the template items while ConditionPrecedentService HARDCODED the seeded row to
-- editable=true, populateMode=NOT_APPLICABLE, targetDays=null -- so one governed record carried two
-- answers, and the control the configuration exists to impose ("mandatory must not be removable,
-- non-editable must not be amendable, enforced server-side") did not exist for ANY shipped record.
-- These columns are where the declared values land, so the consumer can stop inventing them.
-- screen_key / section_key carry the (facility type x counterparty type) structure a condition was
-- declared under, so a seeded register can be joined back to the template that produced it.
--
-- VERSION: decision-service's highest applied version is V98.10, and V97 permanently floors this
-- service at 97 (CLAUDE.md). V98.21 is strictly ABOVE that floor and dotted, which is how parallel
-- units of one round stay apart -- out-of-order is false and validate-on-migrate is true, so a
-- version sorting BELOW one a database has applied is a hard startup failure, not a warning. The
-- space beneath V98.21 (V98.11 .. V98.20) is burnt by this choice; that is the known, accepted
-- cost of a dotted claim and the reason it is kept close to the floor rather than parked high.
--
-- SHAPE: pure ADD COLUMN on one table. No rebuild, no index drop -- idx_cp_app_facility and
-- idx_cp_status are untouched and keep serving every existing read.
--
-- NOT NULL + DDL DEFAULT: condition_precedents already holds rows on an existing deployment and
-- SQLite refuses ADD COLUMN ... NOT NULL with no default. The two defaults are the DOCUMENTED
-- defaults of the undeclared axes, so a row seeded before this column existed reads back exactly
-- what the template it came from would mean today -- `editable = 1` because an undeclared editable
-- axis is a template that does not restrict amendment, and `populate_mode = 'NOT_APPLICABLE'`
-- because an undeclared pre-populate toggle is no pre-population.
--
-- NULLABLE where there is no truthful default: target_days, screen_key and section_key are left
-- nullable rather than backfilled. A pre-existing row genuinely has no authored target, and
-- inventing one would put a fabricated date on a register people manage work from; likewise its
-- screen/section is unknown rather than DEFAULT, and claiming DEFAULT would assert it came from a
-- flat template this migration cannot see. added_by / withdrawn_* / amended_* are nullable for the
-- same reason: nobody has withdrawn or amended anything yet, and the human who added a pre-existing
-- CUSTOM condition is recorded only in the append-only audit trail, which this must not restate.
ALTER TABLE condition_precedents ADD COLUMN editable boolean DEFAULT 1 NOT NULL;
ALTER TABLE condition_precedents ADD COLUMN populate_mode varchar(20) DEFAULT 'NOT_APPLICABLE' NOT NULL;
ALTER TABLE condition_precedents ADD COLUMN target_days integer;
ALTER TABLE condition_precedents ADD COLUMN screen_key varchar(60);
ALTER TABLE condition_precedents ADD COLUMN section_key varchar(60);
ALTER TABLE condition_precedents ADD COLUMN added_by varchar(80);
ALTER TABLE condition_precedents ADD COLUMN withdrawn_by varchar(80);
ALTER TABLE condition_precedents ADD COLUMN withdrawn_reason varchar(400);
ALTER TABLE condition_precedents ADD COLUMN withdrawn_at timestamp;
ALTER TABLE condition_precedents ADD COLUMN amended_by varchar(80);
ALTER TABLE condition_precedents ADD COLUMN amended_note varchar(400);
ALTER TABLE condition_precedents ADD COLUMN amended_at timestamp;
