-- R10-E — standalone RAROC workflow.
--
-- A RAROC case that exists WITHOUT a LoanApplication: a risk-adjusted-return quote for a
-- prospective transaction that has no deal yet. It captures its own facility / collateral /
-- limit / guarantor / group / rating / repayment inputs and is priced through the SAME
-- deterministic engines the deal path uses (CapitalEngine, PricingEngine, FtpService) — there is
-- no second implementation of the arithmetic.
--
-- application_reference is deliberately NULLABLE here. Every other risk-service table that
-- carries it (pricing_results, capital_results, ratings) declares it NOT NULL because it names a
-- real application; a standalone case genuinely has no deal, and a synthetic reference would
-- corrupt the meaning of that column for every reader. It stays NULL until a named human
-- ATTACHES the case to a deal, so `application_reference IS NOT NULL` is exactly "a human linked
-- this case". seeded_from_reference is separate: it records where the INPUTS were copied from on
-- the "from CP" path, which is provenance, not ownership.
--
-- This is a NEW table, so NOT NULL is safe on a fresh create; the numeric/boolean engine outputs
-- still carry DDL defaults so a future ALTER-shaped change (and any hand-inserted row) has a
-- truthful zero rather than a refusal.
--
-- Note on indexes: the entity declares @Index(name = "idx_raroc_case_ref", unique = true) on
-- caseRef; that is served by the inline UNIQUE constraint below, matching how V1 rendered
-- risk_notes.risk_note_ref (inline UNIQUE, no separate unique index).

CREATE TABLE raroc_cases (
    id                     integer,
    case_ref               varchar(24)  not null unique,
    application_reference   varchar(30),
    seeded_from_reference   varchar(30),
    input_source           varchar(20)  not null,
    status                 varchar(20)  not null,
    counterparty_ref       varchar(40),
    counterparty_name      varchar(200),
    jurisdiction           varchar(20)  not null,
    segment                varchar(40)  not null,
    sector                 varchar(40),
    facility_type          varchar(40)  not null,
    requested_amount       float        not null default 0,
    currency               varchar(8)   not null,
    tenor_months           integer      not null default 0,
    collateral_type        varchar(40),
    collateral_value       float        not null default 0,
    secured                boolean      not null default 0,
    repayment_profile      varchar(30),
    moratorium_months      integer      not null default 0,
    limit_reference        varchar(60),
    limit_headroom         float        not null default 0,
    guarantor_name         varchar(200),
    guarantee_amount       float        not null default 0,
    group_reference        varchar(60),
    group_name             varchar(200),
    assumed_grade          varchar(5)   not null,
    rating_source          varchar(20)  not null,
    assumed_dscr           float        not null default 0,
    due_diligence_done     boolean      not null default 0,
    pd                     float        not null default 0,
    lgd                    float        not null default 0,
    pricing_ead            float        not null default 0,
    capital_ead            float        not null default 0,
    exposure_class         varchar(40),
    applied_risk_weight    float        not null default 0,
    rwa                    float        not null default 0,
    capital_required       float        not null default 0,
    capital_ratio          float        not null default 0,
    expected_loss          float        not null default 0,
    capital_charge         float        not null default 0,
    cost_of_funds_amount   float        not null default 0,
    opex_amount            float        not null default 0,
    recommended_rate       float        not null default 0,
    raroc                  float        not null default 0,
    hurdle_raroc           float        not null default 0,
    below_hurdle           boolean      not null default 0,
    capital_trace          varchar(8000),
    pricing_breakdown      varchar(8000),
    pricing_detail         varchar(16000),
    -- Three separate note columns on purpose: the pricer's own note, the attaching human's note and
    -- the withdrawal reason are written by three different actors at three different transitions.
    -- One shared column would let each transition erase the previous actor's rationale.
    notes                  varchar(1000),
    attach_note            varchar(1000),
    withdraw_reason        varchar(1000),
    created_by             varchar(120) not null,
    priced_by              varchar(120),
    attached_by            varchar(120),
    priced_at              timestamp,
    attached_at            timestamp,
    created_at             timestamp,
    updated_at             timestamp,
    primary key (id)
);

CREATE INDEX idx_raroc_case_app on raroc_cases (application_reference);
CREATE INDEX idx_raroc_case_seed on raroc_cases (seeded_from_reference);
CREATE INDEX idx_raroc_case_status on raroc_cases (status);
