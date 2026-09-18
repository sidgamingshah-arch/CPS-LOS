package com.helix.risk.service;

import java.util.List;

/** Internal master rating scale and score→grade mapping (PRD §5). */
public final class MasterScale {

    private MasterScale() {
    }

    /** Best to worst. */
    public static final List<String> GRADES = List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    public static String fromScore(double score) {
        if (score >= 90) return "AAA";
        if (score >= 82) return "AA";
        if (score >= 74) return "A";
        if (score >= 66) return "BBB";
        if (score >= 56) return "BB";
        if (score >= 46) return "B";
        if (score >= 36) return "CCC";
        if (score >= 26) return "CC";
        if (score >= 16) return "C";
        return "D";
    }

    public static int index(String grade) {
        int i = GRADES.indexOf(grade);
        if (i < 0) {
            throw new IllegalArgumentException("Unknown grade: " + grade);
        }
        return i;
    }

    /**
     * THE CANONICAL SIGNED NOTCH CONVENTION for the whole platform:
     * {@code index(to) - index(from)}, i.e.
     *
     * <ul>
     *   <li><b>positive = DOWNGRADE</b> (the grade moved DOWN the AAA..D ladder — worse),</li>
     *   <li><b>negative = UPGRADE</b>,</li>
     *   <li><b>0 = no move</b>.</li>
     * </ul>
     *
     * <p>This is byte-identical to portfolio-service {@code GradeLadder.downgradeNotches(from, to)}
     * and to the transition-matrix cell's {@code notches = toIndex - fromIndex}. Every NEW notch
     * figure in this service uses it — {@code RatingHistory.notchMovement},
     * {@code Rating.overrideNotchMovement} and the rating-trail entries — so a notch number means
     * the same thing in risk-service and portfolio-service. Do not invent a third convention.</p>
     *
     * @throws IllegalArgumentException if either grade is off the master ladder
     */
    public static int downgradeNotches(String from, String to) {
        return index(to) - index(from);
    }

    /**
     * LEGACY, INVERTED notch distance: {@code index(from) - index(to)}, so POSITIVE means an
     * UPGRADE — the exact opposite of {@link #downgradeNotches(String, String)} and of
     * portfolio-service's {@code GradeLadder}.
     *
     * <p>Retained only because the persisted {@code Rating.overrideNotches} column and its wire
     * field carry this sign, and re-signing them in place would silently flip the meaning of every
     * stored row and of the {@code RATING_BOOK} report dimension built on it. New code MUST use
     * {@link #downgradeNotches(String, String)}.</p>
     *
     * @deprecated use {@link #downgradeNotches(String, String)} — the canonical, cross-service sign.
     */
    @Deprecated
    public static int notches(String from, String to) {
        return index(from) - index(to);
    }

    public static boolean isInvestmentGrade(String grade) {
        return index(grade) <= index("BBB");
    }
}
