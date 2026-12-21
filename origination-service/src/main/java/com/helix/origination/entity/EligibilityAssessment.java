package com.helix.origination.entity;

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

import java.time.Instant;
import java.util.Map;

/**
 * One APPEND-ONLY eligibility row (BDB H.1): an evaluation of an application against the
 * ELIGIBILITY_POLICY records (stage EVALUATION), or a named person's override of the SOFT
 * exceptions of one evaluation (stage OVERRIDE, {@code overrideOfId} naming it). Rows are never
 * updated; a later evaluation is a new row.
 */
@Entity
@Table(name = "eligibility_assessments", indexes = {
        @Index(name = "idx_eligibility_ref", columnList = "applicationReference")})
@Getter
@Setter
public class EligibilityAssessment {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    /** EVALUATION or OVERRIDE. */
    @Column(nullable = false, length = 30)
    private String stage;

    @Column(length = 120)
    private String policyKey;

    private Integer policyVersion;

    /** EligibilityEvaluator.Outcome name; OVERRIDE rows carry SOFT_EXCEPTIONS_OVERRIDDEN. */
    @Column(nullable = false, length = 30)
    private String outcome;

    /** {rules: [...], skipped: [...], declineCodes: [...], softExceptions: [...]}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> results;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> inputs;

    @Column(length = 64)
    private String fingerprint;

    @Column(nullable = false, length = 120)
    private String evaluatedBy;

    private Instant evaluatedAt;

    private Long overrideOfId;

    @Column(length = 1000)
    private String overrideReason;
}
