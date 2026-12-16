package com.helix.common.privacy;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Data protection in every service (G3, helix-common), over the personal-data categories the service declares:
 * <ul>
 *   <li>{@code GET /api/data-protection/inventory} — read-only counts (anyone may see what a service holds);</li>
 *   <li>{@code GET /api/data-protection/subject?kind=&value=} — a data subject's rows, for the access export;</li>
 *   <li>{@code GET /api/data-protection/retention/preview?asOf=} — the retention dry run;</li>
 *   <li>{@code GET /api/data-protection/erasure/assessment?subjectRef=&asOf=} — per row, erasable or refused with why;</li>
 *   <li>{@code POST /api/data-protection/execute} — ONLY a service principal on the executor list
 *       ({@code helix.data-protection.executors}, default {@code system.counterparty-service}: the hub that holds the
 *       named person's approval); every row re-checked before anything changes.</li>
 *   <li>{@code GET /api/data-protection/actions?runRef=} — the append-only act log (the archive register).</li>
 * </ul>
 * <p>The reads of personal data need a SERVICE principal or a person holding {@code data-protection-manage}.</p>
 */
@RestController
@RequestMapping("/api/data-protection")
public class DataProtectionController {

    private final DataProtectionService dp;
    private final org.springframework.beans.factory.ObjectProvider<ActorDirectory> roles;
    private final Set<String> executors;

    public DataProtectionController(DataProtectionService dp, org.springframework.beans.factory.ObjectProvider<ActorDirectory> roles,
                                    @Value("${helix.data-protection.executors:system.counterparty-service}") String executors) {
        this.dp = dp;
        this.roles = roles;
        this.executors = Arrays.stream(executors.split(",")).map(String::strip).filter(s -> !s.isEmpty())
                .map(s -> s.toLowerCase(java.util.Locale.ROOT)).collect(Collectors.toSet());
    }

    public record ExecuteRequest(String runRef, String mode, String onBehalfOf, String subjectRef, String asOf,
                                 List<DataProtectionService.PlanItem> plan) {
    }

    @GetMapping("/inventory")
    public Map<String, Object> inventory() {
        return dp.inventory();
    }

    @GetMapping("/subject")
    public Map<String, Object> subject(@RequestParam String kind, @RequestParam String value,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        readerGate(actor);
        return dp.subject(kind, value);
    }

    @GetMapping("/retention/preview")
    public Map<String, Object> preview(@RequestParam(required = false) String asOf,
                                       @RequestParam(required = false) String subjectRef,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        readerGate(actor);
        return dp.preview(date(asOf), subjectRef);
    }

    @GetMapping("/erasure/assessment")
    public Map<String, Object> erasure(@RequestParam String subjectRef, @RequestParam(required = false) String asOf,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        readerGate(actor);
        return dp.erasureAssessment(subjectRef, date(asOf));
    }

    @PostMapping("/execute")
    public Map<String, Object> execute(@RequestBody ExecuteRequest req,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        if (kindOf(a) != PrincipalKind.SERVICE || !executors.contains(a.toLowerCase(java.util.Locale.ROOT))) {
            throw ApiException.forbiddenAutonomy("Only the data-protection hub executes a retention sweep or an erasure ("
                    + String.join(", ", executors) + "), on a named person's approval there; '" + a + "' may not");
        }
        if (req == null) throw ApiException.badRequest("a plan is required");
        return dp.execute(req.runRef(), req.mode(), req.onBehalfOf(), req.subjectRef(), req.plan(), a, date(req.asOf()));
    }

    @GetMapping("/actions")
    public List<Map<String, Object>> actions(@RequestParam(required = false) String runRef) {
        return dp.actionsFor(runRef).stream().map(x -> {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", x.getId());
            m.put("runRef", x.getRunRef());
            m.put("mode", x.getMode());
            m.put("dataCategory", x.getDataCategory());
            m.put("table", x.getTableName());
            m.put("rowId", x.getRowId());
            m.put("action", x.getAction());
            m.put("outcome", x.getOutcome());
            m.put("reason", x.getReason());
            m.put("executedBy", x.getExecutedBy());
            m.put("onBehalfOf", x.getOnBehalfOf());
            m.put("executedAt", x.getExecutedAt());
            return m;
        }).toList();
    }

    private void readerGate(String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required: personal data is read by a named principal");
        String a = actor.strip();
        if (kindOf(a) == PrincipalKind.SERVICE) return;
        ActorDirectory dir = roles.getIfAvailable();
        if (dir == null) throw ApiException.forbiddenAutonomy("This service has no actor directory; personal data is read here only by a service principal");
        dir.require(a, ProtectedAction.DATA_PROTECTION_MANAGE);
    }

    private PrincipalKind kindOf(String actor) {
        ActorDirectory dir = roles.getIfAvailable();
        if (dir != null) return dir.principalKind(actor);
        PrincipalKind k = PrincipalKind.byName(actor);
        return k == null ? PrincipalKind.HUMAN : k;
    }

    private static LocalDate date(String s) {
        if (s == null || s.isBlank()) return null;
        try {
            return LocalDate.parse(s.strip());
        } catch (Exception e) {
            throw ApiException.badRequest("asOf must be a date (yyyy-mm-dd)");
        }
    }
}
