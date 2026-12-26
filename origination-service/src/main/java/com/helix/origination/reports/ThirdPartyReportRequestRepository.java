package com.helix.origination.reports;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ThirdPartyReportRequestRepository extends JpaRepository<ThirdPartyReportRequest, Long> {

    List<ThirdPartyReportRequest> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    List<ThirdPartyReportRequest> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<ThirdPartyReportRequest> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
