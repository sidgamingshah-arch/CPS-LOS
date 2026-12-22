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

import java.time.Instant;
import java.util.List;

/**
 * Theme T: the local projection of ONE Sharia scholar's opinion the workflow engine accepted on the SHARIA_REVIEW stage
 * (decision V99.8.250). The engine's round is the vote of record; this row is written only after the engine accepted the
 * vote, as committee votes are projected. {@code outcome} is APPROVE / REJECT; {@code engineOutcome} what the engine
 * holds (REJECT is recorded there as DECLINE). Append-only; one opinion per scholar per round.
 */
@Entity
@Table(name = "sharia_opinions", indexes = {
        @Index(name = "ux_sharia_opinions_voter", columnList = "reviewId, voter", unique = true),
        @Index(name = "idx_sharia_opinions_ref", columnList = "applicationReference")})
@Getter
@Setter
public class ShariaOpinion {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long reviewId;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 120)
    private String voter;

    @Column(nullable = false, length = 20)
    private String outcome;

    @Column(nullable = false, length = 20)
    private String engineOutcome;

    @Column(nullable = false, length = 4000)
    private String rationale;

    @Lob
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> conditions;

    private Long engineApprovalId;

    private Instant castAt;
}
