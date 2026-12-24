package com.helix.decision.committee;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommitteeMeetingAttendanceRepository extends JpaRepository<CommitteeMeetingAttendance, Long> {
    List<CommitteeMeetingAttendance> findByMeetingIdOrderByAttendeeKeyAsc(Long meetingId);

    Optional<CommitteeMeetingAttendance> findByMeetingIdAndAttendeeKey(Long meetingId, String attendeeKey);
}
