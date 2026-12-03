-- E1 (document integrity): helix-common's DMS scans and checks every stored document and keeps the result per
-- document — the malware scan, the tamper / certificate / validity checks that ran, and the advisory findings with
-- their evidence. New tables only (no existing row is touched); the same migration ships in every service that
-- includes helix-common. A document stored before this migration has no report and reads NOT_CHECKED.
CREATE TABLE document_integrity_report (id integer, stored_document_id bigint not null, subject_type varchar(60),
    subject_ref varchar(120), filename varchar(260), sha256 varchar(64), uploaded_by varchar(120),
    scan_status varchar(24) not null, scan_provider varchar(24), scan_label varchar(300), scan_signature varchar(160),
    scan_detail varchar(400), status varchar(24) not null, finding_count integer default 0 not null,
    open_count integer default 0 not null, document_kind varchar(40), validity varchar(2000), checks varchar(2000),
    text_method varchar(24), text_note varchar(300), advisory boolean default 1 not null, checked_at timestamp,
    rejected_by varchar(120), rejected_reason varchar(500), rejected_at timestamp, released_by varchar(120),
    released_reason varchar(500), released_at timestamp, primary key (id));
CREATE UNIQUE INDEX idx_integrity_report_doc on document_integrity_report (stored_document_id);
CREATE INDEX idx_integrity_report_subject on document_integrity_report (subject_ref);
CREATE TABLE document_integrity_finding (id integer, report_id bigint not null, stored_document_id bigint not null,
    category varchar(20) not null, code varchar(60) not null, severity varchar(10) not null, title varchar(400) not null,
    evidence varchar(4000), blocking boolean default 0 not null, advisory boolean default 1 not null,
    status varchar(24) not null, dispositioned_by varchar(120), disposition_reason varchar(500),
    dispositioned_at timestamp, created_at timestamp, primary key (id));
CREATE INDEX idx_integrity_finding_report on document_integrity_finding (report_id);
CREATE INDEX idx_integrity_finding_doc on document_integrity_finding (stored_document_id);
