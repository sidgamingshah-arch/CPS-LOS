-- R9-J — ICR country review (multi-FI tagged, simultaneous renewal).
--
-- Two new aggregates in decision-service:
--   icr_country_reviews  — one country's institutional-credit-risk review: the QUOTED country
--                          assessment, the routed authority for the COMBINED renewal, the
--                          named-human sanction, and the explicit degradation flag.
--   icr_review_lines     — one row per financial institution tagged to that country: its QUOTED
--                          line / utilisation / rating / expiry, its OWN proposed outcome, its OWN
--                          authority band and its OWN named-human decision.
--
-- Figure columns are NULLABLE ON PURPOSE. When limit-service or risk-service cannot be read the
-- review stores NULL plus a named reason rather than a fabricated 0 — a figure-bearing review that
-- silently renders zeros is worse than one that says it could not read the source of record.
--
-- Versioned 2.10 (not 2) so this migration cannot collide with another unit's V2 in the same
-- coordinated round; it still orders immediately after any V2 and before V3.

CREATE TABLE icr_country_reviews (
    id integer,
    review_ref varchar(20) not null unique,
    country varchar(5) not null,
    jurisdiction varchar(20) not null,
    currency varchar(5),
    as_of_date varchar(12) not null,
    status varchar(20) not null check (status in ('DRAFT','RENEWAL_PROPOSED','COMPLETED','PARTIAL','CANCELLED')),
    raised_by varchar(60) not null,
    country_assessment varchar(4000),
    fi_count integer not null,
    combined_line_amount float,
    combined_utilisation float,
    worst_grade varchar(10),
    required_authority varchar(30),
    rule_applied varchar(400),
    committee boolean not null,
    quorum_required integer not null,
    committee_label varchar(120),
    committee_composition varchar(200),
    combined_proposed_amount float,
    proposed_by varchar(60),
    proposed_at timestamp,
    decided_by varchar(60),
    decider_role varchar(30),
    decided_at timestamp,
    decision_note varchar(2000),
    degraded boolean not null,
    degradation_note varchar(2000),
    commentary_advisory boolean not null,
    commentary_status varchar(12) not null check (commentary_status in ('NONE','DRAFT','CONFIRMED')),
    commentary varchar(6000),
    commentary_confirmed_by varchar(60),
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);

CREATE TABLE icr_review_lines (
    id integer,
    review_id bigint not null,
    review_ref varchar(20) not null,
    ordinal integer not null,
    counterparty_ref varchar(30) not null,
    counterparty_name varchar(255),
    country varchar(5),
    segment varchar(40),
    application_reference varchar(30) not null,
    tag_source varchar(200),
    grade varchar(10),
    pd float,
    rating_confirmed boolean,
    sanctioned_amount float,
    outstanding float,
    currency varchar(5),
    expiry_date varchar(12),
    limit_node_ref varchar(30),
    limit_node_id bigint,
    limit_node_count integer not null,
    proposed_outcome varchar(12) check (proposed_outcome in ('RENEW','REPRICE','REDUCE','DECLINE')),
    proposed_amount float,
    proposed_rate float,
    proposed_tenor_months integer,
    proposed_expiry_date varchar(12),
    proposal_note varchar(1000),
    required_authority varchar(30),
    rule_applied varchar(400),
    outcome_status varchar(12) not null check (outcome_status in ('PENDING','APPROVED','DECLINED','BLOCKED')),
    decided_by varchar(60),
    decider_role varchar(30),
    decided_at timestamp,
    decision_note varchar(1000),
    applied boolean not null,
    apply_note varchar(1000),
    degraded boolean not null,
    degradation_note varchar(1000),
    created_at timestamp,
    updated_at timestamp,
    primary key (id)
);

CREATE INDEX idx_icr_country on icr_country_reviews (country);
CREATE INDEX idx_icr_status on icr_country_reviews (status);
CREATE INDEX idx_icrline_review on icr_review_lines (review_id);
CREATE INDEX idx_icrline_ref on icr_review_lines (review_ref);
CREATE INDEX idx_icrline_cp on icr_review_lines (counterparty_ref);
