package com.helix.common.facility;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme T2: the ONE schema of a {@code PRICING} pack's optional {@code islamic} block — run by config-service at draft
 * (400) and sign-off (409), and again by risk-service's profit-rate engine before it reads the block. A pack without
 * the block is untouched by every path.
 *
 * <pre>
 * "islamic": {
 *   "rateLabel": "PROFIT_RATE",
 *   "methods": {
 *     "MURABAHA":  {"method": "DEFERRED_SALE_ANNUITY", "paymentFrequencyMonths": 1},
 *     "IJARA":     {"method": "LEASE_RENTAL_ANNUITY", "rentalFrequencyMonths": 3, "residualValueShare": 0.10},
 *     "MUSHARAKA": {"method": "EXPECTED_PROFIT_RATE"}
 *   },
 *   "illustrative": true, "note": "..."
 * }
 * </pre>
 *
 * The profit rate is the pack's recommended rate of record, never a second rate: the block only names, per contract,
 * how the schedule figures are worked from it.
 */
public final class IslamicPricingSchema {

    public static final String KEY = "islamic";
    public static final String RATE_LABEL = "PROFIT_RATE";

    /** The one method each contract may declare. */
    public static final Map<IslamicContract, String> METHOD_OF = Map.of(
            IslamicContract.MURABAHA, "DEFERRED_SALE_ANNUITY",
            IslamicContract.IJARA, "LEASE_RENTAL_ANNUITY",
            IslamicContract.MUSHARAKA, "EXPECTED_PROFIT_RATE");

    private static final Set<String> TOP = Set.of("rateLabel", "methods", "illustrative", "note");
    private static final Map<IslamicContract, Set<String>> FIELDS = Map.of(
            IslamicContract.MURABAHA, Set.of("method", "paymentFrequencyMonths"),
            IslamicContract.IJARA, Set.of("method", "rentalFrequencyMonths", "residualValueShare"),
            IslamicContract.MUSHARAKA, Set.of("method"));

    private IslamicPricingSchema() {
    }

    /** True when the PRICING payload carries the block (absent = no Islamic pricing, every path unchanged). */
    public static boolean declares(Map<String, Object> pricingPayload) {
        return pricingPayload != null && pricingPayload.containsKey(KEY);
    }

    /** Every problem with the payload's {@code islamic} block, in plain words; empty when absent or usable. */
    public static List<String> problems(Map<String, Object> pricingPayload) {
        List<String> out = new ArrayList<>();
        if (!declares(pricingPayload)) return out;
        if (!(pricingPayload.get(KEY) instanceof Map<?, ?> block)) {
            out.add("islamic must be an object {rateLabel, methods}");
            return out;
        }
        for (Object k : block.keySet()) {
            if (!TOP.contains(String.valueOf(k))) out.add("islamic." + k + " is not a field (rateLabel, methods, illustrative, note)");
        }
        if (!RATE_LABEL.equals(block.get("rateLabel"))) {
            out.add("islamic.rateLabel must be " + RATE_LABEL + " (was " + block.get("rateLabel") + ")");
        }
        if (block.get("illustrative") != null && !(block.get("illustrative") instanceof Boolean)) {
            out.add("islamic.illustrative must be true or false");
        }
        if (!(block.get("methods") instanceof Map<?, ?> methods) || methods.isEmpty()) {
            out.add("islamic.methods must name at least one contract (MURABAHA, IJARA, MUSHARAKA)");
            return out;
        }
        for (Map.Entry<?, ?> e : methods.entrySet()) {
            String name = String.valueOf(e.getKey());
            IslamicContract c = IslamicContract.literal(name);
            String at = "islamic.methods." + name;
            if (c == null || !c.name().equals(name)) {
                out.add(at + " is not an Islamic contract (MURABAHA, IJARA, MUSHARAKA)");
                continue;
            }
            if (!(e.getValue() instanceof Map<?, ?> m)) {
                out.add(at + " must be an object naming its method");
                continue;
            }
            for (Object k : m.keySet()) {
                if (!FIELDS.get(c).contains(String.valueOf(k))) {
                    out.add(at + "." + k + " is not a field of " + METHOD_OF.get(c) + " (" + String.join(", ",
                            FIELDS.get(c).stream().sorted().toList()) + ")");
                }
            }
            if (!METHOD_OF.get(c).equals(m.get("method"))) {
                out.add(at + ".method must be " + METHOD_OF.get(c) + " (was " + m.get("method") + ")");
            }
            switch (c) {
                case MURABAHA -> frequency(m.get("paymentFrequencyMonths"), at + ".paymentFrequencyMonths", out);
                case IJARA -> {
                    frequency(m.get("rentalFrequencyMonths"), at + ".rentalFrequencyMonths", out);
                    Object rv = m.get("residualValueShare");
                    if (!(rv instanceof Number n) || n.doubleValue() < 0 || n.doubleValue() >= 1
                            || Double.isNaN(n.doubleValue())) {
                        out.add(at + ".residualValueShare is required, a share of the cost in [0, 1)");
                    }
                }
                case MUSHARAKA -> { }
            }
        }
        return out;
    }

    private static void frequency(Object v, String at, List<String> out) {
        if (!(v instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())
                || n.intValue() < 1 || n.intValue() > 12 || 12 % n.intValue() != 0) {
            out.add(at + " is required, a whole number of months that divides a year (1, 2, 3, 4, 6 or 12)");
        }
    }

    /** The block's method entry for a contract, or null when the pack declares none (the engine refuses then). */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> methodFor(Map<String, Object> pricingPayload, IslamicContract c) {
        if (!declares(pricingPayload) || !(pricingPayload.get(KEY) instanceof Map<?, ?> block)) return null;
        if (!(block.get("methods") instanceof Map<?, ?> methods)) return null;
        Object m = methods.get(c.name());
        return m instanceof Map<?, ?> mm ? (Map<String, Object>) mm : null;
    }

    public static String upper(Object v) {
        return v == null ? null : String.valueOf(v).trim().toUpperCase(Locale.ROOT);
    }
}
