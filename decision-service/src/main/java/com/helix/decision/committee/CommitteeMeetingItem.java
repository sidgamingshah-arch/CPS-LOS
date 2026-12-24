package com.helix.decision.committee;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Week U2 (lane f): one agenda item — a committee-mode credit decision PINNED by id with the routing facts it carried
 * when it was added (reference, label, authority, the routed quorum, the router, the engine gate's stage key). It
 * never moves the decision. {@code openDecisionKey} (the decision id) is set while the item is ON_AGENDA of a
 * SCHEDULED / IN_SESSION meeting; its unique index backs the {@code committee-meeting-item} lock.
 */
@Entity
@Table(name = "committee_meeting_items", indexes = {
        @Index(name = "ux_committee_meeting_items_decision", columnList = "meetingId, decisionId", unique = true),
        @Index(name = "ux_committee_meeting_items_open", columnList = "openDecisionKey", unique = true)})
@Getter
@Setter
public class CommitteeMeetingItem {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long meetingId;

    @Column(nullable = false)
    private Long decisionId;

    @Column(length = 60)
    private String applicationReference;
    @Column(length = 120)
    private String committeeLabel;
    @Column(length = 30)
    private String requiredAuthority;
    private Integer quorumRequired;
    @Column(length = 80)
    private String routedBy;
    @Column(length = 40)
    private String approvalGateStageKey;

    /** ON_AGENDA | REMOVED. */
    @Column(length = 20)
    private String status;

    @Column(length = 40)
    private String openDecisionKey;

    @Column(length = 120)
    private String addedBy;
    private Instant addedAt;
    @Column(length = 120)
    private String removedBy;
    @Column(length = 1000)
    private String removedReason;
    private Instant removedAt;
}
