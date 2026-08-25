-- Flyway baseline for risk-service.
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
CREATE TABLE capital_results (id integer, application_reference varchar(30) not null, applied_risk_weight float not null, base_risk_weight float not null, capital_pack_code varchar(255), capital_pack_version integer not null, capital_ratio float not null, capital_required float not null, collateral_haircut float not null, created_at timestamp, due_diligence_uplift_applied boolean not null, ead float not null, ecra_pack_code varchar(255), ecra_pack_version integer not null, exposure_class varchar(40) not null, jurisdiction varchar(20) not null, rwa float not null, secured_portion float not null, trace varchar(8000), unsecured_portion float not null, primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE macro_impact_assessments (id integer, advisory boolean not null, application_reference varchar(255) not null, baseline_pd float not null, contributions varchar(8000), created_at timestamp, direction varchar(8) not null, notch_estimate float not null, pd_delta_bps float not null, rationale varchar(1200) not null, scenario_name varchar(255) not null, stressed_pd float not null, primary key (id));
CREATE TABLE model_answers (id integer, instance_id bigint not null, item_field_key varchar(60), item_index integer, question_key varchar(60) not null, rationale varchar(600), section_key varchar(40) not null, source varchar(10), value_num float, value_text varchar(1000), primary key (id));
CREATE TABLE model_instances (id integer, advisory boolean not null, application_reference varchar(30) not null unique, composite_band varchar(12), composite_score float not null, confirmed_at timestamp, confirmed_by varchar(80), created_at timestamp, jurisdiction varchar(20), model_key varchar(80) not null, model_version integer not null, sector varchar(40), segment varchar(40), status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE pricing_exceptions (id integer, application_reference varchar(255) not null, approverl1 varchar(255), approverl2 varchar(255), below_hurdle boolean not null, breakdown varchar(4000), concession_bps float not null, created_at timestamp, decided_at timestamp, decision_comment varchar(255), ead float not null, hurdle_raroc float not null, proposed_by varchar(255), proposed_raroc float not null, proposed_rate float not null, reason varchar(255), recommended_rate float not null, required_authority varchar(30) not null, required_levels integer not null, status varchar(16) not null, primary key (id));
CREATE TABLE pricing_results (id integer, application_reference varchar(30) not null, below_hurdle boolean not null, breakdown varchar(8000), capital_charge float not null, cost_of_funds_amount float not null, created_at timestamp, detail varchar(16000), ead float not null, expected_loss float not null, hurdle_raroc float not null, opex_amount float not null, raroc float not null, recommended_rate float not null, primary key (id));
CREATE TABLE projections (id integer, advisory boolean not null, application_reference varchar(30) not null unique, confirmed_at timestamp, confirmed_by varchar(80), created_at timestamp, drivers clob, horizon_years integer not null, status varchar(20) not null, template_key varchar(80) not null, template_version integer not null, updated_at timestamp, primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE rag_assessments (id integer, advisory boolean not null, application_reference varchar(255) not null, band varchar(6) not null, created_at timestamp, factors varchar(8000), grade_snapshot varchar(255), method varchar(40) not null, pd_snapshot float not null, score float not null, primary key (id));
CREATE TABLE ratings (id integer, application_reference varchar(30) not null, approval_required boolean, approval_status varchar(20), confirmed boolean not null, confirmed_at timestamp, confirmed_by varchar(255), created_at timestamp, ead float not null, escalated boolean not null, final_grade varchar(5) not null, lgd float not null, model_grade varchar(5) not null, model_score float not null, overridden boolean not null, overridden_by varchar(255), override_notches integer not null, override_note varchar(255), pd float not null, reason_code varchar(255), required_authority varchar(30), score_breakdown varchar(8000), segment varchar(40) not null, primary key (id));
CREATE TABLE risk_notes (id integer, advisory boolean not null, assigned_to varchar(60), author varchar(60) not null, created_at timestamp, decided_at timestamp, decision_note varchar(2000), grade_snapshot varchar(5), pd_snapshot float not null, recommended_action varchar(30) check (recommended_action in ('SUPPORT','SUPPORT_WITH_CONDITIONS','DECLINE')), reversed_at timestamp, reviewed_at timestamp, reviewer varchar(60), risk_note_ref varchar(20) not null unique, sections varchar(16000), status varchar(20) not null check (status in ('DRAFT','SUBMITTED','REVIEWED','APPROVED','REJECTED','REVERSED')), subject_ref varchar(60) not null, submitted_at timestamp, updated_at timestamp, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));

-- 32 indexes
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_capital_app on capital_results (application_reference);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_macro_app on macro_impact_assessments (application_reference);
CREATE INDEX idx_model_answer_instance on model_answers (instance_id);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_pex_app on pricing_exceptions (application_reference);
CREATE INDEX idx_pex_status on pricing_exceptions (status);
CREATE INDEX idx_pricing_app on pricing_results (application_reference);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_rag_app on rag_assessments (application_reference);
CREATE INDEX idx_rating_app on ratings (application_reference);
CREATE INDEX idx_rating_segment on ratings (segment);
CREATE INDEX idx_risknote_status on risk_notes (status);
CREATE INDEX idx_risknote_subject on risk_notes (subject_ref);
