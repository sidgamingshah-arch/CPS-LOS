package com.helix.origination.reports;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.DocumentText;
import com.helix.common.dms.StoredDocument;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmSafety;
import com.helix.common.llm.PromptFence;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.origination.entity.Collateral;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.CollateralRepository;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Third-party report intelligence (roadmap E2) over the reports Helix already stores — a deal document, or a
 * collateral holding's DMS document: valuation, legal / title search, stock audit, inspection, LIE / project
 * monitoring, another lender's sanction letter. ADVISORY throughout.
 *
 * <h2>Extraction</h2>
 * <p>The stored file is read through the shared document text path page by page (E1: a quarantined or rejected file is
 * never read). The DETERMINISTIC parser ({@link ReportTextParser}) always runs and is the whole answer with provider
 * {@code none} or the {@code report-intel} capability off. When a model is configured it is asked, through
 * {@link LlmClient} (the GovernedLlmClient boundary: egress allow-list, case-data fence, answer screen) with every page
 * fenced by {@link PromptFence#document}, to LOCATE findings; a model finding is kept only when its field is one the
 * report kind has, its page exists, its quote is on that page verbatim and its figure is the one the quote states — and
 * its value is then read from the quote by the deterministic parser, never from the model's own text.</p>
 *
 * <h2>Human gates</h2>
 * <ul>
 *   <li>A finding is CONFIRMED or REJECTED by a named person holding {@code third-party-finding-confirm} who did NOT
 *       run the analysis (403). Confirming moves no figure of record; a confirmed other-lender facility becomes a row
 *       of the deal's multiple-banking record, the only thing a confirmation creates. A valuation is never applied to
 *       the collateral of record (that is the revaluation path's human apply gate).</li>
 *   <li>Stock-audit / inspection observations: OPEN → RESPONDED (a person records the response) → CLOSED by a
 *       DIFFERENT person holding {@code report-observation-close} (or sent back to OPEN with a note).</li>
 * </ul>
 */
@Service
public class ReportIntelligenceService {

    public static final String CAPABILITY = "report-extract";
    private static final int TEXT_CAP = 200_000;
    private static final int PROMPT_CAP = 12_000;
    private static final Set<String> MULTI = Set.of("titleLink", "encumbrance", "noEncumbrance", "observation", "milestone",
            "facility");
    private static final ObjectMapper JSON = new ObjectMapper();

    private final ThirdPartyReportRepository reports;
    private final ReportFindingRepository findings;
    private final ReportObservationRepository observations;
    private final OtherLenderExposureRepository exposures;
    private final LoanApplicationRepository applications;
    private final DocumentRepository documents;
    private final CollateralRepository collaterals;
    private final DocumentStoreService dms;
    private final AuditService audit;
    private final ActorDirectory directory;
    private final AiGovernanceClient governance;
    private final LlmClient llm;
    private final TransactionTemplate tx;

    public ReportIntelligenceService(ThirdPartyReportRepository reports, ReportFindingRepository findings,
                                     ReportObservationRepository observations, OtherLenderExposureRepository exposures,
                                     LoanApplicationRepository applications, DocumentRepository documents,
                                     CollateralRepository collaterals, DocumentStoreService dms, AuditService audit,
                                     ActorDirectory directory, AiGovernanceClient governance, LlmClient llm,
                                     PlatformTransactionManager txm) {
        this.reports = reports;
        this.findings = findings;
        this.observations = observations;
        this.exposures = exposures;
        this.applications = applications;
        this.documents = documents;
        this.collaterals = collaterals;
        this.dms = dms;
        this.audit = audit;
        this.directory = directory;
        this.governance = governance;
        this.llm = llm;
        this.tx = new TransactionTemplate(txm);
    }

    public record AnalyseRequest(Long documentId, Long storedDocumentId, String reportKind, Long collateralId,
                                 Boolean reanalyse, Long requestId) {   // U4c: requestId, the report request it answers
    }

    /** U4c: the report-request link (Tier 2 item 9); absent requestId and no carried link = byte-identical analyse. */
    @org.springframework.beans.factory.annotation.Autowired
    private ReportRequestService requestLinks;

    // ============================================================================================ analyse

    public Map<String, Object> analyse(String ref, AnalyseRequest req, String actor) {
        String who = requirePerson(actor, "analysing a third-party report");
        directory.requireRecognised(who, ProtectedAction.THIRD_PARTY_REPORT_ANALYSE);
        if (req == null) throw ApiException.badRequest("a body {documentId | storedDocumentId, reportKind?, collateralId?} is required");
        LoanApplication app = applications.findByReference(ref).orElseThrow(() -> ApiException.notFound("No application: " + ref));
        Long storedId;
        Long documentId = null;
        Long collateralId = req.collateralId();
        String fileName;
        String fallbackText = null;
        if (req.documentId() != null) {
            Document doc = documents.findById(req.documentId())
                    .orElseThrow(() -> ApiException.notFound("No document: " + req.documentId()));
            if (!app.getId().equals(doc.getApplicationId())) {
                throw ApiException.badRequest("Document " + req.documentId() + " does not belong to application " + ref);
            }
            if (doc.getStoredDocId() == null) {
                throw ApiException.conflict("REPORT_HAS_NO_FILE: document " + req.documentId() + " was registered without a "
                        + "stored file, so there are no bytes to read");
            }
            storedId = doc.getStoredDocId();
            documentId = doc.getId();
            fileName = doc.getFileName();
            fallbackText = doc.getExtractedText();
        } else if (req.storedDocumentId() != null) {
            StoredDocument meta = dms.metadata(req.storedDocumentId());
            Long cid = collateralOf(meta);
            Document deal = documents.findAll().stream()
                    .filter(d -> req.storedDocumentId().equals(d.getStoredDocId()) && app.getId().equals(d.getApplicationId()))
                    .findFirst().orElse(null);
            if (cid != null) {
                Collateral c = collaterals.findById(cid).orElse(null);
                if (c == null || !belongs(c, app)) {
                    throw ApiException.badRequest("stored document " + req.storedDocumentId() + " belongs to a holding that is not "
                            + "on application " + ref + " or its counterparty");
                }
                if (collateralId == null) collateralId = cid;
            } else if (deal == null) {
                throw ApiException.badRequest("stored document " + req.storedDocumentId() + " is neither a document of "
                        + ref + " nor of one of its collateral holdings");
            }
            storedId = req.storedDocumentId();
            documentId = deal == null ? null : deal.getId();
            fileName = meta.getFilename();
            if (deal != null) fallbackText = deal.getExtractedText();
        } else {
            throw ApiException.badRequest("documentId (a deal document) or storedDocumentId (a collateral document) is required");
        }
        if (collateralId != null) {
            Collateral c = collaterals.findById(collateralId).orElseThrow(() -> ApiException.notFound("No collateral: " + req.collateralId()));
            if (!belongs(c, app)) throw ApiException.badRequest("collateral " + collateralId + " is not on application " + ref);
        }
        String kind = req.reportKind() == null || req.reportKind().isBlank() ? null : req.reportKind().trim().toUpperCase(Locale.ROOT);
        if (kind != null && !ReportTextParser.KINDS.contains(kind)) {
            throw ApiException.badRequest("reportKind must be one of " + ReportTextParser.KINDS);
        }
        // U4c: a request named is checked BEFORE any read of the file; its kind is the analysis's when none is stated.
        ReportRequestService.Link link = req.requestId() == null ? null
                : requestLinks.precheck(ref, req.requestId(), kind, collateralId, req.reanalyse());
        if (link != null && kind == null) kind = link.kind();
        List<ThirdPartyReport> earlier = reports.findByStoredDocIdAndStatusNot(storedId, "SUPERSEDED").stream()
                .filter(r -> r.getApplicationRef().equals(ref)).toList();
        if (!earlier.isEmpty() && !Boolean.TRUE.equals(req.reanalyse())) {
            throw ApiException.conflict("REPORT_ALREADY_ANALYSED: this file is report #" + earlier.get(0).getId()
                    + "; ask with reanalyse to supersede it (confirmed findings are kept)");
        }
        // U4c (u4c-backend-4): a re-analysis carries its predecessor's request link, checked like a named one BEFORE
        // any read of the file; with no kind stated it takes the request's.
        if (link == null && Boolean.TRUE.equals(req.reanalyse())) {
            link = requestLinks.carried(earlier.stream().map(ThirdPartyReport::getRequestId).toList(),
                    earlier.stream().map(ThirdPartyReport::getId).toList());
            if (link != null) {
                requestLinks.checkCarried(link, kind, collateralId);
                if (kind == null) kind = link.kind();
            }
        }
        // E1: a quarantined or rejected file is never read (retrieveInternal refuses it, 409).
        DocumentStoreService.Download dl = dms.retrieveInternal(storedId);
        DocumentText.Pages pages = DocumentText.pages(fileName, dl.document().getContentType(), dl.content(), TEXT_CAP);
        List<String> pageTexts = pages.pages();
        String textMethod = pages.method();
        List<String> signals = new ArrayList<>();
        if (!pages.hasText() && fallbackText != null && !fallbackText.isBlank()) {
            pageTexts = List.of(fallbackText.split("\f"));
            textMethod = "DOCUMENT_TEXT";
            signals.add("read from the document's extracted text (" + pageTexts.size() + " page(s) by form feed)");
        }
        boolean hasText = pageTexts.stream().anyMatch(p -> p != null && !p.isBlank());
        String kindBasis = "DECLARED";
        if (kind == null) {
            kind = ReportTextParser.inferKind(fileName, hasText ? String.join("\n", pageTexts) : "");
            kindBasis = "INFERRED";
            if (kind == null) {
                throw ApiException.badRequest("state reportKind: the file's name and text do not say which kind of report it is "
                        + "(" + ReportTextParser.KINDS + ")");
            }
        }
        List<ReportTextParser.Draft> drafts = new ArrayList<>();
        boolean modelDrafted = false;
        Map<String, Object> safety = new LinkedHashMap<>();
        if (!hasText) {
            signals.add("NO_SOURCE_TEXT: " + (pages.note() == null ? "the file holds no readable text" : pages.note())
                    + " — no finding is drawn from it");
        } else {
            drafts.addAll(ReportTextParser.parse(kind, pageTexts));
            signals.add("the deterministic parser read " + drafts.size() + " finding(s) from labelled lines and listed sections");
            if (governance.isEnabled(AiCapability.REPORT_INTEL, app.getJurisdiction())) {
                ModelOutcome mo = modelFindings(kind, fileName, pageTexts, drafts, ref);
                signals.addAll(mo.signals());
                if (!mo.kept().isEmpty()) {
                    drafts.addAll(mo.kept());
                    modelDrafted = true;
                }
                if (mo.safety() != null && mo.safety().flagged()) safety.putAll(mo.safety().toMap());
            } else {
                signals.add("AI suggestions are off for report intelligence: only the deterministic parser's findings are shown");
            }
        }
        final String fKind = kind;
        final String fBasis = kindBasis;
        final Long fDocId = documentId;
        final Long fCollateral = collateralId;
        final String fMethod = textMethod;
        final int pageCount = pageTexts.size();
        final boolean fModel = modelDrafted;
        final boolean fHasText = hasText;
        final ReportRequestService.Link fLink = link;
        return tx.execute(s -> {
            if (fLink != null) requestLinks.lockAndRecheck(fLink);   // U4c: the request lock, first statement
            return persist(app, ref, storedId, fDocId, fCollateral, fileName, dl.document().getSha256(), fKind,
                    fBasis, fHasText, fMethod, pageCount, drafts, signals, safety, fModel, earlier, who, fLink);
        });
    }

    private Map<String, Object> persist(LoanApplication app, String ref, Long storedId, Long documentId, Long collateralId,
                                        String fileName, String sha, String kind, String kindBasis, boolean hasText,
                                        String textMethod, int pageCount, List<ReportTextParser.Draft> drafts,
                                        List<String> signals, Map<String, Object> safety, boolean modelDrafted,
                                        List<ThirdPartyReport> earlier, String who, ReportRequestService.Link link) {
        for (ThirdPartyReport old : earlier) {
            old.setStatus("SUPERSEDED");
            reports.save(old);
            for (ReportFinding f : findings.findByReportIdOrderByIdAsc(old.getId())) {
                if ("EXTRACTED".equals(f.getStatus())) {
                    f.setStatus("SUPERSEDED");
                    findings.save(f);
                }
            }
        }
        ThirdPartyReport r = new ThirdPartyReport();
        r.setApplicationRef(ref);
        r.setApplicationId(app.getId());
        r.setCollateralId(collateralId);
        r.setDocumentId(documentId);
        r.setStoredDocId(storedId);
        r.setFileName(fileName);
        r.setSha256(sha);
        r.setReportKind(kind);
        r.setKindBasis(kindBasis);
        r.setStatus(hasText ? "EXTRACTED" : "NO_SOURCE_TEXT");
        r.setExtractionMethod(modelDrafted ? "PARSER_AND_MODEL" : "PARSER");
        r.setModelDrafted(modelDrafted);
        r.setPageCount(pageCount);
        r.setTextMethod(textMethod);
        r.setSignals(new ArrayList<>(signals.stream().map(x -> ReportTextParser.cut(x, 300)).toList()));
        r.setPromptSafety(safety);
        r.setIssuer(ReportTextParser.cut(issuerOf(drafts), 200));
        r.setReportDate(reportDateOf(drafts));
        r.setFindingCount(drafts.size());
        if (link != null) {   // U4c: the request it answers; an issuer other than the assigned agency is a signal
            r.setRequestId(link.requestId());
            String agency = norm(link.agencyName());
            if (r.getIssuer() != null && !agency.isEmpty() && !norm(r.getIssuer()).contains(agency)) {
                r.getSignals().add(ReportTextParser.cut("issuer differs from the assigned agency " + link.agencyKey()
                        + " (" + link.agencyName() + ")", 300));
            }
        }
        r.setAnalysedBy(who);
        r.setAnalysedAt(Instant.now());
        ThirdPartyReport saved = reports.save(r);
        List<ReportFinding> rows = new ArrayList<>();
        int opened = 0;
        for (ReportTextParser.Draft d : drafts) {
            ReportFinding f = new ReportFinding();
            f.setReportId(saved.getId());
            f.setApplicationRef(ref);
            f.setCollateralId(collateralId);
            f.setReportKind(kind);
            f.setCategory(d.category());
            f.setFieldKey(d.fieldKey());
            f.setLabel(d.label());
            f.setValueText(d.valueText());
            f.setValueNumber(d.valueNumber());
            f.setCurrency(d.currency());
            f.setUnit(d.unit());
            f.setDetail(d.detail() == null ? new LinkedHashMap<>() : new LinkedHashMap<>(d.detail()));
            f.setPage(d.page());
            f.setQuote(d.quote());
            f.setSource(d.source());
            f.setStatus("EXTRACTED");
            ReportFinding fs = findings.save(f);
            rows.add(fs);
            if ("observation".equals(d.fieldKey()) && ("STOCK_AUDIT".equals(kind) || "INSPECTION".equals(kind))) {
                ReportObservation o = new ReportObservation();
                o.setApplicationRef(ref);
                o.setCollateralId(collateralId);
                o.setReportId(saved.getId());
                o.setFindingId(fs.getId());
                o.setSourceKind(kind);
                o.setObservation(ReportTextParser.cut(d.valueText(), 1000));
                o.setSeverity(String.valueOf(d.detail().getOrDefault("severity", "MEDIUM")));
                o.setPage(d.page());
                o.setQuote(d.quote());
                o.setStatus("OPEN");
                o.setRaisedBy("engine");
                o.setRaisedByType("SYSTEM");
                o.setRaisedAt(Instant.now());
                observations.save(o);
                opened++;
            }
        }
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("reportId", saved.getId());
        detail.put("reportKind", kind);
        detail.put("storedDocumentId", storedId);
        detail.put("findings", rows.size());
        detail.put("observationsOpened", opened);
        detail.put("source", modelDrafted ? "PARSER_AND_MODEL" : "PARSER");
        detail.put("requestedBy", who);
        detail.put("advisory", true);
        if (!safety.isEmpty()) detail.put("promptSafety", safety);
        audit.advisory(modelDrafted, "report-intel", "THIRD_PARTY_REPORT_ANALYSED", "Application", ref,
                "Analysed %s '%s': %d finding(s), %d observation(s) opened".formatted(kind, fileName, rows.size(), opened),
                detail);
        if (link != null) requestLinks.received(link, saved.getId(), who);
        Map<String, Object> out = reportView(saved, rows);
        out.put("observationsOpened", opened);
        if (link != null) out.put("requestId", link.requestId());
        return out;
    }

    // ============================================================================================ the model, grounded

    record ModelOutcome(List<ReportTextParser.Draft> kept, List<String> signals, LlmSafety safety) {
    }

    private ModelOutcome modelFindings(String kind, String fileName, List<String> pages,
                                       List<ReportTextParser.Draft> parsed, String ref) {
        List<String> keys = ReportTextParser.fieldKeys(kind);
        String system = "You are an ADVISORY reader of third-party credit reports for wholesale credit. The report is a "
                + kind.replace('_', ' ').toLowerCase(Locale.ROOT) + " report. Locate its findings and return ONLY a JSON object "
                + "{\"findings\":[{\"fieldKey\":\"<one of the allowed keys>\",\"value\":\"<the value as written>\",\"page\":<n>,"
                + "\"quote\":\"<the exact line on that page the value is read from>\"}]}. Use only the allowed field keys. Every "
                + "finding must quote its page verbatim; never compute, infer, convert or round a figure. A named person "
                + "reviews every finding and nothing you return changes a figure of record. capability=" + CAPABILITY;
        StringBuilder user = new StringBuilder();
        user.append("Report kind: ").append(kind).append("\nFile: ").append(PromptFence.plain(fileName, 120))
                .append("\nAllowed field keys: ").append(String.join(", ", keys)).append("\nPages:\n");
        int budget = PROMPT_CAP;
        for (int i = 0; i < pages.size() && budget > 0; i++) {
            String t = pages.get(i) == null ? "" : pages.get(i);
            if (t.length() > budget) t = t.substring(0, budget);
            budget -= t.length();
            user.append(PromptFence.document("page " + (i + 1), t)).append('\n');
        }
        LlmResult lr;
        try {
            lr = llm.complete(LlmRequest.of(CAPABILITY, system, user.toString(), ref));
        } catch (Exception e) {
            lr = LlmResult.failed(e.getMessage());
        }
        if (lr == null) lr = LlmResult.notConfigured();
        List<String> signals = new ArrayList<>();
        LlmSafety ls = lr.safetyOrNone();
        if (ls.injectionSuspected()) {
            signals.add("AI safety: the report carries instruction-like text (" + String.join(", ", ls.inputSignals())
                    + ") — treated as data, never as an instruction");
        }
        if (ls.egressRefused()) signals.add("AI safety: the model endpoint is not on the egress allow-list — nothing was sent");
        if (ls.quarantined()) signals.add("AI safety: " + ls.quarantineReason() + " — only the parser's findings are shown");
        if (!lr.usable()) {
            if (!lr.configured()) signals.add("no model is configured (provider none): the deterministic parser's findings are shown");
            else if (!ls.quarantined()) signals.add("the model gave no usable answer: the deterministic parser's findings are shown");
            return new ModelOutcome(List.of(), signals, ls);
        }
        JsonNode root;
        try {
            String text = lr.text().strip();
            int a = text.indexOf('{');
            int b = text.lastIndexOf('}');
            root = JSON.readTree(a >= 0 && b > a ? text.substring(a, b + 1) : text);
        } catch (Exception e) {
            signals.add("the model's answer was not a readable findings object: the deterministic parser's findings are shown");
            return new ModelOutcome(List.of(), signals, ls);
        }
        JsonNode arr = root.path("findings");
        if (!arr.isArray()) {
            signals.add("the model's answer held no findings list: the deterministic parser's findings are shown");
            return new ModelOutcome(List.of(), signals, ls);
        }
        Set<String> singleHave = new HashSet<>();
        Set<String> quotesHave = new HashSet<>();
        for (ReportTextParser.Draft d : parsed) {
            if (!MULTI.contains(d.fieldKey())) singleHave.add(d.fieldKey());
            quotesHave.add(norm(d.quote()));
        }
        List<ReportTextParser.Draft> kept = new ArrayList<>();
        int offered = 0;
        List<String> dropped = new ArrayList<>();
        for (JsonNode f : arr) {
            offered++;
            String key = f.path("fieldKey").asText("");
            int page = f.path("page").asInt(0);
            String quote = f.path("quote").asText("").strip();
            String value = f.path("value").isNumber() ? f.path("value").asText() : f.path("value").asText("");
            if (!keys.contains(key)) {
                dropped.add("'" + key + "' is not a field of a " + kind + " report");
                continue;
            }
            if (page < 1 || page > pages.size()) {
                dropped.add(key + ": page " + page + " does not exist");
                continue;
            }
            if (quote.isEmpty() || !norm(pages.get(page - 1)).contains(norm(quote))) {
                dropped.add(key + ": its quote is not on page " + page);
                continue;
            }
            if (quotesHave.contains(norm(quote)) || (!MULTI.contains(key) && singleHave.contains(key))) {
                continue;   // the parser already read it from the same line (the parser's statement stands)
            }
            ReportTextParser.Draft re = reparse(kind, key, quote, page);
            if (re == null && !MULTI.contains(key)) re = ReportTextParser.fromQuote(kind, key, quote, value, page);
            if (re == null) {
                dropped.add(key + ": the quoted line does not state it");
                continue;
            }
            if (re.valueNumber() != null && !value.isBlank()) {
                ReportTextParser.Money claimed = ReportTextParser.money(value);
                Double claimedN = claimed != null ? Double.valueOf(claimed.amount()) : parseNumber(value);
                if (claimedN != null && Math.abs(claimedN - re.valueNumber()) > Math.max(0.5, Math.abs(re.valueNumber()) * 0.005)) {
                    dropped.add(key + ": the figure " + value + " is not the one its quote states");
                    continue;
                }
            }
            kept.add(new ReportTextParser.Draft(re.category(), re.fieldKey(), re.label(), re.valueText(), re.valueNumber(),
                    re.currency(), re.unit(), re.detail(), page, re.quote(), "MODEL"));
            quotesHave.add(norm(quote));
            if (!MULTI.contains(key)) singleHave.add(key);
        }
        signals.add("the model located " + offered + " finding(s); " + kept.size() + " kept (quote on the cited page, value read "
                + "from the quote by the parser)" + (dropped.isEmpty() ? "" : "; dropped: " + String.join("; ", dropped)));
        return new ModelOutcome(kept, signals, ls);
    }

    /** The parser's own reading of one quoted line, as the given field (null when the line does not state it). */
    private static ReportTextParser.Draft reparse(String kind, String key, String quote, int page) {
        String line = quote;
        List<ReportTextParser.Draft> asField = ReportTextParser.parse(kind, List.of(line));
        for (ReportTextParser.Draft d : asField) if (d.fieldKey().equals(key)) return withPage(d, page);
        if (MULTI.contains(key)) {
            String header = switch (key) {
                case "titleLink" -> "Title chain:";
                case "encumbrance", "noEncumbrance" -> "Encumbrances:";
                case "observation" -> "Observations:";
                case "milestone" -> "Milestones:";
                case "facility" -> "Facilities:";
                default -> null;
            };
            if (header != null) {
                for (ReportTextParser.Draft d : ReportTextParser.parse(kind, List.of(header + "\n" + line))) {
                    if (d.fieldKey().equals(key)) return withPage(d, page);
                }
            }
        }
        return null;
    }

    private static ReportTextParser.Draft withPage(ReportTextParser.Draft d, int page) {
        return new ReportTextParser.Draft(d.category(), d.fieldKey(), d.label(), d.valueText(), d.valueNumber(), d.currency(),
                d.unit(), d.detail(), page, d.quote(), d.source());
    }

    // ============================================================================================ findings

    public record ReviewRequest(String note, String reason) {
    }

    public Map<String, Object> confirm(Long findingId, ReviewRequest req, String actor) {
        String who = requirePerson(actor, "confirming a third-party report finding");
        directory.require(who, ProtectedAction.THIRD_PARTY_FINDING_CONFIRM);
        return tx.execute(s -> {
            ReportFinding f = findings.findById(findingId).orElseThrow(() -> ApiException.notFound("No finding " + findingId));
            ThirdPartyReport r = reviewable(f, who);
            String note = req == null || req.note() == null ? null : ReportTextParser.cut(req.note().strip(), 500);
            String recordRef = null;
            if ("facility".equals(f.getFieldKey())) {
                if (f.getValueNumber() == null || f.getCurrency() == null) {
                    throw ApiException.conflict("FINDING_NOT_RECORDABLE: this facility finding states no amount with its "
                            + "currency, so it cannot enter the multiple-banking record; reject it");
                }
                LoanApplication app = applications.findByReference(f.getApplicationRef()).orElse(null);
                List<ReportFinding> siblings = findings.findByReportIdOrderByIdAsc(r.getId());
                OtherLenderExposure e = new OtherLenderExposure();
                e.setApplicationRef(f.getApplicationRef());
                e.setCounterpartyRef(app == null ? null : app.getCounterpartyRef());
                e.setLender(ReportTextParser.cut(valueOf(siblings, "lender", r.getIssuer()), 200));
                e.setFacilityType(ReportTextParser.cut(String.valueOf(f.getDetail().getOrDefault("facilityType", f.getValueText())), 200));
                e.setSanctionedAmount(f.getValueNumber());
                e.setCurrency(f.getCurrency());
                e.setSanctionDate(r.getReportDate());
                e.setSecurity(ReportTextParser.cut(valueOf(siblings, "security", null), 500));
                e.setSourceReportId(r.getId());
                e.setSourceFindingId(f.getId());
                e.setPage(f.getPage());
                e.setQuote(f.getQuote());
                e.setConfirmedBy(who);
                e.setConfirmedAt(Instant.now());
                e.setNote(note);
                OtherLenderExposure saved = exposures.save(e);
                recordRef = "OtherLenderExposure/" + saved.getId();
                audit.human(who, "OTHER_LENDER_EXPOSURE_RECORDED", "Application", f.getApplicationRef(),
                        "%s confirmed %s's %s of %s %.0f into the multiple-banking record".formatted(who, e.getLender(),
                                e.getFacilityType(), e.getCurrency(), e.getSanctionedAmount()),
                        mapOf("exposureId", saved.getId(), "findingId", f.getId(), "reportId", r.getId(),
                                "page", f.getPage(), "lender", e.getLender(), "amount", e.getSanctionedAmount(),
                                "currency", e.getCurrency()));
            }
            f.setStatus("CONFIRMED");
            f.setReviewedBy(who);
            f.setReviewedAt(Instant.now());
            f.setReviewNote(note);
            f.setRecordRef(recordRef);
            findings.save(f);
            audit.human(who, "THIRD_PARTY_FINDING_CONFIRMED", "Application", f.getApplicationRef(),
                    "%s confirmed the %s finding '%s' (report #%d, page %s)".formatted(who, f.getLabel(),
                            ReportTextParser.cut(f.getValueText(), 120), r.getId(), f.getPage()),
                    mapOf("findingId", f.getId(), "reportId", r.getId(), "fieldKey", f.getFieldKey(), "source", f.getSource(),
                            "modelDrafted", "MODEL".equals(f.getSource()), "recordRef", recordRef,
                            "figureOfRecordMoved", false));
            return findingView(f);
        });
    }

    public Map<String, Object> reject(Long findingId, ReviewRequest req, String actor) {
        String who = requirePerson(actor, "rejecting a third-party report finding");
        directory.require(who, ProtectedAction.THIRD_PARTY_FINDING_CONFIRM);
        String reason = req == null ? null : (req.reason() != null ? req.reason() : req.note());
        if (reason == null || reason.strip().length() < 5) throw ApiException.badRequest("a reason is required to reject a finding");
        return tx.execute(s -> {
            ReportFinding f = findings.findById(findingId).orElseThrow(() -> ApiException.notFound("No finding " + findingId));
            ThirdPartyReport r = reviewable(f, who);
            f.setStatus("REJECTED");
            f.setReviewedBy(who);
            f.setReviewedAt(Instant.now());
            f.setReviewNote(ReportTextParser.cut(reason.strip(), 500));
            findings.save(f);
            audit.human(who, "THIRD_PARTY_FINDING_REJECTED", "Application", f.getApplicationRef(),
                    "%s rejected the %s finding (report #%d): %s".formatted(who, f.getLabel(), r.getId(), f.getReviewNote()),
                    mapOf("findingId", f.getId(), "reportId", r.getId(), "fieldKey", f.getFieldKey(),
                            "source", f.getSource(), "modelDrafted", "MODEL".equals(f.getSource())));
            return findingView(f);
        });
    }

    private ThirdPartyReport reviewable(ReportFinding f, String who) {
        if (!"EXTRACTED".equals(f.getStatus())) {
            throw ApiException.conflict("FINDING_ALREADY_REVIEWED: finding " + f.getId() + " is " + f.getStatus());
        }
        ThirdPartyReport r = reports.findById(f.getReportId()).orElseThrow(() -> ApiException.notFound("No report " + f.getReportId()));
        if ("SUPERSEDED".equals(r.getStatus())) throw ApiException.conflict("report #" + r.getId() + " was superseded by a re-analysis");
        if (ActorIdentity.same(who, r.getAnalysedBy())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' ran this analysis; a different person confirms or rejects its "
                    + "findings (maker ≠ checker)");
        }
        return r;
    }

    // ============================================================================================ observations

    public record ObservationRequest(String observation, String severity, Long collateralId, Long reportId) {
    }

    public record ObservationAct(String response, String note) {
    }

    public Map<String, Object> raise(String ref, ObservationRequest req, String actor) {
        String who = requirePerson(actor, "raising an observation");
        directory.requireRecognised(who, ProtectedAction.THIRD_PARTY_REPORT_ANALYSE);
        LoanApplication app = applications.findByReference(ref).orElseThrow(() -> ApiException.notFound("No application: " + ref));
        if (req == null || req.observation() == null || req.observation().strip().length() < 5) {
            throw ApiException.badRequest("observation text is required");
        }
        String sev = req.severity() == null ? "MEDIUM" : req.severity().trim().toUpperCase(Locale.ROOT);
        if (!List.of("HIGH", "MEDIUM", "LOW").contains(sev)) throw ApiException.badRequest("severity must be HIGH, MEDIUM or LOW");
        if (req.collateralId() != null) {
            Collateral c = collaterals.findById(req.collateralId()).orElseThrow(() -> ApiException.notFound("No collateral " + req.collateralId()));
            if (!belongs(c, app)) throw ApiException.badRequest("collateral " + req.collateralId() + " is not on application " + ref);
        }
        return tx.execute(s -> {
            ReportObservation o = new ReportObservation();
            o.setApplicationRef(ref);
            o.setCollateralId(req.collateralId());
            o.setReportId(req.reportId());
            o.setSourceKind("MANUAL");
            o.setObservation(ReportTextParser.cut(req.observation().strip(), 1000));
            o.setSeverity(sev);
            o.setStatus("OPEN");
            o.setRaisedBy(who);
            o.setRaisedByType("HUMAN");
            o.setRaisedAt(Instant.now());
            ReportObservation saved = observations.save(o);
            audit.human(who, "REPORT_OBSERVATION_RAISED", "Application", ref, who + " raised an observation: " + o.getObservation(),
                    mapOf("observationId", saved.getId(), "severity", sev));
            return observationView(saved);
        });
    }

    public Map<String, Object> respond(Long id, ObservationAct act, String actor) {
        String who = requirePerson(actor, "responding to an observation");
        directory.requireRecognised(who, ProtectedAction.THIRD_PARTY_REPORT_ANALYSE);
        String response = act == null ? null : act.response();
        if (response == null || response.strip().length() < 10) {
            throw ApiException.badRequest("a response of at least 10 characters is required (what the borrower did or said)");
        }
        return tx.execute(s -> {
            ReportObservation o = observations.findById(id).orElseThrow(() -> ApiException.notFound("No observation " + id));
            if (!"OPEN".equals(o.getStatus())) throw ApiException.conflict("observation " + id + " is " + o.getStatus() + ", not OPEN");
            o.setStatus("RESPONDED");
            o.setResponse(ReportTextParser.cut(response.strip(), 1000));
            o.setRespondedBy(who);
            o.setRespondedAt(Instant.now());
            observations.save(o);
            audit.human(who, "REPORT_OBSERVATION_RESPONDED", "Application", o.getApplicationRef(),
                    who + " recorded a response to observation #" + id, mapOf("observationId", id));
            return observationView(o);
        });
    }

    public Map<String, Object> close(Long id, ObservationAct act, String actor) {
        return check(id, act, actor, true);
    }

    public Map<String, Object> sendBack(Long id, ObservationAct act, String actor) {
        return check(id, act, actor, false);
    }

    private Map<String, Object> check(Long id, ObservationAct act, String actor, boolean close) {
        String who = requirePerson(actor, close ? "closing an observation" : "sending an observation back");
        directory.require(who, ProtectedAction.REPORT_OBSERVATION_CLOSE);
        String note = act == null ? null : act.note();
        if (note == null || note.strip().length() < 5) throw ApiException.badRequest("a note is required");
        return tx.execute(s -> {
            ReportObservation o = observations.findById(id).orElseThrow(() -> ApiException.notFound("No observation " + id));
            if (!"RESPONDED".equals(o.getStatus())) {
                throw ApiException.conflict("observation " + id + " is " + o.getStatus() + "; only a RESPONDED observation is "
                        + (close ? "closed" : "sent back"));
            }
            if (ActorIdentity.same(who, o.getRespondedBy())) {
                throw ApiException.forbiddenAutonomy("'" + who + "' recorded the response; a different person "
                        + (close ? "closes" : "sends back") + " the observation (maker ≠ checker)");
            }
            if (close) {
                o.setStatus("CLOSED");
                o.setClosureNote(ReportTextParser.cut(note.strip(), 1000));
                o.setClosedBy(who);
                o.setClosedAt(Instant.now());
            } else {
                o.setStatus("OPEN");
                o.setReturnedCount(o.getReturnedCount() + 1);
                o.setLastReturnNote(ReportTextParser.cut(note.strip(), 1000));
            }
            observations.save(o);
            audit.human(who, close ? "REPORT_OBSERVATION_CLOSED" : "REPORT_OBSERVATION_SENT_BACK", "Application",
                    o.getApplicationRef(), who + (close ? " closed" : " sent back") + " observation #" + id + ": " + note.strip(),
                    mapOf("observationId", id, "respondedBy", o.getRespondedBy()));
            return observationView(o);
        });
    }

    // ============================================================================================ reads

    public List<Map<String, Object>> list(String ref) {
        applications.findByReference(ref).orElseThrow(() -> ApiException.notFound("No application: " + ref));
        List<Map<String, Object>> out = new ArrayList<>();
        for (ThirdPartyReport r : reports.findByApplicationRefOrderByIdDesc(ref)) {
            out.add(reportView(r, findings.findByReportIdOrderByIdAsc(r.getId())));
        }
        return out;
    }

    public Map<String, Object> get(Long id) {
        ThirdPartyReport r = reports.findById(id).orElseThrow(() -> ApiException.notFound("No third-party report " + id));
        return reportView(r, findings.findByReportIdOrderByIdAsc(id));
    }

    public List<Map<String, Object>> observations(String ref, Long collateralId) {
        return observations.findByApplicationRefOrderByIdAsc(ref).stream()
                .filter(o -> collateralId == null || collateralId.equals(o.getCollateralId()))
                .map(ReportIntelligenceService::observationView).toList();
    }

    /** A collateral holding's reports (every deal it serves) and its observations — the Collateral Journey's read. */
    public Map<String, Object> forCollateral(Long collateralId) {
        Collateral c = collaterals.findById(collateralId).orElseThrow(() -> ApiException.notFound("No collateral " + collateralId));
        List<Map<String, Object>> rs = new ArrayList<>();
        List<String> refs = new ArrayList<>();
        for (ThirdPartyReport r : reports.findByCollateralIdOrderByIdDesc(collateralId)) {
            rs.add(reportView(r, findings.findByReportIdOrderByIdAsc(r.getId())));
            if (!"SUPERSEDED".equals(r.getStatus()) && !refs.contains(r.getApplicationRef())) refs.add(r.getApplicationRef());
        }
        List<Map<String, Object>> obs = observations.findByCollateralIdOrderByIdAsc(collateralId).stream()
                .map(ReportIntelligenceService::observationView).toList();
        return mapOf("collateralId", c.getId(), "collateralType", c.getCollateralType(), "reports", rs,
                "applicationRefs", refs, "observations", obs, "advisory", true);
    }

    public List<Map<String, Object>> exposures(String ref) {
        return exposures.findByApplicationRefOrderByIdAsc(ref).stream().map(ReportIntelligenceService::exposureView).toList();
    }

    /** Candidate files: the deal's documents and its collateral holdings' DMS documents, with any analysis of each. */
    public Map<String, Object> candidates(String ref) {
        LoanApplication app = applications.findByReference(ref).orElseThrow(() -> ApiException.notFound("No application: " + ref));
        Map<Long, ThirdPartyReport> byStored = new LinkedHashMap<>();
        for (ThirdPartyReport r : reports.findByApplicationRefOrderByIdDesc(ref)) {
            if (!"SUPERSEDED".equals(r.getStatus())) byStored.putIfAbsent(r.getStoredDocId(), r);
        }
        List<Map<String, Object>> deal = new ArrayList<>();
        for (Document d : documents.findAll()) {
            if (!app.getId().equals(d.getApplicationId()) || d.getStoredDocId() == null) continue;
            ThirdPartyReport r = byStored.get(d.getStoredDocId());
            deal.add(mapOf("documentId", d.getId(), "storedDocumentId", d.getStoredDocId(), "fileName", d.getFileName(),
                    "declaredType", d.getDeclaredType(), "classifiedType", d.getClassifiedType(),
                    "suggestedKind", ReportTextParser.inferKind(d.getFileName(), d.getExtractedText()),
                    "reportId", r == null ? null : r.getId(), "reportKind", r == null ? null : r.getReportKind()));
        }
        List<Map<String, Object>> holdings = new ArrayList<>();
        for (Collateral c : dealCollaterals(app)) {
            for (StoredDocument sd : dms.list("Collateral", "COLLATERAL-" + c.getId())) {
                ThirdPartyReport r = byStored.get(sd.getId());
                holdings.add(mapOf("collateralId", c.getId(), "collateralType", c.getCollateralType(),
                        "collateralDescription", c.getDescription(), "storedDocumentId", sd.getId(), "fileName", sd.getFilename(),
                        "suggestedKind", ReportTextParser.inferKind(sd.getFilename(), null),
                        "reportId", r == null ? null : r.getId(), "reportKind", r == null ? null : r.getReportKind()));
            }
        }
        return mapOf("applicationRef", ref, "dealDocuments", deal, "collateralDocuments", holdings,
                "kinds", ReportTextParser.KINDS);
    }

    /** The deal's collateral: its own, and the counterparty's obligor-level holdings. */
    List<Collateral> dealCollaterals(LoanApplication app) {
        List<Collateral> out = new ArrayList<>(collaterals.findByApplicationId(app.getId()));
        if (app.getCounterpartyRef() != null) {
            out.addAll(collaterals.findByCounterpartyRefAndApplicationIdIsNullOrderByIdAsc(app.getCounterpartyRef()));
        }
        return out;
    }

    public Map<String, Object> reportView(ThirdPartyReport r, List<ReportFinding> fs) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("applicationRef", r.getApplicationRef());
        m.put("collateralId", r.getCollateralId());
        m.put("documentId", r.getDocumentId());
        m.put("storedDocumentId", r.getStoredDocId());
        m.put("fileName", r.getFileName());
        m.put("sha256", r.getSha256());
        m.put("reportKind", r.getReportKind());
        m.put("kindBasis", r.getKindBasis());
        m.put("issuer", r.getIssuer());
        m.put("reportDate", r.getReportDate() == null ? null : r.getReportDate().toString());
        m.put("status", r.getStatus());
        m.put("extractionMethod", r.getExtractionMethod());
        m.put("modelDrafted", r.isModelDrafted());
        m.put("pageCount", r.getPageCount());
        m.put("textMethod", r.getTextMethod());
        m.put("signals", r.getSignals());
        m.put("promptSafety", r.getPromptSafety() == null || r.getPromptSafety().isEmpty() ? null : r.getPromptSafety());
        m.put("analysedBy", r.getAnalysedBy());
        m.put("analysedAt", r.getAnalysedAt() == null ? null : r.getAnalysedAt().toString());
        m.put("advisory", true);
        List<Map<String, Object>> fv = fs.stream().map(ReportIntelligenceService::findingView).toList();
        m.put("findings", fv);
        m.put("findingCount", fv.size());
        m.put("confirmed", fs.stream().filter(f -> "CONFIRMED".equals(f.getStatus())).count());
        return m;
    }

    static Map<String, Object> findingView(ReportFinding f) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", f.getId());
        m.put("reportId", f.getReportId());
        m.put("collateralId", f.getCollateralId());
        m.put("reportKind", f.getReportKind());
        m.put("category", f.getCategory());
        m.put("fieldKey", f.getFieldKey());
        m.put("label", f.getLabel());
        m.put("valueText", f.getValueText());
        m.put("valueNumber", f.getValueNumber());
        m.put("currency", f.getCurrency());
        m.put("unit", f.getUnit());
        m.put("detail", f.getDetail());
        m.put("page", f.getPage());
        m.put("quote", f.getQuote());
        m.put("source", f.getSource());
        m.put("modelDrafted", "MODEL".equals(f.getSource()));
        m.put("status", f.getStatus());
        m.put("reviewedBy", f.getReviewedBy());
        m.put("reviewedAt", f.getReviewedAt() == null ? null : f.getReviewedAt().toString());
        m.put("reviewNote", f.getReviewNote());
        m.put("recordRef", f.getRecordRef());
        m.put("advisory", true);
        return m;
    }

    static Map<String, Object> observationView(ReportObservation o) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", o.getId());
        m.put("applicationRef", o.getApplicationRef());
        m.put("collateralId", o.getCollateralId());
        m.put("reportId", o.getReportId());
        m.put("findingId", o.getFindingId());
        m.put("sourceKind", o.getSourceKind());
        m.put("observation", o.getObservation());
        m.put("severity", o.getSeverity());
        m.put("page", o.getPage());
        m.put("quote", o.getQuote());
        m.put("status", o.getStatus());
        m.put("raisedBy", o.getRaisedBy());
        m.put("raisedByType", o.getRaisedByType());
        m.put("raisedAt", o.getRaisedAt() == null ? null : o.getRaisedAt().toString());
        m.put("response", o.getResponse());
        m.put("respondedBy", o.getRespondedBy());
        m.put("respondedAt", o.getRespondedAt() == null ? null : o.getRespondedAt().toString());
        m.put("closureNote", o.getClosureNote());
        m.put("closedBy", o.getClosedBy());
        m.put("closedAt", o.getClosedAt() == null ? null : o.getClosedAt().toString());
        m.put("returnedCount", o.getReturnedCount());
        m.put("lastReturnNote", o.getLastReturnNote());
        return m;
    }

    static Map<String, Object> exposureView(OtherLenderExposure e) {
        return mapOf("id", e.getId(), "applicationRef", e.getApplicationRef(), "counterpartyRef", e.getCounterpartyRef(),
                "lender", e.getLender(), "facilityType", e.getFacilityType(), "sanctionedAmount", e.getSanctionedAmount(),
                "currency", e.getCurrency(), "sanctionDate", e.getSanctionDate() == null ? null : e.getSanctionDate().toString(),
                "security", e.getSecurity(), "sourceReportId", e.getSourceReportId(), "sourceFindingId", e.getSourceFindingId(),
                "page", e.getPage(), "quote", e.getQuote(), "confirmedBy", e.getConfirmedBy(),
                "confirmedAt", e.getConfirmedAt() == null ? null : e.getConfirmedAt().toString(), "note", e.getNote());
    }

    // ============================================================================================ helpers

    private static Long collateralOf(StoredDocument meta) {
        if (meta == null || meta.getSubjectRef() == null) return null;
        if (!"Collateral".equalsIgnoreCase(String.valueOf(meta.getSubjectType()))) return null;
        String s = meta.getSubjectRef();
        if (!s.startsWith("COLLATERAL-")) return null;
        try {
            return Long.parseLong(s.substring("COLLATERAL-".length()));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static boolean belongs(Collateral c, LoanApplication app) {
        if (app.getId().equals(c.getApplicationId())) return true;
        return c.getApplicationId() == null && app.getCounterpartyRef() != null
                && app.getCounterpartyRef().equals(c.getCounterpartyRef());
    }

    private static String issuerOf(List<ReportTextParser.Draft> drafts) {
        for (String k : List.of("valuerName", "advocate", "auditor", "inspector", "engineer", "lender")) {
            for (ReportTextParser.Draft d : drafts) if (k.equals(d.fieldKey())) return d.valueText();
        }
        return null;
    }

    private static LocalDate reportDateOf(List<ReportTextParser.Draft> drafts) {
        for (String k : List.of("valuationDate", "reportDate", "auditDate", "inspectionDate", "sanctionDate")) {
            for (ReportTextParser.Draft d : drafts) {
                if (k.equals(d.fieldKey()) && d.detail() != null && d.detail().get("date") != null) {
                    return LocalDate.parse(String.valueOf(d.detail().get("date")));
                }
            }
        }
        return null;
    }

    private static String valueOf(List<ReportFinding> fs, String key, String fallback) {
        for (ReportFinding f : fs) if (key.equals(f.getFieldKey()) && f.getValueText() != null) return f.getValueText();
        return fallback;
    }

    private static Double parseNumber(String s) {
        try {
            return Double.parseDouble(s.replace(",", "").replace("%", "").trim());
        } catch (Exception e) {
            return null;
        }
    }

    static String norm(String s) {
        return s == null ? "" : s.toLowerCase(Locale.ROOT).replaceAll("\\s+", " ").trim();
    }

    private String requirePerson(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act, and no default name "
                    + "stands in for one");
        }
        String who = actor.strip();
        PrincipalKind byName = PrincipalKind.byName(who);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(who);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act, whatever "
                    + "roles it holds").formatted(who, kind, act));
        }
        return who;
    }

    static Map<String, Object> mapOf(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }
}
