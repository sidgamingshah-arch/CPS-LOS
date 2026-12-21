package com.helix.config.service;

import com.helix.common.security.BrandingSource;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme N — the active {@code BRANDING/DEFAULT} record's presentation fields, for the open pre-login
 * {@code GET /api/security/mode}. Null when there is no ACTIVE record, when it says {@code active: false}, or when it
 * no longer passes {@link BrandingValidator} (re-checked on every read, so a record approved before a rule tightened
 * is never served).
 */
@Component
public class BrandingService implements BrandingSource {

    private final MasterDataService masters;
    private final BrandingValidator validator;

    public BrandingService(MasterDataService masters, BrandingValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public Map<String, Object> activeBranding() {
        List<MasterRecord> rows = masters.listActive(BrandingValidator.TYPE);
        MasterRecord rec = null;
        for (MasterRecord r : rows) {
            if (BrandingValidator.KEY.equals(r.getRecordKey()) && r.getJurisdiction() == null) rec = r;
        }
        if (rec == null || rec.getPayload() == null) return null;
        Map<String, Object> p = rec.getPayload();
        if (Boolean.FALSE.equals(p.get("active"))) return null;
        try {
            validator.validate(BrandingValidator.TYPE, BrandingValidator.KEY, p);
        } catch (RuntimeException e) {
            return null;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        for (String k : List.of("productName", "tagline", "palette", "logo")) {
            if (p.get(k) != null) out.put(k, p.get(k));
        }
        out.put("version", rec.getVersion());
        return out;
    }
}
