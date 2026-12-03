package com.helix.risk.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * One outbound request to the bank's own rating system (roadmap D1) and the system's answer: the request / response
 * LOG an inspector reads. {@link #payload} is the exact body CPS sent (built from its records through the governed
 * {@code INTERNAL_RATING_FIELD_MAP}, never re-keyed) and {@link #payloadSha256} its sha256 over those bytes;
 * {@link #response} is the system's body verbatim with {@link #responseSha256}. Completed once by the response; no
 * figure lives here.
 */
@Entity
@Table(name = "external_rating_requests", indexes = {
        @Index(name = "idx_ext_rating_req_app", columnList = "applicationReference")
})
@Getter
@Setter
public class ExternalRatingRequest {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 20)
    private String jurisdiction;

    @Column(nullable = false, length = 40)
    private String systemCode;

    @Column(nullable = false, length = 64)
    private String requestId;

    /** SENT · RATED · PENDING · INSUFFICIENT_DATA · REJECTED · SYSTEM_UNAVAILABLE. */
    @Column(nullable = false, length = 24)
    private String status;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    private Instant requestedAt;

    @Column(length = 400)
    private String endpoint;

    @Column(length = 20)
    private String payloadVersion;

    private Integer systemMasterVersion;

    private Integer fieldMapVersion;

    @Lob
    private String payload;

    @Column(length = 64)
    private String payloadSha256;

    @Lob
    private String response;

    @Column(length = 64)
    private String responseSha256;

    private Integer responseHttpStatus;

    private Instant respondedAt;

    @Column(length = 1000)
    private String errorText;

    private Long externalRatingId;
}
