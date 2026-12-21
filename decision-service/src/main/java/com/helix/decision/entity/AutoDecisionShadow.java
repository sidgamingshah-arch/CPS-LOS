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
 * A SHADOW-mode record (BDB H.3): what the automated policy WOULD have decided on a deal that was routed to
 * people as usual. It decides nothing and moves nothing; it is the evidence a bank compares against the human
 * outcome before it lets a policy act. Append-only.
 */
@Entity
@Table(name = "auto_decision_shadows", indexes = {
        @Index(name = "idx_auto_shadows_ref", columnList = "applicationReference")})
@Getter
@Setter
public class AutoDecisionShadow {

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

    /** AUTO_DECLINE | AUTO_APPROVE | REFER. */
    @Column(nullable = false, length = 30)
    private String wouldBeOutcome;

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

    private Long routedDecisionId;

    @CreationTimestamp
    private Instant createdAt;
}
