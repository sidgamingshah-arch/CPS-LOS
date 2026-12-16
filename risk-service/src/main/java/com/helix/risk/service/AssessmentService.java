package com.helix.risk.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.assessment.AssessmentMethodSchema;
import com.helix.common.audit.AuditService;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.OriginationClient.SpreadOfRecordDto;
import com.helix.risk.client.RulePackReadClient;
import com.helix.risk.dto.CalibrationDtos.RulePackView;
import com.helix.risk.entity.FacilityAssessment;
import com.helix.risk.entity.ProjectionVersion;
import com.helix.risk.repo.FacilityAssessmentRepository;
import com.helix.risk.repo.ProjectionVersionRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Facility assessments (roadmap Theme B1–B3): RUN the deterministic {@link AssessmentEngine} under the governed
 * ASSESSMENT_METHOD pack and persist the result as the deal's next version; CONFIRM a version as the assessment of
 * record (a named person, maker ≠ checker); READ the chain and the assessment of record.
 *
 * <h2>Run, in order</h2>
 * <ol>
 *   <li>A named X-Actor (400 — the controller); it is the run's MAKER.</li>
 *   <li>origination-service's spread of record (404 unknown deal, 502 outage). A spread with any SIMULATED cell is
 *       409 {@code SIMULATED_SPREAD}; an unconfirmed spread is 409 {@code SPREAD_NOT_CONFIRMED} — demo data and
 *       unchecked figures never become an assessed limit.</li>
 *   <li>One currency: every facility, the latest period and the pack in the deal's currency, else 409
 *       {@code ASSESSMENT_CURRENCY_MISMATCH} (no FX conversion is attempted).</li>
 *   <li>The pack: the ACTIVE ASSESSMENT_METHOD of the deal's jurisdiction, or — for {@code rerunOf} — the pack that
 *       version was PINNED to, by code + version (a strict read: 502 / 404, never a fallback). It must pass
 *       {@link AssessmentMethodSchema#problems} (409 {@code ASSESSMENT_PACK_INVALID}).</li>
 *   <li>Where a selected method reads a projection: the deal's CONFIRMED projection version, else 409
 *       {@code PROJECTIONS_REQUIRED} naming the facilities and methods.</li>
 *   <li>The engine, then ONE short transaction writes version max+1 and stamps {@code audit.engine("ASSESSMENT_RUN")}.</li>
 * </ol>
 * Every upstream read happens before the transaction: the single SQLite connection is never held across HTTP.
 *
 * <h2>Confirm, in order</h2>
 * X-Actor (400); a person (403 {@code forbiddenAutonomy} naming the kind); {@link ProtectedAction#ASSESSMENT_CONFIRM}
 * (403); the inputs still the ones the version read — the same confirmed spread version and values, the same confirmed
 * projection version — else 409 {@code ASSESSMENT_INPUTS_MOVED}; then in one transaction: DRAFT only (409), the
 * latest version only (409 {@code ASSESSMENT_NOT_LATEST}), confirmer ≠ runner (403), complete (409
 * {@code ASSESSMENT_INCOMPLETE}); the prior assessment of record becomes SUPERSEDED; {@code audit.human("ASSESSMENT_CONFIRMED")}.
 * Confirming moves no figure of the version and no rating, capital or pricing figure anywhere.
 */
@Service
public class AssessmentService {

    public static final String TYPE = AssessmentMethodSchema.TYPE;

    private final FacilityAssessmentRepository repo;
    private final ProjectionVersionRepository projections;
    private final OriginationClient origination;
    private final RulePackReadClient packs;
    private final ObjectProvider<FacilityTypeResolver> facilityTypes;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ObjectMapper canonical = new ObjectMapper().configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);
    private final ObjectMapper plain = new ObjectMapper();

    public AssessmentService(FacilityAssessmentRepository repo, ProjectionVersionRepository projections,
                             OriginationClient origination, RulePackReadClient packs,
                             ObjectProvider<FacilityTypeResolver> facilityTypes, ActorDirectory directory,
                             AuditService audit, PlatformTransactionManager txManager) {
        this.repo = repo;
        this.projections = projections;
        this.origination = origination;
        this.packs = packs;
        this.facilityTypes = facilityTypes;
        this.directory = directory;
        this.audit = audit;
        this.tx = new TransactionTemplate(txManager);
    }

    /** The run request: facility parameters keyed by facility reference, an optional pinned re-run, a note. */
    public record RunRequest(Map<String, Map<String, Object>> facilities, Integer rerunOf, String note) {
    }

    // =========================================================================================== run

    public FacilityAssessment run(String reference, RunRequest req, String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named person) is required to run an assessment");
        RunRequest r = req == null ? new RunRequest(Map.of(), null, null) : req;
        SpreadOfRecordDto sor = origination.spreadOfRecord(reference);
        requireSpreadOfRecord(sor, reference);
        String ccy = sor.currency() == null ? null : sor.currency().toUpperCase(Locale.ROOT);
        SpreadOfRecordDto.PeriodDto latest = sor.periods().stream().filter(p -> p.ordinal() == 0).findFirst()
                .orElse(sor.periods().get(0));
        List<String> mismatched = new ArrayList<>();
        if (latest.currency() != null && !latest.currency().equalsIgnoreCase(ccy)) {
            mismatched.add("the latest spread period " + latest.label() + " is in " + latest.currency());
        }
        for (SpreadOfRecordDto.FacilityDto f : sor.facilities()) {
            if (f.currency() != null && !f.currency().equalsIgnoreCase(ccy)) {
                mismatched.add("facility " + f.reference() + " (" + f.facilityType() + ") is in " + f.currency());
            }
        }
        Map<String, Map<String, Object>> params = r.facilities() == null ? Map.of() : r.facilities();
        Set<String> known = new java.util.HashSet<>();
        for (SpreadOfRecordDto.FacilityDto f : sor.facilities()) known.add(f.reference());
        List<String> unknown = params.keySet().stream().filter(k -> !known.contains(k)).sorted().toList();
        if (!unknown.isEmpty()) {
            throw ApiException.badRequest("Facility parameters name facilities " + reference + " does not have: "
                    + HumanText.list(unknown));
        }

        // ---- the pack: active, or the pin of the version being re-run
        FacilityAssessment rerunOf = null;
        RulePackView pack;
        String resolution;
        if (r.rerunOf() != null) {
            rerunOf = repo.findByApplicationReferenceAndVersionNo(reference, r.rerunOf())
                    .orElseThrow(() -> ApiException.notFound("No assessment version " + r.rerunOf() + " for " + reference));
            FacilityAssessment pin = rerunOf;
            pack = packs.lookup(pin.getPackCode(), pin.getPackVersion())
                    .orElseThrow(() -> ApiException.conflict("ASSESSMENT_PIN_UNKNOWN: version " + pin.getVersionNo()
                            + " of " + reference + " is pinned to " + pin.getPackCode() + " v" + pin.getPackVersion()
                            + ", which config-service no longer knows; nothing was run"));
            if (pin.getPackId() != null && pack.id() != null && !pin.getPackId().equals(pack.id())) {
                throw ApiException.conflict("ASSESSMENT_PIN_CONTRADICTED: version " + pin.getVersionNo() + " is pinned to pack #"
                        + pin.getPackId() + " but config-service serves " + pin.getPackCode() + " v" + pin.getPackVersion()
                        + " as #" + pack.id() + "; nothing was run");
            }
            resolution = FacilityAssessment.RESOLUTION_PINNED_RERUN;
        } else {
            try {
                pack = packs.active(sor.jurisdiction(), TYPE);
            } catch (ApiException e) {
                if (e.getStatus() == HttpStatus.NOT_FOUND) {
                    throw ApiException.conflict("ASSESSMENT_PACK_MISSING: " + sor.jurisdiction() + " has no active "
                            + TYPE + " rule pack, so no method can be selected; nothing was run");
                }
                throw e;
            }
            resolution = FacilityAssessment.RESOLUTION_ACTIVE;
        }
        if (pack == null || !TYPE.equals(pack.type())) {
            throw ApiException.conflict("ASSESSMENT_PACK_INVALID: the pack resolved for " + reference + " is not an " + TYPE);
        }
        List<String> problems = AssessmentMethodSchema.problems(pack.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("ASSESSMENT_PACK_INVALID: " + pack.code() + " v" + pack.version()
                    + " does not pass the assessment-method schema — " + String.join("; ", problems));
        }
        Object packCcy = pack.payload().get("currency");
        if (packCcy != null && !String.valueOf(packCcy).equalsIgnoreCase(ccy)) {
            mismatched.add("the pack " + pack.code() + " v" + pack.version() + " states its amounts in " + packCcy);
        }
        if (!mismatched.isEmpty()) {
            throw ApiException.conflict("ASSESSMENT_CURRENCY_MISMATCH: " + reference + " is in " + ccy + ", but "
                    + HumanText.list(mismatched) + ". An assessment states money in ONE currency and converts nothing; "
                    + "nothing was run");
        }

        // ---- the context
        List<AssessmentEngine.Facility> facilities = new ArrayList<>();
        for (SpreadOfRecordDto.FacilityDto f : sor.facilities()) {
            facilities.add(new AssessmentEngine.Facility(f.id(), f.reference(), f.facilityType(), canonical(f.facilityType()),
                    f.amount(), f.currency(), f.tenorMonths(), f.indicativeRate(), f.primary()));
        }
        AssessmentEngine.Spread spread = new AssessmentEngine.Spread(sor.confirmedVersionNo(), latest.label(),
                latest.values() == null ? Map.of() : new LinkedHashMap<>(latest.values()));
        AssessmentEngine.Pack enginePack = new AssessmentEngine.Pack(pack.id(), pack.code(), pack.version(), pack.payload());
        ProjectionVersion pv = confirmedProjection(reference);
        AssessmentEngine.Projection projection = pv == null ? null : new AssessmentEngine.Projection(pv.getVersionNo(),
                pv.getTemplateKey(), pv.getTemplateVersion(), years(pv));
        AssessmentEngine.Context ctx = new AssessmentEngine.Context(reference, sor.segment(), sor.sector(), ccy, spread,
                projection, facilities, params);
        List<AssessmentEngine.Selection> needing = AssessmentEngine.needingProjection(enginePack,
                AssessmentEngine.select(enginePack, ctx));
        if (!needing.isEmpty() && projection == null) {
            List<String> named = needing.stream().map(s -> s.facility().reference() + " (" + s.facility().facilityType()
                    + " → " + s.method() + ")").toList();
            throw ApiException.conflict("PROJECTIONS_REQUIRED: " + pack.code() + " v" + pack.version() + " assesses "
                    + HumanText.list(named) + " on a projection, and " + reference + " has no CONFIRMED projection "
                    + "(confirm one at POST /api/risk/" + reference + "/projection/confirm); nothing was run");
        }
        boolean readsProjection = !needing.isEmpty();
        Map<String, Object> result = AssessmentEngine.run(enginePack, ctx);

        Map<String, Object> inputs = new LinkedHashMap<>();
        Map<String, Object> spreadIn = new LinkedHashMap<>();
        spreadIn.put("source", "GET /origination/api/applications/" + reference + "/spread-of-record");
        spreadIn.put("versionNo", sor.confirmedVersionNo());
        spreadIn.put("confirmedBy", sor.confirmedBy());
        spreadIn.put("confirmedAt", sor.confirmedAt());
        spreadIn.put("periodLabel", latest.label());
        spreadIn.put("periodMonths", latest.periodMonths());
        spreadIn.put("annualisationFactor", latest.annualisationFactor());
        spreadIn.put("values", spread.values());
        inputs.put("spread", spreadIn);
        if (readsProjection && projection != null) {
            Map<String, Object> projIn = new LinkedHashMap<>();
            projIn.put("source", "GET /risk/api/risk/" + reference + "/projection/versions");
            projIn.put("versionNo", projection.versionNo());
            projIn.put("status", pv.getStatus());
            projIn.put("confirmedBy", pv.getConfirmedBy());
            projIn.put("templateKey", projection.templateKey());
            projIn.put("templateVersion", projection.templateVersion());
            projIn.put("years", projection.years());
            inputs.put("projection", projIn);
        } else {
            inputs.put("projection", null);
        }
        List<Map<String, Object>> facIn = new ArrayList<>();
        for (AssessmentEngine.Facility f : facilities) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", f.id());
            m.put("reference", f.reference());
            m.put("facilityType", f.facilityType());
            m.put("canonicalType", f.canonicalType());
            m.put("amount", f.amount());
            m.put("currency", f.currency());
            m.put("tenorMonths", f.tenorMonths());
            m.put("indicativeRate", f.indicativeRate());
            m.put("primary", f.primary());
            m.put("source", "GET /origination/api/applications/" + reference + "/spread-of-record");
            facIn.add(m);
        }
        inputs.put("facilities", facIn);
        inputs.put("facilityParameters", params);
        Map<String, Object> packIn = new LinkedHashMap<>();
        packIn.put("id", pack.id());
        packIn.put("code", pack.code());
        packIn.put("version", pack.version());
        packIn.put("jurisdiction", pack.jurisdiction());
        packIn.put("resolution", resolution);
        packIn.put("rerunOfVersionNo", rerunOf == null ? null : rerunOf.getVersionNo());
        packIn.put("payload", pack.payload());
        inputs.put("pack", packIn);

        String resultJson = json(plain, result);
        String fingerprint = sha256(json(canonical, Map.of("versionNo", spread.versionNo(), "period", latest.label(),
                "values", new TreeMap<>(spread.values()))));
        Map<String, Object> totals = AssessmentEngine.mapOf(result.get("totals"));
        String finalResolution = resolution;
        Integer rerunNo = rerunOf == null ? null : rerunOf.getVersionNo();
        Integer projectionNo = readsProjection && projection != null ? projection.versionNo() : null;
        return tx.execute(st -> {
            int next = repo.findFirstByApplicationReferenceOrderByVersionNoDesc(reference)
                    .map(a -> a.getVersionNo() + 1).orElse(1);
            FacilityAssessment a = new FacilityAssessment();
            a.setApplicationReference(reference);
            a.setVersionNo(next);
            a.setStatus(FacilityAssessment.DRAFT);
            a.setAdvisory(true);
            a.setJurisdiction(sor.jurisdiction());
            a.setCurrency(ccy);
            a.setMoneyBasis("SINGLE_CURRENCY");
            a.setPackId(pack.id());
            a.setPackCode(pack.code());
            a.setPackVersion(pack.version());
            a.setPackIllustrative(Boolean.TRUE.equals(pack.payload().get("illustrative")));
            a.setPackResolution(finalResolution);
            a.setRerunOfVersionNo(rerunNo);
            a.setSpreadVersionNo(spread.versionNo());
            a.setSpreadPeriodLabel(latest.label());
            a.setSpreadConfirmedBy(sor.confirmedBy());
            a.setSpreadFingerprint(fingerprint);
            a.setProjectionVersionNo(projectionNo);
            a.setFacilityCount(facilities.size());
            a.setAssessedCount(((Number) totals.getOrDefault("assessedFacilities", 0)).intValue());
            a.setComplete(Boolean.TRUE.equals(result.get("complete")));
            a.setTotalAssessed(totals.get("totalAssessed") instanceof Number n ? n.doubleValue() : null);
            a.setTotalRequested(totals.get("totalRequested") instanceof Number n ? n.doubleValue() : null);
            a.setEngineVersion(AssessmentEngine.ENGINE_VERSION);
            a.setInputs(inputs);
            a.setResult(result);
            a.setResultSha256(sha256(resultJson));
            a.setNote(r.note() == null || r.note().isBlank() ? null : r.note().trim());
            a.setRunBy(actor);
            FacilityAssessment saved = repo.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("versionNo", saved.getVersionNo());
            detail.put("runBy", actor);
            detail.put("packCode", pack.code());
            detail.put("packVersion", pack.version());
            detail.put("packResolution", finalResolution);
            if (rerunNo != null) detail.put("rerunOfVersionNo", rerunNo);
            detail.put("spreadVersionNo", spread.versionNo());
            if (projectionNo != null) detail.put("projectionVersionNo", projectionNo);
            detail.put("facilities", facilities.size());
            detail.put("assessed", saved.getAssessedCount());
            detail.put("complete", saved.isComplete());
            detail.put("totalAssessed", saved.getTotalAssessed());
            detail.put("currency", ccy);
            detail.put("modelCall", false);
            detail.put("resultSha256", saved.getResultSha256());
            audit.engine("ASSESSMENT_RUN", "Application", reference,
                    "Assessment v%d run for %s under %s v%d (%s): %d of %d facilities assessed%s (deterministic, no model call)"
                            .formatted(saved.getVersionNo(), actor, pack.code(), pack.version(),
                                    finalResolution.equals(FacilityAssessment.RESOLUTION_PINNED_RERUN)
                                            ? "pinned from v" + rerunNo : "active pack",
                                    saved.getAssessedCount(), facilities.size(),
                                    saved.getTotalAssessed() == null ? "" : ", total "
                                            + AssessmentEngine.money(saved.getTotalAssessed(), ccy)),
                    detail);
            return saved;
        });
    }

    private void requireSpreadOfRecord(SpreadOfRecordDto sor, String reference) {
        if (sor.simulatedCellCount() > 0) {
            throw ApiException.conflict(("SIMULATED_SPREAD: %d cell(s) of %s's spread carry the SIMULATED demo marker "
                    + "(%s). Demo data never becomes an assessed limit; replace the demo periods with the borrower's own "
                    + "figures, confirm the spread, then run the assessment").formatted(sor.simulatedCellCount(), reference,
                    HumanText.list(sor.simulatedLines() == null ? List.of() : sor.simulatedLines())));
        }
        if (!sor.spreadConfirmed() || sor.confirmedVersionNo() == null) {
            throw ApiException.conflict(("SPREAD_NOT_CONFIRMED: %s's spread %s is not confirmed. An assessment reads the "
                    + "spread of RECORD only — a second person confirms the spread first (POST /origination/api/applications/"
                    + "%s/spread/confirm)").formatted(reference,
                    sor.latestVersionNo() == null ? "(none entered)" : "version " + sor.latestVersionNo(), reference));
        }
        if (sor.periods() == null || sor.periods().isEmpty()) {
            throw ApiException.conflict("SPREAD_NOT_CONFIRMED: " + reference + " has no spread period to assess");
        }
    }

    private String canonical(String type) {
        try {
            FacilityTypeResolver r = facilityTypes.getIfAvailable();
            if (r == null) return type;
            String c = r.canonicalFor(type);
            return c == null ? type : c;
        } catch (RuntimeException e) {
            return type;   // the vocabulary unreadable: the literal type is still matched by the rules
        }
    }

    /** The deal's CONFIRMED projection version (the current, not-superseded one), or null. */
    private ProjectionVersion confirmedProjection(String reference) {
        return projections.findFirstByApplicationReferenceAndStatusNotOrderByVersionNoDesc(reference,
                        ProjectionVersion.SUPERSEDED)
                .filter(v -> ProjectionVersion.CONFIRMED.equals(v.getStatus()))
                .orElse(null);
    }

    private static List<Map<String, Double>> years(ProjectionVersion v) {
        List<Map<String, Double>> out = new ArrayList<>();
        Map<String, Object> snap = v.getSnapshot();
        if (snap == null || !(snap.get("years") instanceof List<?> rows)) return out;
        List<Map<?, ?>> sorted = new ArrayList<>();
        for (Object o : rows) if (o instanceof Map<?, ?> m) sorted.add(m);
        sorted.sort(java.util.Comparator.comparingInt(m -> m.get("year") instanceof Number n ? n.intValue() : 0));
        for (Map<?, ?> m : sorted) {
            Map<String, Double> values = new LinkedHashMap<>();
            if (m.get("values") instanceof Map<?, ?> vm) {
                for (var e : vm.entrySet()) {
                    if (e.getValue() instanceof Number n) values.put(String.valueOf(e.getKey()), n.doubleValue());
                }
            }
            out.add(values);
        }
        return out;
    }

    // =========================================================================================== confirm

    public FacilityAssessment confirm(String reference, int versionNo, String actor) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named person) is required to confirm an assessment");
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(actor);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: confirming the assessment of record is a "
                    + "named person's act (ACTOR_ROLE principal kind / AI_AGENT role / system name rule), whatever roles it "
                    + "holds").formatted(actor, kind));
        }
        directory.require(actor, ProtectedAction.ASSESSMENT_CONFIRM);
        FacilityAssessment row = repo.findByApplicationReferenceAndVersionNo(reference, versionNo)
                .orElseThrow(() -> ApiException.notFound("No assessment version " + versionNo + " for " + reference));
        // The inputs must still be the ones the version read — re-read OUTSIDE the transaction.
        SpreadOfRecordDto sor = origination.spreadOfRecord(reference);
        List<String> moved = new ArrayList<>();
        if (sor.simulatedCellCount() > 0) moved.add("the spread now carries SIMULATED cells");
        if (!sor.spreadConfirmed() || sor.confirmedVersionNo() == null) {
            moved.add("the spread is no longer confirmed");
        } else if (sor.confirmedVersionNo() != row.getSpreadVersionNo()) {
            moved.add("the spread of record is now version " + sor.confirmedVersionNo() + " (the assessment read version "
                    + row.getSpreadVersionNo() + ")");
        } else {
            SpreadOfRecordDto.PeriodDto latest = sor.periods().stream().filter(p -> p.ordinal() == 0).findFirst().orElse(null);
            String fp = latest == null ? "" : sha256(json(canonical, Map.of("versionNo", sor.confirmedVersionNo(),
                    "period", latest.label(), "values", new TreeMap<>(latest.values() == null ? Map.of() : latest.values()))));
            if (!fp.equals(row.getSpreadFingerprint())) moved.add("the spread values differ from the ones the assessment read");
        }
        if (row.getProjectionVersionNo() != null) {
            ProjectionVersion pv = confirmedProjection(reference);
            if (pv == null) {
                moved.add("the projection version " + row.getProjectionVersionNo() + " it read is no longer the confirmed one");
            } else if (pv.getVersionNo() != row.getProjectionVersionNo()) {
                moved.add("the confirmed projection is now version " + pv.getVersionNo() + " (the assessment read version "
                        + row.getProjectionVersionNo() + ")");
            }
        }
        if (!moved.isEmpty()) {
            throw ApiException.conflict("ASSESSMENT_INPUTS_MOVED: version " + versionNo + " of " + reference
                    + " can no longer be confirmed — " + HumanText.list(moved) + ". Run the assessment again on the "
                    + "inputs of record");
        }
        return tx.execute(st -> confirmInTx(reference, versionNo, actor));
    }

    private FacilityAssessment confirmInTx(String reference, int versionNo, String actor) {
        FacilityAssessment row = repo.findByApplicationReferenceAndVersionNo(reference, versionNo)
                .orElseThrow(() -> ApiException.notFound("No assessment version " + versionNo + " for " + reference));
        if (!FacilityAssessment.DRAFT.equals(row.getStatus())) {
            throw ApiException.conflict("ASSESSMENT_NOT_DRAFT: version " + versionNo + " of " + reference + " is "
                    + row.getStatus() + (row.getConfirmedBy() == null ? "" : " (confirmed by " + row.getConfirmedBy() + ")")
                    + "; a version is confirmed once");
        }
        FacilityAssessment latest = repo.findFirstByApplicationReferenceOrderByVersionNoDesc(reference).orElse(row);
        if (latest.getVersionNo() != versionNo) {
            throw ApiException.conflict("ASSESSMENT_NOT_LATEST: version " + versionNo + " of " + reference
                    + " has been followed by version " + latest.getVersionNo() + "; only the latest run may become the "
                    + "assessment of record");
        }
        if (ActorIdentity.same(actor, row.getRunBy())) {
            throw ApiException.forbiddenAutonomy(("Confirmer '%s' ran assessment version %d of %s — the assessment of record "
                    + "is confirmed by a second person; maker must differ from checker").formatted(actor, versionNo, reference));
        }
        if (!row.isComplete()) {
            List<String> gaps = new ArrayList<>();
            for (Map<String, Object> f : AssessmentEngine.listOfMaps(row.getResult().get("facilities"))) {
                if (AssessmentEngine.INPUTS_MISSING.equals(f.get("status"))) {
                    gaps.add(f.get("facilityRef") + " (" + f.get("method") + ": " + HumanText.list(
                            f.get("missingInputs") instanceof List<?> l ? l : List.of()) + ")");
                }
            }
            throw ApiException.conflict("ASSESSMENT_INCOMPLETE: version " + versionNo + " of " + reference
                    + " has facilities with missing inputs — " + HumanText.list(gaps) + ". Run it again with them stated");
        }
        Integer prior = null;
        FacilityAssessment ofRecord = repo.findFirstByApplicationReferenceAndStatusOrderByVersionNoDesc(reference,
                FacilityAssessment.CONFIRMED).orElse(null);
        if (ofRecord != null) {
            prior = ofRecord.getVersionNo();
            ofRecord.setStatus(FacilityAssessment.SUPERSEDED);
            ofRecord.setSupersededByVersionNo(versionNo);
            repo.save(ofRecord);
        }
        row.setStatus(FacilityAssessment.CONFIRMED);
        row.setConfirmedBy(actor);
        row.setConfirmedAt(Instant.now());
        FacilityAssessment saved = repo.save(row);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("versionNo", versionNo);
        detail.put("maker", row.getRunBy());
        detail.put("checker", actor);
        detail.put("packCode", row.getPackCode());
        detail.put("packVersion", row.getPackVersion());
        detail.put("spreadVersionNo", row.getSpreadVersionNo());
        if (row.getProjectionVersionNo() != null) detail.put("projectionVersionNo", row.getProjectionVersionNo());
        detail.put("totalAssessed", row.getTotalAssessed());
        detail.put("currency", row.getCurrency());
        detail.put("resultSha256", row.getResultSha256());
        detail.put("protectedAction", ProtectedAction.ASSESSMENT_CONFIRM.key());
        if (prior != null) detail.put("supersededVersionNo", prior);
        audit.human(actor, "ASSESSMENT_CONFIRMED", "Application", reference,
                "Confirmed assessment v%d (run by %s under %s v%d) as the assessment of record%s; no figure changed"
                        .formatted(versionNo, row.getRunBy(), row.getPackCode(), row.getPackVersion(),
                                prior == null ? "" : ", superseding v" + prior),
                detail);
        return saved;
    }

    // =========================================================================================== reads

    /**
     * The method the ACTIVE pack selects per facility and why, the parameters each method reads, and the reasons a
     * run would be refused now — computes no figure and writes nothing. What the screen shows before the click.
     */
    public Map<String, Object> preview(String reference) {
        SpreadOfRecordDto sor = origination.spreadOfRecord(reference);
        List<String> refusals = new ArrayList<>();
        if (sor.simulatedCellCount() > 0) {
            refusals.add("SIMULATED_SPREAD: " + sor.simulatedCellCount() + " spread cell(s) carry the SIMULATED demo marker");
        } else if (!sor.spreadConfirmed() || sor.confirmedVersionNo() == null) {
            refusals.add("SPREAD_NOT_CONFIRMED: the spread is not confirmed by a second person");
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("currency", sor.currency());
        out.put("spreadConfirmed", sor.spreadConfirmed());
        out.put("spreadVersionNo", sor.confirmedVersionNo() != null ? sor.confirmedVersionNo() : sor.latestVersionNo());
        out.put("simulatedCellCount", sor.simulatedCellCount());
        ProjectionVersion pv = confirmedProjection(reference);
        out.put("confirmedProjectionVersionNo", pv == null ? null : pv.getVersionNo());
        RulePackView pack;
        try {
            pack = packs.active(sor.jurisdiction(), TYPE);
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.NOT_FOUND) throw e;
            refusals.add("ASSESSMENT_PACK_MISSING: " + sor.jurisdiction() + " has no active " + TYPE + " rule pack");
            out.put("pack", null);
            out.put("facilities", List.of());
            out.put("refusals", refusals);
            return out;
        }
        Map<String, Object> packView = new LinkedHashMap<>();
        packView.put("id", pack.id());
        packView.put("code", pack.code());
        packView.put("version", pack.version());
        packView.put("illustrative", Boolean.TRUE.equals(pack.payload().get("illustrative")));
        packView.put("currency", pack.payload().get("currency"));
        packView.put("policyRef", pack.payload().get("policyRef"));
        out.put("pack", packView);
        List<String> problems = AssessmentMethodSchema.problems(pack.payload());
        if (!problems.isEmpty()) refusals.add("ASSESSMENT_PACK_INVALID: " + String.join("; ", problems));
        List<AssessmentEngine.Facility> facilities = new ArrayList<>();
        for (SpreadOfRecordDto.FacilityDto f : sor.facilities()) {
            facilities.add(new AssessmentEngine.Facility(f.id(), f.reference(), f.facilityType(), canonical(f.facilityType()),
                    f.amount(), f.currency(), f.tenorMonths(), f.indicativeRate(), f.primary()));
        }
        String ccy = sor.currency() == null ? null : sor.currency().toUpperCase(Locale.ROOT);
        AssessmentEngine.Pack enginePack = new AssessmentEngine.Pack(pack.id(), pack.code(), pack.version(), pack.payload());
        AssessmentEngine.Context ctx = new AssessmentEngine.Context(reference, sor.segment(), sor.sector(), ccy,
                new AssessmentEngine.Spread(0, "", Map.of()), null, facilities, Map.of());
        List<AssessmentEngine.Selection> sel = problems.isEmpty() ? AssessmentEngine.select(enginePack, ctx) : List.of();
        Set<String> needing = new java.util.HashSet<>();
        for (AssessmentEngine.Selection s : AssessmentEngine.needingProjection(enginePack, sel)) needing.add(s.facility().reference());
        if (!needing.isEmpty() && pv == null) {
            refusals.add("PROJECTIONS_REQUIRED: " + HumanText.list(needing.stream().sorted().toList())
                    + " are assessed on a projection and the deal has no CONFIRMED projection");
        }
        List<String> mismatched = new ArrayList<>();
        for (AssessmentEngine.Facility f : facilities) {
            if (f.currency() != null && !f.currency().equalsIgnoreCase(ccy)) mismatched.add(f.reference() + " is in " + f.currency());
        }
        Object packCcy = pack.payload().get("currency");
        if (packCcy != null && !String.valueOf(packCcy).equalsIgnoreCase(ccy)) mismatched.add("the pack states " + packCcy);
        if (!mismatched.isEmpty()) refusals.add("ASSESSMENT_CURRENCY_MISMATCH: the deal is in " + ccy + "; " + HumanText.list(mismatched));
        List<Map<String, Object>> rows = new ArrayList<>();
        for (AssessmentEngine.Selection s : sel) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("facilityRef", s.facility().reference());
            m.put("facilityType", s.facility().facilityType());
            m.put("canonicalType", s.facility().canonicalType());
            m.put("requestedAmount", s.facility().amount());
            m.put("currency", s.facility().currency());
            m.put("tenorMonths", s.facility().tenorMonths());
            m.put("method", s.method());
            m.put("family", s.method() == null ? null : AssessmentMethodSchema.FAMILY.get(s.method()));
            m.put("ruleId", s.rule() == null ? null : s.rule().get("id"));
            m.put("rulePolicyRef", s.rule() == null ? null : s.rule().get("policyRef"));
            m.put("reason", s.reason());
            m.put("rulesNotMatched", s.considered());
            m.put("readsProjection", needing.contains(s.facility().reference()));
            m.put("parameters", s.method() == null ? List.of() : AssessmentEngine.PARAMS.getOrDefault(s.method(), List.of()));
            rows.add(m);
        }
        out.put("facilities", rows);
        out.put("refusals", refusals);
        out.put("basis", "Selection only, under the ACTIVE pack: no figure is computed and nothing is written");
        return out;
    }

    public List<FacilityAssessment> history(String reference) {
        return repo.findByApplicationReferenceOrderByVersionNoAsc(reference);
    }

    public FacilityAssessment version(String reference, int versionNo) {
        return repo.findByApplicationReferenceAndVersionNo(reference, versionNo)
                .orElseThrow(() -> ApiException.notFound("No assessment version " + versionNo + " for " + reference));
    }

    public FacilityAssessment ofRecord(String reference) {
        return repo.findFirstByApplicationReferenceAndStatusOrderByVersionNoDesc(reference, FacilityAssessment.CONFIRMED)
                .orElseThrow(() -> ApiException.notFound("No assessment of record for " + reference));
    }

    // =========================================================================================== helpers

    private static String json(ObjectMapper m, Object o) {
        try {
            return m.writeValueAsString(o);
        } catch (Exception e) {
            throw new IllegalStateException("Cannot serialise the assessment", e);
        }
    }

    static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
