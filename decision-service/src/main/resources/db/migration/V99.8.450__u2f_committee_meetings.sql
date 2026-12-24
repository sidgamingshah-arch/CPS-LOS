-- Week U2 lane f: committee meetings. committee_meetings holds one meeting (its label, date, status, secretary, chair,
-- the COMMITTEE_MEETING_POLICY record id / version and the agenda cap pinned at open, the session window); open_key
-- (<label trimmed, lower-cased>|<date>) is set while the meeting is not CANCELLED and is unique (a committee sits once per
-- date; only a cancellation frees it); reassignments is the JSON list of secretary / chair hand-overs. committee_meeting_items
-- pins each agenda decision (id, reference, label, authority, quorum, router); open_decision_key (the decision id) is
-- set while the item is on a SCHEDULED / IN_SESSION meeting and is unique, so one decision sits on one open meeting.
-- committee_meeting_attendance is one row per (meeting, normalised attendee). committee_minutes holds each minutes
-- version with its rendered html, sha256, inputs fingerprint and DMS document id. (The advisory narrative of Tier 3 is
-- not built: its table is left to that tier's own migration pair.) Staff names and decision references only. New
-- tables only.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE committee_meetings (id integer, title varchar(200), committee_label varchar(120) not null,
    meeting_date varchar(10) not null, status varchar(30) not null, secretary varchar(120) not null,
    chair varchar(120) not null, policy_record_id bigint, policy_version integer, max_agenda_items integer,
    open_key varchar(200), started_at timestamp, ended_at timestamp, reassignments varchar(20000), cancelled_by varchar(120),
    cancel_reason varchar(1000), cancelled_at timestamp, created_at timestamp, updated_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_committee_meetings_open on committee_meetings (open_key);
CREATE INDEX idx_committee_meetings_label on committee_meetings (committee_label);
CREATE TABLE committee_meeting_items (id integer, meeting_id bigint not null, decision_id bigint not null,
    application_reference varchar(60), committee_label varchar(120), required_authority varchar(30),
    quorum_required integer, routed_by varchar(80), approval_gate_stage_key varchar(40), status varchar(20),
    open_decision_key varchar(40), added_by varchar(120), added_at timestamp, removed_by varchar(120),
    removed_reason varchar(1000), removed_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_committee_meeting_items_decision on committee_meeting_items (meeting_id, decision_id);
CREATE UNIQUE INDEX ux_committee_meeting_items_open on committee_meeting_items (open_decision_key);
CREATE TABLE committee_meeting_attendance (id integer, meeting_id bigint not null, attendee_key varchar(120) not null,
    attendee varchar(120), capacity varchar(80), status varchar(20), roles_at_record varchar(1000),
    recorded_by varchar(120), recorded_at timestamp, primary key (id));
CREATE UNIQUE INDEX ux_committee_meeting_attendance on committee_meeting_attendance (meeting_id, attendee_key);
CREATE TABLE committee_minutes (id integer, meeting_id bigint not null, version integer not null, status varchar(20),
    rule varchar(40), sha256 varchar(64), inputs_fingerprint varchar(64), html clob, drafted_by varchar(120),
    drafted_at timestamp, confirmed_by varchar(120), confirmed_at timestamp, document_id bigint, primary key (id));
CREATE UNIQUE INDEX ux_committee_minutes_version on committee_minutes (meeting_id, version);
