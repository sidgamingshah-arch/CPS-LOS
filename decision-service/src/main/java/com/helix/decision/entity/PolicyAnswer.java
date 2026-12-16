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
import java.time.LocalDate;
import java.util.Map;

/**
 * One question asked of the policy library and what it was given (F1), kept for the trail. ADVISORY: an answer
 * changes no rule pack, figure, status or permission. {@code mode}: DRAFTED (a model drafted it and every sentence
 * cites a retrieved passage) · PASSAGES_ONLY (the ranked passages with their citations, no prose: no model
 * configured, the capability off, or the model's answer withheld) · ABSTAINED (nothing in force answers it, or the
 * draft did not cite what it said). {@code result} holds the whole answer as shown.
 */
@Entity
@Table(name = "policy_library_answers", indexes = {
        @Index(name = "idx_policy_answer_actor", columnList = "askedBy")
})
@Getter
@Setter
public class PolicyAnswer {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 1000)
    private String question;

    @Column(nullable = false, length = 120)
    private String askedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant askedAt;

    @Column(nullable = false)
    private LocalDate asOf;

    @Column(nullable = false, length = 20)
    private String mode;

    private boolean llmDrafted;

    private boolean advisory = true;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 60000)
    private Map<String, Object> result;
}
