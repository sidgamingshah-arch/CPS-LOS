package com.helix.decision.api;

import com.helix.common.web.ApiException;
import com.helix.decision.service.DecisionMemoryAnswerService;
import com.helix.decision.service.DecisionMemoryService;
import com.helix.decision.service.DecisionMemoryService.Filters;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * Decision memory (F2): search past decisions, amendments and closures with filters and ranking, read one entry with
 * its cited passages, discover related entities, find precedents for a live case, count recurring conditions /
 * deviations, outcomes and turnaround, and ask cited questions. Every read is limited to the reader's scope (X-Actor
 * required, 400 without) and states it. Read-only over the rows of record; the answers and narratives are advisory.
 */
@RestController
@RequestMapping("/api/decision-memory")
public class DecisionMemoryController {

    private final DecisionMemoryService memory;
    private final DecisionMemoryAnswerService answers;

    public DecisionMemoryController(DecisionMemoryService memory, DecisionMemoryAnswerService answers) {
        this.memory = memory;
        this.answers = answers;
    }

    @GetMapping("/status")
    public Map<String, Object> status(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.status(actor);
    }

    /** Rebuild the derived index now ({@code full=true}: every entry, re-reading every owner). Writes only the index. */
    @PostMapping("/index")
    public Map<String, Object> reindex(@RequestParam(defaultValue = "false") boolean full,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.reindex(full, actor);
    }

    @GetMapping("/search")
    public Map<String, Object> search(@RequestParam(required = false) String q,
                                      @RequestParam(required = false) String kind,
                                      @RequestParam(required = false) String outcome,
                                      @RequestParam(required = false) String segment,
                                      @RequestParam(required = false) String sector,
                                      @RequestParam(required = false) String grade,
                                      @RequestParam(required = false) String authority,
                                      @RequestParam(required = false) String requestType,
                                      @RequestParam(required = false) String counterpartyRef,
                                      @RequestParam(required = false) String from,
                                      @RequestParam(required = false) String to,
                                      @RequestParam(required = false) Double minAmount,
                                      @RequestParam(required = false) Double maxAmount,
                                      @RequestParam(required = false) String currency,
                                      @RequestParam(required = false) Integer limit,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.search(new Filters(q, kind, outcome, segment, sector, grade, authority, requestType, counterpartyRef,
                date(from, "from"), date(to, "to"), minAmount, maxAmount, currency, limit), actor);
    }

    @GetMapping("/entries/{entryKey}")
    public Map<String, Object> entry(@PathVariable String entryKey,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.entry(entryKey, actor);
    }

    @GetMapping("/related")
    public Map<String, Object> related(@RequestParam(required = false) String counterpartyRef,
                                       @RequestParam(required = false) String applicationReference,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.related(counterpartyRef, applicationReference, actor);
    }

    @GetMapping("/precedents/{reference}")
    public Map<String, Object> precedents(@PathVariable String reference,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.precedents(reference, actor);
    }

    @GetMapping("/analytics")
    public Map<String, Object> analytics(@RequestParam(required = false) String from,
                                         @RequestParam(required = false) String to,
                                         @RequestParam(required = false) String period,
                                         @RequestParam(required = false) String segment,
                                         @RequestParam(required = false) String authority,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return memory.analytics(date(from, "from"), date(to, "to"), period, segment, authority, actor);
    }

    public record NarrativeRequest(String from, String to, String period, String segment, String authority) {
    }

    @PostMapping("/analytics/narrative")
    public Map<String, Object> narrative(@RequestBody(required = false) NarrativeRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        NarrativeRequest r = req == null ? new NarrativeRequest(null, null, null, null, null) : req;
        return answers.analyticsNarrative(date(r.from(), "from"), date(r.to(), "to"), r.period(), r.segment(), r.authority(), actor);
    }

    public record AskRequest(String question, String kind, String outcome, String segment, String sector, String grade,
                             String authority, String requestType, String counterpartyRef, String from, String to,
                             Double minAmount, Double maxAmount, String currency) {
    }

    @PostMapping("/ask")
    public Map<String, Object> ask(@RequestBody AskRequest req,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (req == null) throw ApiException.badRequest("question is required");
        return answers.ask(req.question(), new Filters(null, req.kind(), req.outcome(), req.segment(), req.sector(), req.grade(),
                req.authority(), req.requestType(), req.counterpartyRef(), date(req.from(), "from"), date(req.to(), "to"),
                req.minAmount(), req.maxAmount(), req.currency(), null), actor);
    }

    @GetMapping("/answers")
    public List<Map<String, Object>> recent(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return answers.recent(actor);
    }

    static LocalDate date(String s, String field) {
        if (s == null || s.isBlank()) return null;
        try {
            return LocalDate.parse(s.strip());
        } catch (Exception e) {
            throw ApiException.badRequest(field + " must be a date (YYYY-MM-DD)");
        }
    }
}
