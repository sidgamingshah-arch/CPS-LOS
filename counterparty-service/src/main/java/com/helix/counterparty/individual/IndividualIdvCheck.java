package com.helix.counterparty.individual;

import com.helix.common.util.EncryptedStringConverter;
import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.time.LocalDate;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * One ID&amp;V check of a person (Theme P), appended — never deleted. A MANUAL check rests on a document in this
 * service's DMS; an ONLINE check pins the external-data hub's record id, call uid, evidence hash and masked subject,
 * and the declared facts the registry stated. Every check pins the identity fingerprint it was taken on. A named
 * person other than its recorder / requester decides a PENDING_REVIEW check (VERIFIED / REJECTED) once.
 */
@Entity
@Table(name = "individual_idv_checks")
@Getter
@Setter
public class IndividualIdvCheck {

    public static final String MANUAL = "MANUAL";
    public static final String ONLINE = "ONLINE";

    public static final String PENDING_REVIEW = "PENDING_REVIEW";
    public static final String VERIFIED = "VERIFIED";
    public static final String REJECTED = "REJECTED";
    public static final String NO_MATCH = "NO_MATCH";
    public static final String NOT_PERFORMED = "NOT_PERFORMED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "individual_id", nullable = false)
    private Long individualId;

    @Column(name = "individual_ref", nullable = false, length = 40)
    private String individualRef;

    @Column(nullable = false, length = 20)
    private String method;

    @Column(nullable = false, length = 30)
    private String status;

    @Column(name = "identity_fingerprint", length = 64)
    private String identityFingerprint;

    @Column(name = "document_id")
    private Long documentId;

    @Column(name = "document_kind", length = 60)
    private String documentKind;

    @Column(name = "document_sha256", length = 64)
    private String documentSha256;

    @Column(name = "counterparty_id")
    private Long counterpartyId;

    @Column(name = "counterparty_ref", length = 60)
    private String counterpartyRef;

    @Column(length = 60)
    private String domain;

    @Column(name = "provider_code", length = 120)
    private String providerCode;

    @Column(name = "hub_record_id")
    private Long hubRecordId;

    @Column(name = "call_uid", length = 80)
    private String callUid;

    @Column(name = "evidence_sha256", length = 64)
    private String evidenceSha256;

    @Column(name = "subject_masked", length = 120)
    private String subjectMasked;

    @Column(name = "match_result", length = 60)
    private String matchResult;

    @Column(name = "expiry_mismatch")
    private Boolean expiryMismatch;

    /** The declared facts the registry stated (the hub record's typed facts), as landed. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> facts = new LinkedHashMap<>();

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "recorded_by", nullable = false, length = 120)
    private String recordedBy;

    @Column(name = "recorded_at", nullable = false)
    private Instant recordedAt;

    @Column(name = "decided_by", length = 120)
    private String decidedBy;

    @Column(name = "decided_at")
    private Instant decidedAt;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "decision_reason", length = 4000)
    private String decisionReason;

    @Column(name = "valid_until")
    private LocalDate validUntil;
}
