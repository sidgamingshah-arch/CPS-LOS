package com.helix.counterparty.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.model.Enums;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.ConfigMasterClient;
import com.helix.counterparty.client.DealClient;
import com.helix.counterparty.client.LifecycleConfigClient;
import com.helix.counterparty.dto.Dtos.ProfileCompleteness;
import com.helix.counterparty.dto.LifecycleDtos.AffectedDeal;
import com.helix.counterparty.dto.LifecycleDtos.ClearFlagRequest;
import com.helix.counterparty.dto.LifecycleDtos.ClosureAssessment;
import com.helix.counterparty.dto.LifecycleDtos.DecisionRequest;
import com.helix.counterparty.dto.LifecycleDtos.LifecycleEventView;
import com.helix.counterparty.dto.LifecycleDtos.LifecycleHistoryView;
import com.helix.counterparty.dto.LifecycleDtos.NewBusinessEligibility;
import com.helix.counterparty.dto.LifecycleDtos.ReclassifyRequest;
import com.helix.counterparty.dto.LifecycleDtos.ReclassificationView;
import com.helix.counterparty.dto.LifecycleDtos.RelendRequest;
import com.helix.counterparty.dto.LifecycleDtos.RerateFlagView;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.CounterpartyLifecycleEvent;
import com.helix.counterparty.entity.DealRerateFlag;
import com.helix.counterparty.entity.SegmentReclassification;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Counterparty lifecycle governance (R10-F): SEGMENT RECLASSIFICATION under maker-checker, and
 * RELENDING to a closed obligor through a gated reopen.
 *
 * <h4>Why segment reclassification is credit-consequential</h4>
 * config-service's {@code ModelResolveService} selects the scoring model
 * ({@code MODEL_DEFINITION}) AND the financial template ({@code FINANCIAL_TEMPLATE}) from the
 * (jurisdiction, sector, segment) triple; the segment is stamped on risk-service's {@code Rating};
 * and the {@code BORROWER_PROFILE_POLICY} that gates CDD sign-off resolves per jurisdiction+segment.
 * Changing a segment therefore changes which scorecard and which chart of accounts apply.
 *
 * <p><b>So reclassification never re-grades the book.</b> On approval the segment moves and every
 * affected deal is FLAGGED for re-rating / re-spreading / review. The authoritative rating, capital
 * and pricing of record in risk-service are not read, not recomputed and not touched — a named human
 * re-runs them and clears the flag. The e2e asserts modelGrade / finalGrade / PD / RWA /
 * capitalRequired / recommendedRate are byte-identical across the reclassification.</p>
 *
 * <h4>The refusal rule (data, in SEGMENT_RECLASS_POLICY — not a code branch)</h4>
 * <ul>
 *   <li>Refused 409 while any deal sits in a {@code blockingApplicationStatuses} state (shipped:
 *       {@code PENDING_APPROVAL}) — the approver is weighing a rating and a spread derived from the
 *       current segment; pulling it out from under them would invalidate the paper in front of them
 *       with no signal. Decide or withdraw the deal first.</li>
 *   <li>Deals already DECIDED ({@code reviewApplicationStatuses}) do NOT refuse it: the approved
 *       rating of record stands and a REVIEW flag is raised for the next credit review.</li>
 *   <li>Pre-decision deals ({@code rerateApplicationStatuses}, and any unlisted status) raise
 *       RE_RATE + RE_SPREAD.</li>
 *   <li>Refused 409 unless the counterparty is an ACTIVE OBLIGOR — which is also how "a CLOSED
 *       obligor cannot be used for new business until it is relent to" is enforced here.</li>
 * </ul>
 *
 * <h4>Threading model</h4>
 * Every config-service / origination-service read happens in THIS class, outside any transaction;
 * the writes are one call into {@link CounterpartyLifecycleStore}. SQLite is single-writer with a
 * one-connection pool, so a transaction must never be held open across an HTTP round trip.
 */
@Service
public class CounterpartyLifecycleService {

    private static final Logger log = LoggerFactory.getLogger(CounterpartyLifecycleService.class);

    private static final String OBLIGOR = "OBLIGOR";
    private static final String CLOSED = "CLOSED";

    private final CounterpartyLifecycleStore store;
    private final LifecycleConfigClient lifecycleConfig;
    private final ConfigMasterClient config;
    private final DealClient deals;
    private final BorrowerProfileService profiles;
    private final ActorDirectory roles;

    public CounterpartyLifecycleService(CounterpartyLifecycleStore store,
                                        LifecycleConfigClient lifecycleConfig, ConfigMasterClient config,
                                        DealClient deals, BorrowerProfileService profiles,
                                        ActorDirectory roles) {
        this.store = store;
        this.lifecycleConfig = lifecycleConfig;
        this.config = config;
        this.deals = deals;
        this.profiles = profiles;
        this.roles = roles;
    }

    // ======================================================= segment reclassification (maker)

    public ReclassificationView propose(Long counterpartyId, ReclassifyRequest req, String actor) {
        Counterparty cp = store.counterparty(counterpartyId);
        Map<String, Object> policy = lifecycleConfig.segmentReclassPolicy(cp.getJurisdiction());
        requireReclassifiable(cp, policy);

        String target = normaliseSegment(req.toSegment());
        validateTargetSegment(target);
        if (target.equalsIgnoreCase(nz(cp.getSegment()))) {
            throw ApiException.conflict("Counterparty " + cp.getReference() + " is already segment "
                    + target);
        }
        String reason = requireReason(req.reason(), "A reclassification reason is required");
        if (!store.proposalsInFlight(counterpartyId).isEmpty()) {
            throw ApiException.conflict("A segment reclassification is already awaiting approval for "
                    + cp.getReference() + " — decide it before proposing another");
        }

        DealClient.Book book = deals.forCounterparty(cp.getReference());
        List<AffectedDeal> affected = assess(book, policy);
        refuseOnBlockingDeals(cp, affected, policy);

        Map<String, Object> profileImpact = profileImpact(cp, target);
        List<String> warnings = warnings(cp, target, book, affected, profileImpact);

        SegmentReclassification saved = store.propose(cp, target, reason, actor,
                snapshot(affected), book.available());
        return view(saved, affected, warnings, profileImpact);
    }

    // ==================================================== segment reclassification (checker)

    public ReclassificationView approve(Long counterpartyId, Long reclassId, DecisionRequest req,
                                        String actor) {
        SegmentReclassification r = requireProposal(counterpartyId, reclassId);
        Counterparty cp = store.counterparty(counterpartyId);
        Map<String, Object> policy = lifecycleConfig.segmentReclassPolicy(cp.getJurisdiction());

        // SoD FIRST, so a self-approval always reports the segregation failure rather than a role
        // failure (the two are different problems and the message has to say which).
        requireDifferentHuman(actor, r.getProposedBy(),
                "the segment reclassification approval must be a different named human than the "
                        + "proposer");
        requireApproverRole(actor, policy, "approve a segment reclassification");
        requireReclassifiable(cp, policy);

        DealClient.Book book = deals.forCounterparty(cp.getReference());
        if (!book.available() && bool(policy, "requireDealBookVisibility", true)) {
            // Fail-CLOSED: we cannot flag deals we cannot see, and an unflagged deal silently
            // carrying a superseded segment is exactly what this workflow exists to prevent.
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Cannot approve the segment reclassification for " + cp.getReference()
                            + ": origination-service is unreachable, so the affected deals cannot be "
                            + "flagged for re-rating. Retry when the deal book is readable.");
        }
        List<AffectedDeal> affected = assess(book, policy);
        refuseOnBlockingDeals(cp, affected, policy);

        List<CounterpartyLifecycleStore.FlagSpec> specs = flagSpecs(affected, policy);
        SegmentReclassification saved = store.approve(reclassId, counterpartyId, actor, req == null ? null
                : req.note(), specs);
        return view(saved, affected, List.of(), profileImpact(store.counterparty(counterpartyId), null));
    }

    public ReclassificationView reject(Long counterpartyId, Long reclassId, DecisionRequest req,
                                       String actor) {
        SegmentReclassification r = requireProposal(counterpartyId, reclassId);
        Counterparty cp = store.counterparty(counterpartyId);
        Map<String, Object> policy = lifecycleConfig.segmentReclassPolicy(cp.getJurisdiction());
        requireDifferentHuman(actor, r.getProposedBy(),
                "the segment reclassification decision must be a different named human than the "
                        + "proposer");
        requireApproverRole(actor, policy, "decide a segment reclassification");
        SegmentReclassification saved = store.reject(reclassId, counterpartyId, actor,
                req == null ? null : req.note());
        return view(saved, deserialiseSnapshot(saved), List.of(), Map.of());
    }

    public List<ReclassificationView> reclassifications(Long counterpartyId) {
        store.counterparty(counterpartyId);      // 404 for an unknown counterparty
        return store.reclassificationsFor(counterpartyId).stream()
                .map(r -> view(r, deserialiseSnapshot(r), List.of(), Map.of()))
                .toList();
    }

    // ======================================================= relending to a closed obligor

    /**
     * Reopen a CLOSED obligor for new business. Gated on, in order: the lifecycle state, that the
     * record is an OBLIGOR, the CLOSURE CATEGORY (from RELEND_POLICY — a fraud / negative-list /
     * sanctions closure is refused, passable only by an actor in {@code overrideAuthorityRoles} with
     * a recorded justification, see {@link #authoriseClosureOverride}), maker-checker against the
     * human who closed it, the approver's role, and the KYC / borrower-profile freshness the
     * existing re-KYC + BORROWER_PROFILE_POLICY machinery already defines.
     */
    public LifecycleHistoryView relend(Long counterpartyId, RelendRequest req, String actor) {
        Counterparty cp = store.counterparty(counterpartyId);
        Map<String, Object> policy = lifecycleConfig.relendPolicy(cp.getJurisdiction());
        String reason = requireReason(req.reason(), "A relending reason is required");

        List<String> reopenable = strings(policy, "reopenableLifecycleStatuses");
        if (!containsCi(reopenable, cp.getLifecycleStatus())) {
            throw ApiException.conflict("Counterparty " + cp.getReference() + " is "
                    + nz(cp.getLifecycleStatus()) + " — relending applies only to " + reopenable);
        }
        if (!OBLIGOR.equals(cp.getRecordType())) {
            throw ApiException.conflict("Only an OBLIGOR may be relent to; " + cp.getReference()
                    + " is " + nz(cp.getRecordType())
                    + " — relending is not a second path to obligor status");
        }

        ClosureAssessment closure = assessClosure(cp, policy, store.trail(cp.getReference()));
        // Hard, config-driven block FIRST — before SoD — so a forbidden closure is refused
        // regardless of who asks (same ordering as the negative-list block on obligor approval).
        String override = closure.reopenForbidden()
                ? authoriseClosureOverride(cp, closure, policy, req, actor) : null;
        if (bool(policy, "requireCloserDistinctFromReopener", true)
                && closure.closedBy() != null && !closure.closedBy().isBlank()) {
            // Only enforceable when a closer is actually recorded. A closure with NO
            // COUNTERPARTY_CLOSED audit event (an imported book, or an in-place upgrade predating
            // the trail) is already refused above unless an admin set
            // uncategorisedClosureReopenable — decoupling the two knobs, which used to be an
            // undocumented dependency: relaxing one could not take effect without relaxing the other.
            requireDifferentHuman(actor, closure.closedBy(),
                    "the human who closed this relationship may not also reopen it for new business");
        }
        requireApproverRole(actor, policy, "reopen a closed obligor for new business");

        List<String> blockers = freshnessBlockers(cp, policy);
        if (!blockers.isEmpty()) {
            throw ApiException.conflict("Cannot relend to " + cp.getReference()
                    + " until the profile/KYC preconditions are met — " + String.join("; ", blockers));
        }

        store.reopen(counterpartyId, reason, req.note(), actor, closure.category(),
                closure.closedBy(), reopenable, override);
        return history(counterpartyId);
    }

    /**
     * The escape hatch for a closure-category block, and the reason keyword classification is
     * allowed to stay a heuristic.
     *
     * <p>Classifying a free-text close reason by keyword is inherently approximate: it cannot read
     * negation ("no sanctions issues found") and cannot know that an abbreviation in a company name
     * is not a list reference. Without a way out, one misclassification would make a relationship
     * permanently un-relendable, and the only lever would be loosening a GLOBAL policy list to
     * unblock one obligor — the wrong operational move.</p>
     *
     * <p>So the block is passable, in the platform's own idiom for "a hard stop a sufficiently
     * senior named human may pass with reasons" (CAD deviations, pricing exceptions): the actor must
     * hold a role in {@code RELEND_POLICY.overrideAuthorityRoles} (shipped as CRO +
     * CREDIT_COMMITTEE only; an EMPTY list means no override is possible at all — fail-closed by
     * default), must supply a justification, and the override is stamped on the lifecycle history
     * and the audit trail as an override. It never widens the policy for anyone else.</p>
     *
     * @return the justification to record, never null
     */
    private String authoriseClosureOverride(Counterparty cp, ClosureAssessment closure,
                                            Map<String, Object> policy, RelendRequest req,
                                            String actor) {
        List<String> authority = strings(policy, "overrideAuthorityRoles");
        if (!req.overrideClosureBlock()) {
            throw ApiException.conflict("Relending to " + cp.getReference() + " is refused: "
                    + closure.basis()
                    + (authority.isEmpty() ? "" : ". An actor holding one of " + authority
                    + " may pass this block by setting overrideClosureBlock with a justification"));
        }
        if (authority.isEmpty()) {
            throw ApiException.forbiddenAutonomy("The closure-category block on " + cp.getReference()
                    + " cannot be overridden: RELEND_POLICY.overrideAuthorityRoles is empty, so no "
                    + "role is authorised to pass it");
        }
        Set<String> held = roles.rolesFor(actor);
        // Unlike the ordinary approver gate, an unroled actor or a directory outage may NOT pass
        // this: overriding a fraud/sanctions closure block is the strongest action in this unit, so
        // it fails CLOSED when the directory cannot positively authorise the actor.
        if (held == null || held.isEmpty() || held.stream().noneMatch(h -> containsCi(authority, h))) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' is not authorised to override "
                    + "a " + closure.category() + " closure block (needs one of " + authority
                    + ", has " + (held == null ? "an unavailable directory" : held)
                    + ") — see RELEND_POLICY.overrideAuthorityRoles");
        }
        String justification = req.overrideJustification();
        if (justification == null || justification.isBlank()) {
            throw ApiException.badRequest("Overriding a " + closure.category()
                    + " closure block requires an overrideJustification — it is the only record of "
                    + "why the block was passed");
        }
        return justification.trim();
    }

    // ======================================================= read surfaces

    public LifecycleHistoryView history(Long counterpartyId) {
        Counterparty cp = store.counterparty(counterpartyId);
        List<AuditEvent> trail = store.trail(cp.getReference());
        // Merged newest-first over the ACTUAL Instant, not over its rendered string: two
        // Instant.toString() values with different fractional-second precision do not compare
        // lexicographically in chronological order ('.' sorts before 'Z').
        List<Timed> timed = new ArrayList<>();
        for (CounterpartyLifecycleEvent e : store.eventsFor(counterpartyId)) {
            timed.add(new Timed(e.getOccurredAt(), new LifecycleEventView(e.getId(),
                    e.getCounterpartyRef(), e.getEventType(), e.getFromValue(), e.getToValue(),
                    e.getReason(), e.getActor(), e.getActorType(), str(e.getOccurredAt()),
                    "PERSISTED", e.getDetail() == null ? Map.of() : e.getDetail())));
        }
        timed.addAll(auditDerivedEvents(cp, trail));
        timed.sort(Comparator.comparing(Timed::at,
                Comparator.nullsLast(Comparator.reverseOrder())));
        List<LifecycleEventView> events = timed.stream().map(Timed::view).toList();

        // The already-loaded trail is handed to the eligibility read: closure categorisation is
        // derived from the SAME trail this history renders, and re-fetching it would both cost a
        // second query and open the door to the two answers disagreeing.
        List<ReclassificationView> reclasses = store.reclassificationsFor(counterpartyId).stream()
                .map(r -> view(r, deserialiseSnapshot(r), List.of(), Map.of()))
                .toList();
        return new LifecycleHistoryView(cp.getId(), cp.getReference(), cp.getLegalName(),
                cp.getRecordType(), cp.getLifecycleStatus(), cp.getSegment(),
                eligibilityOf(cp, trail), events, reclasses,
                store.openFlagsFor(counterpartyId).stream().map(this::flagView).toList());
    }

    public NewBusinessEligibility eligibility(Long counterpartyId) {
        Counterparty cp = store.counterparty(counterpartyId);
        return eligibilityOf(cp, store.trail(cp.getReference()));
    }

    public List<RerateFlagView> flagsForCounterparty(Long counterpartyId) {
        store.counterparty(counterpartyId);
        return store.flagsFor(counterpartyId).stream().map(this::flagView).toList();
    }

    public List<RerateFlagView> searchFlags(String applicationRef, String status, Integer limit,
                                            Integer page) {
        return store.searchFlags(applicationRef, status, limit, page).stream()
                .map(this::flagView).toList();
    }

    /**
     * Human clears a flag once the deal has actually been re-rated / re-spread / reviewed.
     *
     * <p><b>Gated, because the flag is the only mitigation this unit has.</b> A reclassification
     * deliberately leaves the authoritative rating alone and raises a flag instead; if anyone could
     * clear the flag, the whole control would reduce to a row that gets tidied away and the deal
     * would carry a superseded scorecard basis with nothing left to say so. So clearing is
     * role-gated from {@code SEGMENT_RECLASS_POLICY.flagClearRoles} and segregated from the human
     * whose approval asserted the staleness — that approver asserting "and I have also re-run it"
     * is exactly the self-review the maker-checker on the reclassification exists to prevent.</p>
     *
     * <p>The segregation is against the approver of the reclassification the flag CURRENTLY points
     * at, not against {@code raisedBy}. A chained reclassification RE-POINTS an open flag at the
     * newest target while deliberately preserving {@code raisedBy} (who/when the staleness first
     * arose), so after a second move {@code raisedBy} names an approver who no longer owns the
     * assertion — segregating against it would refuse the wrong human and admit the right one.</p>
     */
    public RerateFlagView clearFlag(Long flagId, ClearFlagRequest req, String actor) {
        String note = requireReason(req == null ? null : req.note(),
                "A note is required to clear a re-rate flag — it records what was re-run");
        DealRerateFlag flag = store.flag(flagId);
        Counterparty cp = store.counterparty(flag.getCounterpartyId());
        Map<String, Object> policy = lifecycleConfig.segmentReclassPolicy(cp.getJurisdiction());
        requireDifferentHuman(actor, currentAsserterOf(flag),
                "the human whose reclassification approval put this flag on the deal may not also "
                        + "clear it — clearing it asserts the deal was re-rated / re-spread / reviewed");
        requireApproverRole(actor, policy, "flagClearRoles", "clear a re-rate flag");
        return flagView(store.clearFlag(flagId, note, actor));
    }

    /**
     * The named human who currently asserts this flag: the approver of the reclassification it
     * points at, falling back to {@code raisedBy} when that link cannot be resolved (an approver is
     * always recorded on an APPROVED reclassification, so the fallback is for a broken link only —
     * and it must be a real name, because {@link #requireDifferentHuman} refuses outright when no
     * maker is recorded rather than letting the segregation lapse).
     */
    private String currentAsserterOf(DealRerateFlag flag) {
        SegmentReclassification r = store.reclassificationOrNull(flag.getReclassificationId());
        if (r != null && r.getDecidedBy() != null && !r.getDecidedBy().isBlank()) {
            return r.getDecidedBy();
        }
        return flag.getRaisedBy();
    }

    // ======================================================= eligibility / closure assessment

    /**
     * Deterministic "may this counterparty take on new business?" gate. Read-only; no figure is
     * computed or touched.
     *
     * <p><b>Scope of enforcement, stated precisely.</b> counterparty-service refuses every
     * new-business act it OWNS on an ineligible counterparty (a segment reclassification on a
     * CLOSED obligor is refused 409 — see {@link #requireReclassifiable}), and PUBLISHES this read
     * so the deal-booking services can gate on it. It does not itself block
     * {@code POST /api/applications} in origination-service: that path is owned elsewhere and is not
     * yet wired to this read, so a caller that ignores the gate can still create an application
     * against a CLOSED obligor. Publishing a read rather than writing into another service's tables
     * is deliberate — the counterparty lifecycle is counterparty data — but the consuming call site
     * is the remaining half of the control and is NOT delivered by this unit.</p>
     */
    private NewBusinessEligibility eligibilityOf(Counterparty cp, List<AuditEvent> trail) {
        Map<String, Object> policy = lifecycleConfig.relendPolicy(cp.getJurisdiction());
        ClosureAssessment closure = assessClosure(cp, policy, trail);
        List<String> blockers = new ArrayList<>();
        if (!OBLIGOR.equals(cp.getRecordType())) {
            blockers.add("recordType=" + nz(cp.getRecordType())
                    + " — a prospect must be approved into an obligor first");
        }
        if (!"ACTIVE".equals(cp.getLifecycleStatus())) {
            blockers.add("lifecycleStatus=" + nz(cp.getLifecycleStatus())
                    + (CLOSED.equals(cp.getLifecycleStatus())
                    ? " — new business requires the governed relend (reopen) transition"
                    : " — only an ACTIVE relationship may take on new business"));
        }
        List<String> freshness = freshnessBlockers(cp, policy);
        blockers.addAll(freshness);

        boolean relendRequired = containsCi(strings(policy, "reopenableLifecycleStatuses"),
                cp.getLifecycleStatus());
        List<String> advisories = new ArrayList<>();
        List<DealRerateFlag> open = store.openFlagsFor(cp.getId());
        if (!open.isEmpty()) {
            advisories.add(open.size() + " open re-rate/review flag(s) from a segment reclassification "
                    + "— the deals' rating basis is stale until a human re-runs and clears them");
        }
        if (relendRequired && closure.reopenForbidden()) {
            advisories.add("relending is forbidden by RELEND_POLICY: " + closure.basis());
        }
        // `relendable` must answer the question a caller actually asks — "would POST .../relend
        // succeed right now?" — so it accounts for the SAME freshness preconditions the transition
        // enforces, not only the closure category. Reporting relendable=true for a relationship
        // whose relend will 409 on KYC/profile made this read worse than no read at all.
        if (relendRequired && !closure.reopenForbidden() && !freshness.isEmpty()) {
            advisories.add("relending is permitted for this closure category but blocked on "
                    + "profile/KYC freshness — " + String.join("; ", freshness));
        }
        boolean relendable = relendRequired && !closure.reopenForbidden() && freshness.isEmpty();
        return new NewBusinessEligibility(cp.getId(), cp.getReference(), cp.getRecordType(),
                cp.getLifecycleStatus(), cp.getKycStatus(), cp.getSegment(), blockers.isEmpty(),
                blockers, relendRequired, relendable, closure, advisories);
    }

    /**
     * The profile / KYC freshness preconditions, reusing the machinery that already exists: the
     * re-KYC sweep's {@code kycStatus} + {@code reKycDueDate}, and the field-level
     * {@code BORROWER_PROFILE_POLICY} completeness that gates CDD sign-off. No new rule is invented
     * here; which of the two is enforced is data in RELEND_POLICY.
     */
    private List<String> freshnessBlockers(Counterparty cp, Map<String, Object> policy) {
        List<String> blockers = new ArrayList<>();
        if (bool(policy, "requireKycVerified", true)
                && !Enums.KycStatus.VERIFIED.name().equals(cp.getKycStatus())) {
            blockers.add("kycStatus=" + nz(cp.getKycStatus())
                    + " — CDD must be signed off (or re-KYC completed) first");
        }
        // Policy-gated like its two neighbours. It used to be hardcoded, which meant an admin who
        // relaxed requireKycVerified still could not relax the overdue-re-KYC leg of the same rule.
        if (bool(policy, "requireReKycCurrent", true)
                && cp.getReKycDueDate() != null && cp.getReKycDueDate().isBefore(LocalDate.now())) {
            blockers.add("re-KYC overdue since " + cp.getReKycDueDate());
        }
        if (bool(policy, "requireProfileComplete", true)) {
            ProfileCompleteness pc = profiles.completenessFor(cp);
            if (pc.signOffBlocked()) {
                blockers.add("mandatory borrower-profile tab(s) incomplete — "
                        + String.join(", ", pc.blockingTabs()));
            }
        }
        return blockers;
    }

    /**
     * Categorise the closure that put this obligor into CLOSED, from the {@code COUNTERPARTY_CLOSED}
     * audit event {@code CounterpartyService.close} stamps (that service is not modified by this
     * unit, so the append-only trail is the source of truth for who closed it and why — the same
     * technique {@code CreatedByBackfill} uses to recover a creator).
     *
     * <p>The category, the keywords that identify it and the categories that forbid relending are
     * ALL config ({@code RELEND_POLICY}). A closure reason that matches ANY forbidden category is
     * forbidden — the safest reading when a free-text reason mentions several things.</p>
     *
     * <p><b>Which closure.</b> A relationship can be closed, relent to and closed again, so the
     * trail carries several {@code COUNTERPARTY_CLOSED} events and only the LATEST one governs.
     * The pick is by {@code (occurredAt, id)} rather than by taking the head of the newest-first
     * trail: {@code occurred_at} is a SQLite {@code timestamp}, so two events written inside the
     * same stored tick tie, and a tie under {@code ORDER BY occurred_at DESC} alone resolves
     * arbitrarily — which would silently read a SUPERSEDED closure reason and could clear a fraud
     * block. The monotonic id breaks the tie in insertion order.</p>
     */
    private ClosureAssessment assessClosure(Counterparty cp, Map<String, Object> policy,
                                            List<AuditEvent> trail) {
        AuditEvent closeEvent = trail.stream()
                .filter(e -> CounterpartyLifecycleStore.CLOSED_EVENT.equals(e.getEventType()))
                .max(Comparator.comparing(AuditEvent::getOccurredAt,
                                Comparator.nullsFirst(Comparator.naturalOrder()))
                        .thenComparing(AuditEvent::getId,
                                Comparator.nullsFirst(Comparator.naturalOrder())))
                .orElse(null);
        boolean isClosed = containsCi(strings(policy, "reopenableLifecycleStatuses"),
                cp.getLifecycleStatus());
        if (closeEvent == null) {
            boolean forbidden = isClosed && !bool(policy, "uncategorisedClosureReopenable", false);
            return new ClosureAssessment(null, null, null, "UNRECORDED", false, forbidden,
                    forbidden ? "no COUNTERPARTY_CLOSED audit event records why this relationship was "
                            + "closed, and RELEND_POLICY.uncategorisedClosureReopenable is false"
                            : "no closure recorded");
        }
        String reason = closeEvent.getDetail() == null ? null
                : str(closeEvent.getDetail().get("reason"));
        if (reason == null || reason.isBlank()) {
            reason = closeEvent.getSummary();
        }
        Set<String> matched = matchClosureCategories(reason, policy);
        List<String> forbiddenCats = strings(policy, "forbiddenClosureCategories");
        String hit = forbiddenCats.stream().filter(c -> containsCi(matched, c)).findFirst().orElse(null);
        if (hit != null) {
            return new ClosureAssessment(closeEvent.getActor(), str(closeEvent.getOccurredAt()), reason,
                    hit, true, isClosed,
                    "the closure reason classifies as " + hit + ", which RELEND_POLICY."
                            + "forbiddenClosureCategories forbids relending to (matched from \""
                            + reason + "\")");
        }
        if (matched.isEmpty()) {
            boolean forbidden = isClosed && !bool(policy, "uncategorisedClosureReopenable", false);
            return new ClosureAssessment(closeEvent.getActor(), str(closeEvent.getOccurredAt()), reason,
                    "UNCATEGORISED", false, forbidden,
                    forbidden ? "the closure reason \"" + reason + "\" matches no category in "
                            + "RELEND_POLICY.closureCategoryKeywords, and "
                            + "uncategorisedClosureReopenable is false" : "uncategorised closure");
        }
        String category = new TreeSet<>(matched).first();     // deterministic pick
        return new ClosureAssessment(closeEvent.getActor(), str(closeEvent.getOccurredAt()), reason,
                category, true, false, "closure classified as " + category
                + " — not in RELEND_POLICY.forbiddenClosureCategories");
    }

    @SuppressWarnings("unchecked")
    private Set<String> matchClosureCategories(String reason, Map<String, Object> policy) {
        Set<String> matched = new LinkedHashSet<>();
        if (reason == null || reason.isBlank()) {
            return matched;
        }
        String hay = reason.toLowerCase(Locale.ROOT);
        Object raw = policy.get("closureCategoryKeywords");
        if (!(raw instanceof Map<?, ?> m)) {
            return matched;
        }
        for (Map.Entry<String, Object> e : ((Map<String, Object>) m).entrySet()) {
            if (!(e.getValue() instanceof List<?> kws)) continue;
            for (Object kw : kws) {
                String needle = String.valueOf(kw).toLowerCase(Locale.ROOT).trim();
                if (!needle.isEmpty() && hay.contains(needle)) {
                    matched.add(e.getKey().toUpperCase(Locale.ROOT));
                    break;
                }
            }
        }
        return matched;
    }

    // ======================================================= deal impact assessment

    /** Classify every deal in the book against the policy's status lists. */
    private List<AffectedDeal> assess(DealClient.Book book, Map<String, Object> policy) {
        List<AffectedDeal> out = new ArrayList<>();
        for (DealClient.DealView d : book.deals()) {
            out.add(new AffectedDeal(d.reference(), d.status(), d.segment(), d.facilityType(),
                    d.requestedAmount(), d.currency(), impactOf(d.status(), policy)));
        }
        out.sort(Comparator.comparing(a -> nz(a.applicationRef())));
        return out;
    }

    /**
     * Classify one deal status against the policy's four status lists.
     *
     * <p><b>All four lists are read, and the test order IS the conservatism order</b> — BLOCK
     * (refuse the whole reclassification) → RERATE (re-run the scorecard and the spread) → REVIEW
     * (approved rating stands, carry it into the next credit review) → IGNORE (terminal, nothing to
     * re-rate). The lists are admin-editable, so a status can end up in two of them; resolving to
     * the FIRST match in this order is what makes that overlap fail SAFE. Testing {@code ignored}
     * early (as this did before) inverted that: a status listed in both {@code ignored} and
     * {@code review} produced NO flag on a decided deal.</p>
     *
     * <p>An unlisted status falls through to RERATE — a segment change against a deal state the
     * policy does not recognise flags the deal rather than silently ignoring it. That fallback is
     * why {@code rerateApplicationStatuses} looks redundant, and it is not: without reading the key
     * explicitly, editing it in the master would be a silent no-op (a status moved OUT of
     * {@code rerate} would still be treated as RERATE by the fallback, which is right, but a status
     * moved INTO it while also sitting in {@code review} or {@code ignored} would not take effect).
     * </p>
     */
    private String impactOf(String status, Map<String, Object> policy) {
        String s = status == null ? "" : status.toUpperCase(Locale.ROOT);
        if (containsCi(strings(policy, "blockingApplicationStatuses"), s)) return "BLOCK";
        if (containsCi(strings(policy, "rerateApplicationStatuses"), s)) return "RERATE";
        if (containsCi(strings(policy, "reviewApplicationStatuses"), s)) return "REVIEW";
        if (containsCi(strings(policy, "ignoredApplicationStatuses"), s)) return "IGNORE";
        return "RERATE";
    }

    private void refuseOnBlockingDeals(Counterparty cp, List<AffectedDeal> affected,
                                       Map<String, Object> policy) {
        List<String> blocking = affected.stream().filter(a -> "BLOCK".equals(a.impact()))
                .map(a -> a.applicationRef() + " (" + nz(a.status()) + ")").toList();
        if (blocking.isEmpty()) {
            return;
        }
        throw ApiException.conflict("Segment reclassification refused for " + cp.getReference()
                + ": deal(s) " + String.join(", ", blocking) + " are at the human approval gate, and "
                + "SEGMENT_RECLASS_POLICY.blockingApplicationStatuses "
                + strings(policy, "blockingApplicationStatuses")
                + " forbids moving the segment out from under a rating an approver is currently "
                + "weighing. Decide or withdraw the deal, then reclassify.");
    }

    private List<CounterpartyLifecycleStore.FlagSpec> flagSpecs(List<AffectedDeal> affected,
                                                                Map<String, Object> policy) {
        List<String> rerateTypes = strings(policy, "rerateFlagTypes");
        List<String> reviewTypes = strings(policy, "reviewFlagTypes");
        List<CounterpartyLifecycleStore.FlagSpec> specs = new ArrayList<>();
        for (AffectedDeal a : affected) {
            List<String> types = switch (a.impact()) {
                case "RERATE" -> rerateTypes;
                case "REVIEW" -> reviewTypes;
                default -> List.of();
            };
            for (String t : types) {
                specs.add(new CounterpartyLifecycleStore.FlagSpec(a.applicationRef(), a.status(), t));
            }
        }
        return specs;
    }

    // ======================================================= gates

    private void requireReclassifiable(Counterparty cp, Map<String, Object> policy) {
        List<String> types = strings(policy, "reclassifiableRecordTypes");
        if (!containsCi(types, cp.getRecordType())) {
            throw ApiException.conflict("Segment reclassification applies to " + types
                    + " records; " + cp.getReference() + " is " + nz(cp.getRecordType())
                    + " — use the credit-initiation flow instead");
        }
        List<String> statuses = strings(policy, "reclassifiableLifecycleStatuses");
        if (!containsCi(statuses, cp.getLifecycleStatus())) {
            throw ApiException.conflict("Segment reclassification requires a " + statuses
                    + " relationship; " + cp.getReference() + " is " + nz(cp.getLifecycleStatus())
                    + (CLOSED.equals(cp.getLifecycleStatus())
                    ? " — relend (reopen) it before it may be used for new business" : ""));
        }
    }

    private SegmentReclassification requireProposal(Long counterpartyId, Long reclassId) {
        SegmentReclassification r = store.reclassification(reclassId);
        if (!r.getCounterpartyId().equals(counterpartyId)) {
            throw ApiException.notFound("Segment reclassification " + reclassId
                    + " does not belong to counterparty " + counterpartyId);
        }
        if (!"PROPOSED".equals(r.getStatus())) {
            throw ApiException.conflict("Segment reclassification " + reclassId + " is already "
                    + r.getStatus());
        }
        return r;
    }

    /**
     * Maker != checker. 403, never 400 — this is an autonomy/segregation boundary.
     *
     * <p>The comparison is CASE-INSENSITIVE, which is the platform's prevailing convention for a
     * name-equality SoD check ({@code CadService.approveDeviation}, {@code MerService.verify},
     * {@code NotingService}, {@code AnnexureService}, {@code MonitoringArtifactService}, …). It has
     * to be: {@code X-Actor} is a free-text header, so a case-sensitive {@code equals} would let
     * {@code RM.User} approve a proposal {@code rm.user} made — the segregation defeated by the
     * shift key. Nothing in the platform treats actor names as case-distinct identities.</p>
     */
    private void requireDifferentHuman(String actor, String maker, String what) {
        if (maker == null || maker.isBlank()) {
            throw ApiException.forbiddenAutonomy("Segregation of duties cannot be verified: "
                    + what + ", but no named maker is recorded");
        }
        if (maker.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + what + " (" + maker + ")");
        }
    }

    /** The ordinary case: the policy's {@code approverRoles} list. */
    private void requireApproverRole(String actor, Map<String, Object> policy, String what) {
        requireApproverRole(actor, policy, "approverRoles", what);
    }

    /**
     * Config-driven role gate over any role list on a policy master. The permitted roles are DATA on
     * the policy master, so no new {@code ProtectedAction} is minted for this workflow.
     *
     * <p><b>This is a HARD gate, not the soft one.</b> {@code ActorDirectory}'s own javadoc draws
     * the line explicitly: {@code requireRecognised} is the SOFT gate for "broad first-line actions
     * where the intent is keep the wrong line of defence OUT", and "money movement and named
     * sign-offs must use the HARD {@code require} instead". Every caller of this method IS a named
     * sign-off — approving a segment reclassification (which re-points the scorecard and the
     * financial template for a whole obligor), reopening a CLOSED obligor for new business, and
     * clearing a re-rate flag (the only mitigation this unit has for a stale rating basis). So an
     * actor the directory positively does NOT recognise — an empty role set from a HEALTHY
     * directory — is DENIED, exactly as {@code ActorDirectory.require} denies it: "an actor that is
     * simply absent from a HEALTHY directory is denied — that is the point of a directory". The
     * inherited draft returned early on the empty set (soft semantics), which let any unregistered
     * {@code X-Actor} value approve a reclassification, reopen a closed obligor or clear a flag.</p>
     *
     * <p>A directory OUTAGE ({@code rolesFor} returns null — no ACTOR_ROLE snapshot ever fetched)
     * still fails OPEN with a WARN, which is the platform-wide posture: blocking every named human
     * because config-service is restarting is the wrong failure mode, and the name-equality SoD
     * layer above still applies. Fail-closed on outage is opted into globally through
     * {@code helix.rbac.fail-closed-default}, which {@code rolesFor} honours by throwing before it
     * ever returns null.</p>
     *
     * <p><b>Two residuals, inherited from {@code ActorDirectory} and shared with every other HARD
     * gate in the platform</b> — recorded here so they are not rediscovered as defects of this
     * workflow. (1) A HEALTHY directory that is present but EMPTY (an ACTOR_ROLE master never
     * seeded, or every record still awaiting maker-checker approval) yields an empty role set for
     * every actor, so it denies everybody; {@code records()} returns {@code List.of()} rather than
     * null in that case and there is no public way to tell it from "this actor is absent".
     * {@code ActorDirectory.require} behaves identically, so distinguishing the two belongs in
     * helix-common, not in a per-workflow copy of the rule. (2) {@code rolesFor} matches
     * {@code recordKey} with case-SENSITIVE equality, while the SoD check above is deliberately
     * case-insensitive, so {@code X-Actor: CRO} for a directory entry {@code cro} resolves to NO
     * roles and is denied here. That errs in the safe direction (deny, not admit) and is the same
     * answer {@code require} gives.</p>
     *
     * <p>{@code policyKey} is named in the refusal so the operator knows which list to look at: the
     * same gate guards approving a reclassification ({@code approverRoles}), reopening a closed
     * obligor ({@code approverRoles} on RELEND_POLICY) and clearing a re-rate flag
     * ({@code flagClearRoles}), and a message that always said "approverRoles" would point at the
     * wrong key for two of the three.</p>
     */
    private void requireApproverRole(String actor, Map<String, Object> policy, String policyKey,
                                     String what) {
        List<String> allowed = strings(policy, policyKey);
        if (allowed.isEmpty()) {
            // The policy names no restriction for this act — an empty list is an admin statement,
            // not a missing one, and must not be read as "deny everybody".
            return;
        }
        Set<String> held = roles.rolesFor(actor);
        if (held == null) {
            log.warn("ACTOR_ROLE directory unavailable and no snapshot cached — allowing '{}' to {} "
                    + "(fail-open; the maker != checker gate still applies)", actor, what);
            return;
        }
        if (held.stream().anyMatch(h -> containsCi(allowed, h))) {
            return;
        }
        throw ApiException.forbiddenAutonomy("Actor '" + actor + "' " + (held.isEmpty()
                ? "holds no role in the ACTOR_ROLE directory, so is not authorised to "
                : "holds only roles outside those permitted to ")
                + what + " (needs one of " + allowed + ", has " + held
                + ") — see the policy master's " + policyKey);
    }

    private String requireReason(String reason, String message) {
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest(message);
        }
        return reason.trim();
    }

    /**
     * The target segment must be a code the platform actually knows: the {@code CODE_VALUE/SEGMENT}
     * master (the same list the UI dropdown renders), falling back to the canonical
     * {@code Enums.Segment} when config-service is unreachable. Never an invented list.
     */
    private void validateTargetSegment(String target) {
        List<String> codes = lifecycleConfig.segmentCodes();
        String basis = "CODE_VALUE/SEGMENT master";
        if (codes.isEmpty()) {
            codes = java.util.Arrays.stream(Enums.Segment.values()).map(Enum::name).toList();
            basis = "built-in Enums.Segment (config-service unreachable)";
        }
        if (!containsCi(codes, target)) {
            throw ApiException.badRequest("Unknown segment '" + target + "' — the " + basis
                    + " offers " + codes);
        }
    }

    // ======================================================= views / helpers

    /**
     * Advisory, deterministic preview of what the reclassification changes about the borrower's
     * profile obligations: {@code BORROWER_PROFILE_POLICY} resolves per jurisdiction+segment, so the
     * set of mandatory profile fields (and therefore the completeness %) can move. Informational
     * only — it is never a gate and never mutates anything.
     */
    private Map<String, Object> profileImpact(Counterparty cp, String targetSegment) {
        Map<String, Object> out = new LinkedHashMap<>();
        ProfileCompleteness current = profiles.completenessFor(cp);
        out.put("currentSegment", nz(cp.getSegment()));
        out.put("currentCompletenessPct", current.overallPct());
        out.put("currentPolicy", current.basis());
        if (targetSegment == null) {
            return out;
        }
        Map<String, Object> targetPolicy = config.borrowerProfilePolicy(cp.getJurisdiction(),
                targetSegment);
        ProfileCompleteness after = profiles.completeness(cp, targetPolicy);
        out.put("targetSegment", targetSegment);
        out.put("targetCompletenessPct", after.overallPct());
        out.put("targetPolicy", after.basis());
        out.put("targetBlockingTabs", after.blockingTabs());
        return out;
    }

    private List<String> warnings(Counterparty cp, String target, DealClient.Book book,
                                  List<AffectedDeal> affected, Map<String, Object> profileImpact) {
        List<String> warnings = new ArrayList<>();
        if (!book.available()) {
            warnings.add("origination-service was unreachable: the deal book could not be assessed, so "
                    + "approval will be refused until it is readable");
        }
        long rerate = affected.stream().filter(a -> "RERATE".equals(a.impact())).count();
        long review = affected.stream().filter(a -> "REVIEW".equals(a.impact())).count();
        if (rerate > 0) {
            warnings.add(rerate + " in-flight deal(s) will be flagged for re-rating and re-spreading "
                    + "— the scoring model and financial template resolve per segment");
        }
        if (review > 0) {
            warnings.add(review + " already-decided deal(s) will be flagged for REVIEW; their approved "
                    + "rating of record is NOT changed");
        }
        Object before = profileImpact.get("currentCompletenessPct");
        Object after = profileImpact.get("targetCompletenessPct");
        if (before instanceof Number b && after instanceof Number a
                && a.doubleValue() < b.doubleValue()) {
            // NB: the whole message is ONE literal — `.formatted` binds tighter than `+`, so a
            // format string split across a concatenation would only format the trailing piece.
            warnings.add(("borrower-profile completeness falls from %.1f%% to %.1f%% under the %s "
                    + "BORROWER_PROFILE_POLICY — extra profile fields become mandatory")
                    .formatted(b.doubleValue(), a.doubleValue(), target));
        }
        if (cp.getGroupId() != null) {
            warnings.add("counterparty is tagged to group " + cp.getGroupId()
                    + " — group-level rollups quote the member segment");
        }
        return warnings;
    }

    private Map<String, Object> snapshot(List<AffectedDeal> affected) {
        Map<String, Object> snap = new LinkedHashMap<>();
        for (AffectedDeal a : affected) {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("status", nz(a.status()));
            d.put("segment", nz(a.segment()));
            d.put("facilityType", nz(a.facilityType()));
            d.put("requestedAmount", a.requestedAmount());
            d.put("currency", nz(a.currency()));
            d.put("impact", nz(a.impact()));
            snap.put(a.applicationRef(), d);
        }
        return snap;
    }

    @SuppressWarnings("unchecked")
    private List<AffectedDeal> deserialiseSnapshot(SegmentReclassification r) {
        List<AffectedDeal> out = new ArrayList<>();
        Map<String, Object> snap = r.getAffectedDeals();
        if (snap == null) {
            return out;
        }
        for (Map.Entry<String, Object> e : snap.entrySet()) {
            if (!(e.getValue() instanceof Map<?, ?> m)) continue;
            Map<String, Object> d = (Map<String, Object>) m;
            out.add(new AffectedDeal(e.getKey(), str(d.get("status")), str(d.get("segment")),
                    str(d.get("facilityType")),
                    d.get("requestedAmount") instanceof Number n ? n.doubleValue() : 0.0,
                    str(d.get("currency")), str(d.get("impact"))));
        }
        out.sort(Comparator.comparing(a -> nz(a.applicationRef())));
        return out;
    }

    private ReclassificationView view(SegmentReclassification r, List<AffectedDeal> affected,
                                      List<String> warnings, Map<String, Object> profileImpact) {
        return new ReclassificationView(r.getId(), r.getCounterpartyId(), r.getCounterpartyRef(),
                r.getFromSegment(), r.getToSegment(), r.getReason(), r.getStatus(), r.getProposedBy(),
                str(r.getProposedAt()), r.getDecidedBy(), str(r.getDecidedAt()), r.getDecisionNote(),
                affected, r.getDealBookVisibility(), r.getFlagsRaised(), warnings, profileImpact);
    }

    private RerateFlagView flagView(DealRerateFlag f) {
        return new RerateFlagView(f.getId(), f.getCounterpartyId(), f.getCounterpartyRef(),
                f.getApplicationRef(), f.getApplicationStatus(), f.getFlagType(), f.getStatus(),
                f.getFromSegment(), f.getToSegment(), f.getReason(), f.getRaisedBy(),
                str(f.getRaisedAt()), f.getClearedBy(), str(f.getClearedAt()), f.getClearNote(),
                f.getReclassificationId());
    }

    /**
     * The lifecycle transitions this unit does NOT own, recovered from the append-only trail so the
     * history read is complete: creation, drop and — crucially — CLOSURE, which
     * {@code CounterpartyService.close} performs and which this unit deliberately does not modify.
     *
     * <p>These rows carry {@code id = null}. {@code LifecycleEventView.id} identifies a row in
     * {@code counterparty_lifecycle_events}, and stamping an {@code audit_events} id into the same
     * field would put two different rows with the same id into one {@code events} array — two
     * independent identity sequences colliding in a list a client may key by id. {@code source}
     * ({@code PERSISTED} vs {@code AUDIT_TRAIL}) is the discriminator; the audit trail itself
     * remains addressable through {@code GET /api/audit/subject}.</p>
     */
    private List<Timed> auditDerivedEvents(Counterparty cp, List<AuditEvent> trail) {
        Set<String> wanted = Set.of("PROSPECT_CREATED", "COUNTERPARTY_CREATED", "OBLIGOR_CREATED",
                "PROSPECT_DROPPED", CounterpartyLifecycleStore.CLOSED_EVENT);
        List<Timed> out = new ArrayList<>();
        for (AuditEvent e : trail) {
            if (!wanted.contains(e.getEventType())) continue;
            String reason = e.getDetail() == null ? null : str(e.getDetail().get("reason"));
            out.add(new Timed(e.getOccurredAt(), new LifecycleEventView(null, cp.getReference(),
                    e.getEventType(), null, lifecycleTargetOf(e.getEventType()),
                    reason == null ? e.getSummary() : reason, e.getActor(), e.getActorType(),
                    str(e.getOccurredAt()), "AUDIT_TRAIL",
                    e.getDetail() == null ? Map.of() : e.getDetail())));
        }
        return out;
    }

    /** A history row paired with its real {@link java.time.Instant}, so the merge sorts chronologically. */
    private record Timed(java.time.Instant at, LifecycleEventView view) {
    }

    private String lifecycleTargetOf(String eventType) {
        return switch (eventType) {
            case "PROSPECT_CREATED" -> "DRAFT";
            case "PROSPECT_DROPPED" -> "DROPPED";
            case "COUNTERPARTY_CLOSED" -> CLOSED;
            default -> "ACTIVE";
        };
    }

    // ---- small typed accessors over an admin-editable master payload -----------------------

    private static List<String> strings(Map<String, Object> policy, String key) {
        Object raw = policy == null ? null : policy.get(key);
        if (!(raw instanceof List<?> l)) {
            return List.of();
        }
        List<String> out = new ArrayList<>();
        for (Object o : l) {
            if (o != null && !String.valueOf(o).isBlank()) {
                out.add(String.valueOf(o).trim());
            }
        }
        return out;
    }

    private static boolean bool(Map<String, Object> policy, String key, boolean fallback) {
        Object raw = policy == null ? null : policy.get(key);
        if (raw instanceof Boolean b) return b;
        if (raw instanceof String s && !s.isBlank()) return Boolean.parseBoolean(s.trim());
        return fallback;
    }

    private static boolean containsCi(java.util.Collection<String> haystack, String needle) {
        if (needle == null) {
            return false;
        }
        return haystack.stream().anyMatch(h -> h != null && h.equalsIgnoreCase(needle));
    }

    private static String normaliseSegment(String s) {
        return s == null ? "" : s.trim().toUpperCase(Locale.ROOT);
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
