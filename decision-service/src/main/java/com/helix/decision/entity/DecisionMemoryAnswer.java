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
 * One question asked of the decision memory, or one analytics narrative requested over it (F2), and what it was
 * given — kept for the trail. ADVISORY: an answer changes no decision, figure, status or permission. {@code kind}
 * QUESTION | ANALYTICS_NARRATIVE; {@code mode} DRAFTED · PASSAGES_ONLY (no model / capability off / withheld) ·
 * ABSTAINED; {@code scope} the reader's scope (BANK_WIDE | OWN_BOOK) the retrieval ran under.
 */
@Entity
@Table(name = "decision_memory_answers", indexes = {
        @Index(name = "idx_dm_answer_actor", columnList = "askedBy")
})
@Getter
@Setter
public class DecisionMemoryAnswer {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 20)
    private String kind;

    @Column(nullable = false, length = 1000)
    private String question;

    @Column(nullable = false, length = 120)
    private String askedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant askedAt;

    @Column(nullable = false, length = 20)
    private String scope;

    @Column(nullable = false, length = 20)
    private String mode;

    private boolean llmDrafted;

    private boolean advisory = true;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 200000)
    private Map<String, Object> result;
}
