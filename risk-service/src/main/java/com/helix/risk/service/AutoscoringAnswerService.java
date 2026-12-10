package com.helix.risk.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.risk.client.AutoscoringClient;
import com.helix.risk.client.AutoscoringMapClient;
import com.helix.risk.client.AutoscoringMapClient.AutoscoringMap;
import com.helix.risk.client.ModelDefinitionClient.ResolvedModel;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.OriginationClient.DealDocumentDto;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.ModelDtos.AutoscoringRunView;
import com.helix.risk.dto.ModelDtos.AutoscoringStatus;
import com.helix.risk.dto.ModelDtos.ModelView;
import com.helix.risk.entity.AutoscoringRun;
import com.helix.risk.model.AutoscoringAnswers;
import com.helix.risk.model.AutoscoringAnswers.ModuleAnswer;
import com.helix.risk.model.AutoscoringAnswers.ModuleRun;
import com.helix.risk.model.AutoscoringAnswers.QuestionMap;
import com.helix.risk.model.AutoscoringAnswers.Reason;
import com.helix.risk.model.AutoscoringAnswers.Status;
import com.helix.risk.model.ModelDefs;
import com.helix.risk.repo.AutoscoringRunRepository;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * {@code /model/suggest} with Auto-scoring answering the mapped questions (module step 3a).
 *
 * <h2>Decisions this carries out</h2>
 * <ul>
 *   <li><b>Answers only.</b> The module supplies per-question answers with evidence; a named human
 *       adopts each one, and Helix's deterministic rating engine stays the grade of record. Nothing the
 *       module computes as a rating, grade or PD is requested or read.</li>
 *   <li><b>Built-in as the labelled offline fallback, per question.</b> A question the governed
 *       {@code AUTOSCORING_MAP} does not map, a mapped one the module did not answer, and every mapped
 *       one when the module is down, are recommended by the built-in heuristic — {@code HEURISTIC} rows
 *       with origin {@code BUILT_IN}, the reason on the row, the run and the screen, SYSTEM /
 *       modelCall=false. {@code /model/suggest} never 502s for a module outage.</li>
 * </ul>
 *
 * <h2>Why this is a separate, NON-transactional service</h2>
 * <p>risk-service runs SQLite with a one-connection pool, and with a live model the module can take
 * minutes. So the order is: credit inputs and the AI off-switch (403 before anything), a short
 * transaction that pins the instance and refuses a CONFIRMED one (409, before any module call), the
 * definition, the map and the deal's documents, then the module call — holding NO database connection
 * — and only then the short {@link ModelEngine#suggest(String, String, CreditInputsDto, ResolvedModel,
 * AutoscoringAnswers, ModelEngine.SuggestTarget)} transaction that writes the recommendations.</p>
 *
 * <h2>What is sent</h2>
 * <p>The deal's origination documents whose classified type the map's {@code docTypeMap} names, with
 * text, classification not awaiting review (unless verified), and not a duplicate by hash. Text is sent
 * as it is held: split on form feeds where origination recorded page breaks, otherwise in chunks of
 * about {@value #CHUNK_CHARS} characters at paragraph and sentence boundaries, labelled chunks — so a
 * citation names "chunk n", never a page number nobody recorded. No document reporting date is known
 * to CPS today, so none is sent, and the module flags each answer citing such a document
 * ({@code recency_unverified}). Identity documents are never sent (the map validator refuses them).</p>
 */
@Service
public class AutoscoringAnswerService {

    /** Target chunk size: Call A keeps at most twelve items per page, so one huge page starves it. */
    static final int CHUNK_CHARS = 3_000;
    /** origination's extraction cap; a document at exactly this length was cut. */
    static final int ORIGINATION_TEXT_CAP = 40_000;
    private static final Pattern SHA256 = Pattern.compile("^[0-9a-f]{64}$");
    private static final Pattern REFERENCE = Pattern.compile("^[A-Za-z0-9._-]{1,40}$");
    private static final Pattern ENTITY_REF = Pattern.compile("^[A-Za-z0-9._-]{1,60}$");
    private static final Pattern REQUESTER = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._@-]{0,79}$");

    private final OriginationClient origination;
    private final AiGovernanceClient governance;
    private final ModelEngine engine;
    private final AutoscoringMapClient maps;
    private final AutoscoringClient module;
    private final AutoscoringRunRepository runs;
    private final ObjectMapper json;

    public AutoscoringAnswerService(OriginationClient origination, AiGovernanceClient governance,
                                    ModelEngine engine, AutoscoringMapClient maps, AutoscoringClient module,
                                    AutoscoringRunRepository runs, ObjectMapper json) {
        this.origination = origination;
        this.governance = governance;
        this.engine = engine;
        this.maps = maps;
        this.module = module;
        this.runs = runs;
        this.json = json;
    }

    // ------------------------------------------------------------------ suggest

    public ModelView suggest(String reference, String actor) {
        CreditInputsDto in = origination.creditInputs(reference);
        if (in == null) throw ApiException.notFound("No credit inputs for " + reference);
        // The off-switch first: a disabled capability is refused before any instance, map or module.
        governance.enforce(AiCapability.MODEL_SCORING, in.jurisdiction());
        ModelEngine.SuggestTarget target = engine.suggestTarget(reference);
        ResolvedModel rm = engine.resolveDefinition(target);
        AutoscoringAnswers answers = obtain(reference, actor, in, rm);
        return engine.suggest(reference, actor, in, rm, answers, target);
    }

    /**
     * What Auto-scoring says about the definition's mapped questions. HTTP only; never throws for a
     * map, document or module problem — each becomes the built-in fallback's recorded reason.
     */
    AutoscoringAnswers obtain(String reference, String actor, CreditInputsDto in, ResolvedModel rm) {
        AutoscoringAnswers none = AutoscoringAnswers.notMapped(rm.recordKey(), rm.version());
        AutoscoringMapClient.Lookup lookup = maps.resolve(rm.recordKey(), in.jurisdiction());
        if (lookup.unavailable()) {
            return notConsulted(rm, null, Map.of(), Map.of(), List.of(), List.of(),
                    AutoscoringAnswers.reason(Reason.MAPPING_UNAVAILABLE, lookup.message()));
        }
        if (!lookup.present()) return none;
        AutoscoringMap map = lookup.map();
        AutoscoringAnswers.MapRef ref = new AutoscoringAnswers.MapRef(map.recordKey(), map.version(),
                map.jurisdiction(), map.moduleModel());

        ModelDefs.Def def = ModelDefs.parse(rm.payload());
        Map<String, QuestionMap> eligible = new LinkedHashMap<>();
        Map<String, String> ineligible = new LinkedHashMap<>();
        for (var e : map.questions().entrySet()) {
            ModelDefs.Question q = def.question(e.getKey());
            String why = ineligibility(q);
            if (why == null) eligible.put(e.getKey(), e.getValue());
            else ineligible.put(e.getKey(), why);
        }
        if (!map.enabled()) {
            return notConsulted(rm, ref, eligible, ineligible, List.of(), List.of(), Reason.MAPPING_DISABLED);
        }
        if (eligible.isEmpty()) {
            return notConsulted(rm, ref, eligible, ineligible, List.of(), List.of(), Reason.NO_MAPPED_QUESTIONS);
        }

        List<DealDocumentDto> docs;
        try {
            docs = origination.documents(reference);
        } catch (ApiException e) {
            return notConsulted(rm, ref, eligible, ineligible, List.of(), List.of(),
                    AutoscoringAnswers.reason(Reason.DOCUMENTS_UNAVAILABLE, e.getMessage()));
        }
        List<Map<String, Object>> sent = new ArrayList<>();
        List<Map<String, Object>> withheld = new ArrayList<>();
        List<Map<String, Object>> packageDocs = new ArrayList<>();
        Map<String, String> basisByDoc = new LinkedHashMap<>();
        Set<String> seenSha = new HashSet<>();
        List<DealDocumentDto> ordered = new ArrayList<>(docs);
        ordered.sort(Comparator.comparing(d -> d.id() == null ? Long.MAX_VALUE : d.id()));
        for (DealDocumentDto d : ordered) {
            String type = d.classifiedType();
            String text = d.extractedText();
            String why = null;
            if (text == null || text.isBlank()) why = "NO_EXTRACTED_TEXT";
            else if (type == null || !map.docTypeMap().containsKey(type)) why = "NO_DOC_TYPE_MAPPING";
            else if (Boolean.TRUE.equals(d.needsReview()) && !Boolean.TRUE.equals(d.verified())) {
                why = "UNVERIFIED_CLASSIFICATION";
            } else if (d.sha256() != null && !seenSha.add(d.sha256())) why = "DUPLICATE";
            if (why != null) {
                withheld.add(docEntry(d, null, why, null, 0));
                continue;
            }
            boolean paged = text.indexOf('\f') >= 0;
            List<Map<String, Object>> pages = paged ? formFeedPages(text, Boolean.TRUE.equals(d.ocrUsed()))
                    : chunkPages(text, Boolean.TRUE.equals(d.ocrUsed()));
            if (pages.isEmpty()) {
                withheld.add(docEntry(d, null, "NO_EXTRACTED_TEXT", null, 0));
                continue;
            }
            String cpsId = String.valueOf(d.id());
            String basis = paged ? "page" : "chunk";
            basisByDoc.put(cpsId, basis);
            sent.add(docEntry(d, map.docTypeMap().get(type), null, basis, pages.size()));
            Map<String, Object> pd = new LinkedHashMap<>();
            pd.put("cps_document_id", cpsId);
            pd.put("doc_type", map.docTypeMap().get(type));
            pd.put("filename", d.fileName() == null || d.fileName().isBlank() ? "document-" + cpsId : d.fileName());
            String sha = d.sha256() == null ? null : d.sha256().toLowerCase(Locale.ROOT);
            if (sha != null && SHA256.matcher(sha).matches()) pd.put("sha256", sha);
            pd.put("pages", pages);
            packageDocs.add(pd);
        }
        if (packageDocs.isEmpty()) {
            return notConsulted(rm, ref, eligible, ineligible, sent, withheld, Reason.NO_DOCUMENTS);
        }

        Map<String, Object> pkg = new LinkedHashMap<>();
        pkg.put("cps_reference", REFERENCE.matcher(reference).matches() ? reference : reference.replaceAll("[^A-Za-z0-9._-]", "-"));
        if (in.counterpartyRef() != null && ENTITY_REF.matcher(in.counterpartyRef()).matches()) {
            pkg.put("entity_ref", in.counterpartyRef());
        }
        pkg.put("model_code", map.moduleModel());
        pkg.put("borrower_name", in.counterpartyName() == null || in.counterpartyName().isBlank()
                ? reference : in.counterpartyName());
        if (in.sector() != null && !in.sector().isBlank()) pkg.put("industry", in.sector());
        pkg.put("assessment_date", LocalDate.now(ZoneOffset.UTC).toString());
        if (actor != null && REQUESTER.matcher(actor).matches()) pkg.put("requested_by", actor);
        pkg.put("parameters", new ArrayList<>(new LinkedHashSet<>(
                eligible.values().stream().map(QuestionMap::parameter).toList())));
        pkg.put("documents", packageDocs);

        Map<String, Object> body;
        try {
            body = module.answers(pkg);
        } catch (AutoscoringClient.ModuleTimeout e) {
            return failed(rm, ref, eligible, ineligible, sent, withheld, Status.TIMEOUT,
                    AutoscoringAnswers.reason(Reason.MODULE_TIMEOUT, e.getMessage()));
        } catch (AutoscoringClient.ModuleUnreachable e) {
            return failed(rm, ref, eligible, ineligible, sent, withheld, Status.UNREACHABLE,
                    AutoscoringAnswers.reason(Reason.MODULE_UNREACHABLE, e.getMessage()));
        } catch (AutoscoringClient.ModuleRefused e) {
            return failed(rm, ref, eligible, ineligible, sent, withheld, Status.REFUSED,
                    AutoscoringAnswers.reason(Reason.MODULE_REFUSED, e.getMessage()));
        }
        return consulted(rm, ref, eligible, ineligible, sent, withheld, basisByDoc, body);
    }

    /** Why a mapped key cannot take a module answer on THIS definition, or null when it can. */
    private static String ineligibility(ModelDefs.Question q) {
        if (q == null) return "the definition does not declare this question";
        if (q.source() != null && q.source().isModule()) return "module-sourced (a CPS figure of record)";
        if (q.iterative()) return "iterative";
        if (!q.dropdown()) return "not a dropdown";
        if (!q.scored()) return "not scored";
        if (q.weight() <= 0) return "carries no weight";
        return null;
    }

    private static AutoscoringAnswers notConsulted(ResolvedModel rm, AutoscoringAnswers.MapRef ref,
                                                   Map<String, QuestionMap> eligible, Map<String, String> ineligible,
                                                   List<Map<String, Object>> sent, List<Map<String, Object>> withheld,
                                                   String reason) {
        return new AutoscoringAnswers(Status.NOT_CONSULTED, reason, rm.recordKey(), rm.version(), ref, eligible,
                ineligible, null, null, sent, withheld, null);
    }

    private static AutoscoringAnswers failed(ResolvedModel rm, AutoscoringAnswers.MapRef ref,
                                             Map<String, QuestionMap> eligible, Map<String, String> ineligible,
                                             List<Map<String, Object>> sent, List<Map<String, Object>> withheld,
                                             Status status, String reason) {
        return new AutoscoringAnswers(status, reason, rm.recordKey(), rm.version(), ref, eligible, ineligible,
                null, null, sent, withheld, null);
    }

    @SuppressWarnings("unchecked")
    private static AutoscoringAnswers consulted(ResolvedModel rm, AutoscoringAnswers.MapRef ref,
                                                Map<String, QuestionMap> eligible, Map<String, String> ineligible,
                                                List<Map<String, Object>> sent, List<Map<String, Object>> withheld,
                                                Map<String, String> basisByDoc, Map<String, Object> body) {
        ModuleRun run = new ModuleRun(str(body.get("case_id")), str(body.get("assessment_run_id")),
                str(body.get("extraction_run_id")), str(body.get("assessment_client")),
                Boolean.TRUE.equals(body.get("client_calls_a_model")), Boolean.TRUE.equals(body.get("model_called")),
                Boolean.TRUE.equals(body.get("replayed")), str(body.get("model_code")),
                body.get("model_version") instanceof Number n ? n.intValue() : null, str(body.get("config_hash")),
                body.get("extraction") instanceof Map<?, ?> x ? new LinkedHashMap<>((Map<String, Object>) x) : null);
        Map<String, ModuleAnswer> byParameter = new LinkedHashMap<>();
        if (body.get("answers") instanceof List<?> list) {
            for (Object o : list) {
                if (!(o instanceof Map<?, ?> a) || a.get("parameter_code") == null) continue;
                List<Map<String, Object>> citations = new ArrayList<>();
                int foreign = 0;
                if (a.get("citations") instanceof List<?> cs) {
                    for (Object co : cs) {
                        if (!(co instanceof Map<?, ?> c)) continue;
                        String cpsDoc = str(c.get("cps_document_id"));
                        if (cpsDoc == null || !basisByDoc.containsKey(cpsDoc)) {
                            // A citation naming a document CPS did not send is not evidence about this deal.
                            foreign++;
                            continue;
                        }
                        Map<String, Object> cv = new LinkedHashMap<>();
                        cv.put("evidenceId", c.get("evidence_id"));
                        cv.put("polarity", c.get("polarity"));
                        cv.put("quoteVerified", Boolean.TRUE.equals(c.get("quote_verified")));
                        cv.put("claim", c.get("claim"));
                        cv.put("quote", c.get("quote"));
                        cv.put("docType", c.get("doc_type"));
                        cv.put("sourceTier", c.get("source_tier"));
                        cv.put("observedDate", c.get("observed_date"));
                        cv.put("fileName", c.get("filename"));
                        cv.put("pageNo", c.get("page_no"));
                        cv.put("pageBasis", basisByDoc.get(cpsDoc));
                        cv.put("cpsDocumentId", cpsDoc);
                        citations.add(cv);
                    }
                }
                String parameter = String.valueOf(a.get("parameter_code"));
                byParameter.put(parameter, new ModuleAnswer(parameter, str(a.get("kind")), str(a.get("state")),
                        str(a.get("option_code")), str(a.get("option_description")), str(a.get("rationale")),
                        a.get("confidence") instanceof Number n ? n.doubleValue() : null,
                        Boolean.TRUE.equals(a.get("model_called")), citations, strings(a.get("failures")),
                        strings(a.get("review_reasons")), foreign));
            }
        }
        return new AutoscoringAnswers(Status.CONSULTED, null, rm.recordKey(), rm.version(), ref, eligible,
                ineligible, run, byParameter, sent, withheld, str(body.get("package_sha256")));
    }

    // ------------------------------------------------------------------ documents

    private static Map<String, Object> docEntry(DealDocumentDto d, String moduleDocType, String withheldReason,
                                                String basis, int units) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("cpsDocumentId", d.id());
        m.put("fileName", d.fileName());
        m.put("classifiedType", d.classifiedType());
        if (withheldReason != null) {
            m.put("reason", withheldReason);
        } else {
            m.put("moduleDocType", moduleDocType);
            m.put("pageBasis", basis);
            m.put("units", units);
            m.put("textChars", d.extractedText() == null ? 0 : d.extractedText().length());
            // origination keeps at most 40,000 characters: a document at the cap was cut, so the module
            // saw only its beginning, and an answer resting on it says so on the screen.
            m.put("textTruncated", d.extractedText() != null
                    && d.extractedText().length() >= ORIGINATION_TEXT_CAP);
        }
        return m;
    }

    /** Real page breaks: page numbers kept, blank pages skipped. */
    static List<Map<String, Object>> formFeedPages(String text, boolean ocr) {
        List<Map<String, Object>> pages = new ArrayList<>();
        String[] parts = text.split("\f", -1);
        for (int i = 0; i < parts.length; i++) {
            if (parts[i].isBlank()) continue;
            pages.add(page(i + 1, parts[i].strip(), ocr));
        }
        return pages;
    }

    /** No page breaks: chunks of about CHUNK_CHARS at paragraph, then sentence, boundaries. */
    static List<Map<String, Object>> chunkPages(String text, boolean ocr) {
        List<String> chunks = chunks(text, CHUNK_CHARS);
        List<Map<String, Object>> pages = new ArrayList<>();
        for (int i = 0; i < chunks.size(); i++) pages.add(page(i + 1, chunks.get(i), ocr));
        return pages;
    }

    static List<String> chunks(String text, int target) {
        List<String> out = new ArrayList<>();
        StringBuilder cur = new StringBuilder();
        for (String para : text.split("\\n\\s*\\n")) {
            String p = para.strip();
            if (p.isEmpty()) continue;
            if (p.length() <= target) {
                append(out, cur, p, "\n\n", target);
                continue;
            }
            for (String sentence : p.split("(?<=[.!?])\\s+")) {
                String s = sentence.strip();
                if (s.isEmpty()) continue;
                while (s.length() > target) {      // one enormous "sentence": cut it
                    append(out, cur, s.substring(0, target), " ", target);
                    s = s.substring(target);
                }
                append(out, cur, s, " ", target);
            }
        }
        if (cur.length() > 0) out.add(cur.toString());
        return out;
    }

    private static void append(List<String> out, StringBuilder cur, String piece, String sep, int target) {
        if (cur.length() > 0 && cur.length() + sep.length() + piece.length() > target) {
            out.add(cur.toString());
            cur.setLength(0);
        }
        if (cur.length() > 0) cur.append(sep);
        cur.append(piece);
    }

    private static Map<String, Object> page(int no, String text, boolean ocr) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("page_no", no);
        p.put("text", text);
        if (ocr) {
            p.put("source", "ocr");
            p.put("ocr_provider", "cps-origination");
        }
        return p;
    }

    // ------------------------------------------------------------------ status / runs

    public AutoscoringStatus status() {
        AutoscoringClient.Health h = module.health();
        boolean available = h.up() && h.embedded() && h.answersEndpoint() != null;
        boolean answerable = available && h.assessmentClient() != null;
        String message;
        if (answerable) {
            message = "Auto-scoring answers the mapped questions; the built-in heuristic covers the rest.";
        } else if (available) {
            message = "Auto-scoring is running but has no assessment client, so it cannot answer. The built-in "
                    + "heuristic is the labelled offline fallback (BUILT_IN, SYSTEM, no model call).";
        } else if (h.up()) {
            message = "Auto-scoring is running but not in CPS embedded mode, or without the answers endpoint. "
                    + "The built-in heuristic is the labelled offline fallback (BUILT_IN, SYSTEM, no model call).";
        } else {
            message = "Auto-scoring is not reachable. The built-in heuristic is the labelled offline fallback "
                    + "(BUILT_IN, SYSTEM, no model call).";
        }
        return new AutoscoringStatus("autoscoring", available, answerable,
                available ? "AUTOSCORING" : "BUILT_IN_FALLBACK", h.assessmentClient(), h.clientCallsAModel(),
                message);
    }

    public List<AutoscoringRunView> runs(String reference) {
        List<AutoscoringRunView> out = new ArrayList<>();
        for (AutoscoringRun r : runs.findByApplicationReferenceOrderByIdDesc(reference)) {
            Map<String, Object> view;
            try {
                view = r.getSnapshot() == null ? null
                        : json.readValue(r.getSnapshot(), new TypeReference<Map<String, Object>>() { });
            } catch (Exception e) {
                view = null;
            }
            out.add(new AutoscoringRunView(r.getId(), r.getApplicationReference(), r.getInstanceId(), r.getModelKey(),
                    r.getModelVersion(), r.getMapRecordKey(), r.getMapVersion(), r.getMapJurisdiction(),
                    r.getModuleModelCode(), r.getModuleCaseId(), r.getModuleAssessmentRunId(),
                    r.getModuleExtractionRunId(), r.getAssessmentClient(), r.isModelCalled(), r.isReplayed(),
                    r.getStatus(), r.getFallbackReason(), r.getPackageSha256(), r.getSnapshot(), r.getSnapshotSha256(),
                    view, r.getAnsweredCount(), r.getFallbackCount(), r.getRecommendationsFromModel(),
                    r.getRequestedBy(), r.isAdvisory(), r.getCreatedAt()));
        }
        return out;
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List<?> l) for (Object x : l) if (x != null) out.add(String.valueOf(x));
        return out;
    }
}
