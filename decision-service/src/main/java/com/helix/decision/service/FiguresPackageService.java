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
    /** Theme A5's extra reads (renewal source, RAROC tracking); absent in a slice without the client. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.client.MemoSourcesClient sources;
    /** U1 lane b: the renewal pack's reads (assessment of record, prior conditions, projection validation). */
    @org.springframework.beans.factory.annotation.Autowired
    private RenewalPackReads renewalReads;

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

    /**
     * Theme A5's renewal / projection sources, each read fail-soft: a source that cannot be read is a stated note
     * on its section ("not stated: ..."), never a 0 and never a failure of the whole package.
     */
    record Extras(String renewedFrom, JsonNode renewedEnvelope, String renewalNote, JsonNode raroc,
                  String rarocNote, String counterpartyRef, JsonNode conduct, String conductNote,
                  RenewalPackReads.Renewal renewal) {
        static Extras none() {
            String note = "the renewal source could not be read here";
            return new Extras(null, null, note, null,
                    "portfolio-service's RAROC tracking could not be read here", null, null,
                    "portfolio-service's account-conduct read could not be read here",
                    new RenewalPackReads.Renewal(null, note, null));
        }
    }

    static final String NOT_COPIED_NOTE =
            "this deal is not copied from a prior proposal in CPS, so CPS holds no renewed limits for it";

    /**
     * U1 lane b: the renewal pack's three reads, each quoted verbatim or NOT_STATED with the reason. The prior deal
     * is the renewal source {@link #extras} already checked ({@code copiedFromReference}, and only when it is the same
     * counterparty's deal); no source is "not a renewal", a structure read that failed is that failure, never "not a
     * renewal", and another counterparty's source is "not a renewal of this counterparty" for both sections that read
     * the prior deal (its conditions and the validation of its projection).
     */
    record RenewalPack(RenewalPackReads.Quoted assessment, RenewalPackReads.Prior prior,
                       RenewalPackReads.Quoted projectionValidation) {
    }

    private RenewalPack renewalPack(String ref, Extras extras) {
        return new RenewalPack(renewalReads.assessment(ref), renewalReads.priorConditions(extras.renewal()),
                renewalReads.projectionValidation(ref, extras.renewal()));
    }

    private Extras extras(String ref, JsonNode env) {
        if (sources == null) return Extras.none();
        String renewedFrom = null;
        JsonNode srcEnv = null;
        String renewalNote = null;
        RenewalPackReads.Renewal renewal;
        try {
            JsonNode st = sources.structure(ref);
            JsonNode copied = st == null ? null : st.path("structure").get("copiedFromReference");
            String copiedFrom = copied == null || copied.isNull() || copied.asText().isBlank() ? null : copied.asText();
            // U1 integration B1: a copy-from source is the renewed proposal only when it is the same counterparty's
            // deal; another obligor's limits, conditions and projections are never quoted as this deal's.
            renewal = renewalReads.renewalOf(ref, copiedFrom);
            if (copiedFrom == null) {
                renewalNote = NOT_COPIED_NOTE;
            } else if (renewal.priorReference() == null) {
                renewalNote = renewal.reason();
            } else {
                renewedFrom = renewal.priorReference();
            }
        } catch (ApiException e) {
            renewalNote = "the deal structure could not be read: " + e.getMessage();
            renewal = new RenewalPackReads.Renewal(null, renewalNote, null);
        }
        if (renewedFrom != null) {
            try {
                srcEnv = sources.envelope(renewedFrom);
                if (srcEnv == null) renewalNote = "origination holds no envelope for the renewed proposal " + renewedFrom;
            } catch (ApiException e) {
                renewalNote = "the envelope of the renewed proposal " + renewedFrom + " could not be read: "
                        + e.getMessage();
            }
        }
        JsonNode raroc = null;
        String rarocNote = null;
        try {
            raroc = sources.rarocTracking(ref);
            if (raroc == null || !raroc.isArray() || raroc.isEmpty()) {
                raroc = null;
                rarocNote = "portfolio-service records no projected-vs-actual RAROC tracking for this deal (it is "
                        + "not booked, or no snapshot was taken)";
            }
        } catch (ApiException e) {
            rarocNote = "portfolio-service's RAROC tracking could not be read: " + e.getMessage();
        }
        // Theme A5 / roadmap D2: the obligor's account conduct from the core-banking feed, quoted verbatim; nothing
        // delivered (or unreadable) is a stated note, never zeros.
        // The envelope names no counterparty reference; the application row does (origination's own record).
        String cpRef = null;
        JsonNode conduct = null;
        String conductNote = null;
        try {
            JsonNode app = sources.application(ref);
            JsonNode c = app == null ? null : app.get("counterpartyRef");
            cpRef = c == null || c.isNull() || c.asText().isBlank() ? null : c.asText();
        } catch (ApiException e) {
            conductNote = "the application could not be read to name its counterparty: " + e.getMessage();
        }
        if (conductNote == null && cpRef == null) {
            conductNote = "the deal names no counterparty, so no account conduct can be read for it";
        } else if (conductNote == null) {
            try {
                conduct = sources.accountConduct(cpRef);
                if (conduct == null || !conduct.path("stated").asBoolean(false)) {
                    conductNote = conduct != null && conduct.hasNonNull("notStated") ? conduct.get("notStated").asText()
                            : "portfolio-service holds no account conduct for " + cpRef;
                    conduct = null;
                }
            } catch (ApiException e) {
                conductNote = "portfolio-service's account conduct could not be read: " + e.getMessage();
            }
        }
        return new Extras(renewedFrom, srcEnv, renewalNote, raroc, rarocNote, cpRef, conduct, conductNote, renewal);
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
        Extras ex = extras(ref, env);
        return build(ref, env, risk, latestSpread, local.covenants(), local.decision(), ex, renewalPack(ref, ex));
    }

    // ------------------------------------------------------------------ build

    private FiguresPackage build(String ref, JsonNode env, JsonNode risk, JsonNode spread, JsonNode cov,
                                 JsonNode decision, Extras extras, RenewalPack rp) {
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
        // Roadmap D1: present only when the bank's own rating system is of record (EXTERNAL_OF_RECORD) — the flag
        // (EXTERNAL / EXTERNAL_OVERRIDE / FALLBACK_INTERNAL), the system's grade verbatim, and who authorised an
        // override / fallback with its reason code. Helix's own rating rows carry none of these, so a memo in
        // INTERNAL_OF_RECORD is unchanged.
        addFig(figures, "rating.ofRecordFlag", "rating", "Rating of record", rating.get("ratingOfRecordFlag"), "TEXT", null, riskEp, "/rating/ratingOfRecordFlag", ratingAsOf, true);
        addFig(figures, "rating.systemCode", "rating", "Rating system of record", sb.get("systemCode"), "TEXT", null, riskEp, "/rating/scoreBreakdown/systemCode", ratingAsOf, true);
        addFig(figures, "rating.systemGrade", "rating", "Rating system's own grade", sb.get("systemGrade"), "TEXT", null, riskEp, "/rating/scoreBreakdown/systemGrade", ratingAsOf, true);
        addFig(figures, "rating.authorisationReasonCode", "rating", "Override / fallback reason", sb.path("authorisation").get("reasonCode"), "TEXT", null, riskEp, "/rating/scoreBreakdown/authorisation/reasonCode", ratingAsOf, true);
        addFig(figures, "rating.authorisedBy", "rating", "Override / fallback authorised by", sb.path("authorisation").get("decidedBy"), "TEXT", null, riskEp, "/rating/scoreBreakdown/authorisation/decidedBy", ratingAsOf, true);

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
            // Theme A5: existing vs proposed vs aggregate, as the decision of record formed them at routing
            // (main-line facilities at their current amounts, the obligor's other live decisions, in the DoA
            // matrix currency at limit-service's governed FX). Absent on a legacy decision with no basis.
            JsonNode rb = decision.path("routingBasis");
            String rbCcy = rb.path("currency").asText(ccy);
            addFig(figures, "limits.dealExposure", "limits", "This deal's exposure (proposed)", rb.get("dealExposure"),
                    "AMOUNT", rbCcy, decEp, "/routingBasis/dealExposure", decAsOf, true);
            addFig(figures, "limits.otherLiveExposure", "limits", "Obligor's other live exposure (existing)",
                    rb.path("obligorAggregate").get("otherLiveExposure"), "AMOUNT", rbCcy, decEp,
                    "/routingBasis/obligorAggregate/otherLiveExposure", decAsOf, true);
            addFig(figures, "limits.routedExposure", "limits", "Aggregate exposure routed for authority",
                    decision.get("routedExposure"), "AMOUNT", rbCcy, decEp, "/routedExposure", decAsOf, true);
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
        // ---- Theme A5: renewal and projection tables (cells copied verbatim) ----
        List<Map<String, Object>> obligorExposures = new ArrayList<>();
        if (decision != null) {
            JsonNode members = decision.path("routingBasis").path("obligorAggregate").path("members");
            for (int i = 0; i < members.size(); i++) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/routingBasis/obligorAggregate/members/" + i);
                row.put("endpoint", decEp);
                row.put("cells", cells(members.get(i), "applicationReference", "exposure", "decisionStatus", "outcome"));
                obligorExposures.add(row);
            }
        }
        List<Map<String, Object>> renewedFacilities = new ArrayList<>();
        if (extras.renewedEnvelope() != null) {
            String srcEp = "/origination/api/applications/" + extras.renewedFrom() + "/envelope";
            JsonNode sf = extras.renewedEnvelope().path("facilities");
            for (int i = 0; i < sf.size(); i++) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/facilities/" + i);
                row.put("endpoint", srcEp);
                row.put("cells", cells(sf.get(i), "reference", "facilityType", "amount", "currency", "tenorMonths"));
                renewedFacilities.add(row);
            }
        }
        List<Map<String, Object>> spreadHistory = new ArrayList<>();
        for (int i = 0; i < periods.size(); i++) {
            JsonNode p = periods.get(i);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("pointer", "/periodFinancials/" + i);
            row.put("endpoint", envEp);
            Map<String, Object> c = new LinkedHashMap<>();
            c.put("label", p.path("label").deepCopy());
            JsonNode vals = p.path("values");
            for (String k : List.of("REVENUE", "EBITDA", "TOTAL_DEBT", "PAT", "CFO")) {
                if (vals.hasNonNull(k)) c.put(k, vals.get(k).deepCopy());
            }
            row.put("cells", c);
            spreadHistory.add(row);
        }
        List<Map<String, Object>> rarocRows = new ArrayList<>();
        if (extras.raroc() != null) {
            String rEp = "/portfolio" + com.helix.decision.client.MemoSourcesClient.RAROC_PATH.replace("{r}", ref);
            for (int i = 0; i < extras.raroc().size(); i++) {
                JsonNode r = extras.raroc().get(i);
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/" + i);
                row.put("endpoint", rEp);
                // An ORIGINATION row is the projection: it carries no actual, so its actual fields are left out
                // rather than shown as the 0 the row stores before any actual is computed.
                row.put("cells", r.path("origination").asBoolean(false)
                        ? cells(r, "periodLabel", "origination", "projectedRaroc")
                        : cells(r, "periodLabel", "origination", "projectedRaroc", "actualRaroc", "variance"));
                rarocRows.add(row);
            }
        }
        Map<String, Object> tables = new LinkedHashMap<>();
        tables.put("facilities", facilities);
        tables.put("collateral", collateral);
        tables.put("covenants", covenantRows);
        tables.put("priorPeriods", prior);
        tables.put("obligorExposures", obligorExposures);
        tables.put("renewedFacilities", renewedFacilities);
        tables.put("spreadHistory", spreadHistory);
        tables.put("rarocTracking", rarocRows);
        // Roadmap D2: each account's latest-period conduct values from the core-banking feed, cells verbatim.
        List<Map<String, Object>> conductRows = new ArrayList<>();
        if (extras.conduct() != null) {
            String cEp = "/portfolio" + com.helix.decision.client.MemoSourcesClient.CONDUCT_PATH
                    .replace("{r}", extras.counterpartyRef());
            JsonNode latest = extras.conduct().path("latest");
            for (int i = 0; i < latest.size(); i++) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/latest/" + i);
                row.put("endpoint", cEp);
                row.put("cells", cells(latest.get(i), "label", "code", "accountRef", "periodStart", "periodEnd",
                        "value", "codeValue", "unit", "currency"));
                conductRows.add(row);
            }
        }
        // U1 lane b: the renewal pack's tables (cells copied verbatim; a prior-condition row adds the pack's status).
        List<Map<String, Object>> assessmentFacts = new ArrayList<>();
        List<Map<String, Object>> assessmentLines = new ArrayList<>();
        if (rp.assessment().stated()) {
            JsonNode a = rp.assessment().body();
            for (String k : CaseViewService.ASSESSMENT_FACTS) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/" + k);
                row.put("endpoint", rp.assessment().endpoint());
                Map<String, Object> c = new LinkedHashMap<>();
                c.put("fact", JsonNodeFactory.instance.textNode(k));
                c.put("value", a.has(k) ? a.get(k).deepCopy() : JsonNodeFactory.instance.nullNode());
                row.put("cells", c);
                assessmentFacts.add(row);
            }
            JsonNode lines = a.path("result").path("facilities");
            for (int i = 0; i < lines.size(); i++) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/result/facilities/" + i);
                row.put("endpoint", rp.assessment().endpoint());
                row.put("cells", cells(lines.get(i), "facilityRef", "facilityType", "method", "status",
                        "requestedAmount", "assessedLimit", "variance", "currency"));
                assessmentLines.add(row);
            }
        }
        List<Map<String, Object>> priorConditionRows = new ArrayList<>(rp.prior().rows());
        List<Map<String, Object>> validationLines = new ArrayList<>();
        if (rp.projectionValidation().stated()) {
            JsonNode lines = rp.projectionValidation().body().path("lines");
            for (int i = 0; i < lines.size(); i++) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("pointer", "/lines/" + i);
                row.put("endpoint", rp.projectionValidation().endpoint());
                row.put("cells", cells(lines.get(i), "line", "period", "projected", "actual", "variance",
                        "variancePct", "tolerancePct", "withinTolerance", "status", "reason"));
                validationLines.add(row);
            }
        }
        tables.put("assessmentFacts", assessmentFacts);
        tables.put("assessmentFacilities", assessmentLines);
        tables.put("priorConditions", priorConditionRows);
        tables.put("projectionValidationLines", validationLines);
        tables.put("accountConduct", conductRows);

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
        // Theme A5: what CPS does NOT hold, stated, so a drafter and a reader never take an absence for a zero.
        Map<String, Object> notStated = new LinkedHashMap<>();
        if (decision == null || decision.path("routingBasis").isMissingNode() || decision.path("routingBasis").isNull()) {
            notStated.put("limits", "the deal is not routed, so CPS has not formed the obligor aggregate "
                    + "(existing and aggregate exposure)");
        }
        if (extras.renewalNote() != null) notStated.put("renewal", extras.renewalNote());
        if (extras.rarocNote() != null) notStated.put("actualRaroc", extras.rarocNote());
        if (extras.conductNote() != null) notStated.put("accountConduct", extras.conductNote());
        if (!rp.assessment().stated()) notStated.put("assessment", rp.assessment().reason());
        if (!rp.prior().stated()) notStated.put("priorConditions", rp.prior().reason());
        if (!rp.projectionValidation().stated()) notStated.put("projectionValidation", rp.projectionValidation().reason());
        body.put("renewedFrom", extras.renewedFrom());
        // U1 lane b: the projection-validation read's own verdict, verbatim (null when not stated).
        body.put("projectionValidation", rp.projectionValidation().stated() ? rp.projectionValidation().body() : null);
        body.put("notStated", notStated);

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
        String text = renderText(ref, env, figures, spread, facilities, collateral, covenantRows, prior, decision, ccy)
                + renewalText(figures, obligorExposures, renewedFacilities, rarocRows, extras, notStated, ccy)
                + conductText(conductRows, notStated)
                + renewalPackText(rp, assessmentLines, priorConditionRows, validationLines, notStated);
        List<FigureSection> sections = figureSections(body, figures, facilities, collateral, covenantRows, prior,
                spread, ccy);
        sections.addAll(themeASections(figures, obligorExposures, renewedFacilities, spreadHistory, rarocRows, extras,
                notStated, spread, ccy, body));
        sections.add(conductSection(conductRows, extras, notStated, spread, body));
        sections.addAll(renewalPackSections(rp, assessmentFacts, assessmentLines, priorConditionRows, validationLines,
                notStated, spread, body));
        return new FiguresPackage(body, bodyNode, packageSha, figuresSha, text, sha256(text), sections);
    }

    // ------------------------------------------------------------------ Theme A5: renewal content

    /** What AI CAM reads about limits, the renewed proposal and RAROC projected vs actual: value first, verbatim. */
    @SuppressWarnings("unchecked")
    private String renewalText(List<Map<String, Object>> figures, List<Map<String, Object>> obligorExposures,
                               List<Map<String, Object>> renewedFacilities, List<Map<String, Object>> rarocRows,
                               Extras extras, Map<String, Object> notStated, String ccy) {
        Map<String, Map<String, Object>> byKey = new LinkedHashMap<>();
        figures.forEach(f -> byKey.put((String) f.get("key"), f));
        StringBuilder sb = new StringBuilder();
        if (byKey.containsKey("limits.routedExposure")) {
            sb.append("Limits of record: this deal ").append(disp(byKey, "limits.dealExposure"))
                    .append("; the obligor's other live exposure ").append(disp(byKey, "limits.otherLiveExposure"))
                    .append(" (").append(obligorExposures.size()).append(" other live deal(s)); aggregate exposure ")
                    .append(disp(byKey, "limits.routedExposure")).append(".\n");
            for (Map<String, Object> r : obligorExposures) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                sb.append("Existing exposure ").append(cellText(c, "applicationReference")).append(": ")
                        .append(display((JsonNode) c.get("exposure"), "AMOUNT",
                                String.valueOf(byKey.get("limits.routedExposure").get("currency"))))
                        .append(", decision ").append(cellText(c, "decisionStatus"))
                        .append(cellText(c, "outcome").isBlank() ? "" : " " + cellText(c, "outcome")).append(".\n");
            }
        } else if (notStated.get("limits") != null) {
            sb.append("Existing and aggregate limits: not stated — ").append(notStated.get("limits")).append(".\n");
        }
        if (extras.renewedFrom() != null) {
            sb.append("This deal renews proposal ").append(extras.renewedFrom()).append(".\n");
            for (Map<String, Object> r : renewedFacilities) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                sb.append("Renewed facility ").append(cellText(c, "reference")).append(": ")
                        .append(cellText(c, "facilityType")).append(' ')
                        .append(display((JsonNode) c.get("amount"), "AMOUNT", cellText(c, "currency")))
                        .append(", tenor ").append(cellText(c, "tenorMonths")).append(" months.\n");
            }
        }
        for (Map<String, Object> r : rarocRows) {
            Map<String, Object> c = (Map<String, Object>) r.get("cells");
            sb.append("RAROC tracking ").append(cellText(c, "periodLabel")).append(": projected ")
                    .append(display((JsonNode) c.get("projectedRaroc"), "FRACTION", null));
            if (c.containsKey("actualRaroc")) {
                sb.append(", actual ").append(display((JsonNode) c.get("actualRaroc"), "FRACTION", null));
            }
            sb.append(".\n");
        }
        if (rarocRows.isEmpty() && notStated.get("actualRaroc") != null) {
            sb.append("Actual RAROC: not stated — ").append(notStated.get("actualRaroc")).append(".\n");
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ Theme A5 / roadmap D2: account conduct

    /** What AI CAM reads about account conduct: each account's latest-period value, verbatim, or the stated gap. */
    @SuppressWarnings("unchecked")
    private static String conductText(List<Map<String, Object>> conductRows, Map<String, Object> notStated) {
        StringBuilder sb = new StringBuilder();
        for (Map<String, Object> r : conductRows) {
            Map<String, Object> c = (Map<String, Object>) r.get("cells");
            String value = cellText(c, "codeValue").isBlank() ? cellText(c, "value") : cellText(c, "codeValue");
            sb.append("Account conduct ").append(cellText(c, "label")).append(" on account ")
                    .append(cellText(c, "accountRef")).append(" for ").append(cellText(c, "periodStart")).append("..")
                    .append(cellText(c, "periodEnd")).append(": ").append(value.isBlank() ? "not stated" : value)
                    .append(' ').append(cellText(c, "unit"))
                    .append(cellText(c, "currency").isBlank() ? "" : " " + cellText(c, "currency")).append(".\n");
        }
        if (conductRows.isEmpty() && notStated.get("accountConduct") != null) {
            sb.append("Account conduct: not stated — ").append(notStated.get("accountConduct")).append(".\n");
        }
        return sb.toString();
    }

    /**
     * cps.account_conduct — replaces the template's account-conduct section (which CPS used to skip, "waiting for
     * D2"): portfolio-service's core-banking conduct read, each account's latest-period value quoted verbatim with its
     * governed unit; "not stated" with the reason when the core-banking system has delivered nothing.
     */
    private FigureSection conductSection(List<Map<String, Object>> conductRows, Extras extras,
                                         Map<String, Object> notStated, JsonNode spread, Map<String, Object> body) {
        FigureSection base = section("cps.account_conduct", "Account conduct (core-banking)", "p2_account_conduct", 0,
                null, List.of(), conductRows.isEmpty() ? null : tableRows(conductRows, false),
                spread.path("versionNo").asText(), "portfolio-service (the core-banking account-conduct feed)", body);
        StringBuilder md = new StringBuilder(base.markdown());
        if (conductRows.isEmpty()) {
            md.append("_Not stated: ").append(notStated.getOrDefault("accountConduct",
                    "no account conduct was read")).append("._\n\n");
        } else {
            md.append("_Each account's latest delivered period; a metric the core-banking system did not deliver is"
                    + " absent, never 0. Units are the governed ACCOUNT_CONDUCT_METRIC definitions'._\n\n");
        }
        return new FigureSection(base.key(), base.title(), base.replacesModuleSection(), base.order(), base.part(),
                base.rows(), base.table(), md.toString());
    }

    // ------------------------------------------------------------------ U1 lane b: the renewal pack

    /** What AI CAM reads about the assessment of record, the prior deal's conditions and projection validation. */
    @SuppressWarnings("unchecked")
    private static String renewalPackText(RenewalPack rp, List<Map<String, Object>> assessmentLines,
                                          List<Map<String, Object>> priorRows,
                                          List<Map<String, Object>> validationLines, Map<String, Object> notStated) {
        StringBuilder sb = new StringBuilder();
        if (rp.assessment().stated()) {
            JsonNode a = rp.assessment().body();
            String accy = a.path("currency").asText("");
            sb.append("Facility assessment of record: version ").append(a.path("versionNo").asText())
                    .append(" under ").append(a.path("packCode").asText("")).append(" v")
                    .append(a.path("packVersion").asText()).append(", confirmed by ")
                    .append(a.path("confirmedBy").asText("")).append(", total assessed ")
                    .append(a.hasNonNull("totalAssessed") ? display(a.get("totalAssessed"), "AMOUNT", accy) : "not stated")
                    .append(" against total requested ")
                    .append(a.hasNonNull("totalRequested") ? display(a.get("totalRequested"), "AMOUNT", accy) : "not stated")
                    .append(".\n");
            for (Map<String, Object> r : assessmentLines) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                JsonNode lim = (JsonNode) c.get("assessedLimit");
                sb.append("Assessed limit ").append(cellText(c, "facilityRef")).append(" (")
                        .append(cellText(c, "method").isBlank() ? "no method" : cellText(c, "method")).append("): ")
                        .append(lim == null || lim.isNull() ? "not stated" : display(lim, "AMOUNT", cellText(c, "currency")))
                        .append(" against requested ")
                        .append(display((JsonNode) c.get("requestedAmount"), "AMOUNT", cellText(c, "currency")))
                        .append(", status ").append(cellText(c, "status")).append(".\n");
            }
        } else {
            sb.append("Facility assessment of record: not stated — ").append(notStated.get("assessment")).append(".\n");
        }
        if (rp.prior().stated()) {
            sb.append("Prior deal ").append(rp.prior().priorReference()).append(": ").append(priorRows.size())
                    .append(" condition(s), covenant(s) and CAD deviation(s) in decision-service's registers.\n");
            for (Map<String, Object> r : priorRows) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                sb.append("Prior ").append(cellText(c, "kind")).append(' ').append(cellText(c, "reference"))
                        .append(": ").append(cellText(c, "text")).append(" — ").append(cellText(c, "status"))
                        .append(" (register: ").append(cellText(c, "registerStatus").isBlank() ? "not stated"
                                : cellText(c, "registerStatus")).append(").\n");
            }
        } else {
            sb.append("Prior-deal conditions: not stated — ").append(notStated.get("priorConditions")).append(".\n");
        }
        if (rp.projectionValidation().stated()) {
            JsonNode v = rp.projectionValidation().body();
            sb.append("Projection validation: ").append(v.path("status").asText("not stated"))
                    .append(v.hasNonNull("reason") ? " — " + v.get("reason").asText() : "").append(".\n");
            for (Map<String, Object> r : validationLines) {
                Map<String, Object> c = (Map<String, Object>) r.get("cells");
                sb.append("Projection line ").append(cellText(c, "line")).append(' ').append(cellText(c, "period"))
                        .append(": projected ").append(orNotStated(c, "projected")).append(", actual ")
                        .append(orNotStated(c, "actual")).append(", variance ").append(orNotStated(c, "variance"))
                        .append(", variance as a fraction of projected ").append(fractionOrNotStated(c, "variancePct"))
                        .append(", tolerance as a fraction ").append(fractionOrNotStated(c, "tolerancePct"))
                        .append(", status ").append(orNotStated(c, "status")).append(".\n");
            }
        } else {
            sb.append("Projection validation: not stated — ").append(notStated.get("projectionValidation")).append(".\n");
        }
        return sb.toString();
    }

    private static String orNotStated(Map<String, Object> c, String k) {
        String t = cellText(c, k);
        return t.isBlank() ? "not stated" : t;
    }

    /**
     * A cell risk-service states as a FRACTION ({@code variancePct}, {@code tolerancePct}: 0.10 = ten per cent), shown
     * verbatim with its exact percentage beside it ({@link #display} FRACTION), so a fraction is never read as a
     * percent.
     */
    private static String fractionOrNotStated(Map<String, Object> c, String k) {
        Object v = c.get(k);
        if (!(v instanceof JsonNode n) || n.isNull() || n.isMissingNode()) return "not stated";
        return display(n, "FRACTION", null);
    }

    /** The unit note under the projection-validation lines (the table quotes the owner's fractions verbatim). */
    static final String FRACTION_NOTE = "variancePct and tolerancePct are quoted verbatim as risk-service states them: "
            + "variancePct a FRACTION of the projected figure, tolerancePct the policy's tolerance as a FRACTION; "
            + "neither is a percentage (fraction: 0.10 = 10%)";

    /**
     * cps.assessment (995), cps.prior_conditions (996) and cps.projection_validation (997): CPS-only sections, each
     * always present, each quoting its owner's read verbatim, or "Not stated" with the reason.
     */
    private List<FigureSection> renewalPackSections(RenewalPack rp, List<Map<String, Object>> assessmentFacts,
                                                    List<Map<String, Object>> assessmentLines,
                                                    List<Map<String, Object>> priorRows,
                                                    List<Map<String, Object>> validationLines,
                                                    Map<String, Object> notStated, JsonNode spread,
                                                    Map<String, Object> body) {
        String sv = spread.path("versionNo").asText();
        List<FigureSection> out = new ArrayList<>();
        FigureSection a = section("cps.assessment", "Facility assessment of record", null, 995, CPS_PART, List.of(),
                assessmentFacts.isEmpty() ? null : assessmentFacts, sv,
                "risk-service (the facility assessment of record)", body);
        StringBuilder md = new StringBuilder(a.markdown());
        if (!rp.assessment().stated()) {
            md.append("_Not stated: ").append(notStated.get("assessment")).append("._\n\n");
        } else {
            if (!assessmentLines.isEmpty()) {
                md.append("**Assessed limits by facility**\n\n").append(tableMarkdown(assessmentLines));
            }
            md.append("_The assessment is advisory to the credit decision; a facility with no method or a missing "
                    + "input carries no assessed limit (never 0)._\n\n");
        }
        out.add(new FigureSection(a.key(), a.title(), a.replacesModuleSection(), a.order(), a.part(), a.rows(),
                a.table(), md.toString()));

        FigureSection pc = section("cps.prior_conditions", "Prior deal's conditions, covenants and deviations", null,
                996, CPS_PART, List.of(), priorRows.isEmpty() ? null : priorRows, sv,
                "decision-service (the prior deal's condition, covenant-tracking and CAD registers)", body);
        StringBuilder md2 = new StringBuilder(pc.markdown());
        if (!rp.prior().stated()) {
            md2.append("_Not stated: ").append(notStated.get("priorConditions")).append("._\n\n");
        } else {
            md2.append("_Prior deal ").append(rp.prior().priorReference()).append(". Status reads each register's own "
                    + "state (registerStatus): MET, BREACHED, WAIVED or OPEN; any other state is NOT_STATED._\n\n");
            if (priorRows.isEmpty()) {
                md2.append("_The prior deal holds no conditions precedent, covenants or CAD deviations in "
                        + "decision-service's registers._\n\n");
            }
        }
        out.add(new FigureSection(pc.key(), pc.title(), pc.replacesModuleSection(), pc.order(), pc.part(), pc.rows(),
                pc.table(), md2.toString()));

        FigureSection pv = section("cps.projection_validation", "Projection validation", null, 997, CPS_PART,
                List.of(), validationLines.isEmpty() ? null : validationLines, sv,
                "risk-service (projection validation)", body);
        StringBuilder md3 = new StringBuilder(pv.markdown());
        if (!rp.projectionValidation().stated()) {
            md3.append("_Not stated: ").append(notStated.get("projectionValidation")).append("._\n\n");
        } else {
            JsonNode v = rp.projectionValidation().body();
            if (!validationLines.isEmpty()) md3.append("_").append(FRACTION_NOTE).append("._\n\n");
            md3.append("_Status ").append(v.path("status").asText("not stated"))
                    .append(v.hasNonNull("reason") ? ": " + v.get("reason").asText() : "")
                    .append(v.hasNonNull("currency") ? "; currency " + v.get("currency").asText() : "")
                    .append(v.path("policy").hasNonNull("recordKey") ? "; policy " + v.path("policy").get("recordKey").asText()
                            + " v" + v.path("policy").path("version").asText() : "")
                    .append("._\n\n");
        }
        out.add(new FigureSection(pv.key(), pv.title(), pv.replacesModuleSection(), pv.order(), pv.part(), pv.rows(),
                pv.table(), md3.toString()));
        return out;
    }

    @SuppressWarnings("unchecked")
    private List<FigureSection> themeASections(List<Map<String, Object>> figures,
                                               List<Map<String, Object>> obligorExposures,
                                               List<Map<String, Object>> renewedFacilities,
                                               List<Map<String, Object>> spreadHistory,
                                               List<Map<String, Object>> rarocRows, Extras extras,
                                               Map<String, Object> notStated, JsonNode spread, String ccy,
                                               Map<String, Object> body) {
        String sv = spread.path("versionNo").asText();
        List<FigureSection> out = new ArrayList<>();
        // cps.limits: existing vs proposed vs aggregate (replaces the template's group credit appetite)
        List<String> limitKeys = new ArrayList<>(List.of("deal.totalProposedAmount"));
        limitKeys.addAll(prefix(figures, "limits."));
        FigureSection base = section("cps.limits", "Limits — existing, proposed and aggregate",
                "p1_group_credit_appetite", 0, null, rows(figures, limitKeys),
                obligorExposures.isEmpty() ? null : tableRows(obligorExposures, false), sv,
                "origination-service and decision-service", body);
        StringBuilder md = new StringBuilder(base.markdown());
        if (!renewedFacilities.isEmpty()) {
            md.append("**Renewed proposal ").append(extras.renewedFrom()).append(" — its facilities (existing limits)**\n\n");
            md.append(tableMarkdown(renewedFacilities));
        }
        for (String k : List.of("limits", "renewal")) {
            if (notStated.get(k) != null) md.append("_Not stated: ").append(notStated.get(k)).append("._\n\n");
        }
        out.add(new FigureSection(base.key(), base.title(), base.replacesModuleSection(), base.order(), base.part(),
                base.rows(), base.table(), md.toString()));
        // cps.projections_vs_actuals: the spread history (actuals by period) and RAROC projected vs actual
        FigureSection pv = section("cps.projections_vs_actuals", "Projections vs actuals", "p2_cashflow_projections",
                0, null, rows(figures, List.of("pricing.raroc", "pricing.hurdleRaroc")),
                spreadHistory.isEmpty() ? null : tableRows(spreadHistory, false), sv,
                "origination-service, risk-service and portfolio-service", body);
        StringBuilder md2 = new StringBuilder(pv.markdown());
        if (!rarocRows.isEmpty()) {
            md2.append("**RAROC projected at origination vs actual (portfolio-service)**\n\n");
            md2.append(tableMarkdown(rarocRows));
            md2.append("_An ORIGINATION row is the projection and carries no actual._\n\n");
        } else if (notStated.get("actualRaroc") != null) {
            md2.append("_Actual RAROC not stated: ").append(notStated.get("actualRaroc")).append("._\n\n");
        }
        if (spreadHistory.isEmpty()) md2.append("_Spread history not stated: the confirmed spread carries no periods._\n\n");
        out.add(new FigureSection(pv.key(), pv.title(), pv.replacesModuleSection(), pv.order(), pv.part(), pv.rows(),
                pv.table(), md2.toString()));
        return out;
    }

    /** A verbatim table: the union of the rows' columns, a missing cell read as "not stated", never 0. */
    @SuppressWarnings("unchecked")
    private static String tableMarkdown(List<Map<String, Object>> table) {
        java.util.LinkedHashSet<String> cols = new java.util.LinkedHashSet<>();
        for (Map<String, Object> r : table) cols.addAll(((Map<String, Object>) r.get("cells")).keySet());
        StringBuilder md = new StringBuilder();
        md.append("| ").append(String.join(" | ", cols)).append(" | Source |\n|").append("---|".repeat(cols.size() + 1))
                .append('\n');
        for (Map<String, Object> r : table) {
            Map<String, Object> c = (Map<String, Object>) r.get("cells");
            md.append("| ");
            for (String col : cols) md.append(c.containsKey(col) ? cellText(c, col) : "not stated").append(" | ");
            md.append('`').append(r.get("endpoint")).append(r.get("pointer")).append("` |\n");
        }
        return md.append('\n').toString();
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
        // Theme A5: the template's limits section is now cps.limits (existing vs proposed vs aggregate); the
        // proposed facilities and their sublimits stay CPS's own section.
        out.add(section("cps.facilities", "Facilities proposed", null, 990, CPS_PART, List.of(),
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
