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
import jakarta.persistence.Transient;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * A document generated from a DOC_TEMPLATE_MASTER template (PRD doc generation +
 * clause add/remove). Each {@link com.helix.decision.entity.GeneratedDocument} is a
 * <b>draft suggestion</b> until a human confirms it — and even then it's review
 * accountability, never auto-issued. Generation itself calls no model; only an added clause
 * can carry model-polished text (see {@link #isModelAuthored()}). Clauses can be
 * added/removed/edited; each clause carries its source (TNC_MASTER record key or
 * "template" / "edited").
 *
 * <p>Withdrawal is the one transition that unwinds the confirm-lock; see
 * {@link com.helix.decision.service.DocGenService#withdraw} for who may perform it.</p>
 */
@Entity
@Table(name = "generated_documents", indexes = {
        @Index(name = "idx_gendoc_app", columnList = "applicationReference"),
        @Index(name = "idx_gendoc_status", columnList = "status")
})
@Getter
@Setter
public class GeneratedDocument {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String templateKey;          // DOC_TEMPLATE_MASTER recordKey, e.g. FACILITY_AGREEMENT

    @Column(nullable = false, length = 20)
    private String format;               // DOCX | PDF | HTML

    @Column(nullable = false)
    private String title;

    @Lob
    @Column(nullable = false, length = 64000)
    private String html;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> clauseOrder;    // ordered clause refs

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 16000)
    private Map<String, Object> clauses; // clauseRef -> { title, text, source, addedBy?, editedBy? }

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> variables; // borrower, amount, currency, etc.

    @Column(nullable = false, length = 16)
    private String status;               // DRAFT | CONFIRMED | ISSUED | WITHDRAWN

    @Column(nullable = false)
    private boolean advisory;

    private String generatedBy;
    private String confirmedBy;
    private Instant confirmedAt;
    private String confirmComment;

    /**
     * Who withdrew the document, when, and why. Withdrawing a CONFIRMED / ISSUED document unwinds a
     * completed two-human sign-off, so the withdrawer is recorded on the row itself alongside the
     * generator and the confirmer whose act was unwound — the full round trip is readable from the
     * document without reconstructing it from the audit trail. All three stay NULL on a document
     * that was never withdrawn: an absent withdrawal must not read as a withdrawal by nobody.
     */
    private String withdrawnBy;
    private Instant withdrawnAt;

    @Column(length = 500)
    private String withdrawReason;

    /**
     * Theme O (week 4): the languages of a BILINGUAL document, the shipped language first ({@code ["en","ar"]});
     * empty on an English document (the list converter reads a NULL column as empty), so its JSON gains no key. Set only by {@code DocGenService.generateInternal} when an
     * ACTIVE {@code DOCUMENT_LANGUAGE} record lists the template and every clause has text in the second language.
     */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 255)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_EMPTY)
    private List<String> languages;

    /**
     * Theme O: why a document that could have been bilingual is English only (the language and the clauses that lack
     * ACTIVE text in it); NULL otherwise.
     */
    @Column(length = 500)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String languageNote;

    /**
     * U2 lane e: the fingerprint of the charges a document naming the {@code charges_schedule} clause was generated on
     * ({@code ChargesService.documentFingerprint}); its confirm refuses 409 {@code CHARGES_MOVED} when the charges now
     * differ. NULL on every document that does not weave the charges (every one before decision V99.8.441), so its JSON
     * gains no key.
     */
    @Column(name = "charges_fingerprint", length = 64)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String chargesFingerprint;

    /**
     * Whether any clause body in this document was authored by a MODEL on the run that produced it.
     *
     * <p>Derived, not stored: {@code DocGenService.addClause} stamps {@code llmDrafted=true} on a
     * clause row only when the advisory polish actually ran and returned usable text — the same
     * observation its {@code audit.advisory(llmDrafted, ..)} stamp follows. Generation itself calls
     * no model, so a document whose clauses all come from the template/TNC masters answers
     * {@code false} on every configuration. The renderers (persisted HTML footer, print/PDF chips)
     * read THIS rather than {@code advisory}, which is {@code true} on every generated document and
     * therefore says nothing about model involvement.</p>
     */
    @Transient
    public boolean isModelAuthored() {
        if (clauses == null || clauses.isEmpty()) return false;
        for (Object row : clauses.values()) {
            if (row instanceof Map<?, ?> m && Boolean.TRUE.equals(m.get("llmDrafted"))) return true;
        }
        return false;
    }

    @CreationTimestamp
    @Column(updatable = false)
    private Instant generatedAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
