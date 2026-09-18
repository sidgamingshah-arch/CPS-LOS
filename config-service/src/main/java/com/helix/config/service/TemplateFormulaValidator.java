package com.helix.config.service;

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
     * <p>STILL OUTSTANDING (a separate change, deliberately not folded in here): the
     * extraction-field → canonical-key {@code extractionMap} is a self-declared verbatim copy pair
     * between {@code MasterSeeder.defaultExtractionMap()} and origination-service's built-in
     * fallback. Its VALUES are canonical keys with no tie to {@link CanonicalChart}, so a renamed
     * chart key would leave both maps pointing at a dead key and silently drop the line from the
     * spread — the same class of defect, in the doc-intel → spread bridge rather than here.
     * {@link CanonicalChart#isCanonicalLine(String)} is the hook to close it with.
     */
    private static final List<String> CANONICAL_LINES = CanonicalChart.ALL_LINES;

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
            errors.add("extraDerivedLines " + order.cyclic() + " form a circular dependency — no "
                    + "evaluation order exists, so every line in the cycle would resolve to 0");
        }
        return errors;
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
            errors.add("lines " + order.cyclic() + " form a circular dependency within the projected "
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
