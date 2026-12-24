package com.helix.decision.committee;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommitteeMinutesRepository extends JpaRepository<CommitteeMinutes, Long> {
    List<CommitteeMinutes> findByMeetingIdOrderByVersionAsc(Long meetingId);

    Optional<CommitteeMinutes> findByMeetingIdAndVersion(Long meetingId, Integer version);

    Optional<CommitteeMinutes> findFirstByMeetingIdOrderByVersionDesc(Long meetingId);
}
