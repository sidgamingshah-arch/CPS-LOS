package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.RarocSourceClient;
import com.helix.portfolio.client.RarocSourceClient.FacilityQuote;
import com.helix.portfolio.client.RarocSourceClient.LedgerPosition;
import com.helix.portfolio.client.RarocSourceClient.RiskQuote;
import com.helix.portfolio.dto.RarocRollupDtos.DealQuoted;
import com.helix.portfolio.dto.RarocRollupDtos.ExcludedBucket;
import com.helix.portfolio.dto.RarocRollupDtos.ExistingFigures;
import com.helix.portfolio.dto.RarocRollupDtos.GradeBand;
import com.helix.portfolio.dto.RarocRollupDtos.LevelSummary;
import com.helix.portfolio.dto.RarocRollupDtos.OfRecordFigures;
import com.helix.portfolio.dto.RarocRollupDtos.ProjectedFigures;
import com.helix.portfolio.dto.RarocRollupDtos.QuotedSource;
import com.helix.portfolio.dto.RarocRollupDtos.RarocRollup;
import com.helix.portfolio.dto.RarocRollupDtos.RollupNode;
import com.helix.portfolio.dto.RarocRollupDtos.VarianceView;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.entity.RarocTracking;
import com.helix.portfolio.repo.ExposureRecordRepository;
import com.helix.portfolio.repo.RarocTrackingRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

import static com.helix.portfolio.dto.RarocRollupDtos.BASIS_CAPITAL_WEIGHTED;
import static com.helix.portfolio.dto.RarocRollupDtos.BASIS_EAD_WEIGHTED;
import static com.helix.portfolio.dto.RarocRollupDtos.BASIS_NO_WEIGHT;
import static com.helix.portfolio.dto.RarocRollupDtos.BASIS_QUOTED;
import static com.helix.portfolio.dto.RarocRollupDtos.LEVELS;
import static com.helix.portfolio.dto.RarocRollupDtos.LEVEL_CIF;
import static com.helix.portfolio.dto.RarocRollupDtos.LEVEL_FACILITY;
import static com.helix.portfolio.dto.RarocRollupDtos.LEVEL_GROUP;
import static com.helix.portfolio.dto.RarocRollupDtos.LEVEL_TRANSACTION;
import static com.helix.portfolio.dto.RarocRollupDtos.OUTPUT_DETAILED;
import static com.helix.portfolio.dto.RarocRollupDtos.OUTPUT_SUMMARY;

/**
 * Deterministic RAROC roll-up across the four levels of the credit ladder —
 * {@code FACILITY → TRANSACTION → CIF → GROUP} — with a DETAILED (per-node) and a SUMMARY
 * (per-level) output and projected vs existing side by side at every level.
 *
 * <p><b>It quotes; it never recomputes.</b> This service contains no RAROC formula, no capital
 * formula and no rate formula. Every figure is either quoted verbatim from the system of record that
 * owns it, or plain arithmetic over those quoted numbers. Three families, and the difference between
 * the first two is load-bearing (see {@code RarocRollupDtos} for the full statement):</p>
 * <ul>
 *   <li><b>granular</b> ({@code projected}) — risk-service's published
 *       {@code PricingResult.detail.perFacility} rows as facility leaves. Deterministic, additive
 *       DETAIL; risk-service states its sum need not equal the deal aggregate, so this family is
 *       explicitly flagged {@code authoritative=false}.</li>
 *   <li><b>of record</b> ({@code ofRecord}) — the deal's authoritative {@code PricingResult} +
 *       {@code CapitalResult}, quoted verbatim and summed from TRANSACTION upward. This is the
 *       figure to quote at TRANSACTION level and above, and it is null at FACILITY level because the
 *       book holds no per-facility split of it. Nothing is pro-rated down.</li>
 *   <li><b>existing</b> ({@code existing}) — this book's exposure rows + RAROC tracking register,
 *       and limit-service's utilisation ledger.</li>
 * </ul>
 *
 * <p><b>Additive measures sum EXACTLY.</b> Every parent's nominal / EAD / RWA / expected-loss /
 * capital-charge is the exact sum of its children, so the level totals are identical at all four
 * levels. The RATIOS cannot be summed, so they are stated weighted means of the quoted child ratios —
 * RAROC and hurdle weighted on capital charge, the recommended rate weighted on EAD — with the
 * weighting named in the payload ({@code rarocBasis} / {@code rateBasis}). A weighted mean of
 * weighted means with those same weights is exactly the flat weighted mean over the leaves, so the
 * ladder is consistent by construction. Every division is guarded; a node with no weight anywhere
 * beneath it reports {@code NO_WEIGHT} rather than a fabricated zero-denominator ratio.</p>
 *
 * <p><b>What could not be placed is labelled, not dropped.</b> A deal with nothing rated, no pricing
 * result, no capital result, no per-facility breakdown or no booked exposure is out of the ladder and
 * counted in its own {@code ROLLUP}-scope bucket — and it still counts in {@code scannedTransactions},
 * so the reconciliation identity {@code scannedTransactions == rolledTransactions + Σ ROLLUP-scope
 * excluded.count} always holds. A facility with no usable limit node, a deal whose tracked actual
 * RAROC has no weight to carry it, and a grade off the AAA..D ladder are IN the ladder but missing one
 * side, and get their own narrower-scope buckets.</p>
 *
 * <p>Read-only over the book: no exposure, rating, capital, pricing or tracking row is
 * read-modify-written. The only persistence is the append-only {@code RAROC_ROLLUP_COMPUTED} audit
 * event — deterministic, so {@code audit.engine}, never {@code audit.ai}. Deliberately NOT
 * {@code @Transactional}: the build reads two upstream services over HTTP, and holding this service's
 * single SQLite connection open across those calls is the documented deadlock footgun.</p>
 */
@Service
public class RarocRollupService {

    /** Machine-readable semantics tag. */
    public static final String BASIS = "QUOTED_GRANULAR_OF_RECORD_VS_EXISTING";

    /** Which figure family a reader should quote as the figure of record. */
    public static final String AUTHORITATIVE_FAMILY = "ofRecord";

    // ---- excluded-bucket reason codes (stable, assertable) ----
    public static final String NO_BOOKED_EXPOSURE = "NO_BOOKED_EXPOSURE";
    public static final String NO_RISK_RESULT = "NO_RISK_RESULT";
    public static final String NO_PRICING_RESULT = "NO_PRICING_RESULT";
    public static final String NO_CAPITAL_RESULT = "NO_CAPITAL_RESULT";
    public static final String NO_FACILITY_DETAIL = "NO_FACILITY_DETAIL";
    public static final String NO_LIMIT_NODE = "NO_LIMIT_NODE";
    public static final String LEDGER_NOT_IN_BASE_CURRENCY = "LEDGER_NOT_IN_BASE_CURRENCY";
    /** In the ladder, ledger position quoted, but its headroom is zero because the line is not ACTIVE. */
    public static final String LEDGER_NODE_NOT_ACTIVE = "LEDGER_NODE_NOT_ACTIVE";
    public static final String NO_TRACKED_ACTUAL = "NO_TRACKED_ACTUAL";
    public static final String ACTUAL_RAROC_NO_WEIGHT = "ACTUAL_RAROC_NO_WEIGHT";
    public static final String OFF_LADDER_GRADE = "OFF_LADDER_GRADE";

    // ---- excluded-bucket scopes ----
    private static final String SCOPE_ROLLUP = "ROLLUP";
    private static final String SCOPE_UTILISATION = "EXISTING_UTILISATION";
    private static final String SCOPE_ACTUAL = "EXISTING_ACTUAL_RAROC";
    private static final String SCOPE_BAND = "GRADE_BAND";

    private static final String POPULATION =
            "Booked exposures (one upserted row per deal) in scope, each expanded into the "
                    + "per-facility pricing breakdown risk-service published for it. A deal scope that "
                    + "names an unbooked deal is scanned and reported in the NO_BOOKED_EXPOSURE bucket; a "
                    + "CIF / group scope can only see deals the book has booked.";

    private static final String NOTE =
            "Quoted, never recomputed. THREE families: `ofRecord` is the AUTHORITATIVE aggregate — the "
                    + "deal's own PricingResult + CapitalResult quoted verbatim and summed from TRANSACTION "
                    + "upward, and the figure to quote; `projected` is risk-service's GRANULAR additive "
                    + "per-facility detail (deterministic, but risk-service states its sum need not equal "
                    + "the aggregate, so it is flagged authoritative=false and reconciled against ofRecord "
                    + "via the *DeltaVsGranular fields); `existing` is this book's ExposureRecord + "
                    + "RarocTracking rows and limit-service's utilisation ledger. Additive measures are "
                    + "EXACT sums, so the level totals are identical at all four levels. Ratios are stated "
                    + "weighted means of the quoted child ratios (RAROC + hurdle on capital charge, rate on "
                    + "EAD) — a mean, not a re-derivation. The of-record aggregate and the booked "
                    + "EAD/RWA/capital and tracked actual RAROC are held at TRANSACTION granularity and are "
                    + "null on a FACILITY node: nothing is pro-rated down a level its source of record does "
                    + "not hold it at.";

    private static final String PROJECTED_NOTE =
            "GRANULAR per-facility detail from risk-service's PricingResult.detail.perFacility — "
                    + "deterministic, but NOT the aggregate of record: risk-service documents that the sum "
                    + "of the per-facility prices need not equal the deal aggregate, which is priced on the "
                    + "requested EAD and the capital RWA of record. Quote `ofRecord` for the figure of "
                    + "record; read this family for the facility-level build-up.";

    private static final String OF_RECORD_NOTE =
            "The AUTHORITATIVE aggregate: each deal's own PricingResult + CapitalResult quoted verbatim, "
                    + "summed exactly from TRANSACTION upward. The *DeltaVsGranular fields reconcile it "
                    + "against the per-facility build-up and are EXPECTED to be non-zero.";

    private static final String GRANULARITY_FACILITY =
            "Sanctioned / utilised / available are facility-granular (limit ledger). Booked EAD, RWA, "
                    + "capital required and the tracked actual RAROC are held one row per DEAL and are "
                    + "therefore null here — not attributed down to the facility.";
    private static final String GRANULARITY_TRANSACTION =
            "Sanctioned / utilised / available are the exact sum of the facility ledger positions. "
                    + "Booked EAD, RWA, capital required and the tracked actual RAROC are quoted at their "
                    + "own TRANSACTION granularity.";

    private static final String VARIANCE_NOTE =
            "Deltas are taken against the AUTHORITATIVE of-record aggregate, not the granular "
                    + "per-facility build-up. eadDelta = booked EAD - of-record EAD. rwaDelta = booked RWA - "
                    + "of-record RWA. capitalDelta = booked capitalRequired - of-record capitalRequired "
                    + "(same definition on both sides). rarocDelta = tracked actual - of-record RAROC. "
                    + "utilisationRate = utilised / sanctioned; drawdownRate = utilised / the granular "
                    + "EAD OF THE COVERED FACILITIES (same population on both sides, so a partly-covered "
                    + "deal is not reported at half its real drawdown). Every division is guarded.";

    private final ExposureRecordRepository exposures;
    private final RarocTrackingRepository tracking;
    private final RarocSourceClient sources;
    private final AuditService audit;
    /**
     * Hard cap on the transactions one roll-up will fan out over. Each in-scope deal costs two
     * upstream HTTP reads, so an unbounded whole-book roll-up on a large book would issue hundreds of
     * serialised calls against pool-size-1 services. Exceeding the cap is a 400 that names it and
     * asks for a narrower scope — a bounded refusal beats an unbounded stall.
     */
    private final int maxTransactions;

    public RarocRollupService(ExposureRecordRepository exposures, RarocTrackingRepository tracking,
                             RarocSourceClient sources, AuditService audit,
                             @Value("${helix.raroc-rollup.max-transactions:500}") int maxTransactions) {
        this.exposures = exposures;
        this.tracking = tracking;
        this.sources = sources;
        this.audit = audit;
        this.maxTransactions = maxTransactions;
    }

    /**
     * Build the roll-up. All three scope filters are optional exact matches (case-insensitive) and
     * narrow the population cumulatively; omitting them all rolls up the whole booked book.
     *
     * @param output {@code DETAILED} (default) emits the GROUP-rooted node tree; {@code SUMMARY}
     *               emits the per-level totals only
     * @param actor  the NAMED caller the controller already required — recorded verbatim in the
     *               audit detail, never defaulted here
     */
    public RarocRollup rollup(String groupRef, String counterpartyRef, String reference,
                              String output, String actor) {
        String out = normaliseOutput(output);

        // ---------------------------------------------------------- 1. scope the population
        List<ExposureRecord> scope = new ArrayList<>();
        // Whether a NAMED deal reference exists in the book at all, independently of the other
        // filters. Recorded during the same pass with the SAME case-insensitive comparison the filter
        // uses — a second, case-SENSITIVE repository lookup would answer "not booked" for
        // `?reference=app-1` and reintroduce exactly the false statement the flag exists to prevent.
        boolean named = !isBlank(reference);
        boolean namedDealIsBooked = false;
        for (ExposureRecord e : exposures.findAll()) {
            if (!matches(reference, e.getApplicationReference())) continue;
            if (named) namedDealIsBooked = true;
            if (!matches(counterpartyRef, e.getCounterpartyRef())) continue;
            if (!matches(groupRef, groupKey(e))) continue;
            scope.add(e);
        }
        scope.sort(Comparator.comparing(ExposureRecord::getApplicationReference));
        if (scope.size() > maxTransactions) {
            throw ApiException.badRequest(
                    ("This scope covers %d booked deals, over the %d-deal roll-up cap. Each deal costs "
                            + "two upstream reads, so an unbounded fan-out would stall rather than answer — "
                            + "narrow the scope with groupRef, counterpartyRef or reference.")
                            .formatted(scope.size(), maxTransactions));
        }

        List<Bucket> buckets = new ArrayList<>();
        int scanned = 0;
        double scannedBookedEad = 0.0;
        if (named && !namedDealIsBooked) {
            // An explicitly named deal the book has not booked: a labelled bucket, not a 404 — the
            // caller asked "what does this deal roll up to", and "nothing is booked" is the answer.
            // It IS counted as scanned: the caller named one transaction, so the reconciliation
            // identity (scanned == rolled + excluded) must account for it or the response would
            // contradict its own documented invariant.
            //
            // The condition is "the deal is not in the book", NOT "the scope came back empty". The
            // scope is the INTERSECTION of all three filters, so
            // `?reference=APP-1&counterpartyRef=<someone else>` empties it too — and reporting a
            // perfectly well-booked APP-1 as NO_BOOKED_EXPOSURE there would be a false statement
            // about the exposure book. A non-intersecting filter combination is a legitimately empty
            // answer: nothing scanned, nothing excluded.
            scanned++;
            buckets.add(new Bucket(NO_BOOKED_EXPOSURE, 1, 0.0));
        }

        // -------------------------------------------- 2. fetch phase (HTTP; no transaction held)
        // Every upstream read happens here, BEFORE anything is persisted, so no read-write
        // transaction is ever open across an HTTP call (Hikari pool size 1 — that is a deadlock).
        List<Loaded> loaded = new ArrayList<>();
        for (ExposureRecord e : scope) {
            scanned++;
            scannedBookedEad += e.getEad();
            String ref = e.getApplicationReference();

            RiskQuote rq = sources.riskQuote(ref);          // 502 on an outage; null only on a 404
            if (rq == null || rq.empty()) {
                buckets.add(new Bucket(NO_RISK_RESULT, 1, e.getEad()));
                continue;
            }
            if (rq.pricing() == null) {
                buckets.add(new Bucket(NO_PRICING_RESULT, 1, e.getEad()));
                continue;
            }
            if (rq.capital() == null) {
                buckets.add(new Bucket(NO_CAPITAL_RESULT, 1, e.getEad()));
                continue;
            }
            List<FacilityQuote> facs = sources.perFacility(rq.pricing());
            if (facs.isEmpty()) {
                // Priced on the headline requested amount only. The ladder is built from facility
                // leaves, so this deal cannot be laddered — counted, never silently absorbed.
                buckets.add(new Bucket(NO_FACILITY_DETAIL, 1, e.getEad()));
                continue;
            }
            Map<String, LedgerPosition> ledger = sources.ledgerByFacility(ref);   // 502 on an outage
            RarocTracking actual = tracking
                    .findFirstByApplicationReferenceAndOriginationFalseOrderByComputedAtDesc(ref)
                    .orElse(null);
            loaded.add(new Loaded(e, rq, facs, ledger, actual));
        }

        // ------------------------------------------------------------- 3. build the ladder
        // Deterministic grouping: TreeMap keys so the tree is stable run to run before the
        // exposure-descending sort is applied.
        Map<String, Map<String, List<Loaded>>> byGroupThenCif = new TreeMap<>();
        for (Loaded l : loaded) {
            byGroupThenCif
                    .computeIfAbsent(groupKey(l.exposure()), k -> new TreeMap<>())
                    .computeIfAbsent(l.exposure().getCounterpartyRef(), k -> new ArrayList<>())
                    .add(l);
        }

        List<RollupNode> groups = new ArrayList<>();
        List<RollupNode> cifs = new ArrayList<>();
        List<RollupNode> transactions = new ArrayList<>();
        List<RollupNode> facilities = new ArrayList<>();

        // Per-level RAW accumulators. The level totals are built from the unrounded node
        // accumulators, NOT by re-adding the rounded node figures: rounding first would let the four
        // level totals disagree by a cent or two (Σ round(x) != round(Σ x)) and the roll-up's own
        // reconciliation identity — every level totals to the same figure — is the thing this surface
        // promises. Rounding happens once, at emission.
        Acc facilityLevel = new Acc();
        Acc transactionLevel = new Acc();
        Acc cifLevel = new Acc();
        Acc groupLevel = new Acc();

        for (Map.Entry<String, Map<String, List<Loaded>>> ge : byGroupThenCif.entrySet()) {
            String gRef = ge.getKey();
            Acc gAcc = new Acc();
            List<RollupNode> gChildren = new ArrayList<>();
            Set<String> gCurrencies = new LinkedHashSet<>();
            Set<String> gGrades = new LinkedHashSet<>();
            List<QuotedSource> gSources = new ArrayList<>();

            for (Map.Entry<String, List<Loaded>> ce : ge.getValue().entrySet()) {
                String cifRef = ce.getKey();
                Acc cAcc = new Acc();
                List<RollupNode> cChildren = new ArrayList<>();
                Set<String> cCurrencies = new LinkedHashSet<>();
                Set<String> cGrades = new LinkedHashSet<>();
                List<QuotedSource> cSources = new ArrayList<>();
                String cifLabel = cifRef;

                for (Loaded l : ce.getValue()) {
                    ExposureRecord e = l.exposure();
                    if (e.getCounterpartyName() != null) cifLabel = e.getCounterpartyName();
                    String txRef = e.getApplicationReference();
                    Acc tAcc = new Acc();
                    List<RollupNode> tChildren = new ArrayList<>();

                    // ---- FACILITY leaves: risk-service's own per-facility prices, quoted ----
                    for (FacilityQuote f : l.facilities()) {
                        Acc fAcc = Acc.leaf(f);
                        LedgerPosition pos = l.ledger().get(f.facilityReference());
                        fAcc.utilisationFacilities = 1;
                        if (pos == null) {
                            buckets.add(new Bucket(NO_LIMIT_NODE, 1, f.ead()));
                        } else if (!pos.baseCurrencyAmounts()) {
                            // The node's sanctioned amount exists only in the deal currency. Adding
                            // it into a cross-currency base total would misstate the group, so the
                            // whole position is left out and labelled instead of being patched.
                            buckets.add(new Bucket(LEDGER_NOT_IN_BASE_CURRENCY, 1, f.ead()));
                        } else {
                            fAcc.utilisationCovered = 1;
                            fAcc.sanctioned = pos.sanctioned();
                            fAcc.utilised = pos.utilised();
                            fAcc.available = pos.available();
                            // The granular EAD of the facilities the ledger actually covers — the
                            // matching DENOMINATOR for the drawdown rate. Using the all-facilities
                            // EAD there would divide a covered-only numerator by an uncovered-inclusive
                            // denominator and silently halve the rate on a partly-covered deal.
                            fAcc.coveredEad = f.ead();
                            if (!pos.active()) {
                                // The sanctioned limit and the drawn balance are quoted as they stand;
                                // the client has already zeroed the HEADROOM, because limit-service
                                // would refuse a utilisation against a non-ACTIVE line. Counted so the
                                // zero reads as a status rather than as an absence.
                                buckets.add(new Bucket(LEDGER_NODE_NOT_ACTIVE, 1, f.ead()));
                            }
                        }
                        List<QuotedSource> fSources = new ArrayList<>();
                        fSources.add(new QuotedSource("risk-service", "PricingResult.detail.perFacility",
                                idOf(l.risk().pricing().id()), "facility=" + f.facilityReference(),
                                l.risk().pricing().createdAt()));
                        if (pos != null) {
                            fSources.add(new QuotedSource("limit-service", "LimitNode",
                                    pos.lineReference(), "status=" + pos.status()
                                    + (pos.baseCurrencyAmounts() ? "" : " (no base amount — excluded)"),
                                    null));
                        }
                        // The deal's grade of record applies to every one of its facilities:
                        // risk-service prices each facility on the DEAL's rating (one obligor, one
                        // grade), varying only the facility's own EAD/RWA.
                        RollupNode fNode = new RollupNode(LEVEL_FACILITY, f.facilityReference(),
                                facilityLabel(f), txRef, e.getFinalGrade(), e.getCurrency(),
                                0, 1,
                                projected(fAcc), null, existing(fAcc, false), variance(fAcc, false),
                                null, List.copyOf(fSources), List.of());
                        facilities.add(fNode);
                        tChildren.add(fNode);
                        tAcc.add(fAcc);
                        facilityLevel.add(fAcc);
                    }

                    // ---- TRANSACTION node: the deal's OWN authoritative aggregate, plus the exact
                    // ---- sum of its facility leaves as the granular build-up beside it.
                    var p = l.risk().pricing();
                    var c = l.risk().capital();
                    tAcc.transactions = 1;
                    tAcc.bookedHeld = true;
                    tAcc.bookedEad = e.getEad();
                    tAcc.bookedRwa = e.getRwa();
                    tAcc.bookedCapitalRequired = e.getCapitalRequired();
                    tAcc.ofRecordHeld = true;
                    tAcc.orEad = p.ead();
                    tAcc.orRwa = c.rwa();
                    tAcc.orCapitalRequired = c.capitalRequired();
                    tAcc.orExpectedLoss = p.expectedLoss();
                    tAcc.orCapitalCharge = p.capitalCharge();
                    tAcc.orCostOfFunds = p.costOfFundsAmount();
                    tAcc.orOpex = p.opexAmount();
                    tAcc.orRarocWeighted = p.raroc() * p.capitalCharge();
                    tAcc.orRateWeighted = p.recommendedRate() * p.ead();
                    tAcc.orHurdleWeighted = p.hurdleRaroc() * p.capitalCharge();
                    tAcc.orBelowHurdle = p.belowHurdle() ? 1 : 0;
                    tAcc.orLeafRaroc = p.raroc();
                    tAcc.orLeafRate = p.recommendedRate();
                    tAcc.orLeafHurdle = p.hurdleRaroc();
                    // The tracked actual RAROC is weighted on the pricing capital charge — the same
                    // denominator RarocTrackingService divided by, so the mean stays consistent.
                    double actualWeight = p.capitalCharge();
                    if (l.actual() == null) {
                        buckets.add(new Bucket(NO_TRACKED_ACTUAL, 1, e.getEad()));
                    } else if (actualWeight <= 0.0) {
                        // A tracked actual exists but there is no capital charge to weight it by (a
                        // 0%-risk-weight exposure). Carrying it with zero weight would make it vanish
                        // from every parent while still being counted as covered — a silent drop. So
                        // it is labelled instead, and the leaf still reports its own quoted value.
                        tAcc.actualRarocQuoted = l.actual().getActualRaroc();
                        tAcc.actualRarocCovered = 1;    // reported HERE; cannot propagate (weight 0)
                        buckets.add(new Bucket(ACTUAL_RAROC_NO_WEIGHT, 1, e.getEad()));
                    } else {
                        tAcc.actualRarocWeighted = l.actual().getActualRaroc() * actualWeight;
                        tAcc.actualRarocWeight = actualWeight;
                        tAcc.actualRarocQuoted = l.actual().getActualRaroc();
                        tAcc.actualRarocCovered = 1;
                    }

                    List<QuotedSource> tSources = txSources(l);
                    RollupNode tNode = new RollupNode(LEVEL_TRANSACTION, txRef,
                            txRef + " · " + nvl(e.getFacilityType(), "DEAL"), cifRef,
                            e.getFinalGrade(), e.getCurrency(),
                            1, tAcc.facilities,
                            projected(tAcc), ofRecord(tAcc), existing(tAcc, true), variance(tAcc, true),
                            dealQuoted(l, tAcc),
                            tSources, OUTPUT_DETAILED.equals(out) ? List.copyOf(tChildren) : List.of());
                    transactions.add(tNode);
                    cChildren.add(tNode);
                    cAcc.add(tAcc);
                    transactionLevel.add(tAcc);
                    cSources.addAll(tSources);
                    if (e.getCurrency() != null) cCurrencies.add(e.getCurrency());
                    if (e.getFinalGrade() != null) cGrades.add(e.getFinalGrade());
                }

                RollupNode cNode = new RollupNode(LEVEL_CIF, cifRef, cifLabel, gRef,
                        single(cGrades), single(cCurrencies),
                        cAcc.transactions, cAcc.facilities,
                        projected(cAcc), ofRecord(cAcc), existing(cAcc, true), variance(cAcc, true), null,
                        dedupe(cSources),
                        OUTPUT_DETAILED.equals(out) ? List.copyOf(sortNodes(cChildren)) : List.of());
                cifs.add(cNode);
                gChildren.add(cNode);
                gAcc.add(cAcc);
                cifLevel.add(cAcc);
                gSources.addAll(cSources);
                gCurrencies.addAll(cCurrencies);
                gGrades.addAll(cGrades);
            }

            boolean ungrouped = ge.getValue().size() == 1 && ge.getValue().containsKey(gRef);
            RollupNode gNode = new RollupNode(LEVEL_GROUP, gRef,
                    ungrouped ? gRef + " (ungrouped — group of one)" : gRef, null,
                    single(gGrades), single(gCurrencies),
                    gAcc.transactions, gAcc.facilities,
                    projected(gAcc), ofRecord(gAcc), existing(gAcc, true), variance(gAcc, true), null,
                    dedupe(gSources),
                    OUTPUT_DETAILED.equals(out) ? List.copyOf(sortNodes(gChildren)) : List.of());
            groups.add(gNode);
            groupLevel.add(gAcc);
        }

        sortNodes(groups);
        sortNodes(cifs);
        sortNodes(transactions);

        // -------------------------------------------------------- 4. level totals + grade bands
        // Ladder order, leaf → root. The of-record aggregate and the booked measures are held at
        // TRANSACTION granularity, so the FACILITY level total declares them absent exactly as each
        // facility node does.
        List<LevelSummary> levels = List.of(
                levelSummary(LEVEL_FACILITY, facilities.size(), facilityLevel, false),
                levelSummary(LEVEL_TRANSACTION, transactions.size(), transactionLevel, true),
                levelSummary(LEVEL_CIF, cifs.size(), cifLevel, true),
                levelSummary(LEVEL_GROUP, groups.size(), groupLevel, true));

        List<GradeBand> bands = gradeBands(loaded, buckets);

        // --------------------------------------------------------------- 5. emit + audit stamp
        int rolledFacilities = facilities.size();
        int rolledTransactions = transactions.size();
        List<ExcludedBucket> excluded = emitBuckets(buckets);
        int rollupExcludedCount = 0;
        double rollupExcludedAmount = 0.0;
        for (ExcludedBucket b : excluded) {
            if (SCOPE_ROLLUP.equals(b.scope())) {
                rollupExcludedCount += b.count();
                rollupExcludedAmount += b.amount();
            }
        }

        RarocRollup result = new RarocRollup(
                BASIS, out, POPULATION, NOTE, AUTHORITATIVE_FAMILY,
                blankToNull(groupRef), blankToNull(counterpartyRef), blankToNull(reference),
                LEVELS, levels,
                OUTPUT_DETAILED.equals(out) ? List.copyOf(groups) : List.of(),
                bands, excluded, rollupExcludedCount, round2(rollupExcludedAmount),
                scanned, round2(scannedBookedEad), rolledTransactions, rolledFacilities,
                maxTransactions, rollupSources(), true, true, Instant.now().toString());

        // Map.of() caps at 10 pairs — a LinkedHashMap keeps the detail extensible and ordered.
        OfRecordFigures top = ofRecord(groupLevel);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("basis", BASIS);
        detail.put("output", out);
        detail.put("groupRef", nvl(groupRef, ""));
        detail.put("counterpartyRef", nvl(counterpartyRef, ""));
        detail.put("reference", nvl(reference, ""));
        detail.put("scannedTransactions", scanned);
        detail.put("rolledTransactions", rolledTransactions);
        detail.put("rolledFacilities", rolledFacilities);
        detail.put("excludedTransactions", rollupExcludedCount);
        detail.put("ofRecordEad", top == null ? 0.0 : top.ead());
        detail.put("ofRecordRaroc", top == null ? 0.0 : top.raroc());
        detail.put("actor", nvl(actor, ""));
        audit.engine("RAROC_ROLLUP_COMPUTED", "Portfolio", scopeSubject(groupRef, counterpartyRef, reference),
                ("RAROC roll-up (%s, %s): %d group / %d CIF / %d transaction / %d facility node(s); "
                        + "of-record EAD %.2f, capital-weighted RAROC %.2f%%; %d transaction(s) excluded")
                        .formatted(BASIS, out, groups.size(), cifs.size(), rolledTransactions,
                                rolledFacilities, top == null ? 0.0 : top.ead(),
                                (top == null ? 0.0 : top.raroc()) * 100, rollupExcludedCount),
                detail);
        return result;
    }

    // ------------------------------------------------------------------ level / band aggregation

    private LevelSummary levelSummary(String level, int nodeCount, Acc acc, boolean bookedHeld) {
        // The of-record family is held at TRANSACTION level and above by DEFINITION, not by whether
        // any row happened to land here: an empty TRANSACTION/CIF/GROUP level publishes a zeroed
        // of-record block, so a consumer never has to distinguish "absent because empty" from
        // "absent because this level does not hold it".
        acc.ofRecordHeld = bookedHeld;
        return new LevelSummary(level, nodeCount, projected(acc),
                bookedHeld ? ofRecord(acc) : null, existing(acc, bookedHeld),
                variance(acc, bookedHeld));
    }

    /**
     * Of-record vs existing RAROC by rating band on the AAA..D master ladder, from the BOOKED grade
     * of record. A grade off the ladder cannot be banded — it lands in the {@code OFF_LADDER_GRADE}
     * bucket (scope {@code GRADE_BAND}) and still counts in every level total.
     */
    private List<GradeBand> gradeBands(List<Loaded> loaded, List<Bucket> buckets) {
        Map<String, Acc> byGrade = new LinkedHashMap<>();
        for (String g : GradeLadder.GRADES) {
            byGrade.put(g, new Acc());
        }
        for (Loaded l : loaded) {
            ExposureRecord e = l.exposure();
            Acc band = GradeLadder.index(e.getFinalGrade()) < 0 ? null
                    : byGrade.get(e.getFinalGrade().toUpperCase());
            if (band == null) {
                buckets.add(new Bucket(OFF_LADDER_GRADE, 1, e.getEad()));
                continue;
            }
            for (FacilityQuote f : l.facilities()) {
                band.add(Acc.leaf(f));
            }
            var p = l.risk().pricing();
            var c = l.risk().capital();
            band.transactions++;
            band.bookedHeld = true;
            band.ofRecordHeld = true;
            band.bookedEad += e.getEad();
            band.bookedRwa += e.getRwa();
            band.bookedCapitalRequired += e.getCapitalRequired();
            band.orEad += p.ead();
            band.orRwa += c.rwa();
            band.orCapitalRequired += c.capitalRequired();
            band.orExpectedLoss += p.expectedLoss();
            band.orCapitalCharge += p.capitalCharge();
            band.orCostOfFunds += p.costOfFundsAmount();
            band.orOpex += p.opexAmount();
            band.orRarocWeighted += p.raroc() * p.capitalCharge();
            band.orRateWeighted += p.recommendedRate() * p.ead();
            band.orHurdleWeighted += p.hurdleRaroc() * p.capitalCharge();
            band.orBelowHurdle += p.belowHurdle() ? 1 : 0;
            if (l.actual() != null && p.capitalCharge() > 0.0) {
                band.actualRarocWeighted += l.actual().getActualRaroc() * p.capitalCharge();
                band.actualRarocWeight += p.capitalCharge();
                band.actualRarocCovered++;
            }
        }
        List<GradeBand> out = new ArrayList<>();
        for (Map.Entry<String, Acc> en : byGrade.entrySet()) {
            Acc a = en.getValue();
            if (a.transactions == 0) continue;      // ladder-ordered, occupied bands only
            ProjectedFigures p = projected(a);
            OfRecordFigures o = ofRecord(a);
            out.add(new GradeBand(en.getKey(), a.transactions,
                    p.ead(), p.capitalCharge(), p.raroc(),
                    o.ead(), o.capitalCharge(), o.raroc(), o.rarocBasis(),
                    round2(a.bookedEad),
                    a.actualRarocWeight > 0 ? round6(a.actualRarocWeighted / a.actualRarocWeight) : null));
        }
        return out;
    }

    // ------------------------------------------------------------------------ emission helpers

    /**
     * A QUOTED ratio is emitted VERBATIM — {@link #round6} is applied only to a computed weighted
     * mean. Rounding a quoted figure would break the surface's central promise: a facility leaf whose
     * source carries a ratio at higher precision than 6dp (an unrounded pack hurdle, say) would come
     * back subtly different from the row it claims to be quoting, and "quoted, not recomputed" would
     * be false by a few ulps.
     */
    private ProjectedFigures projected(Acc a) {
        boolean quoted = a.leafRaroc != null;
        String rarocBasis = quoted ? BASIS_QUOTED
                : (a.capitalCharge != 0.0 ? BASIS_CAPITAL_WEIGHTED : BASIS_NO_WEIGHT);
        String rateBasis = quoted ? BASIS_QUOTED
                : (a.ead != 0.0 ? BASIS_EAD_WEIGHTED : BASIS_NO_WEIGHT);
        double raroc = quoted ? a.leafRaroc
                : round6(a.capitalCharge != 0.0 ? a.rarocWeighted / a.capitalCharge : 0.0);
        double rate = quoted ? a.leafRate
                : round6(a.ead != 0.0 ? a.rateWeighted / a.ead : 0.0);
        double hurdle = quoted ? a.leafHurdle
                : round6(a.capitalCharge != 0.0 ? a.hurdleWeighted / a.capitalCharge : 0.0);
        return new ProjectedFigures(round2(a.nominal), round2(a.ead), round2(a.rwa),
                round2(a.expectedLoss), round2(a.capitalCharge),
                raroc, rate, hurdle,
                rarocBasis, rateBasis, a.belowHurdle, a.facilities,
                false, PROJECTED_NOTE);
    }

    /** The authoritative aggregate; null where the source of record does not hold it (FACILITY). */
    private OfRecordFigures ofRecord(Acc a) {
        if (!a.ofRecordHeld) {
            return null;
        }
        boolean quoted = a.orLeafRaroc != null;
        String rarocBasis = quoted ? BASIS_QUOTED
                : (a.orCapitalCharge != 0.0 ? BASIS_CAPITAL_WEIGHTED : BASIS_NO_WEIGHT);
        String rateBasis = quoted ? BASIS_QUOTED
                : (a.orEad != 0.0 ? BASIS_EAD_WEIGHTED : BASIS_NO_WEIGHT);
        // As in projected(): a QUOTED ratio is emitted verbatim, only a weighted mean is rounded.
        double raroc = quoted ? a.orLeafRaroc
                : round6(a.orCapitalCharge != 0.0 ? a.orRarocWeighted / a.orCapitalCharge : 0.0);
        double rate = quoted ? a.orLeafRate
                : round6(a.orEad != 0.0 ? a.orRateWeighted / a.orEad : 0.0);
        double hurdle = quoted ? a.orLeafHurdle
                : round6(a.orCapitalCharge != 0.0 ? a.orHurdleWeighted / a.orCapitalCharge : 0.0);
        double granularRaroc = a.capitalCharge != 0.0 ? a.rarocWeighted / a.capitalCharge
                : (a.leafRaroc != null ? a.leafRaroc : 0.0);
        return new OfRecordFigures(round2(a.orEad), round2(a.orRwa), round2(a.orCapitalRequired),
                round2(a.orExpectedLoss), round2(a.orCapitalCharge),
                round2(a.orCostOfFunds), round2(a.orOpex),
                raroc, rate, hurdle,
                rarocBasis, rateBasis, a.orBelowHurdle, a.transactions,
                round2(a.orEad - a.ead), round2(a.orRwa - a.rwa), round6(raroc - granularRaroc),
                true, OF_RECORD_NOTE);
    }

    private ExistingFigures existing(Acc a, boolean bookedHeld) {
        Double actual;
        String actualBasis;
        // The QUOTING node comes first, and it emits the tracked figure VERBATIM. `actualRarocQuoted`
        // survives only on the deal's own TRANSACTION node (Acc.add clears it), so this branch is
        // exactly "this node IS the row" — including the zero-capital-charge deal that has no weight
        // to roll up with (that inability is what the ACTUAL_RAROC_NO_WEIGHT bucket records).
        // Deriving it as (actual x weight) / weight instead would be a re-computation of a quoted
        // number, and could differ from the source row by an ulp.
        if (a.transactions == 1 && a.actualRarocQuoted != null) {
            actual = a.actualRarocQuoted;
            actualBasis = BASIS_QUOTED;
        } else if (a.actualRarocWeight > 0) {
            // A parent: a capital-charge-weighted mean over the covered deals. Labelled as a mean
            // even when only one deal is covered — a parent is never a quoting node, and claiming
            // QUOTED there would attribute a deal's own row to an aggregate that is not it.
            actual = round6(a.actualRarocWeighted / a.actualRarocWeight);
            actualBasis = BASIS_CAPITAL_WEIGHTED;
        } else {
            actual = null;
            actualBasis = BASIS_NO_WEIGHT;
        }
        return new ExistingFigures(round2(a.sanctioned), round2(a.utilised), round2(a.available),
                a.utilisationCovered, a.utilisationFacilities,
                bookedHeld ? round2(a.bookedEad) : null,
                bookedHeld ? round2(a.bookedRwa) : null,
                bookedHeld ? round2(a.bookedCapitalRequired) : null,
                bookedHeld ? actual : null,
                bookedHeld ? actualBasis : BASIS_NO_WEIGHT,
                bookedHeld ? a.actualRarocCovered : 0,
                a.transactions,
                bookedHeld ? GRANULARITY_TRANSACTION : GRANULARITY_FACILITY);
    }

    /**
     * Booked vs the AUTHORITATIVE of-record aggregate (never vs the granular build-up).
     *
     * <p>Both nullable ratios are resolved with plain {@code if} statements, NOT a ternary. A
     * {@code cond ? <double> : <Double>} conditional is a NUMERIC conditional expression (JLS 15.25):
     * its type is {@code double}, so the {@code Double} arm is UNBOXED and a null arm throws NPE
     * before the assignment can ever see it. Written as a ternary, this method threw on every
     * FACILITY node and on the FACILITY level total (no tracked-actual weight, no transaction) — i.e.
     * on every non-empty roll-up.</p>
     *
     * <p>Both sides are resolved with the SAME quoted-first precedence {@link #ofRecord} and
     * {@link #existing} use, so {@code rarocDelta} is the difference between the two numbers this
     * node actually publishes rather than an independently re-derived pair that could disagree with
     * them by an ulp.</p>
     */
    private VarianceView variance(Acc a, boolean bookedHeld) {
        Double ofRecordRaroc = null;
        if (a.ofRecordHeld) {
            if (a.orLeafRaroc != null) {
                ofRecordRaroc = a.orLeafRaroc;          // the deal's own node: the quoted figure
            } else if (a.orCapitalCharge != 0.0) {
                ofRecordRaroc = round6(a.orRarocWeighted / a.orCapitalCharge);
            }                                           // else: no weight anywhere — stays null
        }
        Double actual = null;
        if (a.transactions == 1 && a.actualRarocQuoted != null) {
            actual = a.actualRarocQuoted;               // the deal's own node: the quoted figure
        } else if (a.actualRarocWeight > 0) {
            actual = round6(a.actualRarocWeighted / a.actualRarocWeight);
        }
        boolean paired = bookedHeld && a.ofRecordHeld;
        return new VarianceView(
                paired ? round2(a.bookedEad - a.orEad) : null,
                paired ? round2(a.bookedRwa - a.orRwa) : null,
                paired ? round2(a.bookedCapitalRequired - a.orCapitalRequired) : null,
                (paired && actual != null && ofRecordRaroc != null)
                        ? round6(actual - ofRecordRaroc) : null,
                a.sanctioned != 0.0 ? round6(a.utilised / a.sanctioned) : 0.0,
                // Same population on both sides: covered-facility utilised over covered-facility
                // granular EAD. Zero when the ledger covers nothing beneath this node.
                a.coveredEad != 0.0 ? round6(a.utilised / a.coveredEad) : 0.0,
                // Comparable when the EXISTING side actually carries a figure at this node: the limit
                // ledger covers at least one facility beneath it, or the booked (deal-granular)
                // measures are held here at all.
                a.utilisationCovered > 0 || bookedHeld,
                VARIANCE_NOTE);
    }

    /** The deal's own authoritative rows, quoted verbatim, plus the granular reconciliation. */
    private DealQuoted dealQuoted(Loaded l, Acc rolled) {
        var p = l.risk().pricing();
        var c = l.risk().capital();
        var r = l.risk().rating();
        double granularRaroc = rolled.capitalCharge != 0.0
                ? rolled.rarocWeighted / rolled.capitalCharge : 0.0;
        return new DealQuoted(
                r == null ? null : r.finalGrade(), r == null ? 0.0 : r.pd(), r == null ? 0.0 : r.lgd(),
                r == null ? 0.0 : r.ead(),
                c.ead(), c.rwa(), c.capitalRequired(), c.exposureClass(),
                p.ead(), p.expectedLoss(), p.capitalCharge(), p.costOfFundsAmount(), p.opexAmount(),
                p.recommendedRate(), p.raroc(), p.hurdleRaroc(), p.belowHurdle(),
                l.exposure().getEad(), l.exposure().getRwa(), l.exposure().getCapitalRequired(),
                round2(rolled.ead - p.ead()), round2(rolled.rwa - c.rwa()),
                round6(granularRaroc - p.raroc()),
                "Quoted verbatim from risk-service (Rating / CapitalResult / PricingResult) and this "
                        + "book's ExposureRecord. The granular* deltas reconcile the per-facility build-up "
                        + "against this AUTHORITATIVE aggregate and are EXPECTED to be non-zero: "
                        + "risk-service prices the deal aggregate on the requested EAD and the capital RWA "
                        + "of record, while each facility is priced on its own EAD/RWA, and risk-service "
                        + "documents that the two need not agree.");
    }

    private List<QuotedSource> txSources(Loaded l) {
        var p = l.risk().pricing();
        var c = l.risk().capital();
        var r = l.risk().rating();
        List<QuotedSource> out = new ArrayList<>();
        if (r != null) {
            out.add(new QuotedSource("risk-service", "Rating", idOf(r.id()),
                    "grade=" + r.finalGrade() + (r.confirmed() ? " (confirmed)" : " (unconfirmed)"),
                    r.createdAt()));
        }
        out.add(new QuotedSource("risk-service", "CapitalResult", idOf(c.id()),
                nvl(c.capitalPackCode(), "?") + " v" + nvl(c.capitalPackVersion(), 0)
                        + " / " + nvl(c.ecraPackCode(), "?") + " v" + nvl(c.ecraPackVersion(), 0),
                c.createdAt()));
        out.add(new QuotedSource("risk-service", "PricingResult", idOf(p.id()),
                "hurdle=" + p.hurdleRaroc(), p.createdAt()));
        out.add(new QuotedSource("portfolio-service", "ExposureRecord",
                idOf(l.exposure().getId()), "status=" + l.exposure().getStatus(),
                String.valueOf(l.exposure().getUpdatedAt())));
        if (l.actual() != null) {
            out.add(new QuotedSource("portfolio-service", "RarocTracking",
                    idOf(l.actual().getId()), "period=" + l.actual().getPeriodLabel(),
                    String.valueOf(l.actual().getComputedAt())));
        }
        return out;
    }

    /** The systems + artifacts this surface quotes from, for the response header. */
    private List<QuotedSource> rollupSources() {
        return List.of(
                new QuotedSource("risk-service", "Rating", null, "grade / PD / LGD / EAD of record", null),
                new QuotedSource("risk-service", "CapitalResult", null,
                        "RWA / capital required of record (AUTHORITATIVE)", null),
                new QuotedSource("risk-service", "PricingResult", null,
                        "deal aggregate of record (AUTHORITATIVE)", null),
                new QuotedSource("risk-service", "PricingResult.detail.perFacility", null,
                        "granular per-facility detail — additive, NOT the aggregate of record", null),
                new QuotedSource("portfolio-service", "ExposureRecord", null,
                        "booked EAD / RWA / capital required", null),
                new QuotedSource("portfolio-service", "RarocTracking", null,
                        "tracked actual RAROC (latest non-origination period)", null),
                new QuotedSource("limit-service", "LimitNode", null,
                        "sanctioned / utilised / available per facility (base currency)", null));
    }

    private List<ExcludedBucket> emitBuckets(List<Bucket> raw) {
        // Always emit every reason (count 0 when nothing was excluded) so a caller can assert the
        // reconciliation identity without first discovering which buckets happen to be populated.
        record Def(String reason, String scope, String level, String label) {
        }
        List<Def> defs = List.of(
                new Def(NO_BOOKED_EXPOSURE, SCOPE_ROLLUP, LEVEL_TRANSACTION,
                        "The named deal has no booked exposure in this book — scanned, out of the ladder, counted here"),
                new Def(NO_RISK_RESULT, SCOPE_ROLLUP, LEVEL_TRANSACTION,
                        "risk-service holds no rating, capital or pricing row for the deal at all — out of the ladder, counted here"),
                new Def(NO_PRICING_RESULT, SCOPE_ROLLUP, LEVEL_TRANSACTION,
                        "No PricingResult of record — there is no RAROC to quote, so nothing is invented; out of the ladder, counted here"),
                new Def(NO_CAPITAL_RESULT, SCOPE_ROLLUP, LEVEL_TRANSACTION,
                        "No CapitalResult of record — RWA cannot be quoted; out of the ladder, counted here"),
                new Def(NO_FACILITY_DETAIL, SCOPE_ROLLUP, LEVEL_TRANSACTION,
                        "Priced on the headline requested amount with no per-facility breakdown — cannot be laddered from facility leaves; counted here"),
                new Def(NO_LIMIT_NODE, SCOPE_UTILISATION, LEVEL_FACILITY,
                        "Facility IS in the ladder but has no limit node, so its sanctioned/utilised side is absent (never imputed)"),
                new Def(LEDGER_NOT_IN_BASE_CURRENCY, SCOPE_UTILISATION, LEVEL_FACILITY,
                        "Limit node carries no base-currency amount, so its sanctioned figure cannot be added to a cross-currency total — left out rather than mixing currencies"),
                new Def(LEDGER_NODE_NOT_ACTIVE, SCOPE_UTILISATION, LEVEL_FACILITY,
                        "Limit node is not ACTIVE (frozen or closed): its sanctioned limit and drawn balance ARE quoted, but its available headroom is reported as zero because limit-service would refuse a utilisation against it"),
                new Def(NO_TRACKED_ACTUAL, SCOPE_ACTUAL, LEVEL_TRANSACTION,
                        "Deal IS in the ladder but no actual RAROC has been tracked yet, so the existing-RAROC side is absent"),
                new Def(ACTUAL_RAROC_NO_WEIGHT, SCOPE_ACTUAL, LEVEL_TRANSACTION,
                        "A tracked actual RAROC exists but the deal carries no capital charge to weight it by, so it is quoted at its own node and cannot roll up into a parent mean"),
                new Def(OFF_LADDER_GRADE, SCOPE_BAND, LEVEL_TRANSACTION,
                        "Booked grade is not on the AAA..D master ladder — excluded from the rating-band breakdown only; still counted in every level total"));
        List<ExcludedBucket> out = new ArrayList<>(defs.size());
        for (Def d : defs) {
            int count = 0;
            double amount = 0.0;
            for (Bucket b : raw) {
                if (b.reason.equals(d.reason())) {
                    count += b.count;
                    amount += b.amount;
                }
            }
            out.add(new ExcludedBucket(d.reason(), d.label(), d.scope(), d.level(), count, round2(amount)));
        }
        return out;
    }

    // --------------------------------------------------------------------------- small helpers

    private static String normaliseOutput(String output) {
        if (isBlank(output)) return OUTPUT_DETAILED;
        String o = output.trim().toUpperCase();
        if (!OUTPUT_DETAILED.equals(o) && !OUTPUT_SUMMARY.equals(o)) {
            throw ApiException.badRequest("output must be DETAILED or SUMMARY, not " + output);
        }
        return o;
    }

    /** Group key of record, snapshotted on the exposure row at registration. */
    private static String groupKey(ExposureRecord e) {
        return isBlank(e.getGroupRef()) ? e.getCounterpartyRef() : e.getGroupRef();
    }

    private static String facilityLabel(FacilityQuote f) {
        return f.facilityReference() + " · " + nvl(f.facilityType(), "FACILITY")
                + (f.primary() ? " (primary)" : "");
    }

    /** Sorts in place, biggest granular EAD first, ref-tiebroken so the order is deterministic. */
    private static List<RollupNode> sortNodes(List<RollupNode> nodes) {
        nodes.sort(Comparator.comparingDouble((RollupNode n) -> n.projected().ead()).reversed()
                .thenComparing(RollupNode::nodeRef));
        return nodes;
    }

    private static List<QuotedSource> dedupe(List<QuotedSource> in) {
        return List.copyOf(new LinkedHashSet<>(in));
    }

    private static String single(Set<String> values) {
        if (values.isEmpty()) return null;
        return values.size() == 1 ? values.iterator().next() : "MIXED";
    }

    private static String scopeSubject(String groupRef, String counterpartyRef, String reference) {
        if (!isBlank(reference)) return reference;
        if (!isBlank(counterpartyRef)) return counterpartyRef;
        if (!isBlank(groupRef)) return groupRef;
        return "book";
    }

    private static boolean matches(String filter, String value) {
        return isBlank(filter) || (value != null && value.equalsIgnoreCase(filter.trim()));
    }

    private static boolean isBlank(String s) {
        return s == null || s.isBlank();
    }

    private static String blankToNull(String s) {
        return isBlank(s) ? null : s.trim();
    }

    private static String nvl(String s, String fallback) {
        return s == null ? fallback : s;
    }

    private static int nvl(Integer v, int fallback) {
        return v == null ? fallback : v;
    }

    private static String idOf(Long id) {
        return id == null ? null : String.valueOf(id);
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }

    // ------------------------------------------------------------------------ internal carriers

    /** One in-scope transaction with every quoted source it needs, fetched before any persistence. */
    private record Loaded(ExposureRecord exposure, RiskQuote risk, List<FacilityQuote> facilities,
                          Map<String, LedgerPosition> ledger, RarocTracking actual) {
    }

    /** One excluded-node observation, folded into the labelled buckets at emission. */
    private static final class Bucket {
        final String reason;
        final int count;
        final double amount;

        Bucket(String reason, int count, double amount) {
            this.reason = reason;
            this.count = count;
            this.amount = amount;
        }
    }

    /**
     * Raw (UNROUNDED) accumulator for one node. Rounding happens only at emission, so a weighted mean
     * of weighted means stays exactly the flat weighted mean over the leaves — rounding the
     * intermediate ratios would break that associativity by a few ulps per level.
     */
    private static final class Acc {
        // ---- granular (per-facility) family: additive ----
        double nominal, ead, rwa, expectedLoss, capitalCharge;
        // ---- granular family: ratio numerators (weight = capitalCharge for RAROC/hurdle, ead for rate)
        double rarocWeighted, rateWeighted, hurdleWeighted;
        int belowHurdle, facilities;
        /** Set on a FACILITY leaf only: the quoted ratios, so a zero-capital leaf still reports them. */
        Double leafRaroc, leafRate, leafHurdle;

        // ---- of-record (deal aggregate) family — held from TRANSACTION level upward ----
        boolean ofRecordHeld;
        double orEad, orRwa, orCapitalRequired, orExpectedLoss, orCapitalCharge, orCostOfFunds, orOpex;
        double orRarocWeighted, orRateWeighted, orHurdleWeighted;
        int orBelowHurdle;
        /** Set on a TRANSACTION node only (the of-record family's leaf): the deal's quoted ratios. */
        Double orLeafRaroc, orLeafRate, orLeafHurdle;

        // ---- existing: facility-granular (limit ledger) ----
        double sanctioned, utilised, available;
        int utilisationCovered, utilisationFacilities;
        /**
         * Granular EAD of the facilities whose ledger position is USABLE — the denominator that
         * matches the {@code utilised} numerator. Kept separate from {@code ead} on purpose: mixing
         * the two populations is a wrong ratio, not a rounding difference.
         */
        double coveredEad;
        // ---- existing: transaction-granular (exposure book + tracking register) ----
        boolean bookedHeld;
        double bookedEad, bookedRwa, bookedCapitalRequired;
        double actualRarocWeighted, actualRarocWeight;
        /** The single-transaction quoted actual, kept so a zero-weight deal still shows its figure. */
        Double actualRarocQuoted;
        int actualRarocCovered, transactions;

        static Acc leaf(FacilityQuote f) {
            Acc a = new Acc();
            a.nominal = f.nominalAmount();
            a.ead = f.ead();
            a.rwa = f.rwa();
            a.expectedLoss = f.expectedLoss();
            a.capitalCharge = f.capitalCharge();
            a.rarocWeighted = f.raroc() * f.capitalCharge();
            a.rateWeighted = f.recommendedRate() * f.ead();
            a.hurdleWeighted = f.hurdleRaroc() * f.capitalCharge();
            a.belowHurdle = f.belowHurdle() ? 1 : 0;
            a.facilities = 1;
            a.leafRaroc = f.raroc();
            a.leafRate = f.recommendedRate();
            a.leafHurdle = f.hurdleRaroc();
            return a;
        }

        void add(Acc o) {
            nominal += o.nominal;
            ead += o.ead;
            rwa += o.rwa;
            expectedLoss += o.expectedLoss;
            capitalCharge += o.capitalCharge;
            rarocWeighted += o.rarocWeighted;
            rateWeighted += o.rateWeighted;
            hurdleWeighted += o.hurdleWeighted;
            belowHurdle += o.belowHurdle;
            facilities += o.facilities;
            if (o.ofRecordHeld) {
                ofRecordHeld = true;
                orEad += o.orEad;
                orRwa += o.orRwa;
                orCapitalRequired += o.orCapitalRequired;
                orExpectedLoss += o.orExpectedLoss;
                orCapitalCharge += o.orCapitalCharge;
                orCostOfFunds += o.orCostOfFunds;
                orOpex += o.orOpex;
                orRarocWeighted += o.orRarocWeighted;
                orRateWeighted += o.orRateWeighted;
                orHurdleWeighted += o.orHurdleWeighted;
                orBelowHurdle += o.orBelowHurdle;
            }
            sanctioned += o.sanctioned;
            utilised += o.utilised;
            available += o.available;
            coveredEad += o.coveredEad;
            utilisationCovered += o.utilisationCovered;
            utilisationFacilities += o.utilisationFacilities;
            if (o.bookedHeld) {
                bookedHeld = true;
                bookedEad += o.bookedEad;
                bookedRwa += o.bookedRwa;
                bookedCapitalRequired += o.bookedCapitalRequired;
            }
            // Only a child whose tracked actual carries WEIGHT can enter the parent's weighted mean.
            // Its `covered` count travels with it, so `actualRarocCoveredTransactions` always names
            // exactly the transactions inside the figure this node reports — never one that was
            // dropped for having no weight (that drop is the ACTUAL_RAROC_NO_WEIGHT bucket's job).
            if (o.actualRarocWeight > 0) {
                actualRarocWeighted += o.actualRarocWeighted;
                actualRarocWeight += o.actualRarocWeight;
                actualRarocCovered += o.actualRarocCovered;
            }
            transactions += o.transactions;
            // A parent is never a quoted leaf of either family — its ratios are weighted means.
            leafRaroc = null;
            leafRate = null;
            leafHurdle = null;
            orLeafRaroc = null;
            orLeafRate = null;
            orLeafHurdle = null;
            // The single-transaction quoted actual only means something AT that transaction.
            actualRarocQuoted = null;
        }
    }
}
