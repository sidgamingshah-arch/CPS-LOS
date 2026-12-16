package com.helix.decision.api;

import com.helix.decision.service.DealDocumentQaService;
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
 * Cross-document questions over one deal's documents (E3): {@code POST /api/deal-documents/{ref}/ask {question}}
 * (X-Actor a named person; cited to document, page and block, or an abstention) and {@code GET .../answers}.
 */
@RestController
@RequestMapping("/api/deal-documents")
public class DealDocumentQaController {

    private final DealDocumentQaService qa;

    public DealDocumentQaController(DealDocumentQaService qa) {
        this.qa = qa;
    }

    public record AskRequest(String question) {
    }

    @PostMapping("/{ref}/ask")
    public Map<String, Object> ask(@PathVariable String ref, @RequestBody(required = false) AskRequest req,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return qa.ask(ref, req == null ? null : req.question(), actor);
    }

    @GetMapping("/{ref}/answers")
    public List<Map<String, Object>> answers(@PathVariable String ref) {
        return qa.recent(ref);
    }
}
