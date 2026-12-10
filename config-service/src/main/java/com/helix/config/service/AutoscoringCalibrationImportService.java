package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.client.AutoscoringClient;
import com.helix.config.entity.RulePack;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Governed import of an Auto-scoring PD calibration (REVIEW-ASSESSMENT (f), step 3b config half).
 *
 * <p>Three roles, never merged: Auto-scoring AUTHORS and versions the calibration; config-service is
 * the only ACTIVATION point (an inactive, unsigned RATING_PD_MAP draft that a POLICY_APPROVER and a
 * MODEL_RISK approver must both sign); risk-service stays the only ENGINE (its deterministic rating
 * computes the grade and PD of record). Nothing on this path is AI: the importer, the signers and the
 * preview acknowledger are HUMAN on the trail and activation is SYSTEM. No model is called.</p>
 *
 * <p>Deliberately NOT transactional. The module is read first, with no database connection held
 * (SQLite, pool of one), then {@link ConfigService#persistImportedPdDraft} does the one short write.
 * A module outage therefore writes nothing and audits nothing (the FinExtract precedent) and answers
 * 502 naming the hand-authored fallback.</p>
 */
@Service
public class AutoscoringCalibrationImportService {

    private static final Pattern CODE = Pattern.compile("[A-Za-z0-9][A-Za-z0-9_.\\-]{0,63}");

    private final AutoscoringClient client;
    private final AutoscoringCalibrationConnector connector;
    private final PdCalibrationValidator validator;
    private final ConfigService configService;
    private final RulePackSignoffAuthority authority;

    public AutoscoringCalibrationImportService(AutoscoringClient client, AutoscoringCalibrationConnector connector,
                                               PdCalibrationValidator validator, ConfigService configService,
                                               RulePackSignoffAuthority authority) {
        this.client = client;
        this.connector = connector;
        this.validator = validator;
        this.configService = configService;
        this.authority = authority;
    }

    /** The import request: the importing human authors the grade map explicitly. */
    public record ImportRequest(String modelCode, String revisionId, Map<String, String> gradeMap,
                                String jurisdiction, String expectedRevisionHash, LocalDate effectiveFrom,
                                String code, String rationale) {
    }

    /** One CPS grade of the structured diff vs the jurisdiction's effective pack. */
    public record GradeDiff(String cpsGrade, String sourceGrade, Double activePd, Double importedPd, Double delta,
                            boolean collapsed, List<String> collapsedWith) {
    }

    public record ImportResult(boolean duplicate, String idempotencyKey, String canonicalRef, RulePack draft,
                               Integer activeVersion, String activePackCode, int basedOnVersion,
                               List<GradeDiff> diff, List<String> warnings, String message,
                               Ingestion.Result ingestion) {
    }

    // ------------------------------------------------------------------ dialog reads

    /** Module status and the ladder the grade map targets. Never throws. */
    public Map<String, Object> status() {
        boolean up = client.available();
        Boolean serves = up ? client.servesCalibration() : Boolean.FALSE;
        boolean primary = up && Boolean.TRUE.equals(serves);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("module", "autoscoring");
        m.put("available", up);
        m.put("servesCalibration", serves);
        m.put("baseUrl", client.baseUrl());
        m.put("primaryPath", primary ? "AUTOSCORING_IMPORT" : "HAND_AUTHORED_FALLBACK");
        m.put("message", !up
                ? "Auto-scoring is not reachable. The jurisdiction's active RATING_PD_MAP stays in force; a "
                + "RATING_PD_MAP can still be authored by hand (same validator, same dual sign-off)."
                : !Boolean.TRUE.equals(serves)
                ? "Auto-scoring is up but does not serve the CPS calibration route (the module is older than this "
                + "CPS build). The active RATING_PD_MAP stays in force; author a RATING_PD_MAP by hand meanwhile."
                : "Auto-scoring authors and versions the calibration; CPS imports a published revision as an "
                + "inactive, unsigned RATING_PD_MAP draft that a policy approver and a model-risk approver both sign.");
        m.put("ladder", validator.ladder());
        m.put("governedLadder", validator.governedLadder());
        m.put("ladderDrift", validator.driftProblems());
        return m;
    }

    /** The module's models, passed through (model_code, revision, source, grade_count, entity_types). */
    public List<Map<String, Object>> models(String actor) {
        requireActor(actor);
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> m : client.models(actor)) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("modelCode", m.get("model_code"));
            row.put("revision", m.get("revision"));
            row.put("source", m.get("source"));
            row.put("gradeCount", m.get("grade_count"));
            row.put("entityTypes", m.get("entity_types"));
            out.add(row);
        }
        return out;
    }

    /** PUBLISHED revisions of a model, newest first, each flagged superseded unless it is the latest. */
    public List<Map<String, Object>> revisions(String modelCode, String actor) {
        requireActor(actor);
        String model = normModel(modelCode);
        List<Map<String, Object>> published = new ArrayList<>();
        for (Map<String, Object> r : client.history(model, actor)) {
            if ("published".equalsIgnoreCase(String.valueOf(r.get("status")))) published.add(r);
        }
        published.sort(Comparator.comparingInt((Map<String, Object> r) -> intOf(r.get("revision"))).reversed());
        int max = published.isEmpty() ? 0 : intOf(published.get(0).get("revision"));
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> r : published) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("revisionId", r.get("id"));
            row.put("revision", r.get("revision"));
            row.put("configHash", r.get("config_hash"));
            row.put("createdBy", r.get("created_by"));
            row.put("createdAt", r.get("created_at"));
            row.put("publishedBy", r.get("published_by"));
            row.put("publishedAt", r.get("published_at"));
            row.put("superseded", intOf(r.get("revision")) < max);
            out.add(row);
        }
        return out;
    }

    /** The verified package (fetched twice) plus whether it is importable at all. */
    public Map<String, Object> pkg(String modelCode, String revisionId, String actor) {
        requireActor(actor);
        Canonical.PdCalibration src = fetchVerified(normModel(modelCode), normRevision(revisionId), actor);
        List<String> problems = validator.sourceProblems(src);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("calibration", src);
        out.put("ladder", validator.ladder());
        out.put("eligibility", Map.of("importable", problems.isEmpty(), "problems", problems));
        out.put("jurisdictionWide", "Once active, a RATING_PD_MAP prices EVERY segment of its jurisdiction, "
                + "including segments " + src.modelCode() + " does not cover (it declares entity types "
                + HumanText.list(src.entityTypes()) + ").");
        return out;
    }

    // ------------------------------------------------------------------ fetch + verify

    /**
     * Reads the package twice and requires both reads to describe the same calibration. The hash is
     * verified by re-fetching, never recomputed in Java (the module hashes its own JSON).
     */
    public Canonical.PdCalibration fetchVerified(String modelCode, String revisionId, String actor) {
        Map<String, Object> first = client.calibration(modelCode, revisionId, actor);
        Canonical.PdCalibration a = mapChecked(first);
        Map<String, Object> second = client.calibration(modelCode, revisionId, actor);
        Canonical.PdCalibration b = mapChecked(second);
        if (!AutoscoringCalibrationConnector.sameContent(a, b)
                || !modelCode.equals(a.modelCode()) || !revisionId.equals(a.revisionId())) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring served two different packages for "
                    + modelCode + " " + revisionId + " (or a package for another revision); nothing imported. "
                    + AutoscoringClient.FALLBACK_HINT);
        }
        return a;
    }

    private Canonical.PdCalibration mapChecked(Map<String, Object> raw) {
        List<String> problems = connector.validate(raw);
        if (!problems.isEmpty()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring returned a malformed calibration package: "
                    + String.join("; ", problems) + ". Nothing imported. " + AutoscoringClient.FALLBACK_HINT);
        }
        return connector.map(raw, connector.provenanceFor(raw));
    }

    // ------------------------------------------------------------------ the import

    public ImportResult importDraft(ImportRequest req, String actor) {
        requireActor(actor);
        // A non-human principal is refused BEFORE any module call: it would otherwise be stamped HUMAN as
        // the maker of a PD calibration.
        authority.principalRefusal(actor).ifPresent(m -> { throw ApiException.forbiddenAutonomy(m); });
        if (req == null) throw ApiException.badRequest("request body is required");
        String model = normModel(req.modelCode());
        String rev = normRevision(req.revisionId());
        String jur = req.jurisdiction() == null ? "" : req.jurisdiction().trim();
        if (jur.isEmpty()) throw ApiException.badRequest("jurisdiction is required");
        if (jur.length() > 20) throw ApiException.badRequest("jurisdiction is at most 20 characters");

        Canonical.PdCalibration src = fetchVerified(model, rev, actor);   // outside any transaction

        if (req.expectedRevisionHash() != null && !req.expectedRevisionHash().isBlank()
                && !req.expectedRevisionHash().trim().equals(src.revisionHash())) {
            throw ApiException.conflict("The revision's hash is " + src.revisionHash() + ", not the "
                    + req.expectedRevisionHash().trim() + " you reviewed — re-open the package before importing");
        }
        List<String> sourceProblems = validator.sourceProblems(src);
        if (!sourceProblems.isEmpty()) {
            throw ApiException.conflict("Auto-scoring " + src.modelCode() + " r" + src.revision()
                    + " cannot be imported: " + String.join("; ", sourceProblems));
        }
        Map<String, String> gradeMap = trimmed(req.gradeMap());
        List<String> mapProblems = validator.gradeMapProblems(gradeMap, src);
        if (!mapProblems.isEmpty()) {
            throw ApiException.badRequest("gradeMap refused — %d problem(s): %s".formatted(mapProblems.size(),
                    String.join("; ", mapProblems)));
        }
        Map<String, Object> payload = validator.derivePdPayload(gradeMap, src);
        List<String> ladderProblems = validator.ladderProblems(payload);
        if (!ladderProblems.isEmpty()) {
            throw ApiException.badRequest("The grade map derives a RATING_PD_MAP that fails PdCalibrationValidator — "
                    + "%d problem(s): %s".formatted(ladderProblems.size(), String.join("; ", ladderProblems)));
        }

        List<String> warnings = warnings(gradeMap, src, jur);
        ConfigService.PersistOutcome out = configService.persistImportedPdDraft(new ConfigService.ImportCommand(
                src, jur, req.code(), payload, gradeMap, req.effectiveFrom(), actor,
                req.rationale() == null ? null : req.rationale().trim(), warnings));

        RulePack active = configService.activePackOrNull(jur, PdCalibrationValidator.TYPE);
        List<GradeDiff> diff = diff(gradeMap, src, active);
        Ingestion.Result ingestion = out.duplicate()
                ? Ingestion.Result.duplicate(SourceSystem.AUTOSCORING, out.idempotencyKey(), out.canonicalRef())
                : Ingestion.Result.accepted(SourceSystem.AUTOSCORING, out.idempotencyKey(), out.canonicalRef(),
                "Auto-scoring " + src.modelCode() + " r" + src.revision() + " imported as an inactive, unsigned draft",
                warnings);
        String message = out.duplicate()
                ? "Replay of an identical import: the existing draft #" + out.pack().getId() + " is returned and "
                + "nothing was written."
                : "Imported as an INACTIVE, UNSIGNED draft. Nothing changes until a POLICY_APPROVER and a MODEL_RISK "
                + "approver both sign; the model-risk approver must first record the Calibration Impact Preview.";
        return new ImportResult(out.duplicate(), out.idempotencyKey(), out.canonicalRef(), out.pack(),
                active == null ? null : active.getVersion(), active == null ? null : active.getCode(),
                out.pack().getBasedOnVersion() == null ? out.headVersion() : out.pack().getBasedOnVersion(),
                diff, warnings, message, ingestion);
    }

    /** Disclosures the importer must see: jurisdiction-wide reach, unused source grades, collapsed grades. */
    List<String> warnings(Map<String, String> gradeMap, Canonical.PdCalibration src, String jur) {
        List<String> out = new ArrayList<>();
        out.add("jurisdiction-wide: once active, every segment in " + jur + " prices from these PDs, including "
                + "segments " + src.modelCode() + " does not cover (entity types " + HumanText.list(src.entityTypes()) + ")");
        LinkedHashSet<String> used = new LinkedHashSet<>(gradeMap.values());
        for (String g : PdCalibrationValidator.sourceGradeNames(src)) {
            if (!used.contains(g)) {
                out.add("source grade " + g + " of " + src.modelCode() + " is not used by any CPS grade");
            }
        }
        Map<String, List<String>> bySource = new LinkedHashMap<>();
        for (String g : validator.ladder()) bySource.computeIfAbsent(gradeMap.get(g), k -> new ArrayList<>()).add(g);
        bySource.forEach((sourceGrade, cps) -> {
            if (cps.size() > 1) {
                out.add(String.join(", ", cps) + " → " + sourceGrade + " ("
                        + PdCalibrationValidator.fmt(PdCalibrationValidator.sourcePd(src, sourceGrade))
                        + "): grades collapsed — a disclosed modelling choice; CPS never interpolates");
            }
        });
        return out;
    }

    List<GradeDiff> diff(Map<String, String> gradeMap, Canonical.PdCalibration src, RulePack active) {
        Map<String, List<String>> bySource = new LinkedHashMap<>();
        for (String g : validator.ladder()) bySource.computeIfAbsent(gradeMap.get(g), k -> new ArrayList<>()).add(g);
        List<GradeDiff> out = new ArrayList<>();
        Map<String, Object> ap = active == null || active.getPayload() == null ? Map.of() : active.getPayload();
        for (String g : validator.ladder()) {
            String sg = gradeMap.get(g);
            Double imported = PdCalibrationValidator.sourcePd(src, sg);
            Double current = ap.get(g) instanceof Number n ? n.doubleValue() : null;
            List<String> group = new ArrayList<>(bySource.getOrDefault(sg, List.of()));
            group.remove(g);
            out.add(new GradeDiff(g, sg, current, imported,
                    current == null || imported == null ? null : imported - current, !group.isEmpty(), group));
        }
        return out;
    }

    // ------------------------------------------------------------------ helpers

    private static void requireActor(String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named human) is required");
    }

    static String normModel(String modelCode) {
        String m = modelCode == null ? "" : modelCode.trim().toUpperCase(Locale.ROOT);
        if (m.isEmpty()) throw ApiException.badRequest("modelCode is required");
        if (!CODE.matcher(m).matches()) throw ApiException.badRequest("modelCode '" + modelCode + "' is not a model code");
        return m;
    }

    static String normRevision(String revisionId) {
        String r = revisionId == null ? "" : revisionId.trim();
        if (r.isEmpty()) throw ApiException.badRequest("revisionId is required");
        if (!CODE.matcher(r).matches()) throw ApiException.badRequest("revisionId '" + revisionId + "' is not a revision id");
        return r;
    }

    private static Map<String, String> trimmed(Map<String, String> m) {
        if (m == null) return null;
        Map<String, String> out = new LinkedHashMap<>();
        m.forEach((k, v) -> out.put(k == null ? null : k.trim(), v == null ? null : v.trim()));
        return out;
    }

    private static int intOf(Object o) {
        return o instanceof Number n ? n.intValue() : 0;
    }
}
