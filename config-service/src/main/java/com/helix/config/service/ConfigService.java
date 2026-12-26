package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.IngestionRecord;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.config.entity.JurisdictionProfile;
import com.helix.config.entity.RulePack;
import com.helix.config.repo.JurisdictionProfileRepository;
import com.helix.config.repo.RulePackRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;

@Service
public class ConfigService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private final JurisdictionProfileRepository profiles;
    private final RulePackRepository rulePacks;
    private final AuditService audit;
    private final PdCalibrationValidator validator;
    private final RulePackSignoffAuthority authority;
    private final IngestionGuard ingestionGuard;
    private final DoaMatrixValidator doaValidator;

    /** H.2: the DECLINE_REASON codes an AUTO_DECISION_POLICY may name (absent in a slice test: not checked). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private DecisioningMasterValidator decisioning;

    public ConfigService(JurisdictionProfileRepository profiles, RulePackRepository rulePacks, AuditService audit,
                         PdCalibrationValidator validator, RulePackSignoffAuthority authority,
                         IngestionGuard ingestionGuard, DoaMatrixValidator doaValidator) {
        this.profiles = profiles;
        this.rulePacks = rulePacks;
        this.audit = audit;
        this.validator = validator;
        this.authority = authority;
        this.ingestionGuard = ingestionGuard;
        this.doaValidator = doaValidator;
    }

    @Transactional(readOnly = true)
    public List<JurisdictionProfile> listProfiles() {
        return profiles.findByActiveTrue();
    }

    @Transactional(readOnly = true)
    public JurisdictionProfile getProfile(String code) {
        return profiles.findById(code)
                .orElseThrow(() -> ApiException.notFound("No jurisdiction profile: " + code));
    }

    @Transactional(readOnly = true)
    public RulePack activePack(String jurisdiction, String type) {
        RulePack p = activePackOrNull(jurisdiction, type);
        if (p == null) {
            throw ApiException.notFound("No effective %s rule pack for %s".formatted(type, jurisdiction));
        }
        return p;
    }

    /**
     * The EFFECTIVE pack, or null. EFFECTIVE = highest-version ACTIVE pack whose effectiveFrom has
     * arrived (G6). A future-dated (activated) pack is skipped until its date; null effectiveFrom =
     * always-effective.
     */
    @Transactional(readOnly = true)
    public RulePack activePackOrNull(String jurisdiction, String type) {
        LocalDate today = LocalDate.now();
        return rulePacks.findByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(jurisdiction, type)
                .stream()
                .filter(p -> p.getEffectiveFrom() == null || !p.getEffectiveFrom().isAfter(today))
                .findFirst()
                .orElse(null);
    }

    /**
     * The line's HEAD: the highest ACTIVE version of (jurisdiction, type), future-dated or not; 0 when
     * the line has no active pack. A draft records it as {@code basedOnVersion}; the activating
     * sign-off refuses when it has moved (stale guard).
     */
    @Transactional(readOnly = true)
    public int headVersion(String jurisdiction, String type) {
        return rulePacks.findFirstByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(jurisdiction, type)
                .map(RulePack::getVersion).orElse(0);
    }

    @Transactional(readOnly = true)
    public List<RulePack> packHistory(String jurisdiction, String type) {
        return rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type);
    }

    @Transactional(readOnly = true)
    public RulePack getPack(Long id) {
        return rulePacks.findById(id).orElseThrow(() -> ApiException.notFound("No rule pack: " + id));
    }

    /** A version by pack code + version, active or not (risk-service's impact preview reads drafts this way). */
    @Transactional(readOnly = true)
    public RulePack lookup(String code, int version) {
        if (code == null || code.isBlank()) throw ApiException.badRequest("code is required");
        List<RulePack> hits = rulePacks.findByCodeAndVersion(code.trim(), version);
        if (hits.isEmpty()) throw ApiException.notFound("No rule pack %s v%d".formatted(code, version));
        if (hits.size() > 1) {
            throw ApiException.conflict("Rule pack %s v%d is ambiguous: %d rows carry it (ids %s)".formatted(
                    code, version, hits.size(), hits.stream().map(RulePack::getId).toList()));
        }
        return hits.get(0);
    }

    // ================================================================== authoring (maker)

    /** The maker identity checks of {@link #createDraft}, runnable before any outbound read. */
    public void requireNamedMaker(String author) {
        if (ActorIdentity.isAbsent(author)) throw ApiException.badRequest("X-Actor (a named human) is required");
        authority.principalRefusal(author).ifPresent(m -> { throw ApiException.forbiddenAutonomy(m); });
    }

    /** {@link DoaMatrixValidator#problems} — exposed for the dry-run and status reads. */
    public List<String> doaMatrixProblems(Map<String, Object> payload, java.util.Set<String> fxQuotable) {
        return doaValidator.problems(payload, fxQuotable);
    }

    @Transactional
    public RulePack createDraft(String jurisdiction, String type, String code,
                                Map<String, Object> payload, LocalDate effectiveFrom, String author) {
        return createDraft(jurisdiction, type, code, payload, effectiveFrom, author, null, null);
    }

    @Transactional
    public RulePack createDraft(String jurisdiction, String type, String code,
                                Map<String, Object> payload, LocalDate effectiveFrom, String author,
                                String rationale) {
        return createDraft(jurisdiction, type, code, payload, effectiveFrom, author, rationale, null);
    }

    /**
     * G6 — author a NEW draft version by hand. version = max+1, active=false, UNSIGNED. The draft
     * only takes effect once it is dual-signed (by two humans, neither the author) and its date
     * arrives. The rationale is stamped into the audit trail; it never becomes part of the payload.
     *
     * <p>The maker must be a NAMED HUMAN ((i)#13): an absent or invisible X-Actor is 400, and a system
     * principal or an AI_AGENT holder is 403 — otherwise the trail would stamp HUMAN on a draft no
     * person made. A RATING_PD_MAP draft must pass {@link PdCalibrationValidator} (400 listing every
     * problem) and may not carry the reserved {@code calibration} key, which only the Auto-scoring
     * import connector writes (a hand-made one could forge upstream authors).</p>
     *
     * @param moduleAvailable for a RATING_PD_MAP, whether the Auto-scoring module answered just before
     *                        this call (probed by the caller OUTSIDE the transaction); recorded on the
     *                        trail so a hand-authored calibration is labelled as the fallback path
     */
    @Transactional
    public RulePack createDraft(String jurisdiction, String type, String code,
                                Map<String, Object> payload, LocalDate effectiveFrom, String author,
                                String rationale, Boolean moduleAvailable) {
        return createDraft(jurisdiction, type, code, payload, effectiveFrom, author, rationale, moduleAvailable, null);
    }

    /**
     * As above; {@code fxQuotable} is, for a DOA_MATRIX, the currencies limit-service's FX table quotes —
     * read by the caller OUTSIDE this transaction. A DOA_MATRIX draft must pass {@link DoaMatrixValidator}
     * (400 listing every problem); with {@code fxQuotable} null its currency is checked for ISO shape only.
     */
    @Transactional
    public RulePack createDraft(String jurisdiction, String type, String code,
                                Map<String, Object> payload, LocalDate effectiveFrom, String author,
                                String rationale, Boolean moduleAvailable, java.util.Set<String> fxQuotable) {
        if (ActorIdentity.isAbsent(author)) throw ApiException.badRequest("X-Actor (a named human) is required");
        authority.principalRefusal(author).ifPresent(m -> { throw ApiException.forbiddenAutonomy(m); });
        if (jurisdiction == null || jurisdiction.isBlank()) throw ApiException.badRequest("jurisdiction is required");
        if (type == null || type.isBlank()) throw ApiException.badRequest("type is required");

        Map<String, Object> extra = new LinkedHashMap<>();
        if (PdCalibrationValidator.isPdMap(type)) {
            Map<String, Object> p = payload == null ? Map.of() : payload;
            if (p.containsKey(PdCalibrationValidator.CALIBRATION)) {
                throw ApiException.badRequest("calibration provenance is written only by the Auto-scoring import "
                        + "connector (POST /api/rulepacks/import/autoscoring); a hand-authored RATING_PD_MAP carries none");
            }
            List<String> problems = validator.ladderProblems(p);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("RATING_PD_MAP draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            // Owner decision "built-ins -> offline fallback": a hand-authored calibration is the labelled
            // fallback path, so the trail says so and records whether the module was up.
            extra.put("calibrationSource", "HAND_AUTHORED");
            if (moduleAvailable != null) extra.put("moduleAvailable", moduleAvailable);
        }
        if (DoaMatrixValidator.isDoaMatrix(type)) {
            List<String> problems = doaValidator.problems(payload, fxQuotable);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("DOA_MATRIX draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            extra.put("doaMatrixValidated", true);
            extra.put("matrixCurrency", DoaMatrixValidator.declaredCurrency(payload));
            extra.put("fxQuotableVerified", fxQuotable != null);
        }
        if (com.helix.common.assessment.AssessmentMethodSchema.isAssessmentMethod(type)) {
            // Theme B1-B3: the facility assessment engine computes limits under this pack, so a draft that
            // the engine could not read (an unknown method, a margin above its requirement, a formula naming
            // a line that would read as 0) is refused here, listing every problem.
            List<String> problems = com.helix.common.assessment.AssessmentMethodSchema.problems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("ASSESSMENT_METHOD draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            extra.put("assessmentMethodValidated", true);
            Object ill = payload == null ? null : payload.get("illustrative");
            extra.put("illustrative", Boolean.TRUE.equals(ill));
        }
        if (com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(type)) {
            // H.2: an automated-decision pack names only figures of record and governed decline
            // reasons; APPROVE_AND_DECLINE and advisory inputs are refused before anything is written.
            List<String> problems = com.helix.common.autodecision.AutoDecisionPolicyValidator.problems(payload,
                    decisioning == null ? null : decisioning.declineCodes());
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("AUTO_DECISION_POLICY draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            extra.put("autoDecisionPolicyValidated", true);
            extra.put("mode", String.valueOf(payload.get("mode")).toUpperCase());
            extra.put("illustrative", Boolean.TRUE.equals(payload.get("illustrative")));
        }
        if (com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(type)) {
            // Theme Q (Q3): the ECL engine stages, classifies and bands every exposure under this pack, so a draft
            // it could not read (a missing key, an off-scale grade, a broken ordering) is refused, listing all.
            List<String> problems = com.helix.common.provisioning.NpaStagingSchema.problems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("NPA_STAGING draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            extra.put("npaStagingValidated", true);
        }
        if ("PROVISIONING".equalsIgnoreCase(type)) {
            // Theme Q (Q5) overlap guard: while an NPA_STAGING is in force, its cuts are not also moved by PROVISIONING.
            String clash = stagingOverlap(jurisdiction, payload);
            if (clash != null) throw ApiException.badRequest(clash);
        }
        if ("WORKFLOW_DEFINITION".equalsIgnoreCase(type)) {
            // Theme K: a stage `when` is a CLOSED deal selector (a typo would keep the stage for every deal).
            List<String> problems = stageWhenProblems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("WORKFLOW_DEFINITION draft refused — %d problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
        }
        if ("PRICING".equalsIgnoreCase(type)) {
            // Theme T2: the optional `islamic` block (profit-rate methods per contract); absent = nothing checked.
            List<String> problems = com.helix.common.facility.IslamicPricingSchema.problems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("PRICING draft refused — %d islamic problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
        }
        if ("CAPITAL_SA".equalsIgnoreCase(type)) {
            // Theme T5: the optional `islamic` block (capital treatment per contract); absent = nothing checked.
            List<String> problems = com.helix.common.facility.IslamicCapitalSchema.problems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("CAPITAL_SA draft refused — %d islamic problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
            // U2 lane b (b-gov-1): the optional due_diligence_required boolean; absent = the deployment default.
            List<String> dd = com.helix.common.deployment.CapitalDueDiligenceRule.problems(payload);
            if (!dd.isEmpty()) {
                throw ApiException.badRequest("CAPITAL_SA draft refused — " + String.join("; ", dd));
            }
        }
        if ("LGD_MAP".equalsIgnoreCase(type)) {
            // U4 lane c: the optional `guarantee_cover` block (the covered share's LGD per scheme); absent = nothing checked.
            List<String> problems = com.helix.common.facility.GuaranteeCoverLgdSchema.problems(payload);
            if (!problems.isEmpty()) {
                throw ApiException.badRequest("LGD_MAP draft refused — %d guarantee_cover problem(s): %s".formatted(
                        problems.size(), String.join("; ", problems)));
            }
        }
        return doCreateDraft(jurisdiction, type, code, payload, effectiveFrom, author, rationale, extra, null);
    }

    /** Theme K: the authoring problems of every stage's optional {@code when} (absent everywhere = none). */
    static List<String> stageWhenProblems(Map<String, Object> payload) {
        List<String> out = new java.util.ArrayList<>();
        if (payload == null || !(payload.get("stages") instanceof List<?> stages)) return out;
        for (int i = 0; i < stages.size(); i++) {
            if (stages.get(i) instanceof Map<?, ?> st && st.containsKey("when")) {
                Object key = st.get("key");
                out.addAll(com.helix.common.policy.DealSelector.closedProblems(st.get("when"),
                        "stages[" + i + "]" + (key == null ? "" : "(" + key + ")") + ".when"));
            }
            // Theme T: a stage's optional `approval` block declares the engine's vote action and its minimum quorum.
            if (stages.get(i) instanceof Map<?, ?> st && st.containsKey("approval")) {
                out.addAll(stageApprovalProblems(st, i));
            }
        }
        return out;
    }

    /** The vote actions a stage's {@code approval.action} may declare (a closed list). */
    static final List<String> STAGE_APPROVAL_ACTIONS = List.of(
            com.helix.common.rbac.ProtectedAction.COMMITTEE_VOTE.name(),
            com.helix.common.rbac.ProtectedAction.SHARIA_BOARD_VOTE.name());

    /**
     * Theme T: the authoring problems of one stage's {@code approval} block ({@code {action, minQuorum}}): the action is
     * from {@link #STAGE_APPROVAL_ACTIONS}, a {@code SHARIA_BOARD_VOTE} quorum is at least 2 (any quorum at least 1), and
     * the stage is not APPROVAL (the credit decision's own gate, convened per deal by the DoA matrix), is a humanGate and
     * sits in no parallel group (a satisfied sibling join would retire the gate without its quorum).
     */
    static List<String> stageApprovalProblems(Map<?, ?> st, int i) {
        List<String> out = new java.util.ArrayList<>();
        Object key = st.get("key");
        String at = "stages[" + i + "]" + (key == null ? "" : "(" + key + ")") + ".approval";
        if (!(st.get("approval") instanceof Map<?, ?> a)) {
            out.add(at + " must be an object {action, minQuorum}");
            return out;
        }
        for (Object k : a.keySet()) {
            if (!"action".equals(k) && !"minQuorum".equals(k)) {
                out.add(at + "." + k + " is not an approval field (only action and minQuorum)");
            }
        }
        Object action = a.get("action");
        String act = action == null ? null : String.valueOf(action).trim();
        if (act == null || act.isEmpty()) {
            out.add(at + ".action is required (one of " + String.join(", ", STAGE_APPROVAL_ACTIONS) + ")");
        } else if (!STAGE_APPROVAL_ACTIONS.contains(act)) {
            out.add(at + ".action '" + act + "' is not a stage vote action (one of "
                    + String.join(", ", STAGE_APPROVAL_ACTIONS) + ")");
        }
        Object mq = a.get("minQuorum");
        if (!(mq instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())) {
            out.add(at + ".minQuorum is required and must be a whole number");
        } else {
            int q = n.intValue();
            int floor = com.helix.common.rbac.ProtectedAction.SHARIA_BOARD_VOTE.name().equals(act) ? 2 : 1;
            if (q < floor) {
                out.add(at + ".minQuorum " + q + " is below " + floor + (floor == 2
                        ? ": a Sharia board opinion needs at least two scholars" : ""));
            }
        }
        String k = key == null ? "" : String.valueOf(key);
        if ("APPROVAL".equals(k) || "APPROVAL".equals(String.valueOf(st.get("lifecycleRole")))) {
            out.add(at + " is declared on the APPROVAL stage, whose gate the DoA matrix convenes per deal");
        }
        if (!Boolean.TRUE.equals(st.get("humanGate"))) {
            out.add(at + " needs the stage to be a humanGate (humanGate: true): only people vote");
        }
        if (st.get("parallelGroup") != null) {
            out.add(at + " is declared on a stage in parallel group '" + st.get("parallelGroup")
                    + "': a satisfied sibling join would retire the gate without its quorum");
        }
        return out;
    }

    /**
     * The one shared draft writer (hand-made and imported). Records the line's head as
     * {@code basedOnVersion} for the stale guard.
     */
    private RulePack doCreateDraft(String jurisdiction, String type, String code, Map<String, Object> payload,
                                   LocalDate effectiveFrom, String author, String rationale,
                                   Map<String, Object> extraDetail, String summary) {
        keyedLock.lock("rule-packs", "all");   // G1: version line + activation are check-then-act
        int nextVersion = rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type)
                .stream().mapToInt(RulePack::getVersion).max().orElse(0) + 1;
        int head = headVersion(jurisdiction, type);
        String packCode = (code == null || code.isBlank())
                ? "%s_%s_v%d".formatted(jurisdiction.toLowerCase().replace('-', '_'), type.toLowerCase(), nextVersion)
                : code;
        if (rulePacks.existsByCodeAndVersion(packCode, nextVersion)) {
            throw ApiException.conflict("Rule pack %s v%d already exists".formatted(packCode, nextVersion));
        }

        RulePack p = new RulePack();
        p.setCode(packCode);
        p.setType(type);
        p.setJurisdiction(jurisdiction);
        p.setVersion(nextVersion);
        p.setEffectiveFrom(effectiveFrom == null ? LocalDate.now() : effectiveFrom);
        p.setActive(false);
        p.setPayload(payload == null ? Map.of() : payload);
        p.setCreatedBy(author);
        p.setBasedOnVersion(head);
        RulePack saved = rulePacks.save(p);
        String rat = (rationale == null || rationale.isBlank()) ? "" : rationale.trim();
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("jurisdiction", jurisdiction);
        detail.put("type", type);
        detail.put("version", nextVersion);
        detail.put("effectiveFrom", String.valueOf(saved.getEffectiveFrom()));
        detail.put("code", packCode);
        detail.put("rationale", rat);
        detail.put("basedOnVersion", head);
        if (extraDetail != null) extraDetail.forEach((k, v) -> { if (v != null) detail.put(k, v); });
        audit.human(author, "RULEPACK_DRAFTED", "RulePack", String.valueOf(saved.getId()),
                (summary != null ? summary
                        : "Draft %s %s v%d authored (unsigned, inactive)".formatted(jurisdiction, type, nextVersion))
                        + (rat.isEmpty() ? "" : " — " + rat),
                detail);
        return saved;
    }

    /** What the Auto-scoring import connector hands the persist step (built OUTSIDE any transaction). */
    public record ImportCommand(Canonical.PdCalibration src, String jurisdiction, String code,
                                Map<String, Object> derivedPayload, Map<String, String> gradeMap,
                                LocalDate effectiveFrom, String importer, String rationale, List<String> warnings) {
    }

    /** The persist step's outcome: a new draft, or the existing draft an exact replay maps to. */
    public record PersistOutcome(boolean duplicate, String idempotencyKey, String canonicalRef, RulePack pack,
                                 int headVersion) {
    }

    /**
     * The import's ONE short write (the module was read before this transaction opened): idempotency,
     * the inactive unsigned draft, the ingestion record and the HUMAN audit event commit together or
     * not at all.
     *
     * <p>Idempotency key = {@code model:revisionId:revisionHash@jurisdiction/base-vHEAD/map-<sha8>}.
     * The jurisdiction is in it because packs are jurisdiction-wide; the head, so a calibration that
     * went stale can be imported again onto the new head; the grade-map hash, so a corrected map is a
     * NEW draft (rule-pack drafts have no withdraw transition) while an exact replay is a no-op. The
     * stale guard then lets only one of two competing drafts activate.</p>
     */
    @Transactional
    public PersistOutcome persistImportedPdDraft(ImportCommand cmd) {
        keyedLock.lock("rule-packs", "all");   // G1: version line + activation are check-then-act
        Canonical.PdCalibration src = cmd.src();
        String type = PdCalibrationValidator.TYPE;
        int head = headVersion(cmd.jurisdiction(), type);
        String key = "%s:%s:%s@%s/base-v%d/map-%s".formatted(src.modelCode(), src.revisionId(), src.revisionHash(),
                cmd.jurisdiction(), head, mapHash(cmd.gradeMap()));
        if (key.length() > 200) throw ApiException.badRequest("idempotency key too long (" + key.length() + " > 200)");
        Optional<IngestionRecord> prior = ingestionGuard.priorIngestion(SourceSystem.AUTOSCORING, key);
        if (prior.isPresent()) {
            String ref = prior.get().getCanonicalRef();
            RulePack existing = packOfRef(ref);
            return new PersistOutcome(true, key, ref, existing, head);
        }

        Map<String, Object> calibration = new LinkedHashMap<>();
        calibration.put("source", PdCalibrationValidator.SOURCE_AUTOSCORING);
        calibration.put("modelCode", src.modelCode());
        calibration.put("revisionId", src.revisionId());
        calibration.put("revision", src.revision());
        calibration.put("revisionHash", src.revisionHash());
        calibration.put("calibrationHash", src.calibrationHash());
        // Stored in ladder order (best grade first) so the provenance reads like the pack it explains.
        Map<String, String> ladderOrdered = new LinkedHashMap<>();
        for (String g : validator.ladder()) {
            if (cmd.gradeMap().containsKey(g)) ladderOrdered.put(g, cmd.gradeMap().get(g));
        }
        calibration.put("gradeMap", ladderOrdered);
        List<Map<String, Object>> sourceGrades = new ArrayList<>();
        for (Canonical.PdCalibration.Grade g : src.grades()) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("grade", g.grade());
            row.put("pd", g.pd());
            sourceGrades.add(row);
        }
        calibration.put("sourceGrades", sourceGrades);
        calibration.put("entityTypes", src.entityTypes());
        calibration.put("importedBy", cmd.importer());
        calibration.put("importedAt", Instant.now().toString());
        List<String> upstream = new ArrayList<>();
        if (src.createdBy() != null) upstream.add(src.createdBy());
        if (src.publishedBy() != null) upstream.add(src.publishedBy());
        calibration.put("upstreamAuthors", upstream);
        calibration.put("idempotencyKey", key);

        Map<String, Object> payload = new LinkedHashMap<>(cmd.derivedPayload());
        payload.put(PdCalibrationValidator.CALIBRATION, calibration);

        String jur = cmd.jurisdiction();
        String code = (cmd.code() == null || cmd.code().isBlank())
                ? "%s_rating_pd_%s_r%d".formatted(jur.toLowerCase(Locale.ROOT).replace('-', '_'),
                src.modelCode().toLowerCase(Locale.ROOT), src.revision())
                : cmd.code().trim();

        Map<String, Object> extra = new LinkedHashMap<>();
        extra.put("calibrationSource", PdCalibrationValidator.SOURCE_AUTOSCORING);
        extra.put("modelCode", src.modelCode());
        extra.put("revisionId", src.revisionId());
        extra.put("revisionHash", src.revisionHash());
        extra.put("calibrationHash", src.calibrationHash());
        extra.put("gradeMap", calibration.get("gradeMap"));
        extra.put("upstreamAuthors", upstream);
        extra.put("idempotencyKey", key);
        extra.put("warnings", cmd.warnings());
        int next = nextVersionPreview(jur, type);
        RulePack draft = doCreateDraft(jur, type, code, payload, cmd.effectiveFrom(), cmd.importer(), cmd.rationale(),
                extra, "Draft %s RATING_PD_MAP v%d imported from Auto-scoring %s r%d (%s) (unsigned, inactive)"
                        .formatted(jur, next, src.modelCode(), src.revision(), src.revisionHash()));
        String ref = "RulePack:" + draft.getId();
        ingestionGuard.record(SourceSystem.AUTOSCORING, key, ref,
                "Auto-scoring %s r%d → %s RATING_PD_MAP v%d draft (inactive, unsigned)".formatted(
                        src.modelCode(), src.revision(), jur, draft.getVersion()));
        return new PersistOutcome(false, key, ref, draft, head);
    }

    /** The version the next draft of a line will take (only used to word the audit summary). */
    private int nextVersionPreview(String jurisdiction, String type) {
        return rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(jurisdiction, type)
                .stream().mapToInt(RulePack::getVersion).max().orElse(0) + 1;
    }

    private RulePack packOfRef(String ref) {
        if (ref == null || !ref.startsWith("RulePack:")) {
            throw ApiException.conflict("The ingestion record for this import names no rule pack (" + ref + ")");
        }
        long id;
        try {
            id = Long.parseLong(ref.substring("RulePack:".length()));
        } catch (NumberFormatException e) {
            throw ApiException.conflict("The ingestion record for this import names an unreadable pack ref (" + ref + ")");
        }
        return rulePacks.findById(id).orElseThrow(() -> ApiException.conflict(
                "The ingestion record for this import points at rule pack #" + id + ", which no longer exists"));
    }

    static Map<String, String> orderedMap(Map<String, String> m) {
        return m == null ? Map.of() : new TreeMap<>(m);
    }

    /** First 8 hex of sha256 over the canonical (key-sorted) grade map. */
    static String mapHash(Map<String, String> m) {
        StringBuilder sb = new StringBuilder();
        orderedMap(m).forEach((k, v) -> sb.append(k).append('=').append(v).append(';'));
        return sha256Hex(sb.toString()).substring(0, 8);
    }

    public static String sha256Hex(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    /** G6 — checker queue: unsigned, inactive drafts awaiting sign-off. */
    @Transactional(readOnly = true)
    public List<RulePack> draftQueue() {
        return rulePacks.findByActiveFalseOrderByJurisdictionAscTypeAscVersionDesc()
                .stream().filter(p -> !p.isFullySignedOff()).toList();
    }

    // ================================================================== sign-off (checkers)

    /** The two dual-control keys of a rule pack, each a ProtectedAction. */
    public enum Control {
        POLICY("policy", ProtectedAction.RULEPACK_SIGNOFF_POLICY),
        MODEL_RISK("model-risk", ProtectedAction.RULEPACK_SIGNOFF_MODEL_RISK);

        private final String label;
        private final ProtectedAction action;

        Control(String label, ProtectedAction action) {
            this.label = label;
            this.action = action;
        }

        public String label() { return label; }

        public ProtectedAction action() { return action; }

        public static Control parse(String control) {
            if (control == null) throw ApiException.badRequest("control must be 'policy' or 'model-risk'");
            return switch (control.trim().toLowerCase(Locale.ROOT)) {
                case "policy" -> POLICY;
                case "model-risk", "modelrisk" -> MODEL_RISK;
                default -> throw ApiException.badRequest("control must be 'policy' or 'model-risk'");
            };
        }
    }

    /** One reason a sign-off (or a preview acknowledgement) is refused, with its HTTP status. */
    public record Refusal(int status, String message) {
        public ApiException toException() {
            return new ApiException(HttpStatus.valueOf(status), message);
        }
    }

    /**
     * Identity / SoD / role refusals (no payload, no module): 1 actor absent (400), 2 non-human
     * principal (403), 3 maker = author/importer (403), 4 upstream author of an imported calibration
     * (403), 5 dual control (403), 6 missing sign-off role (403). SoD comes BEFORE the role check so a
     * maker-checker 403 keeps its meaning for a signer who also lacks the role.
     */
    @Transactional(readOnly = true)
    public List<Refusal> identityRefusals(RulePack pack, Control c, String actor) {
        List<Refusal> out = new ArrayList<>();
        if (ActorIdentity.isAbsent(actor)) {
            out.add(new Refusal(400, "X-Actor (a named human) is required to sign off a rule pack"));
            return out;
        }
        authority.principalRefusal(actor).ifPresent(m -> out.add(new Refusal(403, m)));
        boolean imported = pack.isImported();
        Map<String, Object> cal = PdCalibrationValidator.calibrationOf(pack);
        if (ActorIdentity.same(actor, pack.getCreatedBy())) {
            out.add(new Refusal(403, imported
                    ? "Sign-off actor '" + actor + "' imported this calibration (the maker of draft #" + pack.getId()
                    + ") — the importer cannot sign it off (maker-checker)"
                    : "Sign-off actor '" + actor + "' authored this pack — the author cannot sign off their own "
                    + "rule pack (maker-checker)"));
        }
        if (imported) {
            for (String up : PdCalibrationValidator.upstreamAuthorsOf(cal)) {
                if (ActorIdentity.same(actor, up)) {
                    out.add(new Refusal(403, "Sign-off actor '" + actor + "' authored or published Auto-scoring "
                            + cal.get("modelCode") + " r" + cal.get("revision") + ", the revision this pack imports — "
                            + "an upstream author cannot sign off its calibration in CPS"));
                    break;
                }
            }
        }
        if (c == Control.POLICY && ActorIdentity.same(actor, pack.getModelRiskSignedOffBy())) {
            out.add(new Refusal(403, "Policy sign-off actor '" + actor + "' cannot also be the model-risk signer — "
                    + "dual control requires two distinct humans"));
        }
        if (c == Control.MODEL_RISK && ActorIdentity.same(actor, pack.getPolicySignedOffBy())) {
            out.add(new Refusal(403, "Model-risk sign-off actor '" + actor + "' cannot also be the policy signer — "
                    + "dual control requires two distinct humans"));
        }
        authority.roleRefusal(actor, c.action()).ifPresent(m -> out.add(new Refusal(403, m)));
        return out;
    }

    /**
     * Every refusal, in order: identity (1-6), then — for an INACTIVE pack only — 7 the validator (409,
     * RATING_PD_MAP; plus, when {@code verifySource}, the re-fetched source revision and the stored
     * provenance for an imported pack), 8 the stale guard (409, on the ACTIVATING signature), 9 the
     * impact-preview gate (409, model-risk control of a RATING_PD_MAP). Re-signing an already-ACTIVE pack
     * keeps today's behaviour (identity checks only).
     */
    @Transactional(readOnly = true)
    public List<Refusal> signoffRefusals(RulePack pack, Control c, String actor, Canonical.PdCalibration refetched,
                                         boolean verifySource) {
        return signoffRefusals(pack, c, actor, refetched, verifySource, null);
    }

    /**
     * As above; for an inactive DOA_MATRIX, {@link DoaMatrixValidator} is re-run (409) with
     * {@code fxQuotable} — the FX table as read by the caller outside the transaction, or null for the
     * read-only readiness view (ISO shape only).
     */
    @Transactional(readOnly = true)
    public List<Refusal> signoffRefusals(RulePack pack, Control c, String actor, Canonical.PdCalibration refetched,
                                         boolean verifySource, java.util.Set<String> fxQuotable) {
        List<Refusal> out = identityRefusals(pack, c, actor);
        if (!out.isEmpty() && out.get(0).status() == 400) return out;
        if (pack.isActive()) return out;
        boolean pdMap = PdCalibrationValidator.isPdMap(pack.getType());
        if (pdMap) {
            List<String> problems = new ArrayList<>(validator.ladderProblems(pack.getPayload()));
            if (pack.isImported() && verifySource) {
                if (refetched == null) {
                    out.add(new Refusal(502, "The source revision of this imported calibration was not re-verified, "
                            + "so the sign-off is refused"));
                } else {
                    problems.addAll(validator.sourceProblems(refetched));
                    problems.addAll(validator.provenanceProblems(pack, refetched));
                }
            }
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "RATING_PD_MAP sign-off refused — the draft no longer passes "
                        + "PdCalibrationValidator — " + String.join("; ", problems)));
            }
        }
        if (DoaMatrixValidator.isDoaMatrix(pack.getType())) {
            List<String> problems = doaValidator.problems(pack.getPayload(), fxQuotable);
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "DOA_MATRIX sign-off refused — the draft does not pass DoaMatrixValidator — "
                        + "%d problem(s): %s".formatted(problems.size(), String.join("; ", problems))));
            }
        }
        if (com.helix.common.assessment.AssessmentMethodSchema.isAssessmentMethod(pack.getType())) {
            List<String> problems = com.helix.common.assessment.AssessmentMethodSchema.problems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "ASSESSMENT_METHOD sign-off refused — the draft does not pass the "
                        + "assessment-method schema — %d problem(s): %s".formatted(problems.size(),
                        String.join("; ", problems))));
            }
        }
        if (com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())) {
            List<String> problems = com.helix.common.autodecision.AutoDecisionPolicyValidator.problems(
                    pack.getPayload(), decisioning == null ? null : decisioning.declineCodes());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "AUTO_DECISION_POLICY sign-off refused — the draft does not pass the "
                        + "automated-decision validator — %d problem(s): %s".formatted(problems.size(),
                        String.join("; ", problems))));
            }
        }
        if (com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(pack.getType())) {
            List<String> problems = com.helix.common.provisioning.NpaStagingSchema.problems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "NPA_STAGING sign-off refused — the draft does not pass the NPA staging "
                        + "schema — %d problem(s): %s".formatted(problems.size(), String.join("; ", problems))));
            }
        }
        if ("PROVISIONING".equalsIgnoreCase(pack.getType())) {
            String clash = stagingOverlap(pack.getJurisdiction(), pack.getPayload());
            if (clash != null) out.add(new Refusal(409, clash));
        }
        if ("WORKFLOW_DEFINITION".equalsIgnoreCase(pack.getType())) {
            List<String> problems = stageWhenProblems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "WORKFLOW_DEFINITION sign-off refused — %d stage `when` problem(s): %s"
                        .formatted(problems.size(), String.join("; ", problems))));
            }
        }
        if ("PRICING".equalsIgnoreCase(pack.getType())) {
            List<String> problems = com.helix.common.facility.IslamicPricingSchema.problems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "PRICING sign-off refused — %d islamic problem(s): %s"
                        .formatted(problems.size(), String.join("; ", problems))));
            }
        }
        if ("CAPITAL_SA".equalsIgnoreCase(pack.getType())) {
            List<String> problems = com.helix.common.facility.IslamicCapitalSchema.problems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "CAPITAL_SA sign-off refused — %d islamic problem(s): %s"
                        .formatted(problems.size(), String.join("; ", problems))));
            }
            List<String> dd = com.helix.common.deployment.CapitalDueDiligenceRule.problems(pack.getPayload());
            if (!dd.isEmpty()) {
                out.add(new Refusal(409, "CAPITAL_SA sign-off refused — " + String.join("; ", dd)));
            }
        }
        if ("LGD_MAP".equalsIgnoreCase(pack.getType())) {
            List<String> problems = com.helix.common.facility.GuaranteeCoverLgdSchema.problems(pack.getPayload());
            if (!problems.isEmpty()) {
                out.add(new Refusal(409, "LGD_MAP sign-off refused — %d guarantee_cover problem(s): %s"
                        .formatted(problems.size(), String.join("; ", problems))));
            }
        }
        boolean activating = c == Control.POLICY ? pack.getModelRiskSignedOffBy() != null
                : pack.getPolicySignedOffBy() != null;
        if (activating) staleReason(pack).ifPresent(m -> out.add(new Refusal(409, m)));
        if (autoPreviewRequired(pack) && c == Control.MODEL_RISK
                && !ActorIdentity.same(pack.getPreviewAckBy(), actor)) {
            out.add(new Refusal(409, "Model-risk sign-off of an AUTO_DECISION_POLICY that decides cases (mode above "
                    + "SHADOW) needs the automated-decision impact preview recorded by the signer: '" + actor
                    + "' has not recorded it (read GET /decision/api/auto-decision/preview?packCode=" + pack.getCode()
                    + "&version=" + pack.getVersion() + ", then POST /config/api/rulepacks/" + pack.getId()
                    + "/preview-ack). The preview is read-only."));
        }
        // Week 3, lane b: the activating sign-off of an APPROVE_AND_DECLINE version — the activation fence (until
        // automated approvals are enabled end to end) and the rollout order (owner decision 1).
        if (activating && autoApproveMode(pack)) {
            if (!AUTO_APPROVAL_ENABLED) {
                out.add(new Refusal(409, "AUTO_APPROVAL_NOT_ENABLED: " + pack.getCode() + " v" + pack.getVersion()
                        + " is an APPROVE_AND_DECLINE policy, and automated approvals are not enabled on this build"
                        + " (their override, held applicant notice and write are not yet in place together) — it"
                        + " cannot be activated. Use DECLINE_ONLY or SHADOW."));
            }
            String order = rolloutOrderReason(pack);
            if (order != null) out.add(new Refusal(409, order));
        }
        if (pdMap && c == Control.MODEL_RISK && !ActorIdentity.same(pack.getPreviewAckBy(), actor)) {
            out.add(new Refusal(409, "Model-risk sign-off of a RATING_PD_MAP needs the Calibration Impact Preview "
                    + "recorded by the signer: '" + actor + "' has not recorded it (read GET "
                    + "/risk/api/risk/calibration/preview?packCode=" + pack.getCode() + "&version=" + pack.getVersion()
                    + ", then POST /config/api/rulepacks/" + pack.getId() + "/preview-ack). The preview is read-only "
                    + "and carries no outcome-based discriminatory evidence."));
        }
        if (com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(pack.getType()) && c == Control.MODEL_RISK
                && !ActorIdentity.same(pack.getPreviewAckBy(), actor)) {
            out.add(new Refusal(409, "Model-risk sign-off of an NPA_STAGING pack needs the Staging Impact Preview "
                    + "recorded by the signer: '" + actor + "' has not recorded it (read GET "
                    + "/portfolio/api/provisioning/staging/preview?packCode=" + pack.getCode() + "&version="
                    + pack.getVersion() + ", then POST /config/api/rulepacks/" + pack.getId() + "/preview-ack). The "
                    + "preview is read-only."));
        }
        return out;
    }

    /**
     * Week 3, lane b: the activation fence (LIFTED: the override of an automated approval and its notice hold are built and green). While false, the activating sign-off of an APPROVE_AND_DECLINE version
     * is 409 AUTO_APPROVAL_NOT_ENABLED (decision-service answers MODE_NOT_ENABLED for the mode as well). Lifted in ONE
     * commit, together with decision-service's {@code AutoDecisionService.AUTO_APPROVAL_ENABLED}.
     */
    static final boolean AUTO_APPROVAL_ENABLED = true;

    private static boolean autoApproveMode(RulePack pack) {
        if (!com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())) return false;
        Object m = pack.getPayload() == null ? null : pack.getPayload().get("mode");
        return m != null && com.helix.common.autodecision.AutoDecisionPolicyValidator.APPROVE_MODE
                .equalsIgnoreCase(String.valueOf(m).trim());
    }

    /** The approving scheme codes of a pack payload (schemes with a non-empty approveWhen). */
    @SuppressWarnings("unchecked")
    static List<String> approvingSchemes(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (payload == null || !(payload.get("schemes") instanceof List<?> list)) return out;
        for (Object o : list) {
            if (o instanceof Map<?, ?> s && s.get("approveWhen") instanceof List<?> aw && !aw.isEmpty()
                    && s.get("code") != null) {
                out.add(String.valueOf(s.get("code")).trim());
            }
        }
        return out;
    }

    /**
     * Week 3, owner decision 1 (SHADOW → DECLINE_ONLY → APPROVE_AND_DECLINE), read conservatively and enforced only
     * for the step that starts approving: every approving scheme code must have run in an EARLIER, dual-signed
     * DECLINE_ONLY version of the same pack (same jurisdiction and code, a lower version, both signatures recorded).
     * Null when it did; else the refusal text.
     */
    @SuppressWarnings("unchecked")
    String rolloutOrderReason(RulePack pack) {
        List<String> approving = approvingSchemes(pack.getPayload());
        java.util.Set<String> ranDeclineOnly = new java.util.HashSet<>();
        for (RulePack earlier : rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(pack.getJurisdiction(),
                pack.getType())) {
            if (earlier.getId().equals(pack.getId()) || !java.util.Objects.equals(earlier.getCode(), pack.getCode())
                    || earlier.getVersion() >= pack.getVersion()) continue;
            if (earlier.getPolicySignedOffBy() == null || earlier.getModelRiskSignedOffBy() == null) continue;
            Map<String, Object> p = earlier.getPayload();
            if (p == null || !"DECLINE_ONLY".equalsIgnoreCase(String.valueOf(p.get("mode")).trim())) continue;
            if (!(p.get("schemes") instanceof List<?> list)) continue;
            for (Object o : list) {
                if (o instanceof Map<?, ?> s && s.get("code") != null) ranDeclineOnly.add(String.valueOf(s.get("code")).trim());
            }
        }
        List<String> missing = approving.stream().filter(c -> !ranDeclineOnly.contains(c)).toList();
        if (missing.isEmpty()) return null;
        return "AUTO_DECISION_ROLLOUT_ORDER: " + pack.getCode() + " v" + pack.getVersion() + " would start approving "
                + (missing.size() == 1 ? "scheme " : "schemes ") + com.helix.common.web.HumanText.list(missing)
                + ", which never ran in an earlier dual-signed DECLINE_ONLY version of " + pack.getCode() + " in "
                + pack.getJurisdiction() + " — the rollout is SHADOW → DECLINE_ONLY → APPROVE_AND_DECLINE, each a newly"
                + " signed version. Activate a DECLINE_ONLY version with " + (missing.size() == 1 ? "it" : "them")
                + " first.";
    }

    /**
     * The stale guard. A RECORDED base must still be the line's head. A legacy draft (no base, pre-V2)
     * is refused when the head is a newer version OR was activated after the draft was created.
     */
    @Transactional(readOnly = true)
    public Optional<String> staleReason(RulePack pack) {
        Optional<RulePack> headPack = rulePacks.findFirstByJurisdictionAndTypeAndActiveTrueOrderByVersionDesc(
                pack.getJurisdiction(), pack.getType());
        if (headPack.isPresent() && headPack.get().getId().equals(pack.getId())) return Optional.empty();
        int head = headPack.map(RulePack::getVersion).orElse(0);
        String line = "the " + pack.getJurisdiction() + " " + pack.getType() + " line";
        if (pack.getBasedOnVersion() != null) {
            if (head != pack.getBasedOnVersion()) {
                return Optional.of("Pack %s v%d was drafted against v%d of %s, but the line's head is now v%d. "
                        .formatted(pack.getCode(), pack.getVersion(), pack.getBasedOnVersion(), line, head)
                        + "Activating it would silently revert v%d (last-signer-wins). Draft (or import) again against v%d."
                        .formatted(head, head));
            }
            return Optional.empty();
        }
        if (headPack.isEmpty()) return Optional.empty();
        boolean newer = head > pack.getVersion();
        Instant activatedAt = latest(headPack.get().getPolicySignedOffAt(), headPack.get().getModelRiskSignedOffAt());
        boolean activatedSince = activatedAt != null && pack.getCreatedAt() != null
                && activatedAt.isAfter(pack.getCreatedAt());
        if (newer || activatedSince) {
            return Optional.of(("Pack %s v%d predates the stale guard (no based-on version recorded) and the line's "
                    + "head v%d %s; activating it would revert v%d. Draft (or import) again against v%d.")
                    .formatted(pack.getCode(), pack.getVersion(), head,
                            newer ? "is newer than it" : "was activated after it was drafted", head, head));
        }
        return Optional.empty();
    }

    private static Instant latest(Instant a, Instant b) {
        if (a == null) return b;
        if (b == null) return a;
        return a.isAfter(b) ? a : b;
    }

    /** Back-compat entry point for callers that have no re-fetched source (hand-authored packs). */
    @Transactional
    public RulePack signOff(Long id, String control, String actor) {
        return signOff(id, control, actor, null);
    }

    /**
     * Dual sign-off (PRD §10/§11). A pack only becomes active once BOTH policy and model-risk have
     * signed. Activating supersedes the prior active version (when effective now). Every refusal of
     * {@link #signoffRefusals} applies; the first one is thrown and nothing is written.
     *
     * @param refetched for an inactive imported RATING_PD_MAP, the source revision as re-fetched from
     *                  Auto-scoring by the caller OUTSIDE this transaction
     */
    @Transactional
    public RulePack signOff(Long id, String control, String actor, Canonical.PdCalibration refetched) {
        return signOff(id, control, actor, refetched, null);
    }

    /** As above, with the FX currencies a DOA_MATRIX's currency is verified against (read outside). */
    @Transactional
    public RulePack signOff(Long id, String control, String actor, Canonical.PdCalibration refetched,
                            java.util.Set<String> fxQuotable) {
        keyedLock.lock("rule-packs", "all");   // G1: version line + activation are check-then-act
        RulePack pack = getPack(id);
        Control c = Control.parse(control);
        List<Refusal> refusals = signoffRefusals(pack, c, actor, refetched, true, fxQuotable);
        if (!refusals.isEmpty()) throw refusals.get(0).toException();

        Instant now = Instant.now();
        int headBefore = headVersion(pack.getJurisdiction(), pack.getType());
        boolean wasActive = pack.isActive();
        if (c == Control.POLICY) {
            pack.setPolicySignedOffBy(actor);
            pack.setPolicySignedOffAt(now);
        } else {
            pack.setModelRiskSignedOffBy(actor);
            pack.setModelRiskSignedOffAt(now);
        }
        Map<String, Object> cal = PdCalibrationValidator.calibrationOf(pack);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("control", c.label());
        detail.put("fullySignedOff", pack.isFullySignedOff());
        detail.put("protectedAction", c.action().key());
        detail.put("roleSatisfied", true);
        if (pack.getBasedOnVersion() != null) detail.put("basedOnVersion", pack.getBasedOnVersion());
        detail.put("headVersion", headBefore);
        if (pack.isImported() && cal != null) {
            detail.put("calibrationSource", cal.get("source"));
            detail.put("modelCode", cal.get("modelCode"));
            detail.put("revisionId", cal.get("revisionId"));
            if (!wasActive && refetched != null) {
                detail.put("revisionHashReverified", refetched.revisionHash());
            }
        } else if (PdCalibrationValidator.isPdMap(pack.getType())) {
            detail.put("calibrationSource", "HAND_AUTHORED");
        }
        if (DoaMatrixValidator.isDoaMatrix(pack.getType()) && !wasActive) {
            detail.put("doaMatrixValidated", true);
            detail.put("matrixCurrency", DoaMatrixValidator.declaredCurrency(pack.getPayload()));
            detail.put("fxQuotableVerified", fxQuotable != null);
        }
        if (c == Control.MODEL_RISK && pack.getPreviewSha256() != null && !wasActive) {
            detail.put("previewSha256", pack.getPreviewSha256());
        }
        audit.human(actor, "RULEPACK_SIGNOFF", "RulePack", String.valueOf(id),
                "%s sign-off recorded for pack %s v%d".formatted(c.label(), pack.getCode(), pack.getVersion()),
                detail);

        if (pack.isFullySignedOff() && !pack.isActive()) {
            pack.setActive(true);
            // G6: effective-date-aware supersession. An IMMEDIATE pack (effectiveFrom <= today)
            // supersedes all prior versions now (prior behaviour). A FUTURE-dated pack is activated
            // but left alongside the currently-effective version; the read-time resolver (activePack)
            // serves the current one until the date arrives.
            boolean effectiveNow = pack.getEffectiveFrom() == null
                    || !pack.getEffectiveFrom().isAfter(LocalDate.now());
            List<Integer> superseded = new ArrayList<>();
            if (effectiveNow) {
                rulePacks.findByJurisdictionAndTypeOrderByVersionDesc(pack.getJurisdiction(), pack.getType())
                        .stream().filter(p -> !p.getId().equals(pack.getId()))
                        .forEach(p -> {
                            if (p.isActive()) superseded.add(p.getVersion());
                            p.setActive(false);
                        });
            }
            Map<String, Object> act = new LinkedHashMap<>();
            act.put("jurisdiction", pack.getJurisdiction());
            act.put("type", pack.getType());
            act.put("effectiveNow", effectiveNow);
            act.put("effectiveFrom", String.valueOf(pack.getEffectiveFrom()));
            if (pack.getBasedOnVersion() != null) act.put("basedOnVersion", pack.getBasedOnVersion());
            act.put("headVersionBefore", headBefore);
            act.put("supersededVersions", superseded);
            if (pack.isImported() && cal != null) {
                act.put("calibrationSource", cal.get("source"));
                act.put("modelCode", cal.get("modelCode"));
                act.put("revisionId", cal.get("revisionId"));
                act.put("revisionHash", cal.get("revisionHash"));
            }
            audit.engine("RULEPACK_ACTIVATED", "RulePack", String.valueOf(id),
                    "Pack %s v%d activated after dual sign-off%s".formatted(pack.getCode(), pack.getVersion(),
                            effectiveNow ? "" : " (future-dated — effective " + pack.getEffectiveFrom() + ")"),
                    act);
        }
        return rulePacks.save(pack);
    }

    /**
     * Theme Q (Q5): while an NPA_STAGING pack is in force for the jurisdiction, a PROVISIONING version that changes a
     * flat staging key from the active PROVISIONING value is refused (the message), else null.
     */
    String stagingOverlap(String jurisdiction, Map<String, Object> payload) {
        RulePack npa = activePackOrNull(jurisdiction, com.helix.common.provisioning.NpaStagingSchema.TYPE);
        if (npa == null) return null;
        RulePack active = activePackOrNull(jurisdiction, "PROVISIONING");
        List<String> changed = com.helix.common.provisioning.NpaStagingSchema.changedStagingKeys(payload,
                active == null ? null : active.getPayload());
        if (changed.isEmpty()) return null;
        return "STAGING_OVERLAP: NPA_STAGING " + npa.getCode() + " v" + npa.getVersion() + " is in force for "
                + jurisdiction + " and holds the staging cuts, so a PROVISIONING version may not change "
                + String.join(", ", changed) + " from the active PROVISIONING value; change the cut in a new "
                + "NPA_STAGING version instead";
    }

    // ================================================================== impact-preview evidence

    /**
     * Who may record the Calibration Impact Preview: only someone who could then sign the model-risk
     * control — a named human holding MODEL_RISK, not the maker, not an upstream author, not the policy
     * signer — so nobody else can overwrite (and thereby keep closed) the model-risk signer's evidence.
     */
    @Transactional(readOnly = true)
    public List<Refusal> previewAckRefusals(RulePack pack, String actor) {
        List<Refusal> out = new ArrayList<>();
        if (ActorIdentity.isAbsent(actor)) {
            out.add(new Refusal(400, "X-Actor (a named human) is required to record the impact preview"));
            return out;
        }
        if (com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())) {
            if (!autoPreviewRequired(pack) && !pack.isActive()) {
                out.add(new Refusal(409, "Pack " + pack.getCode() + " v" + pack.getVersion() + " is an "
                        + "AUTO_DECISION_POLICY that decides nothing (mode OFF or SHADOW) — the impact preview is "
                        + "required only before a version that decides cases can activate"));
            }
        } else if (com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(pack.getType())) {
            // Theme Q (Q5): every inactive NPA_STAGING version needs the Staging Impact Preview before it activates
        } else if (!PdCalibrationValidator.isPdMap(pack.getType())) {
            out.add(new Refusal(409, "Pack " + pack.getCode() + " v" + pack.getVersion() + " is a " + pack.getType()
                    + ", not a RATING_PD_MAP or an AUTO_DECISION_POLICY — the impact preview applies to those only"));
        }
        if (pack.isActive()) {
            out.add(new Refusal(409, "Pack " + pack.getCode() + " v" + pack.getVersion() + " is already active — "
                    + "the impact preview is evidence for a sign-off that has not happened yet"));
        }
        if (pack.getModelRiskSignedOffBy() != null) {
            out.add(new Refusal(409, "Pack " + pack.getCode() + " v" + pack.getVersion() + " is already model-risk "
                    + "signed by '" + pack.getModelRiskSignedOffBy() + "'"));
        }
        if (!out.isEmpty()) return out;
        for (Refusal r : identityRefusals(pack, Control.MODEL_RISK, actor)) {
            out.add(new Refusal(r.status(), "Only the prospective model-risk signer may record the impact preview: "
                    + r.message()));
        }
        return out;
    }

    /** Records the acknowledgement (the preview itself was read by the caller OUTSIDE this transaction). */
    @Transactional
    public RulePack recordPreviewAck(Long id, String actor, String previewSha256) {
        keyedLock.lock("rule-packs", "all");   // G1: version line + activation are check-then-act
        RulePack pack = getPack(id);
        List<Refusal> refusals = previewAckRefusals(pack, actor);
        if (!refusals.isEmpty()) throw refusals.get(0).toException();
        String previous = pack.getPreviewAckBy();
        pack.setPreviewAckBy(actor);
        pack.setPreviewAckAt(Instant.now());
        pack.setPreviewSha256(previewSha256);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("previewSha256", previewSha256);
        detail.put("packCode", pack.getCode());
        detail.put("version", pack.getVersion());
        detail.put("source", previewSource(pack));
        if (previous != null && !ActorIdentity.same(previous, actor)) detail.put("replacesAcknowledgementBy", previous);
        audit.human(actor, "RULEPACK_PREVIEW_ACKNOWLEDGED", "RulePack", String.valueOf(id),
                "%s recorded viewing the %s for %s v%d".formatted(actor, previewName(pack), pack.getCode(),
                        pack.getVersion()), detail);
        return rulePacks.save(pack);
    }

    /**
     * H.6: an inactive AUTO_DECISION_POLICY whose mode decides cases (above SHADOW) needs the model-risk
     * signer's acknowledgement of the automated-decision impact preview before it can activate.
     */
    public static boolean autoPreviewRequired(RulePack pack) {
        return pack != null && !pack.isActive()
                && com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())
                && com.helix.common.autodecision.AutoDecisionPolicyValidator.decidesAnything(pack.getPayload());
    }

    /** Which service answers this pack's impact preview. */
    public static String previewSource(RulePack pack) {
        return com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())
                ? "decision-service"
                : com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(pack.getType()) ? "portfolio-service"
                : "risk-service";
    }

    static String previewName(RulePack pack) {
        return com.helix.common.autodecision.AutoDecisionPolicyValidator.isAutoDecisionPolicy(pack.getType())
                ? "automated-decision impact preview"
                : com.helix.common.provisioning.NpaStagingSchema.isNpaStaging(pack.getType()) ? "Staging Impact Preview"
                : "Calibration Impact Preview";
    }

    // ================================================================== readiness (read-only)

    /** Per-control eligibility of the current actor. */
    public record ControlReadiness(String signedBy, boolean eligible, List<String> reasons) {
    }

    /** Everything the sign-off buttons need, with no outbound call (the source is re-verified AT sign-off). */
    public record SignoffReadiness(Long packId, String code, String type, String jurisdiction, int version,
                                   boolean active, boolean fullySignedOff, Integer basedOnVersion, int headVersion,
                                   boolean stale, String staleBasis, String staleReason, boolean imported,
                                   Map<String, Object> calibration, List<String> ladder,
                                   List<String> validatorProblems, boolean previewRequired, String previewAckBy,
                                   Instant previewAckAt, String previewSha256, String actor, String note,
                                   ControlReadiness policy, ControlReadiness modelRisk) {
    }

    @Transactional(readOnly = true)
    public SignoffReadiness readiness(Long id, String actor) {
        RulePack pack = getPack(id);
        int head = headVersion(pack.getJurisdiction(), pack.getType());
        Optional<String> stale = pack.isActive() ? Optional.empty() : staleReason(pack);
        boolean pdMap = PdCalibrationValidator.isPdMap(pack.getType());
        List<String> problems = new ArrayList<>(pdMap && !pack.isActive()
                ? validator.ladderProblems(pack.getPayload()) : List.of());
        // A DOA_MATRIX draft's problems, without the FX read (readiness makes no outbound call: the
        // currency's quotability is re-verified at sign-off).
        if (DoaMatrixValidator.isDoaMatrix(pack.getType()) && !pack.isActive()) {
            problems.addAll(doaValidator.problems(pack.getPayload(), null));
        }
        String who = ActorIdentity.isAbsent(actor) ? null : actor;
        return new SignoffReadiness(pack.getId(), pack.getCode(), pack.getType(), pack.getJurisdiction(),
                pack.getVersion(), pack.isActive(), pack.isFullySignedOff(), pack.getBasedOnVersion(), head,
                stale.isPresent(), stale.isEmpty() ? null : (pack.getBasedOnVersion() == null ? "VERSION_ORDER_LEGACY" : "RECORDED"),
                stale.orElse(null), pack.isImported(), PdCalibrationValidator.calibrationOf(pack), validator.ladder(),
                problems, (pdMap && !pack.isActive()) || autoPreviewRequired(pack), pack.getPreviewAckBy(),
                pack.getPreviewAckAt(),
                pack.getPreviewSha256(), who,
                pack.isImported() ? "For an imported calibration the source revision is re-verified at sign-off "
                        + "(Auto-scoring must be reachable then)." : null,
                controlReadiness(pack, Control.POLICY, who), controlReadiness(pack, Control.MODEL_RISK, who));
    }

    private ControlReadiness controlReadiness(RulePack pack, Control c, String actor) {
        String signedBy = c == Control.POLICY ? pack.getPolicySignedOffBy() : pack.getModelRiskSignedOffBy();
        if (actor == null) {
            return new ControlReadiness(signedBy, false, List.of("Select a named actor first"));
        }
        List<String> reasons = new ArrayList<>();
        if (signedBy != null && !pack.isActive()) reasons.add("already signed by " + signedBy);
        for (Refusal r : signoffRefusals(pack, c, actor, null, false)) reasons.add(r.message());
        return new ControlReadiness(signedBy, reasons.isEmpty(), reasons);
    }
}
