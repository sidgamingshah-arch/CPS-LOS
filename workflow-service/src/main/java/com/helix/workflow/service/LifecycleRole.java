package com.helix.workflow.service;

import java.util.Locale;

/**
 * The closed vocabulary of lifecycle ROLES a workflow stage can play (docs/LIFECYCLE-PLAN.md §5.1). A stage's
 * role decides which domain act's evidence may close it; a stage with no role is not evidence-driven and is
 * human-advanced exactly as before.
 *
 * <p>How a stage gets its role, at {@code materialise}: the pack stage's declared {@code lifecycleRole} when
 * it is in this vocabulary, else the stage key when that is, else none. The built-in fallback lifecycle
 * declares {@code CAD -> DOCUMENTATION} and {@code BOOKING -> LIMIT_SETUP_BOOKING}; existing rows are
 * backfilled the same way by V1.20.</p>
 *
 * <p>{@link #MONITORING}, {@link #ECL_PROVISIONING} and {@link #RAROC_TRACKING} are ongoing stages and are
 * NEVER evidence-closed.</p>
 */
public enum LifecycleRole {
    INTAKE, KYC_CDD, SPREADING, SPREAD_CONFIRM, RATING, CAPITAL_PROJECTION, PRICING, CREDIT_PROPOSAL,
    APPROVAL, DOCUMENTATION, LIMIT_SETUP_BOOKING, MONITORING, ECL_PROVISIONING, RAROC_TRACKING;

    /** Whether an evidence closure may ever close a stage of this role. */
    public boolean evidenceClosable() {
        return this != MONITORING && this != ECL_PROVISIONING && this != RAROC_TRACKING;
    }

    /** The role named by {@code raw}, or null when it is not in the vocabulary. */
    public static LifecycleRole parse(Object raw) {
        if (raw == null) return null;
        String s = String.valueOf(raw).trim().toUpperCase(Locale.ROOT);
        if (s.isEmpty()) return null;
        try {
            return LifecycleRole.valueOf(s);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    /** The materialise rule: the declared role if in the vocabulary, else the stage key if it is, else null. */
    public static LifecycleRole resolve(Object declared, String stageKey) {
        LifecycleRole r = parse(declared);
        return r != null ? r : parse(stageKey);
    }
}
