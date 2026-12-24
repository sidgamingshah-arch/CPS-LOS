package com.helix.decision.committee;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.List;

/**
 * Week U2 (lane f): one person's attendance at a meeting — PRESENT / APOLOGIES / ABSENT, with the roles the directory
 * gave them when it was recorded (kept, so the statement beside each item's quorum reads the same tomorrow). One row
 * per (meeting, normalised attendee); a later PUT restates it.
 */
@Entity
@Table(name = "committee_meeting_attendance", indexes = {
        @Index(name = "ux_committee_meeting_attendance", columnList = "meetingId, attendeeKey", unique = true)})
@Getter
@Setter
public class CommitteeMeetingAttendance {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long meetingId;

    /** {@code ActorIdentity.canonicalise}, lower-cased. */
    @Column(nullable = false, length = 120)
    private String attendeeKey;

    @Column(length = 120)
    private String attendee;
    @Column(length = 80)
    private String capacity;
    /** PRESENT | APOLOGIES | ABSENT. */
    @Column(length = 20)
    private String status;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> rolesAtRecord;

    @Column(length = 120)
    private String recordedBy;
    private Instant recordedAt;
}
