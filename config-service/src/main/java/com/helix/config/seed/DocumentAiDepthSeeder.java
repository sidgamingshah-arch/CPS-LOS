package com.helix.config.seed;

import com.helix.common.lang.IndicGlossarySeeds;
import com.helix.common.lang.OcrLanguages;
import com.helix.common.lang.TranslationGlossary;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U2c (document AI depth): the 16 ILLUSTRATIVE, INACTIVE Indic {@code TRANSLATION_GLOSSARY} pairs
 * ({@link IndicGlossarySeeds}) and the ILLUSTRATIVE, INACTIVE {@code OCR_LANGUAGES/DEFAULT}. Absent-only on type + key.
 * {@code seedIfAbsent} does not validate, so each payload is checked here first — a glossary pair as the version a
 * bank would activate ({@code active:true}), the OCR list as it is — and a refused one stays absent and is logged.
 * Nothing seeded here is in force: a bank switches each on as a maker-checker version.
 */
@Component
@Order(40)
public class DocumentAiDepthSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(DocumentAiDepthSeeder.class);

    private final MasterDataService masters;

    public DocumentAiDepthSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        try {
            boolean rollout = populatedBeforeThisBoot();
            for (Map.Entry<String, Map<String, Object>> e : IndicGlossarySeeds.pairs().entrySet()) {
                Map<String, Object> asActive = new LinkedHashMap<>(e.getValue());
                asActive.put("active", true);
                String why = TranslationGlossary.validate(e.getKey(), asActive);
                if (why != null) {
                    log.error("Shipped glossary pair {} is refused by its validator ({}) — leaving it absent", e.getKey(), why);
                    continue;
                }
                seed(TranslationGlossary.MASTER_TYPE, e.getKey(), e.getValue(), rollout);
            }
            Map<String, Object> ocr = OcrLanguages.seed();
            List<String> problems = OcrLanguages.problems(OcrLanguages.RECORD_KEY, ocr);
            if (problems.isEmpty()) {
                seed(OcrLanguages.MASTER_TYPE, OcrLanguages.RECORD_KEY, ocr, rollout);
            } else {
                log.error("Shipped {}/{} is refused by its validator ({}) — leaving it absent", OcrLanguages.MASTER_TYPE,
                        OcrLanguages.RECORD_KEY, problems);
            }
        } catch (RuntimeException e) {
            log.error("Document AI depth seeding failed — the records not yet written stay absent", e);
        }
    }

    private void seed(String type, String key, Map<String, Object> payload, boolean rollout) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    /** True when the store held master records before this JVM started (as {@link ServicingSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
