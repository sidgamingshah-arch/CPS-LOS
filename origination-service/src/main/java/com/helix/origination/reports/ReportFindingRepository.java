package com.helix.origination.reports;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ReportFindingRepository extends JpaRepository<ReportFinding, Long> {

    List<ReportFinding> findByReportIdOrderByIdAsc(Long reportId);

    List<ReportFinding> findByApplicationRefOrderByIdAsc(String applicationRef);
}
