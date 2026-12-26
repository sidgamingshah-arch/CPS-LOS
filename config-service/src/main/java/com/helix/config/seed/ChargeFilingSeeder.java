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
 * U4 lane a — the internal notices of decision-service's charge filing outbox, seeded ABSENT-ONLY (a bank's approved
 * edit is never clobbered; a running deployment receives a missing record on its next restart): the
 * {@code CHARGE_FILING_FAILED} and {@code CHARGE_FILING_OVERDUE} email templates and their routes to credit
 * administration. There is no applicant leg — the notices are about the bank's own filing — and the wording names the
 * filing reference, never the chargor. No {@code FILING_ENDPOINT} and no {@code CHARGE_FILING_RULE} record is seeded:
 * filing stays OFF and every deadline reads DEADLINE_NOT_GOVERNED until a bank authors them maker-checker.
 */
@Component
@Order(50)
public class ChargeFilingSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ChargeFilingSeeder.class);

    private final MasterDataService masters;

    public ChargeFilingSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();
        seed(rollout, "EMAIL_TEMPLATE", "CHARGE_FILING_FAILED", map(
                "subject", "Charge filing {{status}} — {{registryKind}} filing {{reference}}",
                "body", "Charge filing {{reference}} with the {{registryKind}} is {{status}} after {{attempts}} "
                        + "attempt(s): {{reason}}. Review it on the charge filing read (GET "
                        + "/decision/api/charge-filings/{{reference}}); a REFUSED, FAILED or quarantined filing is sent "
                        + "again only when a person requeues it with a reason, and a filing the registry rejected is "
                        + "corrected by preparing a new one."));
        seed(rollout, "NOTIFICATION_ROUTE", "CHARGE_FILING_FAILED", map("roles", List.of("CAD_OPS", "CREDIT_ADMIN")));
        seed(rollout, "EMAIL_TEMPLATE", "CHARGE_FILING_OVERDUE", map(
                "subject", "Charge filing overdue — {{registryKind}} filing {{reference}} was due {{dueDate}}",
                "body", "The charge of filing {{reference}} (deal {{applicationReference}}) with the {{registryKind}} "
                        + "was due by {{dueDate}} under rule {{ruleKey}} and is not registered (the filing is "
                        + "{{status}}). Review it on the charge filing read (GET "
                        + "/decision/api/charge-filings/{{reference}})."));
        seed(rollout, "NOTIFICATION_ROUTE", "CHARGE_FILING_OVERDUE", map("roles", List.of("CAD_OPS", "CREDIT_ADMIN")));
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
