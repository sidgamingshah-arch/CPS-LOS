package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.taxonomy.CanonicalChart;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.CounterpartyGroupClient;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.ProjectionScenarioSetClient;
import com.helix.risk.client.ProjectionTemplateClient;
import com.helix.risk.client.ProjectionTemplateClient.Line;
import com.helix.risk.client.ProjectionTemplateClient.Scenario;
import com.helix.risk.client.ProjectionTemplateClient.Template;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.ProjectionDtos.ConsolidatedMember;
import com.helix.risk.dto.ProjectionDtos.ConsolidatedView;
import com.helix.risk.dto.ProjectionDtos.ExcludedMember;
import com.helix.risk.dto.ProjectionDtos.LineBasis;
import com.helix.risk.dto.ProjectionDtos.ProjectionYear;
import com.helix.risk.dto.ProjectionDtos.ScenarioSetView;
import com.helix.risk.dto.ProjectionDtos.ScenarioView;
import com.helix.risk.dto.ProjectionDtos.TtmPeriod;
import com.helix.risk.dto.ProjectionDtos.TtmRefusal;
import com.helix.risk.dto.ProjectionDtos.TtmView;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Depth over the deterministic projection engine: the governed THREE-SCENARIO proforma, the
 * ROLLING TTM window, and the GROUP-CONSOLIDATED grid.
 *
 * <p>All three are deterministic computations over config and upstream reads. No model is called on
 * any path in this class — the audit stamps say SYSTEM/engine with {@code modelCall: false}, and
 * each one is commented where it is written — and none of them touches an authoritative figure: the
 * rating, capital and pricing of record are read at most for display and never written.</p>
 *
 * <p>The computation itself is {@link ProjectionService}'s, reused verbatim rather than reimplemented:
 * a scenario is the same proforma with flexed drivers, and a solo consolidation reproduces the solo
 * grid byte-for-byte — which is the cheapest available proof that these paths add no second
 * implementation of the figure path.</p>
 */
@Service
public class ProjectionDepthService {

    // ---- scenario vocabulary -------------------------------------------------------------
    /**
     * The three scenarios a governed set must declare. LIKELY is required so that the set states
     * its own base case explicitly rather than leaving a reader to infer which column is the
     * management case.
     */
    public static final List<String> REQUIRED_SCENARIOS = List.of("LIKELY", "BEST", "WORST");
    public static final String SOURCE_TEMPLATE = "PROJECTION_TEMPLATE";
    public static final String SOURCE_MASTER = "PROJECTION_SCENARIO_SET";

    // ---- TTM vocabulary ------------------------------------------------------------------
    public static final String TTM_COMPUTED = "COMPUTED";
    public static final String TTM_INCOMPLETE_WINDOW = "INCOMPLETE_WINDOW";
    public static final String TTM_MIXED_CURRENCY = "MIXED_CURRENCY";
    public static final String TTM_NO_FULL_COVERAGE_LINES = "NO_FULL_COVERAGE_LINES";
    /** Per-line refusal: the line adds a flow to a stock, so scaling it double-counts the stock leg. */
    public static final String REFUSAL_FLOW_PLUS_STOCK = "FLOW_PLUS_STOCK";
    /** Per-line refusal: the line is not reported in every period of the window. */
    public static final String REFUSAL_PARTIAL_COVERAGE = "PARTIAL_LINE_COVERAGE";
    /** Per-line refusal: neither a canonical flow nor a canonical stock, so its nature is undeclared. */
    public static final String REFUSAL_UNCLASSIFIED = "UNCLASSIFIED_LINE";
    /**
     * Per-line refusal: a canonical STOCK reported somewhere in the window but NOT in its latest
     * period, so there is no closing balance to quote it as-at. The flow twin of this condition has
     * always had a bucket ({@link #REFUSAL_PARTIAL_COVERAGE}); the stock branch used to drop the key
     * from both maps with no row at all, so a reader could not tell the line had been considered
     * and declined from never having been seen.
     */
    public static final String REFUSAL_STOCK_NOT_AS_AT_LATEST = "NOT_REPORTED_AS_AT_LATEST";

    // ---- consolidation vocabulary ----------------------------------------------------------
    public static final String CONSOLIDATION_BASIS = "UN_ELIMINATED_AGGREGATION";
    public static final String STATUS_SOLO = "SOLO";
    public static final String STATUS_CONSOLIDATED = "CONSOLIDATED";
    public static final String EXCLUDED_NO_APPLICATION = "NO_APPLICATION";
    public static final String EXCLUDED_NO_CONFIRMED_SPREAD = "NO_CONFIRMED_SPREAD";
    public static final String EXCLUDED_NO_FINANCIALS = "NO_FINANCIALS";
    public static final String EXCLUDED_CURRENCY_UNSTATED = "CURRENCY_UNSTATED";
    public static final String EXCLUDED_CURRENCY_MISMATCH = "CURRENCY_MISMATCH";
    /**
     * Refusal: the obligor's group membership could not be ESTABLISHED — either its counterparty
     * record or the group record it is tagged to was not readable. Distinct from SOLO, which is a
     * fact about a borrower tagged to no group.
     */
    public static final String EXCLUDED_GROUP_UNREADABLE = "GROUP_UNREADABLE";
    /** The one driver set the projected years are computed on, stated on every response. */
    public static final String DRIVER_BASIS_OBLIGOR = "OBLIGOR_EFFECTIVE_DRIVERS";

    private final ProjectionService projections;
    private final ProjectionTemplateClient templates;
    private final ProjectionScenarioSetClient scenarioSets;
    private final OriginationClient origination;
    private final CounterpartyGroupClient counterparties;
    private final RatingRepository ratings;
    private final AuditService audit;

    public ProjectionDepthService(ProjectionService projections, ProjectionTemplateClient templates,
                                  ProjectionScenarioSetClient scenarioSets, OriginationClient origination,
                                  CounterpartyGroupClient counterparties, RatingRepository ratings,
                                  AuditService audit) {
        this.projections = projections;
        this.templates = templates;
        this.scenarioSets = scenarioSets;
        this.origination = origination;
        this.counterparties = counterparties;
        this.ratings = ratings;
        this.audit = audit;
    }

    // ============================================================ 1. three-scenario proforma

    /**
     * The governed three-scenario proforma.
     *
     * <h4>Where the deltas come from, and why never from Java</h4>
     * <p>Two sources, both of them config, resolved in this order:</p>
     * <ol>
     *   <li>the resolved {@code PROJECTION_TEMPLATE}'s own {@code scenarios} block — a bank that
     *       authors its scenarios on the template it already owns wins;</li>
     *   <li>the governed {@code PROJECTION_SCENARIO_SET} master keyed by that template's key.</li>
     * </ol>
     * <p>With NEITHER present this refuses with 409. It does not ship a built-in downside, because
     * <b>a defaulted downside is a fabricated one</b>: a number nobody authored, presented beside an
     * authoritative base case, is exactly the second competing figure this architecture exists to
     * prevent.</p>
     *
     * <h4>LIKELY carries only zero deltas — enforced, not reported</h4>
     * <p>A "likely case" that differs from the base proforma is a second management case competing
     * with the figure of record. Reporting the divergence would leave both on the screen; refusing
     * (409) leaves one. So a non-zero LIKELY delta is a configuration error, not a finding.</p>
     */
    @Transactional
    public ScenarioSetView scenarios(String reference) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        Template t = templates.resolve(in.jurisdiction(), in.sector(), in.segment());

        String source;
        List<Scenario> scenarios;
        if (!t.scenarios().isEmpty()) {
            source = SOURCE_TEMPLATE;
            scenarios = t.scenarios();
        } else {
            ProjectionScenarioSetClient.Lookup lookup =
                    scenarioSets.forTemplate(t.templateKey(), in.jurisdiction());
            if (!lookup.found() || lookup.scenarios().isEmpty()) {
                throw ApiException.conflict(("No scenarios are configured for projection template '%s'. "
                        + "Author them either on the %s payload's own 'scenarios' block or as a governed "
                        + "%s master keyed '%s'. They are deliberately not defaulted — a defaulted "
                        + "downside is a fabricated one.")
                        .formatted(t.templateKey(), SOURCE_TEMPLATE, SOURCE_MASTER, t.templateKey()));
            }
            source = SOURCE_MASTER;
            scenarios = lookup.scenarios();
        }
        validateScenarios(t, source, scenarios);

        Map<String, Double> effective = projections.effectiveDriversFor(t, reference);
        Map<String, Double> base = projections.baseActuals(t, in);
        List<ProjectionYear> baseGrid = projections.compute(t, effective, base);

        List<ScenarioView> views = new ArrayList<>();
        for (Scenario s : scenarios) {
            // Deltas are ADDITIVE on the analyst's EFFECTIVE drivers, not on the template default:
            // a scenario must flex what the analyst actually assumed, or overriding a driver would
            // silently discard their own case.
            Map<String, Double> flexed = new LinkedHashMap<>(effective);
            for (var e : s.deltas().entrySet()) {
                flexed.put(e.getKey(), flexed.getOrDefault(e.getKey(), 0.0) + e.getValue());
            }
            List<ProjectionYear> grid = projections.compute(t, flexed, base);
            views.add(new ScenarioView(s.code(), s.label(), new LinkedHashMap<>(s.deltas()),
                    flexed, grid, projections.finalDscr(grid)));
        }

        List<String> nonFlexed = nonFlexedDrivers(t, scenarios);
        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        List<String> notes = List.of(
                "Scenario deltas are configuration (" + source + "), never Java constants; with neither "
                        + "config source present the endpoint refuses rather than defaulting a downside.",
                "Deltas are additive on the analyst's EFFECTIVE drivers (template defaults merged with "
                        + "their own overrides), so a scenario flexes the case actually assumed.",
                "LIKELY is enforced to carry only zero deltas, so it reproduces the base proforma exactly "
                        + "rather than competing with it.",
                "Drivers no scenario flexes: " + (nonFlexed.isEmpty() ? "(none)" : String.join(", ", nonFlexed))
                        + ". A contractual amortisation schedule and a statutory tax rate are not macro "
                        + "scenarios; leaving them alone also keeps the debt path identical across "
                        + "scenarios, which is what makes the DSCR ordering unambiguous.",
                "Advisory: the authoritative rating / capital / pricing are not read into or moved by any "
                        + "scenario.");

        // ATTRIBUTION: this is config-driven arithmetic over the same deterministic proforma the
        // base view computes. No model is called anywhere in this method, so the trail records
        // SYSTEM/engine, and modelCall is stated rather than inferred from the absence of an AI stamp.
        audit.engine("PROJECTION_SCENARIOS_COMPUTED", "Application", reference,
                ("Computed %d governed scenarios for %s from %s (%s v%d) — deterministic, no model call")
                        .formatted(views.size(), reference, source, t.templateKey(), t.version()),
                Map.of("engine", "projection-scenarios", "modelCall", false,
                        "scenarioSource", source, "scenarioCount", views.size(),
                        "templateKey", t.templateKey(), "templateVersion", t.version()));

        return new ScenarioSetView(reference, t.templateKey(), t.version(), t.horizonYears(), true,
                source, views.size(), nonFlexed, views, baseGrid,
                rating == null ? null : rating.getFinalGrade(), true, notes);
    }

    /**
     * Governance gate over an authored scenario set. Every failure is a 409 naming the offending
     * code or key: these are configuration errors a human must fix, not runtime conditions to
     * degrade around.
     *
     * <p>What it deliberately does NOT refuse: a non-LIKELY scenario whose authored {@code deltas}
     * map is genuinely EMPTY. That set reports {@code deltas: {}} and every driver in
     * {@code nonFlexedDrivers}, so a reader can see it flexes nothing — it is a visible authoring
     * choice ("we model no upside"), not a hidden one. The defect worth refusing was the
     * INDISTINGUISHABLE case: a map that LOOKED authored and silently arrived here empty, which the
     * unparsed-delta gate below now closes.</p>
     */
    private void validateScenarios(Template t, String source, List<Scenario> scenarios) {
        Set<String> declaredDrivers = new LinkedHashSet<>();
        for (var d : t.drivers()) declaredDrivers.add(d.key());

        Set<String> codes = new LinkedHashSet<>();
        for (Scenario s : scenarios) {
            if (!codes.add(s.code())) {
                throw ApiException.conflict(("Scenario '%s' is declared more than once in %s for template "
                        + "'%s' — two rows under one code means the set has two answers")
                        .formatted(s.code(), source, t.templateKey()));
            }
        }
        List<String> missing = new ArrayList<>();
        for (String required : REQUIRED_SCENARIOS) if (!codes.contains(required)) missing.add(required);
        if (!missing.isEmpty()) {
            throw ApiException.conflict(("%s for template '%s' declares %s but a three-scenario proforma "
                    + "requires %s — missing %s")
                    .formatted(source, t.templateKey(), HumanText.list(codes), HumanText.list(REQUIRED_SCENARIOS),
                            HumanText.list(missing)));
        }

        for (Scenario s : scenarios) {
            if (s.unparsedDeltas() != null && !s.unparsedDeltas().isEmpty()) {
                // A delta authored as a QUOTED number (or any non-numeric value) is not coerced to
                // 0.0 by the parser — but dropping it silently left the scenario with an EMPTY
                // deltas map, which trips none of the checks below: the duplicate, required-code,
                // undeclared-driver and LIKELY gates all iterate only the deltas that PARSED. So
                // `{"revenue_growth": "-0.05"}` returned 200 with a WORST grid and finalDscr equal
                // to the base — a downside that flexes nothing, under a downside label. That is the
                // same defect the undeclared-driver gate twenty lines below refuses ("the flex would
                // silently do nothing"), arriving by a mis-TYPED value instead of a wrong NAME, so
                // it gets the same answer: 409, naming the key.
                throw ApiException.conflict(("Scenario '%s' in %s for template '%s' authors %s with a "
                        + "value that is not a number, so the flex cannot be applied and the scenario "
                        + "would report a grid identical to the base while claiming to have stressed "
                        + "something. Author the delta as a JSON number, not a string.")
                        .formatted(s.code(), source, t.templateKey(), HumanText.list(s.unparsedDeltas())));
            }
            for (var e : s.deltas().entrySet()) {
                if (!declaredDrivers.contains(e.getKey())) {
                    // A delta on an undeclared driver is silently a no-op otherwise: the flex lands
                    // in the variable map, no line reads it, and the scenario reports a grid
                    // identical to the base while claiming to have stressed something.
                    throw ApiException.conflict(("Scenario '%s' in %s flexes '%s', which template '%s' does "
                            + "not declare as a driver (declared: %s) — the flex would silently do nothing")
                            .formatted(s.code(), source, e.getKey(), t.templateKey(), HumanText.list(declaredDrivers)));
                }
            }
            if ("LIKELY".equals(s.code())) {
                for (var e : s.deltas().entrySet()) {
                    if (e.getValue() != 0.0) {
                        throw ApiException.conflict(("Scenario 'LIKELY' in %s for template '%s' flexes '%s' by "
                                + "%s. The likely case must reproduce the base proforma exactly: a likely "
                                + "case that differs from it is a second figure competing with the figure "
                                + "of record.")
                                .formatted(source, t.templateKey(), e.getKey(), e.getValue()));
                    }
                }
            }
        }
    }

    /** Declared drivers that NO scenario moves (absent, or present with a zero delta). */
    private static List<String> nonFlexedDrivers(Template t, List<Scenario> scenarios) {
        List<String> out = new ArrayList<>();
        for (var d : t.drivers()) {
            boolean flexed = false;
            for (Scenario s : scenarios) {
                Double delta = s.deltas().get(d.key());
                if (delta != null && delta != 0.0) {
                    flexed = true;
                    break;
                }
            }
            if (!flexed) out.add(d.key());
        }
        return out;
    }

    // ============================================================ 2. rolling TTM

    /**
     * Rolling trailing-twelve-month figures.
     *
     * <h4>It never re-derives annualisation</h4>
     * <p>Each period contributes {@code annualisedValues × monthsUsed/12} — origination-service's
     * OWN annualised map (the one the ratios feeding rating and pricing were computed on), scaled
     * back down to the months actually taken from that period. For a six-month stub with factor 2.0
     * that is {@code reported × 2.0 × 0.5}, i.e. exactly the stub's own six months. Nothing here
     * decides what a period's annualisation factor should be; a second opinion on that would be a
     * second figure path.</p>
     *
     * <h4>What it refuses rather than approximates</h4>
     * <ul>
     *   <li>{@code INCOMPLETE_WINDOW} — the periods available do not cover twelve months (or one of
     *       them does not state its length, in which case the window itself would be a guess).</li>
     *   <li>{@code MIXED_CURRENCY} — the window's periods are not in one currency. Adding them
     *       would add a rupee to a dirham.</li>
     *   <li>{@code NO_FULL_COVERAGE_LINES} — the window is sound but no flow line survives the
     *       per-line coverage test.</li>
     *   <li>per line: {@code DEBT_SERVICE} and any other line that adds a flow to a stock (scaling
     *       it would double-count the stock leg and understate DSCR), any flow line not reported in
     *       every period of the window, any STOCK not reported in the window's LATEST period
     *       ({@code NOT_REPORTED_AS_AT_LATEST} — there is no closing balance to quote it as-at),
     *       and any line whose flow/stock nature is undeclared.</li>
     * </ul>
     *
     * <p>Balance-sheet STOCKS are quoted as-at the latest period: a closing balance has no
     * twelve-month sum, and pro-rating one would invent a figure. BOTH {@code flowLines} and
     * {@code stockLines} are {@code null} — never {@code {}} — when nothing can be stated, because
     * an empty object reads as "the TTM is zero" and null reads as "there is no TTM". That rule was
     * written for {@code flowLines} and applied only to {@code flowLines} for one release, with
     * {@code Map.of()} passed for the stocks one argument along in the same return statement.</p>
     */
    @Transactional
    public TtmView ttm(String reference) {
        OriginationClient.SpreadAnalysisDto analysis = origination.spreadAnalysis(reference);
        List<OriginationClient.SpreadPeriodDto> all =
                analysis.periods() == null ? List.of() : analysis.periods();

        // ---- build the window, latest period first (origination orders by ordinal; 0 is latest).
        List<OriginationClient.SpreadPeriodDto> window = new ArrayList<>();
        List<TtmPeriod> windowView = new ArrayList<>();
        List<Integer> monthsUsedPerPeriod = new ArrayList<>();
        int covered = 0;
        String shortfallDetail = null;
        for (OriginationClient.SpreadPeriodDto p : all) {
            if (covered >= 12) break;
            Integer pm = p.periodMonths();
            if (pm == null || pm <= 0) {
                // The length is what the window is BUILT from. origination may treat an unstated
                // length as a full year for a ratio (where the alternative is no ratio at all), but
                // a rolling twelve-month window assembled from a guessed length would be presented
                // as a measured twelve months. Stop here and report the window short.
                shortfallDetail = "period '" + p.label() + "' does not state its length in months";
                break;
            }
            int monthsUsed = Math.min(pm, 12 - covered);
            window.add(p);
            monthsUsedPerPeriod.add(monthsUsed);
            covered += monthsUsed;
        }

        List<String> notes = new ArrayList<>(List.of(
                "Each period contributes its own annualisedValues scaled by monthsUsed/12 — "
                        + "origination-service's annualisation is reused, never re-derived here.",
                "A period only partly inside the window is pro-rated by months; balance-sheet stocks are "
                        + "quoted as-at the latest period, never summed or pro-rated.",
                "A line this window cannot state is NAMED in refusedLines — a flow missing from any "
                        + "period of the window and a stock missing from its latest period alike. Neither "
                        + "is dropped silently, because a key that simply vanishes cannot be told apart "
                        + "from one that was never reported at all.",
                "Advisory: the authoritative rating / capital / pricing are not read into or moved by this "
                        + "window."));
        if (!analysis.spreadConfirmed()) {
            // STATED, not refused. The window restates this one deal's own periods and aggregates
            // nothing across entities, so an unconfirmed spread does not make it a fabrication the
            // way summing an unconfirmed obligor into a group grid would (see `consolidated`). But
            // the reader has to be told which they are reading, or the figure is quoted beside a
            // confirmed one with nothing to distinguish them.
            notes.add("The spread this window was assembled from is NOT confirmed: these are the "
                    + "analyst's working figures, not a checked spread. Stated rather than refused — "
                    + "the window restates one deal's own periods and aggregates nothing.");
        }

        if (covered < 12) {
            String detail = shortfallDetail != null ? shortfallDetail
                    : "the spread covers " + covered + " month(s) across " + all.size() + " period(s)";
            // No stocks either: the window never reached the per-line assembly, so no closing
            // balance has been READ, let alone declined. null says "there is no figure here";
            // {} would say "the figure is zero".
            return refusedTtm(reference, TTM_INCOMPLETE_WINDOW, null, covered,
                    analysis.spreadConfirmed(), windowViewOf(window, monthsUsedPerPeriod),
                    List.of(new TtmRefusal("(all)", TTM_INCOMPLETE_WINDOW, detail)), notes, null, null);
        }

        // ---- one currency, or nothing.
        String currency = null;
        for (OriginationClient.SpreadPeriodDto p : window) {
            String c = p.currency() == null ? "" : p.currency().trim();
            if (c.isEmpty()) {
                return refusedTtm(reference, TTM_MIXED_CURRENCY, null, covered,
                        analysis.spreadConfirmed(), windowViewOf(window, monthsUsedPerPeriod),
                        List.of(new TtmRefusal("(all)", TTM_MIXED_CURRENCY,
                                "period '" + p.label() + "' states no currency")), notes, null, null);
            }
            if (currency == null) {
                currency = c;
            } else if (!currency.equalsIgnoreCase(c)) {
                return refusedTtm(reference, TTM_MIXED_CURRENCY, null, covered,
                        analysis.spreadConfirmed(), windowViewOf(window, monthsUsedPerPeriod),
                        List.of(new TtmRefusal("(all)", TTM_MIXED_CURRENCY,
                                "window mixes " + currency + " and " + c
                                        + " — a trailing sum across currencies is not a figure")),
                        notes, null, null);
            }
        }

        // ---- per-line assembly.
        Set<String> keys = new LinkedHashSet<>();
        for (OriginationClient.SpreadPeriodDto p : window) {
            if (p.annualisedValues() != null) keys.addAll(p.annualisedValues().keySet());
        }
        Map<String, Double> flows = new LinkedHashMap<>();
        Map<String, Double> stocks = new LinkedHashMap<>();
        List<TtmRefusal> refusals = new ArrayList<>();
        OriginationClient.SpreadPeriodDto latest = window.get(0);
        Map<String, Double> latestValues = latest.annualisedValues() == null
                ? Map.of() : latest.annualisedValues();

        for (String key : keys) {
            boolean isFlow = CanonicalChart.isFlow(key);
            boolean isStock = CanonicalChart.isStock(key);
            if (!isFlow && !isStock) {
                // DEBT_SERVICE is the canonical case: it adds INTEREST_EXPENSE (a flow) to
                // CURRENT_PORTION_LTD (a stock), so neither summing nor scaling the total is
                // honest. A template extra line lands here too — its nature is declared nowhere,
                // and guessing would fabricate a figure.
                refusals.add(new TtmRefusal(key,
                        CanonicalChart.isCanonicalLine(key) ? REFUSAL_FLOW_PLUS_STOCK : REFUSAL_UNCLASSIFIED,
                        CanonicalChart.isCanonicalLine(key)
                                ? "adds a flow to a stock; a trailing sum would double-count the stock leg"
                                : "not a canonical flow or stock, so its nature over a period is undeclared"));
                continue;
            }
            if (isStock) {
                Double v = latestValues.get(key);
                if (v == null) {
                    // The key set is built from EVERY period of the window, so a stock reported in
                    // FY2023 and not in FY2024 lands here. It used to VANISH — no entry in either
                    // map and no refusal row — while a flow in the identical situation got a named
                    // PARTIAL_LINE_COVERAGE bucket ten lines below. "Name what you cannot state" is
                    // the contract for both branches of this loop, not one of them.
                    refusals.add(new TtmRefusal(key, REFUSAL_STOCK_NOT_AS_AT_LATEST,
                            "reported in the window but not in its latest period ('" + latest.label()
                                    + "'), so there is no closing balance to quote it as-at"));
                    continue;
                }
                stocks.put(key, round2(v));
                continue;
            }
            double sum = 0.0;
            boolean full = true;
            for (int i = 0; i < window.size(); i++) {
                Map<String, Double> vals = window.get(i).annualisedValues();
                Double v = vals == null ? null : vals.get(key);
                if (v == null) {
                    full = false;
                    break;
                }
                sum += v * (monthsUsedPerPeriod.get(i) / 12.0);
            }
            if (!full) {
                refusals.add(new TtmRefusal(key, REFUSAL_PARTIAL_COVERAGE,
                        "not reported in every period of the twelve-month window"));
                continue;
            }
            flows.put(key, round2(sum));
        }

        if (flows.isEmpty()) {
            notes.add("No flow line is reported across the whole window, so there is no trailing figure "
                    + "to state; flowLines is null rather than an empty object.");
            // The WINDOW is sound on this branch — twelve months, one currency — and the stocks have
            // already been read as-at the latest period. Withholding them AND reporting {} for them
            // was the worst of both: a figure that could be stated was not, and the empty object
            // read as "the balance is zero". They are carried through with their as-at label; when
            // there are none, null (never {}) says so.
            return refusedTtm(reference, TTM_NO_FULL_COVERAGE_LINES, currency, covered,
                    analysis.spreadConfirmed(), windowViewOf(window, monthsUsedPerPeriod), refusals, notes,
                    stocks.isEmpty() ? null : stocks, stocks.isEmpty() ? null : latest.label());
        }

        // ATTRIBUTION: arithmetic over origination-service's own annualised figures. No model is
        // called anywhere in this method, so the trail records SYSTEM/engine with modelCall false.
        audit.engine("PROJECTION_TTM_COMPUTED", "Application", reference,
                ("Assembled a %d-month rolling window for %s over %d period(s) in %s: %d flow line(s) "
                        + "stated, %d refused — deterministic, no model call")
                        .formatted(covered, reference, window.size(), currency, flows.size(), refusals.size()),
                Map.of("engine", "projection-ttm", "modelCall", false, "monthsCovered", covered,
                        "periods", window.size(), "currency", currency,
                        "flowLines", flows.size(), "refusedLines", refusals.size()));

        return new TtmView(reference, TTM_COMPUTED, true, true, currency, covered,
                analysis.spreadConfirmed(), windowViewOf(window, monthsUsedPerPeriod),
                flows, stocks.isEmpty() ? null : stocks, stocks.isEmpty() ? null : latest.label(),
                refusals, notes);
    }

    /**
     * A refused window. {@code stockLines}/{@code stockAsOf} are the closing balances the window DID
     * manage to read, or both null when it read none — see the note on {@code stockLines} below.
     */
    private TtmView refusedTtm(String reference, String status, String currency, int covered,
                               boolean spreadConfirmed,
                               List<TtmPeriod> window, List<TtmRefusal> refusals, List<String> notes,
                               Map<String, Double> stockLines, String stockAsOf) {
        // ATTRIBUTION: a refusal is still a deterministic outcome of this engine — SYSTEM/engine,
        // modelCall false. It is audited so a reader can see the window was attempted and declined,
        // which is the point of naming the bucket rather than returning an empty grid.
        audit.engine("PROJECTION_TTM_REFUSED", "Application", reference,
                "Rolling TTM for %s refused: %s (%d month(s) covered) — deterministic, no model call"
                        .formatted(reference, status, covered),
                Map.of("engine", "projection-ttm", "modelCall", false, "status", status,
                        "monthsCovered", covered));
        // flowLines is NULL, never {}. An empty object reads as "the trailing figure is zero".
        // THE SAME RULE APPLIES TO stockLines, one argument along: this used to pass Map.of() in the
        // very statement whose comment forbids {}, so every refusal reported "the balances are zero"
        // beside a null stockAsOf. A caller that cannot state a figure says null for it.
        return new TtmView(reference, status, false, true, currency, covered, spreadConfirmed, window,
                null, stockLines, stockAsOf, refusals, notes);
    }

    private static List<TtmPeriod> windowViewOf(List<OriginationClient.SpreadPeriodDto> window,
                                                List<Integer> monthsUsed) {
        List<TtmPeriod> out = new ArrayList<>();
        for (int i = 0; i < window.size(); i++) {
            OriginationClient.SpreadPeriodDto p = window.get(i);
            int pm = p.periodMonths() == null ? 0 : p.periodMonths();
            int used = i < monthsUsed.size() ? monthsUsed.get(i) : 0;
            out.add(new TtmPeriod(p.label(), p.currency(), pm, used,
                    p.annualisationFactor() == null ? 1.0 : p.annualisationFactor(),
                    used == pm ? "WHOLE_PERIOD" : "PRO_RATED_BY_MONTHS"));
        }
        return out;
    }

    // ============================================================ 3. group consolidation

    /**
     * The group-consolidated proforma.
     *
     * <h4>It is named for what it actually is</h4>
     * <p>{@code consolidationBasis} is {@code UN_ELIMINATED_AGGREGATION} and
     * {@code intercompanyEliminated} is {@code false} on every response. Intercompany balances and
     * trading are NOT eliminated, and a field called simply "consolidated" would let a reader
     * assume a true consolidation they are not getting.</p>
     *
     * <h4>Membership has one home</h4>
     * <p>Read from {@code Counterparty.groupId} / {@code CounterpartyGroup} through the same
     * endpoints decision-service's group decisioning and portfolio-service's roll-up already use.
     * risk-service stores no parent field of its own. An obligor tagged to no group is
     * {@code SOLO} — a fact about the borrower. An obligor whose group cannot be READ is not solo,
     * and is a 502 (see {@link CounterpartyGroupClient}): never a silent solo. The 404 door is
     * closed too — a counterparty record that no longer exists, or a non-null {@code groupId} whose
     * group is gone or carries no member list, refuses with {@code GROUP_UNREADABLE} rather than
     * reporting {@code SOLO} and appending "the obligor is tagged to no group", which for a tagged
     * obligor is the opposite of what was read.</p>
     *
     * <h4>One spread standard, both seats</h4>
     * <p>A sibling whose deal has no CONFIRMED spread is excluded ({@code NO_CONFIRMED_SPREAD}) and
     * so is the SUBJECT. origination's {@code /credit-inputs} assembles {@code latestFinancials}
     * from whatever periods exist, confirmed or not, so without this the obligor's working draft was
     * summed into a group total while a sibling in the identical state was named and excluded.</p>
     *
     * <h4>Whose assumptions the projected years use</h4>
     * <p>ONE driver set — the obligor's effective drivers, stated as {@code driverBasis} and
     * returned in full as {@code appliedDrivers}. A re-derived ratio has to be evaluated against a
     * single set of assumptions, so a consolidation cannot honour three analysts' driver overrides
     * at once. What it CAN do is say so: each included member reports
     * {@code driverOverridesNotApplied}, naming the drivers where that member's own analyst assumed
     * something else.</p>
     *
     * <h4>The subject is resolved FIRST</h4>
     * <p>The obligor's own currency and base actuals are established BEFORE any member is examined,
     * and if the subject itself cannot be included the whole consolidation is REFUSED with an
     * explicit bucket. Resolving it inside the member loop — after the {@code continue} that skips
     * an excluded parent — is what once produced an empty grid still labelled {@code CONSOLIDATED}
     * and then excluded every healthy sibling as a {@code CURRENCY_MISMATCH} against an unstated
     * currency. An empty grid is not a consolidation.</p>
     */
    @Transactional
    public ConsolidatedView consolidated(String reference) {
        CreditInputsDto subject = origination.creditInputs(reference);
        if (subject == null) throw ApiException.notFound("No credit inputs for " + reference);
        Template t = templates.resolve(subject.jurisdiction(), subject.sector(), subject.segment());
        Map<String, Double> drivers = projections.effectiveDriversFor(t, reference);

        // ---- (1) THE SUBJECT, BEFORE ANYTHING ELSE. Its currency and its base actuals are the
        // comparison axis every member is measured against, so they are established here and not
        // inside the loop.
        String subjectCurrency = figureCurrency(reference);
        Map<String, Double> subjectFinancials = subject.latestFinancials();
        List<String> notes = new ArrayList<>(List.of(
                "consolidationBasis = " + CONSOLIDATION_BASIS + ": intercompany balances and trading are "
                        + "NOT eliminated. The figure is an aggregation, and is named as one.",
                "Group membership is read from Counterparty.groupId / CounterpartyGroup — the same source "
                        + "decision-service's group decisioning and portfolio-service's roll-up read. "
                        + "risk-service stores no parent field.",
                "A line is SUMMED across members when its declared seed — seedFrom, else its own key — "
                        + "is a canonical-chart line, every one of which is a quantity of money: the "
                        + "aggregate of a money line IS the sum of the members' own values, whatever the "
                        + "formula (a MAX floor, a cap, a tax computed per entity — no group relief is "
                        + "performed). Every other line declares no money nature and is RE-DERIVED once on "
                        + "the consolidated grid with the template's own formula, because summing a ratio "
                        + "is meaningless (three members at DSCR 1.5 are not DSCR 4.5). Which is which is "
                        + "read from each line's declared seed, never from a hand-maintained list and never "
                        + "from the shape of its formula.",
                "Base-year values are the members' reported actuals, summed as reported.",
                "Projected years apply ONE driver set — driverBasis names whose — because the "
                        + "re-derived lines must be evaluated against a single set of assumptions; a "
                        + "consolidated ratio computed from three different interest rates is not a "
                        + "figure. Any member whose analyst assumed something different is named on that "
                        + "member's driverOverridesNotApplied, rather than having their case silently "
                        + "replaced.",
                "Advisory: every member's own rating, capital and pricing are untouched."));
        if (subjectFinancials == null || subjectFinancials.isEmpty()) {
            throw ApiException.conflict(("The obligor of %s has no spread financials, so there is nothing to "
                    + "consolidate ON. Refused with %s rather than returning an empty grid labelled %s — "
                    + "an empty grid is not a consolidation, and an unstated obligor currency would then "
                    + "exclude every healthy sibling as a %s.")
                    .formatted(reference, EXCLUDED_NO_FINANCIALS, STATUS_CONSOLIDATED,
                            EXCLUDED_CURRENCY_MISMATCH));
        }
        if (subjectCurrency == null || subjectCurrency.isBlank()) {
            throw ApiException.conflict(("The obligor of %s states no currency on its latest spread period, "
                    + "so there is no currency to consolidate INTO. Refused with %s rather than comparing "
                    + "every sibling against an unstated currency.")
                    .formatted(reference, EXCLUDED_CURRENCY_UNSTATED));
        }
        // ONE SPREAD STANDARD, BOTH SEATS. resolveMember excludes any sibling whose deal has no
        // CONFIRMED spread; the subject used to enter the same grid on an unconfirmed draft, because
        // nothing on this path read the flag at all and origination's /credit-inputs assembles
        // latestFinancials from whatever periods exist, confirmed or not. Over-refusing the sibling
        // and under-refusing the obligor are the same defect in opposite directions, and the lax
        // side is the dangerous one: it sums an analyst's working figures into a group total while
        // naming and excluding a sibling for precisely that state. The authoritative path already
        // answers this way (RiskService refuses to RATE an unconfirmed spread).
        //
        // Checked AFTER financials and currency on purpose: a deal with no spread at all is both
        // unconfirmed and empty, and NO_FINANCIALS is the more specific true statement about it.
        if (!subject.spreadConfirmed()) {
            throw ApiException.conflict(("The obligor of %s has an UNCONFIRMED spread, so its figures are "
                    + "an analyst's working draft. Refused with %s — the same bucket every sibling in "
                    + "this state is excluded under. Confirm the spread (maker ≠ checker) and re-run.")
                    .formatted(reference, EXCLUDED_NO_CONFIRMED_SPREAD));
        }

        // ---- (2) group membership.
        CounterpartyGroupClient.CounterpartyDto obligor =
                counterparties.counterpartyOrNull(subject.counterpartyId());
        if (obligor == null) {
            // The obligor record itself could not be read (404 — an outage throws 502 inside the
            // client). groupId is then UNKNOWN, not null: reporting SOLO here would state "the
            // obligor is tagged to no group" on the strength of a record nobody could read. Same
            // door, same defect as the dangling-group branch below.
            throw ApiException.conflict(("Counterparty %d of %s could not be read, so whether this obligor "
                    + "is tagged to a group is UNKNOWN. Refused with %s rather than reporting %s, which "
                    + "would state a fact about the borrower on the strength of a record that was not "
                    + "there.")
                    .formatted(subject.counterpartyId(), reference, EXCLUDED_GROUP_UNREADABLE, STATUS_SOLO));
        }
        Long groupId = obligor.groupId();
        CounterpartyGroupClient.GroupExposureDto group =
                groupId == null ? null : counterparties.groupExposureOrNull(groupId);
        if (groupId != null && (group == null || group.members() == null)) {
            // A NON-NULL groupId whose group record reads 404 (or carries no members array) used to
            // fall through to SOLO and then append, unconditionally, "the obligor is tagged to no
            // group — a fact about the borrower". For this obligor that sentence is false: the tag
            // was read successfully and it is set; only the group behind it was not readable. The
            // invariant is "untagged -> SOLO (a fact); unreadable -> refuse, never a silent solo",
            // and the groupId fact is available right here rather than discarded.
            throw ApiException.conflict(("%s is tagged to group id %d, but that group %s. Refused with %s "
                    + "rather than reporting %s — a tagged obligor whose group cannot be read is not a "
                    + "solo borrower, and saying so would state the opposite of what was read.")
                    .formatted(reference, groupId,
                            group == null ? "no longer exists in counterparty-service"
                                    : "returned no member list",
                            EXCLUDED_GROUP_UNREADABLE, STATUS_SOLO));
        }

        Map<String, Double> subjectBase = projections.baseActuals(t, subject);
        List<ConsolidatedMember> included = new ArrayList<>();
        List<ExcludedMember> excluded = new ArrayList<>();
        List<Map<String, Double>> memberBases = new ArrayList<>();
        List<List<ProjectionYear>> memberGrids = new ArrayList<>();

        // The subject's own entry: the applied drivers ARE its drivers, so nothing of its analyst's
        // case is discarded and the list is empty. It is the control for the sibling lists below —
        // an empty list here and a populated one there is the shape that proves the field reads the
        // member rather than echoing a constant.
        included.add(new ConsolidatedMember(subject.counterpartyRef(), subject.counterpartyName(),
                reference, subjectCurrency, subjectBase, List.of()));
        memberBases.add(subjectBase);
        memberGrids.add(projections.compute(t, drivers, subjectBase));

        String status = STATUS_SOLO;
        if (group != null && group.members() != null) {
            status = STATUS_CONSOLIDATED;
            for (CounterpartyGroupClient.MemberDto m : group.members()) {
                if (m.reference() == null || m.reference().equals(subject.counterpartyRef())) continue;
                Included add = resolveMember(t, drivers, m, subjectCurrency);
                if (add.excluded() != null) {
                    excluded.add(add.excluded());
                } else {
                    included.add(add.member());
                    memberBases.add(add.base());
                    memberGrids.add(add.grid());
                }
            }
        }

        // ---- (3) the money / ratio split, read from each line's declared SEED (see summable).
        Set<String> rederived = new LinkedHashSet<>();
        List<String> summed = new ArrayList<>();
        for (Line l : t.lines()) {
            FormulaEvaluator.Analysis a = FormulaEvaluator.analyse(l.formula());
            if (!a.ok()) {
                // Kept in force. A re-derived line is evaluated on the aggregate, and the base-year
                // check below reads which bases a formula consumes from its identifier set — which is
                // only complete for a formula that parses. Guessing either would be guessing whether a
                // ratio is summed, so refuse and name the line.
                throw ApiException.conflict(("Projection template '%s' line '%s' does not parse (%s), so "
                        + "it can be neither evaluated on the consolidated grid nor checked for the bases "
                        + "it reads — a consolidation cannot guess that")
                        .formatted(t.templateKey(), l.key(), a.error()));
            }
            if (summable(l)) summed.add(l.key());
            else rederived.add(l.key());
        }
        if (!rederived.isEmpty() && memberGrids.size() > 1) {
            // THE KNOWN LIMIT, SAID WHERE THE FIGURE IS READ. A line with no declared money nature is
            // evaluated once on the aggregate. For a ratio that is the only right answer; for a line
            // linear in the summed lines it equals the member sum anyway; for an UNDECLARED money
            // line with a non-linear formula (a MAX floor on a fee) it is NOT the member sum, and
            // nothing in the grammar lets this method tell that line from a ratio. So every such
            // line is named here, with the one-field remedy, rather than left for a reader to
            // discover by adding up the members' screens.
            notes.add("Evaluated ONCE on the consolidated grid, not summed: " + HumanText.list(rederived) + ". None of "
                    + "these declares a canonical money seed. That is the right answer for a ratio, and "
                    + "it equals the member sum for any line linear in the summed lines; for a MONEY line "
                    + "with a non-linear formula (MAX/MIN/IF/ROUND — a floor or a cap) it is NOT the sum "
                    + "of the members' own values. If one of these is money, declare its seedFrom as the "
                    + "canonical money line it is, and it will be summed.");
        }

        // Summed as REPORTED, not rounded. ProjectionService.compute seeds prev from the raw base
        // actuals, so rounding here gave the re-derived lines a 2-dp base while the summed lines
        // came out of member grids built on the unrounded one — a grid internally mixing two
        // base-year precisions, and the cent by which "a solo consolidation reproduces the solo grid
        // byte-for-byte" stopped being byte-for-byte whenever a spread value carried sub-cent
        // precision. One base, both paths.
        // THE BASE YEAR OBEYS THE SAME SPLIT. The projected years above sum only money lines, but
        // this loop used to sum EVERY line's base actual — so a line seeded from an intensive spread
        // cell (INVENTORY_DAYS, CAPACITY_UTIL_PCT: template-derived cells origination persists) was
        // published, and read through prev_/base_, at N times its value, with the response still
        // listing it under rederivedLines. A base that is not canonical money cannot be aggregated
        // honestly across entities, and neither can anything derived from it, so when two or more
        // members carry one the consolidation refuses and names it rather than guessing. A solo
        // basis (one member) is its own value and is unaffected.
        Set<String> unaggregableBase = new LinkedHashSet<>();
        if (memberBases.size() > 1) {
            // Which bases are CONSUMED: a prev_<LINE> (year 1) or base_<LINE> (every year) reference.
            Set<String> consumed = new LinkedHashSet<>();
            for (Line l : t.lines()) {
                for (String id : FormulaEvaluator.analyse(l.formula()).identifiers()) {
                    if (id.startsWith(PREV_PREFIX)) consumed.add(id.substring(PREV_PREFIX.length()));
                    else if (id.startsWith(BASE_PREFIX)) consumed.add(id.substring(BASE_PREFIX.length()));
                }
            }
            for (Line l : t.lines()) {
                String seed = seedOf(l);
                if (CanonicalChart.isCanonicalLine(seed)) continue;
                long carrying = memberBases.stream()
                        .filter(b -> b.get(l.key()) != null && b.get(l.key()) != 0.0).count();
                if (carrying == 0) continue;
                if (consumed.contains(l.key())) {
                    throw ApiException.conflict(("%s: projection template '%s' line '%s' starts from '%s', "
                            + "which is not a canonical money line, and %d of %d member(s) report a base "
                            + "value for it that the template reads (prev_/base_) — its nature (money or "
                            + "ratio) is undeclared, so it cannot be summed across the group, and neither "
                            + "can any line derived from it")
                            .formatted(REFUSAL_UNCLASSIFIED, t.templateKey(), l.key(), seed, carrying,
                                    memberBases.size()));
                }
                unaggregableBase.add(l.key());
            }
        }
        Map<String, Double> consBase = new LinkedHashMap<>();
        for (Line l : t.lines()) {
            if (unaggregableBase.contains(l.key())) continue;   // never summed; nothing reads it
            double s = 0.0;
            for (Map<String, Double> b : memberBases) s += b.getOrDefault(l.key(), 0.0);
            consBase.put(l.key(), s);
        }
        if (!unaggregableBase.isEmpty()) {
            notes.add("Base-year value(s) for " + HumanText.list(unaggregableBase) + " are NOT published: each starts from a"
                    + " spread line outside the canonical money chart, so summing it across members would"
                    + " state a ratio at N times its value. No projected line reads these bases.");
        }

        List<ProjectionYear> years = new ArrayList<>();
        Map<String, Double> prev = new LinkedHashMap<>(consBase);
        // For a RE-DERIVED line on a multi-member basis: the members' own values added up, per year, so
        // the figure states where evaluating it once on the aggregate departs from that sum.
        boolean multiMember = memberGrids.size() > 1;
        Map<String, List<Double>> rederivedMemberSums = new LinkedHashMap<>();
        Set<String> departsFromMemberSum = new LinkedHashSet<>();
        for (int y = 1; y <= t.horizonYears(); y++) {
            Map<String, Double> vars = new LinkedHashMap<>(drivers);
            for (var e : consBase.entrySet()) vars.put("base_" + e.getKey(), e.getValue());
            for (var e : prev.entrySet()) vars.put("prev_" + e.getKey(), e.getValue());
            Map<String, Double> yv = new LinkedHashMap<>();
            for (Line l : t.lines()) {
                double v;
                if (rederived.contains(l.key())) {
                    v = round2(FormulaEvaluator.eval(l.formula(), vars));
                    if (multiMember) {
                        double ms = 0.0;
                        for (List<ProjectionYear> g : memberGrids) {
                            if (y - 1 < g.size()) ms += g.get(y - 1).values().getOrDefault(l.key(), 0.0);
                        }
                        double memberSum = round2(ms);
                        rederivedMemberSums.computeIfAbsent(l.key(), k -> new ArrayList<>()).add(memberSum);
                        if (Math.abs(memberSum - v) > 0.005) departsFromMemberSum.add(l.key());
                    }
                } else {
                    double s = 0.0;
                    for (List<ProjectionYear> g : memberGrids) {
                        if (y - 1 < g.size()) s += g.get(y - 1).values().getOrDefault(l.key(), 0.0);
                    }
                    v = round2(s);
                }
                vars.put(l.key(), v);
                yv.put(l.key(), v);
            }
            years.add(new ProjectionYear(y, yv));
            prev = yv;
        }

        if (!departsFromMemberSum.isEmpty()) {
            notes.add("Re-derived on the aggregate and NOT equal to the sum of the members' own values: "
                    + HumanText.list(departsFromMemberSum) + ". Each line states its basis in lineBasis, with "
                    + "the members' own values added up (memberSumIfMoney) beside the figure: that sum is the "
                    + "group figure only if the line is money; for a ratio it is not a figure. If one of these "
                    + "is money, the re-derived figure is not its aggregate — declare its seedFrom.");
        }
        Map<String, LineBasis> lineBasis = new LinkedHashMap<>();
        for (Line l : t.lines()) {
            List<String> reads = new ArrayList<>(new java.util.TreeSet<>(
                    FormulaEvaluator.analyse(l.formula()).identifiers()));
            reads.removeIf(drivers::containsKey);
            String seed = seedOf(l);
            if (rederived.contains(l.key())) {
                List<Double> sums = multiMember ? rederivedMemberSums.getOrDefault(l.key(), List.of()) : null;
                Boolean departs = multiMember ? departsFromMemberSum.contains(l.key()) : null;
                lineBasis.put(l.key(), new LineBasis("REDERIVED_ON_AGGREGATE", seed, l.formula(),
                        reads, sums, departs,
                        !multiMember ? "Evaluated with its own formula on a single member's grid."
                                : Boolean.TRUE.equals(departs)
                                ? "Evaluated once on the consolidated grid (no money seed declared; '" + seed
                                        + "' is not a canonical money line). It departs from the members' own values "
                                        + "added up — the group figure only if this line is money."
                                : "Evaluated once on the consolidated grid (no money seed declared; '" + seed
                                        + "' is not a canonical money line). It equals the members' own values added "
                                        + "up in every year."));
            } else {
                lineBasis.put(l.key(), new LineBasis("SUMMED", seed, l.formula(), reads, null, null,
                        "The sum of the members' own projected values: its seed '" + seed
                                + "' is a canonical money line."));
            }
        }

        if (STATUS_SOLO.equals(status)) {
            notes.add("The obligor's counterparty record was READ and carries no groupId, so this is a "
                    + "SOLO basis — a fact about the borrower, not a failure. (An unreadable "
                    + "counterparty record, or a groupId whose group cannot be read, refuses with "
                    + EXCLUDED_GROUP_UNREADABLE + " instead: this sentence is only ever printed about a "
                    + "membership that was actually established.) A solo consolidation reproduces the "
                    + "solo grid exactly, which is the proof this path adds no second implementation of "
                    + "the figure path.");
        }

        Rating rating = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
        // ATTRIBUTION: aggregation and re-derivation over upstream reads. No model is called
        // anywhere in this method, so the trail records SYSTEM/engine with modelCall false.
        audit.engine("PROJECTION_CONSOLIDATED", "Application", reference,
                ("Consolidated projection for %s on a %s basis: %d member(s) included, %d excluded, "
                        + "currency %s — deterministic, no model call")
                        .formatted(reference, status, included.size(), excluded.size(), subjectCurrency),
                Map.of("engine", "projection-consolidation", "modelCall", false, "status", status,
                        "consolidationBasis", CONSOLIDATION_BASIS, "intercompanyEliminated", false,
                        "includedCount", included.size(), "excludedCount", excluded.size(),
                        "currency", subjectCurrency, "driverBasis", DRIVER_BASIS_OBLIGOR,
                        "rederivedLines", rederived.size()));

        return new ConsolidatedView(reference, status, CONSOLIDATION_BASIS, false, true,
                group == null ? null : (group.group() == null ? null : group.group().reference()),
                group == null ? null : (group.group() == null ? null : group.group().name()),
                subjectCurrency, t.templateKey(), t.version(), t.horizonYears(),
                DRIVER_BASIS_OBLIGOR, new LinkedHashMap<>(drivers),
                included.size(), excluded.size(), included, excluded,
                summed, new ArrayList<>(rederived), consBase, years,
                rating == null ? null : rating.getFinalGrade(), true, notes, lineBasis);
    }

    // ---- the money / ratio split ------------------------------------------------------------

    /** Prior-projected-year reference prefix in the projection grammar. */
    private static final String PREV_PREFIX = "prev_";
    /** Base-year-actual reference prefix in the projection grammar. */
    private static final String BASE_PREFIX = "base_";

    /**
     * Whether a line is SUMMED across members: exactly when its declared SEED — {@code seedFrom},
     * else its own key ({@link #seedOf}) — is a canonical-chart line. Every canonical line is a
     * quantity of money, so the seed is the line's declaration of NATURE, and nature is the only
     * thing that decides how a figure aggregates.
     *
     * <h4>Why the seed and not the formula</h4>
     * <p>For an extensive (money) line, the aggregate of the per-entity values IS the group figure —
     * by definition of an un-eliminated aggregation, whatever the formula looks like. Re-deriving a
     * money line on the aggregate is right only when the formula happens to be linear in what it
     * reads. This method used to decide by shape instead ("references another line, in any of the
     * three reference forms, therefore re-derive"), which was correct for ratios and WRONG for every
     * non-linear money formula, in the non-conservative direction:</p>
     * <ul>
     *   <li>{@code INTEREST = MAX(prev_DEBT * interest_rate, min_interest)} seeded from
     *       {@code INTEREST_EXPENSE}. Members at prev_DEBT 10 / 5 / 2.5, rate 0.09, floor 1.0: each
     *       member pays its floor or more, so the group pays 1.0 + 1.0 + 1.0 = 3.0. Re-derived on the
     *       aggregate it is MAX(1.575, 1.0) = 1.575 — interest understated, debt service understated,
     *       DSCR OVERSTATED. Now SUMMED.</li>
     *   <li>{@code TAX = (EBITDA - INTEREST) * tax_rate} (key {@code TAX}, a canonical line). Each
     *       entity pays its own tax; re-deriving it on the aggregate is group relief, which
     *       {@link #CONSOLIDATION_BASIS} says this aggregation does not perform. SUMMED.</li>
     *   <li>{@code REVENUE = prev_REVENUE * (1 + revenue_growth)} — a self-recurrence seeded from a
     *       canonical line. SUMMED, as it always was.</li>
     * </ul>
     *
     * <h4>What is re-derived</h4>
     * <p>Every line whose seed is NOT canonical: it has no declared money nature, and the only safe
     * aggregation for an undeclared figure is to evaluate it once on the consolidated grid, because
     * summing a ratio is a credit-consequential fabrication (three members at DSCR 1.5 are not
     * DSCR 4.5). That covers each shape a ratio can be authored in — {@code DSCR = CFO / DEBT_SERVICE},
     * {@code LAGGED_DSCR = prev_CFO / prev_DEBT_SERVICE} (the form config's authoring gate
     * recommends), {@code MARGIN = base_EBITDA / base_REVENUE}, a driver-valued
     * {@code EBITDA_MARGIN = ebitda_margin}, and a self-referencing ratio
     * ({@code DSCR = prev_DSCR * 1.02}, or {@code CAPACITY_UTIL_PCT = prev_CAPACITY_UTIL_PCT} seeded
     * from an intensive spread cell) that a shape test could never tell from a money recurrence.</p>
     *
     * <h4>The limit, which is disclosed rather than hidden</h4>
     * <p>An UNDECLARED money line with a non-linear formula — a fee with a floor authored without a
     * {@code seedFrom} — is still evaluated once on the aggregate, and that is not its member sum.
     * The grammar gives this method nothing that tells such a line from a ratio, so it does not
     * guess: {@code consolidated} names every re-derived line in {@code methodologyNotes}, with the
     * remedy (declare the canonical money seed).</p>
     *
     * <p>A literal-only or driver-only line follows its seed like every other: {@code CAPEX = 5000000}
     * is a per-entity money amount and sums to N times it, exactly as the members' own grids say;
     * {@code FEES_PCT = 0.01} is undeclared and is reported once.</p>
     */
    private static boolean summable(Line l) {
        return CanonicalChart.isCanonicalLine(seedOf(l));
    }

    /**
     * The spread line a template line starts from: its {@code seedFrom}, else its own key. Read by
     * BOTH halves of the consolidation — the year-loop split ({@link #summable}) and the base-year
     * aggregation — so the base year and the projected years can never classify one line two ways.
     */
    private static String seedOf(Line l) {
        return l.seedFrom() == null || l.seedFrom().isBlank() ? l.key() : l.seedFrom();
    }

    /** Either an included member (with its base + grid) or the bucket it was excluded under. */
    private record Included(ConsolidatedMember member, Map<String, Double> base,
                            List<ProjectionYear> grid, ExcludedMember excluded) {
    }

    private Included resolveMember(Template t, Map<String, Double> drivers,
                                   CounterpartyGroupClient.MemberDto m, String subjectCurrency) {
        List<OriginationClient.ApplicationRefDto> apps =
                origination.applicationsForCounterparty(m.reference());
        if (apps.isEmpty()) {
            return excludedAs(m, EXCLUDED_NO_APPLICATION, "no application in origination-service");
        }
        OriginationClient.ApplicationRefDto pick = null;
        for (OriginationClient.ApplicationRefDto a : apps) {
            if (a.spreadConfirmed()) {
                pick = a;
                break;
            }
        }
        if (pick == null) {
            return excludedAs(m, EXCLUDED_NO_CONFIRMED_SPREAD,
                    apps.size() + " application(s), none with a confirmed spread");
        }
        CreditInputsDto ci = origination.creditInputsOrNull(pick.reference());
        if (ci == null) {
            return excludedAs(m, EXCLUDED_NO_APPLICATION,
                    "application " + pick.reference() + " is no longer readable");
        }
        if (ci.latestFinancials() == null || ci.latestFinancials().isEmpty()) {
            return excludedAs(m, EXCLUDED_NO_FINANCIALS,
                    "application " + pick.reference() + " carries no spread financials");
        }
        String currency = figureCurrency(pick.reference());
        if (currency == null || currency.isBlank()) {
            return excludedAs(m, EXCLUDED_CURRENCY_UNSTATED,
                    "application " + pick.reference() + " states no currency on its latest period");
        }
        if (!currency.equalsIgnoreCase(subjectCurrency)) {
            return excludedAs(m, EXCLUDED_CURRENCY_MISMATCH,
                    "reports in " + currency + "; the obligor reports in " + subjectCurrency);
        }
        Map<String, Double> base = projections.baseActuals(t, ci);
        // WHOSE ASSUMPTIONS. Every member is projected on the ONE driver set `consolidated` resolved
        // (the obligor's effective drivers), because the re-derived lines have to be evaluated
        // against a single set — a consolidated DSCR computed from three different interest rates is
        // not a figure. That is a defensible choice and an indefensible silence: this member's own
        // analyst may have overridden a driver on their own projection screen, and projecting them on
        // the obligor's assumptions discards that case. So the difference is READ and NAMED rather
        // than left for a reader to discover by comparing two screens. It is the same reasoning the
        // scenario path applies to deltas ("a scenario must flex what the analyst actually assumed").
        Map<String, Double> memberOwn = projections.effectiveDriversFor(t, pick.reference());
        List<String> notApplied = new ArrayList<>();
        for (var e : memberOwn.entrySet()) {
            Double applied = drivers.get(e.getKey());
            if (applied == null || !applied.equals(e.getValue())) notApplied.add(e.getKey());
        }
        return new Included(new ConsolidatedMember(m.reference(), m.name(), pick.reference(), currency,
                base, List.copyOf(notApplied)),
                base, projections.compute(t, drivers, base), null);
    }

    private static Included excludedAs(CounterpartyGroupClient.MemberDto m, String reason, String detail) {
        return new Included(null, null, null, new ExcludedMember(m.reference(), m.name(), reason, detail));
    }

    /**
     * The currency a deal's FIGURES are stated in — the latest spread period's own currency, which
     * is exactly what {@code CreditInputs.latestFinancials()} is denominated in. Deliberately not
     * the facility currency: a deal can be priced in one currency and spread in another, and
     * comparing facility currencies would let two differently-denominated statement sets be summed.
     */
    private String figureCurrency(String applicationReference) {
        OriginationClient.SpreadAnalysisDto a = origination.spreadAnalysis(applicationReference);
        if (a.periods() == null || a.periods().isEmpty()) return null;
        String c = a.periods().get(0).currency();
        return c == null ? null : c.trim();
    }

    private static double round2(double v) {
        return ProjectionService.round2(v);
    }
}
