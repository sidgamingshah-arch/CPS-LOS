package com.helix.config.seed;

import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Ships the masters behind roadmap Theme D items D1 and D2.
 *
 * <h2>D1 — the bank's own internal rating system</h2>
 * <ul>
 *   <li>{@code RATING_SYSTEM_OF_RECORD} (one record per jurisdiction): which rating is the rating OF RECORD —
 *       {@code INTERNAL_OF_RECORD} (today: Helix's scorecard / model of record, with the bank system's grade a
 *       reference view) or {@code EXTERNAL_OF_RECORD} (the bank system's ingested grade, with Helix's rating the
 *       challenger). Both shipped jurisdictions ship INTERNAL_OF_RECORD, so nothing moves on roll-out; switching is
 *       a maker-checker edit of this record, never a code branch.</li>
 *   <li>{@code INTERNAL_RATING_SYSTEM} / {@code BANK_IRS}: a generic system definition — the endpoint (blank =
 *       not connected), its own scale, the authored equivalence onto the master ladder, whether it publishes a PD,
 *       and the reasons an override / fallback may cite. The scale and equivalence are ILLUSTRATIVE until a bank
 *       supplies its system's own.</li>
 *   <li>{@code INTERNAL_RATING_FIELD_MAP} / {@code BANK_IRS}: the governed mapping from CPS's records (counterparty
 *       master, credit inputs incl. the spread of record, the deal envelope's facilities and collateral cover) to
 *       the system's request fields, each marked mandatory or not. A request is refused until every mandatory
 *       field is present: no field is re-keyed.</li>
 * </ul>
 *
 * <h2>D2 — core-banking account conduct</h2>
 * <ul>
 *   <li>{@code ACCOUNT_CONDUCT_METRIC} (one record per metric code): label, unit, period basis and aggregation.
 *       A feed value for a code with no record is refused, never stored ungoverned.</li>
 *   <li>{@code EWS_TRIGGER} records naming a {@code conductMetric}: the early-warning agent raises a conduct
 *       signal when an account's latest period crosses the amber / red threshold.</li>
 * </ul>
 *
 * <p>Absent-only per record ({@link MasterDataService#seedIfAbsent}), every startup, after {@link MasterSeeder};
 * a bank's own maker-checker edit is never overwritten.</p>
 */
@Component
@Order(27)
public class RatingSystemAndConductSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(RatingSystemAndConductSeeder.class);

    public static final String SYSTEM_CODE = "BANK_IRS";

    private final MasterDataService masters;
    private boolean rollout;

    public RatingSystemAndConductSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        rollout = masters.hasAny();

        // ---------------------------------------------------------------- D1
        for (String jur : List.of("IN-RBI", "AE-CBUAE")) {
            seed("RATING_SYSTEM_OF_RECORD", jur, map(
                    "mode", "INTERNAL_OF_RECORD",
                    "systemCode", SYSTEM_CODE,
                    "description", "Which rating is the rating of record in " + jur + ": INTERNAL_OF_RECORD (Helix's"
                            + " scorecard / model of record; the bank system's grade is a reference view) or"
                            + " EXTERNAL_OF_RECORD (the bank system's ingested grade; Helix's rating is the challenger)."));
        }

        List<String> scale = new ArrayList<>();
        Map<String, Object> equivalence = new LinkedHashMap<>();
        String[] ladder = {"AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"};
        for (int i = 0; i < ladder.length; i++) {
            scale.add("IRS" + (i + 1));
            equivalence.put("IRS" + (i + 1), ladder[i]);
        }
        seed("INTERNAL_RATING_SYSTEM", SYSTEM_CODE, map(
                "name", "Bank internal rating system (generic contract)",
                "endpoint", "",
                "requestPath", "/ratings/requests",
                "payloadVersion", "1.0",
                "timeoutMs", 8000,
                "scale", scale,
                "gradeEquivalence", equivalence,
                "publishesPd", true,
                "overrideReasons", List.of("MATERIAL_INFORMATION_NOT_IN_SYSTEM", "GROUP_OR_PARENT_SUPPORT",
                        "EXTERNAL_GRADE_OUT_OF_DATE", "CREDIT_POLICY_DIRECTION"),
                "fallbackReasons", List.of("INSUFFICIENT_DATA", "SYSTEM_UNAVAILABLE"),
                "illustrative", true,
                "note", "Illustrative scale and equivalence until the bank supplies its system's own. A blank endpoint"
                        + " means the system is not connected: requests are refused and the system may still push"
                        + " grades to CPS's inbound ingest."));

        seed("INTERNAL_RATING_FIELD_MAP", SYSTEM_CODE, map(
                "systemCode", SYSTEM_CODE,
                "fields", List.of(
                        f("obligor.cpsReference", "counterparty.reference", "CPS counterparty reference", true),
                        f("obligor.legalName", "counterparty.legalName", "Legal name", true),
                        f("obligor.registrationNo", "counterparty.registrationNo", "Registration number", true),
                        f("obligor.legalForm", "counterparty.legalForm", "Legal form", false),
                        f("obligor.pan", "counterparty.pan", "PAN", false),
                        f("obligor.sector", "counterparty.sector", "Sector", true),
                        f("obligor.segment", "counterparty.segment", "Segment", true),
                        f("obligor.country", "counterparty.country", "Country", false),
                        f("obligor.incorporationDate", "counterparty.incorporationDate", "Date of incorporation", false),
                        f("deal.applicationReference", "application.applicationReference", "Application reference", true),
                        f("deal.requestedAmount", "application.requestedAmount", "Requested amount", true),
                        f("deal.currency", "application.currency", "Currency", true),
                        f("deal.tenorMonths", "application.tenorMonths", "Tenor (months)", true),
                        f("deal.facilities", "envelope.facilities", "Proposed facilities", true),
                        requireTrue(f("financials.spreadConfirmed", "application.spreadConfirmed",
                                "Spread of record confirmed", true)),
                        f("financials.revenue", "application.latestFinancials.REVENUE", "Revenue", true),
                        f("financials.ebitda", "application.latestFinancials.EBITDA", "EBITDA", true),
                        f("financials.totalDebt", "application.latestFinancials.TOTAL_DEBT", "Total debt", true),
                        f("financials.netWorth", "application.latestFinancials.NET_WORTH", "Net worth", false),
                        f("ratios.netLeverage", "application.ratios.NET_LEVERAGE", "Net leverage", true),
                        f("ratios.dscr", "application.ratios.DSCR", "DSCR", false),
                        f("ratios.interestCoverage", "application.ratios.INTEREST_COVERAGE", "Interest coverage", false),
                        f("collateral.totalCover", "envelope.totalCollateralCover", "Total effective collateral cover",
                                true),
                        f("collateral.items", "envelope.collaterals", "Collateral items", false))));

        // ---------------------------------------------------------------- D2
        metric("UTILISATION_AVG", "Average limit utilisation", "PERCENT", "AVERAGE",
                "Average of daily drawn balance over sanctioned limit for the period, in percent");
        metric("UTILISATION_PEAK", "Peak limit utilisation", "PERCENT", "PEAK",
                "Highest daily drawn balance over sanctioned limit in the period, in percent (above 100 = overdrawn)");
        metric("OVERDRAWAL_DAYS", "Days overdrawn", "DAYS", "SUM",
                "Days in the period the account ran above its limit or drawing power");
        metric("OVERDRAWAL_MAX", "Largest overdrawal", "AMOUNT", "MAX",
                "Largest amount by which the account exceeded its limit or drawing power in the period");
        metric("CHEQUE_RETURNS_COUNT", "Cheque returns (count)", "COUNT", "SUM",
                "Inward cheques returned unpaid for want of funds in the period");
        metric("CHEQUE_RETURNS_VALUE", "Cheque returns (value)", "AMOUNT", "SUM",
                "Value of inward cheques returned unpaid for want of funds in the period");
        metric("ECS_RETURNS_COUNT", "ECS / mandate returns (count)", "COUNT", "SUM",
                "Electronic debit mandates (ECS / NACH) returned unpaid in the period");
        metric("ECS_RETURNS_VALUE", "ECS / mandate returns (value)", "AMOUNT", "SUM",
                "Value of electronic debit mandates returned unpaid in the period");
        metric("LC_DEVOLVEMENT_COUNT", "LC devolvements (count)", "COUNT", "SUM",
                "Letters of credit devolved on the bank (not met by the customer on due date) in the period");
        metric("LC_DEVOLVEMENT_VALUE", "LC devolvements (value)", "AMOUNT", "SUM",
                "Value of letters of credit devolved in the period");
        metric("BG_INVOCATION_COUNT", "BG invocations (count)", "COUNT", "SUM",
                "Bank guarantees invoked in the period");
        metric("BG_INVOCATION_VALUE", "BG invocations (value)", "AMOUNT", "SUM",
                "Value of bank guarantees invoked in the period");
        Map<String, Object> sma = metricPayload("SMA / NPA status", "CODE", "LATEST",
                "The account's special-mention / asset classification at period end");
        sma.put("allowedValues", List.of("STANDARD", "SMA-0", "SMA-1", "SMA-2", "NPA"));
        sma.put("periodBasis", "POINT_IN_TIME");
        seed("ACCOUNT_CONDUCT_METRIC", "SMA_STATUS", sma);
        metric("INTEREST_SERVICING_DELAY_DAYS", "Interest servicing delay", "DAYS", "MAX",
                "Longest delay, in days past the due date, before interest due in the period was serviced");
        metric("CREDIT_SUMMATIONS", "Credit summations", "AMOUNT", "SUM",
                "Credit turnover routed through the account in the period");

        seed("EWS_TRIGGER", "CONDUCT_OVERDRAWAL", map("enabled", true, "conductMetric", "OVERDRAWAL_DAYS",
                "thresholds", map("amber", ">=7", "red", ">=30"), "criticality", "HIGH", "nature", "REAL_TIME"));
        seed("EWS_TRIGGER", "CONDUCT_CHEQUE_RETURNS", map("enabled", true, "conductMetric", "CHEQUE_RETURNS_COUNT",
                "thresholds", map("amber", ">=2", "red", ">=5"), "criticality", "HIGH", "nature", "REAL_TIME"));
        seed("EWS_TRIGGER", "CONDUCT_LC_DEVOLVEMENT", map("enabled", true, "conductMetric", "LC_DEVOLVEMENT_COUNT",
                "thresholds", map("amber", ">=1", "red", ">=2"), "criticality", "HIGH", "nature", "REAL_TIME"));
        seed("EWS_TRIGGER", "CONDUCT_SMA", map("enabled", true, "conductMetric", "SMA_STATUS",
                "codes", map("amber", List.of("SMA-0", "SMA-1"), "red", List.of("SMA-2", "NPA")),
                "criticality", "HIGH", "nature", "REAL_TIME"));
    }

    private void metric(String code, String label, String unit, String aggregation, String description) {
        seed("ACCOUNT_CONDUCT_METRIC", code, metricPayload(label, unit, aggregation, description));
    }

    private static Map<String, Object> metricPayload(String label, String unit, String aggregation, String description) {
        return map("label", label, "unit", unit, "periodBasis", "MONTHLY", "aggregation", aggregation,
                "description", description);
    }

    private static Map<String, Object> f(String target, String source, String label, boolean mandatory) {
        return map("target", target, "source", source, "label", label, "mandatory", mandatory);
    }

    private static Map<String, Object> requireTrue(Map<String, Object> field) {
        field.put("requireTrue", true);
        return field;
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
