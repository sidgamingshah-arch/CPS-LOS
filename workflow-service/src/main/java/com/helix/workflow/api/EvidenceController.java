package com.helix.workflow.api;

import com.helix.workflow.service.EvidenceService;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The lifecycle evidence surface (LIFECYCLE-PLAN §5.2, §5.10). Neither endpoint is {@code @Transactional}:
 * {@link EvidenceService} reads every upstream first and then writes in one short transaction.
 */
@RestController
@RequestMapping("/api/workflow")
public class EvidenceController {

    private final EvidenceService evidence;

    public EvidenceController(EvidenceService evidence) {
        this.evidence = evidence;
    }

    /**
     * {@code {act, evidenceRef}} from the act's owning SERVICE principal. Every other body key is ignored and
     * echoed in {@code ignoredFields}. 403 for any other caller; 409 {@code EVIDENCE_NOT_FOUND} for a ref the
     * owner does not hold on this deal; 502 when an owner cannot be read; 200 {@code NO_STAGE_FOR_ROLE} when
     * the instance's pack has no stage for the act's role. The body is read RAW so that the kind gate runs
     * before it is parsed, and a body that is not a JSON object is a 400 (never a 500).
     */
    @PostMapping("/instances/{ref}/evidence")
    public Map<String, Object> record(@PathVariable String ref,
                                      @RequestBody(required = false) String body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return evidence.evidenceRaw(ref, body, actor);
    }

    /**
     * Derive the acts from their owners and apply them; close legacy stage rows. Any {@code evidenceRef},
     * {@code act} (or other steering key) in the query or the body is 400 {@code RECONCILE_DERIVES_EVIDENCE}.
     */
    @PostMapping("/evidence/reconcile")
    public Map<String, Object> reconcile(@RequestParam Map<String, String> query,
                                         @RequestBody(required = false) Map<String, Object> body,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        Map<String, String> q = new LinkedHashMap<>(query == null ? Map.of() : query);
        String ref = q.remove("ref");
        return evidence.reconcile(ref, q, body, actor);
    }
}
