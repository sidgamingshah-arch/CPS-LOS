package com.helix.decision.repo;

import com.helix.decision.entity.DealDocumentAnswer;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface DealDocumentAnswerRepository extends JpaRepository<DealDocumentAnswer, Long> {

    List<DealDocumentAnswer> findTop50ByApplicationRefOrderByIdDesc(String applicationRef);
}
