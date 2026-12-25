package com.helix.config.service;

import com.helix.common.lang.LanguageDetector;
import com.helix.common.lang.ShippedLanguage;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.policy.DocTemplateClauses;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Theme O (week 3, lane c): the payload gate for the languages the UI and customer notices are offered in. Refused
 * 400, naming the record, at maker submit and again at approval; a no-op for every other master type.
 *
 * <ul>
 *   <li>{@code LANGUAGE} (record key = a lower-case ISO 639-1 code): {@code label}, {@code nativeLabel},
 *       {@code direction} {@code ltr} | {@code rtl}, a {@code script} the platform can read
 *       ({@link LanguageDetector#scripts()}), {@code default} and {@code active} true / false. Exactly one ACTIVE
 *       default language must remain, and the default cannot be retired. The direction is read from this record,
 *       never from the code. Not the {@code TRANSLATION_LANGUAGE} code list (the E3 machine-translation targets):
 *       neither validates against the other.</li>
 *   <li>{@code UI_TRANSLATION} (record key {@code <lang>:<namespace>}): {@code entries} maps a shipped English text to
 *       its translation. The language must be an ACTIVE {@code LANGUAGE} other than the shipped one
 *       ({@link ShippedLanguage}, whichever language is the default); at most
 *       {@value #MAX_ENTRIES} entries; no key or text over {@value #MAX_TEXT} characters; no {@code <}, {@code >} or
 *       {@code {{} in a text; each text in the language's script unless it equals its key (an acronym kept as is);
 *       and one source text translated by two ACTIVE records of one language is refused (the NOMENCLATURE rule).
 *       A retirement ({@code active: false}) may name a RETIRED language, so a translation never outlives its
 *       language unremovable; its text is still checked against that language's script.</li>
 *   <li>an {@code EMAIL_TEMPLATE} keyed {@code <EVENT>_APPLICANT_<LANG>}: the language a {@code LANGUAGE} other than
 *       the shipped one,
 *       active or retired (a template has no retirement of its own, and it is used only while its language is active,
 *       so a retired language's wording can still be corrected); a subject and a body; only {@code {{vars}}} a
 *       customer-facing notice carries ({@link LifecycleNoticeService#APPLICANT_VARS} plus {@code channel}); the text
 *       in the language's script.</li>
 * </ul>
 *
 * <p>The cross-record rules (one active default; one translation per source text) are check-then-act:
 * {@link MasterDataService#approve} runs {@link #validate} again under its lock (G1).</p>
 *
 * <p>No model writes or suggests any of these texts: a translation is authored by a person under maker-checker.</p>
 */
@Component
public class LanguageMasterValidator {

    public static final String LANGUAGE = "LANGUAGE";
    public static final String UI_TRANSLATION = "UI_TRANSLATION";
    public static final String EMAIL_TEMPLATE = "EMAIL_TEMPLATE";
    public static final String DOC_CLAUSE_TEXT = "DOC_CLAUSE_TEXT";
    public static final String DOCUMENT_LANGUAGE = "DOCUMENT_LANGUAGE";
    public static final String TNC_MASTER = "TNC_MASTER";
    public static final String DOC_TEMPLATE_MASTER = "DOC_TEMPLATE_MASTER";
    /** The longest clause body, title or label a document master holds. */
    public static final int MAX_CLAUSE_TEXT = 4000;
    /** The variables a DOC_CLAUSE_TEXT variant may require (decision-service's presence tests). */
    public static final Set<String> CLAUSE_REQUIRABLE = Set.of("borrower", "currency", "amount", "tenorMonths",
            "grade", "rate", "raroc", "jurisdiction", "facilities", "conditions", "charges");
    /** The placeholders a DOC_CLAUSE_TEXT body may name: the closed set decision-service renders. */
    public static final Set<String> CLAUSE_PLACEHOLDERS = Set.of("borrower", "currency", "amount", "tenorMonths",
            "grade", "rate", "raroc", "jurisdiction", "facilitiesTable", "conditionsList", "chargesTable");
    private static final Set<String> CLAUSE_KEYS = Set.of("language", "clauseKey", "title", "variants", "labels",
            "illustrative", "active");
    private static final Set<String> TABLE_LABELS = Set.of("facility", "type", "amount", "tenor", "rate");
    private static final Set<String> DOC_LANGUAGE_KEYS = Set.of("language", "templates", "labels", "illustrative",
            "active");
    private static final List<String> DOC_LANGUAGE_LABELS = List.of("borrower", "amount", "tenor", "months",
            "footerTemplate", "footerModel", "governingNote");
    private static final Pattern CLAUSE_KEY = Pattern.compile("[a-z][a-z0-9_]{0,59}");
    public static final int MAX_ENTRIES = 500;
    public static final int MAX_TEXT = 200;
    private static final Pattern CODE = Pattern.compile("[a-z]{2}");
    private static final Pattern NAMESPACE = Pattern.compile("[a-z][a-z0-9-]{0,39}");
    private static final Pattern APPLICANT_TEMPLATE = Pattern.compile(".+_APPLICANT_([A-Z]{2})");
    private static final Pattern VAR = Pattern.compile("\\{\\{\\s*([A-Za-z0-9_.]+)\\s*}}");

    private final MasterDataService masters;

    public LanguageMasterValidator(MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (LANGUAGE.equalsIgnoreCase(masterType)) language(recordKey, p);
        else if (UI_TRANSLATION.equalsIgnoreCase(masterType)) uiTranslation(recordKey, p);
        else if (EMAIL_TEMPLATE.equalsIgnoreCase(masterType) && recordKey != null) {
            Matcher m = APPLICANT_TEMPLATE.matcher(recordKey.strip());
            if (m.matches()) applicantTemplate(recordKey, m.group(1).toLowerCase(Locale.ROOT), p);
        }
        else if (DOC_CLAUSE_TEXT.equalsIgnoreCase(masterType)) docClauseText(recordKey, p);
        else if (DOCUMENT_LANGUAGE.equalsIgnoreCase(masterType)) documentLanguage(recordKey, p);
        else if (TNC_MASTER.equalsIgnoreCase(masterType) && p.containsKey("texts")) tncTexts(recordKey, p);
    }

    /**
     * Week-4 decision 8: {@code DOC_CLAUSE_TEXT} and {@code DOCUMENT_LANGUAGE} are global. Document generation reads
     * only their jurisdiction-free rows, so a scoped record would be approved, counted as coverage and never rendered.
     * 400 for a non-blank jurisdiction on either type, at submit and again at approval; a no-op for every other type.
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || jurisdiction == null || jurisdiction.isBlank()) return;
        if (!DOC_CLAUSE_TEXT.equalsIgnoreCase(masterType) && !DOCUMENT_LANGUAGE.equalsIgnoreCase(masterType)) return;
        throw bad(masterType.toUpperCase(Locale.ROOT), recordKey, "a document's clause text and its second language are"
                + " the same in every jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would"
                + " never be used — submit it with no jurisdiction");
    }

    // ------------------------------------------------------------------ the in-process reads other validators share

    /** The ACTIVE language {@code code} (its payload), or empty when the master holds none active. */
    public Optional<Map<String, Object>> activeLanguage(String code) {
        return languageRecord(code).filter(pl -> !Boolean.FALSE.equals(pl.get("active")));
    }

    /**
     * The language {@code code} as the master holds it now (its payload), active or retired ({@code active: false});
     * empty when the master holds no record for it.
     */
    public Optional<Map<String, Object>> languageRecord(String code) {
        if (code == null || code.isBlank()) return Optional.empty();
        String c = code.strip().toLowerCase(Locale.ROOT);
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            if (r.getRecordKey() == null || !r.getRecordKey().equalsIgnoreCase(c)) continue;
            return Optional.of(r.getPayload() == null ? Map.of() : r.getPayload());
        }
        return Optional.empty();
    }

    /** The ACTIVE language codes, sorted (named in a refusal). */
    public List<String> activeCodes() {
        Set<String> out = new java.util.TreeSet<>();
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            Map<String, Object> pl = r.getPayload() == null ? Map.of() : r.getPayload();
            if (r.getRecordKey() != null && !Boolean.FALSE.equals(pl.get("active"))) {
                out.add(r.getRecordKey().toLowerCase(Locale.ROOT));
            }
        }
        return List.copyOf(out);
    }

    /** 400 naming the active list unless {@code code} is an ACTIVE LANGUAGE; returns its payload. */
    public Map<String, Object> requireActive(String type, String key, String field, String code) {
        return activeLanguage(code).orElseThrow(() -> notActive(type, key, field, code));
    }

    /**
     * {@link #requireActive}, or — when {@code retiredAllowed} — a retired language too, whose record still states the
     * script the dependent's text is checked against. 400 naming the active list when the master holds neither.
     */
    public Map<String, Object> requireGoverned(String type, String key, String field, String code, boolean retiredAllowed) {
        if (!retiredAllowed) return requireActive(type, key, field, code);
        return languageRecord(code).orElseThrow(() -> notActive(type, key, field, code));
    }

    private ApiException notActive(String type, String key, String field, String code) {
        return bad(type, key, field + " '" + code + "' is not an active Language (active: "
                + String.join(", ", activeCodes()) + ")");
    }

    // ------------------------------------------------------------------ LANGUAGE

    private void language(String key, Map<String, Object> p) {
        String k = key == null ? "" : key.strip();
        if (!CODE.matcher(k).matches()) {
            throw bad(LANGUAGE, key, "the record key must be a lower-case ISO 639-1 code (two letters, e.g. ar)");
        }
        text(LANGUAGE, key, p, "label", 60);
        text(LANGUAGE, key, p, "nativeLabel", 60);
        Object dir = p.get("direction");
        if (!"ltr".equals(dir) && !"rtl".equals(dir)) throw bad(LANGUAGE, key, "direction must be ltr or rtl");
        Object script = p.get("script");
        if (!(script instanceof String sc) || !LanguageDetector.scripts().contains(sc)) {
            throw bad(LANGUAGE, key, "script must be one the platform reads (" + String.join(", ",
                    LanguageDetector.scripts()) + ")");
        }
        for (String f : List.of("default", "active")) {
            if (!(p.get(f) instanceof Boolean)) throw bad(LANGUAGE, key, f + " must be true or false");
        }
        boolean mineDefault = Boolean.TRUE.equals(p.get("default"));
        boolean mineActive = Boolean.TRUE.equals(p.get("active"));
        if (mineDefault && !mineActive) {
            throw bad(LANGUAGE, key, "the default language cannot be retired (active: false)");
        }
        if (ShippedLanguage.is(k) && !mineActive) {
            throw bad(LANGUAGE, key, "'" + k + "' is the shipped language — the code's own text — and can never be"
                    + " retired (active: false)");
        }
        List<String> defaults = new ArrayList<>();
        if (mineDefault) defaults.add(k);
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            if (r.getRecordKey() == null || r.getRecordKey().equalsIgnoreCase(k)) continue;
            Map<String, Object> op = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.TRUE.equals(op.get("default")) && !Boolean.FALSE.equals(op.get("active"))) {
                defaults.add(r.getRecordKey());
            }
        }
        if (defaults.size() != 1) {
            throw bad(LANGUAGE, key, (defaults.isEmpty()
                    ? "exactly one active default language must remain; this change would leave none"
                    : "exactly one active default language must remain; this change would make "
                    + String.join(" and ", defaults) + " both the default")
                    + " — change the default through the default-language switch"
                    + " (POST /config/api/languages/default-switch), which moves both records in one approved act");
        }
        // U3 lane f: a language that an ACTIVE document language opts in keeps a script and direction its bundled
        // print face can set (re-run at approval under master-records/all, so it serialises with a DOCUMENT_LANGUAGE
        // activation). This holds for a retiring edit too: the DOCUMENT_LANGUAGE check reads a retired language, so a
        // retirement that also moved the script or direction would leave the document language impossible to retire.
        for (MasterRecord r : masters.listActive(DOCUMENT_LANGUAGE)) {
            if (r.getRecordKey() == null || !r.getRecordKey().equalsIgnoreCase(k) || r.getPayload() == null
                    || !Boolean.TRUE.equals(r.getPayload().get("active"))) continue;
            String why = com.helix.common.lang.PrintFaces.refusal(k, String.valueOf(script), String.valueOf(dir));
            if (why != null) {
                throw bad(LANGUAGE, key, "DOCUMENT_LANGUAGE/" + k + " is active and " + why
                        + " — retire DOCUMENT_LANGUAGE/" + k + " first");
            }
        }
    }

    // ------------------------------------------------------------------ UI_TRANSLATION

    private void uiTranslation(String key, Map<String, Object> p) {
        String lang = p.get("language") instanceof String s ? s.strip() : "";
        String ns = p.get("namespace") instanceof String s ? s.strip() : "";
        if (!CODE.matcher(lang).matches()) throw bad(UI_TRANSLATION, key, "language must be a lower-case language code");
        if (!NAMESPACE.matcher(ns).matches()) {
            throw bad(UI_TRANSLATION, key, "namespace must be lower-case letters, digits or '-' (e.g. shell)");
        }
        if (key == null || !key.strip().equals(lang + ":" + ns)) {
            throw bad(UI_TRANSLATION, key, "the record key must be <language>:<namespace> (" + lang + ":" + ns + ")");
        }
        if (p.containsKey("illustrative") && !(p.get("illustrative") instanceof Boolean)) {
            throw bad(UI_TRANSLATION, key, "illustrative must be true or false");
        }
        if (p.containsKey("active") && !(p.get("active") instanceof Boolean)) {
            throw bad(UI_TRANSLATION, key, "active must be true or false");
        }
        // A retirement may name a retired language: the frontend skips an inactive record, and the language could not
        // otherwise be retired without leaving its translations ACTIVE and unremovable. Its text keeps its script check.
        boolean retiring = Boolean.FALSE.equals(p.get("active"));
        Map<String, Object> langRec = requireGoverned(UI_TRANSLATION, key, "language", lang, retiring);
        if (ShippedLanguage.is(lang)) {
            throw bad(UI_TRANSLATION, key, "'" + lang + "' is the shipped language: its text is the shipped text, so"
                    + " it takes no translation (rename a term through NOMENCLATURE instead)");
        }
        String script = String.valueOf(langRec.get("script"));
        if (!(p.get("entries") instanceof Map<?, ?> entries) || entries.isEmpty()) {
            throw bad(UI_TRANSLATION, key, "entries is required: shipped text → translation");
        }
        if (entries.size() > MAX_ENTRIES) {
            throw bad(UI_TRANSLATION, key, "entries holds " + entries.size() + " texts; at most " + MAX_ENTRIES
                    + " per record (split it into another namespace)");
        }
        Map<String, String> mine = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : entries.entrySet()) {
            String src = String.valueOf(e.getKey());
            if (src.isBlank() || src.length() > MAX_TEXT) {
                throw bad(UI_TRANSLATION, key, "the source text \"" + clip(src) + "\" must be 1-" + MAX_TEXT
                        + " characters");
            }
            if (!(e.getValue() instanceof String t) || t.isBlank() || t.length() > MAX_TEXT) {
                throw bad(UI_TRANSLATION, key, "the translation of \"" + clip(src) + "\" must be 1-" + MAX_TEXT
                        + " characters of text");
            }
            if (t.indexOf('<') >= 0 || t.indexOf('>') >= 0 || t.contains("{{")) {
                throw bad(UI_TRANSLATION, key, "the translation of \"" + clip(src) + "\" may not contain <, > or {{"
                        + " — a label is text, never markup or a placeholder");
            }
            if (!t.equals(src) && !script.equals(LanguageDetector.dominantScript(t))) {
                throw bad(UI_TRANSLATION, key, "the translation of \"" + clip(src) + "\" is not written in the "
                        + script + " script (a text kept as is must equal its source exactly)");
            }
            mine.put(src, t);
        }
        if (retiring) return;
        for (MasterRecord other : masters.listActive(UI_TRANSLATION)) {
            if (other.getRecordKey() == null || other.getRecordKey().equals(key.strip())) continue;
            Map<String, Object> op = other.getPayload() == null ? Map.of() : other.getPayload();
            if (Boolean.FALSE.equals(op.get("active")) || !lang.equals(op.get("language"))) continue;
            if (!(op.get("entries") instanceof Map<?, ?> theirs)) continue;
            for (String src : mine.keySet()) {
                if (theirs.containsKey(src)) {
                    throw bad(UI_TRANSLATION, key, "the text \"" + clip(src) + "\" is already translated by record '"
                            + other.getRecordKey() + "' — one text, one translation per language; edit that record,"
                            + " or remove it there first");
                }
            }
        }
    }

    // ------------------------------------------------------------------ EMAIL_TEMPLATE <EVENT>_APPLICANT_<LANG>

    private void applicantTemplate(String key, String lang, Map<String, Object> p) {
        // Active or retired: an EMAIL_TEMPLATE has no retirement of its own and is used only while its language is
        // active (LifecycleNoticeService reads the ACTIVE language first), so a retired language's wording stays editable.
        Map<String, Object> langRec = requireGoverned(EMAIL_TEMPLATE, key, "the template's language", lang, true);
        if (ShippedLanguage.is(lang)) {
            throw bad(EMAIL_TEMPLATE, key, "'" + lang + "' is the shipped language: its customer template is the"
                    + " one keyed without a language suffix");
        }
        String script = String.valueOf(langRec.get("script"));
        Set<String> allowed = new LinkedHashSet<>(LifecycleNoticeService.APPLICANT_VARS);
        allowed.add("channel");
        for (String f : List.of("subject", "body")) {
            if (!(p.get(f) instanceof String t) || t.isBlank()) {
                throw bad(EMAIL_TEMPLATE, key, f + " is required on a customer-facing template");
            }
            Matcher m = VAR.matcher(t);
            while (m.find()) {
                if (!allowed.contains(m.group(1))) {
                    throw bad(EMAIL_TEMPLATE, key, f + " names {{" + m.group(1) + "}}, which a customer-facing notice"
                            + " never carries (allowed: " + String.join(", ", allowed) + ")");
                }
            }
            String words = VAR.matcher(t).replaceAll(" ");
            if (t.indexOf('<') >= 0 || t.indexOf('>') >= 0) {
                throw bad(EMAIL_TEMPLATE, key, f + " may not contain < or > — the customer is sent text");
            }
            if (!script.equals(LanguageDetector.dominantScript(words))) {
                throw bad(EMAIL_TEMPLATE, key, f + " is not written in the " + script + " script of '" + lang + "'");
            }
        }
    }

    // ------------------------------------------------------------------ DOC_CLAUSE_TEXT <lang>:<clauseKey> (week 4)

    private void docClauseText(String key, Map<String, Object> p) {
        String t = DOC_CLAUSE_TEXT;
        for (String k : p.keySet()) {
            if (!CLAUSE_KEYS.contains(k)) {
                throw bad(t, key, "unknown key '" + k + "' (allowed: " + String.join(", ", new java.util.TreeSet<>(CLAUSE_KEYS)) + ")");
            }
        }
        String lang = p.get("language") instanceof String s ? s.strip() : "";
        String clause = p.get("clauseKey") instanceof String s ? s.strip() : "";
        if (!CODE.matcher(lang).matches()) throw bad(t, key, "language must be a lower-case language code");
        if (!CLAUSE_KEY.matcher(clause).matches()) {
            throw bad(t, key, "clauseKey must be lower-case letters, digits or '_' (e.g. sanction_summary)");
        }
        if (key == null || !key.strip().equals(lang + ":" + clause)) {
            throw bad(t, key, "the record key must be <language>:<clauseKey> (" + lang + ":" + clause + ")");
        }
        chargesClauseRule(key, lang, clause, p);
        flag(t, key, p, "illustrative");
        flag(t, key, p, "active");
        boolean retiring = Boolean.FALSE.equals(p.get("active"));
        Map<String, Object> langRec = requireGoverned(t, key, "language", lang, retiring);
        boolean shipped = com.helix.common.lang.ShippedLanguage.is(lang);
        String script = String.valueOf(langRec.get("script"));
        if (p.containsKey("title") || !shipped) clauseText(t, key, "title", p.get("title"), shipped, script, false);
        if (!(p.get("variants") instanceof List<?> variants) || variants.isEmpty()) {
            throw bad(t, key, "variants is required: [{requires: [...], body}], the first whose requires are all"
                    + " present wins");
        }
        int i = 0;
        for (Object o : variants) {
            i++;
            String where = "variant " + i;
            if (!(o instanceof Map<?, ?> v)) throw bad(t, key, where + " must be an object {requires, body}");
            for (Object k : v.keySet()) {
                if (!"requires".equals(k) && !"body".equals(k)) {
                    throw bad(t, key, where + " has an unknown key '" + k + "' (allowed: body, requires)");
                }
            }
            List<?> req = v.get("requires") == null ? List.of() : v.get("requires") instanceof List<?> l ? l : null;
            if (req == null) throw bad(t, key, where + ": requires must be a list of variable names");
            for (Object r : req) {
                if (!CLAUSE_REQUIRABLE.contains(String.valueOf(r))) {
                    throw bad(t, key, where + " requires '" + r + "', which is not a document variable (allowed: "
                            + String.join(", ", new java.util.TreeSet<>(CLAUSE_REQUIRABLE)) + ")");
                }
            }
            if (i == variants.size() && !req.isEmpty()) {
                throw bad(t, key, "the last variant must require nothing, so every document has a body");
            }
            clauseText(t, key, where + " body", v.get("body"), shipped, script, true);
        }
        // The facilities table's headers sit in the clause's own column: in a language other than the shipped one they
        // must be stated, or the renderer would put the English headers in that column (a column never mixes languages).
        boolean needsLabels = !shipped && !retiring && clause.equals("approved_facilities");
        if (needsLabels && !p.containsKey("labels")) {
            throw bad(t, key, "labels is required: the facilities table's headers in '" + lang + "' ("
                    + String.join(", ", new java.util.TreeSet<>(TABLE_LABELS)) + ") — without them the table would carry"
                    + " the English headers in the " + lang + " column");
        }
        if (p.containsKey("labels")) {
            if (!clause.equals("approved_facilities")) {
                throw bad(t, key, "labels are the facilities table headers: only approved_facilities takes them");
            }
            if (!(p.get("labels") instanceof Map<?, ?> lm) || !lm.keySet().equals(TABLE_LABELS)) {
                throw bad(t, key, "labels must name exactly: " + String.join(", ", new java.util.TreeSet<>(TABLE_LABELS)));
            }
            for (Map.Entry<?, ?> e : lm.entrySet()) {
                clauseText(t, key, "label '" + e.getKey() + "'", e.getValue(), shipped, script, false);
            }
        }
        if (retiring && shipped) {
            List<String> naming = templatesNaming(clause);
            if (!naming.isEmpty()) {
                throw bad(t, key, "the shipped text of '" + clause + "' cannot be retired while an active"
                        + " DOC_TEMPLATE_MASTER names it (" + String.join(", ", naming) + ") — every English document"
                        + " of that template would lose the clause");
            }
        }
    }

    /** U2 lane e: the charges clause key, English only. */
    public static final String CHARGES_CLAUSE = "charges_schedule";

    /**
     * U2 lane e: {@code {{chargesTable}}} and {@code requires: [charges]} belong to the record {@code en:charges_schedule}
     * alone (the charges table has English headers only), and no {@code <lang>:charges_schedule} other than the shipped
     * language's is accepted — so a DOCUMENT_LANGUAGE cannot activate over a template naming the clause.
     */
    private static void chargesClauseRule(String key, String lang, String clause, Map<String, Object> p) {
        String t = DOC_CLAUSE_TEXT;
        boolean shipped = com.helix.common.lang.ShippedLanguage.is(lang);
        if (CHARGES_CLAUSE.equals(clause) && !shipped) {
            throw bad(t, key, "the charges_schedule clause is English only: no '" + lang + ":charges_schedule' text is"
                    + " accepted (its table has English headers, and a column never mixes languages)");
        }
        if (CHARGES_CLAUSE.equals(clause)) return;
        if (p.get("variants") instanceof List<?> variants) {
            for (Object o : variants) {
                if (!(o instanceof Map<?, ?> v)) continue;
                if (v.get("requires") instanceof List<?> req && req.stream().anyMatch(r -> "charges".equals(String.valueOf(r)))) {
                    throw bad(t, key, "requires 'charges' is accepted only in the record en:charges_schedule");
                }
                if (v.get("body") instanceof String b && VAR.matcher(b).results()
                        .anyMatch(m -> "chargesTable".equals(m.group(1)))) {
                    throw bad(t, key, "{{chargesTable}} is accepted only in the record en:charges_schedule");
                }
            }
        }
    }

    /**
     * A clause title / body / label: text, no markup ({@code <} / {@code >}), only the closed placeholders (a body
     * only), and in a non-shipped language written in that language's script (figures and punctuation allowed).
     */
    private static void clauseText(String type, String key, String field, Object value, boolean shipped, String script,
                                   boolean placeholders) {
        if (!(value instanceof String s) || s.isBlank()) throw bad(type, key, field + " is required");
        if (s.length() > MAX_CLAUSE_TEXT) throw bad(type, key, field + " is longer than " + MAX_CLAUSE_TEXT + " characters");
        if (s.indexOf('<') >= 0 || s.indexOf('>') >= 0) {
            throw bad(type, key, field + " may not contain < or > — clause text is text; **bold** is the only markup");
        }
        Matcher m = VAR.matcher(s);
        while (m.find()) {
            if (!placeholders || !CLAUSE_PLACEHOLDERS.contains(m.group(1))) {
                throw bad(type, key, field + " names {{" + m.group(1) + "}}, which is not a document placeholder"
                        + (placeholders ? " (allowed: " + String.join(", ", new java.util.TreeSet<>(CLAUSE_PLACEHOLDERS)) + ")"
                        : " (a title or label takes none)"));
            }
        }
        String words = VAR.matcher(s).replaceAll(" ");
        if (words.contains("{{") || words.contains("}}")) {
            throw bad(type, key, field + " holds a malformed placeholder — write {{name}}");
        }
        // A body that is only a placeholder (the facilities table) or figures has no letters to judge; any text it does
        // hold must be in the language's script.
        String found = LanguageDetector.dominantScript(words);
        if (!shipped && found != null && !script.equals(found)) {
            throw bad(type, key, field + " is not written in the " + script + " script");
        }
        if (!shipped && found == null && !placeholders) {
            throw bad(type, key, field + " holds no text in the " + script + " script");
        }
    }

    /** The ACTIVE DOC_TEMPLATE_MASTER records whose clauses (or a variant's) name {@code clauseKey}, sorted. */
    private List<String> templatesNaming(String clauseKey) {
        Set<String> out = new java.util.TreeSet<>();
        for (MasterRecord r : masters.listActive(DOC_TEMPLATE_MASTER)) {
            if (templateClauses(r.getPayload()).contains(clauseKey)) out.add(r.getRecordKey());
        }
        return List.copyOf(out);
    }

    /**
     * Every clause key a template payload renders, lower-cased, in order: its own list — or, when it names none,
     * {@link DocTemplateClauses#DEFAULT}, the list document generation renders then — and each variant's.
     */
    public static List<String> templateClauses(Map<String, Object> payload) {
        Set<String> out = new LinkedHashSet<>();
        Map<String, Object> pl = payload == null ? Map.of() : payload;
        addClauses(out, pl.containsKey("clauses") ? pl.get("clauses") : DocTemplateClauses.DEFAULT);
        if (pl.get("variants") instanceof List<?> vs) {
            for (Object v : vs) if (v instanceof Map<?, ?> vm) addClauses(out, vm.get("clauses"));
        }
        return List.copyOf(out);
    }

    private static void addClauses(Set<String> out, Object list) {
        if (list instanceof List<?> l) for (Object o : l) if (o != null) out.add(String.valueOf(o).toLowerCase(Locale.ROOT));
    }

    // ------------------------------------------------------------------ DOCUMENT_LANGUAGE <lang> (week 4)

    private void documentLanguage(String key, Map<String, Object> p) {
        String t = DOCUMENT_LANGUAGE;
        for (String k : p.keySet()) {
            if (!DOC_LANGUAGE_KEYS.contains(k)) {
                throw bad(t, key, "unknown key '" + k + "' (allowed: " + String.join(", ", new java.util.TreeSet<>(DOC_LANGUAGE_KEYS)) + ")");
            }
        }
        String lang = p.get("language") instanceof String s ? s.strip() : "";
        if (!CODE.matcher(lang).matches() || key == null || !key.strip().equals(lang)) {
            throw bad(t, key, "the record key must be the language code it opts in, and language must equal it");
        }
        if (com.helix.common.lang.ShippedLanguage.is(lang)) {
            throw bad(t, key, "'" + lang + "' is the shipped language: every document is already written in it");
        }
        flag(t, key, p, "illustrative");
        flag(t, key, p, "active");
        boolean activating = Boolean.TRUE.equals(p.get("active"));
        Map<String, Object> langRec = requireGoverned(t, key, "language", lang, !activating);
        String script = String.valueOf(langRec.get("script"));
        // U3 lane f: a second column prints only in a bundled face whose direction is the LANGUAGE record's (helix-common
        // PrintFaces). Kept ahead of the title / label script checks below, so a faceless language is refused for that.
        // One exception: RETIRING a record that is ACTIVE now is never refused for its face. A record the cut accepted
        // (any rtl language, whatever its script) must stay retirable after the upgrade, and a retired record prints
        // nothing (the renderer reads active records only, and re-checks the face).
        boolean retiringActive = !activating && masters.listActive(t).stream().anyMatch(r -> r.getRecordKey() != null
                && r.getRecordKey().strip().equals(lang) && r.getPayload() != null
                && Boolean.TRUE.equals(r.getPayload().get("active")));
        String why = com.helix.common.lang.PrintFaces.refusal(lang, script, String.valueOf(langRec.get("direction")));
        if (why != null && !retiringActive) throw bad(t, key, why);
        if (!(p.get("templates") instanceof Map<?, ?> templates) || templates.isEmpty()) {
            throw bad(t, key, "templates is required: {<TEMPLATE_KEY>: {title}}");
        }
        Map<String, MasterRecord> active = new LinkedHashMap<>();
        for (MasterRecord r : masters.listActive(DOC_TEMPLATE_MASTER)) active.put(r.getRecordKey(), r);
        Map<String, List<String>> clausesOf = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : templates.entrySet()) {
            String tk = String.valueOf(e.getKey());
            MasterRecord tr = active.get(tk);
            if (tr == null) throw bad(t, key, "template '" + tk + "' is not an active DOC_TEMPLATE_MASTER record");
            if (!(e.getValue() instanceof Map<?, ?> tv) || tv.size() != 1 || !tv.containsKey("title")) {
                throw bad(t, key, "template '" + tk + "' must be {title}");
            }
            clauseText(t, key, "template '" + tk + "' title", tv.get("title"), false, script, false);
            clausesOf.put(tk, templateClauses(tr.getPayload()));
        }
        if (!(p.get("labels") instanceof Map<?, ?> labels) || !labels.keySet().equals(new LinkedHashSet<>(DOC_LANGUAGE_LABELS))) {
            throw bad(t, key, "labels must name exactly: " + String.join(", ", DOC_LANGUAGE_LABELS));
        }
        for (String l : DOC_LANGUAGE_LABELS) clauseText(t, key, "label '" + l + "'", labels.get(l), false, script, false);
        if (!activating) return;
        Set<String> have = new java.util.HashSet<>();
        for (MasterRecord r : masters.listActive(DOC_CLAUSE_TEXT)) {
            Map<String, Object> rp = r.getPayload() == null ? Map.of() : r.getPayload();
            // Global rows only, as decision-service's ClauseTexts reads them (a scoped row is never rendered).
            if (r.getJurisdiction() != null && !r.getJurisdiction().isBlank()) continue;
            if (r.getRecordKey() != null && !Boolean.FALSE.equals(rp.get("active"))) {
                have.add(r.getRecordKey().toLowerCase(Locale.ROOT));
            }
        }
        List<String> missing = new ArrayList<>();
        clausesOf.forEach((tk, keys) -> {
            for (String c : keys) if (!have.contains(lang + ":" + c)) missing.add(tk + "/" + c);
        });
        if (!missing.isEmpty()) {
            throw bad(t, key, "cannot be active while these clauses have no active " + lang + ": DOC_CLAUSE_TEXT: "
                    + String.join(", ", missing));
        }
    }

    // ------------------------------------------------------------------ TNC_MASTER texts (week 4)

    private void tncTexts(String key, Map<String, Object> p) {
        if (!(p.get("texts") instanceof Map<?, ?> texts) || texts.isEmpty()) {
            throw bad(TNC_MASTER, key, "texts must be {<language>: {title, body}}");
        }
        for (Map.Entry<?, ?> e : texts.entrySet()) {
            String lang = String.valueOf(e.getKey());
            if (!CODE.matcher(lang).matches()) throw bad(TNC_MASTER, key, "texts key '" + lang + "' is not a language code");
            if (com.helix.common.lang.ShippedLanguage.is(lang)) {
                throw bad(TNC_MASTER, key, "texts." + lang + ": the shipped text is the record's own text");
            }
            Map<String, Object> langRec = requireActive(TNC_MASTER, key, "texts language", lang);
            if (!(e.getValue() instanceof Map<?, ?> tv) || !tv.keySet().equals(Set.of("title", "body"))) {
                throw bad(TNC_MASTER, key, "texts." + lang + " must be exactly {title, body}");
            }
            String script = String.valueOf(langRec.get("script"));
            clauseText(TNC_MASTER, key, "texts." + lang + ".title", tv.get("title"), false, script, false);
            clauseText(TNC_MASTER, key, "texts." + lang + ".body", tv.get("body"), false, script, false);
        }
    }

    private static void flag(String type, String key, Map<String, Object> p, String field) {
        if (p.containsKey(field) && !(p.get(field) instanceof Boolean)) throw bad(type, key, field + " must be true or false");
    }

    // ------------------------------------------------------------------ helpers

    private static void text(String type, String key, Map<String, Object> p, String field, int max) {
        if (!(p.get(field) instanceof String s) || s.isBlank()) throw bad(type, key, field + " is required");
        if (s.length() > max) throw bad(type, key, field + " is longer than " + max + " characters");
        if (s.indexOf('<') >= 0 || s.indexOf('>') >= 0) throw bad(type, key, field + " may not contain < or >");
    }

    private static String clip(String s) {
        return s.length() > 60 ? s.substring(0, 57) + "..." : s;
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
