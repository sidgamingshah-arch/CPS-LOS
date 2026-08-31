package com.helix.config.seed;

import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Ships the two counterparty-lifecycle governance masters (R10-F):
 * {@code SEGMENT_RECLASS_POLICY} and {@code RELEND_POLICY}.
 *
 * <p>These are the reason the lifecycle engine has no regime-specific {@code if} in it. "A deal at
 * the approval gate refuses a segment change", "an already-decided deal is flagged for review
 * instead", "a fraud closure may never be relent to", "who may approve" — every one of those is a
 * list in a payload here, editable through the master-data maker-checker UI like any other master.
 *
 * <p>Seeding is ABSENT-ONLY via the public {@link MasterDataService#seedIfAbsent}, so a bank's own
 * approved edits are never clobbered, and it runs on every startup so a record added in a later
 * release still reaches a running deployment. {@code masters.hasAny()} is captured BEFORE any
 * seeding, exactly as {@code MasterSeeder} does it: it decides only whether a delivered record is
 * stamped on the audit trail as a release roll-out (true on a live installation, false on a
 * first-install bootstrap), and must never gate the seeding itself.</p>
 *
 * <p>A per-record try/catch mirrors {@code MasterSeeder.seedShipped}: a {@code CommandLineRunner}
 * exception aborts {@code SpringApplication}, so one unseedable record must not stop config-service
 * from booting and push every consumer onto its built-in fallback.</p>
 */
@Component
@Order(26)
public class CounterpartyLifecycleSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(CounterpartyLifecycleSeeder.class);

    private final MasterDataService masters;

    public CounterpartyLifecycleSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();   // captured BEFORE any seeding — audit-stamp decision only
        seed(rollout, "SEGMENT_RECLASS_POLICY", "DEFAULT", segmentReclassPolicy());
        seed(rollout, "RELEND_POLICY", "DEFAULT", relendPolicy());
    }

    private void seed(boolean rollout, String type, String key, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent (consumers fall back to "
                    + "their built-in policy)", type, key, e);
        }
    }

    /**
     * SEGMENT_RECLASS_POLICY — must stay byte-identical to
     * {@code LifecycleConfigClient.SEGMENT_RECLASS_FALLBACK} in counterparty-service, so behaviour
     * is the same whether or not config-service is reachable.
     *
     * <p>The status lists ARE the documented refusal rule:</p>
     * <ul>
     *   <li>{@code blockingApplicationStatuses} — refuse (409). A deal sitting at the human approval
     *       gate must not have its segment pulled out from under the rating and spread the approver
     *       is weighing. Decide or withdraw it first.</li>
     *   <li>{@code reviewApplicationStatuses} — already decided; the approved rating of record stands
     *       and a REVIEW flag is raised for the next credit review instead of refusing.</li>
     *   <li>{@code rerateApplicationStatuses} — pre-decision; raise RE_RATE + RE_SPREAD. A status in
     *       none of the lists is treated the same way (conservative: flag it).</li>
     *   <li>{@code ignoredApplicationStatuses} — terminal; nothing to re-rate.</li>
     * </ul>
     */
    private Map<String, Object> segmentReclassPolicy() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Segment reclassification governance (built-in default)");
        p.put("reclassifiableLifecycleStatuses", List.of("ACTIVE"));
        p.put("reclassifiableRecordTypes", List.of("OBLIGOR"));
        p.put("blockingApplicationStatuses", List.of("PENDING_APPROVAL"));
        p.put("reviewApplicationStatuses", List.of("APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"));
        p.put("rerateApplicationStatuses",
                List.of("DRAFT", "INTAKE", "SPREADING", "RATING", "CAPITAL", "PRICING"));
        p.put("ignoredApplicationStatuses", List.of("DECLINED", "WITHDRAWN"));
        p.put("rerateFlagTypes", List.of("RE_RATE", "RE_SPREAD"));
        p.put("reviewFlagTypes", List.of("REVIEW"));
        p.put("approverRoles",
                List.of("CREDIT_OFFICER", "CREDIT_HEAD", "RISK_OFFICER", "CRO", "CREDIT_COMMITTEE"));
        // Who may CLEAR a raised flag. Wider than approverRoles (the analyst who re-runs the
        // scorecard and the spread is the natural clearer) but not open: clearing is the only way
        // the staleness signal disappears, and the human whose approval RAISED the flag is barred
        // from clearing it in code (segregation of duties), independently of this list.
        p.put("flagClearRoles",
                List.of("ANALYST", "CREDIT_ANALYST", "CREDIT_OPS", "CREDIT_OFFICER", "CREDIT_HEAD",
                        "RISK_OFFICER", "CRO", "CREDIT_COMMITTEE"));
        p.put("requireDealBookVisibility", true);
        return p;
    }

    /**
     * RELEND_POLICY — must stay byte-identical to {@code LifecycleConfigClient.RELEND_FALLBACK}.
     *
     * <p>{@code closureCategoryKeywords} classifies the free-text close reason recorded on the
     * {@code COUNTERPARTY_CLOSED} audit event; a category in {@code forbiddenClosureCategories}
     * refuses the reopen. {@code uncategorisedClosureReopenable=false} is fail-CLOSED: a closure
     * whose reason matches nothing must be given a categorised reason before the relationship can be
     * relent to.</p>
     */
    private Map<String, Object> relendPolicy() {
        Map<String, Object> kw = new LinkedHashMap<>();
        kw.put("FRAUD", List.of("fraud", "fraudulent", "forgery", "misrepresentation", "falsified"));
        kw.put("NEGATIVE_LIST", List.of("negative list", "negative-list", "blacklist", "debarred"));
        // Keywords are matched as SUBSTRINGS, so each one is chosen to be a safe stem: "sanctions"
        // also catches "sanctions-related" but NOT the innocent "no sanction issues found", and the
        // bare abbreviation "sdn" is deliberately NOT a keyword — it collides with the Malaysian
        // company suffix "Sdn Bhd". Where a reason still classifies wrongly, the named-human
        // override (overrideAuthorityRoles below) is the way out — not a looser keyword.
        kw.put("SANCTIONS", List.of("sanctions", "sanctioned", "ofac", "sdn list",
                "specially designated national", "embargo"));
        kw.put("WILFUL_DEFAULT", List.of("wilful default", "willful default", "wilful defaulter",
                "willful defaulter"));
        kw.put("REGULATORY_DIRECTIVE", List.of("regulatory directive", "regulator direction",
                "supervisory direction", "cease and desist"));
        kw.put("COMMERCIAL_EXIT", List.of("relationship exit", "commercial exit", "voluntary exit",
                "dormant", "low profitability", "de-marketed"));
        kw.put("REPAID_IN_FULL", List.of("repaid in full", "closed on maturity", "facility matured",
                "fully repaid"));

        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Relending to a closed obligor (built-in default)");
        p.put("reopenableLifecycleStatuses", List.of("CLOSED"));
        p.put("forbiddenClosureCategories",
                List.of("FRAUD", "NEGATIVE_LIST", "SANCTIONS", "WILFUL_DEFAULT", "REGULATORY_DIRECTIVE"));
        p.put("closureCategoryKeywords", kw);
        p.put("uncategorisedClosureReopenable", false);
        p.put("requireKycVerified", true);
        // The overdue-re-KYC leg of the same freshness rule, its own knob: relaxing
        // requireKycVerified used to leave this one unrelaxable because it was hardcoded in Java.
        p.put("requireReKycCurrent", true);
        p.put("requireProfileComplete", true);
        p.put("requireCloserDistinctFromReopener", true);
        p.put("approverRoles", List.of("CREDIT_OFFICER", "CREDIT_HEAD", "RISK_OFFICER", "CRO",
                "CREDIT_COMMITTEE", "RM_HEAD"));
        // Who may PASS a forbidden closure-category block, with a mandatory justification. The
        // narrowest list in this payload on purpose; an EMPTY list means the block cannot be
        // overridden at all. This exists because keyword classification of a free-text close reason
        // is a heuristic — without it, one misclassification would leave a relationship permanently
        // un-relendable and the only lever would be loosening this GLOBAL list for everyone.
        p.put("overrideAuthorityRoles", List.of("CRO", "CREDIT_COMMITTEE"));
        return p;
    }
}
