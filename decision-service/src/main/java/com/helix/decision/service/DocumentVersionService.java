package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.web.ApiException;
import com.helix.decision.entity.DocumentVersion;
import com.helix.decision.entity.GeneratedDocument;
import com.helix.decision.repo.DocumentVersionRepository;
import com.helix.decision.repo.GeneratedDocumentRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * DMS versioning of generated documents (R9-G). Successive generations of the same document for
 * the same deal form ONE ordered, append-only chain — {@code DVC-<applicationReference>-<templateKey>}
 * — rather than a pile of unrelated rows:
 *
 * <ul>
 *   <li>each version is <b>immutable once written</b>: its rendered HTML, its SHA-256, its field
 *       ledger and its DMS bytes are never rewritten, and no version is ever deleted;</li>
 *   <li>each version records <b>who / when / what changed</b> — the generating actor, the commit
 *       instant, and the pre-populated fields whose value moved since the previous version;</li>
 *   <li>a specific version can be fetched and downloaded from the governed DMS, with its bytes
 *       re-verified against the digest captured at commit time;</li>
 *   <li>exactly one version per chain carries the <b>current</b> pointer.</li>
 * </ul>
 *
 * <h2>Regenerating after a confirm-lock</h2>
 * A confirm-locked version is <b>never silently superseded</b>. The decision taken here is
 * <b>supersede via an explicit governed transition</b>, not outright rejection — a sanctioned deal
 * whose amount or covenant genuinely changes must be re-documentable — gated twice:
 * <ol>
 *   <li>a regeneration over a CONFIRMED / ISSUED current version <b>without</b> a
 *       {@code supersedeReason} is refused with <b>409</b>, naming the locked version and its
 *       confirmer; and</li>
 *   <li>with a reason, <b>segregation of duties</b> applies — the actor who confirm-locked the
 *       version may not be the one who unwinds their own sign-off ({@code 403}
 *       {@link ApiException#forbiddenAutonomy}). A second named human must call for the
 *       regeneration, and the audit trail records both.</li>
 * </ol>
 * The locked version survives untouched and retrievable; it simply stops being current, gains the
 * supersede pointer (by whom, when, why, and whose lock was overridden), and the replacement lands
 * as a fresh DRAFT that needs its own confirm — the lock is not inherited.
 *
 * <p>Nothing here moves an authoritative figure. Generating or superseding a document reads the
 * rating, pricing, limits and exposure of record and writes none of them.</p>
 */
@Service
public class DocumentVersionService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private static final Logger log = LoggerFactory.getLogger(DocumentVersionService.class);

    /** Statuses that make the current version a confirm-LOCKED one. */
    private static final Set<String> LOCKED_STATUSES = Set.of("CONFIRMED", "ISSUED");
    private static final int MIN_SUPERSEDE_REASON = 10;

    /**
     * The governed capability that produces every committed snapshot: {@code commit} takes its html
     * from {@code DocGenService.generatePrepopulated}, which stamps this same capability on its
     * {@code DOCUMENT_GENERATED} event. Recorded on the version beside {@code modelDrafted}, which is
     * what says whether a model authored any of it.
     */
    static final String PRODUCING_CAPABILITY = "doc-generator";

    private final DocumentVersionRepository versions;
    private final GeneratedDocumentRepository docs;
    private final DocGenService docGen;
    private final DealDataPackService dataPacks;
    private final DocumentStoreService documents;
    private final AuditService audit;

    public DocumentVersionService(DocumentVersionRepository versions, GeneratedDocumentRepository docs,
                                  DocGenService docGen, DealDataPackService dataPacks,
                                  DocumentStoreService documents, AuditService audit) {
        this.versions = versions;
        this.docs = docs;
        this.docGen = docGen;
        this.dataPacks = dataPacks;
        this.documents = documents;
        this.audit = audit;
    }

    /** Chain summary for a deal's document-history screen. */
    public record ChainView(String chainRef, String applicationReference, String templateKey, String title,
                            int versionCount, int currentVersion, Long currentVersionId,
                            Long currentSourceDocumentId, String currentSourceStatus, boolean locked,
                            String lockedBy, Instant lockedAt, Instant lastGeneratedAt,
                            String lastGeneratedBy) {
    }

    /** What a commit produced: the immutable version, its editable source document, its chain. */
    public record CommitView(DocumentVersion version, GeneratedDocument document, ChainView chain,
                             boolean supersededLockedVersion) {
    }

    /** A fetched version plus a live DMS byte-integrity verification of its stored snapshot. */
    public record VersionView(DocumentVersion version, boolean bytesIntact, String sha256Stored,
                              String sha256Recomputed) {
    }

    // ------------------------------------------------------------------ commit

    /**
     * Generates a PRE-POPULATED document for the deal and appends it as the next version of its
     * chain. Version 1 is the initial commit; every later call supersedes the current version by
     * pointer only.
     */
    @Transactional
    public CommitView commit(String reference, String templateKey, Map<String, Object> variables,
                             String supersedeReason, String actor) {
        String canonical = docGen.canonicalTemplateKey(templateKey);
        if (canonical == null) throw ApiException.notFound("No DOC_TEMPLATE_MASTER: " + templateKey);
        String chainRef = chainRef(reference, canonical);
        keyedLock.lock("document-version", chainRef);   // G1: one current version per chain, next = current + 1

        DocumentVersion current = versions.findByChainRefAndCurrentTrue(chainRef).orElse(null);
        GeneratedDocument lockedSource = current == null ? null : sourceOf(current);
        boolean locked = lockedSource != null && LOCKED_STATUSES.contains(lockedSource.getStatus());
        String reason = supersedeReason == null ? null : supersedeReason.strip();

        if (locked) {
            if (reason == null || reason.length() < MIN_SUPERSEDE_REASON) {
                throw ApiException.conflict(("Version %d of %s is confirm-LOCKED (%s by %s) and will not be "
                        + "silently superseded — pass a supersedeReason of at least %d characters to record "
                        + "why a completed sign-off is being overridden")
                        .formatted(current.getVersion(), chainRef, lockedSource.getStatus(),
                                lockedSource.getConfirmedBy(), MIN_SUPERSEDE_REASON));
            }
            if (actor != null && actor.equalsIgnoreCase(lockedSource.getConfirmedBy())) {
                throw ApiException.forbiddenAutonomy(("'%s' confirm-locked version %d of %s and cannot also "
                        + "supersede it — unwinding a completed sign-off requires a different named human")
                        .formatted(actor, current.getVersion(), chainRef));
            }
        }

        DealDataPackService.DataPack pack = dataPacks.build(reference);
        GeneratedDocument doc = docGen.generatePrepopulated(reference, canonical, variables, pack, actor);

        byte[] bytes = doc.getHtml() == null
                ? new byte[0] : doc.getHtml().getBytes(StandardCharsets.UTF_8);
        String sha = sha256Hex(bytes);
        int next = current == null ? 1 : current.getVersion() + 1;

        // The immutable bytes go to the governed DMS. A store failure aborts the whole commit: a
        // version row whose snapshot cannot be re-verified would be a version chain in name only.
        StoredDocument stored;
        try {
            stored = documents.store("DocumentVersion", chainRef,
                    chainRef + "-v" + next + ".html", "text/html", bytes, actor);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Document store unavailable — version " + next + " of " + chainRef
                            + " was not committed: " + e.getMessage());
        }

        List<String> changed = changedFields(current, pack.fields());
        DocumentVersion v = new DocumentVersion();
        v.setChainRef(chainRef);
        v.setApplicationReference(reference);
        v.setTemplateKey(canonical);
        v.setVersion(next);
        v.setTitle(doc.getTitle());
        v.setFormat(doc.getFormat());
        v.setHtml(doc.getHtml());
        v.setContentSha256(sha);
        v.setSizeBytes(bytes.length);
        v.setStoredDocumentId(stored.getId());
        v.setSourceDocumentId(doc.getId());
        v.setSourceStatus(doc.getStatus());
        v.setClauseOrder(doc.getClauseOrder());
        v.setVariables(doc.getVariables());
        v.setPrepopulatedFields(pack.fields());
        v.setFieldSources(pack.sources());
        v.setChangedFields(changed);
        v.setChangeSummary(changeSummary(next, current, changed, locked, reason));
        v.setCurrent(true);
        v.setGeneratedBy(actor);
        // Authorship (D7 residue): the PRODUCING artefact's own flag, observed on the exact document
        // whose html is snapshotted above — never inferred, and never re-read from the source later.
        v.setModelDrafted(doc.isModelAuthored());
        v.setDraftedByCapability(PRODUCING_CAPABILITY);
        DocumentVersion saved = versions.save(v);

        if (current != null) {
            // Pointer-only mutation: the superseded version's CONTENT columns are untouched.
            current.setCurrent(false);
            current.setSupersededByVersion(next);
            current.setSupersededAt(Instant.now());
            current.setSupersededBy(actor);
            if (locked) {
                current.setSupersedeReason(reason);
                current.setSupersededLockConfirmedBy(lockedSource.getConfirmedBy());
            }
            versions.save(current);
        }

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("chainRef", chainRef);
        detail.put("version", next);
        detail.put("templateKey", canonical);
        detail.put("contentSha256", sha);
        detail.put("storedDocumentId", stored.getId());
        detail.put("prepopulatedFields", pack.fields().size());
        detail.put("changedFields", changed.size());
        detail.put("modelDrafted", saved.getModelDrafted());
        detail.put("draftedByCapability", saved.getDraftedByCapability());
        audit.engine("DOCUMENT_VERSION_COMMITTED", "DocumentVersion", chainRef,
                "Committed version %d of %s (%d pre-populated fields, %d changed, sha256 %s)"
                        .formatted(next, chainRef, pack.fields().size(), changed.size(), sha.substring(0, 12)),
                detail);

        if (current != null) {
            Map<String, Object> sup = new LinkedHashMap<>();
            sup.put("chainRef", chainRef);
            sup.put("supersededVersion", current.getVersion());
            sup.put("supersededByVersion", next);
            sup.put("wasConfirmLocked", locked);
            if (locked) {
                sup.put("lockConfirmedBy", lockedSource.getConfirmedBy());
                sup.put("supersedeReason", reason);
                // Overriding a completed human sign-off is a HUMAN act, attributed and reasoned.
                audit.human(actor, "DOCUMENT_VERSION_SUPERSEDED", "DocumentVersion", chainRef,
                        ("Superseded CONFIRM-LOCKED version %d of %s (locked by %s) with version %d — %s")
                                .formatted(current.getVersion(), chainRef, lockedSource.getConfirmedBy(),
                                        next, reason),
                        sup);
            } else {
                audit.engine("DOCUMENT_VERSION_SUPERSEDED", "DocumentVersion", chainRef,
                        "Superseded DRAFT version %d of %s with version %d"
                                .formatted(current.getVersion(), chainRef, next),
                        sup);
            }
        }
        return new CommitView(saved, doc, chainOf(chainRef), locked);
    }

    // ------------------------------------------------------------------ reads

    /** Every document chain on a deal, most recently generated first. */
    @Transactional(readOnly = true)
    public List<ChainView> chains(String reference) {
        Set<String> refs = new LinkedHashSet<>();
        for (DocumentVersion v : versions.findByApplicationReferenceOrderByIdDesc(reference)) {
            refs.add(v.getChainRef());
        }
        List<ChainView> out = new ArrayList<>();
        for (String ref : refs) out.add(chainOf(ref));
        return out;
    }

    /** The chain in commit order (version 1 first). Nothing is filtered — superseded rows stay. */
    @Transactional(readOnly = true)
    public List<DocumentVersion> versions(String chainRef) {
        List<DocumentVersion> list = versions.findByChainRefOrderByVersionAsc(chainRef);
        if (list.isEmpty()) throw ApiException.notFound("No document version chain: " + chainRef);
        return list;
    }

    @Transactional(readOnly = true)
    public ChainView chain(String chainRef) {
        if (versions.countByChainRef(chainRef) == 0) {
            throw ApiException.notFound("No document version chain: " + chainRef);
        }
        return chainOf(chainRef);
    }

    /** One specific version, with a live DMS byte-integrity verification of its snapshot. */
    @Transactional(readOnly = true)
    public VersionView version(String chainRef, int version) {
        DocumentVersion v = versions.findByChainRefAndVersion(chainRef, version)
                .orElseThrow(() -> ApiException.notFound(
                        "No version " + version + " in chain " + chainRef));
        return withIntegrity(v);
    }

    @Transactional(readOnly = true)
    public VersionView current(String chainRef) {
        DocumentVersion v = versions.findByChainRefAndCurrentTrue(chainRef)
                .orElseThrow(() -> ApiException.notFound("No current version in chain " + chainRef));
        return withIntegrity(v);
    }

    /** Bytes + metadata for one immutable version, straight out of the governed DMS. */
    public record Download(DocumentVersion version, byte[] content, String filename) {
    }

    /**
     * Downloads a specific version's stored bytes. The digest is re-checked against the one
     * captured at commit time: a mismatch is a {@code 409}, never a silently-served altered
     * document. The read is stamped {@code DOCUMENT_VERSION_RETRIEVED} (HUMAN) and mutates nothing.
     */
    @Transactional
    public Download download(String chainRef, int version, String actor) {
        DocumentVersion v = versions.findByChainRefAndVersion(chainRef, version)
                .orElseThrow(() -> ApiException.notFound(
                        "No version " + version + " in chain " + chainRef));
        if (v.getStoredDocumentId() == null) {
            throw ApiException.conflict("Version " + version + " of " + chainRef
                    + " has no stored snapshot in the DMS");
        }
        DocumentStoreService.Download dl = documents.retrieveInternal(v.getStoredDocumentId());
        String sha = sha256Hex(dl.content());
        if (!sha.equals(v.getContentSha256())) {
            throw ApiException.conflict(("Stored bytes for version %d of %s do not match the digest "
                    + "captured at commit (expected %s, found %s) — refusing to serve an altered "
                    + "immutable version").formatted(version, chainRef, v.getContentSha256(), sha));
        }
        audit.human(actor == null ? "system" : actor, "DOCUMENT_VERSION_RETRIEVED", "DocumentVersion",
                chainRef, "Retrieved version %d of %s (%d bytes, sha256 verified)"
                        .formatted(version, chainRef, dl.content().length),
                Map.of("chainRef", chainRef, "version", version, "contentSha256", sha,
                        "storedDocumentId", v.getStoredDocumentId()));
        return new Download(v, dl.content(), dl.document().getFilename());
    }

    // ------------------------------------------------------------------ helpers

    /**
     * Stable, derived chain identity. Never parsed back into its parts — the row carries
     * {@code applicationReference} and {@code templateKey} separately.
     */
    static String chainRef(String reference, String canonicalTemplateKey) {
        return "DVC-" + reference + "-" + canonicalTemplateKey;
    }

    private GeneratedDocument sourceOf(DocumentVersion v) {
        return v.getSourceDocumentId() == null ? null
                : docs.findById(v.getSourceDocumentId()).orElse(null);
    }

    private ChainView chainOf(String chainRef) {
        List<DocumentVersion> all = versions.findByChainRefOrderByVersionAsc(chainRef);
        if (all.isEmpty()) throw ApiException.notFound("No document version chain: " + chainRef);
        DocumentVersion latest = all.get(all.size() - 1);
        DocumentVersion cur = all.stream().filter(DocumentVersion::isCurrent)
                .max(Comparator.comparingInt(DocumentVersion::getVersion)).orElse(latest);
        GeneratedDocument src = sourceOf(cur);
        String status = src == null ? cur.getSourceStatus() : src.getStatus();
        boolean locked = status != null && LOCKED_STATUSES.contains(status);
        return new ChainView(chainRef, cur.getApplicationReference(), cur.getTemplateKey(), cur.getTitle(),
                all.size(), cur.getVersion(), cur.getId(), cur.getSourceDocumentId(), status, locked,
                src == null ? null : src.getConfirmedBy(), src == null ? null : src.getConfirmedAt(),
                latest.getGeneratedAt(), latest.getGeneratedBy());
    }

    private VersionView withIntegrity(DocumentVersion v) {
        String recomputed = null;
        if (v.getStoredDocumentId() != null) {
            try {
                recomputed = documents.verify(v.getStoredDocumentId()).sha256Actual();
            } catch (Exception e) {
                log.warn("could not verify stored bytes for {} v{} ({})",
                        v.getChainRef(), v.getVersion(), e.getMessage());
            }
        }
        return new VersionView(v, v.getContentSha256().equals(recomputed), v.getContentSha256(), recomputed);
    }

    /** Pre-populated field keys whose value moved since the previous version (added / removed too). */
    private List<String> changedFields(DocumentVersion previous, Map<String, Object> now) {
        if (previous == null) return List.of();
        Map<String, Object> before = previous.getPrepopulatedFields() == null
                ? Map.of() : previous.getPrepopulatedFields();
        Set<String> keys = new LinkedHashSet<>(before.keySet());
        keys.addAll(now.keySet());
        List<String> changed = new ArrayList<>();
        for (String k : keys) {
            Object a = before.get(k);
            Object b = now.get(k);
            if (!sameValue(a, b)) changed.add(k);
        }
        return changed;
    }

    /**
     * Value equality across the JSON round-trip: the field ledger is persisted as JSON, so a
     * {@code 5} can come back as an {@code Integer} where it went in as a {@code Double}. Numbers
     * are therefore compared on their lossless plain-string form, not on {@code equals}, so a
     * regeneration with genuinely identical figures does not report phantom changes.
     */
    private static boolean sameValue(Object a, Object b) {
        if (a == null || b == null) return a == b;
        if (a instanceof Number && b instanceof Number) {
            return DealDataPackService.Fmt.plain(new java.math.BigDecimal(a.toString()))
                    .equals(DealDataPackService.Fmt.plain(new java.math.BigDecimal(b.toString())));
        }
        return String.valueOf(a).equals(String.valueOf(b));
    }

    private String changeSummary(int version, DocumentVersion previous, List<String> changed,
                                 boolean supersededLocked, String reason) {
        if (previous == null) return "Version 1 — initial pre-populated generation";
        String head = "Version %d — regenerated over version %d".formatted(version, previous.getVersion());
        String body = changed.isEmpty()
                ? "; no pre-populated figure changed"
                : "; %d field(s) changed: %s".formatted(changed.size(),
                        String.join(", ", changed.size() > 8 ? changed.subList(0, 8) : changed));
        String lock = supersededLocked
                ? "; superseded a CONFIRM-LOCKED version — reason: " + reason
                : "";
        String out = head + body + lock;
        return out.length() <= 1000 ? out : out.substring(0, 1000);
    }

    private static String sha256Hex(byte[] content) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(content == null ? new byte[0] : content);
            StringBuilder sb = new StringBuilder(d.length * 2);
            for (byte b : d) {
                sb.append(Character.forDigit((b >> 4) & 0xf, 16)).append(Character.forDigit(b & 0xf, 16));
            }
            return sb.toString();
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    /** Convenience for callers holding a (reference, templateKey) rather than a chainRef. */
    @Transactional(readOnly = true)
    public Optional<ChainView> chainFor(String reference, String templateKey) {
        String canonical = docGen.canonicalTemplateKey(templateKey);
        if (canonical == null) return Optional.empty();
        String ref = chainRef(reference, canonical);
        return versions.countByChainRef(ref) == 0 ? Optional.empty() : Optional.of(chainOf(ref));
    }
}
