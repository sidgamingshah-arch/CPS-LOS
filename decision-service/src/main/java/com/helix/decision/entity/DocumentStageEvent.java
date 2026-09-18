package com.helix.decision.entity;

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
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * The BUSINESS record of a lifecycle-stage transition on a deal (R9-G), and the reason the
 * per-stage notification is genuinely fail-soft: this row is written by the transition itself, so
 * the stage advance survives whether or not the bound e-mail was delivered. The notification
 * outcome ({@code notificationStatus} / {@code failureReason}) is recorded ON the business row
 * rather than being the only trace of the event.
 *
 * <p>Append-only: a transition is a fact, never edited or deleted. {@code stage} is one of the
 * canonical lifecycle stages; {@code templateKey} is whichever {@code EMAIL_TEMPLATE} the stage was
 * bound to at the time (null when nothing was bound — the transition still stands).</p>
 */
@Entity
@Table(name = "document_stage_events", indexes = {
        @Index(name = "idx_docstage_app", columnList = "applicationReference"),
        @Index(name = "idx_docstage_stage", columnList = "stage")
})
@Getter
@Setter
public class DocumentStageEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 40)
    private String stage;

    /** The stage this deal was last recorded at, or null for the first transition. */
    @Column(length = 40)
    private String previousStage;

    /** The EMAIL_TEMPLATE recordKey the stage resolved to, or null when nothing was bound. */
    @Column(length = 80)
    private String templateKey;

    /** STAGE_BINDING (payload stage/stages) | STAGE_KEY (recordKey == stage) | NONE. */
    @Column(nullable = false, length = 20)
    private String bindingSource = "NONE";

    private Long notificationId;

    /** PENDING | SENT | FAILED | SUPPRESSED, or NOT_ENQUEUED when the enqueue itself failed. */
    @Column(length = 20)
    private String notificationStatus;

    @Column(length = 20)
    private String notificationTransport;

    @Column(length = 500)
    private String renderedSubject;

    @Column(length = 500)
    private String failureReason;

    @Column(length = 600)
    private String note;

    /** The deterministic substitution vars handed to the template (figures quoted verbatim). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> vars;

    @Column(nullable = false, length = 120)
    private String actor;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
