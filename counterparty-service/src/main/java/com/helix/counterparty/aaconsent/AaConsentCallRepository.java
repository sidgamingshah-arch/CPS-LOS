package com.helix.counterparty.aaconsent;

import com.helix.counterparty.extdata.ExternalDataCall;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.Instant;

/**
 * Week U3 (lane d): the consent's fetch count, read on the hub's OWN call log — every row made under the consent whose
 * request bytes were built and reserved ({@code requestSha256} set: it left, or may have left, the bank), whatever its
 * answer. A refusal before sending has no request hash and never counts.
 */
public interface AaConsentCallRepository extends JpaRepository<ExternalDataCall, Long> {

    @Query("select count(c) from ExternalDataCall c where c.aaConsentRef = :ref and c.requestSha256 is not null"
            + " and c.startedAt > :from")
    long requestsSince(@Param("ref") String consentRef, @Param("from") Instant from);

    @Query("select count(c) from ExternalDataCall c where c.aaConsentRef = :ref and c.requestSha256 is not null")
    long requestsEver(@Param("ref") String consentRef);

    @Query("select min(c.startedAt) from ExternalDataCall c where c.aaConsentRef = :ref and c.requestSha256 is not null"
            + " and c.startedAt > :from")
    Instant oldestSince(@Param("ref") String consentRef, @Param("from") Instant from);
}
