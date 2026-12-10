package com.helix.decision.entity;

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
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * An ADVISORY synthesis over a retrieved precedent set — the only AI surface in historical-rationale
 * retrieval. The retrieval itself is deterministic and read-only; this is the one place a model may
 * be asked to put the retrieved material into prose, and it is a separate entity precisely so the
 * advisory output can never be mistaken for the record it was drafted from.
 *
 * <p>The synthesis quotes; it does not summarise into a new claim. {@code citedReferences} names
 * every precedent it drew on and {@code sources} carries the quote index (row ids and the gateway
 * path that returns each row), so every sentence is traceable to a decision a named human actually
 * took. {@code precedentCount} and {@code sufficiency} are copied from the retrieval that produced
 * it so a reviewer reading the synthesis months later sees how THIN the evidence was at the time —
 * a two-precedent synthesis must not read like a settled line of authority.</p>
 *
 * <p>{@code llmDrafted} is the run's own observation of whether a model answered, and is the flag
 * the {@code audit.advisory(..)} stamp follows. It is persisted rather than re-derived, because
 * configuration at read time is not evidence that a call was made on write.</p>
 */
@Entity
@Table(name = "rationale_syntheses", indexes = {
        @Index(name = "idx_rsyn_app", columnList = "applicationReference"),
        @Index(name = "idx_rsyn_status", columnList = "status")
})
@Getter
@Setter
public class RationaleSynthesis {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** How many precedents the retrieval returned for this synthesis. */
    @Column(nullable = false)
    private int precedentCount;

    /** How many decision records the retrieval considered to find them. */
    @Column(nullable = false)
    private int candidatesConsidered;

    /** The retrieval's own thinness verdict, carried forward verbatim. */
    @Column(nullable = false, length = 32)
    private String sufficiency;

    /** Every precedent application reference this synthesis drew on. */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000)
    private List<String> citedReferences;

    @Lob
    @Column(nullable = false, length = 8000)
    private String synthesis;

    /** Counted observations over the set (outcome tally, recurring conditions) — never new claims. */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 4000)
    private List<String> themes;

    /** Subject attributes, the selection rule, and the quote index (row id + citation path). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> sources;

    @Column(nullable = false)
    private boolean advisory;

    /** Whether a MODEL produced this prose on the run that created the row. See the class javadoc. */
    @Column(nullable = false)
    private boolean llmDrafted;

    @Column(nullable = false, length = 16)
    private String status;          // DRAFT | CONFIRMED | REJECTED

    private String draftedBy;
    private String reviewedBy;
    private Instant reviewedAt;

    @Column(length = 1000)
    private String reviewNote;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
