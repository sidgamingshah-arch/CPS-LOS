package com.helix.counterparty.entity;

import com.helix.common.util.EncryptedStringConverter;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.time.LocalDate;

/**
 * A news / adverse-media item ingested against a counterparty as an ADVISORY SIGNAL that raises a
 * visible item for human review.
 *
 * <p><b>Governance — deliberately NOT screening.</b> This lane sits beside
 * {@link ScreeningHit}, never inside it. A news item:</p>
 * <ul>
 *   <li>never creates, clears, reopens or re-dispositions a screening hit (screening hits carry
 *       real dispositions and gate CDD sign-off — only the screening path may touch them);</li>
 *   <li>never moves a rating, a grade, a PD or a KYC state — it writes nothing but its own row;</li>
 *   <li>is reviewed by a NAMED HUMAN, whose disposition is audited. A REFERRED_TO_COMPLIANCE
 *       review is a referral note only: a compliance officer still has to raise a screening hit
 *       through the screening path.</li>
 * </ul>
 *
 * <p>{@link #relevance} is the vendor's own score (clamped to 0..1, 0.5 when absent) and is
 * advisory ordering only, never a figure. {@link #category} / {@link #sentiment} are the vendor's
 * labels where it supplies them and otherwise come from a fixed keyword list — no model sits
 * anywhere in this path.</p>
 */
@Entity
@Table(name = "news_signals", indexes = {
        @Index(name = "idx_news_cp", columnList = "counterpartyId,reviewStatus")
})
@Getter
@Setter
public class NewsSignal {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 40)
    private String counterpartyReference;

    /** Vendor story headline — third-party free text that may name individuals; encrypted at rest. */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(nullable = false, length = 2000)
    private String headline;

    /** Vendor story body/abstract — same PII class as the headline; encrypted at rest. */
    @Convert(converter = EncryptedStringConverter.class)
    @Lob
    @Column(length = 4000)
    private String summaryText;

    @Column(length = 500)
    private String url;

    @Column(length = 200)
    private String publisher;

    private LocalDate publishedOn;

    /** ADVERSE_MEDIA | LITIGATION | REGULATORY | CREDIT_EVENT | GENERAL (the aggregator's label). */
    @Column(length = 40)
    private String category;

    /** NEGATIVE | NEUTRAL | POSITIVE (the aggregator's label). */
    @Column(length = 20)
    private String sentiment;

    /**
     * The VENDOR's own 0..1 relevance score, clamped into range (0.5 when the vendor supplies
     * none). Advisory ordering for the review queue only — never a credit figure, and never
     * produced by Helix.
     */
    @Column(nullable = false)
    private double relevance;

    /** Always true — a news signal is advisory and is never a decision, a figure or a state change. */
    @Column(nullable = false)
    private boolean advisory = true;

    /** PENDING_REVIEW | NOTED | NOT_RELEVANT | REFERRED_TO_COMPLIANCE — a named-human disposition. */
    @Column(nullable = false, length = 30)
    private String reviewStatus;

    // ---- provenance ----
    @Column(nullable = false, length = 40)
    private String sourceSystem;

    @Column(length = 80)
    private String sourceVendor;

    @Column(length = 120)
    private String sourceReference;

    @Column(length = 40)
    private String payloadVersion;

    private Instant retrievedAt;

    /** True when the feed ran in SIMULATED mode (no vendor configured ⇒ no external egress). */
    @Column(nullable = false)
    private boolean simulated;

    @Column(length = 120)
    private String ingestedBy;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    /**
     * Reviewer remark free text; never queried — encrypted at rest. Clipped to 1000 plaintext
     * chars by the writing service; the column is double that so the Base64 ciphertext fits.
     */
    @Convert(converter = EncryptedStringConverter.class)
    @Column(length = 2000)
    private String reviewNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
