package com.helix.portfolio.api;

import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.dashboard.DashboardReferences;
import com.helix.portfolio.dashboard.DashboardRegistry;
import com.helix.portfolio.dashboard.DashboardViewer;
import com.helix.portfolio.dashboard.PersonalDashboard;
import com.helix.portfolio.dashboard.PersonalDashboardService;
import com.helix.portfolio.reports.DatasetRegistry;
import com.helix.portfolio.reports.ReportScope;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U5 (lane e): the dashboard designer's API. Every endpoint is a named PERSON's (a non-HUMAN principal kind is
 * 403, reads included) holding {@code report-run} ({@code report-define} for the lint door). Every widget runs as the
 * READER, never as a dashboard's author or approver, and one widget is one request. Nothing here writes a master or a
 * figure of record; the only writes are the reader's own personal dashboards.
 */
@RestController
@RequestMapping("/api/dashboards")
public class DashboardController {

    private final DashboardRegistry registry;
    private final DashboardViewer viewer;
    private final PersonalDashboardService personal;
    private final DatasetRegistry datasets;

    public DashboardController(DashboardRegistry registry, DashboardViewer viewer, PersonalDashboardService personal,
                               DatasetRegistry datasets) {
        this.registry = registry;
        this.viewer = viewer;
        this.personal = personal;
        this.datasets = datasets;
    }

    /** The reader's scope, the shared dashboards (NOT_STATED on a registry outage) and the reader's own. */
    @GetMapping
    public Map<String, Object> list(@RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "list dashboards");
        ReportScope scope = viewer.scopeOf(reader);                       // fail closed: 403 / 502 propagate
        Map<String, Object> shared = new LinkedHashMap<>();
        try {
            List<Map<String, Object>> items = new ArrayList<>();
            for (DashboardRegistry.Entry e : registry.readStrict().values()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("key", e.key());
                m.put("title", e.title());
                m.put("version", e.version());
                m.put("state", e.held() ? "HELD" : "ACTIVE");
                if (e.held()) m.put("reason", e.heldCode() + ": " + e.heldReason());
                items.add(m);
            }
            shared.put("state", "READ");
            shared.put("items", items);
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.BAD_GATEWAY) throw e;
            shared.put("state", "NOT_STATED");
            shared.put("reason", e.getMessage());
            shared.put("items", List.of());
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("readAs", reader);
        out.put("scope", scope.kind());
        DashboardViewer.putScopeUnit(out, scope);
        out.put("shared", shared);
        out.put("personal", personal.list(reader).stream().map(this::personalItem).toList());
        return out;
    }

    @GetMapping("/shared/{key}")
    public Map<String, Object> shared(@PathVariable("key") String key,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "read a dashboard");
        DashboardRegistry.Entry e = registry.require(key);
        if (e.held()) throw e.refusal();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("key", e.key());
        out.put("version", e.version());
        out.put("title", e.title());
        out.put("description", e.payload().get("description"));
        out.put("widgets", e.payload().get("widgets"));
        out.put("source", "SHARED");
        putScope(out, reader);
        return out;
    }

    @GetMapping("/shared/{key}/widgets/{widgetId}")
    public Map<String, Object> sharedWidget(@PathVariable("key") String key, @PathVariable("widgetId") String widgetId,
                                            @RequestParam(value = "version", required = false) Integer version,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "run a dashboard widget");
        DashboardRegistry.Entry e = registry.require(key);
        if (e.held()) throw e.refusal();
        if (version != null && !version.equals(e.version())) {
            throw ApiException.conflict("DASHBOARD_DEFINITION_MOVED: the shared dashboard '" + key + "' is at version "
                    + e.version() + ", not " + version + "; reload the dashboard");
        }
        return viewer.run(reader, e.key(), e.version(), e.title(), widget(e.payload(), widgetId, key));
    }

    /** The designer's preview of ONE unsaved widget, as the reader. */
    @PostMapping("/widgets/preview")
    @SuppressWarnings("unchecked")
    public Map<String, Object> preview(@RequestBody(required = false) Map<String, Object> body,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "preview a dashboard widget");
        Object w = body == null ? null : body.get("widget");
        if (!(w instanceof Map<?, ?>)) throw ApiException.badRequest("widget is required");
        Map<String, Object> widget = (Map<String, Object>) w;
        List<String> problems = DashboardReferences.widgetAll("the widget", widget, datasets);
        if (!problems.isEmpty()) {
            throw ApiException.badRequest(DashboardRegistry.INVALID + ": " + HumanText.list(problems));
        }
        return viewer.run(reader, null, null, "Preview", widget);
    }

    /** The lint door: the structural policy and the reference check. Nothing is stored. */
    @PostMapping("/definitions/validate")
    @SuppressWarnings("unchecked")
    public Map<String, Object> validate(@RequestBody(required = false) Map<String, Object> body,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        viewer.requirePerson(actor, ProtectedAction.REPORT_DEFINE, "check a dashboard definition");
        Object p = body == null ? null : body.get("payload");
        if (!(p instanceof Map<?, ?>)) throw ApiException.badRequest("payload is required");
        Object rk = body.get("recordKey");
        String recordKey = rk == null ? "draft" : String.valueOf(rk);
        Map<String, Object> payload = (Map<String, Object>) p;
        List<String> problems = DashboardReferences.check(recordKey, payload, datasets);
        if (!problems.isEmpty()) {
            throw ApiException.badRequest(DashboardRegistry.INVALID + ": " + HumanText.list(problems));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("valid", true);
        out.put("widgets", ((List<?>) payload.get("widgets")).size());
        return out;
    }

    // ------------------------------------------------------------------ personal

    @GetMapping("/personal")
    public List<Map<String, Object>> personalList(@RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "list your dashboards");
        return personal.list(reader).stream().map(this::personalItem).toList();
    }

    @GetMapping("/personal/{key}")
    public Map<String, Object> personalOne(@PathVariable("key") String key,
                                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "read your dashboard");
        PersonalDashboard d = personal.require(reader, key);
        Map<String, Object> out = personalItem(d);
        out.put("description", d.getDefinition().get("description"));
        out.put("widgets", d.getDefinition().get("widgets"));
        out.put("definition", d.getDefinition());
        out.put("source", "PERSONAL");
        putScope(out, reader);
        return out;
    }

    @GetMapping("/personal/{key}/widgets/{widgetId}")
    public Map<String, Object> personalWidget(@PathVariable("key") String key,
                                              @PathVariable("widgetId") String widgetId,
                                              @RequestParam(value = "version", required = false) Integer version,
                                              @RequestParam(value = "sha", required = false) String sha,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "run a dashboard widget");
        PersonalDashboard d = personal.require(reader, key);
        List<String> problems = personal.problems(d);
        if (!problems.isEmpty()) {
            throw ApiException.conflict(DashboardRegistry.INVALID + ": your dashboard '" + key + "' is held, so "
                    + "none of its widgets is drawn: " + HumanText.list(problems) + ". Fix it and save it again.");
        }
        if (version != null && version != d.getVersion()) {
            throw ApiException.conflict("DASHBOARD_DEFINITION_MOVED: your dashboard '" + key + "' is at version "
                    + d.getVersion() + ", not " + version + "; reload the dashboard");
        }
        // A delete and a fresh save restart the version at 1, so the version alone does not name one definition:
        // the page also sends the definition's sha256, and a replaced dashboard is refused like a moved one.
        if (sha != null && !sha.equals(d.getDefinitionSha256())) {
            throw ApiException.conflict("DASHBOARD_DEFINITION_MOVED: your dashboard '" + key + "' was replaced "
                    + "since it was opened (another definition at version " + d.getVersion() + "); reload the dashboard");
        }
        return viewer.run(reader, key, d.getVersion(), d.getTitle(), widget(d.getDefinition(), widgetId, key));
    }

    @PutMapping("/personal/{key}")
    @SuppressWarnings("unchecked")
    public Map<String, Object> savePersonal(@PathVariable("key") String key,
                                            @RequestBody(required = false) Map<String, Object> body,
                                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "save a personal dashboard");
        if (body == null || !(body.get("definition") instanceof Map<?, ?> def)) {
            throw ApiException.badRequest("definition is required");
        }
        Map<String, Object> definition = new LinkedHashMap<>((Map<String, Object>) def);
        Object title = body.get("title");
        if (title != null && !definition.containsKey("title")) definition.put("title", title);
        Object bv = body.get("baseVersion");
        Integer baseVersion = null;
        if (bv != null) {
            if (!(bv instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())) {
                throw ApiException.badRequest("baseVersion must be a whole number");
            }
            baseVersion = n.intValue();
        }
        Object bs = body.get("baseSha256");
        if (bs != null && !(bs instanceof String)) throw ApiException.badRequest("baseSha256 must be text");
        PersonalDashboard d = personal.save(reader, key, definition, baseVersion, (String) bs);
        return personalItem(d);
    }

    @DeleteMapping("/personal/{key}")
    public Map<String, Object> deletePersonal(@PathVariable("key") String key,
                                              @RequestParam(value = "version", required = false) Integer version,
                                              @RequestParam(value = "sha", required = false) String sha,
                                              @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reader = viewer.requirePerson(actor, ProtectedAction.REPORT_RUN, "delete a personal dashboard");
        personal.delete(reader, key, version, sha);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("key", key);
        out.put("deleted", true);
        return out;
    }

    // ------------------------------------------------------------------ helpers

    private Map<String, Object> personalItem(PersonalDashboard d) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", d.getDashboardKey());
        m.put("title", d.getTitle());
        m.put("version", d.getVersion());
        List<String> problems = personal.problems(d);
        m.put("state", problems.isEmpty() ? "ACTIVE" : "HELD");
        if (!problems.isEmpty()) m.put("reason", DashboardRegistry.INVALID + ": " + HumanText.list(problems));
        m.put("definitionSha256", d.getDefinitionSha256());
        m.put("updatedAt", d.getUpdatedAt());
        return m;
    }

    /** The reader and their scope: a refusal (403) propagates; an unreadable own-book scope is stated as such. */
    private void putScope(Map<String, Object> out, String reader) {
        out.put("readAs", reader);
        try {
            ReportScope scope = viewer.scopeOf(reader);
            out.put("scope", scope.kind());
            DashboardViewer.putScopeUnit(out, scope);
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.BAD_GATEWAY) throw e;
            out.put("scope", null);
            out.put("scopeReason", e.getMessage());
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> widget(Map<String, Object> payload, String widgetId, String key) {
        for (Object o : payload.get("widgets") instanceof List<?> l ? l : List.of()) {
            if (o instanceof Map<?, ?> m && widgetId != null && widgetId.equals(m.get("id"))) {
                return (Map<String, Object>) m;
            }
        }
        throw ApiException.notFound("The dashboard '" + key + "' has no widget '" + widgetId + "'");
    }
}
