package com.helix.risk.service;

import com.helix.common.assessment.AssessmentMethodSchema;
import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import static com.helix.common.assessment.AssessmentMethodSchema.BANK_CASH_FLOW;
import static com.helix.common.assessment.AssessmentMethodSchema.BG;
import static com.helix.common.assessment.AssessmentMethodSchema.BILL_DISCOUNTING;
import static com.helix.common.assessment.AssessmentMethodSchema.CASH_BUDGET;
import static com.helix.common.assessment.AssessmentMethodSchema.LC;
import static com.helix.common.assessment.AssessmentMethodSchema.MPBF_I;
import static com.helix.common.assessment.AssessmentMethodSchema.MPBF_II;
import static com.helix.common.assessment.AssessmentMethodSchema.PACKING_CREDIT;
import static com.helix.common.assessment.AssessmentMethodSchema.PROJECTION_Y1;
import static com.helix.common.assessment.AssessmentMethodSchema.SBLC;
import static com.helix.common.assessment.AssessmentMethodSchema.TERM_LOAN;
import static com.helix.common.assessment.AssessmentMethodSchema.TURNOVER;
import static com.helix.common.assessment.AssessmentMethodSchema.VENDOR_DEALER;

/**
 * The FACILITY ASSESSMENT engine (roadmap Theme B1–B3): a pure, deterministic function of the governed
 * ASSESSMENT_METHOD pack and the deal's inputs — the confirmed spread of record, the confirmed projection where a
 * method reads one, the proposed facilities and the analyst's stated facility parameters. No model, no clock, no
 * randomness, no I/O: the same inputs and the same pack always produce byte-identical workings.
 *
 * <h2>Conventions</h2>
 * <ul>
 *   <li>Money is in the record's ONE currency and every money step is rounded half-up to 2 dp; later steps use the
 *       rounded figure, so each working reproduces by hand from the row above it. A debt capacity is rounded DOWN
 *       (never overstated).</li>
 *   <li>Every step declares its own unit (MONEY, FRACTION, DAYS, MONTHS, TIMES, NUMBER); nothing infers a unit from
 *       a name.</li>
 *   <li>A missing input is a stated gap ({@code INPUTS_MISSING}, the input named), never a 0 and never a guess. A
 *       spread line the pack lists in {@code absentMeansZero} (no short-term debt stated = none) is the one
 *       exception, and it is declared in the pack, not here.</li>
 *   <li>Selection is the pack's: the first rule whose facility types, segment, sector and amount band match.</li>
 * </ul>
 */
public final class AssessmentEngine {

    public static final String ENGINE_VERSION = "assessment-engine/1";

    public static final String ASSESSED = "ASSESSED";
    public static final String NO_METHOD = "NO_METHOD";
    public static final String INPUTS_MISSING = "INPUTS_MISSING";

    public static final String MONEY = "MONEY";
    public static final String FRACTION = "FRACTION";
    public static final String DAYS = "DAYS";
    public static final String MONTHS = "MONTHS";
    public static final String TIMES = "TIMES";
    public static final String NUMBER = "NUMBER";
    public static final String DATE = "DATE";
    public static final String TEXT = "TEXT";

    private AssessmentEngine() {
    }

    /**
     * The facility parameters each method reads from the run request (key, label, kind, required). The screen
     * renders its fields from this declaration, so no form hard-codes a method's inputs. {@code ROWS} is a list of
     * objects whose columns are listed in {@code columns}.
     */
    public static final Map<String, List<Map<String, Object>>> PARAMS = params();

    private static Map<String, List<Map<String, Object>>> params() {
        Map<String, List<Map<String, Object>>> m = new LinkedHashMap<>();
        m.put(TURNOVER, List.of());
        m.put(MPBF_I, List.of());
        m.put(MPBF_II, List.of());
        m.put(BANK_CASH_FLOW, List.of());
        m.put(CASH_BUDGET, List.of(spec("openingCash", "Opening cash balance", MONEY, true),
                rows("cashBudget", "Cash budget (one period per row)", List.of(
                        col("period", "Period", TEXT), col("receipts", "Receipts", MONEY), col("payments", "Payments", MONEY)))));
        m.put(PACKING_CREDIT, List.of(spec("annualExportTurnover", "Annual export turnover", MONEY, true),
                spec("cycleDays", "Pre-shipment cycle", DAYS, true),
                spec("exportOrderBook", "Confirmed export orders in hand", MONEY, true)));
        m.put(BILL_DISCOUNTING, List.of(spec("annualCreditSales", "Annual credit sales", MONEY, true),
                spec("receivableDays", "Receivable cycle", DAYS, true)));
        m.put(VENDOR_DEALER, List.of(rows("programme", "Vendors / dealers (one per row)", List.of(
                col("name", "Name", TEXT), col("annualOfftake", "Annual offtake", MONEY), col("creditDays", "Credit period", DAYS)))));
        m.put(LC, List.of(spec("annualPurchases", "Annual purchases under LC", MONEY, true),
                spec("leadTimeDays", "Lead time", DAYS, true), spec("usanceDays", "Usance (0 for sight)", DAYS, true)));
        m.put(BG, List.of(rows("contracts", "Contracts (one per row)", List.of(col("reference", "Contract", TEXT),
                col("contractValue", "Contract value", MONEY), col("bgType", "Guarantee type", TEXT),
                col("bgPct", "Stated guarantee share (optional)", FRACTION)))));
        m.put(SBLC, List.of(rows("obligations", "Backed obligations (one per row)", List.of(
                col("reference", "Obligation", TEXT), col("amount", "Amount", MONEY)))));
        m.put(TERM_LOAN, List.of(spec("moratoriumMonths", "Moratorium", MONTHS, true),
                spec("repaymentOption", "Repayment option (EQUAL / STEP_UP / STRUCTURED / BALLOON)", TEXT, true),
                spec("interestRate", "Interest rate, annual (else the facility's indicative rate)", FRACTION, false),
                spec("stepUp", "Annual step-up (STEP_UP; also compared side by side)", FRACTION, false),
                spec("structuredSchedule", "Structured shares per repayment year, comma-separated (STRUCTURED)", "FRACTION_LIST", false),
                spec("balloonShare", "Final instalment's share of principal (BALLOON)", FRACTION, false),
                spec("projectCost", "Project cost (debt cap)", MONEY, false),
                spec("loanStartDate", "Loan start", DATE, false), spec("dcco", "DCCO", DATE, false),
                spec("revisedDcco", "Revised DCCO", DATE, false), spec("scod", "SCOD", DATE, false)));
        return java.util.Collections.unmodifiableMap(m);
    }

    private static Map<String, Object> spec(String key, String label, String kind, boolean required) {
        Map<String, Object> s = new LinkedHashMap<>();
        s.put("key", key);
        s.put("label", label);
        s.put("kind", kind);
        s.put("required", required);
        return s;
    }

    private static Map<String, Object> rows(String key, String label, List<Map<String, Object>> columns) {
        Map<String, Object> s = spec(key, label, "ROWS", true);
        s.put("columns", columns);
        return s;
    }

    private static Map<String, Object> col(String key, String label, String kind) {
        Map<String, Object> s = new LinkedHashMap<>();
        s.put("key", key);
        s.put("label", label);
        s.put("kind", kind);
        return s;
    }

    // =========================================================================================== inputs

    public record Facility(Long id, String reference, String facilityType, String canonicalType, double amount,
                           String currency, int tenorMonths, Double indicativeRate, boolean primary) {
        boolean isType(java.util.Collection<?> types) {
            for (Object t : types) {
                String s = String.valueOf(t);
                if (s.equalsIgnoreCase(facilityType) || (canonicalType != null && s.equalsIgnoreCase(canonicalType))) {
                    return true;
                }
            }
            return false;
        }
    }

    /** The latest period of the confirmed spread of record. */
    public record Spread(int versionNo, String periodLabel, Map<String, Double> values) {
        String source() {
            return "SPREAD v" + versionNo + " · " + periodLabel;
        }
    }

    /** The confirmed projection version, year 1 first. */
    public record Projection(int versionNo, String templateKey, int templateVersion, List<Map<String, Double>> years) {
        String source(int year) {
            return "PROJECTION v" + versionNo + " · year " + year;
        }
    }

    public record Pack(Long id, String code, int version, Map<String, Object> payload) {
        String source() {
            return "PACK " + code + " v" + version;
        }
    }

    public record Context(String reference, String segment, String sector, String currency, Spread spread,
                          Projection projection, List<Facility> facilities, Map<String, Map<String, Object>> params) {
    }

    /** The method the pack selects for a facility, and why (no figure computed). */
    public record Selection(Facility facility, String method, Map<String, Object> rule, String reason,
                            String amountBasis, Double comparedAmount, List<String> considered) {
    }

    // =========================================================================================== selection

    /** The pack's method per facility, first match wins; {@code method} null when no rule matches. */
    public static List<Selection> select(Pack pack, Context ctx) {
        List<Selection> out = new ArrayList<>();
        double dealTotal = 0;
        for (Facility f : ctx.facilities()) dealTotal += f.amount();
        List<Map<String, Object>> rules = listOfMaps(pack.payload().get("selection"));
        for (Facility f : ctx.facilities()) {
            List<String> considered = new ArrayList<>();
            Selection chosen = null;
            for (Map<String, Object> r : rules) {
                String id = String.valueOf(r.get("id"));
                List<?> types = r.get("facilityTypes") instanceof List<?> l ? l : List.of();
                if (!f.isType(types)) {
                    considered.add(id + ": facility type " + f.facilityType() + " is not in " + HumanText.list(types));
                    continue;
                }
                if (r.get("segments") instanceof List<?> segs && !containsIgnoreCase(segs, ctx.segment())) {
                    considered.add(id + ": segment " + ctx.segment() + " is not in " + HumanText.list(segs));
                    continue;
                }
                if (r.get("sectors") instanceof List<?> secs && !containsIgnoreCase(secs, ctx.sector())) {
                    considered.add(id + ": sector " + ctx.sector() + " is not in " + HumanText.list(secs));
                    continue;
                }
                String basis = r.get("amountBasis") == null ? AssessmentMethodSchema.FACILITY
                        : String.valueOf(r.get("amountBasis"));
                double amount = AssessmentMethodSchema.DEAL_TOTAL.equals(basis) ? dealTotal : f.amount();
                String what = AssessmentMethodSchema.DEAL_TOTAL.equals(basis) ? "deal total" : "facility amount";
                Double min = num(r.get("minAmount"));
                Double max = num(r.get("maxAmount"));
                if (min != null && amount < min) {
                    considered.add(id + ": " + what + " " + money(amount, ctx.currency()) + " is below "
                            + money(min, ctx.currency()));
                    continue;
                }
                if (max != null && amount >= max) {
                    considered.add(id + ": " + what + " " + money(amount, ctx.currency()) + " is not below "
                            + money(max, ctx.currency()));
                    continue;
                }
                List<String> why = new ArrayList<>();
                why.add("facility type " + f.facilityType() + " is in " + HumanText.list(types));
                if (r.get("segments") instanceof List<?> segs) why.add("segment " + ctx.segment() + " is in " + HumanText.list(segs));
                if (r.get("sectors") instanceof List<?> secs) why.add("sector " + ctx.sector() + " is in " + HumanText.list(secs));
                if (min != null) why.add(what + " " + money(amount, ctx.currency()) + " is at or above " + money(min, ctx.currency()));
                if (max != null) why.add(what + " " + money(amount, ctx.currency()) + " is below " + money(max, ctx.currency()));
                chosen = new Selection(f, String.valueOf(r.get("method")), r,
                        "Rule " + id + " (first match): " + HumanText.list(why), basis,
                        (min != null || max != null) ? amount : null, List.copyOf(considered));
                break;
            }
            out.add(chosen != null ? chosen : new Selection(f, null, null,
                    "No ASSESSMENT_METHOD rule selects a method for facility type " + f.facilityType(),
                    null, null, List.copyOf(considered)));
        }
        return out;
    }

    /** The facilities whose selected method reads the confirmed projection. */
    public static List<Selection> needingProjection(Pack pack, List<Selection> selections) {
        Map<String, Object> methods = mapOf(pack.payload().get("methods"));
        List<Selection> out = new ArrayList<>();
        for (Selection s : selections) {
            if (s.method() != null && AssessmentMethodSchema.usesProjection(mapOf(methods.get(s.method())), s.method())) {
                out.add(s);
            }
        }
        return out;
    }

    // =========================================================================================== run

    /** The full assessment: per facility the method, its selection reason, inputs, workings and result. */
    public static Map<String, Object> run(Pack pack, Context ctx) {
        Map<String, Object> payload = pack.payload();
        Map<String, Object> methods = mapOf(payload.get("methods"));
        List<Map<String, Object>> rows = new ArrayList<>();
        int assessed = 0;
        boolean complete = true;
        double totalAssessed = 0, totalRequested = 0;
        List<String> notAssessed = new ArrayList<>();
        for (Selection sel : select(pack, ctx)) {
            Facility f = sel.facility();
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityId", f.id());
            row.put("facilityRef", f.reference());
            row.put("facilityType", f.facilityType());
            row.put("canonicalType", f.canonicalType());
            row.put("primary", f.primary());
            row.put("requestedAmount", r2(f.amount()));
            row.put("currency", ctx.currency());
            row.put("tenorMonths", f.tenorMonths());
            row.put("method", sel.method());
            row.put("family", sel.method() == null ? null : AssessmentMethodSchema.FAMILY.get(sel.method()));
            Map<String, Object> selection = new LinkedHashMap<>();
            selection.put("ruleId", sel.rule() == null ? null : sel.rule().get("id"));
            selection.put("rulePolicyRef", sel.rule() == null ? null : sel.rule().get("policyRef"));
            selection.put("reason", sel.reason());
            selection.put("amountBasis", sel.amountBasis());
            selection.put("comparedAmount", sel.comparedAmount() == null ? null : r2(sel.comparedAmount()));
            selection.put("rulesNotMatched", sel.considered());
            row.put("selection", selection);
            if (sel.method() == null) {
                row.put("status", NO_METHOD);
                row.put("assessedLimit", null);
                row.put("variance", null);
                row.put("policyRefs", List.of());
                notAssessed.add(f.reference() + " (" + f.facilityType() + "): no rule selects a method");
                rows.add(row);
                continue;
            }
            Map<String, Object> params = mapOf(methods.get(sel.method()));
            List<String> policyRefs = new ArrayList<>();
            addIfText(policyRefs, sel.rule().get("policyRef"));
            addIfText(policyRefs, params.get("policyRef"));
            addIfText(policyRefs, payload.get("policyRef"));
            row.put("policyRefs", policyRefs);
            Sheet s = new Sheet();
            Map<String, Object> fp = ctx.params().getOrDefault(f.reference(), Map.of());
            Double limit = switch (sel.method()) {
                case TURNOVER -> turnover(pack, ctx, params, s);
                case MPBF_I -> mpbf(pack, ctx, params, s, false);
                case MPBF_II -> mpbf(pack, ctx, params, s, true);
                case CASH_BUDGET -> cashBudget(pack, params, fp, s);
                case BANK_CASH_FLOW -> bankCashFlow(pack, ctx, f, params, s);
                case PACKING_CREDIT -> packingCredit(pack, params, fp, s);
                case BILL_DISCOUNTING -> billDiscounting(pack, params, fp, s);
                case VENDOR_DEALER -> vendorDealer(pack, ctx, params, fp, s);
                case LC -> letterOfCredit(pack, params, fp, s);
                case BG -> bankGuarantee(pack, params, fp, s);
                case SBLC -> standby(pack, params, fp, s);
                case TERM_LOAN -> termLoan(pack, ctx, f, params, fp, s, row);
                default -> {
                    s.missing.add("method " + sel.method() + " has no engine");
                    yield null;
                }
            };
            row.put("inputs", s.inputs);
            row.put("workings", s.steps);
            row.put("breaches", s.breaches);
            row.put("warnings", s.warnings);
            row.put("missingInputs", s.missing);
            if (!s.missing.isEmpty() || limit == null) {
                row.put("status", INPUTS_MISSING);
                row.put("assessedLimit", null);
                row.put("variance", null);
                complete = false;
                notAssessed.add(f.reference() + " (" + sel.method() + "): " + HumanText.list(s.missing));
            } else {
                double lim = r2(limit);
                row.put("status", ASSESSED);
                row.put("assessedLimit", lim);
                row.put("variance", r2(lim - r2(f.amount())));
                row.put("varianceBasis", "assessed limit − requested amount (" + ctx.currency() + ")");
                assessed++;
                totalAssessed = r2(totalAssessed + lim);
                totalRequested = r2(totalRequested + r2(f.amount()));
            }
            if (s.cashMargin != null) row.put("cashMargin", s.cashMargin);
            rows.add(row);
        }
        Map<String, Object> totals = new LinkedHashMap<>();
        totals.put("currency", ctx.currency());
        totals.put("basis", "SINGLE_CURRENCY");
        totals.put("assessedFacilities", assessed);
        totals.put("facilities", rows.size());
        totals.put("totalAssessed", assessed == 0 ? null : totalAssessed);
        totals.put("totalRequested", assessed == 0 ? null : totalRequested);
        totals.put("totalVariance", assessed == 0 ? null : r2(totalAssessed - totalRequested));
        totals.put("totalsBasis", "the assessed facilities only (a facility with no method or a missing input is left out, never counted as 0)");
        totals.put("notAssessed", notAssessed);

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("engineVersion", ENGINE_VERSION);
        out.put("deterministic", true);
        out.put("modelCall", false);
        out.put("advisory", true);
        out.put("currency", ctx.currency());
        out.put("moneyBasis", "SINGLE_CURRENCY");
        Map<String, Object> packView = new LinkedHashMap<>();
        packView.put("id", pack.id());
        packView.put("code", pack.code());
        packView.put("version", pack.version());
        packView.put("illustrative", Boolean.TRUE.equals(payload.get("illustrative")));
        packView.put("policyRef", payload.get("policyRef"));
        out.put("pack", packView);
        out.put("complete", complete);
        out.put("facilities", rows);
        out.put("totals", totals);
        out.put("conventions", List.of(
                "Money is " + ctx.currency() + ", each money step rounded half-up to 2 dp and carried rounded to the next step",
                "A debt capacity is rounded down to 2 dp",
                "A missing input is named and the facility is INPUTS_MISSING — never read as 0",
                "Fractions are decimals (0.25 = 25%)"));
        return out;
    }

    // =========================================================================================== B1

    /** Turnover method (Nayak): requirement r × T; the higher of the borrower margin m × T and the actual NWC is deducted. */
    private static Double turnover(Pack pack, Context ctx, Map<String, Object> p, Sheet s) {
        String basis = String.valueOf(p.get("turnoverBasis"));
        Map<String, Double> vars = basisValues(ctx, basis);
        String src = basisSource(ctx, basis);
        double req = num(p.get("requirementOfTurnover"));
        double mar = num(p.get("marginOfTurnover"));
        s.input("requirementOfTurnover", "Working-capital requirement as a share of turnover", req, FRACTION, pack.source());
        s.input("marginOfTurnover", "Minimum borrower margin as a share of turnover", mar, FRACTION, pack.source());
        Double t = definition(pack, "TURNOVER", vars, src, s);
        boolean deduct = Boolean.TRUE.equals(p.get("deductActualNwc"));
        Double nwc = deduct ? definition(pack, "NWC", ctx.spread().values(), ctx.spread().source(), s) : null;
        if (t == null || (deduct && nwc == null)) return null;
        double a = s.step("A", "Working-capital requirement", "TURNOVER × requirementOfTurnover", t * req, MONEY);
        double b = s.step("B", "Minimum borrower margin", "TURNOVER × marginOfTurnover", t * mar, MONEY);
        double c;
        if (deduct) {
            c = s.step("C", "Margin deducted", "MAX(B, NWC actual)", Math.max(b, nwc), MONEY);
        } else {
            c = s.step("C", "Margin deducted", "B", b, MONEY);
        }
        return s.step("LIMIT", "Assessed limit (permissible bank finance)", "MAX(0, A − C)", Math.max(0, a - c), MONEY);
    }

    /** MPBF (Tandon) method I (margin on the gap) or II (margin on current assets), capped at the actual NWC where the pack says so. */
    private static Double mpbf(Pack pack, Context ctx, Map<String, Object> p, Sheet s, boolean methodII) {
        String basis = String.valueOf(p.get("basis"));
        Map<String, Double> vars = basisValues(ctx, basis);
        String src = basisSource(ctx, basis);
        String marginKey = methodII ? "marginOnCurrentAssets" : "marginOnWcg";
        double margin = num(p.get(marginKey));
        s.input(marginKey, methodII ? "Margin as a share of current assets" : "Margin as a share of the working-capital gap",
                margin, FRACTION, pack.source());
        Double tca = definition(pack, "TCA", vars, src, s);
        Double ocl = definition(pack, "OCL", vars, src, s);
        boolean cap = Boolean.TRUE.equals(p.get("capAtActualNwc"));
        Double nwc = cap ? definition(pack, "NWC", vars, src, s) : null;
        if (tca == null || ocl == null || (cap && nwc == null)) return null;
        double wcg = s.step("WCG", "Working-capital gap", "TCA − OCL", tca - ocl, MONEY);
        double req = methodII
                ? s.step("MARGIN", "Required margin (25% of current assets in Tandon II)", "TCA × marginOnCurrentAssets", tca * margin, MONEY)
                : s.step("MARGIN", "Required margin (on the working-capital gap)", "WCG × marginOnWcg", wcg * margin, MONEY);
        double item7 = s.step("ITEM_7", "Gap less the required margin", "WCG − MARGIN", wcg - req, MONEY);
        double mp;
        if (cap) {
            double item8 = s.step("ITEM_8", "Gap less the actual NWC", "WCG − NWC", wcg - nwc, MONEY);
            mp = s.step("MPBF", "Maximum permissible bank finance", "MIN(ITEM_7, ITEM_8)", Math.min(item7, item8), MONEY);
            if (nwc < req) {
                s.warn("NWC_BELOW_REQUIRED_MARGIN", "The actual NWC " + money(nwc, ctx.currency())
                        + " is below the required margin " + money(req, ctx.currency()) + " (a margin shortfall)");
            }
        } else {
            mp = s.step("MPBF", "Maximum permissible bank finance", "ITEM_7", item7, MONEY);
        }
        return s.step("LIMIT", "Assessed limit", "MAX(0, MPBF)", Math.max(0, mp), MONEY);
    }

    /** Cash budget: the peak cumulative deficit of the stated budget, less the pack's margin. */
    private static Double cashBudget(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double margin = num(p.get("margin"));
        int minPeriods = (int) Math.round(num(p.get("minimumPeriods")));
        s.input("margin", "Margin on the peak deficit", margin, FRACTION, pack.source());
        Double opening = s.money(fp, "openingCash", "Opening cash balance");
        List<Map<String, Object>> budget = listOfMaps(fp.get("cashBudget"));
        if (budget.size() < minPeriods) {
            s.missing.add("cashBudget: " + budget.size() + " period(s) stated, the pack requires at least " + minPeriods);
        }
        List<double[]> flows = new ArrayList<>();
        List<String> labels = new ArrayList<>();
        int i = 0;
        for (Map<String, Object> row : budget) {
            i++;
            String label = row.get("period") == null ? "period " + i : String.valueOf(row.get("period"));
            Double rc = nonNegative(row.get("receipts"));
            Double py = nonNegative(row.get("payments"));
            if (rc == null || py == null) {
                s.missing.add("cashBudget[" + label + "]: receipts and payments are required (amounts, 0 or more)");
                continue;
            }
            s.input("cashBudget." + label + ".receipts", label + " receipts", r2(rc), MONEY, "RUN_REQUEST");
            s.input("cashBudget." + label + ".payments", label + " payments", r2(py), MONEY, "RUN_REQUEST");
            flows.add(new double[]{r2(rc), r2(py)});
            labels.add(label);
        }
        if (opening == null || !s.missing.isEmpty()) return null;
        double cum = opening;
        double peak = 0;
        String peakAt = null;
        for (int k = 0; k < flows.size(); k++) {
            String label = labels.get(k);
            double net = s.step("NET_" + (k + 1), label + " net cash flow", "receipts − payments", flows.get(k)[0] - flows.get(k)[1], MONEY);
            cum = s.step("CUM_" + (k + 1), label + " cumulative position", k == 0 ? "openingCash + NET_1" : "CUM_" + k + " + NET_" + (k + 1), cum + net, MONEY);
            if (-cum > peak) {
                peak = r2(-cum);
                peakAt = label;
            }
        }
        double pk = s.step("PEAK_DEFICIT", "Peak cumulative deficit" + (peakAt == null ? " (none: the budget never goes negative)" : " (" + peakAt + ")"),
                "MAX(0, −MIN(CUM_k))", peak, MONEY);
        return s.step("LIMIT", "Assessed limit", "PEAK_DEFICIT × (1 − margin)", pk * (1 - margin), MONEY);
    }

    /** The bank-specific cash-flow hook: the pack's own steps, evaluated in order, then its limit formula. */
    private static Double bankCashFlow(Pack pack, Context ctx, Facility f, Map<String, Object> p, Sheet s) {
        Map<String, Double> vars = new LinkedHashMap<>(ctx.spread().values());
        Map<String, String> sources = new LinkedHashMap<>();
        for (String k : ctx.spread().values().keySet()) sources.put(k, ctx.spread().source());
        Map<String, Object> defs = mapOf(pack.payload().get("definitions"));
        for (var e : defs.entrySet()) {
            Double v = evalPresent(String.valueOf(e.getValue()), ctx.spread().values(), absentZero(pack), ctx.spread().source(), null);
            if (v != null) {
                vars.put(e.getKey(), r2(v));
                sources.put(e.getKey(), "definition " + e.getKey() + " = " + e.getValue() + " over " + ctx.spread().source());
            }
        }
        if (ctx.projection() != null && !ctx.projection().years().isEmpty()) {
            for (var e : ctx.projection().years().get(0).entrySet()) {
                vars.put(AssessmentMethodSchema.PROJECTION_PREFIX + e.getKey(), e.getValue());
                sources.put(AssessmentMethodSchema.PROJECTION_PREFIX + e.getKey(), ctx.projection().source(1));
            }
        }
        for (var e : mapOf(p.get("variables")).entrySet()) {
            vars.put(e.getKey(), num(e.getValue()));
            sources.put(e.getKey(), pack.source());
            s.input(e.getKey(), "Pack variable " + e.getKey(), num(e.getValue()), NUMBER, pack.source());
        }
        vars.put(AssessmentMethodSchema.REQUESTED_AMOUNT, r2(f.amount()));
        sources.put(AssessmentMethodSchema.REQUESTED_AMOUNT, "FACILITY " + f.reference());
        Set<String> zero = absentZero(pack);
        List<String> referenced = new ArrayList<>();
        for (String formula : AssessmentMethodSchema.bankFormulas(p)) {
            for (String id : FormulaEvaluator.analyse(formula).identifiers()) {
                if (!referenced.contains(id)) referenced.add(id);
            }
        }
        Set<String> stepKeys = new LinkedHashSet<>();
        for (Map<String, Object> st : listOfMaps(p.get("steps"))) stepKeys.add(String.valueOf(st.get("key")));
        for (String id : referenced) {
            if (stepKeys.contains(id) || mapOf(p.get("variables")).containsKey(id)) continue;
            if (!vars.containsKey(id)) {
                if (zero.contains(id)) continue;
                s.missing.add(id + " (" + (id.startsWith(AssessmentMethodSchema.PROJECTION_PREFIX)
                        ? "confirmed projection year 1" : ctx.spread().source()) + ")");
            } else if (!AssessmentMethodSchema.REQUESTED_AMOUNT.equals(id)) {
                s.input(id, id, vars.get(id), MONEY, sources.get(id));
            }
        }
        if (!s.missing.isEmpty()) return null;
        for (Map<String, Object> st : listOfMaps(p.get("steps"))) {
            String key = String.valueOf(st.get("key"));
            String unit = "NUMBER".equals(st.get("unit")) ? NUMBER : MONEY;
            double v = s.step(key, String.valueOf(st.get("label")), String.valueOf(st.get("formula")),
                    FormulaEvaluator.eval(String.valueOf(st.get("formula")), vars), unit);
            vars.put(key, v);
        }
        return s.step("LIMIT", "Assessed limit (bank formula)", String.valueOf(p.get("limitFormula")),
                FormulaEvaluator.eval(String.valueOf(p.get("limitFormula")), vars), MONEY);
    }

    // =========================================================================================== B2 trade

    /** Packing credit: export turnover over the (capped) pre-shipment cycle, less margin, capped by the order book. */
    private static Double packingCredit(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double margin = num(p.get("margin"));
        int maxCycle = (int) Math.round(num(p.get("maxCycleDays")));
        s.input("margin", "Margin", margin, FRACTION, pack.source());
        s.input("maxCycleDays", "Longest pre-shipment cycle financed", maxCycle, DAYS, pack.source());
        Double et = s.money(fp, "annualExportTurnover", "Annual export turnover");
        Integer cycle = s.days(fp, "cycleDays", "Pre-shipment cycle");
        Double orders = s.money(fp, "exportOrderBook", "Confirmed export orders in hand");
        if (et == null || cycle == null || orders == null) return null;
        int used = Math.min(cycle, maxCycle);
        if (cycle > maxCycle) s.warn("CYCLE_CAPPED", "The stated cycle of " + cycle + " days is capped at the pack's " + maxCycle);
        s.step("CYCLE", "Cycle financed", "MIN(cycleDays, maxCycleDays)", used, DAYS);
        double req = s.step("REQUIREMENT", "Pre-shipment requirement", "annualExportTurnover × CYCLE / 365", et * used / 365.0, MONEY);
        double onCycle = s.step("ON_CYCLE", "Requirement less margin", "REQUIREMENT × (1 − margin)", req * (1 - margin), MONEY);
        double cap = s.step("ORDER_CAP", "Order-backed cap", "exportOrderBook × (1 − margin)", orders * (1 - margin), MONEY);
        return s.step("LIMIT", "Assessed limit", "MIN(ON_CYCLE, ORDER_CAP)", Math.min(onCycle, cap), MONEY);
    }

    /** Bill discounting: credit sales over the (capped) receivable cycle, less margin. */
    private static Double billDiscounting(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double margin = num(p.get("margin"));
        int maxUsance = (int) Math.round(num(p.get("maxUsanceDays")));
        s.input("margin", "Margin", margin, FRACTION, pack.source());
        s.input("maxUsanceDays", "Longest usance financed", maxUsance, DAYS, pack.source());
        Double sales = s.money(fp, "annualCreditSales", "Annual credit sales");
        Integer days = s.days(fp, "receivableDays", "Receivable cycle");
        if (sales == null || days == null) return null;
        int used = Math.min(days, maxUsance);
        if (days > maxUsance) s.warn("CYCLE_CAPPED", "The stated receivable cycle of " + days + " days is capped at the pack's " + maxUsance);
        s.step("USANCE", "Usance financed", "MIN(receivableDays, maxUsanceDays)", used, DAYS);
        double req = s.step("REQUIREMENT", "Receivables to be financed", "annualCreditSales × USANCE / 365", sales * used / 365.0, MONEY);
        return s.step("LIMIT", "Assessed limit", "REQUIREMENT × (1 − margin)", req * (1 - margin), MONEY);
    }

    /** Vendor / dealer programme: each counterparty's offtake over its (capped) credit period, capped per counterparty. */
    private static Double vendorDealer(Pack pack, Context ctx, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double margin = num(p.get("margin"));
        int maxDays = (int) Math.round(num(p.get("maxCreditDays")));
        double perCap = num(p.get("perCounterpartyCap"));
        s.input("margin", "Margin", margin, FRACTION, pack.source());
        s.input("maxCreditDays", "Longest credit period financed", maxDays, DAYS, pack.source());
        s.input("perCounterpartyCap", "Cap per vendor / dealer", perCap, MONEY, pack.source());
        List<Map<String, Object>> programme = listOfMaps(fp.get("programme"));
        if (programme.isEmpty()) s.missing.add("programme: at least one vendor / dealer {name, annualOfftake, creditDays}");
        Double anchorCap = null;
        Double share = num(p.get("programmeCapOfAnchorTurnover"));
        Double turnover = null;
        if (share != null) {
            turnover = definition(pack, "TURNOVER", ctx.spread().values(), ctx.spread().source(), s);
        }
        List<double[]> parts = new ArrayList<>();
        List<String> names = new ArrayList<>();
        int i = 0;
        for (Map<String, Object> e : programme) {
            i++;
            String name = e.get("name") == null ? "counterparty " + i : String.valueOf(e.get("name"));
            Double off = nonNegative(e.get("annualOfftake"));
            Double cd = nonNegative(e.get("creditDays"));
            if (off == null || cd == null || cd != Math.rint(cd)) {
                s.missing.add("programme[" + name + "]: annualOfftake (amount) and creditDays (whole days) are required");
                continue;
            }
            s.input("programme." + name + ".annualOfftake", name + " annual offtake", r2(off), MONEY, "RUN_REQUEST");
            s.input("programme." + name + ".creditDays", name + " credit period", (int) Math.round(cd), DAYS, "RUN_REQUEST");
            parts.add(new double[]{r2(off), cd});
            names.add(name);
        }
        if (!s.missing.isEmpty()) return null;
        double total = 0;
        for (int k = 0; k < parts.size(); k++) {
            String n = names.get(k);
            int days = (int) Math.min(parts.get(k)[1], maxDays);
            if (parts.get(k)[1] > maxDays) s.warn("CYCLE_CAPPED", n + ": the credit period of " + (int) parts.get(k)[1] + " days is capped at " + maxDays);
            double need = s.step("NEED_" + (k + 1), n + " requirement", "annualOfftake × MIN(creditDays, maxCreditDays) / 365 × (1 − margin)",
                    parts.get(k)[0] * days / 365.0 * (1 - margin), MONEY);
            double lim = s.step("LIMIT_" + (k + 1), n + " limit", "MIN(NEED_" + (k + 1) + ", perCounterpartyCap)", Math.min(need, perCap), MONEY);
            total = r2(total + lim);
        }
        double prog = s.step("PROGRAMME", "Programme total", "Σ LIMIT_k", total, MONEY);
        if (share != null) {
            anchorCap = s.step("ANCHOR_CAP", "Programme cap on the anchor's turnover", "TURNOVER × programmeCapOfAnchorTurnover",
                    turnover * share, MONEY);
            return s.step("LIMIT", "Assessed programme limit", "MIN(PROGRAMME, ANCHOR_CAP)", Math.min(prog, anchorCap), MONEY);
        }
        return s.step("LIMIT", "Assessed programme limit", "PROGRAMME", prog, MONEY);
    }

    // =========================================================================================== B2 non-fund

    /** LC: purchases over lead time + (capped) usance; the cash margin is reported, not deducted (it is security). */
    private static Double letterOfCredit(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double cm = num(p.get("cashMargin"));
        int maxUsance = (int) Math.round(num(p.get("maxUsanceDays")));
        s.input("cashMargin", "Cash margin", cm, FRACTION, pack.source());
        s.input("maxUsanceDays", "Longest usance", maxUsance, DAYS, pack.source());
        Double purchases = s.money(fp, "annualPurchases", "Annual purchases under LC");
        Integer lead = s.days(fp, "leadTimeDays", "Lead time (LC opening to receipt of goods)");
        Integer usance = s.days(fp, "usanceDays", "Usance (0 for a sight LC)");
        if (purchases == null || lead == null || usance == null) return null;
        int used = Math.min(usance, maxUsance);
        if (usance > maxUsance) s.warn("USANCE_CAPPED", "The stated usance of " + usance + " days is capped at the pack's " + maxUsance);
        int cycle = (int) s.step("CYCLE", "LC cycle", "leadTimeDays + MIN(usanceDays, maxUsanceDays)", lead + used, DAYS);
        double lim = s.step("LIMIT", "Assessed LC limit", "annualPurchases × CYCLE / 365", purchases * cycle / 365.0, MONEY);
        s.cashMargin = s.step("CASH_MARGIN", "Cash margin to be held (security, not deducted)", "LIMIT × cashMargin", lim * cm, MONEY);
        return lim;
    }

    /** BG: each contract's guarantee (the contract's stated percentage, else the pack's by type); cash margin by type. */
    private static Double bankGuarantee(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        Map<String, Object> pct = mapOf(p.get("bgPctByType"));
        Map<String, Object> cmt = mapOf(p.get("cashMarginByType"));
        List<Map<String, Object>> contracts = listOfMaps(fp.get("contracts"));
        if (contracts.isEmpty()) s.missing.add("contracts: at least one {reference, contractValue, bgType[, bgPct]}");
        List<Object[]> rows = new ArrayList<>();
        int i = 0;
        for (Map<String, Object> c : contracts) {
            i++;
            String ref = c.get("reference") == null ? "contract " + i : String.valueOf(c.get("reference"));
            Double value = nonNegative(c.get("contractValue"));
            String type = c.get("bgType") == null ? null : String.valueOf(c.get("bgType")).toUpperCase(Locale.ROOT);
            if (value == null || type == null || !AssessmentMethodSchema.BG_TYPES.contains(type)) {
                s.missing.add("contracts[" + ref + "]: contractValue (amount) and bgType ("
                        + HumanText.list(AssessmentMethodSchema.BG_TYPES) + ") are required");
                continue;
            }
            Double stated = num(c.get("bgPct"));
            Double share;
            String shareSrc;
            if (stated != null) {
                if (stated <= 0 || stated > 1) {
                    s.missing.add("contracts[" + ref + "].bgPct must be a decimal fraction (0, 1]");
                    continue;
                }
                share = stated;
                shareSrc = "RUN_REQUEST (the contract's stated percentage)";
            } else if (pct.get(type) != null) {
                share = num(pct.get(type));
                shareSrc = pack.source() + " (bgPctByType." + type + ")";
            } else {
                s.missing.add("contracts[" + ref + "]: the pack states no guarantee percentage for " + type
                        + " and the contract states none");
                continue;
            }
            s.input("contracts." + ref + ".contractValue", ref + " contract value (" + type + ")", r2(value), MONEY, "RUN_REQUEST");
            s.input("contracts." + ref + ".bgPct", ref + " guarantee share", share, FRACTION, shareSrc);
            double margin = cmt.get(type) == null ? 0.0 : num(cmt.get(type));
            rows.add(new Object[]{ref, r2(value), share, margin, type});
        }
        if (!s.missing.isEmpty()) return null;
        double total = 0, cash = 0;
        for (int k = 0; k < rows.size(); k++) {
            Object[] r = rows.get(k);
            double amt = s.step("BG_" + (k + 1), r[0] + " guarantee (" + r[4] + ")", "contractValue × bgPct", (double) r[1] * (double) r[2], MONEY);
            double m = s.step("MARGIN_" + (k + 1), r[0] + " cash margin", "BG_" + (k + 1) + " × cashMarginByType." + r[4]
                    + (cmt.get(r[4]) == null ? " (the pack states none: 0)" : ""), amt * (double) r[3], MONEY);
            total = r2(total + amt);
            cash = r2(cash + m);
        }
        s.cashMargin = s.step("CASH_MARGIN", "Cash margin to be held (security, not deducted)", "Σ MARGIN_k", cash, MONEY);
        return s.step("LIMIT", "Assessed BG limit", "Σ BG_k", total, MONEY);
    }

    /** SBLC: the backed obligations plus the pack's interest cover; cash margin reported. */
    private static Double standby(Pack pack, Map<String, Object> p, Map<String, Object> fp, Sheet s) {
        double cover = num(p.get("interestCover"));
        double cm = num(p.get("cashMargin"));
        s.input("interestCover", "Interest and charges cover on the backed obligation", cover, FRACTION, pack.source());
        s.input("cashMargin", "Cash margin", cm, FRACTION, pack.source());
        List<Map<String, Object>> obligations = listOfMaps(fp.get("obligations"));
        if (obligations.isEmpty()) s.missing.add("obligations: at least one {reference, amount} the SBLC backs");
        List<Object[]> rows = new ArrayList<>();
        int i = 0;
        for (Map<String, Object> o : obligations) {
            i++;
            String ref = o.get("reference") == null ? "obligation " + i : String.valueOf(o.get("reference"));
            Double amt = nonNegative(o.get("amount"));
            if (amt == null) {
                s.missing.add("obligations[" + ref + "].amount is required (an amount)");
                continue;
            }
            s.input("obligations." + ref + ".amount", ref + " backed obligation", r2(amt), MONEY, "RUN_REQUEST");
            rows.add(new Object[]{ref, r2(amt)});
        }
        if (!s.missing.isEmpty()) return null;
        double total = 0;
        for (int k = 0; k < rows.size(); k++) {
            double v = s.step("SBLC_" + (k + 1), rows.get(k)[0] + " covered amount", "amount × (1 + interestCover)",
                    (double) rows.get(k)[1] * (1 + cover), MONEY);
            total = r2(total + v);
        }
        double lim = s.step("LIMIT", "Assessed SBLC limit", "Σ SBLC_k", total, MONEY);
        s.cashMargin = s.step("CASH_MARGIN", "Cash margin to be held (security, not deducted)", "LIMIT × cashMargin", lim * cm, MONEY);
        return lim;
    }

    // =========================================================================================== B3 term

    /** One repayment schedule, aggregated per loan year. */
    record Schedule(String option, double principalBase, double capitalisedInterest, int[] blockMonths,
                    double[] blockPrincipal, double[] principal, double[] interest, double[] opening, double[] closing) {
        int years() {
            return principal.length;
        }

        double debtService(int y) {
            return r2(principal[y] + interest[y]);
        }

        /** Final block's share of the principal base, and whether it is a balloon by the pack's multiple. */
        double finalShare() {
            return principalBase <= 0 ? 0 : blockPrincipal[blockPrincipal.length - 1] / principalBase;
        }

        boolean balloon(double multiple) {
            int nb = blockPrincipal.length;
            if (nb < 2) return false;
            double last = blockPrincipal[nb - 1] / blockMonths[nb - 1];
            double others = 0;
            for (int j = 0; j < nb - 1; j++) others += blockPrincipal[j] / blockMonths[j];
            others /= (nb - 1);
            return last > multiple * others + 1e-9;
        }
    }

    static Schedule schedule(double p, int tenor, int moratorium, double rate, String option, double stepUp,
                             List<Double> structured, double balloonShare, boolean capitalise) {
        int r = tenor - moratorium;
        int nb = (r + 11) / 12;
        int[] bm = new int[nb];
        for (int j = 0; j < nb; j++) bm[j] = j < nb - 1 ? 12 : r - 12 * (nb - 1);
        int years = (tenor + 11) / 12;
        double[] principal = new double[years], interest = new double[years], opening = new double[years], closing = new double[years];
        double monthly = rate / 12.0;
        double bal = p;
        double idc = 0;
        for (int m = 1; m <= moratorium; m++) {
            int y = (m - 1) / 12;
            if ((m - 1) % 12 == 0) opening[y] = bal;
            double i = bal * monthly;
            if (capitalise) {
                bal += i;
                idc += i;
            } else {
                interest[y] += i;
            }
            closing[y] = bal;
        }
        double pb = bal;
        double[] bp = new double[nb];
        switch (option) {
            case "STEP_UP" -> {
                double w = 0;
                for (int j = 0; j < nb; j++) w += Math.pow(1 + stepUp, j) * bm[j];
                for (int j = 0; j < nb; j++) bp[j] = pb * Math.pow(1 + stepUp, j) * bm[j] / w;
            }
            case "STRUCTURED" -> {
                for (int j = 0; j < nb; j++) bp[j] = pb * structured.get(j);
            }
            case "BALLOON" -> {
                for (int j = 0; j < nb; j++) bp[j] = pb * (1 - balloonShare) * bm[j] / r;
                bp[nb - 1] += pb * balloonShare;
            }
            default -> {
                for (int j = 0; j < nb; j++) bp[j] = pb * bm[j] / r;
            }
        }
        for (int m = moratorium + 1; m <= tenor; m++) {
            int y = (m - 1) / 12;
            if ((m - 1) % 12 == 0) opening[y] = bal;
            int j = (m - moratorium - 1) / 12;
            double pm = bp[j] / bm[j];
            interest[y] += bal * monthly;
            principal[y] += pm;
            bal -= pm;
            closing[y] = Math.abs(bal) < 1e-6 ? 0 : bal;
        }
        for (int y = 0; y < years; y++) {
            principal[y] = r2(principal[y]);
            interest[y] = r2(interest[y]);
            opening[y] = r2(opening[y]);
            closing[y] = r2(closing[y]);
        }
        return new Schedule(option, r2(pb), r2(idc), bm, bp, principal, interest, opening, closing);
    }

    /** CFADS and existing debt service per projection year, or null for a year the projection does not reach. */
    record YearCash(Double cfads, Double existing, Double revenue, Double ebitda) {
    }

    private static Double termLoan(Pack pack, Context ctx, Facility f, Map<String, Object> p, Map<String, Object> fp, Sheet s,
                                   Map<String, Object> row) {
        double minDscr = num(p.get("minDscr"));
        double minAvg = num(p.get("minAverageDscr"));
        boolean capitalise = "CAPITALISED".equals(p.get("interestDuringMoratorium"));
        double multiple = num(p.get("balloonDetectionMultiple"));
        String cfadsF = String.valueOf(p.get("cfadsFormula"));
        String exF = String.valueOf(p.get("existingDebtServiceFormula"));
        String revLine = p.get("revenueLine") == null ? "REVENUE" : String.valueOf(p.get("revenueLine"));
        String ebitdaLine = p.get("ebitdaLine") == null ? "EBITDA" : String.valueOf(p.get("ebitdaLine"));
        s.input("minDscr", "Minimum DSCR", minDscr, TIMES, pack.source());
        s.input("minAverageDscr", "Minimum average DSCR", minAvg, TIMES, pack.source());
        s.input("interestDuringMoratorium", "Interest during the moratorium", capitalise ? "CAPITALISED" : "SERVICED", TEXT, pack.source());
        s.input("requestedAmount", "Requested amount", r2(f.amount()), MONEY, "FACILITY " + f.reference());
        s.input("tenorMonths", "Tenor", f.tenorMonths(), MONTHS, "FACILITY " + f.reference());

        Integer moratorium = s.months(fp, "moratoriumMonths", "Moratorium");
        String option = fp.get("repaymentOption") == null ? null : String.valueOf(fp.get("repaymentOption")).toUpperCase(Locale.ROOT);
        if (option == null || !AssessmentMethodSchema.REPAYMENT_OPTIONS.contains(option)) {
            s.missing.add("repaymentOption (" + HumanText.list(AssessmentMethodSchema.REPAYMENT_OPTIONS) + ")");
        } else {
            s.input("repaymentOption", "Repayment option", option, TEXT, "RUN_REQUEST");
        }
        Double rate = num(fp.get("interestRate"));
        if (rate != null) {
            if (rate < 0 || rate > 1) {
                s.missing.add("interestRate must be a decimal annual rate (0.12 = 12%)");
                rate = null;
            } else {
                s.input("interestRate", "Interest rate (annual)", rate, FRACTION, "RUN_REQUEST");
            }
        } else if (f.indicativeRate() != null) {
            rate = f.indicativeRate();
            s.input("interestRate", "Interest rate (annual)", rate, FRACTION, "FACILITY " + f.reference() + " indicative rate");
        } else {
            s.missing.add("interestRate (neither stated nor an indicative rate on the facility)");
        }
        Double stepUp = num(fp.get("stepUp"));
        List<Double> structured = new ArrayList<>();
        if (fp.get("structuredSchedule") instanceof List<?> l) {
            for (Object o : l) structured.add(num(o));
        }
        Double balloonShare = num(fp.get("balloonShare"));
        if (moratorium != null && moratorium >= f.tenorMonths()) {
            s.missing.add("moratoriumMonths (" + moratorium + ") must be below the tenor (" + f.tenorMonths() + ")");
        }
        int nb = moratorium == null ? 0 : (f.tenorMonths() - moratorium + 11) / 12;
        if ("STEP_UP".equals(option) && (stepUp == null || stepUp < 0 || stepUp > 1)) s.missing.add("stepUp (a decimal annual step-up, 0.10 = 10%)");
        if ("BALLOON".equals(option) && (balloonShare == null || balloonShare <= 0 || balloonShare >= 1)) {
            s.missing.add("balloonShare (the final instalment's share of principal, a decimal in (0, 1))");
        }
        boolean structuredOk = structured.size() == nb && nb > 0 && structured.stream().allMatch(x -> x != null && x >= 0)
                && Math.abs(structured.stream().mapToDouble(x -> x == null ? 0 : x).sum() - 1) < 1e-6;
        if ("STRUCTURED".equals(option) && !structuredOk) {
            s.missing.add("structuredSchedule (" + nb + " repayment-year shares summing to 1)");
        }
        if (ctx.projection() == null) s.missing.add("a confirmed projection");
        if (!s.missing.isEmpty()) return null;

        // ---- the projection, year by year (loan year k reads projection year k)
        int years = (f.tenorMonths() + 11) / 12;
        List<YearCash> cash = new ArrayList<>();
        int covered = 0;
        for (int k = 1; k <= years; k++) {
            if (k > ctx.projection().years().size()) {
                cash.add(new YearCash(null, null, null, null));
                continue;
            }
            Map<String, Double> y = ctx.projection().years().get(k - 1);
            String src = ctx.projection().source(k);
            Double cf = evalPresent(cfadsF, y, Set.of(), src, s.missing);
            Double ex = evalPresent(exF, y, Set.of(), src, s.missing);
            if (cf == null || ex == null) continue;
            cf = r2(cf);
            ex = r2(ex);
            s.input("CFADS_Y" + k, "CFADS year " + k + " (" + cfadsF + ")", cf, MONEY, src);
            s.input("EXISTING_DS_Y" + k, "Existing debt service year " + k + " (" + exF + ")", ex, MONEY, src);
            cash.add(new YearCash(cf, ex, y.get(revLine), y.get(ebitdaLine)));
            covered++;
        }
        if (!s.missing.isEmpty()) return null;
        if (covered < years) {
            s.breach("PROJECTION_HORIZON_SHORT", "The loan runs " + years + " years; the confirmed projection covers "
                    + ctx.projection().years().size() + ". DSCR, its minimum and average, and the debt capacity are stated "
                    + "for the covered years only — the uncovered years are not assessed", String.valueOf(p.get("policyRef")));
        }

        double pAmt = r2(f.amount());
        Schedule base = schedule(pAmt, f.tenorMonths(), moratorium, rate, option, stepUp == null ? 0 : stepUp, structured,
                balloonShare == null ? 0 : balloonShare, capitalise);
        int r = f.tenorMonths() - moratorium;
        s.step("REPAYMENT_MONTHS", "Repayment period", "tenorMonths − moratoriumMonths", r, MONTHS);
        s.step("REPAYMENT_YEARS", "Repayment years (12-month blocks)", "CEIL(REPAYMENT_MONTHS / 12)", nb, NUMBER);
        if (capitalise) s.step("IDC", "Interest capitalised during the moratorium", "Σ balance × rate / 12 over the moratorium", base.capitalisedInterest(), MONEY);
        s.step("PRINCIPAL_BASE", "Principal repaid", capitalise ? "requestedAmount + IDC" : "requestedAmount", base.principalBase(), MONEY);
        for (int j = 0; j < nb; j++) {
            s.step("BLOCK_" + (j + 1), "Repayment year " + (j + 1) + " principal (" + base.blockMonths()[j] + " months)",
                    blockFormula(option, j), base.blockPrincipal()[j], MONEY);
        }

        Analysis a = analyse(base, cash, pAmt, minDscr, minAvg);
        List<Map<String, Object>> sched = new ArrayList<>();
        for (int k = 0; k < years; k++) {
            Map<String, Object> y = new LinkedHashMap<>();
            y.put("year", k + 1);
            y.put("opening", base.opening()[k]);
            y.put("principal", base.principal()[k]);
            y.put("interest", base.interest()[k]);
            y.put("debtService", base.debtService(k));
            y.put("closing", base.closing()[k]);
            YearCash c = cash.get(k);
            y.put("cfads", c.cfads());
            y.put("existingDebtService", c.existing());
            y.put("totalDebtService", c.existing() == null ? null : r2(c.existing() + base.debtService(k)));
            y.put("dscr", a.dscr[k] == null ? null : r4(a.dscr[k]));
            sched.add(y);
        }
        row.put("schedule", sched);
        row.put("scheduleBasis", "Monthly instalments, interest on the opening balance of each month; loan year k is read against "
                + "projection year k; the DSCR is this facility's debt service plus the projection's existing debt service "
                + "(other proposed facilities of the deal are not added)");
        for (int k = 0; k < years; k++) {
            if (a.dscr[k] != null) {
                s.step("DSCR_Y" + (k + 1), "DSCR year " + (k + 1), "CFADS / (existing debt service + debt service)", r4(a.dscr[k]), TIMES);
            }
        }
        if (a.min != null) s.step("MIN_DSCR", "Minimum DSCR", "MIN(DSCR_Yk)", r4(a.min), TIMES);
        if (a.avg != null) s.step("AVG_DSCR", "Average DSCR", "MEAN(DSCR_Yk)", r4(a.avg), TIMES);
        Map<String, Object> dscr = new LinkedHashMap<>();
        dscr.put("min", a.min == null ? null : r4(a.min));
        dscr.put("minYear", a.minYear);
        dscr.put("average", a.avg == null ? null : r4(a.avg));
        dscr.put("minRequired", minDscr);
        dscr.put("averageRequired", minAvg);
        dscr.put("yearsCovered", covered);
        row.put("dscr", dscr);
        if (a.min != null && a.min < minDscr - 1e-12) {
            s.breach("DSCR_BELOW_MIN", "Minimum DSCR " + fmt4(a.min) + " (year " + a.minYear + ") is below the pack's " + minDscr,
                    String.valueOf(p.get("policyRef")));
        }
        if (a.avg != null && a.avg < minAvg - 1e-12) {
            s.breach("AVERAGE_DSCR_BELOW_MIN", "Average DSCR " + fmt4(a.avg) + " is below the pack's " + minAvg,
                    String.valueOf(p.get("policyRef")));
        }

        // ---- product caps and balloon detection
        Map<String, Object> caps = mapOf(mapOf(p.get("productCaps")).get(f.canonicalType() == null ? f.facilityType() : f.canonicalType()));
        if (caps.isEmpty()) caps = mapOf(mapOf(p.get("productCaps")).get(f.facilityType()));
        String capRef = String.valueOf(p.get("policyRef"));
        if (caps.get("maxTenorMonths") != null && f.tenorMonths() > num(caps.get("maxTenorMonths"))) {
            s.breach("TENOR_ABOVE_CAP", "Tenor " + f.tenorMonths() + " months is above the product cap of "
                    + (int) Math.round(num(caps.get("maxTenorMonths"))), capRef);
        }
        if (caps.get("maxMoratoriumMonths") != null && moratorium > num(caps.get("maxMoratoriumMonths"))) {
            s.breach("MORATORIUM_ABOVE_CAP", "Moratorium " + moratorium + " months is above the product cap of "
                    + (int) Math.round(num(caps.get("maxMoratoriumMonths"))), capRef);
        }
        if ("STEP_UP".equals(option) && caps.get("maxStepUp") != null && stepUp > num(caps.get("maxStepUp")) + 1e-12) {
            s.breach("STEP_UP_ABOVE_CAP", "Step-up " + stepUp + " is above the product cap of " + num(caps.get("maxStepUp")), capRef);
        }
        boolean balloon = "BALLOON".equals(option) || base.balloon(multiple);
        double share = base.finalShare();
        Map<String, Object> balloonView = new LinkedHashMap<>();
        balloonView.put("detected", balloon);
        balloonView.put("finalYearShare", r4(share));
        balloonView.put("detectionRule", "BALLOON option, or the final repayment year's monthly principal above "
                + multiple + " × the average of the earlier years'");
        row.put("balloon", balloonView);
        if (balloon) {
            s.step("BALLOON_SHARE", "Final repayment year's share of principal (balloon)", "BLOCK_last / PRINCIPAL_BASE", r4(share), FRACTION);
            if (caps.get("maxBalloonShare") != null && share > num(caps.get("maxBalloonShare")) + 1e-12) {
                s.breach("BALLOON_ABOVE_CAP", "The final year carries " + fmt4(share) + " of principal, above the product cap of "
                        + num(caps.get("maxBalloonShare")), capRef);
            }
        }

        // ---- DCCO / SCOD
        dcco(p, fp, moratorium, s, capRef);

        // ---- debt capacity
        double capMin = a.capacityMin;
        s.step("CAPACITY_MIN_DSCR", "Largest amount keeping every covered year at the minimum DSCR",
                "MIN over years of (CFADS / minDscr − existing debt service) / (debt service per unit of principal)", floor2(capMin), MONEY);
        double cap = a.capacity;
        if (cap < capMin - 0.005) {
            s.step("CAPACITY_AVG_DSCR", "Largest amount also meeting the average DSCR", "bisection on MEAN(DSCR) = minAverageDscr", floor2(cap), MONEY);
        }
        Double projectCost = num(fp.get("projectCost"));
        Double costShare = num(p.get("maxDebtShareOfProjectCost"));
        if (projectCost != null && costShare != null) {
            s.input("projectCost", "Project cost", r2(projectCost), MONEY, "RUN_REQUEST");
            double costCap = s.step("COST_CAP", "Debt cap on project cost", "projectCost × maxDebtShareOfProjectCost", projectCost * costShare, MONEY);
            cap = Math.min(cap, costCap);
        }
        double capacity = s.step("LIMIT", "Assessed limit (debt capacity)", "MIN of the capacities above, rounded down",
                floor2(cap), MONEY);

        // ---- schedule options, side by side
        List<Map<String, Object>> options = new ArrayList<>();
        for (String opt : AssessmentMethodSchema.REPAYMENT_OPTIONS) {
            boolean available = switch (opt) {
                case "STEP_UP" -> stepUp != null && stepUp >= 0 && stepUp <= 1;
                case "STRUCTURED" -> structuredOk;
                case "BALLOON" -> balloonShare != null && balloonShare > 0 && balloonShare < 1;
                default -> true;
            };
            if (!available) continue;
            Schedule sc = opt.equals(option) ? base : schedule(pAmt, f.tenorMonths(), moratorium, rate, opt,
                    stepUp == null ? 0 : stepUp, structured, balloonShare == null ? 0 : balloonShare, capitalise);
            Analysis oa = opt.equals(option) ? a : analyse(sc, cash, pAmt, minDscr, minAvg);
            Map<String, Object> o = new LinkedHashMap<>();
            o.put("option", opt);
            o.put("selected", opt.equals(option));
            o.put("minDscr", oa.min == null ? null : r4(oa.min));
            o.put("averageDscr", oa.avg == null ? null : r4(oa.avg));
            o.put("finalYearShare", r4(sc.finalShare()));
            o.put("balloon", "BALLOON".equals(opt) || sc.balloon(multiple));
            o.put("debtCapacity", floor2(Math.min(oa.capacity, projectCost != null && costShare != null ? r2(projectCost * costShare) : Double.MAX_VALUE)));
            options.add(o);
        }
        row.put("scheduleOptions", options);

        // ---- stress scenarios, side by side with the base case
        List<Map<String, Object>> stress = new ArrayList<>();
        Map<String, Object> baseRow = new LinkedHashMap<>();
        baseRow.put("code", "BASE");
        baseRow.put("label", "Base case");
        baseRow.put("minDscr", a.min == null ? null : r4(a.min));
        baseRow.put("averageDscr", a.avg == null ? null : r4(a.avg));
        baseRow.put("debtCapacity", capacity);
        baseRow.put("meetsMinDscr", a.min == null ? null : a.min >= minDscr - 1e-12);
        stress.add(baseRow);
        for (Map<String, Object> sc : listOfMaps(p.get("stressScenarios"))) {
            double rs = num(sc.get("revenueShock")) == null ? 0 : num(sc.get("revenueShock"));
            double ms = num(sc.get("ebitdaMarginShock")) == null ? 0 : num(sc.get("ebitdaMarginShock"));
            double rr = num(sc.get("rateShock")) == null ? 0 : num(sc.get("rateShock"));
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("code", sc.get("code"));
            out.put("label", sc.get("label"));
            out.put("revenueShock", rs);
            out.put("ebitdaMarginShock", ms);
            out.put("rateShock", rr);
            List<YearCash> shocked = new ArrayList<>();
            String gap = null;
            for (int k = 0; k < cash.size(); k++) {
                YearCash c = cash.get(k);
                if (c.cfads() == null) {
                    shocked.add(c);
                    continue;
                }
                if (rs != 0 && c.ebitda() == null) gap = ebitdaLine + " (projection year " + (k + 1) + ")";
                if (ms != 0 && c.revenue() == null) gap = revLine + " (projection year " + (k + 1) + ")";
                double cf = c.cfads() + (rs != 0 && c.ebitda() != null ? rs * c.ebitda() : 0)
                        + (ms != 0 && c.revenue() != null ? ms * c.revenue() : 0);
                shocked.add(new YearCash(r2(cf), c.existing(), c.revenue(), c.ebitda()));
            }
            if (gap != null) {
                out.put("state", "NOT_STATED");
                out.put("reason", "The scenario needs " + gap + ", which the projection does not state");
                stress.add(out);
                continue;
            }
            Schedule ss = rr == 0 ? base : schedule(pAmt, f.tenorMonths(), moratorium, rate + rr, option,
                    stepUp == null ? 0 : stepUp, structured, balloonShare == null ? 0 : balloonShare, capitalise);
            Analysis sa = analyse(ss, shocked, pAmt, minDscr, minAvg);
            List<Object> yd = new ArrayList<>();
            for (Double d : sa.dscr) yd.add(d == null ? null : r4(d));
            out.put("state", "STATED");
            out.put("dscrByYear", yd);
            out.put("minDscr", sa.min == null ? null : r4(sa.min));
            out.put("averageDscr", sa.avg == null ? null : r4(sa.avg));
            out.put("debtCapacity", floor2(Math.min(sa.capacity, projectCost != null && costShare != null ? r2(projectCost * costShare) : Double.MAX_VALUE)));
            out.put("meetsMinDscr", sa.min == null ? null : sa.min >= minDscr - 1e-12);
            stress.add(out);
        }
        row.put("stress", stress);
        row.put("stressBasis", "CFADS' = CFADS + revenueShock × EBITDA (margin held) + ebitdaMarginShock × revenue; "
                + "a rate shock re-prices this facility's interest (the projection's existing debt service is unchanged); "
                + "shocks are applied before tax (a conservative reading)");
        return capacity;
    }

    private static String blockFormula(String option, int j) {
        return switch (option) {
            case "STEP_UP" -> "PRINCIPAL_BASE × (1 + stepUp)^" + j + " × months / Σ (1 + stepUp)^j × months";
            case "STRUCTURED" -> "PRINCIPAL_BASE × structuredSchedule[" + j + "]";
            case "BALLOON" -> "PRINCIPAL_BASE × (1 − balloonShare) × months / REPAYMENT_MONTHS (+ balloonShare in the final year)";
            default -> "PRINCIPAL_BASE × months / REPAYMENT_MONTHS";
        };
    }

    private static void dcco(Map<String, Object> p, Map<String, Object> fp, int moratorium, Sheet s, String ref) {
        if (fp.get("dcco") == null) return;
        if (fp.get("loanStartDate") == null) {
            s.warn("DCCO_NOT_CHECKED", "A DCCO is stated but no loanStartDate, so the repayment start cannot be "
                    + "compared with it");
            return;
        }
        LocalDate dcco = s.date(fp, "dcco", "Date of commencement of commercial operations (DCCO)");
        LocalDate start = s.date(fp, "loanStartDate", "Loan start (first disbursement)");
        LocalDate revised = fp.get("revisedDcco") == null ? null : s.date(fp, "revisedDcco", "Revised DCCO");
        LocalDate scod = fp.get("scod") == null ? null : s.date(fp, "scod", "Scheduled commercial operation date (SCOD)");
        if (dcco == null || start == null) return;
        LocalDate effective = revised == null ? dcco : revised;
        LocalDate repaymentStart = start.plusMonths(moratorium);
        s.stepText("REPAYMENT_START", "Repayment starts", "loanStartDate + moratoriumMonths", repaymentStart.toString(), DATE);
        if (repaymentStart.isBefore(effective)) {
            s.breach("REPAYMENT_BEFORE_DCCO", "Repayment starts " + repaymentStart + ", before the " + (revised == null ? "" : "revised ")
                    + "DCCO " + effective + ": the moratorium does not cover construction", ref);
        }
        Double after = num(p.get("maxMoratoriumAfterDccoMonths"));
        if (after != null && repaymentStart.isAfter(effective.plusMonths(Math.round(after)))) {
            s.breach("MORATORIUM_BEYOND_DCCO", "Repayment starts " + repaymentStart + ", more than " + Math.round(after)
                    + " months after the DCCO " + effective, ref);
        }
        if (revised != null && revised.isAfter(dcco)) {
            long deferral = ChronoUnit.MONTHS.between(dcco, revised);
            s.step("DCCO_DEFERRAL", "DCCO deferral", "months from DCCO to revised DCCO", deferral, MONTHS);
            Double max = num(p.get("maxDccoDeferralMonths"));
            if (max != null && deferral > max) {
                s.breach("DCCO_DEFERRAL_ABOVE_CAP", "The DCCO is deferred " + deferral + " months, above the pack's "
                        + Math.round(max), ref);
            } else {
                s.warn("DCCO_DEFERRED", "The DCCO is deferred " + deferral + " months");
            }
        }
        if (scod != null && dcco.isBefore(scod)) {
            s.warn("DCCO_BEFORE_SCOD", "The DCCO " + dcco + " is before the contract's SCOD " + scod);
        }
    }

    /** DSCR per year, min / average over the covered years, and the debt capacity (min- and average-constrained). */
    static final class Analysis {
        Double[] dscr;
        Double min;
        Integer minYear;
        Double avg;
        double capacityMin;
        double capacity;
    }

    static Analysis analyse(Schedule sc, List<YearCash> cash, double p, double minDscr, double minAvg) {
        Analysis a = new Analysis();
        int n = sc.years();
        a.dscr = new Double[n];
        double sum = 0;
        int count = 0;
        double capMin = Double.MAX_VALUE;
        double[] u = new double[n];
        for (int k = 0; k < n; k++) {
            YearCash c = k < cash.size() ? cash.get(k) : null;
            double ds = sc.debtService(k);
            u[k] = p <= 0 ? 0 : ds / p;
            if (c == null || c.cfads() == null) continue;
            double denom = c.existing() + ds;
            if (denom > 0) {
                double d = c.cfads() / denom;
                a.dscr[k] = d;
                if (a.min == null || d < a.min) {
                    a.min = d;
                    a.minYear = k + 1;
                }
                sum += d;
                count++;
            }
            if (u[k] > 0) capMin = Math.min(capMin, (c.cfads() / minDscr - c.existing()) / u[k]);
        }
        a.avg = count == 0 ? null : sum / count;
        if (capMin == Double.MAX_VALUE) capMin = 0;
        capMin = Math.max(0, capMin);
        a.capacityMin = capMin;
        // average constraint: MEAN(DSCR(x)) is decreasing in x; deterministic bisection, fixed iterations.
        double cap = capMin;
        if (meanDscr(cash, u, capMin) < minAvg) {
            double lo = 0, hi = capMin;
            if (meanDscr(cash, u, 0) < minAvg) {
                cap = 0;
            } else {
                for (int i = 0; i < 200; i++) {
                    double mid = (lo + hi) / 2;
                    if (meanDscr(cash, u, mid) >= minAvg) lo = mid;
                    else hi = mid;
                }
                cap = lo;
            }
        }
        a.capacity = cap;
        return a;
    }

    private static double meanDscr(List<YearCash> cash, double[] u, double x) {
        double sum = 0;
        int n = 0;
        for (int k = 0; k < u.length && k < cash.size(); k++) {
            YearCash c = cash.get(k);
            if (c.cfads() == null) continue;
            double denom = c.existing() + x * u[k];
            if (denom <= 0) continue;
            sum += c.cfads() / denom;
            n++;
        }
        return n == 0 ? Double.MAX_VALUE : sum / n;
    }

    // =========================================================================================== values

    private static Map<String, Double> basisValues(Context ctx, String basis) {
        if (PROJECTION_Y1.equals(basis)) {
            return ctx.projection() == null || ctx.projection().years().isEmpty() ? Map.of() : ctx.projection().years().get(0);
        }
        return ctx.spread().values();
    }

    private static String basisSource(Context ctx, String basis) {
        if (PROJECTION_Y1.equals(basis)) return ctx.projection() == null ? "PROJECTION (none confirmed)" : ctx.projection().source(1);
        return ctx.spread().source();
    }

    /** A pack definition evaluated over {@code vars}; null (and the missing lines named) when a line is absent. */
    private static Double definition(Pack pack, String key, Map<String, Double> vars, String source, Sheet s) {
        Object f = mapOf(pack.payload().get("definitions")).get(key);
        if (f == null) {
            s.missing.add("definitions." + key + " (the pack declares none)");
            return null;
        }
        Double v = evalPresent(String.valueOf(f), vars, absentZero(pack), source, s.missing);
        if (v == null) return null;
        double rv = r2(v);
        s.input(key, key + " = " + f, rv, MONEY, source);
        return rv;
    }

    /** Evaluates a formula only when every line it names is present (or declared absent-means-zero). */
    private static Double evalPresent(String formula, Map<String, Double> vars, Set<String> zero, String source,
                                      List<String> missing) {
        boolean ok = true;
        for (String id : FormulaEvaluator.analyse(formula).identifiers()) {
            if (vars.get(id) == null && !zero.contains(id)) {
                if (missing != null) {
                    String m = id + " (" + source + ")";
                    if (!missing.contains(m)) missing.add(m);
                }
                ok = false;
            }
        }
        return ok ? FormulaEvaluator.eval(formula, vars) : null;
    }

    private static Set<String> absentZero(Pack pack) {
        Set<String> out = new LinkedHashSet<>();
        if (pack.payload().get("absentMeansZero") instanceof List<?> l) {
            for (Object o : l) out.add(String.valueOf(o));
        }
        return out;
    }

    // =========================================================================================== the sheet

    /** One facility's inputs, workings, breaches, warnings and missing inputs. */
    static final class Sheet {
        final List<Map<String, Object>> inputs = new ArrayList<>();
        final List<Map<String, Object>> steps = new ArrayList<>();
        final List<Map<String, Object>> breaches = new ArrayList<>();
        final List<Map<String, Object>> warnings = new ArrayList<>();
        final List<String> missing = new ArrayList<>();
        Double cashMargin;

        void input(String key, String label, Object value, String unit, String source) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", key);
            m.put("label", label);
            m.put("value", value);
            m.put("unit", unit);
            m.put("source", source);
            inputs.add(m);
        }

        /** Records a working step; a MONEY step is rounded half-up to 2 dp and the rounded figure returned. */
        double step(String key, String label, String formula, double value, String unit) {
            double v = MONEY.equals(unit) ? r2(value) : value;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", key);
            m.put("label", label);
            m.put("formula", formula);
            m.put("value", v);
            m.put("unit", unit);
            steps.add(m);
            return v;
        }

        void stepText(String key, String label, String formula, String value, String unit) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", key);
            m.put("label", label);
            m.put("formula", formula);
            m.put("value", value);
            m.put("unit", unit);
            steps.add(m);
        }

        void breach(String code, String message, String policyRef) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", code);
            m.put("message", message);
            m.put("policyRef", policyRef);
            breaches.add(m);
        }

        void warn(String code, String message) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", code);
            m.put("message", message);
            warnings.add(m);
        }

        Double money(Map<String, Object> fp, String key, String label) {
            Double v = nonNegative(fp.get(key));
            if (v == null) {
                missing.add(key + " (" + label + ", an amount)");
                return null;
            }
            input(key, label, r2(v), MONEY, "RUN_REQUEST");
            return r2(v);
        }

        Integer days(Map<String, Object> fp, String key, String label) {
            Double v = nonNegative(fp.get(key));
            if (v == null || v != Math.rint(v)) {
                missing.add(key + " (" + label + ", whole days)");
                return null;
            }
            input(key, label, (int) Math.round(v), DAYS, "RUN_REQUEST");
            return (int) Math.round(v);
        }

        Integer months(Map<String, Object> fp, String key, String label) {
            Double v = nonNegative(fp.get(key));
            if (v == null || v != Math.rint(v)) {
                missing.add(key + " (" + label + ", whole months)");
                return null;
            }
            input(key, label, (int) Math.round(v), MONTHS, "RUN_REQUEST");
            return (int) Math.round(v);
        }

        LocalDate date(Map<String, Object> fp, String key, String label) {
            Object raw = fp.get(key);
            try {
                LocalDate d = LocalDate.parse(String.valueOf(raw).trim());
                input(key, label, d.toString(), DATE, "RUN_REQUEST");
                return d;
            } catch (Exception e) {
                missing.add(key + " (" + label + ", an ISO date)");
                return null;
            }
        }
    }

    // =========================================================================================== helpers

    static double r2(double v) {
        if (!Double.isFinite(v)) return 0;
        return BigDecimal.valueOf(v).setScale(2, RoundingMode.HALF_UP).doubleValue();
    }

    static double r4(double v) {
        if (!Double.isFinite(v)) return 0;
        return BigDecimal.valueOf(v).setScale(4, RoundingMode.HALF_UP).doubleValue();
    }

    static double floor2(double v) {
        if (!Double.isFinite(v) || v <= 0) return 0;
        return BigDecimal.valueOf(v).setScale(2, RoundingMode.DOWN).doubleValue();
    }

    private static String fmt4(double v) {
        return String.format(Locale.ROOT, "%.4f", v);
    }

    static String money(double v, String ccy) {
        return String.format(Locale.ROOT, "%,.2f %s", v, ccy);
    }

    private static Double num(Object o) {
        return o instanceof Number n && Double.isFinite(n.doubleValue()) ? n.doubleValue() : null;
    }

    private static Double nonNegative(Object o) {
        Double v = num(o);
        return v == null || v < 0 ? null : v;
    }

    private static boolean containsIgnoreCase(List<?> list, String v) {
        if (v == null) return false;
        for (Object o : list) if (String.valueOf(o).equalsIgnoreCase(v)) return true;
        return false;
    }

    private static void addIfText(List<String> out, Object v) {
        if (v instanceof String s && !s.isBlank() && !out.contains(s)) out.add(s);
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> mapOf(Object o) {
        return o instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
    }

    @SuppressWarnings("unchecked")
    static List<Map<String, Object>> listOfMaps(Object o) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (o instanceof List<?> l) {
            for (Object x : l) if (x instanceof Map<?, ?> m) out.add((Map<String, Object>) m);
        }
        return out;
    }
}
