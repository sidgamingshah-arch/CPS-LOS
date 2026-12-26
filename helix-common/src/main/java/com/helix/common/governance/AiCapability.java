package com.helix.common.governance;

/**
 * Catalogue of governed AI capabilities. Wherever an AI endpoint is enforced, it
 * references one of these. Keeping the catalogue centralised means the master-data
 * admin UI can be a fixed list (not free-text), and a regulator-facing inventory
 * of "what AI is present in this platform" is a compile-time artefact, not a doc.
 *
 * <p>Per-jurisdiction overrides are resolved by {@link AiGovernanceClient}. The
 * canonical authority is the {@code AI_GOVERNANCE} master type in config-service.</p>
 */
public enum AiCapability {
    DOC_INTEL("doc-intel", "Document classification + structured extraction"),
    COLLATERAL_INTEL("collateral-intel", "Type-aware collateral data extraction"),
    RAG_OVERLAY("rag-overlay", "Statistical RAG band over the deterministic rating"),
    MACRO_IMPACT("macro-impact", "Macro directional impact on PD"),
    PRICING_OPTIMISER("pricing-optimiser", "Goal-seek pricing scenario optimiser"),
    PRICING_EXCEPTION("pricing-exception", "Concession-approval sub-workflow optimiser"),
    COMMENTARY("commentary", "Narrative commentary drafter"),
    COVENANT_INTEL("covenant-intel", "Covenant extraction + compliance assessment"),
    CPT("cpt", "Client Planning Template (wallet sizing + nudges)"),
    GROUP_SUGGEST("group-suggest", "Group identification advisory match"),
    COPILOT("copilot", "Conversational read-only copilot"),
    MODEL_SCORING("model-scoring",
            "Configurable scoring-model engine — advisory section/question suggestion, human-confirmed"),
    FINANCIAL_EXTRACTION("financial-extraction",
            "Financial-statement spreading extraction — AI drafts figures from documents into the "
            + "spread grid; the analyst confirms the authoritative spread (deterministic figures unchanged)"),
    MONTE_CARLO("monte-carlo-projection",
            "Monte-Carlo financial projections — stochastic simulation over per-line driver "
            + "distributions calibrated from industry / peer / historical inputs (advisory P10/P50/P90 "
            + "bands + breach probability; never moves the authoritative rating/capital/pricing)"),
    CAD_DOC_AI("cad-doc-ai",
            "CAD document verification — advisory signature-specimen match + title/property-document "
            + "field extraction and completeness check over a checklist item. Never auto-complies an "
            + "item: it produces an advisory finding a named human confirms and then sets the status"),
    POLICY_ANSWER("policy-answer",
            "Policy and circular library answers — retrieval over published, in-force documents only; the model drafts "
            + "an answer in which every sentence cites a retrieved passage, else it abstains. Advisory; never changes a "
            + "rule pack, a figure or a status"),
    DECISION_MEMORY_ANSWER("decision-memory-answer",
            "Decision memory answers and analytics narrative — retrieval over the decisions the reader's scope may "
            + "read; the model drafts from the retrieved passages (decisions, proposal versions, conditions, "
            + "deviations, covenants) or the deterministic counts, every sentence cited, else it abstains. Advisory; "
            + "never changes a decision, a figure or a status"),
    COMPANY_INTEL("company-intel",
            "Company and industry intelligence narrative — drafted only from the facts Helix holds (counterparty "
            + "master, ownership, screening, ratings, book concentration, EWS, value chain, project milestones), each "
            + "fenced and every sentence cited, else it abstains. Advisory; never changes a figure or a status"),
    REPORT_INTEL("report-intel",
            "Third-party report intelligence — findings from valuation, legal / title, stock-audit, inspection, LIE and "
            + "other lenders' sanction reports, each anchored to its page and quote; a model finding is kept only when "
            + "its quote is on the cited page. Advisory; a named human confirms, and no figure of record moves"),
    DOC_TRANSLATION("doc-translation",
            "Cross-lingual document translation (E3) — a deal document translated page by page and block by block "
            + "beside its original, the governed TRANSLATION_GLOSSARY applied before and after, figures checked "
            + "verbatim, a deterministic confidence and a 'machine translation — verify' label; a named person "
            + "verifies it. With no model the original only is shown, never a fabricated translation. Advisory"),
    DOCUMENT_QA("document-qa",
            "Cross-document questions over one deal's documents (E3) — retrieval over every page and table of the "
            + "deal's documents (and their machine translations), the model drafts from the fenced passages, every "
            + "sentence cited to a document, page and block, else it abstains. Advisory; never changes a figure"),
    /**
     * Week U5 (lane d): meaning-based passage ranking for the policy library, the decision memory's questions and the
     * deal-documents Q&A. The ONLY capability that ships OFF ({@link #defaultEnabled()}): with it off, retrieval is
     * BM25 byte for byte. It is separate from each feature's drafted-answer capability; neither turns the other on.
     */
    RETRIEVAL_EMBEDDING("retrieval-embedding",
            "Meaning-based (embedding) passage ranking beside BM25 — ranks, never answers", false);

    private final String key;
    private final String description;
    private final boolean defaultEnabled;

    AiCapability(String key, String description) {
        this(key, description, true);
    }

    AiCapability(String key, String description, boolean defaultEnabled) {
        this.key = key;
        this.description = description;
        this.defaultEnabled = defaultEnabled;
    }

    /**
     * The catalogue default: the state read when no AI_GOVERNANCE record governs the capability, or its record states
     * no readable {@code enabled}, and the state the shipped record is seeded with. True for every capability except
     * {@link #RETRIEVAL_EMBEDDING}.
     */
    public boolean defaultEnabled() { return defaultEnabled; }

    /** Stable master {@code recordKey} for this capability. */
    public String key() { return key; }
    public String description() { return description; }
}
