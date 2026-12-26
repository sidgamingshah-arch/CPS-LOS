package com.helix.origination.api;

import com.helix.common.lang.OcrLanguages;
import com.helix.origination.service.OcrLanguageReader;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * U2c: {@code GET /api/doc-intel/ocr} — read-only: the deployment's OCR provider (never the command path) and, for
 * tesseract, what the governed {@code OCR_LANGUAGES} record decides now (state, codes, argument, version, reason).
 * Open to the same readers as {@code /api/doc-intel/languages}. It cannot see which traineddata files are installed.
 */
@RestController
public class OcrLanguagesController {

    private final OcrLanguageReader reader;
    private final String provider;

    public OcrLanguagesController(OcrLanguageReader reader, @Value("${helix.ocr.provider:none}") String provider) {
        this.reader = reader;
        this.provider = provider == null ? "none" : provider.trim().toLowerCase(Locale.ROOT);
    }

    @GetMapping("/api/doc-intel/ocr")
    public Map<String, Object> ocr() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("provider", provider);
        OcrLanguages.Decision d = reader.read();
        Map<String, Object> langs = d.toMap();
        langs.put("appliesToProvider", "tesseract");
        langs.put("appliesNow", "tesseract".equals(provider));
        out.put("ocrLanguages", langs);
        out.put("supportedCodes", OcrLanguages.table());
        out.put("traineddata", "Not stated: this service cannot see which tesseract language files are installed; "
                + "each listed language needs its traineddata on the OCR host.");
        return out;
    }
}
