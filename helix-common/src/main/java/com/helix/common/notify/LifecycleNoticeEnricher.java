package com.helix.common.notify;

import java.util.List;
import java.util.Map;

/**
 * A service's own facts about a lifecycle notice, read at DELIVERY time — after the act committed, outside every
 * transaction — so the act itself never waits on another service (Theme J). decision-service states the applicant's
 * counterparty and the RM of record from origination / counterparty-service; a service whose act already knows them
 * needs none.
 *
 * <p>Contract: never invent. A fact the enricher cannot read is left null and named in {@code notStated}; a read that
 * failed because an owner is DOWN is thrown, so the notice stays PENDING and the sweep retries it rather than
 * delivering a notice to fewer people than it is owed to.</p>
 */
public interface LifecycleNoticeEnricher {

    /** Whether this enricher states facts for the notice (by event type / subject type). */
    boolean supports(LifecycleNotice notice);

    /** The facts; throw on an owner outage (the notice is retried), return {@link Enrichment#none()} when none apply. */
    Enrichment enrich(LifecycleNotice notice);

    /**
     * @param counterpartyRef the applicant's counterparty (keys APPLICANT_CHANNEL_PREFERENCE), or null
     * @param recipients      further named people to address (e.g. the RM of record)
     * @param vars            further template facts, quoted verbatim
     * @param notStated       facts that could not be stated, with the reason (rendered, never guessed)
     */
    record Enrichment(String counterpartyRef, List<String> recipients, Map<String, Object> vars,
                      Map<String, String> notStated) {
        public static Enrichment none() {
            return new Enrichment(null, List.of(), Map.of(), Map.of());
        }
    }
}
