package com.helix.config.api;

import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.CpConfigValidator;
import com.helix.config.service.CpConfigValidator.Analysis;
import com.helix.config.service.MasterDataService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The CP-configuration authoring surface: the screen/section tree a maker is composing, and — the
 * reason this controller exists rather than just a validator — <b>the finding list a CHECKER reads
 * before approving</b>.
 *
 * <p>Maker-checker on a {@code CP_MASTER} record used to present the checker with a raw JSON payload
 * and nothing else. A checker approving a pre-disbursement control from a JSON diff is not
 * exercising a control; they cannot see that two conditions now share a code, or that a section is
 * scoped to counterparty types its screen excludes. {@code GET /review/{id}} answers with the same
 * {@link Analysis} the submit gate computed, so the approve decision is made against findings.</p>
 *
 * <p>Everything here is READ-ONLY with respect to governed data. {@code POST /analyse} persists
 * nothing — it is a dry run over a payload the maker has not submitted yet — and carries no
 * {@code X-Actor} because there is no act to attribute. The governed write path stays exactly where
 * it was: {@code POST /api/masters/CP_MASTER} → {@code POST /api/masters/records/{id}/approve}.</p>
 */
@RestController
@RequestMapping("/api/cp-config")
public class CpConfigController {

    private final MasterDataService masters;
    private final CpConfigValidator validator;

    public CpConfigController(MasterDataService masters, CpConfigValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    /**
     * Dry-run analysis of a payload nobody has submitted. Body is either the payload itself, or
     * {@code {recordKey, jurisdiction, payload}} — the same envelope the master submit takes, so an
     * authoring screen can preview exactly what it is about to send.
     */
    @PostMapping("/analyse")
    @SuppressWarnings("unchecked")
    public Analysis analyse(@RequestBody Map<String, Object> body) {
        Map<String, Object> payload = body.get("payload") instanceof Map<?, ?> p
                ? (Map<String, Object>) p : body;
        String key = body.get("recordKey") == null ? null : String.valueOf(body.get("recordKey"));
        String jur = body.get("jurisdiction") == null ? null : String.valueOf(body.get("jurisdiction"));
        return validator.analyse(CpConfigValidator.CP_MASTER, key, jur, payload);
    }

    /**
     * The checker's finding view for one stored record — pending, active or historical. Returns the
     * analysis plus the governance fields a checker needs to act (who the maker was, which version,
     * what state), so "approve" is never a decision taken from a payload alone.
     */
    @GetMapping("/review/{id}")
    public Map<String, Object> review(@PathVariable Long id) {
        MasterRecord record = masters.get(id);
        if (!CpConfigValidator.CP_MASTER.equalsIgnoreCase(record.getMasterType())) {
            throw ApiException.badRequest("Master record " + id + " is a "
                    + record.getMasterType() + ", not a " + CpConfigValidator.CP_MASTER
                    + " — there is no CP configuration to review on it");
        }
        Analysis a = validator.analyse(record);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", record.getId());
        out.put("masterType", record.getMasterType());
        out.put("recordKey", record.getRecordKey());
        out.put("jurisdiction", record.getJurisdiction());
        out.put("version", record.getVersion());
        out.put("status", record.getStatus());
        out.put("maker", record.getMaker());
        out.put("checker", record.getChecker());
        out.put("comment", record.getComment());
        out.put("approvable", a.valid());
        out.put("analysis", a);
        return out;
    }

    /**
     * The resolved CP configuration for one (facility type × counterparty type), from the ACTIVE
     * record — the read an authoring screen renders and a reviewer compares against what a deal
     * actually seeded.
     *
     * <p>{@code counterpartyType} narrows the screen/section tree by declared scope; an UNSCOPED
     * screen or section applies to every counterparty type, which is what every flat record is.
     * Omitting the parameter returns the whole tree unnarrowed, so an author sees everything the
     * record declares rather than one deal's slice of it.</p>
     *
     * <p>Note the deliberate limit: this resolves the record keyed by the facility type EXACTLY, and
     * jurisdiction override → default via the standard master resolution. It does NOT apply
     * {@code LITERAL_THEN_CANONICAL} alias fallback. That rule belongs to the CONSUMER
     * ({@code FacilityTypeResolver} lives in helix-common and is wired into decision-service), and
     * an authoring screen that silently showed a different product's template under the key the
     * author typed would be a worse lie than a 404.</p>
     */
    @GetMapping("/screens/{facilityType}")
    public Map<String, Object> screens(@PathVariable String facilityType,
                                       @RequestParam(required = false) String counterpartyType,
                                       @RequestParam(required = false) String jurisdiction) {
        MasterRecord record = (jurisdiction == null || jurisdiction.isBlank())
                ? masters.active(CpConfigValidator.CP_MASTER, facilityType)
                : masters.resolve(CpConfigValidator.CP_MASTER, facilityType, jurisdiction);
        Analysis a = validator.analyse(record);

        List<CpConfigValidator.ScreenView> screens = a.screens();
        int narrowedItems = 0;
        if (counterpartyType != null && !counterpartyType.isBlank()) {
            List<CpConfigValidator.ScreenView> narrowed = new java.util.ArrayList<>();
            for (CpConfigValidator.ScreenView s : screens) {
                List<CpConfigValidator.SectionView> keep = new java.util.ArrayList<>();
                for (CpConfigValidator.SectionView sec : s.sections()) {
                    if (!CpConfigValidator.appliesTo(
                            CpConfigValidator.effectiveTypes(s.counterpartyTypes(),
                                    sec.counterpartyTypes()), counterpartyType)) {
                        continue;
                    }
                    keep.add(sec);
                    narrowedItems += sec.items().size();
                }
                if (!keep.isEmpty()) {
                    narrowed.add(new CpConfigValidator.ScreenView(s.key(), s.title(),
                            s.counterpartyTypes(), List.copyOf(keep)));
                }
            }
            screens = List.copyOf(narrowed);
        } else {
            narrowedItems = a.itemCount();
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("facilityType", facilityType);
        out.put("counterpartyType", counterpartyType);
        out.put("resolvedRecordKey", record.getRecordKey());
        out.put("resolvedJurisdiction", record.getJurisdiction());
        out.put("resolvedVersion", record.getVersion());
        out.put("shape", a.shape());
        out.put("declaredCounterpartyTypes", a.counterpartyTypes());
        out.put("screens", screens);
        out.put("applicableItemCount", narrowedItems);
        out.put("declaredItemCount", a.itemCount());
        out.put("errors", a.errors());
        out.put("warnings", a.warnings());
        return out;
    }
}
