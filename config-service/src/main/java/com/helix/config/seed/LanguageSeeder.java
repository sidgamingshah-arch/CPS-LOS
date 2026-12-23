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
import java.util.Map;

/**
 * Theme O (BDB week 3, lane c): the languages the UI and customer notices are offered in, the illustrative Arabic UI
 * catalogue and the illustrative Arabic customer templates of a person's decision. Absent-only, like
 * {@link MasterSeeder}; runs after {@link DecisioningSeeder} and {@link ReportingSeeder}.
 *
 * <ul>
 *   <li>{@code LANGUAGE}: {@code en} (the default, ltr, Latin) and {@code ar} (rtl, Arabic script).</li>
 *   <li>{@code UI_TRANSLATION}: {@code ar:shell}, {@code ar:common}, {@code ar:onboarding}, {@code ar:pipeline}, read
 *       from the ONE resource {@code i18n/ui-translation-ar.json}. Every record is {@code illustrative: true} until
 *       the bank's translator replaces it under maker-checker. No model wrote or suggested any of it.</li>
 *   <li>{@code EMAIL_TEMPLATE}: {@code LIFECYCLE_APPROVED_APPLICANT_AR}, {@code LIFECYCLE_CONDITIONALLY_APPROVED_APPLICANT_AR},
 *       {@code LIFECYCLE_DECLINED_APPLICANT_AR} and (week 4) {@code LIFECYCLE_WITHDRAWN_APPLICANT_AR},
 *       {@code LIFECYCLE_DISBURSED_APPLICANT_AR}, {@code LIFECYCLE_CLOSED_APPLICANT_AR} and
 *       {@code LIFECYCLE_SETTLED_APPLICANT_AR}, illustrative. Every other event falls back to the shipped language
 *       ({@code <EVENT>_APPLICANT}, English), stated on the notice.</li>
 * </ul>
 *
 * Every seed not yet delivered is run through {@link LanguageMasterValidator} first: a shipped record the gate would
 * refuse is logged and left absent, never seeded around the gate.
 */
@Component
@Order(23)
public class LanguageSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(LanguageSeeder.class);
    public static final String RESOURCE = "i18n/ui-translation-ar.json";

    private final MasterDataService masters;
    private final LanguageMasterValidator validator;
    private boolean rollout;

    public LanguageSeeder(MasterDataService masters, LanguageMasterValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public void run(String... args) {
        // A store that already held any master record is a release roll-out onto a live installation: audit each
        // delivery (MASTER_SEEDED), as the other seeders do. LANGUAGE itself is new, so it cannot be the signal.
        rollout = masters.hasAny();
        seed(LanguageMasterValidator.LANGUAGE, "en", map("label", "English", "nativeLabel", "English",
                "direction", "ltr", "script", "LATIN", "default", true, "active", true));
        seed(LanguageMasterValidator.LANGUAGE, "ar", map("label", "Arabic", "nativeLabel", "العربية",
                "direction", "rtl", "script", "ARABIC", "default", false, "active", true));

        Map<String, Map<String, String>> namespaces = catalogue();
        namespaces.forEach((ns, entries) -> seed(LanguageMasterValidator.UI_TRANSLATION, "ar:" + ns, map(
                "language", "ar", "namespace", ns, "entries", new LinkedHashMap<>(entries), "illustrative", true,
                "active", true)));

        template("LIFECYCLE_APPROVED_APPLICANT_AR", "تمت الموافقة على طلب الائتمان {{reference}}",
                "يسعدنا أن نؤكد الموافقة على طلب الائتمان رقم {{reference}}. سيتواصل معكم مدير العلاقة بشأن"
                        + " الخطوات التالية.");
        template("LIFECYCLE_CONDITIONALLY_APPROVED_APPLICANT_AR", "تمت الموافقة المشروطة على طلب الائتمان {{reference}}",
                "تمت الموافقة على طلب الائتمان رقم {{reference}} وفق شروط محددة. سيشرح لكم مدير العلاقة هذه الشروط.");
        template("LIFECYCLE_DECLINED_APPLICANT_AR", "طلب الائتمان {{reference}}",
                "نأسف لإبلاغكم بأننا غير قادرين على الموافقة على طلب الائتمان رقم {{reference}}. السبب:"
                        + " {{customerReasonText}}. يمكنكم التواصل مع مدير العلاقة لمناقشة ذلك.");
        // Theme O week 4: the servicing events' applicant wording, each naming exactly its English counterpart's
        // placeholders (LifecycleNotificationSeeder), field by field. Illustrative until the bank's translator reviews it.
        template("LIFECYCLE_WITHDRAWN_APPLICANT_AR", "تم سحب طلب الائتمان {{reference}}",
                "تم سحب طلب الائتمان رقم {{reference}}.");
        template("LIFECYCLE_DISBURSED_APPLICANT_AR", "صرف على {{reference}}",
                "تم صرف مبلغ {{amount}} {{currency}} على تسهيلكم {{facilityRef}}.");
        template("LIFECYCLE_CLOSED_APPLICANT_AR", "تم إغلاق علاقتكم معنا",
                "تم إغلاق علاقتكم {{counterpartyRef}} مع البنك.");
        template("LIFECYCLE_SETTLED_APPLICANT_AR", "تمت تسوية حسابكم {{reference}}",
                "تمت تسوية حسابكم رقم {{reference}}.");
    }

    /** The shipped Arabic UI catalogue: namespace → (shipped English text → Arabic). */
    static Map<String, Map<String, String>> catalogue() {
        try (InputStream in = new ClassPathResource(RESOURCE).getInputStream()) {
            Map<String, Object> root = new ObjectMapper().readValue(in, new TypeReference<>() { });
            Map<String, Map<String, String>> out = new LinkedHashMap<>();
            if (root.get("namespaces") instanceof Map<?, ?> nss) {
                nss.forEach((k, v) -> {
                    Map<String, String> e = new LinkedHashMap<>();
                    if (v instanceof Map<?, ?> m) m.forEach((a, b) -> e.put(String.valueOf(a), String.valueOf(b)));
                    out.put(String.valueOf(k), e);
                });
            }
            return out;
        } catch (Exception e) {
            log.error("The shipped UI catalogue {} could not be read — no UI_TRANSLATION is seeded", RESOURCE, e);
            return Map.of();
        }
    }

    private void template(String key, String subject, String body) {
        seed("EMAIL_TEMPLATE", key, map("subject", subject, "body", body, "language", "ar", "illustrative", true));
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

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }
}
