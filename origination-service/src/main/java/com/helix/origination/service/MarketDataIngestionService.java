package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.origination.dto.CollateralIntelDtos.RevaluationProvenance;
import com.helix.origination.dto.IngestDtos.RawMarketDataFeed;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralRevaluation;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Ingests a MARKET_DATA observation feed (PRD §8) and drives collateral revaluation from it.
 *
 * <p>Rides the EXISTING canonical ingestion contract ({@code Envelope} / {@code Provenance} /
 * {@code Connector} / {@code IngestionGuard}) exactly like the screening, core-banking, bureau
 * and CRM adapters: idempotent on {@code (source, idempotencyKey)}, provenance-stamped, and
 * every data-quality or matching concern surfaced as a warning rather than dropped.
 *
 * <p><b>Governance — the point of this class.</b> The feed NEVER writes
 * {@code Collateral.marketValue}. A matched observation is routed through the SAME
 * {@link CollateralIntelligenceService#revalue} path a human uses, which persists a PENDING
 * {@code CollateralRevaluation} carrying the LTV maths and the breach/severity ladder; the
 * separate human apply-gate ({@code review}) remains the SOLE writer of the live market value,
 * and it is SoD-guarded so the actor who ingested the feed cannot also apply it. An instrument
 * with no bound holding produces a surfaced WARNING — never a silent drop.
 *
 * <p>The path is DETERMINISTIC end to end: no model, no AI. The ingest is stamped
 * {@code audit.engine} (SYSTEM), not {@code audit.ai}.
 */
@Service
public class MarketDataIngestionService {

    /** Deals whose security was never taken — their collateral is not revalued by a feed. */
    private static final Set<String> TERMINAL_STATUSES = Set.of("DECLINED", "WITHDRAWN");

    private final MarketDataConnector connector;
    private final MarketDataFetchSource fetchSource;
    private final CollateralRepository collaterals;
    private final LoanApplicationRepository applications;
    private final CollateralIntelligenceService intel;
    private final IngestionGuard guard;
    private final AuditService audit;

    public MarketDataIngestionService(MarketDataConnector connector, MarketDataFetchSource fetchSource,
                                     CollateralRepository collaterals, LoanApplicationRepository applications,
                                     CollateralIntelligenceService intel,
                                     IngestionGuard guard, AuditService audit) {
        this.connector = connector;
        this.fetchSource = fetchSource;
        this.collaterals = collaterals;
        this.applications = applications;
        this.intel = intel;
        this.guard = guard;
        this.audit = audit;
    }

    /** PUSH: an external caller posts a raw vendor payload wrapped in the canonical envelope. */
    @Transactional
    public Result ingest(Envelope<RawMarketDataFeed> envelope, String actor) {
        if (envelope == null || envelope.payload() == null) {
            throw ApiException.badRequest("A market-data envelope with a payload is required");
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }

        var prior = guard.priorIngestion(SourceSystem.MARKET_DATA, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.MARKET_DATA, key, prior.get().getCanonicalRef());
        }

        List<String> warnings = new ArrayList<>(connector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.MARKET_DATA, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.MarketDataPoint point = connector.map(envelope.payload(), prov);

        if (point.instrument() == null || point.instrument().isBlank()) {
            throw ApiException.badRequest("instrument (symbol) is required on a market-data observation");
        }
        if (point.value() <= 0) {
            // Refused rather than persisted: a zero/negative quote is not a revaluation and would
            // make the LTV maths incoherent. Same guard the human revalue path applies.
            throw ApiException.badRequest("Quoted price must be positive — a zero/negative observation "
                    + "routes through the collateral release / write-off path, not revaluation");
        }

        // Match the observation to bound holdings and route each through the human-gated revalue path.
        // Holdings on a TERMINAL deal (declined / withdrawn) are skipped with a surfaced warning:
        // the security was never taken, and revaluing them would flood reviewers with stale rows.
        List<Collateral> matched = collaterals.findByInstrumentRef(point.instrument());
        List<Long> revaluationIds = new ArrayList<>();
        List<String> references = new ArrayList<>();
        int skippedTerminal = 0;
        for (Collateral c : matched) {
            // An OBLIGOR-LEVEL holding has no owning deal (applicationId null since V2), so there
            // is no deal status to be terminal — and findById(null) is an error in Spring Data, so
            // it must not reach the lookup. Such a holding is always in scope for a quote.
            String status = c.getApplicationId() == null ? null
                    : applications.findById(c.getApplicationId())
                            .map(LoanApplication::getStatus).orElse(null);
            if (status != null && TERMINAL_STATUSES.contains(status.toUpperCase(Locale.ROOT))) {
                skippedTerminal++;
                warnings.add("collateral #%d skipped — its deal is %s (terminal)".formatted(c.getId(), status));
                continue;
            }
            RevaluationProvenance rp = new RevaluationProvenance(point.instrument(),
                    SourceSystem.MARKET_DATA.name(), envelope.vendor(), key, envelope.payloadVersion(),
                    point.asOf(), point.value(), point.unit());
            CollateralRevaluation r = intel.revalueFromMarketData(c, point.value(), point.asOf(), rp, actor);
            revaluationIds.add(r.getId());
            // Null for an obligor-level holding — nothing to name in the deal list, and adding a
            // null would put a bare "null" in the audit detail.
            if (r.getApplicationReference() != null && !references.contains(r.getApplicationReference())) {
                references.add(r.getApplicationReference());
            }
            if (c.getInstrumentQuantity() == null) {
                warnings.add(("collateral #%d has no instrumentQuantity — the quote %.4f was taken as the "
                        + "TOTAL market value of the holding, not a per-unit price")
                        .formatted(c.getId(), point.value()));
            }
        }
        if (matched.isEmpty()) {
            // Surfaced, never silent: the observation is recorded (so replays stay idempotent) but
            // nothing was revalued because no holding is bound to this instrument.
            warnings.add(("no collateral bound to instrument '%s' — observation recorded, nothing revalued "
                    + "(bind one via POST /api/collateral-intel/collaterals/{id}/instrument)")
                    .formatted(point.instrument()));
        }

        String summary = "MARKET_DATA %s @ %s = %.4f %s -> %d PENDING revaluation(s)%s".formatted(
                point.instrument(), point.asOf(), point.value(), point.unit(), revaluationIds.size(),
                warnings.isEmpty() ? "" : " (warnings surfaced)");
        guard.record(SourceSystem.MARKET_DATA, key, point.instrument(), summary);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("instrument", point.instrument());
        detail.put("asOf", String.valueOf(point.asOf()));
        detail.put("value", point.value());
        detail.put("unit", point.unit());
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
        detail.put("payloadVersion", String.valueOf(envelope.payloadVersion()));
        detail.put("matchedCollaterals", matched.size());
        detail.put("skippedTerminalDeals", skippedTerminal);
        detail.put("revaluationIds", revaluationIds);
        detail.put("applicationReferences", references);
        detail.put("warnings", warnings);
        detail.put("ingestedBy", actor);
        // Deterministic feed, not an AI capability -> SYSTEM/engine actor on the trail.
        audit.engine("MARKET_DATA_INGESTED", "Instrument", point.instrument(), summary, detail);

        String message = revaluationIds.isEmpty()
                ? "observation recorded; no live bound holding to revalue"
                : "%d collateral revaluation(s) raised PENDING human apply".formatted(revaluationIds.size());
        return Result.accepted(SourceSystem.MARKET_DATA, key, point.instrument(), message, warnings);
    }

    /** PULL: fetch the latest quote via the config-gated source (simulated default), then ingest. */
    @Transactional
    public Result pull(String instrument, String actor) {
        return ingest(fetchSource.fetch(instrument), actor);
    }

    /** Whether the PULL source is configured live or running in the simulated default. */
    public Map<String, Object> mode() {
        return Map.of("source", SourceSystem.MARKET_DATA.name(),
                "mode", fetchSource.live() ? "LIVE" : "SIMULATED",
                "deterministic", true);
    }
}
