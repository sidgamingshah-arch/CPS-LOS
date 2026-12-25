package com.helix.counterparty.individual;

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
import java.util.Map;

/**
 * One consumer-bureau report on a person, asked on ONE counterparty (U4 lane e), appended — never edited or deleted.
 * It pins the hub record, call and evidence it was attributed to, the identity fingerprint it was taken on, the consent
 * record (key + version) it was asked under and the masked subject the hub's call log holds (never the clear ID), and
 * copies the record's facts (read only through the individuals bureau door). One row per hub call ({@code call_uid}
 * unique).
 */
@Entity
@Table(name = "individual_bureau_checks")
@Getter
@Setter
public class IndividualBureauCheck {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "individual_id", nullable = false)
    private Long individualId;

    @Column(name = "individual_ref", nullable = false, length = 40)
    private String individualRef;

    @Column(name = "counterparty_id", nullable = false)
    private Long counterpartyId;

    @Column(name = "counterparty_ref", nullable = false, length = 40)
    private String counterpartyRef;

    @Column(name = "policy_version")
    private Integer policyVersion;

    @Column(name = "id_type", length = 40)
    private String idType;

    @Column(nullable = false, length = 60)
    private String domain;

    @Column(name = "provider_code", length = 80)
    private String providerCode;

    @Column(name = "hub_record_id", nullable = false)
    private Long hubRecordId;

    @Column(name = "call_uid", nullable = false, length = 80)
    private String callUid;

    @Column(name = "evidence_sha256", length = 64)
    private String evidenceSha256;

    @Column(name = "evidence_stored_doc_id")
    private Long evidenceStoredDocId;

    @Column(name = "as_of")
    private java.time.LocalDate asOf;

    @Column(name = "subject_masked", length = 120)
    private String subjectMasked;

    /** NULL once G3 anonymises the row. */
    @Column(name = "identity_fingerprint", length = 64)
    private String identityFingerprint;

    @Column(name = "consent_key", length = 120)
    private String consentKey;

    @Column(name = "consent_version")
    private Integer consentVersion;

    @Column(name = "result_status", nullable = false, length = 20)
    private String resultStatus;

    /** The landed record's facts, copied; {@code {}} once G3 anonymises the row. Sized as the hub record's data. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 60000)
    private Map<String, Object> facts;

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "recorded_at", nullable = false)
    private Instant recordedAt;
}
