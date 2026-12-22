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
 * BDB week 2, lane C (Theme M): the two read-only reporting principals, and the wording and route of a scheduled
 * report send. Absent-only, like {@link MasterSeeder}. NO {@code REPORT_SCHEDULE} is seeded: nothing is sent until
 * the bank configures a schedule through maker-checker.
 *
 * <ul>
 *   <li>{@code powerbi.reader}: the Power BI service principal. DECLARED {@code SERVICE} (an ordinary dotted name,
 *       so the declaration is what makes it non-human), holding only {@code REPORT_READER_SERVICE} — which reads the
 *       JSON datasets and is refused every write (helix-common {@code ReadOnlyPrincipalGuard}).</li>
 *   <li>{@code system.report-reader}: portfolio-service's reader of the owners' {@code /api/report-sources/**}
 *       reads; the same single role, the same refusal of writes.</li>
 * </ul>
 */
@Component
@Order(22)
public class ReportingSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ReportingSeeder.class);

    private final MasterDataService masters;
    private boolean rollout;

    public ReportingSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        // A store that already holds report definitions is an existing install: audit the delivery.
        rollout = !masters.listActive("REPORT_DEFINITION").isEmpty();
        seed("ACTOR_ROLE", "powerbi.reader", map(
                "displayName", "Power BI dataset reader (read-only service principal)",
                "roles", List.of("REPORT_READER_SERVICE"),
                "principalKind", "SERVICE"));
        seed("ACTOR_ROLE", "system.report-reader", map(
                "displayName", "Report-builder source reader (read-only service principal)",
                "roles", List.of("REPORT_READER_SERVICE"),
                "principalKind", "SERVICE"));
        seed("EMAIL_TEMPLATE", "REPORT_SCHEDULED_SEND", map(
                "subject", "Scheduled report: {{reportTitle}} ({{period}})",
                "body", "The scheduled report {{reportTitle}} ({{reportKey}}, {{cadence}}) is ready for {{period}}. "
                        + "Open it in Helix: Report Builder, saved report {{reportKey}}. It shows the rows your own "
                        + "access allows; this message carries none of them."));
        // The schedule's recipient roles ride on the notice itself (addressedRoles); the route adds none.
        seed("NOTIFICATION_ROUTE", "REPORT_SCHEDULED_SEND", map("roles", List.of()));
    }

    private void seed(String type, String key, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }
}
