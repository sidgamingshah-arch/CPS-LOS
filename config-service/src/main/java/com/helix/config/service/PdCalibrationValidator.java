package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.ingest.Canonical;
import com.helix.common.web.HumanText;
import com.helix.config.entity.RulePack;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The gate on every RATING_PD_MAP draft, imported or hand-made, at draft time and again at sign-off
 * (REVIEW-ASSESSMENT (f), corrections (i)#14). It is a pure function of the payload, the ladder and
 * (for an imported pack) the re-fetched source revision: it reads no rating and moves no figure.
 *
 * <h2>Which ladder</h2>
 * <p>Totality, unknown keys and the monotonic walk are checked against the FIGURE-PATH ladder —
 * risk-service's {@code MasterScale.GRADES}, mirrored here as
 * {@link RatingScaleCatalog#FALLBACK_MASTER_SCALE} — because that is the ladder risk prices against
 * ({@code pdPack.number(grade, defaultPd(grade))}). The governed {@code CODE_VALUE/GRADE_SCALE}
 * vocabulary is a single maker-checker record; letting it define the gate would let one checker
 * open a hole in a dual-signed PD gate (drop CC from GRADE_SCALE and a pack without CC would pass,
 * then risk would silently price CC from its built-in default). So a GRADE_SCALE that differs from
 * the figure ladder is itself a problem — "ladder drift" — and refuses the draft and the sign-off
 * until it is restored.</p>
 *
 * <h2>Scope</h2>
 * <p>Whole-pack rejection happens at DRAFT and SIGN-OFF only, on inactive packs. An already-active
 * partial pack keeps risk-service's per-grade behaviour at rating time — nothing here runs on a read
 * or a rating — and is only reported ({@link PdCalibrationHealth}).</p>
 *
 * <p>The message texts are a contract: the e2e matches substrings of them.</p>
 */
@Component
public class PdCalibrationValidator {

    public static final String TYPE = "RATING_PD_MAP";
    public static final String CALIBRATION = "calibration";
    public static final String SOURCE_AUTOSCORING = "AUTOSCORING";
    public static final String DEFAULT_GRADE = "D";

    private final RatingScaleCatalog catalog;

    public PdCalibrationValidator(RatingScaleCatalog catalog) {
        this.catalog = catalog;
    }

    public static boolean isPdMap(String type) {
        return type != null && TYPE.equalsIgnoreCase(type.trim());
    }

    /** The figure-path ladder, best grade first (== risk-service MasterScale.GRADES). */
    public List<String> ladder() {
        return RatingScaleCatalog.FALLBACK_MASTER_SCALE;
    }

    /** The governed CODE_VALUE/GRADE_SCALE vocabulary, in its own sortOrder. */
    public List<String> governedLadder() {
        return catalog.masterScale();
    }

    /** Empty when GRADE_SCALE equals the figure ladder; otherwise the one drift problem. */
    public List<String> driftProblems() {
        List<String> governed = governedLadder();
        List<String> figure = ladder();
        if (governed.equals(figure)) return List.of();
        return List.of("ladder drift: CODE_VALUE/GRADE_SCALE (" + HumanText.list(governed) + ") differs from the "
                + "rating engine's ladder (" + HumanText.list(figure) + ") — a RATING_PD_MAP is validated against the ladder risk "
                + "prices on, so drafts and sign-offs are refused until GRADE_SCALE is restored");
    }

    /**
     * Every problem with a RATING_PD_MAP payload at once (the {@code calibration} key is provenance,
     * not a grade, and is excluded). Includes ladder drift.
     */
    public List<String> ladderProblems(Map<String, Object> payload) {
        List<String> out = new ArrayList<>(driftProblems());
        out.addAll(structuralProblems(payload, ladder()));
        return out;
    }

    /** The structural checks against a given ladder (no drift check). */
    static List<String> structuralProblems(Map<String, Object> payload, List<String> ladder) {
        List<String> out = new ArrayList<>();
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (!ladder.contains(DEFAULT_GRADE)) {
            out.add("ladder: the governed grade ladder (CODE_VALUE/GRADE_SCALE) has no 'D' grade");
        }
        Set<String> keys = new LinkedHashSet<>(p.keySet());
        keys.remove(CALIBRATION);
        List<String> missing = new ArrayList<>();
        for (String g : ladder) if (!keys.contains(g)) missing.add(g);
        if (!missing.isEmpty()) {
            out.add("missing grade(s) " + HumanText.list(missing) + " — a RATING_PD_MAP must price every grade of "
                    + "the ladder (" + HumanText.list(ladder) + ")");
        }
        List<String> unknown = new ArrayList<>();
        for (String k : keys) if (!ladder.contains(k)) unknown.add(k);
        if (!unknown.isEmpty()) {
            out.add("unknown key(s) " + HumanText.list(unknown) + " — not grades of the ladder ("
                    + HumanText.list(ladder) + ")");
        }
        // Per value, then the monotonic walk over the values that ARE valid PDs.
        String prevGrade = null;
        Double prevPd = null;
        for (String g : ladder) {
            if (!keys.contains(g)) continue;
            Object v = p.get(g);
            if (!(v instanceof Number n)) {
                out.add("grade " + g + ": PD must be a number, got " + shown(v));
                continue;
            }
            double pd = n.doubleValue();
            if (!(pd > 0.0 && pd <= 1.0) || Double.isNaN(pd)) {
                out.add("grade " + g + ": PD " + fmt(pd) + " is outside (0, 1]");
                continue;
            }
            if (prevPd != null && prevPd > pd) {
                out.add("PD inversion: " + prevGrade + " (" + fmt(prevPd) + ") is above " + g + " (" + fmt(pd)
                        + ") — PD must be non-decreasing as the grade worsens");
            }
            prevGrade = g;
            prevPd = pd;
        }
        if (keys.contains(DEFAULT_GRADE) && p.get(DEFAULT_GRADE) instanceof Number d
                && Double.compare(d.doubleValue(), 1.0) != 0) {
            out.add("grade D: PD must be exactly 1.0 (default), got " + fmt(d.doubleValue()));
        }
        return out;
    }

    /** Problems with the SOURCE revision itself (each one a 409 at import and at sign-off). */
    public List<String> sourceProblems(Canonical.PdCalibration s) {
        List<String> out = new ArrayList<>();
        String who = s.modelCode() + " r" + s.revision();
        if (!"published".equalsIgnoreCase(String.valueOf(s.status()))) {
            out.add(who + " is not published (status " + s.status() + ")");
        }
        if (s.superseded()) {
            boolean samePds = s.latestCalibrationHash() != null
                    && s.latestCalibrationHash().equals(s.calibrationHash());
            out.add(who + " is superseded by " + s.supersededBy() + " — import the current published revision"
                    + (samePds
                    ? " (its calibration_hash is the same, so the PDs are unchanged: re-import " + s.supersededBy() + ")"
                    : " (its calibration_hash differs: the PDs changed)"));
        }
        List<String> noPd = new ArrayList<>();
        List<Canonical.PdCalibration.Grade> grades = s.grades() == null ? List.of() : s.grades();
        for (Canonical.PdCalibration.Grade g : grades) if (g.pd() == null) noPd.add(g.grade());
        if (grades.isEmpty() || !s.publishesPd() || !noPd.isEmpty()) {
            out.add(who + " publishes no PD for " + (grades.isEmpty() || noPd.isEmpty() ? "the whole scale"
                    : "grade(s) " + HumanText.list(noPd))
                    + " — a model without PDs (e.g. an SME scale) cannot calibrate RATING_PD_MAP. Nothing is "
                    + "imported; the jurisdiction's active RATING_PD_MAP, which is jurisdiction-wide and prices "
                    + "every segment (SME included), stays in force");
        }
        for (Canonical.PdCalibration.Grade g : grades) {
            if (g.pd() != null && !(g.pd() > 0.0 && g.pd() <= 1.0)) {
                out.add("source grade " + g.grade() + ": PD " + fmt(g.pd()) + " is outside (0, 1]");
            }
        }
        return out;
    }

    /**
     * Problems with the human-authored CPS-grade → source-grade map. There is NO name-based default
     * anywhere: a CPS grade maps to a source grade only because the importer said so.
     */
    public List<String> gradeMapProblems(Map<String, String> map, Canonical.PdCalibration s) {
        List<String> ladder = ladder();
        List<String> out = new ArrayList<>();
        if (map == null || map.isEmpty()) {
            out.add("gradeMap is required: an explicit CPS-grade → source-grade map for every ladder grade "
                    + "(equal names are never an implicit mapping)");
            return out;
        }
        List<String> missing = new ArrayList<>();
        for (String g : ladder) if (!map.containsKey(g)) missing.add(g);
        if (!missing.isEmpty()) {
            out.add("gradeMap is missing CPS grade(s) " + HumanText.list(missing) + " — the map must be total over "
                    + "the ladder (" + HumanText.list(ladder) + ")");
        }
        List<String> unknown = new ArrayList<>();
        for (String k : map.keySet()) if (!ladder.contains(k)) unknown.add(k);
        if (!unknown.isEmpty()) out.add("gradeMap has unknown CPS grade(s) " + HumanText.list(unknown));
        List<String> sourceGrades = sourceGradeNames(s);
        for (String g : ladder) {
            if (!map.containsKey(g)) continue;
            String v = map.get(g);
            if (v == null || v.isBlank()) {
                out.add("gradeMap " + g + " → '' is blank");
            } else if (!sourceGrades.contains(v)) {
                out.add("gradeMap " + g + " → '" + v + "': '" + v + "' is not a grade of " + s.modelCode() + " r"
                        + s.revision() + " (its grades are " + HumanText.list(sourceGrades) + ")");
            }
        }
        return out;
    }

    /** The draft payload the map derives: ladder order, CPS grade → the mapped source grade's PD. */
    public Map<String, Object> derivePdPayload(Map<String, String> map, Canonical.PdCalibration s) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String g : ladder()) {
            Double pd = sourcePd(s, map.get(g));
            out.put(g, pd);
        }
        return out;
    }

    /**
     * At sign-off of an imported pack: the stored provenance must still describe the source exactly —
     * the same revision hash, and every CPS grade still priced at its mapped source grade's PD.
     */
    public List<String> provenanceProblems(RulePack pack, Canonical.PdCalibration refetched) {
        List<String> out = new ArrayList<>();
        Map<String, Object> cal = calibrationOf(pack);
        if (cal == null) {
            out.add("the pack carries no calibration provenance");
            return out;
        }
        if (!SOURCE_AUTOSCORING.equals(String.valueOf(cal.get("source")))) {
            out.add("calibration.source is " + cal.get("source") + ", not " + SOURCE_AUTOSCORING);
        }
        if (!ActorIdentity.same(String.valueOf(cal.get("importedBy")), pack.getCreatedBy())) {
            out.add("calibration.importedBy '" + cal.get("importedBy") + "' is not the draft's maker '"
                    + pack.getCreatedBy() + "'");
        }
        String stored = cal.get("revisionHash") == null ? null : String.valueOf(cal.get("revisionHash"));
        if (stored == null || !stored.equals(refetched.revisionHash())) {
            out.add("the source revision's hash is now " + refetched.revisionHash() + ", not the imported "
                    + stored);
        }
        Map<String, String> map = gradeMapOf(cal);
        Map<String, Object> payload = pack.getPayload() == null ? Map.of() : pack.getPayload();
        for (String g : ladder()) {
            Double expected = sourcePd(refetched, map.get(g));
            Object actual = payload.get(g);
            if (expected == null || !(actual instanceof Number n) || Double.compare(n.doubleValue(), expected) != 0) {
                out.add("grade " + g + ": the draft prices " + shown(actual) + " but " + refetched.modelCode()
                        + " grade '" + map.get(g) + "' now publishes " + (expected == null ? "no PD" : fmt(expected)));
            }
        }
        return out;
    }

    // ------------------------------------------------------------------ helpers

    @SuppressWarnings("unchecked")
    public static Map<String, Object> calibrationOf(RulePack pack) {
        if (pack == null || pack.getPayload() == null) return null;
        return pack.getPayload().get(CALIBRATION) instanceof Map<?, ?> m ? (Map<String, Object>) m : null;
    }

    public static boolean isImported(RulePack pack) {
        return pack != null && pack.isImported();
    }

    /** The stored grade map of a calibration object (string → string; non-strings dropped). */
    public static Map<String, String> gradeMapOf(Map<String, Object> cal) {
        Map<String, String> out = new LinkedHashMap<>();
        if (cal != null && cal.get("gradeMap") instanceof Map<?, ?> m) {
            for (Map.Entry<?, ?> e : m.entrySet()) {
                if (e.getKey() != null && e.getValue() != null) out.put(String.valueOf(e.getKey()), String.valueOf(e.getValue()));
            }
        }
        return out;
    }

    /** The stored upstream authors of a calibration object. */
    public static List<String> upstreamAuthorsOf(Map<String, Object> cal) {
        List<String> out = new ArrayList<>();
        if (cal != null && cal.get("upstreamAuthors") instanceof List<?> l) {
            for (Object o : l) if (o != null) out.add(String.valueOf(o));
        }
        return out;
    }

    static List<String> sourceGradeNames(Canonical.PdCalibration s) {
        List<String> out = new ArrayList<>();
        if (s.grades() != null) for (Canonical.PdCalibration.Grade g : s.grades()) out.add(g.grade());
        return out;
    }

    static Double sourcePd(Canonical.PdCalibration s, String sourceGrade) {
        if (sourceGrade == null || s.grades() == null) return null;
        for (Canonical.PdCalibration.Grade g : s.grades()) {
            if (sourceGrade.equals(g.grade())) return g.pd();
        }
        return null;
    }

    static String fmt(double d) {
        if (Double.isNaN(d) || Double.isInfinite(d)) return String.valueOf(d);
        return BigDecimal.valueOf(d).stripTrailingZeros().toPlainString();
    }

    /**
     * A non-number PD as a person reads it: {@code nothing}, the text in quotes, or a list / object's values
     * joined ({@link HumanText#value}) — never a Java toString or a JSON dump.
     */
    private static String shown(Object v) {
        if (v == null) return "nothing";
        if (v instanceof String s) return "'" + s + "' (text)";
        if (v instanceof java.util.Collection<?> c) return "a list (" + HumanText.list(c) + ")";
        if (v instanceof Map<?, ?> m) return "an object (" + HumanText.pairs(m) + ")";
        return String.valueOf(v);
    }
}
