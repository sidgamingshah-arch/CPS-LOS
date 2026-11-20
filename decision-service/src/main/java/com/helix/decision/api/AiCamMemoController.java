package com.helix.decision.api;

import com.helix.decision.dto.AiCamDtos.EditRequest;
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

    @PostMapping("/narratives/{id}/edit")
    public ProposalCommentary edit(@PathVariable Long id, @RequestBody EditRequest body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.editNarrative(id, body == null ? null : body.narrative(), actor);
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
