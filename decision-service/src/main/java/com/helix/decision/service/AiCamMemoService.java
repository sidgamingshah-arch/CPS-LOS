package com.helix.decision.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.web.HumanText;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.dto.AiCamDtos.FallbackRequest;
import com.helix.decision.dto.AiCamDtos.FigureSection;
import com.helix.decision.dto.AiCamDtos.FiguresPackageView;
import com.helix.decision.dto.AiCamDtos.MemoRequest;
import com.helix.decision.dto.AiCamDtos.MemoSection;
import com.helix.decision.dto.AiCamDtos.MemoView;
import com.helix.decision.dto.AiCamDtos.StatusView;
import com.helix.decision.entity.AiCamMemo;
import com.helix.decision.entity.AiCamNarrativeVersion;
import com.helix.decision.dto.AiCamDtos;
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

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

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
    private final AiCamProperties props;
    // ---- Theme A collaborators (field-injected so the constructor every caller knows is unchanged)
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.client.MemoSourcesClient sources;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.repo.AiCamNarrativeVersionRepository versions;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.client.UpstreamClient upstream;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.repo.CreditDecisionRepository decisions;
    /** U1 lane d: origination's document corpus, the text the import screen reads beside the package. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.decision.client.IntelReadClient intelReads;

    /** The governed memo policy master (Theme A4): {@code AICAM_MEMO_POLICY} record {@code default}. */
    public static final String POLICY_MASTER = "AICAM_MEMO_POLICY";
    public static final String NEEDS_INFORMATION = "NEEDS_INFORMATION";
    public static final String HELD = "HELD";
    static final String ADVISORY_DISCLAIMER = "Advisory draft: AI CAM wrote the first text and named people edited it. "
            + "It is not a figure of record and not a credit decision; figures are CPS's, quoted verbatim, and only "
            + "narrative a named person other than its requester approved reaches a credit proposal.";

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
        this.props = props;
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
        String seg = segmentMap.getOrDefault(String.valueOf(pkg.body().get("segment")), "");
        // Theme A1: the deal's real request type / relationship / industry, derived from origination data or a
        // named person's statement, never invented (an unknown one is sent empty and the memo says so).
        RequestContext ctx = requestContext(ref, pkg, req, actor);
        // Theme A4: the governed gaps policy, and the human's explicit choice to draft with disclosed gaps.
        GapsDecision gaps = gapsDecision(req, actor);
        List<String> warnings0 = new ArrayList<>(ctx.warnings());
        String key;
        Integer selectedVersion = null;
        String templateBasis;
        if (req != null && req.templateKey() != null && !req.templateKey().isBlank()) {
            key = req.templateKey().strip();
            templateBasis = "STATED";
        } else {
            String firstProduct = "";
            String sel;
            try {
                Map<String, Object> s = module.selectTemplate(ctx.requestType() == null ? "" : ctx.requestType(), seg,
                        firstProduct, defaultTemplateKey, actor);
                sel = s.get("key") == null ? defaultTemplateKey : String.valueOf(s.get("key"));
                templateBasis = s.get("basis") == null ? "GENERAL" : String.valueOf(s.get("basis"));
                selectedVersion = s.get("version") instanceof Number n ? n.intValue() : null;
            } catch (ApiException e) {
                sel = defaultTemplateKey;
                templateBasis = "DEFAULT";
                warnings0.add("AI CAM's template selection by request type is unavailable ("
                        + e.getMessage() + "); the configured default " + defaultTemplateKey + " drafts this memo");
            }
            key = sel;
        }
        Map<String, Object> tmpl = module.resolveTemplate(key, actor);
        Integer templateVersion = tmpl.get("template_version") instanceof Number n ? n.intValue() : selectedVersion;
        Plan plan = sectionMap.plan(tmpl);
        List<String> warnings = new ArrayList<>(plan.warnings());
        warnings.addAll(warnings0);

        Map<String, Object> caseBody = new LinkedHashMap<>();
        caseBody.put("borrower_name", pkg.body().get("counterpartyName"));
        caseBody.put("segment", seg);
        caseBody.put("relationship", ctx.relationship() == null ? "" : ctx.relationship());
        caseBody.put("review_type", ctx.requestType() == null ? "" : ctx.requestType());
        caseBody.put("industry_code", ctx.industryCode() == null ? "" : ctx.industryCode());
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
        // Theme A2: the deal's own documents go to the module case, so its citations can name real pages.
        List<Map<String, Object>> docs = sendDocuments(ref, caseId, req, actor, warnings);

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
        runBody.put("proceed_with_gaps", gaps.proceed());
        runBody.put("preference_override", Map.of("tonality", "crisp", "structure_bias", "paragraphs",
                "table_usage", "avoid", "length", "standard"));
        runBody.put("cps_input", cpsInput);
        Map<String, Object> run;
        try {
            run = module.startRunOrMissing(runBody, actor);
        } catch (AiCamClient.MissingDocuments missing) {
            // Theme A4: the module will not draft without the format's required documents and CPS did not
            // tell it to proceed. Nothing is drafted and nothing is estimated: the missing documents become
            // prompts, and a named person either supplies them or proceeds with the gaps disclosed.
            return needsInformation(ref, req, actor, pkg, ctx, key, templateVersion, templateBasis, caseId, docs,
                    planFor(plan), sectionsJsonFor(pkg), warnings, missing);
        }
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

        String planJson = planFor(plan);
        String sectionsJson = sectionsJsonFor(pkg);
        final String keyF = key;
        final Integer templateVersionF = templateVersion;
        final String templateBasisF = templateBasis;
        AiCamMemo saved = tx.execute(st -> {
            if (memos.existsByApplicationReferenceAndStatus(ref, "DRAFTING")) {
                return null;
            }
            AiCamMemo m = new AiCamMemo();
            m.setApplicationReference(ref);
            m.setStatus("DRAFTING");
            m.setRequestedBy(actor);
            m.setTemplateKey(keyF);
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
            stamp(m, ctx, templateVersionF, templateBasisF, docs, gaps);
            AiCamMemo s = memos.save(m);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", s.getId());
            d.put("moduleCaseId", caseId);
            d.put("moduleRunId", runId);
            d.put("templateKey", keyF);
            d.put("templateVersion", templateVersionF);
            d.put("templateBasis", templateBasisF);
            d.put("requestType", ctx.requestType());
            d.put("requestTypeBasis", ctx.requestTypeBasis());
            d.put("relationship", ctx.relationship());
            d.put("industryCode", ctx.industryCode());
            d.put("packageSha256", pkg.packageSha256());
            d.put("figuresSha256", pkg.figuresSha256());
            d.put("packageTextSha256", pkg.textSha256());
            d.put("skippedAtModule", List.copyOf(skipCodes));
            d.put("planSource", plan.planSource());
            d.put("documentsSupplied", docs.stream().filter(x -> x.get("moduleDocumentId") != null).count());
            d.put("proceedWithGaps", gaps.proceed());
            d.put("proceedWithGapsBasis", gaps.basis());
            if (gaps.reason() != null) d.put("gapsReason", gaps.reason());
            audit.human(actor, "AICAM_MEMO_REQUESTED", "Application", ref,
                    "Asked AI CAM to draft the memo narrative around CPS figures package "
                            + pkg.packageSha256().substring(0, 12) + " (run " + runId + ", template " + keyF
                            + (templateVersionF == null ? "" : " v" + templateVersionF) + "); "
                            + d.get("documentsSupplied") + " deal document(s) supplied, the figures package is the "
                            + "input of record" + (gaps.proceed() ? "; proceeding with disclosed gaps ("
                            + gaps.basis() + ")" : ""), d);
            return s;
        });
        if (saved == null) {
            module.cancelRun(runId, actor);
            throw ApiException.conflict("An AI CAM memo is already drafting for " + ref);
        }
        return view(saved, true, null, null, null);
    }

    // ------------------------------------------------------------------ Theme A1: request type, relationship, industry

    /** What CPS sends as the case's request type, relationship and industry, and how it knew each. */
    record RequestContext(String requestType, String requestTypeBasis, String relationship, String industryCode,
                          Map<String, Object> derivation, List<String> warnings) {
    }

    private static final Set<String> APPROVED = Set.of("APPROVE", "CONDITIONAL_APPROVE");

    /**
     * Derive the request type, relationship and industry from origination data, or take the request type a named
     * person stated. Each is null when CPS does not know it, with the reason in {@code derivation} — never a
     * plausible default. Reads happen with no transaction open.
     */
    RequestContext requestContext(String ref, FiguresPackage pkg, MemoRequest req, String actor) {
        Map<String, Object> d = new LinkedHashMap<>();
        List<String> warnings = new ArrayList<>();
        Set<String> codes = new TreeSet<>();
        Map<String, String> labels = new LinkedHashMap<>();
        try {
            Map<String, Object> list = module.publishedCodelist("review_type", actor);
            if (list.get("entries") instanceof List<?> l) {
                for (Object o : l) {
                    if (o instanceof Map<?, ?> e) {
                        codes.add(String.valueOf(e.get("code")));
                        labels.put(String.valueOf(e.get("code")), String.valueOf(e.get("label")));
                    }
                }
            }
        } catch (ApiException e) {
            warnings.add("AI CAM's request types could not be read (" + e.getMessage() + ")");
        }
        JsonNode app = null;
        JsonNode structure = null;
        String counterpartyRef = null;
        if (sources != null) {
            try {
                app = sources.application(ref);
                counterpartyRef = app == null ? null : text(app.get("counterpartyRef"));
            } catch (ApiException e) {
                warnings.add("origination's application record could not be read (" + e.getMessage() + ")");
            }
            try {
                structure = sources.structure(ref);
            } catch (ApiException e) {
                warnings.add("origination's deal structure could not be read (" + e.getMessage() + ")");
            }
        }

        // ---- relationship: ETB from CPS's own record of an approved prior credit; NTB when CPS holds none at all
        String relationship = null;
        String relBasis;
        List<String> priorApproved = new ArrayList<>();
        List<String> others = new ArrayList<>();
        if (counterpartyRef == null || sources == null) {
            relBasis = "NOT_DERIVABLE";
            d.put("relationship", "not known: origination names no counterparty for " + ref);
        } else {
            try {
                JsonNode apps = sources.applicationsForCounterparty(counterpartyRef);
                if (apps != null) {
                    for (JsonNode a : apps) {
                        String r = text(a.get("reference"));
                        if (r == null || r.equalsIgnoreCase(ref)) continue;
                        others.add(r);
                        CreditDecision cd = decisions == null ? null : tx.execute(st ->
                                decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(r).orElse(null));
                        if (cd != null && "DECIDED".equals(cd.getStatus()) && cd.getOutcome() != null
                                && APPROVED.contains(cd.getOutcome().toUpperCase(java.util.Locale.ROOT))) {
                            priorApproved.add(r);
                        }
                    }
                }
                if (!priorApproved.isEmpty()) {
                    relationship = "etb";
                    relBasis = "DERIVED_PRIOR_APPROVAL";
                    d.put("relationship", "etb: CPS records an approved credit for this counterparty on "
                            + HumanText.list(priorApproved));
                } else if (others.isEmpty()) {
                    relationship = "ntb";
                    relBasis = "DERIVED_NO_PRIOR_CREDIT";
                    d.put("relationship", "ntb: CPS holds no other credit application for counterparty "
                            + counterpartyRef);
                } else {
                    relBasis = "NOT_DERIVABLE";
                    d.put("relationship", "not known: the counterparty's other applications ("
                            + HumanText.list(others) + ") carry no approved decision in CPS, which does not say "
                            + "whether the bank already lends to it");
                }
            } catch (ApiException e) {
                relBasis = "NOT_DERIVABLE";
                d.put("relationship", "not known: " + e.getMessage());
            }
        }
        d.put("relationshipBasis", relBasis);

        // ---- request type: a named person's statement wins; else a renewal from the copied structure; else NTB
        String requestType = null;
        String basis;
        String stated = req == null || req.requestType() == null ? "" : req.requestType().strip();
        String copiedFrom = structure == null ? null : text(structure.path("structure").get("copiedFromReference"));
        // U1 integration: a copy is a renewal only of THIS counterparty's deal (lane b's rule,
        // RenewalPackReads.renewalOf). The figures package assembled for this request already applied it, so its result
        // is reused, never read twice: renewedFrom names the prior deal only for a same-counterparty copy, and
        // notStated.renewal says why not otherwise. A refused source (another counterparty's deal, or one whose
        // counterparty cannot be compared) is no renewal: the request type is derived as for a deal with no prior.
        String renewedFrom = pkg.body().get("renewedFrom") instanceof String rf && !rf.isBlank() ? rf.strip() : null;
        String refusedCopy = null;
        if (copiedFrom != null && !copiedFrom.isBlank() && renewedFrom == null) {
            Object why = pkg.body().get("notStated") instanceof Map<?, ?> ns ? ns.get("renewal") : null;
            refusedCopy = "its structure is copied from " + copiedFrom
                    + ", which CPS does not state as the deal it renews ("
                    + (why == null ? RenewalPackReads.NOT_STATABLE : why) + ")";
            d.put("renewalSource", refusedCopy);
        }
        if (!stated.isEmpty()) {
            if (!codes.isEmpty() && !codes.contains(stated)) {
                throw ApiException.badRequest("requestType '" + stated + "' is not one of AI CAM's request types: "
                        + HumanText.sorted(codes));
            }
            requestType = stated;
            basis = "STATED";
            d.put("requestType", stated + ": stated by " + actor);
        } else if (sources != null && renewedFrom != null) {
            Double mine = number(pkg.body(), "deal.totalProposedAmount");
            Double theirs = null;
            String myCcy = String.valueOf(pkg.body().get("currency"));
            String theirCcy = null;
            try {
                JsonNode src = sources.envelope(renewedFrom);
                if (src != null && src.hasNonNull("totalProposedAmount")) theirs = src.get("totalProposedAmount").asDouble();
                theirCcy = src == null ? null : text(src.get("currency"));
            } catch (ApiException e) {
                warnings.add("the renewed proposal " + renewedFrom + " could not be read (" + e.getMessage() + ")");
            }
            if (mine != null && theirs != null && myCcy.equals(theirCcy)) {
                boolean enhanced = mine > theirs;
                requestType = enhanced ? "renewal_with_enhancement" : "renewal";
                basis = enhanced ? "DERIVED_RENEWAL_ENHANCED" : "DERIVED_RENEWAL";
                d.put("requestType", requestType + ": this deal is copied from " + renewedFrom + " and proposes "
                        + myCcy + " " + plainNumber(mine) + (enhanced ? " against " : " within ") + theirCcy + " "
                        + plainNumber(theirs) + " there");
            } else {
                basis = "NOT_DERIVABLE";
                d.put("requestType", "not known: this deal renews " + renewedFrom + " but the two totals cannot be "
                        + "compared (" + (theirs == null || mine == null ? "a total is not stated" : "currencies differ")
                        + "), so CPS cannot say whether it is a renewal or a renewal with enhancement; state it "
                        + "when requesting the memo");
            }
        } else if ("ntb".equals(relationship)) {
            requestType = "ntb";
            basis = "DERIVED_NEW_RELATIONSHIP";
            d.put("requestType", "ntb: a new relationship (" + d.get("relationship") + ")"
                    + (refusedCopy == null ? "" : "; " + refusedCopy));
        } else {
            basis = "NOT_DERIVABLE";
            d.put("requestType", "not known: CPS holds nothing that says whether this is a full review, an annual "
                    + "review, an enhancement, a concession or an ad-hoc request; it is sent empty — state it when "
                    + "requesting the memo" + (refusedCopy == null ? "" : " (" + refusedCopy + ")"));
        }
        if (requestType != null && !codes.isEmpty() && !codes.contains(requestType)) {
            warnings.add("request type " + requestType + " is not in AI CAM's published request types; sent empty");
            d.put("requestType", d.get("requestType") + " (not published in AI CAM: sent empty)");
            requestType = null;
            basis = "NOT_PUBLISHED";
        }
        d.put("requestTypeBasis", basis);
        if (requestType != null) d.put("requestTypeLabel", labels.get(requestType));

        // ---- industry: the counterparty's CPS sub-industry, industry, then sector, through the governed map
        String industry = null;
        Map<String, String> imap = props.getIndustryMap();
        if (counterpartyRef != null && sources != null) {
            try {
                JsonNode cp = sources.counterparty(counterpartyRef);
                List<String> tried = new ArrayList<>();
                for (String f : List.of("subIndustry", "industry", "sector")) {
                    String v = cp == null ? null : text(cp.get(f));
                    if (v == null || v.isBlank()) continue;
                    tried.add(f + " " + v);
                    if (imap.containsKey(v.strip().toUpperCase(java.util.Locale.ROOT))) {
                        industry = imap.get(v.strip().toUpperCase(java.util.Locale.ROOT));
                        d.put("industry", industry + ": the counterparty's " + f + " " + v + " (helix.aicam.industry-map)");
                        break;
                    }
                }
                if (industry == null) {
                    d.put("industry", "not known: " + (tried.isEmpty() ? "the counterparty states no industry"
                            : HumanText.list(tried) + " has no AI CAM industry mapping") + "; sent empty");
                    if (!tried.isEmpty()) warnings.add("the counterparty's industry has no AI CAM mapping; sent empty");
                }
            } catch (ApiException e) {
                d.put("industry", "not known: " + e.getMessage());
            }
        } else {
            d.put("industry", "not known: no counterparty to read");
        }
        return new RequestContext(requestType, basis, relationship, industry, d, warnings);
    }

    private static Double number(Map<String, Object> body, String figureKey) {
        Object figs = body.get("figures");
        if (figs instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> f && figureKey.equals(f.get("key")) && f.get("value") instanceof JsonNode n
                        && n.isNumber()) {
                    return n.asDouble();
                }
            }
        }
        return null;
    }

    private static String plainNumber(double v) {
        return new java.math.BigDecimal(String.valueOf(v)).stripTrailingZeros().toPlainString();
    }

    private static String text(JsonNode n) {
        return n == null || n.isNull() || n.isMissingNode() || n.asText().isBlank() ? null : n.asText();
    }

    // ------------------------------------------------------------------ Theme A4: gaps policy

    /** Whether the run proceeds with disclosed gaps, and on whose say-so. */
    record GapsDecision(boolean proceed, String basis, String acknowledgedBy, String reason) {
    }

    /**
     * {@code proceed_with_gaps} is FALSE unless the governed policy ({@code AICAM_MEMO_POLICY} / {@code default},
     * payload {@code proceedWithGaps}) says otherwise, or a named person asks for it with a reason and the policy
     * lets a person do so ({@code humanMayProceedWithGaps}, default true). Never silently true.
     */
    GapsDecision gapsDecision(MemoRequest req, String actor) {
        boolean policyProceed = false;
        boolean humanMay = true;
        if (upstream != null) {
            try {
                for (UpstreamClient.MasterRecordDto rec : upstream.masters(POLICY_MASTER)) {
                    if (!"default".equals(rec.recordKey()) || !(rec.payload() instanceof Map<?, ?> p)) continue;
                    if (p.get("proceedWithGaps") instanceof Boolean b) policyProceed = b;
                    if (p.get("humanMayProceedWithGaps") instanceof Boolean b) humanMay = b;
                }
            } catch (Exception e) {
                // an unreadable policy keeps the safe default: do not proceed with gaps
            }
        }
        boolean asked = req != null && Boolean.TRUE.equals(req.proceedWithGaps());
        if (asked) {
            String reason = req.gapsReason() == null ? "" : req.gapsReason().strip();
            if (reason.isEmpty()) {
                throw ApiException.badRequest("gapsReason is required: proceeding with disclosed gaps is a named "
                        + "person's choice, and the reason is recorded with it");
            }
            if (!humanMay && !policyProceed) {
                throw ApiException.forbiddenAutonomy("the governed memo policy (" + POLICY_MASTER + ") does not let a "
                        + "person proceed with disclosed gaps; supply the missing documents instead");
            }
            if (personGate != null) personGate.requirePerson(actor, "proceeding with disclosed gaps");
            return new GapsDecision(true, "HUMAN", actor, reason.length() > 2000 ? reason.substring(0, 2000) : reason);
        }
        return policyProceed ? new GapsDecision(true, "POLICY", null, null)
                : new GapsDecision(false, "POLICY_DEFAULT", null, null);
    }

    // ------------------------------------------------------------------ Theme A2: the deal's documents

    /**
     * Upload the deal's origination documents (those with stored bytes) to the module case and tag each with the
     * AI CAM document type its class maps to. Fail-soft per document and as a whole: a document that cannot be
     * sent is listed with its reason, and the figures package stays the input of record either way.
     */
    @SuppressWarnings("unchecked")
    List<Map<String, Object>> sendDocuments(String ref, String caseId, MemoRequest req, String actor,
                                            List<String> warnings) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (req != null && Boolean.FALSE.equals(req.sendDocuments())) {
            warnings.add("no deal documents were sent: the requester chose not to");
            return out;
        }
        if (sources == null) return out;
        JsonNode docs;
        try {
            docs = sources.documents(ref);
        } catch (ApiException e) {
            warnings.add("the deal's documents could not be listed (" + e.getMessage() + "); none were sent");
            return out;
        }
        Set<Long> wanted = req == null || req.documentIds() == null || req.documentIds().isEmpty() ? null
                : new java.util.HashSet<>(req.documentIds());
        Map<String, String> dmap = props.getDoctypeMap();
        for (JsonNode doc : docs == null ? List.<JsonNode>of() : docs) {
            long id = doc.path("id").asLong();
            if (wanted != null && !wanted.contains(id)) continue;
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("cpsDocumentId", id);
            row.put("fileName", text(doc.get("fileName")));
            row.put("classifiedType", text(doc.get("classifiedType")));
            row.put("sha256", text(doc.get("sha256")));
            row.put("pageCount", doc.hasNonNull("pageCount") ? doc.get("pageCount").asInt() : null);
            JsonNode stored = doc.get("storedDocId");
            if (stored == null || stored.isNull()) {
                row.put("sent", false);
                row.put("reason", "origination holds no file bytes for this document (filename-only capture)");
                out.add(row);
                continue;
            }
            row.put("storedDocId", stored.asLong());
            try {
                byte[] bytes = sources.storedBytes(stored.asLong(), actor);
                Map<String, Object> up = module.uploadDocument(caseId, String.valueOf(row.get("fileName")),
                        text(doc.get("contentType")), bytes, actor);
                String moduleDocId = up.get("id") == null ? null : String.valueOf(up.get("id"));
                row.put("moduleDocumentId", moduleDocId);
                row.put("moduleStatus", up.get("status"));
                row.put("sent", true);
                String doctype = dmap.get(String.valueOf(row.get("classifiedType")));
                if (doctype != null && moduleDocId != null) {
                    try {
                        module.tagDocument(moduleDocId, doctype, actor);
                        row.put("moduleDoctype", doctype);
                    } catch (ApiException e) {
                        row.put("moduleDoctype", null);
                        row.put("tagReason", e.getMessage());
                    }
                } else {
                    row.put("moduleDoctype", null);
                    row.put("tagReason", "class " + row.get("classifiedType") + " has no AI CAM document type "
                            + "mapping (helix.aicam.doctype-map); the module's own tagger decides");
                }
            } catch (ApiException e) {
                row.put("sent", false);
                row.put("reason", e.getMessage());
                warnings.add("document " + row.get("fileName") + " was not sent: " + e.getMessage());
            }
            out.add(row);
        }
        return out;
    }

    // ------------------------------------------------------------------ Theme A4: missing information

    /**
     * Record that AI CAM refused to draft without the format's required documents: a NEEDS_INFORMATION memo with
     * one prompt per missing document (and the deal documents that were sent), so a named person supplies them or
     * proceeds with the gaps disclosed. Nothing is drafted and nothing is estimated.
     */
    @SuppressWarnings("unchecked")
    private MemoView needsInformation(String ref, MemoRequest req, String actor, FiguresPackage pkg, RequestContext ctx,
                                      String key, Integer templateVersion, String templateBasis, String caseId,
                                      List<Map<String, Object>> docs, String planJson, String sectionsJson,
                                      List<String> warnings, AiCamClient.MissingDocuments missing) {
        Map<String, String> names = new LinkedHashMap<>();
        try {
            for (Object o : module.publishedDoctypes(actor)) {
                if (o instanceof Map<?, ?> m) names.put(String.valueOf(m.get("code")), String.valueOf(m.get("name")));
            }
        } catch (ApiException ignored) {
            // the prompts then name the document type by its code
        }
        List<Map<String, Object>> prompts = new ArrayList<>();
        for (String code : missing.missing()) {
            prompts.add(Map.of("kind", "DOCUMENT_MISSING", "doctype", code, "label", names.getOrDefault(code, code),
                    "prompt", "Supply the " + names.getOrDefault(code, code) + " (required by the format), or proceed "
                            + "with it disclosed as a gap — AI CAM writes [not provided], never an estimate."));
        }
        for (String code : missing.unreadable()) {
            prompts.add(Map.of("kind", "DOCUMENT_UNREADABLE", "doctype", code, "label", names.getOrDefault(code, code),
                    "prompt", "The " + names.getOrDefault(code, code) + " on the case could not be read; supply a "
                            + "readable copy, or proceed with it disclosed as a gap."));
        }
        Map<String, Object> info = new LinkedHashMap<>();
        info.put("documents", prompts);
        info.put("facts", List.of());
        info.put("statement", "AI CAM did not draft: the format requires documents this case does not hold. Supply "
                + "them (attach them to the deal and request again), or a named person proceeds with the gaps "
                + "disclosed. Nothing is estimated.");
        GapsDecision none = new GapsDecision(false, "POLICY_DEFAULT", null, null);
        AiCamMemo saved = tx.execute(st -> {
            AiCamMemo m = new AiCamMemo();
            m.setApplicationReference(ref);
            m.setStatus(NEEDS_INFORMATION);
            m.setRequestedBy(actor);
            m.setTemplateKey(key);
            m.setModuleCaseId(caseId);
            m.setModuleRunId("");
            m.setPackageJson(figures.write(pkg.bodyNode()));
            m.setPackageSha256(pkg.packageSha256());
            m.setFiguresSha256(pkg.figuresSha256());
            m.setPackageText(pkg.text());
            m.setPackageTextSha256(pkg.textSha256());
            m.setFigureSections(sectionsJson);
            m.setSectionPlan(planJson);
            m.setWarnings(warnings);
            m.setError(missing.getMessage());
            stamp(m, ctx, templateVersion, templateBasis, docs, none);
            m.setMissingInformation(writeJson(info));
            AiCamMemo s = memos.save(m);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", s.getId());
            d.put("moduleCaseId", caseId);
            d.put("templateKey", key);
            d.put("missing", missing.missing());
            d.put("unreadable", missing.unreadable());
            d.put("documentsSupplied", docs.stream().filter(x -> x.get("moduleDocumentId") != null).count());
            d.put("proceedWithGaps", false);
            audit.human(actor, "AICAM_MEMO_NEEDS_INFORMATION", "Application", ref,
                    "AI CAM did not draft the memo: the format requires " + HumanText.list(missing.missing())
                            + " which the case does not hold; nothing was drafted or estimated", d);
            return s;
        });
        return view(saved, true, null, null, null);
    }

    private void stamp(AiCamMemo m, RequestContext ctx, Integer templateVersion, String templateBasis,
                       List<Map<String, Object>> docs, GapsDecision gaps) {
        m.setRequestType(ctx.requestType());
        m.setRequestTypeBasis(ctx.requestTypeBasis());
        m.setRelationship(ctx.relationship());
        m.setIndustryCode(ctx.industryCode());
        m.setDerivation(writeJson(ctx.derivation()));
        m.setTemplateVersion(templateVersion);
        m.setTemplateBasis(templateBasis);
        m.setDocumentsJson(writeJson(docs));
        m.setProceedWithGaps(gaps.proceed());
        m.setGapsAcknowledgedBy(gaps.acknowledgedBy());
        m.setGapsReason(gaps.reason());
    }

    private String planFor(Plan plan) {
        return writeJson(Map.of("rows", plan.rows(), "planSource", plan.planSource(),
                "masterRecordIds", plan.masterRecordIds()));
    }

    private String sectionsJsonFor(FiguresPackage pkg) {
        return writeJson(pkg.figureSections());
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
        List<Map<String, Object>> missingFacts = new ArrayList<>();
        int rendered = 0;
        int notImported = 0;
        // U1 lane d: what the module drafted from (the package text and the documents sent), and the governed terms
        // the attribution check reads; both read once, outside any transaction.
        NarrativeGuardrails.Untrusted untrusted = untrustedInput(memo);
        String[] termsError = {null};
        com.helix.common.llm.NarrativeMetricTerms.Terms terms = metricTerms(termsError);
        List<Map<String, Object>> safetyFlags = new ArrayList<>();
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
            // Theme A4: a section that fails a grounding, numeric-consistency or policy check is HELD, not
            // presented as drafted text, until a named person releases or rewrites it.
            List<Map<String, Object>> holds = new ArrayList<>(NarrativeHolds.moduleHolds(rs));
            holds.addAll(NarrativeHolds.textHolds(fc, narrative));
            // U1 lane d: the platform's PromptSafety screen and the figure-attribution check, each a hold for a person.
            com.helix.common.llm.LlmSafety safety = NarrativeGuardrails.screen(untrusted, narrative);
            NarrativeAttributionCheck.Result attr = terms == null ? null
                    : NarrativeAttributionCheck.check(narrative, pkgNode, terms);
            holds.addAll(NarrativeGuardrails.holds(safety, untrusted, attr, termsError[0]));
            c.setPromptSafety(com.helix.common.llm.LlmSafety.block(safety, null));
            if (attr != null && attr.checked() > 0) src.put("figureAttribution", attr.asMap());
            if (NarrativeGuardrails.flagged(safety)) {
                Map<String, Object> sf = new LinkedHashMap<>();
                sf.put("section", p.code());
                sf.put("safety", safety.toMap());
                safetyFlags.add(sf);
            }
            c.setStatus(holds.isEmpty() ? "DRAFT" : HELD);
            c.setHoldReasons(holds.isEmpty() ? null : writeJson(holds));
            List<String> np = NarrativeHolds.notProvided(narrative);
            if (!np.isEmpty()) {
                Map<String, Object> fact = new LinkedHashMap<>();
                fact.put("section", p.code());
                fact.put("name", p.name());
                fact.put("lines", np);
                fact.put("prompt", "AI CAM wrote [not provided] in " + p.name() + ": supply the fact on the deal, "
                        + "or leave it stated as not provided. It is never estimated.");
                missingFacts.add(fact);
            }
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
            for (ProposalCommentary c : rows) {
                ProposalCommentary saved = commentary.save(c);
                ids.add(saved.getId());
                // Theme A3: version 1 is the AI draft exactly as imported; edits append, nothing overwrites it.
                if (versions != null) versions.save(aiDraftVersion(saved, modelIdentityAuthor()));
            }
            long held = rows.stream().filter(r -> HELD.equals(r.getStatus())).count();
            for (Map<String, Object> sf : safetyFlags) {
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("capability", "aicam-import");
                d.put("subjectRef", m.getApplicationReference());
                d.put("memoId", m.getId());
                d.put("section", sf.get("section"));
                d.put("modelCall", false);
                d.put("safety", sf.get("safety"));
                audit.engine(NarrativeGuardrails.AI_SAFETY_FLAGGED, "AiSafety", m.getApplicationReference(),
                        "AI CAM narrative " + sf.get("section") + " flagged on import and HELD for a named person", d);
            }
            Map<String, Object> info = new LinkedHashMap<>();
            info.put("documents", List.of());
            info.put("facts", missingFacts);
            info.put("statement", missingFacts.isEmpty() ? "AI CAM wrote no fact as [not provided]."
                    : "AI CAM wrote " + missingFacts.size() + " section(s) with facts [not provided]: ask for each "
                    + "fact, or leave it stated as not provided. Nothing is estimated.");
            m.setMissingInformation(writeJson(info));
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
            d.put("held", held);
            d.put("notProvidedSections", missingFacts.size());
            d.put("advisory", true);
            if (modelCalled && modelIdentity != null) d.put("moduleModelIdentity", modelIdentity);
            audit.advisory(modelCalled, AiCapability.COMMENTARY.key(), "AICAM_MEMO_DRAFTED", "Application",
                    m.getApplicationReference(),
                    "AI CAM drafted %d narrative section(s) around CPS figures package %s; %d figure section(s) rendered by CPS; %d held for failing a check; advisory until a named person other than %s approves each"
                            .formatted(rows.size(), m.getPackageSha256().substring(0, 12), renderedF, held,
                                    m.getRequestedBy()),
                    d);
            return s;
        });
    }

    /**
     * U1 lane d: the untrusted input one memo's narrative was drafted from — the figures package text and the text of
     * every document CPS sent to the module case (origination's corpus read; unreadable = the screen is incomplete).
     */
    NarrativeGuardrails.Untrusted untrustedInput(AiCamMemo memo) {
        List<Map<String, Object>> docs = memo.getDocumentsJson() == null ? List.of()
                : readJson(memo.getDocumentsJson(), new TypeReference<List<Map<String, Object>>>() { });
        boolean anySent = docs.stream().anyMatch(d -> d.get("moduleDocumentId") != null);
        JsonNode corpus = null;
        String error = null;
        if (anySent) {
            if (intelReads == null) {
                error = "the document corpus reader is not available";
            } else {
                com.helix.decision.client.IntelReadClient.Read r = intelReads.get(
                        com.helix.decision.client.IntelReadClient.Upstream.ORIGINATION,
                        "/api/applications/{ref}/documents/corpus", memo.getApplicationReference());
                if (r.ok()) corpus = r.body();
                else error = r.reason() == null ? "origination's document corpus could not be read" : r.reason();
            }
        }
        return NarrativeGuardrails.untrusted(memo.getPackageText(), docs, corpus, error);
    }

    /** U1 lane d: the governed attribution terms; null with the reason in {@code error[0]} when none can be used. */
    com.helix.common.llm.NarrativeMetricTerms.Terms metricTerms(String[] error) {
        List<UpstreamClient.MasterRecordDto> recs;
        try {
            recs = upstream == null ? null : upstream.mastersStrict(com.helix.common.llm.NarrativeMetricTerms.TYPE);
        } catch (RuntimeException e) {
            error[0] = UpstreamErrors.reason(e);
            return null;
        }
        if (recs == null) {
            error[0] = "config-service is not wired here";
            return null;
        }
        UpstreamClient.MasterRecordDto rec = recs.stream()
                .filter(r -> com.helix.common.llm.NarrativeMetricTerms.RECORD_KEY.equals(r.recordKey())
                        && r.jurisdiction() == null)
                .findFirst().orElse(null);
        if (rec == null) {
            // A term list that exists only for a jurisdiction is not the one global record the check reads: say so
            // (a hold) rather than skip the check without a word. No record at all means no term list in force.
            List<String> scoped = recs.stream().filter(r -> r.jurisdiction() != null)
                    .map(r -> r.recordKey() + " (" + r.jurisdiction() + ")").sorted().toList();
            if (!scoped.isEmpty()) {
                error[0] = "the " + com.helix.common.llm.NarrativeMetricTerms.TYPE + " record is held for a jurisdiction only ("
                        + HumanText.list(scoped) + "); the check reads one global DEFAULT record";
            }
            return null;
        }
        com.helix.common.llm.NarrativeMetricTerms.Terms t = com.helix.common.llm.NarrativeMetricTerms.parse(rec.recordKey(),
                rec.payload());
        if (t == null) {
            error[0] = "the " + com.helix.common.llm.NarrativeMetricTerms.TYPE + " record in force fails its own rules: "
                    + HumanText.list(com.helix.common.llm.NarrativeMetricTerms.problems(rec.recordKey(), rec.payload()));
        }
        return t;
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

    /**
     * Theme A3: a person's edit APPENDS a MANUAL version — the AI draft (version 1) is never overwritten — and
     * needs a reason (400 without one). The edit is written to AI CAM first as a manual section version with the
     * same reason (so the module's own history, and its Word / PDF export, carry the human text), then recorded
     * here. A HELD narrative may be rewritten: the rewrite is re-checked on CPS's own checks (figures of record,
     * decision language) and released when it passes.
     */
    public ProposalCommentary editNarrative(Long id, String narrative, String reason, String actorHeader) {
        String actor = requireActor(actorHeader, "an AI CAM narrative is edited by a named person");
        if (personGate != null) personGate.requirePerson(actor, "editing an AI CAM narrative");
        if (narrative == null || narrative.isBlank()) throw ApiException.badRequest("narrative required");
        String why = reason == null ? "" : reason.strip();
        if (why.isEmpty()) {
            throw ApiException.badRequest("reason required: every edit of AI-drafted narrative records why it was made");
        }
        if (why.length() > 2000) why = why.substring(0, 2000);
        final String whyF = why;
        ProposalCommentary pre = tx.execute(st -> {
            ProposalCommentary c = loadEditable(id);
            if (!SOURCE_AICAM.equals(c.getSource())) {
                throw ApiException.conflict("not an AI CAM narrative; fallback drafts are edited at /api/commentary");
            }
            checkGate(c, actor, false);
            return c;
        });
        AiCamMemo memo0 = tx.execute(st -> memos.findById(pre.getMemoId()).orElseThrow(() -> ApiException.notFound("memo")));
        // U1 lane d: the rewrite is screened against the same input, read outside any transaction
        NarrativeGuardrails.Untrusted untrusted = untrustedInput(memo0);
        String[] termsError = {null};
        com.helix.common.llm.NarrativeMetricTerms.Terms terms = metricTerms(termsError);
        // 1. the module first, outside any transaction: the person's text becomes a MANUAL version there
        Integer moduleVersion = pushToModule(memo0, pre, narrative, whyF, actor);
        // 2. then CPS's record, in one short write
        return tx.execute(st -> {
            if (keyedLock != null) keyedLock.lock("aicam-narrative", id);   // G1: the MANUAL version line
            ProposalCommentary c = loadEditable(id);
            checkGate(c, actor, false);
            AiCamMemo memo = memos.findById(c.getMemoId()).orElseThrow(() -> ApiException.notFound("memo"));
            ensureDraftVersion(c);
            Integer before = c.getFlaggedCount();
            String statusBefore = c.getStatus();
            c.setNarrative(narrative);
            NarrativeFigureCheck.FigureCheckResult fc = NarrativeFigureCheck.check(narrative,
                    readTree(memo.getPackageJson()), memo.getPackageText(), memo.getPackageSha256());
            c.setFigureCheck(fc.asMap());
            c.setFlaggedCount(fc.flagged().size());
            c.setEditedBy(actor);
            c.setEditedAt(Instant.now());
            c.setEditReason(whyF);
            List<Map<String, Object>> stillFailing = List.of();
            com.helix.common.llm.LlmSafety safety = NarrativeGuardrails.screen(untrusted, narrative);
            NarrativeAttributionCheck.Result attr = terms == null ? null
                    : NarrativeAttributionCheck.check(narrative, readTree(memo.getPackageJson()), terms);
            c.setPromptSafety(com.helix.common.llm.LlmSafety.block(safety, null));
            // The attribution on the row describes the text it now holds (the person's), never the text replaced.
            Map<String, Object> src = c.getSources() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(c.getSources());
            if (attr != null && attr.checked() > 0) src.put("figureAttribution", attr.asMap());
            else src.remove("figureAttribution");
            c.setSources(src);
            String holdsBefore = c.getHoldReasons();
            if (HELD.equals(c.getStatus())) {
                // a rewrite: the module's verdicts were about the model's text; CPS's own checks judge the person's
                stillFailing = new ArrayList<>(NarrativeHolds.textHolds(fc, narrative));
                stillFailing.addAll(NarrativeGuardrails.holds(safety, untrusted, attr, termsError[0], true));
                if (stillFailing.isEmpty()) {
                    // the holds were about the text this rewrite replaced: they leave the row and stay on the
                    // AICAM_NARRATIVE_EDITED event (holdsBefore). A release, by contrast, keeps them: its text failed.
                    c.setStatus("DRAFT");
                    c.setHoldReasons(null);
                } else {
                    c.setHoldReasons(writeJson(stillFailing));
                }
            }
            ProposalCommentary s = commentary.save(c);
            int next = nextVersionNo(id);
            if (versions != null) {
                AiCamNarrativeVersion v = new AiCamNarrativeVersion();
                v.setNarrativeId(id);
                v.setMemoId(c.getMemoId());
                v.setVersionNo(next);
                v.setSource(AiCamNarrativeVersion.MANUAL);
                v.setContent(narrative);
                v.setContentSha256(FiguresPackageService.sha256(narrative));
                v.setAuthor(actor);
                v.setAuthorKind("HUMAN");
                v.setReason(whyF);
                v.setModuleVersionNo(moduleVersion);
                v.setFlaggedCount(fc.flagged().size());
                versions.save(v);
            }
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", c.getMemoId());
            d.put("applicationReference", c.getApplicationReference());
            d.put("section", c.getSection());
            d.put("packageSha256", c.getPackageSha256());
            d.put("flaggedBefore", before);
            d.put("flaggedAfter", fc.flagged().size());
            d.put("flagged", fc.flaggedTokens());
            d.put("reason", whyF);
            d.put("versionNo", next);
            d.put("moduleVersionNo", moduleVersion);
            d.put("statusBefore", statusBefore);
            d.put("statusAfter", c.getStatus());
            if (HELD.equals(statusBefore)) {
                d.put("rewriteStillFails", stillFailing.size());
                d.put("holdsBefore", holdsBefore == null ? List.of()
                        : readJson(holdsBefore, new TypeReference<List<Map<String, Object>>>() { }));
            }
            audit.human(actor, "AICAM_NARRATIVE_EDITED", "ProposalCommentary", String.valueOf(id),
                    (HELD.equals(statusBefore) ? "Rewrote held" : "Edited") + " AI CAM narrative '"
                            + c.getModuleSectionName() + "' (v" + next + "): " + whyF, d);
            return s;
        });
    }

    /** The person's text written to AI CAM as a manual section version; returns the module version number. */
    @SuppressWarnings("unchecked")
    private Integer pushToModule(AiCamMemo memo, ProposalCommentary c, String narrative, String reason, String actor) {
        if (memo.getModuleCamId() == null) return null;
        Object sid = c.getSources() == null ? null : c.getSources().get("moduleCamSectionId");
        if (sid == null) return null;
        Map<String, Object> cam = module.camAsReviewer(memo.getModuleCamId(), actor);
        Integer base = null;
        if (cam.get("sections") instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> s && String.valueOf(sid).equals(String.valueOf(s.get("id")))
                        && s.get("current_version_no") instanceof Number n) {
                    base = n.intValue();
                }
            }
        }
        if (base == null) {
            throw ApiException.conflict("AI CAM memo " + memo.getModuleCamId() + " no longer carries section "
                    + c.getSection() + "; the edit was not made");
        }
        String name = ("CPS edit by " + actor);
        Map<String, Object> v = module.editSection(memo.getModuleCamId(), String.valueOf(sid), narrative, base,
                name.length() > 120 ? name.substring(0, 120) : name, reason, actor);
        return v.get("version_no") instanceof Number n ? n.intValue() : null;
    }

    /**
     * Theme A4: release a HELD narrative — a named person (not its requester) overrides the checks it failed, with
     * a reason. It then waits for approval like any draft, by someone other than the person who released it.
     */
    public ProposalCommentary releaseNarrative(Long id, String reason, String actorHeader) {
        String actor = requireActor(actorHeader, "a held AI CAM narrative is released by a named person");
        if (personGate != null) personGate.requirePerson(actor, "releasing a held AI CAM narrative");
        String why = reason == null ? "" : reason.strip();
        if (why.length() < 3) {
            throw ApiException.badRequest("reason required: releasing a held section overrides the checks it failed");
        }
        final String whyF = why.length() > 2000 ? why.substring(0, 2000) : why;
        return tx.execute(st -> {
            ProposalCommentary c = commentary.findById(id).orElseThrow(() -> ApiException.notFound("No narrative " + id));
            if (!SOURCE_AICAM.equals(c.getSource())) throw ApiException.conflict("not an AI CAM narrative");
            if (!HELD.equals(c.getStatus())) {
                throw ApiException.conflict("Narrative is " + c.getStatus() + "; only a HELD narrative is released");
            }
            checkGate(c, actor, false);
            c.setStatus("DRAFT");
            c.setReleasedBy(actor);
            c.setReleasedAt(Instant.now());
            c.setReleaseReason(whyF);
            ProposalCommentary s = commentary.save(c);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("memoId", c.getMemoId());
            d.put("applicationReference", c.getApplicationReference());
            d.put("section", c.getSection());
            d.put("holds", readJson(c.getHoldReasons() == null ? "[]" : c.getHoldReasons(),
                    new TypeReference<List<Map<String, Object>>>() { }));
            d.put("reason", whyF);
            audit.human(actor, "AICAM_NARRATIVE_RELEASED", "ProposalCommentary", String.valueOf(id),
                    "Released held AI CAM narrative '" + c.getModuleSectionName() + "': " + whyF, d);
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
        ProposalCommentary pre = tx.execute(st -> loadReviewable(id, approve));
        checkGate(pre, actor, true);
        checkReleaser(pre, actor, approve);
        if (SOURCE_AICAM.equals(pre.getSource()) && approve) {
            String cur = figures.assemble(pre.getApplicationReference()).figuresSha256();
            if (!cur.equals(pre.getFiguresSha256())) {
                throw ApiException.conflict("the figures of record changed after AI CAM drafted this (package "
                        + short12(pre.getFiguresSha256()) + " → " + short12(cur) + "); request a new memo");
            }
        }
        return tx.execute(st -> {
            ProposalCommentary c = loadReviewable(id, approve);
            checkGate(c, actor, true);
            checkReleaser(c, actor, approve);
            String statusBefore = c.getStatus();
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
            d.put("statusBefore", statusBefore);
            if (c.getReleasedBy() != null) d.put("releasedBy", c.getReleasedBy());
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
        return c;
    }

    /** DRAFT, or HELD (a held narrative may be rewritten). */
    private ProposalCommentary loadEditable(Long id) {
        ProposalCommentary c = loadNarrative(id);
        if (!"DRAFT".equals(c.getStatus()) && !HELD.equals(c.getStatus())) {
            throw ApiException.conflict("Narrative is " + c.getStatus());
        }
        return c;
    }

    /** DRAFT; a HELD narrative may be rejected but never approved until it is released or rewritten. */
    private ProposalCommentary loadReviewable(Long id, boolean approve) {
        ProposalCommentary c = loadNarrative(id);
        if (HELD.equals(c.getStatus())) {
            if (approve) {
                throw ApiException.conflict("Narrative is HELD: it failed " + holdNames(c) + "; a named person "
                        + "releases it (with a reason) or rewrites it before it can be approved");
            }
            return c;
        }
        if (!"DRAFT".equals(c.getStatus())) throw ApiException.conflict("Narrative is " + c.getStatus());
        return c;
    }

    private String holdNames(ProposalCommentary c) {
        if (c.getHoldReasons() == null) return "a check";
        List<String> names = new ArrayList<>();
        for (Map<String, Object> h : readJson(c.getHoldReasons(), new TypeReference<List<Map<String, Object>>>() { })) {
            names.add(String.valueOf(h.get("check")));
        }
        return names.isEmpty() ? "a check" : HumanText.list(names);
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

    /** Theme A4: whoever overrode a hold cannot also approve the text they let through. */
    private static void checkReleaser(ProposalCommentary c, String actor, boolean approve) {
        if (approve && c.getReleasedBy() != null && actor.equalsIgnoreCase(c.getReleasedBy())) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' released this held narrative over the checks it "
                    + "failed; a different person approves it");
        }
    }

    // ------------------------------------------------------------------ Theme A3: versions and redline

    private AiCamNarrativeVersion aiDraftVersion(ProposalCommentary c, String author) {
        AiCamNarrativeVersion v = new AiCamNarrativeVersion();
        v.setNarrativeId(c.getId());
        v.setMemoId(c.getMemoId());
        v.setVersionNo(1);
        v.setSource(AiCamNarrativeVersion.AI_DRAFT);
        v.setContent(c.getNarrative());
        v.setContentSha256(FiguresPackageService.sha256(c.getNarrative()));
        v.setAuthor(author);
        v.setAuthorKind(c.isLlmDrafted() ? "AI" : "SYSTEM");
        v.setModelCalled(c.isLlmDrafted());
        v.setModuleVersionNo(1);
        v.setFlaggedCount(c.getFlaggedCount());
        return v;
    }

    private static String modelIdentityAuthor() {
        return "ai-cam";
    }

    /** A row imported before versioning existed gets its version 1 the first time a person edits it. */
    private void ensureDraftVersion(ProposalCommentary c) {
        if (versions == null || !versions.findByNarrativeIdOrderByVersionNoAsc(c.getId()).isEmpty()) return;
        AiCamNarrativeVersion v = aiDraftVersion(c, modelIdentityAuthor());
        if (c.getEditedBy() != null) {
            // edited in place before this release: the AI draft is gone, and the record says so
            v.setSource("LEGACY_EDITED");
            v.setAuthor(c.getEditedBy());
            v.setAuthorKind("HUMAN");
            v.setReason("edited before versioning existed; the AI draft was overwritten and is not recoverable");
            v.setModelCalled(null);
        }
        versions.save(v);
    }

    private int nextVersionNo(Long id) {
        if (versions == null) return 0;
        List<AiCamNarrativeVersion> vs = versions.findByNarrativeIdOrderByVersionNoAsc(id);
        return vs.isEmpty() ? 1 : vs.get(vs.size() - 1).getVersionNo() + 1;
    }

    public List<AiCamDtos.NarrativeVersionView> narrativeVersions(Long id) {
        return tx.execute(st -> {
            ProposalCommentary c = commentary.findById(id).orElseThrow(() -> ApiException.notFound("No narrative " + id));
            if (!SOURCE_AICAM.equals(c.getSource())) throw ApiException.conflict("not an AI CAM narrative");
            List<AiCamDtos.NarrativeVersionView> out = new ArrayList<>();
            for (AiCamNarrativeVersion v : versions == null ? List.<AiCamNarrativeVersion>of()
                    : versions.findByNarrativeIdOrderByVersionNoAsc(id)) {
                out.add(new AiCamDtos.NarrativeVersionView(v.getVersionNo(), v.getSource(), v.getAuthor(),
                        v.getAuthorKind(), v.getReason(), v.getModelCalled(), v.getModuleVersionNo(),
                        v.getFlaggedCount(), v.getContentSha256(), v.getCreatedAt(),
                        HELD.equals(c.getStatus()) && AiCamNarrativeVersion.AI_DRAFT.equals(v.getSource())
                                ? null : v.getContent()));
            }
            return out;
        });
    }

    /**
     * The inline redline: the AI draft (version 1) against the current text, word by word, each kept or inserted
     * run attributed to who wrote it. Read-only; the advisory disclaimer travels with it.
     */
    public AiCamDtos.RedlineView redline(Long id) {
        return tx.execute(st -> {
            ProposalCommentary c = commentary.findById(id).orElseThrow(() -> ApiException.notFound("No narrative " + id));
            if (!SOURCE_AICAM.equals(c.getSource())) throw ApiException.conflict("not an AI CAM narrative");
            if (HELD.equals(c.getStatus())) {
                throw ApiException.conflict("Narrative is HELD: its text is not presented as drafted text until a "
                        + "named person releases or rewrites it");
            }
            List<AiCamNarrativeVersion> vs = versions == null ? List.of()
                    : versions.findByNarrativeIdOrderByVersionNoAsc(id);
            List<WordRedline.Version> chain = new ArrayList<>();
            if (vs.isEmpty()) {
                chain.add(new WordRedline.Version(modelIdentityAuthor(), c.getNarrative()));
            } else {
                for (AiCamNarrativeVersion v : vs) chain.add(new WordRedline.Version(v.getAuthor(), v.getContent()));
            }
            String aiAuthor = chain.get(0).author();
            List<WordRedline.Segment> segs = WordRedline.redline(chain);
            int kept = 0;
            int added = 0;
            int removed = 0;
            java.util.TreeSet<String> people = new java.util.TreeSet<>();
            for (WordRedline.Segment s : segs) {
                int w = WordRedline.words(s.text());
                switch (s.op()) {
                    case "EQUAL" -> kept += w;
                    case "INSERT" -> {
                        added += w;
                        if (s.author() != null) people.add(s.author());
                    }
                    default -> removed += w;
                }
            }
            return new AiCamDtos.RedlineView(id, c.getSection(), c.getModuleSectionName(), c.getStatus(), chain.size(),
                    aiAuthor, segs, kept, added, removed, List.copyOf(people), ADVISORY_DISCLAIMER);
        });
    }

    // ------------------------------------------------------------------ Theme A2: evidence and the viewer

    /**
     * The evidence behind one AI CAM narrative: every figure in the section the module drafted, with the facts it
     * rests on and their anchors (document, page, paragraph), each document named as the deal's own CPS document
     * so the viewer can open it at the cited page. Figures of record are CPS's; an anchor to the CPS package says
     * so rather than pointing at a page.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> evidence(Long id, String actorHeader) {
        ProposalCommentary c = tx.execute(st -> commentary.findById(id).orElseThrow(() ->
                ApiException.notFound("No narrative " + id)));
        if (!SOURCE_AICAM.equals(c.getSource())) throw ApiException.conflict("not an AI CAM narrative");
        AiCamMemo memo = tx.execute(st -> memos.findById(c.getMemoId()).orElseThrow(() -> ApiException.notFound("memo")));
        String actor = actorHeader == null || actorHeader.isBlank() ? memo.getRequestedBy() : actorHeader.strip();
        Map<String, Object> ev = module.evidence(memo.getModuleRunId(), c.getSection(), actor);
        Map<String, Map<String, Object>> byModuleDoc = new LinkedHashMap<>();
        List<Map<String, Object>> docs = memo.getDocumentsJson() == null ? List.of()
                : readJson(memo.getDocumentsJson(), new TypeReference<List<Map<String, Object>>>() { });
        for (Map<String, Object> d : docs) {
            if (d.get("moduleDocumentId") != null) byModuleDoc.put(String.valueOf(d.get("moduleDocumentId")), d);
        }
        List<Map<String, Object>> figuresOut = new ArrayList<>();
        int anchoredToPage = 0;
        int anchoredToPackage = 0;
        if (ev.get("blocks") instanceof List<?> blocks) {
            for (Object b : blocks) {
                if (!(b instanceof Map<?, ?> block)) continue;
                List<Object> cits = block.get("citations") instanceof List<?> l ? (List<Object>) l : List.of();
                for (Object o : cits) {
                    if (!(o instanceof Map<?, ?> cit)) continue;
                    Map<String, Object> f = new LinkedHashMap<>();
                    f.put("subject", block.get("subject_name"));
                    f.put("figure", cit.get("figure"));
                    f.put("kind", cit.get("kind"));
                    List<Map<String, Object>> anchors = new ArrayList<>();
                    if (cit.get("anchors") instanceof List<?> al) {
                        for (Object ao : al) {
                            if (!(ao instanceof Map<?, ?> a)) continue;
                            Map<String, Object> an = new LinkedHashMap<>();
                            String kind = String.valueOf(a.get("kind"));
                            an.put("kind", "cps".equals(kind) ? "CPS_FIGURES_PACKAGE" : "DOCUMENT");
                            an.put("page", a.get("page"));
                            an.put("pageLabel", a.get("page_label"));
                            an.put("paragraph", a.get("paragraph"));
                            an.put("quote", a.get("quote"));
                            an.put("label", a.get("label"));
                            Map<String, Object> cps = byModuleDoc.get(String.valueOf(a.get("doc_id")));
                            if (cps != null) {
                                an.put("cpsDocumentId", cps.get("cpsDocumentId"));
                                an.put("fileName", cps.get("fileName"));
                            } else {
                                an.put("cpsDocumentId", null);
                                an.put("fileName", a.get("filename"));
                            }
                            if ("cps".equals(kind)) anchoredToPackage++;
                            else if (a.get("page") != null) anchoredToPage++;
                            anchors.add(an);
                        }
                    }
                    f.put("anchors", anchors);
                    if ("derived".equals(cit.get("kind"))) f.put("derivations", cit.get("derivations"));
                    if ("unattributed".equals(cit.get("kind"))) f.put("inSources", cit.get("in_sources"));
                    figuresOut.add(f);
                }
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("narrativeId", id);
        out.put("section", c.getSection());
        out.put("sectionName", c.getModuleSectionName());
        out.put("moduleRunId", memo.getModuleRunId());
        out.put("figures", figuresOut);
        out.put("anchoredToPage", anchoredToPage);
        out.put("anchoredToPackage", anchoredToPackage);
        out.put("documents", docs);
        out.put("statement", "Each figure is traced to the facts AI CAM drafted it from: a page and paragraph of the "
                + "deal's own document where its quote was located, or CPS's figures package for a figure of record "
                + "(quoted verbatim, never recomputed). A figure with no anchor was not located; none is guessed.");
        return out;
    }

    /** The bytes of one of the deal's documents this memo sent to AI CAM, from origination's document store. */
    @SuppressWarnings("unchecked")
    public DocumentBytes documentFile(String ref, Long memoId, Long cpsDocumentId, String actorHeader) {
        AiCamMemo memo = load(ref, memoId);
        String actor = actorHeader == null || actorHeader.isBlank() ? "system.decision-service" : actorHeader.strip();
        List<Map<String, Object>> docs = memo.getDocumentsJson() == null ? List.of()
                : readJson(memo.getDocumentsJson(), new TypeReference<List<Map<String, Object>>>() { });
        for (Map<String, Object> d : docs) {
            if (d.get("cpsDocumentId") instanceof Number n && n.longValue() == cpsDocumentId
                    && d.get("storedDocId") instanceof Number s) {
                byte[] bytes = sources.storedBytes(s.longValue(), actor);
                String name = String.valueOf(d.get("fileName"));
                String type = name.toLowerCase(java.util.Locale.ROOT).endsWith(".pdf") ? "application/pdf"
                        : "application/octet-stream";
                return new DocumentBytes(name, type, bytes);
            }
        }
        throw ApiException.notFound("memo " + memoId + " sent no document " + cpsDocumentId + " to AI CAM");
    }

    public record DocumentBytes(String fileName, String contentType, byte[] content) {
    }

    // ------------------------------------------------------------------ Theme A6: export

    /**
     * AI CAM's own Word or PDF export of the memo: its draft banner (kept until the memo is signed, which CPS does
     * not do on the module's side — the credit decision is CPS's record), and its provenance line, which names the
     * memo version and the template version. Refused while any section is HELD: held text is not presented as
     * drafted text, in a file least of all.
     */
    @SuppressWarnings("unchecked")
    public DocumentBytes export(String ref, Long id, String format, String actorHeader) {
        String actor = requireActor(actorHeader, "a memo export is a named person's act, recorded");
        String fmt = "pdf".equalsIgnoreCase(format) ? "pdf" : "docx".equalsIgnoreCase(format) ? "docx" : null;
        if (fmt == null) throw ApiException.badRequest("format is docx or pdf");
        AiCamMemo m = load(ref, id);
        if (!Set.of("READY", "SUPERSEDED").contains(m.getStatus()) || m.getModuleCamId() == null) {
            throw ApiException.conflict("Memo is " + m.getStatus() + "; only a drafted memo is exported");
        }
        List<ProposalCommentary> rows = tx.execute(st -> commentary.findByMemoIdOrderByModuleSectionOrderAsc(id));
        List<String> held = rows.stream().filter(r -> HELD.equals(r.getStatus()))
                .map(ProposalCommentary::getModuleSectionName).toList();
        if (!held.isEmpty()) {
            throw ApiException.conflict("Memo has HELD section(s): " + HumanText.list(held) + "; release or rewrite "
                    + "them before exporting — held text is not presented as drafted text");
        }
        Map<String, Object> cam = module.camAsReviewer(m.getModuleCamId(), actor);
        byte[] bytes = module.export(m.getModuleCamId(), fmt, actor);
        String sha = java.util.HexFormat.of().formatHex(sha256Bytes(bytes));
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("memoId", id);
        d.put("moduleCamId", m.getModuleCamId());
        d.put("format", fmt);
        d.put("bytes", bytes.length);
        d.put("sha256", sha);
        d.put("memoVersion", cam.get("memo_version"));
        d.put("templateKey", m.getTemplateKey());
        d.put("templateVersion", cam.get("template_version") != null ? cam.get("template_version") : m.getTemplateVersion());
        d.put("moduleStatus", cam.get("status"));
        d.put("draftBanner", !"final".equals(cam.get("status")));
        d.put("packageSha256", m.getPackageSha256());
        tx.executeWithoutResult(st -> audit.human(actor, "AICAM_MEMO_EXPORTED", "Application", ref,
                "Exported AI CAM memo #" + id + " as " + fmt.toUpperCase(java.util.Locale.ROOT) + " (memo version v"
                        + cam.get("memo_version") + ", template " + m.getTemplateKey()
                        + (d.get("templateVersion") == null ? "" : " v" + d.get("templateVersion"))
                        + "); advisory draft, banner kept until signed", d));
        String name = "AI-CAM-memo-" + ref + "-" + id + "-v" + cam.get("memo_version") + "." + fmt;
        return new DocumentBytes(name, "pdf".equals(fmt) ? "application/pdf"
                : "application/vnd.openxmlformats-officedocument.wordprocessingml.document", bytes);
    }

    private static byte[] sha256Bytes(byte[] b) {
        try {
            return java.security.MessageDigest.getInstance("SHA-256").digest(b);
        } catch (Exception e) {
            throw new IllegalStateException(e);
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
            AiCamMemo latest = all.stream().filter(m -> !"CANCELLED".equals(m.getStatus()) && !NEEDS_INFORMATION.equals(m.getStatus())).findFirst().orElse(null);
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
        int heldCount = 0;
        int cpsOnly = 0;
        if (withSections) {
            sections = new ArrayList<>();
            List<FigureSection> figs = readJson(m.getFigureSections(), new TypeReference<List<FigureSection>>() { });
            Map<String, FigureSection> byKey = new LinkedHashMap<>();
            for (FigureSection f : figs) byKey.put(f.key(), f);
            Map<String, ProposalCommentary> rowsByCode = new HashMap<>();
            Map<Long, Integer> versionCounts = new HashMap<>();
            if (m.getId() != null) {
                List<ProposalCommentary> rows = tx.execute(st -> commentary.findByMemoIdOrderByModuleSectionOrderAsc(m.getId()));
                for (ProposalCommentary c : rows) rowsByCode.put(c.getSection(), c);
                if (versions != null) {
                    tx.executeWithoutResult(st -> {
                        for (ProposalCommentary c : rows) {
                            versionCounts.put(c.getId(), versions.findByNarrativeIdOrderByVersionNoAsc(c.getId()).size());
                        }
                    });
                }
            }
            for (PlanRow p : planRows(m)) {
                ProposalCommentary c = rowsByCode.get(p.code());
                String chip = switch (p.treatment()) {
                    case "CPS_FIGURES" -> "CPS_FIGURES";
                    case "NARRATIVE" -> "AICAM_NARRATIVE";
                    default -> "NOT_IMPORTED";
                };
                boolean held = c != null && HELD.equals(c.getStatus());
                if (held) heldCount++;
                List<Map<String, Object>> holds = c == null || c.getHoldReasons() == null ? null
                        : readJson(c.getHoldReasons(), new TypeReference<List<Map<String, Object>>>() { });
                sections.add(new MemoSection(p.code(), p.name(), p.part(), p.order(), p.treatment(), chip,
                        null, p.skip() ? p.reason() : null, c == null ? null : c.getId(),
                        c == null ? null : c.getStatus(), c == null ? null : c.isLlmDrafted(),
                        c == null ? null : c.getFlaggedCount(),
                        p.cpsFigureSection() == null ? null : byKey.get(p.cpsFigureSection()),
                        "NOT_IMPORTED".equals(p.treatment()) ? p.reason() : null,
                        c == null ? null : held, holds,
                        c == null ? null : NarrativeHolds.notProvided(c.getNarrative()),
                        c == null ? null : versionCounts.get(c.getId()), c == null ? null : c.getEditedBy()));
            }
            for (FigureSection f : figs) {
                if (f.replacesModuleSection() == null) {
                    cpsOnly++;
                    sections.add(new MemoSection(f.key(), f.title(), f.part(), f.order(), "CPS_FIGURES", "CPS_FIGURES",
                            null, null, null, null, null, null, f, null, null, null, null, null, null));
                }
            }
        }
        String statement = switch (m.getStatus()) {
            case "READY", "SUPERSEDED" -> "AI CAM drafted " + nz(m.getImportedCount()) + " narrative section(s) "
                    + (m.isModelCalled() ? "drafted by a model" : "with its offline composer — no model was called")
                    + " around CPS figures package " + short12(m.getPackageSha256()) + "; "
                    + nz(m.getRenderedByCpsCount()) + " figure section(s)"
                    + (withSections ? " and " + cpsOnly + " CPS-only section(s)" : "") + " are CPS's own "
                    + "deterministic render."
                    + (heldCount > 0 ? " " + heldCount + " section(s) are HELD for failing a check and are not "
                    + "presented as drafted text until a named person releases or rewrites them." : "")
                    + " Each narrative section is advisory until a named person other than "
                    + m.getRequestedBy() + " approves it.";
            case "DRAFTING" -> "AI CAM is drafting the narrative around CPS figures package "
                    + short12(m.getPackageSha256()) + ". Nothing is imported until the run completes.";
            case "FAILED" -> "The AI CAM run failed; nothing was imported. The built-in drafter is available as the fallback.";
            case NEEDS_INFORMATION -> "AI CAM did not draft: the format requires documents this case does not hold. "
                    + "Supply them, or a named person proceeds with the gaps disclosed. Nothing was estimated.";
            default -> "This memo was " + m.getStatus().toLowerCase() + "; nothing from it reaches a proposal.";
        };
        Map<String, Object> derivation = m.getDerivation() == null ? null
                : readJson(m.getDerivation(), new TypeReference<Map<String, Object>>() { });
        List<Map<String, Object>> documents = m.getDocumentsJson() == null ? null
                : readJson(m.getDocumentsJson(), new TypeReference<List<Map<String, Object>>>() { });
        Map<String, Object> missing = m.getMissingInformation() == null ? null
                : readJson(m.getMissingInformation(), new TypeReference<Map<String, Object>>() { });
        return new MemoView(m.getId(), m.getApplicationReference(), m.getStatus(), m.getRequestedBy(),
                m.getRequestedAt(), m.getReadyAt(), m.getTemplateKey(), m.getModuleCaseId(), m.getModuleRunId(),
                m.getModuleCamId(), m.getModuleRunStatus(), m.getModuleModelIdentity(), m.isModelCalled(),
                m.isAdvisory(), m.getPackageSha256(), m.getFiguresSha256(), m.getPackageTextSha256(),
                m.getImportedCount(), m.getRenderedByCpsCount(), m.getNotImportedCount(), m.getFlaggedTotal(),
                m.getModuleGaps(), m.getWarnings(), m.getError(), m.getClosedBy(), m.getClosedAt(), sections,
                statement, current, currencyError, pollError,
                m.getRequestType(), m.getRequestTypeBasis(), m.getRelationship(), m.getIndustryCode(), derivation,
                m.getTemplateVersion(), m.getTemplateBasis(), documents, m.getProceedWithGaps(),
                m.getGapsAcknowledgedBy(), m.getGapsReason(), missing, withSections ? heldCount : null);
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
