package com.helix.config.seed;

import com.helix.common.audit.AuditService;
import com.helix.config.entity.JurisdictionProfile;
import com.helix.config.entity.RulePack;
import com.helix.config.repo.JurisdictionProfileRepository;
import com.helix.config.repo.RulePackRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.time.LocalDate;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Seeds two go-live regimes (PRD assumptions box): IN-RBI and AE-CBUAE, plus the illustrative BH-CBB pack
 * (Theme U), delivered unsigned and inactive.
 * Demonstrates the core thesis — a new regime is an overlay (different rule-pack
 * data), never a code change. Seeded packs are pre-signed by both control functions.
 */
@Component
public class RulePackSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(RulePackSeeder.class);

    private final JurisdictionProfileRepository profiles;
    private final RulePackRepository rulePacks;
    private final AuditService audit;

    /**
     * True when profiles already existed when this run began — i.e. this is a RELEASE ROLL-OUT
     * into a live installation rather than a first-install bootstrap. Only decides whether a
     * delivered profile/pack is stamped on the audit trail: a live installation must be able to
     * explain where a fully signed-off pack it never authored came from, whereas stamping the
     * bootstrap would only add hundreds of rows that tell nobody anything. It must NEVER gate the
     * seeding itself — that is exactly what the old global bail-out did.
     */
    private boolean rollout;

    /**
     * Per (jurisdiction, type) version line: was the line EMPTY when this run first touched it?
     * A release ships several codes onto one line (IN-RBI WORKFLOW_DEFINITION ships one pack per
     * segment), so "empty right now" is wrong after the first of them is inserted — the question
     * is whether the line existed before this run started. A bootstrap line is written exactly as
     * a fresh install writes it; an already-governed line receives the delivery as an unsigned
     * draft instead (see {@link #pack}).
     */
    private final Map<String, Boolean> bootstrapLine = new HashMap<>();

    public RulePackSeeder(JurisdictionProfileRepository profiles, RulePackRepository rulePacks,
                          AuditService audit) {
        this.profiles = profiles;
        this.rulePacks = rulePacks;
        this.audit = audit;
    }

    /**
     * Runs on EVERY startup, seeding each shipped profile and pack ABSENT-ONLY. There is
     * deliberately NO global "any profile already exists -> bail out" short-circuit: such a guard
     * made every profile/pack shipped in a release fresh-install-only, so a regime or a pack type
     * added in a later release would never reach an already-running deployment — which breaks the
     * config-as-data thesis (a new regime is overlay DATA, so that data has to be deliverable).
     *
     * <p>Per-record seeding is ABSENT-ONLY, never overwrite. Re-writing a pack that already
     * exists would silently clobber the bank's own dual-signed authoring: a governed rule pack
     * changes only through the version-bump + dual-sign-off path
     * ({@code ConfigService.createDraft} then {@code signOff}), never through a restart.
     * Absent-only also respects a DELIBERATE deactivation — a pack the bank superseded still HAS
     * a row, so it is skipped rather than resurrected as ACTIVE.</p>
     *
     * <p><b>Limitation (deliberate).</b> This adds missing profiles/packs; it does not reconcile
     * an existing pack's PAYLOAD. A new KEY added to an already-seeded pack (e.g. a new
     * provisioning parameter on the IN-RBI PROVISIONING pack) therefore still does not reach an
     * existing deployment. Consumers keep a conservative built-in fallback for every key they
     * read, and the regression asserts that fallback equals the seeded value — which is what
     * makes the residual gap safe. Silently rewriting a bank's authored payload on restart would
     * be the wrong fix.</p>
     */
    @Override
    public void run(String... args) {
        // Read ONCE, before any seeding: a populated store means this run is a release roll-out
        // into a live installation, so anything delivered is stamped on the audit trail. This is
        // a reporting input only — it must never short-circuit the seeding again.
        rollout = profiles.count() > 0;
        bootstrapLine.clear();
        seedRbi();
        seedCbuae();
        seedCbb();
    }

    // ------------------------------------------------------------------ IN-RBI

    private void seedRbi() {
        seedProfile("IN-RBI", this::inProfile);

        pack("rbi_sa_directions_2026", "CAPITAL_SA", "IN-RBI", capitalSa(0.0, 1.0));
        pack("rbi_ecra_2026", "ECRA_MAPPING", "IN-RBI", ecraMapping());
        pack("rbi_rating_pd_v3", "RATING_PD_MAP", "IN-RBI", ratingPdMap());
        pack("rbi_scorecard_v1", "SCORECARD", "IN-RBI", scorecard());
        pack("rbi_lgd_foundation", "LGD_MAP", "IN-RBI", lgdMap());
        pack("ind_as_109_sicr_v2", "PROVISIONING", "IN-RBI", provisioningIn());
        unsignedPack("rbi_npa_staging_v1", "NPA_STAGING", "IN-RBI", npaStagingIn());
        pack("rbi_doa_matrix", "DOA_MATRIX", "IN-RBI", doaMatrix(50_000_000d, 250_000_000d, 1_000_000_000d));
        draftPack("rbi_doa_matrix_v2", "DOA_MATRIX", "IN-RBI",
                governedDoaMatrix(doaMatrix(50_000_000d, 250_000_000d, 1_000_000_000d), "INR"));
        pack("rbi_group_grade", "GROUP_GRADE", "IN-RBI", groupGrade());
        pack("rbi_kyc_md_tiers", "CDD_TIERS", "IN-RBI", cddTiers());
        pack("rbi_large_exposure_framework", "EXPOSURE_LIMITS", "IN-RBI", exposureLimits(0.15, 0.25, "IN"));
        pack("rbi_concentration_limits", "CONCENTRATION_LIMITS", "IN-RBI", concentrationLimits(0.15, 0.25, 0.15));
        pack("rbi_pricing_v1", "PRICING", "IN-RBI", pricing(0.15, 0.075, 0.010));
        pack("workflow_mid_corp_rbi_v1", "WORKFLOW_DEFINITION", "IN-RBI",
                workflowMidCorporate("MID_CORPORATE", true));
        pack("workflow_sme_rbi_v1", "WORKFLOW_DEFINITION", "IN-RBI",
                workflowSme("SME"));
        // Theme B1-B3: the facility assessment methods (ILLUSTRATIVE — the bank's credit policy supplies the
        // real bands, margins and caps; the numbers below only make the engine runnable out of the box).
        pack("rbi_assessment_methods_illustrative", "ASSESSMENT_METHOD", "IN-RBI",
                assessmentMethods("INR", 50_000_000d, 20_000_000d));
        // BDB H.2: ILLUSTRATIVE automated-decision policy, shipped OFF (it decides nothing until a bank
        // drafts its own mode and two persons sign it).
        pack("rbi_auto_decision_sme_illustrative", "AUTO_DECISION_POLICY", "IN-RBI",
                autoDecisionPolicy("INR", 5_000_000d));
    }

    // --------------------------------------------------------------- AE-CBUAE

    private void seedCbuae() {
        seedProfile("AE-CBUAE", this::aeProfile);

        // Same engine, different numbers — overlay, not release.
        pack("cbuae_sa_basel3", "CAPITAL_SA", "AE-CBUAE", capitalSa(0.0, 1.0));
        pack("cbuae_ecra", "ECRA_MAPPING", "AE-CBUAE", ecraMapping());
        pack("cbuae_rating_pd", "RATING_PD_MAP", "AE-CBUAE", ratingPdMap());
        pack("cbuae_scorecard", "SCORECARD", "AE-CBUAE", scorecard());
        pack("cbuae_lgd", "LGD_MAP", "AE-CBUAE", lgdMap());
        pack("ifrs_9_sicr_v1", "PROVISIONING", "AE-CBUAE", provisioningAe());
        unsignedPack("cbuae_npa_staging_v1", "NPA_STAGING", "AE-CBUAE", npaStagingAe());
        pack("cbuae_doa_matrix", "DOA_MATRIX", "AE-CBUAE", doaMatrix(20_000_000d, 100_000_000d, 500_000_000d));
        draftPack("cbuae_doa_matrix_v2", "DOA_MATRIX", "AE-CBUAE",
                governedDoaMatrix(doaMatrix(20_000_000d, 100_000_000d, 500_000_000d), "AED"));
        pack("cbuae_group_grade", "GROUP_GRADE", "AE-CBUAE", groupGrade());
        pack("cbuae_aml_tiers", "CDD_TIERS", "AE-CBUAE", cddTiers());
        pack("cbuae_large_exposure", "EXPOSURE_LIMITS", "AE-CBUAE", exposureLimits(0.25, 0.25, "AE"));
        pack("cbuae_concentration_limits", "CONCENTRATION_LIMITS", "AE-CBUAE", concentrationLimits(0.25, 0.25, 0.18));
        pack("cbuae_pricing", "PRICING", "AE-CBUAE", pricing(0.135, 0.045, 0.011));
        pack("workflow_mid_corp_cbuae_v1", "WORKFLOW_DEFINITION", "AE-CBUAE",
                workflowMidCorporate("MID_CORPORATE", false));
        pack("cbuae_assessment_methods_illustrative", "ASSESSMENT_METHOD", "AE-CBUAE",
                assessmentMethods("AED", 20_000_000d, 8_000_000d));
        pack("cbuae_auto_decision_sme_illustrative", "AUTO_DECISION_POLICY", "AE-CBUAE",
                autoDecisionPolicy("AED", 2_000_000d));
    }

    // ----------------------------------------------------------------- BH-CBB

    /** The Bahrain regime's code: country BH, regulator the Central Bank of Bahrain. */
    static final String BH = "BH-CBB";

    /**
     * Theme U — the CBB / Bahrain pack. Every pack is started from the CBUAE one (IFRS 9, Basel III SA, a GCC-sized
     * DoA ladder) with its amounts restated in BHD, and every value is ILLUSTRATIVE until the bank's CBB Rulebook
     * reading supplies the real ones. Nothing here is active on delivery: each pack lands as an UNSIGNED, INACTIVE
     * v1 on its empty line and starts to apply only when a policy signer and a model-risk signer sign it (the
     * RATING_PD_MAP after its Calibration Impact Preview). Until then every BH-CBB read is the consumer's own
     * conservative fallback, exactly as for any jurisdiction with no pack. No existing jurisdiction is touched.
     * The payloads carry no extra marker key (the grade and LGD maps are closed shapes): "illustrative" is in every
     * pack code, on the seeding audit event and in docs/JURISDICTION-PACK-BH-CBB.md.
     */
    private void seedCbb() {
        seedProfile(BH, this::bhProfile);
        unsignedPack("cbb_sa_basel3_illustrative", "CAPITAL_SA", BH, capitalSa(0.0, 1.0));
        unsignedPack("cbb_ecra_illustrative", "ECRA_MAPPING", BH, ecraMapping());
        unsignedPack("cbb_rating_pd_illustrative", "RATING_PD_MAP", BH, ratingPdMap());
        unsignedPack("cbb_scorecard_illustrative", "SCORECARD", BH, scorecard());
        unsignedPack("cbb_lgd_illustrative", "LGD_MAP", BH, lgdMap());
        unsignedPack("cbb_ifrs_9_sicr_illustrative", "PROVISIONING", BH, provisioningAe());
        unsignedPack("cbb_npa_staging_illustrative", "NPA_STAGING", BH, npaStagingAe());
        // BHD tiers (about a tenth of the AED ladder at the shipped rates), declared currency and committee quorums.
        unsignedPack("cbb_doa_matrix_illustrative", "DOA_MATRIX", BH,
                governedDoaMatrix(doaMatrix(2_000_000d, 10_000_000d, 50_000_000d), "BHD"));
        unsignedPack("cbb_group_grade_illustrative", "GROUP_GRADE", BH, groupGrade());
        unsignedPack("cbb_aml_tiers_illustrative", "CDD_TIERS", BH, cddTiers());
        Map<String, Object> exposure = new LinkedHashMap<>(exposureLimits(0.25, 0.25, "BH"));
        exposure.put("currency", "BHD");
        exposure.put("capital_base", 1_000_000_000d);
        exposure.put("portfolio_base", 10_000_000_000d);
        unsignedPack("cbb_large_exposure_illustrative", "EXPOSURE_LIMITS", BH, exposure);
        unsignedPack("cbb_concentration_limits_illustrative", "CONCENTRATION_LIMITS", BH,
                concentrationLimits(0.25, 0.25, 0.18));
        unsignedPack("cbb_pricing_illustrative", "PRICING", BH, pricing(0.135, 0.055, 0.011));
        unsignedPack("workflow_mid_corp_cbb_illustrative", "WORKFLOW_DEFINITION", BH,
                workflowMidCorporate("MID_CORPORATE", false));
        unsignedPack("cbb_assessment_methods_illustrative", "ASSESSMENT_METHOD", BH,
                assessmentMethods("BHD", 2_000_000d, 800_000d));
        unsignedPack("cbb_auto_decision_sme_illustrative", "AUTO_DECISION_POLICY", BH,
                autoDecisionPolicy("BHD", 200_000d));
    }

    /** The BH-CBB jurisdiction profile as shipped (illustrative); called only when the row is absent. */
    private void bhProfile() {
        JurisdictionProfile bh = new JurisdictionProfile();
        bh.setCode(BH);
        bh.setName("Bahrain — Central Bank of Bahrain (Basel III, illustrative pack)");
        bh.setEffectiveFrom(LocalDate.of(2026, 1, 1));
        bh.setCapitalApproach("SA");
        bh.setCapitalRuleset("cbb_sa_basel3_illustrative");
        bh.setEcraMapping("cbb_ecra_illustrative");
        bh.setOdrAdjustment(null);
        bh.setDueDiligenceRequired(false);
        bh.setSaccrEnabled(true);
        bh.setCvaApproach("SA-CVA");
        bh.setProvisioningFrameworks(List.of("ifrs_9"));
        bh.setReportedProvisionPolicy("ecl");
        bh.setSicrRules("cbb_ifrs_9_sicr_illustrative");
        bh.setExposureLimits("cbb_large_exposure_illustrative");
        bh.setKycCddRules("cbb_aml_tiers_illustrative");
        bh.setReportingPack("cbb_returns_illustrative");
        bh.setDataResidency("in-region-only");
        profiles.save(bh);
        auditProfile(bh);
    }

    /**
     * BDB H.2 — one ILLUSTRATIVE SME scheme, mode OFF. Evidence includes a confirmed spread (no
     * bureau-only decisions); decline rules name governed DECLINE_REASON codes; approveWhen is
     * reported in SHADOW only. Validated by helix-common {@code AutoDecisionPolicyValidator}.
     */
    private static Map<String, Object> autoDecisionPolicy(String currency, double cap) {
        Map<String, Object> scheme = new java.util.LinkedHashMap<>();
        scheme.put("code", "SME_FAST_TRACK");
        scheme.put("label", "SME fast track (illustrative)");
        scheme.put("scope", map("segments", List.of("SME")));
        scheme.put("currency", currency);
        scheme.put("maxAmount", cap);
        scheme.put("requiredEvidence", List.of("spreadConfirmed", "ratingConfirmed", "kycVerified", "screeningClear"));
        scheme.put("declineWhen", List.of(
                map("id", "PD_ABOVE_APPETITE", "label", "PD above appetite", "fact", "rating.pd", "op", "GT",
                        "value", 0.10, "reasonCode", "DR_PD_ABOVE_APPETITE"),
                map("id", "DSCR_BELOW_FLOOR", "label", "DSCR below 1.0x", "fact", "ratio.DSCR", "op", "LT",
                        "value", 1.0, "reasonCode", "DR_DSCR"),
                map("id", "LEVERAGE_ABOVE_CEILING", "label", "Gross leverage above 6x", "fact",
                        "ratio.GROSS_LEVERAGE", "op", "GT", "value", 6.0, "reasonCode", "DR_LEVERAGE")));
        scheme.put("approveWhen", List.of(
                map("id", "PD_WITHIN", "label", "PD within 2%", "fact", "rating.pd", "op", "LTE", "value", 0.02),
                map("id", "DSCR_WITHIN", "label", "DSCR at least 1.5x", "fact", "ratio.DSCR", "op", "GTE", "value", 1.5)));
        // BDB week 3: the approval caps and standard conditions an APPROVE_AND_DECLINE version would apply. ILLUSTRATIVE
        // (the mode stays OFF): the bank sets its own before any approving version is signed.
        scheme.put("approveCaps", map("maxAmount", cap / 2, "maxTenorMonths", 60, "maxPd", 0.02,
                "maxAuthority", "CREDIT_OFFICER", "description", "ILLUSTRATIVE approval caps"));
        scheme.put("standardConditions", List.of(
                map("code", "STD_INSURANCE", "title", "Insurance of the financed assets (ILLUSTRATIVE)",
                        "description", "Comprehensive insurance assigned to the bank before the first drawdown",
                        "mandatory", true),
                map("code", "STD_FINANCIALS", "title", "Annual audited financials (ILLUSTRATIVE)",
                        "description", "Audited financial statements within 180 days of each year end",
                        "mandatory", true)));
        Map<String, Object> p = new java.util.LinkedHashMap<>();
        p.put("mode", "OFF");
        p.put("qaSampleRate", 0.10);
        // BDB H.5: the outcomes QA samples (only automated declines exist this week) and the drift thresholds the
        // monitoring sweep alerts on. ILLUSTRATIVE, like the rest of this pack: the bank sets its own.
        p.put("qaSampleOutcomes", List.of("AUTO_DECLINE", "AUTO_APPROVE"));
        p.put("driftThresholds", map("windowDays", 30, "minVolume", 20, "expectedDeclineRate", 0.20,
                "maxDeclineRateDeviation", 0.15, "maxQaFlagRate", 0.10, "minQaReviews", 5));
        p.put("appealWindowDays", 15);
        p.put("illustrative", true);
        p.put("schemes", List.of(scheme));
        return p;
    }

    /**
     * Creates one shipped jurisdiction profile ABSENT-ONLY — an existing row is the bank's own
     * (possibly re-authored) record and is never overwritten, while a MISSING profile is a regime
     * this release ships and this deployment has not received yet, so it is created on startup.
     * Wrapped like {@link #pack}: seeding now runs on every startup and a {@code CommandLineRunner}
     * exception aborts {@code SpringApplication}, so a failure here must not stop an
     * already-working config-service from booting.
     */
    private void seedProfile(String code, Runnable create) {
        try {
            if (!profiles.existsById(code)) {
                create.run();
            }
        } catch (RuntimeException e) {
            log.error("Could not seed shipped jurisdiction profile {} — leaving it absent", code, e);
        }
    }

    /** The IN-RBI jurisdiction profile as shipped; called only when the row is absent. */
    private void inProfile() {
        JurisdictionProfile in = new JurisdictionProfile();
        in.setCode("IN-RBI");
        in.setName("India — Reserve Bank of India (SA Directions 2026 / IRAC)");
        in.setEffectiveFrom(LocalDate.of(2027, 4, 1));
        in.setCapitalApproach("SA");
        in.setCapitalRuleset("rbi_sa_directions_2026");
        in.setEcraMapping("rbi_ecra_2026");
        in.setOdrAdjustment("rbi_odr_band");
        in.setDueDiligenceRequired(true);
        in.setSaccrEnabled(true);
        in.setCvaApproach("BA-CVA");
        in.setProvisioningFrameworks(List.of("ind_as_109", "irac"));
        in.setReportedProvisionPolicy("max(ecl,irac)");
        in.setSicrRules("ind_as_109_sicr_v2");
        in.setExposureLimits("rbi_large_exposure_framework");
        in.setKycCddRules("rbi_kyc_md_tiers");
        in.setReportingPack("rbi_returns_2027");
        in.setDataResidency("in-region-only");
        profiles.save(in);
        auditProfile(in);
    }

    /** The AE-CBUAE jurisdiction profile as shipped; called only when the row is absent. */
    private void aeProfile() {
        JurisdictionProfile ae = new JurisdictionProfile();
        ae.setCode("AE-CBUAE");
        ae.setName("UAE — Central Bank of the UAE (Basel III)");
        ae.setEffectiveFrom(LocalDate.of(2024, 1, 1));
        ae.setCapitalApproach("SA");
        ae.setCapitalRuleset("cbuae_sa_basel3");
        ae.setEcraMapping("cbuae_ecra");
        ae.setOdrAdjustment(null);
        ae.setDueDiligenceRequired(false);
        ae.setSaccrEnabled(true);
        ae.setCvaApproach("SA-CVA");
        ae.setProvisioningFrameworks(List.of("ifrs_9"));
        ae.setReportedProvisionPolicy("ecl");
        ae.setSicrRules("ifrs_9_sicr_v1");
        ae.setExposureLimits("cbuae_large_exposure");
        ae.setKycCddRules("cbuae_aml_tiers");
        ae.setReportingPack("cbuae_returns");
        ae.setDataResidency("in-region-only");
        profiles.save(ae);
        auditProfile(ae);
    }

    /**
     * A regime delivered into a live installation is auditable too — SYSTEM actor, append-only.
     * Silent on a first-install bootstrap (see {@link #rollout}).
     */
    private void auditProfile(JurisdictionProfile profile) {
        if (!rollout) {
            return;
        }
        audit.engine("JURISDICTION_PROFILE_SEEDED", "JurisdictionProfile", profile.getCode(),
                "Seeded shipped jurisdiction profile %s (%s)".formatted(profile.getCode(), profile.getName()),
                Map.of("code", profile.getCode(), "capitalApproach", profile.getCapitalApproach(),
                        "effectiveFrom", String.valueOf(profile.getEffectiveFrom())));
    }

    // ------------------------------------------------------------ pack content

    /** Standardised-approach risk weights for UNRATED exposures + CCF + CRM haircuts. */
    private Map<String, Object> capitalSa(double domesticSovereignRw, double scale) {
        Map<String, Object> unratedRw = map(
                "SOVEREIGN", domesticSovereignRw,
                "BANK", 0.40,
                "CORPORATE", 1.00,
                "SME_CORPORATE", 0.85,     // SME supporting factor
                "SPECIALISED_LENDING", 1.00,
                "EQUITY", 2.50,
                "OTHER", 1.00
        );
        // Supervisory slotting categories for specialised (project) lending.
        Map<String, Object> slotting = map(
                "STRONG", 0.70,
                "GOOD", 0.90,
                "SATISFACTORY", 1.15,
                "WEAK", 2.50,
                "DEFAULT", 0.00
        );
        return map(
                "unrated_risk_weights", unratedRw,
                "below_investment_grade_corporate_rw", 1.50,
                "slotting_risk_weights", slotting,
                "ccf_undrawn_commitment", 0.40,
                "ccf_trade_contingent", 0.20,
                "ccf_direct_credit_substitute", 1.00,
                // Facility type -> which CCF key applies. Authored here rather than hard-coded in
                // CapitalEngine, because this is a supervisory determination per product.
                //
                // The mapping is deliberately CONSERVATIVE where the product name is ambiguous.
                // LETTER_OF_CREDIT is the case that matters: a DOCUMENTARY/commercial LC is a
                // trade-related contingent item (20%), but a STANDBY LC is a direct credit
                // substitute (100%), and the facility-type name alone does not distinguish them.
                // It therefore maps to the 100% key. A bank that issues documentary LCs books them
                // as TRADE_LINE (20%) or re-authors this map for its own products; the effect of
                // getting it wrong in the other direction is UNDER-stating capital, which is why
                // the default is the higher figure. This preserves the previous effective CCF for
                // every facility type — no capital number moves with this mapping in place.
                "ccf_by_facility_type", map(
                        "REVOLVING_CREDIT", "ccf_undrawn_commitment",
                        "TRADE_LINE", "ccf_trade_contingent",
                        "GUARANTEE", "ccf_direct_credit_substitute",
                        "BANK_GUARANTEE", "ccf_direct_credit_substitute",
                        "LETTER_OF_CREDIT", "ccf_direct_credit_substitute"),
                "crm_collateral_haircuts", map(
                        "CASH", 0.00,
                        "GOVT_SECURITIES", 0.02,
                        "EQUITY_LISTED", 0.25,
                        "PROPERTY", 0.40,
                        "RECEIVABLES", 0.50
                ),
                "due_diligence_uplift", 0.25,   // applied to unrated where DD evidence absent
                "capital_ratio_min", 0.09       // total capital requirement on RWA
        );
    }

    /** External agency grade bucket → risk weight (corporate & bank tables). */
    private Map<String, Object> ecraMapping() {
        Map<String, Object> corporate = map(
                "AAA_AA", 0.20,
                "A", 0.50,
                "BBB", 1.00,
                "BB", 1.00,
                "B_AND_BELOW", 1.50,
                "UNRATED", 1.00
        );
        Map<String, Object> bank = map(
                "AAA_AA", 0.20,
                "A", 0.30,
                "BBB", 0.50,
                "BB", 1.00,
                "B_AND_BELOW", 1.50,
                "UNRATED", 0.40
        );
        return map("corporate", corporate, "bank", bank,
                "internal_grade_to_bucket", map(
                        "AAA", "AAA_AA", "AA", "AAA_AA", "A", "A",
                        "BBB", "BBB", "BB", "BB",
                        "B", "B_AND_BELOW", "CCC", "B_AND_BELOW", "CC", "B_AND_BELOW",
                        "C", "B_AND_BELOW", "D", "B_AND_BELOW"));
    }

    /** Internal master-scale grade → through-the-cycle PD. */
    private Map<String, Object> ratingPdMap() {
        return map(
                "AAA", 0.0003, "AA", 0.0005, "A", 0.0010,
                "BBB", 0.0030, "BB", 0.0100, "B", 0.0350,
                "CCC", 0.1200, "CC", 0.2500, "C", 0.4000, "D", 1.0000
        );
    }

    /**
     * Statistical scorecard: weighted financial factors (linear band score in [0,100],
     * inverse = lower-is-better) + score→grade cut-points on the master scale. Values are
     * a verbatim lift of the constants the RatingEngine shipped with — the pack MUST
     * reproduce today's grades exactly (behaviour-preserving move from code to config).
     * source: RATIO reads the spread's ratio map; TREND reads the trends map.
     */
    private Map<String, Object> scorecard() {
        return map(
                "factors", List.of(
                        map("key", "NET_LEVERAGE", "weight", 0.22, "worst", 1.0, "best", 6.0,
                                "inverse", true, "source", "RATIO"),
                        map("key", "INTEREST_COVERAGE", "weight", 0.18, "worst", 1.0, "best", 6.0,
                                "inverse", false, "source", "RATIO"),
                        map("key", "DSCR", "weight", 0.18, "worst", 1.0, "best", 2.0,
                                "inverse", false, "source", "RATIO"),
                        map("key", "EBITDA_MARGIN", "weight", 0.15, "worst", 0.02, "best", 0.25,
                                "inverse", false, "source", "RATIO"),
                        map("key", "CURRENT_RATIO", "weight", 0.10, "worst", 0.8, "best", 2.0,
                                "inverse", false, "source", "RATIO"),
                        map("key", "GEARING", "weight", 0.10, "worst", 0.5, "best", 3.0,
                                "inverse", true, "source", "RATIO"),
                        map("key", "REVENUE_GROWTH", "weight", 0.07, "worst", -0.10, "best", 0.15,
                                "inverse", false, "source", "TREND")),
                "gradeCutoffs", List.of(
                        map("minScore", 90.0, "grade", "AAA"),
                        map("minScore", 82.0, "grade", "AA"),
                        map("minScore", 74.0, "grade", "A"),
                        map("minScore", 66.0, "grade", "BBB"),
                        map("minScore", 56.0, "grade", "BB"),
                        map("minScore", 46.0, "grade", "B"),
                        map("minScore", 36.0, "grade", "CCC"),
                        map("minScore", 26.0, "grade", "CC"),
                        map("minScore", 16.0, "grade", "C"),
                        map("minScore", 0.0, "grade", "D")));
    }

    /** Foundation LGD by seniority/collateralisation. */
    private Map<String, Object> lgdMap() {
        return map(
                "SENIOR_UNSECURED", 0.45,
                "SENIOR_SECURED", 0.25,
                "SUBORDINATED", 0.75,
                "FULLY_COLLATERALISED", 0.15
        );
    }

    private Map<String, Object> provisioningIn() {
        return map(
                "sicr_dpd_stage2", 30,
                "sicr_dpd_stage3", 90,
                "sicr_notch_downgrade_stage2", 3,
                "ecl_macro_overlay", 1.10,
                "irac_provision_rates", map(
                        "STANDARD", 0.0040,
                        "SUB_STANDARD", 0.15,
                        "DOUBTFUL", 0.40,
                        "LOSS", 1.00
                ),
                "irac_dpd_substandard", 90,
                "irac_dpd_doubtful", 365,
                "reported_provision_policy", "max(ecl,irac)",
                // ---- RBI supervisory overlay (IN-RBI only; absent keys => current behaviour) ----
                // SMA sub-classification of standard accounts by DPD (SMA-0/1/2 -> NPA at substandard cut).
                "sma_enabled", 1,
                "sma_0_max_dpd", 30,
                "sma_1_max_dpd", 60,
                "sma_2_max_dpd", 90,
                // CRILC large-credit reporting threshold (aggregate exposure).
                "crilc_exposure_threshold", 50_000_000d,
                // Doubtful-asset age-banded provisioning on the SECURED portion; unsecured is 100%.
                "irac_doubtful_age_bands", map("D1", 0.25, "D2", 0.40, "D3", 1.00),
                "irac_doubtful_unsecured_rate", 1.00,
                "irac_doubtful_d1_max_dpd", 730,
                "irac_doubtful_d2_max_dpd", 1460,
                // Restructured accounts are held at (at least) SUB_STANDARD for a hold period.
                "restructure_npa_hold_months", 12,
                "restructure_classification_floor", "SUB_STANDARD",
                // Working-capital drawing-power monitoring margins (advisory).
                "drawing_power_enabled", 1,
                "dp_stock_margin_pct", 0.25,
                "dp_debtor_margin_pct", 0.40,
                // RBI DP norm: book debts aged beyond this many days are ineligible for drawing power.
                "dp_debtor_ageing_days", 90
        );
    }

    private Map<String, Object> provisioningAe() {
        return map(
                "sicr_dpd_stage2", 30,
                "sicr_dpd_stage3", 90,
                "sicr_notch_downgrade_stage2", 3,
                "ecl_macro_overlay", 1.05,
                "irac_provision_rates", Map.of(),
                "reported_provision_policy", "ecl"
        );
    }

    /**
     * Theme Q (Q3): the NPA_STAGING pack (helix-common {@code NpaStagingSchema}) holding the SHIPPED values the ECL
     * engine reads today from {@link #provisioningIn()} and its own literals. Seeded UNSIGNED and INACTIVE: nothing
     * moves until two people sign it.
     */
    private Map<String, Object> npaStagingIn() {
        return com.helix.common.provisioning.NpaStagingSchema.shipped(true, 12);
    }

    /** As {@link #npaStagingIn()}, for an IFRS 9 regime: the engine's code defaults, SMA off, no restructure hold. */
    private Map<String, Object> npaStagingAe() {
        return com.helix.common.provisioning.NpaStagingSchema.shipped(false, 0);
    }

    /** Group-grade rollup method (D10): exposure-weighted average notch on the AAA..D ladder. */
    private Map<String, Object> groupGrade() {
        return map(
                "method", "EXPOSURE_WEIGHTED_NOTCH",   // | WORST_OF | PARENT_ANCHORED
                "rounding", "HALF_UP_WORSE",           // | HALF_UP_BETTER
                "parent_support_notches", 0,
                "min_rated_members", 1
        );
    }

    /**
     * Delegated authority: amount × rating → approver level, now carrying the NAMED committee ladder
     * (Stage-4 sanctioning ladder). The {@code (max_amount, min_grade, authority)} routing keys and
     * the committee/quorum flags are UNCHANGED (behaviour-preserving); {@code committee_label} +
     * {@code composition} are additive display metadata surfaced on the decision + sanction letter.
     * The full PSB committee ladder (Regional/Zonal → Circle/FGM → HOCAC-I/II/III → MCB → Board) is
     * documented in {@code committee_ladder} for the governance view; the cross-cutting escalation
     * matrix and the three lines of defence ride alongside as config-as-data.
     */
    private Map<String, Object> doaMatrix(double l1, double l2, double l3) {
        return map(
                "levels", List.of(
                        map("max_amount", l1, "min_grade", "BBB", "authority", "RM_HEAD",
                                "committee_label", "Regional/Zonal Office Credit Committee",
                                "composition", "DGM/GM-chaired — smaller wholesale limits, renewals"),
                        map("max_amount", l2, "min_grade", "BB", "authority", "CREDIT_OFFICER",
                                "committee_label", "Circle / FGM-level Credit Committee",
                                "composition", "GM/CGM-chaired — mid-corporate range"),
                        map("max_amount", l3, "min_grade", "B", "authority", "CREDIT_COMMITTEE",
                                "committee_label", "Head-Office Credit Approval Committee (HOCAC-I/II)",
                                "composition", "CGM/ED-chaired, with risk & finance — large corporate"),
                        map("max_amount", Double.MAX_VALUE, "min_grade", "D", "authority", "BOARD_COMMITTEE",
                                "committee_label", "HOCAC-III / Management Committee of the Board / Board",
                                "composition", "MD & CEO-chaired, escalating to the Board — largest exposures")
                ),
                "deviation_escalates_one_level", true,
                "below_hurdle_requires_escalation", true,
                // New-to-bank obligors weaker than this grade escalate one authority tier with CRO
                // concurrence (Stage-4 hurdle-rating norm). Config-driven; the router honours it.
                "hurdle_grade", "BB",
                // Full PSB committee ladder (reference for the governance view; monetary spans are
                // bank-internal and set via the tiers above). Private banks run the joint
                // business-risk equivalent escalating to a Senior Credit Committee + Committee of Directors.
                "committee_ladder", List.of(
                        map("tier", "Regional/Zonal Office Credit Committee", "chair", "DGM/GM",
                                "span", "Smaller wholesale limits, renewals"),
                        map("tier", "Circle / FGM-level Credit Committee", "chair", "GM/CGM",
                                "span", "Mid-corporate range"),
                        map("tier", "HOCAC-I", "chair", "CGM, with risk & finance", "span", "Large corporate, lower band"),
                        map("tier", "HOCAC-II", "chair", "ED", "span", "Large corporate, upper band"),
                        map("tier", "HOCAC-III", "chair", "MD & CEO", "span", "Largest within MD's delegated powers"),
                        map("tier", "Management Committee of the Board (MCB)", "chair", "MD, EDs, directors",
                                "span", "Beyond MD's powers"),
                        map("tier", "Board / Board Credit Committee", "chair", "Full board",
                                "span", "Policy, ratification, review of sanctions")
                ),
                // Cross-cutting escalation matrix (Stage-4 / cross-cutting): trigger -> escalates_to.
                "escalation_matrix", List.of(
                        map("trigger", "Quantum exceeds tier's DoP", "escalates_to", "Next committee tier (the ladder above)"),
                        map("trigger", "Rating below hurdle / rating override", "escalates_to",
                                "One level above normal sanctioning tier + CRO concurrence"),
                        map("trigger", "Policy deviation (LTV, tenor, unsecured, pricing concession)",
                                "escalates_to", "Deviation grid — typically one tier up"),
                        map("trigger", "Group exposure nearing internal / LEF cap", "escalates_to",
                                "HOCAC-III / MCB with risk vetting"),
                        map("trigger", "Any sanction exercised", "escalates_to",
                                "Post-facto review by the next higher authority / MCB / Board")
                ),
                // Three lines of defence (role -> line) — coverage originates, credit/risk concurs, audit reviews.
                "lines_of_defence", map(
                        "RM", "FIRST", "RM_HEAD", "FIRST", "ANALYST", "FIRST",
                        "CREDIT_OPS", "SECOND", "CREDIT_OFFICER", "SECOND", "CREDIT_COMMITTEE", "SECOND",
                        "CRO", "SECOND", "COMPLIANCE", "SECOND", "PORTFOLIO", "SECOND",
                        "LEGAL", "SECOND", "CAD_OPS", "SECOND",
                        "BOARD_COMMITTEE", "OVERSIGHT")
        );
    }

    /**
     * The v1 matrix made to pass {@code DoaMatrixValidator} (P0-3a), TRUTHFULLY and with the same thresholds:
     * the v1 seed fails it on three counts — no declared currency, and committee-class tiers
     * (CREDIT_COMMITTEE, BOARD_COMMITTEE) that declare no committee and no quorum, so every flow the
     * code invariant does not reach routed them to one signatory. This version:
     * <ul>
     *   <li>declares {@code currency} — the jurisdiction default decision-service already converts into
     *       ({@code helix.decision.doa.jurisdiction-currency}), so the routed exposure is unchanged;</li>
     *   <li>declares committee + quorum 2 on the committee-class tiers — the quorum the credit-decision
     *       invariant already enforces ({@code max(2, declared, committee_default_quorum)}), so credit routing
     *       is unchanged too; it is the OTHER flows (ICR, notings, write-offs) that start reading a committee;</li>
     *   <li>relabels the two individual tiers, which are single signatories, not committees;</li>
     *   <li>keeps {@code hurdle_grade} for the governance view but no longer claims routing applies it.</li>
     * </ul>
     * <p>Shipped as an UNSIGNED, INACTIVE draft on every install (fresh or live) — never activated by a
     * restart: the active v1 keeps routing byte-identically until two named humans sign this. Everything
     * the bank must confirm is listed under {@code illustrative}.</p>
     */
    @SuppressWarnings("unchecked")
    private Map<String, Object> governedDoaMatrix(Map<String, Object> v1, String currency) {
        Map<String, Object> p = new LinkedHashMap<>(v1);
        p.put("currency", currency);
        p.put("committee_default_quorum", 2);
        List<Map<String, Object>> levels = new java.util.ArrayList<>();
        for (Map<String, Object> lv : (List<Map<String, Object>>) v1.get("levels")) {
            Map<String, Object> l = new LinkedHashMap<>(lv);
            switch (String.valueOf(l.get("authority"))) {
                case "RM_HEAD" -> {
                    l.put("committee", false);
                    l.put("committee_label", "Regional/Zonal Office — individual sanctioning authority");
                    l.put("composition", "Single signatory (DGM/GM) — smaller wholesale limits, renewals");
                }
                case "CREDIT_OFFICER" -> {
                    l.put("committee", false);
                    l.put("committee_label", "Circle / FGM-level — individual sanctioning authority");
                    l.put("composition", "Single signatory (GM/CGM) — mid-corporate range");
                }
                case "CREDIT_COMMITTEE", "BOARD_COMMITTEE" -> {
                    l.put("committee", true);
                    l.put("quorum", 2);
                }
                default -> { }
            }
            levels.add(l);
        }
        p.put("levels", levels);
        p.put("hurdle_grade_routing", "NOT_APPLIED — shown in the governance view only; DoA routing does not "
                + "escalate on it (implement it or drop it: an open owner decision)");
        p.put("illustrative", map(
                "illustrative", true,
                "bankMustConfirm", List.of(
                        "the tier thresholds (" + currency + ") — copied unchanged from v1",
                        "the matrix currency (" + currency + ", the jurisdiction default routing already uses)",
                        "the committee quorums (2 — the minimum the credit-decision invariant already enforces)",
                        "the individual-tier labels and compositions",
                        "whether hurdle_grade should escalate routing"),
                "source", "P0-3a: v1 seed made to pass DoaMatrixValidator; thresholds unchanged"));
        return p;
    }

    private Map<String, Object> cddTiers() {
        return map(
                "default_tier", "STANDARD",
                "enhanced_triggers", List.of("PEP", "HIGH_RISK_JURISDICTION", "ADVERSE_MEDIA", "COMPLEX_OWNERSHIP"),
                "simplified_eligible", List.of("LISTED_ENTITY", "REGULATED_FI"),
                "ubo_threshold_pct", 10.0,
                "rekyc_months", map("ENHANCED", 12, "STANDARD", 24, "SIMPLIFIED", 36)
        );
    }

    /**
     * The large-exposure framework. {@code capital_base} stands in for the bank's capital funds and
     * {@code portfolio_base} (B4) for its total credit exposure as at the last reporting date — both governed
     * figures in the jurisdiction's currency, never the live book. The B4 keys ({@code portfolio_base},
     * {@code unsecured_pct_capital}, {@code home_country}, {@code breach_escalation}) drive the exposure-norm
     * evaluation at routing time (limit-service {@code POST /api/limits/norms/evaluate}); an already-seeded pack
     * that predates them reads limit-service's built-in defaults, which equal these values
     * ({@code ExposureNormDefaults}, labelled BUILT_IN_DEFAULT). {@code breach_escalation} names the DoA
     * authority a breach of each norm requires — credit-decision routing lifts the required authority to it.
     */
    private Map<String, Object> exposureLimits(double singleName, double group, String homeCountry) {
        return map(
                "single_name_pct_capital", singleName,
                "connected_group_pct_capital", group,
                "sector_cap_pct_portfolio", 0.20,
                "geography_cap_pct_portfolio", 0.30,
                "capital_base", 50_000_000_000d,
                "portfolio_base", 500_000_000_000d,
                "unsecured_pct_capital", 0.05,
                "home_country", homeCountry,
                "breach_escalation", map(
                        "SINGLE_NAME", "BOARD_COMMITTEE",
                        "GROUP", "BOARD_COMMITTEE",
                        "SECTOR", "CREDIT_COMMITTEE",
                        "GEOGRAPHY", "CREDIT_COMMITTEE",
                        "UNSECURED", "CREDIT_COMMITTEE")
        );
    }

    /**
     * Multi-dimensional concentration thresholds. Each dimension carries its limit
     * basis (CAPITAL or PORTFOLIO) and limit %. The intersection cells
     * (sector × geography, rating × sector) are deliberately tight — they are where
     * correlated tail risk hides. {@code singleName}/{@code group} flow through so a
     * jurisdiction's large-exposure stance is consistent across both views.
     */
    private Map<String, Object> concentrationLimits(double singleName, double group, double sectorGeoCell) {
        return map(
                "capital_base", 50_000_000_000d,
                // Early-warning bands: NORMAL < 80% ≤ WATCH < 90% ≤ WARNING < 100% ≤ BREACH.
                "watch_pct", 0.80,
                "warning_pct", 0.90,
                // Capital buffer the correlation-stress engine rolls stressed loss against.
                "capital_buffer_pct", 0.10,
                "dimensions", map(
                        "SINGLE_NAME", map("basis", "CAPITAL", "limitPct", singleName),
                        "GROUP", map("basis", "CAPITAL", "limitPct", group),
                        "SECTOR", map("basis", "PORTFOLIO", "limitPct", 0.20),
                        "GEOGRAPHY", map("basis", "PORTFOLIO", "limitPct", 0.40),
                        "INSTRUMENT", map("basis", "PORTFOLIO", "limitPct", 0.50),
                        "DURATION_BUCKET", map("basis", "PORTFOLIO", "limitPct", 0.45),
                        "RATING", map("basis", "PORTFOLIO", "limitPct", 0.35),
                        "CURRENCY", map("basis", "PORTFOLIO", "limitPct", 0.60),
                        "SECTOR_x_GEOGRAPHY", map("basis", "PORTFOLIO", "limitPct", sectorGeoCell),
                        "RATING_x_SECTOR", map("basis", "PORTFOLIO", "limitPct", 0.12)),
                // Sector co-movement matrix for correlation-stress: ρ of each sector to a
                // shock in the row sector. Symmetric in spirit; only the shocked row is read.
                "correlations", sectorCorrelations());
    }

    /**
     * A pragmatic sector correlation matrix for the demo book. The clusters that matter:
     * the real-estate / construction / steel / infrastructure / power complex moves
     * together (a property or capex downturn hits all of them), while retail / trade /
     * logistics form a looser consumer cluster.
     */
    private Map<String, Object> sectorCorrelations() {
        return map(
                "INFRASTRUCTURE", map("CONSTRUCTION", 0.80, "STEEL", 0.70, "POWER", 0.65,
                        "REAL_ESTATE", 0.55, "MANUFACTURING", 0.45, "LOGISTICS", 0.40,
                        "RETAIL", 0.20, "TRADE", 0.20),
                "REAL_ESTATE", map("CONSTRUCTION", 0.85, "STEEL", 0.60, "INFRASTRUCTURE", 0.55,
                        "MANUFACTURING", 0.35, "RETAIL", 0.30, "POWER", 0.30,
                        "LOGISTICS", 0.25, "TRADE", 0.20),
                "MANUFACTURING", map("STEEL", 0.65, "LOGISTICS", 0.55, "TRADE", 0.50,
                        "INFRASTRUCTURE", 0.45, "CONSTRUCTION", 0.40, "RETAIL", 0.40,
                        "POWER", 0.35, "REAL_ESTATE", 0.35),
                "RETAIL", map("TRADE", 0.75, "LOGISTICS", 0.60, "MANUFACTURING", 0.40,
                        "REAL_ESTATE", 0.30, "INFRASTRUCTURE", 0.20),
                "TRADE", map("RETAIL", 0.75, "LOGISTICS", 0.65, "MANUFACTURING", 0.50,
                        "INFRASTRUCTURE", 0.20),
                "LOGISTICS", map("TRADE", 0.65, "RETAIL", 0.60, "MANUFACTURING", 0.55,
                        "INFRASTRUCTURE", 0.40),
                "STEEL", map("INFRASTRUCTURE", 0.70, "MANUFACTURING", 0.65, "CONSTRUCTION", 0.65,
                        "REAL_ESTATE", 0.60, "POWER", 0.45),
                "CONSTRUCTION", map("REAL_ESTATE", 0.85, "INFRASTRUCTURE", 0.80, "STEEL", 0.65,
                        "MANUFACTURING", 0.40, "POWER", 0.40),
                "POWER", map("INFRASTRUCTURE", 0.65, "STEEL", 0.45, "CONSTRUCTION", 0.40,
                        "MANUFACTURING", 0.35, "REAL_ESTATE", 0.30));
    }

    /**
     * Workflow definition consumed by the orchestration layer — each stage has an
     * autonomy level, a human gate flag, and an SLA. New segments / jurisdictions
     * tune these without code changes (PRD configurability NFR).
     */
    private Map<String, Object> workflowMidCorporate(String segment, boolean ddRequired) {
        return map("segment", segment, "stages", List.of(
                stageQ("INTAKE", "Application intake & document classification", "A", true, false, 4, "origination.queue"),
                stage("KYC_CDD", "KYC/CDD · UBO · screening", "C", true, true, 24),
                stage("SPREADING", "Financial spreading with provenance", "C", true, false, 12),
                stageQ("SPREAD_CONFIRM", "Analyst confirms canonical spread", "—", false, true, 4, "analyst.queue"),
                stage("RATING", "Scorecard rating with notch-limited overrides", "D", true, true, 8),
                stage("CAPITAL_PROJECTION", "Capital projection for RAROC (internal)", "—", false, false, 1),
                stage("PRICING", "RAROC-based risk-adjusted pricing (advisory)", "D", true, false, 1),
                stage("CREDIT_PROPOSAL", "Generate credit memo (grounded, cited)", "C", true, false, 2),
                stageQ("APPROVAL", "DoA routing & named-human decision", "—", false, true,
                        ddRequired ? 72 : 48, "approval.queue"),
                stageQ("DOCUMENTATION", "Sanction & security documentation · CP/CS", "C", true, true, 48, "cad.queue"),
                stage("LIMIT_SETUP_BOOKING", "Limit setup · core-banking booking", "—", false, true, 8),
                stage("MONITORING", "Covenant testing · EWS · review triggers", "A", true, true, 0),
                stage("ECL_PROVISIONING", "Periodic ECL/IRAC (parallel to bank engine)", "—", false, false, 0),
                stage("RAROC_TRACKING", "Projected vs actual RAROC variance", "—", false, false, 0)
        ));
    }

    private Map<String, Object> workflowSme(String segment) {
        // STP-eligible clean SME path (PRD §3.3) — fewer manual touch-points; clean
        // names still require a named human at the approval gate.
        return map("segment", segment, "stp_eligible", true, "stages", List.of(
                stageQ("INTAKE", "Application intake & document classification", "A", true, false, 1, "origination.queue"),
                stage("KYC_CDD", "Simplified KYC (where eligible)", "C", true, true, 8),
                stage("SPREADING", "Templated spreading + alt-data", "C", true, false, 2),
                stageQ("SPREAD_CONFIRM", "Analyst confirms canonical spread", "—", false, true, 1, "analyst.queue"),
                stage("RATING", "Templated scorecard", "D", true, true, 1),
                stage("CAPITAL_PROJECTION", "Capital projection for RAROC", "—", false, false, 1),
                stage("PRICING", "RAROC-based pricing", "D", true, false, 1),
                stageQ("APPROVAL", "DoA routing — STP candidate, human signs", "—", false, true, 4, "approval.queue"),
                stage("LIMIT_SETUP_BOOKING", "Limit setup · booking", "—", false, true, 2),
                stage("MONITORING", "Covenants · EWS", "A", true, true, 0)));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> stage(String key, String label, String autonomy,
                                             boolean ai, boolean humanGate, int slaHours) {
        return map("key", key, "label", label, "autonomy", autonomy, "ai", ai,
                "humanGate", humanGate, "slaHours", slaHours);
    }

    /**
     * A workflow stage that ALSO drops into a work-queue: entering it mints a WorkItem into
     * {@code queueKey}'s ASSIGNMENT_POOL (R3-2C hybrid deal queue). The deal then "sits" with the
     * owning role/team and moves on explicit advance or reassignment; it stays globally searchable
     * (the WorkItem is a best-effort mirror that never gates the deal).
     */
    private static Map<String, Object> stageQ(String key, String label, String autonomy,
                                               boolean ai, boolean humanGate, int slaHours, String queueKey) {
        return map("key", key, "label", label, "autonomy", autonomy, "ai", ai,
                "humanGate", humanGate, "slaHours", slaHours, "queueKey", queueKey);
    }

    private Map<String, Object> pricing(double hurdleRaroc, double costOfFunds, double opexRate) {
        return map(
                "hurdle_raroc", hurdleRaroc,
                "cost_of_funds", costOfFunds,
                "opex_rate", opexRate,
                "target_capital_ratio", 0.12,
                "min_spread", 0.005,
                "exception_single_level_bps", 100,
                "exception_two_level_bps", 200
        );
    }

    // --------------------------------------------------------------- helpers

    /**
     * Seeds a shipped pack ABSENT-ONLY, and never lets one bad pack stop the service booting.
     *
     * <p><b>Identity</b> is the pack {@code code} within its (jurisdiction, type) version line — a
     * line legitimately holds several codes (IN-RBI WORKFLOW_DEFINITION ships one pack per
     * segment), so presence must be checked per code, not per line, or the second shipped code of a
     * type would never be seeded. ANY existing row for the code (active or superseded) means the
     * pack has already been delivered to this database, so it is left exactly as the bank left
     * it.</p>
     *
     * <p><b>How a pack is written depends on whether its line is a bootstrap line</b> (empty when
     * this run started) <b>or one the bank is already governing:</b></p>
     * <ul>
     *   <li><b>Bootstrap line</b> — written exactly as a fresh install writes it: v1, ACTIVE,
     *       pre-signed by both control functions. A fresh install is therefore byte-identical to
     *       the previous behaviour, and a brand-new line (a new regime, or a new pack type this
     *       release introduces) is immediately effective, which is what makes the new feature
     *       work at all.</li>
     *   <li><b>Already-governed line</b> — the release is PROPOSING a pack onto a line a human
     *       has already dual-signed into force, so it is written as {@code max(version)+1},
     *       {@code active=false}, UNSIGNED. It lands in the checker's draft queue
     *       ({@code GET /api/rulepacks/drafts}) and takes effect only through the normal governed
     *       dual sign-off. Writing it ACTIVE instead would either silently replace the bank's
     *       effective pack (at max+1) or leave two ACTIVE rows tied on the same version (at v1),
     *       where {@code ConfigService.activePack}'s {@code findFirst()} would pick
     *       nondeterministically — a restart must never decide which rule pack governs a bank's
     *       figures.</li>
     * </ul>
     */
    private void pack(String code, String type, String jurisdiction, Map<String, Object> payload) {
        try {
            List<RulePack> line = rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type);
            if (line.stream().anyMatch(existing -> code.equals(existing.getCode()))) {
                return;   // already delivered to this database — leave it exactly as it is
            }
            // "Was this line empty when the run started?" — remembered per line, because the next
            // shipped code for the same line would otherwise see the row we just inserted.
            boolean bootstrap = bootstrapLine.computeIfAbsent(jurisdiction + "|" + type, k -> line.isEmpty());
            int version = bootstrap ? 1
                    : line.stream().mapToInt(RulePack::getVersion).max().orElse(0) + 1;

            RulePack p = new RulePack();
            p.setCode(code);
            p.setType(type);
            p.setJurisdiction(jurisdiction);
            p.setVersion(version);
            p.setEffectiveFrom(LocalDate.of(2026, 1, 1));
            p.setActive(bootstrap);
            p.setPayload(payload);
            p.setCreatedBy("seed");   // G6: seeded packs authored by 'seed' (distinct from every signer)
            // Stale guard (config V2): a bootstrap line had no head (0); a rollout draft is drafted against
            // the line's current head, so signing it after the head moved is refused rather than reverting.
            p.setBasedOnVersion(bootstrap ? 0
                    : line.stream().filter(RulePack::isActive).mapToInt(RulePack::getVersion).max().orElse(0));
            if (bootstrap) {
                // Seed data ships pre-approved by both control functions.
                p.setPolicySignedOffBy("seed.policy.officer");
                p.setPolicySignedOffAt(Instant.now());
                p.setModelRiskSignedOffBy("seed.model.risk");
                p.setModelRiskSignedOffAt(Instant.now());
            }
            RulePack saved = rulePacks.save(p);
            if (rollout) {
                // Delivered into a live installation: a pack row appeared that no human authored,
                // so the append-only trail must record where it came from (SYSTEM actor — a
                // shipped pack is not a human sign-off). Mirrors the RULEPACK_DRAFTED /
                // RULEPACK_ACTIVATED events on the governed authoring path.
                audit.engine("RULEPACK_SEEDED", "RulePack", String.valueOf(saved.getId()),
                        "Seeded shipped pack %s (%s/%s) v%d as %s".formatted(code, jurisdiction, type,
                                saved.getVersion(), bootstrap ? "ACTIVE (new line)" : "an UNSIGNED DRAFT"),
                        Map.of("code", code, "type", type, "jurisdiction", jurisdiction,
                                "version", saved.getVersion(), "active", saved.isActive(),
                                "effectiveFrom", String.valueOf(saved.getEffectiveFrom()),
                                "awaitingDualSignOff", !bootstrap));
            }
        } catch (RuntimeException e) {
            // Seeding now runs on EVERY startup and a CommandLineRunner exception aborts
            // SpringApplication, so one unseedable pack would stop an already-working
            // config-service from booting and push every other service onto its conservative
            // built-in fallback packs. Log loudly, leave the pack absent, carry on.
            log.error("Could not seed shipped rule pack {} ({}/{}) — leaving it absent",
                    code, jurisdiction, type, e);
        }
    }

    /**
     * Ships a pack as an UNSIGNED, INACTIVE DRAFT on every install — fresh or live — absent-only by code:
     * version = the line's max + 1, drafted against the line's current active head (stale guard), authored
     * by 'seed' (so any two eligible humans can sign it). A restart never activates it; only the governed
     * dual sign-off does. Used for a corrected version of a shipped pack whose active row must keep
     * behaving exactly as it does until the bank signs the correction.
     */
    private void draftPack(String code, String type, String jurisdiction, Map<String, Object> payload) {
        try {
            List<RulePack> line = rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type);
            if (line.stream().anyMatch(existing -> code.equals(existing.getCode()))) {
                return;   // already delivered — leave it exactly as it is (signed, superseded or still a draft)
            }
            if (line.isEmpty()) {
                log.warn("Not seeding draft {} ({}/{}): the line has no pack to correct", code, jurisdiction, type);
                return;
            }
            RulePack p = new RulePack();
            p.setCode(code);
            p.setType(type);
            p.setJurisdiction(jurisdiction);
            p.setVersion(line.stream().mapToInt(RulePack::getVersion).max().orElse(0) + 1);
            p.setEffectiveFrom(LocalDate.of(2026, 1, 1));
            p.setActive(false);
            p.setPayload(payload);
            p.setCreatedBy("seed");
            p.setBasedOnVersion(line.stream().filter(RulePack::isActive).mapToInt(RulePack::getVersion).max().orElse(0));
            RulePack saved = rulePacks.save(p);
            audit.engine("RULEPACK_SEEDED", "RulePack", String.valueOf(saved.getId()),
                    "Seeded shipped pack %s (%s/%s) v%d as an UNSIGNED DRAFT (a corrected version; the active pack "
                            .formatted(code, jurisdiction, type, saved.getVersion())
                            + "is unchanged until two named humans sign this)",
                    Map.of("code", code, "type", type, "jurisdiction", jurisdiction,
                            "version", saved.getVersion(), "active", false,
                            "basedOnVersion", saved.getBasedOnVersion(),
                            "effectiveFrom", String.valueOf(saved.getEffectiveFrom()),
                            "awaitingDualSignOff", true));
        } catch (RuntimeException e) {
            log.error("Could not seed shipped draft {} ({}/{}) — leaving it absent", code, jurisdiction, type, e);
        }
    }

    /**
     * Theme U — ships a pack on an EMPTY line as an UNSIGNED, INACTIVE v1 (absent-only by code). Unlike
     * {@link #pack}, an empty line does not make it a pre-signed bootstrap: a regime delivered as illustrative
     * content is not in force until two named humans sign it. A line that already holds a pack is left alone (the
     * bank's own authoring), and a restart never activates anything.
     */
    private void unsignedPack(String code, String type, String jurisdiction, Map<String, Object> payload) {
        try {
            List<RulePack> line = rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type);
            if (!line.isEmpty()) {
                return;   // delivered already, or the bank's own line — never touched
            }
            RulePack p = new RulePack();
            p.setCode(code);
            p.setType(type);
            p.setJurisdiction(jurisdiction);
            p.setVersion(1);
            p.setEffectiveFrom(LocalDate.of(2026, 1, 1));
            p.setActive(false);
            p.setPayload(payload);
            p.setCreatedBy("seed");
            p.setBasedOnVersion(0);
            RulePack saved = rulePacks.save(p);
            audit.engine("RULEPACK_SEEDED", "RulePack", String.valueOf(saved.getId()),
                    "Seeded illustrative pack %s (%s/%s) v1 as an UNSIGNED DRAFT — not in force until signed"
                            .formatted(code, jurisdiction, type),
                    Map.of("code", code, "type", type, "jurisdiction", jurisdiction, "version", 1,
                            "active", false, "basedOnVersion", 0, "illustrative", true,
                            "awaitingDualSignOff", true));
        } catch (RuntimeException e) {
            log.error("Could not seed illustrative pack {} ({}/{}) — leaving it absent", code, jurisdiction, type, e);
        }
    }

    /**
     * The ASSESSMENT_METHOD pack (roadmap Theme B1-B3), validated by helix-common {@code AssessmentMethodSchema}.
     * {@code illustrative: true}: every band, margin and cap here is a placeholder shaped like common Indian /
     * GCC practice (Nayak 25% of turnover less a 5% margin; Tandon MPBF II with 25% of current assets as margin;
     * packing credit on the pre-shipment cycle; LC on purchases over lead time + usance; DSCR >= 1.20) — NOT the
     * bank's policy. Selection is first match wins: seasonal sectors on a cash budget, working capital up to the
     * band on the turnover method and from the band up on MPBF II, then one rule per trade, non-fund and term
     * product.
     */
    static Map<String, Object> assessmentMethods(String currency, double wcBand, double vendorCap) {
        List<String> wc = List.of("CASH_CREDIT", "WORKING_CAPITAL", "OVERDRAFT", "REVOLVING_CREDIT");
        String policy = "Illustrative assessment policy (" + currency + ") — replace with the bank's credit policy";
        return map(
                "illustrative", true,
                "currency", currency,
                "policyRef", policy,
                "extraLines", List.of("INVENTORY", "BOOK_DEBTORS", "TRADE_CREDITORS"),
                "absentMeansZero", List.of("SHORT_TERM_DEBT", "LONG_TERM_DEBT", "CURRENT_PORTION_LTD"),
                "definitions", map(
                        "TCA", "CURRENT_ASSETS",
                        "OCL", "CURRENT_LIABILITIES - SHORT_TERM_DEBT",
                        "NWC", "CURRENT_ASSETS - CURRENT_LIABILITIES",
                        "TURNOVER", "REVENUE"),
                "selection", List.of(
                        map("id", "WC_SEASONAL", "facilityTypes", wc, "sectors", List.of("SUGAR", "TEA", "AGRI_PROCESSING"),
                                "method", "CASH_BUDGET", "policyRef", "Illustrative M07-02: seasonal industries on a cash budget"),
                        map("id", "WC_UP_TO_BAND", "facilityTypes", wc, "maxAmount", wcBand, "amountBasis", "FACILITY",
                                "method", "TURNOVER", "policyRef", "Illustrative M07-01: fund-based WC below the band, turnover method"),
                        map("id", "WC_FROM_BAND", "facilityTypes", wc, "minAmount", wcBand, "amountBasis", "FACILITY",
                                "method", "MPBF_II", "policyRef", "Illustrative M07-02: fund-based WC from the band up, MPBF method II"),
                        map("id", "PACKING_CREDIT", "facilityTypes", List.of("PACKING_CREDIT"),
                                "method", "PACKING_CREDIT", "policyRef", "Illustrative trade policy: pre-shipment credit"),
                        map("id", "BILL_DISCOUNTING", "facilityTypes", List.of("BILL_DISCOUNTING"),
                                "method", "BILL_DISCOUNTING", "policyRef", "Illustrative trade policy: receivables discounting"),
                        map("id", "VENDOR_DEALER", "facilityTypes", List.of("VENDOR_FINANCE", "DEALER_FINANCE"),
                                "method", "VENDOR_DEALER", "policyRef", "Illustrative SCF policy: vendor / dealer programmes"),
                        map("id", "LC", "facilityTypes", List.of("LETTER_OF_CREDIT", "LC"),
                                "method", "LC", "policyRef", "Illustrative non-fund policy: LC on the purchase cycle"),
                        map("id", "BG", "facilityTypes", List.of("BANK_GUARANTEE", "BG", "GUARANTEE"),
                                "method", "BG", "policyRef", "Illustrative non-fund policy: BG on contract values"),
                        map("id", "SBLC", "facilityTypes", List.of("STANDBY_LC", "SBLC"),
                                "method", "SBLC", "policyRef", "Illustrative non-fund policy: SBLC on the backed obligation"),
                        map("id", "TERM", "facilityTypes", List.of("TERM_LOAN", "PROJECT_LOAN", "PROJECT_FINANCE"),
                                "method", "TERM_LOAN", "policyRef", "Illustrative term-lending policy: DSCR-based")),
                "methods", map(
                        "TURNOVER", map("turnoverBasis", "PROJECTION_Y1", "requirementOfTurnover", 0.25,
                                "marginOfTurnover", 0.05, "deductActualNwc", true,
                                "policyRef", "Illustrative: 25% of projected turnover, 5% borrower margin (Nayak)"),
                        "MPBF_I", map("basis", "LATEST_ACTUAL", "marginOnWcg", 0.25, "capAtActualNwc", true,
                                "policyRef", "Illustrative: MPBF method I, 25% of the working-capital gap as margin"),
                        "MPBF_II", map("basis", "LATEST_ACTUAL", "marginOnCurrentAssets", 0.25, "capAtActualNwc", true,
                                "policyRef", "Illustrative: MPBF method II, 25% of current assets as margin"),
                        "CASH_BUDGET", map("margin", 0.0, "minimumPeriods", 4,
                                "policyRef", "Illustrative: the peak cumulative deficit of a cash budget of 4+ periods"),
                        "BANK_CASH_FLOW", map("variables", map("CYCLE_DAYS", 90),
                                "steps", List.of(
                                        map("key", "CASH_COSTS", "label", "Cash operating costs", "formula", "COGS + OPERATING_EXPENSES"),
                                        map("key", "CYCLE_NEED", "label", "Operating-cycle need", "formula", "CASH_COSTS * CYCLE_DAYS / 365")),
                                "limitFormula", "MAX(0, CYCLE_NEED - NWC)",
                                "policyRef", "Illustrative bank-specific hook: operating-cycle cash need less NWC"),
                        "PACKING_CREDIT", map("margin", 0.10, "maxCycleDays", 180,
                                "policyRef", "Illustrative: export turnover over the pre-shipment cycle, 10% margin, capped by the order book"),
                        "BILL_DISCOUNTING", map("margin", 0.10, "maxUsanceDays", 90,
                                "policyRef", "Illustrative: credit sales over the receivable cycle (max 90 days), 10% margin"),
                        "VENDOR_DEALER", map("margin", 0.0, "maxCreditDays", 90, "perCounterpartyCap", vendorCap,
                                "programmeCapOfAnchorTurnover", 0.25,
                                "policyRef", "Illustrative: per-counterparty offtake over the credit period, capped"),
                        "LC", map("cashMargin", 0.15, "maxUsanceDays", 180,
                                "policyRef", "Illustrative: purchases over lead time + usance, 15% cash margin"),
                        "BG", map("bgPctByType", map("PERFORMANCE", 0.10, "FINANCIAL", 1.0, "ADVANCE_PAYMENT", 1.0, "BID", 0.02),
                                "cashMarginByType", map("PERFORMANCE", 0.10, "FINANCIAL", 0.25, "ADVANCE_PAYMENT", 0.10, "BID", 0.0),
                                "policyRef", "Illustrative: guarantee value by type of the contract value, cash margin by type"),
                        "SBLC", map("interestCover", 0.10, "cashMargin", 0.10,
                                "policyRef", "Illustrative: the backed obligation plus 10% interest cover"),
                        "TERM_LOAN", map("cfadsFormula", "CFO", "existingDebtServiceFormula", "DEBT_SERVICE",
                                "revenueLine", "REVENUE", "ebitdaLine", "EBITDA",
                                "minDscr", 1.20, "minAverageDscr", 1.30, "interestDuringMoratorium", "SERVICED",
                                "balloonDetectionMultiple", 1.5, "maxDebtShareOfProjectCost", 0.75,
                                "maxMoratoriumAfterDccoMonths", 6, "maxDccoDeferralMonths", 24,
                                "productCaps", map(
                                        "TERM_LOAN", map("maxTenorMonths", 120, "maxMoratoriumMonths", 24,
                                                "maxStepUp", 0.15, "maxBalloonShare", 0.25),
                                        "PROJECT_LOAN", map("maxTenorMonths", 240, "maxMoratoriumMonths", 36,
                                                "maxStepUp", 0.20, "maxBalloonShare", 0.30)),
                                "stressScenarios", List.of(
                                        map("code", "REVENUE_MINUS_10", "label", "Revenue -10%", "revenueShock", -0.10),
                                        map("code", "MARGIN_MINUS_2PP", "label", "EBITDA margin -2 pp", "ebitdaMarginShock", -0.02),
                                        map("code", "RATE_PLUS_100BP", "label", "Rate +100 bp", "rateShock", 0.01),
                                        map("code", "COMBINED", "label", "Revenue -10%, rate +100 bp",
                                                "revenueShock", -0.10, "rateShock", 0.01)),
                                "policyRef", "Illustrative: min DSCR 1.20, average 1.30, caps per product")));
    }

    private static Map<String, Object> map(Object... kv) {
        if (kv.length % 2 != 0) {
            throw new IllegalArgumentException("Expected even number of args");
        }
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) {
            m.put((String) kv[i], kv[i + 1]);
        }
        return m;
    }
}
