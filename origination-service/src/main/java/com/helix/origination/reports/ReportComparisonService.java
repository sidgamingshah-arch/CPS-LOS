package com.helix.origination.reports;

import com.helix.common.ingest.ExternalData;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.dto.Dtos.CellView;
import com.helix.origination.dto.Dtos.PeriodAnalysis;
import com.helix.origination.dto.Dtos.SpreadAnalysis;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.extdata.FinancialDataRecord;
import com.helix.origination.extdata.FinancialDataService;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.service.OriginationService;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;

/**
 * Third-party report comparisons and triangulation (E2) — a pure, deterministic READ. It writes nothing and moves no
 * figure; every check quotes BOTH sides: the report's finding (report, file, page, verbatim quote) and the other side
 * (another report's finding, or the record it was read from — the collateral of record, the spread of record, the
 * landed GSTN / Account Aggregator data — with the read it came from).
 *
 * <ul>
 *   <li><b>Title</b> (per collateral): the current owner and the chain of title compared ACROSS legal / title reports,
 *       encumbrances compared across them (one report's mortgage the other does not state), the owner against the
 *       valuer's and the collateral of record's, and a title held by someone other than the borrower.</li>
 *   <li><b>Valuation</b> (per collateral): the market value across valuers (spread over the governed threshold) and
 *       against the collateral of record — flagged, NEVER applied.</li>
 *   <li><b>Triangulation</b>: stock as per audit against stock as per books and against the spread's current assets;
 *       other lenders' sanctioned limits against the spread's total debt; LIE revised against original project cost,
 *       a stated cost / time overrun, physical against financial progress; GSTN turnover and bank-statement credits
 *       against the spread's revenue.</li>
 * </ul>
 * Thresholds come from the {@code REPORT_INTEL_POLICY} master (labelled BUILT_IN_DEFAULT when it cannot be read).
 * Figures in different currencies are NOT_COMPARABLE — never compared or added as one unit.
 */
@Service
public class ReportComparisonService {

    static final Map<String, Double> DEFAULTS = Map.of("valuationVariancePct", 15.0, "collateralVariancePct", 10.0,
            "stockVariancePct", 10.0, "revenueVariancePct", 20.0, "projectCostVariancePct", 10.0);

    private final ThirdPartyReportRepository reports;
    private final ReportFindingRepository findings;
    private final LoanApplicationRepository applications;
    private final ReportIntelligenceService intel;
    private final OriginationService origination;
    private final FinancialDataService financialData;
    private final OriginationMasterClient masters;

    public ReportComparisonService(ThirdPartyReportRepository reports, ReportFindingRepository findings,
                                   LoanApplicationRepository applications, ReportIntelligenceService intel,
                                   OriginationService origination, FinancialDataService financialData,
                                   OriginationMasterClient masters) {
        this.reports = reports;
        this.findings = findings;
        this.applications = applications;
        this.intel = intel;
        this.origination = origination;
        this.financialData = financialData;
        this.masters = masters;
    }

    /** One report's live findings (not rejected / superseded), with the report. */
    record Rep(ThirdPartyReport report, List<ReportFinding> findings) {
        ReportFinding first(String key) {
            for (ReportFinding f : findings) if (key.equals(f.getFieldKey())) return f;
            return null;
        }

        List<ReportFinding> all(String key) {
            return findings.stream().filter(f -> key.equals(f.getFieldKey())).toList();
        }
    }

    public Map<String, Object> compare(String ref, Long collateralFilter) {
        LoanApplication app = applications.findByReference(ref).orElseThrow(() -> ApiException.notFound("No application: " + ref));
        Map<String, Object> policy = policy();
        List<Rep> reps = new ArrayList<>();
        List<ThirdPartyReport> ordered = new ArrayList<>(reports.findByApplicationRefOrderByIdDesc(ref));
        java.util.Collections.reverse(ordered);   // oldest first: "report A" is compared against later ones
        for (ThirdPartyReport r : ordered) {
            if (!"EXTRACTED".equals(r.getStatus())) continue;
            if (collateralFilter != null && !collateralFilter.equals(r.getCollateralId())) continue;
            List<ReportFinding> live = findings.findByReportIdOrderByIdAsc(r.getId()).stream()
                    .filter(f -> !"REJECTED".equals(f.getStatus()) && !"SUPERSEDED".equals(f.getStatus())).toList();
            reps.add(new Rep(r, live));
        }
        Map<Long, Collateral> collateral = new LinkedHashMap<>();
        for (Collateral c : intel.dealCollaterals(app)) collateral.put(c.getId(), c);

        // ---- groups by collateral (null = the deal as a whole)
        Map<Long, List<Rep>> byCollateral = new LinkedHashMap<>();
        for (Rep r : reps) byCollateral.computeIfAbsent(r.report().getCollateralId(), k -> new ArrayList<>()).add(r);

        List<Map<String, Object>> title = new ArrayList<>();
        List<Map<String, Object>> valuation = new ArrayList<>();
        for (Map.Entry<Long, List<Rep>> e : byCollateral.entrySet()) {
            Collateral c = e.getKey() == null ? null : collateral.get(e.getKey());
            Map<String, Object> t = titleGroup(e.getKey(), c, e.getValue(), app);
            if (t != null) title.add(t);
            Map<String, Object> v = valuationGroup(e.getKey(), c, e.getValue(), policy,
                    app.getCurrency() == null || app.getCurrency().isBlank() ? null : app.getCurrency().trim().toUpperCase(java.util.Locale.ROOT));
            if (v != null) valuation.add(v);
        }

        // ---- triangulation against the records of record
        Spread spread = spread(ref);
        List<Map<String, Object>> tri = new ArrayList<>();
        triangulateStock(reps, spread, policy, tri);
        triangulateOtherLenders(reps, spread, tri);
        triangulateLie(reps, policy, tri);
        if (collateralFilter == null) triangulateExternal(app, spread, policy, tri);

        int flags = 0;
        for (List<Map<String, Object>> group : List.of(collectChecks(title), collectChecks(valuation), tri)) {
            for (Map<String, Object> ch : group) if ("FLAG".equals(ch.get("status"))) flags++;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", ref);
        out.put("collateralId", collateralFilter);
        out.put("asOf", LocalDate.now().toString());
        out.put("reportsCompared", reps.size());
        out.put("policy", policy);
        out.put("spread", spread.state());
        out.put("title", title);
        out.put("valuation", valuation);
        out.put("triangulation", tri);
        out.put("flags", flags);
        out.put("advisory", true);
        out.put("statement", "A read: each check quotes both sides; nothing here changes a figure of record, and a flagged "
                + "valuation is never applied to the collateral of record.");
        return out;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> collectChecks(List<Map<String, Object>> groups) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> g : groups) {
            if (g.get("checks") instanceof List<?> l) for (Object o : l) out.add((Map<String, Object>) o);
        }
        return out;
    }

    // ============================================================================================ title

    private Map<String, Object> titleGroup(Long collateralId, Collateral c, List<Rep> reps, LoanApplication app) {
        List<Rep> legal = reps.stream().filter(r -> "LEGAL_TITLE".equals(r.report().getReportKind())).toList();
        List<Rep> val = reps.stream().filter(r -> "VALUATION".equals(r.report().getReportKind())).toList();
        if (legal.isEmpty()) return null;
        List<Map<String, Object>> checks = new ArrayList<>();
        List<Map<String, Object>> rows = new ArrayList<>();
        for (Rep r : legal) {
            ReportFinding owner = r.first("currentOwner");
            rows.add(mapOf("reportId", r.report().getId(), "fileName", r.report().getFileName(), "issuer", r.report().getIssuer(),
                    "currentOwner", owner == null ? null : owner.getValueText(),
                    "links", r.all("titleLink").stream().map(f -> mapOf("from", f.getDetail().get("from"), "to",
                            f.getDetail().get("to"), "deedType", f.getDetail().get("deedType"), "deedDate",
                            f.getDetail().get("deedDate"), "page", f.getPage(), "quote", f.getQuote())).toList(),
                    "encumbrances", r.all("encumbrance").stream().map(f -> mapOf("type", f.getDetail().get("type"),
                            "holder", f.getDetail().get("holder"), "page", f.getPage(), "quote", f.getQuote())).toList(),
                    "statesNoEncumbrance", r.first("noEncumbrance") != null));
        }
        // across reports, pairwise against the first
        Rep base = legal.get(0);
        for (int i = 1; i < legal.size(); i++) {
            Rep other = legal.get(i);
            ReportFinding o1 = base.first("currentOwner");
            ReportFinding o2 = other.first("currentOwner");
            if (o1 != null && o2 != null) {
                boolean same = ReportTextParser.normName(o1.getValueText()).equals(ReportTextParser.normName(o2.getValueText()));
                checks.add(check(same ? "TITLE_OWNER_CONSISTENT" : "TITLE_OWNER_MISMATCH", same ? "INFO" : "HIGH",
                        same ? "CONSISTENT" : "FLAG",
                        same ? "both reports name the same current owner"
                                : "the reports name different current owners",
                        side(base, o1), side(other, o2)));
            }
            Set<String> l1 = linkSet(base);
            Set<String> l2 = linkSet(other);
            if (!l1.isEmpty() || !l2.isEmpty()) {
                Set<String> only1 = new LinkedHashSet<>(l1);
                only1.removeAll(l2);
                Set<String> only2 = new LinkedHashSet<>(l2);
                only2.removeAll(l1);
                if (only1.isEmpty() && only2.isEmpty()) {
                    checks.add(check("TITLE_CHAIN_CONSISTENT", "INFO", "CONSISTENT",
                            "both reports trace the same " + l1.size() + "-link chain of title",
                            chainSide(base, l1), chainSide(other, l2)));
                } else {
                    checks.add(check("TITLE_CHAIN_MISMATCH", "HIGH", "FLAG",
                            "the chains of title differ: " + (only1.isEmpty() ? "" : "only report #" + base.report().getId()
                                    + " traces " + String.join(", ", pretty(only1)))
                                    + (only1.isEmpty() || only2.isEmpty() ? "" : "; ")
                                    + (only2.isEmpty() ? "" : "only report #" + other.report().getId() + " traces "
                                    + String.join(", ", pretty(only2))),
                            chainSide(base, l1), chainSide(other, l2)));
                }
            }
            Set<String> e1 = holderSet(base);
            Set<String> e2 = holderSet(other);
            boolean none1 = base.first("noEncumbrance") != null;
            boolean none2 = other.first("noEncumbrance") != null;
            if (!e1.isEmpty() || !e2.isEmpty() || none1 || none2) {
                Set<String> only1 = new LinkedHashSet<>(e1);
                only1.removeAll(e2);
                Set<String> only2 = new LinkedHashSet<>(e2);
                only2.removeAll(e1);
                if (only1.isEmpty() && only2.isEmpty()) {
                    checks.add(check("ENCUMBRANCES_CONSISTENT", "INFO", "CONSISTENT",
                            e1.isEmpty() ? "neither report states an encumbrance" : "both reports state the same encumbrance(s)",
                            encSide(base), encSide(other)));
                } else {
                    checks.add(check("ENCUMBRANCE_MISMATCH", "HIGH", "FLAG",
                            "the encumbrances differ: " + (only1.isEmpty() ? "" : "report #" + base.report().getId()
                                    + " states " + String.join(", ", only1) + " that report #" + other.report().getId()
                                    + (none2 ? " says is not there" : " does not state"))
                                    + (only1.isEmpty() || only2.isEmpty() ? "" : "; ")
                                    + (only2.isEmpty() ? "" : "report #" + other.report().getId() + " states "
                                    + String.join(", ", only2) + " that report #" + base.report().getId()
                                    + (none1 ? " says is not there" : " does not state")),
                            encSide(base), encSide(other)));
                }
            }
        }
        // the title owner against the valuer's owner, the collateral of record and the borrower
        ReportFinding owner = base.first("currentOwner");
        if (owner != null) {
            for (Rep v : val) {
                ReportFinding vo = v.first("ownerName");
                if (vo == null) continue;
                boolean same = ReportTextParser.normName(vo.getValueText()).equals(ReportTextParser.normName(owner.getValueText()));
                checks.add(check(same ? "OWNER_MATCHES_VALUATION" : "OWNER_DIFFERS_FROM_VALUATION", same ? "INFO" : "MEDIUM",
                        same ? "CONSISTENT" : "FLAG",
                        same ? "the valuer names the same owner" : "the valuer names a different owner from the title report",
                        side(base, owner), side(v, vo)));
            }
            if (c != null && c.getOwner() != null && !c.getOwner().isBlank()) {
                boolean same = ReportTextParser.normName(c.getOwner()).equals(ReportTextParser.normName(owner.getValueText()));
                checks.add(check(same ? "OWNER_MATCHES_RECORD" : "OWNER_DIFFERS_FROM_RECORD", same ? "INFO" : "MEDIUM",
                        same ? "CONSISTENT" : "FLAG",
                        same ? "the collateral of record names the same owner"
                                : "the collateral of record names a different owner — not changed here",
                        side(base, owner), recordSide("collateral of record #" + c.getId() + " owner", c.getOwner(), null,
                                "GET /origination/api/applications/" + base.report().getApplicationRef() + "/collaterals")));
            } else if (app.getCounterpartyName() != null
                    && !ReportTextParser.normName(app.getCounterpartyName()).equals(ReportTextParser.normName(owner.getValueText()))) {
                checks.add(check("TITLE_OWNER_NOT_BORROWER", "MEDIUM", "FLAG",
                        "the title vests in someone other than the borrower: third-party security needs the owner's "
                                + "consent / guarantee", side(base, owner),
                        recordSide("the borrower of record", app.getCounterpartyName(), null,
                                "GET /origination/api/applications/" + base.report().getApplicationRef())));
            }
        }
        return mapOf("collateralId", collateralId, "collateral", c == null ? null : collateralLabel(c), "reports", rows,
                "checks", checks);
    }

    private static Set<String> linkSet(Rep r) {
        Set<String> s = new LinkedHashSet<>();
        for (ReportFinding f : r.all("titleLink")) {
            Object from = f.getDetail().get("from");
            Object to = f.getDetail().get("to");
            if (to != null) s.add(ReportTextParser.normName(String.valueOf(from)) + ">" + ReportTextParser.normName(String.valueOf(to)));
        }
        return s;
    }

    private static List<String> pretty(Set<String> links) {
        return links.stream().map(x -> x.replace(">", " → ")).toList();
    }

    private static Set<String> holderSet(Rep r) {
        Set<String> s = new LinkedHashSet<>();
        for (ReportFinding f : r.all("encumbrance")) {
            Object h = f.getDetail().get("holder");
            Object t = f.getDetail().get("type");
            s.add((t == null ? "encumbrance" : String.valueOf(t)) + " — " + (h == null ? f.getValueText() : String.valueOf(h)).trim()
                    .toLowerCase(java.util.Locale.ROOT));
        }
        return s;
    }

    // ============================================================================================ valuation

    private Map<String, Object> valuationGroup(Long collateralId, Collateral c, List<Rep> reps, Map<String, Object> policy,
                                               String dealCurrency) {
        List<Rep> val = reps.stream().filter(r -> "VALUATION".equals(r.report().getReportKind())).toList();
        if (val.isEmpty()) return null;
        double spreadLimit = num(policy, "valuationVariancePct");
        double recordLimit = num(policy, "collateralVariancePct");
        List<Map<String, Object>> valuers = new ArrayList<>();
        List<Map<String, Object>> checks = new ArrayList<>();
        Map<String, List<Object[]>> byCurrency = new TreeMap<>();
        for (Rep r : val) {
            ReportFinding mv = r.first("marketValue");
            if (mv == null) continue;
            ReportFinding vd = r.first("valuationDate");
            valuers.add(mapOf("reportId", r.report().getId(), "fileName", r.report().getFileName(), "valuer", r.report().getIssuer(),
                    "valuationDate", vd == null ? null : vd.getDetail().get("date"), "marketValue", mv.getValueNumber(),
                    "currency", mv.getCurrency(), "page", mv.getPage(), "quote", mv.getQuote(), "findingStatus", mv.getStatus()));
            if (mv.getValueNumber() != null) {
                byCurrency.computeIfAbsent(mv.getCurrency() == null ? "NOT_STATED" : mv.getCurrency(), k -> new ArrayList<>())
                        .add(new Object[]{r, mv});
            }
        }
        if (byCurrency.size() > 1) {
            checks.add(check("VALUATIONS_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE",
                    "the valuers state values in different currencies (" + String.join(", ", byCurrency.keySet())
                            + "); they are not compared as one unit", null, null));
        }
        for (Map.Entry<String, List<Object[]>> e : byCurrency.entrySet()) {
            List<Object[]> xs = e.getValue();
            if (xs.size() < 2 || "NOT_STATED".equals(e.getKey())) continue;
            Object[] lo = xs.get(0);
            Object[] hi = xs.get(0);
            for (Object[] x : xs) {
                if (((ReportFinding) x[1]).getValueNumber() < ((ReportFinding) lo[1]).getValueNumber()) lo = x;
                if (((ReportFinding) x[1]).getValueNumber() > ((ReportFinding) hi[1]).getValueNumber()) hi = x;
            }
            double low = ((ReportFinding) lo[1]).getValueNumber();
            double high = ((ReportFinding) hi[1]).getValueNumber();
            double pct = low <= 0 ? 0 : round((high - low) / low * 100.0);
            boolean flag = pct > spreadLimit;
            checks.add(check(flag ? "VALUATION_VARIANCE" : "VALUATIONS_CONSISTENT", flag ? (pct > 2 * spreadLimit ? "HIGH" : "MEDIUM") : "INFO",
                    flag ? "FLAG" : "CONSISTENT",
                    "the valuers' market values differ by " + pct + "% (threshold " + spreadLimit + "%)",
                    side((Rep) hi[0], (ReportFinding) hi[1]), side((Rep) lo[0], (ReportFinding) lo[1]), pct));
        }
        Map<String, Object> record = null;
        if (c != null) {
            // A deal collateral that states no currency is in the deal's currency (the envelope's own convention for
            // a facility); an obligor-level holding that states none is NOT_STATED and is never compared.
            String recCcy = c.getCurrency() != null && !c.getCurrency().isBlank() ? c.getCurrency().trim().toUpperCase(java.util.Locale.ROOT)
                    : (c.getApplicationId() != null && dealCurrency != null ? dealCurrency : null);
            String ccyBasis = c.getCurrency() != null && !c.getCurrency().isBlank() ? "STATED"
                    : recCcy != null ? "DEAL_CURRENCY" : "NOT_STATED";
            record = mapOf("collateralId", c.getId(), "marketValue", c.getMarketValue(), "currency", recCcy,
                    "currencyBasis", ccyBasis,
                    "valuationDate", c.getValuationDate() == null ? null : c.getValuationDate().toString(),
                    "valuationSource", c.getValuationSource(),
                    "read", "GET /origination/api/applications/{ref}/collaterals (collateral of record #" + c.getId() + ")");
            for (Rep r : val) {
                ReportFinding mv = r.first("marketValue");
                if (mv == null || mv.getValueNumber() == null) continue;
                if (recCcy == null || mv.getCurrency() == null || !recCcy.equalsIgnoreCase(mv.getCurrency())) {
                    checks.add(check("VALUE_NOT_COMPARABLE_WITH_RECORD", "INFO", "NOT_COMPARABLE",
                            "the report's value is in " + (mv.getCurrency() == null ? "a currency it does not state" : mv.getCurrency())
                                    + ", the collateral of record in " + (recCcy == null ? "a currency it does not state" : recCcy),
                            side(r, mv), recordSide("collateral of record #" + c.getId() + " market value", c.getMarketValue(),
                                    recCcy, String.valueOf(record.get("read")))));
                    continue;
                }
                double base = c.getMarketValue();
                double pct = base <= 0 ? 0 : round((mv.getValueNumber() - base) / base * 100.0);
                boolean flag = Math.abs(pct) > recordLimit;
                checks.add(check(flag ? "VALUE_DIFFERS_FROM_RECORD" : "VALUE_MATCHES_RECORD", flag ? "MEDIUM" : "INFO",
                        flag ? "FLAG" : "CONSISTENT",
                        "the valuer's market value is " + pct + "% " + (pct >= 0 ? "above" : "below")
                                + " the collateral of record (threshold " + recordLimit + "%) — never applied here; a change "
                                + "goes through the revaluation's human apply gate",
                        side(r, mv), recordSide("collateral of record #" + c.getId() + " market value", c.getMarketValue(),
                                recCcy, String.valueOf(record.get("read"))), pct));
            }
        }
        return mapOf("collateralId", collateralId, "collateral", c == null ? null : collateralLabel(c), "valuers", valuers,
                "collateralOfRecord", record, "checks", checks);
    }

    // ============================================================================================ triangulation

    /** The spread of record's latest period: REVENUE, CURRENT_ASSETS, TOTAL_DEBT in its currency. */
    record Spread(Map<String, Object> state, String period, String currency, Map<String, Double> values, String read) {
        Double get(String k) {
            return values == null ? null : values.get(k);
        }
    }

    private Spread spread(String ref) {
        String read = "GET /origination/api/applications/" + ref + "/analysis";
        try {
            SpreadAnalysis a = origination.analysis(ref);
            if (a.periods() == null || a.periods().isEmpty()) {
                return new Spread(mapOf("state", "NOT_STATED", "reason", "the deal has no spread"), null, null, null, read);
            }
            PeriodAnalysis p = a.periods().get(0);
            Map<String, Double> v = new LinkedHashMap<>();
            for (CellView cell : p.lines()) v.put(cell.taxonomyKey(), cell.value());
            return new Spread(mapOf("state", "READ", "period", p.label(), "currency", p.currency(), "confirmed",
                    a.spreadConfirmed(), "read", read), p.label(), p.currency(), v, read);
        } catch (Exception e) {
            return new Spread(mapOf("state", "NOT_STATED", "reason", UpstreamErrors.reason(e)), null, null, null, read);
        }
    }

    private void triangulateStock(List<Rep> reps, Spread spread, Map<String, Object> policy, List<Map<String, Object>> tri) {
        double limit = num(policy, "stockVariancePct");
        for (Rep r : reps) {
            if (!"STOCK_AUDIT".equals(r.report().getReportKind())) continue;
            ReportFinding audit = r.first("stockAsPerAudit");
            ReportFinding books = r.first("stockAsPerBooks");
            if (audit != null && books != null && audit.getValueNumber() != null && books.getValueNumber() != null) {
                if (!Objects.equals(audit.getCurrency(), books.getCurrency())) {
                    tri.add(check("STOCK_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE", "book and audited stock are stated in "
                            + "different currencies", side(r, audit), side(r, books)));
                } else {
                    double pct = books.getValueNumber() <= 0 ? 0
                            : round((audit.getValueNumber() - books.getValueNumber()) / books.getValueNumber() * 100.0);
                    boolean flag = Math.abs(pct) > limit;
                    tri.add(check(flag ? "STOCK_BOOK_VS_AUDIT_VARIANCE" : "STOCK_BOOK_VS_AUDIT_CONSISTENT", flag ? "HIGH" : "INFO",
                            flag ? "FLAG" : "CONSISTENT", "stock as per audit is " + pct + "% " + (pct >= 0 ? "above" : "below")
                                    + " stock as per books (threshold " + limit + "%)", side(r, audit), side(r, books), pct));
                }
            }
            Double ca = spread.get("CURRENT_ASSETS");
            if (audit != null && audit.getValueNumber() != null && ca != null) {
                if (spread.currency() == null || !spread.currency().equalsIgnoreCase(String.valueOf(audit.getCurrency()))) {
                    tri.add(check("STOCK_VS_SPREAD_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE",
                            "the audited stock and the spread are in different currencies", side(r, audit),
                            recordSide("spread of record " + spread.period() + " current assets", ca, spread.currency(), spread.read())));
                } else if (audit.getValueNumber() > ca) {
                    tri.add(check("STOCK_EXCEEDS_CURRENT_ASSETS", "HIGH", "FLAG",
                            "the audited stock exceeds the current assets the spread of record states", side(r, audit),
                            recordSide("spread of record " + spread.period() + " current assets", ca, spread.currency(), spread.read())));
                } else {
                    tri.add(check("STOCK_WITHIN_CURRENT_ASSETS", "INFO", "CONSISTENT",
                            "the audited stock is within the spread's current assets", side(r, audit),
                            recordSide("spread of record " + spread.period() + " current assets", ca, spread.currency(), spread.read())));
                }
            }
        }
    }

    private void triangulateOtherLenders(List<Rep> reps, Spread spread, List<Map<String, Object>> tri) {
        Map<String, Double> byCurrency = new TreeMap<>();
        List<String> quotes = new ArrayList<>();
        Rep any = null;
        ReportFinding anyF = null;
        for (Rep r : reps) {
            if (!"OTHER_LENDER_SANCTION".equals(r.report().getReportKind())) continue;
            for (ReportFinding f : r.all("facility")) {
                if (f.getValueNumber() == null) continue;
                byCurrency.merge(f.getCurrency() == null ? "NOT_STATED" : f.getCurrency(), f.getValueNumber(), Double::sum);
                quotes.add("report #" + r.report().getId() + " p." + f.getPage() + ": " + f.getQuote());
                any = r;
                anyF = f;
            }
        }
        if (byCurrency.isEmpty()) return;
        Double debt = spread.get("TOTAL_DEBT");
        String cur = spread.currency();
        Map<String, Object> left = mapOf("source", "other lenders' sanction letters (" + quotes.size() + " facility line(s))",
                "valueByCurrency", byCurrency, "quotes", quotes);
        if (debt == null) {
            tri.add(check("OTHER_LENDERS_VS_DEBT_NOT_STATED", "INFO", "NOT_COMPARABLE",
                    "the spread of record states no total debt to compare other lenders' limits with", left,
                    recordSide("spread of record total debt", null, cur, spread.read())));
            return;
        }
        Double same = cur == null ? null : byCurrency.get(cur.toUpperCase(java.util.Locale.ROOT));
        if (same == null || byCurrency.size() > 1) {
            tri.add(check("OTHER_LENDERS_VS_DEBT_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE",
                    "other lenders' limits are stated in " + String.join(", ", byCurrency.keySet()) + "; the spread in " + cur
                            + " — not added as one unit", left,
                    recordSide("spread of record " + spread.period() + " total debt", debt, cur, spread.read())));
            if (same == null) return;
        }
        boolean flag = same > debt;
        tri.add(check(flag ? "OTHER_LENDER_LIMITS_EXCEED_DEBT" : "OTHER_LENDER_LIMITS_WITHIN_DEBT", flag ? "HIGH" : "INFO",
                flag ? "FLAG" : "CONSISTENT",
                flag ? "other lenders' sanctioned limits (" + cur + " " + Math.round(same) + ") exceed the total debt the spread "
                        + "of record states (" + cur + " " + Math.round(debt) + "): borrowings the balance sheet may not show"
                        : "other lenders' sanctioned limits are within the spread's total debt",
                left, recordSide("spread of record " + spread.period() + " total debt", debt, cur, spread.read())));
    }

    private void triangulateLie(List<Rep> reps, Map<String, Object> policy, List<Map<String, Object>> tri) {
        double limit = num(policy, "projectCostVariancePct");
        for (Rep r : reps) {
            if (!"LIE".equals(r.report().getReportKind())) continue;
            ReportFinding orig = r.first("originalProjectCost");
            ReportFinding rev = r.first("revisedProjectCost");
            if (orig != null && rev != null && orig.getValueNumber() != null && rev.getValueNumber() != null
                    && Objects.equals(orig.getCurrency(), rev.getCurrency()) && orig.getValueNumber() > 0) {
                double pct = round((rev.getValueNumber() - orig.getValueNumber()) / orig.getValueNumber() * 100.0);
                boolean flag = pct > limit;
                tri.add(check(flag ? "PROJECT_COST_OVERRUN" : "PROJECT_COST_WITHIN_THRESHOLD", flag ? "HIGH" : "INFO",
                        flag ? "FLAG" : "CONSISTENT", "the revised project cost is " + pct + "% above the original (threshold "
                                + limit + "%)", side(r, rev), side(r, orig), pct));
            }
            ReportFinding over = r.first("costOverrun");
            if (over != null && over.getValueNumber() != null && over.getValueNumber() > 0) {
                tri.add(check("COST_OVERRUN_STATED", "MEDIUM", "FLAG", "the engineer states a cost overrun", side(r, over), null));
            }
            ReportFinding time = r.first("timeOverrunMonths");
            if (time != null && time.getValueNumber() != null && time.getValueNumber() > 0) {
                tri.add(check("TIME_OVERRUN_STATED", "MEDIUM", "FLAG", "the engineer states a time overrun of "
                        + Math.round(time.getValueNumber()) + " month(s)", side(r, time), null));
            }
            ReportFinding phys = r.first("physicalProgressPct");
            ReportFinding fin = r.first("financialProgressPct");
            if (phys != null && fin != null && phys.getValueNumber() != null && fin.getValueNumber() != null) {
                double gap = round(fin.getValueNumber() - phys.getValueNumber());
                boolean flag = gap > 15;
                tri.add(check(flag ? "SPEND_AHEAD_OF_PROGRESS" : "PROGRESS_CONSISTENT", flag ? "MEDIUM" : "INFO",
                        flag ? "FLAG" : "CONSISTENT", "financial progress is " + gap + " points "
                                + (gap >= 0 ? "ahead of" : "behind") + " physical progress", side(r, fin), side(r, phys), gap));
            }
            for (ReportFinding m : r.all("milestone")) {
                if ("DELAYED".equals(m.getDetail().get("status")) || "AT_RISK".equals(m.getDetail().get("status"))) {
                    tri.add(check("MILESTONE_DELAYED", "MEDIUM", "FLAG", "milestone '" + m.getDetail().get("name") + "' is "
                            + m.getDetail().get("status"), side(r, m), null));
                }
            }
        }
    }

    private void triangulateExternal(LoanApplication app, Spread spread, Map<String, Object> policy,
                                     List<Map<String, Object>> tri) {
        if (app.getCounterpartyRef() == null) return;
        double limit = num(policy, "revenueVariancePct");
        Double revenue = spread.get("REVENUE");
        String cur = spread.currency();
        FinancialDataRecord gst = financialData.current(app.getCounterpartyRef(), ExternalData.Domain.GSTN);
        if (gst != null && "FOUND".equals(gst.getResultStatus()) && gst.getSummary().get("turnoverLatest12Periods") instanceof Map<?, ?> t) {
            Object v = cur == null ? null : t.get(cur);
            Object periods = gst.getSummary().get("turnoverPeriods");
            Map<String, Object> left = mapOf("source", "GSTN returns via " + gst.getProviderCode() + " (licence "
                    + gst.getLicenceReference() + ", fetched " + gst.getFetchedAt() + ")", "value", v,
                    "valueByCurrency", t, "periods", periods, "recordId", gst.getId(),
                    "read", "GET /origination/api/external-data/records/" + gst.getId());
            if (revenue == null || v == null) {
                tri.add(check("GST_TURNOVER_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE", revenue == null
                        ? "the spread of record states no revenue" : "the GST turnover is not in the spread's currency " + cur,
                        left, recordSide("spread of record revenue", revenue, cur, spread.read())));
            } else if (!(periods instanceof Number n) || n.intValue() < 12) {
                tri.add(check("GST_TURNOVER_NOT_ANNUAL", "INFO", "NOT_COMPARABLE",
                        "the GST turnover covers " + periods + " period(s), not twelve — not compared with annual revenue",
                        left, recordSide("spread of record " + spread.period() + " revenue", revenue, cur, spread.read())));
            } else {
                double g = ((Number) v).doubleValue();
                double pct = revenue <= 0 ? 0 : round((g - revenue) / revenue * 100.0);
                boolean flag = Math.abs(pct) > limit;
                tri.add(check(flag ? "GST_TURNOVER_VS_REVENUE_VARIANCE" : "GST_TURNOVER_CONSISTENT", flag ? "HIGH" : "INFO",
                        flag ? "FLAG" : "CONSISTENT", "GST turnover over twelve periods is " + pct + "% "
                                + (pct >= 0 ? "above" : "below") + " the spread's revenue (threshold " + limit + "%)",
                        left, recordSide("spread of record " + spread.period() + " revenue", revenue, cur, spread.read()), pct));
            }
        }
        FinancialDataRecord aa = financialData.current(app.getCounterpartyRef(), ExternalData.Domain.AA);
        if (aa != null && "FOUND".equals(aa.getResultStatus()) && aa.getSummary().get("annualisedCredits") instanceof Number credits) {
            Object aaCur = aa.getSummary().get("currency");
            Map<String, Object> left = mapOf("source", "Account Aggregator statement via " + aa.getProviderCode() + " ("
                            + aa.getSummary().get("fipName") + ", " + aa.getSummary().get("months") + " months, annualised)",
                    "value", credits, "currency", aaCur, "recordId", aa.getId(),
                    "read", "GET /origination/api/external-data/records/" + aa.getId());
            if (revenue == null || cur == null || !cur.equalsIgnoreCase(String.valueOf(aaCur))) {
                tri.add(check("BANK_CREDITS_NOT_COMPARABLE", "INFO", "NOT_COMPARABLE",
                        revenue == null ? "the spread of record states no revenue" : "the statement is not in the spread's currency",
                        left, recordSide("spread of record revenue", revenue, cur, spread.read())));
            } else {
                double c = credits.doubleValue();
                double pct = revenue <= 0 ? 0 : round((c - revenue) / revenue * 100.0);
                boolean flag = pct < -limit;
                tri.add(check(flag ? "BANK_CREDITS_BELOW_REVENUE" : "BANK_CREDITS_CONSISTENT", flag ? "MEDIUM" : "INFO",
                        flag ? "FLAG" : "CONSISTENT", "annualised bank-statement credits are " + pct + "% "
                                + (pct >= 0 ? "above" : "below") + " the spread's revenue (threshold " + limit + "%)",
                        left, recordSide("spread of record " + spread.period() + " revenue", revenue, cur, spread.read()), pct));
            }
        }
    }

    // ============================================================================================ helpers

    private Map<String, Object> policy() {
        Map<String, Object> out = new LinkedHashMap<>();
        Map<String, Object> rec = null;
        try {
            for (OriginationMasterClient.MasterRecordDto r : masters.listActive("REPORT_INTEL_POLICY")) {
                if ("DEFAULT".equals(r.recordKey())) rec = r.payload();
            }
        } catch (Exception ignored) {
            rec = null;
        }
        for (Map.Entry<String, Double> e : new TreeMap<>(DEFAULTS).entrySet()) {
            Object v = rec == null ? null : rec.get(e.getKey());
            out.put(e.getKey(), v instanceof Number n ? n.doubleValue() : e.getValue());
        }
        out.put("source", rec == null ? "BUILT_IN_DEFAULT" : "MASTER");
        return out;
    }

    private static double num(Map<String, Object> policy, String k) {
        Object v = policy.get(k);
        return v instanceof Number n ? n.doubleValue() : DEFAULTS.getOrDefault(k, 10.0);
    }

    private static Map<String, Object> check(String code, String severity, String status, String message,
                                             Map<String, Object> left, Map<String, Object> right) {
        return check(code, severity, status, message, left, right, null);
    }

    private static Map<String, Object> check(String code, String severity, String status, String message,
                                             Map<String, Object> left, Map<String, Object> right, Double pct) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("severity", severity);
        m.put("status", status);
        m.put("message", message);
        if (pct != null) m.put("variancePct", pct);
        m.put("left", left);
        m.put("right", right);
        return m;
    }

    private static Map<String, Object> side(Rep r, ReportFinding f) {
        return mapOf("source", kindLabel(r.report().getReportKind()) + " #" + r.report().getId()
                        + (r.report().getIssuer() == null ? "" : " (" + r.report().getIssuer() + ")"),
                "reportId", r.report().getId(), "fileName", r.report().getFileName(), "findingId", f.getId(),
                "label", f.getLabel(), "value", f.getValueNumber() != null ? f.getValueNumber() : f.getValueText(),
                "currency", f.getCurrency(), "page", f.getPage(), "quote", f.getQuote(), "findingStatus", f.getStatus(),
                "findingSource", f.getSource());
    }

    private static Map<String, Object> chainSide(Rep r, Set<String> links) {
        List<String> quotes = r.all("titleLink").stream().map(f -> "p." + f.getPage() + ": " + f.getQuote()).toList();
        return mapOf("source", kindLabel(r.report().getReportKind()) + " #" + r.report().getId()
                        + (r.report().getIssuer() == null ? "" : " (" + r.report().getIssuer() + ")"),
                "reportId", r.report().getId(), "fileName", r.report().getFileName(), "value", pretty(links), "quotes", quotes);
    }

    private static Map<String, Object> encSide(Rep r) {
        List<String> quotes = new ArrayList<>();
        for (ReportFinding f : r.findings()) {
            if ("encumbrance".equals(f.getFieldKey()) || "noEncumbrance".equals(f.getFieldKey())) {
                quotes.add("p." + f.getPage() + ": " + f.getQuote());
            }
        }
        return mapOf("source", kindLabel(r.report().getReportKind()) + " #" + r.report().getId()
                        + (r.report().getIssuer() == null ? "" : " (" + r.report().getIssuer() + ")"),
                "reportId", r.report().getId(), "fileName", r.report().getFileName(),
                "value", new ArrayList<>(holderSet(r)), "statesNoEncumbrance", r.first("noEncumbrance") != null, "quotes", quotes);
    }

    private static Map<String, Object> recordSide(String source, Object value, String currency, String read) {
        return mapOf("source", source, "value", value, "currency", currency, "read", read);
    }

    private static String collateralLabel(Collateral c) {
        return c.getCollateralType() + " #" + c.getId() + (c.getDescription() == null ? "" : " — " + c.getDescription());
    }

    static String kindLabel(String kind) {
        return switch (kind == null ? "" : kind) {
            case "VALUATION" -> "Valuation report";
            case "LEGAL_TITLE" -> "Legal / title report";
            case "STOCK_AUDIT" -> "Stock audit";
            case "INSPECTION" -> "Inspection report";
            case "LIE" -> "LIE report";
            case "OTHER_LENDER_SANCTION" -> "Sanction letter";
            default -> "Report";
        };
    }

    private static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    static Map<String, Object> mapOf(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }
}
