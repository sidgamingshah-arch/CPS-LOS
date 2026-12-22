package com.helix.config.service;

import com.helix.common.lang.LanguageDetector;
import com.helix.common.notify.LifecycleNoticeService;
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
 * Theme O (BDB week 3, lane c): the payload gate for the languages the UI and customer notices are offered in. Refused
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
 *       its translation. The language must be an ACTIVE, non-default {@code LANGUAGE}; at most
 *       {@value #MAX_ENTRIES} entries; no key or text over {@value #MAX_TEXT} characters; no {@code <}, {@code >} or
 *       {@code {{} in a text; each text in the language's script unless it equals its key (an acronym kept as is);
 *       and one source text translated by two ACTIVE records of one language is refused (the NOMENCLATURE rule).
 *       A retirement ({@code active: false}) may name a RETIRED language, so a translation never outlives its
 *       language unremovable; its text is still checked against that language's script.</li>
 *   <li>an {@code EMAIL_TEMPLATE} keyed {@code <EVENT>_APPLICANT_<LANG>}: the language a non-default {@code LANGUAGE},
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
            throw bad(LANGUAGE, key, defaults.isEmpty()
                    ? "exactly one active default language must remain; this change would leave none"
                    : "exactly one active default language must remain; this change would make "
                    + String.join(" and ", defaults) + " both the default");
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
        if (Boolean.TRUE.equals(langRec.get("default"))) {
            throw bad(UI_TRANSLATION, key, "'" + lang + "' is the default language: its text is the shipped text, so"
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
        if (Boolean.TRUE.equals(langRec.get("default"))) {
            throw bad(EMAIL_TEMPLATE, key, "'" + lang + "' is the default language: its customer template is the"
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
