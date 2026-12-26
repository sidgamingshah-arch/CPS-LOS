package com.helix.counterparty.individual;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * One screening of a person on ONE counterparty (Theme P, week 4), appended — never edited or deleted. It pins the
 * external-data hub record, call and evidence it was attributed to, the identity fingerprint it was taken on and the
 * masked subject the hub's call log holds (never the clear name). The person's screening state is derived at read
 * time from the latest row and the hits that landed from its record.
 */
@Entity
@Table(name = "individual_screenings")
@Getter
@Setter
public class IndividualScreening {

    /** A record this call landed. */
    public static final String LANDED = "LANDED";
    /** The provider repeated the person's own current record on this counterparty: a fresh screening date, no new hits. */
    public static final String REPEATED_CURRENT = "REPEATED_CURRENT";
    /**
     * The provider repeated the CURRENT record of (counterparty, domain) that no person's screening pins, landed on this
     * person's masked subject by an earlier screening that was then refused (e.g. STALE): attributed to this screening,
     * its hits as they stand (review d-correctness-3).
     */
    public static final String ADOPTED_CURRENT = "ADOPTED_CURRENT";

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

    @Column(nullable = false, length = 60)
    private String domain;

    @Column(name = "provider_code", length = 80)
    private String providerCode;

    @Column(name = "hub_record_id", nullable = false)
    private Long hubRecordId;

    @Column(name = "call_uid", length = 80)
    private String callUid;

    @Column(name = "evidence_sha256", length = 64)
    private String evidenceSha256;

    @Column(name = "subject_masked", length = 120)
    private String subjectMasked;

    @Column(name = "identity_fingerprint", length = 64)
    private String identityFingerprint;

    /** CLEAR (the provider named no hit) or MATCH. */
    @Column(nullable = false, length = 12)
    private String result;

    @Column(name = "match_count", nullable = false)
    private int matchCount;

    @Column(nullable = false, length = 20)
    private String outcome;

    @Column(name = "requested_by", nullable = false, length = 120)
    private String requestedBy;

    @Column(name = "recorded_at", nullable = false)
    private Instant recordedAt;
}
