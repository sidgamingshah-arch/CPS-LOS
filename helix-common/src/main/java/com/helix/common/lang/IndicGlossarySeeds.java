package com.helix.common.lang;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U2c: the Indic {@code TRANSLATION_GLOSSARY} pairs the shipped glossary lacks — Tamil, Bengali, Telugu, Gujarati,
 * Kannada, Malayalam, Punjabi and Odia, each to and from English (16 records). They are seeded by config-service
 * ABSENT-ONLY and INACTIVE ({@code active:false}), ILLUSTRATIVE, and carry a note that a qualified translator and the
 * bank's credit policy review them before use. A bank activates a pair as a maker-checker version with
 * {@code active:true}.
 *
 * <p>Deliberately NOT part of {@link TranslationGlossary#defaults()}: origination falls back to those defaults on a
 * config-service outage without reading {@code active}, so a pair placed there would go live on every outage. Nothing
 * here is read by a translation path; only the seeder reads it.</p>
 */
public final class IndicGlossarySeeds {

    private IndicGlossarySeeds() {
    }

    /** The languages these pairs cover, in a fixed order. */
    public static final List<String> LANGUAGES = List.of("ta", "bn", "te", "gu", "kn", "ml", "pa", "or");

    /** The English side of every pair, in the order each language's row lists its rendering. */
    private static final String[] ENGLISH = {"term loan", "working capital", "loan", "borrower", "collateral",
            "guarantee", "interest rate", "balance sheet"};

    /** One row per language: its renderings of {@link #ENGLISH}, in the same order. Illustrative. */
    private static final Map<String, String[]> NATIVE = new LinkedHashMap<>();

    static {
        NATIVE.put("ta", new String[]{"கால கடன்", "நடைமுறை மூலதனம்", "கடன்", "கடன் வாங்குபவர்", "பிணைய சொத்து",
                "உத்தரவாதம்", "வட்டி விகிதம்", "இருப்புநிலைக் குறிப்பு"});
        NATIVE.put("bn", new String[]{"মেয়াদি ঋণ", "চলতি মূলধন", "ঋণ", "ঋণগ্রহীতা", "জামানত", "গ্যারান্টি",
                "সুদের হার", "উদ্বৃত্তপত্র"});
        NATIVE.put("te", new String[]{"కాలపరిమితి రుణం", "నిర్వహణ మూలధనం", "రుణం", "రుణగ్రహీత", "పూచీకత్తు", "హామీ",
                "వడ్డీ రేటు", "ఆస్తి అప్పుల పట్టీ"});
        NATIVE.put("gu", new String[]{"મુદતી લોન", "કાર્યકારી મૂડી", "લોન", "ઉધાર લેનાર", "જામીનગીરી", "ગેરંટી",
                "વ્યાજ દર", "સરવૈયું"});
        NATIVE.put("kn", new String[]{"ಅವಧಿ ಸಾಲ", "ದುಡಿಯುವ ಬಂಡವಾಳ", "ಸಾಲ", "ಸಾಲಗಾರ", "ಮೇಲಾಧಾರ", "ಖಾತರಿ",
                "ಬಡ್ಡಿ ದರ", "ಆಯವ್ಯಯ ಪಟ್ಟಿ"});
        NATIVE.put("ml", new String[]{"കാലാവധി വായ്പ", "പ്രവർത്തന മൂലധനം", "വായ്പ", "വായ്പക്കാരൻ", "ഈട്",
                "ഗ്യാരണ്ടി", "പലിശ നിരക്ക്", "ബാലൻസ് ഷീറ്റ്"});
        NATIVE.put("pa", new String[]{"ਮਿਆਦੀ ਕਰਜ਼ਾ", "ਕਾਰਜਸ਼ੀਲ ਪੂੰਜੀ", "ਕਰਜ਼ਾ", "ਕਰਜ਼ਦਾਰ", "ਜਮਾਨਤ", "ਗਰੰਟੀ",
                "ਵਿਆਜ ਦਰ", "ਬੈਲੇਂਸ ਸ਼ੀਟ"});
        NATIVE.put("or", new String[]{"ମିଆଦି ଋଣ", "କାର୍ଯ୍ୟକାରୀ ପୁଞ୍ଜି", "ଋଣ", "ଋଣଗ୍ରହୀତା", "ବନ୍ଧକ", "ଗ୍ୟାରେଣ୍ଟି",
                "ସୁଧ ହାର", "ସନ୍ତୁଳନ ପତ୍ର"});
    }

    /**
     * The 16 pair payloads keyed {@code <source>-<target>} ({@code ta-en}, {@code en-ta}, … {@code or-en},
     * {@code en-or}), each {@code active:false} and {@code illustrative:true}. A fresh copy each call.
     */
    public static Map<String, Map<String, Object>> pairs() {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (String lang : LANGUAGES) {
            String[] row = NATIVE.get(lang);
            out.put(TranslationGlossary.key(lang, "en"), pair(lang, "en", row, false));
            out.put(TranslationGlossary.key("en", lang), pair("en", lang, row, true));
        }
        return out;
    }

    private static Map<String, Object> pair(String src, String tgt, String[] nativeRow, boolean fromEnglish) {
        List<Object> terms = new ArrayList<>();
        for (int i = 0; i < ENGLISH.length; i++) {
            Map<String, Object> t = new LinkedHashMap<>();
            t.put("source", fromEnglish ? ENGLISH[i] : nativeRow[i]);
            t.put("target", fromEnglish ? nativeRow[i] : ENGLISH[i]);
            terms.add(t);
        }
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("sourceLanguage", src);
        p.put("targetLanguage", tgt);
        p.put("label", LanguageDetector.nameOf(src) + " → " + LanguageDetector.nameOf(tgt) + " financial terms");
        p.put("terms", terms);
        p.put("illustrative", true);
        p.put("active", false);
        p.put("note", "Illustrative seed, shipped inactive: to be reviewed by a qualified translator and the bank's "
                + "credit policy before a maker-checker version activates it");
        return p;
    }
}
