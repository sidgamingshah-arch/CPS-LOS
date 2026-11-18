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
    /**
     * The quarantined attachment bytes.
     *
     * <p><b>No {@code @Lob}.</b> Hibernate maps {@code @Lob byte[]} to a JDBC BLOB and reads it
     * back with {@code ResultSet.getBlob()}, which the SQLite JDBC driver does not implement — so
     * every read of this row failed with "Could not extract column [2] from JDBC ResultSet [not
     * implemented by SQLite JDBC driver]" and the accept gate 500ed. A plain {@code byte[]} maps to
     * the same {@code blob} column the migration declares and is read with {@code getBytes()},
     * which the driver does implement. The {@code @Lob}s elsewhere in this codebase are all on
     * {@code String} fields (CLOB, read with {@code getString()}), which is why none of them trip
     * this.</p>
     *
     * <p>Note the house precedent this deliberately does not follow: the DMS keeps document content
     * OUT of the row entirely ({@code StoredDocument} holds metadata and the bytes live in the
     * document store). That is the better long-term shape here too, and worth taking when the
     * quarantine buffer grows past small attachments — but it is a bigger change than this seam
     * needs, and the bytes must survive until the named human either promotes them into the DMS or
     * discards them.</p>
     */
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
