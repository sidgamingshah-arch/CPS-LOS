package com.helix.counterparty.aaconsent;

import com.helix.common.util.JsonAttributeConverters;
import com.helix.common.util.EncryptedStringConverter;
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
import java.util.ArrayList;
import java.util.List;

/**
 * Week U3 (lane d): one Account Aggregator consent — its terms, the AA that issued it and the G3 CONSENT_RECORD it rests
 * on. The terms never change once registered (new terms are a new consent); only {@code status} moves, and every move
 * is an {@link AaConsentEvent}. The customer's AA handle is encrypted at rest, matched by a keyed blind index and shown
 * masked: the clear value is never returned, logged, audited, used as a lock key or sent to a provider.
 */
@Entity
@Table(name = "aa_consents")
@Getter
@Setter
public class AaConsent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String reference;

    @Column(name = "counterparty_ref", nullable = false, length = 60)
    private String counterpartyRef;

    @Column(name = "aa_provider_code", nullable = false, length = 120)
    private String aaProviderCode;

    /** The AA's consent handle: what the provider receives (not personal data; it already sits in the landed data). */
    @Column(name = "consent_handle", nullable = false, length = 120)
    private String consentHandle;

    @Convert(converter = EncryptedStringConverter.class)
    @Column(name = "customer_handle", length = 2000)
    private String customerHandle;

    @Column(name = "customer_handle_index", length = 64)
    private String customerHandleIndex;

    @Column(name = "customer_handle_masked", length = 80)
    private String customerHandleMasked;

    @Column(name = "purpose_code", nullable = false, length = 40)
    private String purposeCode;

    @Column(name = "processing_purpose", nullable = false, length = 40)
    private String processingPurpose;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "fi_types", length = 2000)
    private List<String> fiTypes = new ArrayList<>();

    @Column(name = "data_from", nullable = false)
    private LocalDate dataFrom;

    @Column(name = "data_to", nullable = false)
    private LocalDate dataTo;

    @Column(name = "consent_start", nullable = false)
    private LocalDate consentStart;

    @Column(name = "consent_expiry", nullable = false)
    private LocalDate consentExpiry;

    @Column(name = "fetch_type", nullable = false, length = 20)
    private String fetchType;

    @Column(name = "frequency_unit", length = 10)
    private String frequencyUnit;

    @Column(name = "frequency_value")
    private Integer frequencyValue;

    @Column(name = "consent_record_key", nullable = false, length = 120)
    private String consentRecordKey;

    @Column(name = "consent_record_version")
    private Integer consentRecordVersion;

    @Column(name = "evidence_kind", length = 40)
    private String evidenceKind;

    @Column(name = "evidence_reference", length = 200)
    private String evidenceReference;

    @Column(name = "policy_version")
    private Integer policyVersion;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(name = "status_changed_at")
    private Instant statusChangedAt;

    @Column(name = "registered_by", nullable = false, length = 120)
    private String registeredBy;

    @Column(name = "registered_at", nullable = false)
    private Instant registeredAt;

    @Column(name = "created_at", nullable = false)
    private Instant createdAt;
}
