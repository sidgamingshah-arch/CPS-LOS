package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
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

    /** The registry's own answers that mean this asset was NOT actually looked at. */
    private static final Set<String> NOT_A_SEARCH = Set.of("ASSET_NOT_FOUND", "REGISTRY_UNAVAILABLE");

    /** Deals whose security was never taken — their holdings are not counted or searched. */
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
     */
    @Transactional
    public Collateral bindRegistryAsset(Long collateralId, String registryAssetId, String actor) {
        Collateral c = collaterals.findById(collateralId)
                .orElseThrow(() -> ApiException.notFound("No collateral: " + collateralId));
        String normalised = CollateralRegistryConnector.normaliseAssetId(registryAssetId);
        if (normalised == null || normalised.isBlank()) {
            throw ApiException.badRequest("registryAssetId is required");
        }
        c.setRegistryAssetId(normalised);
        Collateral saved = collaterals.save(c);
        // findById(null) is an error in Spring Data, so an obligor-level holding (no owning
        // application) must not reach the lookup — it is audited against the holding itself.
        boolean obligorLevel = c.getApplicationId() == null;
        LoanApplication app = obligorLevel ? null
                : applications.findById(c.getApplicationId()).orElse(null);
        audit.human(actor, "COLLATERAL_REGISTRY_ASSET_BOUND", obligorLevel ? "Collateral" : "Application",
                obligorLevel ? String.valueOf(collateralId)
                        : (app == null ? String.valueOf(c.getApplicationId()) : app.getReference()),
                "Collateral #%d bound to registry asset %s".formatted(collateralId, normalised),
                Map.of("collateralId", collateralId, "registryAssetId", normalised,
                        "figuresWritten", 0));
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

        String summary = ("COLLATERAL_REGISTRY %s @ %s (%s): %d charge(s) -> %d holding(s) assessed, "
                + "%d PRIOR-CHARGE finding(s) PENDING human review")
                .formatted(search.assetIdentifier(), search.searchedAsOf(), search.searchStatus(),
                        search.charges().size(), searchIds.size(), priorChargeFindings);
        guard.record(SourceSystem.COLLATERAL_REGISTRY, key, search.assetIdentifier(), trim(summary, 480));

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("assetIdentifier", search.assetIdentifier());
        detail.put("registry", search.registryName());
        detail.put("registrySearchStatus", search.searchStatus());
        detail.put("searchedAsOf", String.valueOf(search.searchedAsOf()));
        detail.put("chargesReported", search.charges().size());
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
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
     * <p>Priority is determined deterministically, in this order:
     * <ol>
     *   <li>DISCHARGED charges are ignored — a satisfied charge ranks ahead of nothing.</li>
     *   <li>No active third-party charge → no prior charge. A clean search is a real answer.</li>
     *   <li>An active third-party charge with NO bank charge registered → PRIOR. The bank's
     *       security ranks behind, because it is not registered at all.</li>
     *   <li>Both sides ranked → PRIOR when the best third-party ordinal precedes the bank's.</li>
     *   <li>Neither ranked → PRIOR when a third-party registration date precedes the bank's.</li>
     *   <li>Not comparable (no ranking, no usable dates) → PRIOR, conservatively, with the basis
     *       saying so. The conservative direction here is to SURFACE: a prior charge reported and
     *       then dismissed by a human costs a review, a prior charge hidden costs the security.</li>
     * </ol>
     */
    private CollateralChargeSearch persist(Collateral c, Canonical.CollateralChargeSearch search,
                                           Envelope<RawRegistrySearch> envelope, String key, String actor) {
        List<Canonical.CollateralChargeSearch.ChargeEntry> active = search.charges().stream()
                .filter(CollateralRegistryConnector::active)
                .toList();
        List<Canonical.CollateralChargeSearch.ChargeEntry> ours = active.stream()
                .filter(Canonical.CollateralChargeSearch.ChargeEntry::heldByUs)
                .toList();
        List<Canonical.CollateralChargeSearch.ChargeEntry> theirs = active.stream()
                .filter(e -> !e.heldByUs())
                .toList();

        boolean bankChargeFound = !ours.isEmpty();
        boolean priorCharge = false;
        String basis;
        Canonical.CollateralChargeSearch.ChargeEntry reported = null;

        if (theirs.isEmpty()) {
            basis = active.isEmpty()
                    ? "no active charge is registered against this asset"
                    : "every active charge on this asset is held by the bank";
        } else if (!bankChargeFound) {
            priorCharge = true;
            reported = theirs.get(0);
            basis = "an active third-party charge is registered and the bank has NO registered charge "
                    + "on this asset — the bank's security ranks behind it";
        } else {
            Integer bestTheirs = bestRanking(theirs);
            Integer bestOurs = bestRanking(ours);
            if (bestTheirs != null && bestOurs != null) {
                priorCharge = bestTheirs < bestOurs;
                reported = priorCharge ? firstRanked(theirs, bestTheirs) : null;
                basis = "registry ranking: third-party charge at ordinal %d, the bank's at ordinal %d"
                        .formatted(bestTheirs, bestOurs);
            } else {
                LocalDate earliestTheirs = earliestDate(theirs);
                LocalDate earliestOurs = earliestDate(ours);
                if (earliestTheirs != null && earliestOurs != null) {
                    priorCharge = earliestTheirs.isBefore(earliestOurs);
                    reported = priorCharge ? firstDated(theirs, earliestTheirs) : null;
                    basis = ("no registry ranking published; registration dates: third-party %s, "
                            + "the bank's %s").formatted(earliestTheirs, earliestOurs);
                } else {
                    priorCharge = true;
                    reported = theirs.get(0);
                    basis = "the registry published neither a ranking nor comparable registration dates "
                            + "for the third-party charge — reported as a PRIOR CHARGE pending a named "
                            + "human's determination (surfacing costs a review; hiding costs the security)";
                }
            }
        }

        boolean realSearch = !NOT_A_SEARCH.contains(search.searchStatus());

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
        row.setPriorChargeBasis(realSearch ? trim(basis, 290)
                : "the registry answered " + search.searchStatus() + " — this asset was NOT searched, so "
                        + "no finding can be drawn from it either way");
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

    // ================================================================ 4. the human gate

    /**
     * Human gate over a registry-reported prior charge. This is the SOLE writer of
     * {@code Collateral.priorChargeStatus} — the re-ranking of the bank's own security — so it is
     * SoD-guarded: the actor who ingested the registry answer may not also rule on it.
     *
     * <p>It writes the ruling and NOTHING else: {@code marketValue}, {@code haircut} and
     * {@code perfectionStatus} are untouched, because a charge ranking is not a valuation and
     * re-pricing the security is a separate, separately-gated act.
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
        row.setReviewStatus(acknowledge ? "ACKNOWLEDGED" : "DISMISSED");
        row.setReviewedBy(actor);
        row.setReviewedAt(Instant.now());
        row.setReviewNote(req == null ? null : req.note());
        CollateralChargeSearch saved = searches.save(row);

        Collateral c = collaterals.findById(row.getCollateralId())
                .orElseThrow(() -> ApiException.notFound("No collateral: " + row.getCollateralId()));
        double marketValueBefore = c.getMarketValue();
        double haircutBefore = c.getHaircut();
        c.setPriorChargeStatus(acknowledge ? "CONFIRMED" : "DISMISSED");
        c.setChargeRanking(acknowledge ? (req == null ? null : req.ourRanking()) : null);
        c.setPriorChargeSearchId(searchId);
        c.setPriorChargeConfirmedBy(actor);
        c.setPriorChargeConfirmedAt(Instant.now());
        collaterals.save(c);

        boolean dealScoped = row.getApplicationReference() != null;
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("chargeSearchId", searchId);
        detail.put("collateralId", row.getCollateralId());
        detail.put("assetIdentifier", row.getAssetIdentifier());
        detail.put("acknowledged", acknowledge);
        detail.put("priorChargeStatus", c.getPriorChargeStatus());
        detail.put("ourRanking", String.valueOf(c.getChargeRanking()));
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
                "%s the registry-reported prior charge on collateral #%d (%s) — market value and "
                        .formatted(acknowledge ? "Confirmed" : "Dismissed", row.getCollateralId(),
                                String.valueOf(row.getPriorChargeHolder()))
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
        Set<String> assumedTypes = new LinkedHashSet<>();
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
            // "Searched" is per HOLDING and means the registry actually looked: a row whose answer
            // is ASSET_NOT_FOUND or REGISTRY_UNAVAILABLE is a record of an attempt, not of a search.
            List<CollateralChargeSearch> realSearches = holdingSearches.stream()
                    .filter(r -> !NOT_A_SEARCH.contains(r.getRegistrySearchStatus()))
                    .toList();
            boolean holdingSearched = !realSearches.isEmpty();
            CollateralChargeSearch latest = realSearches.isEmpty()
                    ? (holdingSearches.isEmpty() ? null : holdingSearches.get(0))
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
                    if (!holdingSearches.isEmpty()) {
                        unavailable++;
                    }
                }
            }
            if (latest != null && latest.isPriorChargeReported()) {
                priorChargeHoldings++;
                if ("PENDING".equals(latest.getReviewStatus())) {
                    pending++;
                }
            }
            if ("CONFIRMED".equals(c.getPriorChargeStatus())) {
                confirmed++;
            } else if ("DISMISSED".equals(c.getPriorChargeStatus())) {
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
                    c.getPriorChargeStatus(), latest == null ? null : latest.getId()));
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
            caveats.add(("%d holding(s) have only an ASSET_NOT_FOUND / REGISTRY_UNAVAILABLE answer on "
                    + "file — an attempt is not a search and is counted as UNSEARCHED").formatted(unavailable));
        }
        if (!assumedTypes.isEmpty()) {
            caveats.add(("registrability was ASSUMED (no COLLATERAL_MASTER.chargeRegistrable authored) "
                    + "for collateral type(s): %s — author the flag to make this deterministic")
                    .formatted(String.join(", ", assumedTypes)));
        }
        if (pending > 0) {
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

    private static List<Map<String, Object>> chargeMaps(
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
            out.add(m);
        }
        return out;
    }

    private static Integer bestRanking(List<Canonical.CollateralChargeSearch.ChargeEntry> charges) {
        Integer best = null;
        for (Canonical.CollateralChargeSearch.ChargeEntry e : charges) {
            if (e.ranking() != null && (best == null || e.ranking() < best)) {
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
