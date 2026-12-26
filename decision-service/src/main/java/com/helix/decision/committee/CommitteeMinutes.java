package com.helix.decision.committee;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Week U2 (lane f): one version of a meeting's minutes, rendered deterministically (rule {@code committee-minutes/1})
 * from the recorded votes. The rendered {@code html} is kept, so a version's print shows that version, never a
 * re-render. DRAFT until the chair confirms it into the DMS ({@code documentId}).
 */
@Entity
@Table(name = "committee_minutes", indexes = {
        @Index(name = "ux_committee_minutes_version", columnList = "meetingId, version", unique = true)})
@Getter
@Setter
public class CommitteeMinutes {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long meetingId;

    @Column(nullable = false)
    private Integer version;

    /** DRAFT | CONFIRMED. */
    @Column(length = 20)
    private String status;

    @Column(length = 40)
    private String rule;

    @Column(length = 64)
    private String sha256;

    @Column(length = 64)
    private String inputsFingerprint;

    @Lob
    @Column(length = 4_000_000)
    private String html;

    @Column(length = 120)
    private String draftedBy;
    private Instant draftedAt;
    @Column(length = 120)
    private String confirmedBy;
    private Instant confirmedAt;
    private Long documentId;
}
