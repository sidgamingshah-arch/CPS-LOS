package com.helix.counterparty.extdata;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/** The hub's landed records for the domains counterparty-service keeps (D3). */
public interface ExternalDataRecordRepository extends JpaRepository<ExternalDataRecord, Long> {

    List<ExternalDataRecord> findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(String counterpartyRef,
                                                                                        String domain, String state);

    List<ExternalDataRecord> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<ExternalDataRecord> findByRecordStateOrderByIdDesc(String state);

    List<ExternalDataRecord> findByIdempotencyKey(String idempotencyKey);
}
