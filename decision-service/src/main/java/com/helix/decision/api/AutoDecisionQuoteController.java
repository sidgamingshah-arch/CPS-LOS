package com.helix.decision.api;

import com.helix.decision.entity.AutoDecisionQuote;
import com.helix.decision.service.AutoDecisionQuoteService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * BDB week 3, lane b (H.7) — the INDICATIVE quote of the automated decision lane. A quote is recorded and never a
 * credit decision; it writes nothing but its own row and its audit event.
 */
@RestController
@RequestMapping("/api/auto-decision")
public class AutoDecisionQuoteController {

    private final AutoDecisionQuoteService quotes;

    public AutoDecisionQuoteController(AutoDecisionQuoteService quotes) {
        this.quotes = quotes;
    }

    @GetMapping("/quote/context")
    public Map<String, Object> context(@RequestParam(required = false) String jurisdiction) {
        return quotes.context(jurisdiction);
    }

    @PostMapping("/quote")
    public AutoDecisionQuote quote(@RequestBody(required = false) Map<String, Object> body,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.quote(body, actor);
    }

    @GetMapping("/quotes")
    public List<AutoDecisionQuote> mine(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.mine(actor);
    }

    @GetMapping("/quotes/{id}")
    public AutoDecisionQuote one(@PathVariable Long id, @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.one(id, actor);
    }

    @GetMapping("/quotes/{id}/replay")
    public Map<String, Object> replay(@PathVariable Long id,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.replay(id, actor);
    }

    @GetMapping("/quotes/{id}/print")
    public ResponseEntity<String> print(@PathVariable Long id,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return quotes.print(id, actor);
    }
}
