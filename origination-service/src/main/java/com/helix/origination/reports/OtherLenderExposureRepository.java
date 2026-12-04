package com.helix.origination.reports;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface OtherLenderExposureRepository extends JpaRepository<OtherLenderExposure, Long> {

    List<OtherLenderExposure> findByApplicationRefOrderByIdAsc(String applicationRef);

    List<OtherLenderExposure> findBySourceFindingId(Long sourceFindingId);
}
