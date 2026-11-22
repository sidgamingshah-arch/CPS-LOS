package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.JsonNodeFactory;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.helix.common.taxonomy.StandardRatios;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.dto.AiCamDtos.FigureRow;
import com.helix.decision.dto.AiCamDtos.FigureSection;
import com.helix.decision.repo.CovenantRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.text.DecimalFormat;
import java.text.DecimalFormatSymbols;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * Assembles the CPS FIGURES PACKAGE for a deal: CPS's figures of record (confirmed spread, ratios,
 * rating, capital, pricing, facilities, collateral, covenants, DoA routing), each value COPIED VERBATIM
 * from the upstream JSON with the endpoint + JSON pointer it came from and the source record's own
 * timestamp. It is the input AI CAM drafts narrative around, and the source of the figure sections CPS
 * renders itself. It never writes and never audits; upstream HTTP reads happen with no transaction open.
 */
@Service
public class FiguresPackageService {

    public static final String SCHEMA = "cps-figures-package/1";
    public static final String CPS_PART = "CPS FIGURES OF RECORD (DETERMINISTIC)";

    /** Canonical-chart amount lines, in the order the package lists them. */
    static final List<String> FIN_ORDER = List.of("REVENUE", "EBITDA", "TOTAL_DEBT", "INTEREST_EXPENSE", "PAT",
            "NET_WORTH", "CFO", "CASH", "EBIT", "PBT", "GROSS_PROFIT", "TOTAL_ASSETS", "CURRENT_ASSETS",
            "CURRENT_LIABILITIES", "LONG_TERM_DEBT", "SHORT_TERM_DEBT", "WORKING_CAPITAL", "DEBT_SERVICE",
            "DEPRECIATION", "TAX", "COGS", "OPERATING_EXPENSES");
    static final Set<String> AMOUNT_KEYS = Set.copyOf(FIN_ORDER);
    static final List<String> RATIO_ORDER = List.of("NET_LEVERAGE", "GROSS_LEVERAGE", "INTEREST_COVERAGE", "DSCR",
            "CFO_DSCR", "CURRENT_RATIO", "GEARING", "ASSET_TURNOVER", "EBITDA_MARGIN", "NET_MARGIN",
            "RETURN_ON_EQUITY", "CFO_TO_DEBT", "CASH_CONVERSION", "FCF_TO_DEBT");
    static final Map<String, String> LABELS = Map.ofEntries(
            Map.entry("REVENUE", "Revenue"), Map.entry("EBITDA", "EBITDA"), Map.entry("TOTAL_DEBT", "Total debt"),
            Map.entry("INTEREST_EXPENSE", "Interest expense"), Map.entry("PAT", "PAT"),
            Map.entry("NET_WORTH", "Net worth"), Map.entry("CFO", "Cash flow from operations"),
            Map.entry("CASH", "Cash"), Map.entry("EBIT", "EBIT"), Map.entry("PBT", "PBT"),
            Map.entry("GROSS_PROFIT", "Gross profit"), Map.entry("TOTAL_ASSETS", "Total assets"),
            Map.entry("CURRENT_ASSETS", "Current assets"), Map.entry("CURRENT_LIABILITIES", "Current liabilities"),
            Map.entry("LONG_TERM_DEBT", "Long-term debt"), Map.entry("SHORT_TERM_DEBT", "Short-term debt"),
            Map.entry("WORKING_CAPITAL", "Working capital"), Map.entry("DEBT_SERVICE", "Debt service"),
            Map.entry("DEPRECIATION", "Depreciation"), Map.entry("TAX", "Tax"), Map.entry("COGS", "COGS"),
            Map.entry("OPERATING_EXPENSES", "Operating expenses"),
            Map.entry("NET_LEVERAGE", "Net leverage"), Map.entry("GROSS_LEVERAGE", "Gross leverage"),
            Map.entry("INTEREST_COVERAGE", "Interest coverage"), Map.entry("DSCR", "DSCR"),
            Map.entry("CFO_DSCR", "CFO DSCR"), Map.entry("CURRENT_RATIO", "Current ratio"),
            Map.entry("GEARING", "Gearing"), Map.entry("ASSET_TURNOVER", "Asset turnover"),
            Map.entry("EBITDA_MARGIN", "EBITDA margin"), Map.entry("NET_MARGIN", "Net margin"),
            Map.entry("RETURN_ON_EQUITY", "Return on equity"), Map.entry("CFO_TO_DEBT", "CFO to debt"),
            Map.entry("CASH_CONVERSION", "Cash conversion"), Map.entry("FCF_TO_DEBT", "FCF to debt"));

    public record FiguresPackage(Map<String, Object> body, JsonNode bodyNode, String packageSha256,
                                 String figuresSha256, String text, String textSha256,
                                 List<FigureSection> figureSections) {
    }

    private final UpstreamClient upstream;
    private final CovenantRepository covenants;
    private final CreditDecisionRepository decisions;
    private final ObjectMapper json;
    private final TransactionTemplate readTx;

    public FiguresPackageService(UpstreamClient upstream, CovenantRepository covenants,
                                 CreditDecisionRepository decisions, ObjectMapper json,
                                 PlatformTransactionManager txm) {
        this.upstream = upstream;
        this.covenants = covenants;
        this.decisions = decisions;
        this.json = json;
        this.readTx = new TransactionTemplate(txm);
        this.readTx.setReadOnly(true);
    }

    public FiguresPackage assemble(String ref) {
        // 1. HTTP first, with no transaction open (SQLite: one pooled connection).
        JsonNode env = upstream.envelopeJson(ref);
        JsonNode risk = upstream.riskSummaryJson(ref);
        JsonNode spreads = upstream.spreadVersionsJson(ref);
        JsonNode rating = risk == null ? null : risk.get("rating");
        if (rating == null || rating.isNull()) {
            throw ApiException.conflict("the deal must be rated first: no rating of record for " + ref);
        }
        JsonNode latestSpread = null;
        if (spreads != null && spreads.isArray()) {
            for (JsonNode v : spreads) {
                if (latestSpread == null || v.path("versionNo").asInt() > latestSpread.path("versionNo").asInt()) {
                    latestSpread = v;
                }
            }
        }
        if (latestSpread == null || !latestSpread.path("confirmed").asBoolean(false)) {
            throw ApiException.conflict("figures of record need a confirmed spread ("
                    + (latestSpread == null ? "no spread version exists"
                    : "latest version v" + latestSpread.path("versionNo").asInt() + " is unconfirmed") + ")");
        }
        // 2. Short read-only transaction for decision-service's own records (same finders as the GETs).
        record Local(JsonNode covenants, JsonNode decision) { }
        Local local = readTx.execute(st -> {
            ArrayNode cov = JsonNodeFactory.instance.arrayNode();
            covenants.findByApplicationReference(ref).forEach(c -> cov.add(json.valueToTree(c)));
            JsonNode dec = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(ref)
                    .map(d -> (JsonNode) json.valueToTree(d)).orElse(null);
            return new Local(cov, dec);
        });
        return build(ref, env, risk, latestSpread, local.covenants(), local.decision());
    }

    // ------------------------------------------------------------------ build

    private FiguresPackage build(String ref, JsonNode env, JsonNode risk, JsonNode spread, JsonNode cov,
                                 JsonNode decision) {
        String ccy = env.path("currency").asText("");
        String envEp = "/origination/api/applications/" + ref + "/envelope";
        String riskEp = "/risk/api/risk/" + ref;
        String decEp = "/decision/api/decisions/" + ref;
        String covEp = "/decision/api/decisions/" + ref + "/covenants";
        String spreadAsOf = text(spread.get("confirmedAt"));
        List<Map<String, Object>> figures = new ArrayList<>();

        addFig(figures, "deal.totalProposedAmount", "deal", "Proposed total exposure", env.get("totalProposedAmount"),
                "AMOUNT", ccy, envEp, "/totalProposedAmount", null, true);
        addFig(figures, "deal.tenorMonths", "deal", "Tenor", env.get("tenorMonths"), "MONTHS", null, envEp,
                "/tenorMonths", null, true);
        addFig(figures, "deal.totalCollateralCover", "deal", "Total effective collateral cover",
                env.get("totalCollateralCover"), "AMOUNT", ccy, envEp, "/totalCollateralCover", null, true);

        JsonNode fin = env.path("latestFinancials");
        for (String k : ordered(fin, FIN_ORDER)) {
            addFig(figures, "fin." + k, "financials", label(k), fin.get(k), finUnit(k),
                    "AMOUNT".equals(finUnit(k)) ? ccy : null, envEp, "/latestFinancials/" + k, spreadAsOf, true);
        }
        JsonNode ratios = env.path("ratios");
        for (String k : ordered(ratios, RATIO_ORDER)) {
            addFig(figures, "ratio." + k, "ratios", label(k), ratios.get(k), ratioUnit(k), null, envEp,
                    "/ratios/" + k, spreadAsOf, true);
        }
        JsonNode rating = risk.path("rating");
        String ratingAsOf = text(rating.get("confirmedAt")) != null ? text(rating.get("confirmedAt"))
                : text(rating.get("createdAt"));
        addFig(figures, "rating.finalGrade", "rating", "Final grade", rating.get("finalGrade"), "GRADE", null, riskEp, "/rating/finalGrade", ratingAsOf, true);
        addFig(figures, "rating.modelGrade", "rating", "Model grade", rating.get("modelGrade"), "GRADE", null, riskEp, "/rating/modelGrade", ratingAsOf, true);
        addFig(figures, "rating.pd", "rating", "Probability of default", rating.get("pd"), "FRACTION", null, riskEp, "/rating/pd", ratingAsOf, true);
        addFig(figures, "rating.lgd", "rating", "Loss given default", rating.get("lgd"), "FRACTION", null, riskEp, "/rating/lgd", ratingAsOf, true);
        addFig(figures, "rating.ead", "rating", "Exposure at default", rating.get("ead"), "AMOUNT", ccy, riskEp, "/rating/ead", ratingAsOf, true);
        addFig(figures, "rating.modelScore", "rating", "Model score", rating.get("modelScore"), "NUMBER", null, riskEp, "/rating/modelScore", ratingAsOf, true);
        addFig(figures, "rating.overridden", "rating", "Overridden", rating.get("overridden"), "BOOL", null, riskEp, "/rating/overridden", ratingAsOf, true);
        addFig(figures, "rating.confirmed", "rating", "Rating confirmed", rating.get("confirmed"), "BOOL", null, riskEp, "/rating/confirmed", ratingAsOf, true);
        addFig(figures, "rating.confirmedBy", "rating", "Rating confirmed by", rating.get("confirmedBy"), "TEXT", null, riskEp, "/rating/confirmedBy", ratingAsOf, true);
        JsonNode sb = rating.path("scoreBreakdown");
        addFig(figures, "rating.pdSource", "rating", "PD source", sb.get("pdSource"), "TEXT", null, riskEp, "/rating/scoreBreakdown/pdSource", ratingAsOf, true);
        addFig(figures, "rating.lgdSource", "rating", "LGD source", sb.get("lgdSource"), "TEXT", null, riskEp, "/rating/scoreBreakdown/lgdSource", ratingAsOf, true);

        JsonNode cap = risk.path("capital");
        String capAsOf = text(cap.get("createdAt"));
        addFig(figures, "capital.exposureClass", "capital", "Exposure class", cap.get("exposureClass"), "TEXT", null, riskEp, "/capital/exposureClass", capAsOf, true);
        addFig(figures, "capital.ead", "capital", "Capital EAD", cap.get("ead"), "AMOUNT", ccy, riskEp, "/capital/ead", capAsOf, true);
        addFig(figures, "capital.appliedRiskWeight", "capital", "Applied risk weight", cap.get("appliedRiskWeight"), "FRACTION", null, riskEp, "/capital/appliedRiskWeight", capAsOf, true);
        addFig(figures, "capital.rwa", "capital", "RWA", cap.get("rwa"), "AMOUNT", ccy, riskEp, "/capital/rwa", capAsOf, true);
        addFig(figures, "capital.capitalRequired", "capital", "Capital required", cap.get("capitalRequired"), "AMOUNT", ccy, riskEp, "/capital/capitalRequired", capAsOf, true);
        addFig(figures, "capital.capitalRatio", "capital", "Capital ratio", cap.get("capitalRatio"), "FRACTION", null, riskEp, "/capital/capitalRatio", capAsOf, true);
        addFig(figures, "capital.capitalPackCode", "capital", "Capital pack", cap.get("capitalPackCode"), "TEXT", null, riskEp, "/capital/capitalPackCode", capAsOf, true);

        JsonNode pr = risk.path("pricing");
        String prAsOf = text(pr.get("createdAt"));
        addFig(figures, "pricing.recommendedRate", "pricing", "Recommended rate", pr.get("recommendedRate"), "FRACTION", null, riskEp, "/pricing/recommendedRate", prAsOf, true);
        addFig(figures, "pricing.raroc", "pricing", "RAROC", pr.get("raroc"), "FRACTION", null, riskEp, "/pricing/raroc", prAsOf, true);
        addFig(figures, "pricing.hurdleRaroc", "pricing", "Hurdle RAROC", pr.get("hurdleRaroc"), "FRACTION", null, riskEp, "/pricing/hurdleRaroc", prAsOf, true);
        addFig(figures, "pricing.belowHurdle", "pricing", "Below hurdle", pr.get("belowHurdle"), "BOOL", null, riskEp, "/pricing/belowHurdle", prAsOf, true);
        addFig(figures, "pricing.expectedLoss", "pricing", "Expected loss", pr.get("expectedLoss"), "AMOUNT", ccy, riskEp, "/pricing/expectedLoss", prAsOf, true);
        addFig(figures, "pricing.capitalCharge", "pricing", "Capital charge", pr.get("capitalCharge"), "AMOUNT", ccy, riskEp, "/pricing/capitalCharge", prAsOf, true);
        addFig(figures, "pricing.costOfFundsAmount", "pricing", "Cost of funds", pr.get("costOfFundsAmount"), "AMOUNT", ccy, riskEp, "/pricing/costOfFundsAmount", prAsOf, true);
        addFig(figures, "pricing.opexAmount", "pricing", "Opex", pr.get("opexAmount"), "AMOUNT", ccy, riskEp, "/pricing/opexAmount", prAsOf, true);

        if (decision != null) {
            String decAsOf = text(decision.get("decidedAt")) != null ? text(decision.get("decidedAt"))
                    : text(decision.get("createdAt"));
            addFig(figures, "routing.requiredAuthority", "routing", "Required authority", decision.get("requiredAuthority"), "TEXT", null, decEp, "/requiredAuthority", decAsOf, true);
            addFig(figures, "routing.status", "routing", "Routing status", decision.get("status"), "TEXT", null, decEp, "/status", decAsOf, false);
            addFig(figures, "routing.outcome", "routing", "Outcome", decision.get("outcome"), "TEXT", null, decEp, "/outcome", decAsOf, false);
            addFig(figures, "routing.decidedBy", "routing", "Decided by", decision.get("decidedBy"), "TEXT", null, decEp, "/decidedBy", decAsOf, false);
            addFig(figures, "routing.committeeLabel", "routing", "Committee", decision.get("committeeLabel"), "TEXT", null, decEp, "/committeeLabel", decAsOf, false);
            addFig(figures, "routing.conditions", "routing", "Conditions", decision.get("conditions"), "TEXT", null, decEp, "/conditions", decAsOf, true);
            addFig(figures, "routing.deviations", "routing", "Deviations", decision.get("deviations"), "TEXT", null, decEp, "/deviations", decAsOf, true);
        }

        // ---- tables (cells copied verbatim) ----
        List<Map<String, Object>> facilities = new ArrayList<>();
        JsonNode facs = env.path("facilities");
        for (int i = 0; i < facs.size(); i++) {
            JsonNode f = facs.get(i);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("pointer", "/facilities/" + i);
            row.put("endpoint", envEp);
            row.put("cells", cells(f, "reference", "ordinal", "primary", "facilityType", "amount", "currency",
                    "tenorMonths", "purpose", "indicativeRate", "rateType"));
            List<Map<String, Object>> subs = new ArrayList<>();
            JsonNode sl = f.path("sublimits");
            for (int j = 0; j < sl.size(); j++) {
                Map<String, Object> s = new LinkedHashMap<>();
                s.put("pointer", "/facilities/" + i + "/sublimits/" + j);
                s.put("cells", cells(sl.get(j), "code", "productType", "amount", "currency", "tenorMonths",
                        "interchangeableGroup"));
                subs.add(s);
            }
            row.put("sublimits", subs);
            facilities.add(row);
        }
        List<Map<String, Object>> collateral = new ArrayList<>();
        JsonNode cols = env.path("collaterals");
        for (int i = 0; i < cols.size(); i++) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("pointer", "/collaterals/" + i);
            row.put("endpoint", envEp);
            row.put("cells", cells(cols.get(i), "collateralType", "description", "marketValue", "haircut",
                    "effectiveValue", "perfectionStatus", "valuationDate"));
            collateral.add(row);
        }
        List<Map<String, Object>> covenantRows = new ArrayList<>();
        for (int i = 0; i < cov.size(); i++) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("pointer", "/" + i);
            row.put("endpoint", covEp);
            row.put("cells", cells(cov.get(i), "covenantType", "metric", "operator", "threshold", "testFrequency",
                    "breachSeverity", "active", "createdAt"));
            covenantRows.add(row);
        }
        // Prior periods exclude the period latestFinancials represents (the first entry), so the current
        // year is never called a "prior period".
        List<Map<String, Object>> prior = new ArrayList<>();
        JsonNode periods = env.path("periodFinancials");
        for (int i = 1; i < periods.size(); i++) {
            JsonNode p = periods.get(i);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("pointer", "/periodFinancials/" + i);
            row.put("endpoint", envEp);
            row.put("label", p.path("label").asText(""));
            row.put("values", p.path("values").deepCopy());
            prior.add(row);
        }
        Map<String, Object> tables = new LinkedHashMap<>();
        tables.put("facilities", facilities);
        tables.put("collateral", collateral);
        tables.put("covenants", covenantRows);
        tables.put("priorPeriods", prior);

        Map<String, Object> spreadInfo = new LinkedHashMap<>();
        spreadInfo.put("versionNo", spread.get("versionNo"));
        spreadInfo.put("source", spread.get("source"));
        spreadInfo.put("confirmedBy", spread.get("confirmedBy"));
        spreadInfo.put("confirmedAt", spread.get("confirmedAt"));

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("schema", SCHEMA);
        body.put("applicationReference", ref);
        body.put("counterpartyName", env.path("counterpartyName").asText(""));
        body.put("jurisdiction", env.path("jurisdiction").asText(""));
        body.put("segment", env.path("segment").asText(""));
        body.put("currency", ccy);
        body.put("spread", spreadInfo);
        body.put("figures", figures);
        body.put("tables", tables);

        JsonNode bodyNode = sorted(json.valueToTree(body));
        String packageSha = sha256(write(bodyNode));
        // Staleness key: figure values + units (stalenessRelevant only) and table cells; no ids,
        // timestamps, pointers or routing workflow status.
        ArrayNode fig = JsonNodeFactory.instance.arrayNode();
        for (Map<String, Object> f : figures) {
            if (Boolean.TRUE.equals(f.get("stalenessRelevant"))) {
                ObjectNode o = fig.addObject();
                o.put("key", (String) f.get("key"));
                o.set("value", (JsonNode) f.get("value"));
                o.put("unit", (String) f.get("unit"));
            }
        }
        ObjectNode figKey = JsonNodeFactory.instance.objectNode();
        figKey.set("figures", fig);
        ArrayNode tCells = figKey.putArray("tables");
        for (String t : List.of("facilities", "collateral", "covenants")) {
            for (Map<String, Object> r : (List<Map<String, Object>>) tables.get(t)) {
                ObjectNode c = ((ObjectNode) json.valueToTree(r.get("cells"))).deepCopy();
                c.remove("createdAt");
                c.put("_table", t);
                tCells.add(c);
            }
        }
        String figuresSha = sha256(write(sorted(figKey)));
        String text = renderText(ref, env, figures, spread, facilities, collateral, covenantRows, prior, decision, ccy);
        List<FigureSection> sections = figureSections(body, figures, facilities, collateral, covenantRows, prior,
                spread, ccy);
        return new FiguresPackage(body, bodyNode, packageSha, figuresSha, text, sha256(text), sections);
    }

    // ------------------------------------------------------------------ text (what AI CAM reads)

    private String renderText(String ref, JsonNode env, List<Map<String, Object>> figures, JsonNode spread,
                              List<Map<String, Object>> facilities, List<Map<String, Object>> collateral,
                              List<Map<String, Object>> covenantRows, List<Map<String, Object>> prior,
                              JsonNode decision, String ccy) {
        Map<String, Map<String, Object>> byKey = new LinkedHashMap<>();
        figures.forEach(f -> byKey.put((String) f.get("key"), f));
        StringBuilder sb = new StringBuilder();
        sb.append("CPS figures of record for ").append(ref).append(" (")
                .append(env.path("counterpartyName").asText("")).append(").\n");
        sb.append("Quote these figures exactly as written. They are the bank's figures of record from CPS: do not "
                + "recompute them, restate them in another unit, or add figures of your own.\n");
        JsonNode periods = env.path("periodFinancials");
        String periodLabel = periods.size() > 0 ? periods.get(0).path("label").asText("") : "";
        sb.append("Financial summary from the confirmed spread (version ").append(spread.path("versionNo").asText())
                .append(", confirmed by ").append(spread.path("confirmedBy").asText("")).append(")")
                .append(periodLabel.isBlank() ? "" : ", period " + periodLabel)
                .append(", currency ").append(ccy).append(".\n");
        for (Map<String, Object> f : figures) {
            if ("financials".equals(f.get("group"))) {
                sb.append(f.get("label")).append(' ').append(f.get("display")).append(".\n");
            }
        }
        sb.append("Ratios from the confirmed spread.\n");
        for (Map<String, Object> f : figures) {
            if ("ratios".equals(f.get("group"))) {
                sb.append(f.get("label")).append(' ').append(f.get("display")).append(".\n");
            }
        }
        boolean confirmed = "yes".equals(disp(byKey, "rating.confirmed"));
        if (confirmed) {
            sb.append("Rating of record: final grade ").append(disp(byKey, "rating.finalGrade"))
                    .append(", model grade ").append(disp(byKey, "rating.modelGrade"))
                    .append("yes".equals(disp(byKey, "rating.overridden")) ? ", overridden" : "")
                    .append(", confirmed by ").append(disp(byKey, "rating.confirmedBy")).append(".\n");
        } else {
            sb.append("Proposed grade ").append(disp(byKey, "rating.finalGrade"))
                    .append(" (not yet confirmed), model grade ").append(disp(byKey, "rating.modelGrade"))
                    .append("yes".equals(disp(byKey, "rating.overridden")) ? ", overridden" : "").append(".\n");
        }
        if (byKey.containsKey("rating.pd")) sb.append("Probability of default ").append(disp(byKey, "rating.pd")).append(".\n");
        if (byKey.containsKey("rating.lgd")) sb.append("Loss given default ").append(disp(byKey, "rating.lgd")).append(".\n");
        if (byKey.containsKey("rating.ead")) sb.append("Exposure at default ").append(disp(byKey, "rating.ead")).append(".\n");
        if (byKey.containsKey("capital.rwa")) {
            sb.append("Capital projection for RAROC: exposure class ").append(disp(byKey, "capital.exposureClass"))
                    .append(", applied risk weight ").append(disp(byKey, "capital.appliedRiskWeight"))
                    .append(", RWA ").append(disp(byKey, "capital.rwa"))
                    .append(", capital required ").append(disp(byKey, "capital.capitalRequired"))
                    .append(", capital ratio ").append(disp(byKey, "capital.capitalRatio")).append(".\n");
        }
        if (byKey.containsKey("pricing.raroc")) {
            sb.append("Pricing (engine output): recommended rate ").append(disp(byKey, "pricing.recommendedRate"))
                    .append(", RAROC ").append(disp(byKey, "pricing.raroc"))
                    .append(", hurdle RAROC ").append(disp(byKey, "pricing.hurdleRaroc"))
                    .append("yes".equals(disp(byKey, "pricing.belowHurdle")) ? ", below the hurdle" : ", clears the hurdle")
                    .append(".\n");
        }
        sb.append("Proposed total exposure ").append(disp(byKey, "deal.totalProposedAmount"))
                .append(" over ").append(plain(byKey.get("deal.tenorMonths") == null ? null
                        : (JsonNode) byKey.get("deal.tenorMonths").get("value"))).append(" months.\n");
        for (Map<String, Object> f : facilities) {
            Map<String, Object> c = (Map<String, Object>) f.get("cells");
            sb.append("Facility ").append(cellText(c, "reference")).append(": ").append(cellText(c, "facilityType"))
                    .append(' ').append(display((JsonNode) c.get("amount"), "AMOUNT", cellText(c, "currency")))
                    .append(", tenor ").append(cellText(c, "tenorMonths")).append(" months, purpose ")
                    .append(cellText(c, "purpose")).append(".\n");
        }
        for (Map<String, Object> f : collateral) {
            Map<String, Object> c = (Map<String, Object>) f.get("cells");
            sb.append("Collateral ").append(cellText(c, "collateralType")).append(": market value ")
                    .append(display((JsonNode) c.get("marketValue"), "AMOUNT", ccy)).append(", haircut ")
                    .append(display((JsonNode) c.get("haircut"), "FRACTION", null)).append(", effective value ")
                    .append(display((JsonNode) c.get("effectiveValue"), "AMOUNT", ccy)).append(", perfection ")
                    .append(cellText(c, "perfectionStatus")).append(".\n");
        }
        if (!collateral.isEmpty() && byKey.containsKey("deal.totalCollateralCover")) {
            sb.append("Total effective collateral cover ").append(disp(byKey, "deal.totalCollateralCover")).append(".\n");
        }
        for (Map<String, Object> f : covenantRows) {
            Map<String, Object> c = (Map<String, Object>) f.get("cells");
            sb.append("Covenant ").append(cellText(c, "metric")).append(' ').append(cellText(c, "operator"))
                    .append(' ').append(cellText(c, "threshold")).append(", tested ")
                    .append(cellText(c, "testFrequency")).append(", severity ").append(cellText(c, "breachSeverity"))
                    .append("false".equals(cellText(c, "active")) ? ", inactive" : "").append(".\n");
        }
        if (decision != null) {
            sb.append("DoA routing: required authority ").append(decision.path("requiredAuthority").asText(""))
                    .append(", status ").append(decision.path("status").asText(""));
            if (decision.hasNonNull("outcome") && !decision.path("outcome").asText().isBlank()) {
                sb.append(", outcome ").append(decision.path("outcome").asText()).append(" by ")
                        .append(decision.path("decidedBy").asText(""));
            }
            sb.append(".\n");
            JsonNode conds = decision.path("conditions");
            if (conds.isArray()) for (JsonNode c : conds) sb.append("Condition of record: ").append(c.isTextual() ? c.asText() : c.toString()).append(".\n");
            JsonNode devs = decision.path("deviations");
            if (devs.isArray()) for (JsonNode d : devs) sb.append("Deviation of record: ").append(d.isTextual() ? d.asText() : d.toString()).append(".\n");
        }
        if ("yes".equals(disp(byKey, "rating.overridden"))) {
            sb.append("The rating of record is an override of the model grade.\n");
        }
        for (Map<String, Object> p : prior) {
            JsonNode v = (JsonNode) p.get("values");
            sb.append("Prior period ").append(p.get("label")).append(": Revenue ")
                    .append(display(v.get("REVENUE"), "AMOUNT", ccy)).append("; EBITDA ")
                    .append(display(v.get("EBITDA"), "AMOUNT", ccy)).append("; Total debt ")
                    .append(display(v.get("TOTAL_DEBT"), "AMOUNT", ccy)).append("; PAT ")
                    .append(display(v.get("PAT"), "AMOUNT", ccy)).append(".\n");
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ figure sections

    private List<FigureSection> figureSections(Map<String, Object> body, List<Map<String, Object>> figures,
                                               List<Map<String, Object>> facilities,
                                               List<Map<String, Object>> collateral,
                                               List<Map<String, Object>> covenantRows,
                                               List<Map<String, Object>> prior, JsonNode spread, String ccy) {
        String sv = spread.path("versionNo").asText();
        List<FigureSection> out = new ArrayList<>();
        out.add(section("cps.key_facts", "Credit request — key facts (CPS figures of record)", "p1_glcms_facts", 0,
                null, rows(figures, Set.of("deal.totalProposedAmount", "deal.tenorMonths", "deal.totalCollateralCover",
                        "rating.finalGrade", "pricing.raroc", "pricing.hurdleRaroc", "pricing.belowHurdle")),
                null, sv, "origination-service and risk-service", body));
        out.add(section("cps.facilities", "Facilities proposed", "p1_group_credit_appetite", 0, null, List.of(),
                tableRows(facilities, true), sv, "origination-service", body));
        out.add(section("cps.pricing", "Pricing and RAROC", "p1_relationship_economics", 0, null,
                rows(figures, prefix(figures, "pricing.")), null, sv, "risk-service", body));
        List<Map<String, Object>> priorTable = new ArrayList<>();
        for (Map<String, Object> p : prior) {
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("pointer", p.get("pointer"));
            r.put("endpoint", p.get("endpoint"));
            Map<String, Object> cells = new LinkedHashMap<>();
            cells.put("label", JsonNodeFactory.instance.textNode((String) p.get("label")));
            ((JsonNode) p.get("values")).fields().forEachRemaining(e -> cells.put(e.getKey(), e.getValue()));
            r.put("cells", cells);
            priorTable.add(r);
        }
        List<String> finKeys = new ArrayList<>(prefix(figures, "fin."));
        finKeys.addAll(prefix(figures, "ratio."));
        out.add(section("cps.financials", "Financial summary", "p1_financials_at_a_glance", 0, null,
                rows(figures, finKeys), priorTable.isEmpty() ? null : priorTable, sv, "origination-service", body));
        out.add(section("cps.rating", "Risk rating of record", "p2_risk_rating", 0, null,
                rows(figures, prefix(figures, "rating.")), null, sv, "risk-service", body));
        out.add(section("cps.capital", "Capital projection", null, 991, CPS_PART,
                rows(figures, prefix(figures, "capital.")), null, sv, "risk-service", body));
        out.add(section("cps.collateral", "Collateral and security", null, 992, CPS_PART,
                rows(figures, Set.of("deal.totalCollateralCover")), tableRows(collateral, false), sv,
                "origination-service", body));
        out.add(section("cps.covenants", "Covenants", null, 993, CPS_PART, List.of(), tableRows(covenantRows, false),
                sv, "decision-service", body));
        out.add(section("cps.routing", "DoA routing and decision", null, 994, CPS_PART,
                rows(figures, prefix(figures, "routing.")), null, sv, "decision-service", body));
        return out;
    }

    private FigureSection section(String key, String title, String replaces, int order, String part,
                                  List<FigureRow> rows, List<Map<String, Object>> table, String spreadVersion,
                                  String services, Map<String, Object> body) {
        StringBuilder md = new StringBuilder();
        md.append("### ").append(title).append("\n\n");
        md.append("_Quoted verbatim from ").append(services).append("; confirmed spread v").append(spreadVersion)
                .append(". Rendered by CPS — no model wrote any figure in this section._\n\n");
        if (!rows.isEmpty()) {
            md.append("| Item | Value | Source |\n|---|---|---|\n");
            for (FigureRow r : rows) {
                md.append("| ").append(r.label()).append(" | ").append(r.display()).append(" | `")
                        .append(r.endpoint()).append(r.pointer()).append('`')
                        .append(r.asOf() == null ? "" : " · as of " + r.asOf()).append(" |\n");
            }
            md.append('\n');
        }
        if (table != null && !table.isEmpty()) {
            List<String> cols = new ArrayList<>(((Map<String, Object>) table.get(0).get("cells")).keySet());
            md.append("| ").append(String.join(" | ", cols)).append(" | Source |\n|");
            md.append("---|".repeat(cols.size() + 1)).append('\n');
            for (Map<String, Object> r : table) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                md.append("| ");
                for (String col : cols) md.append(cellText(c, col)).append(" | ");
                md.append('`').append(r.get("endpoint")).append(r.get("pointer")).append("` |\n");
            }
            md.append('\n');
        }
        return new FigureSection(key, title, replaces, order, part, rows, table, md.toString());
    }

    private List<Map<String, Object>> tableRows(List<Map<String, Object>> rows, boolean withSublimits) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> r : rows) {
            Map<String, Object> o = new LinkedHashMap<>();
            o.put("pointer", r.get("pointer"));
            o.put("endpoint", r.get("endpoint"));
            o.put("cells", r.get("cells"));
            out.add(o);
            if (withSublimits && r.get("sublimits") instanceof List<?> subs) {
                for (Object s : subs) {
                    Map<String, Object> sm = (Map<String, Object>) s;
                    Map<String, Object> so = new LinkedHashMap<>();
                    so.put("pointer", sm.get("pointer"));
                    so.put("endpoint", r.get("endpoint"));
                    Map<String, Object> cells = new LinkedHashMap<>();
                    for (String col : ((Map<String, Object>) r.get("cells")).keySet()) {
                        Object v = ((Map<String, Object>) sm.get("cells")).get(col);
                        cells.put(col, v == null ? JsonNodeFactory.instance.nullNode() : v);
                    }
                    cells.put("reference", JsonNodeFactory.instance.textNode("sublimit "
                            + cellText((Map<String, Object>) sm.get("cells"), "code")));
                    so.put("cells", cells);
                    out.add(so);
                }
            }
        }
        return out;
    }

    private List<FigureRow> rows(List<Map<String, Object>> figures, java.util.Collection<String> keys) {
        List<FigureRow> out = new ArrayList<>();
        for (Map<String, Object> f : figures) {
            if (keys.contains(f.get("key"))) {
                out.add(new FigureRow((String) f.get("key"), (String) f.get("label"), (String) f.get("display"),
                        (JsonNode) f.get("value"), (String) f.get("unit"), (String) f.get("endpoint"),
                        (String) f.get("pointer"), (String) f.get("asOf")));
            }
        }
        return out;
    }

    private static List<String> prefix(List<Map<String, Object>> figures, String p) {
        List<String> out = new ArrayList<>();
        for (Map<String, Object> f : figures) if (((String) f.get("key")).startsWith(p)) out.add((String) f.get("key"));
        return out;
    }

    // ------------------------------------------------------------------ helpers

    private void addFig(List<Map<String, Object>> figures, String key, String group, String label, JsonNode value,
                        String unit, String ccy, String endpoint, String pointer, String asOf, boolean stale) {
        if (value == null || value.isNull() || value.isMissingNode()) return;
        if (value.isArray() && value.isEmpty()) return;
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("key", key);
        f.put("group", group);
        f.put("label", label);
        f.put("value", value.deepCopy());
        f.put("unit", unit);
        if ("AMOUNT".equals(unit)) f.put("currency", ccy);
        f.put("display", display(value, unit, ccy));
        f.put("endpoint", endpoint);
        f.put("pointer", pointer);
        f.put("asOf", asOf);
        f.put("stalenessRelevant", stale);
        figures.add(f);
    }

    static String finUnit(String k) {
        if (AMOUNT_KEYS.contains(k)) return "AMOUNT";
        if (k.endsWith("_DAYS")) return "DAYS";
        return "NUMBER";
    }

    /**
     * The declared unit of each STANDARD ratio ({@link StandardRatios#KEYS}, origination's ratio engine) — the
     * only ratio codes whose unit CPS itself defines. FRACTION reads "0.2 (20%)"; MULTIPLE reads "2.04x".
     * Exactly the standard keys: the static check below fails this class's load the moment StandardRatios gains
     * or loses a key without this table following, so a new standard ratio can never silently fall to NUMBER.
     */
    static final Map<String, String> STANDARD_RATIO_UNITS = Map.ofEntries(
            Map.entry("EBITDA_MARGIN", "FRACTION"), Map.entry("NET_MARGIN", "FRACTION"),
            Map.entry("GROSS_LEVERAGE", "MULTIPLE"), Map.entry("NET_LEVERAGE", "MULTIPLE"),
            Map.entry("INTEREST_COVERAGE", "MULTIPLE"), Map.entry("DSCR", "MULTIPLE"),
            Map.entry("CURRENT_RATIO", "MULTIPLE"), Map.entry("GEARING", "MULTIPLE"),
            Map.entry("RETURN_ON_EQUITY", "FRACTION"), Map.entry("CFO_DSCR", "MULTIPLE"),
            Map.entry("CFO_TO_DEBT", "FRACTION"), Map.entry("CASH_CONVERSION", "FRACTION"),
            Map.entry("FCF_TO_DEBT", "FRACTION"));

    static {
        if (!STANDARD_RATIO_UNITS.keySet().equals(Set.copyOf(StandardRatios.KEYS))) {
            throw new IllegalStateException("FiguresPackageService.STANDARD_RATIO_UNITS "
                    + new TreeSet<>(STANDARD_RATIO_UNITS.keySet()) + " must name exactly StandardRatios.KEYS "
                    + new TreeSet<>(StandardRatios.KEYS));
        }
    }

    /**
     * A ratio's unit: the declared unit of a standard ratio, else NUMBER (a plain number, no unit). An authored
     * FINANCIAL_TEMPLATE ratio carries only key / label / formula — "Stock cover (months)", "Asset turnover (x)",
     * "Debtor days" — so its unit is NOT known here and is never inferred from the code's prefix or suffix: the
     * old default quoted every such ratio to the memo drafter as a multiple ("6.08x" for a months figure).
     */
    static String ratioUnit(String k) {
        return STANDARD_RATIO_UNITS.getOrDefault(k, "NUMBER");
    }

    private static String label(String k) {
        String l = LABELS.get(k);
        if (l != null) return l;
        String s = k.toLowerCase(Locale.ROOT).replace('_', ' ');
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    private static List<String> ordered(JsonNode obj, List<String> order) {
        List<String> out = new ArrayList<>();
        if (obj == null || !obj.isObject()) return out;
        for (String k : order) if (obj.hasNonNull(k)) out.add(k);
        TreeSet<String> rest = new TreeSet<>();
        obj.fieldNames().forEachRemaining(k -> { if (!order.contains(k) && obj.hasNonNull(k)) rest.add(k); });
        out.addAll(rest);
        return out;
    }

    /** The exact-decimal display rule: the verbatim JSON number, never rounded, with its unit. */
    public static String display(JsonNode v, String unit, String ccy) {
        if (v == null || v.isNull() || v.isMissingNode()) return "n/a";
        switch (unit) {
            case "AMOUNT": {
                BigDecimal bd = dec(v);
                if (bd == null) return v.asText();
                DecimalFormat df = new DecimalFormat("#,##0", DecimalFormatSymbols.getInstance(Locale.UK));
                df.setMaximumFractionDigits(340);
                df.setRoundingMode(RoundingMode.UNNECESSARY);
                return (ccy == null || ccy.isBlank() ? "" : ccy + " ") + df.format(bd);
            }
            case "FRACTION": {
                BigDecimal bd = dec(v);
                if (bd == null) return v.asText();
                return bd.toPlainString() + " (" + bd.movePointRight(2).stripTrailingZeros().toPlainString() + "%)";
            }
            case "MULTIPLE": {
                BigDecimal bd = dec(v);
                return bd == null ? v.asText() : bd.toPlainString() + "x";
            }
            case "MONTHS": {
                BigDecimal bd = dec(v);
                return (bd == null ? v.asText() : bd.toPlainString()) + " months";
            }
            case "DAYS": {
                BigDecimal bd = dec(v);
                return (bd == null ? v.asText() : bd.toPlainString()) + " days";
            }
            case "NUMBER": {
                BigDecimal bd = dec(v);
                return bd == null ? v.asText() : bd.toPlainString();
            }
            case "BOOL":
                return v.asBoolean() ? "yes" : "no";
            default:
                if (v.isArray()) {
                    List<String> parts = new ArrayList<>();
                    v.forEach(x -> parts.add(x.isTextual() ? x.asText() : x.toString()));
                    return String.join("; ", parts);
                }
                return v.isTextual() ? v.asText() : v.toString();
        }
    }

    private static BigDecimal dec(JsonNode v) {
        if (v == null || !v.isNumber()) {
            if (v != null && v.isTextual()) {
                try { return new BigDecimal(v.asText()).stripTrailingZeros(); } catch (Exception e) { return null; }
            }
            return null;
        }
        BigDecimal bd = new BigDecimal(v.asText()).stripTrailingZeros();
        return bd.scale() < 0 ? bd.setScale(0) : bd;
    }

    private static String plain(JsonNode v) {
        BigDecimal bd = dec(v);
        return bd == null ? (v == null ? "" : v.asText()) : bd.toPlainString();
    }

    private static String disp(Map<String, Map<String, Object>> byKey, String key) {
        Map<String, Object> f = byKey.get(key);
        return f == null ? "n/a" : (String) f.get("display");
    }

    private static Map<String, Object> cells(JsonNode src, String... keys) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String k : keys) {
            JsonNode v = src.get(k);
            out.put(k, v == null ? JsonNodeFactory.instance.nullNode() : v.deepCopy());
        }
        return out;
    }

    private static String cellText(Map<String, Object> cells, String k) {
        Object v = cells.get(k);
        if (v instanceof JsonNode n) {
            if (n.isNull() || n.isMissingNode()) return "";
            if (n.isNumber()) return plain(n);
            return n.isTextual() ? n.asText() : n.toString();
        }
        return v == null ? "" : String.valueOf(v);
    }

    private static String text(JsonNode n) {
        return n == null || n.isNull() || n.isMissingNode() ? null : n.asText();
    }

    /** Recursively sorts object fields so the canonical bytes never depend on upstream field order. */
    static JsonNode sorted(JsonNode n) {
        if (n.isObject()) {
            TreeMap<String, JsonNode> m = new TreeMap<>();
            Iterator<Map.Entry<String, JsonNode>> it = n.fields();
            while (it.hasNext()) {
                Map.Entry<String, JsonNode> e = it.next();
                m.put(e.getKey(), sorted(e.getValue()));
            }
            ObjectNode o = JsonNodeFactory.instance.objectNode();
            m.forEach(o::set);
            return o;
        }
        if (n.isArray()) {
            ArrayNode a = JsonNodeFactory.instance.arrayNode();
            n.forEach(x -> a.add(sorted(x)));
            return a;
        }
        return n;
    }

    String write(JsonNode n) {
        try {
            return json.writeValueAsString(n);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    public static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
