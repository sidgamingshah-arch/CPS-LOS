package com.helix.origination.extdata;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/** GSTN / Account Aggregator answers landed beside the spread (D3). */
public interface FinancialDataRecordRepository extends JpaRepository<FinancialDataRecord, Long> {

    List<FinancialDataRecord> findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(String counterpartyRef,
                                                                                         String domain, String state);

    List<FinancialDataRecord> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<FinancialDataRecord> findByRecordStateOrderByIdDesc(String state);

    List<FinancialDataRecord> findByIdempotencyKey(String idempotencyKey);
}
