package com.helix.common.notify;

import java.util.Map;

/**
 * BDB H.4: an optional hook a service declares to HOLD the customer-facing (applicant) legs of a lifecycle notice until
 * a named person releases them — e.g. decision-service holds the applicant's notice of an AUTOMATED decline.
 *
 * <p>Consulted by {@link LifecycleNoticeService} while it resolves a delivery, OUTSIDE any transaction, only when the
 * notice has applicant legs to send. The internal notice is never held. A gate that cannot decide (an owner outage)
 * throws, so the delivery is retried rather than sent to the applicant unreviewed.</p>
 */
public interface ApplicantNoticeGate {

    /**
     * Null when the applicant legs may go out now; otherwise the reason they are held (people-readable, stated on the
     * notice row as {@code HELD: <reason>}).
     */
    String holdReason(LifecycleNotice notice, Map<String, Object> vars);
}
