package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.PrePersist;
import jakarta.persistence.PreUpdate;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * U4 lane b: one e-sign request of one CONFIRMED / ISSUED generated document through an approved {@code ESIGN_PROVIDER}
 * (decision V99.8.530). It pins the source (the confirmed html's sha256 and the DMS signing copy), the Signatory ids and
 * their canonical hash, and the provider / policy versions. {@code openDocumentKey} is the generated document id while
 * the request is open and NULL once terminal, under a unique index on both migration lines. Refs, codes, hashes and
 * timestamps only: no signer name, contact detail or identifier is held here.
 */
@Entity
@Table(name = "esign_requests", indexes = {
        @Index(name = "ux_esign_requests_ref", columnList = "requestRef", unique = true),
        @Index(name = "ux_esign_requests_open", columnList = "openDocumentKey", unique = true),
        @Index(name = "idx_esign_requests_document", columnList = "generatedDocumentId")})
@Getter
@Setter
public class EsignRequest {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The numeric id as text (no letter prefix). */
    @Column(length = 40)
    private String requestRef;

    @Column(nullable = false)
    private Long generatedDocumentId;

    @Column(nullable = false)
    private Long executionDocumentId;

    @Column(length = 80)
    private String executionRef;

    @Column(length = 80)
    private String templateCode;

    @Column(length = 64)
    private String sourceSha256;

    private Long sourceDocumentId;

    /** The pinned Signatory ids, a JSON list in their seq order. */
    @Lob
    @Column(length = 4000)
    private String signerIds;

    @Column(length = 64)
    private String signersSha256;

    @Column(length = 40)
    private String method;

    @Column(nullable = false, length = 40)
    private String providerCode;

    private Integer providerVersion;
    private Integer policyVersion;

    @Column(nullable = false, length = 30)
    private String status;

    @Column(length = 2000)
    private String statusReason;

    @Column(length = 40)
    private String openDocumentKey;

    @Column(length = 64)
    private String envelopeRef;

    @Column(nullable = false)
    private int attempts;

    @Column(length = 120)
    private String requestedBy;
    private Instant requestedAt;
    /** When the current send was claimed (a PENDING_SEND older than the in-doubt window may be re-sent). */
    private Instant claimedAt;
    private Instant sentAt;
    private Instant completedAt;

    private Long signedDocumentId;
    @Column(length = 64)
    private String signedSha256;
    private Long lastEvidenceDocumentId;

    @Column(nullable = false)
    private boolean redeliveryDiffers;

    @Column(length = 120)
    private String cancelledBy;
    @Column(length = 1000)
    private String cancelReason;
    private Instant cancelledAt;

    @Column(length = 120)
    private String appliedBy;
    @Column(length = 1000)
    private String applyReason;
    private Instant appliedAt;

    private Instant createdAt;
    private Instant updatedAt;

    @PrePersist
    void onCreate() {
        createdAt = updatedAt = Instant.now();
    }

    @PreUpdate
    void onUpdate() {
        updatedAt = Instant.now();
    }
}
