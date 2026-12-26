package com.helix.origination.service;

import com.helix.common.lang.OcrLanguages;
import com.helix.common.privacy.ConfigMasters;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

/**
 * U2c: reads the governed {@code OCR_LANGUAGES} record strictly (helix-common {@link ConfigMasters}: 2 s connect,
 * 8 s read, the reason on failure, never an empty list standing in for an outage) and hands the outcome to the pure
 * {@link OcrLanguages#decide}. Read once per document on every tesseract extraction, with no cache: there is no
 * in-JVM state to keep in step across instances.
 */
@Component
public class OcrLanguageReader {

    private final ConfigMasters config;

    public OcrLanguageReader(@Value("${helix.config-service.base-url:}") String configUrl) {
        this.config = new ConfigMasters(configUrl);
    }

    public OcrLanguages.Decision read() {
        ConfigMasters.Read r = config.listActive(OcrLanguages.MASTER_TYPE);
        List<OcrLanguages.Rec> recs = new ArrayList<>();
        if (r.ok()) {
            for (ConfigMasters.Rec x : r.records()) {
                recs.add(new OcrLanguages.Rec(x.recordKey(), x.jurisdiction(), x.payload(), x.version()));
            }
        }
        return OcrLanguages.decide(r.ok(), r.reason(), recs);
    }
}
