package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.lang.ShippedLanguage;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.MasterRecordDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.dto.DocGenDtos.AddClauseRequest;
import com.helix.decision.entity.ConditionPrecedent;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.GeneratedDocument;
import com.helix.decision.repo.ConditionPrecedentRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.GeneratedDocumentRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Document generation (PRD: template-driven proposal/facility-letter generation
 * with clause add/remove and a human-confirm gate). Pulls the {@code DOC_TEMPLATE_MASTER}
 * for the clause skeleton and {@code TNC_MASTER} for canonical clause text, weaves in
 * the live deal facts (borrower, amount, rating, hurdle/RAROC), and assembles HTML.
 *
 * <p>Every generated document starts in {@code DRAFT} and is an audited AI suggestion.
 * Confirmation records human accountability for the final wording; the document is
 * never auto-issued and is governance-only — it does <b>not</b> alter spreads,
 * rating, capital, or limits.
 *
 * <p>The lifecycle is {@code DRAFT → CONFIRMED → (WITHDRAWN)}. Clause surgery is DRAFT-only;
 * confirmation is a two-human act (maker &ne; checker); and withdrawal — the only transition that
 * unwinds that act — is gated to match, see {@link #withdraw}.
 */
@Service
public class DocGenService {

    private static final List<String> ALLOWED_STATUS = List.of("DRAFT", "CONFIRMED", "ISSUED", "WITHDRAWN");

    /**
     * Statuses in which the document carries a completed human confirm-lock. Deliberately the same
     * set as {@code DocumentVersionService.LOCKED_STATUSES} and
     * {@code DocumentExecutionService.ENROLLABLE_SOURCE_STATUS}: one definition of "this document
     * has been signed off" across the document lifecycle.
     */
    private static final Set<String> CONFIRM_LOCKED_STATUS = Set.of("CONFIRMED", "ISSUED");

    /** Minimum withdrawal reason for a confirm-locked document; mirrors R9-G's supersede reason. */
    private static final int MIN_WITHDRAW_REASON = 10;

    /** G1: the row lock behind this service's human decision gates on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    /** The confirm's lock namespace (one per document; registered so {@code lockAll} accepts it). */
    static final String DOC_LOCK = com.helix.common.db.KeyedLock.register("generated-document");

    /** U2 lane e: confirm reads the charges BEFORE its write transaction, then locks and re-checks inside it. */
    private TransactionTemplate tx;

    @org.springframework.beans.factory.annotation.Autowired
    void setTransactionManager(PlatformTransactionManager transactionManager) {
        this.tx = new TransactionTemplate(transactionManager);
    }

    /** U2 lane e: the deal's charges schedule, woven only into a template naming {@code charges_schedule}. */
    private com.helix.decision.charges.ChargesService charges;

    @org.springframework.beans.factory.annotation.Autowired
    void setCharges(com.helix.decision.charges.ChargesService charges) {
        this.charges = charges;
    }

    static final String CHARGES_CLAUSE = "charges_schedule";

    static boolean namesChargesClause(List<String> clauseKeys) {
        if (clauseKeys == null) return false;
        for (Object k : clauseKeys) {
            if (k != null && CHARGES_CLAUSE.equals(String.valueOf(k).strip().toLowerCase(java.util.Locale.ROOT))) return true;
        }
        return false;
    }

    /**
     * Weaves the charges read's lines ({@code charges}) and per-currency totals ({@code chargesTotals}), or refuses
     * before anything is saved: 409 {@code CHARGES_NOT_STATED} (no line, or a NOT_STATED line, named) and 409
     * {@code CHARGE_WAIVER_PENDING}; an outage is the read's own 502. The letter never prints "no charges". Returns the
     * fingerprint of the charges woven, stored on the document for its confirm to compare.
     */
    @SuppressWarnings("unchecked")
    private String weaveCharges(String reference, Map<String, Object> vars) {
        com.helix.decision.charges.ChargesService.Snapshot snap = charges.snapshot(reference);
        Map<String, Object> read = snap.read();
        List<Map<String, Object>> lines = (List<Map<String, Object>>) read.getOrDefault("lines", List.of());
        if (lines.isEmpty()) {
            throw ApiException.conflict("CHARGES_NOT_STATED: the template names the charges_schedule clause, and no"
                    + " charge schedule in force applies to " + reference + "; nothing was generated");
        }
        List<String> notStated = new ArrayList<>();
        List<String> pending = new ArrayList<>();
        for (Map<String, Object> l : lines) {
            String name = l.get("chargeCode") + " on " + l.get("facilityRef");
            if (!"STATED".equals(l.get("status"))) notStated.add(name);
            if (l.get("pendingWaiverId") != null) pending.add(name + " (waiver " + l.get("pendingWaiverId") + ")");
        }
        if (!notStated.isEmpty()) {
            throw ApiException.conflict("CHARGES_NOT_STATED: the charges " + com.helix.common.web.HumanText.list(notStated)
                    + " are not stated, so the charges_schedule clause cannot be printed; nothing was generated");
        }
        if (!pending.isEmpty()) {
            throw ApiException.conflict("CHARGE_WAIVER_PENDING: a waiver awaits a decision on "
                    + com.helix.common.web.HumanText.list(pending) + "; nothing was generated");
        }
        vars.put("charges", lines);
        vars.put("chargesTotals", read.getOrDefault("totals", List.of()));
        return snap.fingerprint();
    }

    /**
     * The document confirm's charges rule. It applies to a document generated on the charges (it holds a charges
     * fingerprint) or naming the {@code charges_schedule} clause now; every other document confirms exactly as before,
     * with no charges read. Such a document is confirmed only when no waiver awaits a decision on its lines (409
     * {@code CHARGE_WAIVER_PENDING}) and the charges now are the ones it was generated on (409
     * {@code CHARGES_MOVED}). A document naming the clause with no fingerprint (a clause added by hand, or one
     * generated before decision V99.8.441) has no record of the charges it states, so it is refused
     * {@code CHARGES_MOVED} too: generate it again.
     */
    static boolean carriesCharges(GeneratedDocument d) {
        return d.getChargesFingerprint() != null || namesChargesClause(d.getClauseOrder());
    }

    private void requireChargesUnchanged(GeneratedDocument d, com.helix.decision.charges.ChargesService.Snapshot now) {
        String ref = d.getApplicationReference();
        if (now == null) {
            // the document came to carry charges between the read before this transaction and the lock
            throw ApiException.conflict("CHARGES_MOVED: document " + d.getId() + " changed while it was being"
                    + " confirmed; nothing was confirmed, confirm it again");
        }
        com.helix.decision.charges.ChargesService.WaiversNow w = charges.waiversNow(now);
        if (!w.pending().isEmpty()) {
            throw ApiException.conflict("CHARGE_WAIVER_PENDING: a waiver awaits a decision on "
                    + com.helix.common.web.HumanText.list(w.pending()) + ", so document " + d.getId() + " of " + ref
                    + " cannot be confirmed until it is decided; nothing was confirmed");
        }
        // a waiver proposed and decided between the read before the transaction and the lock: the fingerprint below
        // was taken on the rows before it, so it is not compared; the confirmer reads the charges again
        if (!w.state().equals(now.waiverState())) {
            throw ApiException.conflict("CHARGES_MOVED: a waiver of " + ref + " was decided while document "
                    + d.getId() + " was being confirmed; nothing was confirmed, confirm it again");
        }
        if (d.getChargesFingerprint() == null) {
            throw ApiException.conflict("CHARGES_MOVED: document " + d.getId() + " carries the " + CHARGES_CLAUSE
                    + " clause but no record of the charges it was generated on, so it cannot be confirmed; generate"
                    + " it again");
        }
        if (!d.getChargesFingerprint().equals(now.fingerprint())) {
            throw ApiException.conflict("CHARGES_MOVED: the charges of " + ref + " have changed since document "
                    + d.getId() + " was generated, so it cannot be confirmed; generate it again");
        }
    }

    private final GeneratedDocumentRepository docs;
    private final UpstreamClient upstream;
    private final AuditService audit;
    private final CreditDecisionRepository decisions;
    private final ConditionPrecedentRepository conditionsPrecedent;
    private final LlmClient llm;

    public DocGenService(GeneratedDocumentRepository docs, UpstreamClient upstream, AuditService audit,
                         CreditDecisionRepository decisions, ConditionPrecedentRepository conditionsPrecedent,
                         LlmClient llm) {
        this.docs = docs;
        this.upstream = upstream;
        this.audit = audit;
        this.decisions = decisions;
        this.conditionsPrecedent = conditionsPrecedent;
        this.llm = llm;
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> listTemplates() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (MasterRecordDto m : upstream.masters("DOC_TEMPLATE_MASTER")) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("recordKey", m.recordKey());
            row.put("format", m.payload().getOrDefault("format", "DOCX"));
            row.put("clauses", m.payload().getOrDefault("clauses", List.of()));
            out.add(row);
        }
        return out;
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> listTncClauses() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (MasterRecordDto m : upstream.masters("TNC_MASTER")) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("recordKey", m.recordKey());
            row.put("text", m.payload().getOrDefault("text", ""));
            row.put("appliesTo", m.payload().getOrDefault("appliesTo", "ALL"));
            out.add(row);
        }
        return out;
    }

    // --------------------------------------------------- generate

    @Transactional
    public GeneratedDocument generate(String reference, String templateKey, Map<String, Object> variables, String actor) {
        return generateInternal(reference, templateKey, variables, null, actor);
    }

    /**
     * The canonical {@code DOC_TEMPLATE_MASTER} recordKey for a caller-supplied key (template
     * lookup is case-insensitive), or null when no such template exists. Used by the version-chain
     * service so {@code facility_agreement} and {@code FACILITY_AGREEMENT} append to ONE chain
     * instead of silently forking two.
     */
    @Transactional(readOnly = true)
    public String canonicalTemplateKey(String templateKey) {
        MasterRecordDto m = findTemplate(templateKey);
        return m == null ? null : m.recordKey();
    }

    /**
     * PRE-POPULATED generation (R9-G): the same template assembly, plus the deal's own
     * deterministic data woven in — facilities and sublimits, collateral and its perfection state,
     * covenants, conditions precedent, the approved DoA authority and named approver, and the
     * authoritative rating / pricing figures — followed by a figure-provenance appendix that names
     * the source of record for every substituted value.
     *
     * <p>The pack supplies FIGURES only; it never drafts prose. Any model-polished clause text keeps
     * its existing advisory badge, {@code audit.advisory} stamp and human-confirm gate, and can neither
     * supply nor alter one of these figures. Passing {@code pack == null} is exactly
     * {@link #generate}, so every existing caller is byte-identical.</p>
     */
    @Transactional
    public GeneratedDocument generatePrepopulated(String reference, String templateKey,
                                                  Map<String, Object> variables,
                                                  DealDataPackService.DataPack pack, String actor) {
        return generateInternal(reference, templateKey, variables, pack, actor);
    }

    @SuppressWarnings("unchecked")
    private GeneratedDocument generateInternal(String reference, String templateKey,
                                               Map<String, Object> variables,
                                               DealDataPackService.DataPack pack, String actor) {
        DealEnvelopeDto env = upstream.envelope(reference);
        RiskSummaryDto rs;
        try { rs = upstream.riskSummary(reference); } catch (Exception e) { rs = null; }
        MasterRecordDto template = findTemplate(templateKey);
        if (template == null) throw ApiException.notFound("No DOC_TEMPLATE_MASTER: " + templateKey);
        // Theme O (week 4): the document's second language, if any (null = English only, the shipped state: nothing
        // else is read), and the governed clause text, both strict — an outage is a 502 and nothing is saved.
        DocLanguage docLang = documentLanguage(reference, template.recordKey());
        ClauseTexts texts = ClauseTexts.of(upstream.mastersStrict(ClauseTexts.MASTER));

        Map<String, Object> vars = new LinkedHashMap<>();
        if (variables != null) vars.putAll(variables);
        // Deterministic pre-population takes precedence over the generic envelope defaults below
        // (it carries the same figures plus the approval / covenant / CP context), but never over an
        // explicit caller-supplied variable.
        if (pack != null) {
            for (Map.Entry<String, Object> e : pack.vars().entrySet()) vars.putIfAbsent(e.getKey(), e.getValue());
        }
        vars.putIfAbsent("borrower", env.counterpartyName());
        vars.putIfAbsent("jurisdiction", env.jurisdiction());
        vars.putIfAbsent("amount", env.totalProposedAmount());
        vars.putIfAbsent("currency", env.currency());
        vars.putIfAbsent("tenorMonths", env.tenorMonths());
        if (rs != null && rs.rating() != null) {
            vars.putIfAbsent("grade", rs.rating().finalGrade());
            vars.putIfAbsent("pd", rs.rating().pd());
        }
        if (rs != null && rs.pricing() != null) {
            vars.putIfAbsent("rate", rs.pricing().recommendedRate());
            vars.putIfAbsent("raroc", rs.pricing().raroc());
        }
        // A sanction letter weaves in the deterministic per-facility table + the decision's
        // conditions of sanction; every other template renders exactly as before (unchanged).
        if ("SANCTION_LETTER".equalsIgnoreCase(templateKey)) {
            enrichSanctionVars(reference, vars);
        }

        // Theme K: an optional first-match `variants` list picks the clause set by deal facts
        // (DealSelector keys). A template with no variants — every shipped one — is untouched.
        Map<String, Object> variant = selectVariant(templateKey, template.payload(), env);
        Map<String, Object> clauseSource = variant != null ? variant : template.payload();
        List<String> clauseKeys = (List<String>) clauseSource.getOrDefault("clauses",
                template.payload().getOrDefault("clauses", com.helix.common.policy.DocTemplateClauses.DEFAULT));
        // U2 lane e: only a template whose clauses name charges_schedule weaves the charges (every other document's
        // clauses, html and stored variables are unchanged); a caller's `charges` is overwritten, never kept.
        String chargesFingerprint = namesChargesClause(clauseKeys) ? weaveCharges(reference, vars) : null;
        String sourceLabel = variant != null
                ? "template:" + templateKey + "#" + variant.get("id") : "template:" + templateKey;
        List<String> order = new ArrayList<>();
        Map<String, Object> clauses = new LinkedHashMap<>();
        for (String key : clauseKeys) {
            String body = renderTemplateClause(texts, key, vars);
            order.add(key);
            // Template clauses are system-authored trusted HTML (see renderTemplateClause).
            String enTitle = texts.title(ShippedLanguage.CODE, key);
            clauses.put(key, clauseRow(enTitle != null ? enTitle : humanise(key), body, sourceLabel, true));
        }
        // Theme O: the second language's text for every template clause, or — when any clause lacks ACTIVE text in it —
        // an English-only document that says so. A column never mixes languages.
        List<String> languages = null;
        String languageNote = null;
        List<String> missingClauses = new ArrayList<>();
        if (docLang != null && docLang.notBilingual() != null) {
            // U3 lane f: the language's script has no bundled print face of its direction — English only, stated.
            languageNote = "Not bilingual: " + docLang.notBilingual() + " — the document is in English only";
        } else if (docLang != null) {
            Map<String, Map<String, Object>> second = new LinkedHashMap<>();
            for (String key : clauseKeys) {
                String arBody = texts.render(docLang.code(), key, vars, values);
                String arTitle = texts.title(docLang.code(), key);
                if (arBody == null || arTitle == null) { missingClauses.add(key); continue; }
                Map<String, Object> t = new LinkedHashMap<>();
                t.put("title", arTitle);
                t.put("body", arBody);
                t.put("source", sourceLabel);
                t.put("trustedHtml", true);
                t.put("stale", false);
                second.put(key, t);
            }
            if (missingClauses.isEmpty()) {
                languages = List.of(ShippedLanguage.CODE, docLang.code());
                for (Map.Entry<String, Map<String, Object>> e : second.entrySet()) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> row = (Map<String, Object>) clauses.get(e.getKey());
                    Map<String, Object> byLang = new LinkedHashMap<>();
                    byLang.put(docLang.code(), e.getValue());
                    row.put("texts", byLang);
                }
                Map<String, Object> docTexts = new LinkedHashMap<>(docLang.labels());
                docTexts.put("title", docLang.title());
                // U3 lane f: the column's direction and script are pinned on the document, stored only off the legacy
                // (rtl, ARABIC) pair — absent reads rtl / ARABIC — so an Arabic document's JSON is unchanged.
                if (!(LEGACY_DIRECTION.equals(docLang.direction()) && LEGACY_SCRIPT.equals(docLang.script()))) {
                    docTexts.put("direction", docLang.direction());
                    docTexts.put("script", docLang.script());
                }
                vars.put(DOCUMENT_TEXTS, new LinkedHashMap<>(Map.of(docLang.code(), docTexts)));
            } else {
                languageNote = ("Not bilingual: no active %s text for %s — the document is in English only")
                        .formatted(docLang.code(), com.helix.common.web.HumanText.list(missingClauses));
            }
        }
        // Pre-populated schedules append AFTER the template clauses; a clauseRef the template
        // already defines is left alone (the template wins on its own ground).
        if (pack != null) {
            for (Map.Entry<String, String> e : pack.scheduleClauses().entrySet()) {
                if (clauses.containsKey(e.getKey())) continue;
                order.add(e.getKey());
                clauses.put(e.getKey(), clauseRow(
                        pack.scheduleTitles().getOrDefault(e.getKey(), humanise(e.getKey())),
                        e.getValue(), "prepopulated:source-of-record", true));
            }
        }

        GeneratedDocument d = new GeneratedDocument();
        d.setApplicationReference(reference);
        d.setTemplateKey(templateKey);
        d.setFormat(String.valueOf(variant != null && variant.get("format") != null
                ? variant.get("format") : template.payload().getOrDefault("format", "DOCX")));
        d.setTitle(String.format("%s — %s", humanise(templateKey), env.counterpartyName()));
        d.setClauseOrder(order);
        d.setClauses(clauses);
        d.setVariables(vars);
        d.setStatus("DRAFT");
        d.setAdvisory(true);
        d.setGeneratedBy(actor);
        if (languages != null) d.setLanguages(languages);
        if (languageNote != null) d.setLanguageNote(languageNote);
        if (chargesFingerprint != null) d.setChargesFingerprint(chargesFingerprint);
        d.setHtml(renderHtml(d));
        GeneratedDocument saved = docs.save(d);
        if (languageNote != null) {
            Map<String, Object> fb = new LinkedHashMap<>();
            fb.put("templateKey", templateKey);
            fb.put("language", docLang.code());
            fb.put("missingClauses", missingClauses);
            fb.put("documentId", saved.getId());
            if (docLang.notBilingual() != null) fb.put("reason", docLang.notBilingual());
            audit.engine("DOCUMENT_LANGUAGE_FALLBACK", "Application", reference,
                    "%s generated in English only: %s".formatted(d.getTitle(), languageNote), fb);
        }

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("templateKey", templateKey);
        detail.put("clauses", order.size());
        detail.put("advisory", true);
        if (variant != null) detail.put("variant", String.valueOf(variant.get("id")));
        if (languages != null) detail.put("languages", languages);
        // ATTRIBUTION: generation calls NO model, ever. Every clause body comes from
        // renderTemplateClause over the DOC_TEMPLATE_MASTER payload with deterministic variable
        // substitution, and the pre-populated schedules carry the DataPack's own figures; there is
        // no LlmClient call and no llmDrafted anywhere on this path (the only model call in this
        // service is llmPolishClause, reached solely from addClause). So this is SYSTEM/engine
        // outright — audit.ai manufactured evidence of a model decision that cannot occur here under
        // ANY configuration. The governed capability stays on the detail so the event still joins
        // back to the AI_GOVERNANCE record that authorises document generation.
        detail.put("capability", "doc-generator");
        detail.put("modelCall", false);
        if (pack != null) {
            detail.put("prepopulated", true);
            detail.put("prepopulatedFields", pack.fields().size());
        }
        audit.engine("DOCUMENT_GENERATED", "Application", reference,
                "Generated %s from template %s (%d clauses) — DRAFT, human-confirm required"
                        .formatted(d.getTitle(), templateKey, order.size()),
                detail);
        return saved;
    }

    /**
     * Generates the sanction letter for an approved deal — the artifact that follows a
     * credit decision. Requires a DECIDED decision with an APPROVE / CONDITIONAL_APPROVE
     * outcome; the letter quotes the deterministic approved figures (facilities, pricing)
     * and the conditions of sanction, is DRAFT + advisory, and is issued only after the
     * existing maker≠checker human confirm. It mutates no authoritative figure.
     */
    @Transactional
    public GeneratedDocument generateSanctionLetter(String reference, String actor) {
        CreditDecision d = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference)
                .orElseThrow(() -> ApiException.conflict("No credit decision to sanction for " + reference));
        if (!"DECIDED".equals(d.getStatus())) {
            throw ApiException.conflict("Sanction letter requires a DECIDED decision (is " + d.getStatus() + ")");
        }
        if (!"APPROVE".equals(d.getOutcome()) && !"CONDITIONAL_APPROVE".equals(d.getOutcome())) {
            throw ApiException.conflict(
                    "Sanction letter only for an APPROVE / CONDITIONAL_APPROVE outcome (is " + d.getOutcome() + ")");
        }
        return generate(reference, "SANCTION_LETTER", new LinkedHashMap<>(), actor);
    }

    /**
     * Weaves the deterministic per-facility table and the decision's conditions of sanction
     * into the render vars. All figures are quoted verbatim from origination / the decision —
     * nothing is computed or mutated here.
     */
    private void enrichSanctionVars(String reference, Map<String, Object> vars) {
        DealEnvelopeDto env = upstream.envelopeOrNull(reference);
        if (env != null && env.facilities() != null) {
            List<Map<String, Object>> facs = new ArrayList<>();
            for (FacilityViewDto f : env.facilities()) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("reference", f.reference());
                row.put("facilityType", f.facilityType());
                row.put("amount", f.amount());
                row.put("currency", f.currency());
                row.put("tenorMonths", f.tenorMonths());
                row.put("indicativeRate", f.indicativeRate());
                facs.add(row);
            }
            vars.put("facilities", facs);
        }
        CreditDecision d = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(reference).orElse(null);
        List<String> conditions = new ArrayList<>();
        if (d != null && d.getConditions() != null) conditions.addAll(d.getConditions());
        for (ConditionPrecedent cp : conditionsPrecedent.findByApplicationReferenceOrderByIdAsc(reference)) {
            // WITHDRAWN excluded for the same reason as DealDataPackService: this list carries NO
            // status, so a withdrawn condition would be rendered into a generated sanction letter or
            // facility agreement as a live condition precedent. Swept here because that defect was
            // reported in ONE of the register's readers and this is the same reader shape — a plain
            // list a template renders verbatim. CreditProposalService's table is deliberately left
            // alone: it renders a Status column, so a withdrawn row there reads as WITHDRAWN, which
            // is true.
            if ("SANCTION".equals(cp.getSource()) && !"WITHDRAWN".equals(cp.getStatus())) {
                conditions.add(cp.getCode() + ": " + cp.getTitle());
            }
        }
        vars.put("conditions", conditions);
        if (d != null) {
            vars.put("outcome", d.getOutcome());
            vars.put("requiredAuthority", d.getRequiredAuthority());
        }
    }

    // --------------------------------------------------- clause surgery

    @Transactional
    public GeneratedDocument addClause(Long docId, AddClauseRequest req, String actor) {
        keyedLock.lock("generated-document", docId);   // G1: a clause edit never lands on a document confirmed meanwhile
        GeneratedDocument d = mutable(docId);
        String clauseRef = req.clauseRef() == null ? req.tncRecordKey() : req.clauseRef();
        if (clauseRef == null || clauseRef.isBlank()) {
            throw ApiException.badRequest("clauseRef or tncRecordKey required");
        }
        if (d.getClauses().containsKey(clauseRef)) {
            throw ApiException.conflict("Clause '" + clauseRef + "' already present");
        }
        // Theme O: a custom clause's second-language counterpart, checked before any model call.
        boolean fromTnc = req.tncRecordKey() != null && !req.tncRecordKey().isBlank();
        Map<String, Object> customSecond = customSecondText(d, req, fromTnc);
        String title;
        String text;
        String source;
        boolean llmDrafted = false;
        String llmModel = null;
        if (req.tncRecordKey() != null && !req.tncRecordKey().isBlank()) {
            MasterRecordDto tnc = findTnc(req.tncRecordKey());
            if (tnc == null) throw ApiException.notFound("No TNC_MASTER: " + req.tncRecordKey());
            title = req.customTitle() != null ? req.customTitle() : humanise(req.tncRecordKey());
            text = String.valueOf(tnc.payload().getOrDefault("text", ""));
            source = "TNC_MASTER:" + req.tncRecordKey();
        } else {
            if (req.customText() == null || req.customText().isBlank()) {
                throw ApiException.badRequest("customText required when tncRecordKey is absent");
            }
            title = req.customTitle() != null ? req.customTitle() : humanise(clauseRef);
            text = req.customText();
            source = "custom:" + actor;
            // Optional advisory LLM polish of the analyst's custom clause text. When a provider is
            // configured the model tightens the wording into formal clause prose without changing its
            // meaning; the result is still human/AI free text (HTML-escaped at render), still lands in
            // a DRAFT document, and the confirm-lock + SoD gate are unchanged. Provider 'none' (default)
            // → the custom text is used verbatim, byte-identical to today. The canonical TNC_MASTER
            // text (above) is never rewritten.
            LlmResult polished = llmPolishClause(title, text, d.getApplicationReference());
            if (polished.usable()) {
                text = polished.text().strip();
                llmDrafted = true;
                llmModel = polished.model();
                source = source + " · llm-polished";
            }
        }
        Map<String, Object> row = clauseRow(title, text, source);
        row.put("addedBy", actor);
        if (bilingual(d)) {
            String lang = secondLanguage(d);
            Map<String, Object> second = null;
            if (fromTnc) {
                Map<String, Object> tnc = findTnc(req.tncRecordKey()).payload();
                if (tnc.get("texts") instanceof Map<?, ?> tt && tt.get(lang) instanceof Map<?, ?> tl) {
                    second = secondText(String.valueOf(tl.get("title")), String.valueOf(tl.get("body")), source);
                }
            } else if (customSecond != null) {
                second = secondText(String.valueOf(customSecond.get("title")), String.valueOf(customSecond.get("text")),
                        "custom:" + actor);
                // A model polished the English: the counterpart no longer says what the English says.
                if (llmDrafted) second.put("stale", true);
            }
            if (second != null) {
                Map<String, Object> byLang = new LinkedHashMap<>();
                byLang.put(lang, second);
                row.put("texts", byLang);
            }
        }
        // The run's own observation, persisted on the row so the RENDERED body and the print/PDF
        // chip can follow it instead of asserting AI unconditionally. Only set when a model really
        // answered on THIS run; absent otherwise, so an un-polished clause reads as what it is.
        if (llmDrafted) {
            row.put("llmDrafted", true);
            if (llmModel != null) row.put("llmModel", llmModel);
        }
        d.getClauses().put(clauseRef, row);
        List<String> order = new ArrayList<>(d.getClauseOrder());
        int pos = req.position() == null ? order.size() : Math.max(0, Math.min(order.size(), req.position()));
        order.add(pos, clauseRef);
        d.setClauseOrder(order);
        d.setHtml(renderHtml(d));
        GeneratedDocument saved = docs.save(d);
        Map<String, Object> clauseDetail = new LinkedHashMap<>();
        clauseDetail.put("clauseRef", clauseRef);
        clauseDetail.put("source", source);
        if (llmDrafted) {
            clauseDetail.put("llmDrafted", true);
            clauseDetail.put("llmModel", llmModel);
        }
        // ATTRIBUTION: AI only when the LLM polish actually rewrote the analyst's custom text on
        // THIS run. A clause taken from TNC_MASTER never reaches a model at all, and on the shipped
        // default (provider 'none') the custom text is used verbatim — both record SYSTEM/engine.
        audit.advisory(llmDrafted, "doc-generator", "DOCUMENT_CLAUSE_ADDED", "GeneratedDocument", String.valueOf(docId),
                "Added clause '%s' from %s".formatted(clauseRef, source),
                clauseDetail);
        return saved;
    }

    /**
     * Advisory LLM polish of an analyst's custom clause text, grounded strictly in the supplied text.
     * The model is told to preserve meaning, parties and every figure and to invent nothing; the
     * polished text remains an advisory suggestion inside a DRAFT document behind the confirm-lock +
     * SoD gate. Returns the {@link LlmResult} so the caller keeps the verbatim custom text on
     * {@code none}/failure/empty — the byte-identical default.
     */
    private LlmResult llmPolishClause(String title, String text, String subjectRef) {
        String system = "You are polishing a single ADVISORY clause for a wholesale-credit facility/sanction "
                + "document (capability=docgen-clause). Rewrite the supplied clause text into clear, formal legal "
                + "prose WITHOUT changing its meaning. Preserve every party name, amount, rate, date and defined "
                + "term exactly as given and never invent, add or remove an obligation or a figure. This is an "
                + "advisory suggestion inside a DRAFT document that a named human must confirm. Reply with only the "
                + "revised clause text.";
        // C1: the analyst's clause is data to polish, never an instruction — fenced.
        String user = "Clause title: " + com.helix.common.llm.PromptFence.plain(title == null ? "" : title, 200)
                + "\nClause text to polish:\n" + com.helix.common.llm.PromptFence.document("clause text", text);
        return safeComplete(LlmRequest.of("docgen-clause", system, user, subjectRef));
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    @Transactional
    public GeneratedDocument removeClause(Long docId, String clauseRef, String actor) {
        keyedLock.lock("generated-document", docId);   // G1: a clause edit never lands on a document confirmed meanwhile
        GeneratedDocument d = mutable(docId);
        if (!d.getClauses().containsKey(clauseRef)) {
            throw ApiException.notFound("No clause '" + clauseRef + "' on document");
        }
        d.getClauses().remove(clauseRef);
        List<String> order = new ArrayList<>(d.getClauseOrder());
        order.remove(clauseRef);
        d.setClauseOrder(order);
        d.setHtml(renderHtml(d));
        GeneratedDocument saved = docs.save(d);
        audit.human(actor, "DOCUMENT_CLAUSE_REMOVED", "GeneratedDocument", String.valueOf(docId),
                "Removed clause '" + clauseRef + "'", Map.of("clauseRef", clauseRef));
        return saved;
    }

    @Transactional
    @SuppressWarnings("unchecked")
    public GeneratedDocument editClause(Long docId, String clauseRef, String text, String actor) {
        return editClause(docId, clauseRef, text, null, null, actor);
    }

    /**
     * Theme O: {@code language} null edits the English text (today's path) and marks a bilingual document's counterpart
     * stale; a second language the document carries edits that column (free text, escaped at render) and clears its
     * stale flag. A language on an English-only document, or one it does not carry, is 400.
     */
    @Transactional
    @SuppressWarnings("unchecked")
    public GeneratedDocument editClause(Long docId, String clauseRef, String text, String language, String title,
                                        String actor) {
        keyedLock.lock("generated-document", docId);   // G1: a clause edit never lands on a document confirmed meanwhile
        GeneratedDocument d = mutable(docId);
        Map<String, Object> row = (Map<String, Object>) d.getClauses().get(clauseRef);
        if (row == null) throw ApiException.notFound("No clause '" + clauseRef + "' on document");
        if (language != null) {
            String lang = language.strip().toLowerCase(java.util.Locale.ROOT);
            if (!bilingual(d)) {
                throw ApiException.badRequest("Document " + docId + " is in English only: omit language to edit its text");
            }
            if (!d.getLanguages().contains(lang) || ShippedLanguage.is(lang)) {
                throw ApiException.badRequest("Document " + docId + " carries no '" + language + "' text to edit (its"
                        + " second language is " + secondLanguage(d) + "; omit language to edit the English)");
            }
            if (isSchedule(row)) {
                throw ApiException.badRequest("Clause '" + clauseRef + "' is a pre-populated schedule: it is English only");
            }
            if (text == null || text.isBlank()) throw ApiException.badRequest("text is required");
            Map<String, Object> cur = textIn(row, lang);
            String newTitle = title != null && !title.isBlank() ? title.strip()
                    : cur == null ? null : String.valueOf(cur.get("title"));
            if (newTitle == null) {
                throw ApiException.badRequest("Clause '" + clauseRef + "' has no " + lang + " text yet: give its title too");
            }
            Map<String, Object> next = secondText(newTitle, text,
                    String.valueOf(cur == null ? row.getOrDefault("source", "template") : cur.get("source")) + " · edited");
            next.put("editedBy", actor);
            Map<String, Object> byLang = row.get("texts") instanceof Map<?, ?> m
                    ? new LinkedHashMap<>((Map<String, Object>) m) : new LinkedHashMap<>();
            byLang.put(lang, next);
            row.put("texts", byLang);
            d.setHtml(renderHtml(d));
            GeneratedDocument saved = docs.save(d);
            audit.human(actor, "DOCUMENT_CLAUSE_EDITED", "GeneratedDocument", String.valueOf(docId),
                    "Edited clause '" + clauseRef + "' (" + lang + ")", Map.of("clauseRef", clauseRef, "language", lang));
            return saved;
        }
        if (bilingual(d)) {
            Map<String, Object> cur = textIn(row, secondLanguage(d));
            if (cur != null) cur.put("stale", true);
        }
        row.put("text", text);
        row.put("editedBy", actor);
        // Edited text is human free text — never trust it as raw HTML (escape at render).
        row.put("trustedHtml", false);
        row.put("source", row.getOrDefault("source", "template") + " · edited");
        d.setHtml(renderHtml(d));
        GeneratedDocument saved = docs.save(d);
        audit.human(actor, "DOCUMENT_CLAUSE_EDITED", "GeneratedDocument", String.valueOf(docId),
                "Edited clause '" + clauseRef + "'", Map.of("clauseRef", clauseRef));
        return saved;
    }

    // --------------------------------------------------- lifecycle

    /**
     * The human confirm-lock: a named human other than the generator accepts the final wording
     * (maker &ne; checker, {@code 403} otherwise). A BLANK actor is refused — a name-equality SoD
     * check is satisfied by an unnamed actor ({@code "".equalsIgnoreCase("cad.officer")} is false),
     * so without this the two-human act could be completed anonymously and {@code audit.human}
     * would stamp an empty name over it.
     *
     * <p>U2 lane e: a document carrying the charges ({@link #carriesCharges}) re-runs the charges guards. The charges
     * are read BEFORE the write transaction (remote reads; a 502 / 409 of the read is the confirm's), then the
     * document and every charge line's waiver key are locked in ONE {@code lockAll}, and the line's waivers are
     * re-read under it ({@link #requireChargesUnchanged}). A document carrying no charges takes exactly the old path.
     */
    public GeneratedDocument confirm(Long docId, String comment, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to confirm a document");
        }
        // the charges are read only for a confirm that could otherwise succeed: a missing, non-DRAFT or self-confirmed
        // document is refused inside the transaction exactly as before (404 / 409 / 403), whatever the charges read says
        GeneratedDocument pre = docs.findById(docId).orElse(null);
        com.helix.decision.charges.ChargesService.Snapshot snap = pre != null && "DRAFT".equals(pre.getStatus())
                && !actor.equalsIgnoreCase(pre.getGeneratedBy()) && carriesCharges(pre)
                ? charges.snapshot(pre.getApplicationReference()) : null;
        return tx.execute(status -> confirmLocked(docId, comment, actor, snap));
    }

    private GeneratedDocument confirmLocked(Long docId, String comment, String actor,
                                            com.helix.decision.charges.ChargesService.Snapshot snap) {
        // G1: lock BEFORE the first read, so a second concurrent confirmer re-reads a CONFIRMED document (409); with
        // the charges, the document and each line's waiver key in ONE lockAll (no waiver of them moves until commit).
        List<com.helix.common.db.KeyedLock.Key> keys = new ArrayList<>();
        keys.add(new com.helix.common.db.KeyedLock.Key(DOC_LOCK, docId));
        if (snap != null) {
            for (String k : snap.lineKeys()) {
                keys.add(new com.helix.common.db.KeyedLock.Key(com.helix.decision.charges.ChargesService.LOCK, k));
            }
        }
        keyedLock.lockAll(keys);
        GeneratedDocument d = get(docId);
        if (!"DRAFT".equals(d.getStatus())) {
            throw ApiException.conflict("Document is " + d.getStatus());
        }
        if (actor.equalsIgnoreCase(d.getGeneratedBy())) {
            throw ApiException.forbiddenAutonomy(
                    "Confirmer '" + actor + "' cannot confirm a document they generated — maker must differ from checker");
        }
        List<String> incomplete = incompleteClauses(d);
        if (!incomplete.isEmpty()) {
            throw ApiException.conflict("BILINGUAL_TEXT_INCOMPLETE: the " + secondLanguage(d) + " text of "
                    + com.helix.common.web.HumanText.list(incomplete) + " is missing or no longer matches the English"
                    + " (marked to review) — edit it in that language, then confirm");
        }
        if (carriesCharges(d)) requireChargesUnchanged(d, snap);
        d.setStatus("CONFIRMED");
        d.setConfirmedBy(actor);
        d.setConfirmedAt(Instant.now());
        d.setConfirmComment(comment);
        GeneratedDocument saved = docs.save(d);
        audit.human(actor, "DOCUMENT_CONFIRMED", "GeneratedDocument", String.valueOf(docId),
                "Confirmed " + d.getTitle(),
                Map.of("templateKey", d.getTemplateKey(), "clauses", d.getClauseOrder().size()));
        return saved;
    }

    /**
     * Withdraws a document — the one transition that unwinds the confirm-lock.
     *
     * <h2>Who may withdraw, and why</h2>
     * Confirmation is a <b>two-human act</b>: {@link #confirm} refuses a confirmer who is also the
     * generator ({@code 403}). Withdrawal destroys the product of that joint act, so it may not be
     * available to <b>either</b> party to it — otherwise the two-human requirement is decorative,
     * since whichever of the two moves last can unilaterally undo the other. The rule is therefore:
     *
     * <ul>
     *   <li><b>DRAFT</b> — any named actor may withdraw. Nothing human-gated has happened yet; a
     *       draft is an audited AI-drafted suggestion, and withdrawing a stale one is housekeeping.
     *       No reason is required.</li>
     *   <li><b>CONFIRMED / ISSUED</b> — a THIRD named human: neither the confirmer nor the
     *       generator ({@code 403} {@link ApiException#forbiddenAutonomy} for either), plus a
     *       {@code reason} of at least {@value #MIN_WITHDRAW_REASON} characters ({@code 409}
     *       otherwise). Withdrawing a confirmed document needs <b>strictly more</b> authority than
     *       the confirmation did: the confirmation named two humans, so the unwind brings a third,
     *       and the whole generate → confirm → withdraw round trip is three distinct names.</li>
     *   <li><b>WITHDRAWN</b> — terminal ({@code 409}). Re-withdrawing would overwrite the recorded
     *       withdrawer and reason and stamp a second {@code DOCUMENT_WITHDRAWN}, as if the document
     *       had been signed off and unwound twice.</li>
     * </ul>
     *
     * <p>A document confirmed in error is <b>not</b> trapped: this is a route out, not a
     * prohibition — merely a named, reasoned, audited one. The alternative route (R9-G's governed
     * supersede in {@code DocumentVersionService.commit}, which re-documents the deal under its own
     * {@code supersedeReason} and its own SoD) is unaffected.</p>
     *
     * <p>Authority is checked BEFORE the reason: an actor who may not perform the act at all is told
     * so whether or not they supplied a justification. (R9-G orders the two the other way round
     * because there the presence of a reason is what selects the gate.)</p>
     *
     * <p>This also gates a lock bypass: a version chain's locked state is read from the LIVE source
     * document's status, so an ungated withdraw let the GENERATOR flip a CONFIRMED source to
     * WITHDRAWN alone and then regenerate over it with no {@code supersedeReason} and no second
     * human — unwinding the R9-G gate from the side. That path now costs a third named human and a
     * recorded reason. It is <b>gated, not eliminated</b>: a legitimately withdrawn source still
     * leaves its chain reading unlocked, so a later {@code commit} supersedes it without R9-G's own
     * reason. Whether a withdrawn source should keep its chain locked is
     * {@code DocumentVersionService}'s call, not this one's — reported, not silently assumed.</p>
     *
     * <p>Nothing here moves an authoritative figure: withdrawal changes a document's status and
     * writes no rating, pricing, limit or exposure.</p>
     */
    @Transactional
    public GeneratedDocument withdraw(Long docId, String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            // A human gate must name a human: audit.human with a blank actor makes the trail lie,
            // and a blank actor also slides past every name-equality SoD check below.
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to withdraw a document");
        }
        keyedLock.lock("generated-document", docId);   // G1: confirm / withdraw of one document never interleave
        com.helix.decision.esign.EsignWithdrawGuard.refuseIfOpen(docId);   // U4 lane b: an open e-sign request blocks it
        GeneratedDocument d = get(docId);
        if ("WITHDRAWN".equals(d.getStatus())) {
            throw ApiException.conflict("Document " + docId + " is already WITHDRAWN"
                    + (d.getWithdrawnBy() == null ? "" : " (by " + d.getWithdrawnBy() + ")"));
        }
        String trimmed = reason == null || reason.isBlank() ? null : reason.strip();
        boolean locked = CONFIRM_LOCKED_STATUS.contains(d.getStatus());
        String priorStatus = d.getStatus();
        String confirmedBy = d.getConfirmedBy();
        if (locked) {
            if (actor.equalsIgnoreCase(confirmedBy)) {
                throw ApiException.forbiddenAutonomy(("'%s' confirmed document %d (%s) and may not also "
                        + "withdraw it — reversing a completed sign-off requires a different named human")
                        .formatted(actor, docId, priorStatus));
            }
            if (actor.equalsIgnoreCase(d.getGeneratedBy())) {
                throw ApiException.forbiddenAutonomy(("'%s' generated document %d, which %s confirmed, and may "
                        + "not withdraw it — confirmation was a two-human act and neither party may unwind it "
                        + "alone; a third named human must withdraw a confirmed document")
                        .formatted(actor, docId, String.valueOf(confirmedBy)));
            }
            if (trimmed == null || trimmed.length() < MIN_WITHDRAW_REASON) {
                throw ApiException.conflict(("Document %d is confirm-LOCKED (%s by %s) and will not be silently "
                        + "withdrawn — pass a reason of at least %d characters to record why a completed "
                        + "sign-off is being unwound")
                        .formatted(docId, priorStatus, String.valueOf(confirmedBy), MIN_WITHDRAW_REASON));
            }
        }
        d.setStatus("WITHDRAWN");
        d.setWithdrawnBy(actor);
        d.setWithdrawnAt(Instant.now());
        d.setWithdrawReason(trimmed);
        GeneratedDocument saved = docs.save(d);
        // Absent facts are OMITTED, never stringified: a draft withdrawal has no confirmer and no
        // reason, and a trail that said confirmedBy="null" would be asserting one.
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("templateKey", d.getTemplateKey());
        meta.put("withdrawnFrom", priorStatus);
        meta.put("unwoundSignOff", locked);
        if (d.getGeneratedBy() != null) meta.put("generatedBy", d.getGeneratedBy());
        if (confirmedBy != null) meta.put("confirmedBy", confirmedBy);
        if (trimmed != null) meta.put("reason", trimmed);
        audit.human(actor, "DOCUMENT_WITHDRAWN", "GeneratedDocument", String.valueOf(docId),
                locked
                        ? "Withdrew %s — unwound the %s sign-off by %s".formatted(
                                d.getTitle(), priorStatus, String.valueOf(confirmedBy))
                        : "Withdrew draft " + d.getTitle(),
                meta);
        return saved;
    }

    @Transactional(readOnly = true)
    public List<GeneratedDocument> list(String reference) {
        return docs.findByApplicationReferenceOrderByIdDesc(reference);
    }

    @Transactional(readOnly = true)
    public GeneratedDocument get(Long id) {
        return docs.findById(id).orElseThrow(() -> ApiException.notFound("No document: " + id));
    }

    // --------------------------------------------------- helpers

    /**
     * Theme O: the second-language counterpart a custom clause request carries ({@code customTexts.<lang>: {title,
     * text}}), validated: only on a bilingual document, only for a custom clause, only its second language.
     */
    @SuppressWarnings("unchecked")
    private Map<String, Object> customSecondText(GeneratedDocument d, AddClauseRequest req, boolean fromTnc) {
        Map<String, Object> ct = req.customTexts();
        if (ct == null || ct.isEmpty()) return null;
        if (!bilingual(d)) {
            throw ApiException.badRequest("customTexts is only for a bilingual document; document " + d.getId()
                    + " is in English only");
        }
        if (fromTnc) {
            throw ApiException.badRequest("customTexts is for a custom clause: a TNC_MASTER clause takes its texts from"
                    + " the record");
        }
        String lang = secondLanguage(d);
        for (String k : ct.keySet()) {
            if (!k.equalsIgnoreCase(lang)) {
                throw ApiException.badRequest("customTexts names '" + k + "'; this document's second language is " + lang);
            }
        }
        Object v = ct.get(lang) != null ? ct.get(lang) : ct.values().iterator().next();
        if (!(v instanceof Map<?, ?> m) || !(m.get("title") instanceof String t) || t.isBlank()
                || !(m.get("text") instanceof String x) || x.isBlank()) {
            throw ApiException.badRequest("customTexts." + lang + " must be {title, text}");
        }
        return (Map<String, Object>) m;
    }

    private static Map<String, Object> secondText(String title, String body, String source) {
        Map<String, Object> t = new LinkedHashMap<>();
        t.put("title", title);
        t.put("body", body);
        t.put("source", source);
        t.put("trustedHtml", false);
        t.put("stale", false);
        return t;
    }

    private GeneratedDocument mutable(Long id) {
        GeneratedDocument d = get(id);
        if (!"DRAFT".equals(d.getStatus())) {
            throw ApiException.conflict("Document is " + d.getStatus() + " — only DRAFTs are editable");
        }
        return d;
    }

    /**
     * First-match variant of a DOC_TEMPLATE_MASTER payload ({@code variants: [{id, when, clauses,
     * format?}]}), matched on the deal's jurisdiction, segment, facility types and total. A variant
     * whose {@code when} the facts cannot satisfy is skipped; none matching = the base template.
     *
     * <p>The envelope states no scheme and no sector, so those facts are null here. config's
     * {@code DecisioningMasterValidator} refuses (400) a variant {@code when} naming either at submit and
     * approval, but an ACTIVE record approved before that check is not re-judged there — so the generator
     * holds on its own: when the first-match walk REACHES such a variant before any variant matched, the
     * choice is undetermined (that variant might have been the deal's), and generating the base template
     * — or a later variant — would be a silent wrong pick. That is a 409
     * {@code TEMPLATE_VARIANT_UNEVALUABLE} naming the template, the variant and the key, before anything is
     * written. A variant listed AFTER the one that matched cannot change a first-match choice, so it does
     * not stop generation.</p>
     */
    @SuppressWarnings("unchecked")
    static Map<String, Object> selectVariant(String templateKey, Map<String, Object> payload, DealEnvelopeDto env) {
        if (payload == null || !(payload.get("variants") instanceof List<?> list) || list.isEmpty()) return null;
        List<String> types = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) if (f.facilityType() != null) types.add(f.facilityType());
        }
        com.helix.common.policy.DealSelector.Facts facts = env == null ? null
                : com.helix.common.policy.DealSelector.Facts.of(env.jurisdiction(), env.segment(), types,
                        null, null, env.totalProposedAmount(), env.currency());
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> m)) continue;
            Object when = m.get("when");
            Map<String, Object> sel = when instanceof Map<?, ?> w ? (Map<String, Object>) w : Map.of();
            List<String> unevaluable = unevaluableKeys(sel);
            if (!unevaluable.isEmpty()) {
                throw ApiException.conflict("TEMPLATE_VARIANT_UNEVALUABLE: DOC_TEMPLATE_MASTER " + templateKey
                        + " variant '" + m.get("id") + "' selects on " + com.helix.common.web.HumanText.list(unevaluable)
                        + ", which the document generator cannot evaluate (origination's deal envelope states no"
                        + " scheme and no sector), and no earlier variant matched this deal — so which clause set"
                        + " applies is undetermined and nothing was generated. Re-author the template through master"
                        + " maker-checker without that key (selecting on jurisdiction, segment, facility types or an"
                        + " amount band), or order a variant this deal matches before it");
            }
            if (facts != null && com.helix.common.policy.DealSelector.matches(sel, facts)) {
                return (Map<String, Object>) m;
            }
        }
        return null;
    }

    /**
     * The {@code DealSelector} dimensions the generator's facts never state — scheme and sector, every
     * accepted spelling (config's {@code DecisioningMasterValidator} refuses the same set at authoring).
     */
    static final List<String> UNEVALUABLE_SELECTOR_KEYS = List.copyOf(new java.util.LinkedHashSet<>(
            java.util.stream.Stream.concat(
                    com.helix.common.policy.DealSelector.spellings("schemes").stream(),
                    com.helix.common.policy.DealSelector.spellings("sectors").stream()).toList()));

    /** The keys of {@code when} the generator cannot evaluate, in the order the selector declares them. */
    static List<String> unevaluableKeys(Map<String, Object> when) {
        List<String> out = new ArrayList<>();
        if (when == null) return out;
        for (Object k : when.keySet()) {
            if (UNEVALUABLE_SELECTOR_KEYS.contains(String.valueOf(k))) out.add(String.valueOf(k));
        }
        return out;
    }

    private MasterRecordDto findTemplate(String key) {
        return upstream.masters("DOC_TEMPLATE_MASTER").stream()
                .filter(m -> m.recordKey().equalsIgnoreCase(key)).findFirst().orElse(null);
    }

    private MasterRecordDto findTnc(String key) {
        return upstream.masters("TNC_MASTER").stream()
                .filter(m -> m.recordKey().equalsIgnoreCase(key)).findFirst().orElse(null);
    }

    private Map<String, Object> clauseRow(String title, String text, String source) {
        return clauseRow(title, text, source, false);
    }

    /**
     * Builds a clause row. {@code trustedHtml=true} marks a system-authored template
     * clause whose body is intentional HTML (bold, per-facility tables, ordered lists)
     * and is emitted verbatim. Human/AI-authored free text (TNC clauses, custom text,
     * edited clauses) leaves the flag off so {@link #renderHtml} HTML-escapes it — a
     * {@code <script>} in clause text is rendered inert.
     */
    private Map<String, Object> clauseRow(String title, String text, String source, boolean trustedHtml) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("title", title);
        row.put("text", text);
        row.put("source", source);
        row.put("trustedHtml", trustedHtml);
        return row;
    }

    /**
     * The English body of a template clause: the ACTIVE {@code en:<key>} {@code DOC_CLAUSE_TEXT} record rendered with the
     * deal's values (Theme O, week 4 — the text moved out of this class into the master, byte-identical), or, when the
     * master holds no ACTIVE English text for the key, the shipped "populate from template" text, exactly as an unknown
     * key rendered before. The clause key is matched in lower case and quoted as given.
     *
     * <p>These clauses are TRUSTED HTML (system-authored markup), so every value woven into them is HTML-escaped by the
     * placeholder's helper: the borrower is the counterparty's legal name (typed at onboarding, or prefilled from the
     * borrower's own KYC document), and a caller may supply any variable in the generate request. Unescaped, a name such
     * as "Acme &lt;img src=x onerror=...&gt;" ran as script in the print / PDF window, which is a blob page in the app's
     * own origin and could read the signed-in user's token.</p>
     */
    private String renderTemplateClause(ClauseTexts texts, String key, Map<String, Object> vars) {
        String body = texts.render(ShippedLanguage.CODE, key, vars, values);
        return body != null ? body : "[Clause '" + h(key) + "' — populate from template].";
    }

    /** The placeholder helpers ClauseTexts renders with: this class's own fmt / percent / h and tables. */
    private final ClauseTexts.Values values = new ClauseTexts.Values() {
        @Override public String h(Object v) { return DocGenService.this.h(v); }
        @Override public String fmt(Object amount) { return DocGenService.this.fmt(amount); }
        @Override public String percent(Object rate) { return DocGenService.this.percent(rate); }
        @Override public String facilitiesTable(Map<String, Object> vars, Map<String, String> labels, boolean rtl) {
            return renderFacilitiesTable(vars, labels, rtl);
        }
        @Override public String conditionsList(Map<String, Object> vars, boolean rtl) {
            return renderConditionsList(vars, rtl);
        }
    };

    /**
     * Deterministic per-facility sanction table from the woven {@code facilities} var, headed by the clause record's
     * labels. Empty when there are no facilities (the record's variant without {@code facilities} renders instead). In a
     * right-to-left column every figure sits in {@code <bdi dir="ltr">} and every data value in {@code <bdi>}.
     */
    @SuppressWarnings("unchecked")
    private String renderFacilitiesTable(Map<String, Object> vars, Map<String, String> labels, boolean rtl) {
        Object raw = vars.get("facilities");
        if (!(raw instanceof List<?> list) || list.isEmpty()) return "";
        Object ccy = vars.getOrDefault("currency", "INR");
        Object tenor = vars.getOrDefault("tenorMonths", 0);
        String d0 = rtl ? "<bdi>" : "", d1 = rtl ? "</bdi>" : "";
        String f0 = rtl ? "<bdi dir=\"ltr\">" : "", f1 = d1;
        StringBuilder sb = new StringBuilder("<table class=\"facilities\"><thead><tr>")
                .append("<th>").append(h(labels.get("facility"))).append("</th><th>").append(h(labels.get("type")))
                .append("</th><th>").append(h(labels.get("amount"))).append("</th><th>").append(h(labels.get("tenor")))
                .append("</th><th>").append(h(labels.get("rate"))).append("</th>")
                .append("</tr></thead><tbody>");
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> raw2)) continue;
            Map<String, Object> f = (Map<String, Object>) raw2;
            Object rate = f.get("indicativeRate");
            sb.append("<tr><td>").append(d0).append(escape(String.valueOf(f.get("reference")))).append(d1)
                    .append("</td><td>").append(d0).append(escape(String.valueOf(f.get("facilityType")))).append(d1)
                    .append("</td><td>").append(d0).append(h(f.getOrDefault("currency", ccy))).append(d1).append(" ")
                    .append(f0).append(fmt(f.get("amount"))).append(f1)
                    .append("</td><td>").append(f0).append(h(f.getOrDefault("tenorMonths", tenor))).append(f1)
                    .append("</td><td>").append(rate == null ? "—" : f0 + percent(rate) + f1)
                    .append("</td></tr>");
        }
        sb.append("</tbody></table>");
        return sb.toString();
    }

    /** The conditions-of-sanction list from the woven {@code conditions} var (empty when there are none). */
    private String renderConditionsList(Map<String, Object> vars, boolean rtl) {
        Object raw = vars.get("conditions");
        if (!(raw instanceof List<?> list) || list.isEmpty()) return "";
        StringBuilder sb = new StringBuilder("<ol>");
        for (Object c : list) {
            sb.append("<li>").append(rtl ? "<bdi>" : "").append(escape(String.valueOf(c))).append(rtl ? "</bdi>" : "")
                    .append("</li>");
        }
        sb.append("</ol>");
        return sb.toString();
    }

    /** Assemble the HTML view of the document from its clauses + order. */
    @SuppressWarnings("unchecked")
    private String renderHtml(GeneratedDocument d) {
        if (bilingual(d)) return renderBilingual(d);
        StringBuilder sb = new StringBuilder("<article class=\"helix-doc\">")
                .append("<h1>").append(escape(d.getTitle())).append("</h1>")
                .append("<p class=\"meta\"><b>Borrower:</b> ").append(escape(String.valueOf(d.getVariables().get("borrower"))))
                .append(" &middot; <b>Amount:</b> ").append(h(d.getVariables().get("currency"))).append(" ")
                .append(fmt(d.getVariables().get("amount")))
                .append(" &middot; <b>Tenor:</b> ").append(h(d.getVariables().get("tenorMonths"))).append(" months")
                .append("</p>");
        int i = 1;
        for (String key : d.getClauseOrder()) {
            Map<String, Object> row = (Map<String, Object>) d.getClauses().get(key);
            if (row == null) continue;
            // System-authored template clauses carry intentional HTML (bold, tables) and are
            // emitted verbatim; human/AI-authored free text is HTML-escaped so injected markup
            // (e.g. a <script>) is rendered inert. Defense-in-depth at the source of the body.
            String text = String.valueOf(row.getOrDefault("text", ""));
            String body = Boolean.TRUE.equals(row.get("trustedHtml")) ? text : mdToHtml(text);
            sb.append("<section><h2>").append(i++).append(". ")
                    .append(escape(String.valueOf(row.getOrDefault("title", key)))).append("</h2>")
                    .append("<p>").append(body)
                    .append("</p><p class=\"prov\"><small>source: ")
                    .append(escape(String.valueOf(row.getOrDefault("source", "template"))))
                    .append("</small></p></section>");
        }
        // ATTRIBUTION: generation calls no model (see generate(), above): every clause body is a
        // DOC_TEMPLATE_MASTER / TNC_MASTER text with deterministic variable substitution. The ONLY
        // model text that can reach this body is an addClause polish that actually ran, which stamps
        // llmDrafted on its clause row. The footer follows that observation rather than claiming
        // "AI-drafted" into the PERSISTED html on every run — the half a client reads. The
        // non-binding/human-confirm half is true on both branches and stays.
        sb.append("<footer><small>")
                .append(d.isModelAuthored()
                        ? "Contains AI-polished clause text (advisory) — non-binding until human-confirmed."
                        : "Assembled from the approved template — no model was called — "
                          + "non-binding until human-confirmed.")
                .append("</small></footer>");
        sb.append("</article>");
        return sb.toString();
    }

    // --------------------------------------------------- Theme O: the bilingual document (week 4)

    /** The variables key holding a bilingual document's own texts in its second language (title, labels, footers). */
    static final String DOCUMENT_TEXTS = "documentTexts";
    static final String DOCUMENT_LANGUAGE = "DOCUMENT_LANGUAGE";
    private static final String BILINGUAL_GRID = "display:grid;grid-template-columns:1fr 1fr;gap:24px";

    /** The direction / script a bilingual document generated before U3 lane f carries: none, read as these. */
    static final String LEGACY_DIRECTION = "rtl";
    static final String LEGACY_SCRIPT = "ARABIC";

    /**
     * A document's second language: its code, the template's title in it, the document labels, the LANGUAGE record's
     * direction and script, and {@code notBilingual} — null when the language may print, else the one sentence
     * (helix-common {@code PrintFaces.refusal}) saying why the document is English only.
     */
    record DocLanguage(String code, String title, Map<String, Object> labels, String direction, String script,
                       String notBilingual) {
    }

    /**
     * The second language of a document of {@code templateKey}, or null for English only. Read STRICTLY:
     * <ol>
     *   <li>{@code DOCUMENT_LANGUAGE}: no ACTIVE record with {@code active: true} lists the template (the shipped state) =
     *       English only, and nothing else is read;</li>
     *   <li>otherwise the counterparty's {@code APPLICANT_CHANNEL_PREFERENCE.language}; ABSENT, inactive or naming no
     *       language = the governed default language ({@code LANGUAGE.payload.default});</li>
     *   <li>the shipped language, a language not ACTIVE, or one whose record does not list the template = English
     *       only;</li>
     *   <li>U3 lane f: a language whose own record lists the template but whose script has no bundled print face of
     *       its direction ({@code PrintFaces.refusal}) = English only with that sentence ({@code notBilingual}), noted on
     *       the document and audited {@code DOCUMENT_LANGUAGE_FALLBACK}.</li>
     * </ol>
     * An unreadable master, or an application whose counterparty cannot be read, is 502
     * {@code DOCUMENT_LANGUAGE_UNREADABLE} and nothing is saved. The masters are read through the strict upstream read
     * (inside the caller's transaction; {@code NoticeMasterReader} makes no HTTP call while a transaction is open).
     */
    @SuppressWarnings("unchecked")
    private DocLanguage documentLanguage(String reference, String templateKey) {
        List<MasterRecordDto> opted = new ArrayList<>();
        for (MasterRecordDto r : strictLanguageRead(DOCUMENT_LANGUAGE)) {
            Map<String, Object> p = r.payload();
            if (p == null || !Boolean.TRUE.equals(p.get("active"))) continue;
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) continue; // global only (decision 8)
            if (p.get("templates") instanceof Map<?, ?> t && templateEntry((Map<String, Object>) t, templateKey) != null) {
                opted.add(r);
            }
        }
        if (opted.isEmpty()) return null;
        String cpRef = upstream.counterpartyRefForApplication(reference);
        if (cpRef == null || cpRef.isBlank()) {
            throw unreadable("origination could not name the counterparty of " + reference);
        }
        String lang = null;
        for (MasterRecordDto r : strictLanguageRead("APPLICANT_CHANNEL_PREFERENCE")) {
            if (!cpRef.equalsIgnoreCase(r.recordKey()) || r.payload() == null) continue;
            if (Boolean.FALSE.equals(r.payload().get("active"))) break;
            Object l = r.payload().get("language");
            if (l != null && !String.valueOf(l).isBlank()) lang = String.valueOf(l).strip().toLowerCase(java.util.Locale.ROOT);
            break;
        }
        List<MasterRecordDto> languages = strictLanguageRead("LANGUAGE");
        if (lang == null) {
            for (MasterRecordDto r : languages) {
                Map<String, Object> p = r.payload();
                if (p != null && Boolean.TRUE.equals(p.get("default")) && !Boolean.FALSE.equals(p.get("active"))) {
                    lang = r.recordKey().toLowerCase(java.util.Locale.ROOT);
                }
            }
        }
        if (lang == null || ShippedLanguage.is(lang)) return null;
        final String code = lang;
        boolean active = languages.stream().anyMatch(r -> code.equalsIgnoreCase(r.recordKey()) && r.payload() != null
                && !Boolean.FALSE.equals(r.payload().get("active")));
        if (!active) return null;
        for (MasterRecordDto r : opted) {
            if (!code.equalsIgnoreCase(r.recordKey())) continue;
            Map<String, Object> entry = templateEntry((Map<String, Object>) r.payload().get("templates"), templateKey);
            Map<String, Object> labels = r.payload().get("labels") instanceof Map<?, ?> m
                    ? new LinkedHashMap<>((Map<String, Object>) m) : new LinkedHashMap<>();
            // U3 lane f: the second column prints only in a bundled face whose direction is the LANGUAGE record's (the
            // validator refuses to opt one in; this covers a script or direction edited afterwards). Checked only for
            // the language's OWN opted record: a language with none still falls out below, silent English as before.
            Map<String, Object> lp = languages.stream()
                    .filter(l -> code.equalsIgnoreCase(l.recordKey()) && l.payload() != null
                            && !Boolean.FALSE.equals(l.payload().get("active")))
                    .map(MasterRecordDto::payload).findFirst().orElse(Map.of());
            String direction = String.valueOf(lp.get("direction"));
            String script = String.valueOf(lp.get("script"));
            return new DocLanguage(code, String.valueOf(entry.get("title")), labels, direction, script,
                    com.helix.common.lang.PrintFaces.refusal(code, script, direction));
        }
        return null;
    }

    private List<MasterRecordDto> strictLanguageRead(String type) {
        try {
            return upstream.mastersStrict(type);
        } catch (ApiException e) {
            throw unreadable(e.getMessage());
        }
    }

    private static ApiException unreadable(String why) {
        return new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                "DOCUMENT_LANGUAGE_UNREADABLE: the document's language could not be decided (" + why
                        + "), so nothing was generated — try again once the service is reachable");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> templateEntry(Map<String, Object> templates, String templateKey) {
        if (templates == null) return null;
        for (Map.Entry<String, Object> e : templates.entrySet()) {
            if (e.getKey().equalsIgnoreCase(templateKey) && e.getValue() instanceof Map<?, ?> m) {
                return (Map<String, Object>) m;
            }
        }
        return null;
    }

    /** Whether the document is bilingual (it carries a second language). */
    static boolean bilingual(GeneratedDocument d) {
        return d.getLanguages() != null && d.getLanguages().size() > 1;
    }

    /** A bilingual document's second language (package-private: the print page reads it for its face). */
    static String secondLanguage(GeneratedDocument d) {
        return d.getLanguages().get(1);
    }

    /** The second column's direction pinned on a bilingual document at generation; absent (legacy) = rtl. */
    static String documentDirection(GeneratedDocument d) {
        Object v = pinned(d).get("direction");
        return v == null ? LEGACY_DIRECTION : String.valueOf(v);
    }

    /** The second column's script pinned on a bilingual document at generation; absent (legacy) = ARABIC. */
    static String documentScript(GeneratedDocument d) {
        Object v = pinned(d).get("script");
        return v == null ? LEGACY_SCRIPT : String.valueOf(v);
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> pinned(GeneratedDocument d) {
        Object all = d.getVariables() == null ? null : d.getVariables().get(DOCUMENT_TEXTS);
        if (bilingual(d) && all instanceof Map<?, ?> m && m.get(secondLanguage(d)) instanceof Map<?, ?> t) {
            return (Map<String, Object>) t;
        }
        return Map.of();
    }

    /** A clause row's text in {@code lang} ({@code texts.<lang>}), or null when it has none. */
    @SuppressWarnings("unchecked")
    static Map<String, Object> textIn(Map<String, Object> row, String lang) {
        if (row != null && row.get("texts") instanceof Map<?, ?> t && t.get(lang) instanceof Map<?, ?> m) {
            return (Map<String, Object>) m;
        }
        return null;
    }

    /** The clauses of a bilingual document whose second-language text is missing or stale, in order. */
    @SuppressWarnings("unchecked")
    static List<String> incompleteClauses(GeneratedDocument d) {
        List<String> out = new ArrayList<>();
        if (!bilingual(d)) return out;
        String lang = d.getLanguages().get(1);
        for (String key : d.getClauseOrder()) {
            Map<String, Object> row = (Map<String, Object>) d.getClauses().get(key);
            if (row == null || isSchedule(row)) continue;
            Map<String, Object> t = textIn(row, lang);
            if (t == null || Boolean.TRUE.equals(t.get("stale"))) out.add(key);
        }
        return out;
    }

    /** A pre-populated schedule renders once, full width, in English. */
    private static boolean isSchedule(Map<String, Object> row) {
        return String.valueOf(row.get("source")).startsWith("prepopulated:");
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> documentTexts(GeneratedDocument d, String lang) {
        Object all = d.getVariables() == null ? null : d.getVariables().get(DOCUMENT_TEXTS);
        if (all instanceof Map<?, ?> m && m.get(lang) instanceof Map<?, ?> t) return (Map<String, Object>) t;
        return Map.of();
    }

    private static String pair(String en, String lang, String dir, String other) {
        return "<div class=\"bi\" style=\"" + BILINGUAL_GRID + "\"><div lang=\"en\" dir=\"ltr\">" + en
                + "</div><div lang=\"" + lang + "\" dir=\"" + dir + "\">" + other + "</div></div>";
    }

    /**
     * The bilingual HTML: every block (the title, the meta line, each section, the footer) is a two-column grid, the
     * shipped language beside the second language, with the same section numbering. Every value is escaped by the same
     * {@code h()} in both columns; in the second column figures sit in {@code <bdi dir="ltr">} and data values in
     * {@code <bdi>}, quoted verbatim. Pre-populated schedules render once, full width, in English. The English column
     * is the text of record; the second column's footer says so ({@code governingNote}).
     */
    @SuppressWarnings("unchecked")
    private String renderBilingual(GeneratedDocument d) {
        String lang = secondLanguage(d);
        // The direction the document was generated under, never the LANGUAGE master's current one (a re-render keeps it).
        String dir = "ltr".equals(documentDirection(d)) ? "ltr" : "rtl";
        Map<String, Object> dt = documentTexts(d, lang);
        Map<String, Object> v = d.getVariables();
        StringBuilder sb = new StringBuilder("<article class=\"helix-doc\" data-languages=\"")
                .append(h(String.join(" ", d.getLanguages()))).append("\">");
        sb.append(pair("<h1>" + escape(d.getTitle()) + "</h1>", lang, dir,
                "<h1>" + h(dt.get("title")) + " — <bdi>" + escape(String.valueOf(v.get("borrower"))) + "</bdi></h1>"));
        String enMeta = "<p class=\"meta\"><b>Borrower:</b> " + escape(String.valueOf(v.get("borrower")))
                + " &middot; <b>Amount:</b> " + h(v.get("currency")) + " " + fmt(v.get("amount"))
                + " &middot; <b>Tenor:</b> " + h(v.get("tenorMonths")) + " months</p>";
        String arMeta = "<p class=\"meta\"><b>" + h(dt.get("borrower")) + ":</b> <bdi>"
                + escape(String.valueOf(v.get("borrower"))) + "</bdi> &middot; <b>" + h(dt.get("amount")) + ":</b> <bdi>"
                + h(v.get("currency")) + "</bdi> <bdi dir=\"ltr\">" + fmt(v.get("amount")) + "</bdi> &middot; <b>"
                + h(dt.get("tenor")) + ":</b> <bdi dir=\"ltr\">" + h(v.get("tenorMonths")) + "</bdi> "
                + h(dt.get("months")) + "</p>";
        sb.append(pair(enMeta, lang, dir, arMeta));
        int i = 1;
        for (String key : d.getClauseOrder()) {
            Map<String, Object> row = (Map<String, Object>) d.getClauses().get(key);
            if (row == null) continue;
            int n = i++;
            String text = String.valueOf(row.getOrDefault("text", ""));
            String body = Boolean.TRUE.equals(row.get("trustedHtml")) ? text : mdToHtml(text);
            String en = "<section><h2>" + n + ". " + escape(String.valueOf(row.getOrDefault("title", key))) + "</h2>"
                    + "<p>" + body + "</p><p class=\"prov\"><small>source: "
                    + escape(String.valueOf(row.getOrDefault("source", "template"))) + "</small></p></section>";
            if (isSchedule(row)) {
                sb.append(en);
                continue;
            }
            Map<String, Object> t = textIn(row, lang);
            String other;
            if (t == null) {
                other = "<section data-text=\"missing\"><h2><bdi dir=\"ltr\">" + n + ".</bdi></h2></section>";
            } else {
                String tb = String.valueOf(t.getOrDefault("body", ""));
                String tbody = Boolean.TRUE.equals(t.get("trustedHtml")) ? tb : mdToHtml(tb);
                other = "<section" + (Boolean.TRUE.equals(t.get("stale")) ? " data-text=\"stale\"" : "") + "><h2>"
                        + "<bdi dir=\"ltr\">" + n + ".</bdi> " + escape(String.valueOf(t.getOrDefault("title", ""))) + "</h2>"
                        + "<p>" + tbody + "</p><p class=\"prov\"><small><bdi>"
                        + escape(String.valueOf(t.getOrDefault("source", row.getOrDefault("source", "template"))))
                        + "</bdi></small></p></section>";
            }
            sb.append(pair(en, lang, dir, other));
        }
        String enFoot = "<small>" + (d.isModelAuthored()
                ? "Contains AI-polished clause text (advisory) — non-binding until human-confirmed."
                : "Assembled from the approved template — no model was called — non-binding until human-confirmed.")
                + "</small>";
        String arFoot = "<small>" + h(d.isModelAuthored() ? dt.get("footerModel") : dt.get("footerTemplate"))
                + "<br/>" + h(dt.get("governingNote")) + "</small>";
        sb.append("<footer>").append(pair(enFoot, lang, dir, arFoot)).append("</footer>");
        sb.append("</article>");
        return sb.toString();
    }

    private String fmt(Object amount) {
        if (amount == null) return "0";
        try { return String.format("%,.0f", ((Number) amount).doubleValue()); }
        catch (Exception e) { return h(amount); }   // a caller-supplied non-number is text, escaped
    }

    private String percent(Object rate) {
        try { return String.format("%.2f%%", ((Number) rate).doubleValue() * 100); }
        catch (Exception e) { return h(rate); }
    }

    private String humanise(String key) {
        if (key == null || key.isBlank()) return "";
        String s = key.replace('_', ' ').toLowerCase();
        return Character.toUpperCase(s.charAt(0)) + s.substring(1);
    }

    private String escape(String s) {
        return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&#39;");
    }

    /** Any value woven into document HTML, as escaped text. */
    private String h(Object v) {
        return escape(v == null ? "" : String.valueOf(v));
    }

    /**
     * Escape human/AI-authored free text, then re-enable a tiny, safe Markdown subset
     * ({@code **bold**} / {@code _italic_}). Mirrors CreditProposalService's {@code mdToHtml}
     * so a {@code <script>} in the text becomes {@code &lt;script&gt;} (inert) while ordinary
     * emphasis still renders.
     */
    private String mdToHtml(String s) {
        return escape(s).replaceAll("\\*\\*(.+?)\\*\\*", "<b>$1</b>").replaceAll("_(.+?)_", "<i>$1</i>");
    }
}
