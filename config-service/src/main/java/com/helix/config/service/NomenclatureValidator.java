package com.helix.config.service;

import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.util.Locale;
import java.util.Map;

/**
 * The payload gate for {@code NOMENCLATURE} (the bank's names for the platform's terms — see helix-common
 * {@code Nomenclature} and {@code frontend/src/nomenclature.ts}). Refused 400, naming the record, at maker submit
 * and again at approval:
 * <ul>
 *   <li>a blank {@code term} or {@code label}, either longer than 120 characters, or holding {@code <} / {@code >}
 *       (a name is text, never markup);</li>
 *   <li>a plural on one side only ({@code termPlural} without {@code labelPlural}, or the reverse);</li>
 *   <li>a term (or plural term) another ACTIVE record already renames — one term, one name, or the screens
 *       would disagree depending on which record they read first.</li>
 * </ul>
 * A no-op for every other master type.
 */
@Component
public class NomenclatureValidator {

    public static final String TYPE = "NOMENCLATURE";
    private static final int MAX = 120;

    private final MasterDataService masters;

    public NomenclatureValidator(MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        String term = text(p.get("term"), "term", recordKey, true);
        text(p.get("label"), "label", recordKey, true);
        String termPlural = text(p.get("termPlural"), "termPlural", recordKey, false);
        String labelPlural = text(p.get("labelPlural"), "labelPlural", recordKey, false);
        if ((termPlural == null) != (labelPlural == null)) {
            throw ApiException.badRequest("NOMENCLATURE '" + recordKey + "': termPlural and labelPlural go together"
                    + " — give both (\"Counterparties\" → \"Customers\") or neither");
        }
        if (Boolean.FALSE.equals(p.get("active"))) return;   // a retired rename claims no term
        for (MasterRecord other : masters.listActive(TYPE)) {
            if (other.getRecordKey() == null || other.getRecordKey().equals(recordKey)) continue;
            Map<String, Object> op = other.getPayload() == null ? Map.of() : other.getPayload();
            if (Boolean.FALSE.equals(op.get("active"))) continue;
            for (String mine : new String[]{term, termPlural}) {
                if (mine == null) continue;
                for (Object theirs : new Object[]{op.get("term"), op.get("termPlural")}) {
                    if (theirs != null && mine.toLowerCase(Locale.ROOT)
                            .equals(String.valueOf(theirs).trim().toLowerCase(Locale.ROOT))) {
                        throw ApiException.badRequest("NOMENCLATURE '" + recordKey + "': the term \"" + mine
                                + "\" is already renamed by record '" + other.getRecordKey() + "' — edit that record,"
                                + " or retire it (active: false) first");
                    }
                }
            }
        }
    }

    private static String text(Object v, String field, String key, boolean required) {
        String s = v == null ? "" : String.valueOf(v).trim();
        if (s.isEmpty()) {
            if (required) {
                throw ApiException.badRequest("NOMENCLATURE '" + key + "': " + field + " is required");
            }
            return null;
        }
        if (s.length() > MAX) {
            throw ApiException.badRequest("NOMENCLATURE '" + key + "': " + field + " is longer than " + MAX
                    + " characters");
        }
        if (s.indexOf('<') >= 0 || s.indexOf('>') >= 0) {
            throw ApiException.badRequest("NOMENCLATURE '" + key + "': " + field + " may not contain < or > — a name"
                    + " is text, never markup");
        }
        return s;
    }
}
