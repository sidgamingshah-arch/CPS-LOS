package com.helix.counterparty.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.CounterpartyLifecycleEvent;
import com.helix.counterparty.entity.DealRerateFlag;
import com.helix.counterparty.entity.SegmentReclassification;
import com.helix.counterparty.repo.CounterpartyLifecycleEventRepository;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.DealRerateFlagRepository;
import com.helix.counterparty.repo.SegmentReclassificationRepository;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The TRANSACTIONAL half of the counterparty-lifecycle unit (R10-F): every database write, and
 * nothing else.
 *
 * <p>It is a separate bean from {@link CounterpartyLifecycleService} on purpose. SQLite is
 * single-writer and the Hikari pool holds exactly ONE connection, so a read-write transaction must
 * never be held open across an HTTP call to another service — that would park the service's only
 * connection on a network round trip. The orchestrator therefore does all of its config-service /
 * origination-service reads OUTSIDE any transaction and then calls one method here, which opens a
 * transaction, writes, and commits. (Splitting the beans is also what makes the {@code
 * @Transactional} proxy apply at all: a self-invocation inside one class would bypass it.)</p>
 *
 * <p>{@code AuditService} joins the caller's transaction by design, so every audit stamp below
 * commits atomically with the row it describes.</p>
 */
@Service
public class CounterpartyLifecycleStore {

    /** Audit subject type — matches every other counterparty event, so one trail read shows all. */
    static final String SUBJECT = "Counterparty";
    /** Audit event stamped by {@code CounterpartyService.close} — the closure this unit reads back. */
    static final String CLOSED_EVENT = "COUNTERPARTY_CLOSED";

    /** Default page for the unfiltered cross-obligor flag register (see {@link #searchFlags}). */
    private static final int DEFAULT_FLAG_PAGE = 500;
    /** Hard ceiling a consumer may ask for on that register, however large a {@code limit} it sends. */
    private static final int MAX_FLAG_PAGE = 2000;

    private final CounterpartyRepository counterparties;
    private final SegmentReclassificationRepository reclassifications;
    private final DealRerateFlagRepository flags;
    private final CounterpartyLifecycleEventRepository events;
    private final AuditEventRepository auditEvents;
    private final AuditService audit;

    public CounterpartyLifecycleStore(CounterpartyRepository counterparties,
                                      SegmentReclassificationRepository reclassifications,
                                      DealRerateFlagRepository flags,
                                      CounterpartyLifecycleEventRepository events,
                                      AuditEventRepository auditEvents, AuditService audit) {
        this.counterparties = counterparties;
        this.reclassifications = reclassifications;
        this.flags = flags;
        this.events = events;
        this.auditEvents = auditEvents;
        this.audit = audit;
    }

    /** One flag to raise on approval — derived by the orchestrator from policy + the live book. */
    public record FlagSpec(String applicationRef, String applicationStatus, String flagType) {
    }

    // ---------------------------------------------------------------- reads

    @Transactional(readOnly = true)
    public Counterparty counterparty(Long id) {
        return counterparties.findById(id)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }

    @Transactional(readOnly = true)
    public SegmentReclassification reclassification(Long id) {
        return reclassifications.findById(id)
                .orElseThrow(() -> ApiException.notFound("No segment reclassification: " + id));
    }

    /**
     * The reclassification a row points at, or null when it points at nothing. Unlike
     * {@link #reclassification(Long)} this does NOT 404: a re-rate flag's
     * {@code reclassificationId} is a provenance link, and a caller resolving "who currently
     * asserts this staleness" must degrade rather than fail if the link is absent.
     */
    @Transactional(readOnly = true)
    public SegmentReclassification reclassificationOrNull(Long id) {
        return id == null ? null : reclassifications.findById(id).orElse(null);
    }

    @Transactional(readOnly = true)
    public List<SegmentReclassification> reclassificationsFor(Long counterpartyId) {
        return reclassifications.findByCounterpartyIdOrderByIdDesc(counterpartyId);
    }

    @Transactional(readOnly = true)
    public List<SegmentReclassification> proposalsInFlight(Long counterpartyId) {
        return reclassifications.findByCounterpartyIdAndStatus(counterpartyId, "PROPOSED");
    }

    @Transactional(readOnly = true)
    public List<DealRerateFlag> flagsFor(Long counterpartyId) {
        return flags.findByCounterpartyIdOrderByIdDesc(counterpartyId);
    }

    @Transactional(readOnly = true)
    public List<DealRerateFlag> openFlagsFor(Long counterpartyId) {
        return flags.findByCounterpartyIdAndStatus(counterpartyId, "OPEN");
    }

    /**
     * The cross-obligor staleness register, newest-first, BOUNDED and FULLY REACHABLE.
     *
     * <p>A read with no {@code applicationRef} spans every obligor in the book, and the register
     * grows with every reclassification over every obligor, so the unfiltered form takes a page
     * rather than materialising the whole table on this service's single SQLite connection — the
     * same discipline helix-common's audit reads apply ({@code findTop200…} /
     * {@code findTop1000…}). A request scoped to one application is naturally bounded and is
     * returned whole.</p>
     *
     * <p><b>Paged, not truncated.</b> {@code page} is what makes the bound honest: this register is
     * the surface risk/origination consult to learn a deal's rating basis is stale, so a consumer
     * that received a silently clipped first page would conclude the deals it never saw are NOT
     * stale — a bound that lies in exactly the unsafe direction. With {@code page} the whole
     * register is walkable (0, 1, 2 … until a short page comes back) while no single query is
     * unbounded. Ordering is by descending id, which is stable for this table: rows are only ever
     * appended, re-pointed or cleared in place, never renumbered.</p>
     */
    @Transactional(readOnly = true)
    public List<DealRerateFlag> searchFlags(String applicationRef, String status, Integer limit,
                                            Integer page) {
        if (applicationRef != null && !applicationRef.isBlank()) {
            return flags.findByApplicationRefOrderByIdDesc(applicationRef.trim()).stream()
                    .filter(f -> status == null || status.isBlank() || status.equalsIgnoreCase(f.getStatus()))
                    .toList();
        }
        int cap = limit == null || limit <= 0
                ? DEFAULT_FLAG_PAGE : Math.min(limit, MAX_FLAG_PAGE);
        int index = page == null || page < 0 ? 0 : page;
        Pageable window = PageRequest.of(index, cap, Sort.by(Sort.Direction.DESC, "id"));
        return (status == null || status.isBlank())
                ? flags.findAll(window).getContent()
                // Locale.ROOT, not the default locale: a Turkish-locale JVM would fold "STATUS"
                // through a dotted capital I and match nothing.
                : flags.findByStatus(status.trim().toUpperCase(Locale.ROOT), window);
    }

    @Transactional(readOnly = true)
    public DealRerateFlag flag(Long id) {
        return flags.findById(id).orElseThrow(() -> ApiException.notFound("No re-rate flag: " + id));
    }

    @Transactional(readOnly = true)
    public List<CounterpartyLifecycleEvent> eventsFor(Long counterpartyId) {
        return events.findByCounterpartyIdOrderByOccurredAtDesc(counterpartyId);
    }

    /**
     * The counterparty's audit trail (newest first). Used to recover the CLOSURE — who closed the
     * relationship and why — because {@code CounterpartyService.close} records that only on the
     * append-only trail, and this unit does not modify that service. Same technique as
     * {@code CreatedByBackfill}, which recovers a record's creator the same way.
     */
    @Transactional(readOnly = true)
    public List<AuditEvent> trail(String reference) {
        return auditEvents.findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(SUBJECT, reference);
    }

    // ---------------------------------------------------------------- writes

    /** Persist a PROPOSED reclassification (maker side) + its history row + audit stamp. */
    @Transactional
    public SegmentReclassification propose(Counterparty cp, String toSegment, String reason, String actor,
                                           Map<String, Object> dealSnapshot, boolean dealBookAvailable) {
        // Re-assert the one-proposal-in-flight invariant INSIDE the transaction, as approve/reject
        // re-assert theirs. The orchestrator checks it before its origination-service read, and a
        // second maker can slip a proposal in during that round trip; two PROPOSED rows would then
        // both be approvable, and the second approval's "re-point the existing OPEN flag" step
        // (which takes the FIRST open flag per application+type) would leave a duplicate flag
        // pointing at a superseded target.
        if (!reclassifications.findByCounterpartyIdAndStatus(cp.getId(), "PROPOSED").isEmpty()) {
            throw ApiException.conflict("A segment reclassification is already awaiting approval for "
                    + cp.getReference() + " — decide it before proposing another");
        }
        SegmentReclassification r = new SegmentReclassification();
        r.setCounterpartyId(cp.getId());
        r.setCounterpartyRef(cp.getReference());
        r.setFromSegment(cp.getSegment());
        r.setToSegment(toSegment);
        r.setReason(reason);
        r.setStatus("PROPOSED");
        r.setProposedBy(actor);
        r.setProposedAt(Instant.now());
        r.getAffectedDeals().putAll(dealSnapshot);
        r.setDealBookVisibility(dealBookAvailable ? "LIVE" : "UNAVAILABLE");
        SegmentReclassification saved = reclassifications.save(r);

        writeEvent(cp, "SEGMENT_RECLASS_PROPOSED", cp.getSegment(), toSegment, reason, actor,
                Map.of("reclassificationId", saved.getId(), "dealsAssessed", dealSnapshot.size(),
                        "dealBookVisibility", saved.getDealBookVisibility()));
        audit.human(actor, "SEGMENT_RECLASS_PROPOSED", SUBJECT, cp.getReference(),
                ("Proposed segment reclassification %s -> %s: %s")
                        .formatted(nz(cp.getSegment()), toSegment, reason),
                Map.of("reclassificationId", saved.getId(), "fromSegment", nz(cp.getSegment()),
                        "toSegment", toSegment, "dealsAssessed", dealSnapshot.size()));
        return saved;
    }

    /**
     * Apply an APPROVED reclassification: move the segment, raise the deal flags, write history.
     *
     * <p>What it deliberately does NOT do: touch a rating, a spread, a capital number or a price.
     * Those live in risk-service and stay byte-identical; the flags are the signal that a human
     * must re-run them.</p>
     */
    @Transactional
    public SegmentReclassification approve(Long reclassId, Long counterpartyId, String actor, String note,
                                            List<FlagSpec> specs) {
        SegmentReclassification r = reclassification(reclassId);
        // Re-assert the in-transaction invariants: another approver may have decided this proposal
        // between the orchestrator's checks and this commit.
        if (!"PROPOSED".equals(r.getStatus())) {
            throw ApiException.conflict("Segment reclassification " + reclassId + " is already "
                    + r.getStatus());
        }
        if (!r.getCounterpartyId().equals(counterpartyId)) {
            throw ApiException.notFound("Segment reclassification " + reclassId
                    + " does not belong to counterparty " + counterpartyId);
        }
        Counterparty cp = counterparty(counterpartyId);
        String from = cp.getSegment();

        int raised = 0;
        for (FlagSpec spec : specs) {
            // A second reclassification while a flag from the FIRST is still OPEN must not be a
            // silent no-op: the deal's basis is now stale against the NEWEST segment, and a flag
            // still naming the superseded target would be cleared by an analyst who re-rated
            // against that target. So an existing OPEN flag is RE-POINTED, not skipped.
            //
            // fromSegment is deliberately NOT re-pointed: it is the last segment this register
            // knows the deal was actually rated/spread under, so preserving it keeps the whole
            // staleness span (A -> C) visible for a chained A -> B -> C move. A flag that was
            // already CLEARED is not found here, so the next move correctly opens a fresh flag
            // whose fromSegment is the segment the deal was re-rated under.
            List<DealRerateFlag> open = flags.findByApplicationRefAndFlagTypeAndStatus(
                    spec.applicationRef(), spec.flagType(), "OPEN");
            boolean refresh = !open.isEmpty();
            DealRerateFlag f = refresh ? open.get(0) : new DealRerateFlag();
            String basisSegment = refresh ? f.getFromSegment() : from;
            if (!refresh) {
                f.setCounterpartyId(cp.getId());
                f.setCounterpartyRef(cp.getReference());
                f.setApplicationRef(spec.applicationRef());
                f.setFlagType(spec.flagType());
                f.setStatus("OPEN");
                f.setFromSegment(from);
                f.setRaisedBy(actor);          // who/when the staleness FIRST arose is preserved
                f.setRaisedAt(Instant.now());
            }
            f.setApplicationStatus(spec.applicationStatus());
            f.setToSegment(r.getToSegment());
            f.setReason(("Obligor segment reclassified %s -> %s (reclassification #%d): the scoring "
                    + "model and financial template resolve per segment, so this deal's basis is stale")
                    .formatted(nz(basisSegment), r.getToSegment(), r.getId()));
            f.setReclassificationId(r.getId());
            flags.save(f);
            raised++;
            audit.engine(refresh ? "RERATE_FLAG_REFRESHED" : "RERATE_FLAG_RAISED", SUBJECT,
                    cp.getReference(),
                    ("%s flag %s on deal %s (status %s) after segment reclassification %s -> %s")
                            .formatted(spec.flagType(), refresh ? "re-pointed" : "raised",
                                    spec.applicationRef(), nz(spec.applicationStatus()),
                                    nz(from), r.getToSegment()),
                    Map.of("applicationRef", spec.applicationRef(), "flagType", spec.flagType(),
                            "applicationStatus", nz(spec.applicationStatus()),
                            "reclassificationId", r.getId(), "refreshed", refresh,
                            "basisSegment", nz(basisSegment)));
        }

        cp.setSegment(r.getToSegment());
        cp.setLastActivityAt(Instant.now());
        counterparties.save(cp);

        r.setStatus("APPROVED");
        r.setDecidedBy(actor);
        r.setDecidedAt(Instant.now());
        r.setDecisionNote(note);
        r.setFlagsRaised(raised);            // raised OR re-pointed — see the loop above
        SegmentReclassification saved = reclassifications.save(r);

        writeEvent(cp, "SEGMENT_RECLASS_APPROVED", from, r.getToSegment(), r.getReason(), actor,
                Map.of("reclassificationId", r.getId(), "proposedBy", r.getProposedBy(),
                        "flagsRaised", raised, "decisionNote", nz(note)));
        audit.human(actor, "SEGMENT_RECLASS_APPROVED", SUBJECT, cp.getReference(),
                ("Segment reclassified %s -> %s (proposed by %s); %d deal flag(s) raised/re-pointed "
                        + "for re-rating/review — no authoritative rating, capital or price was changed")
                        .formatted(nz(from), r.getToSegment(), r.getProposedBy(), raised),
                Map.of("reclassificationId", r.getId(), "fromSegment", nz(from),
                        "toSegment", r.getToSegment(), "proposedBy", r.getProposedBy(),
                        "flagsRaised", raised, "authoritativeFiguresChanged", false));
        return saved;
    }

    @Transactional
    public SegmentReclassification reject(Long reclassId, Long counterpartyId, String actor, String note) {
        SegmentReclassification r = reclassification(reclassId);
        if (!"PROPOSED".equals(r.getStatus())) {
            throw ApiException.conflict("Segment reclassification " + reclassId + " is already "
                    + r.getStatus());
        }
        if (!r.getCounterpartyId().equals(counterpartyId)) {
            throw ApiException.notFound("Segment reclassification " + reclassId
                    + " does not belong to counterparty " + counterpartyId);
        }
        Counterparty cp = counterparty(counterpartyId);
        r.setStatus("REJECTED");
        r.setDecidedBy(actor);
        r.setDecidedAt(Instant.now());
        r.setDecisionNote(note);
        SegmentReclassification saved = reclassifications.save(r);

        writeEvent(cp, "SEGMENT_RECLASS_REJECTED", cp.getSegment(), r.getToSegment(), r.getReason(), actor,
                Map.of("reclassificationId", r.getId(), "proposedBy", r.getProposedBy(),
                        "decisionNote", nz(note)));
        audit.human(actor, "SEGMENT_RECLASS_REJECTED", SUBJECT, cp.getReference(),
                ("Segment reclassification to %s rejected (proposed by %s): %s")
                        .formatted(r.getToSegment(), r.getProposedBy(), nz(note)),
                Map.of("reclassificationId", r.getId(), "proposedBy", r.getProposedBy(),
                        "toSegment", r.getToSegment()));
        return saved;
    }

    /**
     * Reopen a CLOSED obligor for new business — the relending transition. The only place in the
     * platform that moves {@code lifecycleStatus} out of the CLOSED terminal, and it records the
     * named human, the reason and the closure category it was cleared against.
     */
    @Transactional
    public Counterparty reopen(Long counterpartyId, String reason, String note, String actor,
                               String closureCategory, String closedBy,
                               java.util.Collection<String> reopenableStatuses,
                               String overrideJustification) {
        Counterparty cp = counterparty(counterpartyId);
        String from = cp.getLifecycleStatus();
        // Re-checked inside the transaction against the SAME config list the service gated on — a
        // concurrent reopen may have won the race, and hardcoding "CLOSED" here would contradict an
        // admin who added another status to RELEND_POLICY.reopenableLifecycleStatuses.
        if (reopenableStatuses.stream().noneMatch(s -> s != null && s.equalsIgnoreCase(from))) {
            throw ApiException.conflict("Counterparty " + cp.getReference() + " is " + nz(from)
                    + " — relending applies only to " + reopenableStatuses);
        }
        // recordType is NOT promoted here: credit initiation (prospect -> obligor, maker-checker) is
        // the only path to OBLIGOR, and relending must not become a second one.
        if (!"OBLIGOR".equals(cp.getRecordType())) {
            throw ApiException.conflict("Only an OBLIGOR may be relent to; " + cp.getReference()
                    + " is " + nz(cp.getRecordType()) + " — use the credit-initiation flow");
        }
        cp.setLifecycleStatus("ACTIVE");
        cp.setReopenedBy(actor);
        cp.setReopenedAt(Instant.now());
        cp.setReopenReason(reason);
        cp.setLastActivityAt(Instant.now());
        Counterparty saved = counterparties.save(cp);

        boolean overridden = overrideJustification != null && !overrideJustification.isBlank();
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("closureCategory", nz(closureCategory));
        detail.put("closedBy", nz(closedBy));
        detail.put("closerRecorded", closedBy != null && !closedBy.isBlank());
        detail.put("reason", reason);
        detail.put("note", nz(note));
        detail.put("fromStatus", from);
        detail.put("toStatus", "ACTIVE");
        detail.put("closureBlockOverridden", overridden);
        detail.put("overrideJustification", nz(overrideJustification));

        writeEvent(saved, "COUNTERPARTY_REOPENED", from, "ACTIVE", reason, actor, detail);
        audit.human(actor, "COUNTERPARTY_REOPENED", SUBJECT, saved.getReference(),
                ("Closed obligor reopened for new business (closure category %s, closed by %s)%s: %s")
                        .formatted(nz(closureCategory), nz(closedBy),
                                overridden ? " OVERRIDING the closure-category block" : "", reason),
                detail);
        return saved;
    }

    /** Human clears a re-rate flag once the deal has actually been re-rated / re-spread / reviewed. */
    @Transactional
    public DealRerateFlag clearFlag(Long flagId, String note, String actor) {
        DealRerateFlag f = flag(flagId);
        if (!"OPEN".equals(f.getStatus())) {
            throw ApiException.conflict("Re-rate flag " + flagId + " is already " + f.getStatus());
        }
        f.setStatus("CLEARED");
        f.setClearedBy(actor);
        f.setClearedAt(Instant.now());
        f.setClearNote(note);
        DealRerateFlag saved = flags.save(f);
        audit.human(actor, "RERATE_FLAG_CLEARED", SUBJECT, f.getCounterpartyRef(),
                ("%s flag on deal %s cleared: %s").formatted(f.getFlagType(), f.getApplicationRef(), note),
                Map.of("flagId", flagId, "applicationRef", f.getApplicationRef(),
                        "flagType", f.getFlagType(), "note", note));
        return saved;
    }

    // ---------------------------------------------------------------- helpers

    private void writeEvent(Counterparty cp, String eventType, String from, String to, String reason,
                            String actor, Map<String, Object> detail) {
        CounterpartyLifecycleEvent e = new CounterpartyLifecycleEvent();
        e.setCounterpartyId(cp.getId());
        e.setCounterpartyRef(cp.getReference());
        e.setEventType(eventType);
        e.setFromValue(from);
        e.setToValue(to);
        e.setReason(reason);
        e.setActor(actor);
        e.setActorType("HUMAN");
        e.setOccurredAt(Instant.now());
        Map<String, Object> d = new LinkedHashMap<>(detail);
        e.setDetail(d);
        events.save(e);
    }

    static String nz(String s) {
        return s == null ? "" : s;
    }
}
