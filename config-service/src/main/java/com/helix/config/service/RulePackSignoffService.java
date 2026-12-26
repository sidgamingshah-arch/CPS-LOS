package com.helix.config.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.ingest.Canonical;
import com.helix.common.web.ApiException;
import com.helix.config.client.AutoscoringClient;
import com.helix.config.client.LimitFxClient;
import com.helix.config.client.RiskPreviewClient;
import com.helix.config.entity.RulePack;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;

/**
 * The sign-off and impact-preview orchestrator the controller calls. Deliberately NOT transactional:
 * every outbound call (Auto-scoring re-verification, risk-service preview) happens here with no
 * database connection held, then one short {@code @Transactional} {@link ConfigService} method writes.
 *
 * <p>That ordering is mandatory, not tidy. config-service runs SQLite on a one-connection pool, and
 * risk-service's preview reads the draft back from config-service — a transaction held across that
 * call would deadlock until the read timeout.</p>
 */
@Service
public class RulePackSignoffService {

    private final ConfigService configService;
    private final AutoscoringCalibrationImportService importService;
    private final RiskPreviewClient riskPreview;
    private final AutoscoringClient autoscoring;
    private final ObjectMapper json;
    private final LimitFxClient limitFx;
    private final com.helix.config.client.DecisionPreviewClient decisionPreview;
    private final com.helix.config.client.StagingPreviewClient stagingPreview;

    public RulePackSignoffService(ConfigService configService, AutoscoringCalibrationImportService importService,
                                  RiskPreviewClient riskPreview, AutoscoringClient autoscoring, ObjectMapper json,
                                  LimitFxClient limitFx, com.helix.config.client.DecisionPreviewClient decisionPreview,
                                  com.helix.config.client.StagingPreviewClient stagingPreview) {
        this.decisionPreview = decisionPreview;
        this.stagingPreview = stagingPreview;
        this.configService = configService;
        this.importService = importService;
        this.riskPreview = riskPreview;
        this.autoscoring = autoscoring;
        this.json = json;
        this.limitFx = limitFx;
    }

    /**
     * Identity refusals FIRST (a role-less signer is 403 even when the module is down), then — for an
     * inactive imported RATING_PD_MAP — the source revision is re-fetched and re-verified outside the
     * transaction, then {@link ConfigService#signOff} re-checks everything inside it and writes.
     */
    public RulePack signOff(Long id, String control, String actor) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor (a named human) is required to sign off a rule pack");
        }
        ConfigService.Control c = ConfigService.Control.parse(control);
        RulePack pack = configService.getPack(id);
        List<ConfigService.Refusal> identity = configService.identityRefusals(pack, c, actor);
        if (!identity.isEmpty()) throw identity.get(0).toException();

        Canonical.PdCalibration refetched = null;
        if (!pack.isActive() && PdCalibrationValidator.isPdMap(pack.getType()) && pack.isImported()) {
            Map<String, Object> cal = PdCalibrationValidator.calibrationOf(pack);
            try {
                refetched = importService.fetchVerified(String.valueOf(cal.get("modelCode")),
                        String.valueOf(cal.get("revisionId")), actor);
            } catch (ApiException e) {
                if (e.getStatus() == HttpStatus.BAD_GATEWAY) {
                    throw new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring (module at " + autoscoring.baseUrl()
                            + ") could not be read, so the source revision of this imported calibration cannot be "
                            + "re-verified and the sign-off is refused. Hand-authored packs are unaffected; retry when "
                            + "the module is back. (" + e.getMessage() + ")");
                }
                if (e.getStatus() == HttpStatus.NOT_FOUND) {
                    throw ApiException.conflict("RATING_PD_MAP sign-off refused — the source revision "
                            + cal.get("modelCode") + " " + cal.get("revisionId") + " is no longer served by "
                            + "Auto-scoring: " + e.getMessage());
                }
                throw e;
            }
        }
        // An inactive DOA_MATRIX's currency is re-verified against limit-service's FX table HERE, outside the
        // transaction (unreadable -> 502, nothing written); ConfigService re-runs DoaMatrixValidator inside it.
        java.util.Set<String> fxQuotable = null;
        if (!pack.isActive() && DoaMatrixValidator.isDoaMatrix(pack.getType())) {
            fxQuotable = limitFx.quotableCurrencies();
        }
        return configService.signOff(id, control, actor, refetched, fxQuotable);
    }

    /**
     * Records that {@code actor} viewed risk-service's Calibration Impact Preview for this version. The
     * preview is read here (outside any transaction) and only its sha256 is stored, with the HUMAN
     * acknowledgement. The preview writes nothing; neither does a refused acknowledgement.
     */
    public RulePack previewAck(Long id, String actor) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor (a named human) is required to record the impact preview");
        }
        RulePack pack = configService.getPack(id);
        List<ConfigService.Refusal> refusals = configService.previewAckRefusals(pack, actor);
        if (!refusals.isEmpty()) throw refusals.get(0).toException();

        String source = ConfigService.previewSource(pack);
        String body = switch (source) {
            case "decision-service" -> decisionPreview.preview(pack.getCode(), pack.getVersion(), actor);
            case "portfolio-service" -> stagingPreview.preview(pack.getCode(), pack.getVersion(), actor);
            default -> riskPreview.preview(pack.getCode(), pack.getVersion(), actor);
        };
        Map<String, Object> parsed;
        try {
            parsed = json.readValue(body, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, source + " answered the impact preview "
                    + "with something that is not a JSON object; nothing was recorded");
        }
        if (parsed == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, source + " answered an empty impact "
                    + "preview; nothing was recorded");
        }
        Object echoedCode = parsed.get("packCode");
        Object echoedVersion = parsed.get("version");
        if (echoedCode != null && !pack.getCode().equals(String.valueOf(echoedCode))) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, source + " previewed pack " + echoedCode
                    + ", not " + pack.getCode() + "; nothing was recorded");
        }
        if (echoedVersion instanceof Number n && n.intValue() != pack.getVersion()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, source + " previewed v" + n.intValue()
                    + ", not v" + pack.getVersion() + "; nothing was recorded");
        }
        return configService.recordPreviewAck(id, actor, ConfigService.sha256Hex(body));
    }

    /** Sign-off readiness for the screen. Makes NO outbound call. */
    public ConfigService.SignoffReadiness readiness(Long id, String actor) {
        return configService.readiness(id, actor);
    }
}
