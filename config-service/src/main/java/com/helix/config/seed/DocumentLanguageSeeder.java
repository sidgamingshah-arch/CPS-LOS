package com.helix.config.seed;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.config.service.LanguageMasterValidator;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

import java.io.InputStream;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme O (BDB week 4, lane c): the governed clause text of customer-facing documents and the document-language opt-in.
 * Absent-only, like {@link MasterSeeder}; runs after {@link LanguageSeeder} (the LANGUAGE records it validates against).
 *
 * <ul>
 *   <li>{@code DOC_CLAUSE_TEXT} {@code en:<clauseKey>}: the 32 clause texts decision-service rendered in Java before week
 *       4, byte-identical (resource {@code i18n/doc-clause-text-en.json}).</li>
 *   <li>{@code DOC_CLAUSE_TEXT} {@code ar:<clauseKey>}: the eleven SANCTION_LETTER clauses in Arabic, illustrative
 *       ({@code i18n/doc-clause-text-ar.json}).</li>
 *   <li>{@code DOCUMENT_LANGUAGE/ar}: lists SANCTION_LETTER, illustrative and {@code active: false} — bilingual documents
 *       are OFF as shipped.</li>
 * </ul>
 *
 * Every seed not yet delivered is run through {@link LanguageMasterValidator} first: a shipped record the gate would
 * refuse is logged and left absent, never seeded around the gate. No model wrote or suggested any of the text.
 */
@Component
@Order(25)
public class DocumentLanguageSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(DocumentLanguageSeeder.class);
    public static final List<String> RESOURCES = List.of("i18n/doc-clause-text-en.json", "i18n/doc-clause-text-ar.json");

    private final MasterDataService masters;
    private final LanguageMasterValidator validator;
    private boolean rollout;

    public DocumentLanguageSeeder(MasterDataService masters, LanguageMasterValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public void run(String... args) {
        rollout = masters.hasAny();
        for (String res : RESOURCES) {
            records(res).forEach((clauseKey, payload) -> {
                String lang = String.valueOf(payload.get("language"));
                seed(LanguageMasterValidator.DOC_CLAUSE_TEXT, lang + ":" + clauseKey, payload);
            });
        }
        Map<String, Object> labels = new LinkedHashMap<>();
        labels.put("borrower", "المقترض");
        labels.put("amount", "المبلغ");
        labels.put("tenor", "المدة");
        labels.put("months", "شهرًا");
        labels.put("footerTemplate", "جُمع من القالب المعتمد دون استدعاء أي نموذج، وهو غير ملزم حتى يؤكده شخص مسؤول.");
        labels.put("footerModel", "يتضمن نصًا صاغه نموذج ذكاء اصطناعي بصفة استشارية، وهو غير ملزم حتى يؤكده شخص مسؤول.");
        labels.put("governingNote", "ترجمة استرشادية: النص الإنجليزي هو النص المعتمد ويسود عند أي اختلاف.");
        Map<String, Object> templates = new LinkedHashMap<>();
        templates.put("SANCTION_LETTER", new LinkedHashMap<>(Map.of("title", "خطاب الموافقة الائتمانية")));
        Map<String, Object> docLang = new LinkedHashMap<>();
        docLang.put("language", "ar");
        docLang.put("templates", templates);
        docLang.put("labels", labels);
        docLang.put("illustrative", true);
        docLang.put("active", false);
        seed(LanguageMasterValidator.DOCUMENT_LANGUAGE, "ar", docLang);
    }

    /** A clause-text resource's records: clauseKey → payload, in file order. */
    static Map<String, Map<String, Object>> records(String resource) {
        try (InputStream in = new ClassPathResource(resource).getInputStream()) {
            Map<String, Object> root = new ObjectMapper().readValue(in, new TypeReference<>() { });
            Map<String, Map<String, Object>> out = new LinkedHashMap<>();
            if (root.get("records") instanceof Map<?, ?> recs) {
                recs.forEach((k, v) -> {
                    if (v instanceof Map<?, ?> m) {
                        Map<String, Object> p = new LinkedHashMap<>();
                        m.forEach((a, b) -> p.put(String.valueOf(a), b));
                        out.put(String.valueOf(k), p);
                    }
                });
            }
            return out;
        } catch (Exception e) {
            log.error("The shipped clause text {} could not be read — none of it is seeded", resource, e);
            return Map.of();
        }
    }

    private void seed(String type, String key, Map<String, Object> payload) {
        try {
            // Already delivered: seedIfAbsent would do nothing, and the record is governed now — validating the shipped
            // payload against it would only log a false "leaving it absent" (e.g. LANGUAGE/en after a default switch).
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
