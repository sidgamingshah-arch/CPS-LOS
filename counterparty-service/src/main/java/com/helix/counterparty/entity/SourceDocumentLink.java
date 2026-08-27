package com.helix.counterparty.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;

/**
 * Provenance + linkage row for a document FETCHED FROM a source system.
 *
 * <p>The bytes themselves live in the platform's single governed DMS lane
 * ({@code com.helix.common.dms} — {@code StoredDocument} + the active {@code DocumentStore}
 * backend), reached through {@code DocumentStoreService.store(...)}. There is deliberately NO
 * second document store here: this row only records WHICH stored document came from WHICH source
 * system (vendor, source reference, payload version, retrieved-at, simulated-mode marker) and
 * which counterparty it is linked to, so the DMS row stays the one copy of the bytes and the
 * provenance stays queryable next to the obligor.</p>
 *
 * <p>A fetched document is EVIDENCE: it moves no figure and satisfies no gate on its own.</p>
 */
@Entity
@Table(name = "source_document_links", indexes = {
        @Index(name = "idx_srcdoc_cp", columnList = "counterpartyId")
})
@Getter
@Setter
public class SourceDocumentLink {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 40)
    private String counterpartyReference;

    /** The helix-common {@code stored_document.id} holding the bytes — the single DMS copy. */
    @Column(nullable = false)
    private Long storedDocumentId;

    /** CERTIFICATE_OF_INCORPORATION | GST_RETURN | BUREAU_REPORT | … (the source's document kind). */
    @Column(nullable = false, length = 60)
    private String docType;

    @Column(nullable = false, length = 260)
    private String filename;

    @Column(length = 160)
    private String contentType;

    @Column(name = "size_bytes", nullable = false)
    private long sizeBytes;

    /** Content SHA-256 as computed by the DMS — the integrity link between this row and the bytes. */
    @Column(length = 64)
    private String sha256;

    /** Always true — a fetched document is evidence, never a decision or a figure. */
    @Column(nullable = false)
    private boolean advisory = true;

    // ---- provenance ----
    @Column(nullable = false, length = 40)
    private String sourceSystem;

    @Column(length = 80)
    private String sourceVendor;

    @Column(length = 120)
    private String sourceReference;

    @Column(length = 40)
    private String payloadVersion;

    private Instant retrievedAt;

    /** True when the feed ran in SIMULATED mode (no vendor configured ⇒ no external egress). */
    @Column(nullable = false)
    private boolean simulated;

    @Column(length = 120)
    private String ingestedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
