-- Week U3 (lane d): the Account Aggregator consent register. New tables only, so no existing row changes.
--   aa_consents        one row per AA consent: its terms (purpose, FI types, data range, fetch type and frequency,
--                      validity), the AA provider that issued it, the AA's consent handle (what the provider receives),
--                      the customer's AA handle (AES-GCM encrypted by EncryptedStringConverter; customer_handle_index is a
--                      keyed HMAC match index, NULL once anonymised; customer_handle_masked is what every read shows) and
--                      the G3 CONSENT_RECORD it rests on (key, version, evidence) with the policy version it was
--                      registered under. The terms never change: new terms are a new consent. One consent per
--                      (provider, handle).
--   aa_consent_events  append-only: every state transition (who, why, from, to, source), gap-free seq per consent.
-- Twin of the PostgreSQL line (same version, same description): scripts/check_migration_parity.py.
CREATE TABLE aa_consents (id integer, reference varchar(40) not null, counterparty_ref varchar(60) not null,
    aa_provider_code varchar(120) not null, consent_handle varchar(120) not null, customer_handle clob,
    customer_handle_index varchar(64), customer_handle_masked varchar(80), purpose_code varchar(40) not null,
    processing_purpose varchar(40) not null, fi_types clob, data_from date not null, data_to date not null,
    consent_start date not null, consent_expiry date not null, fetch_type varchar(20) not null,
    frequency_unit varchar(10), frequency_value integer, consent_record_key varchar(120) not null,
    consent_record_version integer, evidence_kind varchar(40), evidence_reference varchar(200), policy_version integer,
    status varchar(20) not null, status_changed_at timestamp, registered_by varchar(120) not null,
    registered_at timestamp not null, created_at timestamp not null, primary key (id));
CREATE UNIQUE INDEX uq_aa_consents_reference on aa_consents (reference);
CREATE UNIQUE INDEX ux_aa_consent_handle on aa_consents (aa_provider_code, consent_handle);
CREATE INDEX idx_aa_consents_cp on aa_consents (counterparty_ref);
CREATE INDEX idx_aa_consents_customer on aa_consents (customer_handle_index);
CREATE TABLE aa_consent_events (id integer, consent_id bigint not null, consent_ref varchar(40) not null,
    seq integer not null, from_status varchar(20), to_status varchar(20) not null, actor varchar(120) not null,
    actor_type varchar(10) not null, source varchar(40) not null, reason clob, occurred_at timestamp not null,
    primary key (id));
CREATE UNIQUE INDEX ux_aa_consent_event_seq on aa_consent_events (consent_id, seq);
