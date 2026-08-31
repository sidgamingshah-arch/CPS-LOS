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
 * Ships the {@code RATING_VALIDITY_POLICY} master — how long a confirmed rating stays valid
 * before it must be reviewed, the grace before that review is overdue, the escalation window, and
 * the caps on deferring a review (PRD §5: validity period, auto review trigger on expiry,
 * exception handling).
 *
 * <p>The whole point of shipping this as CONFIG is that risk-service holds no month count in Java:
 * with no ACTIVE record the validity check is SKIPPED rather than defaulted, and re-authoring the
 * record through maker-checker MOVES every subsequent sweep. Two records are delivered to make the
 * jurisdiction dimension real: the default line, and an {@code IN-RBI} line with a tighter
 * deferral cap.</p>
 *
 * <p>Seeding is ABSENT-ONLY per record (via {@link MasterDataService#seedIfAbsent}) and runs on
 * every startup, so these records reach an already-live installation on restart without ever
 * clobbering a bank's own maker-checker-approved edit.</p>
 *
 * <p><b>On the audit flag.</b> {@code hasAny()} is read once before this seeder's own writes, but
 * this runs at {@code @Order(24)} — AFTER {@link MasterSeeder} ({@code @Order(20)}) has already
 * populated the store — so on a FIRST install it is already true and these two records are stamped
 * {@code MASTER_SEEDED}. That is deliberate: two SYSTEM rows explaining where an ACTIVE policy came
 * from cost nothing, whereas seeding BEFORE MasterSeeder to get a false flag would make
 * MasterSeeder's own {@code hasAny()} true and flood a fresh install's trail with hundreds of
 * roll-out events. MasterSeeder is not edited here for the same reason it is not edited anywhere
 * else: parallel work would collide in it.</p>
 */
@Component
@Order(24)
public class RatingValidityPolicySeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(RatingValidityPolicySeeder.class);

    private static final String TYPE = "RATING_VALIDITY_POLICY";

    private final MasterDataService masters;

    /** True when the store already held records when this run began (release roll-out, not bootstrap). */
    private boolean rollout;

    public RatingValidityPolicySeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        // Read ONCE, before any seeding: a populated store means anything delivered now lands in a
        // live installation and must be explainable on the append-only trail.
        rollout = masters.hasAny();

        // Ordered, first-match-wins rules. A rating matches a rule when ALL of its `when`
        // conditions hold; the last rule has no conditions and is the catch-all. Grade
        // comparisons run down the platform master scale (AAA…D), so "worse than BBB" is the
        // sub-investment-grade watchlist and "worse than B" is the distressed tail — those get
        // reviewed more often than an annual performing corporate.
        seedShipped("default", null, map(
                "label", "Rating validity & review policy",
                "graceDays", 14,
                "escalationDays", 30,
                "maxExceptionDays", 90,
                "maxExceptions", 1,
                "rules", List.of(
                        map("id", "distressed-quarterly",
                                "when", map("gradeWorseThan", "B"),
                                "validityMonths", 3, "graceDays", 7, "escalationDays", 14),
                        map("id", "watchlist-semiannual",
                                "when", map("gradeWorseThan", "BBB"),
                                "validityMonths", 6, "graceDays", 7, "escalationDays", 21),
                        map("id", "high-pd-semiannual",
                                "when", map("pdGte", 0.08),
                                "validityMonths", 6),
                        map("id", "sme-semiannual",
                                "when", map("segmentIn", List.of("SME", "SMALL_BUSINESS", "MICRO")),
                                "validityMonths", 6),
                        map("id", "corporate-annual",
                                "when", map(),
                                "validityMonths", 12))));

        // Jurisdiction line: same review cadence, a tighter cap on how long a review may be
        // deferred by exception. Resolution prefers this record when the sweep names IN-RBI.
        seedShipped("default", "IN-RBI", map(
                "label", "Rating validity & review policy (RBI)",
                "graceDays", 14,
                "escalationDays", 30,
                "maxExceptionDays", 60,
                "maxExceptions", 1,
                "rules", List.of(
                        map("id", "distressed-quarterly",
                                "when", map("gradeWorseThan", "B"),
                                "validityMonths", 3, "graceDays", 7, "escalationDays", 14),
                        map("id", "watchlist-semiannual",
                                "when", map("gradeWorseThan", "BBB"),
                                "validityMonths", 6, "graceDays", 7, "escalationDays", 21),
                        map("id", "corporate-annual",
                                "when", map(),
                                "validityMonths", 12))));
    }

    /**
     * Delivers ONE shipped record, absent-only, and never lets a bad record take config-service
     * down: a {@code CommandLineRunner} exception aborts {@code SpringApplication}, which would
     * push every consuming service onto its conservative fallback. Logged at ERROR with the cause;
     * the record simply stays absent (and risk-service then SKIPS the validity check) until the
     * next restart.
     */
    private void seedShipped(String recordKey, String jurisdiction, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(TYPE, recordKey, jurisdiction, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{}{} — leaving it absent",
                    TYPE, recordKey, jurisdiction == null ? "" : "@" + jurisdiction, e);
        }
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            m.put((String) kv[i], kv[i + 1]);
        }
        return m;
    }
}
