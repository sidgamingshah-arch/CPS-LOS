package com.helix.config.seed;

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
 * U1 lane b (renewal pack I): {@code PROPOSAL_FORMAT/RENEWAL_CAM}, the renewal credit-proposal layout. It holds
 * FULL_CAM's sections plus the three renewal sections ({@code assessment}, {@code prior_condition_compliance},
 * {@code projection_validation}) placed after {@code account_conduct}. Explicit-pick ({@code segment ""}), so it is in
 * force only on a deal whose proposal is generated with {@code format=RENEWAL_CAM}: no segment's default layout moves.
 * Every section is a rendering of a read; none produces or moves a figure. Absent-only on type + key; a delivery into
 * a store that held master records before this boot (a release roll-out) is audited, a first install is not.
 */
@Component
@Order(33)
public class RenewalPackSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(RenewalPackSeeder.class);

    public static final String TYPE = "PROPOSAL_FORMAT";
    public static final String RECORD_KEY = "RENEWAL_CAM";

    private final MasterDataService masters;

    public RenewalPackSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        try {
            masters.seedIfAbsent(TYPE, RECORD_KEY, null, payload(), populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", TYPE, RECORD_KEY, e);
        }
    }

    /** The seeded payload: FULL_CAM's sections in FULL_CAM's order, the renewal three after account_conduct. */
    public static Map<String, Object> payload() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Renewal CAM (full CAM with the renewal pack)");
        p.put("segment", "");
        p.put("illustrative", true);
        p.put("sections", List.of(
                sec("executive_summary", "Executive Summary"),
                sec("borrower_background", "Borrower Background & Management"),
                sec("industry_outlook", "Industry Outlook"),
                sec("facilities", "Facilities Proposed"),
                sec("sublimits", "Sublimits & Interchangeability"),
                sec("collateral", "Collateral & Security"),
                sec("security_perfection", "Security & Perfection Status"),
                sec("financials", "Financial Position (latest)"),
                sec("financial_trend", "Financial Trend (multi-year)"),
                sec("ratios", "Key Ratios"),
                sec("rating", "Risk Rating"),
                sec("key_risks_mitigants", "Key Risks & Mitigants"),
                sec("capital", "Capital Projection"),
                sec("pricing", "Risk-Adjusted Pricing"),
                sec("raroc_profitability", "RAROC & Profitability"),
                sec("covenants", "Covenants"),
                sec("conditions", "Conditions Precedent & Subsequent"),
                sec("deviations", "Deviations & Justifications"),
                sec("esg", "ESG Assessment"),
                sec("account_conduct", "Account Conduct"),
                sec("assessment", "Facility Assessment of Record"),
                sec("prior_condition_compliance", "Prior Deal — Condition & Covenant Compliance"),
                sec("projection_validation", "Projection Validation"),
                sec("regulatory_compliance", "Regulatory & Exposure-Norm Compliance"),
                sec("routing", "Approval Routing"),
                sec("recommendation", "Recommendation"),
                sec("provenance", "Provenance")));
        return p;
    }

    private static Map<String, Object> sec(String key, String title) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("title", title);
        return m;
    }

    /** True when the store held master records before this JVM started (as {@link ServicingSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
