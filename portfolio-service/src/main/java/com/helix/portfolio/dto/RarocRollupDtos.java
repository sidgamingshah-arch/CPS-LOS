package com.helix.portfolio.dto;

import java.util.List;

/**
 * DTOs for the deterministic RAROC roll-up ({@code /api/raroc-rollup}).
 *
 * <p><b>Read this before quoting a number off this surface.</b> The roll-up does not compute a
 * RAROC. Every figure in it is either (a) QUOTED verbatim from the system of record that owns it —
 * risk-service for the rating / capital / pricing, portfolio's own exposure book for the booked
 * position, limit-service for the utilisation ledger — or (b) plain ARITHMETIC over those quoted
 * numbers (an exact sum for an additive measure, a stated weighted mean for a ratio). There is no
 * second RAROC implementation here, and there must never be one: two implementations of one figure
 * is precisely the defect the deterministic-figure rule exists to prevent.</p>
 *
 * <p><b>The ladder.</b> Four levels, leaf-first: {@code FACILITY → TRANSACTION → CIF → GROUP}. A
 * TRANSACTION is one credit deal (an application), a CIF is the obligor, a GROUP is the borrower
 * group snapshotted on the booked exposure row at registration. Every additive measure at a parent
 * is the EXACT sum of its children, so the level totals are identical at all four levels — that
 * identity is the roll-up's own self-check and the e2e asserts it.</p>
 *
 * <h2>THREE figure families, and the difference between them matters</h2>
 *
 * <p>Two of them are deterministic risk-service output, but they are NOT the same figure and this
 * surface refuses to blur them:</p>
 *
 * <ol>
 *   <li><b>{@link ProjectedFigures} — the GRANULAR per-facility view.</b> The leaves are
 *       risk-service's published {@code PricingResult.detail.perFacility} rows: each facility priced
 *       by the same deterministic pricing engine on that facility's own EAD and RWA. risk-service
 *       labels this <i>additive detail</i> and states plainly that <b>its sum need not equal the
 *       authoritative deal aggregate</b>. So this family is the right thing to read at FACILITY
 *       level, and at higher levels it is the granular build-up — <b>not</b> the aggregate of
 *       record. It is deterministic; it is not authoritative.</li>
 *   <li><b>{@link OfRecordFigures} — the AGGREGATE OF RECORD.</b> The deal's own authoritative
 *       {@code PricingResult} + {@code CapitalResult}, quoted verbatim and summed up the ladder.
 *       This is the figure of record and the one to quote at TRANSACTION level and above. It is
 *       {@code null} at FACILITY level: the aggregate is priced on the deal's requested EAD and its
 *       capital RWA of record, and the book holds no per-facility split of it. Nothing is
 *       pro-rated down — an attribution would be an invention.</li>
 *   <li><b>{@link ExistingFigures} — the BOOKED / DRAWN position.</b> Mixed granularity, declared
 *       per measure (see that record).</li>
 * </ol>
 *
 * <p>{@link OfRecordFigures} carries the reconciliation against the granular build-up
 * ({@code eadDeltaVsGranular}, …). Those deltas are EXPECTED to be non-zero; the roll-up surfaces
 * the gap rather than papering over it.</p>
 */
public final class RarocRollupDtos {

    private RarocRollupDtos() {
    }

    /** Ladder level codes, leaf-first. Stable and assertable. */
    public static final String LEVEL_FACILITY = "FACILITY";
    public static final String LEVEL_TRANSACTION = "TRANSACTION";
    public static final String LEVEL_CIF = "CIF";
    public static final String LEVEL_GROUP = "GROUP";

    /** The ladder, leaf → root. The response always carries all four, in this order. */
    public static final List<String> LEVELS =
            List.of(LEVEL_FACILITY, LEVEL_TRANSACTION, LEVEL_CIF, LEVEL_GROUP);

    /** Output shapes. DETAILED carries the node tree; SUMMARY carries level totals only. */
    public static final String OUTPUT_DETAILED = "DETAILED";
    public static final String OUTPUT_SUMMARY = "SUMMARY";

    /** How a ratio at a parent node was obtained. Never a re-derivation from PD/LGD/rule packs. */
    public static final String BASIS_QUOTED = "QUOTED";
    public static final String BASIS_CAPITAL_WEIGHTED = "CAPITAL_WEIGHTED_MEAN";
    public static final String BASIS_EAD_WEIGHTED = "EAD_WEIGHTED_MEAN";
    /** No weight available anywhere under the node (every child had zero capital / zero EAD). */
    public static final String BASIS_NO_WEIGHT = "NO_WEIGHT";

    /**
     * The currency basis of an {@link ExistingFigures} block. Stable and assertable, and the SAME on
     * every node, because the split is structural rather than per-node: the limit ledger holds its
     * balances in the platform base currency (limit-service converts on the way in) while the
     * exposure book holds the booked measures in the deal's own currency, unconverted. Naming it
     * stops a reader taking the whole block to be in the node's {@code currency}.
     */
    public static final String CURRENCY_BASIS_LEDGER_BASE_BOOKED_NATIVE =
            "LEDGER_BASE_CURRENCY_BOOKED_NODE_CURRENCY";

    /**
     * WHICH limit-ledger balance the {@code utilised} figure is, which is not a formatting detail:
     * limit-service keeps two, and they answer different questions. {@code OUTSTANDING} is the
     * CURRENT drawn balance (a revolving line's release replenishes it); {@code CUMULATIVE_DRAWN} is
     * the GROSS LIFETIME of every draw ever posted (a non-revolving line never gives it back). On a
     * working-capital line drawn and repaid ten times they differ by an order of magnitude, so a
     * reader comparing two nodes' utilisation is entitled to know which one each is.
     */
    public static final String UTILISATION_BASIS_OUTSTANDING = "OUTSTANDING";
    /** Gross lifetime draws — the non-revolving reading. See {@link #UTILISATION_BASIS_OUTSTANDING}. */
    public static final String UTILISATION_BASIS_CUMULATIVE_DRAWN = "CUMULATIVE_DRAWN";
    /** A parent summing revolving and non-revolving children: both readings are inside the total. */
    public static final String UTILISATION_BASIS_MIXED = "MIXED";
    /** No usable ledger position anywhere beneath the node, so there is no utilisation to base. */
    public static final String UTILISATION_BASIS_NONE = "NONE";

    /**
     * Where one quoted figure set came from, so a reader can trace any number on this surface back
     * to the row that owns it.
     *
     * @param system   the owning service ({@code risk-service} / {@code portfolio-service} /
     *                 {@code limit-service})
     * @param artifact the owning entity ({@code PricingResult}, {@code CapitalResult},
     *                 {@code Rating}, {@code ExposureRecord}, {@code RarocTracking},
     *                 {@code LimitNode})
     * @param recordId the row identity within that artifact (null when the artifact is absent)
     * @param version  the artifact's version marker — the rule-pack code/version for capital, the
     *                 period label for tracking, the row timestamp otherwise
     * @param asOf     the timestamp the quoted row carries
     */
    public record QuotedSource(String system, String artifact, String recordId, String version,
                               String asOf) {
    }

    /**
     * The GRANULAR per-facility family — deterministic, additive detail, <b>not</b> the aggregate of
     * record. See the class javadoc, family (1). Additive measures are exact sums of the facility
     * leaves; the three ratios are stated weighted means of the quoted child ratios, with the
     * weighting named in {@code rarocBasis} / {@code rateBasis} so nobody mistakes a mean for a
     * recompute.
     *
     * @param authoritative   always FALSE — the machine-readable statement that this family is
     *                        risk-service's additive per-facility detail, whose sum need not equal
     *                        the deal aggregate of record (quote {@link OfRecordFigures} for that)
     * @param raroc           capital-charge-weighted mean of the quoted child RAROCs (QUOTED at a leaf)
     * @param recommendedRate EAD-weighted mean of the quoted child rates (QUOTED at a leaf)
     * @param hurdleRaroc     capital-charge-weighted mean of the quoted child hurdles (QUOTED at a leaf)
     */
    public record ProjectedFigures(
            double nominalAmount,
            double ead,
            double rwa,
            double expectedLoss,
            double capitalCharge,
            double raroc,
            double recommendedRate,
            double hurdleRaroc,
            String rarocBasis,
            String rateBasis,
            int belowHurdleFacilities,
            int facilityCount,
            boolean authoritative,
            String note) {
    }

    /**
     * The AGGREGATE OF RECORD family — the figure to quote at TRANSACTION level and above. See the
     * class javadoc, family (2). The leaf of this family is the TRANSACTION (one authoritative
     * {@code PricingResult} + {@code CapitalResult} per deal), summed exactly up to CIF and GROUP;
     * it is {@code null} on a FACILITY node because the aggregate has no per-facility split.
     *
     * @param authoritative     always TRUE
     * @param eadDeltaVsGranular  of-record EAD minus the granular per-facility build-up. EXPECTED to
     *                            be non-zero — risk-service prices the aggregate on the requested
     *                            EAD and the capital RWA of record, each facility on its own — so the
     *                            roll-up publishes the gap instead of hiding it.
     */
    public record OfRecordFigures(
            double ead,
            double rwa,
            double capitalRequired,
            double expectedLoss,
            double capitalCharge,
            double costOfFundsAmount,
            double opexAmount,
            double raroc,
            double recommendedRate,
            double hurdleRaroc,
            String rarocBasis,
            String rateBasis,
            int belowHurdleTransactions,
            int transactionCount,
            double eadDeltaVsGranular,
            double rwaDeltaVsGranular,
            double rarocDeltaVsGranular,
            boolean authoritative,
            String note) {
    }

    /**
     * The EXISTING (booked / drawn) family. Mixed granularity, declared per measure.
     *
     * <p>{@code sanctioned} / {@code utilised} / {@code available} are facility-granular limit-ledger
     * figures and sum exactly up the ladder over the facilities the ledger covers —
     * {@code utilisationCoveredFacilities} of {@code utilisationFacilities}, so partial coverage is
     * visible rather than silently understated.</p>
     *
     * <p>{@code available} is DRAWABLE headroom, so a limit node that is not {@code ACTIVE} (frozen
     * or closed) contributes ZERO to it — limit-service refuses a utilisation against such a line even
     * with an override, and publishing its arithmetic headroom would advertise money the ledger would
     * not release. Its sanctioned limit and drawn balance ARE still quoted, and the node is counted in
     * the {@code LEDGER_NODE_NOT_ACTIVE} bucket so the zero reads as a status, not an absence.</p>
     *
     * <p>{@code bookedEad} / {@code bookedRwa} / {@code bookedCapitalRequired} / {@code actualRaroc}
     * are TRANSACTION-granular (one exposure row per deal; one RAROC-tracking register per deal) and
     * are {@code null} at FACILITY level — the book does not hold them per facility and the roll-up
     * will not invent an attribution. {@code granularityNote} says this on every node.</p>
     *
     * <p>{@code actualRarocCoveredTransactions} names exactly the transactions whose tracked actual
     * is INSIDE the {@code actualRaroc} this node reports. A deal with a tracked actual but no
     * capital charge to weight it by is quoted at its own transaction node and then drops out of
     * every parent mean — that drop is counted in the {@code ACTUAL_RAROC_NO_WEIGHT} bucket, so the
     * coverage count and the bucket together always account for the whole population.</p>
     *
     * <p><b>This block is not in one currency, and {@code currencyBasis} says so.</b> It MIXES two
     * units and always has: {@code sanctioned} / {@code utilised} / {@code available} come from the
     * limit ledger, which limit-service holds in the platform BASE currency (it converts on the way
     * in, so it can cap and add across a multi-currency tree), while {@code bookedEad} /
     * {@code bookedRwa} / {@code bookedCapitalRequired} are the exposure book's, in the deal's own
     * currency — the node's {@code currency} — unconverted. On an INR-base book of INR deals the two
     * coincide and the distinction is invisible; on a non-INR deal it is a factor of the FX rate.
     * Nothing here is converted to paper over it: {@code currencyBasis} names the split instead, and
     * every total stays inside one of the two units (base is only ever added to base).</p>
     *
     * @param utilised      the drawn figure over the covered facilities. WHICH ledger balance that
     *                      is depends on the revolving flag of each facility beneath the node, and
     *                      {@code utilisationBasis} states it — a facility whose flag the ledger did
     *                      not publish contributes NOTHING here and is counted in the
     *                      {@code LEDGER_UTILISATION_BASIS_UNKNOWN} bucket, because the two
     *                      candidate readings are different numbers and neither could be justified.
     * @param currencyBasis always {@link #CURRENCY_BASIS_LEDGER_BASE_BOOKED_NATIVE} — the
     *                      machine-readable statement of the mixed basis described above
     * @param utilisationBasis {@link #UTILISATION_BASIS_OUTSTANDING} when every covered facility
     *                      beneath the node is revolving, {@link #UTILISATION_BASIS_CUMULATIVE_DRAWN}
     *                      when none is, {@link #UTILISATION_BASIS_MIXED} when both kinds are in the
     *                      total, and {@link #UTILISATION_BASIS_NONE} when the ledger covers nothing
     *                      here
     */
    public record ExistingFigures(
            double sanctioned,
            double utilised,
            double available,
            int utilisationCoveredFacilities,
            int utilisationFacilities,
            Double bookedEad,
            Double bookedRwa,
            Double bookedCapitalRequired,
            Double actualRaroc,
            String actualRarocBasis,
            int actualRarocCoveredTransactions,
            int transactionCount,
            String currencyBasis,
            String utilisationBasis,
            String granularityNote) {
    }

    /**
     * Projected vs existing, side by side, at one node.
     *
     * <p>The deltas are taken against the AGGREGATE OF RECORD wherever that family is held
     * (TRANSACTION and above), because that is the figure a reader is entitled to compare the booked
     * position to. At FACILITY level, where no of-record aggregate exists, only the
     * ledger-vs-granular ratios are populated and every delta is null.</p>
     *
     * <p><b>Why one ratio here is nullable and the other is not.</b> Both ledger figures are
     * base-currency (see {@link ExistingFigures}). {@code utilisationRate} divides one by the other
     * — base over base — so it is currency-free and always computable. {@code drawdownRate} divides
     * the base-currency ledger drawn balance by risk-service's granular EAD, which is the FACILITY's
     * own currency: where those are not the same unit the quotient is wrong by the FX rate, not
     * approximately wrong, so the roll-up returns {@code null} and counts the facility in the
     * {@code MIXED_CURRENCY_LEDGER} bucket rather than publishing it. A guarded {@code 0.0} still
     * means what it always meant — the ledger covers nothing beneath this node, so there is no
     * numerator.</p>
     *
     * @param eadDelta        booked EAD − of-record EAD (null when either side is not held here)
     * @param rwaDelta        booked RWA − of-record RWA (same definition on both sides)
     * @param capitalDelta    booked capitalRequired − of-record capitalRequired (same definition)
     * @param rarocDelta      tracked actual RAROC − of-record RAROC
     * @param utilisationRate utilised ÷ sanctioned, both base-currency ledger figures, guarded
     *                        (0 when nothing sanctioned)
     * @param drawdownRate    utilised ÷ the granular EAD of the covered facilities — {@code 0.0}
     *                        when the ledger covers nothing beneath this node, and {@code NULL} when
     *                        any covered facility's ledger balances are not provably in the currency
     *                        its EAD is quoted in (the {@code MIXED_CURRENCY_LEDGER} bucket names
     *                        them)
     * @param comparable      true when the existing side carries a figure at this node
     */
    /**
     * @param drawdownRate                 utilised over granular EAD, or {@code NULL} when at least
     *                                     one contributing facility's ledger balances cannot be
     *                                     proved to be in the same currency its EAD is quoted in.
     * @param drawdownUnprovableFacilities how many facilities BENEATH this node caused that, which
     *                                     is what makes the null readable at the level it appears.
     *                                     It is published at EVERY level, and that is the point: the
     *                                     withholding propagates up the ladder (FACILITY →
     *                                     TRANSACTION → CIF → GROUP), so one unprovable facility
     *                                     withholds the ratio for an otherwise wholly-INR group.
     *                                     The MIXED_CURRENCY_LEDGER bucket counts FACILITIES and so
     *                                     reports 1 in that case, which on its own understates the
     *                                     blast radius; this field states it per level.
     *                                     <p>The propagation is deliberate, not a rounding of
     *                                     convenience. The alternative — drop the unprovable
     *                                     facility and compute the group ratio over the rest —
     *                                     requires removing its EAD from the denominator as well as
     *                                     its balance from the numerator, which silently changes the
     *                                     POPULATION the published ratio describes. That is the
     *                                     same defect class as comparing a full-population
     *                                     of-record mean against a covered-only actual mean, found
     *                                     in this very service. A ratio over a silently narrowed
     *                                     population is a plausible wrong number; a null with a
     *                                     count is an honest one.</p>
     */
    public record VarianceView(Double eadDelta, Double rwaDelta, Double capitalDelta,
                               Double rarocDelta, double utilisationRate, Double drawdownRate,
                               int drawdownUnprovableFacilities,
                               boolean comparable, String note) {
    }

    /**
     * The deal's OWN authoritative rows, quoted verbatim off risk-service and the exposure book —
     * present on TRANSACTION nodes only. This is the byte-for-byte tie-back: a reader (and the e2e)
     * can compare these fields against {@code GET /risk/api/risk/{ref}} and the exposure row
     * directly.
     *
     * <p><b>Delta direction.</b> The {@code granular*Delta} fields are stated from the GRANULAR side
     * — {@code granular − of record} (e.g. {@code granularEadDelta = Σ facility EAD − pricingEad}).
     * That is the exact NEGATION of {@link OfRecordFigures}'s {@code *DeltaVsGranular} fields, which
     * are stated from the of-record side. Two names, two directions, one reconciliation: each block
     * reads its own gap outward from the figure that block is about.</p>
     */
    public record DealQuoted(
            String grade, double pd, double lgd,
            double ratingEad, double capitalEad, double capitalRwa, double capitalRequired,
            String exposureClass,
            double pricingEad, double expectedLoss, double capitalCharge,
            double costOfFundsAmount, double opexAmount,
            double recommendedRate, double raroc, double hurdleRaroc, boolean belowHurdle,
            double bookedEad, double bookedRwa, double bookedCapitalRequired,
            double granularEadDelta, double granularRwaDelta, double granularRarocDelta,
            String note) {
    }

    /**
     * One node on the ladder. {@code children} is populated in DETAILED output only (and is empty
     * on a FACILITY leaf); {@code dealQuoted} is populated on TRANSACTION nodes only;
     * {@code ofRecord} is populated at TRANSACTION level and above.
     */
    public record RollupNode(
            String level,
            String nodeRef,
            String label,
            String parentRef,
            String grade,
            String currency,
            int transactionCount,
            int facilityCount,
            ProjectedFigures projected,
            OfRecordFigures ofRecord,
            ExistingFigures existing,
            VarianceView variance,
            DealQuoted dealQuoted,
            List<QuotedSource> sources,
            List<RollupNode> children) {
    }

    /**
     * The totals for one ladder level. Because every parent is the exact sum of its children, the
     * additive totals here are identical across all four levels — the roll-up's own reconciliation
     * identity. {@code nodeCount} is what changes level to level. {@code ofRecord} is null at
     * FACILITY level.
     */
    public record LevelSummary(String level, int nodeCount,
                               ProjectedFigures projected, OfRecordFigures ofRecord,
                               ExistingFigures existing, VarianceView variance) {
    }

    /**
     * A node that is in scope but could not be placed, kept as an explicit labelled bucket rather
     * than being silently dropped. Always present (count 0 when nothing was excluded) so a caller
     * can assert {@code scannedTransactions == rolledTransactions + Σ ROLLUP-scope excluded.count}.
     *
     * @param scope {@code ROLLUP} — the node is out of the ladder entirely;
     *              {@code EXISTING_UTILISATION} — the node IS in the ladder but something on its
     *              limit-ledger side is missing, unusable, or (as with
     *              {@code LEDGER_NODE_NOT_ACTIVE} and {@code MIXED_CURRENCY_LEDGER}) quoted with one
     *              derived figure withheld; {@code EXISTING_ACTUAL_RAROC} — in the ladder but its
     *              tracked-actual side cannot be reported; {@code GRADE_BAND} — in the ladder, but
     *              off the rating-band grid. Only {@code ROLLUP}-scope counts enter
     *              {@code excludedCount}.
     */
    public record ExcludedBucket(String reason, String label, String scope, String level,
                                 int count, double amount) {
    }

    /**
     * Of-record vs existing RAROC by rating band, on the AAA..D master ladder. A deal whose grade is
     * not on the ladder cannot be banded and is reported in the {@code OFF_LADDER_GRADE} bucket
     * (scope {@code GRADE_BAND}) — it still counts in every level total.
     */
    public record GradeBand(String grade, int transactionCount,
                            double granularEad, double granularCapitalCharge, double granularRaroc,
                            double ofRecordEad, double ofRecordCapitalCharge, double ofRecordRaroc,
                            String ofRecordRarocBasis, Double bookedEad, Double actualRaroc) {
    }

    /**
     * The RAROC roll-up. Deterministic and read-only: quoted figures plus arithmetic, no AI in the
     * path, and nothing in the book is read-modify-written (the only persistence is the append-only
     * {@code RAROC_ROLLUP_COMPUTED} audit event).
     *
     * @param levels              one entry per ladder level, ALWAYS all four, leaf → root
     * @param tree                the GROUP-rooted node tree; empty in SUMMARY output
     * @param excluded            labelled excluded buckets (always present, may be count 0)
     * @param quotedNotRecomputed always true — the machine-readable assertion that no figure on this
     *                            surface was re-derived
     * @param authoritativeFamily names the family a reader should quote as the figure of record
     */
    public record RarocRollup(
            String basis,
            String output,
            String population,
            String note,
            String authoritativeFamily,
            String groupRef,
            String counterpartyRef,
            String reference,
            List<String> ladder,
            List<LevelSummary> levels,
            List<RollupNode> tree,
            List<GradeBand> gradeBands,
            List<ExcludedBucket> excluded,
            int excludedCount,
            double excludedAmount,
            int scannedTransactions,
            double scannedBookedEad,
            int rolledTransactions,
            int rolledFacilities,
            int maxTransactions,
            List<QuotedSource> sources,
            boolean deterministic,
            boolean quotedNotRecomputed,
            String computedAt) {
    }
}
