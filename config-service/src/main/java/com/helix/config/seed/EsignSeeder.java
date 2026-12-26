package com.helix.config.seed;

import com.helix.common.dms.esign.EsignPolicy;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane b: the ILLUSTRATIVE, global, DISABLED {@code ESIGN_POLICY/DEFAULT}, so that the shipped state is a governed
 * OFF rather than an absent record. No {@code ESIGN_PROVIDER} record is seeded (the CBS precedent): enabling e-sign
 * waits for the bank's legal review, an approved provider and its host on the ESIGN egress channel. Absent-only on
 * type + key; the payload is run through {@link EsignPolicy#problems} first and left absent (logged) if it is refused.
 */
@Component
@Order(51)
public class EsignSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(EsignSeeder.class);

    private final MasterDataService masters;

    public EsignSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    /** The shipped policy: OFF and illustrative. */
    public static Map<String, Object> seed() {
        Map<String, Object> stamp = new LinkedHashMap<>();
        stamp.put("enabled", false);
        stamp.put("articles", List.of());
        stamp.put("stampBeforeSign", List.of());
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("enabled", false);
        p.put("illustrative", true);
        p.put("templates", List.of());
        p.put("methods", List.of("REMOTE_ONE_TIME_CODE", "CERTIFICATE_TOKEN"));
        p.put("maxSigners", 4);
        p.put("maxAttempts", 3);
        p.put("maxAnswerBytes", 65536);
        p.put("maxArtefactBytes", 10485760);
        p.put("stamp", stamp);
        p.put("note", "Illustrative and OFF. Enabling e-sign waits for the bank's legal review (owner decision Q7) "
                + "and an approved ESIGN_PROVIDER with its host on the ESIGN egress channel.");
        return p;
    }

    @Override
    public void run(String... args) {
        Map<String, Object> payload = seed();
        List<String> problems = EsignPolicy.problems(EsignPolicy.KEY, payload);
        if (!problems.isEmpty()) {
            log.error("The shipped {}/{} is refused by its own schema ({}) — leaving it absent", EsignPolicy.TYPE,
                    EsignPolicy.KEY, problems);
            return;
        }
        try {
            masters.seedIfAbsent(EsignPolicy.TYPE, EsignPolicy.KEY, null, payload, populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", EsignPolicy.TYPE, EsignPolicy.KEY, e);
        }
    }

    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
