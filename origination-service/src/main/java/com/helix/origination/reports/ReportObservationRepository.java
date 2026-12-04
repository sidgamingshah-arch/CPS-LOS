package com.helix.origination.reports;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ReportObservationRepository extends JpaRepository<ReportObservation, Long> {

    List<ReportObservation> findByApplicationRefOrderByIdAsc(String applicationRef);

    List<ReportObservation> findByCollateralIdOrderByIdAsc(Long collateralId);
}
