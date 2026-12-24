package com.helix.decision.committee;

import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommitteeMeetingRepository extends JpaRepository<CommitteeMeeting, Long> {
    /** One page of meetings below the cursor id, newest first (the list read, F11c). */
    List<CommitteeMeeting> findByIdLessThanOrderByIdDesc(Long id, Pageable page);

    /** The meeting holding a (label, date) open key: every meeting that is not CANCELLED holds its key. */
    Optional<CommitteeMeeting> findFirstByOpenKey(String openKey);
}
