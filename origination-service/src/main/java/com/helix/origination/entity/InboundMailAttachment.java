package com.helix.origination.entity;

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
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;

/**
 * An attachment carried by an {@link InboundMailItem}, held in QUARANTINE.
 *
 * <p>The bytes are kept here and NOT in the governed DMS: putting an unsolicited attachment into
 * the document lane at ingest would make it deal evidence that no human ever chose to admit. The
 * named-human accept gate is what promotes it — at which point a real {@code StoredDocument} and
 * {@link Document} are created exactly as a hand upload would, and {@link #promotedDocumentId} /
 * {@link #promotedStoredDocId} record the promotion so the evidence traces back to the mail it
 * arrived in.
 */
@Entity
@Table(name = "inbound_mail_attachments", indexes = {
        @Index(name = "idx_mail_att_item", columnList = "mailItemId")
})
@Getter
@Setter
public class InboundMailAttachment {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long mailItemId;

    @Column(nullable = false)
    private int ordinal;

    @Column(nullable = false, length = 260)
    private String filename;

    @Column(length = 160)
    private String contentType;

    private Long sizeBytes;

    /** SHA-256 of the quarantined bytes, computed at ingest (matches the DMS hash after promotion). */
    @Column(length = 80)
    private String sha256;

    /** The raw attachment bytes, held in quarantine until a named human promotes them. */
    @Lob
    @Column(name = "content")
    private byte[] content;

    /** The {@code Document} created when a human promoted this attachment. NULL while quarantined. */
    private Long promotedDocumentId;

    /** The governed-DMS {@code StoredDocument} holding the promoted bytes. NULL while quarantined. */
    private Long promotedStoredDocId;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
