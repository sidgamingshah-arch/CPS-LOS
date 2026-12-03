package com.helix.decision.repo;

import com.helix.decision.entity.PolicyAnswer;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface PolicyAnswerRepository extends JpaRepository<PolicyAnswer, Long> {

    List<PolicyAnswer> findTop50ByOrderByIdDesc();

    List<PolicyAnswer> findTop50ByAskedByOrderByIdDesc(String askedBy);
}
