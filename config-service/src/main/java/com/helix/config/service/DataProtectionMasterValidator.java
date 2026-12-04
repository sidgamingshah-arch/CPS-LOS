package com.helix.config.service;

import com.helix.common.lang.TranslationGlossary;
import com.helix.common.privacy.DataProtection;
import com.helix.common.privacy.PiiMaskingPolicy;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * The payload gate for the G3 data-protection masters and the E3 glossary, at maker submit and again at approval:
 * <ul>
 *   <li>{@code PROCESSING_PURPOSE}, {@code CONSENT_RECORD}, {@code RETENTION_RULE}, {@code LEGAL_HOLD} — helix-common
 *       {@link DataProtection#validate} (a consent must name an ACTIVE processing purpose, carry its evidence, and a
 *       withdrawal cannot precede the consent; a retention rule cannot act before its own legal obligation ends; a
 *       hold names its scope, matter and reason);</li>
 *   <li>{@code PII_MASKING_POLICY} — {@link PiiMaskingPolicy#validate} (identifier kinds, field keys claimed once,
 *       patterns that compile);</li>
 *   <li>{@code TRANSLATION_GLOSSARY} — {@link TranslationGlossary#validate} (a language pair keyed source-target, its
 *       terms with both sides, no source term twice, no markup).</li>
 * </ul>
 * <p>Refused 400 naming the record; a no-op for every other master type.</p>
 */
@Component
public class DataProtectionMasterValidator {

    private final MasterDataService masters;

    public DataProtectionMasterValidator(@Lazy MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        String type = masterType.toUpperCase(java.util.Locale.ROOT);
        String why = null;
        if (DataProtection.governs(type)) {
            Set<String> purposes = DataProtection.CONSENT.equals(type) ? activePurposes() : null;
            why = DataProtection.validate(type, recordKey, payload, purposes);
        } else if (PiiMaskingPolicy.MASTER_TYPE.equals(type)) {
            why = PiiMaskingPolicy.validate(recordKey, payload);
        } else if (TranslationGlossary.MASTER_TYPE.equals(type)) {
            why = TranslationGlossary.validate(recordKey, payload);
        }
        if (why != null) throw ApiException.badRequest(type + " '" + recordKey + "': " + why);
    }

    private Set<String> activePurposes() {
        return masters.listActive(DataProtection.PURPOSE).stream()
                .filter(r -> r.getPayload() == null || !Boolean.FALSE.equals(r.getPayload().get("active")))
                .map(MasterRecord::getRecordKey).collect(Collectors.toSet());
    }
}
