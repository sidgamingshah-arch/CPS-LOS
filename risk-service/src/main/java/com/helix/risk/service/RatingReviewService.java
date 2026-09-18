package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.risk.client.RatingValidityPolicyClient;
import com.helix.risk.client.RatingValidityPolicyClient.Params;
import com.helix.risk.client.RatingValidityPolicyClient.Policy;
import com.helix.risk.client.RatingValidityPolicyClient.Term;
import com.helix.risk.dto.RatingReviewDtos.ExceptionRequest;
import com.helix.risk.dto.RatingReviewDtos.PolicyView;
import com.helix.risk.dto.RatingReviewDtos.ValidityView;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingReviewItem;
import com.helix.risk.repo.RatingRepository;
import com.helix.risk.repo.RatingReviewItemRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;

/**
 * Rating validity period, auto review trigger on expiry, and exception handling (PRD §5).
 *
 * <p>A confirmed rating is valid for a period the {@code RATING_VALIDITY_POLICY} config master
 * sets per jurisdiction / segment / grade (annual for a performing corporate, shorter for a
 * watchlist grade). The {@link #sweep} derives each rating's due date from the rating's OWN
 * timestamps (confirmedAt, else createdAt) plus that policy, and raises a
 * {@link RatingReviewItem} once the period has expired — then ages it
 * {@code DUE → OVERDUE → ESCALATED} as the configured grace and escalation windows pass. A named
 * human may defer an item with a reasoned, time-boxed exception (segregation of duties: not the
 * rating's own confirmer), capped by the policy in BOTH dimensions — how long one deferral may run
 * ({@code maxExceptionDays}) and how many a single review may take ({@code maxExceptions}), so a
 * review cannot be deferred indefinitely. When a deferral expires the next sweep returns the item
 * to {@code OVERDUE}. A review is {@code COMPLETED} by a named human, or by the sweep when a newer
 * confirmed rating supersedes the one under review.</p>
 *
 * <p><b>The invariant.</b> Nothing here moves a figure. This service never writes a
 * {@link Rating} and never appends a {@code RatingHistory} row — there is no grade movement to
 * record. An expired, overdue or escalated rating keeps its {@code modelGrade}, {@code finalGrade},
 * {@code pd}, {@code lgd}, {@code ead}, its capital and its pricing exactly as confirmed, and stays
 * confirmed. Expiry raises a <b>visible, advisory work item</b> — nothing else. It is also
 * deliberately <b>not</b> an AI path: every transition is either a named human
 * ({@code audit.human}) or the deterministic sweep ({@code audit.engine}).</p>
 *
 * <p><b>Scope limitation (deliberate).</b> The sweep's universe is "every application whose latest
 * rating is confirmed". It does not know whether that application was later declined, withdrawn or
 * never booked — that lifecycle state lives in origination-service, and resolving it per rating
 * would put one HTTP call per obligor inside the sweep's single SQLite write transaction. So a dead
 * deal's confirmed rating does raise a review item; a human closes it with
 * {@link #complete(Long, String, String)}, and a re-rating closes it automatically. Same trade-off
 * as the re-KYC sweep (every VERIFIED counterparty) and the MER sweep (every active item).</p>
 *
 * <p><b>Nothing is defaulted in Java.</b> With no ACTIVE policy record for the requested key /
 * jurisdiction — or when config-service is unreachable, or when no rule matches a rating — the
 * check is SKIPPED and the sweep says so. A hardcoded month count would either invent review work
 * no policy asked for or declare a rating valid for a period the bank never approved.</p>
 */
@Service
public class RatingReviewService {

    private static final Logger log = LoggerFactory.getLogger(RatingReviewService.class);

    public static final String DUE = "DUE";
    public static final String OVERDUE = "OVERDUE";
    public static final String ESCALATED = "ESCALATED";
    public static final String COMPLETED = "COMPLETED";
    public static final String EXCEPTION_GRANTED = "EXCEPTION_GRANTED";

    /** Every non-terminal status — the rows a sweep re-evaluates. */
    private static final List<String> OPEN_STATUSES = List.of(DUE, OVERDUE, ESCALATED, EXCEPTION_GRANTED);

    /** Rung ordering of the ageing ladder; the sweep only ever advances an item up it. */
    private static final Map<String, Integer> RUNG = Map.of(DUE, 1, OVERDUE, 2, ESCALATED, 3);

    private final RatingReviewItemRepository items;
    private final RatingRepository ratings;
    private final RatingValidityPolicyClient policies;
    private final AuditService audit;

    public RatingReviewService(RatingReviewItemRepository items, RatingRepository ratings,
                               RatingValidityPolicyClient policies, AuditService audit) {
        this.items = items;
        this.ratings = ratings;
        this.policies = policies;
        this.audit = audit;
    }

    // --------------------------------------------------------------------- reads

    @Transactional(readOnly = true)
    public RatingReviewItem get(Long id) {
        return items.findById(id).orElseThrow(() -> ApiException.notFound("No rating-review item: " + id));
    }

    /**
     * Review items, filtered by {@code reference} and/or {@code status} — BOTH are applied when
     * both are given ("the open reviews of this deal" must not come back with closed rows).
     * {@code status=OPEN} means any non-terminal rung.
     */
    @Transactional(readOnly = true)
    public List<RatingReviewItem> list(String reference, String status) {
        String wanted = status == null || status.isBlank() ? null : status.trim().toUpperCase();
        List<RatingReviewItem> rows;
        if (reference != null && !reference.isBlank()) {
            rows = items.findByApplicationReferenceOrderByIdDesc(reference.trim());
        } else if (wanted == null) {
            rows = items.findByOrderByDueDateAsc();
        } else {
            return "OPEN".equals(wanted)
                    ? items.findByStatusInOrderByDueDateAsc(OPEN_STATUSES)
                    : items.findByStatusOrderByDueDateAsc(wanted);
        }
        if (wanted == null) {
            return rows;
        }
        return rows.stream()
                .filter(r -> "OPEN".equals(wanted) ? OPEN_STATUSES.contains(r.getStatus())
                        : wanted.equals(r.getStatus()))
                .toList();
    }

    /**
     * What the validity policy resolves to right now, without persisting anything — the
     * read-only proof that an unconfigured policy is SKIPPED rather than defaulted.
     */
    @Transactional(readOnly = true)
    public PolicyView policyView(String policyKey, String jurisdiction) {
        String key = policyKey == null || policyKey.isBlank()
                ? RatingValidityPolicyClient.DEFAULT_KEY : policyKey.trim();
        Optional<Policy> po = policies.policy(key, jurisdiction);
        if (po.isEmpty()) {
            return new PolicyView(false, RatingValidityPolicyClient.MASTER_TYPE, key, null, null, null, null,
                    List.of(), "No ACTIVE " + RatingValidityPolicyClient.MASTER_TYPE + "/" + key
                    + " master — the rating-validity check is SKIPPED, never defaulted in code");
        }
        Policy p = po.get();
        return new PolicyView(true, RatingValidityPolicyClient.MASTER_TYPE, p.recordKey(), p.jurisdiction(),
                p.version(), p.maxExceptionDays(), p.maxExceptions(), p.rules(),
                "Validity period, grace, escalation and both deferral caps all come from this master");
    }

    /**
     * "How long is this rating valid, and where does its review stand?" for one application —
     * derived on the fly from the latest CONFIRMED rating's own timestamps plus the policy.
     * Persists nothing, stamps no audit event, and copies the grade/PD read-only: this is the
     * validity period a rating screen displays beside the authoritative grade, not a second
     * source of truth for it.
     */
    @Transactional(readOnly = true)
    public ValidityView validity(String reference, String policyKey, String jurisdiction, String asOfStr) {
        if (reference == null || reference.isBlank()) {
            throw ApiException.badRequest("reference is required");
        }
        String ref = reference.trim();
        LocalDate asOf = parseDate(asOfStr, "asOf");
        String key = policyKey == null || policyKey.isBlank()
                ? RatingValidityPolicyClient.DEFAULT_KEY : policyKey.trim();
        Rating rating = latestConfirmed(ref);
        RatingReviewItem item = rating == null ? null : items.findByRatingId(rating.getId()).orElse(null);
        Long itemId = item == null ? null : item.getId();
        String itemStatus = item == null ? null : item.getStatus();

        if (rating == null) {
            return new ValidityView(ref, null, false, null, null, null, null, null, null, null, null, false,
                    null, RatingValidityPolicyClient.MASTER_TYPE, key, null, null, null, null,
                    itemId, itemStatus, false,
                    "No CONFIRMED rating for " + ref + " — a validity period starts only once a rating is in force");
        }
        Optional<Policy> po = policies.policy(key, jurisdiction);
        if (po.isEmpty()) {
            return new ValidityView(ref, rating.getId(), true, rating.getFinalGrade(), rating.getPd(),
                    anchorOf(rating), null, null, null, null, null, false, null,
                    RatingValidityPolicyClient.MASTER_TYPE, key, null, null, null, null,
                    itemId, itemStatus, false,
                    "No ACTIVE " + RatingValidityPolicyClient.MASTER_TYPE + "/" + key
                            + " master — the validity check is SKIPPED, never defaulted in code");
        }
        Policy policy = po.get();
        Optional<Term> to = policies.term(policy,
                new Params(rating.getSegment(), rating.getFinalGrade(), rating.getPd()));
        Instant anchor = anchorOf(rating);
        if (to.isEmpty() || anchor == null) {
            return new ValidityView(ref, rating.getId(), true, rating.getFinalGrade(), rating.getPd(), anchor,
                    null, null, null, null, null, false, null, RatingValidityPolicyClient.MASTER_TYPE,
                    policy.recordKey(), policy.jurisdiction(), policy.version(), null,
                    policy.maxExceptionDays(), itemId, itemStatus, true,
                    anchor == null
                            ? "The rating carries no timestamp to run a validity period from — SKIPPED"
                            : "No rule in " + RatingValidityPolicyClient.MASTER_TYPE + "/" + policy.recordKey()
                                    + " matches this rating — the validity check is SKIPPED for it");
        }
        Term term = to.get();
        LocalDate due = LocalDate.ofInstant(anchor, ZoneOffset.UTC).plusMonths(term.validityMonths());
        String rung = rung(asOf, due, term);
        return new ValidityView(ref, rating.getId(), true, rating.getFinalGrade(), rating.getPd(), anchor,
                term.validityMonths(), due, term.graceDays(), term.escalationDays(),
                ChronoUnit.DAYS.between(asOf, due), rung != null, rung,
                RatingValidityPolicyClient.MASTER_TYPE, policy.recordKey(), policy.jurisdiction(),
                policy.version(), term.ruleId(), policy.maxExceptionDays(), itemId, itemStatus, true,
                rung == null
                        ? "Rating valid until " + due + " (" + term.validityMonths() + " months from confirmation)"
                        : "Validity expired " + due + " — a sweep raises the review work item; the grade, PD "
                                + "and confirmation are unaffected");
    }

    // --------------------------------------------------------------------- the sweep

    /**
     * Idempotent rating-validity sweep. Raises a review item for every confirmed rating whose
     * configured validity period has expired at {@code asOf}, refreshes the items already raised
     * (recomputing the due date against the policy as it stands now), ages them through the
     * configured grace / escalation windows, expires elapsed deferrals back to {@code OVERDUE},
     * and closes items whose rating a newer confirmed rating has superseded.
     *
     * <p>Idempotent on the rating id: a re-run REFRESHES the same row, never raises a second one.
     * {@code asOf} lets an operator (or an e2e) evaluate validity at a point in time without
     * waiting real months; it defaults to today. SYSTEM-audited — no figure is touched.</p>
     *
     * @param policyKey     which {@code RATING_VALIDITY_POLICY} record to apply (default: {@code default})
     * @param jurisdiction  prefer that jurisdiction's policy record over the default line
     */
    @Transactional
    public Map<String, Object> sweep(String asOfStr, String policyKey, String jurisdiction, String actor) {
        LocalDate asOf = parseDate(asOfStr, "asOf");
        String key = policyKey == null || policyKey.isBlank()
                ? RatingValidityPolicyClient.DEFAULT_KEY : policyKey.trim();
        String policyRef = RatingValidityPolicyClient.MASTER_TYPE + "/" + key;

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", asOf.toString());
        out.put("policyMaster", policyRef);
        out.put("jurisdiction", jurisdiction == null ? "" : jurisdiction);

        Optional<Policy> po = policies.policy(key, jurisdiction);
        if (po.isEmpty()) {
            // Unconfigured (or unreachable) policy: SKIP. Never default a validity period.
            out.put("skipped", true);
            out.put("reason", "No ACTIVE " + policyRef + " master resolved — rating validity is "
                    + "configuration, never a hardcoded period");
            out.put("policyVersion", null);
            out.put("triggeredBy", actor);
            // Same counter shape as a real run, all zero — a caller must not have to branch on
            // whether the sweep ran to read its counters.
            for (String c : List.of("scanned", "raised", "raisedBeyondDue", "refreshed", "markedOverdue",
                    "escalated", "autoCompleted", "withdrawn", "deferred", "exceptionsExpired",
                    "notDue", "noRuleMatched", "noAnchor", "otherPolicyLine")) {
                out.put(c, 0);
            }
            out.put("raisedRefs", List.of());
            out.put("escalatedRefs", List.of());
            audit.engine("RATING_REVIEW_SWEEP_SKIPPED", "RatingReview", "batch",
                    ("Rating-validity sweep as of %s SKIPPED — no ACTIVE %s master (nothing defaulted, "
                            + "no work item raised); triggered by %s").formatted(asOf, policyRef, actor),
                    Map.of("asOf", asOf.toString(), "policyMaster", policyRef,
                            "jurisdiction", jurisdiction == null ? "" : jurisdiction,
                            "triggeredBy", actor));
            return out;
        }
        Policy policy = po.get();
        Instant now = Instant.now();

        // The rating of record per application = the LATEST CONFIRMED rating. An unconfirmed
        // rating is not yet in force, so its validity period has not started.
        Map<String, Rating> latest = latestConfirmedByReference();

        int autoCompleted = closeSuperseded(latest, now);

        int scanned = 0, raised = 0, raisedBeyondDue = 0, refreshed = 0, markedOverdue = 0, escalated = 0;
        int deferred = 0, exceptionsExpired = 0, notDue = 0, noRuleMatched = 0, noAnchor = 0;
        int withdrawn = 0, otherPolicyLine = 0;
        List<String> raisedRefs = new ArrayList<>();
        List<String> escalatedRefs = new ArrayList<>();

        for (Rating r : latest.values()) {
            scanned++;
            Instant anchor = anchorOf(r);
            if (anchor == null) {
                noAnchor++;              // no timestamp to run a period from — skip, never guess
                continue;
            }
            Optional<Term> to = policies.term(policy, new Params(r.getSegment(), r.getFinalGrade(), r.getPd()));
            if (to.isEmpty()) {
                noRuleMatched++;         // the policy says nothing about this rating — skip
                continue;
            }
            Term term = to.get();
            LocalDate due = LocalDate.ofInstant(anchor, ZoneOffset.UTC).plusMonths(term.validityMonths());
            String rung = rung(asOf, due, term);

            RatingReviewItem existing = items.findByRatingId(r.getId()).orElse(null);
            if (existing == null) {
                if (rung == null) {
                    notDue++;            // still inside its validity period
                    continue;
                }
                RatingReviewItem it = raise(r, anchor, due, term, policy, key, asOf, rung, now);
                raised++;
                raisedRefs.add(r.getApplicationReference());
                if (!DUE.equals(rung)) {
                    // Discovered already past the grace window: reported separately so that
                    // markedOverdue / escalated stay exactly "transitions of an existing item",
                    // one per RATING_REVIEW_OVERDUE / _ESCALATED event on the trail.
                    raisedBeyondDue++;
                }
                auditRaised(it, asOf, term, policyRef);
                continue;
            }
            if (COMPLETED.equals(existing.getStatus())) {
                continue;                // terminal: that rating's review is done
            }
            if (!samePolicyLine(existing, policy)) {
                // The item was raised under a DIFFERENT policy record (another key, or another
                // jurisdiction line). Re-stamping it with this sweep's terms would silently move
                // the due date and the deferral cap of a review governed by someone else's
                // policy — including invalidating a deferral already granted under the old cap.
                // Leave it entirely to a sweep of its own line.
                otherPolicyLine++;
                continue;
            }

            // Refresh: re-derive the due date and the windows from the policy as it stands NOW,
            // so a re-authored policy moves the work item rather than leaving a stale one.
            applyPolicy(existing, r, anchor, due, term, policy, key);
            existing.setSweepCount(existing.getSweepCount() + 1);
            existing.setLastSweptAt(now);
            refreshed++;

            if (rung == null) {
                // The re-authored policy says this rating is valid again (a longer period, or a
                // rule change). Leaving the row open would show an ESCALATED review beside a
                // future due date, so the sweep withdraws it — SYSTEM-stamped, citing the policy
                // version that retired it. Nothing about the rating changes.
                withdraw(existing, policy, asOf, now);
                withdrawn++;
                continue;
            }

            if (EXCEPTION_GRANTED.equals(existing.getStatus())) {
                LocalDate until = existing.getExceptionUntil();
                if (until != null && asOf.isAfter(until)) {
                    existing.setStatus(OVERDUE);
                    existing.setOverdueAt(now);
                    existing.setExceptionExpiredOn(asOf);
                    exceptionsExpired++;
                    items.save(existing);
                    audit.engine("RATING_REVIEW_EXCEPTION_EXPIRED", "RatingReview",
                            existing.getApplicationReference(),
                            ("Review deferral for rating #%d expired on %s — item back to OVERDUE "
                                    + "(due %s; grade %s unchanged)").formatted(existing.getRatingId(), until,
                                    existing.getDueDate(), nz(existing.getGradeSnapshot())),
                            Map.of("itemId", existing.getId(), "ratingId", existing.getRatingId(),
                                    "exceptionUntil", until.toString(), "asOf", asOf.toString(),
                                    "status", OVERDUE));
                } else {
                    deferred++;          // a live, time-boxed exception — left alone
                    items.save(existing);
                }
                continue;
            }

            // Age the item. The ladder only ever advances (the two documented steps back — an
            // expired deferral and a withdrawal — are handled above), so a re-authored grace
            // window never silently un-escalates a review a human is already working.
            if (rank(rung) > rank(existing.getStatus())) {
                existing.setStatus(rung);
                if (OVERDUE.equals(rung)) {
                    existing.setOverdueAt(now);
                    markedOverdue++;
                } else if (ESCALATED.equals(rung)) {
                    if (existing.getOverdueAt() == null) {
                        existing.setOverdueAt(now);
                    }
                    existing.setEscalatedAt(now);
                    escalated++;
                    escalatedRefs.add(existing.getApplicationReference());
                }
                items.save(existing);
                audit.engine("RATING_REVIEW_" + rung, "RatingReview", existing.getApplicationReference(),
                        ("Rating #%d review %s as of %s (due %s, grace %dd, escalation %dd; grade %s / PD %.4f "
                                + "UNCHANGED)").formatted(existing.getRatingId(), rung, asOf, existing.getDueDate(),
                                existing.getGraceDays(), existing.getEscalationDays(),
                                nz(existing.getGradeSnapshot()), existing.getPdSnapshot()),
                        Map.of("itemId", existing.getId(), "ratingId", existing.getRatingId(),
                                "status", rung, "dueDate", existing.getDueDate().toString(),
                                "asOf", asOf.toString(), "policyMaster", policyRef,
                                "policyVersion", existing.getPolicyMasterVersion()));
            } else {
                items.save(existing);
            }
        }

        out.put("skipped", false);
        out.put("policyVersion", policy.version());
        out.put("policyJurisdiction", policy.jurisdiction() == null ? "" : policy.jurisdiction());
        out.put("triggeredBy", actor);
        out.put("scanned", scanned);
        out.put("raised", raised);
        out.put("raisedBeyondDue", raisedBeyondDue);
        out.put("refreshed", refreshed);
        out.put("markedOverdue", markedOverdue);
        out.put("escalated", escalated);
        out.put("autoCompleted", autoCompleted);
        out.put("withdrawn", withdrawn);
        out.put("deferred", deferred);
        out.put("exceptionsExpired", exceptionsExpired);
        out.put("notDue", notDue);
        out.put("noRuleMatched", noRuleMatched);
        out.put("noAnchor", noAnchor);
        out.put("otherPolicyLine", otherPolicyLine);
        out.put("raisedRefs", raisedRefs);
        out.put("escalatedRefs", escalatedRefs);
        // SYSTEM-stamped (a sweep is not a human decision), but the trail names the operator who
        // triggered it and the as-of date they evaluated — both are unbounded operator inputs.
        Map<String, Object> detail = new LinkedHashMap<>(out);
        detail.remove("raisedRefs");
        detail.remove("escalatedRefs");
        audit.engine("RATING_REVIEW_SWEEP", "RatingReview", "batch",
                ("Rating-validity sweep as of %s (%s v%d) triggered by %s: %d scanned, %d raised, "
                        + "%d refreshed, %d overdue, %d escalated, %d auto-completed, %d withdrawn, "
                        + "%d deferred — no rating figure was written").formatted(asOf, policyRef,
                        policy.version(), actor, scanned, raised, refreshed, markedOverdue, escalated,
                        autoCompleted, withdrawn, deferred),
                detail);
        return out;
    }

    // --------------------------------------------------------------------- human transitions

    /**
     * Grants a time-boxed exception deferring a review, with a mandatory reason. Segregation of
     * duties: the granter may NOT be the human who confirmed the rating under review — otherwise
     * the confirmer could keep their own rating out of review indefinitely. The deferral is capped
     * by the policy in both dimensions, as recorded on the item by the last sweep:
     * {@code maxExceptionDays} bounds ONE deferral and {@code maxExceptions} bounds how many this
     * review may take. The next sweep after {@code exceptionUntil} returns the item to
     * {@code OVERDUE}.
     */
    @Transactional
    public RatingReviewItem grantException(Long id, ExceptionRequest req, String actor) {
        RatingReviewItem it = get(id);
        String reason = req == null || req.reason() == null ? "" : req.reason().trim();
        if (reason.isBlank()) {
            throw ApiException.badRequest("An exception reason is required to defer a rating review");
        }
        if (COMPLETED.equals(it.getStatus())) {
            throw ApiException.conflict("Review item " + id + " is COMPLETED — nothing to defer");
        }
        if (EXCEPTION_GRANTED.equals(it.getStatus())) {
            throw ApiException.conflict("Review item " + id + " already has a live exception until "
                    + it.getExceptionUntil() + " — it must expire or be completed first");
        }
        Integer limit = it.getExceptionLimit();
        if (limit != null && it.getExceptionCount() >= limit) {
            // Without this, a granter could defer, let the deferral lapse, defer again — forever,
            // and the review would never happen. The number of deferrals allowed is policy, not a
            // constant here: absent from the master means the master sets no limit.
            throw ApiException.conflict(("Review item %d has already used its %d deferral(s) allowed by "
                    + "%s/%s — it must be completed, not deferred again").formatted(id, limit,
                    RatingValidityPolicyClient.MASTER_TYPE, it.getPolicyMasterKey()));
        }

        Rating rating = ratings.findById(it.getRatingId()).orElseThrow(() -> ApiException.notFound(
                "Rating " + it.getRatingId() + " behind review item " + id + " no longer exists"));
        if (rating.getConfirmedBy() != null && actor.equalsIgnoreCase(rating.getConfirmedBy())) {
            throw ApiException.forbiddenAutonomy("A review exception may not be granted by the rating's own "
                    + "confirmer (" + rating.getConfirmedBy() + ") — segregation of duties");
        }
        if (rating.getConfirmedBy() == null) {
            log.warn("Review item {} is on rating {} with no confirmedBy — no SoD counterparty to check",
                    id, it.getRatingId());
        }

        // The deferral runs from the operational as-of date (default today) — the same
        // point-in-time affordance the sweep has, so a review evaluated at an as-of date can be
        // deferred against that same date rather than against wall-clock today.
        LocalDate grantedAsOf = parseDate(req.asOf(), "asOf");
        LocalDate until = req.deferUntil() != null && !req.deferUntil().isBlank()
                ? parseDate(req.deferUntil(), "deferUntil")
                : grantedAsOf.plusDays(req.deferDays() == null ? 0 : req.deferDays());
        if (!until.isAfter(grantedAsOf)) {
            throw ApiException.badRequest("A review exception must defer to a date after " + grantedAsOf
                    + " (got " + until + ")");
        }
        long days = ChronoUnit.DAYS.between(grantedAsOf, until);
        Integer cap = it.getExceptionCapDays();
        if (cap != null && cap > 0 && days > cap) {
            throw ApiException.badRequest(("A %d-day deferral exceeds the %s/%s policy cap of %d days")
                    .formatted(days, RatingValidityPolicyClient.MASTER_TYPE, it.getPolicyMasterKey(), cap));
        }

        String fromStatus = it.getStatus();
        it.setStatus(EXCEPTION_GRANTED);
        it.setExceptionReason(reason);
        it.setExceptionGrantedBy(actor);
        it.setExceptionGrantedAt(Instant.now());
        it.setExceptionUntil(until);
        it.setExceptionExpiredOn(null);
        it.setExceptionCount(it.getExceptionCount() + 1);
        RatingReviewItem saved = items.save(it);
        audit.human(actor, "RATING_REVIEW_EXCEPTION_GRANTED", "RatingReview", it.getApplicationReference(),
                ("Review of rating #%d deferred from %s to %s (%d days from %s): %s — grade %s / PD %.4f "
                        + "UNCHANGED").formatted(it.getRatingId(), fromStatus, until, days, grantedAsOf, reason,
                        nz(it.getGradeSnapshot()), it.getPdSnapshot()),
                Map.of("itemId", saved.getId(), "ratingId", it.getRatingId(), "fromStatus", fromStatus,
                        "grantedAsOf", grantedAsOf.toString(), "exceptionUntil", until.toString(),
                        "days", days, "reason", reason, "exceptionCount", saved.getExceptionCount()));
        return saved;
    }

    /** A named human records that the review actually happened. Terminal for that rating. */
    @Transactional
    public RatingReviewItem complete(Long id, String note, String actor) {
        RatingReviewItem it = get(id);
        if (COMPLETED.equals(it.getStatus())) {
            throw ApiException.conflict("Review item " + id + " is already COMPLETED");
        }
        String from = it.getStatus();
        it.setStatus(COMPLETED);
        it.setCompletedBy(actor);
        it.setCompletedAt(Instant.now());
        it.setCompletionNote(note == null || note.isBlank() ? null : note.trim());
        RatingReviewItem saved = items.save(it);
        audit.human(actor, "RATING_REVIEW_COMPLETED", "RatingReview", it.getApplicationReference(),
                ("Review of rating #%d completed from %s%s — grade %s / PD %.4f UNCHANGED").formatted(
                        it.getRatingId(), from,
                        saved.getCompletionNote() == null ? "" : ": " + saved.getCompletionNote(),
                        nz(it.getGradeSnapshot()), it.getPdSnapshot()),
                Map.of("itemId", saved.getId(), "ratingId", it.getRatingId(), "fromStatus", from));
        return saved;
    }

    // --------------------------------------------------------------------- helpers

    /** The latest CONFIRMED rating per application reference — the rating actually in force. */
    private Map<String, Rating> latestConfirmedByReference() {
        Map<String, Rating> latest = new LinkedHashMap<>();
        for (Rating r : ratings.findAll()) {
            if (!r.isConfirmed() || r.getId() == null || r.getApplicationReference() == null) {
                continue;
            }
            Rating cur = latest.get(r.getApplicationReference());
            if (cur == null || r.getId() > cur.getId()) {
                latest.put(r.getApplicationReference(), r);
            }
        }
        return latest;
    }

    /** The latest CONFIRMED rating for ONE application (read-only), or null when there is none. */
    private Rating latestConfirmed(String reference) {
        Rating best = null;
        for (Rating r : ratings.findByApplicationReferenceOrderByCreatedAtAsc(reference)) {
            if (r.isConfirmed() && r.getId() != null && (best == null || r.getId() > best.getId())) {
                best = r;
            }
        }
        return best;
    }

    /** The rating's own timestamp a validity period runs from — never a value invented here. */
    private static Instant anchorOf(Rating r) {
        return r.getConfirmedAt() != null ? r.getConfirmedAt() : r.getCreatedAt();
    }

    /**
     * Auto-closes every open item whose rating a NEWER confirmed rating has superseded — the
     * review the expiry asked for demonstrably happened. SYSTEM-stamped; the ratings themselves
     * (old and new) are untouched.
     *
     * <p>Deliberately policy-INDEPENDENT (unlike the refresh path, which only touches items of its
     * own policy line): "a newer rating has been confirmed" is an objective fact about the book, not
     * a judgement of any one policy record, so any sweep may act on it.</p>
     */
    private int closeSuperseded(Map<String, Rating> latest, Instant now) {
        int closed = 0;
        for (RatingReviewItem it : items.findByStatusInOrderByDueDateAsc(OPEN_STATUSES)) {
            Rating current = latest.get(it.getApplicationReference());
            if (current == null || Objects.equals(current.getId(), it.getRatingId())
                    || current.getId() <= it.getRatingId()) {
                continue;
            }
            it.setStatus(COMPLETED);
            it.setCompletedBy("engine");
            it.setCompletedAt(now);
            it.setCompletionNote("Superseded by confirmed rating #" + current.getId() + " — review satisfied");
            items.save(it);
            closed++;
            audit.engine("RATING_REVIEW_SUPERSEDED", "RatingReview", it.getApplicationReference(),
                    ("Review of rating #%d closed — rating #%d is now the confirmed rating of record "
                            + "(no figure changed by this closure)").formatted(it.getRatingId(), current.getId()),
                    Map.of("itemId", it.getId(), "ratingId", it.getRatingId(),
                            "supersededBy", current.getId(), "status", COMPLETED));
        }
        return closed;
    }

    private RatingReviewItem raise(Rating r, Instant anchor, LocalDate due, Term term, Policy policy,
                                   String key, LocalDate asOf, String rung, Instant now) {
        RatingReviewItem it = new RatingReviewItem();
        it.setRatingId(r.getId());
        it.setApplicationReference(r.getApplicationReference());
        it.setAdvisory(true);
        it.setStatus(rung);
        it.setRaisedAsOf(asOf);
        it.setSweepCount(1);
        it.setLastSweptAt(now);
        if (!DUE.equals(rung)) {
            it.setOverdueAt(now);
        }
        if (ESCALATED.equals(rung)) {
            it.setEscalatedAt(now);
        }
        applyPolicy(it, r, anchor, due, term, policy, key);
        return items.save(it);
    }

    /**
     * True when an already-raised item was raised under the SAME policy record (key + jurisdiction
     * line) this sweep resolved. A sweep of another line must not re-stamp its terms.
     */
    private boolean samePolicyLine(RatingReviewItem it, Policy policy) {
        String itemKey = nz(it.getPolicyMasterKey());
        String policyKey = nz(policy.recordKey());
        return itemKey.equalsIgnoreCase(policyKey)
                && nz(it.getPolicyJurisdiction()).equalsIgnoreCase(nz(policy.jurisdiction()));
    }

    /**
     * Closes an item the current policy no longer holds due — a governed re-authoring extended the
     * validity period past {@code asOf}. Terminal, SYSTEM-stamped, cites the policy version that
     * retired it; the rating itself is untouched.
     */
    private void withdraw(RatingReviewItem it, Policy policy, LocalDate asOf, Instant now) {
        String from = it.getStatus();
        it.setStatus(COMPLETED);
        it.setCompletedBy("engine");
        it.setCompletedAt(now);
        it.setCompletionNote(("Withdrawn: %s/%s v%d now runs this rating's validity to %s, after %s")
                .formatted(RatingValidityPolicyClient.MASTER_TYPE, it.getPolicyMasterKey(),
                        policy.version(), it.getDueDate(), asOf));
        items.save(it);
        audit.engine("RATING_REVIEW_WITHDRAWN", "RatingReview", it.getApplicationReference(),
                ("Review of rating #%d withdrawn from %s — %s/%s v%d now runs its validity to %s "
                        + "(no figure changed)").formatted(it.getRatingId(), from,
                        RatingValidityPolicyClient.MASTER_TYPE, it.getPolicyMasterKey(),
                        policy.version(), it.getDueDate()),
                Map.of("itemId", it.getId(), "ratingId", it.getRatingId(), "fromStatus", from,
                        "dueDate", it.getDueDate().toString(), "asOf", asOf.toString(),
                        "policyVersion", policy.version()));
    }

    /** (Re-)stamps the derived validity terms + the policy provenance onto an item. */
    private void applyPolicy(RatingReviewItem it, Rating r, Instant anchor, LocalDate due, Term term,
                             Policy policy, String key) {
        it.setCounterpartyRef(r.getCounterpartyRef());
        it.setSegment(r.getSegment());
        it.setGradeSnapshot(r.getFinalGrade());
        it.setPdSnapshot(r.getPd());
        it.setAnchorAt(anchor);
        it.setValidityMonths(term.validityMonths());
        it.setDueDate(due);
        it.setGraceDays(term.graceDays());
        it.setEscalationDays(term.escalationDays());
        it.setExceptionCapDays(policy.maxExceptionDays());
        it.setExceptionLimit(policy.maxExceptions());
        it.setPolicyMasterType(RatingValidityPolicyClient.MASTER_TYPE);
        it.setPolicyMasterKey(policy.recordKey() == null || policy.recordKey().isBlank() ? key : policy.recordKey());
        it.setPolicyMasterVersion(policy.version());
        it.setPolicyJurisdiction(policy.jurisdiction());
        it.setPolicyRuleId(term.ruleId());
    }

    private void auditRaised(RatingReviewItem it, LocalDate asOf, Term term, String policyRef) {
        audit.engine("RATING_REVIEW_RAISED", "RatingReview", it.getApplicationReference(),
                ("Rating #%d validity expired %s (%d months from %s, rule '%s') — review %s as of %s. "
                        + "Grade %s / PD %.4f and the confirmation are UNCHANGED; this is an advisory work item")
                        .formatted(it.getRatingId(), it.getDueDate(), term.validityMonths(), it.getAnchorAt(),
                                term.ruleId(), it.getStatus(), asOf, nz(it.getGradeSnapshot()), it.getPdSnapshot()),
                Map.of("itemId", it.getId(), "ratingId", it.getRatingId(), "status", it.getStatus(),
                        "dueDate", it.getDueDate().toString(), "validityMonths", term.validityMonths(),
                        "policyMaster", policyRef, "policyVersion", it.getPolicyMasterVersion(),
                        "policyRule", term.ruleId(), "asOf", asOf.toString()));
    }

    /**
     * Which rung of the ladder {@code asOf} sits on, or null while the rating is still inside its
     * validity period. An unconfigured escalation window ({@code escalationDays <= 0}) means the
     * item never escalates — no escalation period is invented here either.
     */
    private String rung(LocalDate asOf, LocalDate due, Term term) {
        if (asOf.isBefore(due)) {
            return null;
        }
        LocalDate overdueFrom = due.plusDays(term.graceDays());
        if (!asOf.isAfter(overdueFrom)) {
            return DUE;
        }
        if (term.escalationDays() <= 0) {
            return OVERDUE;
        }
        return asOf.isAfter(overdueFrom.plusDays(term.escalationDays())) ? ESCALATED : OVERDUE;
    }

    private int rank(String status) {
        return RUNG.getOrDefault(status, 0);
    }

    private LocalDate parseDate(String raw, String field) {
        if (raw == null || raw.isBlank()) {
            if ("asOf".equals(field)) {
                return LocalDate.now();
            }
            throw ApiException.badRequest(field + " is required");
        }
        try {
            return LocalDate.parse(raw.trim());
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest(field + " must be an ISO date (yyyy-MM-dd), got '" + raw + "'");
        }
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
