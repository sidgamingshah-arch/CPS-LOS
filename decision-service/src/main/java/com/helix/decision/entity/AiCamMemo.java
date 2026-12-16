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

/**
 * One request to the AI CAM module to draft the credit memo's NARRATIVE around CPS's figures of record
 * (module step 4). The figures package CPS sent is frozen here verbatim with its hashes; the figure
 * sections CPS renders deterministically from it are frozen beside it. The narrative the module returns
 * is imported as advisory {@link ProposalCommentary} rows (source AICAM), each of which a named person
 * other than the requester must approve before it can reach a credit proposal.
 *
 * <p>Status: DRAFTING (the module run is in progress) then READY (imported), FAILED or CANCELLED;
 * a READY memo becomes SUPERSEDED when a newer one is imported for the same application.</p>
 */
@Entity
@Table(name = "aicam_memos", indexes = {
        @Index(name = "idx_aicam_memos_app", columnList = "applicationReference"),
        @Index(name = "idx_aicam_memos_module_run", columnList = "moduleRunId")
})
@Getter
@Setter
public class AiCamMemo {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false, length = 20)
    private String status = "DRAFTING";

    @Column(nullable = false, length = 120)
    private String requestedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant requestedAt;

    private Instant readyAt;

    @Column(nullable = false, length = 80)
    private String templateKey;

    @Column(nullable = false, length = 64)
    private String moduleCaseId;

    @Column(nullable = false, length = 64)
    private String moduleRunId;

    @Column(length = 64)
    private String moduleCamId;

    @Column(length = 20)
    private String moduleRunStatus;

    @Column(length = 120)
    private String moduleModelIdentity;

    /** The MODULE's own record of whether any imported section was drafted by a model. */
    @Column(nullable = false)
    private boolean modelCalled;

    @Column(nullable = false)
    private boolean advisory = true;

    @Lob
    @Column(nullable = false, length = 400000)
    private String packageJson;

    @Column(nullable = false, length = 64)
    private String packageSha256;

    @Column(nullable = false, length = 64)
    private String figuresSha256;

    @Lob
    @Column(nullable = false, length = 200000)
    private String packageText;

    @Column(nullable = false, length = 64)
    private String packageTextSha256;

    @Lob
    @Column(nullable = false, length = 400000)
    private String figureSections;

    @Lob
    @Column(length = 40000)
    private String sectionPlan;

    private Integer importedCount;
    private Integer renderedByCpsCount;
    private Integer notImportedCount;
    private Integer flaggedTotal;

    @Lob
    @Column(length = 40000)
    private String moduleGaps;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 8000)
    private List<String> warnings;

    @Column(length = 2000)
    private String error;

    @Column(length = 120)
    private String closedBy;

    private Instant closedAt;

    // ---- Theme A (V99.7.80). NULL on a memo requested before this release.

    /** The request type sent to AI CAM (its review_type code), or null when none was known. */
    @Column(length = 40)
    private String requestType;

    /** STATED (a named person chose it) | DERIVED_* (from origination data) | NOT_DERIVABLE. */
    @Column(length = 40)
    private String requestTypeBasis;

    /** etb | ntb as sent, or null when CPS did not know it. */
    @Column(length = 20)
    private String relationship;

    /** The AI CAM industry code sent, or null when the CPS industry had no mapping. */
    @Column(length = 64)
    private String industryCode;

    /** How request type, relationship and industry were derived: the facts read and what each said (JSON). */
    @Lob
    @Column(length = 20000)
    private String derivation;

    private Integer templateVersion;

    /** REQUEST_TYPE | GENERAL_* (AI CAM's own selection basis) | STATED (a template key was named). */
    @Column(length = 40)
    private String templateBasis;

    /** The deal's documents sent to the module case (JSON list), each with its module document id. */
    @Lob
    @Column(length = 40000)
    private String documentsJson;

    /** Whether the run was started with disclosed gaps — false by default (governed). */
    private Boolean proceedWithGaps;

    @Column(length = 120)
    private String gapsAcknowledgedBy;

    @Column(length = 2000)
    private String gapsReason;

    /** The missing-information prompts (JSON): documents the module required, facts written [not provided]. */
    @Lob
    @Column(length = 40000)
    private String missingInformation;
}
