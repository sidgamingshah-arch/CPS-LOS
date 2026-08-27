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
     * News / adverse-media aggregator. Deliberately SEPARATE from
     * {@link #SANCTIONS_SCREENING}: a news item is an advisory signal a human reviews, and it
     * must never create, clear or otherwise touch a screening hit (which carries real
     * dispositions and gates CDD sign-off).
     */
    NEWS_MEDIA
}
