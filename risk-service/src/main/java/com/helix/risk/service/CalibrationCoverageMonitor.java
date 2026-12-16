package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.risk.client.RulePackReadClient;
import com.helix.risk.dto.CalibrationDtos.CalibrationStatus;
import com.helix.risk.dto.CalibrationDtos.CoverageRow;
import com.helix.risk.dto.CalibrationDtos.CoverageScan;
import com.helix.risk.dto.CalibrationDtos.RulePackView;
import com.helix.risk.dto.RulePackDto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;

/**
 * Reports, at startup and on demand, how the rating path treats each jurisdiction's ACTIVE
 * RATING_PD_MAP — correction (i)#14: an already-active PARTIAL pack (some grade without a PD) keeps
 * its per-grade behaviour at rating time and is stamped PARTIAL_PACK on every rating; it is NEVER
 * silently swapped whole to BUILT_IN. Whole-pack rejection is the config half's validator, at draft
 * and sign-off only.
 *
 * <p>The startup scan runs asynchronously after the application is ready (config-service may still
 * be booting), retrying a few times. A PARTIAL active pack is logged at WARN and stamped once per boot
 * as an {@code audit.engine RATING_PD_MAP_PARTIAL_PACK} event — inside a plain (joining, never
 * REQUIRES_NEW) transaction, so the one-connection pool is never asked for a second connection. The
 * live scan behind {@code GET /api/risk/calibration/status} writes nothing.</p>
 */
@Component
public class CalibrationCoverageMonitor {

    private static final Logger log = LoggerFactory.getLogger(CalibrationCoverageMonitor.class);

    static final String EVT_PARTIAL = "RATING_PD_MAP_PARTIAL_PACK";
    static final String BEHAVIOUR_PACK = "PACK";
    static final String BEHAVIOUR_PARTIAL = "PER_GRADE_BUILT_IN_FALLBACK — at scoring, a rating at a missing grade "
            + "takes the built-in PD for that grade and is stamped PARTIAL_PACK; an override or modifier that moves "
            + "a rating to a missing grade keeps the PRIOR PD (pd_grade_served_by_pack false on its event)";
    static final String BEHAVIOUR_NO_PACK = "NO_ACTIVE_PACK — ratings take the built-in PD table (version 0) and are "
            + "stamped BUILT_IN";

    private static final int ATTEMPTS = 6;
    private static final long RETRY_MS = 10_000;

    private final RulePackReadClient packs;
    private final AuditService audit;
    private final TransactionTemplate tx;

    private volatile CoverageScan startup = new CoverageScan("PENDING", null, List.of(),
            "the startup scan has not completed yet");

    public CalibrationCoverageMonitor(RulePackReadClient packs, AuditService audit,
                                      PlatformTransactionManager txManager) {
        this.packs = packs;
        this.audit = audit;
        this.tx = new TransactionTemplate(txManager);
    }

    @EventListener(ApplicationReadyEvent.class)
    public void onReady() {
        CompletableFuture.runAsync(this::startupScan);
    }

    /** Live status: the startup scan as recorded, and a fresh side-effect-free scan. */
    public CalibrationStatus status() {
        return new CalibrationStatus(startup, scan());
    }

    // ------------------------------------------------------------------ internals

    private void startupScan() {
        CoverageScan last = null;
        for (int attempt = 1; attempt <= ATTEMPTS; attempt++) {
            last = scan();
            if ("VERIFIED".equals(last.result())) {
                break;
            }
            try {
                Thread.sleep(RETRY_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        if (last == null || !"VERIFIED".equals(last.result())) {
            startup = new CoverageScan("UNVERIFIED", Instant.now(), last == null ? List.of() : last.rows(),
                    "config-service could not be read after " + ATTEMPTS + " attempts — the active RATING_PD_MAP "
                            + "coverage is unverified (" + (last == null ? "no scan" : last.message()) + ")");
            log.warn("RATING_PD_MAP coverage scan UNVERIFIED: {}", startup.message());
            return;
        }
        for (CoverageRow row : last.rows()) {
            if (!PdCalibrationInspector.COVERAGE_PARTIAL.equals(row.coverage())) {
                continue;
            }
            log.warn("Active RATING_PD_MAP {} v{} for {} is PARTIAL: grades {} carry no PD — {}",
                    row.packCode(), row.packVersion(), row.jurisdiction(), row.missingGrades(), row.behaviour());
            try {
                tx.executeWithoutResult(st -> {
                    Map<String, Object> detail = new LinkedHashMap<>();
                    detail.put("jurisdiction", row.jurisdiction());
                    detail.put("packCode", row.packCode());
                    detail.put("packVersion", row.packVersion());
                    detail.put("missingGrades", row.missingGrades());
                    detail.put("behaviour", row.behaviour());
                    detail.put("stampedAs", PdCalibrationInspector.SOURCE_PARTIAL_PACK);
                    audit.engine(EVT_PARTIAL, "RulePack", String.valueOf(row.packId()),
                            ("Active RATING_PD_MAP %s v%d for %s is PARTIAL: grades %s carry no PD; ratings at those "
                                    + "grades take the built-in PD and are stamped PARTIAL_PACK (never swapped whole "
                                    + "to BUILT_IN)").formatted(row.packCode(), row.packVersion(), row.jurisdiction(),
                                    String.join(", ", row.missingGrades())),
                            detail);
                });
            } catch (Exception e) {
                log.warn("could not stamp {} for {}: {}", EVT_PARTIAL, row.jurisdiction(), e.toString());
            }
        }
        startup = last;
        log.info("RATING_PD_MAP coverage scan VERIFIED: {}", last.message());
    }

    /** One pass over every active jurisdiction. Writes nothing. */
    private CoverageScan scan() {
        List<String> jurisdictions;
        try {
            jurisdictions = packs.jurisdictions();
        } catch (Exception e) {
            return new CoverageScan("UNVERIFIED", Instant.now(), List.of(), "jurisdictions unreadable: " + UpstreamErrors.reason("config-service", e));
        }
        List<CoverageRow> rows = new ArrayList<>();
        int partial = 0;
        for (String j : jurisdictions) {
            RulePackView v;
            try {
                v = packs.active(j, PdCalibrationInspector.TYPE);
            } catch (ApiException e) {
                if (e.getStatus() == HttpStatus.NOT_FOUND) {
                    rows.add(new CoverageRow(j, null, null, null, PdCalibrationInspector.COVERAGE_BUILT_IN, List.of(),
                            PdCalibrationInspector.SOURCE_BUILT_IN, null, BEHAVIOUR_NO_PACK));
                    continue;
                }
                return new CoverageScan("UNVERIFIED", Instant.now(), rows,
                        "RATING_PD_MAP for " + j + " unreadable: " + e.getMessage());
            } catch (Exception e) {
                return new CoverageScan("UNVERIFIED", Instant.now(), rows,
                        "RATING_PD_MAP for " + j + " unreadable: " + UpstreamErrors.reason("config-service", e));
            }
            RulePackDto d = v.toDto();
            PdCalibrationInspector.Coverage cov = PdCalibrationInspector.coverage(d);
            if (cov.partial()) partial++;
            rows.add(new CoverageRow(j, v.id(), v.code(), v.version(), cov.label(), cov.missingGrades(),
                    PdCalibrationInspector.source(d, cov), PdCalibrationInspector.ref(d),
                    cov.partial() ? BEHAVIOUR_PARTIAL : BEHAVIOUR_PACK));
        }
        return new CoverageScan("VERIFIED", Instant.now(), rows,
                rows.size() + " jurisdiction(s) read; " + partial + " PARTIAL active RATING_PD_MAP(s)");
    }
}
