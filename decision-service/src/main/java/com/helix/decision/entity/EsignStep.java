package com.helix.decision.entity;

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
 * U4 lane b: one step of an e-sign request, append-only (never updated, never deleted). {@code note} is a code and a
 * sentence: never an answer body, a signer name or a run of digits. {@code answerSha256} is the sha256 (hex) of the
 * provider's answer bytes, recorded even when nothing of the answer was kept.
 */
@Entity
@Table(name = "esign_steps", indexes = {
        @Index(name = "ux_esign_steps_seq", columnList = "requestKind, requestId, seq", unique = true)})
@Getter
@Setter
public class EsignStep {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 10)
    private String requestKind;

    @Column(nullable = false)
    private Long requestId;

    @Column(nullable = false)
    private int seq;

    @Column(nullable = false, length = 30)
    private String kind;

    @Column(length = 60)
    private String outcome;

    private Integer httpStatus;

    @Column(length = 64)
    private String answerSha256;

    private Long evidenceDocumentId;

    @Column(length = 120)
    private String actor;

    private Instant at;

    @Column(length = 2000)
    private String note;
}
