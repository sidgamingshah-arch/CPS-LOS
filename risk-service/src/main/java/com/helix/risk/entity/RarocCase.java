package com.helix.risk.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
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
import java.util.Map;

/**
 * A <b>standalone RAROC case</b> — a risk-adjusted-return quote that exists on its own, with
 * NO {@link #applicationReference booked deal} behind it. This is the platform's answer to
 * "price this prospective transaction before there is a deal": a pricer captures the facility,
 * cover, limit context, guarantor, group, an assumed / quoted rating and a repayment profile,
 * and the case is priced through the <i>same</i> deterministic engines a booked deal uses.
 *
 * <p><b>Why {@code applicationReference} is nullable.</b> Everywhere else in risk-service that
 * column identifies a real {@code LoanApplication} ({@link PricingResult}, {@link CapitalResult},
 * {@link Rating} all declare it NOT NULL). A standalone case genuinely has no deal, and minting
 * a synthetic reference would corrupt the meaning of that column for every reader — so here it
 * is NULL until a named human <i>attaches</i> the case to a real deal. The invariant is crisp:
 * {@code applicationReference != null} ⟺ a human performed the attach transition.
 *
 * <p><b>Governance.</b> The case's own figures are DETERMINISTIC — produced by
 * {@code CapitalEngine} / {@code PricingEngine} / {@code FtpService}, the very classes the deal
 * path calls, with no second implementation of the arithmetic and no generative AI anywhere in
 * the figure path ({@code audit.engine}). Pricing a case writes ONLY to this row: it never
 * creates or mutates a {@link PricingResult} or {@link CapitalResult} belonging to a real
 * application. Attaching / converting a case to a deal is a named-human transition
 * ({@code audit.human}) and still writes nothing to the deal's authoritative figures.
 */
@Entity
@Table(name = "raroc_cases", indexes = {
        @Index(name = "idx_raroc_case_ref", columnList = "caseRef", unique = true),
        @Index(name = "idx_raroc_case_app", columnList = "applicationReference"),
        @Index(name = "idx_raroc_case_seed", columnList = "seededFromReference"),
        @Index(name = "idx_raroc_case_status", columnList = "status")
})
@Getter
@Setter
public class RarocCase {

    /** Lifecycle of a standalone RAROC case. Persisted as a String (never an ordinal). */
    public enum Status {
        /** Inputs captured, not yet priced. */
        DRAFT,
        /** Priced deterministically through the shared engines. */
        PRICED,
        /** A named human linked the case to a real application (the deal of record). */
        ATTACHED,
        /** Quote abandoned / lost — kept for the audit trail, never priced again. */
        WITHDRAWN
    }

    /** Where the case's inputs came from — the provenance of the quote. */
    public enum InputSource {
        /** Every input typed by the pricer; no deal was read. */
        MANUAL,
        /** Seeded from an existing application's credit-inputs snapshot ("from CP" path). */
        APPLICATION
    }

    /**
     * How the rating used to price the case was arrived at — a factual claim about the grade's
     * origin, not a free-text tag. {@code RarocCaseService.holdDealRatingClaim} holds
     * {@link #DEAL_RATING} to its definition on every write and again at pricing time: a claim with
     * no seed deal (or a seed deal with no rating) is refused, and one the case's grade contradicts
     * is corrected to {@link #ASSUMED} and stamped in the audit trail. Nothing in the figure path
     * reads this field, so holding the claim honest can never move a number.
     */
    public enum RatingSource {
        /** The pricer's own assumption for a prospect with no rating. */
        ASSUMED,
        /** A grade quoted by the client / an external agency mapping. */
        QUOTED,
        /**
         * Copied from the seed application's rating of record (read-only). Assertable ONLY when
         * {@link #seededFromReference} names an application that HAS a rating of record and
         * {@link #assumedGrade} IS that rating's final grade.
         *
         * <p>The claim is re-checked on every write and at every price, so on a {@code DRAFT} /
         * {@code PRICED} case it is true as of that case's last write. On an {@code ATTACHED} /
         * {@code WITHDRAWN} case — a frozen record neither re-priceable nor re-quotable — it stays
         * the snapshot it was when the named human struck and carried the quote; if that seed deal
         * is re-rated afterwards, the label still names what WAS copied rather than being rewritten
         * behind the human who relied on it. {@code pricingDetail.provenance} carries the seed's
         * grade of record as of the price for exactly that reason.
         */
        DEAL_RATING
    }

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 24, unique = true)
    private String caseRef;                     // RC-XXXXXX

    /**
     * The deal of record this case is linked to — NULL for a standalone case (the normal state).
     * Set only by the human attach/convert transition. NEVER auto-filled by the seed path.
     */
    @Column(length = 30)
    private String applicationReference;

    /** The application whose credit-inputs snapshot seeded these inputs ("from CP"); else NULL. */
    @Column(length = 30)
    private String seededFromReference;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 20)
    private InputSource inputSource;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 20)
    private Status status;

    // ---- who / what is being priced (a prospect need not exist as a counterparty yet) ----

    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 200)
    private String counterpartyName;

    @Column(nullable = false, length = 20)
    private String jurisdiction;

    @Column(nullable = false, length = 40)
    private String segment;

    @Column(length = 40)
    private String sector;

    // ---- facility ----

    @Column(nullable = false, length = 40)
    private String facilityType;

    @Column(nullable = false)
    private double requestedAmount;

    @Column(nullable = false, length = 8)
    private String currency;

    @Column(nullable = false)
    private int tenorMonths;

    // ---- collateral / cover ----

    @Column(length = 40)
    private String collateralType;

    @Column(nullable = false)
    private double collateralValue;

    @Column(nullable = false)
    private boolean secured;

    // ---- repayment profile (captured for the record; see the pricing trace) ----

    @Column(length = 30)
    private String repaymentProfile;            // BULLET / AMORTISING / REVOLVING / STRUCTURED …

    @Column(nullable = false)
    private int moratoriumMonths;

    // ---- limit context ----

    @Column(length = 60)
    private String limitReference;              // limit-tree node this quote would draw against

    @Column(nullable = false)
    private double limitHeadroom;               // declared headroom at quote time

    // ---- guarantor / group ----

    @Column(length = 200)
    private String guarantorName;

    @Column(nullable = false)
    private double guaranteeAmount;

    @Column(length = 60)
    private String groupReference;

    @Column(length = 200)
    private String groupName;

    // ---- rating assumption ----

    @Column(nullable = false, length = 5)
    private String assumedGrade;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 20)
    private RatingSource ratingSource;

    /** Assumed DSCR — the only ratio the capital engine reads (supervisory slotting). */
    @Column(nullable = false)
    private double assumedDscr;

    /** Whether due-diligence evidence exists (the standalone analogue of a confirmed spread). */
    @Column(nullable = false)
    private boolean dueDiligenceDone;

    // ---- deterministic outputs (engine-produced; this row is the ONLY thing pricing writes) ----

    @Column(nullable = false)
    private double pd;

    @Column(nullable = false)
    private double lgd;

    /** Nominal exposure the price is struck on (== requestedAmount, mirroring the deal path). */
    @Column(nullable = false)
    private double pricingEad;

    /** Post-CCF exposure the capital engine computed. */
    @Column(nullable = false)
    private double capitalEad;

    @Column(length = 40)
    private String exposureClass;

    @Column(nullable = false)
    private double appliedRiskWeight;

    @Column(nullable = false)
    private double rwa;

    @Column(nullable = false)
    private double capitalRequired;

    @Column(nullable = false)
    private double capitalRatio;

    @Column(nullable = false)
    private double expectedLoss;

    @Column(nullable = false)
    private double capitalCharge;

    @Column(nullable = false)
    private double costOfFundsAmount;

    @Column(nullable = false)
    private double opexAmount;

    @Column(nullable = false)
    private double recommendedRate;

    @Column(nullable = false)
    private double raroc;

    @Column(nullable = false)
    private double hurdleRaroc;

    @Column(nullable = false)
    private boolean belowHurdle;

    /** The capital engine's own trace, quoted verbatim. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> capitalTrace;

    /** The pricing engine's own breakdown, quoted verbatim. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> pricingBreakdown;

    /** Additive detail: resolved hurdle provenance, peer benchmark, input + engine provenance. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 16000)
    private Map<String, Object> pricingDetail;

    /** The pricer's own note about the quote. Only the pricer writes it. */
    @Column(length = 1000)
    private String notes;

    /**
     * The attaching human's note. Deliberately its OWN column: overloading {@link #notes} would let
     * the attach transition erase the rationale the pricer captured.
     */
    @Column(length = 1000)
    private String attachNote;

    /** The mandatory reason a case was withdrawn — again its own column, never overwriting notes. */
    @Column(length = 1000)
    private String withdrawReason;

    // ---- accountability ----

    @Column(nullable = false, length = 120)
    private String createdBy;

    @Column(length = 120)
    private String pricedBy;

    @Column(length = 120)
    private String attachedBy;

    private Instant pricedAt;

    private Instant attachedAt;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
