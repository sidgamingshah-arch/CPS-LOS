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
    RATING_AGENCY
}
