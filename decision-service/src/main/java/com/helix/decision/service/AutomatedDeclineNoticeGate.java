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
 * override / appeal of it is OPEN or ROUTED. A release is checked against those when it is made, but a delivery that
 * was still retrying acts on it later, so they are checked again here, at every delivery attempt. A superseded decline's
 * applicant notice is never sent (its release is refused too); one whose reversal then failed (ROUTE_FAILED) is held
 * until a person releases it again.</p>
 */
@Component
public class AutomatedDeclineNoticeGate implements ApplicantNoticeGate {

    public static final String FLAG = "holdApplicantWhenAutomated";

    private final ApplicantNoticeReleaseRepository releases;
    private final CreditDecisionRepository decisions;
    private final AutoDecisionReversalRepository reversals;
    private final ObjectProvider<NoticeMasterReader> masters;

    public AutomatedDeclineNoticeGate(ApplicantNoticeReleaseRepository releases, CreditDecisionRepository decisions,
                                      AutoDecisionReversalRepository reversals,
                                      ObjectProvider<NoticeMasterReader> masters) {
        this.releases = releases;
        this.decisions = decisions;
        this.reversals = reversals;
        this.masters = masters;
    }

    @Override
    public String holdReason(LifecycleNotice notice, Map<String, Object> vars) {
        if (notice == null || !"LIFECYCLE_DECLINED".equals(notice.getEventType())) return null;
        Object mode = vars == null ? null : vars.get("decisionMode");
        if (!AutoDecisionService.MODE_AUTOMATED.equals(mode == null ? null : String.valueOf(mode))) return null;
        Long decisionId = decisionId(notice.getDedupeKey());
        if (decisionId == null) return null;
        String review = underReview(notice.getSubjectRef(), decisionId);
        if (review != null) return review;
        if (releases.findByDecisionId(decisionId).isPresent()) return null;
        NoticeMasterReader m = masters.getIfAvailable();
        Boolean hold = m == null ? Boolean.TRUE : m.routeFlag(notice.getEventType(), notice.getJurisdiction(), FLAG, true);
        if (hold == null) {
            throw new IllegalStateException("NOTIFICATION_ROUTE could not be read, so whether the applicant's notice of"
                    + " an automated decline is held cannot be decided");
        }
        if (!hold) return null;
        return "the applicant's notice of automated decision #" + decisionId + " waits for a named person's release"
                + " (Deal Workspace · automated lane, or POST /decision/api/decisions/" + notice.getSubjectRef()
                + "/auto/release-notice)";
    }

    /**
     * Why the decline is in people's hands (local reads; null when it is not): superseded by a later decision of the
     * application, or an override / appeal of it OPEN or ROUTED. {@code reference} is the notice's subject — the
     * decision's application reference — which narrows the supersession read to the indexed column. Also read by the
     * Deal Workspace's release history ({@link AutoDecisionReversalService#releasesFor}), so the screen and the gate say
     * the same thing.
     */
    String underReview(String reference, Long decisionId) {
        CreditDecision later = decisions.findFirstByApplicationReferenceAndSupersedesDecisionIdOrderByIdAsc(reference,
                decisionId).orElse(null);
        if (later != null) {
            return "automated decision #" + decisionId + " was superseded by decision #" + later.getId()
                    + " (an override or an appeal), so its notice is not sent to the applicant";
        }
        List<AutoDecisionReversal> open = reversals.findByDecisionIdOrderByIdDesc(decisionId);
        for (AutoDecisionReversal r : open == null ? List.<AutoDecisionReversal>of() : open) {
            if ("OPEN".equals(r.getStatus()) || "ROUTED".equals(r.getStatus())) {
                return "the " + r.getKind().toLowerCase(Locale.ROOT) + " #" + r.getId() + " of automated decision #"
                        + decisionId + " is " + r.getStatus().toLowerCase(Locale.ROOT) + ", so the applicant's notice"
                        + " waits while people review the decline";
            }
        }
        return null;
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
