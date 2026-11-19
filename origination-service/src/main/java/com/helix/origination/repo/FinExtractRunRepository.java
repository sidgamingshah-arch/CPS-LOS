package com.helix.origination.repo;

import com.helix.origination.entity.FinExtractRun;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface FinExtractRunRepository extends JpaRepository<FinExtractRun, Long> {

    List<FinExtractRun> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<FinExtractRun> findByApplicationReferenceAndStatus(String applicationReference, String status);
}
