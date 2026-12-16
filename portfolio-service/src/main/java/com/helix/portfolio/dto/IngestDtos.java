package com.helix.portfolio.dto;

/** Vendor-shaped (raw) payloads accepted by portfolio connectors. */
public final class IngestDtos {

    private IngestDtos() {
    }

    /** Raw core-banking facility/conduct feed (pre-canonical field names). */
    public record RawCoreBankingFeed(String facilityRef, double sanctionedLimit, double outstanding,
                                     String currency, int overdueDays, Double conductRating, String accountStatus) {
    }

    /**
     * Raw core-banking ACCOUNT-CONDUCT feed (roadmap D2): one account of one obligor for one period, with its metric
     * values keyed by the governed {@code ACCOUNT_CONDUCT_METRIC} code. A numeric metric's value is a number; a CODE
     * metric's (e.g. {@code SMA_STATUS}) a string from the metric's allowed values. Dates are ISO {@code yyyy-MM-dd}.
     */
    @com.fasterxml.jackson.annotation.JsonIgnoreProperties(ignoreUnknown = true)
    public record RawAccountConductFeed(String counterpartyRef, String accountRef, String facilityRef, String currency,
                                        String periodStart, String periodEnd, String periodLabel,
                                        java.util.Map<String, Object> metrics) {
    }
}
