package com.helix.decision.service;

import java.util.List;
import java.util.Map;
import java.util.Set;

/** Grade ordering and delegated-authority hierarchy used by routing (PRD §8). */
public final class Authorities {

    private Authorities() {
    }

    public static final List<String> GRADES =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    /** Authority rank — higher number = greater authority. */
    private static final Map<String, Integer> RANK = Map.of(
            "ANALYST", 0,
            "RM", 0,
            "RM_HEAD", 1,
            "CREDIT_OFFICER", 2,
            "CREDIT_COMMITTEE", 3,
            "CRO", 3,
            "BOARD_COMMITTEE", 4);

    public static final List<String> LADDER =
            List.of("RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE");

    /**
     * The COMMITTEE-CLASS authorities (P0-3a): a credit decision routed to one of these is a committee
     * act by definition, whatever the DOA_MATRIX pack's level flags say, so it is decided by a quorum of
     * at least two distinct members with the router excluded (see {@link DoaRouter#enforceCommitteeClass}).
     *
     * <p>An explicit set, NOT {@code rank >= rank(CREDIT_COMMITTEE)}: {@code CRO} shares that rank but is
     * an individual officer, and a pack that ever names CRO as an authority must not be silently turned
     * into a quorum of two. The individual tiers ({@code RM_HEAD}, {@code CREDIT_OFFICER}) are outside it
     * whatever committee-like label a pack gives them — whether those tiers are committees is an open owner
     * decision, not something this set decides.</p>
     */
    public static final Set<String> COMMITTEE_CLASS = Set.of("CREDIT_COMMITTEE", "BOARD_COMMITTEE");

    public static boolean isCommitteeClass(String authority) {
        return authority != null && COMMITTEE_CLASS.contains(authority.toUpperCase());
    }

    public static int gradeIndex(String grade) {
        int i = GRADES.indexOf(grade == null ? "" : grade.toUpperCase());
        return i < 0 ? GRADES.size() - 1 : i;   // unknown grade treated as worst
    }

    public static int rank(String authority) {
        return RANK.getOrDefault(authority == null ? "" : authority.toUpperCase(), -1);
    }

    /**
     * True only for an authority of the rank table. {@link #rank} reads anything else as {@code -1}, which every
     * {@code rank(role) >= rank(required)} check then lets ANY role satisfy — so a REQUIRED authority must be
     * known before it is ranked against (see {@code DoaRouter.refuseUnknownAuthority}).
     */
    public static boolean isKnown(String authority) {
        return rank(authority) >= 0;
    }

    /**
     * Decide's own rank rule as one predicate: {@code role} ranks at least {@code requiredAuthority}, and the required
     * authority is on the ladder. An unknown required authority answers false for every role (never "anyone"), which is
     * what {@code DecisionService.requireAuthorityRank} refuses with UNKNOWN_AUTHORITY before it ranks. The committee
     * meeting's eligible-member count (week U2, lane f) reads this, so the count and the vote door cannot disagree.
     */
    public static boolean ranksAtLeast(String role, String requiredAuthority) {
        return isKnown(requiredAuthority) && rank(role) >= rank(requiredAuthority);
    }

    /** The authorities of the rank table (for naming them in a refusal). */
    public static Set<String> known() {
        return RANK.keySet();
    }

    /** Escalate an authority one rung up the ladder (capped at the top). */
    public static String escalateOneLevel(String authority) {
        int i = LADDER.indexOf(authority);
        if (i < 0) {
            return authority;
        }
        return LADDER.get(Math.min(i + 1, LADDER.size() - 1));
    }
}
