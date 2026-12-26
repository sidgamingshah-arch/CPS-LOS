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
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.math.BigDecimal;
import java.time.Instant;

/**
 * Theme T2: one purchase of a Murabaha facility's commodity from a governed commodity broker. The bank buys the
 * commodity (the purchase is confirmed and ownership transferred by the broker), then sells it to the customer at the
 * accepted price of record. The trade's history is {@link CommodityTradeStep}, append-only; this row carries only the
 * order and its current state. It moves no figure of record.
 */
@Entity
@Table(name = "commodity_trades", indexes = {
        @Index(name = "ux_commodity_trades_no", columnList = "applicationReference, facilityRef, tradeNo", unique = true),
        @Index(name = "ux_commodity_trades_broker_order", columnList = "brokerCode, brokerOrderRef", unique = true)})
@Getter
@Setter
public class CommodityTrade {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false)
    private int tradeNo;

    @Column(nullable = false, length = 60)
    private String brokerCode;

    /** The broker's own order reference, once it accepted the order (null before). */
    @Column(length = 120)
    private String brokerOrderRef;

    /** The idempotency key sent as clientOrderId: COMMODITY/&lt;broker&gt;/&lt;ref&gt;/&lt;facilityRef&gt;/&lt;tradeNo&gt;. */
    @Column(nullable = false, length = 300)
    private String clientOrderId;

    @Column(nullable = false, length = 60)
    private String commodity;

    /** The facility amount of record when the purchase was ordered: the commodity's cost to the bank. */
    @Column(nullable = false, precision = 24, scale = 6)
    private BigDecimal amount;

    @Column(nullable = false, length = 8)
    private String currency;

    /**
     * Review e-r2-2: the buyerId the order named (the COMMODITY_BROKER record's when the purchase was ordered), sent again
     * by every re-send of the order and compared with the ownership confirmation's owner, so a later edit of the record
     * never re-reads it. Null on a trade ordered before decision V99.8.312, which reads the record as it stands.
     */
    @Column(length = 200)
    private String orderedBuyerId;

    /**
     * ORDERED (sent, or about to be) · SEND_FAILED (the broker could not be reached; re-send) · ACCEPTED · REJECTED ·
     * PURCHASED · OWNED · FROZEN (a confirmation differed) · SOLD · CANCELLED.
     */
    @Column(nullable = false, length = 30)
    private String status;

    @Column(nullable = false, length = 120)
    private String createdBy;

    @Column(length = 1000)
    private String note;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
