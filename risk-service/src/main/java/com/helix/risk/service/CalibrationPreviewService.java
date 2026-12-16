package com.helix.risk.service;

import com.fasterxml.jackson.databind.MapperFeature;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.fasterxml.jackson.databind.json.JsonMapper;
import com.helix.common.web.ApiException;
import com.helix.risk.client.RulePackReadClient;
import com.helix.risk.dto.CalibrationDtos.BelowHurdleIndicative;
import com.helix.risk.dto.CalibrationDtos.BookAsOf;
import com.helix.risk.dto.CalibrationDtos.CalibrationPreview;
import com.helix.risk.dto.CalibrationDtos.Evidence;
import com.helix.risk.dto.CalibrationDtos.GradeImpact;
import com.helix.risk.dto.CalibrationDtos.PackSide;
import com.helix.risk.dto.CalibrationDtos.Routing;
import com.helix.risk.dto.CalibrationDtos.RulePackView;
import com.helix.risk.dto.CalibrationDtos.Totals;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.PricingResult;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.PricingResultRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;

/**
 * Calibration Impact Preview — a READ-ONLY comparison of a candidate RATING_PD_MAP version against
 * the jurisdiction's active one, over the current book (the latest rating per deal, the same
 * population as {@code GET /ratings/book}).
 *
 * <p><b>It writes nothing.</b> No repository save, no audit event, no log above INFO; the same book and
 * packs give the same {@code previewHash}. It is safe for config-service to call server-to-server for
 * the model-risk signer's evidence — provided config calls it with NO transaction of its own open,
 * because this preview reads config-service back (pack, history, active pack, DOA_MATRIX) and a
 * config transaction held across the call would deadlock its one-connection pool.</p>
 *
 * <p><b>What it is not.</b> It does not validate the calibration: CPS holds no default-outcome
 * history, so it says so plainly ({@link Evidence}). And it describes what activation would do to
 * ratings produced AFTER it — activation itself moves no existing rating, price or booked exposure,
 * because every rating keeps the calibration it was rated under.</p>
 *
 * <p>Three phases, so no HTTP runs inside a transaction: (1) config-service reads, no transaction;
 * (2) one read-only transaction over the book; (3) pure arithmetic.</p>
 */
@Service
public class CalibrationPreviewService {

    static final String NO_RETROACTIVE_MOVEMENT = "Activating this candidate changes no existing rating, price or "
            + "booked exposure: every rating keeps the calibration it was rated under. Only ratings produced after "
            + "activation, or a separately audited re-rating, use it.";

    static final String EVIDENCE_STATEMENT = "No outcome-based discriminatory evidence: CPS holds no default-outcome "
            + "history for this calibration, so Gini, KS and AUC cannot be computed. A RATING_PD_MAP change moves no "
            + "grade, so a population-stability index over grades is unchanged by construction and is not evidence "
            + "either. This preview counts and re-prices the current book deterministically; it does not validate "
            + "the calibration.";

    static final String TIER_BASIS = "DOA_MATRIX tiers key on amount x final grade (DoaRouter.route); a "
            + "RATING_PD_MAP change moves no grade, so no deal changes tier";

    static final String HURDLE_BASIS = "indicative: RAROC at the stored price of record with the candidate EL; a "
            + "human re-price re-solves the rate to the hurdle";

    static final String AMOUNT_BASIS = "EAD and EL are summed in each deal's own currency, not FX-converted; "
            + "perGrade keys on finalGrade, the grade of record";

    private final RulePackReadClient packs;
    private final RatingTrailService trails;
    private final PricingResultRepository pricingResults;
    private final TransactionTemplate readOnly;
    private final JsonMapper canonical = JsonMapper.builder()
            .findAndAddModules()
            .configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true)
            .configure(MapperFeature.SORT_PROPERTIES_ALPHABETICALLY, true)
            .build();

    public CalibrationPreviewService(RulePackReadClient packs, RatingTrailService trails,
                                     PricingResultRepository pricingResults, PlatformTransactionManager txManager) {
        this.packs = packs;
        this.trails = trails;
        this.pricingResults = pricingResults;
        this.readOnly = new TransactionTemplate(txManager);
        this.readOnly.setReadOnly(true);
    }

    /** The book row the arithmetic needs, copied out of the read-only transaction. */
    private record BookRow(Long ratingId, String grade, double pd, double lgd, double ead,
                           boolean overridden, boolean escalated, String pinLabel, PriceRow price) {
    }

    /** The latest price of record for a deal, or null. */
    private record PriceRow(double capitalCharge, double recommendedRate, double ead, double opexAmount,
                            double costOfFundsAmount, double hurdleRaroc, Double breakdownPd, Double breakdownLgd) {
    }

    private record Book(List<BookRow> rows, int considered, Long maxRatingId, int excludedNoJurisdiction,
                        int excludedOtherJurisdiction) {
    }

    // =================================================================== the preview

    public CalibrationPreview preview(Long packId, String packCode, Integer version) {
        // ---- phase 1: config-service reads, NO transaction ----
        RulePackView candidate = resolveCandidate(packId, packCode, version);
        if (!PdCalibrationInspector.TYPE.equals(candidate.type())) {
            throw ApiException.badRequest("pack #" + candidate.id() + " is a " + candidate.type()
                    + ", not a RATING_PD_MAP — the Calibration Impact Preview applies to PD calibrations only");
        }
        String jur = candidate.jurisdiction();
        // A jurisdiction with no effective RATING_PD_MAP (e.g. a fresh sandbox line whose first version
        // is the candidate) is NOT an error: a new rating there today would price off the built-in
        // conservative table (ConfigClient's fallback), so that is the honest comparison — labelled.
        RulePackView active = null;
        try {
            active = packs.active(jur, PdCalibrationInspector.TYPE);
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.NOT_FOUND) {
                throw e;
            }
        }
        String activeBasis = active != null
                ? "ACTIVE_PACK: compared against the effective RATING_PD_MAP " + active.code() + " v" + active.version()
                : "NO_ACTIVE_PACK: " + jur + " has no effective RATING_PD_MAP, so a new rating there today takes the "
                + "built-in conservative PD table; the candidate is compared against that table";
        RulePackView doa = null;
        String doaNote = null;
        try {
            doa = packs.active(jur, "DOA_MATRIX");
        } catch (ApiException e) {
            doaNote = "DOA_MATRIX for " + jur + " could not be read (" + e.getMessage()
                    + "), so the deviation-escalation effect is not stated";
        }

        // ---- phase 2: one read-only transaction over the book ----
        Book book = readOnly.execute(st -> readBook(jur));

        // ---- phase 3: pure arithmetic ----
        RulePackDto cand = candidate.toDto();
        RulePackDto act = active != null ? active.toDto()
                : com.helix.risk.client.DefaultRulePacks.fallback(jur, PdCalibrationInspector.TYPE);
        boolean activeIsBuiltIn = active == null;
        List<GradeImpact> perGrade = new ArrayList<>();
        List<String> gradesWithPdChange = new ArrayList<>();
        List<String> gradesNotInCandidate = new ArrayList<>();
        int totalRatings = 0;
        double totalEad = 0;
        double totalElRecord = 0;
        double totalElActive = 0;
        double totalElCandidate = 0;
        boolean candidateTotalUnknown = false;
        for (String g : MasterScale.GRADES) {
            boolean activeServes = !activeIsBuiltIn && PdCalibrationInspector.servesGrade(act, g);
            double activePd = activeServes ? act.number(g, 0.0)
                    : activeIsBuiltIn ? act.number(g, RatingEngine.defaultPd(g)) : RatingEngine.defaultPd(g);
            Double candidatePd = PdCalibrationInspector.servesGrade(cand, g) ? cand.number(g, 0.0) : null;
            if (candidatePd == null) {
                gradesNotInCandidate.add(g);
            }
            int n = 0;
            double ead = 0;
            double elRecord = 0;
            double elActive = 0;
            double elCandidate = 0;
            Map<String, Integer> byPin = new TreeMap<>();
            for (BookRow r : book.rows()) {
                if (!g.equals(r.grade())) continue;
                n++;
                ead += r.ead();
                elRecord += r.pd() * r.lgd() * r.ead();
                elActive += activePd * r.lgd() * r.ead();
                if (candidatePd != null) elCandidate += candidatePd * r.lgd() * r.ead();
                byPin.merge(r.pinLabel(), 1, Integer::sum);
            }
            Double pdDelta = candidatePd == null ? null : candidatePd - activePd;
            if (pdDelta != null && Math.abs(pdDelta) > 0) {
                gradesWithPdChange.add(g);
            }
            if (candidatePd == null && n > 0) {
                candidateTotalUnknown = true;
            }
            totalRatings += n;
            totalEad += ead;
            totalElRecord += elRecord;
            totalElActive += elActive;
            totalElCandidate += elCandidate;
            Double elCand = candidatePd == null ? null : round2(elCandidate);
            perGrade.add(new GradeImpact(g, n, round2(ead), activePd,
                    activeServes ? "PACK" : activeIsBuiltIn ? "BUILT_IN_NO_ACTIVE_PACK" : "BUILT_IN_FALLBACK", candidatePd, pdDelta,
                    pdDelta == null ? null : round2(pdDelta * 10000.0),
                    round2(elRecord), round2(elActive), elCand,
                    elCand == null ? null : round2(elCand - round2(elActive)), byPin));
        }
        Double elCandTotal = candidateTotalUnknown ? null : round2(totalElCandidate);
        Totals totals = new Totals(totalRatings, round2(totalEad), round2(totalElRecord), round2(totalElActive),
                elCandTotal, elCandTotal == null ? null : round2(elCandTotal - round2(totalElActive)),
                gradesWithPdChange, gradesNotInCandidate, AMOUNT_BASIS);

        Routing routing = new Routing(0, TIER_BASIS, belowHurdle(book, act, cand, doa, doaNote));

        CalibrationPreview unhashed = new CalibrationPreview(jur, PdCalibrationInspector.TYPE, candidate.id(),
                candidate.code(), candidate.version(), side(candidate), active == null ? null : side(active),
                activeBasis, perGrade, totals, routing,
                NO_RETROACTIVE_MOVEMENT, new Evidence(false, EVIDENCE_STATEMENT),
                new BookAsOf(book.considered(), book.maxRatingId(), book.excludedNoJurisdiction(),
                        book.excludedOtherJurisdiction()),
                null, null);
        return unhashed.withHash(hash(unhashed), Instant.now());
    }

    // =================================================================== phase 1 helpers

    private RulePackView resolveCandidate(Long packId, String packCode, Integer version) {
        String code = packCode == null || packCode.isBlank() ? null : packCode.trim();
        if (packId != null) {
            RulePackView v = packs.byId(packId);
            if (v == null) {
                throw ApiException.notFound("config-service has no rule pack #" + packId);
            }
            if (code != null && !code.equals(v.code())) {
                throw ApiException.badRequest("packId " + packId + " is " + v.code() + ", not " + code);
            }
            if (version != null && version != v.version()) {
                throw ApiException.badRequest("packId " + packId + " is v" + v.version() + ", not v" + version);
            }
            return v;
        }
        if (code == null || version == null) {
            throw ApiException.badRequest("pass packId, or packCode and version");
        }
        Optional<RulePackView> looked = packs.lookup(code, version);
        if (looked.isPresent()) {
            return looked.get();
        }
        List<RulePackView> found = new ArrayList<>();
        for (String j : packs.jurisdictions()) {
            for (RulePackView v : packs.history(j, PdCalibrationInspector.TYPE)) {
                if (code.equals(v.code()) && v.version() == version) {
                    found.add(v);
                }
            }
        }
        if (found.isEmpty()) {
            throw ApiException.notFound("config-service has no RATING_PD_MAP " + code + " v" + version);
        }
        if (found.size() > 1) {
            throw ApiException.conflict("RATING_PD_MAP " + code + " v" + version + " is ambiguous (" + found.size()
                    + " jurisdictions) — pass packId");
        }
        return found.get(0);
    }

    private static PackSide side(RulePackView v) {
        RulePackDto d = v.toDto();
        PdCalibrationInspector.Coverage cov = PdCalibrationInspector.coverage(d);
        Map<String, Double> pds = new LinkedHashMap<>();
        for (String g : MasterScale.GRADES) {
            pds.put(g, PdCalibrationInspector.servesGrade(d, g) ? d.number(g, 0.0) : null);
        }
        boolean signed = Boolean.TRUE.equals(v.fullySignedOff());
        String status = v.active() ? "ACTIVE" : signed ? "SUPERSEDED" : "DRAFT · unsigned";
        return new PackSide(v.id(), v.code(), v.version(), v.jurisdiction(), v.active(), signed, status,
                v.createdBy(), PdCalibrationInspector.source(d, cov), PdCalibrationInspector.ref(d), cov.label(),
                cov.missingGrades(), pds, PdCalibrationInspector.calibrationBlock(d));
    }

    // =================================================================== phase 2

    private Book readBook(String jurisdiction) {
        List<Rating> latest = trails.latestRatingsPerApplication();
        List<BookRow> rows = new ArrayList<>();
        int noJur = 0;
        int otherJur = 0;
        Long maxId = null;
        for (Rating r : latest) {
            if (r.getId() != null && (maxId == null || r.getId() > maxId)) {
                maxId = r.getId();
            }
            if (r.getJurisdiction() == null) {
                noJur++;
                continue;
            }
            if (!r.getJurisdiction().equals(jurisdiction)) {
                otherJur++;
                continue;
            }
            PriceRow price = pricingResults.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(
                    r.getApplicationReference()).map(CalibrationPreviewService::priceRow).orElse(null);
            String pin = r.getPdPackCode() == null || r.getPdPackVersion() == null
                    ? "UNPINNED" : r.getPdPackCode() + " v" + r.getPdPackVersion();
            rows.add(new BookRow(r.getId(), r.getFinalGrade(), r.getPd(), r.getLgd(), r.getEad(),
                    r.isOverridden(), r.isEscalated(), pin, price));
        }
        return new Book(rows, rows.size(), maxId, noJur, otherJur);
    }

    private static PriceRow priceRow(PricingResult p) {
        Map<String, Object> b = p.getBreakdown() == null ? Map.of() : p.getBreakdown();
        return new PriceRow(p.getCapitalCharge(), p.getRecommendedRate(), p.getEad(), p.getOpexAmount(),
                p.getCostOfFundsAmount(), p.getHurdleRaroc(),
                b.get("pd") instanceof Number n ? n.doubleValue() : null,
                b.get("lgd") instanceof Number n ? n.doubleValue() : null);
    }

    // =================================================================== phase 3 helpers

    /**
     * INDICATIVE below-hurdle flips at the stored price of record: RAROC with the active pack's EL vs
     * the candidate's, the rate held. The deviation channel DecisionService.initiate escalates on is
     * any of (below hurdle, overridden, override escalation), so a flip on an already-overridden deal
     * changes no routing; {@code indicativeRoutingChanges} counts only the flips that would.
     */
    private static BelowHurdleIndicative belowHurdle(Book book, RulePackDto act, RulePackDto cand,
                                                     RulePackView doa, String doaNote) {
        int priced = 0;
        int notComputable = 0;
        int newlyBelow = 0;
        int newlyAbove = 0;
        int routingChanges = 0;
        Boolean escalates = doa == null || doa.payload() == null ? null
                : Boolean.TRUE.equals(doa.payload().get("deviation_escalates_one_level"));
        for (BookRow r : book.rows()) {
            PriceRow p = r.price();
            if (p == null) continue;
            Double candPd = PdCalibrationInspector.servesGrade(cand, r.grade()) ? cand.number(r.grade(), 0.0) : null;
            boolean stale = p.breakdownPd() == null || Math.abs(p.breakdownPd() - r.pd()) > 1e-12;
            if (p.capitalCharge() <= 0 || stale || candPd == null) {
                notComputable++;
                continue;
            }
            priced++;
            double activePd = PdCalibrationInspector.servesGrade(act, r.grade())
                    ? act.number(r.grade(), 0.0) : RatingEngine.defaultPd(r.grade());
            double lgd = p.breakdownLgd() != null ? p.breakdownLgd() : r.lgd();
            boolean belowActive = raroc(p, activePd, lgd) < p.hurdleRaroc() - 1e-9;
            boolean belowCand = raroc(p, candPd, lgd) < p.hurdleRaroc() - 1e-9;
            if (!belowActive && belowCand) newlyBelow++;
            if (belowActive && !belowCand) newlyAbove++;
            boolean devActive = r.overridden() || r.escalated() || belowActive;
            boolean devCand = r.overridden() || r.escalated() || belowCand;
            if (devActive != devCand) routingChanges++;
        }
        Integer routing = escalates == null ? null : escalates ? routingChanges : 0;
        String note = doaNote != null ? doaNote
                : "A flip changes the DoA authority only when the deal carries no other deviation (override / "
                + "override escalation) and DOA_MATRIX.deviation_escalates_one_level is true; "
                + "indicativeRoutingChanges counts exactly those";
        return new BelowHurdleIndicative(priced > 0, HURDLE_BASIS, priced, notComputable, newlyBelow, newlyAbove,
                escalates, routing, note);
    }

    /** The PricingEngine RAROC identity at the stored rate: (income - EL - opex - CoF) / capital. */
    private static double raroc(PriceRow p, double pd, double lgd) {
        double income = p.recommendedRate() * p.ead();
        return (income - pd * lgd * p.ead() - p.opexAmount() - p.costOfFundsAmount()) / p.capitalCharge();
    }

    private String hash(CalibrationPreview unhashed) {
        try {
            byte[] json = canonical.writeValueAsBytes(unhashed);
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(json));
        } catch (Exception e) {
            throw new IllegalStateException("could not hash the calibration preview", e);
        }
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
