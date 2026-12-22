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
 * BDB H.5 — what the automated-decision monitoring, QA sampling and kill switch need, seeded ABSENT-ONLY (a bank's
 * approved edit is never clobbered; a running deployment receives a missing record on its next restart):
 * <ul>
 *   <li>the Head of Credit persona {@code credit.head} (CREDIT_HEAD), who with the CRO may pull the kill switch;</li>
 *   <li>the QA review queue {@code auto-decision-qa.queue} (credit officers; the Head of Credit supervises);</li>
 *   <li>the internal notices and routes of the drift alert and of a suspension / resumption.</li>
 * </ul>
 * Nothing here is a threshold: the sample rate and the drift thresholds live in the AUTO_DECISION_POLICY pack.
 */
@Component
@Order(28)
public class AutoDecisionMonitoringSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionMonitoringSeeder.class);

    private final MasterDataService masters;

    public AutoDecisionMonitoringSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();
        seed(rollout, "ACTOR_ROLE", "credit.head", map("displayName", "Head of Credit", "roles", List.of("CREDIT_HEAD")));
        seed(rollout, "ASSIGNMENT_POOL", "auto-decision-qa.queue",
                map("members", List.of("credit.officer"), "supervisors", List.of("credit.head"),
                        "strategy", "ROUND_ROBIN", "slaHours", 72,
                        "description", "QA review of sampled automated credit decisions (BDB H.5)"));

        template(rollout, "AUTO_DECISION_DRIFT", "Automated decisions drifting — {{packCode}} {{schemeCode}}",
                "The automated decision lane {{packCode}} scheme {{schemeCode}} is outside its drift threshold:"
                        + " {{metric}} is {{observedText}} over the {{windowDays}} day(s) to {{windowEnd}} ({{basisText}});"
                        + " the pack allows {{thresholdText}}. Review it on the Automated decision monitoring screen and"
                        + " pull the kill switch if the policy is no longer behaving as signed.");
        route(rollout, "AUTO_DECISION_DRIFT", List.of("CRO", "CREDIT_HEAD"));
        template(rollout, "AUTO_DECISION_SUSPENDED", "Automated decisions suspended — {{scopeText}}",
                "{{suspendedBy}} suspended automated credit decisions for {{scopeText}}: {{reason}}. Every deal it covers"
                        + " is referred to the people the DoA matrix names until two people resume it.");
        route(rollout, "AUTO_DECISION_SUSPENDED", List.of("CRO", "CREDIT_HEAD", "CREDIT_OFFICER"));
        template(rollout, "AUTO_DECISION_RESUMED", "Automated decisions resumed — {{scopeText}}",
                "{{approvedBy}} approved {{requestedBy}}'s resumption of automated credit decisions for {{scopeText}}.");
        route(rollout, "AUTO_DECISION_RESUMED", List.of("CRO", "CREDIT_HEAD", "CREDIT_OFFICER"));
        template(rollout, "AUTO_DECISION_QA_SAMPLED", "QA review — automated decision on {{reference}}",
                "Automated decision #{{decisionId}} on {{reference}} ({{outcome}} under {{packCode}} v{{packVersion}},"
                        + " scheme {{schemeCode}}) was sampled for QA review. Confirm it or flag it with a reason.");
        route(rollout, "AUTO_DECISION_QA_SAMPLED", List.of());
    }

    private void template(boolean rollout, String key, String subject, String body) {
        seed(rollout, "EMAIL_TEMPLATE", key, map("subject", subject, "body", body));
    }

    private void route(boolean rollout, String key, List<String> roles) {
        seed(rollout, "NOTIFICATION_ROUTE", key, map("roles", roles));
    }

    private void seed(boolean rollout, String type, String key, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }
}
