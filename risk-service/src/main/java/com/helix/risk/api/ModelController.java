package com.helix.risk.api;

import com.helix.risk.dto.ModelDtos.AdoptRequest;
import com.helix.risk.dto.ModelDtos.AnswerRequest;
import com.helix.risk.dto.ModelDtos.DiscardRequest;
import com.helix.risk.dto.ModelDtos.ModelView;
import com.helix.risk.service.ModelEngine;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/**
 * Configurable scoring-model API — resolves the right model for a deal, renders
 * the typed questionnaire (visibility rules, master-driven options, iterative
 * groups), captures answers, scores a weighted composite, and human-confirms.
 *
 * <p>The AI pre-fill (/suggest) produces RECOMMENDATIONS, which are not answers: they are not
 * scored, and /confirm refuses (403) until a named human has adopted or discarded each one. That
 * matters because a MODEL_DEFINITION flagged {@code ratingModelOfRecord} promotes a CONFIRMED
 * composite to the authoritative grade — see {@link com.helix.risk.service.ModelEngine}.</p>
 */
@RestController
@RequestMapping("/api/risk")
public class ModelController {

    private final ModelEngine engine;

    public ModelController(ModelEngine engine) {
        this.engine = engine;
    }

    @GetMapping("/{reference}/model")
    public ModelView render(@PathVariable String reference) {
        return engine.render(reference);
    }

    @PostMapping("/{reference}/model/resolve")
    public ModelView resolve(@PathVariable String reference,
                             @RequestParam(required = false) String sector) {
        return engine.resolve(reference, sector);
    }

    @PostMapping("/{reference}/model/answer")
    public ModelView answer(@PathVariable String reference,
                            @RequestBody AnswerRequest req,
                            // REQUIRED, like confirm/adopt/discard below and unlike its previous
                            // default of "risk.analyst". This endpoint can WITHDRAW the sign-off on
                            // a rating model of record, which is a named-human act; a defaulted
                            // actor would stamp MODEL_CONFIRMATION_WITHDRAWN as HUMAN against a
                            // header fallback, i.e. attribute to a person an act no person
                            // performed. /suggest keeps its default only because it is now REFUSED
                            // outright on a CONFIRMED instance and so can never unwind anything.
                            @RequestHeader("X-Actor") String actor) {
        return engine.answer(reference, req == null ? null : req.answers(), "HUMAN", actor);
    }

    @PostMapping("/{reference}/model/suggest")
    public ModelView suggest(@PathVariable String reference,
                             @RequestHeader(value = "X-Actor", defaultValue = "risk.analyst") String actor) {
        return engine.suggest(reference, actor);
    }

    /** The named-human gate: take ownership of the AI recommendation(s) so they can be scored. */
    @PostMapping("/{reference}/model/adopt")
    public ModelView adopt(@PathVariable String reference,
                           @RequestBody(required = false) AdoptRequest req,
                           @RequestHeader("X-Actor") String actor) {
        return engine.adopt(reference, req == null ? null : req.questionKeys(), actor);
    }

    /** Reject the AI recommendation(s) with a mandatory reason; no answer is written. */
    @PostMapping("/{reference}/model/discard")
    public ModelView discard(@PathVariable String reference,
                             @RequestBody DiscardRequest req,
                             @RequestHeader("X-Actor") String actor) {
        return engine.discard(reference, req == null ? null : req.questionKeys(),
                req == null ? null : req.reason(), actor);
    }

    @PostMapping("/{reference}/model/confirm")
    public ModelView confirm(@PathVariable String reference,
                             @RequestHeader("X-Actor") String actor) {
        return engine.confirm(reference, actor);
    }
}
