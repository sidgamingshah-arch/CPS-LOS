package com.helix.common.dms;

/**
 * A service's rule for who may read the stored documents of a subject type it guards (Theme P: the identity documents
 * of the individuals register carry the clear national ID, the name, the date of birth and a photograph). Without a
 * guard bean a service's DMS is unchanged. {@link DocumentController} consults every guard before it serves a guarded
 * document's bytes (download, watermarked copy, protected export) or its metadata, and leaves guarded documents the
 * reader may not see out of a listing.
 */
public interface DocumentReadGuard {

    /** True when this guard governs the documents of {@code subjectType}. */
    boolean guards(String subjectType);

    /**
     * Returns when {@code actor} may read a guarded document; otherwise throws the refusal (400 with no X-Actor, 403 for
     * a principal that is not a person or holds no role that reads these documents). {@code act} names the read.
     */
    void requireReader(String subjectType, String actor, String act);

    /** True when {@code actor} may read guarded documents of {@code subjectType}; never throws (a listing filter). */
    default boolean mayRead(String subjectType, String actor) {
        try {
            requireReader(subjectType, actor, "listing documents");
            return true;
        } catch (RuntimeException e) {
            return false;
        }
    }
}
