package com.helix.origination.entity;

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

import java.time.Instant;
import java.time.LocalDate;

/**
 * Cash margin lodged against a DERIVATIVE exposure — a distinct collateral shape rather than a
 * property record with the fields renamed.
 *
 * <p>What makes it distinct, and why it needs its own row:
 * <ul>
 *   <li>it secures a named derivative ({@link #derivativeRef} / {@link #derivativeProduct}) under
 *       a credit-support annex ({@link #csaReference}), not a facility;</li>
 *   <li>its cover test is a MARK, not an LTV: the lodged cash is measured against the
 *       {@link #markToMarketExposure} of that derivative as at {@link #asOf};</li>
 *   <li>it carries its own LIEN treatment ({@link #lienStatus} / {@link #lienReference}) — cash
 *       under a marked lien is what makes the margin enforceable, and the marking is a separate
 *       named-human act from lodging it.</li>
 * </ul>
 *
 * <p><b>The lodged amount is deliberately NOT stored here.</b> It is the parent
 * {@link Collateral#getMarketValue()}, which moves only through the revaluation → human-apply
 * gate. Mirroring it onto this row would create a second write path to a figure that has exactly
 * one, so the margin views read it from the parent holding instead.
 */
@Entity
@Table(name = "collateral_cash_margins", indexes = {
        @Index(name = "idx_colmargin_collateral", columnList = "collateralId")
})
@Getter
@Setter
public class CollateralCashMargin {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The CASH_MARGIN collateral holding this margin detail belongs to (one per holding). */
    @Column(nullable = false)
    private Long collateralId;

    @Column(nullable = false, length = 30)
    private String marginType;            // INITIAL | VARIATION | INDEPENDENT_AMOUNT

    @Column(nullable = false, length = 80)
    private String derivativeRef;

    @Column(length = 40)
    private String derivativeProduct;     // IRS | CCS | FX_FORWARD | FX_OPTION | COMMODITY_SWAP | …

    /** Credit-support annex / ISDA schedule the margin was lodged under. */
    @Column(length = 80)
    private String csaReference;

    @Column(nullable = false, length = 10)
    private String currency;

    /**
     * Mark-to-market exposure of the derivative the margin is held against, as captured by a
     * named human at {@link #asOf}. A deterministic input, not a derived figure: the coverage
     * view subtracts it from the lodged cash and nothing else consumes it.
     */
    private double markToMarketExposure;

    private LocalDate asOf;

    @Column(nullable = false, length = 20)
    private String lienStatus = "UNMARKED";   // UNMARKED | LIEN_MARKED | RELEASED

    @Column(length = 80)
    private String lienReference;

    @Column(length = 120)
    private String lienMarkedBy;

    private Instant lienMarkedAt;

    @Column(length = 120)
    private String lienReleasedBy;

    private Instant lienReleasedAt;

    @Column(length = 400)
    private String note;

    @Column(nullable = false, length = 120)
    private String lodgedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
