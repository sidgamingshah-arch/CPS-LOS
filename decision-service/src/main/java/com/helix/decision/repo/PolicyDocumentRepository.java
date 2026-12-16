package com.helix.decision.repo;

import com.helix.decision.entity.PolicyDocument;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface PolicyDocumentRepository extends JpaRepository<PolicyDocument, Long> {

    List<PolicyDocument> findByLibraryKeyOrderByVersionNoDesc(String libraryKey);

    List<PolicyDocument> findByStatusInOrderByLibraryKeyAscVersionNoDesc(Collection<String> statuses);

    List<PolicyDocument> findAllByOrderByLibraryKeyAscVersionNoDesc();
}
