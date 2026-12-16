package com.helix.decision.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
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
import java.util.List;
import java.util.Map;

/**
 * One IMMUTABLE version in a document version chain (R9-G). A chain is identified by
 * {@code chainRef} = {@code DVC-<applicationReference>-<templateKey>}: every regeneration of the
 * same document for the same deal appends the next {@code version} to the same chain, so the
 * documentation history of a deal is an ordered, append-only record rather than a pile of
 * unrelated rows.
 *
 * <p><b>Immutability contract.</b> The content columns — {@code html}, {@code contentSha256},
 * {@code variables}, {@code prepopulatedFields}, {@code clauseOrder}, {@code storedDocumentId} —
 * are written exactly once, when the version is committed, and are NEVER rewritten. A later
 * generation does not edit this row: it writes a new row and stamps the SUPERSEDE POINTER
 * ({@code current=false}, {@code supersededByVersion}, {@code supersededAt}, {@code supersededBy},
 * {@code supersedeReason}) on this one. Nothing is ever deleted, so version 1 stays retrievable —
 * and byte-verifiable against the DMS — for the life of the deal.</p>
 *
 * <p>The bytes themselves live in the governed DMS ({@code stored_document} +
 * {@link com.helix.common.dms.DocumentStore}) under {@code storedDocumentId}; {@code contentSha256}
 * is the digest captured at commit time, which is what makes "unchanged" provable rather than
 * merely asserted.</p>
 *
 * <p>Figures here are DETERMINISTIC: {@code prepopulatedFields} carries each substituted value
 * exactly as the source of record holds it (no rounding, no restatement), which is why the
 * document can be reconciled field-by-field back to origination / risk / the credit decision.</p>
 *
 * <p><b>Authorship.</b> {@code modelDrafted} / {@code draftedByCapability} are content columns too:
 * written once at commit from the producing {@link GeneratedDocument}'s own flag, and {@code null}
 * on a version committed before they existed (PROVENANCE NOT STATED).</p>
 */
@Entity
// Index metadata is DOCUMENTATION only: Flyway owns the schema (ddl-auto: none), so the real
// indexes — including the (chain_ref, version_no) UNIQUE that enforces the append-only ordering —
// are created by V97__r9g_document_versioning.sql. Physical column names throughout, to match it.
@Table(name = "document_versions", indexes = {
        @Index(name = "idx_docver_chain", columnList = "chain_ref"),
        @Index(name = "idx_docver_app", columnList = "application_reference"),
        @Index(name = "idx_docver_current", columnList = "chain_ref,is_current")
})
@Getter
@Setter
public class DocumentVersion {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** {@code DVC-<applicationReference>-<templateKey>} — stable, derived, never parsed back. */
    @Column(nullable = false, length = 140)
    private String chainRef;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    /** Canonical DOC_TEMPLATE_MASTER recordKey (case-normalised at commit). */
    @Column(nullable = false, length = 60)
    private String templateKey;

    /** 1-based, contiguous, ascending within the chain. */
    @Column(name = "version_no", nullable = false)
    private int version;

    @Column(nullable = false, length = 255)
    private String title;

    @Column(nullable = false, length = 20)
    private String format;

    /** Immutable rendered snapshot (also stored as bytes in the DMS). */
    @Lob
    @Column(nullable = false, length = 200000)
    private String html;

    /** SHA-256 of the rendered snapshot bytes (UTF-8), captured once at commit. */
    @Column(nullable = false, length = 64)
    private String contentSha256;

    @Column(nullable = false)
    private int sizeBytes;

    /** The governed DMS row holding the immutable bytes; null only if the DMS write failed. */
    private Long storedDocumentId;

    /** The GeneratedDocument this snapshot was taken from (still editable while DRAFT). */
    private Long sourceDocumentId;

    /** Source document status at snapshot time (DRAFT / CONFIRMED / ISSUED / WITHDRAWN). */
    @Column(nullable = false, length = 16)
    private String sourceStatus;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> clauseOrder;

    /** Render variables as substituted (deterministic figures quoted verbatim). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 16000)
    private Map<String, Object> variables;

    /**
     * The pre-population field ledger: {@code field -> value} exactly as the source of record
     * holds it, so every substituted figure reconciles field-by-field.
     */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 32000)
    private Map<String, Object> prepopulatedFields;

    /** {@code field -> source-of-record path} for the ledger above (provenance, not a figure). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 32000)
    private Map<String, Object> fieldSources;

    /** Human-readable what-changed line vs the previous version ("version 1 — initial"). */
    @Column(length = 1000)
    private String changeSummary;

    /** Pre-populated field keys whose value differs from the previous version. */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> changedFields;

    /** Exactly one row per chain carries {@code true}. Column is {@code is_current} ("current" is SQL). */
    @Column(name = "is_current", nullable = false)
    private boolean current = true;

    private Integer supersededByVersion;
    private Instant supersededAt;

    @Column(length = 120)
    private String supersededBy;

    /**
     * Mandatory when the version being superseded was confirm-LOCKED — the named human's stated
     * reason for overriding a completed sign-off. Null for the ordinary supersede of a DRAFT.
     */
    @Column(length = 600)
    private String supersedeReason;

    /** Who the confirm-lock belonged to when it was overridden (accountability, not a figure). */
    @Column(length = 120)
    private String supersededLockConfirmedBy;

    @Column(length = 120)
    private String generatedBy;

    /**
     * Whether a MODEL authored any of this version's content — the version's OWN authorship record
     * (KNOWN-DEFECTS D7 residue). Read at commit time off the producing artefact's own flag,
     * {@link GeneratedDocument#isModelAuthored()} (a clause row's {@code llmDrafted}, which
     * {@code DocGenService.addClause} stamps only when its polish actually ran), and written once with
     * the content columns, never rewritten: it describes THIS snapshot even after the editable source
     * document has moved on, which is exactly why it is not read off the source at display time.
     *
     * <p>{@code null} on every version committed before decision {@code V99.7.47} added the column.
     * That record was never made, so the honest reading is PROVENANCE NOT STATED — no backfill
     * derives it, because a version does not carry its clause rows and the source document may have
     * gained a polished clause after the commit.</p>
     */
    @Column(name = "model_drafted")
    private Boolean modelDrafted;

    /**
     * The governed capability whose run produced this snapshot ({@code doc-generator}), recorded on
     * both branches of {@link #modelDrafted}; {@code null} on a legacy version, like the flag.
     */
    @Column(name = "drafted_by_capability", length = 60)
    private String draftedByCapability;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant generatedAt;
}
