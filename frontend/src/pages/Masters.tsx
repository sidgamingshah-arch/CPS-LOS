import { useMemo, useState } from "react";
import { config, governance, masters } from "../api";
import { loadNomenclature } from "../nomenclature";
import { loadBranding } from "../branding";
import { loadI18n } from "../i18n";
import { invalidateFieldPolicy } from "../field-policy";
import { routeForMaster, useApp } from "../app-context";
import { screenMeta } from "../screens";
import {
  AsyncState, Button, Card, DataTable, EntityPicker, Field, GateButton, NavLink, Notice, PageHeader, Panel,
  PendingApprovals, Select, StatusChip, Tabs, plainText, useAction, useAsync, useFocus,
} from "../ui";
import {
  BulkUpload, JsonDiff, masterDecision, PayloadEditor, PayloadView, RationaleBox, schemaFor, shapeOf,
} from "../config-forms";
import { CP_MASTER, CpMasterEditor, CpPendingQueue, CpScreensPreview } from "./CpMasterEditor";
import LanguageDefaultSwitchPanel from "./language-default-switch";

/**
 * Generic master-data admin (PRD Master-Data engine + maker-checker SoD).
 * Pick a master type → its active records, a guided or raw editor, bulk upload, and — independent of
 * the selector — the ALL-TYPES pending queue a checker works from. Server-side enforces checker ≠
 * maker; the client pre-checks it so the reason is visible before anyone clicks.
 *
 * Schema-aware editing: common master types render a guided form (config-forms.tsx) with inline
 * validation, clone-from-active, a before/after diff and a mandatory change rationale on edits; every
 * other type opens in a form inferred from its active records (contract §8A — never raw JSON by
 * default). The Advanced · raw JSON tab stays available. CP_MASTER has its own structured editor with
 * the validator's live analysis and the checker's finding view (CpMasterEditor.tsx).
 */
/** `note`: a standing, honest statement about how far the type is applied, shown with its records. */
type MasterType = { key: string; label: string; family: string; linkOnly?: boolean; note?: string };

const FAMILY_ORDER = [
  "Initiation, KYC & Screening",
  "Facilities, Collateral & Covenants",
  "Documents, CAD & CAM",
  "Rating & Scoring models",
  "Pricing & Funding",
  "Monitoring & EWS",
  "Workflow & RBAC",
  "Notifications",
  "AI & Reporting",
  "Reference / Generic",
];

// Every type the config-service seeds (verified against the live engine), grouped by family.
const TYPES: MasterType[] = [
  { key: "DEDUP_RULES", label: "Dedup rules", family: "Initiation, KYC & Screening" },
  { key: "NEGATIVE_LIST", label: "Negative list", family: "Initiation, KYC & Screening" },
  { key: "RISK_FLAG", label: "Risk flags (screening)", family: "Initiation, KYC & Screening" },
  { key: "VALIDATION_PARAMETER", label: "Identifier validation rules", family: "Initiation, KYC & Screening" },
  { key: "INDIVIDUAL_IDENTITY_POLICY", label: "Individuals: identity documents and ID&V", family: "Initiation, KYC & Screening" },
  { key: "RELEND_POLICY", label: "Relending to a closed counterparty", family: "Initiation, KYC & Screening" },
  { key: "CHANNEL_INTAKE_POLICY", label: "Channel intake policy", family: "Initiation, KYC & Screening" },
  { key: "SEGMENT_RECLASS_POLICY", label: "Segment reclassification policy", family: "Initiation, KYC & Screening" },
  { key: "BORROWER_PROFILE_POLICY", label: "Borrower profile policy", family: "Initiation, KYC & Screening" },

  { key: "FACILITY_MASTER", label: "Facility master", family: "Facilities, Collateral & Covenants" },
  { key: "FACILITY_TYPE_REGISTRY", label: "Facility-type registry (canonical types)", family: "Facilities, Collateral & Covenants" },
  { key: "COLLATERAL_MASTER", label: "Collateral master", family: "Facilities, Collateral & Covenants" },
  { key: "COVENANT_LIBRARY", label: "Covenant library", family: "Facilities, Collateral & Covenants" },
  { key: "CHARGE_AGENCY", label: "Charge agencies", family: "Facilities, Collateral & Covenants" },
  { key: "VALUATION_AGENCY", label: "Valuation agencies", family: "Facilities, Collateral & Covenants" },
  { key: "SERVICING_POLICY", label: "Servicing policy", family: "Facilities, Collateral & Covenants" },
  { key: "GUARANTEE_SCHEME", label: "Guarantee schemes", family: "Facilities, Collateral & Covenants" },

  { key: CP_MASTER, label: "CP templates (pre-disbursement conditions)", family: "Documents, CAD & CAM" },
  { key: "CHECKLIST_MASTER", label: "Documentation checklist", family: "Documents, CAD & CAM" },
  { key: "FILING_ENDPOINT", label: "Charge filing endpoints", family: "Documents, CAD & CAM",
    note: "One global record per code (a record for a jurisdiction is refused): the registry kind (security-interest or companies registry), the jurisdictions and filing kinds it carries, the endpoint and its exact host, enabled, SYNC answers only, the timeout, attempts and backoff. Nothing is sent unless the record is approved and enabled AND its host is on the FILING egress channel; none ships, so filing is off." },
  { key: "CHARGE_FILING_RULE", label: "Charge filing deadlines", family: "Documents, CAD & CAM",
    note: "One global record per key (a record for a jurisdiction is refused): the registry kind, jurisdictions, filing kind, the days from the charge's creation date, the chargor legal forms and (optionally) collateral types it covers, and its source. Exactly one matching rule states a filing's due date; none or two leave it not stated. None ships." },
  { key: "DOC_TEMPLATE_MASTER", label: "Doc templates", family: "Documents, CAD & CAM" },
  { key: "TNC_MASTER", label: "T&C master", family: "Documents, CAD & CAM" },
  { key: "DOC_CLAUSE_TEXT", label: "Document clause text", family: "Documents, CAD & CAM" },
  { key: "DOCUMENT_LANGUAGE", label: "Document languages", family: "Documents, CAD & CAM" },
  { key: "PROPOSAL_FORMAT", label: "Proposal formats (CAM)", family: "Documents, CAD & CAM" },
  { key: "ANNEXURE_TYPE", label: "CAM annexure types", family: "Documents, CAD & CAM" },
  { key: "NOTING_TYPE", label: "Noting types", family: "Documents, CAD & CAM" },
  { key: "ESIGN_POLICY", label: "E-sign policy", family: "Documents, CAD & CAM",
    note: "One global record, key DEFAULT. Shipped OFF (enabled false, illustrative). Enabling e-sign waits for the bank's legal review. A provider is called only when its ESIGN_PROVIDER record is approved AND its exact host is on the ESIGN egress channel (HELIX_ESIGN_EGRESS_ALLOWED_HOSTS, or an LLM_EGRESS_ALLOWLIST record naming ESIGN). e-stamp is not built: stamp.enabled true is refused." },
  { key: "ESIGN_PROVIDER", label: "E-sign providers", family: "Documents, CAD & CAM",
    note: "None ships. One global record per provider code. A provider is called only when its record is approved, with a licence reference and an unexpired licence, AND its exact host is on the ESIGN egress channel; either alone sends nothing. Enabling e-sign waits for the bank's legal review. A credential is never a field here." },
  { key: "OCR_LANGUAGES", label: "OCR languages (tesseract)", family: "Documents, CAD & CAM",
    note: "One global record, key DEFAULT (a record for a jurisdiction is refused): languages, one to five ISO 639-1 codes from the closed list en, hi, mr, ne, bn, pa, gu, or, ta, te, kn, ml, ar, ur, fr, passed to tesseract in that order (en hi becomes eng+hin). Applied only when the OCR provider is tesseract. A record that is not valid is refused; active: false (as shipped) leaves tesseract on its own default language. While the list cannot be read, an image or PDF upload is refused and nothing is stored. Each listed language needs its traineddata on the OCR host." },

  { key: "MODEL_DEFINITION", label: "Scoring models (definitions)", family: "Rating & Scoring models" },
  { key: "AUTOSCORING_MAP", label: "Auto-scoring answer map (parameters ↔ module)", family: "Rating & Scoring models" },
  { key: "FINANCIAL_TEMPLATE", label: "Financial templates (charts of accounts)", family: "Rating & Scoring models" },
  { key: "PROJECTION_TEMPLATE", label: "Projection templates (proforma)", family: "Rating & Scoring models" },
  { key: "PROJECTION_SCENARIO_SET", label: "Projection scenario sets", family: "Rating & Scoring models" },
  { key: "PROJECTION_VALIDATION_POLICY", label: "Projection validation policy (renewals)", family: "Rating & Scoring models" },
  { key: "SCORING_APPROVAL_POLICY", label: "Scoring approval policy", family: "Rating & Scoring models" },
  { key: "RATING_VALIDITY_POLICY", label: "Rating validity & review policy", family: "Rating & Scoring models" },
  { key: "RATING_MODIFIER_POLICY", label: "Rating modifier policy", family: "Rating & Scoring models" },
  { key: "RATING_REFERENCE_TYPE", label: "Rating reference types", family: "Rating & Scoring models" },
  { key: "EXTERNAL_RATING_AGENCY", label: "External rating agencies", family: "Rating & Scoring models" },
  { key: "EXTERNAL_RATING_EQUIVALENCE", label: "External rating equivalence (agency → internal)", family: "Rating & Scoring models" },
  { key: "EXTERNAL_RATING_POLICY", label: "External rating selection policy", family: "Rating & Scoring models" },
  { key: "ESG_BAND", label: "ESG bands (model-driven options)", family: "Rating & Scoring models" },
  { key: "INDUSTRY_BENCHMARK", label: "Industry benchmarks", family: "Rating & Scoring models" },
  { key: "INDUSTRY_OUTLOOK", label: "Industry outlook notes", family: "Rating & Scoring models",
    note: "Sector notes a bank authors, each with its source, source date, outlook and review date, quoted verbatim by company and industry intelligence. None ships: with none in force the industry view says so." },

  { key: "BENCHMARK", label: "Floating-rate benchmarks", family: "Pricing & Funding" },
  { key: "PEER_PRICING", label: "Peer / benchmark pricing", family: "Pricing & Funding" },
  { key: "FTP_CURVE", label: "FTP curves", family: "Pricing & Funding" },
  { key: "FX_RATE", label: "FX rates", family: "Pricing & Funding" },
  { key: "SYNDICATION_FEE_MASTER", label: "Syndication fees", family: "Pricing & Funding" },
  { key: "CHARGE_SCHEDULE", label: "Charges schedule (per facility)", family: "Pricing & Funding" },
  { key: "TAX_RATE", label: "Tax rates (on charges)", family: "Pricing & Funding" },
  { key: "RAROC_BENCHMARK", label: "RAROC · benchmarks", family: "Pricing & Funding" },
  { key: "RAROC_FTP", label: "RAROC · FTP", family: "Pricing & Funding" },
  { key: "RAROC_CCF", label: "RAROC · CCF", family: "Pricing & Funding" },
  { key: "RAROC_LIQUIDITY_PREMIUM", label: "RAROC · liquidity premium", family: "Pricing & Funding" },
  { key: "RAROC_OPERATING_COST", label: "RAROC · operating cost", family: "Pricing & Funding" },
  { key: "RAROC_PD_TERM_STRUCTURE", label: "RAROC · PD term structure", family: "Pricing & Funding" },

  { key: "EWS_TRIGGER", label: "EWS triggers", family: "Monitoring & EWS",
    note: "A trigger keyed EXTERNAL_… names an externalDomain (NEWS or LITIGATION), a measure and amber / red bands, and raises an early-warning signal from the hub's landed record; the two shipped ones are off. Severity is the band's, never a score." },
  { key: "INACTIVITY_THRESHOLD", label: "Inactivity threshold", family: "Monitoring & EWS" },
  { key: "DRAFT_CLEANUP", label: "Draft cleanup policy", family: "Monitoring & EWS" },
  { key: "MONITORING_ARTIFACT_TYPE", label: "Monitoring artifact types", family: "Monitoring & EWS" },
  { key: "SRM_CHECKLIST", label: "SRM review checklist", family: "Monitoring & EWS" },

  { key: "ACTOR_ROLE", label: "Actor roles", family: "Workflow & RBAC" },
  { key: "ACTION_ROLE", label: "Action → role catalogue", family: "Workflow & RBAC" },
  { key: "ASSIGNMENT_POOL", label: "Assignment pools (work queues)", family: "Workflow & RBAC" },
  { key: "ROLE_WORKSPACE", label: "Role → workspace scope", family: "Workflow & RBAC" },
  { key: "COMMITTEE_MEETING_POLICY", label: "Committee meeting policy", family: "Workflow & RBAC",
    note: "One global record, key DEFAULT (a record for a jurisdiction is refused): the agenda cap a meeting pins when it opens, and the switch for the advisory minutes narrative (off as shipped). The quorum of each item stays the delegated-authority route's." },
  // P0-2b: no write path calls FieldAccessService.enforce and no screen reads fieldAccess.get, so this
  // master is configuration only — said here, where it is configured, not on every user's landing.
  { key: "FIELD_ACCESS", label: "Field access by role", family: "Workflow & RBAC",
    note: "Configuration only. Field-level visibility per role (read / write / hidden) is recorded here; the screens do not apply it yet, and server enforcement is not yet wired." },
  { key: "USER_HIERARCHY", label: "User hierarchy", family: "Workflow & RBAC" },
  // Org hierarchy I (U1): the ordered org levels (labels renamed through NOMENCLATURE) and the org units. A deal's branch
  // and a counterparty's home branch name a BRANCH-level unit; nothing routes, pools, lists or scopes on them yet.
  { key: "ORG_STRUCTURE", label: "Org structure (levels)", family: "Workflow & RBAC",
    note: "One record, DEFAULT: the ordered levels from head office down, BRANCH among them. A level in use keeps its position." },
  { key: "ORG_UNIT", label: "Org units", family: "Workflow & RBAC",
    note: "One record per unit: one head office, every other unit under an active parent one level up. Recorded on deals and counterparties only; nothing routes on it yet." },
  { key: "GOVERNANCE_POSTURE", label: "RBAC governance posture", family: "Workflow & RBAC" },

  { key: "EMAIL_TEMPLATE", label: "Email templates", family: "Notifications" },
  { key: "NOTIFICATION_ROUTE", label: "Notification routes", family: "Notifications" },
  { key: "APPLICANT_CHANNEL_PREFERENCE", label: "Applicant channel preference", family: "Notifications" },
  { key: "SLA_NOTICE_POLICY", label: "SLA notice policy", family: "Notifications" },
  // U1e: types a seeder writes that had no catalogue entry (scripts/check_masters_catalogue.py keeps this list whole).
  { key: "DECLINE_REASON", label: "Decline reason codes", family: "Workflow & RBAC",
    note: "Optional codes a decider may give with a DECLINE; customerText is the wording an applicant is told." },
  { key: "RETURN_REASON", label: "Send-back reason codes", family: "Workflow & RBAC",
    note: "Optional codes given when a case is sent back to an earlier stage." },
  { key: "AMENDMENT_REASON", label: "Amendment reason codes", family: "Workflow & RBAC",
    note: "Optional codes given when a facility amendment is proposed." },
  { key: "ELIGIBILITY_POLICY", label: "Eligibility policies", family: "Initiation, KYC & Screening",
    note: "Deterministic eligibility rules per scheme; a policy that applies must be met before the deal can be routed." },
  { key: "RATING_SYSTEM_OF_RECORD", label: "Rating system of record", family: "Rating & Scoring models",
    note: "Per jurisdiction: whether Helix's own rating or the bank's rating system is the rating of record." },
  { key: "INTERNAL_RATING_SYSTEM", label: "Bank rating system connection", family: "Rating & Scoring models",
    note: "The bank's own rating system: its endpoint and how its grades map to the master scale." },
  { key: "INTERNAL_RATING_FIELD_MAP", label: "Bank rating system field map", family: "Rating & Scoring models",
    note: "Which deal fields are sent to the bank's rating system, and which of them are mandatory." },
  { key: "ACCOUNT_CONDUCT_METRIC", label: "Account conduct metrics", family: "Monitoring & EWS",
    note: "The account-conduct figures core banking may deliver; a figure under any other code is refused." },
  { key: "AICAM_MEMO_POLICY", label: "AI CAM memo policy", family: "Documents, CAD & CAM",
    note: "Whether a memo may be drafted while required documents are missing (off as shipped)." },
  { key: "AICAM_SECTION_MAP", label: "AI CAM section map (override)", family: "Documents, CAD & CAM",
    note: "Authored by the bank only; none ships. With no record the module's own section map applies." },
  { key: "EVAL_ACCEPTANCE", label: "AI evaluation thresholds", family: "AI & Reporting",
    note: "One record per evaluation metric; the evaluation harness reads its pass marks from here. Shipped values are illustrative." },
  { key: "HYBRID_RETRIEVAL", label: "Hybrid retrieval", family: "AI & Reporting",
    note: "Whether cited answers also rank passages with a local embedding, and how the two rankings are fused. Off as shipped." },
  { key: "REPORT_INTEL_POLICY", label: "Third-party report thresholds", family: "Documents, CAD & CAM",
    note: "Tolerances used when findings from valuation, legal and other third-party reports are compared." },
  { key: "DOCUMENT_VALIDITY_RULE", label: "Document validity rules", family: "Documents, CAD & CAM",
    note: "How long each document type stays valid after its date." },
  { key: "TRANSLATION_GLOSSARY", label: "Translation glossary", family: "Documents, CAD & CAM",
    note: "One record per language pair: renderings a machine translation must use." },
  { key: "EXTERNAL_DATA_DOMAIN", label: "External data domains", family: "Initiation, KYC & Screening",
    note: "Each kind of external data the hub can fetch, and how its answer lands." },
  { key: "EXTERNAL_DATA_PROVIDER", label: "External data providers", family: "Initiation, KYC & Screening",
    note: "A provider is called only when its record is approved and its host is on the data egress allow-list." },
  { key: "EXTERNAL_DATA_ROUTING", label: "External data routing", family: "Initiation, KYC & Screening",
    note: "The order in which providers are tried for each domain." },
  { key: "AA_CONSENT_POLICY", label: "Account Aggregator consent policy", family: "Initiation, KYC & Screening",
    note: "The purposes, FI types, fetch frequency and validity an Account Aggregator consent may state; off as shipped." },
  { key: "OPPORTUNITY_SCORING", label: "Opportunity scoring", family: "Pricing & Funding",
    note: "Weights behind the relationship manager's next-best-action list." },
  { key: "LOGIN_POLICY", label: "Sign-in policy", family: "Workflow & RBAC",
    note: "Lockout, throttle, session length and step-up for sign-in; an access-administrator control." },
  { key: "PROCESSING_PURPOSE", label: "Personal data processing purposes", family: "Workflow & RBAC",
    note: "Also shown on the Data Protection screen." },
  { key: "RETENTION_RULE", label: "Personal data retention rules", family: "Workflow & RBAC",
    note: "Also shown on the Data Protection screen. A rule never acts inside its own retention obligation." },
  { key: "PII_MASKING_POLICY", label: "Personal data masking", family: "Workflow & RBAC",
    note: "Which fields are masked on screen, and which roles see them unmasked." },

  { key: "AI_GOVERNANCE", label: "AI capability switches", family: "AI & Reporting" },
  // LLM_CONFIG carries the provider's encrypted credentials: it is listed so an administrator can
  // find where it lives, but its payload is never rendered or edited here.
  { key: "LLM_CONFIG", label: "LLM provider configuration", family: "AI & Reporting", linkOnly: true },
  { key: "REPORT_DEFINITION", label: "Saved report definitions", family: "AI & Reporting" },
  { key: "DASHBOARD_DEFINITION", label: "Shared dashboards", family: "AI & Reporting", note: "A shared dashboard: title, optional description and 1 to 12 widgets (KPI, TABLE or BAR) over the governed report datasets, each with its dataset, dimensions, measures, filters, sort, limit and grid position. Every widget is run as its reader, inside the reader's own scope; a money measure is bound to one currency. A different person approves it; none ships. Author one in Dashboard Designer." },
  { key: "NARRATIVE_METRIC_TERMS", label: "Narrative metric terms (figure attribution)", family: "AI & Reporting",
    note: "One record, key DEFAULT: metrics {<figures-package key>: {terms: [words a narrative uses for it], rounding: decimal places}} and window (5–200 characters). A figure printed beside a term in an AI-drafted memo narrative must be that metric's value at its rounding, or the section is held for a person. Each term names one metric. It decides nothing and moves no figure." },

  { key: "CODE_VALUE", label: "Code values (dropdown domains)", family: "Reference / Generic" },
  { key: "FIELD_POLICY", label: "Field rules (labels, help, show / hide, required)", family: "Reference / Generic",
    note: "One record per form (record key = the form): ORIGINATION_APPLICATION (new deal), COUNTERPARTY_ONBOARDING, FACILITY, COLLATERAL, DRAWDOWN_REQUEST. Each field (its request key) may set label, help, hidden, required, visibleWhen and requiredWhen (ops PRESENT, BLANK, EQ, NE, IN). The server enforces required on submit; the screen applies all of it. To rename a term everywhere, use Nomenclature instead." },
  { key: "NOMENCLATURE", label: "Nomenclature (the bank's names for terms)", family: "Reference / Generic",
    note: "Rename a term once and every screen follows: payload {term, label} — e.g. term \"Facility amount\", label \"Limit amount\" — with optional termPlural / labelPlural (\"Counterparties\" → \"Customers\"). Applied to form fields and hints, table headers, figures, key / value labels, page titles, tabs, the navigation and the server's field-rule messages, as a whole phrase in the matching case. active: false retires a rename. Buttons and running prose keep their wording." },
  { key: "BRANDING", label: "Branding (product name, logo, palette)", family: "Reference / Generic",
    note: "One record, key DEFAULT: productName (1–40), tagline (optional), palette {token: #rrggbb} over the Studio tokens page, canvas, ink, body, ocean-8, ocean-7, accent-ink, accent-quiet, brand-deep, brand-deep-line, hero-ink (every text pair must meet WCAG AA 4.5 : 1; the AI / human / deterministic lane colours are not brandable), and logo {dataUri, alt}: a stored PNG or JPEG data URI up to 8 KB and 16–256 px — never a link. Applied to the colours, the brand mark, the sign-in page and the browser title once approved by a second person; with no active record the shipped look stays. active: false retires it." },
  { key: "JURISDICTION_AVAILABILITY", label: "Jurisdiction availability (offered at onboarding)", family: "Reference / Generic",
    note: "One global record per jurisdiction profile, key the profile code (BH-CBB): payload exactly {onboarding: true | false}. A profile whose record says false is not offered on the onboarding screens; a profile with no record is offered. It blocks nothing at the API. Shipped: AE-CBUAE and BH-CBB false. No jurisdiction override (a jurisdiction is refused)." },
  { key: "LANGUAGE", label: "Languages (screen language and direction)", family: "Reference / Generic",
    note: "One record per language, key its ISO 639-1 code (en, ar): label, nativeLabel, direction ltr | rtl, script, default, active. Exactly one active language is the default and it cannot be retired. An rtl language lays every screen out right to left. Not the machine-translation target list (Translation languages)." },
  { key: "UI_TRANSLATION", label: "Screen translations", family: "Reference / Generic",
    note: "One record per language and namespace, key <language>:<namespace> (ar:shell): entries {\"English text\": \"translation\"}, matched as a whole text after Nomenclature. A text with no translation shows in English. illustrative: true until the bank's translators have reviewed it." },
  { key: "VENDOR_MASTER", label: "Vendors", family: "Reference / Generic" },
];
const TYPE_BY_KEY: Record<string, MasterType> = Object.fromEntries(TYPES.map((t) => [t.key, t]));

/** Screens that own a master type (routeForMaster), plus the two the router does not know. */
function managedOn(type: string): { view: string; label: string; verb: string; opts?: any } | null {
  if (type === "LLM_CONFIG") return { view: "llmconfig", label: screenMeta("llmconfig")?.label ?? "LLM Configuration", verb: "Managed on" };
  if (type === "EMAIL_TEMPLATE") return { view: "notifications", label: screenMeta("notifications")?.label ?? "Notifications", verb: "Preview the rendered output on" };
  const r = routeForMaster(type);
  if (r.view === "masters") return null;
  return { view: r.view, label: screenMeta(r.view)?.label ?? r.view, verb: "Managed on", opts: r.opts };
}

/** Never put a credential on screen — or in an export — even encrypted (LLM_CONFIG apiKey /
 *  trustStorePassword …). Every read of a master payload (records list, CSV, diffs) goes through it. */
const SECRET_KEY = /(api[-_]?key|password|secret|token|credential)/i;
export function redactSecrets(v: any): any {
  if (Array.isArray(v)) return v.map(redactSecrets);
  if (v && typeof v === "object") {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, SECRET_KEY.test(k) && x ? "•••• (not shown)" : redactSecrets(x)]));
  }
  return v;
}

/** Build & download a CSV template for a master type: one column per payload field — the schema's,
 *  else the fields the active records carry (the bulk upload maps every other column to a payload key). */
function downloadTemplate(type: string, fieldKeys: string[]) {
  const schema = schemaFor(type);
  const headers = ["recordKey", "jurisdiction", ...(schema ? schema.fields.map((f) => f.name) : fieldKeys)];
  const blob = new Blob([headers.join(",") + "\n"], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${type}-template.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

/** Diff a pending record against the active one it would supersede (same key + jurisdiction). */
function PendingDiff({ rec }: { rec: any }) {
  const active = useAsync<any[]>(() => masters.list(rec.masterType), [rec.masterType]);
  const owner = managedOn(rec.masterType);
  return (
    <div className="stack">
      {owner && (
        <div className="small">
          {owner.verb} <NavLink to={owner.view} opts={owner.opts}>{owner.label} →</NavLink>
        </div>
      )}
      <AsyncState q={active} what={`the active ${rec.masterType} records`}>
        {(rows) => {
          const match = rows.find((r) => r.recordKey === rec.recordKey && (r.jurisdiction || "") === (rec.jurisdiction || ""));
          return (
            <>
              <div className="small muted">
                {match ? `Supersedes active v${match.version} (approved by ${match.checker ?? "—"})` : "New record — nothing active under this key and scope"}
              </div>
              <JsonDiff before={match ? redactSecrets(match.payload) : null} after={redactSecrets(rec.payload)} />
            </>
          );
        }}
      </AsyncState>
    </div>
  );
}

export default function Masters() {
  const ctx = useApp();
  const { actor } = ctx;
  const [type, setType] = useState(TYPES[0].key);
  const [tab, setTab] = useState<"records" | "pending">("records");
  const [proposing, setProposing] = useState(false);
  const [bulking, setBulking] = useState(false);
  const [cloneSeed, setCloneSeed] = useState<any>(null);
  const [focusNote, setFocusNote] = useState<string | null>(null);
  const [focusRecord, setFocusRecord] = useState<string | null>(null);

  const meta: MasterType = TYPE_BY_KEY[type] ?? { key: type, label: "Unlisted master type", family: "Reference / Generic" };
  const owner = managedOn(type);
  const active = useAsync<any[]>(() => (meta.linkOnly ? Promise.resolve([]) : masters.list(type)), [type]);
  const pending = useAsync<any[]>(() => masters.pending(), []);
  const pendingRows = pending.data || [];
  const pendingForType = pendingRows.filter((p) => p.masterType === type);
  const cpPending = pendingRows.filter((p) => p.masterType === CP_MASTER);
  const otherPending = pendingRows.filter((p) => p.masterType !== CP_MASTER);
  const activeRecords = active.data || [];
  const hasSchema = !!schemaFor(type);
  const fieldKeys = useMemo(() => {
    const sh = shapeOf(activeRecords.map((r) => r.payload));
    return sh && typeof sh === "object" && !Array.isArray(sh) ? Object.keys(sh) : [];
  }, [activeRecords]);

  const pickType = (t: string) => { setType(t); setCloneSeed(null); setProposing(false); setBulking(false); };

  // focus type:<MASTER_TYPE> selects the type; record:<id> opens the all-types queue on that record.
  useFocus("type", (t) => {
    const k = t.toUpperCase();
    pickType(k);
    setTab("records");
    setFocusNote(TYPE_BY_KEY[k] ? null : `${k} is not in this catalogue — showing its records as an unlisted type`);
  });
  useFocus("record", (id) => { setTab("pending"); setFocusRecord(id); });
  const focused = focusRecord ? pendingRows.find((p) => String(p.id) === focusRecord) : null;

  const reload = () => { active.reload(); pending.reload(); };
  const afterDecision = (rec: any) => {
    reload();
    // An approved AI_GOVERNANCE switch is enforced by every service's cached client: drop the caches
    // and re-read the switches so the shell's AI lanes and controls follow at once.
    if (rec.masterType === "AI_GOVERNANCE") {
      governance.invalidateCaches().finally(() => { void ctx.refreshAi(); });
    }
    // A rename or a field rule takes effect on this screen at once (other open screens re-read on focus).
    if (rec.masterType === "NOMENCLATURE") void loadNomenclature(true);
    if (rec.masterType === "BRANDING") void loadBranding(true);
    if (rec.masterType === "LANGUAGE" || rec.masterType === "UI_TRANSLATION") void loadI18n(true);
    if (rec.masterType === "FIELD_POLICY") invalidateFieldPolicy();
  };

  const typeItems = useMemo(() => TYPES.map((t) => ({ id: t.key, label: t.label, sublabel: t.key, meta: t.family }))
    .sort((a, b) => FAMILY_ORDER.indexOf(a.meta) - FAMILY_ORDER.indexOf(b.meta)), []);

  const editBlocked = meta.linkOnly ? `${type} is managed on ${owner?.label}` : null;

  return (
    <div className="grid">
      <PageHeader lanes={["human"]} laneLabels={{ human: "MAKER-CHECKER" }}
        status={pending.data
          ? <StatusChip status={pendingRows.length ? "PENDING" : "NONE"} label={`${pendingRows.length} PENDING`} />
          : null}
        context={
          <div className="form-grid">
            <div>
              <EntityPicker items={typeItems} value={type} onChange={pickType} label="Master type" ariaLabel="Master type" placeholder="Choose a master type" />
              <div className="muted small mt-4">
                <span className="ref">{type}</span> · {meta.family} · {meta.linkOnly ? "managed on its own screen" : hasSchema ? "guided form available" : "form inferred from its records"}
              </div>
            </div>
          </div>
        }
        actions={<>
          <GateButton allowed={!editBlocked} reason={editBlocked}
            onClick={() => { setCloneSeed(null); setBulking(false); setProposing(true); setTab("records"); }}>+ New record</GateButton>
          <GateButton kind="ghost" allowed={!editBlocked && type !== CP_MASTER}
            reason={editBlocked ?? (type === CP_MASTER ? "CP templates are authored in the structured editor" : null)}
            onClick={() => { setProposing(false); setBulking((o) => !o); setTab("records"); }}>{bulking ? "Close bulk upload" : "Bulk upload"}</GateButton>
          <Button kind="subtle" disabled={!!meta.linkOnly} onClick={() => downloadTemplate(type, fieldKeys)}
            title={hasSchema ? "Download a schema-derived CSV template" : "Download a CSV template with one column per field the active records carry"}>Download template</Button>
        </>} />

      {focusNote && <Notice kind="warn">{focusNote}</Notice>}
      {type === "LANGUAGE" && <LanguageDefaultSwitchPanel />}

      <Tabs active={tab} onChange={(k) => setTab(k as "records" | "pending")}
        tabs={[
          { key: "records", label: `${type} records` },
          { key: "pending", label: `All pending${pending.data ? ` · ${pendingRows.length}` : ""}` },
        ]} />

      {tab === "records" && (
        <>
          {meta.note && <Notice kind="info" title={meta.label}>{meta.note}</Notice>}
          {owner && (
            <Notice kind="info" title={`${owner.verb} ${owner.label}`}>
              {meta.linkOnly
                ? <>This master carries the provider&apos;s encrypted credentials, so it is never shown or edited here. </>
                : <>The dedicated screen is the guided editor for {type}; changes made here go through the same maker-checker. </>}
              <NavLink to={owner.view} opts={owner.opts}>Open {owner.label} →</NavLink>
            </Notice>
          )}

          {bulking && !editBlocked && (
            <Card title={`Bulk upload · ${type}`}
              sub="Each row is submitted through the same maker-checker path and lands as PENDING APPROVAL for a checker. A recordKey is required per row.">
              <BulkUpload type={type} actor={actor} notify={ctx.notify} onDone={reload} />
            </Card>
          )}

          {proposing && !editBlocked && (type === CP_MASTER
            ? <CpMasterEditor key={`cp:${cloneSeed?.id ?? "new"}`} activeRecords={activeRecords} cloneFrom={cloneSeed}
                onCancel={() => { setProposing(false); setCloneSeed(null); }}
                onDone={() => { setProposing(false); setCloneSeed(null); reload(); }} />
            : <ProposeRecord key={`${type}:${cloneSeed?.id ?? "new"}`} type={type} activeRecords={activeRecords} clone={cloneSeed}
                onCancel={() => { setProposing(false); setCloneSeed(null); }}
                onDone={() => { setProposing(false); setCloneSeed(null); reload(); }} />)}

          {!meta.linkOnly && (
            <Card title={`Active records · ${type}`} sub={meta.label}
              right={pendingForType.length > 0
                ? <Button kind="ghost" size="sm" onClick={() => setTab("pending")}>{pendingForType.length} pending — review</Button>
                : undefined}>
              <AsyncState q={active} what={`${type} records`} isEmpty={(d) => d.length === 0}
                empty={{ title: `No active ${type} records`, sub: "Submit one with + New record; it becomes active once a different person approves it." }}>
                {(rows) => (
                  <DataTable<any> id={`masters-${type}`} rows={rows} rowKey={(r) => String(r.id)} initialPageSize={10}
                    // The row's controls sit in the first columns so a phone keeps them in view while
                    // the governance columns (maker, checker) scroll.
                    columns={[
                      { key: "recordKey", header: "Key",
                        render: (r) => (
                          <div className="stack gap-6">
                            <span className="ref">{r.recordKey}</span>
                            <span><Button kind="ghost" size="sm" onClick={() => { setCloneSeed(r); setBulking(false); setProposing(true); }}>Clone / edit</Button></span>
                          </div>
                        ) },
                      { key: "version", header: "Ver", align: "right", render: (r) => `v${r.version}` },
                      // The filter / CSV basis is the same REDACTED payload the cell shows, flattened for a
                      // human (never JSON, never an unredacted credential).
                      { key: "payload", header: "Payload", sortable: false, value: (r) => plainText(redactSecrets(r.payload ?? {}), { full: true }),
                        render: (r) => <PayloadView payload={redactSecrets(r.payload)} /> },
                      { key: "jurisdiction", header: "Jurisdiction", sortable: false, render: (r) => r.jurisdiction ? <span className="ref">{r.jurisdiction}</span> : <span className="muted">default</span> },
                      { key: "maker", header: "Maker", sortable: false, render: (r) => <span className="ref">{r.maker || "—"}</span> },
                      { key: "checker", header: "Checker", sortable: false, render: (r) => <span className="ref">{r.checker || "—"}</span> },
                    ]} />
                )}
              </AsyncState>
            </Card>
          )}

          {type === CP_MASTER && <CpScreensPreview facilityTypes={Array.from(new Set(activeRecords.map((r) => String(r.recordKey)))).sort()} />}
        </>
      )}

      {tab === "pending" && (
        <>
          {focusRecord && !pending.loading && (focused
            ? <Notice kind="info" title={`Pending record #${focused.id}`}>{focused.masterType} · <span className="ref">{focused.recordKey}</span> v{focused.version}, submitted by <span className="ref">{focused.maker}</span>.</Notice>
            : <Notice kind="warn">Record {focusRecord} not found in the pending queue — it may already have been decided.</Notice>)}
          <Card title="Pending approvals · every master type" sub="Independent of the type selector. Open the changes, then approve with an optional note or reject with a reason.">
            <PendingApprovals<any>
              items={focused && focused.masterType !== CP_MASTER ? [focused, ...otherPending.filter((p) => p.id !== focused.id)] : otherPending}
              rowKey={(r) => String(r.id)} loading={pending.loading} error={pending.error} reload={pending.reload}
              title="Master records" maker={(r) => r.maker}
              describe={(r) => ({
                title: <span>{r.masterType} · <span className="ref">{r.recordKey}</span></span>,
                subtitle: `v${r.version}${r.jurisdiction ? ` · ${r.jurisdiction}` : ""}`,
                submittedAt: r.makerAt, rationale: r.comment || undefined,
              })}
              renderDiff={(r) => <PendingDiff rec={r} />}
              onApprove={(r, note) => masterDecision.approve(r.id, actor, note).then((x) => { afterDecision(r); return x; })}
              onReject={(r, reason) => masterDecision.reject(r.id, actor, reason).then((x) => { reload(); return x; })}
              empty="No master record is waiting for approval." />
          </Card>
          <Card title="CP templates · checker findings" sub="A CP template is approved against the validator's findings, not a JSON diff.">
            {pending.error ? null : <CpPendingQueue items={cpPending} reload={reload} />}
          </Card>
        </>
      )}
    </div>
  );
}

function ProposeRecord({ type, activeRecords, clone, onDone, onCancel }: {
  type: string; activeRecords: any[]; clone: any | null; onDone: () => void; onCancel: () => void;
}) {
  const { actor } = useApp();
  const { run, busy } = useAction();
  const schema = schemaFor(type);
  const jurs = useAsync(() => config.jurisdictions(), []);
  // The inferred form (no schema) names its fields and table columns from every active record.
  const shape = useMemo(() => shapeOf(activeRecords.map((r) => r.payload)), [activeRecords]);
  const [recordKey, setRecordKey] = useState<string>(clone?.recordKey || "");
  const [jurisdiction, setJurisdiction] = useState<string>(clone?.jurisdiction || "");
  const [payload, setPayload] = useState<any>(clone?.payload || {});
  const [editorInitial, setEditorInitial] = useState<any>(clone?.payload || {});
  const [payloadErrors, setPayloadErrors] = useState<Record<string, string>>({});
  const [rationale, setRationale] = useState("");
  const [attempted, setAttempted] = useState(false);
  const [resetKey, setResetKey] = useState(0);

  // The active record the edit would supersede (same key + jurisdiction scope).
  const activeMatch = useMemo(() => activeRecords.find((r) =>
    r.recordKey === recordKey.trim() && (r.jurisdiction || "") === jurisdiction) || null, [activeRecords, recordKey, jurisdiction]);
  const isEdit = !!activeMatch;
  const keyError = attempted && !recordKey.trim() ? "Record key is required" : null;
  const payloadError = attempted && Object.keys(payloadErrors).length > 0 ? "Fix the highlighted payload fields first" : null;

  const submit = () => {
    setAttempted(true);
    if (!recordKey.trim() || Object.keys(payloadErrors).length > 0 || (isEdit && !rationale.trim())) return;
    const body: any = { recordKey: recordKey.trim(), payload };
    if (jurisdiction) body.jurisdiction = jurisdiction;
    if (rationale.trim()) body.comment = rationale.trim();
    run(() => masters.submit(type, body, actor), {
      success: (m: any) => `Submitted ${type}/${recordKey.trim()} v${m?.version ?? "?"} — a different person must approve it`,
      onDone: () => onDone(),
    });
  };

  return (
    <Card title={clone ? `Clone / edit · ${type}` : `+ New ${type} record`}
      sub="The submission lands as PENDING APPROVAL — a different person must approve it before it becomes active."
      right={isEdit ? <StatusChip status="CHANGED" label={`EDIT · SUPERSEDES v${activeMatch.version}`} /> : <StatusChip status="NEW" />}>
      <div className="form-grid">
        <Field label="Record key" required hint={schema?.keyHint} error={keyError}>
          <input value={recordKey} onChange={(e) => setRecordKey(e.target.value)} placeholder="e.g. NEW_THRESHOLD" />
        </Field>
        <Field label="Jurisdiction override" hint="blank = the default for every jurisdiction">
          <Select value={jurisdiction} onChange={setJurisdiction} autoSingle={false} ariaLabel="Jurisdiction override"
            options={(jurs.data || []).map((j: any) => ({ code: j.code, label: `${j.code} · ${j.name ?? ""}` }))}
            placeholder="(default — no override)" />
        </Field>
      </div>
      {jurs.error && <Notice kind="warn">Jurisdictions unavailable ({jurs.error}) — only the default scope can be chosen.</Notice>}

      {activeRecords.length > 0 && (
        <div className="row mb-8 gap-6">
          <span className="muted small">Clone from active:</span>
          {activeRecords.slice(0, 8).map((r) => (
            <Button key={r.id} kind="subtle" size="sm"
              onClick={() => {
                setRecordKey(r.recordKey);
                setJurisdiction(r.jurisdiction || "");
                setPayload(r.payload || {});
                setEditorInitial(r.payload || {});
                setResetKey((k) => k + 1);
              }}>{r.recordKey}{r.jurisdiction ? ` · ${r.jurisdiction}` : ""}</Button>
          ))}
          {activeRecords.length > 8 && <span className="muted small">…and {activeRecords.length - 8} more (use Clone / edit in the list)</span>}
        </div>
      )}

      <PayloadEditor schema={schema} initial={editorInitial} resetKey={resetKey} shape={shape}
        onChange={(p, errs) => { setPayload(p); setPayloadErrors(errs); }} />
      {payloadError && <Notice kind="err">{payloadError}</Notice>}

      {isEdit && (
        <Panel title={`Diff vs active v${activeMatch.version}`}>
          <JsonDiff before={redactSecrets(activeMatch.payload)} after={redactSecrets(payload)} />
        </Panel>
      )}

      <RationaleBox value={rationale} onChange={setRationale} show={attempted} required={isEdit}
        label={isEdit ? "Change rationale (required)" : "Rationale (optional for a new record)"} />

      <div className="btnrow">
        <Button onClick={submit} busy={busy}>Submit for approval</Button>
        <Button kind="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </Card>
  );
}
