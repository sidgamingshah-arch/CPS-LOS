package com.helix.config.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.SourceSystem;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Canonical connector ({@code com.helix.common.ingest}) for an Auto-scoring calibration package
 * ({@code GET /api/models/{code}/config/{id}/cps-calibration}, {@code kind: "cps-calibration"}).
 *
 * <p>{@link #validate} reports STRUCTURAL problems only — a package CPS cannot read at all, which the
 * caller answers 502 (the module served something malformed). Whether the revision is FIT to
 * calibrate RATING_PD_MAP (published, not superseded, publishes a PD, PDs in range) is
 * {@link PdCalibrationValidator#sourceProblems}'s question, answered 409: a truthful package from a
 * model without PDs is not a malformed one.</p>
 */
@Component
public class AutoscoringCalibrationConnector
        implements Ingestion.Connector<Map<String, Object>, Canonical.PdCalibration> {

    public static final String KIND = "cps-calibration";

    @Override
    public SourceSystem source() {
        return SourceSystem.AUTOSCORING;
    }

    @Override
    public List<String> validate(Map<String, Object> raw) {
        List<String> out = new ArrayList<>();
        if (raw == null) {
            out.add("empty package");
            return out;
        }
        if (!KIND.equals(raw.get("kind"))) out.add("kind is " + raw.get("kind") + ", not '" + KIND + "'");
        for (String k : List.of("model_code", "revision_id", "config_hash", "calibration_hash", "status")) {
            Object v = raw.get(k);
            if (v == null || String.valueOf(v).isBlank()) out.add("missing " + k);
        }
        if (!(raw.get("revision") instanceof Number)) out.add("revision is not a number");
        if (!(raw.get("publishes_pd") instanceof Boolean)) out.add("publishes_pd is not a boolean");
        if (!(raw.get("superseded") instanceof Boolean)) out.add("superseded is not a boolean");
        Object scale = raw.get("grade_scale");
        if (!(scale instanceof List<?> list)) {
            out.add("grade_scale is not a list");
            return out;
        }
        Set<String> seen = new HashSet<>();
        int i = 0;
        for (Object o : list) {
            i++;
            if (!(o instanceof Map<?, ?> g)) {
                out.add("grade_scale[" + i + "] is not an object");
                continue;
            }
            Object name = g.get("grade");
            if (name == null || String.valueOf(name).isBlank()) {
                out.add("grade_scale[" + i + "] has no grade");
                continue;
            }
            if (!seen.add(String.valueOf(name))) out.add("duplicate grade '" + name + "' in grade_scale");
            Object pd = g.get("pd");
            if (pd != null && !(pd instanceof Number)) out.add("grade " + name + ": pd is not a number or null");
        }
        return out;
    }

    @Override
    public Canonical.PdCalibration map(Map<String, Object> raw, Ingestion.Provenance provenance) {
        List<Canonical.PdCalibration.Grade> grades = new ArrayList<>();
        if (raw.get("grade_scale") instanceof List<?> list) {
            for (Object o : list) {
                if (!(o instanceof Map<?, ?> g)) continue;
                grades.add(new Canonical.PdCalibration.Grade(String.valueOf(g.get("grade")),
                        num(g.get("pd")), num(g.get("min_score"))));
            }
        }
        List<String> entityTypes = new ArrayList<>();
        if (raw.get("entity_types") instanceof List<?> et) for (Object o : et) if (o != null) entityTypes.add(String.valueOf(o));
        return new Canonical.PdCalibration(
                text(raw.get("model_code")), text(raw.get("revision_id")),
                raw.get("revision") instanceof Number n ? n.intValue() : 0,
                text(raw.get("config_hash")), text(raw.get("calibration_hash")), text(raw.get("status")),
                Boolean.TRUE.equals(raw.get("superseded")), text(raw.get("superseded_by")),
                text(raw.get("latest_published_calibration_hash")),
                Boolean.TRUE.equals(raw.get("publishes_pd")), List.copyOf(grades), List.copyOf(entityTypes),
                text(raw.get("created_by")), text(raw.get("published_by")), text(raw.get("published_at")),
                provenance);
    }

    /** The provenance this connector stamps: source, vendor, model/revision@hash, package version. */
    public Ingestion.Provenance provenanceFor(Map<String, Object> raw) {
        return Ingestion.Provenance.of(SourceSystem.AUTOSCORING, "autoscoring",
                text(raw.get("model_code")) + "/" + text(raw.get("revision_id")) + "@" + text(raw.get("config_hash")),
                "cps-calibration/" + raw.get("package_version"));
    }

    /** Two packages describe the same calibration: every field equal except the provenance (its retrievedAt). */
    public static boolean sameContent(Canonical.PdCalibration a, Canonical.PdCalibration b) {
        if (a == null || b == null) return false;
        return Objects.equals(a.modelCode(), b.modelCode()) && Objects.equals(a.revisionId(), b.revisionId())
                && a.revision() == b.revision() && Objects.equals(a.revisionHash(), b.revisionHash())
                && Objects.equals(a.calibrationHash(), b.calibrationHash()) && Objects.equals(a.status(), b.status())
                && a.superseded() == b.superseded() && Objects.equals(a.supersededBy(), b.supersededBy())
                && Objects.equals(a.latestCalibrationHash(), b.latestCalibrationHash())
                && a.publishesPd() == b.publishesPd() && Objects.equals(a.grades(), b.grades())
                && Objects.equals(a.entityTypes(), b.entityTypes()) && Objects.equals(a.createdBy(), b.createdBy())
                && Objects.equals(a.publishedBy(), b.publishedBy()) && Objects.equals(a.publishedAt(), b.publishedAt());
    }

    private static Double num(Object o) {
        return o instanceof Number n && !(o instanceof Boolean) ? n.doubleValue() : null;
    }

    private static String text(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
