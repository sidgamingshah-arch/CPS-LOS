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
 * Seeds the NOTCH-EQUIVALENCE masters that translate each rating agency's OWN scale onto the
 * platform's internal master ladder (R10-I), plus the policy that decides which of several
 * concurrent external ratings a jurisdiction consumes.
 *
 * <p>This is the mapping "internal vs external rating comparison" always needed and never had. It
 * lives in CONFIG, not code: a bank re-authors S&P's or Moody's notch alignment through the same
 * maker-checker master engine as every other regime parameter, and counterparty-service reads it at
 * runtime. There is deliberately NO built-in fallback table on the consumer side — an agency value
 * with no authored equivalence is recorded and reported as UNMAPPED and is never approximated onto a
 * nearby grade, which also means a config outage can never silently move a capital risk weight.
 *
 * <p>Seeding is ABSENT-ONLY per record via {@link MasterDataService#seedIfAbsent}: it runs on every
 * startup so a later release can deliver a NEW agency into a live deployment, and it never
 * overwrites a bank's own authored payload. {@code hasAny()} is read ONCE before any seeding — it
 * only decides whether a delivery into an already-populated store is stamped on the audit trail, and
 * must never gate the seeding itself.
 */
@Component
@Order(21)
public class ExternalRatingEquivalenceSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ExternalRatingEquivalenceSeeder.class);

    /** Master type read by counterparty-service's external-rating register (recordKey = agency). */
    static final String EQUIVALENCE = "EXTERNAL_RATING_EQUIVALENCE";

    /** Selection + acceptance-gate policy for the register (recordKey = DEFAULT). */
    static final String POLICY = "EXTERNAL_RATING_POLICY";

    /** The platform's internal master rating ladder, best→worst (risk-service's MasterScale). */
    private static final List<String> INTERNAL_LADDER =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    private final MasterDataService masters;

    private boolean rollout;
    private int failures;

    public ExternalRatingEquivalenceSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        rollout = masters.hasAny();
        failures = 0;

        // S&P and Fitch share the +/- long-term notation; Moody's uses its own. Each agency is its
        // own record so a bank can re-author one alignment without touching the others.
        seed(EQUIVALENCE, "SP", payload("S&P Global", "LONG_TERM_ISSUER", plusMinusScale()));
        seed(EQUIVALENCE, "FITCH", payload("Fitch Ratings", "LONG_TERM_ISSUER", plusMinusScale()));
        seed(EQUIVALENCE, "MOODYS", payload("Moody's", "LONG_TERM_ISSUER", moodysScale()));

        // Selection policy. MOST_CONSERVATIVE (the weakest eligible rating wins) and the acceptance
        // gate are both deliberately conservative defaults: a fed rating reaches the deterministic
        // ECRA path only after a named human accepts it.
        Map<String, Object> policy = new LinkedHashMap<>();
        policy.put("label", "External-rating selection & acceptance policy");
        policy.put("requireHumanAcceptance", true);
        policy.put("selection", "MOST_CONSERVATIVE");
        policy.put("ratingTypePreference", "ISSUER");
        policy.put("agencyPriority", List.of("SP", "MOODYS", "FITCH", "CRISIL", "ICRA"));
        policy.put("internalLadder", INTERNAL_LADDER);
        seed(POLICY, "DEFAULT", policy);

        if (failures > 0) {
            log.warn("{} external-rating equivalence master(s) could not be seeded — left absent", failures);
        }
    }

    /**
     * Delivers ONE shipped record, absent-only, never letting a bad record take the service down: a
     * {@code CommandLineRunner} exception aborts {@code SpringApplication}, which would push every
     * other service onto its conservative built-in fallbacks. Each call is its own transaction
     * (through the {@link MasterDataService} proxy), so continuing after a failure is safe.
     */
    private void seed(String masterType, String recordKey, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(masterType, recordKey, null, payload, rollout);
        } catch (RuntimeException e) {
            failures++;
            log.error("Could not seed shipped master {}/{} — leaving it absent", masterType, recordKey, e);
        }
    }

    private Map<String, Object> payload(String agencyName, String scaleType, Map<String, Object> scaleMap) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("agencyName", agencyName);
        p.put("scaleType", scaleType);
        p.put("internalLadder", INTERNAL_LADDER);
        p.put("scaleMap", scaleMap);
        p.put("note", "Agency scale value -> internal master-ladder grade. A value absent from "
                + "scaleMap resolves UNMAPPED and is never approximated onto a nearby grade.");
        return p;
    }

    /** S&P / Fitch long-term issuer scale onto the internal ladder. */
    private Map<String, Object> plusMinusScale() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("AAA", "AAA");
        m.put("AA+", "AA");
        m.put("AA", "AA");
        m.put("AA-", "AA");
        m.put("A+", "A");
        m.put("A", "A");
        m.put("A-", "A");
        m.put("BBB+", "BBB");
        m.put("BBB", "BBB");
        m.put("BBB-", "BBB");
        m.put("BB+", "BB");
        m.put("BB", "BB");
        m.put("BB-", "BB");
        m.put("B+", "B");
        m.put("B", "B");
        m.put("B-", "B");
        m.put("CCC+", "CCC");
        m.put("CCC", "CCC");
        m.put("CCC-", "CCC");
        m.put("CC", "CC");
        m.put("C", "C");
        m.put("D", "D");
        return m;
    }

    /** Moody's long-term issuer scale onto the internal ladder. */
    private Map<String, Object> moodysScale() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("Aaa", "AAA");
        m.put("Aa1", "AA");
        m.put("Aa2", "AA");
        m.put("Aa3", "AA");
        m.put("A1", "A");
        m.put("A2", "A");
        m.put("A3", "A");
        m.put("Baa1", "BBB");
        m.put("Baa2", "BBB");
        m.put("Baa3", "BBB");
        m.put("Ba1", "BB");
        m.put("Ba2", "BB");
        m.put("Ba3", "BB");
        m.put("B1", "B");
        m.put("B2", "B");
        m.put("B3", "B");
        m.put("Caa1", "CCC");
        m.put("Caa2", "CCC");
        m.put("Caa3", "CCC");
        m.put("Ca", "CC");
        m.put("C", "C");
        return m;
    }
}
