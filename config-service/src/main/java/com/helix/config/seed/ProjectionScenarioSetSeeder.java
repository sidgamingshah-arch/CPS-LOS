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
 * Seeds the {@code PROJECTION_SCENARIO_SET} master — the governed three-scenario delta set a
 * multi-year proforma is stressed with, keyed by the {@code PROJECTION_TEMPLATE}'s own
 * {@code templateKey}.
 *
 * <h2>Why this is a separate seeder</h2>
 * <p>{@code MasterSeeder} is shared by every master type and must not be edited for one type's
 * sake, and {@link MasterDataService#seedIfAbsent} cannot AMEND an existing record — so the
 * scenarios could not simply be added to the already-shipped {@code proj-corp-v1} template payload
 * without overwriting a bank's own approved version of it. A sibling record under its own type,
 * delivered by its own runner, adds the capability without touching either.</p>
 *
 * <h2>Why the deltas are config at all</h2>
 * <p>risk-service resolves scenarios from two sources and BOTH are config: the template payload's
 * own {@code scenarios} block (so a bank that authors them on the template it owns wins), else this
 * master. With neither present it refuses with 409 rather than applying a built-in downside,
 * because a defaulted downside is a fabricated one — a number nobody authored, standing next to an
 * authoritative base case.</p>
 *
 * <h2>Two properties of the shipped set worth reading</h2>
 * <ul>
 *   <li><b>LIKELY carries only zero deltas.</b> The consumer ENFORCES this (409 otherwise): a
 *       likely case that differs from the base proforma is a second management case competing with
 *       the figure of record.</li>
 *   <li><b>Amortisation and the tax rate are not flexed.</b> A contractual amortisation schedule
 *       and a statutory rate are not macro scenarios. A consequence worth having: the projected
 *       debt path is then identical across all three scenarios, so the DSCR ordering
 *       WORST &lt; LIKELY &lt; BEST falls out of the cash flow alone instead of being a race between
 *       two moving legs.</li>
 * </ul>
 *
 * <p>Seeding is per-record and ABSENT-ONLY, and a single unseedable record must never stop
 * config-service booting (every other service would fall back to its built-in packs), so each
 * delivery is individually guarded — exactly like {@code MasterSeeder}.</p>
 */
@Component
@Order(21)
public class ProjectionScenarioSetSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ProjectionScenarioSetSeeder.class);

    private static final String TYPE = "PROJECTION_SCENARIO_SET";

    private final MasterDataService masters;

    /** True when the store already held masters when this run began — a roll-out, not a bootstrap. */
    private boolean rollout;

    public ProjectionScenarioSetSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        rollout = masters.hasAny();

        // Keyed by the shipped 5-year corporate template. The driver keys below are exactly the
        // ones proj-corp-v1 declares; the consumer REFUSES (409) a delta naming a driver the
        // resolved template does not declare, because such a flex silently does nothing.
        seed("proj-corp-v1", null, map(
                "templateKey", "proj-corp-v1",
                "displayName", "Corporate three-scenario set",
                "scenarios", List.of(
                        // The management case. Zero deltas, declared explicitly rather than left as
                        // an empty block, so the set states its own base case instead of leaving a
                        // reader to infer which column it is.
                        scenario("LIKELY", "Likely / management case", map(
                                "revenue_growth", 0.0,
                                "ebitda_margin", 0.0,
                                "interest_rate", 0.0,
                                "capex_pct_revenue", 0.0)),
                        scenario("BEST", "Best case — demand recovery, easing rates", map(
                                "revenue_growth", 0.05,
                                "ebitda_margin", 0.02,
                                "interest_rate", -0.01,
                                "capex_pct_revenue", -0.01)),
                        scenario("WORST", "Worst case — demand shock, margin and rate stress", map(
                                "revenue_growth", -0.05,
                                "ebitda_margin", -0.03,
                                "interest_rate", 0.02,
                                "capex_pct_revenue", 0.02))),
                "notes", List.of(
                        "Deltas are ADDITIVE on the analyst's effective drivers, not on the template default.",
                        "amortisation_pct and tax_rate are deliberately absent: a contractual schedule and a "
                                + "statutory rate are not macro scenarios.")));
    }

    private static Map<String, Object> scenario(String code, String label, Map<String, Object> deltas) {
        return map("code", code, "label", label, "deltas", deltas);
    }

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
