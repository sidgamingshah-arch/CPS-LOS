package com.helix.risk.dto;

import java.util.List;
import java.util.Map;

public class ProjectionDtos {

    /** One projected year: year index (1..N) + each line's computed value. */
    public record ProjectionYear(int year, Map<String, Double> values) { }

    /** A driver assumption (key, label, effective value, template default). */
    public record DriverView(String key, String label, double value, double defaultValue) { }

    /** Full projection view: template, drivers, base-year actuals, and the projected grid. */
    public record ProjectionView(String applicationReference, String templateKey, int templateVersion,
                                 int horizonYears, String status, boolean advisory,
                                 List<DriverView> drivers,
                                 List<String> lineKeys, List<String> lineLabels,
                                 Map<String, Double> baseYear,
                                 List<ProjectionYear> years,
                                 String authoritativeGrade, boolean gradeUnchanged,
                                 String confirmedBy) { }

    public record DriverOverrideRequest(Map<String, Double> drivers) { }

    public record SensitivityRequest(String driver, Double delta) { }

    // ---- Monte-Carlo simulation (advisory ML overlay; never moves authoritative figures) ----

    /** One driver's simulated distribution: mean (effective value) + σ-fraction + calibration sources. */
    public record MonteCarloDriver(String key, String label, double mean, double volatility,
                                   List<String> sources) { }

    /** Final-year distribution stats for one projected line. */
    public record LineStat(String line, String label, double p10, double p50, double p90, double mean) { }

    /**
     * Monte-Carlo projection result: N stochastic runs of the deterministic per-line proforma with
     * drivers sampled from their calibrated distributions. Headline is the final-year DSCR band +
     * breach probability. Advisory — the authoritative grade/capital/pricing are untouched.
     */
    public record MonteCarloView(String applicationReference, String templateKey, int templateVersion,
                                 int horizonYears, int iterations, long seed, boolean advisory,
                                 List<MonteCarloDriver> drivers,
                                 double dscrP10, double dscrP50, double dscrP90, double dscrMean,
                                 double dscrBreachProbability,
                                 List<LineStat> finalYearLines,
                                 String authoritativeGrade, boolean gradeUnchanged,
                                 List<String> methodologyNotes) { }

    /** Sensitivity: base vs a driver flexed by delta — the headline is the final-year DSCR move. */
    public record SensitivityView(String driver, double delta,
                                  double baseValue, double flexedValue,
                                  List<ProjectionYear> base, List<ProjectionYear> flexed,
                                  double baseFinalDscr, double flexedFinalDscr) { }

    // ================================================================ R2-A: three-scenario proforma

    /**
     * One governed scenario: the configured per-driver DELTAS, the effective drivers they produce,
     * and the resulting grid. Deltas are ADDITIVE on the analyst's EFFECTIVE drivers (template
     * defaults merged with their own overrides) — never on the template default — so a scenario
     * flexes what the analyst actually assumed.
     */
    public record ScenarioView(String code, String label,
                               Map<String, Double> deltas,
                               Map<String, Double> effectiveDrivers,
                               List<ProjectionYear> years,
                               double finalDscr) { }

    /**
     * The three-scenario proforma for a deal.
     *
     * <p>{@code scenarioSource} names WHICH governed record the deltas came from —
     * {@code PROJECTION_TEMPLATE} (the template's own {@code scenarios} block) or
     * {@code PROJECTION_SCENARIO_SET} (the master keyed by template key). There is deliberately no
     * third value: with neither present the endpoint refuses (409) rather than defaulting, because
     * a defaulted downside is a fabricated one.</p>
     *
     * <p>{@code nonFlexedDrivers} lists the declared drivers that NO scenario moves. The shipped
     * set leaves amortisation and the tax rate alone on purpose — a contractual amortisation
     * schedule and a statutory rate are not macro scenarios — and a consequence worth stating is
     * that the debt path is then identical across scenarios, which is what makes the DSCR ordering
     * WORST &lt; LIKELY &lt; BEST unambiguous rather than a race between two moving legs.</p>
     */
    public record ScenarioSetView(String applicationReference, String templateKey, int templateVersion,
                                  int horizonYears, boolean advisory,
                                  String scenarioSource, int scenarioCount,
                                  List<String> nonFlexedDrivers,
                                  List<ScenarioView> scenarios,
                                  List<ProjectionYear> baseYears,
                                  String authoritativeGrade, boolean gradeUnchanged,
                                  List<String> methodologyNotes) { }

    // ================================================================ R2-A: rolling TTM

    /** One period that contributed to the rolling window, and how many of its months were used. */
    public record TtmPeriod(String label, String currency, int periodMonths, int monthsUsed,
                            double annualisationFactor, String contributionBasis) { }

    /** A line the window could NOT state, and the named reason. */
    public record TtmRefusal(String line, String reason, String detail) { }

    /**
     * Rolling trailing-twelve-month figures assembled from origination-service's OWN annualised
     * period values.
     *
     * <p>{@code flowLines} is {@code null} — never an empty map — when nothing can be stated. An
     * empty object reads as "the TTM is zero"; null reads as "there is no TTM", which is the
     * truthful claim when the window is short, mixed-currency, or every line is refused.</p>
     *
     * <p>{@code stockLines} are quoted AS-AT {@code stockAsOf} (the latest period): a closing
     * balance has no twelve-month sum, so summing or pro-rating one would invent a figure. The
     * SAME null-never-{} rule governs this map: it is {@code null}, with {@code stockAsOf} null
     * beside it, when no closing balance could be read. (It was {@code Map.of()} on every refusal
     * for exactly as long as the rule was written down only for {@code flowLines} — one argument
     * away in the same return statement.) On a {@code NO_FULL_COVERAGE_LINES} refusal the window
     * itself is sound, so the stocks ARE stated and {@code stockAsOf} names the period.</p>
     *
     * <p>{@code spreadConfirmed} repeats origination-service's own flag for the spread this window
     * was assembled from. The window is not refused on an unconfirmed spread — it restates one
     * deal's own periods and invents nothing — but a reader comparing it with a confirmed figure is
     * entitled to know which they are looking at, so it is stated rather than inferred.</p>
     */
    public record TtmView(String applicationReference, String status, boolean computable,
                          boolean advisory,
                          String currency, int monthsCovered,
                          boolean spreadConfirmed,
                          List<TtmPeriod> periods,
                          Map<String, Double> flowLines,
                          Map<String, Double> stockLines,
                          String stockAsOf,
                          List<TtmRefusal> refusedLines,
                          List<String> methodologyNotes) { }

    // ================================================================ R2-A: group consolidation

    /**
     * A group member that WAS consolidated, with the deal its figures came from.
     *
     * <p>{@code driverOverridesNotApplied} names every driver this member's OWN analyst set to
     * something other than the value the consolidation computed with (see
     * {@code ConsolidatedView.driverBasis}). Empty means this member's own assumptions and the
     * applied set agree. It exists because the alternative — projecting every sibling on the
     * obligor's drivers and saying nothing — silently discards each sibling analyst's case and
     * makes the consolidated grid disagree with the member's own projection screen, with no field
     * on the response that would let a reader notice.</p>
     */
    public record ConsolidatedMember(String counterpartyRef, String counterpartyName,
                                     String applicationReference, String currency,
                                     Map<String, Double> baseYear,
                                     List<String> driverOverridesNotApplied) { }

    /** A group member that was NOT consolidated, with the named exclusion bucket. */
    public record ExcludedMember(String counterpartyRef, String counterpartyName,
                                 String reason, String detail) { }

    /**
     * Group-consolidated proforma.
     *
     * <p>{@code consolidationBasis} is {@code UN_ELIMINATED_AGGREGATION} and
     * {@code intercompanyEliminated} is {@code false}, stated on every response: intercompany
     * balances and trading are NOT eliminated here, and a field named "consolidated" alone would
     * let a reader assume a true consolidation they are not getting.</p>
     *
     * <p>{@code status} is {@code SOLO} (the obligor is tagged to no group — a fact, not a
     * failure), {@code CONSOLIDATED}, or one of the refusals. {@code summedLines} are the lines whose
     * declared seed ({@code seedFrom}, else the key) is a canonical-chart MONEY line: their
     * consolidated value is the sum of the members' own grids, whatever the formula — a MAX floor on
     * one member's interest is still that member's interest. {@code rederivedLines} declare no money
     * seed and are evaluated ONCE on the consolidated grid, because summing a ratio is meaningless
     * (three members at DSCR 1.5 do not consolidate to 4.5). Which is which is read from each line's
     * declared seed, not from a hand-maintained list and not from the shape of its formula; the
     * re-derived lines are also named in {@code methodologyNotes}, because an undeclared money line
     * with a non-linear formula evaluated on the aggregate is not its member sum.</p>
     *
     * <p>{@code driverBasis} names the ONE driver set the projected years were computed on. A
     * consolidation cannot re-derive a ratio from three different driver sets, so it applies one
     * and says which; each member's {@code driverOverridesNotApplied} then names what that cost
     * them.</p>
     */
    public record ConsolidatedView(String applicationReference, String status,
                                   String consolidationBasis, boolean intercompanyEliminated,
                                   boolean advisory,
                                   String groupReference, String groupName,
                                   String currency,
                                   String templateKey, int templateVersion, int horizonYears,
                                   String driverBasis, Map<String, Double> appliedDrivers,
                                   int includedCount, int excludedCount,
                                   List<ConsolidatedMember> included,
                                   List<ExcludedMember> excluded,
                                   List<String> summedLines, List<String> rederivedLines,
                                   Map<String, Double> baseYear,
                                   List<ProjectionYear> years,
                                   String authoritativeGrade, boolean gradeUnchanged,
                                   List<String> methodologyNotes,
                                   Map<String, LineBasis> lineBasis) { }

    /**
     * How ONE consolidated line was produced — stated on the line, not only in a note.
     *
     * <p>{@code basis} is {@code SUMMED} (the sum of the members' own projected values: its declared seed
     * {@code seed} is a canonical money line) or {@code REDERIVED_ON_AGGREGATE} (no money seed is declared,
     * so it was evaluated once on the consolidated grid with {@code formula}, reading {@code reads} — the
     * {@code prev_} / {@code base_} / same-year inputs). For a re-derived line on a basis of two or more
     * members, {@code memberSumIfMoney} quotes, per projected year, the sum of the members' OWN values for
     * the line — the group figure only IF the line is money (for a ratio a sum is not a figure) — and
     * {@code differsFromMemberSum} says whether the re-derived value departs from it in any year: for an
     * undeclared money line with a non-linear formula (a {@code MAX} floor reading {@code prev_DEBT}) that
     * departure is the understatement the grammar cannot detect, now shown on the figure itself. Both are
     * null for a summed line and on a solo basis.</p>
     */
    public record LineBasis(String basis, String seed, String formula, List<String> reads,
                            List<Double> memberSumIfMoney, Boolean differsFromMemberSum, String note) { }

    // ================================================================ R2-A: version control

    /** One row of the append-only projection version chain. */
    public record ProjectionVersionView(int versionNo, String status, String basis,
                                        String templateKey, int templateVersion, int horizonYears,
                                        boolean advisory,
                                        Map<String, Double> drivers,
                                        List<ProjectionYear> years,
                                        Integer supersededByVersionNo, String supersedeReason,
                                        String supersededBy, java.time.Instant supersededAt,
                                        String confirmedBy, java.time.Instant confirmedAt,
                                        String createdBy, java.time.Instant createdAt) { }

    /** The chain plus a pointer to whichever version is current. */
    public record ProjectionVersionChain(String applicationReference, int versionCount,
                                         Integer currentVersionNo, String currentStatus,
                                         List<ProjectionVersionView> versions) { }

    /**
     * The written reason a CONFIRMED version is being superseded. Required (409 without it) —
     * re-running a projection a named human already signed is a governed act, and "why" is the
     * only part of it a later reader cannot reconstruct from the two grids.
     */
    public record SupersedeRequest(String reason) { }
}

