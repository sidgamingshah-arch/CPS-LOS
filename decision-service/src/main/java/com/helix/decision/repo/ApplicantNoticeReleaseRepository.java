package com.helix.decision.repo;

import com.helix.decision.entity.ApplicantNoticeRelease;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ApplicantNoticeReleaseRepository extends JpaRepository<ApplicantNoticeRelease, Long> {

    Optional<ApplicantNoticeRelease> findByDecisionId(Long decisionId);

    List<ApplicantNoticeRelease> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
