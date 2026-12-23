package com.helix.portfolio.repo;

import com.helix.portfolio.entity.ExposureRecord;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ExposureRecordRepository extends JpaRepository<ExposureRecord, Long> {
    Optional<ExposureRecord> findByApplicationReference(String applicationReference);

    List<ExposureRecord> findByJurisdiction(String jurisdiction);

    /** Theme P week 4: the connected-exposure door's reads (each group's counterparties and applications). */
    List<ExposureRecord> findByCounterpartyRefIn(java.util.Collection<String> counterpartyRefs);

    List<ExposureRecord> findByApplicationReferenceIn(java.util.Collection<String> applicationReferences);
}
