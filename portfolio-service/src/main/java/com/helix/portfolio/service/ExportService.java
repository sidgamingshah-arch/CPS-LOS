package com.helix.portfolio.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.notify.NotificationService;
import com.helix.common.export.DownstreamSystem;
import com.helix.common.export.Export;
import com.helix.common.export.Export.CollateralLineRecord;
import com.helix.common.export.Export.CprPortfolioLine;
import com.helix.common.export.Export.CreditProposalRecord;
import com.helix.common.export.Export.CrilcBorrowerLine;
import com.helix.common.export.Export.ErmRiskRecord;
import com.helix.common.export.Export.FinanceProvisionEntry;
import com.helix.common.export.Export.LimitLineRecord;
import com.helix.common.export.Export.RarocRecord;
import com.helix.common.export.Export.RatingRecord;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.DownstreamFeedClient;
import com.helix.portfolio.client.DownstreamFeedClient.CollateralOfRecord;
import com.helix.portfolio.client.DownstreamFeedClient.DecisionOfRecord;
import com.helix.portfolio.client.DownstreamFeedClient.FacilityRef;
import com.helix.portfolio.client.DownstreamFeedClient.LimitLine;
import com.helix.portfolio.client.DownstreamFeedClient.ProposalOfRecord;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.client.PortfolioUpstreamClient.CapitalDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.PricingDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.RatingDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.RiskSummaryDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto;
import com.helix.portfolio.entity.EclResult;
import com.helix.portfolio.entity.ExportBatch;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.EclResultRepository;
import com.helix.portfolio.repo.ExportBatchRepository;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Outbound canonical export feeds (PRD downstream ERM / Finance-GL / CPR interfaces, plus the
 * ready APIs that push the RATING / CREDIT PROPOSAL / LIMITS / RAROC of record downstream).
 * The outbound counterpart to the connector ingestion: each feed assembles typed
 * canonical records ({@link com.helix.common.export.Export}) into an idempotent
 * {@code Export.Envelope}, persists it as an {@link ExportBatch}, and audits it.
 * Re-running a feed for the same as-of day returns the existing batch (idempotent).
 *
 * <p>Two families live here. ERM / Finance-GL / CPR / CRILC are assembled from portfolio-service's
 * OWN data (the booked exposure and its ECL). The rating / credit-proposal / limits / RAROC feeds
 * carry figures that are authoritative in ANOTHER service, so they QUOTE them over RestClient,
 * fail-loud, recomputing nothing — see the block comment above {@link #generateRating}.</p>
 */
@Service
public class ExportService {

    private static final String VERSION = "1.0";

    private final ExposureRecordRepository exposures;
    private final EclResultRepository ecls;
    private final MisService mis;
    private final ExportBatchRepository batches;
    private final AuditService audit;
    private final ObjectMapper mapper;
    private final PortfolioUpstreamClient upstream;
    private final NotificationService notifications;
    private final DownstreamFeedClient feeds;

    /**
     * Short write transaction for the four QUOTING feeds (rating / credit-proposal / limits /
     * RAROC). Those feeds fan out over HTTP to risk-, decision- and limit-service BEFORE anything
     * is written, so — unlike the self-contained ERM / GL / CPR / CRILC feeds — they must NOT be
     * {@code @Transactional} at the method level: holding the single SQLite connection open across
     * an upstream call is exactly how the pool-size-1 datasource deadlocks. Default REQUIRED
     * propagation (never REQUIRES_NEW): the batch row and its {@code EXPORT_GENERATED} audit event
     * commit together in one short transaction opened after the last read.
     *
     * <p>Because that single connection IS the service's write mutex, re-checking the idempotency
     * key INSIDE this transaction (see {@link #persistInOwnTx}) closes the check-then-insert race
     * the fan-out would otherwise open: a second concurrent call blocks on the connection and then
     * sees the committed row instead of writing a duplicate batch for the same as-of day.</p>
     */
    private final TransactionTemplate txTemplate;
    /** G1: the (feed, as-of day) lock on PostgreSQL; uq_export_idem is the database backstop. */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    public ExportService(ExposureRecordRepository exposures, EclResultRepository ecls, MisService mis,
                         ExportBatchRepository batches, AuditService audit, ObjectMapper mapper,
                         PortfolioUpstreamClient upstream, NotificationService notifications,
                         DownstreamFeedClient feeds, PlatformTransactionManager txManager) {
        this.exposures = exposures;
        this.ecls = ecls;
        this.mis = mis;
        this.batches = batches;
        this.audit = audit;
        this.mapper = mapper;
        this.upstream = upstream;
        this.notifications = notifications;
        this.feeds = feeds;
        this.txTemplate = new TransactionTemplate(txManager);
    }

    // --------------------------------------------------- ERM

    @Transactional
    public ExportBatch generateErm(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "ERM:OBLIGOR_RISK:" + asOf;
        keyedLock.lock("export-batch", key);   // G1: one batch per feed and as-of day, on PostgreSQL too
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<ErmRiskRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            EclResult ecl = ecls.findFirstByApplicationReferenceOrderByCreatedAtDesc(e.getApplicationReference())
                    .orElse(null);
            recs.add(new ErmRiskRecord(
                    e.getCounterpartyRef(), e.getCounterpartyName(), e.getSegment(), e.getJurisdiction(),
                    e.getSector(), e.getFinalGrade(), e.getPd(), e.getLgd(), e.getEad(), e.getRwa(),
                    e.getCapitalRequired(), ecl == null ? "UNSTAGED" : ecl.getStage(),
                    ecl == null ? 0.0 : ecl.getEcl(), e.getDaysPastDue(), e.getCurrency()));
        }
        return persist(Export.Envelope.of(DownstreamSystem.ERM, "OBLIGOR_RISK", key, VERSION, recs), asOf, actor);
    }

    // --------------------------------------------------- Finance / GL

    @Transactional
    public ExportBatch generateFinanceGl(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "FINANCE_GL:PROVISION_ENTRY:" + asOf;
        keyedLock.lock("export-batch", key);   // G1: one batch per feed and as-of day, on PostgreSQL too
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<FinanceProvisionEntry> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            EclResult ecl = ecls.findFirstByApplicationReferenceOrderByCreatedAtDesc(e.getApplicationReference())
                    .orElse(null);
            if (ecl == null) continue;
            recs.add(new FinanceProvisionEntry(
                    e.getCounterpartyRef(), glAccount(ecl.getStage()), ecl.getStage(),
                    round2(ecl.getReportedProvision()), ecl.getReportedProvisionPolicy(),
                    e.getCurrency(), asOf));
        }
        return persist(Export.Envelope.of(DownstreamSystem.FINANCE_GL, "PROVISION_ENTRY", key, VERSION, recs), asOf, actor);
    }

    // --------------------------------------------------- CPR

    @Transactional
    @SuppressWarnings("unchecked")
    public ExportBatch generateCpr(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "CPR:PORTFOLIO_COMPOSITION:" + asOf;
        keyedLock.lock("export-batch", key);   // G1: one batch per feed and as-of day, on PostgreSQL too
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        // The feed contract's own shape (unconverted, cross-currency): see MisService.feedCompositionUnconverted.
        Map<String, Object> comp = mis.feedCompositionUnconverted();
        double totalEad = coerce(comp.get("totalEad"));
        List<CprPortfolioLine> recs = new ArrayList<>();
        for (String[] dim : new String[][]{{"segment", "bySegment"}, {"grade", "byGrade"},
                {"jurisdiction", "byJurisdiction"}, {"status", "byStatus"}}) {
            Object node = comp.get(dim[1]);
            if (!(node instanceof Map<?, ?> buckets)) continue;
            for (Map.Entry<?, ?> en : buckets.entrySet()) {
                double ead = coerce(en.getValue());
                double share = totalEad > 0 ? round2(ead / totalEad * 100.0) : 0.0;
                recs.add(new CprPortfolioLine(dim[0], String.valueOf(en.getKey()), round2(ead), share));
            }
        }
        return persist(Export.Envelope.of(DownstreamSystem.CPR, "PORTFOLIO_COMPOSITION", key, VERSION, recs), asOf, actor);
    }

    // --------------------------------------------------- CRILC (RBI large-credit reporting)

    private static final List<String> SMA_ORDER = List.of("NONE", "SMA_0", "SMA_1", "SMA_2");
    private static final List<String> IRAC_ORDER = List.of("STANDARD", "SUB_STANDARD", "DOUBTFUL", "LOSS");
    private static final List<String> STAGE_ORDER = List.of("STAGE_1", "STAGE_2", "STAGE_3");

    /**
     * CRILC large-credit feed: one line per borrower/group whose aggregate exposure is at/above the
     * jurisdiction's reporting threshold AND that sits in SMA or NPA. DETERMINISTIC — the batch is a
     * pure function of the CURRENT book for the as-of day: every call recomputes from the live
     * exposures/ECL and refreshes the day's batch IN PLACE (stable id), so a borrower that becomes
     * eligible after an earlier same-day call is never silently missed and the feed no longer depends
     * on which caller generated it first. Records are emitted in a stable order (by borrower
     * reference). The report-due notification fires once per as-of day (on first generation), not on
     * subsequent refreshes. Jurisdictions without a {@code crilc_exposure_threshold} (e.g. CBUAE)
     * resolve an infinite threshold and never report — the feed is inert outside IN-RBI.
     */
    @Transactional
    public ExportBatch generateCrilc(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "CRILC:LARGE_CREDIT:" + asOf;
        keyedLock.lock("export-batch", key);   // G1: one batch per feed and as-of day, on PostgreSQL too

        Map<String, List<ExposureRecord>> byBorrower = new LinkedHashMap<>();
        for (ExposureRecord e : exposures.findAll()) {
            String bk = e.getGroupRef() != null && !e.getGroupRef().isBlank()
                    ? e.getGroupRef() : e.getCounterpartyRef();
            byBorrower.computeIfAbsent(bk, k -> new ArrayList<>()).add(e);
        }

        RulePackDto crilcFallback = new RulePackDto("fallback_crilc", 0, Map.of());
        List<CrilcBorrowerLine> recs = new ArrayList<>();
        for (Map.Entry<String, List<ExposureRecord>> en : byBorrower.entrySet()) {
            List<ExposureRecord> exps = en.getValue();
            ExposureRecord any = exps.get(0);
            RulePackDto pack = upstream.pack(any.getJurisdiction(), "PROVISIONING", crilcFallback);
            double threshold = pack.number("crilc_exposure_threshold", Double.MAX_VALUE);
            double aggregate = exps.stream().mapToDouble(ExposureRecord::getEad).sum();

            String worstIrac = "STANDARD", worstStage = "STAGE_1", worstSma = "NONE";
            int maxDpd = 0;
            for (ExposureRecord e : exps) {
                maxDpd = Math.max(maxDpd, e.getDaysPastDue());
                EclResult ecl = ecls.findFirstByApplicationReferenceOrderByCreatedAtDesc(e.getApplicationReference())
                        .orElse(null);
                if (ecl == null) continue;
                worstIrac = worse(IRAC_ORDER, worstIrac, ecl.getIracClass());
                worstStage = worse(STAGE_ORDER, worstStage, ecl.getStage());
                worstSma = worse(SMA_ORDER, worstSma, ecl.getSmaClass());
            }
            boolean large = aggregate >= threshold;
            boolean reportable = !"NONE".equals(worstSma) || "STAGE_3".equals(worstStage)
                    || !"STANDARD".equals(worstIrac);
            if (!large || !reportable) continue;
            recs.add(new CrilcBorrowerLine(en.getKey(), any.getCounterpartyName(), any.getJurisdiction(),
                    round2(aggregate), worstIrac, worstSma, maxDpd, any.getCurrency(), asOf));
        }
        // Stable ordering so the same book always yields byte-identical records.
        recs.sort(java.util.Comparator.comparing(CrilcBorrowerLine::borrowerRef,
                java.util.Comparator.nullsLast(java.util.Comparator.naturalOrder())));

        Export.Envelope<CrilcBorrowerLine> env =
                Export.Envelope.of(DownstreamSystem.CRILC, "LARGE_CREDIT", key, VERSION, recs);
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) {
            // Deterministic refresh: rewrite the day's batch from the current book, in place (same
            // id). No new report-due notification — that stays idempotent per as-of day.
            existing.setRecordCount(env.recordCount());
            existing.setEnvelope(mapper.convertValue(env, new TypeReference<Map<String, Object>>() {}));
            existing.setGeneratedBy(actor);
            ExportBatch saved = batches.save(existing);
            audit.engine("EXPORT_REGENERATED", "ExportBatch", String.valueOf(saved.getId()),
                    "CRILC LARGE_CREDIT feed refreshed — %d record(s)".formatted(env.recordCount()),
                    Map.of("destination", "CRILC", "feedType", "LARGE_CREDIT",
                            "records", env.recordCount(), "idempotencyKey", key));
            return saved;
        }
        ExportBatch batch = persist(env, asOf, actor);
        if (!recs.isEmpty()) {
            try {
                notifications.enqueue(new NotificationService.Enqueue("CRILC_REPORT_DUE", "CRILC_REPORT_DUE",
                        "ExportBatch", String.valueOf(batch.getId()), "asof:" + asOf, null,
                        Map.of("asOf", asOf, "count", recs.size()), null), actor);
            } catch (Exception e) {
                // notification failures never break the export
            }
        }
        return batch;
    }

    /** Returns whichever of {@code current}/{@code candidate} ranks worse in the ordered severity list. */
    private String worse(List<String> order, String current, String candidate) {
        if (candidate == null) return current;
        int ci = order.indexOf(current), ni = order.indexOf(candidate);
        return ni > ci ? candidate : current;
    }

    // ===================================================================================
    // Ready APIs — standard downstream pushes for RATING · CREDIT PROPOSAL · LIMITS · RAROC
    // ===================================================================================
    //
    // These four differ from ERM / Finance-GL / CPR / CRILC in ONE crucial way: the figures they
    // carry are NOT portfolio-service's own. portfolio-service owns the booked exposure and
    // nothing else, so each feed QUOTES its source of truth over RestClient and copies the value
    // verbatim — unrounded, never re-derived:
    //
    //     rating + capital       -> risk-service      GET /api/risk/{ref}            (riskSummary)
    //     RAROC (pricing)        -> risk-service      GET /api/risk/{ref}            (riskSummary)
    //     credit proposal        -> decision-service  GET /api/decisions/{ref}/credit-proposal (+ /{ref})
    //     sanctioned limit tree  -> limit-service      GET /api/limits/by-application
    //
    // Every one of those reads FAILS LOUD (PortfolioUpstreamClient#riskSummary and
    // DownstreamFeedClient): an unreachable upstream raises 502 and NO batch is persisted, because
    // a downstream risk system cannot tell a genuinely empty reporting day from a Helix outage —
    // a short file is a lie, a failure is merely retried.
    //
    // SCOPE — the population is the BOOKED BOOK, the same anchor the existing four feeds use, so
    // every batch of one as-of day describes one consistent set of obligors. Two consequences are
    // deliberate and documented rather than hidden: a sanctioned-but-not-yet-booked deal has no
    // line (pushing pre-booking structure is limit-service's own concern), and the credit-proposal
    // feed therefore reports approvals only — a DECLINED proposal never becomes an exposure, and
    // enumerating those needs an all-proposals endpoint decision-service does not expose today.
    //
    // AS-OF SEMANTICS — each feed is a FIRST-CALL-OF-DAY snapshot: the batch is built once per
    // as-of day and every later call that day returns it unchanged (the idempotency guarantee of
    // the export contract). A deal booked after the day's push therefore lands in tomorrow's
    // batch, not today's. CRILC deliberately behaves differently (it refreshes in place) because
    // it is a supervisory return where a late-qualifying borrower must not be missed.
    //
    // The upstream fan-out happens BEFORE any write; only then is the batch persisted, inside the
    // short txTemplate transaction (never a @Transactional method — see txTemplate above).

    /**
     * RATING feed — the authoritative rating of record (grade / PD / LGD / EAD) plus the capital
     * result computed from it, one line per booked exposure, quoted from risk-service. Idempotent
     * per as-of day.
     *
     * <p>A booked exposure with NO rating upstream is REFUSED (502), not skipped. Booking already
     * requires a rating to exist ({@code PortfolioService.register} rejects otherwise), so its
     * absence means risk-service answered with something this feed cannot quote — a book/risk
     * divergence. Dropping that obligor would ship a rating feed that mis-states the book, so the
     * refusal names the offending reference and the operator fixes the divergence.</p>
     */
    public ExportBatch generateRating(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "ERM:OBLIGOR_RATING:" + asOf;
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<RatingRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            String ref = e.getApplicationReference();
            RiskSummaryDto risk = riskOfRecord(ref);                 // ONE read: rating + capital
            RatingDto r = risk.rating();
            if (r == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "risk-service holds no authoritative rating for booked exposure " + ref
                                + " — RATING export refused rather than shipping a short feed");
            }
            CapitalDto c = risk.capital();
            recs.add(new RatingRecord(e.getCounterpartyRef(), e.getCounterpartyName(), ref,
                    e.getJurisdiction(), e.getSegment(), r.finalGrade(), e.getOriginationGrade(),
                    r.pd(), r.lgd(), r.ead(),
                    c == null ? null : c.rwa(), c == null ? null : c.capitalRequired(),
                    c == null ? null : c.exposureClass(), e.getCurrency(), asOf));
        }
        recs.sort(Comparator.comparing(RatingRecord::applicationRef, nullsLastNatural()));
        return persistInOwnTx(Export.Envelope.of(DownstreamSystem.ERM, "OBLIGOR_RATING", key, VERSION, recs),
                asOf, actor);
    }

    /**
     * CREDIT PROPOSAL feed — one line per credit proposal of record with the named-human decision
     * taken on it, quoted from decision-service, pushed back to the originating CRM. Idempotent
     * per as-of day.
     *
     * <p>The proposal is the anchor: a booked deal with no generated proposal contributes no line
     * (a genuine 404, not an outage). The decision block is quoted when a decision has been routed
     * and left null while the deal is still pending — the feed never infers an outcome.</p>
     */
    public ExportBatch generateCreditProposal(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "CRM:CREDIT_PROPOSAL:" + asOf;
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<CreditProposalRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            String ref = e.getApplicationReference();
            ProposalOfRecord p = feeds.proposal(ref);                // null = none generated (404)
            if (p == null) continue;
            DecisionOfRecord d = feeds.decisionOfRecord(ref);        // null = not routed yet (404)
            recs.add(new CreditProposalRecord(ref, e.getCounterpartyRef(), e.getCounterpartyName(),
                    p.id(), p.version(), p.format(), p.generatedBy(), p.generatedAt(),
                    d == null ? null : d.requiredAuthority(), d == null ? null : d.status(),
                    d == null ? null : d.outcome(), d == null ? null : d.decidedBy(),
                    d == null ? null : d.deciderRole(), d == null ? null : d.decidedAt(),
                    d == null ? null : d.amount(), d == null ? null : d.currency(),
                    d == null ? null : d.finalGrade(), d == null ? null : d.raroc(), asOf));
        }
        recs.sort(Comparator.comparing(CreditProposalRecord::applicationRef, nullsLastNatural()));
        return persistInOwnTx(Export.Envelope.of(DownstreamSystem.CRM, "CREDIT_PROPOSAL", key, VERSION, recs),
                asOf, actor);
    }

    /**
     * LIMITS feed — one line per node of the sanctioned limit tree (obligor root, facilities,
     * sub-limits) of every booked deal, quoted from limit-service, pushed to core banking so the
     * product processors enforce exactly the Helix structure. Idempotent per as-of day.
     *
     * <p>{@code parentRef} is resolved by looking the parent id up inside the SAME quoted tree — a
     * lookup, not a re-derivation — so the hierarchy travels downstream without leaking Helix
     * primary keys. A deal with no tree built contributes no line. This is the widest feed (one
     * row per limit NODE, not per obligor); {@code ExportBatch.envelope} declares
     * {@code varchar(200000)} but SQLite does not enforce a varchar length, so the envelope is
     * stored in full.</p>
     */
    public ExportBatch generateLimits(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "CORE_BANKING:LIMIT_SANCTION:" + asOf;
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<LimitLineRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            List<LimitLine> tree = feeds.limitTree(e.getApplicationReference());   // 502 on outage
            Map<Long, String> refById = new HashMap<>();
            for (LimitLine n : tree) {
                if (n.id() != null) refById.put(n.id(), n.reference());
            }
            for (LimitLine n : tree) {
                recs.add(new LimitLineRecord(n.reference(), n.cif(), n.applicationRef(), n.facilityRef(),
                        n.level(), n.parentId() == null ? null : refById.get(n.parentId()), n.code(),
                        n.productType(), n.classification(), n.revolving(), n.fungible(),
                        n.interchangeableGroup(), n.sanctionedAmount(), n.baseAmount(), n.outstanding(),
                        n.cumulativeDrawn(), n.reserved(), n.currency(), n.status(), n.expiryDate(), asOf));
            }
        }
        // Stable sort by deal only — List.sort is stable, so limit-service's own level/ordinal
        // ordering within each tree survives untouched.
        recs.sort(Comparator.comparing(LimitLineRecord::applicationRef, nullsLastNatural()));
        return persistInOwnTx(
                Export.Envelope.of(DownstreamSystem.CORE_BANKING, "LIMIT_SANCTION", key, VERSION, recs),
                asOf, actor);
    }

    /**
     * COLLATERAL feed (Theme Q) — one line per collateral of every booked deal, quoted from origination-service's own
     * reads ({@code GET /api/applications/{ref}/collaterals}, and {@code /facilities} only to look a facility id up to
     * its reference), pushed to core banking's collateral register. Idempotent per as-of day: the first call is the
     * day's snapshot, as for LIMITS.
     *
     * <p>Every value is origination's, verbatim and in its own type ({@code marketValue} and {@code haircut} stay
     * doubles; a collateral with no currency is null, never the deal's). {@code facilityBasis}: a null facility id is
     * {@code DEAL_LEVEL}; an id the facilities read does not hold is {@code UNRESOLVED} with a null reference, never
     * guessed. Free text that may be personal is never read (see {@link CollateralOfRecord}). Fails loud: any read
     * failure, a 404 included, is 502 and no batch is persisted.</p>
     */
    public ExportBatch generateCollateral(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "CORE_BANKING:COLLATERAL_REGISTER:" + asOf;
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<CollateralLineRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            String ref = e.getApplicationReference();
            List<CollateralOfRecord> cols = feeds.collaterals(ref);              // 502 on any failure
            if (cols.isEmpty()) continue;
            Map<Long, String> facilityRefById = new HashMap<>();
            for (FacilityRef f : feeds.facilities(ref)) {                       // 502 on any failure
                if (f.id() != null) facilityRefById.put(f.id(), f.reference());
            }
            for (CollateralOfRecord c : cols) {
                String basis;
                String facilityRef = null;
                if (c.facilityId() == null) {
                    basis = "DEAL_LEVEL";
                } else if (facilityRefById.containsKey(c.facilityId())) {
                    basis = "FACILITY";
                    facilityRef = facilityRefById.get(c.facilityId());
                } else {
                    basis = "UNRESOLVED";
                }
                recs.add(new CollateralLineRecord(c.id(), ref, e.getCounterpartyRef(), facilityRef, basis,
                        c.collateralType(), c.currency(), c.marketValue(), c.valuationDate(), c.valuationSource(),
                        c.haircut(), c.perfectionStatus(), c.perfectionDate(), c.chargeRanking(),
                        c.priorChargeStatus(), c.registryAssetId(), c.instrumentRef(), c.instrumentQuantity(),
                        c.insurancePolicyRef(), c.insuranceExpiry(), asOf));
            }
        }
        // Stable order: by deal, then by origination's collateral id.
        recs.sort(Comparator.comparing(CollateralLineRecord::applicationRef, nullsLastNatural())
                .thenComparing(CollateralLineRecord::collateralId, Comparator.nullsLast(Comparator.naturalOrder())));
        return persistInOwnTx(
                Export.Envelope.of(DownstreamSystem.CORE_BANKING, "COLLATERAL_REGISTER", key, VERSION, recs),
                asOf, actor);
    }

    /**
     * RAROC feed — the risk-adjusted-return figures of record per booked deal, quoted from
     * risk-service's authoritative {@code PricingResult} (never the advisory optimiser's, never a
     * concession proposal's). Idempotent per as-of day.
     *
     * <p>A booked deal that was never priced has no RAROC of record to quote and contributes no
     * line — booking deliberately does not require pricing, so that is a genuine state rather than
     * an outage.</p>
     */
    public ExportBatch generateRaroc(String actor) {
        String asOf = LocalDate.now().toString();
        String key = "EDW:RAROC_PERFORMANCE:" + asOf;
        ExportBatch existing = batches.findByIdempotencyKey(key).orElse(null);
        if (existing != null) return existing;

        List<RarocRecord> recs = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            String ref = e.getApplicationReference();
            PricingDto p = riskOfRecord(ref).pricing();              // 502 on outage
            if (p == null) continue;
            recs.add(new RarocRecord(ref, e.getCounterpartyRef(), e.getCounterpartyName(), e.getSegment(),
                    p.recommendedRate(), p.raroc(), p.hurdleRaroc(), p.belowHurdle(), p.expectedLoss(),
                    p.capitalCharge(), p.costOfFundsAmount(), p.opexAmount(), p.ead(), e.getCurrency(), asOf));
        }
        recs.sort(Comparator.comparing(RarocRecord::applicationRef, nullsLastNatural()));
        return persistInOwnTx(Export.Envelope.of(DownstreamSystem.EDW, "RAROC_PERFORMANCE", key, VERSION, recs),
                asOf, actor);
    }

    /**
     * risk-service's rating / capital / pricing of record for one deal. {@code riskSummary} already
     * raises {@code BAD_GATEWAY} on an outage; this adds the null-body guard, so an upstream that
     * answers 200 with no body can never be mistaken for "this deal has no rating".
     */
    private RiskSummaryDto riskOfRecord(String applicationRef) {
        RiskSummaryDto rs = upstream.riskSummary(applicationRef);
        if (rs == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "risk-service returned an empty risk summary for " + applicationRef
                            + " — export refused rather than shipping a short feed");
        }
        return rs;
    }

    /** Null-safe natural ordering, so a stable record order never depends on a non-null reference. */
    private static Comparator<String> nullsLastNatural() {
        return Comparator.nullsLast(Comparator.naturalOrder());
    }

    /**
     * Persists a quoting feed's batch in its OWN short transaction, opened only after every
     * upstream read has completed (see {@link #txTemplate}). The idempotency key is re-checked
     * inside that transaction: with Hikari pool-size 1 the write transaction is the service's write
     * mutex, so a second concurrent call for the same as-of day returns the committed batch instead
     * of inserting a duplicate — which would both double-ship the feed and, since
     * {@code findByIdempotencyKey} returns an {@code Optional}, 500 every later call that day.
     */
    private ExportBatch persistInOwnTx(Export.Envelope<?> env, String asOf, String actor) {
        return txTemplate.execute(status -> {
            // G1: on PostgreSQL the pool is not the write mutex; the (feed, as-of) lock is. No-op on SQLite.
            keyedLock.lock("export-batch", env.idempotencyKey());
            return batches.findByIdempotencyKey(env.idempotencyKey()).orElseGet(() -> persist(env, asOf, actor));
        });
    }

    // --------------------------------------------------- reads

    @Transactional(readOnly = true)
    public List<ExportBatch> list(String destination) {
        return destination == null ? batches.findAllByOrderByIdDesc()
                : batches.findByDestinationOrderByIdDesc(destination.toUpperCase());
    }

    @Transactional(readOnly = true)
    public ExportBatch get(Long id) {
        return batches.findById(id).orElseThrow(() -> ApiException.notFound("No export batch: " + id));
    }

    // --------------------------------------------------- helpers

    private ExportBatch persist(Export.Envelope<?> env, String asOf, String actor) {
        ExportBatch b = new ExportBatch();
        b.setDestination(env.destination().name());
        b.setFeedType(env.feedType());
        b.setIdempotencyKey(env.idempotencyKey());
        b.setAsOf(asOf);
        b.setRecordCount(env.recordCount());
        b.setStatus("GENERATED");
        b.setGeneratedBy(actor);
        b.setEnvelope(mapper.convertValue(env, new TypeReference<Map<String, Object>>() {
        }));
        ExportBatch saved = batches.save(b);
        audit.engine("EXPORT_GENERATED", "ExportBatch", String.valueOf(saved.getId()),
                "%s %s feed — %d record(s)".formatted(env.destination(), env.feedType(), env.recordCount()),
                Map.of("destination", env.destination().name(), "feedType", env.feedType(),
                        "records", env.recordCount(), "idempotencyKey", env.idempotencyKey()));
        return saved;
    }

    private String glAccount(String stage) {
        return switch (stage == null ? "" : stage) {
            case "STAGE_1" -> "GL-PROV-ECL-12M";
            case "STAGE_2" -> "GL-PROV-ECL-LIFETIME-PERFORMING";
            case "STAGE_3" -> "GL-PROV-ECL-LIFETIME-NPA";
            default -> "GL-PROV-ECL-UNSTAGED";
        };
    }

    private double coerce(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        try {
            return v == null ? 0.0 : Double.parseDouble(String.valueOf(v));
        } catch (NumberFormatException e) {
            return 0.0;
        }
    }

    private double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
