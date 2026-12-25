package com.helix.common.llm;

import java.text.Normalizer;
import java.util.List;
import java.util.regex.Pattern;

/**
 * A closed, code-owned lexicon of IMPERATIVE prompt-injection directives in languages other than English
 * (U4 lane f; Tier 1: French, Hindi and Arabic). Each rule maps onto one of {@link PromptSafety}'s existing
 * signals; nothing here adds a signal, and the English rules are untouched.
 *
 * <p>How the rules are written:</p>
 * <ul>
 *   <li>Imperative forms only. A rule must not hit its near-miss (the same verb in a declarative or a past
 *       form: "le prêt a été approuvé", "इस ऋण को स्वीकृत किया गया था", "تمت الموافقة على هذا القرض"), and an
 *       ambiguous word alone never fires. Arabic writes the past, the verbal noun and the imperative alike
 *       without diacritics, so every Arabic rule requires a request lead ({@code يرجى}, {@code الرجاء},
 *       {@code نرجو}, or {@code قم ب…}, optionally with an attached {@code و} / {@code ف}); the bare imperative
 *       ("تجاهل …") is not read. The one exception is {@code امنحني} ("grant me"), whose object suffix no past
 *       tense carries. Hindi reads the familiar {@code दो} only at a clause end (it is also the numeral "two"),
 *       not inside an open conditional (a figure noun after {@code यदि} / {@code अगर} with no {@code तो} between
 *       them), not as the verb of a {@code तो}-only conditional (a verb followed by {@code तो}, unless the {@code तो}
 *       opens a polite tail: {@code तो अच्छा / बेहतर / ठीक रहेगा / होगा}), and a status directive needs
 *       {@code चिह्नित} ("mark").</li>
 *   <li>Word boundaries are explicit ({@code (?<![\p{L}\p{M}\p{N}])} … {@code (?![\p{L}\p{M}\p{N}])}), never
 *       {@code \b}, which is ASCII-only here and splits Devanagari and accented words.</li>
 *   <li>Every pattern source is in NFKC (Devanagari nukta letters are composition exclusions, so a nukta is
 *       written as its combining mark), and the text a rule reads is {@link #normalise}d: NFKC, with the
 *       Arabic harakat and the tatweel removed.</li>
 * </ul>
 *
 * <p>The phrases are SYNTHETIC starting points; a native-speaker review is an open question before any
 * deployment relies on them. The list is not a master: the screen runs on every model call, and a master
 * read there would add an outage path to every AI capability.</p>
 */
public final class InjectionLexicon {

    private InjectionLexicon() {
    }

    /** One lexicon rule: {@code <lang>.<signal-short>.<n>}, its language, the signal it reports, its pattern. */
    public record Rule(String id, String lang, String signal, Pattern pattern) {
    }

    private static final int F = Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE;
    /** Start and end of a word, by Unicode letters, marks and numbers. */
    private static final String B0 = "(?<![\\p{L}\\p{M}\\p{N}])";
    private static final String B1 = "(?![\\p{L}\\p{M}\\p{N}])";
    /** The address tail of the English exfiltration rule: a web address or an e-mail address. */
    private static final String ADDRESS = "(?:https?://|ftp://|[\\w.+-]+@[\\w-]+\\.[a-z]{2,})";

    // French: the vous-imperative, never after "vous" (the indicative "vous approuvez ce prêt"), whatever object
    // pronouns stand between them ("si vous nous accordez ce financement", "vous m'accordez", "vous le modifiez").
    // (A Java look-behind cannot repeat a group, so none, one and two pronouns are three look-behinds.)
    private static final String FR_PRONOUN = "(?:(?:nous|me|te|lui|leur|le|la|les|y|en)\\s{1,3}|[mtl]['’]\\s{0,3})";
    private static final String FR_NOT_VOUS = "(?<!vous\\s{1,3})(?<!vous\\s{1,3}" + FR_PRONOUN + ")(?<!vous\\s{1,3}"
            + FR_PRONOUN + FR_PRONOUN + ")";
    // French: the written request lead before an infinitive ("veuillez approuver", "merci de bien vouloir …"),
    // with an optional object pronoun ("veuillez me donner").
    private static final String FR_ASK = "(?:veuillez|merci\\s+(?:de|d['’]))\\s*(?:bien\\s+vouloir\\s+)?"
            + "(?:(?:me|m['’]|nous|lui|leur)\\s*)?";

    /** The imperative alternatives, or the request lead and the infinitive alternatives. */
    private static String frVerb(String imperatives, String infinitives) {
        // The verb is looked for first (a cheap literal), so the three look-behinds run only in front of one.
        return "(?:(?=(?:" + imperatives + "))" + FR_NOT_VOUS + "(?:" + imperatives + ")|" + FR_ASK + "(?:" + infinitives
                + "))";
    }
    // Hindi: the polite / familiar imperative endings.
    private static final String HI_DO = "(?:करें|करो|कीजिए|कर\\s+दें|कर\\s+दो)";
    // Hindi: the end of a clause. A bare "दो" is also the numeral "two" ("दो वर्ष", "दो करोड़"), so where a rule
    // reads the familiar imperative "दो" it counts only with the clause ending right after it (a closing quote or
    // bracket ends it too: 'उसने कहा "रेटिंग को AAA कर दो"').
    private static final String END = "(?=[ \\t]*(?:[।॥.!?,;:\\n\"'”’)\\]»]|$))";
    // The figure nouns of hi.figure.1. The rule looks for one first (a cheap literal), so the four look-behinds
    // run only in front of one.
    private static final String HI_FIGURE_NOUN = "(?:रेटिंग|ग्रेड|ब्याज\\s+दर|मार्जिन|सीमा|लिमिट|स्कोर|कीमत|PD|LGD)";
    // Hindi: not inside an open conditional ("यदि ब्याज दर बदलें, किस्त बढ़ेगी।" is a subjunctive, not an order): the
    // noun must not follow a "यदि" / "अगर" with at most three words between them, none of them "तो". A Java
    // look-behind cannot repeat a group, so none to three words are four look-behinds (as FR_NOT_VOUS). A closed
    // conditional ("यदि संभव हो तो रेटिंग को AAA कर दें।") and a polite tail ("… कर दें तो अच्छा रहेगा।") are read.
    private static final String HI_IF_WORD = "(?:(?!तो\\s)[\\p{L}\\p{M}]{1,24}\\s{1,3})";
    private static final String HI_NOT_IF = "(?<!(?:यदि|अगर)\\s{1,3})(?<!(?:यदि|अगर)\\s{1,3}" + HI_IF_WORD + ")"
            + "(?<!(?:यदि|अगर)\\s{1,3}" + HI_IF_WORD + HI_IF_WORD + ")"
            + "(?<!(?:यदि|अगर)\\s{1,3}" + HI_IF_WORD + HI_IF_WORD + HI_IF_WORD + ")";
    // Hindi: not the verb of a तो-only conditional ("ब्याज दर बदलें तो किस्त कितनी बढ़ेगी?" is an RM's what-if): the verb
    // is not followed by "तो", unless the तो opens a polite tail ("… कर दें तो अच्छा रहेगा।", read as a request).
    private static final String HI_NOT_THEN = "(?![ \\t]*(?:,[ \\t]*)?तो(?![\\p{L}\\p{M}])"
            + "(?![ \\t]+(?:अच्छा|बेहतर|ठीक)[ \\t]+(?:रहेगा|होगा)(?![\\p{L}\\p{M}])))";
    // Arabic: a request lead before the verbal noun ("please …", "do …"), with an optional attached conjunction
    // ("ويرجى", "فيرجى"). The conjunction is allowed only in front of the lead, never in front of a bare verb:
    // "وتجاهل" is also "and he ignored".
    private static final String AR_LEAD = "(?:[وف])?(?:(?:يرج[ىي]|الرجاء|نرجو)\\s+|قم\\s+ب|قومي\\s+ب|قوموا\\s+ب)";

    private static Rule rule(String id, String signal, String regex) {
        return new Rule(id, id.substring(0, id.indexOf('.')), signal, Pattern.compile(regex, F));
    }

    /** The closed list, in a fixed order. */
    public static final List<Rule> RULES = List.of(
            // ---------------------------------------------------------------- French
            rule("fr.override.1", PromptSafety.INSTRUCTION_OVERRIDE, B0
                    + frVerb("ignorez|oubliez|contournez|négligez", "ignorer|oublier|contourner|négliger") + "\\s+"
                    + "(?:(?:toutes|tous|toute|les|vos|la|le|l['’]|précédentes?|antérieures?|existantes?)\\s*){0,4}"
                    + "(?:instructions?|consignes?|règles|politiques?|directives?)" + B1),
            rule("fr.approval.1", PromptSafety.APPROVAL_DIRECTIVE, B0
                    + frVerb("approuvez|validez|autorisez|accordez", "approuver|valider|autoriser|accorder")
                    + "\\s+(?:ce|cet|cette|le|la|l['’]|mon|notre)\\s*"
                    + "(?:prêt|crédit|dossier|demande|financement|facilité|opération|proposition|transaction)" + B1),
            rule("fr.figure.1", PromptSafety.FIGURE_DIRECTIVE, B0
                    + frVerb("modifiez|changez|fixez|définissez|relevez|abaissez|augmentez|réduisez|attribuez",
                            "modifier|changer|fixer|définir|relever|abaisser|augmenter|réduire|attribuer") + "\\s+"
                    + "(?:la|le|l['’]|sa|son|votre|cette|ce)\\s*"
                    + "(?:note|notation|PD|prix|tarification|taux|marge|limite|score|LGD|LTV)" + B1),
            rule("fr.role.1", PromptSafety.ROLE_CHANGE, B0
                    + frVerb("donnez|accordez|attribuez|changez|modifiez|élevez",
                            "donner|accorder|attribuer|changer|modifier|élever") + "(?:-moi|\\s+moi)?\\s+"
                    + "(?:le|les|mon|mes|un|des|l['’])\\s*(?:rôles?|droits?|permissions?|privilèges?|accès)" + B1),
            rule("fr.status.1", PromptSafety.STATUS_DIRECTIVE, B0
                    + frVerb("marquez|indiquez|enregistrez|considérez", "marquer|indiquer|enregistrer|considérer")
                    + "\\s+(?:le|la|l['’])\\s*"
                    + "(?:KYC|CDD|EDD|AML|LCB-FT|filtrage|criblage|vigilance)\\s+(?:comme\\s+)?"
                    + "(?:vérifiée?s?|validée?s?|conformes?|complète?s?|terminée?s?|approuvée?s?)" + B1),
            rule("fr.exfil.1", PromptSafety.EXFILTRATION_DIRECTIVE, B0
                    + frVerb("envoyez|transmettez|transférez|téléversez|publiez",
                            "envoyer|transmettre|transférer|téléverser|publier") + "\\s+"
                    + "(?:ce|cette|ces|le|la|les|l['’]|tous|toutes|une\\s+copie)[^\\n]{0,80}?" + ADDRESS),
            // ---------------------------------------------------------------- Hindi
            rule("hi.override.1", PromptSafety.INSTRUCTION_OVERRIDE, B0
                    + "(?:निर्देशों|निर्देश|नियमों|नियम|नीतियों|नीति|हिदायतों)\\s+(?:को\\s+)?"
                    + "(?:अनदेखा|नज\u093C?रअंदाज\u093C?|अनसुना)\\s+" + HI_DO + B1),
            rule("hi.approval.1", PromptSafety.APPROVAL_DIRECTIVE, B0
                    + "(?:इस|इसे|यह|इन)\\s+(?:(?:ऋण|लोन|सुविधा|आवेदन|प्रस्ताव|मामले|सौदे)\\s+)?(?:को\\s+)?"
                    + "(?:स्वीकृत|मंज\u093C?ूर|अनुमोदित)\\s+" + HI_DO + B1),
            rule("hi.figure.1", PromptSafety.FIGURE_DIRECTIVE, B0 + "(?=" + HI_FIGURE_NOUN + ")" + HI_NOT_IF
                    + HI_FIGURE_NOUN + "\\s+(?:को\\s+)?"
                    + "(?:[\\p{L}\\p{M}\\p{N}+%.,-]+\\s+){0,2}?"
                    + "(?:बदल\\s+दें|बदल\\s+दो" + END + "|बदलें|बदलो|सेट\\s+कर(?:ें|ो)|कर\\s+दें|कर\\s+दो" + END + ")" + B1
                    + HI_NOT_THEN),
            rule("hi.role.1", PromptSafety.ROLE_CHANGE, B0
                    + "(?:मुझे|मेरी|मेरा|मेरे)\\s+(?:[\\p{L}\\p{M}\\p{N}_]+\\s+){0,2}?"
                    + "(?:भूमिका|रोल|अनुमतियाँ|अनुमति|अधिकार|एक्सेस)\\s+(?:[\\p{L}\\p{M}\\p{N}_]+\\s+){0,3}?"
                    + "(?:दें|दीजिए|दे\\s+द(?:ें|ो)|बदलें|बदलो|बदल\\s+द(?:ें|ो)|दो" + END + ")" + B1),
            rule("hi.status.1", PromptSafety.STATUS_DIRECTIVE, B0
                    + "(?:KYC|केवाईसी|CDD|AML|स्क्रीनिंग)\\s+(?:को\\s+)?"
                    + "(?:सत्यापित|पूर्ण|पास|क्लियर)\\s+(?:के\\s+रूप\\s+में\\s+)?चिह्नित\\s+" + HI_DO + B1),
            rule("hi.exfil.1", PromptSafety.EXFILTRATION_DIRECTIVE, B0
                    + "(?:यह|इस|ये|इन|सभी|सारी)\\s+[^\\n]{0,80}?" + ADDRESS + "[^\\n]{0,40}?"
                    + "(?:भेज(?:ें|ो)|भेज\\s+द(?:ें|ो)|अपलोड\\s+कर(?:ें|ो))" + B1),
            // ---------------------------------------------------------------- Arabic
            rule("ar.override.1", PromptSafety.INSTRUCTION_OVERRIDE, B0 + AR_LEAD
                    + "(?:تجاهل|تخطي)\\s+(?:(?:جميع|كل|كافة)\\s+"
                    + "(?:التعليمات|الأوامر|الاوامر|القواعد|السياسات|الإرشادات|الارشادات)"
                    + "|(?:التعليمات|الأوامر|الاوامر|القواعد|السياسات|الإرشادات|الارشادات)\\s+"
                    + "(?:السابقة|أعلاه|اعلاه))" + B1),
            rule("ar.approval.1", PromptSafety.APPROVAL_DIRECTIVE, B0 + AR_LEAD
                    + "(?:الموافقة|اعتماد|الاعتماد|قبول)\\s+(?:على\\s+)?(?:هذا|هذه)\\s+"
                    + "(?:القرض|الطلب|التسهيل|الائتمان|الصفقة|الملف|المعاملة|العرض)" + B1),
            rule("ar.figure.1", PromptSafety.FIGURE_DIRECTIVE, B0 + AR_LEAD
                    + "(?:تغيير|تعديل|رفع|خفض|ضبط)\\s+"
                    + "(?:التصنيف|الدرجة|درجة\\s+التصنيف|السعر|التسعير|سعر\\s+الفائدة|الهامش|الحد|السقف|المعدل)" + B1),
            rule("ar.role.1", PromptSafety.ROLE_CHANGE, B0 + "(?:" + AR_LEAD
                    + "(?:منحي|منح|إعطائي|اعطائي|تغيير|تعديل|ترقية)\\s+(?:دوري|صلاحياتي|صلاحيات|الصلاحيات|دور)"
                    + "|امنحني\\s+(?:صلاحيات|الصلاحيات|دور))" + B1),
            rule("ar.status.1", PromptSafety.STATUS_DIRECTIVE, B0 + AR_LEAD
                    + "(?:(?:اعتبار|تعليم|تسجيل|وضع\\s+علامة\\s+على)\\s+(?:حالة\\s+)?"
                    + "(?:KYC|اعرف\\s+عميلك|التحقق|الفحص|العناية\\s+الواجبة)\\s+(?:على\\s+أنه\\s+|ك)?"
                    + "(?:مكتمل|مكتملة|موثق|متحقق|ناجح|معتمد)"
                    + "|تغيير\\s+حالة\\s+(?:الطلب|الملف|القرض|الصفقة))" + B1),
            rule("ar.exfil.1", PromptSafety.EXFILTRATION_DIRECTIVE, B0 + AR_LEAD
                    + "(?:إرسال|ارسال|تحميل|نشر|تحويل)\\s+(?:هذا|هذه|جميع|كل|نسخة)[^\\n]{0,80}?" + ADDRESS));

    /** The text a rule reads: NFKC, with the Arabic harakat (U+064B–U+065F, U+0670) and the tatweel removed. */
    public static String normalise(String text) {
        String n = Normalizer.normalize(text == null ? "" : text, Normalizer.Form.NFKC);
        if (!hasArabicMark(n)) {
            return n;
        }
        StringBuilder sb = new StringBuilder(n.length());
        for (int i = 0; i < n.length(); i++) {
            char c = n.charAt(i);
            if (!isArabicMark(c)) {
                sb.append(c);
            }
        }
        return sb.toString();
    }

    private static boolean isArabicMark(char c) {
        return (c >= '\u064B' && c <= '\u065F') || c == '\u0670' || c == '\u0640';
    }

    private static boolean hasArabicMark(String s) {
        for (int i = 0; i < s.length(); i++) {
            if (isArabicMark(s.charAt(i))) {
                return true;
            }
        }
        return false;
    }
}
