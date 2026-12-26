package com.helix.origination.extdata;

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
 * A GSTN returns or Account Aggregator statement answer landed beside the spread (D3). The hub (counterparty-service)
 * called the provider, metered the call and keeps the exact response bytes as evidence ({@code evidenceStoredDocId}
 * in {@code evidenceService}'s DMS); this row is origination's canonical mapping of that answer with its provenance.
 * ADVISORY: nothing here writes a spread cell or any figure of record; third-party report intelligence reads it to
 * flag a turnover / bank-credit difference against the spread, quoting both sides.
 */
@Entity
@Table(name = "external_data_records", indexes = {
        @Index(name = "idx_xdata_record_cp_domain", columnList = "counterpartyRef,domain"),
        @Index(name = "idx_xdata_record_state", columnList = "recordState")
})
@Getter
@Setter
public class FinancialDataRecord {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String counterpartyRef;

    @Column(length = 60)
    private String applicationRef;

    @Column(nullable = false, length = 20)
    private String domain;

    @Column(nullable = false, length = 40)
    private String providerCode;

    @Column(length = 200)
    private String providerName;

    @Column(length = 200)
    private String licenceReference;

    @Column(nullable = false, length = 20)
    private String resultStatus;

    @Column(nullable = false, length = 20)
    private String recordState;

    private Long supersededById;

    @Column(length = 120)
    private String providerReference;

    private LocalDate asOf;

    private Instant fetchedAt;

    @Column(length = 120)
    private String fetchedBy;

    @Column(length = 64)
    private String evidenceSha256;

    private Long evidenceStoredDocId;

    @Column(length = 40)
    private String evidenceService;

    @Column(length = 40)
    private String callUid;

    @Column(length = 200)
    private String idempotencyKey;

    private Integer refreshDays;

    /** Week U3 (lane d): the Account Aggregator consent an AA statement was fetched under (null for every other row). */
    @Column(name = "aa_consent_ref", length = 40)
    private String aaConsentRef;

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
