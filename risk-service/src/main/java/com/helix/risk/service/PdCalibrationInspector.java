package com.helix.risk.service;

import com.helix.risk.dto.RulePackDto;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Pure reads over a RATING_PD_MAP pack: how much of the master ladder it covers, where its
 * calibration came from, and whether it serves a given grade. Nothing here moves a figure — it only
 * describes the pack a figure was (or would be) mapped through, for the rating pins and the impact
 * preview.
 *
 * <h2>Calibration source precedence</h2>
 * <ol>
 *   <li>{@link #SOURCE_BUILT_IN} — the pack is ConfigClient's outage fallback (version 0);</li>
 *   <li>{@link #SOURCE_PARTIAL_PACK} — some master-scale grade carries no numeric PD. The rating path
 *       keeps today's per-grade behaviour (correction (i)#14): a missing grade takes the built-in PD
 *       at scoring and the pack is NEVER swapped whole to BUILT_IN;</li>
 *   <li>{@link #SOURCE_AUTOSCORING} — the payload's {@code calibration} block carries the FULL import
 *       evidence the config half writes (source, modelCode, revisionId, revisionHash, importedBy).
 *       A block that merely CLAIMS the module without that evidence is not attributed to it: a
 *       hand-authored draft could otherwise put "AUTOSCORING" on the rating chip for a calibration
 *       nothing imported;</li>
 *   <li>{@link #SOURCE_RULE_PACK} — a hand-authored governed pack.</li>
 * </ol>
 */
public final class PdCalibrationInspector {

    public static final String TYPE = "RATING_PD_MAP";

    public static final String SOURCE_AUTOSCORING = "AUTOSCORING";
    public static final String SOURCE_RULE_PACK = "RULE_PACK";
    public static final String SOURCE_PARTIAL_PACK = "PARTIAL_PACK";
    public static final String SOURCE_BUILT_IN = "BUILT_IN";

    public static final String COVERAGE_TOTAL = "TOTAL";
    public static final String COVERAGE_PARTIAL = "PARTIAL";
    public static final String COVERAGE_BUILT_IN = "BUILT_IN";

    /** The payload key the config half reserves for calibration provenance (not a grade). */
    public static final String CALIBRATION_KEY = "calibration";

    /** Every field a calibration block must carry before risk attributes the PDs to Auto-scoring. */
    public static final List<String> IMPORT_EVIDENCE =
            List.of("source", "modelCode", "revisionId", "revisionHash", "importedBy");

    private PdCalibrationInspector() {
    }

    /** Ladder coverage of a pack. {@code builtIn} wins: the built-in table is total by construction. */
    public record Coverage(boolean builtIn, List<String> missingGrades) {
        public boolean partial() {
            return !builtIn && !missingGrades.isEmpty();
        }

        public String label() {
            return builtIn ? COVERAGE_BUILT_IN : partial() ? COVERAGE_PARTIAL : COVERAGE_TOTAL;
        }
    }

    public static boolean isBuiltIn(RulePackDto p) {
        return p == null || p.version() <= 0;
    }

    /** The master-scale grades (ladder order) whose payload value is not a JSON number. */
    public static Coverage coverage(RulePackDto p) {
        if (isBuiltIn(p)) {
            return new Coverage(true, List.of());
        }
        Map<String, Object> payload = p.payload() == null ? Map.of() : p.payload();
        List<String> missing = new ArrayList<>();
        for (String g : MasterScale.GRADES) {
            if (!(payload.get(g) instanceof Number)) {
                missing.add(g);
            }
        }
        return new Coverage(false, List.copyOf(missing));
    }

    /** The payload's {@code calibration} block, or an empty map. */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> calibrationBlock(RulePackDto p) {
        if (p == null || p.payload() == null) {
            return Map.of();
        }
        return p.payload().get(CALIBRATION_KEY) instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
    }

    /**
     * True only when the calibration block carries every field of the config half's import evidence
     * and names Auto-scoring. Compared case-insensitively against one constant.
     */
    public static boolean attributedToAutoscoring(RulePackDto p) {
        Map<String, Object> cal = calibrationBlock(p);
        if (cal.isEmpty()) {
            return false;
        }
        for (String k : IMPORT_EVIDENCE) {
            Object v = cal.get(k);
            if (v == null || String.valueOf(v).isBlank()) {
                return false;
            }
        }
        return SOURCE_AUTOSCORING.equals(String.valueOf(cal.get("source")).trim().toUpperCase(Locale.ROOT));
    }

    /** The calibration source to pin, by the precedence in the class comment. */
    public static String source(RulePackDto p, Coverage c) {
        if (c.builtIn()) {
            return SOURCE_BUILT_IN;
        }
        if (c.partial()) {
            return SOURCE_PARTIAL_PACK;
        }
        if (attributedToAutoscoring(p)) {
            return SOURCE_AUTOSCORING;
        }
        return SOURCE_RULE_PACK;
    }

    /**
     * True when the pack carries a calibration block that does NOT amount to the import evidence — it
     * is pinned RULE_PACK, and the rating path says so in its log (this class itself never logs, so
     * the read-only preview stays silent).
     */
    public static boolean claimsUnevidencedImport(RulePackDto p) {
        return !calibrationBlock(p).isEmpty() && !attributedToAutoscoring(p);
    }

    public static String source(RulePackDto p) {
        return source(p, coverage(p));
    }

    /** {@code String.valueOf(calibration.revisionId)} for an attributed import; null otherwise. */
    public static String ref(RulePackDto p) {
        if (!attributedToAutoscoring(p)) {
            return null;
        }
        Object rid = calibrationBlock(p).get("revisionId");
        return rid == null ? null : String.valueOf(rid);
    }

    /** True when the pack itself carries a numeric PD for {@code grade}. */
    public static boolean servesGrade(RulePackDto p, String grade) {
        return p != null && p.payload() != null && grade != null && p.payload().get(grade) instanceof Number;
    }

    /** {@code "<code> v<version>"} — the same label RatingEngine writes into {@code pdSource}. */
    public static String label(RulePackDto p) {
        return p == null ? "none" : p.code() + " v" + p.version();
    }
}
