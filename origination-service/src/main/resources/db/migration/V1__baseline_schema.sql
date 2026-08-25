-- Flyway baseline for origination-service.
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


-- 31 tables
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE banking_asr (id integer, account_no_masked varchar(40), advisory boolean not null, advisory_summary varchar(8000), application_ref varchar(30) not null, asr_ref varchar(20) not null unique, average_bank_balance float not null, avg_utilisation_pct float not null, bank_name varchar(255) not null, cheque_returns_inward float not null, cheque_returns_outward float not null, confirmed_at timestamp, confirmed_by varchar(60), created_at timestamp, created_by varchar(60) not null, credit_summation_monthly_avg float not null, currency varchar(5) not null, max_balance float not null, min_balance float not null, peak_utilisation_pct float not null, period_from varchar(20), period_to varchar(20), sanctioned_limit float not null, status varchar(20) not null check (status in ('DRAFT','CONFIRMED')), summary_model varchar(60), total_credits float not null, total_debits float not null, transaction_count integer not null, primary key (id));
CREATE TABLE banking_asr_line (id integer, cheque_returns float not null, closing_balance float not null, min_balance_in_month float not null, month_label varchar(30) not null, opening_balance float not null, peak_balance float not null, total_credit float not null, total_debit float not null, utilisation_pct float not null, asr_id bigint not null, primary key (id));
CREATE TABLE collateral_extractions (id integer, advisory boolean not null, application_reference varchar(30) not null, collateral_type varchar(40) not null, created_at timestamp, document_kind varchar(40) not null, extracted_by varchar(255), fields varchar(6000), linked_collateral_id bigint, missing_mandatory varchar(1500), overall_confidence float not null, review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), signals varchar(1500), source_document_id bigint, source_text clob, status varchar(20) not null, primary key (id));
CREATE TABLE collateral_revaluations (id integer, alert_severity varchar(255), application_reference varchar(30) not null, collateral_id bigint not null, confirm_status varchar(20) not null, created_at timestamp, drawn_exposure float not null, effective_date date, instrument_ref varchar(60), ltv_after float not null, ltv_before float not null, ltv_breached boolean not null, ltv_threshold float not null, new_market_value float not null, note varchar(255), observation_as_of date, observed_unit varchar(20), observed_unit_value float, previous_market_value float not null, reviewed_at timestamp, reviewed_by varchar(255), source_payload_version varchar(20), source_reference varchar(200), source_system varchar(40), source_vendor varchar(80), trigger varchar(30) not null, triggered_by varchar(255), primary key (id));
CREATE TABLE collaterals (id integer, application_id bigint not null, collateral_type varchar(40) not null, created_at timestamp, description varchar(255) not null, facility_id bigint, haircut float not null, instrument_quantity float, instrument_ref varchar(60), location varchar(255), market_value float not null, owner varchar(255), perfection_date date, perfection_status varchar(30) not null, updated_at timestamp, valuation_date date, valuation_source varchar(255), primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE deal_participants (id integer, application_id bigint not null, application_reference varchar(30) not null, committed_amount float not null, created_at timestamp, external_ref varchar(255), liability_type varchar(20), name varchar(255) not null, obligation_amount float not null, ordinal integer not null, role varchar(24) not null, share_pct float not null, primary key (id));
CREATE TABLE deal_structures (id integer, application_id bigint not null, application_reference varchar(30) not null, copied_from_reference varchar(255), created_at timestamp, group_reference varchar(255), islamic boolean not null, lead_arranger varchar(255), notes varchar(255), our_share_amount float not null, our_share_pct float not null, structure_type varchar(20) not null, total_deal_amount float not null, updated_at timestamp, primary key (id));
CREATE TABLE doc_extractions (id integer, application_reference varchar(30) not null, classified_type varchar(255), created_at timestamp, detected_language varchar(255), document_id bigint not null, fields varchar(8000), model varchar(255), overall_confidence float not null, review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), routed_ref varchar(120), routed_target varchar(30), status varchar(16) not null, primary key (id));
CREATE TABLE documents (id integer, application_id bigint not null, classification_confidence float not null, classified_type varchar(40) not null, content_type varchar(120), declared_type varchar(40), extracted_text clob, extraction_method varchar(20), file_name varchar(255) not null, needs_review boolean not null, ocr_used boolean, page_count integer, sha256 varchar(80), size_bytes bigint, stored_doc_id bigint, uploaded_at timestamp, verified boolean not null, verified_by varchar(255), primary key (id));
CREATE TABLE financial_periods (id integer, application_id bigint not null, currency varchar(5) not null, fx_rate_source varchar(16), fx_to_presentation float, gaap varchar(20) not null, label varchar(20) not null, ordinal integer not null, period_end varchar(12), presentation_currency varchar(5), primary key (id));
CREATE TABLE information_memoranda (id integer, application_reference varchar(30) not null, circulated_at timestamp, circulated_by varchar(80), created_at timestamp, created_by varchar(80) not null, finalised_at timestamp, finalised_by varchar(80), im_ref varchar(60) not null, sections varchar(16000), status varchar(20) not null, supersedes_im_ref varchar(60), syndication_ref varchar(30) not null, title varchar(200) not null, updated_at timestamp, version integer not null, withdrawn_at timestamp, withdrawn_by varchar(80), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE ip_notes (id integer, application_ref varchar(30), approver_role varchar(40), counterparty_id bigint not null, counterparty_name varchar(255) not null, counterparty_ref varchar(30) not null, created_at timestamp, currency varchar(5) not null, decided_at timestamp, decided_by varchar(255), decision_note varchar(2000), facility_type varchar(40) not null, ip_note_ref varchar(20) not null unique, jurisdiction varchar(20) not null, payload varchar(8000), proposed_amount float not null, prospect_summary clob, purpose varchar(255), raised_by varchar(60) not null, segment varchar(40) not null, status varchar(20) not null check (status in ('DRAFT','PENDING_APPROVAL','APPROVED','CONVERTED','REJECTED','WITHDRAWN')), tenor_months integer not null, updated_at timestamp, primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE loan_applications (id integer, collateral_type varchar(255), collateral_value float not null, counterparty_id bigint not null, counterparty_name varchar(255) not null, counterparty_ref varchar(30) not null, created_at timestamp, currency varchar(5) not null, facility_type varchar(40) not null, ip_note_ref varchar(20), jurisdiction varchar(20) not null, purpose varchar(255), reference varchar(30) not null unique, requested_amount float not null, sector varchar(60), secured boolean not null, segment varchar(40) not null, spread_confirmed boolean not null, status varchar(30) not null, tenor_months integer not null, updated_at timestamp, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE proposed_facilities (id integer, amount float not null, application_id bigint not null, benchmark_code varchar(30), created_at timestamp, currency varchar(5) not null, facility_type varchar(40) not null, indicative_rate float, ordinal integer not null, is_primary boolean not null, purpose varchar(255), rate_type varchar(12), reference varchar(30) not null, reset_frequency_months integer, spread_bps float, tenor_months integer not null, updated_at timestamp, primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE scf_programs (id integer, anchor_name varchar(200), anchor_ref varchar(40) not null, created_at timestamp, currency varchar(10) not null, decided_at timestamp, decided_by varchar(255), decision_note varchar(2000), eligibility_snapshot varchar(4000), noting_ref varchar(20), per_spoke_cap float not null, program_limit float not null, program_type varchar(20) not null, raised_by varchar(60) not null, registered_limit_ref varchar(40), scf_ref varchar(20) not null unique, status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE scf_spokes (id integer, approved_cap float not null, created_at timestamp, eligibility_result varchar(10) not null, program_ref varchar(20) not null, reasons varchar(4000), requested_amount float not null, spoke_name varchar(200), spoke_ref varchar(40) not null, updated_at timestamp, primary key (id));
CREATE TABLE secondary_transfers (id integer, agent_decided_at timestamp, agent_decided_by varchar(80), application_reference varchar(30) not null, currency varchar(8) not null, decision_comment varchar(400), from_name varchar(120) not null, from_participant_id bigint not null, proposed_at timestamp, proposed_by varchar(80) not null, reason varchar(400), status varchar(20) not null, to_bank varchar(120) not null, to_bank_ref varchar(60), to_participant_id bigint, transfer_amount float not null, updated_at timestamp, primary key (id));
CREATE TABLE spread_cells (id integer, application_id bigint not null, confidence float not null, derived boolean not null, extracted_value float not null, label varchar(255) not null, material_override boolean not null, overridden boolean not null, overridden_by varchar(255), override_reason varchar(255), override_value float, period_id bigint not null, source_coordinates varchar(255), source_document varchar(255), source_page varchar(255), taxonomy_key varchar(40) not null, value float not null, primary key (id));
CREATE TABLE spread_versions (id integer, application_id bigint not null, confirmed boolean not null, confirmed_at timestamp, confirmed_by varchar(255), created_at timestamp, created_by varchar(255) not null, note varchar(255), snapshot clob, source varchar(20) not null, version_no integer not null, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));
CREATE TABLE sublimits (id integer, amount float not null, code varchar(40) not null, created_at timestamp, currency varchar(5) not null, facility_id bigint not null, interchangeable_group varchar(40), ordinal integer not null, product_type varchar(40) not null, purpose varchar(255), tenor_months integer, updated_at timestamp, primary key (id));
CREATE TABLE syndication_allocations (id integer, allocated_amount float not null, application_reference varchar(30) not null, created_at timestamp, currency varchar(8) not null, drawdown_amount float not null, drawdown_ref varchar(80) not null, participant_id bigint not null, participant_name varchar(255) not null, reversed_at timestamp, reversed_by varchar(80), role varchar(24) not null, share_pct float not null, status varchar(20) not null, primary key (id));
CREATE TABLE syndication_feed_batches (id integer, application_reference varchar(60) not null, as_of varchar(20) not null, created_at timestamp, destination varchar(30) not null, envelope varchar(200000), feed_type varchar(60) not null, generated_by varchar(255), idempotency_key varchar(160) not null, record_count integer not null, status varchar(20) not null, primary key (id));
CREATE TABLE syndication_invitations (id integer, application_reference varchar(30) not null, currency varchar(8) not null, decided_at timestamp, decided_by varchar(80), decline_reason varchar(400), expires_at timestamp, invited_at timestamp, invited_bank varchar(120) not null, invited_bank_ref varchar(60), invited_by varchar(80) not null, participant_id bigint, proposed_commitment float not null, proposed_role varchar(24) not null, status varchar(20) not null, terms varchar(400), updated_at timestamp, primary key (id));

-- 58 indexes
CREATE INDEX idx_app_counterparty on loan_applications (counterparty_ref);
CREATE INDEX idx_asr_app on banking_asr (application_ref);
CREATE INDEX idx_asr_line_asr on banking_asr_line (asr_id);
CREATE INDEX idx_asr_status on banking_asr (status);
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_cell_application on spread_cells (application_id);
CREATE INDEX idx_cell_period on spread_cells (period_id);
CREATE INDEX idx_colext_app on collateral_extractions (application_reference);
CREATE INDEX idx_collateral_app on collaterals (application_id);
CREATE INDEX idx_collateral_facility on collaterals (facility_id);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_doc_application on documents (application_id);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_extract_app on doc_extractions (application_reference);
CREATE INDEX idx_extract_doc on doc_extractions (document_id);
CREATE INDEX idx_facility_app on proposed_facilities (application_id);
CREATE INDEX idx_im_app on information_memoranda (application_reference);
CREATE INDEX idx_im_status on information_memoranda (status);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_ipnote_app on ip_notes (application_ref);
CREATE INDEX idx_ipnote_cp on ip_notes (counterparty_ref);
CREATE INDEX idx_ipnote_status on ip_notes (status);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_part_app on deal_participants (application_reference);
CREATE INDEX idx_period_application on financial_periods (application_id);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_reval_collateral on collateral_revaluations (collateral_id);
CREATE INDEX idx_scf_anchor on scf_programs (anchor_ref);
CREATE INDEX idx_scf_spoke_prog on scf_spokes (program_ref);
CREATE INDEX idx_scf_spoke_ref on scf_spokes (spoke_ref);
CREATE INDEX idx_scf_status on scf_programs (status);
CREATE INDEX idx_spreadver_app on spread_versions (application_id);
CREATE INDEX idx_struct_app on deal_structures (application_reference);
CREATE INDEX idx_sublimit_facility on sublimits (facility_id);
CREATE INDEX idx_sublimit_group on sublimits (facility_id, interchangeable_group);
CREATE INDEX idx_sxfer_app on secondary_transfers (application_reference);
CREATE INDEX idx_sxfer_status on secondary_transfers (status);
CREATE INDEX idx_synalloc_app on syndication_allocations (application_reference);
CREATE INDEX idx_synalloc_draw on syndication_allocations (application_reference, drawdown_ref);
CREATE INDEX idx_syndfeed_app on syndication_feed_batches (application_reference);
CREATE INDEX idx_syndfeed_key on syndication_feed_batches (idempotency_key);
CREATE INDEX idx_synvite_app on syndication_invitations (application_reference);
CREATE INDEX idx_synvite_status on syndication_invitations (status);
