package com.helix.config.service;

import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.lang.ShippedLanguage;
import com.helix.common.policy.ReasonCodes;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.LanguageDefaultSwitch;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.LanguageDefaultSwitchRepository;
import com.helix.config.repo.MasterRecordRepository;
import com.helix.config.security.AccessAdminAuthority;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeSet;

/**
 * Theme O week 4 (BDB w4 lane c): the default-language switch — the ONE act that changes which governed language is
 * the platform's DEFAULT (what a person with no preference sees and what a counterparty whose preference names no
 * language is written to). The shipped language (the code's own text, {@link ShippedLanguage}) never changes.
 *
 * <p>A person holding {@link ProtectedAction#LANGUAGE_DEFAULT_SWITCH} requests it with a reason; the request pins both
 * LANGUAGE records' versions and states the target's coverage (shown, never a gate). A DIFFERENT person holding the
 * action approves — both records move in one transaction through {@link MasterDataService#applyLanguageDefaultSwitch}
 * — or rejects it. Request, approve and reject take the {@code master-records} lock FIRST (the generic master acts'
 * lock, so no LANGUAGE approval interleaves), and the unique partial index {@code ux_language_default_switch_pending}
 * keeps at most one PENDING switch on both lines.
 */
@Service
public class LanguageDefaultSwitchService {

    public static final String PENDING = "PENDING";
    public static final String APPLIED = "APPLIED";
    public static final String REJECTED = "REJECTED";
    public static final int MIN_REASON = 10;

    private static final String LANGUAGE = LanguageMasterValidator.LANGUAGE;
    private static final String RECORD_PENDING = "PENDING_APPROVAL";

    private final LanguageDefaultSwitchRepository repo;
    private final MasterDataService masters;
    private final MasterRecordRepository records;
    private final AccessAdminAuthority people;
    private final KeyedLock keyedLock;
    private final AuditService audit;

    public LanguageDefaultSwitchService(LanguageDefaultSwitchRepository repo, MasterDataService masters,
                                        MasterRecordRepository records, AccessAdminAuthority people, KeyedLock keyedLock,
                                        AuditService audit) {
        this.repo = repo;
        this.masters = masters;
        this.records = records;
        this.people = people;
        this.keyedLock = keyedLock;
        this.audit = audit;
    }

    /** The current default, the coverage of every active language, and every switch, newest first. */
    @Transactional(readOnly = true)
    public Map<String, Object> list() {
        Map<String, Object> out = new LinkedHashMap<>();
        MasterRecord def = currentDefault();
        Map<String, Object> cur = new LinkedHashMap<>();
        cur.put("language", def == null ? "NOT_STATED" : def.getRecordKey());
        cur.put("version", def == null ? null : def.getVersion());
        cur.put("shipped", ShippedLanguage.CODE);
        out.put("current", cur);
        List<Map<String, Object>> langs = new ArrayList<>();
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.FALSE.equals(p.get("active"))) continue;
            Map<String, Object> l = new LinkedHashMap<>();
            l.put("language", r.getRecordKey());
            l.put("label", p.get("label"));
            l.put("version", r.getVersion());
            l.put("default", Boolean.TRUE.equals(p.get("default")));
            l.put("coverage", coverage(r.getRecordKey()));
            langs.add(l);
        }
        out.put("languages", langs);
        out.put("switches", repo.findAllByOrderByIdDesc().stream().map(this::view).toList());
        return out;
    }

    /** Requests a switch to {@code to}. 400 no actor / short reason; 403 not a person or no role; 409 the refusals. */
    @Transactional
    public Map<String, Object> request(String actor, Map<String, Object> body) {
        keyedLock.lock("master-records", "all");
        String a = people.require(actor, ProtectedAction.LANGUAGE_DEFAULT_SWITCH, "request a default-language switch");
        String to = str(body == null ? null : body.get("to")).toLowerCase(Locale.ROOT);
        String reason = str(body == null ? null : body.get("reason"));
        if (to.isEmpty()) throw ApiException.badRequest("to is required: the language that becomes the default");
        if (reason.length() < MIN_REASON) {
            throw ApiException.badRequest("reason is required: at least " + MIN_REASON + " characters saying why the"
                    + " default language changes");
        }
        if (reason.length() > 500) throw ApiException.badRequest("reason is at most 500 characters");
        MasterRecord target = activeLanguage(to);
        if (target == null) {
            throw ApiException.conflict("LANGUAGE_NOT_ACTIVE: '" + to + "' is not an active Language (active: "
                    + String.join(", ", activeCodes()) + ")");
        }
        MasterRecord from = currentDefault();
        if (from == null) throw ApiException.conflict("LANGUAGE_NOT_ACTIVE: no active Language is the default today");
        if (from.getRecordKey().equalsIgnoreCase(to)) {
            throw ApiException.conflict("LANGUAGE_ALREADY_DEFAULT: '" + to + "' is already the default language");
        }
        if (!repo.findByStatus(PENDING).isEmpty()) {
            LanguageDefaultSwitch p = repo.findByStatus(PENDING).get(0);
            throw ApiException.conflict("LANGUAGE_SWITCH_PENDING: switch " + p.getId() + " (" + p.getFromLanguage()
                    + " to " + p.getToLanguage() + ", requested by " + p.getRequestedBy() + ") is still pending —"
                    + " approve or reject it first");
        }
        requireNoPendingRecords(from.getRecordKey(), target.getRecordKey());
        LanguageDefaultSwitch s = new LanguageDefaultSwitch();
        s.setFromLanguage(from.getRecordKey());
        s.setToLanguage(target.getRecordKey());
        s.setFromVersion(from.getVersion());
        s.setToVersion(target.getVersion());
        s.setReason(reason);
        s.setStatus(PENDING);
        s.setRequestedBy(a);
        s.setRequestedAt(Instant.now());
        s = repo.save(s);
        Map<String, Object> cov = coverage(target.getRecordKey());
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("switchId", s.getId());
        d.put("from", s.getFromLanguage());
        d.put("fromVersion", s.getFromVersion());
        d.put("to", s.getToLanguage());
        d.put("toVersion", s.getToVersion());
        d.put("reason", reason);
        d.put("coverage", cov);
        audit.human(a, "LANGUAGE_DEFAULT_SWITCH_REQUESTED", "LanguageDefaultSwitch", String.valueOf(s.getId()),
                a + " asked to make " + s.getToLanguage() + " the default language instead of " + s.getFromLanguage()
                        + " — " + reason, d);
        Map<String, Object> out = view(s);
        out.put("coverage", cov);
        return out;
    }

    /** Approves switch {@code id}: both LANGUAGE records move in this one transaction. */
    @Transactional
    public Map<String, Object> approve(long id, String actor, Map<String, Object> body) {
        keyedLock.lock("master-records", "all");
        String a = people.require(actor, ProtectedAction.LANGUAGE_DEFAULT_SWITCH, "approve a default-language switch");
        LanguageDefaultSwitch s = pending(id, a, "approve");
        MasterRecord from = activeLanguage(s.getFromLanguage());
        MasterRecord to = activeLanguage(s.getToLanguage());
        List<String> moved = new ArrayList<>();
        if (from == null || from.getVersion() != s.getFromVersion().intValue()
                || !Boolean.TRUE.equals(from.getPayload() == null ? null : from.getPayload().get("default"))) {
            moved.add(s.getFromLanguage() + " (pinned v" + s.getFromVersion() + ", now "
                    + (from == null ? "not active" : "v" + from.getVersion()) + ")");
        }
        if (to == null || to.getVersion() != s.getToVersion().intValue()) {
            moved.add(s.getToLanguage() + " (pinned v" + s.getToVersion() + ", now "
                    + (to == null ? "not active" : "v" + to.getVersion()) + ")");
        }
        if (!moved.isEmpty()) {
            throw ApiException.conflict("LANGUAGE_SWITCH_STALE: the Language record of " + HumanText.list(moved)
                    + " moved since the switch was requested — nothing changed; reject it and request again");
        }
        requireNoPendingRecords(s.getFromLanguage(), s.getToLanguage());
        String comment = str(body == null ? null : body.get("comment"));
        List<MasterRecord> applied = masters.applyLanguageDefaultSwitch(from, to, s.getRequestedBy(), a, s.getId(),
                comment);
        s.setStatus(APPLIED);
        s.setDecidedBy(a);
        s.setDecidedAt(Instant.now());
        s.setDecisionComment(comment.isEmpty() ? null : clip(comment));
        repo.save(s);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("switchId", s.getId());
        d.put("from", s.getFromLanguage());
        d.put("to", s.getToLanguage());
        d.put("requestedBy", s.getRequestedBy());
        d.put("records", applied.stream().map(r -> r.getRecordKey() + " v" + r.getVersion()).toList());
        audit.human(a, "LANGUAGE_DEFAULT_SWITCH_APPLIED", "LanguageDefaultSwitch", String.valueOf(s.getId()),
                a + " approved making " + s.getToLanguage() + " the default language instead of "
                        + s.getFromLanguage(), d);
        return view(s);
    }

    /** Rejects switch {@code id}; nothing moves. A comment of at least {@value #MIN_REASON} characters is required. */
    @Transactional
    public Map<String, Object> reject(long id, String actor, Map<String, Object> body) {
        keyedLock.lock("master-records", "all");
        String a = people.require(actor, ProtectedAction.LANGUAGE_DEFAULT_SWITCH, "reject a default-language switch");
        String comment = str(body == null ? null : body.get("comment"));
        if (comment.length() < MIN_REASON) {
            throw ApiException.badRequest("comment is required: at least " + MIN_REASON + " characters saying why the"
                    + " switch is rejected");
        }
        LanguageDefaultSwitch s = pending(id, a, "reject");
        s.setStatus(REJECTED);
        s.setDecidedBy(a);
        s.setDecidedAt(Instant.now());
        s.setDecisionComment(clip(comment));
        repo.save(s);
        audit.human(a, "LANGUAGE_DEFAULT_SWITCH_REJECTED", "LanguageDefaultSwitch", String.valueOf(s.getId()),
                a + " rejected making " + s.getToLanguage() + " the default language — " + comment,
                Map.of("switchId", s.getId(), "from", s.getFromLanguage(), "to", s.getToLanguage(),
                        "requestedBy", s.getRequestedBy()));
        return view(s);
    }

    // ------------------------------------------------------------------ helpers

    private LanguageDefaultSwitch pending(long id, String actor, String act) {
        LanguageDefaultSwitch s = repo.findById(id)
                .orElseThrow(() -> ApiException.notFound("No default-language switch " + id));
        if (actor.equalsIgnoreCase(s.getRequestedBy())) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' requested switch " + id + ": a different person must "
                    + act + " it (segregation of duties)");
        }
        if (!PENDING.equals(s.getStatus())) {
            throw ApiException.conflict("LANGUAGE_SWITCH_NOT_PENDING: switch " + id + " is " + s.getStatus()
                    + (s.getDecidedBy() == null ? "" : " (decided by " + s.getDecidedBy() + ")"));
        }
        return s;
    }

    private void requireNoPendingRecords(String... codes) {
        List<String> held = new ArrayList<>();
        for (String c : codes) {
            for (MasterRecord r : records.findByMasterTypeAndRecordKeyOrderByVersionDesc(LANGUAGE, c)) {
                if (RECORD_PENDING.equals(r.getStatus())) held.add(c + " v" + r.getVersion() + " (record " + r.getId() + ")");
            }
        }
        if (!held.isEmpty()) {
            throw ApiException.conflict("LANGUAGE_SWITCH_PENDING_RECORDS: a Language record awaits approval for "
                    + HumanText.list(held) + " — approve or reject it first, so the switch moves the records of record");
        }
    }

    private MasterRecord activeLanguage(String code) {
        if (code == null || code.isBlank()) return null;
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            if (!code.strip().equalsIgnoreCase(r.getRecordKey())) continue;
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            return Boolean.FALSE.equals(p.get("active")) ? null : r;
        }
        return null;
    }

    private MasterRecord currentDefault() {
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.TRUE.equals(p.get("default")) && !Boolean.FALSE.equals(p.get("active"))) return r;
        }
        return null;
    }

    private List<String> activeCodes() {
        List<String> out = new ArrayList<>();
        for (MasterRecord r : masters.listActive(LANGUAGE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (!Boolean.FALSE.equals(p.get("active"))) out.add(r.getRecordKey());
        }
        return out;
    }

    /**
     * What a language holds for the screens and the customer: its UI_TRANSLATION entries, which applicant templates have
     * a version in it, and which reason codes lack a customer text in it. Stated, never a gate. The shipped language is
     * the code's own text: covered by definition.
     */
    private Map<String, Object> coverage(String lang) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (ShippedLanguage.is(lang)) {
            out.put("basis", "SHIPPED");
            return out;
        }
        out.put("basis", "GOVERNED");
        int entries = 0;
        List<String> namespaces = new ArrayList<>();
        for (MasterRecord r : masters.listActive(LanguageMasterValidator.UI_TRANSLATION)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.FALSE.equals(p.get("active")) || !lang.equalsIgnoreCase(str(p.get("language")))) continue;
            namespaces.add(str(p.get("namespace")));
            if (p.get("entries") instanceof Map<?, ?> e) entries += e.size();
        }
        out.put("uiTranslationEntries", entries);
        out.put("uiNamespaces", namespaces.stream().sorted().toList());
        TreeSet<String> present = new TreeSet<>();
        TreeSet<String> missing = new TreeSet<>();
        TreeSet<String> held = new TreeSet<>();
        for (MasterRecord r : masters.listActive(LanguageMasterValidator.EMAIL_TEMPLATE)) {
            if (r.getRecordKey() != null) held.add(r.getRecordKey().toUpperCase(Locale.ROOT));
        }
        String suffix = "_" + lang.toUpperCase(Locale.ROOT);
        for (String k : held) {
            if (!k.endsWith("_APPLICANT")) continue;
            if (held.contains(k + suffix)) present.add(k + suffix);
            else missing.add(k + suffix);
        }
        out.put("applicantTemplatesPresent", List.copyOf(present));
        out.put("applicantTemplatesMissing", List.copyOf(missing));
        List<String> without = new ArrayList<>();
        for (MasterRecord r : masters.listActive(ReasonCodes.DECLINE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.FALSE.equals(p.get("active"))) continue;
            Object texts = p.get("customerTexts");
            if (!(texts instanceof Map<?, ?> t) || !(t.get(lang) instanceof String x) || x.isBlank()) {
                without.add(r.getRecordKey());
            }
        }
        out.put("reasonCodesWithoutCustomerText", without.stream().sorted().toList());
        return out;
    }

    private Map<String, Object> view(LanguageDefaultSwitch s) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", s.getId());
        out.put("from", s.getFromLanguage());
        out.put("fromVersion", s.getFromVersion());
        out.put("to", s.getToLanguage());
        out.put("toVersion", s.getToVersion());
        out.put("reason", s.getReason());
        out.put("status", s.getStatus());
        out.put("requestedBy", s.getRequestedBy());
        out.put("requestedAt", s.getRequestedAt());
        if (s.getDecidedBy() != null) {
            out.put("decidedBy", s.getDecidedBy());
            out.put("decidedAt", s.getDecidedAt());
        }
        if (s.getDecisionComment() != null) out.put("decisionComment", s.getDecisionComment());
        return out;
    }

    private static String str(Object o) {
        return o == null ? "" : String.valueOf(o).strip();
    }

    private static String clip(String s) {
        return s.length() <= 500 ? s : s.substring(0, 500);
    }
}
