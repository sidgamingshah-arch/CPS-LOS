package com.helix.risk.service;

import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.ModelInstance;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingHistory;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The calibration a rating row was produced under: the RATING_PD_MAP / LGD_MAP / SCORECARD packs,
 * the model-of-record (when one set the grade) and the calibration's source + reference.
 *
 * <p>Pins are stamped from the packs the scoring run ACTUALLY used — the same {@link RulePackDto}
 * objects that fed {@link RatingEngine} — never re-read afterwards. Nothing here computes a figure;
 * it only records where the figures came from, so that activating a new pack version moves no
 * existing rating, and a later movement can remap through the pack the rating was rated under.</p>
 */
public record CalibrationPin(String jurisdiction,
                             Long pdPackId, String pdPackCode, Integer pdPackVersion,
                             String lgdPackCode, Integer lgdPackVersion,
                             String scorecardPackCode, Integer scorecardPackVersion,
                             String modelKey, Integer modelVersion,
                             String calibrationSource, String calibrationRef) {

    /** Written by {@code RiskService.rate} from the packs that scored the row. */
    public static final String BASIS_STAMPED = "STAMPED";
    /** Reconstructed by risk V109.15 from the provenance text (truthful or NULL). */
    public static final String BASIS_BACKFILLED = "BACKFILLED";
    /**
     * A legacy row's PD pin written by a later override / modifier (the PD it carries was just mapped
     * through that pack). Applies to the PD pin only: any LGD / scorecard / model pin on the row keeps
     * its BACKFILLED origin.
     */
    public static final String BASIS_STAMPED_ON_MOVE = "STAMPED_ON_MOVE";

    /** The code RatingEngine labels a built-in scorecard with ({@code scorecardSource}). */
    public static final String BUILT_IN_SCORECARD = RatingEngine.BUILT_IN_SOURCE;

    /**
     * The pin of a fresh scoring run.
     *
     * @param scorecardUsedOrNull the SCORECARD pack that actually scored the deal, or null when
     *                            RatingEngine fell back to its built-in constants
     * @param moiOrNull           the confirmed model-of-record instance when it set the grade
     */
    public static CalibrationPin atRating(String jurisdiction, RulePackDto pd, RulePackDto lgd,
                                          RulePackDto scorecardUsedOrNull, ModelInstance moiOrNull) {
        PdCalibrationInspector.Coverage cov = PdCalibrationInspector.coverage(pd);
        return new CalibrationPin(
                jurisdiction,
                pdPackIdOf(pd), pd.code(), pd.version(),
                lgd == null ? null : lgd.code(), lgd == null ? null : lgd.version(),
                scorecardUsedOrNull == null ? BUILT_IN_SCORECARD : scorecardUsedOrNull.code(),
                scorecardUsedOrNull == null ? 0 : scorecardUsedOrNull.version(),
                moiOrNull == null ? null : moiOrNull.getModelKey(),
                moiOrNull == null ? null : moiOrNull.getModelVersion(),
                PdCalibrationInspector.source(pd, cov),
                PdCalibrationInspector.ref(pd));
    }

    /** Version 0 is ConfigClient's built-in table, not a config-service pack: it has no id. */
    private static Long pdPackIdOf(RulePackDto pd) {
        return pd == null || pd.version() <= 0 ? null : pd.id();
    }

    /** Sets every pin and the basis. Jurisdiction is set by the caller (RiskService.rate). */
    public void applyTo(Rating r, String basis) {
        r.setPdPackId(pdPackId);
        r.setPdPackCode(pdPackCode);
        r.setPdPackVersion(pdPackVersion);
        r.setLgdPackCode(lgdPackCode);
        r.setLgdPackVersion(lgdPackVersion);
        r.setScorecardPackCode(scorecardPackCode);
        r.setScorecardPackVersion(scorecardPackVersion);
        r.setModelKey(modelKey);
        r.setModelVersion(modelVersion);
        r.setCalibrationSource(calibrationSource);
        r.setCalibrationRef(calibrationRef);
        r.setPinBasis(basis);
    }

    /**
     * Stamps ONLY the PD pin of a legacy (unpinned) row, after its PD was mapped through {@code pd} by
     * a movement. Never called with a version-0 pack picked up during an outage: that would bind the
     * row to the built-in table forever after config-service recovers.
     */
    public static void applyPdPinOnly(Rating r, RulePackDto pd) {
        r.setPdPackId(pdPackIdOf(pd));
        r.setPdPackCode(pd.code());
        r.setPdPackVersion(pd.version());
        r.setCalibrationSource(PdCalibrationInspector.source(pd));
        r.setCalibrationRef(PdCalibrationInspector.ref(pd));
        r.setPinBasis(BASIS_STAMPED_ON_MOVE);
    }

    /** Snapshot of the row's pins onto a history row, verbatim (same transaction, never recomputed). */
    public static void copy(Rating from, RatingHistory to) {
        to.setPdPackId(from.getPdPackId());
        to.setPdPackCode(from.getPdPackCode());
        to.setPdPackVersion(from.getPdPackVersion());
        to.setLgdPackCode(from.getLgdPackCode());
        to.setLgdPackVersion(from.getLgdPackVersion());
        to.setScorecardPackCode(from.getScorecardPackCode());
        to.setScorecardPackVersion(from.getScorecardPackVersion());
        to.setModelKey(from.getModelKey());
        to.setModelVersion(from.getModelVersion());
        to.setCalibrationSource(from.getCalibrationSource());
        to.setCalibrationRef(from.getCalibrationRef());
        to.setPinBasis(from.getPinBasis());
    }

    public String pdLabel() {
        return pdPackCode + " v" + pdPackVersion;
    }

    /**
     * The {@code pdCalibration} block of the score breakdown: which PD map the row's PD was mapped
     * through, how much of the ladder it covers, and whether it served {@code grade} itself. Always a
     * FRESH map (Hibernate's dirty check compares the converted JSON, so an in-place edit of a loaded
     * breakdown is not reliably persisted).
     *
     * @param basis how this PD was mapped: STAMPED at scoring, or the remap basis of a movement
     */
    public static Map<String, Object> breakdownBlock(RulePackDto pd, String grade, String jurisdiction, String basis) {
        PdCalibrationInspector.Coverage cov = PdCalibrationInspector.coverage(pd);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("packId", pdPackIdOf(pd));
        m.put("packCode", pd.code());
        m.put("packVersion", pd.version());
        m.put("jurisdiction", jurisdiction);
        m.put("source", PdCalibrationInspector.source(pd, cov));
        m.put("coverage", cov.label());
        m.put("missingGrades", cov.missingGrades());
        m.put("grade", grade);
        m.put("gradeServedByPack", PdCalibrationInspector.servesGrade(pd, grade));
        m.put("basis", basis);
        if (PdCalibrationInspector.attributedToAutoscoring(pd)) {
            Map<String, Object> cal = PdCalibrationInspector.calibrationBlock(pd);
            Map<String, Object> c = new LinkedHashMap<>();
            c.put("modelCode", cal.get("modelCode"));
            c.put("revisionId", cal.get("revisionId"));
            c.put("revisionHash", cal.get("revisionHash"));
            if (cal.get("revision") != null) {
                c.put("revision", cal.get("revision"));
            }
            m.put("calibration", c);
        }
        return m;
    }
}
