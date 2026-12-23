package com.helix.common.facility;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme T5: the ONE schema of a {@code CAPITAL_SA} pack's optional {@code islamic} block — run by config-service at
 * draft (400) and sign-off (409), and again by risk-service's capital engine before it reads the block. A pack
 * without the block is untouched by every path.
 *
 * <pre>
 * "islamic": {
 *   "MURABAHA":  {"treatment": "COUNTERPARTY"},
 *   "IJARA":     {"treatment": "COUNTERPARTY_WITH_RESIDUAL", "residualValueShare": 0.10, "residualValueRiskWeight": 1.0},
 *   "MUSHARAKA": {"treatment": "EQUITY", "riskWeight": 4.0},
 *   "illustrative": true, "basis": "..."
 * }
 * </pre>
 *
 * The treatments are closed:
 * <ul>
 *   <li>{@code COUNTERPARTY} (any contract): the engine's own figure, unchanged;</li>
 *   <li>{@code COUNTERPARTY_WITH_RESIDUAL} (IJARA only): the residual value share of the exposure, in [0, 1), carries
 *       {@code residualValueRiskWeight} in (0, 12.5] with no collateral recognised on it; the rest is the
 *       counterparty figure;</li>
 *   <li>{@code EQUITY} (MUSHARAKA only): the exposure × {@code riskWeight} in (0, 12.5], with no collateral
 *       mitigation.</li>
 * </ul>
 */
public final class IslamicCapitalSchema {

    public static final String KEY = "islamic";

    public static final String COUNTERPARTY = "COUNTERPARTY";
    public static final String COUNTERPARTY_WITH_RESIDUAL = "COUNTERPARTY_WITH_RESIDUAL";
    public static final String EQUITY = "EQUITY";

    /** The highest risk weight a treatment may state (1250%). */
    public static final double MAX_RISK_WEIGHT = 12.5;

    private static final Set<String> TOP_EXTRA = Set.of("illustrative", "basis");

    private static final Map<String, Set<String>> FIELDS = Map.of(
            COUNTERPARTY, Set.of("treatment"),
            COUNTERPARTY_WITH_RESIDUAL, Set.of("treatment", "residualValueShare", "residualValueRiskWeight"),
            EQUITY, Set.of("treatment", "riskWeight"));

    private IslamicCapitalSchema() {
    }

    /** True when the CAPITAL_SA payload carries the block (absent = no Islamic treatment, every path unchanged). */
    public static boolean declares(Map<String, Object> capitalPayload) {
        return capitalPayload != null && capitalPayload.containsKey(KEY);
    }

    /** Every problem with the payload's {@code islamic} block, in plain words; empty when absent or usable. */
    public static List<String> problems(Map<String, Object> capitalPayload) {
        List<String> out = new ArrayList<>();
        if (!declares(capitalPayload)) return out;
        if (!(capitalPayload.get(KEY) instanceof Map<?, ?> block)) {
            out.add("islamic must be an object naming a treatment per contract (MURABAHA, IJARA, MUSHARAKA)");
            return out;
        }
        int contracts = 0;
        for (Map.Entry<?, ?> e : block.entrySet()) {
            String name = String.valueOf(e.getKey());
            if (TOP_EXTRA.contains(name)) continue;
            IslamicContract c = IslamicContract.literal(name);
            String at = "islamic." + name;
            if (c == null || !c.name().equals(name)) {
                out.add(at + " is not a field (MURABAHA, IJARA, MUSHARAKA, illustrative, basis)");
                continue;
            }
            contracts++;
            if (!(e.getValue() instanceof Map<?, ?> m)) {
                out.add(at + " must be an object naming its treatment");
                continue;
            }
            Object tr = m.get("treatment");
            String treatment = tr == null ? null : String.valueOf(tr);
            if (treatment == null || !FIELDS.containsKey(treatment)) {
                out.add(at + ".treatment must be COUNTERPARTY, COUNTERPARTY_WITH_RESIDUAL or EQUITY (was " + tr + ")");
                continue;
            }
            if (COUNTERPARTY_WITH_RESIDUAL.equals(treatment) && c != IslamicContract.IJARA) {
                out.add(at + ".treatment COUNTERPARTY_WITH_RESIDUAL applies to IJARA only (a lease keeps a residual "
                        + "value; a " + c.nature().toLowerCase(java.util.Locale.ROOT) + " does not)");
                continue;
            }
            if (EQUITY.equals(treatment) && c != IslamicContract.MUSHARAKA) {
                out.add(at + ".treatment EQUITY applies to MUSHARAKA only (a partnership share; a "
                        + c.nature().toLowerCase(java.util.Locale.ROOT) + " is not equity)");
                continue;
            }
            for (Object k : m.keySet()) {
                if (!FIELDS.get(treatment).contains(String.valueOf(k))) {
                    out.add(at + "." + k + " is not a field of " + treatment + " ("
                            + String.join(", ", FIELDS.get(treatment).stream().sorted().toList()) + ")");
                }
            }
            switch (treatment) {
                case COUNTERPARTY_WITH_RESIDUAL -> {
                    Object rv = m.get("residualValueShare");
                    if (!(rv instanceof Number n) || Double.isNaN(n.doubleValue()) || n.doubleValue() < 0
                            || n.doubleValue() >= 1) {
                        out.add(at + ".residualValueShare is required, a share of the exposure in [0, 1)");
                    }
                    weight(m.get("residualValueRiskWeight"), at + ".residualValueRiskWeight", out);
                }
                case EQUITY -> weight(m.get("riskWeight"), at + ".riskWeight", out);
                default -> { }
            }
        }
        if (contracts == 0) out.add("islamic must name at least one contract (MURABAHA, IJARA, MUSHARAKA)");
        if (block.get("illustrative") != null && !(block.get("illustrative") instanceof Boolean)) {
            out.add("islamic.illustrative must be true or false");
        }
        if (block.get("basis") != null && !(block.get("basis") instanceof String)) {
            out.add("islamic.basis must be text");
        }
        return out;
    }

    private static void weight(Object v, String at, List<String> out) {
        if (!(v instanceof Number n) || Double.isNaN(n.doubleValue()) || n.doubleValue() <= 0
                || n.doubleValue() > MAX_RISK_WEIGHT) {
            out.add(at + " is required, a risk weight in (0, 12.5]");
        }
    }

    /** The block's treatment entry for a contract, or null when the pack declares none (the engine refuses then). */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> treatmentFor(Map<String, Object> capitalPayload, IslamicContract c) {
        if (!declares(capitalPayload) || !(capitalPayload.get(KEY) instanceof Map<?, ?> block)) return null;
        Object m = block.get(c.name());
        return m instanceof Map<?, ?> mm ? (Map<String, Object>) mm : null;
    }
}
