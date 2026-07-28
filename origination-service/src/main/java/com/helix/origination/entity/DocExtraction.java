package com.helix.origination.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import jakarta.persistence.Transient;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * A GenAI document-intelligence extraction over an uploaded {@link Document} (PRD
 * multilingual extraction). The extraction is an <b>AI suggestion</b>: it carries
 * per-field confidence and source provenance, starts in SUGGESTED, and must be
 * human-confirmed. Confirmation records review accountability but is deliberately
 * <b>not</b> wired into the deterministic figure path — spreads remain human-entered
 * with cell-level provenance, so AI never produces a credit-consequential figure.
 */
@Entity
@Table(name = "doc_extractions", indexes = {
        @Index(name = "idx_extract_doc", columnList = "documentId"),
        @Index(name = "idx_extract_app", columnList = "applicationReference")
})
@Getter
@Setter
public class DocExtraction {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long documentId;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    private String classifiedType;
    private String detectedLanguage;     // ISO-ish: en | ar | hi | …
    private String model;                // doc-intel-v1
    private double overallConfidence;

    @Column(nullable = false, length = 16)
    private String status;               // SUGGESTED | CONFIRMED | REJECTED

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> fields;  // key -> {value, confidence, sourcePage}

    private String reviewedBy;
    private Instant reviewedAt;
    private String reviewNote;

    /**
     * Where a CONFIRMED extraction was routed as an advisory prefill/suggestion (SPREAD_DRAFT |
     * PROFILE_PREFILL | FACILITY_DRAFT | COLLATERAL_EXTRACTION | NONE) and an optional reference to
     * the created advisory artefact. Both nullable; set once by {@code routeAfterConfirm} so routing
     * is idempotent (a re-run is a no-op) and the trail records where the suggestion landed. Routing
     * never writes a figure of record — the target is an advisory suggestion behind its own human gate.
     */
    @Column(name = "routed_target", length = 30)
    private String routedTarget;

    @Column(name = "routed_ref", length = 120)
    private String routedRef;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    /**
     * Advisory, per-run signal on the AI-enhancement layer of THIS extract call — NOT persisted
     * ({@code @Transient}) and therefore backward-compatible (null on historical reads / older DBs).
     * The deterministic parser is always authoritative and always runs; this only tells the UI whether
     * the optional LLM enhancement was applied, unavailable, or off:
     * <ul>
     *   <li>{@code APPLIED} — the configured LLM returned usable text and drafted the fields.</li>
     *   <li>{@code UNAVAILABLE} — a provider IS configured but the call failed (e.g. TLS not trusted,
     *       timeout, unreachable); the deterministic fields were served instead.</li>
     *   <li>{@code DISABLED} — no external provider configured (provider=none): deterministic path.</li>
     * </ul>
     */
    @Transient
    private String aiStatus;

    /** Short, human-readable reason accompanying {@link #aiStatus} (e.g. "LLM unreachable"); nullable. */
    @Transient
    private String aiNote;
}
