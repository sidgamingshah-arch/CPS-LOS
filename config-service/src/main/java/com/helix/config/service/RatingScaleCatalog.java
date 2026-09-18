package com.helix.config.service;

import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The governed rating ladders, read from the masters that already own them — the internal
 * master scale ({@code CODE_VALUE / GRADE_SCALE}, the same record every grade dropdown in the
 * platform renders) and each external agency's published scale
 * ({@code EXTERNAL_RATING_AGENCY.payload.scale}).
 *
 * <p>One reader, two consumers: {@link ModelDefinitionValidator} refuses a scale mapping that
 * is off the ladder, and the Model Builder's {@code /api/models/scales} endpoint renders the
 * SAME ladders as its pickers — so an author cannot be offered a grade the validator would then
 * reject. Nothing is cached: these are small master rows on a read path a human drives, and a
 * stale ladder would silently disagree with the record a checker just approved.</p>
 *
 * <p>The internal ladder's ORDER is load-bearing (the PD-inversion check walks it best-grade
 * first), so it comes from {@link CodeValueReader} — the one reader that applies the record's
 * own {@code sortOrder} — rather than from the raw payload list. This class used to walk the
 * list order while {@code CodeValueController} sorted the same record by {@code sortOrder},
 * which is one governed ladder read two ways.</p>
 */
@Component
public class RatingScaleCatalog {

    static final String GRADE_SCALE_DOMAIN = "GRADE_SCALE";
    static final String AGENCY_TYPE = "EXTERNAL_RATING_AGENCY";
    private static final String CODE_VALUE = "CODE_VALUE";
    private static final String ACTIVE = "ACTIVE";

    /**
     * The master rating scale used when the {@code GRADE_SCALE} code-value record is absent or
     * unreadable. A validator must never be the reason a submit 500s, and this is the ladder the
     * platform ships (risk-service's {@code MasterScale.GRADES}).
     */
    static final List<String> FALLBACK_MASTER_SCALE =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    /** One external agency's published grade ladder. */
    public record Agency(String key, String name, List<String> scale) { }

    private final MasterRecordRepository masters;

    public RatingScaleCatalog(MasterRecordRepository masters) {
        this.masters = masters;
    }

    /** The internal master rating scale, best grade first. Never empty. */
    @Transactional(readOnly = true)
    public List<String> masterScale() {
        try {
            MasterRecord m = masters.findFirstByMasterTypeAndRecordKeyAndStatusOrderByVersionDesc(
                    CODE_VALUE, GRADE_SCALE_DOMAIN, ACTIVE).orElse(null);
            List<String> out = codes(m);
            return out.isEmpty() ? FALLBACK_MASTER_SCALE : out;
        } catch (RuntimeException e) {
            return FALLBACK_MASTER_SCALE;
        }
    }

    /**
     * One agency's published scale.
     *
     * @return {@code null} when no ACTIVE {@code EXTERNAL_RATING_AGENCY} record exists for the
     *         key — which is itself a finding, and distinct from a record that publishes an
     *         empty scale
     */
    @Transactional(readOnly = true)
    public Agency agency(String key) {
        if (key == null || key.isBlank()) return null;
        MasterRecord m = masters.findFirstByMasterTypeAndRecordKeyAndStatusOrderByVersionDesc(
                AGENCY_TYPE, key, ACTIVE).orElse(null);
        return m == null ? null : toAgency(m);
    }

    /** Every ACTIVE external rating agency, keyed by record key (record-key order). */
    @Transactional(readOnly = true)
    public Map<String, Agency> agencies() {
        Map<String, Agency> out = new LinkedHashMap<>();
        for (MasterRecord m : masters.findByMasterTypeAndStatusOrderByRecordKeyAsc(AGENCY_TYPE, ACTIVE)) {
            out.put(m.getRecordKey(), toAgency(m));
        }
        return out;
    }

    private static Agency toAgency(MasterRecord m) {
        Map<String, Object> payload = m.getPayload() == null ? Map.of() : m.getPayload();
        List<String> scale = new ArrayList<>();
        if (payload.get("scale") instanceof List<?> list) {
            for (Object o : list) {
                String s = text(o);
                if (s != null) scale.add(s);
            }
        }
        String name = text(payload.get("name"));
        return new Agency(m.getRecordKey(), name == null ? m.getRecordKey() : name, scale);
    }

    /**
     * The {@code code} of every value on a CODE_VALUE record, uppercased, in the record's own
     * governed ladder order — delegated to {@link CodeValueReader} so this and
     * {@code CodeValueController} cannot order one record two ways.
     */
    private static List<String> codes(MasterRecord m) {
        if (m == null) return List.of();
        return CodeValueReader.codes(m.getPayload());
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
