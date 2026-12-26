-- Theme O week 4 (BDB w4 lane c): the default-language switch. One row per request to change the platform's DEFAULT
-- language (config-service LanguageDefaultSwitchService): it pins both LANGUAGE records' versions, and a DIFFERENT
-- person approves (both records move in one act) or rejects it. The unique partial index is the database guarantee of
-- at most one PENDING switch on both lines. A new table only. Not borrower-side personal data.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE language_default_switches (id integer, from_language varchar(8) not null, to_language varchar(8) not null,
    from_version integer not null, to_version integer not null, reason varchar(500) not null,
    status varchar(16) not null, requested_by varchar(120) not null, requested_at timestamp not null,
    decided_by varchar(120), decided_at timestamp, decision_comment varchar(500), primary key (id));
CREATE UNIQUE INDEX ux_language_default_switch_pending on language_default_switches (status) WHERE status = 'PENDING';
