package com.helix.limit.service;

import java.util.Map;

/**
 * The BUILT-IN values of the EXPOSURE_LIMITS keys B4 introduced — EQUAL to what config-service's RulePackSeeder
 * ships ({@code exposureLimits(...)}). A pack seeded before these keys existed (the seeder never rewrites an
 * existing pack's payload) reads them from here, and every threshold says which source answered
 * ({@code BUILT_IN_DEFAULT} vs {@code PACK}); e2e_exposure_norm_escalation asserts the two agree. The keys every
 * shipped pack has always carried ({@code capital_base} and the four percentages) have no default: absent is a 409.
 */
public final class ExposureNormDefaults {

    private ExposureNormDefaults() {
    }

    /** The bank's total credit exposure as at the last reporting date (the SECTOR / GEOGRAPHY denominator). */
    public static final double PORTFOLIO_BASE = 500_000_000_000d;

    /** A single deal's unsecured portion, as a fraction of capital_base. */
    public static final double UNSECURED_PCT_CAPITAL = 0.05;

    /** The DoA authority a breach of each norm requires. */
    public static final Map<String, String> BREACH_ESCALATION = Map.of(
            ExposureNormService.SINGLE_NAME, "BOARD_COMMITTEE",
            ExposureNormService.GROUP, "BOARD_COMMITTEE",
            ExposureNormService.SECTOR, "CREDIT_COMMITTEE",
            ExposureNormService.GEOGRAPHY, "CREDIT_COMMITTEE",
            ExposureNormService.UNSECURED, "CREDIT_COMMITTEE");
}
