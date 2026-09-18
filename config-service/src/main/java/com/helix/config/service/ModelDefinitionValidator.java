package com.helix.config.service;

import com.helix.common.taxonomy.CanonicalChart;
import com.helix.common.taxonomy.StandardRatios;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Authoring gate for the one master type that carries a CREDIT-CONSEQUENTIAL SCORECARD —
 * {@code MODEL_DEFINITION}. The sibling of {@link TemplateFormulaValidator}, for the same
 * reason and with the same structure: the consumer (risk-service {@code ModelDefs} /
 * {@code Scorer} / {@code ConstraintValidator} / {@code ModuleSourceResolver}) is deliberately
 * TOLERANT — an unknown field is ignored, a missing field defaults, an unresolvable parameter
 * source returns {@code null}, an unparseable visibility guard fails OPEN, and a question with
 * no options simply never scores. Every one of those is right at RUNTIME (a rating render must
 * not explode because one master row is half-authored) and catastrophic at AUTHORING time,
 * because the silent outcome is a scorecard that computes a composite from FEWER parameters
 * than the author declared — and when the model is the rating model of record that composite
 * becomes the grade, the PD and the price.
 *
 * <p>"Deterministic figures throughout" therefore requires the malformed model to be rejected
 * at maker-submit (and again at checker-approve), naming the offending key — which is what this
 * validator does. It NEVER repairs a payload; a rejection is a 400 with a precise message.</p>
 *
 * <p>What is checked, error by error (each names the offending component key):
 * <ol>
 *   <li><b>Component keys</b> — a missing {@code modelKey}, a section/question with no key, a
 *       DUPLICATE section or question key (the engine resolves a question key to the FIRST
 *       match and stores answers keyed by question key alone, so a duplicate silently shadows
 *       its twin and they share one answer row), an unknown question {@code type}, an unknown
 *       {@code selector} field (a typo'd selector key is IGNORED, which promotes the model to a
 *       wildcard default that then applies to EVERY deal — this is precisely how a wrong
 *       scorecard gets picked).</li>
 *   <li><b>Weights</b> — a negative weight (silently dropped by the scorer), and, where the
 *       payload DECLARES a total ({@code weightTotal} at model or section level), a set of
 *       weights that does not sum to it. The declaration is optional on purpose: the platform's
 *       own shipped models deliberately do not normalise question weights to 1 (the scorer takes
 *       a weighted MEAN, so any positive scale is equivalent), and inventing a
 *       must-sum-to-one rule would reject them.</li>
 *   <li><b>Identifier resolution</b> — a {@code MODULE} parameter source whose {@code ref} the
 *       engine's resolver cannot resolve, and a {@code visibleWhen} guard that either does not
 *       parse or references a question the model does not declare (both silently and
 *       permanently change which parameters score).</li>
 *   <li><b>Band tables</b> — a per-question {@code scoreBands} table that is non-monotonic or
 *       self-overlapping (the scorer takes the FIRST matching band, so an out-of-order band is
 *       unreachable), and a model-level {@code scoring.bands} ladder with a duplicate cut-point
 *       (overlap) or no floor (gap — a composite below the lowest declared cut-point falls
 *       through to the engine's hard-coded literal {@code "WEAK"}, a band the model never
 *       declared).</li>
 *   <li><b>Scale</b> — a model-level PD outside (0,1], a grade that is not on the master
 *       {@code GRADE_SCALE} ladder, a PD ladder that inverts as the grade worsens, and a
 *       standardised-scale or external-agency-scale mapping that is CLAIMED but incomplete
 *       (a declared band with no standardised grade, an agency named with no mapping, an
 *       agency grade that is not on that agency's own published scale). Read
 *       {@link #SCALE_BLOCK_STATUS} before touching these messages: the scale block is
 *       DECLARED reference data that no engine reads today, so its findings must be about the
 *       declaration and must not claim a consequence in the rating path.</li>
 * </ol>
 *
 * <p>Deliberate asymmetry with {@link TemplateFormulaValidator}: findings are two-tier.
 * A defect this validator can PROVE from the payload plus config-service's own masters is an
 * ERROR (400). A defect that depends on state config-service cannot see is a WARNING, surfaced
 * by {@link #inspect} for the Model Builder to render inline but never blocking a submit. The
 * canonical example is a {@code RATIO:<KEY>} parameter source: the legal ratio namespace is the
 * standard set PLUS whatever the deal's {@code FINANCIAL_TEMPLATE} adds, and which template
 * resolves depends on the borrower — so an unrecognised ratio key is reported, not refused
 * (every CAM-format pack in the platform sources template-specific ratios this way).</p>
 */
@Component
public class ModelDefinitionValidator {

    public static final String MODEL_DEFINITION = "MODEL_DEFINITION";

    /** The question types risk-service's {@code ModelDefs} gives meaning to. */
    private static final Set<String> QUESTION_TYPES = Set.of("DROPDOWN", "NUMBER", "ITERATIVE", "INPUT");
    /** The only selector fields {@code ModelResolveService} reads; anything else is ignored. */
    private static final Set<String> SELECTOR_FIELDS = Set.of("jurisdiction", "sector", "segment");
    /** Section kinds the UI renders; an unknown kind still scores, so it is a warning only. */
    private static final Set<String> SECTION_KINDS = Set.of("QUALITATIVE", "QUANTITATIVE");
    private static final Set<String> SOURCE_KINDS = Set.of("MODULE", "STANDALONE");
    private static final Set<String> ITEM_FIELD_TYPES = Set.of("INPUT", "NUMBER");

    /**
     * MAINTENANCE NOTE (the ONE deliberate copy in this class): the authoritative
     * parameter-source namespaces live in risk-service's {@code ModuleSourceResolver}, whose
     * {@code switch} is a compile-time constant of that module. config-service is UPSTREAM of
     * every consumer and must validate a master with no runtime dependency on a downstream
     * service, so the namespace list and the two CLOSED key sets below are a verbatim copy.
     * Drift is bounded and one-directional: a namespace/key ADDED downstream but not here
     * rejects a legitimate ref loudly at submit (caught by {@code scripts/e2e_model_builder.py},
     * which submits a model referencing every closed-set key and asserts it is accepted); a key
     * REMOVED downstream but left here accepts a ref that resolves to nothing. Keep in step.
     *
     * <p>Note the contrast with the RATIO / FINANCIAL namespaces below, which are NOT copied: the
     * canonical chart and the standard ratio set were promoted to {@link CanonicalChart} /
     * {@link StandardRatios} in helix-common, so this validator reads the same definition the
     * spreading engine computes from. Promoting {@code ModuleSourceResolver}'s namespaces the same
     * way is the clean way to remove this copy too.
     */
    private static final Set<String> MODULE_NAMESPACES =
            Set.of("RATIO", "TREND", "FINANCIAL", "RATING", "DEAL");

    /** CLOSED key set — {@code ModuleSourceResolver}'s RATING switch returns null for anything else. */
    private static final Set<String> RATING_KEYS = Set.of("GRADE", "MODEL_GRADE", "PD", "LGD", "EAD");

    /** CLOSED key set — {@code ModuleSourceResolver}'s DEAL switch returns null for anything else. */
    private static final Set<String> DEAL_KEYS = Set.of("SEGMENT", "JURISDICTION", "FACILITY_TYPE",
            "AMOUNT", "TENOR", "SECURED", "COLLATERAL_VALUE", "COLLATERAL_COVERAGE");

    /** Trend keys origination-service publishes today (open-ended in practice → warning only). */
    private static final Set<String> TREND_KEYS =
            Set.of("REVENUE_GROWTH", "EBITDA_GROWTH", "DEBT_GROWTH");

    // ---- visibleWhen grammar, mirroring risk-service's VisibilityEvaluator exactly. ----
    private static final Pattern V_ANSWERED = Pattern.compile("^answered\\(\\s*([\\w.]+)\\s*\\)$");
    private static final Pattern V_EQ = Pattern.compile("^([\\w.]+)\\s*(==|!=)\\s*'([^']*)'$");
    private static final Pattern V_IN = Pattern.compile("^([\\w.]+)\\s+in\\s+\\[(.*)]$");
    private static final Pattern V_CMP = Pattern.compile("^([\\w.]+)\\s*(>=|<=|>|<)\\s*(-?[0-9.]+)$");

    /** The engine's literal fallback band when a composite is below every declared cut-point. */
    private static final String ENGINE_DEFAULT_BAND = "WEAK";

    /**
     * WHAT THE {@code scale} BLOCK IS TODAY — read this before wording a scale finding.
     *
     * <p>{@code modelPd}, {@code scale.standardised} and {@code scale.externalAgency} are
     * AUTHORED, validated here, versioned by maker-checker, and rendered by the Model Builder and
     * the model repository. <b>No engine reads them.</b> The authoritative grade still comes from
     * the scorecard composite via risk-service's own band ladder, and the authoritative PD for a
     * grade still comes from the jurisdiction's {@code RATING_PD_MAP} rule pack — for every grade,
     * with no consultation of this block and no fallback into or out of it. The external-agency
     * mapping is likewise not the path counterparty-service uses for an ingested agency rating.
     *
     * <p>So this block is a DECLARATION a bank records alongside its model, and that is the only
     * consequence a finding here may claim. The gate's job is that the declaration is internally
     * consistent and on the governed ladders — not that a figure moves. Messages that said "no
     * composite could ever select this mapping row", "cannot be mapped to a PD" or "the rest fall
     * back to the jurisdiction's RATING_PD_MAP rule pack" told an author the block takes effect,
     * which is worse than saying nothing: it is a governance surface lending false assurance.
     * If a consumer is ever built, update this constant, the messages that quote it, and the Model
     * Builder's scale editor together — the three must never disagree.
     */
    private static final String SCALE_BLOCK_STATUS =
            "recorded with the model and rendered on the Model Builder and the model repository; "
            + "no engine reads it today (the authoritative grade comes from the composite band "
            + "ladder and the authoritative PD from the jurisdiction's RATING_PD_MAP rule pack)";

    /** Only the first few problems are reported, so an error message stays readable. */
    private static final int MAX_REPORTED = 8;

    /** Float tolerance for a declared weight total. */
    private static final double EPS = 1e-9;

    private final MasterRecordRepository masters;
    private final RatingScaleCatalog scales;

    public ModelDefinitionValidator(MasterRecordRepository masters, RatingScaleCatalog scales) {
        this.masters = masters;
        this.scales = scales;
    }

    /** Two-tier findings: {@code errors} refuse the submit, {@code warnings} are advisory only. */
    public record Report(boolean ok, List<String> errors, List<String> warnings) { }

    /**
     * Validates an authored master payload. A no-op for every master type that carries no
     * scoring model, so it is safe to call unconditionally from the submit/approve path.
     *
     * @throws ApiException 400 naming each offending component key and the reason
     */
    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !MODEL_DEFINITION.equals(masterType.toUpperCase(Locale.ROOT))) return;
        Report r = inspect(recordKey, payload);
        if (!r.ok()) throw ApiException.badRequest(reject(recordKey, r.errors()));
    }

    /**
     * Dry-run inspection — the same rules, returning findings instead of throwing, so the Model
     * Builder can show a maker exactly what would be refused BEFORE the submit and what is
     * merely worth a look. Read-only.
     */
    @Transactional(readOnly = true)
    public Report inspect(String recordKey, Map<String, Object> payload) {
        List<String> errors = new ArrayList<>();
        List<String> warnings = new ArrayList<>();
        Map<String, Object> body = payload == null ? Map.of() : payload;

        // An empty payload (or one with no modelKey) parses downstream to a null model key: an
        // ACTIVE scorecard that cannot be named in an audit trail, a resolve tester or a rating
        // breakdown. Reject it rather than let it become the resolved model of record.
        String modelKey = text(body.get("modelKey"));
        if (modelKey == null) {
            errors.add("payload declares no 'modelKey' — a scoring model with no key cannot be named "
                    + "in the rating breakdown or the audit trail that quotes it");
        } else if (recordKey != null && !modelKey.equals(recordKey)) {
            warnings.add("modelKey '" + modelKey + "' differs from the record key '" + recordKey
                    + "' — both resolve, but every screen and audit line quotes one of the two");
        }

        checkSelector(body.get("selector"), errors);
        Model model = readSections(body.get("sections"), errors, warnings);
        List<String> bandNames = checkScoringBands(body.get("scoring"), errors);
        checkIdentifiers(model, errors, warnings);
        checkWeightTotals(body, model, errors);
        checkConstraints(body.get("constraints"), model, errors);
        checkScale(body, bandNames, errors, warnings);

        return new Report(errors.isEmpty(), errors, warnings);
    }

    private String reject(String recordKey, List<String> errors) {
        List<String> shown = errors.size() <= MAX_REPORTED ? errors : errors.subList(0, MAX_REPORTED);
        StringBuilder sb = new StringBuilder(MODEL_DEFINITION + " '" + recordKey + "' rejected — "
                + errors.size() + " model problem(s) would silently change which parameters score: ");
        for (int i = 0; i < shown.size(); i++) {
            if (i > 0) sb.append("; ");
            sb.append(shown.get(i));
        }
        if (errors.size() > shown.size()) {
            sb.append("; … and ").append(errors.size() - shown.size()).append(" more");
        }
        return sb.toString();
    }

    // ============================================================ selector

    private void checkSelector(Object raw, List<String> errors) {
        if (raw == null) return;                     // absent selector = the wildcard default
        if (!(raw instanceof Map<?, ?> sel)) {
            errors.add("selector must be an object of {jurisdiction?, sector?, segment?} — "
                    + "anything else is ignored by the resolver, which silently makes this model "
                    + "the wildcard default for EVERY deal");
            return;
        }
        for (Object k : sel.keySet()) {
            String key = String.valueOf(k);
            if (!SELECTOR_FIELDS.contains(key)) {
                errors.add("selector['" + key + "'] is not a selector field — the resolver reads only "
                        + "jurisdiction / sector / segment, so this pin is IGNORED and the model "
                        + "resolves as an unpinned default for every deal");
            }
        }
    }

    // ============================================================ sections / questions

    /** One authored question, already normalised (the raw map is kept for the per-type checks). */
    private record Q(String sectionKey, String key, String type, double weight, boolean required,
                     Map<String, Object> raw) {
        boolean dropdown() { return "DROPDOWN".equals(type); }
        boolean number() { return "NUMBER".equals(type); }
        boolean iterative() { return "ITERATIVE".equals(type); }
        String path() { return "sections['" + sectionKey + "'].questions['" + key + "']"; }
    }

    /**
     * The parsed model shape the cross-cutting checks work over. {@code declaredSectionTotals}
     * holds only the sections that opted into a {@code weightTotal} discipline.
     */
    private record Model(List<Q> questions, Map<String, Double> sectionWeights,
                         Map<String, List<Double>> questionWeightsBySection,
                         Map<String, Double> declaredSectionTotals) { }

    @SuppressWarnings("unchecked")
    private Model readSections(Object raw, List<String> errors, List<String> warnings) {
        List<Q> questions = new ArrayList<>();
        Map<String, Double> sectionWeights = new LinkedHashMap<>();
        Map<String, List<Double>> perSection = new LinkedHashMap<>();
        Map<String, Double> declaredTotals = new LinkedHashMap<>();
        Model empty = new Model(questions, sectionWeights, perSection, declaredTotals);
        if (raw == null || (raw instanceof List<?> l && l.isEmpty())) {
            errors.add("payload declares no 'sections' — the scorer has nothing to weight, so the "
                    + "composite is permanently 0 and the band permanently \"N/A\"");
            return empty;
        }
        if (!(raw instanceof List<?> list)) {
            errors.add("sections must be a list of {key, kind, label, weight, questions} objects");
            return empty;
        }
        Set<String> sectionKeys = new LinkedHashSet<>();
        Map<String, String> questionOwner = new LinkedHashMap<>();
        for (int si = 0; si < list.size(); si++) {
            Object so = list.get(si);
            if (!(so instanceof Map<?, ?> sm)) {
                errors.add("sections[" + si + "] is not an object — it would be silently ignored");
                continue;
            }
            Map<String, Object> section = (Map<String, Object>) sm;
            String sKey = text(section.get("key"));
            if (sKey == null) {
                errors.add("sections[" + si + "] declares no 'key' — the scorer keys section scores by "
                        + "it, so this section's score cannot be rendered or audited");
                continue;
            }
            if (!sectionKeys.add(sKey)) {
                errors.add("sections['" + sKey + "'] is declared more than once — section scores are "
                        + "keyed by section key, so the later section OVERWRITES the earlier one in "
                        + "the rendered model");
                continue;
            }
            String kind = text(section.get("kind"));
            if (kind != null && !SECTION_KINDS.contains(kind.toUpperCase(Locale.ROOT))) {
                warnings.add("sections['" + sKey + "'].kind '" + kind + "' is neither QUALITATIVE nor "
                        + "QUANTITATIVE — it still scores, but the screens group by kind");
            }
            Double sWeight = number(section.get("weight"));
            if (sWeight == null) sWeight = 0.0;
            if (sWeight < 0) {
                errors.add("sections['" + sKey + "'].weight is negative (" + sWeight + ") — the scorer "
                        + "only folds in a section with weight > 0, so this section would be dropped "
                        + "from the composite without a word");
            }
            sectionWeights.put(sKey, sWeight);
            Double sectionTotal = number(section.get("weightTotal"));
            if (sectionTotal != null) declaredTotals.put(sKey, sectionTotal);

            List<Q> mine = readQuestions(sKey, section.get("questions"), questionOwner, errors, warnings);
            questions.addAll(mine);
            perSection.put(sKey, mine.stream().map(Q::weight).toList());

            boolean anyScored = mine.stream().anyMatch(q -> scored(q) && q.weight() > 0);
            if (!anyScored && !mine.isEmpty()) {
                warnings.add("sections['" + sKey + "'] has no scored parameter with a positive weight — "
                        + "its section score stays 0 / \"N/A\" and it never reaches the composite");
            } else if (anyScored && sWeight == 0) {
                warnings.add("sections['" + sKey + "'] scores parameters but has weight 0 — the scorer "
                        + "excludes a zero-weight section from the composite");
            }
        }
        if (!questions.isEmpty() && questions.stream().noneMatch(q -> scored(q) && q.weight() > 0)) {
            errors.add("no parameter in the model both scores and carries a positive weight — the "
                    + "composite can only ever be 0 with band \"N/A\"");
        }
        return new Model(questions, sectionWeights, perSection, declaredTotals);
    }

    @SuppressWarnings("unchecked")
    private List<Q> readQuestions(String sectionKey, Object raw, Map<String, String> owner,
                                  List<String> errors, List<String> warnings) {
        List<Q> out = new ArrayList<>();
        if (raw == null) return out;
        if (!(raw instanceof List<?> list)) {
            errors.add("sections['" + sectionKey + "'].questions must be a list of parameter objects");
            return out;
        }
        for (int qi = 0; qi < list.size(); qi++) {
            Object qo = list.get(qi);
            if (!(qo instanceof Map<?, ?> qm)) {
                errors.add("sections['" + sectionKey + "'].questions[" + qi + "] is not an object — it "
                        + "would be silently ignored");
                continue;
            }
            Map<String, Object> q = (Map<String, Object>) qm;
            String key = text(q.get("key"));
            if (key == null) {
                errors.add("sections['" + sectionKey + "'].questions[" + qi + "] declares no 'key' — "
                        + "answers are stored against the parameter key, so it can never be answered");
                continue;
            }
            String prior = owner.putIfAbsent(key, sectionKey);
            if (prior != null) {
                errors.add("parameter key '" + key + "' is declared twice (sections['" + prior
                        + "'] and sections['" + sectionKey + "']) — the engine resolves a key to the "
                        + "FIRST match and stores one answer row per key, so the two parameters would "
                        + "SHARE an answer and the second would never score");
                continue;
            }
            String type = text(q.get("type"));
            String upper = type == null ? null : type.toUpperCase(Locale.ROOT);
            if (upper == null || !QUESTION_TYPES.contains(upper)) {
                errors.add("sections['" + sectionKey + "'].questions['" + key + "'] has type '"
                        + (type == null ? "(none)" : type) + "' — only " + sorted(QUESTION_TYPES)
                        + " carry meaning; any other type is rendered but NEVER scored");
                continue;
            }
            Double weight = number(q.get("weight"));
            if (weight == null) weight = 0.0;
            Q parsed = new Q(sectionKey, key, upper, weight, Boolean.TRUE.equals(q.get("required")), q);
            if (weight < 0) {
                errors.add(parsed.path() + ".weight is negative (" + weight + ") — the scorer only "
                        + "folds in a parameter with weight > 0, so it would be dropped silently");
            }
            checkQuestionShape(parsed, errors, warnings);
            out.add(parsed);
        }
        return out;
    }

    /** Whether the engine would score this parameter at all (mirrors {@code ModelDefs.Question.scored}). */
    private boolean scored(Q q) {
        if (q.dropdown()) {
            return text(q.raw().get("optionsFromMaster")) != null
                    || (q.raw().get("options") instanceof List<?> l && !l.isEmpty());
        }
        if (q.number()) {
            return q.raw().get("scoreBands") instanceof List<?> l && !l.isEmpty();
        }
        return false;
    }

    private void checkQuestionShape(Q q, List<String> errors, List<String> warnings) {
        if (q.dropdown()) {
            checkDropdown(q, errors, warnings);
        } else if (q.number()) {
            checkNumber(q, errors, warnings);
        } else if (q.iterative()) {
            checkIterative(q, errors, warnings);
        }
        if (!q.dropdown() && !q.number() && q.weight() > 0) {
            warnings.add(q.path() + " is a " + q.type() + " parameter with weight " + q.weight()
                    + " — only DROPDOWN and NUMBER parameters score, so the weight is ignored");
        }
        if (scored(q) && q.weight() == 0) {
            warnings.add(q.path() + " scores but carries weight 0 — it will never move the composite");
        }
    }

    @SuppressWarnings("unchecked")
    private void checkDropdown(Q q, List<String> errors, List<String> warnings) {
        String fromMaster = text(q.raw().get("optionsFromMaster"));
        Object raw = q.raw().get("options");
        boolean inline = raw instanceof List<?> l && !l.isEmpty();
        if (fromMaster == null && !inline) {
            String detail = q.path() + " is a DROPDOWN with neither 'options' nor 'optionsFromMaster' "
                    + "— it renders with no choices and can never be scored or answered";
            if (q.weight() > 0) errors.add(detail + " (and it declares weight " + q.weight() + ")");
            return;
        }
        if (fromMaster != null) {
            // config-service OWNS the masters, so an option list that would render empty — or
            // render with nothing to score — is provable here rather than at render time in
            // risk-service.
            List<MasterRecord> records = masters.findByMasterTypeAndStatusOrderByRecordKeyAsc(
                    fromMaster.toUpperCase(Locale.ROOT), "ACTIVE");
            if (records.isEmpty()) {
                errors.add(q.path() + ".optionsFromMaster names '" + fromMaster + "', which has no "
                        + "ACTIVE master record — the dropdown would render with ZERO options, so no "
                        + "answer could ever match and the parameter would never score");
            } else {
                checkMasterOptions(q, fromMaster, records, errors, warnings);
            }
            if (inline) {
                errors.add(q.path() + " declares BOTH 'optionsFromMaster' ('" + fromMaster + "') and "
                        + "inline 'options' — the master wins and the inline options are silently "
                        + "discarded; keep one");
            }
            return;
        }
        Set<String> labels = new LinkedHashSet<>();
        List<?> list = (List<?>) raw;
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> om)) {
                errors.add(q.path() + ".options[" + i + "] is not an object — it would be ignored");
                continue;
            }
            Map<String, Object> o = (Map<String, Object>) om;
            String label = text(o.get("label"));
            if (label == null) {
                errors.add(q.path() + ".options[" + i + "] has no 'label' — the scorer matches the "
                        + "answer against the label, so a blank-label option can never be selected");
                continue;
            }
            if (!labels.add(label.toUpperCase(Locale.ROOT))) {
                errors.add(q.path() + ".options['" + label + "'] is declared more than once — the "
                        + "scorer takes the FIRST label match, so the later option's score is "
                        + "unreachable");
            }
            Double score = number(o.get("score"));
            if (score == null) {
                errors.add(q.path() + ".options['" + label + "'] declares no numeric 'score' — it "
                        + "would contribute 0 to a weighted mean that reads as 0-100");
            } else if (score < 0 || score > 100) {
                errors.add(q.path() + ".options['" + label + "'] scores " + score + ", outside the "
                        + "0-100 scale the composite and the score→grade ladder are defined on");
            }
        }
    }

    /**
     * The option list a master-driven DROPDOWN would actually RENDER, checked the way
     * risk-service's {@code OptionResolver} builds it: one option per ACTIVE record of that master
     * type, label = {@code payload.label} <b>defaulting to the record key</b>, score =
     * {@code payload.score} and <b>0.0 for anything that is not a number</b>. That last default is
     * the hole this closes — an option master whose records carry no numeric score renders a
     * dropdown on which every choice scores 0, so a weighted parameter contributes a constant 0 to
     * the composite and neither the author nor the checker is told.
     *
     * <p>Any master TYPE is legal here by design — {@code OptionResolver} accepts any type, which
     * is exactly what lets a bank govern an option list (ESG bands, sector views, …) through its
     * own maker-checker independently of the model. So what is checked is the option list the
     * renderer would BUILD, never the type name; there is deliberately no whitelist to drift.</p>
     *
     * <p><b>Deliberate asymmetry with the inline branch, and the asymmetry is the point.</b>
     * Inline options are part of THIS payload, so a scoreless one is an ERROR the author fixes
     * right here. A master-driven list is a DIFFERENT governed record with its own maker-checker,
     * and a score-free option master is a legitimate shape for a weight-0 CAPTURE dropdown (the
     * answer is recorded and never scored). So the refusal is narrowed to the case this validator
     * can prove is self-contradictory — a parameter that declares a positive weight over an option
     * list that can only ever award 0 — and everything else is a warning naming the records,
     * because the fix belongs to the option master's own gate rather than to this model's
     * submit.</p>
     */
    private void checkMasterOptions(Q q, String fromMaster, List<MasterRecord> records,
                                    List<String> errors, List<String> warnings) {
        List<String> scoreless = new ArrayList<>();
        List<String> offScale = new ArrayList<>();
        List<String> duplicated = new ArrayList<>();
        Set<String> labels = new LinkedHashSet<>();
        int scoredOptions = 0;
        for (MasterRecord m : records) {
            Map<String, Object> payload = m.getPayload() == null ? Map.of() : m.getPayload();
            String label = text(payload.get("label"));
            if (label == null) label = m.getRecordKey();     // OptionResolver's own default
            if (label != null && !labels.add(label.toUpperCase(Locale.ROOT))) duplicated.add(label);
            // OptionResolver reads payload.score and awards 0.0 for a non-Number — NOT the inline
            // branch's "declares no numeric score" error, so a missing score is silent at render.
            Double score = payload.get("score") instanceof Number n ? n.doubleValue() : null;
            if (score == null) {
                scoreless.add(m.getRecordKey());
            } else {
                scoredOptions++;
                if (score < 0 || score > 100) offScale.add(m.getRecordKey() + " (" + max2(score) + ")");
            }
        }
        if (scoredOptions == 0) {
            String detail = q.path() + ".optionsFromMaster names '" + fromMaster + "', whose "
                    + records.size() + " ACTIVE record(s) carry NO numeric 'score' — the renderer "
                    + "awards 0 for a non-numeric score, so EVERY option on this dropdown scores 0";
            if (q.weight() > 0) {
                errors.add(detail + ", yet the parameter declares weight " + max2(q.weight())
                        + ": it can only ever contribute a constant 0 to the composite. Score the "
                        + fromMaster + " records, or set this parameter's weight to 0 to declare it "
                        + "capture-only");
            } else {
                warnings.add(detail + "; at weight 0 that is a legitimate capture-only parameter — "
                        + "the answer is recorded and never scored");
            }
        } else if (!scoreless.isEmpty()) {
            warnings.add(q.path() + ".optionsFromMaster '" + fromMaster + "': " + scoreless.size()
                    + " of " + records.size() + " ACTIVE record(s) carry no numeric 'score' ("
                    + keys(scoreless) + ") — those options still render as selectable and award 0, "
                    + "which is indistinguishable from a deliberate 0");
        }
        if (!offScale.isEmpty()) {
            warnings.add(q.path() + ".optionsFromMaster '" + fromMaster + "' has record(s) scoring "
                    + "outside the 0-100 scale the composite is defined on (" + keys(offScale)
                    + ") — fix them on the " + fromMaster + " master, which carries its own "
                    + "maker-checker");
        }
        if (!duplicated.isEmpty()) {
            warnings.add(q.path() + ".optionsFromMaster '" + fromMaster + "' renders the option label "
                    + keys(duplicated) + " more than once (a record's label defaults to its own key, "
                    + "so this takes two records carrying the same payload label) — the scorer takes "
                    + "the FIRST label match, so the later record's score is unreachable");
        }
    }

    /** One parsed numeric band. */
    private record BandRow(String edge, double threshold, double score) { }

    @SuppressWarnings("unchecked")
    private void checkNumber(Q q, List<String> errors, List<String> warnings) {
        Object raw = q.raw().get("scoreBands");
        if (!(raw instanceof List<?> list) || list.isEmpty()) {
            String detail = q.path() + " is a NUMBER parameter with no 'scoreBands' — the scorer has "
                    + "no band to award, so the parameter never contributes to the composite";
            if (q.weight() > 0) errors.add(detail + " (and it declares weight " + q.weight() + ")");
            return;
        }
        List<BandRow> bands = new ArrayList<>();
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> bm)) {
                errors.add(q.path() + ".scoreBands[" + i + "] is not an object — it would be ignored");
                continue;
            }
            Map<String, Object> b = (Map<String, Object>) bm;
            boolean hasMax = b.containsKey("max");
            boolean hasMin = b.containsKey("min");
            if (hasMax && hasMin) {
                errors.add(q.path() + ".scoreBands[" + i + "] declares BOTH 'min' and 'max' — the "
                        + "engine reads 'max' and silently ignores 'min'; split it into two bands");
                continue;
            }
            if (!hasMax && !hasMin) {
                errors.add(q.path() + ".scoreBands[" + i + "] declares neither 'min' nor 'max' — the "
                        + "engine skips the band entirely");
                continue;
            }
            String edge = hasMax ? "max" : "min";
            Double threshold = number(b.get(edge));
            if (threshold == null) {
                errors.add(q.path() + ".scoreBands[" + i + "]." + edge + " is not a number — the band "
                        + "would be read as a 0 threshold");
                continue;
            }
            Double score = number(b.get("score"));
            if (score == null) {
                errors.add(q.path() + ".scoreBands[" + i + "] (" + edge + " " + threshold + ") declares "
                        + "no numeric 'score' — it would award 0");
                continue;
            }
            if (score < 0 || score > 100) {
                errors.add(q.path() + ".scoreBands[" + i + "] (" + edge + " " + threshold + ") awards "
                        + score + ", outside the 0-100 scale the composite is defined on");
            }
            bands.add(new BandRow(edge, threshold, score));
        }
        if (bands.size() < 2) return;
        long edges = bands.stream().map(BandRow::edge).distinct().count();
        if (edges > 1) {
            errors.add(q.path() + ".scoreBands mixes 'min' and 'max' bands — the scorer takes the FIRST "
                    + "band that matches, so a mixed table has no reviewable order and its coverage "
                    + "cannot be reasoned about; use one edge throughout");
            return;
        }
        boolean max = "max".equals(bands.get(0).edge());
        boolean orderOk = true;
        for (int i = 1; i < bands.size(); i++) {
            double prev = bands.get(i - 1).threshold();
            double cur = bands.get(i).threshold();
            if (cur == prev) {
                orderOk = false;
                errors.add(q.path() + ".scoreBands[" + i + "] repeats the threshold '" + max2(prev)
                        + "' already declared by band[" + (i - 1) + "] — the two bands OVERLAP exactly "
                        + "and the later one (score " + max2(bands.get(i).score()) + ") is unreachable");
            } else if (max ? cur < prev : cur > prev) {
                orderOk = false;
                errors.add(q.path() + ".scoreBands[" + i + "] (" + (max ? "max " : "min ") + max2(cur)
                        + ") can never be reached: band[" + (i - 1) + "] (" + (max ? "max " : "min ")
                        + max2(prev) + ") already matches every value it would match. The scorer awards "
                        + "the FIRST matching band, so '" + (max ? "max" : "min") + "' bands must be "
                        + "declared in " + (max ? "ASCENDING" : "DESCENDING") + " threshold order");
            }
        }
        // DIRECTION HEURISTIC, and it depends on the order above being LEGAL. Those errors only
        // ADD (they do not return), so the heuristic is skipped explicitly when the order is
        // already wrong: its whole premise is that 'max' tables are ASCENDING and 'min' tables
        // DESCENDING, which under first-match-wins makes the FIRST band the TIGHTEST one under
        // either edge (the lowest ceiling, or the highest floor) and the LAST band the catch-all.
        // On a mis-ordered table that premise is false and the advice inverts — stacking inverted
        // advice on top of a refusal the author has to fix first is worse than saying nothing.
        if (!orderOk) return;
        // With the order legal, the first band is by convention the good end of the metric and
        // should score HIGHEST, whichever edge is used. The suspicious shape is therefore uniform
        // in declaration order: the catch-all out-scoring the tightest band. It is a legitimate
        // ladder for a metric nobody would read that way round, so it is reported, not refused.
        //
        // This deliberately does NOT warn on "the score rises with the metric value": that is
        // every higher-is-better metric (DSCR, current ratio, capacity utilisation), which is the
        // normal case and which the platform's own shipped scorecards are full of. Pairing the
        // edge with the score direction — `max == scoreUp` — warned on exactly those, so a
        // governance product reported findings against its own correct models.
        BandRow first = bands.get(0);
        BandRow last = bands.get(bands.size() - 1);
        boolean scoreUp = last.score() > first.score();
        if (scoreUp) {
            warnings.add(q.path() + ".scoreBands awards its LAST band (" + last.edge() + " "
                    + max2(last.threshold()) + " → " + max2(last.score()) + ") MORE than its FIRST ("
                    + first.edge() + " " + max2(first.threshold()) + " → " + max2(first.score())
                    + ") — the scorer awards the FIRST matching band, so the first band is the "
                    + "tightest one and the last is the catch-all: this scores the catch-all best. "
                    + "Check the ladder is the way round you meant");
        }
    }

    @SuppressWarnings("unchecked")
    private void checkIterative(Q q, List<String> errors, List<String> warnings) {
        Double min = number(q.raw().get("min"));
        Double max = number(q.raw().get("max"));
        if (min != null && max != null && min > max) {
            errors.add(q.path() + " declares min " + max2(min) + " > max " + max2(max)
                    + " — the repeating group can never satisfy its own cardinality, so the model "
                    + "can never be confirmed");
        }
        Object raw = q.raw().get("itemFields");
        if (!(raw instanceof List<?> list) || list.isEmpty()) {
            errors.add(q.path() + " is an ITERATIVE parameter with no 'itemFields' — a repeating group "
                    + "with no columns has nothing to capture");
            return;
        }
        Set<String> keys = new LinkedHashSet<>();
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> fm)) {
                errors.add(q.path() + ".itemFields[" + i + "] is not an object — it would be ignored");
                continue;
            }
            Map<String, Object> f = (Map<String, Object>) fm;
            String key = text(f.get("key"));
            if (key == null) {
                errors.add(q.path() + ".itemFields[" + i + "] declares no 'key' — item values are "
                        + "stored against the field key, so the column can never be filled");
                continue;
            }
            if (!keys.add(key)) {
                errors.add(q.path() + ".itemFields['" + key + "'] is declared more than once — the two "
                        + "columns would write to ONE stored value per row");
            }
            String type = text(f.get("type"));
            if (type != null && !ITEM_FIELD_TYPES.contains(type.toUpperCase(Locale.ROOT))) {
                warnings.add(q.path() + ".itemFields['" + key + "'].type '" + type + "' is neither "
                        + "INPUT nor NUMBER — the screen falls back to a plain text box");
            }
        }
    }

    // ============================================================ scoring ladder (gaps / overlaps)

    /**
     * The model-level composite→band ladder. Absent is legal (the engine applies its documented
     * STRONG/ADEQUATE/WEAK default), so this validates only a ladder the payload actually declares.
     *
     * @return the declared band names, for the standardised-scale completeness check
     */
    @SuppressWarnings("unchecked")
    private List<String> checkScoringBands(Object raw, List<String> errors) {
        if (!(raw instanceof Map<?, ?> sm)) {
            if (raw != null) {
                errors.add("scoring must be an object of {bands:[{band,min}]}");
            }
            return List.of();
        }
        Map<String, Object> scoring = (Map<String, Object>) sm;
        Object bandsRaw = scoring.get("bands");
        if (bandsRaw == null) return List.of();
        if (!(bandsRaw instanceof List<?> list) || list.isEmpty()) {
            errors.add("scoring.bands must be a non-empty list of {band, min} — an empty ladder falls "
                    + "back to the engine's built-in default, which is not what the payload says");
            return List.of();
        }
        List<String> names = new ArrayList<>();
        Map<Double, String> byCutPoint = new LinkedHashMap<>();
        boolean hasFloor = false;
        double lowest = Double.MAX_VALUE;
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> bm)) {
                errors.add("scoring.bands[" + i + "] is not an object — it would be ignored");
                continue;
            }
            Map<String, Object> b = (Map<String, Object>) bm;
            String name = text(b.get("band"));
            if (name == null) {
                errors.add("scoring.bands[" + i + "] declares no 'band' name — the composite would be "
                        + "labelled \"null\"");
                continue;
            }
            if (names.contains(name)) {
                errors.add("scoring.bands['" + name + "'] is declared more than once — two cut-points "
                        + "for one band name make the reported band depend on iteration order");
            }
            names.add(name);
            Double min = number(b.get("min"));
            if (min == null) {
                errors.add("scoring.bands['" + name + "'] declares no numeric 'min' cut-point — it "
                        + "would be read as 0 and collide with the floor band");
                continue;
            }
            if (min < 0 || min > 100) {
                errors.add("scoring.bands['" + name + "'] has cut-point " + max2(min) + ", outside the "
                        + "0-100 composite scale — no composite could ever select it");
            }
            String clash = byCutPoint.putIfAbsent(min, name);
            if (clash != null) {
                errors.add("scoring.bands['" + name + "'] OVERLAPS scoring.bands['" + clash + "'] — both "
                        + "start at " + max2(min) + ", so which label a composite gets depends on "
                        + "declaration order, not on the figure");
            }
            if (min <= 0) hasFloor = true;
            lowest = Math.min(lowest, min);
        }
        if (!names.isEmpty() && !hasFloor) {
            errors.add("scoring.bands leaves a GAP below " + max2(lowest) + " — it declares no floor "
                    + "band (min 0), and a composite under the lowest cut-point falls through to the "
                    + "engine's literal default band \"" + ENGINE_DEFAULT_BAND + "\", a band this model "
                    + "never declared; add a band with min 0");
        }
        return names;
    }

    // ============================================================ identifiers

    /**
     * Every reference a parameter makes must resolve where the engine will look for it:
     * a {@code MODULE} source in {@code ModuleSourceResolver}'s namespaces, and a
     * {@code visibleWhen} guard in this model's own parameter keys.
     */
    @SuppressWarnings("unchecked")
    private void checkIdentifiers(Model model, List<String> errors, List<String> warnings) {
        Set<String> keys = new LinkedHashSet<>();
        for (Q q : model.questions()) keys.add(q.key());
        for (Q q : model.questions()) {
            Object srcRaw = q.raw().get("source");
            if (srcRaw != null && !(srcRaw instanceof Map)) {
                errors.add(q.path() + ".source must be an object of {kind, ref?, prompt?} — anything "
                        + "else is read as STANDALONE, so a MODULE parameter would never be sourced");
            } else if (srcRaw instanceof Map) {
                checkSource(q, (Map<String, Object>) srcRaw, errors, warnings);
            }
            String guard = text(q.raw().get("visibleWhen"));
            if (guard != null) checkVisibleWhen(q, guard, keys, errors);
        }
    }

    private void checkSource(Q q, Map<String, Object> src, List<String> errors, List<String> warnings) {
        String kind = text(src.get("kind"));
        if (kind != null && !SOURCE_KINDS.contains(kind.toUpperCase(Locale.ROOT))) {
            errors.add(q.path() + ".source.kind '" + kind + "' is neither MODULE nor STANDALONE — "
                    + "anything but MODULE is treated as STANDALONE, so a datapoint meant to be "
                    + "auto-sourced would silently be left for a human");
            return;
        }
        if (kind == null || !"MODULE".equalsIgnoreCase(kind)) return;
        String ref = text(src.get("ref"));
        if (ref == null) {
            errors.add(q.path() + ".source is MODULE but declares no 'ref' — the resolver returns "
                    + "nothing for a null ref, so the parameter is never filled from the platform");
            return;
        }
        int at = ref.indexOf(':');
        if (at <= 0 || at == ref.length() - 1) {
            errors.add(q.path() + ".source.ref '" + ref + "' is not a '<NAMESPACE>:<KEY>' reference — "
                    + "the resolver requires the colon and returns nothing without it");
            return;
        }
        String ns = ref.substring(0, at).trim().toUpperCase(Locale.ROOT);
        String key = ref.substring(at + 1).trim().toUpperCase(Locale.ROOT);
        if (!MODULE_NAMESPACES.contains(ns)) {
            errors.add(q.path() + ".source.ref '" + ref + "' uses unknown namespace '" + ns + "' — the "
                    + "resolver knows only " + sorted(MODULE_NAMESPACES) + " and returns nothing for "
                    + "anything else, so this parameter would never be sourced");
            return;
        }
        switch (ns) {
            case "RATING" -> {
                if (!RATING_KEYS.contains(key)) {
                    errors.add(q.path() + ".source.ref '" + ref + "' references unknown rating "
                            + "datapoint '" + key + "' — the rating namespace is closed ("
                            + sorted(RATING_KEYS) + "), so this resolves to nothing");
                }
            }
            case "DEAL" -> {
                if (!DEAL_KEYS.contains(key)) {
                    errors.add(q.path() + ".source.ref '" + ref + "' references unknown deal datapoint '"
                            + key + "' — the deal namespace is closed (" + sorted(DEAL_KEYS)
                            + "), so this resolves to nothing");
                }
            }
            case "TREND" -> {
                if (!TREND_KEYS.contains(key)) {
                    warnings.add(q.path() + ".source.ref '" + ref + "' names trend '" + key + "', which "
                            + "the spreading engine does not publish today (" + sorted(TREND_KEYS)
                            + ") — the parameter would be left unanswered");
                }
            }
            // RATIO / FINANCIAL: the legal namespace is the standard set PLUS whatever the deal's
            // FINANCIAL_TEMPLATE adds, and which template resolves depends on the borrower — so an
            // unrecognised key cannot be PROVEN wrong here (every CAM-format pack sources
            // template-specific ratios this way). Reported, never refused.
            case "RATIO" -> {
                if (!StandardRatios.isStandard(key)) {
                    warnings.add(q.path() + ".source.ref '" + ref + "' names ratio '" + key + "', which "
                            + "is not in the standard ratio set — make sure the FINANCIAL_TEMPLATE that "
                            + "resolves for this model's segment computes it, or the parameter stays "
                            + "unanswered");
                }
            }
            case "FINANCIAL" -> {
                if (!CanonicalChart.isCanonicalLine(key)) {
                    warnings.add(q.path() + ".source.ref '" + ref + "' names spread line '" + key
                            + "', which is not on the canonical chart — make sure the FINANCIAL_TEMPLATE "
                            + "that resolves for this model's segment adds it");
                }
            }
            default -> { }
        }
    }

    /**
     * A {@code visibleWhen} guard that does not parse fails OPEN downstream (the parameter is
     * always shown and always scored), and one that references a parameter the model does not
     * declare compares against a permanently empty value — so an {@code ==} guard hides the
     * parameter forever. Both silently change which parameters reach the composite.
     */
    private void checkVisibleWhen(Q q, String guard, Set<String> keys, List<String> errors) {
        String referenced = null;
        var m1 = V_ANSWERED.matcher(guard);
        var m2 = V_EQ.matcher(guard);
        var m3 = V_IN.matcher(guard);
        var m4 = V_CMP.matcher(guard);
        if (m1.matches()) referenced = m1.group(1);
        else if (m2.matches()) referenced = m2.group(1);
        else if (m3.matches()) referenced = m3.group(1);
        else if (m4.matches()) referenced = m4.group(1);
        if (referenced == null) {
            errors.add(q.path() + ".visibleWhen \"" + guard + "\" does not parse — the evaluator fails "
                    + "OPEN, so the parameter would always be visible and always scored, silently "
                    + "ignoring the condition. Legal forms: answered(key) · key == 'x' · key != 'x' · "
                    + "key in ['a','b'] · key >= n (also <=, >, <)");
            return;
        }
        if (!keys.contains(referenced)) {
            errors.add(q.path() + ".visibleWhen \"" + guard + "\" references unknown parameter '"
                    + referenced + "' — the evaluator reads it as permanently unanswered, so this "
                    + "parameter's visibility (and therefore its contribution to the composite) is "
                    + "frozen regardless of what the analyst enters");
        }
    }

    // ============================================================ declared weight totals

    /**
     * "Weights must sum to what the payload declares" — and only that. The scorer takes a
     * weighted MEAN at both levels, so any positive scale is mathematically equivalent and the
     * platform's own shipped models deliberately do not normalise question weights to 1.
     * Inventing a must-sum-to-one rule would reject them; an author who WANTS the discipline
     * declares {@code weightTotal} and gets it enforced.
     */
    private void checkWeightTotals(Map<String, Object> body, Model model, List<String> errors) {
        Double declared = number(body.get("weightTotal"));
        if (declared != null) {
            double sum = model.sectionWeights().values().stream().mapToDouble(Double::doubleValue).sum();
            if (Math.abs(sum - declared) > EPS) {
                errors.add(("payload declares weightTotal %s but its %d section weights sum to %s — "
                        + "the model does not add up to what it says it does")
                        .formatted(max2(declared), model.sectionWeights().size(), max2(sum)));
            }
        }
        for (var e : model.declaredSectionTotals().entrySet()) {
            List<Double> weights = model.questionWeightsBySection().get(e.getKey());
            if (weights == null) continue;
            double sum = weights.stream().mapToDouble(Double::doubleValue).sum();
            if (Math.abs(sum - e.getValue()) > EPS) {
                errors.add(("sections['%s'] declares weightTotal %s but its %d parameter weights sum "
                        + "to %s — the section does not add up to what it says it does")
                        .formatted(e.getKey(), max2(e.getValue()), weights.size(), max2(sum)));
            }
        }
    }

    // ============================================================ constraints

    @SuppressWarnings("unchecked")
    private void checkConstraints(Object raw, Model model, List<String> errors) {
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> cm)) {
            errors.add("constraints must be an object of {minAnswered?, maxAnswered?, mandatory?[]}");
            return;
        }
        Map<String, Object> c = (Map<String, Object>) cm;
        Set<String> keys = new LinkedHashSet<>();
        for (Q q : model.questions()) keys.add(q.key());
        Object mandatoryRaw = c.get("mandatory");
        if (mandatoryRaw != null && !(mandatoryRaw instanceof List)) {
            errors.add("constraints.mandatory must be a list of parameter keys");
        } else if (mandatoryRaw instanceof List<?> list) {
            Set<String> seen = new LinkedHashSet<>();
            for (Object o : list) {
                String key = text(o);
                if (key == null) continue;
                if (!keys.contains(key)) {
                    errors.add("constraints.mandatory names '" + key + "', which this model does not "
                            + "declare as a parameter — the constraint checker skips an unknown key, so "
                            + "a control the author believes is mandatory is NEVER enforced");
                } else if (!seen.add(key)) {
                    errors.add("constraints.mandatory lists '" + key + "' more than once");
                }
            }
        }
        Double min = number(c.get("minAnswered"));
        Double max = number(c.get("maxAnswered"));
        int total = model.questions().size();
        if (min != null && min > total) {
            errors.add(("constraints.minAnswered is %s but the model declares only %d parameter(s) — "
                    + "the model could never be confirmed")
                    .formatted(max2(min), total));
        }
        long required = model.questions().stream().filter(Q::required).count();
        if (max != null && max < required) {
            errors.add(("constraints.maxAnswered is %s but %d parameter(s) are marked required — the "
                    + "model could never be confirmed").formatted(max2(max), required));
        }
        if (min != null && max != null && min > max) {
            errors.add("constraints.minAnswered (" + max2(min) + ") exceeds constraints.maxAnswered ("
                    + max2(max) + ") — the model could never be confirmed");
        }
    }

    // ============================================================ scale (PD / standardised / agency)

    /**
     * The model's own DECLARED rating scale. Three optional, independently-claimed blocks — a
     * model-level PD, a standardised-scale mapping (composite band → master grade, with an
     * optional PD per grade) and an external-agency-scale mapping (master grade → that agency's
     * published grade). Each is validated ONLY when the payload claims it; what is refused is a
     * claim that is incomplete or off the governed ladders, because a half-authored mapping is
     * presented to a reader as a governed one while having no answer for half of it.
     *
     * <p>See {@link #SCALE_BLOCK_STATUS}: nothing downstream reads this block, so a finding here
     * is about the DECLARATION and must never assert that a figure moves.</p>
     */
    @SuppressWarnings("unchecked")
    private void checkScale(Map<String, Object> body, List<String> declaredBands,
                            List<String> errors, List<String> warnings) {
        checkModelPd("modelPd", body.get("modelPd"), errors);
        Object raw = body.get("scale");
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> sm)) {
            errors.add("scale must be an object of {modelPd?, standardised?[], externalAgency?}");
            return;
        }
        Map<String, Object> scale = (Map<String, Object>) sm;
        checkModelPd("scale.modelPd", scale.get("modelPd"), errors);
        List<String> ladder = gradeLadder();
        // Bands the standardised mapping must cover: the declared ladder, or the engine's
        // documented default when the payload declares none.
        List<String> bands = declaredBands.isEmpty()
                ? List.of("STRONG", "ADEQUATE", ENGINE_DEFAULT_BAND) : declaredBands;
        List<String> mappedGrades = checkStandardised(scale.get("standardised"), bands, ladder,
                errors, warnings);
        checkExternalAgency(scale.get("externalAgency"), mappedGrades, ladder, errors);
    }

    private void checkModelPd(String path, Object raw, List<String> errors) {
        if (raw == null) return;
        Double pd = number(raw);
        if (pd == null) {
            errors.add(path + " is not a number — a PD that cannot be read is not a PD");
            return;
        }
        if (pd <= 0 || pd > 1) {
            errors.add(path + " is " + pd + ", off the probability scale — a PD is a decimal "
                    + "probability in (0,1] (1% is 0.01, not 1)");
        }
    }

    /**
     * @return the master grades the standardised mapping produces, so the agency mapping can be
     *         checked for completeness against exactly those grades
     */
    @SuppressWarnings("unchecked")
    private List<String> checkStandardised(Object raw, List<String> bands, List<String> ladder,
                                          List<String> errors, List<String> warnings) {
        List<String> grades = new ArrayList<>();
        if (raw == null) return grades;
        if (!(raw instanceof List<?> list) || list.isEmpty()) {
            errors.add("scale.standardised claims a standardised-scale mapping but supplies no rows — "
                    + "the model would declare a band→grade mapping that answers for no band. This "
                    + "declaration is " + SCALE_BLOCK_STATUS + "; either author every row or drop "
                    + "the key, because an empty claim reads as a governed mapping");
            return grades;
        }
        Map<String, String> byBand = new LinkedHashMap<>();
        Map<String, Double> pdByGrade = new LinkedHashMap<>();
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> rm)) {
                errors.add("scale.standardised[" + i + "] is not an object of {band, grade, pd?}");
                continue;
            }
            Map<String, Object> row = (Map<String, Object>) rm;
            String band = text(row.get("band"));
            String grade = text(row.get("grade"));
            if (band == null) {
                errors.add("scale.standardised[" + i + "] declares no 'band' — it maps nothing");
                continue;
            }
            if (!bands.contains(band)) {
                errors.add("scale.standardised['" + band + "'] is not one of this model's composite "
                        + "bands (" + String.join(", ", bands) + ") — the row names a band this "
                        + "model cannot produce, so it maps nothing this scorecard can reach");
            }
            if (byBand.containsKey(band)) {
                errors.add("scale.standardised['" + band + "'] is mapped more than once (to '"
                        + byBand.get(band) + "' and '" + grade + "') — one band cannot stand for two "
                        + "grades");
                continue;
            }
            if (grade == null) {
                errors.add("scale.standardised['" + band + "'] declares no 'grade' — the mapping is "
                        + "claimed but has no answer for this band");
                continue;
            }
            if (!ladder.contains(grade.toUpperCase(Locale.ROOT))) {
                errors.add("scale.standardised['" + band + "'] maps to grade '" + grade + "', which is "
                        + "not on the governed master rating scale (" + String.join(", ", ladder)
                        + ") — an off-ladder grade names nothing the platform's grade vocabulary "
                        + "contains, so no reader of this declaration can place it on the ladder");
                continue;
            }
            byBand.put(band, grade);
            grades.add(grade.toUpperCase(Locale.ROOT));
            Object pdRaw = row.get("pd");
            if (pdRaw != null) {
                Double pd = number(pdRaw);
                if (pd == null || pd <= 0 || pd > 1) {
                    errors.add("scale.standardised['" + band + "'].pd is " + pdRaw + ", off the "
                            + "probability scale — a PD is a decimal probability in (0,1] (1% is 0.01)");
                } else {
                    pdByGrade.put(grade.toUpperCase(Locale.ROOT), pd);
                }
            }
        }
        for (String band : bands) {
            if (!byBand.containsKey(band)) {
                errors.add("scale.standardised claims a standardised-scale mapping but band '" + band
                        + "' is unmapped — this model CAN produce a '" + band + "' composite, and "
                        + "the declaration has no grade for it. A mapping that answers for some "
                        + "bands and not others is read as governed for all of them");
            }
        }
        // A PD ladder that improves as the grade worsens is provably wrong, whatever the regime.
        String worsePrev = null;
        for (String grade : ladder) {
            Double pd = pdByGrade.get(grade);
            if (pd == null) continue;
            if (worsePrev != null && pd < pdByGrade.get(worsePrev)) {
                errors.add(("scale.standardised inverts the PD ladder: grade %s (PD %s) is WORSE than "
                        + "%s (PD %s) on the master scale yet carries a lower PD")
                        .formatted(grade, pd, worsePrev, pdByGrade.get(worsePrev)));
            }
            worsePrev = grade;
        }
        if (!pdByGrade.isEmpty() && pdByGrade.size() < byBand.size()) {
            // NOT "the rest fall back to RATING_PD_MAP": nothing falls back, because nothing reads
            // this block. RATING_PD_MAP is the authoritative source for EVERY grade already.
            warnings.add("scale.standardised declares a PD for only " + pdByGrade.size() + " of "
                    + byBand.size() + " mapped grade(s) — the per-grade PD column is part-authored, "
                    + "so the declaration is uneven. The PD the platform actually applies to a "
                    + "grade comes from the jurisdiction's RATING_PD_MAP rule pack, for every "
                    + "grade, with or without this column");
        }
        return grades;
    }

    @SuppressWarnings("unchecked")
    private void checkExternalAgency(Object raw, List<String> standardisedGrades, List<String> ladder,
                                     List<String> errors) {
        if (raw == null) return;
        if (!(raw instanceof Map<?, ?> am)) {
            errors.add("scale.externalAgency must be an object of {agency, mapping:[{grade,agencyGrade}]}");
            return;
        }
        Map<String, Object> agencyBlock = (Map<String, Object>) am;
        String agency = text(agencyBlock.get("agency"));
        if (agency == null) {
            errors.add("scale.externalAgency claims an external-agency scale but names no 'agency' — "
                    + "a mapping to an unnamed agency cannot be read by anyone");
            return;
        }
        List<String> agencyScale = agencyScale(agency);
        if (agencyScale == null) {
            errors.add("scale.externalAgency names agency '" + agency + "', which has no ACTIVE "
                    + "EXTERNAL_RATING_AGENCY master record — author the agency (and its published "
                    + "scale) first, so the mapping can be checked against a governed scale");
            return;
        }
        Object mappingRaw = agencyBlock.get("mapping");
        if (mappingRaw == null || (mappingRaw instanceof List<?> l && l.isEmpty())) {
            errors.add("scale.externalAgency claims an external-agency scale for '" + agency
                    + "' but supplies no 'mapping' — the Model Builder and the model repository "
                    + "would both show this model as carrying an agency scale with no agency grade "
                    + "behind it. This declaration is " + SCALE_BLOCK_STATUS);
            return;
        }
        if (!(mappingRaw instanceof List<?> list)) {
            errors.add("scale.externalAgency.mapping must be a list of {grade, agencyGrade} objects");
            return;
        }
        Map<String, String> byGrade = new LinkedHashMap<>();
        for (int i = 0; i < list.size(); i++) {
            if (!(list.get(i) instanceof Map<?, ?> rm)) {
                errors.add("scale.externalAgency.mapping[" + i + "] is not an object of "
                        + "{grade, agencyGrade}");
                continue;
            }
            Map<String, Object> row = (Map<String, Object>) rm;
            String grade = text(row.get("grade"));
            String agencyGrade = text(row.get("agencyGrade"));
            if (grade == null) {
                errors.add("scale.externalAgency.mapping[" + i + "] declares no internal 'grade'");
                continue;
            }
            String key = grade.toUpperCase(Locale.ROOT);
            if (!ladder.contains(key)) {
                errors.add("scale.externalAgency.mapping['" + grade + "'] is not on the master rating "
                        + "scale (" + String.join(", ", ladder) + ") — there is no internal grade for "
                        + "it to map from");
                continue;
            }
            if (byGrade.containsKey(key)) {
                errors.add("scale.externalAgency.mapping['" + grade + "'] is mapped more than once (to '"
                        + byGrade.get(key) + "' and '" + agencyGrade + "')");
                continue;
            }
            if (agencyGrade == null) {
                errors.add("scale.externalAgency.mapping['" + grade + "'] declares no 'agencyGrade' — "
                        + "the mapping row is claimed but empty");
                continue;
            }
            if (!agencyScale.contains(agencyGrade)) {
                errors.add("scale.externalAgency.mapping['" + grade + "'] maps to '" + agencyGrade
                        + "', which is not on " + agency + "'s published scale ("
                        + String.join(", ", agencyScale) + ") per its EXTERNAL_RATING_AGENCY master");
                continue;
            }
            byGrade.put(key, agencyGrade);
        }
        for (String grade : standardisedGrades) {
            if (!byGrade.containsKey(grade)) {
                errors.add("scale.externalAgency claims an external-agency scale for '" + agency
                        + "' but grade '" + grade + "' — which this model's standardised scale DOES "
                        + "produce — has no agency mapping");
            }
        }
    }

    // ============================================================ governed ladders (masters)

    /**
     * The master rating scale, from the governed {@code CODE_VALUE / GRADE_SCALE} record via
     * {@link RatingScaleCatalog} — the SAME ladder the Model Builder's grade picker renders, so
     * an author can never be offered a grade this validator would then reject.
     */
    private List<String> gradeLadder() {
        return scales.masterScale();
    }

    /**
     * An external agency's own published grade ladder.
     *
     * @return the scale, or {@code null} when no ACTIVE record exists for the agency (which is
     *         itself the finding) — an empty list when the record exists but publishes no scale
     */
    private List<String> agencyScale(String agency) {
        RatingScaleCatalog.Agency a = scales.agency(agency);
        return a == null ? null : a.scale();
    }

    // ============================================================ small helpers

    private static String sorted(Set<String> values) {
        return String.join(" / ", values.stream().sorted().toList());
    }

    /** A capped, readable list of record keys for one message (an option master can be large). */
    private static String keys(List<String> recordKeys) {
        List<String> shown = recordKeys.size() <= MAX_REPORTED
                ? recordKeys : recordKeys.subList(0, MAX_REPORTED);
        String joined = String.join(", ", shown);
        return recordKeys.size() > shown.size()
                ? joined + ", … and " + (recordKeys.size() - shown.size()) + " more" : joined;
    }

    /** Trims a numeric literal for a message: 2.0 reads as "2", 3.55 as "3.55". */
    private static String max2(double v) {
        if (v == Math.rint(v) && Math.abs(v) < 1e15) return String.valueOf((long) v);
        return String.valueOf(Math.round(v * 100.0) / 100.0);
    }

    private static Double number(Object o) {
        if (o instanceof Number n) return n.doubleValue();
        if (o instanceof String s) {
            try { return Double.parseDouble(s.trim()); } catch (NumberFormatException ignored) { return null; }
        }
        return null;
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
