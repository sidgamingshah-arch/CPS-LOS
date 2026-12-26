package com.helix.common.lang;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * U2c: the governed tesseract language list, the {@code OCR_LANGUAGES} master (one GLOBAL record,
 * {@code OCR_LANGUAGES/DEFAULT}, maker-checker like every master).
 *
 * <p>Payload: {@code {languages: [ISO 639-1 code, …], label?, illustrative?, active?, note?}} — one to five codes, each
 * from ONE closed table ({@link #table()}) that maps the ISO code to tesseract's own language code. The argument passed
 * to tesseract ({@code -l eng+hin}) is built from the TABLE's values only, never from the payload's text, so no
 * payload can put anything else on the command line.</p>
 *
 * <p>Three readers share this class: config-service's payload gate ({@link #validate}, at submit, bulk and approval),
 * its seeder ({@link #seed()}, validated first) and origination's reader, which hands the strict read's outcome to the
 * pure {@link #decide} function. A record that cannot be trusted — the read failed, a record carries a jurisdiction or
 * more than one is in force, or the payload is invalid — runs NO OCR and says why; it never falls back to an unstated
 * language. With no ACTIVE record, or one marked {@code active:false}, the tesseract command is exactly what it was
 * before this master existed.</p>
 */
public final class OcrLanguages {

    public static final String MASTER_TYPE = "OCR_LANGUAGES";
    public static final String RECORD_KEY = "DEFAULT";
    public static final int MAX_CODES = 5;
    public static final int MAX_TEXT = 200;

    /** ISO 639-1 → tesseract code. Closed; a subset of {@link LanguageDetector#supported()}. */
    private static final Map<String, String> TABLE;

    static {
        Map<String, String> t = new LinkedHashMap<>();
        t.put("en", "eng");
        t.put("hi", "hin");
        t.put("mr", "mar");
        t.put("ne", "nep");
        t.put("bn", "ben");
        t.put("pa", "pan");
        t.put("gu", "guj");
        t.put("or", "ori");
        t.put("ta", "tam");
        t.put("te", "tel");
        t.put("kn", "kan");
        t.put("ml", "mal");
        t.put("ar", "ara");
        t.put("ur", "urd");
        t.put("fr", "fra");
        TABLE = Collections.unmodifiableMap(t);
    }

    private static final Set<String> TOP = Set.of("languages", "label", "illustrative", "active", "note");
    private static final Pattern MARKUP = Pattern.compile("[<>{}]");
    private static final Pattern TESSERACT_CODE = Pattern.compile("[a-z]{3}");

    private OcrLanguages() {
    }

    /** The closed code table (ISO 639-1 → tesseract), in a fixed order. */
    public static Map<String, String> table() {
        return TABLE;
    }

    // ------------------------------------------------------------------ the payload gate

    /**
     * 400 for an OCR_LANGUAGES record carrying a jurisdiction: one list serves every jurisdiction. Called by
     * config-service's {@code MasterDataService} at submit (the bulk path included, which submits each row) and at
     * approval, beside {@code CbsEndpointPolicy.requireGlobal} (U2c review fix U2C-1), so no deployment can hold such a
     * record. The reader still refuses one as AMBIGUOUS (a record written before the guard, or past the engine).
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !MASTER_TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(MASTER_TYPE + " '" + recordKey + "': the OCR language list is the same in every "
                + "jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would open a second line "
                + "beside the global one — submit it with no jurisdiction.");
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !MASTER_TYPE.equalsIgnoreCase(masterType.strip())) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(MASTER_TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /** The plain-language problems with a record (empty = usable). An inactive payload is checked too. */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey)) { // exact: "DEFAULT " would be a second version line
            out.add("the record key must be " + RECORD_KEY + " (one OCR language list for every jurisdiction)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : new java.util.TreeSet<>(payload.keySet())) {
            if (!TOP.contains(k)) out.add("'" + k + "' is not an OCR_LANGUAGES field (allowed: " + HumanText.sorted(TOP) + ")");
        }
        Object langs = payload.get("languages");
        if (!(langs instanceof List<?> list)) {
            out.add("languages is required, as a list of ISO 639-1 codes");
        } else if (list.isEmpty() || list.size() > MAX_CODES) {
            out.add("languages must list between 1 and " + MAX_CODES + " codes (it lists " + list.size() + ")");
        } else {
            Set<String> seen = new HashSet<>();
            int i = 0;
            for (Object o : list) {
                i++;
                if (!(o instanceof String s)) {
                    out.add("language " + i + " is not text");
                    continue;
                }
                if (!TABLE.containsKey(s)) {
                    out.add("language " + i + " is not one of the supported codes (" + String.join(", ", TABLE.keySet()) + ")");
                    continue;
                }
                if (!seen.add(s)) out.add("the language '" + s + "' is listed twice");
            }
        }
        for (String b : List.of("active", "illustrative")) {
            if (payload.get(b) != null && !(payload.get(b) instanceof Boolean)) out.add(b + " must be true or false");
        }
        for (String s : List.of("label", "note")) {
            Object v = payload.get(s);
            if (v == null) continue;
            if (!(v instanceof String str)) {
                out.add(s + " must be text");
            } else if (str.length() > MAX_TEXT) {
                out.add(s + " is longer than " + MAX_TEXT + " characters");
            } else if (MARKUP.matcher(str).find()) {
                out.add(s + " carries markup characters");
            }
        }
        return out;
    }

    /** The shipped seed: English only, INACTIVE, illustrative. */
    public static Map<String, Object> seed() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("languages", new ArrayList<>(List.of("en")));
        p.put("label", "OCR languages passed to tesseract");
        p.put("illustrative", true);
        p.put("active", false);
        p.put("note", "Illustrative seed, shipped inactive: while inactive the tesseract command passes no language. "
                + "The deployment must hold each listed language's traineddata.");
        return p;
    }

    // ------------------------------------------------------------------ the decision

    /** What a reader does with the record. Decided in this order. */
    public enum State {
        /** The strict read of config-service failed: no OCR. */
        UNREADABLE,
        /** An ACTIVE record carries a jurisdiction, or more than one global record is in force: no OCR. */
        AMBIGUOUS,
        /** No ACTIVE record, or one marked {@code active:false}: the command is exactly today's (no {@code -l}). */
        NOT_GOVERNED,
        /** The one record fails {@link #problems}: no OCR. */
        INVALID,
        /** The one record is valid: {@code -l} built from the table. */
        GOVERNED
    }

    /** One ACTIVE-status record as the strict read returned it. */
    public record Rec(String recordKey, String jurisdiction, Map<String, Object> payload, Integer version) {
    }

    /**
     * The decision. {@code args} is empty unless GOVERNED ({@code ["-l", "eng+hin"]}); {@code argument} is the joined
     * tesseract codes; {@code reason} says why OCR does not run (or, for the other two states, what was decided).
     */
    public record Decision(State state, List<String> codes, String argument, List<String> args, Integer version,
                           String reason) {

        /** True when tesseract may run (NOT_GOVERNED: as before; GOVERNED: with {@code -l}). */
        public boolean runsOcr() {
            return state == State.NOT_GOVERNED || state == State.GOVERNED;
        }

        /** {@code eng+hin@v<version>} when GOVERNED, else null. */
        public String provenance() {
            return state == State.GOVERNED ? argument + "@v" + (version == null ? "?" : version) : null;
        }

        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("state", state.name());
            m.put("codes", codes);
            m.put("argument", argument);
            m.put("version", version);
            m.put("reason", reason);
            return m;
        }
    }

    /**
     * The pure decision over the strict read's outcome. No I/O: every state, including the two the API cannot reach
     * (an INVALID stored payload, two global records), is decidable here.
     *
     * @param readOk     whether the strict read of the type's ACTIVE records succeeded
     * @param readReason the read's failure, for a person
     * @param records    every ACTIVE-status record of the type (any key, any jurisdiction)
     */
    public static Decision decide(boolean readOk, String readReason, List<Rec> records) {
        if (!readOk) {
            return refused(State.UNREADABLE, null, "OCR did not run: the governed OCR language list could not be read ("
                    + (readReason == null || readReason.isBlank() ? "no reason given" : readReason) + ")");
        }
        List<Rec> recs = records == null ? List.of() : records;
        for (Rec r : recs) {
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) {
                return refused(State.AMBIGUOUS, r.version(), "OCR did not run: the OCR language list must be one global "
                        + "record, and an active " + MASTER_TYPE + " record is scoped to jurisdiction "
                        + r.jurisdiction().strip());
            }
        }
        if (recs.size() > 1) {
            return refused(State.AMBIGUOUS, null, "OCR did not run: " + recs.size() + " active " + MASTER_TYPE
                    + " records are in force, and only one global record may be");
        }
        if (recs.isEmpty()) {
            return new Decision(State.NOT_GOVERNED, List.of(), null, List.of(), null,
                    "No active OCR language list: tesseract runs with its own default language");
        }
        Rec r = recs.get(0);
        Map<String, Object> p = r.payload() == null ? Map.of() : r.payload();
        if (Boolean.FALSE.equals(p.get("active"))) {
            return new Decision(State.NOT_GOVERNED, List.of(), null, List.of(), r.version(),
                    "The OCR language list is switched off (active false): tesseract runs with its own default language");
        }
        List<String> problems = problems(r.recordKey(), p);
        if (!problems.isEmpty()) {
            return refused(State.INVALID, r.version(), "OCR did not run: the OCR language list is not valid ("
                    + HumanText.list(problems) + ")");
        }
        List<String> codes = new ArrayList<>();
        List<String> tess = new ArrayList<>();
        for (Object o : (List<?>) p.get("languages")) {
            String code = ((String) o).toLowerCase(Locale.ROOT);
            String t = TABLE.get(code);
            // re-validated: only a table value of three lower-case letters ever reaches the command line
            if (t == null || !TESSERACT_CODE.matcher(t).matches()) {
                return refused(State.INVALID, r.version(), "OCR did not run: the OCR language list names an unsupported code");
            }
            codes.add(code);
            tess.add(t);
        }
        String arg = String.join("+", tess);
        return new Decision(State.GOVERNED, List.copyOf(codes), arg, List.of("-l", arg), r.version(),
                "Tesseract reads " + String.join(", ", codes.stream().map(LanguageDetector::nameOf).toList())
                        + " (" + arg + ") under the governed OCR language list");
    }

    private static Decision refused(State s, Integer version, String reason) {
        return new Decision(s, List.of(), null, List.of(), version, reason);
    }
}
