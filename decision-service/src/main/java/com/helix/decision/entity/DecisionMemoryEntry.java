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
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * One entry of the decision memory (F2): a past credit decision (sanction, decline, referral — a renewal when the deal
 * renews a prior one), a decided facility amendment, or a relationship closure. An INDEX row, derived — every value is
 * copied from decision-service's own rows of record or quoted from the owning service's read at {@link #indexedAt},
 * and {@link #fingerprint} says when it must be rebuilt. Nothing of record lives here: deleting the table loses only
 * the index, which the next search rebuilds.
 *
 * <p>{@code relatedKeys} holds the normalised related-entity keys (group, promoters / UBOs, guarantors, collateral) the
 * related-entity discovery matches on; {@code enrichment} names each upstream read and whether it answered, so an
 * entry indexed while a service was down says so and is rebuilt on the next refresh.</p>
 */
@Entity
@Table(name = "decision_memory_entries", indexes = {
        @Index(name = "idx_dm_entry_key", columnList = "entryKey", unique = true),
        @Index(name = "idx_dm_entry_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_dm_entry_app", columnList = "applicationReference")
})
@Getter
@Setter
public class DecisionMemoryEntry {

    public static final String KIND_DECISION = "DECISION";
    public static final String KIND_AMENDMENT = "AMENDMENT";
    public static final String KIND_CLOSURE = "CLOSURE";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 80)
    private String entryKey;

    @Column(nullable = false, length = 20)
    private String kind;

    private Long decisionId;
    private Long amendmentId;

    @Column(length = 40)
    private String applicationReference;
    @Column(length = 60)
    private String counterpartyRef;
    @Column(length = 300)
    private String counterpartyName;
    private Long counterpartyId;
    private Long groupId;
    @Column(length = 60)
    private String groupRef;
    @Column(length = 300)
    private String groupName;

    @Column(length = 20)
    private String jurisdiction;
    @Column(length = 40)
    private String segment;
    @Column(length = 80)
    private String sector;
    @Column(length = 80)
    private String facilityType;
    @Column(length = 10)
    private String finalGrade;
    @Column(length = 40)
    private String authority;
    @Column(length = 30)
    private String outcome;
    @Column(length = 20)
    private String requestType;
    @Column(length = 200)
    private String requestTypeBasis;
    @Column(length = 40)
    private String decisionMode;

    private Double amount;
    @Column(length = 8)
    private String currency;
    @Column(length = 200)
    private String amountBasis;

    @Column(length = 120)
    private String routedBy;
    @Column(length = 120)
    private String decidedBy;
    private Instant decidedAt;
    private Instant routedAt;

    private Long proposalId;
    private Integer proposalVersion;
    private Instant proposalGeneratedAt;
    @Column(length = 120)
    private String proposalSignedOffBy;
    private Instant firstProposalAt;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> voters = new ArrayList<>();

    private int conditionCount;
    private int deviationCount;
    private int covenantCount;
    private int narrativeCount;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 20000)
    private Map<String, Object> relatedKeys;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 20000)
    private Map<String, Object> facets;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> enrichment;

    private boolean enrichmentComplete;

    @Column(nullable = false, length = 64)
    private String fingerprint;

    private Instant indexedAt;
}
