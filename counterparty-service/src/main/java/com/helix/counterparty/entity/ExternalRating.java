package com.helix.counterparty.entity;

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
import java.time.LocalDate;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * ONE external credit rating held for an obligor (R10-I). Several agencies' ratings coexist for
 * the same obligor — one LIVE row per (agency, rating type, rated issue) — and a NEW rating from
 * the SAME agency SUPERSEDES that agency's previous one instead of overwriting it: the superseded
 * row is retained verbatim, so the register is append-only history, never an update in place.
 *
 * <p>Rows are keyed on the counterparty REFERENCE (not its id) so this register needs no column on
 * {@code Counterparty}. It is distinct from the legacy free-form {@code Counterparty.externalRatings}
 * profile list an RM types in by hand: this one carries full ingest provenance, the notch
 * equivalence resolved from config, supersession history and the human-acceptance gate.
 *
 * <p><b>Governance.</b> An inbound feed is DATA ABOUT the obligor, never an authoritative figure:
 * the row is flagged {@code advisory} and nothing here creates or mutates an internal rating, a PD
 * or a booked capital figure. It reaches the deterministic ECRA capital path only through the
 * existing {@code ECRA_MAPPING} rule pack, and only once a named human has ACCEPTED it (the
 * acceptance gate is itself config — see {@code EXTERNAL_RATING_POLICY}).
 *
 * <p>Column names avoid SQLite reserved words.
 */
@Entity
@Table(name = "external_ratings", indexes = {
        @Index(name = "idx_extrating_cp", columnList = "counterparty_reference"),
        @Index(name = "idx_extrating_agency", columnList = "counterparty_reference, agency_code"),
        @Index(name = "idx_extrating_state", columnList = "counterparty_reference, rating_state")
})
@Getter
@Setter
public class ExternalRating {

    /** Live / superseded lifecycle of a row in the register. */
    public static final String STATE_LIVE = "LIVE";
    public static final String STATE_SUPERSEDED = "SUPERSEDED";

    /** Human-acceptance gate states. */
    public static final String ACCEPTANCE_PENDING = "PENDING";
    public static final String ACCEPTANCE_ACCEPTED = "ACCEPTED";
    public static final String ACCEPTANCE_REJECTED = "REJECTED";

    /** Notch-equivalence outcome — UNMAPPED is recorded and reported, never guessed. */
    public static final String EQUIV_MAPPED = "MAPPED";
    public static final String EQUIV_UNMAPPED = "UNMAPPED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The obligor this rating belongs to, by counterparty reference. */
    @Column(name = "counterparty_reference", nullable = false, length = 40)
    private String counterpartyReference;

    // ---- the agency's own statement ----

    /** Agency code — matches an {@code EXTERNAL_RATING_AGENCY} master recordKey (SP / MOODYS / …). */
    @Column(name = "agency_code", nullable = false, length = 40)
    private String agencyCode;

    @Column(name = "agency_name", length = 120)
    private String agencyName;

    /** The agency's OWN scale value, verbatim: {@code BBB+}, {@code Baa2}, {@code CRISIL A1+}. */
    @Column(name = "agency_scale_value", nullable = false, length = 40)
    private String agencyScaleValue;

    /** ISSUER (entity-level) or ISSUE (instrument-level). */
    @Column(name = "rating_type", nullable = false, length = 20)
    private String ratingType;

    /** Set for an ISSUE rating — which instrument was rated. Null/blank for an ISSUER rating. */
    @Column(name = "issue_identifier", length = 120)
    private String issueIdentifier;

    /** STABLE | POSITIVE | NEGATIVE | DEVELOPING. */
    @Column(length = 20)
    private String outlook;

    /** AFFIRMED | UPGRADE | DOWNGRADE | ASSIGNED | WITHDRAWN — the agency's own action word. */
    @Column(name = "rating_action", length = 20)
    private String ratingAction;

    /** WATCH_POSITIVE | WATCH_NEGATIVE | NONE. */
    @Column(name = "watch_status", length = 20)
    private String watchStatus;

    /** The agency's as-of date for this rating. */
    @Column(name = "rating_as_of")
    private LocalDate ratingAsOf;

    /** Solicited (obligor-paid, agency had management access) vs unsolicited. */
    @Column(nullable = false)
    private boolean solicited = true;

    // ---- register lifecycle (append-only supersession) ----

    @Column(name = "rating_state", nullable = false, length = 20)
    private String ratingState = STATE_LIVE;

    /** The row that replaced this one; null while LIVE. */
    @Column(name = "superseded_by_id")
    private Long supersededById;

    @Column(name = "superseded_at")
    private Instant supersededAt;

    // ---- notch equivalence onto the internal master ladder (resolved from CONFIG) ----

    @Column(name = "equivalence_status", nullable = false, length = 20)
    private String equivalenceStatus = EQUIV_UNMAPPED;

    /** Internal master-ladder grade this agency value maps to; NULL when UNMAPPED. */
    @Column(name = "internal_equivalent_grade", length = 10)
    private String internalEquivalentGrade;

    /** Position of the equivalent grade on the internal ladder (0 = best). Null when UNMAPPED. */
    @Column(name = "equivalence_notch")
    private Integer equivalenceNotch;

    /** Provenance of the mapping itself: which master record + version resolved it. */
    @Column(name = "equivalence_master_ref", length = 120)
    private String equivalenceMasterRef;

    @Column(name = "equivalence_master_version")
    private Integer equivalenceMasterVersion;

    // ---- human-acceptance gate (only an ACCEPTED rating may feed the ECRA capital path) ----

    @Column(name = "acceptance_status", nullable = false, length = 20)
    private String acceptanceStatus = ACCEPTANCE_PENDING;

    @Column(name = "accepted_by", length = 120)
    private String acceptedBy;

    @Column(name = "accepted_at")
    private Instant acceptedAt;

    @Column(name = "acceptance_note", length = 500)
    private String acceptanceNote;

    // ---- provenance (figure -> source -> version trace) ----

    @Column(name = "source_system", nullable = false, length = 40)
    private String sourceSystem;      // RATING_AGENCY

    @Column(name = "source_vendor", length = 80)
    private String sourceVendor;      // e.g. simulated-rating-agency / spglobal

    @Column(name = "source_reference", length = 200)
    private String sourceReference;   // idempotency key

    @Column(name = "payload_version", length = 40)
    private String payloadVersion;

    @Column(name = "retrieved_at")
    private Instant retrievedAt;

    /** The vendor's observation as-of instant (when the source stated this was true). */
    @Column(name = "observation_as_of")
    private Instant observationAsOf;

    /** Ingested external data is advisory INPUT, never an authoritative figure. */
    @Column(nullable = false)
    private boolean advisory = true;

    /** Everything the vendor sent that the canonical shape does not model. */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(name = "vendor_extras", length = 4000)
    private Map<String, Object> vendorExtras = new LinkedHashMap<>();

    @CreationTimestamp
    @Column(name = "created_at", updatable = false)
    private Instant createdAt;

    @Column(name = "created_by", length = 120)
    private String createdBy;
}
