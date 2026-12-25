package com.helix.counterparty.extdata;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * One attempt to call an external data provider (D3). A fetch tries a domain's providers in their governed order;
 * each attempt is a row, whether it was refused before any byte left (not listed, not approved, licence expired,
 * host not on the DATA egress allow-list, quota exhausted, subject incomplete) or reached the provider. Metering
 * reads this table: a call is {@code metered} when the provider answered 200.
 */
@Entity
@Table(name = "external_data_calls", indexes = {
        @Index(name = "idx_xdata_call_provider_period", columnList = "providerCode,periodKey"),
        @Index(name = "idx_xdata_call_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_xdata_call_chain", columnList = "chainUid")
})
@Getter
@Setter
public class ExternalDataCall {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String callUid;

    /** The fetch this attempt belongs to (all attempts of one fetch share it). */
    @Column(nullable = false, length = 40)
    private String chainUid;

    private int attemptNo = 1;

    private Long counterpartyId;

    @Column(length = 60)
    private String counterpartyRef;

    @Column(length = 60)
    private String applicationRef;

    @Column(nullable = false, length = 20)
    private String domain;

    @Column(length = 40)
    private String providerCode;

    @Column(length = 255)
    private String providerHost;

    @Column(length = 200)
    private String licenceReference;

    @Column(nullable = false, length = 30)
    private String outcome;

    private Integer httpStatus;

    /** True when the provider answered 200: the call counts against the quota and costs its unit cost. */
    private boolean metered;

    @Column(length = 10)
    private String periodKey;

    private Integer quotaLimit;

    private Integer quotaUsedBefore;

    /** True when this metered call used a named person's override (past the provider's base quota). */
    private boolean overBaseQuota;

    private Double unitCost;

    @Column(length = 3)
    private String currency;

    @Column(length = 64)
    private String requestSha256;

    /** Week U3 (lane d): the Account Aggregator consent an AA request was made under (its frequency is counted here). */
    @Column(name = "aa_consent_ref", length = 40)
    private String aaConsentRef;

    @Column(length = 64)
    private String responseSha256;

    private Integer responseBytes;

    private Long evidenceStoredDocId;

    @Column(length = 200)
    private String idempotencyKey;

    /** COUNTERPARTY (landed here) or ORIGINATION (handed to origination-service, which lands it). */
    @Column(length = 20)
    private String landedIn;

    private Long recordId;

    private boolean duplicate;

    @Column(length = 120)
    private String requestedBy;

    /**
     * Theme U (F4): the identifier type(s) this attempt asked ON when they were ENTERED WITH THE REQUEST, else null.
     * Column {@code subject_identifier_type} (counterparty V109.180).
     */
    @Column(length = 120)
    private String subjectIdentifierType;

    /** The request-entered value(s), MASKED (e.g. {@code ******789}); the clear value is never stored. */
    @Column(length = 120)
    private String subjectMasked;

    /**
     * U3 lane e: the wire mapping this attempt went through, {@code <code>@<adapterVersion>} (the bare code when the
     * provider record names one this release does not ship), else null (the canonical contract). Column
     * {@code wire_mapping} (counterparty V109.500).
     */
    @Column(name = "wire_mapping", length = 80)
    private String wireMapping;

    @Column(length = 60)
    private String callerService;

    @Column(length = 1000)
    private String message;

    private Instant startedAt;

    private Long durationMs;
}
