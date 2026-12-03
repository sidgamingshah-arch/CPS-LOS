package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.AiCamClient;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme A1, the memo template studio: the credit-memo formats AI CAM drafts with (templates, section prompts,
 * the reference code lists such as the request types), with their versions and states, the diff between two
 * versions and the impact of a change, and the governed acts on them (draft, submit for review, approve and
 * publish, reject, retire, roll back).
 *
 * <p>AI CAM already owns the versioned masters and their maker-checker; this service is CPS's governed door to
 * them. Every call is server to server with the named {@code X-Actor} (never the browser to {@code /aicam/**}).
 * A write needs a named person (400 without X-Actor, 403 for a system / AI principal) holding
 * {@link ProtectedAction#MEMO_TEMPLATE_GOVERN}; only then is the module told the person administers formats.
 * Maker-checker is checked here first (403 {@code forbiddenAutonomy}: the approver of a version is neither its
 * maker nor its submitter, the approver of a retirement not its proposer) and again by the module.</p>
 *
 * <p>No HTTP call is made while a DB transaction is open: the module call comes first, then one short audit
 * write.</p>
 */
@Service
public class AiCamStudioService {

    /** The master kinds a memo format is made of; every other AI CAM master is outside the studio. */
    public static final Set<String> TYPES = Set.of("templates", "prompts", "codelists");
    /** The reader name for a read with no named person: the module shows it published versions only. */
    static final String READER = "system.decision-service";

    private final AiCamClient module;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final String defaultTemplateKey;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private PersonGate personGate;

    public AiCamStudioService(AiCamClient module, ActorDirectory roles, AuditService audit,
                              PlatformTransactionManager txm,
                              @Value("${helix.aicam.template-key:ca-full-review}") String defaultTemplateKey) {
        this.module = module;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.defaultTemplateKey = defaultTemplateKey;
    }

    // ------------------------------------------------------------------ reads

    /** Whether this actor may govern memo formats (never throws for an unknown actor; an outage is false). */
    public boolean governs(String actor) {
        if (actor == null || actor.isBlank()) return false;
        try {
            Set<String> held = roles.rolesFor(actor.strip());
            if (held == null) return false;
            Set<String> allowed = roles.allowedRolesFor(ProtectedAction.MEMO_TEMPLATE_GOVERN);
            return held.stream().anyMatch(allowed::contains);
        } catch (Exception e) {
            return false;
        }
    }

    public Map<String, Object> catalog(String actorHeader) {
        String actor = reader(actorHeader);
        boolean gov = governs(actorHeader);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("actor", actor);
        out.put("governs", gov);
        out.put("governRoles", List.copyOf(roles.allowedRolesFor(ProtectedAction.MEMO_TEMPLATE_GOVERN)));
        out.put("defaultTemplateKey", defaultTemplateKey);
        for (String t : List.of("templates", "prompts", "codelists")) {
            out.put(t, module.studioRead("/api/masters/" + t, null, actor, gov));
        }
        out.put("requestTypes", requestTypes(actorHeader));
        out.put("statement", "Memo formats are AI CAM's versioned masters. A change is drafted, submitted, and "
                + "published only when a second person approves it; retiring a format is approved the same way. "
                + "No format change moves a figure of record: figures are CPS's, quoted verbatim.");
        return out;
    }

    public Object list(String type, String actorHeader) {
        return module.studioRead("/api/masters/" + type(type), null, reader(actorHeader), governs(actorHeader));
    }

    public Object item(String type, String key, String actorHeader) {
        return module.studioRead("/api/masters/" + type(type) + "/" + slug(key), null, reader(actorHeader),
                governs(actorHeader));
    }

    public Object version(String type, String key, int no, String actorHeader) {
        return module.studioRead("/api/masters/" + type(type) + "/" + slug(key) + "/versions/" + no, null,
                reader(actorHeader), governs(actorHeader));
    }

    public Object diff(String type, String key, int from, int to, String actorHeader) {
        return module.studioRead("/api/masters/" + type(type) + "/" + slug(key) + "/diff",
                Map.of("from", String.valueOf(from), "to", String.valueOf(to)), reader(actorHeader),
                governs(actorHeader));
    }

    public Object impact(String type, String key, Integer version, String actorHeader) {
        Map<String, String> q = new LinkedHashMap<>();
        if (version != null) q.put("version", String.valueOf(version));
        return module.studioRead("/api/masters/" + type(type) + "/" + slug(key) + "/impact", q,
                reader(actorHeader), governs(actorHeader));
    }

    /**
     * The request types (AI CAM's review_type code list) and, for each, the template a memo of that type is
     * drafted with today: the module's own selection and its basis (REQUEST_TYPE, or a general fallback).
     */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> requestTypes(String actorHeader) {
        String actor = reader(actorHeader);
        Map<String, Object> list = module.publishedCodelist("review_type", actor);
        List<Map<String, Object>> out = new ArrayList<>();
        Object entries = list.get("entries");
        if (entries instanceof List<?> l) {
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> e)) continue;
                String code = String.valueOf(e.get("code"));
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("code", code);
                row.put("label", e.get("label"));
                try {
                    Map<String, Object> sel = module.selectTemplate(code, "", "", defaultTemplateKey, actor);
                    row.put("templateKey", sel.get("key"));
                    row.put("templateVersion", sel.get("version"));
                    row.put("templateName", sel.get("name"));
                    row.put("basis", sel.get("basis"));
                } catch (ApiException ex) {
                    row.put("templateKey", null);
                    row.put("basis", "NOT_SELECTABLE");
                    row.put("reason", ex.getMessage());
                }
                out.add(row);
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ governed acts

    public Object createItem(String type, Map<String, Object> body, String actorHeader) {
        String actor = gate(actorHeader, "creating a memo format master");
        String key = slug(body == null ? null : String.valueOf(body.get("key")));
        Object payload = body == null ? null : body.get("payload");
        if (!(payload instanceof Map<?, ?>)) throw ApiException.badRequest("payload (an object) is required");
        String note = note(body);
        Map<String, Object> req = new LinkedHashMap<>();
        req.put("key", key);
        req.put("payload", payload);
        req.put("change_note", note);
        Object r = module.studioWrite("/api/masters/" + type(type), req, actor);
        record(actor, "MEMO_FORMAT_DRAFTED", type, key, 1, "Drafted new " + singular(type) + " '" + key + "' v1"
                + " for review: " + note, Map.of("changeNote", note));
        return r;
    }

    public Object createVersion(String type, String key, Map<String, Object> body, String actorHeader) {
        String actor = gate(actorHeader, "drafting a memo format version");
        Object payload = body == null ? null : body.get("payload");
        if (!(payload instanceof Map<?, ?>)) throw ApiException.badRequest("payload (an object) is required");
        String note = note(body);
        Map<String, Object> req = new LinkedHashMap<>();
        req.put("payload", payload);
        req.put("change_note", note);
        Object r = module.studioWrite("/api/masters/" + type(type) + "/" + slug(key) + "/versions", req, actor);
        Integer no = versionNo(r);
        record(actor, "MEMO_FORMAT_DRAFTED", type, key, no, "Drafted " + singular(type) + " '" + key + "' v" + no
                + ": " + note, Map.of("changeNote", note));
        return r;
    }

    public Object submit(String type, String key, int no, String actorHeader) {
        String actor = gate(actorHeader, "submitting a memo format for review");
        Object r = module.studioWrite(path(type, key) + "/versions/" + no + "/submit", Map.of(), actor);
        record(actor, "MEMO_FORMAT_SUBMITTED", type, key, no, "Submitted " + singular(type) + " '" + key + "' v"
                + no + " for review", Map.of());
        return r;
    }

    @SuppressWarnings("unchecked")
    public Object approve(String type, String key, int no, String actorHeader) {
        String actor = gate(actorHeader, "approving a memo format");
        Object v = module.studioRead(path(type, key) + "/versions/" + no, null, actor, true);
        if (v instanceof Map<?, ?> m) {
            for (String who : List.of("created_by", "submitted_by")) {
                Object w = m.get(who);
                if (w != null && actor.equalsIgnoreCase(String.valueOf(w))) {
                    throw ApiException.forbiddenAutonomy("'" + actor + "' " + ("created_by".equals(who)
                            ? "drafted" : "submitted") + " " + singular(type) + " '" + key + "' v" + no
                            + "; a different person approves it (maker-checker)");
                }
            }
        }
        Map<String, Object> impact = null;
        try {
            Object imp = module.studioRead(path(type, key) + "/impact", Map.of("version", String.valueOf(no)),
                    actor, true);
            if (imp instanceof Map<?, ?> im) impact = (Map<String, Object>) im;
        } catch (ApiException ignored) {
            // the impact report is shown to the approver on screen; its absence here does not block the act
        }
        Object r = module.studioWrite(path(type, key) + "/versions/" + no + "/approve", Map.of(), actor);
        Map<String, Object> d = new LinkedHashMap<>();
        if (v instanceof Map<?, ?> m) {
            d.put("maker", m.get("created_by"));
            d.put("submitter", m.get("submitted_by"));
        }
        if (impact != null) {
            d.put("impactBlocking", impact.get("blocking") instanceof List<?> l ? l.size() : 0);
            d.put("impactAffected", impact.get("affected") instanceof List<?> l ? l.size() : 0);
        }
        record(actor, "MEMO_FORMAT_PUBLISHED", type, key, no, "Approved and published " + singular(type) + " '"
                + key + "' v" + no, d);
        return r;
    }

    public Object reject(String type, String key, int no, Map<String, Object> body, String actorHeader) {
        String actor = gate(actorHeader, "rejecting a memo format");
        String reason = reason(body, "a rejection needs a reason");
        Object r = module.studioWrite(path(type, key) + "/versions/" + no + "/reject", Map.of("reason", reason), actor);
        record(actor, "MEMO_FORMAT_REJECTED", type, key, no, "Rejected " + singular(type) + " '" + key + "' v" + no
                + ": " + reason, Map.of("reason", reason));
        return r;
    }

    public Object retire(String type, String key, Map<String, Object> body, String actorHeader) {
        String actor = gate(actorHeader, "proposing to retire a memo format");
        String reason = reason(body, "a retirement needs a reason");
        Object r = module.studioWrite(path(type, key) + "/retire", Map.of("reason", reason), actor);
        record(actor, "MEMO_FORMAT_RETIRE_PROPOSED", type, key, versionNo(r), "Proposed retiring "
                + singular(type) + " '" + key + "': " + reason, Map.of("reason", reason));
        return r;
    }

    @SuppressWarnings("unchecked")
    public Object approveRetire(String type, String key, String actorHeader) {
        String actor = gate(actorHeader, "approving a memo format retirement");
        Object item = module.studioRead(path(type, key), null, actor, true);
        if (item instanceof Map<?, ?> m && m.get("versions") instanceof List<?> vs) {
            for (Object o : vs) {
                if (o instanceof Map<?, ?> v && v.get("retire_requested_by") != null
                        && actor.equalsIgnoreCase(String.valueOf(v.get("retire_requested_by")))) {
                    throw ApiException.forbiddenAutonomy("'" + actor + "' proposed retiring " + singular(type) + " '"
                            + key + "'; a different person approves it (maker-checker)");
                }
            }
        }
        Object r = module.studioWrite(path(type, key) + "/retire/approve", Map.of(), actor);
        record(actor, "MEMO_FORMAT_RETIRED", type, key, versionNo(r), "Approved retiring " + singular(type) + " '"
                + key + "'", Map.of());
        return r;
    }

    public Object cancelRetire(String type, String key, String actorHeader) {
        String actor = gate(actorHeader, "withdrawing a memo format retirement");
        Object r = module.studioWrite(path(type, key) + "/retire/cancel", Map.of(), actor);
        record(actor, "MEMO_FORMAT_RETIRE_CANCELLED", type, key, versionNo(r), "Withdrew the proposal to retire "
                + singular(type) + " '" + key + "'", Map.of());
        return r;
    }

    public Object rollback(String type, String key, int no, String actorHeader) {
        String actor = gate(actorHeader, "rolling back a memo format");
        Object r = module.studioWrite(path(type, key) + "/versions/" + no + "/rollback", Map.of(), actor);
        Integer created = versionNo(r);
        record(actor, "MEMO_FORMAT_ROLLED_BACK", type, key, created, "Drafted " + singular(type) + " '" + key
                + "' v" + created + " from v" + no + " (a rollback is a new draft; it publishes only when a second "
                + "person approves it)", Map.of("sourceVersion", no));
        return r;
    }

    // ------------------------------------------------------------------ helpers

    private String gate(String actorHeader, String act) {
        String actor = AiCamMemoService.requireActor(actorHeader, act + " is a named person's act");
        if (personGate != null) personGate.requirePerson(actor, act);
        roles.require(actor, ProtectedAction.MEMO_TEMPLATE_GOVERN);
        return actor;
    }

    private static String reader(String actorHeader) {
        return actorHeader == null || actorHeader.isBlank() ? READER : actorHeader.strip();
    }

    static String type(String type) {
        if (type == null || !TYPES.contains(type)) {
            throw ApiException.notFound("the memo studio governs templates, prompts and codelists, not '" + type + "'");
        }
        return type;
    }

    private static String slug(String key) {
        if (key == null || !key.matches("[a-z0-9][a-z0-9_-]{0,79}")) {
            throw ApiException.badRequest("a master key is a lowercase slug (a-z, 0-9, '-', '_')");
        }
        return key;
    }

    private static String path(String type, String key) {
        return "/api/masters/" + type(type) + "/" + slug(key);
    }

    private static String singular(String type) {
        return switch (type) {
            case "templates" -> "template";
            case "prompts" -> "prompt";
            default -> "code list";
        };
    }

    private static String note(Map<String, Object> body) {
        Object n = body == null ? null : body.get("changeNote");
        String s = n == null ? "" : String.valueOf(n).strip();
        if (s.isEmpty()) throw ApiException.badRequest("changeNote is required: say what the change is and why");
        return s.length() > 1000 ? s.substring(0, 1000) : s;
    }

    private static String reason(Map<String, Object> body, String why) {
        Object n = body == null ? null : body.get("reason");
        String s = n == null ? "" : String.valueOf(n).strip();
        if (s.length() < 3) throw ApiException.badRequest(why);
        return s.length() > 500 ? s.substring(0, 500) : s;
    }

    private static Integer versionNo(Object r) {
        if (r instanceof Map<?, ?> m) {
            if (m.get("version_no") instanceof Number n) return n.intValue();
            if (m.get("versions") instanceof List<?> l && !l.isEmpty() && l.get(l.size() - 1) instanceof Map<?, ?> v
                    && v.get("version_no") instanceof Number n) {
                return n.intValue();
            }
        }
        return null;
    }

    private void record(String actor, String event, String type, String key, Integer version, String message,
                        Map<String, Object> extra) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("module", "ai-cam");
        d.put("masterType", singular(type));
        d.put("key", key);
        d.put("version", version);
        d.putAll(extra);
        tx.executeWithoutResult(st -> audit.human(actor, event, "AiCamMaster", singular(type) + ":" + key, message, d));
    }
}
