-- Flyway baseline for limit-service.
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


-- 16 tables
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE country_limits (id integer, country varchar(5) not null, currency varchar(5) not null, external_rating varchar(30), next_review_date date, outstanding float not null, overall_limit float not null, status varchar(20) not null, updated_at timestamp, validity_date date, primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE department_limits (id integer, cash_collateral float not null, country varchar(5) not null, currency varchar(5) not null, department varchar(30) not null, gross_osuc float not null, indirect_risk float not null, dept_limit float not null, sell_down float not null, settlement_limit float not null, status varchar(20) not null, tenor1to3y float not null, tenor3to5y float not null, tenor_gt5y float not null, tenor_lt1y float not null, updated_at timestamp, primary key (id));
CREATE TABLE fi_transactions (id integer, amount float not null, approved_by varchar(255), approved_rate float, base_amount float not null, booking_unit varchar(255), breaches_limit boolean not null, cash_margin float not null, cif varchar(30) not null, country varchar(5) not null, currency varchar(5) not null, decided_at timestamp, department varchar(30) not null, facility_type varchar(40) not null, fid varchar(30) not null unique, line_id varchar(30) not null, maturity_date date, product_processor varchar(255), rejected_reason varchar(255), status varchar(20) not null, submitted_at timestamp, submitted_by varchar(255), transaction_ref varchar(255), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE limit_eod_runs (id integer, completed_at timestamp, fx_snapshot varchar(1000), revaluation_delta_base float not null, revalued_count integer not null, run_by varchar(255) not null, run_date date not null, total_nodes integer not null, variance_count integer not null, primary key (id));
CREATE TABLE limit_nodes (id integer, application_ref varchar(255), base_amount numeric(22,2), cif varchar(30) not null, classification varchar(255), code varchar(60) not null, country varchar(255), created_at timestamp, cumulative_drawn numeric(22,2), currency varchar(5) not null, expiry_date date, facility_cover float not null, facility_ref varchar(255), fungible boolean not null, group_id bigint, interchangeable_group varchar(255), level integer not null, ordinal integer not null, outstanding numeric(22,2), parent_id bigint, product_type varchar(255), reference varchar(30) not null unique, reserved numeric(22,2), revolving boolean not null, root_id bigint, sanctioned_amount numeric(22,2) not null, sector varchar(255), segment varchar(255), seniority varchar(255), status varchar(20) not null, tenor_months integer, updated_at timestamp, primary key (id));
CREATE TABLE limit_reconciliation_variances (id integer, code varchar(40) not null, computed float not null, field varchar(20) not null, node_id bigint not null, recorded float not null, run_id bigint not null, scope varchar(20) not null, variance float not null, primary key (id));
CREATE TABLE limit_revaluations (id integer, code varchar(40) not null, currency varchar(5) not null, delta float not null, fx_rate float not null, new_base float not null, node_id bigint not null, old_base float not null, run_id bigint not null, sanctioned_amount float not null, primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));
CREATE TABLE utilisations (id integer, action varchar(20) not null, amount numeric(22,2) not null, base_amount numeric(22,2), cif varchar(30) not null, created_at timestamp, currency varchar(5) not null, limit_node_id bigint not null, message varchar(255), override_applied boolean not null, product_processor varchar(255), status varchar(20) not null, transaction_ref varchar(255), primary key (id));

-- 33 indexes
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_eod_date on limit_eod_runs (run_date);
CREATE INDEX idx_fitx_cif on fi_transactions (cif);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_limit_cif on limit_nodes (cif);
CREATE INDEX idx_limit_parent on limit_nodes (parent_id);
CREATE INDEX idx_limit_root on limit_nodes (root_id);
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
CREATE INDEX idx_recon_node on limit_reconciliation_variances (node_id);
CREATE INDEX idx_recon_run on limit_reconciliation_variances (run_id);
CREATE INDEX idx_reval_node on limit_revaluations (node_id);
CREATE INDEX idx_reval_run on limit_revaluations (run_id);
CREATE INDEX idx_util_cif on utilisations (cif);
CREATE INDEX idx_util_node on utilisations (limit_node_id);
CREATE INDEX idx_util_txnref on utilisations (transaction_ref);
