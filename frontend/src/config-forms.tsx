/**
 * Schema-aware config UX — shared building blocks for the config screens
 * (Masters · RulePacks · ModelBuilder).
 *
 * Every editor opens in a FORM (contract §8A): a curated schema when one exists, otherwise a form
 * INFERRED from the payload and its sibling records (config-value-editor.tsx). The raw-JSON textarea
 * survives only as an explicit, non-default "Advanced · raw JSON" tab whose container carries
 * data-raw-json-editor — an operator can still hand-edit anything the form cannot.
 *
 * Components:
 *  - PayloadEditor  — Form (schema or inferred) ↔ Advanced · raw JSON over one payload.
 *  - SchemaForm     — typed inputs (text/number/select/checkbox/textarea/tags/list) built from a
 *                     field descriptor list, with inline validation; a structured ("json") field is a
 *                     key-value map / table / chip editor, never a JSON textarea.
 *  - JsonDiff       — before/after key-level diff for the "diff on submit" gate.
 *  - PayloadView    — full, collapsible, pretty-printed payload (replaces the old
 *                     truncated 4-key preview).
 *  - RationaleBox   — a required-rationale field with inline error.
 *  - BulkUpload     — CSV / JSON bulk-load of master rows through the existing
 *                     master maker-checker path, with per-row preview + results.
 *  - masterDecision — approve / reject a pending master record with the checker's note.
 *
 * Schemas are a curated map (no backend schema endpoint exists for masters); any
 * type not in the map gets the inferred form.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import { masters } from "./api";
import {
  Button, CodeSelect, DataTable, Field, MultiFileInput, Select, StatusChip, Tabs, ValueView,
  formatScalar, humanizeKey, plainText,
} from "./ui";
import { ADVANCED_RAW_TAB, InferredForm, JsonValueField, RawJsonEditor } from "./config-value-editor";
import { JError, JNode, ValueKind, decode as decodeNode, encode as encodeNode } from "./config-value-model";

export { RawJsonEditor, ADVANCED_RAW_TAB } from "./config-value-editor";
export { shapeOf } from "./config-value-model";

/* ============================ checker decisions ============================
   The config-service approve / reject endpoints take the checker's note as `?comment=`
   (MasterController.approve / reject), and api.ts's masters.approve / reject forward it, so the note
   reaches the audit trail. Every config screen decides through this one helper. */
type MasterDecisionFn = (id: number, actor: string, comment?: string) => Promise<any>;
export const masterDecision = {
  approve: (id: number, actor: string, note?: string) =>
    (masters.approve as MasterDecisionFn)(id, actor, note?.trim() || undefined),
  reject: (id: number, actor: string, reason: string) =>
    (masters.reject as MasterDecisionFn)(id, actor, reason.trim()),
};

/* =============================== schema model ============================== */

export type SchemaFieldType =
  | "text" | "number" | "select" | "checkbox" | "textarea" | "tags" | "json" | "list";

export type SchemaField = {
  name: string;
  label: string;
  type: SchemaFieldType;
  required?: boolean;
  enum?: string[];
  /** For type "select": a CODE_VALUE domain to source options from (auto-single + master default).
   *  When set it is preferred over `enum` and renders a CodeSelect. */
  codeDomain?: string;
  hint?: string;
  placeholder?: string;
  default?: any;
  /** For type "list": the typed sub-fields that make up ONE row of the repeatable sub-form. */
  itemFields?: SchemaField[];
  /** For type "list": singular noun used in the add / remove controls (default "row"). */
  itemLabel?: string;
  /** For a checkbox sub-field inside a `list`: radio-like "at most one row true".
   *  Toggling it ON in one row clears it on every other row. */
  exclusive?: boolean;
  /** For type "json" (a structured value — a key-value map, a table of rows, a chip list): the kind
   *  a newly added map entry starts as when the map is empty (default text). */
  mapValue?: ValueKind;
};

export type MasterSchema = {
  keyHint?: string;   // hint shown under the record-key input
  fields: SchemaField[];
};

/* ---- curated schemas for the common master types (shape mirrors the seed data).
   Anything not listed gets the form inferred from its records (InferredForm). ---- */
export const MASTER_SCHEMAS: Record<string, MasterSchema> = {
  FACILITY_MASTER: {
    keyHint: "e.g. TERM_LOAN, WORKING_CAPITAL, LETTER_OF_CREDIT",
    fields: [
      { name: "classification", label: "Classification", type: "select", required: true,
        enum: ["FUND_BASED", "NON_FUND_BASED"] },
      { name: "type", label: "Type", type: "select", required: true,
        enum: ["REVOLVING", "NON_REVOLVING"] },
      { name: "category", label: "Category", type: "select", required: true,
        enum: ["SHORT_TERM", "LONG_TERM"] },
    ],
  },
  COLLATERAL_MASTER: {
    keyHint: "e.g. CASH, PROPERTY, RECEIVABLES",
    fields: [
      { name: "group", label: "Group", type: "select", required: true, enum: ["TANGIBLE", "INTANGIBLE"] },
      { name: "subGroup", label: "Sub-group", type: "select", required: true, enum: ["FINANCIAL", "NON_FINANCIAL"] },
      { name: "type", label: "Type", type: "text", required: true, hint: "e.g. MARKETABLE_SECURITIES, IMMOVABLE_FIXED_ASSET" },
      { name: "subType", label: "Sub-type", type: "text", required: true, hint: "e.g. BOND, COMMERCIAL_BUILDING" },
      { name: "riskWeight", label: "Risk weight (haircut)", type: "number", required: true,
        hint: "0.00–1.00 (0 = cash, 0.40 = property)" },
      { name: "valuationMethod", label: "Valuation method", type: "select", required: true,
        enum: ["MARK_TO_MARKET", "VALUATION_REPORT", "BOOK_VALUE"] },
    ],
  },
  COVENANT_LIBRARY: {
    keyHint: "e.g. DSCR, NET_LEVERAGE, NEGATIVE_PLEDGE",
    fields: [
      { name: "category", label: "Category", type: "select", required: true,
        enum: ["FINANCIAL", "INFORMATION", "NEGATIVE"] },
      { name: "operator", label: "Operator", type: "select",
        enum: [">=", "<=", ">", "<", "=", "BY_DATE"], hint: "Omit for pure narrative covenants" },
      { name: "defaultThreshold", label: "Default threshold", type: "number",
        hint: "The default trigger level (numeric covenants only)" },
      { name: "definition", label: "Definition", type: "textarea", required: true },
    ],
  },
  EWS_TRIGGER: {
    keyHint: "e.g. DPD, NET_LEVERAGE, DSCR",
    fields: [
      { name: "enabled", label: "Enabled", type: "checkbox", default: true },
      { name: "criticality", label: "Criticality", type: "select", required: true,
        enum: ["HIGH", "MEDIUM", "LOW"] },
      { name: "nature", label: "Nature", type: "select", enum: ["REAL_TIME", "LAGGING"] },
      { name: "thresholds", label: "Thresholds", type: "json",
        hint: "One entry per band: the band (red, amber, green) and its condition, e.g. red → >=90, amber → >=30, green → <30." },
    ],
  },
  EMAIL_TEMPLATE: {
    keyHint: "eventType key, e.g. COVENANT_DUE, MER_OVERDUE",
    fields: [
      { name: "subject", label: "Subject", type: "text", required: true, hint: "{{placeholders}} allowed" },
      { name: "body", label: "Body", type: "textarea", required: true, hint: "{{placeholders}} allowed" },
    ],
  },
  NOTIFICATION_ROUTE: {
    keyHint: "eventType key, e.g. COVENANT_BREACH",
    fields: [
      { name: "roles", label: "Recipient roles", type: "tags", required: true,
        hint: "comma-separated, e.g. RM, CREDIT_OFFICER" },
      { name: "applicant", label: "Also notify the applicant", type: "checkbox",
        hint: "Lifecycle events only: the applicant is told on the channels in their governed channel preference." },
    ],
  },
  APPLICANT_CHANNEL_PREFERENCE: {
    keyHint: "the counterparty reference, e.g. CP-000123",
    fields: [
      { name: "channels", label: "Channels", type: "tags", required: true, hint: "EMAIL and / or SMS, in order" },
      { name: "email", label: "E-mail address", type: "text", hint: "required when EMAIL is chosen" },
      { name: "phone", label: "Mobile number", type: "text", hint: "required when SMS is chosen" },
      { name: "language", label: "Language", type: "text", hint: "an active Language code, e.g. ar; empty = the default" },
      { name: "active", label: "Active", type: "checkbox", default: true },
    ],
  },
  SLA_NOTICE_POLICY: {
    keyHint: "DEFAULT",
    fields: [
      { name: "aboutToBreachShare", label: "About-to-breach share of SLA", type: "number", required: true,
        hint: "a ratio strictly between 0 and 1, e.g. 0.8 = notify at 80% of the SLA hours" },
      { name: "reminderEveryHours", label: "Breach reminder every (hours)", type: "number" },
      { name: "maxReminders", label: "Maximum breach reminders", type: "number" },
      { name: "escalateUpHierarchy", label: "Each reminder one hierarchy level higher", type: "checkbox", default: true },
    ],
  },
  NEGATIVE_LIST: {
    keyHint: "e.g. country:CU, entity:ACME_SHELL",
    fields: [
      { name: "type", label: "Type", type: "select", required: true, enum: ["COUNTRY", "ENTITY", "INDIVIDUAL"] },
      { name: "value", label: "Value", type: "text", required: true },
      { name: "reason", label: "Reason", type: "text", required: true },
    ],
  },
  INACTIVITY_THRESHOLD: { fields: [{ name: "days", label: "Days", type: "number", required: true }] },
  DRAFT_CLEANUP: { fields: [{ name: "months", label: "Months", type: "number", required: true }] },
  VALUATION_AGENCY: {
    fields: [
      { name: "name", label: "Agency name", type: "text", required: true },
      { name: "empanelled", label: "Empanelled", type: "checkbox", default: true },
    ],
  },
  CHARGE_AGENCY: {
    fields: [
      { name: "name", label: "Agency name", type: "text", required: true },
      { name: "country", label: "Country (ISO-2)", type: "text", required: true, placeholder: "IN" },
    ],
  },
  EXTERNAL_RATING_AGENCY: {
    fields: [
      { name: "name", label: "Agency name", type: "text", required: true },
      { name: "scale", label: "Rating scale", type: "tags", required: true,
        hint: "comma-separated, best → worst" },
    ],
  },
  INDUSTRY_BENCHMARK: {
    keyHint: "sector key, e.g. MANUFACTURING",
    fields: [
      { name: "ebitdaMargin", label: "EBITDA margin", type: "number" },
      { name: "netLeverage", label: "Net leverage", type: "number" },
      { name: "currentRatio", label: "Current ratio", type: "number" },
      { name: "interestCoverage", label: "Interest coverage", type: "number" },
      { name: "dscr", label: "DSCR", type: "number" },
    ],
  },
  RAROC_FTP: { fields: [{ name: "rate", label: "FTP rate", type: "number", required: true, hint: "decimal, e.g. 0.075" }] },
  RAROC_LIQUIDITY_PREMIUM: { fields: [{ name: "rate", label: "Liquidity premium", type: "number", required: true, hint: "decimal" }] },
  RAROC_OPERATING_COST: { keyHint: "segment key, e.g. MID_CORPORATE",
    fields: [{ name: "rate", label: "Operating cost rate", type: "number", required: true, hint: "decimal" }] },
  RAROC_BENCHMARK: { fields: [{ name: "rate", label: "Benchmark rate", type: "number", required: true, hint: "decimal" }] },
  CHECKLIST_MASTER: {
    fields: [{ name: "items", label: "Checklist items", type: "tags", required: true, hint: "comma-separated" }],
  },
  DOC_TEMPLATE_MASTER: {
    fields: [
      { name: "format", label: "Format", type: "select", required: true, enum: ["DOCX", "PDF"] },
      { name: "clauses", label: "Clauses", type: "tags", required: true, hint: "comma-separated clause keys" },
    ],
  },
  TNC_MASTER: {
    fields: [
      { name: "text", label: "Clause text", type: "textarea", required: true },
      { name: "appliesTo", label: "Applies to", type: "text", hint: "e.g. PROPERTY" },
    ],
  },
  DOC_CLAUSE_TEXT: {
    keyHint: "<language>:<clause key>, e.g. ar:validity",
    fields: [
      { name: "language", label: "Language", type: "text", required: true, hint: "an active Language code" },
      { name: "clauseKey", label: "Clause key", type: "text", required: true, hint: "the template's clause key, in lower case" },
      { name: "title", label: "Title", type: "text", hint: "Required for any language but English; written in the language's script" },
      { name: "variants", label: "Variants (first whose requires are all present wins)", type: "json", required: true,
        hint: "A list of {requires: [...], body: \"…\"}; the last variant requires nothing; placeholders are {{borrower}}, {{amount}}, …; no < or >" },
      { name: "labels", label: "Facility table labels", type: "json", mapValue: "str",
        hint: "approved_facilities only: facility, type, amount, tenor, rate" },
      { name: "illustrative", label: "Illustrative", type: "checkbox", default: false,
        hint: "Tick until the bank's legal translators have reviewed it" },
      { name: "active", label: "Active", type: "checkbox", default: true },
    ],
  },
  DOCUMENT_LANGUAGE: {
    keyHint: "the second language's code, e.g. ar",
    fields: [
      { name: "language", label: "Language", type: "text", required: true, hint: "an active Language other than English" },
      { name: "templates", label: "Templates rendered in two columns", type: "json", required: true,
        hint: "template key → {title: the title in the language}; every clause of each needs active text in it" },
      { name: "labels", label: "Document labels", type: "json", mapValue: "str", required: true,
        hint: "borrower, amount, tenor, months, footerTemplate, footerModel, governingNote — in the language's script" },
      { name: "illustrative", label: "Illustrative", type: "checkbox", default: false },
      { name: "active", label: "Active", type: "checkbox", default: false,
        hint: "Off as shipped: while off, every document is in English only" },
    ],
  },
  SCORING_APPROVAL_POLICY: {
    keyHint: "policy key, e.g. default (jurisdiction-overridable)",
    fields: [
      {
        name: "rules",
        label: "Approval rules (ordered · first-match-wins)",
        type: "json",
        required: true,
        hint:
          "One row per rule, in order — the first rule that matches wins. Each rule has an id, its conditions, whether " +
          "approval is required and the approver authority (Credit officer, Credit committee or CRO). Conditions are all " +
          "optional and must ALL hold: exposure at or above / at or below, grade in a list or worse than a grade, score " +
          "band in (Strong, Adequate, Weak), override notches at or above, overridden, segment in, jurisdiction in. A rule " +
          "with no conditions is the catch-all default. The Approval Rules screen is the guided editor for this policy.",
        default: [
          { id: "large-exposure", when: { exposureGte: 10000000000 }, requireApproval: true, approverAuthority: "CREDIT_COMMITTEE" },
          { id: "deep-override", when: { overrideNotchesGte: 2 }, requireApproval: true, approverAuthority: "CRO" },
          { id: "sub-investment", when: { gradeWorseThan: "BB" }, requireApproval: true, approverAuthority: "CREDIT_COMMITTEE" },
          { id: "default", when: {}, requireApproval: true, approverAuthority: "CREDIT_OFFICER" },
        ],
      },
    ],
  },

  /* ---- Workflow & RBAC ---- */
  ACTOR_ROLE: {
    keyHint: "actor id, e.g. rm.user, credit.officer",
    fields: [
      { name: "displayName", label: "Display name", type: "text", required: true },
      { name: "roles", label: "Roles held", type: "tags", required: true,
        hint: "comma-separated, e.g. CREDIT_OFFICER, CREDIT_COMMITTEE" },
    ],
  },
  ACTION_ROLE: {
    keyHint: "protected-action key, e.g. LIMIT_UTILISE, RATING_OVERRIDE",
    fields: [
      { name: "roles", label: "Permitted roles", type: "tags", required: true,
        hint: "comma-separated roles allowed to perform this action" },
      { name: "description", label: "Description", type: "text" },
    ],
  },
  ASSIGNMENT_POOL: {
    keyHint: "queue key, e.g. origination.queue, approval.queue",
    fields: [
      { name: "members", label: "Members", type: "tags", required: true,
        hint: "actor ids that pull from this queue" },
      { name: "supervisors", label: "Supervisors", type: "tags",
        hint: "actor ids that supervise the queue" },
      { name: "strategy", label: "Assignment strategy", type: "select", required: true,
        enum: ["ROUND_ROBIN", "MANUAL", "LEAST_LOADED"], default: "ROUND_ROBIN" },
      { name: "slaHours", label: "SLA (hours)", type: "number" },
      { name: "description", label: "Description", type: "text" },
    ],
  },

  /* ---- Pricing & Funding ---- */
  PEER_PRICING: {
    keyHint: "{SEGMENT}:{GRADE}:{PRODUCT} → … → DEFAULT (most-specific wins)",
    fields: [
      { name: "allInRateBps", label: "All-in benchmark rate (bps)", type: "number",
        hint: "absolute market all-in rate; leave blank to quote a spread instead" },
      { name: "spreadBps", label: "Spread over cost of funds (bps)", type: "number",
        hint: "used when there is no absolute all-in rate" },
      { name: "source", label: "Benchmark source", type: "text", required: true,
        hint: "provenance of the quoted rate" },
    ],
  },

  /* ---- Initiation & KYC ---- */
  RISK_FLAG: {
    keyHint: "flag key, e.g. PEP, ADVERSE_MEDIA, HIGH_RISK_JURISDICTION",
    fields: [
      { name: "label", label: "Label", type: "text", required: true },
      { name: "description", label: "Description", type: "textarea" },
      { name: "cddImpact", label: "CDD impact", type: "select",
        enum: ["ENHANCED", "SIMPLIFIED", "STANDARD"] },
      { name: "screeningListSource", label: "Screening list source", type: "text",
        hint: "e.g. PEP, ADVERSE_MEDIA, OFAC" },
      { name: "defaultSeverity", label: "Default severity", type: "select",
        enum: ["HIGH", "MEDIUM", "LOW"] },
      { name: "defaultScore", label: "Default score", type: "number", hint: "0.00–1.00" },
      { name: "matchedAttributes", label: "Matched attributes", type: "tags",
        hint: "comma-separated; {country} is interpolated at screening time" },
      { name: "order", label: "Display order", type: "number" },
      { name: "blocksKyc", label: "Blocks KYC on hit", type: "checkbox" },
      { name: "active", label: "Active", type: "checkbox", default: true },
    ],
  },

  /* ---- Reference / Generic ---- */
  NOMENCLATURE: {
    keyHint: "any stable id for this rename, e.g. counterparty, facility-amount",
    fields: [
      { name: "term", label: "Term (as shipped)", type: "text", required: true,
        hint: "The platform's own name, exactly as screens show it, e.g. Counterparty, Facility amount" },
      { name: "label", label: "Your name for it", type: "text", required: true,
        hint: "Shown instead of the term on every screen, e.g. Customer, Limit amount" },
      { name: "termPlural", label: "Plural term (optional)", type: "text", hint: "e.g. Counterparties — give both plurals or neither" },
      { name: "labelPlural", label: "Your plural (optional)", type: "text", hint: "e.g. Customers" },
      { name: "active", label: "Active", type: "checkbox", default: true,
        hint: "Untick to retire the rename (the shipped term comes back)" },
    ],
  },
  BRANDING: {
    keyHint: "DEFAULT — the platform has one branding",
    fields: [
      { name: "productName", label: "Product name", type: "text", required: true,
        hint: "Shown in the brand mark, on the sign-in page and in the browser tab (1–40 characters)" },
      { name: "tagline", label: "Tagline (optional)", type: "text", hint: "The small line under the name (up to 60 characters)" },
      { name: "active", label: "Active", type: "checkbox", default: true,
        hint: "Untick to retire the branding (the shipped look comes back)" },
    ],
  },
  LANGUAGE: {
    keyHint: "the ISO 639-1 code in lower case, e.g. ar",
    fields: [
      { name: "label", label: "Name in English", type: "text", required: true, hint: "e.g. Arabic (up to 60 characters)" },
      { name: "nativeLabel", label: "Name in the language", type: "text", required: true,
        hint: "What the language menu shows, e.g. العربية" },
      { name: "direction", label: "Direction", type: "select", required: true, enum: ["ltr", "rtl"],
        hint: "rtl lays every screen out right to left" },
      { name: "script", label: "Script", type: "select", required: true,
        enum: ["LATIN", "DEVANAGARI", "ARABIC", "BENGALI", "GURMUKHI", "GUJARATI", "ODIA", "TAMIL", "TELUGU", "KANNADA", "MALAYALAM"],
        hint: "Every translation and applicant template of the language must be written in it" },
      { name: "default", label: "Default language", type: "checkbox", default: false,
        hint: "Exactly one active language is the default; it cannot be retired" },
      { name: "active", label: "Active", type: "checkbox", default: true },
    ],
  },
  UI_TRANSLATION: {
    keyHint: "<language>:<namespace>, e.g. ar:shell",
    fields: [
      { name: "language", label: "Language", type: "text", required: true, hint: "an active, non-default Language code" },
      { name: "namespace", label: "Namespace", type: "text", required: true, hint: "e.g. shell, common, onboarding, pipeline" },
      { name: "entries", label: "Translations (English text → translation)", type: "json", mapValue: "str", required: true,
        hint: "The English exactly as the screen shows it; up to 500 entries, 200 characters each, no < > or {{" },
      { name: "illustrative", label: "Illustrative", type: "checkbox", default: false,
        hint: "Tick until the bank's translators have reviewed it: the language menu says so" },
      { name: "active", label: "Active", type: "checkbox", default: true },
    ],
  },
  FIELD_POLICY: {
    keyHint: "the form: ORIGINATION_APPLICATION, COUNTERPARTY_ONBOARDING, FACILITY, COLLATERAL, DRAWDOWN_REQUEST",
    fields: [
      {
        name: "fields", label: "Fields of the form", type: "list", required: true, itemLabel: "field",
        hint: "One row per field (its request key). Leave a row's rules empty to keep the field as shipped.",
        itemFields: [
          { name: "field", label: "Field (request key)", type: "text", required: true, hint: "e.g. purpose, location" },
          { name: "label", label: "Label on this form", type: "text", hint: "Optional — to rename a term everywhere use Nomenclature" },
          { name: "help", label: "Help text", type: "text" },
          { name: "hidden", label: "Hidden", type: "checkbox" },
          { name: "required", label: "Required", type: "checkbox" },
          { name: "requiredSeverity", label: "If missing", type: "select", enum: ["ERROR", "WARN"],
            hint: "ERROR blocks the submit; WARN only records it" },
          { name: "visibleWhen", label: "Show only when", type: "json",
            hint: "{field, op, value} — op PRESENT, BLANK, EQ, NE or IN (values: [...])" },
          { name: "requiredWhen", label: "Required when", type: "json",
            hint: "{field, op, value} — same ops" },
        ],
      },
    ],
  },
  CODE_VALUE: {
    keyHint: "domain key, e.g. GRADE_SCALE, SECTOR, FACILITY_TYPE",
    fields: [
      { name: "domain", label: "Domain", type: "text", required: true,
        hint: "usually equals the record key" },
      { name: "label", label: "Domain label", type: "text", required: true },
      {
        name: "values", label: "Code values (ordered)", type: "list", required: true,
        itemLabel: "value",
        hint: "The dropdown options in order; sortOrder pins the position. Mark one value Default to pre-select it in every dropdown on this domain (if several are marked, the first wins).",
        itemFields: [
          { name: "code", label: "Code", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "score", label: "Score", type: "number", hint: "optional (e.g. notch limit)" },
          { name: "sortOrder", label: "Sort order", type: "number" },
          { name: "default", label: "Default", type: "checkbox", exclusive: true,
            hint: "Pre-selected when the field is empty" },
        ],
      },
    ],
  },

  /* ---- Documents & CAM ---- */
  PROPOSAL_FORMAT: {
    keyHint: "CAM format code, e.g. STANDARD, PROJECT_FINANCE, FULL_CAM",
    fields: [
      { name: "label", label: "Format label", type: "text", required: true },
      { name: "segment", label: "Default-from segment", type: "text",
        hint: "segment this format defaults for (blank = explicit-pick only)" },
      {
        name: "sections", label: "Sections (ordered)", type: "list", required: true,
        itemLabel: "section",
        hint: "Section keys map to the credit-proposal section builders.",
        itemFields: [
          { name: "key", label: "Section key", type: "text", required: true },
          { name: "title", label: "Title", type: "text", required: true },
        ],
      },
    ],
  },

  /* ---- Rating & Scoring models ---- */
  PROJECTION_TEMPLATE: {
    keyHint: "template key, e.g. proj-corp-v1",
    fields: [
      { name: "templateKey", label: "Template key", type: "text", required: true },
      { name: "displayName", label: "Display name", type: "text", required: true },
      { name: "selector", label: "Selector", type: "json", default: {},
        hint: "The most specific match wins, e.g. segment → SME. With no entries the template matches every deal." },
      { name: "horizonYears", label: "Horizon (years)", type: "number", required: true },
      {
        name: "drivers", label: "Drivers", type: "list", itemLabel: "driver",
        hint: "proforma drivers; volatility is the Monte-Carlo σ-fraction.",
        itemFields: [
          { name: "key", label: "Key", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "defaultValue", label: "Default value", type: "number" },
          { name: "volatility", label: "Volatility (σ)", type: "number" },
        ],
      },
      {
        name: "lines", label: "Projected lines", type: "list", itemLabel: "line",
        hint: "formula may reference a driver, base_<LINE>, prev_<LINE> or <LINE>.",
        itemFields: [
          { name: "key", label: "Key", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "formula", label: "Formula", type: "text", required: true },
          { name: "seedFrom", label: "Seed from (base actual)", type: "text",
            hint: "base-year line that seeds prev_/base_ (blank = computed only)" },
        ],
      },
    ],
  },
  FINANCIAL_TEMPLATE: {
    keyHint: "template key, e.g. fin-default, fin-sme, fin-mfg",
    fields: [
      { name: "templateKey", label: "Template key", type: "text", required: true },
      { name: "displayName", label: "Display name", type: "text", required: true },
      { name: "selector", label: "Selector", type: "json", default: {},
        hint: "The most specific match wins, e.g. sector → MANUFACTURING. With no entries the template matches every deal." },
      {
        name: "extraInputLines", label: "Extra input lines", type: "list", itemLabel: "line",
        itemFields: [
          { name: "key", label: "Key", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
        ],
      },
      {
        name: "extraDerivedLines", label: "Extra derived lines", type: "list", itemLabel: "line",
        itemFields: [
          { name: "key", label: "Key", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "formula", label: "Formula", type: "text", required: true },
        ],
      },
      {
        name: "extraRatios", label: "Extra ratios", type: "list", itemLabel: "ratio",
        itemFields: [
          { name: "key", label: "Key", type: "text", required: true },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "formula", label: "Formula", type: "text", required: true },
        ],
      },
      { name: "extractionMap", label: "Extraction map", type: "json",
        hint: "Extraction field → canonical taxonomy key, e.g. turnover → REVENUE." },
    ],
  },

  /* ---- governed policy masters (shapes mirror the config-service seeds) ---- */
  RATING_VALIDITY_POLICY: {
    keyHint: "policy key, e.g. default (jurisdiction-overridable)",
    fields: [
      { name: "label", label: "Label", type: "text", required: true },
      { name: "graceDays", label: "Grace (days)", type: "number", required: true,
        hint: "days after expiry before the review escalates" },
      { name: "escalationDays", label: "Escalation (days)", type: "number", required: true },
      { name: "maxExceptionDays", label: "Max exception deferral (days)", type: "number" },
      { name: "maxExceptions", label: "Max exceptions per rating", type: "number" },
      {
        name: "rules", label: "Validity rules (ordered · first match wins)", type: "list", required: true,
        itemLabel: "rule",
        hint: "A rule with no conditions is the catch-all. Condition keys include gradeWorseThan, pdGte and segmentIn.",
        itemFields: [
          { name: "id", label: "Rule id", type: "text", required: true },
          { name: "validityMonths", label: "Validity (months)", type: "number", required: true },
          { name: "graceDays", label: "Grace (days)", type: "number", hint: "overrides the policy default" },
          { name: "escalationDays", label: "Escalation (days)", type: "number" },
          { name: "when", label: "When", type: "json", default: {},
            hint: "Conditions that must all hold, e.g. gradeWorseThan → BBB. No entries matches every rating." },
        ],
      },
    ],
  },
  EXTERNAL_RATING_EQUIVALENCE: {
    keyHint: "agency code, e.g. FITCH, MOODYS, SP",
    fields: [
      { name: "agencyName", label: "Agency name", type: "text", required: true },
      { name: "scaleType", label: "Scale type", type: "text", required: true, hint: "e.g. LONG_TERM_ISSUER" },
      { name: "internalLadder", label: "Internal ladder (best → worst)", type: "tags", required: true,
        hint: "comma-separated master-ladder grades" },
      { name: "scaleMap", label: "Agency value → internal grade", type: "json", required: true,
        hint: "One entry per agency value, e.g. AA+ → AA. A value missing here resolves UNMAPPED, never approximated." },
      { name: "note", label: "Note", type: "textarea" },
    ],
  },
  EXTERNAL_RATING_POLICY: {
    keyHint: "policy key, e.g. DEFAULT",
    fields: [
      { name: "label", label: "Label", type: "text", required: true },
      { name: "requireHumanAcceptance", label: "A named human accepts each pulled rating", type: "checkbox", default: true },
      { name: "selection", label: "Selection rule", type: "select", required: true,
        enum: ["MOST_CONSERVATIVE", "BEST", "HIGHEST_PRIORITY_AGENCY"],
        hint: "an unknown rule falls back to MOST_CONSERVATIVE on the server" },
      { name: "ratingTypePreference", label: "Rating-type preference", type: "text", hint: "e.g. ISSUER" },
      { name: "agencyPriority", label: "Agency priority", type: "tags", hint: "comma-separated agency codes, highest first" },
      { name: "internalLadder", label: "Internal ladder (best → worst)", type: "tags", required: true },
    ],
  },
  RELEND_POLICY: {
    keyHint: "policy key, e.g. DEFAULT",
    fields: [
      { name: "label", label: "Label", type: "text", required: true },
      { name: "reopenableLifecycleStatuses", label: "Re-openable lifecycle statuses", type: "tags", required: true },
      { name: "forbiddenClosureCategories", label: "Closure categories that forbid relending", type: "tags", required: true },
      { name: "closureCategoryKeywords", label: "Closure category → keywords", type: "json", mapValue: "list",
        hint: "One entry per closure category with its keywords, e.g. FRAUD → fraud, forgery." },
      { name: "uncategorisedClosureReopenable", label: "An uncategorised closure is re-openable", type: "checkbox" },
      { name: "requireKycVerified", label: "Require KYC verified", type: "checkbox", default: true },
      { name: "requireReKycCurrent", label: "Require re-KYC current", type: "checkbox", default: true },
      { name: "requireProfileComplete", label: "Require a complete profile", type: "checkbox", default: true },
      { name: "requireCloserDistinctFromReopener", label: "Re-opener must differ from the closer (SoD)", type: "checkbox", default: true },
      { name: "approverRoles", label: "Approver roles", type: "tags" },
      { name: "overrideAuthorityRoles", label: "Closure-block override roles", type: "tags" },
    ],
  },
  CHANNEL_INTAKE_POLICY: {
    keyHint: "the channel code, e.g. ONLINE (BRANCH has no policy: it is a person's New-deal form)",
    fields: [
      { name: "intakeEnabled", label: "Accept applications from this channel", type: "checkbox" },
      { name: "instantDecision", label: "Answer an instant decision (automated lane only)", type: "checkbox" },
      { name: "principals", label: "Channel clients (apiclient.<id>)", type: "tags",
        hint: "registered API clients only — never a person, system.* or engine.* name; empty admits no channel client" },
      { name: "jurisdictions", label: "Jurisdictions", type: "tags",
        hint: "the jurisdictions an intake may name; empty admits no jurisdiction" },
      { name: "requiredDocuments", label: "Required documents (document types)", type: "tags" },
      { name: "schemes", label: "Schemes the channel may set", type: "tags",
        hint: "product scheme tags, 2-80 letters, digits, '_' or '-'; empty: the channel sets none and the bank tags the scheme" },
      { name: "decisionLatencyBudgetMs", label: "Decision latency budget (ms)", type: "number", required: true,
        hint: "100 to 60000; recorded on every answer and never interrupts a route; it also caps how long a request waits for another on the same deal" },
      { name: "maxDocuments", label: "Most documents per application", type: "number", required: true },
      { name: "maxDocumentBytes", label: "Largest document (bytes)", type: "number", required: true,
        hint: "keep the total, after base64, under the gateway's request size limit" },
      { name: "illustrative", label: "Illustrative (not the bank's policy yet)", type: "checkbox" },
    ],
  },
  PROJECTION_SCENARIO_SET: {
    keyHint: "projection template key, e.g. proj-corp-v1",
    fields: [
      { name: "templateKey", label: "Template key", type: "text", required: true },
      { name: "displayName", label: "Display name", type: "text" },
      {
        name: "scenarios", label: "Scenarios", type: "list", required: true, itemLabel: "scenario",
        hint: "Deltas are ADDITIVE on the analyst's effective drivers, not on the template default.",
        itemFields: [
          { name: "code", label: "Code", type: "text", required: true, hint: "LIKELY / BEST / WORST" },
          { name: "label", label: "Label", type: "text", required: true },
          { name: "deltas", label: "Driver deltas", type: "json", default: {}, mapValue: "num",
            hint: "Driver → additive delta, e.g. revenue_growth → 0.05, ebitda_margin → 0.02." },
        ],
      },
    ],
  },
};

export function schemaFor(type: string): MasterSchema | null {
  return MASTER_SCHEMAS[type] || null;
}

/* =============================== SchemaForm =============================== */

/* Per-field encode (payload value → form buffer) / decode (form buffer → payload
   value). Split out so the repeatable `list` sub-form can reuse the exact same
   round-trip for each of its rows. Behaviour for the scalar types is identical to
   the previous inline switch — this is a refactor, not a change. */

function encodeFieldValue(f: SchemaField, v: any): any {
  switch (f.type) {
    case "checkbox":
      return typeof v === "boolean" ? v : (f.default ?? false);
    case "tags":
      return Array.isArray(v) ? v.join(", ") : (v != null ? String(v) : (f.default ?? ""));
    case "json":
      // A structured value is edited as a node tree (map / table / chips) — never as JSON text.
      return encodeJsonField(f, v);
    case "number":
      return v != null ? String(v) : (f.default != null ? String(f.default) : "");
    case "list": {
      const src = Array.isArray(v) ? v : (Array.isArray(f.default) ? f.default : []);
      return src.map((row) => encodeRow(f.itemFields || [], row));
    }
    default:
      return v != null ? String(v) : (f.default != null ? String(f.default) : "");
  }
}

/** A structured field's editing node: its value, else its default, else an empty map (stored only once
 *  an entry is added). The default is also the shape that names an empty table's columns. */
function encodeJsonField(f: SchemaField, v: any): JNode {
  if (v != null) return encodeNode(v, f.default ?? undefined, 1);
  if (f.default != null) return encodeNode(f.default, undefined, 1);
  return { t: "obj", entries: [], flat: true, omitEmpty: true, mapKind: f.mapValue ?? "str" };
}

function encodeRow(itemFields: SchemaField[], row: any): Record<string, any> {
  const r: Record<string, any> = {};
  for (const sf of itemFields) r[sf.name] = encodeFieldValue(sf, row ? row[sf.name] : undefined);
  return r;
}

type Decoded = { present: boolean; value?: any; error?: string };

function decodeFieldValue(f: SchemaField, raw: any): Decoded {
  switch (f.type) {
    case "text": case "textarea": case "select": {
      const s = raw == null ? "" : String(raw);
      if (s.length) return { present: true, value: s };
      return { present: false, error: f.required ? "Required" : undefined };
    }
    case "number": {
      const s = raw == null ? "" : String(raw).trim();
      if (!s.length) return { present: false, error: f.required ? "Required" : undefined };
      const n = Number(s);
      if (Number.isNaN(n)) return { present: false, error: "Must be a number" };
      return { present: true, value: n };
    }
    case "checkbox":
      return { present: true, value: !!raw };
    case "tags": {
      const arr = String(raw || "").split(",").map((s) => s.trim()).filter(Boolean);
      if (arr.length) return { present: true, value: arr };
      return { present: false, error: f.required ? "Required" : undefined };
    }
    case "json": {
      const n = raw as JNode | undefined;
      if (!n || typeof n !== "object" || !("t" in n)) return { present: false, error: f.required ? "Required" : undefined };
      const errs: JError[] = [];
      const d = decodeNode(n, errs, "");
      if (errs.length) return { present: false, error: `${errs[0].path ? `${errs[0].path}: ` : ""}${errs[0].message}` };
      if (!d.present) return { present: false, error: f.required ? "Required" : undefined };
      return { present: true, value: d.value };
    }
    case "list": {
      const rows: any[] = Array.isArray(raw) ? raw : [];
      const items = f.itemFields || [];
      const out: any[] = [];
      let error: string | undefined;
      rows.forEach((row, ri) => {
        const obj: Record<string, any> = {};
        for (const sf of items) {
          const d = decodeFieldValue(sf, row ? row[sf.name] : undefined);
          if (d.error && !error) error = `Row ${ri + 1}: ${sf.label} — ${d.error}`;
          if (d.present) obj[sf.name] = d.value;
        }
        out.push(obj);
      });
      if (rows.length === 0 && f.required && !error) error = "Add at least one row";
      return { present: true, value: out, error };
    }
  }
  return { present: false };
}

function hydrate(schema: MasterSchema, payload: any): Record<string, any> {
  const form: Record<string, any> = {};
  for (const f of schema.fields) form[f.name] = encodeFieldValue(f, payload ? payload[f.name] : undefined);
  return form;
}

function extraKeys(schema: MasterSchema, payload: any): Record<string, any> {
  const known = new Set(schema.fields.map((f) => f.name));
  const extra: Record<string, any> = {};
  Object.keys(payload || {}).forEach((k) => { if (!known.has(k)) extra[k] = payload[k]; });
  return extra;
}

function toPayload(schema: MasterSchema, form: Record<string, any>, extra: Record<string, any>) {
  const payload: Record<string, any> = { ...extra };
  const errors: Record<string, string> = {};
  for (const f of schema.fields) {
    const d = decodeFieldValue(f, form[f.name]);
    if (d.present) payload[f.name] = d.value;
    if (d.error) errors[f.name] = d.error;
  }
  return { payload, errors };
}

/* One leaf control (text / number / select / checkbox / textarea / tags / structured).
   Shared by the top-level SchemaForm and each list-row cell so both look/behave
   identically. `list` is handled separately by ListField. */
function FieldInput({ f, value, onChange }: {
  f: SchemaField; value: any; onChange: (v: any) => void;
}) {
  if (f.type === "select") {
    // A schema field may source its options from a CODE_VALUE domain (master default +
    // auto-single) or from a static enum. Both flow through the shared dropdown primitives
    // so config/master forms pick up the auto-single-and-default conveniences.
    if (f.codeDomain) {
      return (
        <CodeSelect domain={f.codeDomain} value={value ?? ""} onChange={onChange}
          placeholder="— select —" ariaLabel={f.label} />
      );
    }
    return (
      <Select value={value ?? ""} onChange={onChange} options={f.enum || []}
        placeholder="— select —" ariaLabel={f.label} />
    );
  }
  if (f.type === "checkbox") {
    return (
      <span className="ask-check">
        <label>
          <input type="checkbox" checked={!!value} aria-label={f.label}
            onChange={(e) => onChange(e.target.checked)} />
          <span className="muted small">{value ? "true" : "false"}</span>
        </label>
      </span>
    );
  }
  if (f.type === "textarea") {
    return <textarea rows={4} value={value ?? ""} placeholder={f.placeholder}
      onChange={(e) => onChange(e.target.value)} />;
  }
  if (f.type === "json") {
    return <JsonValueField node={value} label={f.label} onChange={onChange} />;
  }
  if (f.type === "number") {
    return <input type="number" value={value ?? ""} placeholder={f.placeholder}
      onChange={(e) => onChange(e.target.value)} />;
  }
  return <input value={value ?? ""} placeholder={f.placeholder}
    onChange={(e) => onChange(e.target.value)} />;
}

/* Repeatable sub-form for an array-of-objects field. Each row is a small set of
   typed sub-fields; rows can be added, removed and reordered. The row buffers use
   the same encode/decode round-trip as the top-level form, so the JSON the backend
   receives is unchanged. */
function ListField({ f, rows, showErrors, onChange }: {
  f: SchemaField; rows: Record<string, any>[]; showErrors?: boolean;
  onChange: (rows: Record<string, any>[]) => void;
}) {
  const items = (f.itemFields || []).filter((sf) => sf.type !== "list");
  const noun = f.itemLabel || "row";
  const list = Array.isArray(rows) ? rows : [];
  const add = () => onChange([...list, encodeRow(items, undefined)]);
  const setCell = (i: number, name: string, v: any) => {
    // Radio-like exclusivity: turning an `exclusive` checkbox ON in one row clears it in
    // every other row, so at most one row can hold the flag (e.g. the CODE_VALUE default).
    const sf = items.find((x) => x.name === name);
    if (sf?.type === "checkbox" && sf.exclusive && v === true) {
      onChange(list.map((r, idx) => ({ ...r, [name]: idx === i })));
      return;
    }
    onChange(list.map((r, idx) => (idx === i ? { ...r, [name]: v } : r)));
  };
  const remove = (i: number) => onChange(list.filter((_, idx) => idx !== i));
  const move = (i: number, dir: -1 | 1) => {
    const j = i + dir;
    if (j < 0 || j >= list.length) return;
    const next = list.slice();
    const t = next[i]; next[i] = next[j]; next[j] = t;
    onChange(next);
  };
  return (
    <div className="cfgform-list">
      <div className="cfgform-list-head">
        <span className="cfgform-list-label">
          {f.label}{f.required && <span className="req" aria-hidden="true"> *</span>}
        </span>
        <Button kind="subtle" size="sm" className="cfgform-addbtn" onClick={add}>+ Add {noun}</Button>
      </div>
      {f.hint && <div className="cfgform-list-hint">{f.hint}</div>}
      {list.length === 0 && (
        <div className="cfgform-list-empty">No {noun}s yet — use “+ Add {noun}”.</div>
      )}
      {list.map((row, i) => (
        <div className="cfgform-row" key={i}>
          <div className="cfgform-row-idx">{i + 1}</div>
          <div className="cfgform-row-fields">
            {items.map((sf) => {
              const d = decodeFieldValue(sf, row[sf.name]);
              const err = showErrors ? d.error : undefined;
              const wide = sf.type === "textarea" || sf.type === "json";
              return (
                <div key={sf.name} className="cfgform-cell"
                  style={wide ? { gridColumn: "1 / -1" } : undefined}>
                  <Field label={sf.label} required={sf.required} hint={sf.hint} error={err}>
                    <FieldInput f={sf} value={row[sf.name]} onChange={(v) => setCell(i, sf.name, v)} />
                  </Field>
                </div>
              );
            })}
          </div>
          <div className="cfgform-row-ctrls">
            <Button kind="subtle" size="sm" title="Move up" ariaLabel="Move up"
              disabled={i === 0} onClick={() => move(i, -1)}>↑</Button>
            <Button kind="subtle" size="sm" title="Move down" ariaLabel="Move down"
              disabled={i === list.length - 1} onClick={() => move(i, 1)}>↓</Button>
            <Button kind="danger" size="sm" title={`Remove ${noun}`}
              ariaLabel={`Remove ${noun}`} onClick={() => remove(i)}>✕</Button>
          </div>
        </div>
      ))}
    </div>
  );
}

export function SchemaForm({ schema, initial, resetKey, showErrors, onChange }: {
  schema: MasterSchema;
  initial: any;
  resetKey?: any;
  showErrors?: boolean;
  onChange: (payload: any, errors: Record<string, string>) => void;
}) {
  const [form, setForm] = useState<Record<string, any>>(() => hydrate(schema, initial));
  const [extra, setExtra] = useState<Record<string, any>>(() => extraKeys(schema, initial));

  // Re-hydrate on an explicit resetKey change (clone-from-active / reset / type switch).
  const firstRun = useRef(true);
  useEffect(() => {
    if (firstRun.current) { firstRun.current = false; return; }
    setForm(hydrate(schema, initial));
    setExtra(extraKeys(schema, initial));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  const out = useMemo(() => toPayload(schema, form, extra), [schema, form, extra]);

  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  useEffect(() => { onChangeRef.current(out.payload, out.errors); }, [out]);

  const set = (name: string, value: any) => setForm((f) => ({ ...f, [name]: value }));
  const extraNames = Object.keys(extra);

  return (
    <div>
      <div className="grid cols-2">
        {schema.fields.map((f) => {
          if (f.type === "list") {
            return (
              <div key={f.name} style={{ gridColumn: "1 / -1" }}>
                <ListField f={f} rows={Array.isArray(form[f.name]) ? form[f.name] : []}
                  showErrors={showErrors} onChange={(rowsNext) => set(f.name, rowsNext)} />
              </div>
            );
          }
          const err = showErrors ? out.errors[f.name] : undefined;
          const wide = f.type === "textarea" || f.type === "json";
          return (
            <div key={f.name} style={wide ? { gridColumn: "1 / -1" } : undefined}>
              <Field label={f.label} required={f.required} hint={f.hint} error={err}>
                <FieldInput f={f} value={form[f.name]} onChange={(v) => set(f.name, v)} />
              </Field>
            </div>
          );
        })}
      </div>
      {extraNames.length > 0 && (
        <div className="muted small mt-4">
          {extraNames.length} field{extraNames.length === 1 ? "" : "s"} this form does not model {extraNames.length === 1 ? "is" : "are"} kept
          as stored: {extraNames.map((k) => humanizeKey(k)).join(", ")} — edit {extraNames.length === 1 ? "it" : "them"} on the {ADVANCED_RAW_TAB} tab.
        </div>
      )}
    </div>
  );
}

/* =============================== NumberInput ==============================
   A number input that keeps a private text buffer while the user types (so a
   half-typed "0." isn't stamped back to "0" mid-edit) and reports a real number
   (or undefined when cleared) to the parent. It initialises from the prop ONCE
   and never re-syncs — callers that reorder rows must remount it via a key that
   changes on the structural op (see ModelBuilder / RulePacks workflow editor). */
/** id / aria-* are forwarded so a wrapping <Field> (which clones them onto its child) labels it. */
export function NumberInput({ value, onChange, placeholder, step, className, id, ...aria }: {
  value: any; onChange: (n: number | undefined) => void;
  placeholder?: string; step?: string; className?: string; id?: string;
  "aria-label"?: string; "aria-describedby"?: string; "aria-invalid"?: boolean | "true" | "false";
}) {
  const [txt, setTxt] = useState<string>(value == null ? "" : String(value));
  return (
    <input type="number" className={className} value={txt} placeholder={placeholder} step={step} id={id}
      aria-label={aria["aria-label"]} aria-describedby={aria["aria-describedby"]} aria-invalid={aria["aria-invalid"]}
      onChange={(e) => {
        const s = e.target.value;
        setTxt(s);
        if (s.trim() === "") { onChange(undefined); return; }
        const n = Number(s);
        if (!Number.isNaN(n)) onChange(n);
      }} />
  );
}

/* ============================== PayloadEditor =============================
   Form ↔ Advanced · raw JSON, over one payload (contract §8A.3). The FORM is always the default: the
   curated SchemaForm when the type has a schema, otherwise the form inferred from the payload plus
   `shape` (merged from the type's active records — see shapeOf). The raw-JSON textarea lives only on
   the explicit, non-default Advanced tab, inside a data-raw-json-editor container. */
export function PayloadEditor({ schema, initial, resetKey, onChange, shape }: {
  schema?: MasterSchema | null;
  initial: any;
  resetKey?: any;
  onChange: (payload: any, errors: Record<string, string>) => void;
  /** Sibling payloads merged (shapeOf) — names the fields / columns a no-schema form offers. */
  shape?: unknown;
}) {
  const [mode, setMode] = useState<"form" | "raw">("form");
  const [payload, setPayload] = useState<any>(initial ?? {});
  const [rawValid, setRawValid] = useState(true);
  const [formResetKey, setFormResetKey] = useState(0);
  const [showErrors, setShowErrors] = useState(false);

  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;

  // Full reset when the parent bumps resetKey (type switch / clone / reset).
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const base = initial ?? {};
    setPayload(base);
    setRawValid(true);
    setShowErrors(false);
    setMode("form");
    setFormResetKey((k) => k + 1);
    onChangeRef.current(base, {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);

  // The raw tab reports every parse; leaving it carries the last good payload back into the form.
  function toForm() {
    if (!rawValid) onChangeRef.current(payload, {});
    setRawValid(true);
    setFormResetKey((k) => k + 1);
    setMode("form");
  }

  return (
    <div>
      <div className="row mb-8 gap-6">
        <Tabs active={mode} onChange={(k) => (k === mode ? undefined : k === "form" ? toForm() : setMode("raw"))}
          tabs={[{ key: "form", label: "Form" }, { key: "raw", label: ADVANCED_RAW_TAB }]} />
        <span className="muted small">
          {mode === "raw" ? "hand-edit the full payload"
            : schema ? "schema-guided" : "fields inferred from the active records"}
        </span>
      </div>

      {mode === "form" ? (
        schema ? (
          <div onBlur={() => setShowErrors(true)}>
            <SchemaForm schema={schema} initial={payload} resetKey={formResetKey} showErrors={showErrors}
              onChange={(p, errs) => { setPayload(p); onChangeRef.current(p, errs); }} />
          </div>
        ) : (
          <InferredForm initial={payload} shape={shape} resetKey={formResetKey}
            onChange={(p, errs) => { setPayload(p); onChangeRef.current(p, errs); }} />
        )
      ) : (
        <RawJsonEditor initial={payload} editorId="payload"
          onChange={(p, errs) => {
            const ok = !errs._raw;
            setRawValid(ok);
            if (ok) setPayload(p);
            onChangeRef.current(p, errs);
          }} />
      )}
    </div>
  );
}

/* ================================ JsonDiff ================================
   A LEAF-PATH diff for the diff-on-submit gate (contract §8A — never a JSON cell): nested objects are
   flattened to their leaves; an array of objects is matched item by item on its id / code / key / name /
   field (else by position); an array of scalars is compared as a set (added / removed chips, a pure
   re-order is its own CHANGED). One row per path, labelled with humanised segments joined by " · " —
   the technical path rides in the row's title. Before / after render through ValueView. */

type DiffStatus = "added" | "removed" | "changed" | "same";
type DiffRow = {
  id: string; path: string; status: DiffStatus; before?: unknown; after?: unknown;
  /** Scalar-set rows: the members only in `after` / only in `before`, and whether only the order moved. */
  added?: unknown[]; removed?: unknown[]; reordered?: boolean;
};

const isObj = (v: unknown): v is Record<string, unknown> => v != null && typeof v === "object" && !Array.isArray(v);
const isScalar = (v: unknown) => v == null || typeof v !== "object";
const ITEM_KEYS = ["id", "code", "key", "name", "field"];

/** The identity field shared by every item on BOTH sides (scalar, unique within each side), or null. */
function itemKeyField(before: unknown[], after: unknown[]): string | null {
  const all = [...before, ...after];
  if (!all.length || !all.every(isObj)) return null;
  for (const k of ITEM_KEYS) {
    const ok = [before, after].every((side) => {
      const vals = side.map((x) => (x as Record<string, unknown>)[k]);
      return vals.every((v) => v != null && v !== "" && typeof v !== "object") && new Set(vals.map(String)).size === vals.length;
    });
    if (ok) return k;
  }
  return null;
}

function diffRows(before: unknown, after: unknown): DiffRow[] {
  const out: DiffRow[] = [];
  const walk = (b: unknown, a: unknown, id: string, label: string[]) => {
    if (b === undefined && a === undefined) return;
    const push = (row: Omit<DiffRow, "id" | "path">) =>
      out.push({ id: id || "(payload)", path: label.join(" · ") || "Payload", ...row });
    const oneSided: DiffStatus | null = b === undefined ? "added" : a === undefined ? "removed" : null;
    if (isObj(b) || isObj(a)) {
      if ((isObj(b) || b === undefined) && (isObj(a) || a === undefined)) {
        const bo = (b ?? {}) as Record<string, unknown>, ao = (a ?? {}) as Record<string, unknown>;
        const keys = [...Object.keys(bo), ...Object.keys(ao).filter((k) => !(k in bo))];
        if (!keys.length) { push({ status: oneSided ?? "same", before: b, after: a }); return; }
        for (const k of keys) walk(bo[k], ao[k], id ? `${id}.${k}` : k, [...label, humanizeKey(k)]);
        return;
      }
      push({ status: "changed", before: b, after: a });   // the shape changed (object <-> list / value)
      return;
    }
    if (Array.isArray(b) || Array.isArray(a)) {
      if ((Array.isArray(b) || b === undefined) && (Array.isArray(a) || a === undefined)) {
        const bl = (b ?? []) as unknown[], al = (a ?? []) as unknown[];
        if ([...bl, ...al].every(isScalar)) {
          const tag = (x: unknown) => `${typeof x}:${String(x)}`;
          const minus = (xs: unknown[], ys: unknown[]) => {
            const left = new Map<string, number>();
            for (const y of ys) left.set(tag(y), (left.get(tag(y)) ?? 0) + 1);
            return xs.filter((x) => {
              const n = left.get(tag(x)) ?? 0;
              if (n > 0) { left.set(tag(x), n - 1); return false; }
              return true;
            });
          };
          const added = minus(al, bl), removed = minus(bl, al);
          const reordered = !added.length && !removed.length && bl.some((x, i) => tag(x) !== tag(al[i]));
          push({
            status: oneSided ?? (added.length || removed.length || reordered ? "changed" : "same"),
            before: b, after: a, added, removed, reordered,
          });
          return;
        }
        const kf = itemKeyField(bl, al);
        if (kf) {
          const bm = new Map(bl.map((x) => [String((x as Record<string, unknown>)[kf]), x] as const));
          const am = new Map(al.map((x) => [String((x as Record<string, unknown>)[kf]), x] as const));
          for (const ident of [...bm.keys(), ...[...am.keys()].filter((k) => !bm.has(k))]) {
            walk(bm.get(ident), am.get(ident), `${id}[${kf}=${ident}]`, [...label, ident]);
          }
          return;
        }
        const n = Math.max(bl.length, al.length);
        if (n === 0) { push({ status: oneSided ?? "same", before: b, after: a }); return; }
        for (let i = 0; i < n; i++) {
          walk(i < bl.length ? bl[i] : undefined, i < al.length ? al[i] : undefined, `${id}[${i}]`, [...label, `#${i + 1}`]);
        }
        return;
      }
      push({ status: "changed", before: b, after: a });
      return;
    }
    push({ status: oneSided ?? (b === a ? "same" : "changed"), before: b, after: a });
  };
  // No active version (null) diffs as "everything added", as before.
  walk(before == null ? undefined : before, after == null ? undefined : after, "", []);
  return out;
}

function DiffValue({ v }: { v: unknown }) {
  return v === undefined ? <span className="muted">—</span> : <ValueView value={v} compact />;
}

function DiffAfter({ r }: { r: DiffRow }) {
  const moved = (r.added?.length ?? 0) + (r.removed?.length ?? 0) > 0;
  return (
    <div className="vv-diff-after">
      <DiffValue v={r.after} />
      {r.status === "changed" && (moved || r.reordered) && (
        <span className="vv-chips">
          {(r.added ?? []).map((x, i) => <StatusChip key={`a${i}`} status="ADDED" label={`+ ${formatScalar(x)}`} />)}
          {(r.removed ?? []).map((x, i) => <StatusChip key={`r${i}`} status="REMOVED" label={`− ${formatScalar(x)}`} />)}
          {r.reordered && <span className="muted small">Same items, new order</span>}
        </span>
      )}
    </div>
  );
}

export function JsonDiff({ before, after }: { before: any; after: any }) {
  const [showAll, setShowAll] = useState(false);
  const rows = useMemo(() => diffRows(before, after), [before, after]);
  const changed = rows.filter((r) => r.status !== "same");
  const shown = showAll ? rows : changed;
  return (
    <div>
      <div className="flexbetween mb-8">
        <span className="muted small">
          {changed.length === 0 ? "No changes vs the active version." : `${changed.length} field(s) changed`}
        </span>
        <Button kind="subtle" size="sm" onClick={() => setShowAll((s) => !s)}>{showAll ? "Only changes" : "Show all fields"}</Button>
      </div>
      {shown.length > 0 && (
        <DataTable<DiffRow> id="cfg-json-diff" minimal={shown.length <= 12} rows={shown} rowKey={(r) => r.id}
          initialPageSize={25}
          columns={[
            { key: "path", header: "Field", render: (r) => <span title={r.id}>{r.path}</span> },
            // added → ok, removed → bad, changed → warn (statusTone); an unchanged field is neutral
            { key: "status", header: "Change", render: (r) => <StatusChip status={r.status === "same" ? "UNCHANGED" : r.status.toUpperCase()} /> },
            { key: "before", header: "Before", sortable: false, value: (r) => plainText(r.before, { full: true }), render: (r) => <DiffValue v={r.before} /> },
            { key: "after", header: "After", sortable: false, value: (r) => plainText(r.after, { full: true }), render: (r) => <DiffAfter r={r} /> },
          ]} />
      )}
    </div>
  );
}

/* =============================== PayloadView ==============================
   A full, collapsible payload rendered for a human through ValueView (labels, chips, nested sections,
   small tables) — never pretty-printed JSON (contract §8A). */
export function PayloadView({ payload, defaultOpen = false }: { payload: any; defaultOpen?: boolean }) {
  const [open, setOpen] = useState(defaultOpen);
  if (!payload || typeof payload !== "object") return <span className="muted">—</span>;
  const keys = Object.keys(payload);
  return (
    <div>
      <Button kind="subtle" size="sm" onClick={() => setOpen((o) => !o)}>
        {open ? "▾" : "▸"} {keys.length} field{keys.length === 1 ? "" : "s"}
      </Button>
      {open && (
        <div className="vv-panel mt-8"><ValueView value={payload} /></div>
      )}
    </div>
  );
}

/* =============================== RationaleBox ============================= */
export function RationaleBox({ value, onChange, show, required = true, label = "Change rationale" }: {
  value: string; onChange: (v: string) => void; show?: boolean; required?: boolean; label?: string;
}) {
  const err = show && required && !value.trim()
    ? "A rationale is required for the maker-checker trail." : undefined;
  return (
    <Field label={label} required={required}
      hint="Recorded on the pending record and stamped into the audit trail." error={err}>
      <textarea rows={2} value={value} onChange={(e) => onChange(e.target.value)}
        placeholder="Why is this change being made?" />
    </Field>
  );
}

/* ================================ BulkUpload ==============================
   Upload / paste CSV or JSON, preview parsed rows, validate, then submit each
   row through the existing master maker-checker path (masters.submit — same
   server logic the /{type}/bulk endpoint runs internally). Per-row results are
   shown; rows land as PENDING_APPROVAL for a checker. */
export type BulkRow = { recordKey: string; payload: any; jurisdiction?: string; comment?: string };

function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQuotes) {
      if (c === '"') { if (text[i + 1] === '"') { field += '"'; i++; } else inQuotes = false; }
      else field += c;
    } else if (c === '"') inQuotes = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n") { row.push(field); rows.push(row); row = []; field = ""; }
    else if (c === "\r") { /* ignore */ }
    else field += c;
  }
  if (field.length > 0 || row.length > 0) { row.push(field); rows.push(row); }
  return rows.filter((r) => r.some((cell) => cell.trim().length > 0));
}

function coerceCell(raw: string): any {
  const s = raw.trim();
  if (s === "") return "";
  try { return JSON.parse(s); } catch { return s; }
}

export function parseBulk(text: string, mode: "csv" | "json"): { rows: BulkRow[]; error?: string } {
  if (!text.trim()) return { rows: [], error: "Nothing to parse." };
  if (mode === "json") {
    let data: any;
    try { data = JSON.parse(text); } catch (e: any) { return { rows: [], error: "Invalid JSON: " + e.message }; }
    if (!Array.isArray(data)) return { rows: [], error: "JSON must be an array of row objects." };
    const rows: BulkRow[] = data.map((d: any) => ({
      recordKey: String(d?.recordKey ?? ""),
      payload: d?.payload && typeof d.payload === "object" ? d.payload : {},
      jurisdiction: d?.jurisdiction ? String(d.jurisdiction) : undefined,
      comment: d?.comment ? String(d.comment) : (d?.rationale ? String(d.rationale) : undefined),
    }));
    return { rows };
  }
  const table = parseCsv(text);
  if (table.length < 2) return { rows: [], error: "CSV needs a header row and at least one data row." };
  const header = table[0].map((h) => h.trim());
  const lc = header.map((h) => h.toLowerCase());
  const keyIdx = lc.indexOf("recordkey");
  if (keyIdx < 0) return { rows: [], error: "CSV must have a 'recordKey' column." };
  const jurIdx = lc.indexOf("jurisdiction");
  const comIdx = lc.indexOf("comment") >= 0 ? lc.indexOf("comment") : lc.indexOf("rationale");
  const payloadCols = header
    .map((h, i) => ({ h, i }))
    .filter(({ h, i }) => i !== keyIdx && i !== jurIdx && i !== comIdx && h.length);
  const rows: BulkRow[] = table.slice(1).map((cells) => {
    const payload: Record<string, any> = {};
    for (const { h, i } of payloadCols) {
      const v = (cells[i] ?? "").trim();
      if (v !== "") payload[h] = coerceCell(v);
    }
    const r: BulkRow = { recordKey: (cells[keyIdx] ?? "").trim(), payload };
    if (jurIdx >= 0 && (cells[jurIdx] ?? "").trim()) r.jurisdiction = cells[jurIdx].trim();
    if (comIdx >= 0 && (cells[comIdx] ?? "").trim()) r.comment = cells[comIdx].trim();
    return r;
  });
  return { rows };
}

type RowResult = { ok: boolean; id?: number; status?: string; error?: string };

export function BulkUpload({ type, actor, notify, onDone }: {
  type: string; actor: string; notify: (t: string, e?: boolean) => void; onDone: () => void;
}) {
  const [mode, setMode] = useState<"csv" | "json">("csv");
  const [text, setText] = useState("");
  const [rows, setRows] = useState<BulkRow[]>([]);
  const [parseError, setParseError] = useState<string>("");
  const [results, setResults] = useState<RowResult[] | null>(null);
  const [busy, setBusy] = useState(false);

  function onFile(files: File[]) {
    const file = files[0];
    if (!file) return;
    const isJson = file.name.toLowerCase().endsWith(".json");
    setMode(isJson ? "json" : "csv");
    const reader = new FileReader();
    reader.onload = () => { setText(String(reader.result || "")); setRows([]); setResults(null); };
    reader.readAsText(file);
  }

  function preview() {
    const { rows: parsed, error } = parseBulk(text, mode);
    setParseError(error || "");
    setRows(parsed);
    setResults(null);
  }

  const invalidRows = rows.filter((r) => !r.recordKey.trim());
  const canSubmit = rows.length > 0 && invalidRows.length === 0 && !busy;

  async function submitAll() {
    setBusy(true);
    const out: RowResult[] = [];
    for (const r of rows) {
      try {
        const body: any = { recordKey: r.recordKey.trim(), payload: r.payload };
        if (r.jurisdiction) body.jurisdiction = r.jurisdiction;
        if (r.comment) body.comment = r.comment;
        const m = await masters.submit(type, body, actor);
        out.push({ ok: true, id: m.id, status: m.status });
      } catch (e: any) {
        out.push({ ok: false, error: e.message || "failed" });
      }
    }
    setResults(out);
    setBusy(false);
    const ok = out.filter((o) => o.ok).length;
    notify(`Bulk submit: ${ok}/${out.length} row(s) queued for approval`);
    if (ok > 0) onDone();
  }

  // The sample is example text for the paste box only (placeholder + an explicit "Load sample"); it is
  // never submitted unless the human loads it, reads the preview and submits it themselves.
  const csvSample = `recordKey,jurisdiction,criticality,enabled\nCHEQUE_RETURNS,,HIGH,true\nGST_MISMATCH,IN-RBI,MEDIUM,true`;
  const jsonSample = `[\n  { "recordKey": "CHEQUE_RETURNS", "payload": { "enabled": true, "criticality": "HIGH" } }\n]`;
  const indexed = rows.map((r, i) => ({ ...r, _i: i }));
  const payloadKeys = useMemo(() => {
    const ks: string[] = [];
    for (const r of rows) if (isObj(r.payload)) for (const k of Object.keys(r.payload)) if (!ks.includes(k)) ks.push(k);
    return ks;
  }, [rows]);
  const oddPayload = rows.some((r) => r.payload != null && !isObj(r.payload));

  return (
    <div>
      <div className="row mb-8 gap-6">
        <Tabs active={mode} onChange={(k) => setMode(k as "csv" | "json")}
          tabs={[{ key: "csv", label: "CSV" }, { key: "json", label: "JSON" }]} />
        <MultiFileInput multiple={false} accept=".csv,.json,text/csv,application/json"
          buttonLabel="Choose file…" ariaLabel="Bulk upload file" onChange={onFile} />
        <Button kind="subtle" size="sm"
          onClick={() => { setText(mode === "csv" ? csvSample : jsonSample); setRows([]); setResults(null); }}>
          Load sample
        </Button>
      </div>

      <Field label={mode === "csv" ? "Paste CSV (header row + rows; a recordKey column is required, other columns become payload keys)"
        : "Paste JSON (array of { recordKey, payload, jurisdiction?, comment? })"}
        error={parseError || undefined}>
        {/* The JSON paste box is the explicit, non-default raw-JSON input of this admin editor (§8A). */}
        <div data-raw-json-editor={mode === "json" ? "bulk-upload" : undefined}>
          <textarea rows={7} className="mono small" value={text} onChange={(e) => setText(e.target.value)}
            placeholder={mode === "csv" ? csvSample : jsonSample} />
        </div>
      </Field>

      <div className="btnrow">
        <Button kind="ghost" onClick={preview}>Parse &amp; preview</Button>
        <Button busy={busy} disabled={!canSubmit}
          onClick={submitAll}>Submit {rows.length || ""} row(s) for approval</Button>
        {invalidRows.length > 0 && <StatusChip status="BLOCKED" label={`${invalidRows.length} ROW(S) MISSING RECORDKEY`} />}
      </div>

      {rows.length > 0 && (
        <div className="mt-12">
          <DataTable<BulkRow & { _i: number }> id="cfg-bulk-preview" rows={indexed} rowKey={(r) => String(r._i)}
            initialPageSize={10}
            columns={[
              { key: "_i", header: "#", align: "right", value: (r) => r._i + 1, render: (r) => <span className="mono">{r._i + 1}</span> },
              { key: "recordKey", header: "Record key", nowrap: true,
                render: (r) => r.recordKey ? <span className="ref">{r.recordKey}</span> : <StatusChip status="BLOCKED" label="MISSING" /> },
              { key: "jurisdiction", header: "Juris.", render: (r) => <span className="mono small">{r.jurisdiction || "—"}</span> },
              // One column per payload key, each value through ValueView (contract §8A — no JSON cell);
              // the raw key is the header's title. A payload that is not an object keeps one column.
              ...payloadKeys.map((k) => ({
                key: `payload.${k}`, header: humanizeKey(k), title: `payload.${k}`, sortable: false,
                value: (r: BulkRow & { _i: number }) => plainText(r.payload?.[k], { full: true }),
                render: (r: BulkRow & { _i: number }) => <ValueView value={r.payload?.[k]} compact />,
              })),
              ...(oddPayload ? [{
                key: "payload", header: "Payload", sortable: false,
                value: (r: BulkRow & { _i: number }) => plainText(r.payload, { full: true }),
                render: (r: BulkRow & { _i: number }) => (isObj(r.payload) ? <span className="muted">—</span> : <ValueView value={r.payload} compact />),
              }] : []),
              { key: "comment", header: "Rationale", render: (r) => <span className="muted small">{r.comment || "—"}</span> },
              ...(results ? [{
                key: "result", header: "Result", sortable: false,
                value: (r: BulkRow & { _i: number }) => (results[r._i]?.ok ? "ok" : results[r._i]?.error ?? ""),
                render: (r: BulkRow & { _i: number }) => {
                  const res = results[r._i];
                  if (!res) return "—";
                  return res.ok
                    ? <StatusChip status={res.status ?? "SUBMITTED"} label={`#${res.id} ${(res.status ?? "SUBMITTED").replace(/_/g, " ")}`} />
                    : <StatusChip status="FAILED" label={res.error} title={res.error} />;
                },
              }] : []),
            ]} />
        </div>
      )}
    </div>
  );
}
