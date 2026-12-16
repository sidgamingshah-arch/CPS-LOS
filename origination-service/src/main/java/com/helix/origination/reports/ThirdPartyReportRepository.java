package com.helix.origination.reports;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ThirdPartyReportRepository extends JpaRepository<ThirdPartyReport, Long> {

    List<ThirdPartyReport> findByApplicationRefOrderByIdDesc(String applicationRef);

    List<ThirdPartyReport> findByStoredDocIdAndStatusNot(Long storedDocId, String status);

    List<ThirdPartyReport> findByCollateralIdOrderByIdDesc(Long collateralId);
}
