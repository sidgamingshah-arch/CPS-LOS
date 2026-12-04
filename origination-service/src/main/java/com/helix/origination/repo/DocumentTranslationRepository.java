package com.helix.origination.repo;

import com.helix.origination.entity.DocumentTranslation;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface DocumentTranslationRepository extends JpaRepository<DocumentTranslation, Long> {

    List<DocumentTranslation> findByDocumentIdOrderByIdDesc(Long documentId);

    List<DocumentTranslation> findByDocumentIdInOrderByIdDesc(Collection<Long> documentIds);
}
