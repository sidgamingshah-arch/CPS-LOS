package com.helix.decision.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.DocumentText;
import com.helix.common.dms.StoredDocument;
import com.helix.common.llm.PromptSafety;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.entity.PolicyDocument;
import com.helix.decision.entity.PolicyPassage;
import com.helix.decision.repo.PolicyDocumentRepository;
import com.helix.decision.repo.PolicyPassageRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The policy and circular library (F1): the bank's policies and the regulator's circulars, VERSIONED, each version
 * published only through maker-checker.
 *
 * <ul>
 *   <li><b>Upload</b> — a person holding policy-library-govern (credit policy / credit administration) uploads a
 *       version with its metadata (issuer, number, effective dates, what it supersedes, applicability tags, the AI CAM
 *       policy items it governs). The file goes into the governed DMS (so E1's integrity checks run on it); its text
 *       is read through the shared document text path and split into passages, page by page. It waits
 *       PENDING_APPROVAL.</li>
 *   <li><b>Publish / reject</b> — a DIFFERENT such person publishes it (or rejects it with a reason). Publishing marks
 *       the line's earlier published versions, and every line it declares it supersedes, SUPERSEDED: kept, and in
 *       force only up to the day before the new version takes effect.</li>
 * </ul>
 * <p>No act here changes a rule pack, a figure or a status anywhere in the platform: the library is reference
 * material, and answering from it is {@link PolicyAnswerService}'s advisory job.</p>
 */
@Service
public class PolicyLibraryService {

    public static final List<String> DOC_TYPES = List.of("POLICY", "CIRCULAR", "MASTER_DIRECTION", "GUIDELINE");
    static final int TEXT_CAP = 400_000;

    private final PolicyDocumentRepository docs;
    private final PolicyPassageRepository passages;
    private final DocumentStoreService store;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final AuditService audit;
    private final AiCamClient aicam;
    private final TransactionTemplate tx;

    public PolicyLibraryService(PolicyDocumentRepository docs, PolicyPassageRepository passages, DocumentStoreService store,
                                ActorDirectory roles, PersonGate persons, AuditService audit, AiCamClient aicam,
                                PlatformTransactionManager txm) {
        this.docs = docs;
        this.passages = passages;
        this.store = store;
        this.roles = roles;
        this.persons = persons;
        this.audit = audit;
        this.aicam = aicam;
        this.tx = new TransactionTemplate(txm);
    }

    /** The metadata a version is uploaded with. */
    public record UploadMeta(String libraryKey, String title, String docType, String issuer, String documentNumber,
                             String effectiveFrom, String effectiveTo, List<String> supersedes, List<String> tags,
                             List<String> policyItemCodes, String changeNote) {
    }

    // ------------------------------------------------------------------ gates

    String governor(String actorHeader, String act) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        String actor = actorHeader.strip();
        persons.requirePerson(actor, act);
        roles.require(actor, ProtectedAction.POLICY_LIBRARY_GOVERN);
        return actor;
    }

    /** Whether this actor may govern the library (never throws; an outage reads false). */
    public boolean governs(String actor) {
        if (actor == null || actor.isBlank()) return false;
        try {
            Set<String> held = roles.rolesFor(actor.strip());
            if (held == null) return false;
            Set<String> allowed = roles.allowedRolesFor(ProtectedAction.POLICY_LIBRARY_GOVERN);
            return held.stream().anyMatch(allowed::contains);
        } catch (Exception e) {
            return false;
        }
    }

    // ------------------------------------------------------------------ upload

    public Map<String, Object> upload(UploadMeta meta, String filename, String contentType, byte[] bytes, String actorHeader) {
        String actor = governor(actorHeader, "uploading a policy or circular");
        if (bytes == null || bytes.length == 0) throw ApiException.badRequest("the document file is required");
        if (filename == null || filename.isBlank()) throw ApiException.badRequest("filename is required");
        if (meta == null || meta.title() == null || meta.title().isBlank()) throw ApiException.badRequest("title is required");
        String type = meta.docType() == null ? "" : meta.docType().trim().toUpperCase(Locale.ROOT);
        if (!DOC_TYPES.contains(type)) {
            throw ApiException.badRequest("docType must be one of " + HumanText.list(DOC_TYPES));
        }
        LocalDate from = date(meta.effectiveFrom(), "effectiveFrom");
        if (from == null) throw ApiException.badRequest("effectiveFrom is required (yyyy-mm-dd): the day the document takes effect");
        LocalDate to = date(meta.effectiveTo(), "effectiveTo");
        if (to != null && to.isBefore(from)) throw ApiException.badRequest("effectiveTo is before effectiveFrom");
        String key = keyOf(meta.libraryKey() != null && !meta.libraryKey().isBlank() ? meta.libraryKey() : meta.documentNumber());
        if (key == null) {
            throw ApiException.badRequest("documentNumber (or libraryKey) is required: it names the document line its versions belong to");
        }
        List<String> supersedes = new ArrayList<>();
        for (String s : clean(meta.supersedes())) {
            String k = keyOf(s);
            if (k != null && !k.equals(key) && !supersedes.contains(k)) supersedes.add(k);
        }
        String ct = contentType == null || contentType.isBlank() ? "application/octet-stream" : contentType;
        // The text path every service shares (helix-common DocumentText): read before the write transaction.
        DocumentText.Pages pages = DocumentText.pages(filename, ct, bytes, TEXT_CAP);
        List<PolicyRetrieval.Chunk> chunks = pages.hasText() ? PolicyRetrieval.chunk(pages.pages()) : List.of();

        return tx.execute(st -> {
            List<PolicyDocument> line = docs.findByLibraryKeyOrderByVersionNoDesc(key);
            for (PolicyDocument d : line) {
                if (PolicyDocument.PENDING.equals(d.getStatus())) {
                    throw ApiException.conflict("VERSION_PENDING: " + key + " v" + d.getVersionNo()
                            + " is already awaiting approval; publish or reject it first");
                }
            }
            int version = line.isEmpty() ? 1 : line.get(0).getVersionNo() + 1;
            StoredDocument stored = store.store("PolicyLibrary", key, filename, ct, bytes, actor);
            String refused = store.notServedBecause(stored.getId());
            if (refused != null) {
                // E1: the integrity gate quarantined the file — it never enters the library.
                throw ApiException.conflict(refused + "; it was not added to the policy library");
            }
            PolicyDocument d = new PolicyDocument();
            d.setLibraryKey(key);
            d.setVersionNo(version);
            d.setTitle(cut(meta.title().strip(), 300));
            d.setDocType(type);
            d.setIssuer(cut(trim(meta.issuer()), 160));
            d.setDocumentNumber(cut(trim(meta.documentNumber()), 120));
            d.setEffectiveFrom(from);
            d.setEffectiveTo(to);
            d.setSupersedesKeys(supersedes);
            d.setApplicabilityTags(clean(meta.tags()));
            d.setPolicyItemCodes(clean(meta.policyItemCodes()));
            d.setStatus(PolicyDocument.PENDING);
            d.setStoredDocumentId(stored.getId());
            d.setFilename(filename);
            d.setContentType(ct);
            d.setSha256(stored.getSha256());
            d.setSizeBytes((long) bytes.length);
            d.setPageCount(pages.pages().size());
            d.setTextMethod(pages.method());
            d.setTextNote(cut(pages.hasText() ? null : "NO_SOURCE_TEXT: " + pages.note()
                    + " — the document is listed but can never be cited", 400));
            d.setChangeNote(cut(trim(meta.changeNote()), 500));
            d.setUploadedBy(actor);
            d.setPassageCount(chunks.size());
            PolicyDocument saved = docs.save(d);
            boolean injection = false;
            int ordinal = 0;
            for (PolicyRetrieval.Chunk c : chunks) {
                PolicyPassage p = new PolicyPassage();
                p.setDocumentId(saved.getId());
                p.setOrdinal(++ordinal);
                p.setPage(c.page());
                p.setSection(cut(c.section(), 300));
                p.setText(cut(c.text(), 4000));
                List<String> signals = PromptSafety.scan(c.text());
                boolean sus = PromptSafety.suspicious(c.text());
                p.setInjectionSuspected(sus);
                p.setSafetySignals(signals.size() > 10 ? signals.subList(0, 10) : signals);
                injection |= sus;
                passages.save(p);
            }
            saved.setInjectionSuspected(injection);
            docs.save(saved);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("libraryKey", key);
            detail.put("versionNo", version);
            detail.put("docType", type);
            detail.put("storedDocumentId", stored.getId());
            detail.put("sha256", stored.getSha256());
            detail.put("passages", chunks.size());
            detail.put("textMethod", pages.method());
            detail.put("effectiveFrom", from.toString());
            if (!supersedes.isEmpty()) detail.put("supersedes", supersedes);
            if (injection) detail.put("injectionSuspected", true);
            audit.human(actor, "POLICY_DOCUMENT_SUBMITTED", "PolicyDocument", key + " v" + version,
                    "Uploaded %s v%d '%s' for approval (%d passage(s))".formatted(key, version, saved.getTitle(), chunks.size()),
                    detail);
            return view(saved, true);
        });
    }

    // ------------------------------------------------------------------ publish / reject

    public Map<String, Object> publish(Long id, String note, String actorHeader) {
        String actor = governor(actorHeader, "publishing a policy or circular");
        return tx.execute(st -> {
            PolicyDocument d = load(id);
            requirePending(d, "published");
            if (ActorIdentity.same(actor, d.getUploadedBy())) {
                throw ApiException.forbiddenAutonomy("SoD: " + actor + " uploaded " + d.getLibraryKey() + " v" + d.getVersionNo()
                        + "; a different person publishes it (publisher ≠ uploader)");
            }
            Instant now = Instant.now();
            d.setStatus(PolicyDocument.PUBLISHED);
            d.setDecidedBy(actor);
            d.setDecidedAt(now);
            d.setDecisionReason(cut(trim(note), 500));
            docs.save(d);
            List<String> superseded = new ArrayList<>();
            Set<String> lines = new LinkedHashSet<>();
            lines.add(d.getLibraryKey());
            lines.addAll(d.getSupersedesKeys() == null ? List.of() : d.getSupersedesKeys());
            for (String line : lines) {
                for (PolicyDocument old : docs.findByLibraryKeyOrderByVersionNoDesc(line)) {
                    if (old.getId().equals(d.getId()) || !PolicyDocument.PUBLISHED.equals(old.getStatus())) continue;
                    old.setStatus(PolicyDocument.SUPERSEDED);
                    old.setSupersededById(d.getId());
                    old.setSupersededAt(now);
                    LocalDate lastDay = d.getEffectiveFrom().minusDays(1);
                    if (old.getEffectiveTo() == null || old.getEffectiveTo().isAfter(lastDay)) {
                        old.setEffectiveTo(lastDay.isBefore(old.getEffectiveFrom()) ? old.getEffectiveFrom() : lastDay);
                    }
                    docs.save(old);
                    superseded.add(old.getLibraryKey() + " v" + old.getVersionNo());
                    Map<String, Object> sd = new LinkedHashMap<>();
                    sd.put("supersededBy", d.getLibraryKey() + " v" + d.getVersionNo());
                    sd.put("inForceUntil", old.getEffectiveTo().toString());
                    audit.human(actor, "POLICY_DOCUMENT_SUPERSEDED", "PolicyDocument", old.getLibraryKey() + " v" + old.getVersionNo(),
                            "%s v%d superseded by %s v%d (kept; in force until %s)".formatted(old.getLibraryKey(),
                                    old.getVersionNo(), d.getLibraryKey(), d.getVersionNo(), old.getEffectiveTo()), sd);
                }
            }
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("uploadedBy", d.getUploadedBy());
            detail.put("effectiveFrom", d.getEffectiveFrom().toString());
            detail.put("superseded", superseded);
            audit.human(actor, "POLICY_DOCUMENT_PUBLISHED", "PolicyDocument", d.getLibraryKey() + " v" + d.getVersionNo(),
                    "Published %s v%d '%s'%s".formatted(d.getLibraryKey(), d.getVersionNo(), d.getTitle(),
                            superseded.isEmpty() ? "" : " — supersedes " + HumanText.list(superseded)), detail);
            return view(d, true);
        });
    }

    public Map<String, Object> reject(Long id, String reason, String actorHeader) {
        String actor = governor(actorHeader, "rejecting a policy or circular");
        if (reason == null || reason.strip().length() < 5) {
            throw ApiException.badRequest("A reason is required to reject a library version");
        }
        return tx.execute(st -> {
            PolicyDocument d = load(id);
            requirePending(d, "rejected");
            if (ActorIdentity.same(actor, d.getUploadedBy())) {
                throw ApiException.forbiddenAutonomy("SoD: " + actor + " uploaded " + d.getLibraryKey() + " v" + d.getVersionNo()
                        + "; a different person decides it (checker ≠ uploader)");
            }
            d.setStatus(PolicyDocument.REJECTED);
            d.setDecidedBy(actor);
            d.setDecidedAt(Instant.now());
            d.setDecisionReason(cut(reason.strip(), 500));
            docs.save(d);
            audit.human(actor, "POLICY_DOCUMENT_REJECTED", "PolicyDocument", d.getLibraryKey() + " v" + d.getVersionNo(),
                    "Rejected %s v%d: %s".formatted(d.getLibraryKey(), d.getVersionNo(), d.getDecisionReason()),
                    Map.of("uploadedBy", d.getUploadedBy()));
            return view(d, true);
        });
    }

    private static void requirePending(PolicyDocument d, String verb) {
        if (!PolicyDocument.PENDING.equals(d.getStatus())) {
            throw ApiException.conflict("NOT_PENDING: " + d.getLibraryKey() + " v" + d.getVersionNo() + " is "
                    + d.getStatus() + "; only a version awaiting approval can be " + verb);
        }
    }

    // ------------------------------------------------------------------ reads

    public List<Map<String, Object>> list(LocalDate asOf) {
        LocalDate on = asOf == null ? today() : asOf;
        List<Map<String, Object>> out = new ArrayList<>();
        for (PolicyDocument d : docs.findAllByOrderByLibraryKeyAscVersionNoDesc()) {
            Map<String, Object> v = view(d, false);
            v.put("inForce", inForce(d, on));
            out.add(v);
        }
        return out;
    }

    public Map<String, Object> get(Long id) {
        PolicyDocument d = load(id);
        Map<String, Object> v = view(d, true);
        v.put("inForce", inForce(d, today()));
        v.put("versions", docs.findByLibraryKeyOrderByVersionNoDesc(d.getLibraryKey()).stream()
                .map(x -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("id", x.getId());
                    m.put("versionNo", x.getVersionNo());
                    m.put("status", x.getStatus());
                    m.put("effectiveFrom", x.getEffectiveFrom());
                    m.put("effectiveTo", x.getEffectiveTo());
                    m.put("uploadedBy", x.getUploadedBy());
                    m.put("decidedBy", x.getDecidedBy());
                    return m;
                }).toList());
        return v;
    }

    public List<Map<String, Object>> passagesOf(Long id) {
        load(id);
        List<Map<String, Object>> out = new ArrayList<>();
        for (PolicyPassage p : passages.findByDocumentIdOrderByOrdinalAsc(id)) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", p.getId());
            m.put("ordinal", p.getOrdinal());
            m.put("page", p.getPage());
            m.put("section", p.getSection());
            m.put("text", p.getText());
            m.put("injectionSuspected", p.isInjectionSuspected());
            m.put("safetySignals", p.getSafetySignals());
            out.add(m);
        }
        return out;
    }

    /** The version's file from the DMS (audited DOCUMENT_RETRIEVED as the reader). */
    public DocumentStoreService.Download file(Long id, String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to open a library document");
        }
        PolicyDocument d = load(id);
        if (d.getStoredDocumentId() == null) throw ApiException.notFound(d.getLibraryKey() + " v" + d.getVersionNo() + " holds no file");
        return store.retrieve(d.getStoredDocumentId(), actorHeader.strip());
    }

    PolicyDocument load(Long id) {
        return docs.findById(id).orElseThrow(() -> ApiException.notFound("No policy library document: " + id));
    }

    /** Published through maker-checker and in force on {@code on}. */
    static boolean inForce(PolicyDocument d, LocalDate on) {
        boolean published = PolicyDocument.PUBLISHED.equals(d.getStatus()) || PolicyDocument.SUPERSEDED.equals(d.getStatus());
        return published && !d.getEffectiveFrom().isAfter(on) && (d.getEffectiveTo() == null || !d.getEffectiveTo().isBefore(on));
    }

    Map<String, Object> view(PolicyDocument d, boolean full) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", d.getId());
        m.put("libraryKey", d.getLibraryKey());
        m.put("versionNo", d.getVersionNo());
        m.put("title", d.getTitle());
        m.put("docType", d.getDocType());
        m.put("issuer", d.getIssuer());
        m.put("documentNumber", d.getDocumentNumber());
        m.put("effectiveFrom", d.getEffectiveFrom());
        m.put("effectiveTo", d.getEffectiveTo());
        m.put("supersedes", d.getSupersedesKeys());
        m.put("applicabilityTags", d.getApplicabilityTags());
        m.put("policyItemCodes", d.getPolicyItemCodes());
        m.put("status", d.getStatus());
        m.put("storedDocumentId", d.getStoredDocumentId());
        m.put("filename", d.getFilename());
        m.put("contentType", d.getContentType());
        m.put("sha256", d.getSha256());
        m.put("pageCount", d.getPageCount());
        m.put("passageCount", d.getPassageCount());
        m.put("textMethod", d.getTextMethod());
        m.put("textNote", d.getTextNote());
        m.put("injectionSuspected", d.isInjectionSuspected());
        m.put("uploadedBy", d.getUploadedBy());
        m.put("uploadedAt", d.getUploadedAt());
        m.put("decidedBy", d.getDecidedBy());
        m.put("decidedAt", d.getDecidedAt());
        m.put("decisionReason", d.getDecisionReason());
        m.put("supersededById", d.getSupersededById());
        m.put("supersededAt", d.getSupersededAt());
        if (full) m.put("changeNote", d.getChangeNote());
        return m;
    }

    // ------------------------------------------------------------------ the AI CAM policy-item link

    /**
     * Which AI CAM testable policy item cites which library document (F1 link): an item whose requirement or guidance
     * names a document's number, or a document that declares the item's code. Read-only; AI CAM unreachable leaves the
     * items NOT_STATED with the reason (the library's own declarations are still listed).
     */
    public Map<String, Object> policyItemLinks(String countries, String actorHeader) {
        String actor = actorHeader == null || actorHeader.isBlank() ? "system.decision-service" : actorHeader.strip();
        LocalDate on = today();
        List<PolicyDocument> published = docs.findByStatusInOrderByLibraryKeyAscVersionNoDesc(
                List.of(PolicyDocument.PUBLISHED, PolicyDocument.SUPERSEDED));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("countries", countries == null ? "" : countries);
        List<Map<String, Object>> items = new ArrayList<>();
        Set<String> seenCodes = new LinkedHashSet<>();
        try {
            Map<String, Object> checklist = aicam.resolveChecklist(countries, actor);
            Object raw = checklist.get("policy_items");
            if (raw instanceof List<?> list) {
                for (Object o : list) {
                    if (!(o instanceof Map<?, ?> it)) continue;
                    String code = it.get("code") == null ? null : String.valueOf(it.get("code"));
                    if (code == null) continue;
                    seenCodes.add(code);
                    String text = (String.valueOf(it.get("requirement")) + " " + String.valueOf(it.get("guidance")))
                            .toLowerCase(Locale.ROOT);
                    List<Map<String, Object>> cites = new ArrayList<>();
                    for (PolicyDocument d : published) {
                        String matched = null;
                        if (d.getPolicyItemCodes() != null && d.getPolicyItemCodes().contains(code)) {
                            matched = "DECLARED_BY_DOCUMENT";
                        } else if (d.getDocumentNumber() != null && d.getDocumentNumber().length() >= 4
                                && text.contains(d.getDocumentNumber().toLowerCase(Locale.ROOT))) {
                            matched = "NAMED_IN_ITEM";
                        }
                        if (matched == null) continue;
                        Map<String, Object> c = new LinkedHashMap<>();
                        c.put("documentId", d.getId());
                        c.put("libraryKey", d.getLibraryKey());
                        c.put("versionNo", d.getVersionNo());
                        c.put("documentNumber", d.getDocumentNumber());
                        c.put("title", d.getTitle());
                        c.put("status", d.getStatus());
                        c.put("inForce", inForce(d, on));
                        c.put("matchedOn", matched);
                        cites.add(c);
                    }
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("code", code);
                    m.put("requirement", it.get("requirement"));
                    m.put("policyName", it.get("policy_name"));
                    m.put("category", it.get("category"));
                    m.put("severity", it.get("severity"));
                    m.put("source", it.get("source"));
                    m.put("citesDocuments", cites);
                    items.add(m);
                }
            }
            out.put("aiCam", "READ");
            out.put("items", items);
        } catch (ApiException e) {
            out.put("aiCam", "NOT_STATED");
            out.put("reason", e.getMessage());
            out.put("items", null);
        }
        List<Map<String, Object>> declared = new ArrayList<>();
        for (PolicyDocument d : published) {
            for (String code : d.getPolicyItemCodes() == null ? List.<String>of() : d.getPolicyItemCodes()) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("code", code);
                m.put("documentId", d.getId());
                m.put("libraryKey", d.getLibraryKey());
                m.put("versionNo", d.getVersionNo());
                m.put("status", d.getStatus());
                m.put("knownToAiCam", "READ".equals(out.get("aiCam")) ? seenCodes.contains(code) : null);
                declared.add(m);
            }
        }
        out.put("declaredByDocuments", declared);
        return out;
    }

    // ------------------------------------------------------------------ helpers

    public static LocalDate today() {
        return LocalDate.now(ZoneOffset.UTC);
    }

    public static LocalDate date(String s, String field) {
        if (s == null || s.isBlank()) return null;
        try {
            return LocalDate.parse(s.trim());
        } catch (Exception e) {
            throw ApiException.badRequest(field + " must be a date (yyyy-mm-dd)");
        }
    }

    /** The document line's key: the issuer's number upper-cased, every run of other characters one hyphen. */
    static String keyOf(String s) {
        if (s == null) return null;
        String k = s.trim().toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9]+", "-").replaceAll("^-+|-+$", "");
        if (k.isEmpty()) return null;
        return k.length() > 80 ? k.substring(0, 80) : k;
    }

    static List<String> clean(List<String> in) {
        List<String> out = new ArrayList<>();
        if (in == null) return out;
        for (String s : in) {
            if (s == null) continue;
            for (String part : s.split(",")) {
                String p = part.strip();
                if (!p.isEmpty() && !out.contains(p) && out.size() < 30) out.add(p.length() > 60 ? p.substring(0, 60) : p);
            }
        }
        return out;
    }

    private static String trim(String s) {
        return s == null || s.isBlank() ? null : s.strip();
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
