package com.helix.counterparty.aaconsent;

import com.helix.common.privacy.ConfigMasters;
import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.common.privacy.DataProtection;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U3 (lane d): a daily sweep that RECORDS what the gate would find, so the register reads true without a fetch.
 *
 * <ul>
 *   <li><b>EXPIRED</b> for every ACTIVE / PAUSED consent past its expiry (a derived state made a recorded one).</li>
 *   <li><b>REVOKED</b> for every ACTIVE / PAUSED consent whose pinned {@code CONSENT_RECORD} is withdrawn (exactly one
 *       ACTIVE line of the key, reading WITHDRAWN).</li>
 *   <li><b>Strict.</b> The {@code CONSENT_RECORD}s are read once, strictly, BEFORE anything is written: an outage
 *       changes nothing (no expiry either), is logged and is stated in the run's result; it is never read as
 *       "withdrawn".</li>
 *   <li><b>Per consent.</b> Each is moved by {@link AaConsentService#recordSystem}, in its own transaction under its
 *       {@code aa-consent} {@code ref/} key, idempotently (a terminal consent gets no second event), as SYSTEM.</li>
 * </ul>
 * Runs through {@link ScheduledSweepRunner} ({@code ClusterLock.runIfFree}) as {@code system.counterparty-service};
 * {@code POST /api/sweeps/aa-consent-sweep/run-now} is a named person's act. It never moves anything but a consent's
 * status: no call row, record, counterparty or figure.
 */
@Component
@EnableScheduling
public class AaConsentSweep implements ScheduledSweep {

    private static final Logger log = LoggerFactory.getLogger(AaConsentSweep.class);
    public static final String NAME = "aa-consent-sweep";
    public static final String PRINCIPAL = AaConsentService.SYSTEM;

    private final AaConsentRepository consents;
    private final AaConsentService service;
    private final AaConsentConfig config;
    private final ScheduledSweepRunner runner;

    public AaConsentSweep(AaConsentRepository consents, AaConsentService service, AaConsentConfig config,
                          ScheduledSweepRunner runner) {
        this.consents = consents;
        this.service = service;
        this.config = config;
        this.runner = runner;
    }

    @Override
    public String name() {
        return NAME;
    }

    @Scheduled(cron = "${helix.counterparty.aa-consent-sweep.cron:0 37 3 * * *}")
    public void tick() {
        runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("triggeredBy", actor);
        List<AaConsent> open = consents.findByStatusInOrderByIdAsc(List.of(AaConsentState.ACTIVE, AaConsentState.PAUSED));
        out.put("consentsRead", open.size());
        Map<String, List<ConfigMasters.Rec>> byKey = new LinkedHashMap<>();
        try {
            for (ConfigMasters.Rec r : config.allConsentRecords()) {
                byKey.computeIfAbsent(r.recordKey(), k -> new ArrayList<>()).add(r);
            }
        } catch (ApiException e) {
            log.warn("{}: {} could not be read ({}); nothing was changed", NAME, DataProtection.CONSENT, e.getMessage());
            out.put("state", "CONSENT_RECORDS_UNREADABLE");
            out.put("reason", e.getMessage() + "; nothing was changed (an outage is never read as a withdrawal)");
            out.put("expired", 0);
            out.put("revoked", 0);
            return out;
        }
        List<String> expired = new ArrayList<>();
        List<String> revoked = new ArrayList<>();
        for (AaConsent c : open) {
            String ref = c.getReference();
            if (service.recordDerivedExpiry(ref)) {
                expired.add(ref);
                continue;
            }
            List<ConfigMasters.Rec> recs = byKey.getOrDefault(c.getConsentRecordKey(), List.of());
            if (recs.size() == 1 && "WITHDRAWN".equals(DataProtection.consentStatus(recs.get(0).payload()))
                    && service.recordSystem(ref, AaConsentState.REVOKED, "CONSENT_RECORD_WITHDRAWN",
                    DataProtection.CONSENT + " " + c.getConsentRecordKey() + " was withdrawn")) {
                revoked.add(ref);
            }
        }
        out.put("state", "DONE");
        out.put("expired", expired.size());
        out.put("expiredRefs", expired);
        out.put("revoked", revoked.size());
        out.put("revokedRefs", revoked);
        return out;
    }
}
