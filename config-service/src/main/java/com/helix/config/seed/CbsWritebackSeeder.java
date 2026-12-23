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
 * Theme Q (Q6) — the internal notice of a core-banking delivery that did not land, seeded ABSENT-ONLY (a bank's
 * approved edit is never clobbered; a running deployment receives a missing record on its next restart): the
 * {@code CBS_DELIVERY_FAILED} email template and its route to loan operations. There is no applicant leg — the
 * notice is about the bank's own systems. No {@code CBS_ENDPOINT} record is seeded: delivery stays OFF as shipped.
 */
@Component
@Order(31)
public class CbsWritebackSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(CbsWritebackSeeder.class);

    private final MasterDataService masters;

    public CbsWritebackSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = masters.hasAny();
        seed(rollout, "EMAIL_TEMPLATE", "CBS_DELIVERY_FAILED", map(
                "subject", "Core-banking delivery {{status}} — {{feed}} {{asOf}} to {{endpoint}}",
                "body", "Delivery {{deliveryId}} of the {{feed}} batch for {{asOf}} to the core banking system "
                        + "endpoint {{endpoint}} is {{status}} after {{attempts}} attempt(s): {{reason}}. Review it "
                        + "on the CBS delivery read (GET /portfolio/api/cbs/deliveries/{{deliveryId}}); a REFUSED, "
                        + "FAILED or quarantined delivery is sent again only when a person requeues it with a reason."));
        seed(rollout, "NOTIFICATION_ROUTE", "CBS_DELIVERY_FAILED", map("roles", List.of("LOAN_OPS")));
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
