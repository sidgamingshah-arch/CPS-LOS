package com.helix.decision.committee;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CommitteeMeetingRepository extends JpaRepository<CommitteeMeeting, Long> {
    List<CommitteeMeeting> findAllByOrderByIdDesc();

    boolean existsByOpenKey(String openKey);
}
