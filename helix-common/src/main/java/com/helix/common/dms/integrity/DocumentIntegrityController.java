package com.helix.common.dms.integrity;

import com.helix.common.web.ApiException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Document integrity endpoints (E1), present in every service that includes helix-common, beside
 * {@code /api/documents}:
 * <ul>
 *   <li>{@code GET /api/documents/{id}/integrity} — one document's report and findings (NOT_CHECKED for a document
 *       stored before the checks existed);</li>
 *   <li>{@code GET /api/documents/integrity?subjectRef=&subjectType=} or {@code ?ids=1,2,3} — the reports of a
 *       subject's documents, for the status chip on a document list;</li>
 *   <li>{@code GET /api/documents/integrity/gaps?subjectRef=&asOf=} — the validity / expiry gap report;</li>
 *   <li>{@code GET /api/documents/integrity/providers} — which scanner, certificate provider and validity rules
 *       are in force;</li>
 *   <li>{@code POST /api/documents/integrity/findings/{id}/disposition {decision: ACCEPT|REJECT_DOCUMENT, reason}} —
 *       the named-person gate (X-Actor required; disposer ≠ uploader).</li>
 * </ul>
 */
@RestController
@RequestMapping("/api/documents")
public class DocumentIntegrityController {

    private final DocumentIntegrityService integrity;

    public DocumentIntegrityController(DocumentIntegrityService integrity) {
        this.integrity = integrity;
    }

    public record DispositionRequest(String decision, String reason) {
    }

    @GetMapping("/{id}/integrity")
    public Map<String, Object> report(@PathVariable Long id) {
        return integrity.view(id);
    }

    @GetMapping("/integrity")
    public List<Map<String, Object>> reports(@RequestParam(required = false) String subjectRef,
                                             @RequestParam(required = false) String subjectType,
                                             @RequestParam(required = false) String ids) {
        if (ids != null && !ids.isBlank()) {
            List<Long> list = new ArrayList<>();
            for (String s : ids.split(",")) {
                try {
                    if (!s.isBlank()) list.add(Long.parseLong(s.trim()));
                } catch (NumberFormatException e) {
                    throw ApiException.badRequest("ids must be a comma-separated list of document numbers");
                }
            }
            return integrity.viewsFor(list);
        }
        if (subjectRef == null || subjectRef.isBlank()) {
            throw ApiException.badRequest("subjectRef (or ids) is required");
        }
        return integrity.views(subjectType, subjectRef);
    }

    @GetMapping("/integrity/gaps")
    public Map<String, Object> gaps(@RequestParam String subjectRef,
                                    @RequestParam(required = false) String subjectType,
                                    @RequestParam(required = false) String asOf) {
        LocalDate on;
        try {
            on = asOf == null || asOf.isBlank() ? null : LocalDate.parse(asOf.trim());
        } catch (Exception e) {
            throw ApiException.badRequest("asOf must be a date (yyyy-mm-dd)");
        }
        return integrity.gaps(subjectType, subjectRef, on);
    }

    @GetMapping("/integrity/providers")
    public Map<String, Object> providers() {
        return integrity.providers();
    }

    @PostMapping("/integrity/findings/{findingId}/disposition")
    public Map<String, Object> disposition(@PathVariable Long findingId, @RequestBody(required = false) DispositionRequest req,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a named person dispositions an integrity finding");
        }
        return integrity.disposition(findingId, req == null ? null : req.decision(), req == null ? null : req.reason(),
                actor.strip());
    }
}
