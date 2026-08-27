package com.helix.decision.entity;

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
 * A <b>country ICR review</b> — the institutional-credit-risk review of ONE country across
 * EVERY financial institution tagged to it, and the single governed vehicle through which
 * those FI lines are renewed <i>simultaneously</i> rather than one deal at a time.
 *
 * <p><b>How FIs are tagged.</b> No new tag is introduced. An FI is in a country review when
 * the two existing, human-maintained signals agree: the deal carries the specialised
 * {@code FI_ICR} structure tag (origination-service {@code DealStructure}), and the FI
 * counterparty's {@code country} (counterparty-service, the system of record) equals the
 * review's country. Each {@link IcrReviewLine} records which signals put it in the review.</p>
 *
 * <p><b>Figures are DETERMINISTIC and quoted, never recomputed.</b> The country assessment is
 * read from limit-service's country limit; each FI's line, utilisation and expiry come from its
 * limit-tree nodes; each FI's rating comes from risk-service. Nothing in this aggregate rates,
 * prices or sizes anything. When an upstream is unavailable the affected figure stays
 * {@code null} and the review is marked {@link #degraded} with a named reason — a figure-bearing
 * review must never render a silent zero.</p>
 *
 * <p><b>Partial-failure semantics</b> (see {@code IcrCountryReviewService}): the simultaneous
 * renewal is <i>per-FI outcomes, the rest proceed</i>. Caller-level gates (maker-checker and the
 * COMBINED authority band) are preconditions and refuse the whole action; a single FI that fails
 * its own gate is recorded {@code BLOCKED} with its reason and is NOT renewed, while the FIs that
 * pass are decided and applied. A review that ends with any blocked line lands
 * {@link Status#PARTIAL}, never {@code COMPLETED} — the status itself names the partial outcome.</p>
 */
@Entity
@Table(name = "icr_country_reviews", indexes = {
        @Index(name = "idx_icr_ref", columnList = "reviewRef", unique = true),
        @Index(name = "idx_icr_country", columnList = "country"),
        @Index(name = "idx_icr_status", columnList = "status")
})
@Getter
@Setter
public class IcrCountryReview {

    /**
     * Review lifecycle. {@code COMPLETED} means every line was decided and applied;
     * {@code PARTIAL} means at least one FI was blocked at its own gate while the rest
     * proceeded — the two are deliberately distinct so a partial run can never read as clean.
     */
    public enum Status {
        DRAFT, RENEWAL_PROPOSED, COMPLETED, PARTIAL, CANCELLED
    }

    /** Human-gate state of the ADVISORY country narrative. */
    public enum CommentaryStatus {
        NONE, DRAFT, CONFIRMED
    }

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 20, unique = true)
    private String reviewRef;             // ICR-XXXXXX

    @Column(nullable = false, length = 5)
    private String country;               // ISO country code, as held on the FI counterparty record

    @Column(nullable = false, length = 20)
    private String jurisdiction;          // jurisdiction whose DOA_MATRIX pack routes this review

    @Column(length = 5)
    private String currency;              // reporting currency of the quoted country figures

    @Column(nullable = false, length = 12)
    private String asOfDate;              // ISO date the figures were quoted

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 20)
    private Status status;

    @Column(nullable = false, length = 60)
    private String raisedBy;              // named human who ran the review (maker)

    // ---- deterministic country-level assessment, QUOTED from limit-service ----

    /** {@code {overallLimit, outstanding, available, externalRating, status, departmentsAllocated}} — quoted, not computed. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> countryAssessment;

    /**
     * DISTINCT institutions in the review. One FI can hold several FI_ICR-tagged deals
     * (origination's copy-from clones the structure type), so this is NOT the line count — see
     * {@link #dealCount}. Nullable-free: an empty review is 0 institutions.
     */
    @Column(nullable = false)
    private int fiCount;

    /** Tagged DEALS in the review — i.e. the number of lines. >= {@link #fiCount}. */
    private Integer dealCount;

    /** Sum of the quoted FI lines. Null when no line figure could be read at all. */
    private Double combinedLineAmount;

    /** Sum of the quoted FI utilisations. Null when no utilisation figure could be read at all. */
    private Double combinedUtilisation;

    /** Worst (lowest) rating of record across the tagged FIs, quoted from risk-service. */
    @Column(length = 10)
    private String worstGrade;

    // ---- routing of the SIMULTANEOUS renewal (DOA_MATRIX pack, never a code branch) ----

    @Column(length = 30)
    private String requiredAuthority;     // authority for the COMBINED proposed exposure

    @Column(length = 400)
    private String ruleApplied;

    @Column(nullable = false)
    private boolean committee;

    @Column(nullable = false)
    private int quorumRequired = 1;

    @Column(length = 120)
    private String committeeLabel;

    @Column(length = 200)
    private String committeeComposition;

    /** Combined proposed exposure the authority band was resolved on. */
    private Double combinedProposedAmount;

    @Column(length = 60)
    private String proposedBy;            // maker of the simultaneous renewal proposal

    private Instant proposedAt;

    @Column(length = 60)
    private String decidedBy;             // checker who sanctioned it (never the proposer)

    @Column(length = 30)
    private String deciderRole;

    private Instant decidedAt;

    @Column(length = 2000)
    private String decisionNote;

    // ---- explicit degradation (never a silent zero) ----

    @Column(nullable = false)
    private boolean degraded;

    @Column(length = 2000)
    private String degradationNote;

    // ---- ADVISORY narrative (AI-drafted, human-confirmed; moves no figure) ----

    @Column(nullable = false)
    private boolean commentaryAdvisory = true;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 12)
    private CommentaryStatus commentaryStatus = CommentaryStatus.NONE;

    @Column(length = 6000)
    private String commentary;

    @Column(length = 60)
    private String commentaryConfirmedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
