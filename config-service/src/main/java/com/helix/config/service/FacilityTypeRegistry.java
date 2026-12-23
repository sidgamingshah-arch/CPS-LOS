package com.helix.config.service;

import com.helix.config.entity.MasterRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The ONE canonical facility-type vocabulary — resolver, alias map, and reconciliation.
 *
 * <h3>Why this exists</h3>
 * Facility types ran under three incompatible vocabularies, and each of the three shipped its own
 * defect before anyone noticed they were the same defect:
 * <ol>
 *   <li>the nine {@code CODE_VALUE FACILITY_TYPE} values the UI offers;</li>
 *   <li>product names that only ever appear in DATA — {@code BILL_DISCOUNTING},
 *       {@code OVERDRAFT}, {@code PROJECT_FINANCE} — which no dropdown could produce and which
 *       several masters therefore never covered ({@code CP_MASTER} was keyed
 *       {@code LC}/{@code BG}/{@code OVERDRAFT}/{@code PROJECT_FINANCE}, so seven of the nine
 *       OFFERED types resolved no conditions-precedent template at all; {@code FACILITY_MASTER}
 *       had no row for four of them, so every fund/non-fund consumer read UNKNOWN);</li>
 *   <li>eight {@code CAM_*} values that are CAM (credit-appraisal-memo) FORMAT identifiers, seeded
 *       into a facilityType position by the CAM pack scripts — plus seventeen more of the same
 *       category error without the {@code CAM_} prefix ({@code IBPC}, {@code BANK_FI},
 *       {@code SCF_VENDOR}, …), which are appraisal-format / segment codes keying
 *       {@code CP_MASTER}. A CAM format is a document layout; it has no fund/non-fund nature, and
 *       classifying one is a category error.</li>
 * </ol>
 * Each of those was fixed one record at a time. This component is the fix for the CLASS of defect:
 * one authoritative list, the aliases that collapse onto it, the values that are explicitly NOT
 * facility types, and a reconciliation that fails loudly when a master drifts out of line with it.
 *
 * <h3>The resolution rule: {@code LITERAL_THEN_CANONICAL}</h3>
 * An alias NEVER shadows an authored literal key. A consumer resolving config keyed by facility
 * type must look up the value it was given FIRST, and only fall back to the canonical code when
 * the literal has no entry. This is not a stylistic preference — it is what makes alias
 * declaration safe: {@code FTP_CURVE.behavioural} authors a distinct behavioural life for
 * {@code PROJECT_FINANCE} (lifeFactor 0.7), for {@code OVERDRAFT} (6 months, DEMAND) and for
 * {@code LC}/{@code BG}, and collapsing those literals onto a canonical code BEFORE the lookup
 * would silently change a pricing input. Aliases exist so an unrecognised name resolves to
 * SOMETHING instead of UNKNOWN, never to override something already authored.
 *
 * <h3>Two vocabulary judgements a reviewer should check</h3>
 * <ul>
 *   <li><b>{@code PROJECT_FINANCE} is an ALIAS of {@code PROJECT_LOAN}.</b> They are one product
 *       under two names. {@code PROJECT_FINANCE} is already a {@code CODE_VALUE SEGMENT} value —
 *       its appearance in the facilityType position is the naming collision, and the product the
 *       platform OFFERS is {@code PROJECT_LOAN}. Both carry the identical
 *       FUND_BASED / NON_REVOLVING / LONG_TERM triple, so collapsing them cannot move a figure.</li>
 *   <li><b>{@code OVERDRAFT} is CANONICAL, deliberately NOT an alias of {@code CASH_CREDIT}.</b>
 *       They are near-synonyms in casual use but distinct products here, and the platform already
 *       treats them as distinct in two places that would break if they were collapsed: the
 *       {@code CP_MASTER} templates differ substantively (OD: lien on the counter-security /
 *       cash margin; CC: hypothecation of current assets + the monthly stock-statement
 *       obligation, which is what drives drawing power), and {@code FTP_CURVE.behavioural} gives
 *       OD a 6-month DEMAND behavioural life against WC/CC's 12-month REVOLVING one. Aliasing OD
 *       onto CC would either erase the drawing-power mechanics or erase a pricing input. They stay
 *       separate; OVERDRAFT instead gains the {@code FACILITY_MASTER} row it never had.</li>
 * </ul>
 * A third pair, {@code GUARANTEE} and {@code BANK_GUARANTEE}, is left as two canonical types: both
 * are separately offered and separately CP-templated, and a GUARANTEE can be a corporate /
 * performance guarantee that is not issued as a bank guarantee. They are flagged as a candidate
 * consolidation in the registry payload rather than collapsed silently.
 *
 * <h3>Authority and fallback</h3>
 * The vocabulary is CONFIG, authored as the {@code FACILITY_TYPE_REGISTRY} master (record key
 * {@code default}) so a bank can add its own product names through maker-checker without a code
 * change. {@link #SHIPPED_PAYLOAD} is both the payload the seeder delivers AND the built-in
 * fallback used when the record is absent (config-service's own store, so "unreachable" is not a
 * case) — one definition, so a fresh install and an upgraded deployment cannot disagree.
 *
 * <p>Classifications are NOT duplicated here: {@code FACILITY_MASTER} remains the single source of
 * truth for the fund/non-fund triple, and this component joins the two. That is what makes the
 * reconciliation meaningful rather than self-satisfied.</p>
 *
 * <p>Nothing here mutates anything. Every read is advisory-free and figure-free; the component
 * classifies and reports, and the reconciliation is logged at startup so a drifted master is
 * visible in the boot log rather than discovered by a defect three services downstream.</p>
 */
@Service
@Order(60)
public class FacilityTypeRegistry implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(FacilityTypeRegistry.class);

    /** Master type carrying the vocabulary (record key {@link #RECORD_KEY}). */
    public static final String MASTER_TYPE = "FACILITY_TYPE_REGISTRY";
    /** The single, jurisdiction-agnostic vocabulary record. */
    public static final String RECORD_KEY = "default";

    /** An alias never shadows an authored literal key — see the class javadoc. */
    public static final String RESOLUTION_RULE = "LITERAL_THEN_CANONICAL";

    public static final String CANONICAL = "CANONICAL";
    public static final String ALIAS = "ALIAS";
    /** A value sitting in a facilityType position that is not a facility type at all. */
    public static final String NOT_A_FACILITY_TYPE = "NOT_A_FACILITY_TYPE";
    public static final String UNKNOWN = "UNKNOWN";

    private static final String FACILITY_MASTER = "FACILITY_MASTER";
    private static final String CP_MASTER = "CP_MASTER";
    private static final String CODE_VALUE = "CODE_VALUE";
    private static final String FACILITY_TYPE_DOMAIN = "FACILITY_TYPE";

    private static final String CAM_REASON =
            "CAM format identifier (a credit-appraisal-memo layout), not a product. A CAM format has "
            + "no fund/non-fund nature, so it must never carry a FACILITY_MASTER classification and "
            + "must never appear in the CODE_VALUE FACILITY_TYPE dropdown. It legitimately keys "
            + "CP_MASTER / CHECKLIST_MASTER / MODEL_DEFINITION records for that memo format.";

    private static final String FORMAT_REASON =
            "CAM appraisal FORMAT / counterparty SEGMENT code, not a product. It keys the CP and "
            + "checklist masters for a specialised appraisal memo (the specialty / extra CAM pack "
            + "scripts), so it turns up in a facilityType position without ever being a facility "
            + "type. No fund/non-fund nature; must never carry a FACILITY_MASTER classification or "
            + "appear in the CODE_VALUE FACILITY_TYPE dropdown.";

    /**
     * The shipped vocabulary — seeded as {@link #MASTER_TYPE}/{@link #RECORD_KEY} and used verbatim
     * as the built-in fallback when that record is absent. Ordered: funded products, then
     * non-funded (contingent) ones.
     */
    public static final Map<String, Object> SHIPPED_PAYLOAD = shippedPayload();

    private static Map<String, Object> shippedPayload() {
        Map<String, Object> aliases = new LinkedHashMap<>();
        // One product, two names — PROJECT_FINANCE is also a SEGMENT code value, and that is where
        // the name belongs. Identical classification triple, so collapsing moves no figure.
        aliases.put("PROJECT_FINANCE", "PROJECT_LOAN");
        // Legacy short names still keyed by CP_MASTER and by FTP_CURVE.behavioural.
        aliases.put("LC", "LETTER_OF_CREDIT");
        aliases.put("BG", "BANK_GUARANTEE");

        Map<String, Object> notTypes = new LinkedHashMap<>();
        for (String cam : List.of("CAM_CORPORATE_TL", "CAM_CRE", "CAM_LRD", "CAM_NBFC_LOAN",
                "CAM_PROJECT_FINANCE", "CAM_TERM_LOAN", "CAM_TRADE_LC_BG", "CAM_WC_LIMIT")) {
            notTypes.put(cam, CAM_REASON);
        }
        // The SAME category error without the CAM_ prefix: the specialty / extra CAM pack scripts
        // key CP_MASTER by an appraisal FORMAT or SEGMENT code
        // (scripts/seed_cam_packs_specialty.py, scripts/seed_cam_packs_extra.py, field "cpKey").
        // Those scripts assert the distinction in a Python comment ("CP_MASTER recordKeys are
        // format/segment codes, NOT facility types"); declaring it here moves that assertion into
        // the platform's own config, where a consumer can act on it.
        for (String fmt : List.of("BANK_FI", "BROKER_CAPITAL_MARKET", "COMMODITY_EXCHANGE",
                "DEALER_RETAIL_UTILITY", "DISTRIBUTOR_SCF", "ECB_STRUCTURED", "EXCHANGE_HOUSE",
                "FACTORING_SCF", "FULLY_CASH_COLLATERALIZED", "IBPC", "INFRA_PRIORITY", "INSURANCE",
                "MUTUAL_FUND_AMC", "SCF_DEALER", "SCF_VENDOR", "SERVICE_PROVIDER",
                "STOCK_EXCHANGE_BROKER")) {
            notTypes.put(fmt, FORMAT_REASON);
        }

        Map<String, Object> p = new LinkedHashMap<>();
        p.put("resolutionRule", RESOLUTION_RULE);
        p.put("canonical", List.of(
                // ---- funded ----
                "TERM_LOAN", "WORKING_CAPITAL", "CASH_CREDIT", "OVERDRAFT", "REVOLVING_CREDIT",
                "BILL_DISCOUNTING", "PROJECT_LOAN",
                // ---- funded, Islamic (Theme T): a sale, a lease, a partnership — helix-common IslamicContract ----
                "MURABAHA", "IJARA", "MUSHARAKA",
                // ---- non-funded / contingent ----
                "LETTER_OF_CREDIT", "BANK_GUARANTEE", "GUARANTEE", "TRADE_LINE"));
        // Unmodifiable, and unmodifiable all the way DOWN. This same object graph is handed to the
        // seeder (which stores the reference on the MasterRecord) and is simultaneously the
        // built-in fallback, so an in-place `getPayload().put(...)` anywhere would corrupt the
        // fallback for the life of the JVM — the one thing that guarantees a fresh install and an
        // upgraded deployment cannot disagree. LinkedHashMap wrappers rather than Map.copyOf
        // because Map.copyOf gives an unspecified iteration order and the declaration order here
        // is meaningful (funded before contingent).
        p.put("aliases", Collections.unmodifiableMap(aliases));
        p.put("notFacilityTypes", Collections.unmodifiableMap(notTypes));
        // Prefix rule so a NINTH CAM format added by a later pack script is excluded automatically
        // instead of silently entering the facility-type namespace.
        p.put("notFacilityTypePrefixes", List.of("CAM_"));
        p.put("candidateConsolidations", List.of(
                "GUARANTEE / BANK_GUARANTEE — near-synonyms, kept separate because both are offered "
                + "and separately CP-templated, and a GUARANTEE need not be issued as a bank "
                + "guarantee. Collapse only with a product-owner decision."));
        p.put("notes", List.of(
                "OVERDRAFT is canonical, NOT an alias of CASH_CREDIT: their CP templates and their "
                + "FTP_CURVE behavioural lives differ, so collapsing them would move a figure.",
                "Resolution is " + RESOLUTION_RULE + ": look up the literal value first, fall back "
                + "to the canonical code. An alias must never shadow an authored literal key.",
                "BILL_DISCOUNTING and OVERDRAFT appear in real facility/sublimit data; both are "
                + "canonical products and both are offered in CODE_VALUE FACILITY_TYPE.",
                "MURABAHA, IJARA and MUSHARAKA (Islamic finance) are canonical and funded, but are NOT "
                + "offered in CODE_VALUE FACILITY_TYPE as shipped: that dropdown is one global record, so "
                + "a bank enables them through a maker-checker edit of CODE_VALUE."));
        return Collections.unmodifiableMap(p);
    }

    private final MasterDataService masters;
    /** The authoring gate owns the CP_MASTER payload grammar; see {@link #itemCount}. */
    private final CpConfigValidator cpConfig;

    public FacilityTypeRegistry(MasterDataService masters, CpConfigValidator cpConfig) {
        this.masters = masters;
        this.cpConfig = cpConfig;
    }

    // ============================================================ public shapes

    /**
     * One vocabulary entry joined to the masters that key off it. {@code classification} /
     * {@code type} / {@code category} come from {@code FACILITY_MASTER} (never from this
     * registry); they are deliberately null for a {@link #NOT_A_FACILITY_TYPE} entry.
     */
    public record Entry(String code, String status, String canonicalCode, String label,
                        String classification, String type, String category,
                        boolean offered, boolean cpTemplate, int cpItems,
                        List<String> aliases, String note) { }

    /** Reconciliation of the masters against the vocabulary. {@code ok} means zero issues. */
    public record Reconciliation(boolean ok, List<String> issues, List<String> observations) { }

    public record Registry(String resolutionRule, String source,
                           List<Entry> canonical, List<Entry> aliases,
                           List<Entry> notFacilityTypes, Reconciliation reconciliation) { }

    /** Resolution of ONE value that turned up in a facilityType position. */
    public record Resolution(String input, String status, String canonicalCode,
                             String classification, String type, String category,
                             String resolutionRule, String note) { }

    // ============================================================ resolution

    /**
     * Resolves one value found in a facilityType position. Never throws and never 404s: an
     * unrecognised value answers {@link #UNKNOWN} with a note, because the caller's question
     * ("what is this thing?") has an answer even when the thing is wrong.
     */
    public Resolution resolve(String value) {
        Vocabulary vocab = vocabulary();
        // The rule comes from the SAME record the vocabulary came from, never from the constant:
        // GET /api/facility-types and GET /api/facility-types/resolve/{v} must not answer
        // differently about one config record.
        String rule = vocab.resolutionRule();
        String v = norm(value);
        if (v == null) {
            return new Resolution(value, UNKNOWN, null, null, null, null, rule,
                    "No facility type supplied.");
        }
        Map<String, MasterRecord> fm = defaultsByKey(FACILITY_MASTER);
        // `input` echoes what was ASKED, never the normalised form: the caller is diagnosing a
        // value it found in its own data and must be able to recognise it in the answer.
        if (vocab.canonical().contains(v)) {
            MasterRecord rec = fm.get(v);
            return new Resolution(value, CANONICAL, v, str(rec, "classification"), str(rec, "type"),
                    str(rec, "category"), rule,
                    rec == null ? "Canonical facility type with NO FACILITY_MASTER record — "
                            + "fund/non-fund consumers will read UNKNOWN." : null);
        }
        String canonicalOf = vocab.aliases().get(v);
        if (canonicalOf != null) {
            // LITERAL_THEN_CANONICAL: the alias's own FACILITY_MASTER row wins when it exists.
            MasterRecord literal = fm.get(v);
            MasterRecord rec = str(literal, "classification") != null ? literal : fm.get(canonicalOf);
            return new Resolution(value, ALIAS, canonicalOf, str(rec, "classification"),
                    str(rec, "type"), str(rec, "category"), rule,
                    "Declared alias of " + canonicalOf + ". Resolve config keyed by facility type "
                            + "against '" + v + "' first, then against " + canonicalOf + ".");
        }
        String excluded = vocab.notFacilityType(v);
        if (excluded != null) {
            return new Resolution(value, NOT_A_FACILITY_TYPE, null, null, null, null, rule, excluded);
        }
        return new Resolution(value, UNKNOWN, null, null, null, null, rule,
                "Not in the canonical facility-type vocabulary, not a declared alias, and not a "
                        + "declared non-product value. Add it to the " + MASTER_TYPE + " master "
                        + "(canonical or alias) before any consumer keys config off it.");
    }

    /**
     * Theme T (review e-governance-4): the codes among {@code codes} that are an Islamic contract — a literal, or a
     * canonical code / declared alias resolving to one under the vocabulary as it stands — with ONE vocabulary read.
     * Returned as given.
     */
    public Set<String> islamicAmong(java.util.Collection<String> codes) {
        Set<String> out = new LinkedHashSet<>();
        if (codes == null) return out;
        Vocabulary vocab = null;
        for (String code : codes) {
            String v = norm(code);
            if (v == null) continue;
            if (com.helix.common.facility.IslamicContract.literal(v) != null) {
                out.add(code);
                continue;
            }
            if (vocab == null) vocab = vocabulary();
            String canonical = vocab.canonical().contains(v) ? v : vocab.aliases().get(v);
            if (canonical != null && com.helix.common.facility.IslamicContract.literal(canonical) != null) out.add(code);
        }
        return out;
    }

    /**
     * Theme T (review e-governance-4): the ACTIVE {@code CODE_VALUE FACILITY_TYPE} values that carry no
     * {@code jurisdictions} — offered in every jurisdiction and to an unscoped reader — normalised (trimmed,
     * upper-cased).
     */
    public Set<String> unscopedOfferedFacilityTypes() {
        Set<String> out = new LinkedHashSet<>();
        for (MasterRecord r : masters.listActive(CODE_VALUE)) {
            if (!FACILITY_TYPE_DOMAIN.equalsIgnoreCase(r.getRecordKey()) || r.getPayload() == null) continue;
            Set<String> scoped = CodeValueReader.jurisdictionsByCode(r.getPayload()).keySet();
            for (CodeValueReader.Value v : CodeValueReader.values(r.getPayload())) {
                if (scoped.contains(v.code())) continue;
                String n = norm(v.code());
                if (n != null) out.add(n);
            }
        }
        return out;
    }

    /** The whole vocabulary, joined to the masters, plus the reconciliation. */
    public Registry registry() {
        Vocabulary vocab = vocabulary();
        Map<String, MasterRecord> fm = defaultsByKey(FACILITY_MASTER);
        Map<String, MasterRecord> cp = defaultsByKey(CP_MASTER);
        Map<String, String> offered = offeredFacilityTypes();

        List<String> issues = new ArrayList<>(vocab.warnings());
        List<String> observations = new ArrayList<>();

        List<Entry> canonical = new ArrayList<>();
        for (String c : vocab.canonical()) {
            MasterRecord classRec = fm.get(c);
            MasterRecord cpRec = cp.get(c);
            String classification = str(classRec, "classification");
            int cpItems = itemCount(cpRec);
            if (classification == null) {
                issues.add("canonical facility type " + c + " has no FACILITY_MASTER classification"
                        + " — every fund/non-fund consumer (limit tree, drawing power) reads UNKNOWN"
                        + " for it" + caseHint(fm, c, FACILITY_MASTER));
            }
            // An EMPTY template is the same defect as a missing one: a record declaring no usable
            // condition seeds nothing, so the register stays empty and the gate fails closed forever.
            // Presence of the record is not the property that matters — and neither is the SHAPE it
            // is authored in, which is why the count comes from the authoring gate.
            if (cpItems == 0) {
                issues.add("canonical facility type " + c + " has no usable CP_MASTER template ("
                        + (cpRec == null ? "no record"
                                : "record present but it declares no usable condition")
                        + ") — a facility of this type seeds ZERO conditions precedent, so the"
                        + " pre-disbursement gate can never be satisfied (it fails closed on an"
                        + " empty register)" + caseHint(cp, c, CP_MASTER));
            }
            List<String> aliasesOf = vocab.aliases().entrySet().stream()
                    .filter(e -> c.equals(e.getValue())).map(Map.Entry::getKey).sorted().toList();
            canonical.add(new Entry(c, CANONICAL, c, offered.get(c), classification,
                    str(classRec, "type"), str(classRec, "category"), offered.containsKey(c),
                    cpItems > 0, cpItems, aliasesOf, null));
        }

        List<Entry> aliases = new ArrayList<>();
        for (Map.Entry<String, String> e : vocab.aliases().entrySet()) {
            String a = e.getKey();
            String target = e.getValue();
            MasterRecord literal = fm.get(a);
            // LITERAL_THEN_CANONICAL for the reported classification…
            MasterRecord classRec = str(literal, "classification") != null ? literal : fm.get(target);
            // …and the SAME rule for the CP template, because that is the rule the consumer applies:
            // decision-service's ConditionPrecedentService.pickPack resolves LITERAL_THEN_CANONICAL,
            // and an empty literal does not shadow a populated canonical. This used to read the
            // alias's own row only and report "seeds ZERO conditions precedent" for an alias the
            // consumer in fact seeds from its canonical type's template.
            MasterRecord ownCp = cp.get(a);
            boolean literalCp = itemCount(ownCp) > 0;
            MasterRecord cpRec = literalCp ? ownCp : cp.get(target);
            int cpItems = itemCount(cpRec);
            if (str(literal, "classification") == null) {
                issues.add("alias " + a + " (-> " + target + ") has no FACILITY_MASTER record;"
                        + " consumers that read FACILITY_MASTER directly cannot see the alias map,"
                        + " so a facility typed " + a + " classifies UNKNOWN"
                        + caseHint(fm, a, FACILITY_MASTER));
            } else if (!equalTriple(literal, fm.get(target))) {
                issues.add("alias " + a + " and its canonical type " + target + " carry DIFFERENT"
                        + " FACILITY_MASTER classifications — an alias must be a pure synonym, or"
                        + " collapsing it moves a figure");
            }
            if (cpItems == 0) {
                issues.add("alias " + a + " has no usable CP_MASTER template — neither its own nor its"
                        + " canonical type " + target + "'s declares a condition (resolution is"
                        + " literal-then-canonical), so a facility typed " + a + " seeds ZERO"
                        + " conditions precedent" + caseHint(cp, a, CP_MASTER));
            } else if (!literalCp) {
                observations.add("alias " + a + " has no CP_MASTER template of its own; it seeds from"
                        + " its canonical type " + target + "'s (" + cpItems + " condition(s))");
            }
            if (offered.containsKey(a)) {
                observations.add("CODE_VALUE FACILITY_TYPE offers the alias " + a + " rather than"
                        + " its canonical type " + target + " — harmless, but the dropdown should"
                        + " prefer the canonical name");
            }
            aliases.add(new Entry(a, ALIAS, target, offered.get(a), str(classRec, "classification"),
                    str(classRec, "type"), str(classRec, "category"), offered.containsKey(a),
                    cpItems > 0, cpItems, List.of(),
                    "Declared alias of " + target + "; resolution rule " + vocab.resolutionRule()
                            + "."));
        }

        // Entries for the EXPLICITLY declared non-products. Issues for these are NOT raised here:
        // they are raised by the two sweeps below, which walk the masters themselves and therefore
        // also catch a value excluded by PREFIX rather than by name (a ninth CAM_* format). Raising
        // them in both places would either double-report or — as it did before — leave the
        // prefix-matched case reported nowhere at all.
        List<Entry> notTypes = new ArrayList<>();
        for (Map.Entry<String, String> e : vocab.notFacilityTypes().entrySet()) {
            String code = e.getKey();
            String note = e.getValue();
            String classification = str(fm.get(code), "classification");
            if (classification != null) {
                note = note + " MISUSE: currently classified in FACILITY_MASTER as "
                        + classification + ".";
            }
            if (offered.containsKey(code)) {
                note = note + " MISUSE: selectable in the CODE_VALUE FACILITY_TYPE dropdown.";
            }
            int cpItems = itemCount(cp.get(code));
            notTypes.add(new Entry(code, NOT_A_FACILITY_TYPE, null, offered.get(code),
                    null, null, null, offered.containsKey(code), cpItems > 0,
                    cpItems, List.of(), note));
        }

        // Every OFFERED value must be canonical or a declared alias — otherwise the dropdown can
        // produce a value no master covers, which is exactly how the CP_MASTER defect shipped.
        for (String o : offered.keySet()) {
            if (vocab.canonical().contains(o) || vocab.aliases().containsKey(o)) continue;
            String excluded = vocab.notFacilityType(o);
            issues.add(excluded != null
                    ? "CODE_VALUE FACILITY_TYPE offers " + o + ", which is NOT a facility type at"
                      + " all (" + excluded.split("\\.")[0] + ") — a memo format / segment code"
                      + " must never be selectable as a product"
                    : "CODE_VALUE FACILITY_TYPE offers " + o + ", which is neither canonical nor a"
                      + " declared alias — no master is guaranteed to cover it");
        }
        // FACILITY_MASTER sweep. A classification on a non-product is a category error (a memo
        // format has no fund/non-fund nature) and IS an issue — for a prefix-matched code just as
        // much as for a declared one. A row for a name the vocabulary simply does not know is only
        // an observation: an operator may legitimately have added their own product ahead of the
        // registry, but it must be VISIBLE rather than silent.
        for (String key : fm.keySet()) {
            if (vocab.canonical().contains(key) || vocab.aliases().containsKey(key)) continue;
            String excluded = vocab.notFacilityType(key);
            if (excluded != null) {
                issues.add(key + " is not a facility type (" + excluded.split("\\.")[0] + ") but"
                        + " carries a FACILITY_MASTER classification ("
                        + str(fm.get(key), "classification") + ") — remove the record");
            } else {
                observations.add("FACILITY_MASTER classifies " + key + ", which is not in the"
                        + " canonical vocabulary — add it as a canonical type or an alias");
            }
        }
        // CP_MASTER sweep. A non-product legitimately keys a CP template (that is what a CAM memo
        // format's own conditions checklist IS), so that is not an issue — only an unrecognised
        // name is worth reporting.
        for (String key : cp.keySet()) {
            if (vocab.knows(key)) continue;
            observations.add("CP_MASTER carries a template for " + key + ", which is not in the"
                    + " canonical vocabulary — unreachable unless data uses that exact name");
        }

        return new Registry(vocab.resolutionRule(), vocab.source(), canonical, aliases, notTypes,
                new Reconciliation(issues.isEmpty(), issues, observations));
    }

    // ============================================================ startup reconciliation

    /**
     * Logs the reconciliation once at startup (after {@code MasterSeeder}, {@code @Order(20)}).
     * Never fails the boot: a drifted master is a config problem for an operator to fix, and
     * refusing to start would take the whole platform onto its conservative fallback packs. The
     * same answer is available over HTTP at {@code GET /api/facility-types}.
     */
    @Override
    public void run(String... args) {
        try {
            Registry r = registry();
            if (r.reconciliation().ok()) {
                log.info("Facility-type vocabulary reconciled ({}): {} canonical, {} alias(es), "
                                + "{} non-product value(s), 0 issues",
                        r.source(), r.canonical().size(), r.aliases().size(),
                        r.notFacilityTypes().size());
            } else {
                log.error("Facility-type vocabulary has {} reconciliation issue(s) — see "
                                + "GET /api/facility-types: {}",
                        r.reconciliation().issues().size(), r.reconciliation().issues());
            }
            for (String o : r.reconciliation().observations()) {
                log.warn("Facility-type vocabulary observation: {}", o);
            }
        } catch (RuntimeException e) {
            // Reporting must never be the reason a service does not boot.
            log.error("Facility-type vocabulary reconciliation could not run", e);
        }
    }

    // ============================================================ vocabulary loading

    /**
     * The parsed vocabulary. {@code warnings} are payload-level problems (a duplicate, an alias
     * pointing at a non-canonical target) and are surfaced as reconciliation ISSUES — a malformed
     * vocabulary is exactly the state this component exists to make visible.
     */
    private record Vocabulary(String source, String resolutionRule, Set<String> canonical,
                              Map<String, String> aliases, Map<String, String> notFacilityTypes,
                              List<String> notFacilityTypePrefixes, List<String> warnings) {

        /** Reason this value is not a facility type, or null when it is not excluded. */
        String notFacilityType(String code) {
            String declared = notFacilityTypes.get(code);
            if (declared != null) return declared;
            for (String prefix : notFacilityTypePrefixes) {
                if (code.startsWith(prefix)) {
                    return "Matches the excluded prefix '" + prefix + "'. " + CAM_REASON;
                }
            }
            return null;
        }

        /** True when the vocabulary has an opinion about this value. */
        boolean knows(String code) {
            return canonical.contains(code) || aliases.containsKey(code)
                    || notFacilityType(code) != null;
        }
    }

    private Vocabulary vocabulary() {
        // listActive + filter rather than active(): the registry is jurisdiction-agnostic, and a
        // missing record is a NORMAL state (a deployment that has not restarted since the release)
        // that must fall back to the shipped payload, not raise a 404 through a reporting endpoint.
        MasterRecord chosen = null;
        for (MasterRecord r : masters.listActive(MASTER_TYPE)) {
            if (!RECORD_KEY.equalsIgnoreCase(r.getRecordKey())) continue;
            if (r.getPayload() == null || r.getPayload().isEmpty()) continue;
            if (chosen == null || (chosen.getJurisdiction() != null && r.getJurisdiction() == null)) {
                chosen = r;
            }
        }
        return chosen == null
                ? parse(SHIPPED_PAYLOAD, "BUILT_IN_FALLBACK")
                : parse(chosen.getPayload(), "MASTER");
    }

    private static Vocabulary parse(Map<String, Object> payload, String source) {
        List<String> warnings = new ArrayList<>();
        Set<String> canonical = new LinkedHashSet<>();
        if (payload.get("canonical") instanceof List<?> list) {
            for (Object o : list) {
                String c = norm(o);
                if (c == null) continue;
                if (!canonical.add(c)) {
                    warnings.add("the " + MASTER_TYPE + " payload lists " + c + " twice as canonical");
                }
            }
        }
        if (canonical.isEmpty()) {
            warnings.add("the " + MASTER_TYPE + " payload declares NO canonical facility types —"
                    + " every facility type will resolve UNKNOWN");
        }
        Map<String, String> aliases = new LinkedHashMap<>();
        if (payload.get("aliases") instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String alias = norm(e.getKey());
                String target = norm(e.getValue());
                if (alias == null || target == null) continue;
                if (canonical.contains(alias)) {
                    warnings.add(alias + " is declared BOTH canonical and an alias of " + target
                            + " — treated as canonical, the alias is ignored");
                    continue;
                }
                if (!canonical.contains(target)) {
                    warnings.add("alias " + alias + " targets " + target + ", which is not a"
                            + " canonical facility type — the alias cannot resolve");
                    continue;
                }
                if (aliases.put(alias, target) != null) {
                    warnings.add("alias " + alias + " is declared more than once");
                }
            }
        }
        Map<String, String> notTypes = new LinkedHashMap<>();
        if (payload.get("notFacilityTypes") instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                String code = norm(e.getKey());
                if (code == null) continue;
                if (canonical.contains(code) || aliases.containsKey(code)) {
                    warnings.add(code + " is declared NOT a facility type while also being"
                            + " canonical or an alias — the facility-type declaration wins");
                    continue;
                }
                Object reason = e.getValue();
                notTypes.put(code, reason == null || String.valueOf(reason).isBlank()
                        ? "Declared not a facility type." : String.valueOf(reason));
            }
        }
        List<String> prefixes = new ArrayList<>();
        if (payload.get("notFacilityTypePrefixes") instanceof List<?> list) {
            for (Object o : list) {
                String p = norm(o);
                if (p != null) prefixes.add(p);
            }
        }
        Object rule = payload.get("resolutionRule");
        String resolutionRule = rule == null || String.valueOf(rule).isBlank()
                ? RESOLUTION_RULE : String.valueOf(rule);
        return new Vocabulary(source, resolutionRule, canonical, aliases, notTypes,
                List.copyOf(prefixes), warnings);
    }

    // ============================================================ master joins

    /**
     * Active records of a master type by their EXACT record key, preferring the
     * jurisdiction-agnostic default row. A jurisdiction override still counts as "a record exists"
     * when there is no default row, because that is what the consuming resolvers do.
     *
     * <p>Deliberately case-SENSITIVE. The consumers this join vouches for match the record key
     * exactly — {@code ConditionPrecedentService.pickPack} does {@code
     * facilityType.equals(m.recordKey())} — so a case-insensitive join here would report a clean
     * reconciliation for a {@code CP_MASTER} row keyed {@code "Bill_Discounting"} while the gate
     * seeded zero conditions and the facility was permanently un-drawable. A near-miss on case is
     * surfaced by {@link #caseHint} instead of being silently absorbed.</p>
     */
    private Map<String, MasterRecord> defaultsByKey(String masterType) {
        Map<String, MasterRecord> out = new LinkedHashMap<>();
        for (MasterRecord r : masters.listActive(masterType)) {
            String key = r.getRecordKey() == null ? null : r.getRecordKey().trim();
            if (key == null || key.isEmpty()) continue;
            MasterRecord prev = out.get(key);
            if (prev == null || (prev.getJurisdiction() != null && r.getJurisdiction() == null)) {
                out.put(key, r);
            }
        }
        return out;
    }

    /**
     * Diagnostic suffix naming a record whose key differs from {@code code} ONLY by case — the
     * failure mode an exact-match consumer turns into "seeds zero conditions" without ever saying
     * so. Empty string when there is no such near-miss, so it can be concatenated unconditionally.
     */
    private static String caseHint(Map<String, MasterRecord> byKey, String code, String masterType) {
        if (byKey.containsKey(code)) return "";
        for (String key : byKey.keySet()) {
            if (key.equalsIgnoreCase(code)) {
                return " — NOTE: " + masterType + " has a record keyed '" + key + "', which differs"
                        + " from " + code + " only by case; the consuming resolver matches the"
                        + " record key EXACTLY, so it does not resolve";
            }
        }
        return "";
    }

    /**
     * Code -> label for the values the CODE_VALUE FACILITY_TYPE dropdown actually offers. Keys are
     * the codes EXACTLY as authored: a dropdown value is written verbatim into a deal's
     * facilityType, so an oddly-cased option is a real defect that must fail the reconciliation
     * rather than be normalised away here.
     */
    private Map<String, String> offeredFacilityTypes() {
        Map<String, String> out = new LinkedHashMap<>();
        for (MasterRecord r : masters.listActive(CODE_VALUE)) {
            if (!FACILITY_TYPE_DOMAIN.equalsIgnoreCase(r.getRecordKey())) continue;
            if (r.getPayload() == null) continue;
            if (!(r.getPayload().get("values") instanceof List<?> list)) continue;
            for (Object o : list) {
                if (!(o instanceof Map<?, ?> v)) continue;
                Object raw = v.get("code");
                String code = raw == null ? null : String.valueOf(raw).trim();
                if (code == null || code.isEmpty()) continue;
                Object label = v.get("label");
                out.putIfAbsent(code, label == null || String.valueOf(label).isBlank()
                        ? code : String.valueOf(label));
            }
        }
        return out;
    }

    private static boolean equalTriple(MasterRecord a, MasterRecord b) {
        if (a == null || b == null) return true;   // absence is reported separately
        for (String k : List.of("classification", "type", "category")) {
            String av = str(a, k);
            String bv = str(b, k);
            if (av == null ? bv != null : !av.equals(bv)) return false;
        }
        return true;
    }

    /**
     * How many conditions a {@code CP_MASTER} record actually declares — read through the authoring
     * gate, which owns the payload grammar, rather than counted here.
     *
     * <p>This used to be {@code payload.get("items").size()}, which is a THIRD reading of one
     * governed record: a template authored in the STRUCTURED shape ({@code screens} / {@code
     * sections}, no top-level {@code items}) counted ZERO, so this reconciliation raised a hard
     * ISSUE — "has no usable CP_MASTER template … seeds ZERO conditions precedent … the gate can
     * never be satisfied" — about a record decision-service seeds perfectly well. The reason was
     * factually false for that shape, and the structured shape is a first-class authoring option,
     * not a hypothetical. Delegating keeps the count, the authoring summary and the register as one
     * answer; a fourth copy of the grammar here would be the same defect with a longer file.</p>
     */
    private int itemCount(MasterRecord r) {
        if (r == null || r.getPayload() == null) return 0;
        return cpConfig.analyse(CP_MASTER, r.getRecordKey(), r.getJurisdiction(), r.getPayload())
                .itemCount();
    }

    private static String str(MasterRecord r, String key) {
        if (r == null || r.getPayload() == null) return null;
        Object v = r.getPayload().get(key);
        if (v == null || String.valueOf(v).isBlank()) return null;
        return String.valueOf(v);
    }

    /** Facility-type codes are upper-case identifiers; normalise so matching never misses on case. */
    private static String norm(Object value) {
        if (value == null) return null;
        String s = String.valueOf(value).trim();
        return s.isEmpty() ? null : s.toUpperCase(Locale.ROOT);
    }
}
