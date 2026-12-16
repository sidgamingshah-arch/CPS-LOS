package com.helix.config.service;

import com.helix.common.web.HumanText;
import com.helix.common.formula.FormulaEvaluator;
import com.helix.common.formula.FormulaGraph;
import com.helix.common.taxonomy.CanonicalChart;
import com.helix.common.taxonomy.StandardRatios;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Authoring gate for the two master types that carry ANALYST-AUTHORED FORMULAS —
 * {@code FINANCIAL_TEMPLATE} (chart-of-accounts augmentation: extra input lines, derived
 * lines, ratios) and {@code PROJECTION_TEMPLATE} (a multi-year driver model). Both are
 * evaluated downstream by {@link FormulaEvaluator}, whose unknown-identifier convention is
 * deliberately conservative: an unresolved reference is 0. That is right at RUNTIME (a spread
 * must not explode because one line is absent for a period) and catastrophic at AUTHORING
 * time — {@code "REVENEU / COGS"} would compute 0 forever, and that figure flows into
 * rating and pricing. "Deterministic figures throughout" therefore requires the typo to be
 * rejected at maker-submit, which is what this validator does.
 *
 * <p>What is checked (each rejection names the offending line key AND the reason):
 * <ol>
 *   <li><b>Structure</b> — unbalanced parentheses / trailing tokens / an empty formula, caught
 *       here instead of 400-ing every {@code POST /spread} and {@code GET /analysis} for
 *       every deal that resolves the template.</li>
 *   <li><b>Function calls</b> — the evaluator's function set is closed
 *       ({@link FormulaEvaluator#FUNCTION_SIGNATURES}). An unknown function name, a wrong
 *       argument count, a missing comma / closing paren in an argument list and a chained
 *       comparison are all structural errors reported by
 *       {@link FormulaEvaluator#analyse(String)}, so they are refused at maker-submit rather
 *       than blowing up {@code POST /spread} for every deal that resolves the template.</li>
 *   <li><b>Unknown identifiers</b> — every reference must resolve inside the template's legal
 *       namespace (see the two {@code validate*} methods for what that is per type). A function
 *       name written WITHOUT its parentheses ({@code "MIN"}) reads as an identifier, so it is
 *       reported with the signature it should have used.</li>
 *   <li><b>Cycles / forward references</b> — via {@link FormulaGraph} (Kahn).</li>
 *   <li><b>Key collisions</b> — a derived key equal to a canonical chart key silently created a
 *       DUPLICATE spread cell; a ratio key equal to a standard ratio was SILENTLY DROPPED.
 *       Both are now explained and rejected.</li>
 * </ol>
 *
 * <p>Deliberate asymmetry on ordering. origination-service evaluates a FINANCIAL_TEMPLATE's
 * derived lines in DEPENDENCY order, so a forward reference there is merely untidy and is
 * accepted. risk-service's {@code ProjectionService} evaluates projection lines strictly in
 * DECLARATION order (each year re-seeds its variable map), so a forward reference there WOULD
 * resolve to 0 — it is rejected. The rule is the same in both cases ("nothing may silently
 * resolve to 0"); only the consumer's evaluation order differs.
 */
@Component
public class TemplateFormulaValidator {

    public static final String FINANCIAL_TEMPLATE = "FINANCIAL_TEMPLATE";
    public static final String PROJECTION_TEMPLATE = "PROJECTION_TEMPLATE";

    /**
     * The canonical chart of accounts — input + derived lines in chart order — which is the legal
     * identifier namespace a FINANCIAL_TEMPLATE formula may draw on, over and above its own
     * declared lines.
     *
     * <p>MAINTENANCE NOTE: this used to be a verbatim COPY of origination-service's
     * {@code CanonicalTaxonomy} key lists, kept here because config-service is UPSTREAM of every
     * consumer and cannot depend on a downstream service's module. That copy carried a real,
     * one-directional drift hazard — a key REMOVED from the chart but left here kept a dead
     * reference authorable, and the evaluator resolves a dead reference to 0, i.e. a silently
     * wrong deterministic figure feeding rating and pricing.
     *
     * <p>That hazard is now GONE for the KEY LISTS, not merely documented: the chart and the
     * standard ratio set were promoted to {@link CanonicalChart} / {@link StandardRatios} in
     * helix-common, which both this validator and origination-service's engine read. There is one
     * definition of each, and each is checked at class load against the arithmetic that produces
     * it, so the namespace this gate enforces cannot diverge from the chart the engine spreads.
     * {@code scripts/e2e_taxonomy_shared.py} asserts the shared-source properties end-to-end;
     * {@code scripts/e2e_formula_authoring.py} still submits a template referencing every
     * canonical key.
     *
     * <p>CLOSED (was "still outstanding"): the extraction-field → canonical-key
     * {@code extractionMap} used to carry VALUES with no tie to {@link CanonicalChart}, so a
     * renamed chart key left the map pointing at a dead key and silently dropped the line from the
     * spread — where it then arrived downstream as {@code 0.0}, indistinguishable from a real zero,
     * on the figure path. Those values are now resolved against the SAME {@link CanonicalChart}
     * definition the engine spreads, at authoring time: see
     * {@link #extractionMapErrors(Object, Set, Set, Set)}.
     */
    private static final List<String> CANONICAL_LINES = CanonicalChart.ALL_LINES;

    /**
     * The canonical lines a figure may be ENTERED on — the only canonical half of the legal target
     * namespace for an {@code extractionMap} value. Read from the same {@link CanonicalChart} the
     * engine spreads, so it cannot drift from it.
     */
    private static final Set<String> CANONICAL_INPUT_LINES = Set.copyOf(CanonicalChart.INPUT_LINES);

    /** Base-year / prior-year variable prefixes constructed by risk-service's ProjectionService. */
    private static final String BASE_PREFIX = "base_";
    private static final String PREV_PREFIX = "prev_";

    /** Only the first few problems are reported, so an error message stays readable. */
    private static final int MAX_REPORTED = 8;

    /**
     * Validates an authored master payload. A no-op for every master type that carries no
     * formulas, so it is safe to call unconditionally from the submit path.
     *
     * @throws ApiException 400 naming each offending line key and the reason
     */
    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        String type = masterType.toUpperCase();
        if (!FINANCIAL_TEMPLATE.equals(type) && !PROJECTION_TEMPLATE.equals(type)) return;
        Map<String, Object> body = payload == null ? Map.of() : payload;
        // An empty payload (or one with no templateKey) parses downstream to the literal
        // template key "(none)" — an ACTIVE master indistinguishable from "no template
        // resolved". Reject it here rather than let it become the resolved template of record.
        if (text(body.get("templateKey")) == null) {
            throw ApiException.badRequest(type + " '" + recordKey + "' rejected — payload declares no "
                    + "'templateKey'; a template with no key resolves as \"(none)\" and cannot be "
                    + "told apart from an unresolved template");
        }
        List<String> errors = FINANCIAL_TEMPLATE.equals(type)
                ? validateFinancialTemplate(body)
                : validateProjectionTemplate(body);
        if (!errors.isEmpty()) {
            throw ApiException.badRequest(reject(type, recordKey, errors));
        }
    }

    private String reject(String type, String recordKey, List<String> errors) {
        List<String> shown = errors.size() <= MAX_REPORTED ? errors : errors.subList(0, MAX_REPORTED);
        StringBuilder sb = new StringBuilder(type + " '" + recordKey + "' rejected — "
                + errors.size() + " formula problem(s) would produce silently wrong deterministic "
                + "figures: ");
        for (int i = 0; i < shown.size(); i++) {
            if (i > 0) sb.append("; ");
            sb.append(shown.get(i));
        }
        if (errors.size() > shown.size()) {
            sb.append("; … and ").append(errors.size() - shown.size()).append(" more");
        }
        return sb.toString();
    }

    // ============================================================ FINANCIAL_TEMPLATE

    /**
     * Legal namespace for a FINANCIAL_TEMPLATE formula (both derived lines and ratios): the
     * canonical input + derived chart, this template's {@code extraInputLines}, and its
     * {@code extraDerivedLines}. Ratios may not reference other ratios (origination-service
     * evaluates them over the period's VALUES map, not the ratio map) — hence a standard ratio
     * key such as {@code DSCR} is NOT a legal identifier.
     */
    private List<String> validateFinancialTemplate(Map<String, Object> payload) {
        List<String> errors = new ArrayList<>();
        List<Entry> inputs = entries(payload.get("extraInputLines"), "extraInputLines", false, errors);
        List<Entry> derived = entries(payload.get("extraDerivedLines"), "extraDerivedLines", true, errors);
        List<Entry> ratios = entries(payload.get("extraRatios"), "extraRatios", true, errors);

        // ---- key collisions (defect: silent duplicate cell / silent drop)
        Set<String> inputKeys = new LinkedHashSet<>();
        for (Entry in : inputs) {
            if (CanonicalChart.isCanonicalLine(in.key())) {
                errors.add("extraInputLines['" + in.key() + "'] collides with the canonical chart line '"
                        + in.key() + "' — the canonical line is already spread, so this would list the "
                        + "same cell twice; rename the extra line");
            } else if (!inputKeys.add(in.key())) {
                errors.add("extraInputLines['" + in.key() + "'] is declared more than once");
            }
        }
        Set<String> derivedKeys = new LinkedHashSet<>();
        for (Entry d : derived) {
            if (CanonicalChart.isCanonicalLine(d.key())) {
                errors.add("extraDerivedLines['" + d.key() + "'] collides with the canonical chart line '"
                        + d.key() + "' — it would create a DUPLICATE spread cell for that taxonomy key "
                        + "(the engine already computes it); rename the derived line");
            } else if (inputKeys.contains(d.key())) {
                errors.add("extraDerivedLines['" + d.key() + "'] collides with extraInputLines['"
                        + d.key() + "'] — a key is either entered or computed, not both");
            } else if (!derivedKeys.add(d.key())) {
                errors.add("extraDerivedLines['" + d.key() + "'] is declared more than once");
            }
        }
        Set<String> ratioKeys = new LinkedHashSet<>();
        for (Entry r : ratios) {
            if (StandardRatios.isStandard(r.key())) {
                errors.add("extraRatios['" + r.key() + "'] collides with the standard ratio '" + r.key()
                        + "' — the standard set always wins, so this formula would be SILENTLY DROPPED; "
                        + "rename it (e.g. '" + r.key() + "_ADJ')");
            } else if (!ratioKeys.add(r.key())) {
                errors.add("extraRatios['" + r.key() + "'] is declared more than once");
            }
        }

        // ---- structure + identifier resolution. Canonical keys come FIRST so the "legal
        // references" excerpt in an error message leads with the chart, as it always has.
        Set<String> namespace = new LinkedHashSet<>(CANONICAL_LINES);
        namespace.addAll(inputKeys);
        namespace.addAll(derivedKeys);
        Map<String, Set<String>> deps = new LinkedHashMap<>();
        for (Entry d : derived) {
            Set<String> refs = check("extraDerivedLines", d, namespace, errors);
            Set<String> intra = new LinkedHashSet<>(refs);
            intra.retainAll(derivedKeys);
            deps.putIfAbsent(d.key(), intra);
        }
        for (Entry r : ratios) {
            check("extraRatios", r, namespace, errors);
        }

        // ---- cycles. origination-service evaluates derived lines in DEPENDENCY order, so a
        // forward reference is fine; a cycle can never be evaluated and is rejected.
        FormulaGraph.Order order = FormulaGraph.order(deps);
        if (!order.acyclic()) {
            errors.add("extraDerivedLines " + HumanText.list(order.cyclic()) + " form a circular dependency — no "
                    + "evaluation order exists, so every line in the cycle would resolve to 0");
        }

        // ---- the doc-intel → spread bridge's extraction map, whose VALUES are spread targets.
        errors.addAll(extractionMapErrors(payload.get("extractionMap"), inputKeys, derivedKeys, ratioKeys));
        return errors;
    }

    /**
     * Resolves every {@code extractionMap} VALUE against the chart the engine actually spreads.
     *
     * <p>{@code payload.extractionMap} is {extraction field name → the spread line the extracted
     * figure is written to}. origination-service merges it over its built-in default and writes
     * {@code lines.put(value, …)} with no check on the target, so a value naming a line that does
     * not exist used to be discovered only as a wrong figure: the extracted REVENUE lands on a cell
     * nothing reads, the REVENUE line stays absent, and {@code CreditInputsDto.financial()} reads an
     * absent line as {@code 0.0} — a missing figure indistinguishable from a real zero, on the
     * deterministic path into rating and pricing. The map's values were a self-declared copy of the
     * chart keys with nothing tying them to the chart; this is that tie, applied where it can still
     * be refused instead of discovered.
     *
     * <p>The legal target namespace is exactly the set of cells a figure may be ENTERED on:
     * {@link CanonicalChart#INPUT_LINES} plus this template's own {@code extraInputLines}. Each
     * other case is refused with the specific thing that would go wrong:
     * <ul>
     *   <li>a canonical DERIVED or cash-flow line — the engine computes it and
     *       {@code POST /spread} REJECTS a period that supplies one, so every deal resolving this
     *       template would fail to draft a spread at all;</li>
     *   <li>one of this template's own {@code extraDerivedLines} — the entered value wins and the
     *       declared formula is dropped with only a log line to say so;</li>
     *   <li>one of its {@code extraRatios} — a ratio is computed from the spread, never a cell in
     *       it, so the figure goes nowhere;</li>
     *   <li>anything else — a dead key, the silent-zero defect above.</li>
     * </ul>
     *
     * <p>What is NOT refused, because it is merely unusual rather than provably wrong: many field
     * names mapping to one line (that is the point — {@code revenue}/{@code sales}/{@code turnover}
     * all mean REVENUE), a target that is an input line of a DIFFERENT chart than the author
     * expected, and keys in any case or with surrounding space (the consumer trims and lower-cases
     * them). An omitted map is not an error either: the consumer then applies its built-in default,
     * which is the documented behaviour.
     *
     * @param raw        the raw {@code payload.extractionMap} value, or null when omitted
     * @param inputKeys  this template's own extra INPUT line keys (legal targets)
     * @param derivedKeys this template's own derived line keys (computed, never entered)
     * @param ratioKeys  this template's own ratio keys (computed over the values, not cells)
     */
    private List<String> extractionMapErrors(Object raw, Set<String> inputKeys,
                                             Set<String> derivedKeys, Set<String> ratioKeys) {
        List<String> errors = new ArrayList<>();
        if (raw == null) {
            return errors;
        }
        if (!(raw instanceof Map<?, ?> map)) {
            errors.add("extractionMap must be an object {extractionFieldName: lineKey} — anything "
                    + "else is discarded when the template is resolved, so the governed mapping this "
                    + "master claims to carry would not exist and the consumer's built-in default "
                    + "would silently apply in its place");
            return errors;
        }
        Map<String, String> byField = new LinkedHashMap<>();
        for (Map.Entry<?, ?> entry : map.entrySet()) {
            String field = text(entry.getKey());
            if (field == null) {
                errors.add("extractionMap declares an entry with a blank extraction field name — it "
                        + "can never match an extracted field, so the mapping would be silently ignored");
                continue;
            }
            String target = text(entry.getValue());
            if (target == null) {
                errors.add("extractionMap['" + field + "'] names no target line — the extracted "
                        + "figure would be silently dropped");
                continue;
            }
            // The consumer lower-cases (and trims) the field name before looking it up, so two
            // entries differing only in case are ONE entry there and one of the two targets is lost.
            String lookup = field.toLowerCase(Locale.ROOT);
            String prior = byField.putIfAbsent(lookup, target);
            if (prior != null && !prior.equals(target)) {
                errors.add("extractionMap['" + field + "'] maps to '" + target + "' while another "
                        + "entry maps the same extraction field ('" + lookup + "' once lower-cased) to '"
                        + prior + "' — the consumer keeps only one of the two, so a figure would land "
                        + "on an unpredictable line; declare the field once");
                continue;
            }
            if (CANONICAL_INPUT_LINES.contains(target) || inputKeys.contains(target)) {
                continue;                                   // a cell a figure may be entered on
            }
            errors.add("extractionMap['" + field + "'] -> '" + target + "' "
                    + badTarget(target, derivedKeys, ratioKeys));
        }
        return errors;
    }

    /** Why this extraction target is not a cell an extracted figure can be written to. */
    private String badTarget(String target, Set<String> derivedKeys, Set<String> ratioKeys) {
        if (CanonicalChart.isDerived(target)) {
            return "is a canonical line the engine COMPUTES"
                    + (CanonicalChart.isCashFlow(target) ? " (cash-flow statement)" : "")
                    + " — a spread that supplies it is rejected outright, so no deal resolving this "
                    + "template could draft a spread from an extraction at all; map the input line it "
                    + "is derived from instead (e.g. total_debt -> LONG_TERM_DEBT)";
        }
        if (derivedKeys.contains(target)) {
            return "is this template's own extraDerivedLines['" + target + "'], which is computed "
                    + "from its formula — an extracted value for it overrides the formula and the "
                    + "declared line is dropped; map the input line it is computed from";
        }
        if (ratioKeys.contains(target)) {
            return "is this template's own extraRatios['" + target + "'] — a ratio is computed from "
                    + "the spread, never a cell in it, so the extracted figure would go nowhere";
        }
        return "is not a line of the canonical chart and this template declares no "
                + "extraInputLines['" + target + "'] — the extracted figure would be written to a "
                + "cell nothing reads, while the line it was meant to fill stays ABSENT and is read "
                + "downstream as 0.0, which is indistinguishable from a real zero on the rating and "
                + "pricing path. Legal targets: " + sample(new LinkedHashSet<>(CanonicalChart.INPUT_LINES))
                + " plus this template's extraInputLines";
    }

    // ============================================================ PROJECTION_TEMPLATE

    /**
     * Legal namespace for a PROJECTION_TEMPLATE line formula, exactly as risk-service's
     * {@code ProjectionService.compute(...)} builds its variable map for each projected year:
     * the template's driver keys, {@code base_<LINE>} (the base-year actual of any declared
     * line), {@code prev_<LINE>} (the prior projected year), and {@code <LINE>} for a line
     * computed EARLIER in declaration order this year.
     * <p>A line's {@code seedFrom} is deliberately NOT checked here: it names a line of the
     * DEAL'S SPREAD (the canonical chart plus whatever the deal's FINANCIAL_TEMPLATE adds), so
     * whether a given value is legal depends on which financial template resolves for the
     * borrower — knowledge this validator does not have. Rejecting a legitimate {@code seedFrom}
     * (a valid reference to a financial template's extra input line) would be worse than the
     * base-of-0 it would catch, so that check belongs where both templates can be resolved
     * together, not here.
     */
    private List<String> validateProjectionTemplate(Map<String, Object> payload) {
        List<String> errors = new ArrayList<>();
        List<Entry> drivers = entries(payload.get("drivers"), "drivers", false, errors);
        List<Entry> lines = entries(payload.get("lines"), "lines", true, errors);

        Set<String> driverKeys = new LinkedHashSet<>();
        for (Entry d : drivers) {
            if (!driverKeys.add(d.key())) {
                errors.add("drivers['" + d.key() + "'] is declared more than once");
            }
        }
        Set<String> lineKeys = new LinkedHashSet<>();
        for (Entry l : lines) {
            if (driverKeys.contains(l.key())) {
                errors.add("lines['" + l.key() + "'] collides with drivers['" + l.key() + "'] — the "
                        + "computed line would SHADOW the driver assumption mid-year; rename one");
            } else if (!lineKeys.add(l.key())) {
                errors.add("lines['" + l.key() + "'] is declared more than once");
            }
        }
        Set<String> namespace = new LinkedHashSet<>(driverKeys);
        namespace.addAll(lineKeys);
        for (String k : lineKeys) {
            namespace.add(BASE_PREFIX + k);
            namespace.add(PREV_PREFIX + k);
        }

        Map<String, Set<String>> deps = new LinkedHashMap<>();
        List<String> declared = new ArrayList<>(lineKeys);
        for (Entry l : lines) {
            Set<String> refs = check("lines", l, namespace, errors);
            Set<String> intra = new LinkedHashSet<>(refs);
            intra.retainAll(lineKeys);
            deps.putIfAbsent(l.key(), intra);
            // Declaration-order semantics: only an EARLIER line is in scope this year.
            int at = declared.indexOf(l.key());
            if (at < 0) continue;   // already reported (duplicate / driver collision)
            for (String ref : intra) {
                if (declared.indexOf(ref) >= at) {
                    errors.add("lines['" + l.key() + "'] references '" + ref + "', which is declared "
                            + (ref.equals(l.key()) ? "as itself" : "after it")
                            + " — the projection engine computes lines in declaration order, so '"
                            + ref + "' would resolve to 0; move it above, or reference '"
                            + PREV_PREFIX + ref + "' for the prior year");
                }
            }
        }
        FormulaGraph.Order order = FormulaGraph.order(deps);
        if (!order.acyclic()) {
            errors.add("lines " + HumanText.list(order.cyclic()) + " form a circular dependency within the projected "
                    + "year — reference '" + PREV_PREFIX + "<LINE>' to depend on the prior year instead");
        }
        return errors;
    }

    // ============================================================ shared

    /** One authored {@code {key, label, formula}} row, already normalised. */
    private record Entry(String key, String formula) { }

    /**
     * Reads a payload list of authored rows. Rejects a row that is not an object, that has no
     * key, or (when {@code formulaRequired}) that declares no formula — every one of those is
     * silently skipped by the consumers today, which is how a declared line ends up simply
     * never appearing.
     */
    private List<Entry> entries(Object raw, String path, boolean formulaRequired, List<String> errors) {
        List<Entry> out = new ArrayList<>();
        if (raw == null) return out;
        if (!(raw instanceof List<?> list)) {
            errors.add(path + " must be a list of {key,label" + (formulaRequired ? ",formula" : "") + "} objects");
            return out;
        }
        for (int i = 0; i < list.size(); i++) {
            Object o = list.get(i);
            if (!(o instanceof Map<?, ?> m)) {
                errors.add(path + "[" + i + "] is not an object — it would be silently ignored");
                continue;
            }
            String key = text(m.get("key"));
            String formula = text(m.get("formula"));
            if (key == null) {
                errors.add(path + "[" + i + "] declares no 'key' — it would be silently ignored");
                continue;
            }
            if (formulaRequired && formula == null) {
                errors.add(path + "['" + key + "'] declares no 'formula' — the line would be listed "
                        + "in the chart but never computed");
                continue;
            }
            out.add(new Entry(key, formula));
        }
        return out;
    }

    /**
     * Parses one formula and resolves its identifiers against {@code namespace}. Returns the
     * referenced identifiers (empty when the formula did not parse).
     * <p>{@code analyse} reports every structural problem the grammar can have — including a
     * call to a function that does not exist and a call with the wrong number of arguments —
     * so a bad function call is refused HERE, at authoring time, rather than at spread time.
     */
    private Set<String> check(String path, Entry e, Set<String> namespace, List<String> errors) {
        FormulaEvaluator.Analysis a = FormulaEvaluator.analyse(e.formula());
        if (!a.ok()) {
            errors.add(path + "['" + e.key() + "'] formula " + a.error());
            return Set.of();
        }
        for (String id : a.identifiers()) {
            if (namespace.contains(id)) continue;
            String asFunction = FormulaEvaluator.functionSignature(id);
            if (asFunction != null) {
                errors.add(path + "['" + e.key() + "'] references '" + id + "' as a line, but '"
                        + id + "' is a FUNCTION — call it as " + asFunction);
            } else {
                errors.add(path + "['" + e.key() + "'] references unknown identifier '" + id
                        + "' — it would silently evaluate to 0. Legal references: "
                        + sample(namespace) + ". Functions: "
                        + String.join(", ", FormulaEvaluator.FUNCTION_SIGNATURES));
            }
        }
        return a.identifiers();
    }

    /** A short, readable excerpt of the legal namespace for the error message. */
    private String sample(Set<String> namespace) {
        List<String> all = new ArrayList<>(namespace);
        if (all.size() <= 12) return String.join(", ", all);
        return String.join(", ", all.subList(0, 12)) + ", … (" + all.size() + " total)";
    }

    private String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
