package com.helix.common.dms;

import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.function.Predicate;

/**
 * The one place a service's {@link DocumentReadGuard}s are applied, for the DMS reads ({@link DocumentController}) and
 * the document-integrity reads beside them ({@code DocumentIntegrityController}; review d-r2-1: an integrity report
 * carries the filename and its findings' evidence, which can quote the text drawn on an identity document's page):
 * <ul>
 *   <li>a direct read of a guarded document is refused unless every guard of its subject type admits the reader;</li>
 *   <li>a listing that names a guarded subject type is refused the same way;</li>
 *   <li>any other listing leaves out the guarded rows the reader may not read ({@link DocumentReadGuard#mayRead}: an
 *       RBAC posture refusal or an outage refuses the listing instead).</li>
 * </ul>
 * With no guard bean nothing is read and every answer is unchanged. Every method reads the RBAC directory, so a caller
 * runs it outside any transaction.
 */
@Component
public class DocumentReadGuards {

    private final ObjectProvider<DocumentReadGuard> guards;
    private final StoredDocumentRepository stored;

    public DocumentReadGuards(ObjectProvider<DocumentReadGuard> guards, StoredDocumentRepository stored) {
        this.guards = guards;
        this.stored = stored;
    }

    /** True when this service holds no guard (every read is unguarded). */
    public boolean none() {
        return guards.orderedStream().findAny().isEmpty();
    }

    /** True when some guard governs {@code subjectType} (a pure check: nothing is read). */
    public boolean guarded(String subjectType) {
        return !guardsFor(subjectType).isEmpty();
    }

    /**
     * Every guard of the stored document's subject type admits the reader, or the refusal is thrown. A document that
     * does not exist passes here: the read that follows answers for it exactly as it did before (404, or its own gate).
     */
    public void requireDocument(Long storedDocumentId, String actor, String act) {
        if (storedDocumentId == null || none()) return;
        String type = stored.findById(storedDocumentId).map(StoredDocument::getSubjectType).orElse(null);
        requireSubjectType(type, actor, act);
    }

    /** Every guard of {@code subjectType} admits the reader, or the refusal is thrown; an unguarded type passes. */
    public void requireSubjectType(String subjectType, String actor, String act) {
        if (subjectType == null || subjectType.isBlank()) return;
        for (DocumentReadGuard g : guardsFor(subjectType)) g.requireReader(subjectType, actor, act);
    }

    /** True when the reader may read rows of {@code subjectType}: an unguarded type always; a guarded one per its guards. */
    public boolean mayRead(String subjectType, String actor) {
        return guardsFor(subjectType).stream().allMatch(g -> g.mayRead(subjectType, actor));
    }

    /** {@code rows} without the guarded ones the reader may not read (each subject type decided once). */
    public <T> List<T> readable(List<T> rows, Function<T, String> subjectTypeOf, String actor) {
        if (rows == null || rows.isEmpty() || none()) return rows;
        Map<String, Boolean> decided = new HashMap<>();
        return rows.stream().filter(r -> decided.computeIfAbsent(String.valueOf(subjectTypeOf.apply(r)),
                t -> mayRead(t, actor))).toList();
    }

    /**
     * The same filter decided NOW for the subject types a later read will meet (so the directory is read before, never
     * inside, that read's transaction): an unguarded type is readable; a guarded one only when it is among
     * {@code types} and every guard admitted the reader here.
     */
    public Predicate<String> readableAmong(Collection<String> types, String actor) {
        if (none()) return t -> true;
        Set<String> admitted = new HashSet<>();
        for (String t : types == null ? List.<String>of() : types) {
            if (t != null && guarded(t) && mayRead(t, actor)) admitted.add(t);
        }
        return t -> t == null || !guarded(t) || admitted.contains(t);
    }

    private List<DocumentReadGuard> guardsFor(String subjectType) {
        if (subjectType == null) return List.of();
        return guards.orderedStream().filter(g -> g.guards(subjectType)).toList();
    }
}
