package com.helix.config.seed;

import com.helix.config.service.LanguageMasterValidator;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Week U3 (lane f): Hindi customer documents, every record INACTIVE and illustrative, so a fresh install is the shipped
 * platform byte for byte. Absent-only, like {@link DocumentLanguageSeeder}; runs after {@link LanguageSeeder} (23) and
 * {@link DocumentLanguageSeeder} (25), in this order:
 *
 * <ol>
 *   <li>{@code LANGUAGE/hi}: left to right, DEVANAGARI, not the default, {@code active: false};</li>
 *   <li>the eleven SANCTION_LETTER clauses as {@code DOC_CLAUSE_TEXT hi:<clauseKey>} (resource
 *       {@code i18n/doc-clause-text-hi.json}, each {@code illustrative: true, active: false}; no
 *       {@code hi:charges_schedule} — a charges document stays English only);</li>
 *   <li>{@code DOCUMENT_LANGUAGE/hi}: lists SANCTION_LETTER, illustrative, {@code active: false}.</li>
 * </ol>
 *
 * Every seed not yet delivered is run through {@link LanguageMasterValidator} first ({@code seedIfAbsent} does not
 * validate): a record the gate would refuse is logged and left absent, never seeded around the gate. The Hindi wording
 * is illustrative placeholder text written with the code — not a legal translation — and no capability of the platform
 * wrote or suggested it.
 */
@Component
@Order(49)
public class HindiDocumentsSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(HindiDocumentsSeeder.class);
    static final String RESOURCE = "i18n/doc-clause-text-hi.json";

    private final MasterDataService masters;
    private final LanguageMasterValidator validator;
    private boolean rollout;

    public HindiDocumentsSeeder(MasterDataService masters, LanguageMasterValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public void run(String... args) {
        rollout = masters.hasAny();
        Map<String, Object> language = new LinkedHashMap<>();
        language.put("label", "Hindi");
        language.put("nativeLabel", "हिन्दी");
        language.put("direction", "ltr");
        language.put("script", "DEVANAGARI");
        language.put("default", false);
        language.put("active", false);
        seed(LanguageMasterValidator.LANGUAGE, "hi", language);

        DocumentLanguageSeeder.records(RESOURCE).forEach((clauseKey, payload) ->
                seed(LanguageMasterValidator.DOC_CLAUSE_TEXT, "hi:" + clauseKey, payload));

        Map<String, Object> labels = new LinkedHashMap<>();
        labels.put("borrower", "उधारकर्ता");
        labels.put("amount", "राशि");
        labels.put("tenor", "अवधि");
        labels.put("months", "महीने");
        labels.put("footerTemplate", "स्वीकृत टेम्पलेट से किसी मॉडल को बुलाए बिना तैयार किया गया; किसी नामित व्यक्ति की पुष्टि तक"
                + " बाध्यकारी नहीं।");
        labels.put("footerModel", "इसमें किसी कृत्रिम बुद्धिमत्ता मॉडल द्वारा परामर्श के रूप में तैयार पाठ है; किसी नामित व्यक्ति की"
                + " पुष्टि तक बाध्यकारी नहीं।");
        labels.put("governingNote", "सांकेतिक अनुवाद: अंग्रेज़ी पाठ ही मान्य पाठ है और किसी भी अंतर की स्थिति में वही मान्य होगा।");
        Map<String, Object> templates = new LinkedHashMap<>();
        templates.put("SANCTION_LETTER", new LinkedHashMap<>(Map.of("title", "ऋण स्वीकृति पत्र")));
        Map<String, Object> docLang = new LinkedHashMap<>();
        docLang.put("language", "hi");
        docLang.put("templates", templates);
        docLang.put("labels", labels);
        docLang.put("illustrative", true);
        docLang.put("active", false);
        seed(LanguageMasterValidator.DOCUMENT_LANGUAGE, "hi", docLang);
    }

    private void seed(String type, String key, Map<String, Object> payload) {
        try {
            if (masters.delivered(type, key, null)) {
                log.debug("Shipped master {}/{} is already delivered — not re-validated", type, key);
                return;
            }
            validator.validate(type, key, payload);
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent: {}", type, key, e.getMessage());
        }
    }
}
