package com.helix.decision.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * Theme T2: one step of a commodity trade, append-only (never updated, never deleted). {@code recordedAt} is the
 * server's time; {@code brokerStatedAt} is the time the broker states for a confirmation (its own record, never the
 * time of record). {@code onceKey} ({@code <trade id>:<step>}) is set for the steps that happen once per trade, under
 * a unique index on both migration lines.
 */
@Entity
@Table(name = "commodity_trade_steps", indexes = {
        @Index(name = "ux_commodity_trade_steps_once", columnList = "onceKey", unique = true),
        @Index(name = "idx_commodity_trade_steps_trade", columnList = "tradeId")})
@Getter
@Setter
public class CommodityTradeStep {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long tradeId;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    /**
     * PURCHASE_ORDERED · ORDER_ACCEPTED · ORDER_REJECTED · SEND_FAILED · PURCHASE_CONFIRMED · OWNERSHIP_TRANSFERRED ·
     * CONFIRMATION_DIFFERS · SOLD_TO_CUSTOMER · CANCELLED.
     */
    @Column(nullable = false, length = 40)
    private String step;

    @Column(nullable = false, length = 120)
    private String actor;

    @Column(nullable = false, length = 20)
    private String actorType;

    @Column(nullable = false)
    private Instant recordedAt;

    private Instant brokerStatedAt;

    @Column(length = 60)
    private String commodity;

    @Column(precision = 24, scale = 6)
    private BigDecimal quantity;

    @Column(length = 20)
    private String unit;

    @Column(precision = 24, scale = 6)
    private BigDecimal price;

    @Column(length = 8)
    private String currency;

    @Column(length = 120)
    private String certificateRef;

    @Column(length = 200)
    private String owner;

    private Long evidenceDocumentId;

    @Column(length = 64)
    private String evidenceSha256;

    @Column(length = 200)
    private String ingestionKey;

    @Column(length = 80)
    private String onceKey;

    /** A short, human-readable statement of what the step found (a difference, a broker's reason). */
    @Column(length = 4000)
    private String detail;

    @Column(length = 1000)
    private String note;
}
