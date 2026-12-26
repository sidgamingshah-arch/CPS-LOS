package com.helix.decision.esign;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * U4 lane b: e-sign of generated documents through an approved provider. Shipped OFF ({@code ESIGN_POLICY/DEFAULT}
 * disabled until the bank's legal review). Every POST is a named person's act (X-Actor required, 400; a non-person 403;
 * {@code esign-request} required); the reads write nothing and hold no personal data.
 */
@RestController
@RequestMapping("/api/esign")
public class EsignController {

    static final Set<String> REQUEST_KEYS = Set.of("executionRef", "executionDocumentId", "providerCode", "method");
    static final Set<String> REASON_KEYS = Set.of("reason");

    private final EsignService service;

    public EsignController(EsignService service) {
        this.service = service;
    }

    @PostMapping("/requests")
    public Map<String, Object> request(@RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: sending a document for e-sign is a named person's act");
        }
        Map<String, Object> b = closed(body, REQUEST_KEYS);
        Long execDoc;
        Object v = b.get("executionDocumentId");
        if (v instanceof Number n && n.doubleValue() == Math.rint(n.doubleValue())) execDoc = n.longValue();
        else if (v == null) execDoc = null;
        else throw ApiException.badRequest("executionDocumentId must be a whole number");
        return service.request(new EsignService.RequestBody(str(b.get("executionRef")), execDoc,
                str(b.get("providerCode")), str(b.get("method"))), actor);
    }

    @PostMapping("/requests/{ref}/resend")
    public Map<String, Object> resend(@PathVariable String ref,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.resend(ref, actor);
    }

    @PostMapping("/requests/{ref}/refresh")
    public Map<String, Object> refresh(@PathVariable String ref,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.refresh(ref, actor);
    }

    @PostMapping("/requests/{ref}/cancel")
    public Map<String, Object> cancel(@PathVariable String ref, @RequestBody(required = false) Map<String, Object> body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: cancelling an e-sign request is a named person's act");
        }
        Map<String, Object> b = closed(body, REASON_KEYS);
        return service.cancel(ref, str(b.get("reason")), actor);
    }

    @GetMapping("/requests")
    public List<Map<String, Object>> list(@RequestParam(required = false) Long generatedDocumentId) {
        return service.list(generatedDocumentId);
    }

    @GetMapping("/requests/{ref}")
    public Map<String, Object> get(@PathVariable String ref) {
        return service.get(ref);
    }

    @GetMapping("/readiness/{generatedDocumentId}")
    public Map<String, Object> readiness(@PathVariable Long generatedDocumentId) {
        return service.readiness(generatedDocumentId);
    }

    static Map<String, Object> closed(Map<String, Object> body, Set<String> keys) {
        Map<String, Object> b = body == null ? Map.of() : body;
        Set<String> unknown = new TreeSet<>(b.keySet());
        unknown.removeAll(keys);
        if (!unknown.isEmpty()) {
            throw ApiException.badRequest("unknown field" + (unknown.size() == 1 ? " " : "s ")
                    + HumanText.list(new ArrayList<>(unknown)) + "; the body holds only " + HumanText.sorted(keys));
        }
        return b;
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
