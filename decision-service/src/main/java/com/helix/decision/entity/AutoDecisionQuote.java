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
 * BDB week 3, lane b (H.7) — one indicative quote of the automated decision lane: what the policy in force would say on
 * figures a person ENTERED, before any deal exists. Append-only; never a decision. {@code reference} is
 * {@code "ADQ-" + id}, set in the insert's own transaction from the persisted id.
 */
@Entity
@Table(name = "auto_decision_quotes", indexes = {
        @Index(name = "idx_auto_quote_quoted_by", columnList = "quotedBy")})
@Getter
@Setter
public class AutoDecisionQuote {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 40)
    private String reference;

    @Column(nullable = false, length = 120)
    private String quotedBy;

    @Column(nullable = false, length = 40)
    private String jurisdiction;

    @Column(length = 80)
    private String schemeCode;

    /** INDICATIVE_APPROVE | INDICATIVE_DECLINE | REFER. */
    @Column(nullable = false, length = 30)
    private String outcome;

    @Column(length = 120)
    private String packCode;

    private Integer packVersion;

    @Column(length = 30)
    private String packMode;

    @Column(nullable = false, length = 64)
    private String fingerprint;

    @Column(length = 60)
    private String subjectRef;

    /** The figures as entered (every one labelled ENTERED). */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> inputs;

    /** The pack and eligibility pins the quote was formed under. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> pins;

    /** Rule results, evidence still to be shown, conditions, reasons, customer texts. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> result;

    @CreationTimestamp
    private Instant createdAt;
}
