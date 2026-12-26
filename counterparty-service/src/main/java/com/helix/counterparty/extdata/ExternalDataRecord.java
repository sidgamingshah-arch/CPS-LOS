package com.helix.counterparty.extdata;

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
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * One landed provider answer for a counterparty (D3): MCA company master and charges, CIBIL, CRILC, litigation,
 * external ratings or news. The canonical {@code data} is the connector's mapping of the provider's answer (values
 * verbatim); {@code summary} the facts a panel shows; provenance is the provider, licence, fetched-at and the sha256
 * of the exact response bytes kept as evidence in the DMS. ADVISORY: nothing here writes the counterparty master or
 * any figure of record. CURRENT until a newer answer for the same counterparty and domain supersedes it (kept).
 */
@Entity
@Table(name = "external_data_records", indexes = {
        @Index(name = "idx_xdata_record_cp_domain", columnList = "counterpartyRef,domain"),
        @Index(name = "idx_xdata_record_state", columnList = "recordState")
})
@Getter
@Setter
public class ExternalDataRecord {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    private Long counterpartyId;

    @Column(nullable = false, length = 60)
    private String counterpartyRef;

    @Column(nullable = false, length = 20)
    private String domain;

    @Column(nullable = false, length = 40)
    private String providerCode;

    @Column(length = 200)
    private String providerName;

    @Column(length = 200)
    private String licenceReference;

    /** FOUND or NO_RECORD (a stated absence, not "not asked"). */
    @Column(nullable = false, length = 20)
    private String resultStatus;

    /** CURRENT or SUPERSEDED. */
    @Column(nullable = false, length = 20)
    private String recordState;

    private Long supersededById;

    @Column(length = 120)
    private String providerReference;

    private LocalDate asOf;

    private Instant fetchedAt;

    @Column(length = 120)
    private String fetchedBy;

    /**
     * Theme U (F4): the identifier type(s) the provider was asked ON when they were ENTERED WITH THE REQUEST (a
     * {@code REQUEST}-sourced identifier, e.g. a Bahrain CPR), else null (the counterparty master's identifiers).
     * Column {@code subject_identifier_type} (counterparty V109.180).
     */
    @Column(length = 120)
    private String subjectIdentifierType;

    /** The request-entered value(s), MASKED (e.g. {@code ******789}); the clear value is never stored. */
    @Column(length = 120)
    private String subjectMasked;

    /**
     * U3 lane e: the wire mapping this record's call went through, {@code <code>@<adapterVersion>} (the bare code when the
     * provider record names one this release does not ship), else null (the canonical contract). Column
     * {@code wire_mapping} (counterparty V109.500).
     */
    @Column(name = "wire_mapping", length = 80)
    private String wireMapping;

    /**
     * U4 lane e: {@code INDIVIDUAL} when the record is a registered person's bureau report (a {@code personFacts}
     * domain), whose facts no hub view shows; null for every counterparty record (counterparty V109.560).
     */
    @Column(name = "subject_kind", length = 20)
    private String subjectKind;

    @Column(length = 64)
    private String evidenceSha256;

    private Long evidenceStoredDocId;

    @Column(length = 40)
    private String callUid;

    @Column(length = 200)
    private String idempotencyKey;

    /** The provider's refresh policy when this record landed (the current policy is read at view time). */
    private Integer refreshDays;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 60000)
    private Map<String, Object> data = new LinkedHashMap<>();

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> summary = new LinkedHashMap<>();

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> warnings = new ArrayList<>();

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
