package com.helix.counterparty.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.service.ExternalRatingService.Equivalence;
import com.helix.counterparty.service.ExternalRatingService.ResolutionContext;
import org.springframework.stereotype.Service;

import java.util.Optional;
import java.util.Set;

/**
 * Ingests an external-rating feed via the canonical connector contract (PRD §8): idempotent,
 * provenance-stamped, failures surfaced as warnings — the same shape as
 * {@link BureauIngestionService} and {@link ScreeningIngestionService}. Both directions are
 * supported: PUSH (an external caller POSTs a raw vendor payload) and PULL (Helix fetches out,
 * simulated by default via {@link ExternalRatingFetchSource}).
 *
 * <p><b>Governance.</b> A fetched rating is DATA ABOUT the obligor. It is stored as an advisory
 * {@code ExternalRating} row and stamped SYSTEM ({@code audit.engine}) — never AI, never HUMAN. It
 * does not create or mutate an internal rating, a PD, or a booked capital figure; the obligor row is
 * never touched. It becomes eligible to feed the deterministic ECRA capital path only after a named
 * human ACCEPTS it (and only if the equivalence master maps its value at all).
 *
 * <p>This bean is NOT transactional on purpose: it performs the provider fetch and the config reads
 * (which are HTTP) and only then hands a fully resolved payload to {@link ExternalRatingStore},
 * whose single short transaction does the DB work. SQLite is single-writer behind a one-connection
 * pool, so a write transaction held open across a network call would stall every other writer.
 */
@Service
public class ExternalRatingIngestionService {

    private final ExternalRatingConnector connector;
    private final ExternalRatingFetchSource fetchSource;
    private final ExternalRatingService service;
    private final ExternalRatingStore store;
    private final CounterpartyRepository counterparties;

    public ExternalRatingIngestionService(ExternalRatingConnector connector,
                                          ExternalRatingFetchSource fetchSource,
                                          ExternalRatingService service,
                                          ExternalRatingStore store,
                                          CounterpartyRepository counterparties) {
        this.connector = connector;
        this.fetchSource = fetchSource;
        this.service = service;
        this.store = store;
        this.counterparties = counterparties;
    }

    /** PUSH: an external caller POSTs a raw vendor payload for an obligor. */
    public Result ingest(String counterpartyReference, Envelope<RawExternalRatingPayload> envelope,
                         String actor) {
        Counterparty cp = counterparties.findByReference(counterpartyReference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyReference));
        if (envelope == null || envelope.payload() == null) {
            throw ApiException.badRequest("An envelope with a payload is required");
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }
        // Pre-flight replay check: short-circuits before any config round-trip. The store re-checks
        // inside its transaction, which is what actually makes the ingest idempotent.
        Optional<String> prior = store.priorCanonicalRef(key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.RATING_AGENCY, key, prior.get());
        }

        var warnings = connector.validate(envelope.payload());
        Provenance prov = Provenance.of(SourceSystem.RATING_AGENCY, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.IssuerRating canonical = connector.map(envelope.payload(), prov);
        if (SourceValues.blank(canonical.agencyCode())) {
            throw ApiException.badRequest("payload.agency (the rating agency code) is required");
        }
        if (SourceValues.blank(canonical.agencyScaleValue())) {
            throw ApiException.badRequest("payload.rating (the agency's own scale value) is required");
        }
        // An unsupported SCOPE is rejected, never reclassified: coercing it to ISSUER would put an
        // instrument-level rating on the obligor's entity-level version line, where it would
        // supersede the real issuer rating and become the ECRA input of record for the whole obligor.
        if (!ExternalRatingConnector.RATING_TYPES.contains(canonical.ratingType())) {
            throw ApiException.badRequest("payload.ratingScope '%s' is not supported — must be one of %s"
                    .formatted(canonical.ratingType(), ExternalRatingConnector.RATING_TYPES));
        }
        if ("ISSUE".equals(canonical.ratingType()) && SourceValues.blank(canonical.issueIdentifier())) {
            throw ApiException.badRequest(
                    "payload.instrument is required for an ISSUE-scope rating — without it the issue "
                            + "rating would collide with the obligor's entity-level rating line");
        }
        // A ratingAsOf is REQUIRED, not merely warned about: supersession is decided by comparing
        // as-of dates, so an undated rating cannot be proven newer or older than the incumbent and
        // would otherwise decide its own place on the version line by accident.
        if (canonical.ratingAsOf() == null) {
            throw ApiException.badRequest(
                    "payload.ratingDate is required and must be an ISO date (yyyy-MM-dd) — the "
                            + "register decides supersession by as-of date");
        }

        // The notch equivalence is CONFIG, resolved here (outside the transaction) and stored as the
        // as-ingested snapshot. An unauthored value stays UNMAPPED — never guessed onto a grade.
        ResolutionContext ctx = service.context(cp.getJurisdiction(), Set.of(canonical.agencyCode()));
        Equivalence equivalence = service.resolveEquivalence(ctx, canonical.agencyCode(),
                canonical.agencyScaleValue());

        return store.persist(counterpartyReference, canonical, envelope, equivalence, warnings, actor);
    }

    /**
     * PULL: Helix fetches one agency's rating from the provider (simulated by default; live via
     * {@code helix.rating-agency.base-url}), then ingests it on the same idempotent path.
     */
    public Result pull(String counterpartyReference, String agencyCode, String actor) {
        Counterparty cp = counterparties.findByReference(counterpartyReference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyReference));
        Envelope<RawExternalRatingPayload> envelope =
                fetchSource.fetch(agencyCode, cp.getLegalName(), cp.getReference());
        return ingest(counterpartyReference, envelope, actor);
    }
}
