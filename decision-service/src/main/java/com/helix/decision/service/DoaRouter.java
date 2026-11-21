package com.helix.decision.service;

import com.helix.decision.client.UpstreamClient.RulePackDto;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * Resolves the required approval authority from the delegated-authority matrix
 * (PRD §8, US-8.1). Routing is amount × rating × deviations, driven entirely by
 * the config rule pack — no hard-coded thresholds.
 */
@Component
public class DoaRouter {

    /**
     * The resolved routing. {@code committeeLabel} + {@code composition} are the NAMED committee tier
     * (Stage-4 ladder) surfaced on the decision + sanction letter — additive, they never change which
     * authority/quorum is required.
     */
    public record Routing(String requiredAuthority, String ruleApplied, boolean committee, int quorum,
                          String committeeLabel, String composition) {
    }

    @SuppressWarnings("unchecked")
    public Routing route(double amount, String finalGrade, boolean hasDeviation, RulePackDto doaPack) {
        Map<String, Object> payload = doaPack.payload();
        List<Map<String, Object>> levels = (List<Map<String, Object>>) payload.getOrDefault("levels", List.of());

        String base = "BOARD_COMMITTEE";
        String matchedRule = "amount/grade exceeded all delegated tiers";
        Map<String, Object> matchedLevel = null;
        for (Map<String, Object> level : levels) {
            double maxAmount = ((Number) level.get("max_amount")).doubleValue();
            String minGrade = (String) level.get("min_grade");
            String authority = (String) level.get("authority");
            boolean amountOk = amount <= maxAmount;
            boolean gradeOk = Authorities.gradeIndex(finalGrade) <= Authorities.gradeIndex(minGrade);
            if (amountOk && gradeOk) {
                base = authority;
                matchedLevel = level;
                matchedRule = "%s and grade >= %s -> %s".formatted(amountClause(maxAmount), minGrade, authority);
                break;
            }
        }

        String finalAuthority = base;
        String rule = matchedRule;
        boolean escalates = Boolean.TRUE.equals(payload.get("deviation_escalates_one_level"));
        if (hasDeviation && escalates) {
            finalAuthority = Authorities.escalateOneLevel(base);
            rule = matchedRule + "; deviation present -> escalated to " + finalAuthority;
        }

        // Committee / quorum + the NAMED committee tier are properties of the resolved (post-escalation)
        // tier's level. Absent keys -> single-approver (current behaviour), null label.
        boolean committee = false;
        int quorum = 1;
        int defaultQuorum = intVal(payload.get("committee_default_quorum"), 2);
        Map<String, Object> resolved = matchedLevel;
        for (Map<String, Object> level : levels) {
            if (finalAuthority.equalsIgnoreCase(String.valueOf(level.get("authority")))) {
                committee = boolVal(level.get("committee"));
                quorum = committee ? Math.max(1, intVal(level.get("quorum"), defaultQuorum)) : 1;
                resolved = level;   // the escalated tier's level, when escalation changed the authority
                break;
            }
        }
        String committeeLabel = resolved == null ? null : str(resolved.get("committee_label"));
        String composition = resolved == null ? null : str(resolved.get("composition"));
        return new Routing(finalAuthority, rule, committee, quorum, committeeLabel, composition);
    }

    /**
     * The amount half of a tier's rule text. A bounded tier keeps the {@code amount <= N} form every
     * reader already parses. The open-ended top tier is seeded as {@code Double.MAX_VALUE}; formatting
     * that with {@code %.0f} printed a 309-digit number into the decision, the audit trail and the
     * sanction record, so an unbounded tier now says so in words. The routing comparison itself is
     * untouched — this changes the TEXT only, and it does so for every caller of {@link #route}
     * (credit decisions, ICR country review, notings, collections write-offs, facility amendments)
     * whenever the unbounded tier is the one that matched.
     */
    static String amountClause(double maxAmount) {
        if (Double.isInfinite(maxAmount) || Double.isNaN(maxAmount) || maxAmount >= UNBOUNDED_TIER_FLOOR) {
            return "amount with no upper limit";
        }
        return "amount <= %.0f".formatted(maxAmount);
    }

    /** At or above this a tier's {@code max_amount} is a sentinel for "no ceiling", not a delegated limit. */
    static final double UNBOUNDED_TIER_FLOOR = 1e300;

    /** A committee is at least two distinct members: one member's approval is a single signature. */
    public static final int MIN_COMMITTEE_QUORUM = 2;

    /**
     * THE COMMITTEE-CLASS INVARIANT (P0-3a). {@link #route} takes committee mode and quorum only from
     * a level's {@code committee} key, and no seeded DOA_MATRIX level declares one — so the BOARD_COMMITTEE
     * tier, the fall-through and the outage pack all routed a committee authority to ONE signatory.
     * This lifts every committee-class authority ({@link Authorities#COMMITTEE_CLASS}) to committee mode
     * with {@code quorum = max(2, the resolved level's declared quorum, committee_default_quorum)}.
     *
     * <p>Applied by credit-decision routing only ({@code DecisionService.initiate}), which convenes the
     * engine's multi-actor gate for it. The authority, committee flag and quorum {@link #route} resolves
     * are unchanged for its other callers (ICR country review, notings, collections write-offs, facility
     * amendments): those flows have no committee gate yet, and moving them onto one is its own deferred
     * item (P0-3b). The one change every caller does see is the rule TEXT of the open-ended top tier
     * ({@link #amountClause}). Individual tiers
     * ({@code RM_HEAD}, {@code CREDIT_OFFICER}) are returned untouched, and so are the named-tier label and
     * composition — the invariant relabels nothing in the pack.</p>
     */
    @SuppressWarnings("unchecked")
    public Routing enforceCommitteeClass(Routing routing, Map<String, Object> payload) {
        if (routing == null || !Authorities.isCommitteeClass(routing.requiredAuthority())) {
            return routing;
        }
        Map<String, Object> p = payload == null ? Map.of() : payload;
        Object rawLevels = p.get("levels");
        List<Map<String, Object>> levels = rawLevels instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
        int declared = 0;
        for (Map<String, Object> level : levels) {
            if (level != null && routing.requiredAuthority().equalsIgnoreCase(String.valueOf(level.get("authority")))) {
                declared = intVal(level.get("quorum"), 0);
                break;
            }
        }
        int packDefault = intVal(p.get("committee_default_quorum"), MIN_COMMITTEE_QUORUM);
        int quorum = Math.max(MIN_COMMITTEE_QUORUM, Math.max(declared, packDefault));
        if (routing.committee() && routing.quorum() == quorum) {
            return routing;   // the pack already declared it exactly this strongly
        }
        return new Routing(routing.requiredAuthority(), routing.ruleApplied(), true, quorum,
                routing.committeeLabel(), routing.composition());
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    private static boolean boolVal(Object o) {
        return Boolean.TRUE.equals(o) || "true".equalsIgnoreCase(String.valueOf(o));
    }

    private static int intVal(Object o, int dflt) {
        if (o instanceof Number n) return n.intValue();
        try {
            return o == null ? dflt : Integer.parseInt(String.valueOf(o).trim());
        } catch (NumberFormatException e) {
            return dflt;
        }
    }
}
