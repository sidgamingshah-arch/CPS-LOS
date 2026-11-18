-- R2-D — the two INBOUND collateral seams: unauthenticated e-mail, and COLLATERAL_REGISTRY.
--
-- VERSION: origination-service's highest applied migration at the time of writing is V104
-- (V1, V2, V103, V103.5, V104). `out-of-order` is unset (so false) and `validate-on-migrate` is
-- true, so a version sorting BELOW an applied one is a hard startup failure: V105 is taken as
-- strictly above the floor, and the gap under V103 is unusable ground rather than a free slot.
--
-- WHAT THIS MIGRATION DOES, precisely:
--
--  1. ADDS `inbound_mail_items` + `inbound_mail_attachments`. An e-mail is unauthenticated,
--     unsolicited input, so it lands attached to NOTHING: the mail row records that a message
--     arrived and the attachment row QUARANTINES its bytes. A named human's accept gate is what
--     promotes those bytes into the governed DMS + `documents` lane, reaching exactly the state a
--     hand upload reaches and not one step further — the figure still needs extract -> confirm or
--     revalue -> human apply. Nothing on either table is an authoritative figure.
--
--  2. ADDS `collateral_charge_searches`: one advisory row per holding per registry search, carrying
--     the registry's answer verbatim plus the one credit-consequential determination — whether a
--     PRIOR CHARGE exists (the bank's security ranking behind somebody else's).
--
--  3. ADDS six NULLABLE columns to `collaterals` for the bank's own ruling on such a finding.
--     They are written ONLY by the named-human review gate; the registry feed never writes any of
--     them, which is what keeps an unauthenticated third party from re-ranking the bank's security.
--     `prior_charge_status` NULL therefore means "no human has ruled" — including after a search has
--     reported a prior charge. That null is load-bearing, not an omission.
--
-- SQLite notes. Every column added to the EXISTING, populated `collaterals` table is NULLABLE, so
-- none can hit SQLite's refusal of `ADD COLUMN ... NOT NULL` with no default. The NOT NULL columns
-- on the NEW tables all carry a DDL default or are populated by the inserting code path. No table is
-- rebuilt here, so no index is lost and no rowid high-water mark moves. None of the column names
-- collide with a SQLite keyword (checked: `subject`, `body`, `content`, `status`, `ordinal`,
-- `charges`, `filename` are all free; the keyword cases this codebase already carries — `primary`,
-- `limit`, `trigger` — do not arise).


-- ============================================================ 1. inbound mail

CREATE TABLE inbound_mail_items (
    id                      integer,
    message_id              varchar(200) not null,
    from_address            varchar(255),
    to_address              varchar(255),
    subject                 varchar(500),
    body                    clob,
    received_at             timestamp,
    source_system           varchar(40) not null,
    source_vendor           varchar(80),
    source_reference        varchar(200),
    source_payload_version  varchar(20),
    -- NULL when nothing matched, when the text named several deals, or when the matched reference
    -- names no real deal. A mail is never filed against a guessed deal.
    matched_subject_ref     varchar(30),
    match_basis             varchar(40),
    suggested_document_kind varchar(40),
    -- Always 'engine:inbound-mail' — a fixed keyword list, no model on this path.
    classified_by           varchar(60),
    advisory                boolean not null default 1,
    status                  varchar(20) not null default 'RECEIVED',
    attachment_count         integer not null default 0,
    warnings                varchar(2000),
    ingested_by             varchar(120),
    -- The deal a named human actually filed it against. NULL until accepted.
    accepted_reference      varchar(30),
    reviewed_by             varchar(120),
    reviewed_at             timestamp,
    review_note             varchar(500),
    created_at              timestamp,
    primary key (id)
);

CREATE INDEX idx_mail_message on inbound_mail_items (message_id);
CREATE INDEX idx_mail_matched_ref on inbound_mail_items (matched_subject_ref);
CREATE INDEX idx_mail_accepted_ref on inbound_mail_items (accepted_reference);
CREATE INDEX idx_mail_status on inbound_mail_items (status);

CREATE TABLE inbound_mail_attachments (
    id                      integer,
    mail_item_id            bigint not null,
    ordinal                 integer not null default 0,
    filename                varchar(260) not null,
    content_type            varchar(160),
    size_bytes              bigint,
    sha256                  varchar(80),
    -- The quarantined bytes. They reach the governed DMS only when a named human promotes them.
    content                 blob,
    promoted_document_id    bigint,
    promoted_stored_doc_id  bigint,
    created_at              timestamp,
    primary key (id)
);

CREATE INDEX idx_mail_att_item on inbound_mail_attachments (mail_item_id);


-- ============================================================ 2. collateral charge searches

CREATE TABLE collateral_charge_searches (
    id                      integer,
    collateral_id           bigint not null,
    -- NULL for an OBLIGOR-LEVEL holding, which has no owning deal (same reason application_reference
    -- is nullable on collateral_revaluations since V2).
    application_reference   varchar(30),
    counterparty_ref        varchar(40),
    registry_name           varchar(120),
    registry_jurisdiction   varchar(20),
    asset_class             varchar(40),
    asset_identifier        varchar(120),
    owner_name              varchar(200),
    -- The REGISTRY's own answer for this asset: SEARCHED | NO_RECORD | ASSET_NOT_FOUND |
    -- REGISTRY_UNAVAILABLE. Deliberately NOT the same question as "was this deal searched" — the
    -- deal's search COVERAGE is counted over holdings, never inferred from whether a row came back.
    registry_search_status  varchar(30) not null default 'SEARCHED',
    searched_as_of          date,
    -- 0 is a real, positive, clean answer. It must never be read as "not searched".
    charges_reported        integer not null default 0,
    charges                 varchar(8000),
    -- THE credit-consequential determination.
    prior_charge_reported   boolean not null default 0,
    bank_charge_found       boolean not null default 0,
    prior_charge_basis      varchar(300),
    prior_charge_holder     varchar(200),
    prior_charge_amount     float,
    prior_charge_date       date,
    prior_charge_ranking    integer,
    advisory                boolean not null default 1,
    -- PENDING only when there IS a finding to rule on; a clean search is NOT_REQUIRED rather than a
    -- row that sits in the review queue for ever.
    review_status           varchar(20) not null default 'PENDING',
    ingested_by             varchar(120),
    reviewed_by             varchar(120),
    reviewed_at             timestamp,
    review_note             varchar(500),
    source_system           varchar(40) not null default 'COLLATERAL_REGISTRY',
    source_vendor           varchar(80),
    source_reference        varchar(200),
    source_payload_version  varchar(20),
    created_at              timestamp,
    primary key (id)
);

CREATE INDEX idx_charge_search_collateral on collateral_charge_searches (collateral_id);
CREATE INDEX idx_charge_search_app on collateral_charge_searches (application_reference);


-- ============================================================ 3. the human ruling, on collaterals

-- Written ONLY by the named-human review gate (CollateralRegistryService#reviewFinding). The
-- COLLATERAL_REGISTRY feed writes none of these, by design: a registry-reported prior charge must
-- not silently re-rank the bank's security. All nullable — see the SQLite note in the header.
ALTER TABLE collaterals ADD COLUMN registry_asset_id varchar(120);
ALTER TABLE collaterals ADD COLUMN prior_charge_status varchar(20);
ALTER TABLE collaterals ADD COLUMN charge_ranking integer;
ALTER TABLE collaterals ADD COLUMN prior_charge_search_id bigint;
ALTER TABLE collaterals ADD COLUMN prior_charge_confirmed_by varchar(120);
ALTER TABLE collaterals ADD COLUMN prior_charge_confirmed_at timestamp;

CREATE INDEX idx_collateral_registry_asset on collaterals (registry_asset_id);
