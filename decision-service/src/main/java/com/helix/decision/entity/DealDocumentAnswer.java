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
import java.util.Map;

/**
 * One question asked across a deal's documents (E3) and its answer, ADVISORY: DRAFTED (every sentence cited to a
 * document, page and block), PASSAGES_ONLY (no model / capability off / withheld) or ABSTAINED. Changes no figure.
 */
@Entity
@Table(name = "deal_document_answers", indexes = {
        @Index(name = "idx_deal_doc_answer_ref", columnList = "applicationRef")
})
@Getter
@Setter
public class DealDocumentAnswer {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "application_ref", nullable = false, length = 40)
    private String applicationRef;

    @Column(nullable = false, length = 1000)
    private String question;

    @Column(name = "asked_by", nullable = false, length = 120)
    private String askedBy;

    @CreationTimestamp
    @Column(name = "asked_at", updatable = false)
    private Instant askedAt;

    @Column(nullable = false, length = 20)
    private String mode;

    @Column(name = "llm_drafted")
    private boolean llmDrafted;

    private boolean advisory = true;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 60000)
    private Map<String, Object> result;
}
