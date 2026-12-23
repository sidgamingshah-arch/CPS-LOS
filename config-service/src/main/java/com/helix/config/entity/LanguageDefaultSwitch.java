package com.helix.config.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Theme O week 4: one request to change the platform's DEFAULT language (V2.290). It pins the versions of both LANGUAGE
 * records it moves; PENDING until a person other than the requester approves (APPLIED) or rejects (REJECTED) it. At
 * most one PENDING row (the unique partial index {@code ux_language_default_switch_pending}, both lines).
 */
@Entity
@Table(name = "language_default_switches")
@Getter
@Setter
public class LanguageDefaultSwitch {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "from_language", nullable = false, length = 8)
    private String fromLanguage;

    @Column(name = "to_language", nullable = false, length = 8)
    private String toLanguage;

    @Column(name = "from_version", nullable = false)
    private Integer fromVersion;

    @Column(name = "to_version", nullable = false)
    private Integer toVersion;

    @Column(nullable = false, length = 500)
    private String reason;

    @Column(nullable = false, length = 16)
    private String status;

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "requested_at", nullable = false)
    private Instant requestedAt;

    @Column(name = "decided_by", length = 120)
    private String decidedBy;

    @Column(name = "decided_at")
    private Instant decidedAt;

    @Column(name = "decision_comment", length = 500)
    private String decisionComment;
}
