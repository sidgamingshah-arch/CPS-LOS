package com.helix.origination.api;

import com.helix.common.lang.LanguageDetector;
import com.helix.origination.service.CrossLingualService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Cross-lingual document AI (E3) on a deal document — advisory, beside the original:
 * <ul>
 *   <li>{@code GET  /api/doc-intel/documents/{id}/pages} — pages, paragraphs and tables with per-page / per-block
 *       language;</li>
 *   <li>{@code POST /api/doc-intel/documents/{id}/translations {targetLanguage, pages?}} — a side-by-side translation
 *       (X-Actor a named person);</li>
 *   <li>{@code GET  /api/doc-intel/documents/{id}/translations}, {@code GET /api/doc-intel/translations/{id}};</li>
 *   <li>{@code POST /api/doc-intel/translations/{id}/verify|reject {note}} — a person other than the requester;</li>
 *   <li>{@code GET  /api/doc-intel/languages} — the languages detection names and the glossary pairs in force;</li>
 *   <li>{@code GET  /api/applications/{ref}/documents/corpus} — every block of the deal's documents, the read the
 *       cross-document Q&amp;A (decision-service) retrieves over.</li>
 * </ul>
 */
@RestController
public class CrossLingualController {

    private final CrossLingualService service;

    public CrossLingualController(CrossLingualService service) {
        this.service = service;
    }

    public record TranslateDocumentRequest(String targetLanguage, List<Integer> pages) {
    }

    public record ReviewRequest(String note) {
    }

    @GetMapping("/api/doc-intel/documents/{docId}/pages")
    public Map<String, Object> pages(@PathVariable Long docId) {
        return service.pages(docId);
    }

    @PostMapping("/api/doc-intel/documents/{docId}/translations")
    public Map<String, Object> translate(@PathVariable Long docId, @RequestBody(required = false) TranslateDocumentRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.translate(docId, req == null ? null : req.targetLanguage(), req == null ? null : req.pages(), actor);
    }

    @GetMapping("/api/doc-intel/documents/{docId}/translations")
    public List<Map<String, Object>> translations(@PathVariable Long docId) {
        return service.list(docId);
    }

    @GetMapping("/api/doc-intel/translations/{id}")
    public Map<String, Object> translation(@PathVariable Long id) {
        return service.get(id);
    }

    @PostMapping("/api/doc-intel/translations/{id}/verify")
    public Map<String, Object> verify(@PathVariable Long id, @RequestBody(required = false) ReviewRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.review(id, true, req == null ? null : req.note(), actor);
    }

    @PostMapping("/api/doc-intel/translations/{id}/reject")
    public Map<String, Object> reject(@PathVariable Long id, @RequestBody(required = false) ReviewRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return service.review(id, false, req == null ? null : req.note(), actor);
    }

    @GetMapping("/api/doc-intel/languages")
    public Map<String, Object> languages(@RequestParam(required = false) String target) {
        Map<String, Object> out = new LinkedHashMap<>();
        List<Map<String, Object>> langs = new ArrayList<>();
        for (String code : LanguageDetector.supported()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", code);
            m.put("name", LanguageDetector.nameOf(code));
            langs.add(m);
        }
        out.put("languages", langs);
        out.put("detectionMethod", LanguageDetector.METHOD);
        String tgt = target == null || target.isBlank() ? "en" : target.strip();
        List<Map<String, Object>> pairs = new ArrayList<>();
        for (String src : LanguageDetector.supported()) {
            if (src.equals(tgt)) continue;
            CrossLingualService.GlossaryRead g = service.glossary(src, tgt);
            if (g.terms().isEmpty() && !"MASTER".equals(g.source())) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("pair", src + "-" + tgt);
            m.put("source", g.source());
            m.put("version", g.version());
            m.put("terms", g.terms().size());
            pairs.add(m);
        }
        out.put("glossaryPairs", pairs);
        out.put("learning", "None: the glossary changes only through a maker-checker TRANSLATION_GLOSSARY edit; nothing a "
                + "model answers or a reviewer accepts is written back.");
        return out;
    }

    @GetMapping("/api/applications/{ref}/documents/corpus")
    public Map<String, Object> corpus(@PathVariable String ref) {
        return service.corpus(ref);
    }
}
