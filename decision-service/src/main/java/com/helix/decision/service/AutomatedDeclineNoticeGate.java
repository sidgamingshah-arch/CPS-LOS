package com.helix.decision.service;

import com.helix.common.notify.ApplicantNoticeGate;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.NoticeMasterReader;
import com.helix.decision.entity.AutoDecisionReversal;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.ApplicantNoticeReleaseRepository;
import com.helix.decision.repo.AutoDecisionReversalRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * BDB H.4 (conservative default, an open owner question): the applicant's notice of an AUTOMATED decline is HELD until
 * a named person releases it ({@code POST /api/decisions/{ref}/auto/release-notice}, person-only, never a signer of the
 * pack). Governed on the route: NOTIFICATION_ROUTE {@code LIFECYCLE_DECLINED.payload.holdApplicantWhenAutomated}
 * (absent = true). The internal notice is never held; a person's decline is never held. A route that cannot be read
 * throws, so the delivery is retried rather than sent unreviewed.
 *
 * <p>Review a-backend #4: whatever a release recorded earlier says, the legs stay HELD while people have taken the
 * decline over or are taking it over — a later decision supersedes it (an override's or an appeal's route), or an
 * override / appeal of it is OPEN or ROUTED, or (BDB week 3, review b-r2-2) people hold the case in a round routed
 * after it (pending, or sent back) while it is still the decision of record. A release is checked against those when
 * it is made, but a delivery that was still retrying acts on it later, so they are checked again here, at every
 * delivery attempt. A superseded decline's
 * applicant notice is never sent (its release is refused too); one whose reversal then failed (ROUTE_FAILED) is held
 * until a person releases it again.</p>
 */
@Component
public class AutomatedDeclineNoticeGate implements ApplicantNoticeGate {

    public static final String FLAG = "holdApplicantWhenAutomated";

    /**
     * BDB week 3, lane b — THE hold predicate (lane a's channel status reads it, so a channel never shows APPROVED while
     * the applicant's notice is held): an AUTOMATED decision whose outcome is DECLINE, APPROVE or CONDITIONAL_APPROVE,
     * with the route flag not FALSE (null = absent = hold). The full verdict is {@link #applicantHoldReason}.
     */
    public static boolean holdsApplicantLeg(String decisionMode, String outcome, Boolean holdFlag) {
        return AutoDecisionService.MODE_AUTOMATED.equals(decisionMode)
                && ("DECLINE".equals(outcome) || "APPROVE".equals(outcome) || "CONDITIONAL_APPROVE".equals(outcome))
                && !Boolean.FALSE.equals(holdFlag);
    }

    /** The decided lifecycle events whose applicant leg an automated decision holds. */
    static final java.util.Set<String> HELD_EVENTS = java.util.Set.of("LIFECYCLE_DECLINED", "LIFECYCLE_APPROVED",
            "LIFECYCLE_CONDITIONALLY_APPROVED");

    private final ApplicantNoticeReleaseRepository releases;
    private final CreditDecisionRepository decisions;
    private final AutoDecisionReversalRepository reversals;
    private final ObjectProvider<NoticeMasterReader> masters;
    /** The decided notice rows (lazy: the notice service holds this gate in its own list of gates). */
    private final ObjectProvider<com.helix.common.notify.LifecycleNoticeService> notices;

    public AutomatedDeclineNoticeGate(ApplicantNoticeReleaseRepository releases, CreditDecisionRepository decisions,
                                      AutoDecisionReversalRepository reversals,
                                      ObjectProvider<NoticeMasterReader> masters,
                                      ObjectProvider<com.helix.common.notify.LifecycleNoticeService> notices) {
        this.releases = releases;
        this.decisions = decisions;
        this.reversals = reversals;
        this.masters = masters;
        this.notices = notices;
    }

    @Override
    public String holdReason(LifecycleNotice notice, Map<String, Object> vars) {
        if (notice == null || !HELD_EVENTS.contains(notice.getEventType())) return null;
        Object mode = vars == null ? null : vars.get("decisionMode");
        String m = mode == null ? null : String.valueOf(mode);
        if (!AutoDecisionService.MODE_AUTOMATED.equals(m)) return null;
        Long decisionId = decisionId(notice.getDedupeKey());
        if (decisionId == null) return null;
        String outcome = outcomeOf(notice.getEventType());
        return verdict(notice.getSubjectRef(), decisionId, m, outcome, notice.getEventType(), notice.getJurisdiction());
    }

    /**
     * BDB week 3, lane b — the full verdict for one credit decision: the reason {@link #holdReason} would give its
     * decided notice's applicant leg, or null when that leg is not held. It combines {@link #holdsApplicantLeg}, the
     * under-review state, the release record and the route flag, read for the decision's own event type and — review
     * b-governance-3 — the jurisdiction of the decision's OWN decided notice row (dedupe {@code decision:<id>}), the very
     * input {@link #holdReason} reads, so a jurisdiction-specific {@code holdApplicantWhenAutomated} resolves the same
     * record for both. (A decision row states no jurisdiction of its own; with no notice row recorded the route's
     * default record is read, as for a notice that states none.) Fail closed: when the notice row or the route cannot
     * be read the leg is answered HELD, with the reason.
     */
    public String applicantHoldReason(CreditDecision d) {
        if (d == null || d.getId() == null || !"DECIDED".equals(d.getStatus())) return null;
        String event = eventOf(d.getOutcome());
        if (event == null || !AutoDecisionService.MODE_AUTOMATED.equals(d.getDecisionMode())) return null;
        try {
            LifecycleNotice row = decidedNotice(d.getApplicationReference(), d.getId());
            return verdict(d.getApplicationReference(), d.getId(), d.getDecisionMode(), d.getOutcome(),
                    row == null ? event : row.getEventType(), row == null ? null : row.getJurisdiction());
        } catch (RuntimeException e) {
            return "whether the applicant's notice of automated decision #" + d.getId() + " is held cannot be decided ("
                    + (e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage())
                    + "), so it is treated as held";
        }
    }

    /** The decided notice row of automated decision {@code decisionId} (dedupe {@code decision:<id>}), or null. */
    LifecycleNotice decidedNotice(String reference, Long decisionId) {
        com.helix.common.notify.LifecycleNoticeService ns = notices == null ? null : notices.getIfAvailable();
        if (ns == null) return null;
        for (LifecycleNotice n : ns.forSubject(reference)) {
            if (HELD_EVENTS.contains(n.getEventType()) && ("decision:" + decisionId).equals(n.getDedupeKey())) return n;
        }
        return null;
    }

    private String verdict(String reference, Long decisionId, String mode, String outcome, String event,
                           String jurisdiction) {
        if (!holdsApplicantLeg(mode, outcome, null)) return null;
        String review = underReview(reference, decisionId, outcome);
        if (review != null) return review;
        if (releases.findByDecisionId(decisionId).isPresent()) return null;
        NoticeMasterReader m = masters.getIfAvailable();
        Boolean hold = m == null ? Boolean.TRUE : m.routeFlag(event, jurisdiction, FLAG, true);
        if (hold == null) {
            throw new IllegalStateException("NOTIFICATION_ROUTE could not be read, so whether the applicant's notice of"
                    + " an automated decision is held cannot be decided");
        }
        if (!holdsApplicantLeg(mode, outcome, hold)) return null;
        return "the applicant's notice of automated decision #" + decisionId + " waits for a named person's release"
                + " (Deal Workspace · automated lane, or POST /decision/api/decisions/" + reference
                + "/auto/release-notice)";
    }

    /** The decided-notice event of an outcome (null for none). */
    static String eventOf(String outcome) {
        if (outcome == null) return null;
        return switch (outcome) {
            case "DECLINE" -> "LIFECYCLE_DECLINED";
            case "APPROVE" -> "LIFECYCLE_APPROVED";
            case "CONDITIONAL_APPROVE" -> "LIFECYCLE_CONDITIONALLY_APPROVED";
            default -> null;
        };
    }

    static String outcomeOf(String event) {
        return switch (event) {
            case "LIFECYCLE_DECLINED" -> "DECLINE";
            case "LIFECYCLE_APPROVED" -> "APPROVE";
            case "LIFECYCLE_CONDITIONALLY_APPROVED" -> "CONDITIONAL_APPROVE";
            default -> null;
        };
    }

    /**
     * Why the decline is in people's hands (local reads; null when it is not): superseded by a later decision of the
     * application — or, BDB week 3, taken off record by a later binding decision of it ({@link #laterDecision}) — or
     * under people's review: a person's round routed after it is pending or sent the case back ({@link #peoplesRound}),
     * or an override / appeal of it is OPEN or ROUTED. {@code reference} is the notice's subject — the
     * decision's application reference — which narrows the supersession read to the indexed column. Also read by the
     * Deal Workspace's release history ({@link AutoDecisionReversalService#releasesFor}), so the screen and the gate say
     * the same thing.
     */
    String underReview(String reference, Long decisionId) {
        CreditDecision d = decisions.findById(decisionId).orElse(null);
        return underReview(reference, decisionId, d == null ? null : d.getOutcome());
    }

    /** {@link #underReview(String, Long)} for a decision whose {@code outcome} is known (it words the noun). */
    String underReview(String reference, Long decisionId, String outcome) {
        CreditDecision later = laterDecision(reference, decisionId);
        if (later != null) {
            return "automated decision #" + decisionId + " " + laterClause(decisionId, later)
                    + ", so its notice is not sent to the applicant";
        }
        CreditDecision round = peoplesRound(reference, decisionId);
        if (round != null) {
            return "automated " + noun(outcome) + " #" + decisionId + " " + roundClause(round) + "; it is still the"
                    + " decision of record, but the applicant's notice waits until people decide the case";
        }
        List<AutoDecisionReversal> open = reversals.findByDecisionIdOrderByIdDesc(decisionId);
        for (AutoDecisionReversal r : open == null ? List.<AutoDecisionReversal>of() : open) {
            if ("OPEN".equals(r.getStatus()) || "ROUTED".equals(r.getStatus())) {
                return "the " + r.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId() + " of automated decision #"
                        + decisionId + " is " + r.getStatus().toLowerCase(Locale.ROOT) + ", so the applicant's notice"
                        + " waits while people review the " + noun(outcome);
            }
        }
        return null;
    }

    /** Review b-r2-1: the noun a person reads for an automated decision's outcome — "approval" or "decline". */
    static String noun(String outcome) {
        return "APPROVE".equals(outcome) || "CONDITIONAL_APPROVE".equals(outcome) ? "approval" : "decline";
    }

    /**
     * BDB week 3 (review b-correctness-1, b-r2-2): the decision that took automated decision {@code decisionId} out of
     * the record, or null while it is still the decision of record. Read the way origination derives the status of
     * record ({@code StatusOfRecord}) and the lane reads a standing approval: a row naming it in
     * {@code supersedesDecisionId} (an override's or an appeal's route) is found first; otherwise the first later
     * DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE of the application — a binding decision people made after it (a
     * re-route of an automated APPROVAL goes to people through the ordinary route, a {@code STANDING_DECISION} REFER,
     * which names nothing it supersedes). A later PENDING_APPROVAL round or DECIDED REFER (a send-back) lifts nothing:
     * the automated decision stays the decision of record and is under people's review instead
     * ({@link #peoplesRound}). (A declined deal is never re-routed except by a reversal, so for a decline this is the
     * rule it always had.) One rule for the notice gate, the release and the release's readiness
     * ({@link AutoDecisionReversalService}). Local reads only.
     */
    CreditDecision laterDecision(String reference, Long decisionId) {
        CreditDecision later = decisions.findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(reference,
                decisionId).orElse(null);
        if (later != null) return later;
        for (CreditDecision d : laterRows(reference, decisionId)) {
            if (binding(d)) return d;
        }
        return null;
    }

    /**
     * Review b-r2-2: the newest row people wrote after automated decision {@code decisionId} when none of them took it
     * off record ({@link #laterDecision} is null) — a round still PENDING_APPROVAL, or a send-back (DECIDED REFER). The
     * automated decision is then still the decision of record, under people's review: its applicant notice waits for
     * their decision, which, once binding, takes it off record and tells the applicant itself. Null when no row was
     * written after it, or when one took it off record. Local reads only.
     */
    CreditDecision peoplesRound(String reference, Long decisionId) {
        if (laterDecision(reference, decisionId) != null) return null;
        List<CreditDecision> rows = laterRows(reference, decisionId);
        return rows.isEmpty() ? null : rows.get(rows.size() - 1);
    }

    private List<CreditDecision> laterRows(String reference, Long decisionId) {
        List<CreditDecision> rows = decisions.findByApplicationReferenceAndIdGreaterThanOrderByIdAsc(reference,
                decisionId);
        return rows == null ? List.of() : rows;
    }

    /** A DECIDED APPROVE / CONDITIONAL_APPROVE / DECLINE: binding, as {@code StatusOfRecord} reads a row. */
    static boolean binding(CreditDecision d) {
        return d != null && "DECIDED".equals(d.getStatus()) && ("APPROVE".equals(d.getOutcome())
                || "CONDITIONAL_APPROVE".equals(d.getOutcome()) || "DECLINE".equals(d.getOutcome()));
    }

    /** How {@code later} ({@link #laterDecision}) took automated decision {@code decisionId} out of the record. */
    static String laterClause(Long decisionId, CreditDecision later) {
        if (decisionId.equals(later.getSupersedesDecisionId())) {
            return "was superseded by decision #" + later.getId() + " (an override or an appeal)";
        }
        return "is no longer the decision of record: " + (AutoDecisionService.MODE_AUTOMATED.equals(later.getDecisionMode())
                ? "the automated lane" : "people") + " decided the case after it (decision #" + later.getId() + ", "
                + later.getStatus() + (later.getOutcome() == null ? "" : " " + later.getOutcome()) + ")";
    }

    /** How people hold the case in {@code round} ({@link #peoplesRound}) — "is under review: …". */
    static String roundClause(CreditDecision round) {
        if ("PENDING_APPROVAL".equals(round.getStatus())) {
            return "is under review: people routed the case again after it, and decision #" + round.getId()
                    + " is PENDING_APPROVAL" + (round.getRequiredAuthority() == null ? ""
                    : " with " + round.getRequiredAuthority());
        }
        if ("DECIDED".equals(round.getStatus()) && "REFER".equals(round.getOutcome())) {
            return "is under review: people sent the case back after it (decision #" + round.getId()
                    + ", DECIDED REFER) and have not decided it since";
        }
        return "is under review: people routed the case again after it (decision #" + round.getId() + ", "
                + round.getStatus() + (round.getOutcome() == null ? "" : " " + round.getOutcome()) + ")";
    }

    static Long decisionId(String dedupeKey) {
        if (dedupeKey == null || !dedupeKey.startsWith("decision:")) return null;
        try {
            return Long.parseLong(dedupeKey.substring("decision:".length()).trim());
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
