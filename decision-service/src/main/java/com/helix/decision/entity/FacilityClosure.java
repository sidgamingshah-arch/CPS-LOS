package com.helix.decision.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;
import java.util.Map;

/**
 * Theme Q A2: the closure of one facility. REQUESTED by one person, APPROVED or REJECTED by a DIFFERENT one; on
 * approval the facility's limit is cancelled through limit-service's facility-closure door and the readiness checks
 * as read at approval are kept. At most one REQUESTED / APPROVED closure per facility. Reason REPAID (A2), SETTLED
 * (A3) or RESTRUCTURED (A5).
 */
@Entity
@Table(name = "facility_closures")
@Getter
@Setter
public class FacilityClosure {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 40)
    private String closureRef;                 // FCL-<id>

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false, length = 20)
    private String reason;                     // REPAID | SETTLED | RESTRUCTURED

    @Column(nullable = false, length = 20)
    private String status;                     // REQUESTED | APPROVED | REJECTED

    private Long settlementAmendmentId;

    /** Theme Q A5 (decision V99.8.274): the restructure link a RESTRUCTURED closure cites, and its restructuring deal. */
    private Long restructureLinkId;

    @Column(length = 60)
    private String restructuringApplicationReference;

    @Column(length = 400)
    private String note;

    @Column(length = 8)
    private String currency;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    @Column(nullable = false)
    private Instant requestedAt;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 400)
    private String decisionNote;

    @Column(length = 40)
    private String limitCancellationRef;

    /**
     * When the approval's call to limit-service's closure door failed without an answer (an outage, a timeout, a 5xx):
     * limit-service may still have cancelled, or may yet cancel, the limit under this closure. A reject waits out the
     * in-doubt window and then settles it from limit-service's cancellations; a completed approval clears it (V99.8.330).
     */
    private Instant limitInDoubtAt;

    @jakarta.persistence.Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 20000)
    private Map<String, Object> checks;        // the readiness as read at request, then at approval
}
