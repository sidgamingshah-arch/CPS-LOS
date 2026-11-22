package com.helix.config.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Authoring gate and authoring summary for {@code CP_MASTER} — the pre-disbursement
 * Conditions-Precedent template, which decision-service seeds a deal's CP register from.
 *
 * <h2>Why a gate on this master</h2>
 * The CP register IS the pre-disbursement control: {@code ConditionPrecedentService.gate} refuses
 * drawdown while a mandatory condition is OPEN, and fails closed on an unseeded register. So a
 * template that seeds nothing, or that seeds two conditions under one code, is not a cosmetic
 * authoring slip — it is either a facility that can never be drawn or a condition that silently
 * disappears into its namesake. Both are provable from the payload alone, which is what earns them
 * a refusal at maker-submit and again at checker-approve.
 *
 * <h2>The two shapes, and why the flat one is not deprecated</h2>
 * <ul>
 *   <li><b>FLAT</b> — {@code {"items":[ {code,title,…}, … ]}}. Eighteen shipped records and every
 *       CAM-format pack use it, and existing suites assert against them. It stays a first-class
 *       shape: a flat template is read as ONE implicit screen and ONE implicit section
 *       ({@link #DEFAULT_SCREEN_KEY} / {@link #DEFAULT_SECTION_KEY}), so nothing about it moves.</li>
 *   <li><b>STRUCTURED</b> — {@code {"screens":[ {key,title,counterpartyTypes,sections:[ {key,title,
 *       counterpartyTypes,items:[…]} ]} ]}}. Screens and sections are the authoring depth this
 *       master was missing; {@code counterpartyTypes} on either level is the counterparty-type axis
 *       (the platform's {@code CODE_VALUE/SEGMENT} vocabulary), so a template is keyed by
 *       (facility type × counterparty type) — facility type by {@code recordKey}, counterparty type
 *       by the scope declared inside.</li>
 * </ul>
 * The shapes are ADDITIVE, not alternative, at BOTH levels: a payload carrying top-level
 * {@code items} beside its {@code screens} is read as structured with the flat remainder appended as
 * a trailing default screen, and a SCREEN carrying {@code items} beside its own {@code sections} is
 * read as those sections plus one trailing {@link #DEFAULT_SECTION_KEY} section — so migrating a
 * record one screen, or one section, at a time never drops the conditions that have not been moved
 * yet. The screen-level case was the second half of the two-answers defect: this side parsed a
 * screen's own {@code items} only when the screen declared no {@code sections}, while the consumer
 * parses them unconditionally, so a mixed screen seeded conditions the gate, the review and the
 * screens tree all omitted — and a mixed screen whose sections were empty was REFUSED here for
 * declaring "not one usable condition" that the consumer could read perfectly well.
 *
 * <h2>One code twice is legal only where the two scopes cannot intersect</h2>
 * A duplicate condition code is refused because the register keys on code — but that collapse can
 * only happen for a deal that reaches both declarations. One code declared under an SME-scoped
 * screen and again under a LARGE_CORPORATE-scoped screen is the obvious (facility type ×
 * counterparty type) authoring, and no register can ever hold both, so the refusal's stated
 * consequence was false for it. Both sides now scope the test the same way
 * ({@link #scopesCanIntersect}); they had to move together, because the consumer's own
 * template-global de-duplication dropped the later declaration BEFORE narrowing by counterparty and
 * therefore seeded NOTHING for a deal the surviving declaration did not apply to.
 *
 * <h2>The axes, and the contract decision-service reads them under</h2>
 * {@code mandatory}, {@code editable} and the pre-populate toggle are SEPARATE axes, and
 * {@code targetDays} is a fourth declared datum:
 * <ul>
 *   <li>{@code mandatory} (default {@code true}) — blocks drawdown while OPEN, and may not be
 *       withdrawn from the register.</li>
 *   <li>{@code editable} (default {@link #DEFAULT_EDITABLE}) — whether the deal-level desk may amend
 *       the item at all. Orthogonal to {@code mandatory}: the strongest combination a template can
 *       declare is mandatory + non-editable, and that combination is deliberately NEITHER refused
 *       NOR warned here (see {@link #itemFindings}).</li>
 *   <li>{@code populateMode} ∈ {@link #POPULATE_MODES}, or the boolean shorthand
 *       {@code prePopulate} — whether evidence is pre-populated for the item.</li>
 *   <li>{@code targetDays} — the authored target to clear, in days. Nullable: a template that
 *       declares no target has no target, and inventing one would be a fabricated figure.</li>
 * </ul>
 *
 * <p><b>This class and decision-service's consumer MUST agree on those field names and
 * defaults.</b> They cannot share code — config-service is upstream of every consumer and cannot
 * depend on a downstream module, and helix-common is not the place for one master type's payload
 * grammar. The agreement is therefore enforced by TEST rather than by compilation: the authoring
 * summary this class publishes (per-axis tallies and the resolved screen tree) is asserted
 * field-for-field against the register decision-service actually seeds from the same record. That
 * assertion exists because this exact pair already disagreed once — the validator tallied
 * {@code editable} / {@code prePopulate} / {@code targetDays} off the items while the consumer
 * hardcoded {@code editable=true}, {@code populateMode=NOT_APPLICABLE}, {@code targetDays=null}, so
 * ONE GOVERNED RECORD HAD TWO ANSWERS and the control this gate exists to enforce did not exist for
 * any shipped record. A tally nobody reconciles against the consumer is decoration.</p>
 *
 * <h2>Refuse only what can be PROVEN wrong</h2>
 * The split between {@link Severity#ERROR} (400, never persisted, never approvable) and
 * {@link Severity#WARNING} (reported to maker and checker, blocks nothing) is the whole governance
 * content of this class. An error must be a statement about the payload that holds regardless of how
 * any consumer behaves — a duplicate code, a negative target, a contradiction between two fields of
 * one item, a section whose declared counterparty scope cannot intersect its screen's. Everything
 * merely unusual is a warning, because a gate that refuses the unusual teaches authors to route
 * around it. The earlier version of this gate hard-refused a flat payload with a reason that was
 * factually false for that shape; that is why the rule is written down here rather than inferred.
 */
@Component
public class CpConfigValidator {

    private static final Logger log = LoggerFactory.getLogger(CpConfigValidator.class);

    public static final String CP_MASTER = "CP_MASTER";

    /** Implicit screen a FLAT {@code {items:[…]}} template is read as. */
    public static final String DEFAULT_SCREEN_KEY = "DEFAULT";
    /** Implicit section a FLAT {@code {items:[…]}} template is read as. */
    public static final String DEFAULT_SECTION_KEY = "DEFAULT";

    /**
     * {@code editable} when the template declares nothing. TRUE, deliberately: an undeclared axis is
     * a template that does not restrict amendment, not one that forbids it. The defect this gate was
     * built around was a consumer that FORCED this value over a declared {@code false}; the fix is
     * that a declared value always wins, not that the default flips.
     */
    public static final boolean DEFAULT_EDITABLE = true;

    /** {@code populateMode} when the template declares neither it nor {@code prePopulate}. */
    public static final String DEFAULT_POPULATE_MODE = "NOT_APPLICABLE";

    /** The closed set of populate modes. {@code prePopulate:true/false} maps onto two of them. */
    public static final Set<String> POPULATE_MODES =
            Set.of("PRE_POPULATED", "ON_REQUEST", "NOT_APPLICABLE");

    /** A target beyond this many days is unusual enough to tell a checker about — never refused. */
    private static final int UNUSUAL_TARGET_DAYS = 365;

    /** Only the first few errors are quoted, so a 400 message stays readable. */
    private static final int MAX_REPORTED = 8;

    private final MasterDataService masters;

    public CpConfigValidator(MasterDataService masters) {
        this.masters = masters;
    }

    // ============================================================ published shapes

    public enum Severity { ERROR, WARNING }

    /** One authoring finding. {@code path} locates it inside the payload; {@code code} is stable. */
    public record Finding(String severity, String code, String path, String message) { }

    /** One declaration of a condition code: the counterparty scope it sits under, and where. */
    private record CodeScope(Set<String> types, String path) { }

    /** One resolved condition, with every axis stated — declared value or documented default. */
    public record ItemView(String screenKey, String sectionKey, String code, String title,
                           String description, boolean mandatory, boolean editable,
                           String populateMode, Integer targetDays,
                           boolean editableDeclared, boolean populateModeDeclared,
                           boolean targetDaysDeclared) { }

    public record SectionView(String key, String title, List<String> counterpartyTypes,
                              List<ItemView> items) { }

    public record ScreenView(String key, String title, List<String> counterpartyTypes,
                             List<SectionView> sections) { }

    /**
     * The authoring summary a maker previews and a CHECKER reads instead of a JSON diff. The tallies
     * are the axes the consumer must honour; {@code screens} is the resolved tree.
     */
    public record Analysis(String masterType, String recordKey, String jurisdiction, String shape,
                           int screenCount, int sectionCount, int itemCount,
                           int mandatoryCount, int editableCount, int nonEditableCount,
                           int prePopulatedCount, int onRequestCount, int withTargetDaysCount,
                           List<String> counterpartyTypes, List<ScreenView> screens,
                           List<Finding> errors, List<Finding> warnings) {

        public boolean valid() {
            return errors.isEmpty();
        }
    }

    // ============================================================ the gate

    /**
     * The submit/approve gate. A no-op for every master type other than {@code CP_MASTER}, so it is
     * safe to call unconditionally from {@code MasterController}.
     *
     * @throws ApiException 400 naming each provable error and where in the payload it sits
     */
    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !CP_MASTER.equalsIgnoreCase(masterType.trim())) return;
        Analysis a = analyse(masterType, recordKey, null, payload);
        if (a.valid()) return;
        StringBuilder sb = new StringBuilder("CP_MASTER/")
                .append(recordKey == null ? "(no recordKey)" : recordKey)
                .append(" cannot be authored: ");
        List<Finding> shown = a.errors().size() > MAX_REPORTED
                ? a.errors().subList(0, MAX_REPORTED) : a.errors();
        for (int i = 0; i < shown.size(); i++) {
            if (i > 0) sb.append("; ");
            Finding f = shown.get(i);
            sb.append('[').append(f.code()).append(" at ").append(f.path()).append("] ")
                    .append(f.message());
        }
        if (a.errors().size() > shown.size()) {
            sb.append(" (+").append(a.errors().size() - shown.size()).append(" more)");
        }
        throw ApiException.badRequest(sb.toString());
    }

    /** The authoring summary for a stored record (the checker's finding view). */
    public Analysis analyse(MasterRecord record) {
        return analyse(record.getMasterType(), record.getRecordKey(), record.getJurisdiction(),
                record.getPayload());
    }

    /**
     * Parses and tallies a {@code CP_MASTER} payload, returning every finding of both severities.
     * Never throws on content — a payload this cannot parse comes back AS findings, so the authoring
     * screen can render them and the checker can read them.
     */
    public Analysis analyse(String masterType, String recordKey, String jurisdiction,
                            Map<String, Object> payload) {
        List<Finding> errors = new ArrayList<>();
        List<Finding> warnings = new ArrayList<>();
        Map<String, Object> body = payload == null ? Map.of() : payload;

        Object screensRaw = body.get("screens");
        Object itemsRaw = body.get("items");
        boolean hasScreens = screensRaw != null;
        boolean hasItems = itemsRaw != null;

        if (!hasScreens && !hasItems) {
            errors.add(err("NO_CONDITIONS", "payload",
                    "a CP_MASTER payload must declare 'items' (flat) or 'screens' (structured); "
                    + "this one declares neither, so a facility of this type would seed ZERO "
                    + "conditions precedent and the pre-disbursement gate — which fails closed on an "
                    + "unseeded register — could never be satisfied"));
            return empty(recordKey, jurisdiction, "EMPTY", errors, warnings);
        }

        List<ScreenView> screens = new ArrayList<>();
        // Every declaration of every code, with the counterparty scope it was declared under. NOT a
        // flat set of codes: two declarations of one code collide only where their scopes can both
        // reach the same deal — see parseItem.
        Map<String, List<CodeScope>> codeScopes = new LinkedHashMap<>();
        Set<String> screenKeysSeen = new LinkedHashSet<>();
        String shape = hasScreens ? "STRUCTURED" : "FLAT";

        if (hasScreens) {
            if (!(screensRaw instanceof List<?> list)) {
                errors.add(err("SCREENS_NOT_A_LIST", "screens",
                        "'screens' must be a list of screen objects; got " + typeName(screensRaw)));
            } else {
                int si = 0;
                for (Object o : list) {
                    String path = "screens[" + si + "]";
                    si++;
                    if (!(o instanceof Map<?, ?> raw)) {
                        errors.add(err("SCREEN_NOT_AN_OBJECT", path,
                                "each screen must be an object; got " + typeName(o)));
                        continue;
                    }
                    ScreenView sv = parseScreen(asMap(raw), path, screenKeysSeen, codeScopes,
                            errors, warnings);
                    if (sv != null) screens.add(sv);
                }
            }
        }

        // The flat list, whether it is the WHOLE template or the not-yet-migrated remainder of a
        // structured one. Appending rather than ignoring it is what makes the shapes additive: a
        // half-migrated record keeps seeding the conditions nobody has moved into a screen yet.
        if (hasItems) {
            if (!(itemsRaw instanceof List<?> list)) {
                errors.add(err("ITEMS_NOT_A_LIST", "items",
                        "'items' must be a list of condition objects; got " + typeName(itemsRaw)));
            } else {
                List<ItemView> items = parseItems(list, DEFAULT_SCREEN_KEY, DEFAULT_SECTION_KEY,
                        "items", Set.of(), codeScopes, errors, warnings);
                if (!items.isEmpty() || !hasScreens) {
                    screens.add(new ScreenView(DEFAULT_SCREEN_KEY,
                            hasScreens ? "Unsectioned conditions" : "Conditions precedent",
                            List.of(),
                            List.of(new SectionView(DEFAULT_SECTION_KEY, "All conditions",
                                    List.of(), items))));
                }
            }
        }

        int itemCount = 0;
        int mandatory = 0;
        int editable = 0;
        int nonEditable = 0;
        int prePopulated = 0;
        int onRequest = 0;
        int withTarget = 0;
        int sectionCount = 0;
        for (ScreenView s : screens) {
            for (SectionView sec : s.sections()) {
                sectionCount++;
                for (ItemView it : sec.items()) {
                    itemCount++;
                    if (it.mandatory()) mandatory++;
                    if (it.editable()) {
                        editable++;
                    } else {
                        nonEditable++;
                    }
                    if ("PRE_POPULATED".equals(it.populateMode())) prePopulated++;
                    if ("ON_REQUEST".equals(it.populateMode())) onRequest++;
                    if (it.targetDays() != null) withTarget++;
                }
            }
        }

        if (itemCount == 0 && errors.isEmpty()) {
            errors.add(err("NO_CONDITIONS", hasScreens ? "screens" : "items",
                    "the template declares " + (hasScreens ? "screens" : "an items list")
                    + " but not one usable condition, so a facility of this type would seed ZERO "
                    + "conditions precedent and could never clear the pre-disbursement gate"));
        }

        // The counterparty-type axis the whole record covers: the union of every declared scope.
        // An EMPTY list means "every counterparty type", which is what every flat record means.
        Set<String> types = new TreeSet<>();
        boolean anyUnscoped = false;
        for (ScreenView s : screens) {
            for (SectionView sec : s.sections()) {
                Set<String> effective = effectiveTypes(s.counterpartyTypes(), sec.counterpartyTypes());
                if (effective.isEmpty()) {
                    anyUnscoped = true;
                } else {
                    types.addAll(effective);
                }
            }
        }
        warnUnknownCounterpartyTypes(types, warnings);

        return new Analysis(CP_MASTER, recordKey, jurisdiction, shape,
                screens.size(), sectionCount, itemCount, mandatory, editable, nonEditable,
                prePopulated, onRequest, withTarget,
                anyUnscoped ? List.of() : List.copyOf(types),
                List.copyOf(screens), List.copyOf(errors), List.copyOf(warnings));
    }

    // ============================================================ parsing

    private ScreenView parseScreen(Map<String, Object> screen, String path,
                                   Set<String> screenKeysSeen,
                                   Map<String, List<CodeScope>> codeScopes,
                                   List<Finding> errors, List<Finding> warnings) {
        String key = str(screen.get("key"));
        if (key == null) {
            errors.add(err("SCREEN_KEY_MISSING", path,
                    "every screen needs a non-blank 'key' — it is how a rendered screen and a "
                    + "seeded condition are joined back to the template"));
            return null;
        }
        String norm = key.toUpperCase(Locale.ROOT);
        if (!screenKeysSeen.add(norm)) {
            errors.add(err("SCREEN_KEY_DUPLICATE", path,
                    "screen key '" + key + "' is declared twice; the two screens would collapse into "
                    + "one and the later one's sections would be unreachable"));
            return null;
        }
        List<String> screenTypes = typeList(screen.get("counterpartyTypes"), path, errors);
        String title = str(screen.get("title"));

        List<SectionView> sections = new ArrayList<>();
        Object sectionsRaw = screen.get("sections");
        Set<String> sectionKeysSeen = new LinkedHashSet<>();
        // Whether a sections LIST was declared at all. Not "sections != null": a 'sections' that is
        // not a list is an error AND leaves the consumer reading the screen's own items (its
        // `instanceof List` test fails and it falls straight through to them), so this side has to
        // fall through to them too or the refused payload would be described wrongly on its way out.
        boolean sectionsDeclared = false;
        if (sectionsRaw != null && !(sectionsRaw instanceof List<?>)) {
            errors.add(err("SECTIONS_NOT_A_LIST", path + ".sections",
                    "'sections' must be a list of section objects; got " + typeName(sectionsRaw)));
        } else if (sectionsRaw instanceof List<?> list) {
            sectionsDeclared = true;
            int i = 0;
            for (Object o : list) {
                String spath = path + ".sections[" + i + "]";
                i++;
                if (!(o instanceof Map<?, ?> raw)) {
                    errors.add(err("SECTION_NOT_AN_OBJECT", spath,
                            "each section must be an object; got " + typeName(o)));
                    continue;
                }
                Map<String, Object> section = asMap(raw);
                String skey = str(section.get("key"));
                if (skey == null) {
                    errors.add(err("SECTION_KEY_MISSING", spath,
                            "every section needs a non-blank 'key'"));
                    continue;
                }
                String snorm = skey.toUpperCase(Locale.ROOT);
                if (!sectionKeysSeen.add(snorm)) {
                    errors.add(err("SECTION_KEY_DUPLICATE", spath,
                            "section key '" + skey + "' is declared twice inside screen '" + key
                            + "'; the two would collapse into one"));
                    continue;
                }
                List<String> sectionTypes = typeList(section.get("counterpartyTypes"), spath, errors);
                // PROVABLY dead config: a section scoped to counterparty types its own screen
                // excludes can never apply to any deal, so its conditions can never be seeded. This
                // is the refusal the earlier, false "unsatisfiable" one should have been.
                if (!screenTypes.isEmpty() && !sectionTypes.isEmpty()
                        && effectiveTypes(screenTypes, sectionTypes).isEmpty()) {
                    errors.add(err("SECTION_SCOPE_UNREACHABLE", spath,
                            "section '" + skey + "' is scoped to " + HumanText.list(sectionTypes)
                            + " while its screen '" + key + "' is scoped to " + HumanText.list(screenTypes)
                            + "; the two cannot intersect, so none of this section's conditions "
                            + "could ever be seeded for any counterparty"));
                    continue;
                }
                List<ItemView> items = parseItems(section.get("items"), norm, snorm,
                        spath + ".items", effectiveTypes(screenTypes, sectionTypes), codeScopes,
                        errors, warnings);
                if (items.isEmpty()) {
                    warnings.add(warn("SECTION_EMPTY", spath,
                            "section '" + skey + "' declares no conditions; it will render as an "
                            + "empty section and seed nothing"));
                }
                sections.add(new SectionView(snorm, str(section.get("title")), sectionTypes, items));
            }
        }

        // A screen may carry conditions DIRECTLY, and it may do so ALONGSIDE its sections. Read here
        // unconditionally, and AFTER the sections, because that is exactly what decision-service's
        // CpTemplateReader does (sections loop, then the screen's own items, then the flat
        // remainder) — and the order is not cosmetic: it decides which declaration of a colliding
        // code is the first one, and therefore which one a register ends up holding.
        //
        // THE DEFECT THIS IS THE FIX FOR. This branch used to run only when the screen declared no
        // 'sections' at all, so a screen carrying BOTH gave one governed record two answers in both
        // directions at once: the consumer seeded the screen-level conditions while the authoring
        // gate, the checker's review and the screens tree never parsed them (a condition precedent
        // approved by a checker who could not see it, and a code colliding with a section item never
        // raised as a duplicate because this side never added it to the code map); and where the
        // declared sections were empty, this side reached itemCount == 0 and REFUSED the record for
        // declaring "not one usable condition" — factually false, since the consumer reads one. The
        // shape is LEGAL (both classes document it as the additive, migrate-one-screen-at-a-time
        // authoring), so the fix is that this side honours it, not that it refuses it.
        List<ItemView> direct = parseItems(screen.get("items"), norm, DEFAULT_SECTION_KEY,
                path + ".items", new LinkedHashSet<>(screenTypes), codeScopes, errors, warnings);
        if (!sectionsDeclared) {
            // No sections at all: the terser authoring of exactly one section. The section exists
            // even when it holds nothing, so an empty screen still reports a section.
            sections.add(new SectionView(DEFAULT_SECTION_KEY, title, List.of(), direct));
        } else if (!direct.isEmpty()) {
            if (!sectionKeysSeen.add(DEFAULT_SECTION_KEY)) {
                // A declared section already keyed DEFAULT. Both this side and the consumer stamp
                // screen-level items with the DEFAULT section key, so the two groups merge under one
                // label. A WARNING and not an error: every condition is still seeded under its own
                // code, so nothing is lost and nothing is provably wrong — only the grouping reads
                // as one section where the author wrote two.
                warnings.add(warn("SCREEN_ITEMS_SHARE_DEFAULT_SECTION", path + ".items",
                        "screen '" + key + "' declares conditions directly AND a section keyed '"
                        + DEFAULT_SECTION_KEY + "'; both are stamped with the '" + DEFAULT_SECTION_KEY
                        + "' section key, so the two groups render and seed as one section"));
            }
            sections.add(new SectionView(DEFAULT_SECTION_KEY, "Unsectioned conditions",
                    List.of(), direct));
        }
        return new ScreenView(norm, title, screenTypes, List.copyOf(sections));
    }

    private List<ItemView> parseItems(Object raw, String screenKey, String sectionKey, String path,
                                      Set<String> scope, Map<String, List<CodeScope>> codeScopes,
                                      List<Finding> errors, List<Finding> warnings) {
        List<ItemView> out = new ArrayList<>();
        if (raw == null) return out;
        if (!(raw instanceof List<?> list)) {
            errors.add(err("ITEMS_NOT_A_LIST", path,
                    "'items' must be a list of condition objects; got " + typeName(raw)));
            return out;
        }
        int i = 0;
        for (Object o : list) {
            String ipath = path + "[" + i + "]";
            i++;
            if (!(o instanceof Map<?, ?> rawItem)) {
                errors.add(err("ITEM_NOT_AN_OBJECT", ipath,
                        "each condition must be an object; got " + typeName(o)));
                continue;
            }
            ItemView view = parseItem(asMap(rawItem), screenKey, sectionKey, ipath, scope,
                    codeScopes, errors, warnings);
            if (view != null) out.add(view);
        }
        return out;
    }

    private ItemView parseItem(Map<String, Object> m, String screenKey, String sectionKey,
                               String path, Set<String> scope,
                               Map<String, List<CodeScope>> codeScopes, List<Finding> errors,
                               List<Finding> warnings) {
        String code = str(m.get("code"));
        if (code == null) {
            errors.add(err("ITEM_CODE_MISSING", path,
                    "every condition needs a non-blank 'code' — the register, the sanction-condition "
                    + "idempotency check and the drawdown blocker list all key on it"));
            return null;
        }
        // DUPLICATE CODE, SCOPED. The register keys on code, so two declarations of one code
        // collapse — but only for a deal that can reach both. Two screens scoped to counterparty
        // types that cannot intersect are the obvious (facility type x counterparty type) authoring:
        // one condition code worded and targeted differently for an SME and for a large corporate.
        // No deal's register can ever hold both, so the collapse this refusal describes cannot
        // happen for that shape, and the blanket refusal stated a consequence that was false for it.
        // The consumer's own de-duplication is scoped the same way, and had to be: template-global
        // first-declaration-wins dropped the second declaration BEFORE any counterparty narrowing,
        // so a large-corporate deal seeded NOTHING for a code whose surviving declaration was the
        // SME-scoped one — the silent drop this gate exists to make impossible.
        String codeNorm = code.toUpperCase(Locale.ROOT);
        List<CodeScope> seen = codeScopes.computeIfAbsent(codeNorm, k -> new ArrayList<>());
        for (CodeScope prior : seen) {
            if (!scopesCanIntersect(prior.types(), scope)) continue;
            errors.add(err("ITEM_CODE_DUPLICATE", path,
                    "condition code '" + code + "' is declared here and again at " + prior.path()
                    + ", and the two declarations both apply to " + overlapText(prior.types(), scope)
                    + "; the register keys on code, so for such a deal the second condition would be "
                    + "indistinguishable from the first and silently disappear into it. Declaring "
                    + "one code twice is legal only where the two counterparty scopes cannot "
                    + "intersect, so that no deal can ever reach both"));
            return null;
        }
        seen.add(new CodeScope(Set.copyOf(scope), path));
        String title = str(m.get("title"));
        if (title == null) {
            errors.add(err("ITEM_TITLE_MISSING", path,
                    "condition '" + code + "' has no 'title'; the title is what the blocker list "
                    + "shows the person who cannot draw down"));
            return null;
        }

        // mandatory and editable are TYPE-CHECKED, exactly as prePopulate is below. They were
        // not, and they are the two axes that ARE the control: `{"editable": 0}` resolved through
        // the fallback to the permissive editable=true, raised no error AND no warning (declaring
        // the key suppresses EDITABLE_AXIS_NOT_DECLARED), and shipped an amendable condition under
        // an author's declaration that it was frozen. A value that is neither a boolean nor the
        // string spelling of one is provably wrong about the payload alone, which is this gate's
        // own standard for an error. An explicit null is NOT wrong — it is the axis left undeclared,
        // and is reported as such.
        boolean mandatoryDeclared = m.containsKey("mandatory") && m.get("mandatory") != null;
        Boolean mandatoryValue = mandatoryDeclared ? boolOrNull(m.get("mandatory")) : null;
        if (mandatoryDeclared && mandatoryValue == null) {
            errors.add(err("MANDATORY_NOT_BOOLEAN", path,
                    "condition '" + code + "' declares 'mandatory' as " + typeName(m.get("mandatory"))
                    + "; it is a boolean. Left to the default it would become a MANDATORY drawdown "
                    + "blocker that cannot be withdrawn from the register"));
            return null;
        }
        boolean mandatory = mandatoryValue == null || mandatoryValue;

        boolean editableDeclared = m.containsKey("editable") && m.get("editable") != null;
        Boolean editableValue = editableDeclared ? boolOrNull(m.get("editable")) : null;
        if (editableDeclared && editableValue == null) {
            errors.add(err("EDITABLE_NOT_BOOLEAN", path,
                    "condition '" + code + "' declares 'editable' as " + typeName(m.get("editable"))
                    + "; it is a boolean. Left to the default it would become editable=true and the "
                    + "desk could amend the wording an author declared to be the control"));
            return null;
        }
        boolean editable = editableValue == null ? DEFAULT_EDITABLE : editableValue;

        boolean populateDeclared = m.containsKey("populateMode") || m.containsKey("prePopulate");
        String populateMode = populateMode(m, path, code, errors);
        if (populateMode == null) return null;

        boolean targetDeclared = m.containsKey("targetDays") && m.get("targetDays") != null;
        Integer targetDays = targetDays(m.get("targetDays"), path, code, errors);
        if (targetDeclared && targetDays == null) return null;   // the error is already recorded

        itemFindings(code, path, mandatory, editable, editableDeclared, populateMode, targetDays,
                warnings);

        return new ItemView(screenKey, sectionKey, code, title, str(m.get("description")),
                mandatory, editable, populateMode, targetDays,
                editableDeclared, populateDeclared, targetDeclared);
    }

    /**
     * Resolves the pre-populate axis from either spelling. A payload declaring BOTH
     * {@code populateMode} and a {@code prePopulate} boolean that contradicts it is refused: one
     * item would then carry two answers to one question, which is the precise defect this whole gate
     * exists to prevent, and no consumer's tie-break could be correct.
     */
    private String populateMode(Map<String, Object> m, String path, String code,
                                List<Finding> errors) {
        String declared = str(m.get("populateMode"));
        boolean toggleDeclared = m.containsKey("prePopulate") && m.get("prePopulate") != null;
        Boolean toggle = toggleDeclared ? boolOrNull(m.get("prePopulate")) : null;
        if (toggleDeclared && toggle == null) {
            errors.add(err("PRE_POPULATE_NOT_BOOLEAN", path,
                    "condition '" + code + "' declares 'prePopulate' as "
                    + typeName(m.get("prePopulate")) + "; it is a boolean toggle"));
            return null;
        }
        if (declared != null) {
            String norm = declared.toUpperCase(Locale.ROOT);
            if (!POPULATE_MODES.contains(norm)) {
                errors.add(err("POPULATE_MODE_UNKNOWN", path,
                        "condition '" + code + "' declares populateMode '" + declared
                        + "'; the closed set is " + HumanText.sorted(POPULATE_MODES)));
                return null;
            }
            if (toggle != null && toggle != "PRE_POPULATED".equals(norm)) {
                errors.add(err("POPULATE_MODE_CONTRADICTED", path,
                        "condition '" + code + "' declares populateMode '" + norm
                        + "' AND prePopulate=" + toggle + "; one condition cannot carry two answers "
                        + "to the pre-populate question — drop one of them"));
                return null;
            }
            return norm;
        }
        if (toggle != null) return toggle ? "PRE_POPULATED" : DEFAULT_POPULATE_MODE;
        return DEFAULT_POPULATE_MODE;
    }

    private Integer targetDays(Object raw, String path, String code, List<Finding> errors) {
        if (raw == null) return null;
        Integer v = null;
        if (raw instanceof Number n) {
            double d = n.doubleValue();
            if (!Double.isNaN(d) && !Double.isInfinite(d) && d == Math.rint(d)) v = (int) d;
        } else if (raw instanceof String s && !s.isBlank()) {
            try {
                v = Integer.valueOf(s.trim());
            } catch (NumberFormatException ignored) {
                v = null;
            }
        }
        if (v == null) {
            errors.add(err("TARGET_DAYS_NOT_AN_INTEGER", path,
                    "condition '" + code + "' declares targetDays '" + HumanText.value(raw)
                    + "'; it must be a whole number of days"));
            return null;
        }
        if (v < 0) {
            errors.add(err("TARGET_DAYS_NEGATIVE", path,
                    "condition '" + code + "' declares targetDays " + v
                    + "; a target to clear cannot fall before the sanction it hangs off"));
            return null;
        }
        return v;
    }

    /**
     * The WARNING half — things worth telling a checker that are not provably wrong.
     *
     * <p>Note what is deliberately absent: <b>mandatory + non-editable is neither refused nor
     * warned.</b> It is the strongest, most ordinary thing a CP template can say ("this condition is
     * required and the desk may not reword it"), and the earlier gate refused exactly that
     * combination as "unsatisfiable" — a reason that was factually false, because the consumer of
     * the day forced {@code editable=true} and so made every such item amendable anyway. Refusing
     * the strongest legal declaration is the worst possible false positive for a control.</p>
     */
    private void itemFindings(String code, String path, boolean mandatory, boolean editable,
                              boolean editableDeclared, String populateMode, Integer targetDays,
                              List<Finding> warnings) {
        if (mandatory && !editableDeclared) {
            warnings.add(warn("EDITABLE_AXIS_NOT_DECLARED", path,
                    "condition '" + code + "' is mandatory but declares no 'editable' axis, so it "
                    + "defaults to editable=" + DEFAULT_EDITABLE + " and the desk may amend its "
                    + "wording; declare it explicitly if the wording is the control"));
        }
        if (!mandatory && !editable) {
            warnings.add(warn("ADVISORY_AND_FROZEN", path,
                    "condition '" + code + "' is advisory (non-mandatory) yet non-editable — it "
                    + "blocks nothing and nobody may amend it, which is legal but rarely intended"));
        }
        if (!mandatory && "PRE_POPULATED".equals(populateMode)) {
            warnings.add(warn("ADVISORY_PRE_POPULATED", path,
                    "condition '" + code + "' is advisory yet pre-populated; evidence will be "
                    + "attached to an item that blocks nothing"));
        }
        if (targetDays != null && targetDays > UNUSUAL_TARGET_DAYS) {
            warnings.add(warn("TARGET_DAYS_UNUSUAL", path,
                    "condition '" + code + "' targets " + targetDays + " days (over "
                    + UNUSUAL_TARGET_DAYS + "); legal, but longer than any sanction validity the "
                    + "platform ships"));
        }
    }

    /**
     * Warns about a declared counterparty type the platform cannot currently select. A WARNING and
     * not an error on purpose: {@code CODE_VALUE/SEGMENT} is itself a governed, extensible record
     * (the CAM-format packs append to it), so authoring CP configuration ahead of the segment that
     * will use it is legitimate sequencing, not a mistake. Entirely best-effort — an unreadable
     * SEGMENT record withdraws the warning, never the submission.
     */
    private void warnUnknownCounterpartyTypes(Set<String> declared, List<Finding> warnings) {
        if (declared.isEmpty()) return;
        Set<String> known;
        try {
            known = new LinkedHashSet<>(
                    CodeValueReader.codes(masters.active("CODE_VALUE", "SEGMENT").getPayload()));
        } catch (Exception e) {
            log.debug("CODE_VALUE/SEGMENT unreadable; skipping the counterparty-type check ({})",
                    e.getMessage());
            return;
        }
        if (known.isEmpty()) return;
        List<String> unknown = declared.stream().filter(t -> !known.contains(t)).sorted().toList();
        if (!unknown.isEmpty()) {
            warnings.add(warn("COUNTERPARTY_TYPE_UNKNOWN", "screens[].counterpartyTypes",
                    "counterparty type(s) " + HumanText.list(unknown) + " are not in the CODE_VALUE/SEGMENT "
                    + "vocabulary, so no deal can currently carry them and the screens scoped to "
                    + "them will not apply to anything"));
        }
    }

    // ============================================================ scope arithmetic

    /**
     * The counterparty types a section effectively applies to: the screen's scope narrowed by the
     * section's. An EMPTY set means UNSCOPED — every counterparty type — which is what every flat
     * record means and must keep meaning.
     */
    public static Set<String> effectiveTypes(List<String> screenTypes, List<String> sectionTypes) {
        if (screenTypes == null || screenTypes.isEmpty()) {
            return sectionTypes == null ? Set.of() : new LinkedHashSet<>(sectionTypes);
        }
        if (sectionTypes == null || sectionTypes.isEmpty()) {
            return new LinkedHashSet<>(screenTypes);
        }
        Set<String> out = new LinkedHashSet<>(screenTypes);
        out.retainAll(sectionTypes);
        return out;
    }

    /**
     * True when two declared counterparty scopes can both reach one deal. An EMPTY scope is
     * UNSCOPED — it applies to every counterparty type — so it intersects everything, including
     * another empty one. This is the test both sides of the record use for a duplicate code, and it
     * must stay identical to {@code CpTemplateReader}'s.
     */
    public static boolean scopesCanIntersect(Set<String> a, Set<String> b) {
        if (a == null || a.isEmpty() || b == null || b.isEmpty()) return true;
        for (String t : a) {
            if (b.contains(t)) return true;
        }
        return false;
    }

    /** How a duplicate-code refusal names the deals that would actually reach both declarations. */
    private static String overlapText(Set<String> a, Set<String> b) {
        if (a == null || a.isEmpty() || b == null || b.isEmpty()) return "every counterparty type";
        Set<String> both = new TreeSet<>(a);
        both.retainAll(b);
        return "counterparty type(s) " + HumanText.sorted(both);
    }

    /** True when an unscoped-or-matching scope applies to {@code counterpartyType}. */
    public static boolean appliesTo(Set<String> effectiveTypes, String counterpartyType) {
        if (effectiveTypes == null || effectiveTypes.isEmpty()) return true;
        if (counterpartyType == null || counterpartyType.isBlank()) return false;
        return effectiveTypes.contains(counterpartyType.trim().toUpperCase(Locale.ROOT));
    }

    // ============================================================ helpers

    private List<String> typeList(Object raw, String path, List<Finding> errors) {
        if (raw == null) return List.of();
        if (!(raw instanceof List<?> list)) {
            errors.add(err("COUNTERPARTY_TYPES_NOT_A_LIST", path + ".counterpartyTypes",
                    "'counterpartyTypes' must be a list of counterparty-type codes; got "
                    + typeName(raw)));
            return List.of();
        }
        Set<String> out = new LinkedHashSet<>();
        for (Object o : list) {
            String s = str(o);
            if (s != null) out.add(s.toUpperCase(Locale.ROOT));
        }
        return List.copyOf(out);
    }

    private static Analysis empty(String recordKey, String jurisdiction, String shape,
                                  List<Finding> errors, List<Finding> warnings) {
        return new Analysis(CP_MASTER, recordKey, jurisdiction, shape, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                List.of(), List.of(), List.copyOf(errors), List.copyOf(warnings));
    }

    private static Finding err(String code, String path, String message) {
        return new Finding(Severity.ERROR.name(), code, path, message);
    }

    private static Finding warn(String code, String path, String message) {
        return new Finding(Severity.WARNING.name(), code, path, message);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> asMap(Map<?, ?> raw) {
        return (Map<String, Object>) raw;
    }

    private static String str(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        return s.isEmpty() ? null : s;
    }

    private static boolean bool(Object v, boolean fallback) {
        Boolean b = boolOrNull(v);
        return b == null ? fallback : b;
    }

    private static Boolean boolOrNull(Object v) {
        if (v == null) return null;
        if (v instanceof Boolean b) return b;
        String s = String.valueOf(v).trim();
        if ("true".equalsIgnoreCase(s)) return Boolean.TRUE;
        if ("false".equalsIgnoreCase(s)) return Boolean.FALSE;
        return null;
    }

    private static String typeName(Object v) {
        if (v == null) return "null";
        if (v instanceof Map) return "an object";
        if (v instanceof List) return "a list";
        if (v instanceof Boolean) return "a boolean";
        if (v instanceof Number) return "a number";
        return "a string ('" + v + "')";
    }
}
