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

/** Extra calls a named person granted one provider for one quota period, with the reason (D3). */
@Entity
@Table(name = "external_data_quota_overrides", indexes = {
        @Index(name = "idx_xdata_override_provider_period", columnList = "providerCode,periodKey")
})
@Getter
@Setter
public class ExternalDataQuotaOverride {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 40)
    private String providerCode;

    @Column(nullable = false, length = 10)
    private String periodKey;

    private int extraCalls;

    @Column(nullable = false, length = 1000)
    private String reason;

    @Column(nullable = false, length = 120)
    private String grantedBy;

    private Instant grantedAt;
}
