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
 * One automated-decision evaluation (BDB H.3): an AUTO_DECISION_POLICY pack version applied to a deal's
 * facts of record, with what it decided (AUTO_DECLINE, the credit decision it created) or why it REFERRED
 * the deal to the human route. Unique per (application, pack, version, inputs fingerprint): evaluating the
 * same facts under the same pack again returns this row (idempotent), never a second decision.
 */
@Entity
@Table(name = "auto_decisions", indexes = {
        @Index(name = "idx_auto_decisions_ref", columnList = "applicationReference")})
@Getter
@Setter
public class AutoDecision {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 120)
    private String packCode;

    @Column(nullable = false)
    private Integer packVersion;

    @Column(length = 80)
    private String schemeCode;

    @Column(nullable = false, length = 30)
    private String mode;

    /** AUTO_DECLINE | REFER. */
    @Column(nullable = false, length = 30)
    private String outcome;

    /** The decline rules that held, comma-separated (null on a REFER). */
    @Column(length = 80)
    private String ruleId;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> reasonCodes;

    @Lob
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    private List<String> referReasons;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> inputs;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> pins;

    @Column(nullable = false, length = 64)
    private String fingerprint;

    private Long decisionId;

    @Column(length = 120)
    private String evaluatedBy;

    @CreationTimestamp
    private Instant createdAt;
}
