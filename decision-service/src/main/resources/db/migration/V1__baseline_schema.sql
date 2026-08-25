-- Flyway baseline for decision-service.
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


-- 42 tables
CREATE TABLE annexures (id integer, advisory boolean not null, annexure_ref varchar(40) not null, annexure_type varchar(60) not null, approved_at timestamp, approved_by varchar(255), author varchar(120) not null, created_at timestamp not null, reject_reason clob, rejected_at timestamp, rejected_by varchar(255), review_notes clob, reviewed_at timestamp, reviewed_by varchar(255), reviewer varchar(120), sections clob, status varchar(20) not null check (status in ('DRAFT','SUBMITTED','REVIEWED','APPROVED','REJECTED')), subject_ref varchar(120), subject_type varchar(60), submitted_at timestamp, title varchar(240), type_version integer not null, updated_at timestamp not null, primary key (id));
CREATE TABLE audit_events (id integer, actor varchar(120) not null, actor_type varchar(20) not null, detail clob, event_type varchar(80) not null, occurred_at timestamp not null, service varchar(60) not null, subject_id varchar(80), subject_type varchar(60), summary clob not null, primary key (id));
CREATE TABLE cad_cases (id integer, application_ref varchar(30) not null, checklist_key varchar(255), counterparty_name varchar(255), cp_type varchar(20) not null, created_at timestamp, created_by varchar(255), status varchar(30) not null, updated_at timestamp, primary key (id));
CREATE TABLE cad_checklist_items (id integer, cad_case_id bigint not null, code varchar(255) not null, comment varchar(255), description varchar(255) not null, doc_ref varchar(255), mandatory boolean not null, status varchar(20) not null, updated_at timestamp, updated_by varchar(255), primary key (id));
CREATE TABLE cad_deviations (id integer, approverl1 varchar(255), approverl2 varchar(255), cad_case_id bigint not null, checklist_item_id bigint not null, created_at timestamp, decision_comment varchar(255), raised_by varchar(255), reason varchar(255) not null, status varchar(20) not null, type varchar(20) not null, primary key (id));
CREATE TABLE cad_doc_verifications (id integer, advisory boolean not null, application_ref varchar(30), cad_case_id bigint not null, checklist_item_id bigint not null, claimed_signatory varchar(200), confidence float not null, created_at timestamp, created_by varchar(255), extracted_fields varchar(2000), findings varchar(2000), item_description varchar(400), llm_drafted boolean not null, llm_model varchar(255), missing_fields varchar(1000), review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), source_excerpt clob, specimen_signatory varchar(200), status varchar(20) not null, summary varchar(500), verdict varchar(30), verification_type varchar(30) not null, primary key (id));
CREATE TABLE certificate_assessments (id integer, advisory boolean not null, agreement boolean, application_reference varchar(30) not null, assessed_by varchar(255), covenant_id bigint, created_at timestamp, operator varchar(255), recompute_available boolean not null, recomputed_observed float, recomputed_passed boolean, reported_label varchar(60), reported_status varchar(20), reported_value float, review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), source_line clob, status varchar(20) not null, system_metric varchar(40), taxonomy_mismatch boolean not null, threshold float, primary key (id));
CREATE TABLE client_planning_templates (id integer, advisory boolean not null, application_count integer not null, borrower_type varchar(255), citations varchar(4000), completeness_nudges varchar(2000), counterparty_name varchar(255) not null, counterparty_reference varchar(30) not null, country varchar(255), current_facility_types varchar(1000), exposure_by_currency varchar(2000), facility_count integer not null, generated_at timestamp, generated_by varchar(255), group_reference varchar(255), html clob, industry_insights varchar(4000), latest_grade varchar(255), markdown clob, peer_insights varchar(2000), potential_cross_sell varchar(1000), review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), rm_id varchar(255), sector varchar(255), segment varchar(255), status varchar(20) not null, version integer not null, wallet_sizing varchar(4000), weighted_average_pd float, weighted_average_raroc float, primary key (id));
CREATE TABLE coi_attestations (id integer, actor varchar(80) not null, attested_at timestamp, attester_role varchar(60), coi_ref varchar(20) not null unique, declaration varchar(20) not null, note varchar(600), status varchar(20) not null, subject_ref varchar(60) not null, subject_type varchar(40) not null, primary key (id));
CREATE TABLE collections_cases (id integer, application_reference varchar(60) not null, assigned_to varchar(80), closed_at timestamp, closed_by varchar(80), closure_note varchar(400), counterparty_name varchar(80) not null, currency varchar(8) not null, days_past_due integer not null, facility_ref varchar(60) not null, legal_ref varchar(80), npa_stage varchar(12) not null, opened_at timestamp, opened_by varchar(80) not null, outstanding_at_open numeric(22,2) not null, overdue_amount numeric(22,2) not null, restructure_amendment_id bigint, restructured_at timestamp, status varchar(20) not null, trigger_reason varchar(200), updated_at timestamp, write_off_amount numeric(22,2), write_off_authority varchar(30), write_off_decided_by varchar(80), write_off_proposed_by varchar(80), primary key (id));
CREATE TABLE committee_votes (id integer, application_reference varchar(30) not null, cast_at timestamp, conditions varchar(2000), decision_id bigint not null, dissent boolean not null, rationale clob, vote_outcome varchar(30) not null, voter varchar(80) not null, voter_role varchar(40), primary key (id));
CREATE TABLE condition_precedents (id integer, application_reference varchar(60) not null, cleared_at timestamp, cleared_by varchar(80), code varchar(60) not null, created_at timestamp, description varchar(600), evidence_ref varchar(200), facility_ref varchar(60) not null, mandatory boolean not null, rejected_at timestamp, rejected_by varchar(80), rejected_reason varchar(400), source varchar(20) not null, status varchar(20) not null, title varchar(200) not null, updated_at timestamp, waived_at timestamp, waived_by varchar(80), waived_reason varchar(400), primary key (id));
CREATE TABLE covenant_actions (id integer, action varchar(30) not null, decided_at timestamp, decided_by varchar(255), decision_comment varchar(255), new_due_date date, reason varchar(255), requested_at timestamp, requested_by varchar(255), schedule_id bigint not null, status varchar(20) not null, primary key (id));
CREATE TABLE covenant_extractions (id integer, advisory boolean not null, application_reference varchar(30) not null, breach_severity varchar(20), confidence float not null, covenant_type varchar(40), created_at timestamp, extracted_by varchar(255), gaps varchar(1000), linked_covenant_id bigint, metric varchar(40), operator varchar(5), reported_label varchar(60), review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), signals varchar(1500), source_text clob, status varchar(20) not null, test_frequency varchar(20), threshold float, primary key (id));
CREATE TABLE covenant_schedules (id integer, application_reference varchar(30) not null, covenant_id bigint not null, created_at timestamp, current_due_date date not null, end_date date not null, grace_days integer not null, last_tested_at date, metric varchar(40) not null, original_due_date date, start_date date not null, status varchar(20) not null, test_frequency varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE covenant_tests (id integer, application_reference varchar(30) not null, breach_severity varchar(20) not null, covenant_id bigint not null, metric varchar(40) not null, observed float not null, operator varchar(5) not null, passed boolean not null, source varchar(255), tested_at timestamp, threshold float not null, primary key (id));
CREATE TABLE covenants (id integer, active boolean not null, application_reference varchar(30) not null, breach_severity varchar(20) not null, covenant_type varchar(40) not null, created_at timestamp, created_by varchar(255), cure_period_days integer not null, metric varchar(40) not null, on_breach varchar(1000), operator varchar(5) not null, source varchar(255), test_frequency varchar(20) not null, threshold float not null, primary key (id));
CREATE TABLE credit_decisions (id integer, amount float not null, application_reference varchar(30) not null, below_hurdle boolean not null, committee_composition varchar(200), committee_label varchar(120), committee_mode boolean not null, conditions varchar(4000), counterparty_name varchar(255) not null, created_at timestamp, currency varchar(255), decided_at timestamp, decided_by varchar(255), decider_role varchar(255), deviations varchar(1000), dissent clob, final_grade varchar(255), outcome varchar(255), quorum_required integer not null, raroc float not null, rating_escalated boolean not null, rationale clob, require_coi_attestation boolean not null, required_authority varchar(30) not null, routed_by varchar(80), segment varchar(255), status varchar(30) not null, primary key (id));
CREATE TABLE credit_proposals (id integer, application_reference varchar(30) not null, citations varchar(8000), proposal_format varchar(60), generated_at timestamp, generated_by varchar(255), html clob not null, markdown clob not null, sections varchar(2000), version integer not null, primary key (id));
CREATE TABLE crm_write_back (id integer, as_of varchar(20) not null, case_ref varchar(120), case_status varchar(60), created_at timestamp, delivery_status varchar(20) not null, destination varchar(30) not null, envelope varchar(100000), failure_reason varchar(500), feed_type varchar(60) not null, generated_by varchar(120), idempotency_key varchar(200) not null, mode varchar(20) not null, provider_ref varchar(200), record_count integer not null, stage varchar(60), subject_ref varchar(120), subject_type varchar(60), primary key (id));
CREATE TABLE disbursements (id integer, amount numeric(22,2) not null, application_reference varchar(60) not null, authorized_at timestamp, authorized_by varchar(80), base_amount numeric(22,2) not null, cancelled_at timestamp, cancelled_by varchar(80), cancelled_reason varchar(400), currency varchar(8) not null, drawdown_no integer not null, facility_ref varchar(60) not null, fx_rate float, milestone_sequence integer, narrative varchar(200), purpose varchar(200), rejected_at timestamp, rejected_by varchar(80), rejected_reason varchar(400), released_at timestamp, released_by varchar(80), requested_amount float, requested_at timestamp, requested_by varchar(80) not null, requested_currency varchar(8), reversal_ref varchar(90), reversed_at timestamp, reversed_by varchar(80), reversed_reason varchar(400), status varchar(20) not null, updated_at timestamp, utilisation_ref varchar(80), primary key (id));
CREATE TABLE doc_comparisons (id integer, added_count integer, advisory boolean not null, changed_count integer, comparison_ref varchar(20) not null unique, created_at timestamp, created_by varchar(80), diff varchar(100000), kind varchar(30) not null, left_label varchar(200), left_ref varchar(60) not null, removed_count integer, right_label varchar(200), right_ref varchar(60) not null, subject_ref varchar(60) not null, unchanged_count integer, primary key (id));
CREATE TABLE document_executions (id integer, created_at timestamp, deferral_tag varchar(120), doc_ref varchar(60) not null, document_title varchar(200) not null, esign_envelope_id varchar(60), exec_ref varchar(40) not null, received_at timestamp, received_by varchar(60), received_doc_id varchar(60), received_file_name varchar(200), status varchar(20) not null, updated_at timestamp, waiver_tag varchar(120), primary key (id));
CREATE TABLE execution_packages (id integer, created_at timestamp, created_by varchar(120), exec_ref varchar(40) not null, status varchar(20) not null, subject_ref varchar(60) not null, updated_at timestamp, primary key (id));
CREATE TABLE facility_amendments (id integer, amendment_type varchar(20) not null, application_reference varchar(60) not null, applied_at timestamp, currency varchar(8) not null, current_amount numeric(22,2) not null, current_tenor_months integer not null, decided_at timestamp, decided_by varchar(80), decision_comment varchar(400), facility_ref varchar(60) not null, proposed_amount numeric(22,2), proposed_at timestamp, proposed_by varchar(80) not null, proposed_tenor_months integer, reason varchar(400), required_authority varchar(30) not null, routed_exposure numeric(22,2) not null, rule_applied varchar(200), status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE generated_documents (id integer, advisory boolean not null, application_reference varchar(30) not null, clause_order varchar(4000), clauses varchar(16000), confirm_comment varchar(255), confirmed_at timestamp, confirmed_by varchar(255), format varchar(20) not null, generated_at timestamp, generated_by varchar(255), html clob not null, status varchar(16) not null, template_key varchar(60) not null, title varchar(255) not null, updated_at timestamp, variables varchar(4000), primary key (id));
CREATE TABLE ingestion_records (id integer, canonical_ref varchar(120), idempotency_key varchar(200) not null, received_at timestamp, source varchar(40) not null, summary varchar(500), primary key (id));
CREATE TABLE llm_usage (id integer, capability varchar(60), completion_tokens integer not null, configured boolean not null, error varchar(200), latency_ms bigint not null, model varchar(255), occurred_at timestamp, prompt_tokens integer not null, provider varchar(20), service varchar(40), subject_ref varchar(255), success boolean not null, total_tokens integer not null, primary key (id));
CREATE TABLE mer_items (id integer, application_reference varchar(30) not null, cad_case_id bigint, category varchar(20) not null, cleared_at timestamp, cleared_by varchar(255), counterparty_name varchar(255), created_at timestamp, criticality varchar(10) not null, cycle_count integer not null, decision_comment varchar(255), description varchar(255) not null, doc_ref varchar(255), due_date date not null, escalation_days_after integer not null, item_type varchar(30) not null, last_reminder_at date, owner varchar(255) not null, raised_by varchar(255), recurring boolean not null, reminder_days_before integer not null, renewal_frequency varchar(20), source_ref varchar(255), status varchar(20) not null, submitted_at timestamp, submitted_by varchar(255), updated_at timestamp, primary key (id));
CREATE TABLE notifications (id integer, action_actor varchar(120), action_approve_url varchar(400), action_comment varchar(1000), action_decided_at timestamp, action_kind varchar(20), action_reject_url varchar(400), action_state varchar(20), approve_token_hash varchar(80), channel varchar(20) not null, created_at timestamp not null, created_by varchar(120), dedupe_key varchar(200), event_type varchar(80) not null, failure_reason varchar(500), idempotency_key varchar(300) not null, last_reminder_at timestamp, max_reminders integer, provider_ref varchar(200), read_at timestamp, read_by varchar(120), recipient_roles varchar(1000), recipients varchar(1000), reject_token_hash varchar(80), reminder_every_hours integer, reminders_sent integer, rendered_body clob, rendered_subject clob, scheduled_for timestamp, sent_at timestamp, status varchar(20) not null, subject_ref varchar(120), subject_type varchar(60), template_key varchar(80), transport varchar(20) not null, vars varchar(8000), primary key (id));
CREATE TABLE notings (id integer, approver varchar(60), approver_role varchar(40), authorised_at timestamp, authorised_by varchar(255), cad_required boolean not null, created_at timestamp, decided_at timestamp, decided_by varchar(255), decision_note varchar(2000), narrative clob, noting_ref varchar(20) not null unique, noting_type varchar(40) not null, payload varchar(8000), raised_by varchar(60) not null, routing varchar(20), status varchar(20) not null check (status in ('DRAFT','PENDING_APPROVAL','APPROVED','PENDING_CAD','AUTHORIZED','REJECTED','REVERSED','WITHDRAWN')), subject_ref varchar(60) not null, subject_type varchar(30), title varchar(200) not null, updated_at timestamp, primary key (id));
CREATE TABLE perfection_cases (id integer, application_ref varchar(30), checklist_key varchar(60), created_at timestamp, created_by varchar(255), master_version integer, perf_ref varchar(40) not null, status varchar(20) not null, subject_ref varchar(120) not null, subject_type varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE perfection_steps (id integer, case_ref varchar(40) not null, completed_at timestamp, completed_by varchar(120), evidence clob, notes clob, owner_role varchar(20) not null, status varchar(20) not null, step_key varchar(40) not null, step_order integer not null, title varchar(200) not null, updated_at timestamp, vendor_query_ref varchar(40), primary key (id));
CREATE TABLE pf_milestones (id integer, application_reference varchar(60) not null, certification_ref varchar(200), created_at timestamp, currency varchar(8) not null, drawn_by_disbursement_id bigint, facility_ref varchar(60) not null, lie_certified_at timestamp, lie_certified_by varchar(80), name varchar(160) not null, planned_amount numeric(22,2) not null, planned_date date, sequence integer not null, status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE pf_reserve_accounts (id integer, account_type varchar(20) not null, application_reference varchar(60) not null, created_at timestamp, currency varchar(8) not null, current_balance numeric(22,2) not null, last_action_at timestamp, last_action_by varchar(80), last_funded_by varchar(80), required_amount numeric(22,2) not null, status varchar(20) not null, updated_at timestamp, primary key (id));
CREATE TABLE proposal_commentary (id integer, advisory boolean not null, application_reference varchar(30) not null, bullet_points varchar(4000), confidence float not null, created_at timestamp, drafted_by varchar(255), narrative clob not null, review_note varchar(255), reviewed_at timestamp, reviewed_by varchar(255), section varchar(40) not null, sources varchar(8000), status varchar(16) not null, updated_at timestamp, primary key (id));
CREATE TABLE query_messages (id integer, at timestamp not null, author varchar(120) not null, author_type varchar(20) not null, body clob, inbound boolean not null, query_ref varchar(40) not null, primary key (id));
CREATE TABLE query_threads (id integer, addressee varchar(120), addressee_role varchar(80), channel varchar(20) not null check (channel in ('INTERNAL','EXTERNAL_CUSTOMER','EXTERNAL_VENDOR')), created_at timestamp not null, due_at timestamp, max_reminders integer, query_ref varchar(40) not null, question clob, raised_by varchar(120) not null, reminder_every_hours integer, reminders_sent integer, resolution clob, resolved_at timestamp, resolved_by varchar(120), response_token_hash varchar(100), schedule_at timestamp, sla_hours integer, status varchar(20) not null check (status in ('SCHEDULED','OPEN','RESPONDED','RESOLVED','CANCELLED')), subject_ref varchar(120), subject_type varchar(60), topic varchar(200), updated_at timestamp not null, primary key (id));
CREATE TABLE repayments (id integer, amount numeric(22,2) not null, application_reference varchar(60) not null, confirmed_at timestamp, confirmed_by varchar(80), currency varchar(8) not null, external_ref varchar(80), facility_ref varchar(60) not null, interest_component numeric(22,2) not null, narrative varchar(200), principal_component numeric(22,2) not null, recorded_at timestamp, recorded_by varchar(80) not null, rejected_at timestamp, rejected_by varchar(80), rejected_reason varchar(400), release_ref varchar(90), source varchar(20) not null, status varchar(20) not null, updated_at timestamp, value_date date, primary key (id));
CREATE TABLE signatories (id integer, document_id bigint not null, party_side varchar(20) not null, signatory_name varchar(120) not null, signatory_role varchar(80), signed_at timestamp, status varchar(20) not null, primary key (id));
CREATE TABLE srm_reviews (id integer, application_ref varchar(60), checklist varchar(8000), checklist_key varchar(60), counterparty_name varchar(255), created_at timestamp, noting_ref varchar(20), noting_status varchar(20), raised_by varchar(60) not null, renewal_due_date varchar(255), srm_ref varchar(20) not null unique, status varchar(20) not null check (status in ('OPEN','NOTING_RAISED','COMPLETED','CANCELLED')), subject_ref varchar(60) not null, subject_type varchar(30), title varchar(200) not null, updated_at timestamp, primary key (id));
CREATE TABLE stored_document (id integer, content_type varchar(160) not null, created_at timestamp, filename varchar(260) not null, provider_ref varchar(200), sha256 varchar(64) not null, size_bytes bigint not null, storage_backend varchar(20) not null, storage_key varchar(80) not null, storage_location varchar(400), subject_ref varchar(120), subject_type varchar(60), uploaded_by varchar(120), primary key (id));

-- 85 indexes
CREATE INDEX idx_action_sched on covenant_actions (schedule_id);
CREATE INDEX idx_amend_app_facility on facility_amendments (application_reference, facility_ref);
CREATE INDEX idx_amend_status on facility_amendments (status);
CREATE INDEX idx_annexure_status on annexures (status);
CREATE INDEX idx_annexure_subject on annexures (subject_ref);
CREATE INDEX idx_annexure_type on annexures (annexure_type);
CREATE INDEX idx_audit_event_type on audit_events (event_type);
CREATE INDEX idx_audit_occurred on audit_events (occurred_at);
CREATE INDEX idx_audit_subject on audit_events (subject_type, subject_id);
CREATE INDEX idx_cad_app on cad_cases (application_ref);
CREATE INDEX idx_cad_status on cad_cases (status);
CREATE INDEX idx_cadv_case on cad_doc_verifications (cad_case_id);
CREATE INDEX idx_cadv_item on cad_doc_verifications (checklist_item_id);
CREATE INDEX idx_certassess_app on certificate_assessments (application_reference);
CREATE INDEX idx_cli_case on cad_checklist_items (cad_case_id);
CREATE INDEX idx_cmp_ref on doc_comparisons (comparison_ref);
CREATE INDEX idx_cmp_subject on doc_comparisons (subject_ref);
CREATE INDEX idx_coi_ref on coi_attestations (coi_ref);
CREATE INDEX idx_coi_subject on coi_attestations (subject_ref);
CREATE INDEX idx_coll_app_facility on collections_cases (application_reference, facility_ref);
CREATE INDEX idx_coll_npa on collections_cases (npa_stage);
CREATE INDEX idx_coll_status on collections_cases (status);
CREATE INDEX idx_covenant_app on covenants (application_reference);
CREATE INDEX idx_covext_app on covenant_extractions (application_reference);
CREATE INDEX idx_covtest_app on covenant_tests (application_reference);
CREATE INDEX idx_covtest_covenant on covenant_tests (covenant_id);
CREATE INDEX idx_cp_app_facility on condition_precedents (application_reference, facility_ref);
CREATE INDEX idx_cp_status on condition_precedents (status);
CREATE INDEX idx_cpt_cp on client_planning_templates (counterparty_reference);
CREATE INDEX idx_crm_key on crm_write_back (idempotency_key);
CREATE INDEX idx_crm_subject on crm_write_back (subject_ref);
CREATE INDEX idx_decision_app on credit_decisions (application_reference);
CREATE INDEX idx_dev_case on cad_deviations (cad_case_id);
CREATE INDEX idx_disb_app_facility on disbursements (application_reference, facility_ref);
CREATE INDEX idx_disb_status on disbursements (status);
CREATE INDEX idx_doc_sha256 on stored_document (sha256);
CREATE INDEX idx_doc_subject on stored_document (subject_type, subject_ref);
CREATE INDEX idx_doc_subject_ref on stored_document (subject_ref);
CREATE INDEX idx_docexec_doc on document_executions (doc_ref);
CREATE INDEX idx_docexec_pkg on document_executions (exec_ref);
CREATE INDEX idx_exec_status on execution_packages (status);
CREATE INDEX idx_exec_subject on execution_packages (subject_ref);
CREATE INDEX idx_gendoc_app on generated_documents (application_reference);
CREATE INDEX idx_gendoc_status on generated_documents (status);
CREATE INDEX idx_ingest_canonical on ingestion_records (canonical_ref);
CREATE INDEX idx_llm_usage_at on llm_usage (occurred_at);
CREATE INDEX idx_llm_usage_cap on llm_usage (capability);
CREATE INDEX idx_llm_usage_subject on llm_usage (subject_ref);
CREATE INDEX idx_mer_app on mer_items (application_reference);
CREATE INDEX idx_mer_due on mer_items (due_date);
CREATE INDEX idx_mer_owner on mer_items (owner);
CREATE INDEX idx_mer_status on mer_items (status);
CREATE INDEX idx_notify_approve_token on notifications (approve_token_hash);
CREATE INDEX idx_notify_event on notifications (event_type);
CREATE INDEX idx_notify_reject_token on notifications (reject_token_hash);
CREATE INDEX idx_notify_status on notifications (status);
CREATE INDEX idx_notify_subject on notifications (subject_type, subject_ref);
CREATE INDEX idx_noting_status on notings (status);
CREATE INDEX idx_noting_subject on notings (subject_ref);
CREATE INDEX idx_noting_type on notings (noting_type);
CREATE INDEX idx_pcomm_app on proposal_commentary (application_reference);
CREATE INDEX idx_pcomm_section on proposal_commentary (section);
CREATE INDEX idx_perf_app on perfection_cases (application_ref);
CREATE INDEX idx_perf_status on perfection_cases (status);
CREATE INDEX idx_perf_subject on perfection_cases (subject_type, subject_ref);
CREATE INDEX idx_perfstep_case on perfection_steps (case_ref);
CREATE INDEX idx_perfstep_key on perfection_steps (case_ref, step_key);
CREATE INDEX idx_pfms_app_facility on pf_milestones (application_reference, facility_ref);
CREATE INDEX idx_pfms_seq on pf_milestones (application_reference, facility_ref, sequence);
CREATE INDEX idx_pfres_app on pf_reserve_accounts (application_reference);
CREATE INDEX idx_proposal_app on credit_proposals (application_reference);
CREATE INDEX idx_qmsg_ref on query_messages (query_ref);
CREATE INDEX idx_query_addressee on query_threads (addressee);
CREATE INDEX idx_query_status on query_threads (status);
CREATE INDEX idx_query_subject on query_threads (subject_type, subject_ref);
CREATE INDEX idx_rpmt_app_facility on repayments (application_reference, facility_ref);
CREATE INDEX idx_rpmt_status on repayments (status);
CREATE INDEX idx_sched_app on covenant_schedules (application_reference);
CREATE INDEX idx_sched_covenant on covenant_schedules (covenant_id);
CREATE INDEX idx_sched_due on covenant_schedules (current_due_date);
CREATE INDEX idx_sig_doc on signatories (document_id);
CREATE INDEX idx_srm_status on srm_reviews (status);
CREATE INDEX idx_srm_subject on srm_reviews (subject_ref);
CREATE INDEX idx_vote_app on committee_votes (application_reference);
CREATE INDEX idx_vote_decision on committee_votes (decision_id);
