package com.helix.risk.model;

import com.helix.common.taxonomy.StandardRatios;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.entity.Rating;
import org.springframework.stereotype.Component;

import java.util.Locale;

/**
 * Resolves a model parameter that is SOURCED FROM ANOTHER CPS MODULE/SCREEN —
 * a {@code MODULE} question whose {@code ref} names a system datapoint
 * ({@code namespace:key}) the platform already produces upstream:
 * <ul>
 *   <li>{@code RATIO:<KEY>} — spreading-derived ratio (NET_LEVERAGE, DSCR, CURRENT_RATIO, …)</li>
 *   <li>{@code TREND:<KEY>} — spreading trend (REVENUE_GROWTH, EBITDA_GROWTH, DEBT_GROWTH)</li>
 *   <li>{@code FINANCIAL:<KEY>} — a spread line (REVENUE, EBITDA, TOTAL_DEBT, …)</li>
 *   <li>{@code RATING:GRADE|MODEL_GRADE|PD|LGD|EAD} — the authoritative rating</li>
 *   <li>{@code DEAL:SEGMENT|JURISDICTION|FACILITY_TYPE|AMOUNT|TENOR|SECURED|COLLATERAL_VALUE|COLLATERAL_COVERAGE}</li>
 * </ul>
 * Returns the value as a string (numbers rounded), or {@code null} when the
 * datapoint isn't available yet — the engine then leaves the parameter unanswered
 * rather than inventing a value. Extend the switch to bind more modules.
 *
 * <h2>ABSENT is not ZERO</h2>
 * <p>{@code null} means <b>the owning module has published no figure</b>. It does NOT mean
 * "the figure is zero". A genuine {@code 0} is a statement about the business — a borrower
 * with no debt has net leverage {@code 0.0} and gearing {@code 0.0}, which is a STRONG credit
 * signal and the best band on every leverage scorecard — so it is resolved and returned as
 * {@code "0"} like any other figure. Collapsing it to {@code null} would make the cleanest
 * balance sheet in the book answer FEWER scored parameters than a leveraged one, and would
 * leave a MANDATORY leverage parameter permanently unanswerable.</p>
 *
 * <p>Presence is therefore tested on the KEY, never on the value: {@code in.ratios()} /
 * {@code in.latestFinancials()} are consulted directly rather than through
 * {@code CreditInputsDto.ratio(..)} / {@code financial(..)}, whose {@code getOrDefault(key, 0.0)}
 * convention cannot tell an absent key from a zero one. This resolver never recomputes a figure
 * — the spreading module owns the ratio set and this reports what that owner published,
 * verbatim.</p>
 *
 * <h2>…but a figure the analyst has not confirmed is not quotable at all</h2>
 * <p>Key-presence alone is NOT sufficient for the three spread-derived namespaces. The standard
 * ratio set is emitted UNCONDITIONALLY — {@code StandardRatios.compute(Map.of())} returns every
 * key at {@code 0.0}, which is what its own key-set self-check relies on — so a deal with NO
 * SPREAD AT ALL still publishes {@code NET_LEVERAGE = 0.0}. Treating that as a figure would let a
 * borrower with no financials on file auto-answer a MANDATORY leverage parameter in the best band
 * and have the scorecard confirmed. So RATIO / TREND / FINANCIAL additionally require
 * {@code spreadConfirmed}: until the analyst has confirmed the spread the platform has no
 * spread-derived figure it may quote, which is exactly the rule
 * {@code QuestionnaireAutofillService.fromModule(..)} already applies to the same three
 * namespaces — stated here once, for both consumers. RATING and DEAL are unaffected: they are
 * owned elsewhere and do not come from the spread.</p>
 *
 * <h2>…and a ratio whose denominator is undefined is ABSENT, not zero either</h2>
 * <p>{@code StandardRatios} publishes the same {@code 0.0} for a genuinely-zero ratio and for an
 * UNDEFINED one, because {@code safeDiv(num, den, 0.0)} falls back to {@code 0.0} on a ~0
 * denominator — so a confirmed spread with zero EBITDA reports {@code NET_LEVERAGE = 0.0} exactly
 * like a borrower with no debt at all. Treating that as a figure is the inverse of the bug above
 * and worse in consequence: it puts the WEAKEST balance sheet in the book in the BEST leverage
 * band, and on a {@code ratingModelOfRecord} definition that band reaches the authoritative grade.
 *
 * <p>So the RATIO namespace additionally consults {@link StandardRatios#undefinedKeys} — which is
 * where the knowledge belongs, beside the ratio definitions, so that this resolver still never
 * recomputes a figure or owns a denominator. An undefined ratio resolves to {@code null} and the
 * parameter is left unanswered; for a MANDATORY parameter that means a human must answer it before
 * the scorecard can be confirmed, which is the correct outcome when the figure does not exist.
 * The ratio VALUES published by {@code StandardRatios} are untouched, so no existing grade,
 * covenant norm or price moves.</p>
 */
@Component
public class ModuleSourceResolver {

    public String resolve(String ref, CreditInputsDto in, Rating rating) {
        if (ref == null || !ref.contains(":")) return null;
        String[] parts = ref.split(":", 2);
        String ns = parts[0].trim().toUpperCase(Locale.ROOT);
        String key = parts[1].trim();
        // The three spread-derived namespaces quote figures the analyst must have confirmed first;
        // the standard ratio set is emitted unconditionally, so key-presence alone would let an
        // unspread deal answer from an all-zero degenerate set. See the class javadoc.
        boolean spreadDerived = ns.equals("RATIO") || ns.equals("TREND") || ns.equals("FINANCIAL");
        if (spreadDerived && !in.spreadConfirmed()) return null;
        switch (ns) {
            case "RATIO": {
                // Presence on the KEY, not the value — a published 0.0 ratio is a real figure.
                if (in.ratios() == null) return null;
                String k = key.toUpperCase(Locale.ROOT);
                // ...UNLESS the published 0.0 is safeDiv's fallback rather than a figure. A
                // borrower with real debt and zero EBITDA has leverage that is not a number, and
                // quoting it as 0.0 would score the weakest balance sheet in the book in the BEST
                // leverage band. StandardRatios owns which figure is each ratio's denominator and
                // is asked; re-deriving it here would give a deterministic figure a second owner.
                // An undefined ratio is ABSENT, so the parameter is left unanswered — which, for a
                // mandatory parameter, means the scorecard cannot be confirmed until a human
                // answers it, instead of being confirmed on a fallback nobody chose.
                if (StandardRatios.undefinedKeys(in.latestFinancials()).contains(k)) return null;
                Double v = in.ratios().get(k);
                return v == null ? null : num(v);
            }
            case "TREND": {
                if (in.trends() == null) return null;
                Double v = in.trends().get(key.toUpperCase(Locale.ROOT));
                return v == null ? null : num(v);
            }
            case "FINANCIAL": {
                // Presence on the KEY, not the value — a spread line genuinely reported as 0
                // (no long-term debt, no interest expense) is a figure, not a missing datapoint.
                if (in.latestFinancials() == null) return null;
                Double v = in.latestFinancials().get(key.toUpperCase(Locale.ROOT));
                return v == null ? null : num(v);
            }
            case "RATING": {
                if (rating == null) return null;
                return switch (key.toUpperCase(Locale.ROOT)) {
                    case "GRADE" -> rating.getFinalGrade();
                    case "MODEL_GRADE" -> rating.getModelGrade();
                    case "PD" -> num(rating.getPd());
                    case "LGD" -> num(rating.getLgd());
                    case "EAD" -> num(rating.getEad());
                    default -> null;
                };
            }
            case "DEAL": {
                return switch (key.toUpperCase(Locale.ROOT)) {
                    case "SEGMENT" -> in.segment();
                    case "JURISDICTION" -> in.jurisdiction();
                    case "FACILITY_TYPE" -> in.facilityType();
                    case "AMOUNT" -> num(in.requestedAmount());
                    case "TENOR" -> String.valueOf(in.tenorMonths());
                    case "SECURED" -> String.valueOf(in.secured());
                    case "COLLATERAL_VALUE" -> num(in.collateralValue());
                    case "COLLATERAL_COVERAGE" -> in.requestedAmount() > 0
                            ? num(in.collateralValue() / in.requestedAmount()) : null;
                    default -> null;
                };
            }
            default:
                return null;
        }
    }

    private static String num(double v) {
        double r = Math.round(v * 10000.0) / 10000.0;
        return r == Math.floor(r) ? String.valueOf((long) r) : String.valueOf(r);
    }
}
