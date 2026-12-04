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
 * An advisory company / industry narrative (F3): drafted by a model ONLY from the numbered facts Helix holds (each
 * fenced, every sentence cited, every figure in a fact it cites — else ABSTAINED), or the facts alone when no model is
 * configured. {@code status} DRAFT → CONFIRMED | REJECTED by a named person who did not request it. It never moves a
 * figure, a rating or a status; {@code factsSha256} pins the fact set it was drafted from.
 */
@Entity
@Table(name = "company_intel_narratives", indexes = {
        @Index(name = "idx_ci_narrative_cp", columnList = "counterpartyRef")
})
@Getter
@Setter
public class CompanyIntelNarrative {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String counterpartyRef;

    @Column(length = 80)
    private String sector;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant requestedAt;

    @Column(nullable = false, length = 20)
    private String mode;

    private boolean llmDrafted;

    private boolean advisory = true;

    @Column(nullable = false, length = 20)
    private String status = "DRAFT";

    @Column(length = 64)
    private String factsSha256;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 200000)
    private Map<String, Object> result;

    @Column(length = 120)
    private String reviewedBy;
    private Instant reviewedAt;
    @Column(length = 1000)
    private String reviewNote;
}
