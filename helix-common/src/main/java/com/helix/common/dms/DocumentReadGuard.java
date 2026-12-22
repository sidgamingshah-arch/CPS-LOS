package com.helix.common.dms;

import com.helix.common.web.ApiException;

/**
 * A service's rule for who may read the stored documents of a subject type it guards (Theme P: the identity documents
 * of the individuals register carry the clear national ID, the name, the date of birth and a photograph). Without a
 * guard bean a service's DMS is unchanged. {@link DocumentReadGuards} applies every guard before a guarded document's
 * bytes (download, watermarked copy, protected export), its metadata or its integrity report and findings are served
 * ({@link DocumentController}, {@code DocumentIntegrityController}), refuses a listing that names a guarded subject
 * type, and leaves guarded documents the reader may not see out of any other listing.
 */
public interface DocumentReadGuard {

    /** True when this guard governs the documents of {@code subjectType}. */
    boolean guards(String subjectType);

    /**
     * Returns when {@code actor} may read a guarded document; otherwise throws the refusal (400 with no X-Actor, 403 for
     * a principal that is not a person or holds no role that reads these documents; when the roles cannot be read, the
     * RBAC posture's own refusal or a 5xx naming what could not be read, never a role verdict). {@code act} names the
     * read.
     */
    void requireReader(String subjectType, String actor, String act);

    /**
     * True when {@code actor} may read guarded documents of {@code subjectType}, false when the guard refuses THIS reader
     * (a listing filter). A refusal that is not a verdict on the reader is thrown instead (review d-r2-2): the RBAC
     * directory unreadable under the fail-closed posture ({@link ApiException#isPostureDeny()}) or any 5xx (an outage),
     * so a listing is refused with that reason rather than answered with the guarded documents silently left out.
     */
    default boolean mayRead(String subjectType, String actor) {
        try {
            requireReader(subjectType, actor, "listing documents");
            return true;
        } catch (ApiException e) {
            if (e.isPostureDeny() || e.getStatus().is5xxServerError()) throw e;
            return false;
        }
    }
}
