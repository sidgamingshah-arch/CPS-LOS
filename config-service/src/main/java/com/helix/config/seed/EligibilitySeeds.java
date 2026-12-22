package com.helix.config.seed;

import java.util.List;
import java.util.Map;

import static com.helix.config.seed.DecisioningSeeder.map;

/**
 * BDB H.1 — one ILLUSTRATIVE SME eligibility policy per jurisdiction (the bank's product policy
 * supplies the real criteria), shipped inactive. Validated by helix-common {@code EligibilityPolicySchema}.
 */
final class EligibilitySeeds {

    private EligibilitySeeds() {
    }

    static void seed(DecisioningSeeder.Sink sink) {
        sink.seed("ELIGIBILITY_POLICY", "SME_STANDARD", "IN-RBI", policy("INR", 50_000_000d));
        sink.seed("ELIGIBILITY_POLICY", "SME_STANDARD", "AE-CBUAE", policy("AED", 20_000_000d));
    }

    private static Map<String, Object> policy(String currency, double maxAmount) {
        return map(
                "label", "SME standard eligibility (illustrative)",
                "priority", 100,
                "scope", map("segments", List.of("SME")),
                "rules", List.of(
                        map("id", "CURRENCY", "label", "Lending currency is " + currency, "severity", "HARD",
                                "fact", "currency", "op", "EQ", "value", currency, "reasonCode", "DR_ELIGIBILITY"),
                        map("id", "MAX_AMOUNT", "label", "Within the SME product maximum", "severity", "HARD",
                                "fact", "requestedAmount", "op", "LTE", "value", maxAmount,
                                "reasonCode", "DR_ELIGIBILITY"),
                        map("id", "MAX_TENOR", "label", "Tenor within 84 months", "severity", "SOFT",
                                "fact", "tenorMonths", "op", "LTE", "value", 84),
                        map("id", "COLLATERAL_COVER", "label", "Collateral cover at least 0.5x", "severity", "SOFT",
                                "fact", "collateralCover", "op", "GTE", "value", 0.5)),
                "illustrative", true,
                // Shipped INACTIVE: an active policy would start blocking routing of every SME deal the
                // moment it is delivered. A bank activates its own through maker-checker.
                "active", false);
    }
}
