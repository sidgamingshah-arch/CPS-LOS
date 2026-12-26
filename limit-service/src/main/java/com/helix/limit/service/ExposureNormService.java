package com.helix.limit.service;

import com.helix.common.money.Money;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.limit.client.LimitUpstreamClient;
import com.helix.limit.client.LimitUpstreamClient.Classification;
import com.helix.limit.client.LimitUpstreamClient.ClassificationBatch;
import com.helix.limit.client.LimitUpstreamClient.GovernedPack;
import com.helix.limit.dto.NormDtos.NormCollateralLine;
import com.helix.limit.dto.NormDtos.NormEvaluateRequest;
import com.helix.limit.dto.NormDtos.NormFacilityLine;
import com.helix.limit.dto.NormDtos.NormPipelineLine;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.repo.LimitNodeRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * THE EXPOSURE-NORM EVALUATION (B4) — the sector, unsecured, geography and large-exposure (single-name and
 * connected-group) checks a deal is held to at proposal time. Read-only and deterministic: the same deal, book,
 * pack and FX table always give the same answer, and nothing is written. limit-service owns the rule and the
 * figures; decision-service calls it at routing time and lifts the DoA authority when a norm is breached.
 *
 * <h2>What is measured, in ONE currency</h2>
 * <p>Every figure is stated in the pack's currency (its {@code currency} key, else the jurisdiction's default,
 * else the FX base) — the currency {@code capital_base} and {@code portfolio_base} are denominated in. The deal's
 * facilities and collateral, the book (held in the FX base) and the pipeline are each converted at limit-service's
 * FX table, ONE snapshot per evaluation, cited ({@code fx.snapshotVersion}); a currency the table cannot quote is a
 * 409, never an assumed 1.0. {@code basis} is SINGLE_CURRENCY when nothing needed converting, else FX_CONVERTED.</p>
 *
 * <h2>Exposure after the deal</h2>
 * <ul>
 *   <li><b>the book</b> — every live (not CLOSED) limit tree, each application once, at the higher of each facility
 *       line's sanctioned (base) amount and its outstanding; the deal's own tree, if one exists, is left out (its
 *       proposed facilities replace it). Classified by obligor through counterparty-service (sector, country,
 *       group), one batch read; a tree whose obligor counterparty-service does not hold is reported unclassified;</li>
 *   <li><b>the obligor's pipeline</b> — its other live credit decisions not yet in the book, as the caller's obligor
 *       aggregate counted them (they share every dimension of the obligor);</li>
 *   <li><b>the deal</b> — its main-line proposed facilities; for UNSECURED, those less the effective (post-haircut)
 *       value of its collateral, floored at zero.</li>
 * </ul>
 *
 * <h2>The norms</h2>
 * SINGLE_NAME and GROUP against {@code *_pct_capital × capital_base}; SECTOR and GEOGRAPHY against
 * {@code *_cap_pct_portfolio × portfolio_base}; UNSECURED against {@code unsecured_pct_capital × capital_base}.
 * A norm is BREACH when the exposure after the deal EXCEEDS its limit (equal is within). GROUP is NOT_APPLICABLE
 * for an ungrouped obligor and GEOGRAPHY for the home country; a norm whose classification is missing is
 * NOT_EVALUATED, never WITHIN. Each breach names the authority it requires ({@code breach_escalation}).
 *
 * <h2>Thresholds and their source</h2>
 * The keys every shipped EXPOSURE_LIMITS pack has always carried ({@link #REQUIRED_KEYS}) are required — absent
 * or not a positive number is a 409. The keys B4 introduced are read from the pack when present ({@code PACK}),
 * else from {@link ExposureNormDefaults}, which equal the shipped seed ({@code BUILT_IN_DEFAULT}) — so a pack
 * seeded before them evaluates exactly as a fresh one does, and says so.
 */
@Service
public class ExposureNormService {

    public static final String SOURCE = "limit-service POST /api/limits/norms/evaluate";
    static final String FX_SOURCE = "limit-service FX table (GET /api/limits/eod/fx)";
    static final String CLASSIFICATION_SOURCE = "counterparty-service POST /api/counterparties/classification";

    public static final String SINGLE_NAME = "SINGLE_NAME";
    public static final String GROUP = "GROUP";
    public static final String SECTOR = "SECTOR";
    public static final String GEOGRAPHY = "GEOGRAPHY";
    public static final String UNSECURED = "UNSECURED";
    public static final List<String> NORMS = List.of(SINGLE_NAME, GROUP, SECTOR, GEOGRAPHY, UNSECURED);

    public static final String WITHIN = "WITHIN";
    public static final String BREACH = "BREACH";
    public static final String NOT_APPLICABLE = "NOT_APPLICABLE";
    public static final String NOT_EVALUATED = "NOT_EVALUATED";

    static final String SRC_PACK = "PACK";
    static final String SRC_DEFAULT = "BUILT_IN_DEFAULT";
    static final String SRC_JURISDICTION = "JURISDICTION_DEFAULT";
    static final String SRC_FX_BASE = "FX_BASE";

    /** Keys every shipped EXPOSURE_LIMITS pack has always carried: required, never defaulted. */
    static final List<String> REQUIRED_KEYS = List.of("capital_base", "single_name_pct_capital",
            "connected_group_pct_capital", "sector_cap_pct_portfolio", "geography_cap_pct_portfolio");

    private final LimitNodeRepository nodes;
    private final FxService fx;
    private final LimitUpstreamClient upstream;
    private final TransactionTemplate readTx;
    private final Map<String, String> jurisdictionCurrency;
    private final Map<String, String> homeCountry;

    public ExposureNormService(LimitNodeRepository nodes, FxService fx, LimitUpstreamClient upstream,
                               PlatformTransactionManager txManager,
                               @Value("${helix.limit.norms.jurisdiction-currency:IN-RBI=INR,AE-CBUAE=AED}") String ccy,
                               @Value("${helix.limit.norms.home-country:IN-RBI=IN,AE-CBUAE=AE}") String home) {
        this.nodes = nodes;
        this.fx = fx;
        this.upstream = upstream;
        this.readTx = new TransactionTemplate(txManager);
        this.readTx.setReadOnly(true);
        this.jurisdictionCurrency = parse(ccy);
        this.homeCountry = parse(home);
    }

    /** A pack key's value and where it came from. */
    record Threshold(double value, String source) {
        Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("value", value);
            m.put("source", source);
            return m;
        }
    }

    /** One FX table, read once: the base-currency rate of every currency and the version it was read at. */
    private record FxTable(long version, Map<String, Double> rates, Map<String, Object> provenance) {
    }

    /**
     * Evaluates the deal against the jurisdiction's exposure norms. Upstream reads (config's pack, counterparty's
     * classification) happen OUTSIDE any transaction; the book is read in one short read-only transaction.
     */
    public Map<String, Object> evaluate(NormEvaluateRequest req) {
        validate(req);
        String jurisdiction = req.jurisdiction().trim();
        String cif = req.counterpartyRef().trim();
        String appRef = req.applicationRef() == null || req.applicationRef().isBlank() ? null : req.applicationRef().trim();

        GovernedPack pack = upstream.exposureLimitsStrict(jurisdiction);
        Map<String, Object> p = pack.payload();
        String packLabel = "EXPOSURE_LIMITS " + pack.code() + " v" + pack.version();

        // ---- the currency every figure is stated in
        String ccy;
        String ccySource;
        String declared = ccyOf(p.get("currency"));
        if (declared != null) {
            ccy = declared;
            ccySource = SRC_PACK;
        } else if (jurisdictionCurrency.get(jurisdiction.toUpperCase(Locale.ROOT)) != null) {
            ccy = jurisdictionCurrency.get(jurisdiction.toUpperCase(Locale.ROOT));
            ccySource = SRC_JURISDICTION;
        } else {
            ccy = FxService.base();
            ccySource = SRC_FX_BASE;
        }

        // ---- the governed thresholds
        Map<String, Threshold> t = new LinkedHashMap<>();
        for (String k : REQUIRED_KEYS) t.put(k, required(p, k, packLabel));
        t.put("portfolio_base", optional(p, "portfolio_base", ExposureNormDefaults.PORTFOLIO_BASE, packLabel));
        t.put("unsecured_pct_capital", optional(p, "unsecured_pct_capital",
                ExposureNormDefaults.UNSECURED_PCT_CAPITAL, packLabel));
        Map<String, String[]> escalation = escalation(p, packLabel);
        String[] home = homeCountry(p, jurisdiction, packLabel);

        FxTable table = fxTable();
        Set<String> legs = new TreeSet<>();

        // ---- the deal
        double dealExposure = 0.0;
        List<Map<String, Object>> facilityRows = new ArrayList<>();
        for (NormFacilityLine f : req.facilities()) {
            String from = ccyOf(f.currency());
            double converted = convert(table, f.amount(), from, ccy, legs, "facility " + label(f.reference()));
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("reference", f.reference());
            m.put("facilityType", f.facilityType());
            m.put("amount", f.amount());
            m.put("currency", from);
            m.put("fxRate", rate(table, from, ccy));
            m.put("convertedAmount", converted);
            facilityRows.add(m);
            dealExposure += converted;
        }
        dealExposure = round2(dealExposure);
        double cover = 0.0;
        List<Map<String, Object>> collateralRows = new ArrayList<>();
        for (NormCollateralLine c : req.collaterals() == null ? List.<NormCollateralLine>of() : req.collaterals()) {
            String from = ccyOf(c.currency());
            double converted = convert(table, c.effectiveValue(), from, ccy, legs, "collateral " + label(c.reference()));
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("reference", c.reference());
            m.put("collateralType", c.collateralType());
            m.put("effectiveValue", c.effectiveValue());
            m.put("currency", from);
            m.put("fxRate", rate(table, from, ccy));
            m.put("convertedValue", converted);
            collateralRows.add(m);
            cover += converted;
        }
        cover = round2(cover);
        double unsecured = round2(Math.max(0.0, dealExposure - cover));

        // ---- the book (one short read-only transaction)
        record Book(List<LimitNode> roots, Map<Long, List<LimitNode>> legsByRoot, boolean ownTreeExcluded) {
        }
        Book book = readTx.execute(status -> {
            List<LimitNode> roots = new ArrayList<>();
            boolean own = false;
            for (LimitNode r : nodes.findByLevel(0)) {
                if ("CLOSED".equals(r.getStatus())) continue;
                if (appRef != null && appRef.equals(r.getApplicationRef())) {
                    own = true;
                    continue;
                }
                roots.add(r);
            }
            Map<Long, List<LimitNode>> byRoot = new HashMap<>();
            for (LimitNode n : nodes.findByLevel(1)) {
                if ("CLOSED".equals(n.getStatus()) || n.getRootId() == null) continue;
                byRoot.computeIfAbsent(n.getRootId(), k -> new ArrayList<>()).add(n);
            }
            return new Book(roots, byRoot, own);
        });
        Map<Long, Double> rootExposure = new LinkedHashMap<>();
        Set<String> bookApps = new LinkedHashSet<>();
        double bookTotal = 0.0;
        for (LimitNode r : book.roots()) {
            double base = 0.0;
            List<LimitNode> ls = book.legsByRoot().getOrDefault(r.getId(), List.of());
            if (ls.isEmpty()) {
                base = higher(r);
            } else {
                for (LimitNode l : ls) base += higher(l);
            }
            double converted = convert(table, base, FxService.base(), ccy, legs, "limit tree " + r.getReference());
            rootExposure.put(r.getId(), converted);
            bookTotal += converted;
            if (r.getApplicationRef() != null) bookApps.add(r.getApplicationRef());
        }

        // ---- the obligor's pipeline (decisions not yet in the book)
        double pipelineTotal = 0.0;
        List<Map<String, Object>> pipelineCounted = new ArrayList<>();
        List<String> pipelineInBook = new ArrayList<>();
        for (NormPipelineLine pl : req.pipeline() == null ? List.<NormPipelineLine>of() : req.pipeline()) {
            if (pl.applicationRef() != null && bookApps.contains(pl.applicationRef())) {
                pipelineInBook.add(pl.applicationRef());
                continue;
            }
            String from = ccyOf(pl.currency());
            double converted = convert(table, pl.amount(), from, ccy, legs, "pipeline " + label(pl.applicationRef()));
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("applicationRef", pl.applicationRef());
            m.put("amount", pl.amount());
            m.put("currency", from);
            m.put("convertedAmount", converted);
            m.put("basis", pl.basis());
            pipelineCounted.add(m);
            pipelineTotal += converted;
        }
        pipelineTotal = round2(pipelineTotal);

        // ---- classification of the obligor and of every book obligor (one batch)
        Set<String> refs = new LinkedHashSet<>();
        refs.add(cif);
        for (LimitNode r : book.roots()) if (r.getCif() != null) refs.add(r.getCif());
        ClassificationBatch batch = upstream.classification(refs);
        Map<String, Classification> byRef = new HashMap<>();
        for (Classification c : batch.counterparties()) if (c != null && c.reference() != null) byRef.put(c.reference(), c);
        Classification obligor = byRef.get(cif);
        String sector = obligor == null ? null : blankToNull(obligor.sector());
        String country = obligor == null ? null : blankToNull(obligor.country());
        Long groupId = obligor == null ? null : obligor.groupId();

        double single = 0.0, group = 0.0, sectorEx = 0.0, countryEx = 0.0, unclassifiedEx = 0.0;
        int singleN = 0, groupN = 0, sectorN = 0, countryN = 0, unclassifiedN = 0;
        for (LimitNode r : book.roots()) {
            double e = rootExposure.get(r.getId());
            Classification c = r.getCif() == null ? null : byRef.get(r.getCif());
            if (cif.equals(r.getCif())) {
                single += e;
                singleN++;
            }
            if (c == null && !cif.equals(r.getCif())) {
                unclassifiedEx += e;
                unclassifiedN++;
            }
            boolean inGroup = groupId != null && ((c != null && groupId.equals(c.groupId()))
                    || groupId.equals(r.getGroupId()) || cif.equals(r.getCif()));
            if (inGroup) {
                group += e;
                groupN++;
            }
            String rSector = c == null ? null : blankToNull(c.sector());
            if (sector != null && (cif.equals(r.getCif()) || (rSector != null && rSector.equalsIgnoreCase(sector)))) {
                sectorEx += e;
                sectorN++;
            }
            String rCountry = c == null ? null : blankToNull(c.country());
            if (country != null && (cif.equals(r.getCif()) || (rCountry != null && rCountry.equalsIgnoreCase(country)))) {
                countryEx += e;
                countryN++;
            }
        }

        // ---- the norms
        double capital = t.get("capital_base").value();
        double portfolio = t.get("portfolio_base").value();
        List<Map<String, Object>> norms = new ArrayList<>();
        String obligorMissing = obligor == null
                ? "counterparty-service holds no counterparty " + cif + ", so its " : null;

        norms.add(evaluated(SINGLE_NAME, "OBLIGOR", cif,
                limit(t, "single_name_pct_capital", capital), "single_name_pct_capital × capital_base",
                List.of("single_name_pct_capital", "capital_base"), t,
                single, singleN, pipelineTotal, dealExposure, escalation.get(SINGLE_NAME),
                "the obligor's limit trees in limit-service's book (each application once) + its other live credit"
                        + " decisions not yet in the book + this deal"));

        if (obligor == null) {
            norms.add(notRow(GROUP, NOT_EVALUATED, obligorMissing + "group cannot be read", escalation.get(GROUP)));
        } else if (groupId == null) {
            norms.add(notRow(GROUP, NOT_APPLICABLE, "the obligor belongs to no counterparty group", escalation.get(GROUP)));
        } else {
            norms.add(evaluated(GROUP, "GROUP", obligor.groupReference() != null ? obligor.groupReference() : groupId,
                    limit(t, "connected_group_pct_capital", capital), "connected_group_pct_capital × capital_base",
                    List.of("connected_group_pct_capital", "capital_base"), t,
                    group, groupN, pipelineTotal, dealExposure, escalation.get(GROUP),
                    "every limit tree of the group's members in limit-service's book + the obligor's other live credit"
                            + " decisions not yet in the book + this deal"));
        }

        if (sector == null) {
            norms.add(notRow(SECTOR, NOT_EVALUATED, obligor == null ? obligorMissing + "sector cannot be read"
                    : "counterparty-service states no sector for " + cif, escalation.get(SECTOR)));
        } else {
            norms.add(evaluated(SECTOR, "SECTOR", sector,
                    limit(t, "sector_cap_pct_portfolio", portfolio), "sector_cap_pct_portfolio × portfolio_base",
                    List.of("sector_cap_pct_portfolio", "portfolio_base"), t,
                    sectorEx, sectorN, pipelineTotal, dealExposure, escalation.get(SECTOR),
                    "every limit tree in limit-service's book whose obligor is in the sector + the obligor's other live"
                            + " credit decisions not yet in the book + this deal"));
        }

        if (country == null) {
            norms.add(notRow(GEOGRAPHY, NOT_EVALUATED, obligor == null ? obligorMissing + "country cannot be read"
                    : "counterparty-service states no country for " + cif, escalation.get(GEOGRAPHY)));
        } else if (home[0] != null && home[0].equalsIgnoreCase(country)) {
            norms.add(notRow(GEOGRAPHY, NOT_APPLICABLE, "the obligor's country " + country + " is the home country of "
                    + jurisdiction + " (home_country, " + home[1] + "): domestic exposure is not a country-risk"
                    + " exposure", escalation.get(GEOGRAPHY)));
        } else {
            norms.add(evaluated(GEOGRAPHY, "COUNTRY", country.toUpperCase(Locale.ROOT),
                    limit(t, "geography_cap_pct_portfolio", portfolio), "geography_cap_pct_portfolio × portfolio_base",
                    List.of("geography_cap_pct_portfolio", "portfolio_base"), t,
                    countryEx, countryN, pipelineTotal, dealExposure, escalation.get(GEOGRAPHY),
                    "every limit tree in limit-service's book whose obligor is in the country + the obligor's other"
                            + " live credit decisions not yet in the book + this deal"));
        }

        norms.add(evaluated(UNSECURED, "DEAL", appRef,
                limit(t, "unsecured_pct_capital", capital), "unsecured_pct_capital × capital_base",
                List.of("unsecured_pct_capital", "capital_base"), t,
                0.0, 0, 0.0, unsecured, escalation.get(UNSECURED),
                "this deal's proposed facilities less the effective (post-haircut) value of its collateral, floored at"
                        + " zero; the booked limits' security is not held by limit-service and is not counted"));

        List<String> breached = new ArrayList<>();
        List<String> notEvaluated = new ArrayList<>();
        for (Map<String, Object> n : norms) {
            if (BREACH.equals(n.get("status"))) breached.add((String) n.get("norm"));
            if (NOT_EVALUATED.equals(n.get("status"))) notEvaluated.add((String) n.get("norm"));
        }

        // ---- the evaluation
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("source", SOURCE);
        out.put("deterministic", true);
        out.put("applicationRef", appRef);
        out.put("counterpartyRef", cif);
        out.put("jurisdiction", jurisdiction);
        Map<String, Object> packView = new LinkedHashMap<>();
        packView.put("type", "EXPOSURE_LIMITS");
        packView.put("code", pack.code());
        packView.put("version", pack.version());
        out.put("pack", packView);
        out.put("currency", ccy);
        out.put("currencySource", ccySource);
        out.put("basis", legs.isEmpty() ? "SINGLE_CURRENCY" : "FX_CONVERTED");
        if (legs.isEmpty()) {
            out.put("fx", null);
        } else {
            Map<String, Object> fxView = new LinkedHashMap<>();
            fxView.put("source", FX_SOURCE);
            fxView.put("base", FxService.base());
            fxView.put("snapshotVersion", table.version());
            Map<String, Object> legView = new LinkedHashMap<>();
            for (String leg : legs) {
                Map<String, Object> l = new LinkedHashMap<>();
                l.put("rate", table.rates().get(leg));
                Object prov = table.provenance().get(leg);
                l.put("method", prov instanceof Map<?, ?> pm ? pm.get("method") : null);
                l.put("version", prov instanceof Map<?, ?> pm ? pm.get("version") : null);
                legView.put(leg, l);
            }
            fxView.put("legs", legView);
            out.put("fx", fxView);
        }
        Map<String, Object> thresholds = new LinkedHashMap<>();
        t.forEach((k, v) -> thresholds.put(k, v.view()));
        Map<String, Object> homeView = new LinkedHashMap<>();
        homeView.put("value", home[0]);
        homeView.put("source", home[1]);
        thresholds.put("home_country", homeView);
        out.put("thresholds", thresholds);

        Map<String, Object> cls = new LinkedHashMap<>();
        cls.put("source", CLASSIFICATION_SOURCE);
        cls.put("held", obligor != null);
        cls.put("sector", sector);
        cls.put("country", country);
        cls.put("groupId", groupId);
        cls.put("groupReference", obligor == null ? null : obligor.groupReference());
        out.put("classification", cls);

        Map<String, Object> deal = new LinkedHashMap<>();
        deal.put("exposure", dealExposure);
        deal.put("facilities", facilityRows);
        deal.put("collateralCover", cover);
        deal.put("collaterals", collateralRows);
        deal.put("unsecured", unsecured);
        out.put("deal", deal);

        Map<String, Object> bookView = new LinkedHashMap<>();
        bookView.put("basis", "SANCTIONED_OR_OUTSTANDING_HIGHER");
        bookView.put("note", "every live (not CLOSED) limit tree, each application once, at the higher of each facility"
                + " line's sanctioned amount and its outstanding; converted from the FX base");
        bookView.put("trees", book.roots().size());
        bookView.put("exposure", round2(bookTotal));
        bookView.put("ownTreeExcluded", book.ownTreeExcluded());
        bookView.put("unclassifiedTrees", unclassifiedN);
        bookView.put("unclassifiedExposure", round2(unclassifiedEx));
        out.put("book", bookView);

        Map<String, Object> pipelineView = new LinkedHashMap<>();
        pipelineView.put("counted", pipelineCounted);
        pipelineView.put("inBook", pipelineInBook);
        pipelineView.put("total", pipelineTotal);
        out.put("pipeline", pipelineView);

        out.put("norms", norms);
        out.put("breached", breached);
        out.put("withinNorms", breached.isEmpty());
        out.put("notEvaluated", notEvaluated);
        out.put("complete", notEvaluated.isEmpty());
        out.put("summary", breached.isEmpty()
                ? "Within every evaluated exposure norm" + (notEvaluated.isEmpty() ? ""
                        : " (not evaluated: " + HumanText.list(notEvaluated) + ")")
                : "Exposure norm breached: " + HumanText.list(breached));
        return out;
    }

    // ------------------------------------------------------------------ rows

    private static Map<String, Object> evaluated(String norm, String dimension, Object key, double limit,
                                                 String limitRule, List<String> keys, Map<String, Threshold> t,
                                                 double existing, int existingTrees, double pipeline, double deal,
                                                 String[] authority, String scope) {
        double ex = round2(existing);
        double after = round2(ex + pipeline + deal);
        boolean breach = after > limit;
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("norm", norm);
        m.put("status", breach ? BREACH : WITHIN);
        m.put("dimension", dimension);
        m.put("key", key);
        m.put("limit", limit);
        m.put("limitRule", limitRule);
        Map<String, Object> src = new LinkedHashMap<>();
        for (String k : keys) src.put(k, t.get(k).view());
        m.put("thresholdSource", src);
        m.put("existingExposure", ex);
        m.put("existingTrees", existingTrees);
        m.put("pipelineExposure", round2(pipeline));
        m.put("dealExposure", round2(deal));
        m.put("exposureAfter", after);
        m.put("headroom", round2(limit - after));
        m.put("utilisation", limit > 0 ? Math.round(after / limit * 1_000_000.0) / 1_000_000.0 : null);
        m.put("breached", breach);
        m.put("breachAuthority", authority[0]);
        m.put("breachAuthoritySource", authority[1]);
        m.put("scope", scope);
        m.put("reason", null);
        return m;
    }

    private static Map<String, Object> notRow(String norm, String status, String reason, String[] authority) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("norm", norm);
        m.put("status", status);
        m.put("limit", null);
        m.put("exposureAfter", null);
        m.put("headroom", null);
        m.put("breached", false);
        m.put("breachAuthority", authority[0]);
        m.put("breachAuthoritySource", authority[1]);
        m.put("reason", reason);
        return m;
    }

    private static double limit(Map<String, Threshold> t, String pctKey, double base) {
        return round2(t.get(pctKey).value() * base);
    }

    // ------------------------------------------------------------------ thresholds

    private static Threshold required(Map<String, Object> p, String key, String packLabel) {
        Object v = p.get(key);
        if (!(v instanceof Number n) || !(n.doubleValue() > 0) || Double.isInfinite(n.doubleValue())) {
            throw ApiException.conflict("EXPOSURE_LIMITS_INCOMPLETE: the " + packLabel + " states "
                    + (v == null ? "no " + key : key + " = " + HumanText.value(v) + ", not a positive number")
                    + " — the exposure norms cannot be evaluated against it (correct the pack and route again)");
        }
        return new Threshold(n.doubleValue(), SRC_PACK);
    }

    private static Threshold optional(Map<String, Object> p, String key, double dflt, String packLabel) {
        Object v = p.get(key);
        if (v == null) return new Threshold(dflt, SRC_DEFAULT);
        if (!(v instanceof Number n) || !(n.doubleValue() > 0) || Double.isInfinite(n.doubleValue())) {
            throw ApiException.conflict("EXPOSURE_LIMITS_MALFORMED: the " + packLabel + " states " + key + " = "
                    + HumanText.value(v) + ", not a positive number — the exposure norms cannot be evaluated against it");
        }
        return new Threshold(n.doubleValue(), SRC_PACK);
    }

    /** Each norm's breach authority and its source: {@code breach_escalation[norm]} or the built-in default. */
    private static Map<String, String[]> escalation(Map<String, Object> p, String packLabel) {
        Object raw = p.get("breach_escalation");
        if (raw != null && !(raw instanceof Map<?, ?>)) {
            throw ApiException.conflict("EXPOSURE_LIMITS_MALFORMED: the " + packLabel + " states breach_escalation as "
                    + HumanText.value(raw) + ", not a map of norm to authority");
        }
        Map<?, ?> m = raw instanceof Map<?, ?> mm ? mm : Map.of();
        Map<String, String[]> out = new LinkedHashMap<>();
        for (String norm : NORMS) {
            Object v = m.get(norm);
            if (v == null) {
                out.put(norm, new String[] {ExposureNormDefaults.BREACH_ESCALATION.get(norm), SRC_DEFAULT});
            } else if (v instanceof String s && !s.isBlank()) {
                out.put(norm, new String[] {s.trim().toUpperCase(Locale.ROOT), SRC_PACK});
            } else {
                throw ApiException.conflict("EXPOSURE_LIMITS_MALFORMED: the " + packLabel + " states breach_escalation."
                        + norm + " = " + HumanText.value(v) + ", not an authority name");
            }
        }
        return out;
    }

    private String[] homeCountry(Map<String, Object> p, String jurisdiction, String packLabel) {
        Object v = p.get("home_country");
        if (v instanceof String s && !s.isBlank()) return new String[] {s.trim().toUpperCase(Locale.ROOT), SRC_PACK};
        if (v != null) {
            throw ApiException.conflict("EXPOSURE_LIMITS_MALFORMED: the " + packLabel + " states home_country = "
                    + HumanText.value(v) + ", not a country code");
        }
        String d = homeCountry.get(jurisdiction.toUpperCase(Locale.ROOT));
        return d == null ? new String[] {null, "NONE"} : new String[] {d, SRC_JURISDICTION};
    }

    // ------------------------------------------------------------------ FX

    /** The table, version-consistent: re-read when a write landed between the version and the rates. */
    private FxTable fxTable() {
        for (int i = 0; i < 3; i++) {
            long v = fx.snapshotVersion();
            Map<String, Double> rates = fx.currentRates();
            Map<String, Object> prov = fx.provenance();
            if (fx.snapshotVersion() == v) return new FxTable(v, rates, prov);
        }
        throw ApiException.conflict("EXPOSURE_NORM_FX_MOVING: limit-service's FX table moved on every read while the"
                + " exposure norms were evaluated — evaluate again");
    }

    private static Double rate(FxTable t, String from, String to) {
        if (from.equals(to)) return 1.0;
        Double rf = t.rates().get(from), rt = t.rates().get(to);
        return rf == null || rt == null || rt == 0 ? null : rf / rt;
    }

    private static double convert(FxTable t, double amount, String from, String to, Set<String> legs, String what) {
        if (from.equals(to)) return round2(amount);
        Double r = rate(t, from, to);
        if (r == null) {
            throw ApiException.conflict("EXPOSURE_NORM_FX_UNAVAILABLE: " + what + " is in " + from + " and limit-service's"
                    + " FX table (snapshot v" + t.version() + ") cannot quote " + from + " > " + to + ", the exposure"
                    + " norms' currency — no rate is assumed, so the norms are not evaluated");
        }
        legs.add(from);
        legs.add(to);
        return round2(amount * r);
    }

    // ------------------------------------------------------------------ helpers

    private static void validate(NormEvaluateRequest req) {
        if (req == null) throw ApiException.badRequest("An exposure-norm evaluation needs a request body");
        if (req.counterpartyRef() == null || req.counterpartyRef().isBlank()) {
            throw ApiException.badRequest("counterpartyRef is required: the obligor whose exposure is evaluated");
        }
        if (req.jurisdiction() == null || req.jurisdiction().isBlank()) {
            throw ApiException.badRequest("jurisdiction is required: it names the governing EXPOSURE_LIMITS pack");
        }
        if (req.facilities() == null || req.facilities().isEmpty()) {
            throw ApiException.badRequest("facilities is required: the deal's main-line proposed facilities");
        }
        for (NormFacilityLine f : req.facilities()) {
            if (f == null || f.amount() == null || !(f.amount() >= 0) || ccyOf(f.currency()) == null) {
                throw ApiException.badRequest("Every facility needs a non-negative amount and a currency ("
                        + (f == null ? "a null line" : "facility " + label(f.reference())) + ")");
            }
        }
        for (NormCollateralLine c : req.collaterals() == null ? List.<NormCollateralLine>of() : req.collaterals()) {
            if (c == null || c.effectiveValue() == null || !(c.effectiveValue() >= 0) || ccyOf(c.currency()) == null) {
                throw ApiException.badRequest("Every collateral needs a non-negative effective value and a currency ("
                        + (c == null ? "a null line" : "collateral " + label(c.reference())) + ")");
            }
        }
        for (NormPipelineLine pl : req.pipeline() == null ? List.<NormPipelineLine>of() : req.pipeline()) {
            if (pl == null || pl.amount() == null || !(pl.amount() >= 0) || ccyOf(pl.currency()) == null) {
                throw ApiException.badRequest("Every pipeline line needs a non-negative amount and a currency ("
                        + (pl == null ? "a null line" : "application " + label(pl.applicationRef())) + ")");
            }
        }
    }

    /** A node's exposure in the FX base: the higher of its sanctioned (base) amount and its outstanding. */
    private static double higher(LimitNode n) {
        return Math.max(Money.asDouble(n.getBaseAmount()), Money.asDouble(n.getOutstanding()));
    }

    private static String label(String ref) {
        return ref == null || ref.isBlank() ? "(unreferenced)" : ref;
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }

    private static String ccyOf(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim().toUpperCase(Locale.ROOT);
        return s.isEmpty() ? null : s;
    }

    static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static Map<String, String> parse(String spec) {
        Map<String, String> out = new LinkedHashMap<>();
        if (spec == null) return out;
        for (String pair : spec.split(",")) {
            int at = pair.indexOf('=');
            if (at <= 0) continue;
            String k = pair.substring(0, at).trim().toUpperCase(Locale.ROOT);
            String v = pair.substring(at + 1).trim().toUpperCase(Locale.ROOT);
            if (!k.isEmpty() && !v.isEmpty()) out.put(k, v);
        }
        return out;
    }
}
