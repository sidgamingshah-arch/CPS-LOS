package com.helix.decision.entity;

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
 * BDB H.4: a named person's release of the applicant's HELD notice of an AUTOMATED decline (one per decision). Until
 * this row exists, decision-service's {@code ApplicantNoticeGate} holds the customer-facing legs of the decline notice
 * (the internal notice is never held).
 */
@Entity
@Table(name = "applicant_notice_releases")
@Getter
@Setter
public class ApplicantNoticeRelease {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, unique = true)
    private Long decisionId;

    @Column(nullable = false, length = 120)
    private String releasedBy;

    @Column(nullable = false, length = 2000)
    private String reason;

    private Long noticeId;

    @Column(length = 400)
    private String outcome;

    private Instant releasedAt;
}
