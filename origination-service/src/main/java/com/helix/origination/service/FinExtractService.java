package com.helix.origination.service;

import com.helix.common.web.HumanText;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.origination.client.FinExtractClient;
import com.helix.origination.client.FinancialTemplateClient;
import com.helix.origination.dto.Dtos.SpreadAnalysis;
import com.helix.origination.dto.Dtos.SpreadRequest;
import com.helix.origination.entity.FinExtractRun;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.entity.SpreadVersion;
import com.helix.origination.repo.FinExtractRunRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.repo.SpreadVersionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.multipart.MultipartFile;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * FinExtract → spread: the module's run is snapshotted into CPS, adopted by a named human as ONE
 * batch, and drafted into an UNCONFIRMED spread that a second human confirms.
 *
 * <h2>Governance</h2>
 * <ul>
 *   <li><b>Advisory until adopted.</b> A READY run is a snapshot only. It writes no period, no cell and
 *       no ratio; the confirmed spread, rating, capital and pricing are byte-identical before and after
 *       a run is snapshotted.</li>
 *   <li><b>Batch acceptance, said plainly (D-A1).</b> The adoption event names the batch and its size
 *       and says it is a batch acceptance. Every drafted cell carries the batch reference and its
 *       position in it ("batch#12 3/15"), so a reader of one figure sees it was accepted as one of N.</li>
 *   <li><b>The adopter cannot confirm.</b> The adoption is spread version N's maker
 *       ({@code createdBy}), and {@code confirmSpread} refuses its maker. Bulk adoption changes the
 *       granularity of the act, not its segregation of duties.</li>
 *   <li><b>Basis is the adopter's call (owner decision).</b> Standalone or consolidated is chosen per
 *       deal at adoption and recorded with it. Only figures the module stated on that basis are
 *       adopted; figures it stated on no basis are adopted under the adopter's declaration, said so.</li>
 *   <li><b>Figures stay absolute.</b> Module values are in the printed unit; CPS multiplies by the
 *       module's detected scale and stores the absolute amount. A figure carrying its own unit or scale
 *       flag is held back for review, never guessed.</li>
 *   <li><b>No silent choices.</b> Two printed lines for one module key in one period is a conflict and
 *       is held back. Several module keys mapped to one canonical line are summed, and the cell lists
 *       every component. Derived lines the module printed (EBITDA, PBT, profit) are never adopted: the
 *       engine computes them, and the printed figure is shown beside the engine's as a cross-check.</li>
 *   <li><b>Period length stays origination's (D-A2).</b> The module's period end is passed through;
 *       no month count is asserted.</li>
 * </ul>
 */
@Service
public class FinExtractService {

    private static final Logger log = LoggerFactory.getLogger(FinExtractService.class);
    private static final String CAPABILITY = AiCapability.FINANCIAL_EXTRACTION.key();

    /**
     * Built-in default: FinExtract's Ind AS chart keys → CPS canonical INPUT lines. The governed
     * FINANCIAL_TEMPLATE master's {@code extractionMap} overrides or extends it (its keys of FinExtract
     * shape, {@code <statement>__<line>}). Only leaf or total lines that correspond one-for-one, or
     * leaves that sum to one canonical line (COGS, operating expenses), are listed — never a subtotal
     * together with its own components, which would double count.
     */
    static final Map<String, String> DEFAULT_MAP = defaultMap();

    /** Lines the module may print that the ENGINE derives: compared, never adopted. */
    static final Map<String, String> CROSS_CHECKS = Map.of(
            "is_pl__ebitda", "EBITDA",
            "is_pl__profit_loss_before_tax", "PBT",
            "is_pl__profit_for_the_year", "PAT");

    private static Map<String, String> defaultMap() {
        Map<String, String> m = new LinkedHashMap<>();
        m.put("is_pl__sales_revenues", "REVENUE");
        m.put("is_pl__cost_of_materials_consumed", "COGS");
        m.put("is_pl__purchases_of_stock_in_trade", "COGS");
        m.put("is_pl__changes_in_inventories", "COGS");
        m.put("is_pl__personnel_and_benefit_expenses", "OPERATING_EXPENSES");
        m.put("is_pl__other_expenses", "OPERATING_EXPENSES");
        m.put("is_pl__depreciation_and_amortisation", "DEPRECIATION");
        m.put("is_pl__finance_costs", "INTEREST_EXPENSE");
        m.put("is_pl__total_income_tax", "TAX");
        m.put("bs_ca__total_assets", "TOTAL_ASSETS");
        m.put("bs_ca__total_current_assets", "CURRENT_ASSETS");
        m.put("bs_ca__cash_and_cash_equivalents", "CASH");
        m.put("bs_cl__total_current_liabilities", "CURRENT_LIABILITIES");
        m.put("bs_cl__borrowings", "SHORT_TERM_DEBT");
        m.put("bs_ncl__borrowings", "LONG_TERM_DEBT");
        m.put("bs_equity__total_equity", "NET_WORTH");
        m.put("cf_oper_indirect__cash_flows_oper_activ_indirect", "CFO");
        return m;
    }

    private final FinExtractClient module;
    private final FinExtractRunRepository runs;
    private final LoanApplicationRepository applications;
    private final SpreadVersionRepository spreadVersions;
    private final OriginationService origination;
    private final FinancialTemplateClient financialTemplates;
    private final DocumentStoreService documentStore;
    private final AiGovernanceClient governance;
    private final AuditService audit;
    private final ObjectMapper json;
    private final TransactionTemplate tx;
    /** The identity directory: who is a person ({@link #requireHuman}). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private ActorDirectory directory;
    /** E1: the malware scan, run BEFORE the bytes leave for the module (the DMS scans them again when it stores them). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.dms.integrity.MalwareScanService malwareScan;

    public FinExtractService(FinExtractClient module, FinExtractRunRepository runs,
                             LoanApplicationRepository applications, SpreadVersionRepository spreadVersions,
                             OriginationService origination, FinancialTemplateClient financialTemplates,
                             DocumentStoreService documentStore, AiGovernanceClient governance,
                             AuditService audit, ObjectMapper json, PlatformTransactionManager txm) {
        this.module = module;
        this.runs = runs;
        this.applications = applications;
        this.spreadVersions = spreadVersions;
        this.origination = origination;
        this.financialTemplates = financialTemplates;
        this.documentStore = documentStore;
        this.governance = governance;
        this.audit = audit;
        this.json = json;
        this.tx = new TransactionTemplate(txm);
    }

    // ------------------------------------------------------------------ views

    public record RunView(Long id, String applicationReference, String fileName, Long storedDocId,
                          String contentSha256, String moduleDocumentId, String moduleRunId, String status,
                          String startedBy, Instant startedAt, Instant snapshotAt, String moduleRulebook,
                          String moduleMappingStrategy, boolean modelCalled, boolean advisory,
                          Integer mappedFigureCount, Integer unmappedCount, Map<String, Object> snapshot,
                          String snapshotSha256, String error, String adoptedBy, Instant adoptedAt,
                          String adoptedBasis, Integer adoptedFigureCount, Integer spreadVersionNo,
                          String rejectedBy, Instant rejectedAt, String decisionNote,
                          /** One sentence a reader of the trail can take at face value. */
                          String batchStatement) { }

    public record AdoptRequest(String basis, String gaap, String note) { }

    public record RejectRequest(String reason) { }

    public record AdoptResult(RunView run, SpreadAnalysis spread, List<Map<String, Object>> crossChecks,
                              List<String> warnings) { }

    public Map<String, Object> status() {
        boolean up = module.available();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("module", "finextract");
        m.put("available", up);
        m.put("primaryPath", up ? "FINEXTRACT" : "BUILT_IN_FALLBACK");
        m.put("message", up
                ? "FinExtract is the extraction path for financial statements."
                : "FinExtract is not reachable. The built-in extraction on Doc Intelligence is the offline "
                  + "fallback: it reads fewer lines, and the analyst completes the draft by hand.");
        return m;
    }

    public List<RunView> list(String reference) {
        requireDeal(reference);
        return runs.findByApplicationReferenceOrderByIdDesc(reference).stream().map(this::view).toList();
    }

    // ------------------------------------------------------------------ start

    /** Sends the statement to the module and records a RUNNING run. The bytes are also kept in CPS's DMS. */
    public RunView start(String reference, MultipartFile file, String actor) {
        requireActor(actor);
        LoanApplication app = requireDeal(reference);
        governance.enforce(AiCapability.FINANCIAL_EXTRACTION, app.getJurisdiction());
        if (file == null || file.isEmpty()) {
            throw ApiException.badRequest("file part is required");
        }
        byte[] bytes;
        try {
            bytes = file.getBytes();
        } catch (java.io.IOException e) {
            throw ApiException.badRequest("could not read uploaded file: " + e.getMessage());
        }
        String fileName = file.getOriginalFilename() == null || file.getOriginalFilename().isBlank()
                ? "statement.pdf" : file.getOriginalFilename();

        // E1: a file carrying a malware signature never leaves for the module (nor is it stored).
        if (malwareScan != null) {
            com.helix.common.dms.integrity.MalwareScanner.Result scan = malwareScan.scan(bytes, fileName);
            if (scan.status() == com.helix.common.dms.integrity.MalwareScanner.Status.INFECTED) {
                throw ApiException.conflict("DOCUMENT_QUARANTINED: '" + fileName + "' matched the malware signature "
                        + scan.signature() + " (" + scan.provider() + "); it was not sent to FinExtract");
            }
        }

        // Module first, outside any transaction: SQLite has ONE connection, and an HTTP call made while
        // holding it would stall every other writer in this service for as long as the module takes.
        FinExtractClient.Upload up = module.upload(bytes, fileName, actor);
        String runId = module.startExtraction(up.documentId(), actor);

        Long id = tx.execute(s -> {
            StoredDocument stored = documentStore.store("Application", reference, fileName,
                    file.getContentType(), bytes, actor);
            FinExtractRun run = new FinExtractRun();
            run.setApplicationReference(reference);
            run.setFileName(fileName);
            run.setStoredDocId(stored.getId());
            run.setContentSha256(stored.getSha256());
            run.setModuleDocumentId(up.documentId());
            run.setModuleRunId(runId);
            run.setStatus("RUNNING");
            run.setStartedBy(actor);
            run.setAdvisory(true);
            run = runs.save(run);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("runId", run.getId());
            d.put("moduleRunId", runId);
            d.put("moduleDocumentId", up.documentId());
            d.put("storedDocId", stored.getId());
            d.put("pageCount", up.pageCount());
            audit.human(actor, "FINEXTRACT_RUN_STARTED", "Application", reference,
                    "Sent '%s' to FinExtract for extraction (run %s)".formatted(fileName, runId), d);
            return run.getId();
        });
        return get(reference, id, actor);
    }

    // ------------------------------------------------------------------ read / poll

    /** The run; a RUNNING run is polled once and, when the module has finished, snapshotted. */
    public RunView get(String reference, Long id, String actor) {
        FinExtractRun run = requireRun(reference, id);
        if ("RUNNING".equals(run.getStatus())) {
            pull(run, actor == null || actor.isBlank() ? run.getStartedBy() : actor, false);
            run = requireRun(reference, id);
        }
        return view(run);
    }

    /** Re-reads a READY run from the module (e.g. after an analyst's review there) and re-snapshots it. */
    public RunView refresh(String reference, Long id, String actor) {
        requireActor(actor);
        FinExtractRun run = requireRun(reference, id);
        if (!"READY".equals(run.getStatus()) && !"RUNNING".equals(run.getStatus())) {
            throw ApiException.conflict("Run #%d is %s — only a run not yet adopted or rejected can be re-read"
                    .formatted(id, run.getStatus()));
        }
        pull(run, actor, true);
        return view(requireRun(reference, id));
    }

    private void pull(FinExtractRun run, String actor, boolean resnapshot) {
        Map<String, Object> rec = module.run(run.getModuleRunId(), actor);
        String st = String.valueOf(rec.getOrDefault("status", "")).toLowerCase(Locale.ROOT);
        if ("running".equals(st) || "queued".equals(st) || "pending".equals(st)) {
            return;
        }
        if (!"succeeded".equals(st)) {
            String err = "FinExtract run " + run.getModuleRunId() + " ended " + st;
            Object tail = rec.get("log_tail");
            if (tail != null) {
                String t = String.valueOf(tail);
                err += ": " + t.substring(Math.max(0, t.length() - 600));
            }
            String error = err.length() > 1990 ? err.substring(0, 1990) : err;
            tx.executeWithoutResult(s -> {
                FinExtractRun r = runs.findById(run.getId()).orElseThrow();
                if (!"RUNNING".equals(r.getStatus())) return;
                r.setStatus("FAILED");
                r.setError(error);
                runs.save(r);
                audit.engine("FINEXTRACT_RUN_FAILED", "Application", r.getApplicationReference(), error,
                        Map.of("runId", r.getId(), "moduleRunId", r.getModuleRunId()));
            });
            return;
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> result = rec.get("result") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        LoanApplication app = requireDeal(run.getApplicationReference());
        Snapshot snap = buildSnapshot(result, app);
        String snapJson = write(snap.body());
        String sha = sha256(snapJson);
        tx.executeWithoutResult(s -> {
            FinExtractRun r = runs.findById(run.getId()).orElseThrow();
            boolean first = "RUNNING".equals(r.getStatus());
            if (!first && !(resnapshot && "READY".equals(r.getStatus()))) return;
            String before = r.getSnapshotSha256();
            r.setStatus("READY");
            r.setSnapshot(snapJson);
            r.setSnapshotSha256(sha);
            r.setSnapshotAt(Instant.now());
            r.setModuleRulebook(snap.rulebook());
            r.setModuleMappingStrategy(snap.strategy());
            r.setModelCalled(snap.modelCalled());
            r.setMappedFigureCount(snap.mapped());
            r.setUnmappedCount(snap.unmapped());
            runs.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("runId", r.getId());
            d.put("moduleRunId", r.getModuleRunId());
            d.put("mappedFigures", snap.mapped());
            d.put("unmappedLines", snap.unmapped());
            d.put("moduleMapping", snap.strategy());
            d.put("moduleRulebook", snap.rulebook());
            d.put("mappingSource", snap.mappingSource());
            d.put("snapshotSha256", sha);
            if (!first) d.put("previousSnapshotSha256", before);
            d.put("advisory", true);
            // The MODULE's own record says whether a model mapped the captions; that is what this
            // stamp attributes, never the configuration.
            audit.advisory(snap.modelCalled(), CAPABILITY, first ? "FINEXTRACT_RUN_READY" : "FINEXTRACT_RUN_RESNAPSHOT",
                    "Application", r.getApplicationReference(),
                    "FinExtract run %s ready: %d figure(s) map onto the spread, %d line(s) held back — advisory until a human adopts it"
                            .formatted(r.getModuleRunId(), snap.mapped(), snap.unmapped()), d);
        });
    }

    // ------------------------------------------------------------------ snapshot

    private record Snapshot(Map<String, Object> body, int mapped, int unmapped, String rulebook,
                            String strategy, boolean modelCalled, String mappingSource) { }

    /** Builds CPS's frozen, canonical-chart view of the module's figures. Pure: no writes. */
    @SuppressWarnings("unchecked")
    Snapshot buildSnapshot(Map<String, Object> result, LoanApplication app) {
        FinancialTemplateClient.FinancialTemplate tmpl =
                financialTemplates.resolve(app.getJurisdiction(), app.getSector(), app.getSegment());
        Map<String, String> map = new LinkedHashMap<>(DEFAULT_MAP);
        boolean templateMapped = false;
        for (var e : tmpl.extractionMap().entrySet()) {
            if (e.getKey().contains("__")) {   // FinExtract key shape; other keys belong to doc-intel
                map.put(e.getKey(), e.getValue());
                templateMapped = true;
            }
        }

        Map<String, Object> units = result.get("units") instanceof Map<?, ?> u ? (Map<String, Object>) u : Map.of();
        BigDecimal scale = decimal(units.get("scale_factor"));
        if (scale == null || scale.signum() <= 0) scale = BigDecimal.ONE;
        String unitCurrency = units.get("currency") == null ? null : String.valueOf(units.get("currency"));

        Map<String, Object> mapping = result.get("mapping") instanceof Map<?, ?> mm ? (Map<String, Object>) mm : Map.of();
        String strategy = mapping.get("strategy") == null ? "unknown" : String.valueOf(mapping.get("strategy"));
        boolean modelCalled = mapping.get("llm_calls") instanceof Number n && n.intValue() > 0;
        Map<String, Object> rb = result.get("rulebook") instanceof Map<?, ?> r ? (Map<String, Object>) r : Map.of();
        String rulebook = rb.isEmpty() ? null
                : rb.getOrDefault("line_items_key", "?") + " v" + rb.getOrDefault("version", "?")
                  + " (template " + rb.getOrDefault("target_template_key", "?") + ")";

        // group key "periodKey|basis" → cpsKey → components
        Map<String, Map<String, List<Map<String, Object>>>> groups = new LinkedHashMap<>();
        Map<String, Map<String, Object>> groupMeta = new LinkedHashMap<>();
        List<Map<String, Object>> unmapped = new ArrayList<>();
        List<Map<String, Object>> crossChecks = new ArrayList<>();
        List<String> warnings = new ArrayList<>();

        List<Map<String, Object>> rows = result.get("rows") instanceof List<?> l ? (List<Map<String, Object>>) l : List.of();
        for (Map<String, Object> row : rows) {
            String key = row.get("canonical_key") == null ? null : String.valueOf(row.get("canonical_key"));
            String label = String.valueOf(row.getOrDefault("source_label", "")).replaceAll("[:\\s]+$", "");
            boolean computed = Boolean.TRUE.equals(row.get("is_computed"));
            List<Map<String, Object>> values = row.get("values") instanceof List<?> vl ? (List<Map<String, Object>>) vl : List.of();
            for (Map<String, Object> v : values) {
                Map<String, Object> prov = v.get("provenance") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
                Integer page = prov.get("page_index") instanceof Number n ? n.intValue() : null;
                String periodEnd = v.get("period_end") == null ? null : String.valueOf(v.get("period_end"));
                String display = v.get("period_display") == null ? null : String.valueOf(v.get("period_display"));
                String moduleLabel = v.get("period_label") == null ? null : String.valueOf(v.get("period_label"));
                // One reporting date reaches the module three ways: an ISO period end, "for the year ended
                // 31 March 2025" on the P&L and "as at 31 March 2025" on the balance sheet. They are one
                // period; the date is the key, read off the module's own text, never assumed.
                String resolvedEnd = periodEnd != null ? isoDate(periodEnd) : dateIn(display);
                if (resolvedEnd != null) periodEnd = resolvedEnd;
                String periodKey = periodEnd != null ? periodEnd : display != null ? display : String.valueOf(moduleLabel);
                String basis = v.get("basis") == null ? null : String.valueOf(v.get("basis")).toUpperCase(Locale.ROOT);
                BigDecimal printed = decimal(v.get("value"));
                Map<String, Object> line = new LinkedHashMap<>();
                line.put("moduleKey", key);
                line.put("sourceLabel", label);
                line.put("printedValue", v.get("value"));
                line.put("period", periodKey);
                line.put("basis", basis);
                line.put("page", page == null ? null : page + 1);
                if (printed == null) {
                    unmapped.add(withReason(line, "NOT_A_NUMBER", "the module stated no number"));
                    continue;
                }
                BigDecimal absolute = printed.multiply(scale);
                line.put("value", absolute.doubleValue());
                if (computed) {
                    unmapped.add(withReason(line, "COMPUTED_BY_MODULE",
                            "the module computed this line rather than reading it; only printed figures are adopted"));
                    continue;
                }
                Object vScale = v.get("scale");
                boolean ownScale = vScale != null && decimal(vScale) != null && decimal(vScale).compareTo(BigDecimal.ONE) != 0;
                boolean unitFlags = v.get("unit_flags") instanceof List<?> uf && !uf.isEmpty();
                if (ownScale || unitFlags) {
                    unmapped.add(withReason(line, "UNIT_REVIEW",
                            "the module flagged this figure's unit or scale; it is held back rather than guessed"));
                    continue;
                }
                if (key != null && CROSS_CHECKS.containsKey(key)) {
                    line.put("engineLine", CROSS_CHECKS.get(key));
                    crossChecks.add(line);
                    continue;
                }
                String cps = key == null ? null : map.get(key);
                if (cps == null) {
                    boolean unclassified = key != null && key.startsWith("engine_unclassified");
                    unmapped.add(withReason(line, unclassified ? "UNCLASSIFIED_BY_MODULE" : "NO_MAPPING",
                            unclassified
                                    ? "the module could not place this caption on its chart (mark the statement's sections in FinExtract and re-run)"
                                    : "no canonical spread line is mapped to this module line"));
                    continue;
                }
                String g = periodKey + "|" + (basis == null ? "" : basis);
                final String pe = periodEnd;
                groupMeta.computeIfAbsent(g, k -> {
                    Map<String, Object> meta = new LinkedHashMap<>();
                    meta.put("periodKey", periodKey);
                    meta.put("periodEnd", pe);
                    meta.put("periodDisplays", new LinkedHashSet<String>());
                    meta.put("basis", basis);
                    meta.put("moduleLabels", new LinkedHashSet<String>());
                    meta.put("currency", v.get("currency") != null ? String.valueOf(v.get("currency")) : unitCurrency);
                    return meta;
                });
                ((Set<String>) groupMeta.get(g).get("moduleLabels")).add(String.valueOf(moduleLabel));
                if (display != null) ((Set<String>) groupMeta.get(g).get("periodDisplays")).add(display.trim());
                Map<String, Object> comp = new LinkedHashMap<>();
                comp.put("moduleKey", key);
                comp.put("sourceLabel", label);
                comp.put("value", absolute.doubleValue());
                comp.put("page", page == null ? null : page + 1);
                comp.put("bbox", prov.get("bbox"));
                comp.put("snippet", prov.get("text_snippet"));
                Object conf = v.get("confidence") instanceof Map<?, ?> cm ? ((Map<String, Object>) cm).get("overall") : null;
                comp.put("confidence", conf instanceof Number n ? n.doubleValue() : null);
                groups.computeIfAbsent(g, k -> new LinkedHashMap<>()).computeIfAbsent(cps, k -> new ArrayList<>()).add(comp);
            }
        }

        // A caption can lose its year in the module's reading (a title that wraps onto a second line
        // reads "for the year ended 31 March"). Such a period is grouped with the ONE dated period of
        // the same basis whose day and month it names, and the snapshot says so. With no match, or more
        // than one, it stays a period of its own: CPS never picks a year for it.
        for (String g : new ArrayList<>(groups.keySet())) {
            Map<String, Object> meta = groupMeta.get(g);
            if (meta == null || meta.get("periodEnd") != null) continue;
            int[] dm = dayMonthIn(String.valueOf(meta.get("periodKey")));
            if (dm == null) continue;
            List<String> targets = new ArrayList<>();
            for (String t : groups.keySet()) {
                Map<String, Object> tm = groupMeta.get(t);
                if (t.equals(g) || tm.get("periodEnd") == null
                        || !java.util.Objects.equals(tm.get("basis"), meta.get("basis"))) continue;
                LocalDate d = LocalDate.parse(String.valueOf(tm.get("periodEnd")));
                if (d.getDayOfMonth() == dm[0] && d.getMonthValue() == dm[1]) targets.add(t);
            }
            if (targets.size() != 1) continue;
            String t = targets.get(0);
            for (var e : groups.get(g).entrySet()) {
                groups.get(t).computeIfAbsent(e.getKey(), k -> new ArrayList<>()).addAll(e.getValue());
            }
            ((Set<String>) groupMeta.get(t).get("moduleLabels")).addAll((Set<String>) meta.get("moduleLabels"));
            ((Set<String>) groupMeta.get(t).get("periodDisplays")).addAll((Set<String>) meta.get("periodDisplays"));
            warnings.add(("The module read a period as '%s', with no year. It is the only %s period on this run's %s "
                    + "basis, so its figures are grouped with %s.").formatted(meta.get("periodKey"),
                    LocalDate.parse(String.valueOf(groupMeta.get(t).get("periodEnd"))).format(
                            java.time.format.DateTimeFormatter.ofPattern("d MMMM", Locale.ENGLISH)),
                    meta.get("basis") == null ? "unstated" : meta.get("basis"), groupMeta.get(t).get("periodEnd")));
            groups.remove(g);
            groupMeta.remove(g);
        }

        List<Map<String, Object>> periods = new ArrayList<>();
        int mapped = 0;
        for (var ge : groups.entrySet()) {
            Map<String, Object> meta = groupMeta.get(ge.getKey());
            List<Map<String, Object>> lines = new ArrayList<>();
            for (var le : ge.getValue().entrySet()) {
                Set<String> moduleKeys = new java.util.HashSet<>();
                boolean duplicate = false;
                for (Map<String, Object> c : le.getValue()) duplicate |= !moduleKeys.add(String.valueOf(c.get("moduleKey")));
                if (duplicate) {
                    for (Map<String, Object> c : le.getValue()) {
                        Map<String, Object> u = new LinkedHashMap<>(c);
                        u.put("period", meta.get("periodKey"));
                        u.put("basis", meta.get("basis"));
                        unmapped.add(withReason(u, "CONFLICT",
                                "the module printed this line more than once in the period; neither copy is adopted"));
                    }
                    continue;
                }
                double sum = 0;
                Double minConf = null;
                for (Map<String, Object> c : le.getValue()) {
                    sum += ((Number) c.get("value")).doubleValue();
                    if (c.get("confidence") instanceof Number n) {
                        minConf = minConf == null ? n.doubleValue() : Math.min(minConf, n.doubleValue());
                    }
                }
                Map<String, Object> line = new LinkedHashMap<>();
                line.put("cpsKey", le.getKey());
                line.put("label", CanonicalTaxonomy.label(le.getKey()));
                line.put("value", sum);
                line.put("confidence", minConf);
                line.put("components", le.getValue());
                lines.add(line);
                mapped++;
            }
            Map<String, Object> p = new LinkedHashMap<>(meta);
            Set<?> labels = (Set<?>) meta.get("moduleLabels");
            if (labels.size() > 1) {
                warnings.add(("The module labelled figures of one period (%s) as %s; they are grouped by the period "
                        + "end the module stated, not by its labels.").formatted(meta.get("periodKey"), HumanText.list(labels)));
            }
            p.put("moduleLabels", new ArrayList<>(labels));
            p.put("periodDisplays", new ArrayList<>((Set<?>) meta.get("periodDisplays")));
            p.put("lines", lines);
            periods.add(p);
        }
        // Latest first, which is the spread builder's request order.
        periods.sort(Comparator.comparing((Map<String, Object> p) -> String.valueOf(p.get("periodKey"))).reversed());
        if (rows.isEmpty()) {
            warnings.add("The module returned no line items for this document.");
        }

        Map<String, Object> body = new LinkedHashMap<>();
        body.put("module", "finextract");
        body.put("fileName", result.get("filename"));
        body.put("pageCount", result.get("page_count"));
        body.put("units", units);
        body.put("moduleRulebook", rulebook);
        body.put("moduleMapping", mapping);
        body.put("mappingSource", templateMapped ? "TEMPLATE_MASTER" : "BUILT_IN");
        body.put("financialTemplate", tmpl.templateKey());
        body.put("bases", periods.stream().map(p -> p.get("basis")).distinct().toList());
        body.put("periods", periods);
        body.put("unmapped", unmapped);
        body.put("crossChecks", crossChecks);
        body.put("warnings", warnings);
        return new Snapshot(body, mapped, unmapped.size(), rulebook, strategy, modelCalled,
                templateMapped ? "TEMPLATE_MASTER" : "BUILT_IN");
    }

    private static Map<String, Object> withReason(Map<String, Object> line, String reason, String detail) {
        Map<String, Object> m = new LinkedHashMap<>(line);
        m.put("reason", reason);
        m.put("detail", detail);
        return m;
    }

    // ------------------------------------------------------------------ the human gate

    /**
     * A named human adopts the run as ONE batch on the basis they choose, and the batch drafts an
     * UNCONFIRMED spread (source FINEXTRACT). The adopter is that spread version's maker, so the
     * confirm that releases these figures to rating, capital and pricing must come from someone else.
     */
    @SuppressWarnings("unchecked")
    public AdoptResult adopt(String reference, Long id, AdoptRequest req, String actor) {
        requireActor(actor);
        requireHuman(actor, "adopting a FinExtract run (its AI extraction becomes a draft spread)");
        String basis = req == null || req.basis() == null ? "" : req.basis().trim().toUpperCase(Locale.ROOT);
        if (!Set.of("STANDALONE", "CONSOLIDATED").contains(basis)) {
            throw ApiException.badRequest("basis is required: STANDALONE or CONSOLIDATED (the adopter's choice for this deal)");
        }
        // READ FIRST, OUTSIDE ANY TRANSACTION (refute minor 8). The governance gate and the decision-service
        // lock read are upstream calls; adoption used to make both inside its write transaction (the lock read
        // through spread()), so the single SQLite connection stayed checked out for the whole decision-service
        // round trip. Each repository read below is its own short read; nothing is held across the HTTP calls.
        FinExtractRun pre = requireRun(reference, id);
        if (!"READY".equals(pre.getStatus())) {
            throw ApiException.conflict("Run #%d is %s — only a READY run can be adopted"
                    .formatted(id, pre.getStatus()));
        }
        governance.enforce(AiCapability.FINANCIAL_EXTRACTION, requireDeal(reference).getJurisdiction());
        boolean lockReadOutsideTransaction = origination.assertFinancialsLockOpenBeforeWrite(reference);
        String readSnapshotSha = pre.getSnapshotSha256();

        // THEN ONE SHORT TRANSACTION that re-checks what the reads saw and writes: the run is still READY
        // with the snapshot that was read (a concurrent adopt / reject / refresh is a 409, not a double
        // adoption), and the status half of the lock is re-checked inside the spread write.
        return tx.execute(s -> {
            FinExtractRun run = requireRun(reference, id);
            if (!"READY".equals(run.getStatus())) {
                throw ApiException.conflict("Run #%d is %s — only a READY run can be adopted"
                        .formatted(id, run.getStatus()));
            }
            if (!java.util.Objects.equals(readSnapshotSha, run.getSnapshotSha256())) {
                throw ApiException.conflict(("Run #%d's snapshot changed while it was being adopted (sha256 %s -> %s) "
                        + "— re-read the run and adopt again").formatted(id, readSnapshotSha, run.getSnapshotSha256()));
            }
            LoanApplication app = requireDeal(reference);
            Map<String, Object> snap = read(run.getSnapshot());
            List<Map<String, Object>> periods = (List<Map<String, Object>>) snap.getOrDefault("periods", List.of());
            List<String> warnings = new ArrayList<>();
            List<Map<String, Object>> chosen = new ArrayList<>();
            Set<String> stated = new LinkedHashSet<>();
            for (Map<String, Object> p : periods) {
                Object b = p.get("basis");
                stated.add(b == null ? "NONE" : String.valueOf(b));
                if (b == null) {
                    chosen.add(p);
                    warnings.add("The module stated no basis for period %s; it is adopted as %s on the adopter's declaration."
                            .formatted(p.get("periodKey"), basis));
                } else if (basis.equalsIgnoreCase(String.valueOf(b))) {
                    chosen.add(p);
                }
            }
            if (chosen.isEmpty()) {
                throw ApiException.conflict("Run #%d holds no %s figures — the module stated: %s"
                        .formatted(id, basis, String.join(", ", stated)));
            }
            // Two groups for one period (a stated basis AND none) would be two columns for one year.
            Map<String, Map<String, Object>> byPeriod = new TreeMap<>(Comparator.reverseOrder());
            for (Map<String, Object> p : chosen) {
                String k = String.valueOf(p.get("periodKey"));
                if (byPeriod.containsKey(k)) {
                    throw ApiException.conflict(("Run #%d states period %s both with and without a basis; "
                            + "resolve it in FinExtract and re-read the run").formatted(id, k));
                }
                byPeriod.put(k, p);
            }

            int batchSize = 0;
            for (Map<String, Object> p : byPeriod.values()) batchSize += ((List<?>) p.get("lines")).size();
            String gaap = req.gaap() != null && !req.gaap().isBlank() ? req.gaap().trim().toUpperCase(Locale.ROOT)
                    : gaapOf(run.getModuleRulebook());
            int pos = 0;
            List<SpreadRequest.PeriodInput> inputs = new ArrayList<>();
            for (Map<String, Object> p : byPeriod.values()) {
                Map<String, SpreadRequest.LineInput> lines = new LinkedHashMap<>();
                for (Map<String, Object> l : (List<Map<String, Object>>) p.get("lines")) {
                    pos++;
                    List<Map<String, Object>> comps = (List<Map<String, Object>>) l.get("components");
                    Set<String> pages = new LinkedHashSet<>();
                    for (Map<String, Object> c : comps) if (c.get("page") != null) pages.add("p" + c.get("page"));
                    String coords = "batch#%d %d/%d".formatted(run.getId(), pos, batchSize)
                            + (comps.size() > 1 ? " · sum of " + comps.size() + " lines" : bboxOf(comps.get(0)));
                    Double conf = l.get("confidence") instanceof Number n ? n.doubleValue() : null;
                    lines.put(String.valueOf(l.get("cpsKey")), new SpreadRequest.LineInput(
                            ((Number) l.get("value")).doubleValue(),
                            "FinExtract run " + run.getModuleRunId() + " · " + run.getFileName(),
                            pages.isEmpty() ? null : String.join(",", pages), coords, conf));
                }
                String currency = p.get("currency") != null && !String.valueOf(p.get("currency")).isBlank()
                        ? String.valueOf(p.get("currency")).toUpperCase(Locale.ROOT)
                        : (app.getCurrency() == null || app.getCurrency().isBlank() ? "INR" : app.getCurrency());
                if (p.get("currency") == null) {
                    warnings.add("The module stated no currency for period %s; the deal currency %s is assumed."
                            .formatted(p.get("periodKey"), currency));
                }
                String periodEnd = isoDate(p.get("periodEnd"));
                inputs.add(new SpreadRequest.PeriodInput(periodLabel(p), gaap, currency, null, periodEnd,
                        null, null, null, lines));
            }
            String note = "Drafted from FinExtract batch #%d (%s, %d figures) — adopted by %s; a second human confirms"
                    .formatted(run.getId(), basis, batchSize, actor)
                    + (req.note() == null || req.note().isBlank() ? "" : " · " + req.note().trim());
            SpreadAnalysis result = origination.spreadAfterLockRead(reference, new SpreadRequest(inputs, null, "FINEXTRACT",
                    note.length() > 250 ? note.substring(0, 250) : note), actor);
            Integer versionNo = spreadVersions.findTopByApplicationIdOrderByVersionNoDesc(app.getId())
                    .map(SpreadVersion::getVersionNo).orElse(null);

            for (FinExtractRun prior : runs.findByApplicationReferenceAndStatus(reference, "ADOPTED")) {
                prior.setStatus("SUPERSEDED");
                runs.save(prior);
            }
            run.setStatus("ADOPTED");
            run.setAdvisory(false);
            run.setAdoptedBy(actor);
            run.setAdoptedAt(Instant.now());
            run.setAdoptedBasis(basis);
            run.setAdoptedFigureCount(batchSize);
            run.setSpreadVersionNo(versionNo);
            run.setDecisionNote(req.note() == null ? null : truncate(req.note(), 500));
            runs.save(run);

            List<Map<String, Object>> checks = crossChecks(snap, result, byPeriod.keySet());
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("batchId", run.getId());
            d.put("batchSize", batchSize);
            d.put("acceptance", "BATCH");
            d.put("basis", basis);
            d.put("moduleRunId", run.getModuleRunId());
            d.put("snapshotSha256", run.getSnapshotSha256());
            d.put("periods", new ArrayList<>(byPeriod.keySet()));
            d.put("heldBack", run.getUnmappedCount());
            d.put("spreadVersionNo", versionNo);
            d.put("spreadConfirmed", result.spreadConfirmed());
            d.put("moduleModelCalled", run.isModelCalled());
            // Measured where the decision-service lock read ran, not assumed: false would mean the read held
            // the single SQLite connection for the round trip.
            d.put("lockReadOutsideTransaction", lockReadOutsideTransaction);
            d.put("warnings", warnings);
            audit.human(actor, "FINEXTRACT_BATCH_ADOPTED", "Application", reference,
                    ("%s accepted FinExtract run %s as ONE batch of %d figures (%s) — a batch acceptance, not a "
                            + "check of each figure. It drafted spread version %s, which a second human must confirm.")
                            .formatted(actor, run.getModuleRunId(), batchSize, basis, versionNo), d);
            return new AdoptResult(view(run), result, checks, warnings);
        });
    }

    public RunView reject(String reference, Long id, RejectRequest req, String actor) {
        requireActor(actor);
        requireHuman(actor, "rejecting a FinExtract run");
        String reason = req == null || req.reason() == null ? "" : req.reason().trim();
        if (reason.isEmpty()) {
            throw ApiException.badRequest("reason is required to reject a FinExtract run");
        }
        return tx.execute(s -> {
            FinExtractRun run = requireRun(reference, id);
            if (!"READY".equals(run.getStatus()) && !"FAILED".equals(run.getStatus())) {
                throw ApiException.conflict("Run #%d is %s — only a READY or FAILED run can be rejected"
                        .formatted(id, run.getStatus()));
            }
            run.setStatus("REJECTED");
            run.setRejectedBy(actor);
            run.setRejectedAt(Instant.now());
            run.setDecisionNote(truncate(reason, 500));
            runs.save(run);
            audit.human(actor, "FINEXTRACT_RUN_REJECTED", "Application", reference,
                    "Rejected FinExtract run %s: %s".formatted(run.getModuleRunId(), reason),
                    Map.of("runId", run.getId(), "moduleRunId", run.getModuleRunId(), "reason", reason));
            return view(run);
        });
    }

    public byte[] pageImage(String reference, Long id, int page, String actor) {
        FinExtractRun run = requireRun(reference, id);
        if (page < 1) throw ApiException.badRequest("page is 1-based");
        return module.pageImage(run.getModuleDocumentId(), page - 1,
                actor == null || actor.isBlank() ? run.getStartedBy() : actor);
    }

    // ------------------------------------------------------------------ helpers

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> crossChecks(Map<String, Object> snap, SpreadAnalysis result, Set<String> periodKeys) {
        List<Map<String, Object>> out = new ArrayList<>();
        List<Map<String, Object>> printed = (List<Map<String, Object>>) snap.getOrDefault("crossChecks", List.of());
        List<String> ordered = new ArrayList<>(periodKeys);   // latest first, same order as the spread
        for (Map<String, Object> c : printed) {
            int idx = ordered.indexOf(String.valueOf(c.get("period")));
            if (idx < 0 || idx >= result.periods().size()) continue;
            String line = String.valueOf(c.get("engineLine"));
            Double engine = result.periods().get(idx).lines().stream()
                    .filter(cell -> line.equals(cell.taxonomyKey())).map(cell -> cell.value()).findFirst().orElse(null);
            double printedValue = ((Number) c.get("value")).doubleValue();
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("line", line);
            m.put("period", c.get("period"));
            m.put("printed", printedValue);
            m.put("engine", engine);
            m.put("agree", engine != null && Math.abs(engine - printedValue) <= 0.5);
            m.put("page", c.get("page"));
            m.put("note", "The engine computes this line; the printed figure is shown for comparison and is never adopted.");
            out.add(m);
        }
        return out;
    }

    private static String bboxOf(Map<String, Object> comp) {
        if (comp.get("bbox") instanceof Map<?, ?> b) {
            return " · bbox " + round(b.get("x0")) + "," + round(b.get("y0")) + "," + round(b.get("x1")) + "," + round(b.get("y1"));
        }
        return "";
    }

    private static String round(Object o) {
        return o instanceof Number n ? String.format(Locale.ROOT, "%.3f", n.doubleValue()) : "?";
    }

    @SuppressWarnings("unchecked")
    private static String periodLabel(Map<String, Object> p) {
        // Prefer the flow statement's caption ("for the year ended 31 March 2025") over the balance
        // sheet's ("as at 31 March 2025"): a spread period is the year the P&L covers.
        List<String> displays = p.get("periodDisplays") instanceof List<?> l ? (List<String>) l : List.of();
        String display = displays.stream().filter(d -> d.toLowerCase(Locale.ROOT).matches(".*\\b(year|period|months?)\\s+ended\\b.*"))
                .findFirst().orElse(displays.isEmpty() ? null : displays.get(0));
        if (display != null && !display.isBlank()) {
            String s = display.trim().replaceFirst("(?i)^for\\s+the\\s+", "");
            s = Character.toUpperCase(s.charAt(0)) + s.substring(1);
            return s.length() > 60 ? s.substring(0, 60) : s;
        }
        Object end = p.get("periodEnd");
        return end != null ? "Period ended " + end : String.valueOf(p.get("periodKey"));
    }

    private static final java.util.regex.Pattern DMY = java.util.regex.Pattern.compile(
            "(?i)\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?,?\\s+(\\d{4})\\b");
    private static final java.util.regex.Pattern MDY = java.util.regex.Pattern.compile(
            "(?i)\\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?\\s+(\\d{1,2}),?\\s+(\\d{4})\\b");
    private static final List<String> MONTHS = List.of("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec");

    private static final java.util.regex.Pattern DM = java.util.regex.Pattern.compile(
            "(?i)\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\b");

    /** Day and month of a caption that names them without a year ("for the year ended 31 March"). */
    static int[] dayMonthIn(String text) {
        if (text == null) return null;
        java.util.regex.Matcher m = DM.matcher(text);
        if (!m.find()) return null;
        int[] out = {Integer.parseInt(m.group(1)), MONTHS.indexOf(m.group(2).toLowerCase(Locale.ROOT).substring(0, 3)) + 1};
        return m.find() ? null : out;
    }

    /** The one date a caption like "as at 31 March 2025" states, or null when it states none (or several). */
    static String dateIn(String text) {
        if (text == null) return null;
        String iso = isoDate(text.trim());
        if (iso != null) return iso;
        java.util.Set<String> found = new LinkedHashSet<>();
        java.util.regex.Matcher m = DMY.matcher(text);
        while (m.find()) found.add(date(m.group(3), m.group(2), m.group(1)));
        m = MDY.matcher(text);
        while (m.find()) found.add(date(m.group(3), m.group(1), m.group(2)));
        found.remove(null);
        return found.size() == 1 ? found.iterator().next() : null;
    }

    private static String date(String y, String mon, String d) {
        try {
            return LocalDate.of(Integer.parseInt(y), MONTHS.indexOf(mon.toLowerCase(Locale.ROOT).substring(0, 3)) + 1,
                    Integer.parseInt(d)).toString();
        } catch (Exception e) {
            return null;
        }
    }

    private static String isoDate(Object o) {
        if (o == null) return null;
        try {
            return LocalDate.parse(String.valueOf(o)).toString();
        } catch (Exception e) {
            return null;
        }
    }

    private static String gaapOf(String rulebook) {
        String r = rulebook == null ? "" : rulebook.toLowerCase(Locale.ROOT);
        if (r.contains("usgaap")) return "US_GAAP";
        if (r.contains("ifrs") || r.contains("_hk")) return "IFRS";
        return "IND_AS";
    }

    private static BigDecimal decimal(Object o) {
        if (o == null) return null;
        if (o instanceof Number n) return new BigDecimal(n.toString());
        String s = String.valueOf(o).trim().replace(",", "");
        if (s.isEmpty()) return null;
        try {
            return new BigDecimal(s);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private RunView view(FinExtractRun r) {
        String statement = switch (r.getStatus()) {
            case "RUNNING" -> "FinExtract is extracting. Nothing has reached the spread.";
            case "READY" -> "Advisory snapshot: %d figure(s) would draft the spread, %d line(s) are held back. Nothing has reached the spread."
                    .formatted(nz(r.getMappedFigureCount()), nz(r.getUnmappedCount()));
            case "ADOPTED", "SUPERSEDED" -> ("Accepted as ONE batch of %d figures (%s) by %s — a batch acceptance, not a check of each "
                    + "figure. Drafted spread version %s; the adopter cannot confirm it.%s")
                    .formatted(nz(r.getAdoptedFigureCount()), r.getAdoptedBasis(), r.getAdoptedBy(), r.getSpreadVersionNo(),
                            "SUPERSEDED".equals(r.getStatus()) ? " A later adoption has since rebuilt the spread." : "");
            case "REJECTED" -> "Rejected by %s. Nothing reached the spread.".formatted(r.getRejectedBy());
            case "FAILED" -> "The module's run failed. Nothing reached the spread.";
            default -> r.getStatus();
        };
        return new RunView(r.getId(), r.getApplicationReference(), r.getFileName(), r.getStoredDocId(),
                r.getContentSha256(), r.getModuleDocumentId(), r.getModuleRunId(), r.getStatus(), r.getStartedBy(),
                r.getStartedAt(), r.getSnapshotAt(), r.getModuleRulebook(), r.getModuleMappingStrategy(),
                r.isModelCalled(), r.isAdvisory(), r.getMappedFigureCount(), r.getUnmappedCount(),
                r.getSnapshot() == null ? null : read(r.getSnapshot()), r.getSnapshotSha256(), r.getError(),
                r.getAdoptedBy(), r.getAdoptedAt(), r.getAdoptedBasis(), r.getAdoptedFigureCount(),
                r.getSpreadVersionNo(), r.getRejectedBy(), r.getRejectedAt(), r.getDecisionNote(), statement);
    }

    private static int nz(Integer i) {
        return i == null ? 0 : i;
    }

    private LoanApplication requireDeal(String reference) {
        return applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));
    }

    private FinExtractRun requireRun(String reference, Long id) {
        FinExtractRun run = runs.findById(id).orElseThrow(() -> ApiException.notFound("No FinExtract run: " + id));
        if (!reference.equals(run.getApplicationReference())) {
            throw ApiException.notFound("FinExtract run #%d does not belong to %s".formatted(id, reference));
        }
        return run;
    }

    /**
     * The adoption and the rejection are a PERSON's acts — each is stamped {@code audit.human}. Is this a person
     * is the principal KIND, not the name ({@link ActorDirectory#principalKind}: the system / engine name rule,
     * the identity's declared kind, then the AI_AGENT role): a {@code system.*} principal or an AI_AGENT holder
     * is refused 403 {@code forbiddenAutonomy} naming its kind, as every other person-only gate refuses it. Only a
     * non-blank X-Actor used to be checked, so an integration holding AI_AGENT could adopt the module's own AI
     * extraction and the trail recorded it as a human decision. No directory wired (a bare test context): the
     * name rule alone decides.
     */
    private void requireHuman(String actor, String act) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : directory == null ? PrincipalKind.HUMAN
                : directory.principalKind(actor);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act")
                    .formatted(actor, kind == null ? "unresolved" : kind, act));
        }
    }

    private static void requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a FinExtract run is started, adopted or rejected by a named human");
        }
    }

    private Map<String, Object> read(String s) {
        try {
            return json.readValue(s, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            log.warn("Unreadable FinExtract snapshot: {}", e.getMessage());
            return Map.of("unreadable", true);
        }
    }

    private String write(Object o) {
        try {
            return json.writeValueAsString(o);
        } catch (Exception e) {
            throw new IllegalStateException("Could not serialise FinExtract snapshot", e);
        }
    }

    private static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    private static String truncate(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
