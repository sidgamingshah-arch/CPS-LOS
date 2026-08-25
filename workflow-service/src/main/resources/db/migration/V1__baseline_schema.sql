-- Flyway baseline for workflow-service.
--
-- GENERATED from the schema Hibernate's ddl-auto=update produced from this service's
-- entities, so V1 and the entity model start in exact agreement. Do NOT hand-edit: to change
-- the schema, add a NEW versioned migration (V2__...sql, V3__...sql) alongside the entity change.
--
-- Why this file exists: ddl-auto=update was the ONLY migration path, and SQLite REFUSES
-- "ALTER TABLE ... ADD COLUMN <x> NOT NULL" with no default on a table that already holds rows.
-- Hibernate logged that refusal at WARN and started anyway, so the service booted "healthy" and
-- then 500'd on every read/write touching the missing column. A versioned migration makes the
-- ALTER explicit and reviewable, and a failed one aborts startup instead of being swallowed.
--
-- On an EXISTING database this file is never executed: baseline-on-migrate stamps it as already
-- applied (the schema is already there). On a fresh database it creates everything.


-- 14 tables
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE queue_cursors (id integer, last_index integer not null, queue_key varchar(60) not null unique, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));
CREATE TABLE work_item_events (id integer, actor varchar(80), actor_type varchar(10), occurred_at timestamp, event varchar(20) not null, note varchar(400), work_item_ref varchar(20) not null, primary key (id));
CREATE TABLE work_items (id integer, assignee varchar(80), auto_lapse_after_hours integer, created_at timestamp, created_by varchar(80), dedupe_key varchar(80), due_at timestamp, join_group_id varchar(20), join_policy varchar(20), payload varchar(4000), priority integer not null, queue_key varchar(60), rework_cycle integer not null, sla_breached boolean, sla_hours integer, status varchar(20) not null, subject_ref varchar(60) not null, subject_type varchar(40) not null, task_ref varchar(20) not null unique, task_type varchar(60) not null, updated_at timestamp, primary key (id));
CREATE TABLE workflow_instances (id integer, application_reference varchar(30) not null unique, completed_at timestamp, created_at timestamp, current_stage_key varchar(40), definition_code varchar(80), definition_version integer, jurisdiction varchar(20), segment varchar(40), sla_breached boolean not null, started_at timestamp, status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE workflow_stage_states (id integer, ai_allowed boolean not null, auto_advance_after_hours integer, auto_lapse_after_hours integer, auto_lapse_to_status varchar(20), autonomy varchar(4), blocked_reason varchar(400), completed_at timestamp, completed_by varchar(80), completed_by_type varchar(10), entered_at timestamp, human_gate boolean not null, instance_id bigint not null, join_policy varchar(20), label varchar(120) not null, note varchar(400), ordinal integer not null, parallel_group varchar(40), queue_key varchar(60), sla_breached boolean not null, sla_due_at timestamp, sla_hours integer not null, stage_key varchar(40) not null, status varchar(20) not null, primary key (id));
CREATE TABLE workflow_transitions (id integer, actor varchar(80), actor_type varchar(10), from_stage_key varchar(40), instance_id bigint not null, kind varchar(20), note varchar(400), occurred_at timestamp, to_stage_key varchar(40), primary key (id));

-- 31 indexes
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_wf_stage_sla on workflow_stage_states (sla_breached);
CREATE INDEX idx_wf_stage_status on workflow_stage_states (status);
CREATE INDEX idx_wf_status on workflow_instances (status);
CREATE INDEX idx_wf_tx_instance on workflow_transitions (instance_id, id);
CREATE INDEX idx_wi_assignee on work_items (assignee, status);
CREATE INDEX idx_wi_dedupe on work_items (subject_type, subject_ref, task_type, dedupe_key);
CREATE INDEX idx_wi_join on work_items (join_group_id);
CREATE INDEX idx_wi_queue on work_items (queue_key, status);
CREATE INDEX idx_wi_subject on work_items (subject_type, subject_ref);
CREATE INDEX idx_wie_ref on work_item_events (work_item_ref, id);
