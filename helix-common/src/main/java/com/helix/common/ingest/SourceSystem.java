package com.helix.common.ingest;

/** External source systems Helix ingests from (PRD §8 integrations). */
public enum SourceSystem {
    CREDIT_BUREAU,
    CORPORATE_REGISTRY,
    GST_TAX,
    SANCTIONS_SCREENING,
    CORE_BANKING,
    MARKET_DATA,
    DOCUMENT_STORE,
    COLLATERAL_REGISTRY,
    CRM,
    /**
     * Unauthenticated inbound e-mail (a monitored mailbox). Deliberately SEPARATE from every
     * other source: the twelve {@code EMAIL_TEMPLATE} lanes in this platform are all OUTBOUND, and
     * every other {@code SourceSystem} here is a system the bank chose to integrate with and whose
     * payload shape it agreed. An inbound mail is neither — it is UNSOLICITED input from whoever
     * chose to send it, the least trustworthy thing that can enter the platform.
     *
     * <p>Two consequences are structural, not stylistic. First, mail content is <b>DATA, NEVER
     * INSTRUCTIONS</b>: an imperative in a mail body ("apply the revised valuation of 90m") is text
     * to store and show a human, never something any code acts on. Second, a mail reaches an
     * authoritative figure only through the SAME named-human gate a hand-uploaded document does,
     * and never one step further — so an ingest attaches nothing to a deal by itself and writes no
     * figure at all.
     */
    INBOUND_MAIL,
    /**
     * News / adverse-media aggregator. Deliberately SEPARATE from
     * {@link #SANCTIONS_SCREENING}: a news item is an advisory signal a human reviews, and it
     * must never create, clear or otherwise touch a screening hit (which carries real
     * dispositions and gates CDD sign-off).
     */
    NEWS_MEDIA,
    /**
     * External credit-rating agency feed (S&P / Moody's / Fitch / CRISIL / ICRA …). Deliberately
     * SEPARATE from {@link #CREDIT_BUREAU}: an agency's published issuer rating is an opinion on
     * the same scale space as the bank's own master ladder, and it reaches the deterministic ECRA
     * capital path (through the authored notch equivalence and a human acceptance) in a way a
     * bureau score never does.
     */
    RATING_AGENCY,
    /**
     * Auto-scoring, the CPS rating-model workbench (built-in module {@code modules/autoscoring},
     * port 8093). It is the bank's OWN model-authoring and assessment tool, deliberately SEPARATE
     * from {@link #RATING_AGENCY}: an agency publishes an external opinion on an obligor, whereas
     * Auto-scoring is where the bank authors, versions and measures its own rating models and
     * where per-question answers with evidence are drafted.
     *
     * <p>Every CPS pull from it is server-to-server and read-only. config-service pulls a PUBLISHED
     * model revision's grade-to-PD calibration package; other units may pull per-question answers.
     * Nothing it supplies is a figure of record on arrival: a calibration reaches the figure path
     * only as an INACTIVE, UNSIGNED {@code RATING_PD_MAP} draft that two named humans must sign
     * (policy + model risk, neither the importer nor the revision's upstream authors), and an
     * answer only through a named human's adoption. Ingestion itself writes no figure of record.
     */
    AUTOSCORING,
    /**
     * The bank's OWN internal rating system of record (for example an "ICON"-style corporate rating system),
     * reached through the generic adapter contract in risk-service (roadmap D1, docs/INTEGRATIONS.md
     * "Internal rating system adapter"). Deliberately SEPARATE from {@link #RATING_AGENCY} (an external
     * opinion) and from {@link #AUTOSCORING} (CPS's model workbench): this system's grade is the bank's own
     * rating of record WHEN the jurisdiction's governed {@code RATING_SYSTEM_OF_RECORD} mode says
     * EXTERNAL_OF_RECORD, and only a reference view beside Helix's rating otherwise.
     *
     * <p>CPS sends an outbound rating request mapped from its own records through the governed
     * {@code INTERNAL_RATING_FIELD_MAP} (never re-keyed), and ingests the system's grade, PD (when the system
     * publishes one) and rationale idempotently on {@code (INTERNAL_RATING_SYSTEM, idempotencyKey)}. The
     * system's own scale value is carried VERBATIM; its mapping onto the master ladder is authored config
     * ({@code INTERNAL_RATING_SYSTEM.gradeEquivalence}), and a value with no authored equivalence stays
     * UNMAPPED and can never be a rating of record.</p>
     */
    INTERNAL_RATING_SYSTEM,
    /**
     * An Account Aggregator (India's consent-based financial-information sharing): a borrower's bank statement held
     * at ANOTHER bank, delivered only under the customer's consent (roadmap D3, {@link ExternalData.Domain#AA}).
     * Deliberately SEPARATE from {@link #CORE_BANKING}, which is the bank's OWN account conduct.
     */
    ACCOUNT_AGGREGATOR,
    /**
     * A litigation-search provider (court records, tribunals, DRT / NCLT): the cases a counterparty is party to
     * (roadmap D3, {@link ExternalData.Domain#LITIGATION}). Advisory; a case never changes a KYC, rating or limit
     * state by itself.
     */
    LITIGATION_REGISTRY,
    /**
     * A national identity register checked electronically (eKYC — e.g. a CPR check in Bahrain), added as configuration
     * through the {@code EXTERNAL_DATA_DOMAIN} master (Theme U). Advisory: a match result never verifies a KYC by itself;
     * the named person who verifies KYC reads it.
     */
    IDENTITY_REGISTRY,
    /**
     * A third-party channel's application intake (Theme I: an online portal, a partner platform, a bank API client)
     * through {@code POST /origination/api/intake/applications}. The vendor is the channel code ({@code CODE_VALUE/CHANNEL})
     * and the idempotency key the channel's own application reference. Deliberately SEPARATE from {@link #CRM}: a CRM pull
     * is the bank's own system, an intake is an outside channel acting only as a registered API client. An intake creates
     * at most a PROSPECT (never an approved obligor) and an application at INTAKE; it decides nothing.
     */
    APPLICATION_INTAKE,
    /**
     * An e-sign / e-stamp provider (U4 lane b): Helix only PULLS the provider's state of a signing request
     * (decision-service {@code /api/esign}); the vendor is the governed {@code ESIGN_PROVIDER} record's code and the
     * key {@code ESIGN/<provider>/<envelopeRef>/<artefact sha256>}. A landing records a NEW signed document; it moves no
     * figure of record.
     */
    ESIGN_PROVIDER,
    /**
     * A commodity broker of a Murabaha (Theme T2): the bank's purchase of the commodity it then sells to the customer
     * on deferred terms. Helix only PULLS the broker's order and its confirmations (decision-service
     * {@code /api/commodity-murabaha}); the vendor is the governed {@code COMMODITY_BROKER} record's code and the key
     * {@code COMMODITY/<broker>/<brokerOrderRef>/<confirmation type>}. A confirmation records the bank's ownership; it
     * moves no figure of record.
     */
    COMMODITY_BROKER
}
