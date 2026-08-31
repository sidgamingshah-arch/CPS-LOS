package com.helix.counterparty.repo;

import com.helix.counterparty.entity.ExternalRating;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

/**
 * The external-rating register for an obligor (R10-I). Reads are ordered so the register is
 * examinable as append-only history: newest row first, superseded rows retained.
 */
public interface ExternalRatingRepository extends JpaRepository<ExternalRating, Long> {

    /** Whole register for an obligor — LIVE and SUPERSEDED, newest first. */
    List<ExternalRating> findByCounterpartyReferenceOrderByIdDesc(String counterpartyReference);

    /** Only the concurrently LIVE ratings — several agencies coexist here. */
    List<ExternalRating> findByCounterpartyReferenceAndRatingStateOrderByIdDesc(String counterpartyReference,
                                                                               String ratingState);

    /**
     * The LIVE row on one agency's version line. {@code issueIdentifier} is normalised to
     * {@code ""} for an ISSUER rating so the line is a single value, never a NULL comparison.
     */
    Optional<ExternalRating> findFirstByCounterpartyReferenceAndAgencyCodeAndRatingTypeAndIssueIdentifierAndRatingStateOrderByIdDesc(
            String counterpartyReference, String agencyCode, String ratingType, String issueIdentifier,
            String ratingState);
}
