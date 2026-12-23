package com.helix.config.api;

import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.CodeValueReader;
import com.helix.config.service.MasterDataService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Public read-only resolver for the generic CODE_VALUE master — the source of
 * truth for every UI dropdown ("code value" reference data) in the platform.
 * Authoring + maker-checker happen through the existing master engine
 * ({@code /api/masters/CODE_VALUE}); this endpoint just hands the active values
 * to the frontend in a flat, render-ready shape, sorted by {@code sortOrder}.
 *
 * <p>The payload parse and that {@code sortOrder} ordering live in
 * {@link CodeValueReader}, shared with {@code RatingScaleCatalog} — a governed ladder read two
 * ways inside one service is the defect class this platform exists to prevent.</p>
 */
@RestController
@RequestMapping("/api/code-values")
public class CodeValueController {

    private final MasterDataService masters;

    /** Theme T (review e-governance-4): classifies a FACILITY_TYPE value in-process; optional so a slice boots without it. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.config.service.FacilityTypeRegistry facilityTypes;

    public CodeValueController(MasterDataService masters) {
        this.masters = masters;
    }

    public record CodeValue(String code, String label, Double score, Integer sortOrder, Boolean isDefault) { }

    public record CodeValueSet(String domain, String label, List<CodeValue> values) { }

    /**
     * The domain's values. Theme T (T1c): a value scoped to jurisdictions ({@code jurisdictions: [..]}) is offered only
     * when {@code jurisdiction} names one of them; without the parameter scoped values are omitted. A domain with no
     * scoped value is byte-identical either way.
     */
    @GetMapping("/{domain}")
    public CodeValueSet get(@PathVariable String domain,
                            @RequestParam(value = "jurisdiction", required = false) String jurisdiction) {
        // MasterDataService.active(...) throws 404 itself when no active record exists.
        MasterRecord rec = masters.active("CODE_VALUE", domain);
        if (rec.getPayload() == null) {
            throw ApiException.notFound("No active CODE_VALUE payload for '" + domain + "'");
        }
        return parse(domain, rec.getPayload(), jurisdiction);
    }

    /** All active domains in one call — used by the frontend on app boot. */
    @GetMapping
    public List<CodeValueSet> all() {
        List<CodeValueSet> out = new ArrayList<>();
        for (MasterRecord r : masters.listActive("CODE_VALUE")) {
            if (r.getPayload() == null) continue;
            out.add(parse(r.getRecordKey(), r.getPayload(), null));
        }
        return out;
    }

    /**
     * Parsing AND ordering are {@link CodeValueReader}'s job — the one reader of a CODE_VALUE
     * payload, so this endpoint and {@code RatingScaleCatalog} can never present one governed
     * record (notably the {@code GRADE_SCALE} ladder) in two different orders. The only thing
     * done here is the wire shape: {@code isDefault} stays null rather than false when unset, so
     * the flag is absent from the JSON exactly as before.
     */
    private CodeValueSet parse(String domain, Map<String, Object> payload, String jurisdiction) {
        List<CodeValue> values = new ArrayList<>();
        Map<String, List<String>> scoped = CodeValueReader.jurisdictionsByCode(payload);
        String jur = jurisdiction == null || jurisdiction.isBlank() ? null : jurisdiction.trim();
        // Review e-governance-4 (defence in depth): an unscoped FACILITY_TYPE value that is an Islamic contract under the
        // vocabulary as it stands is offered nowhere — an Islamic type is offered only where a jurisdiction enables it.
        java.util.Set<String> islamicUnscoped = java.util.Set.of();
        if ("FACILITY_TYPE".equalsIgnoreCase(domain) && facilityTypes != null) {
            List<String> unscoped = new ArrayList<>();
            for (CodeValueReader.Value v : CodeValueReader.values(payload)) {
                if (!scoped.containsKey(v.code())) unscoped.add(v.code());
            }
            islamicUnscoped = facilityTypes.islamicAmong(unscoped);
        }
        for (CodeValueReader.Value v : CodeValueReader.values(payload)) {
            List<String> only = scoped.get(v.code());
            if (only != null && (jur == null || only.stream().noneMatch(jur::equalsIgnoreCase))) continue;
            if (only == null && islamicUnscoped.contains(v.code())) continue;
            values.add(new CodeValue(v.code(), v.label(), v.score(), v.sortOrder(),
                    v.isDefault() ? Boolean.TRUE : null));
        }
        String label = payload.get("label") == null ? domain : String.valueOf(payload.get("label"));
        return new CodeValueSet(domain, label, values);
    }
}
