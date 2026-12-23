package com.helix.counterparty.individual;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface IndividualScreeningRepository extends JpaRepository<IndividualScreening, Long> {

    List<IndividualScreening> findByIndividualIdAndCounterpartyIdOrderByIdDesc(Long individualId, Long counterpartyId);

    List<IndividualScreening> findByIndividualIdOrderByIdDesc(Long individualId);

    /** Whether any person's screening pins the hub record (an orphan is adopted only when none does). */
    boolean existsByHubRecordId(Long hubRecordId);
}
