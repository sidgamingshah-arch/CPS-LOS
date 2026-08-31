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
 * Seeds the {@code RATING_MODIFIER_POLICY} master — the config record that BOUNDS every rating
 * modifier (parent / government / guarantee support uplift and the credit-policy notch up/down) in
 * risk-service. Every maximum, coverage threshold, liability weight and notch count the modifier
 * engine uses is read from here: nothing on that path is hard-coded in Java, so a regime or a
 * segment is an overlay record rather than a code branch.
 *
 * <p>Resolution in the consumer (risk-service {@code RatingModifierPolicyClient}), most specific
 * first: {@code (segment, jurisdiction)} → {@code (default, jurisdiction)} → {@code (segment, —)} →
 * {@code (default, —)}. This seeder therefore ships three records: the platform default, a stricter
 * IN-RBI regime overlay, and a stricter SME segment record — which together demonstrate both axes.
 *
 * <p>Seeding is per-record and ABSENT-ONLY via {@link MasterDataService#seedIfAbsent}: a bank's own
 * maker-checker-approved payload is never overwritten, and a record delivered into an already-
 * populated (live) installation is stamped on the audit trail. A single unseedable record must never
 * stop config-service booting — every other service would fall back to its built-in packs — so each
 * delivery is individually guarded, exactly like {@code MasterSeeder}.</p>
 */
@Component
@Order(21)
public class RatingModifierPolicySeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(RatingModifierPolicySeeder.class);

    private static final String TYPE = "RATING_MODIFIER_POLICY";

    private final MasterDataService masters;

    /** True when the store already held masters when this run began — a release roll-out, not a bootstrap. */
    private boolean rollout;

    public RatingModifierPolicySeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        // Read ONCE, BEFORE seeding: a populated store means this delivery lands in a live
        // installation, where ACTIVE config appearing from nowhere must be explainable.
        rollout = masters.hasAny();

        // ---- platform default (no jurisdiction) --------------------------------------------
        // Uplift ceilings are per KIND; an ABSENT kind means ZERO in the engine (the conservative
        // no-op), never a defaulted figure. maxTotalUpliftNotches caps the SUM of every confirmed
        // uplift on one rating; maxTotalNotchesFromModelGrade caps how far the grade of record may
        // ever sit from the model's own grade, which is what stops a modifier being used to walk
        // past the per-actor override-notch authority. allowCrossInvestmentGrade=false forbids an
        // uplift lifting a sub-investment-grade obligor across the investment-grade boundary.
        seed("default", null, map(
                "allowCrossInvestmentGrade", false,
                "maxUpliftNotches", map(
                        "PARENT_SUPPORT", 3,
                        "GOVERNMENT_SUPPORT", 2,
                        "GUARANTEE_SUPPORT", 2,
                        "CREDIT_POLICY", 1),
                "maxDowngradeNotches", map(
                        "CREDIT_POLICY", 2),
                "maxTotalUpliftNotches", 3,
                "maxTotalNotchesFromModelGrade", 4,
                "parentSupport", parentSupport(),
                "guaranteeSupport", guaranteeSupport(),
                "governmentSupport", governmentSupport(),
                "creditPolicy", creditPolicy()));

        // ---- IN-RBI regime overlay: tighter support, same engine --------------------------
        seed("default", "IN-RBI", map(
                "allowCrossInvestmentGrade", false,
                "maxUpliftNotches", map(
                        "PARENT_SUPPORT", 2,
                        "GOVERNMENT_SUPPORT", 2,
                        "GUARANTEE_SUPPORT", 1,
                        "CREDIT_POLICY", 1),
                "maxDowngradeNotches", map(
                        "CREDIT_POLICY", 2),
                "maxTotalUpliftNotches", 2,
                "maxTotalNotchesFromModelGrade", 3,
                "parentSupport", parentSupport(),
                "guaranteeSupport", guaranteeSupport(),
                "governmentSupport", governmentSupport(),
                "creditPolicy", creditPolicy()));

        // ---- SME segment record (default line): support is thinner for small obligors -----
        seed("SME", null, map(
                "allowCrossInvestmentGrade", false,
                "maxUpliftNotches", map(
                        "PARENT_SUPPORT", 1,
                        "GOVERNMENT_SUPPORT", 1,
                        "GUARANTEE_SUPPORT", 1,
                        "CREDIT_POLICY", 1),
                "maxDowngradeNotches", map(
                        "CREDIT_POLICY", 2),
                "maxTotalUpliftNotches", 1,
                "maxTotalNotchesFromModelGrade", 2,
                "parentSupport", parentSupport(),
                "guaranteeSupport", guaranteeSupport(),
                "governmentSupport", governmentSupport(),
                "creditPolicy", creditPolicy()));
    }

    /**
     * Parent/group support. {@code method} reuses the GROUP_GRADE vocabulary verbatim
     * (PARENT_ANCHORED | WORST_OF | EXPOSURE_WEIGHTED_NOTCH) so the platform carries ONE notion of a
     * parent/group grade; {@code supportNotches} has the same meaning as GROUP_GRADE's
     * {@code parent_support_notches}. The uplift anchors on the parent's authoritative grade, which
     * the policy requires to be CONFIRMED and at least investment grade before it lends support.
     */
    private static Map<String, Object> parentSupport() {
        return map(
                "method", "PARENT_ANCHORED",
                "rounding", "HALF_UP_WORSE",
                "supportNotches", 0,
                "minParentGrade", "BBB",
                "requireParentRatingConfirmed", true,
                "requireGroupStructure", true,
                "groupStructureTypes", List.of("GROUP", "JOINT_OBLIGOR", "DUAL_OBLIGOR"));
    }

    /**
     * Third-party guarantee support. Each guarantor's obligation is weighted by its LIABILITY TYPE
     * (a several-only guarantee is worth less cover than a joint-and-several one), summed, and
     * measured against the deal's exposure; the coverage ladder turns that ratio into notches.
     */
    private static Map<String, Object> guaranteeSupport() {
        return map(
                "eligibleRoles", List.of("GUARANTOR"),
                "liabilityWeights", map(
                        "JOINT_AND_SEVERAL", 1.0,
                        "JOINT", 0.75,
                        "SEVERAL", 0.5),
                "coverageThresholds", List.of(
                        map("minCoverage", 0.90, "notches", 2),
                        map("minCoverage", 0.50, "notches", 1)));
    }

    /**
     * Government support from evidence the deal already carries: a sovereign / state guarantor among
     * the participants (name or external reference matching one of these patterns), scored on its
     * weighted cover, and/or public-sector status on the obligor's own sector/segment. Ownership
     * percentage is intentionally absent — the deal's credit-inputs snapshot does not carry it, and
     * a policy must not score a number the platform cannot evidence.
     */
    private static Map<String, Object> governmentSupport() {
        return map(
                "eligibleRoles", List.of("GUARANTOR"),
                // Every shipped pattern is a MULTI-WORD sovereign phrase. A bare single word (the
                // obvious one being "SOVEREIGN") is deliberately NOT shipped: the consumer matches on
                // token boundaries, not on a bare substring, but "Sovereign Steel Pvt Ltd" would
                // still clear a one-word token — and a commercial borrower earning a sovereign uplift
                // off its trading name is precisely the failure this list exists to prevent. A bank
                // that wants a looser list can author one under maker-checker; nothing here is code.
                "sovereignEntities", List.of(
                        "GOVERNMENT OF", "GOVT OF", "MINISTRY OF", "STATE OF", "PRESIDENT OF",
                        "TREASURY OF", "REPUBLIC OF", "CENTRAL GOVERNMENT", "STATE GOVERNMENT",
                        "FEDERAL GOVERNMENT", "NATIONAL TREASURY", "SOVEREIGN GUARANTEE FUND"),
                "publicSectorSectors", List.of("PUBLIC_SECTOR", "GOVERNMENT", "SOVEREIGN", "PSU"),
                "publicSectorNotches", 1,
                "coverageThresholds", List.of(
                        map("minCoverage", 0.75, "notches", 2),
                        map("minCoverage", 0.40, "notches", 1)));
    }

    /**
     * The credit-policy notch catalogue. The proposer chooses only a reason CODE; the direction and
     * the magnitude come from here, so a human can never dial in a movement of their own choosing.
     */
    private static Map<String, Object> creditPolicy() {
        return map("reasons", List.of(
                map("code", "STRATEGIC_RELATIONSHIP", "direction", "UPGRADE", "notches", 1,
                        "label", "Board-approved strategic relationship uplift"),
                map("code", "AUDIT_QUALIFICATION", "direction", "DOWNGRADE", "notches", 1,
                        "label", "Qualified / adverse audit opinion"),
                map("code", "SECTOR_STRESS", "direction", "DOWNGRADE", "notches", 1,
                        "label", "Credit-policy sector-stress overlay"),
                map("code", "GROUP_CONTAGION", "direction", "DOWNGRADE", "notches", 2,
                        "label", "Group contagion / weak-affiliate contamination"),
                map("code", "GOVERNANCE_CONCERN", "direction", "DOWNGRADE", "notches", 1,
                        "label", "Management / governance concern per credit policy")));
    }

    /**
     * Delivers ONE shipped record, absent-only, and never lets a bad record take config-service
     * down: seeding runs on every startup and a {@code CommandLineRunner} exception aborts
     * {@code SpringApplication}, which would push every other service onto its fallback packs.
     */
    private void seed(String recordKey, String jurisdiction, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(TYPE, recordKey, jurisdiction, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{}{} — leaving it absent", TYPE, recordKey,
                    jurisdiction == null ? "" : "@" + jurisdiction, e);
        }
    }

    /** Ordered map builder (LinkedHashMap so the payload reads in the order it was authored). */
    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) {
            m.put(String.valueOf(kv[i]), kv[i + 1]);
        }
        return m;
    }
}
