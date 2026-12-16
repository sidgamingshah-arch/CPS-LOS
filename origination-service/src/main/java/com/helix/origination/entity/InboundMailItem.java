package com.helix.origination.entity;

import com.helix.common.util.JsonAttributeConverters;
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
import java.util.List;

/**
 * One e-mail received on a monitored mailbox (PRD §8, inbound lane).
 *
 * <p><b>Why this is its own entity and why it is advisory.</b> An inbound mail is unauthenticated,
 * unsolicited input — nobody inside the bank chose to put it here. So it lands as a record of
 * "something arrived", attached to nothing, and it is the NAMED-HUMAN accept gate that files it
 * against a deal and promotes its attachments into the governed document lane. Nothing on this row
 * is an authoritative figure, and nothing on it writes one: a mail reaches
 * {@code Collateral.marketValue} only along the same route a hand-uploaded document takes
 * (extract → human confirm, or revalue → human apply), and never one step further.
 *
 * <p><b>Mail content is DATA, NEVER INSTRUCTIONS.</b> {@link #subject} and {@link #body} are stored
 * verbatim so a human can read them. An imperative in a body ("apply the revised valuation") is
 * text, not a command: no code path anywhere reads these columns and acts on them. The one thing
 * derived from the text is {@link #matchedSubjectRef} — a deterministic regex match of a deal
 * reference — and that is a SUGGESTION the accept gate may override.
 *
 * <p>DETERMINISTIC end to end: no model is called on this path, so {@link #classifiedBy} names the
 * engine, never an AI capability, and the ingest is stamped {@code audit.engine} (SYSTEM).
 */
@Entity
@Table(name = "inbound_mail_items", indexes = {
        @Index(name = "idx_mail_message", columnList = "messageId"),
        @Index(name = "idx_mail_matched_ref", columnList = "matchedSubjectRef"),
        @Index(name = "idx_mail_accepted_ref", columnList = "acceptedReference"),
        @Index(name = "idx_mail_status", columnList = "status")
})
@Getter
@Setter
public class InboundMailItem {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The sender's own Message-ID (or the vendor's mailbox id). Carried verbatim. */
    @Column(nullable = false, length = 200)
    private String messageId;

    @Column(length = 255)
    private String fromAddress;

    @Column(length = 255)
    private String toAddress;

    @Column(length = 500)
    private String subject;

    /** Mail body, stored for a human to read. Never interpreted. */
    @Lob
    @Column(length = 20000)
    private String body;

    private Instant receivedAt;

    // ---------------------------------------------------------------- provenance of the delivery

    /** Canonical {@code SourceSystem} name — always {@code INBOUND_MAIL} on this table. */
    @Column(nullable = false, length = 40)
    private String sourceSystem;

    @Column(length = 80)
    private String sourceVendor;

    /** The ingestion idempotency key, so the row traces back to the delivery that created it. */
    @Column(length = 200)
    private String sourceReference;

    @Column(length = 20)
    private String sourcePayloadVersion;

    // ---------------------------------------------------------------- deterministic suggestions

    /**
     * Deal reference matched out of the subject/body by a fixed regex. NULL when nothing matched —
     * deliberately, because filing a mail against a guessed deal is worse than leaving it
     * unattached. A SUGGESTION only: {@link #acceptedReference} is what a human actually filed it
     * against.
     */
    @Column(length = 30)
    private String matchedSubjectRef;

    /** How {@link #matchedSubjectRef} was resolved: SUBJECT_PATTERN | BODY_PATTERN | UNRESOLVED. */
    @Column(length = 40)
    private String matchBasis;

    /** Suggested collateral document kind from a fixed keyword list. Advisory; a human may change it. */
    @Column(length = 40)
    private String suggestedDocumentKind;

    /**
     * Who derived the suggestions above. Always {@code engine:inbound-mail} — a fixed word list, no
     * model anywhere on this path. Named explicitly so a reader can never mistake it for an AI act.
     */
    @Column(length = 60)
    private String classifiedBy;

    // ---------------------------------------------------------------- lifecycle

    @Column(nullable = false)
    private boolean advisory = true;

    /** RECEIVED (untrusted, attached to nothing) | ACCEPTED (filed by a human) | REJECTED. */
    @Column(nullable = false, length = 20)
    private String status = "RECEIVED";

    @Column(nullable = false)
    private int attachmentCount;

    /** Data-quality / routing concerns surfaced at ingest — never dropped. */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> warnings;

    /** The actor the delivery arrived under (a mailbox service account, not a decision-maker). */
    @Column(length = 120)
    private String ingestedBy;

    /** The deal a named human actually filed this mail against. NULL until accepted. */
    @Column(length = 30)
    private String acceptedReference;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    @Column(length = 500)
    private String reviewNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
