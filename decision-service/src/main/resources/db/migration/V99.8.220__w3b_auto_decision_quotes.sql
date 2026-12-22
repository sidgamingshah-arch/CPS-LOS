-- BDB week 3 lane b (H.7): the indicative automated-decision quote. One new append-only table; no existing row is
-- touched. A quote is never a decision. Twin of the PostgreSQL line (same version, same description).
CREATE TABLE auto_decision_quotes (id integer, reference varchar(40), quoted_by varchar(120) not null,
    jurisdiction varchar(40) not null, scheme_code varchar(80), outcome varchar(30) not null,
    pack_code varchar(120), pack_version integer, pack_mode varchar(30), fingerprint varchar(64) not null,
    subject_ref varchar(60), inputs clob, pins clob, result clob, created_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_auto_quote_reference on auto_decision_quotes (reference);
CREATE INDEX idx_auto_quote_quoted_by on auto_decision_quotes (quoted_by, created_at);
