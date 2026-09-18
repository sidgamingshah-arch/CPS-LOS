package com.helix.limit.entity;

import java.util.Set;

/**
 * HOW a {@link LimitNode}'s {@code revolving} flag was decided.
 *
 * <h3>Why a boolean is not enough</h3>
 * {@code LimitNode.revolving} is a primitive {@code boolean} with {@code nullable = false}, so
 * {@code false} carries two utterly different meanings that the column alone cannot separate:
 * <b>"the governed vocabulary says this line does not revolve"</b> and <b>"we could not find out
 * whether it revolves"</b>. The second one is not harmless. {@link LimitNode#available()} measures a
 * non-revolving line on {@code cumulativeDrawn} — GROSS LIFETIME DRAWS, which a RELEASE deliberately
 * never reduces — and portfolio-service's RAROC roll-up publishes the same choice upward
 * (FACILITY → TRANSACTION → CIF → GROUP). A working-capital line drawn and repaid ten times that was
 * wrongly persisted {@code revolving = false} therefore reports ten gross draws as utilised, for
 * good, with nothing in the record to say the figure rests on a guess.
 *
 * <p>This is the same house rule portfolio-service's {@code RarocSourceClient} already applies to
 * {@code baseAmount}: an ABSENT figure must never read as a ZERO one. Here the absent thing is a
 * <em>determination</em>, so it is recorded next to the answer instead of being folded into it.</p>
 *
 * <h3>The states</h3>
 * Every value except {@link #UNDETERMINED} and {@link #UNKNOWN} is a real determination and the
 * {@code revolving} flag beside it can be relied upon. Those two mean the stored {@code false} is a
 * conservative DEFAULT, and a reader that needs the distinction must test
 * {@link #determined(String)} (or the node's own {@code revolvingDetermined}) rather than the
 * boolean alone.
 *
 * <p>Nothing here is advisory and nothing here is a figure: the field records the PROVENANCE of one
 * structural flag, and never mutates the flag's consumers.</p>
 */
public final class RevolvingSource {

    /**
     * The governed {@code FACILITY_MASTER} row's {@code type} field (REVOLVING / NON_REVOLVING),
     * resolved {@code LITERAL_THEN_CANONICAL}. The authoritative answer: a bank extends the
     * vocabulary through maker-checker config and this follows, with no code change.
     */
    public static final String FACILITY_MASTER = "FACILITY_MASTER";

    /**
     * The governed vocabulary produced no answer and limit-service's built-in LAST-RESORT set
     * recognised the type as revolving. A determination, but a degraded one — the set is a
     * hard-coded Java vocabulary a bank cannot extend, kept only so that a config outage does not
     * make every line non-revolving.
     */
    public static final String BUILTIN_FALLBACK = "BUILTIN_FALLBACK";

    /**
     * Neither the governed master nor the built-in set could answer — config-service was unreachable
     * when the tree was built, or the type is authored nowhere. {@code revolving = false} is a
     * DEFAULT here, not a finding.
     */
    public static final String UNDETERMINED = "UNDETERMINED";

    /** The flag was supplied explicitly by the caller on a create/add request — a human's answer. */
    public static final String EXPLICIT = "EXPLICIT";

    /**
     * Structural: the node is the obligor root, not a product line, so revolving-ness does not
     * apply to it. Its {@code false} is definitional.
     */
    public static final String NOT_A_LINE = "NOT_A_LINE";

    /**
     * The DDL default for rows written BEFORE this column existed. Their provenance was never
     * recorded, so it is not back-dated into a confidence nobody has — an old row reads as
     * undetermined, which is the truthful answer.
     */
    public static final String UNKNOWN = "UNKNOWN";

    /** The states in which {@code revolving} is a real determination a reader may rely on. */
    private static final Set<String> DETERMINED =
            Set.of(FACILITY_MASTER, BUILTIN_FALLBACK, EXPLICIT, NOT_A_LINE);

    private RevolvingSource() {
    }

    /**
     * True when {@code revolving} beside this source is a determination. Null, blank and any value
     * this build does not know answer FALSE — an unrecognised provenance is not evidence.
     */
    public static boolean determined(String source) {
        return source != null && DETERMINED.contains(source.trim().toUpperCase(java.util.Locale.ROOT));
    }
}
