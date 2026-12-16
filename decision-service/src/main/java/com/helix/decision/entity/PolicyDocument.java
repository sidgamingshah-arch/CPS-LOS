package com.helix.decision.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/**
 * One VERSION of a bank policy or regulatory circular in the policy library (F1). A document line is its
 * {@code libraryKey} (the issuer's number, normalised); each upload is a new version, never an edit.
 *
 * <p>Lifecycle: {@code PENDING_APPROVAL} (uploaded by a person holding policy-library-govern) → {@code PUBLISHED}
 * (approved by a DIFFERENT such person) or {@code REJECTED}. Publishing a version marks every earlier published
 * version of the same line — and of each line it declares it supersedes — {@code SUPERSEDED}: kept, readable, and in
 * force only up to the day before the successor takes effect. A question is answered only from documents that were
 * published and are in force on the as-of date.</p>
 */
@Entity
@Table(name = "policy_library_documents", indexes = {
        @Index(name = "idx_policy_doc_key", columnList = "libraryKey"),
        @Index(name = "idx_policy_doc_status", columnList = "status")
})
@Getter
@Setter
public class PolicyDocument {

    public static final String PENDING = "PENDING_APPROVAL";
    public static final String PUBLISHED = "PUBLISHED";
    public static final String SUPERSEDED = "SUPERSEDED";
    public static final String REJECTED = "REJECTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 80)
    private String libraryKey;

    @Column(nullable = false)
    private Integer versionNo;

    @Column(nullable = false, length = 300)
    private String title;

    /** POLICY | CIRCULAR | MASTER_DIRECTION | GUIDELINE. */
    @Column(nullable = false, length = 24)
    private String docType;

    @Column(length = 160)
    private String issuer;

    @Column(length = 120)
    private String documentNumber;

    @Column(nullable = false)
    private LocalDate effectiveFrom;

    private LocalDate effectiveTo;

    /** Other library lines this document supersedes (besides its own earlier versions). */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> supersedesKeys = new ArrayList<>();

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> applicabilityTags = new ArrayList<>();

    /** AI CAM testable policy-item codes this document governs (declared by the uploader; shown on the link view). */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> policyItemCodes = new ArrayList<>();

    @Column(nullable = false, length = 24)
    private String status;

    private Long storedDocumentId;

    @Column(length = 260)
    private String filename;

    @Column(length = 160)
    private String contentType;

    @Column(length = 64)
    private String sha256;

    private Long sizeBytes;

    private Integer pageCount;

    @Column(length = 24)
    private String textMethod;

    @Column(length = 400)
    private String textNote;

    private Integer passageCount;

    /** Instruction-like text was found in a passage (C1 scan); the passage is fenced when sent to a model. */
    private boolean injectionSuspected;

    @Column(length = 500)
    private String changeNote;

    @Column(nullable = false, length = 120)
    private String uploadedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant uploadedAt;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 500)
    private String decisionReason;

    private Long supersededById;

    private Instant supersededAt;
}
