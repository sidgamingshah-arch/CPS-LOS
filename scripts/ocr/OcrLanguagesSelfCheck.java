import com.helix.common.lang.IndicGlossarySeeds;
import com.helix.common.lang.LanguageDetector;
import com.helix.common.lang.OcrLanguages;
import com.helix.common.lang.TranslationGlossary;
import com.helix.common.web.ApiException;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Stack-free checks (U2c), run by scripts/e2e_scanned_ocr.py (mode {@code ocr}) and scripts/e2e_indic_documents.py
 * (mode {@code glossary}) against the helix-common EMBEDDED in origination-service.jar, so they test what is deployed.
 *
 *   ocr       OcrLanguages: every validator refusal, hostile codes, the argument built from the closed table only,
 *             and every state of the pure decision (UNREADABLE, AMBIGUOUS for a jurisdiction and for two global
 *             records, NOT_GOVERNED, INVALID, GOVERNED) — two of which the API cannot reach.
 *   glossary  TranslationGlossary.defaults() is exactly the shipped five pairs; IndicGlossarySeeds holds the 16 Indic
 *             pairs, each inactive, illustrative and valid as the version a bank would activate.
 *
 * Prints "  PASS  ..." / "  FAIL  ..." lines and a final "N passed, M failed".
 */
public class OcrLanguagesSelfCheck {

    static int pass, fail;

    static void check(String name, boolean ok, Object detail) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name);
        } else {
            fail++;
            System.out.println("  FAIL  " + name + (detail == null ? "" : "  -- " + detail));
        }
    }

    static Map<String, Object> payload(Object languages) {
        Map<String, Object> p = new LinkedHashMap<>();
        if (languages != null) p.put("languages", languages);
        return p;
    }

    static Map<String, Object> with(Map<String, Object> p, String k, Object v) {
        Map<String, Object> c = new LinkedHashMap<>(p);
        c.put(k, v);
        return c;
    }

    static boolean throwsGlobal(String type, String jurisdiction) {
        try {
            OcrLanguages.requireGlobal(type, "DEFAULT", jurisdiction);
            return false;
        } catch (com.helix.common.web.ApiException e) {
            return true;
        }
    }

    static boolean refused(String key, Map<String, Object> p) {
        return !OcrLanguages.problems(key, p).isEmpty();
    }

    static boolean throws400(String type, String key, Map<String, Object> p) {
        try {
            OcrLanguages.validate(type, key, p);
            return false;
        } catch (ApiException e) {
            return true;
        }
    }

    public static void main(String[] args) {
        String mode = args.length == 0 ? "ocr" : args[0];
        if ("glossary".equals(mode)) glossary();
        else ocr();
        System.out.println(pass + " passed, " + fail + " failed");
        System.exit(fail == 0 ? 0 : 1);
    }

    // ------------------------------------------------------------------ glossary

    static void glossary() {
        System.out.println("-- TranslationGlossary.defaults() and IndicGlossarySeeds");
        Set<String> shipped = TranslationGlossary.defaults().keySet();
        check("defaults() holds exactly the shipped five pairs (hi-en, en-hi, mr-en, ar-en, en-ar)",
                shipped.equals(Set.of("hi-en", "en-hi", "mr-en", "ar-en", "en-ar")) && shipped.size() == 5, shipped);
        Map<String, Map<String, Object>> pairs = IndicGlossarySeeds.pairs();
        List<String> want = new ArrayList<>();
        for (String l : List.of("ta", "bn", "te", "gu", "kn", "ml", "pa", "or")) {
            want.add(l + "-en");
            want.add("en-" + l);
        }
        check("IndicGlossarySeeds.pairs() holds the 16 Indic pairs, to and from en", new ArrayList<>(pairs.keySet()).equals(want),
                pairs.keySet());
        for (String k : pairs.keySet()) {
            check("...no Indic pair " + k + " is in defaults()", !shipped.contains(k), null);
        }
        for (Map.Entry<String, Map<String, Object>> e : pairs.entrySet()) {
            Map<String, Object> p = e.getValue();
            check(e.getKey() + " ships active:false and illustrative:true",
                    Boolean.FALSE.equals(p.get("active")) && Boolean.TRUE.equals(p.get("illustrative")), p.get("active"));
            Map<String, Object> asActive = new LinkedHashMap<>(p);
            asActive.put("active", true);
            check(e.getKey() + " is valid as the version a bank would activate (active:true)",
                    TranslationGlossary.validate(e.getKey(), asActive) == null, TranslationGlossary.validate(e.getKey(), asActive));
            List<TranslationGlossary.Term> terms = TranslationGlossary.termsOf(p);
            check(e.getKey() + " carries 8 core terms", terms.size() == 8, terms.size());
            String src = String.valueOf(p.get("sourceLanguage"));
            String nativeLang = "en".equals(src) ? String.valueOf(p.get("targetLanguage")) : src;
            String sample = "en".equals(src) ? terms.get(0).target() : terms.get(0).source();
            check(e.getKey() + ": its " + LanguageDetector.nameOf(nativeLang) + " terms are detected as " + nativeLang,
                    nativeLang.equals(LanguageDetector.detect(String.join(" ", terms.stream()
                            .map(t -> "en".equals(src) ? t.target() : t.source()).toList())).language()), sample);
            check(e.getKey() + " notes a qualified translator's and the bank's credit policy review",
                    String.valueOf(p.get("note")).contains("qualified translator"), p.get("note"));
        }
        // the reverse pairs mirror each other
        for (String l : List.of("ta", "bn", "te", "gu", "kn", "ml", "pa", "or")) {
            List<TranslationGlossary.Term> fwd = TranslationGlossary.termsOf(pairs.get(l + "-en"));
            List<TranslationGlossary.Term> rev = TranslationGlossary.termsOf(pairs.get("en-" + l));
            boolean mirrored = fwd.size() == rev.size() && fwd.stream().allMatch(f -> rev.stream()
                    .anyMatch(r -> r.source().equals(f.target()) && r.target().equals(f.source())));
            check("en-" + l + " mirrors " + l + "-en", mirrored, null);
        }
    }

    // ------------------------------------------------------------------ OCR languages

    static void ocr() {
        System.out.println("-- the closed table");
        Map<String, String> t = OcrLanguages.table();
        check("the table has 15 codes, a subset of LanguageDetector.supported()",
                t.size() == 15 && LanguageDetector.supported().containsAll(t.keySet()), t.keySet());
        check("...every tesseract value is three lower-case letters", t.values().stream().allMatch(v -> v.matches("[a-z]{3}")), t);
        check("...en is eng, hi is hin, ta is tam, or is ori", "eng".equals(t.get("en")) && "hin".equals(t.get("hi"))
                && "tam".equals(t.get("ta")) && "ori".equals(t.get("or")), t);
        boolean immutable;
        try {
            t.put("xx", "xxx");
            immutable = false;
        } catch (UnsupportedOperationException e) {
            immutable = true;
        }
        check("...and it cannot be changed at run time", immutable, null);

        System.out.println("-- the validator");
        Map<String, Object> good = payload(List.of("en", "hi"));
        check("a valid record (en, hi) has no problems", OcrLanguages.problems("DEFAULT", good).isEmpty(),
                OcrLanguages.problems("DEFAULT", good));
        check("the shipped seed is valid", OcrLanguages.problems("DEFAULT", OcrLanguages.seed()).isEmpty(),
                OcrLanguages.problems("DEFAULT", OcrLanguages.seed()));
        check("the shipped seed is en only, active:false, illustrative:true",
                List.of("en").equals(OcrLanguages.seed().get("languages")) && Boolean.FALSE.equals(OcrLanguages.seed().get("active"))
                        && Boolean.TRUE.equals(OcrLanguages.seed().get("illustrative")), OcrLanguages.seed());
        check("the key is exact: 'DEFAULT ' and 'default' are refused (each would be a second version line)",
                refused("DEFAULT ", good) && refused(" DEFAULT", good) && refused("default", good), null);
        check("requireGlobal: 400 for a jurisdiction, nothing for a global record or another type",
                throwsGlobal("OCR_LANGUAGES", "IN-RBI") && !throwsGlobal("OCR_LANGUAGES", null)
                        && !throwsGlobal("OCR_LANGUAGES", " ") && !throwsGlobal("CBS_ENDPOINT", "IN-RBI"), null);
        check("validate() is a no-op for another master type", !throws400("TRANSLATION_GLOSSARY", "x", payload("junk")), null);
        check("validate() answers 400 for a bad OCR_LANGUAGES record", throws400("OCR_LANGUAGES", "DEFAULT", payload(null)), null);
        check("validate() passes a good one", !throws400("OCR_LANGUAGES", "DEFAULT", good), null);
        Map<String, Map<String, Object>> bad = new LinkedHashMap<>();
        bad.put("languages absent", payload(null));
        bad.put("languages not a list", payload("en"));
        bad.put("languages a list of numbers", payload(List.of(1, 2)));
        bad.put("zero codes", payload(List.of()));
        bad.put("six codes", payload(List.of("en", "hi", "mr", "ta", "te", "kn")));
        bad.put("a duplicate code", payload(List.of("en", "en")));
        bad.put("an untabled code (de)", payload(List.of("de")));
        bad.put("an upper-case code (EN)", payload(List.of("EN")));
        bad.put("a tesseract code instead of ISO (eng)", payload(List.of("eng")));
        bad.put("hostile code eng;rm", payload(List.of("eng;rm")));
        bad.put("hostile code ../x", payload(List.of("../x")));
        bad.put("hostile code -l", payload(List.of("-l")));
        bad.put("hostile code 'en hin'", payload(List.of("en hin")));
        bad.put("an unknown payload key", with(good, "cmd", "tesseract"));
        bad.put("active not a boolean", with(good, "active", "true"));
        bad.put("illustrative not a boolean", with(good, "illustrative", 1));
        bad.put("a label with markup", with(good, "label", "<b>OCR</b>"));
        bad.put("a note with braces", with(good, "note", "{{x}}"));
        bad.put("a note over 200 characters", with(good, "note", "x".repeat(201)));
        bad.put("a label that is not text", with(good, "label", List.of("x")));
        bad.put("an INACTIVE payload with a bad code (inactive payloads are validated too)",
                with(payload(List.of("xx")), "active", false));
        for (Map.Entry<String, Map<String, Object>> e : bad.entrySet()) {
            check("refused: " + e.getKey(), refused("DEFAULT", e.getValue()), e.getValue());
        }
        check("refused: a record key other than DEFAULT", refused("IN-RBI", good), null);
        check("refused: no record key", refused(null, good), null);
        check("refused: no payload", refused("DEFAULT", null), null);
        check("five codes is the most allowed", !refused("DEFAULT", payload(List.of("en", "hi", "mr", "ta", "te"))), null);
        check("a 200-character note is allowed", !refused("DEFAULT", with(good, "note", "x".repeat(200))), null);

        System.out.println("-- the pure decision");
        OcrLanguages.Decision d = OcrLanguages.decide(false, "config-service is unreachable", List.of());
        check("UNREADABLE when the strict read failed", d.state() == OcrLanguages.State.UNREADABLE, d);
        check("...runs no OCR, passes no argument, and names the read's reason",
                !d.runsOcr() && d.args().isEmpty() && d.reason().contains("config-service is unreachable"), d);
        OcrLanguages.Decision dj = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", "IN-RBI", good, 2)));
        check("AMBIGUOUS for an active record carrying a jurisdiction", dj.state() == OcrLanguages.State.AMBIGUOUS
                && !dj.runsOcr() && dj.reason().contains("IN-RBI"), dj);
        OcrLanguages.Decision dji = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", "IN-RBI", with(good, "active", false), 2)));
        check("...whatever its active flag (an active:false jurisdiction record is still AMBIGUOUS)",
                dji.state() == OcrLanguages.State.AMBIGUOUS && !dji.runsOcr(), dji);
        OcrLanguages.Decision dj2 = OcrLanguages.decide(true, null, List.of(new OcrLanguages.Rec("DEFAULT", null, good, 1),
                new OcrLanguages.Rec("DEFAULT", "AE-CBUAE", good, 1)));
        check("...and beside a global record", dj2.state() == OcrLanguages.State.AMBIGUOUS && !dj2.runsOcr(), dj2);
        OcrLanguages.Decision d2 = OcrLanguages.decide(true, null, List.of(new OcrLanguages.Rec("DEFAULT", null, good, 1),
                new OcrLanguages.Rec("OTHER", null, good, 1)));
        check("AMBIGUOUS for two global records", d2.state() == OcrLanguages.State.AMBIGUOUS && !d2.runsOcr(), d2);
        OcrLanguages.Decision dn = OcrLanguages.decide(true, null, List.of());
        check("NOT_GOVERNED with no active record: runs OCR with no argument", dn.state() == OcrLanguages.State.NOT_GOVERNED
                && dn.runsOcr() && dn.args().isEmpty() && dn.provenance() == null, dn);
        OcrLanguages.Decision df = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", null, OcrLanguages.seed(), 1)));
        check("NOT_GOVERNED for the shipped seed (active:false): no argument", df.state() == OcrLanguages.State.NOT_GOVERNED
                && df.runsOcr() && df.args().isEmpty() && df.provenance() == null, df);
        OcrLanguages.Decision dbad = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", null, payload(List.of("eng;rm")), 4)));
        check("INVALID for a stored record the gate would refuse: no OCR, the problem named",
                dbad.state() == OcrLanguages.State.INVALID && !dbad.runsOcr() && dbad.args().isEmpty()
                        && dbad.reason().contains("not valid"), dbad);
        OcrLanguages.Decision dstr = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", null, with(good, "active", "false"), 4)));
        check("INVALID (not NOT_GOVERNED) for active given as the text \"false\"",
                dstr.state() == OcrLanguages.State.INVALID && !dstr.runsOcr(), dstr);
        OcrLanguages.Decision dkey = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("OTHER", null, good, 4)));
        check("INVALID for a single record under another key", dkey.state() == OcrLanguages.State.INVALID, dkey);
        OcrLanguages.Decision dg = OcrLanguages.decide(true, null, List.of(new OcrLanguages.Rec("DEFAULT", null, good, 3)));
        check("GOVERNED (en, hi): args are exactly [-l, eng+hin]", dg.state() == OcrLanguages.State.GOVERNED
                && dg.runsOcr() && List.of("-l", "eng+hin").equals(dg.args()), dg);
        check("...provenance eng+hin@v3", "eng+hin@v3".equals(dg.provenance()), dg.provenance());
        OcrLanguages.Decision dt = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", null, payload(List.of("ta")), 5)));
        check("GOVERNED (ta): [-l, tam]", List.of("-l", "tam").equals(dt.args()), dt);
        OcrLanguages.Decision dord = OcrLanguages.decide(true, null,
                List.of(new OcrLanguages.Rec("DEFAULT", null, payload(List.of("hi", "en", "mr")), 6)));
        check("GOVERNED keeps the record's order (hi, en, mr -> hin+eng+mar)", List.of("-l", "hin+eng+mar").equals(dord.args()), dord);
        Set<String> values = Set.copyOf(t.values());
        boolean onlyTable = true;
        for (List<String> codes : List.of(List.of("en"), List.of("or", "ur"), List.of("fr", "ar", "ne", "pa", "gu"))) {
            OcrLanguages.Decision x = OcrLanguages.decide(true, null, List.of(new OcrLanguages.Rec("DEFAULT", null, payload(codes), 1)));
            for (String part : x.argument().split("\\+")) onlyTable &= values.contains(part);
            onlyTable &= x.args().size() == 2 && "-l".equals(x.args().get(0));
        }
        check("every GOVERNED argument is built from the table's values only", onlyTable, null);
    }
}
