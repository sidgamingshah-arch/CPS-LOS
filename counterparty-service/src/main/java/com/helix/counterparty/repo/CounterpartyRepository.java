package com.helix.counterparty.repo;

import com.helix.counterparty.entity.Counterparty;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface CounterpartyRepository extends JpaRepository<Counterparty, Long> {
    Optional<Counterparty> findByReference(String reference);

    java.util.List<Counterparty> findByGroupId(Long groupId);

    java.util.List<Counterparty> findByRecordTypeAndLifecycleStatus(String recordType, String lifecycleStatus);

    java.util.List<Counterparty> findByKycStatus(String kycStatus);

    /** The RM's book: every counterparty whose RM of record is {@code rmId}. */
    java.util.List<Counterparty> findByRmIdIgnoreCaseOrderByIdAsc(String rmId);

    /** Theme I: the counterparty a channel's customer reference already names (one per pair: a unique index). */
    Optional<Counterparty> findBySourceChannelAndSourceExternalRef(String sourceChannel, String sourceExternalRef);

    /** Rows predating the createdBy column (null) — backfilled from the audit trail at startup. */
    java.util.List<Counterparty> findByCreatedByIsNull();

    /**
     * The exposure-norm classification of a batch of counterparties (B4): reference, sector, country, group id
     * and the group's reference — a projection, so no entity (and none of its encrypted columns) is materialised.
     * Read by limit-service to classify its limit book by obligor, group, sector and country.
     */
    @org.springframework.data.jpa.repository.Query("select c.reference, c.sector, c.country, c.groupId, g.reference"
            + " from Counterparty c left join CounterpartyGroup g on g.id = c.groupId where c.reference in :refs")
    java.util.List<Object[]> classificationOf(
            @org.springframework.data.repository.query.Param("refs") java.util.Collection<String> refs);
}
