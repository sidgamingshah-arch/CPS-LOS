package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

/**
 * One citable passage of a decision-memory entry (F2): the text of ONE row of record, quoted verbatim — a decision's
 * rationale or dissent, one condition, one deviation, one covenant, one section of the credit proposal VERSION of
 * record, one memo narrative of record, an amendment's or a closure's reason. {@code label} and {@code citationPath}
 * name the row (and the proposal version) a reader follows the citation back to.
 */
@Entity
@Table(name = "decision_memory_passages", indexes = {
        @Index(name = "idx_dm_passage_entry", columnList = "entryId")
})
@Getter
@Setter
public class DecisionMemoryPassage {

    public static final String RATIONALE = "DECISION_RATIONALE";
    public static final String DISSENT = "DISSENT";
    public static final String VOTE_RATIONALE = "VOTE_RATIONALE";
    public static final String CONDITION = "CONDITION";
    public static final String CONDITION_PRECEDENT = "CONDITION_PRECEDENT";
    public static final String DEVIATION = "DEVIATION";
    public static final String CAD_DEVIATION = "CAD_DEVIATION";
    public static final String COVENANT = "COVENANT";
    public static final String PROPOSAL_SECTION = "PROPOSAL_SECTION";
    public static final String NARRATIVE = "MEMO_NARRATIVE";
    public static final String AMENDMENT_REASON = "AMENDMENT_REASON";
    public static final String CLOSURE_REASON = "CLOSURE_REASON";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long entryId;

    @Column(nullable = false)
    private Integer ordinal;

    @Column(nullable = false, length = 30)
    private String sourceType;

    private Long sourceId;

    @Column(nullable = false, length = 300)
    private String label;

    @Column(length = 300)
    private String citationPath;

    private Integer proposalVersion;

    @Lob
    @Column(nullable = false, length = 8000)
    private String text;
}
