-- Flyway baseline for counterparty-service.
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


-- 18 tables
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE bureau_records (id integer, advisory boolean not null, counterparty_id bigint not null, created_at timestamp, credit_score integer, delinquencies_24m integer, inquiries_6m integer, oldest_account_months integer, open_tradelines integer, payload_version varchar(40), retrieved_at timestamp, score_model varchar(40), source_reference varchar(120), source_system varchar(40) not null, source_vendor varchar(80), subject_identifier varchar(255), subject_name varchar(255), total_outstanding float, primary key (id));
CREATE TABLE counterparties (id integer, account_conduct_summary varchar(2000), addresses clob, adverse_media boolean not null, associates clob, audit_qualification_note varchar(1000), auditor_firm varchar(255), auditor_since date, banking_arrangement varchar(20), borrower_type varchar(20), bureau_name varchar(30), bureau_report_date date, bureau_score integer, business_segment varchar(255), capacity_utilisation_pct float, cdd_tier varchar(20), cin varchar(21), commencement_date date, complex_ownership boolean not null, country varchar(255), created_at timestamp, created_by varchar(60), crilc_reported boolean not null, crs_status varchar(20), customer_risk_category varchar(10), dealing_since date, defaulter_status varchar(10), dropped_reason varchar(255), duns_number varchar(15), email varchar(255), employee_count integer, epf_number varchar(25), esic_number varchar(25), existing_facilities clob, export_pct float, external_id varchar(255), external_ratings clob, extra_risk_flags clob, fatca_status varchar(20), group_id bigint, gstin varchar(15), high_risk_jurisdiction boolean not null, iec varchar(15), incorporation_date date, industry varchar(255), industry_code varchar(255), industry_code_type varchar(20), installed_capacity varchar(255), jurisdiction varchar(20), key_customers varchar(2000), key_persons clob, key_suppliers varchar(2000), kyc_status varchar(20), last_activity_at timestamp, last_audit_qualified boolean not null, lead_bank varchar(255), legal_form varchar(60), legal_name varchar(255) not null, lei varchar(20), lifecycle_status varchar(20), listed_entity boolean not null, listing_status varchar(20), market_cap float, msme_category varchar(10), nature_of_business varchar(1000), ownership_type varchar(30), pan varchar(10), pending_litigation varchar(1000), pep boolean not null, phone varchar(255), place_of_incorporation varchar(255), presentation_currency varchar(5), priority_sector boolean not null, priority_sector_category varchar(255), products_services varchar(1000), re_kyc_due_date date, record_type varchar(20), reference varchar(30) not null unique, registration_authority varchar(255), registration_no varchar(255), regulated_fi boolean not null, regulatory_licence_no varchar(255), related_party_lending boolean not null, rm_id varchar(255), sector varchar(255), segment varchar(60), shareholding clob, statutory_auditor_name varchar(255), statutory_dues_default boolean not null, stock_exchange varchar(255), stock_ticker varchar(255), sub_industry varchar(255), sub_segment varchar(255), swift_bic varchar(15), tan varchar(15), tax_residency_country varchar(5), udyam_registration varchar(25), updated_at timestamp, verified_at timestamp, verified_by varchar(255), website varchar(255), willful_defaulter boolean not null, years_in_business integer, primary key (id));
CREATE TABLE counterparty_groups (id integer, country varchar(255), created_at timestamp, group_rm_id varchar(255), multi_country boolean not null, name varchar(255) not null, reference varchar(30) not null unique, primary key (id));
CREATE TABLE crm_profiles (id integer, account_name varchar(255), advisory boolean not null, counterparty_id bigint not null, created_at timestamp, crm_id varchar(80), lifecycle_stage varchar(60), payload_version varchar(40), primary_contact_email varchar(160), primary_contact_name varchar(255), products_held varchar(1000), relationship_manager varchar(120), relationship_value float, retrieved_at timestamp, crm_segment varchar(60), source_reference varchar(120), source_system varchar(40) not null, source_vendor varchar(80), primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE external_checks (id integer, check_type varchar(40) not null, classification varchar(255), counterparty_id bigint, entity_name varchar(255) not null, entity_ref varchar(40), entity_type varchar(30) not null, last_fetched_at timestamp, refresh_requested_at timestamp, refresh_requested_by varchar(255), result varchar(4000), rm_assigned varchar(255), source_system varchar(40) not null, status varchar(30) not null, primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE ownership_assignments (id integer, counterparty_id bigint not null, decided_at timestamp, from_rm varchar(255), mode varchar(20) not null, note varchar(255), requested_at timestamp, requested_by varchar(255), status varchar(20) not null, to_rm varchar(255) not null, primary key (id));
CREATE TABLE profile_field_suggestions (id integer, advisory boolean not null, counterparty_reference varchar(40) not null, created_at timestamp, fields varchar(8000), reviewed_at timestamp, reviewed_by varchar(255), source_ref varchar(120), source_type varchar(40), status varchar(16) not null, suggested_by varchar(255), primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE screening_hits (id integer, ai_rationale clob, counterparty_id bigint not null, created_at timestamp, disposition varchar(30) not null, disposition_note varchar(255), dispositioned_at timestamp, dispositioned_by varchar(255), human_rationale clob, list_source varchar(40) not null, match_score float not null, matched_attributes varchar(1000), matched_name varchar(255) not null, rationale_source varchar(20), severity varchar(20) not null, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));
CREATE TABLE ubo_edges (id integer, child_key varchar(60) not null, counterparty_id bigint not null, ownership_pct float not null, parent_key varchar(60) not null, primary key (id));
CREATE TABLE ubo_nodes (id integer, confidence float not null, counterparty_id bigint not null, country varchar(255), effective_ownership float not null, name varchar(255) not null, needs_review boolean not null, node_key varchar(60) not null, node_type varchar(20) not null, ubo boolean not null, primary key (id));

-- 30 indexes
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_bureau_cp on bureau_records (counterparty_id);
CREATE INDEX idx_crm_cp on crm_profiles (counterparty_id);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_extcheck_cp on external_checks (counterparty_id);
CREATE INDEX idx_extcheck_entity on external_checks (entity_type, entity_ref);
CREATE INDEX idx_hit_cp on screening_hits (counterparty_id);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_ownership_cp on ownership_assignments (counterparty_id);
CREATE INDEX idx_profsug_cp on profile_field_suggestions (counterparty_reference, status);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_ubo_edge_cp on ubo_edges (counterparty_id);
CREATE INDEX idx_ubo_node_cp on ubo_nodes (counterparty_id);
