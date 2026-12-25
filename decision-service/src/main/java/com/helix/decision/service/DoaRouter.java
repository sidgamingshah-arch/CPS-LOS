package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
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
        return route(amount, finalGrade, hasDeviation, doaPack, null);
    }

    /**
     * {@link #route} with the deal's configuration dimensions (Theme K). A level may carry optional
     * {@link com.helix.common.policy.DealSelector} keys ({@code segments}, {@code facility_types}, {@code schemes},
     * {@code sectors}, {@code min_amount_band} / {@code max_amount_band}): such a SCOPED level is considered only when
     * the deal's facts match it, and is skipped otherwise — the levels are still read in order, first match wins. With
     * {@code facts == null} (every caller but credit-decision routing) a scoped level never matches, so those callers
     * route on the unscoped ladder exactly as before; a pack with no scoped level routes byte-identically.
     *
     * <p>A scoped level may only RAISE the authority ({@link #resolve}): when one matches, the required authority is
     * the higher of its own and the unscoped ladder's for the same amount and grade.</p>
     */
    public Routing route(double amount, String finalGrade, boolean hasDeviation, RulePackDto doaPack,
                         com.helix.common.policy.DealSelector.Facts facts) {
        return resolve(amount, finalGrade, hasDeviation, doaPack, facts).routing();
    }

    /**
     * A resolved routing and, ONLY when a scoped level matched, what that level was checked against
     * ({@code scopedLevel}, recorded as {@code routingBasis.scopedDoaLevel}); {@code null} when the deal routed on the
     * unscoped ladder, so such a route's basis is byte-identical to before.
     */
    public record Resolution(Routing routing, Map<String, Object> scopedLevel) {
    }

    /** The rule a scoped level is held to, stated on the basis it is recorded in. */
    static final String SCOPED_LEVEL_RULE = "a scoped DOA level may only raise the authority: the required authority"
            + " is the higher of the scoped level's and the unscoped ladder's for the same amount, grade and deviations"
            + " (at the same rank, a committee outranks an individual officer)";

    /**
     * {@link #route}, with the scoped-level evidence. A deal's scheme is a tag the RM types at origination (only its
     * pattern is checked), so a scheme-scoped level whose authority sat BELOW the unscoped ladder's would let the
     * creator of a deal choose a lower approver. When a scoped level matches, the unscoped ladder is resolved for the
     * same amount, grade and deviations ({@code facts == null}); if its authority outranks the scoped routing's
     * ({@link #outranks}), the routing is LIFTED to it through {@link #liftTo} — its committee flag, quorum, named
     * tier and composition are the ladder's level for that authority, and the committee-class invariant still applies
     * after, as for any credit-decision routing — and the rule text says so. A scoped level at or above the ladder is
     * used as it is (rule text unchanged). config's {@code DoaMatrixValidator} refuses such a level in a new draft; an
     * already-active pack is not re-judged there, so the router holds on its own.
     */
    public Resolution resolve(double amount, String finalGrade, boolean hasDeviation, RulePackDto doaPack,
                              com.helix.common.policy.DealSelector.Facts facts) {
        Tier tier = tier(amount, finalGrade, hasDeviation, doaPack, facts);
        if (tier.matchedLevel() == null || !com.helix.common.policy.DealSelector.declaresAny(tier.matchedLevel())) {
            return new Resolution(tier.routing(), null);
        }
        Routing scoped = tier.routing();
        Routing ladder = tier(amount, finalGrade, hasDeviation, doaPack, null).routing();
        boolean lifted = outranks(ladder.requiredAuthority(), scoped.requiredAuthority());
        Routing out = scoped;
        if (lifted) {
            String note = "; the scoped level resolves to " + scoped.requiredAuthority() + ", below the unscoped"
                    + " ladder's " + ladder.requiredAuthority() + " for this amount and grade (" + ladder.ruleApplied()
                    + ") -> lifted to " + ladder.requiredAuthority() + " (a scoped level may only raise the authority)";
            out = liftTo(scoped, ladder.requiredAuthority(), note, doaPack, null);
        }
        // U2a (a-routing-4): at the SAME committee-class authority, a scoped committee may not be smaller than the
        // ladder's: the quorum is raised to the ladder level's (config refuses such a draft; this holds for a pack
        // activated before that check). Recorded only when it raises, so every other scoped basis is unchanged.
        Integer quorumRaisedFrom = null;
        if (!lifted && Authorities.isCommitteeClass(scoped.requiredAuthority())
                && scoped.requiredAuthority().equalsIgnoreCase(ladder.requiredAuthority())) {
            int ladderQuorum = ladder.committee() ? ladder.quorum() : 0;
            int scopedQuorum = scoped.committee() ? scoped.quorum() : 0;
            if (ladderQuorum > scopedQuorum) {
                quorumRaisedFrom = scopedQuorum;
                out = new Routing(scoped.requiredAuthority(), scoped.ruleApplied() + "; the scoped committee's quorum "
                        + scopedQuorum + " is below the unscoped ladder's " + ladderQuorum + " for the same authority"
                        + " -> raised to " + ladderQuorum + " (a scoped level may only raise)", true, ladderQuorum,
                        scoped.committeeLabel(), scoped.composition());
            }
        }
        Map<String, Object> basis = new java.util.LinkedHashMap<>();
        basis.put("scope", scopeOf(tier.matchedLevel()));
        basis.put("scopedAuthority", scoped.requiredAuthority());
        basis.put("scopedRule", scoped.ruleApplied());
        basis.put("ladderAuthority", ladder.requiredAuthority());
        basis.put("ladderRule", ladder.ruleApplied());
        basis.put("lifted", lifted);
        if (quorumRaisedFrom != null) {
            basis.put("quorumRaisedFrom", quorumRaisedFrom);
            basis.put("quorumRaisedTo", out.quorum());
        }
        basis.put("requiredAuthority", out.requiredAuthority());
        basis.put("rule", SCOPED_LEVEL_RULE);
        return new Resolution(out, basis);
    }

    /**
     * Whether {@code a} is a stronger approving authority than {@code b}: a higher rank, or the same rank where
     * {@code a} is committee-class and {@code b} is not (CRO and CREDIT_COMMITTEE share a rank; a scoped level naming
     * the officer must not turn the ladder's committee into one signature).
     */
    static boolean outranks(String a, String b) {
        int ra = Authorities.rank(a);
        int rb = Authorities.rank(b);
        return ra > rb || (ra == rb && Authorities.isCommitteeClass(a) && !Authorities.isCommitteeClass(b));
    }

    /** The selector keys a scoped level declares, as declared. */
    private static Map<String, Object> scopeOf(Map<String, Object> level) {
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        for (String k : com.helix.common.policy.DealSelector.keys()) {
            if (level.containsKey(k)) out.put(k, level.get(k));
        }
        for (String k : com.helix.common.policy.DealSelector.orgKeys()) {   // U2a: after the existing keys
            if (level.containsKey(k)) out.put(k, level.get(k));
        }
        return out;
    }

    /** One pass of the matrix: the routing and the level whose band matched (null on the fall-through). */
    private record Tier(Routing routing, Map<String, Object> matchedLevel) {
    }

    @SuppressWarnings("unchecked")
    private Tier tier(double amount, String finalGrade, boolean hasDeviation, RulePackDto doaPack,
                      com.helix.common.policy.DealSelector.Facts facts) {
        Map<String, Object> payload = doaPack.payload();
        List<Map<String, Object>> levels = (List<Map<String, Object>>) payload.getOrDefault("levels", List.of());

        String base = "BOARD_COMMITTEE";
        String matchedRule = "amount/grade exceeded all delegated tiers";
        Map<String, Object> matchedLevel = null;
        for (Map<String, Object> level : levels) {
            if (!applies(level, facts)) continue;
            double maxAmount = ((Number) level.get("max_amount")).doubleValue();
            String minGrade = (String) level.get("min_grade");
            String authority = (String) level.get("authority");
            boolean amountOk = amount <= maxAmount;
            boolean gradeOk = Authorities.gradeIndex(finalGrade) <= Authorities.gradeIndex(minGrade);
            if (amountOk && gradeOk) {
                base = authority;
                matchedLevel = level;
                matchedRule = "%s and grade >= %s -> %s".formatted(amountClause(maxAmount), minGrade, authority)
                        + scopeClause(level);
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
        refuseUnknownAuthority(finalAuthority, doaPack);

        // Committee / quorum + the NAMED committee tier are properties of the resolved (post-escalation)
        // tier's level. Absent keys -> single-approver (current behaviour), null label.
        //
        // A DECLARED COMMITTEE IS A COMMITTEE (refute minor 2). The quorum of a level declaring
        // committee: true used to be max(1, its quorum or the pack default), so an individual tier a pack
        // declared a committee at quorum 1 (or 0) routed a "committee" one signature closed. Every declared
        // committee now takes the floor the committee-class invariant applies ({@link #committeeQuorum}:
        // max(2, declared, committee_default_quorum)), for every caller of route(). A level declaring no
        // committee is untouched: single approver, quorum 1.
        //
        // U2a (a-routing-2): the terms come from a level that APPLIES to this deal. When the deal stays at the matched
        // level's authority and that level is scoped, they are that level's own. Otherwise they are the first level
        // naming the authority that is unscoped, or scoped and both in scope and in band for this amount and grade
        // ({@link #termsLevel}); for a pack with no scoped level that is the first level naming it, as before.
        boolean committee = false;
        int quorum = 1;
        Map<String, Object> resolved = matchedLevel;
        Map<String, Object> terms = matchedLevel != null && finalAuthority.equals(base)
                && com.helix.common.policy.DealSelector.declaresAny(matchedLevel)
                ? matchedLevel : termsLevel(levels, finalAuthority, facts, amount, finalGrade);
        if (terms != null) {
            committee = boolVal(terms.get("committee"));
            quorum = committee ? committeeQuorum(terms, payload) : 1;
            resolved = terms;   // the escalated tier's level, when escalation changed the authority
        }
        String committeeLabel = resolved == null ? null : str(resolved.get("committee_label"));
        String composition = resolved == null ? null : str(resolved.get("composition"));
        return new Tier(new Routing(finalAuthority, rule, committee, quorum, committeeLabel, composition), matchedLevel);
    }

    /**
     * LIFTS a resolved routing to a HIGHER authority (B4 exposure-norm escalation): the authority becomes
     * {@code authority} and its committee flag, quorum, named tier and composition are those of the pack's level for
     * that authority — derived exactly as {@link #route} derives them for a tier it resolves to (absent level → single
     * approver, null label; a declared committee takes {@link #committeeQuorum}). {@code reason} is appended to the
     * rule text. The caller checks the authority is known and outranks the base; {@link #enforceCommitteeClass} is
     * applied after, as for any credit-decision routing.
     */
    @SuppressWarnings("unchecked")
    public Routing liftTo(Routing base, String authority, String reason, RulePackDto doaPack) {
        return liftTo(base, authority, reason, doaPack, null);
    }

    /**
     * {@link #liftTo} considering only the levels that APPLY to the deal ({@link #applies}): a scoped level for the
     * lifted authority is used only when the deal is in its scope; with {@code facts} null only unscoped levels are
     * considered, exactly as before scoped levels existed.
     */
    public Routing liftTo(Routing base, String authority, String reason, RulePackDto doaPack,
                          com.helix.common.policy.DealSelector.Facts facts) {
        return liftTo(base, authority, reason, doaPack, facts, facts == null ? null : facts.amount(), null);
    }

    /**
     * U2a (a-routing-2): {@link #liftTo} where a scoped level for the lifted authority supplies the terms only when the
     * deal is in its scope AND in its band ({@code max_amount} admits {@code amount}, {@code min_grade} admits
     * {@code grade}); otherwise the first unscoped level naming the authority does ({@link #termsLevel}). A null
     * amount or grade admits no scoped level. For a pack with no scoped level this is {@link #liftTo} as before.
     */
    @SuppressWarnings("unchecked")
    public Routing liftTo(Routing base, String authority, String reason, RulePackDto doaPack,
                          com.helix.common.policy.DealSelector.Facts facts, Double amount, String grade) {
        Map<String, Object> payload = doaPack == null || doaPack.payload() == null ? Map.of() : doaPack.payload();
        Object rawLevels = payload.get("levels");
        List<Map<String, Object>> levels = rawLevels instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
        boolean committee = false;
        int quorum = 1;
        Map<String, Object> resolved = termsLevel(levels, authority, facts, amount, grade);
        if (resolved != null) {
            committee = boolVal(resolved.get("committee"));
            quorum = committee ? committeeQuorum(resolved, payload) : 1;
        }
        return new Routing(authority, base.ruleApplied() + reason, committee, quorum,
                resolved == null ? null : str(resolved.get("committee_label")),
                resolved == null ? null : str(resolved.get("composition")));
    }

    /**
     * U2a: the level whose committee terms (flag, quorum, label, composition) an authority takes for this deal: the
     * first level, in pack order, naming {@code authority} that is either unscoped, or scoped, in scope
     * ({@link #applies}) and in band ({@link #inBand}). A scoped level the deal is outside of, by scope or by band,
     * never supplies the terms of a route it did not decide. With no scoped level this is the first level naming the
     * authority, exactly as before.
     */
    static Map<String, Object> termsLevel(List<Map<String, Object>> levels, String authority,
                                          com.helix.common.policy.DealSelector.Facts facts, Double amount,
                                          String grade) {
        for (Map<String, Object> level : levels) {
            if (level == null || !authority.equalsIgnoreCase(String.valueOf(level.get("authority")))) continue;
            if (!com.helix.common.policy.DealSelector.declaresAny(level)) return level;
            if (applies(level, facts) && inBand(level, amount, grade)) return level;
        }
        return null;
    }

    /** Whether a level's {@code max_amount} admits the amount and its {@code min_grade} the grade (null: no). */
    static boolean inBand(Map<String, Object> level, Double amount, String grade) {
        if (amount == null || grade == null || !(level.get("max_amount") instanceof Number max)) return false;
        Object minGrade = level.get("min_grade");
        return amount <= max.doubleValue() && minGrade != null
                && Authorities.gradeIndex(grade) <= Authorities.gradeIndex(String.valueOf(minGrade));
    }

    /** Whether the pack declares any scoped level (a caller reads the deal's facts only then). */
    @SuppressWarnings("unchecked")
    public static boolean hasScopedLevels(RulePackDto doaPack) {
        Object raw = doaPack == null || doaPack.payload() == null ? null : doaPack.payload().get("levels");
        if (!(raw instanceof List<?> l)) return false;
        for (Object o : l) {
            if (o instanceof Map<?, ?> m && com.helix.common.policy.DealSelector.declaresAny((Map<String, Object>) m)) return true;
        }
        return false;
    }

    /**
     * U2a: whether the pack declares a level scoped by org unit ({@code orgUnits} / {@code orgLevels}); a caller reads
     * the deal's placement only then, so a pack with none makes no org read and meets no org outage.
     */
    @SuppressWarnings("unchecked")
    public static boolean hasOrgScopedLevels(RulePackDto doaPack) {
        Object raw = doaPack == null || doaPack.payload() == null ? null : doaPack.payload().get("levels");
        if (!(raw instanceof List<?> l)) return false;
        for (Object o : l) {
            if (o instanceof Map<?, ?> m && com.helix.common.policy.DealSelector.declaresOrg((Map<String, Object>) m)) return true;
        }
        return false;
    }

    /** Whether a level is considered for this deal: unscoped always; scoped only when its dimensions match. */
    static boolean applies(Map<String, Object> level, com.helix.common.policy.DealSelector.Facts facts) {
        if (!com.helix.common.policy.DealSelector.declaresAny(level)) return true;
        return facts != null && com.helix.common.policy.DealSelector.matches(level, facts);
    }

    /** The rule-text suffix of a scoped level (empty for an unscoped one, so legacy rule text is unchanged). */
    private static String scopeClause(Map<String, Object> level) {
        if (!com.helix.common.policy.DealSelector.declaresAny(level)) return "";
        StringBuilder b = new StringBuilder(" [scoped level");
        for (String k : com.helix.common.policy.DealSelector.keys()) {
            if (level.containsKey(k)) b.append("; ").append(k).append(" ").append(scopeValue(level.get(k)));
        }
        for (String k : com.helix.common.policy.DealSelector.orgKeys()) {   // U2a: after the existing keys
            if (level.containsKey(k)) b.append("; ").append(k).append(" ").append(scopeValue(level.get(k)));
        }
        return b.append("]").toString();
    }

    /** A selector value as people read it: a list joined, a number in plain digits (never {@code 5.0E7}). */
    private static String scopeValue(Object v) {
        if (v instanceof Number n && !(v instanceof Integer || v instanceof Long)) {
            return java.math.BigDecimal.valueOf(n.doubleValue()).stripTrailingZeros().toPlainString();
        }
        return HumanText.value(v);
    }

    /** The same routing with {@code note} appended to its rule text — nothing else changes. */
    public Routing annotate(Routing base, String note) {
        return new Routing(base.requiredAuthority(), base.ruleApplied() + note, base.committee(), base.quorum(),
                base.committeeLabel(), base.composition());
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
     * item (P0-3b). What every caller of {@link #route} does see: the rule TEXT of the open-ended top tier
     * ({@link #amountClause}), the refusal of an authority off the ladder ({@link #refuseUnknownAuthority}), and
     * the committee floor on a level that itself DECLARES {@code committee: true} ({@link #committeeQuorum}) —
     * a pack-declared committee, unlike a committee-class authority the pack left undeclared. Individual tiers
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
        // U2a (a-routing-1): a routing already in committee mode had its quorum derived from the level that decided
        // it ({@link #tier} / {@link #liftTo} / {@link #resolve}), already floored: it is kept, only floored again by
        // the pack default. Only a committee-class authority whose level declared no committee looks a level up, and
        // then only the first UNSCOPED level naming it, never a scoped level that may not apply to this deal. For a
        // pack with no scoped level both give exactly the quorum they gave before.
        int quorum;
        if (routing.committee()) {
            quorum = Math.max(routing.quorum(), committeeQuorum(null, p));
        } else {
            Map<String, Object> declaredLevel = null;
            for (Map<String, Object> level : levels) {
                if (level != null && !com.helix.common.policy.DealSelector.declaresAny(level)
                        && routing.requiredAuthority().equalsIgnoreCase(String.valueOf(level.get("authority")))) {
                    declaredLevel = level;
                    break;
                }
            }
            quorum = committeeQuorum(declaredLevel, p);
        }
        if (routing.committee() && routing.quorum() == quorum) {
            return routing;   // the pack already declared it exactly this strongly
        }
        return new Routing(routing.requiredAuthority(), routing.ruleApplied(), true, quorum,
                routing.committeeLabel(), routing.composition());
    }

    /**
     * THE QUORUM OF A COMMITTEE, wherever it comes from: {@code max(2, the level's declared quorum,
     * committee_default_quorum)}. The one formula a committee-class authority ({@link #enforceCommitteeClass})
     * and a level that DECLARES {@code committee: true} ({@link #route}) are both held to, so a committee is never
     * a quorum of one, whatever a legacy (pre-validator) active pack declares. An absent or non-numeric quorum
     * contributes nothing; the floor and the pack default still apply.
     */
    static int committeeQuorum(Map<String, Object> level, Map<String, Object> payload) {
        int declared = level == null ? 0 : intVal(level.get("quorum"), 0);
        int packDefault = intVal(payload == null ? null : payload.get("committee_default_quorum"),
                MIN_COMMITTEE_QUORUM);
        return Math.max(MIN_COMMITTEE_QUORUM, Math.max(declared, packDefault));
    }

    /**
     * FAIL CLOSED ON AN AUTHORITY OFF THE LADDER (refute minor 1). {@link Authorities#rank} reads an authority it
     * does not know as {@code -1}, and every rank check is {@code rank(role) >= rank(required)} — so a tier naming
     * an authority off the {@link Authorities} ladder (a typo, a renamed committee, another system's vocabulary)
     * was satisfiable by ANY role, the lowest included. config's {@code DoaMatrixValidator} refuses such a value in
     * a new DOA_MATRIX draft (400) and at sign-off (409), but an ALREADY-ACTIVE pack is not re-judged there, so the
     * router itself refuses to resolve to one: 409 naming the authority and the pack, and nothing is routed on it,
     * for every caller of {@link #route}.
     */
    static void refuseUnknownAuthority(String authority, RulePackDto doaPack) {
        if (Authorities.isKnown(authority)) {
            return;
        }
        throw ApiException.conflict("UNKNOWN_AUTHORITY: the DOA_MATRIX " + packLabel(doaPack) + " resolves this"
                + " exposure to authority '" + authority + "', which is not an authority of the delegated-authority"
                + " ladder (" + HumanText.sorted(Authorities.known()) + ") — no role can be ranked against it, so"
                + " nothing is routed on it. Correct the pack (config's DoaMatrixValidator refuses such a draft) and"
                + " route again");
    }

    private static String packLabel(RulePackDto doaPack) {
        return doaPack == null ? "(no pack)" : doaPack.code() + " v" + doaPack.version();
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
