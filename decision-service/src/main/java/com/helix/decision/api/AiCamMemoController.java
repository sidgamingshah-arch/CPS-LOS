package com.helix.decision.api;

import com.helix.decision.dto.AiCamDtos;
import com.helix.decision.dto.AiCamDtos.EditRequest;
import org.springframework.http.ContentDisposition;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import com.helix.decision.dto.AiCamDtos.FallbackRequest;
import com.helix.decision.dto.AiCamDtos.FigureCheckRequest;
import com.helix.decision.dto.AiCamDtos.FiguresPackageView;
import com.helix.decision.dto.AiCamDtos.MemoRequest;
import com.helix.decision.dto.AiCamDtos.MemoView;
import com.helix.decision.dto.AiCamDtos.ReviewRequest;
import com.helix.decision.dto.AiCamDtos.StatusView;
import com.helix.decision.entity.ProposalCommentary;
import com.helix.decision.service.AiCamMemoService;
import com.helix.decision.service.NarrativeFigureCheck;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Module step 4: AI CAM writes the credit memo's narrative around CPS's figures of record. Every write
 * takes a named {@code X-Actor} with NO default (the service answers 400 without one).
 */
@RestController
@RequestMapping("/api/aicam")
public class AiCamMemoController {

    private final AiCamMemoService service;

    public AiCamMemoController(AiCamMemoService service) {
        this.service = service;
    }

    @GetMapping("/status")
    public StatusView status() {
        return service.status();
    }

    @GetMapping("/applications/{ref}/figures-package")
    public FiguresPackageView figuresPackage(@PathVariable String ref) {
        return service.figuresPackage(ref);
    }

    @PostMapping("/applications/{ref}/memos")
    public MemoView request(@PathVariable String ref, @RequestBody(required = false) MemoRequest body,
                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.request(ref, body, actor);
    }

    @GetMapping("/applications/{ref}/memos")
    public List<MemoView> list(@PathVariable String ref) {
        return service.list(ref);
    }

    @GetMapping("/applications/{ref}/memos/{id}")
    public MemoView get(@PathVariable String ref, @PathVariable Long id) {
        return service.get(ref, id);
    }

    @PostMapping("/applications/{ref}/memos/{id}/refresh")
    public MemoView refresh(@PathVariable String ref, @PathVariable Long id,
                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.refresh(ref, id, actor);
    }

    @PostMapping("/applications/{ref}/memos/{id}/cancel")
    public MemoView cancel(@PathVariable String ref, @PathVariable Long id,
                           @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.cancel(ref, id, actor);
    }

    /** Theme A3: an edit appends a MANUAL version and needs a reason (400 without one); the AI draft is kept. */
    @PostMapping("/narratives/{id}/edit")
    public ProposalCommentary edit(@PathVariable Long id, @RequestBody EditRequest body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.editNarrative(id, body == null ? null : body.narrative(), body == null ? null : body.reason(),
                actor);
    }

    /** Theme A3: every text the narrative has held, the AI draft first, each with its author and reason. */
    @GetMapping("/narratives/{id}/versions")
    public List<AiCamDtos.NarrativeVersionView> versions(@PathVariable Long id) {
        return service.narrativeVersions(id);
    }

    /** Theme A3: the inline word-level redline of the AI draft against the current text, with attribution. */
    @GetMapping("/narratives/{id}/redline")
    public AiCamDtos.RedlineView redline(@PathVariable Long id) {
        return service.redline(id);
    }

    /** Theme A4: a named person releases a HELD narrative over the checks it failed, with a reason. */
    @PostMapping("/narratives/{id}/release")
    public ProposalCommentary release(@PathVariable Long id, @RequestBody(required = false) AiCamDtos.ReleaseRequest body,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.releaseNarrative(id, body == null ? null : body.reason(), actor);
    }

    /** Theme A2: the figures of one narrative with their document / page / paragraph anchors. */
    @GetMapping("/narratives/{id}/evidence")
    public Map<String, Object> evidence(@PathVariable Long id,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.evidence(id, actor);
    }

    /** Theme A2: the viewer's file — one of the deal's documents this memo sent to AI CAM, byte-identical. */
    @GetMapping("/applications/{ref}/memos/{id}/documents/{docId}/file")
    public ResponseEntity<byte[]> documentFile(@PathVariable String ref, @PathVariable Long id, @PathVariable Long docId,
                                               @RequestHeader(value = "X-Actor", required = false) String actor) {
        AiCamMemoService.DocumentBytes f = service.documentFile(ref, id, docId, actor);
        return bytes(f, "inline");
    }

    /** Theme A6: AI CAM's Word / PDF export of the memo (draft banner, memo and template version on it). */
    @GetMapping("/applications/{ref}/memos/{id}/export.{format}")
    public ResponseEntity<byte[]> export(@PathVariable String ref, @PathVariable Long id, @PathVariable String format,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return bytes(service.export(ref, id, format, actor), "attachment");
    }

    private static ResponseEntity<byte[]> bytes(AiCamMemoService.DocumentBytes f, String disposition) {
        MediaType type;
        try {
            type = MediaType.parseMediaType(f.contentType());
        } catch (Exception e) {
            type = MediaType.APPLICATION_OCTET_STREAM;
        }
        ContentDisposition cd = "inline".equals(disposition)
                ? ContentDisposition.inline().filename(f.fileName()).build()
                : ContentDisposition.attachment().filename(f.fileName()).build();
        return ResponseEntity.ok().contentType(type).header(HttpHeaders.CONTENT_DISPOSITION, cd.toString())
                .body(f.content());
    }

    @PostMapping("/narratives/{id}/review")
    public ProposalCommentary review(@PathVariable Long id, @RequestBody ReviewRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.reviewNarrative(id, body == null ? null : body.approve(), body == null ? null : body.note(), actor);
    }

    @PostMapping("/applications/{ref}/fallback-drafts")
    public List<ProposalCommentary> fallback(@PathVariable String ref, @RequestBody(required = false) FallbackRequest body,
                                             @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.fallbackDrafts(ref, body, actor);
    }

    @PostMapping("/figure-check")
    public NarrativeFigureCheck.FigureCheckResult figureCheck(@RequestBody FigureCheckRequest body) {
        return service.figureCheck(body == null ? null : body.applicationReference(), body == null ? null : body.text());
    }
}
