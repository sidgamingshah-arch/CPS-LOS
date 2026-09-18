package com.helix.common.export;

/**
 * Downstream consumers of Helix canonical outbound feeds (PRD downstream
 * ERM/Finance/CPR interfaces). The outbound counterpart to {@link
 * com.helix.common.ingest.SourceSystem}.
 */
public enum DownstreamSystem {
    ERM,            // Enterprise Risk Management — obligor/exposure risk records + the rating of record
    FINANCE_GL,     // Finance / General Ledger — provisioning & accounting entries
    CPR,            // Credit Policy / Portfolio Reporting — composition & concentration
    REGULATORY,     // Regulatory reporting feeds
    CRILC,          // RBI Central Repository of Information on Large Credits — large-credit reporting
    SYNDICATION,    // Syndicate participant statements — per-lender share/funded/fees feed
    CRM,            // Customer Relationship Management — case/decision status write-back + credit proposal
    CORE_BANKING,   // Core banking / product processors — the sanctioned limit structure they enforce
    EDW             // Enterprise Data Warehouse — profitability / risk-adjusted-return (RAROC) analytics
}
