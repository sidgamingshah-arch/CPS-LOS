package com.helix.decision.api;

import com.helix.decision.dto.DocVersionDtos.CommitVersionRequest;
import com.helix.decision.entity.DocumentVersion;
import com.helix.decision.service.DocumentVersionService;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.Resource;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Pre-populated document generation with DMS version chains (R9-G). Deliberately a SEPARATE base
 * path from {@code /api/docs}: the existing generate / clause-surgery / confirm-lock surface keeps
 * its exact behaviour (an unversioned one-off draft is still a legitimate thing to make), and this
 * surface adds the ordered, append-only, byte-verifiable chain on top of it.
 *
 * <p>Every generation here produces BOTH an editable {@code GeneratedDocument} (so clause surgery
 * and the existing confirm-lock continue to work unchanged) and an immutable
 * {@link DocumentVersion} snapshot whose bytes live in the governed DMS.</p>
 */
@RestController
@RequestMapping("/api/doc-versions")
public class DocumentVersionController {

    private final DocumentVersionService versions;

    public DocumentVersionController(DocumentVersionService versions) {
        this.versions = versions;
    }

    /**
     * Generate a pre-populated document and append it as the next version of its chain.
     * A confirm-locked current version requires an explicit {@code supersedeReason} (409 without
     * one) and a superseder other than its confirmer (403) — see {@link DocumentVersionService}.
     */
    @PostMapping("/applications/{reference}/generate")
    public DocumentVersionService.CommitView generate(
            @PathVariable String reference,
            @RequestBody CommitVersionRequest req,
            @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        return versions.commit(reference, req == null ? null : req.templateKey(),
                req == null ? null : req.variables(),
                req == null ? null : req.supersedeReason(), actor);
    }

    /** Every document chain on a deal, most recently generated first. */
    @GetMapping("/applications/{reference}/chains")
    public List<DocumentVersionService.ChainView> chains(@PathVariable String reference) {
        return versions.chains(reference);
    }

    @GetMapping("/chains/{chainRef}")
    public DocumentVersionService.ChainView chain(@PathVariable String chainRef) {
        return versions.chain(chainRef);
    }

    /** The whole append-only chain in commit order — superseded versions included, never filtered. */
    @GetMapping("/chains/{chainRef}/versions")
    public List<DocumentVersion> versions(@PathVariable String chainRef) {
        return versions.versions(chainRef);
    }

    /** One immutable version, with a live re-verification of its stored bytes. */
    @GetMapping("/chains/{chainRef}/versions/{version}")
    public DocumentVersionService.VersionView version(@PathVariable String chainRef,
                                                      @PathVariable int version) {
        return versions.version(chainRef, version);
    }

    @GetMapping("/chains/{chainRef}/current")
    public DocumentVersionService.VersionView current(@PathVariable String chainRef) {
        return versions.current(chainRef);
    }

    /**
     * Download one version's stored snapshot from the governed DMS. The digest is re-checked
     * against the one captured at commit time; a mismatch is a 409 rather than a served document.
     */
    @GetMapping("/chains/{chainRef}/versions/{version}/download")
    public ResponseEntity<Resource> download(
            @PathVariable String chainRef, @PathVariable int version,
            @RequestHeader(value = "X-Actor", defaultValue = "cad.officer") String actor) {
        DocumentVersionService.Download dl = versions.download(chainRef, version, actor);
        ContentDisposition cd = ContentDisposition.attachment().filename(dl.filename()).build();
        return ResponseEntity.ok()
                .contentType(MediaType.TEXT_HTML)
                .header(HttpHeaders.CONTENT_DISPOSITION, cd.toString())
                .header("X-Document-Sha256", dl.version().getContentSha256())
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .contentLength(dl.content().length)
                .body(new ByteArrayResource(dl.content()));
    }
}
