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
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Week U2 (lane f): one committee meeting — a RECORD of an agenda, its attendance and its minutes, never a vote, a
 * quorum or a decision. SCHEDULED → IN_SESSION → ADJOURNED → MINUTES_CONFIRMED, or SCHEDULED → CANCELLED.
 * {@code openKey} ({@code <label trimmed, lower-cased>|<date>}) is set while the meeting is not CANCELLED — scheduled,
 * in session, adjourned or minuted — so a committee sits once per date and only a cancellation frees it; its unique
 * index backs the {@code committee-meeting} lock taken at open.
 */
@Entity
@Table(name = "committee_meetings", indexes = {
        @Index(name = "ux_committee_meetings_open", columnList = "openKey", unique = true),
        @Index(name = "idx_committee_meetings_label", columnList = "committeeLabel")})
@Getter
@Setter
public class CommitteeMeeting {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 200)
    private String title;

    @Column(nullable = false, length = 120)
    private String committeeLabel;

    /** ISO date (yyyy-mm-dd) the meeting sits on. */
    @Column(nullable = false, length = 10)
    private String meetingDate;

    @Column(nullable = false, length = 30)
    private String status;

    @Column(nullable = false, length = 120)
    private String secretary;

    @Column(nullable = false, length = 120)
    private String chair;

    /** The COMMITTEE_MEETING_POLICY record pinned at open, and its agenda cap, used by every agenda build. */
    private Long policyRecordId;
    private Integer policyVersion;
    private Integer maxAgendaItems;

    @Column(length = 200)
    private String openKey;

    private Instant startedAt;
    private Instant endedAt;

    /**
     * M1: every reassignment of the secretary or the chair, oldest first, each {@code {role, from, to, by, reason, at}}
     * (kept on the meeting so the minutes state it; each is also audited).
     */
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    @Column(length = 20000)
    private List<Map<String, Object>> reassignments;

    @Column(length = 120)
    private String cancelledBy;
    @Column(length = 1000)
    private String cancelReason;
    private Instant cancelledAt;

    @CreationTimestamp
    private Instant createdAt;
    @UpdateTimestamp
    private Instant updatedAt;
}
