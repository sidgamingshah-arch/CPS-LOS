package com.helix.common.dms.integrity;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface DocumentIntegrityFindingRepository extends JpaRepository<DocumentIntegrityFinding, Long> {

    List<DocumentIntegrityFinding> findByReportIdOrderByIdAsc(Long reportId);

    List<DocumentIntegrityFinding> findByReportIdInOrderByIdAsc(Collection<Long> reportIds);
}
