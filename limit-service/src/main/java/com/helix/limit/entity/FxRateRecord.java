package com.helix.limit.entity;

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

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/**
 * One currency's governed FX rate and its provenance (who wrote it, the roles they held, how, when, the approver and
 * proposal of a maker-checker move, and the table version it was written at). One row per currency; shared by every
 * limit-service instance (G1 — the table used to live in one JVM's memory).
 */
@Entity
@Table(name = "fx_rates", indexes = {
        @Index(name = "uk_fx_rates_currency", columnList = "currency", unique = true)
})
@Getter
@Setter
public class FxRateRecord {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 3)
    private String currency;

    @Column(nullable = false)
    private double rate;

    private Double previousRate;

    @Column(nullable = false, length = 30)
    private String method;

    @Column(nullable = false, length = 120)
    private String refreshedBy;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> refreshedByRoles = new ArrayList<>();

    @Column(nullable = false)
    private Instant refreshedAt;

    @Column(length = 120)
    private String approvedBy;

    @Column(length = 40)
    private String proposalId;

    /** The FX table version this rate was written at (the table's snapshot version is the highest of these). */
    @Column(nullable = false)
    private long tableVersion;
}
