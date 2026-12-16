package com.helix.common.dms.integrity;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface DocumentIntegrityReportRepository extends JpaRepository<DocumentIntegrityReport, Long> {

    Optional<DocumentIntegrityReport> findByStoredDocumentId(Long storedDocumentId);

    List<DocumentIntegrityReport> findByStoredDocumentIdIn(Collection<Long> storedDocumentIds);

    List<DocumentIntegrityReport> findBySubjectRefOrderByIdDesc(String subjectRef);

    List<DocumentIntegrityReport> findBySubjectTypeAndSubjectRefOrderByIdDesc(String subjectType, String subjectRef);
}
