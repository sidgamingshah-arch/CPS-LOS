package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.origination.dto.Dtos.CellView;
import com.helix.origination.dto.Dtos.PeriodAnalysis;
import com.helix.origination.dto.Dtos.SpreadAnalysis;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The downloadable financial spread: one CSV (Excel-compatible) carrying the WHOLE analysis —
 * every period's lines with their provenance, the ratio set, and the cross-period trends.
 *
 * <p>The figures are not re-computed here. The export reads {@link OriginationService#analysis}
 * and prints what it returns, so a downloaded spread and the API response can never disagree —
 * which is the only way a spreadsheet a credit committee marks up is safe to hand out.
 *
 * <p>Three columns exist specifically so a reader can reconcile a figure against the source
 * statement: {@code Value} is the figure AS REPORTED, {@code Annualised Value} is that figure on an
 * annual footing (identical unless the period is part-year), and {@code Presentation Value} is the
 * reported figure restated into the analysis currency. The period columns carry the length, the
 * annualisation factor and BOTH FX rates with their provenance, so every adjustment between the
 * statement and the ratios is visible on the same row.
 *
 * <p>The {@code Confidence} column is EMPTY wherever no confidence was ever stated — every derived
 * line (a deterministic computation is not a measurement) and any input line whose caller omitted
 * one. It used to print 1.00 for the former and 0.90 for the latter, which read, in a file a credit
 * committee marks up, as measurements beside the genuinely measured cells. An empty cell is the
 * truthful rendering of absence; a printed {@code 0.00} would be a stated confidence of zero, which
 * is a different claim.
 */
@Service
public class SpreadExportService {

    /** One row shape for every section, so the file opens as a single clean table. */
    private static final List<String> HEADER = List.of(
            "Section", "Application", "Borrower", "Period", "Ordinal", "GAAP",
            "Period Start", "Period End", "Months", "Stub", "Annualisation Factor",
            "Annualisation Basis", "Currency", "Presentation Currency",
            "FX Closing Rate", "FX Closing Source", "FX Flow Rate", "FX Flow Source",
            "Key", "Label", "Derived", "Value", "Annualised Value", "Presentation Value",
            "Confidence", "Source Document", "Source Page", "Coordinates",
            "Overridden", "Override Value", "Override Reason");

    /** A plain decimal number (optionally signed) — exempt from the formula-injection defang. */
    private static final java.util.regex.Pattern NUMERIC =
            java.util.regex.Pattern.compile("-?\\d+(\\.\\d+)?");

    private final OriginationService origination;
    private final LoanApplicationRepository applications;
    private final AuditService audit;

    public SpreadExportService(OriginationService origination,
                               LoanApplicationRepository applications,
                               AuditService audit) {
        this.origination = origination;
        this.applications = applications;
        this.audit = audit;
    }

    /**
     * The spread of {@code reference} as CSV. Deterministic: same spread, same bytes.
     *
     * <p>Not {@code readOnly} — the method stamps {@code audit.engine}, which writes a row into
     * {@code audit_events}. A download of a credit figure is an event worth having on the trail.
     */
    @Transactional
    public String csv(String reference) {
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
        SpreadAnalysis a = origination.analysis(reference);
        if (a.periods().isEmpty()) {
            throw ApiException.badRequest(
                    "Nothing to export — no financial spread exists for " + reference);
        }

        StringBuilder sb = new StringBuilder();
        sb.append(String.join(",", HEADER)).append("\n");

        int lineRows = 0;
        int ratioRows = 0;
        for (int i = 0; i < a.periods().size(); i++) {
            PeriodAnalysis p = a.periods().get(i);
            Map<String, Double> annualised = p.annualisedValues() == null ? Map.of() : p.annualisedValues();
            Map<String, Double> presentation = p.presentationValues() == null ? Map.of() : p.presentationValues();
            for (CellView c : p.lines()) {
                Map<String, String> r = periodColumns(reference, app, p, i);
                r.put("Section", "LINE");
                r.put("Key", c.taxonomyKey());
                r.put("Label", c.label());
                r.put("Derived", String.valueOf(c.derived()));
                r.put("Value", money(c.value()));
                r.put("Annualised Value", money(annualised.get(c.taxonomyKey())));
                r.put("Presentation Value", money(presentation.get(c.taxonomyKey())));
                r.put("Confidence", num(c.confidence(), 2));
                r.put("Source Document", c.sourceDocument());
                r.put("Source Page", c.sourcePage());
                r.put("Coordinates", c.sourceCoordinates());
                r.put("Overridden", String.valueOf(c.overridden()));
                r.put("Override Value", money(c.overrideValue()));
                r.put("Override Reason", c.overrideReason());
                row(sb, r);
                lineRows++;
            }
            for (var e : (p.ratios() == null ? Map.<String, Double>of() : p.ratios()).entrySet()) {
                Map<String, String> r = periodColumns(reference, app, p, i);
                r.put("Section", "RATIO");
                r.put("Key", e.getKey());
                r.put("Label", e.getKey());
                // Ratios are computed on the ANNUALISED figures — that is the whole point of
                // annualising — so the ratio value belongs in the annualised column too, and both
                // are printed at the 3 dp the ratio engine rounds to.
                r.put("Value", num(e.getValue(), 3));
                r.put("Annualised Value", num(e.getValue(), 3));
                row(sb, r);
                ratioRows++;
            }
        }
        for (var e : (a.trends() == null ? Map.<String, Double>of() : a.trends()).entrySet()) {
            Map<String, String> r = blankRow();
            r.put("Section", "TREND");
            r.put("Application", reference);
            r.put("Borrower", app.getCounterpartyName());
            r.put("Presentation Currency", a.presentationCurrency());
            r.put("Key", e.getKey());
            r.put("Label", e.getKey());
            r.put("Value", num(e.getValue(), 4));
            row(sb, r);
        }

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("periods", a.periods().size());
        detail.put("lineRows", lineRows);
        detail.put("ratioRows", ratioRows);
        detail.put("trendRows", a.trends() == null ? 0 : a.trends().size());
        detail.put("presentationCurrency", a.presentationCurrency() == null ? "" : a.presentationCurrency());
        detail.put("spreadConfirmed", a.spreadConfirmed());
        detail.put("annualisation", a.annualisation() == null ? Map.of() : a.annualisation());
        audit.engine("SPREAD_EXPORT_GENERATED", "Application", reference,
                ("Exported the financial spread as CSV: %d period(s), %d line row(s), %d ratio row(s)%s")
                        .formatted(a.periods().size(), lineRows, ratioRows,
                                a.annualisation() == null || a.annualisation().isEmpty() ? ""
                                        : "; annualised " + OriginationService.annualisationSentence(a.annualisation())),
                detail);
        return sb.toString();
    }

    /** The download filename: stable, per-deal, and safe on every filesystem. */
    public String filename(String reference) {
        return "spread-" + reference.replaceAll("[^A-Za-z0-9._-]", "_") + ".csv";
    }

    private Map<String, String> periodColumns(String reference, LoanApplication app,
                                              PeriodAnalysis p, int ordinal) {
        Map<String, String> r = blankRow();
        r.put("Application", reference);
        r.put("Borrower", app.getCounterpartyName());
        r.put("Period", p.label());
        r.put("Ordinal", String.valueOf(ordinal));
        r.put("GAAP", p.gaap());
        r.put("Period Start", p.periodStart());
        r.put("Period End", p.periodEnd());
        r.put("Months", p.periodMonths() == null ? "" : String.valueOf(p.periodMonths()));
        r.put("Stub", String.valueOf(p.stub()));
        r.put("Annualisation Factor", num(p.annualisationFactor(), 6));
        r.put("Annualisation Basis", p.annualisationBasis());
        r.put("Currency", p.currency());
        r.put("Presentation Currency", p.presentationCurrency());
        r.put("FX Closing Rate", num(p.fxToPresentation(), 6));
        r.put("FX Closing Source", p.fxRateSource());
        r.put("FX Flow Rate", num(p.fxFlowRate(), 6));
        r.put("FX Flow Source", p.fxFlowRateSource());
        return r;
    }

    private static Map<String, String> blankRow() {
        Map<String, String> r = new LinkedHashMap<>();
        for (String h : HEADER) r.put(h, "");
        return r;
    }

    /** Writes the row in HEADER order, so a missing key can never shift a column. */
    private static void row(StringBuilder sb, Map<String, String> values) {
        for (int i = 0; i < HEADER.size(); i++) {
            if (i > 0) sb.append(",");
            sb.append(field(values.get(HEADER.get(i))));
        }
        sb.append("\n");
    }

    private static String money(Double v) {
        return num(v, 2);
    }

    private static String num(Double v, int decimals) {
        return v == null ? "" : String.format(Locale.UK, "%." + decimals + "f", v);
    }

    /**
     * One CSV field: quoted when it needs to be, and defanged against spreadsheet formula
     * injection (OWASP) — Excel / Sheets / LibreOffice evaluate a leading =, +, -, @, TAB or CR
     * even inside a quoted field, so such a cell is prefixed with an apostrophe. Same treatment
     * the collateral charge-Excel export applies.
     *
     * <p>A cell that is a PLAIN NUMBER is exempt: a negative figure (CFI, a working-capital
     * absorption, a loss) starts with '-', and apostrophe-prefixing it would both turn the number
     * into text in the spreadsheet and stop the figure round-tripping. A bare number cannot be a
     * formula, so there is nothing to defang.
     */
    private static String field(String s) {
        if (s == null || s.isEmpty()) return "";
        String safe = s;
        char first = safe.charAt(0);
        if (!NUMERIC.matcher(safe).matches()
                && (first == '=' || first == '+' || first == '-' || first == '@'
                    || first == '\t' || first == '\r')) {
            safe = "'" + safe;
        }
        if (safe.indexOf(',') >= 0 || safe.indexOf('"') >= 0
                || safe.indexOf('\n') >= 0 || safe.indexOf('\r') >= 0) {
            return '"' + safe.replace("\"", "\"\"") + '"';
        }
        return safe;
    }
}
