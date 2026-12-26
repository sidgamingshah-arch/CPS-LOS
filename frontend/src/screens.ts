/**
 * screens.ts — the single screen registry (docs/UI-CONTRACT.md §1, §12).
 *
 * Every routed view is declared here ONCE: its nav label (which is also the page title), its
 * display group (the lifecycle section the Deal Workspace "Modules for this deal" row groups it
 * under), the LEGACY role-scope group it had before the redesign (role-scope.ts FALLBACK and the
 * seeded ROLE_WORKSPACE master records are keyed by those old titles, so RBAC-shaped navigation is
 * evaluated against `scopeGroup`, never against the display group or the workbench), the context
 * it carries (deal / counterparty / record / book / config), a one-line purpose, the longer `info`
 * text that sits behind the page header's single InfoDot, and the AI capability the screen hosts.
 *
 * The screen key is the canonical route. The sidebar's module tree is NOT built from the display
 * groups: it lists the sixteen workbenches of workbenches.ts by tier, each a named set of these
 * screens shown as its tabs (a tab keeps its screen's key, label and scopeGroup). The page header
 * title, the browser tab, the command palette (every screen as "<Workbench> › <Tab>"), the
 * workbench tab strip, the Deal Workspace "Modules for this deal" row and the contract sweep are
 * all derived from this file and workbenches.ts, so they cannot drift from one another.
 */
import { GROUP_ASSESS, GROUP_CONFIG, GROUP_LIMITS, GROUP_ORIGINATE, GROUP_OVERVIEW, GROUP_PORTFOLIO } from "./role-scope";
import { CASE_WIDE, JOURNEY, STAGES, isHubKey, journeyOf } from "./case-stages";
import { OUTSIDE_WORKBENCHES, WORKBENCHES, workbenchMeta, workbenchOf } from "./workbenches";

/* The case navigator's stage map and the workbenches are each declared once in a dependency-free module
   (case-stages.ts, workbenches.ts) and re-exported here, so a page imports the registry, the stage map and the
   workbenches from one module. */
export * from "./case-stages";
export * from "./workbenches";

/**
 * What a screen is scoped to.
 *  - deal          carries the DealContextBar (PageHeader context="deal").
 *  - record-deal   lists records that BELONG to a deal; the header also carries the DealContextBar.
 *  - record        lists records that are not deal-owned; the header carries a labelled EntityPicker.
 *  - counterparty  carries the CounterpartyContextBar.
 *  - book          book-wide; no deal bar, the active deal stays in memory but leaves the URL.
 *  - config        configuration / governance screens.
 *  - none          neither (My Workspace, Credit Intel, the portal, NotFound).
 */
export type ScreenContext = "deal" | "record-deal" | "record" | "counterparty" | "book" | "config" | "none";

export type ScreenMeta = {
  key: string;
  label: string;
  /** Display group per contract §12: the lifecycle section of the Deal Workspace modules row (the sidebar lists workbenches). */
  group: string;
  /** The legacy role-scope group title the item had before the redesign. */
  scopeGroup: string;
  context: ScreenContext;
  /** One line, <= 140 chars. */
  purpose: string;
  /** Longer explanatory copy; rendered behind the page header's single InfoDot. */
  info: string;
  /** The AI capability the screen hosts (a key from AiCapability.java). */
  aiCapability?: string;
  /** True only for a screen that is WHOLLY AI (nothing on it works with the capability off). */
  wholeAi?: boolean;
  /**
   * A module that works ON a deal although its own context is not "deal" (Limits and Collateral
   * Journey are counterparty-scoped; RAROC Roll-ups is a book screen). dealScreens() lists it in
   * the Deal Workspace "Modules for this deal" row (contract §13.3); dealModuleRoute() says how to
   * open it for a given deal.
   */
  dealModule?: boolean;
  /** A navigation screen: a workbench tab (or Credit Intel), listed by the command palette. */
  nav: boolean;
};

/** Display groups in lifecycle order (contract §12): the Deal Workspace modules row; the sidebar lists workbenches. */
export const DISPLAY_GROUPS = [
  "Overview",
  "Counterparties",
  "Origination",
  "Credit Analysis",
  "Credit Decision",
  "Documentation & Disbursement",
  "Monitoring",
  "Reports & Operations",
  "Administration",
] as const;

const S = (
  key: string, label: string, group: string, scopeGroup: string, context: ScreenContext,
  purpose: string, info: string, extra: Partial<Pick<ScreenMeta, "aiCapability" | "wholeAi" | "nav" | "dealModule">> = {},
): ScreenMeta => ({ key, label, group, scopeGroup, context, purpose, info, nav: true, ...extra });

export const SCREENS: ScreenMeta[] = [
  // ---- Overview ----
  S("home", "My Workspace", "Overview", GROUP_OVERVIEW, "none",
    "Your tasks, queries, approvals and pipeline, scoped to your role.",
    "Role-scoped workspace: the tasks, queries, approvals and pipeline that need you, with a deep link to the screen that resolves each one."),
  S("dashboard", "Portfolio Dashboard", "Overview", GROUP_OVERVIEW, "book",
    "Book-level figures of record, early-warning signals and concentrations.",
    "Portfolio and book-level intelligence. Every figure is quoted from the deterministic engines; drill-downs open Exposures with a filter and never change the active deal."),
  S("workspace", "Deal Workspace", "Overview", GROUP_OVERVIEW, "deal",
    "The case file for the active deal: lifecycle, figures of record and every module for it.",
    "Deal workspace: the lifecycle strip, the figures of record and a link to every module that works on this deal. AI drafts and extracts; named humans confirm and decide."),
  S("copilot", "Credit Intel", "Overview", GROUP_OVERVIEW, "none",
    "Scoped, grounded, non-binding answers about a deal or the whole book.",
    "Credit Intel answers within your role's scope, grounded in platform data. It never approves, prices or books anything; a named human acts on what it says.",
    { aiCapability: "copilot", wholeAi: true }),
  S("policylibrary", "Policy Library", "Overview", GROUP_OVERVIEW, "none",
    "The bank's policies and circulars, versioned, with answers cited to the page they come from.",
    "Policy and circular library (F1): every version with its status — a credit-policy or credit-administration person uploads, a different one publishes, and publishing marks earlier versions superseded (kept). Questions are answered only from published documents in force on the as-of date; every drafted sentence cites its passage, or the answer abstains. With no model configured the ranked passages are shown with their citations. Advisory: nothing here changes a rule pack, a figure or a status.",
    { aiCapability: "policy-answer" }),
  S("casework", "Queues & Delegation", "Overview", GROUP_PORTFOLIO, "record",
    "Inbox, queues, claims, reassign, send-back, delegation and per-task timelines.",
    "Delegation and casework: inbox and team roll-up, queues and claim, reassign / send-back / complete / withdraw, round-robin and out-of-office delegation, per-task TAT timeline. SoD is server-enforced."),

  // ---- Counterparties ----
  S("counterparties", "Counterparties", "Counterparties", GROUP_ORIGINATE, "counterparty",
    "Onboarding, KYC/CDD, UBO, screening and the counterparty lifecycle.",
    "Onboarding, KYC/KYB and UBO. Screening hits, external ratings and lifecycle changes are admitted only by a named human; the counterparty you pick here is carried to Client Planning, Limits, Source Feeds and Collateral Journey."),
  S("groups", "Borrower Groups", "Counterparties", GROUP_ORIGINATE, "record",
    "Group identification, group insights and the combined credit proposal.",
    "Advisory group identification, group insights and the combined credit proposal. Member figures are quoted unchanged; only a human tags a group.",
    { aiCapability: "group-suggest" }),
  S("companyintel", "Company Intelligence", "Counterparties", GROUP_OVERVIEW, "counterparty",
    "A company profile and its industry view, assembled from what Helix holds; NOT STATED where it holds nothing.",
    "Company and industry intelligence (F3): the counterparty master, ownership graph, group, screening and adverse media, external ratings, bureau, value chain and project milestones; and the sector's book concentration, early-warning signals, the book's peers and the sector guide AI CAM accepted. Every figure is quoted from its owning read; filings, charges and litigation registers are NOT STATED until their connectors land. A narrative is AI-drafted only from the cited facts, advisory, and confirmed by someone other than its requester.",
    { aiCapability: "company-intel" }),
  S("opportunities", "My Book Opportunities", "Counterparties", GROUP_ORIGINATE, "none",
    "Opportunity scores across your book, each factor and weight explained; you decide and record what you did.",
    "Book-level next-best-action (F4): every obligor you own as RM of record scored on the governed OPPORTUNITY_SCORING policy — renewal due, utilisation headroom, cross-sell whitespace and wallet share from the client planning template, less open early-warning signals — with each factor's weight, signal and the facts it was read from. Deterministic and advisory; the platform never contacts anyone. Record an opportunity taken or dismissed with a reason, link the application it converted into, and (only when the policy allows) propose supplier / customer leads for an RM head's approval."),
  S("cpt", "Client Planning", "Counterparties", GROUP_ORIGINATE, "counterparty",
    "Client planning template: wallet sizing, cross-sell whitespace and completeness nudges.",
    "Client Planning Template: client overview, exposure roll-up, cross-sell whitespace, three-scenario wallet sizing and completeness nudges. Deterministic figures are quoted verbatim; the RM confirms.",
    { aiCapability: "cpt" }),
  S("sourcefeeds", "Source Feeds", "Counterparties", GROUP_ORIGINATE, "counterparty",
    "Registry, tax and bureau feeds, source documents and news signals for a counterparty.",
    "Source-system auto-populate: registry, GST/tax and bureau feeds propose profile fields with per-field provenance; a human accept is the only authoritative write. Source documents go into the governed DMS; news and adverse-media signals never become screening results."),
  S("ipnotes", "In-Principle Notes", "Counterparties", GROUP_ORIGINATE, "record",
    "In-principle sponsorship notes that precede a full application.",
    "In-principle notes: raised, approved by a different named human, and converted into a deal."),

  // ---- Origination ----
  S("deals", "Deal Pipeline", "Origination", GROUP_ORIGINATE, "book",
    "The origination pipeline.",
    "Origination pipeline. Open a deal to make it the active deal across every deal-scoped screen."),
  S("structuring", "Deal Structuring", "Origination", GROUP_ORIGINATE, "deal",
    "Specialised structures: group, joint or dual obligor, syndication, FI ICR and renewal copy.",
    "Specialised CP variants: group, joint/dual-obligor, syndication, FI ICR and renewal copy, plus DoA-routed amendments to the facility of record."),
  S("collateraljourney", "Collateral Journey", "Origination", GROUP_ORIGINATE, "counterparty",
    "Counterparty-level collateral, multi-borrower allocation, revaluation and charge posture.",
    "Collateral held at counterparty level: multi-borrower allocation capped server-side at effective value, climate bands confirmed by a second human, cash margin with its own lien, and advisory triggers from COLLATERAL_MASTER thresholds. Market value moves only through the revaluation apply-gate.",
    { aiCapability: "collateral-intel", dealModule: true }),
  S("scf", "Supply-Chain Finance", "Origination", GROUP_ORIGINATE, "record",
    "Anchor programmes, deterministic spoke eligibility and the programme limit.",
    "Supply-chain finance: anchor programme, deterministic spoke eligibility, PRODUCT_PAPER noting and the programme limit via limit-service."),
  S("syndication", "Syndication", "Origination", GROUP_ORIGINATE, "deal",
    "Syndicate book, fee waterfall, agency reconciliation and participant feed.",
    "Agency desk for syndicated deals: syndicate book, fee waterfall, agency reconciliation and participant statements."),
  S("syndicationim", "Syndication IM", "Origination", GROUP_ORIGINATE, "record-deal",
    "Information memorandum: draft, circulate and finalise, versioned and human-gated.",
    "Information memorandum for a syndicated deal: draft, circulate, finalise. Versioned; the finaliser must differ from the creator."),

  // ---- Credit Analysis ----
  S("spreading", "Financial Spreading", "Credit Analysis", GROUP_ORIGINATE, "deal",
    "Multi-period spread with cell provenance, overrides with reasons and ratios.",
    "Multi-period spreading grid with cell provenance, an override-with-reason gate and deterministic ratios. FinExtract is the built-in extraction module; the built-in parser is its labelled offline fallback.",
    { aiCapability: "financial-extraction" }),
  S("docintel", "Document Intelligence", "Credit Analysis", GROUP_ORIGINATE, "deal",
    "Document classification, extraction for human confirmation, language tools and checks.",
    "Document intelligence: classification, structured extraction that a human confirms, language normalisation, translation and document checks. Extraction is parser-based and model-enhanced when enabled.",
    { aiCapability: "doc-intel" }),
  S("thirdpartyreports", "Third-party reports", "Credit Analysis", GROUP_ORIGINATE, "deal",
    "Valuation, title, stock-audit, inspection, LIE and other lenders' reports read into findings with page anchors.",
    "Third-party report intelligence (E2): every finding states its page and the line it was read from, and who read it — the deterministic parser, or a model whose quote was verified on the cited page. Chains of title, encumbrances and valuations are compared across reports and against the collateral of record, and the findings are triangulated against the spread and the external data, both sides quoted. A person other than the analyst confirms each finding; only a confirmed other-lender facility enters the multiple-banking record, and a valuation is never applied. Stock-audit and inspection observations are tracked to closure by a different person.",
    { aiCapability: "report-intel" }),
  S("bankingasr", "Account Statement Review", "Credit Analysis", GROUP_ORIGINATE, "record-deal",
    "Account statement review: deterministic conduct metrics and a human-confirmed summary.",
    "Account statement review: deterministic conduct metrics and an advisory narrative a human confirms. It never touches a figure of record."),
  S("risklab", "Risk Lab", "Credit Analysis", GROUP_ASSESS, "deal",
    "The rating of record, capital, the scoring model and advisory overlays beside it.",
    "Rating of record, capital and the scoring model, with advisory overlays (statistical RAG band, macro directional impact) shown beside the authoritative grade, which they never move.",
    { aiCapability: "rag-overlay" }),
  S("ratingquestionnaire", "Rating Questionnaire", "Credit Analysis", GROUP_ASSESS, "deal",
    "Guided questionnaire for the scoring model, with evidence suggestions a human confirms.",
    "Guided dynamic questionnaire from the MODEL_DEFINITION master: resumable, server-enforced constraints, evidence suggestions with provenance that a human confirms. The rating of record never moves."),
  S("ratingmodifiers", "Rating Modifiers", "Credit Analysis", GROUP_ASSESS, "deal",
    "Support uplift and credit-policy notches, proposed and confirmed by a different human.",
    "Parent / government / guarantee support uplift and credit-policy notch. Every cap, threshold and notch comes from the RATING_MODIFIER_POLICY master; proposing moves nothing, and a different named human confirms within their notch authority."),
  S("projections", "Projections", "Credit Analysis", GROUP_ASSESS, "deal",
    "Multi-year proforma, driver assumptions, projected DSCR and sensitivity.",
    "Multi-year proforma: analyst-set driver assumptions, projected DSCR, sensitivity, scenarios, rolling TTM, group consolidation and the version chain.",
    { aiCapability: "monte-carlo-projection" }),
  S("assessment", "Facility Assessment", "Credit Analysis", GROUP_ASSESS, "deal",
    "Assessed limits per facility: the governed method, its workings and the variance to the request.",
    "Deterministic facility assessment under the governed ASSESSMENT_METHOD pack: working capital (turnover, MPBF I / II, cash budget, the bank's cash-flow formula), trade and non-fund (packing credit, bill discounting, vendor / dealer, LC, BG, SBLC) and term loans (DSCR, moratorium, DCCO, balloon, schedule options, stress). Every run is a new version pinned to its pack; a credit officer other than the analyst who ran it confirms the assessment of record. Advisory to the credit decision: the rating, capital and pricing of record never move."),
  S("pricinglab", "Pricing Lab", "Credit Analysis", GROUP_ASSESS, "deal",
    "RAROC pricing of record, the goal-seek optimiser and concession approvals.",
    "Pricing of record with the goal-seek scenario optimiser beside it and the L1 / L2 concession-approval workflow. The authoritative price is never mutated by the optimiser.",
    { aiCapability: "pricing-optimiser" }),
  S("raroccase", "RAROC Calculator", "Credit Analysis", GROUP_ASSESS, "record",
    "Price a transaction that has no deal yet, on the same deterministic engines.",
    "Standalone RAROC: price a transaction with no deal yet, using the same deterministic engines as the deal path. Attaching a case to a deal is human-gated."),
  S("autodecisionquote", "Quick Decision", "Credit Analysis", GROUP_ASSESS, "record",
    "Read what the automated-decision policy would do with a few entered facts — indicative, never a decision.",
    "Indicative automated-decision quote (H.7): the dual-signed AUTO_DECISION_POLICY in force run over facts a person enters, with every rule and cap result, the evidence a real deal must still show (to be evidenced, never entered) and the scheme's standard conditions. DETERMINISTIC · POLICY, no model. Recorded for the person who asked; it writes no decision, assessment, outbox row or notice."),
  S("risknotes", "Risk Notes", "Credit Analysis", GROUP_ASSESS, "record-deal",
    "Independent risk-function opinion: draft, submit, review and approve.",
    "Independent risk note: the risk function's opinion record, draft to submit to review to approve. The rating of record never moves."),

  // ---- Credit Decision ----
  S("cockpit", "Decision Cockpit", "Credit Decision", GROUP_ASSESS, "deal",
    "One read-first screen for the approver: rating, pricing, covenants, exposure and the decision.",
    "Approver decision cockpit: rating, pricing, covenants, exposure, precedents and the advisory credit summary on one screen, with the named-human decision routed per DoA.",
    { aiCapability: "commentary" }),
  S("committee", "Committee Room", "Credit Decision", GROUP_ASSESS, "deal",
    "Committee quorum voting, round history and the sanction letter.",
    "Committee and quorum voting with SoD (the router cannot vote, no double vote), round history and the sanction letter, which a human confirms."),
  S("committeemeetings", "Committee Meetings", "Credit Decision", GROUP_ASSESS, "none",
    "Committee meetings: agenda, attendance against quorum, session and confirmed minutes.",
    "Committee meetings: the secretary opens a meeting, builds the agenda from pending committee decisions, records attendance against quorum and runs the session; deterministic minutes are drafted from the recorded facts and confirmed by the chair into the document store."),
  S("creditproposal", "Credit Proposal", "Credit Decision", GROUP_ASSESS, "deal",
    "CAM authoring: format, versioned generation, format compare and AI CAM narrative.",
    "CAM authoring: format picker, versioned generation and a non-persisting side-by-side format compare. Figures are identical across formats; the AI CAM narrative and proposal commentary are advisory until a human confirms them.",
    { aiCapability: "commentary" }),
  S("commentary", "Proposal Commentary", "Credit Decision", GROUP_ASSESS, "deal",
    "Grounded narrative sections for the proposal, confirmed or rejected by a reviewer.",
    "Proposal commentary: grounded section drafts, each stating whether a model drafted it. A reviewer who is not the drafter confirms or rejects; only confirmed text reaches the proposal.",
    { aiCapability: "commentary" }),
  S("annexures", "CAM Annexures", "Credit Decision", GROUP_ASSESS, "record-deal",
    "Master-driven annexures: draft, submit, review and approve with SoD.",
    "CAM annexures driven by the ANNEXURE_TYPE master: sections materialised and version-pinned, an optional advisory draft, and DRAFT to SUBMITTED to REVIEWED to APPROVED with reviewer and approver different from the author. Deal figures are untouched."),
  S("coi", "Conflict of Interest", "Credit Decision", GROUP_ASSESS, "deal",
    "Named-human conflict-of-interest declarations for the decision and the vote.",
    "Conflict-of-interest attestations: a named human's own declaration. They gate the decision or vote only where the DoA pack requires it."),
  S("doccompare", "Document Compare", "Credit Decision", GROUP_ASSESS, "deal",
    "Deterministic change table between two generated documents.",
    "Deterministic incremental-change diff between two generated documents: ADDED / REMOVED / CHANGED / UNCHANGED, side by side, read-only over the sources."),
  S("notings", "Notings", "Credit Decision", GROUP_ASSESS, "record",
    "Governed decision records: raise, approve, CAD authorize.",
    "Notings: governed decision records with an approver who differs from the raiser."),
  S("decisionmemory", "Decision Memory", "Credit Decision", GROUP_OVERVIEW, "none",
    "Past sanctions, declines, renewals, amendments and closures: search, precedents and recurring-condition analytics.",
    "Decision memory (F2): every past decision, amendment and closure with the proposal version of record, its conditions, deviations, covenants and memo narratives — searchable with filters, ranked, with related-entity discovery and precedents for a live case. You find only what your role's scope may read (bank-wide, or your own book as RM of record), and the page says which. Analytics are deterministic counts; a drafted answer or narrative is advisory and cites the decision and proposal version it rests on, or abstains.",
    { aiCapability: "decision-memory-answer" }),

  // ---- Documentation & Disbursement ----
  S("cad", "CAD Checklist", "Documentation & Disbursement", GROUP_ASSESS, "record-deal",
    "Credit administration checklist, waivers and deviations, and limit release.",
    "Credit administration: checklist from the master, two-level waiver / deviation approval and the limit-release trigger with explicit human attestations.",
    { aiCapability: "cad-doc-ai" }),
  S("docgen", "Document Generation", "Documentation & Disbursement", GROUP_ASSESS, "deal",
    "Template-driven documents with clause surgery and a human confirm-lock.",
    "Template-driven document generation: add, remove and edit clauses, then a human confirms and the document locks."),
  S("docversions", "Document Versions", "Documentation & Disbursement", GROUP_ASSESS, "deal",
    "Pre-populated documents, the append-only DMS version chain and per-stage templates.",
    "Pre-populated document generation with figures quoted from the source of record, an append-only DMS version chain (immutable, SHA-256 verified, governed confirm-lock supersede) and per-stage EMAIL_TEMPLATE bindings."),
  S("execution", "Document Execution", "Documentation & Disbursement", GROUP_ASSESS, "record-deal",
    "Signatory matrix, e-sign facade and execution status; the source document stays unchanged.",
    "Document execution: signatory matrix (internal / customer), e-sign facade, status stepper and deferral / waiver tags. The source document is unchanged."),
  S("perfection", "Security Perfection (MOE)", "Documentation & Disbursement", GROUP_ASSESS, "record-deal",
    "Mortgage / MOE security perfection: ordered, role-gated steps and vendor RFQ.",
    "Mortgage / MOE security perfection: ordered role-gated steps, MOE-vetting SoD, vendor RFQ and an optional limit-release gate."),
  S("disbursement", "Disbursement & CPs", "Documentation & Disbursement", GROUP_LIMITS, "deal",
    "Pre-disbursement gate, CP register, drawdown maker-checker and limit booking.",
    "Pre-disbursement gate: condition-precedent register, drawdown maker-checker and limit-utilise booking."),
  S("drawingpower", "Drawing Power", "Documentation & Disbursement", GROUP_LIMITS, "deal",
    "Working-capital drawing power from the borrowing base; the ledger is unchanged.",
    "Working-capital drawing power: deterministic borrowing-base assessment against values quoted from limit-service. The ledger is unchanged."),
  S("limits", "Limits", "Documentation & Disbursement", GROUP_LIMITS, "counterparty",
    "Multi-level limit tree, fungibility, utilisation and the EOD batch.",
    "Multi-level limit tree built from the deal, fungibility roll-up, View / Validation / Utilisation APIs, country and department limits and FI transactions.",
    { dealModule: true }),
  S("icrcountry", "Country FI Review (ICR)", "Documentation & Disbursement", GROUP_LIMITS, "record",
    "Country review of tagged FIs with simultaneous renewal and a per-FI outcome.",
    "Country ICR review: FIs tagged by the FI_ICR structure tag and counterparty country, deterministic quoted line / utilisation / rating / expiry, simultaneous renewal with a per-FI outcome, maker-checker and combined-band escalation."),

  // ---- Monitoring ----
  S("covenants", "Covenants", "Monitoring", GROUP_ASSESS, "deal",
    "Covenants of record, scheduled testing, tracking and covenant intelligence.",
    "Covenants of record, scheduled testing, the tracking state machine and covenant intelligence (extraction from CP text that a human confirms). The deterministic recompute is the arbiter.",
    { aiCapability: "covenant-intel" }),
  S("monitoring", "Deferrals & Conditions (MER)", "Monitoring", GROUP_PORTFOLIO, "deal",
    "Deferred documents, conditions subsequent, renewals, reminders and escalation.",
    "Monitoring and the MER register: deferred documents, conditions subsequent, renewals, reminders, escalation and the DMS feed. Verifier differs from submitter; waiver differs from owner."),
  S("exceptions", "Exceptions & Reminders", "Monitoring", GROUP_PORTFOLIO, "deal",
    "Cross-module roll-up of open exceptions, manual ticklers and rating reviews.",
    "Unified exception cockpit: a read-only roll-up of open covenant / MER / CAD / limit / EWS items (it never mutates a source), plus manual ticklers resolved maker-checker (resolver differs from owner)."),
  S("srm", "Reviews & Renewals (SRM)", "Monitoring", GROUP_PORTFOLIO, "record",
    "Structured review and renewal on the Noting engine.",
    "Structured review / renewal on the Noting engine: SRM_CHECKLIST, a linked SRM_RENEWAL noting, and AUTHORIZED advances the MER next-review date."),
  S("monitoringartifacts", "Visits & Monitoring Reports", "Monitoring", GROUP_PORTFOLIO, "record",
    "Call memos, plant visits, stock audits and other governed monitoring records.",
    "One master-driven lifecycle for call memo, plant visit, LCR, QPR, broker, stock audit and audit note: review, approve and authorize with SoD, vendor RFQ. ECL and exposure are untouched."),
  S("escrow", "Escrow Monitoring", "Monitoring", GROUP_PORTFOLIO, "record",
    "Versioned budget lines, tagged transactions and a deterministic budget variance band.",
    "Escrow monitoring: append-only versioned budget lines, category-tagged transactions and a deterministic budget-vs-actual variance band from VALIDATION_PARAMETER. ECL, exposure and limits are untouched."),
  S("customer360", "Customer-360", "Monitoring", GROUP_PORTFOLIO, "deal",
    "Counterparty 360: profile, limits, triggers, financials, RAROC and provisioning.",
    "Borrower 360: profile, limits, triggers, financials, RAROC and provisioning, quoted from the figures of record."),
  S("exposures", "Exposures", "Monitoring", GROUP_PORTFOLIO, "book",
    "Booked exposures, filterable from any dashboard tile.",
    "Booked exposures: a filterable book list you drill into from any dashboard tile, composition or concentration. A row opens Customer-360."),
  S("globalcashflow", "Global Cash-flow", "Monitoring", GROUP_PORTFOLIO, "record",
    "Consolidated debt service across obligor, guarantors and group members.",
    "Global / combined cash-flow: relationship-consolidated debt service across obligor, guarantors and group members, a deterministic combined DSCR and per-member contribution. Member spreads are untouched."),

  // ---- Reports & Operations ----
  S("mis", "Portfolio MIS", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "Composition, RAROC variance, ECL, ageing and watchlist across the book.",
    "Book MIS: composition, RAROC variance, ECL, days on book and the watchlist, quoted from the figures of record."),
  S("reportbuilder", "Ad-hoc Reports", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "Self-service reports over whitelisted datasets; saved definitions are maker-checker.",
    "Self-service reporting over whitelisted datasets with deterministic figures. Saved definitions are approved by a checker."),
  // Every widget runs through the report engine as the reader and needs report-run, so no role's GROUP grants it: the
  // scope group is one no role-scoped FALLBACK entry holds, and role-scope.ts FALLBACK grants it as an ITEM to the UI
  // roles holding ProtectedAction.REPORT_RUN (the portfoliodashboard pattern). A see-all identity sees it.
  S("dashboarddesigner", "Dashboard Designer", "Reports & Operations", GROUP_CONFIG, "book",
    "Lay out widgets over the governed report datasets; each widget is read in your own scope.",
    "Dashboard Designer (U5): personal dashboards (yours alone) and shared, maker-checker DASHBOARD_DEFINITION dashboards of KPI, table and bar widgets over the governed report datasets. Every widget is run as you, inside your own scope; a money measure is bound to one currency, and a figure that cannot be stated reads Not stated. Deterministic and read-only over the book."),
  S("ratingtransitions", "Rating Transitions", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "Rating transition matrix from origination to current over booked exposures.",
    "Rating transition matrix from origination to current over booked exposures (not period over period), on ladder-ordered axes. Deterministic and read-only."),
  S("companyrating", "Company Rating", "Reports & Operations", GROUP_PORTFOLIO, "deal",
    "The per-counterparty rating document, assembled from the record and never recomputed.",
    "Company Rating document: grade with PD / LGD / EAD, scorecard factors, override and approval provenance, capital, pricing, peers and grade history. Assembled from the record, never recomputed; print / PDF."),
  S("rarocrollup", "RAROC Roll-ups", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "RAROC roll-up from facility to group, quoted from the source of record.",
    "RAROC roll-up: facility to transaction to CIF to group, detailed or summary; of-record aggregate vs granular per-facility vs booked. Quoted, never recomputed; deterministic and read-only.",
    { dealModule: true }),
  S("tatreports", "Turnaround (TAT) Reports", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "Cycle time, SLA breach, rework and throughput over cases and queries.",
    "TAT and operations reporting over the case and query layer: cycle time, SLA breach, rework and throughput. Deterministic."),
  S("workflowtracker", "Workflow Tracker", "Reports & Operations", GROUP_PORTFOLIO, "deal",
    "The deal's lifecycle from the WORKFLOW_DEFINITION pack, human gates and SLAs.",
    "Lifecycle from the WORKFLOW_DEFINITION pack: human gates, the autonomy guard and SLAs per stage."),
  S("exports", "Downstream Exports", "Reports & Operations", GROUP_PORTFOLIO, "book",
    "Canonical outbound feeds to ERM, Finance/GL, CPR and CRILC as idempotent batches.",
    "Canonical outbound feeds to ERM, Finance/GL, CPR and CRILC. Each as-of day is one idempotent batch; re-running returns the existing batch."),
  // Its only read (portfolio GET /api/portfolio/dashboard) needs report-dataset-bankwide, so no role's GROUP grants it:
  // the scope group is one no role-scoped FALLBACK entry holds, and role-scope.ts FALLBACK grants it as an ITEM to the
  // UI roles holding ProtectedAction.REPORT_DATASET_BANKWIDE (the dataprotection pattern). A see-all identity sees it.
  S("portfoliodashboard", "Asset Quality Dashboard", "Reports & Operations", GROUP_CONFIG, "book",
    "DPD buckets, related-party exposure, average yield, top ECL and top defaulters, in one currency with its basis.",
    "Asset quality dashboard (Theme M): DPD buckets by the governed PROVISIONING pack's IRAC / SMA classes, related-party exposure, the EAD-weighted average yield as priced, the top-N ECL and the ECL stage-3 defaulters. Money is stated in one currency with its basis; a figure that cannot be stated reads Not stated. Deterministic and read-only; Excel and Print / PDF export what is shown. Bank-wide only: it opens for the roles that may read every counterparty's book."),

  // ---- Administration ----
  S("rulepacks", "Jurisdictions & Rule Packs", "Administration", GROUP_CONFIG, "config",
    "Versioned, dual-signed rule packs per jurisdiction.",
    "The regulatory abstraction layer: versioned rule packs per jurisdiction, each activated by two sign-offs."),
  S("calibrationpreview", "Calibration Impact Preview", "Administration", GROUP_CONFIG, "config",
    "RATING_PD_MAP candidate vs active: grade counts, PD and EL deltas, DoA routing effect.",
    "RATING_PD_MAP candidate vs active: per-grade counts, PD and EL deltas and the DoA routing effect. Read-only; no outcome-based evidence."),
  S("masters", "Master Data", "Administration", GROUP_CONFIG, "config",
    "The generic master-data engine with maker-checker and bulk upsert.",
    "Generic master-data engine behind every 'X Master' in the platform, with maker-checker SoD and bulk upsert."),
  S("memotemplates", "Memo Templates", "Administration", GROUP_CONFIG, "config",
    "The credit-memo formats AI CAM drafts with, per request type, versioned and approved by a second person.",
    "Memo templates, section prompts and the request types (Theme A1): each version's state, the diff between two versions and the impact of publishing one. A credit-policy or credit-administration person drafts and submits; a different one approves and publishes. Retiring a format is approved the same way, and a rollback is a new draft. No format moves a figure of record."),
  S("borrowerprofilepolicy", "Borrower Profile Policy", "Administration", GROUP_CONFIG, "config",
    "Field-level borrower-profile policy: mandatory and hidden fields per tab.",
    "Field-level borrower-profile policy: mandatory / hidden per tab and a deterministic completeness gate, maker-checker."),
  S("modelbuilder", "Model Builder", "Administration", GROUP_CONFIG, "config",
    "Scoring models: sections, typed parameters, visibility rules and master-driven options.",
    "Configure scoring models: sections, typed parameters, visibility rules and master-driven options, maker-checker."),
  S("formulabuilder", "Formula Builder", "Administration", GROUP_CONFIG, "config",
    "Visual FINANCIAL_TEMPLATE formula authoring with live validation and a dry run.",
    "Visual FINANCIAL_TEMPLATE authoring: extra input / derived lines and ratios, references from the resolved chart, live validation mirroring the server's authoring gate, and a dry run against a real deal's period (never persisted). Maker-checker."),
  S("approvalrules", "Approval Rules", "Administration", GROUP_CONFIG, "config",
    "Scoring-approval policy as a visual matrix, first match wins, with simulation.",
    "Scoring-approval policy: visual matrix, first-match-wins routing, simulate, maker-checker save. Never touches a figure."),
  S("governance", "AI Governance", "Administration", GROUP_CONFIG, "config",
    "The AI off-switch per capability, with per-jurisdiction overrides.",
    "AI off-switch per capability with per-jurisdiction override. Toggles are maker-checker; the server enforces them with 403."),
  S("llmconfig", "LLM Configuration", "Administration", GROUP_CONFIG, "config",
    "The governed model provider, model, limits and per-capability overrides.",
    "Governed LLM chokepoint: provider, model, limits and per-capability overrides. The API key is write-only; provider none means fully deterministic. A save invalidates every service cache."),
  S("llmusage", "LLM Usage", "Administration", GROUP_CONFIG, "config",
    "AI telemetry per capability: outcomes, latency, tokens, governed cost, confidence and human edit / rejection rates.",
    "AI telemetry (Theme C4) for a chosen period: per capability and service, calls and outcomes (answered / abstained / withheld / egress refused / failed), latency p50 / p95, tokens in / out, cost from the governed LLM_PRICE master (Not stated when no price is governed), confidence, the human edit / rejection rates read from the gates, and the hallucination proxy; drill down to the calls. Read-only."),
  S("autodecisionmonitor", "Automated Decision Monitoring", "Administration", GROUP_CONFIG, "config",
    "The automated decision lane's kill switch, QA queue, outcome rates and drift.",
    "Automated decision lane (H.5): the kill switch (one CRO / Head of Credit suspends ALL, a policy or a scheme at once; resuming is maker-checker), the QA queue of sampled automated decisions (a credit officer confirms or flags with a reason), volumes and decline / refer / QA flag rates per scheme and month with numerator and denominator (Not stated with no denominator), override / appeal / early-delinquency rates where recorded, and drift against the pack's thresholds. Deterministic: a dual-signed rule pack, never AI."),
  S("integrationhub", "Integration Hub", "Administration", GROUP_CONFIG, "config",
    "Inbound connectors, outbound feeds and the append-only audit event stream.",
    "Integration Hub: inbound connectors (canonical ingestion), outbound feeds (symmetric export) and the append-only audit event stream. Read-only."),
  S("channelintake", "Channel Intake", "Administration", GROUP_CONFIG, "config",
    "Applications a sales channel delivered, the counterparty each resolved to and the prospects awaiting adoption.",
    "Channel intake register (Theme I): every application an online journey, partner or API consumer delivered through the canonical intake — the channel and its reference, the application and its status, the counterparty it resolved to (an existing obligor, or a new prospect with no RM of record), possible name-only duplicates, document acceptance and adoption. Applications from the bank's own application page arrive on the PORTAL channel, marked self-asserted identity, and a card states whether that page is open and why not. One gate: Adopt as maker (a person holding originate); a different person then approves the obligor. Nothing here routes or decides."),
  S("apiusage", "API Usage", "Administration", GROUP_CONFIG, "config",
    "Requests, errors and latency per service and endpoint, and every service's API document.",
    "API usage (Theme L): per service and endpoint, requests, client and server errors, mean latency and the recent median / 95th percentile / max, read from each service's own authorised API (api-usage-read) — never the raw metrics endpoint, which is internal to the bank's monitoring. A service that could not be read is Not stated. Each instance counts since it started. Below, the gateway's index of every service's OpenAPI document. Read-only."),
  S("branding", "Branding", "Administration", GROUP_CONFIG, "config",
    "The bank's product name, logo and colours, applied once a second person approves.",
    "Branding (Theme N): prepare the BRANDING record — product name, tagline, a stored PNG / JPEG logo and the Studio colours, checked live against WCAG AA text contrast. It goes to the Master Data approval queue and applies to the colours, the brand mark, the sign-in page and the browser title only when a different person approves it. The AI / human / deterministic lane colours are not brandable."),
  S("dataconnectors", "Data connectors", "Administration", GROUP_CONFIG, "config",
    "External data providers: registry, approvals, quotas and cost, freshness and the call log.",
    "External data connector hub (D3): every provider of MCA, bureau, CRILC, GSTN, Account Aggregator, litigation, rating and news data is a governed record (licence, coverage, quota, unit cost, refresh policy, approved) whose exact host must also be on the DATA egress allow-list. Calls are metered against the quota and refused past it unless a named person grants more with a reason; an unavailable provider falls back in the governed order; a source that could not be read is NOT STATED. The shipped providers are contract stubs and synthetic wire references, not licensed sources."),
  S("notifications", "Notifications", "Administration", GROUP_CONFIG, "config",
    "Outbound notification outbox rendered from EMAIL_TEMPLATE masters.",
    "Outbound notification outbox: EMAIL_TEMPLATE-rendered, system-sent and idempotent."),
  S("dataprotection", "Data Protection", "Administration", GROUP_CONFIG, "config",
    "Processing purposes, consents, retention rules, legal holds, retention sweeps and data-subject requests (DPDP Act 2023).",
    "Data protection (G3): processing purposes, consent records, retention rules and legal holds are governed masters (maker-checker). A retention sweep is a dry run per service and category until a second person approves it; each service re-checks every row and never touches an audit trail. Data-subject requests are registered with a due date and a named handler; an access request is exported read-only across the services, an erasure is refused with the reason under a retention obligation or a legal hold and executed only on a second person's approval. Identifiers in lists are masked by the governed PII_MASKING_POLICY. Nothing here changes a figure of record."),
  S("audit", "Audit Trail", "Administration", GROUP_CONFIG, "config",
    "The immutable, examiner-ready trail of every act, stamped AI, HUMAN or SYSTEM.",
    "Immutable, examiner-ready trail. Every write carries the verified actor and an actor type of AI, HUMAN or SYSTEM."),
  S("accessreport", "User Access & Activity", "Administration", GROUP_CONFIG, "config",
    "Who holds which roles, last sign-in, sign-in lockouts and acts by person; registered API clients.",
    "User access and activity (Theme R): every principal the role directory, the sign-in users or a service's audit trail knows, with its roles, kind (person / service / AI agent), last sign-in, failed sign-ins and acts per service in the window — a service that cannot be read is Not stated, never zero. Sign-in lockouts are lifted by an access administrator with a reason, never on their own account. Sign-in events record source address and browser, never a password or token. API clients are service principals and can never act as a person. Nothing here changes a figure of record."),
  S("useradmin", "User Administration", "Administration", GROUP_CONFIG, "config",
    "Joiners, movers and leavers: a person's roles, unit, supervisor and sign-in, proposed by one access administrator and approved by another.",
    "User administration (U4): a joiner, mover or leaver is one governed change to a person's role record, reporting line and built-in sign-in, proposed by an access administrator with a reason and approved by a different one, never by the person it is about. A joiner's initial password is shown once to the approver and must be replaced at first sign-in. A leaver is refused while they still hold work (their book, open tasks, reports, pools, API clients, pending approvals), each read from the service that owns it; a source that cannot be read refuses the approval. A leaver's sessions end on approval. At least two access administrators are always kept. Nothing here changes a figure of record."),

  // ---- non-nav routes ----
  S("portal", "Counterparty portal", "Overview", GROUP_OVERVIEW, "none",
    "Token-secured RFI response and document upload for a counterparty.",
    "External counterparty portal: the one-time token is the only credential. It renders without the internal shell or identity.",
    { nav: false }),
  S("notfound", "Screen not found", "Overview", GROUP_OVERVIEW, "none",
    "This link does not name a screen.",
    "The link names a screen that does not exist. Use the navigation or search to find the screen you need.",
    { nav: false }),
];

const BY_KEY: Record<string, ScreenMeta> = Object.fromEntries(SCREENS.map((s) => [s.key, s]));

/**
 * Dev self-check of the stage map against the registry and the workbenches (lint `journey-place` and
 * `workbench-place` enforce the same in CI): every registry key has a journey place and every place names a
 * registry key; every stage tab's place is its own stage; every stage-placed key is a tab of its stage or
 * case-wide; a stage's groups are exactly its workbenches' tabs, in order, plus its embeds, whose home workbench is
 * another one; the landing is one of the stage's tabs; no retired hub is a registry key. A mismatch is a
 * console.error at module load, never a thrown error that blanks the app.
 */
(function selfCheckJourney() {
  if (!(import.meta as any).env?.DEV) return;
  const problems: string[] = [];
  for (const s of SCREENS) if (!journeyOf(s.key)) problems.push(`${s.key} has no JOURNEY place`);
  for (const k of Object.keys(JOURNEY)) if (!BY_KEY[k]) problems.push(`JOURNEY names ${k}, which is not a registry key`);
  for (const s of SCREENS) if (isHubKey(s.key)) problems.push(`${s.key} is a retired stage hub but is a registry key`);
  for (const st of STAGES) {
    if (!st.tabs.some((t) => t.key === st.landing)) problems.push(`stage ${st.key} lands on ${st.landing}, which is not one of its tabs`);
    for (const t of st.tabs) {
      if (!BY_KEY[t.key]) problems.push(`stage ${st.key} tab ${t.key} is not a registry key`);
      else if (JOURNEY[t.key] !== st.key) problems.push(`stage ${st.key} tab ${t.key} has place ${JOURNEY[t.key]}`);
    }
    for (const g of st.groups) {
      const wb = workbenchMeta(g.workbench);
      if (!wb) { problems.push(`stage ${st.key} names workbench ${g.workbench}, which does not exist`); continue; }
      const own = g.tabs.filter((t) => !t.embed).map((t) => t.key).join(",");
      if (own !== wb.tabs.map((t) => t.key).join(",")) problems.push(`stage ${st.key} group ${g.workbench} is not that workbench's tabs in order`);
      for (const t of g.tabs.filter((x) => x.embed)) {
        const home = workbenchOf(t.key);
        if (!home || st.groups.some((x) => x.workbench === home.key)) problems.push(`stage ${st.key} embed ${t.key} has no home workbench outside the stage`);
      }
    }
  }
  for (const k of Object.keys(JOURNEY)) {
    const st = STAGES.find((x) => x.key === JOURNEY[k]);
    if (st && !CASE_WIDE.has(k) && !st.tabs.some((t) => t.key === k)) problems.push(`${k} is placed in ${st.key} but is neither one of its tabs nor case-wide`);
  }
  // eslint-disable-next-line no-console
  if (problems.length) console.error(`[ui-contract] case-stages JOURNEY disagrees with screens.ts: ${problems.join("; ")}`);
})();

/**
 * Dev self-check of the workbenches against the registry (lint `workbench-place` enforces the same in CI): every
 * nav screen but Credit Intel is a tab of exactly one workbench (a stage's embed is never a second home), every tab
 * is a registry key, no workbench is empty. A mismatch is a console.error at module load, never a thrown error that
 * blanks the app.
 */
(function selfCheckWorkbenches() {
  if (!(import.meta as any).env?.DEV) return;
  const problems: string[] = [];
  const homes = new Map<string, string[]>();
  for (const w of WORKBENCHES) {
    if (w.tabs.length === 0) problems.push(`workbench ${w.key} has no tab`);
    for (const t of w.tabs) {
      if (!BY_KEY[t.key]) problems.push(`workbench ${w.key} tab ${t.key} is not a registry key`);
      homes.set(t.key, [...(homes.get(t.key) ?? []), w.key]);
    }
  }
  for (const s of SCREENS) {
    if (!s.nav || OUTSIDE_WORKBENCHES.has(s.key)) continue;
    const n = homes.get(s.key)?.length ?? 0;
    if (n !== 1) problems.push(`${s.key} is a tab of ${n} workbenches`);
  }
  // eslint-disable-next-line no-console
  if (problems.length) console.error(`[ui-contract] workbenches.ts disagrees with screens.ts: ${problems.join("; ")}`);
})();

/** The registry entry for a view key, or undefined when the key is not a screen. */
export function screenMeta(key: string | undefined | null): ScreenMeta | undefined {
  return key ? BY_KEY[key] : undefined;
}

/** True when the key names a routed screen. */
export function isScreen(key: string | undefined | null): boolean {
  return !!screenMeta(key);
}

/**
 * Display groups in order, nav items only. No longer the sidebar (it lists the workbenches by tier,
 * workbenchesByTier); kept for a caller that wants the registry by lifecycle section.
 */
export function navGroups(): { title: string; items: ScreenMeta[] }[] {
  return DISPLAY_GROUPS
    .map((title) => ({ title, items: SCREENS.filter((s) => s.nav && s.group === title) }))
    .filter((g) => g.items.length > 0);
}

/** True when the screen carries the deal in its header (DealContextBar). */
export function isDealScoped(key: string | undefined | null): boolean {
  const c = screenMeta(key)?.context;
  return c === "deal" || c === "record-deal";
}

/** True when the active deal belongs in the URL for this screen (contract §2.7). */
export function writesDealToUrl(key: string | undefined | null): boolean {
  const c = screenMeta(key)?.context;
  return c === "deal" || c === "record-deal" || c === "record";
}

/** True for a screen the Deal Workspace "Modules for this deal" row lists (contract §13.3). */
export function isDealModule(s: ScreenMeta): boolean {
  return s.nav && s.key !== "workspace"
    && (s.context === "deal" || s.context === "record-deal" || !!s.dealModule);
}

/**
 * The modules that work on a deal, grouped by display group in nav order, for the Deal Workspace
 * "Modules for this deal" row (contract §13.3): every deal- and record-deal-scoped nav screen,
 * plus the screens flagged `dealModule` whose own context is not the deal — Limits and Collateral
 * Journey (counterparty) and RAROC Roll-ups (book). The workspace itself is excluded. Open each
 * one with dealModuleRoute(screen, deal) so a counterparty-scoped module gets the deal's
 * counterparty, never the active counterparty of some other deal.
 */
export function dealScreens(): { group: string; items: ScreenMeta[] }[] {
  return DISPLAY_GROUPS
    .map((group) => ({ group, items: SCREENS.filter((s) => s.group === group && isDealModule(s)) }))
    .filter((g) => g.items.length > 0);
}

/**
 * How a "Modules for this deal" entry opens for ONE deal → NavLink props {to, deal, opts?}:
 *  - deal / record-deal screens carry the deal (it is written to the URL);
 *  - a counterparty-scoped module also carries the deal's counterparty as `cp` (Limits shows
 *    that counterparty's tree, Collateral Journey its holdings) — omitted when the deal row has
 *    no counterpartyRef, in which case the page falls back to the deal's own counterparty;
 *  - a book module (RAROC Roll-ups) carries the deal in memory only (book screens leave it out of
 *    the URL, contract §2.7); the page scopes itself to the active deal where it offers a deal scope.
 */
export function dealModuleRoute(s: ScreenMeta, deal: { reference: string; counterpartyRef?: string | null }):
  { to: string; deal: string; opts?: { cp?: string } } {
  if (s.context === "counterparty" && deal.counterpartyRef) return { to: s.key, deal: deal.reference, opts: { cp: deal.counterpartyRef } };
  return { to: s.key, deal: deal.reference };
}

/** The display group of a view (the sidebar's default expansion follows the view's workbench tier instead). */
export function groupOf(key: string | undefined | null): string | undefined {
  return screenMeta(key)?.group;
}


/* ---------------------------------------------------------------- subject types */

const SUBJECT_LABELS: Record<string, string> = {
  APPLICATION: "Deal", DEAL: "Deal", COUNTERPARTY: "Counterparty", OBLIGOR: "Counterparty",
  FACILITY: "Facility", PROPOSED_FACILITY: "Facility", PROPOSEDFACILITY: "Facility",
  COLLATERAL: "Collateral", EXPOSURE: "Exposure", GROUP: "Borrower group",
  LIMIT: "Limit", LIMIT_NODE: "Limit", LIMITNODE: "Limit",
};

/**
 * Canonical display label for a stored subject-type code (contract §11): accepts the stored
 * PascalCase entity name (Application, Counterparty) and the UPPER_SNAKE form (APPLICATION).
 */
export function subjectTypeLabel(code: string | null | undefined): string {
  if (!code) return "";
  const norm = String(code).replace(/([a-z])([A-Z])/g, "$1_$2").toUpperCase();
  const flat = norm.replace(/_/g, "");
  if (SUBJECT_LABELS[norm]) return SUBJECT_LABELS[norm];
  if (SUBJECT_LABELS[flat]) return SUBJECT_LABELS[flat];
  const t = norm.replace(/_/g, " ").toLowerCase();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/* ---------------------------------------------------------------- AI capability controls */

/**
 * Control → AI capability key (critic correction 19; keys from AiCapability.java). Every unit
 * names its key from here. A control whose service enforces no capability (Annexures draft) is
 * listed under the capability it is CLIENT-gated on, with that caveat — the server stays the gate.
 */
export const CAPABILITY_CONTROLS = {
  "docintel.extract": "doc-intel",
  "docintel.language": "doc-intel",
  "docintel.translate": "doc-translation",
  "docintel.qa": "document-qa",
  "collateral.extract": "collateral-intel",
  "risklab.rag": "rag-overlay",
  "risklab.macro": "macro-impact",
  "risklab.autoscoring": "model-scoring",
  "ratingexplain.narrative": "commentary",
  "risknotes.draft": "commentary",
  "pricinglab.optimiser": "pricing-optimiser",
  "pricinglab.exception": "pricing-exception",
  "commentary.draft": "commentary",
  "aicam.narrative": "commentary",
  "cockpit.precedentSynthesis": "commentary",
  "annexures.draft": "commentary", // client-side only — AnnexureService enforces no capability
  "covenants.intel": "covenant-intel",
  "cpt.generate": "cpt",
  "groups.identify": "group-suggest",
  "copilot.ask": "copilot",
  "policylibrary.ask": "policy-answer",
  "decisionmemory.ask": "decision-memory-answer",
  "companyintel.narrative": "company-intel",
  "thirdpartyreports.extract": "report-intel",
  "spreading.finextract": "financial-extraction",
  "projections.montecarlo": "monte-carlo-projection",
  "cad.docVerify": "cad-doc-ai",
  "calibration.import": "model-scoring",
} as const;
export type CapabilityControl = keyof typeof CAPABILITY_CONTROLS;

/* ---------------------------------------------------------------- shared deal predicates */

/** Deal statuses that count as sanctioned (critic correction 15). */
export const SANCTIONED_STATUSES: ReadonlySet<string> = new Set(["APPROVED", "CONDITIONALLY_APPROVED", "DISBURSED"]);
export const SANCTIONED_LABEL = "approved deals";
/** True for a deal CAD, Disbursement and Drawing Power work on. */
export function isSanctionedDeal(d: { status?: string | null } | null | undefined): boolean {
  return !!d && SANCTIONED_STATUSES.has(String(d.status ?? "").toUpperCase());
}

export const SYNDICATED_LABEL = "syndicated deals";
/**
 * True for a SYNDICATION-structured deal. The deal list does not carry the structure type, so
 * pass the set of syndicated references (useSyndicatedDeals() in ui.tsx loads it from
 * /origination/api/syndication/deals), or a deal / structure object that carries structureType.
 */
export function isSyndicatedDeal(
  d: { reference?: string; structureType?: string | null; structure?: { structureType?: string | null } | null } | null | undefined,
  syndicatedRefs?: ReadonlySet<string>,
): boolean {
  if (!d) return false;
  const t = d.structureType ?? d.structure?.structureType;
  if (t) return String(t).toUpperCase() === "SYNDICATION";
  return !!(syndicatedRefs && d.reference && syndicatedRefs.has(d.reference));
}

/* ---------------------------------------------------------------- CodeSelect domains */

/**
 * CODE_VALUE domains seeded by MasterSeeder (critic correction 6). A vocabulary not listed here
 * has no seeded domain: use a typed Select over a local constant with
 * `// ui-contract: allow raw-vocab — no CODE_VALUE domain <X>` and record a backend follow-up.
 * Jurisdiction is never a code domain: it always comes from config.jurisdictions() via Select.
 */
export const CODE_DOMAINS = [
  "ADDRESS_TYPE", "BANKING_ARRANGEMENT", "BUREAU_NAME", "CHANNEL", "COLLATERAL_TYPE", "COUNTRY", "CRS_STATUS",
  "CURRENCY", "CUSTOMER_RISK_CATEGORY", "DECISION_OUTCOME", "DEFAULTER_STATUS", "DOC_KIND",
  "FACILITY_TYPE", "FATCA_STATUS", "GRADE_SCALE", "HOLDER_CATEGORY", "INDUSTRY_CODE_TYPE",
  "LEGAL_FORM", "LIABILITY_TYPE", "LISTING_STATUS", "MSME_CATEGORY", "OVERRIDE_REASON",
  "OVERRIDE_ROLE", "OWNERSHIP_TYPE", "PARTICIPANT_ROLE", "PERSON_TYPE", "PRIORITY_SECTOR_CATEGORY",
  "PRODUCT", "PURPOSE", "RATING_AGENCY", "RATING_OUTLOOK", "RELATIONSHIP_TYPE", "SECTOR",
  "SECTOR_OUTLOOK", "SEGMENT", "SORT_DIRECTION", "STRUCTURE_TYPE", "TRANSLATION_LANGUAGE",
] as const;
export type CodeDomain = (typeof CODE_DOMAINS)[number];
