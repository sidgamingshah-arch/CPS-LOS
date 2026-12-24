package com.helix.config.seed;

import com.helix.common.ingest.ChannelIntakePolicy;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme I (W3 lane a) — what the channel intake needs, seeded ABSENT-ONLY (a bank's approved edit is never clobbered; a
 * running deployment receives a missing record on its next restart):
 * <ul>
 *   <li>the {@code CODE_VALUE/CHANNEL} list: BRANCH (the default, a person's channel), ONLINE, PARTNER, API, and (U3a)
 *       PORTAL, the bank's own application page;</li>
 *   <li>one {@code CHANNEL_INTAKE_POLICY} per outside channel (ONLINE, PARTNER, API), each with intake and instant
 *       decision OFF, no principals and no jurisdictions, ILLUSTRATIVE. BRANCH has none: an intake on it is refused;
 *       PORTAL (U3a) has one of the same shape, validated before it is inserted;</li>
 *   <li>the internal {@code CHANNEL_DUPLICATE} notice (template + route; no {@code _APPLICANT} template, so the channel
 *       and the applicant are never told).</li>
 * </ul>
 * The caps fit the gateway: {@code maxDocuments} 5 × {@code maxDocumentBytes} 5 MiB = 25 MiB of bytes, about 33.4 MiB once
 * base64-encoded, under the gateway's default 50 MiB request cap ({@code helix.gateway.limits.size.max-bytes}) with room
 * for the JSON framing; one document's 7 MiB of base64 text is under Jackson's 20 M-character string limit.
 */
@Component
@Order(29)
public class ChannelIntakeSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ChannelIntakeSeeder.class);

    static final int SEEDED_MAX_DOCUMENTS = 5;
    static final long SEEDED_MAX_DOCUMENT_BYTES = 5L * 1024 * 1024;
    static final int SEEDED_BUDGET_MS = 5000;

    private final MasterDataService masters;

    public ChannelIntakeSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();
        List<Object> values = new ArrayList<>();
        values.add(map("code", "BRANCH", "label", "Branch", "default", true, "sortOrder", 0));
        values.add(map("code", "ONLINE", "label", "Online", "sortOrder", 1));
        values.add(map("code", "PARTNER", "label", "Partner platform", "sortOrder", 2));
        values.add(map("code", "API", "label", "Bank API client", "sortOrder", 3));
        values.add(map("code", ChannelIntakePolicy.PORTAL, "label", "Bank's application page", "sortOrder", 4));
        seed(rollout, "CODE_VALUE", "CHANNEL", map("domain", "CHANNEL", "label", "Source channel", "values", values));

        for (String channel : List.of("ONLINE", "PARTNER", "API")) {
            seed(rollout, "CHANNEL_INTAKE_POLICY", channel, map(
                    "intakeEnabled", false,
                    "instantDecision", false,
                    "principals", List.of(),
                    "jurisdictions", List.of(),
                    "requiredDocuments", List.of("FINANCIAL_STATEMENT", "KYC_ID"),
                    "decisionLatencyBudgetMs", SEEDED_BUDGET_MS,
                    "maxDocuments", SEEDED_MAX_DOCUMENTS,
                    "maxDocumentBytes", SEEDED_MAX_DOCUMENT_BYTES,
                    "illustrative", true));
        }
        // U3a: the bank's own application page, the first-party channel. OFF, no principal, no jurisdiction,
        // illustrative; validated by the shared schema BEFORE it is inserted (seedIfAbsent does not validate).
        Map<String, Object> portal = map(
                "intakeEnabled", false,
                "instantDecision", false,
                "principals", List.of(),
                "jurisdictions", List.of(),
                "requiredDocuments", List.of("FINANCIAL_STATEMENT", "KYC_ID"),
                "decisionLatencyBudgetMs", SEEDED_BUDGET_MS,
                "maxDocuments", SEEDED_MAX_DOCUMENTS,
                "maxDocumentBytes", SEEDED_MAX_DOCUMENT_BYTES,
                "illustrative", true);
        List<String> portalProblems = ChannelIntakePolicy.problems(ChannelIntakePolicy.PORTAL, portal);
        if (portalProblems.isEmpty()) {
            seed(rollout, ChannelIntakePolicy.TYPE, ChannelIntakePolicy.PORTAL, portal);
        } else {
            log.error("The shipped {}/{} is refused by its own schema ({}) — leaving it absent",
                    ChannelIntakePolicy.TYPE, ChannelIntakePolicy.PORTAL, portalProblems);
        }

        seed(rollout, "EMAIL_TEMPLATE", "CHANNEL_DUPLICATE", map(
                "subject", "Possible duplicate application — {{reference}}",
                "body", "Application {{reference}} ({{channelText}}) is for counterparty {{counterpartyRef}}, which already"
                        + " has open application {{otherRef}} ({{otherChannelText}}). Check whether the customer applied"
                        + " twice before the case goes further. The channel has not been told."));
        // Internal only: the RM of record is addressed by name (origination's enricher reads it live); a counterparty
        // with no RM of record goes to the roles below. Never the applicant (no CHANNEL_DUPLICATE_APPLICANT template).
        seed(rollout, "NOTIFICATION_ROUTE", "CHANNEL_DUPLICATE", map("roles", List.of(),
                "unownedRoles", List.of("RM_HEAD")));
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
