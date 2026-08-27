package com.helix.counterparty.repo;

import com.helix.counterparty.entity.SourceDocumentLink;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface SourceDocumentLinkRepository extends JpaRepository<SourceDocumentLink, Long> {

    List<SourceDocumentLink> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);
}
