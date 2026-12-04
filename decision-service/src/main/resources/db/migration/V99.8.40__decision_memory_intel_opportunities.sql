-- V99.8.40 — F2 decision memory, F3 company and industry intelligence, F4 book-level RM next-best-action.
--
-- Version: assigned to the F2–F4 unit, above every decision-service migration on its base (V99.8.11, the policy
-- library). Flyway runs with out-of-order=false and validate-on-migrate=true, so it must sort above everything a
-- database has applied.
--
-- Shape: six NEW tables, no existing row touched.
--   decision_memory_entries   — one row per past decision / amendment / closure, its facets and related-entity keys,
--                               DERIVED from decision-service's own rows plus the owning services' reads (an index,
--                               rebuilt by fingerprint; nothing of record lives here);
--   decision_memory_passages  — the citable passages of an entry (rationale, condition, deviation, covenant, proposal
--                               section, memo narrative of record), each naming the row / version it quotes;
--   decision_memory_answers   — every question / analytics narrative asked of the memory and the advisory answer;
--   company_intel_narratives  — advisory company / industry narratives (AI-drafted from cited facts) and their review;
--   opportunity_actions       — what a named RM did with a book opportunity (TAKEN / DISMISSED, reason, the score as
--                               it stood) and the application it converted into;
--   value_chain_leads         — supplier / customer leads proposed from value-chain data and their maker-checker
--                               decision (only when the governed policy allows leads at all).
CREATE TABLE decision_memory_entries (
    id integer,
    entry_key varchar(80) not null,
    kind varchar(20) not null,
    decision_id bigint,
    amendment_id bigint,
    application_reference varchar(40),
    counterparty_ref varchar(60),
    counterparty_name varchar(300),
    counterparty_id bigint,
    group_id bigint,
    group_ref varchar(60),
    group_name varchar(300),
    jurisdiction varchar(20),
    segment varchar(40),
    sector varchar(80),
    facility_type varchar(80),
    final_grade varchar(10),
    authority varchar(40),
    outcome varchar(30),
    request_type varchar(20),
    request_type_basis varchar(200),
    decision_mode varchar(40),
    amount double precision,
    currency varchar(8),
    amount_basis varchar(200),
    routed_by varchar(120),
    decided_by varchar(120),
    decided_at timestamp,
    routed_at timestamp,
    proposal_id bigint,
    proposal_version integer,
    proposal_generated_at timestamp,
    proposal_signed_off_by varchar(120),
    first_proposal_at timestamp,
    voters varchar(1000),
    condition_count integer default 0 not null,
    deviation_count integer default 0 not null,
    covenant_count integer default 0 not null,
    narrative_count integer default 0 not null,
    related_keys clob,
    facets clob,
    enrichment clob,
    enrichment_complete boolean default 0 not null,
    fingerprint varchar(64) not null,
    indexed_at timestamp,
    primary key (id));
CREATE UNIQUE INDEX idx_dm_entry_key on decision_memory_entries (entry_key);
CREATE INDEX idx_dm_entry_cp on decision_memory_entries (counterparty_ref);
CREATE INDEX idx_dm_entry_app on decision_memory_entries (application_reference);

CREATE TABLE decision_memory_passages (
    id integer,
    entry_id bigint not null,
    ordinal integer not null,
    source_type varchar(30) not null,
    source_id bigint,
    label varchar(300) not null,
    citation_path varchar(300),
    proposal_version integer,
    text clob not null,
    primary key (id));
CREATE INDEX idx_dm_passage_entry on decision_memory_passages (entry_id);

CREATE TABLE decision_memory_answers (
    id integer,
    kind varchar(20) not null,
    question varchar(1000) not null,
    asked_by varchar(120) not null,
    asked_at timestamp,
    scope varchar(20) not null,
    mode varchar(20) not null,
    llm_drafted boolean default 0 not null,
    advisory boolean default 1 not null,
    result clob,
    primary key (id));
CREATE INDEX idx_dm_answer_actor on decision_memory_answers (asked_by);

CREATE TABLE company_intel_narratives (
    id integer,
    counterparty_ref varchar(60) not null,
    sector varchar(80),
    requested_by varchar(120) not null,
    requested_at timestamp,
    mode varchar(20) not null,
    llm_drafted boolean default 0 not null,
    advisory boolean default 1 not null,
    status varchar(20) not null,
    facts_sha256 varchar(64),
    result clob,
    reviewed_by varchar(120),
    reviewed_at timestamp,
    review_note varchar(1000),
    primary key (id));
CREATE INDEX idx_ci_narrative_cp on company_intel_narratives (counterparty_ref);

CREATE TABLE opportunity_actions (
    id integer,
    counterparty_ref varchar(60) not null,
    counterparty_name varchar(300),
    rm_id varchar(120),
    opportunity_type varchar(40) not null,
    action varchar(20) not null,
    reason varchar(1000) not null,
    acted_by varchar(120) not null,
    acted_at timestamp,
    score double precision,
    band varchar(20),
    score_snapshot clob,
    policy_source varchar(80),
    status varchar(20) not null,
    conversion_ref varchar(40),
    converted_by varchar(120),
    converted_at timestamp,
    conversion_note varchar(1000),
    primary key (id));
CREATE INDEX idx_opp_action_cp on opportunity_actions (counterparty_ref);
CREATE INDEX idx_opp_action_rm on opportunity_actions (rm_id);

CREATE TABLE value_chain_leads (
    id integer,
    source_counterparty_ref varchar(60) not null,
    source_counterparty_name varchar(300),
    lead_name varchar(300) not null,
    relation varchar(20) not null,
    evidence varchar(1000) not null,
    status varchar(20) not null,
    proposed_by varchar(120) not null,
    proposed_at timestamp,
    proposal_note varchar(1000),
    decided_by varchar(120),
    decided_at timestamp,
    decision_note varchar(1000),
    policy_source varchar(80),
    contacted boolean default 0 not null,
    primary key (id));
CREATE INDEX idx_vcl_source on value_chain_leads (source_counterparty_ref);
