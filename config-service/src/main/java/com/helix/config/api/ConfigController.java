package com.helix.config.api;

import com.helix.config.client.AutoscoringClient;
import com.helix.config.client.LimitFxClient;
import com.helix.config.entity.JurisdictionProfile;
import com.helix.config.entity.RulePack;
import com.helix.config.service.ConfigService;
import com.helix.config.service.DoaMatrixValidator;
import com.helix.config.service.PdCalibrationHealth;
import com.helix.config.service.PdCalibrationValidator;
import com.helix.config.service.RulePackSignoffService;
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

@RestController
@RequestMapping("/api")
public class ConfigController {

    private final ConfigService configService;
    private final RulePackSignoffService signoffService;
    private final PdCalibrationHealth pdHealth;
    private final AutoscoringClient autoscoring;
    private final LimitFxClient limitFx;

    public ConfigController(ConfigService configService, RulePackSignoffService signoffService,
                            PdCalibrationHealth pdHealth, AutoscoringClient autoscoring, LimitFxClient limitFx) {
        this.configService = configService;
        this.signoffService = signoffService;
        this.pdHealth = pdHealth;
        this.autoscoring = autoscoring;
        this.limitFx = limitFx;
    }

    @GetMapping("/jurisdictions")
    public List<JurisdictionProfile> jurisdictions() {
        return configService.listProfiles();
    }

    @GetMapping("/jurisdictions/{code}")
    public JurisdictionProfile jurisdiction(@PathVariable String code) {
        return configService.getProfile(code);
    }

    /** Fetch the active rule pack of a given type for a jurisdiction (consumed by other services). */
    @GetMapping("/rulepacks")
    public RulePack activePack(@RequestParam String jurisdiction, @RequestParam String type) {
        return configService.activePack(jurisdiction, type);
    }

    @GetMapping("/rulepacks/history")
    public List<RulePack> history(@RequestParam String jurisdiction, @RequestParam String type) {
        return configService.packHistory(jurisdiction, type);
    }

    /**
     * A version by pack code + version, active or not — how risk-service's Calibration Impact Preview
     * reads the draft it previews (additive; {@code GET /rulepacks/drafts} lists half-signed drafts too).
     */
    @GetMapping("/rulepacks/lookup")
    public RulePack lookup(@RequestParam String code, @RequestParam int version) {
        return configService.lookup(code, version);
    }

    /** The jurisdiction's effective RATING_PD_MAP against PdCalibrationValidator (reports; changes nothing). */
    @GetMapping("/rulepacks/pd-calibration/status")
    public Map<String, Object> pdCalibrationStatus(@RequestParam String jurisdiction) {
        return pdHealth.status(jurisdiction);
    }

    @GetMapping("/rulepacks/{id}")
    public RulePack pack(@PathVariable Long id) {
        return configService.getPack(id);
    }

    /**
     * Dual sign-off. X-Actor is REQUIRED with no default ((i)#13): a header-less call used to be
     * attributed to an invented 'policy.officer'. Missing header → 400.
     */
    @PostMapping("/rulepacks/{id}/signoff")
    public RulePack signOff(@PathVariable Long id,
                            @RequestParam String control,
                            @RequestHeader("X-Actor") String actor) {
        return signoffService.signOff(id, control, actor);
    }

    /** Sign-off readiness for the current actor (X-Actor optional). Makes no outbound call. */
    @GetMapping("/rulepacks/{id}/readiness")
    public ConfigService.SignoffReadiness readiness(@PathVariable Long id,
                                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return signoffService.readiness(id, actor);
    }

    /** Records that the actor viewed risk-service's Calibration Impact Preview for this version. */
    @PostMapping("/rulepacks/{id}/preview-ack")
    public RulePack previewAck(@PathVariable Long id, @RequestHeader("X-Actor") String actor) {
        return signoffService.previewAck(id, actor);
    }

    /**
     * G6 — propose a NEW draft rule-pack version (maker). effectiveFrom optional (defaults today).
     * X-Actor is REQUIRED with no default ((i)#13): a header-less call used to be attributed to an
     * invented 'config.author'. Missing header → 400.
     */
    @PostMapping("/rulepacks")
    public RulePack create(@RequestBody CreateRulePackRequest req,
                           @RequestHeader("X-Actor") String actor) {
        // A hand-authored RATING_PD_MAP is the labelled offline path of the Auto-scoring import, so the
        // trail records whether the module was up. Probed HERE, before the draft transaction opens.
        Boolean moduleAvailable = PdCalibrationValidator.isPdMap(req.type()) ? autoscoring.available() : null;
        // A DOA_MATRIX's currency must be one limit-service's FX table can quote (P0-3a): read HERE, before
        // the draft transaction opens; unreadable is a 502 and nothing is drafted. Identity first, so a
        // header-less or non-human maker keeps its 400 / 403 whatever limit-service's state.
        java.util.Set<String> fxQuotable = null;
        if (DoaMatrixValidator.isDoaMatrix(req.type())) {
            configService.requireNamedMaker(actor);
            fxQuotable = limitFx.quotableCurrencies();
        }
        return configService.createDraft(req.jurisdiction(), req.type(), req.code(),
                req.payload(), req.effectiveFrom(), actor, req.rationale(), moduleAvailable, fxQuotable);
    }

    /**
     * Dry-run of the DOA_MATRIX gate on a payload (no write, no actor needed): exactly the problems a draft
     * of it would be refused with, the FX table read live. 502 when limit-service cannot be read.
     */
    @PostMapping("/rulepacks/doa-matrix/validate")
    public Map<String, Object> validateDoaMatrix(@RequestBody Map<String, Object> payload) {
        java.util.Set<String> fx = limitFx.quotableCurrencies();
        List<String> problems = configService.doaMatrixProblems(payload, fx);
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("valid", problems.isEmpty());
        out.put("problems", problems);
        out.put("matrixCurrency", DoaMatrixValidator.declaredCurrency(payload));
        out.put("fxQuotable", fx);
        return out;
    }

    /**
     * The jurisdiction's EFFECTIVE DOA_MATRIX against DoaMatrixValidator — REPORTS, changes nothing: an
     * active pack keeps routing exactly as it does today; only a new version must pass.
     */
    @GetMapping("/rulepacks/doa-matrix/status")
    public Map<String, Object> doaMatrixStatus(@RequestParam String jurisdiction) {
        RulePack active = configService.activePackOrNull(jurisdiction, DoaMatrixValidator.TYPE);
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("jurisdiction", jurisdiction);
        if (active == null) {
            out.put("active", null);
            return out;
        }
        List<String> problems = configService.doaMatrixProblems(active.getPayload(), null);
        out.put("active", Map.of("id", active.getId(), "code", active.getCode(), "version", active.getVersion()));
        out.put("passesValidator", problems.isEmpty());
        out.put("problems", problems);
        out.put("note", "Reported only: an active pack is never re-judged, so routing on it is unchanged. FX "
                + "quotability is not read here (it is verified at draft and sign-off).");
        return out;
    }

    /** G6 — checker queue: unsigned, inactive drafts awaiting sign-off. */
    @GetMapping("/rulepacks/drafts")
    public List<RulePack> drafts() {
        return configService.draftQueue();
    }

    // rationale is optional (older callers omit it → null).
    public record CreateRulePackRequest(String jurisdiction, String type, String code,
                                        Map<String, Object> payload, LocalDate effectiveFrom,
                                        String rationale) {}
}
