package com.helix.counterparty.entity;

import com.helix.common.util.EncryptedStringConverter;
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

import java.time.Instant;

/**
 * One borrower-profile field AUTO-POPULATED from an external source system (corporate registry /
 * GST-tax registration / credit bureau), carrying its own PER-FIELD provenance: which source
 * system, which vendor, the vendor's source reference (the ingest idempotency key), the payload
 * version and the retrieved-at instant.
 *
 * <p><b>Governance — this is the whole point of the entity.</b> An ingested value is ADVISORY
 * ({@code advisory = true}, {@code status = PENDING}) and is <b>not</b> the profile value. It sits
 * here, beside the authoritative {@link Counterparty} column, until a NAMED HUMAN accepts it; only
 * that accept writes the profile field, and only then can the value count toward the
 * BORROWER_PROFILE_POLICY completeness gate that precedes CDD sign-off. A PENDING row therefore
 * cannot satisfy the KYC gate, and an ingest leaves the counterparty row byte-identical.</p>
 *
 * <p>{@link #priorValue} snapshots what the authoritative profile held at the moment of accept, so
 * the trail shows exactly what a source feed replaced.</p>
 */
@Entity
@Table(name = "sourced_profile_fields", indexes = {
        @Index(name = "idx_srcfield_cp", columnList = "counterpartyId,status")
})
@Getter
@Setter
public class SourcedProfileField {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 40)
    private String counterpartyReference;

    /** The EXACT borrower-profile field name (matches BorrowerProfileData / the policy field keys). */
    @Column(nullable = false, length = 60)
    private String fieldKey;

    /**
     * The value the source rendered, in string form (coerced to the profile column's type on
     * accept). Ingested free text that can carry contact PII (phone / email / place of
     * incorporation); never used in a query, dedup, join or ordering — encrypted at rest. Clipped to
     * 1000 plaintext chars (the widest whitelisted profile column) so the Base64 ciphertext fits the
     * declared width.
     */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 2000)
    private String suggestedValue;

    /** What the authoritative profile held when the human accepted (null before accept). Same PII class. */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 2000)
    private String priorValue;

    /** Short human-readable note naming the source attribute this value came from. */
    @Column(length = 400)
    private String evidence;

    /** PENDING | ACCEPTED | REJECTED | SUPERSEDED. Only ACCEPTED has ever touched the profile. */
    @Column(nullable = false, length = 16)
    private String status;

    /** Always true — a sourced field is advisory input, never an authoritative write on its own. */
    @Column(nullable = false)
    private boolean advisory = true;

    // ---- per-field provenance ----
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
    private String suggestedBy;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    /**
     * Reviewer remark free text; never queried — encrypted at rest. Clipped to 1000 plaintext
     * chars by the writing service; the column is double that so the Base64 ciphertext fits.
     */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 2000)
    private String reviewNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
