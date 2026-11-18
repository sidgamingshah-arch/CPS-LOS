package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.taxonomy.CanonicalChart;
import com.helix.common.web.ApiException;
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

    // ---- consolidation vocabulary ----------------------------------------------------------
    public static final String CONSOLIDATION_BASIS = "UN_ELIMINATED_AGGREGATION";
    public static final String STATUS_SOLO = "SOLO";
    public static final String STATUS_CONSOLIDATED = "CONSOLIDATED";
    public static final String EXCLUDED_NO_APPLICATION = "NO_APPLICATION";
    public static final String EXCLUDED_NO_CONFIRMED_SPREAD = "NO_CONFIRMED_SPREAD";
    public static final String EXCLUDED_NO_FINANCIALS = "NO_FINANCIALS";
    public static final String EXCLUDED_CURRENCY_UNSTATED = "CURRENCY_UNSTATED";
    public static final String EXCLUDED_CURRENCY_MISMATCH = "CURRENCY_MISMATCH";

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
                    .formatted(source, t.templateKey(), codes, REQUIRED_SCENARIOS, missing));
        }

        for (Scenario s : scenarios) {
            for (var e : s.deltas().entrySet()) {
                if (!declaredDrivers.contains(e.getKey())) {
                    // A delta on an undeclared driver is silently a no-op otherwise: the flex lands
                    // in the variable map, no line reads it, and the scenario reports a grid
                    // identical to the base while claiming to have stressed something.
                    throw ApiException.conflict(("Scenario '%s' in %s flexes '%s', which template '%s' does "
                            + "not declare as a driver (declared: %s) — the flex would silently do nothing")
                            .formatted(s.code(), source, e.getKey(), t.templateKey(), declaredDrivers));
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
     *       every period of the window, and any line whose flow/stock nature is undeclared.</li>
     * </ul>
     *
     * <p>Balance-sheet STOCKS are quoted as-at the latest period: a closing balance has no
     * twelve-month sum, and pro-rating one would invent a figure. {@code flowLines} is {@code null}
     * — never {@code {}} — when nothing can be stated, because an empty object reads as "the TTM is
     * zero" and null reads as "there is no TTM".</p>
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
                "Advisory: the authoritative rating / capital / pricing are not read into or moved by this "
                        + "window."));

        if (covered < 12) {
            String detail = shortfallDetail != null ? shortfallDetail
                    : "the spread covers " + covered + " month(s) across " + all.size() + " period(s)";
            return refusedTtm(reference, TTM_INCOMPLETE_WINDOW, null, covered,
                    windowViewOf(window, monthsUsedPerPeriod),
                    List.of(new TtmRefusal("(all)", TTM_INCOMPLETE_WINDOW, detail)), notes);
        }

        // ---- one currency, or nothing.
        String currency = null;
        for (OriginationClient.SpreadPeriodDto p : window) {
            String c = p.currency() == null ? "" : p.currency().trim();
            if (c.isEmpty()) {
                return refusedTtm(reference, TTM_MIXED_CURRENCY, null, covered,
                        windowViewOf(window, monthsUsedPerPeriod),
                        List.of(new TtmRefusal("(all)", TTM_MIXED_CURRENCY,
                                "period '" + p.label() + "' states no currency")), notes);
            }
            if (currency == null) {
                currency = c;
            } else if (!currency.equalsIgnoreCase(c)) {
                return refusedTtm(reference, TTM_MIXED_CURRENCY, null, covered,
                        windowViewOf(window, monthsUsedPerPeriod),
                        List.of(new TtmRefusal("(all)", TTM_MIXED_CURRENCY,
                                "window mixes " + currency + " and " + c
                                        + " — a trailing sum across currencies is not a figure")), notes);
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
                if (v != null) stocks.put(key, round2(v));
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
            return refusedTtm(reference, TTM_NO_FULL_COVERAGE_LINES, currency, covered,
                    windowViewOf(window, monthsUsedPerPeriod), refusals, notes);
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
                windowViewOf(window, monthsUsedPerPeriod), flows, stocks, latest.label(),
                refusals, notes);
    }

    private TtmView refusedTtm(String reference, String status, String currency, int covered,
                               List<TtmPeriod> window, List<TtmRefusal> refusals, List<String> notes) {
        // ATTRIBUTION: a refusal is still a deterministic outcome of this engine — SYSTEM/engine,
        // modelCall false. It is audited so a reader can see the window was attempted and declined,
        // which is the point of naming the bucket rather than returning an empty grid.
        audit.engine("PROJECTION_TTM_REFUSED", "Application", reference,
                "Rolling TTM for %s refused: %s (%d month(s) covered) — deterministic, no model call"
                        .formatted(reference, status, covered),
                Map.of("engine", "projection-ttm", "modelCall", false, "status", status,
                        "monthsCovered", covered));
        // flowLines is NULL, never {}. An empty object reads as "the trailing figure is zero".
        return new TtmView(reference, status, false, true, currency, covered, window,
                null, Map.of(), null, refusals, notes);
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
     * and is a 502 (see {@link CounterpartyGroupClient}): never a silent solo.</p>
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
                "Money lines are summed; a line whose formula references another line of the same "
                        + "projected year is RE-DERIVED from the consolidated grid, because summing a ratio "
                        + "is meaningless. Which is which is read from each formula's own identifier set.",
                "Base-year values are the members' reported actuals, summed as reported.",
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

        // ---- (2) group membership.
        CounterpartyGroupClient.CounterpartyDto obligor =
                counterparties.counterpartyOrNull(subject.counterpartyId());
        Long groupId = obligor == null ? null : obligor.groupId();
        CounterpartyGroupClient.GroupExposureDto group =
                groupId == null ? null : counterparties.groupExposureOrNull(groupId);

        Map<String, Double> subjectBase = projections.baseActuals(t, subject);
        List<ConsolidatedMember> included = new ArrayList<>();
        List<ExcludedMember> excluded = new ArrayList<>();
        List<Map<String, Double>> memberBases = new ArrayList<>();
        List<List<ProjectionYear>> memberGrids = new ArrayList<>();

        included.add(new ConsolidatedMember(subject.counterpartyRef(), subject.counterpartyName(),
                reference, subjectCurrency, subjectBase));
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

        // ---- (3) the money / ratio split, read from each formula's own identifier set.
        Set<String> lineKeys = new LinkedHashSet<>();
        for (Line l : t.lines()) lineKeys.add(l.key());
        Set<String> rederived = new LinkedHashSet<>();
        List<String> summed = new ArrayList<>();
        for (Line l : t.lines()) {
            FormulaEvaluator.Analysis a = FormulaEvaluator.analyse(l.formula());
            if (!a.ok()) {
                // The identifier set is only complete for a formula that parses. Guessing the split
                // would be guessing whether to sum a ratio, so refuse and name the line.
                throw ApiException.conflict(("Projection template '%s' line '%s' does not parse (%s), so "
                        + "whether it is a money line or a derived ratio cannot be read from its own "
                        + "identifiers — a consolidation cannot guess that")
                        .formatted(t.templateKey(), l.key(), a.error()));
            }
            Set<String> intra = new LinkedHashSet<>(a.identifiers());
            intra.retainAll(lineKeys);
            if (intra.isEmpty()) summed.add(l.key());
            else rederived.add(l.key());
        }

        Map<String, Double> consBase = new LinkedHashMap<>();
        for (Line l : t.lines()) {
            double s = 0.0;
            for (Map<String, Double> b : memberBases) s += b.getOrDefault(l.key(), 0.0);
            consBase.put(l.key(), round2(s));
        }

        List<ProjectionYear> years = new ArrayList<>();
        Map<String, Double> prev = new LinkedHashMap<>(consBase);
        for (int y = 1; y <= t.horizonYears(); y++) {
            Map<String, Double> vars = new LinkedHashMap<>(drivers);
            for (var e : consBase.entrySet()) vars.put("base_" + e.getKey(), e.getValue());
            for (var e : prev.entrySet()) vars.put("prev_" + e.getKey(), e.getValue());
            Map<String, Double> yv = new LinkedHashMap<>();
            for (Line l : t.lines()) {
                double v;
                if (rederived.contains(l.key())) {
                    v = round2(FormulaEvaluator.eval(l.formula(), vars));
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

        if (STATUS_SOLO.equals(status)) {
            notes.add("The obligor is tagged to no group, so this is a SOLO basis — a fact about the "
                    + "borrower, not a failure. A solo consolidation reproduces the solo grid exactly, "
                    + "which is the proof this path adds no second implementation of the figure path.");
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
                        "currency", subjectCurrency));

        return new ConsolidatedView(reference, status, CONSOLIDATION_BASIS, false, true,
                group == null ? null : (group.group() == null ? null : group.group().reference()),
                group == null ? null : (group.group() == null ? null : group.group().name()),
                subjectCurrency, t.templateKey(), t.version(), t.horizonYears(),
                included.size(), excluded.size(), included, excluded,
                summed, new ArrayList<>(rederived), consBase, years,
                rating == null ? null : rating.getFinalGrade(), true, notes);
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
        return new Included(new ConsolidatedMember(m.reference(), m.name(), pick.reference(), currency, base),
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
