package com.helix.common.deployment;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Whether the capital engine's due-diligence uplift rule applies to a jurisdiction (U2 lane b, round 2, owner
 * decision b-gov-1): the regime decides it, the deployment list is only the shipped fallback.
 *
 * <ul>
 *   <li>A {@code CAPITAL_SA} pack may state the OPTIONAL boolean {@value #KEY}. config-service runs {@link #problems} at
 *       draft (400) and at sign-off (409), so a dual-signed pack in force states {@code true} or {@code false}, or
 *       nothing.</li>
 *   <li>When the pack in force states it, risk-service reads that value ({@link Source#PACK}).</li>
 *   <li>When it does not, the rule is {@code helix.deployment.capital-due-diligence-jurisdictions} exactly as before
 *       ({@link Source#DEPLOYMENT_DEFAULT}; shipped {@code IN-RBI}), so a shipped pack on an unset deployment decides
 *       every figure byte for byte as before.</li>
 * </ul>
 *
 * <p>The capital trace (and so a RAROC case's {@code capitalTrace}) states the outcome with two ADDED keys,
 * {@code dueDiligenceRuleSource} and {@code dueDiligenceRuleValue} (the source's own value: the pack's boolean, or the
 * deployment's jurisdiction list); {@code dueDiligenceRequired} keeps stating the effective rule for the deal. The
 * uplift AMOUNT stays the pack's {@code due_diligence_uplift}.</p>
 */
public final class CapitalDueDiligenceRule {

    /** The optional CAPITAL_SA payload key. */
    public static final String KEY = "due_diligence_required";

    /** The trace keys this rule adds (never replacing an existing one). */
    public static final String TRACE_SOURCE = "dueDiligenceRuleSource";
    public static final String TRACE_VALUE = "dueDiligenceRuleValue";

    /** Where the effective rule came from. */
    public enum Source { PACK, DEPLOYMENT_DEFAULT }

    /**
     * The effective rule for one jurisdiction: {@code required}, its {@code source}, and the source's own value
     * ({@code Boolean} for a pack, the deployment list text such as {@code IN-RBI} or {@code NONE} otherwise).
     */
    public record Resolution(boolean required, Source source, Object value) {
    }

    /** A pack in force whose {@value #KEY} is not a boolean (one the draft and sign-off gates never let in). */
    public static final class Unreadable extends RuntimeException {
        public Unreadable(String message) {
            super(message);
        }
    }

    private CapitalDueDiligenceRule() {
    }

    /** True when the CAPITAL_SA payload states the key (absent = the deployment default decides). */
    public static boolean declares(Map<String, Object> capitalPayload) {
        return capitalPayload != null && capitalPayload.containsKey(KEY);
    }

    /** Every problem with the payload's {@value #KEY}, in plain words; empty when absent or a boolean. */
    public static List<String> problems(Map<String, Object> capitalPayload) {
        List<String> out = new ArrayList<>();
        if (!declares(capitalPayload)) return out;
        Object v = capitalPayload.get(KEY);
        if (!(v instanceof Boolean)) {
            out.add(KEY + " must be true or false, or left out for the deployment default (it was "
                    + (v == null ? "null" : v instanceof String s ? "'" + s + "'" : String.valueOf(v)) + ")");
        }
        return out;
    }

    /**
     * The effective rule for a deal in {@code jurisdiction} under the CAPITAL_SA payload in force. Throws
     * {@link Unreadable} when the payload states the key with a value that is not a boolean: the rule is never guessed.
     */
    public static Resolution resolve(Map<String, Object> capitalPayload, String jurisdiction) {
        if (declares(capitalPayload)) {
            Object v = capitalPayload.get(KEY);
            if (v instanceof Boolean b) return new Resolution(b, Source.PACK, b);
            throw new Unreadable(String.join("; ", problems(capitalPayload)));
        }
        return new Resolution(DeploymentDefaults.capitalDueDiligenceRequired(jurisdiction), Source.DEPLOYMENT_DEFAULT,
                DeploymentDefaults.capitalDueDiligenceJurisdictionsText());
    }
}
