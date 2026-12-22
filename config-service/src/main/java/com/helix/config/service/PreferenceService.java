package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.entity.UserPreference;
import com.helix.config.repo.UserPreferenceRepository;
import com.helix.config.security.AccessAdminAuthority;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Theme O (BDB week 3, lane c): a person's own UI language. No path names another actor: {@code /me} reads and writes
 * the caller's own row (the X-Actor the gateway validated in a secure mode). Writing is a named person's act
 * ({@link AccessAdminAuthority#requirePerson}), the language must be an ACTIVE {@code LANGUAGE}, and the upsert is
 * serialised per actor ({@link #LOCK} first in the transaction, plus {@code uq_user_preferences_actor} on both
 * migration lines), audited {@code USER_LANGUAGE_SET}. The direction comes from the LANGUAGE record, never the code.
 */
@Service
public class PreferenceService {

    public static final String LOCK = KeyedLock.register("user-preference");
    public static final String EVENT = "USER_LANGUAGE_SET";

    private final UserPreferenceRepository repo;
    private final MasterDataService masters;
    private final AccessAdminAuthority people;
    private final KeyedLock keyedLock;
    private final AuditService audit;

    public PreferenceService(UserPreferenceRepository repo, MasterDataService masters, AccessAdminAuthority people,
                             KeyedLock keyedLock, AuditService audit) {
        this.repo = repo;
        this.masters = masters;
        this.people = people;
        this.keyedLock = keyedLock;
        this.audit = audit;
    }

    /** The caller's language: their own row ({@code USER}) or the platform default ({@code DEFAULT}). */
    @Transactional(readOnly = true)
    public Map<String, Object> me(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required: a preference is the caller's own");
        String a = ActorIdentity.canonicalise(actor);
        LanguageMasterValidator languages = new LanguageMasterValidator(masters);
        UserPreference row = repo.findByActor(a).orElse(null);
        if (row != null) {
            Map<String, Object> rec = languages.activeLanguage(row.getLanguage()).orElse(null);
            // A language retired since it was chosen reads as the default, stated as such (the row is kept).
            if (rec != null) return view(a, row.getLanguage(), rec, "USER");
        }
        String def = defaultCode();
        return view(a, def, def == null ? Map.of() : languages.activeLanguage(def).orElse(Map.of()), "DEFAULT");
    }

    /** Sets the caller's own language. 400 no actor / not an active language; 403 not a person. */
    @Transactional
    public Map<String, Object> set(String actor, Map<String, Object> body) {
        // The lock is the FIRST statement: two concurrent PUTs for one actor serialise; the second updates the row.
        String raw = actor == null ? "" : actor;
        keyedLock.lock(LOCK, ActorIdentity.isAbsent(raw) ? "" : ActorIdentity.canonicalise(raw));
        String a = people.requirePerson(actor, "setting a language preference");
        Object v = body == null ? null : body.get("language");
        String lang = v == null ? "" : String.valueOf(v).strip().toLowerCase(Locale.ROOT);
        LanguageMasterValidator languages = new LanguageMasterValidator(masters);
        Map<String, Object> rec = languages.activeLanguage(lang).orElseThrow(() -> ApiException.badRequest(
                "language '" + (v == null ? "" : v) + "' is not an active Language (active: "
                        + String.join(", ", languages.activeCodes()) + ")"));
        UserPreference row = repo.findByActor(a).orElse(null);
        String before = row == null ? null : row.getLanguage();
        if (row == null) {
            row = new UserPreference();
            row.setActor(a);
        }
        row.setLanguage(lang);
        row.setUpdatedAt(Instant.now());
        row.setUpdatedBy(a);
        repo.save(row);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("language", lang);
        d.put("previous", before == null ? "NOT_STATED" : before);
        audit.human(a, EVENT, "UserPreference", a, a + " set their language to " + lang, d);
        return view(a, lang, rec, "USER");
    }

    private String defaultCode() {
        for (MasterRecord r : masters.listActive(LanguageMasterValidator.LANGUAGE)) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            if (Boolean.TRUE.equals(p.get("default")) && !Boolean.FALSE.equals(p.get("active"))) return r.getRecordKey();
        }
        return null;
    }

    private static Map<String, Object> view(String actor, String lang, Map<String, Object> rec, String source) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("actor", actor);
        out.put("language", lang == null ? "NOT_STATED" : lang);
        out.put("direction", rec.get("direction") == null ? "ltr" : rec.get("direction"));
        out.put("source", source);
        return out;
    }
}
