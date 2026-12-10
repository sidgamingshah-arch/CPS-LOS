package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Canonical.CollateralChargeSearch.ChargeEntry;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.CollateralInboundDtos.ChargePosture;
import com.helix.origination.dto.CollateralInboundDtos.HoldingPosture;
import com.helix.origination.dto.CollateralInboundDtos.RegistryFindingReviewRequest;
import com.helix.origination.dto.IngestDtos.RawRegistrySearch;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.CollateralAllocation;
import com.helix.origination.entity.CollateralChargeSearch;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralAllocationRepository;
import com.helix.origination.repo.CollateralChargeSearchRepository;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Ingests COLLATERAL_REGISTRY charge searches (PRD §8) and reports a deal's charge posture.
 *
 * <p>Rides the EXISTING canonical ingestion contract ({@code Envelope} / {@code Provenance} /
 * {@code Connector} / {@code IngestionGuard}) exactly like the screening, core-banking, bureau, CRM
 * and market-data adapters: idempotent on {@code (source, idempotencyKey)}, provenance-stamped, and
 * every data-quality concern surfaced as a warning rather than dropped.
 *
 * <h2>Governance — the point of this class</h2>
 *
 * <p>The registry's credit-consequential field is whether a <b>PRIOR CHARGE</b> exists: the bank's
 * security ranking behind somebody else's. A registry answer must not silently re-rank the bank's
 * security, so the ingest writes the finding onto its own advisory
 * {@link CollateralChargeSearch} row and writes NOTHING on the {@link Collateral}. The named-human
 * review gate ({@link #reviewFinding}) is the SOLE writer of {@code Collateral.priorChargeStatus},
 * and it is SoD-guarded against the actor who ingested the search. The feed never touches
 * {@code marketValue} or {@code haircut} at all — those move only through their own gates.
 *
 * <p>The path is DETERMINISTIC end to end: no model, no AI. The ingest is stamped
 * {@code audit.engine} (SYSTEM) and the gate {@code audit.human}.
 */
@Service
public class CollateralRegistryService {

    // Whether the registry ACTUALLY LOOKED at this asset is asked through
    // CollateralRegistryConnector.searchPerformed(status) — an ALLOW-list of the two
    // completed-search answers, NOT a deny-list of the failure spellings. It used to be a
    // two-element deny-list declared here, and that shape WAS the defect: the status vocabulary
    // belongs to the registry, so anything new — a vendor's PENDING_MANUAL, a typo, a status added
    // next quarter — was admitted as a completed search. With no charges attached it then read as a
    // CLEAN search and counted towards the deal's coverage: a false all-clear on the one
    // credit-consequential field this seam reports. Both readers (persist() and chargePosture())
    // now ask the connector, so the guard cannot be right in one place and absent at its twin.

    /** Deals whose security was never taken — their holdings are not SEARCHED by an ingest. */
    private static final Set<String> TERMINAL_STATUSES = Set.of("DECLINED", "WITHDRAWN");

    private final CollateralRegistryConnector connector;
    private final CollateralRegistryFetchSource fetchSource;
    private final CollateralChargeSearchRepository searches;
    private final CollateralRepository collaterals;
    private final CollateralAllocationRepository allocations;
    private final LoanApplicationRepository applications;
    private final OriginationMasterClient masters;
    private final IngestionGuard guard;
    private final AuditService audit;

    public CollateralRegistryService(CollateralRegistryConnector connector,
                                     CollateralRegistryFetchSource fetchSource,
                                     CollateralChargeSearchRepository searches,
                                     CollateralRepository collaterals,
                                     CollateralAllocationRepository allocations,
                                     LoanApplicationRepository applications,
                                     OriginationMasterClient masters,
                                     IngestionGuard guard, AuditService audit) {
        this.connector = connector;
        this.fetchSource = fetchSource;
        this.searches = searches;
        this.collaterals = collaterals;
        this.allocations = allocations;
        this.applications = applications;
        this.masters = masters;
        this.guard = guard;
        this.audit = audit;
    }

    // ================================================================ 1. asset binding (human act)

    /**
     * Bind a holding to its registry-side asset identifier so a charge search can match it. A
     * named-human act (audited); it writes no figure and makes no finding — the registry simply
     * cannot be searched for an asset the bank has not identified, and guessing an identifier would
     * search the WRONG asset and report its charges as this holding's.
     *
     * <p>A RE-bind is allowed — correcting a wrong identifier is exactly what a human must be able
     * to do — but it is recorded as one: the trail names the identifier it replaced and how many
     * searches (and PENDING findings) were made against that one. Those searches stay on file and
     * their findings stay PENDING (a finding is retired only by a ruling), but {@link #chargePosture}
     * no longer counts them as coverage of the asset the holding is bound to NOW, and names them.
     */
    @Transactional
    public Collateral bindRegistryAsset(Long collateralId, String registryAssetId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        String normalised = CollateralRegistryConnector.normaliseAssetId(registryAssetId);
        if (normalised == null || normalised.isBlank()) {
            throw ApiException.badRequest("registryAssetId is required");
        }
        String previous = CollateralRegistryConnector.normaliseAssetId(c.getRegistryAssetId());
        boolean rebound = previous != null && !previous.isBlank() && !previous.equals(normalised);
        List<CollateralChargeSearch> onPrevious = !rebound ? List.of()
                : searches.findByCollateralIdOrderByIdDesc(collateralId).stream()
                        .filter(r -> previous.equals(
                                CollateralRegistryConnector.normaliseAssetId(r.getAssetIdentifier())))
                        .toList();
        long pendingOnPrevious = onPrevious.stream()
                .filter(r -> r.isPriorChargeReported() && "PENDING".equals(r.getReviewStatus()))
                .count();
        c.setRegistryAssetId(normalised);
        Collateral saved = collaterals.save(c);
        // findById(null) is an error in Spring Data, so an obligor-level holding (no owning
        // application) must not reach the lookup — it is audited against the holding itself.
        boolean obligorLevel = c.getApplicationId() == null;
        LoanApplication app = obligorLevel ? null
                : applications.findById(c.getApplicationId()).orElse(null);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("collateralId", collateralId);
        detail.put("registryAssetId", normalised);
        detail.put("previousRegistryAssetId", String.valueOf(previous));
        detail.put("rebound", rebound);
        detail.put("searchesOfPreviousIdentifier", onPrevious.size());
        detail.put("pendingFindingsOnPreviousIdentifier", pendingOnPrevious);
        detail.put("figuresWritten", 0);
        audit.human(actor, "COLLATERAL_REGISTRY_ASSET_BOUND", obligorLevel ? "Collateral" : "Application",
                obligorLevel ? String.valueOf(collateralId)
                        : (app == null ? String.valueOf(c.getApplicationId()) : app.getReference()),
                rebound
                        ? ("Collateral #%d RE-bound to registry asset %s (was %s) — its %d search(es) of %s no "
                                + "longer count as coverage; %d PENDING finding(s) on them still await a "
                                + "named human").formatted(collateralId, normalised, previous,
                                onPrevious.size(), previous, pendingOnPrevious)
                        : "Collateral #%d bound to registry asset %s".formatted(collateralId, normalised),
                detail);
        return saved;
    }

    // ================================================================ 2. ingest (PUSH / PULL)

    /** PUSH: an external caller posts a raw registry search wrapped in the canonical envelope. */
    @Transactional
    public Result ingest(Envelope<RawRegistrySearch> envelope, String actor) {
        if (envelope == null || envelope.payload() == null) {
            throw ApiException.badRequest("A collateral-registry envelope with a payload is required");
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }

        var prior = guard.priorIngestion(SourceSystem.COLLATERAL_REGISTRY, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.COLLATERAL_REGISTRY, key, prior.get().getCanonicalRef());
        }

        List<String> warnings = new ArrayList<>(connector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.COLLATERAL_REGISTRY, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.CollateralChargeSearch search = connector.map(envelope.payload(), prov);

        if (search.assetIdentifier() == null || search.assetIdentifier().isBlank()) {
            throw ApiException.badRequest("assetId is required on a collateral-registry search");
        }

        // WHICH KEY THIS ANSWER MAY CONSUME. The caller's key identifies the delivery — and our own
        // PULL key identifies the asset's DAY — so recording it for an answer that searched nothing
        // used to make the real answer that followed a "duplicate": a 200 body declaring
        // REGISTRY_UNAVAILABLE (or any status nobody recognises) at 09:00 swallowed the 11:00 retry
        // that reported a prior charge — no row, no finding, no PENDING, no human until tomorrow.
        // An ATTEMPT is therefore recorded under a key DERIVED from the caller's (still idempotent:
        // the same attempt replayed is a duplicate) and never consumes the caller's own key, which
        // stays free for a completed search. A completed search consumes it exactly as before, so
        // a true replay of one is still a duplicate.
        boolean completedSearch = CollateralRegistryConnector.searchPerformed(search.searchStatus());
        String attemptKey = completedSearch ? null
                : derivedKey(key, "attempt:" + String.valueOf(search.searchStatus()));
        if (attemptKey != null) {
            var priorAttempt = guard.priorIngestion(SourceSystem.COLLATERAL_REGISTRY, attemptKey);
            if (priorAttempt.isPresent()) {
                return Result.duplicate(SourceSystem.COLLATERAL_REGISTRY, key,
                        priorAttempt.get().getCanonicalRef());
            }
        }

        List<Collateral> matched = collaterals.findByRegistryAssetId(search.assetIdentifier());
        List<Long> searchIds = new ArrayList<>();
        List<String> references = new ArrayList<>();
        int priorChargeFindings = 0;
        int skippedTerminal = 0;
        for (Collateral c : matched) {
            // An OBLIGOR-LEVEL holding has no owning deal, so there is no deal status to be
            // terminal — and findById(null) is an error in Spring Data, so it must not reach the
            // lookup. Such a holding is always in scope for a registry answer.
            String status = c.getApplicationId() == null ? null
                    : applications.findById(c.getApplicationId())
                            .map(LoanApplication::getStatus).orElse(null);
            if (status != null && TERMINAL_STATUSES.contains(status.toUpperCase(Locale.ROOT))) {
                skippedTerminal++;
                warnings.add("collateral #%d skipped — its deal is %s (terminal)".formatted(c.getId(), status));
                continue;
            }
            CollateralChargeSearch row = persist(c, search, envelope, key, actor);
            searchIds.add(row.getId());
            if (row.isPriorChargeReported()) {
                priorChargeFindings++;
                // Stamped per HOLDING as well as on the aggregate ingest event below, and
                // deliberately: a reviewer looks at the DEAL's trail, and an aggregate event filed
                // under the registry asset would leave the deal's own trail silent about a finding
                // against its security. SYSTEM/engine — the registry reported it, nobody decided it.
                boolean onDeal = row.getApplicationReference() != null;
                audit.engine("COLLATERAL_PRIOR_CHARGE_REPORTED", onDeal ? "Application" : "Collateral",
                        onDeal ? row.getApplicationReference() : String.valueOf(c.getId()),
                        ("Registry reports a PRIOR CHARGE on collateral #%d (%s): %s — PENDING a named "
                                + "human; the bank's security ranking is UNCHANGED until one rules")
                                .formatted(c.getId(), String.valueOf(row.getPriorChargeHolder()),
                                        String.valueOf(row.getPriorChargeBasis())),
                        Map.of("chargeSearchId", row.getId(), "collateralId", c.getId(),
                                "assetIdentifier", String.valueOf(row.getAssetIdentifier()),
                                "priorChargeHolder", String.valueOf(row.getPriorChargeHolder()),
                                "priorChargeRanking", String.valueOf(row.getPriorChargeRanking()),
                                "reviewStatus", row.getReviewStatus(),
                                "collateralPriorChargeStatus", String.valueOf(c.getPriorChargeStatus()),
                                "collateralFieldsWritten", 0, "advisory", true));
            }
            if (row.getApplicationReference() != null && !references.contains(row.getApplicationReference())) {
                references.add(row.getApplicationReference());
            }
        }
        if (matched.isEmpty()) {
            // Surfaced, never silent: the answer is recorded (so replays stay idempotent) but no
            // holding is bound to this asset identifier, so nothing was assessed.
            warnings.add(("no collateral bound to registry asset '%s' — search recorded, nothing assessed "
                    + "(bind one via POST /api/collateral-registry/collaterals/{id}/asset-id)")
                    .formatted(search.assetIdentifier()));
        }

        // The same rule for a completed search that ASSESSED NOTHING (no holding bound to the asset
        // yet, or only terminal deals): recording the caller's key made the replay sent once a
        // holding IS bound a duplicate, so that answer was never assessed against it. Nothing was
        // persisted above in that case, so the duplicate check here has nothing to roll back.
        String recordKey;
        if (!completedSearch) {
            recordKey = attemptKey;
            warnings.add(("'%s' is an ATTEMPT, not a completed search — recorded under '%s', so it does NOT "
                    + "consume idempotencyKey '%s': a completed search delivered under that key (a "
                    + "same-day retry) is still assessed").formatted(search.searchStatus(), recordKey, key));
        } else if (searchIds.isEmpty()) {
            recordKey = derivedKey(key, "unassessed");
            var priorUnassessed = guard.priorIngestion(SourceSystem.COLLATERAL_REGISTRY, recordKey);
            if (priorUnassessed.isPresent()) {
                return Result.duplicate(SourceSystem.COLLATERAL_REGISTRY, key,
                        priorUnassessed.get().getCanonicalRef());
            }
            warnings.add(("no holding was assessed — recorded under '%s', so it does NOT consume "
                    + "idempotencyKey '%s': replayed once a holding is bound to '%s', it is assessed")
                    .formatted(recordKey, key, search.assetIdentifier()));
        } else {
            recordKey = key;
        }

        String summary = ("COLLATERAL_REGISTRY %s @ %s (%s): %d charge(s) -> %d holding(s) assessed, "
                + "%d PRIOR-CHARGE finding(s) PENDING human review")
                .formatted(search.assetIdentifier(), search.searchedAsOf(), search.searchStatus(),
                        search.charges().size(), searchIds.size(), priorChargeFindings);
        guard.record(SourceSystem.COLLATERAL_REGISTRY, recordKey, search.assetIdentifier(),
                trim(summary, 480));

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("assetIdentifier", search.assetIdentifier());
        detail.put("registry", search.registryName());
        detail.put("registrySearchStatus", search.searchStatus());
        detail.put("searchedAsOf", String.valueOf(search.searchedAsOf()));
        detail.put("chargesReported", search.charges().size());
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
        detail.put("recordedUnderKey", recordKey);
        detail.put("idempotencyKeyConsumed", recordKey.equals(key));
        detail.put("completedSearch", completedSearch);
        detail.put("payloadVersion", String.valueOf(envelope.payloadVersion()));
        detail.put("matchedCollaterals", matched.size());
        detail.put("skippedTerminalDeals", skippedTerminal);
        detail.put("chargeSearchIds", searchIds);
        detail.put("priorChargeFindings", priorChargeFindings);
        detail.put("applicationReferences", references);
        detail.put("collateralFieldsWritten", 0);
        detail.put("advisory", true);
        detail.put("warnings", warnings);
        detail.put("ingestedBy", actor);
        // DETERMINISTIC source-system answer, not an AI capability -> SYSTEM/engine on the trail.
        // There is no model branch on this path at all, so audit.advisory would have nothing to
        // follow and audit.ai would be a manufactured AI attribution.
        audit.engine("COLLATERAL_REGISTRY_SEARCHED", "RegistryAsset", search.assetIdentifier(),
                summary, detail);

        String message = searchIds.isEmpty()
                ? "search recorded; no bound holding to assess"
                : "%d holding(s) assessed; %d prior-charge finding(s) raised PENDING human review — "
                        .formatted(searchIds.size(), priorChargeFindings)
                        + "no collateral field was written";
        return Result.accepted(SourceSystem.COLLATERAL_REGISTRY, key, search.assetIdentifier(),
                message, warnings);
    }

    /** PULL: search the registry for a bound holding via the config-gated source, then ingest. */
    @Transactional
    public Result search(Long collateralId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        if (c.getRegistryAssetId() == null || c.getRegistryAssetId().isBlank()) {
            throw ApiException.badRequest("Collateral #" + collateralId + " carries no registryAssetId — "
                    + "a named human must bind one before the registry can be searched. Searching a "
                    + "guessed identifier would report another asset's charges as this holding's.");
        }
        String jurisdiction = c.getJurisdiction() != null ? c.getJurisdiction()
                : c.getApplicationId() == null ? null
                        : applications.findById(c.getApplicationId())
                                .map(LoanApplication::getJurisdiction).orElse(null);
        return ingest(fetchSource.search(c.getRegistryAssetId(), c.getCollateralType(), jurisdiction), actor);
    }

    /** Whether the PULL source is configured live or running the simulated default. */
    public Map<String, Object> mode() {
        return Map.of("source", SourceSystem.COLLATERAL_REGISTRY.name(),
                "mode", fetchSource.live() ? "LIVE" : "SIMULATED",
                "registry", fetchSource.registryName(),
                "ourChargeHolderAliases", connector.ourChargeHolderAliases(),
                "deterministic", true);
    }

    // ================================================================ 3. the finding

    /**
     * Persists one holding's advisory search row and computes the PRIOR-CHARGE finding from it.
     *
     * <p>Priority is determined deterministically by {@link #assess}; see there for the ladder. The
     * conservative direction throughout is to SURFACE: a prior charge reported and then dismissed by
     * a human costs a review, a prior charge hidden costs the security.
     */
    private CollateralChargeSearch persist(Collateral c, Canonical.CollateralChargeSearch search,
                                           Envelope<RawRegistrySearch> envelope, String key, String actor) {
        List<ChargeEntry> active = search.charges().stream()
                .filter(CollateralRegistryConnector::active)
                .toList();
        // The bank's own charge counts as the bank's SECURITY only when the registry affirms that
        // it binds. An unrecognised status keeps the charge in `active` (it still burdens the
        // asset) but does not make it ours, because reading it as ours HIDES a prior charge.
        List<ChargeEntry> ours = active.stream()
                .filter(ChargeEntry::heldByUs)
                .filter(e -> CollateralRegistryConnector.bindingStatusRecognised(e.status()))
                .toList();
        List<ChargeEntry> oursUnaffirmed = active.stream()
                .filter(ChargeEntry::heldByUs)
                .filter(e -> !CollateralRegistryConnector.bindingStatusRecognised(e.status()))
                .toList();
        List<ChargeEntry> theirs = active.stream()
                .filter(e -> !e.heldByUs())
                .toList();

        boolean bankChargeFound = !ours.isEmpty();
        Finding finding = assess(active, theirs, ours, oursUnaffirmed);
        boolean priorCharge = finding.priorCharge();
        String basis = finding.basis();
        ChargeEntry reported = finding.reported();
        // A reported holder whose name CONTAINS the bank's alias without BEING it is a third party
        // by design (see CollateralRegistryConnector#heldByUs); the reviewer is told so on the
        // basis itself, because "it looks like us" is exactly what the human must rule on.
        String contained = reported == null ? null : connector.containedAlias(reported.chargeHolder());
        if (priorCharge && contained != null) {
            basis = basis + " [holder CONTAINS the bank's alias '" + contained + "' but is not its "
                    + "registered name — treated as a THIRD PARTY]";
        }

        boolean realSearch = CollateralRegistryConnector.searchPerformed(search.searchStatus());

        CollateralChargeSearch row = new CollateralChargeSearch();
        row.setCollateralId(c.getId());
        row.setApplicationReference(c.getApplicationId() == null ? null
                : applications.findById(c.getApplicationId()).map(LoanApplication::getReference).orElse(null));
        row.setCounterpartyRef(c.getCounterpartyRef());
        row.setRegistryName(search.registryName());
        row.setRegistryJurisdiction(search.registryJurisdiction());
        row.setAssetClass(search.assetClass());
        row.setAssetIdentifier(search.assetIdentifier());
        row.setOwnerName(search.ownerName());
        row.setRegistrySearchStatus(search.searchStatus());
        row.setSearchedAsOf(search.searchedAsOf());
        row.setChargesReported(search.charges().size());
        row.setCharges(chargeMaps(search.charges()));
        // A registry that could not look has reported NOTHING, so it can neither clear the asset nor
        // make a finding about it. Forcing the finding to false here would convert an outage into an
        // all-clear; the posture report counts this row as NOT searched (see searchedHolding()).
        row.setPriorChargeReported(realSearch && priorCharge);
        row.setBankChargeFound(realSearch && bankChargeFound);
        row.setPriorChargeBasis(realSearch ? trim(basis, 290) : trim(notSearchedBasis(search), 290));
        if (realSearch && reported != null) {
            row.setPriorChargeHolder(reported.chargeHolder());
            row.setPriorChargeAmount(reported.chargeAmount());
            row.setPriorChargeDate(reported.chargeDate());
            row.setPriorChargeRanking(reported.ranking());
        }
        row.setAdvisory(true);
        // Only a real finding needs a human; a clean (or unsearchable) answer has nothing to gate, so
        // it is NOT_REQUIRED rather than a PENDING row that would sit in the queue for ever.
        row.setReviewStatus(row.isPriorChargeReported() ? "PENDING" : "NOT_REQUIRED");
        row.setIngestedBy(actor);
        row.setSourceSystem(SourceSystem.COLLATERAL_REGISTRY.name());
        row.setSourceVendor(envelope.vendor());
        row.setSourceReference(key);
        row.setSourcePayloadVersion(envelope.payloadVersion());
        return searches.save(row);
    }

    /** The deterministic prior-charge determination: what was found, and the human-facing why. */
    private record Finding(boolean priorCharge, ChargeEntry reported, String basis) {
    }

    /**
     * The priority ladder, in order. Every rung states its own basis, and no rung may state
     * something the registry did not say.
     *
     * <ol>
     *   <li>DISCHARGED charges are already out of {@code active} — a satisfied charge ranks ahead of
     *       nothing.</li>
     *   <li>No third-party charge → no prior charge. A clean search is a real answer.</li>
     *   <li>A third-party charge with NO bank charge at all → PRIOR: the bank is not registered.</li>
     *   <li>A third-party charge and the bank's own carrying a status the registry does not affirm
     *       as binding → PRIOR: the bank's security is not confirmed to rank at all.</li>
     *   <li>BOTH sides ranked → PRIOR when the third-party ordinal precedes the bank's, and also
     *       when the two are EQUAL: two charges published at the same ordinal mean the bank does
     *       not rank ahead (pari passu at best, a registry contradiction at worst). The bank's
     *       ordinal preceding the third party's is the one clean answer here.</li>
     *   <li>A third-party ordinal with NO bank ordinal → PRIOR. The two are not comparable, and
     *       the registry has ranked somebody else while leaving the bank out of that ranking; the
     *       dates do not settle it. This rung is the hiding-direction fix: the ordinal used to be
     *       discarded whenever the bank's own was missing, dropping a registry-published FIRST
     *       ranking to the date branch, which could then answer clean with no finding, no PENDING
     *       row and no human gate.</li>
     *   <li>Neither side ranked, or only the BANK ranked → compare registration dates: PRIOR when a
     *       third-party registration precedes the bank's. A bank ordinal with no third-party one
     *       does not hide anything (the bank IS in the published ranking), so the dates may speak —
     *       but the basis says which rankings were published rather than claiming none was.</li>
     *   <li>Not comparable (no usable ordinals, no usable dates) → PRIOR, conservatively.</li>
     * </ol>
     */
    private static Finding assess(List<ChargeEntry> active, List<ChargeEntry> theirs,
                                  List<ChargeEntry> ours, List<ChargeEntry> oursUnaffirmed) {
        if (theirs.isEmpty()) {
            return new Finding(false, null, active.isEmpty()
                    ? "no active charge is registered against this asset"
                    : "every active charge on this asset is held by the bank");
        }
        if (ours.isEmpty() && oursUnaffirmed.isEmpty()) {
            return new Finding(true, theirs.get(0),
                    "an active third-party charge is registered and the bank has NO registered charge "
                            + "on this asset — the bank's security ranks behind it");
        }
        if (ours.isEmpty()) {
            return new Finding(true, theirs.get(0),
                    ("a third-party charge is registered and the bank's own charge carries the status "
                            + "'%s', which the registry does not affirm as binding — the bank's security "
                            + "is NOT confirmed to rank at all; reported as a PRIOR CHARGE pending "
                            + "a named human")
                            .formatted(String.valueOf(oursUnaffirmed.get(0).status())));
        }

        // EACH THIRD-PARTY CHARGE ON ITS OWN EVIDENCE. The ladder used to compare aggregates — the
        // best third-party ordinal and the earliest third-party date — so it was not monotone:
        // adding a harmless junior charge could HIDE an undated or unranked one that, standing
        // alone, the same rules surface. Now every third-party charge must be shown to rank behind
        // the bank by its own ordinal or its own registration date; the first that cannot be is
        // the finding. `theirs` arrives in priority order (ranked, then dated, then the rest).
        Integer bestOurs = bestRanking(ours);
        LocalDate earliestOurs = earliestDate(ours);
        List<String> behind = new ArrayList<>();
        for (Canonical.CollateralChargeSearch.ChargeEntry t : theirs) {
            Integer r = t.ranking();
            if (r != null && r < 1) {
                // Published, but not an ordinal this platform can order (ordinals start at 1; a
                // zero-based registry's 0 is its FIRST charge). Not comparable, so it surfaces —
                // and the basis says a ranking WAS published rather than that none was.
                return new Finding(true, t,
                        ("the registry published an ordinal (%d) for the third-party charge held by %s "
                                + "that this platform cannot order (ordinals start at 1) — not "
                                + "comparable; reported as a PRIOR CHARGE pending a named human")
                                .formatted(r, holderOf(t)));
            }
            if (r != null && bestOurs != null) {
                if (r < bestOurs) {
                    return new Finding(true, t,
                            "registry ranking: third-party charge at ordinal %d, the bank's at ordinal %d"
                                    .formatted(r, bestOurs));
                }
                if (r.intValue() == bestOurs.intValue()) {
                    return new Finding(true, t,
                            ("registry ranking: a third-party charge and the bank's own are BOTH published "
                                    + "at ordinal %d — the bank does NOT rank ahead of it (pari passu at "
                                    + "best, a registry contradiction at worst); reported as a PRIOR CHARGE "
                                    + "pending a named human").formatted(r));
                }
                behind.add(("registry ranking: the bank's charge at ordinal %d precedes the third-party "
                        + "charge at ordinal %d — the bank's security ranks ahead of it")
                        .formatted(bestOurs, r));
                continue;
            }
            if (r != null) {
                return new Finding(true, t,
                        ("the registry published a ranking for the third-party charge (ordinal %d) and NONE "
                                + "for the bank's own — not comparable, and the bank is absent from the "
                                + "published ranking; reported as a PRIOR CHARGE pending a named human "
                                + "(surfacing costs a review; hiding costs the security)").formatted(r));
            }
            // This third-party charge is unranked. Nothing below may say "no registry ranking
            // published" unless that is literally true.
            String rankings = bestOurs == null
                    ? (anyPublishedRanking(theirs) ? "no registry ranking published for this third-party "
                            + "charge" : "no registry ranking published")
                    : "a registry ranking was published for the bank's charge (ordinal %d) and none for "
                            .formatted(bestOurs) + "the third-party charge";
            LocalDate d = t.chargeDate();
            if (d != null && earliestOurs != null) {
                if (d.isAfter(earliestOurs)) {
                    behind.add("%s; registration dates: third-party %s, the bank's %s"
                            .formatted(rankings, d, earliestOurs));
                    continue;
                }
                // Strictly earlier, OR THE SAME DAY: a same-day registration (the ordinary
                // consortium / pari-passu case) used to read CLEAN on `isBefore`, one rung below the
                // equal-ordinal case the ladder already surfaces.
                return new Finding(true, t, "%s; registration dates: third-party %s, the bank's %s%s"
                        .formatted(rankings, d, earliestOurs, d.isEqual(earliestOurs)
                                ? " — registered the SAME day, so the bank does NOT rank ahead of it "
                                        + "(pari passu at best); reported as a PRIOR CHARGE pending a named human"
                                : ""));
            }
            return new Finding(true, t,
                    ("%s, and no comparable registration dates either — reported as a PRIOR CHARGE pending "
                            + "a named human's determination (surfacing costs a review; hiding costs the "
                            + "security)").formatted(rankings));
        }
        return new Finding(false, null, behind.size() == 1 ? behind.get(0)
                : "every third-party charge is shown, on its own evidence, to rank behind the bank's: "
                        + String.join(" | ", behind));
    }

    private static String holderOf(Canonical.CollateralChargeSearch.ChargeEntry e) {
        return e.chargeHolder() == null ? "an unnamed holder" : "'" + e.chargeHolder() + "'";
    }

    private static boolean anyPublishedRanking(List<Canonical.CollateralChargeSearch.ChargeEntry> charges) {
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (e.ranking() != null) return true;
        }
        return false;
    }

    /**
     * The basis for a row the registry did not actually search.
     *
     * <p>Separated from the finding because it must never read as a finding: forcing
     * {@code priorChargeReported} to false and leaving the basis silent would convert an outage — or
     * an answer nobody recognises — into an all-clear. The two cases are named apart so a reviewer
     * can tell a declared outage from a status this platform has never seen.
     */
    private static String notSearchedBasis(Canonical.CollateralChargeSearch search) {
        String status = String.valueOf(search.searchStatus());
        if (CollateralRegistryConnector.NO_STATUS_REPORTED.equals(status)) {
            return "the registry reported NO search status and returned no charge, so it is unknown "
                    + "whether it looked — this asset counts as NOT searched, and no finding can be "
                    + "drawn from it either way";
        }
        if (CollateralRegistryConnector.SEARCHED_NO_CHARGE_LIST.equals(status)) {
            return "the registry answered SEARCHED but returned NO charge list at all (the field is "
                    + "absent, not empty) — nothing was demonstrated, so this asset counts as NOT "
                    + "searched and no finding can be drawn from it either way";
        }
        if (CollateralRegistryConnector.knownAttempt(status)) {
            return "the registry answered " + status + " — this asset was NOT searched, so no finding "
                    + "can be drawn from it either way";
        }
        return "the registry answered '" + status + "', which is not a completed-search answer this "
                + "platform recognises — this asset counts as NOT searched, so no finding can be drawn "
                + "from it either way";
    }

    // ================================================================ 4. the human gate

    /**
     * Human gate over a registry-reported prior charge. This is the SOLE writer of
     * {@code Collateral.priorChargeStatus} — the re-ranking of the bank's own security — so it is
     * SoD-guarded: the actor who ingested the registry answer may not also rule on it.
     *
     * <p>It writes the ruling and NOTHING else: {@code marketValue}, {@code haircut} and
     * {@code perfectionStatus} are untouched, because a charge ranking is not a valuation and
     * re-pricing the security is a separate, separately-gated act.
     *
     * <h3>A CONFIRMED prior charge is retired only by an explicit supersede</h3>
     *
     * <p>The ruling lands on TWO records: the search row's own {@code reviewStatus} (one per
     * finding, never overwritten) and the Collateral's single ruling slot
     * ({@code priorChargeStatus} / {@code chargeRanking} / {@code priorChargeSearchId}). The slot
     * used to be overwritten by whatever ruling came last, so DISMISSING a later finding erased an
     * earlier CONFIRMED prior charge — {@code priorChargeStatus} became DISMISSED, the ranking went
     * null, and the posture stopped reporting a charge a human had confirmed, without anyone ruling
     * on THAT charge. Whether the second ruling meant to retire the first is ambiguous, and the
     * single slot resolved it in the hiding direction. Now, while the slot holds a CONFIRMED ruling
     * made on a DIFFERENT search:
     *
     * <ul>
     *   <li>a DISMISS rules the finding on its own row and LEAVES the CONFIRMED ruling standing;</li>
     *   <li>an ACKNOWLEDGE would overwrite the confirmed ranking, so it is refused (409) unless the
     *       request names that ruling's search as {@code supersedesSearchId};</li>
     *   <li>either ruling WITH a matching {@code supersedesSearchId} replaces the slot and marks the
     *       superseded row ({@code supersededBySearchId}), so the retirement is a stated act on the
     *       record rather than a side effect of ordering.</li>
     * </ul>
     *
     * <p>409, not 403: the refusal is about the STATE of the holding — the same request is refused
     * for every actor, and the remedy is a different request (name the supersede), not a different
     * human. {@code forbiddenAutonomy} stays reserved for segregation of duties.
     *
     * <p>A ruling may still be made on an OLDER finding than the holding's newest search — that is
     * how a stale PENDING finding gets ruled at all — but the trail records the newer searches the
     * human had on file ({@code newerSearchIds}), and whether the ruled search is of the identifier
     * the holding is bound to NOW.
     */
    @Transactional
    public CollateralChargeSearch reviewFinding(Long searchId, RegistryFindingReviewRequest req,
                                                String actor) {
        CollateralChargeSearch row = searches.findById(searchId)
                .orElseThrow(() -> ApiException.notFound("No charge search: " + searchId));
        if (!"PENDING".equals(row.getReviewStatus())) {
            throw ApiException.conflict("Charge search #" + searchId + " is " + row.getReviewStatus()
                    + " — there is no PENDING prior-charge finding on it to rule on");
        }
        if (actor != null && actor.equalsIgnoreCase(row.getIngestedBy())) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " ingested charge search #" + searchId
                    + " and may not also rule on its prior-charge finding — re-ranking the bank's "
                    + "security is a named-human act a different human must take");
        }
        boolean acknowledge = req != null && req.acknowledge();
        Long supersedes = req == null ? null : req.supersedesSearchId();

        Collateral c = collaterals.findById(row.getCollateralId())
                .orElseThrow(() -> ApiException.notFound("No collateral: " + row.getCollateralId()));
        boolean standingConfirmed = "CONFIRMED".equals(c.getPriorChargeStatus())
                && !Objects.equals(c.getPriorChargeSearchId(), searchId);
        String standing = "CONFIRMED on charge search #%s by %s (bank ranking %s)".formatted(
                String.valueOf(c.getPriorChargeSearchId()), String.valueOf(c.getPriorChargeConfirmedBy()),
                String.valueOf(c.getChargeRanking()));
        if (supersedes != null
                && (!standingConfirmed || !supersedes.equals(c.getPriorChargeSearchId()))) {
            throw ApiException.conflict(("supersedesSearchId #%d does not name the CONFIRMED ruling on file "
                    + "for collateral #%d (%s) — there is nothing to supersede under that reference")
                    .formatted(supersedes, row.getCollateralId(), standingConfirmed ? standing
                            : "its ruling is " + String.valueOf(c.getPriorChargeStatus())));
        }
        if (standingConfirmed && acknowledge && supersedes == null) {
            throw ApiException.conflict(("Collateral #%d already carries a prior-charge ruling %s. "
                    + "Confirming charge search #%d would OVERWRITE it — re-send with supersedesSearchId: %s "
                    + "to replace that ruling deliberately, or DISMISS this finding to leave it standing")
                    .formatted(row.getCollateralId(), standing, searchId,
                            String.valueOf(c.getPriorChargeSearchId())));
        }
        // Whether this ruling writes the Collateral's slot: always, unless it is a DISMISS that would
        // erase a CONFIRMED ruling nobody asked to supersede — that one is ruled on its own row only.
        boolean writesSlot = !standingConfirmed || supersedes != null;

        row.setReviewStatus(acknowledge ? "ACKNOWLEDGED" : "DISMISSED");
        row.setReviewedBy(actor);
        row.setReviewedAt(Instant.now());
        row.setReviewNote(req == null ? null : req.note());
        CollateralChargeSearch saved = searches.save(row);

        String supersededStatus = null;
        Integer supersededRanking = null;
        if (supersedes != null) {
            supersededStatus = c.getPriorChargeStatus();
            supersededRanking = c.getChargeRanking();
            searches.findById(supersedes).ifPresent(old -> {
                old.setSupersededBySearchId(searchId);
                searches.save(old);
            });
        }

        double marketValueBefore = c.getMarketValue();
        double haircutBefore = c.getHaircut();
        if (writesSlot) {
            c.setPriorChargeStatus(acknowledge ? "CONFIRMED" : "DISMISSED");
            c.setChargeRanking(acknowledge ? (req == null ? null : req.ourRanking()) : null);
            c.setPriorChargeSearchId(searchId);
            c.setPriorChargeConfirmedBy(actor);
            c.setPriorChargeConfirmedAt(Instant.now());
            collaterals.save(c);
        }

        String boundTo = CollateralRegistryConnector.normaliseAssetId(c.getRegistryAssetId());
        List<Long> newer = searches.findByCollateralIdOrderByIdDesc(row.getCollateralId()).stream()
                .filter(r -> r.getId() > searchId
                        && CollateralRegistryConnector.searchPerformed(r.getRegistrySearchStatus()))
                .map(CollateralChargeSearch::getId)
                .toList();

        boolean dealScoped = row.getApplicationReference() != null;
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("chargeSearchId", searchId);
        detail.put("collateralId", row.getCollateralId());
        detail.put("assetIdentifier", row.getAssetIdentifier());
        detail.put("searchedIdentifierIsCurrent", Objects.equals(boundTo,
                CollateralRegistryConnector.normaliseAssetId(row.getAssetIdentifier())));
        detail.put("acknowledged", acknowledge);
        detail.put("collateralRulingWritten", writesSlot);
        detail.put("priorChargeStatus", String.valueOf(c.getPriorChargeStatus()));
        detail.put("ourRanking", String.valueOf(c.getChargeRanking()));
        if (!writesSlot && c.getPriorChargeSearchId() != null) {
            detail.put("standingRulingSearchId", c.getPriorChargeSearchId());
        }
        if (supersedes != null) {
            detail.put("supersededSearchId", supersedes);
            detail.put("supersededStatus", String.valueOf(supersededStatus));
            detail.put("supersededRanking", String.valueOf(supersededRanking));
        }
        detail.put("rulingOnOlderSearch", !newer.isEmpty());
        detail.put("newerSearchIds", newer);
        detail.put("priorChargeBasis", String.valueOf(row.getPriorChargeBasis()));
        detail.put("ingestedBy", String.valueOf(row.getIngestedBy()));
        // Named explicitly so the trail shows the ruling moved the RANKING and nothing else.
        detail.put("marketValueUnchanged", marketValueBefore == c.getMarketValue());
        detail.put("haircutUnchanged", haircutBefore == c.getHaircut());
        detail.put("note", String.valueOf(req == null ? null : req.note()));
        audit.human(actor, acknowledge ? "COLLATERAL_PRIOR_CHARGE_CONFIRMED"
                        : "COLLATERAL_PRIOR_CHARGE_DISMISSED",
                dealScoped ? "Application" : "Collateral",
                dealScoped ? row.getApplicationReference() : String.valueOf(row.getCollateralId()),
                "%s the registry-reported prior charge on collateral #%d (%s)%s — market value and "
                        .formatted(acknowledge ? "Confirmed" : "Dismissed", row.getCollateralId(),
                                String.valueOf(row.getPriorChargeHolder()),
                                supersedes != null ? ", SUPERSEDING the ruling on search #" + supersedes
                                        : writesSlot ? "" : "; the CONFIRMED ruling on search #"
                                                + c.getPriorChargeSearchId() + " STANDS")
                        + "haircut unchanged",
                detail);
        return saved;
    }

    // ================================================================ 5. reads

    @Transactional(readOnly = true)
    public List<CollateralChargeSearch> searchesFor(Long collateralId) {
        return searches.findByCollateralIdOrderByIdDesc(collateralId);
    }

    /**
     * Charge posture for a deal — <b>COVERAGE, not presence</b>.
     *
     * <h2>Why this is counted and not flagged</h2>
     *
     * <p>An earlier shape answered with a deal-level {@code searched} boolean derived from
     * {@code !rows.isEmpty()}, published no holdings count, and emitted its "not searched" caveat
     * only when the finding list came back empty. A deal with four PROPERTY holdings, ONE of them
     * searched clean, therefore reported {@code searched: true} with no mention of the other three —
     * a partially searched deal was indistinguishable from a fully searched clean one, and the
     * caveat that would have said so was suppressed by the very cleanliness of the one search.
     *
     * <p>So: the holdings are COUNTED (total / registrable / searched / unsearched), the unsearched
     * ones are NAMED, the status is one of four explicit states, and {@code caveats} is driven by
     * the coverage gap — never by whether any finding exists. A clean search and an absent search
     * are different answers and this report says which it is, per holding.
     *
     * <p>Scope is every holding the deal actually stands on: its own deal-scoped collateral PLUS the
     * obligor-level holdings a human has ACTIVELY allocated to it. An allocated obligor-level asset
     * secures this deal, so leaving it out of the denominator would understate the gap.
     *
     * <p>A holding counts as searched only by a completed search of the registry identifier it is
     * bound to NOW; searches of an identifier it was re-bound away from are named in a caveat and
     * never counted. Confirmed / dismissed are counted from the per-search rulings, not from the
     * Collateral's single ruling slot (see {@link #reviewFinding}).
     */
    @Transactional(readOnly = true)
    public ChargePosture chargePosture(String reference) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));

        // Deal-scoped holdings, then the obligor-level ones allocated to this deal (deduplicated by
        // id: a holding must be counted once however it reaches the deal).
        Map<Long, Collateral> scope = new LinkedHashMap<>();
        for (Collateral c : collaterals.findByApplicationId(app.getId())) {
            scope.put(c.getId(), c);
        }
        for (CollateralAllocation a : allocations.findByApplicationReferenceAndStatus(reference, "ACTIVE")) {
            if (a.getCollateralId() != null && !scope.containsKey(a.getCollateralId())) {
                collaterals.findById(a.getCollateralId()).ifPresent(c -> scope.put(c.getId(), c));
            }
        }

        List<CollateralChargeSearch> rows = scope.isEmpty() ? List.of()
                : searches.findByCollateralIdInOrderByIdDesc(new ArrayList<>(scope.keySet()));
        Map<Long, List<CollateralChargeSearch>> byHolding = new LinkedHashMap<>();
        for (CollateralChargeSearch r : rows) {
            byHolding.computeIfAbsent(r.getCollateralId(), k -> new ArrayList<>()).add(r);
        }

        List<HoldingPosture> detail = new ArrayList<>();
        List<Long> unsearchedIds = new ArrayList<>();
        // Holdings carrying an UNRULED prior-charge finding on a search that is no longer the latest.
        List<Long> stalePendingHoldings = new ArrayList<>();
        // Holdings carrying searches of an identifier they are no longer bound to — named, never counted.
        List<String> supersededIdentifierNotes = new ArrayList<>();
        Set<String> assumedTypes = new LinkedHashSet<>();
        Set<String> attemptStatuses = new LinkedHashSet<>();
        int registrable = 0;
        int searched = 0;
        int priorChargeHoldings = 0;
        int pending = 0;
        int confirmed = 0;
        int dismissed = 0;
        int unavailable = 0;

        for (Collateral c : scope.values()) {
            Boolean authored = masters.collateralFlag("chargeRegistrable", c.getCollateralType(),
                    app.getJurisdiction());
            // An UNAUTHORED flag defaults to REGISTRABLE and says so. Defaulting the other way would
            // let an unconfigured master quietly shrink the denominator until every deal reads fully
            // searched — the over-claim this report exists to prevent.
            boolean isRegistrable = authored == null || authored;
            String registrableBasis = authored == null ? "ASSUMED_REGISTRABLE"
                    : "COLLATERAL_MASTER.chargeRegistrable";
            if (authored == null) {
                assumedTypes.add(String.valueOf(c.getCollateralType()));
            }

            List<CollateralChargeSearch> holdingSearches =
                    byHolding.getOrDefault(c.getId(), List.of());
            // COVERAGE OF THE ASSET THE HOLDING IS BOUND TO NOW. A search row records the identifier
            // it searched; a holding re-bound since (a wrong identifier corrected) keeps those rows,
            // but they are searches of ANOTHER asset. Counting them let "bind the wrong identifier,
            // search it clean, re-bind" read searched — even FULLY_SEARCHED — with the NEW
            // identifier printed beside the OLD search's status: another asset's charges reported as
            // this holding's, the error bindRegistryAsset exists to prevent. They are named below.
            String boundTo = CollateralRegistryConnector.normaliseAssetId(c.getRegistryAssetId());
            List<CollateralChargeSearch> currentSearches = holdingSearches.stream()
                    .filter(r -> boundTo != null && boundTo.equals(
                            CollateralRegistryConnector.normaliseAssetId(r.getAssetIdentifier())))
                    .toList();
            List<CollateralChargeSearch> otherIdentifier = holdingSearches.stream()
                    .filter(r -> !currentSearches.contains(r))
                    .toList();
            if (!otherIdentifier.isEmpty()) {
                long pendingThere = otherIdentifier.stream()
                        .filter(x -> x.isPriorChargeReported() && "PENDING".equals(x.getReviewStatus()))
                        .count();
                supersededIdentifierNotes.add("#%d: %d search(es) of %s, now bound to %s%s".formatted(
                        c.getId(), otherIdentifier.size(),
                        otherIdentifier.stream().map(r -> String.valueOf(r.getAssetIdentifier()))
                                .distinct().collect(java.util.stream.Collectors.joining("/")),
                        String.valueOf(boundTo),
                        pendingThere > 0 ? " — " + pendingThere + " carrying a PENDING finding" : ""));
            }
            // "Searched" is per HOLDING and means the registry actually LOOKED. The test is the
            // connector's ALLOW-list, the same one the finding uses: a row whose answer is an
            // outage, an unknown asset, or any status this platform does not recognise is a record
            // of an attempt, not of a search. A deny-list here would let one unrecognised status
            // count as coverage while the finding refuses to draw anything from it.
            List<CollateralChargeSearch> realSearches = currentSearches.stream()
                    .filter(r -> CollateralRegistryConnector.searchPerformed(
                            r.getRegistrySearchStatus()))
                    .toList();
            boolean holdingSearched = !realSearches.isEmpty();
            CollateralChargeSearch latest = realSearches.isEmpty()
                    ? (currentSearches.isEmpty() ? null : currentSearches.get(0))
                    : realSearches.get(0);
            if (isRegistrable) {
                registrable++;
                if (holdingSearched) {
                    searched++;
                } else {
                    unsearchedIds.add(c.getId());
                    // Counted only for a holding that IS in the denominator: the caveat this drives
                    // says such a holding is "counted as UNSEARCHED", which would be untrue of a
                    // holding the coverage count never included.
                    if (!currentSearches.isEmpty()) {
                        unavailable++;
                        attemptStatuses.add(String.valueOf(
                                currentSearches.get(0).getRegistrySearchStatus()));
                    }
                }
            }
            if (latest != null && latest.isPriorChargeReported()) {
                priorChargeHoldings++;
            }
            // PENDING is counted across EVERY search of the holding, not just the latest. Counting
            // only `latest` let recency rule on a finding no human had ruled on: a search reporting
            // a prior charge raises a PENDING row, a later search comes back clean, and the earlier
            // finding vanished from the posture while still sitting unruled in the review queue —
            // the deal read clean on the strength of a timestamp. "A registry-reported prior charge
            // must not silently re-rank the bank's security; surface it, gate it": a newer search
            // is evidence for the human ruling on the old one, not a substitute for that ruling.
            long pendingHere = holdingSearches.stream()
                    .filter(x -> x.isPriorChargeReported() && "PENDING".equals(x.getReviewStatus()))
                    .count();
            pending += (int) pendingHere;
            // An unruled finding on an OLDER search of the CURRENT identifier; one on a superseded
            // identifier is named by its own caveat instead (it is still counted pending above).
            long stalePending = currentSearches.stream()
                    .filter(x -> x != latest && x.isPriorChargeReported()
                            && "PENDING".equals(x.getReviewStatus()))
                    .count();
            if (stalePending > 0) {
                stalePendingHoldings.add(c.getId());
            }
            // Confirmed / dismissed are read from the per-search RULINGS, not from the Collateral's
            // single ruling slot. The slot holds one ruling; the rows hold every ruling a human made.
            // Read from the slot, a later DISMISS that overwrote it erased an earlier CONFIRMED
            // prior charge from this count although nobody had ruled on that charge. A CONFIRMED
            // ruling stops counting only when a human explicitly superseded it.
            if (holdingSearches.stream().anyMatch(x -> "ACKNOWLEDGED".equals(x.getReviewStatus())
                    && x.getSupersededBySearchId() == null)) {
                confirmed++;
            }
            if (holdingSearches.stream().anyMatch(x -> "DISMISSED".equals(x.getReviewStatus()))) {
                dismissed++;
            }

            detail.add(new HoldingPosture(c.getId(), c.getCollateralType(), c.getDescription(),
                    isRegistrable, registrableBasis, c.getRegistryAssetId(), holdingSearched,
                    realSearches.size(),
                    latest == null ? null : latest.getRegistrySearchStatus(),
                    latest == null ? null : latest.getSearchedAsOf(),
                    latest != null && latest.isPriorChargeReported(),
                    latest == null ? null : latest.getPriorChargeHolder(),
                    latest == null ? null : latest.getPriorChargeRanking(),
                    latest == null ? "NOT_SEARCHED" : latest.getReviewStatus(),
                    c.getPriorChargeStatus(), latest == null ? null : latest.getId(),
                    otherIdentifier.size()));
        }

        int unsearched = registrable - searched;
        double coverage = registrable == 0 ? 0.0
                : Math.round((double) searched / registrable * 10000.0) / 10000.0;
        String status;
        if (registrable == 0) {
            status = "NOT_APPLICABLE";
        } else if (searched == 0) {
            status = "NOT_SEARCHED";
        } else if (unsearched > 0) {
            status = "PARTIALLY_SEARCHED";
        } else {
            status = "FULLY_SEARCHED";
        }

        // CAVEATS are driven by the COVERAGE GAP, never by whether the finding list is empty. This
        // is the whole correction: a clean finding list used to suppress the very caveat that says
        // most of the deal was never looked at.
        List<String> caveats = new ArrayList<>();
        if (registrable == 0) {
            caveats.add("no holding on this deal is charge-registrable — this posture makes no "
                    + "statement about the bank's security ranking");
        }
        if (unsearched > 0) {
            caveats.add(("%d of %d registrable holding(s) have NOT been searched (%s) — this posture "
                    + "covers %.0f%% of the deal's registrable security and says NOTHING about the rest")
                    .formatted(unsearched, registrable,
                            unsearchedIds.stream().map(id -> "#" + id).reduce((a, b) -> a + ", " + b)
                                    .orElse("—"),
                            coverage * 100));
        }
        if (unavailable > 0) {
            // The statuses are NAMED rather than listed from a fixed pair: an answer this platform
            // does not recognise is counted as an attempt too, and a caveat that named only
            // ASSET_NOT_FOUND / REGISTRY_UNAVAILABLE would misdescribe it.
            caveats.add(("%d holding(s) have no completed-search answer on file (%s) — an attempt is "
                    + "not a search and is counted as UNSEARCHED")
                    .formatted(unavailable, String.join(", ", attemptStatuses)));
        }
        if (!supersededIdentifierNotes.isEmpty()) {
            caveats.add(("%d holding(s) carry searches of a registry asset identifier they are NO LONGER "
                    + "bound to (%s) — those searches are NOT counted as coverage of the asset each holding "
                    + "is bound to now; a finding on them is retired only by a ruling")
                    .formatted(supersededIdentifierNotes.size(), String.join("; ", supersededIdentifierNotes)));
        }
        if (!assumedTypes.isEmpty()) {
            caveats.add(("registrability was ASSUMED (no COLLATERAL_MASTER.chargeRegistrable authored) "
                    + "for collateral type(s): %s — author the flag to make this deterministic")
                    .formatted(String.join(", ", assumedTypes)));
        }
        if (pending > 0) {
        if (!stalePendingHoldings.isEmpty()) {
            // Named, so the reviewer can see that a LATER search does not make an earlier unruled
            // finding go away — which is exactly the reading the posture used to give silently.
            caveats.add(("%d holding(s) (%s) carry a prior-charge finding on an OLDER search that no "
                    + "named human has ruled on — a later search does not supersede a finding, only a "
                    + "ruling does").formatted(stalePendingHoldings.size(),
                    stalePendingHoldings.stream().map(id -> "#" + id).collect(java.util.stream.Collectors.joining(", "))));
        }
            caveats.add(("%d prior-charge finding(s) are PENDING a named human — the bank's security "
                    + "ranking has NOT been re-ranked by the registry").formatted(pending));
        }
        for (HoldingPosture h : detail) {
            if (h.registrable() && h.registryAssetId() == null) {
                caveats.add("collateral #%d (%s) carries no registryAssetId, so it CANNOT be searched "
                        .formatted(h.collateralId(), h.collateralType())
                        + "until a named human binds one");
            }
        }

        return new ChargePosture(reference, scope.size(), registrable, searched, unsearched, coverage,
                status, priorChargeHoldings, pending, confirmed, dismissed,
                List.copyOf(unsearchedIds), List.copyOf(detail), List.copyOf(caveats));
    }

    // ================================================================ helpers

    private List<Map<String, Object>> chargeMaps(
            List<Canonical.CollateralChargeSearch.ChargeEntry> charges) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("chargeId", e.chargeId());
            m.put("holder", e.chargeHolder());
            m.put("chargeType", e.chargeType());
            m.put("amount", e.chargeAmount());
            m.put("currency", e.currency());
            m.put("chargeDate", e.chargeDate() == null ? null : e.chargeDate().toString());
            m.put("ranking", e.ranking());
            m.put("status", e.status());
            m.put("heldByUs", e.heldByUs());
            // WHY heldByUs is what it is, so a reviewer can tell "the bank, exactly" from "a name
            // that contains the bank's" without re-deriving it.
            m.put("holderMatch", connector.holderMatch(e.chargeHolder()).name());
            out.add(m);
        }
        return out;
    }

    /**
     * An idempotency key DERIVED from the caller's, for an answer that must stay idempotent without
     * consuming the caller's own key (an attempt; a completed search that assessed nothing). Kept
     * within the {@code ingestion_records} key column: a key too long to carry the suffix is
     * replaced by its SHA-256 digest, which is just as stable.
     */
    private static String derivedKey(String key, String suffix) {
        String tail = "|" + (suffix.length() > 48 ? suffix.substring(0, 48) : suffix);
        String k = key + tail;
        if (k.length() <= 200) {
            return k;
        }
        try {
            byte[] d = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(key.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            return "sha256:" + java.util.HexFormat.of().formatHex(d) + tail;
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 is mandatory on every JVM", e);
        }
    }

    private static Integer bestRanking(List<Canonical.CollateralChargeSearch.ChargeEntry> charges) {
        Integer best = null;
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (e.ranking() != null && e.ranking() >= 1 && (best == null || e.ranking() < best)) {
                best = e.ranking();
            }
        }
        return best;
    }

    private static Canonical.CollateralChargeSearch.ChargeEntry firstRanked(
            List<Canonical.CollateralChargeSearch.ChargeEntry> charges, int ranking) {
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (e.ranking() != null && e.ranking() == ranking) {
                return e;
            }
        }
        return charges.isEmpty() ? null : charges.get(0);
    }

    private static LocalDate earliestDate(List<Canonical.CollateralChargeSearch.ChargeEntry> charges) {
        LocalDate earliest = null;
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (e.chargeDate() != null && (earliest == null || e.chargeDate().isBefore(earliest))) {
                earliest = e.chargeDate();
            }
        }
        return earliest;
    }

    private static Canonical.CollateralChargeSearch.ChargeEntry firstDated(
            List<Canonical.CollateralChargeSearch.ChargeEntry> charges, LocalDate date) {
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (date.equals(e.chargeDate())) {
                return e;
            }
        }
        return charges.isEmpty() ? null : charges.get(0);
    }

    private static String trim(String s, int max) {
        if (s == null) {
            return null;
        }
        return s.length() <= max ? s : s.substring(0, max);
    }
}
