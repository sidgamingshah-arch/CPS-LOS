package com.helix.config.service;

import org.springframework.stereotype.Component;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Currency;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The gate on every DOA_MATRIX draft, at draft time (400) and again at sign-off (409) — the same shape
 * as {@link PdCalibrationValidator} (REVIEW-ASSESSMENT P0-3a, "pack validation rejects anything
 * weaker"). A pure function of the payload and of the FX currencies limit-service can quote: it reads
 * no decision and moves no figure. An ALREADY-ACTIVE pack is never re-judged here — routing keeps
 * reading it exactly as before; only a NEW version has to pass.
 *
 * <h2>What routing does with a matrix (decision-service {@code DoaRouter.route})</h2>
 * <p>Levels are scanned in order and the first whose {@code amount <= max_amount} AND
 * {@code grade >= min_grade} wins; nothing matching falls through to a hard-coded BOARD_COMMITTEE the
 * pack never declared. So each tier is the band {@code (previous max_amount, max_amount]}, and:</p>
 * <ul>
 *   <li><b>strictly increasing, non-overlapping</b> — every {@code max_amount} above the one before (an
 *       equal or lower one makes its tier unreachable or overlapping), and every authority outranking the
 *       one before (a weaker authority above a stronger one inverts the matrix; a repeated authority makes
 *       the second tier's committee/quorum unreadable, because routing reads the FIRST level of that name);
 *       a declared {@code min_amount} must equal the previous tier's {@code max_amount} (else a gap or
 *       an overlap at the boundary);</li>
 *   <li><b>total</b> — exactly one open-ended top tier ({@code max_amount} at or above the router's
 *       unbounded sentinel, as {@code Double.MAX_VALUE} is) accepting every grade down to D, so no
 *       exposure and no grade falls through to the code default;</li>
 *   <li><b>known vocabulary</b> — every authority a value of decision-service's {@code Authorities} rank
 *       table and every {@code min_grade} a grade of its ladder (routing reads an unknown grade as the
 *       worst, silently);</li>
 *   <li><b>committees are committees</b> — a committee-class tier ({@code CREDIT_COMMITTEE},
 *       {@code BOARD_COMMITTEE}) declares {@code committee: true} and an integer {@code quorum >= 2}, and
 *       any tier that declares {@code committee: true} carries such a quorum (a committee of one is one
 *       signature); {@code committee_default_quorum}, when present, is an integer {@code >= 2};</li>
 *   <li><b>one declared currency</b> — the thresholds are amounts in one currency, so the pack declares
 *       it ({@code currency}, or the legacy alias {@code matrix_currency}; both present must agree): an
 *       ISO 4217 code that limit-service's FX table can quote, because decision-service converts every
 *       facility into it before comparing (an unquotable one would refuse every deal at routing);</li>
 *   <li>with {@code deviation_escalates_one_level}, every escalation target of a tier is itself a tier,
 *       so the escalated authority's committee/quorum is declared rather than defaulted;</li>
 *   <li><b>a scoped level only raises</b> (Theme K) — a level carrying {@code DealSelector} keys (scheme, segment,
 *       sector, facility type, amount band) is refused when the unscoped ladder's authority for the largest amount
 *       it can match (its {@code max_amount}, or its amount band's upper bound when lower) at its own
 *       {@code min_grade} outranks it (and, with deviation escalation, when the ladder's escalated authority outranks
 *       its escalated one): a deal's scheme is an RM-typed tag, so a lower scoped authority would let a deal's
 *       creator choose a lower approver. Routing lifts such a level at runtime too.</li>
 * </ul>
 *
 * <p>The vocabulary below MIRRORS decision-service's {@code Authorities} (as
 * {@link RatingScaleCatalog#FALLBACK_MASTER_SCALE} mirrors risk-service's ladder);
 * {@code scripts/e2e_doa_matrix_validation.py} pins the two against each other through the live
 * routing ladder. The message texts are a contract: the e2e matches substrings of them.</p>
 */
@Component
public class DoaMatrixValidator {

    /**
     * U2a: the org masters, read in-process for an org-scoped level ({@code orgUnits} / {@code orgLevels}). Through an
     * {@link org.springframework.beans.factory.ObjectProvider} so no bean cycle forms; absent (a unit test's
     * {@code new DoaMatrixValidator()}), an org-scoped level is refused as uncheckable.
     */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private org.springframework.beans.factory.ObjectProvider<OrgStructureValidator> orgStructure;

    public static final String TYPE = "DOA_MATRIX";

    /** decision-service {@code Authorities.GRADES}. */
    public static final List<String> GRADES =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    /** decision-service {@code Authorities.RANK} (higher = greater authority). */
    public static final Map<String, Integer> AUTHORITY_RANK = Map.of(
            "ANALYST", 0,
            "RM", 0,
            "RM_HEAD", 1,
            "CREDIT_OFFICER", 2,
            "CREDIT_COMMITTEE", 3,
            "CRO", 3,
            "BOARD_COMMITTEE", 4);

    /** decision-service {@code Authorities.LADDER} — the deviation-escalation ladder. */
    public static final List<String> ESCALATION_LADDER =
            List.of("RM_HEAD", "CREDIT_OFFICER", "CREDIT_COMMITTEE", "BOARD_COMMITTEE");

    /** decision-service {@code Authorities.COMMITTEE_CLASS}. */
    public static final Set<String> COMMITTEE_CLASS = Set.of("CREDIT_COMMITTEE", "BOARD_COMMITTEE");

    /** decision-service {@code DoaRouter.UNBOUNDED_TIER_FLOOR}: at or above it, a tier has no ceiling. */
    public static final double UNBOUNDED_TIER_FLOOR = 1e300;

    public static final int MIN_COMMITTEE_QUORUM = 2;

    public static boolean isDoaMatrix(String type) {
        return type != null && TYPE.equalsIgnoreCase(type.trim());
    }

    /** The currency the matrix declares (upper-cased), or null when it declares none. */
    public static String declaredCurrency(Map<String, Object> payload) {
        if (payload == null) return null;
        String c = norm(payload.get("currency"));
        return c != null ? c : norm(payload.get("matrix_currency"));
    }

    /**
     * Every problem with a DOA_MATRIX payload at once.
     *
     * @param fxQuotable the currencies limit-service's FX table can quote (its base plus every rate key),
     *                   or {@code null} when the table was not consulted (the read-only readiness view);
     *                   then only the ISO shape of the currency is checked
     */
    public List<String> problems(Map<String, Object> payload, Set<String> fxQuotable) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;

        currencyProblems(p, fxQuotable, out);

        Object dq = p.get("committee_default_quorum");
        if (dq != null) {
            Integer q = intOrNull(dq);
            if (q == null || q < MIN_COMMITTEE_QUORUM) {
                out.add("committee_default_quorum " + json(dq) + " must be an integer >= " + MIN_COMMITTEE_QUORUM
                        + " — a committee of one is a single signature");
            }
        }

        Object rawLevels = p.get("levels");
        if (!(rawLevels instanceof List<?> levels) || levels.isEmpty()) {
            out.add("levels: a DOA_MATRIX must list at least one tier (max_amount, min_grade, authority)");
            return out;
        }

        Double prevMax = null;
        String prevAuthority = null;
        Integer prevRank = null;
        Set<String> declaredAuthorities = new LinkedHashSet<>();
        int n = levels.size();
        for (int i = 0; i < n; i++) {
            String tier = "tier " + (i + 1);
            if (!(levels.get(i) instanceof Map<?, ?> level)) {
                out.add(tier + ": must be an object with max_amount, min_grade and authority, got " + json(levels.get(i)));
                continue;
            }
            @SuppressWarnings("unchecked")
            Map<String, Object> asMap = (Map<String, Object>) level;
            if (com.helix.common.policy.DealSelector.declaresAny(asMap)) {
                // Theme K: a SCOPED level (segment / facility type / scheme / sector / amount band) is checked on its
                // own — the ladder rules below (open-ended top, strictly increasing bands and authorities) are the
                // unscoped ladder's, which every deal outside a scope still routes on.
                out.addAll(scopedLevelProblems(tier, asMap));
                if (com.helix.common.policy.DealSelector.declaresOrg(asMap)) out.addAll(orgUnitProblems(tier, asMap));
                if (i == n - 1) {
                    out.add(tier + ": the top tier must be an unscoped tier (a scoped level can only precede the ladder)");
                }
                continue;
            }
            Object rawAuth = level.get("authority");
            String authority = rawAuth == null ? null : String.valueOf(rawAuth).trim().toUpperCase(Locale.ROOT);
            Integer rank = authority == null ? null : AUTHORITY_RANK.get(authority);
            String label = tier + " (" + (authority == null ? "no authority" : authority) + ")";
            if (authority == null || authority.isEmpty()) {
                out.add(tier + ": authority is required");
            } else if (rank == null) {
                out.add(label + ": unknown authority '" + rawAuth + "' — not an Authorities value "
                        + "(" + HumanText.sorted(AUTHORITY_RANK.keySet()) + ")");
            } else {
                declaredAuthorities.add(authority);
            }

            Object rawGrade = level.get("min_grade");
            String grade = rawGrade == null ? null : String.valueOf(rawGrade).trim().toUpperCase(Locale.ROOT);
            if (grade == null || !GRADES.contains(grade)) {
                out.add(label + ": min_grade " + json(rawGrade) + " is not a grade of the ladder (" + HumanText.list(GRADES)
                        + ") (routing would read it as the worst grade, silently)");
            }

            Double max = numberOrNull(level.get("max_amount"));
            boolean last = i == n - 1;
            if (max == null || max.isNaN() || max <= 0) {
                out.add(label + ": max_amount must be a positive number, got " + json(level.get("max_amount")));
            } else {
                boolean openEnded = max >= UNBOUNDED_TIER_FLOOR || max.isInfinite();
                if (openEnded && !last) {
                    out.add(label + ": open-ended (no upper limit) but not the top tier — every tier above it is "
                            + "unreachable");
                }
                if (last && !openEnded) {
                    out.add("no open-ended top tier: the last tier, " + label + ", stops at " + fmt(max)
                            + ", so a larger exposure falls through to a code default the pack never declared — "
                            + "the top tier's max_amount must have no upper limit (e.g. Double.MAX_VALUE)");
                }
                if (prevMax != null && max <= prevMax) {
                    out.add("levels not strictly increasing: " + label + " max_amount " + fmt(max)
                            + " is not above the previous tier's " + fmt(prevMax) + " — the bands overlap and "
                            + label + " is unreachable");
                }
                Object rawMin = level.get("min_amount");
                if (rawMin != null) {
                    Double min = numberOrNull(rawMin);
                    double expected = prevMax == null ? 0.0 : prevMax;
                    if (min == null) {
                        out.add(label + ": min_amount must be a number, got " + json(rawMin));
                    } else if (min > expected) {
                        out.add("gap at a boundary: " + label + " starts at " + fmt(min) + " but the tier below ends at "
                                + fmt(expected) + " — an exposure in between matches no declared band");
                    } else if (min < expected) {
                        out.add("overlap at a boundary: " + label + " starts at " + fmt(min)
                                + " but the tier below already covers up to " + fmt(expected));
                    }
                }
                if (prevMax == null || max > prevMax) prevMax = max;
            }
            if (last && grade != null && GRADES.contains(grade) && !"D".equals(grade)) {
                out.add("the top tier, " + label + ", accepts grades only down to " + grade
                        + ", so a worse grade falls through to a code default the pack never declared — the top "
                        + "tier's min_grade must be D");
            }

            if (rank != null) {
                if (prevRank != null && rank <= prevRank) {
                    out.add("authority not strictly ascending: " + label + " (rank " + rank + ") does not outrank "
                            + "the tier below, " + prevAuthority + " (rank " + prevRank + ")"
                            + (authority.equals(prevAuthority) || declaredAuthoritiesBefore(levels, i, authority)
                            ? " — a repeated authority's committee and quorum are read from its FIRST tier only"
                            : " — a larger exposure would need no more authority than a smaller one"));
                }
                prevRank = rank;
                prevAuthority = authority;
            }

            boolean committee = Boolean.TRUE.equals(level.get("committee"))
                    || "true".equalsIgnoreCase(String.valueOf(level.get("committee")));
            Object rawQuorum = level.get("quorum");
            Integer quorum = intOrNull(rawQuorum);
            boolean committeeClass = authority != null && COMMITTEE_CLASS.contains(authority);
            if (committeeClass && !committee) {
                out.add(label + ": a committee-class authority must declare committee: true (got "
                        + json(level.get("committee")) + ") — the pack would otherwise route a committee to one "
                        + "signatory wherever the code invariant does not reach");
            }
            if (committeeClass || committee) {
                if (quorum == null || quorum < MIN_COMMITTEE_QUORUM) {
                    out.add(label + ": a committee must declare an integer quorum >= " + MIN_COMMITTEE_QUORUM
                            + " (got " + json(rawQuorum) + ") — a committee of one is a single signature");
                }
            }
        }

        boolean escalates = Boolean.TRUE.equals(p.get("deviation_escalates_one_level"))
                || "true".equalsIgnoreCase(String.valueOf(p.get("deviation_escalates_one_level")));
        out.addAll(scopedBelowLadderProblems(levels, escalates, declaredCurrency(p), intOrNull(p.get("committee_default_quorum"))));
        if (escalates) {
            for (String a : declaredAuthorities) {
                int at = ESCALATION_LADDER.indexOf(a);
                if (at < 0) continue;
                String target = ESCALATION_LADDER.get(Math.min(at + 1, ESCALATION_LADDER.size() - 1));
                if (!declaredAuthorities.contains(target)) {
                    out.add("deviation escalation from " + a + " lands on " + target + ", which no tier declares — its "
                            + "committee and quorum would be defaulted, not governed");
                }
            }
        }
        return out;
    }

    /** The checks a scoped DOA level must pass on its own (Theme K). */
    private static List<String> scopedLevelProblems(String tier, Map<String, Object> level) {
        // U2a: routing reads the deal's placement for a level naming an org key, so this path opts in (shape checked).
        List<String> out = new java.util.ArrayList<>(com.helix.common.policy.DealSelector.problems(level, tier, true));
        Object rawAuth = level.get("authority");
        String authority = rawAuth == null ? null : String.valueOf(rawAuth).trim().toUpperCase(Locale.ROOT);
        String label = tier + " (scoped, " + (authority == null ? "no authority" : authority) + ")";
        if (authority == null || !AUTHORITY_RANK.containsKey(authority)) {
            out.add(label + ": unknown authority '" + rawAuth + "' — not an Authorities value ("
                    + HumanText.sorted(AUTHORITY_RANK.keySet()) + ")");
        }
        Object rawGrade = level.get("min_grade");
        String grade = rawGrade == null ? null : String.valueOf(rawGrade).trim().toUpperCase(Locale.ROOT);
        if (grade == null || !GRADES.contains(grade)) {
            out.add(label + ": min_grade " + json(rawGrade) + " is not a grade of the ladder (" + HumanText.list(GRADES) + ")");
        }
        Double max = numberOrNull(level.get("max_amount"));
        if (max == null || max.isNaN() || max <= 0) {
            out.add(label + ": max_amount must be a positive number, got " + json(level.get("max_amount")));
        }
        boolean committee = Boolean.TRUE.equals(level.get("committee"))
                || "true".equalsIgnoreCase(String.valueOf(level.get("committee")));
        Integer quorum = intOrNull(level.get("quorum"));
        boolean committeeClass = authority != null && COMMITTEE_CLASS.contains(authority);
        if (committeeClass && !committee) {
            out.add(label + ": a committee-class authority must declare committee: true");
        }
        if ((committeeClass || committee) && (quorum == null || quorum < MIN_COMMITTEE_QUORUM)) {
            out.add(label + ": a committee must declare an integer quorum >= " + MIN_COMMITTEE_QUORUM);
        }
        return out;
    }

    /**
     * U2a: every unit an org-scoped level names is an ACTIVE {@code ORG_UNIT} whose payload is switched on, and, with
     * {@code orgLevels}, every named level is a level of the ACTIVE {@code ORG_STRUCTURE/DEFAULT} and every named unit
     * is at one of them. Read in-process at each of the validator's four sites (dry run, draft, sign-off, readiness), so
     * a unit retired between draft and sign-off refuses the sign-off. A malformed code is left to the shape check.
     */
    private List<String> orgUnitProblems(String tier, Map<String, Object> level) {
        List<String> out = new ArrayList<>();
        OrgStructureValidator org = orgStructure == null ? null : orgStructure.getIfAvailable();
        String label = tier + " (scoped by org unit)";
        if (org == null) {
            out.add(label + ": the org masters cannot be read here, so the units it names cannot be checked");
            return out;
        }
        Map<String, Map<String, Object>> units = org.activeUnits();
        List<String> levelCodes = org.activeLevels().stream().map(com.helix.common.org.OrgStructurePolicy.Level::code)
                .toList();
        List<String> named = orgList(level, "orgUnits", "orgUnit");
        List<String> namedLevels = orgList(level, "orgLevels", "orgLevel");
        for (String l : namedLevels) {
            if (!com.helix.common.org.OrgStructurePolicy.LEVEL_CODE.matcher(l).matches()) continue;
            if (!levelCodes.contains(l)) {
                out.add(label + ": orgLevels names " + l + ", which is not a level of the ACTIVE ORG_STRUCTURE/"
                        + com.helix.common.org.OrgStructurePolicy.STRUCTURE_KEY + " (" + HumanText.list(levelCodes) + ")");
            }
        }
        for (String u : named) {
            if (!com.helix.common.org.OrgStructurePolicy.UNIT_CODE.matcher(u).matches()) continue;
            Map<String, Object> rec = units.get(u);
            if (rec == null) {
                out.add(label + ": orgUnits names " + u + ", which is not an org unit (no ACTIVE ORG_UNIT record holds it)");
            } else if (!com.helix.common.org.OrgStructurePolicy.unitActive(rec)) {
                out.add(label + ": orgUnits names " + u + ", which is retired (active is false)");
            } else if (!namedLevels.isEmpty() && !namedLevels.contains(String.valueOf(rec.get("level")))) {
                out.add(label + ": orgUnits names " + u + " at level " + rec.get("level") + ", which is not one of"
                        + " the orgLevels it names (" + HumanText.list(namedLevels) + ")");
            }
        }
        return out;
    }

    private static List<String> orgList(Map<String, Object> level, String... keys) {
        List<String> out = new ArrayList<>();
        for (String k : keys) {
            Object v = level.get(k);
            if (v instanceof String s) out.add(s.trim());
            else if (v instanceof List<?> l) for (Object o : l) if (o instanceof String s) out.add(s.trim());
        }
        return out;
    }

    /**
     * A SCOPED level may only RAISE the authority (Theme K). A deal's scheme is a tag the RM types at origination, so a
     * scheme- (or segment-, sector-) scoped level whose authority sat below the unscoped ladder's would let the creator
     * of a deal choose a lower approver. The worst case a scoped level can match is the largest amount it can match
     * ({@link #reachOf}: its {@code max_amount}, or its amount band's upper bound when that is lower and binds at
     * routing) at its own {@code min_grade} — every deal it matches is no larger and no worse, and the ladder's
     * authority only rises with amount and with a worse grade — so the level is refused when the ladder's authority
     * there outranks its own, and, with {@code deviation_escalates_one_level}, when the ladder's escalated authority
     * outranks its escalated one. This is exactly the bound decision-service's {@code DoaRouter.resolve} holds at
     * routing (it compares the ladder at the deal's own amount, and a deal above the band never matches the level), so
     * a level this check passes is never lifted there. Same rank: a committee-class authority outranks an individual
     * one (CRO and CREDIT_COMMITTEE share a rank). The router's lift also holds for a pack activated before this check.
     */
    private static List<String> scopedBelowLadderProblems(List<?> levels, boolean escalates, String matrixCurrency,
                                                          Integer defaultQuorum) {
        List<String> out = new ArrayList<>();
        List<Map<?, ?>> ladder = new ArrayList<>();
        for (Object o : levels) {
            if (o instanceof Map<?, ?> m && !declaresSelector(m)) ladder.add(m);
        }
        for (int i = 0; i < levels.size(); i++) {
            if (!(levels.get(i) instanceof Map<?, ?> level) || !declaresSelector(level)) continue;
            String authority = upper(level.get("authority"));
            String grade = upper(level.get("min_grade"));
            Double max = numberOrNull(level.get("max_amount"));
            if (authority == null || !AUTHORITY_RANK.containsKey(authority) || grade == null || !GRADES.contains(grade)
                    || max == null || max.isNaN() || max <= 0) {
                continue;   // already reported by scopedLevelProblems
            }
            double reach = reachOf(level, max, matrixCurrency);
            String ladderAuthority = ladderAuthorityAt(ladder, reach, grade);
            if (ladderAuthority == null) continue;   // the ladder is not total: reported on its own
            String label = "tier " + (i + 1) + " (scoped, " + authority + ")";
            String where = reach < max
                    ? "the largest amount it can match, " + fmt(reach) + " (its amount band's upper bound, below its"
                      + " max_amount " + fmt(max) + "),"
                    : "its max_amount " + fmt(max);
            if (outranks(ladderAuthority, authority)) {
                out.add(label + ": authority " + authority + " is below the unscoped ladder's " + ladderAuthority
                        + " for " + where + " at grade " + grade + " — a scoped level may only"
                        + " raise the authority (routing would lift it to " + ladderAuthority + "), or a scheme,"
                        + " segment or sector tag would choose a lower approver; declare " + ladderAuthority
                        + " or a stronger authority, or bound the level to the amounts where the ladder agrees");
            } else if (escalates && outranks(escalate(ladderAuthority), escalate(authority))) {
                out.add(label + ": with deviation_escalates_one_level, a deviation escalates it to " + escalate(authority)
                        + " but the unscoped ladder's tier for " + where + " at grade " + grade
                        + " to " + escalate(ladderAuthority) + " — a scoped level may only raise the authority"
                        + " (routing would lift it), so declare an authority that escalates at least as high");
            } else if (authority.equals(ladderAuthority) && COMMITTEE_CLASS.contains(authority)) {
                // U2a (a-routing-4): at the SAME committee-class authority a scoped committee may not be smaller than
                // the ladder's (decision-service DoaRouter.resolve raises it at routing for an older active pack).
                Map<?, ?> ladderTerms = firstNaming(ladder, authority);
                int ladderQuorum = effectiveQuorum(ladderTerms, defaultQuorum);
                int scopedQuorum = effectiveQuorum(level, defaultQuorum);
                if (scopedQuorum < ladderQuorum) {
                    out.add(label + ": its committee quorum " + scopedQuorum + " is below the unscoped ladder's "
                            + ladderQuorum + " for the same authority " + authority + " at " + where + " at grade "
                            + grade + " — a scoped level may only raise the authority, so its committee may not be"
                            + " smaller (routing would raise the quorum to " + ladderQuorum + "); declare a quorum of at"
                            + " least " + ladderQuorum);
                }
            }
        }
        return out;
    }

    /** The first unscoped level naming {@code authority} (the level decision-service takes its committee terms from). */
    private static Map<?, ?> firstNaming(List<Map<?, ?>> ladder, String authority) {
        for (Map<?, ?> l : ladder) {
            if (authority.equals(upper(l.get("authority")))) return l;
        }
        return null;
    }

    /** decision-service {@code DoaRouter.committeeQuorum}: max(2, the level's declared quorum, the pack default). */
    private static int effectiveQuorum(Map<?, ?> level, Integer defaultQuorum) {
        Integer declared = level == null ? null : intOrNull(level.get("quorum"));
        int dflt = defaultQuorum == null ? MIN_COMMITTEE_QUORUM : defaultQuorum;
        return Math.max(MIN_COMMITTEE_QUORUM, Math.max(declared == null ? 0 : declared, dflt));
    }

    /**
     * The largest deal amount a scoped level can match at routing: its {@code max_amount}, or its {@code DealSelector}
     * amount band's upper bound ({@code maxAmount} / {@code max_amount_band}) when that is lower AND binds on the
     * routed exposure — the band states no currency (it is then in the matrix currency, as the routed amount is) or
     * states the matrix's declared currency. A band in any other currency is not counted (routing converts nothing,
     * so such a band never matches the matrix-currency amount; the conservative reach stays {@code max_amount}).
     */
    @SuppressWarnings("unchecked")
    static double reachOf(Map<?, ?> level, double max, String matrixCurrency) {
        Map<String, Object> sel = (Map<String, Object>) level;
        Double band = com.helix.common.policy.DealSelector.maxAmountBound(sel);
        if (band == null || band.isNaN() || band < 0) return max;
        String ccy = com.helix.common.policy.DealSelector.amountBoundCurrency(sel);
        if (ccy != null && (matrixCurrency == null || !ccy.equalsIgnoreCase(matrixCurrency))) return max;
        return Math.min(max, band);
    }

    /** The unscoped ladder's authority for {@code amount} at {@code grade} (first match), or null when none matches. */
    private static String ladderAuthorityAt(List<Map<?, ?>> ladder, double amount, String grade) {
        int g = GRADES.indexOf(grade);
        for (Map<?, ?> l : ladder) {
            Double lmax = numberOrNull(l.get("max_amount"));
            String lgrade = upper(l.get("min_grade"));
            if (lmax == null || lmax.isNaN() || lgrade == null || !GRADES.contains(lgrade)) continue;
            if (amount <= lmax && g <= GRADES.indexOf(lgrade)) {
                String a = upper(l.get("authority"));
                return a != null && AUTHORITY_RANK.containsKey(a) ? a : null;
            }
        }
        return null;
    }

    /** decision-service {@code DoaRouter.outranks}: a higher rank, or the same rank and committee-class over not. */
    static boolean outranks(String a, String b) {
        int ra = AUTHORITY_RANK.getOrDefault(a, -1);
        int rb = AUTHORITY_RANK.getOrDefault(b, -1);
        return ra > rb || (ra == rb && COMMITTEE_CLASS.contains(a) && !COMMITTEE_CLASS.contains(b));
    }

    /** decision-service {@code Authorities.escalateOneLevel}. */
    private static String escalate(String authority) {
        int at = ESCALATION_LADDER.indexOf(authority);
        return at < 0 ? authority : ESCALATION_LADDER.get(Math.min(at + 1, ESCALATION_LADDER.size() - 1));
    }

    @SuppressWarnings("unchecked")
    private static boolean declaresSelector(Map<?, ?> level) {
        return com.helix.common.policy.DealSelector.declaresAny((Map<String, Object>) level);
    }

    private static String upper(Object o) {
        return o == null ? null : String.valueOf(o).trim().toUpperCase(Locale.ROOT);
    }

    private static boolean declaredAuthoritiesBefore(List<?> levels, int i, String authority) {
        for (int k = 0; k < i; k++) {
            if (levels.get(k) instanceof Map<?, ?> m && m.get("authority") != null
                    && authority.equalsIgnoreCase(String.valueOf(m.get("authority")).trim())) {
                return true;
            }
        }
        return false;
    }

    private static void currencyProblems(Map<String, Object> p, Set<String> fxQuotable, List<String> out) {
        String currency = norm(p.get("currency"));
        String alias = norm(p.get("matrix_currency"));
        if (currency != null && alias != null && !currency.equals(alias)) {
            out.add("currency " + currency + " and matrix_currency " + alias + " disagree — the thresholds are in "
                    + "ONE currency");
            return;
        }
        String declared = currency != null ? currency : alias;
        if (declared == null) {
            out.add("no declared matrix currency: the thresholds are amounts in one currency, so the pack must "
                    + "declare it ('currency', an ISO 4217 code) — routing converts every facility into it");
            return;
        }
        if (!isIso4217(declared)) {
            out.add("currency '" + declared + "' is not an ISO 4217 currency code");
            return;
        }
        if (fxQuotable != null && !fxQuotable.contains(declared)) {
            out.add("currency " + declared + " is not quotable by limit-service's FX table (it quotes "
                    + fxQuotable.stream().sorted().toList() + ") — routing could convert no facility into it");
        }
    }

    static boolean isIso4217(String code) {
        if (code == null || !code.matches("[A-Z]{3}")) return false;
        try {
            Currency.getInstance(code);
            return true;
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static String norm(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s.toUpperCase(Locale.ROOT);
    }

    private static Double numberOrNull(Object o) {
        if (o instanceof Number n) return n.doubleValue();
        return null;
    }

    private static Integer intOrNull(Object o) {
        if (o instanceof Integer || o instanceof Long || o instanceof Short) return ((Number) o).intValue();
        if (o instanceof Number n && n.doubleValue() == Math.rint(n.doubleValue()) && !Double.isInfinite(n.doubleValue())) {
            return n.intValue();
        }
        return null;
    }

    static String fmt(double d) {
        if (Double.isNaN(d) || Double.isInfinite(d)) return String.valueOf(d);
        if (d >= UNBOUNDED_TIER_FLOOR) return "no upper limit";
        return BigDecimal.valueOf(d).stripTrailingZeros().toPlainString();
    }

    /**
     * A value the payload holds where another was expected, as a person reads it: {@code nothing}, the text in
     * quotes, or a list / object's values joined ({@link HumanText#value}) — never a Java toString or JSON.
     */
    private static String json(Object v) {
        if (v == null) return "nothing";
        if (v instanceof String s) return "'" + s + "' (text)";
        if (v instanceof java.util.Collection<?> c) return "a list (" + HumanText.list(c) + ")";
        if (v instanceof Map<?, ?> m) return "an object (" + HumanText.pairs(m) + ")";
        return String.valueOf(v);
    }
}
