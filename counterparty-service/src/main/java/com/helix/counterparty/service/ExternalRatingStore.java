package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import com.helix.counterparty.entity.ExternalRating;
import com.helix.counterparty.repo.ExternalRatingRepository;
import com.helix.counterparty.service.ExternalRatingService.Equivalence;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;

/**
 * ALL database work for the external-rating register, and ONLY database work (R10-I).
 *
 * <p>Every method here is transactional and makes NO outbound HTTP call: the provider fetch and the
 * config reads (equivalence master, policy, ECRA pack) happen in the orchestrating services BEFORE
 * a transaction is opened. That split is deliberate — SQLite is single-writer behind a
 * one-connection Hikari pool, so a read-write transaction held open across a network call would
 * stall (or deadlock) every other writer in the service.
 */
@Service
public class ExternalRatingStore {

    private final ExternalRatingRepository ratings;
    private final IngestionGuard guard;
    private final AuditService audit;

    public ExternalRatingStore(ExternalRatingRepository ratings, IngestionGuard guard, AuditService audit) {
        this.ratings = ratings;
        this.guard = guard;
        this.audit = audit;
    }

    /** Cheap pre-flight duplicate check so a replay costs no provider/config round-trips. */
    public Optional<String> priorCanonicalRef(String idempotencyKey) {
        return guard.priorIngestion(SourceSystem.RATING_AGENCY, idempotencyKey)
                .map(rec -> rec.getCanonicalRef());
    }

    /**
     * Persists one fed rating: idempotency-guarded, appending a new LIVE row and SUPERSEDING (never
     * overwriting) that agency's previous one. The equivalence has already been resolved from config
     * by the caller and is stored as the as-ingested snapshot.
     *
     * <p>The feed is stamped SYSTEM ({@code audit.engine}) — never AI, never HUMAN: a provider
     * delivering data is neither a model exercising judgement nor a named person's decision. The
     * row is {@code advisory} and no authoritative figure is written.
     */
    @Transactional
    public Result persist(String counterpartyReference, Canonical.IssuerRating canon,
                          Envelope<RawExternalRatingPayload> envelope, Equivalence equivalence,
                          List<String> warnings, String actor) {
        String key = envelope.idempotencyKey();
        // Re-checked inside the transaction: the pre-flight check above is only an optimisation.
        Optional<String> prior = priorCanonicalRef(key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.RATING_AGENCY, key, prior.get());
        }

        String ratingType = canon.ratingType() == null
                ? ExternalRatingConnector.DEFAULT_RATING_TYPE : canon.ratingType();
        // Normalised to "" (never null) so one agency's version line is a single comparable value.
        // An ISSUER-scope rating is entity-level, so any instrument the vendor sent is dropped here
        // rather than putting an entity rating on an issue line (the connector already warns).
        String issue = ExternalRatingConnector.DEFAULT_RATING_TYPE.equals(ratingType)
                || canon.issueIdentifier() == null ? "" : canon.issueIdentifier();
        List<String> notes = new ArrayList<>(warnings);

        ExternalRating row = new ExternalRating();
        row.setCounterpartyReference(counterpartyReference);
        row.setAgencyCode(canon.agencyCode());
        row.setAgencyName(canon.agencyName());
        row.setAgencyScaleValue(canon.agencyScaleValue());
        row.setRatingType(ratingType);
        row.setIssueIdentifier(issue);
        row.setOutlook(canon.outlook());
        row.setRatingAction(canon.ratingAction());
        row.setWatchStatus(canon.watchStatus());
        row.setRatingAsOf(canon.ratingAsOf());
        row.setSolicited(canon.solicited() == null || canon.solicited());
        row.setEquivalenceStatus(equivalence.status());
        row.setInternalEquivalentGrade(equivalence.internalGrade());
        row.setEquivalenceNotch(equivalence.notch());
        row.setEquivalenceMasterRef(equivalence.masterRef());
        row.setEquivalenceMasterVersion(equivalence.masterVersion());
        row.setAcceptanceStatus(ExternalRating.ACCEPTANCE_PENDING);
        row.setSourceSystem(SourceSystem.RATING_AGENCY.name());
        row.setSourceVendor(envelope.vendor());
        row.setSourceReference(key);
        row.setPayloadVersion(envelope.payloadVersion());
        row.setRetrievedAt(canon.provenance() == null ? Instant.now() : canon.provenance().retrievedAt());
        row.setObservationAsOf(ExternalRatingConnector.observationAsOf(envelope.payload()));
        row.setAdvisory(true);
        row.setCreatedBy(actor);
        Map<String, Object> extras = new LinkedHashMap<>();
        if (envelope.payload() != null && envelope.payload().extras() != null) {
            extras.putAll(envelope.payload().extras());
        }
        row.setVendorExtras(extras);
        notes.addAll(equivalence.notes());

        // Supersession: the SAME agency's previous LIVE rating on this line steps aside; the row is
        // retained verbatim as history (append-only), never updated in place with the new value.
        Optional<ExternalRating> incumbent = ratings
                .findFirstByCounterpartyReferenceAndAgencyCodeAndRatingTypeAndIssueIdentifierAndRatingStateOrderByIdDesc(
                        counterpartyReference, canon.agencyCode(), ratingType, issue, ExternalRating.STATE_LIVE);
        // A row may only go LIVE over an incumbent when it can be PROVEN newer. The ingest requires
        // a parseable ratingAsOf (see ExternalRatingIngestionService), and every stored row therefore
        // carries one, so "cannot prove newer" reduces to "is dated at or before the incumbent" —
        // but the null guard stays because a row predating that rule would otherwise decide the
        // comparison by accident, and an undated row must never displace a dated one.
        boolean cannotProveNewer = incumbent.isPresent()
                && (canon.ratingAsOf() == null || incumbent.get().getRatingAsOf() == null
                || canon.ratingAsOf().isBefore(incumbent.get().getRatingAsOf()));
        if (cannotProveNewer) {
            // A historical back-fill must not displace a NEWER live rating. It is still recorded —
            // dropping vendor data silently is never acceptable — but it lands as history.
            row.setRatingState(ExternalRating.STATE_SUPERSEDED);
            row.setSupersededById(incumbent.get().getId());
            row.setSupersededAt(Instant.now());
            notes.add(("rating as-of %s does not supersede the live %s rating as-of %s — stored as "
                    + "HISTORY, the live rating is unchanged").formatted(
                    canon.ratingAsOf(), canon.agencyCode(), incumbent.get().getRatingAsOf()));
        } else {
            row.setRatingState(ExternalRating.STATE_LIVE);
        }
        ExternalRating saved = ratings.save(row);

        if (incumbent.isPresent() && !cannotProveNewer) {
            ExternalRating old = incumbent.get();
            old.setRatingState(ExternalRating.STATE_SUPERSEDED);
            old.setSupersededById(saved.getId());
            old.setSupersededAt(Instant.now());
            ratings.save(old);
            notes.add("superseded %s rating %s (row %d) — retained as history"
                    .formatted(old.getAgencyCode(), old.getAgencyScaleValue(), old.getId()));
        }

        guard.record(SourceSystem.RATING_AGENCY, key, counterpartyReference,
                "ingested %s external rating %s (%s) from %s".formatted(
                        canon.agencyCode(), canon.agencyScaleValue(), ratingType, envelope.vendor()));

        audit.engine("EXTERNAL_RATING_INGESTED", "ExternalRating", String.valueOf(saved.getId()),
                ("Ingested %s external rating %s for %s from vendor %s — advisory INPUT, %s equivalence; "
                        + "no internal rating, PD or capital figure moved").formatted(
                        canon.agencyCode(), canon.agencyScaleValue(), counterpartyReference,
                        envelope.vendor(), equivalence.status()),
                Map.of("counterpartyReference", counterpartyReference,
                        "agency", String.valueOf(canon.agencyCode()),
                        "agencyScaleValue", String.valueOf(canon.agencyScaleValue()),
                        "ratingType", ratingType,
                        "equivalenceStatus", equivalence.status(),
                        "internalEquivalentGrade", String.valueOf(equivalence.internalGrade()),
                        "vendor", String.valueOf(envelope.vendor()),
                        "idempotencyKey", key,
                        "advisory", true,
                        "authoritativeFigureMoved", false));

        return Result.accepted(SourceSystem.RATING_AGENCY, key, counterpartyReference,
                "ingested %s external rating %s (advisory input, equivalence %s)".formatted(
                        canon.agencyCode(), canon.agencyScaleValue(), equivalence.status()),
                notes);
    }

    /**
     * Re-stamps the stored equivalence snapshot of the given LIVE rows from resolutions the caller
     * already computed against the CURRENT config. The RESOLUTION is deterministic (versioned config
     * in, a grade out — no judgement), but the ACT of applying a re-authored mapping to live rows is
     * a named person's, so the trail stamps that actor rather than "engine": otherwise nobody could
     * say who pushed a new equivalence onto the register. It moves no authoritative figure.
     */
    @Transactional
    public List<ExternalRating> applyEquivalences(String counterpartyReference,
                                                  Map<Long, Equivalence> resolutions, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to re-apply the equivalence mapping");
        }
        List<ExternalRating> rows = ratings.findByCounterpartyReferenceAndRatingStateOrderByIdDesc(
                counterpartyReference, ExternalRating.STATE_LIVE);
        int changed = 0;
        for (ExternalRating row : rows) {
            Equivalence eq = resolutions.get(row.getId());
            if (eq == null) {
                continue;   // row appeared after the resolutions were computed — left for next refresh
            }
            String before = row.getInternalEquivalentGrade();
            row.setEquivalenceStatus(eq.status());
            row.setInternalEquivalentGrade(eq.internalGrade());
            row.setEquivalenceNotch(eq.notch());
            row.setEquivalenceMasterRef(eq.masterRef());
            row.setEquivalenceMasterVersion(eq.masterVersion());
            if (!Objects.equals(before, eq.internalGrade())) {
                changed++;
            }
        }
        ratings.saveAll(rows);
        audit.human(actor, "EXTERNAL_RATING_EQUIVALENCE_REFRESHED", "Counterparty", counterpartyReference,
                ("Re-resolved %d live external rating(s) against the current equivalence master "
                        + "(%d internal-equivalent grade change(s)) — a deterministic re-read of "
                        + "versioned config; no authoritative figure moved")
                        .formatted(rows.size(), changed),
                Map.of("counterpartyReference", counterpartyReference, "liveRatings", rows.size(),
                        "gradesChanged", changed, "deterministic", true, "advisory", true,
                        "authoritativeFigureMoved", false));
        return rows;
    }

    /**
     * A named human ACCEPTS or REJECTS a fed rating. Acceptance is what makes a rating eligible to
     * feed the deterministic ECRA path; it moves no figure by itself. No HTTP here, so this stays
     * a plain short transaction.
     */
    @Transactional
    public ExternalRating decide(Long id, String actor, String note, boolean accepted) {
        ExternalRating row = ratings.findById(id)
                .orElseThrow(() -> ApiException.notFound("No external rating: " + id));
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to decide on an external rating");
        }
        if (!ExternalRating.ACCEPTANCE_PENDING.equals(row.getAcceptanceStatus())) {
            throw ApiException.conflict(
                    "External rating %d is already %s".formatted(id, row.getAcceptanceStatus()));
        }
        // SoD: a PULL/PUSH from the provider is stamped by whoever triggered it. Whoever supplied
        // the data cannot also wave it through into the capital path.
        if (actor.equalsIgnoreCase(row.getCreatedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Segregation of duties: %s supplied external rating %d and cannot also decide on it"
                            .formatted(actor, id));
        }
        row.setAcceptanceStatus(accepted
                ? ExternalRating.ACCEPTANCE_ACCEPTED : ExternalRating.ACCEPTANCE_REJECTED);
        row.setAcceptedBy(actor);
        row.setAcceptedAt(Instant.now());
        row.setAcceptanceNote(note);
        ratings.save(row);
        audit.human(actor, accepted ? "EXTERNAL_RATING_ACCEPTED" : "EXTERNAL_RATING_REJECTED",
                "ExternalRating", String.valueOf(id),
                ("%s the %s external rating %s for %s — acceptance opens the deterministic ECRA path "
                        + "only; no internal rating, PD or capital figure is moved by this decision")
                        .formatted(accepted ? "Accepted" : "Rejected", row.getAgencyCode(),
                                row.getAgencyScaleValue(), row.getCounterpartyReference()),
                Map.of("counterpartyReference", String.valueOf(row.getCounterpartyReference()),
                        "agency", String.valueOf(row.getAgencyCode()),
                        "agencyScaleValue", String.valueOf(row.getAgencyScaleValue()),
                        "equivalenceStatus", String.valueOf(row.getEquivalenceStatus()),
                        "internalEquivalentGrade", String.valueOf(row.getInternalEquivalentGrade()),
                        "note", note == null ? "" : note,
                        "authoritativeFigureMoved", false));
        return row;
    }
}
