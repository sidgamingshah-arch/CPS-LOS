package com.helix.decision.repo;

import com.helix.decision.entity.AiCamMemo;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface AiCamMemoRepository extends JpaRepository<AiCamMemo, Long> {
    List<AiCamMemo> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    Optional<AiCamMemo> findFirstByApplicationReferenceAndStatusOrderByIdDesc(String applicationReference, String status);

    boolean existsByApplicationReferenceAndStatus(String applicationReference, String status);
}
