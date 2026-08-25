-- Flyway baseline for portfolio-service.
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


-- 21 tables
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE corrective_actions (id integer, application_reference varchar(30) not null, closed_at timestamp, closed_by varchar(255), closure_comment varchar(255), created_at timestamp, criticality varchar(20) not null, description clob not null, escalation_days_after integer not null, owner varchar(255) not null, raised_by varchar(255) not null, reminder_days_before integer not null, responded_at timestamp, responded_by varchar(255), response clob, response_doc_ref varchar(255), signal_id bigint, status varchar(20) not null, target_date date not null, updated_at timestamp, primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE drawing_power_assessments (id integer, advisory boolean not null, application_reference varchar(60) not null, capped boolean not null, components varchar(2000), created_at timestamp, creditors float not null, currency varchar(255), debtor_ageing_days integer default 0 not null, debtor_margin_pct float not null, debtors float not null, debtors_over90days float default 0 not null, drawing_power float not null, eligible_debtors float default 0 not null, facility_classification varchar(40), facility_ref varchar(60) not null, facility_type varchar(60), outstanding float not null, provisioning_pack_code varchar(255), provisioning_pack_version integer not null, sanctioned_limit float not null, shortfall float not null, stock float not null, stock_margin_pct float not null, primary key (id));
CREATE TABLE ecl_results (id integer, application_reference varchar(30) not null, created_at timestamp, doubtful_age_band varchar(4), ead float not null, ecl float not null, irac_class varchar(255), irac_provision float not null, irac_provision_rate float not null, lgd float not null, macro_overlay float not null, pd12m float not null, pd_lifetime float not null, provisioning_pack_code varchar(255), provisioning_pack_version integer not null, reported_provision float not null, reported_provision_policy varchar(255), restructure_floor_applied boolean not null, secured_portion float not null, secured_provision float not null, sma_class varchar(6), stage varchar(10) not null, trace varchar(8000), unsecured_portion float not null, unsecured_provision float not null, primary key (id));
CREATE TABLE escrow_accounts (id integer, created_at timestamp not null, created_by varchar(120) not null, currency varchar(8) not null, escrow_ref varchar(40) not null, opening_balance float not null, purpose varchar(240), status varchar(20) not null check (status in ('ACTIVE','CLOSED')), subject_ref varchar(120), subject_type varchar(60), updated_at timestamp not null, primary key (id));
CREATE TABLE escrow_budget_lines (id integer, account_ref varchar(40) not null, active boolean not null, budgeted_amount float not null, budget_category varchar(80) not null, created_at timestamp not null, created_by varchar(120) not null, effective_from date, note varchar(500), version_no integer not null, primary key (id));
CREATE TABLE escrow_transactions (id integer, account_ref varchar(40) not null, amount float not null, created_at timestamp not null, direction varchar(10) not null check (direction in ('CREDIT','DEBIT')), memo varchar(500), posted_by varchar(120) not null, tagged_category varchar(80), value_date date, primary key (id));
CREATE TABLE ews_signals (id integer, application_reference varchar(30) not null, counterparty_name varchar(255), counterparty_ref varchar(255), created_at timestamp, proposed_action varchar(255), rationale clob not null, reviewed_at timestamp, reviewed_by varchar(255), score float not null, severity varchar(20) not null, signal_type varchar(60) not null, source varchar(20) not null, status varchar(20) not null, primary key (id));
CREATE TABLE export_batches (id integer, as_of varchar(20) not null, created_at timestamp, destination varchar(30) not null, envelope varchar(200000), feed_type varchar(60) not null, generated_by varchar(255), idempotency_key varchar(160) not null, record_count integer not null, status varchar(20) not null, primary key (id));
CREATE TABLE exposure_records (id integer, application_reference varchar(30) not null unique, capital_required float not null, collateral_value float, counterparty_name varchar(255) not null, counterparty_ref varchar(30) not null, created_at timestamp, currency varchar(255), days_past_due integer not null, ead float not null, facility_type varchar(255), final_grade varchar(5) not null, group_ref varchar(255), jurisdiction varchar(255), lgd float not null, origination_grade varchar(5), pd float not null, rwa float not null, sector varchar(255), secured boolean, segment varchar(255), status varchar(20) not null, tenor_months integer, updated_at timestamp, primary key (id));
CREATE TABLE global_cashflow_assessments (id integer, advisory boolean not null, combined_cfo float not null, combined_debt_service float not null, combined_dscr float not null, combined_ebitda float not null, combined_revenue float not null, created_at timestamp not null, created_by varchar(120) not null, currency varchar(16), gcf_ref varchar(40) not null, group_name varchar(240), group_reference varchar(60) not null, members varchar(8000), members_considered integer not null, members_included integer not null, warnings varchar(4000), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE monitoring_artifacts (id integer, approval_notes clob, approved_at timestamp, approved_by varchar(255), approver varchar(120), artifact_ref varchar(40) not null, artifact_type varchar(60) not null, authorisation_notes clob, authorised_at timestamp, authorised_by varchar(255), created_at timestamp not null, master_version integer not null, owner varchar(120) not null, requires_authorize boolean not null, review_notes clob, reviewed_at timestamp, reviewed_by varchar(255), reviewer varchar(120), sections clob, status varchar(20) not null check (status in ('DRAFT','SUBMITTED','REVIEWED','APPROVED','AUTHORIZED')), subject_ref varchar(120), subject_type varchar(60), submitted_at timestamp, title varchar(240), updated_at timestamp not null, vendor_query_ref varchar(40), vendor_ref varchar(120), vendor_rfq boolean not null, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE raroc_tracking (id integer, abs_variance_pct float not null, actual_cost_of_funds float not null, actual_expected_loss_realised float not null, actual_income float not null, actual_opex float not null, actual_raroc float not null, application_reference varchar(30) not null, computed_at timestamp, drivers varchar(4000), origination boolean not null, period_label varchar(20) not null, projected_capital_charge float not null, projected_expected_loss float not null, projected_raroc float not null, projected_recommended_rate float not null, variance float not null, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));
CREATE TABLE ticklers (id integer, created_at timestamp, created_by varchar(255) not null, description clob, due_at date, owner varchar(255), priority varchar(10) not null, resolved_at timestamp, resolved_by varchar(255), resolved_note clob, status varchar(20) not null, subject_ref varchar(40) not null, tickler_ref varchar(30) not null unique, title varchar(255) not null, updated_at timestamp, primary key (id));

-- 47 indexes
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_cap_app on corrective_actions (application_reference);
CREATE INDEX idx_cap_owner on corrective_actions (owner);
CREATE INDEX idx_cap_status on corrective_actions (status);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_dp_app_facility on drawing_power_assessments (application_reference, facility_ref);
CREATE INDEX idx_ecl_app on ecl_results (application_reference);
CREATE INDEX idx_escrow_budget_account on escrow_budget_lines (account_ref);
CREATE INDEX idx_escrow_budget_active on escrow_budget_lines (account_ref, active);
CREATE INDEX idx_escrow_status on escrow_accounts (status);
CREATE INDEX idx_escrow_subject on escrow_accounts (subject_ref);
CREATE INDEX idx_escrow_txn_account on escrow_transactions (account_ref);
CREATE INDEX idx_escrow_txn_category on escrow_transactions (tagged_category);
CREATE INDEX idx_ews_app on ews_signals (application_reference);
CREATE INDEX idx_ews_status on ews_signals (status);
CREATE INDEX idx_export_dest on export_batches (destination);
CREATE INDEX idx_export_key on export_batches (idempotency_key);
CREATE INDEX idx_exposure_cp on exposure_records (counterparty_ref);
CREATE INDEX idx_exposure_sector on exposure_records (sector);
CREATE INDEX idx_gcf_group on global_cashflow_assessments (group_reference);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_mon_status on monitoring_artifacts (status);
CREATE INDEX idx_mon_subject on monitoring_artifacts (subject_ref);
CREATE INDEX idx_mon_type on monitoring_artifacts (artifact_type);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_raroc_app on raroc_tracking (application_reference);
CREATE INDEX idx_raroc_period on raroc_tracking (application_reference, period_label);
CREATE INDEX idx_tkl_owner on ticklers (owner);
CREATE INDEX idx_tkl_status on ticklers (status);
CREATE INDEX idx_tkl_subject on ticklers (subject_ref);
