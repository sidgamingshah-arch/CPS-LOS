package com.helix.origination.repo;

import com.helix.origination.entity.EligibilityAssessment;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface EligibilityAssessmentRepository extends JpaRepository<EligibilityAssessment, Long> {

    List<EligibilityAssessment> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
