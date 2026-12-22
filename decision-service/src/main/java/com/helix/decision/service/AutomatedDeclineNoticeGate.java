package com.helix.decision.service;

import com.helix.common.notify.ApplicantNoticeGate;
import com.helix.common.notify.LifecycleNotice;
import com.helix.common.notify.NoticeMasterReader;
import com.helix.decision.repo.ApplicantNoticeReleaseRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * BDB H.4 (conservative default, an open owner question): the applicant's notice of an AUTOMATED decline is HELD until
 * a named person releases it ({@code POST /api/decisions/{ref}/auto/release-notice}, person-only, never a signer of the
 * pack). Governed on the route: NOTIFICATION_ROUTE {@code LIFECYCLE_DECLINED.payload.holdApplicantWhenAutomated}
 * (absent = true). The internal notice is never held; a person's decline is never held. A route that cannot be read
 * throws, so the delivery is retried rather than sent unreviewed.
 */
@Component
public class AutomatedDeclineNoticeGate implements ApplicantNoticeGate {

    public static final String FLAG = "holdApplicantWhenAutomated";

    private final ApplicantNoticeReleaseRepository releases;
    private final ObjectProvider<NoticeMasterReader> masters;

    public AutomatedDeclineNoticeGate(ApplicantNoticeReleaseRepository releases,
                                      ObjectProvider<NoticeMasterReader> masters) {
        this.releases = releases;
        this.masters = masters;
    }

    @Override
    public String holdReason(LifecycleNotice notice, Map<String, Object> vars) {
        if (notice == null || !"LIFECYCLE_DECLINED".equals(notice.getEventType())) return null;
        Object mode = vars == null ? null : vars.get("decisionMode");
        if (!AutoDecisionService.MODE_AUTOMATED.equals(mode == null ? null : String.valueOf(mode))) return null;
        Long decisionId = decisionId(notice.getDedupeKey());
        if (decisionId == null) return null;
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

    static Long decisionId(String dedupeKey) {
        if (dedupeKey == null || !dedupeKey.startsWith("decision:")) return null;
        try {
            return Long.parseLong(dedupeKey.substring("decision:".length()).trim());
        } catch (NumberFormatException e) {
            return null;
        }
    }
}
