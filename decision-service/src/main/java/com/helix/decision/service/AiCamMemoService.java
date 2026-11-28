package com.helix.decision.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.dto.AiCamDtos.FallbackRequest;
import com.helix.decision.dto.AiCamDtos.FigureSection;
import com.helix.decision.dto.AiCamDtos.FiguresPackageView;
import com.helix.decision.dto.AiCamDtos.MemoRequest;
import com.helix.decision.dto.AiCamDtos.MemoSection;
import com.helix.decision.dto.AiCamDtos.MemoView;
import com.helix.decision.dto.AiCamDtos.StatusView;
import com.helix.decision.entity.AiCamMemo;
import com.helix.decision.entity.ProposalCommentary;
import com.helix.decision.repo.AiCamMemoRepository;
import com.helix.decision.repo.ProposalCommentaryRepository;
import com.helix.decision.service.AiCamSectionMap.Plan;
import com.helix.decision.service.AiCamSectionMap.PlanRow;
import com.helix.decision.service.FiguresPackageService.FiguresPackage;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * Module step 4: AI CAM writes the credit memo's NARRATIVE around CPS's figures of record.
 *
 * <p>CPS assembles its figures package (verbatim, sourced, hashed), sends it to AI CAM as a structured
 * input, and tells the module which sections it must SKIP (figure sections CPS renders itself, and
 * sections CPS does not import). The narrative AI CAM returns is imported as advisory
 * {@link ProposalCommentary} drafts (source AICAM) with the module's own record of whether a model drafted
 * each one; a named person other than the requester (and other than the last editor) approves, edits or
 * rejects each; only approved, still-fresh narrative reaches a credit proposal. A deterministic number
 * check flags every narrative figure that is not in the package; it blocks nothing silently.</p>
 *
 * <p>No HTTP call is ever made while a DB transaction is open (SQLite, one pooled connection): module and
 * upstream calls come first, then one short {@link TransactionTemplate} write.</p>
 */
@Service
public class AiCamMemoService {

    public static final String SOURCE_AICAM = "AICAM";
    public static final String SOURCE_FALLBACK = "BUILT_IN_FALLBACK";
    private static final Pattern TABLE_SEP = Pattern.compile("^\\|?\\s*:?-{3,}.*");
    static final String TABLE_MARKER = "_[table withheld — CPS renders figures from its figures of record]_";

    private final AiCamClient module;
    private final FiguresPackageService figures;
    private final AiCamSectionMap sectionMap;
    private final AiCamMemoRepository memos;
    private final ProposalCommentaryRepository commentary;
    private final CommentaryService builtIn;
    private final AiGovernanceClient governance;
    private final AuditService audit;
    private final ObjectMapper json;
    private final TransactionTemplate tx;
    private final String defaultTemplateKey;
    /** Who is a person, for the edit / review gates (outside their transactions). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private PersonGate personGate;
    private final Map<String, String> segmentMap;
    private final Map<String, String> productMap;

    public AiCamMemoService(AiCamClient module, FiguresPackageService figures, AiCamSectionMap sectionMap,
                            AiCamMemoRepository memos, ProposalCommentaryRepository commentary,
                            CommentaryService builtIn, AiGovernanceClient governance, AuditService audit,
                            ObjectMapper json, PlatformTransactionManager txm, AiCamProperties props,
                            @Value("${helix.aicam.template-key:ca-full-review}") String defaultTemplateKey) {
        this.module = module;
        this.figures = figures;
        this.sectionMap = sectionMap;
        this.memos = memos;
        this.commentary = commentary;
        this.builtIn = builtIn;
        this.governance = governance;
        this.audit = audit;
        this.json = json;
        this.tx = new TransactionTemplate(txm);
        this.defaultTemplateKey = defaultTemplateKey;
        this.segmentMap = props.getSegmentMap();
        this.productMap = props.getProductMap();
    }

    // ------------------------------------------------------------------ status / package

    public StatusView status() {
        boolean up = module.available();
        return new StatusView("ai-cam", up, up ? "AICAM" : "BUILT_IN_FALLBACK", defaultTemplateKey, module.baseUrl(),
                up ? "AI CAM is the narrative path for the credit memo. CPS's figures of record go in as input; "
                        + "figure sections are rendered by CPS."
                        : "AI CAM is not reachable. The built-in drafter is the offline fallback: it composes each "
                        + "narrative slot deterministically from CPS's figures, no model is called, and a named "
                        + "person still approves it.");
    }

    public FiguresPackageView figuresPackage(String ref) {
        FiguresPackage p = figures.assemble(ref);
        return new FiguresPackageView(ref, p.packageSha256(), p.figuresSha256(), p.bodyNode(), p.text(),
                p.textSha256(), p.figureSections());
    }

    public NarrativeFigureCheck.FigureCheckResult figureCheck(String ref, String text) {
        if (ref == null || ref.isBlank()) throw ApiException.badRequest("applicationReference is required");
        FiguresPackage p = figures.assemble(ref);
        return NarrativeFigureCheck.check(text, p.bodyNode(), p.text(), p.packageSha256());
    }

    // ------------------------------------------------------------------ request

    @SuppressWarnings("unchecked")
    public MemoView request(String ref, MemoRequest req, String actorHeader) {
        String actor = requireActor(actorHeader, "an AI CAM memo is requested by a named person");
        if (memos.existsByApplicationReferenceAndStatus(ref, "DRAFTING")) {
            throw ApiException.conflict("An AI CAM memo is already drafting for " + ref + "; refresh or cancel it first");
        }
        FiguresPackage pkg = figures.assemble(ref);
        governance.enforce(AiCapability.COMMENTARY, String.valueOf(pkg.body().get("jurisdiction")));
        String key = req == null || req.templateKey() == null || req.templateKey().isBlank()
                ? defaultTemplateKey : req.templateKey().strip();
        Map<String, Object> tmpl = module.resolveTemplate(key, actor);
        Plan plan = sectionMap.plan(tmpl);
        List<String> warnings = new ArrayList<>(plan.warnings());

        Map<String, Object> caseBody = new LinkedHashMap<>();
        caseBody.put("borrower_name", pkg.body().get("counterpartyName"));
        String seg = segmentMap.getOrDefault(String.valueOf(pkg.body().get("segment")), "");
        caseBody.put("segment", seg);
        caseBody.put("relationship", "");
        caseBody.put("review_type", "");
        caseBody.put("industry_code", "");
        List<String> products = new ArrayList<>();
        if (!seg.isBlank()) {
            for (Map<String, Object> f : (List<Map<String, Object>>) ((Map<String, Object>) pkg.body().get("tables")).get("facilities")) {
                Object t = ((Map<String, Object>) f.get("cells")).get("facilityType");
                String ft = t instanceof JsonNode n ? n.asText() : String.valueOf(t);
                String p = productMap.get(ft);
                if (p == null) warnings.add("facility type " + ft + " has no AI CAM product mapping; omitted");
                else if (!products.contains(p)) products.add(p);
            }
        }
        caseBody.put("products", products);
        Map<String, Object> mcase = module.createCase(caseBody, actor);
        String caseId = String.valueOf(mcase.get("id"));

        List<Map<String, Object>> skip = new ArrayList<>();
        Set<String> skipCodes = new TreeSet<>();
        for (PlanRow r : plan.rows()) {
            if (r.skip()) {
                skip.add(Map.of("section_code", r.code(), "reason", r.reason() == null ? "not drafted for CPS" : r.reason()));
                skipCodes.add(r.code());
            }
        }
        Map<String, Object> cpsInput = new LinkedHashMap<>();
        cpsInput.put("source", "CPS decision-service");
        cpsInput.put("reference", ref);
        cpsInput.put("package_sha256", pkg.packageSha256());
        cpsInput.put("text", pkg.text());
        cpsInput.put("text_sha256", pkg.textSha256());
        cpsInput.put("package", json.convertValue(pkg.bodyNode(), Map.class));
        cpsInput.put("skip", skip);
        Map<String, Object> runBody = new LinkedHashMap<>();
        runBody.put("case_id", caseId);
        runBody.put("template_key", key);
        runBody.put("proceed_with_gaps", true);
        runBody.put("preference_override", Map.of("tonality", "crisp", "structure_bias", "paragraphs",
                "table_usage", "avoid", "length", "standard"));
        runBody.put("cps_input", cpsInput);
        Map<String, Object> run = module.startRun(runBody, actor);
        String runId = String.valueOf(run.get("id"));

        // Mandatory acknowledgement: a module build without structured input would silently ignore it.
        Map<String, Object> ack = run.get("cps_input") instanceof Map<?, ?> a ? (Map<String, Object>) a : null;
        Set<String> ackSkipped = ack == null || !(ack.get("skipped") instanceof List<?> l) ? Set.of()
                : new TreeSet<>(l.stream().map(String::valueOf).toList());
        if (ack == null || !pkg.packageSha256().equals(ack.get("package_sha256"))
                || !pkg.textSha256().equals(ack.get("text_sha256")) || !skipCodes.equals(ackSkipped)) {
            boolean cancelled = module.cancelRun(runId, actor);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("moduleRunId", runId);
            d.put("moduleCaseId", caseId);
            d.put("expectedPackageSha256", pkg.packageSha256());
            d.put("receivedPackageSha256", ack == null ? null : ack.get("package_sha256"));
            d.put("expectedSkipped", List.copyOf(skipCodes));
            d.put("receivedSkipped", List.copyOf(ackSkipped));
            d.put("moduleRunCancelled", cancelled);
            tx.executeWithoutResult(st -> audit.engine("AICAM_INPUT_NOT_ACKNOWLEDGED", "Application", ref,
                    "AI CAM did not acknowledge CPS's figures package; run " + runId + " cancelled, nothing drafted", d));
            throw new ApiException(HttpStatus.BAD_GATEWAY, "AI CAM did not acknowledge CPS's figures package "
                    + "(its build predates structured input); nothing was drafted. " + AiCamClient.FALLBACK_HINT);
        }

        String planJson = writeJson(Map.of("rows", plan.rows(), "planSource", plan.planSource(),
                "masterRecordIds", plan.masterRecordIds()));
        String sectionsJson = writeJson(pkg.figureSections());
        AiCamMemo saved = tx.execute(st -> {
            if (memos.existsByApplicationReferenceAndStatus(ref, "DRAFTING")) {
                return null;
            }
            AiCamMemo m = new AiCamMemo();
            m.setApplicationReference(ref);
            m.setStatus("DRAFTING");
            m.setRequestedBy(actor);
            m.setTemplateKey(key);
            m.setModuleCaseId(caseId);
            m.setModuleRunId(runId);
            m.setPackageJson(figures.write(pkg.bodyNode()));
            m.setPackageSha256(pkg.packageSha256());
            m.setFiguresSha256(pkg.figuresSha256());
            m.setPackageText(pkg.text());
            m.setPackageTextSha256(pkg.textSha256());
            m.setFigureSections(sectionsJson);
            m.setSectionPlan(planJson);
            m.setWarnings(warnings);
            AiCamMemo s = memos.save(m);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", s.getId());
            d.put("moduleCaseId", caseId);
            d.put("moduleRunId", runId);
            d.put("templateKey", key);
            d.put("packageSha256", pkg.packageSha256());
            d.put("figuresSha256", pkg.figuresSha256());
            d.put("packageTextSha256", pkg.textSha256());
            d.put("skippedAtModule", List.copyOf(skipCodes));
            d.put("planSource", plan.planSource());
            d.put("documentsSupplied", 0);
            audit.human(actor, "AICAM_MEMO_REQUESTED", "Application", ref,
                    "Asked AI CAM to draft the memo narrative around CPS figures package "
                            + pkg.packageSha256().substring(0, 12) + " (run " + runId + "); CPS supplies no "
                            + "documents, the figures package is the input", d);
            return s;
        });
        if (saved == null) {
            module.cancelRun(runId, actor);
            throw ApiException.conflict("An AI CAM memo is already drafting for " + ref);
        }
        return view(saved, true, null, null, null);
    }

    // ------------------------------------------------------------------ poll / import

    public List<MemoView> list(String ref) {
        List<AiCamMemo> rows = tx.execute(st -> memos.findByApplicationReferenceOrderByIdDesc(ref));
        List<MemoView> out = new ArrayList<>();
        for (AiCamMemo m : rows) out.add(view(m, false, null, null, null));
        return out;
    }

    public MemoView get(String ref, Long id) {
        AiCamMemo m = load(ref, id);
        String pollError = null;
        if ("DRAFTING".equals(m.getStatus())) {
            try {
                m = poll(m);
            } catch (ApiException e) {
                pollError = e.getMessage();
            }
        }
        Boolean current = null;
        String currencyError = null;
        try {
            current = figures.assemble(ref).figuresSha256().equals(m.getFiguresSha256());
        } catch (Exception e) {
            currencyError = UpstreamErrors.reason(e);
        }
        return view(m, true, current, currencyError, pollError);
    }

    public MemoView refresh(String ref, Long id, String actorHeader) {
        requireActor(actorHeader, "a refresh is requested by a named person");
        AiCamMemo m = load(ref, id);
        if ("DRAFTING".equals(m.getStatus())) m = poll(m);
        return view(m, true, null, null, null);
    }

    @SuppressWarnings("unchecked")
    AiCamMemo poll(AiCamMemo memo) {
        Map<String, Object> run = module.run(memo.getModuleRunId(), memo.getRequestedBy());
        String status = String.valueOf(run.get("status"));
        if (Set.of("queued", "running", "pending").contains(status)) return memo;
        Object camId = run.get("cam_id");
        if (Set.of("failed", "cancelled").contains(status) || camId == null) {
            AiCamMemo r = tx.execute(st -> {
                AiCamMemo m = memos.findById(memo.getId()).orElseThrow();
                if (!"DRAFTING".equals(m.getStatus())) return m;
                m.setStatus("FAILED");
                m.setModuleRunStatus(status);
                m.setError("AI CAM run " + status + (run.get("error") == null ? "" : ": " + run.get("error")));
                AiCamMemo s = memos.save(m);
                audit.engine("AICAM_MEMO_FAILED", "Application", m.getApplicationReference(),
                        "AI CAM run " + m.getModuleRunId() + " ended " + status + "; nothing imported",
                        Map.of("memoId", m.getId(), "moduleRunId", m.getModuleRunId(), "moduleRunStatus", status));
                return s;
            });
            return r;
        }
        Map<String, Object> cam = module.cam(String.valueOf(camId), memo.getRequestedBy());
        Map<String, Map<String, Object>> runSecs = new HashMap<>();
        if (run.get("sections") instanceof List<?> l) {
            for (Object o : l) if (o instanceof Map<?, ?> s) runSecs.put(String.valueOf(s.get("section_code")), (Map<String, Object>) s);
        }
        Map<String, Map<String, Object>> camSecs = new HashMap<>();
        String gaps = null;
        if (cam.get("sections") instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> s) {
                    String code = String.valueOf(s.get("section_code"));
                    camSecs.put(code, (Map<String, Object>) s);
                    if ("_gaps".equals(code)) gaps = s.get("content") == null ? null : String.valueOf(s.get("content"));
                }
            }
        }
        List<PlanRow> plan = planRows(memo);
        JsonNode pkgNode = readTree(memo.getPackageJson());
        List<String> warnings = new ArrayList<>(memo.getWarnings() == null ? List.of() : memo.getWarnings());
        List<ProposalCommentary> rows = new ArrayList<>();
        int rendered = 0;
        int notImported = 0;
        for (PlanRow p : plan) {
            Map<String, Object> rs = runSecs.getOrDefault(p.code(), Map.of());
            String mStatus = String.valueOf(rs.getOrDefault("status", "absent"));
            if ("CPS_FIGURES".equals(p.treatment())) {
                rendered++;
                if (!"skipped".equals(mStatus)) warnings.add("AI CAM drafted " + p.code() + " although CPS renders it; its text was ignored");
                continue;
            }
            if (!"NARRATIVE".equals(p.treatment())) {
                notImported++;
                continue;
            }
            Map<String, Object> cs = camSecs.get(p.code());
            String content = cs == null || cs.get("content") == null ? "" : String.valueOf(cs.get("content"));
            if (!"complete".equals(mStatus) || content.isBlank()) {
                warnings.add("AI CAM narrative " + p.code() + " not imported (module status " + mStatus + ")");
                continue;
            }
            String headSource = cs.get("head_source") == null ? null : String.valueOf(cs.get("head_source"));
            if (headSource != null && !Set.of("generated", "regeneration").contains(headSource)) {
                warnings.add("AI CAM section " + p.code() + " was edited inside AI CAM by " + cs.get("head_by")
                        + " (head " + headSource + "); not imported as AI CAM narrative");
                continue;
            }
            Map<String, Object> cpsRec = rs.get("cps") instanceof Map<?, ?> c ? (Map<String, Object>) c : null;
            boolean llm;
            if (cpsRec != null) {
                llm = !Boolean.TRUE.equals(cpsRec.get("drafted_offline"));
            } else {
                llm = true;
                warnings.add("model use not recorded by AI CAM for " + p.code() + " — treated as model-drafted");
            }
            int[] withheld = {0};
            String narrative = withholdTables(content, withheld);
            NarrativeFigureCheck.FigureCheckResult fc = NarrativeFigureCheck.check(narrative, pkgNode,
                    memo.getPackageText(), memo.getPackageSha256());
            ProposalCommentary c = new ProposalCommentary();
            c.setApplicationReference(memo.getApplicationReference());
            c.setSection(p.code().length() > 40 ? p.code().substring(0, 40) : p.code());
            c.setNarrative(narrative);
            c.setBulletPoints(List.of());
            Map<String, Object> src = new LinkedHashMap<>();
            src.put("module", "ai-cam");
            src.put("moduleRunId", memo.getModuleRunId());
            src.put("moduleCamId", String.valueOf(camId));
            src.put("moduleCamSectionId", cs.get("id"));
            src.put("modulePart", p.part());
            src.put("moduleHeadSource", headSource);
            src.put("moduleHeadBy", cs.get("head_by"));
            src.put("moduleCitationSummary", rs.get("citation_summary"));
            src.put("moduleUntraceableCount", rs.get("untraceable") instanceof List<?> ul ? ul.size() : 0);
            src.put("moduleRecord", cpsRec == null ? "MISSING" : cpsRec);
            src.put("cpsSlot", p.cpsSlot());
            c.setSources(src);
            c.setConfidence(0.0);
            c.setAdvisory(true);
            c.setLlmDrafted(llm);
            c.setStatus("DRAFT");
            c.setDraftedBy(memo.getRequestedBy());
            c.setSource(SOURCE_AICAM);
            c.setMemoId(memo.getId());
            c.setModuleSectionName(p.name());
            c.setModuleSectionOrder(p.order());
            c.setModuleContentSha256(FiguresPackageService.sha256(content));
            c.setTablesWithheld(withheld[0]);
            c.setPackageSha256(memo.getPackageSha256());
            c.setFiguresSha256(memo.getFiguresSha256());
            c.setFigureCheck(fc.asMap());
            c.setFlaggedCount(fc.flagged().size());
            rows.add(c);
        }
        final String gapsF = gaps;
        final int renderedF = rendered;
        final int notImportedF = notImported;
        final String modelIdentity = run.get("model_identity") == null ? null : String.valueOf(run.get("model_identity"));
        return tx.execute(st -> {
            AiCamMemo m = memos.findById(memo.getId()).orElseThrow();
            if (!"DRAFTING".equals(m.getStatus())) return m;  // double-import guard
            List<Long> ids = new ArrayList<>();
            for (ProposalCommentary c : rows) ids.add(commentary.save(c).getId());
            boolean modelCalled = rows.stream().anyMatch(ProposalCommentary::isLlmDrafted);
            int flagged = rows.stream().mapToInt(r -> r.getFlaggedCount() == null ? 0 : r.getFlaggedCount()).sum();
            for (AiCamMemo older : memos.findByApplicationReferenceOrderByIdDesc(m.getApplicationReference())) {
                if (!older.getId().equals(m.getId()) && "READY".equals(older.getStatus())) {
                    older.setStatus("SUPERSEDED");
                    memos.save(older);
                }
            }
            m.setStatus("READY");
            m.setReadyAt(Instant.now());
            m.setModuleCamId(String.valueOf(camId));
            m.setModuleRunStatus(status);
            m.setModuleModelIdentity(modelIdentity == null ? null
                    : modelIdentity.length() > 120 ? modelIdentity.substring(0, 120) : modelIdentity);
            m.setModelCalled(modelCalled);
            m.setImportedCount(rows.size());
            m.setRenderedByCpsCount(renderedF);
            m.setNotImportedCount(notImportedF);
            m.setFlaggedTotal(flagged);
            m.setModuleGaps(gapsF);
            m.setWarnings(warnings);
            AiCamMemo s = memos.save(m);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", m.getId());
            d.put("moduleRunId", m.getModuleRunId());
            d.put("moduleCamId", m.getModuleCamId());
            d.put("moduleRunStatus", status);
            d.put("packageSha256", m.getPackageSha256());
            d.put("imported", rows.size());
            d.put("renderedByCps", renderedF);
            d.put("notImported", notImportedF);
            d.put("narrativeIds", ids);
            d.put("flaggedTotal", flagged);
            d.put("advisory", true);
            if (modelCalled && modelIdentity != null) d.put("moduleModelIdentity", modelIdentity);
            audit.advisory(modelCalled, AiCapability.COMMENTARY.key(), "AICAM_MEMO_DRAFTED", "Application",
                    m.getApplicationReference(),
                    "AI CAM drafted %d narrative section(s) around CPS figures package %s; %d figure section(s) rendered by CPS; advisory until a named person other than %s approves each"
                            .formatted(rows.size(), m.getPackageSha256().substring(0, 12), renderedF, m.getRequestedBy()),
                    d);
            return s;
        });
    }

    static String withholdTables(String content, int[] count) {
        String[] lines = content.split("\n", -1);
        StringBuilder out = new StringBuilder();
        int i = 0;
        while (i < lines.length) {
            String t = lines[i].strip();
            if (t.startsWith("|") && i + 1 < lines.length && TABLE_SEP.matcher(lines[i + 1].strip()).matches()) {
                int j = i;
                while (j < lines.length && lines[j].strip().startsWith("|")) j++;
                out.append(TABLE_MARKER).append('\n');
                count[0]++;
                i = j;
                continue;
            }
            if (t.startsWith("|") && t.endsWith("|") && t.length() > 1) {
                // a stray table-looking line without a separator is withheld too
                out.append(TABLE_MARKER).append('\n');
                count[0]++;
                i++;
                continue;
            }
            out.append(lines[i]).append('\n');
            i++;
        }
        String s = out.toString();
        return s.endsWith("\n") ? s.substring(0, s.length() - 1) : s;
    }

    // ------------------------------------------------------------------ gates

    public ProposalCommentary editNarrative(Long id, String narrative, String actorHeader) {
        String actor = requireActor(actorHeader, "an AI CAM narrative is edited by a named person");
        if (personGate != null) personGate.requirePerson(actor, "editing an AI CAM narrative");
        if (narrative == null || narrative.isBlank()) throw ApiException.badRequest("narrative required");
        return tx.execute(st -> {
            ProposalCommentary c = loadNarrative(id);
            if (!SOURCE_AICAM.equals(c.getSource())) {
                throw ApiException.conflict("not an AI CAM narrative; fallback drafts are edited at /api/commentary");
            }
            checkGate(c, actor, false);
            AiCamMemo memo = memos.findById(c.getMemoId()).orElseThrow(() -> ApiException.notFound("memo"));
            Integer before = c.getFlaggedCount();
            c.setNarrative(narrative);
            NarrativeFigureCheck.FigureCheckResult fc = NarrativeFigureCheck.check(narrative,
                    readTree(memo.getPackageJson()), memo.getPackageText(), memo.getPackageSha256());
            c.setFigureCheck(fc.asMap());
            c.setFlaggedCount(fc.flagged().size());
            c.setEditedBy(actor);
            c.setEditedAt(Instant.now());
            ProposalCommentary s = commentary.save(c);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", c.getMemoId());
            d.put("applicationReference", c.getApplicationReference());
            d.put("section", c.getSection());
            d.put("packageSha256", c.getPackageSha256());
            d.put("flaggedBefore", before);
            d.put("flaggedAfter", fc.flagged().size());
            d.put("flagged", fc.flaggedTokens());
            audit.human(actor, "AICAM_NARRATIVE_EDITED", "ProposalCommentary", String.valueOf(id),
                    "Edited AI CAM narrative '" + c.getModuleSectionName() + "'", d);
            return s;
        });
    }

    public ProposalCommentary reviewNarrative(Long id, Boolean approve, String note, String actorHeader) {
        String actor = requireActor(actorHeader, "an AI CAM narrative is reviewed by a named person");
        // Approving or rejecting AI-drafted narrative is a PERSON's act (it is stamped audit.human): the principal
        // kind decides, so a system / service / AI identity with a name cannot approve the module's own draft.
        if (personGate != null) personGate.requirePerson(actor, "reviewing an AI CAM narrative");
        if (approve == null) throw ApiException.badRequest("approve (true|false) is required");
        if (!approve && (note == null || note.isBlank())) throw ApiException.badRequest("a rejection needs a note");
        ProposalCommentary pre = tx.execute(st -> loadNarrative(id));
        checkGate(pre, actor, true);
        if (SOURCE_AICAM.equals(pre.getSource()) && approve) {
            String cur = figures.assemble(pre.getApplicationReference()).figuresSha256();
            if (!cur.equals(pre.getFiguresSha256())) {
                throw ApiException.conflict("the figures of record changed after AI CAM drafted this (package "
                        + short12(pre.getFiguresSha256()) + " → " + short12(cur) + "); request a new memo");
            }
        }
        return tx.execute(st -> {
            ProposalCommentary c = loadNarrative(id);
            checkGate(c, actor, true);
            c.setStatus(approve ? "CONFIRMED" : "REJECTED");
            c.setReviewedBy(actor);
            c.setReviewedAt(Instant.now());
            c.setReviewNote(note);
            ProposalCommentary s = commentary.save(c);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", c.getMemoId());
            d.put("applicationReference", c.getApplicationReference());
            d.put("section", c.getSection());
            d.put("source", c.getSource());
            d.put("packageSha256", c.getPackageSha256());
            d.put("flaggedCount", c.getFlaggedCount() == null ? 0 : c.getFlaggedCount());
            Object fl = c.getFigureCheck() == null ? List.of() : c.getFigureCheck().get("flagged");
            List<Object> tokens = new ArrayList<>();
            if (fl instanceof List<?> l) for (Object o : l) if (o instanceof Map<?, ?> m) tokens.add(m.get("token"));
            d.put("flagged", tokens);
            d.put("modelCalled", c.isLlmDrafted());
            String ev = SOURCE_AICAM.equals(c.getSource())
                    ? (approve ? "AICAM_NARRATIVE_APPROVED" : "AICAM_NARRATIVE_REJECTED")
                    : (approve ? "COMMENTARY_CONFIRMED" : "COMMENTARY_REJECTED");
            audit.human(actor, ev, "ProposalCommentary", String.valueOf(id),
                    (approve ? "Approved " : "Rejected ") + (SOURCE_AICAM.equals(c.getSource()) ? "AI CAM narrative '"
                            + c.getModuleSectionName() + "'" : "built-in fallback '" + c.getSection() + "' commentary"), d);
            return s;
        });
    }

    private ProposalCommentary loadNarrative(Long id) {
        ProposalCommentary c = commentary.findById(id).orElseThrow(() -> ApiException.notFound("No narrative " + id));
        if (!SOURCE_AICAM.equals(c.getSource()) && !SOURCE_FALLBACK.equals(c.getSource())) {
            throw ApiException.conflict("not an AI CAM narrative or built-in fallback draft; use /api/commentary");
        }
        if (!"DRAFT".equals(c.getStatus())) throw ApiException.conflict("Narrative is " + c.getStatus());
        return c;
    }

    private static void checkGate(ProposalCommentary c, String actor, boolean review) {
        if (actor.equalsIgnoreCase(c.getDraftedBy())) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' requested this "
                    + (SOURCE_AICAM.equals(c.getSource()) ? "AI CAM draft" : "fallback draft")
                    + "; a different person edits, approves or rejects it");
        }
        if (review && c.getEditedBy() != null && actor.equalsIgnoreCase(c.getEditedBy())) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' last edited this narrative; a different person "
                    + "approves or rejects it — the maker of the final text cannot check it");
        }
    }

    // ------------------------------------------------------------------ cancel

    public MemoView cancel(String ref, Long id, String actorHeader) {
        String actor = requireActor(actorHeader, "a cancel is requested by a named person");
        AiCamMemo m = load(ref, id);
        if (!"DRAFTING".equals(m.getStatus())) throw ApiException.conflict("Memo is " + m.getStatus() + "; only a DRAFTING memo can be cancelled");
        if (!actor.equalsIgnoreCase(m.getRequestedBy())) {
            throw ApiException.forbiddenAutonomy("only the requester (" + m.getRequestedBy() + ") cancels this memo run");
        }
        boolean cancelled = module.cancelRun(m.getModuleRunId(), actor);
        AiCamMemo s = tx.execute(st -> {
            AiCamMemo x = memos.findById(id).orElseThrow();
            if (!"DRAFTING".equals(x.getStatus())) return x;
            x.setStatus("CANCELLED");
            x.setClosedBy(actor);
            x.setClosedAt(Instant.now());
            AiCamMemo y = memos.save(x);
            audit.human(actor, "AICAM_MEMO_CANCELLED", "Application", ref, "Cancelled AI CAM memo #" + id,
                    Map.of("memoId", id, "moduleRunId", x.getModuleRunId(), "moduleCancelled", cancelled));
            return y;
        });
        return view(s, true, null, null, null);
    }

    // ------------------------------------------------------------------ fallback

    public List<ProposalCommentary> fallbackDrafts(String ref, FallbackRequest req, String actorHeader) {
        String actor = requireActor(actorHeader, "a fallback draft is requested by a named person");
        Map<String, String> allowed = new LinkedHashMap<>();
        Map<String, List<String>> coveredBy = new LinkedHashMap<>();
        if (!module.available()) {
            for (String s : AiCamSectionMap.SLOTS.stream().sorted().toList()) allowed.put(s, "MODULE_UNREACHABLE");
        } else {
            List<AiCamMemo> all = tx.execute(st -> memos.findByApplicationReferenceOrderByIdDesc(ref));
            AiCamMemo latest = all.stream().filter(m -> !"CANCELLED".equals(m.getStatus())).findFirst().orElse(null);
            if (latest == null) {
                throw ApiException.conflict("AI CAM is reachable and is the primary path; draft the memo with AI CAM first");
            }
            if ("FAILED".equals(latest.getStatus())) {
                for (String s : AiCamSectionMap.SLOTS.stream().sorted().toList()) allowed.put(s, "MODULE_FAILED");
            } else if ("READY".equals(latest.getStatus())) {
                List<ProposalCommentary> rows = tx.execute(st -> commentary.findByMemoIdOrderByModuleSectionOrderAsc(latest.getId()));
                for (ProposalCommentary r : rows) {
                    Object slot = r.getSources() == null ? null : r.getSources().get("cpsSlot");
                    if (slot != null && !"REJECTED".equals(r.getStatus())) {
                        coveredBy.computeIfAbsent(String.valueOf(slot), k -> new ArrayList<>()).add(r.getSection());
                    }
                }
                for (String s : AiCamSectionMap.SLOTS.stream().sorted().toList()) {
                    if (!coveredBy.containsKey(s)) allowed.put(s, "SECTION_UNMAPPED");
                }
            } else {
                throw ApiException.conflict("AI CAM memo #" + latest.getId() + " is " + latest.getStatus()
                        + "; wait for it, or cancel it, before using the fallback");
            }
        }
        List<String> wanted = req == null || req.sections() == null || req.sections().isEmpty()
                ? new ArrayList<>(allowed.keySet()) : req.sections().stream().map(String::toLowerCase).toList();
        for (String w : wanted) {
            if (!AiCamSectionMap.SLOTS.contains(w)) throw ApiException.badRequest("unknown slot " + w);
            if (!allowed.containsKey(w)) {
                throw ApiException.conflict("slot " + w + " is covered by AI CAM narrative "
                        + coveredBy.getOrDefault(w, List.of()) + "; the built-in drafter is only the fallback");
            }
        }
        if (wanted.isEmpty()) throw ApiException.conflict("every narrative slot is covered by AI CAM; no fallback needed");
        List<ProposalCommentary> out = new ArrayList<>();
        for (String w : wanted) {
            out.add(builtIn.draftFallback(ref, w, req == null ? null : req.hint(), actor, allowed.get(w)));
        }
        return out;
    }

    // ------------------------------------------------------------------ weave (for the credit proposal)

    public record Withheld(ProposalCommentary row, String draftedFiguresSha, String currentFiguresSha, String error) {
    }

    public record AiCamWeave(List<ProposalCommentary> woven, List<Withheld> withheld, Set<String> coveredSlots,
                             String currentFiguresSha, String freshnessError, boolean anyMemo) {
        public static AiCamWeave empty() {
            return new AiCamWeave(List.of(), List.of(), Set.of(), null, null, false);
        }

        public boolean active() {
            return !woven.isEmpty() || !withheld.isEmpty();
        }
    }

    /**
     * Computes which human-approved AI CAM narrative may reach a proposal. Called OUTSIDE any transaction
     * (it may make upstream reads); returns an empty weave with no HTTP when there is no approved AI CAM row.
     */
    public AiCamWeave weave(String ref) {
        record Rows(List<ProposalCommentary> rows, boolean anyMemo) { }
        Rows r = tx.execute(st -> {
            List<AiCamMemo> ms = memos.findByApplicationReferenceOrderByIdDesc(ref);
            AiCamMemo latest = ms.stream().filter(m -> Set.of("READY").contains(m.getStatus())).findFirst().orElse(null);
            if (latest == null) return new Rows(List.of(), !ms.isEmpty());
            List<ProposalCommentary> confirmed = new ArrayList<>();
            for (ProposalCommentary c : commentary.findByMemoIdOrderByModuleSectionOrderAsc(latest.getId())) {
                if ("CONFIRMED".equals(c.getStatus())) confirmed.add(c);
            }
            return new Rows(confirmed, true);
        });
        if (r.rows().isEmpty()) return new AiCamWeave(List.of(), List.of(), Set.of(), null, null, r.anyMemo());
        String cur = null;
        String err = null;
        try {
            cur = figures.assemble(ref).figuresSha256();
        } catch (Exception e) {
            err = UpstreamErrors.reason(e);
        }
        List<ProposalCommentary> woven = new ArrayList<>();
        List<Withheld> withheld = new ArrayList<>();
        Set<String> slots = new LinkedHashSet<>();
        for (ProposalCommentary c : r.rows()) {
            if (cur != null && cur.equals(c.getFiguresSha256())) {
                woven.add(c);
                Object slot = c.getSources() == null ? null : c.getSources().get("cpsSlot");
                if (slot != null) slots.add(String.valueOf(slot));
            } else {
                withheld.add(new Withheld(c, c.getFiguresSha256(), cur, err));
            }
        }
        woven.sort(Comparator.comparing(c -> c.getModuleSectionOrder() == null ? 0 : c.getModuleSectionOrder()));
        return new AiCamWeave(woven, withheld, slots, cur, err, true);
    }

    // ------------------------------------------------------------------ views

    private MemoView view(AiCamMemo m, boolean withSections, Boolean current, String currencyError, String pollError) {
        List<MemoSection> sections = null;
        if (withSections) {
            sections = new ArrayList<>();
            List<FigureSection> figs = readJson(m.getFigureSections(), new TypeReference<List<FigureSection>>() { });
            Map<String, FigureSection> byKey = new LinkedHashMap<>();
            for (FigureSection f : figs) byKey.put(f.key(), f);
            Map<String, ProposalCommentary> rowsByCode = new HashMap<>();
            if (m.getId() != null) {
                List<ProposalCommentary> rows = tx.execute(st -> commentary.findByMemoIdOrderByModuleSectionOrderAsc(m.getId()));
                for (ProposalCommentary c : rows) rowsByCode.put(c.getSection(), c);
            }
            for (PlanRow p : planRows(m)) {
                ProposalCommentary c = rowsByCode.get(p.code());
                String chip = switch (p.treatment()) {
                    case "CPS_FIGURES" -> "CPS_FIGURES";
                    case "NARRATIVE" -> "AICAM_NARRATIVE";
                    default -> "NOT_IMPORTED";
                };
                sections.add(new MemoSection(p.code(), p.name(), p.part(), p.order(), p.treatment(), chip,
                        null, p.skip() ? p.reason() : null, c == null ? null : c.getId(),
                        c == null ? null : c.getStatus(), c == null ? null : c.isLlmDrafted(),
                        c == null ? null : c.getFlaggedCount(),
                        p.cpsFigureSection() == null ? null : byKey.get(p.cpsFigureSection()),
                        "NOT_IMPORTED".equals(p.treatment()) ? p.reason() : null));
            }
            for (FigureSection f : figs) {
                if (f.replacesModuleSection() == null) {
                    sections.add(new MemoSection(f.key(), f.title(), f.part(), f.order(), "CPS_FIGURES", "CPS_FIGURES",
                            null, null, null, null, null, null, f, null));
                }
            }
        }
        String statement = switch (m.getStatus()) {
            case "READY", "SUPERSEDED" -> "AI CAM drafted " + nz(m.getImportedCount()) + " narrative section(s) "
                    + (m.isModelCalled() ? "drafted by a model" : "with its offline composer — no model was called")
                    + " around CPS figures package " + short12(m.getPackageSha256()) + "; "
                    + nz(m.getRenderedByCpsCount()) + " figure section(s) and 4 CPS-only sections are CPS's own "
                    + "deterministic render. Each narrative section is advisory until a named person other than "
                    + m.getRequestedBy() + " approves it.";
            case "DRAFTING" -> "AI CAM is drafting the narrative around CPS figures package "
                    + short12(m.getPackageSha256()) + ". Nothing is imported until the run completes.";
            case "FAILED" -> "The AI CAM run failed; nothing was imported. The built-in drafter is available as the fallback.";
            default -> "This memo was " + m.getStatus().toLowerCase() + "; nothing from it reaches a proposal.";
        };
        return new MemoView(m.getId(), m.getApplicationReference(), m.getStatus(), m.getRequestedBy(),
                m.getRequestedAt(), m.getReadyAt(), m.getTemplateKey(), m.getModuleCaseId(), m.getModuleRunId(),
                m.getModuleCamId(), m.getModuleRunStatus(), m.getModuleModelIdentity(), m.isModelCalled(),
                m.isAdvisory(), m.getPackageSha256(), m.getFiguresSha256(), m.getPackageTextSha256(),
                m.getImportedCount(), m.getRenderedByCpsCount(), m.getNotImportedCount(), m.getFlaggedTotal(),
                m.getModuleGaps(), m.getWarnings(), m.getError(), m.getClosedBy(), m.getClosedAt(), sections,
                statement, current, currencyError, pollError);
    }

    @SuppressWarnings("unchecked")
    private List<PlanRow> planRows(AiCamMemo m) {
        if (m.getSectionPlan() == null) return List.of();
        Map<String, Object> plan = readJson(m.getSectionPlan(), new TypeReference<Map<String, Object>>() { });
        List<PlanRow> out = new ArrayList<>();
        for (Object o : (List<Object>) plan.getOrDefault("rows", List.of())) {
            out.add(json.convertValue(o, PlanRow.class));
        }
        return out;
    }

    private AiCamMemo load(String ref, Long id) {
        AiCamMemo m = tx.execute(st -> memos.findById(id).orElse(null));
        if (m == null || !Objects.equals(ref, m.getApplicationReference())) {
            throw ApiException.notFound("No AI CAM memo " + id + " for " + ref);
        }
        return m;
    }

    private JsonNode readTree(String s) {
        try {
            return json.readTree(s);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private <T> T readJson(String s, TypeReference<T> t) {
        try {
            return json.readValue(s, t);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private String writeJson(Object o) {
        try {
            return json.writeValueAsString(o);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static int nz(Integer i) {
        return i == null ? 0 : i;
    }

    static String short12(String s) {
        return s == null ? "?" : s.substring(0, Math.min(12, s.length()));
    }

    static String requireActor(String actor, String why) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + why);
        }
        return actor.strip();
    }
}
