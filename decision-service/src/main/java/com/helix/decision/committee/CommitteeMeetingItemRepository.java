package com.helix.decision.committee;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommitteeMeetingItemRepository extends JpaRepository<CommitteeMeetingItem, Long> {
    List<CommitteeMeetingItem> findByMeetingIdOrderByIdAsc(Long meetingId);

    Optional<CommitteeMeetingItem> findByOpenDecisionKey(String openDecisionKey);
}
