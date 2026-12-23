package com.helix.limit.api;

import com.helix.limit.entity.EodBatchRun;
import com.helix.limit.service.EodService;
import jakarta.validation.constraints.NotBlank;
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
 * EOD batch for limit management: FX rate refresh + currency revaluation +
 * utilisation reconciliation. Surface area for the ops desk (run, browse history,
 * view per-run revaluations and variances).
 */
@RestController
@RequestMapping("/api/limits/eod")
public class EodController {

    public record FxRefreshRequest(@NotBlank String currency, double rate) {
    }

    public record FxProposalRequest(@NotBlank String currency, double rate, String reason) {
    }

    public record FxDecisionRequest(String note) {
    }

    private final EodService eod;

    public EodController(EodService eod) {
        this.eod = eod;
    }

    private com.helix.limit.service.FxStoreBaseGuard storeBase;

    @org.springframework.beans.factory.annotation.Autowired
    void setStoreBase(com.helix.limit.service.FxStoreBaseGuard storeBase) {
        this.storeBase = storeBase;
    }

    @GetMapping("/fx")
    public Map<String, Object> fx() {
        return eod.fxView();
    }

    /**
     * U2 lane b: the FX base this store was built in (its {@code fx_store_base} record: currency, source and time)
     * beside the configured {@code helix.deployment.base-currency}. Read-only; once the service is up the two are equal
     * ({@code FxStoreBaseGuard} refuses a boot where they differ).
     */
    @GetMapping("/fx/base")
    public Map<String, Object> fxBase() {
        com.helix.limit.entity.FxStoreBase r = storeBase.record();
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("configuredBase", com.helix.limit.service.FxService.base());
        out.put("recordedBase", r == null ? null : r.getBaseCurrency());
        out.put("source", r == null ? null : r.getBaseSource());
        out.put("recordedAt", r == null || r.getRecordedAt() == null ? null : r.getRecordedAt().toString());
        return out;
    }

    /**
     * Direct refresh of one rate. No default actor: the FX table decides cross-currency DoA routing, so
     * the writer must be named (400) and hold a permitted role (403), and the move must sit inside the day
     * band (409 {@code FX_OUT_OF_BAND} — a larger move goes through {@code /fx/proposals}).
     */
    @PostMapping("/fx/refresh")
    public Map<String, Object> refreshFx(@RequestBody FxRefreshRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eod.refreshFx(req.currency(), req.rate(), actor);
    }

    /** Maker-checker FX moves: list (newest first). */
    @GetMapping("/fx/proposals")
    public List<Map<String, Object>> fxProposals() {
        return eod.fxProposals();
    }

    /** Maker leg: propose a move outside the day band, or a currency's first rate. */
    @PostMapping("/fx/proposals")
    public Map<String, Object> proposeFx(@RequestBody FxProposalRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eod.proposeFx(req.currency(), req.rate(), req.reason(), actor);
    }

    /** Checker leg: a second named person applies the proposal (403 for the maker, 409 when stale). */
    @PostMapping("/fx/proposals/{id}/approve")
    public Map<String, Object> approveFx(@PathVariable String id,
                                         @RequestBody(required = false) FxDecisionRequest req,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eod.approveFx(id, req == null ? null : req.note(), actor);
    }

    /** Closes a PENDING proposal without moving the rate (WITHDRAWN when the maker closes it). */
    @PostMapping("/fx/proposals/{id}/reject")
    public Map<String, Object> rejectFx(@PathVariable String id,
                                        @RequestBody(required = false) FxDecisionRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return eod.rejectFx(id, req == null ? null : req.note(), actor);
    }

    @PostMapping("/run")
    public EodBatchRun run(@RequestHeader(value = "X-Actor", defaultValue = "eod.batch") String actor) {
        return eod.runEod(actor);
    }

    @GetMapping("/runs")
    public List<EodBatchRun> runs() {
        return eod.runList();
    }

    @GetMapping("/runs/{id}")
    public Map<String, Object> runDetail(@PathVariable Long id) {
        return eod.runDetail(id);
    }
}
