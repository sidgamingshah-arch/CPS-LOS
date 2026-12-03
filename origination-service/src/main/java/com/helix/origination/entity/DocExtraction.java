package com.helix.origination.entity;

import com.fasterxml.jackson.annotation.JsonIgnore;
import com.fasterxml.jackson.annotation.JsonProperty;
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
import lombok.AccessLevel;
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
 *
 * <p><b>SYNTHETIC extractions (5.3.10).</b> When the document carries no source text, or its text
 * yields no recognisable field, the extractor still records the per-type placeholder keys so the
 * reviewer sees what the document type is expected to hold — but it records them as what they
 * are: placeholders, not readings. Such a row carries model {@link #MODEL_SYNTHETIC}, every field
 * {@code {value, confidence:null, sourcePage:null, sourceLine:null, synthetic:true}}, and
 * {@code overallConfidence} stored as the {@link #CONFIDENCE_ABSENT} sentinel and PUBLISHED as
 * {@code null}. Every governance decision about it (the spread pre-fill refusal, the routing
 * skip) keys on the PERSISTED model through {@link #isSynthetic()}, never on a transient flag, so
 * it holds on every re-read.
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

    /** The model tag of a synthetic placeholder extraction (no source text, or none recognised). */
    public static final String MODEL_SYNTHETIC = "doc-intel-synthetic";
    /** The model tag of a field set the deterministic parser READ from the document's own text. */
    public static final String MODEL_CONTENT_PARSER = "doc-intel-ocr-v1";
    /**
     * The tag every text-less or unparsed extraction carried before 5.3.10: per-deal TEMPLATE
     * values at invented confidences. No new row carries it; rows already on a database are, by
     * construction, the same placeholders, so {@link #isSynthetic()} treats them as synthetic too.
     */
    public static final String MODEL_LEGACY_TEMPLATE = "doc-intel-v1";
    /**
     * {@code overallConfidence} for an extraction nobody scored. The column is a primitive
     * {@code float NOT NULL} (V1 baseline), so absence is encoded outside the {@code [0,1]} domain of
     * a real confidence, exactly as {@code OriginationService.CONFIDENCE_ABSENT} does for a spread
     * cell; it is published as {@code null}, never as a number.
     */
    public static final double CONFIDENCE_ABSENT = -1.0;
    /** {@link #getSourceStatus()}: the document carries no text at all. */
    public static final String SOURCE_NO_TEXT = "NO_SOURCE_TEXT";
    /** {@link #getSourceStatus()}: the document carries text (parsed or not). */
    public static final String SOURCE_TEXT = "TEXT";

    private String classifiedType;
    private String detectedLanguage;     // ISO-ish: en | ar | hi | …
    private String model;                // doc-intel-ocr-v1 | doc-intel-synthetic | <LLM model id>
    /**
     * The stored overall confidence — column {@code overall_confidence} (V1 baseline, {@code float NOT
     * NULL}), {@link #CONFIDENCE_ABSENT} when unscored. The Java field is NOT named
     * {@code overallConfidence} on purpose: the published JSON property of that name is
     * {@link #getOverallConfidence()} (null when unscored or synthetic), and keeping the raw value
     * under its own, wholly ignored property means no Jackson accessor-merging rule can let the
     * sentinel (or the field's ignoral) leak into the published one.
     */
    @Column(name = "overall_confidence")
    @JsonIgnore
    @Getter(AccessLevel.NONE)
    @Setter(AccessLevel.NONE)
    private double storedOverallConfidence;

    @Column(nullable = false, length = 16)
    private String status;               // SUGGESTED | CONFIRMED | REJECTED

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> fields;  // key -> {value, confidence, sourcePage, sourceLine[, synthetic]}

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

    /**
     * What the model boundary observed on the run that produced this extraction (Theme C1–C3,
     * helix-common {@code LlmSafety.toMap()}): injection suspected in the document, the model's answer
     * withheld, an abstention, an egress refusal — plus the platform's own abstentions (fields withheld as
     * ungrounded or conflicting). Shown beside the extraction; never a figure. Null on older rows and on a
     * run with nothing to report.
     */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "prompt_safety", length = 2000)
    private Map<String, Object> promptSafety;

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
     *       timeout, unreachable), or was deliberately NOT made because the document has no source
     *       text (a model drafting from a file name invents too); the deterministic fields were
     *       served instead.</li>
     *   <li>{@code DISABLED} — no external provider configured (provider=none): deterministic path.</li>
     * </ul>
     */
    @Transient
    private String aiStatus;

    /** Short, human-readable reason accompanying {@link #aiStatus} (e.g. "LLM unreachable"); nullable. */
    @Transient
    private String aiNote;

    /**
     * Whether the source DOCUMENT carries text, resolved from that document's persisted row by the
     * service on every read (a document's text is written once, at upload, so this is stable).
     * Not a column; see {@link #getSourceStatus()}.
     */
    @Transient
    @JsonIgnore
    private String resolvedSourceStatus;

    /**
     * True when this row is a synthetic placeholder rather than a reading of the document —
     * DERIVED from the persisted {@link #model}, so it is the same on the extract response, on
     * every history read and on the row {@code spreadFromExtraction} reloads by id.
     */
    @JsonProperty("synthetic")
    public boolean isSynthetic() {
        return MODEL_SYNTHETIC.equals(model) || MODEL_LEGACY_TEMPLATE.equals(model);
    }

    /**
     * {@code NO_SOURCE_TEXT} when the document carries no text, {@code TEXT} when it does — including
     * a text-bearing document whose text yielded no recognisable field, which is synthetic
     * ({@code synthetic: true, sourceStatus: TEXT}). {@code null} only when the source document can
     * no longer be read, which is reported as unknown rather than guessed.
     */
    @JsonProperty("sourceStatus")
    public String getSourceStatus() {
        return resolvedSourceStatus;
    }

    /** Stores the overall confidence; pass {@link #CONFIDENCE_ABSENT} when none is stated. */
    public void setOverallConfidence(double overallConfidence) {
        this.storedOverallConfidence = overallConfidence;
    }

    /** The RAW stored column, sentinel included — for Java callers; never published. */
    @JsonIgnore
    public double storedOverallConfidence() {
        return storedOverallConfidence;
    }

    /**
     * The overall confidence as stated, or {@code null} when none was: the stored sentinel, and every
     * synthetic row — a legacy {@code doc-intel-v1} row stores a number, but it was asserted for
     * per-deal template values nobody read off a document, so it is not published as a measurement.
     */
    @JsonProperty("overallConfidence")
    public Double getOverallConfidence() {
        return storedOverallConfidence < 0 || isSynthetic() ? null : storedOverallConfidence;
    }
}
