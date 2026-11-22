package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.BookFxClient;
import com.helix.portfolio.client.BookFxClient.FxSnapshot;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.client.PortfolioUpstreamClient.CreditInputsDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.RiskSummaryDto;
import com.helix.portfolio.client.PortfolioUpstreamClient.RulePackDto;
import com.helix.portfolio.dto.Dtos.ConcentrationLine;
import com.helix.portfolio.dto.Dtos.ConcentrationView;
import com.helix.portfolio.dto.Dtos.PortfolioSummary;
import com.helix.portfolio.dto.Dtos.StressOutcome;
import com.helix.portfolio.dto.Dtos.StressResult;
import com.helix.portfolio.dto.Dtos.StressScenario;
import com.helix.portfolio.entity.EclResult;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.EclResultRepository;
import com.helix.portfolio.repo.EwsSignalRepository;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Book-level portfolio management (PRD §12): exposure registration, ECL/provisioning,
 * concentration vs limits, and stress testing. All computation is deterministic.
 */
@Service
public class PortfolioService {

    private static final Logger log = LoggerFactory.getLogger(PortfolioService.class);

    private final ExposureRecordRepository exposures;
    private final EclResultRepository eclResults;
    private final EwsSignalRepository signals;
    private final EclEngine eclEngine;
    private final EwsService ews;
    private final RarocTrackingService raroc;
    private final PortfolioUpstreamClient upstream;
    private final AuditService audit;
    private final BookFxClient fx;
    /** The currency the global summary and stress state their single figures in (named in the response). */
    private final String reportingCurrency;
    /** Jurisdiction to the currency its EXPOSURE_LIMITS capital_base is stated in (mirrors decision routing). */
    private final Map<String, String> jurisdictionCurrency;

    public PortfolioService(ExposureRecordRepository exposures, EclResultRepository eclResults,
                            EwsSignalRepository signals, EclEngine eclEngine, EwsService ews,
                            RarocTrackingService raroc, PortfolioUpstreamClient upstream, AuditService audit,
                            BookFxClient fx,
                            @Value("${helix.portfolio.reporting-currency:INR}") String reportingCurrency,
                            @Value("${helix.portfolio.jurisdiction-currency:IN-RBI=INR,AE-CBUAE=AED}") String jurisdictionCurrency) {
        this.fx = fx;
        this.reportingCurrency = BookFxClient.norm(reportingCurrency) == null ? "INR" : BookFxClient.norm(reportingCurrency);
        this.jurisdictionCurrency = parseJurisdictionCurrency(jurisdictionCurrency);
        this.exposures = exposures;
        this.eclResults = eclResults;
        this.signals = signals;
        this.eclEngine = eclEngine;
        this.ews = ews;
        this.raroc = raroc;
        this.upstream = upstream;
        this.audit = audit;
    }

    // --------------------------------------------------------------- exposures

    @Transactional
    public ExposureRecord register(String reference, int daysPastDue, String actor) {
        CreditInputsDto inputs = upstream.creditInputs(reference);
        RiskSummaryDto risk = upstream.riskSummary(reference);
        if (risk.rating() == null) {
            throw ApiException.conflict("Cannot book exposure: no rating exists for " + reference);
        }
        ExposureRecord e = exposures.findByApplicationReference(reference).orElseGet(ExposureRecord::new);
        e.setApplicationReference(reference);
        e.setCounterpartyRef(inputs.counterpartyRef());
        e.setCounterpartyName(inputs.counterpartyName());
        e.setJurisdiction(inputs.jurisdiction());
        e.setSegment(inputs.segment());
        // D6: book the real counterparty sector (from origination credit-inputs); fall back to the
        // segment only when a deal carries no sector, preserving legacy behaviour.
        e.setSector(inputs.sector() != null && !inputs.sector().isBlank() ? inputs.sector() : inputs.segment());
        e.setFacilityType(inputs.facilityType());
        e.setTenorMonths(inputs.tenorMonths());
        e.setGroupRef(upstream.groupRefFor(inputs.counterpartyRef()));
        e.setFinalGrade(risk.rating().finalGrade());
        // Origination-grade snapshot: set ONCE on the first booking, never overwritten on a
        // re-register (e is the loaded row on re-book, a fresh entity on first book).
        if (e.getOriginationGrade() == null) {
            e.setOriginationGrade(risk.rating().finalGrade());
        }
        // Collateral snapshot for the RBI doubtful secured/unsecured provisioning split.
        e.setCollateralValue(inputs.collateralValue());
        e.setSecured(inputs.secured());
        e.setPd(risk.rating().pd());
        e.setLgd(risk.rating().lgd());
        e.setEad(risk.rating().ead());
        e.setRwa(risk.capital() == null ? 0.0 : risk.capital().rwa());
        e.setCapitalRequired(risk.capital() == null ? 0.0 : risk.capital().capitalRequired());
        e.setCurrency(inputs.currency());
        e.setDaysPastDue(daysPastDue);
        ExposureRecord saved = exposures.save(e);
        audit.human(actor, "EXPOSURE_BOOKED", "Application", reference,
                "Booked %s exposure %.0f, grade %s".formatted(inputs.segment(), saved.getEad(), saved.getFinalGrade()),
                Map.of("ead", saved.getEad(), "grade", saved.getFinalGrade()));
        // Capture the projected-RAROC snapshot at the moment of booking — closes the loop
        // for projected-vs-actual tracking over the life of the facility (PRD §7).
        if (risk.pricing() != null) {
            raroc.snapshotOrigination(reference, actor);
        }
        return saved;
    }

    @Transactional(readOnly = true)
    public List<ExposureRecord> exposures() {
        List<ExposureRecord> all = exposures.findAll();
        // Attach the (transient) ECL stage so the dashboard can drill an IFRS-9 stage down to its
        // exposures. Uses the SAME deterministic eclEngine.compute(e, pack) the summary uses, so the
        // drill-down counts match the staging card. Pack resolved once per jurisdiction; best-effort
        // (a compute failure leaves stage null and never fails the list).
        java.util.Map<String, RulePackDto> packByJur = new java.util.HashMap<>();
        for (ExposureRecord e : all) {
            String jur = e.getJurisdiction() == null ? "" : e.getJurisdiction();
            try {
                RulePackDto pack = packByJur.computeIfAbsent(jur,
                        k -> upstream.pack(e.getJurisdiction(), "PROVISIONING", fallbackProvisioning(e.getJurisdiction())));
                e.setStage(eclEngine.compute(e, pack).getStage());
            } catch (Exception ex) {
                e.setStage(null);
            }
        }
        return all;
    }

    @Transactional(readOnly = true)
    public ExposureRecord exposure(String reference) {
        return exposures.findByApplicationReference(reference)
                .orElseThrow(() -> ApiException.notFound("No booked exposure for " + reference));
    }

    // --------------------------------------------------------------------- ECL

    @Transactional
    public EclResult computeEcl(String reference, String actor) {
        ExposureRecord e = exposure(reference);
        RulePackDto pack = upstream.pack(e.getJurisdiction(), "PROVISIONING", fallbackProvisioning(e.getJurisdiction()));
        PortfolioUpstreamClient.RestructureContextDto rc = upstream.restructureContext(reference);
        EclResult result = eclEngine.compute(e, pack,
                new EclEngine.RestructureContext(rc.restructured(), rc.restructuredAt()));
        EclResult saved = eclResults.save(result);
        audit.engine("ECL_COMPUTED", "Application", reference,
                "Stage %s, ECL %.0f, IRAC %.0f, reported %.0f (%s) per %s v%d".formatted(
                        saved.getStage(), saved.getEcl(), saved.getIracProvision(), saved.getReportedProvision(),
                        saved.getReportedProvisionPolicy(), pack.code(), pack.version()),
                Map.of("stage", saved.getStage(), "ecl", saved.getEcl(),
                        "reportedProvision", saved.getReportedProvision()));
        return saved;
    }

    @Transactional(readOnly = true)
    public EclResult latestEcl(String reference) {
        return eclResults.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElseThrow(() -> ApiException.notFound("No ECL computed for " + reference));
    }

    @Transactional
    public PortfolioSummary summary() {
        return summary(null);
    }

    /**
     * The book summary. Every money aggregate is kept per currency first. The single figures (totalEad,
     * totalRwa, totalReportedProvision, provisionByStage) are then stated in one currency under
     * {@link BookMoney}'s rule: the book's own currency when it holds one, else {@code reportingCurrency}
     * (the request's, or the configured {@code helix.portfolio.reporting-currency}) at limit-service's
     * governed FX, else null with a warning. They used to add INR, AED and USD amounts as if they were one unit.
     */
    @Transactional
    public PortfolioSummary summary(String requestedReportingCurrency) {
        String reporting = BookMoney.reportingCurrency(requestedReportingCurrency, reportingCurrency);
        List<ExposureRecord> all = exposures.findAll();
        Map<String, Long> countByCcy = new TreeMap<>();
        Map<String, Double> eadByCcy = new TreeMap<>();
        Map<String, Double> rwaByCcy = new TreeMap<>();
        Map<String, Double> provisionByCcy = new TreeMap<>();
        Map<String, Long> byStage = new TreeMap<>();
        Map<String, Map<String, Double>> provisionByStageCcy = new TreeMap<>();

        for (ExposureRecord e : all) {
            String ccy = BookMoney.ccyOf(e);
            countByCcy.merge(ccy, 1L, Long::sum);
            eadByCcy.merge(ccy, e.getEad(), Double::sum);
            rwaByCcy.merge(ccy, e.getRwa(), Double::sum);
            RulePackDto pack = upstream.pack(e.getJurisdiction(), "PROVISIONING", fallbackProvisioning(e.getJurisdiction()));
            EclResult ecl = eclEngine.compute(e, pack);
            provisionByCcy.merge(ccy, ecl.getReportedProvision(), Double::sum);
            byStage.merge(ecl.getStage(), 1L, Long::sum);
            provisionByStageCcy.computeIfAbsent(ecl.getStage(), k -> new TreeMap<>())
                    .merge(ccy, ecl.getReportedProvision(), Double::sum);
        }
        BookMoney.Basis basis = BookMoney.basis(countByCcy.keySet(), reporting, fx::snapshot);
        Map<String, Double> provisionByStage = new TreeMap<>();
        provisionByStageCcy.forEach((stage, byCcy) -> provisionByStage.put(stage, basis.total(byCcy)));
        long openSignals = signals.findByStatusOrderByScoreDesc("OPEN").size();
        return new PortfolioSummary(all.size(), basis.total(eadByCcy), basis.total(rwaByCcy),
                basis.total(provisionByCcy), byStage, provisionByStage, openSignals,
                reporting, basis.totalsCurrency(), basis.basis(), countByCcy,
                BookMoney.rounded(eadByCcy), BookMoney.rounded(rwaByCcy), BookMoney.rounded(provisionByCcy),
                BookMoney.roundedNested(provisionByStageCcy), basis.evidence(),
                basis.warnings(countByCcy, "the book total"));
    }

    // ----------------------------------------------------------- concentration

    /**
     * Name / sector / segment concentration against the jurisdiction's EXPOSURE_LIMITS. The pack's
     * {@code capital_base} is a figure in the jurisdiction's currency ({@link #jurisdictionCurrency}), so each
     * exposure's EAD is converted into that currency at limit-service's governed FX BEFORE anything is
     * aggregated. Shares, utilisations and breaches are then computed in one unit, and the breach text is
     * written in that currency. An exposure whose currency has no governed rate is excluded and named in
     * {@code warnings} / {@code excludedExposures}. It is never added as if it were in the jurisdiction's
     * currency, which is what the old sum did (a USD 5 M deal counted as 5 M rupees).
     *
     * <p>Scope is unchanged: every booked exposure is considered, whatever its jurisdiction. Whether a
     * jurisdiction's view should cover only its own exposures is a policy question for the owner.</p>
     */
    @Transactional(readOnly = true)
    public ConcentrationView concentration(String jurisdiction) {
        List<ExposureRecord> all = exposures.findAll();
        RulePackDto limits = upstream.pack(jurisdiction, "EXPOSURE_LIMITS", fallbackLimits());
        double capitalBase = limits.number("capital_base", 50_000_000_000d);
        double singleNamePct = limits.number("single_name_pct_capital", 0.15);
        double sectorPct = limits.number("sector_cap_pct_portfolio", 0.20);

        FxSnapshot[] read = new FxSnapshot[1];
        java.util.function.Supplier<FxSnapshot> snap = () -> {
            if (read[0] == null) read[0] = fx.snapshot();
            return read[0];
        };
        String[] ccySource = new String[1];
        String ccy = jurisdictionCurrency(limits, jurisdiction, snap, ccySource);

        Map<String, Double> rawByCcy = new TreeMap<>();
        Map<String, Long> countByCcy = new TreeMap<>();
        Map<String, Double> ratesUsed = new TreeMap<>();
        java.util.Set<String> missing = new java.util.TreeSet<>();
        List<ExposureRecord> covered = new ArrayList<>();
        Map<ExposureRecord, Double> converted = new java.util.IdentityHashMap<>();
        List<String> excluded = new ArrayList<>();
        boolean allNative = true;
        for (ExposureRecord e : all) {
            String c = BookMoney.ccyOf(e);
            rawByCcy.merge(c, e.getEad(), Double::sum);
            countByCcy.merge(c, 1L, Long::sum);
            Double rate = ccy == null || BookMoney.UNSTATED.equals(c) ? null
                    : c.equals(ccy) ? Double.valueOf(1.0) : snap.get().rate(c, ccy);
            if (rate == null) {
                missing.add(c);
                excluded.add(e.getApplicationReference() + " (" + e.getCounterpartyName() + ", " + c + " "
                        + round(e.getEad()) + ")");
                continue;
            }
            if (!c.equals(ccy)) {
                allNative = false;
                ratesUsed.put(c, rate);
            }
            covered.add(e);
            converted.put(e, e.getEad() * rate);
        }
        String basis = !missing.isEmpty() ? BookMoney.FX_UNAVAILABLE
                : allNative ? BookMoney.SINGLE_CURRENCY : BookMoney.FX_CONVERTED;

        double total = covered.stream().mapToDouble(converted::get).sum();
        Map<String, Double> byName = aggregate(covered, converted, ExposureRecord::getCounterpartyName);
        Map<String, Double> bySector = aggregate(covered, converted, ExposureRecord::getSector);
        Map<String, Double> bySegment = aggregate(covered, converted, ExposureRecord::getSegment);

        List<String> breaches = new ArrayList<>();
        List<ConcentrationLine> nameLines = limitLines(byName, total, capitalBase, singleNamePct, true, breaches, "Single-name", ccy);
        List<ConcentrationLine> sectorLines = limitLines(bySector, total, total, sectorPct, false, breaches, "Sector", ccy);
        List<ConcentrationLine> segmentLines = limitLines(bySegment, total, total, sectorPct, false, breaches, "Segment", ccy);

        List<String> warnings = new ArrayList<>();
        if (ccy == null) {
            warnings.add("The currency " + jurisdiction + "'s EXPOSURE_LIMITS capital_base is stated in cannot be"
                    + " established (the pack names none, no default is configured for the jurisdiction, and"
                    + " limit-service's FX base could not be read), so no exposure is converted and none is assessed.");
        } else {
            for (String c : missing) {
                long n = countByCcy.getOrDefault(c, 0L);
                String held = n + " exposure" + (n == 1 ? "" : "s");
                if (BookMoney.UNSTATED.equals(c)) {
                    warnings.add(held + " state no currency and are excluded from the " + ccy + " concentration"
                            + " (no currency is assumed).");
                } else if (!snap.get().available()) {
                    warnings.add(held + " in " + c + " are excluded: limit-service's governed FX table could not be"
                            + " read (" + snap.get().unavailableReason() + "), so they cannot be converted into "
                            + ccy + ".");
                } else {
                    warnings.add(held + " in " + c + " are excluded: limit-service's governed FX table has no rate"
                            + " converting " + c + " into " + ccy + ". They are not added at an assumed rate.");
                }
            }
        }
        Map<String, Object> fxEvidence = null;
        if (read[0] != null) {
            fxEvidence = new LinkedHashMap<>();
            fxEvidence.put("source", BookFxClient.FX_SOURCE);
            fxEvidence.put("available", read[0].available());
            fxEvidence.put("base", read[0].base());
            fxEvidence.put("asOf", read[0].asOf());
            fxEvidence.put("snapshotVersion", read[0].snapshotVersion());
            fxEvidence.put("into", ccy);
            fxEvidence.put("ratesUsed", ratesUsed);
            fxEvidence.put("missingRates", new ArrayList<>(missing));
            if (read[0].unavailableReason() != null) fxEvidence.put("unavailableReason", read[0].unavailableReason());
        }

        return new ConcentrationView(jurisdiction, round(total), capitalBase,
                nameLines, sectorLines, segmentLines, breaches,
                ccy, ccySource[0], basis, BookMoney.rounded(rawByCcy), covered.size(), excluded.size(), excluded,
                fxEvidence, warnings);
    }

    /**
     * The currency a jurisdiction's EXPOSURE_LIMITS amounts are stated in, resolved the way decision-service
     * resolves the DoA matrix currency: the pack's own {@code currency} key, else the configured default for
     * the jurisdiction ({@code helix.portfolio.jurisdiction-currency}, the same defaults as
     * {@code helix.decision.doa.jurisdiction-currency}), else limit-service's FX base. Null when none of the
     * three can be read.
     */
    private String jurisdictionCurrency(RulePackDto pack, String jurisdiction,
                                        java.util.function.Supplier<FxSnapshot> snap, String[] source) {
        Map<String, Object> p = pack == null || pack.payload() == null ? Map.of() : pack.payload();
        Object declared = p.get("currency") != null ? p.get("currency") : p.get("capital_base_currency");
        String d = declared == null ? null : BookFxClient.norm(String.valueOf(declared));
        if (d != null) {
            source[0] = "PACK";
            return d;
        }
        String j = jurisdiction == null ? null : jurisdiction.trim().toUpperCase(Locale.ROOT);
        String byJurisdiction = j == null ? null : jurisdictionCurrency.get(j);
        if (byJurisdiction != null) {
            source[0] = "JURISDICTION_DEFAULT";
            return byJurisdiction;
        }
        FxSnapshot s = snap.get();
        if (s.available() && s.base() != null) {
            source[0] = "FX_BASE";
            return s.base();
        }
        source[0] = "UNRESOLVED";
        return null;
    }

    private static Map<String, String> parseJurisdictionCurrency(String spec) {
        Map<String, String> out = new LinkedHashMap<>();
        if (spec == null) return out;
        for (String pair : spec.split(",")) {
            int at = pair.indexOf('=');
            if (at <= 0) continue;
            String j = pair.substring(0, at).trim().toUpperCase(Locale.ROOT);
            String c = BookFxClient.norm(pair.substring(at + 1));
            if (!j.isEmpty() && c != null) out.put(j, c);
        }
        return out;
    }

    private List<ConcentrationLine> limitLines(Map<String, Double> agg, double total, double base,
                                               double limitPct, boolean vsCapital, List<String> breaches, String dim,
                                               String ccy) {
        double limitAmount = base * limitPct;
        List<ConcentrationLine> lines = new ArrayList<>();
        agg.forEach((key, exp) -> {
            double share = total > 0 ? exp / total : 0;
            double utilisation = limitAmount > 0 ? exp / limitAmount : 0;
            boolean breach = exp > limitAmount;
            if (breach) {
                breaches.add("%s limit breached: %s at %s vs limit %s".formatted(dim, key,
                        BookMoney.money(ccy, exp), BookMoney.money(ccy, limitAmount)));
            }
            String band = utilisation > 1.0 + 1e-6 ? "BREACH"
                    : utilisation >= 0.90 ? "WARNING"
                    : utilisation >= 0.80 ? "WATCH" : "NORMAL";
            lines.add(new ConcentrationLine(key, key, round(exp), round4(share), limitPct,
                    round(limitAmount), round4(utilisation), breach, band));
        });
        lines.sort((a, b) -> Double.compare(b.exposure(), a.exposure()));
        return lines;
    }

    /** Sum of each exposure's EAD already converted into the view's one currency, by {@code key}. */
    private Map<String, Double> aggregate(List<ExposureRecord> all, Map<ExposureRecord, Double> converted,
                                          java.util.function.Function<ExposureRecord, String> key) {
        Map<String, Double> m = new LinkedHashMap<>();
        for (ExposureRecord e : all) {
            m.merge(key.apply(e) == null ? "UNKNOWN" : key.apply(e), converted.get(e), Double::sum);
        }
        return m;
    }

    // ----------------------------------------------------------------- stress

    @Transactional(readOnly = true)
    public StressResult stress() {
        return stress(null);
    }

    /**
     * Book stress, per currency first. Each scenario's baseline / stressed ECL and stressed RWA is computed
     * over each currency's exposures alone ({@code outcomesByCurrency}). The book-level {@code outcomes} are
     * then stated in one currency under {@link BookMoney}'s rule (null when a rate is missing). They used to
     * add INR, AED and USD amounts as one unit.
     */
    @Transactional(readOnly = true)
    public StressResult stress(String requestedReportingCurrency) {
        String reporting = BookMoney.reportingCurrency(requestedReportingCurrency, reportingCurrency);
        List<ExposureRecord> all = exposures.findAll();
        List<StressScenario> scenarios = List.of(
                new StressScenario("BASELINE", 1.0, 0.0),
                new StressScenario("ADVERSE", 1.8, 0.05),
                new StressScenario("SEVERE", 3.0, 0.12));

        Map<String, Long> countByCcy = new TreeMap<>();
        Map<String, Double> baselineByCcy = new TreeMap<>();
        for (ExposureRecord e : all) {
            String c = BookMoney.ccyOf(e);
            countByCcy.merge(c, 1L, Long::sum);
            baselineByCcy.merge(c, e.getPd() * e.getLgd() * e.getEad(), Double::sum);
        }
        BookMoney.Basis basis = BookMoney.basis(countByCcy.keySet(), reporting, fx::snapshot);

        List<StressOutcome> outcomes = new ArrayList<>();
        Map<String, List<StressOutcome>> byCurrency = new TreeMap<>();
        for (StressScenario s : scenarios) {
            Map<String, Double> stressedEclByCcy = new TreeMap<>();
            Map<String, Double> stressedRwaByCcy = new TreeMap<>();
            for (ExposureRecord e : all) {
                String c = BookMoney.ccyOf(e);
                double pd = Math.min(1.0, e.getPd() * s.pdMultiplier());
                double lgd = Math.min(1.0, e.getLgd() + s.lgdAddOn());
                stressedEclByCcy.merge(c, pd * lgd * e.getEad(), Double::sum);
                // crude RWA sensitivity: scale with PD multiplier, capped.
                stressedRwaByCcy.merge(c, e.getRwa() * Math.min(2.5, Math.sqrt(s.pdMultiplier())), Double::sum);
            }
            Map<String, Double> increaseByCcy = new TreeMap<>();
            for (String c : countByCcy.keySet()) {
                double base = baselineByCcy.getOrDefault(c, 0.0);
                double stressed = stressedEclByCcy.getOrDefault(c, 0.0);
                increaseByCcy.put(c, stressed - base);
                byCurrency.computeIfAbsent(c, k -> new ArrayList<>()).add(new StressOutcome(s.name(), round(base),
                        round(stressed), round(stressed - base), round(stressedRwaByCcy.getOrDefault(c, 0.0))));
            }
            outcomes.add(new StressOutcome(s.name(), basis.total(baselineByCcy), basis.total(stressedEclByCcy),
                    basis.total(increaseByCcy), basis.total(stressedRwaByCcy)));
        }
        return new StressResult(outcomes, reporting, basis.totalsCurrency(), basis.basis(), byCurrency,
                basis.evidence(), basis.warnings(countByCcy, "the book's stressed ECL and RWA"));
    }

    // --------------------------------------------------------------- EWS proxy

    @Transactional
    public List<com.helix.portfolio.entity.EwsSignal> scan(String reference, String actor) {
        return ews.scan(exposure(reference));
    }

    @Transactional
    public List<com.helix.portfolio.entity.EwsSignal> scanAll(String actor) {
        List<com.helix.portfolio.entity.EwsSignal> all = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            all.addAll(ews.scan(e));
        }
        return all;
    }

    // ---- monitoring loop closure: EWS scan -> auto-escalate severe signals to collections ----

    /** One exposure's monitoring outcome. */
    public record SweepResult(String applicationReference, String counterpartyName,
                              int signalsRaised, boolean escalated, List<String> escalationSignals,
                              Long collectionsCaseId) {
    }

    /**
     * Closes the monitoring loop for one deal: run the EWS scan, then escalate qualifying
     * signals into a (SYSTEM, idempotent) collections case on decision-service. The
     * escalation bar is a SEVERE signal, a covenant breach, or 90+ DPD — the points at
     * which a deal stops being a watchlist item and becomes a workout. The case is a
     * shell; the actual workout (restructure / legal / write-off) stays human + DoA gated.
     */
    @Transactional
    public SweepResult monitorSweep(String reference, String actor) {
        ExposureRecord exp = exposure(reference);
        List<com.helix.portfolio.entity.EwsSignal> raised = ews.scan(exp);
        List<String> escalating = new ArrayList<>();
        for (com.helix.portfolio.entity.EwsSignal s : raised) {
            boolean severe = "SEVERE".equalsIgnoreCase(s.getSeverity());
            boolean covenant = "COVENANT_BREACH".equals(s.getSignalType());
            boolean badDpd = "DAYS_PAST_DUE".equals(s.getSignalType()) && exp.getDaysPastDue() >= 90;
            if (severe || covenant || badDpd) {
                escalating.add(s.getSignalType());
            }
        }
        Long caseId = null;
        if (!escalating.isEmpty()) {
            String trigger = "EWS: " + String.join(", ", escalating);
            // Covenant-only signals carry no overdue; DPD signals pass the days so the
            // case stages itself. The human enters the real overdue when working it.
            caseId = upstream.openCollectionsCase(reference, exp.getDaysPastDue(), 0.0, trigger);
        }
        audit.engine("MONITORING_SWEEP", "Application", reference,
                "Swept %s: %d signal(s)%s".formatted(reference, raised.size(),
                        escalating.isEmpty() ? "" : " — escalated to collections (" + String.join(", ", escalating) + ")"),
                Map.of("signals", raised.size(), "escalated", !escalating.isEmpty(),
                        "caseId", caseId == null ? "" : caseId));
        return new SweepResult(reference, exp.getCounterpartyName(), raised.size(),
                !escalating.isEmpty(), escalating, caseId);
    }

    @Transactional
    public List<SweepResult> monitorSweepAll(String actor) {
        List<SweepResult> out = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            out.add(monitorSweep(e.getApplicationReference(), actor));
        }
        return out;
    }

    // --------------------------------------------------------------- fallbacks

    /**
     * Provisioning fallback for ONE regime, used when config-service is unreachable.
     *
     * <p>This was a single global payload that omitted every IN-RBI-specific key, so during an
     * outage an Indian deal silently lost its restructure classification floor
     * ({@code restructure_npa_hold_months} read 0 = inert) — under-provisioning a restructured
     * account, which is the DANGEROUS direction for a provisioning fallback to fail in. The RBI
     * keys are regime-specific, so the fallback has to be too: their ABSENCE for AE-CBUAE is
     * correct (IFRS 9 has no such floor), while their absence for IN-RBI is a silent softening of
     * a supervisory rule.</p>
     *
     * <p>An unrecognised jurisdiction gets the RBI-style floor as well: over-provisioning an
     * unknown regime is recoverable, under-provisioning is not.</p>
     */
    private RulePackDto fallbackProvisioning(String jurisdiction) {
        String jur = jurisdiction == null ? "" : jurisdiction.trim().toUpperCase(java.util.Locale.ROOT);
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("sicr_dpd_stage2", 30);
        p.put("sicr_dpd_stage3", 90);
        p.put("ecl_macro_overlay", 1.10);
        p.put("irac_provision_rates",
                Map.of("STANDARD", 0.004, "SUB_STANDARD", 0.15, "DOUBTFUL", 0.40, "LOSS", 1.0));
        p.put("reported_provision_policy", "max(ecl,irac)");
        if (!"AE-CBUAE".equals(jur)) {
            // IN-RBI, and any regime we do not recognise: keep the restructure floor.
            p.put("restructure_npa_hold_months", 12);
            p.put("restructure_classification_floor", "SUB_STANDARD");
            if (!"IN-RBI".equals(jur)) {
                log.warn("No provisioning fallback is defined for jurisdiction '{}'; applying the "
                        + "RBI-style restructure floor because under-provisioning an unknown regime "
                        + "is the unsafe direction. Add this regime to fallbackProvisioning(..).",
                        jurisdiction);
            }
        }
        return new RulePackDto("fallback_provisioning", 0, p);
    }

    private RulePackDto fallbackLimits() {
        return new RulePackDto("fallback_limits", 0, Map.of(
                "single_name_pct_capital", 0.15, "connected_group_pct_capital", 0.25,
                "sector_cap_pct_portfolio", 0.20, "geography_cap_pct_portfolio", 0.30,
                "capital_base", 50_000_000_000d));
    }

    private double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private double round4(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }

}
