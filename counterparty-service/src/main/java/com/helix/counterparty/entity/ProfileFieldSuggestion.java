package com.helix.counterparty.entity;

import com.helix.common.util.JsonAttributeConverters;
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
import java.util.Map;

/**
 * An ADVISORY borrower-profile prefill suggestion, routed here from origination's confirmed
 * document-intelligence extraction of a KYC / constitution / UBO / banking / bureau document.
 * It carries the parsed {@code fieldKey -> {value, confidence, sourceLine}} cells keyed by the
 * EXACT borrower-profile field name so the profile tab can pre-fill directly.
 *
 * <p><b>Governance:</b> this is a SUGGESTION, not a write. It is stamped {@code advisory = true}
 * and audited as a SYSTEM event on creation — {@code ProfileSuggestionService} stamps
 * {@code audit.engine("PROFILE_PREFILL_SUGGESTED", …)} with the governed capability on the detail,
 * because counterparty-service injects no {@code LlmClient} on this path and therefore cannot call
 * a model under ANY configuration: the fields arrive already extracted and are only re-keyed onto
 * borrower-profile field names. This javadoc previously said "audited as an AI event", on the very
 * entity the API returns — the same false attribution as an {@code audit.ai} stamp on a no-model
 * run, in the place a reader of the contract would take it as authoritative. It does NOT mutate
 * the {@link Counterparty} profile —
 * the authoritative profile write stays the counterparty's own audited human submit
 * ({@code PUT /profile}). A human reviews the suggestion, edits, and applies it via that gate;
 * this record is then dismissed. Nothing here is a credit figure.</p>
 */
@Entity
@Table(name = "profile_field_suggestions", indexes = {
        @Index(name = "idx_profsug_cp", columnList = "counterpartyReference,status")
})
@Getter
@Setter
public class ProfileFieldSuggestion {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String counterpartyReference;

    /** The document type / capability that produced the suggestion (KYC_ID | MOA_AOA | BUREAU_REPORT | …). */
    @Column(length = 40)
    private String sourceType;

    /** A back-reference to the origin (e.g. the deal ref + extraction id). Free-text, provenance only. */
    @Column(length = 120)
    private String sourceRef;

    @Column(nullable = false, length = 16)
    private String status;               // PENDING | APPLIED | DISMISSED

    /** Always true — a suggestion is advisory and never an authoritative write. */
    @Column(nullable = false)
    private boolean advisory = true;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> fields;  // profileFieldKey -> {value, confidence, sourceLine}

    private String suggestedBy;
    private String reviewedBy;
    private Instant reviewedAt;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
